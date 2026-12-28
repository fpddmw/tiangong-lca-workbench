#!/usr/bin/env python3
"""Neutral stdlib compiler: LCIMiner audited LCI -> TIDAS and requested LCIA results."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple
import uuid

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
VER_RE = re.compile(r"^\d{2}\.\d{2}\.\d{3}$")
NS_UUID = uuid.UUID("a34e9f1b-6d2c-4f08-9b7a-1e8c5d0f2b41")
TIDAS_ROOT_KEYS = (
    "processDataSet", "flowDataSet", "flowPropertyDataSet",
    "unitGroupDataSet", "sourceDataSet", "contactDataSet",
)
PRIVATE_NAMES = {".env", "auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json", "session.json"}
AUDIT_HEADERS = [
    "row_kind", "item_id", "stage", "raw_name", "raw_amount", "raw_unit",
    "unit_conversion_factor", "linked_amount", "linked_unit", "flow_type", "direction",
    "process_uuid", "process_version", "flow_uuid", "flow_version",
    "aggregated_key", "source_doc", "source_page", "source_table", "rationale",
]


def _cli_bin() -> str:
    return os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"


def _fail(msg: str) -> None:
    raise ValueError(msg)


def _num(val: Any, field: str, *, positive: bool = False) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        _fail(f"{field} must be a finite number (got {val!r})")
    fval = float(val)
    if not math.isfinite(fval):
        _fail(f"{field} must be finite (got {val!r})")
    if positive and fval <= 0.0:
        _fail(f"{field} must be > 0 (got {val!r})")
    if not positive and fval < 0.0:
        _fail(f"{field} must be >= 0 (got {val!r})")
    return fval


def _fmt(val: float) -> str:
    return f"{val:.12g}"


def _uuid(val: Any, field: str) -> str:
    if not isinstance(val, str) or not UUID_RE.fullmatch(val.strip()):
        _fail(f"{field} must be a valid UUID (got {val!r})")
    return val.strip().lower()


def _ver(val: Any, field: str) -> str:
    if not isinstance(val, str) or not VER_RE.fullmatch(val.strip()):
        _fail(f"{field} must match NN.NN.NNN (got {val!r})")
    return val.strip()


def _text(val: Any, field: str, *, required: bool = True) -> str:
    if val is None and not required:
        return ""
    if not isinstance(val, str) or (required and not val.strip()):
        _fail(f"{field} must be a non-empty string (got {val!r})")
    return val.strip()


def _run_cmd(args: List[str], *, timeout: int = 180) -> Tuple[int, Any, str, str]:
    cmd = [_cli_bin()] + args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, None, "", str(exc)
    out = (proc.stdout or "").strip()
    parsed = None
    if out:
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            parsed = None
    return proc.returncode, parsed, out, (proc.stderr or "").strip()


def _resolve_ef31_methods() -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    rc, payload, out, err = _run_cmd(["setup", "model-calculation", "--check", "--json"], timeout=30)
    data = payload.get("data") if isinstance(payload, dict) else None
    if rc != 0 or not isinstance(data, dict) or data.get("status") != "ready":
        _fail(f"tiangong-lca model engine not ready: {err or out}")
    static_cache = data.get("staticCache")
    if not isinstance(static_cache, str) or not static_cache.strip():
        _fail("setup model-calculation returned no staticCache path")
    manifest_path = Path(static_cache) / "lciamethods" / "cache_manifest.json"
    if not manifest_path.is_file():
        _fail(f"Missing LCIA cache_manifest.json: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("release_ready") is not True:
        _fail("LCIA static cache cache_manifest.json is not release_ready")
    methods: List[Dict[str, str]] = []
    for row in manifest.get("methods") or []:
        if not isinstance(row, dict):
            continue
        mid = _uuid(row.get("method_id"), "cache_manifest.method_id")
        mver = _ver(row.get("method_version"), "cache_manifest.method_version")
        methods.append({"id": mid, "version": mver})
    if not methods:
        _fail("No verified LCIA methods found in cache_manifest.json")
    return methods, {"engineVersion": data.get("engineVersion"), "methodCount": len(methods)}


def _validate_methods(raw_methods: Any, *, resolve: bool) -> Tuple[Any, Dict[str, Any]]:
    if raw_methods is None or raw_methods == "" or (isinstance(raw_methods, str) and raw_methods.strip().upper() == "EF3.1-25"):
        if resolve:
            return _resolve_ef31_methods()
        return "EF3.1-25", {}
    if not isinstance(raw_methods, list) or not raw_methods:
        _fail("methods must be 'EF3.1-25' or a non-empty list of {id, version}")
    out: List[Dict[str, str]] = []
    for i, entry in enumerate(raw_methods):
        if not isinstance(entry, dict):
            _fail(f"methods[{i}] must be an object")
        out.append({"id": _uuid(entry.get("id"), f"methods[{i}].id"), "version": _ver(entry.get("version"), f"methods[{i}].version")})
    return out, {"methodCount": len(out)}


def _validate_audit_status(raw: Any, allow_unresolved: bool) -> Tuple[Dict[str, Any], bool, str]:
    if not isinstance(raw, dict):
        _fail("audit_status must be an object")
    for key in ("numeric_passed", "logic_passed", "struct_passed"):
        val = raw.get(key)
        if not isinstance(val, bool):
            _fail(f"audit_status.{key} must be a strict boolean (got {val!r})")
    attempts = raw.get("reflection_attempts")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        _fail(f"audit_status.reflection_attempts must be a non-bool integer >= 1 (got {attempts!r})")
    refl = raw.get("reflection_result")
    if not isinstance(refl, str):
        _fail(f"audit_status.reflection_result must be a string (got {refl!r})")
    axes_ok = raw["numeric_passed"] and raw["logic_passed"] and raw["struct_passed"]
    refl_ok = refl.strip() == "0"
    passed = axes_ok and refl_ok
    if not passed and not allow_unresolved:
        reasons = [k for k in ("numeric_passed", "logic_passed", "struct_passed") if not raw[k]]
        if not refl_ok:
            reasons.append(f"reflection_result={refl!r}")
        _fail(f"Audit/reflection gate failed ({', '.join(reasons)}); pass --allow-unresolved to compile with honest marker")
    note = "" if passed else "UNRESOLVED AUDIT: compiled with --allow-unresolved"
    norm = {
        "numeric_passed": raw["numeric_passed"],
        "logic_passed": raw["logic_passed"],
        "struct_passed": raw["struct_passed"],
        "reflection_attempts": attempts,
        "reflection_result": refl,
    }
    return norm, passed, note


def _validate_entry(raw: Any, idx: int, *, force_elementary: bool, seen_ids: set[str]) -> Dict[str, Any]:
    label = f"{'direct_emissions' if force_elementary else 'items'}[{idx}]"
    if not isinstance(raw, dict):
        _fail(f"{label} must be an object")
    item_id = _text(raw.get("item_id") or (f"DE-{idx+1:03d}" if force_elementary else None), f"{label}.item_id")
    if item_id in seen_ids:
        _fail(f"Duplicate item_id: {item_id}")
    seen_ids.add(item_id)
    flow_type = _text(raw.get("flow_type") or ("Elementary flow" if force_elementary else None), f"{label}.flow_type")
    if flow_type not in ("Product flow", "Waste flow", "Elementary flow"):
        _fail(f"{label}.flow_type invalid: {flow_type!r}")
    if force_elementary and flow_type != "Elementary flow":
        _fail(f"{label} in direct_emissions must be 'Elementary flow' (got {flow_type!r})")
    direction = _text(raw.get("direction") or ("Output" if force_elementary else None), f"{label}.direction")
    if direction not in ("Input", "Output"):
        _fail(f"{label}.direction must be 'Input' or 'Output' (got {direction!r})")
    has_proc = raw.get("process_uuid") not in (None, "") or raw.get("process_version") not in (None, "")
    proc_uuid: Optional[str] = None
    proc_ver: Optional[str] = None
    if flow_type == "Product flow":
        if direction != "Input":
            _fail(f"{label}: Product flow must have direction='Input' (got {direction!r})")
        proc_uuid = _uuid(raw.get("process_uuid"), f"{label}.process_uuid")
        proc_ver = _ver(raw.get("process_version"), f"{label}.process_version")
    elif flow_type == "Waste flow":
        if direction != "Output":
            _fail(f"{label}: Waste flow must have direction='Output' (got {direction!r})")
        proc_uuid = _uuid(raw.get("process_uuid"), f"{label}.process_uuid")
        proc_ver = _ver(raw.get("process_version"), f"{label}.process_version")
    elif has_proc:
        _fail(f"{label}: Elementary flow must not specify process_uuid/process_version")
    flow_uuid = _uuid(raw.get("flow_uuid"), f"{label}.flow_uuid")
    flow_ver = _ver(raw.get("flow_version"), f"{label}.flow_version")
    if force_elementary and "raw_amount" not in raw and "linked_amount" in raw:
        linked_amount = _num(raw.get("linked_amount"), f"{label}.linked_amount")
        raw_amount, factor = linked_amount, 1.0
        raw_unit = _text(raw.get("linked_unit"), f"{label}.linked_unit")
        linked_unit = raw_unit
    else:
        raw_amount = _num(raw.get("raw_amount"), f"{label}.raw_amount")
        factor = _num(raw.get("unit_conversion_factor"), f"{label}.unit_conversion_factor", positive=True)
        linked_amount = _num(raw.get("linked_amount"), f"{label}.linked_amount")
        expected = raw_amount * factor
        tol = max(1e-9, 1e-6 * max(abs(expected), abs(linked_amount)))
        if abs(expected - linked_amount) > tol:
            _fail(f"{label}: unit mismatch ({raw_amount} * {factor} = {expected} != {linked_amount})")
        raw_unit = _text(raw.get("raw_unit"), f"{label}.raw_unit")
        linked_unit = _text(raw.get("linked_unit"), f"{label}.linked_unit")
    return {
        "row_kind": "direct_emission" if force_elementary else "item",
        "item_id": item_id,
        "stage": _text(raw.get("stage"), f"{label}.stage", required=False),
        "raw_name": _text(raw.get("raw_name"), f"{label}.raw_name", required=False),
        "raw_amount": raw_amount, "raw_unit": raw_unit, "unit_conversion_factor": factor,
        "linked_amount": linked_amount, "linked_unit": linked_unit,
        "flow_type": flow_type, "direction": direction,
        "process_uuid": proc_uuid or "", "process_version": proc_ver or "",
        "flow_uuid": flow_uuid, "flow_version": flow_ver,
        "source_doc": _text(raw.get("source_doc"), f"{label}.source_doc", required=False),
        "source_page": "" if raw.get("source_page") is None else str(raw.get("source_page")),
        "source_table": _text(raw.get("source_table"), f"{label}.source_table", required=False),
        "rationale": _text(raw.get("rationale"), f"{label}.rationale", required=False),
    }


def _optional_list(raw: Dict[str, Any], key: str) -> List[Any]:
    if key not in raw or raw[key] is None:
        return []
    val = raw[key]
    if not isinstance(val, list):
        _fail(f"{key} must be a list (got {type(val).__name__})")
    return val


def _sync_local_datasets(local_dir: Optional[Path], target_dir: Path) -> List[Path]:
    if target_dir.exists() or target_dir.is_symlink():
        if target_dir.is_symlink():
            target_dir.unlink()
        else:
            shutil.rmtree(target_dir)
    if local_dir is None:
        return []
    if local_dir.is_symlink() or not local_dir.is_dir():
        _fail(f"--local-datasets-dir must be a real directory: {local_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: List[Path] = []
    for src in sorted(local_dir.rglob("*.json")):
        st = src.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            _fail(f"Symlink or non-regular file rejected in local datasets: {src.name}")
        if src.name.lower() in PRIVATE_NAMES or src.name.lower().startswith(".env."):
            _fail(f"Forbidden private filename in local datasets: {src.name}")
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not any(k in data for k in TIDAS_ROOT_KEYS):
            continue
        dst = target_dir / src.relative_to(local_dir)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        copied.append(dst)
    return copied


def _build_tidas_files(
    product: Dict[str, Any], audit_status: Dict[str, Any], entries: List[Dict[str, Any]],
    unresolved_note: str, ds_dir: Path,
) -> Tuple[Path, List[Path], Dict[str, str], int]:
    ds_dir.mkdir(parents=True, exist_ok=True)
    name, ver, amount, unit, geo = product["name"], product["version"], product["amount"], product["unit"], product["geography"]
    seed = f"{name}|{ver}|{unit}|{geo}"
    model_uuid = str(uuid.uuid5(NS_UUID, f"model|{seed}"))
    fg_proc_uuid = str(uuid.uuid5(NS_UUID, f"process|{seed}"))
    fg_flow_uuid = str(uuid.uuid5(NS_UUID, f"flow|{seed}"))
    fp_uuid = str(uuid.uuid5(NS_UUID, f"flowprop|{unit}"))
    ug_uuid = str(uuid.uuid5(NS_UUID, f"unitgroup|{unit}"))
    tag_name = f"[UNRESOLVED AUDIT] {name}" if unresolved_note else name
    ds_comment = (
        f"lciminer audit numeric={audit_status['numeric_passed']} logic={audit_status['logic_passed']} "
        f"struct={audit_status['struct_passed']} reflection_attempts={audit_status['reflection_attempts']} "
        f"reflection_result={audit_status['reflection_result']!r}"
        + (f"; {unresolved_note}" if unresolved_note else "")
    )
    agg_sup: Dict[Tuple[str, str, str, str, str, str], Dict[str, Any]] = {}
    agg_elem: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for row in entries:
        if row["flow_type"] == "Elementary flow":
            key_e = (row["flow_uuid"], row["flow_version"], row["direction"], row["flow_type"])
            row["aggregated_key"] = "|".join(key_e)
            grp = agg_elem.setdefault(key_e, {"amount": 0.0, "ids": []})
        else:
            key_s = (row["process_uuid"], row["process_version"], row["flow_uuid"], row["flow_version"], row["direction"], row["flow_type"])
            row["aggregated_key"] = "|".join(key_s)
            grp = agg_sup.setdefault(key_s, {"amount": 0.0, "ids": []})
        grp["amount"] += row["linked_amount"]
        grp["ids"].append(row["item_id"])

    exchanges: List[Dict[str, Any]] = [{
        "@dataSetInternalID": "1", "meanAmount": _fmt(amount), "resultingAmount": _fmt(amount),
        "exchangeDirection": "Output", "quantitativeReference": True,
        "referenceToFlowDataSet": {"@refObjectId": fg_flow_uuid, "@version": ver},
    }]
    next_eid, next_iid = 2, 2
    sup_instances: Dict[Tuple[str, str], Dict[str, Any]] = {}
    fg_out_conns: List[Dict[str, Any]] = []
    for key_s, grp in sorted(agg_sup.items()):
        p_uid, p_ver, f_uid, f_ver, direction, _ = key_s
        exchanges.append({
            "@dataSetInternalID": str(next_eid), "meanAmount": _fmt(grp["amount"]), "resultingAmount": _fmt(grp["amount"]),
            "exchangeDirection": direction, "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": f_ver},
            "generalComment": {"@xml:lang": "en", "#text": f"items={','.join(grp['ids'])}"},
        })
        next_eid += 1
        inst = sup_instances.get((p_uid, p_ver))
        if inst is None:
            inst = {
                "@dataSetInternalID": str(next_iid), "@multiplicationFactor": "1",
                "referenceToProcess": {"@refObjectId": p_uid, "@version": p_ver}, "_out_conns": [],
            }
            sup_instances[(p_uid, p_ver)] = inst
            next_iid += 1
        if direction == "Input":
            inst["_out_conns"].append({"@flowUUID": f_uid, "@version": f_ver, "downstreamProcess": [{"@id": "1", "@flowUUID": f_uid, "@version": f_ver}]})
        else:
            fg_out_conns.append({"@flowUUID": f_uid, "@version": f_ver, "downstreamProcess": [{"@id": inst["@dataSetInternalID"], "@flowUUID": f_uid, "@version": f_ver}]})
    for key_e, grp in sorted(agg_elem.items()):
        f_uid, f_ver, direction, _ = key_e
        exchanges.append({
            "@dataSetInternalID": str(next_eid), "meanAmount": _fmt(grp["amount"]), "resultingAmount": _fmt(grp["amount"]),
            "exchangeDirection": direction, "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": f_ver},
            "generalComment": {"@xml:lang": "en", "#text": f"items={','.join(grp['ids'])}"},
        })
        next_eid += 1

    fg_inst: Dict[str, Any] = {"@dataSetInternalID": "1", "@multiplicationFactor": "1", "referenceToProcess": {"@refObjectId": fg_proc_uuid, "@version": ver}}
    if fg_out_conns:
        fg_inst["connections"] = {"outputExchange": fg_out_conns}
    instances: List[Dict[str, Any]] = [fg_inst]
    for inst in sup_instances.values():
        conns = inst.pop("_out_conns")
        if conns:
            inst["connections"] = {"outputExchange": conns}
        instances.append(inst)

    docs = {
        "model.json": {"lifeCycleModelDataSet": {
            "lifeCycleModelInformation": {
                "dataSetInformation": {"common:UUID": model_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": tag_name}}, "common:generalComment": {"@xml:lang": "en", "#text": ds_comment}},
                "quantitativeReference": {"referenceToReferenceProcess": 1},
                "technology": {"processes": {"processInstance": instances}},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
        }},
        "assembly_process.json": {"processDataSet": {
            "processInformation": {
                "dataSetInformation": {"common:UUID": fg_proc_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": tag_name}}, "common:generalComment": {"@xml:lang": "en", "#text": ds_comment}},
                "quantitativeReference": {"referenceToReferenceFlow": "1"},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": geo}},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "exchanges": {"exchange": exchanges},
        }},
        "product_flow.json": {"flowDataSet": {
            "flowInformation": {"dataSetInformation": {"common:UUID": fg_flow_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": name}}}, "quantitativeReference": {"referenceToReferenceFlowProperty": "0"}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
            "flowProperties": {"flowProperty": [{"@dataSetInternalID": "0", "referenceToFlowPropertyDataSet": {"@refObjectId": fp_uuid, "@version": "01.00.000"}, "meanValue": "1"}]},
        }},
        "flow_property.json": {"flowPropertyDataSet": {
            "flowPropertiesInformation": {"dataSetInformation": {"common:UUID": fp_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": f"Quantity ({unit})"}}}, "quantitativeReference": {"referenceToReferenceUnitGroup": {"@refObjectId": ug_uuid, "@version": "01.00.000"}}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}},
        }},
        "unit_group.json": {"unitGroupDataSet": {
            "unitGroupInformation": {"dataSetInformation": {"common:UUID": ug_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": f"Units ({unit})"}}}, "quantitativeReference": {"referenceToReferenceUnit": "0"}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}},
            "units": {"unit": [{"@dataSetInternalID": "0", "name": unit, "meanValue": "1"}]},
        }},
    }
    for fname, doc in docs.items():
        (ds_dir / fname).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ds_paths = [ds_dir / fn for fn in ("assembly_process.json", "product_flow.json", "flow_property.json", "unit_group.json")]
    return ds_dir / "model.json", ds_paths, {"model_uuid": model_uuid, "assembly_process_uuid": fg_proc_uuid, "product_flow_uuid": fg_flow_uuid}, len(sup_instances)


def _count_validate_issues(kind: str, path: Path) -> Dict[str, Any]:
    rc, payload, out, err = _run_cmd(["dataset", kind, "validate", "--input", str(path), "--json"], timeout=30)
    data = payload.get("data") if isinstance(payload, dict) else None
    val = data.get("validation") if isinstance(data, dict) else None
    if isinstance(val, dict):
        raw_count = val.get("issue_count")
        if not isinstance(raw_count, bool) and isinstance(raw_count, int):
            issues: Optional[int] = raw_count
        else:
            issues = len(val["issues"]) if isinstance(val.get("issues"), list) else None
        return {"exit_code": rc, "valid": bool(val.get("ok") is True), "issue_count": issues, "status": val.get("status")}
    summary_msg = payload.get("summary") if isinstance(payload, dict) else None
    return {"exit_code": rc, "valid": False, "issue_count": None, "note": str(summary_msg or err or out)[:200]}


def _run_calculate(out_p: Path, req_path: Path) -> Dict[str, Any]:
    prep_input = out_p / "prepared_input.json"
    rc_p, pl_p, out_pt, err_p = _run_cmd(["dataset", "model", "prepare", "--input", str(req_path), "--output", str(prep_input), "--json"], timeout=180)
    if rc_p != 0 or not isinstance(pl_p, dict) or pl_p.get("status") != "completed":
        _fail(f"tiangong-lca prepare failed: {err_p or out_pt}")
    lcia_path = out_p / "lcia_25.json"
    with tempfile.TemporaryDirectory(prefix=".calc-run-", dir=out_p) as tmp_dir:
        run_dir = Path(tmp_dir) / "run"
        rc_c, pl_c, out_c, err_c = _run_cmd(["dataset", "model", "calculate", "--file", str(prep_input), "--output-dir", str(run_dir), "--json"], timeout=180)
        if rc_c != 0 or not isinstance(pl_c, dict) or pl_c.get("status") != "completed":
            _fail(f"tiangong-lca calculate failed: {err_c or out_c}")
        rc_l, pl_l, out_l, err_l = _run_cmd(["calculation", "result", "--dir", str(run_dir), "--kind", "lcia", "--output", str(lcia_path), "--json"], timeout=60)
        if rc_l != 0 or not isinstance(pl_l, dict) or pl_l.get("status") != "completed":
            _fail(f"tiangong-lca calculation result failed: {err_l or out_l}")
        for fname in ("prepared.json", "result.json"):
            src = run_dir / fname
            if not src.is_file():
                _fail(f"Missing calculation output: {fname}")
            shutil.copyfile(src, out_p / fname)
    if not lcia_path.is_file():
        _fail("Missing calculation output: lcia_25.json")
    lcia_data = json.loads(lcia_path.read_text(encoding="utf-8"))
    if isinstance(lcia_data, dict) and "outputDirectory" in lcia_data:
        lcia_data["outputDirectory"] = out_p.name or "case"
        lcia_path.write_text(json.dumps(lcia_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for fname in ("prepared.json", "result.json", "lcia_25.json"):
        p = out_p / fname
        if not p.is_file() or not isinstance(json.loads(p.read_text(encoding="utf-8")), dict):
            _fail(f"Triplet file missing or not a JSON object: {fname}")
    return {"method_count": len(lcia_data.get("items") or []), "max_residual": lcia_data.get("maxResidual"), "engine_version": lcia_data.get("engineVersion"), "triplet_files": ["prepared.json", "result.json", "lcia_25.json"]}


def cmd_compile(args: argparse.Namespace) -> int:
    lci_path = Path(args.lci).resolve()
    out_p = Path(args.out_dir).resolve()
    if not lci_path.is_file():
        _fail(f"LCI file not found: {lci_path}")
    raw = json.loads(lci_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        _fail("LCI JSON must be an object")

    audit_status, audit_passed, unresolved_note = _validate_audit_status(raw.get("audit_status"), bool(args.allow_unresolved))
    prod_raw = raw.get("product")
    if not isinstance(prod_raw, dict):
        _fail("product must be an object")
    product = {
        "name": _text(prod_raw.get("name"), "product.name"),
        "version": _ver(prod_raw.get("version") or "01.00.000", "product.version"),
        "amount": _num(prod_raw.get("amount"), "product.amount", positive=True),
        "unit": _text(prod_raw.get("unit"), "product.unit"),
        "geography": _text(prod_raw.get("geography") or "GLO", "product.geography"),
    }
    items_raw = _optional_list(raw, "items")
    de_raw = _optional_list(raw, "direct_emissions")
    unlinked_raw = _optional_list(raw, "unlinked_items")
    seen_ids: set[str] = set()
    entries = [_validate_entry(it, i, force_elementary=False, seen_ids=seen_ids) for i, it in enumerate(items_raw)]
    entries += [_validate_entry(de, i, force_elementary=True, seen_ids=seen_ids) for i, de in enumerate(de_raw)]
    if not entries:
        _fail("At least one item or direct_emission is required")

    out_p.mkdir(parents=True, exist_ok=True)
    ds_dir = out_p / "datasets"
    local_src = Path(args.local_datasets_dir).resolve() if args.local_datasets_dir else None
    local_files = _sync_local_datasets(local_src, ds_dir / "local")
    model_path, fg_files, ids, sup_count = _build_tidas_files(product, audit_status, entries, unresolved_note, ds_dir)
    methods, method_meta = _validate_methods(raw.get("methods"), resolve=bool(args.calculate))
    allow_remote = local_src is None
    req_doc = {
        "model": {"file": model_path.name},
        "datasets": [{"file": os.path.relpath(p, ds_dir)} for p in (fg_files + local_files)],
        "methods": methods, "amount": product["amount"], "cutoffs": [], "allowRemoteLookup": allow_remote,
    }
    req_path = ds_dir / "request.json"
    req_path.write_text(json.dumps(req_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    audit_path = out_p / "lci_extraction_audit.csv"
    with audit_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=AUDIT_HEADERS)
        writer.writeheader()
        for row in entries:
            writer.writerow({k: row.get(k, "") for k in AUDIT_HEADERS})
        for idx, u_item in enumerate(unlinked_raw):
            u = u_item if isinstance(u_item, dict) else {"raw_name": str(u_item)}
            writer.writerow({
                "row_kind": "unlinked", "item_id": str(u.get("item_id") or f"UL-{idx+1:03d}"),
                "stage": str(u.get("stage") or ""), "raw_name": str(u.get("raw_name") or ""),
                "raw_amount": u.get("raw_amount", ""), "raw_unit": str(u.get("raw_unit") or ""),
                "source_doc": str(u.get("source_doc") or ""),
                "source_page": "" if u.get("source_page") is None else str(u.get("source_page")),
                "source_table": str(u.get("source_table") or ""),
                "rationale": str(u.get("rationale") or "unlinked"),
            })

    summary: Dict[str, Any] = {
        "status": "OK", "case_name": out_p.name or "case", "product": product,
        "audit_gate_status": ("over_limit" if audit_status["reflection_attempts"] > 3 else "passed") if audit_passed else "unresolved",
        "reflection_limit_exceeded": audit_status["reflection_attempts"] > 3,
        "allowed_unresolved": bool(not audit_passed and args.allow_unresolved),
        "audit_status": audit_status, "linked_item_count": len(items_raw),
        "direct_emission_count": len(de_raw), "unlinked_item_count": len(unlinked_raw),
        "supplier_instance_count": sup_count, "allow_remote_lookup": allow_remote,
        "ids": ids, "methods_meta": method_meta, "audit_csv": audit_path.name,
    }
    if args.calculate:
        summary["calculation"] = _run_calculate(out_p, req_path)
        summary["validation"] = {
            "assembly_process": _count_validate_issues("process", ds_dir / "assembly_process.json"),
            "model": _count_validate_issues("model", model_path),
        }
    (out_p / "compile_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_comp = sub.add_parser("compile", help="Compile audited LCIMiner LCI into TIDAS JSON and optionally solve the requested indicators")
    p_comp.add_argument("--lci", required=True, help="Path to lci_linked.json")
    p_comp.add_argument("--out-dir", required=True, help="Output case directory")
    p_comp.add_argument("--local-datasets-dir", help="Optional directory of offline TIDAS JSON datasets")
    p_comp.add_argument("--calculate", action="store_true", help="Run prepare, calculate, and export lcia_25.json")
    p_comp.add_argument("--allow-unresolved", action="store_true", help="Allow failed audit/reflection gate with honest unresolved marker")
    p_comp.set_defaults(func=cmd_compile)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
