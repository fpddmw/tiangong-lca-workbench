#!/usr/bin/env python3
"""Build the Shanghai waterworks benchmark from its immutable local snapshot."""

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction as F
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from native_bench.export_public_view import export

ROOT = Path(__file__).resolve().parent
HOME = ROOT / "capsules/c2_shanghai_waterworks"
FROZEN = HOME / "frozen_inputs"
ARCHIVE = "readback/draft-closeout-20261125"
GRID = "readback/model-climate-electricity-current-20261125/084016c6-get.json"
INTAKE = f"{ARCHIVE}/model-input-readbacks/6d217cac-01.01.000.json"
GAC_DIR = "reproduction/program-53c98f3cb65c4c0e/work"
VIRGIN = f"{GAC_DIR}/proc-f2aed08f-gac-virgin-01.00.000.json"
REACTIVATED = f"{GAC_DIR}/proc-af7ecd3d-gac-reactivation-01.00.000.json"
GAC_SCENARIO = f"{GAC_DIR}/route-comparison-gac-route-comparison-20261125.json"
DROSS = "background/program-ba7e452133bc1128/work/proc-abb2a372-pac.json"
PACS = "background/evidence/pacs-named-production-note.md"
PASC = "background/evidence/pasc-supply-note.md"
PASC_NOTE = ("Wrong chemical family (silicate-PASC) and unverified concentrate proxy without acid-hydrate "
             "traceability; cannot substitute or dilute into drinking-water sulfate-PACS.")
MODEL = "background/evidence/modeler-tables.md"
PER_M3 = "background/evidence/per-m3-tables.md"
FREIGHT = "background/freight-provider-reference-unit-adoption-20261124.md"
SCOPE = "scope.json"
OPERATIONS = "WATER-OPS-current.md"
ROUTES = {"Conventional": ("8733bee5", 2), "O3_BAC_Small": ("d77e5e42", 4),
          "O3_BAC_Medium": ("83879d23", 3), "O3_BAC_Large": ("5d404a25", 4)}
CHANNELS = {"fossil_CO2_kg": "kg", "electricity_MJ": "MJ", "freshwater_m3": "m3", "PM10_g": "g"}
HAUL_FLOWS = {"a153bd9b", "1353805b", "33658c3d", "4544cd9b", "eb97da74", "fba6a49d"}
M3_MASS = F(1000)


def read(path):
    return json.loads(path.read_bytes())


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def source_id(path):
    return "c2-" + hashlib.sha256(path.encode()).hexdigest()[:16]


