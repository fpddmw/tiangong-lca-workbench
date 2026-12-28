#!/usr/bin/env python3
"""Neutral stdlib compiler: AI-Agents-for-LCA self-play inventory -> TIDAS and requested LCIA results."""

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
CLI_BIN = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
NS_UUID = uuid.UUID("7f3b5f8e-3c6a-4f42-9c3d-6c1d9b4a2e10")
TIDAS_ROOT_KEYS = (
    "processDataSet", "flowDataSet", "flowPropertyDataSet",
    "unitGroupDataSet", "sourceDataSet", "contactDataSet",
)
PRIVATE_NAMES = {".env", "auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json", "session.json"}
AUDIT_HEADERS = [
    "row_kind", "item_id", "field_path", "raw_name", "raw_amount", "raw_unit",
    "unit_conversion_factor", "linked_amount", "linked_unit", "flow_type", "direction",
    "process_uuid", "process_version", "flow_uuid", "flow_version",
    "aggregated_key", "source_url_or_doc", "rationale",
]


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


def _run_cmd(cmd: List[str], *, timeout: int = 180) -> Tuple[int, Any, str, str]:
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
    rc, payload, out, err = _run_cmd([CLI_BIN, "setup", "model-calculation", "--check", "--json"], timeout=30)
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


def _validate_methods(raw_methods: Any, *, resolve_remote: bool) -> Tuple[Any, Dict[str, Any]]:
    if raw_methods is None or raw_methods == "" or (isinstance(raw_methods, str) and raw_methods.strip().upper() == "EF3.1-25"):
        if resolve_remote:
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


def _validate_entry(raw: Any, idx: int, *, force_elementary: bool = False, seen_ids: set[str]) -> Dict[str, Any]:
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
    has_proc_id = raw.get("process_uuid") not in (None, "")
    has_proc_ver = raw.get("process_version") not in (None, "")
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
    else:
        if has_proc_id or has_proc_ver:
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
        "field_path": _text(raw.get("field_path"), f"{label}.field_path", required=False),
        "raw_name": _text(raw.get("raw_name"), f"{label}.raw_name", required=False),
        "raw_amount": raw_amount, "raw_unit": raw_unit, "unit_conversion_factor": factor,
        "linked_amount": linked_amount, "linked_unit": linked_unit,
        "flow_type": flow_type, "direction": direction,
        "process_uuid": proc_uuid, "process_version": proc_ver,
        "flow_uuid": flow_uuid, "flow_version": flow_ver,
        "source_url_or_doc": _text(raw.get("source_url_or_doc"), f"{label}.source_url_or_doc", required=False),
        "rationale": _text(raw.get("rationale"), f"{label}.rationale", required=False),
    }


