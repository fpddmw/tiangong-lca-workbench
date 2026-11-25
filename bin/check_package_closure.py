#!/usr/bin/env python3
"""Offline matrix-closure gate for TianGong LCA process packages.

Verifies that all technosphere exchanges inside a run/package resolve cleanly
to either the locked Flow catalog (`01_final_locked_flow_catalog_v2.csv`) or a
self-closed QRef supplier/treatment Process inside the same package
(`NET_NEW_GAP == 0`), with zero banned generic waste sinks, zero poisoned
providers, and zero unauthorized mutations to EF 3.1 protected UUID families.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "tiangong-lca-workbench.package-closure-check.v1"
ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CATALOG_REL = "workspace/references/flow-lock-v2/01_final_locked_flow_catalog_v2.csv"
DEFAULT_NEW_FLOWS_REL = "workspace/references/flow-lock-v2/06_new_flows_to_create_in_dw.csv"
DEFAULT_POISONED_REL = "workspace/references/flow-lock-v2/05_console_t3_unit_convert_and_poisoned_cleanup.csv"
DEFAULT_EF31_REL = "workspace/references/ef31-protection/effective-protected-uuid-families.csv"

# Generically pooled waste sinks prohibited by R1/R7.
BANNED_GENERIC_WASTE_UUIDS = frozenset(
    {
        "31fba8ef-0000-0000-0000-000000000000",
        "4e05fec1-0000-0000-0000-000000000000",
    }
)
BANNED_GENERIC_WASTE_PREFIXES = ("31fba8ef-", "4e05fec1-")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
IGNORED_JSON_NAMES = frozenset({"demand.json", "skeleton.json", "OUTCOME.json", "package-closure-report.json"})


def _extract_uuid(ref: str) -> str:
    m = UUID_RE.search(ref or "")
    return m.group(0).lower() if m else ""


def _flow_key(uuid_val: str | None, version_val: str | None) -> str:
    u = (uuid_val or "").strip()
    v = (version_val or "").strip()
    if not u:
        return ""
    if "@" in u:
        return u
    return f"{u}@{v}" if v else u


def _text_from_lang(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, list):
        for entry in val:
            if isinstance(entry, dict) and entry.get("#text"):
                return str(entry["#text"]).strip()
    if isinstance(val, dict) and val.get("#text"):
        return str(val["#text"]).strip()
    return ""


def _parse_reference_catalog(catalog_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_key: dict[str, dict[str, Any]] = {}
    by_cid: dict[str, dict[str, Any]] = {}
    with catalog_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            fk = (row.get("final_flow_key") or "").strip()
            cid = (row.get("canonical_flow_id") or "").strip()
            if cid:
                by_cid[cid] = row
            if fk and not fk.startswith("TO_CREATE_IN_DW"):
                by_key[fk] = row
    return by_key, by_cid


def _parse_new_flows(path: Path | None) -> tuple[set[str], set[str]]:
    cids: set[str] = set()
    names: set[str] = set()
    if not path or not path.is_file():
        return cids, names
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("canonical_flow_id"):
                cids.add(row["canonical_flow_id"].strip())
            if row.get("name_zh_clean"):
                names.add(row["name_zh_clean"].strip().casefold())
            if row.get("name_en_clean"):
                names.add(row["name_en_clean"].strip().casefold())
    return cids, names


def _parse_poisoned(path: Path | None) -> tuple[set[str], set[str]]:
    poisoned_flows: set[str] = set()
    poisoned_entities: set[str] = set()
    if not path or not path.is_file():
        return poisoned_flows, poisoned_entities
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("part") == "B_T3_POISONED_PROVIDER_DETACH" or row.get("action") == "T3_POISONED_PROVIDER_DETACH":
                fk = (row.get("from_key") or "").strip()
                ek = (row.get("entity_key") or "").strip()
                if fk:
                    poisoned_flows.add(fk)
                if ek:
                    poisoned_entities.add(ek)
    return poisoned_flows, poisoned_entities


def _parse_ef31(path: Path | None) -> set[tuple[str, str]]:
    protected: set[tuple[str, str]] = set()
    if not path or not path.is_file():
        return protected
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            dt = (row.get("dataset_type") or "").strip().lower()
            uid = (row.get("uuid") or "").strip().lower()
            if dt and uid:
                protected.add((dt, uid))
    return protected


def _extract_tidas_process(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    pds = doc["processDataSet"]
    info = pds.get("processInformation") or {}
    data_info = info.get("dataSetInformation") or {}
    uuid_val = data_info.get("UUID") or ""
    ver = ((pds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get(
        "common:dataSetVersion"
    ) or ""
    qref_block = info.get("quantitativeReference") or {}
    ref_ids_raw = qref_block.get("referenceToReferenceFlow")
    if isinstance(ref_ids_raw, list):
        ref_ids = {str(x) for x in ref_ids_raw}
    elif ref_ids_raw is not None:
        ref_ids = {str(ref_ids_raw)}
    else:
        ref_ids = set()

    exchanges_raw = (pds.get("exchanges") or {}).get("exchange") or []
    if isinstance(exchanges_raw, dict):
        exchanges_raw = [exchanges_raw]

    exchanges = []
    for ex in exchanges_raw:
        iid = str(ex.get("@dataSetInternalID") or "")
        ref_flow = ex.get("referenceToFlowDataSet") or {}
        flow_key = _flow_key(ref_flow.get("@refObjectId"), ref_flow.get("@version"))
        flow_type = (ex.get("exchangeFunction") or ex.get("flowType") or "").strip()
        exchanges.append(
            {
                "id": iid,
                "is_qref": iid in ref_ids,
                "flow_key": flow_key,
                "flow_name": _text_from_lang(ref_flow.get("common:shortDescription")),
                "direction": (ex.get("exchangeDirection") or "").strip(),
                "flow_type": flow_type,
                "unit": (ex.get("unit") or "").strip(),
            }
        )

    lci_method = ((pds.get("modellingAndValidation") or {}).get("LCIMethodAndAllocation") or {}).get("typeOfDataSet") or ""
    return {
        "kind": "process",
        "path": rel,
        "key": _flow_key(uuid_val, ver),
        "uuid": str(uuid_val).lower(),
        "tds": str(lci_method),
        "model_id": doc.get("model_id") or data_info.get("model_id"),
        "model_version": doc.get("model_version") or data_info.get("model_version"),
        "exchanges": exchanges,
    }


def _extract_tidas_flow(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    fds = doc["flowDataSet"]
    info = fds.get("flowInformation") or {}
    data_info = info.get("dataSetInformation") or {}
    uuid_val = data_info.get("UUID") or ""
    ver = ((fds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get(
        "common:dataSetVersion"
    ) or ""
    ftype = ((fds.get("modellingAndValidation") or {}).get("LCIMethod") or {}).get("typeOfDataSet") or "Product flow"
    name_block = data_info.get("name") or {}
    base_name = _text_from_lang(name_block.get("baseName"))
    return {
        "kind": "flow",
        "path": rel,
        "key": _flow_key(uuid_val, ver),
        "uuid": str(uuid_val).lower(),
        "flow_type": str(ftype),
        "name": base_name,
        "canonical_flow_id": doc.get("canonical_flow_id") or data_info.get("canonical_flow_id"),
        "unit": str(doc.get("ref_unit") or "").strip(),
    }


def _extract_tidas_model(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    mds = doc["lifeCycleModelDataSet"]
    info = mds.get("lifeCycleModelInformation") or {}
    data_info = info.get("dataSetInformation") or {}
    uuid_val = data_info.get("UUID") or ""
    ver = ((mds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get(
        "common:dataSetVersion"
    ) or ""
    procs = ((info.get("technology") or {}).get("processes") or {}).get("processInstance") or []
    if isinstance(procs, dict):
        procs = [procs]
    refs = []
    for p in procs:
        rp = p.get("referenceToProcess") or {}
        k = _flow_key(rp.get("@refObjectId"), rp.get("@version"))
        if k:
            refs.append(k)
    return {
        "kind": "model",
        "path": rel,
        "key": _flow_key(uuid_val, ver),
        "uuid": str(uuid_val).lower(),
        "version": str(ver),
        "process_refs": refs,
    }


def _extract_simplified(doc: dict[str, Any], rel: str) -> dict[str, Any] | None:
    dt = str(doc.get("dataset_type") or "").strip().lower()
    if dt not in ("process", "flow", "model"):
        return None
    uid = str(doc.get("uuid") or "").strip()
    ver = str(doc.get("version") or "01.00.000").strip()
    key = _flow_key(doc.get("key") or uid, ver if not doc.get("key") else "")
    if dt == "process":
        exchanges = []
        for idx, ex in enumerate(doc.get("exchanges") or []):
            fk = str(ex.get("flow_key") or "").strip()
            exchanges.append(
                {
                    "id": str(ex.get("id") or idx),
                    "is_qref": bool(ex.get("is_qref")),
                    "flow_key": fk,
                    "flow_name": str(ex.get("flow_name") or "").strip(),
                    "direction": str(ex.get("direction") or "").strip(),
                    "flow_type": str(ex.get("flow_type") or "Product flow").strip(),
                    "unit": str(ex.get("unit") or "").strip(),
                }
            )
        return {
            "kind": "process",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "tds": str(doc.get("type_of_dataset") or "Unit process, single operation"),
            "model_id": doc.get("model_id"),
            "model_version": doc.get("model_version"),
            "exchanges": exchanges,
        }
    if dt == "flow":
        return {
            "kind": "flow",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "flow_type": str(doc.get("flow_type") or "Product flow"),
            "name": str(doc.get("name") or "").strip(),
            "canonical_flow_id": doc.get("canonical_flow_id"),
            "unit": str(doc.get("unit") or "").strip(),
        }
    return {
        "kind": "model",
        "path": rel,
        "key": key,
        "uuid": (_extract_uuid(key) or uid).lower(),
        "version": ver,
        "process_refs": [str(r).strip() for r in (doc.get("process_refs") or []) if str(r).strip()],
    }


def _collect_datasets(package_dir: Path) -> list[dict[str, Any]]:
    datasets: list[dict[str, Any]] = []
    for path in sorted(package_dir.rglob("*.json")):
        if path.name in IGNORED_JSON_NAMES:
            continue
        rel = str(path.relative_to(package_dir))
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        if "processDataSet" in doc:
            datasets.append(_extract_tidas_process(doc, rel))
        elif "flowDataSet" in doc:
            datasets.append(_extract_tidas_flow(doc, rel))
        elif "lifeCycleModelDataSet" in doc:
            datasets.append(_extract_tidas_model(doc, rel))
        else:
            simple = _extract_simplified(doc, rel)
            if simple:
                datasets.append(simple)
    return datasets


def check_package_closure(
    package_dir: Path,
    *,
    catalog_path: Path | None = None,
    new_flows_path: Path | None = None,
    poisoned_path: Path | None = None,
    ef31_path: Path | None = None,
) -> dict[str, Any]:
    pkg = package_dir.resolve()
    cat_path = catalog_path or (ROOT / DEFAULT_CATALOG_REL)
    if not cat_path.is_file():
        raise FileNotFoundError(f"Locked Flow catalog not found: {cat_path}")

    catalog_by_key, catalog_by_cid = _parse_reference_catalog(cat_path)
    allowed_new_cids, allowed_new_names = _parse_new_flows(
        new_flows_path or (ROOT / DEFAULT_NEW_FLOWS_REL if (ROOT / DEFAULT_NEW_FLOWS_REL).is_file() else None)
    )
    poisoned_flows, poisoned_entities = _parse_poisoned(
        poisoned_path or (ROOT / DEFAULT_POISONED_REL if (ROOT / DEFAULT_POISONED_REL).is_file() else None)
    )
    ef31_protected = _parse_ef31(
        ef31_path or (ROOT / DEFAULT_EF31_REL if (ROOT / DEFAULT_EF31_REL).is_file() else None)
    )

    demand_meta: dict[str, Any] = {}
    if (pkg / "demand.json").is_file():
        demand_meta = json.loads((pkg / "demand.json").read_text(encoding="utf-8"))

    datasets = _collect_datasets(pkg)
    processes = [d for d in datasets if d["kind"] == "process"]
    flows = [d for d in datasets if d["kind"] == "flow"]
    models = [d for d in datasets if d["kind"] == "model"]

    issues: list[dict[str, Any]] = []

    if not processes:
        issues.append({"code": "no-process-dataset", "path": ".", "detail": "Package contains zero process datasets."})

    # Local flow map + QRef suppliers/handlers in this package
    local_flows_by_key = {f["key"]: f for f in flows if f.get("key")}
    local_qref_keys: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if ex.get("is_qref") and ex.get("flow_key"):
                local_qref_keys.add(ex["flow_key"])

    # 1. Target QRef match when demand.json binds a locked flow key
    target_ref = str(demand_meta.get("target_ref") or "").strip()
    canonical_id = str(demand_meta.get("canonical_flow_id") or "").strip()
    target_flow_type = str(demand_meta.get("target_type") or "").strip().lower()
    if target_flow_type == "flow" and target_ref and not target_ref.startswith("TO_CREATE_IN_DW"):
        matched_target = False
        for p in processes:
            for ex in p["exchanges"]:
                if ex.get("is_qref") and ex.get("flow_key") == target_ref:
                    matched_target = True
                    cat_row = catalog_by_key.get(target_ref)
                    if cat_row and ex.get("unit") and cat_row.get("locked_ref_unit"):
                        if ex["unit"] != cat_row["locked_ref_unit"]:
                            issues.append(
                                {
                                    "code": "target-unit-mismatch",
                                    "path": p["path"],
                                    "flow_key": target_ref,
                                    "detail": f"Expected locked unit '{cat_row['locked_ref_unit']}', got '{ex['unit']}'.",
                                }
                            )
        if not matched_target and processes:
            issues.append(
                {
                    "code": "missing-target-qref",
                    "path": ".",
                    "flow_key": target_ref,
                    "detail": f"No process QRef exchange matches demand target_ref '{target_ref}'.",
                }
            )

    # 2. Validate every dataset against EF 3.1 protection
    for ds in datasets:
        if ds["kind"] == "process" and ds.get("key") in poisoned_entities:
            issues.append(
                {
                    "code": "poisoned-entity-key",
                    "path": ds["path"],
                    "detail": f"Process key {ds['key']} is flagged for poisoned provider cleanup.",
                }
            )
        dt_plural = {"process": "processes", "flow": "flows", "model": "lifecyclemodels"}.get(ds["kind"], ds["kind"])
        if ds.get("uuid") and ((dt_plural, ds["uuid"]) in ef31_protected or (ds["kind"], ds["uuid"]) in ef31_protected):
            issues.append(
                {
                    "code": "ef31-protected-mutation",
                    "path": ds["path"],
                    "detail": f"Candidate dataset {ds['uuid']} belongs to EF 3.1 protected UUID family.",
                }
            )

    # 3. Validate all Process exchanges
    checked_tech = 0
    for p in processes:
        if demand_meta.get("closure_status") == "SYSTEM_ASSEMBLY" and "Unit process" in p.get("tds", ""):
            issues.append(
                {
                    "code": "system-layer-conflict",
                    "path": p["path"],
                    "detail": "SYSTEM_ASSEMBLY package cannot declare a UNIT_PROCESS_BASE dataset.",
                }
            )

        for ex in p["exchanges"]:
            ftype = (ex.get("flow_type") or "").lower()
            if "elementary" in ftype:
                continue
            checked_tech += 1
            fk = ex.get("flow_key") or ""
            uid = _extract_uuid(fk)
            if uid.startswith(BANNED_GENERIC_WASTE_PREFIXES):
                issues.append(
                    {
                        "code": "banned-generic-waste-sink",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Prohibited generic waste sink reference: {fk}.",
                    }
                )
                continue
            if fk in poisoned_flows:
                issues.append(
                    {
                        "code": "poisoned-flow-reference",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Poisoned flow key reference prohibited: {fk}.",
                    }
                )
                continue

            if fk in catalog_by_key:
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                if expected_unit and ex.get("unit") and ex["unit"] != expected_unit:
                    issues.append(
                        {
                            "code": "exchange-unit-mismatch",
                            "path": p["path"],
                            "flow_key": fk,
                            "detail": f"Locked catalog expects unit '{expected_unit}' for {fk}, got '{ex['unit']}'.",
                        }
                    )
            elif fk in local_flows_by_key and fk in local_qref_keys:
                expected_unit = local_flows_by_key[fk].get("unit") or ""
                if expected_unit and ex.get("unit") and ex["unit"] != expected_unit:
                    issues.append(
                        {
                            "code": "exchange-unit-mismatch",
                            "path": p["path"],
                            "flow_key": fk,
                            "detail": f"Local flow {fk} declares unit '{expected_unit}', exchange uses '{ex['unit']}'.",
                        }
                    )
            elif ex.get("is_qref") and canonical_id and canonical_id in allowed_new_cids and fk in local_flows_by_key:
                # Net-new target flow explicitly authorized in 06_new_flows_to_create_in_dw.csv
                pass
            else:
                issues.append(
                    {
                        "code": "unresolved-tech-exchange",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Exchange flow '{fk}' is neither in the locked catalog nor self-closed inside this package.",
                    }
                )

    # 4. Net-new Flow closure check (NET_NEW_GAP == 0)
    consumed_or_supplied_in_pkg: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if not ex.get("is_qref") and ex.get("flow_key"):
                consumed_or_supplied_in_pkg.add(ex["flow_key"])

    for fk, fobj in local_flows_by_key.items():
        if fk in catalog_by_key:
            continue
        has_qref_owner = fk in local_qref_keys
        is_authorized_new = bool(
            (fobj.get("canonical_flow_id") and fobj["canonical_flow_id"] in allowed_new_cids)
            or (fobj.get("name") and fobj["name"].casefold() in allowed_new_names)
            or (canonical_id and canonical_id in allowed_new_cids and has_qref_owner)
        )
        is_self_closed_internal = has_qref_owner and (fk in consumed_or_supplied_in_pkg)
        if not has_qref_owner:
            issues.append(
                {
                    "code": "unclosed-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} lacks a QRef supplier/treatment process in the same package (NET_NEW_GAP != 0).",
                }
            )
        elif not is_authorized_new and not is_self_closed_internal:
            issues.append(
                {
                    "code": "unauthorized-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} is not in 06_new_flows_to_create_in_dw.csv and has no internal consumer/producer pair.",
                }
            )

    # 5. Model & Resulting Process lineage check
    model_ids = {(m["uuid"], m["version"]) for m in models}
    for m in models:
        for pref in m.get("process_refs") or []:
            if pref in poisoned_entities:
                issues.append(
                    {
                        "code": "poisoned-model-member",
                        "path": m["path"],
                        "detail": f"Model references poisoned process {pref}.",
                    }
                )
    for p in processes:
        mid = str(p.get("model_id") or "").strip().lower()
        mver = str(p.get("model_version") or "").strip()
        if mid and models:
            if not any(mu == mid and (not mver or mv == mver) for mu, mv in model_ids):
                issues.append(
                    {
                        "code": "model-lineage-mismatch",
                        "path": p["path"],
                        "detail": f"Resulting process declares model_id={mid}@{mver} absent from package models.",
                    }
                )

    return {
        "schema": SCHEMA,
        "ok": len(issues) == 0,
        "package": str(pkg),
        "summary": {
            "processes": len(processes),
            "flows": len(flows),
            "models": len(models),
            "checked_tech_exchanges": checked_tech,
            "issue_count": len(issues),
        },
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_dir", type=Path, help="Run/package directory (e.g. workspace/runs/P2-W1-001)")
    parser.add_argument("--catalog", type=Path, help="Override 01_final_locked_flow_catalog_v2.csv path")
    parser.add_argument("--new-flows", type=Path, help="Override 06_new_flows_to_create_in_dw.csv path")
    parser.add_argument("--poisoned", type=Path, help="Override 05_console_t3_unit_convert_and_poisoned_cleanup.csv path")
    parser.add_argument("--ef31", type=Path, help="Override effective-protected-uuid-families.csv path")
    parser.add_argument("--json", action="store_true", help="Accepted for compatibility (output is always JSON)")
    args = parser.parse_args(argv)
    try:
        report = check_package_closure(
            args.package_dir,
            catalog_path=args.catalog,
            new_flows_path=args.new_flows,
            poisoned_path=args.poisoned,
            ef31_path=args.ef31,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except FileNotFoundError as exc:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
