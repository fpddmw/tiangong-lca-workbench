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
import os
import re
import sys
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from flow_registry import (  # noqa: E402
    DEFAULT_OVERLAY_REL,
    load_overlay,
    parse_forbidden_held_m3,
    resolve_overlay_path,
)

SCHEMA = "tiangong-lca-workbench.package-closure-check.v1"
ROOT = BIN_DIR.parent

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
FLOW_KEY_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}", re.IGNORECASE)
IGNORED_JSON_NAMES = frozenset(
    {
        "demand.json",
        "skeleton.json",
        "OUTCOME.json",
        "package-closure-report.json",
        "console_action_needed.json",
        "counterexample-held-m3-closure-report.json",
        "reference-documents.json",
        "flow-contract.json",
        "process-contract.json",
    }
)
IGNORED_DIR_NAMES = frozenset({"ref-flows", "readbacks", "receipts", "__pycache__"})
IGNORED_SUFFIXES = (
    "-closure-report.json",
    "-create-request.json",
    "-validation.json",
    "-validation-offline.json",
    "-validation-online.json",
)
ILCD_FP_UUID_TO_UNIT = {
    "93a60a56-a3c8-11da-a746-0800200b9a66": "kg",      # Mass
    "93a60a56-a3c8-22da-a746-0800200c9a66": "m3",      # Volume
    "93a60a56-a3c8-11da-a746-0800200c9a66": "MJ",      # Net calorific value
    "93a60a56-a3c8-14da-a746-0800200c9a66": "MJ",      # Gross calorific value
    "93a60a56-a3c8-19da-a746-0800200c9a66": "m2",      # Area
    "01846770-4cfe-4a25-8ad9-919d8d378345": "Item(s)", # Number of items
    "838aaa20-0117-11db-92e3-0800200c9a66": "t*km",    # Goods transport
}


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


def _all_texts_from_lang(val: Any) -> list[str]:
    texts: list[str] = []
    if isinstance(val, str):
        if val.strip():
            texts.append(val.strip())
    elif isinstance(val, list):
        for entry in val:
            if isinstance(entry, dict) and entry.get("#text"):
                t = str(entry["#text"]).strip()
                if t and t not in texts:
                    texts.append(t)
    elif isinstance(val, dict) and val.get("#text"):
        t = str(val["#text"]).strip()
        if t:
            texts.append(t)
    return texts


def _extract_tidas_flow_ref_unit(fds: dict[str, Any]) -> str:
    info = fds.get("flowInformation") or {}
    ref_fp_id = str((info.get("quantitativeReference") or {}).get("referenceToReferenceFlowProperty") or "").strip()
    fps = (fds.get("flowProperties") or {}).get("flowProperty") or []
    if isinstance(fps, dict):
        fps = [fps]
    chosen = None
    for fp in fps:
        if isinstance(fp, dict) and ref_fp_id and str(fp.get("@dataSetInternalID") or "") == ref_fp_id:
            chosen = fp
            break
    if chosen is None and fps and isinstance(fps[0], dict):
        chosen = fps[0]
    if not isinstance(chosen, dict):
        return ""
    ref = chosen.get("referenceToFlowPropertyDataSet") or {}
    fp_uuid = _extract_uuid(str(ref.get("@refObjectId") or ""))
    if fp_uuid in ILCD_FP_UUID_TO_UNIT:
        return ILCD_FP_UUID_TO_UNIT[fp_uuid]
    desc = " ".join(_all_texts_from_lang(ref.get("common:shortDescription"))).casefold()
    if "mass" in desc or "质量" in desc:
        return "kg"
    if "volume" in desc or "体积" in desc:
        return "m3"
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


_parse_forbidden_held_m3 = parse_forbidden_held_m3


