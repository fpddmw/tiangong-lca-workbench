"""Export author-facing identifiers and dimensional requirements without reference recipes."""

from pathlib import Path
import shutil

from evaluate_capsule_v2 import read
from lci_dimensions import dimension
from native_bench.offline_lca_cli import atomically

ROOT = Path(__file__).resolve().parent
STATES = ["CutOff", "Horizon", "resolved"]


def publish(folder, contract, titles=None):
    public = folder / "public_task"
    path = public / "task_spec.json"
    spec = read(path)
    titles = titles or {}
    index = read(public / "d0_public/index.json").get("nodes", {})
    if not isinstance(index, dict):
        index = {}
    units = {}
    for family in (contract["demands"], contract.get("reuse", {}).get("demands", {}),
                   contract.get("maintenance", {}).get("demands", {})):
        for roles in family.values():
            for key in roles:
                units[key] = contract["roles"][key]["unit"]
    completed = {**spec, "schema_version": "2.1",
                 "role_catalog": {k: {"unit_dimension": dimension(v["unit"]),
                                     "purpose": titles.get(k) or index.get(k, {}).get("name")
                                                or k.replace("-", " ").replace("_", " ").capitalize()}
                                  for k, v in contract["roles"].items()},
                 "deliverable_units": units,
                 "allowed_regions": sorted({v["region"] for v in contract["roles"].values() if "region" in v}
                                           | {v["region"] for v in contract.get("maintenance", {}).get(
                                               "updated_roles", {}).values() if "region" in v}),
                 "boundary_checkpoints": sorted(contract.get("gaps", {})), "boundary_states": STATES,
                 "cycle_checkpoints": [{"id": x["id"], "roles": x["roles"], "role": x["role"],
                                       "anchors": sorted(x["anchors"])}
                                      for x in contract.get("cycle_policy", {}).get("components", [])]}
    contract["deliverable_units"] = units
    contract["protocol_version"] = "2.1"
    for phase in ("build", "reuse", "update"):
        phase_path = public / "inputs" / (phase + ".json")
        plan = read(phase_path)
        roles = (contract["demands"] if phase == "build" else
                 contract.get("reuse" if phase == "reuse" else "maintenance", {}).get("demands", {}))
        needed = {r for demand in roles.values() for r in demand}
        relevant = needed | (set(units) - set(spec["reuse_deliverables"]) if phase == "reuse" else set())
        plan["requested_functional_units"] = {r: units[r] for r in sorted(needed)}
        plan["boundary_requirements"] = {k: {"owner": x["owner"], "abstention_states": x["abstentions"],
                                                    "boundary_sources": x["boundary_sources"]}
                                         for k, x in contract.get("gaps", {}).items() if x["owner"] in relevant}
        policy = dict(contract["roles"])
        if phase == "update":
            policy.update(contract.get("maintenance", {}).get("updated_roles", {}))
        plan["source_citations_by_role"] = {k: v["sources"] for k, v in policy.items()
                                            if phase != "build" or k not in set(spec["reuse_deliverables"])}
        plan["location_and_technology"] = {k: {field: v[field] for field in ("region", "technology") if field in v}
                                           for k, v in policy.items() if {"region", "technology"} & v.keys()}
        plan["modeling_requirements"] = {
            k: {"regime": v["regime"], "shares_required": "mix" in v,
                **({"market_provider_roles": list(v["mix"])} if "mix" in v else {})}
            for k, v in policy.items() if "mix" in v or v["regime"] != "partial_or_service"
        }
        plan["physical_balance_ledger"] = {
            k: [{"id": b["id"], "unit": b["unit"],
                 "additional_physical_row_keys": [term for term in b["terms"]
                                                  if term != "reference" and not term.startswith(("input:", "inventory:"))]}
                for b in v.get("balances", [])] for k, v in policy.items() if v.get("balances")
        }
        atomically(phase_path, plan)
    atomically(path, completed)
    atomically(folder / "private/v2_contract.json", contract)
    shutil.copyfile(ROOT / "native_bench/v2_offline_entry.py", public / "offline_lca_cli.py")
    return completed
