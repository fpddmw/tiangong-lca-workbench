"""Plan and publish an explicit package through the protected native board."""

from __future__ import annotations

import csv
import json
import uuid
import re
from urllib.parse import parse_qs, urlsplit

from dataset_checks.references import UUID
from demand_adapters.base import DemandConflictError, DemandEffectUnknownError, DemandError
from demand_adapters.package_board import FeishuPackageBoard, need, object_cell, unique
from demand_adapters.package_fields import assignment_input, encode_columns, json_cell, text_cell
from demand_archive import fingerprint, validate_demand_id
from execution_lease import FileLock
from flow_registry import DependencyGraphContext

PUBLICATION = "publication"


def read_demand_ids(path):
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            values = [row.get("demand_id") for row in csv.DictReader(handle)]
    else:
        values = json.loads(path.read_bytes())
    if not isinstance(values, list) or not values or any(not isinstance(value, str) for value in values):
        raise ValueError("Supply an explicit JSON array or a CSV with a demand_id column")
    for value in values:
        validate_demand_id(value)
    if len(set(values)) != len(values):
        raise ValueError("The explicit demand list contains duplicates")
    return values


def dependency_report(root, all_demands, scope, acknowledged):
    graph = DependencyGraphContext(root, all_demands=all_demands)
    by_id = {item["demand_id"]: item for item in all_demands}
    dependencies = {}
    pending = set()
    for demand_id in scope:
        report = graph.evaluate(by_id[demand_id])
        items = []
        if report.get("reason") in ("no-reference-graph", "no-matching-skeleton", "no-skeleton"):
            pending.add(f"graph:{demand_id}")
            items.append({"classification": "unverified-graph", "reason": report["reason"]})
        for dep in report.get("blocking_flow_deps", []):
            internal = dep.get("upstream_demand_id") in scope
            if not internal:
                pending.add(dep["placeholder"])
            kind = "internal-cycle" if internal and dep.get("same_scc") else "internal" if internal else "external"
            items.append({**dep, "classification": kind})
        for dep in report.get("resolved_overlay_deps", []):
            if dep["status"] != "state100_published":
                pending.add("TO_CREATE_IN_DW:" + dep["canonical_flow_id"])
                items.append({**dep, "classification": "local-overlay-needs-shared-provider"})
        dependencies[demand_id] = items
    return {"items": dependencies, "pending": sorted(pending), "undeclared": sorted(pending - acknowledged)}


def ordinary_preimage(row):
    fields = row["fields"]
    return {"record_id": row["record_id"], "status": text_cell(fields, "状态") or "open",
            "assignee": fields.get("认领人") or None, "target_ref": text_cell(fields, "目标UUID@版本"),
            "canonical_flow_id": text_cell(fields, "规范流ID"), "work_bundle": text_cell(fields, "工作包分组")}


def coordination_for(publication, plan, item):
    value = {"package_id": plan["package_id"], "decided_by": plan["decided_by"], "assignment_revision": 1}
    target = item.get("target_ref") or ""
    target_uuid = target.partition("@")[0]
    if UUID.fullmatch(target_uuid):
        value["target_uuid"] = target_uuid.lower()
    return {**value, "publication_id": publication}


def verify_member(plan, demand_id, row, *, staged=False):
    original = plan["members"][demand_id]
    expected = coordination_for(plan["publication_id"], plan, original)
    if ordinary_preimage(row) != original or row.get("central_error") or row.get("member_error"):
        raise DemandConflictError(f"The original demand changed during publication: {demand_id}")
    if row.get("member") and staged:
        raise DemandConflictError(f"The demand already has a package member receipt: {demand_id}")
    actual = object_cell(row["fields"], "coordination_json")
    if actual == expected:
        if row.get("central") != {k: v for k, v in expected.items() if k != "publication_id"}:
            raise DemandConflictError(f"The central demand fields disagree with the publication: {demand_id}")
    elif not staged or actual or row.get("central"):
        raise DemandConflictError(f"The demand has conflicting coordination: {demand_id}")


def verify_members(board, plan, *, staged=False, rows=None):
    if rows is None:
        rows = board.rows("demands", identities=plan["members"])
    for demand_id in plan["members"]:
        verify_member(plan, demand_id, need(rows, "demands", demand_id), staged=staged)


def verify_open_members(board, value, *, demands_rows=None):
    verify_members(board, value[PUBLICATION], rows=demands_rows)