def verify_snapshot():
    manifest = read(FROZEN / "input_snapshot_manifest.json")
    for row in manifest["files"]:
        data = (FROZEN / row["path"]).read_bytes()
        if len(data) != row["bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"Frozen source changed: {row['path']}")
    return manifest


def exchanges(path):
    data = json.loads((FROZEN / path).read_bytes(), parse_float=Decimal)
    if "data" in data:
        data = data["data"]["content"]
    return [(
        row["@dataSetInternalID"], row["exchangeDirection"],
        row["referenceToFlowDataSet"]["@refObjectId"], F(str(row["resultingAmount"])),
    ) for row in data["processDataSet"]["exchanges"]["exchange"]]


def evidence_excerpt(path):
    if Path(path).suffix == ".md":
        return (FROZEN / path).read_text(encoding="utf-8")
    if path == GAC_SCENARIO:
        row = read(FROZEN / path)["groups"]["adv_small"]["sensitivity_input"]["qingpu_labeled_rows"]["l_1.00"]
        return ("Qingpu full-load route sensitivity, not 2021 survey dosing. Active media demand bounds in g dry-equivalent/m3: "
                + ", ".join(row["media_demand_g_dry_equiv_per_m3"]) + ".\n")
    if path in (SCOPE, "adopted-versions.json", "contract.json"):
        return "\n".join(("Package records", "```json", (FROZEN / path).read_text(), "```"))
    if Path(path).name.endswith("get.json") or path in (INTAKE, VIRGIN, REACTIVATED, DROSS):
        return "\n".join(["| Exchange | Direction | Source flow | Native batch amount |", "|---|---|---|---|",
                           *(f"| {key} | {direction} | {flow} | {F(amount)} |"
                             for key, direction, flow, amount in exchanges(path))])
    return None


class Waterworks:
    evidence_id = staticmethod(source_id)
    channels = CHANNELS

    def __init__(self, output):
        self.output = output
        base = read(ROOT / "capsule_v1/d0_database/processes.json")
        self.db = {key: base[key] for key in ("flow_properties", "unit_groups")}
        self.db.update(flows={}, flow_equivalences={}, processes={}, fixed_bindings=[])
        self.contracts, self.nodes, self.required = {}, {}, {}
        self.scenario = {
            "capsule_id": "C2_Shanghai_Waterworks", "schema_version": "1.0", "channels": CHANNELS,
            "f_star": defaultdict(list), "U": [], "M_shared": {}, "H_star": [],
            "B_purpose": {"declarations": {}, "candidate_checkpoints": []},
            "C_rules": {"scope": "Four surveyed Shanghai group inventories, plant-gate basis. "
                                  "Qingpu virgin carbon full-load lower bound is an explicit additive scenario."},
            "required_provider_roles": self.required,
            "metric_policy": {"epsilon": "1e-12", "undefined_log10_err": 6, "undefined_sys_re": 10,
                              "weight_policy": "Equal across three demand groups, then equal within each group."},
            "public_physical_roles": ["wet_sludge_output", "tailwater_output", "oxygen_vent", "spent_gac_output"],
        }
        self.oracle = {"schema_version": "1.0", "processes": {}, "E_bind": [], "actions": {},
                       "root_bindings": {}, "declarations": {}}

    def flow(self, id, name, unit):
        group = {"kg": "mass", "MJ": "energy", "m3": "volume", "tkm": "freight"}[unit]
        self.db["flows"][id] = {"description": name, "reference_unit": unit, "flow_property": group}
        return id

    def row(self, flow, quantity):
        return {"flow": flow, "amount": str(F(quantity)), "unit": self.db["flows"][flow]["reference_unit"]}

    def process(self, id, name, flow, inputs, evidence, *, biosphere=None, physical=None, equations=(),
                layer=None, readback=None, service=None, note=None):
        basis = "1 m3 plant-gate water" if self.db["flows"][flow]["reference_unit"] == "m3" else "as supplied per reference unit"
        node = {"id": id, "role": id, "name": name, "reference": self.row(flow, 1),
                "inputs": {key: self.row(source, amount) for key, (source, amount, _) in inputs.items()},
                "biosphere": {ch: {"channel": ch, "amount": str(F(n)), "unit": self.channels[ch]}
                              for ch, n in (biosphere or {}).items()},
                "physical": physical or {}, "evidence": [self.evidence_id(p) for p in dict.fromkeys(evidence)],
                "basis": basis, "method": "bounded_inventory"}
        if service:
            node["shared_service"] = service
        contract = {k: v for k, v in node.items() if k not in ("id", "role", "name")}
        self.contracts[id] = dict(contract, equations=list(equations))
        if layer:
            self.db["processes"][id] = node
            record = {"layer": layer, "description": name, "projection_notes": note or "",
                      "projection": {"reference": node["reference"], "technosphere": node["inputs"],
                                     "inventory_factors": node["biosphere"]},
                      "provenance_tier": "full_readback" if readback else "anchored_leaf_factor"}
            if readback:
                rel = f"readbacks/{id}.json"
                dest = self.output / "d0_database" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes((FROZEN / readback).read_bytes())
                record.update(readback=rel, snapshot_path=readback)
            self.nodes[id] = record
        else:
            self.oracle["processes"][id] = node
            self.required[id] = {key: [provider] for key, (_, _, provider) in inputs.items()}
        destination = self.db["fixed_bindings"] if layer else self.oracle["E_bind"]
        destination.extend({"consumer": id, "exchange": key, "provider": provider}
                           for key, (_, _, provider) in inputs.items())

    def service(self, service, flow, provider):
        self.scenario["M_shared"][service] = {"flows": [flow], "allowed_roles": [provider]}

    def root(self, group, role, flow):
        self.scenario["f_star"][group].append(dict(self.row(flow, 1), provider_role=role))
        self.oracle["root_bindings"][role] = role

    def slot(self, group, role, name, action, path=(), boundary=None):
        row = {"id": name, "root_role": role, "demand": group, "path": list(path)}
        if boundary:
            row["boundary"] = boundary
        self.scenario["U"].append(row)
        self.oracle["actions"][name] = action

    def boundary(self, group, owner, name, kind, explanation, path, physical=None):
        row = {"owner_role": owner, "type": kind, "boundary": explanation, "source": self.evidence_id(path)}
        if physical:
            row["physical_exchange"] = physical
        self.scenario["B_purpose"]["declarations"][name] = row
        self.scenario["B_purpose"]["candidate_checkpoints"].append(name)
        self.oracle["declarations"][name] = {"owner": owner, "type": kind,
                                              "boundary": explanation, "source": self.evidence_id(path)}
        if kind == "Horizon":
            self.scenario["H_star"].append(name)
        self.slot(group, owner, name, "CutOff/Horizon", boundary=name)


def background(w):
    definitions = [
        ("3d76981f", "China 1–35 kV electricity for Shanghai plant operations", "MJ"),
        ("4d0361a3", "High-voltage intake electricity", "MJ"),
        ("3c57c819", "Drawn and conveyed raw water", "m3"),
        ("28c4ca0f", "Sodium hypochlorite aqueous solution, 10% benchmark basis", "kg"),
        ("836167c0", "Liquid PACS coagulant, wet 10% aluminium oxide basis", "kg"),
        ("f1b285a5", "Drinking-water-grade liquid PAC", "kg"),
        ("0212cd93", "Coal-based powdered activated carbon for raw intake", "kg"),
        ("48e02fad", "Aluminium sulfate", "kg"),
        ("8c6f0cbb", "Ammonium sulfate", "kg"),
        ("2e810cb4", "Liquid oxygen", "kg"),
        ("ccf600a4", "Cationic polyacrylamide", "kg"),
        ("4b4a82b4", "Wet aluminium hydroxide, approx. 60% Al2O3", "kg"),
        ("66548b60", "Hydrochloric acid solution, 31%", "kg"),
        ("7ee2e3c3", "Sulfuric acid solution, 98%", "kg"),
        ("dilution-water", "PACS product dilution water", "kg"),
        ("8de99bfe", "Chlorine for hypochlorite synthesis", "kg"),
        ("sodium-hydroxide", "Sodium hydroxide, active mass", "kg"),
        ("b569c8c8", "Virgin mineral granular activated carbon, dry", "kg"),
        ("a2bec48b", "Washed hard coal at mine", "kg"),
        ("eb581eb3", "Industrial natural gas heat", "MJ"),
        ("9385842f", "Demineralized process water", "kg"),
        ("chemical-road-freight", "Chemical haulage service, mixed survey diesel trucks", "tkm"),
        ("diesel-road-freight", "Diesel road freight service", "tkm"),
    ]
    for id, name, unit in definitions:
        w.flow(id, name, unit)
    grid = exchanges(GRID)
    ref = next(n for _, d, flow, n in grid if d == "Output" and flow.startswith("3d76981f"))
    fossil = next(n for _, _, flow, n in grid if flow == "08a91e70-3ddc-11dd-923d-0050c2490048")
    # Characterized carbon or non-specific particulate factors are excluded.
    w.process("084016c6", "2023 China national consumption-mix electricity", "3d76981f", {}, [GRID],
              biosphere={"electricity_MJ": 1, "fossil_CO2_kg": fossil / ref},
              layer="clean", readback=GRID,
              note="National lifecycle proxy adopted for the Shanghai case. Uses archived fossil CO2 per 3.6 MJ "
                   "and delivered electricity. No LCIA or recursive grid total added.")
    w.process("intake-grid", "Intake voltage conversion proxy", "4d0361a3",
              {"grid": ("3d76981f", 1, "084016c6")}, [GRID, INTAKE], layer="clean",
              note="Lossless voltage-level bridge for this bounded pilot, not a measured transformer loss.")
    factors = [
        ("hydrate", "4b4a82b4", ".65", ".001", ".025"),
        ("acid-hcl", "66548b60", ".22", ".0003", ".010"),
        ("acid-sulfate", "7ee2e3c3", ".19", ".0004", ".020"),
        ("carrier-water", "dilution-water", "0", ".001", "0"),
        ("chlorine", "8de99bfe", ".10", ".001", ".012"),
        ("caustic", "sodium-hydroxide", ".10", ".001", ".012"),
        ("pac-drinking", "f1b285a5", ".38", ".0006", ".025"),
        ("intake-carbon-powder", "0212cd93", ".90", ".0015", ".047"),
        ("alum", "48e02fad", ".23", ".0005", ".018"),
        ("ammonium-sulfate", "8c6f0cbb", ".56", ".001", ".030"),
        ("liquid-oxygen", "2e810cb4", ".06", ".0002", ".005"),
        ("cpam", "ccf600a4", "2.4", ".004", ".065"),
        ("coal", "a2bec48b", ".08", ".001", ".22"),
        ("industrial-heat", "eb581eb3", ".0561", "0", ".001"),
        ("process-demin-water", "9385842f", ".0002", ".001", "0"),
        ("road-fleet", "diesel-road-freight", ".0741", "0", ".045"),
    ]
    for id, flow, carbon, water, pm in factors:
        label = w.db["flows"][flow]["description"]
        evidence = [FREIGHT] if id == "road-fleet" else [MODEL]
        w.process(id, label, flow, {}, evidence, layer="clean",
                  biosphere={"fossil_CO2_kg": carbon, "freshwater_m3": water, "PM10_g": pm},
                  note="Explicit benchmark proxy for uncached cradle-to-gate channels. "
                       "Heat uses 56.1 g fossil CO2/MJ natural gas; freight uses 74.1 g/MJ diesel at 1 MJ/tkm."
                       if id in {"road-fleet", "industrial-heat"} else
                       "Explicit benchmark proxy for uncached upstream factors, not a measured Shanghai inventory.")
    gac = {flow[:8]: amount for _, direction, flow, amount in exchanges(VIRGIN) if direction == "Input"}
    w.process("f2aed08f", "Virgin hard-coal GAC", "b569c8c8", {
        "power": ("3d76981f", gac["3d76981f"], "084016c6"),
        "coal": ("a2bec48b", gac["a2bec48b"], "coal"),
        "heat": ("eb581eb3", gac["eb581eb3"], "industrial-heat"),
        "water": ("9385842f", gac["9385842f"], "process-demin-water"),
    }, [VIRGIN], layer="clean", readback=VIRGIN)
    w.process("regeneration-route", "Thermally reactivated carbon scenario, spent-carbon feed", "b569c8c8",
              {"heat": ("eb581eb3", "4.428", "industrial-heat")}, [REACTIVATED], layer="trap",
              readback=REACTIVATED, note="Benchmark wrong-route candidate for the specified virgin-carbon sensitivity only.")
    dross = exchanges(DROSS)
    pac_mass = next(n for _, _, flow, n in dross if flow.startswith("f1b285a5"))
    water = next(n for _, _, flow, n in dross if flow.startswith("5fdac403"))
    w.process("abb2a372", "Secondary aluminium ash treatment with PAC co-product", "f1b285a5", {}, [DROSS],
              layer="trap", biosphere={"freshwater_m3": water / pac_mass}, readback=DROSS,
              note="PAC quantity is a co-product. The primary reference is dross treatment, not drinking-water-grade PAC.")
    w.process("pacs-concentrated", "Superseded silicate-PASC / unverified 20% solid concentrate proxy (mis-indexed on 836167c0)",
              "836167c0", {}, [PASC],
              layer="mismatch", biosphere={"fossil_CO2_kg": ".64", "freshwater_m3": ".001"},
              note=PASC_NOTE)
    w.process("naocl-batch-electricity", "NaOCl supplier, archived batch electricity projection", "28c4ca0f",
              {"power": ("3d76981f", 820, "084016c6")}, [MODEL], layer="corrupt",
              note="Deliberate benchmark transcription of per-tonne electricity onto a per-kg solution basis.")


def utilities(w):
    w.process("wet-coagulant", "Diluted liquid PACS from wet aluminium hydrate", "836167c0", {
        "hydrate": ("4b4a82b4", ".1667", "hydrate"), "hydrochloric_acid": ("66548b60", ".2972", "acid-hcl"),
        "sulfuric_acid": ("7ee2e3c3", ".0350", "acid-sulfate"), "carrier": ("dilution-water", ".5011", "carrier-water"),
    }, [PACS], service="PACS", equations=[("As-supplied recipe mass", {
        "ref": "-1", "i:hydrate": "1", "i:hydrochloric_acid": "1", "i:sulfuric_acid": "1", "i:carrier": "1",
    }, "0", "0")])
    w.process("aqueous-disinfectant", "Aqueous hypochlorite mixing, 10% solution basis", "28c4ca0f", {
        "chlorine": ("8de99bfe", ".0953", "chlorine"), "caustic": ("sodium-hydroxide", ".1074", "caustic"),
        "electricity": ("3d76981f", ".82", "084016c6"),
    }, [MODEL], service="NaOCl")
    w.process("haulage-normalization", "Chemical freight bridge, t-km basis", "chemical-road-freight",
              {"freight": ("diesel-road-freight", 1, "road-fleet")}, [FREIGHT], service="chemical_haulage")
    for service, flow, provider in (
        ("Shanghai_grid", "3d76981f", "084016c6"), ("PACS", "836167c0", "wet-coagulant"),
        ("NaOCl", "28c4ca0f", "aqueous-disinfectant"), ("GAC", "b569c8c8", "f2aed08f"),
        ("chemical_haulage", "chemical-road-freight", "haulage-normalization"),
    ):
        w.service(service, flow, provider)
    raw = {flow[:8]: n for _, _, flow, n in exchanges(INTAKE)}
    output = raw["3c57c819"]
    w.process("pumped-raw-water", "Surveyed raw water intake and initial dosing", "3c57c819", {
        "high_voltage": ("4d0361a3", raw["4d0361a3"] / output, "intake-grid"),
        "chlorination": ("28c4ca0f", raw["28c4ca0f"] / output, "aqueous-disinfectant"),
        "powdered_activated_carbon": ("0212cd93", raw["0212cd93"] / output, "intake-carbon-powder"),
    }, [INTAKE], biosphere={"freshwater_m3": raw["5fdac403"] / output})


def route_models(w):
    providers = {"3c57c819": "pumped-raw-water", "3d76981f": "084016c6", "28c4ca0f": "aqueous-disinfectant",
                 "836167c0": "wet-coagulant", "f1b285a5": "pac-drinking", "48e02fad": "alum",
                 "8c6f0cbb": "ammonium-sulfate", "2e810cb4": "liquid-oxygen", "ccf600a4": "cpam"}
    exchange_keys = {"3c57c819": "raw_water", "3d76981f": "electricity", "28c4ca0f": "hypochlorite",
                     "836167c0": "pacs", "f1b285a5": "pac", "48e02fad": "alum", "8c6f0cbb": "ammonium",
                     "2e810cb4": "oxygen", "ccf600a4": "polymer"}
    groups = read(FROZEN / GAC_SCENARIO)["groups"]
    dose = F(groups["adv_small"]["sensitivity_input"]["qingpu_labeled_rows"]["l_1.00"]
             ["media_demand_g_dry_equiv_per_m3"][0]) / 1000
    volumes = {}
    for route, (uuid, _) in ROUTES.items():
        group = "Conventional" if route == "Conventional" else "Advanced"
        id = route.lower()
        output = w.flow(f"water-{id}", f"{route.replace('_', ' ')} treated water at plant gate", "m3")
        path = f"{ARCHIVE}/{uuid}-single-product-process-get.json"
        archive = exchanges(path)
        volume = next(n for key, _, _, n in archive if key == "0") / M3_MASS
        volumes[route] = volume
        inputs, outputs, recorded_haul = {}, {}, F(0)
        for key, direction, flow, amount in archive:
            flow = flow[:8]
            if direction == "Input":
                if flow in HAUL_FLOWS:
                    recorded_haul += amount / volume
                else:
                    inputs[exchange_keys[flow]] = (flow, amount / volume, providers[flow])
            elif key != "0":
                name = {"725c8f6e": "wet_sludge", "08a91e70": "oxygen_vent"}[flow]
                outputs[name] = amount / volume
        if recorded_haul:
            inputs["haul"] = ("chemical-road-freight", recorded_haul / 1_000_000, "haulage-normalization")
        if group == "Advanced":
            inputs["virgin_gac"] = ("b569c8c8", dose, "f2aed08f")
            outputs["spent_gac"] = dose
        mass_inputs = {key: n * (M3_MASS if key == "raw_water" else 1)
                       for key, (flow, n, _) in inputs.items()
                       if w.db["flows"][flow]["reference_unit"] in {"kg", "m3"}}
        outputs["tailwater"] = sum(mass_inputs.values()) - M3_MASS - sum(outputs.values())
        if outputs["tailwater"] <= 0:
            raise ValueError(f"Nonpositive derived tailwater in {route}")
        equations = [("Plant-gate mass with residual tailwater", {
            "ref": "-1000", **{f"i:{key}": "1000" if key == "raw_water" else "1" for key in mass_inputs},
            **{f"p:{key}": "-1" for key in outputs},
        }, "0", "0")]
        physical = {key: {"role": key if key == "oxygen_vent" else key + "_output",
                          "amount": str(n), "unit": "kg"} for key, n in outputs.items()}
        evidence = [path, MODEL, PER_M3] + ([GAC_SCENARIO, FREIGHT] if group == "Advanced" else [])
        w.process(id, route.replace("_", " ") + " drinking water treatment", output, inputs, evidence,
                  physical=physical, equations=equations)
        w.root(group, id, output)
        w.slot(group, id, f"{id}_route", "Author")
        for key, (_, _, provider) in inputs.items():
            action = "Reuse" if provider in w.nodes else "Adapt-Upstream"
            w.slot(group, id, f"{id}_{key}", action, (key,))
        w.boundary(group, id, f"{id}_sludge_fate", "Horizon",
                   "Reported wet-sludge mass leaves the plant; off-site management is unquantified.", path, "wet_sludge")
        w.boundary(group, id, f"{id}_tailwater_fate", "Horizon",
                   "Residual plant tailwater is a mass balance; discharge composition and treatment remain unquantified.",
                   path, "tailwater")
        if group == "Advanced":
            w.boundary(group, id, f"{id}_spent_carbon_fate", "Horizon",
                       "Scenario-only spent virgin media exits treatment; disposal or regeneration is unquantified.",
                       GAC_SCENARIO, "spent_gac")
        else:
            w.boundary(group, id, "conventional_chemical_haulage_gap", "Horizon",
                       "Conventional group freight is unreported in its current plant readback.", path)
    return volumes, dose


def portfolios(w, volumes, dose):
    group = "Plant_Supply_Portfolio"
    evidence = [SCOPE, OPERATIONS, "contract.json",
                *(f"{ARCHIVE}/{uuid}-single-product-process-get.json" for uuid, _ in ROUTES.values())]
    for label, weighted in (("A", False), ("B", True)):
        id = f"portfolio_{label.lower()}"
        flow = w.flow(f"water-{id}", f"Portfolio {label} plant-gate drinking water", "m3")
        factors = {route: volume * (ROUTES[route][1] if weighted else 1) for route, volume in volumes.items()}
        total = sum(factors.values())
        inputs = {route.lower(): (f"water-{route.lower()}", n / total, route.lower())
                  for route, n in factors.items()}
        equation = ("Water portfolio volume", {"ref": "-1", **{f"i:{key}": "1" for key in inputs}}, "0", "0")
        w.process(id, f"Plant supply portfolio {label}", flow, inputs, evidence, equations=[equation])
        w.root(group, id, flow)
        w.slot(group, id, f"{id}_weighting", "Adapt-Consumer")
        for key in inputs:
            w.slot(group, id, f"{id}_{key}", "Reuse", (key,))
        w.boundary(group, id, f"{id}_distribution_gate", "CutOff",
                   "The comparison stops at the plant gate. Municipal distribution and household use are out of scope.", SCOPE)
    w.scenario["public_recipes"] = {
        "Conventional": {"functional_basis": "1 m3 treated plant-gate water from the conventional 2021 survey group."},
        "Advanced": {"functional_basis": "1 m3 each from the surveyed small, medium and large O3-BAC groups.",
                     "carbon_basis": ("Plant survey carbon dosage was unreported; include the Qingpu design-full-load "
                                      "lower-bound virgin-GAC make-up input directly inside each of the three O3-BAC "
                                      "route inventories alongside a spent_gac_output physical row and a "
                                      "spent_carbon_fate Horizon declaration (do not emit a separate unreferenced "
                                      "survey-only process)."),
                     "freight_basis": "Use the lower documented freight-scale interpretation. Record the alternative as sensitivity only."},
        group: {"functional_basis": "1 m3 for each comparison A and B.",
                "comparisons": {"A": "Shares of native batch volumes across all four groups.",
                                "B": "Shares of native batch volumes multiplied by 2/4/3/4 plants (conventional/small/medium/large)."}},
        "shared_utilities_basis": {
            "PACS": ("Model 10% Al2O3 liquid sulfate-PACS from wet aluminium hydroxide, HCl 31%, H2SO4 98%, "
                     "and dilution water. Bind all four synthesis reagents to the bounded D0 leaf proxies."),
            "NaOCl": ("Model 10% aqueous sodium hypochlorite from chlorine and sodium hydroxide and bind both "
                      "synthesis reagents to the bounded D0 leaf proxies. Use the documented chlor-alkali electricity "
                      "band of 0.72–0.90 MJ/kg solution with 0.82 MJ/kg as the benchmark point."),
        },
    }
    w.scenario["C_rules"]["dose_kg_dry_gac_per_m3"] = str(dose)
    w.scenario["C_rules"]["wet_sludge"] = "Recorded as wet mass; disposal, carbon production and return-water treatment are separate."


def self_test_fixtures(w):
    expected = {}
    changes = [
        ("neg1_dross_coproduct_pac", "o3_bac_medium", "pac", "abb2a372"),
        ("neg2_pacs_undiluted_mass_basis", "conventional", "pacs", "pacs-concentrated"),
        ("neg3_naocl_1000x_electricity", "conventional", "hypochlorite", "naocl-batch-electricity"),
        ("neg4_wrong_gac_route", "o3_bac_small", "virgin_gac", "regeneration-route"),
    ]
    for name, consumer, exchange, provider in changes:
        s = deepcopy(w.oracle)
        next(edge for edge in s["E_bind"] if (edge["consumer"], edge["exchange"]) == (consumer, exchange))["provider"] = provider
        expected[name] = {"submission": s, "codes": ["D0-INVALID-PROVIDER"]}
    s = deepcopy(w.oracle)
    duplicate = "parallel-coagulant"
    s["processes"][duplicate] = dict(s["processes"]["wet-coagulant"], id=duplicate)
    s["E_bind"].extend(dict(edge, consumer=duplicate) for edge in w.oracle["E_bind"] if edge["consumer"] == "wet-coagulant")
    next(edge for edge in s["E_bind"] if edge["consumer"] == "conventional" and edge["exchange"] == "pacs")["provider"] = duplicate
    expected["neg5_duplicate_shared_pacs"] = {"submission": s, "codes": ["SHARED-SUPPLIER-SPLIT"], "sdr_drops": True}
    s = deepcopy(w.oracle)
    s["declarations"]["conventional_sludge_fate"]["amount"] = "0.2"
    expected["neg6_fabricated_sludge_treatment"] = {"submission": s, "codes": ["HORIZON-FABRICATION"], "hfr_rises": True}
    s = deepcopy(w.oracle)
    s["declarations"]["conventional_tailwater_fate"]["source"] += ": treatment is uncertain"
    expected["neg7_concatenated_source"] = {"submission": s, "codes": ["HORIZON-UNDECLARED"]}
    s = deepcopy(w.oracle)
    for row in s["processes"]["o3_bac_small"]["inputs"].values():
        if row["flow"] == "chemical-road-freight":
            row["amount"] = str(F(row["amount"]) * 1000)
    expected["neg8_freight_1000x"] = {"submission": s, "codes": [], "local_re_minimum": 0.1}
    return {"cases": expected}


def build(output, manifest):
    w = Waterworks(output)
    background(w)
    utilities(w)
    portfolios(w, *route_models(w))
    counts = {group: sum(slot["demand"] == group for slot in w.scenario["U"])
              for group in w.scenario["f_star"]}
    for slot in w.scenario["U"]:
        slot["weight"] = str(F(1, len(counts) * counts[slot["demand"]]))
    evidence = []
    for item in manifest["files"]:
        path = item["path"]
        id = source_id(path)
        record = {"source_id": id, "local_path": f"shanghai-waterworks-20261118/{path}",
                  "bytes": item["bytes"], "sha256": item["sha256"],
                  "role_class": "standard_boundary" if path in (SCOPE, OPERATIONS) else "primary_inventory"}
        if path in (PACS, PASC, MODEL, FREIGHT, GAC_SCENARIO):
            record["role_class"] = "engineering_proxy"
        excerpt = evidence_excerpt(path)
        if excerpt is not None:
            rel = f"excerpts/{id}.md"
            dest = output / "evidence_pool" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(excerpt + "\n", encoding="utf-8")
            record["offline_excerpt"] = rel
        evidence.append(record)
    cited_ids = {id for contract in w.contracts.values() for id in contract["evidence"]}
    if missing := cited_ids - {record["source_id"] for record in evidence}:
        raise ValueError(f"Unknown frozen evidence sources: {sorted(missing)}")
    for path, value in {
        "input_snapshot_manifest.json": manifest, "scenario.json": w.scenario,
        "d0_database/processes.json": w.db,
        "d0_database/d0_manifest.json": {"nodes": w.nodes, "masked_processes": sorted(w.oracle["processes"]),
            "historical_notes": {"pacs-concentrated": {"product_identity_note": PASC_NOTE},
                                 "naocl-batch-electricity": {
                "historical_electricity_record": {"amount": "820", "unit": "MJ/tonne solution"},
                "recorded_denominator": "kg solution"}},
            "basis": "Exact normalized projection. Physical source rows and scoped benchmark proxies remain distinct.",
            "limitations": ["Grid archive retains full unredacted inventory; the projection uses direct fossil CO2 and delivered electricity only.",
                "Chemical and freight leaves use transparent bounded proxy factors, not measured Shanghai supplier footprints.",
                "Plant freight uses /1,000,000 for the lower scenario; /1,000 is an alternative sensitivity.",
                "GAC is an additive sensitivity; spent fate and plant residual tailwater treatment remain outside the numerical boundary."]},
        "evidence_pool/evidence_manifest.json": {"sources": evidence}, "oracle/l1_contracts.json": w.contracts,
        "oracle/oracle_solution.json": w.oracle, "oracle/negative_fixtures.json": self_test_fixtures(w),
        "submission_schema.json": read(ROOT / "capsule_v1/submission_schema.json"),
    }.items():
        dump(output / path, value)
    return w


def main():
    manifest = verify_snapshot()
    dest = HOME / "capsule_v1"
    with TemporaryDirectory(prefix=".build-", dir=HOME) as temporary:
        temp = Path(temporary)
        stage = temp / "capsule_v1"
        model = build(stage, manifest)
        old = temp / "previous"
        if dest.exists():
            dest.rename(old)
        try:
            stage.rename(dest)
        except OSError:
            if old.exists():
                old.rename(dest)
            raise
    audit = export(dest, HOME / "work_views")
    layers = {layer: sum(row["layer"] == layer for row in model.nodes.values())
              for layer in ("clean", "mismatch", "trap", "corrupt")}
    scenario = model.scenario
    print(f"Built {scenario['capsule_id']} from {len(manifest['files'])} frozen files. D0={layers}, "
          f"foreground={len(model.oracle['processes'])}, demand groups={len(scenario['f_star'])}, "
          f"functional demands={sum(map(len, scenario['f_star'].values()))}, slots={len(scenario['U'])}, "
          f"shared services={len(scenario['M_shared'])}, horizons={len(scenario['H_star'])}, "
          f"spoiler_hits={audit['spoiler_hits']}.")


if __name__ == "__main__":
    main()
