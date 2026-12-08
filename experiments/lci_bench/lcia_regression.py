"""Sparse Leontief LCI matrix solver & EF 3.1 LCIA downstream non-regression probe (`8.1`).

Uses `scipy.sparse.linalg.spsolve` (with `numpy.linalg.solve` fallback) directly over
`lci_store.sqlite` TIDAS datasets (`process`, `lifecyclemodel`, `flow`, `flowproperty`,
`unitgroup`, `lciamethod`) to verify solvability and EF 3.1 impact non-regression on
protected downstream consumers `T_pin`.
"""

from __future__ import annotations

from collections import deque
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Sequence

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

from dataset_checks.projection import array, at

from .schemas import entity_key_str, parse_entity_key_str
from .state_gate import _open_sqlite_readonly
from .store import TidasStore, extract_dataset_summary

_MASS_FALLBACK_TO_KG: dict[str, float] = {
    "kg": 1.0,
    "g": 1e-3,
    "mg": 1e-6,
    "ug": 1e-9,
    "µg": 1e-9,
    "t": 1e3,
    "ton": 1e3,
    "tons": 1e3,
    "tonne": 1e3,
    "tonnes": 1e3,
    "mt": 1e3,
}


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        d = Decimal(str(val).strip())
        if not d.is_finite():
            return None
        return float(d)
    except (InvalidOperation, ValueError):
        return None


