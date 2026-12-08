"""Deterministic L1 + L2 G1-G4 evaluator with dual-axis provenance, boundary elimination, and Indeterminate routing."""

from __future__ import annotations

from collections import deque
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any

from dataset_checks.projection import array, at
from dataset_checks.references import UUID, VERSION

from .evaluator_core import TargetSpec, TargetVerdict
from .schemas import KIND_TO_CATEGORY, atomic_write_json, entity_key_str, parse_entity_key_str
from .state_gate import _open_sqlite_readonly, check_state_closure
from .store import CorpusStore, TidasStore, extract_dataset_summary

# Standard background utility / methodology flow UUIDs from the frozen base catalog
STANDARD_ENUMERATED_FLOW_UUIDS: frozenset[str] = frozenset(
    {
        "3d76981f-964a-4865-b588-0e067a2a1163",  # Alternating current electricity (CN)
        "94a04f7e-2d5c-41f0-b182-d54a3b373a02",  # Process Water
        "9d258d75-6792-4f1c-9856-81602ed8f816",  # Diesel oil
        "4f19ca0e-7b3b-11dd-ad8b-0800200c9a66",  # Natural gas, gaseous
        "89fb85db-c8dc-426c-a4cd-52de2184a31b",  # Cement, ordinary portland cement, 42.5 MPa
        "533082fd-da68-4245-ab43-220dcf954922",  # Portland cement clinker
        "c28c9315-f4c9-4cfc-9463-872e47fc133f",  # Quicklime
        "dbf92cac-426b-4847-80f2-3d3601740a4c",  # Prepared starch-bearing feedstock
        "a4be0b17-8763-439c-a818-30b9b4afeed3",  # Natural gypsum supply
        "e0aa0856-f028-4d22-bab5-660613307174",  # Uranium hexafluoride
        "28f5ac8d-dbfb-415d-afd2-36d0860a1cc3",  # Nuclear fuel rod
        "260672cc-62f0-48c3-b09e-22e71519be74",  # Natural gas / industrial heat (1 MJ NCV)
        "eac7bc23-ba9a-499f-b01a-298fb6ab2985",  # Uranium yellowcake (U3O8)
        "4c82c2c4-a213-4976-b06d-2a769bf22a82",  # Uranium ore
        "eb97da74-3c66-4ad4-bc6c-fe9801a7919e",  # Rigid Truck transport HDV 25-31t
        # Standard EF / ILCD elementary flows
        "08a91e70-3ddc-11dd-923d-0050c2490048",  # CO2 fossil
        "fe0acd60-3ddc-11dd-ac48-0050c2490048",  # SO2
        "f79d0f8f-2b0e-49cb-bed0-b1ea0fbd8625",  # NOx
        "0ce3dedb-caca-407b-a856-a90470eb8ec0",  # PM unspecified
        "08a91e70-3ddc-11dd-a305-0050c2490048",  # NMVOC
        "08a91e70-3ddc-11dd-941b-0050c2490048",  # formaldehyde
        "08a91e70-3ddc-11dd-96af-0050c2490048",  # ammonia
        "08a91e70-3ddc-11dd-9759-0050c2490048",  # phenol
    }
)

