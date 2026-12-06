from build_expansion_capsule import inventory, F


def build():
    w = inventory(
        "c4_electronics_recycling",
        "C4_Electronics_Recycling",
        "Compare H66 strip, 6xxx secondary extrusion billet and recovered battery intermediates. Track selected material and delivered-energy exchanges. Apply zero inherited burden only to secondary scrap entering the selected system. Separate alloy-grade conversion and finished cathode production.",
    )
    brass = w.evidence(
        "strip-record.json",
        "H66 strip production inventory",
        "H66 strip: output 7500000 kg. Charge includes 761400 kg recycled copper, 4502310 kg cathode copper, 2350150 kg electrolytic zinc. Low-voltage electricity exchange 33741247.5 MJ. The process also outputs 30291.875 kg copper scrap.",
    )
    al = w.evidence(
        "billet-analysis.md",
        "Secondary billet EPD reconciliation",
        "100R 6xxx billet product: estimated 1.13 kg metal furnace charge/kg billet. The 99.5% recycled content lower limit does not identify an exact alloy grade. Three-site arithmetic mean electricity 0.11 kWh/kg, separate from weighted A1–A3 results.",
    )
    bat = w.evidence(
        "recovery.pdf",
        "Pilot spent-cell recovery study",
        "Section 2.1: 50 kg spent cells yield fractions 0.10 copper scrap, 0.10 aluminium scrap, 0.12 steel, 0.18 paper/plastic, and 0.50 black mass. Table 1: black mass contains 227 mg cobalt/g. Section 3.1: leach recovery is 98% for cobalt. Recovered copper scrap is a different product from refined cathode.",
    )
    grid = w.utility("bought-power", "Purchased electricity", "kWh", "MJ", "3.6", "electricity_MJ", al)
    w.node("cu-scrap", "Secondary copper scrap, transfer gate", "kg", brass, layer="clean", action="Reuse")
    w.node("cu-cathode", "Primary cathode copper", "kg", brass, layer="clean", action="Reuse")
    w.node("zinc-feed", "Electrolytic zinc", "kg", brass, layer="clean", action="Reuse")
    w.node("alloy-charge", "Metal charge for 6xxx extrusion billet", "kg", al, layer="clean", action="Reuse")
    w.node(
        "spent-feed",
        "Spent cell input",
        "kg",
        bat,
        layer="clean",
        action="Reuse",
        inventory={"spent_cell_kg": (1, "kg")},
    )
    w.node(
        "h66-strip",
        "H66 brass strip",
        "kg",
        brass,
        {
            grid: F("33741247.5") / 7500000 / F("3.6"),
            "cu-scrap": F(761400, 7500000),
            "cu-cathode": F(4502310, 7500000),
            "zinc-feed": F(2350150, 7500000),
        },
        physical={"coproduct": F("30291.875") / 7500000},
    )
    w.node("sixxxx-billet", "Recycled extrusion billet", "kg", al, {"alloy-charge": "1.13", grid: ".11"})
    w.node(
        "powder",
        "Separated battery powder",
        "kg",
        bat,
        {"spent-feed": 2},
        physical={
            "copper_scrap": ".2",
            "aluminium_scrap": ".2",
            "steel_scrap": ".24",
            "separator_residue": ".36",
        },
        equations=[
            [
                "separation mass",
                {
                    "i:spent-feed": "1",
                    "ref": "-1",
                    "p:copper_scrap": "-1",
                    "p:aluminium_scrap": "-1",
                    "p:steel_scrap": "-1",
                    "p:separator_residue": "-1",
                },
                "0",
                "0.0001",
            ]
        ],
    )
    w.node("cobalt-liquor", "Cobalt in leach liquor", "kg", bat, {"powder": 1 / (F(".227") * F(".98"))})
    w.node(
        "metal-kit",
        "Benchmark component batch, normalized to kg",
        "kg",
        brass,
        {"h66-strip": ".5", "sixxxx-billet": ".5"},
    )
    w.alternatives(
        "h66-strip", grid, brass, "Power exported as a smelter co-product", "metal-kit", (grid, F(".11") / 2)
    )
    w.demand(
        "D1_Components",
        "metal-kit",
        "1 kg component bundle: equal masses H66 strip and 6xxx billet. Treat power as delivered energy; use the three-site arithmetic mean for billet as a scenario.",
    )
    w.demand(
        "D2_Recovery",
        "cobalt-liquor",
        "1 kg cobalt content in leach liquor. Attribute physical cell throughput to the powder route; track co-output masses without avoided-product credits.",
    )
    w.demand(
        "D3_Billet", "sixxxx-billet", "1 kg secondary 6xxx extrusion billet as a separate material demand."
    )
    w.checkpoint(
        "metal-kit",
        "secondary_scrap_gate",
        "CutOff",
        "Zero inherited burden for secondary scrap at transfer.",
        brass,
    )
    w.checkpoint(
        "cobalt-liquor",
        "cathode_refining",
        "Horizon",
        "The leaching study does not report industrial downstream refining to electronic-grade cathode.",
        bat,
    )
    w.save()


if __name__ == "__main__":
    build()
