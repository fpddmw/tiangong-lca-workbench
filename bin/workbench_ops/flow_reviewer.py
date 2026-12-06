"""Independent net-new Flow review: authoritative reuse before four-layer gates."""
import hashlib
import csv
from pathlib import Path
import unicodedata

from execution_lease import FileLock, atomic_json
from flow_registry import load_overlay, verify_overlay_flow, register_overlay_flow, resolve_overlay_path
from flow_tool import validate_flow_files, check_flow_redlines
from ._common import guard_cli, inside, read_json, role_binding, run_directory, safe_name


def assert_flow_review_command(root, actions):
    guard_cli(root, "flow_reviewer", actions)


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _uuid(item):
    return str(item.get("uuid") or item.get("flow_uuid") or str(item.get("flow_key", "")).split("@")[0]).lower()


def _equivalent(left, right):
    lu, ru = _text(left.get("ref_unit") or left.get("unit")), _text(right.get("ref_unit") or right.get("unit"))
    if lu and ru and lu != ru:
        return False
    if _uuid(left) and _uuid(left) == _uuid(right):
        return True
    for key in ("canonical_flow_id", "canonical_key"):
        if left.get(key) and _text(left[key]) == _text(right.get(key)):
            return True
    # Chemical identity and names require a matching reference unit and flow type.
    if not lu or lu != ru or (_text(left.get("flow_type")) and _text(right.get("flow_type"))
                             and _text(left["flow_type"]) != _text(right["flow_type"])):
        return False
    for key in ("cas", "cas_number", "CAS"):
        cas = left.get(key)
        if cas and _text(cas) in {_text(right.get(k)) for k in ("cas", "cas_number", "CAS")}:
            return True
    names = lambda item: {_text(item.get(k)) for k in ("name", "base_name_en", "base_name_zh") if item.get(k)}
    return bool(names(left) & names(right))


def _catalog_entries(index):
    if isinstance(index, dict):
        if _uuid(index):
            return [index]
        entries = []
        for key, value in index.items():
            if isinstance(value, str):
                entries.append({"canonical_key": key, "uuid": value})
            elif isinstance(value, dict):
                entries.append({"canonical_key": key, **value})
            elif isinstance(value, list):
                entries.extend(value)
        return entries
    return list(index or [])


def _locked_catalog(root):
    path = inside(root, Path("workspace/references/flow-lock-v2/01_final_locked_flow_catalog_v2.csv"))
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [{**row, "flow_key": row["final_flow_key"], "ref_unit": row.get("locked_ref_unit", "")}
                for row in csv.DictReader(stream) if row.get("final_flow_key") and not row["final_flow_key"].startswith("TO_CREATE_IN_DW:")
                and row.get("closure_status", "").startswith("LIVE_ST100")]


def _gates_pass(report):
    if not isinstance(report, dict) or report.get("ok") is not True:
        return False
    for entry in report.get("files", []):
        if entry.get("ok") is not True or entry.get("hygiene_issues") or entry.get("redline_issues"):
            return False
        if "sdk" in entry and entry["sdk"].get("ok") is not True:
            return False
        if "cli" in entry and entry["cli"].get("passed") is not True:
            return False
    return True


