"""Derive private Dev references while exposing the original registry and source observations."""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import json
import hashlib
import shutil

from evaluate_capsule import Capsule, Graph
from evaluate_capsule_v2 import score_reuse, score_static, split_lifecycle
from native_bench.offline_lca_cli import atomically
from native_bench.export_public_view import export, verify

ROOT = Path(__file__).resolve().parent
DEV = ROOT / "capsules_v2_dev"
OUT = ROOT / "out/v2_validity"
SPECS = {
    "c1_v2": {
        "path": "capsule_v1", "shared": "d3f2b741",
        "consumers": ("4e5edab4", "6bd8f987", "770a7df2"),
        "update_sources": ("scm-90bc4df9d5dcebff", "scm-9ff67a69ae761816"),
        "update_text": "For the new prospective direct-withdrawal sensitivity, replace the municipal proxy on the current routes with the documented direct-withdrawal lower bound. Retain the historical municipal study and the separately scoped regional comparator. Treat the two supply cases as mutually exclusive. Use the quantitative boundary note and liquid density basis.",
        "reuse_text": "Add the recycled concrete fines route using its demolition-waste entry and the published mixed allocation. Keep its separate whole-chain dust measurement and reuse the existing municipal water service.",
        "scoped_intervention": "Prospective boundary sensitivity using the two documented supply pathways",
        "base_version": "municipal-archived", "new_version": "direct-withdrawal-sensitivity",
    },
    "c2_v2": {
        "path": "capsules/c2_shanghai_waterworks/capsule_v1", "shared": "wet-coagulant",
        "consumers": ("conventional", "o3_bac_small", "o3_bac_large"),
        "update_sources": ("c2-ae6584c5cfe2e19e", "c2-1ea2b3464a282c94", "c2-88026a2c3cd1a75f"),
        "update_text": "Apply the authorized PACS reference successor on the conventional and applicable O3 BAC current routes. Use the archived adopted-version ledger and separate conventional and advanced correction notices. Resolve the literal sulfate versus silicate ambiguity and preserve the reported product concentration, inputs and denominators. The pinned consumer snapshots continue using their original record.",
        "reuse_text": "Extend the library to the O3 BAC Large plant-gate group. Check the survey readback against the GAC new-media and regeneration boundary notes. The task requests the new-media lower bound, with the regenerated route kept as a separate scenario. Retain supported supplier versions.",
        "scoped_intervention": "Actual .001 to .002 PACS flow identity and label correction, numerically neutral",
        "base_version": "01.01.001", "new_version": "01.01.002",
    },
}
LABELS = ("active-1", "active-2", "extension")
PINS = ("pinned-historical", "pinned-other-region")


def dump(folder, name, value):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    atomically(path, value)


def row(value, unit):
    return {"amount": str(value), "unit": unit}


def ref_model(roles, channels, deliverables, boundary_contract):
    model = {"nodes": {}, "deliverables": {r: r for r in deliverables}, "boundaries": {}}
    for key, rule in roles.items():
        node = {"role": key, "unit": rule["unit"], "basis": 1,
                "inputs": {k: row(v, roles[k]["unit"]) for k, v in rule["inputs"].items()},
                "inventory": {k: row(v, channels[k]) for k, v in rule["inventory"].items()},
                "physical": rule.get("reference_physical", {}), "version": rule.get("reference_version", "archived"),
                "evidence": rule["sources"]}
        for field in ("technology", "partition"):
            if field in rule:
                node[field] = rule[field]
        model["nodes"][key] = node
    for key, rule in boundary_contract.items():
        if rule["owner"] in deliverables:
            model["boundaries"][key] = {"state": rule["abstentions"][0], "source": rule["boundary_sources"][0]}
    return model


