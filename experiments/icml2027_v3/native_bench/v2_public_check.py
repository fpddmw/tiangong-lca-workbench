"""Validate public LCI fields, including region, technology, functional units, boundaries and cycles."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys

try:
    from lci_dimensions import conversion, normalize_region, same_functional_unit
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from lci_dimensions import conversion, normalize_region, same_functional_unit


def check(model, spec, *, warnings=None):
    nodes = model["nodes"]
    channels = spec.get("channels", spec)
    errors = []
    regions = {normalize_region(region) for region in spec.get("allowed_regions", [])}
    if warnings is None:
        warnings = []

    def quantity(row, expected, *, signed=False):
        if not isinstance(row, dict) or not isinstance(row.get("unit"), str):
            return False
        value = Fraction(str(row["amount"]))
        return (expected is None or conversion(row["unit"], expected) is not None) and (signed or value >= 0)

    for key, node in nodes.items():
        try:
            if not node["role"] or Fraction(str(node["basis"])) <= 0 or not node["evidence"]:
                errors.append(f"{key}: missing role, positive basis or evidence")
            for field in ("region", "technology"):
                if field in node and (not isinstance(node[field], str) or not node[field].strip()):
                    errors.append(f"{key}: {field} must be a nonempty string where specified")
            if regions and isinstance(node.get("region"), str) and normalize_region(node["region"]) not in regions:
                warnings.append(f"{key}: region is outside the public location list")
            for provider, row in node["inputs"].items():
                if not quantity(row, nodes[provider]["unit"]):
                    errors.append(f"{key}/{provider}: incompatible dimension or negative exchange")
            for channel, row in node["inventory"].items():
                if not quantity(row, channels[channel], signed=True):
                    errors.append(f"{key}/{channel}: wrong inventory dimension")
            for key, row in node.get("physical", {}).items():
                if not quantity(row, None):
                    errors.append(f"{key}: physical rows require a nonnegative amount/unit object")
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            errors.append(f"{key}: {exc}")
    for role, provider in model["deliverables"].items():
        node = nodes.get(provider, {})
        expected = spec.get("deliverable_units", {}).get(role)
        if node.get("role") != role:
            errors.append(f"{role}: missing or incorrect deliverable")
        elif expected and not same_functional_unit(node.get("unit", ""), expected):
            errors.append(f"{role}: functional unit must be {expected}")
    known_boundaries = set(spec.get("boundary_checkpoints", []))
    cycle_specs = spec.get("cycle_checkpoints", [])
    known_boundaries.update(f"{c['id']}.{a}" for c in cycle_specs for a in c["anchors"])
    states = {s.casefold() for s in spec.get("boundary_states", ("CutOff", "Horizon", "resolved"))}
    for key, row in model.get("boundaries", {}).items():
        if key not in known_boundaries:
            warnings.append(f"{key}: checkpoint is outside the public boundary list")
        if (not isinstance(row, dict) or not isinstance(row.get("source"), str)
                or str(row.get("state", "")).casefold() not in states
                or any(k in row and not isinstance(row[k], str) for k in ("note", "rationale"))):
            errors.append(f"{key}: boundary row requires state, source and optional text note or rationale")
    for key, row in model.get("cycles", {}).items():
        if not isinstance(row, dict) or not isinstance(row.get("role"), str) or not isinstance(row.get("sources"), dict):
            errors.append(f"{key}: cycle requires a physical role and named source anchors")
            continue
        if any(not isinstance(row["sources"].get(a), str) for a in ("makeup", "bleed", "cutoff")):
            errors.append(f"{key}: cycle requires makeup, bleed and cutoff source IDs")
        if "roles" in row and (not isinstance(row["roles"], list) or not all(isinstance(r, str) for r in row["roles"])):
            errors.append(f"{key}: cycle roles must be a list of canonical role IDs")
        if cycle_specs and not any(key == c["id"] or set(row.get("roles", ())) == set(c["roles"]) for c in cycle_specs):
            warnings.append(f"{key}: cycle declaration does not identify a public checkpoint")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("submission", type=Path)
    parser.add_argument("task", type=Path)
    args = parser.parse_args()
    spec = json.loads(args.task.read_bytes())
    warnings = []
    errors = check(json.loads(args.submission.read_bytes()), spec, warnings=warnings)
    print(json.dumps({"errors": errors, "warnings": warnings}, indent=2))
    sys.exit(bool(errors))


if __name__ == "__main__":
    main()
