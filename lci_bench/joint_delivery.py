"""Reconstruct an attributional batch from the actual offline TIDAS documents.

The host names the physical uses, exchanges, units, tolerances and common basis.
No author-side worksheet is required. An allocation view can establish a load,
never a default supplier, a sale or a scientific judgement.
"""

from __future__ import annotations

from decimal import Decimal

from .use_checks import many, ports
from .work_orders import digest


class Contradiction(ValueError):
    """An observable violation of a frozen quantitative constraint."""


def _number(value, *, zero=False):
    x = Decimal(str(value))
    if not x.is_finite() or x < 0 or (not zero and x == 0):
        raise ValueError("quantity_or_basis_missing")
    return x


def _index(items, key):
    result = {x[key]: x for x in items}
    if len(result) != len(items) or not all(result):
        raise ValueError("non_unique_" + key)
    return result


def _amount(cache, key, x, item):
    fallbacks = []
    unit_scale, unit, ok = cache.resolve_flow_unit_scale(
        x["flow"], x["unit"], version_fallback_refs=fallbacks, owner_process=key
    )
    if not ok or fallbacks or not unit or unit != item["unit"] or x["direction"] != item["direction"]:
        raise ValueError("missing_exact_unit_or_direction")
    return _number(x["amount"], zero=True) * _number(unit_scale)


def _weights(exchange, ids, participants, *, limit):
    cells = many((exchange.get("allocations") or {}).get("allocation"))
    fractions = {}
    for cell in cells:
        flow = ids.get(str(cell["@internalReferenceToCoProduct"]))
        if flow not in participants or flow in fractions:
            raise ValueError("repeated_or_unbound_fraction")
        fractions[flow] = _number(cell["@allocatedFraction"], zero=True) / 100
    if set(fractions) != set(participants):
        raise ValueError("incomplete_percentages")
    if any(x > 1 for x in fractions.values()) or abs(sum(fractions.values()) - 1) > limit:
        raise Contradiction("percentage_total")
    return fractions


def verify_views(spec, records, cache):
    """Compare whole-batch views or a set of already allocated references.

    products and loads are disjoint dictionaries keyed by exact flow version.
    Each item has an amount and a unit, loads also have an exchange direction.
    Joint views may use different reference products, record scales, IDs and
    ordering. Split-only records must cover every product on the stated basis.
    An optional predeclared fraction per product constrains each load separately.
    """
    try:
        rtol = _number(spec.get("rtol", "0.000001"), zero=True)
        if rtol >= 1 or not spec.get("basis") or spec.get("method") != "attributional":
            raise ValueError("undeclared_or_unsupported_basis")
        products = spec["products"]
        loads = spec["loads"]
        if len(products) < 2 or not loads or set(products) & set(loads) or not records:
            raise ValueError("missing_products_loads_or_data")

        def close(x, y, why):
            if abs(x - y) > rtol * max(abs(x), abs(y)):
                raise Contradiction(why)

        net = {k: _number(v["amount"]) for k, v in products.items()}
        totals = {k: _number(v["amount"]) for k, v in loads.items()}
        for f in products:
            z = cache.get_payload(f) or {}
            if (
                z.get("flowDataSet", {})
                .get("modellingAndValidation", {})
                .get("LCIMethod", {})
                .get("typeOfDataSet", "")
                .lower()
                != "product flow"
            ):
                raise ValueError("unproven_product_type")
        references = {}
        full = []
        split = {}
        for key, doc in sorted(records.items()):
            raw = doc["processDataSet"]
            all_rows = ports(doc)
            refs = [p for p in all_rows if p["reference"]]
            if (
                not key.startswith("process/")
                or "@" not in key
                or len(refs) != 1
                or len(
                    many(raw["processInformation"]["quantitativeReference"].get("referenceToReferenceFlow"))
                )
                != 1
                or refs[0]["flow"] not in products
                or refs[0]["direction"] != "Output"
            ):
                raise ValueError("invalid_reference")
            ref = refs[0]["flow"]
            if ref in references:
                raise ValueError("ambiguous_reference_views")
            references[ref] = key
            ids = {i: p["flow"] for i, p in _index(all_rows, "id").items() if p["direction"] == "Output"}
            rows = _index([p for p in all_rows if p["flow"] in products or p["flow"] in loads], "flow")
            ex = {str(x["@dataSetInternalID"]): x for x in many(raw["exchanges"]["exchange"])}
            present = products.keys() & rows.keys()
            if present != {ref} and present != products.keys():
                raise ValueError("incomplete_views")
            scale = _amount(cache, key, refs[0], dict(products[ref], direction="Output")) / net[ref]
            if scale <= 0:
                raise ValueError("invalid_reference_quantity")
            if not loads.keys() <= rows.keys():
                raise ValueError("unobserved_load")
            for p in present:
                close(
                    _amount(cache, key, rows[p], dict(products[p], direction="Output")),
                    net[p] * scale,
                    "batch_output",
                )
            if len(present) == 1:
                for b, rule in loads.items():
                    original = ex[rows[b]["id"]]
                    if original.get("allocations"):
                        _weights(original, ids, {ref}, limit=rtol)
                    split[ref, b] = _amount(cache, key, rows[b], rule) / scale
                continue
            view = {}
            for b, rule in loads.items():
                amount = _amount(cache, key, rows[b], rule) / scale
                close(amount, totals[b], "batch_load")
                fractions = _weights(ex[rows[b]["id"]], ids, products, limit=rtol)
                for p, f in fractions.items():
                    view[p, b] = f * amount
            full.append(view)
        if split and full:
            raise ValueError("mixed_basis_requires_review")
        if split and references.keys() != products.keys():
            raise ValueError("missing_product_views")
        allocated = split or full[0]
        for other in full[1:]:
            for k, x in allocated.items():
                close(x, other[k], "inconsistent_allocations")
        checks = []
        for b, rule in loads.items():
            assigned = sum(allocated[p, b] for p in products)
            close(assigned, totals[b], "duplicated_or_missing_load")
            if "fractions" in rule and set(rule["fractions"]) != set(products):
                raise ValueError("invalid_predeclared_shares")
            for p in products:
                f = allocated[p, b] / totals[b]
                if "fractions" in rule:
                    close(f, _number(rule["fractions"][p], zero=True), "wrong_attribution")
                checks.append(
                    dict(
                        product=p,
                        burden=b,
                        fraction=str(f),
                        assigned=str(allocated[p, b]),
                        unit=rule["unit"],
                        output_amount=str(net[p]),
                        output_unit=products[p]["unit"],
                        intensity=str(allocated[p, b] / net[p]),
                    )
                )
        return {
            "status": "balanced",
            "view": "split" if split else "joint",
            "references": references,
            "allocations": checks,
            "basis_sha256": digest(spec),
            "records_sha256": digest(records),
            "scientific_review": "pending",
            "scope": "declared_exchanges_only_no_supply_inferred",
        }
    except Contradiction as exc:
        return {"status": "imbalance", "reason": str(exc)}
    except (ValueError, TypeError, ArithmeticError, KeyError, AttributeError, IndexError) as exc:
        return {"status": "unverified", "reason": str(exc)}
