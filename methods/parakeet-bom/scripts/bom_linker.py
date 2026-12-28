#!/usr/bin/env python3
"""Stage-1 semantic BOM candidate recall using read-only tiangong-lca CLI calls."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def _lca_bin():
    return os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _pick_text(node):
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        return str(node.get("#text", "")).strip()
    items = _as_list(node)
    for pref in ("en", "zh"):
        for item in items:
            if isinstance(item, dict) and item.get("@xml:lang") == pref and item.get("#text"):
                return str(item["#text"]).strip()
    for item in items:
        txt = _pick_text(item)
        if txt:
            return txt
    return ""


def _run_cli(args, timeout=60):
    cmd = [_lca_bin(), *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, {"status": "failed", "error": {"code": "CLI_EXEC_ERROR", "message": str(exc)}}
    raw = (proc.stdout or "").strip()
    if not raw:
        msg = (proc.stderr or "").strip() or f"Empty stdout (exit {proc.returncode})"
        return proc.returncode or 1, {"status": "failed", "error": {"code": "EMPTY_OUTPUT", "message": msg}}
    try:
        return proc.returncode, json.loads(raw)
    except json.JSONDecodeError as exc:
        return proc.returncode or 1, {"status": "failed", "error": {"code": "INVALID_JSON", "message": str(exc)}}


def _extract_error(envelope):
    err = envelope.get("error") if isinstance(envelope, dict) else None
    if isinstance(err, dict):
        return f"{err.get('code', 'ERROR')}: {err.get('message', '')}".strip(": ")
    return str(err) if err else "unknown error"


def _get_args(kind, uid, version, *, action="get", extra=()):
    # --id and its value must stay together even when the version is pinned.
    version_args = ["--version", version] if version else []
    return ["dataset", kind, action, "--id", uid, *version_args, *extra, "--json"]


def _reference(items, ref_id, label, warnings):
    """An unmatched quantitative reference never means the first exchange."""
    matches = [x for x in items if isinstance(x, dict) and ref_id
               and str(x.get("@dataSetInternalID", "")) == ref_id]
    if len(matches) == 1:
        return matches[0]
    warnings.append(f"{label}: unresolved reference {ref_id!r} ({len(matches)} matches)")
    return None


def _resolve_unit_chain(flow_id, flow_version, warnings):
    info = {"flow_uuid": flow_id, "flow_version": flow_version, "flow_type": "", "reference_unit": ""}
    if not flow_id:
        return info
    rc, env = _run_cli(_get_args("flow", flow_id, flow_version))
    if rc != 0 or env.get("status") != "completed":
        warnings.append(f"flow get {flow_id}@{flow_version}: {_extract_error(env)}")
        return info
    fds = ((env.get("data") or {}).get("content") or {}).get("flowDataSet") or {}
    info["flow_type"] = str(((fds.get("modellingAndValidation") or {}).get("LCIMethod") or {}).get("typeOfDataSet", ""))
    ref_fp_id = str(((fds.get("flowInformation") or {}).get("quantitativeReference") or {}).get("referenceToReferenceFlowProperty", ""))
    fp_items = _as_list((fds.get("flowProperties") or {}).get("flowProperty"))
    fp_entry = _reference(fp_items, ref_fp_id, f"flow {flow_id}", warnings)
    fp_ref = (fp_entry or {}).get("referenceToFlowPropertyDataSet") or {}
    fp_id, fp_ver = str(fp_ref.get("@refObjectId", "")), str(fp_ref.get("@version", ""))
    if not fp_id:
        return info
    rc, env = _run_cli(_get_args("flowproperty", fp_id, fp_ver))
    if rc != 0 or env.get("status") != "completed":
        warnings.append(f"flowproperty get {fp_id}@{fp_ver}: {_extract_error(env)}")
        return info
    fpds = ((env.get("data") or {}).get("content") or {}).get("flowPropertyDataSet") or {}
    ug_ref = ((fpds.get("flowPropertiesInformation") or {}).get("quantitativeReference") or {}).get("referenceToReferenceUnitGroup") or {}
    ug_id, ug_ver = str(ug_ref.get("@refObjectId", "")), str(ug_ref.get("@version", ""))
    if not ug_id:
        return info
    rc, env = _run_cli(_get_args("unitgroup", ug_id, ug_ver))
    if rc != 0 or env.get("status") != "completed":
        warnings.append(f"unitgroup get {ug_id}@{ug_ver}: {_extract_error(env)}")
        return info
    ugds = ((env.get("data") or {}).get("content") or {}).get("unitGroupDataSet") or {}
    ref_u_id = str(((ugds.get("unitGroupInformation") or {}).get("quantitativeReference") or {}).get("referenceToReferenceUnit", ""))
    u_items = _as_list((ugds.get("units") or {}).get("unit"))
    u_entry = _reference(u_items, ref_u_id, f"unitgroup {ug_id}", warnings)
    info["reference_unit"] = str((u_entry or {}).get("name", ""))
    return info


def _enrich_candidate(cand, warnings):
    pid, pver = cand["process_uuid"], cand["process_version"]
    rc, env = _run_cli(_get_args("process", pid, pver))
    if rc != 0 or env.get("status") != "completed":
        cand["detail_status"] = "error"
        cand["detail_error"] = _extract_error(env)
        warnings.append(f"process get {pid}@{pver}: {cand['detail_error']}")
    else:
        pds = ((env.get("data") or {}).get("content") or {}).get("processDataSet") or {}
        pi = pds.get("processInformation") or {}
        geo = (pi.get("geography") or {}).get("locationOfOperationSupplyOrProduction") or {}
        cand["geography"] = str(geo.get("@location") or _pick_text(geo))
        cand["reference_year"] = (pi.get("time") or {}).get("common:referenceYear")
        qr = pi.get("quantitativeReference") or {}
        ref_id = str(qr.get("referenceToReferenceFlow", ""))
        cand["functional_unit_note"] = _pick_text(qr.get("functionalUnitOrOther"))
        exs = _as_list((pds.get("exchanges") or {}).get("exchange"))
        ref_ex = _reference(exs, ref_id, f"process {pid}", warnings)
        if ref_ex:
            fref = ref_ex.get("referenceToFlowDataSet") or {}
            cand["ref_exchange_direction"] = str(ref_ex.get("exchangeDirection", ""))
            cand["ref_exchange_amount"] = ref_ex.get("resultingAmount") if ref_ex.get("resultingAmount") is not None else ref_ex.get("meanAmount")
            cand["ref_flow_name"] = _pick_text(fref.get("common:shortDescription"))
            cand.update(_resolve_unit_chain(str(fref.get("@refObjectId", "")), str(fref.get("@version", "")), warnings))
        cand["detail_status"] = "ok" if cand.get("reference_unit") else "unresolved_reference"

    with tempfile.TemporaryDirectory() as td:
        out_file = os.path.join(td, "lci.json")
        lci_args = _get_args("process", pid, pver, action="get-result",
                             extra=("--kind", "lci", "--output", out_file))
        rc, env = _run_cli(lci_args)
        if rc != 0 or env.get("status") != "completed":
            cand["lci_status"] = "unavailable"
            cand["nonzero_count"] = None
            cand["lci_error"] = _extract_error(env)
            return
        try:
            lci_doc = json.loads(Path(out_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            cand["lci_status"] = "error"
            cand["nonzero_count"] = None
            cand["lci_error"] = str(exc)
            return
        inner = lci_doc.get("data") or {}
        nz = inner.get("nonzeroCount")
        cand["nonzero_count"] = int(nz) if not isinstance(nz, bool) and isinstance(nz, (int, float)) else None
        cand["lci_complete"] = lci_doc.get("complete") is True
        if not cand["lci_complete"]:
            cand["lci_status"] = "incomplete"
        else:
            cand["lci_status"] = "ok" if (cand["nonzero_count"] or 0) > 0 else "empty"


def parse_search_candidates(envelope, query):
    """Extract normalized candidate cards from a process search JSON envelope."""
    items = []
    for raw in _as_list((envelope.get("data") or {}).get("candidates")):
        if not isinstance(raw, dict):
            continue
        name = raw.get("name") or {}
        items.append({
            "process_uuid": str(raw.get("id", "")),
            "process_version": str(raw.get("version", "")),
            "name": _pick_text(name.get("baseName")),
            "route": _pick_text(name.get("treatmentStandardsRoutes")),
            "mix_location": _pick_text(name.get("mixAndLocationTypes")),
            "fu_property": _pick_text(name.get("functionalUnitFlowProperties")),
            "score": raw.get("score"),
            "match_source": ((raw.get("match") or {}).get("source") if isinstance(raw.get("match"), dict) else None),
            "matched_queries": [query],
        })
    return items


def search_bom(bom, limit=8, top_details=3):
    results, global_warnings = [], []
    for item in _as_list(bom.get("items")):
        queries = [str(q).strip() for q in _as_list(item.get("search_queries")) if str(q).strip()]
        if not queries:
            fallback = str(item.get("expanded_description") or item.get("raw_name") or "").strip()
            if fallback:
                queries = [fallback]
        item_warnings, seen = [], {}
        queried_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        for q in queries:
            rc, env = _run_cli([
                "dataset", "process", "search", "--query", q,
                "--scope", "public", "--state", "100", "--limit", str(limit), "--json",
            ])
            if rc != 0 or env.get("status") != "completed":
                item_warnings.append(f"search '{q}': {_extract_error(env)}")
                continue
            for cand in parse_search_candidates(env, q):
                key = (cand["process_uuid"], cand["process_version"])
                if not key[0]:
                    continue
                if key in seen:
                    if q not in seen[key]["matched_queries"]:
                        seen[key]["matched_queries"].append(q)
                else:
                    seen[key] = cand
        candidates = list(seen.values())
        for cand in candidates[:max(0, top_details)]:
            _enrich_candidate(cand, item_warnings)
        results.append({
            "item_id": item.get("item_id", ""),
            "raw_name": item.get("raw_name", ""),
            "raw_amount": item.get("raw_amount"),
            "raw_unit": item.get("raw_unit", ""),
            "target_geography": item.get("target_geography", ""),
            "provenance": item.get("provenance", ""),
            "search_queries": queries,
            "queried_at_utc": queried_at,
            "candidate_count": len(candidates),
            "candidates": candidates,
            "warnings": item_warnings,
        })
        global_warnings.extend(item_warnings)
    return {
        "schema": "bom-candidates/1",
        "product_name": bom.get("product_name", ""),
        "functional_unit": bom.get("functional_unit", ""),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "limit_per_query": limit,
        "top_details": top_details,
        "items": results,
        "warnings": global_warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_search = sub.add_parser("search", help="Batch-recall public process candidates for a BOM JSON.")
    p_search.add_argument("--bom", required=True, help="Input bom.json path.")
    p_search.add_argument("--out", required=True, help="Output candidates.json path.")
    p_search.add_argument("--limit", type=int, default=8, help="Max results per search query.")
    p_search.add_argument("--top-details", type=int, default=3, help="Unique candidates enriched per item.")
    args = parser.parse_args(argv)
    bom = json.loads(Path(args.bom).read_text(encoding="utf-8"))
    if not isinstance(bom, dict) or not isinstance(bom.get("items"), list):
        raise SystemExit("Invalid bom.json: expected object with 'items' array.")
    payload = search_bom(bom, limit=args.limit, top_details=args.top_details)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(payload['items'])} BOM item(s) to {out_path} ({len(payload['warnings'])} warning(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
