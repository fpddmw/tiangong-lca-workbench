"""Host-agnostic package board operations backed by Feishu Bitable or a local file board."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import uuid

from dataset_checks.references import UUID
from demand_adapters.base import DemandConflictError, DemandEffectUnknownError, DemandError, normalize_item
from demand_adapters.package_board import (
    ID_COLUMNS,
    FeishuPackageBoard,
    need,
    object_cell,
    open_package_board,
    publish_worker,
    unique,
    workbench_host_id,
)
from demand_adapters.package_fields import encode_columns, json_cell, number_cell, supplement_input, text_cell
from demand_archive import demand_path, fingerprint, validate_demand_id, verify_local_card
from execution_lease import FileLock, atomic_json
from workspace_files import PRIVATE_CONTROL_PARTS, is_credential_path, safe_path, sha256_file

OPERATIONS = (
    "list-packages",
    "show-package",
    "accept-package",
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
    for key, host, kind in (("CODEX_THREAD_ID", "codex", "thread"),
                            ("CLAUDE_SESSION_ID", "claude_code", "session")):
        if identity := os.environ.get(key):
            return {"host": host, "kind": kind, "id": identity}
    identity = os.environ.get("DEMAND_ASSIGNEE") or os.environ.get("USER") or str(os.getuid())
    return {"host": "local", "kind": "operator", "id": identity}


def scientific_path(root: Path, value: Path) -> Path:
    path = safe_path(root, value)
    relative = path.relative_to(root)
    if is_credential_path(relative) or set(relative.parts) & (PRIVATE_CONTROL_PARTS | {".git"}):
        raise ValueError("Package evidence must be a workspace file outside credential and control directories")
    return path


def require_holder(root: Path, assignment: dict[str, Any]) -> None:
    if assignment.get("lead") != _caller_identity(root) or assignment.get("machine") != workbench_host_id(root):
        raise DemandConflictError("The package belongs to a different caller or Workbench machine")


def require_central_actor(root: Path, config: dict[str, Any], principal: str | None) -> str:
    actor = _caller_identity(root)
    matches = [name for name, expected in (config.get("central_actors") or {}).items()
               if expected == actor and name in config["central_principals"]]
    if principal is None and len(matches) == 1:
        return matches[0]
    if principal in matches:
        return principal
    raise DemandConflictError("This action requires a configured central principal bound to the current caller")


def trusted_record(row: dict[str, Any], table: str, principals: list[str]) -> dict[str, Any]:
    if row.get("central_error"):
        raise DemandConflictError(row["central_error"])
    if not row.get("record_id"):
        raise DemandConflictError(f"{table} row needs a stable source record ID")
    record = row.get("central")
    if not isinstance(record, dict) or record.get("decided_by") not in principals:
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
            return {**closed["assignment"], "allow_bundle_expansion": False}
    return assignment


def claim_key(assignment: dict[str, Any]) -> str:
    return "wb-claim-" + fingerprint([assignment["package_id"], assignment["assignment_revision"]])


def offer_fingerprint(row: dict[str, Any], value: dict[str, Any]) -> str:
    return fingerprint([row["record_id"], value])


def with_holder(row: dict[str, Any], value: dict[str, Any], owner: dict[str, Any] | None) -> dict[str, Any]:
    if owner:
        if (
            owner.get("offer") != offer_fingerprint(row, value)
            or owner.get("package_id") != value["package_id"]
            or owner.get("board_id") != value["board_id"]
            or owner.get("assignment_revision") != value["assignment_revision"]
        ):
            raise DemandConflictError("The published package changed after reservation; reconcile the holder.")
        lead, machine = owner.get("lead"), owner.get("machine")
        if not isinstance(lead, dict) or not all(lead.get(key) for key in ("host", "kind", "id")) or not machine:
            raise DemandConflictError("The original reservation has no holder or machine")
        return {**value, "lead": lead, "machine": machine}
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
    elif board.has_reservation(claim_key(value)):
        raise DemandConflictError("This revision already has an open-package reservation")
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
    board_source = getattr(board, "source", board.id)
    client_token = str(uuid.UUID(hex=fingerprint([board_source, operation, assignment["package_id"], receipt_id])[:32], version=4))
    pkg_dir = demand_path(root, root / "workspace/central-packages" / assignment["package_id"])
    path = demand_path(root, pkg_dir / f"{operation}-{receipt_id[:16]}.json")
    with FileLock(root, ["worker-event", ident, operation, receipt_id]):
        pkg_dir.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            existing = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(existing, dict) or existing.get("receipt_id") != receipt_id
                    or any(existing.get(key) != value for key, value in facts.items())):
                raise DemandConflictError("Package receipt differs from the original attempt")
            return existing
        event = {
            "receipt_id": receipt_id,
            "client_token": client_token,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            **facts,
        }
        atomic_json(path, event)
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
        )
        if in_pkg:
            norm["package_id"] = package_id
            if assignment.get("assignment_revision") is not None:
                norm["assignment_revision"] = assignment["assignment_revision"]
            by_id[did] = norm
    missing_scope = sorted(scope - set(by_id))
    if missing_scope and (isinstance(board, FeishuPackageBoard) or bool(demands_rows)):
        raise DemandConflictError(
            f"Package {package_id} required_scope member(s) missing from Demands table: {', '.join(missing_scope)}"
        )
    for did in sorted(set(scope) | set(by_id)):
        if did in by_id:
            members.append(by_id[did])
        else:
            synthetic = normalize_item({"demand_id": did, "title": did, "target_type": "process", "status": "open", "external_id": did})
            synthetic["package_id"] = package_id
            if assignment.get("assignment_revision") is not None:
                synthetic["assignment_revision"] = assignment["assignment_revision"]
            members.append(synthetic)
    return members


def _scaffold_unit(root: Path, item: dict[str, Any], *, dep_ctx: Any | None = None) -> None:
    import demand

    did = item["demand_id"]
    run_dir = demand._run_dir(root, did)
    verify_local_card(root, run_dir, did)
    marker = run_dir / "demand.json"
    if not marker.is_file():
        dep_report = dep_ctx.evaluate(item) if dep_ctx is not None else None
        demand._write_run_scaffold(root, item, dep_report=dep_report)
        return
    doc = json.loads(marker.read_bytes())
    if doc.get("package_id") not in (None, item["package_id"]):
        raise DemandConflictError(f"Run {did} belongs to another package")
    if doc.get("package_id") is None and doc.get("assignee"):
        raise DemandConflictError(f"Run {did} already belongs to a single-card assignee")
    updates = {key: item[key] for key in ("package_id", "assignment_revision")}
    if any(doc.get(key) != value for key, value in updates.items()):
        atomic_json(marker, {**doc, **updates})


def claim(root: Path, board: Any, config: dict[str, Any], package_id: str, brief_path: Path | None) -> dict[str, Any]:
    root = Path(root).resolve()
    caller = _caller_identity(root)
    machine = workbench_host_id(root)
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        row, assignment = assigned_package(board, config, package_id, allow_open=True)
        published = row["central"]
        if published.get("brief_sha256"):
            if brief_path is None:
                raise ValueError("Provide --brief for the centrally fingerprinted original")
            if sha256_file(scientific_path(root, brief_path)) != published["brief_sha256"]:
                raise DemandConflictError("Local brief differs from the published central brief sha256")
        elif brief_path is not None:
            raise ValueError("The board carries the original brief; omit --brief")

        if published["state"] == "open" and not assignment.get("lead"):
            proposal = worker_event(root, board, ident, published, "self-claim", {
                "lead": caller, "machine": machine, "offer": offer_fingerprint(row, published),
            })
            owner = board.reservation(claim_key(published), proposal, anchor=row["record_id"])
            assignment = with_holder(row, published, owner)
            current, verified = assigned_package(board, config, package_id)
            if current["record_id"] != row["record_id"] or verified != assignment:
                raise DemandConflictError("The central offer changed while claiming")
        require_holder(root, assignment)

        members = _collect_package_members(board, package_id, assignment)
        existing_ack = board.observed("packages", package_id, "claim")
        holder = {"lead": assignment["lead"], "machine": assignment["machine"]}
        claim_facts = {"board_id": board.id, "package_id": package_id, "operation": "claim",
                       "assignment_revision": assignment["assignment_revision"], **holder}
        if (isinstance(existing_ack, dict) and existing_ack.get("receipt_id")
                and all(existing_ack.get(key) == value for key, value in claim_facts.items())):
            ack = existing_ack
        else:
            ack = worker_event(root, board, ident, assignment, "claim", holder)
            publish_worker(board, "packages", package_id, "claim", ack)

        from flow_registry import DependencyGraphContext

        dep_ctx = DependencyGraphContext(root, all_demands=members)
        scaffolded: list[str] = []
        for item in members:
            _scaffold_unit(root, item, dep_ctx=dep_ctx)
            scaffolded.append(item["demand_id"])

    return {
        "status": "claimed",
        "task_id": ident,
        "package_id": package_id,
        "assignment": assignment,
        "scaffolded_units": scaffolded,
        "receipt": ack,
    }


def _row_demand_id(row: dict[str, Any]) -> str:
    fields = row.get("fields") or {}
    return str(row.get(ID_COLUMNS["demands"]) or text_cell(fields, ID_COLUMNS["demands"]) or "").strip()


def expand(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    root = Path(root).resolve()
    ident = task_id(board.id, package_id)
    with FileLock(root, ["package-work", ident]):
        row, assignment = assigned_package(board, config, package_id)
        require_holder(root, assignment)
        selected = list(dict.fromkeys(getattr(args, "demand", None) or []))
        new_id = getattr(args, "new", None)
        if new_id:
            validate_demand_id(new_id)
            if new_id in selected:
                raise DemandConflictError(f"{new_id} cannot be passed as both --demand and --new")

        wants_bundle_attachment = bool(selected) or not new_id
        if wants_bundle_attachment and assignment.get("allow_bundle_expansion") is not True:
            raise DemandConflictError(
                f"Package {package_id} has allow_bundle_expansion disabled; request scope approval before attaching existing demands."
            )
        if new_id and assignment.get("allow_lead_expansion") is False:
            raise DemandConflictError(
                f"Package {package_id} has allow_lead_expansion disabled; request scope approval before adding derived child units."
            )

        all_rows = board.rows("demands")
        rows_by_id = {_row_demand_id(r): r for r in all_rows if _row_demand_id(r)}

        if not selected and not new_id:
            bundle = assignment.get("work_bundle")
            if not bundle:
                raise DemandConflictError("Specify --demand or --new when the package has no work_bundle.")
            for did, r in sorted(rows_by_id.items()):
                f = r.get("fields") or {}
                if (
                    text_cell(f, "工作包分组") == bundle
                    and r.get("central") is None
                    and r.get("member") is None
                    and not f.get("认领人")
                    and (text_cell(f, "状态") or "open") == "open"
                ):
                    selected.append(did)

        # Batch pre-validate BEFORE any remote write.
        validated_selected: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        for did in selected:
            validate_demand_id(did)
            existing_row = rows_by_id.get(did)
            if existing_row is None or not existing_row.get("record_id"):
                raise DemandConflictError(f"Demands row not found for bundle attachment: {did}")
            fields = existing_row.get("fields") or {}
            existing_pkg = (existing_row.get("central") or {}).get("package_id") or (existing_row.get("member") or {}).get("package_id")
            if existing_pkg and existing_pkg != package_id:
                raise DemandConflictError(f"Demand {did} already belongs to package {existing_pkg}")
            if fields.get("认领人") or (text_cell(fields, "状态") or "open") != "open":
                raise DemandConflictError(f"Demand {did} is already claimed or non-open and cannot be attached.")
            facts: dict[str, Any] = {
                "origin": "bundle_attachment",
                "demand_id": did,
                "source_record_id": existing_row["record_id"],
                "work_bundle": text_cell(fields, "工作包分组"),
                "target_ref": text_cell(fields, "目标UUID@版本") or None,
            }
            canonical_fid = text_cell(fields, "规范流ID")
            if canonical_fid:
                facts["canonical_flow_id"] = canonical_fid
            validated_selected.append((did, existing_row, facts))

        child_plan: tuple[str, str, str, dict[str, Any]] | None = None
        if new_id:
            if new_id in rows_by_id:
                prior_member = rows_by_id[new_id].get("member") or {}
                if prior_member.get("package_id") != package_id or prior_member.get("origin") != "lead_expanded":
                    raise DemandConflictError(f"Proposed child ID {new_id} already exists on Demands table.")
            child_title = _text(getattr(args, "title", None) or new_id, "Child demand title")
            child_type = getattr(args, "target_type", None) or "process"
            child_scope = _text(getattr(args, "scope_summary", None) or child_title, "Child demand scope summary")
            demand_fields: dict[str, Any] = {
                "标题": child_title,
                "对象类型": child_type,
                "范围说明": child_scope,
                "状态": "open",
            }
            if assignment.get("work_bundle"):
                demand_fields["工作包分组"] = assignment["work_bundle"]
            child_facts = {
                "origin": "lead_expanded",
                "demand_id": new_id,
                "title": child_title,
                "demand_fields": demand_fields,
            }
            child_plan = (child_title, child_type, child_scope, child_facts)

        results = []
        for did, existing_row, facts in validated_selected:
            fields = existing_row.get("fields") or {}
            event = worker_event(root, board, ident, assignment, "member", facts)
            publish_worker(board, "demands", did, "member", event)
            item_norm = normalize_item(
                {
                    "demand_id": did,
                    "title": text_cell(fields, "标题") or did,
                    "target_type": text_cell(fields, "对象类型") or "process",
                    "target_ref": facts["target_ref"] or "",
                    "work_bundle": facts["work_bundle"],
                    "scope_summary": text_cell(fields, "范围说明") or "",
                    "package_id": package_id,
                    "assignment_revision": assignment["assignment_revision"],
                    "external_id": existing_row["record_id"],
                }
            )
            item_norm["package_id"] = package_id
            item_norm["assignment_revision"] = assignment["assignment_revision"]
            _scaffold_unit(root, item_norm)
            results.append({"demand_id": did, "status": "attached", "receipt": event})

        if new_id and child_plan is not None:
            child_title, child_type, child_scope, child_facts = child_plan
            event = worker_event(root, board, ident, assignment, "member", child_facts)
            publish_worker(board, "demands", new_id, "member", event)
            created = unique(board.rows("demands", identities=[new_id]), ID_COLUMNS["demands"], new_id)
            child_item = normalize_item(
                {
                    "demand_id": new_id,
                    "title": child_title,
                    "target_type": child_type,
                    "scope_summary": child_scope,
                    "work_bundle": assignment.get("work_bundle") or "",
                    "status": "open",
                    "external_id": (created or {}).get("record_id") or new_id,
                }
            )
            child_item["package_id"] = package_id
            child_item["assignment_revision"] = assignment["assignment_revision"]
            _scaffold_unit(root, child_item)
            results.append({"demand_id": new_id, "status": "attached", "receipt": event})

        return {"status": "attached", "task_id": ident, "members": results}


def heartbeat(root: Path, board: Any, config: dict[str, Any], package_id: str) -> dict[str, Any]:
    _, assignment = assigned_package(board, config, package_id)
    require_holder(root, assignment)
    ident = task_id(board.id, package_id)
    minute = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
    event = worker_event(root, board, ident, assignment, "heartbeat", {"observed_at": minute, "lead": _caller_identity(root)})
    publish_worker(board, "packages", package_id, "heartbeat", event)
    return {"status": "recorded", "task_id": ident, "receipt": event}


def update_plan_doc(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    _, assignment = assigned_package(board, config, package_id)
    require_holder(root, assignment)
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
    row, assignment = assigned_package(board, config, package_id)
    require_holder(root, assignment)
    ident = task_id(board.id, package_id)
    if kind == "request":
        validate_demand_id(args.review_id)
        explicit_plan_rev = getattr(args, "plan_revision", None)
        if explicit_plan_rev is not None:
            plan_rev = revision(explicit_plan_rev, "Plan revision")
        else:
            latest_plan = package_documents(board, row, assignment).get("latest_plan_doc") or {}
            plan_rev = revision(latest_plan.get("revision") or 1, "Plan revision")
        facts: dict[str, Any] = {
            "review_id": args.review_id,
            "question": _text(args.question, "Original question"),
            "basis": locator(args.basis_ref, "Original review basis"),
            "plan_revision": plan_rev,
        }
        if getattr(args, "proposed_plan", None) and getattr(args, "proposed_plan_ref", None):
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
        if kind == "stage_delivery":
            explicit_rem = getattr(args, "remaining_scope", None)
            if explicit_rem is not None:
                rem_scope = _str_list(list(explicit_rem), "Remaining scope")
            else:
                rem_scope = [item["demand_id"] for item in _collect_package_members(board, package_id, assignment)
                             if item["status"] not in ("draft_for_review", "submitted", "published")]
            pending_deps = _str_list(list(getattr(args, "pending_dependency", None) or []), "Pending dependencies")
            facts["remaining_scope"] = rem_scope
            facts["pending_dependencies"] = pending_deps
        table, key = "packages", package_id
    if kind != "request":
        plan = package_documents(board, row, assignment).get("latest_plan_doc") or {}
        facts["plan_revision"] = revision(plan.get("revision") or 1, "Plan revision")
    event = worker_event(root, board, ident, assignment, kind, facts)
    publish_worker(board, table, key, kind, event)
    result = {"status": "requested" if kind == "request" else "delivered", "task_id": ident, "receipt": event}
    if kind != "request":
        review_id = f"delivery-{event['receipt_id']}"
        review = worker_event(root, board, ident, assignment, "request", {
            "review_id": review_id, "request_kind": "delivery", "delivery_kind": kind,
            "delivery_receipt_id": event["receipt_id"], "plan_revision": event["plan_revision"],
            "basis": event["result_ref"], "question": "核收阶段交付" if kind == "stage_delivery" else "核收整包交付",
            "remaining_scope": event.get("remaining_scope", []),
            "pending_dependencies": event.get("pending_dependencies", []),
        })
        publish_worker(board, "reviews", review_id, "request", review)
        result["review_id"] = review_id
    return result


def show_package(board: Any, config: dict[str, Any], package_id: str) -> dict[str, Any]:
    row, assignment = assigned_package(board, config, package_id, allow_open=True)
    status = "held" if assignment["state"] == "open" and assignment.get("lead") else assignment["state"]
    receipts = {}
    for operation in ("claim", "delivery", "stage_delivery"):
        receipt = board.observed("packages", package_id, operation)
        if (receipt and receipt.get("board_id") == board.id and receipt.get("package_id") == package_id
                and receipt.get("assignment_revision") == assignment["assignment_revision"]):
            receipts[operation] = receipt
    return {"package_id": package_id, "status": status, "assignment": assignment,
            "members": _collect_package_members(board, package_id, assignment), "receipts": receipts,
            **package_documents(board, row, assignment)}


def accept_package(root: Path, board: Any, config: dict[str, Any], args: Any) -> dict[str, Any]:
    package_id = args.package_id
    _, assignment = assigned_package(board, config, package_id)
    operation = "stage_delivery" if args.stage else "delivery"
    delivery = board.observed("packages", package_id, operation)
    if (not delivery or delivery.get("package_id") != package_id or delivery.get("board_id") != board.id
            or delivery.get("assignment_revision") != assignment["assignment_revision"]
            or delivery.get("operation") != operation or not delivery.get("receipt_id")):
        raise DemandConflictError("No current delivery receipt for this assignment")
    review_id = args.review_id or f"delivery-{delivery['receipt_id']}"
    validate_demand_id(review_id)
    row = need(board.rows("reviews", identities=[review_id]), "reviews", review_id)
    if args.comment is not None:
        if not isinstance(board, FeishuPackageBoard) or not board.native:
            raise DemandConflictError("Record the central decision on the original Reviews source")
        principal = require_central_actor(root, config, args.as_principal)
        request = object_cell(row["fields"], "request_json")
        if (not request or request.get("request_kind") != "delivery" or request.get("review_id") != review_id
                or request.get("delivery_receipt_id") != delivery["receipt_id"]
                or request.get("assignment_revision") != assignment["assignment_revision"]
                or request.get("board_id") != board.id or request.get("package_id") != package_id):
            raise DemandConflictError("The review does not cite the exact current delivery")
        board.decide_review(row, request, principal, "accepted", _text(args.comment, "Original central decision"), None)
        row = need(board.rows("reviews", identities=[review_id]), "reviews", review_id)
    decision = trusted_record(row, "Reviews", config["central_principals"])
    if (decision.get("action") != "accepted" or decision.get("delivery_receipt_id") != delivery["receipt_id"]
            or decision.get("assignment_revision") != assignment["assignment_revision"]
            or decision.get("board_id") != board.id or decision.get("package_id") != package_id
            or decision.get("review_id") != review_id):
        raise DemandConflictError("The central decision does not accept the exact current delivery")
    return {"status": "accepted", "package_id": package_id, "receipt": delivery, "decision": decision}


def decide_native_review(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("This command records a decision on a native Feishu Reviews row")
    validate_demand_id(args.review_id)
    principal = require_central_actor(root, config, args.as_principal)
    row = need(board.rows("reviews"), "reviews", args.review_id)
    request = object_cell(row["fields"], "request_json")
    if not request or request.get("board_id") != board.id or request.get("review_id") != args.review_id or request.get("package_id") != package_id:
        raise DemandConflictError("The review must cite the exact original request")
    comment = _text(args.comment, "Original central decision").strip()
    approval = None
    if args.action == "approved":
        if args.scope is not None:
            approval = {"required_scope": _str_list(args.scope, "Approved scope")}
        if args.plan:
            plan_sha = sha256_file(scientific_path(root, args.plan))
            proposed = request.get("proposed_plan")
            if isinstance(proposed, dict) and proposed.get("sha256") and proposed["sha256"] != plan_sha:
                raise DemandConflictError(
                    "Approved --plan sha256 does not match the proposed_plan.sha256 submitted in review-request."
                )
            approval = dict(approval or {})
            approval["plan_sha256"] = plan_sha
    result = board.decide_review(row, request, principal, args.action, comment, approval)
    return {"status": "decided", "decision": result}


def publish_guidance(root: Path, board: Any, config: dict[str, Any], package_id: str, args: Any) -> dict[str, Any]:
    if not isinstance(board, FeishuPackageBoard) or not board.native:
        raise DemandConflictError("Central guidance publication requires a native Feishu board")
    principal = require_central_actor(root, config, args.as_principal)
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
            _row_demand_id(r): r
            for r in board.rows("demands", identities=selected_ids)
            if _row_demand_id(r)
        }
        # Batch precheck BEFORE any remote write.
        validated_rows: list[tuple[str, dict[str, Any], str | None]] = []
        for did in selected_ids:
            row = rows.get(did)
            if row is None or not row.get("record_id"):
                raise DemandConflictError(f"Demands row not found for {did}")
            fields = row.get("fields") or {}
            existing_coord = row.get("central") or {}
            existing_member = row.get("member") or {}
            existing_pkg = existing_coord.get("package_id") or existing_member.get("package_id")
            if existing_pkg and existing_pkg != package_id:
                raise DemandConflictError(f"Demand {did} is already bound to package {existing_pkg}.")
            status_val = text_cell(fields, "状态") or "open"
            if existing_pkg != package_id:
                if status_val in ("claimed", "draft_for_review", "submitted", "published", "abandoned"):
                    raise DemandConflictError(
                        f"Demand {did} has status '{status_val}' and cannot be bound to {package_id}."
                    )
                if fields.get("认领人") or text_cell(fields, "结果引用"):
                    raise DemandConflictError(
                        f"Demand {did} already has an active single-card assignee or result_ref."
                    )
            elif status_val in ("submitted", "published", "abandoned"):
                raise DemandConflictError(f"Demand {did} has terminal status '{status_val}' and cannot be bound.")
            tref = text_cell(fields, "目标UUID@版本") or ""
            shared_uuid = None
            if "@" in tref:
                cand_u = tref.split("@", 1)[0].strip().lower()
                if UUID.fullmatch(cand_u):
                    shared_uuid = cand_u
            validated_rows.append((did, row, shared_uuid))

        signer = require_central_actor(root, config, principal)
        is_native_feishu = isinstance(board, FeishuPackageBoard) and getattr(board, "native", False)
        bound: list[dict[str, Any]] = []
        expected_coords: dict[str, dict[str, Any]] = {}
        for did, row, shared_uuid in validated_rows:
            coord: dict[str, Any] = {
                "board_id": board.id,
                "package_id": package_id,
                "assignment_revision": assignment["assignment_revision"],
                "demand_id": did,
                "decided_by": signer,
            }
            if shared_uuid:
                coord["target_uuid"] = shared_uuid
            if hasattr(board, "adapter") and hasattr(board.adapter, "patch_fields") and hasattr(board, "tables"):
                is_lark = getattr(board.adapter, "_resolve_transport", lambda: "")() == "lark-cli"
                raw_cols: dict[str, Any] = {
                    "中央调度包号": package_id,
                    "分配版次": assignment["assignment_revision"],
                    "coordination_json": json_cell(coord),
                }
                if is_native_feishu:
                    raw_cols["调度人"] = [{"id": signer}]
                    if shared_uuid:
                        raw_cols["共享对象UUID"] = shared_uuid
                cols = encode_columns(raw_cols, lark_shortcut=is_lark)
                board.adapter.patch_fields(board.tables["demands"], row["record_id"], cols)
                expected_coords[did] = coord
            else:
                raise DemandConflictError("Bind central File board assignments in the separate central source")
            bound.append({"demand_id": did, "record_id": row["record_id"], "status": "bound", "coordination": coord})

        if expected_coords:
            reread = {_row_demand_id(r): r for r in board.rows("demands", identities=list(expected_coords))}
            for did, expected_c in expected_coords.items():
                obs_row = reread.get(did)
                obs_central = (obs_row or {}).get("central") or {}
                if (
                    obs_central.get("package_id") != expected_c["package_id"]
                    or obs_central.get("assignment_revision") != expected_c["assignment_revision"]
                    or obs_central.get("decided_by") != expected_c["decided_by"]
                ):
                    raise DemandEffectUnknownError(
                        f"Bind readback mismatch for {did}: expected {expected_c}, observed {obs_central}"
                    )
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
    show = sub.add_parser("show-package", help="Read the assignment, members and current package receipts")
    show.add_argument("package_id")
    accept = sub.add_parser("accept-package", help="Read back central acceptance of the exact package delivery")
    accept.add_argument("package_id")
    accept.add_argument("--review-id")
    accept.add_argument("--stage", action="store_true")
    accept.add_argument("--as-principal")
    accept.add_argument("--comment", help="Record an authorized native Feishu acceptance before reading it back")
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
    review.add_argument("--plan-revision", type=int)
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
    deliver.add_argument("--remaining-scope", action="append")
    deliver.add_argument("--pending-dependency", action="append", default=[])


def dispatch(root: Path, adapter: Any, args: Any) -> dict[str, Any]:
    if args.command == "package-identity":
        return {"caller": _caller_identity(root), "machine": workbench_host_id(root)}
    if args.command == "list-packages":
        return list_packages(root, adapter)
    board, config = open_package_board(root, adapter)
    validate_demand_id(args.package_id)
    ident = args.package_id
    if args.command == "show-package":
        return show_package(board, config, ident)
    if args.command == "accept-package":
        return accept_package(root, board, config, args)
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
        package = show_package(board, config, ident)
        decisions = []
        for row in board.rows("reviews"):
            record = row.get("central") or {}
            if (record.get("package_id") == ident and record.get("board_id") == board.id
                    and record.get("assignment_revision") == package["assignment"]["assignment_revision"]
                    and record.get("review_id") == row["review_id"]):
                decisions.append(trusted_record(row, "Reviews", config["central_principals"]))
        return {**package, "decisions": decisions}
    raise ValueError("Unknown package command")
