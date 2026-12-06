"""Public-data trial matrix and independent inventory warning heuristics."""

import argparse
import json
import re
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

RATIONAL = re.compile(r"[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)\Z")

WARNING_TYPES = ("multi_or_coproduct_provider_warning", "legacy_intensity_outlier_warning",
                 "consumer_supplier_overlap_warning")


def load(path):
    return json.loads(path.read_bytes())


def unit_amount(row, database, channel_unit=None):
    unit = row["unit"]
    if channel_unit:
        dim = {"kg": "mass", "g": "mass", "m3": "volume", "MJ": "energy"}[channel_unit]
        reference = channel_unit
    elif row.get("flow"):
        flow = database["flows"][row["flow"]]
        dim = database["flow_properties"][flow["flow_property"]]["unit_group"]
        reference = flow["reference_unit"]
    else:
        dim, reference = "mass", "kg"
    factors = database["unit_groups"][dim]["units"]
    raw = row["amount"]
    if isinstance(raw, bool) or len(str(raw)) > 256 or not RATIONAL.fullmatch(str(raw)):
        raise ValueError("Invalid inventory amount")
    result = Fraction(str(raw)) * Fraction(factors[unit]) / Fraction(factors[reference])
    if not 0 <= result <= 10**30:
        raise ValueError("Amount outside inventory range")
    return result, reference


def exact_solve(coefficients, demand):
    """Use sparse exact elimination. Missing pivots return a singular result."""
    size = len(demand)
    rows = [{k: v for k, v in coefficients[i].items() if v} | {size: demand[i]} for i in range(size)]
    for col in range(size):
        pivot = next((i for i in range(col, size) if rows[i].get(col)), None)
        if pivot is None:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        pivot_row = rows[col]
        for i in range(col + 1, size):
            factor = rows[i].pop(col, 0) / pivot_row[col]
            if factor:
                for j, value in pivot_row.items():
                    if j > col:
                        rows[i][j] = rows[i].get(j, Fraction()) - factor * value
    scales = [Fraction()] * size
    for i in range(size - 1, -1, -1):
        scales[i] = (rows[i][size] - sum(value * scales[j] for j, value in rows[i].items()
                                        if i < j < size)) / rows[i][i]
    return scales


def service(row, key, database):
    flow = database["flows"].get(row.get("flow"), {})
    label = (key + " " + flow.get("description", "")).casefold()
    if flow.get("reference_unit") == "tkm":
        return "freight"
    if flow.get("reference_unit") == "MJ" and re.search("grind|mill|comminut", label):
        return "finish_grinding"
    return None


def physical_intensity(normalized, database):
    denominator, unit = unit_amount(normalized["reference"], database)
    if not denominator:
        return {}
    totals = dict.fromkeys(("energy_MJ_per_unit", "electricity_MJ_per_unit", "mass_in_per_unit", "water_m3_per_unit"), Fraction())
    for row in normalized["inputs"].values():
        amount, row_unit = unit_amount(row, database)
        description = database["flows"][row["flow"]].get("description", "")
        if row_unit == "MJ":
            totals["energy_MJ_per_unit"] += amount
            if re.search("electric|grid|power|交流|电力", description, re.I):
                totals["electricity_MJ_per_unit"] += amount
        elif row_unit == "kg":
            totals["mass_in_per_unit"] += amount
    for row in normalized["biosphere"].values():
        if row["channel"] == "freshwater_m3":
            totals["water_m3_per_unit"] += unit_amount(row, database, "m3")[0]
    return {"reference_unit": unit, **{key: str(value / denominator) for key, value in totals.items()}}


