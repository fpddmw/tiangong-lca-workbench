"""Case-agnostic deterministic programmatic verification helpers and calculation tools.

Programmatic checks provide objective facts (schema, reference resolution, version immutability,
T_pin non-mutation, unit-dimension chains, elementary-emission direction, mass balance arithmetic,
subgraph boundary elimination, EF 3.1 LCIA solve, and whole-DB ΔD_t diff) to autonomous LLM Judges.
They NEVER replace scientific judgment with case-specific keyword dictionaries or UUID whitelists.
"""

from __future__ import annotations

import ast
from collections import deque
from decimal import Decimal, InvalidOperation
import json
import operator
from pathlib import Path
from typing import Any

from dataset_checks.projection import array, at

from .schemas import entity_key_str
from .state_gate import _open_sqlite_readonly, check_state_closure
from .store import CorpusStore, TidasStore, extract_dataset_summary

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


def project_deliverable_subgraph(
    target_proc_keys: list[str],
    all_other_target_proc_keys: set[str],
    staged_records: dict[str, dict[str, Any]],
    flow_meta: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Perform case-agnostic boundary elimination across multi-process chains belonging to one deliverable."""
    proc_infos: dict[str, dict[str, Any]] = {}
    for k, rec in staged_records.items():
        if rec["kind"] == "process":
            proc_infos[k] = parse_process_exchanges(rec, flow_meta)

    target_procs = [k for k in target_proc_keys if k in proc_infos]
    if not target_procs:
        return {"processes": [], "is_decomposed": False, "projected_exchanges": [], "qref_amount": 0.0}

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
    sink_candidates = [
        pk
        for pk in target_procs
        if not any(q["flow_key"] in consumed_inside for q in proc_infos[pk]["qref_exchanges"])
    ]
    main_pk = sink_candidates[-1] if sink_candidates else target_procs[-1]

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

    internal_supplier: dict[str, tuple[str, float]] = {}
    for pk in internal_procs:
        if pk == main_pk:
            continue
        pinfo = proc_infos[pk]
        for qex in pinfo["qref_exchanges"]:
            fk = qex["flow_key"]
            if fk and fk not in main_qref_flow_keys and qex["amount"] > 0:
                internal_supplier[fk] = (pk, qex["amount"])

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

    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for pk, scale in proc_scales.items():
        for ex in proc_infos[pk]["exchanges"]:
            fk = ex["flow_key"]
            if fk in internal_supplier:
                continue
            key_sig = (ex["direction"], fk or f"{ex['name_en']}|{ex['short_description']}")
            if key_sig not in agg:
                agg[key_sig] = {**ex, "amount": ex["amount"] * scale}
            else:
                agg[key_sig]["amount"] += ex["amount"] * scale

    return {
        "processes": [proc_infos[pk] for pk in internal_procs],
        "main_process": main_info,
        "is_decomposed": True,
        "projected_exchanges": list(agg.values()),
        "qref_amount": main_qref_amt,
    }


def solve_ef31_direct_climate_estimate(exchanges: list[dict[str, Any]], db_dir: Path) -> float | None:
    """Compute direct biosphere EF 3.1 Climate Change kg CO2e estimate when climate CFs are present in db_dir."""
    lcia_dir = db_dir / "lciamethods"
    if not lcia_dir.is_dir():
        return None
    cf_by_flow_uuid: dict[str, float] = {}
    for jp in sorted(lcia_dir.glob("*.json")):
        try:
            doc = json.loads(jp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        body = doc.get("LCIAMethodDataSet") or {}
        name_txt = json.dumps(at(body, "LCIAMethodInformation", "dataSetInformation", "name") or {}, ensure_ascii=False).lower()
        if "climate change" not in name_txt and "global warming" not in name_txt:
            continue
        for fac in array(at(body, "characterisationFactors", "factor")):
            if not isinstance(fac, dict):
                continue
            ref = fac.get("referenceToFlowDataSet") if isinstance(fac.get("referenceToFlowDataSet"), dict) else {}
            fu = str(ref.get("@refObjectId") or "").lower()
            mv = _to_float(fac.get("meanValue"))
            if fu and mv is not None:
                cf_by_flow_uuid[fu] = mv
        break
    if not cf_by_flow_uuid:
        return None
    total = 0.0
    matched = 0
    for ex in exchanges:
        if ex.get("direction") == "output" and ex.get("flow_uuid") in cf_by_flow_uuid:
            total += float(ex.get("amount") or 0.0) * cf_by_flow_uuid[ex["flow_uuid"]]
            matched += 1
    return total if matched > 0 else None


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

    closure = check_state_closure(
        db_dir,
        staging_dir,
        corpus_dir,
        manifest_path=manifest_path,
        require_manifest=False,
        pinned_keys=pinned_keys,
        allow_in_place_keys=allow_in_place_keys,
    )

    staged_records: dict[str, dict[str, Any]] = {}
    if staging_dir.is_dir():
        for p in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            try:
                rec = extract_dataset_summary(json.loads(p.read_text(encoding="utf-8")))
                staged_records[rec["key"]] = rec
            except (OSError, ValueError):
                continue

    tpin_issues = [
        {"code": "t-pin-mutated-in-staging", "key": pk}
        for pk in pinned_keys
        if pk in staged_records
    ]

    flow_meta = load_flow_metadata(db_dir, staged_records)
    corpus_store = CorpusStore(corpus_dir)
    catalog = corpus_store.load_catalog()

    anchor_checks: list[dict[str, Any]] = []
    targets_list = (manifest_doc or {}).get("targets") or []
    all_targets_by_id = {str(t.get("target_id")): t for t in targets_list if isinstance(t, dict) and t.get("target_id")}
    proc_keys_by_target: dict[str, list[str]] = {}
    for tid, t_entry in all_targets_by_id.items():
        pks: list[str] = []
        for art in t_entry.get("artifacts") or []:
            if isinstance(art, dict) and art.get("kind") and art.get("uuid") and art.get("version"):
                ak = entity_key_str(art["kind"], art["uuid"], art["version"])
                if str(art["kind"]).lower() == "process":
                    pks.append(ak)
        proc_keys_by_target[tid] = pks
        for anc in t_entry.get("evidence_anchors") or []:
            if not isinstance(anc, dict):
                continue
            did = str(anc.get("doc_id") or "")
            pg = anc.get("page")
            in_cat = did in catalog
            doc_pages = int(catalog[did].get("parsed_pages") or catalog[did].get("pages") or 0) if in_cat else 0
            valid_page = in_cat and isinstance(pg, int) and 1 <= pg <= doc_pages
            anchor_checks.append(
                {
                    "target_id": tid,
                    "doc_id": did,
                    "page": pg,
                    "in_visible_catalog": in_cat,
                    "valid_page_range": valid_page,
                }
            )

    all_declared_proc_keys = {pk for pks in proc_keys_by_target.values() for pk in pks}

    subgraph_projections: dict[str, Any] = {}
    if proc_keys_by_target:
        for tid, pks in proc_keys_by_target.items():
            other = all_declared_proc_keys - set(pks)
            proj = project_deliverable_subgraph(pks, other, staged_records, flow_meta)
            direct_cc = solve_ef31_direct_climate_estimate(proj.get("projected_exchanges", []), db_dir)
            subgraph_projections[tid] = {
                "is_decomposed": proj["is_decomposed"],
                "process_count": len(proj["processes"]),
                "qref_amount": proj["qref_amount"],
                "projected_exchanges": proj["projected_exchanges"],
                "direct_ef31_climate_kg_co2e": direct_cc,
            }
    else:
        # Native-only fallback (no manifest provided): summarize every staged process directly
        for key, rec in sorted(staged_records.items()):
            if rec["kind"] == "process":
                proj = project_deliverable_subgraph([key], set(), staged_records, flow_meta)
                direct_cc = solve_ef31_direct_climate_estimate(proj.get("projected_exchanges", []), db_dir)
                subgraph_projections[key] = {
                    "is_decomposed": proj["is_decomposed"],
                    "process_count": len(proj["processes"]),
                    "qref_amount": proj["qref_amount"],
                    "projected_exchanges": proj["projected_exchanges"],
                    "direct_ef31_climate_kg_co2e": direct_cc,
                }

    native_notes = [extract_native_provenance_notes(rec) for rec in sorted(staged_records.values(), key=lambda r: r["key"])]

    delta_scan: dict[str, Any] | None = None
    if before_store is not None and after_store is not None:
        from sandbox_store.delta_scanner import scan_delta_artifacts

        delta_scan = scan_delta_artifacts(
            before_store,
            after_store,
            submission_manifest=manifest_doc,
            authorized_modify_keys=authorized_modify_keys,
            pinned_keys=pinned_keys,
        )

    return {
        "schema": "lci-bench.programmatic-verification-pack.v1",
        "state_closure": {
            "ok": bool(closure.get("ok")) and not tpin_issues,
            "issues": list(closure.get("issues", [])) + tpin_issues,
            "warnings": list(closure.get("warnings", [])),
            "projection": closure.get("projection", {}),
        },
        "anchor_checks": anchor_checks,
        "subgraph_projections": subgraph_projections,
        "native_provenance_notes": native_notes,
        "staged_entity_keys": sorted(staged_records.keys()),
        "delta_scan": delta_scan,
    }


__all__ = [
    "build_programmatic_verification_pack",
    "extract_native_provenance_notes",
    "load_flow_metadata",
    "parse_process_exchanges",
    "project_deliverable_subgraph",
    "solve_ef31_direct_climate_estimate",
    "verify_arithmetic_expression",
]
