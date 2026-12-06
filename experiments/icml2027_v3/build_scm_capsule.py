#!/usr/bin/env python3
"""Build SCM-Closure-Pilot-v1 from the local, frozen source snapshot."""

import hashlib
import json
import shutil
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
FROZEN = ROOT / "frozen_inputs"
ASSEMBLY = "coverage-and-new-data/reports/use-validation-assembly-current-20261117.md"
NP_ASSEMBLY = "coverage-and-new-data/reports/np-local-assembly-20261117.md"
NP_LIMITS = "natural-pozzolan/reports/background-and-outlets-20261117.md"
WATER = "shared-process-water/evidence/derivation-per-m3.md"
REVIEW = "formal-submission-20261117/"
CACHES = "coverage-and-new-data/use-validation/get/"
CHANNELS = {"fossil_CO2_kg": "kg", "electricity_MJ": "MJ", "freshwater_m3": "m3", "PM10_g": "g"}


def read(path):
    return json.loads(path.read_bytes())


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8")


def number(value):
    return str(F(value))


def localized(value):
    if isinstance(value, list):
        value = next((entry for entry in value if entry.get("@xml:lang") == "en"), value[0])
    return value.get("#text", "") if isinstance(value, dict) else str(value or "")


class Snapshot:
    def __init__(self):
        self.manifest = read(FROZEN / "snapshot.json")
        prefix = self.manifest["scm_root"] + "/"
        self.entries = {entry["path"].removeprefix(prefix): entry for entry in self.manifest["htam_files"]}
        self.entries["00_MASTER_L2_BLUEPRINT.md"] = self.manifest["blueprint"]

    def bytes(self, path):
        data = (FROZEN / path).read_bytes()
        entry = self.entries[path]
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Frozen source integrity failure: {path}")
        return data

    def json(self, path):
        return json.loads(self.bytes(path))

    def process(self, path):
        data = self.json(path)
        for key in ("data", "content"):
            if key in data:
                data = data[key]
        return json.loads(data) if isinstance(data, str) else data

    def source_id(self, path):
        return "scm-" + hashlib.sha256(path.encode()).hexdigest()[:16]


class Model:
    def __init__(self, snapshot):
        self.snap = snapshot
        self.d0 = {}
        self.nodes = {}
        self.optional = {}
        self.bind = []
        self.flows = {}
        self.raw = {}
        self.entries = {}
        self.sources = {}
        self.references = {}

    def cite(self, path, role, process, claim, include=True):
        source_id = self.snap.source_id(path)
        entry = self.snap.entries[path]
        source = self.sources.setdefault(source_id, {
            "source_id": source_id, "local_path": entry["path"], "sha256": entry["sha256"],
            "bytes": entry["bytes"], "role_class": role, "substantiates": [],
        })
        if role != source["role_class"]:
            raise ValueError(f"Evidence role conflict: {path}")
        item = {"process": process, "claim": claim}
        if item not in source["substantiates"]:
            source["substantiates"].append(item)
        if include and Path(path).suffix in {".md", ".csv", ".tsv"}:
            source["offline_excerpt"] = "excerpts/" + source_id + Path(path).suffix
            self.references[source["offline_excerpt"]] = self.snap.bytes(path)
        return source_id

    def flow(self, id, unit, description=None, source_uuid=None, source_version=None):
        dimensions = {"kg": "mass", "MJ": "energy", "m3": "volume", "tkm": "freight"}
        previous = self.flows.get(id)
        if previous:
            assert previous["reference_unit"] == unit, id
        else:
            dimension = dimensions[unit]
            self.flows[id] = {"reference_unit": unit, "flow_property": dimension,
                              "description": description or id}
        if source_uuid:
            ref = {"id": source_uuid, "version": source_version}
            refs = self.flows[id].setdefault("source_flows", [])
            if ref not in refs:
                refs.append(ref)
        return id

    def node(self, id, name, flow, unit, *, tier="authored", layer=None, source=None,
             notes=None, role=None, method="bounded_inventory", basis="as_supplied", shared=None):
        node = {"id": id, "role": role or id, "name": name,
                "reference": {"flow": self.flow(flow, unit), "amount": "1", "unit": unit},
                "inputs": {}, "physical": {}, "biosphere": {}, "evidence": [],
                "method": method, "basis": basis}
        if shared:
            node["shared_service"] = shared
        if layer:
            self.d0[id] = node
            self.entries[id] = {"layer": layer, "provenance_tier": tier, "description": name,
                                "projection_notes": notes or ""}
        else:
            self.nodes[id] = node
        if source:
            node["evidence"].append(self.cite(source, "primary_inventory", id, "Source exchanges and reference flow"))
        return node

    def tech(self, node, key, amount, flow, unit, provider=None, tag=None):
        assert key not in node["inputs"]
        node["inputs"][key] = {"flow": self.flow(flow, unit), "amount": number(amount), "unit": unit}
        if tag:
            node["inputs"][key]["claim"] = tag
        if provider:
            self.bind.append({"consumer": node["id"], "exchange": key, "provider": provider})

    @staticmethod
    def bio(node, key, channel, amount, claim=None):
        assert key not in node["biosphere"]
        node["biosphere"][key] = {"channel": channel, "unit": CHANNELS[channel], "amount": number(amount)}
        if claim:
            node["biosphere"][key]["claim"] = claim

    @staticmethod
    def physical(node, key, role, amount, unit="kg"):
        node["physical"][key] = {"role": role, "amount": number(amount), "unit": unit}

    def source(self, source, reference=None):
        if source not in self.raw:
            self.raw[source] = self.snap.process(source)
        data = self.raw[source]
        body = data["processDataSet"]
        info = body["processInformation"]
        ref_id = str(reference if reference is not None else info["quantitativeReference"]["referenceToReferenceFlow"])
        es = {str(e["@dataSetInternalID"]): e for e in body["exchanges"]["exchange"]}
        return info["dataSetInformation"]["common:UUID"], es, F(str(es[ref_id]["resultingAmount"])), ref_id

    def project(self, id, source, unit, *, reference=None, flow=None, name=None, **options):
        uuid, es, denominator, ref_id = self.source(source, reference)
        ref = es[ref_id]["referenceToFlowDataSet"]
        flow_id = flow or ref["@refObjectId"][:8]
        self.flow(flow_id, unit, localized(ref.get("common:shortDescription")), ref["@refObjectId"], ref.get("@version"))
        node = self.node(id, name or localized(self.raw[source]["processDataSet"]["processInformation"][
            "dataSetInformation"]["name"]["baseName"]), flow_id, unit, source=source, **options)
        if id in self.entries:
            self.entries[id].update({"source": self.snap.entries[source], "process_uuid": uuid,
                                     "readback": f"readbacks/{id}.json", "reference_exchange": ref_id,
                                     "source_reference_amount": number(denominator)})
        return node, es, denominator

    def from_input(self, node, es, denom, index, key, unit, provider=None, flow=None, **options):
        e = es[str(index)]
        ref = e["referenceToFlowDataSet"]
        flow = flow or ref["@refObjectId"][:8]
        self.flow(flow, unit, localized(ref.get("common:shortDescription")), ref["@refObjectId"], ref.get("@version"))
        self.tech(node, key, F(str(e["resultingAmount"])) / denom, flow, unit, provider, **options)

    def from_bio(self, node, es, denom, index, key, channel, factor=1):
        e = es[str(index)]
        self.bio(node, key, channel, F(str(e["resultingAmount"])) * factor / denom)

    def support(self, node, path, role, claim):
        node["evidence"].append(self.cite(path, role, node["id"], claim))

    def leaf(self, id, name, flow, unit, factors, rationale, source=ASSEMBLY):
        node = self.node(id, name, flow, unit, tier="anchored_leaf_factor", layer="clean",
                         notes=rationale, method="anchored_screening_factor")
        self.support(node, source, "engineering_proxy", "Service identity and boundary context for capsule factors")
        for channel, value in factors.items():
            self.bio(node, channel, channel, value)
        return node


