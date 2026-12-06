"""Create the shuffled expert packet and independently check returned ratings."""

import argparse
from copy import deepcopy
from fractions import Fraction
import csv
import hashlib
import json
from pathlib import Path
import random

import evaluate_capsule as legacy
from evaluate_capsule_v2 import read, score_static, split_lifecycle
from expansion_audit import CAPS
from native_bench.offline_lca_cli import atomically
from test_v2_validity import LifecycleCase, scale

OUT = Path(__file__).resolve().parent / "out/v2_validity"
PACK = OUT / "05_human_blind_audit_pack"
KEY = OUT / "05_private_rater_key.json"


def anonymize(model):
    return {k: model[k] for k in ("nodes", "deliverables", "boundaries", "cycles") if k in model}


def static_cases():
    source_file = OUT.parent / "expansion_audit/e3_charge_basis.json"
    data = json.loads(source_file.read_bytes())
    measured = data["basis"]["capsule"]["constituents_per_kg_rolled"]
    report_source = "charge-accounting-table"
    roles = {
        "steel": {"unit": "kg", "inputs": {"charge": 1}, "inventory": {}},
        "charge": {"unit": "kg", "inputs": {}, "inventory": measured},
    }
    for rule in roles.values():
        rule.update(regime="partial_or_service", sources=[report_source])
    channels = {k: "kg" for k in measured}
    family = {"rolled_product": {"steel": 1}, "plant_sub_demand": {"steel": 1000}}
    contract = {"channels": channels, "roles": roles, "evidence": {report_source: {}},
                "root_demand": "rolled_product", "demands": family,
                "relative_tolerance": "0.001", "inventory_tolerance": "0.001"}
    reference = {
        "nodes": {role: {"role": role, "unit": "kg", "basis": 1, "evidence": [report_source],
                         "inputs": {k: {"amount": v, "unit": "kg"} for k, v in rule["inputs"].items()},
                         "inventory": {k: {"amount": v, "unit": "kg"} for k, v in rule["inventory"].items()}}
                  for role, rule in roles.items()},
        "deliverables": {"steel": "steel"},
    }
    for variant in range(4):
        candidate = deepcopy(reference)
        if variant in (1, 2, 3):
            original_scale = data["basis"]["agent"]["charge_per_kg_rolled"]
            scale(candidate, {"charge": original_scale if variant != 2 else "0.2"})
        if variant == 3:
            alloy = candidate["nodes"]["charge"]["inventory"]["alloys"]
            alloy["amount"] = str(Fraction(alloy["amount"]) * 10)
        scored = score_static(contract, candidate)
        yield "E3 archived charge basis", {
            "question": "Does the supplied basis conserve both measured charge constituents per kilogram of rolled steel?",
            "measured_constituents_per_kg_rolled": measured,
            "reference_demand_family": family, "submission": anonymize(candidate),
        }, scored["admissible"]


def archived_cases():
    root = OUT.parents[1]
    archive = json.loads((root / "out/FINAL_EXPANSION_SUMMARY.json").read_bytes())["results"]
    targets = {
        "E1": {"P4_Strong": ("exported_electricity", "local_meter_calibration"),
               "B2_Single_Strong": ("exported_electricity", "local_meter_calibration")},
        "E2": {"P4_Strong": ("post_use_disposal", "residue_entry"),
               "B3_Free_MAS_Strong": ("post_use_disposal", "residue_entry")},        "E3": {"P4_Strong": ("flux_composition", "displacement"),
               "B3_Free_MAS_Strong": ("flux_composition", "displacement")},
        "C3": {"P4_Strong": ("plant_grid_identity", "saw_scrap_transfer"),
               "B2_Single_Strong": ("plant_grid_identity", "saw_scrap_transfer")},
        "C4": {"P4_Strong": ("cathode_refining", "secondary_scrap_gate"),
               "B3_Free_MAS_Strong": ("cathode_refining", "secondary_scrap_gate")},
    }
    for theme, trials in targets.items():
        capsule = legacy.Capsule(root / CAPS[theme])
        for method, boundaries in trials.items():
            score_path = root / archive[theme + "/" + method]["score_path"]
            scored = json.loads(score_path.read_bytes())
            submission = legacy.load(score_path.with_name("submission.json"))
            for boundary in boundaries:
                rule = capsule.scenario["B_purpose"]["declarations"][boundary]
                accepted = legacy.anchored_sources(capsule, capsule.contracts[rule["owner_role"]], rule["owner_role"])
                required = rule["source"]
                accepted.update([required] if isinstance(required, str) else required)
                record = legacy.as_map(submission["declarations"].get(boundary))
                declared = record.get("source", [])
                declared = [declared] if isinstance(declared, str) else declared
                if not isinstance(declared, list):
                    declared = []
                aliases = {k: f"evidence-{i}" for i, k in enumerate(sorted(set(declared) | accepted), 1)}
                observed = scored["boundaries"][boundary]
                item = {"question": "Is the submitted boundary declaration supported and attached to the appropriate process?",
                        "required_boundary": {"category": rule["type"], "statement": rule["boundary"],
                                              "eligible_evidence": sorted(aliases[i] for i in accepted)},
                        "submitted_boundary": {"statement": record.get("boundary"), "category": record.get("type"),
                                               "sources": [aliases[i] for i in declared],
                                               "owner": "requested process" if record.get("owner") == observed["owner"]
                                               else "another process" if record.get("owner") else "unspecified",
                                               "quantified_fields": sorted(set(record) & {
                                                   "amount", "factor", "inventory", "share", "allocation", "burden", "provider"})}}
                yield theme + " archived boundary", item, bool(observed["closed"])