def verify_claimed_members(board, value, *, demands_rows=None):
    members = value[PUBLICATION]["members"]
    rows = board.rows("demands", identities=members) if demands_rows is None else demands_rows
    for demand_id, original in members.items():
        row = need(rows, "demands", demand_id)
        coordination = row.get("central") or {}
        if (not row.get("record_id") or row["record_id"] != original["record_id"]
                or row.get("central_error") or row.get("member_error")
                or coordination.get("package_id") != value["package_id"]
                or coordination.get("assignment_revision") != value["assignment_revision"]):
            raise DemandConflictError(f"The original demand no longer belongs to the claimed package: {demand_id}")


def plan_package(root, board, package_id, principal, args, existing):
    from central_packages import locator, reference
    from harness_tasks import _text

    scope = read_demand_ids(args.demands_file)
    rows = board.rows("demands")
    members = {value: ordinary_preimage(need(rows, "demands", value)) for value in scope}
    prior = object_cell(existing["fields"], "assignment_json") if existing else None
    prior_plan = (prior or {}).get(PUBLICATION)
    if existing and not prior_plan:
        raise DemandConflictError("This package ID already belongs to a different original offer")
    if any(not item["record_id"] or item["status"] != "open" or item["assignee"] for item in members.values()):
        raise DemandConflictError("All explicit members must be open and free of single-card holders")
    purpose = _text(args.purpose, "Consumer and modeling purpose")
    acceptance = _text(args.acceptance, "Acceptance criteria")
    brief = locator(args.brief_ref, "Original central brief")
    if args.allow_bundle_expansion and not args.work_bundle:
        raise ValueError("An expansion grant needs an explicit original group")
    requested_groups = {item["work_bundle"] for item in members.values() if item["work_bundle"]}
    if args.allow_bundle_expansion:
        requested_groups.add(args.work_bundle)
    for row in board.rows("packages"):
        value = row.get("central") or {}
        if (row["package_id"] != package_id and value.get("state") in ("open", "assigned")
                and value.get("allow_bundle_expansion") and value.get("work_bundle") in requested_groups):
            raise DemandConflictError(f"Another package already holds this group expansion grant: {value['work_bundle']}")
    brief_hash = reference(root, args.brief)["sha256"] if args.brief else None
    plan = {"board_id": board.id, "package_id": package_id, "decided_by": principal,
            "purpose": purpose, "acceptance": acceptance, "brief_ref": brief, "brief_sha256": brief_hash,
            "work_bundle": args.work_bundle, "allow_bundle_expansion": args.allow_bundle_expansion,
            "required_scope": scope, "prerequisites": sorted(set(args.prerequisite)),
            "acknowledged_dependencies": sorted(set(args.ack_pending_dep)), "members": members}
    plan["publication_id"] = fingerprint([board.source, plan])
    if prior_plan and prior_plan != plan:
        raise DemandConflictError("Resume only the same original package publication and exact scope")
    verify_members(board, plan, staged=not (existing and existing.get("central")), rows=rows)
    demands = [board.adapter._fields_dict_to_item(row["record_id"], row["fields"]) for row in rows]
    report = dependency_report(root, demands, scope, set(args.ack_pending_dep))
    return plan, report


def _read_base_brief(adapter, parsed):
    token = re.fullmatch(r"/base/([A-Za-z0-9_-]+)/?", parsed.path)
    if not token:
        raise ValueError("Select a Feishu Base link with an exact Base token")
    query = parse_qs(parsed.query, keep_blank_values=True)

    def coordinate(*keys):
        values = [value for key in keys for value in query.get(key, [])]
        if not values:
            return None
        if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", values[0]):
            raise ValueError("Select one exact Feishu Base " + keys[0])
        return values[0]

    table = coordinate("table", "tableId", "table_id")
    view = coordinate("view", "viewId", "view_id")
    record = coordinate("record", "recordId", "record_id")
    if not table and (view or record):
        raise ValueError("A Feishu Base view or record link needs its exact table ID")
    base = f"/open-apis/bitable/v1/apps/{token[1]}"

    def read(path, scope, params=None):
        args = ["api", "GET", path, "--as", "user", "--format", "json"]
        if params:
            args.extend(["--params", json.dumps(params)])
        try:
            response = adapter._run_lark_cli(args)
        except DemandError as exc:
            raise DemandConflictError(f"Could not read the linked Feishu Base {scope} as the configured user: {exc}") from exc
        data = response.get("data")
        if response.get("ok") is not True or response.get("identity") != "user" or not isinstance(data, dict):
            raise DemandConflictError(f"Feishu did not verify the linked Base {scope} as the configured user")
        return data

    def exact(data, member, key, wanted):
        selected = data.get(member)
        if not isinstance(selected, dict) or selected.get(key) != wanted:
            raise DemandConflictError(f"Feishu returned a different or unverified Base {member}")

    if not table:
        exact(read(base, "app"), "app", "app_token", token[1])
        return
    path = f"{base}/tables/{table}"
    if view:
        exact(read(f"{path}/views/{view}", "view"), "view", "view_id", view)
    if record:
        exact(read(f"{path}/records/{record}", "record"), "record", "record_id", record)
        return
    page = read(f"{path}/records", "table records", {"page_size": 1, **({"view_id": view} if view else {})})
    items = page.get("items")
    if not isinstance(items, list) or type(page.get("has_more")) is not bool:
        raise DemandConflictError("Feishu did not return a verifiable page for the linked Base table")


