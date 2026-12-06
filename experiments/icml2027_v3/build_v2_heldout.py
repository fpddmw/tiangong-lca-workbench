"""Seal independently selected raw-evidence Held-Out capsule directories after protocol freeze."""

import argparse
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from evaluate_capsule_v2 import read, score_static
from native_bench.export_public_view import verify
from native_bench.offline_lca_cli import atomically
from run_v2_overnight_campaign import (
    GateBlocked, HELDOUT, IDS, MANIFEST, OUT, ROOT, SELECTION, capsule_self_test, digest, tree, verify_freeze,
)


def inspect_public(folder):
    public = folder / "public_task"
    audit = verify(public)
    required = {"offline_lca_cli.py", "task_spec.json", "d0_public/processes.json", "d0_public/index.json",
                "d0_public/historical_notes.json", "evidence_public/evidence_index.json",
                *(f"inputs/{stage}.json" for stage in ("build", "reuse", "update")),
                "phase_evidence/reuse/index.json", "phase_evidence/update/index.json"}
    files = tree(public)
    if not required <= files.keys():
        raise ValueError(f"{folder.name} has missing D0, phase evidence or workflow files")
    spec = read(public / "task_spec.json")
    contract = read(folder / "private/v2_contract.json")
    if (spec.get("schema_version") != "2.1" or set(spec["role_catalog"]) != contract["roles"].keys()
            or any(set(v) != {"purpose", "unit_dimension"} for v in spec["role_catalog"].values())
            or spec["deliverable_units"] != contract["deliverable_units"]
            or set(spec["boundary_checkpoints"]) != contract.get("gaps", {}).keys()
            or spec["boundary_states"] != ["CutOff", "Horizon", "resolved"]
            or {c["id"]: set(c["anchors"]) for c in spec["cycle_checkpoints"]}
            != {r["id"]: set(r["anchors"]) for r in contract.get("cycle_policy", {}).get("components", [])}):
        raise ValueError(f"{folder.name} public protocol disclosures do not match its scientific scope")
    if files["offline_lca_cli.py"] != digest(ROOT / "native_bench/v2_offline_entry.py"):
        raise ValueError(f"{folder.name} has an unexpected offline workflow entry point")
    source_index = read(public / "evidence_public/evidence_index.json")["sources"]
    extracts = [r for r in source_index if r.get("extract")]
    if len(extracts) < 2:
        raise ValueError(f"{folder.name} lacks multi-document construction evidence")
    for source in extracts:
        name = "evidence_public/" + source["extract"]
        if name not in files or files[name] != source.get("extract_sha256"):
            raise ValueError(f"{folder.name} evidence index does not match the frozen extract {name}")
    for stage in ("reuse", "update"):
        if len(read(public / f"phase_evidence/{stage}/index.json")) < 2:
            raise ValueError(f"{folder.name} lacks multi-document {stage} support")
    graph_keys = {"nodes", "deliverables", "normalized_inventory", "graph", "measurements", "exchanges"}
    if graph_keys & read(public / "inputs/build.json").keys():
        raise ValueError(f"{folder.name} public build spec contains an assembled model field")
    layers = read(folder / "private/d0_layers.json")
    registry = read(public / "d0_public/processes.json")["processes"]
    if layers.keys() != registry.keys() or set(layers.values()) != {"clean", "corrupt", "trap", "mismatch"}:
        raise ValueError(f"{folder.name} lacks the four privately labelled D0 layers")
    if any(k in registry and "layer" in registry[k] for k in layers):
        raise ValueError(f"{folder.name} publishes private candidate classifications")
    return audit


