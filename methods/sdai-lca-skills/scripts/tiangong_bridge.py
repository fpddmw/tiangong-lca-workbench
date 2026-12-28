#!/usr/bin/env python3
"""Stdlib bridge connecting SDAI LCA-Skills studies to local tiangong-lca EF3.1 calculations."""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

EF31_SENTINEL = "EF3.1-25"
METHOD_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = METHOD_ROOT / "assets" / "templates"
CLI_BIN = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
IMPACT_HEADERS = [
    "result_id", "study_id", "scenario", "functional_unit", "impact_category",
    "indicator", "method", "method_version", "value", "unit",
    "uncertainty_statistic", "uncertainty_value", "calculation_run_id", "review_status", "notes",
]
CONTRIB_HEADERS = [
    "contribution_id", "result_id", "level", "contributor_id", "contributor_name",
    "value", "unit", "percent_of_total", "cumulative_percent", "sign", "scenario", "notes",
]


def _run_cmd(cmd: list[str], *, timeout: int = 120) -> tuple[int, Any, str, str]:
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


def _engine_check() -> dict[str, Any]:
    rc_v, _, out_v, err_v = _run_cmd([CLI_BIN, "--version"], timeout=15)
    version = out_v.splitlines()[0].strip() if rc_v == 0 and out_v else None
    if not version:
        return {"ok": False, "error": f"tiangong-lca unavailable: {err_v or out_v or 'not found'}"}
    rc_c, payload, out_c, err_c = _run_cmd([CLI_BIN, "setup", "model-calculation", "--check", "--json"], timeout=30)
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if rc_c != 0 or not isinstance(data, dict) or data.get("status") != "ready":
        return {"ok": False, "cli_version": version, "error": f"model engine not ready: {err_c or out_c}"}
    return {"ok": True, "cli_version": version, "data": data}


def _load_methods(static_cache: str) -> list[dict[str, str]]:
    cache_dir = Path(static_cache) / "lciamethods"
    manifest_path = cache_dir / "cache_manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Missing cache_manifest.json: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("release_ready") is not True:
        raise ValueError("LCIA static cache is not release_ready")
    list_by_id: dict[str, dict[str, Any]] = {}
    list_path = cache_dir / "list.json"
    if list_path.is_file():
        listed = json.loads(list_path.read_text(encoding="utf-8"))
        for entry in listed.get("files") or []:
            if isinstance(entry, dict) and entry.get("id"):
                list_by_id[str(entry["id"])] = entry
    methods: list[dict[str, str]] = []
    for row in manifest.get("methods") or []:
        mid = str(row["method_id"])
        ver = str(row["method_version"])
        info = list_by_id.get(mid) or list_by_id.get(str(row.get("artifact_locator_id", ""))) or {}
        raw_desc = info.get("description") or []
        desc = raw_desc if isinstance(raw_desc, list) else [raw_desc]
        name = next((str(x.get("#text", "")) for x in desc if isinstance(x, dict) and x.get("@xml:lang") == "en"), "")
        name = name or str(row.get("method_name") or row.get("name") or mid)
        rq = info.get("referenceQuantity") or {}
        sd = rq.get("common:shortDescription") if isinstance(rq, dict) else {}
        unit = str(sd.get("#text", "")) if isinstance(sd, dict) else ""
        methods.append({"id": mid, "version": ver, "name": name, "unit": unit})
    if not methods:
        raise ValueError("No verified LCIA methods found in cache_manifest.json")
    return methods


def _is_ef31_sentinel(val: Any) -> bool:
    if val is None or val == [] or val == "":
        return True
    if isinstance(val, str):
        return val.strip().upper() == EF31_SENTINEL.upper()
    if isinstance(val, dict):
        return str(val.get("id", "")).strip().upper() == EF31_SENTINEL.upper()
    if isinstance(val, list):
        return any(_is_ef31_sentinel(item) for item in val if item is not None)
    return False


def _resolve_files(obj: Any, base_dir: Path) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "file" and isinstance(v, str) and v.strip() and not Path(v).is_absolute():
                out[k] = str((base_dir / v).resolve())
            else:
                out[k] = _resolve_files(v, base_dir)
        return out
    if isinstance(obj, list):
        return [_resolve_files(item, base_dir) for item in obj]
    return obj


