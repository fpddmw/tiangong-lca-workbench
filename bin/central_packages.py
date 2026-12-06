"""Bind centrally assigned packages to existing local task and decision records."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import uuid
from urllib.parse import urlsplit

import harness_tasks as tasks
from dataset_checks.references import UUID, VERSION
from demand_adapters.base import DemandConflictError, DemandError
from demand_adapters.package_board import (
    ID_COLUMNS, FeishuPackageBoard, need, object_cell, open_package_board, publish_worker, workbench_host_id,
)
from demand_adapters.package_fields import assignment_input, supplement_input, text_cell
from demand_archive import fingerprint, validate_demand_id
from execution_lease import FileLock
from production_review import _save_fixed, scientific_path
from task_ledger.central_binding import BINDING, CENTRAL_DECISION, TASK_PREFIX, binding, fenced

OPERATIONS = ("list-packages", "package-identity", "assign-package", "publish-package", "claim-package", "expand-package", "heartbeat-package",
              "review-request", "review-decide", "update-plan-doc", "publish-guidance", "sync",
              "deliver-package", "prepare-handoff", "handoff-local-package")


def task_id(board_id, package_id):
    return TASK_PREFIX + fingerprint([board_id, package_id])[:32]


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
    if row.get("central_error"):
        raise DemandConflictError(row["central_error"])
    if not row.get("record_id"):
        raise DemandConflictError(f"{table} row needs a stable source record ID")
    record = row.get("central")
    if not isinstance(record, dict) or record.get("decided_by") not in principals:
        raise DemandConflictError(f"{table} row lacks a decision from a configured central principal")
    return record


def published_package(board, row, config):
    principals = config["central_principals"]
    if isinstance(board, FeishuPackageBoard) and board.native and (row.get("central") or {}).get("state") == "open":
        principals = [*principals, board.publication_source]
    return trusted_record(row, "Packages", principals)


def claim_key(assignment):
    # The journal lives on the physical Packages table. Local aliases never split its contenders.
    return "wb-claim-" + fingerprint([assignment["package_id"], assignment["assignment_revision"]])


def offer_fingerprint(row, value):
    return fingerprint([row["record_id"], value])


def with_holder(row, value, owner):
    if owner:
        if (owner.get("offer") != offer_fingerprint(row, value)
                or owner.get("package_id") != value["package_id"] or owner.get("board_id") != value["board_id"]
                or owner.get("assignment_revision") != value["assignment_revision"]):
            raise DemandConflictError("The published package changed after reservation; reconcile the original holder")
        lead = owner.get("lead")
        if (not isinstance(lead, dict) or not all(isinstance(lead.get(k), str) and lead[k] for k in ("host", "kind", "id"))
                or not isinstance(owner.get("machine"), str) or not owner["machine"]):
            raise DemandConflictError("The original claim is missing its native holder or machine")
        return {**value, "lead": lead, "machine": owner["machine"]}
    return value


def assigned_package(board, config, package_id, *, check_handoff=True, allow_open=False,
                     rows=None, snapshot=None, demands_rows=None, scoped_journal=False):
    row = need(board.rows("packages", identities=[package_id]) if rows is None else rows, "packages", package_id)
    value = published_package(board, row, config)
    if value.get("package_id") != package_id or value.get("board_id") != board.id:
        raise DemandConflictError("Central assignment does not bind this board and package")
    number = revision(value.get("assignment_revision"), "Central assignment")
    if value.get("state") == "open":
        if value.get("lead") or value.get("machine"):
            raise DemandConflictError("An open offer cannot name a lead or machine")
        tasks._text(value.get("purpose"), "Published purpose")
        tasks._list(value.get("required_scope"), "Published scope", nonempty=True)
        locator(value.get("brief_ref"), "Original published brief")
        if value.get("allow_bundle_expansion") and not value.get("work_bundle"):
            raise DemandConflictError("An expansion grant needs the original work group")
        key = claim_key(value)
        if snapshot is None and scoped_journal and isinstance(board, FeishuPackageBoard):
            snapshot = board.claim_snapshot_for(key, row)
        owner = board.reservation(key, anchor=row["record_id"], snapshot=snapshot)
        if value.get("publication"):
            from central_publication import verify_claimed_members, verify_open_members
            if owner is None:
                verify_open_members(board, value, demands_rows=demands_rows)
            else:
                verify_claimed_members(board, value, demands_rows=demands_rows)
        if owner is None and not allow_open:
            raise DemandConflictError("Claim the open package first")
        value = with_holder(row, value, owner)
    elif value.get("state") != "assigned":
        raise DemandConflictError("Central package is not currently assigned")
    if check_handoff and number > 1:
        previous = value.get("previous_handoff_receipt")
        observed = board.observed("packages", package_id, "handoff")
        # A newer holder can fence its own assignment before central performs its next transfer.
        if (not observed or observed.get("board_id") != board.id or observed.get("package_id") != package_id
                or observed.get("operation") != "handoff" or not (
                    observed.get("receipt_id") == previous and observed.get("assignment_revision") == number - 1
                    or observed.get("assignment_revision") == number and observed.get("previous_handoff_receipt") == previous
                )):
            raise DemandConflictError("Central reassignment requires the original holder's observed handoff receipt")
    return row, value


def lead_identity(actor):
    return {key: actor[key] for key in ("host", "kind", "id")}


def require_machine(config, assignment):
    if assignment.get("machine") != config["host_id"]:
        raise DemandConflictError("Central assignment names a different Workbench machine")


def require_central_actor(root, config, principal=None):
    actor = lead_identity(tasks.verified_actor(root))
    principals = config.get("central_actors", {})
    if not isinstance(principals, dict):
        raise DemandConflictError("Configure the named central operators in the local runtime")
    matching = [name for name, expected in principals.items()
                if expected == actor and name in config["central_principals"]]
    if principal is None and len(matching) == 1:
        return matching[0]
    if principal in matching:
        return principal
    raise DemandConflictError("Use the configured native central operator for this named principal")


def seal_native_assignment(root, board, config, package_id, brief_path):
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("This command seals a native Feishu Packages row")
    row = need(board.rows("packages"), "packages", package_id)
    snapshot = assignment_input(row["fields"])
    principal = require_central_actor(root, config, snapshot["decided_by"])
    brief_url = snapshot["brief_ref"]
    if not brief_url and (snapshot.get("acceptance") or snapshot["state"] == "withdrawn"):
        brief_url = board.original_link(row["record_id"])
    locator(brief_url, "Original central brief")
    tasks._text(snapshot["purpose"], "Central package purpose")
    tasks._list(snapshot["required_scope"], "Central required scope")
    if snapshot["state"] not in ("open", "assigned", "withdrawn"):
        raise DemandConflictError("Choose an open, assigned or withdrawn package")
    if snapshot["allow_bundle_expansion"] and not snapshot["work_bundle"]:
        raise DemandConflictError("Select an exact work group for expansion")
    old = object_cell(row["fields"], "assignment_json")
    fields = {key: snapshot[key] for key in ("state", "brief_ref", "purpose", "work_bundle",
                                             "allow_bundle_expansion", "required_scope")}
    facts = {**fields, "brief_ref": brief_url, "board_id": board.id, "package_id": package_id, "decided_by": principal,
             "native_input": snapshot, **({"acceptance": snapshot["acceptance"]} if "acceptance" in snapshot else {})}
    if snapshot["state"] == "assigned" or snapshot["person"]:
        bindings = config.get("lead_bindings") or {}
        lead = bindings.get(snapshot["person"])
        if snapshot["state"] == "open" or not isinstance(lead, dict) or not isinstance(lead.get("actor"), dict):
            raise DemandConflictError("A named assignment needs its bound native lead; an open offer has no assignee")
        for key in ("host", "kind", "id"):
            tasks._text(lead["actor"].get(key), f"Lead {key}")
        from harness_hosts import is_observed_actor
        if not is_observed_actor(lead["actor"]["host"], lead["actor"]["kind"]):
            raise DemandConflictError("The named lead has no recognized native identity")
        facts.update(lead=lead_identity(lead["actor"]), machine=tasks._text(lead.get("machine"), "Lead machine"))
    if brief_path:
        facts["brief_sha256"] = reference(root, brief_path)["sha256"]
    elif snapshot["state"] == "assigned":
        raise ValueError("Provide the original --brief for the named assignment")
    handoff = board.observed("packages", package_id, "handoff") if snapshot["state"] == "open" else None
    if not old:
        first = {**facts, "assignment_revision": 1}
        if board.has_reservation(claim_key(first)):
            # The initial offer was published directly in protected native columns.
            owner = board.reservation(claim_key(first), anchor=row["record_id"])
            if (row.get("central") and owner["offer"] == offer_fingerprint(row, row["central"])
                    and not (handoff and handoff["assignment_revision"] == 1)):
                return {"status": snapshot["state"], "assignment": row["central"]}
            old = {"assignment_revision": 1, "state": "open"}
    if (old and all(old.get(key) == val for key, val in facts.items())
            and not (handoff and handoff["assignment_revision"] == old["assignment_revision"])):
        return {"status": snapshot["state"], "assignment": old}
    number = revision(old.get("assignment_revision"), "Original assignment") + 1 if old else 1
    if old:
        claimed = board.observed("packages", package_id, "claim")
        was_claimed = bool(claimed and claimed.get("assignment_revision") == number - 1)
        if snapshot["state"] in ("assigned", "open") or was_claimed or old.get("state") == "open":
            handoff = board.observed("packages", package_id, "handoff")
            if (not handoff or handoff.get("board_id") != board.id or handoff.get("package_id") != package_id
                    or handoff.get("operation") != "handoff" or handoff.get("assignment_revision") != number - 1):
                raise DemandConflictError("Read the original holder's handoff before changing the central assignment")
            facts["previous_handoff_receipt"] = handoff["receipt_id"]
    ident = task_id(board.id, package_id)
    with FileLock(root, ["central-native-assignment", board.id]):
        if snapshot["state"] in ("open", "assigned") and facts["allow_bundle_expansion"] and any(
                other["package_id"] != package_id and grants_expansion(other.get("central"), facts["work_bundle"])
                for other in board.rows("packages")):
            raise DemandConflictError("Only one active package may hold this work group's expansion grant")
        recorded = worker_event(root, board, ident, {"package_id": package_id, "assignment_revision": number},
                                "seal-assignment", {"assignment": facts})
        assignment = {**facts, "assigned_at": recorded["recorded_at"], "assignment_revision": number}
        board.seal_assignment(row, snapshot, assignment)
    return {"status": snapshot["state"], "assignment": assignment}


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
        if operation in ("request", "member", "self-claim"):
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
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        row, assignment = assigned_package(board, config, package_id, allow_open=True)
        published = row["central"]
        if published["state"] == "assigned" and board.has_reservation(claim_key(published)):
            raise DemandConflictError("This revision has a self-claim; transfer it using the original handoff")
        locator(published.get("brief_ref"), "Original central brief")
        if published["state"] == "assigned":
            tasks._text(published.get("assigned_at"), "Central assignment timestamp")
        if published["state"] == "open" and not published.get("brief_sha256"):
            if brief_path is not None:
                raise ValueError("The open offer carries its brief on the board; omit --brief")
            brief = frozen_record(root, ident, "published-brief", published)
        else:
            if brief_path is None:
                raise ValueError("Provide --brief for the centrally fingerprinted original")
            brief = reference(root, brief_path)
            if published.get("brief_sha256") != brief["sha256"]:
                raise DemandConflictError("Local brief differs from the original central assignment")
        if published["state"] == "open" and not assignment.get("lead"):
            if actor["host"] == "local":
                raise DemandConflictError("Open the package from the lead's native session")
            proposal = worker_event(root, board, ident, published, "self-claim", {
                "lead": lead_identity(actor), "machine": config["host_id"], "offer": offer_fingerprint(row, published),
            })
            owner = board.reservation(claim_key(published), proposal, anchor=row["record_id"])
            assignment = with_holder(row, published, owner)
            # Publication may have changed while the append was being acknowledged.
            current, resolved = assigned_package(board, config, package_id)
            if current["record_id"] != row["record_id"] or resolved != assignment:
                raise DemandConflictError("The central offer changed while claiming")
        if published["state"] == "open" and assignment["machine"] != config["host_id"]:
            raise DemandConflictError(f"Package held by {assignment['lead']['id']} on {assignment['machine']}")
        require_machine(config, assignment)
        expected = assignment.get("lead")
        offer = None
        if (root / ".control/harness.sqlite").is_file():
            with closing(tasks._connect(root, True)) as c:
                if tasks._exists(c, "work_contract") and (current := binding(c, ident)):
                    if current["assignment_revision"] == assignment["assignment_revision"]:
                        expected = current.get("local_lead", expected)
                        if (current["source_key"] != fingerprint(board.source)
                                or current["record_id"] != row["record_id"]
                                or frozen_assignment(root, current) != assignment or fenced(c, ident)):
                            raise DemandConflictError("Original assignment changed or has been handed off")
                        pending = local_offer(c, tasks._row(c, "work_tasks", ident), current)
                        if pending and pending["successor"] == lead_identity(actor):
                            expected, offer = pending["successor"], pending
        if actor["host"] == "local" or lead_identity(actor) != expected:
            if published["state"] == "open":
                raise DemandConflictError(f"Package held by {expected['id']} on {assignment['machine']}")
            raise DemandConflictError("Central assignment names a different native lead or machine")
        holder = {"lead": assignment["lead"], "machine": assignment["machine"]}
        ack = board.observed("packages", package_id, "claim")
        claim_facts = {"board_id": board.id, "package_id": package_id, "operation": "claim",
                       "assignment_revision": assignment["assignment_revision"], **holder}
        if (not isinstance(ack, dict) or not ack.get("receipt_id")
                or any(ack.get(key) != value for key, value in claim_facts.items())):
            ack = worker_event(root, board, ident, assignment, "claim", holder)
            publish_worker(board, "packages", package_id, "claim", ack)
        if offer:
            accept_local_offer(root, ident, actor, offer)
        task = _register(root, board, actor, row, assignment, ack, brief, config)
    return {"status": "claimed", "task": task, "receipt": ack}


def frozen_assignment(root, item):
    path = tasks.evidence_ref(root, item["assignment_ref"])["path"]
    return json.loads(Path(path).read_bytes())["assignment"]


def local_binding(root, board, config, package_id, *, require_active=True):
    actor = tasks.verified_actor(root)
    row, assignment = assigned_package(board, config, package_id)
    require_machine(config, assignment)
    ident = task_id(board.id, package_id)
    with closing(tasks._connect(root, True)) as c:
        item = binding(c, ident)
        if (item is None or item["source_key"] != fingerprint(board.source) or item["record_id"] != row["record_id"]
                or item["assignment_revision"] != assignment["assignment_revision"]):
            raise DemandConflictError("Confirm this exact central assignment with claim-package first")
        if frozen_assignment(root, item) != assignment:
            raise DemandConflictError("Central assignment changed without a new revision")
        task = tasks._row(c, "work_tasks", ident)
        if (tasks.native_key(task["owner_actor"]) != tasks.native_key(actor)
                or lead_identity(actor) != item.get("local_lead", assignment["lead"])):
            raise DemandConflictError("The observed caller is not the local task lead")
        if require_active:
            require_board_operation(c, task, task)
    return actor, task, assignment


def _coordination_rows(rows, config):
    for row in rows:
        if row.get("central_error"):
            raise DemandConflictError(row["central_error"])
        if row.get("central") is not None:
            yield row, trusted_record(row, "Demands", config["central_principals"])


def _writer_owners(board, config, uuid):
    return {coordinated["writer_package_id"] for _, coordinated in _coordination_rows(board.rows("demands"), config)
            if str(coordinated.get("target_uuid", "")).lower() == uuid.lower() and coordinated.get("writer_package_id")}


def grants_expansion(assignment, bundle):
    return (isinstance(assignment, dict) and assignment.get("state") in ("open", "assigned")
            and assignment.get("allow_bundle_expansion") is True and assignment.get("work_bundle") == bundle)


def expansion_group(board, config, assignment):
    bundle = assignment.get("work_bundle")
    if not bundle or assignment.get("allow_bundle_expansion") is not True:
        raise DemandConflictError("Central has not reserved an expansion group for this assignment")
    grants = []
    for row in board.rows("packages"):
        if grants_expansion(row.get("central"), bundle):
            grants.append(published_package(board, row, config))
    authorized = assignment if assignment.get("state") != "open" else {
        k: v for k, v in assignment.items() if k not in ("lead", "machine")}
    if grants != [authorized]:
        raise DemandConflictError("This assignment must hold the only expansion grant for the work group")
    return bundle


def member_facts(board, config, assignment, demand_id, new_fields):
    if new_fields is not None:
        bundle = expansion_group(board, config, assignment)
        return {"origin": "lead_expanded", "demand_id": demand_id,
                "demand_fields": {**new_fields, "工作包分组": bundle, "状态": "open"}}
    row = need(board.rows("demands"), "demands", demand_id)
    if row.get("central") is not None or row.get("central_error"):
        coord = trusted_record(row, "Demands", config["central_principals"])
        if (coord.get("package_id") != assignment["package_id"]
                or coord.get("assignment_revision") != assignment["assignment_revision"]):
            raise DemandConflictError("Demand is outside this package revision")
        native_object = coord.get("target_uuid")
        if native_object and (not UUID.fullmatch(native_object) or len(_writer_owners(board, config, native_object)) > 1):
            raise DemandConflictError("Shared UUID must have a single centrally registered writer")
        return {"demand_id": demand_id, "coordination": coord}
    bundle = expansion_group(board, config, assignment)
    fields = row["fields"]
    if text_cell(fields, "工作包分组") != bundle:
        raise DemandConflictError("Demand is outside the authorized work group")
    if (text_cell(fields, "状态") or "open") != "open" or fields.get("认领人"):
        raise DemandConflictError("Demand already has a holder or a recorded outcome")
    target = text_cell(fields, "目标UUID@版本")
    facts = {"origin": "bundle_attachment", "demand_id": demand_id, "work_bundle": bundle}
    if row.get("record_id"):
        facts["source_record_id"] = row["record_id"]
    canonical_flow = text_cell(fields, "规范流ID")
    if target == "TO_CREATE_IN_DW" or (canonical_flow and target == f"TO_CREATE_IN_DW:{canonical_flow}"):
        facts["target_ref"] = target
        if canonical_flow:
            facts["canonical_flow_id"] = canonical_flow
        return facts
    if target:
        ident, at, version = target.partition("@")
        if not UUID.fullmatch(ident) or (at and not VERSION.fullmatch(version)):
            raise DemandConflictError("Verify the original target UUID and version before attaching the card")
        facts["target_uuid"] = ident.lower()
        facts["target_ref"] = target
    return facts


def expand(root, board, config, package_id, args):
    _, task, assignment = local_binding(root, board, config, package_id)
    child_fields = {}
    if args.new:
        validate_demand_id(args.new)
        if not args.target_type:
            raise ValueError("A new child requires --target-type")
        child_id = f"lead-{fingerprint([board.id, package_id])[:16]}-{args.new}"
        child_fields[child_id] = {"标题": tasks._text(args.title, "New child title"), "对象类型": args.target_type,
                                  "范围说明": tasks._text(args.scope_summary, "Child scope and link to the original work")}
    elif args.title or args.target_type or args.scope_summary:
        raise ValueError("New child fields require --new")
    selected = args.demand + list(child_fields)
    if not selected:
        rows = board.rows("demands")
        selected = {row[ID_COLUMNS["demands"]] for row, value in _coordination_rows(rows, config)
                    if value.get("package_id") == package_id}
        if assignment["state"] == "open" and assignment.get("allow_bundle_expansion"):
            bundle = expansion_group(board, config, assignment)
            for row in rows:
                fields = row.get("fields") or {}
                prior = row.get("member")
                same_member = (prior and prior.get("origin") == "bundle_attachment" and prior.get("package_id") == package_id
                               and prior.get("assignment_revision") == assignment["assignment_revision"])
                if (not row.get("central") and (not prior or same_member) and not row.get("member_error")
                        and text_cell(fields, "工作包分组") == bundle and not fields.get("认领人")
                        and (text_cell(fields, "状态") or "open") == "open"):
                    selected.add(row[ID_COLUMNS["demands"]])
        selected = sorted(selected)
    results = []
    for demand_id in dict.fromkeys(selected):
        try:
            validate_demand_id(demand_id)
            with FileLock(root, ["package-work", task["id"]]):
                actor, task, assignment = local_binding(root, board, config, package_id)
                with closing(tasks._connect(root, True)) as c:
                    live = tasks._row(c, "work_tasks", task["id"])
                    require_board_operation(c, live, task)
                facts = member_facts(board, config, assignment, demand_id, child_fields.get(demand_id))
                event = worker_event(root, board, task["id"], assignment, "member", facts)
                publish_worker(board, "demands", demand_id, "member", event)
                with tasks.transaction(root) as c:
                    live = tasks._row(c, "work_tasks", task["id"])
                    require_board_operation(c, live, task)
                    _event_once(c, live, actor, "central-package-member", event)
            results.append({"demand_id": demand_id, "status": "attached", "receipt": event})
        except (DemandError, ValueError, OSError) as exc:
            results.append({"demand_id": demand_id, "status": "pending", "reason": str(exc)})
    return {"status": "partial" if any(r["status"] == "pending" for r in results) else "attached",
            "task_id": task["id"], "members": results}


def require_board_operation(c, live, expected, *, states=("active",)):
    if live["revision"] != expected["revision"] or live["state"] not in states or fenced(c, live["id"]):
        raise DemandConflictError("Original task changed, paused or handed off before board update")


def heartbeat(root, board, config, package_id):
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        actor, task, assignment = local_binding(root, board, config, package_id)
        with closing(tasks._connect(root, True)) as c:
            live = tasks._row(c, "work_tasks", ident)
            require_board_operation(c, live, task)
        minute = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
        event = worker_event(root, board, ident, assignment, "heartbeat",
                             {"observed_at": minute, "lead": lead_identity(actor)})
        publish_worker(board, "packages", package_id, "heartbeat", event)
    return {"status": "recorded", "task_id": ident, "receipt": event}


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
    from harness_scope import projection
    from task_ledger.sessions import summary

    is_stage = kind == "stage_delivery"
    ident = task_id(board.id, package_id)
    if kind == "request":
        validate_demand_id(args.review_id)
        facts = {"review_id": args.review_id, "question": tasks._text(args.question, "Original question"),
                 "basis": locator(args.basis_ref, "Original review basis")}
        if bool(args.proposed_plan) != bool(args.proposed_plan_ref):
            raise ValueError("A proposed plan needs both the exact snapshot file and its shared reference")
        if args.proposed_plan:
            facts["proposed_plan"] = {
                "url": locator(args.proposed_plan_ref, "Proposed plan snapshot"),
                "sha256": reference(root, args.proposed_plan)["sha256"],
            }
        table, identity = "reviews", args.review_id
    else:
        evidence = reference(root, args.evidence)
        facts = {"result_ref": locator(args.result_ref, "Delivery"),
                 "evidence_sha256": evidence["sha256"], "summary": args.summary or summary(evidence["path"]),
                 "members": delivery_members(root, evidence["path"])}
        if args.pending_dependency and not is_stage:
            raise ValueError("Pending dependencies require a stage delivery")
        table, identity = "packages", package_id
    event_kind = f"central-package-{kind}"
    with FileLock(root, ["package-work", ident]):
        actor, task, assignment = local_binding(root, board, config, package_id, require_active=kind == "request")
        with closing(tasks._connect(root, True)) as c:
            live = tasks._row(c, "work_tasks", ident)
            require_board_operation(c, live, task, states=("active", "completed"))
            facts["plan_revision"] = live["plan_revision"]
            if kind != "request":
                remaining = projection(c, root, ident, compact=True)["remaining_scope"]
                if is_stage:
                    facts.update(remaining_scope=remaining,
                                 pending_dependencies=tasks._list(args.pending_dependency, "Pending dependencies"))
                elif remaining:
                    raise DemandConflictError("Resolve the remaining original scope or use --stage")
        old = board.observed(table, identity, kind)
        if is_stage and old and old["assignment_revision"] == assignment["assignment_revision"]:
            with closing(tasks._connect(root, True)) as c:
                pending_stage = not delivery_record(c, ident, old["receipt_id"])
        else:
            pending_stage = False
        if pending_stage:
            original_keys = ("result_ref", "evidence_sha256", "summary", "members", "pending_dependencies")
            if any(old.get(key) != facts[key] for key in original_keys):
                raise DemandConflictError("Reconcile the original stage delivery before sending a new one")
            facts.update(plan_revision=old["plan_revision"], remaining_scope=old["remaining_scope"])
        event = worker_event(root, board, ident, assignment, kind, facts)
        if pending_stage and old != event:
            raise DemandConflictError("The observed stage differs from the retained original attempt")
        if kind != "request":
            with closing(tasks._connect(root, True)) as c:
                confirmed = delivery_record(c, ident, event["receipt_id"])
        else:
            confirmed = None
        if confirmed:
            if (kind == "delivery" and old and old.get("assignment_revision") == event["assignment_revision"]
                    and old.get("receipt_id") != event["receipt_id"]):
                raise DemandConflictError("A newer delivery is already recorded on the board; do not replay an earlier delivery receipt")
        else:
            if is_stage:
                final = board.observed("packages", package_id, "delivery")
                if final and final["assignment_revision"] == event["assignment_revision"] and old != event:
                    raise DemandConflictError("The current assignment already has a whole-package delivery")
            if kind == "delivery" and old and old != event and old["assignment_revision"] == event["assignment_revision"]:
                with closing(tasks._connect(root, True)) as c:
                    prior = [d for d in indexed_decisions(c, ident) if d["status"] == "active"
                             and d["details"].get("delivery_receipt_id") == old["receipt_id"]]
                if not prior or prior[-1]["statement"] != "returned":
                    raise DemandConflictError("A different delivery requires the central return of the original receipt")
            publish_worker(board, table, identity, kind, event)
            record = {"receipt": event}
            if kind != "request":
                record["evidence_ref"] = evidence
            with tasks.transaction(root) as c:
                live = tasks._row(c, "work_tasks", ident)
                require_board_operation(c, live, task, states=("active", "completed"))
                _event_once(c, live, actor, event_kind, record)
        result = {"status": {"request": "requested", "stage_delivery": "partially_delivered", "delivery": "delivered"}[kind],
                  "task_id": ident, "receipt": event}
        if kind != "request" and getattr(board, "native", False):
            result["review_id"] = request_delivery_review(root, board, ident, assignment, event)
    return result


def delivery_record(c, ident, receipt_id):
    saved = c.execute(
        """SELECT payload_json FROM work_task_events WHERE task_id=?
           AND kind IN ('central-package-delivery', 'central-package-stage_delivery')
           AND json_extract(payload_json, '$.receipt.receipt_id')=?""", (ident, receipt_id),
    ).fetchone()
    return json.loads(saved[0]) if saved else None


def request_delivery_review(root, board, ident, assignment, delivery):
    review_id = f"delivery-{delivery['receipt_id']}"
    event = worker_event(root, board, ident, assignment, "request", {
        "review_id": review_id, "request_kind": "delivery", "delivery_kind": delivery["operation"],
        "delivery_receipt_id": delivery["receipt_id"], "plan_revision": delivery["plan_revision"],
        "basis": delivery["result_ref"],
        "question": "核收阶段交付" if delivery["operation"] == "stage_delivery" else "核收整包交付",
        "remaining_scope": delivery.get("remaining_scope", []),
        "pending_dependencies": delivery.get("pending_dependencies", []),
    })
    publish_worker(board, "reviews", review_id, "request", event)
    return review_id


def package_documents(board, row, assignment):
    fields = row.get("fields", {})
    supplement, note = supplement_input(fields)
    plan = (object_cell(fields, "plan_doc_json") if isinstance(board, FeishuPackageBoard)
            else board.observed("packages", assignment["package_id"], "plan_doc"))
    if plan and plan.get("assignment_revision") != assignment["assignment_revision"]:
        plan = None
    if plan:
        facts = {key: value for key, value in plan.items() if key not in ("receipt_id", "recorded_at")}
        if (plan.get("package_id") != assignment["package_id"] or plan.get("board_id") != board.id
                or plan.get("operation") != "plan_doc" or plan.get("holder") != assignment.get("lead")
                or plan.get("receipt_id") != fingerprint(facts)):
            raise DemandConflictError("Plan document pointer does not match the original holder and receipt")
        locator(plan.get("url"), "Plan document")
        locator(plan.get("snapshot_ref"), "Plan snapshot")
        revision(plan.get("revision"), "Plan document")
    return {"supplement_ref": locator(supplement, "Central supplement") if supplement else None,
            "supplement_note": note, "latest_plan_doc": plan,
            "plan_doc_ref": plan["url"] if plan else None,
            "plan_doc_sha256": plan["sha256"] if plan else None}


def package_guidance(board, config, assignment, rows):
    notices = []
    for row in rows:
        # Historical notes and approvals retain their old interpretation.
        if row.get("central_error"):
            continue
        data = object_cell(row.get("fields", {}), "decision_json") or {}
        notice = data.get("central_guidance")
        if not isinstance(notice, dict) or notice.get("package_id") != assignment["package_id"]:
            continue
        if (row.get("central") or object_cell(row["fields"], "request_json")
                or not row.get("record_id") or notice.get("review_id") != row["review_id"]
                or notice.get("board_id") != board.id
                or notice.get("assignment_revision") != assignment["assignment_revision"]
                or notice.get("decided_by") not in config["central_principals"]):
            continue
        locator(notice.get("url"), "Central guidance")
        tasks._text(notice.get("note"), "Central guidance text")
        notices.append({**notice, "record_id": row["record_id"]})
    return notices


def record_documents(root, board, config, actor, task, assignment, rows=None):
    row = need(board.rows("packages"), "packages", assignment["package_id"])
    payload = package_documents(board, row, assignment)
    payload.update(brief_ref=assignment["brief_ref"], assignment_revision=assignment["assignment_revision"],
                   central_guidance=package_guidance(board, config, assignment,
                                                     board.rows("reviews") if rows is None else rows))
    snapshot = frozen_record(root, task["id"], "document-index", payload)
    with tasks.transaction(root) as c:
        live = tasks._row(c, "work_tasks", task["id"])
        if (tasks.native_key(live["owner_actor"]) != tasks.native_key(actor)
                or fenced(c, live["id"])):
            return
        prior = c.execute("""SELECT payload_json FROM work_task_events WHERE task_id=?
                            AND kind='central-package-documents' ORDER BY id DESC LIMIT 1""", (live["id"],)).fetchone()
        if not prior or json.loads(prior[0])["source_ref"]["sha256"] != snapshot["sha256"]:
            tasks._event(c, live, "central-package-documents", actor, {**payload, "source_ref": snapshot})


def update_plan_doc(root, board, config, package_id, args):
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        actor, task, assignment = local_binding(root, board, config, package_id)
        doc = locator(args.url, "Plan document")
        snapshot = locator(args.snapshot_ref, "Plan snapshot")
        if doc == snapshot:
            raise ValueError("The editable plan and immutable snapshot need distinct references")
        event = worker_event(root, board, ident, assignment, "plan_doc", {
            "url": doc, "snapshot_ref": snapshot, "revision": revision(args.revision, "Plan document"),
            "sha256": reference(root, args.local_mirror)["sha256"], "holder": assignment["lead"],
            "updated_by": lead_identity(actor),
            "summary": tasks._text(args.summary, "Plan revision summary"),
        })
        publish_worker(board, "packages", package_id, "plan_doc", event)
        record_documents(root, board, config, actor, task, assignment)
        return {"status": "published", "task_id": ident, "receipt": event}


def publish_guidance(root, board, config, package_id, args):
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("Central guidance publication requires a native Feishu board")
    principal = require_central_actor(root, config, args.as_principal)
    row = need(board.rows("packages"), "packages", package_id)
    assignment = published_package(board, row, config)
    if assignment["state"] not in ("open", "assigned"):
        raise DemandConflictError("Central guidance needs an active assignment")
    validate_demand_id(args.guidance_id)
    value = {"board_id": board.id, "package_id": package_id, "review_id": args.guidance_id,
             "assignment_revision": assignment["assignment_revision"], "decided_by": principal,
             "url": locator(args.ref, "Central guidance"),
             "note": tasks._text(args.note, "Central guidance text")}
    token = str(uuid.UUID(hex=fingerprint([board.source, args.guidance_id])[:32], version=4))
    board.publish_guidance(value, token)
    return {"status": "published", "guidance": value}


def scope_dispositions(items, required_scope):
    if not isinstance(items, list):
        raise ValueError("Scope dispositions must be an array")
    seen = set()
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"scope_id", "action", "reason", "replacement_ref"}:
            raise ValueError("Invalid scope disposition fields")
        sid = tasks._text(item.get("scope_id"), "Disposition scope ID")
        action = item.get("action")
        if sid in seen or sid in required_scope or action not in ("cancel", "replace", "reduce", "redirect"):
            raise ValueError("A disposition must name a distinct item removed from the approved scope")
        seen.add(sid)
        entry = {"scope_id": sid, "action": action, "reason": tasks._text(item.get("reason"), "Scientific reason")}
        if action in ("replace", "redirect") or "replacement_ref" in item:
            entry["replacement_ref"] = locator(item.get("replacement_ref"), "Verified replacement or accepted handoff")
        result.append(entry)
    return result


def decide_native_review(root, board, config, package_id, args):
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("This command records a decision on a native Feishu Reviews row")
    validate_demand_id(args.review_id)
    principal = require_central_actor(root, config, args.as_principal)
    row = need(board.rows("reviews"), "reviews", args.review_id)
    request = object_cell(row["fields"], "request_json")
    if (not request or request.get("board_id") != board.id or request.get("review_id") != args.review_id
            or request.get("package_id") != package_id):
        raise DemandConflictError("The review must cite the exact original request or delivery")
    approval = None
    if args.plan or args.plan_sha256:
        if args.action != "approved" or (args.scope is None and not args.empty_scope):
            raise ValueError("An approved plan needs --scope or --empty-scope")
        scope = tasks._list(args.scope or [], "Centrally approved scope")
        if args.plan_sha256:
            if not args.plan_ref or not args.verified_plan:
                raise ValueError("Provide the original shared snapshot reference and the inspected snapshot file")
            original = request.get("proposed_plan")
            expected = {"url": locator(args.plan_ref, "Approved plan snapshot"), "sha256": args.plan_sha256}
            if (not re.fullmatch(r"[a-f0-9]{64}", args.plan_sha256) or original != expected
                    or reference(root, args.verified_plan)["sha256"] != args.plan_sha256):
                raise DemandConflictError("The inspected plan does not match the exact original review request")
            approval = {"plan_sha256": args.plan_sha256, "plan_ref": expected["url"], "required_scope": scope}
        else:
            digest = reference(root, args.plan)["sha256"]
            original = request.get("proposed_plan")
            if original and original.get("sha256") != digest:
                raise DemandConflictError("The local plan differs from the exact original review request")
            approval = {"plan_sha256": digest, "required_scope": scope}
        if args.dispositions:
            items = json.loads(Path(reference(root, args.dispositions)["path"]).read_bytes())
            approval["scope_dispositions"] = scope_dispositions(items, scope)
    elif args.scope is not None or args.empty_scope or args.plan_ref or args.verified_plan or args.dispositions:
        raise ValueError("A scope change requires an exact plan")
    comment = tasks._text(args.comment, "Original central decision").strip()
    result = board.decide_review(row, request, principal, args.action, comment, approval)
    return {"status": "decided", "decision": result}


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

    statuses = []
    with FileLock(root, ["package-work", task_id(board.id, package_id)]):
        actor, task, assignment = local_binding(root, board, config, package_id, require_active=False)
        rows = board.rows("reviews")
        record_documents(root, board, config, actor, task, assignment, rows)
    for row in rows:
        rid = row[ID_COLUMNS["reviews"]]
        if row.get("central_error"):
            request = board.observed("reviews", rid, "request")
            if request and request.get("package_id") == package_id:
                statuses.append({"review_id": rid, "status": "conflict", "reason": row["central_error"]})
            continue
        value = row.get("central")
        if not isinstance(value, dict) or value.get("package_id") != package_id:
            continue
        validate_demand_id(rid)
        try:
            value = trusted_record(row, "Reviews", config["central_principals"])
            if value.get("review_id") != rid or value.get("board_id") != board.id:
                raise DemandConflictError("Wrong source binding")
            number = revision(value.get("revision"), "Central decision")
            original_text = tasks._text(value.get("original_text"), "Central decision text")
        except (DemandError, ValueError) as exc:
            statuses.append({"review_id": rid, "status": "conflict", "reason": str(exc)})
            continue
        action = value.get("action")
        if action not in ("approved", "declined", "returned", "accepted"):
            statuses.append({"review_id": rid, "status": "conflict", "reason": "unknown decision action"})
            continue
        request = board.observed("reviews", rid, "request")
        package_decision = action in ("returned", "accepted")
        target_id = value.get("delivery_receipt_id" if package_decision else "request_receipt_id")
        source = frozen_record(root, task["id"], "central-decision", {"record_id": row["record_id"], "decision": value})
        key = f"central-review:{fingerprint([board.id, package_id, rid, number])}"
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", task["id"])
            if tasks.native_key(live["owner_actor"]) != tasks.native_key(actor):
                raise DemandConflictError("The local lead changed before indexing the decision")
            target = request
            if package_decision:
                original_delivery = delivery_record(c, task["id"], target_id)
                target = original_delivery["receipt"] if original_delivery else None
                if target:
                    current_board = board.observed("packages", package_id, target["operation"])
                    reviewed_stage = (target["operation"] == "stage_delivery" and request
                                      and request.get("request_kind") == "delivery"
                                      and request.get("delivery_receipt_id") == target_id
                                      and request.get("delivery_kind") == target["operation"])
                    if current_board != target and not reviewed_stage:
                        target = None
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
            active = active and not fenced(c, live["id"])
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
                            "original_text": original_text,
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
    scope = tasks._list(approval.get("required_scope"), "Centrally approved scope")
    dispositions = scope_dispositions(approval.get("scope_dispositions", []), scope)
    removed = set(json.loads(task["required_scope_json"])) - set(scope)
    if approval.get("plan_ref") or "scope_dispositions" in approval:
        if {entry["scope_id"] for entry in dispositions} != removed:
            tasks._fail("central_disposition_scope", "Each removed commitment needs one central disposition", task["id"])
    return scope, [{**entry, "decision_id": decision_id, "decided_by": decision["decided_by"],
                    "source_ref": selected["source_ref"]} for entry in dispositions]


def package_view(c, ident):
    item = binding(c, ident)
    if item is None:
        return None
    task = tasks._row(c, "work_tasks", ident)
    decisions = [d for d in indexed_decisions(c, ident) if d["status"] == "active"
                 and d["details"].get("assignment_revision") == item["assignment_revision"]
                 and d["details"].get("plan_revision") == task["plan_revision"]]
    deliveries = {}
    for row in c.execute(
        """SELECT kind, payload_json FROM work_task_events WHERE task_id=?
           AND kind IN ('central-package-delivery', 'central-package-stage_delivery')
           AND json_extract(payload_json,'$.receipt.assignment_revision')=?
           AND json_extract(payload_json,'$.receipt.plan_revision')=? ORDER BY id""",
        (ident, item["assignment_revision"], task["plan_revision"]),
    ):
        deliveries[row["kind"]] = json.loads(row["payload_json"])
    delivered = deliveries.get("central-package-delivery")
    stage = deliveries.get("central-package-stage_delivery")
    result = [d for d in decisions if delivered
              and d["details"].get("delivery_receipt_id") == delivered["receipt"]["receipt_id"]]
    stage_result = [d for d in decisions if stage
                    and d["details"].get("delivery_receipt_id") == stage["receipt"]["receipt_id"]]
    status = "partially_delivered" if stage else "claimed"
    if delivered:
        status = result[-1]["statement"] if result else "delivered"
    docs = c.execute("""SELECT payload_json FROM work_task_events
                        WHERE task_id=? AND kind='central-package-documents'
                        AND json_extract(payload_json,'$.assignment_revision')=? ORDER BY id DESC LIMIT 1""",
                     (ident, item["assignment_revision"])).fetchone()
    document_index = json.loads(docs[0]) if docs else {}
    return {**item, **document_index, "status": status, "delivery": delivered, "stage_delivery": stage,
            "stage_review": stage_result[-1]["statement"] if stage_result else None, "current_decisions": decisions}


def check_handoff_ready(c, live):
    if live["state"] != "paused":
        raise DemandConflictError("Pause the original local task before handing off")
    requests = c.execute("SELECT id FROM work_requests WHERE task_id=?", (live["id"],))
    if any(tasks.pending_runs(c, request[0]) for request in requests):
        raise DemandConflictError("Reconcile original in-flight and unknown runs before handing off")
    from platform_review.submission import latest_results
    if any(item["state"] not in ("accepted", "rejected", "stopped_before_send") for item in latest_results(c, live["id"])):
        raise DemandConflictError("Reconcile the original platform review attempt before handing off")


def handoff(root, board, config, package_id, args):
    evidence = reference(root, args.evidence)
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        actor, task, assignment = local_binding(root, board, config, package_id, require_active=False)
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", ident)
            check_handoff_ready(c, live)
            if live["revision"] != task["revision"]:
                raise DemandConflictError("Read the current original task before handing off")
            event = worker_event(root, board, ident, assignment, "handoff",
                                 {"evidence_sha256": evidence["sha256"],
                                  "previous_handoff_receipt": assignment.get("previous_handoff_receipt")})
            if fenced(c, ident) and not c.execute(
                    "SELECT 1 FROM work_task_events WHERE task_id=? AND kind='central-package-handoff' AND payload_json=?",
                    (ident, tasks._json(event))).fetchone():
                raise DemandConflictError("Reconcile the exact original handoff")
            _event_once(c, live, actor, "central-package-handoff", event)
        # A lost board acknowledgement must not roll back the old holder's stop.
        publish_worker(board, "packages", package_id, "handoff", event)
    return {"status": "handoff-ready", "task_id": task["id"], "receipt": event}


def local_offer(c, task, item):
    if task["state"] != "paused" or fenced(c, task["id"]):
        return None
    row = c.execute(
        """SELECT payload_json FROM work_task_events WHERE task_id=? AND kind='central-package-local-handoff-offer'
           ORDER BY id DESC LIMIT 1""", (task["id"],),
    ).fetchone()
    if row:
        event = json.loads(row[0])
        if (event["task_revision"] == task["revision"] and event["assignment_revision"] == item["assignment_revision"]
                and tuple(event["previous_lead"][key] for key in ("host", "kind", "id")) == tasks.native_key(task["owner_actor"])):
            return event
    return None


def offer_local_handoff(root, board, config, package_id, args):
    evidence = reference(root, args.evidence)
    successor = {"host": "codex", "kind": "thread", "id": tasks._text(args.successor_thread, "Successor thread").strip()}
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        actor, task, assignment = local_binding(root, board, config, package_id, require_active=False)
        if successor == lead_identity(actor):
            raise ValueError("Choose a different observed Codex thread")
        with tasks.transaction(root) as c:
            live = tasks._row(c, "work_tasks", ident)
            require_board_operation(c, live, task, states=("paused",))
            check_handoff_ready(c, live)
            event = worker_event(root, board, ident, assignment, "local-handoff-offer", {
                "previous_lead": lead_identity(actor), "successor": successor, "task_revision": live["revision"],
                "evidence_ref": evidence,
            })
            if local_offer(c, live, binding(c, ident)) != event:
                tasks._event(c, live, "central-package-local-handoff-offer", actor, event)
    return {"status": "handoff-offered", "task_id": ident, "receipt": event}


def accept_local_offer(root, ident, actor, offer):
    with tasks.transaction(root) as c:
        live = tasks._row(c, "work_tasks", ident)
        item = binding(c, ident)
        if local_offer(c, live, item) != offer or offer["successor"] != lead_identity(actor):
            raise DemandConflictError("The original lead must authorize this exact same-machine continuation")
        check_handoff_ready(c, live)
        tasks.evidence_ref(root, offer["evidence_ref"])
        local = tasks._touch(c, live, owner_actor=tasks.actor_key(actor))
        if "task_lead" not in tasks._roles(c, actor):
            tasks.apply(c, root, "grant-role", actor, {
                "id": ident, "actor": actor, "org_role": "task_lead", "evidence_ref": offer["evidence_ref"],
            })
        tasks._event(c, local, BINDING, actor, {**item, "local_lead": offer["successor"],
                                              "local_handoff_receipt": offer["receipt_id"]})


def write_block_detail(c, root, ident, objects=()):
    """Apply the central writer fence at native side-effect boundaries, returning (code, detail)."""
    item = binding(c, ident)
    if item is None:
        return None, None
    if fenced(c, ident):
        return "original_package_handed_off", None
    try:
        board, config = open_package_board(root)
        row, active = assigned_package(board, config, item["package_id"], check_handoff=False, scoped_journal=True)
        if (row["record_id"] != item["record_id"] or frozen_assignment(root, item) != active or board.id != item["board_id"]
                or item["source_key"] != fingerprint(board.source) or item["machine"] != config["host_id"]
                or active["assignment_revision"] != item["assignment_revision"] or active["lead"] != item["lead"]):
            return "central_assignment_changed", None
        targets = tuple(dict.fromkeys(tail.partition("/")[0].lower() for key in objects if (tail := key.partition("/")[2])))
        if targets:
            demands = board.writer_demands(targets) if isinstance(board, FeishuPackageBoard) else board.rows("demands")
            coordination = [value for _, value in _coordination_rows(demands, config)]
            invalid_targets = {(text_cell(row["fields"], "目标UUID@版本") or "").split("@")[0].lower()
                               for row in demands if row.get("member_error")}
            # The board may have applied a member write whose response and local ledger event are still pending.
            board_targets = {str(event.get("target_uuid") or "").lower() for row in demands if (event := row.get("member"))
                             and event.get("origin") == "bundle_attachment"
                             and event.get("board_id") == board.id and event.get("package_id") == item["package_id"]}
            for target in targets:
                if target in invalid_targets:
                    return "central_assignment_unverified", f"Invalid member metadata on board for {target}"
                records = [r for r in coordination if str(r.get("target_uuid", "")).lower() == target]
                owners = {r["writer_package_id"] for r in records if r.get("writer_package_id")}
                if any(r.get("write_state") == "reconciling" for r in records):
                    return "central_original_effect_unknown", None
                if owners and owners != {item["package_id"]}:
                    return "central_object_writer_conflict", None
                observed = c.execute(
                    """SELECT 1 FROM work_task_events WHERE task_id=? AND kind='central-package-member'
                       AND json_extract(payload_json,'$.origin')='bundle_attachment'
                       AND lower(json_extract(payload_json,'$.target_uuid'))=?""", (ident, target),
                ).fetchone()
                if (observed or target in board_targets) and owners != {item["package_id"]}:
                    return "central_object_writer_unassigned", None
    except (DemandError, OSError, ValueError, KeyError) as exc:
        return "central_assignment_unverified", f"{type(exc).__name__}: {exc}"
    return None, None


def write_block(c, root, ident, objects=()):
    """Apply the central writer fence at native side-effect boundaries."""
    return write_block_detail(c, root, ident, objects)[0]


def add_parsers(sub):
    sub.add_parser("list-packages", help="List published whole packages and their current holders")
    sub.add_parser("package-identity", help="Show this observed session and the configured Workbench machine ID")
    assign = sub.add_parser("assign-package", help="Seal the native assignment with its exact local brief")
    assign.add_argument("package_id")
    assign.add_argument("--brief", type=Path)
    publish = sub.add_parser("publish-package", help="Preflight or open an explicit cross-group package")
    publish.add_argument("package_id")
    publish.add_argument("--purpose")
    publish.add_argument("--brief-ref")
    publish.add_argument("--brief", type=Path, help="Verified snapshot of the original shared brief")
    publish.add_argument("--acceptance")
    publish.add_argument("--demands-file", type=Path)
    publish.add_argument("--work-bundle")
    publish.add_argument("--allow-bundle-expansion", action="store_true")
    publish.add_argument("--prerequisite", action="append", default=[])
    publish.add_argument("--ack-pending-dep", action="append", default=[])
    publish.add_argument("--as-principal")
    publish.add_argument("--allow-stale-tools", action="store_true", help="Proceed even if cached upstream CLI/Skill checks report updates")
    publish.add_argument("--refresh-updates", action="store_true", help="Force-refresh the 24h upstream CLI/Skill freshness cache")
    mode = publish.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only preflight (default)")
    mode.add_argument("--apply", action="store_true", help="Open the package after readback of each exact member")
    mode.add_argument("--abort-staged", action="store_true", help="Release only this operator's unopened publication")
    claim_cli = sub.add_parser("claim-package", help="Claim an open whole package or resume its original task")
    claim_cli.add_argument("package_id")
    claim_cli.add_argument("--brief", type=Path, help="Local original for an assignment with a published SHA-256")
    claim_cli.add_argument("--allow-stale-tools", action="store_true", help="Proceed even if cached upstream CLI/Skill checks report updates")
    claim_cli.add_argument("--refresh-updates", action="store_true", help="Force-refresh the 24h upstream CLI/Skill freshness cache")
    extend = sub.add_parser("expand-package", help="Attach demands or register a child under the original assignment")
    extend.add_argument("package_id")
    extend.add_argument("--demand", action="append", default=[])
    extend.add_argument("--new", help="Stable child key in this package")
    extend.add_argument("--title")
    extend.add_argument("--target-type", choices=("flow", "process"))
    extend.add_argument("--scope-summary")
    pulse = sub.add_parser("heartbeat-package", help="Record the current lead's activity on the original package")
    pulse.add_argument("package_id")
    review = sub.add_parser("review-request", help="Send a request to the central Reviews table")
    review.add_argument("package_id")
    review.add_argument("--review-id", required=True)
    review.add_argument("--question", required=True)
    review.add_argument("--basis-ref", required=True)
    review.add_argument("--proposed-plan", type=Path)
    review.add_argument("--proposed-plan-ref")
    decide = sub.add_parser("review-decide", help="Record a native review or bind an approved scope to exact plan bytes")
    decide.add_argument("package_id")
    decide.add_argument("--review-id", required=True)
    decide.add_argument("--as-principal")
    decide.add_argument("--action", choices=("approved", "declined", "accepted", "returned"), required=True)
    decide.add_argument("--comment", required=True)
    plan = decide.add_mutually_exclusive_group()
    plan.add_argument("--plan", type=Path)
    plan.add_argument("--plan-sha256")
    decide.add_argument("--plan-ref")
    decide.add_argument("--verified-plan", type=Path, help="Exact snapshot opened from the original cross-host reference")
    decide.add_argument("--dispositions", type=Path)
    scope = decide.add_mutually_exclusive_group()
    scope.add_argument("--scope", action="append")
    scope.add_argument("--empty-scope", action="store_true")
    doc = sub.add_parser("update-plan-doc", help="Publish the original lead's exact shared plan revision")
    doc.add_argument("package_id")
    doc.add_argument("--url", required=True)
    doc.add_argument("--snapshot-ref", required=True)
    doc.add_argument("--revision", type=int, required=True)
    doc.add_argument("--local-mirror", type=Path, required=True)
    doc.add_argument("--summary", required=True)
    guidance = sub.add_parser("publish-guidance", help="Record a central supplement without changing the assignment")
    guidance.add_argument("package_id")
    guidance.add_argument("--as-principal")
    guidance.add_argument("--guidance-id", required=True)
    guidance.add_argument("--ref", required=True)
    guidance.add_argument("--note", required=True)
    sync_cli = sub.add_parser("sync", help="Read central decisions for the exact package and revision")
    sync_cli.add_argument("--package", dest="package_id", required=True)
    deliver = sub.add_parser("deliver-package", help="Record a whole-package or staged delivery")
    deliver.add_argument("package_id")
    deliver.add_argument("--result-ref", required=True)
    deliver.add_argument("--summary")
    deliver.add_argument("--evidence", type=Path, required=True)
    deliver.add_argument("--stage", action="store_true")
    deliver.add_argument("--pending-dependency", action="append", default=[])
    release = sub.add_parser("prepare-handoff", help="Publish a handoff after the original task is paused and reconciled")
    release.add_argument("package_id")
    release.add_argument("--evidence", type=Path, required=True)
    continuation = sub.add_parser("handoff-local-package", help="Offer the paused package to a named thread on this machine")
    continuation.add_argument("package_id")
    continuation.add_argument("--successor-thread", required=True)
    continuation.add_argument("--evidence", type=Path, required=True)


def dispatch(root, adapter, args):
    if args.command == "package-identity":
        actor = tasks.verified_actor(root)
        return {"lead": lead_identity(actor), "machine": workbench_host_id(root)}
    board, config = open_package_board(root, adapter)
    if args.command == "list-packages":
        result = []
        rows = board.rows("packages")
        offers = [row["central"] for row in rows if (row.get("central") or {}).get("state") == "open"]
        snapshot = board.claim_snapshot() if offers else None
        demands_rows = board.rows("demands") if any(offer.get("publication") for offer in offers) else None
        for row in rows:
            value = row.get("central")
            if row.get("central_error"):
                result.append({"package_id": row["package_id"], "status": "unavailable", "reason": row["central_error"]})
            elif value and value.get("state") in ("open", "assigned"):
                try:
                    _, active = assigned_package(board, config, row["package_id"], allow_open=True,
                                                 rows=rows, snapshot=snapshot, demands_rows=demands_rows)
                    status = "held" if active["state"] == "open" and active.get("lead") else active["state"]
                    result.append({"package_id": row["package_id"], "status": status,
                                   **package_documents(board, row, active),
                                   **{k: active.get(k) for k in ("purpose", "required_scope", "acceptance", "brief_ref", "lead", "machine")}})
                except (DemandError, ValueError) as exc:
                    result.append({"package_id": row["package_id"], "status": "unavailable", "reason": str(exc)})
        return {"packages": result}
    validate_demand_id(args.package_id)
    ident = args.package_id
    if args.command == "assign-package":
        return seal_native_assignment(root, board, config, ident, args.brief)
    if args.command == "publish-package":
        from central_publication import publish_package
        freshness = None
        if not args.abort_staged:
            from check_upstream_updates import enforce_freshness_gate, freshness_summary
            freshness = enforce_freshness_gate(
                root,
                operation="publish-package",
                allow_stale=getattr(args, "allow_stale_tools", False),
                force_refresh=getattr(args, "refresh_updates", False),
            )
        result = publish_package(root, board, config, ident, args)
        if freshness and freshness.get("status") != "not_configured":
            result = {**result, "upstream_freshness": freshness_summary(freshness)}
        return result
    if args.command == "claim-package":
        from check_upstream_updates import enforce_freshness_gate, freshness_summary
        freshness = enforce_freshness_gate(
            root,
            operation="claim-package",
            allow_stale=getattr(args, "allow_stale_tools", False),
            force_refresh=getattr(args, "refresh_updates", False),
        )
        result = claim(root, board, config, ident, args.brief)
        if freshness.get("status") != "not_configured":
            result = {**result, "upstream_freshness": freshness_summary(freshness)}
        return result
    if args.command == "expand-package":
        return expand(root, board, config, ident, args)
    if args.command == "heartbeat-package":
        return heartbeat(root, board, config, ident)
    if args.command == "review-request":
        return submit(root, board, config, ident, args, kind="request")
    if args.command == "deliver-package":
        return submit(root, board, config, ident, args, kind="stage_delivery" if args.stage else "delivery")
    if args.command == "review-decide":
        return decide_native_review(root, board, config, ident, args)
    if args.command == "update-plan-doc":
        return update_plan_doc(root, board, config, ident, args)
    if args.command == "publish-guidance":
        return publish_guidance(root, board, config, ident, args)
    if args.command == "sync":
        return sync(root, board, config, ident)
    if args.command == "prepare-handoff":
        return handoff(root, board, config, ident, args)
    if args.command == "handoff-local-package":
        return offer_local_handoff(root, board, config, ident, args)
    raise ValueError("Unknown package command")
