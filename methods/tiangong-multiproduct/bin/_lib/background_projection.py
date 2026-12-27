#!/usr/bin/env python3
"""Read-only multi-layer background projection & conditional sensitivity observer for M1.

Stdlib only. Compares up to four factual layers without auto-rewriting or substituting data:
1. Identity & basis (process/flow UUID@version, reference amount/unit, location, year, publication).
2. Raw TIDAS unit process direct exchanges (normalized per unit reference exchange) vs published LCI.
3. Published LCI / raw direct exchanges vs active solved matrix column B[:, j] and activity x[j].
4. Local characterization C x b and conditional single-coefficient sensitivity x[j] * (cand - b) * C[k, i].
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
from typing import Any

from diff_models import _load_run


def _require(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def _as_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    return [val] if val is not None else []


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _text(node: Any) -> str:
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        t = node.get("#text")
        return t.strip() if isinstance(t, str) else ""
    if isinstance(node, list):
        for item in node:
            if isinstance(item, dict) and item.get("@xml:lang") == "en":
                t = _text(item)
                if t:
                    return t
        parts = [_text(x) for x in node]
        return " | ".join(p for p in parts if p)
    return ""


def _num_or_none(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except (ValueError, TypeError):
        return None
    return f if math.isfinite(f) else None


def _read_json(path: Path) -> Any:
    _require(not path.is_symlink(), f"Symlink rejected: {path}")
    _require(path.is_file(), f"Missing file: {path}")
    return json.loads(path.read_bytes())


def _parse_raw_process(path: Path) -> dict[str, Any]:
    doc = _read_json(path)
    pds = _as_dict(doc.get("processDataSet"))
    _require(bool(pds), f"Expected TIDAS processDataSet JSON: {path}")
    pinfo = _as_dict(pds.get("processInformation"))
    dsi = _as_dict(pinfo.get("dataSetInformation"))
    pub = _as_dict(_as_dict(pds.get("administrativeInformation")).get("publicationAndOwnership"))
    uid = str(dsi.get("common:UUID") or "").strip().lower()
    ver = str(pub.get("common:dataSetVersion") or "").strip()
    _require(bool(uid and ver), f"Missing process UUID/version in {path}")
    name_node = _as_dict(dsi.get("name"))
    name = _text(name_node.get("baseName")) or _text(name_node)
    time_node = _as_dict(pinfo.get("time"))
    geo_node = _as_dict(_as_dict(pinfo.get("geography")).get("locationOfOperationSupplyOrProduction"))
    qref_node = _as_dict(pinfo.get("quantitativeReference"))
    qref_ids = {str(x).strip() for x in _as_list(qref_node.get("referenceToReferenceFlow")) if str(x).strip()}

    raw_exchanges = [ex for ex in _as_list(_as_dict(pds.get("exchanges")).get("exchange")) if isinstance(ex, dict)]
    ref_exchanges = []
    for ex in raw_exchanges:
        eid = str(ex.get("@dataSetInternalID") or "").strip()
        if ex.get("quantitativeReference") is True or (eid and eid in qref_ids):
            ref_exchanges.append(ex)

    ref_info: dict[str, Any] = {
        "count": len(ref_exchanges),
        "amount": None,
        "direction": None,
        "flow_id": None,
        "flow_version": None,
        "flow_name": None,
    }
    ref_amount: float | None = None
    if len(ref_exchanges) == 1:
        rex = ref_exchanges[0]
        rflow = _as_dict(rex.get("referenceToFlowDataSet"))
        ref_amount = _num_or_none(rex.get("resultingAmount"))
        if ref_amount is None:
            ref_amount = _num_or_none(rex.get("meanAmount"))
        ref_info = {
            "count": 1,
            "exchange_id": str(rex.get("@dataSetInternalID") or ""),
            "amount": ref_amount,
            "direction": str(rex.get("exchangeDirection") or "").strip(),
            "flow_id": str(rflow.get("@refObjectId") or "").strip().lower() or None,
            "flow_version": str(rflow.get("@version") or "").strip() or None,
            "flow_name": _text(rflow.get("common:shortDescription")) or None,
        }

    # Normalize direct exchanges per 1 unit of reference exchange when uniquely defined & positive.
    # Multiple reference flows or non-positive reference amount keep raw amounts without unsafe division.
    can_normalize = ref_amount is not None and ref_amount > 0 and len(ref_exchanges) == 1
    by_flow: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ex in raw_exchanges:
        eid = str(ex.get("@dataSetInternalID") or "").strip()
        if len(ref_exchanges) == 1 and eid == str(ref_exchanges[0].get("@dataSetInternalID") or "").strip():
            continue
        rflow = _as_dict(ex.get("referenceToFlowDataSet"))
        fid = str(rflow.get("@refObjectId") or "").strip().lower()
        fver = str(rflow.get("@version") or "").strip()
        direction = str(ex.get("exchangeDirection") or "").strip()
        if not fid or not direction:
            continue
        amt = _num_or_none(ex.get("resultingAmount"))
        if amt is None:
            amt = _num_or_none(ex.get("meanAmount"))
        if amt is None:
            continue
        key = (fid, fver, direction)
        entry = by_flow.get(key)
        per_unit = (amt / ref_amount) if can_normalize else None
        fname = _text(rflow.get("common:shortDescription")) or None
        if entry is None:
            by_flow[key] = {
                "flow_id": fid,
                "flow_version": fver,
                "direction": direction,
                "flow_name": fname,
                "raw_amount": amt,
                "per_ref_unit": per_unit,
                "exchange_ids": [eid] if eid else [],
            }
        else:
            entry["raw_amount"] += amt
            if per_unit is not None and entry["per_ref_unit"] is not None:
                entry["per_ref_unit"] += per_unit
            if eid:
                entry["exchange_ids"].append(eid)

    return {
        "path": str(path),
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "process_id": uid,
        "process_version": ver,
        "process_ref": f"{uid}@{ver}",
        "name": name,
        "location": str(geo_node.get("@location") or "").strip() or None,
        "reference_year": time_node.get("common:referenceYear"),
        "valid_until": time_node.get("common:dataSetValidUntil"),
        "reference_exchange": ref_info,
        "normalized_by_reference_amount": can_normalize,
        "direct_exchanges": by_flow,
    }


def _parse_published_lci(path: Path) -> dict[str, Any]:
    doc = _read_json(path)
    _require(isinstance(doc, dict), f"Expected JSON object in LCI file: {path}")
    src = _as_dict(doc.get("source"))
    pub = _as_dict(doc.get("publication"))
    res = _as_dict(doc.get("result"))
    data = _as_dict(doc.get("data"))
    raw_items = _as_list(data.get("items") if data else doc.get("items"))
    _require(bool(raw_items or data or src), f"Unrecognized TianGong LCI JSON format: {path}")

    uid = str(src.get("id") or "").strip().lower() or None
    ver = str(src.get("version") or "").strip() or None
    by_flow: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        k = _as_dict(item.get("key"))
        fid = str(k.get("flowId") or item.get("flowId") or "").strip().lower()
        fver = str(k.get("flowVersion") or item.get("flowVersion") or "").strip()
        direction = str(k.get("direction") or item.get("direction") or "").strip()
        amt = _num_or_none(item.get("amount"))
        if not fid or not direction or amt is None:
            continue
        unit_obj = _as_dict(k.get("unit"))
        unit_name = str(unit_obj.get("name") or item.get("unit") or "").strip() or None
        key = (fid, fver, direction)
        entry = by_flow.get(key)
        if entry is None:
            by_flow[key] = {
                "flow_id": fid,
                "flow_version": fver,
                "direction": direction,
                "unit": unit_name,
                "flow_name": str(item.get("name") or "").strip() or None,
                "amount": amt,
            }
        else:
            entry["amount"] += amt

    return {
        "path": str(path),
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "process_id": uid,
        "process_version": ver,
        "process_ref": f"{uid}@{ver}" if (uid and ver) else None,
        "publication_release": pub.get("releaseVersion"),
        "publication_id": pub.get("publicationId"),
        "result_uuid": res.get("uuid"),
        "result_version": res.get("version"),
        "complete": doc.get("complete"),
        "nonzero_count": data.get("nonzeroCount", len(by_flow)),
        "items": by_flow,
    }


def _resolve_method_names(method_ids: list[str]) -> dict[str, str]:
    try:
        from audit_core import resolve_method_names

        return resolve_method_names(method_ids)
    except Exception:
        return {}


def _inspect_run_columns(
    run_dir: Path,
    target_proc_id: str | None,
    target_proc_ver: str | None,
    raw_info: dict[str, Any] | None,
    pub_info: dict[str, Any] | None,
    flow_filter: set[str] | None,
) -> dict[str, Any]:
    entry = _load_run(run_dir)
    prep = entry["prepared"]
    res = entry["result"]
    model = prep["model"]
    num = prep["numeric"]

    inst_by_id = {inst["id"]: inst for inst in _as_list(model.get("instances")) if isinstance(inst, dict)}
    views = _as_list(num.get("views"))
    xs = _as_list(res.get("x"))
    inv_axes = _as_list(num.get("inventoryAxes"))
    method_axes = _as_list(num.get("methodAxes"))
    b_mat = _as_list(num.get("b"))
    c_mat = _as_list(num.get("c"))
    h_vec = _as_list(res.get("h"))
    demand = math.fsum(_num_or_none(v) or 0.0 for v in _as_list(num.get("y")))

    method_names = _resolve_method_names([str(ax.get("id") or "") for ax in method_axes])
    matched_cols = []
    version_only_matches = []
    for col_idx, view in enumerate(views):
        iid = _as_dict(_as_dict(view).get("port")).get("instanceId")
        inst = inst_by_id.get(iid)
        if not inst:
            continue
        pr = _as_dict(inst.get("process"))
        pid = str(pr.get("id") or "").strip().lower()
        pver = str(pr.get("version") or "").strip()
        if target_proc_id and pid != target_proc_id:
            continue
        if target_proc_ver and pver != target_proc_ver:
            version_only_matches.append({"column_index": col_idx, "process_ref": f"{pid}@{pver}", "unit": view.get("unit")})
            continue
        xj = _num_or_none(xs[col_idx]) if col_idx < len(xs) else None
        is_active = xj is not None and abs(xj) > 0.0

        # Extract active B[:, col_idx] entries keyed by (flow_id, flow_version, direction)
        col_flows: dict[tuple[str, str, str], dict[str, Any]] = {}
        for row_idx, ax in enumerate(inv_axes):
            if row_idx >= len(b_mat) or col_idx >= len(b_mat[row_idx]):
                continue
            bval = _num_or_none(b_mat[row_idx][col_idx])
            if bval is None or bval == 0.0:
                continue
            fl = _as_dict(ax.get("flow"))
            fid = str(fl.get("id") or "").strip().lower()
            fver = str(fl.get("version") or "").strip()
            direction = str(ax.get("direction") or "").strip()
            unit = str(ax.get("unit") or "").strip() or None
            if flow_filter and fid not in flow_filter:
                continue
            col_flows[(fid, fver, direction)] = {
                "row_index": row_idx,
                "flow_id": fid,
                "flow_version": fver,
                "direction": direction,
                "unit": unit,
                "b_coeff": bval,
                "effective_amount": (xj * bval) if xj is not None else None,
            }

        # Compare B[:, col_idx] against published LCI and raw per_ref_unit
        pub_items = pub_info["items"] if pub_info else {}
        raw_items = raw_info["direct_exchanges"] if (raw_info and raw_info["normalized_by_reference_amount"]) else {}
        all_keys = set(col_flows) | (set(pub_items) if not flow_filter else {k for k in pub_items if k[0] in flow_filter})
        if raw_items:
            all_keys |= (set(raw_items) if not flow_filter else {k for k in raw_items if k[0] in flow_filter})

        comparisons = []
        conditional_sensitivities = []
        for fk in sorted(all_keys):
            c_ent = col_flows.get(fk)
            p_ent = pub_items.get(fk)
            r_ent = raw_items.get(fk)
            b_val = c_ent["b_coeff"] if c_ent else 0.0
            p_val = p_ent["amount"] if p_ent else None
            r_val = r_ent["per_ref_unit"] if r_ent else None

            diff_pub = (b_val - p_val) if p_val is not None else None
            diff_raw = (b_val - r_val) if r_val is not None else None
            pub_match = (p_val is not None and math.isclose(b_val, p_val, rel_tol=1e-6, abs_tol=1e-15))
            raw_ratio = (r_val / b_val) if (r_val is not None and abs(b_val) > 1e-18) else None

            # Record entry if filtered, mismatched against published, or significant raw-vs-solved divergence
            interesting = (
                bool(flow_filter)
                or (p_val is not None and not pub_match)
                or (r_val is not None and abs(b_val) > 0 and not math.isclose(r_val, b_val, rel_tol=0.05, abs_tol=1e-15))
                or (r_val is not None and abs(r_val) > 0 and abs(b_val) == 0.0)
            )
            if interesting:
                comparisons.append({
                    "flow_id": fk[0],
                    "flow_version": fk[1],
                    "direction": fk[2],
                    "unit": (c_ent or {}).get("unit") or (p_ent or {}).get("unit"),
                    "flow_name": (p_ent or {}).get("flow_name") or (r_ent or {}).get("flow_name"),
                    "raw_per_ref_unit": r_val,
                    "published_lci": p_val,
                    "solved_b_coeff": b_val,
                    "solved_matches_published": pub_match if p_val is not None else None,
                    "delta_solved_minus_published": diff_pub,
                    "delta_solved_minus_raw": diff_raw,
                    "ratio_raw_over_solved": raw_ratio,
                })

            # Conditional single-coefficient sensitivity when raw_per_ref_unit differs from active solved B[i, j]
            if is_active and c_ent is not None and r_val is not None and not math.isclose(r_val, b_val, rel_tol=1e-6, abs_tol=1e-15):
                row_idx = c_ent["row_index"]
                affected_methods = []
                for m_idx, m_ax in enumerate(method_axes):
                    if m_idx >= len(c_mat) or row_idx >= len(c_mat[m_idx]):
                        continue
                    cf = _num_or_none(c_mat[m_idx][row_idx])
                    if cf is None or cf == 0.0:
                        continue
                    cur_h = _num_or_none(h_vec[m_idx]) or 0.0
                    delta_h = xj * (r_val - b_val) * cf
                    cond_h = cur_h + delta_h
                    affected_methods.append({
                        "method_id": m_ax["id"],
                        "method_version": m_ax["version"],
                        "method_name": method_names.get(m_ax["id"]) or f"{m_ax['id']}@{m_ax['version']}",
                        "unit": m_ax["unit"],
                        "cf": cf,
                        "current_h": cur_h,
                        "delta_h_if_raw_direct": delta_h,
                        "conditional_h_if_raw_direct": cond_h,
                        "rel_change_vs_current": (delta_h / cur_h) if abs(cur_h) > 1e-18 else None,
                    })
                if affected_methods:
                    conditional_sensitivities.append({
                        "basis": "conditional_single_coefficient_sensitivity_fixed_activity",
                        "note": "Holds x[j] and all other coefficients constant; not an official database correction or full network re-solve.",
                        "flow_id": fk[0],
                        "flow_version": fk[1],
                        "direction": fk[2],
                        "flow_name": (p_ent or {}).get("flow_name") or (r_ent or {}).get("flow_name"),
                        "activity_x": xj,
                        "solved_b_coeff": b_val,
                        "candidate_raw_per_ref_unit": r_val,
                        "affected_methods": affected_methods,
                    })

        # Also check exact column contribution C * B[:, col_idx] * x[j]
        col_contrib = []
        if is_active and col_flows:
            for m_idx, m_ax in enumerate(method_axes):
                if m_idx >= len(c_mat):
                    continue
                crow = c_mat[m_idx]
                acc = 0.0
                for c_ent in col_flows.values():
                    ridx = c_ent["row_index"]
                    if ridx < len(crow):
                        cf = _num_or_none(crow[ridx]) or 0.0
                        acc += cf * c_ent["b_coeff"] * xj
                if abs(acc) > 1e-18:
                    cur_h = _num_or_none(h_vec[m_idx]) or 0.0
                    col_contrib.append({
                        "method_id": m_ax["id"],
                        "method_name": method_names.get(m_ax["id"]) or f"{m_ax['id']}@{m_ax['version']}",
                        "unit": m_ax["unit"],
                        "column_contribution": acc,
                        "share_of_total_h": (acc / cur_h) if abs(cur_h) > 1e-18 else None,
                    })

        matched_cols.append({
            "column_index": col_idx,
            "instance_id": iid,
            "process_ref": f"{pid}@{pver}",
            "view_unit": view.get("unit"),
            "pivot": view.get("pivot"),
            "activity_x": xj,
            "activity_per_demand": (xj / demand) if (xj is not None and demand > 0) else None,
            "is_active": is_active,
            "nonzero_inventory_flows": len(col_flows),
            "column_characterization": col_contrib,
            "flow_comparisons": comparisons,
            "conditional_sensitivities": conditional_sensitivities,
        })

    return {
        "run_dir": str(run_dir),
        "demand": demand,
        "reference_unit": _as_dict(num.get("reference")).get("unit"),
        "matched_columns": matched_cols,
        "same_uuid_other_versions": version_only_matches,
    }


def analyze_background(
    *,
    process_path: Path | None = None,
    lci_path: Path | None = None,
    run_dirs: list[Path] | None = None,
    target_process: str | None = None,
    flow_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Compare raw TIDAS process, published LCI, and solved run matrix columns across 4 layers."""
    _require(
        bool(process_path or lci_path or run_dirs),
        "Provide at least one of --process, --lci, or --run",
    )
    raw_info = _parse_raw_process(process_path) if process_path is not None else None
    pub_info = _parse_published_lci(lci_path) if lci_path is not None else None

    target_uid: str | None = None
    target_ver: str | None = None
    if target_process:
        if "@" in target_process:
            u, v = target_process.split("@", 1)
            target_uid, target_ver = u.strip().lower(), v.strip()
        else:
            target_uid = target_process.strip().lower()
    elif raw_info:
        target_uid, target_ver = raw_info["process_id"], raw_info["process_version"]
    elif pub_info and pub_info["process_id"]:
        target_uid, target_ver = pub_info["process_id"], pub_info["process_version"]

    identity_warnings: list[dict[str, Any]] = []
    comparable_raw_pub = True
    if raw_info and pub_info and pub_info["process_id"]:
        if raw_info["process_id"] != pub_info["process_id"]:
            comparable_raw_pub = False
            identity_warnings.append({
                "code": "process_id_mismatch",
                "detail": f"Raw process {raw_info['process_ref']} != published LCI source {pub_info['process_ref']}",
            })
        elif pub_info["process_version"] and raw_info["process_version"] != pub_info["process_version"]:
            comparable_raw_pub = False
            identity_warnings.append({
                "code": "process_version_mismatch",
                "detail": f"Raw process {raw_info['process_ref']} != published LCI source {pub_info['process_ref']}; direct comparison skipped",
            })

    flow_filter = {f.strip().lower().split("@", 1)[0] for f in (flow_ids or []) if f.strip()} or None

    raw_vs_pub: list[dict[str, Any]] = []
    same_flow_uuid_version_diffs: list[dict[str, Any]] = []
    if raw_info and pub_info and comparable_raw_pub:
        raw_map = raw_info["direct_exchanges"]
        pub_map = pub_info["items"]
        raw_by_uid: dict[str, set[str]] = defaultdict(set)
        pub_by_uid: dict[str, set[str]] = defaultdict(set)
        for fid, fver, _ in raw_map:
            raw_by_uid[fid].add(fver)
        for fid, fver, _ in pub_map:
            pub_by_uid[fid].add(fver)
        for fid in sorted(set(raw_by_uid) & set(pub_by_uid)):
            if flow_filter and fid not in flow_filter:
                continue
            if raw_by_uid[fid] != pub_by_uid[fid]:
                same_flow_uuid_version_diffs.append({
                    "flow_id": fid,
                    "raw_versions": sorted(raw_by_uid[fid]),
                    "published_versions": sorted(pub_by_uid[fid]),
                })

        for fk in sorted(set(raw_map) & set(pub_map)):
            if flow_filter and fk[0] not in flow_filter:
                continue
            r_ent = raw_map[fk]
            p_ent = pub_map[fk]
            r_val = r_ent["per_ref_unit"]
            p_val = p_ent["amount"]
            ratio = (r_val / p_val) if (r_val is not None and abs(p_val) > 1e-18) else None
            delta = (p_val - r_val) if r_val is not None else None
            raw_vs_pub.append({
                "flow_id": fk[0],
                "flow_version": fk[1],
                "direction": fk[2],
                "unit": p_ent.get("unit"),
                "flow_name": p_ent.get("flow_name") or r_ent.get("flow_name"),
                "raw_exchange_amount": r_ent["raw_amount"],
                "raw_per_ref_unit": r_val,
                "published_lci": p_val,
                "delta_published_minus_raw": delta,
                "ratio_raw_over_published": ratio,
                "note": "Direct unit exchange vs cumulative published LCI; upstream chains, allocation, or credits may explain differences.",
            })

    runs_out = [
        _inspect_run_columns(
            Path(rd),
            target_uid,
            target_ver,
            raw_info if comparable_raw_pub else None,
            pub_info,
            flow_filter,
        )
        for rd in (run_dirs or [])
    ]

    return {
        "schema": "lca-background-projection/1",
        "target_process": f"{target_uid}@{target_ver}" if (target_uid and target_ver) else target_uid,
        "identity": {
            "raw_process": (
                {
                    k: raw_info[k]
                    for k in (
                        "path",
                        "sha256",
                        "process_ref",
                        "name",
                        "location",
                        "reference_year",
                        "valid_until",
                        "reference_exchange",
                        "normalized_by_reference_amount",
                    )
                }
                if raw_info
                else None
            ),
            "published_lci": (
                {
                    k: pub_info[k]
                    for k in (
                        "path",
                        "sha256",
                        "process_ref",
                        "publication_release",
                        "publication_id",
                        "result_uuid",
                        "result_version",
                        "complete",
                        "nonzero_count",
                    )
                }
                if pub_info
                else None
            ),
            "comparable_raw_vs_published": comparable_raw_pub if (raw_info and pub_info) else None,
            "warnings": identity_warnings,
            "same_flow_uuid_version_diffs": same_flow_uuid_version_diffs,
        },
        "raw_vs_published": raw_vs_pub,
        "runs": runs_out,
    }