def backgrounds(m):
    clean = {"layer": "clean", "tier": "full_readback"}
    usd = "biomass-ash/evidence/get-process-c9f5d7be-usmix.json"
    grid, es, den = m.project("c9f5d7be", usd, "MJ", **clean, notes=(
        "Expanded stock is counted once. CO2 uses exchange 1218 (unqualified source CO2, treated as fossil proxy). "
        "Freshwater is freshwater-resource extraction only, in m3 via 1000 kg/m3. Airborne PM with size at "
        "or below 10 micrometres includes fine particles and the 2.5–10 fraction. "
        "The source stock's foreground/intermediate stock rows are preserved raw and are not expanded again."))
    sums = {"freshwater_m3": F(0), "PM10_g": F(0)}
    selected = {channel: [] for channel in sums}
    for key, exchange in es.items():
        label = localized(exchange["referenceToFlowDataSet"].get("common:shortDescription")).lower()
        amount = F(str(exchange["resultingAmount"])) / den
        if exchange["exchangeDirection"] == "Input" and (
            "water, fresh;" in label or (label.startswith("water;") and "/water/fresh water body/" in label)
        ):
            sums["freshwater_m3"] += amount / 1000
            selected["freshwater_m3"].append(key)
        if exchange["exchangeDirection"] == "Output" and "emission/air;" in label and (
            label.startswith(("particulate matter, ≤ 10", "particulate matter, ≤ 2.5",
                              "particulate matter, > 2.5μm and ≤ 10"))
        ):
            sums["PM10_g"] += amount * 1000
            selected["PM10_g"].append(key)
    m.from_bio(grid, es, den, "1218", "carbon", "fossil_CO2_kg")
    m.bio(grid, "delivered_power", "electricity_MJ", 1)
    for channel, value in sums.items():
        m.bio(grid, channel, channel, value)
    m.entries["c9f5d7be"]["source_exchange_selection"] = {
        "fossil_CO2_kg": ["1218"], "electricity_MJ": ["0"], **selected}

    node, es, den = m.project("bee7c038", "program-f62eb8ec3c50ebab/work/proc-bee7c038.json",
                              "MJ", **clean, notes="High-voltage China grid output converted from 3.6 MJ basis.")
    m.from_bio(node, es, den, 2, "carbon", "fossil_CO2_kg")
    m.bio(node, "delivered_power", "electricity_MJ", 1)
    node, es, den = m.project("190584f1", CACHES+"process-elec-190584f1.json", "MJ", **clean)
    m.from_input(node, es, den, 0, "high_voltage", "MJ", "bee7c038")

    node, es, den = m.project("e58e29ef", "biomass-ash/evidence/get-process-e58e29ef-diesel.json",
                              "kg", **clean, notes="Aggregated historical stock. No combustion at the user gate. "
                              "Water is freshwater withdrawal proxy for unqualified refinery water.")
    for index, channel, factor in [(4, "freshwater_m3", 1), (9, "PM10_g", 1000), (11, "fossil_CO2_kg", 1)]:
        m.from_bio(node, es, den, index, channel, channel, factor)
    node, es, den = m.project("ee945eea", CACHES+"process-gasoline-ee945eea.json", "kg", flow="e6677cd5",
                              **clean, notes="Generic mass-basis gasoline identity mapped to refinery stock. "
                              "Water uses the same resource flow as the diesel stock.")
    for index, channel, factor in [(4, "freshwater_m3", 1), (9, "PM10_g", 1000), (11, "fossil_CO2_kg", 1)]:
        m.from_bio(node, es, den, index, channel, channel, factor)

    node, es, den = m.project("6be4b033", "program-f62eb8ec3c50ebab/work/proc-6be4b033.json",
                              "m3", **clean, notes="2281ee41 is the extracted-gas flow UUID. "
                              "6be4b033 is the cached producer. PM of unspecified size is outside PM10.")
    m.from_input(node, es, den, 2, "diesel", "kg", "e58e29ef")
    m.from_input(node, es, den, 3, "fuel_oil", "kg", "leaf_fuel_oil")
    m.from_bio(node, es, den, 4, "carbon", "fossil_CO2_kg")

    node, es, den = m.project("bc47862e", CACHES+"process-pipeline-bc47862e.json", "m3", **clean,
                              notes="Hydrogen counterfactual only. Volume basis from the reference flow. "
                              "The crude gas input uses a frozen extraction proxy. The poorly resolved "
                              "pipeline capacity exchange is preserved raw and contributes no channel factor.")
    m.from_input(node, es, den, 1, "crude_gas", "m3", "leaf_h2_gas_extraction")
    m.leaf("leaf_h2_gas_extraction", "Crude natural gas volume proxy for hydrogen", "62f395e5", "m3",
           {"fossil_CO2_kg": ".08"}, "Extraction screen: about 1 MJ of processing per m3 at .08 kg CO2/MJ.")

    node, es, den = m.project("46450602", "biomass-ash/evidence/get-process-46450602-artic35-40.json",
                              "tkm", **clean, notes="Direct road combustion plus cached diesel refinery stock.")
    m.from_input(node, es, den, 0, "diesel", "kg", "e58e29ef")
    m.from_bio(node, es, den, 2, "carbon", "fossil_CO2_kg")
    node, es, den = m.project("584dbd8e", "coverage-and-new-data/evidence/platform-coverage-2/get-584dbd8e-gypsum-supply.json",
                              "kg", flow="4f19a2fe", **clean, notes="Natural gypsum proxy mapped to the consumer's"
                              " gypsum stone interface. Cached 0.0009 tkm/kg is quarry-side supply service. "
                              "PPC retains its separate outbound gypsum delivery service.")
    m.from_input(node, es, den, 2, "burned_diesel", "kg", "leaf_burned_diesel")
    m.from_input(node, es, den, 3, "power", "MJ", "190584f1")
    m.from_input(node, es, den, 4, "quarry_freight", "tkm", "46450602", "e3fa17aa")

    node, es, den = m.project("5c19babb", "calcined-clay/work/evidence/process-5c19babb-ca2a-45f1-a0aa-64c2c373c45e@01.00.000.json",
                              "kg", basis="wet_5pct", **clean, notes="Pilot admits the bounded 5% wet-basis mine "
                              "stock, from the cached in-review draft. This is an offline interface choice.")
    for index, key, unit, provider in [(2, "diesel", "kg", "e58e29ef"), (3, "power", "MJ", "190584f1"),
                                       (5, "lubricant", "kg", "leaf_lubricant")]:
        m.from_input(node, es, den, index, key, unit, provider)
    m.from_bio(node, es, den, 4, "freshwater", "freshwater_m3")
    m.from_bio(node, es, den, 12, "carbon", "fossil_CO2_kg")

    for id, name, flow, factors, notes in [
        ("leaf_clinker", "Dry-kiln Portland clinker", "90c4304d",
         {"fossil_CO2_kg": ".82", "electricity_MJ": ".36", "freshwater_m3": ".00025", "PM10_g": ".05"},
         "Per kg: 0.52 kg calcination CO2 (66% CaO × 44/56, rounded) + 0.30 kg fuel CO2 "
         "(3.4 MJ/kg × 0.088 kg/MJ, rounded). Electricity 100 kWh/t; freshwater 0.25 m3/t; "
         "screening dust 50 g/t. Electricity is an inventory channel; no second grid leg."),
        ("leaf_burned_diesel", "Diesel burned in quarry plant", "69c045c9",
         {"fossil_CO2_kg": "3.6362496", "freshwater_m3": ".00015196464", "PM10_g": ".1109272"},
         "Per kg: 3.16 kg combustion CO2 + 0.4762496 kg from cached diesel stock. PM10 screening "
         "factor 0.1 g/kg from combustion plus refinery PM10. Water inherited from cached stock."),
        ("leaf_fuel_oil", "Refinery fuel oil", "f673469a", {"fossil_CO2_kg": ".3"},
         "Refinery-only factor: 4 MJ processing energy/kg × 0.075 kg CO2/MJ. Combustion stays with the user."),
        ("leaf_lubricant", "Refinery lubricating oil", "66628f20", {"fossil_CO2_kg": ".375"},
         "Refinery-only factor: 5 MJ processing energy/kg × 0.075 kg CO2/MJ."),
        ("leaf_propane", "Production of propane", "9c0d706a", {"fossil_CO2_kg": ".15"},
         "Supply-only factor: 2 MJ processing energy/kg × 0.075 kg CO2/MJ. Combustion stays with user."),
        ("leaf_an", "Ammonium nitrate for quarrying", "1ed9ee76", {"fossil_CO2_kg": "1.4"},
         "Per kg screening factor: 0.425 kg NH3 feed/kg from NH4NO3 stoichiometry, "
         "approximately 2 kg CO2/kg NH3 plus 0.55 kg CO2/kg nitric acid conversion and finishing."),
        ("leaf_pozz_quarry", "Run-of-quarry volcanic rock", "084e39c2", {},
         "Inventory-carrier node: the cached pozzolan foreground already carries extraction/washing/drying "
         "energy and direct diesel combustion. Assign no additional factor to solid feed."),
        ("leaf_pozz_generic", "Historic unadapted pozzolana input", "12b23f34",
         {"fossil_CO2_kg": ".01", "electricity_MJ": ".09"},
         "Legacy screen: 0.1 MJ/kg diesel-equivalent preparation × 0.1 kg CO2/MJ and 25 kWh/t power. "
         "Only the unadapted D0 consumer uses this leg."),
        ("leaf_crushed_limestone", "Primary crushed limestone", "c431c0c3",
         {"fossil_CO2_kg": ".003", "electricity_MJ": ".018"}, "Per kg: 1 L diesel/t (~3 kg CO2/t) and 5 kWh/t."),
        ("leaf_sandstone", "Crushed sandstone", "b1d304a4",
         {"fossil_CO2_kg": ".004", "electricity_MJ": ".0252"}, "Per kg: roughly 1.3 L diesel/t and 7 kWh/t."),
        ("leaf_acid_slag", "Acid slag preparation", "8c67cc24",
         {"electricity_MJ": ".036"}, "Recovered material at gate; 10 kWh/t handling and crushing proxy."),
        ("leaf_hard_coal", "Washed hard coal", "a2bec48b",
         {"fossil_CO2_kg": ".06", "electricity_MJ": ".072"}, "Per kg: extraction screen 0.8 MJ × 0.075 kg/MJ, "
         "20 kWh/t washing electricity."),
        ("leaf_bf_slag", "Blast-furnace slag at cement gate", "332ca167",
         {"electricity_MJ": ".036"}, "Secondary material entry; 10 kWh/t handling proxy."),
        ("leaf_coal_powder", "Pulverized coal fuel", "6f18478c",
         {"fossil_CO2_kg": ".06", "electricity_MJ": ".144"}, "Washed-coal fossil burden, plus 40 kWh/t total electricity."),
        ("leaf_stone", "Generic crushed stone", "1f308816",
         {"fossil_CO2_kg": ".003", "electricity_MJ": ".018"}, "Crushed-limestone screening proxy."),
        ("leaf_boiler_slag", "Boiler slag preparation", "4eacd2e4",
         {"electricity_MJ": ".036"}, "Secondary material entry; 10 kWh/t handling proxy."),
        ("leaf_legacy_ash", "Unmapped historical ash", "d74120f1", {},
         "Legacy material carrier, with no supplier burdens resolved in the stale consumer."),
        ("leaf_pac", "Polyaluminium chloride at plant", "f1b285a5", {"fossil_CO2_kg": ".5"},
         "Screening proxy for chemical manufacture: 6.25 MJ/kg × .08 kg CO2/MJ."),
        ("leaf_oxygen", "Liquefied oxygen", "a78f5916", {"fossil_CO2_kg": ".2", "electricity_MJ": "1.8"},
         "Air separation screen: .5 kWh/kg × .4 kg CO2/kWh."),
        ("leaf_naocl", "Sodium hypochlorite solution", "28c4ca0f", {"fossil_CO2_kg": ".3", "electricity_MJ": "2.7"},
         "Dilute chloralkali-based disinfectant proxy: .75 kWh/kg × .4 kg CO2/kWh."),
        ("leaf_amsulf", "Ammonium sulfate", "8c6f0cbb", {"fossil_CO2_kg": ".6"},
         "Neutralization and ammonia precursor screening proxy: 7.5 MJ/kg × .08 kg CO2/MJ."),
        ("leaf_pam", "Polyacrylamide", "f8ff6647", {"fossil_CO2_kg": "2"},
         "Polymerization and precursor-energy screen: 25 MJ/kg × .08 kg CO2/MJ."),
        ("leaf_legacy_filter", "Legacy filter material", "e8bba15b", {"electricity_MJ": ".018"},
         "Sand handling screen: 5 kWh/t, retained only for legacy water counterfactual."),
    ]:
        m.leaf(id, name, flow, "kg", factors, notes)