def readback_warnings(normalized, raw, database, notes, intensity):
    body = raw.get("processDataSet", {})
    info = body.get("processInformation", {})
    ref_ids = info.get("quantitativeReference", {}).get("referenceToReferenceFlow", "")
    exchanges = body.get("exchanges", {}).get("exchange", [])
    selected = next((row for row in exchanges if str(row.get("@dataSetInternalID")) == str(ref_ids)), {})
    raw_flow = selected.get("referenceToFlowDataSet", {}).get("@refObjectId", "")[:8]
    ref = normalized["reference"]
    if raw_flow and raw_flow != ref["flow"] and any(
        row.get("exchangeDirection") == "Output" and
        row.get("referenceToFlowDataSet", {}).get("@refObjectId", "").startswith(ref["flow"]) for row in exchanges
    ):
        yield WARNING_TYPES[0], {"reason": "Requested service is a non-reference co-output of the readback process."}
    comment = str(notes.get("annual_output_comment", ""))
    unit = intensity.get("reference_unit")
    conflict = bool(comment and unit and (
        (unit != "kg" and re.search(r"\bkg\b|千克|公斤", comment, re.I)) or
        (unit != "m3" and re.search(r"\bm[³3]\b|立方米", comment, re.I)) or
        (unit != "MJ" and re.search(r"\b(?:MJ|kWh)\b", comment, re.I))))
    historical = {key: value for key, value in notes.items() if key.startswith("historical_")}
    if conflict or historical:
        normalized_inputs = [{"exchange": key, **row} for key, row in normalized["inputs"].items()]
        historical_readback = [{"exchange": row.get("@dataSetInternalID"), "flow": row.get(
            "referenceToFlowDataSet", {}).get("@refObjectId"), "amount": row.get("resultingAmount", row.get("meanAmount"))}
            for row in exchanges if row.get("exchangeDirection") == "Input"]
        yield WARNING_TYPES[1], {"reason": "Recorded historical value or unit differs from the inventory convention.",
                                  "current": {"reference": ref, "inputs": normalized_inputs, "intensity": intensity},
                                  "readback": {"reference_amount": selected.get("resultingAmount", selected.get("meanAmount")),
                                               "inputs": historical_readback} if raw else None,
                                  "historical_notes": notes}
    label = database["flows"][ref["flow"]].get("description", "")
    water_supply = re.search(r"water|淡水|饮用水|自来水", label, re.I)
    if unit == "kg" and Fraction(intensity["electricity_MJ_per_unit"]) > 10:
        yield WARNING_TYPES[1], {"reason": "Direct electricity exceeds 10 MJ/kg.", "current": intensity}
    if unit == "m3" and water_supply and Fraction(intensity["water_m3_per_unit"]) < Fraction("0.1"):
        yield WARNING_TYPES[1], {"reason": "Water abstraction below 0.1 m3 per m3 of supply.", "current": intensity}


