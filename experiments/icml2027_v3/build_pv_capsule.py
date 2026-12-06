from build_expansion_capsule import inventory, F


def build():
    w = inventory(
        "c3_pv_supply_chain",
        "C3_PV_Supply_Chain",
        "Selected silicon, electricity and chemical exchanges of Chinese PERC production. Area products use square metres. Treat scrap at the transfer gate without substitution credit. Model the Siemens feed sensitivity and keep regional grid identity distinct from energy quantity.",
    )
    src = w.evidence(
        "technology.xlsx",
        "PV supply chain inventory workbook",
        """China columns P for solar grade, ingot and brick, and L for PERC wafer, cell and panel. Reference units kg, kg, kg, m2, m2, m2 respectively.
Modified Siemens rows 22/30/59: industrial Si 1.07754474 kg, 50% caustic 0.09601156 kg and 52.66146435 kWh per kg photovoltaic-grade Si.
CZ ingot rows 11/16/22/28/56: 0.58405780 kg regional photovoltaic-grade mix, 0.54105972 kg recycled silicon, 0.00255823 kg caustic, 13.08740197 kWh; recoverable cutting scrap 0.12511751 kg.
Brick rows 12/23/31/59: 1.81176828 kg ingot, 0.00006277 kg caustic, 0.56621143 kWh, 0.80002708 kg scrap.
PERC wafer rows 17/34/46/47: 0.44251 kg brick, 0.00345078 kg caustic; 0.03664989 and 2.21507868 kWh.
PERC cell rows 13/55: 1.09 m2 wafer and 9.69 kWh per square metre. Module rows 17/57: 0.940212 m2 cell and 3.6 kWh per square metre.""",
    )
    design = w.evidence(
        "silicon-design.csv",
        "Industrial silicon design table",
        "Phase 2 table 4.1-15: 12 kWh and 0.0022125 m3 listed freshwater per kg industrial silicon. The actual plant electricity mix is unreported.",
    )
    grid = w.utility("grid-kwh", "Purchased grid energy", "kWh", "MJ", "3.6", "electricity_MJ", src)
    caustic = w.utility(
        "alkali-solution", "50 percent caustic solution", "kg", "kg", "0.5", "NaOH_active_kg", src
    )
    w.node(
        "industrial-si",
        "Industrial silicon design screen",
        "kg",
        design,
        {grid: 12},
        inventory={"freshwater_m3": (".0022125", "m3")},
    )
    w.node(
        "recycled-feed",
        "Recycled solar grade feed at transfer gate",
        "kg",
        src,
        layer="clean",
        action="Reuse",
    )
    w.node(
        "solar-grade",
        "Modified Siemens silicon",
        "kg",
        src,
        {"industrial-si": "1.07754474", caustic: ".09601156", grid: "52.66146435"},
    )
    w.node(
        "cz-ingot",
        "CZ ingot",
        "kg",
        src,
        {"solar-grade": ".58405780", "recycled-feed": ".54105972", caustic: ".00255823", grid: "13.08740197"},
        physical={"coproduct": ".12511751"},
        equations=[
            [
                "silicon balance",
                {"i:solar-grade": "1", "i:recycled-feed": "1", "p:coproduct": "-1", "ref": "-1"},
                "0",
                "0.00001",
            ]
        ],
    )
    w.node(
        "sawn-brick",
        "CZ brick",
        "kg",
        src,
        {"cz-ingot": "1.81176828", caustic: ".00006277", grid: ".56621143"},
        physical={"coproduct": ".80002708"},
    )
    w.node(
        "perc-wafer",
        "Sawn wafer",
        "m2",
        src,
        {"sawn-brick": ".44251", caustic: ".00345078", grid: "2.25172857"},
    )
    w.node("perc-cell", "Finished cell", "m2", src, {"perc-wafer": "1.09", grid: "9.69"})
    w.node("pv-panel", "Framed module", "m2", src, {"perc-cell": ".940212", grid: "3.6"})
    w.alternatives(
        "perc-cell",
        grid,
        src,
        "Power exported from silicon by-product recovery",
        "pv-panel",
        (grid, F("9.69") * F(".940212")),
    )
    w.demand(
        "D1_Cell",
        "perc-cell",
        "1 m2 PERC cell, selected benchmark exchanges. Regional virgin solar-grade feed uses the modified Siemens case.",
    )
    w.demand(
        "D2_Module",
        "pv-panel",
        "1 m2 framed module from the same cells. Downstream electricity meter excludes cell processing.",
    )
    w.checkpoint(
        "pv-panel",
        "plant_grid_identity",
        "Horizon",
        "Design electricity does not establish site-specific supply mix.",
        design,
    )
    w.checkpoint(
        "perc-cell",
        "saw_scrap_transfer",
        "CutOff",
        "Recovered scrap leaves at the cutting gate without displaced virgin silicon.",
        src,
    )
    w.save()


if __name__ == "__main__":
    build()