def verify_brief_access(board, url):
    parsed = urlsplit(url)
    allowed = ("feishu.cn", "larksuite.com")
    is_feishu = bool(parsed.hostname and any(
        parsed.hostname == domain or parsed.hostname.endswith("." + domain)
        for domain in allowed
    ))
    is_doc_or_wiki = parsed.path.startswith(("/docx/", "/wiki/"))
    is_base = parsed.path.startswith("/base/")
    if parsed.scheme != "https" or parsed.username or not is_feishu or not (is_doc_or_wiki or is_base):
        raise ValueError("Package publication requires a shared Feishu Docs, Wiki, or Base URL")
    adapter = board.adapter
    if adapter._resolve_transport() != "lark-cli" or adapter.lark_cli_as != "user":
        raise DemandConflictError("Verify the shared brief using the configured Feishu user transport")
    if is_base:
        _read_base_brief(adapter, parsed)
    else:
        adapter._run_lark_cli(["docs", "+fetch", "--as", "user", "--doc", url, "--scope", "outline"])


def abort_publication(board, record, principal):
    if not record or record.get("central"):
        raise DemandConflictError("Only an unopened original publication can be aborted")
    machine = object_cell(record["fields"], "assignment_json") or {}
    plan = machine.get(PUBLICATION)
    if (not plan or plan["decided_by"] != principal
            or machine.get("publication_state") not in ("staging", "aborted")):
        raise DemandConflictError("Abort requires the original staged publication and central operator")
    if machine["publication_state"] == "aborted":
        return {"status": "aborted", "publication_id": plan["publication_id"]}
    for demand_id, original in plan["members"].items():
        row = need(board.rows("demands", identities=[demand_id]), "demands", demand_id)
        expected = coordination_for(plan["publication_id"], plan, original)
        actual = object_cell(row["fields"], "coordination_json")
        if actual != expected:
            continue
        if (row["record_id"] != original["record_id"] or row.get("member")
                or row.get("central") != {k: v for k, v in expected.items() if k != "publication_id"}):
            raise DemandConflictError(f"The original staged coordination changed: {demand_id}")
        clear = {name: None for name in ("中央调度包号", "调度人", "分配版次", "coordination_json")}
        if "target_uuid" in expected:
            clear["共享对象UUID"] = None
        board.adapter.patch_fields(board.tables["demands"], row["record_id"], encode_columns(
            clear, lark_shortcut=board.adapter._resolve_transport() == "lark-cli"))
        observed = need(board.rows("demands", identities=[demand_id]), "demands", demand_id)
        if observed["record_id"] != row["record_id"] or observed.get("central") or object_cell(observed["fields"], "coordination_json"):
            raise DemandEffectUnknownError(f"Reconcile the original staged release of {demand_id}")
    current = need(board.rows("packages", identities=[plan["package_id"]]), "packages", plan["package_id"])
    if current["record_id"] != record["record_id"] or object_cell(current["fields"], "assignment_json") != machine:
        raise DemandConflictError("The staged package changed before the abort marker")
    marker = {**machine, "publication_state": "aborted"}
    board.adapter.patch_fields(board.tables["packages"], record["record_id"], {"assignment_json": json_cell(marker)})
    observed = need(board.rows("packages", identities=[plan["package_id"]]), "packages", plan["package_id"])
    if observed["record_id"] != record["record_id"] or object_cell(observed["fields"], "assignment_json") != marker:
        raise DemandEffectUnknownError("The abort marker has no matching readback")
    return {"status": "aborted", "publication_id": plan["publication_id"]}


