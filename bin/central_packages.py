"""Host-agnostic package board operations backed by Feishu Bitable and workbench ledger."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import uuid

from dataset_checks.references import UUID, VERSION
from demand_adapters.base import DemandConflictError, DemandError, normalize_item
from demand_adapters.package_board import (
    ID_COLUMNS,
    FeishuPackageBoard,
    need,
    object_cell,
    open_package_board,
    publish_worker,
    workbench_host_id,
)
from demand_adapters.package_fields import encode_columns, json_cell, number_cell, supplement_input, text_cell
from demand_archive import fingerprint, validate_demand_id
from execution_lease import FileLock
import ledger
from workspace_files import scientific_path, sha256_file

OPERATIONS = (
    "list-packages",
    "package-identity",
    "bind-package-demands",
    "claim-package",
    "expand-package",
    "heartbeat-package",
    "review-request",
    "review-decide",
    "update-plan-doc",
    "publish-guidance",
    "sync",
    "deliver-package",
)


def task_id(board_id: str, package_id: str) -> str:
    return f"pkg-{package_id}-{fingerprint([board_id, package_id])[:8]}"


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value.strip()


def _str_list(value: Any, label: str, *, nonempty: bool = False) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError(f"{label} must be a list of non-empty strings.")
    if nonempty and not value:
        raise ValueError(f"{label} must not be empty.")
    return [x.strip() for x in value]


def locator(value: Any, label: str) -> str:
    text = _text(value, label)
    uri = urlsplit(text)
    if uri.scheme != "https" or not uri.hostname or uri.username or uri.password:
        raise ValueError(f"{label} must be an accessible HTTPS reference")
    return text


def revision(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} must be a positive revision")
    return value


def _caller_identity(root: Path) -> dict[str, str]:
    tag = ledger.passive_caller_tag()
    host, _, ident = tag.partition(":")
    return {"host": host, "kind": "caller", "id": ident or tag}


def trusted_record(row: dict[str, Any], table: str, principals: list[str]) -> dict[str, Any]:
    if row.get("central_error"):
        raise DemandConflictError(row["central_error"])
    if not row.get("record_id"):
        raise DemandConflictError(f"{table} row needs a stable source record ID")
    record = row.get("central")
    if not isinstance(record, dict) or (principals and record.get("decided_by") not in principals):
        raise DemandConflictError(f"{table} row lacks a valid central assignment record")
    return record


def published_package(board: Any, row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    principals = list(config.get("central_principals") or [])
    if isinstance(board, FeishuPackageBoard) and board.native and (row.get("central") or {}).get("state") == "open":
        principals = [*principals, board.publication_source]
    assignment = trusted_record(row, "Packages", principals)
    closed = assignment.get("bundle_expansion_close")
    if isinstance(closed, dict) and isinstance(closed.get("assignment"), dict):
        if not config.get("central_principals") or closed.get("decided_by") in config.get("central_principals", []):
            return closed["assignment"]
    return assignment


def claim_key(assignment: dict[str, Any]) -> str:
    return "wb-claim-" + fingerprint([assignment["package_id"], assignment["assignment_revision"]])


def offer_fingerprint(row: dict[str, Any], value: dict[str, Any]) -> str:
    return fingerprint([row["record_id"], value])


def with_holder(row: dict[str, Any], value: dict[str, Any], owner: dict[str, Any] | None) -> dict[str, Any]:
    if owner:
        if (
            owner.get("package_id") != value["package_id"]
            or owner.get("board_id") != value["board_id"]
            or owner.get("assignment_revision") != value["assignment_revision"]
        ):
            raise DemandConflictError("The published package changed after reservation; reconcile the holder.")
        return {**value, "lead": owner.get("lead"), "machine": owner.get("machine")}
    return value


def assigned_package(
    board: Any,
    config: dict[str, Any],
    package_id: str,
    *,
    allow_open: bool = False,
    rows: list[dict[str, Any]] | None = None,
    snapshot: Any = None,
    scoped_journal: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    row = need(board.rows("packages", identities=[package_id]) if rows is None else rows, "packages", package_id)
    value = published_package(board, row, config)
    if value.get("package_id") != package_id or value.get("board_id") != board.id:
        raise DemandConflictError("Central assignment does not bind this board and package")
    revision(value.get("assignment_revision"), "Central assignment")
    if value.get("state") == "open":
        key = claim_key(value)
        if snapshot is None and scoped_journal and isinstance(board, FeishuPackageBoard):
            snapshot = board.claim_snapshot_for(key, row)
        owner = board.reservation(key, anchor=row["record_id"], snapshot=snapshot)
        if owner is None and not allow_open:
            raise DemandConflictError("Claim the open package first")
        value = with_holder(row, value, owner)
    elif value.get("state") != "assigned":
        raise DemandConflictError("Central package is not currently assigned")
    return row, value


def worker_event(
    root: Path,
    board: Any,
    ident: str,
    assignment: dict[str, Any],
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    facts = {
        "board_id": board.id,
        "package_id": assignment["package_id"],
        "assignment_revision": assignment["assignment_revision"],
        "operation": operation,
        **payload,
    }
    receipt_id = fingerprint(facts)
    event = {"receipt_id": receipt_id, "recorded_at": datetime.now(timezone.utc).isoformat(), **facts}
    pkg_dir = Path(root).resolve() / "workspace" / "central-packages" / ident
    pkg_dir.mkdir(parents=True, exist_ok=True)
    path = pkg_dir / f"{operation}-{receipt_id[:16]}.json"
    if not path.exists():
        path.write_text(json.dumps(event, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return event


def package_documents(board: Any, row: dict[str, Any], assignment: dict[str, Any]) -> dict[str, Any]:
    fields = row.get("fields", {})
    supplement, note = supplement_input(fields)
    plan = (
        object_cell(fields, "plan_doc_json")
        if isinstance(board, FeishuPackageBoard)
        else board.observed("packages", assignment["package_id"], "plan_doc")
    )
    if plan and plan.get("assignment_revision") != assignment["assignment_revision"]:
        plan = None
    return {
        "supplement_ref": supplement,
        "supplement_note": note,
        "latest_plan_doc": plan,
        "plan_doc_ref": plan.get("url") if plan else None,
        "plan_doc_sha256": plan.get("sha256") if plan else None,
    }


def _collect_package_members(board: Any, package_id: str, assignment: dict[str, Any]) -> list[dict[str, Any]]:
    scope = set(assignment.get("required_scope") or [])
    work_bundle = assignment.get("work_bundle")
    members: list[dict[str, Any]] = []
    demands_rows = board.rows("demands")
    by_id: dict[str, dict[str, Any]] = {}
    for row in demands_rows:
        fields = row.get("fields") or {}
        did = str(row.get(ID_COLUMNS["demands"]) or text_cell(fields, ID_COLUMNS["demands"]) or "").strip()
        if not did:
            continue
        adapter = getattr(board, "adapter", None)
        if adapter is not None and hasattr(adapter, "_fields_dict_to_item"):
            norm = adapter._fields_dict_to_item(row.get("record_id"), fields)
        else:
            edges_raw = fields.get("需求边数")
            try:
                edges_val = int(edges_raw) if edges_raw not in (None, "") else None
            except (TypeError, ValueError):
                edges_val = None
            hints_raw = text_cell(fields, "文献/数据来源线索") or ""
            hints = [h.strip() for h in hints_raw.splitlines() if h.strip()] if hints_raw else []
            norm = normalize_item(
                {
                    "demand_id": did,
                    "title": text_cell(fields, "标题") or did,
                    "domain": text_cell(fields, "领域") or "",
                    "priority": text_cell(fields, "优先级") or "",
                    "status": text_cell(fields, "状态") or "open",
                    "target_type": text_cell(fields, "对象类型") or "process",
                    "target_ref": text_cell(fields, "目标UUID@版本") or "",
                    "demand_edges": edges_val,
                    "canonical_flow_id": text_cell(fields, "规范流ID") or "",
                    "build_wave": text_cell(fields, "建议执行波次") or "",
                    "closure_status": text_cell(fields, "闭环分类") or "",
                    "deliverable_type": text_cell(fields, "交付形态") or "",
                    "work_bundle": text_cell(fields, "工作包分组") or "",
                    "flow_status": text_cell(fields, "流就绪状态") or "",
                    "scc_id": text_cell(fields, "强连通簇SCC") or "",
                    "topo_level": text_cell(fields, "拓扑层级") or "",
                    "scope_summary": text_cell(fields, "范围说明") or "",
                    "acceptance_criteria": text_cell(fields, "验收标准") or "",
                    "source_hints": hints,
                    "external_id": row.get("record_id") or did,
                }
            )
        coord = row.get("central") or {}
        member_meta = row.get("member") or {}
        in_pkg = (
            did in scope
            or coord.get("package_id") == package_id
            or member_meta.get("package_id") == package_id
            or (work_bundle and text_cell(fields, "工作包分组") == work_bundle)
        )
        if in_pkg:
            norm["package_id"] = package_id
            by_id[did] = norm
    for did in sorted(set(scope) | set(by_id)):
        if did in by_id:
            members.append(by_id[did])
        else:
            members.append(normalize_item({"demand_id": did, "title": did, "target_type": "process", "status": "open", "external_id": did}))
    return members


def claim(root: Path, board: Any, config: dict[str, Any], package_id: str, brief_path: Path | None) -> dict[str, Any]:
    root = Path(root).resolve()
    caller = _caller_identity(root)
    machine = workbench_host_id(root)
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        row, assignment = assigned_package(board, config, package_id, allow_open=True)
        published = row["central"]
        if published.get("state") == "open" and not assignment.get("lead"):
            proposal = worker_event(
                root,
                board,
                ident,
                published,
                "self-claim",
                {"lead": caller, "machine": machine, "offer": offer_fingerprint(row, published)},
            )
            owner = board.reservation(claim_key(published), proposal, anchor=row["record_id"])
            assignment = with_holder(row, published, owner)

        if brief_path is not None:
            resolved_brief = scientific_path(root, brief_path)
            if published.get("brief_sha256") and sha256_file(resolved_brief) != published["brief_sha256"]:
                raise DemandConflictError("Local brief differs from the published central brief sha256.")

        ack = worker_event(
            root,
            board,
            ident,
            assignment,
            "claim",
            {"lead": assignment.get("lead") or caller, "machine": assignment.get("machine") or machine},
        )
        publish_worker(board, "packages", package_id, "claim", ack)

        members = _collect_package_members(board, package_id, assignment)
        ledger.upsert_task(
            root,
            ident,
            package_id=package_id,
            title=assignment.get("purpose"),
            scope={"required_scope": [m["demand_id"] for m in members], "brief_ref": assignment.get("brief_ref")},
            status="active",
        )

        import demand
        from flow_registry import DependencyGraphContext

        dep_ctx = DependencyGraphContext(root, all_demands=members)
        scaffolded: list[str] = []
        for item in members:
            did = item["demand_id"]
            run_dir = root / "workspace" / "runs" / did
            if not (run_dir / "demand.json").is_file():
                dep_report = dep_ctx.evaluate(item)
                demand._write_run_scaffold(root, item, dep_report=dep_report)
            ledger.upsert_unit(
                root,
                did,
                task_id=ident,
                title=item.get("title"),
                run_dir=f"workspace/runs/{did}",
                status="open",
            )
            scaffolded.append(did)

    return {
        "status": "claimed",
        "task_id": ident,
        "package_id": package_id,
        "assignment": assignment,
        "scaffolded_units": scaffolded,
        "receipt": ack,
    }


def expand(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    row, assignment = assigned_package(board, config, package_id, allow_open=True)
    ident = task_id(board.id, package_id)
    selected = list(args.demand or [])
    if args.new:
        validate_demand_id(args.new)
        selected.append(args.new)
    results = []
    for did in dict.fromkeys(selected):
        validate_demand_id(did)
        facts = {"origin": "lead_expanded", "demand_id": did, "title": args.title or did}
        event = worker_event(root, board, ident, assignment, "member", facts)
        publish_worker(board, "demands", did, "member", event)
        ledger.upsert_unit(root, did, task_id=ident, title=args.title or did, run_dir=f"workspace/runs/{did}", status="open")
        results.append({"demand_id": did, "status": "attached", "receipt": event})
    return {"status": "attached", "task_id": ident, "members": results}


def heartbeat(root: Path, board: Any, config: dict[str, Any], package_id: str) -> dict[str, Any]:
    _, assignment = assigned_package(board, config, package_id, allow_open=True)
    ident = task_id(board.id, package_id)
    minute = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
    event = worker_event(root, board, ident, assignment, "heartbeat", {"observed_at": minute, "lead": _caller_identity(root)})
    publish_worker(board, "packages", package_id, "heartbeat", event)
    return {"status": "recorded", "task_id": ident, "receipt": event}


def update_plan_doc(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    _, assignment = assigned_package(board, config, package_id, allow_open=True)
    ident = task_id(board.id, package_id)
    doc = locator(args.url, "Plan document")
    snap = locator(args.snapshot_ref, "Plan snapshot")
    mirror = scientific_path(root, args.local_mirror)
    event = worker_event(
        root,
        board,
        ident,
        assignment,
        "plan_doc",
        {
            "url": doc,
            "snapshot_ref": snap,
            "revision": revision(args.revision, "Plan document"),
            "sha256": sha256_file(mirror),
            "holder": assignment.get("lead") or _caller_identity(root),
            "summary": _text(args.summary, "Plan revision summary"),
        },
    )
    publish_worker(board, "packages", package_id, "plan_doc", event)
    return {"status": "published", "task_id": ident, "receipt": event}


def submit_package_event(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any, *, kind: str) -> dict[str, Any]:
    _, assignment = assigned_package(board, config, package_id, allow_open=True)
    ident = task_id(board.id, package_id)
    if kind == "request":
        validate_demand_id(args.review_id)
        facts: dict[str, Any] = {
            "review_id": args.review_id,
            "question": _text(args.question, "Original question"),
            "basis": locator(args.basis_ref, "Original review basis"),
        }
        if args.proposed_plan and args.proposed_plan_ref:
            facts["proposed_plan"] = {
                "url": locator(args.proposed_plan_ref, "Proposed plan snapshot"),
                "sha256": sha256_file(scientific_path(root, args.proposed_plan)),
            }
        table, key = "reviews", args.review_id
    else:
        ev = scientific_path(root, args.evidence)
        facts = {
            "result_ref": locator(args.result_ref, "Delivery"),
            "evidence_sha256": sha256_file(ev),
            "summary": args.summary or f"Package {package_id} delivery",
        }
        table, key = "packages", package_id
    event = worker_event(root, board, ident, assignment, kind, facts)
    publish_worker(board, table, key, kind, event)
    return {"status": "requested" if kind == "request" else "delivered", "task_id": ident, "receipt": event}


def decide_native_review(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("This command records a decision on a native Feishu Reviews row")
    validate_demand_id(args.review_id)
    principal = args.as_principal or next(iter(config.get("central_principals") or ("central",)))
    row = need(board.rows("reviews"), "reviews", args.review_id)
    request = object_cell(row["fields"], "request_json")
    if not request or request.get("board_id") != board.id or request.get("review_id") != args.review_id or request.get("package_id") != package_id:
        raise DemandConflictError("The review must cite the exact original request")
    comment = _text(args.comment, "Original central decision").strip()
    approval = None
    if args.action == "approved" and args.scope is not None:
        approval = {"required_scope": _str_list(args.scope, "Approved scope")}
        if args.plan:
            approval["plan_sha256"] = sha256_file(scientific_path(root, args.plan))
    result = board.decide_review(row, request, principal, args.action, comment, approval)
    return {"status": "decided", "decision": result}


def publish_guidance(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("Central guidance publication requires a native Feishu board")
    principal = args.as_principal or next(iter(config.get("central_principals") or ("central",)))
    row = need(board.rows("packages"), "packages", package_id)
    assignment = published_package(board, row, config)
    validate_demand_id(args.guidance_id)
    value = {
        "board_id": board.id,
        "package_id": package_id,
        "review_id": args.guidance_id,
        "assignment_revision": assignment["assignment_revision"],
        "decided_by": principal,
        "url": locator(args.ref, "Central guidance"),
        "note": _text(args.note, "Central guidance text"),
    }
    token = str(uuid.UUID(hex=fingerprint([board.source, args.guidance_id])[:32], version=4))
    board.publish_guidance(value, token)
    return {"status": "published", "guidance": value}


def bind_demands(root: Path, board: Any, config: dict[str, Any], package_id: str, demands: list[str], principal: str | None = None) -> dict[str, Any]:
    """Bind selected demands to an existing package assignment cleanly without terminal identity locks."""
    root = Path(root).resolve()
    ident = task_id(board.id, package_id)
    selected_ids = list(dict.fromkeys(demands))
    for did in selected_ids:
        validate_demand_id(did)
    with FileLock(root, ["package-work", ident]):
        _, assignment = assigned_package(board, config, package_id, allow_open=True)
        outside = sorted(set(selected_ids) - set(assignment.get("required_scope") or []))
        if outside and assignment.get("allow_bundle_expansion") is False:
            raise DemandConflictError("Demands outside required_scope while allow_bundle_expansion is False: " + ", ".join(outside))
        rows = {
            str(r.get(ID_COLUMNS["demands"]) or text_cell(r.get("fields") or {}, ID_COLUMNS["demands"]) or "").strip(): r
            for r in board.rows("demands", identities=selected_ids)
        }
        signer = principal or assignment.get("decided_by") or _caller_identity(root)["id"]
        bound: list[dict[str, Any]] = []
        for did in selected_ids:
            row = rows.get(did)
            if row is None or not row.get("record_id"):
                raise DemandConflictError(f"Demands row not found for {did}")
            coord = {
                "board_id": board.id,
                "package_id": package_id,
                "assignment_revision": assignment["assignment_revision"],
                "demand_id": did,
                "decided_by": signer,
            }
            if hasattr(board, "adapter") and hasattr(board.adapter, "patch_fields") and hasattr(board, "tables"):
                is_lark = getattr(board.adapter, "_resolve_transport", lambda: "")() == "lark-cli"
                cols = encode_columns(
                    {
                        "中央调度包号": package_id,
                        "分配版次": assignment["assignment_revision"],
                        "coordination_json": json_cell(coord),
                    },
                    lark_shortcut=is_lark,
                )
                board.adapter.patch_fields(board.tables["demands"], row["record_id"], cols)
            else:
                publish_worker(board, "demands", did, "member", {"package_id": package_id, "demand_id": did, "decided_by": signer})
            ledger.upsert_unit(root, did, task_id=ident, run_dir=f"workspace/runs/{did}", status="open")
            bound.append({"demand_id": did, "record_id": row["record_id"], "status": "bound", "coordination": coord})
    return {"status": "bound", "package_id": package_id, "assignment_revision": assignment["assignment_revision"], "members": bound}


def list_packages(root: Path, adapter: Any = None) -> dict[str, Any]:
    board, config = open_package_board(root, adapter)
    result = []
    rows = board.rows("packages")
    offers = [row["central"] for row in rows if (row.get("central") or {}).get("state") == "open"]
    snapshot = board.claim_snapshot() if offers else None
    for row in rows:
        value = row.get("central")
        if row.get("central_error"):
            result.append({"package_id": row["package_id"], "status": "unavailable", "reason": row["central_error"]})
        elif value and value.get("state") in ("open", "assigned"):
            try:
                _, active = assigned_package(board, config, row["package_id"], allow_open=True, rows=rows, snapshot=snapshot)
                status = "held" if active["state"] == "open" and active.get("lead") else active["state"]
                result.append({
                    "package_id": row["package_id"],
                    "status": status,
                    **package_documents(board, row, active),
                    **{k: active.get(k) for k in ("purpose", "required_scope", "acceptance", "brief_ref", "lead", "machine")},
                })
            except (DemandError, ValueError) as exc:
                result.append({"package_id": row["package_id"], "status": "unavailable", "reason": str(exc)})
    return {"packages": result}


def add_parsers(sub: Any) -> None:
    sub.add_parser("list-packages", help="List published whole packages and their current holders")
    sub.add_parser("package-identity", help="Show passive caller tag and configured Workbench machine ID")
    bind_cli = sub.add_parser("bind-package-demands", help="Bind explicitly selected demands to a package assignment")
    bind_cli.add_argument("package_id")
    bind_cli.add_argument("--demand", action="append", required=True, metavar="ID")
    bind_cli.add_argument("--as-principal")
    claim_cli = sub.add_parser("claim-package", help="Claim an open whole package and scaffold all member units")
    claim_cli.add_argument("package_id")
    claim_cli.add_argument("--brief", type=Path)
    extend = sub.add_parser("expand-package", help="Attach demands or register a child under a package")
    extend.add_argument("package_id")
    extend.add_argument("--demand", action="append", default=[])
    extend.add_argument("--new")
    extend.add_argument("--title")
    extend.add_argument("--target-type", choices=("flow", "process"))
    extend.add_argument("--scope-summary")
    pulse = sub.add_parser("heartbeat-package", help="Record Lead activity on the package")
    pulse.add_argument("package_id")
    review = sub.add_parser("review-request", help="Send a scope/delivery request to Reviews table")
    review.add_argument("package_id")
    review.add_argument("--review-id", required=True)
    review.add_argument("--question", required=True)
    review.add_argument("--basis-ref", required=True)
    review.add_argument("--proposed-plan", type=Path)
    review.add_argument("--proposed-plan-ref")
    decide = sub.add_parser("review-decide", help="Record a decision on Reviews table")
    decide.add_argument("package_id")
    decide.add_argument("--review-id", required=True)
    decide.add_argument("--as-principal")
    decide.add_argument("--action", choices=("approved", "declined", "accepted", "returned"), required=True)
    decide.add_argument("--comment", required=True)
    decide.add_argument("--plan", type=Path)
    decide.add_argument("--scope", action="append")
    doc = sub.add_parser("update-plan-doc", help="Publish a plan document revision")
    doc.add_argument("package_id")
    doc.add_argument("--url", required=True)
    doc.add_argument("--snapshot-ref", required=True)
    doc.add_argument("--revision", type=int, required=True)
    doc.add_argument("--local-mirror", type=Path, required=True)
    doc.add_argument("--summary", required=True)
    guidance = sub.add_parser("publish-guidance", help="Record a central guidance note")
    guidance.add_argument("package_id")
    guidance.add_argument("--as-principal")
    guidance.add_argument("--guidance-id", required=True)
    guidance.add_argument("--ref", required=True)
    guidance.add_argument("--note", required=True)
    sync_cli = sub.add_parser("sync", help="Inspect current package status from Feishu/board")
    sync_cli.add_argument("--package", dest="package_id", required=True)
    deliver = sub.add_parser("deliver-package", help="Record a whole-package or staged delivery")
    deliver.add_argument("package_id")
    deliver.add_argument("--result-ref", required=True)
    deliver.add_argument("--summary")
    deliver.add_argument("--evidence", type=Path, required=True)
    deliver.add_argument("--stage", action="store_true")


def dispatch(root: Path, adapter: Any, args: Any) -> dict[str, Any]:
    if args.command == "package-identity":
        return {"caller": _caller_identity(root), "machine": workbench_host_id(root)}
    board, config = open_package_board(root, adapter)
    if args.command == "list-packages":
        return list_packages(root, adapter)
    validate_demand_id(args.package_id)
    ident = args.package_id
    if args.command == "bind-package-demands":
        return bind_demands(root, board, config, ident, list(args.demand), principal=getattr(args, "as_principal", None))
    if args.command == "claim-package":
        return claim(root, board, config, ident, getattr(args, "brief", None))
    if args.command == "expand-package":
        return expand(root, board, config, ident, args)
    if args.command == "heartbeat-package":
        return heartbeat(root, board, config, ident)
    if args.command == "review-request":
        return submit_package_event(root, board, config, ident, args, kind="request")
    if args.command == "deliver-package":
        return submit_package_event(root, board, config, ident, args, kind="stage_delivery" if args.stage else "delivery")
    if args.command == "review-decide":
        return decide_native_review(root, board, config, ident, args)
    if args.command == "update-plan-doc":
        return update_plan_doc(root, board, config, ident, args)
    if args.command == "publish-guidance":
        return publish_guidance(root, board, config, ident, args)
    if args.command == "sync":
        row, assignment = assigned_package(board, config, ident, allow_open=True)
        return {"package_id": ident, "status": assignment.get("state"), "assignment": assignment, **package_documents(board, row, assignment)}
    raise ValueError("Unknown package command")