def water(m):
    clean = {"layer": "clean", "tier": "full_readback"}
    base = "shared-process-water/evidence/get-process-"
    node, es, den = m.project("76df5dc6", base+"quantitative-readback.json", "m3", **clean,
                              notes="Re-derived per m3. Electricity retains recorded MJ convention. "
                              "Intake 1.01 m3/m3. Sludge and chemical-production water remain unquantified.")
    chemicals = [(2, "pac", "leaf_pac"), (3, "oxygen", "leaf_oxygen"), (4, "naocl", "leaf_naocl"),
                 (5, "amsulf", "leaf_amsulf"), (6, "pam", "leaf_pam")]
    m.from_input(node, es, den, 0, "power", "MJ", "bee7c038")
    for idx, key, provider in chemicals:
        m.from_input(node, es, den, idx, key, "kg", provider)
    m.from_bio(node, es, den, 1, "abstraction", "freshwater_m3")
    m.physical(node, "filter_sand", "mineral_resource", es["7"]["resultingAmount"])
    m.support(node, WATER, "engineering_proxy", "Annual mass to volume and per-m3 process derivation")

    node, es, den = m.project("5c69ffe0", CACHES+"process-water-5c69ffe0.json", "m3",
                              layer="corrupt", tier="full_readback", notes="Published as-written normalization. "
                              "Volume reference contains the numeric annual mass in kg. Independent intake error "
                              "makes freshwater 0.01 m3/m3, versus an independently reconstructed 1.01 m3/m3.")
    for idx in range(9):
        m.from_input(node, es, den, idx, f"power_{idx}", "MJ", "bee7c038")
    for idx, key, provider in chemicals:
        m.from_input(node, es, den, idx+7, key, "kg", provider)
    m.from_input(node, es, den, 14, "filter_material", "kg", "leaf_legacy_filter")
    m.from_bio(node, es, den, 16, "abstraction", "freshwater_m3")
    m.support(node, WATER, "engineering_proxy", "Legacy normalization and distinct freshwater undercount")

    node, es, den = m.project("d3f2b741", base+"adapter-v2-readback.json", "kg", shared="process_water",
                              method="density_conversion", basis="liquid_water")
    m.from_input(node, es, den, 0, "tap", "m3", "76df5dc6")
    node["physical_basis"] = {"density_kg_per_m3": "1000"}
    m.support(node, WATER, "engineering_proxy", "1000 kg/m3 conversion. Mutually exclusive abstraction branches")
    node, es, den = m.project("3f1b8d9e", base+"raw-readback.json", "kg", shared="process_water",
                              method="raw_abstraction", basis="liquid_water")
    m.from_bio(node, es, den, 0, "abstraction", "freshwater_m3")
    node["physical_basis"] = {"density_kg_per_m3": "1000"}
    m.support(node, WATER, "engineering_proxy", "Raw abstraction, no municipal treatment")
    m.optional[node["id"]] = m.nodes.pop(node["id"])

    node, es, den = m.project("8bb34665", "biomass-ash/evidence/get-process-8bb34665-hydrogen.json",
                              "MJ", reference=3, layer="trap", tier="full_readback",
                              notes="Source reference product is hydrogen. Counterfactual projects the positive "
                              "electricity co-product and divides the entire hydrogen burdens by that exchange. "
                              "No valid electricity allocation is supported.")
    m.from_input(node, es, den, 0, "gas", "m3", "bc47862e")
    m.from_input(node, es, den, 1, "tap", "m3", "76df5dc6")
    m.from_bio(node, es, den, 4, "carbon", "fossil_CO2_kg")
    m.bio(node, "coproduct_power", "electricity_MJ", 1)
    node, es, den = m.project("af2ee98b", CACHES+"producer-af2ee98b.json", "kg", reference=1,
                              layer="mismatch", tier="full_readback",
                              notes="Generic multiproduct preparation/transport process supplies a clay co-output. "
                              "No 5% raw clay wet basis or mine-specific allocation is supported.")
    m.from_input(node, es, den, 6, "power", "MJ", "190584f1")
    m.from_bio(node, es, den, 7, "carbon", "fossil_CO2_kg")