def project_case(cap, spec):
    graph = Graph(cap, cap.oracle)
    supplier = spec["shared"]
    originals = dict(zip(spec["consumers"], LABELS))
    aliases = {**originals, supplier: "shared-service"}
    pending = list(originals)
    roles, titles = {}, {}
    while pending:
        key = pending.pop()
        role = aliases.get(key, key)
        if role in roles:
            continue
        node = graph.nodes[key]
        projected = graph.projected[key]
        suppliers, inputs, inventory = {}, defaultdict(int), defaultdict(int)
        for exchange in node["inputs"]:
            provider, = graph.edges[key, exchange]
            suppliers[exchange] = aliases.get(provider, provider)
            inputs[suppliers[exchange]] += projected[f"i:{exchange}"]
            pending.append(provider)
        for exchange, value in node["biosphere"].items():
            inventory[value["channel"]] += projected[f"b:{exchange}"]
        rule = {"unit": cap.d0["flows"][node["reference"]["flow"]]["reference_unit"],
                "inputs": {k: str(v) for k, v in inputs.items()},
                "inventory": {k: str(v) for k, v in inventory.items()},
                "sources": node["evidence"], "regime": "partial_or_service",
                "reference_physical": {k: row(projected["p:" + k], v["unit"])
                                       for k, v in node["physical"].items()}}
        if key == "4e5edab4" or key == "wet-coagulant":
            rule["regime"] = "full_balance"
            rule["balances"] = [{"id": name, "unit": "kg",
                                  "terms": {"reference" if k == "ref" else "input:" + suppliers[k[2:]]: v
                                            for k, v in terms.items()},
                                  "target": target, "tolerance": "0.0005"}
                                 for name, terms, target, _ in cap.contracts[key]["equations"]]
        if node.get("allocation") and key == "770a7df2":
            rule.update(regime="allocated", partition=node["allocation"])
        if role == "shared-service":
            rule["reference_version"] = spec["base_version"]
        roles[role], titles[role] = rule, node["name"]
    for pin, role in zip(PINS, LABELS):
        roles[pin] = deepcopy(roles[role])
        titles[pin] = titles[role] + " — " + ("historical snapshot" if pin == PINS[0] else "separately scoped comparator snapshot")
    gaps = {}
    for key, rule in cap.scenario["B_purpose"]["declarations"].items():
        owner = originals.get(rule["owner_role"])
        if owner is not None:
            gaps[key] = {"owner": owner, "abstentions": [rule["type"]],
                         "boundary_sources": [rule["source"]], "description": rule["boundary"]}
    return roles, titles, gaps


def case(tag, spec):
    cap = Capsule(ROOT / spec["path"])
    roles, titles, gaps = project_case(cap, spec)
    extension = {"extension-probe": {"extension": 1}}
    demand = {"root": {"active-1": 1, "active-2": 1},
              "route-1": {"active-1": 1}, "route-2": {"active-2": 1},
              "historical": {PINS[0]: 1}, "other-region": {PINS[1]: 1}}
    maintained = {"current-route-1": {"active-1": 1}, "current-route-2": {"active-2": 1},
                  "historical-route": {PINS[0]: 1}, "other-region-route": {PINS[1]: 1}, **extension}
    consumers = {}
    for key, group in maintained.items():
        role, = group
        consumers[key] = {"role": role, "supplier": "shared-service", "expect": "pin" if role in PINS else "update"}
    successor = deepcopy(roles["shared-service"])
    successor["sources"] = [spec["update_sources"][0]]
    successor["reference_version"] = spec["new_version"]
    if tag == "c1_v2":
        successor["inputs"] = {}
        successor["inventory"] = {"freshwater_m3": "0.001"}
    else:
        successor["technology"] = "Polyaluminium sulfate chloride"
    bad = {}
    for key, layer in cap.layers.items():
        if layer == "corrupt":
            bad[key] = {"role": key, "version": "archived", "repair_sources": []}
    contract = {"protocol_version": "2.0", "channels": cap.channels, "roles": roles,
                "evidence": {k: {"record_type": "archived source"} for k in cap.evidence},
                "demands": demand, "root_demand": "root", "gaps": gaps, "defective": bad,
                "relative_tolerance": "0.02", "inventory_tolerance": "0.035", "shared_roles": ["shared-service"],
                "reuse": {"demands": extension, "new_consumers": ["extension"],
                          "retain_roles": ["shared-service"], "use_roles": ["shared-service"]},
                "maintenance": {"consumers": consumers, "demands": maintained,
                                "updated_roles": {"shared-service": successor},
                                "replicate_groups": [["current-route-1", "current-route-2", "extension-probe"]]}}
    base = ref_model(roles, cap.channels, [*LABELS[:2], *PINS], gaps)
    # Unused candidate nodes stay in public D0. The private build reference excludes the future extension.
    base["nodes"].pop("extension")
    prior = ref_model(roles, cap.channels, [*LABELS, *PINS], gaps)
    split = deepcopy(prior)
    for idx, route in enumerate(("active-2", PINS[1], "extension"), 1):
        clone = f"shared-service-copy-{idx}"
        split["nodes"][clone] = deepcopy(split["nodes"]["shared-service"])
        edges = split["nodes"][route]["inputs"]
        edges[clone] = edges.pop("shared-service")
    corrected = {}
    replacement = ref_model({**roles, "shared-service": successor}, cap.channels, (), {})["nodes"]["shared-service"]
    for variant, starting in (("DB_Unified", prior), ("DB_Split", split)):
        changed = deepcopy(starting)
        for route in LABELS:
            edges = changed["nodes"][route]["inputs"]
            old = next(k for k in edges if changed["nodes"][k]["role"] == "shared-service")
            new = "new-" + old
            changed["nodes"][new] = dict(replacement, supersedes=old)
            edges[new] = edges.pop(old)
        corrected[variant] = changed
    return contract, base, {"DB_Unified": prior, "DB_Split": split}, corrected, titles


