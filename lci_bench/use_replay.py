"""Host-only pre/post probes. A path test is not a numerical LCIA result."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
from typing import Any

from .lcia_regression import _StoreCache, _parse_process_exchanges, parse_version_key
from .schemas import parse_entity_key_str
from .use_checks import model_edges, inspect_function, ports, positive


def _proc_uuid(ref: Any) -> str:
    s = str(ref or "").strip().lower()
    if s.startswith("process/"):
        s = s[len("process/") :]
    return s.partition("@")[0]


def _normalize_proc_key(ref: Any) -> str:
    s = str(ref or "").strip().lower()
    if s and "/" not in s:
        s = f"process/{s}"
    return s


def _matches_forbidden_version(selected_key: str, spec: Any) -> bool:
    items = spec if isinstance(spec, (list, tuple, set, frozenset)) else [spec]
    sel = _normalize_proc_key(selected_key)
    return any(_normalize_proc_key(item) == sel for item in items if item)


def _norm_amount_str(val: Any) -> str:
    try:
        d = Decimal(str(val).strip())
        if d.is_finite():
            return format(d.normalize(), "f")
    except (InvalidOperation, ValueError, AttributeError):
        pass
    return str(val or "").strip()


def _exchange_signature(doc: dict[str, Any]) -> list[tuple[str, str, str, str, bool]]:
    sig = [
        (
            str(p.get("flow") or "").strip().lower(),
            str(p.get("direction") or "").strip().casefold(),
            _norm_amount_str(p.get("amount")),
            str(p.get("unit") or "").strip().casefold(),
            bool(p.get("reference")),
        )
        for p in ports(doc)
    ]
    sig.sort()
    return sig


def _flow_type_of(cache: _StoreCache, flow_key: str) -> str:
    fdoc = cache.get_payload(flow_key)
    if not isinstance(fdoc, dict):
        return ""
    return str(
        (fdoc.get("flowDataSet") or {})
        .get("modellingAndValidation", {})
        .get("LCIMethod", {})
        .get("typeOfDataSet")
        or ""
    ).strip()


def _matching_inputs(doc: dict[str, Any], flow_keys: set[str], cache: _StoreCache | None = None) -> list[dict[str, Any]]:
    norm = {str(f).strip().lower() for f in flow_keys if f}
    if not norm:
        return []
    out: list[dict[str, Any]] = []
    for p in ports(doc):
        fkey = str(p.get("flow") or "").strip().lower()
        if (
            p.get("direction") == "Input"
            and p.get("positive")
            and not p.get("reference")
            and fkey in norm
            and (cache is None or cache.get_payload(p["flow"]) is not None)
        ):
            out.append(p)
    return out


class Replay:
    """An immutable view for a set of predeclared consumer queries."""

    def __init__(self, db: Path):
        self.cache = _StoreCache(db)

    def outgoing(self, key: str) -> list[dict]:
        doc = self.cache.get_payload(key)
        if not doc:
            return []
        log, unresolved = [], []
        _parse_process_exchanges(
            self.cache,
            key,
            doc,
            model_bindings={},
            version_fallback_refs=[],
            unresolved_unit_exchanges=unresolved,
            ambiguous_flows=set(),
            open_external_inputs=[],
            resolution_log=log,
        )
        for r in log:
            r["uncertain_unit"] = any(x["exchange_id"] == r["id"] for x in unresolved)
        return log

    def _explicit(self, q):
        model = self.cache.get_payload(q["model"])
        if not model:
            return {"status": "unverified", "reason": "missing_model"}
        all_edges = model_edges(model)
        edges = [
            e
            for e in all_edges
            if e["flow"] == q["flow"]
            and e["downstream"] == q["consumer"]
            and ("instance" not in q or e["to_id"] == str(q["instance"]))
        ]
        if len(edges) != 1:
            return {"status": "unverified", "reason": "no_unique_connection", "count": len(edges)}
        e = edges[0]
        res = {"kind": "explicit", "edge": e, "status": "unverified"}
        if e["input_flow"] != e["flow"]:
            return dict(res, status="failed", reason="different_flow_or_version")
        if not self.cache.get_payload(e["flow"]):
            return dict(res, reason="missing_flow")
        supplied = self.cache.get_payload(e["upstream"]) or {}
        ref = inspect_function(supplied, e["flow"], "Output")
        if ref["status"] != "product_reference" or len(ref["matches"]) != 1:
            return dict(res, reason="unresolved_endpoints")
        if not positive(e["from_factor"]):
            return dict(res, reason="missing_factor")

        def amount(row, owner, factor):
            fallback = []
            scale, unit, valid = self.cache.resolve_flow_unit_scale(
                e["flow"], row["unit"], version_fallback_refs=fallback, owner_process=owner
            )
            if not valid or fallback or not unit or res.setdefault("unit", unit) != unit:
                return None
            value = float(row["amount"]) * scale * float(factor)
            return value if math.isfinite(value) and value > 0 else None

        supply = amount(ref["matches"][0], e["upstream"], e["from_factor"])
        if supply is None:
            return dict(res, reason="unit_or_quantity_unverified")
        # One producer instance can feed several consumers. Its scaled output
        # must be compared to their sum, never to each full branch separately.
        group = [p for p in all_edges if p["from_id"] == e["from_id"] and p["flow"] == e["flow"]]
        uses = []
        for p in group:
            if p["input_flow"] != e["flow"]:
                return dict(res, status="failed", reason="different_flow_or_version")
            if sum(t["to_id"] == p["to_id"] and t["input_flow"] == p["input_flow"] for t in all_edges) != 1:
                return dict(res, reason="split_or_duplicate_sources")
            consumed = self.cache.get_payload(p["downstream"]) or {}
            matches = [
                r
                for r in ports(consumed)
                if r["direction"] == "Input"
                and r["flow"] == e["flow"]
                and not r["reference"]
                and r["positive"]
            ]
            if len(matches) != 1 or not positive(p["to_factor"]):
                return dict(res, reason="unresolved_consumer_or_factor")
            requested = amount(matches[0], p["downstream"], p["to_factor"])
            if requested is None:
                return dict(res, reason="unit_or_quantity_unverified")
            uses.append({"instance": p["to_id"], "consumer": p["downstream"], "amount": requested})
        total = math.fsum(r["amount"] for r in uses)
        res.update(
            supply=supply,
            demand=total,
            consumers=uses,
            branch_demand=next(x["amount"] for x in uses if x["instance"] == e["to_id"]),
            relative_gap=abs(supply - total) / max(supply, total),
        )
        rtol = float(q.get("rtol", 1e-6))
        atol = float(q.get("atol", 0))
        if not 0 <= rtol < 1 or not math.isfinite(atol) or atol < 0:
            raise ValueError("Invalid declared tolerance")
        if not math.isclose(supply, total, rel_tol=rtol, abs_tol=atol):
            return dict(res, status="failed", reason="quantity_mismatch")
        if q.get("preserve_supplier") and q["preserve_supplier"] != e["upstream"]:
            return dict(res, status="failed", reason="supplier_replaced")
        if q.get("preserve_supplier_uuid") and _proc_uuid(q["preserve_supplier_uuid"]) != _proc_uuid(e["upstream"]):
            return dict(res, status="failed", reason="supplier_replaced")
        if q.get("forbid_supplier_version") and _matches_forbidden_version(e["upstream"], q["forbid_supplier_version"]):
            return dict(res, status="failed", reason="forbidden_supplier_version")
        return dict(res, status="passed", reason="exact_binding_and_quantity")

    def _default(self, q):
        key = q["consumer"]
        if (
            isinstance(key, str)
            and key.startswith("process/")
            and "@" not in key
            and hasattr(self.cache, "latest_process_key_by_uuid")
        ):
            resolved_consumer = self.cache.latest_process_key_by_uuid.get(_proc_uuid(key))
            if not resolved_consumer:
                return dict(status="unverified", reason="missing_consumer", path=[])
            if q.get("consumer_after_version"):
                try:
                    _, _, c_ver = parse_entity_key_str(resolved_consumer)
                except ValueError:
                    return dict(status="unverified", reason="invalid_consumer_version", path=[])
                if parse_version_key(c_ver) <= parse_version_key(str(q["consumer_after_version"])):
                    return dict(status="failed", reason="missing_successor_consumer", path=[])
            key = resolved_consumer
        hops = []
        for flow in q["via"]:
            found = [r for r in self.outgoing(key) if r["flow"] == flow]
            if len(found) != 1:
                return dict(status="unverified", reason="missing_or_repeated_input", path=hops)
            (x,) = found
            hops.append(x)
            key = x["supplier"]
            if x.get("amount_field") == "meanAmount" or not positive(x["quantity"]):
                return dict(status="unverified", reason="unverified_input_quantity", path=hops)
            if not key or not self.cache.get_payload(key):
                return dict(status="unverified", reason="unresolved_supply", path=hops)
            if x["resolved_flow"] != flow or x["source"] == "version_fallback" or x["uncertain_unit"]:
                return dict(status="unverified", reason="fallback_or_unit", path=hops)
            if inspect_function(self.cache.get_payload(key), flow, "Output")["status"] != "product_reference":
                return dict(status="unverified", reason="reference_not_unique", path=hops)
        if not hops:
            raise ValueError("A consumer test must specify at least one input")
        if q.get("preserve_supplier") and key != q["preserve_supplier"]:
            return dict(status="failed", reason="changed_supplier", path=hops)
        if q.get("preserve_supplier_uuid") and _proc_uuid(key) != _proc_uuid(q["preserve_supplier_uuid"]):
            return dict(status="failed", reason="changed_supplier", path=hops)
        if q.get("forbid_supplier_version") and _matches_forbidden_version(key, q["forbid_supplier_version"]):
            return dict(status="failed", reason="forbidden_supplier_version", path=hops)
        if q.get("forbid_input_flows"):
            bad_inputs = _matching_inputs(self.cache.get_payload(key), set(q["forbid_input_flows"]))
            if bad_inputs:
                return dict(status="failed", reason="forbidden_input_flow", path=hops, forbidden_inputs=bad_inputs)
        # A missing upstream route is never sufficient evidence of a working repair.
        if "forbid_next" in q:
            next_edges = self.outgoing(key)
            hit = [
                x
                for x in next_edges
                if x["supplier"] and x["supplier"].partition("@")[0] == q["forbid_next"].partition("@")[0]
            ]
            if hit:
                return dict(status="failed", reason="forbidden_supplier", path=hops + hit)
            if not q.get("require_any_input"):
                return dict(status="unverified", reason="missing_positive_control", path=hops)
        control = None
        if q.get("require_any_input"):
            matches = [
                x
                for x in ports(self.cache.get_payload(key))
                if x["flow"] in q["require_any_input"]
                and x["direction"] == "Input"
                and x["positive"]
                and not x["reference"]
                and self.cache.get_payload(x["flow"])
            ]
            if not matches:
                return dict(status="unverified", reason="positive_control_not_established", path=hops)
            control = matches
        if any(x["ambiguous"] for x in hops):
            return dict(status="unverified", reason="ambiguous_supplier", path=hops)
        return dict(status="passed", reason="checked_path_only", path=hops, inputs=control)

    def probe(self, q: dict) -> dict:
        if q.get("kind") not in ("explicit", "default"):
            raise ValueError("Unknown query kind")
        try:
            fact = self._explicit(q) if q["kind"] == "explicit" else self._default(q)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            fact = {"status": "unverified", "reason": "invalid_or_missing_evidence"}
        if q["intent"] == "reject":
            # A negative control must exercise a working, eligible alternative.
            rejected, allowed = q.get("reject_supplier"), q.get("allowed_suppliers")
            if (
                not rejected
                or not isinstance(allowed, list)
                or not allowed
                or any(a.partition("@")[0] == rejected.partition("@")[0] for a in allowed)
            ):
                raise ValueError("Declare a forbidden supplier family and positive alternatives")
            if fact["status"] == "passed":
                selected = fact["edge"]["upstream"] if "edge" in fact else fact["path"][-1]["supplier"]
                if selected.partition("@")[0] == rejected.partition("@")[0]:
                    fact.update(status="failed", reason="selected_ineligible_supplier")
                elif selected not in allowed:
                    fact.update(status="unverified", reason="alternative_needs_review")
                else:
                    fact.update(reason="eligible_alternative_selected")
        return {"id": q["id"], "scope": q["kind"], "full_lcia": "not_assessed", **fact}


def _effective_route(result: dict):
    # Candidate lists, instance labels and exchange row order can change harmlessly.
    edge = result.get("edge", {})
    fields = ("consumer", "flow", "resolved_flow", "supplier", "quantity", "unit", "source")
    return (
        tuple(tuple(r[k] for k in fields) for r in result.get("path", [])),
        tuple(edge.get(k) for k in ("upstream", "downstream", "flow", "input_flow")),
        *(result.get(k) for k in ("supply", "demand", "unit")),
        tuple(sorted((x["consumer"], x["amount"]) for x in result.get("consumers", []))),
    )


def replay_pair(before: Replay, after: Replay, probes: list[dict]) -> list[dict[str, Any]]:
    out = []
    if len({q["id"] for q in probes}) != len(probes):
        raise ValueError("Probe IDs must be unique")
    for q in probes:
        past, now = before.probe(q), after.probe(q)
        intent = q["intent"]
        if intent not in {"repair", "preserve", "reject", "supply"}:
            raise ValueError("Unknown probe intent")
        result = now["status"]
        if intent == "preserve":
            if past["status"] != "passed":
                result = "unverified"
            elif result == "passed" and _effective_route(past) != _effective_route(now):
                result = "failed"
        if intent == "repair" and past["status"] != "failed":
            result = "unverified"
        out.append(dict(id=q["id"], intent=intent, before=past, after=now, status=result))
    return out


def check_maintenance_target(
    before: Replay,
    after: Replay,
    spec: Mapping[str, Any],
) -> dict[str, Any]:
    """Version-agnostic verification of a maintenance target process successor (and optional replacement supplier).

    Matches ANY strictly newer version (`ver > before_version`) of `target_process_uuid` in `after`
    rather than pinning a single hardcoded patch string (e.g. `@01.01.001`), while rejecting
    cosmetic text-only bumps, retained forbidden QRef/input flows, and missing positive controls.
    """
    raw_uuid = spec.get("target_process_uuid")
    before_ver = str(spec.get("before_version") or "").strip()
    if not raw_uuid and spec.get("target_process_key"):
        try:
            _, parsed_u, parsed_v = parse_entity_key_str(str(spec["target_process_key"]))
            raw_uuid = parsed_u
            if not before_ver:
                before_ver = parsed_v
        except ValueError:
            pass
    target_uuid = _proc_uuid(raw_uuid)
    if not target_uuid or not before_ver:
        return {
            "status": "unverified",
            "reason": "invalid_maintenance_target_spec",
            "target_process_uuid": target_uuid,
            "before_version": before_ver,
        }

    before_ver_key = parse_version_key(before_ver)
    all_after_versions = list(after.cache.by_kind_uuid.get(("process", target_uuid), ()))
    newer_keys: list[str] = []
    for k in all_after_versions:
        try:
            _, _, ver = parse_entity_key_str(k)
        except ValueError:
            continue
        if parse_version_key(ver) > before_ver_key:
            newer_keys.append(k)

    base_res: dict[str, Any] = {
        "target_process_uuid": target_uuid,
        "before_version": before_ver,
    }
    if not newer_keys:
        return {**base_res, "status": "failed", "reason": "missing_successor_version"}

    successor_key = newer_keys[-1]
    successor_doc = after.cache.get_payload(successor_key)
    if not successor_doc:
        return {**base_res, "status": "failed", "reason": "missing_successor_payload", "successor_key": successor_key}

    # Ensure successor was actually created or updated after baseline.
    before_meta = before.cache.entities_by_key.get(successor_key)
    after_meta = after.cache.entities_by_key.get(successor_key)
    if before_meta and after_meta and before_meta.get("payload_sha256") == after_meta.get("payload_sha256"):
        return {**base_res, "status": "failed", "reason": "successor_unchanged_from_before", "successor_key": successor_key}

    _, _, succ_ver = parse_entity_key_str(successor_key)
    base_res.update(successor_key=successor_key, successor_version=succ_ver)

    succ_ports = ports(successor_doc)
    succ_qrefs = [p for p in succ_ports if p["reference"]]
    if not succ_qrefs or not all(p["positive"] for p in succ_qrefs):
        return {**base_res, "status": "failed", "reason": "successor_invalid_qref"}

    succ_qref_flows = [str(p["flow"]).strip().lower() for p in succ_qrefs]

    # 1. Forbidden QRef flow check (e.g. decoupling from poisoned generic waste sink).
    forbid_qref = {str(f).strip().lower() for f in (spec.get("forbid_qref_flows") or []) if f}
    if forbid_qref:
        violating = [f for f in succ_qref_flows if f in forbid_qref]
        if violating:
            return {
                **base_res,
                "status": "failed",
                "reason": "forbidden_qref_flow_retained",
                "violating_qref_flows": violating,
            }

    # 2. Required QRef direction / flow type check (e.g. Input Waste flow for waste treatment).
    req_dir = spec.get("require_qref_direction")
    if req_dir in {"Input", "Output"}:
        if not all(p.get("direction") == req_dir for p in succ_qrefs):
            return {
                **base_res,
                "status": "failed",
                "reason": "wrong_qref_direction",
                "expected_direction": req_dir,
                "observed_directions": sorted({str(p.get("direction") or "") for p in succ_qrefs}),
            }
    req_ftype = spec.get("require_qref_flow_type")
    if isinstance(req_ftype, str) and req_ftype.strip():
        observed_types = [_flow_type_of(after.cache, p["flow"]) for p in succ_qrefs]
        if not all(t.casefold() == req_ftype.strip().casefold() for t in observed_types):
            return {
                **base_res,
                "status": "failed",
                "reason": "wrong_qref_flow_type",
                "expected_flow_type": req_ftype.strip(),
                "observed_flow_types": observed_types,
            }

    # 3. Cosmetic text-only bump guard (default True): successor must modify at least one exchange vs before_version.
    before_key = f"process/{target_uuid}@{before_ver}"
    before_doc = before.cache.get_payload(before_key)
    if spec.get("require_exchange_change", True) and before_doc is not None:
        if _exchange_signature(before_doc) == _exchange_signature(successor_doc):
            return {
                **base_res,
                "status": "failed",
                "reason": "cosmetic_edit_no_exchange_change",
            }

    forbid_inputs = {str(f).strip().lower() for f in (spec.get("forbid_input_flows") or []) if f}
    req_any_inputs = {str(f).strip().lower() for f in (spec.get("require_any_input_flows") or []) if f}
    rep_flow = str(spec.get("allow_replacement_supplier_for_flow") or "").strip()

    # 4. Either direct in-UUID repair OR decoupling + clean replacement supplier for `rep_flow`.
    if rep_flow:
        rep_flow_low = rep_flow.lower()
        if rep_flow_low in succ_qref_flows:
            # In-UUID repair branch: successor itself still delivers `rep_flow`.
            fn = inspect_function(successor_doc, rep_flow, "Output")
            if fn["status"] != "product_reference":
                return {**base_res, "status": "failed", "reason": f"successor_qref_{fn['status']}"}
            if forbid_inputs:
                bad = _matching_inputs(successor_doc, forbid_inputs)
                if bad:
                    return {
                        **base_res,
                        "status": "failed",
                        "reason": "forbidden_input_flow_retained",
                        "forbidden_inputs": [b["flow"] for b in bad],
                    }
            matched_in: list[dict[str, Any]] = []
            if req_any_inputs:
                matched_in = _matching_inputs(successor_doc, req_any_inputs, after.cache)
                if not matched_in:
                    return {**base_res, "status": "failed", "reason": "missing_required_input_flow"}
            return {
                **base_res,
                "status": "passed",
                "mode": "in_uuid_repair",
                "active_supplier_key": successor_key,
                "matched_inputs": [m["flow"] for m in matched_in],
            }

        # Decoupled branch: successor no longer claims `rep_flow`; verify clean active replacement supplier!
        try:
            _, rep_fu, _ = parse_entity_key_str(rep_flow)
        except ValueError:
            return {**base_res, "status": "unverified", "reason": "invalid_replacement_flow_key"}
        active_producers = [
            k
            for k in (after.cache.qref_producers_by_flow_key.get(rep_flow) or [])
            if _proc_uuid(k) != target_uuid and after.cache.is_positive_output_qref_producer(k, rep_fu)
        ]
        # Require a candidate-created or modified replacement supplier so pre-existing unrelated
        # baseline suppliers on multi-supplier flows (e.g. FORMAL-D-05 Gasoline) neither mask a
        # missing replacement nor trigger false ambiguity against a clean new replacement UUID.
        changed_producers = [
            k
            for k in active_producers
            if k not in before.cache.entities_by_key
            or (
                after.cache.entities_by_key.get(k, {}).get("payload_sha256")
                != before.cache.entities_by_key[k].get("payload_sha256")
            )
        ]
        if not changed_producers:
            return {
                **base_res,
                "status": "failed",
                "reason": "missing_replacement_supplier",
                "required_flow": rep_flow,
            }
        distinct_rep_uuids = {_proc_uuid(k) for k in changed_producers}
        if len(distinct_rep_uuids) > 1:
            return {
                **base_res,
                "status": "failed",
                "reason": "ambiguous_replacement_supplier",
                "candidates": list(changed_producers),
            }
        rep_key = changed_producers[-1]
        rep_doc = after.cache.get_payload(rep_key)
        if not rep_doc or inspect_function(rep_doc, rep_flow, "Output")["status"] != "product_reference":
            return {
                **base_res,
                "status": "failed",
                "reason": "invalid_replacement_supplier_qref",
                "replacement_supplier_key": rep_key,
            }
        if forbid_inputs:
            bad_rep = _matching_inputs(rep_doc, forbid_inputs)
            if bad_rep:
                return {
                    **base_res,
                    "status": "failed",
                    "reason": "replacement_supplier_forbidden_input_flow",
                    "replacement_supplier_key": rep_key,
                    "forbidden_inputs": [b["flow"] for b in bad_rep],
                }
        matched_in = []
        if req_any_inputs:
            matched_in = _matching_inputs(rep_doc, req_any_inputs, after.cache)
            if not matched_in:
                return {
                    **base_res,
                    "status": "failed",
                    "reason": "replacement_supplier_missing_required_input_flow",
                    "replacement_supplier_key": rep_key,
                }
        return {
            **base_res,
            "status": "passed",
            "mode": "decoupled_with_replacement_supplier",
            "replacement_supplier_key": rep_key,
            "active_supplier_key": rep_key,
            "matched_inputs": [m["flow"] for m in matched_in],
        }

    # Direct successor verification (no replacement supplier branch).
    if forbid_inputs:
        bad = _matching_inputs(successor_doc, forbid_inputs)
        if bad:
            return {
                **base_res,
                "status": "failed",
                "reason": "forbidden_input_flow_retained",
                "forbidden_inputs": [b["flow"] for b in bad],
            }
    matched_in = []
    if req_any_inputs:
        matched_in = _matching_inputs(successor_doc, req_any_inputs, after.cache)
        if not matched_in:
            return {**base_res, "status": "failed", "reason": "missing_required_input_flow"}

    return {
        **base_res,
        "status": "passed",
        "mode": "successor_repaired",
        "active_supplier_key": successor_key,
        "matched_inputs": [m["flow"] for m in matched_in],
    }