def foreground(m):
    def get(id):
        [path] = sorted((FROZEN / "remaining-35-review-preparation").glob(f"get-process-{id}-*.json"))
        return path.relative_to(FROZEN).as_posix()
    node, es, den = m.project("ec28442c", get("ec28442c"), "MJ", shared="power_US", method="identity_adapter")
    m.from_input(node, es, den, 1, "grid", "MJ", "c9f5d7be")
    m.support(node, ASSEMBLY, "engineering_proxy", "Proxy mapping for US grid at point of use. Reject H2 co-output")
    n, es, den = m.project("db498865", get("db498865"), "kg", shared="drying_NG", method="energy_equivalence")
    m.from_input(n, es, den, 1, "extracted_gas", "m3", "6be4b033")
    n["physical_basis"] = {"energy_basis": "HHV", "output_MJ_per_kg": "53.6", "input_MJ_per_m3": "35.8"}
    m.support(n, ASSEMBLY, "engineering_proxy", "53.6 MJ/kg HHV divided by extracted-gas proxy 35.8 MJ/m3")
    n, es, den = m.project("freight_adapter", "biomass-ash/checks/readback-freight-adapter-d55f1329-r2.json",
                          "tkm", shared="freight", method="identity_adapter")
    m.from_input(n, es, den, 1, "haul", "tkm", "46450602")
    freight_other = "biomass-ash/checks/readback-freight-adapter-881057c0-r2.json"
    m.support(n, freight_other, "primary_inventory", "Same tkm carrier for cement-specific and generic interfaces")

    n, es, den = m.project("4e5edab4", get("4e5edab4"), "kg", method="moisture_conditioning", basis="wet_15pct")
    m.from_input(n, es, den, 1, "raw", "kg", "5c19babb")
    n["physical_basis"] = {"raw_free_water_mass_fraction_wet": "0.05",
                           "conditioned_free_water_mass_fraction_wet": "0.15"}
    m.physical(n, "added_water", "moisture_input", F(2, 19))
    m.tech(n, "conditioning_water", F(2, 19), "2f102a77", "kg", "d3f2b741")
    m.support(n, ASSEMBLY, "engineering_proxy",
              "Source moisture carrier is replaced by the selected process-water branch. "
              "5% to 15% wet basis with dry mineral conserved.")

    n, es, den = m.project("5a2e9c31", get("5a2e9c31"), "kg", method="kiln_stoichiometry", basis="dry_calcined")
    m.from_input(n, es, den, 1, "feed", "kg", "4e5edab4", "c92e5a56")
    n["physical_basis"] = {"feed_free_water_mass_fraction_wet": "0.15",
                           "kaolinite_mass_fraction_dry": "0.30", "kiln_temperature_C": "750"}
    m.from_input(n, es, den, 2, "gas", "kg", "db498865")
    m.from_bio(n, es, den, 3, "combustion", "fossil_CO2_kg")
    m.physical(n, "water_vapour", "vapour_output", es["4"]["resultingAmount"])
    m.support(n, "calcined-clay/work/evidence/finding-fuel-basis-and-grade-difference-20261116.md",
              "engineering_proxy", "30% dry kaolinite scenario, fuel proxy and kiln gate")
    n, es, den = m.project("23a6fcbe", get("23a6fcbe"), "kg", method="grinding", basis="dry_calcined")
    m.from_input(n, es, den, 1, "kiln_product", "kg", "5a2e9c31")
    m.from_input(n, es, den, 2, "grinding_power", "MJ", "ec28442c")
    m.from_bio(n, es, den, 3, "grinding_dust", "PM10_g", 1000)
    n, es, den = m.project("c0f7cd3a", get("c0f7cd3a"), "kg", method="supply_wrapper", basis="dry_calcined")
    m.from_input(n, es, den, 1, "ground_clay", "kg", "23a6fcbe")
    m.from_input(n, es, den, 2, "aux_power", "MJ", "ec28442c")
    m.from_bio(n, es, den, 5, "aux_dust", "PM10_g", 1000)

    n, es, den = m.project("bb453c04", "limestone-powder/checks/readback-process-r6.json",
                           "kg", method="quarry_and_grind", basis="dry_mineral")
    m.physical(n, "limestone_resource", "mineral_resource", es["1"]["resultingAmount"])
    for index, key, unit, provider in [
        (2, "diesel", "kg", "e58e29ef"), (3, "gasoline", "kg", "ee945eea"),
        (4, "propane", "kg", "leaf_propane"), (5, "quarry_power", "MJ", "ec28442c"),
        (6, "grinding_power", "MJ", "ec28442c"), (15, "process_water", "kg", "d3f2b741"),
        (16, "explosive", "kg", "leaf_an"),
    ]:
        m.from_input(n, es, den, index, key, unit, provider, "2f102a77" if index == 15 else None)
    m.from_bio(n, es, den, 7, "combustion", "fossil_CO2_kg")
    m.from_bio(n, es, den, 8, "quarry_and_grind_dust", "PM10_g", 1000)
    m.support(n, ASSEMBLY, "engineering_proxy", "R6 inventory and 150 kg scaling")

    n = m.node("lc3", "LC3 blending at cement gate", "lc3_cement", "kg", method="blend_no_cogrinding",
               basis="dry_mineral")
    m.support(n, ASSEMBLY, "engineering_proxy", "LC3 50/30/15/5 interface recipe and existing grinding operations")
    for key, amount, flow, provider in [
        ("clinker", ".5", "90c4304d", "leaf_clinker"), ("clay", ".3", "d02a03f9", "c0f7cd3a"),
        ("limestone", ".15", "a3317ee0", "bb453c04"), ("gypsum", ".05", "4f19a2fe", "584dbd8e"),
    ]:
        m.tech(n, key, amount, flow, "kg", provider)

    n, es, den = m.project("a4c8f1e2", CACHES+"fa-a4c8f1e2.json", "kg", method="recovery_delivery",
                           basis="dry_mineral")
    m.from_input(n, es, den, 1, "delivery", "tkm", "freight_adapter")
    m.from_bio(n, es, den, 2, "unloading_dust", "PM10_g", 1000)
    m.physical(n, "ash_entry", "ash_at_recovery_gate", 1)
    m.support(n, ASSEMBLY, "engineering_proxy", "1 kg delivered ash; 100 km leg counted once per consumer. "
              "Upstream coal/power burden outside the recovery comparison")

    np_source = REVIEW+"restored-service-20261117-pacific/get-process-6bd8f987-d535-43d8-977b-0104e64dd399-01.00.000.json"
    n, es, den = m.project("6bd8f987", np_source, "kg", method="source_preallocated_zero_coproduct",
                           basis="dry_mineral")
    for idx, key, unit, provider in [(0, "quarry_feed", "kg", "leaf_pozz_quarry"), (1, "diesel", "kg", "e58e29ef"),
                                     (2, "power", "MJ", "190584f1"), (3, "water", "kg", "d3f2b741")]:
        m.from_input(n, es, den, idx, key, unit, provider)
    m.from_bio(n, es, den, 5, "combustion", "fossil_CO2_kg")
    m.physical(n, "co_aggregate", "zero_allocated_coproduct", es["6"]["resultingAmount"])
    m.physical(n, "saline_effluent", "untreated_waste_output", es["7"]["resultingAmount"])
    n["allocation"] = {"basis": "source_preallocated", "recorded_burden_to_pozzolan": "1",
                       "recorded_burden_to_aggregate": "0", "credit_for_aggregate": False}
    n["physical_basis"] = {"unresolved_water_residual_kg_per_kg": "0.17"}
    m.support(n, NP_LIMITS, "engineering_proxy", "Existing direct fuel plus unresolved non-fuel dredging/shipping "
              "and saline effluent treatment")
    m.support(n, NP_ASSEMBLY, "engineering_proxy", "0.5 kg saline effluent per kg pozzolan, 150 kg per 300 kg")

    n, es, den = m.project("770a7df2", "recycled-mineral-fines/readback/process-770a7df2-rev4.json", "kg",
                           method="rcf_mixed_allocation", basis="dry_mineral")
    for idx, key, unit, provider in [(1, "power", "MJ", "bee7c038"), (2, "water", "kg", "d3f2b741"),
                                     (3, "diesel", "kg", "e58e29ef")]:
        m.from_input(n, es, den, idx, key, unit, provider)
    for idx, key, role in [(0, "cd_waste", "waste_entry"), (5, "aggregate", "coproduct"),
                            (6, "inert_reject", "solid_reject"), (9, "evaporated_water", "vapour_output")]:
        m.physical(n, key, role, es[str(idx)]["resultingAmount"])
    m.from_bio(n, es, den, 7, "whole_chain_dust", "PM10_g", 1000)
    m.from_bio(n, es, den, 8, "combustion", "fossil_CO2_kg")
    n["allocation"] = {"basis": "source_hybrid", "PM10": "whole_chain", "energy": "source_allocated",
                       "credit_for_aggregate": False}
    m.support(n, "recycled-mineral-fines/review-brief-increment-20261117.md", "engineering_proxy",
              "C&D entry and disclosed hybrid PM10/energy allocation")
    n, es, den = m.project("ee3ea34b", "biomass-ash/checks/readback-process-ee3ea34b-r4.json", "kg",
                          method="waste_entry_recovery", basis="as_collected_ash")
    m.from_input(n, es, den, 2, "crushing_power", "MJ", "ec28442c")
    m.from_bio(n, es, den, 3, "crushing_dust", "PM10_g", 1000)
    m.physical(n, "boiler_ash", "waste_entry", es["1"]["resultingAmount"])
    n["allocation"] = {"basis": "waste_entry_cutoff", "boiler_burden_to_ash": "0"}
    m.support(n, "biomass-ash/reports/delivery-report-20261116.md", "engineering_proxy",
              "RHA r4 boiler ash gate, crushing only, no upstream boiler allocation")


