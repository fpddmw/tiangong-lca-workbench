"""Independent spot checks of normalization against the retained publisher rows and source records."""

from fractions import Fraction as F
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from expansion_audit import CAPS, ROOT, read


class TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if self.row is not None and tag in ("th", "td"):
            self.cell = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append(" ".join(self.cell.split()))
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def table(capsule, number):
    parser = TableRows()
    parser.feed((capsule / "frozen_inputs" / f"table-{number}.html").read_text())
    return {row[0]: row[1:] for row in parser.rows}


def workbook_cell(path, sheet, address):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with ZipFile(path) as book:
        sheets = ET.fromstring(book.read("xl/workbook.xml"))
        rid = sheets.find(f'.//m:sheet[@name="{sheet}"]', ns).get("{" + rel + "}id")
        relationships = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in relationships if r.get("Id") == rid)
        xml = ET.fromstring(book.read(target.lstrip("/") if target.startswith("/") else "xl/" + target))
        return F(xml.find(f'.//m:c[@r="{address}"]/m:v', ns).text)


def verify():
    checks = {}

    def check(key, node, exchange, expected, location, tolerance=F(0)):
        cap = ROOT / CAPS[key]
        value = F(read(cap / "oracle/l1_contracts.json")[node]["inputs"][exchange]["amount"])
        if abs(value - expected) > tolerance:
            raise ValueError(f"{key}/{node}/{exchange} disagrees with {location}: {value} versus {expected}")
        checks.setdefault(key, []).append(
            {
                "node": node,
                "quantity": exchange,
                "source_location": location,
                "source_normalized": str(expected),
                "compiled": str(value),
                "tolerance": str(tolerance),
            }
        )

    for node, exchange, sheet, cell in [
        ("solar-grade", "grid-kwh", "X-SoG-Si", "P59"),
        ("cz-ingot", "solar-grade", "X-single-Si-ingots", "P11"),
        ("sawn-brick", "cz-ingot", "X-single-Si-brick", "P12"),
        ("perc-wafer", "sawn-brick", "X-wafer_mono-Si", "L17"),
        ("perc-cell", "perc-wafer", "X-cell_mono-Si_PERC", "L13"),
        ("pv-panel", "perc-cell", "X-panel_mono-Si_PERC", "L17"),
    ]:
        expected = workbook_cell(ROOT / CAPS["C3"] / "frozen_inputs/technology.xlsx", sheet, cell)
        check("C3", node, exchange, expected, sheet + "!" + cell, F("0.00000001"))
    brass = read(ROOT / CAPS["C4"] / "frozen_inputs/strip-record.json")

    def exchange_list(obj):
        if isinstance(obj, dict):
            if "exchangeDirection" in obj:
                yield obj
            else:
                for val in obj.values():
                    yield from exchange_list(val)
        elif isinstance(obj, list):
            for val in obj:
                yield from exchange_list(val)

    rows = {r["@dataSetInternalID"]: F(str(r["resultingAmount"])) for r in exchange_list(brass)}
    for name, row in [("cu-scrap", "0"), ("cu-cathode", "1"), ("zinc-feed", "49")]:
        check("C4", "h66-strip", name, rows[row] / rows["17"], f"H66 exchange {row} / reference exchange 17")
    check(
        "C4",
        "h66-strip",
        "bought-power",
        rows["15"] / rows["17"] / F("3.6"),
        "H66 exchanges 15 / 17; MJ to kWh",
    )
    water = (ROOT / CAPS["C5"] / "frozen_inputs/supply-study.md").read_text()
    for needle in ("125,753,200", "115,698,400", "1.15530", "0.37869"):
        if needle not in water:
            raise ValueError(f"Fengxian source missing {needle}")
    check(
        "C5", "plant-gate", "intake-volume", F(125753200, 115698400), "SH-FX-02 annual raw / finished volume"
    )
    check("C5", "distribution", "plant-gate", F("1.15530"), "SH-FX-04 2025 billed-to-gate ratio")
    check("C5", "treatment", "grid-energy", F(".37869") * F("3.6"), "SH-FX-05 kWh/m³ to MJ/m³")
    loss = table(ROOT / CAPS["E1"], 2)["Overall losses"]
    for node, index in [("lp-main", 1), ("vhp-main", 4)]:
        check(
            "E1",
            node,
            "boiler-heat",
            1 / ((1 - F(loss[index]) / 100) * F("3.6")),
            "Table 2 overall losses; header to delivered MJ",
        )
    film = table(ROOT / CAPS["E2"], 3)
    for node, index in [("base-pulp", 2), ("high-pulp", 3)]:
        electricity = F(film["Rice straw cleaning, shredding & drying"][index])
        # Hydrolysis is a row-spanned group; its electricity is on a following physical row.
        parser = TableRows()
        parser.feed((ROOT / CAPS["E2"] / "frozen_inputs/table-3.html").read_text())
        acid = next(i for i, row in enumerate(parser.rows) if row[0] == "Acid hydrolysis")
        electric = next(row for row in parser.rows[acid + 1 : acid + 4] if row[1] == "Electricity")
        check(
            "E2",
            node,
            "electric-meter",
            (electricity + F(electric[index + 1])) / 350,
            "Table 3 straw preparation and acid-stage power / 350 kg",
        )
    steel = table(ROOT / CAPS["E3"], 1)
    check(
        "E3",
        "rolled-steel",
        "site-kwh",
        F(steel["Electricity"][0]) / 1000,
        "Table 1 electricity per tonne rolled product",
    )
    check(
        "E3",
        "melt-charge",
        "scrap-charge",
        F(steel["Scrap steel"][0]),
        "Table 1 tonnes scrap per tonne rolled product",
    )
    return checks


if __name__ == "__main__":
    from expansion_audit import AUDIT
    from native_bench.offline_lca_cli import atomically

    audit = verify()
    atomically(AUDIT / "physical_anchor_checks.json", audit)
    print({key: len(rows) for key, rows in audit.items()})