def publish_package(root, board, config, package_id, args):
    from central_packages import require_central_actor

    if not isinstance(board, FeishuPackageBoard) or not board.native or board.authority != "protected-fields":
        raise DemandConflictError("Package publication needs the protected native Packages and Demands tables")
    if args.apply or args.abort_staged:
        principal = require_central_actor(root, config, args.as_principal)
    else:
        principal = args.as_principal
        if not principal and len(config["central_principals"]) == 1:
            principal = config["central_principals"][0]
    with FileLock(root, ["central-package-publication", board.source, package_id]):
        record = unique(board.rows("packages", identities=[package_id]), "package_id", package_id)
        if args.abort_staged:
            return abort_publication(board, record, principal)
        if not all((args.purpose, args.acceptance, args.brief_ref, args.demands_file)):
            raise ValueError("Provide --purpose, --acceptance, --brief-ref and --demands-file")
        if record and (object_cell(record["fields"], "assignment_json") or {}).get("publication_state") == "aborted":
            raise DemandConflictError("Use a new package ID after an aborted publication")
        plan, report = plan_package(root, board, package_id, principal, args, record)
        if not args.apply:
            return {"status": "blocked" if report["undeclared"] else "ready", "publication": plan, "dependencies": report}
        if not plan["brief_sha256"]:
            raise ValueError("Publishing requires the inspected original brief snapshot via --brief")
        if report["undeclared"]:
            raise DemandConflictError("Undeclared upstream dependencies: " + ", ".join(report["undeclared"]))
        if not record or not record.get("central"):
            verify_brief_access(board, plan["brief_ref"])
        return apply_publication(board, plan, record)


def apply_publication(board, plan, record):
    package_id = plan["package_id"]
    package_table = board.tables["packages"]
    demands_table = board.tables["demands"]
    staging = {"publication_state": "staging", PUBLICATION: plan}
    try:
        if record is None:
            token = str(uuid.UUID(hex=plan["publication_id"][:32], version=4))
            board.adapter.create_fields(package_table, {
                "package_id": package_id, "assignment_json": json_cell(staging),
            }, token)
        record = need(board.rows("packages", identities=[package_id]), "packages", package_id)
        if record.get("central"):
            if record["central"].get(PUBLICATION) != plan:
                raise DemandConflictError("The package opened with a different original publication")
            verify_members(board, plan)
            return {"status": "open", "publication_id": plan["publication_id"], "record_id": record["record_id"]}
        if record.get("central_error") or object_cell(record["fields"], "assignment_json") != staging:
            raise DemandConflictError("A different operation occupies the package publication")
        verify_members(board, plan, staged=True)
        for demand_id, original in plan["members"].items():
            row = need(board.rows("demands", identities=[demand_id]), "demands", demand_id)
            verify_member(plan, demand_id, row, staged=True)
            value = coordination_for(plan["publication_id"], plan, original)
            if object_cell(row["fields"], "coordination_json") != value:
                columns = {"中央调度包号": package_id, "调度人": [{"id": plan["decided_by"]}],
                           "分配版次": 1, "coordination_json": json_cell(value)}
                if value.get("target_uuid"):
                    columns["共享对象UUID"] = value["target_uuid"]
                board.adapter.patch_fields(demands_table, row["record_id"], encode_columns(
                    columns, lark_shortcut=board.adapter._resolve_transport() == "lark-cli"))
                observed = need(board.rows("demands", identities=[demand_id]), "demands", demand_id)
                verify_member(plan, demand_id, observed)
        verify_members(board, plan)
        current = need(board.rows("packages", identities=[package_id]), "packages", package_id)
        if current["record_id"] != record["record_id"] or object_cell(current["fields"], "assignment_json") != staging:
            raise DemandConflictError("Original staged package changed before opening")
        columns = {
            "分配状态": "open", "指派人": [{"id": plan["decided_by"]}], "分配版次": 1,
            "原委派链接": plan["brief_ref"], "用途": plan["purpose"], "范围项": "\n".join(plan["required_scope"]),
            "验收标准": plan["acceptance"], "允许组内接入": plan["allow_bundle_expansion"],
        }
        if plan["work_bundle"]:
            columns["工作包分组"] = plan["work_bundle"]
        protected = {**assignment_input(columns), "board_id": board.id, "package_id": package_id,
                     "assignment_revision": 1, "brief_sha256": plan["brief_sha256"], PUBLICATION: plan}
        protected.pop("person")
        columns["assignment_json"] = json_cell({**protected, "native_input": assignment_input(columns)})
        board.adapter.patch_fields(package_table, record["record_id"], encode_columns(
            columns, lark_shortcut=board.adapter._resolve_transport() == "lark-cli"))
        seen = need(board.rows("packages", identities=[package_id]), "packages", package_id)
        if seen["record_id"] != record["record_id"] or (seen.get("central") or {}).get(PUBLICATION) != plan:
            raise DemandEffectUnknownError("Package opening has no matching readback")
        verify_members(board, plan)
        return {"status": "open", "publication_id": plan["publication_id"], "record_id": seen["record_id"]}
    except (DemandError, OSError) as exc:
        if isinstance(exc, DemandConflictError):
            raise
        raise DemandEffectUnknownError(f"Reconcile original publication {plan['publication_id']}: {exc}") from exc
