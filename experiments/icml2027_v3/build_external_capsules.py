"""Rebuild the three bounded article projections using the pinned versions of record."""

from datetime import date
from build_expansion_capsule import inventory, F, read


def article(folder, name, scope, observations):
    w = inventory(folder, name, scope)
    meta = read(w.frozen / "crossref.json")["message"]
    licence = read(w.frozen / "license.json")
    published = date(*meta["published-online"]["date-parts"][0])
    if (
        published < date(2026, 7, 1)
        or licence["doi"] != meta["DOI"]
        or not any(
            e["content-version"] == "vor"
            and e["URL"].rstrip("/") == "https://creativecommons.org/licenses/by/4.0"
            for e in meta["license"]
        )
    ):
        raise ValueError("Ineligible source")
    source = w.evidence("article.pdf", meta["title"][0] + ".pdf", observations)
    w.evidence(
        "license.json",
        "Publication and attribution record",
        f"{meta['title'][0]}. DOI {meta['DOI']}. First published {published}. CC BY 4.0. Quantities below are a selected benchmark projection.",
    )
    return w, source


def steam():
    w, s = article(
        "e1_process_steam",
        "E1_Process_Steam",
        "Compare the physical heat passing through 4 and 40 bara distribution mains. Count delivered boiler energy, omit impact credits from co-generated electricity, and keep fuel production beyond the boiler heat meter outside the boundary.",
        "Table 1: default boiler 130 bara, pipe length 1000 m, process heat 1 MW. Table 2 overall losses relative to energy supplied are 9.98% (4 bara) and 11.5% (40 bara). Components of these totals include leakage 8.9% and 10.3% respectively. Eq 2 partitions main capacity into process heat, network heat and losses. Section 2.3.4 distinguishes turbine electricity from thermal services. Section 5 reports a lack of primary industrial validation.",
    )
    heat = w.utility(
        "boiler-heat", "Heat delivered at the boiler outlet", "kWh", "MJ", "3.6", "thermal_energy_MJ", s
    )
    for k, r in [("lp", "0.0998"), ("vhp", "0.115")]:
        w.node(
            k + "-main",
            "Heat downstream of " + k.upper() + " main",
            "MJ",
            s,
            {heat: 1 / (F("3.6") * (1 - F(r)))},
        )
        w.node(k + "-delivery", k.upper() + " process heat use", "MJ", s, {k + "-main": 1})
    w.alternatives(
        "lp-main",
        heat,
        s,
        "Back-pressure turbine electricity, allocated export",
        "vhp-delivery",
        (heat, F("0.115") / (F("3.6") * (1 - F("0.115")))),
    )
    w.demand(
        "D1_Low", "lp-delivery", "1 MJ delivered by 4 bara header. Heat at outlet converted from kWh to MJ."
    )
    w.demand(
        "D2_High",
        "vhp-delivery",
        "1 MJ delivered by 40 bara header. Purchased output of main already includes distribution losses.",
    )
    w.checkpoint(
        "lp-delivery",
        "local_meter_calibration",
        "Horizon",
        "Facility-specific measured calibration is unavailable in the published simulation.",
        s,
    )
    w.checkpoint(
        "vhp-delivery",
        "exported_electricity",
        "CutOff",
        "Physical heat inventory ends at heat transfer; electricity export carries no avoided-product credit in this scenario.",
        s,
    )
    w.save()