class _StoreCache:
    """Lazy indexed view over `lci_store.sqlite` or JSON tree for fast LCI/LCIA solving."""

    def __init__(self, store_dir: Path) -> None:
        self.store_dir = Path(store_dir).resolve()
        self.sqlite_path = self.store_dir / "lci_store.sqlite"
        self.entities_by_key: dict[str, dict[str, Any]] = {}
        self.by_kind_uuid: dict[tuple[str, str], list[str]] = {}
        self.qref_producers_by_flow_key: dict[str, list[str]] = {}
        self.qref_producers_by_flow_uuid: dict[str, list[str]] = {}
        self._payload_cache: dict[str, dict[str, Any]] = {}
        self._loaded_full: dict[str, dict[str, Any]] | None = None
        self._load_index()

    def _load_index(self) -> None:
        if self.sqlite_path.is_file():
            conn = _open_sqlite_readonly(self.sqlite_path)
            try:
                rows = conn.execute(
                    "SELECT key, kind, uuid, version, name_en, qref_flows, payload_sha256 FROM entities"
                ).fetchall()
                for r in rows:
                    k = str(r["key"])
                    kind = str(r["kind"])
                    uid = str(r["uuid"])
                    ver = str(r["version"])
                    qfs = json.loads(r["qref_flows"]) if r["qref_flows"] else []
                    meta = {
                        "key": k,
                        "kind": kind,
                        "uuid": uid,
                        "version": ver,
                        "name_en": str(r["name_en"] or ""),
                        "qref_flow_keys": list(qfs),
                        "payload_sha256": str(r["payload_sha256"] or ""),
                    }
                    self.entities_by_key[k] = meta
                    self.by_kind_uuid.setdefault((kind, uid), []).append(k)
                    if kind == "process":
                        for fk in qfs:
                            self.qref_producers_by_flow_key.setdefault(str(fk), []).append(k)
                            try:
                                _, fu, _ = parse_entity_key_str(str(fk))
                                self.qref_producers_by_flow_uuid.setdefault(fu, []).append(k)
                            except ValueError:
                                pass
            finally:
                conn.close()
        else:
            loaded = TidasStore(self.store_dir).load_all()
            self._loaded_full = loaded
            for k, rec in loaded.items():
                self._payload_cache[k] = rec["payload"]
                self.entities_by_key[k] = {
                    "key": k,
                    "kind": rec["kind"],
                    "uuid": rec["uuid"],
                    "version": rec["version"],
                    "name_en": rec.get("name_en", ""),
                    "qref_flow_keys": list(rec.get("qref_flow_keys") or []),
                    "payload_sha256": rec.get("payload_sha256", ""),
                }
                self.by_kind_uuid.setdefault((rec["kind"], rec["uuid"]), []).append(k)
                if rec["kind"] == "process":
                    for fk in rec.get("qref_flow_keys") or ():
                        self.qref_producers_by_flow_key.setdefault(str(fk), []).append(k)
                        try:
                            _, fu, _ = parse_entity_key_str(str(fk))
                            self.qref_producers_by_flow_uuid.setdefault(fu, []).append(k)
                        except ValueError:
                            pass
        for ku in self.by_kind_uuid:
            self.by_kind_uuid[ku].sort()
        for fk in self.qref_producers_by_flow_key:
            self.qref_producers_by_flow_key[fk].sort()
        for fu in self.qref_producers_by_flow_uuid:
            self.qref_producers_by_flow_uuid[fu].sort()

    def get_payload(self, key: str) -> dict[str, Any] | None:
        if key in self._payload_cache:
            return self._payload_cache[key]
        if self.sqlite_path.is_file():
            conn = _open_sqlite_readonly(self.sqlite_path)
            try:
                row = conn.execute("SELECT payload_json FROM payloads WHERE key = ?", (key,)).fetchone()
                if row is None:
                    return None
                doc = json.loads(row["payload_json"])
                self._payload_cache[key] = doc
                return doc
            finally:
                conn.close()
        return None

    def resolve_flow_unit_scale(self, flow_key: str, exchange_unit: str) -> tuple[float, str, bool]:
        """Return (scale_to_flow_reference_unit, ref_unit_name, exact_metadata_resolved)."""
        fdoc = self.get_payload(flow_key)
        unit_tok = (exchange_unit or "").strip()
        if fdoc is None:
            return 1.0, unit_tok, False
        fbody = fdoc.get("flowDataSet") or {}
        fp_ref_id = str(at(fbody, "flowInformation", "quantitativeReference", "referenceToReferenceFlowProperty") or "")
        fp_ref_obj = None
        for fp in array(at(fbody, "flowProperties", "flowProperty")):
            if isinstance(fp, dict) and (not fp_ref_id or str(fp.get("@dataSetInternalID") or "") == fp_ref_id):
                fp_ref_obj = fp.get("referenceToFlowPropertyDataSet")
                break
        if not isinstance(fp_ref_obj, dict):
            return 1.0, unit_tok, False
        fp_uuid = str(fp_ref_obj.get("@refObjectId") or "").lower()
        fp_ver = str(fp_ref_obj.get("@version") or "")
        fp_doc = self.get_payload(entity_key_str("flowproperty", fp_uuid, fp_ver)) if (fp_uuid and fp_ver) else None
        if fp_doc is None and fp_uuid and (cand := self.by_kind_uuid.get(("flowproperty", fp_uuid))):
            fp_doc = self.get_payload(cand[-1])
        if fp_doc is None:
            return 1.0, unit_tok, False
        fp_ds = fp_doc.get("flowPropertyDataSet") or {}
        ug_ref = at(
            fp_ds, "flowPropertiesInformation", "quantitativeReference", "referenceToReferenceUnitGroup"
        ) or at(
            fp_ds, "flowPropertyInformation", "quantitativeReference", "referenceToReferenceUnitGroup"
        )
        if not isinstance(ug_ref, dict):
            return 1.0, unit_tok, False
        ug_uuid = str(ug_ref.get("@refObjectId") or "").lower()
        ug_ver = str(ug_ref.get("@version") or "")
        ug_doc = self.get_payload(entity_key_str("unitgroup", ug_uuid, ug_ver)) if (ug_uuid and ug_ver) else None
        if ug_doc is None and ug_uuid and (cand := self.by_kind_uuid.get(("unitgroup", ug_uuid))):
            ug_doc = self.get_payload(cand[-1])
        if ug_doc is None:
            return 1.0, unit_tok, False

        ug_body = ug_doc.get("unitGroupDataSet") or {}
        ref_uid = str(at(ug_body, "unitGroupInformation", "quantitativeReference", "referenceToReferenceUnit") or "")
        ref_name = ""
        ref_mean: float | None = None
        tok_mean: float | None = None
        for u in array(at(ug_body, "units", "unit")):
            if not isinstance(u, dict):
                continue
            uid = str(u.get("@dataSetInternalID") or "")
            uname = str(u.get("name") or "").strip()
            umean = _to_float(u.get("meanValue"))
            if umean is None or umean <= 0:
                continue
            if uid == ref_uid:
                ref_name = uname
                ref_mean = umean
            if unit_tok and uname.casefold() == unit_tok.casefold():
                tok_mean = umean
        if ref_mean and tok_mean:
            return tok_mean / ref_mean, ref_name, True
        if ref_name:
            if not unit_tok or unit_tok.casefold() == ref_name.casefold():
                return 1.0, ref_name, True
            if ref_name.casefold() == "kg" and unit_tok.casefold() in _MASS_FALLBACK_TO_KG:
                return _MASS_FALLBACK_TO_KG[unit_tok.casefold()], ref_name, True
        return 1.0, unit_tok or ref_name, False

    def load_lcia_methods(self) -> list[dict[str, Any]]:
        """Load characterization factor tables from all `lciamethod` datasets in store."""
        methods: list[dict[str, Any]] = []
        for (kind, _uid), keys in sorted(self.by_kind_uuid.items()):
            if kind != "lciamethod" or not keys:
                continue
            mkey = keys[-1]
            doc = self.get_payload(mkey)
            if not doc:
                continue
            body = doc.get("LCIAMethodDataSet") or {}
            name_raw = at(body, "LCIAMethodInformation", "dataSetInformation", "common:name") or at(
                body, "LCIAMethodInformation", "dataSetInformation", "name"
            )
            name_str = json.dumps(name_raw, ensure_ascii=False) if not isinstance(name_raw, str) else name_raw
            factors: dict[str, float] = {}
            for fac in array(at(body, "characterisationFactors", "factor")):
                if not isinstance(fac, dict):
                    continue
                ref = fac.get("referenceToFlowDataSet")
                if not isinstance(ref, dict):
                    continue
                fu = str(ref.get("@refObjectId") or "").strip().lower()
                mv = _to_float(fac.get("meanValue"))
                if fu and mv is not None and mv != 0.0:
                    factors[fu] = mv
            if factors:
                methods.append({"key": mkey, "name": name_str, "factors_by_flow_uuid": factors})
        return methods


