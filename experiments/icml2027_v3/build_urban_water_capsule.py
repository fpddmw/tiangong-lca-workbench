from build_expansion_capsule import inventory, F


def build():
    w = inventory(
        "c5_urban_water",
        "C5_Urban_Water",
        "Compare a billed-water delivery and a linked supply/use/collection/treatment service. Use the stated benchmark return fraction and electricity screening price. Unmetered material and energy streams require explicit boundaries.",
    )
    src = w.evidence(
        "supply-study.md",
        "Water and wastewater operating tables",
        """2025 three-plant raw/finished annual volumes: 125753200 / 115698400 m3. Each billed m3 requires 1.15530 m3 at plant gate. The billed-to-output gap includes non-leakage components; disclosed physical leakage is 5.35%.
At 0.70 currency/kWh, raw intake, production and pipe-network energy per billed m3 are 0.45724, 1.23724 and 0.16743 MJ. Biotreatment lines in the independent 2024 case used 0.37869 kWh per m3 including all six plant stages. Sludge organic-matter partition and recovered methane are unavailable.
Phase IV reported 1728 tonnes of 20% acetate solution and 3650 tonnes of 10% hypochlorite in a year. Some chemical purchases span multiple units. End use of carbonized solids lacks matched receipts.""",
    )
    bj = w.evidence(
        "recovery-study.md",
        "Reclaimed water polishing study",
        "Screening BJ-03 per m3 cooling makeup: 0.070 kg hypochlorite solution and 0.36 plus 0.018 MJ of pretreatment and dosing electricity. Purchased concentration is unresolved. BJ-04 return option A: net RO1 makeup 1.010526 m3 per m3 product versus 1.16959 with separate concentrate discharge.",
    )
    grid = w.utility("grid-energy", "Metered electricity", "MJ", "MJ", 1, "electricity_MJ", src)
    r = F("1.15530")
    w.node("intake-volume", "Source-water abstraction", "m3", src, inventory={"freshwater_m3": (1, "m3")})
    w.node(
        "plant-gate",
        "Plant water",
        "m3",
        src,
        {"intake-volume": F(125753200, 115698400), grid: (F(".45724") + F("1.23724")) / r},
    )
    w.node("distribution", "Billed delivery", "m3", src, {"plant-gate": r, grid: ".16743"})
    w.node("collection", "Collected discharge", "m3", src, {"distribution": 1})
    w.node("treatment", "Treated effluent", "m3", src, {"collection": 1, grid: F(".37869") * F("3.6")})
    chlorine = w.utility(
        "hypochlorite-dose", "Purchased hypochlorite solution, wet basis", "kg", "kg", 1, "solution_kg", bj
    )
    w.node(
        "cooling-makeup",
        "Polished cool-side makeup",
        "m3",
        bj,
        {"treatment": 1, grid: ".378", chlorine: ".070"},
    )
    w.node(
        "separate-polishing",
        "Independent cooling-water polishing sensitivity",
        "m3",
        bj,
        {grid: ".378", chlorine: ".070"},
    )
    w.alternatives(
        "distribution", grid, src, "Electricity recovered in digestion CHP", "distribution", (grid, "1.23724")
    )
    w.demand(
        "D1_Distribution",
        "distribution",
        "1 m3 billed 2025 water. Retain the aggregate production-to-sales ratio.",
    )
    w.demand(
        "D2_Recovery",
        "cooling-makeup",
        "1 m3 treated and polished for cooling. Benchmark scenario assumes 1 m3 returned and collected per billed m3; the 2024 treatment line and BJ-03 polishing case are transferred as separate scenarios. Count treatment once.",
    )
    w.demand(
        "D3_Polishing",
        "separate-polishing",
        "1 m3 BJ-03 polishing only, at the inlet gate; use the disclosed wet dose and selected electricity.",
    )
    w.checkpoint(
        "distribution",
        "secondary_disinfection",
        "Horizon",
        "Individual pump-room water and disinfectant meters unavailable.",
        src,
    )
    w.checkpoint(
        "cooling-makeup",
        "sludge_partition",
        "Horizon",
        "Plant sludge shares and methane recovery lack compatible measurements.",
        src,
    )
    w.save()


if __name__ == "__main__":
    build()