def _extract_names(prepared_input: dict[str, Any]) -> dict[str, str]:
    proc_names: dict[str, str] = {}
    for ds in prepared_input.get("datasets") or []:
        pds = ds.get("processDataSet") if isinstance(ds, dict) else None
        if not isinstance(pds, dict):
            continue
        dsi = (pds.get("processInformation") or {}).get("dataSetInformation") or {}
        uid = dsi.get("common:UUID")
        base = (dsi.get("name") or {}).get("baseName")
        text = base.get("#text") if isinstance(base, dict) else (base[0].get("#text") if isinstance(base, list) and base else "")
        if uid and text:
            proc_names[str(uid)] = str(text)
    inst_names: dict[str, str] = {}
    model = ((prepared_input.get("model") or {}).get("lifeCycleModelDataSet") or {})
    raw_inst = (((model.get("lifeCycleModelInformation") or {}).get("technology") or {}).get("processes") or {}).get("processInstance") or []
    instances = raw_inst if isinstance(raw_inst, list) else [raw_inst]
    for inst in instances:
        iid = str(inst.get("@dataSetInternalID", ""))
        ref_id = str((inst.get("referenceToProcess") or {}).get("@refObjectId", ""))
        if iid:
            inst_names[iid] = proc_names.get(ref_id, ref_id or f"instance-{iid}")
    return inst_names


def _merge_csv(path: Path, draft: Path, headers: list[str], scenario: str, new_rows: list[dict[str, Any]]) -> None:
    kept: list[dict[str, str]] = []
    if path.is_file():
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != headers:
                raise ValueError(f"CSV header mismatch in {path}: got {reader.fieldnames}, expected {headers}")
            kept = [r for r in reader if r.get("scenario") != scenario]
    with draft.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers)
        writer.writeheader()
        writer.writerows(kept)
        writer.writerows(new_rows)