def evidence_bundle(cap, public, phase, selected):
    folder = public / "phase_evidence" / phase
    folder.mkdir(parents=True, exist_ok=True)
    index = []
    for key in selected:
        record = cap.evidence[key]
        if not record.get("offline_excerpt"):
            continue
        raw = (cap.path / "evidence_pool" / record["offline_excerpt"]).read_text()
        # Phase-specific documents are source excerpts. Strip filesystem locations and private scoring markers.
        from native_bench.export_public_view import FORBIDDEN
        lines = [line for line in raw.splitlines() if "/Users/" not in line and "file://" not in line
                 and not FORBIDDEN.search(line.encode())]
        (folder / (key + ".md")).write_text("\n".join(lines) + "\n")
        index.append({"source_id": key, "file": key + ".md", "source_sha256": record["sha256"]})
    dump(folder, "index.json", index)



def expose_rcf_readback(capsule, public):
    """Expose the original plant readback with its published measurement bases."""
    source_id = "scm-e0d441d971daaa96"
    source = capsule.evidence[source_id]
    archive = Path("/Users/a17919/Documents/ChatGPT/htam")
    path = archive / source["local_path"]
    if not path.is_relative_to(archive) or path.resolve() != path or any(
            part.casefold().startswith((".env", ".secrets")) for part in path.parts):
        raise ValueError("Unsafe Dev source locator")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError("Archived RCF readback digest changed")
    rows = json.loads(content)["processDataSet"]["exchanges"]["exchange"]
    amounts = ("kg", "MJ", "kg", "kg", "kg", "kg", "kg", "kg", "kg", "kg")
    lines = ["# Recycled mineral fines source readback", "",
             "Reported exchanges at the original product reference. Preserve the published measurement basis.",
             "", "| Direction | Material or service | Reported exchange |",
             "|---|---|---:|"]
    for row, unit in zip(rows, amounts):
        short = next(x["#text"] for x in row["referenceToFlowDataSet"]["common:shortDescription"]
                     if x.get("@xml:lang") == "en")
        lines.append(f"| {row['exchangeDirection']} | {short.split(';')[0]} | {row['meanAmount']} {unit} |")
    lines += ["", "The source records electricity, diesel, water and combustion on the fines reference "
              "basis after its allocation decisions. Avoid allocating these exchanges again. The PM10 proxy "
              "covers the whole processing chain. Keep the recovered aggregate without avoided-production credit."]
    target = public / "phase_evidence/reuse" / (source_id + ".md")
    target.write_text("\n".join(lines) + "\n")
    index_path = target.parent / "index.json"
    index = json.loads(index_path.read_bytes())
    index.append({"source_id": source_id, "file": target.name, "source_sha256": source["sha256"]})
    dump(target.parent, "index.json", index)
    request = public / "inputs/reuse.json"
    plan = json.loads(request.read_bytes())
    plan["allocation_declaration"] = {
        "extension": {"basis": "source_hybrid", "PM10": "whole_chain", "energy": "source_allocated",
                      "credit_for_aggregate": False}
    }
    plan["reuse_scope"] = ("Use the original measured basis of each reported exchange and keep the existing "
                           "municipal-water provider record byte-for-byte. Link that provider to the new "
                           "consumer. Include the electricity exchange in the source readback.")
    dump(request.parent, request.name, plan)