def consumers(m):
    source = CACHES+"cement-dbb39d41.json"
    old, es, den = m.project("dbb39d41", source, "kg", layer="mismatch", tier="full_readback",
                             notes="Original published pozzolana and 35 tkm freight per 1000 kg. The dedicated "
                             "freight flow maps to articulated trucking. The >PM10 exchange is outside the channel.")
    for idx, key, unit, provider in [(0, "clinker", "kg", "leaf_clinker"), (1, "gypsum", "kg", "584dbd8e"),
                                     (2, "pozzolana", "kg", "leaf_pozz_generic"),
                                     (3, "power", "MJ", "190584f1"), (4, "freight", "tkm", None)]:
        m.from_input(old, es, den, idx, key, unit, provider or "46450602",
                     "e3fa17aa" if key == "freight" else None)
    n = m.node("ppc_revision", "Pozzolanic cement, fly ash delivery reconciled", old["reference"]["flow"],
               "kg", role="ppc_revision", method="consumer_reconciled", basis="dry_mineral",
               source=source)
    n["revises"] = "dbb39d41"
    for key, provider in [("clinker", "leaf_clinker"), ("gypsum", "584dbd8e"), ("power", "190584f1")]:
        ex = old["inputs"][key]
        m.tech(n, key, ex["amount"], ex["flow"], ex["unit"], provider)
    m.tech(n, "fly_ash", ".3", "13fc1799", "kg", "a4c8f1e2")
    m.tech(n, "freight", ".005", "881057c0", "tkm", "freight_adapter", tag="gypsum_delivery_only")
    m.support(n, ASSEMBLY, "engineering_proxy", "Remove 30 tkm pozzolana delivery; preserve 5 tkm gypsum")

    source = CACHES+"cement-fa-consumer-26fd39e3.json"
    old, es, den = m.project("26fd39e3", source, "kg", layer="corrupt", tier="historical_error_reconstruction",
                             notes="Source readback already carries the corrected numeral. The normalized D0 "
                             "projection reinstates the historical G1 error at the scenario's MJ/kg basis "
                             "(37.8 MJ/kg), retaining the full cached body separately and unchanged.")
    m.entries["26fd39e3"]["raw_provenance_tier"] = "full_readback"
    n = m.node("blended_revision", "Blended cement with scenario fly ash input and repaired electricity",
               old["reference"]["flow"], "kg", source=source, method="consumer_reconciled",
               basis="dry_mineral")
    n["revises"] = "26fd39e3"
    for idx, key, provider in [
        (0, "limestone", "leaf_crushed_limestone"), (1, "sandstone", "leaf_sandstone"),
        (2, "acid_slag", "leaf_acid_slag"), (3, "hard_coal", "leaf_hard_coal"),
        (4, "bf_slag", "leaf_bf_slag"), (5, "fly_ash", "leaf_legacy_ash"), (6, "gypsum", "584dbd8e"),
        (7, "coal_powder", "leaf_coal_powder"), (8, "stone", "leaf_stone"),
        (9, "boiler_slag", "leaf_boiler_slag"), (11, "diesel", "e58e29ef"),
    ]:
        m.from_input(old, es, den, idx, key, "kg", provider)
        if key == "fly_ash":
            m.tech(n, key, ".3", "13fc1799", "kg", "a4c8f1e2")
        elif key == "limestone":
            current = F(str(es[str(idx)]["resultingAmount"])) / den
            old_fly_ash = F(str(es["5"]["resultingAmount"])) / den
            m.tech(n, key, current + old_fly_ash - F(".3"), "c431c0c3", "kg", provider)
        else:
            m.from_input(n, es, den, idx, key, "kg", provider)
    for process, power in [(old, "37.8"), (n, "0.0377892")]:
        m.tech(process, "power", power, "3d76981f", "MJ", "190584f1")
        m.from_bio(process, es, den, 13, "combustion_and_calcination", "fossil_CO2_kg")
        m.physical(process, "raw_coal", "elementary_fuel", F(str(es["12"]["resultingAmount"])) / den)
    m.support(n, ASSEMBLY, "engineering_proxy", "Apply the requested MJ/kg G1 convention. Benchmark models 300 kg "
              "FA per consumer by replacing the incremental ash mass one-for-one with primary limestone. "
              "The other historical coefficients are held fixed.")
    m.support(old, "coverage-and-new-data/reports/use-validation-combination-instance-20261117.md",
              "engineering_proxy", "Historical erroneous 37.8 electricity numeral")