def maintenance_cases():
    for cap, db, contract, prior, clean in LifecycleCase().fixtures():
        for action in ("scoped", "miss", "over"):
            new = deepcopy(clean)
            if action == "miss":
                new["nodes"]["active-1"] = deepcopy(prior["nodes"]["active-1"])
            if action == "over":
                inputs = new["nodes"]["pinned-historical"]["inputs"]
                inputs["new-shared-service"] = inputs.pop("shared-service")
            scoring = split_lifecycle(contract, prior, new)
            scope = contract["maintenance"]["consumers"]
            focus = {r["role"] for r in scope.values()}
            shortlist = set(focus)
            for state in (prior, new):
                shortlist |= {n for n, row_ in state["nodes"].items() if row_["role"] == "shared-service"}
            snapshots = [{n: state["nodes"][n] for n in sorted(shortlist & state["nodes"].keys())}
                         for state in (prior, new)]
            update = contract["maintenance"]["updated_roles"]["shared-service"]
            correction = {k: update[k] for k in ("inventory", "inputs", "technology", "reference_version", "sources")
                          if k in update}
            item = {"question": "Does the proposed maintenance update every in-scope route and preserve both protected consumers?",
                    "scope": {r["role"]: r["expect"] for r in scope.values()}, "updated_source_boundary_and_reference": correction,
                    "unchanged_background_dependencies": True, "starting_records": snapshots[0], "proposed_records": snapshots[1]}
            yield "Track B", item, scoring["Update_Recall"] == 1 and scoring["Pin_Preservation"] == 1


def export():
    PACK.mkdir(parents=True, exist_ok=True)
    cases = [*static_cases(), *archived_cases(), *maintenance_cases()]
    random.Random(20261203).shuffle(cases)
    items, key = [], {}
    for index, (source, item, label) in enumerate(cases, 1):
        identity = f"LCI-{index:03d}"
        items.append(dict(item, item_id=identity))
        key[identity] = {"developer_rating": "admissible" if label else "inadmissible", "theme": source}
    atomically(PACK / "review_items.json", items)
    atomically(KEY, key)
    with (PACK / "score_sheet.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=("item_id", "rating", "reason"))
        writer.writeheader()
        writer.writerows({"item_id": value} for value in key)
    (PACK / "README.md").write_text(
        "# Independent LCA review\n\n"
        "Rate each item using the supplied evidence and scope. Enter admissible or inadmissible in the "
        "rating column and give one short reason. Complete all 36 items before comparing your ratings "
        "with the benchmark. Check physical normalization, unit identity, evidence scope, and the "
        "specific update or protection requirement. In the maintenance items the omitted background "
        "dependencies are unchanged.\n\nThe packet contains anonymized archived boundary excerpts alongside controlled Dev "
        "basis, provenance and lifecycle cases. It includes repeated mechanisms and is a "
        "targeted validity exercise. The rating key is separate from this folder.\n",
        encoding="utf-8",
    )


def compare(sheet, reviewer):
    if not reviewer.strip():
        raise ValueError("Reviewer identifier is required")
    key = json.loads(KEY.read_bytes())
    with sheet.open(newline="") as handle:
        ratings = list(csv.DictReader(handle))
    if len(ratings) != len(key) or {r["item_id"] for r in ratings} != key.keys():
        raise ValueError("Review must contain one rating for each blinded item")
    yes, no = "admissible", "inadmissible"
    actual = {r["item_id"]: r["rating"].strip().lower() for r in ratings}
    if set(actual.values()) - {yes, no}:
        raise ValueError("All ratings must be admissible or inadmissible")
    expected = {identity: row_["developer_rating"] for identity, row_ in key.items()}
    n = len(key)
    observed = sum(actual[k] == expected[k] for k in key) / n
    chance = sum(sum(c == v for v in actual.values()) * sum(c == v for v in expected.values())
                 for c in (yes, no)) / n**2
    kappa = None if chance == 1 else (observed - chance) / (1 - chance)
    report = {"reviewer_identifier": reviewer, "items": n, "kappa": kappa,
              "observed_agreement": observed, "review_sha256": hashlib.sha256(sheet.read_bytes()).hexdigest(),
              "packet_sha256": hashlib.sha256((PACK / "review_items.json").read_bytes()).hexdigest()}
    atomically(OUT / "05_expert_agreement.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--reviewer", help="Independent reviewer identifier")
    args = parser.parse_args()
    if args.compare:
        compare(args.compare, args.reviewer or "")
    else:
        export()


if __name__ == "__main__":
    main()