def _sync_local_datasets(local_dir: Optional[Path], target_dir: Path) -> Tuple[List[Path], set[Tuple[str, str]]]:
    if target_dir.exists() or target_dir.is_symlink():
        if target_dir.is_symlink():
            target_dir.unlink()
        else:
            shutil.rmtree(target_dir)
    if local_dir is None:
        return [], set()
    if local_dir.is_symlink() or not local_dir.is_dir():
        _fail(f"--local-datasets-dir must be a real directory: {local_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: List[Path] = []
    local_procs: set[Tuple[str, str]] = set()
    for src in sorted(local_dir.rglob("*.json")):
        st = src.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            _fail(f"Symlink or non-regular file rejected in local datasets: {src.name}")
        if src.name.lower() in PRIVATE_NAMES or src.name.lower().startswith(".env."):
            _fail(f"Forbidden private filename in local datasets: {src.name}")
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not any(k in data for k in TIDAS_ROOT_KEYS):
            continue
        rel = src.relative_to(local_dir)
        dst = target_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        copied.append(dst)
        pds = data.get("processDataSet")
        if isinstance(pds, dict):
            uid = ((pds.get("processInformation") or {}).get("dataSetInformation") or {}).get("common:UUID")
            ver = ((pds.get("administrativeInformation") or {}).get("publicationAndOwnership") or {}).get("common:dataSetVersion")
            if isinstance(uid, str) and isinstance(ver, str):
                local_procs.add((uid.strip().lower(), ver.strip()))
    return copied, local_procs


def _build_tidas_files(
    product: Dict[str, Any],
    self_play: Dict[str, Any],
    entries: List[Dict[str, Any]],
    incomplete_note: str,
    fg_dir: Path,
) -> Tuple[Path, List[Path], Dict[str, str], List[Dict[str, str]]]:
    fg_dir.mkdir(parents=True, exist_ok=True)
    name, ver, amount, unit, geo = product["name"], product["version"], product["amount"], product["unit"], product["geography"]
    seed = f"{name}|{ver}|{unit}|{geo}"
    model_uuid = str(uuid.uuid5(NS_UUID, f"model|{seed}"))
    fg_proc_uuid = str(uuid.uuid5(NS_UUID, f"process|{seed}"))
    fg_flow_uuid = str(uuid.uuid5(NS_UUID, f"flow|{seed}"))
    fp_uuid = str(uuid.uuid5(NS_UUID, f"flowprop|{unit}"))
    ug_uuid = str(uuid.uuid5(NS_UUID, f"unitgroup|{unit}"))
    tag_name = f"{name} [INCOMPLETE]" if incomplete_note else name
    comment_parts = [f"self_play rounds={self_play['rounds']} complete={self_play['critique_is_complete']}"]
    if self_play.get("schema_ref"):
        comment_parts.append(f"schema={self_play['schema_ref']}")
    if incomplete_note:
        comment_parts.append(incomplete_note)
    ds_comment = "; ".join(comment_parts)

    # Aggregate linked exchanges by exact identity tuple.
    agg_sup: Dict[Tuple[str, str, str, str, str, str], Dict[str, Any]] = {}
    agg_elem: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for row in entries:
        if row["flow_type"] == "Elementary flow":
            key_e = (row["flow_uuid"], row["flow_version"], row["direction"], row["flow_type"])
            row["aggregated_key"] = "|".join(key_e)
            grp = agg_elem.setdefault(key_e, {"amount": 0.0, "ids": [], "sources": [], "row": row})
        else:
            key_s = (row["process_uuid"], row["process_version"], row["flow_uuid"], row["flow_version"], row["direction"], row["flow_type"])
            row["aggregated_key"] = "|".join(key_s)
            grp = agg_sup.setdefault(key_s, {"amount": 0.0, "ids": [], "sources": [], "row": row})
        grp["amount"] += row["linked_amount"]
        grp["ids"].append(row["item_id"])
        if row["source_url_or_doc"] and row["source_url_or_doc"] not in grp["sources"]:
            grp["sources"].append(row["source_url_or_doc"])

    exchanges: List[Dict[str, Any]] = [{
        "@dataSetInternalID": "1",
        "meanAmount": _fmt(amount), "resultingAmount": _fmt(amount),
        "exchangeDirection": "Output", "quantitativeReference": True,
        "referenceToFlowDataSet": {"@refObjectId": fg_flow_uuid, "@version": ver},
    }]
    next_eid = 2
    sup_instances: Dict[Tuple[str, str], Dict[str, Any]] = {}
    fg_out_conns: List[Dict[str, Any]] = []
    next_iid = 2
    for key_s, grp in sorted(agg_sup.items()):
        p_uid, p_ver, f_uid, f_ver, direction, _ = key_s
        cmt = f"items={','.join(grp['ids'])}" + (f"; sources={len(grp['sources'])}" if grp["sources"] else "")
        exchanges.append({
            "@dataSetInternalID": str(next_eid),
            "meanAmount": _fmt(grp["amount"]), "resultingAmount": _fmt(grp["amount"]),
            "exchangeDirection": direction,
            "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": f_ver},
            "generalComment": {"@xml:lang": "en", "#text": cmt},
        })
        next_eid += 1
        inst = sup_instances.get((p_uid, p_ver))
        if inst is None:
            inst = {
                "@dataSetInternalID": str(next_iid), "@multiplicationFactor": "1",
                "referenceToProcess": {"@refObjectId": p_uid, "@version": p_ver},
                "_out_conns": [],
            }
            sup_instances[(p_uid, p_ver)] = inst
            next_iid += 1
        if direction == "Input":
            inst["_out_conns"].append({
                "@flowUUID": f_uid, "@version": f_ver,
                "downstreamProcess": [{"@id": "1", "@flowUUID": f_uid, "@version": f_ver}],
            })
        else:
            fg_out_conns.append({
                "@flowUUID": f_uid, "@version": f_ver,
                "downstreamProcess": [{"@id": inst["@dataSetInternalID"], "@flowUUID": f_uid, "@version": f_ver}],
            })
    for key_e, grp in sorted(agg_elem.items()):
        f_uid, f_ver, direction, _ = key_e
        cmt = f"items={','.join(grp['ids'])}" + (f"; sources={len(grp['sources'])}" if grp["sources"] else "")
        exchanges.append({
            "@dataSetInternalID": str(next_eid),
            "meanAmount": _fmt(grp["amount"]), "resultingAmount": _fmt(grp["amount"]),
            "exchangeDirection": direction,
            "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": f_ver},
            "generalComment": {"@xml:lang": "en", "#text": cmt},
        })
        next_eid += 1

    fg_inst: Dict[str, Any] = {
        "@dataSetInternalID": "1", "@multiplicationFactor": "1",
        "referenceToProcess": {"@refObjectId": fg_proc_uuid, "@version": ver},
    }
    if fg_out_conns:
        fg_inst["connections"] = {"outputExchange": fg_out_conns}
    instances: List[Dict[str, Any]] = [fg_inst]
    for inst in sup_instances.values():
        out_conns = inst.pop("_out_conns")
        if out_conns:
            inst["connections"] = {"outputExchange": out_conns}
        instances.append(inst)

    model_doc = {"lifeCycleModelDataSet": {
        "lifeCycleModelInformation": {
            "dataSetInformation": {
                "common:UUID": model_uuid,
                "name": {"baseName": {"@xml:lang": "en", "#text": tag_name}},
                "common:generalComment": {"@xml:lang": "en", "#text": ds_comment},
            },
            "quantitativeReference": {"referenceToReferenceProcess": 1},
            "technology": {"processes": {"processInstance": instances}},
        },
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
    }}
    fg_proc_doc = {"processDataSet": {
        "processInformation": {
            "dataSetInformation": {
                "common:UUID": fg_proc_uuid,
                "name": {"baseName": {"@xml:lang": "en", "#text": tag_name}},
                "common:generalComment": {"@xml:lang": "en", "#text": ds_comment},
            },
            "quantitativeReference": {"referenceToReferenceFlow": "1"},
            "geography": {"locationOfOperationSupplyOrProduction": {"@location": geo}},
        },
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
        "exchanges": {"exchange": exchanges},
    }}
    fg_flow_doc = {"flowDataSet": {
        "flowInformation": {
            "dataSetInformation": {"common:UUID": fg_flow_uuid, "name": {"baseName": {"@xml:lang": "en", "#text": name}}},
            "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
        },
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
        "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
        "flowProperties": {"flowProperty": [{
            "@dataSetInternalID": "0",
            "referenceToFlowPropertyDataSet": {"@refObjectId": fp_uuid, "@version": "01.00.000"},
            "meanValue": "1",
        }]},
    }}
    fp_doc = {"flowPropertyDataSet": {
        "flowPropertiesInformation": {
            "dataSetInformation": {"common:UUID": fp_uuid, "name": {"@xml:lang": "en", "#text": f"Quantity ({unit})"}},
            "quantitativeReference": {"referenceToReferenceUnitGroup": {"@refObjectId": ug_uuid, "@version": "01.00.000"}},
        },
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}},
    }}
    ug_doc = {"unitGroupDataSet": {
        "unitGroupInformation": {
            "dataSetInformation": {"common:UUID": ug_uuid, "name": {"@xml:lang": "en", "#text": f"Units ({unit})"}},
            "quantitativeReference": {"referenceToReferenceUnit": "0"},
        },
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}},
        "units": {"unit": [{"@dataSetInternalID": "0", "name": unit, "meanValue": "1"}]},
    }}

    model_path = fg_dir / "model.json"
    ds_map = [
        (fg_dir / "fg_process.json", fg_proc_doc),
        (fg_dir / "fg_flow.json", fg_flow_doc),
        (fg_dir / "fg_flow_property.json", fp_doc),
        (fg_dir / "fg_unit_group.json", ug_doc),
    ]
    model_path.write_text(json.dumps(model_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ds_paths: List[Path] = []
    for path, doc in ds_map:
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        ds_paths.append(path)
    ids = {"model_uuid": model_uuid, "fg_process_uuid": fg_proc_uuid, "fg_flow_uuid": fg_flow_uuid}
    return model_path, ds_paths, ids, list(sup_instances.keys())


def _count_validate_issues(kind: str, path: Path) -> Dict[str, Any]:
    rc, payload, out, err = _run_cmd([CLI_BIN, "dataset", kind, "validate", "--input", str(path), "--json"], timeout=30)
    data = payload.get("data") if isinstance(payload, dict) else None
    val = data.get("validation") if isinstance(data, dict) else None
    if isinstance(val, dict):
        raw_count = val.get("issue_count")
        issues = raw_count if (not isinstance(raw_count, bool) and isinstance(raw_count, int)) else (len(val["issues"]) if isinstance(val.get("issues"), list) else None)
        return {
            "exit_code": rc,
            "valid": bool(val.get("ok") is True),
            "issue_count": issues,
            "status": val.get("status"),
        }
    summary_msg = payload.get("summary") if isinstance(payload, dict) else None
    return {"exit_code": rc, "valid": False, "issue_count": None, "note": str(summary_msg or err or out)[:200]}


def _run_calculate(out_p: Path, req_path: Path) -> Dict[str, Any]:
    prep_input = out_p / "prepared_input.json"
    rc_p, _, out_p_txt, err_p = _run_cmd([CLI_BIN, "dataset", "model", "prepare", "--input", str(req_path), "--output", str(prep_input), "--json"], timeout=180)
    if rc_p != 0:
        _fail(f"tiangong-lca prepare failed: {err_p or out_p_txt}")
    lcia_path = out_p / "lcia_25.json"
    with tempfile.TemporaryDirectory(prefix=".calc-run-", dir=out_p) as tmp_dir:
        run_dir = Path(tmp_dir) / "run"
        rc_c, _, out_c, err_c = _run_cmd([CLI_BIN, "dataset", "model", "calculate", "--file", str(prep_input), "--output-dir", str(run_dir), "--json"], timeout=180)
        if rc_c != 0:
            _fail(f"tiangong-lca calculate failed: {err_c or out_c}")
        rc_l, _, out_l, err_l = _run_cmd([CLI_BIN, "calculation", "result", "--dir", str(run_dir), "--kind", "lcia", "--output", str(lcia_path), "--json"], timeout=60)
        if rc_l != 0:
            _fail(f"tiangong-lca calculation result failed: {err_l or out_l}")
        for fname in ("prepared.json", "result.json"):
            src = run_dir / fname
            if not src.is_file():
                _fail(f"Missing calculation output: {fname}")
            shutil.copyfile(src, out_p / fname)
    lcia_data = json.loads(lcia_path.read_text(encoding="utf-8"))
    if isinstance(lcia_data, dict) and "outputDirectory" in lcia_data:
        lcia_data["outputDirectory"] = out_p.name or "case"
        lcia_path.write_text(json.dumps(lcia_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for fname in ("prepared.json", "result.json", "lcia_25.json"):
        p = out_p / fname
        if not p.is_file():
            _fail(f"Missing triplet file: {fname}")
        if not isinstance(json.loads(p.read_text(encoding="utf-8")), dict):
            _fail(f"Triplet file is not a JSON object: {fname}")
    return {
        "method_count": len(lcia_data.get("items") or []),
        "max_residual": lcia_data.get("maxResidual"),
        "engine_version": lcia_data.get("engineVersion"),
        "triplet_files": ["prepared.json", "result.json", "lcia_25.json"],
    }


def cmd_compile(args: argparse.Namespace) -> int:
    inv_path = Path(args.inventory).resolve()
    out_p = Path(args.out_dir).resolve()
    if not inv_path.is_file():
        _fail(f"Inventory file not found: {inv_path}")
    raw = json.loads(inv_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        _fail("Inventory JSON must be an object")

    sp = raw.get("self_play")
    if not isinstance(sp, dict):
        _fail("self_play must be an object")
    rounds = sp.get("rounds")
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        _fail("self_play.rounds must be an integer >= 1 (bool rejected)")
    crit_ok = sp.get("critique_is_complete")
    if not isinstance(crit_ok, bool):
        _fail("self_play.critique_is_complete must be a boolean")
    if crit_ok is False and not args.allow_incomplete:
        _fail("Self-play critique not complete; pass --allow-incomplete to compile with honest incomplete marker")
    incomplete_note = "INCOMPLETE: self-play critique_is_complete=false (compiled with --allow-incomplete)" if not crit_ok else ""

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

    items_raw = [] if raw.get("items") is None else raw.get("items")
    de_raw = [] if raw.get("direct_emissions") is None else raw.get("direct_emissions")
    unlinked_raw = [] if raw.get("unlinked_items") is None else raw.get("unlinked_items")
    if not isinstance(items_raw, list) or not isinstance(de_raw, list) or not isinstance(unlinked_raw, list):
        _fail("items, direct_emissions, and unlinked_items must be lists")
    if not items_raw and not de_raw:
        _fail("At least one item or direct_emission is required")

    seen_ids: set[str] = set()
    entries = [_validate_entry(it, i, seen_ids=seen_ids) for i, it in enumerate(items_raw)]
    entries += [_validate_entry(de, i, force_elementary=True, seen_ids=seen_ids) for i, de in enumerate(de_raw)]

    out_p.mkdir(parents=True, exist_ok=True)
    local_src = Path(args.local_datasets_dir).resolve() if args.local_datasets_dir else None
    local_files, local_procs = _sync_local_datasets(local_src, out_p / "datasets" / "local")
    fg_dir = out_p / "datasets" / "foreground"
    model_path, fg_files, ids, sup_keys = _build_tidas_files(product, sp, entries, incomplete_note, fg_dir)

    methods, method_meta = _validate_methods(raw.get("methods"), resolve_remote=bool(args.calculate))
    all_local = bool(local_src is not None) and all(key in local_procs for key in sup_keys)
    req_datasets = [{"file": os.path.relpath(p, fg_dir)} for p in (fg_files + local_files)]
    req_doc = {
        "model": {"file": model_path.name},
        "datasets": req_datasets,
        "methods": methods,
        "amount": product["amount"],
        "cutoffs": [],
        "allowRemoteLookup": not all_local,
    }
    req_path = fg_dir / "request.json"
    req_path.write_text(json.dumps(req_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    audit_path = out_p / "selfplay_inventory_audit.csv"
    with audit_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=AUDIT_HEADERS)
        writer.writeheader()
        for row in entries:
            writer.writerow({k: row.get(k, "") for k in AUDIT_HEADERS})
        for u_idx, u_item in enumerate(unlinked_raw):
            u = u_item if isinstance(u_item, dict) else {"raw_name": str(u_item)}
            writer.writerow({
                "row_kind": "unlinked", "item_id": str(u.get("item_id") or f"UL-{u_idx+1:03d}"),
                "field_path": str(u.get("field_path") or ""), "raw_name": str(u.get("raw_name") or ""),
                "raw_amount": u.get("raw_amount", ""), "raw_unit": str(u.get("raw_unit") or ""),
                "source_url_or_doc": str(u.get("source_url_or_doc") or ""),
                "rationale": str(u.get("rationale") or "unlinked"),
            })

    summary: Dict[str, Any] = {
        "status": "OK",
        "case_name": out_p.name or "case",
        "product": product,
        "self_play_status": ("over_limit" if rounds > 5 else "complete") if crit_ok else "incomplete",
        "self_play_limit_exceeded": rounds > 5,
        "self_play_rounds": rounds,
        "critique_is_complete": crit_ok,
        "allowed_incomplete": bool(not crit_ok and args.allow_incomplete),
        "schema_ref": str(sp.get("schema_ref") or ""),
        "final_feedback": str(sp.get("final_feedback") or ""),
        "linked_item_count": len(items_raw),
        "direct_emission_count": len(de_raw),
        "unlinked_item_count": len(unlinked_raw),
        "supplier_instance_count": len(sup_keys),
        "all_suppliers_local": all_local,
        "ids": ids,
        "methods_meta": method_meta,
        "audit_csv": audit_path.name,
    }
    if args.calculate:
        summary["calculation"] = _run_calculate(out_p, req_path)
        summary["validation"] = {
            "fg_process": _count_validate_issues("process", fg_dir / "fg_process.json"),
            "model": _count_validate_issues("model", model_path),
        }
    (out_p / "compile_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_comp = sub.add_parser("compile", help="Compile linked self-play inventory into TIDAS JSON and optionally solve the requested indicators")
    p_comp.add_argument("--inventory", required=True, help="Path to selfplay_linked.json")
    p_comp.add_argument("--out-dir", required=True, help="Output case directory")
    p_comp.add_argument("--local-datasets-dir", help="Optional local TIDAS JSON datasets directory")
    p_comp.add_argument("--calculate", action="store_true", help="Run prepare, calculate, and export lcia_25.json")
    p_comp.add_argument("--allow-incomplete", action="store_true", help="Allow critique_is_complete=false with honest incomplete marker")
    p_comp.set_defaults(func=cmd_compile)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