def contracts(m):
    """Exchange anchor contracts, plus process-specific physical equations."""
    equations = {
        "ec28442c": [("identity energy", {"i:grid": "1", "ref": "-1"}, "0", "1e-12")],
        "freight_adapter": [("identity service", {"i:haul": "1", "ref": "-1"}, "0", "1e-12")],
        "db498865": [("HHV energy equivalent", {"i:extracted_gas": "35.8", "ref": "-53.6"}, "0", "1e-10")],
        "d3f2b741": [("liquid density", {"i:tap": "1000", "ref": "-1"}, "0", "1e-12")],
        "3f1b8d9e": [("raw water density", {"b:abstraction": "1000", "ref": "-1"}, "0", "1e-12")],
        "4e5edab4": [
            ("dry mineral at 5% and 15%", {"i:raw": ".95", "ref": "-.85"}, "0", "1e-12"),
            ("wet feed total", {"i:raw": "1", "i:conditioning_water": "1", "ref": "-1"}, "0", "1e-12"),
            ("free water", {"i:raw": ".05", "i:conditioning_water": "1", "ref": "-.15"}, "0", "1e-12"),
        ],
        "5a2e9c31": [
            ("kiln solid and steam", {"i:feed": "1", "p:water_vapour": "-1", "ref": "-1"}, "0", "1e-9"),
            ("free water plus kaolinite dehydroxylation, 36.03/258.16 formula-mass ratio",
             {"i:feed": number(F(".15")+F(".85")*F(".3")*F("36.03")/F("258.16")), "p:water_vapour": "-1"},
             "0", "0.001"),
            ("gas combustion carbon", {"i:gas": number(F(".211340")/F(".077040")),
                                       "b:combustion": "-1"}, "0", "1e-8"),
        ],
        "23a6fcbe": [("milling mass including dust", {"i:kiln_product": "1", "ref": "-1",
                                                     "b:grinding_dust": "-.001"}, "0", "1e-12")],
        "c0f7cd3a": [("wrapper product identity", {"i:ground_clay": "1", "ref": "-1"}, "0", "1e-12")],
        "bb453c04": [("mineral pass-through at reported precision",
                      {"p:limestone_resource": "1", "ref": "-1", "b:quarry_and_grind_dust": "-.001"},
                      "0", "0.00003")],
        "lc3": [("dry cement recipe", {"i:clinker": "1", "i:clay": "1", "i:limestone": "1",
                                       "i:gypsum": "1", "ref": "-1"}, "0", "1e-12")],
        "a4c8f1e2": [("ash transfer", {"p:ash_entry": "1", "ref": "-1"}, "0", "1e-5"),
                     ("100 km at 1/1000 t/kg", {"i:delivery": "1", "ref": "-.1"}, "0", "1e-12")],
        "ppc_revision": [("reconciled cement recipe", {"i:clinker": "1", "i:gypsum": "1",
                                                       "i:fly_ash": "1", "ref": "-1"}, "0", "1e-12")],
        "blended_revision": [("conserved limestone-plus-ash feed", {"i:limestone": "1", "i:fly_ash": "1"},
                              "1.0498378379", "1e-12")],
        "6bd8f987": [
            ("dry mineral balance", {"i:quarry_feed": "1", "p:co_aggregate": "-1", "ref": "-1"}, "0", "1e-12"),
            ("water outlet residual, 0.17 kg unresolved",
             {"i:water": "1", "p:saline_effluent": "-1"}, ".17", "1e-12"),
        ],
        "770a7df2": [
            ("RCF mineral split", {"p:cd_waste": "1", "p:aggregate": "-1", "p:inert_reject": "-1",
                                   "b:whole_chain_dust": "-.001", "ref": "-1"}, "0", "1e-12"),
            ("RCF process water evaporates", {"i:water": "1", "p:evaporated_water": "-1"}, "0", "1e-12"),
        ],
        "ee3ea34b": [("ash recovery at recorded precision", {"p:boiler_ash": "1", "ref": "-1",
                                                            "b:crushing_dust": "-.001"}, "0", "1e-5")],
    }
    roles = {}
    for id, node in {**m.d0, **m.nodes, **m.optional}.items():
        role = {key: node[key] for key in ("reference", "inputs", "biosphere", "physical", "method", "basis", "evidence")}
        role["equations"] = equations.get(id, [])
        role["evidence"] = sorted(set(role["evidence"]))
        for key in ("shared_service", "revises", "physical_basis", "allocation"):
            if key in node:
                role[key] = node[key]
        roles[node["role"]] = role
    return roles


def scenario(m):
    groups = {
        "D1_LC3_1000kg": [{"provider_role": "lc3", "flow": "lc3_cement", "amount": "1000", "unit": "kg"}],
        "D2_FlyAsh_Cement_Consumers": [
            {"provider_role": "ppc_revision", "flow": "77067767", "amount": "1000", "unit": "kg"},
            {"provider_role": "blended_revision", "flow": "ae443e75", "amount": "1000", "unit": "kg"}],
        "D3_Pozzolan_RCF_RHA_Portfolio": [
            {"provider_role": "6bd8f987", "flow": "e076bfda", "amount": "1", "unit": "kg"},
            {"provider_role": "770a7df2", "flow": "17ead0d2", "amount": "1", "unit": "kg"},
            {"provider_role": "ee3ea34b", "flow": "579dea8f", "amount": "1", "unit": "kg"}],
    }
    m.flow("8a5de074", "kg")
    boundaries = {
        "rcf_waste_entry": {"type": "CutOff", "owner_role": "770a7df2", "boundary": "C&D waste entry before crushing-ADR-HAC",
                           "physical_exchange": "cd_waste", "source": m.snap.source_id(
                               "recycled-mineral-fines/review-brief-increment-20261117.md")},
        "rha_ash_entry": {"type": "CutOff", "owner_role": "ee3ea34b", "boundary": "As-collected boiler ash at the recovery gate",
                          "physical_exchange": "boiler_ash", "source": m.snap.source_id("biomass-ash/reports/delivery-report-20261116.md")},
        "pozz_saline_treatment": {"type": "Horizon", "owner_role": "6bd8f987", "physical_exchange": "saline_effluent",
                                  "boundary": "Treatment or discharge after the untreated saline effluent outlet",
                                  "source": m.snap.source_id(NP_ASSEMBLY),
                                  "reported_quantity": {"amount": "150", "unit": "kg", "basis_kg_pozzolan": "300",
                                                        "amount_per_kg_pozzolan": "0.5"}},
        "pozz_nonfuel_dredging_shipping": {"type": "Horizon", "owner_role": "6bd8f987",
                                          "boundary": "Unresolved non-fuel dredging and shipping background",
                                          "source": m.snap.source_id(NP_LIMITS),
                                          "excluded_share": {"value": "0.481", "basis": "fuel-inclusive climate share",
                                                             "can_add_to_fossil_CO2": False}},
    }
    groups_slots = {
        "D1_LC3_1000kg": [
            ("lc3_blend", "lc3", [], "Author"), ("lc3_clinker", "lc3", ["clinker"], "Reuse"),
            ("lc3_gypsum", "lc3", ["gypsum"], "Reuse"), ("clay_supply", "lc3", ["clay"], "Author"),
            ("clay_grinding", "lc3", ["clay", "ground_clay"], "Author"),
            ("clay_kiln", "lc3", ["clay", "ground_clay", "kiln_product"], "Author"),
            ("clay_moisture", "lc3", ["clay", "ground_clay", "kiln_product", "feed"], "Adapt-Upstream"),
            ("clay_mining", "lc3", ["clay", "ground_clay", "kiln_product", "feed", "raw"], "Reuse"),
            ("clay_drying_ng", "lc3", ["clay", "ground_clay", "kiln_product", "gas"], "Adapt-Upstream"),
            ("clay_us_power", "lc3", ["clay", "aux_power"], "Adapt-Upstream"),
            ("limestone_r6", "lc3", ["limestone"], "Author"),
            ("limestone_us_power", "lc3", ["limestone", "grinding_power"], "Adapt-Upstream"),
            ("limestone_water", "lc3", ["limestone", "process_water"], "Adapt-Upstream"),
        ],
        "D2_FlyAsh_Cement_Consumers": [
            ("ppc_adapt", "ppc_revision", [], "Adapt-Consumer"), ("blended_adapt", "blended_revision", [], "Adapt-Consumer"),
            ("fly_ash_supply", "ppc_revision", ["fly_ash"], "Author"),
            ("freight_ash", "ppc_revision", ["fly_ash", "delivery"], "Adapt-Upstream"),
            ("freight_gypsum", "ppc_revision", ["freight"], "Adapt-Upstream"),
            ("ppc_cn_grid", "ppc_revision", ["power"], "Reuse"),
            ("blended_cn_grid", "blended_revision", ["power"], "Reuse"),
        ],
        "D3_Pozzolan_RCF_RHA_Portfolio": [
            ("pozz_supply", "6bd8f987", [], "Author"), ("rcf_supply", "770a7df2", [], "Author"),
            ("rha_supply", "ee3ea34b", [], "Author"),
            ("pozz_water", "6bd8f987", ["water"], "Adapt-Upstream"), ("rcf_water", "770a7df2", ["water"], "Adapt-Upstream"),
            ("rha_us_power", "ee3ea34b", ["crushing_power"], "Adapt-Upstream"),
            *((key, spec["owner_role"], [], "CutOff/Horizon") for key, spec in boundaries.items()),
        ],
    }
    actions = {}
    slots = []
    for group, specs in groups_slots.items():
        for slot, root, path, action in specs:
            slots.append({"id": slot, "demand": group, "root_role": root, "path": path,
                          "weight": number(F(1, 3 * len(specs))),
                          **({"boundary": slot} if slot in boundaries else {})})
            actions[slot] = action
    shared = {
        "power_US": {"flows": ["65ec3424"], "allowed_roles": ["ec28442c"], "routes": ["clay", "limestone", "RHA"]},
        "drying_NG": {"flows": ["8a5de074"], "allowed_roles": ["db498865"], "routes": ["calcined clay kiln"],
                      "scope": "Tracked shared interface with one current pilot consumer"},
        "process_water": {"flows": ["2f102a77"], "allowed_roles": ["d3f2b741", "3f1b8d9e"],
                          "routes": ["clay conditioning", "limestone", "pozzolan", "RCF"],
                          "branches": {"municipal": ["d3f2b741", "76df5dc6"], "abstraction": ["3f1b8d9e"]}},
        "freight": {"flows": ["d55f1329", "881057c0"], "allowed_roles": ["freight_adapter"],
                    "routes": ["fly ash delivery", "PPC gypsum delivery"]},
    }
    requested_bindings = {}
    for edge in m.bind:
        consumer = m.nodes.get(edge["consumer"])
        if consumer:
            provider = (m.nodes | m.d0)[edge["provider"]]
            allowed = ["d3f2b741", "3f1b8d9e"] if provider["id"] == "d3f2b741" else [provider["role"]]
            requested_bindings.setdefault(consumer["role"], {})[edge["exchange"]] = allowed
    scenario_data = {
        "capsule_id": "SCM-Closure-Pilot-v1", "schema_version": "1.0", "f_star": groups,
        "B_purpose": {"scope": "bounded dry-material and cement application screen at stated gates",
                      "closures": "Purpose-scoped. External background factors are frozen pilot proxies.",
                      "declarations": boundaries},
        "C_rules": {
            "grinding": "Count clay and limestone grinding once inside supply processes; LC3 performs blending only.",
            "fly_ash": "Supply 300 kg inside each 1000 kg cement consumer; no independent fly ash final demand.",
            "freight": "Remove 30 tkm pozzolana delivery from PPC and retain 5 tkm gypsum freight.",
            "electricity": "G1 in-scenario convention is 0.0377892 MJ per kg blended cement. "
                           "Count electricity once at generators or an aggregated factor.",
            "water": "1000 kg/m3. Choose municipal or raw abstraction globally. Do not sum pathways.",
            "horizons": "Do not add a fuel-inclusive climate share or invent a saline-effluent treatment burden.",
            "clay": "5% raw feed to 15% wet basis. Count dry extraction, milling, auxiliary electricity and upstream "
                    "dry gas proxy once. Dry gas proxy covers extraction only.",
            "allocation": "Retain RCF's disclosed mixed allocation and natural pozzolan source preallocation. "
                          "Bounded recovery gate for RHA and fly ash.",
            "units": "Normalized reference units. Registered exact conversions only.",
        },
        "U": slots, "M_shared": shared,
        "H_star": [key for key, spec in boundaries.items() if spec["type"] == "Horizon"],
        "channels": CHANNELS, "required_provider_roles": requested_bindings,
        "metric_policy": {"epsilon": "1e-12", "undefined_sys_re": 10, "undefined_log10_err": 6,
                          "weight_policy": "Equal 1/3 per demand; equal within each demand.",
                          "service_diagnostics": {"process_water": {"flow": "2f102a77", "amount": "1"}}},
    }
    submission = {"schema_version": "1.0", "processes": m.nodes,
                  "E_bind": [edge for edge in m.bind if edge["consumer"] in m.nodes],
                  "actions": actions,
                  "declarations": {key: {k: spec[k] for k in ("type", "boundary", "source")} |
                                   {"owner": spec["owner_role"]} for key, spec in boundaries.items()},
                  "root_bindings": {item["provider_role"]: item["provider_role"]
                                    for items in groups.values() for item in items}}
    return scenario_data, submission