def precheck(submission, public):
    public = Path(public).resolve()
    database = load(public / "d0_public/processes.json")
    spec = load(public / "task_spec.json")
    notes = load(public / "d0_public/historical_notes.json")
    authored = submission["processes"]
    nodes = database["processes"] | authored
    roots = defaultdict(Fraction)
    errors = []
    warnings = {key: [] for key in WARNING_TYPES}
    for id in sorted(authored.keys() & database["processes"].keys()):
        errors.append({"process": id, "reason": "Immutable inventory ID overwritten"})
    for group in spec["f_star"].values():
        for row in group:
            id = submission["root_bindings"].get(row["provider_role"])
            node = nodes.get(id, {})
            if node.get("reference", {}).get("flow") != row["flow"]:
                errors.append({"role": row["provider_role"], "reason": "Demand flow unbound"})
            else:
                roots[id] += unit_amount(row, database)[0]
    bindings = defaultdict(list)
    for edge in database["fixed_bindings"] + submission["E_bind"]:
        bindings[edge["consumer"], edge["exchange"]].append(edge["provider"])
    pending = list(sorted(roots))
    active = set()
    coefficients = {}
    intensities = {}
    while pending:
        id = pending.pop()
        if id in active:
            continue
        active.add(id)
        node = nodes[id]
        if id in database["processes"]:
            file = public / "d0_public/readbacks" / f"{id}.json"
            intensity = physical_intensity(node, database)
            intensities[id] = intensity
            for kind, detail in readback_warnings(node, load(file) if file.is_file() else {},
                                                   database, notes.get(id, {}), intensity):
                warnings[kind].append({"provider": id, **detail})
        try:
            reference = unit_amount(node["reference"], database)[0]
            if not reference:
                raise ValueError("Zero output")
        except (ValueError, TypeError, KeyError, ZeroDivisionError) as exc:
            errors.append({"process": id, "reason": f"Invalid reference: {exc}"})
            continue
        for key, row in node["inputs"].items():
            providers = bindings[id, key]
            if len(providers) != 1:
                errors.append({"consumer": id, "exchange": key, "reason": "Expected one explicit provider"})
                if providers:
                    warnings[WARNING_TYPES[0]].append({"consumer": id, "exchange": key, "providers": providers})
            for provider in set(providers):
                supplied = nodes.get(provider)
                if not supplied or supplied["reference"]["flow"] not in (
                    row["flow"], *database["flow_equivalences"].get(row["flow"], [])
                ):
                    errors.append({"consumer": id, "exchange": key, "reason": "Incompatible provider"})
                    continue
                try:
                    amount = unit_amount(row, database)[0] / reference
                except (ValueError, TypeError, KeyError, ZeroDivisionError) as exc:
                    errors.append({"consumer": id, "exchange": key, "reason": f"Invalid quantity: {exc}"})
                    continue
                coefficients[provider, id] = coefficients.get((provider, id), Fraction()) + amount
                pending.append(provider)
                if provider not in authored:
                    continue
                upstream = {service(r, k, database) for k, r in supplied["inputs"].items()}
                for consumer_key, consumer_row in node["inputs"].items():
                    kind = service(consumer_row, consumer_key, database)
                    previous = database["processes"].get(node.get("revises"), {}).get("inputs", {}).get(consumer_key)
                    retained_distinct_leg = (kind == "freight" and previous is not None
                        and "gypsum" in str(consumer_row.get("claim", "")).casefold()
                        and unit_amount(consumer_row, database)[0] < unit_amount(previous, database)[0])
                    if kind and kind in upstream and consumer_key != key and not retained_distinct_leg:
                        warnings[WARNING_TYPES[2]].append({"consumer": id, "provider": provider,
                                                          "exchange": consumer_key, "service": kind})
    status = "Disconnected" if errors else "Solved"
    inventory = None
    scales = {}
    if not errors:
        names = sorted(active)
        positions = {id: i for i, id in enumerate(names)}
        matrix = [{i: Fraction(1)} for i in range(len(names))]
        for (provider, consumer), amount in coefficients.items():
            row, col = positions[provider], positions[consumer]
            matrix[row][col] = matrix[row].get(col, Fraction()) - amount
        solution = exact_solve(matrix, [roots.get(name, Fraction()) for name in names])
        if solution is None:
            status = "Singular"
        elif any(amount < 0 for amount in solution):
            status = "Nonphysical"
        else:
            scales = dict(zip(names, solution))
            inventory = {channel: Fraction() for channel in spec["channels"]}
            for id, scale in scales.items():
                try:
                    den = unit_amount(nodes[id]["reference"], database)[0]
                    for row in nodes[id]["biosphere"].values():
                        channel = row["channel"]
                        inventory[channel] += unit_amount(row, database, spec["channels"][channel])[0] * scale / den
                except (ValueError, TypeError, KeyError, ZeroDivisionError) as exc:
                    errors.append({"process": id, "reason": f"Invalid inventory: {exc}"})
                    inventory, status = None, "InvalidInventory"
                    break
    return {"matrix_status": status, "inventory_exact": None if inventory is None else
            {key: str(value) for key, value in inventory.items()}, "scales": {key: str(x) for key, x in scales.items()},
            "warnings": warnings, "errors": errors, "provider_intensities": intensities}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--public-dir", type=Path, required=True)
    p.add_argument("--submission", type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(precheck(load(args.submission), args.public_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