def _render_md(data: dict[str, Any]) -> str:
    lines = [
        "# Background Projection & Layer Check",
        "",
        f"- Target process: `{data['target_process'] or 'all'}`",
    ]
    ident = data["identity"]
    if ident["raw_process"]:
        rp = ident["raw_process"]
        rx = rp["reference_exchange"]
        lines.append(
            f"- Raw unit process: `{rp['process_ref']}` ({rp.get('location') or '?'}, {rp.get('reference_year') or '?'}) "
            f"| ref={rx.get('amount')} {rx.get('direction')} ({rx.get('flow_name') or rx.get('flow_id')})"
        )
    if ident["published_lci"]:
        pl = ident["published_lci"]
        lines.append(
            f"- Published LCI: `{pl.get('process_ref') or '?'}` | release=`{pl.get('publication_release')}` | nonzero={pl.get('nonzero_count')}"
        )
    if ident["warnings"]:
        lines.append("")
        lines.append("## Identity Warnings")
        for w in ident["warnings"]:
            lines.append(f"- `{w['code']}`: {w['detail']}")
    if data["raw_vs_published"]:
        lines.extend([
            "",
            "## Raw Direct Exchange (per ref unit) vs Published Cumulative LCI",
            "",
            "| Flow | Dir | Unit | Raw / ref | Published LCI | Ratio (raw/pub) |",
            "|---|---|---|---:|---:|---:|",
        ])
        for row in data["raw_vs_published"]:
            rv = f"{row['raw_per_ref_unit']:.6g}" if row["raw_per_ref_unit"] is not None else "—"
            pv = f"{row['published_lci']:.6g}"
            rt = f"{row['ratio_raw_over_published']:.4g}x" if row["ratio_raw_over_published"] is not None else "—"
            label = f"{row['flow_name'] or row['flow_id']} (`{row['flow_id'][:8]}@{row['flow_version']}`)"
            lines.append(f"| {label} | {row['direction']} | {row.get('unit') or '—'} | {rv} | {pv} | {rt} |")
    for run in data["runs"]:
        lines.extend(["", f"## Run: `{run['run_dir']}` (demand={run['demand']} {run.get('reference_unit') or ''})"])
        if run["same_uuid_other_versions"]:
            others = ", ".join(m["process_ref"] for m in run["same_uuid_other_versions"])
            lines.append(f"- Note: same process UUID present at other version(s): {others}")
        if not run["matched_columns"]:
            lines.append("- No matching process columns found in this run.")
            continue
        for col in run["matched_columns"]:
            lines.append(
                f"- Column `{col['column_index']}` (`{col['process_ref']}`, unit=`{col['view_unit']}`): "
                f"x=`{col['activity_x']}` (active=`{col['is_active']}`), nonzero flows=`{col['nonzero_inventory_flows']}`"
            )
            for sens in col["conditional_sensitivities"]:
                lines.append(
                    f"  - Conditional single-coeff sensitivity for `{sens['flow_name'] or sens['flow_id']}` "
                    f"(solved B={sens['solved_b_coeff']:.6g} -> raw/ref={sens['candidate_raw_per_ref_unit']:.6g}, x={sens['activity_x']:.6g}):"
                )
                for am in sens["affected_methods"]:
                    lines.append(
                        f"    - {am['method_name']}: {am['current_h']:.6g} -> {am['conditional_h_if_raw_direct']:.6g} {am['unit']} "
                        f"(delta {am['delta_h_if_raw_direct']:+.6g})"
                    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lca-work compare background",
        description="Read-only 4-layer background projection check (raw unit process vs published LCI vs solved matrix column & conditional sensitivity).",
    )
    parser.add_argument("--process", type=Path, help="Raw TIDAS process JSON file")
    parser.add_argument("--lci", type=Path, help="Published TianGong `process get-result --kind lci` JSON file")
    parser.add_argument("--run", action="append", type=Path, default=[], help="Solved run directory containing prepared.json & result.json (repeatable)")
    parser.add_argument("--target", help="Optional process UUID or UUID@version filter when inspecting runs")
    parser.add_argument("--flow", action="append", default=[], help="Optional flow UUID filter (repeatable)")
    parser.add_argument("--markdown", action="store_true", help="Render concise Markdown instead of JSON")
    args = parser.parse_args(argv)
    try:
        out = analyze_background(
            process_path=args.process,
            lci_path=args.lci,
            run_dirs=args.run,
            target_process=args.target,
            flow_ids=args.flow,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    if args.markdown:
        sys.stdout.write(_render_md(out))
    else:
        sys.stdout.write(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
