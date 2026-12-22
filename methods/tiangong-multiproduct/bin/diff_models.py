#!/usr/bin/env python3
"""Read-only diff observer for TianGong model runs and TIDAS process JSONs. Stdlib only.

Reports factual differences in exchanges, connections, elementary matrix entries,
sources, comments, uncertainty fields, and LCIA scores without imposing pass/fail
verdicts or arbitrary magnitude thresholds.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from typing import Any


def _require(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def _reject_symlink(path: Path) -> Path:
    _require(not path.is_symlink(), f"Symlink rejected: {path}")
    return path


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        _require(k not in out, f"Duplicate JSON key: {k}")
        out[k] = v
    return out


def _read_json(path: Path) -> Any:
    _reject_symlink(path)
    _require(path.is_file(), f"Missing file: {path}")
    return json.loads(path.read_bytes(), object_pairs_hook=_unique_pairs)


def _ref(obj: dict[str, Any]) -> str:
    return f"{obj['id']}@{obj['version']}"


def _port_key(port: dict[str, Any]) -> str:
    return f"{port['instanceId']}/{port['exchangeId']}"


def _is_close(a: float | None, b: float | None) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-15)


def _num_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            f = float(s)
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def _rel_delta(base: float | None, other: float | None) -> float | None:
    if base is None or other is None:
        return None
    if base == 0:
        return None
    return (other - base) / base


def _load_run(run_dir: Path) -> dict[str, Any]:
    _reject_symlink(run_dir)
    _require(run_dir.is_dir(), f"Missing run directory: {run_dir}")
    out_sub = run_dir / "output"
    if out_sub.exists() or out_sub.is_symlink():
        _reject_symlink(out_sub)
    native = (out_sub / "prepared.json").is_file()
    if native:
        prepared_raw = _reject_symlink(out_sub / "prepared.json").read_bytes()
        prepared = json.loads(prepared_raw, object_pairs_hook=_unique_pairs)
        result = _read_json(out_sub / "result.json")
        lcia_raw = _read_json(run_dir / "calc_lcia.json")
    else:
        prepared_raw = _reject_symlink(run_dir / "prepared.json").read_bytes()
        prepared = json.loads(prepared_raw, object_pairs_hook=_unique_pairs)
        result = _read_json(run_dir / "result.json")
        lcia_file = run_dir / "calc_lcia.json" if (run_dir / "calc_lcia.json").is_file() else run_dir / "lcia_25.json"
        lcia_raw = _read_json(lcia_file)
    _require(
        result["preparedArtifactSha256"] == sha256(prepared_raw).hexdigest()
        and result["modelHash"] == prepared["modelHash"],
        f"Prepared/result binding mismatch in {run_dir}",
    )
    items = lcia_raw if isinstance(lcia_raw, list) else lcia_raw["items"]
    return {
        "path": str(run_dir),
        "layout": "native" if native else "flat",
        "prepared_sha256": sha256(prepared_raw).hexdigest(),
        "prepared": prepared,
        "result": result,
        "lcia_items": {it["id"]: it for it in items},
    }


def _extract_run_exchanges(prepared: dict[str, Any]) -> dict[tuple[str, str, str, str, str], dict[str, Any]]:
    out: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for inst in prepared["model"]["instances"]:
        pid = _ref(inst["process"])
        for ex in inst["exchanges"]:
            key = (pid, str(ex["id"]), _ref(ex["flow"]), str(ex["direction"]), str(ex["unit"]))
            amt = _num_or_none(ex.get("amount"))
            prev = out.get(key)
            if prev is None:
                out[key] = {
                    "process": pid,
                    "exchange_id": str(ex["id"]),
                    "flow": _ref(ex["flow"]),
                    "direction": str(ex["direction"]),
                    "unit": str(ex["unit"]),
                    "kind": ex.get("kind"),
                    "amount": amt,
                }
            elif amt is not None:
                prev["amount"] = (prev["amount"] or 0.0) + amt
    return out


def _extract_connections(prepared: dict[str, Any]) -> set[tuple[str, str, str, str]]:
    m = prepared["model"]
    procs = {inst["id"]: _ref(inst["process"]) for inst in m["instances"]}
    ex_map = {
        _port_key({"instanceId": inst["id"], "exchangeId": ex["id"]}): ex
        for inst in m["instances"]
        for ex in inst["exchanges"]
    }
    links: set[tuple[str, str, str, str]] = set()
    for c in m.get("connections", []):
        sup = c["supplier"]
        con = c["consumer"]
        ex = ex_map[_port_key(sup)]
        links.add((procs[sup["instanceId"]], procs[con["instanceId"]], _ref(ex["flow"]), str(ex["unit"])))
    return links


def _extract_elementary_map(prepared: dict[str, Any]) -> dict[tuple[str, str], float]:
    n = prepared["numeric"]
    procs = {inst["id"]: _ref(inst["process"]) for inst in prepared["model"]["instances"]}
    col_procs = [procs[v["port"]["instanceId"]] for v in n["views"]]
    bmap: dict[tuple[str, str], float] = {}
    for axis, row in zip(n["inventoryAxes"], n["b"]):
        ax_key = json.dumps(axis, sort_keys=True, ensure_ascii=False) if isinstance(axis, dict) else str(axis)
        for pid, val in zip(col_procs, row):
            fval = float(val)
            if fval != 0.0:
                bmap[(ax_key, pid)] = bmap.get((ax_key, pid), 0.0) + fval
    return bmap


def _extract_unit_pass_through_edges(prepared: dict[str, Any]) -> list[dict[str, Any]]:
    n = prepared["numeric"]
    a = n.get("a") or []
    views = n.get("views") or []
    procs = {inst["id"]: _ref(inst["process"]) for inst in prepared["model"]["instances"]}
    col_procs = [procs[v["port"]["instanceId"]] for v in views]
    if len(a) != len(col_procs):
        return []
    seen: set[tuple[str, str]] = set()
    edges: list[dict[str, Any]] = []
    for i, row in enumerate(a):
        if len(row) != len(col_procs):
            continue
        for j, val in enumerate(row):
            if i == j:
                continue
            fval = float(val)
            if math.isclose(fval, 1.0, rel_tol=1e-9, abs_tol=1e-12):
                pair = (col_procs[i], col_procs[j])
                if pair not in seen:
                    seen.add(pair)
                    edges.append({"supplier": pair[0], "consumer": pair[1], "coefficient": fval})
    edges.sort(key=lambda r: (r["supplier"], r["consumer"]))
    return edges


def _root_alignment(base_prepared: dict[str, Any], other_prepared: dict[str, Any]) -> dict[str, Any] | None:
    def _single_root(prepared: dict[str, Any]):
        n = prepared["numeric"]
        views = n.get("views") or []
        roots = [i for i, v in enumerate(n.get("y") or []) if float(v) != 0.0]
        if len(roots) != 1 or roots[0] >= len(views):
            return None
        inst_id = views[roots[0]]["port"]["instanceId"]
        by_id = {inst["id"]: inst for inst in prepared["model"]["instances"]}
        inst = by_id.get(inst_id)
        return (_ref(inst["process"]), inst["process"]["id"], inst) if inst is not None else None

    b_root = _single_root(base_prepared)
    o_root = _single_root(other_prepared)
    if b_root is None or o_root is None:
        return None
    b_proc, b_uuid, b_inst = b_root
    o_proc, o_uuid, o_inst = o_root
    if b_proc == o_proc:
        return {
            "root_process_identity_changed": False,
            "root_uuid_changed": False,
            "base_root_process": b_proc,
            "other_root_process": o_proc,
        }

    def _agg(inst: dict[str, Any]) -> dict[tuple[str, str, str, str], list[float | None]]:
        out: dict[tuple[str, str, str, str], list[float | None]] = defaultdict(list)
        for ex in inst.get("exchanges", []):
            key = (_ref(ex["flow"]), str(ex["direction"]), str(ex["unit"]), str(ex.get("kind") or ""))
            out[key].append(_num_or_none(ex.get("amount")))
        return {k: sorted(vals, key=lambda v: (v is None, v if v is not None else 0.0)) for k, vals in out.items()}

    def _same_multiset(bvals: list[float | None], ovals: list[float | None]) -> bool:
        return len(bvals) == len(ovals) and all(_is_close(a, b) for a, b in zip(bvals, ovals))

    def _summary_amt(vals: list[float | None]) -> float | list[float | None] | None:
        return vals[0] if len(vals) == 1 else vals

    b_map = _agg(b_inst)
    o_map = _agg(o_inst)
    retained = 0
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    for k in sorted(set(b_map) | set(o_map)):
        bv, ov = b_map.get(k), o_map.get(k)
        flow, direction, unit, kind = k
        if bv is None:
            added.append({"flow": flow, "direction": direction, "unit": unit, "kind": kind, "amount": _summary_amt(ov)})
        elif ov is None:
            removed.append({"flow": flow, "direction": direction, "unit": unit, "kind": kind, "amount": _summary_amt(bv)})
        elif not _same_multiset(bv, ov):
            changed.append({"flow": flow, "direction": direction, "unit": unit, "kind": kind, "base_amount": _summary_amt(bv), "other_amount": _summary_amt(ov)})
        else:
            retained += len(bv)
    return {
        "root_process_identity_changed": True,
        "root_uuid_changed": b_uuid != o_uuid,
        "base_root_process": b_proc,
        "other_root_process": o_proc,
        "retained_unchanged_count": retained,
        "amount_changed_count": len(changed),
        "added_count": len(added),
        "removed_count": len(removed),
        "added": added,
        "removed": removed,
        "amount_changed": changed,
    }


def _axis_process_contributions(prepared: dict[str, Any], result: dict[str, Any]) -> dict[str, dict[str, float]]:
    n = prepared["numeric"]
    procs = {inst["id"]: _ref(inst["process"]) for inst in prepared["model"]["instances"]}
    out: dict[str, dict[str, float]] = {}
    for axis, crow in zip(n["methodAxes"], n["c"]):
        mid = axis["id"]
        contrib: dict[str, float] = defaultdict(float)
        for j, (view, xj) in enumerate(zip(n["views"], result["x"])):
            pid = procs[view["port"]["instanceId"]]
            val = float(xj) * math.fsum(float(w) * float(brow[j]) for w, brow in zip(crow, n["b"]) if w)
            if val != 0.0:
                contrib[pid] += val
        out[mid] = dict(contrib)
    return out


def _zero_reason(h: float, crow: list[float], g: list[float]) -> str | None:
    if h != 0.0:
        return None
    if not any(crow):
        return "no_factor"
    if not any(float(c) * float(gv) for c, gv in zip(crow, g)):
        return "no_active_inventory"
    return "cancellation"


def diff_runs(base_dir: Path, other_dir: Path, *, force_delta: bool = False) -> dict[str, Any]:
    """Compare two native/flat TianGong calculation run directories factually."""
    base = _load_run(base_dir)
    other = _load_run(other_dir)

    b_ref = base["prepared"]["numeric"]["reference"]
    o_ref = other["prepared"]["numeric"]["reference"]
    b_ref_unit = str(b_ref["unit"])
    o_ref_unit = str(o_ref["unit"])
    b_ref_flow = _ref(b_ref["flow"])
    o_ref_flow = _ref(o_ref["flow"])
    b_demand = math.fsum(float(y) for y in base["prepared"]["numeric"]["y"])
    o_demand = math.fsum(float(y) for y in other["prepared"]["numeric"]["y"])
    comp_notes: list[str] = []
    if b_ref_unit != o_ref_unit:
        comp_notes.append(f"different reference units: {b_ref_unit} vs {o_ref_unit}")
    if b_ref_flow != o_ref_flow:
        comp_notes.append(f"different reference flows: {b_ref_flow} vs {o_ref_flow}")
    if not _is_close(b_demand, o_demand):
        comp_notes.append(f"different solver demands: {b_demand} vs {o_demand}")
    comparable = not comp_notes
    incomparable_reason = None if comparable else "; ".join(comp_notes)
    compute_deltas = comparable or force_delta

    b_procs = sorted({_ref(i["process"]) for i in base["prepared"]["model"]["instances"]})
    o_procs = sorted({_ref(i["process"]) for i in other["prepared"]["model"]["instances"]})
    b_pset, o_pset = set(b_procs), set(o_procs)

    b_ex = _extract_run_exchanges(base["prepared"])
    o_ex = _extract_run_exchanges(other["prepared"])
    ex_diffs: list[dict[str, Any]] = []
    unchanged_ex = 0
    for key in sorted(set(b_ex) | set(o_ex)):
        bv, ov = b_ex.get(key), o_ex.get(key)
        if bv is None:
            ex_diffs.append({"change": "added", **ov, "base_amount": None, "other_amount": ov["amount"], "delta": None, "rel_delta": None})
        elif ov is None:
            ex_diffs.append({"change": "removed", **bv, "base_amount": bv["amount"], "other_amount": None, "delta": None, "rel_delta": None})
        elif not _is_close(bv["amount"], ov["amount"]):
            ba, oa = bv["amount"], ov["amount"]
            ex_diffs.append({
                "change": "amount_changed",
                **{k: ov[k] for k in ("process", "exchange_id", "flow", "direction", "unit", "kind")},
                "base_amount": ba,
                "other_amount": oa,
                "delta": (oa - ba) if (ba is not None and oa is not None) else None,
                "rel_delta": _rel_delta(ba, oa),
            })
        else:
            unchanged_ex += 1

    b_links = _extract_connections(base["prepared"])
    o_links = _extract_connections(other["prepared"])
    conn_added = [
        {"supplier": s, "consumer": c, "flow": f, "unit": u}
        for s, c, f, u in sorted(o_links - b_links)
    ]
    conn_removed = [
        {"supplier": s, "consumer": c, "flow": f, "unit": u}
        for s, c, f, u in sorted(b_links - o_links)
    ]

    b_bmap = _extract_elementary_map(base["prepared"])
    o_bmap = _extract_elementary_map(other["prepared"])
    changed_b_entries = 0
    changed_b_flows: set[str] = set()
    for bk in set(b_bmap) | set(o_bmap):
        if not _is_close(b_bmap.get(bk), o_bmap.get(bk)):
            changed_b_entries += 1
            changed_b_flows.add(bk[0])

    root_align = _root_alignment(base["prepared"], other["prepared"])
    b_unit_edges = _extract_unit_pass_through_edges(base["prepared"])
    o_unit_edges = _extract_unit_pass_through_edges(other["prepared"])

    b_axes = {a["id"]: (a, h, crow) for a, h, crow in zip(base["prepared"]["numeric"]["methodAxes"], base["result"]["h"], base["prepared"]["numeric"]["c"])}
    o_axes = {a["id"]: (a, h, crow) for a, h, crow in zip(other["prepared"]["numeric"]["methodAxes"], other["result"]["h"], other["prepared"]["numeric"]["c"])}
    b_contrib = _axis_process_contributions(base["prepared"], base["result"])
    o_contrib = _axis_process_contributions(other["prepared"], other["result"])

    only_in_base = sorted(set(b_axes) - set(o_axes))
    only_in_other = sorted(set(o_axes) - set(b_axes))
    mismatches: list[dict[str, Any]] = []
    axes_out: dict[str, Any] = {}
    changed_axes = 0
    unchanged_axes = 0

    for mid in sorted(set(b_axes) & set(o_axes)):
        ba_meta, bh, bcrow = b_axes[mid]
        oa_meta, oh, ocrow = o_axes[mid]
        if ba_meta["version"] != oa_meta["version"] or ba_meta["unit"] != oa_meta["unit"]:
            mismatches.append({
                "method": mid,
                "base_version": ba_meta["version"],
                "other_version": oa_meta["version"],
                "base_unit": ba_meta["unit"],
                "other_unit": oa_meta["unit"],
            })
            continue
        bh_f, oh_f = float(bh), float(oh)
        if compute_deltas:
            delta: float | None = oh_f - bh_f
            rel: float | None = _rel_delta(bh_f, oh_f)
            changed = not _is_close(bh_f, oh_f)
            if changed:
                changed_axes += 1
            else:
                unchanged_axes += 1
            bc, oc = b_contrib.get(mid, {}), o_contrib.get(mid, {})
            proc_deltas = []
            for pid in set(bc) | set(oc):
                pd = oc.get(pid, 0.0) - bc.get(pid, 0.0)
                if not _is_close(bc.get(pid, 0.0), oc.get(pid, 0.0)):
                    proc_deltas.append({"process": pid, "base": bc.get(pid, 0.0), "other": oc.get(pid, 0.0), "delta": pd})
            proc_deltas.sort(key=lambda r: -abs(r["delta"]))
        else:
            delta = None
            rel = None
            proc_deltas = []
        name = oa_meta.get("name") or ba_meta.get("name") or (other["lcia_items"].get(mid) or {}).get("name")
        axes_out[mid] = {
            "name": name,
            "version": oa_meta["version"],
            "unit": oa_meta["unit"],
            "base": bh_f,
            "other": oh_f,
            "delta": delta,
            "rel_delta": rel,
            "base_zero": _zero_reason(bh_f, bcrow, base["result"]["g"]),
            "other_zero": _zero_reason(oh_f, ocrow, other["result"]["g"]),
            "top_process_contribution_deltas": proc_deltas[:5],
        }

    return {
        "schema": "lca-run-diff/2",
        "base": {
            "path": base["path"],
            "layout": base["layout"],
            "prepared_sha256": base["prepared_sha256"],
            "reference_flow": b_ref_flow,
            "reference_unit": b_ref_unit,
            "demand": b_demand,
        },
        "other": {
            "path": other["path"],
            "layout": other["layout"],
            "prepared_sha256": other["prepared_sha256"],
            "reference_flow": o_ref_flow,
            "reference_unit": o_ref_unit,
            "demand": o_demand,
        },
        "summary": {
            "changed_exchanges": len(ex_diffs),
            "unchanged_exchanges": unchanged_ex,
            "changed_connections": len(conn_added) + len(conn_removed),
            "changed_elementary_entries": changed_b_entries,
            "changed_elementary_flows": len(changed_b_flows),
            "changed_axes": changed_axes if compute_deltas else None,
            "unchanged_axes": unchanged_axes if compute_deltas else None,
            "root_process_identity_changed": bool(root_align and root_align.get("root_process_identity_changed")),
            "base_unit_pass_through_edges": len(b_unit_edges),
            "other_unit_pass_through_edges": len(o_unit_edges),
        },
        "model_diff": {
            "processes_added": sorted(o_pset - b_pset),
            "processes_removed": sorted(b_pset - o_pset),
            "processes_unchanged_count": len(b_pset & o_pset),
            "exchange_diffs": ex_diffs,
            "unchanged_exchange_count": unchanged_ex,
            "connection_diffs": {"added": conn_added, "removed": conn_removed},
            "elementary_matrix_diff": {
                "changed_entries": changed_b_entries,
                "changed_flows": len(changed_b_flows),
                "base_flow_count": len(base["prepared"]["numeric"]["inventoryAxes"]),
                "other_flow_count": len(other["prepared"]["numeric"]["inventoryAxes"]),
            },
            "root_alignment": root_align,
            "unit_pass_through_edges": {
                "base": b_unit_edges,
                "other": o_unit_edges,
            },
        },
        "lcia_diff": {
            "comparable": comparable,
            "incomparable_reason": incomparable_reason,
            "deltas_forced": bool(not comparable and force_delta),
            "comparability_notes": comp_notes,
            "only_in_base": only_in_base,
            "only_in_other": only_in_other,
            "unit_or_version_mismatches": mismatches,
            "axes": axes_out,
        },
    }


def _as_list(val: Any) -> list[Any]:
    if val is None:
        return []
    return val if isinstance(val, list) else [val]


def _norm_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return " ".join(val.split())
    if isinstance(val, dict):
        lang = str(val.get("@xml:lang") or "")
        txt = " ".join(str(val.get("#text") or "").split())
        return f"{lang}:{txt}" if lang else txt
    if isinstance(val, list):
        parts = sorted(_norm_text(item) for item in val)
        return " | ".join(p for p in parts if p)
    return str(val)


def _norm_source_refs(val: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(val, dict):
        if "@refObjectId" in val:
            refs.append(f"{val['@refObjectId']}@{val.get('@version') or ''}")
        else:
            for k in ("referenceToDataSource", "common:referenceToDataSource"):
                if k in val:
                    refs.extend(_norm_source_refs(val[k]))
            if not refs:
                for v in val.values():
                    if isinstance(v, (dict, list)):
                        refs.extend(_norm_source_refs(v))
    elif isinstance(val, list):
        for item in val:
            refs.extend(_norm_source_refs(item))
    return sorted(set(refs))


def _load_anchors(path: Path | None) -> dict[tuple[str, str], list[str]]:
    """Index optional evidence-anchors.json by (process_uuid_or_id, exchange_id) and (process, '')."""
    if path is None:
        return {}
    data = _read_json(path)
    items = data.get("anchors", []) if isinstance(data, dict) else data
    out: dict[tuple[str, str], set[str]] = defaultdict(set)
    for a in items:
        if not isinstance(a, dict):
            continue
        pid = str(a.get("process_uuid") or a.get("process_id") or a.get("process") or "")
        eid = str(a.get("exchange_id") or a.get("exchangeId") or "")
        tag = f"{a.get('source_relpath') or a.get('source') or ''}#{a.get('source_sha256') or ''}"
        if pid:
            out[(pid, eid)].add(tag)
    return {k: sorted(v) for k, v in out.items()}


def _load_tidas_processes(target: Path) -> dict[str, dict[str, Any]]:
    _reject_symlink(target)
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(p for p in target.iterdir() if p.suffix == ".json")
    else:
        raise ValueError(f"Missing process path: {target}")
    procs: dict[str, dict[str, Any]] = {}
    for f in files:
        _reject_symlink(f)
        if not f.is_file():
            continue
        raw = json.loads(f.read_bytes(), object_pairs_hook=_unique_pairs)
        pds = raw.get("processDataSet")
        if not isinstance(pds, dict):
            continue
        info = pds.get("processInformation", {}).get("dataSetInformation", {})
        uuid = info.get("common:UUID")
        _require(isinstance(uuid, str) and bool(uuid), f"Process missing common:UUID: {f}")
        ver = str(
            pds.get("administrativeInformation", {})
            .get("publicationAndOwnership", {})
            .get("common:dataSetVersion")
            or ""
        )
        mod_sources = _norm_source_refs(
            pds.get("modellingAndValidation", {}).get("dataSourcesTreatmentAndRepresentativeness")
        )
        ex_list = _as_list((pds.get("exchanges") or {}).get("exchange"))
        exchanges = []
        for ex in ex_list:
            fref = ex.get("referenceToFlowDataSet") or {}
            flow_key = f"{fref.get('@refObjectId') or ''}@{fref.get('@version') or ''}"
            ex_id = str(ex.get("@dataSetInternalID") or "")
            direction = str(ex.get("exchangeDirection") or "")
            mean_amt = _num_or_none(ex.get("meanAmount"))
            res_amt = _num_or_none(ex.get("resultingAmount"))
            comment = _norm_text(ex.get("generalComment"))
            unc = {
                "uncertaintyDistributionType": ex.get("uncertaintyDistributionType"),
                "relativeStandardDeviation95In": _num_or_none(ex.get("relativeStandardDeviation95In")),
            }
            ex_sources = _norm_source_refs(ex.get("referencesToDataSource"))
            exchanges.append({
                "exchange_id": ex_id,
                "flow": flow_key,
                "direction": direction,
                "mean_amount": mean_amt,
                "resulting_amount": res_amt,
                "comment": comment,
                "uncertainty": unc,
                "sources": ex_sources,
            })
        if uuid in procs:
            raise ValueError(f"Duplicate process UUID in {target}: {uuid} ({procs[uuid]['file']} and {f.name})")
        procs[uuid] = {
            "uuid": uuid,
            "version": ver,
            "file": f.name,
            "process_sources": mod_sources,
            "exchanges": exchanges,
        }
    return procs


def diff_processes(
    base_path: Path,
    other_path: Path,
    *,
    base_anchors_path: Path | None = None,
    other_anchors_path: Path | None = None,
) -> dict[str, Any]:
    """Compare TIDAS process JSON file(s) separating source-only swaps from numeric/comment edits."""
    bp = _load_tidas_processes(base_path)
    op = _load_tidas_processes(other_path)
    ba = _load_anchors(base_anchors_path)
    oa = _load_anchors(other_anchors_path)

    buckets: dict[str, list[dict[str, Any]]] = {
        "source_only_changes": [],
        "source_and_uncertainty_only_changes": [],
        "source_and_comment_changes": [],
        "amount_and_source_changes": [],
        "amount_only_changes": [],
        "comment_or_uncertainty_only_changes": [],
        "added_exchanges": [],
        "removed_exchanges": [],
    }
    ambiguous_matches: list[dict[str, Any]] = []
    unchanged_count = 0
    version_changes: list[dict[str, Any]] = []
    in_place_same_version_edits: list[dict[str, Any]] = []
    uuid_changed_pairs: list[dict[str, Any]] = []
    match_mode_counts: dict[str, int] = defaultdict(int)
    src_no_amt_comment_by_mode: dict[str, int] = defaultdict(int)
    unc_without_amt_count = 0

    def _effective_sources(proc: dict[str, Any], ex: dict[str, Any], anchors: dict[tuple[str, str], list[str]]) -> list[str]:
        combined = set(ex["sources"]) | set(proc["process_sources"])
        for key in ((proc["uuid"], ex["exchange_id"]), (proc["uuid"], "")):
            combined.update(anchors.get(key, ()))
        return sorted(combined)

    def _amt_sig(val: float | None) -> str:
        if val is None:
            return "None"
        return "0" if val == 0.0 else f"{val:.12g}"

    pairs: list[tuple[str, str, dict[str, Any], dict[str, Any], bool]] = [
        (u, u, bp[u], op[u], False) for u in sorted(set(bp) & set(op))
    ]
    only_in_base = sorted(set(bp) - set(op))
    only_in_other = sorted(set(op) - set(bp))
    if base_path.is_file() and other_path.is_file() and len(bp) == 1 and len(op) == 1 and set(bp) != set(op):
        b_u, b_p = next(iter(bp.items()))
        o_u, o_p = next(iter(op.items()))
        pairs.append((b_u, o_u, b_p, o_p, True))
        uuid_changed_pairs.append({
            "base_uuid": b_u,
            "other_uuid": o_u,
            "base_version": b_p["version"],
            "other_version": o_p["version"],
        })
        only_in_base = []
        only_in_other = []

    for b_uuid, o_uuid, bproc, oproc, uuid_changed in pairs:
        uuid = o_uuid
        if not uuid_changed and bproc["version"] != oproc["version"]:
            version_changes.append({"uuid": uuid, "base_version": bproc["version"], "other_version": oproc["version"]})

        # Stage 1: match by @dataSetInternalID ONLY when ID is unique on each side and (flow, direction) matches
        b_id_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        o_id_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for e in bproc["exchanges"]:
            if e["exchange_id"]:
                b_id_groups[e["exchange_id"]].append(e)
        for e in oproc["exchanges"]:
            if e["exchange_id"]:
                o_id_groups[e["exchange_id"]].append(e)
        paired: list[tuple[dict[str, Any], dict[str, Any], str]] = []
        used_b_obj: set[int] = set()
        used_o_obj: set[int] = set()

        for eid in sorted(set(b_id_groups) & set(o_id_groups)):
            if len(b_id_groups[eid]) != 1 or len(o_id_groups[eid]) != 1:
                continue
            be, oe = b_id_groups[eid][0], o_id_groups[eid][0]
            if be["flow"] == oe["flow"] and be["direction"] == oe["direction"]:
                paired.append((be, oe, "id_and_flow"))
                used_b_obj.add(id(be))
                used_o_obj.add(id(oe))

        # Stage 2: match remaining renumbered exchanges by unique (flow, direction),
        # then (flow, direction, resulting_amount), then (+ comment). Keep ambiguous pairs explicit.
        b_rem = [e for e in bproc["exchanges"] if id(e) not in used_b_obj]
        o_rem = [e for e in oproc["exchanges"] if id(e) not in used_o_obj]
        b_fd: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        o_fd: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for e in b_rem:
            b_fd[(e["flow"], e["direction"])].append(e)
        for e in o_rem:
            o_fd[(e["flow"], e["direction"])].append(e)

        for fk in sorted(set(b_fd) & set(o_fd)):
            bl, ol = b_fd[fk], o_fd[fk]
            if len(bl) == 1 and len(ol) == 1:
                paired.append((bl[0], ol[0], "renumbered_by_flow"))
                used_b_obj.add(id(bl[0]))
                used_o_obj.add(id(ol[0]))
                continue
            # Refine by resulting_amount
            b_amt: dict[str, list[dict[str, Any]]] = defaultdict(list)
            o_amt: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for e in bl:
                b_amt[_amt_sig(e["resulting_amount"])].append(e)
            for e in ol:
                o_amt[_amt_sig(e["resulting_amount"])].append(e)
            for ak in sorted(set(b_amt) & set(o_amt)):
                ba_l, oa_l = b_amt[ak], o_amt[ak]
                if len(ba_l) == 1 and len(oa_l) == 1:
                    paired.append((ba_l[0], oa_l[0], "renumbered_by_flow_and_amount"))
                    used_b_obj.add(id(ba_l[0]))
                    used_o_obj.add(id(oa_l[0]))
                else:
                    # Refine by comment
                    b_cm: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    o_cm: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    for e in ba_l:
                        b_cm[e["comment"]].append(e)
                    for e in oa_l:
                        o_cm[e["comment"]].append(e)
                    for ck in sorted(set(b_cm) & set(o_cm)):
                        if len(b_cm[ck]) == 1 and len(o_cm[ck]) == 1:
                            paired.append((b_cm[ck][0], o_cm[ck][0], "renumbered_by_flow_amount_and_comment"))
                            used_b_obj.add(id(b_cm[ck][0]))
                            used_o_obj.add(id(o_cm[ck][0]))
            bl_left = [e for e in bl if id(e) not in used_b_obj]
            ol_left = [e for e in ol if id(e) not in used_o_obj]
            if bl_left and ol_left:
                for e in bl_left:
                    used_b_obj.add(id(e))
                for e in ol_left:
                    used_o_obj.add(id(e))
                amb_rec = {
                    "process_uuid": uuid,
                    "flow": fk[0],
                    "direction": fk[1],
                    "base_exchanges": [
                        {"exchange_id": e["exchange_id"], "resulting_amount": e["resulting_amount"]}
                        for e in bl_left
                    ],
                    "other_exchanges": [
                        {"exchange_id": e["exchange_id"], "resulting_amount": e["resulting_amount"]}
                        for e in ol_left
                    ],
                }
                if uuid_changed:
                    amb_rec["base_process_uuid"] = b_uuid
                ambiguous_matches.append(amb_rec)

        proc_changed = False
        for be, oe, match_mode in paired:
            match_mode_counts[match_mode] += 1
            amt_changed = (
                not _is_close(be["mean_amount"], oe["mean_amount"])
                or not _is_close(be["resulting_amount"], oe["resulting_amount"])
                or be["flow"] != oe["flow"]
                or be["direction"] != oe["direction"]
            )
            bs = _effective_sources(bproc, be, ba)
            os_ = _effective_sources(oproc, oe, oa)
            src_changed = bs != os_
            comment_changed = be["comment"] != oe["comment"]
            unc_changed = be["uncertainty"] != oe["uncertainty"]
            if not (amt_changed or src_changed or comment_changed or unc_changed):
                unchanged_count += 1
                continue
            proc_changed = True
            if not amt_changed and unc_changed:
                unc_without_amt_count += 1
            rec = {
                "process_uuid": uuid,
                "base_version": bproc["version"],
                "other_version": oproc["version"],
                "base_exchange_id": be["exchange_id"],
                "other_exchange_id": oe["exchange_id"],
                "match_mode": match_mode,
                "flow": oe["flow"],
                "direction": oe["direction"],
                "base_resulting_amount": be["resulting_amount"],
                "other_resulting_amount": oe["resulting_amount"],
                "base_sources": bs,
                "other_sources": os_,
                "amount_changed": amt_changed,
                "source_changed": src_changed,
                "comment_changed": comment_changed,
                "uncertainty_changed": unc_changed,
            }
            if uuid_changed:
                rec["base_process_uuid"] = b_uuid
            if unc_changed:
                rec["base_uncertainty"] = be["uncertainty"]
                rec["other_uncertainty"] = oe["uncertainty"]
            if amt_changed and src_changed:
                buckets["amount_and_source_changes"].append(rec)
            elif amt_changed:
                buckets["amount_only_changes"].append(rec)
            elif src_changed and not comment_changed and not unc_changed:
                buckets["source_only_changes"].append(rec)
                src_no_amt_comment_by_mode[match_mode] += 1
            elif src_changed and not comment_changed and unc_changed:
                buckets["source_and_uncertainty_only_changes"].append(rec)
                src_no_amt_comment_by_mode[match_mode] += 1
            elif src_changed:
                buckets["source_and_comment_changes"].append(rec)
            else:
                buckets["comment_or_uncertainty_only_changes"].append(rec)

        for be in bproc["exchanges"]:
            if id(be) not in used_b_obj:
                proc_changed = True
                rem_rec = {
                    "process_uuid": b_uuid,
                    "version": bproc["version"],
                    "exchange_id": be["exchange_id"],
                    "flow": be["flow"],
                    "direction": be["direction"],
                    "resulting_amount": be["resulting_amount"],
                }
                if uuid_changed:
                    rem_rec["other_process_uuid"] = o_uuid
                buckets["removed_exchanges"].append(rem_rec)
        for oe in oproc["exchanges"]:
            if id(oe) not in used_o_obj:
                proc_changed = True
                buckets["added_exchanges"].append({
                    "process_uuid": uuid,
                    "version": oproc["version"],
                    "exchange_id": oe["exchange_id"],
                    "flow": oe["flow"],
                    "direction": oe["direction"],
                    "resulting_amount": oe["resulting_amount"],
                })
        if proc_changed and not uuid_changed and bproc["version"] == oproc["version"]:
            in_place_same_version_edits.append({"uuid": uuid, "version": bproc["version"]})

    src_no_amt_comment_total = (
        len(buckets["source_only_changes"])
        + len(buckets["source_and_uncertainty_only_changes"])
    )
    return {
        "schema": "lca-process-diff/2",
        "base": str(base_path),
        "other": str(other_path),
        "processes_only_in_base": only_in_base,
        "processes_only_in_other": only_in_other,
        "uuid_changed_pairs": uuid_changed_pairs,
        "version_changes": version_changes,
        "in_place_same_version_edits": in_place_same_version_edits,
        "ambiguous_matches": ambiguous_matches,
        "summary": (
            {k: len(v) for k, v in buckets.items()}
            | {
                "ambiguous_matches": len(ambiguous_matches),
                "unchanged_count": unchanged_count,
                "source_changed_without_amount_or_comment_change": src_no_amt_comment_total,
                "source_changed_without_amount_or_comment_by_match_mode": dict(sorted(src_no_amt_comment_by_mode.items())),
                "uncertainty_changed_without_amount_change": unc_without_amt_count,
                "uuid_changed_pairs": len(uuid_changed_pairs),
                "match_mode_counts": dict(sorted(match_mode_counts.items())),
            }
        ),
        "unchanged_count": unchanged_count,
        **buckets,
    }


def _esc_md(val: Any) -> str:
    return str(val or "").replace("|", "\\|").replace("\n", " ")


def _render_runs_md(diff: dict[str, Any]) -> str:
    s = diff["summary"]
    ld = diff["lcia_diff"]
    lines = [
        "# Run Diff",
        "",
        f"- Base: `{diff['base']['path']}` (`{diff['base']['layout']}`)",
        f"- Other: `{diff['other']['path']}` (`{diff['other']['layout']}`)",
        f"- Exchanges changed/unchanged: `{s['changed_exchanges']}` / `{s['unchanged_exchanges']}`",
        f"- Connections changed: `{s['changed_connections']}`",
        f"- Elementary matrix entries/flows changed: `{s['changed_elementary_entries']}` / `{s['changed_elementary_flows']}`",
        f"- LCIA axes changed/unchanged: `{s['changed_axes']}` / `{s['unchanged_axes']}`",
    ]
    if not ld["comparable"]:
        lines.append(f"- **Not directly comparable**: `{ld['incomparable_reason']}`" + (" (deltas forced)" if ld["deltas_forced"] else " (deltas omitted)"))
    elif ld["comparability_notes"]:
        lines.append(f"- Comparability notes: `{'; '.join(ld['comparability_notes'])}`")
    ra = (diff.get("model_diff") or {}).get("root_alignment")
    if ra and ra.get("root_process_identity_changed"):
        pair_note = (
            "UUID-keyed paired MC will unpair retained root exchanges unless aligned"
            if ra.get("root_uuid_changed")
            else "version-keyed paired MC should verify root version alignment"
        )
        lines.append(
            f"- **Root process identity changed**: `{ra['base_root_process']}` -> `{ra['other_root_process']}` "
            f"(root-aligned exchanges: retained={ra['retained_unchanged_count']}, changed={ra['amount_changed_count']}, "
            f"added={ra['added_count']}, removed={ra['removed_count']}; {pair_note})"
        )
    upt = ((diff.get("model_diff") or {}).get("unit_pass_through_edges") or {})
    if upt.get("base") or upt.get("other"):
        lines.append(
            f"- 1:1 unit pass-through edges (`A[i,j]==1`): base=`{len(upt.get('base') or [])}`, other=`{len(upt.get('other') or [])}` "
            "(inspect before perturbing stage handoff links in MC)"
        )
    if ld["only_in_base"]:
        lines.append(f"- Axes only in base: {', '.join(f'`{x}`' for x in ld['only_in_base'])}")
    if ld["only_in_other"]:
        lines.append(f"- Axes only in other: {', '.join(f'`{x}`' for x in ld['only_in_other'])}")
    if ld["unit_or_version_mismatches"]:
        lines.append(f"- Axis version/unit mismatches: `{len(ld['unit_or_version_mismatches'])}`")
    lines.extend([
        "",
        "| Method | Name | Unit | Base | Other | Delta | Rel |",
        "|---|---|---|---:|---:|---:|---:|",
    ])
    for mid, ax in ld["axes"].items():
        d_str = f"{ax['delta']:+.6g}" if ax["delta"] is not None else "—"
        rel = f"{ax['rel_delta']:+.2%}" if ax["rel_delta"] is not None else "—"
        lines.append(
            f"| `{mid}` | {_esc_md(ax.get('name'))} | {_esc_md(ax['unit'])} | {ax['base']:.6g} | {ax['other']:.6g} | {d_str} | {rel} |"
        )
    return "\n".join(lines) + "\n"


def _render_processes_md(diff: dict[str, Any]) -> str:
    s = diff["summary"]
    lines = [
        "# Process Diff",
        "",
        f"- Base: `{diff['base']}`",
        f"- Other: `{diff['other']}`",
        f"- Source-only changes (amount, comment, uncertainty unchanged): `{s['source_only_changes']}`",
        f"- Source + uncertainty changes (amount & comment unchanged): `{s['source_and_uncertainty_only_changes']}`",
        f"- Total source swaps without amount/comment change: `{s['source_changed_without_amount_or_comment_change']}` (`{s['source_changed_without_amount_or_comment_by_match_mode']}`)",
        f"- Source + comment changes (amount unchanged): `{s['source_and_comment_changes']}`",
        f"- Amount + source changes: `{s['amount_and_source_changes']}`",
        f"- Amount-only changes: `{s['amount_only_changes']}`",
        f"- Comment/uncertainty-only changes: `{s['comment_or_uncertainty_only_changes']}`",
        f"- Uncertainty changed without amount change: `{s['uncertainty_changed_without_amount_change']}`",
        f"- Ambiguous / added / removed / unchanged exchanges: `{s['ambiguous_matches']}` / `{s['added_exchanges']}` / `{s['removed_exchanges']}` / `{s['unchanged_count']}`",
        f"- In-place same-version edits: `{len(diff['in_place_same_version_edits'])}`",
    ]
    if diff.get("uuid_changed_pairs"):
        lines.append(
            f"- **UUID-changed single-file pair**: "
            + ", ".join(f"`{p['base_uuid']}` -> `{p['other_uuid']}`" for p in diff["uuid_changed_pairs"])
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_runs = sub.add_parser("runs", help="Compare two native or flat calculation run directories")
    p_runs.add_argument("base_dir", type=Path)
    p_runs.add_argument("other_dir", type=Path)
    p_runs.add_argument("--force-delta", action="store_true", help="Compute deltas even when reference units differ")
    p_runs.add_argument("--markdown", action="store_true")

    p_proc = sub.add_parser("processes", help="Compare TIDAS process JSON file(s)")
    p_proc.add_argument("base_path", type=Path)
    p_proc.add_argument("other_path", type=Path)
    p_proc.add_argument("--base-anchors", type=Path)
    p_proc.add_argument("--other-anchors", type=Path)
    p_proc.add_argument("--markdown", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "runs":
            out = diff_runs(args.base_dir, args.other_dir, force_delta=args.force_delta)
            if args.markdown:
                sys.stdout.write(_render_runs_md(out))
            else:
                print(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2))
        else:
            out = diff_processes(
                args.base_path,
                args.other_path,
                base_anchors_path=args.base_anchors,
                other_anchors_path=args.other_anchors,
            )
            if args.markdown:
                sys.stdout.write(_render_processes_md(out))
            else:
                print(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as ex:
        parser.error(str(ex))


if __name__ == "__main__":
    main()
