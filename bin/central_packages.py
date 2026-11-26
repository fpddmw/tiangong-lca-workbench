"""Bind centrally assigned packages to existing local task and decision records."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import socket
import uuid
from urllib.parse import urlsplit

import harness_tasks as tasks
from dataset_checks.references import UUID, VERSION
from demand_adapters.base import DemandConflictError, DemandError
from demand_adapters.package_board import ID_COLUMNS, need, open_package_board, publish_worker
from demand_archive import fingerprint, validate_demand_id
from execution_lease import FileLock
from production_review import _save_fixed, scientific_path

BINDING = "central-package-bound"
CENTRAL_DECISION = "central.package.review"
OPERATIONS = ("claim-package", "expand-package", "review-request", "sync", "deliver-package", "prepare-handoff")


def task_id(board_id, package_id):
    return "central-package:" + fingerprint([board_id, package_id])[:32]


def binding(c, ident):
    row = c.execute(
        "SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=? ORDER BY id DESC LIMIT 1",
        (ident, BINDING),
    ).fetchone()
    return json.loads(row[0]) if row else None


def locator(value, label):
    text = tasks._text(value, label)
    uri = urlsplit(text)
    if uri.scheme != "https" or not uri.hostname or uri.username or uri.password:
        raise ValueError(f"{label} must be an accessible HTTPS reference")
    return text


def revision(value, label):
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} must be a positive revision")
    return value


def trusted_record(row, table, principals):
    if not row.get("record_id"):
        raise DemandConflictError(f"{table} row needs a stable source record ID")
    record = row.get("central")
    if not isinstance(record, dict) or record.get("decided_by") not in principals:
        raise DemandConflictError(f"{table} row lacks a decision from a configured central principal")
    return record


def assigned_package(board, config, package_id, *, actor=None, check_handoff=True):
    row = need(board.rows("packages"), "packages", package_id)
    value = trusted_record(row, "Packages", config["central_principals"])
    if value.get("package_id") != package_id or value.get("board_id") != board.id:
        raise DemandConflictError("Central assignment does not bind this board and package")
    number = revision(value.get("assignment_revision"), "Central assignment")
    if value.get("state") != "assigned":
        raise DemandConflictError("Central package is not currently assigned")
    if actor is not None:
        lead = value.get("lead")
        expected = {key: actor[key] for key in ("host", "kind", "id")}
        if actor["host"] == "local" or lead != expected or value.get("machine") != socket.gethostname():
            raise DemandConflictError("Central assignment names a different native lead or machine")
    if check_handoff and number > 1:
        previous = value.get("previous_handoff_receipt")
        observed = board.observed("packages", package_id, "handoff")
        # A newer holder can fence its own assignment before central performs its next transfer.
        if not observed or not (
            observed.get("receipt_id") == previous and observed.get("assignment_revision") == number - 1
            or observed.get("assignment_revision") == number and isinstance(previous, str)
        ):
            raise DemandConflictError("Central reassignment requires the original holder's observed handoff receipt")
    return row, value


def frozen_bytes(root, ident, label, raw, extension="json"):
    digest = hashlib.sha256(raw).hexdigest()
    safe_id = fingerprint(ident)
    return _save_fixed(root, root / "workspace/central-packages" / safe_id / f"{label}-{digest}.{extension}", raw)


def frozen_record(root, ident, label, value):
    return frozen_bytes(root, ident, label, (tasks._json(value) + "\n").encode())


def reference(root, path):
    candidate = scientific_path(root, root / path)
    return tasks.evidence_ref(root, {"path": str(candidate), "sha256": hashlib.sha256(candidate.read_bytes()).hexdigest()})


def worker_event(root, board, ident, assignment, operation, payload):
    facts = {"package_id": assignment["package_id"], "board_id": board.id,
             "assignment_revision": assignment["assignment_revision"], "operation": operation, **payload}
    receipt_id = fingerprint(facts)
    with FileLock(root, ["package-worker", ident, receipt_id]):
        home = root / "workspace/central-packages" / fingerprint(ident)
        path = scientific_path(root, home / f"worker-{receipt_id}.json", must_exist=False)
        if path.is_file():
            event = json.loads(path.read_bytes())
            if any(event.get(key) != value for key, value in facts.items()) or event.get("receipt_id") != receipt_id:
                raise DemandConflictError("Worker receipt differs from the original attempt")
            return event
        event = {"receipt_id": receipt_id, "recorded_at": tasks._now(), **facts}
        if operation == "request":
            event["client_token"] = str(uuid.uuid4())
        _save_fixed(root, path, (tasks._json(event) + "\n").encode())
        return event


def _event_once(c, task, actor, kind, value):
    if not c.execute("SELECT 1 FROM work_task_events WHERE task_id=? AND kind=? AND payload_json=?",
                     (task["id"], kind, tasks._json(value))).fetchone():
        tasks._event(c, task, kind, actor, value)


def _register(root, board, actor, row, assignment, ack, brief, config):
    ident = task_id(board.id, assignment["package_id"])
    assignment_ref = frozen_record(root, ident, "assignment", {
        "record_id": row["record_id"], "board_id": board.id, "assignment": assignment,
    })
    with FileLock(root, ["central-ledger-bootstrap"]):
        installed = False
        if (root / ".control/harness.sqlite").is_file():
            with closing(tasks._connect(root, True)) as c:
                installed = tasks._exists(c, "work_contract")
        if not installed:
            tasks.initialize(root, actor, assignment_ref, f"central-workbench:{board.id}", initial_role="task_lead")
    with tasks.transaction(root) as c:
        current = binding(c, ident)
        if current is not None:
            original = tasks._row(c, "work_tasks", ident)
            if current["assignment_ref"] == assignment_ref and current["source_key"] == fingerprint(board.source):
                return tasks._decode(original)
            if (original["state"] != "paused" or not fenced(c, ident)
                    or current["assignment_revision"] + 1 != assignment["assignment_revision"]
                    or current["record_id"] != row["record_id"] or current["source_key"] != fingerprint(board.source)):
                raise DemandConflictError("Original local task has a different assignment. Use its retained handoff.")
            decoded = tasks._decode(tasks._touch(c, original, owner_actor=tasks.actor_key(actor)))
        else:
            plan_ref = tasks._plan_ref(root, brief)
            decoded = tasks.apply(c, root, "create", actor, {
                "id": ident, "owner_actor": actor, "original_ref": brief, "plan_ref": brief,
                "summary": tasks._text(assignment.get("purpose"), "Central package purpose"),
                "required_scope": tasks._list(assignment.get("required_scope", []), "Central required scope"),
            }, prepared={"plan": plan_ref})
        if "task_lead" not in tasks._roles(c, actor):
            tasks.apply(c, root, "grant-role", actor, {
                "id": ident, "actor": actor, "org_role": "task_lead", "evidence_ref": assignment_ref,
            })
        tasks._event(c, tasks._row(c, "work_tasks", ident), BINDING, actor, {
            "board_id": board.id, "package_id": assignment["package_id"], "record_id": row["record_id"],
            "source_key": fingerprint(board.source),
            "assignment_revision": assignment["assignment_revision"], "assignment_ref": assignment_ref,
            "assignment_receipt": ack["receipt_id"], "lead": assignment["lead"], "machine": assignment["machine"],
            "original_url": assignment["brief_ref"], "central_principal": assignment["decided_by"],
            "board_url": config.get("board_url"),
        })
        return decoded


def claim(root, board, config, package_id, brief_path):
    actor = tasks.verified_actor(root)
    row, assignment = assigned_package(board, config, package_id, actor=actor)
    locator(assignment.get("brief_ref"), "Original central brief")
    tasks._text(assignment.get("assigned_at"), "Central assignment timestamp")
    brief = reference(root, brief_path)
    if assignment.get("brief_sha256") != brief["sha256"]:
        raise DemandConflictError("Local brief differs from the original central assignment")
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-claim", ident]):
        ack = worker_event(root, board, ident, assignment, "claim",
                           {"lead": assignment["lead"], "machine": assignment["machine"]})
        publish_worker(board, "packages", package_id, "claim", ack)
        task = _register(root, board, actor, row, assignment, ack, brief, config)
    return {"status": "claimed", "task": task, "receipt": ack}


def local_binding(root, board, config, package_id, *, require_active=True):
    actor = tasks.verified_actor(root)
    row, assignment = assigned_package(board, config, package_id, actor=actor)
    ident = task_id(board.id, package_id)
    with closing(tasks._connect(root, True)) as c:
        item = binding(c, ident)
        if (item is None or item["source_key"] != fingerprint(board.source) or item["record_id"] != row["record_id"]
                or item["assignment_revision"] != assignment["assignment_revision"]):
            raise DemandConflictError("Confirm this exact central assignment with claim-package first")
        saved = json.loads(Path(tasks.evidence_ref(root, item["assignment_ref"])["path"]).read_bytes())
        if saved["assignment"] != assignment:
            raise DemandConflictError("Central assignment changed without a new revision")
        task = tasks._row(c, "work_tasks", ident)
        if tasks.native_key(task["owner_actor"]) != tasks.native_key(actor):
            raise DemandConflictError("The observed caller is not the local task lead")
        if require_active:
            tasks._active(task)
    return actor, task, assignment


def _coordination_rows(board, config):
    for row in board.rows("demands"):
        if row.get("central") is not None:
            yield row, trusted_record(row, "Demands", config["central_principals"])


def _writer_owners(board, config, uuid):
    return {coordinated["writer_package_id"] for _, coordinated in _coordination_rows(board, config)
            if str(coordinated.get("target_uuid", "")).lower() == uuid.lower() and coordinated.get("writer_package_id")}


def expand(root, board, config, package_id, selected):
    actor, task, assignment = local_binding(root, board, config, package_id)
    options = {row[ID_COLUMNS["demands"]]: value for row, value in _coordination_rows(board, config)
               if value.get("package_id") == package_id}
    results = []
    for demand_id in selected or sorted(options):
        try:
            validate_demand_id(demand_id)
            coord = options.get(demand_id)
            if not coord or coord.get("assignment_revision") != assignment["assignment_revision"]:
                raise DemandConflictError("Demand is outside this package revision")
            native_object = coord.get("target_uuid")
            if native_object and (not UUID.fullmatch(native_object) or len(_writer_owners(board, config, native_object)) > 1):
                raise DemandConflictError("Shared UUID must have a single centrally registered writer")
            event = worker_event(root, board, task["id"], assignment, "member", {
                "demand_id": demand_id, "coordination": coord,
            })
            with FileLock(root, ["package-work", task["id"]]):
                publish_worker(board, "demands", demand_id, "member", event)
                with tasks.transaction(root) as c:
                    _event_once(c, task, actor, "central-package-member", event)
            results.append({"demand_id": demand_id, "status": "attached", "receipt": event})
        except (DemandError, ValueError, OSError) as exc:
            results.append({"demand_id": demand_id, "status": "pending", "reason": str(exc)})
    return {"status": "partial" if any(r["status"] == "pending" for r in results) else "attached",
            "task_id": task["id"], "members": results}


def delivery_members(root, path):
    """Bind the optional per-object references already named in the delivery evidence."""
    if Path(path).suffix != ".json":
        return []
    document = json.loads(Path(path).read_bytes())
    if not isinstance(document, dict) or "members" not in document:
        return []
    members = document["members"]
    if not isinstance(members, list) or not members:
        raise ValueError("Delivery members must list the exact original results")
    results = []
    for member in members:
        if not isinstance(member, dict) or member.get("kind") not in ("draft", "submitted", "evidence"):
            raise ValueError("Each member must declare draft, submitted, or evidence")
        receipt = tasks.evidence_ref(root, member.get("receipt"))
        observed = {"kind": member["kind"], "receipt_sha256": receipt["sha256"],
                    "receipt_ref": locator(member.get("receipt_ref"), "Accessible member receipt")}
        if member["kind"] != "evidence":
            parts = tasks._text(member.get("object"), "Exact dataset").split("/")
            if len(parts) != 3 or not UUID.fullmatch(parts[1]) or not VERSION.fullmatch(parts[2]):
                raise ValueError("Dataset delivery members need exact type/UUID/version")
            observed["object"] = member["object"]
        if member["kind"] == "submitted":
            observed["review_id"] = tasks._text(member.get("review_id"), "Original platform review ID")
        results.append(observed)
    return results


def submit(root, board, config, package_id, args, *, kind):
    actor, task, assignment = local_binding(root, board, config, package_id, require_active=kind == "request")
    if task["state"] not in ("active", "completed"):
        raise DemandConflictError("Original task is paused or cancelled")
    if kind == "request":
        validate_demand_id(args.review_id)
        facts = {"review_id": args.review_id, "question": tasks._text(args.question, "Original question"),
                 "plan_revision": task["plan_revision"], "basis": locator(args.basis_ref, "Original review basis")}
        table, identity = "reviews", args.review_id
    else:
        from harness_scope import projection
        with closing(tasks._connect(root, True)) as c:
            if projection(c, root, task["id"], compact=True)["remaining_scope"]:
                raise DemandConflictError("Resolve or disposition the remaining original scope before whole-package delivery")
        evidence = reference(root, args.evidence)
        from task_ledger.sessions import summary
        facts = {"plan_revision": task["plan_revision"], "result_ref": locator(args.result_ref, "Delivery"),
                 "evidence_sha256": evidence["sha256"], "summary": args.summary or summary(evidence["path"]),
                 "members": delivery_members(root, evidence["path"])}
        table, identity = "packages", package_id
    event = worker_event(root, board, task["id"], assignment, kind, facts)
    with FileLock(root, ["package-work", task["id"]]):
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", task["id"])
            if live["revision"] != task["revision"] or live["state"] not in ("active", "completed") or fenced(c, live["id"]):
                raise DemandConflictError("Original task changed or handed off before board update")
            old = board.observed(table, identity, kind)
            if old and old != event:
                if kind == "request" or old["assignment_revision"] > event["assignment_revision"]:
                    raise DemandConflictError("The original board receipt is bound to different facts")
                prior = [e for e in indexed_decisions(c, task["id"]) if e["status"] == "active"
                         and e["details"].get("delivery_receipt_id") == old["receipt_id"]]
                if not prior or prior[-1]["statement"] != "returned":
                    raise DemandConflictError("A different delivery requires the central return of the original receipt")
            publish_worker(board, table, identity, kind, event)
            record = {"receipt": event}
            if kind == "delivery":
                record["evidence_ref"] = evidence
            _event_once(c, live, actor, f"central-package-{kind}", record)
    return {"status": "requested" if kind == "request" else "delivered", "task_id": task["id"], "receipt": event}


def indexed_decisions(c, ident):
    from task_ledger.decisions import decode
    if not tasks._exists(c, "work_decisions"):
        return []
    return [decode(row) for row in c.execute(
        "SELECT * FROM work_decisions WHERE subject=? AND json_extract(scope_json,'$.task')=? ORDER BY rowid",
        (CENTRAL_DECISION, ident),
    )]


def sync(root, board, config, package_id):
    from task_ledger import decisions

    actor, task, assignment = local_binding(root, board, config, package_id, require_active=False)
    statuses = []
    for row in board.rows("reviews"):
        value = row.get("central")
        if not isinstance(value, dict) or value.get("package_id") != package_id:
            continue
        rid = row[ID_COLUMNS["reviews"]]
        validate_demand_id(rid)
        value = trusted_record(row, "Reviews", config["central_principals"])
        if value.get("review_id") != rid or value.get("board_id") != board.id:
            statuses.append({"review_id": rid, "status": "conflict", "reason": "wrong source binding"})
            continue
        number = revision(value.get("revision"), "Central decision")
        action = value.get("action")
        if action not in ("approved", "declined", "returned", "accepted"):
            statuses.append({"review_id": rid, "status": "conflict", "reason": "unknown decision action"})
            continue
        request = board.observed("reviews", rid, "request")
        delivery = board.observed("packages", package_id, "delivery")
        package_decision = action in ("returned", "accepted")
        target = delivery if package_decision else request
        target_id = value.get("delivery_receipt_id" if package_decision else "request_receipt_id")
        source = frozen_record(root, task["id"], "central-decision", {"record_id": row["record_id"], "decision": value})
        key = f"central-review:{fingerprint([board.id, package_id, rid, number])}"
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", task["id"])
            original = indexed_decisions(c, task["id"])
            prior = [item for item in original if item["scope"]["object"] == rid]
            saved = next((item for item in prior if item["id"] == key), None)
            if saved:
                status = "already-indexed" if saved["source_ref"]["sha256"] == source["sha256"] else "conflict"
                statuses.append({"review_id": rid, "revision": number, "status": status, "decision_id": key})
                continue
            current = [item for item in prior if item["status"] == "active"]
            active = target and target.get("receipt_id") == target_id and target.get("package_id") == package_id
            active = active and target.get("plan_revision") == value.get("plan_revision") == live["plan_revision"]
            active = active and target.get("assignment_revision") == value.get("assignment_revision") == assignment["assignment_revision"]
            active = active and all(item["details"]["revision"] < number for item in prior)
            if action in ("accepted", "returned"):
                competing = [item for item in original if item["status"] == "active"
                             and item["details"].get("delivery_receipt_id") == target_id and item["scope"]["object"] != rid]
                active = active and not competing
            record = decisions._add(c, root, {
                "id": key, "subject": CENTRAL_DECISION, "statement": action,
                "scope": {"task": task["id"], "package": package_id, "object": rid, "action": "central-review"},
                "source_ref": {**source, "locator": "/decision", "decided_by": value["decided_by"]},
                "supersedes": [{"id": item["id"]} for item in current] if active else [],
                "details": {"revision": number, "assignment_revision": value.get("assignment_revision"),
                            "plan_revision": value.get("plan_revision"), "delivery_receipt_id": value.get("delivery_receipt_id"),
                            "original_text": tasks._text(value.get("original_text"), "Central decision text"),
                            "approved_change": value.get("approved_change")},
            }, actor, internal=True)
            if not active:
                c.execute("UPDATE work_decisions SET status='withdrawn' WHERE id=?", (record["id"],))
            _event_once(c, live, actor, "central-package-decision", {"id": key, "status": "current" if active else "historical"})
            statuses.append({"review_id": rid, "revision": number, "status": "current" if active else "historical", "decision_id": key})
    with closing(tasks._connect(root, True)) as c:
        view = package_view(c, task["id"])
    return {"status": view["status"], "task_id": task["id"], "decisions": statuses, "package": view}


def approved_revision(c, root, task, decision_id, plan_ref):
    """Use only a current decision that explicitly covers these exact plan bytes."""
    selected = next((d for d in indexed_decisions(c, task["id"]) if d["id"] == decision_id), None)
    item = binding(c, task["id"])
    if (not selected or selected["status"] != "active" or selected["statement"] != "approved"
            or selected["details"].get("plan_revision") != task["plan_revision"]
            or selected["details"].get("assignment_revision") != item["assignment_revision"]):
        tasks._fail("central_approval_scope", "Select a current central approval of this exact plan revision", task["id"])
    approval = selected["details"].get("approved_change")
    if not isinstance(approval, dict) or approval.get("plan_sha256") != plan_ref["sha256"]:
        tasks._fail("central_approval_scope", "Central approval does not cover the proposed plan bytes", task["id"])
    try:
        board, config = open_package_board(root)
        raw = need(board.rows("reviews"), "reviews", selected["scope"]["object"])
        decision = trusted_record(raw, "Reviews", config["central_principals"])
        source = json.loads(Path(tasks.evidence_ref(root, selected["source_ref"])["path"]).read_bytes())
        if (item["source_key"] != fingerprint(board.source) or source["record_id"] != raw["record_id"]
                or source["decision"] != decision or write_block(c, root, task["id"])):
            tasks._fail("central_approval_changed", "Read the current central decision before changing the commitment", task["id"])
    except (DemandError, OSError, KeyError) as exc:
        tasks._fail("central_approval_unverified", str(exc), task["id"])
    return tasks._list(approval.get("required_scope"), "Centrally approved scope")


def package_view(c, ident):
    item = binding(c, ident)
    if item is None:
        return None
    task = tasks._row(c, "work_tasks", ident)
    decisions = [d for d in indexed_decisions(c, ident) if d["status"] == "active"
                 and d["details"].get("assignment_revision") == item["assignment_revision"]
                 and d["details"].get("plan_revision") == task["plan_revision"]]
    delivery = c.execute("SELECT payload_json FROM work_task_events WHERE task_id=? AND kind='central-package-delivery' ORDER BY id DESC LIMIT 1",
                         (ident,)).fetchone()
    delivered = json.loads(delivery[0]) if delivery else None
    result = [d for d in decisions if delivered
              and d["details"].get("delivery_receipt_id") == delivered["receipt"]["receipt_id"]]
    status = result[-1]["statement"] if result else "delivered" if delivered else "claimed"
    return {**item, "status": status, "delivery": delivered, "current_decisions": decisions}


def handoff(root, board, config, package_id, args):
    actor, task, assignment = local_binding(root, board, config, package_id, require_active=False)
    evidence = reference(root, args.evidence)
    if task["state"] != "paused":
        raise DemandConflictError("Pause the original local task before handing off")
    with FileLock(root, ["package-work", task["id"]]):
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", task["id"])
            if live["state"] != "paused":
                raise DemandConflictError("Pause the original local task before handing off")
            requests = c.execute("SELECT id FROM work_requests WHERE task_id=?", (task["id"],))
            if any(tasks.pending_runs(c, request[0]) for request in requests):
                raise DemandConflictError("Reconcile original in-flight and unknown runs before handing off")
            from platform_review.submission import latest_results
            if any(item["state"] not in ("accepted", "rejected", "stopped_before_send")
                   for item in latest_results(c, task["id"])):
                raise DemandConflictError("Reconcile the original platform review attempt before handing off")
            event = worker_event(root, board, task["id"], assignment, "handoff",
                                 {"evidence_sha256": evidence["sha256"]})
            _event_once(c, live, actor, "central-package-handoff", event)
        # A lost board acknowledgement must not roll back the old holder's stop.
        publish_worker(board, "packages", package_id, "handoff", event)
    return {"status": "handoff-ready", "task_id": task["id"], "receipt": event}


def fenced(c, ident):
    item = binding(c, ident)
    return item and bool(c.execute(
        "SELECT 1 FROM work_task_events WHERE task_id=? AND kind='central-package-handoff'"
        " AND json_extract(payload_json,'$.assignment_revision')=?",
        (ident, item["assignment_revision"]),
    ).fetchone())


def write_block(c, root, ident, objects=()):
    """Apply the central writer fence at native side-effect boundaries."""
    item = binding(c, ident)
    if item is None:
        return None
    if fenced(c, ident):
        return "original_package_handed_off"
    try:
        board, config = open_package_board(root)
        row, active = assigned_package(board, config, item["package_id"], check_handoff=False)
        saved = json.loads(Path(tasks.evidence_ref(root, item["assignment_ref"])["path"]).read_bytes())
        if (row["record_id"] != item["record_id"] or saved["assignment"] != active or board.id != item["board_id"]
                or item["source_key"] != fingerprint(board.source) or item["machine"] != socket.gethostname()
                or active["assignment_revision"] != item["assignment_revision"] or active["lead"] != item["lead"]):
            return "central_assignment_changed"
        if objects:
            coordination = [value for _, value in _coordination_rows(board, config)]
            for key in objects:
                parts = key.split("/")
                if len(parts) < 2:
                    continue
                records = [r for r in coordination if str(r.get("target_uuid", "")).lower() == parts[1].lower()]
                owners = {r["writer_package_id"] for r in records if r.get("writer_package_id")}
                if any(r.get("write_state") == "reconciling" for r in records):
                    return "central_original_effect_unknown"
                if owners and owners != {item["package_id"]}:
                    return "central_object_writer_conflict"
    except (DemandError, OSError, ValueError, KeyError):
        return "central_assignment_unverified"
    return None


def add_parsers(sub):
    claim_cli = sub.add_parser("claim-package", help="Confirm the named central assignment and open its local task")
    claim_cli.add_argument("package_id")
    claim_cli.add_argument("--brief", type=Path, required=True)
    extend = sub.add_parser("expand-package", help="Attach preassigned members to the original local task")
    extend.add_argument("package_id")
    extend.add_argument("--demand", action="append", default=[])
    review = sub.add_parser("review-request", help="Send a request to the central Reviews table")
    review.add_argument("package_id")
    review.add_argument("--review-id", required=True)
    review.add_argument("--question", required=True)
    review.add_argument("--basis-ref", required=True)
    sync_cli = sub.add_parser("sync", help="Read central decisions for the exact package and revision")
    sync_cli.add_argument("--package", dest="package_id", required=True)
    deliver = sub.add_parser("deliver-package", help="Record the lead's whole-package delivery")
    deliver.add_argument("package_id")
    deliver.add_argument("--result-ref", required=True)
    deliver.add_argument("--summary")
    deliver.add_argument("--evidence", type=Path, required=True)
    release = sub.add_parser("prepare-handoff", help="Publish a handoff after the original task is paused and reconciled")
    release.add_argument("package_id")
    release.add_argument("--evidence", type=Path, required=True)


def dispatch(root, adapter, args):
    validate_demand_id(args.package_id)
    board, config = open_package_board(root, adapter)
    ident = args.package_id
    match args.command:
        case "claim-package":
            return claim(root, board, config, ident, args.brief)
        case "expand-package":
            return expand(root, board, config, ident, args.demand)
        case "review-request":
            return submit(root, board, config, ident, args, kind="request")
        case "deliver-package":
            return submit(root, board, config, ident, args, kind="delivery")
        case "sync":
            return sync(root, board, config, ident)
        case "prepare-handoff":
            return handoff(root, board, config, ident, args)
    raise ValueError("Unknown package command")
