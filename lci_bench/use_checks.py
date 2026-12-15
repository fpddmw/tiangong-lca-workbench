"""Role-aware local evidence checks. No solver, remote calls or hidden answers."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import math
from typing import Any


def many(a):
    return a if isinstance(a, list) else ([] if a is None else [a])


def exact_key(kind: str, ref: dict) -> str:
    uid = ref.get("@refObjectId") or ref.get("@flowUUID")
    ver = ref.get("@version")
    return f"{kind}/{uid}@{ver}" if uid and ver else ""


def positive(v) -> bool:
    try:
        n = Decimal(str(v))
    except InvalidOperation:
        return False
    return n.is_finite() and n > 0


def ports(doc: dict) -> list[dict]:
    body = doc.get("processDataSet", {})
    qr = body.get("processInformation", {}).get("quantitativeReference", {})
    ids = {str(i) for i in many(qr.get("referenceToReferenceFlow")) if i is not None}
    result = []
    for x in many(body.get("exchanges", {}).get("exchange")):
        ref = x.get("referenceToFlowDataSet") or {}
        eid = str(x.get("@dataSetInternalID", ""))
        qty = x.get("resultingAmount")
        sources = many((x.get("referencesToDataSource") or {}).get("referenceToDataSource"))
        result.append(
            {
                "id": eid,
                "flow": exact_key("flow", ref),
                "direction": x.get("exchangeDirection"),
                "amount": qty,
                "unit": str(x.get("unit") or x.get("@unit") or ""),
                "positive": positive(qty),
                "reference": eid in ids,
                "sources": [exact_key("source", r) for r in sources if isinstance(r, dict)],
            }
        )
    return result


def inspect_function(process: dict, flow: str, direction: str) -> dict:
    """Distinguish occurrence, quantification and allocation. No automatic proof of eligibility."""
    if direction not in {"Input", "Output"} or not flow.startswith("flow/") or "@" not in flow:
        raise ValueError("Expected an exact flow and an Input/Output direction")
    xs = ports(process)
    matches = [x for x in xs if x["flow"] == flow and x["direction"] == direction]
    qrefs = [x for x in matches if x["positive"] and x["reference"]]
    n = sum(x["reference"] for x in xs)
    refs = many(
        process.get("processDataSet", {})
        .get("processInformation", {})
        .get("quantitativeReference", {})
        .get("referenceToReferenceFlow")
    )
    ids = [x["id"] for x in xs]
    if not matches:
        status = "missing"
    elif not any(x["positive"] for x in matches):
        status = "quantity_unverified"
    elif not qrefs:
        status = "occurrence_only"
    elif n != 1 or len(refs) != 1 or "" in ids or len(ids) != len(set(ids)):
        status = "joint_basis_unverified"
    else:
        status = "treatment_reference" if direction == "Input" else "product_reference"
    return {"status": status, "matches": matches, "qref_count": n, "scientific_review": "pending"}


def check_joint_account(account: dict) -> dict:
    """Check additive attributional burdens only, on ONE batch and common unit.

    Fraction equals attributed quantity divided by the shared total; a dedicated
    burden does not enter this denominator. No equation is imposed on substitution.
    """
    if account.get("method") != "attributional" or not all(
        account.get(k) for k in ("boundary", "period", "facility")
    ):
        return {"status": "unverified", "reason": "method_or_boundary"}
    outputs = account.get("products")
    totals = account.get("shared")
    if (
        not isinstance(outputs, list)
        or not isinstance(totals, dict)
        or not totals
        or len(outputs) < 2
        or not all(isinstance(x, dict) and x.get("product") for x in outputs)
        or len({x["product"] for x in outputs}) != len(outputs)
    ):
        return {"status": "unverified", "reason": "incomplete_products"}
    residuals = {}
    try:
        if any(set(x["allocated_shared"]) != set(totals) for x in outputs):
            raise ValueError
        for name, spec in totals.items():
            value = Decimal(str(spec["amount"]))
            if not positive(value) or not spec["unit"]:
                raise ValueError
            allocated = Decimal(0)
            for row in outputs:
                entry = row["allocated_shared"][name]
                if entry["unit"] != spec["unit"] or not row.get("basis"):
                    raise ValueError
                qty = Decimal(str(entry["amount"]))
                if not qty.is_finite() or qty < 0:
                    raise ValueError
                allocated += qty
            residuals[name] = float((allocated - value) / value)
            if not math.isfinite(residuals[name]):
                raise ValueError
    except (KeyError, ArithmeticError, TypeError, ValueError):
        return {"status": "unverified", "reason": "unresolved_amount_or_basis"}
    return {
        "status": "balanced" if all(abs(v) <= 1e-6 for v in residuals.values()) else "imbalance",
        "relative_residuals": residuals,
        "scientific_review": "pending",
    }


def model_edges(doc: dict) -> list[dict[str, Any]]:
    """Extract links by instance ID, including the literal zero and exact end versions."""
    info = doc["lifeCycleModelDataSet"]["lifeCycleModelInformation"]
    seq = many(info["technology"]["processes"]["processInstance"])
    nodes = {str(p["@dataSetInternalID"]): p for p in seq}
    if len(nodes) != len(seq):
        raise ValueError("Ambiguous instance id")
    out = []
    for src_id, upstream in nodes.items():
        for link in many(upstream.get("connections", {}).get("outputExchange")):
            for dest in many(link.get("downstreamProcess")):
                dst_id = str(dest.get("@id", ""))
                dn = nodes.get(dst_id, {})
                out.append(
                    dict(
                        upstream=exact_key("process", upstream.get("referenceToProcess", {})),
                        downstream=exact_key("process", dn.get("referenceToProcess", {})),
                        flow=exact_key("flow", link),
                        input_flow=exact_key("flow", dest),
                        from_id=src_id,
                        to_id=dst_id,
                        from_factor=upstream.get("@multiplicationFactor", upstream.get("scalingFactor")),
                        to_factor=dn.get("@multiplicationFactor", dn.get("scalingFactor")),
                    )
                )
    return out