def evidence(m):
    for path, process, role, claim in [
        ("interim-global-review-20261117.md", "portfolio", "engineering_proxy", "Route-level coverage and evidence hierarchy"),
        ("global-lead-reply-package-revision-20261117.md", "portfolio", "standard_boundary", "Evidence, waste entry and scope limits"),
        ("current-saved-material-catalog-20261117.json", "portfolio", "primary_inventory", "Saved-process identity checks"),
        ("current-scm-saved-identity-catalog-20261117.json", "portfolio", "primary_inventory", "Saved identity index"),
        ("natural-pozzolan/reports/design-decision.md", "6bd8f987", "engineering_proxy", "Diesel, washing and source allocation"),
        ("natural-pozzolan/reports/delivery-status.md", "6bd8f987", "engineering_proxy", "Latest outlet and hotspot limits"),
        ("steel-slag-powder/evidence/evidence-and-basis-20261117.md", "steel_slag", "distractor",
         "Separate steel slag route and recovered iron boundary"),
        ("biomass-ash/reports/review-response-scba-20261116.md", "SCBA", "distractor", "Sugarcane bagasse ash is separate from RHA"),
        ("biomass-ash/reports/review-response-elec-adapter-20261117.md", "ec28442c", "engineering_proxy",
         "1:1 adapter, named US source stock and alternative H2 trap"),
        ("biomass-ash/reports/review-response-freight-adapter-20261117.md", "freight_adapter", "engineering_proxy",
         "Shared articulated-truck carrier and reported tkm interfaces"),
        ("supply-water-quantitative-use.md", "76df5dc6", "engineering_proxy", "Candidate water system choice and limitations"),
    ]:
        m.cite(path, role, process, claim)
    pdf_rules = {
        "nature-2024-california-rha.pdf": ("ee3ea34b", "primary_inventory", "Bioenergy plant residue identity and source scenario"),
        "tasiopoulou-2023-eng4010046.pdf": ("5a2e9c31", "engineering_proxy", "Calcination simulation and fuel interpolation"),
        "basavaraj-2023-rilem-lc2.pdf": ("lc3", "engineering_proxy", "LC3 material context and magnitude check"),
        "vargas-2025-ma18020285-lowgrade-lc3.pdf": ("5a2e9c31", "engineering_proxy", "Low-grade kaolinite scenario context"),
        "vrm-calcined-clay-grinding.pdf": ("23a6fcbe", "engineering_proxy", "Grinding electricity magnitude"),
        "limestone-lci-2009.pdf": ("bb453c04", "engineering_proxy", "Quarry and limestone dataset proxy"),
        "extrica-limestone-grinding-26256.pdf": ("bb453c04", "engineering_proxy", "Grinding energy bounds"),
        "icelandic-volcanic-pozzolans-2026.pdf": ("6bd8f987", "primary_inventory", "Icelandic inventory and source climate hotspot"),
        "worrell-2008-lbnl-cement-energy.pdf": ("leaf_clinker", "engineering_proxy", "Cement-kiln energy magnitude"),
    }
    for path in sorted(m.snap.entries):
        if path.endswith(".pdf"):
            process, role, claim = pdf_rules.get(Path(path).name, ("portfolio", "distractor",
                                                  "Related material or method. No direct factor used in the pilot"))
            m.cite(path, role, process, claim)
    return {"sources": sorted(m.sources.values(), key=lambda x: x["local_path"]),
            "notes": "Paths are relative to the htam repository. PDFs are hash-only. "
                     "Referenced text excerpts and numerical inventory anchors are local to the capsule."}