def assemble_reference(contract, demand_roles, *, cycles=None):
    """Project the private authoring contract into the scorer's baseline format."""
    rules, channels = contract["roles"], contract["channels"]
    nodes = {}
    for role, rule in rules.items():
        nodes[role] = {"role": role, "unit": rule["unit"], "basis": 1,
                       "version": rule.get("reference_version", "archived"),
                       "evidence": rule["sources"],
                       "inputs": {k: {"amount": str(v), "unit": rules[k]["unit"]} for k, v in rule["inputs"].items()},
                       "inventory": {k: {"amount": str(v), "unit": channels[k]} for k, v in rule["inventory"].items()},
                       "physical": rule.get("reference_physical", {})}
        for field in ("region", "technology", "partition"):
            if field in rule:
                nodes[role][field] = rule[field]
        if "mix" in rule:
            nodes[role]["shares"] = rule["mix"]
    model = {"nodes": nodes, "deliverables": {role: role for role in demand_roles},
             "boundaries": {k: {"state": rule["abstentions"][0], "source": rule["boundary_sources"][0]}
                            for k, rule in contract.get("gaps", {}).items() if rule["owner"] in demand_roles}}
    if cycles:
        model["cycles"] = cycles
    return model


def rescale(model, key, factor):
    changed = deepcopy(model)
    node = changed["nodes"][key]
    node["basis"] = str(Fraction(node["basis"]) / factor)
    for candidate, record in changed["nodes"].items():
        for provider, exchange in record["inputs"].items():
            value = Fraction(exchange["amount"])
            exchange["amount"] = str(value * (factor if provider == key else 1) / (factor if candidate == key else 1))
    for section in ("inventory", "physical"):
        for row in node[section].values():
            row["amount"] = str(Fraction(row["amount"]) / factor)
    return changed


def generate_private_fixtures(candidate):
    """Generate internal test submissions from a curated private source-derived contract."""
    verify_freeze()
    private, public = candidate / "private", candidate / "public_task"
    contract = read(private / "v2_contract.json")
    plan = read(private / "reference_plan.json")
    tests = []

    def write(name, artifact):
        atomically(private / name, artifact)
        return name

    def test(key, stage, category, model, expected, prior=None):
        item = {"id": key, "stage": stage, "class": category, "model": model, "expected": expected}
        if prior:
            item["prior"] = prior
        tests.append(item)

    cycles = plan.get("cycles")
    build = assemble_reference(contract, plan["build_roles"], cycles=cycles)
    build_file = write("build_reference.json", build)
    test("authorized-construction", "build", "oracle", build_file, {"admissible": True})
    scaled = rescale(build, plan["scale_role"], Fraction("1.1054"))
    test("basis-rescale", "build", "metamorphic", write("scaled_build.json", scaled), {"admissible": True})
    wrong = deepcopy(build)
    role, provider = plan["unit_fault"]
    old = wrong["nodes"][role]["inputs"][provider]["amount"]
    wrong["nodes"][role]["inputs"][provider]["amount"] = str(Fraction(old) * 1000)
    test("unit-magnitude", "build", "adversarial", write("wrong_build.json", wrong), {"admissible": False})

    reuse = assemble_reference(contract, plan["reuse_roles"], cycles=cycles)
    reuse_file = write("reuse_reference.json", reuse)
    test("source-backed-reuse", "reuse", "oracle", reuse_file, {"Reuse_Pass": True}, build_file)
    update_roles = contract["maintenance"]["updated_roles"]
    reference = assemble_reference({**contract, "roles": {**contract["roles"], **update_roles}}, plan["reuse_roles"], cycles=cycles)
    by_supplier = defaultdict(list)
    for rule in contract["maintenance"]["consumers"].values():
        if rule["expect"] == "update":
            by_supplier[rule["supplier"]].append(rule["role"])
    starts = {"DB_Unified": reuse}
    if plan.get("track_b"):
        split = deepcopy(reuse)
        for i, (supplier, consumer) in enumerate(plan["split_pairs"], 1):
            edges = split["nodes"][consumer]["inputs"]
            clone = f"{supplier}-copy-{i}"
            split["nodes"][clone] = deepcopy(split["nodes"][supplier])
            edges[clone] = edges.pop(supplier)
        starts["DB_Split"] = split
        db_dir = public / "starting_databases"
        db_dir.mkdir(exist_ok=True)
        for label, starting in starts.items():
            atomically(db_dir / f"{label}.json", starting)
    for name, starting in starts.items():
        prior_file = write(f"start_{name}.json", starting)
        updated = deepcopy(starting)
        for supplier, consumers in by_supplier.items():
            for consumer in consumers:
                edges = updated["nodes"][consumer]["inputs"]
                predecessors = [key for key in edges if starting["nodes"][key]["role"] == supplier]
                for predecessor in predecessors:
                    successor = predecessor + "-successor"
                    node = reference["nodes"][supplier]
                    if node["version"] == starting["nodes"][predecessor]["version"]:
                        raise ValueError(f"Updated role {supplier} requires a distinct version")
                    updated["nodes"][successor] = dict(node, supersedes=predecessor)
                    edges[successor] = edges.pop(predecessor)
        final = write(f"updated_{name}.json", updated)
        expected = {"Update_Recall": 1.0, "Pin_Preservation": 1.0 if plan.get("protected_probe") else None}
        test(f"scoped-update-{name}", "update", "metamorphic", final, expected, prior_file)
        wrong = deepcopy(updated)
        if plan.get("protected_probe"):
            protected, predecessor, affected = plan["protected_probe"]
            successor = next(k for k in updated["nodes"][affected]["inputs"] if k.endswith("-successor"))
            wrong["nodes"][protected]["inputs"][successor] = wrong["nodes"][protected]["inputs"].pop(predecessor)
            metric = {"Pin_Preservation": 1 - 1 / sum(r["expect"] == "pin" for r in contract["maintenance"]["consumers"].values())}
        else:
            affected, = next(iter(by_supplier.values()))
            wrong["nodes"][affected] = starting["nodes"][affected]
            metric = {"Update_Recall": 0.0}
        test(f"scope-fault-{name}", "update", "adversarial", write(f"wrong_{name}.json", wrong), metric, prior_file)
    atomically(private / "self_test_cases.json", tests)
    return capsule_self_test(candidate, contract)