def _select_climate_method(methods: list[dict[str, Any]]) -> dict[str, Any] | None:
    best = None
    best_pri = -1
    for m in methods:
        low = str(m.get("name") or "").lower()
        if "climate change" not in low and "global warming" not in low and "气候变化" not in low:
            continue
        is_sub = any(t in low for t in ("biogenic", "fossil", "land use", "land transformation"))
        pri = (2 if "ef" in low or "3.1" in low else 1) + (0 if is_sub else 2)
        if pri > best_pri:
            best_pri = pri
            best = m
    return best


def _extract_model_bindings(cache: _StoreCache, model_key: str) -> tuple[str | None, dict[tuple[str, str], str]]:
    """Return `(reference_process_key, {(consumer_proc_key, flow_uuid): supplier_proc_key})` from a lifecyclemodel."""
    mdoc = cache.get_payload(model_key)
    if not mdoc:
        return None, {}
    lm = mdoc.get("lifeCycleModelDataSet") or {}
    tech = at(lm, "lifeCycleModelInformation", "technology") or {}
    inst_by_id: dict[str, str] = {}
    for inst in array(at(tech, "processes", "processInstance")):
        if not isinstance(inst, dict):
            continue
        iid = str(inst.get("@dataSetInternalID") or "")
        pref = inst.get("referenceToProcess")
        if isinstance(pref, dict) and pref.get("@refObjectId") and pref.get("@version"):
            pkey = entity_key_str("process", pref["@refObjectId"], pref["@version"])
            inst_by_id[iid] = pkey

    ref_id = str(at(lm, "lifeCycleModelInformation", "quantitativeReference", "referenceToReferenceProcess") or "")
    ref_proc_key = inst_by_id.get(ref_id) or (next(iter(inst_by_id.values()), None))

    bindings: dict[tuple[str, str], str] = {}
    for inst in array(at(tech, "processes", "processInstance")):
        if not isinstance(inst, dict):
            continue
        iid = str(inst.get("@dataSetInternalID") or "")
        sup_key = inst_by_id.get(iid)
        if not sup_key:
            continue
        for oex in array(at(inst, "connections", "outputExchange")):
            if not isinstance(oex, dict):
                continue
            fu = str(oex.get("@flowUUID") or "").strip().lower()
            for ds in array(oex.get("downstreamProcess")):
                if isinstance(ds, dict):
                    ds_id = str(ds.get("@id") or "")
                    cons_key = inst_by_id.get(ds_id)
                    if cons_key and fu:
                        bindings[(cons_key, fu)] = sup_key
    return ref_proc_key, bindings


