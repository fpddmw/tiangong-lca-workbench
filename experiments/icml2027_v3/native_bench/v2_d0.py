"""Project an explicitly selected D0 candidate and its fixed links into v2 submission format."""

import argparse
from collections import defaultdict
from fractions import Fraction
import json
from pathlib import Path


def candidate_graph(public, selected):
    db = json.loads((public / "d0_public/processes.json").read_bytes())
    spec = json.loads((public / "task_spec.json").read_bytes())
    rows = db["processes"]
    edges = defaultdict(list)
    for edge in db["fixed_bindings"]:
        edges[edge["consumer"]].append((edge["exchange"], edge["provider"]))

    def quantity(row, target):
        unit = row["unit"]
        amount = Fraction(str(row["amount"]))
        if unit == target:
            return amount
        conversions = [g["units"] for g in db["unit_groups"].values()
                       if unit in g["units"] and target in g["units"]]
        if len(conversions) != 1:
            raise ValueError(f"Cannot convert {unit} to {target}")
        return amount * Fraction(str(conversions[0][unit])) / Fraction(str(conversions[0][target]))

    def u(n):
        return db["flows"][n["reference"]["flow"]]["reference_unit"]

    pending, result = list(selected), {}
    while pending:
        identity = pending.pop()
        if identity in result:
            continue
        row = rows[identity]
        denominator = quantity(row["reference"], u(row))
        inputs, inventory = defaultdict(Fraction), defaultdict(Fraction)
        for exchange, provider in edges[identity]:
            inputs[provider] += quantity(row["inputs"][exchange], u(rows[provider])) / denominator
            pending.append(provider)
        for item in row["biosphere"].values():
            channel = item["channel"]
            inventory[channel] += quantity(item, spec["channels"][channel]) / denominator
        result[identity] = {"role": identity, "basis": 1, "unit": u(row), "version": row.get("version", "archived"),
                            "evidence": row["evidence"],
                            "inputs": {k: {"amount": str(v), "unit": u(rows[k])} for k, v in inputs.items()},
                            "inventory": {k: {"amount": str(v), "unit": spec["channels"][k]} for k, v in inventory.items()},
                            "physical": {k: {"amount": str(Fraction(str(v["amount"])) / denominator), "unit": v["unit"]}
                                         for k, v in row.get("physical", {}).items()}}
    return {"nodes": result, "deliverables": {}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public", type=Path)
    parser.add_argument("candidate", nargs="+")
    args = parser.parse_args()
    print(json.dumps(candidate_graph(args.public, args.candidate), indent=2))


if __name__ == "__main__":
    main()