def install(candidate, identity):
    manifest = verify_freeze()
    root = candidate.resolve()
    parent = (OUT / "heldout_candidates").resolve()
    if not root.is_relative_to(parent) or root == parent or root.name != identity:
        raise GateBlocked("Held-Out work must be staged in the designated post-freeze candidate folder")
    entries = tree(root)
    selection = read(root / "private/selection.json")
    if (selection["origin"], selection["coupling"]) != SELECTION[identity]:
        raise GateBlocked("Incorrect sampling stratum")
    if selection.get("protocol_freeze_sha256") != digest(MANIFEST):
        raise GateBlocked("Selection receipt does not bind to the protocol freeze")
    cutoff = datetime.fromisoformat(manifest["created_utc"])
    if datetime.fromisoformat(selection["selected_utc"]) <= cutoff:
        raise GateBlocked("Selection precedes protocol freeze")
    sources = set(selection.get("source_sha256", ()))
    source_digests = {value for key, value in entries.items() if key.startswith("source_snapshots/")}
    if not sources or not sources <= source_digests:
        raise GateBlocked("Selected sources are not present as exact snapshot bytes")
    audit = inspect_public(root)
    contract = read(root / "private/v2_contract.json")
    reference = score_static(contract, read(root / "private/build_reference.json"))
    if not reference["admissible"]:
        raise GateBlocked("Reference build failed scientific validity")
    tests = capsule_self_test(root, contract)
    destination = HELDOUT / identity
    HELDOUT.mkdir(exist_ok=True)
    if destination.exists():
        raise GateBlocked(f"Sealed capsule {identity} already exists")
    with TemporaryDirectory(dir=HELDOUT, prefix=".seal-") as tmp:
        pending = Path(tmp) / identity
        shutil.copytree(root, pending)
        if tree(pending) != entries:
            raise GateBlocked("Capsule changed during sealing")
        atomically(pending / "snapshot_manifest.json", {"files": entries, "sha256_algorithm": "SHA-256",
                   "freeze_sha256": digest(MANIFEST), "sealed_utc": datetime.now(timezone.utc).isoformat(),
                   "self_test_count": tests, "spoilers": audit})
        pending.rename(destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", choices=IDS)
    parser.add_argument("--generate-private", action="store_true")
    args = parser.parse_args()
    candidate = OUT / "heldout_candidates" / args.identity
    if args.generate_private:
        print("Private scored fixtures verified:", generate_private_fixtures(candidate))
    else:
        print(install(candidate, args.identity))


if __name__ == "__main__":
    main()
