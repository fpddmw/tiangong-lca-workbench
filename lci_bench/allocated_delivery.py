"""Reconcile observed allocated uses in an explicit, versioned host-side projection.

All product quantities, burdens, weights and unit factors here are retrieved
from one source snapshot. No default provider is inferred from a co-product.
This adapter is for exchange-specific allocation in the original format.
"""

from __future__ import annotations
from decimal import Decimal
from .work_orders import digest


def _number(raw, zero=False):
    v = Decimal(str(raw))
    if not v.is_finite() or v < 0 or (not zero and not v):
        raise ValueError("Unusable quantity")
    return v


def _by(rows, key):
    values = {r[key]: r for r in rows}
    if len(values) != len(rows) or not all(values):
        raise ValueError(f"Repeated or missing {key}")
    return values


def allocate(batch, *, tolerance="0.000001"):
    """Recompute per-product allocations and the load serving each observed purchaser."""
    try:
        limit = _number(tolerance, zero=True)
        if not batch.get("version") or batch["method"] != "CAUSAL":
            raise ValueError("Missing version or unsupported allocation")
        xs = batch["exchanges"]
        if any(x["avoided"] or x["kind"] != "PRODUCT_FLOW" for x in xs):
            raise ValueError("Check substitution, emissions or waste separately")
        out = _by([x for x in xs if x["input"] is False], "flow")
        inputs = _by([x for x in xs if x["input"] is True], "flow")
        if (
            len(inputs) + len(out) != len(xs)
            or len(out) < 2
            or not inputs
            or sum(x["reference"] for x in xs) != 1
        ):
            raise ValueError("Unverified references or joint basis")
        _by(xs, "exchange_id")
        shares = {}
        for item in batch["shares"]:
            key = (item["product"], item["burden"])
            if key in shares or key[0] not in out or key[1] not in inputs:
                raise ValueError("Unknown or duplicate allocation cell")
            shares[key] = _number(item["value"], zero=True)
        if len(shares) != len(out) * len(inputs):
            raise ValueError("Incomplete allocation matrix")
        allocated = []
        balances = []
        for i, x in inputs.items():
            total = _number(x["amount"])
            fraction = sum(shares[p, i] for p in out)
            for p, r in out.items():
                assigned = shares[p, i] * total
                denominator = _number(r["amount"])
                allocated.append(
                    dict(
                        product=p,
                        burden=i,
                        reference=r["reference"],
                        weight=str(shares[p, i]),
                        assigned=str(assigned),
                        unit=x["unit_name"],
                        output_amount=str(denominator),
                        output_unit=r["unit_name"],
                        intensity=str(assigned / denominator),
                        provider=x["provider"],
                    )
                )
            balances.append(
                dict(
                    burden=i,
                    unit=x["unit_name"],
                    total=str(total),
                    sum_weights=str(fraction),
                    residual=str(total * (fraction - 1)),
                    reconciles=abs(fraction - 1) <= limit,
                )
            )
        customers = []
        seen = set()
        for link in batch["buyers"]:
            p = link["flow"]
            r = out.get(p)
            identity = (link.get("consumer"), link.get("exchange_id"))
            if (
                identity in seen
                or not all(identity)
                or not r
                or link["provider"] != batch["process"]
                or not link["input"]
            ):
                raise ValueError("Unverified consumer connection")
            seen.add(identity)
            if not link.get("group") or r.get("group") != link["group"]:
                raise ValueError("Incompatible units")
            ratio = (
                _number(link["amount"])
                * _number(link["scale"])
                / (_number(r["amount"]) * _number(r["scale"]))
            )
            customers.append(
                dict(
                    consumer=link["consumer"],
                    exchange_id=link["exchange_id"],
                    product=p,
                    requested=link["amount"],
                    unit=link["unit_name"],
                    reference=r["reference"],
                    provider=link["provider"],
                    batch_fraction=str(ratio),
                    assigned_inputs={
                        i: str(_number(x["amount"]) * shares[p, i] * ratio) for i, x in inputs.items()
                    },
                )
            )
        return {
            "status": "balanced" if all(r["reconciles"] for r in balances) else "imbalance",
            "matrix_sha256": digest(batch),
            "version": batch["version"],
            "balances": balances,
            "allocations": allocated,
            "uses": customers,
            "scientific_review": "pending",
        }
    except (KeyError, TypeError, ArithmeticError, ValueError) as exc:
        return {"status": "unverified", "reason": str(exc)}


def compare_split(allocation, separate, *, tolerance="0.000001"):
    """Check equivalence to a specified allocation, under unit/scale changes.

    Separate is an observed list of n products and their allocated input amounts.
    Accept any representation consistent with the nominated allocation and units.
    """
    if allocation.get("status") != "balanced":
        return {"status": "unverified", "reason": "joint_account_not_balanced"}
    try:
        limit = _number(tolerance, zero=True)
        expected = {(x["product"], x["burden"]): x for x in allocation["allocations"]}
        if len(expected) != len(allocation["allocations"]):
            raise ValueError("Repeated allocated burden")
        observed = {}
        for item in separate:
            k = item["product"], item["burden"]
            if k in observed or k not in expected:
                raise ValueError("Unknown or repeated separate supply")
            e = expected[k]
            if e["output_unit"] != item["output_unit"] or e["unit"] != item["unit"]:
                raise ValueError("Convert both input and output to the declared units first")
            observed[k] = _number(item["assigned"], zero=True) / _number(item["output_amount"])
        if set(expected) != set(observed):
            raise ValueError("Missing product or input")
        failed = []
        for k, x in observed.items():
            truth = Decimal(expected[k]["intensity"])
            if abs(x - truth) > limit * abs(truth):
                failed.append({"product": k[0], "burden": k[1], "delta": str(x - truth)})
        return {"status": "failed" if failed else "equivalent", "different_intensities": failed}
    except (KeyError, TypeError, ArithmeticError, ValueError) as exc:
        return {"status": "unverified", "reason": str(exc)}