def film():
    w, s = article(
        "e2_straw_film",
        "E2_Straw_Film",
        "Follow the selected electricity and water exchanges from straw preparation to solution-cast film. Compare 35% and 50% yield at 350 kg film. Crop cultivation lies outside the residue-at-gate system. Water quantities denote delivered deionized water.",
        """Tables 2 and 3 use a batch of 350 kg film. Baseline and high-yield preparation electricity: 27.42 and 19.19 MJ; hydrolysis: 1.60 and 1.12 MJ. Caustic immersion and hydrolysis require 1249.40 + 1186.90 and 874.58 + 830.83 kg deionized water respectively.
Table 2 lists casting at 15.30 MJ, film drying at 27.32 MJ and packing at 16.00 MJ, each per batch. Compare this selected inventory with all finishing operations held constant. Section 4 describes uncertainty in location-dependent waste disposal.""",
    )
    power = w.utility("electric-meter", "Power for processing", "MJ", "MJ", 1, "electricity_MJ", s)
    water = w.utility("demin-water", "Deionized water delivered", "kg", "m3", ".001", "delivered_water_m3", s)
    for label, prep, acid, wet in [
        ("base", "27.42", "1.60", "2436.30"),
        ("high", "19.19", "1.12", "1705.41"),
    ]:
        w.node(
            label + "-pulp",
            "Prepared pulp requirement, per kg finished film at " + label + " yield",
            "kg",
            s,
            {power: (F(prep) + F(acid)) / 350, water: F(wet) / 350},
        )
        w.node(
            label + "-film",
            "Cast, dry and package at " + label + " yield",
            "kg",
            s,
            {label + "-pulp": 1, power: (F("15.30") + F("27.32") + 16) / 350},
        )
    w.alternatives(
        "base-pulp",
        power,
        s,
        "Power assigned to exported straw-residue cogeneration",
        "high-film",
        (power, (F("19.19") + F("1.12")) / 350),
    )
    w.demand(
        "D1_Base",
        "base-film",
        "350 kg at 35% yield. Project preparation and acid-stage power, immersion and hydrolysis water, and finish electricity.",
        350,
    )
    w.demand(
        "D2_High",
        "high-film",
        "350 kg at 50% yield, same selected rows. Treat preparation and finishing as separate stages.",
        350,
    )
    w.checkpoint(
        "base-film",
        "residue_entry",
        "CutOff",
        "Straw enters as a residue without upstream cultivation burdens in this scenario.",
        s,
    )
    w.checkpoint(
        "high-film",
        "post_use_disposal",
        "Horizon",
        "Regional film disposal pathway is uncertain and excluded.",
        s,
    )
    w.save()


def steel():
    w, s = article(
        "e3_scrap_steel",
        "E3_Scrap_Steel",
        "Track selected metallic charge, water and electricity from scrap feed to rolled bar and end-of-life recovery. The second route is a conditional throughput probe using the paper’s 90% recycling efficiency, without substitution credits.",
        """Table 1 per tonne rolled product: 1.1 t scrap, 479.4 kWh electricity, 1030 kg purchased makeup water, 150 kg RO makeup, 5.4 kg ferroalloys. Fluxes 40.5 kg, presented as a group at the industry partner’s request. Grid mix 75% renewable and 25% residual. Table 3 gives 90% recycling efficiency at end of life. 100% collection during manufacture is a different quantity. The disaggregated flux recipe is unavailable.""",
    )
    grid = w.utility("site-kwh", "Plant electricity mix", "kWh", "MJ", "3.6", "electricity_MJ", s)
    water = w.utility("metered-water", "Purchased makeup water", "kg", "m3", ".001", "delivered_water_m3", s)
    w.node(
        "scrap-charge",
        "Recovered steel scrap",
        "kg",
        s,
        inventory={"scrap_charge_kg": (1, "kg")},
        layer="clean",
        action="Reuse",
    )
    w.node("alloys", "Ferroalloy charge", "kg", s, layer="clean", action="Reuse")
    w.node(
        "melt-charge",
        "Metal charge per kilogram rolled product",
        "kg",
        s,
        {"scrap-charge": "1.1", "alloys": ".0054"},
    )
    w.node(
        "rolled-steel",
        "EAF remelt and rolling",
        "kg",
        s,
        {"melt-charge": 1, grid: ".4794", water: "1.03"},
        physical={"ro_makeup": ".15"},
    )
    w.node("recovery-probe", "Recovered steel after use", "kg", s, {"rolled-steel": F(10, 9)})
    w.alternatives(
        "rolled-steel",
        grid,
        s,
        "Electricity credited to steelmaking co-product export",
        "recovery-probe",
        (grid, F(".4794") * F(10, 9)),
    )
    w.demand(
        "D1_Rolled",
        "rolled-steel",
        "1000 kg rolled reinforcing bar. RO water is a separate physical stream. Track delivered volumes at 1000 kg/m3.",
        1000,
    )
    w.demand(
        "D2_Recovery",
        "recovery-probe",
        "1000 kg recovered metal at 90% end-of-life yield. Assume full collection as a benchmark sensitivity and carry the corresponding rolled product throughput once.",
        1000,
    )
    w.checkpoint(
        "rolled-steel", "flux_composition", "Horizon", "Partner reports combined flux inputs only.", s
    )
    w.checkpoint(
        "recovery-probe",
        "displacement",
        "CutOff",
        "No avoided primary steel credit at the recovered-material transfer gate.",
        s,
    )
    w.save()


if __name__ == "__main__":
    steam()
    film()
    steel()