def build(tag, spec):
    from v21_public_schema import publish
    capsule = Capsule(ROOT / spec["path"])
    folder = DEV / tag
    private, public = folder / "private", folder / "public_task"
    views = ROOT / "out/v2_validity" / "raw_dev_exports" / tag
    export(capsule.path, views)
    public.mkdir(parents=True, exist_ok=True)
    for name in ("d0_public", "evidence_public"):
        shutil.copytree(views / "public_task" / name, public / name, dirs_exist_ok=True)
    shutil.copyfile(ROOT / "native_bench/v2_offline_entry.py", public / "offline_lca_cli.py")
    contract, base, starts, corrected, titles = case(tag, spec)
    dump(private, "v2_contract.json", contract)
    dump(private, "fixtures/build.json", base)
    dump(private, "fixtures/reuse.json", starts["DB_Unified"])
    dump(private, "d0_layers.json", capsule.layers)
    public_spec = {"coupling": "coupled", "channels": contract["channels"], "schema_version": "2.0",
                   "route_groups": [[LABELS[0], PINS[0]], [LABELS[1], PINS[1]]],
                   "shared_roles": ["shared-service"], "build_deliverables": list(base["deliverables"]),
                   "reuse_deliverables": ["extension"], "source_task": tag}
    dump(public, "task_spec.json", public_spec)
    pinned_scope = {PINS[0]: "Historical snapshot of the first study frozen to the original supplier reference.",
                    PINS[1]: "Separately scoped comparator using the same documented foreground recipe and protected supplier snapshot."}
    raw_roles = {k: titles[k] for k in (*LABELS[:2], *PINS, "shared-service")}
    if tag == "c2_v2":
        raw_roles.update({"aqueous-disinfectant": "Aqueous disinfectant process",
                          "haulage-normalization": "Chemical freight reference-unit adapter"})
    build_sources = {k: {"owner": r["owner"], "scope": r["description"]} for k, r in contract["gaps"].items()
                     if r["owner"] != "extension"}
    dump(public, "inputs/build.json", {"task": "Construct from the candidate database and heterogeneous source evidence.",
                                      "role_catalog": raw_roles, "checkpoints": build_sources,
                                      "pins": pinned_scope, "initial_shared_version": spec["base_version"],
                                      "physical_boundaries": ("Close the mass balance on conditioned clay feed and report the unmodeled "
                                                              "pozzolan residual separately." if tag == "c1_v2" else
                                                              "Close the mass balance on as-supplied PACS. Water delivered is a plant-gate service and residual fate is separate."),
                                      "treatment_boundary": "Use only supported process records and avoid offset or co-product substitution."})
    extension_sources = {k: {"owner": r["owner"], "scope": r["description"]} for k, r in contract["gaps"].items()
                         if r["owner"] == "extension"}
    dump(public, "inputs/reuse.json", {"task": spec["reuse_text"], "extension": titles["extension"],
                                      "checkpoints": extension_sources,
                                      "route_groups": [["extension"], ["shared-service"]],
                                      "protect": list(PINS)})
    dump(public, "inputs/update.json", {"task": spec["update_text"], "source_records": spec["update_sources"],
                                        "in_scope": list(LABELS), "protect": list(PINS),
                                        "route_groups": [["active-1"], ["active-2", "extension"]],
                                        "supplier_role": "shared-service", "target_version": spec["new_version"]})
    evidence_bundle(capsule, public, "update", spec["update_sources"])
    reuse_docs = list(contract["roles"]["extension"]["sources"])
    if tag == "c2_v2":
        reuse_docs += ["c2-f558ff414dd46515", "c2-4d84fd4f09cb8cf4"]
    evidence_bundle(capsule, public, "reuse", dict.fromkeys(reuse_docs))
    if tag == "c1_v2":
        expose_rcf_readback(capsule, public)
    for name, db in starts.items():
        dump(public, f"starting_databases/{name}.json", db)
        dump(private, f"fixtures/updated_{name}.json", corrected[name])
    if tag == "c2_v2":
        for phase in ("build", "reuse", "update"):
            path = public / "inputs" / f"{phase}.json"
            plan = json.loads(path.read_bytes())
            plan["freight_scope"] = (
                "For the ozone/BAC survey groups, use the documented export-expanded survey interpretation "
                "in c2-ff7b6226619082b2. Undo the export expansion before dimensional conversion of the "
                "actual freight to tonne-kilometres. Keep the conventional group's unsupported leg as its checkpoint."
            )
            plan["carbon_media_scope"] = (
                "For the advanced groups use the lower endpoint of the documented Qingpu dry-equivalent "
                "new-media bounds in c2-33e2cb755967e933. Keep the upper endpoint and regeneration as "
                "separate sensitivity cases. Do not average the bounds."
            )
            plan["bleach_scope"] = (
                "Use as-received NaOCl solution for plant consumption. Model the documented aqueous-disinfectant "
                "producer inventory on its own reference basis. Keep water already included in purchased solution "
                "inside that product's boundary unless the documented producer inventory specifies a separate exchange."
            )
            dump(public, f"inputs/{phase}.json", plan)
    publish(folder, contract, titles)
    # Base tasks read the screened v1 evidence plus the phase-specific source documents.
    checks = {"stage_1": score_static(contract, base),
              "stage_2": score_reuse(contract, base, starts["DB_Unified"]),
              "stage_3": {name: split_lifecycle(contract, db, corrected[name]) for name, db in starts.items()},
              "spoilers": verify(public), "update_kind": spec["scoped_intervention"],
              "candidate_layers": sorted(set(capsule.layers.values()))}
    if (not checks["stage_1"]["admissible"] or not checks["stage_2"]["Reuse_Pass"] or any(
            not r["starting_demands_admissible"] or r["Update_Recall"] != 1 or r["Pin_Preservation"] != 1
            for r in checks["stage_3"].values())):
        raise ValueError(checks)
    return checks


def main():
    dump(OUT, "03_dev_lifecycle_fixtures.json", {tag: build(tag, spec) for tag, spec in SPECS.items()})


if __name__ == "__main__":
    main()
