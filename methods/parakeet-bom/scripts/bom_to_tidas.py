#!/usr/bin/env python3
"""Stage-2 compiler: validate linked BOM, aggregate shared suppliers, emit TIDAS and the requested LCIA results."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

UUID_NS = uuid.UUID("6f9e2b6a-1f5a-4f3b-9b71-2b0c6e5d4a10")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
VER_RE = re.compile(r"^\d{2}\.\d{2}\.\d{3}$")
FLOW_TYPES = ("Product flow", "Waste flow", "Elementary flow")
DIRECTIONS = ("Input", "Output")


def _lca_bin():
    return os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"


def _fmt_num(val):
    return format(float(val), ".12g")


def _require_uuid(val, label):
    if not isinstance(val, str) or not UUID_RE.fullmatch(val.strip()):
        raise ValueError(f"Invalid UUID for {label}: {val!r}")
    return val.strip().lower()


def _require_ver(val, label):
    if not isinstance(val, str) or not VER_RE.fullmatch(val.strip()):
        raise ValueError(f"Invalid version for {label} (expected NN.NN.NNN): {val!r}")
    return val.strip()


def _require_num(val, label, *, positive=False):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Expected numeric value for {label}: {val!r}")
    fval = float(val)
    if not math.isfinite(fval) or (fval <= 0 if positive else fval < 0):
        kind = "finite positive" if positive else "finite non-negative"
        raise ValueError(f"Expected {kind} number for {label}: {val!r}")
    return fval


def _run_cli(args, cwd=None, timeout=180):
    proc = subprocess.run([_lca_bin(), *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    raw = (proc.stdout or "").strip()
    try:
        env = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        env = {"raw_stdout": raw, "raw_stderr": (proc.stderr or "").strip()}
    return proc.returncode, env


def _resolve_methods(spec):
    if isinstance(spec, list) and spec:
        out = []
        for idx, item in enumerate(spec):
            if not isinstance(item, dict):
                raise ValueError(f"methods[{idx}] must be an object with id and version")
            out.append({
                "id": _require_uuid(item.get("id"), f"methods[{idx}].id"),
                "version": _require_ver(item.get("version"), f"methods[{idx}].version"),
            })
        return out
    if spec not in (None, "", [], "EF3.1-25"):
        raise ValueError(f"Unsupported methods specification: {spec!r}")
    rc, env = _run_cli(["setup", "model-calculation", "--check", "--json"])
    cache_dir = ((env.get("data") or {}).get("staticCache") or "").strip()
    if rc != 0 or not cache_dir:
        raise ValueError(f"Cannot locate local LCIA staticCache via setup model-calculation: {env.get('error')}")
    manifest_path = Path(cache_dir) / "lciamethods" / "cache_manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Missing LCIA cache manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("release_ready") is not True:
        raise ValueError(f"LCIA cache manifest is not release_ready: {manifest_path}")
    methods = [{"id": m["method_id"], "version": m["method_version"]} for m in manifest.get("methods", [])]
    if not methods:
        raise ValueError(f"No LCIA methods found in {manifest_path}")
    return methods


def _validate_and_normalize(doc):
    product = doc.get("product") or {}
    name = str(product.get("name", "")).strip()
    if not name:
        raise ValueError("product.name is required")
    p_ver = _require_ver(product.get("version", "01.00.000"), "product.version")
    p_amt = _require_num(product.get("amount", 1.0), "product.amount", positive=True)
    p_unit = str(product.get("unit", "unit")).strip() or "unit"
    p_geo = str(product.get("geography", "GLO")).strip() or "GLO"
    proc_uuid = _require_uuid(product["uuid"], "product.uuid") if product.get("uuid") else str(uuid.uuid5(UUID_NS, f"process:{name}:{p_ver}"))
    ids = {
        "process": proc_uuid,
        "model": str(uuid.uuid5(UUID_NS, f"model:{proc_uuid}:{p_ver}")),
        "flow": str(uuid.uuid5(UUID_NS, f"flow:{proc_uuid}:{p_ver}")),
        "flow_property": str(uuid.uuid5(UUID_NS, f"fp:{p_unit}")),
        "unit_group": str(uuid.uuid5(UUID_NS, f"ug:{p_unit}")),
    }
    if ids["model"] == ids["process"]:
        ids["model"] = str(uuid.uuid5(UUID_NS, f"model-alt:{proc_uuid}:{p_ver}"))

    direct = []
    for idx, em in enumerate(doc.get("direct_emissions") or []):
        direction = str(em.get("direction", "Output")).strip()
        if direction not in DIRECTIONS:
            raise ValueError(f"direct_emissions[{idx}].direction must be Input/Output, got {direction!r}")
        direct.append({
            "flow_uuid": _require_uuid(em.get("flow_uuid"), f"direct_emissions[{idx}].flow_uuid"),
            "flow_version": _require_ver(em.get("flow_version"), f"direct_emissions[{idx}].flow_version"),
            "amount": _require_num(em.get("amount"), f"direct_emissions[{idx}].amount"),
            "direction": direction,
            "comment": str(em.get("comment", "direct elementary flow")).strip(),
        })

    links = []
    for idx, row in enumerate(doc.get("links") or []):
        label = f"links[{idx}] ({row.get('item_id', '')})"
        raw_amt = _require_num(row.get("raw_amount"), f"{label}.raw_amount")
        factor = _require_num(row.get("unit_conversion_factor"), f"{label}.unit_conversion_factor", positive=True)
        linked_amt = _require_num(row.get("linked_amount"), f"{label}.linked_amount")
        expected = raw_amt * factor
        tol = max(1e-9, 1e-6 * max(abs(expected), abs(linked_amt)))
        if abs(expected - linked_amt) > tol:
            raise ValueError(f"Unit conversion mismatch in {label}: {raw_amt} * {factor} = {expected} != {linked_amt}")
        flow_type = str(row.get("flow_type", "")).strip()
        direction = str(row.get("direction", "")).strip()
        if flow_type not in FLOW_TYPES:
            raise ValueError(f"Invalid flow_type in {label}: {flow_type!r}")
        if direction not in DIRECTIONS:
            raise ValueError(f"Invalid direction in {label}: {direction!r}")
        if flow_type == "Waste flow" and direction != "Output":
            raise ValueError(f"Unsupported Waste flow direction in {label}: expected 'Output', got {direction!r}")
        if flow_type == "Product flow" and direction != "Input":
            raise ValueError(f"Unsupported Product flow direction in {label}: expected 'Input', got {direction!r}")
        if flow_type == "Elementary flow" and (row.get("process_uuid") not in (None, "") or row.get("process_version") not in (None, "")):
            raise ValueError(f"Elementary flow must not specify supplier process_uuid/process_version in {label}")
        proc_u = _require_uuid(row.get("process_uuid"), f"{label}.process_uuid") if flow_type != "Elementary flow" else None
        proc_v = _require_ver(row.get("process_version"), f"{label}.process_version") if flow_type != "Elementary flow" else None
        links.append({
            "item_id": str(row.get("item_id", f"BOM-{idx + 1:03d}")).strip(),
            "raw_name": str(row.get("raw_name", "")).strip(),
            "raw_amount": raw_amt,
            "raw_unit": str(row.get("raw_unit", "")).strip(),
            "unit_conversion_factor": factor,
            "linked_amount": linked_amt,
            "linked_unit": str(row.get("linked_unit", "")).strip(),
            "process_uuid": proc_u,
            "process_version": proc_v,
            "flow_uuid": _require_uuid(row.get("flow_uuid"), f"{label}.flow_uuid"),
            "flow_version": _require_ver(row.get("flow_version"), f"{label}.flow_version"),
            "flow_type": flow_type,
            "direction": direction,
            "confidence": str(row.get("confidence", "")).strip(),
            "rationale": str(row.get("rationale", "")).strip(),
            "provenance": str(row.get("provenance", "")).strip(),
        })
    if not links and not direct:
        raise ValueError("No links or direct_emissions provided.")
    return {"name": name, "version": p_ver, "amount": p_amt, "unit": p_unit, "geography": p_geo, "ids": ids, "direct": direct, "links": links}


def _build_tidas_docs(norm):
    ids, ver, name, unit = norm["ids"], norm["version"], norm["name"], norm["unit"]
    agg_map = {}
    for row in norm["links"]:
        key = (row["process_uuid"], row["process_version"], row["flow_uuid"], row["flow_version"], row["direction"], row["flow_type"])
        if key not in agg_map:
            agg_map[key] = {"group_id": f"AGG-{len(agg_map) + 1:03d}", "amount": 0.0, "items": [], "key": key}
        agg_map[key]["amount"] += row["linked_amount"]
        agg_map[key]["items"].append(row["item_id"])
        row["aggregation_group"] = agg_map[key]["group_id"]

    exchanges = [{
        "@dataSetInternalID": "1", "meanAmount": _fmt_num(norm["amount"]), "resultingAmount": _fmt_num(norm["amount"]),
        "exchangeDirection": "Output", "quantitativeReference": True,
        "referenceToFlowDataSet": {"@refObjectId": ids["flow"], "@version": ver},
    }]
    next_id = 2
    for em in norm["direct"]:
        exchanges.append({
            "@dataSetInternalID": str(next_id), "meanAmount": _fmt_num(em["amount"]), "resultingAmount": _fmt_num(em["amount"]),
            "exchangeDirection": em["direction"], "generalComment": [{"@xml:lang": "en", "#text": em["comment"]}],
            "referenceToFlowDataSet": {"@refObjectId": em["flow_uuid"], "@version": em["flow_version"]},
        })
        next_id += 1

    supplier_inst, supplier_conns, asm_conns = {}, {}, []
    for grp in agg_map.values():
        p_uuid, p_ver, f_uuid, f_ver, direction, f_type = grp["key"]
        exchanges.append({
            "@dataSetInternalID": str(next_id), "meanAmount": _fmt_num(grp["amount"]), "resultingAmount": _fmt_num(grp["amount"]),
            "exchangeDirection": direction,
            "generalComment": [{"@xml:lang": "en", "#text": f"{grp['group_id']}: {', '.join(grp['items'])}"}],
            "referenceToFlowDataSet": {"@refObjectId": f_uuid, "@version": f_ver},
        })
        next_id += 1
        if f_type == "Elementary flow":
            continue
        s_key = (p_uuid, p_ver)
        if s_key not in supplier_inst:
            supplier_inst[s_key] = str(len(supplier_inst) + 2)
            supplier_conns[s_key] = []
        s_id = supplier_inst[s_key]
        if f_type == "Waste flow":
            asm_conns.append({"@flowUUID": f_uuid, "@version": f_ver, "downstreamProcess": [{"@id": s_id, "@flowUUID": f_uuid, "@version": f_ver}]})
        else:
            supplier_conns[s_key].append({"@flowUUID": f_uuid, "@version": f_ver, "downstreamProcess": [{"@id": "1", "@flowUUID": f_uuid, "@version": f_ver}]})

    asm_entry = {"@dataSetInternalID": "1", "@multiplicationFactor": "1", "referenceToProcess": {"@refObjectId": ids["process"], "@version": ver}}
    if asm_conns:
        asm_entry["connections"] = {"outputExchange": asm_conns}
    instances = [asm_entry]
    for (p_uuid, p_ver), s_id in supplier_inst.items():
        inst = {"@dataSetInternalID": s_id, "@multiplicationFactor": "1", "referenceToProcess": {"@refObjectId": p_uuid, "@version": p_ver}}
        if supplier_conns[(p_uuid, p_ver)]:
            inst["connections"] = {"outputExchange": supplier_conns[(p_uuid, p_ver)]}
        instances.append(inst)

    docs = {
        "model.json": {"lifeCycleModelDataSet": {
            "lifeCycleModelInformation": {
                "dataSetInformation": {"common:UUID": ids["model"], "name": {"baseName": {"@xml:lang": "en", "#text": f"{name} (BOM model)"}}},
                "quantitativeReference": {"referenceToReferenceProcess": 1},
                "technology": {"processes": {"processInstance": instances}},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
        }},
        "assembly_process.json": {"processDataSet": {
            "processInformation": {
                "dataSetInformation": {"common:UUID": ids["process"], "name": {"baseName": {"@xml:lang": "en", "#text": name}}},
                "quantitativeReference": {"referenceToReferenceFlow": "1"},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": norm["geography"]}},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "exchanges": {"exchange": exchanges},
        }},
        "product_flow.json": {"flowDataSet": {
            "flowInformation": {
                "dataSetInformation": {"common:UUID": ids["flow"], "name": {"baseName": {"@xml:lang": "en", "#text": name}}},
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "flowProperties": {"flowProperty": [{"@dataSetInternalID": "0", "meanValue": "1", "referenceToFlowPropertyDataSet": {"@refObjectId": ids["flow_property"], "@version": ver}}]},
        }},
        "flow_property.json": {"flowPropertyDataSet": {
            "flowPropertiesInformation": {
                "dataSetInformation": {"common:UUID": ids["flow_property"], "name": {"baseName": {"@xml:lang": "en", "#text": f"Property ({unit})"}}},
                "quantitativeReference": {"referenceToReferenceUnitGroup": {"@refObjectId": ids["unit_group"], "@version": ver}},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
        }},
        "unit_group.json": {"unitGroupDataSet": {
            "unitGroupInformation": {
                "dataSetInformation": {"common:UUID": ids["unit_group"], "name": {"baseName": {"@xml:lang": "en", "#text": f"Unit group ({unit})"}}},
                "quantitativeReference": {"referenceToReferenceUnit": "0"},
            },
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "units": {"unit": [{"@dataSetInternalID": "0", "name": unit, "meanValue": "1"}]},
        }},
    }
    return docs, len(agg_map)


def _write_audit_csv(path, links):
    fields = ["item_id", "aggregation_group", "raw_name", "raw_amount", "raw_unit", "unit_conversion_factor",
              "linked_amount", "linked_unit", "process_uuid", "process_version", "flow_uuid", "flow_version",
              "flow_type", "direction", "confidence", "rationale", "provenance"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in links:
            writer.writerow({k: row.get(k, "") for k in fields})


def _validate_doc(kind, file_path):
    rc, env = _run_cli(["dataset", kind, "validate", "--input", str(file_path), "--json"])
    data = (env.get("data") or {}) if isinstance(env, dict) else {}
    val = data.get("validation") if isinstance(data.get("validation"), dict) else data
    issues = val.get("issues") or []
    count = val.get("issue_count") if (not isinstance(val.get("issue_count"), bool) and isinstance(val.get("issue_count"), int)) else len(issues)
    return {"exit_code": rc, "ok": val.get("ok"), "status": val.get("status") or env.get("status"), "outcome": env.get("outcome"), "issue_count": count}


def compile_bom(linked_path, out_dir, local_dir=None, calculate=False):
    raw_doc = json.loads(Path(linked_path).read_text(encoding="utf-8"))
    norm = _validate_and_normalize(raw_doc)
    methods = _resolve_methods(raw_doc.get("methods", "EF3.1-25"))
    docs, agg_count = _build_tidas_docs(norm)

    out_p = Path(out_dir)
    ds_dir = out_p / "datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    for fname, content in docs.items():
        (ds_dir / fname).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    dataset_refs = [{"file": f"datasets/{f}"} for f in ("assembly_process.json", "product_flow.json", "flow_property.json", "unit_group.json")]
    allow_remote = True
    dst_local = ds_dir / "local"
    if dst_local.is_symlink() or dst_local.is_file():
        dst_local.unlink()
    elif dst_local.exists():
        shutil.rmtree(dst_local)
    if local_dir:
        src_dir = Path(local_dir)
        if not src_dir.is_dir() or src_dir.is_symlink():
            raise ValueError(f"--local-datasets-dir is not a regular directory: {local_dir}")
        dst_local.mkdir(parents=True, exist_ok=True)
        for src in sorted(src_dir.glob("*.json")):
            if src.is_symlink() or not src.is_file():
                continue
            shutil.copyfile(src, dst_local / src.name)
            dataset_refs.append({"file": f"datasets/local/{src.name}"})
        allow_remote = False

    request = {"model": {"file": "datasets/model.json"}, "datasets": dataset_refs, "methods": methods, "amount": norm["amount"], "cutoffs": [], "allowRemoteLookup": allow_remote}
    req_path = out_p / "request.json"
    req_path.write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_audit_csv(out_p / "bom_mapping_audit.csv", norm["links"])

    summary = {"product": norm["name"], "method_count": len(methods), "raw_link_count": len(norm["links"]),
               "aggregated_exchange_count": agg_count, "unlinked_count": len(raw_doc.get("unlinked_items") or []),
               "allow_remote_lookup": allow_remote, "calculated": False, "triplet_ready": False}
    if calculate:
        prep_out = out_p / "prepared_input.json"
        rc, env = _run_cli(["dataset", "model", "prepare", "--input", str(req_path), "--output", str(prep_out), "--json"])
        if rc != 0 or env.get("status") != "completed":
            raise RuntimeError(f"model prepare failed: {env.get('error') or env}")
        with tempfile.TemporaryDirectory(dir=out_p) as tmp_base:
            calc_dir = Path(tmp_base) / "calc_run"
            rc, env = _run_cli(["dataset", "model", "calculate", "--file", str(prep_out), "--output-dir", str(calc_dir), "--json"])
            if rc != 0 or env.get("status") != "completed":
                raise RuntimeError(f"model calculate failed: {env.get('error') or env}")
            lcia_out = out_p / "lcia_25.json"
            rc, env = _run_cli(["calculation", "result", "--dir", str(calc_dir), "--kind", "lcia", "--output", str(lcia_out), "--json"])
            if rc != 0 or env.get("status") != "completed":
                raise RuntimeError(f"calculation result failed: {env.get('error') or env}")
            for fn in ("prepared.json", "result.json"):
                src_fn = calc_dir / fn
                if not src_fn.is_file():
                    raise RuntimeError(f"Missing expected calculation artifact: {fn}")
                shutil.copyfile(src_fn, out_p / fn)
        if not lcia_out.is_file():
            raise RuntimeError("Missing expected calculation artifact: lcia_25.json")
        lcia_doc = json.loads(lcia_out.read_text(encoding="utf-8"))
        if isinstance(lcia_doc, dict) and "outputDirectory" in lcia_doc:
            lcia_doc["outputDirectory"] = out_p.name or "case"
            lcia_out.write_text(json.dumps(lcia_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary["calculated"] = True
        summary["validation"] = {"process": _validate_doc("process", ds_dir / "assembly_process.json"), "model": _validate_doc("model", ds_dir / "model.json")}
        for fn in ("prepared.json", "result.json", "lcia_25.json"):
            if not isinstance(json.loads((out_p / fn).read_text(encoding="utf-8")), dict):
                raise RuntimeError(f"Expected JSON object in calculation artifact: {fn}")
        summary["triplet_ready"] = True
    (out_p / "compile_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_comp = sub.add_parser("compile", help="Validate linked BOM, emit TIDAS datasets, and optionally calculate.")
    p_comp.add_argument("--linked", required=True, help="Input bom_linked.json path.")
    p_comp.add_argument("--out-dir", required=True, help="Output case directory.")
    p_comp.add_argument("--local-datasets-dir", help="Optional directory of offline supplier/flow JSON datasets.")
    p_comp.add_argument("--calculate", action="store_true", help="Run model prepare, calculate, and export lcia_25.json.")
    args = parser.parse_args(argv)
    summary = compile_bom(args.linked, args.out_dir, local_dir=args.local_datasets_dir, calculate=args.calculate)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
