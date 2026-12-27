#!/usr/bin/env python3
"""Read-only cross-product input and shared-basis observer for M1. Stdlib only.

Extracts actual solved process activities, reference-process and shared exchanges,
supplier connections, and descriptive ratios across multiple product runs without
imposing arbitrary pass/fail ratio thresholds.
"""
from __future__ import annotations

import argparse
import json
import math
import re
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


def _safe_child(root: Path, rel: str) -> Path:
    base = root.resolve()
    target = root / rel
    _require(not target.is_symlink(), f"Symlink rejected: {target}")
    resolved = target.resolve()
    try:
        resolved.relative_to(base)
    except ValueError as ex:
        raise ValueError(f"Path escapes root: {rel}") from ex
    return target


def _ref(obj: dict[str, Any]) -> str:
    return f"{obj['id']}@{obj['version']}"


def _port_key(port: dict[str, Any]) -> str:
    return f"{port['instanceId']}/{port['exchangeId']}"


def _num(val: Any, label: str) -> float:
    _require(type(val) in (int, float) and math.isfinite(val), f"Invalid number for {label}: {val!r}")
    return float(val)


def _load_run(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    _reject_symlink(run_dir)
    _require(run_dir.is_dir(), f"Missing run directory: {run_dir}")
    out_sub = run_dir / "output"
    if out_sub.exists() or out_sub.is_symlink():
        _reject_symlink(out_sub)
    if (out_sub / "prepared.json").is_file():
        prepared_raw = _reject_symlink(out_sub / "prepared.json").read_bytes()
        result = _read_json(out_sub / "result.json")
    else:
        prepared_raw = _reject_symlink(run_dir / "prepared.json").read_bytes()
        result = _read_json(run_dir / "result.json")
    prepared = json.loads(prepared_raw, object_pairs_hook=_unique_pairs)
    _require(
        result["preparedArtifactSha256"] == sha256(prepared_raw).hexdigest()
        and result["modelHash"] == prepared["modelHash"],
        f"Prepared/result binding mismatch in {run_dir}",
    )
    return prepared, result


def _parse_scale_entry(val: Any, label: str) -> dict[str, Any]:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        f = _num(val, label)
        _require(f > 0, f"Scale value must be > 0 for {label}")
        return {"value": f, "unit": ""}
    if isinstance(val, dict):
        f = _num(val.get("value"), label)
        _require(f > 0, f"Scale value must be > 0 for {label}")
        return {"value": f, "unit": str(val.get("unit") or "")}
    raise ValueError(f"Invalid scale entry for {label}: {val!r}")


def _min_max_ratio(values: dict[str, float | None]) -> float | None:
    pos = [v for v in values.values() if v is not None and v > 0]
    if len(pos) < 2:
        return None
    return max(pos) / min(pos)


def _supplier_label(
    port_k: str,
    ex: dict[str, Any],
    ref_port_k: str,
    conn_by_consumer: dict[str, list[str]],
    cutoffs: set[str],
) -> str:
    if port_k == ref_port_k:
        return "reference"
    sups = conn_by_consumer.get(port_k)
    if sups:
        return ",".join(sorted(set(sups)))
    if port_k in cutoffs:
        return "cutoff"
    kind = str(ex.get("kind") or "")
    if "elementary" in kind.lower():
        return "elementary"
    return kind or "unlinked"


def _analyze_case(
    case_key: str,
    prepared: dict[str, Any],
    result: dict[str, Any],
    meta: dict[str, Any],
    scale: dict[str, Any] | None,
) -> dict[str, Any]:
    m, n = prepared["model"], prepared["numeric"]
    demand = _num(math.fsum(_num(y, "y") for y in n["y"]), "demand")
    _require(demand > 0, f"Demand must be > 0 for {case_key}")
    procs = {inst["id"]: _ref(inst["process"]) for inst in m["instances"]}
    ref_port = m["reference"]
    ref_inst_id = ref_port["instanceId"]
    ref_port_k = _port_key(ref_port)

    activity_per_demand: dict[str, float] = defaultdict(float)
    for view, xj in zip(n["views"], result["x"]):
        pid = procs[view["port"]["instanceId"]]
        activity_per_demand[pid] += float(xj) / demand

    conn_by_consumer: dict[str, list[str]] = defaultdict(list)
    for c in m.get("connections", []):
        ck = _port_key(c["consumer"])
        sup_pid = procs[c["supplier"]["instanceId"]]
        conn_by_consumer[ck].append(sup_pid)
    cutoff_reasons = {
        _port_key(item["port"]): str(item.get("reason") or "")
        for item in m.get("cutoffs", [])
        if isinstance(item, dict) and isinstance(item.get("port"), dict)
    }
    cutoffs = set(cutoff_reasons)

    # Build per-instance activity-per-unit-reference-exchange scaling factor:
    # In TianGong prepared.json, matrix columns and result["x"] are normalized per
    # unit of each view's reference exchange (NOT per raw dataset total).
    inst_by_id = {inst["id"]: inst for inst in m["instances"]}
    ex_by_port = {
        _port_key({"instanceId": inst["id"], "exchangeId": ex["id"]}): ex
        for inst in m["instances"]
        for ex in inst["exchanges"]
    }
    inst_factor: dict[str, float] = defaultdict(float)
    for view, xj in zip(n["views"], result["x"]):
        vport = view["port"]
        ref_ex = ex_by_port[_port_key(vport)]
        ref_amt = _num(ref_ex.get("amount"), f"reference exchange {_port_key(vport)}")
        _require(ref_amt > 0, f"Reference exchange amount must be > 0: {_port_key(vport)}")
        inst_factor[vport["instanceId"]] += (float(xj) / demand) / ref_amt

    # Keep direct reference-process exchanges and network-wide cumulative exchanges strictly separate.
    direct_acc: dict[tuple[str, str, str], dict[str, Any]] = {}
    network_acc: dict[tuple[str, str, str], dict[str, Any]] = {}
    # Also track unlinked/cutoff physical quantities (root vs full network kept strictly separate).
    direct_unlinked: list[dict[str, Any]] = []
    network_unlinked: list[dict[str, Any]] = []
    for inst_id, inst in inst_by_id.items():
        is_ref = inst_id == ref_inst_id
        factor = inst_factor.get(inst_id, 0.0)
        pid = procs[inst_id]
        for ex in inst["exchanges"]:
            pk = _port_key({"instanceId": inst_id, "exchangeId": ex["id"]})
            if pk == ref_port_k:
                continue
            fk = (_ref(ex["flow"]), str(ex["direction"]), str(ex["unit"]))
            amt = ex.get("amount")
            amt_f = float(amt) if (type(amt) in (int, float) and math.isfinite(amt)) else None
            sup = _supplier_label(pk, ex, ref_port_k, conn_by_consumer, cutoffs)
            scaled = (amt_f * factor) if amt_f is not None else None
            if sup in ("cutoff", "unlinked") or (
                pk not in conn_by_consumer
                and "elementary" not in str(ex.get("kind") or "").lower()
                and pk in cutoffs
            ):
                dir_low = str(ex["direction"]).lower()
                if abs(factor) <= 1e-18:
                    status = "zero_activity_cutoff" if pk in cutoffs else "zero_activity_unlinked"
                elif pk in cutoffs:
                    status = "missing_supplier_cutoff" if dir_low == "input" else "unlinked_output_cutoff"
                else:
                    status = "unlinked_input" if dir_low == "input" else "unlinked_output"
                u_row = {
                    "scope": "direct" if is_ref else "network",
                    "process": pid,
                    "instance_id": inst_id,
                    "exchange_id": str(ex["id"]),
                    "flow": fk[0],
                    "direction": fk[1],
                    "unit": fk[2],
                    "kind": str(ex.get("kind") or ""),
                    "status": status,
                    "active": abs(factor) > 1e-18,
                    "raw_exchange_amount": amt_f,
                    "amount_per_demand": scaled,
                    "per_scale": (scaled / scale["value"]) if (scaled is not None and scale) else None,
                    "reason": cutoff_reasons.get(pk) or None,
                }
                network_unlinked.append(u_row)
                if is_ref:
                    direct_unlinked.append(u_row)
            targets = (network_acc, direct_acc) if is_ref else (network_acc,)
            for tmap in targets:
                entry = tmap.get(fk)
                if entry is None:
                    tmap[fk] = {
                        "scaled_total": scaled if scaled is not None else 0.0,
                        "has_amount": scaled is not None,
                        "suppliers": {sup},
                    }
                else:
                    if scaled is not None:
                        entry["scaled_total"] += scaled
                        entry["has_amount"] = True
                    entry["suppliers"].add(sup)

    def _finalize_flows(acc: dict[tuple[str, str, str], dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
        rows: dict[tuple[str, str, str], dict[str, Any]] = {}
        for fk, entry in acc.items():
            val_per_demand = entry["scaled_total"] if entry["has_amount"] else None
            per_scale = (val_per_demand / scale["value"]) if (val_per_demand is not None and scale) else None
            rows[fk] = {
                "amount_per_demand": val_per_demand,
                "per_scale": per_scale,
                "suppliers": sorted(entry["suppliers"]),
            }
        return rows

    return {
        "case": case_key,
        "meta": {
            "demand": demand,
            "reference_unit": n["reference"]["unit"],
            "reference_flow": _ref(n["reference"]["flow"]),
            "product": meta.get("product"),
            "stage": meta.get("stage"),
            "scenario": meta.get("scenario"),
            "scale": scale,
        },
        "activity_per_demand": dict(activity_per_demand),
        "direct_flows": _finalize_flows(direct_acc),
        "network_flows": _finalize_flows(network_acc),
        "unlinked_direct": direct_unlinked,
        "unlinked_network": network_unlinked,
    }


def _load_evidence_registry_index(evidence_registry_path: Path | None) -> dict[str, list[str]]:
    if evidence_registry_path is None:
        return {}
    _require(
        not evidence_registry_path.is_symlink() and not evidence_registry_path.parent.is_symlink(),
        f"Unexpected symlink: {evidence_registry_path}",
    )
    doc = _read_json(evidence_registry_path)
    sources = doc.get("sources", []) if isinstance(doc, dict) else []
    _require(isinstance(sources, list), f"Invalid evidence-registry sources list: {evidence_registry_path}")
    index: dict[str, list[str]] = defaultdict(list)
    for src in sources:
        if not isinstance(src, dict):
            continue
        blob = json.dumps(src, ensure_ascii=False).lower()
        for key_field in ("id", "source_id", "sha256", "path", "relpath"):
            raw = src.get(key_field)
            if isinstance(raw, str) and raw.strip():
                norm = raw.strip().lower()
                index[norm].append(blob)
                if key_field in ("path", "relpath"):
                    stripped = norm.lstrip("./")
                    if stripped and stripped != norm:
                        index[stripped].append(blob)
    return index


def _shared_facts_crosswalk(
    shared_facts_path: Path,
    shared_processes: list[dict[str, Any]],
    *,
    all_proc_products: dict[str, list[str]] | None = None,
    evidence_registry_path: Path | None = None,
) -> dict[str, Any]:
    _require(
        not shared_facts_path.is_symlink() and not shared_facts_path.parent.is_symlink(),
        f"Unexpected symlink: {shared_facts_path}",
    )
    doc = _read_json(shared_facts_path)
    facts = doc.get("facts", []) if isinstance(doc, dict) else []
    ev_index = _load_evidence_registry_index(evidence_registry_path)

    proc_products_map: dict[str, list[str]] = (
        {pid: sorted(set(prods)) for pid, prods in all_proc_products.items()}
        if all_proc_products is not None
        else {sp["process"]: sorted(set(sp.get("products", []))) for sp in shared_processes}
    )

    def _token_hit(token: str, text: str) -> bool:
        if token not in text:
            return False
        return bool(re.search(rf"(?<![A-Za-z0-9_-]){re.escape(token)}(?![A-Za-z0-9_-])", text))

    registered = []
    all_fact_blobs: list[str] = []
    coverage_gaps: list[dict[str, Any]] = []
    pending_recheck = 0
    for f in facts:
        if not isinstance(f, dict):
            continue
        needs = f.get("needs_recheck") or {}
        pending_recheck += len(needs)
        raw_ver = f.get("version")
        fact_ver = raw_ver if isinstance(raw_ver, int) and not isinstance(raw_ver, bool) and raw_ver >= 1 else 1
        blob = json.dumps(
            {k: f.get(k) for k in ("id", "value", "unit", "source", "note")},
            ensure_ascii=False,
        ).lower()
        ev_blobs: list[str] = []
        src_val = f.get("source")
        if isinstance(src_val, str) and src_val.strip():
            ev_blobs = list(ev_index.get(src_val.strip().lower(), []))
        all_fact_blobs.append(blob)
        all_fact_blobs.extend(ev_blobs)

        matched_procs: list[str] = []
        basis_set: set[str] = set()
        for pid in sorted(proc_products_map):
            pid_base = pid.split("@", 1)[0].lower()
            pid_full = pid.lower()
            if _token_hit(pid_full, blob) or _token_hit(pid_base, blob):
                matched_procs.append(pid)
                basis_set.add("text_token")
            elif ev_blobs and any(_token_hit(pid_full, eb) or _token_hit(pid_base, eb) for eb in ev_blobs):
                matched_procs.append(pid)
                basis_set.add("evidence_registry")

        reg_prods = sorted({str(p).strip() for p in (f.get("products") or []) if str(p).strip()})
        registered.append({
            "id": f.get("id"),
            "version": fact_ver,
            "value": f.get("value"),
            "unit": f.get("unit"),
            "products": reg_prods,
            "source": f.get("source"),
            "needs_recheck": needs,
            "matched_processes": matched_procs,
        })
        if matched_procs:
            actual_prods = sorted({prod for pid in matched_procs for prod in proc_products_map.get(pid, [])})
            if actual_prods:
                in_matrix_not_reg = sorted(set(actual_prods) - set(reg_prods))
                reg_not_in_matrix = sorted(set(reg_prods) - set(actual_prods))
                if in_matrix_not_reg or reg_not_in_matrix:
                    coverage_gaps.append({
                        "fact_id": f.get("id"),
                        "fact_version": fact_ver,
                        "matched_processes": matched_procs,
                        "match_basis": (
                            "evidence_registry"
                            if basis_set == {"evidence_registry"}
                            else ("text_token+evidence_registry" if len(basis_set) > 1 else "text_token")
                        ),
                        "registered_products": reg_prods,
                        "actual_products": actual_prods,
                        "in_matrix_not_registered": in_matrix_not_reg,
                        "registered_not_in_matrix": reg_not_in_matrix,
                    })

    unregistered = []
    for sp in shared_processes:
        pid = sp["process"]
        pid_base = pid.split("@", 1)[0].lower()
        pid_full = pid.lower()
        if not any(_token_hit(pid_full, h) or _token_hit(pid_base, h) for h in all_fact_blobs):
            unregistered.append(pid)
    return {
        "path": str(shared_facts_path),
        "evidence_registry_path": str(evidence_registry_path) if evidence_registry_path is not None else None,
        "registered_facts": registered,
        "pending_recheck_count": pending_recheck,
        "unregistered_shared_processes": sorted(unregistered),
        "coverage_gaps": coverage_gaps,
    }


def _check_comparability(case_metas: dict[str, dict[str, Any]], case_keys: list[str]) -> dict[str, Any]:
    ref_units = sorted({str(case_metas[k]["reference_unit"]) for k in case_keys})
    raw_stages = [str(case_metas[k]["stage"]) if case_metas[k].get("stage") else "" for k in case_keys]
    non_empty_stages = sorted({s for s in raw_stages if s})
    demand_reasons = []
    if len(ref_units) > 1:
        demand_reasons.append(f"mixed_reference_units: {ref_units}")
    if len(non_empty_stages) > 1:
        demand_reasons.append(f"mixed_stages: {non_empty_stages}")
    elif non_empty_stages and any(not s for s in raw_stages):
        demand_reasons.append(f"missing_stage_for_some_cases: {non_empty_stages}")

    scales = [case_metas[k].get("scale") for k in case_keys]
    scale_reasons = []
    if len(non_empty_stages) > 1:
        scale_reasons.append(f"mixed_stages: {non_empty_stages}")
    elif non_empty_stages and any(not s for s in raw_stages):
        scale_reasons.append(f"missing_stage_for_some_cases: {non_empty_stages}")
    if not all(scales):
        scale_reasons.append("missing_scale_for_some_cases")
    else:
        scale_units = sorted({str(sc.get("unit") or "") for sc in scales if sc is not None})
        if len(scale_units) > 1:
            scale_reasons.append(f"mixed_scale_units: {scale_units}")

    return {
        "comparable_per_demand": not demand_reasons,
        "demand_omitted_reason": "; ".join(demand_reasons) if demand_reasons else None,
        "comparable_per_scale": not scale_reasons,
        "scale_omitted_reason": "; ".join(scale_reasons) if scale_reasons else None,
        "reference_units": ref_units,
        "stages": non_empty_stages,
    }


def analyze_cross_product(
    entries: list[dict[str, Any]],
    *,
    root: Path | None = None,
    shared_facts_path: Path | None = None,
    evidence_registry_path: Path | None = None,
    scale_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compare solved inputs, activities, and supplier links across multiple product runs."""
    analyzed: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for entry in entries:
        key = entry["directory"]
        _require(key not in seen_keys, f"Duplicate run key: {key}")
        seen_keys.add(key)
        run_dir = _safe_child(root, key) if root is not None else Path(key)
        prepared, result = _load_run(run_dir)
        scale = None
        if scale_map:
            if key in scale_map:
                scale = scale_map[key]
            elif entry.get("product") and entry["product"] in scale_map:
                scale = scale_map[entry["product"]]
        analyzed.append(_analyze_case(key, prepared, result, entry, scale))

    case_metas = {item["case"]: item["meta"] for item in analyzed}
    overall_comp = _check_comparability(case_metas, sorted(case_metas))

    proc_users: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    direct_users: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    network_users: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for item in analyzed:
        ck = item["case"]
        sc = item["meta"]["scale"]
        for pid, act in item["activity_per_demand"].items():
            proc_users[pid][ck] = {
                "activity_per_demand": act,
                "activity_per_scale": (act / sc["value"]) if sc else None,
            }
        for fk, fdata in item["direct_flows"].items():
            direct_users[fk][ck] = fdata
        for fk, fdata in item["network_flows"].items():
            network_users[fk][ck] = fdata

    all_proc_products = {
        pid: sorted({
            str(case_metas[ck]["product"])
            for ck in users
            if case_metas[ck].get("product")
        })
        for pid, users in proc_users.items()
    }
    shared_processes = []
    for pid in sorted(proc_users):
        users = proc_users[pid]
        if len(users) < 2:
            continue
        ukeys = sorted(users)
        comp = _check_comparability(case_metas, ukeys)
        apd = {ck: users[ck]["activity_per_demand"] for ck in ukeys}
        aps = {ck: users[ck]["activity_per_scale"] for ck in ukeys}
        has_scale = any(v is not None for v in aps.values())
        prods = sorted({
            str(case_metas[ck]["product"])
            for ck in ukeys
            if case_metas[ck].get("product")
        })
        shared_processes.append({
            "process": pid,
            "cases": ukeys,
            "case_count": len(ukeys),
            "products": prods,
            "product_count": len(prods),
            "activity_per_demand": apd,
            "activity_per_scale": aps if has_scale else None,
            "min_max_ratio_per_demand": _min_max_ratio(apd) if comp["comparable_per_demand"] else None,
            "ratio_omitted_reason_per_demand": comp["demand_omitted_reason"],
            "min_max_ratio_per_scale": (_min_max_ratio(aps) if (has_scale and comp["comparable_per_scale"]) else None),
            "ratio_omitted_reason_per_scale": comp["scale_omitted_reason"] if has_scale else None,
        })

    supplier_divergences = []

    def _build_shared_flows(
        scope: str,
        user_map: dict[tuple[str, str, str], dict[str, dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        rows = []
        for fk in sorted(user_map):
            users = user_map[fk]
            if len(users) < 2:
                continue
            flow_ref, direction, unit = fk
            ukeys = sorted(users)
            comp = _check_comparability(case_metas, ukeys)
            apd = {ck: users[ck]["amount_per_demand"] for ck in ukeys}
            aps = {ck: users[ck]["per_scale"] for ck in ukeys}
            sups = {ck: users[ck]["suppliers"] for ck in ukeys}
            has_scale = any(v is not None for v in aps.values())
            rows.append({
                "scope": scope,
                "flow": flow_ref,
                "direction": direction,
                "unit": unit,
                "cases": ukeys,
                "amount_per_demand": apd,
                "per_scale": aps if has_scale else None,
                "suppliers": sups,
                "min_max_ratio_per_demand": _min_max_ratio(apd) if comp["comparable_per_demand"] else None,
                "ratio_omitted_reason_per_demand": comp["demand_omitted_reason"],
                "min_max_ratio_per_scale": (_min_max_ratio(aps) if (has_scale and comp["comparable_per_scale"]) else None),
                "ratio_omitted_reason_per_scale": comp["scale_omitted_reason"] if has_scale else None,
            })
            if len({tuple(v) for v in sups.values()}) > 1:
                supplier_divergences.append({
                    "scope": scope,
                    "flow": flow_ref,
                    "direction": direction,
                    "unit": unit,
                    "suppliers": sups,
                })
        return rows

    shared_direct_flows = _build_shared_flows("direct", direct_users)
    shared_network_flows = _build_shared_flows("network", network_users)

    # Aggregate unlinked/cutoff physical quantities by (flow, direction, unit) keeping root vs full network separate.
    def _build_unlinked_summary(field: str, scope: str) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
        for item in analyzed:
            ck = item["case"]
            prod = item["meta"].get("product")
            per_case: dict[tuple[str, str, str], dict[str, Any]] = {}
            for row in item.get(field, []):
                fk = (row["flow"], row["direction"], row["unit"])
                ce = per_case.get(fk)
                amt = row["amount_per_demand"]
                if ce is None:
                    per_case[fk] = {
                        "amount_per_demand": amt if amt is not None else 0.0,
                        "has_amount": amt is not None,
                        "processes": {row["process"]},
                        "statuses": {row["status"]},
                        "active": row["active"],
                    }
                else:
                    if amt is not None:
                        ce["amount_per_demand"] += amt
                        ce["has_amount"] = True
                    ce["processes"].add(row["process"])
                    ce["statuses"].add(row["status"])
                    ce["active"] = ce["active"] or row["active"]
            for fk, ce in per_case.items():
                ge = grouped.get(fk)
                if ge is None:
                    ge = {
                        "scope": scope,
                        "flow": fk[0],
                        "direction": fk[1],
                        "unit": fk[2],
                        "cases": {},
                        "products": set(),
                        "processes": set(),
                        "statuses": set(),
                        "any_active": False,
                    }
                    grouped[fk] = ge
                ge["cases"][ck] = ce["amount_per_demand"] if ce["has_amount"] else None
                if prod:
                    ge["products"].add(str(prod))
                ge["processes"].update(ce["processes"])
                ge["statuses"].update(ce["statuses"])
                ge["any_active"] = ge["any_active"] or ce["active"]
        out_rows = []
        for fk in sorted(grouped):
            ge = grouped[fk]
            ukeys = sorted(ge["cases"])
            comp = _check_comparability(case_metas, ukeys)
            out_rows.append({
                "scope": scope,
                "flow": ge["flow"],
                "direction": ge["direction"],
                "unit": ge["unit"],
                "case_count": len(ukeys),
                "cases": ukeys,
                "products": sorted(ge["products"]),
                "processes": sorted(ge["processes"]),
                "statuses": sorted(ge["statuses"]),
                "any_active": ge["any_active"],
                "amount_per_demand": {ck: ge["cases"][ck] for ck in ukeys},
                "min_max_ratio_per_demand": _min_max_ratio(ge["cases"]) if comp["comparable_per_demand"] else None,
                "ratio_omitted_reason_per_demand": comp["demand_omitted_reason"],
            })
        return out_rows

    unlinked_exposure = {
        "note": "Direct (root-process) and network-wide unlinked/cutoff quantities are kept strictly separate and must not be summed.",
        "direct": _build_unlinked_summary("unlinked_direct", "direct"),
        "network": _build_unlinked_summary("unlinked_network", "network"),
        "by_case": {
            item["case"]: {
                "direct_count": len(item.get("unlinked_direct", [])),
                "network_count": len(item.get("unlinked_network", [])),
                "direct": item.get("unlinked_direct", []),
                "network": item.get("unlinked_network", []),
            }
            for item in analyzed
        },
    }

    out: dict[str, Any] = {
        "schema": "lca-cross-product/2",
        "comparability": overall_comp,
        "cases": case_metas,
        "shared_processes": shared_processes,
        "shared_direct_flows": shared_direct_flows,
        "shared_network_flows": shared_network_flows,
        "supplier_divergences": supplier_divergences,
        "unlinked_exposure": unlinked_exposure,
    }
    if shared_facts_path is not None:
        out["shared_facts_crosswalk"] = _shared_facts_crosswalk(
            shared_facts_path,
            shared_processes,
            all_proc_products=all_proc_products,
            evidence_registry_path=evidence_registry_path,
        )
    return out


def _render_md(data: dict[str, Any]) -> str:
    comp = data["comparability"]
    lines = [
        "# Cross-Product Input & Shared-Basis Summary",
        "",
        f"- Cases compared: `{len(data['cases'])}`",
        f"- Shared processes: `{len(data['shared_processes'])}`",
        f"- Shared direct flows (reference process): `{len(data['shared_direct_flows'])}`",
        f"- Shared network flows (cumulative): `{len(data['shared_network_flows'])}`",
        f"- Supplier divergences: `{len(data['supplier_divergences'])}`",
    ]
    if not comp["comparable_per_demand"]:
        lines.append(f"- **Per-demand ratios omitted**: `{comp['demand_omitted_reason']}`")
    if not comp["comparable_per_scale"] and any(c.get("scale") for c in data["cases"].values()):
        lines.append(f"- **Per-scale ratios omitted**: `{comp['scale_omitted_reason']}`")
    cw = data.get("shared_facts_crosswalk")
    if cw:
        lines.append(
            f"- Shared facts pending recheck: `{cw['pending_recheck_count']}`; "
            f"unregistered shared processes: `{len(cw['unregistered_shared_processes'])}`; "
            f"coverage gaps: `{len(cw.get('coverage_gaps', []))}`"
        )
        if cw.get("coverage_gaps"):
            lines.extend([
                "",
                "## Shared-Fact Coverage Gaps (advisory)",
                "",
                "| Fact | Ver | Basis | Registered | Actual (matrix) | Missing in reg | Not in matrix |",
                "|---|---:|---|---|---|---|---|",
            ])
            for g in cw["coverage_gaps"]:
                lines.append(
                    f"| `{g['fact_id']}` | v{g['fact_version']} | `{g['match_basis']}` | "
                    f"{', '.join(g['registered_products']) or '—'} | "
                    f"{', '.join(g['actual_products']) or '—'} | "
                    f"{', '.join(g['in_matrix_not_registered']) or '—'} | "
                    f"{', '.join(g['registered_not_in_matrix']) or '—'} |"
                )
    if data["shared_processes"]:
        lines.extend([
            "",
            "## Shared Processes",
            "",
            "| Process | Cases | Products | Ratio (demand) | Ratio (scale) |",
            "|---|---:|---:|---:|---:|",
        ])
        for sp in data["shared_processes"]:
            rd = f"{sp['min_max_ratio_per_demand']:.4g}" if sp["min_max_ratio_per_demand"] is not None else "—"
            rs = f"{sp['min_max_ratio_per_scale']:.4g}" if sp["min_max_ratio_per_scale"] is not None else "—"
            pcount = sp["product_count"] if sp.get("product_count") else "—"
            lines.append(f"| `{sp['process']}` | {sp['case_count']} | {pcount} | {rd} | {rs} |")
    for title, rows in (
        ("Direct Reference-Process Shared Flows", data["shared_direct_flows"]),
        ("Network-Wide Cumulative Shared Flows", data["shared_network_flows"]),
    ):
        if rows:
            lines.extend([
                "",
                f"## {title}",
                "",
                "| Flow | Dir | Unit | Ratio (demand) | Ratio (scale) | Cases |",
                "|---|---|---|---:|---:|---:|",
            ])
            for sf in rows:
                rd = f"{sf['min_max_ratio_per_demand']:.4g}" if sf["min_max_ratio_per_demand"] is not None else "—"
                rs = f"{sf['min_max_ratio_per_scale']:.4g}" if sf["min_max_ratio_per_scale"] is not None else "—"
                lines.append(f"| `{sf['flow']}` | {sf['direction']} | {sf['unit']} | {rd} | {rs} | {len(sf['cases'])} |")
    uexp = data.get("unlinked_exposure") or {}
    for title, urows in (
        ("Unlinked / Cutoff Physical Exposure (Direct Root Process)", uexp.get("direct") or []),
        ("Unlinked / Cutoff Physical Exposure (Full Network)", uexp.get("network") or []),
    ):
        if urows:
            lines.extend([
                "",
                f"## {title}",
                "",
                "| Flow | Dir | Unit | Status | Active | Cases | Sample amount/demand |",
                "|---|---|---|---|---|---:|---|",
            ])
            for ur in urows:
                sample = ", ".join(
                    f"{ck}={val:.4g}" if val is not None else f"{ck}=?"
                    for ck, val in list(ur["amount_per_demand"].items())[:3]
                )
                lines.append(
                    f"| `{ur['flow']}` | {ur['direction']} | {ur['unit']} | `{','.join(ur['statuses'])}` | "
                    f"{'yes' if ur['any_active'] else 'no'} | {ur['case_count']} | {sample} |"
                )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--shared-facts", type=Path)
    parser.add_argument("--evidence-registry", type=Path, help="Optional enterprise/evidence-registry.json for deterministic source_id/sha256 lookup")
    parser.add_argument("--scale", type=Path, help="Optional JSON mapping case/product to scale value or {value, unit}")
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args(argv)

    if bool(args.plan) != bool(args.root) or (bool(args.runs) == bool(args.plan)):
        parser.error("Provide either positional run directories OR --root PROJECT --plan PLAN")

    try:
        if args.plan:
            plan_doc = _read_json(args.plan)
            entries = plan_doc["expected_models"]
            _require(bool(entries), "Empty expected_models")
            root = args.root
        else:
            entries = [{"directory": str(p)} for p in args.runs]
            root = None
        scale_map = None
        if args.scale:
            raw_scale = _read_json(args.scale)
            _require(isinstance(raw_scale, dict), "Scale JSON must be an object")
            scale_map = {k: _parse_scale_entry(v, k) for k, v in raw_scale.items()}
        out = analyze_cross_product(
            entries,
            root=root,
            shared_facts_path=args.shared_facts,
            evidence_registry_path=args.evidence_registry,
            scale_map=scale_map,
        )
        if args.markdown:
            sys.stdout.write(_render_md(out))
        else:
            print(json.dumps(out, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as ex:
        parser.error(str(ex))


if __name__ == "__main__":
    main()