def _unwrap_flow_dataset(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    if "flowDataSet" in entry:
        return entry
    content = entry.get("content")
    if isinstance(content, dict) and "flowDataSet" in content:
        return content
    record = (entry.get("data") or {}).get("record") if isinstance(entry.get("data"), dict) else None
    if isinstance(record, dict):
        rec_content = record.get("content")
        if isinstance(rec_content, dict) and "flowDataSet" in rec_content:
            return rec_content
    return None


def _extract_flows_from_json_payload(payload: Any, label: str, ref_flows_by_key: dict[str, dict[str, Any]]) -> None:
    entries: list[Any]
    if isinstance(payload, dict) and isinstance(payload.get("documents"), list):
        entries = payload["documents"]
    elif isinstance(payload, list):
        entries = payload
    else:
        entries = [payload]
    for item in entries:
        flow_doc = _unwrap_flow_dataset(item)
        if flow_doc is None:
            continue
        flow_meta = _extract_tidas_flow(flow_doc, label)
        if flow_meta.get("key"):
            ref_flows_by_key[flow_meta["key"]] = flow_meta


def _load_reference_flows(
    package_dir: Path,
    explicit_paths: list[Path] | tuple[Path, ...] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load read-only reference Flow datasets without adding them to authored datasets."""
    ref_flows_by_key: dict[str, dict[str, Any]] = {}
    auto_path = package_dir / "reference-documents.json"
    sources: list[tuple[Path, bool]] = []
    if auto_path.is_file():
        sources.append((auto_path, False))
    for raw_path in explicit_paths or ():
        sources.append((Path(raw_path), True))

    for src, required in sources:
        if not src.exists():
            if required:
                raise FileNotFoundError(f"Reference documents path not found: {src}")
            continue
        json_files = sorted(src.rglob("*.json")) if src.is_dir() else [src]
        for jf in json_files:
            try:
                payload = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            _extract_flows_from_json_payload(payload, str(jf), ref_flows_by_key)
    return ref_flows_by_key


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
    uuid_val = data_info.get("common:UUID") or data_info.get("UUID") or ""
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
    uuid_val = data_info.get("common:UUID") or data_info.get("UUID") or ""
    ver = ((fds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get(
        "common:dataSetVersion"
    ) or ""
    ftype = ((fds.get("modellingAndValidation") or {}).get("LCIMethod") or {}).get("typeOfDataSet") or "Product flow"
    name_block = data_info.get("name") or {}
    names = _all_texts_from_lang(name_block.get("baseName"))
    base_name = names[0] if names else ""
    unit = str(doc.get("ref_unit") or "").strip() or _extract_tidas_flow_ref_unit(fds)
    return {
        "kind": "flow",
        "path": rel,
        "key": _flow_key(uuid_val, ver),
        "uuid": str(uuid_val).lower(),
        "flow_type": str(ftype),
        "name": base_name,
        "names": names,
        "canonical_flow_id": doc.get("canonical_flow_id") or data_info.get("canonical_flow_id"),
        "unit": unit,
    }


def _extract_tidas_model(doc: dict[str, Any], rel: str) -> dict[str, Any]:
    mds = doc["lifeCycleModelDataSet"]
    info = mds.get("lifeCycleModelInformation") or {}
    data_info = info.get("dataSetInformation") or {}
    uuid_val = data_info.get("common:UUID") or data_info.get("UUID") or ""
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
        name_str = str(doc.get("name") or "").strip()
        return {
            "kind": "flow",
            "path": rel,
            "key": key,
            "uuid": (_extract_uuid(key) or uid).lower(),
            "flow_type": str(doc.get("flow_type") or "Product flow"),
            "name": name_str,
            "names": [name_str] if name_str else [],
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
        rel_path = path.relative_to(package_dir)
        if path.name in IGNORED_JSON_NAMES or path.name.startswith("readback-") or path.name.endswith(IGNORED_SUFFIXES):
            continue
        if set(rel_path.parts[:-1]) & IGNORED_DIR_NAMES:
            continue
        rel = str(rel_path)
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
    reference_documents_paths: list[Path] | tuple[Path, ...] | None = None,
    overlay_path: Path | None = None,
) -> dict[str, Any]:
    pkg = package_dir.resolve()
    cat_path = catalog_path or (ROOT / DEFAULT_CATALOG_REL)
    if not cat_path.is_file():
        raise FileNotFoundError(f"Locked Flow catalog not found: {cat_path}")

    resolved_new_flows = new_flows_path or (ROOT / DEFAULT_NEW_FLOWS_REL if (ROOT / DEFAULT_NEW_FLOWS_REL).is_file() else None)
    catalog_by_key, catalog_by_cid = _parse_reference_catalog(cat_path)
    if overlay_path is not None:
        resolved_overlay = overlay_path
    elif catalog_path is not None and not os.environ.get("TIANGONG_FLOW_OVERLAY_PATH", "").strip():
        resolved_overlay = catalog_path.parent / "flow_registry_overlay.jsonl"
    else:
        resolved_overlay = resolve_overlay_path(ROOT)
    overlay_by_cid, _ = load_overlay(resolved_overlay)
    for cid, entry in overlay_by_cid.items():
        fk = str(entry.get("flow_key") or "").strip()
        if not fk:
            continue
        synth_row = {
            "canonical_flow_id": cid,
            "final_flow_key": fk,
            "locked_ref_unit": str(entry.get("ref_unit") or "").strip(),
            "closure_status": f"OVERLAY_{str(entry.get('status') or 'state0_saved').upper()}",
            "_source": "overlay",
        }
        if fk not in catalog_by_key:
            catalog_by_key[fk] = synth_row
        existing_cid_row = catalog_by_cid.get(cid)
        if existing_cid_row is None or str(existing_cid_row.get("final_flow_key") or "").startswith("TO_CREATE_IN_DW"):
            catalog_by_cid[cid] = synth_row

    allowed_new_cids, allowed_new_names = _parse_new_flows(resolved_new_flows)
    poisoned_flows, poisoned_entities = _parse_poisoned(
        poisoned_path or (ROOT / DEFAULT_POISONED_REL if (ROOT / DEFAULT_POISONED_REL).is_file() else None)
    )
    ef31_protected = _parse_ef31(
        ef31_path or (ROOT / DEFAULT_EF31_REL if (ROOT / DEFAULT_EF31_REL).is_file() else None)
    )
    ref_flows_by_key = _load_reference_flows(pkg, reference_documents_paths)
    forbidden_held_m3_keys, forbidden_held_m3_uuids = parse_forbidden_held_m3(cat_path, resolved_new_flows)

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

    # 1. Target QRef match when demand.json binds a locked flow key (or locked canonical unit)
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
    elif canonical_id and canonical_id in catalog_by_cid:
        expected_target_unit = (catalog_by_cid[canonical_id].get("locked_ref_unit") or "").strip()
        if expected_target_unit:
            for p in processes:
                for ex in p["exchanges"]:
                    fk = ex.get("flow_key") or ""
                    if ex.get("is_qref") and fk in local_flows_by_key:
                        local_unit = (local_flows_by_key[fk].get("unit") or "").strip()
                        if local_unit and local_unit != expected_target_unit:
                            issues.append(
                                {
                                    "code": "target-unit-mismatch",
                                    "path": local_flows_by_key[fk]["path"],
                                    "flow_key": fk,
                                    "detail": f"Canonical target '{canonical_id}' expects locked unit '{expected_target_unit}', local flow declares '{local_unit}'.",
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
    checked_elem = 0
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
            fk = ex.get("flow_key") or ""
            uid = _extract_uuid(fk)
            ftype = (ex.get("flow_type") or "").lower()
            local_ftype = (local_flows_by_key.get(fk, {}).get("flow_type") or "").lower()
            ref_flow = ref_flows_by_key.get(fk)
            ref_ftype = (ref_flow.get("flow_type") or "").lower() if ref_flow else ""
            if "elementary" in ftype or "elementary" in local_ftype or "elementary" in ref_ftype:
                checked_elem += 1
                continue
            if uid.startswith(BANNED_GENERIC_WASTE_PREFIXES):
                checked_tech += 1
                issues.append(
                    {
                        "code": "banned-generic-waste-sink",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Prohibited generic waste sink reference: {fk}.",
                    }
                )
                continue
            if fk in forbidden_held_m3_keys or (uid and uid in forbidden_held_m3_uuids):
                checked_tech += 1
                issues.append(
                    {
                        "code": "forbidden-held-m3-flow",
                        "path": p["path"],
                        "flow_key": fk,
                        "detail": f"Legacy HELD_M3 flow '{fk}' is prohibited (m3/kg mixed consumers); use the clean replacement kg Flow.",
                    }
                )
                continue
            if fk in poisoned_flows:
                checked_tech += 1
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
                checked_tech += 1
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                actual_unit = ex.get("unit") or (ref_flow.get("unit") if ref_flow else "")
                if expected_unit and actual_unit and actual_unit != expected_unit:
                    issues.append(
                        {
                            "code": "exchange-unit-mismatch",
                            "path": p["path"],
                            "flow_key": fk,
                            "detail": f"Locked catalog expects unit '{expected_unit}' for {fk}, got '{actual_unit}'.",
                        }
                    )
            elif fk in local_flows_by_key and fk in local_qref_keys:
                checked_tech += 1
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
                checked_tech += 1
            elif ref_flow is None and uid and ("flows", uid) in ef31_protected:
                checked_elem += 1
                continue
            else:
                checked_tech += 1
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
        candidate_names = fobj.get("names") or ([fobj["name"]] if fobj.get("name") else [])
        is_authorized_new = bool(
            (fobj.get("canonical_flow_id") and fobj["canonical_flow_id"] in allowed_new_cids)
            or any(n.casefold() in allowed_new_names for n in candidate_names)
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
            "overlay_flows_loaded": len(overlay_by_cid),
            "reference_flows_loaded": len(ref_flows_by_key),
            "checked_tech_exchanges": checked_tech,
            "checked_elementary_exchanges": checked_elem,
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
    parser.add_argument(
        "--reference-documents",
        action="append",
        type=Path,
        default=None,
        help="Read-only reference Flow JSON file or directory (repeatable; e.g. reference-documents.json or ref-flows/)",
    )
    parser.add_argument("--overlay", type=Path, help=f"Override {DEFAULT_OVERLAY_REL} path")
    parser.add_argument("--json", action="store_true", help="Accepted for compatibility (output is always JSON)")
    args = parser.parse_args(argv)
    try:
        report = check_package_closure(
            args.package_dir,
            catalog_path=args.catalog,
            new_flows_path=args.new_flows,
            poisoned_path=args.poisoned,
            ef31_path=args.ef31,
            reference_documents_paths=args.reference_documents,
            overlay_path=args.overlay,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except FileNotFoundError as exc:
        print(json.dumps({"schema": SCHEMA, "ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