def run_flow_review_cycle(root: Path, candidates: list[dict], *, existing_flows=None,
                           validator=validate_flow_files, promoter=None, verified_by="flow_reviewer",
                           overlay_path: Path | None = None) -> dict:
    """validator(paths, root=..., role=...) -> full gate report.

    promoter(candidate) must use the dedicated platform authority and return a
    readback containing state=100 and uuid. It is never a raw publish CLI call.
    """
    root = Path(root).resolve()
    role_binding(root, "flow_reviewer")
    overlay = inside(root, resolve_overlay_path(root, overlay_path))
    results = []
    with FileLock(root, ["flow-review-cycle"]):
        by_cid, _ = load_overlay(overlay)
        catalog = _catalog_entries(existing_flows) if not callable(existing_flows) else []
        catalog += _locked_catalog(root)
        catalog += [e for e in by_cid.values() if e.get("status") == "state100_published"]
        for original in sorted(candidates, key=lambda c: (str(c.get("demand_id", "")), _uuid(c))):
            if original.get("flow_status", original.get("status", "flow_pending")) != "flow_pending":
                continue
            candidate = dict(original)
            result = {"demand_id": candidate.get("demand_id"), "decision": "flow_rejected"}
            try:
                for action in candidate.get("cli_actions", []):
                    assert_flow_review_command(root, action)
                lookup = _catalog_entries(existing_flows(candidate)) if callable(existing_flows) else []
                # Authoritative catalog lookup happens before any create/save.
                matches = sorted((flow for flow in catalog + lookup if _uuid(flow) and _equivalent(candidate, flow)), key=_uuid)
                if matches:
                    result.update(decision="flow_reuse", reuse_uuid=_uuid(matches[0]))
                    results.append(result)
                    continue
                raw_path = candidate.get("path") or candidate.get("flow_path") or candidate.get("candidate_path")
                if not raw_path:
                    raise ValueError("Net-new Flow requires a local candidate JSON path")
                path = inside(root, raw_path)
                raw = read_json(path)
                doc = raw if "flowDataSet" in raw else raw.get("content", raw.get("data", {}).get("content", {}))
                dsi = doc.get("flowDataSet", {}).get("flowInformation", {}).get("dataSetInformation", {})
                doc_uuid = str(dsi.get("common:UUID") or "").lower()
                if _uuid(candidate) and doc_uuid != _uuid(candidate):
                    raise ValueError("Flow candidate identity differs from its canonical document")
                candidate["uuid"] = doc_uuid
                if not doc_uuid:
                    raise ValueError("Flow document requires common:UUID")
                # Repeat dedup with canonical identity, including prior items in this cycle.
                matches = sorted((flow for flow in catalog + lookup if _uuid(flow) and _equivalent(candidate, flow)), key=_uuid)
                if matches:
                    result.update(decision="flow_reuse", reuse_uuid=_uuid(matches[0]))
                    results.append(result)
                    continue
                redlines = check_flow_redlines(doc, str(path), root=root)
                if redlines:
                    raise ValueError(f"Flow redline gate failed: {redlines}")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                report = validator([path], root=root, role="flow_reviewer")
                result["gate_report"] = report
                if not _gates_pass(report):
                    raise ValueError("Flow four-layer gate failed")
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError("Flow candidate changed during validation")
                if promoter is None:
                    raise ValueError("No authorized Flow promotion callback configured")
                cid = str(candidate.get("canonical_flow_id") or candidate.get("canonical_key") or doc_uuid)
                version = candidate.get("version") or doc.get("flowDataSet", {}).get("administrativeInformation", {}).get(
                    "publicationAndOwnership", {}).get("common:dataSetVersion")
                flow_key = candidate.get("flow_key") or f"{doc_uuid}@{version}"
                registry_args = {"canonical_flow_id": cid, "flow_key": flow_key,
                    "ref_unit": candidate.get("ref_unit") or candidate.get("unit") or "",
                    "origin_demand_id": candidate["demand_id"], "registered_by": verified_by,
                    "base_name_en": candidate.get("base_name_en", ""), "base_name_zh": candidate.get("base_name_zh", ""),
                    "flow_type": candidate.get("flow_type", "Product flow"), "overlay_path": overlay}
                assert_flow_review_command(root, ["dataset", "flow", "create"])
                register_overlay_flow(root, **registry_args)
                verify_overlay_flow(root, canonical_flow_id=cid, verified_by=verified_by, flow_key=flow_key, overlay_path=overlay)
                home = run_directory(root, candidate)
                receipt_path = inside(home, home / "receipts" / ("flow-review-" + safe_name(doc_uuid) + ".json"))
                if receipt_path.exists():
                    raise ValueError("Previous Flow promotion requires readback/reconciliation before replay")
                atomic_json(receipt_path, {"status": "in_progress", "uuid": doc_uuid, "candidate_sha256": digest})
                assert_flow_review_command(root, ["dataset", "flow", "save"])
                receipt = promoter(candidate)
                if not isinstance(receipt, dict) or receipt.get("state", receipt.get("state_code")) != 100 or _uuid(receipt) != doc_uuid:
                    raise ValueError("Flow promotion did not confirm state=100 and the exact UUID")
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError("Flow candidate changed during promotion; reconcile the remote write")
                entry = register_overlay_flow(root, **registry_args, status="state100_published", review_status="lead_verified",
                    verified_by=verified_by, readback_ref=receipt.get("readback_ref"))
                atomic_json(receipt_path, {"status": "completed", "uuid": doc_uuid, "state": 100, "receipt": receipt})
                catalog.append({**candidate, **entry})
                result.update(decision="flow_st100", uuid=doc_uuid, state=100, receipt=receipt)
            except Exception as exc:
                result["reason"] = str(exc)
            results.append(result)
    return {"items": results, "counts": {d: sum(r["decision"] == d for r in results)
            for d in ("flow_reuse", "flow_st100", "flow_rejected")}}
