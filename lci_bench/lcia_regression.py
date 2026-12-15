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
from typing import Any, Iterable, Sequence

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

from lci_bench.checks.projection import array, at

from .schemas import canonical_json_bytes, entity_key_str, parse_entity_key_str, sha256_bytes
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


def _identifier(value: Any) -> str:
    """Zero is a valid dataset, model and unit reference."""
    return "" if value is None else str(value)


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


def parse_version_key(version: str) -> tuple[tuple[int, int | str], ...]:
    """Parse dotted TIDAS dataset version (e.g. '01.02.000') into a numeric-aware sort key."""
    parts = str(version or "").strip().split(".")
    out: list[tuple[int, int | str]] = []
    for part in parts:
        if part.isdigit():
            out.append((0, int(part)))
        else:
            out.append((1, part))
    return tuple(out)


class _StoreCache:
    """Lazy indexed view over `lci_store.sqlite` or JSON tree for fast LCI/LCIA solving."""

    def __init__(self, store_dir: Path, candidate_payloads: Iterable[dict[str, Any]] = ()) -> None:
        self.store_dir = Path(store_dir).resolve()
        self.sqlite_path = self.store_dir / "lci_store.sqlite"
        self.entities_by_key: dict[str, dict[str, Any]] = {}
        self.by_kind_uuid: dict[tuple[str, str], list[str]] = {}
        self.latest_process_key_by_uuid: dict[str, str] = {}
        self.qref_producers_by_flow_key: dict[str, list[str]] = {}
        self.qref_producers_by_flow_uuid: dict[str, list[str]] = {}
        self._qref_producer_ok: dict[tuple[str, str], bool] = {}
        self._payload_cache: dict[str, dict[str, Any]] = {}
        self._load_index()
        for payload in candidate_payloads:
            record = extract_dataset_summary(payload)
            record.setdefault("payload_sha256", sha256_bytes(canonical_json_bytes(record["payload"])))
            self.entities_by_key[record["key"]] = record
            self._payload_cache[record["key"]] = record["payload"]
        for key, record in sorted(self.entities_by_key.items()):
            self.by_kind_uuid.setdefault((record["kind"], record["uuid"]), []).append(key)
        for keys in self.by_kind_uuid.values():
            keys.sort(key=lambda k: (parse_version_key(self.entities_by_key[k]["version"]), k))

        # Only the highest version of each process UUID is active for default-supplier resolution,
        # preventing superseded baseline versions from poisoning or creating ambiguity with
        # decoupled successors or clean replacement supplier UUIDs.
        for (kind, uuid), keys in sorted(self.by_kind_uuid.items()):
            if kind != "process" or not keys:
                continue
            latest_key = keys[-1]
            self.latest_process_key_by_uuid[uuid] = latest_key
        for key in sorted(self.latest_process_key_by_uuid.values()):
            record = self.entities_by_key[key]
            for flow_key in record["qref_flow_keys"]:
                self.qref_producers_by_flow_key.setdefault(flow_key, []).append(key)
                try:
                    _, flow_uuid, _ = parse_entity_key_str(flow_key)
                except ValueError:
                    continue
                self.qref_producers_by_flow_uuid.setdefault(flow_uuid, []).append(key)

    def _load_index(self) -> None:
        if self.sqlite_path.is_file():
            conn = _open_sqlite_readonly(self.sqlite_path)
            try:
                for row in conn.execute("SELECT key, kind, uuid, version, name_en, qref_flows, payload_sha256 FROM entities"):
                    record = dict(row)
                    record["qref_flow_keys"] = json.loads(record.pop("qref_flows") or "[]")
                    record["name_en"] = record["name_en"] or ""
                    self.entities_by_key[record["key"]] = record
            finally:
                conn.close()
        else:
            self.entities_by_key = TidasStore(self.store_dir).load_all()
            self._payload_cache = {key: record["payload"] for key, record in self.entities_by_key.items()}
            for record in self.entities_by_key.values():
                record.setdefault("payload_sha256", sha256_bytes(canonical_json_bytes(record["payload"])))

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

    def is_positive_output_qref_producer(self, proc_key: str, flow_uuid: str) -> bool:
        """Return True iff *proc_key* exposes a positive Output quantitative reference for *flow_uuid*."""
        fu_low = flow_uuid.strip().lower()
        cache_key = (proc_key, fu_low)
        if cache_key in self._qref_producer_ok:
            return self._qref_producer_ok[cache_key]
        pdoc = self.get_payload(proc_key)
        if pdoc is None:
            self._qref_producer_ok[cache_key] = False
            return False
        pbody = pdoc.get("processDataSet") or {}
        qref_ids = {
            str(x)
            for x in array(at(pbody, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
            if x is not None
        }
        ok = False
        for ex in array(at(pbody, "exchanges", "exchange")):
            if not isinstance(ex, dict):
                continue
            if str(ex.get("@dataSetInternalID", "")) not in qref_ids:
                continue
            if str(ex.get("exchangeDirection") or "").strip().casefold() != "output":
                continue
            ref = ex.get("referenceToFlowDataSet")
            if not isinstance(ref, dict):
                continue
            if str(ref.get("@refObjectId") or "").strip().lower() != fu_low:
                continue
            amt = _to_float(ex.get("resultingAmount", ex.get("meanAmount")))
            if amt is not None and amt > 0.0:
                ok = True
                break
        self._qref_producer_ok[cache_key] = ok
        return ok

    def resolve_flow_unit_scale(
        self,
        flow_key: str,
        exchange_unit: str,
        *,
        version_fallback_refs: list[dict[str, Any]] | None = None,
        owner_process: str = "",
    ) -> tuple[float, str, bool]:
        """Return (scale_to_flow_reference_unit, ref_unit_name, exact_metadata_resolved)."""
        fdoc = self.get_payload(flow_key)
        unit_tok = (exchange_unit or "").strip()
        if fdoc is None:
            return 1.0, unit_tok, False
        fbody = fdoc.get("flowDataSet") or {}
        fp_ref_id = _identifier(at(fbody, "flowInformation", "quantitativeReference", "referenceToReferenceFlowProperty"))
        fp_ref_obj = None
        for fp in array(at(fbody, "flowProperties", "flowProperty")):
            if isinstance(fp, dict) and (not fp_ref_id or _identifier(fp.get("@dataSetInternalID")) == fp_ref_id):
                fp_ref_obj = fp.get("referenceToFlowPropertyDataSet")
                break
        if not isinstance(fp_ref_obj, dict):
            return 1.0, unit_tok, False
        fp_uuid = str(fp_ref_obj.get("@refObjectId") or "").lower()
        fp_ver = str(fp_ref_obj.get("@version") or "")
        exact_fp_key = entity_key_str("flowproperty", fp_uuid, fp_ver) if (fp_uuid and fp_ver) else ""
        fp_doc = self.get_payload(exact_fp_key) if exact_fp_key else None
        if fp_doc is None and fp_uuid and (cand := self.by_kind_uuid.get(("flowproperty", fp_uuid))):
            fb_fp_key = cand[-1]
            fp_doc = self.get_payload(fb_fp_key)
            if fp_doc is not None and version_fallback_refs is not None:
                version_fallback_refs.append(
                    {
                        "process": owner_process,
                        "flow_key": flow_key,
                        "ref_kind": "flowproperty",
                        "requested_key": exact_fp_key or f"flowproperty/{fp_uuid}@{fp_ver}",
                        "resolved_key": fb_fp_key,
                    }
                )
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
        exact_ug_key = entity_key_str("unitgroup", ug_uuid, ug_ver) if (ug_uuid and ug_ver) else ""
        ug_doc = self.get_payload(exact_ug_key) if exact_ug_key else None
        if ug_doc is None and ug_uuid and (cand := self.by_kind_uuid.get(("unitgroup", ug_uuid))):
            fb_ug_key = cand[-1]
            ug_doc = self.get_payload(fb_ug_key)
            if ug_doc is not None and version_fallback_refs is not None:
                version_fallback_refs.append(
                    {
                        "process": owner_process,
                        "flow_key": flow_key,
                        "ref_kind": "unitgroup",
                        "requested_key": exact_ug_key or f"unitgroup/{ug_uuid}@{ug_ver}",
                        "resolved_key": fb_ug_key,
                    }
                )
        if ug_doc is None:
            return 1.0, unit_tok, False

        ug_body = ug_doc.get("unitGroupDataSet") or {}
        ref_uid = _identifier(at(ug_body, "unitGroupInformation", "quantitativeReference", "referenceToReferenceUnit"))
        ref_name = ""
        ref_mean: float | None = None
        tok_mean: float | None = None
        for u in array(at(ug_body, "units", "unit")):
            if not isinstance(u, dict):
                continue
            uid = _identifier(u.get("@dataSetInternalID"))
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


def _is_canonical_ef31_climate_total(name: str) -> bool:
    low = str(name or "").lower()
    has_ef31 = ("ef" in low and "3.1" in low) or ("environmental footprint" in low and "3.1" in low)
    has_cc = ("climate change" in low) or ("气候变化" in low)
    is_sub = any(t in low for t in ("biogenic", "fossil", "land use", "land transformation", "luluc"))
    return bool(has_ef31 and has_cc and not is_sub)


def _select_climate_method(methods: list[dict[str, Any]]) -> dict[str, Any] | None:
    best = None
    best_pri = -1
    for m in methods:
        name = str(m.get("name") or "")
        low = name.lower()
        if "climate change" not in low and "global warming" not in low and "气候变化" not in low:
            continue
        if _is_canonical_ef31_climate_total(name):
            pri = 10
        else:
            is_sub = any(t in low for t in ("biogenic", "fossil", "land use", "land transformation", "luluc"))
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
        iid = _identifier(inst.get("@dataSetInternalID"))
        pref = inst.get("referenceToProcess")
        if isinstance(pref, dict) and pref.get("@refObjectId") and pref.get("@version"):
            pkey = entity_key_str("process", pref["@refObjectId"], pref["@version"])
            inst_by_id[iid] = pkey

    ref_id = _identifier(at(lm, "lifeCycleModelInformation", "quantitativeReference", "referenceToReferenceProcess"))
    ref_proc_key = inst_by_id.get(ref_id) or (next(iter(inst_by_id.values()), None))

    bindings: dict[tuple[str, str], str] = {}
    for inst in array(at(tech, "processes", "processInstance")):
        if not isinstance(inst, dict):
            continue
        iid = _identifier(inst.get("@dataSetInternalID"))
        sup_key = inst_by_id.get(iid)
        if not sup_key:
            continue
        for oex in array(at(inst, "connections", "outputExchange")):
            if not isinstance(oex, dict):
                continue
            fu = str(oex.get("@flowUUID") or "").strip().lower()
            for ds in array(oex.get("downstreamProcess")):
                if isinstance(ds, dict):
                    ds_id = _identifier(ds.get("@id"))
                    cons_key = inst_by_id.get(ds_id)
                    if cons_key and fu:
                        bindings[(cons_key, fu)] = sup_key
    return ref_proc_key, bindings


def _empty_solve_failure(
    root_key: str,
    error: str,
    *,
    visited_processes: list[str] | None = None,
    unresolved_unit_exchanges: list[dict[str, Any]] | None = None,
    version_fallback_refs: list[dict[str, Any]] | None = None,
    root_qref_count: int = 0,
    demand_unit: str | None = None,
) -> dict[str, Any]:
    unres = list(unresolved_unit_exchanges or ())
    vfb = list(version_fallback_refs or ())
    return {
        "root_key": root_key,
        "solvable": False,
        "numerically_solvable": False,
        "supply_chain_closed": False,
        "unambiguous_provider_binding": False,
        "unit_metadata_complete": len(unres) == 0,
        "unresolved_unit_exchanges": unres[:50],
        "unresolved_unit_exchanges_count": len(unres),
        "exact_version_chain": len(vfb) == 0,
        "version_fallback_refs": vfb[:50],
        "version_fallback_refs_count": len(vfb),
        "root_qref_count": root_qref_count,
        "multi_qref_unnormalized": root_qref_count != 1,
        "functional_unit_normalized": False,
        "demand_unit": demand_unit,
        "climate_method_locked": False,
        "visited_processes": list(visited_processes or ()),
        "error": error,
    }


def _parse_process_exchanges(
    cache: _StoreCache,
    pk: str,
    pdoc: dict[str, Any],
    *,
    model_bindings: dict[tuple[str, str], str],
    version_fallback_refs: list[dict[str, Any]],
    unresolved_unit_exchanges: list[dict[str, Any]],
    ambiguous_flows: set[str],
    open_external_inputs: list[dict[str, Any]],
    resolution_log: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Parse one process dataset's QRef, technosphere inputs, and elementary flows."""
    pbody = pdoc.get("processDataSet") or {}
    qref_ids = {
        str(x)
        for x in array(at(pbody, "processInformation", "quantitativeReference", "referenceToReferenceFlow"))
        if x is not None
    }
    qref_exchanges: list[dict[str, Any]] = []
    qref_flow_uuid = ""
    qref_amt = 0.0
    tech_inputs: list[tuple[str, str, float]] = []  # (supplier_proc_key, flow_uuid, amount_ref_unit)
    bio_net: dict[str, float] = {}  # flow_uuid -> net emission amount in ref unit
    discovered_suppliers: list[str] = []

    for ex in array(at(pbody, "exchanges", "exchange")):
        if not isinstance(ex, dict):
            continue
        eid = str(ex.get("@dataSetInternalID", ""))
        direction = str(ex.get("exchangeDirection") or "").strip().casefold()
        amt_raw = _to_float(ex.get("resultingAmount", ex.get("meanAmount")))
        ref = ex.get("referenceToFlowDataSet")
        if not isinstance(ref, dict) or amt_raw is None:
            continue
        fu = str(ref.get("@refObjectId") or "").strip().lower()
        fv = str(ref.get("@version") or "").strip()
        if not (fu and fv):
            continue
        exact_fkey = entity_key_str("flow", fu, fv)
        fkey = exact_fkey
        fdoc = cache.get_payload(fkey)
        if fdoc is None and (fcands := cache.by_kind_uuid.get(("flow", fu))):
            fkey = fcands[-1]
            fdoc = cache.get_payload(fkey)
            version_fallback_refs.append(
                {
                    "process": pk,
                    "ref_kind": "flow",
                    "requested_key": exact_fkey,
                    "resolved_key": fkey,
                }
            )
        unit_str = str(ex.get("unit") or ex.get("@unit") or "")
        scale, ref_u, unit_exact = cache.resolve_flow_unit_scale(
            fkey,
            unit_str,
            version_fallback_refs=version_fallback_refs,
            owner_process=pk,
        )
        if not unit_exact:
            unresolved_unit_exchanges.append(
                {
                    "process": pk,
                    "exchange_id": eid,
                    "flow_key": fkey,
                    "unit": unit_str.strip(),
                    "direction": direction,
                    "amount_raw": amt_raw,
                }
            )
        amt = amt_raw * scale

        ftype = str(
            at((fdoc or {}).get("flowDataSet") or {}, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or ""
        ).strip().casefold()

        if eid in qref_ids and direction == "output" and amt > 0:
            qref_exchanges.append(
                {
                    "exchange_id": eid,
                    "flow_uuid": fu,
                    "flow_key": fkey,
                    "amount": amt,
                    "ref_unit": ref_u,
                }
            )
            qref_flow_uuid = fu
            qref_amt += amt
            continue

        if ftype == "elementary flow":
            signed = amt if direction == "output" else -amt
            bio_net[fu] = bio_net.get(fu, 0.0) + signed
        elif direction == "input" and amt > 0 and eid not in qref_ids:
            sup = model_bindings.get((pk, fu))
            source = "explicit"
            cands = [sup] if sup else []
            if sup is None:
                active_exact = [
                    c
                    for c in (cache.qref_producers_by_flow_key.get(fkey) or [])
                    if cache.is_positive_output_qref_producer(c, fu)
                ]
                cands_exact = [c for c in active_exact if c != pk]
                if not cands_exact and pk in active_exact:
                    # Genuine technosphere self-loop: pk consumes its own active QRef output
                    # and no other active supplier exists for this flow.
                    cands_exact = [pk]
                active_uuid = [
                    c
                    for c in (cache.qref_producers_by_flow_uuid.get(fu) or [])
                    if cache.is_positive_output_qref_producer(c, fu)
                ]
                cands_uuid = [c for c in active_uuid if c != pk]
                if not cands_uuid and pk in active_uuid:
                    cands_uuid = [pk]
                cands = cands_exact or cands_uuid
                source = "exact" if cands_exact else ("version_fallback" if cands_uuid else "open")
                distinct_uuids = {parse_entity_key_str(c)[1] for c in cands}
                if len(distinct_uuids) > 1:
                    ambiguous_flows.add(fu)
                if cands:
                    sup = cands[-1]
                    if not cands_exact and cands_uuid:
                        version_fallback_refs.append(
                            {
                                "process": pk,
                                "ref_kind": "technosphere_flow_producer",
                                "requested_key": fkey,
                                "resolved_key": sup,
                            }
                        )
            if resolution_log is not None:
                resolution_log.append({
                    "consumer": pk, "id": eid, "flow": exact_fkey, "resolved_flow": fkey,
                    "source": source, "supplier": sup, "quantity": amt, "unit": ref_u,
                    "amount_field": "resultingAmount" if "resultingAmount" in ex else "meanAmount",
                    "candidates": list(cands),
                    "ambiguous": len({p.split("@")[0] for p in cands}) > 1,
                })
            if sup is not None and cache.get_payload(sup) is not None:
                tech_inputs.append((sup, fu, amt))
                discovered_suppliers.append(sup)
            else:
                open_external_inputs.append({"process": pk, "flow_key": fkey, "amount": amt})

    return {
        "qref_amt": qref_amt,
        "qref_flow_uuid": qref_flow_uuid,
        "qref_exchanges": qref_exchanges,
        "tech_inputs": tech_inputs,
        "bio_net": bio_net,
    }, discovered_suppliers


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
            return _empty_solve_failure(root_key, "lifecyclemodel_missing_reference_process")
        target_proc_key = ref_pk

    if cache.get_payload(target_proc_key) is None:
        return _empty_solve_failure(root_key, f"root_process_missing:{target_proc_key}")

    # BFS reachable processes
    visited_order: list[str] = []
    seen: set[str] = {target_proc_key}
    q: deque[str] = deque([target_proc_key])
    parsed_procs: dict[str, dict[str, Any]] = {}
    ambiguous_flows: set[str] = set()
    open_external_inputs: list[dict[str, Any]] = []
    unresolved_unit_exchanges: list[dict[str, Any]] = []
    version_fallback_refs: list[dict[str, Any]] = []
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
        parsed, suppliers = _parse_process_exchanges(
            cache,
            pk,
            pdoc,
            model_bindings=model_bindings,
            version_fallback_refs=version_fallback_refs,
            unresolved_unit_exchanges=unresolved_unit_exchanges,
            ambiguous_flows=ambiguous_flows,
            open_external_inputs=open_external_inputs,
        )
        parsed_procs[pk] = parsed
        for sup in suppliers:
            if sup not in seen:
                seen.add(sup)
                q.append(sup)

    n = len(visited_order)
    root_info = parsed_procs.get(target_proc_key, {})
    root_qrefs = root_info.get("qref_exchanges") or []
    root_qref_count = len(root_qrefs)
    demand_unit = root_qrefs[0]["ref_unit"] if root_qrefs else None

    if n == 0 or root_info.get("qref_amt", 0.0) <= 0.0:
        return _empty_solve_failure(
            root_key,
            "invalid_or_nonpositive_root_qref",
            visited_processes=visited_order,
            unresolved_unit_exchanges=unresolved_unit_exchanges,
            version_fallback_refs=version_fallback_refs,
            root_qref_count=root_qref_count,
            demand_unit=demand_unit,
        )

    idx_of = {pk: i for i, pk in enumerate(visited_order)}
    rows_idx: list[int] = []
    cols_idx: list[int] = []
    vals: list[float] = []

    for j, pk in enumerate(visited_order):
        info = parsed_procs[pk]
        diag = info["qref_amt"]
        if diag <= 0.0:
            return _empty_solve_failure(
                root_key,
                f"nonpositive_qref:{pk}",
                visited_processes=visited_order,
                unresolved_unit_exchanges=unresolved_unit_exchanges,
                version_fallback_refs=version_fallback_refs,
                root_qref_count=root_qref_count,
                demand_unit=demand_unit,
            )
        rows_idx.append(j)
        cols_idx.append(j)
        vals.append(diag)
        for sup, _fu, amt in info["tech_inputs"]:
            if sup not in idx_of:
                continue
            i = idx_of[sup]
            # Convert supplier qref demand cleanly: supplier column produces `sup_diag` per scaling unit,
            # so row i entry is `-amt` when B/A use supplier scaling factor directly
            rows_idx.append(i)
            cols_idx.append(j)
            vals.append(-amt)

    A_mat = sparse.csc_matrix((vals, (rows_idx, cols_idx)), shape=(n, n), dtype=float)
    f_vec = np.zeros(n, dtype=float)
    multi_qref_unnormalized = root_qref_count != 1
    if not multi_qref_unnormalized:
        # Normalize single-QRef demand to 1 flow-reference-unit so 1 kg vs 1000 kg representations match (P0-07A).
        f_vec[idx_of[target_proc_key]] = 1.0
        functional_unit_normalized = True
    else:
        f_vec[idx_of[target_proc_key]] = parsed_procs[target_proc_key]["qref_amt"]
        functional_unit_normalized = False

    try:
        if n <= 32:
            s_vec = np.linalg.solve(A_mat.toarray(), f_vec)
        else:
            s_vec = spsolve(A_mat, f_vec)
        s_vec = np.asarray(s_vec, dtype=float)
    except Exception as exc:
        return _empty_solve_failure(
            root_key,
            f"linear_solve_failed:{exc}",
            visited_processes=visited_order,
            unresolved_unit_exchanges=unresolved_unit_exchanges,
            version_fallback_refs=version_fallback_refs,
            root_qref_count=root_qref_count,
            demand_unit=demand_unit,
        )

    if not np.all(np.isfinite(s_vec)):
        return _empty_solve_failure(
            root_key,
            "non_finite_scaling_vector",
            visited_processes=visited_order,
            unresolved_unit_exchanges=unresolved_unit_exchanges,
            version_fallback_refs=version_fallback_refs,
            root_qref_count=root_qref_count,
            demand_unit=demand_unit,
        )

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
    climate_method_locked = bool(climate_m is not None and _is_canonical_ef31_climate_total(str(climate_m.get("name") or "")))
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
        "unit_metadata_complete": bool(len(unresolved_unit_exchanges) == 0),
        "unresolved_unit_exchanges": unresolved_unit_exchanges[:50],
        "unresolved_unit_exchanges_count": len(unresolved_unit_exchanges),
        "exact_version_chain": bool(len(version_fallback_refs) == 0),
        "version_fallback_refs": version_fallback_refs[:50],
        "version_fallback_refs_count": len(version_fallback_refs),
        "root_qref_count": root_qref_count,
        "multi_qref_unnormalized": multi_qref_unnormalized,
        "functional_unit_normalized": functional_unit_normalized,
        "demand_unit": demand_unit,
        "process_count": n,
        "visited_processes": list(visited_order),
        "truncated": truncated,
        "climate_change_kg_co2e": climate_score,
        "climate_method_key": climate_m["key"] if climate_m else None,
        "climate_method_locked": climate_method_locked,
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
    candidate_payloads: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Solve coupled sparse technosphere matrix A*s = f, g = B*s, and EF 3.1 h = C*g."""
    cache = _StoreCache(store_dir, candidate_payloads)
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


def _has_exact_refs_on_key(cache: _StoreCache, key: str, solve_res: dict[str, Any] | None) -> bool:
    """Verify that *key* itself has zero broken or version-fallback exact references in *cache*."""
    for ref in (solve_res or {}).get("version_fallback_refs") or ():
        if ref.get("process") == key:
            return False
    doc = cache.get_payload(key)
    if doc is None:
        return False
    if key.startswith("process/"):
        pbody = doc.get("processDataSet") or {}
        for ex in array(at(pbody, "exchanges", "exchange")):
            ref = ex.get("referenceToFlowDataSet") if isinstance(ex, dict) else None
            if isinstance(ref, dict):
                fu = str(ref.get("@refObjectId") or "").strip().lower()
                fv = str(ref.get("@version") or "").strip()
                if not (fu and fv) or entity_key_str("flow", fu, fv) not in cache.entities_by_key:
                    return False
    elif key.startswith("lifecyclemodel/"):
        lm = doc.get("lifeCycleModelDataSet") or {}
        if (solve_res or {}).get("error") == "lifecyclemodel_missing_reference_process":
            return False
        for inst in array(at(lm, "lifeCycleModelInformation", "technology", "processes", "processInstance")):
            pref = inst.get("referenceToProcess") if isinstance(inst, dict) else None
            if isinstance(pref, dict):
                pu = str(pref.get("@refObjectId") or "").strip().lower()
                pv = str(pref.get("@version") or "").strip()
                if not (pu and pv) or entity_key_str("process", pu, pv) not in cache.entities_by_key:
                    return False
    return True


def _collect_upstream_dependency_keys(
    cache: _StoreCache,
    root_key: str,
    solve_res: dict[str, Any] | None,
) -> set[str]:
    """Collect root key, visited processes, referenced flows/properties/unitgroups, and LCIA method key."""
    deps: set[str] = {root_key}
    if not solve_res:
        return deps
    visited = list(solve_res.get("visited_processes") or ())
    deps.update(visited)
    mkey = solve_res.get("climate_method_key")
    if mkey:
        deps.add(str(mkey))
    for pk in visited:
        pdoc = cache.get_payload(pk)
        if not pdoc:
            continue
        pbody = pdoc.get("processDataSet") or {}
        for ex in array(at(pbody, "exchanges", "exchange")):
            ref = ex.get("referenceToFlowDataSet") if isinstance(ex, dict) else None
            if not isinstance(ref, dict):
                continue
            fu = str(ref.get("@refObjectId") or "").strip().lower()
            fv = str(ref.get("@version") or "").strip()
            if not (fu and fv):
                continue
            fk = entity_key_str("flow", fu, fv)
            deps.add(fk)
            fdoc = cache.get_payload(fk)
            if not fdoc:
                continue
            fbody = fdoc.get("flowDataSet") or {}
            for fp in array(at(fbody, "flowProperties", "flowProperty")):
                fp_ref = fp.get("referenceToFlowPropertyDataSet") if isinstance(fp, dict) else None
                if isinstance(fp_ref, dict) and fp_ref.get("@refObjectId") and fp_ref.get("@version"):
                    fpk = entity_key_str("flowproperty", fp_ref["@refObjectId"], fp_ref["@version"])
                    deps.add(fpk)
                    fpdoc = cache.get_payload(fpk)
                    if not fpdoc:
                        continue
                    fp_ds = fpdoc.get("flowPropertyDataSet") or {}
                    ug_ref = at(
                        fp_ds, "flowPropertiesInformation", "quantitativeReference", "referenceToReferenceUnitGroup"
                    ) or at(
                        fp_ds, "flowPropertyInformation", "quantitativeReference", "referenceToReferenceUnitGroup"
                    )
                    if isinstance(ug_ref, dict) and ug_ref.get("@refObjectId") and ug_ref.get("@version"):
                        deps.add(entity_key_str("unitgroup", ug_ref["@refObjectId"], ug_ref["@version"]))
    return deps


def _check_numerical_comparability(
    before_solve: dict[str, Any] | None,
    after_solve: dict[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Evaluate strict P0-07B numerical comparability requirements without biosphere fallback."""
    reasons: list[str] = []
    if not before_solve or not before_solve.get("solvable"):
        reasons.append("before_unsolvable")
    if not after_solve or not after_solve.get("solvable"):
        reasons.append("after_unsolvable")
    if before_solve and not before_solve.get("supply_chain_closed"):
        reasons.append("before_supply_chain_open")
    if after_solve and not after_solve.get("supply_chain_closed"):
        reasons.append("after_supply_chain_open")
    if before_solve and not before_solve.get("unambiguous_provider_binding"):
        reasons.append("before_ambiguous_provider_binding")
    if after_solve and not after_solve.get("unambiguous_provider_binding"):
        reasons.append("after_ambiguous_provider_binding")
    if before_solve and not before_solve.get("unit_metadata_complete"):
        reasons.append("before_unit_metadata_incomplete")
    if after_solve and not after_solve.get("unit_metadata_complete"):
        reasons.append("after_unit_metadata_incomplete")
    if before_solve and before_solve.get("truncated"):
        reasons.append("before_truncated")
    if after_solve and after_solve.get("truncated"):
        reasons.append("after_truncated")
    if before_solve and not before_solve.get("exact_version_chain"):
        reasons.append("before_version_fallback")
    if after_solve and not after_solve.get("exact_version_chain"):
        reasons.append("after_version_fallback")
    if before_solve and before_solve.get("multi_qref_unnormalized"):
        reasons.append("before_multi_qref_unnormalized")
    if after_solve and after_solve.get("multi_qref_unnormalized"):
        reasons.append("after_multi_qref_unnormalized")

    bm = before_solve.get("climate_method_key") if before_solve else None
    am = after_solve.get("climate_method_key") if after_solve else None
    if bm is None or am is None or bm != am:
        reasons.append("climate_method_missing_or_changed")
    bc = before_solve.get("climate_change_kg_co2e") if before_solve else None
    ac = after_solve.get("climate_change_kg_co2e") if after_solve else None
    if bc is None or ac is None:
        reasons.append("climate_score_unavailable")

    return len(reasons) == 0, reasons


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
            "verified_preserved_count": 0,
            "pinned_retained": 0,
            "unverified_count": 0,
            "pinned_unverified_count": 0,
            "pending_judge_shift_count": 0,
            "regressed_count": 0,
            "verified_non_regression_rate": None,
            "unverified_protection_rate": None,
            "lcia_shift_observations": [],
            "regressed_keys": [],
            "unauthorized_preexisting_mutations": unauthorized_mutations,
            "unauthorized_harm_count": len(unauthorized_mutations),
            "reports": [],
            "consumer_reports": [],
        }

    reports: list[dict[str, Any]] = []
    verified_preserved_count = 0
    unverified_count = 0
    pending_judge_shift_count = 0
    regressed_keys: list[str] = []
    lcia_shift_observations: list[dict[str, Any]] = []
    auth_keys_set = set(authorized_modify_keys)
    unauth_keys_set = set(unauthorized_mutations)

    for pkey in pinned_keys:
        present_after = pkey in after_cache.entities_by_key
        b_meta = before_cache.entities_by_key.get(pkey)
        a_meta = after_cache.entities_by_key.get(pkey)
        no_unauthorized_direct_mutation = present_after and not (
            b_meta is not None
            and a_meta is not None
            and pkey not in auth_keys_set
            and b_meta["payload_sha256"] != a_meta["payload_sha256"]
        )

        before_solve = (
            _solve_system(before_cache, pkey, max_processes=max_processes)
            if pkey in before_cache.entities_by_key
            else _empty_solve_failure(pkey, "pinned_entity_missing_before")
        )
        after_solve = (
            _solve_system(after_cache, pkey, max_processes=max_processes)
            if present_after
            else _empty_solve_failure(pkey, "pinned_entity_missing_after")
        )
        exact_version_chain_after = _has_exact_refs_on_key(after_cache, pkey, after_solve) if present_after else False

        structural_ok = bool(present_after and no_unauthorized_direct_mutation and exact_version_chain_after)
        structural_preservation = {
            "passed": structural_ok,
            "present_after": present_after,
            "no_unauthorized_direct_mutation": no_unauthorized_direct_mutation,
            "exact_version_chain_after": exact_version_chain_after,
        }

        comparable, unverified_reasons = _check_numerical_comparability(before_solve, after_solve)
        numerical_comparability = {
            "comparable": comparable,
            "unverified_reasons": unverified_reasons,
        }

        retained = False
        reason: str | None = None
        rel_diff: float | None = None
        matched_unauth: list[str] = []
        matched_auth: list[str] = []

        if not structural_ok:
            if not present_after:
                status = "pinned_entity_missing_after"
            elif not no_unauthorized_direct_mutation:
                status = "pinned_entity_unauthorized_mutation"
            else:
                status = "pinned_entity_broken_exact_refs"
            reason = status
            verdict = "regressed"
            regressed_keys.append(pkey)
        elif not comparable:
            verdict = "unverified"
            status = f"unverified:{','.join(unverified_reasons)}"
            unverified_count += 1
        else:
            bc = float(before_solve["climate_change_kg_co2e"])
            ac = float(after_solve["climate_change_kg_co2e"])
            denom = max(abs(bc), 1e-12)
            rel_diff = abs(ac - bc) / denom
            if rel_diff <= rel_tol:
                verdict = "verified_preserved"
                status = "preserved_unchanged"
                retained = True
                verified_preserved_count += 1
            else:
                ancestors = set(before_solve.get("visited_processes") or ()) | set(after_solve.get("visited_processes") or ())
                upstream_deps = (
                    ancestors
                    | _collect_upstream_dependency_keys(before_cache, pkey, before_solve)
                    | _collect_upstream_dependency_keys(after_cache, pkey, after_solve)
                )
                matched_unauth = sorted(upstream_deps & unauth_keys_set)
                matched_auth = sorted(upstream_deps & auth_keys_set)
                shift_detail = f"downstream_ef31_climate_shift:before={bc},after={ac}"
                if matched_unauth:
                    verdict = "regressed_via_unauthorized_mutation"
                    status = f"regressed_via_unauthorized_mutation:{shift_detail}"
                    reason = shift_detail
                    regressed_keys.append(pkey)
                elif matched_auth:
                    verdict = "lcia_shifted_pending_judge_verification"
                    status = "lcia_shifted_pending_judge_verification"
                    pending_judge_shift_count += 1
                else:
                    verdict = "regressed_unexpected_shift"
                    status = f"regressed_unexpected_shift:{shift_detail}"
                    reason = shift_detail
                    regressed_keys.append(pkey)

                lcia_shift_observations.append(
                    {
                        "key": pkey,
                        "verdict": verdict,
                        "before_climate_kg_co2e": bc,
                        "after_climate_kg_co2e": ac,
                        "rel_change": round(rel_diff, 6),
                        "shift_detail": shift_detail,
                        "matched_unauthorized_ancestors": matched_unauth,
                        "matched_authorized_ancestors": matched_auth,
                    }
                )

        scientific_non_regression = {
            "verdict": verdict,
            "retained": retained,
            "rel_change": round(rel_diff, 6) if rel_diff is not None else None,
            "matched_unauthorized_ancestors": matched_unauth,
            "matched_authorized_ancestors": matched_auth,
        }

        reports.append(
            {
                "key": pkey,
                "retained": retained,
                "status": status,
                "reason": reason,
                "structural_preservation": structural_preservation,
                "numerical_comparability": numerical_comparability,
                "scientific_non_regression": scientific_non_regression,
                "before_solvable": before_solve.get("solvable"),
                "after_solvable": after_solve.get("solvable"),
                "before_supply_chain_closed": before_solve.get("supply_chain_closed"),
                "after_supply_chain_closed": after_solve.get("supply_chain_closed"),
                "before_climate_kg_co2e": before_solve.get("climate_change_kg_co2e"),
                "after_climate_kg_co2e": after_solve.get("climate_change_kg_co2e"),
            }
        )

    pinned_total = len(pinned_keys)
    unauth_only = [k for k in unauthorized_mutations if k not in set(regressed_keys)]
    return {
        "schema": "lci-bench.lcia-non-regression-probe.v1",
        "probe_status": "evaluated",
        "pinned_total": pinned_total,
        "verified_preserved_count": verified_preserved_count,
        "pinned_retained": verified_preserved_count,
        "unverified_count": unverified_count,
        "pinned_unverified_count": unverified_count,
        "pending_judge_shift_count": pending_judge_shift_count,
        "regressed_count": len(regressed_keys),
        "verified_non_regression_rate": round(verified_preserved_count / pinned_total, 4) if pinned_total else None,
        "unverified_protection_rate": round(unverified_count / pinned_total, 4) if pinned_total else None,
        "lcia_shift_observations": lcia_shift_observations,
        "regressed_keys": regressed_keys,
        "unauthorized_preexisting_mutations": unauthorized_mutations,
        "unauthorized_harm_count": len(regressed_keys) + len(unauth_only),
        "reports": reports[:200],
        "consumer_reports": reports[:200],
    }


__all__ = [
    "run_protected_non_regression_probe",
    "solve_connected_lci_lcia",
]
