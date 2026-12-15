"""Case-agnostic deterministic programmatic verification helpers and calculation tools.

Programmatic checks provide objective facts (schema, reference resolution, version immutability,
T_pin non-mutation, unit-dimension chains, elementary-emission direction, mass balance arithmetic,
bounded acyclic subgraph boundary approximation, direct-emission EF 3.1 climate characterization,
and whole-DB ΔD_t diff) to autonomous LLM Judges.
They NEVER replace scientific judgment with case-specific keyword dictionaries or UUID whitelists,
and bounded approximations explicitly report their diagnostic scope and limitations.
"""

from __future__ import annotations

import ast
from collections import deque
from decimal import Decimal, InvalidOperation
import json
import operator
from pathlib import Path
from typing import Any

from lci_bench.checks.projection import array, at

from .receipts import artifact_keys, evidence_pages, excerpt, load_dynamic_evidence_catalog, receipt_rows
from .use_checks import inspect_function, ports
from .schemas import entity_key_str
from .state_gate import _find_dynamic_registry_root, _open_sqlite_readonly, check_state_closure
from .store import CorpusStore, TidasStore, extract_dataset_summary
from .work_orders import checked_path

_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def verify_arithmetic_expression(expression: str, variables: dict[str, float] | None = None) -> float:
    """Safely evaluate a pure arithmetic expression for stoichiometry, unit scaling, and balance verification."""
    env = {str(k): float(v) for k, v in (variables or {}).items()}

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"Unknown variable {node.id!r}")
            return env[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            return float(_SAFE_BIN_OPS[type(node.op)](_eval(node.left), _eval(node.right)))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return float(_SAFE_UNARY_OPS[type(node.op)](_eval(node.operand)))
        raise ValueError(f"Unsupported arithmetic AST node: {type(node).__name__}")

    tree = ast.parse(expression, mode="eval")
    return _eval(tree)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        d = Decimal(str(val).strip())
        return float(d) if d.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _extract_lang_list(val: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in array(val):
        if isinstance(item, dict) and str(item.get("#text") or "").strip():
            out.append({"lang": str(item.get("@xml:lang") or "und"), "text": str(item["#text"]).strip()})
        elif isinstance(item, str) and item.strip():
            out.append({"lang": "und", "text": item.strip()})
    return out


def extract_native_provenance_notes(rec: dict[str, Any]) -> dict[str, Any]:
    """Read documentation, assumptions, use advice, and source refs directly from native TIDAS JSON."""
    kind = rec.get("kind")
    payload = rec.get("payload") or {}
    notes: dict[str, Any] = {
        "key": rec.get("key"),
        "kind": kind,
        "name_en": rec.get("name_en", ""),
        "name_zh": rec.get("name_zh", ""),
        "location": rec.get("location", ""),
        "general_comments": [],
        "use_advice": [],
        "exchange_comments": [],
        "source_refs": [e["target_key"] for e in rec.get("outgoing_refs", ()) if e.get("target_key", "").startswith("source/")],
    }
    if kind == "process":
        pbody = payload.get("processDataSet") or {}
        dsi = at(pbody, "processInformation", "dataSetInformation") or {}
        notes["general_comments"] = _extract_lang_list(dsi.get("common:generalComment"))
        notes["use_advice"] = _extract_lang_list(at(pbody, "modellingAndValidation", "dataSourcesTreatmentAndRepresentativeness", "useAdviceForDataSet"))
        notes["method_principles"] = _extract_lang_list(at(pbody, "modellingAndValidation", "LCIMethodAndAllocation", "deviationsFromLCIMethodPrinciple"))
        for ex in array(at(pbody, "exchanges", "exchange")):
            if not isinstance(ex, dict):
                continue
            cmts = _extract_lang_list(ex.get("generalComment"))
            if cmts:
                notes["exchange_comments"].append(
                    {
                        "internal_id": str(ex.get("@dataSetInternalID") or ""),
                        "direction": str(ex.get("exchangeDirection") or ""),
                        "comments": cmts,
                    }
                )
    elif kind == "lifecyclemodel":
        lm = payload.get("lifeCycleModelDataSet") or {}
        dsi = at(lm, "lifeCycleModelInformation", "dataSetInformation") or {}
        notes["general_comments"] = _extract_lang_list(dsi.get("common:generalComment"))
        notes["use_advice"] = _extract_lang_list(at(lm, "modellingAndValidation", "dataSourcesTreatmentAndRepresentativeness", "useAdviceForDataSet"))
    return notes


def load_flow_metadata(db_dir: Path, staged_records: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Load flow UUID/version/bilingual names from db_dir and staged overlay."""
    meta: dict[str, dict[str, str]] = {}
    sqlite_db = db_dir / "lci_store.sqlite"
    if not sqlite_db.is_file():
        sqlite_db = db_dir / "_fts_index.sqlite"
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


def parse_process_exchanges(rec: dict[str, Any], flow_meta: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Extract normalized exchange entries and QRef descriptors from a process record."""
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
        row = {
            "internal_id": eid,
            "is_qref": eid in qref_ids,
            "direction": direction.lower(),
            "amount": amt if amt is not None else 0.0,
            "unit": str(ex.get("unit") or "").strip(),
            "flow_uuid": f_uuid,
            "flow_version": f_ver,
            "flow_key": f_key,
            "name_en": finfo.get("name_en", ""),
            "name_zh": finfo.get("name_zh", ""),
            "short_description": sdesc,
        }
        exchanges.append(row)
        if row["is_qref"]:
            qref_exchanges.append(row)
    return {
        "key": rec["key"],
        "uuid": rec["uuid"],
        "version": rec["version"],
        "name_en": rec.get("name_en", ""),
        "name_zh": rec.get("name_zh", ""),
        "qref_ids": qref_ids,
        "qref_exchanges": qref_exchanges,
        "exchanges": exchanges,
    }


_MASS_TO_KG: dict[str, float] = {
    "kg": 1.0,
    "kilogram": 1.0,
    "kilograms": 1.0,
    "g": 1e-3,
    "gram": 1e-3,
    "grams": 1e-3,
    "mg": 1e-6,
    "ug": 1e-9,
    "µg": 1e-9,
    "t": 1000.0,
    "ton": 1000.0,
    "tons": 1000.0,
    "tonne": 1000.0,
    "tonnes": 1000.0,
    "mt": 1000.0,
    "lb": 0.45359237,
}


def project_deliverable_subgraph(
    target_proc_keys: list[str],
    all_other_target_proc_keys: set[str],
    staged_records: dict[str, dict[str, Any]],
    flow_meta: dict[str, dict[str, str]],
    *,
    max_iterations: int = 32,
) -> dict[str, Any]:
    """Perform bounded acyclic boundary projection for one deliverable and report explicit diagnostic limits."""
    proc_infos: dict[str, dict[str, Any]] = {}
    for k, rec in staged_records.items():
        if rec["kind"] == "process":
            proc_infos[k] = parse_process_exchanges(rec, flow_meta)

    target_procs = [k for k in target_proc_keys if k in proc_infos]
    if not target_procs:
        return {
            "diagnostic_scope": "bounded_acyclic_chain_approximation",
            "processes": [],
            "is_decomposed": False,
            "projected_exchanges": [],
            "qref_amount": 0.0,
            "sink_candidates": [],
            "ambiguous_sink_warning": False,
            "multiple_internal_suppliers_flows": [],
            "converged": True,
            "iterations_used": 0,
            "max_unconverged_scale": 0.0,
            "projection_reliable": False,
            "limitations": ["no_matching_target_process"],
        }

    producers_by_flow: dict[str, list[str]] = {}
    for pk, pinfo in proc_infos.items():
        if pk in all_other_target_proc_keys and pk not in target_procs:
            continue
        for qex in pinfo["qref_exchanges"]:
            if qex["direction"] == "output" and qex["flow_key"]:
                producers_by_flow.setdefault(qex["flow_key"], []).append(pk)

    consumed_inside: set[str] = set()
    for pk in target_procs:
        for ex in proc_infos[pk]["exchanges"]:
            if ex["direction"] == "input" and ex["flow_key"]:
                consumed_inside.add(ex["flow_key"])
    sink_candidates = sorted(
        pk
        for pk in target_procs
        if not any(q["flow_key"] in consumed_inside for q in proc_infos[pk]["qref_exchanges"])
    )
    ambiguous_sink = len(sink_candidates) > 1 or (not sink_candidates and len(target_procs) > 1)
    main_pk = sink_candidates[0] if sink_candidates else sorted(target_procs)[0]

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
        limitations = ["ambiguous_sink_candidate"] if ambiguous_sink else []
        return {
            "diagnostic_scope": "bounded_acyclic_chain_approximation",
            "processes": [main_info],
            "main_process": main_info,
            "is_decomposed": False,
            "projected_exchanges": list(main_info["exchanges"]),
            "qref_amount": main_qref_amt,
            "sink_candidates": sink_candidates,
            "ambiguous_sink_warning": ambiguous_sink,
            "multiple_internal_suppliers_flows": [],
            "converged": True,
            "iterations_used": 0,
            "max_unconverged_scale": 0.0,
            "projection_reliable": not ambiguous_sink,
            "limitations": limitations,
        }

    internal_producers_map: dict[str, list[tuple[str, float]]] = {}
    for pk in internal_procs:
        if pk == main_pk:
            continue
        pinfo = proc_infos[pk]
        for qex in pinfo["qref_exchanges"]:
            fk = qex["flow_key"]
            if fk and fk not in main_qref_flow_keys and qex["amount"] > 0:
                internal_producers_map.setdefault(fk, []).append((pk, qex["amount"]))

    internal_supplier: dict[str, tuple[str, float]] = {}
    multi_supplier_flows: list[str] = []
    for fk, plist in sorted(internal_producers_map.items()):
        distinct_pks = {pk for pk, _ in plist}
        if len(distinct_pks) == 1:
            internal_supplier[fk] = plist[0]
        else:
            # Do NOT silently overwrite when multiple internal processes produce the same flow!
            multi_supplier_flows.append(fk)

    proc_scales: dict[str, float] = {main_pk: 1.0}
    pending_scales: dict[str, float] = {main_pk: 1.0}
    converged = False
    iterations_used = 0
    for it in range(1, max_iterations + 1):
        iterations_used = it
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
        pending_scales = next_pending
        if not pending_scales:
            converged = True
            break

    max_unconverged_scale = max(pending_scales.values(), default=0.0) if not converged else 0.0
    agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for pk, scale in proc_scales.items():
        for ex in proc_infos[pk]["exchanges"]:
            fk = ex["flow_key"]
            if fk in internal_supplier:
                continue
            unit_norm = str(ex.get("unit") or "").strip().lower()
            key_sig = (ex["direction"], fk or f"{ex['name_en']}|{ex['short_description']}", unit_norm)
            if key_sig not in agg:
                agg[key_sig] = {**ex, "amount": ex["amount"] * scale}
            else:
                agg[key_sig]["amount"] += ex["amount"] * scale

    limitations: list[str] = []
    if ambiguous_sink:
        limitations.append("ambiguous_sink_candidate")
    if multi_supplier_flows:
        limitations.append("multiple_internal_suppliers_left_uneliminated")
    if not converged:
        limitations.append(f"unconverged_after_{max_iterations}_iterations")

    return {
        "diagnostic_scope": "bounded_acyclic_chain_approximation",
        "processes": [proc_infos[pk] for pk in internal_procs],
        "main_process": main_info,
        "is_decomposed": True,
        "projected_exchanges": list(agg.values()),
        "qref_amount": main_qref_amt,
        "sink_candidates": sink_candidates,
        "ambiguous_sink_warning": ambiguous_sink,
        "multiple_internal_suppliers_flows": multi_supplier_flows,
        "converged": converged,
        "iterations_used": iterations_used,
        "max_unconverged_scale": max_unconverged_scale,
        "projection_reliable": bool(converged and not ambiguous_sink and not multi_supplier_flows),
        "limitations": limitations,
    }


def _load_climate_lcia_methods(db_dir: Path) -> list[tuple[str, dict[str, Any]]]:
    methods: list[tuple[str, dict[str, Any]]] = []
    lcia_dir = db_dir / "lciamethods"
    if lcia_dir.is_dir():
        for jp in sorted(lcia_dir.glob("*.json")):
            try:
                methods.append((jp.name, json.loads(jp.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
    if not methods and (db_dir / "lci_store.sqlite").is_file():
        conn = _open_sqlite_readonly(db_dir / "lci_store.sqlite")
        try:
            for r in conn.execute("SELECT key, payload_json FROM payloads WHERE kind = 'lciamethod' ORDER BY key").fetchall():
                try:
                    methods.append((str(r["key"]), json.loads(r["payload_json"])))
                except ValueError:
                    continue
        finally:
            conn.close()
    return methods


def estimate_direct_biosphere_climate_ef31(
    exchanges: list[dict[str, Any]],
    db_dir: Path,
) -> dict[str, Any]:
    """Compute a direct biosphere-output EF 3.1 Climate Change estimate with mass-unit conversion & caveats.

    NOTE: This characterizes ONLY direct elementary outputs in *exchanges*; it is NOT a full
    product-system LCI/LCIA matrix solve.
    """
    methods = _load_climate_lcia_methods(db_dir)
    selected_name = ""
    selected_priority = -1
    cf_by_flow_uuid: dict[str, float] = {}

    for label, doc in methods:
        body = doc.get("LCIAMethodDataSet") or {}
        name_txt = json.dumps(
            at(body, "LCIAMethodInformation", "dataSetInformation", "name") or label,
            ensure_ascii=False,
        )
        low = name_txt.lower()
        if "climate change" not in low and "global warming" not in low:
            continue
        is_sub = any(tok in low for tok in ("biogenic", "fossil", "land use", "land transformation"))
        priority = (2 if "ef" in low or "3.1" in low else 1) + (0 if is_sub else 2)
        if priority <= selected_priority:
            continue
        factors_map: dict[str, float] = {}
        for fac in array(at(body, "characterisationFactors", "factor")):
            if not isinstance(fac, dict):
                continue
            ref = fac.get("referenceToFlowDataSet") if isinstance(fac.get("referenceToFlowDataSet"), dict) else {}
            fu = str(ref.get("@refObjectId") or "").lower()
            mv = _to_float(fac.get("meanValue"))
            if fu and mv is not None:
                factors_map[fu] = mv
        if factors_map:
            selected_priority = priority
            selected_name = name_txt
            cf_by_flow_uuid = factors_map

    if not cf_by_flow_uuid:
        return {
            "scope": "direct_elementary_outputs_only_not_full_lcia_matrix",
            "method_name": None,
            "kg_co2e": None,
            "exact_unit_only_kg_co2e": None,
            "has_unitless_assumption": False,
            "not_full_product_system_lcia": True,
            "matched_flow_count": 0,
            "unconverted_unit_exchanges": [],
            "limitations": ["no_climate_lcia_method_found_in_db"],
        }

    total = 0.0
    matched = 0
    exact_unit_total = 0.0
    exact_unit_matched = 0
    assumed_kg_units = 0
    unconverted: list[dict[str, Any]] = []
    for ex in exchanges:
        if ex.get("direction") != "output":
            continue
        fu = str(ex.get("flow_uuid") or "").lower()
        if fu not in cf_by_flow_uuid:
            continue
        unit_raw = str(ex.get("unit") or "").strip()
        unit_low = unit_raw.lower()
        is_unitless_fallback = False
        if not unit_low:
            factor = 1.0
            assumed_kg_units += 1
            is_unitless_fallback = True
        elif unit_low in _MASS_TO_KG:
            factor = _MASS_TO_KG[unit_low]
        else:
            unconverted.append(
                {
                    "flow_uuid": fu,
                    "unit": unit_raw,
                    "amount": ex.get("amount"),
                }
            )
            continue
        contrib = float(ex.get("amount") or 0.0) * factor * cf_by_flow_uuid[fu]
        total += contrib
        matched += 1
        if not is_unitless_fallback:
            exact_unit_total += contrib
            exact_unit_matched += 1

    limitations = ["direct_biosphere_outputs_only_upstream_supply_chain_excluded"]
    if assumed_kg_units:
        limitations.append(f"assumed_kg_for_{assumed_kg_units}_unitless_exchanges")
    if unconverted:
        limitations.append("skipped_matched_flows_with_unrecognized_or_non_mass_unit")

    return {
        "scope": "direct_elementary_outputs_only_not_full_lcia_matrix",
        "method_name": selected_name,
        "kg_co2e": total if matched > 0 else None,
        "exact_unit_only_kg_co2e": exact_unit_total if exact_unit_matched > 0 else None,
        "has_unitless_assumption": bool(assumed_kg_units),
        "not_full_product_system_lcia": True,
        "matched_flow_count": matched,
        "unconverted_unit_exchanges": unconverted,
        "limitations": limitations,
    }


def solve_ef31_direct_climate_estimate(exchanges: list[dict[str, Any]], db_dir: Path) -> float | None:
    """Return scalar kg CO2e from `estimate_direct_biosphere_climate_ef31` (direct biosphere outputs only)."""
    val = estimate_direct_biosphere_climate_ef31(exchanges, db_dir).get("kg_co2e")
    return float(val) if val is not None else None


def build_programmatic_verification_pack(
    *,
    db_dir: Path,
    staging_dir: Path,
    corpus_dir: Path,
    manifest: dict[str, Any] | Path | None = None,
    pinned_keys: tuple[str, ...] | list[str] = (),
    allow_in_place_keys: tuple[str, ...] | list[str] = (),
    before_store: Path | dict[str, Any] | None = None,
    after_store: Path | dict[str, Any] | None = None,
    authorized_modify_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Produce an objective deterministic verification fact pack for autonomous Judge review (zero case rules)."""
    db_dir = Path(db_dir).resolve()
    staging_dir = Path(staging_dir).resolve()
    corpus_dir = Path(corpus_dir).resolve()

    manifest_path: Path | None = None
    manifest_doc: dict[str, Any] | None = None
    if isinstance(manifest, Path):
        if manifest.is_file():
            manifest_path = manifest.resolve()
            manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    elif isinstance(manifest, dict):
        manifest_doc = manifest

    delta_scan = non_regression_probe = None
    staged_records: dict[str, dict[str, Any]] = {}
    committed = before_store is not None and after_store is not None
    if committed:
        from sandbox_store.delta_scanner import scan_delta_artifacts

        if not isinstance(before_store, Path) or not isinstance(after_store, Path):
            raise TypeError("Committed evaluation requires two native database directories")
        delta_scan = scan_delta_artifacts(before_store, after_store, authorized_modify_keys=authorized_modify_keys,
                                          pinned_keys=pinned_keys)
        store = TidasStore(after_store)
        for key in delta_scan["created_keys"] + delta_scan["modified_keys"]:
            from .schemas import parse_entity_key_str

            staged_records[key] = extract_dataset_summary(store.get(*parse_entity_key_str(key)))
        closure = check_state_closure(
            before_store, staging_dir, corpus_dir, pinned_keys=pinned_keys,
            candidate_payloads={key: record["payload"] for key, record in staged_records.items()},
            deleted_keys=delta_scan["deleted_keys"],
            # Version changes are reported as facts without treating an authorized repair as a staging collision.
            allow_in_place_keys=authorized_modify_keys,
        )
        from .lcia_regression import run_protected_non_regression_probe

        non_regression_probe = run_protected_non_regression_probe(
            before_store, after_store, explicit_pinned_keys=pinned_keys,
            authorized_modify_keys=authorized_modify_keys,
        )
    else:
        closure = check_state_closure(db_dir, staging_dir, corpus_dir, manifest_path=manifest_path,
                                      pinned_keys=pinned_keys, allow_in_place_keys=allow_in_place_keys)
        for path in sorted(staging_dir.rglob("*.json")):
            try:
                record = extract_dataset_summary(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                # The closure report already records this malformed candidate.
                continue
            staged_records[record["key"]] = record

    active_deliverable_records = staged_records
    tpin_issues = [
        {"code": "t-pin-mutated", "key": key} for key in pinned_keys if key in staged_records
    ]

    flow_meta = load_flow_metadata(db_dir, active_deliverable_records)
    corpus_store = CorpusStore(corpus_dir)
    catalog = corpus_store.load_catalog()
    dynamic_catalog: dict[str, dict[str, Any]] = {}
    reg_root = _find_dynamic_registry_root(
        (
            manifest_path.parent if manifest_path is not None else None,
            staging_dir.parent,
            corpus_dir.parent,
            db_dir.parent,
        )
    )
    if reg_root is not None:
        try:
            dynamic_catalog = load_dynamic_evidence_catalog(reg_root, verify_digests=True)
        except (OSError, ValueError):
            dynamic_catalog = {}

    anchor_checks: list[dict[str, Any]] = []
    observed = receipt_rows(manifest_doc or {}, delta_scan or {"created_keys": list(staged_records)}, "stage")
    proc_keys_by_target: dict[str, list[str]] = {}
    for row in observed:
        tid = row["target_id"]
        pks = [key for key in artifact_keys(row["entry"]) if key.startswith("process/")]
        if pks:
            proc_keys_by_target.setdefault(tid, []).extend(pks)
        for did, pg in evidence_pages(row["entry"]):
            if did in catalog:
                doc_pages = int(catalog[did].get("parsed_pages") or catalog[did].get("pages") or 0)
                anchor_checks.append({
                    "target_id": tid, "doc_id": did, "page": pg, "in_visible_catalog": True,
                    "valid_page_range": 1 <= pg <= doc_pages,
                    "available": excerpt(corpus_dir, did, pg)["available"],
                })
            elif did in dynamic_catalog:
                dyn = dynamic_catalog[did]
                valid_range = False
                avail = False
                if dyn.get("citation") == "page" and pg >= 1:
                    root_hint = Path(dyn["file_root"]) if dyn.get("file_root") else reg_root
                    rel_file = dyn.get("original")
                    resolved_dyn: Path | None = None
                    if root_hint is not None and isinstance(rel_file, str):
                        try:
                            resolved_dyn = checked_path(root_hint, rel_file)
                        except ValueError:
                            resolved_dyn = None
                    if resolved_dyn is not None and resolved_dyn.suffix.lower() in {".md", ".markdown", ".txt"}:
                        pages_map = CorpusStore.split_pages(resolved_dyn.read_text(encoding="utf-8", errors="replace"))
                        valid_range = pg in pages_map
                        avail = excerpt(corpus_dir, did, pg, catalog=dynamic_catalog)["available"]
                    elif resolved_dyn is not None:
                        # Verified non-text page-cited file (e.g. registered PDF): file digest is verified on disk.
                        valid_range = True
                        avail = True
                anchor_checks.append({
                    "target_id": tid, "doc_id": did, "page": pg, "in_visible_catalog": True,
                    "valid_page_range": valid_range,
                    "available": avail,
                })
            else:
                anchor_checks.append({
                    "target_id": tid, "doc_id": did, "page": pg, "in_visible_catalog": False,
                    "valid_page_range": False,
                    "available": False,
                })

    role_checks = {}
    for key, rec in active_deliverable_records.items():
        if rec["kind"] != "process":
            continue
        try:
            current = rec["payload"]
            functions = sorted({(x["flow"], x["direction"]) for x in ports(current)
                               if x["flow"] and x["direction"] in ("Input", "Output")})
            role_checks[key] = [
                {"flow": flow, "direction": d, "role": inspect_function(current, flow, d)["status"]}
                for flow, d in functions
            ]
        except (KeyError, ValueError, TypeError, AttributeError):
            role_checks[key] = [{"role": "unverified"}]

    all_declared_proc_keys = {pk for pks in proc_keys_by_target.values() for pk in pks}

    subgraph_projections: dict[str, Any] = {}
    if proc_keys_by_target and not committed:
        for tid, pks in proc_keys_by_target.items():
            other = all_declared_proc_keys - set(pks)
            proj = project_deliverable_subgraph(pks, other, active_deliverable_records, flow_meta)
            cc_est = estimate_direct_biosphere_climate_ef31(proj.get("projected_exchanges", []), db_dir)
            subgraph_projections[tid] = {
                "diagnostic_scope": proj["diagnostic_scope"],
                "is_decomposed": proj["is_decomposed"],
                "process_count": len(proj["processes"]),
                "qref_amount": proj["qref_amount"],
                "projected_exchanges": proj["projected_exchanges"],
                "projection_reliable": proj["projection_reliable"],
                "converged": proj["converged"],
                "iterations_used": proj["iterations_used"],
                "max_unconverged_scale": proj["max_unconverged_scale"],
                "ambiguous_sink_warning": proj["ambiguous_sink_warning"],
                "multiple_internal_suppliers_flows": proj["multiple_internal_suppliers_flows"],
                "limitations": proj["limitations"],
                "direct_ef31_climate_kg_co2e": cc_est["kg_co2e"],
                "direct_biosphere_climate_estimate": cc_est,
            }
    else:
        # Native-only fallback (no manifest provided): summarize every active deliverable (committed delta + staged) process
        for key, rec in sorted(active_deliverable_records.items()):
            if rec["kind"] == "process":
                proj = project_deliverable_subgraph([key], set(), active_deliverable_records, flow_meta)
                cc_est = estimate_direct_biosphere_climate_ef31(proj.get("projected_exchanges", []), db_dir)
                subgraph_projections[key] = {
                    "diagnostic_scope": proj["diagnostic_scope"],
                    "is_decomposed": proj["is_decomposed"],
                    "process_count": len(proj["processes"]),
                    "qref_amount": proj["qref_amount"],
                    "projected_exchanges": proj["projected_exchanges"],
                    "projection_reliable": proj["projection_reliable"],
                    "converged": proj["converged"],
                    "iterations_used": proj["iterations_used"],
                    "max_unconverged_scale": proj["max_unconverged_scale"],
                    "ambiguous_sink_warning": proj["ambiguous_sink_warning"],
                    "multiple_internal_suppliers_flows": proj["multiple_internal_suppliers_flows"],
                    "limitations": proj["limitations"],
                    "direct_ef31_climate_kg_co2e": cc_est["kg_co2e"],
                    "direct_biosphere_climate_estimate": cc_est,
                }

    native_notes = [extract_native_provenance_notes(rec) for rec in sorted(active_deliverable_records.values(), key=lambda r: r["key"])]

    return {
        "schema": "lci-bench.programmatic-verification-pack.v1",
        "state_closure": {
            "ok": bool(closure.get("ok")) and not tpin_issues,
            "issues": list(closure.get("issues", [])) + tpin_issues,
            "warnings": list(closure.get("warnings", [])),
            "projection": closure.get("projection", {}),
        },
        "anchor_checks": anchor_checks,
        "function_observations": role_checks,
        "observed_receipts": [{k: v for k, v in row.items() if k != "entry"} for row in observed],
        "subgraph_projections": subgraph_projections,
        "native_provenance_notes": native_notes,
        "staged_entity_keys": [] if committed else sorted(staged_records),
        "delivered_entity_keys": sorted(active_deliverable_records) if committed else [],
        "delta_scan": delta_scan,
        "non_regression_probe": non_regression_probe,
    }


__all__ = [
    "build_programmatic_verification_pack",
    "estimate_direct_biosphere_climate_ef31",
    "extract_native_provenance_notes",
    "load_flow_metadata",
    "parse_process_exchanges",
    "project_deliverable_subgraph",
    "solve_ef31_direct_climate_estimate",
    "verify_arithmetic_expression",
]