def _save_study_tables(study_dir: Path, scenario: str, impacts, contributions) -> None:
    """Serialize the two read/merge/write operations for a shared local study."""
    target = study_dir / "results/processed"
    target.mkdir(parents=True, exist_ok=True)
    folder = os.open(target, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        # Validate both tables before replacing either. Empty contributions clear obsolete rows.
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            tables = [("impact-results.csv", IMPACT_HEADERS, impacts),
                      ("contribution-results.csv", CONTRIB_HEADERS, contributions)]
            for name, headers, rows in tables:
                _merge_csv(target / name, Path(tmp) / name, headers, scenario, rows)
            for name, _, _ in tables:
                os.replace(Path(tmp) / name, target / name)
    finally:
        os.close(folder)


def _neutralize_output_dir(json_path: Path, display_name: str) -> dict[str, Any]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "outputDirectory" in data:
        data["outputDirectory"] = display_name
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def _read_study_meta(study_dir: Path) -> tuple[str, str]:
    study_id, fu = study_dir.name, ""
    meta = study_dir / "study.yaml"
    if meta.is_file():
        for line in meta.read_text(encoding="utf-8").splitlines():
            if line.startswith("study_id:"):
                study_id = line.split(":", 1)[1].strip().strip("\"'") or study_id
            elif line.startswith("functional_unit:"):
                fu = line.split(":", 1)[1].strip().strip("\"'")
    return study_id, fu


def cmd_doctor(args: argparse.Namespace) -> int:
    eng = _engine_check()
    tpl_ok = all((TEMPLATES_DIR / f).is_file() for f in ("impact-results.csv", "contribution-results.csv"))
    methods: list[dict[str, str]] = []
    reason = eng.get("error")
    if eng["ok"]:
        try:
            methods = _load_methods(str(eng["data"]["staticCache"]))
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
            reason = str(exc)
    ok = eng["ok"] and len(methods) > 0 and tpl_ok and not reason
    report = {
        "status": "PASS" if ok else "FAIL",
        "cli_version": eng.get("cli_version"),
        "engine_version": (eng.get("data") or {}).get("engineVersion"),
        "engine_status": (eng.get("data") or {}).get("status"),
        "installed_method_count": len(methods),
        "templates_ready": tpl_ok,
        "reason": None if ok else (reason or "templates missing"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_methods(args: argparse.Namespace) -> int:
    eng = _engine_check()
    if not eng["ok"]:
        print(f"error: {eng['error']}", file=sys.stderr)
        return 1
    methods = _load_methods(str(eng["data"]["staticCache"]))
    text = json.dumps(methods, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def cmd_calculate(args: argparse.Namespace) -> int:
    if not args.scenario.strip() or (args.product_id is not None and
            (not args.product_id.strip() or "::" in args.product_id or "::" in args.scenario)):
        raise ValueError("Use nonempty product and scenario identifiers without the :: separator")
    req_path = Path(args.request).resolve()
    out_dir = Path(args.out_dir).resolve()
    if not req_path.is_file():
        print(f"error: request file not found: {req_path}", file=sys.stderr)
        return 1
    if out_dir.exists():
        print(f"error: output directory already exists (refusing overwrite): {out_dir}", file=sys.stderr)
        return 1
    eng = _engine_check()
    if not eng["ok"]:
        print(f"error: {eng['error']}", file=sys.stderr)
        return 1
    installed = _load_methods(str(eng["data"]["staticCache"]))
    metadata = {(m["id"], m["version"]): m for m in installed}
    req = json.loads(req_path.read_text(encoding="utf-8"))
    if _is_ef31_sentinel(req.get("methods")):
        req["methods"] = [{"id": m["id"], "version": m["version"]} for m in installed]
    req = _resolve_files(req, req_path.parent)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="sdai-bridge-") as tmp:
        staged_req = Path(tmp) / "request.json"
        staged_prep = Path(tmp) / "prepared_input.json"
        staged_req.write_text(json.dumps(req, ensure_ascii=False, indent=2), encoding="utf-8")
        for step, cmd in (
            ("prepare", [CLI_BIN, "dataset", "model", "prepare", "--input", str(staged_req), "--output", str(staged_prep), "--json"]),
            ("calculate", [CLI_BIN, "dataset", "model", "calculate", "--file", str(staged_prep), "--output-dir", str(out_dir), "--json"]),
        ):
            rc, _, out, err = _run_cmd(cmd, timeout=180)
            if rc != 0:
                print(f"error: {step} failed: {err or out}", file=sys.stderr)
                return 1
        shutil.copyfile(staged_prep, out_dir / "prepared_input.json")
        prep_input = json.loads(staged_prep.read_text(encoding="utf-8"))
    lcia_path = out_dir / "lcia_25.json"
    rc_l, _, out_l, err_l = _run_cmd([CLI_BIN, "calculation", "result", "--dir", str(out_dir), "--kind", "lcia", "--output", str(lcia_path), "--json"])
    if rc_l != 0:
        print(f"error: lcia export failed: {err_l or out_l}", file=sys.stderr)
        return 1
    contrib_path = out_dir / "contributions.json"
    contrib_data = None
    rc_c, _, out_c, err_c = _run_cmd([CLI_BIN, "calculation", "result", "--dir", str(out_dir), "--kind", "contributions", "--output", str(contrib_path), "--json"])
    if rc_c != 0 or not contrib_path.is_file():
        warnings.append(f"contributions unavailable: {err_c or out_c}")
    for required in (out_dir / "prepared.json", out_dir / "result.json", lcia_path):
        if not required.is_file():
            print(f"error: missing expected output: {required}", file=sys.stderr)
            return 1
        if not isinstance(json.loads(required.read_text(encoding="utf-8")), dict):
            print(f"error: expected JSON object in output: {required}", file=sys.stderr)
            return 1
    lcia_data = _neutralize_output_dir(lcia_path, out_dir.name)
    if contrib_path.is_file():
        contrib_data = _neutralize_output_dir(contrib_path, out_dir.name)
    if args.study_dir:
        study_dir = Path(args.study_dir).resolve()
        study_id, fu = _read_study_meta(study_dir)
        scenario = f"{args.product_id}::{args.scenario}" if args.product_id else args.scenario
        run_id = out_dir.name
        fu = args.functional_unit or fu
        inst_names = _extract_names(prep_input)
        res_id_by_mid: dict[str, str] = {}
        impact_rows: list[dict[str, Any]] = []
        for idx, item in enumerate(lcia_data.get("items") or [], start=1):
            mid = str(item.get("id", ""))
            m_meta = metadata.get((mid, str(item.get("version", ""))), {})
            name = m_meta.get("name") or mid
            rid = f"{scenario}-{idx:02d}"
            res_id_by_mid[mid] = rid
            impact_rows.append({
                "result_id": rid, "study_id": study_id, "scenario": scenario,
                "functional_unit": fu or f"{req.get('amount', 1)} reference flow",
                "impact_category": name, "indicator": name, "method": mid,
                "method_version": str(item.get("version") or m_meta.get("version") or ""),
                "value": item.get("amount", 0), "unit": str(item.get("unit") or m_meta.get("unit") or ""),
                "uncertainty_statistic": "", "uncertainty_value": "", "calculation_run_id": run_id,
                "review_status": "calculated", "notes": f"tiangong-native {lcia_data.get('engineVersion', '')}".strip(),
            })
        contrib_rows: list[dict[str, Any]] = []
        if isinstance(contrib_data, dict):
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in contrib_data.get("items") or []:
                mid = str((row.get("method") or {}).get("id", ""))
                grouped.setdefault(mid, []).append(row)
            c_idx = 0
            for mid, rows in grouped.items():
                rows.sort(key=lambda r: abs(float(r.get("amount") or 0.0)), reverse=True)
                cum = 0.0
                for row in rows:
                    c_idx += 1
                    val, tot = float(row.get("amount") or 0.0), float(row.get("total") or 0.0)
                    pct = (val / tot * 100.0) if tot != 0.0 else 0.0
                    cum += pct
                    port = row.get("port") or {}
                    iid = str(port.get("instanceId", ""))
                    eid = str(port.get("exchangeId", ""))
                    sign = "positive" if val > 0 else ("negative" if val < 0 else "zero")
                    contrib_rows.append({
                        "contribution_id": f"{scenario}-c{c_idx:04d}",
                        "result_id": res_id_by_mid.get(mid, f"{scenario}-{mid[:8]}"),
                        "level": "process_instance", "contributor_id": f"{iid}:{eid}",
                        "contributor_name": inst_names.get(iid, f"instance-{iid}"),
                        "value": val, "unit": str((row.get("method") or {}).get("unit", "")),
                        "percent_of_total": round(pct, 6), "cumulative_percent": round(cum, 6),
                        "sign": sign, "scenario": scenario, "notes": f"run={run_id}",
                    })
        _save_study_tables(study_dir, scenario, impact_rows, contrib_rows)
    summary = {
        "status": "OK", "out_dir": out_dir.name, "method_count": len(lcia_data.get("items") or []),
        "max_residual": lcia_data.get("maxResidual"), "contributions_exported": contrib_data is not None,
        "warnings": warnings,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_doc = sub.add_parser("doctor", help="Check tiangong-lca engine, 25 EF3.1 methods, and SDAI templates")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON report (default)")
    p_doc.set_defaults(func=cmd_doctor)
    p_met = sub.add_parser("methods", help="List verified installed EF3.1 LCIA methods")
    p_met.add_argument("--out", help="Optional JSON output path")
    p_met.set_defaults(func=cmd_methods)
    p_cal = sub.add_parser("calculate", help="Prepare, calculate, and export EF3.1 results via tiangong-lca")
    p_cal.add_argument("--request", required=True, help="Request JSON with methods [{id, version}]. Omit methods for all EF3.1 indicators.")
    p_cal.add_argument("--out-dir", required=True, help="New output directory for native calculation artifacts")
    p_cal.add_argument("--study-dir", help="Optional SDAI study directory to populate processed CSV results")
    p_cal.add_argument("--scenario", default="baseline", help="Scenario label when writing study CSVs")
    p_cal.add_argument("--product-id", help="Namespace scenario keys by product in a multi-product study")
    p_cal.add_argument("--functional-unit", help="Product-specific functional unit for study CSVs")
    p_cal.set_defaults(func=cmd_calculate)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