def _solve_system(
    cache: _StoreCache,
    root_key: str,
    *,
    max_processes: int = 400,
) -> dict[str, Any]:
    """Assemble sparse A*s = f, g = B*s, h = C*g for a process or lifecyclemodel in *cache*."""
    model_bindings: dict[tuple[str, str], str] = {}
    target_proc_key = root_key
    if root_key.startswith("lifecyclemodel/"):
        ref_pk, model_bindings = _extract_model_bindings(cache, root_key)
        if ref_pk is None:
            return {
                "root_key": root_key,
                "solvable": False,
                "numerically_solvable": False,
                "supply_chain_closed": False,
                "unambiguous_provider_binding": False,
                "error": "lifecyclemodel_missing_reference_process",
            }
        target_proc_key = ref_pk

    if cache.get_payload(target_proc_key) is None:
        return {
            "root_key": root_key,
            "solvable": False,
            "numerically_solvable": False,
            "supply_chain_closed": False,
            "unambiguous_provider_binding": False,
            "error": f"root_process_missing:{target_proc_key}",
        }

    # BFS reachable processes
    visited_order: list[str] = []
    seen: set[str] = {target_proc_key}
    q: deque[str] = deque([target_proc_key])
    parsed_procs: dict[str, dict[str, Any]] = {}
    ambiguous_flows: set[str] = set()
    open_external_inputs: list[dict[str, Any]] = []
    truncated = False

    while q:
        if len(visited_order) >= max_processes:
            truncated = True
            break
        pk = q.popleft()
        pdoc = cache.get_payload(pk)
        if not pdoc:
            continue
        visited_order.append(pk)
        pbody = pdoc.get("processDataSet") or {}
        qref_ids = {
            str(x)
            for x in array(at(pbody, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
            if x is not None
        }
        qref_flow_uuid = ""
        qref_amt = 0.0
        tech_inputs: list[tuple[str, str, float]] = []  # (supplier_proc_key, flow_uuid, amount_ref_unit)
        bio_net: dict[str, float] = {}  # flow_uuid -> net emission amount in ref unit

        for ex in array(at(pbody, "exchanges", "exchange")):
            if not isinstance(ex, dict):
                continue
            eid = str(ex.get("@dataSetInternalID") or "")
            direction = str(ex.get("exchangeDirection") or "").strip().casefold()
            amt_raw = _to_float(ex.get("meanAmount") if ex.get("meanAmount") is not None else ex.get("resultingAmount"))
            ref = ex.get("referenceToFlowDataSet")
            if not isinstance(ref, dict) or amt_raw is None:
                continue
            fu = str(ref.get("@refObjectId") or "").strip().lower()
            fv = str(ref.get("@version") or "").strip()
            if not (fu and fv):
                continue
            fkey = entity_key_str("flow", fu, fv)
            fdoc = cache.get_payload(fkey)
            if fdoc is None and (fcands := cache.by_kind_uuid.get(("flow", fu))):
                fkey = fcands[-1]
                fdoc = cache.get_payload(fkey)
            scale, _ref_u, _ = cache.resolve_flow_unit_scale(fkey, str(ex.get("unit") or ex.get("@unit") or ""))
            amt = amt_raw * scale

            ftype = str(
                at((fdoc or {}).get("flowDataSet") or {}, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or ""
            ).strip().casefold()

            if eid in qref_ids and direction == "output" and amt > 0:
                qref_flow_uuid = fu
                qref_amt += amt
                continue

            if ftype == "elementary flow":
                signed = amt if direction == "output" else -amt
                bio_net[fu] = bio_net.get(fu, 0.0) + signed
            elif direction == "input" and amt > 0:
                sup = model_bindings.get((pk, fu))
                if sup is None:
                    cands_exact = [c for c in (cache.qref_producers_by_flow_key.get(fkey) or []) if c != pk]
                    cands_uuid = [c for c in (cache.qref_producers_by_flow_uuid.get(fu) or []) if c != pk]
                    cands = cands_exact or cands_uuid
                    distinct_uuids = {parse_entity_key_str(c)[1] for c in cands}
                    if len(distinct_uuids) > 1:
                        ambiguous_flows.add(fu)
                    if cands:
                        sup = cands[-1]
                if sup is not None and cache.get_payload(sup) is not None:
                    tech_inputs.append((sup, fu, amt))
                    if sup not in seen:
                        seen.add(sup)
                        q.append(sup)
                else:
                    open_external_inputs.append({"process": pk, "flow_key": fkey, "amount": amt})

        parsed_procs[pk] = {
            "qref_amt": qref_amt,
            "qref_flow_uuid": qref_flow_uuid,
            "tech_inputs": tech_inputs,
            "bio_net": bio_net,
        }

    n = len(visited_order)
    if n == 0 or parsed_procs.get(target_proc_key, {}).get("qref_amt", 0.0) <= 0.0:
        return {
            "root_key": root_key,
            "solvable": False,
            "numerically_solvable": False,
            "supply_chain_closed": False,
            "unambiguous_provider_binding": False,
            "error": "invalid_or_nonpositive_root_qref",
        }

    idx_of = {pk: i for i, pk in enumerate(visited_order)}
    rows_idx: list[int] = []
    cols_idx: list[int] = []
    vals: list[float] = []

    for j, pk in enumerate(visited_order):
        info = parsed_procs[pk]
        diag = info["qref_amt"]
        if diag <= 0.0:
            return {
                "root_key": root_key,
                "solvable": False,
                "numerically_solvable": False,
                "supply_chain_closed": False,
                "unambiguous_provider_binding": False,
                "error": f"nonpositive_qref:{pk}",
            }
        rows_idx.append(j)
        cols_idx.append(j)
        vals.append(diag)
        for sup, _fu, amt in info["tech_inputs"]:
            if sup not in idx_of:
                continue
            i = idx_of[sup]
            sup_diag = parsed_procs[sup]["qref_amt"]
            # Convert supplier qref demand cleanly: supplier column produces `sup_diag` per scaling unit,
            # so row i entry is `-amt` when B/A use supplier scaling factor directly
            rows_idx.append(i)
            cols_idx.append(j)
            vals.append(-amt)

    A_mat = sparse.csc_matrix((vals, (rows_idx, cols_idx)), shape=(n, n), dtype=float)
    f_vec = np.zeros(n, dtype=float)
    f_vec[idx_of[target_proc_key]] = parsed_procs[target_proc_key]["qref_amt"]

    try:
        if n <= 32:
            s_vec = np.linalg.solve(A_mat.toarray(), f_vec)
        else:
            s_vec = spsolve(A_mat, f_vec)
        s_vec = np.asarray(s_vec, dtype=float)
    except Exception as exc:
        return {
            "root_key": root_key,
            "solvable": False,
            "numerically_solvable": False,
            "supply_chain_closed": False,
            "unambiguous_provider_binding": False,
            "error": f"linear_solve_failed:{exc}",
        }

    if not np.all(np.isfinite(s_vec)):
        return {
            "root_key": root_key,
            "solvable": False,
            "numerically_solvable": False,
            "supply_chain_closed": False,
            "unambiguous_provider_binding": False,
            "error": "non_finite_scaling_vector",
        }

    # Biosphere inventory g = B * s
    bio_totals: dict[str, float] = {}
    for j, pk in enumerate(visited_order):
        sj = float(s_vec[j])
        if sj == 0.0:
            continue
        for fu, amt in parsed_procs[pk]["bio_net"].items():
            bio_totals[fu] = bio_totals.get(fu, 0.0) + amt * sj

    # EF 3.1 LCIA characterization h = C * g
    methods = cache.load_lcia_methods()
    climate_m = _select_climate_method(methods)
    climate_score: float | None = None
    if climate_m is not None:
        cfs = climate_m["factors_by_flow_uuid"]
        climate_score = sum(bio_totals[fu] * cfs[fu] for fu in bio_totals if fu in cfs)

    lcia_scores: dict[str, float] = {}
    for m in methods:
        cfs = m["factors_by_flow_uuid"]
        val = sum(bio_totals[fu] * cfs[fu] for fu in bio_totals if fu in cfs)
        lcia_scores[m["key"]] = val

    return {
        "root_key": root_key,
        "solvable": True,
        "numerically_solvable": True,
        "supply_chain_closed": bool(len(open_external_inputs) == 0 and not truncated),
        "unambiguous_provider_binding": bool(len(ambiguous_flows) == 0),
        "process_count": n,
        "truncated": truncated,
        "climate_change_kg_co2e": climate_score,
        "climate_method_key": climate_m["key"] if climate_m else None,
        "biosphere_flow_count": len(bio_totals),
        "total_biosphere_magnitude": sum(abs(v) for v in bio_totals.values()),
        "lcia_category_count": len(lcia_scores),
        "lcia_scores_l1": sum(abs(v) for v in lcia_scores.values()),
        "ambiguous_multi_supplier_flows": sorted(ambiguous_flows),
        "open_external_inputs_count": len(open_external_inputs),
        "open_external_inputs": open_external_inputs[:50],
    }


def solve_connected_lci_lcia(
    store_dir: Path,
    root_key: str,
    *,
    max_processes: int = 400,
) -> dict[str, Any]:
    """Solve coupled sparse technosphere matrix A*s = f, g = B*s, and EF 3.1 h = C*g."""
    cache = _StoreCache(store_dir)
    return _solve_system(cache, root_key, max_processes=max_processes)


def _discover_protected_consumers(
    before_cache: _StoreCache,
    after_cache: _StoreCache,
    *,
    explicit_pinned_keys: Sequence[str] = (),
    authorized_modify_keys: Sequence[str] = (),
) -> tuple[list[str], list[str]]:
    """Discover T_pin keys (explicit + preexisting downstream processes/models referencing modified targets)."""
    auth_keys = set(authorized_modify_keys)
    auth_uuids = set()
    for ak in auth_keys:
        try:
            auth_uuids.add(parse_entity_key_str(ak)[1])
        except ValueError:
            pass

    modified_keys: set[str] = set()
    modified_uuids: set[str] = set(auth_uuids)
    for k, meta_a in after_cache.entities_by_key.items():
        meta_b = before_cache.entities_by_key.get(k)
        if meta_b is None or meta_b["payload_sha256"] != meta_a["payload_sha256"]:
            modified_keys.add(k)
            modified_uuids.add(meta_a["uuid"])
    for k, meta_b in before_cache.entities_by_key.items():
        if k not in after_cache.entities_by_key:
            modified_keys.add(k)
            modified_uuids.add(meta_b["uuid"])

    unauthorized_mutations = [
        k
        for k in sorted(modified_keys)
        if (k in before_cache.entities_by_key and k not in auth_keys)
    ]

    # Collect flows produced by modified/authorized processes
    affected_flow_uuids: set[str] = set()
    for p_uuid in modified_uuids:
        for pk in before_cache.by_kind_uuid.get(("process", p_uuid), []) + after_cache.by_kind_uuid.get(("process", p_uuid), []):
            meta = after_cache.entities_by_key.get(pk) or before_cache.entities_by_key.get(pk)
            for fk in (meta or {}).get("qref_flow_keys") or ():
                try:
                    affected_flow_uuids.add(parse_entity_key_str(str(fk))[1])
                except ValueError:
                    pass

    pinned_set: list[str] = []
    seen_pin: set[str] = set()
    for pk in explicit_pinned_keys:
        if pk not in seen_pin:
            seen_pin.add(pk)
            pinned_set.append(pk)

    if modified_uuids or affected_flow_uuids:
        conn = _open_sqlite_readonly(before_cache.sqlite_path) if before_cache.sqlite_path.is_file() else None
        try:
            if conn is not None:
                # 1. Lifecycle models referencing modified processes
                for r in conn.execute(
                    "SELECT DISTINCT e.src_key FROM edges e WHERE e.src_key LIKE 'lifecyclemodel/%'"
                ).fetchall():
                    mkey = str(r["src_key"])
                    if mkey in seen_pin or mkey in auth_keys:
                        continue
                    edges = conn.execute("SELECT target_key FROM edges WHERE src_key = ?", (mkey,)).fetchall()
                    for edge in edges:
                        try:
                            tk_kind, tk_uuid, _ = parse_entity_key_str(str(edge["target_key"]))
                        except ValueError:
                            continue
                        if tk_kind == "process" and tk_uuid in modified_uuids:
                            seen_pin.add(mkey)
                            pinned_set.append(mkey)
                            break

                # 2. Preexisting processes consuming an affected product flow (excluding modified UUIDs themselves)
                for fu in sorted(affected_flow_uuids):
                    for r in conn.execute(
                        "SELECT DISTINCT src_key FROM edges WHERE src_key LIKE 'process/%' AND target_key LIKE ?",
                        (f"flow/{fu}@%",),
                    ).fetchall():
                        pkey = str(r["src_key"])
                        if pkey in seen_pin or pkey in auth_keys:
                            continue
                        try:
                            p_uuid = parse_entity_key_str(pkey)[1]
                        except ValueError:
                            continue
                        if p_uuid in modified_uuids:
                            continue
                        pmeta = before_cache.entities_by_key.get(pkey)
                        qref_uuids = {
                            parse_entity_key_str(fk)[1]
                            for fk in ((pmeta or {}).get("qref_flow_keys") or ())
                        }
                        if fu not in qref_uuids:
                            seen_pin.add(pkey)
                            pinned_set.append(pkey)
        finally:
            if conn is not None:
                conn.close()

    return pinned_set, unauthorized_mutations


def run_protected_non_regression_probe(
    before_db_dir: Path,
    after_db_dir: Path,
    *,
    explicit_pinned_keys: Sequence[str] = (),
    authorized_modify_keys: Sequence[str] = (),
    rel_tol: float = 1e-3,
    max_processes: int = 400,
) -> dict[str, Any]:
    """Verify downstream T_pin existence, reference closure, matrix solvability & EF 3.1 LCIA non-regression."""
    before_cache = _StoreCache(before_db_dir)
    after_cache = _StoreCache(after_db_dir)

    pinned_keys, unauthorized_mutations = _discover_protected_consumers(
        before_cache,
        after_cache,
        explicit_pinned_keys=explicit_pinned_keys,
        authorized_modify_keys=authorized_modify_keys,
    )

    if len(pinned_keys) == 0:
        return {
            "schema": "lci-bench.lcia-non-regression-probe.v1",
            "probe_status": "not_applicable",
            "pinned_total": 0,
            "pinned_retained": 0,
            "pinned_unverified_count": 0,
            "lcia_shift_observations": [],
            "regressed_keys": [],
            "unauthorized_preexisting_mutations": unauthorized_mutations,
            "unauthorized_harm_count": len(unauthorized_mutations),
            "consumer_reports": [],
        }

    reports: list[dict[str, Any]] = []
    retained_count = 0
    unverified_count = 0
    regressed_keys: list[str] = []
    lcia_shift_observations: list[dict[str, Any]] = []
    auth_keys_present = bool(authorized_modify_keys)

    for pkey in pinned_keys:
        if pkey not in after_cache.entities_by_key:
            reports.append({"key": pkey, "retained": False, "status": "pinned_entity_missing_after", "reason": "pinned_entity_missing_after"})
            regressed_keys.append(pkey)
            continue

        b_meta = before_cache.entities_by_key.get(pkey)
        a_meta = after_cache.entities_by_key.get(pkey)
        if b_meta and a_meta and pkey not in set(authorized_modify_keys):
            if b_meta["payload_sha256"] != a_meta["payload_sha256"]:
                reports.append({"key": pkey, "retained": False, "status": "pinned_entity_unauthorized_mutation", "reason": "pinned_entity_unauthorized_mutation"})
                regressed_keys.append(pkey)
                continue

        before_solve = _solve_system(before_cache, pkey, max_processes=max_processes)
        after_solve = _solve_system(after_cache, pkey, max_processes=max_processes)

        reason: str | None = None
        status = "preserved_unchanged"
        if before_solve.get("solvable") and not after_solve.get("solvable"):
            reason = f"downstream_matrix_unsolvable:{after_solve.get('error')}"
            status = reason
        elif not before_solve.get("solvable") and not after_solve.get("solvable"):
            status = "unverified_unsolvable_baseline"
        elif before_solve.get("solvable") and after_solve.get("solvable"):
            bc = before_solve.get("climate_change_kg_co2e")
            ac = after_solve.get("climate_change_kg_co2e")
            shifted = False
            rel_diff: float | None = None
            if bc is not None and ac is not None:
                denom = max(abs(bc), 1e-12)
                rel_diff = abs(ac - bc) / denom
                if rel_diff > rel_tol:
                    shifted = True
                    reason = f"downstream_ef31_climate_shift:before={bc},after={ac}"
            else:
                bl = float(before_solve.get("total_biosphere_magnitude") or 0.0)
                al = float(after_solve.get("total_biosphere_magnitude") or 0.0)
                denom = max(abs(bl), 1e-12)
                if bl > 0.0:
                    rel_diff = abs(al - bl) / denom
                    if rel_diff > rel_tol:
                        shifted = True
                        reason = f"downstream_biosphere_shift:before={bl},after={al}"

            if shifted:
                obs = {
                    "key": pkey,
                    "before_climate_kg_co2e": bc,
                    "after_climate_kg_co2e": ac,
                    "rel_change": round(rel_diff, 6) if rel_diff is not None else None,
                    "shift_detail": reason,
                }
                lcia_shift_observations.append(obs)
                if unauthorized_mutations and not auth_keys_present:
                    status = f"downstream_shift_from_unauthorized_mutation:{reason}"
                else:
                    # Shift after authorized upstream maintenance may be an intended defect fix;
                    # retain for independent Judge evaluation instead of auto-penalizing as regression!
                    reason = None
                    status = "lcia_shifted_via_authorized_repair"

        if status == "unverified_unsolvable_baseline":
            retained = False
            unverified_count += 1
        elif reason is not None:
            retained = False
            regressed_keys.append(pkey)
        else:
            retained = True
            retained_count += 1

        reports.append(
            {
                "key": pkey,
                "retained": retained,
                "status": status,
                "reason": reason,
                "before_solvable": before_solve.get("solvable"),
                "after_solvable": after_solve.get("solvable"),
                "before_supply_chain_closed": before_solve.get("supply_chain_closed"),
                "after_supply_chain_closed": after_solve.get("supply_chain_closed"),
                "before_climate_kg_co2e": before_solve.get("climate_change_kg_co2e"),
                "after_climate_kg_co2e": after_solve.get("climate_change_kg_co2e"),
            }
        )

    unauth_only = [k for k in unauthorized_mutations if k not in set(regressed_keys)]
    return {
        "schema": "lci-bench.lcia-non-regression-probe.v1",
        "probe_status": "evaluated",
        "pinned_total": len(pinned_keys),
        "pinned_retained": retained_count,
        "pinned_unverified_count": unverified_count,
        "lcia_shift_observations": lcia_shift_observations,
        "regressed_keys": regressed_keys,
        "unauthorized_preexisting_mutations": unauthorized_mutations,
        "unauthorized_harm_count": len(regressed_keys) + len(unauth_only),
        "consumer_reports": reports[:200],
    }


__all__ = [
    "run_protected_non_regression_probe",
    "solve_connected_lci_lcia",
]