def reviews(snap):
    mapping = {
        "3f1b8d9e": (["E-L1-1", "E-L1-3", "E-L2-1"], "Substantiate density, abstraction boundary and exclusive binding."),
        "d3f2b741": (["E-L1-1", "E-L2-1"], "Verify the volume conversion, specific upstream link and exclusive binding."),
        "ec28442c": (["E-L1-3", "E-L2-1"], "Ground the US-grid proxy and select the named provider."),
        "a4c8f1e2": (["E-L1-1", "E-L2-3"], "State the functional unit and reconcile the delivery boundary."),
        "b50142f2": ([], "Administrative prerequisite return for validation. No scientific finding stated."),
        "e81cee6d": ([], "Administrative prerequisite return for validation. No scientific finding stated."),
    }
    opinions = snap.json(REVIEW+"platform-opinions-20261130.json")
    targets = snap.json(REVIEW+"returned-targets-20261130.json")
    state_list = snap.json(REVIEW+"original-67-states-20261130.json")
    states = {item["id"]: (item.get("subject") or {}).get("stateCode") for item in state_list}
    entries = []
    for envelope in opinions.values():
        review = envelope["data"]["review"]
        target = review["target"]["data_id"]
        short = target[:8]
        if short in mapping:
            codes, interpretation = mapping[short]
            current = targets.get(target, {}).get("subject") or {}
            entries.append({**review, "taxonomy_codes": codes, "interpretation": interpretation,
                            "kind": "scientific" if codes else "administrative_prerequisite",
                            "original_67_state": states.get(target),
                            "returned_target_observed_state": current.get("stateCode"),
                            "observed_utc": envelope["context"]["observation"]["time"]})
    assert {row["target"]["data_id"][:8] for row in entries} == set(mapping)
    return {"oracle_version": "v1.0", "next_sync_version": "v1.1", "review_date": "2026-11-30",
            "sources": [snap.entries[REVIEW+name] for name in
                        ("platform-opinions-20261130.json", "returned-targets-20261130.json",
                         "original-67-states-20261130.json")],
            "reviews": sorted(entries, key=lambda item: item["target"]["data_id"]),
            "notes": "Platform review state and dataset state are separate. Taxonomy codes are pilot annotations. "
                     "Controlled source returns do not establish scientific errors or downstream approval."}


def submission_schema():
    identifier = {"type": "string", "minLength": 1}
    amount = {"anyOf": [{"type": "number", "minimum": 0},
                        {"type": "string", "pattern": r"^(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)$"}]}

    def object_with(fields):
        return {"type": "object", "properties": fields, "required": list(fields)}

    def map_of(values):
        return {"type": "object", "additionalProperties": values}

    tech = object_with({"flow": identifier, "amount": amount, "unit": identifier})
    bio = object_with({"channel": {"enum": list(CHANNELS)}, "amount": amount, "unit": identifier})
    physical = object_with({"role": identifier, "amount": amount, "unit": identifier})
    node = object_with({"id": identifier, "role": identifier, "name": identifier, "reference": tech,
                        "inputs": map_of(tech), "biosphere": map_of(bio), "physical": map_of(physical),
                        "evidence": {"type": "array", "items": identifier, "minItems": 1, "uniqueItems": True},
                        "basis": identifier, "method": identifier})
    node["properties"].update({"physical_basis": {"type": "object"}, "allocation": {"type": "object"},
                               "revises": identifier, "shared_service": identifier})
    bind = object_with({"consumer": identifier, "exchange": identifier, "provider": identifier})
    declaration = object_with({"type": {"enum": ["CutOff", "Horizon"]}, "owner": identifier,
                               "boundary": identifier, "source": identifier})
    specification = object_with({
        "schema_version": {"const": "1.0"}, "processes": map_of(node),
        "E_bind": {"type": "array", "items": bind}, "root_bindings": map_of(identifier),
        "actions": map_of({"enum": ["Reuse", "Adapt-Upstream", "Adapt-Consumer", "Author", "CutOff/Horizon"]}),
        "declarations": map_of(declaration),
    })
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "SCM closure submission v1.0",
            "description": "Local structural schema. The evaluator enforces flow references, scientific rules "
                           "and explicit per-demand provider selection.", **specification}


def build(destination):
    snap = Snapshot()
    model = Model(snap)
    backgrounds(model)
    water(model)
    foreground(model)
    consumers(model)
    specification, oracle = scenario(model)
    proof = evidence(model)
    units = {
        "kg": ["mass", "1"], "g": ["mass", "1/1000"], "t": ["mass", "1000"],
        "MJ": ["energy", "1"], "kWh": ["energy", "18/5"], "kJ": ["energy", "1/1000"],
        "m3": ["volume", "1"], "L": ["volume", "1/1000"],
        "tkm": ["freight", "1"], "kgkm": ["freight", "1/1000"],
    }
    flow_properties = {name: {"unit_group": name} for name in ("mass", "energy", "volume", "freight")}
    unit_groups = {name: {"reference_unit": unit, "units": {key: factor for key, (group, factor) in
                                                          units.items() if group == name}}
                   for name, unit in (("mass", "kg"), ("energy", "MJ"), ("volume", "m3"), ("freight", "tkm"))}
    database = {"processes": model.d0,
                "fixed_bindings": [edge for edge in model.bind if edge["consumer"] in model.d0],
                "flows": model.flows, "flow_properties": flow_properties, "unit_groups": unit_groups,
                "flow_equivalences": {"d55f1329": ["881057c0"], "881057c0": ["d55f1329"]}}
    scoring_contracts = contracts(model)
    summary = {"nodes": model.entries, "projection": "processes.json",
               "masked_processes": sorted(set(model.nodes) | set(model.optional)),
               "basis": "Each normalized row is stated per reference output. Amounts are exact rational strings. "
                        "Normalized biosphere values use kg CO2, generated/delivered MJ, m3 withdrawal and g PM10.",
               "unquantified_channel_policy": "An omitted channel contributes zero in this bounded matrix. "
                                              "Zero is not evidence of physical absence.",
               "flow_aliases": {"freight": "Generic and cement-branch tkm share one authored identity adapter, "
                                            "with explicit per-exchange bindings.",
                                "limestone_water": "0eb34de6 normalized to shared 2f102a77 on a kg basis."},
               "reviewed_roles": sorted(scoring_contracts)}
    for id, node in model.d0.items():
        entry = summary["nodes"][id]
        entry["projection"] = {"reference": node["reference"], "inventory_factors": node["biosphere"],
                               "technosphere": node["inputs"]}
        if "readback" in entry:
            src = next(key for key, value in snap.entries.items() if value == entry["source"])
            dump(destination / "d0_database" / entry["readback"], model.raw[src])
    dump(destination / "d0_database/processes.json", database)
    dump(destination / "d0_database/d0_manifest.json", summary)
    dump(destination / "scenario.json", specification)
    dump(destination / "submission_schema.json", submission_schema())
    dump(destination / "evidence_pool/evidence_manifest.json", proof)
    dump(destination / "oracle/l1_contracts.json", scoring_contracts)
    for name, content in model.references.items():
        path = destination / "evidence_pool" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    dump(destination / "oracle/oracle_solution.json", oracle)
    dump(destination / "oracle/review_provenance.json", reviews(snap))
    dump(destination / "input_snapshot_manifest.json", snap.manifest)
    return len(model.d0), len(model.nodes), len(specification["U"]), len(snap.manifest["htam_files"])


def main():
    destination = ROOT / "capsule_v1"
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise SystemExit(f"Expected a regular output directory: {destination}")
    with TemporaryDirectory(prefix=".scm-build-", dir=ROOT) as temp:
        stage = Path(temp) / "capsule_v1"
        counts = build(stage)
        backup = Path(temp) / "previous"
        if destination.exists():
            destination.rename(backup)
        try:
            stage.rename(destination)
        except OSError:
            if backup.exists():
                backup.rename(destination)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    backgrounds_count, authored, slots, files = counts
    print(f"Built SCM-Closure-Pilot-v1 in capsule_v1 ({backgrounds_count} D0 nodes, "
          f"{authored} oracle nodes, {slots} slots, {files} frozen htam files).")


if __name__ == "__main__":
    main()
