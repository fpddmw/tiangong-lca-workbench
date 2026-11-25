import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate

CATALOG_ROWS = [
    {
        "canonical_flow_id": "cf_target_chem",
        "final_flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
        "closure_status": "TO_BUILD",
        "locked_ref_unit": "kg",
        "name_zh_clean": "目标化学品",
        "name_en_clean": "Target chemical",
    },
    {
        "canonical_flow_id": "cf_elec_cn",
        "final_flow_key": "22222222-2222-2222-2222-222222222222@01.00.000",
        "closure_status": "LIVE_ST100",
        "locked_ref_unit": "kWh",
        "name_zh_clean": "中国电力",
        "name_en_clean": "Electricity CN",
    },
    {
        "canonical_flow_id": "wh_wastewater_ind",
        "final_flow_key": "33333333-3333-3333-3333-333333333333@01.00.000",
        "closure_status": "WASTE_HUB",
        "locked_ref_unit": "kg",
        "name_zh_clean": "工业废水",
        "name_en_clean": "Industrial wastewater",
    },
]

NEW_FLOWS_ROWS = [
    {
        "canonical_flow_id": "cf_authorized_new",
        "name_zh_clean": "授权净新流",
        "name_en_clean": "Authorized new flow",
    }
]

POISONED_ROWS = [
    {
        "part": "B_T3_POISONED_PROVIDER_DETACH",
        "action": "T3_POISONED_PROVIDER_DETACH",
        "entity_key": "deadbeef-0000-0000-0000-000000000001@01.00.000",
        "from_key": "badf1000-0000-0000-0000-000000000001@01.00.000",
    }
]

EF31_ROWS = [
    {"dataset_type": "processes", "uuid": "ef31ef31-0000-0000-0000-000000000001"},
]


class PackageClosureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.refs = self.root / "refs"
        self.refs.mkdir(parents=True)
        self.pkg = self.root / "pkg"
        self.pkg.mkdir(parents=True)

        self.cat_csv = self.refs / "catalog.csv"
        self._write_csv(self.cat_csv, CATALOG_ROWS)
        self.new_csv = self.refs / "new_flows.csv"
        self._write_csv(self.new_csv, NEW_FLOWS_ROWS)
        self.poisoned_csv = self.refs / "poisoned.csv"
        self._write_csv(self.poisoned_csv, POISONED_ROWS)
        self.ef31_csv = self.refs / "ef31.csv"
        self._write_csv(self.ef31_csv, EF31_ROWS)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_csv(self, path: Path, rows: list[dict]):
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    def _run(self):
        return gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )

    def test_valid_closed_unit_process_and_model_group_passes(self):
        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-W1-001",
                    "target_type": "flow",
                    "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "canonical_flow_id": "cf_target_chem",
                }
            ),
            encoding="utf-8",
        )
        # Internal transition flow + its supplier Process + target Process + Model + Resulting Process
        (self.pkg / "flow_internal.json").write_text(
            json.dumps(
                {
                    "dataset_type": "flow",
                    "uuid": "44444444-4444-4444-4444-444444444444",
                    "version": "01.00.000",
                    "name": "Internal steam",
                    "unit": "MJ",
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "proc_supplier.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "55555555-5555-5555-5555-555555555551",
                    "version": "01.00.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "direction": "Output",
                            "flow_type": "Product flow",
                            "flow_key": "44444444-4444-4444-4444-444444444444@01.00.000",
                            "unit": "MJ",
                        },
                        {
                            "is_qref": False,
                            "direction": "Input",
                            "flow_type": "Product flow",
                            "flow_key": "22222222-2222-2222-2222-222222222222@01.00.000",
                            "unit": "kWh",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "proc_target.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "55555555-5555-5555-5555-555555555552",
                    "version": "01.00.000",
                    "model_id": "66666666-6666-6666-6666-666666666666",
                    "model_version": "01.00.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "direction": "Output",
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "direction": "Input",
                            "flow_type": "Product flow",
                            "flow_key": "44444444-4444-4444-4444-444444444444@01.00.000",
                            "unit": "MJ",
                        },
                        {
                            "is_qref": False,
                            "direction": "Output",
                            "flow_type": "Waste flow",
                            "flow_key": "33333333-3333-3333-3333-333333333333@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "direction": "Output",
                            "flow_type": "Elementary flow",
                            "flow_key": "elem-co2@01.00.000",
                            "unit": "kg",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "model.json").write_text(
            json.dumps(
                {
                    "dataset_type": "model",
                    "uuid": "66666666-6666-6666-6666-666666666666",
                    "version": "01.00.000",
                    "process_refs": ["55555555-5555-5555-5555-555555555551@01.00.000"],
                }
            ),
            encoding="utf-8",
        )

        report = self._run()
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["processes"], 2)
        self.assertEqual(report["summary"]["flows"], 1)
        self.assertEqual(report["summary"]["models"], 1)

    def test_rejects_dangling_banned_poisoned_ef31_and_unit_mismatch(self):
        (self.pkg / "bad_proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "ef31ef31-0000-0000-0000-000000000001",
                    "version": "01.00.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "m3",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Waste flow",
                            "flow_key": "31fba8ef-1234-1234-1234-123456789012@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Product flow",
                            "flow_key": "badf1000-0000-0000-0000-000000000001@01.00.000",
                            "unit": "kg",
                        },
                        {
                            "is_qref": False,
                            "flow_type": "Product flow",
                            "flow_key": "99999999-9999-9999-9999-999999999999@01.00.000",
                            "unit": "kg",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        report = self._run()
        self.assertFalse(report["ok"])
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("ef31-protected-mutation", codes)
        self.assertIn("exchange-unit-mismatch", codes)
        self.assertIn("banned-generic-waste-sink", codes)
        self.assertIn("poisoned-flow-reference", codes)
        self.assertIn("unresolved-tech-exchange", codes)

    def test_unclosed_new_flow_and_model_lineage_mismatch(self):
        (self.pkg / "unclosed_flow.json").write_text(
            json.dumps(
                {
                    "dataset_type": "flow",
                    "uuid": "77777777-7777-7777-7777-777777777777",
                    "version": "01.00.000",
                    "name": "Stray new flow",
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "88888888-8888-8888-8888-888888888888",
                    "version": "01.00.000",
                    "model_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "model_version": "01.00.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "flow_type": "Product flow",
                            "flow_key": "11111111-1111-1111-1111-111111111111@01.00.000",
                            "unit": "kg",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "model.json").write_text(
            json.dumps(
                {
                    "dataset_type": "model",
                    "uuid": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                    "version": "01.00.000",
                    "process_refs": [],
                }
            ),
            encoding="utf-8",
        )
        report = self._run()
        self.assertFalse(report["ok"])
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("unclosed-new-flow", codes)
        self.assertIn("model-lineage-mismatch", codes)


if __name__ == "__main__":
    unittest.main()