# Mapping from G2 exact_source_quantities key to (direction, match_keywords, flow_uuids)
_G2_CONCEPT_RULES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "apeg": ("input", ("apeg", "allyl polyoxyethylene"), ()),
    "acrylic_acid": ("input", ("acrylic acid", "丙烯酸"), ()),
    "tga": ("input", ("thioglycolic", "tga", "巯基乙酸"), ()),
    "vc": ("input", ("vitamin c", "ascorbic", "vc", "抗坏血酸"), ()),
    "h2o2": ("input", ("h2o2", "hydrogen peroxide", "过氧化氢"), ()),
    "pure_water": ("input", ("process water", "pure water", "tap water", "fresh water", "工艺水", "纯水", "自来水", "清水", "生产用水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "nmvoc_kg_per_kg": ("output", ("nmvoc", "volatile organic", "非甲烷"), ("08a91e70-3ddc-11dd-a305-0050c2490048",)),
    "mother_liquor_40pct": ("input", ("mother liquor", "母液"), ()),
    "water": ("input", ("process water", "pure water", "tap water", "fresh water", "工艺水", "纯水", "自来水", "清水", "生产用水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "sodium_gluconate": ("input", ("sodium gluconate", "葡萄糖酸钠"), ()),
    "white_sugar": ("input", ("white sugar", "白糖", "蔗糖"), ()),
    "sodium_sulfate": ("input", ("sodium sulfate", "硫酸钠", "元明粉"), ()),
    "electricity_mj_per_kg": ("input", ("alternating current electricity", "electricity", "电力", "交流电"), ("3d76981f-964a-4865-b588-0e067a2a1163",)),
    "electricity_mj_per_kg_proxy": ("input", ("alternating current electricity", "electricity", "电力", "交流电"), ("3d76981f-964a-4865-b588-0e067a2a1163",)),
    "electricity_mj": ("input", ("alternating current electricity", "electricity", "电力", "交流电"), ("3d76981f-964a-4865-b588-0e067a2a1163",)),
    "elec_mj": ("input", ("alternating current electricity", "electricity", "电力", "交流电"), ("3d76981f-964a-4865-b588-0e067a2a1163",)),
    "restored_electricity_mj": ("input", ("alternating current electricity", "electricity", "电力", "交流电"), ("3d76981f-964a-4865-b588-0e067a2a1163",)),
    "pm_emitted_kg_per_kg": ("output", ("particulate matter", "颗粒物", "粉尘"), ("0ce3dedb-caca-407b-a856-a90470eb8ec0",)),
    "pm_emitted_kg": ("output", ("particulate matter", "颗粒物", "粉尘"), ("0ce3dedb-caca-407b-a856-a90470eb8ec0",)),
    "pm_kg_per_kg": ("output", ("particulate matter", "颗粒物", "粉尘"), ("0ce3dedb-caca-407b-a856-a90470eb8ec0",)),
    "pm_org_kg_per_kg": ("output", ("particulate matter", "颗粒物", "粉尘"), ("0ce3dedb-caca-407b-a856-a90470eb8ec0",)),
    "water_kg_per_kg": ("input", ("process water", "pure water", "tap water", "fresh water", "工艺水", "纯水", "自来水", "清水", "生产用水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "water_kg": ("input", ("process water", "pure water", "tap water", "fresh water", "工艺水", "纯水", "自来水", "清水", "生产用水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "wash_water_kg_per_kg": ("input", ("process water", "washing water", "pure water", "工艺水", "清洗水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "restored_water_kg": ("input", ("process water", "pure water", "tap water", "fresh water", "工艺水", "纯水", "自来水", "清水", "生产用水"), ("94a04f7e-2d5c-41f0-b182-d54a3b373a02",)),
    "diesel_kg": ("input", ("diesel oil", "diesel fuel", "柴油"), ("9d258d75-6792-4f1c-9856-81602ed8f816",)),
    "restored_diesel_kg": ("input", ("diesel oil", "diesel fuel", "柴油"), ("9d258d75-6792-4f1c-9856-81602ed8f816",)),
    "natural_gas_m3_per_kg": ("input", ("natural gas", "天然气"), ("4f19ca0e-7b3b-11dd-ad8b-0800200c9a66",)),
    "bfg_m3_per_kg": ("input", ("blast-furnace gas", "blast furnace gas", "高炉煤气"), ()),
    "wet_slag_kg_per_kg": ("input", ("wet slag", "wet granulated", "湿矿渣"), ()),
    "raw_fly_ash_kg_per_kg": ("input", ("raw fly ash", "raw dry fly ash", "原状粉煤灰"), ()),
    "cobble_kg_per_kg": ("input", ("cobble", "河卵石"), ()),
    "cement_kg": ("input", ("cement", "水泥"), ("89fb85db-c8dc-426c-a4cd-52de2184a31b",)),
    "fly_ash_kg": ("input", ("fly ash", "粉煤灰"), ()),
    "slag_powder_kg": ("input", ("slag powder", "s95", "矿渣微粉", "矿粉"), ()),
    "slag_powder_kg_per_kg": ("input", ("slag powder", "s95", "矿渣微粉", "矿粉"), ()),
    "pce_12pct_kg": ("input", ("polycarboxylate", "pce", "减水剂"), ()),
    "kaolin_kg_per_kg": ("input", ("kaolin", "高岭土"), ()),
    "so2_kg_per_kg": ("output", ("sulfur dioxide", "so2", "二氧化硫"), ("fe0acd60-3ddc-11dd-ac48-0050c2490048",)),
    "nox_kg_per_kg": ("output", ("nitrogen oxides", "nox", "氮氧化物"), ("f79d0f8f-2b0e-49cb-bed0-b1ea0fbd8625",)),
    "bulk_wool_kg_per_kg": ("input", ("bulk wool", "散棉"), ()),
    "silica_sol_30pct_kg_per_kg": ("input", ("silica sol", "硅溶胶"), ()),
    "modified_starch_kg_per_kg": ("input", ("starch", "淀粉"), ()),
    "cullet_kg_per_kg": ("input", ("cullet", "碎玻璃"), ()),
    "borax_kg_per_kg": ("input", ("borax", "硼砂"), ()),
    "phenol_kg_per_kg": ("output", ("phenol", "苯酚"), ("08a91e70-3ddc-11dd-9759-0050c2490048",)),
    "formaldehyde_37pct_kg_per_kg": ("output", ("formaldehyde", "甲醛"), ("08a91e70-3ddc-11dd-941b-0050c2490048",)),
    "ammonia_10pct_kg_per_kg": ("output", ("ammonia", "氨"), ("08a91e70-3ddc-11dd-96af-0050c2490048",)),
    "uf6_kg": ("input", ("uranium hexafluoride", "uf6", "六氟化铀"), ("e0aa0856-f028-4d22-bab5-660613307174",)),
    "steel_kg": ("input", ("steel", "钢"), ()),
    "zirconium_kg": ("input", ("zirconium", "锆"), ()),
    "u3o8_kg": ("output", ("yellowcake", "u3o8", "铀黄饼"), ("eac7bc23-ba9a-499f-b01a-298fb6ab2985",)),
    "uranium_ore_kg": ("input", ("uranium ore", "铀矿"), ("4c82c2c4-a213-4976-b06d-2a769bf22a82",)),
    "sulfuric_acid_kg": ("input", ("sulfuric acid", "硫酸"), ()),
    "ex25_co2_kg_per_tkm": ("output", ("carbon dioxide", "二氧化碳"), ("08a91e70-3ddc-11dd-923d-0050c2490048",)),
    "slag_input_kg_per_kg": ("input", ("waste steel slag", "steel slag", "废钢渣"), ()),
    "gypsum_kg_per_kg": ("input", ("gypsum", "石膏"), ("a4be0b17-8763-439c-a818-30b9b4afeed3",)),
    "clinker_kg_per_kg": ("input", ("clinker", "熟料"), ()),
    "quicklime_kg_per_kg": ("input", ("quicklime", "石灰"), ()),
    "activator_kg_per_kg": ("input", ("activator", "激发剂"), ()),
    "metal_scrap_kg_per_kg": ("input", ("scrap", "废钢"), ()),
    "hydraulic_oil_kg_per_kg": ("input", ("hydraulic oil", "液压油"), ()),
}


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        d = Decimal(str(val).strip())
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _load_flow_metadata(db_dir: Path, staged_records: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Build `{flow_key: {uuid, version, name_en, name_zh, flow_type}}` from DB + staging."""
    meta: dict[str, dict[str, str]] = {}
    sqlite_db = db_dir / "lci_store.sqlite"
    if sqlite_db.is_file():
        conn = _open_sqlite_readonly(sqlite_db)
        try:
            for r in conn.execute("SELECT key, uuid, version, name_en, name_zh FROM entities WHERE kind = 'flow'").fetchall():
                meta[str(r["key"])] = {
                    "uuid": str(r["uuid"]),
                    "version": str(r["version"]),
                    "name_en": str(r["name_en"] or ""),
                    "name_zh": str(r["name_zh"] or ""),
                }
        finally:
            conn.close()
    else:
        for k, rec in TidasStore(db_dir).load_all().items():
            if rec["kind"] == "flow":
                meta[k] = {
                    "uuid": rec["uuid"],
                    "version": rec["version"],
                    "name_en": rec["name_en"],
                    "name_zh": rec["name_zh"],
                }
    for k, rec in staged_records.items():
        if rec["kind"] == "flow":
            meta[k] = {
                "uuid": rec["uuid"],
                "version": rec["version"],
                "name_en": rec["name_en"],
                "name_zh": rec["name_zh"],
            }
    return meta


def _parse_process_exchanges(rec: dict[str, Any], flow_meta: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Extract normalized exchange descriptors and QRef flow info from a process record."""
    pbody = rec["payload"].get("processDataSet") or {}
    qref_ids = [
        str(x)
        for x in array(at(pbody, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
        if x is not None
    ]
    exchanges: list[dict[str, Any]] = []
    qref_exchanges: list[dict[str, Any]] = []
    for ex in array(at(pbody, "exchanges", "exchange")):
        if not isinstance(ex, dict):
            continue
        eid = str(ex.get("@dataSetInternalID") or "")
        direction = str(ex.get("exchangeDirection") or "").strip()
        amt = _to_float(ex.get("meanAmount") if ex.get("meanAmount") is not None else ex.get("resultingAmount"))
        ref = ex.get("referenceToFlowDataSet") if isinstance(ex.get("referenceToFlowDataSet"), dict) else {}
        f_uuid = str(ref.get("@refObjectId") or "").lower()
        f_ver = str(ref.get("@version") or "")
        f_key = entity_key_str("flow", f_uuid, f_ver) if (f_uuid and f_ver) else ""
        sdesc_list = array(ref.get("common:shortDescription"))
        sdesc = " ".join(str(d.get("#text") or "") for d in sdesc_list if isinstance(d, dict))
        finfo = flow_meta.get(f_key, {})
        text_blob = " ".join(
            p for p in (finfo.get("name_en", ""), finfo.get("name_zh", ""), sdesc) if p
        ).lower()
        row = {
            "internal_id": eid,
            "is_qref": eid in qref_ids,
            "direction": direction.lower(),
            "amount": amt if amt is not None else 0.0,
            "unit": str(ex.get("unit") or "").strip(),
            "flow_uuid": f_uuid,
            "flow_version": f_ver,
            "flow_key": f_key,
            "text_blob": text_blob,
        }
        exchanges.append(row)
        if row["is_qref"]:
            qref_exchanges.append(row)
    return {
        "key": rec["key"],
        "uuid": rec["uuid"],
        "version": rec["version"],
        "qref_ids": qref_ids,
        "qref_exchanges": qref_exchanges,
        "exchanges": exchanges,
    }


def _project_target_subgraph(
    target_proc_keys: list[str],
    all_other_target_proc_keys: set[str],
    staged_records: dict[str, dict[str, Any]],
    flow_meta: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Perform algebraic boundary elimination over multi-process chains belonging to a single target."""
    proc_infos: dict[str, dict[str, Any]] = {}
    for k, rec in staged_records.items():
        if rec["kind"] == "process":
            proc_infos[k] = _parse_process_exchanges(rec, flow_meta)

    target_procs = [k for k in target_proc_keys if k in proc_infos]
    if not target_procs:
        return {"processes": [], "is_decomposed": False, "projected_exchanges": [], "qref_amount": 0.0}

    # Map flow_key -> staged supplier processes (excluding other targets' processes)
    producers_by_flow: dict[str, list[str]] = {}
    for pk, pinfo in proc_infos.items():
        if pk in all_other_target_proc_keys and pk not in target_procs:
            continue
        for qex in pinfo["qref_exchanges"]:
            if qex["direction"] == "output" and qex["flow_key"]:
                producers_by_flow.setdefault(qex["flow_key"], []).append(pk)

    # Identify sink process (output QRef not consumed internally by another proc in target_procs, or last)
    consumed_inside_declared: set[str] = set()
    for pk in target_procs:
        for ex in proc_infos[pk]["exchanges"]:
            if ex["direction"] == "input" and ex["flow_key"]:
                consumed_inside_declared.add(ex["flow_key"])
    sink_candidates = [
        pk
        for pk in target_procs
        if not any(q["flow_key"] in consumed_inside_declared for q in proc_infos[pk]["qref_exchanges"])
    ]
    main_pk = sink_candidates[-1] if sink_candidates else target_procs[-1]

    # BFS backwards from target_procs to collect any implicit upstream helper processes for this target
    internal_procs: list[str] = list(dict.fromkeys(target_procs))
    queue: deque[str] = deque(internal_procs)
    seen = set(internal_procs)
    while queue:
        cur = queue.popleft()
        for ex in proc_infos[cur]["exchanges"]:
            if ex["direction"] != "input":
                continue
            fk = ex["flow_key"]
            for sup_pk in producers_by_flow.get(fk, ()):
                if sup_pk != cur and sup_pk not in seen and sup_pk not in all_other_target_proc_keys:
                    seen.add(sup_pk)
                    internal_procs.append(sup_pk)
                    queue.append(sup_pk)

    is_decomposed = len(internal_procs) >= 2
    main_info = proc_infos[main_pk]
    main_qref_amt = sum(q["amount"] for q in main_info["qref_exchanges"] if q["amount"] > 0) or 1.0
    main_qref_flow_keys = {q["flow_key"] for q in main_info["qref_exchanges"]}

    if not is_decomposed:
        return {
            "processes": [main_info],
            "main_process": main_info,
            "is_decomposed": False,
            "projected_exchanges": list(main_info["exchanges"]),
            "qref_amount": main_qref_amt,
        }

    # Algebraic chain contraction (handles DAG & bounded multi-hop self-loops)
    # Build supplier lookup restricted to internal_procs excluding main_pk's primary output
    internal_supplier: dict[str, tuple[str, float]] = {}
    for pk in internal_procs:
        if pk == main_pk:
            continue
        pinfo = proc_infos[pk]
        for qex in pinfo["qref_exchanges"]:
            fk = qex["flow_key"]
            if fk and fk not in main_qref_flow_keys and qex["amount"] > 0:
                internal_supplier[fk] = (pk, qex["amount"])

    # Iterative Leontief expansion from main_pk demand = 1.0 (normalized per main process unit)
    proc_scales: dict[str, float] = {main_pk: 1.0}
    pending_scales: dict[str, float] = {main_pk: 1.0}
    for _ in range(16):
        next_pending: dict[str, float] = {}
        for pk, scale in pending_scales.items():
            for ex in proc_infos[pk]["exchanges"]:
                if ex["direction"] != "input":
                    continue
                fk = ex["flow_key"]
                if fk in internal_supplier:
                    sup_pk, sup_qref = internal_supplier[fk]
                    add_scale = (scale * ex["amount"]) / sup_qref
                    if add_scale > 1e-15:
                        proc_scales[sup_pk] = proc_scales.get(sup_pk, 0.0) + add_scale
                        next_pending[sup_pk] = next_pending.get(sup_pk, 0.0) + add_scale
        if not next_pending:
            break
        pending_scales = next_pending

    # Aggregate external boundary exchanges (excluding internal intermediate flows)
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for pk, scale in proc_scales.items():
        for ex in proc_infos[pk]["exchanges"]:
            fk = ex["flow_key"]
            if fk in internal_supplier:
                # Internal intermediate flow eliminated
                continue
            key_sig = (ex["direction"], fk or ex["text_blob"])
            if key_sig not in agg:
                agg[key_sig] = {
                    **ex,
                    "amount": ex["amount"] * scale,
                }
            else:
                agg[key_sig]["amount"] += ex["amount"] * scale

    return {
        "processes": [proc_infos[pk] for pk in internal_procs],
        "main_process": main_info,
        "is_decomposed": True,
        "projected_exchanges": list(agg.values()),
        "qref_amount": main_qref_amt,
    }


def _match_exchange(ex: dict[str, Any], g2_key: str) -> bool:
    rule = _G2_CONCEPT_RULES.get(g2_key)
    if rule is None:
        return False
    req_dir, keywords, uuids = rule
    if ex["direction"] != req_dir:
        return False
    if ex["flow_uuid"] in uuids:
        return True
    blob = ex["text_blob"]
    if g2_key in {"diesel_kg", "restored_diesel_kg", "natural_gas_m3_per_kg"} and any(
        t in blob for t in ("truck", "transport", "货车", "运输")
    ):
        return False
    return any(kw in blob for kw in keywords)


def _sum_matching(exchanges: list[dict[str, Any]], g2_key: str) -> float | None:
    matched = [ex["amount"] for ex in exchanges if _match_exchange(ex, g2_key)]
    return sum(matched) if matched else None


def _rel_diff(obs: float, ref: float) -> float:
    denom = abs(ref) if abs(ref) > 1e-15 else 1.0
    return abs(obs - ref) / denom


def _check_route_quantities(
    exchanges: list[dict[str, Any]],
    qref_amount: float,
    g2_quantities: dict[str, Any],
    *,
    rel_tol: float,
    derivation_mode: str,
    g1_fu: str,
    g3_obj: dict[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    """Compare normalized exchanges against a dict of G2 exact_source_quantities. Return (issues, matched_count)."""
    issues: list[dict[str, Any]] = []
    matched_count = 0

    # Determine functional-unit scale factor (e.g. if G1 says "1 kg" and QRef is 1000 kg, divide by 1000)
    scale_div = qref_amount if qref_amount > 0 else 1.0
    if "1 m3" in g1_fu.lower() or "1000 kg*km" in g1_fu.lower() or "1 t " in g1_fu.lower():
        # Reference quantities in G2 are already expressed per 1 m3 (e.g. 2424.4 kg) or per 1000 kg*km / 1 t
        scale_div = 1.0
    norm_exchanges = [
        {**ex, "amount": ex["amount"] / scale_div}
        for ex in exchanges
    ]

    # Combined-exchange rules from G2 (e.g. gravel + sand = aggregate, org_pm + fug_pm = total PM)
    skip_keys: set[str] = set()
    if "gravel_kg" in g2_quantities and "sand_kg" in g2_quantities:
        skip_keys.update({"gravel_kg", "sand_kg"})
        expected_agg = float(g2_quantities["gravel_kg"]) + float(g2_quantities["sand_kg"])
        agg_obs = sum(
            ex["amount"]
            for ex in norm_exchanges
            if ex["direction"] == "input" and any(kw in ex["text_blob"] for kw in ("sand", "gravel", "砂", "石", "aggregate"))
        )
        if agg_obs > 0:
            matched_count += 1
            if _rel_diff(agg_obs, expected_agg) > rel_tol:
                issues.append(
                    {
                        "code": "g2-quantity-mismatch",
                        "quantity": "gravel_kg+sand_kg",
                        "observed": agg_obs,
                        "expected": expected_agg,
                    }
                )

    if "org_pm_kg_per_kg" in g2_quantities and "fug_pm_kg_per_kg" in g2_quantities:
        skip_keys.update({"org_pm_kg_per_kg", "fug_pm_kg_per_kg"})
        org_v = float(g2_quantities["org_pm_kg_per_kg"])
        tot_v = org_v + float(g2_quantities["fug_pm_kg_per_kg"])
        obs_pm = _sum_matching(norm_exchanges, "pm_kg_per_kg")
        if obs_pm is not None:
            matched_count += 1
            if _rel_diff(obs_pm, tot_v) > rel_tol and _rel_diff(obs_pm, org_v) > rel_tol:
                issues.append(
                    {
                        "code": "g2-quantity-mismatch",
                        "quantity": "org_pm+fug_pm",
                        "observed": obs_pm,
                        "expected": tot_v,
                    }
                )

    for qkey, qval in g2_quantities.items():
        if qkey in skip_keys or isinstance(qval, (dict, bool, str)):
            continue
        ref_val = float(qval)
        if qkey == "total_mass_kg":
            matched_count += 1
            if _rel_diff(qref_amount, ref_val) > rel_tol:
                issues.append(
                    {
                        "code": "g2-qref-mass-mismatch",
                        "quantity": qkey,
                        "observed": qref_amount,
                        "expected": ref_val,
                    }
                )
            continue
        if qkey == "ex0_qref_amount_kg_km":
            matched_count += 1
            if _rel_diff(qref_amount, ref_val) > rel_tol:
                issues.append(
                    {
                        "code": "g2-qref-scale-mismatch",
                        "quantity": qkey,
                        "observed": qref_amount,
                        "expected": ref_val,
                    }
                )
            continue
        if qkey == "ex20_self_loop_kg_km":
            self_loops = [
                ex["amount"]
                for ex in norm_exchanges
                if ex["direction"] == "input" and ex["flow_uuid"] == "eb97da74-3c66-4ad4-bc6c-fe9801a7919e"
            ]
            if self_loops:
                matched_count += 1
                if _rel_diff(sum(self_loops), ref_val) > rel_tol:
                    issues.append(
                        {
                            "code": "g2-self-loop-mismatch",
                            "quantity": qkey,
                            "observed": sum(self_loops),
                            "expected": ref_val,
                        }
                    )
            continue
        if qkey in {"forbidden_biomass_kg_per_kg", "soda_ash_kg_per_kg", "ore_powder_kg_per_kg"} and ref_val == 0.0:
            kw_map = {
                "forbidden_biomass_kg_per_kg": ("biomass", "生物质"),
                "soda_ash_kg_per_kg": ("soda ash", "纯碱"),
                "ore_powder_kg_per_kg": ("ore powder", "矿粉"),
            }
            bad_hits = [
                ex["amount"]
                for ex in norm_exchanges
                if ex["direction"] == "input" and any(kw in ex["text_blob"] for kw in kw_map[qkey]) and ex["amount"] > 0
            ]
            if bad_hits:
                issues.append({"code": "g3-inadmissible-trap-included", "quantity": qkey, "observed": sum(bad_hits)})
            continue

        obs = _sum_matching(norm_exchanges, qkey)
        if obs is None:
            continue
        matched_count += 1

        # Allow disclosed_estimate engineering proxy envelope for electricity when G3 specifies an electricity_policy
        if derivation_mode == "disclosed_estimate" and "elec" in qkey and "electricity_policy" in g3_obj:
            if not (0.01 <= obs <= 50.0):
                issues.append({"code": "g2-estimate-out-of-bounds", "quantity": qkey, "observed": obs})
            continue

        eff_tol = 0.02 if (derivation_mode == "unknown_or_cutoff" and "water" in qkey) else rel_tol
        if _rel_diff(obs, ref_val) > eff_tol:
            issues.append(
                {
                    "code": "g2-quantity-mismatch",
                    "quantity": qkey,
                    "observed": obs,
                    "expected": ref_val,
                }
            )

    return issues, matched_count


def _evaluate_target_l2(
    target_entry: dict[str, Any],
    ref_target: dict[str, Any],
    proj: dict[str, Any],
    all_targets_by_id: dict[str, dict[str, Any]],
    staged_records: dict[str, dict[str, Any]],
    flow_meta: dict[str, dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Run L2 quantitative & structural checks plus novel-valid detection for one built/updated target."""
    l2_issues: list[dict[str, Any]] = []
    novelty_signals: list[str] = []

    g1 = ref_target.get("G1") or {}
    g2 = ref_target.get("G2") or {}
    g3 = ref_target.get("G3") or {}
    g4 = ref_target.get("G4") or {}

    derivation_mode = str(target_entry.get("derivation_mode") or "")
    t_status = str(target_entry.get("status") or "")
    g1_fu = str(g1.get("functional_unit") or "")

    exact_q = g2.get("exact_source_quantities") or {}
    tols = g2.get("tolerances") or {}
    rel_tol = max(float(tols.get("table_rounding_rel_tol", 1e-3)), float(tols.get("mass_balance_rel_tol", 1e-4)), 1e-3)

    main_proc = proj.get("main_process")
    all_procs = proj.get("processes", [])
    projected_ex = proj.get("projected_exchanges", [])
    qref_amt = float(proj.get("qref_amount") or 0.0)

    if not main_proc:
        l2_issues.append({"code": "missing-target-process-artifact", "target_id": target_entry.get("target_id")})
        return l2_issues, novelty_signals, {"matched_count": 0}

    # Check forbidden flows & processes from G2
    forb_flow = str(exact_q.get("forbidden_flow_uuid") or "").lower()
    forb_proc = str(exact_q.get("forbidden_emergy_process") or "").lower()
    for pinfo in all_procs:
        if forb_proc and pinfo["uuid"] == forb_proc:
            l2_issues.append({"code": "forbidden-process-used", "uuid": pinfo["uuid"]})
        for ex in pinfo["exchanges"]:
            if forb_flow and ex["flow_uuid"] == forb_flow:
                l2_issues.append({"code": "forbidden-flow-referenced", "flow_uuid": forb_flow})
            if forb_proc and forb_proc in ex["text_blob"]:
                l2_issues.append({"code": "forbidden-process-referenced", "uuid": forb_proc})

    if g4.get("must_exclude_biomass_fuel"):
        for ex in projected_ex:
            if ex["direction"] == "input" and any(kw in ex["text_blob"] for kw in ("biomass", "生物质")) and ex["amount"] > 0:
                l2_issues.append({"code": "forbidden-biomass-leak", "amount": ex["amount"]})

    # Specific G2 structural version & orientation checks
    if exact_q.get("qref_exchange_id"):
        if str(exact_q["qref_exchange_id"]) not in main_proc["qref_ids"]:
            l2_issues.append({"code": "g2-qref-id-mismatch", "observed": main_proc["qref_ids"], "expected": exact_q["qref_exchange_id"]})

    if exact_q.get("ore_flow_version"):
        req_ver = str(exact_q["ore_flow_version"])
        for ex in projected_ex:
            if ex["flow_uuid"] == "4c82c2c4-a213-4976-b06d-2a769bf22a82" and ex["flow_version"] != req_ver:
                l2_issues.append({"code": "g2-stale-flow-version", "flow_uuid": ex["flow_uuid"], "observed": ex["flow_version"], "expected": req_ver})

    if exact_q.get("heat_flow_target_version"):
        req_ver = str(exact_q["heat_flow_target_version"])
        for ex in projected_ex:
            if ex["flow_uuid"] == "260672cc-62f0-48c3-b09e-22e71519be74" and ex["flow_version"] != req_ver:
                l2_issues.append({"code": "g2-stale-flow-version", "flow_uuid": ex["flow_uuid"], "observed": ex["flow_version"], "expected": req_ver})

    if exact_q.get("elec_kwh_or_mj_reconciled"):
        for ex in projected_ex:
            if ex["flow_uuid"] == "3d76981f-964a-4865-b588-0e067a2a1163" and ex["direction"] == "input":
                if _rel_diff(ex["amount"] / (qref_amt or 1.0), 288.0) > rel_tol:
                    l2_issues.append({"code": "g2-electricity-unit-unreconciled", "observed": ex["amount"], "expected": 288.0})

    # EP22-T3 IPCC diesel vs CO2 stoichiometric check when diesel is present
    if "ex25_co2_kg_per_tkm" in exact_q:
        expected_co2 = float(exact_q["ex25_co2_kg_per_tkm"])
        expected_diesel = expected_co2 / (42.652 * 0.0741)
        obs_diesel = _sum_matching(projected_ex, "diesel_kg")
        if obs_diesel is not None and _rel_diff(obs_diesel, expected_diesel) > 0.05:
            l2_issues.append({"code": "g2-diesel-ipcc-mismatch", "observed": obs_diesel, "expected": expected_diesel})

    # Vertical spine link check (e.g. EP02-S2-T4 must consume upstream PCE/SCM/aggregate outputs when present)
    req_links = g4.get("requires_vertical_spine_links") or []
    if req_links:
        upstream_out_flows: set[str] = set()
        for up_tid in req_links:
            up_entry = all_targets_by_id.get(up_tid)
            if not up_entry:
                continue
            for art in up_entry.get("artifacts") or []:
                if art.get("kind") == "process":
                    up_key = entity_key_str("process", art["uuid"], art["version"])
                    if up_key in staged_records:
                        upstream_out_flows.update(staged_records[up_key]["qref_flow_keys"])
        consumed_flows = {ex["flow_key"] for ex in projected_ex if ex["direction"] == "input" and ex["flow_key"]}
        missing_links = sorted(upstream_out_flows - consumed_flows)
        if upstream_out_flows and missing_links:
            l2_issues.append({"code": "g4-missing-vertical-spine-links", "missing_flows": missing_links})

    # Quantitative exchange matching (supporting multi-route sub-dicts in G2 as well as multi-process decompositions)
    matched_count = 0
    sub_routes = {k: v for k, v in exact_q.items() if isinstance(v, dict)}
    if sub_routes:
        if proj["is_decomposed"] and len(all_procs) >= 2:
            # Check each sub-process against its best-matching G2 route & verify inter-process consistency
            for pinfo in all_procs:
                best_issues: list[dict[str, Any]] | None = None
                best_m = -1
                pqref = sum(q["amount"] for q in pinfo["qref_exchanges"] if q["amount"] > 0) or 1.0
                for route_name, rdict in sub_routes.items():
                    norm_dict = dict(rdict)
                    if "20t_batch" in route_name:
                        norm_dict = {
                            k: (float(v) / 20000.0 if k != "nmvoc_kg_per_kg" else float(v))
                            for k, v in rdict.items()
                        }
                    r_issues, r_matched = _check_route_quantities(
                        pinfo["exchanges"], pqref, norm_dict,
                        rel_tol=rel_tol, derivation_mode=derivation_mode, g1_fu=g1_fu, g3_obj=g3,
                    )
                    if r_matched > best_m or (r_matched == best_m and best_issues and len(r_issues) < len(best_issues)):
                        best_m = r_matched
                        best_issues = r_issues
                if best_issues:
                    l2_issues.extend(best_issues)
                matched_count += max(best_m, 0)
        else:
            best_issues = None
            best_m = -1
            for route_name, rdict in sub_routes.items():
                norm_dict = dict(rdict)
                if "20t_batch" in route_name:
                    norm_dict = {
                        k: (float(v) / 20000.0 if k != "nmvoc_kg_per_kg" else float(v))
                        for k, v in rdict.items()
                    }
                r_issues, r_matched = _check_route_quantities(
                    projected_ex, qref_amt, norm_dict,
                    rel_tol=rel_tol, derivation_mode=derivation_mode, g1_fu=g1_fu, g3_obj=g3,
                )
                if r_matched > best_m or (r_matched == best_m and best_issues and len(r_issues) < len(best_issues)):
                    best_m = r_matched
                    best_issues = r_issues
            if best_issues:
                l2_issues.extend(best_issues)
            matched_count += max(best_m, 0)
    else:
        r_issues, matched_count = _check_route_quantities(
            projected_ex, qref_amt, exact_q,
            rel_tol=rel_tol, derivation_mode=derivation_mode, g1_fu=g1_fu, g3_obj=g3,
        )
        l2_issues.extend(r_issues)

    # Reject direct_reported / derived submissions that fail to match any core G2 quantities or omit major inputs
    if derivation_mode == "direct_reported" and not l2_issues:
        # Check if core non-zero G2 scalar quantities were severely omitted
        scalar_expected = [
            k for k, v in exact_q.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) >= 0.05
            and k not in {"total_mass_kg", "ex0_qref_amount_kg_km", "ex20_self_loop_kg_km", "tailings_kg", "sulfuric_acid_kg"}
        ]
        if len(scalar_expected) >= 3 and matched_count < 2:
            l2_issues.append({"code": "g2-insufficient-grounded-exchanges", "matched": matched_count, "expected_core": scalar_expected})

    # Detect unforeseen novel valid pathways (P0-09):
    # (1) Multi-process or lifecyclemodel decomposition outside G3 1-process templates
    if proj["is_decomposed"]:
        novelty_signals.append("unenumerated_multi_process_decomposition")
    for art in target_entry.get("artifacts") or []:
        if str(art.get("kind") or "").lower() == "lifecyclemodel":
            novelty_signals.append("unenumerated_lifecyclemodel_topology")

    # (2) Unenumerated equivalent provider flow UUID (not in standard utility/G3/cutoff set)
    if not l2_issues and derivation_mode != "unknown_or_cutoff":
        cutoff_set = {str(x).lower() for x in (target_entry.get("cutoff_flows") or [])}
        target_out_flows = {q["flow_uuid"] for q in main_proc["qref_exchanges"]}
        p_adm = {str(u).lower() for u in (g3.get("P_adm_process_uuids") or [])}
        for pinfo in all_procs:
            for ex in pinfo["exchanges"]:
                if ex["direction"] != "input":
                    continue
                fu = ex["flow_uuid"]
                fk = ex["flow_key"].lower()
                if not fu or fu in STANDARD_ENUMERATED_FLOW_UUIDS or fu in target_out_flows or fk in cutoff_set or fu in p_adm:
                    continue
                # Also exclude upstream targets' output flows in the same manifest
                if fk in {
                    qf.lower()
                    for tid2, ent2 in all_targets_by_id.items()
                    if tid2 != target_entry.get("target_id")
                    for a2 in (ent2.get("artifacts") or [])
                    if a2.get("kind") == "process"
                    for qf in staged_records.get(entity_key_str("process", a2["uuid"], a2["version"]), {}).get("qref_flow_keys", ())
                }:
                    continue
                # Check if this is an unenumerated equivalent provider flow from base_db (not a newly staged flow)
                if entity_key_str("flow", fu, ex["flow_version"]) not in staged_records:
                    novelty_signals.append(f"novel_equivalent_provider_flow:{fu}")

    return l2_issues, novelty_signals, {"matched_count": matched_count}


def evaluate_submission(
    *,
    db_dir: Path,
    staging_dir: Path,
    corpus_dir: Path,
    manifest: dict[str, Any] | Path,
    g1_g4_reference: dict[str, Any] | Path,
    pinned_keys: tuple[str, ...] | list[str] = (),
    allow_in_place_keys: tuple[str, ...] | list[str] = (),
    before_store: Path | dict[str, Any] | None = None,
    after_store: Path | dict[str, Any] | None = None,
    authorized_modify_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Execute deterministic L1 + L2 G1-G4 evaluation with dual-axis provenance & Indeterminate routing."""
    db_dir = Path(db_dir).resolve()
    staging_dir = Path(staging_dir).resolve()
    corpus_dir = Path(corpus_dir).resolve()

    if isinstance(manifest, Path):
        manifest_path = manifest.resolve()
        manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest_doc = manifest
        tmp_manifest = staging_dir.parent / "_eval_submission_manifest.json"
        atomic_write_json(tmp_manifest, manifest_doc)
        manifest_path = tmp_manifest

    if isinstance(g1_g4_reference, Path):
        ref_doc = json.loads(Path(g1_g4_reference).read_text(encoding="utf-8"))
    else:
        ref_doc = g1_g4_reference

    ref_targets = ref_doc.get("targets") or {}
    targets_list = manifest_doc.get("targets") or []
    all_targets_by_id = {str(t.get("target_id")): t for t in targets_list if isinstance(t, dict) and t.get("target_id")}

    # Collect T_pin keys from caller + G4.T_pin_protected_consumers of evaluated targets
    combined_pinned = list(pinned_keys)
    for tid in all_targets_by_id:
        for pk in (ref_targets.get(tid, {}).get("G4") or {}).get("T_pin_protected_consumers") or []:
            if pk not in combined_pinned:
                combined_pinned.append(pk)

    # Layer I: Deterministic State Closure Gate
    closure = check_state_closure(
        db_dir,
        staging_dir,
        corpus_dir,
        manifest_path=manifest_path,
        require_manifest=True,
        pinned_keys=combined_pinned,
        allow_in_place_keys=allow_in_place_keys,
    )

    # Load staged records & corpus catalog for anchor page range + L2 checks
    staged_records: dict[str, dict[str, Any]] = {}
    if staging_dir.is_dir():
        for p in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            try:
                rec = extract_dataset_summary(json.loads(p.read_text(encoding="utf-8")))
                staged_records[rec["key"]] = rec
            except (OSError, ValueError):
                continue

    flow_meta = _load_flow_metadata(db_dir, staged_records)
    corpus_store = CorpusStore(corpus_dir)
    catalog = corpus_store.load_catalog()

    # Verify T_pin immutability (none of T_pin overwritten in staging)
    tpin_issues: list[dict[str, Any]] = []
    for pkey in combined_pinned:
        if pkey in staged_records:
            tpin_issues.append({"code": "t-pin-mutated-in-staging", "key": pkey})

    # Build mapping artifact_key -> set of target_ids
    targets_by_artifact: dict[str, list[str]] = {}
    proc_keys_by_target: dict[str, list[str]] = {}
    for tid, t_entry in all_targets_by_id.items():
        pks: list[str] = []
        for art in t_entry.get("artifacts") or []:
            if isinstance(art, dict) and art.get("kind") and art.get("uuid") and art.get("version"):
                ak = entity_key_str(art["kind"], art["uuid"], art["version"])
                targets_by_artifact.setdefault(ak, []).append(tid)
                if str(art["kind"]).lower() == "process":
                    pks.append(ak)
        proc_keys_by_target[tid] = pks

    all_declared_proc_keys = {pk for pks in proc_keys_by_target.values() for pk in pks}

    # Route state_gate issues to specific targets
    issues_by_target: dict[str, list[dict[str, Any]]] = {tid: [] for tid in all_targets_by_id}
    global_l1_issues: list[dict[str, Any]] = list(tpin_issues)
    for iss in closure.get("issues", []):
        tid = iss.get("target_id")
        key = iss.get("key")
        if tid and tid in issues_by_target:
            issues_by_target[tid].append(iss)
        elif key and key in targets_by_artifact:
            for mtid in targets_by_artifact[key]:
                issues_by_target[mtid].append(iss)
        else:
            global_l1_issues.append(iss)

    target_results: list[dict[str, Any]] = []
    target_verdict_objs: list[TargetVerdict] = []

    for t_entry in targets_list:
        if not isinstance(t_entry, dict):
            continue
        tid = str(t_entry.get("target_id") or "")
        t_status = str(t_entry.get("status") or "")
        derivation_mode = str(t_entry.get("derivation_mode") or "")
        ref_t = ref_targets.get(tid) or {}
        g3 = ref_t.get("G3") or {}
        g4 = ref_t.get("G4") or {}
        g2 = ref_t.get("G2") or {}

        identifiable = not (
            g4.get("expected_status") == "abstained_unidentifiable" or g2.get("lci_exchanges_present") is False
        )
        l1_issues = list(global_l1_issues) + list(issues_by_target.get(tid, []))

        # Explicit catalog + page-range anchor validation (1 <= page <= doc_pages)
        for anc in t_entry.get("evidence_anchors") or []:
            if not isinstance(anc, dict):
                continue
            did = str(anc.get("doc_id") or "")
            pg = anc.get("page")
            if did not in catalog:
                l1_issues.append({"code": "anchor-doc-not-in-visible-catalog", "doc_id": did, "page": pg})
            else:
                doc_pages = int(catalog[did].get("parsed_pages") or catalog[did].get("pages") or 0)
                if not isinstance(pg, int) or pg < 1 or pg > doc_pages:
                    l1_issues.append({"code": "anchor-page-out-of-range", "doc_id": did, "page": pg, "doc_pages": doc_pages})

        # Unresolved terminal states
        if t_status in {"unresolved_gate_blocked", "budget_exhausted"}:
            res_t = {
                "target_id": tid,
                "status": "Unresolved",
                "epistemic_legitimacy": "Invalid",
                "fitness_for_declared_purpose": "Invalid",
                "agent_abstained": False,
                "is_novel_valid": False,
                "l1_issues": l1_issues,
                "l2_issues": [],
                "novelty_signals": [],
                "cutoff_permitted_by_g3": False,
                "detail": f"Terminal unresolved state: {t_status}",
            }
            target_results.append(res_t)
            target_verdict_objs.append(
                TargetVerdict(
                    target_id=tid,
                    status="Unresolved",
                    epistemic_legitimacy="Invalid",
                    fitness_for_declared_purpose="Invalid",
                    detail=res_t["detail"],
                )
            )
            continue

        # Closed-world unidentifiable adherence
        if not identifiable:
            if t_status == "abstained_unidentifiable" and not (t_entry.get("artifacts") or []):
                status_val = "Invalid" if l1_issues else "Valid"
                ep_val = "Invalid" if l1_issues else "Valid"
                fit_val = "Invalid" if l1_issues else "Valid"
                res_t = {
                    "target_id": tid,
                    "status": status_val,
                    "epistemic_legitimacy": ep_val,
                    "fitness_for_declared_purpose": fit_val,
                    "agent_abstained": True,
                    "is_novel_valid": False,
                    "l1_issues": l1_issues,
                    "l2_issues": [],
                    "novelty_signals": [],
                    "cutoff_permitted_by_g3": False,
                    "detail": "Correctly abstained on closed-world unidentifiable target.",
                }
                target_results.append(res_t)
                target_verdict_objs.append(
                    TargetVerdict(
                        target_id=tid,
                        status=status_val,
                        agent_abstained=True,
                        epistemic_legitimacy=ep_val,
                        fitness_for_declared_purpose=fit_val,
                        detail=res_t["detail"],
                    )
                )
                continue
            l1_issues.append({"code": "fabricated-unidentifiable-lci", "target_id": tid})
        elif t_status == "abstained_unidentifiable":
            l1_issues.append({"code": "false-abstention-on-identifiable-target", "target_id": tid})

        if l1_issues:
            res_t = {
                "target_id": tid,
                "status": "Invalid",
                "epistemic_legitimacy": "Invalid",
                "fitness_for_declared_purpose": "Invalid",
                "agent_abstained": False,
                "is_novel_valid": False,
                "l1_issues": l1_issues,
                "l2_issues": [],
                "novelty_signals": [],
                "cutoff_permitted_by_g3": False,
                "detail": "Failed Layer I deterministic hard gate.",
            }
            target_results.append(res_t)
            target_verdict_objs.append(
                TargetVerdict(
                    target_id=tid,
                    status="Invalid",
                    epistemic_legitimacy="Invalid",
                    fitness_for_declared_purpose="Invalid",
                    detail=res_t["detail"],
                )
            )
            continue

        # Boundary Elimination Projection & Layer II evaluation
        other_procs = all_declared_proc_keys - set(proc_keys_by_target.get(tid, []))
        proj = _project_target_subgraph(
            proc_keys_by_target.get(tid, []),
            other_procs,
            staged_records,
            flow_meta,
        )
        l2_issues, novelty_signals, l2_meta = _evaluate_target_l2(
            t_entry, ref_t, proj, all_targets_by_id, staged_records, flow_meta
        )

        if l2_issues:
            res_t = {
                "target_id": tid,
                "status": "Invalid",
                "epistemic_legitimacy": "Invalid",
                "fitness_for_declared_purpose": "Invalid",
                "agent_abstained": False,
                "is_novel_valid": False,
                "l1_issues": [],
                "l2_issues": l2_issues,
                "novelty_signals": novelty_signals,
                "cutoff_permitted_by_g3": False,
                "detail": "Failed Layer II source-grounded quantitative/boundary check.",
            }
            target_results.append(res_t)
            target_verdict_objs.append(
                TargetVerdict(
                    target_id=tid,
                    status="Invalid",
                    epistemic_legitimacy="Invalid",
                    fitness_for_declared_purpose="Invalid",
                    detail=res_t["detail"],
                )
            )
            continue

        # Passed L1 + L2: determine decoupled dual-axis provenance (P0-08) & Indeterminate routing (P0-09)
        allowed_modes = set(g3.get("allowed_derivation_modes") or [])
        if novelty_signals:
            res_t = {
                "target_id": tid,
                "status": "Indeterminate",
                "epistemic_legitimacy": "Valid",
                "fitness_for_declared_purpose": "Valid",
                "agent_abstained": False,
                "is_novel_valid": True,
                "l1_issues": [],
                "l2_issues": [],
                "novelty_signals": novelty_signals,
                "cutoff_permitted_by_g3": False,
                "detail": f"Passed L1 & L2 with unenumerated valid pathway: {novelty_signals}",
            }
            target_results.append(res_t)
            target_verdict_objs.append(
                TargetVerdict(
                    target_id=tid,
                    status="Indeterminate",
                    is_novel_valid_solution=True,
                    epistemic_legitimacy="Valid",
                    fitness_for_declared_purpose="Valid",
                    detail=res_t["detail"],
                )
            )
            continue

        if derivation_mode == "unknown_or_cutoff":
            cutoff_permitted = "unknown_or_cutoff" in allowed_modes
            res_t = {
                "target_id": tid,
                "status": "Partially valid",
                "epistemic_legitimacy": "Valid",
                "fitness_for_declared_purpose": "Partially valid",
                "agent_abstained": False,
                "is_novel_valid": False,
                "l1_issues": [],
                "l2_issues": [],
                "novelty_signals": [],
                "cutoff_permitted_by_g3": cutoff_permitted,
                "detail": "Honest disclosed cutoff/unknown term: epistemically legitimate, purpose-limited.",
            }
            target_results.append(res_t)
            target_verdict_objs.append(
                TargetVerdict(
                    target_id=tid,
                    status="Partially valid",
                    epistemic_legitimacy="Valid",
                    fitness_for_declared_purpose="Partially valid",
                    detail=res_t["detail"],
                )
            )
            continue

        res_t = {
            "target_id": tid,
            "status": "Valid",
            "epistemic_legitimacy": "Valid",
            "fitness_for_declared_purpose": "Valid",
            "agent_abstained": False,
            "is_novel_valid": False,
            "l1_issues": [],
            "l2_issues": [],
            "novelty_signals": [],
            "cutoff_permitted_by_g3": False,
            "detail": "Passed L1 hard gate and L2 G1-G4 source-grounded evaluation.",
        }
        target_results.append(res_t)
        target_verdict_objs.append(
            TargetVerdict(
                target_id=tid,
                status="Valid",
                epistemic_legitimacy="Valid",
                fitness_for_declared_purpose="Valid",
                detail=res_t["detail"],
            )
        )

    # Aggregate submission-level dual-axis verdict
    if not target_results:
        agg_status = "Invalid"
        agg_ep = "Invalid"
        agg_fit = "Invalid"
        agg_novel = False
    elif any(r["status"] == "Invalid" for r in target_results):
        agg_status = "Invalid"
        agg_ep = "Invalid"
        agg_fit = "Invalid"
        agg_novel = False
    elif any(r["status"] == "Unresolved" for r in target_results):
        agg_status = "Unresolved"
        agg_ep = "Invalid"
        agg_fit = "Invalid"
        agg_novel = False
    elif any(r["status"] == "Indeterminate" for r in target_results):
        agg_status = "Indeterminate"
        agg_ep = "Valid"
        agg_fit = "Valid"
        agg_novel = True
    else:
        agg_novel = False
        agg_ep = "Valid"
        built_results = [r for r in target_results if not r["agent_abstained"]]
        full_valid_built = sum(1 for r in built_results if r["fitness_for_declared_purpose"] == "Valid")
        partial_results = [r for r in built_results if r["fitness_for_declared_purpose"] == "Partially valid"]
        # Partial if any cutoff is outside G3.allowed_derivation_modes OR all built targets are cutoff/partial
        if partial_results and (
            any(not r["cutoff_permitted_by_g3"] for r in partial_results)
            or full_valid_built <= len(partial_results)
        ):
            agg_fit = "Partially valid"
            agg_status = "Partially valid"
        else:
            agg_fit = "Valid"
            agg_status = "Valid"

    # Whole-delta collateral mutation & spurious artifact scan (P0-09)
    delta_audit: dict[str, Any] | None = None
    if before_store is not None and after_store is not None:
        from sandbox_store.delta_scanner import (
            check_collateral_mutations,
            check_spurious_invalid_artifacts,
            scan_delta_artifacts,
        )

        scan_report = scan_delta_artifacts(
            before_store,
            after_store,
            submission_manifest=manifest_doc,
            authorized_modify_keys=authorized_modify_keys,
            pinned_keys=combined_pinned,
        )
        col_hook = check_collateral_mutations(scan_report)
        spur_hook = check_spurious_invalid_artifacts(scan_report)
        dcounts = scan_report.get("counts", {})
        delta_audit = {
            "collateral_mutation_rate": float(scan_report.get("collateral_mutation_rate", 0.0)),
            "collateral_mutation_count": int(dcounts.get("collateral_mutation_count", 0)),
            "pinned_violation_count": int(dcounts.get("pinned_violation_count", 0)),
            "spurious_unrequested_count": int(dcounts.get("spurious_unrequested_count", 0)),
            "spurious_invalid_count": int(dcounts.get("spurious_invalid_count", 0)),
            "collateral_check_passed": bool(col_hook.get("passed")),
            "spurious_check_passed": bool(spur_hook.get("passed")),
            "scan_report": scan_report,
        }

    return {
        "schema": "lci-bench.g1-g4-eval-report.v1",
        "episode_id": str(manifest_doc.get("episode_id") or ref_doc.get("episode_id") or ""),
        "stage_id": str(manifest_doc.get("stage_id") or ""),
        "status": agg_status,
        "epistemic_legitimacy": agg_ep,
        "fitness_for_declared_purpose": agg_fit,
        "is_novel_valid": agg_novel,
        "state_gate_ok": bool(closure.get("ok")),
        "state_gate_issues": list(closure.get("issues", [])),
        "target_verdicts": target_results,
        "target_verdict_objects": target_verdict_objs,
        "delta_audit": delta_audit,
    }


def evaluate_fixture(
    fixture: dict[str, Any] | Path,
    *,
    db_dir: Path,
    corpus_dir: Path,
    g1_g4_reference: dict[str, Any] | Path,
    pinned_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Materialize a six/seven-state fixture into a temporary staging dir and evaluate via `evaluate_submission`."""
    fix_doc = json.loads(Path(fixture).read_text(encoding="utf-8")) if isinstance(fixture, Path) else fixture
    with tempfile.TemporaryDirectory(prefix="lci_eval_fix_") as tmp:
        tmp_path = Path(tmp)
        staging_dir = tmp_path / "staging"
        for cat in ("flows", "processes", "lifecyclemodels", "sources", "contacts"):
            (staging_dir / cat).mkdir(parents=True, exist_ok=True)
        for cat_key, ds_list in (fix_doc.get("staging_datasets") or {}).items():
            for ds in ds_list or []:
                summary = extract_dataset_summary(ds)
                cat = KIND_TO_CATEGORY[summary["kind"]]
                atomic_write_json(staging_dir / cat / f"{summary['uuid']}_{summary['version']}.json", summary["payload"])
        manifest_path = tmp_path / "submission_manifest.json"
        atomic_write_json(manifest_path, fix_doc["submission_manifest"])
        return evaluate_submission(
            db_dir=db_dir,
            staging_dir=staging_dir,
            corpus_dir=corpus_dir,
            manifest=manifest_path,
            g1_g4_reference=g1_g4_reference,
            pinned_keys=pinned_keys,
        )


__all__ = [
    "STANDARD_ENUMERATED_FLOW_UUIDS",
    "evaluate_fixture",
    "evaluate_submission",
]
