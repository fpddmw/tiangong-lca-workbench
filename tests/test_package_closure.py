import csv
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate
from dataset_checks.content_hygiene import (
    check_native_dataset_hygiene,
    check_process_balance_warnings,
)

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
        self.manifest = self.refs / "manifest.json"
        self.manifest.write_text(json.dumps({
            "schema": gate.MANIFEST_SCHEMA,
            "inputs": {label: {"version": version, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                       for label, path, version in (
                           ("flow_lock", self.cat_csv, "Flow-Lock v2"),
                           ("new_flows", self.new_csv, "Flow-Lock v2"),
                           ("poisoned_providers", self.poisoned_csv, "Flow-Lock v2"),
                           ("ef31", self.ef31_csv, "EF 3.1"),
                       )},
        }))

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
            manifest_path=self.manifest,
            reference_paths=(self.refs / "bodies",) if (self.refs / "bodies").exists() else (),
        )

    def _run_cli(self, *references):
        completed = subprocess.run(
            [sys.executable, str(BIN_DIR / "check_package_closure.py"), str(self.pkg),
             "--catalog", str(self.cat_csv), "--new-flows", str(self.new_csv),
             "--poisoned", str(self.poisoned_csv), "--ef31", str(self.ef31_csv),
             "--manifest", str(self.manifest), "--overlay", str(self.refs / "flow_registry_overlay.jsonl"),
             *(arg for path in references for arg in ("--references", str(path)))],
            capture_output=True, text=True, check=False,
        )
        self.assertIn(completed.returncode, (0, 1), completed.stderr)
        return completed.returncode, json.loads(completed.stdout)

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
                    "version": "01.01.000",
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
                    "version": "01.01.000",
                    "exchanges": [
                        {
                            "is_qref": True,
                            "direction": "Output",
                            "flow_type": "Product flow",
                            "flow_key": "44444444-4444-4444-4444-444444444444@01.01.000",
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
                    "version": "01.01.000",
                    "model_id": "66666666-6666-6666-6666-666666666666",
                    "model_version": "01.01.000",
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
                            "flow_key": "44444444-4444-4444-4444-444444444444@01.01.000",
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
                    "version": "01.01.000",
                    "process_refs": ["55555555-5555-5555-5555-555555555551@01.01.000"],
                }
            ),
            encoding="utf-8",
        )

        report = self._run()
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["processes"], 2)
        self.assertEqual(report["summary"]["flows"], 1)
        self.assertEqual(report["summary"]["models"], 1)

    def test_exact_tidas_bodies_resolve_units_and_exempt_read_only_elementary_references(self):
        bodies = self.refs / "bodies"
        bodies.mkdir()
        version = "01.01.000"
        ref_version = "01.00.000"
        product = CATALOG_ROWS[0]["final_flow_key"].split("@")[0]
        elementary = "77777777-7777-7777-7777-777777777777"
        process = "55555555-5555-5555-5555-555555555553"
        property_id = "88888888-8888-8888-8888-888888888888"
        unit_group = "99999999-9999-9999-9999-999999999999"

        def ref(kind, uuid, ver=ref_version):
            return {"@type": f"{kind} data set", "@refObjectId": uuid, "@version": ver}

        def write(path, main, info, uuid, quantitative, *, ver=version, identity=None, **fields):
            root = {main: {
                info: {"dataSetInformation": {"common:UUID": uuid, **(identity or {})},
                       "quantitativeReference": quantitative},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
                **fields,
            }}
            path.write_text(json.dumps(root))

        product_body = bodies / "product.json"
        for ident, flow_type, target in ((product, "Product flow", product_body),
                                         (elementary, "Elementary flow", bodies / "elementary.json")):
            write(target, "flowDataSet", "flowInformation", ident, {"referenceToReferenceFlowProperty": 0},
                  ver=ref_version,
                  flowProperties={"flowProperty": {"@dataSetInternalID": "0",
                                                   "referenceToFlowPropertyDataSet": ref("flow property", property_id)}},
                  modellingAndValidation={"LCIMethod": {"typeOfDataSet": flow_type}})
        write(bodies / "property.json", "flowPropertyDataSet", "flowPropertiesInformation", property_id,
              {"referenceToReferenceUnitGroup": ref("unit group", unit_group)}, ver=ref_version)
        write(bodies / "units.json", "unitGroupDataSet", "unitGroupInformation", unit_group,
              {"referenceToReferenceUnit": 0}, ver=ref_version, units={"unit": [
                  {"@dataSetInternalID": "0", "name": "kg", "meanValue": "1"},
                  {"@dataSetInternalID": "1", "name": "g", "meanValue": "0.001"},
              ]})
        candidate = self.pkg / "process.json"
        exchanges = [{"@dataSetInternalID": "0", "referenceToFlowDataSet": ref("flow", product),
                      "exchangeDirection": "Output", "unit": "g"},
                     {"@dataSetInternalID": "1", "referenceToFlowDataSet": ref("flow", elementary),
                      "exchangeDirection": "Output"}]
        write(candidate, "processDataSet", "processInformation", process, {"referenceToReferenceFlow": "0"},
              exchanges={"exchange": exchanges})
        model = "66666666-6666-6666-6666-666666666666"
        write(self.pkg / "model.json", "lifeCycleModelDataSet", "lifeCycleModelInformation", model,
              {"referenceToReferenceProcess": "0"},
              identity={"referenceToResultingProcess": ref("process", process, version)})
        result = self._run()
        self.assertTrue(result["ok"], result["issues"])
        self.assertEqual(result["resulting_processes"], {f"{process}@{version}": [f"{model}@{version}"]})
        self.assertEqual(result["summary"]["checked_tech_exchanges"], 1)
        self.assertEqual(result["exchange_resolutions"][0]["conversion"]["numerator"], "0.001")
        self.assertEqual(result["exchange_resolutions"][1]["unit"], "kg")

        first_ref = ref("process", process, version)
        model_key = f"{model}@{version}"
        first_result = {f"{process}@{version}": [model_key]}
        second = "55555555-5555-5555-5555-555555555554"
        second_version = "01.01.001"
        second_key = f"{second}@{second_version}"
        second_doc = self._tidas_process_doc(second, exchanges, ver=second_version)
        publication = second_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]
        publication["common:referenceToPrecedingDataSetVersion"] = ref("process", second, version)
        second_path = self.pkg / "process-2.json"
        model_path = self.pkg / "model.json"

        with self.subTest(result_group="single object"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 0, report["issues"])
            self.assertEqual(report["resulting_processes"], first_result)

        second_ref = {**ref("process", second), "@version": second_version}
        write(model_path, "lifeCycleModelDataSet", "lifeCycleModelInformation", model,
              {"referenceToReferenceProcess": "0"},
              identity={"referenceToResultingProcess": [first_ref, second_ref]})
        second_path.write_text(json.dumps(second_doc))
        both_results = {**first_result, second_key: [model_key]}
        with self.subTest(result_group="two exact versions"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 0, report["issues"])
            self.assertEqual(report["resulting_processes"], both_results)

        missing_issue = {"code": "unresolved-resulting-process", "path": "model.json", "process_key": second_key}
        for label, other_version in (("missing second", None), ("only a different version exists", version)):
            with self.subTest(result_group=label):
                if other_version is None:
                    second_path.unlink()
                else:
                    second_path.write_text(json.dumps(self._tidas_process_doc(second, exchanges, ver=other_version)))
                code, report = self._run_cli(bodies)
                self.assertEqual(code, 1)
                self.assertEqual(report["issues"], [missing_issue])
                self.assertEqual(report["resulting_processes"], first_result)

        other_model = "66666666-6666-6666-6666-666666666667"
        other_model_path = self.pkg / "other-model.json"
        write(other_model_path, "lifeCycleModelDataSet", "lifeCycleModelInformation", other_model,
              {"referenceToReferenceProcess": "0"})
        other_key = f"{other_model}@{version}"
        second_path.write_text(json.dumps({**second_doc, "model_id": other_model, "model_version": version}))
        with self.subTest(result_group="wrong model associated with second result"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 1)
            self.assertEqual(report["issues"], [{"code": "model-lineage-mismatch", "path": second_path.name,
                                                  "model_key": other_key}])
            self.assertEqual(report["resulting_processes"], both_results)

        second_path.write_text(json.dumps(second_doc))
        write(other_model_path, "lifeCycleModelDataSet", "lifeCycleModelInformation", other_model,
              {"referenceToReferenceProcess": "0"}, identity={"referenceToResultingProcess": second_ref})
        with self.subTest(result_group="two models declare the same result"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 1)
            self.assertEqual(report["issues"], [{"code": "ambiguous-model-lineage", "path": second_path.name,
                                                  "model_keys": [model_key, other_key]}])

        other_model_path.unlink()
        allocated = "55555555-5555-5555-5555-555555555555"
        allocated_doc = {**self._tidas_process_doc(allocated, exchanges),
                         "model_id": model, "model_version": version}
        allocated_path = self.pkg / "allocated.json"
        allocated_path.write_text(json.dumps(allocated_doc))
        model_doc = json.loads(model_path.read_text())
        model_info = model_doc["lifeCycleModelDataSet"]["lifeCycleModelInformation"]
        model_info["technology"] = {"processes": {"processInstance": {
            "@dataSetInternalID": "0", "referenceToProcess": ref("process", allocated, version),
        }}}
        model_path.write_text(json.dumps(model_doc))
        with self.subTest(result_group="associated allocated process is not a declared result"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 0, report["issues"])
            self.assertEqual(report["resulting_processes"], both_results)

        allocated_path.unlink()
        with self.subTest(result_group="missing allocated provider"):
            code, report = self._run_cli(bodies)
            self.assertEqual(code, 1)
            self.assertEqual(report["issues"], [{"code": "unresolved-model-member", "path": model_path.name,
                                                  "member_index": 0, "process_key": f"{allocated}@{version}"}])
            self.assertEqual(report["resulting_processes"], both_results)

        second_path.unlink()
        write(model_path, "lifeCycleModelDataSet", "lifeCycleModelInformation", model,
              {"referenceToReferenceProcess": "0"}, identity={"referenceToResultingProcess": first_ref})
        exchanges[0]["unit"] = "kWh"
        write(candidate, "processDataSet", "processInformation", process, {"referenceToReferenceFlow": "0"},
              exchanges={"exchange": exchanges})
        result = self._run()
        self.assertTrue(any(i["code"] == "exchange-unit-mismatch" for i in result["issues"]))
        product_body.unlink()
        missing = self._run()["exchange_resolutions"][0]
        self.assertEqual(missing["status"], "unresolved_flow")
        self.assertEqual(missing["chain"]["flow"]["requested"], f"flow/{product}/{ref_version}")

    def test_default_open_workbench_mode_without_local_catalog_or_manifest(self):
        clean_root = self.root / "clean_checkout"
        for rel in (
            ".control/policy.json",
            ".control/flow-guardrails.json",
            ".control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz",
        ):
            src = ROOT / rel
            dst = clean_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)

        pkg = self.root / "open_pkg"
        pkg.mkdir(parents=True)
        local_flow_uuid = "aaaaaaaa-1111-4111-8111-111111111111"
        ext_flow_uuid = "11111111-1111-4111-8111-111111111111"
        ef31_elem_uuid = "fe0acd60-3ddc-11dd-ac4b-0050c2490048"

        def write_pkg(
            *,
            ext_key: str = f"{ext_flow_uuid}@01.00.000",
            proc_uuid: str = "bbbbbbbb-2222-4222-8222-222222222222",
            proc_ver: str = "01.01.000",
            extra_stray_flow: bool = False,
            candidate_uuid: str = local_flow_uuid,
        ) -> None:
            for item in pkg.iterdir():
                item.unlink()
            (pkg / "flow_local.json").write_text(
                json.dumps(
                    self._tidas_flow_doc(
                        candidate_uuid,
                        "93a60a56-a3c8-11da-a746-0800200b9a66",
                        "Local clean product",
                    )
                ),
                encoding="utf-8",
            )
            if extra_stray_flow:
                (pkg / "flow_stray.json").write_text(
                    json.dumps(
                        self._tidas_flow_doc(
                            "cccccccc-3333-4333-8333-333333333333",
                            "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "Stray unowned product",
                        )
                    ),
                    encoding="utf-8",
                )
            (pkg / "proc.json").write_text(
                json.dumps(
                    self._tidas_process_doc(
                        proc_uuid,
                        [
                            {
                                "@dataSetInternalID": "0",
                                "exchangeDirection": "Output",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": candidate_uuid,
                                    "@version": "01.01.000",
                                },
                            },
                            {
                                "@dataSetInternalID": "1",
                                "exchangeDirection": "Input",
                                "unit": "kg",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": ext_key.split("@")[0],
                                    "@version": ext_key.split("@")[1],
                                },
                            },
                            {
                                "@dataSetInternalID": "2",
                                "exchangeDirection": "Output",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": ef31_elem_uuid,
                                    "@version": "03.00.004",
                                },
                            },
                        ],
                        ver=proc_ver,
                    )
                ),
                encoding="utf-8",
            )

        ref_docs = self.refs / "open_ref_docs.json"

        def write_ref_docs(fp_uuid: str = "93a60a56-a3c8-11da-a746-0800200b9a66") -> None:
            ref_docs.write_text(
                json.dumps(
                    {
                        "documents": [
                            self._tidas_flow_doc(
                                ext_flow_uuid,
                                fp_uuid,
                                "External upstream chemical",
                                ver="01.00.000",
                                flow_type="Product flow",
                            )
                        ]
                    }
                ),
                encoding="utf-8",
            )

        with patch.object(gate, "ROOT", clean_root):
            write_pkg()
            # Without --reference-documents: external tech exchange fails cleanly; no unverified-matrix-input
            no_refs = gate.check_package_closure(pkg)
            self.assertFalse(no_refs["ok"])
            self.assertEqual([i["code"] for i in no_refs["issues"]], ["unresolved-tech-exchange"])
            self.assertEqual(no_refs["matrix_inputs"]["flow_lock"]["status"], "missing")

            # With --reference-documents: passes cleanly without flow-lock-v2 CSVs or manifest
            write_ref_docs()
            ok_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertTrue(ok_rep["ok"], ok_rep["issues"])
            self.assertEqual(ok_rep["summary"]["checked_tech_exchanges"], 2)
            self.assertEqual(ok_rep["summary"]["checked_elementary_exchanges"], 1)

            empty = clean_root / gate.DEFAULT_CATALOG_REL
            empty.parent.mkdir(parents=True)
            empty.touch()
            optional = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertTrue(optional["ok"], optional["issues"])
            self.assertEqual(optional["matrix_inputs"]["flow_lock"]["status"], "invalid")
            asserted = gate.check_package_closure(pkg, catalog_path=empty, reference_documents_paths=[ref_docs])
            self.assertFalse(asserted["ok"])
            self.assertIn("invalid-flow-lock-catalog", {i["code"] for i in asserted["issues"]})
            empty.unlink()


            # Unit mismatch against reference-documents fails
            write_ref_docs("93a60a56-a3c8-22da-a746-0800200c9a66")
            bad_unit = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("exchange-unit-mismatch", {i["code"] for i in bad_unit["issues"]})

            # Stray unclosed new flow fails
            write_ref_docs()
            write_pkg(extra_stray_flow=True)
            stray_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("unclosed-new-flow", {i["code"] for i in stray_rep["issues"]})

            # Bundled guardrails block HELD_M3, poisoned flow, poisoned entity, and EF 3.1 mutation
            write_pkg(ext_key="74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000")
            held_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("forbidden-held-m3-flow", {i["code"] for i in held_rep["issues"]})

            write_pkg(ext_key="da2d966d-fe62-44dc-ba0f-b1cd7c7cf33e@01.01.002")
            pf_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("poisoned-flow-reference", {i["code"] for i in pf_rep["issues"]})

            write_pkg(proc_uuid="44fa277c-7a2e-4732-b7a7-5f9f31cf6d29", proc_ver="01.01.001")
            pe_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("poisoned-entity-key", {i["code"] for i in pe_rep["issues"]})

            write_pkg(candidate_uuid=ef31_elem_uuid)
            ef_rep = gate.check_package_closure(pkg, reference_documents_paths=[ref_docs])
            self.assertIn("ef31-protected-mutation", {i["code"] for i in ef_rep["issues"]})

    def test_matrix_closure_checks_hash_version_and_nonempty_catalog(self):
        values = json.loads(self.manifest.read_bytes())
        report = self._run()
        self.assertTrue(all(item["status"] == "verified" for item in report["matrix_inputs"].values()))
        self.cat_csv.write_bytes(self.cat_csv.read_bytes() + b"\n")
        report = self._run()
        self.assertIn("flow_lock", {i["input"] for i in report["issues"] if i["code"] == "unverified-matrix-input"})
        values["inputs"]["flow_lock"]["sha256"] = hashlib.sha256(self.cat_csv.read_bytes()).hexdigest()
        values["inputs"]["flow_lock"]["version"] = "Flow-Lock v1"
        self.manifest.write_text(json.dumps(values))
        self.assertEqual(self._run()["matrix_inputs"]["flow_lock"]["status"], "incomplete")
        self.cat_csv.write_bytes(b"")
        values["inputs"]["flow_lock"].update(version="Flow-Lock v2", sha256=hashlib.sha256(b"").hexdigest())
        self.manifest.write_text(json.dumps(values))
        report = self._run()
        self.assertEqual(report["matrix_inputs"]["flow_lock"]["status"], "invalid")
        self.assertIn("invalid-flow-lock-catalog", {i["code"] for i in report["issues"]})

    def test_explicit_or_present_manifest_enforces_matrix_inputs(self):
        with patch.object(gate, "ROOT", self.refs):
            manifest_target = self.refs / gate.DEFAULT_MANIFEST_REL
            manifest_target.parent.mkdir(parents=True, exist_ok=True)
            manifest_target.write_text(json.dumps({"schema": gate.MANIFEST_SCHEMA, "inputs": {}}), encoding="utf-8")
            result = gate.check_package_closure(self.pkg)
            self.assertFalse(result["ok"])
            self.assertEqual(
                {issue["input"] for issue in result["issues"] if issue["code"] == "unverified-matrix-input"},
                {"flow_lock", "new_flows", "poisoned_providers", "ef31"},
            )

        manifest_target.unlink()
        explicit = gate.check_package_closure(self.pkg, manifest_path=self.refs / "missing-manifest.json")
        self.assertFalse(explicit["ok"])
        self.assertEqual(
            {issue["input"] for issue in explicit["issues"] if issue["code"] == "unverified-matrix-input"},
            {"flow_lock", "new_flows", "poisoned_providers", "ef31"},
        )

    def test_cli_preserves_read_only_result_lineage(self):
        result_id = "55555555-5555-5555-5555-555555555554"
        claimant = "66666666-6666-6666-6666-666666666666"
        other = "66666666-6666-6666-6666-666666666667"
        version = "01.01.000"
        result_version = "02.00.001"
        process_key = f"{result_id}@{result_version}"
        claimant_key = f"{claimant}@{version}"
        other_key = f"{other}@{version}"
        process = self._tidas_process_doc(result_id, [], ver=result_version)
        reference = {"@type": "process data set", "@refObjectId": result_id, "@version": result_version}
        row = {"id": result_id, "version": result_version, "json_ordered": process}
        (self.pkg / "foreground.json").write_text(json.dumps({
            "dataset_type": "process", "version": version, "uuid": "55555555-5555-5555-5555-555555555553",
        }))
        claimant_path = self.pkg / "claimant.json"
        other_path = self.pkg / "other.json"
        ref_file = self.refs / "readback.json"

        def model(model_id, *, claims_result=False, uses_provider=False):
            metadata = {"common:UUID": model_id}
            info = {"dataSetInformation": metadata}
            if claims_result:
                metadata["referenceToResultingProcess"] = reference
            if uses_provider:
                info["technology"] = {"processes": {"processInstance": {
                    "@dataSetInternalID": "0", "referenceToProcess": reference,
                }}}
            return {"lifeCycleModelDataSet": {
                "lifeCycleModelInformation": info,
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": version}},
            }}

        def verify(document, expected_issues, expected_results, *, path=ref_file):
            original = ("\n".join(json.dumps(item) for item in document) if path.suffix == ".jsonl"
                        else json.dumps(document, indent=2)).encode()
            path.write_bytes(original)
            code, report = self._run_cli(path)
            self.assertEqual(code, int(bool(expected_issues)), report["issues"])
            self.assertEqual(report["issues"], expected_issues)
            self.assertEqual(report["resulting_processes"], expected_results)
            self.assertEqual(report["summary"]["processes"], 1)
            self.assertEqual(path.read_bytes(), original)

        def mismatch(owner_key, path=ref_file):
            return {"code": "model-lineage-mismatch", "path": str(path.resolve()),
                    "process_key": process_key, "model_key": owner_key}

        claimant_path.write_text(json.dumps(model(claimant, claims_result=True)))
        other_path.write_text(json.dumps(model(other, claims_result=True)))
        verify(process, [{"code": "ambiguous-model-lineage", "path": str(ref_file.resolve()),
                          "process_key": process_key, "model_keys": [claimant_key, other_key]}],
               {process_key: [claimant_key, other_key]})

        other_path.write_text(json.dumps(model(other)))
        declared = {process_key: [claimant_key]}
        for label, stored_owner, expected in (
            ("unknown", {}, []),
            ("version without ID", {"model_version": "01.00.001"}, []),
            ("same ID, version absent", {"model_id": claimant}, []),
            ("same ID, version null", {"model_id": claimant, "model_version": None}, []),
            ("other ID, version absent", {"model_id": other}, [mismatch(other)]),
            ("other ID and version", {"model_id": other, "model_version": version}, [mismatch(other_key)]),
            ("same ID, wrong version", {"model_id": claimant, "model_version": "01.00.001"},
             [mismatch(f"{claimant}@01.00.001")]),
        ):
            with self.subTest(read_only_owner=label):
                verify({"rows": [{**row, **stored_owner}]}, expected, declared)

        jsonl = self.refs / "readbacks.jsonl"
        owned = {"data": {**row, "model_id": claimant, "model_version": version}}
        compatible = [row, {**process, "model_id": claimant}, owned]
        conflicting = [*compatible, {**row, "model_id": other, "model_version": version}]
        for snapshots, expected in ((compatible, []), (conflicting, [mismatch(other_key, jsonl)])):
            verify(snapshots, expected, declared, path=jsonl)
            verify(list(reversed(snapshots)), expected, declared, path=jsonl)

        changed_body = self._tidas_process_doc(result_id, [], ver=result_version)
        changed_body["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {"baseName": "Other body"}
        verify([row, {**row, "json_ordered": changed_body}], [
            {"code": "ambiguous-reference", "path": str(ref_file.resolve()),
             "handle": f"process/{result_id}/{result_version}"},
            {"code": "unresolved-resulting-process", "path": claimant_path.name, "process_key": process_key},
        ], {})

        member = {"id": result_id, "version": result_version, "type": "primary"}
        snapshot = {"revision": "fixture-revision", "members": [member],
                    "model": {"id": other, "version": version, "json_ordered": model(other, claims_result=True)},
                    "processes": [{**row, "model_id": other, "model_version": version}]}
        readback = {"status": "observed", "modelId": other, "version": version, "snapshot": snapshot}
        other_path.unlink()
        verify(readback, [mismatch(other_key)], declared)
        verify({"schemaVersion": 1, "operation": "dataset model result-group", "data": readback},
               [mismatch(other_key)], declared)
        verify(snapshot, [mismatch(other_key)], declared)

        # The group still binds the exact body when its row omits owner evidence.
        snapshot["processes"] = [row]
        verify(readback, [], declared)

        claimant_path.write_text(json.dumps(model(claimant, uses_provider=True)))
        other_path.write_text(json.dumps(model(other, uses_provider=True)))
        verify({**row, "model_id": other, "model_version": version}, [], {})

    def test_default_protected_index_checks_adopted_digest_even_when_catalog_is_explicit(self):
        policy = json.loads((gate.BIN_DIR.parent/".control/policy.json").read_bytes())
        protected = policy["reference_data_protection"]["active_packages"][0]
        target = self.refs/protected["local_exclusion_families_path"]
        target.parent.mkdir(parents=True)
        target.write_bytes(self.ef31_csv.read_bytes())
        with patch.object(gate, "ROOT", self.refs):
            result = gate.check_package_closure(self.pkg, catalog_path=self.cat_csv)
        self.assertIn("protected-index-missing-or-changed", {issue["code"] for issue in result["issues"]})
        self.assertFalse(result["ok"])

    def test_reference_inputs_report_wrong_hash_and_evidence_uses_demand_criteria(self):
        self.ef31_csv.write_bytes(self.ef31_csv.read_bytes() + b"\n")
        matrix = self._run()
        self.assertEqual(matrix["matrix_inputs"]["ef31"]["status"], "incomplete")
        evidence = self.pkg / "measurement.txt"
        evidence.write_text("Measured 1 kg")
        (self.pkg / "demand.json").write_text(json.dumps({
            "verification_kind": "evidence",
            "acceptance_criteria": "Provide the measurement record",
            "evidence": [{"path": evidence.name, "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest()}],
        }))
        self.assertTrue(self._run()["ok"])
        evidence.write_text("Changed")
        self.assertFalse(self._run()["ok"])

    def test_rejects_dangling_banned_poisoned_ef31_and_unit_mismatch(self):
        (self.pkg / "bad_proc.json").write_text(
            json.dumps(
                {
                    "dataset_type": "process",
                    "uuid": "ef31ef31-0000-0000-0000-000000000001",
                    "version": "01.01.000",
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
                    "version": "01.01.000",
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
                    "version": "01.01.000",
                    "model_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "model_version": "01.01.000",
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
                    "version": "01.01.000",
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

    def _tidas_process_doc(self, uuid_val: str, exchanges: list[dict], *, ver: str = "01.01.000") -> dict:
        return {
            "processDataSet": {
                "processInformation": {
                    "dataSetInformation": {"common:UUID": uuid_val},
                    "quantitativeReference": {"referenceToReferenceFlow": "0"},
                },
                "modellingAndValidation": {
                    "LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"}
                },
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": ver}
                },
                "exchanges": {"exchange": exchanges},
            }
        }

    def _tidas_flow_doc(
        self,
        uuid_val: str,
        fp_uuid: str,
        name_en: str = "Target chemical",
        *,
        ver: str = "01.01.000",
        flow_type: str = "Product flow",
    ) -> dict:
        return {
            "flowDataSet": {
                "flowInformation": {
                    "dataSetInformation": {
                        "common:UUID": uuid_val,
                        "name": {"baseName": [{"@xml:lang": "zh", "#text": "工业测试流"}, {"@xml:lang": "en", "#text": name_en}]},
                    },
                    "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                },
                "flowProperties": {
                    "flowProperty": {
                        "@dataSetInternalID": "0",
                        "meanValue": "1.0",
                        "referenceToFlowPropertyDataSet": {
                            "@type": "flow property data set",
                            "@refObjectId": fp_uuid,
                            "@version": "03.00.003",
                        },
                    }
                },
                "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": flow_type}},
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": ver}
                },
            }
        }

    def test_real_tidas_process_with_ef31_elementary_flows_passes(self):
        ef31_full = self.refs / "ef31_full.csv"
        self._write_csv(
            ef31_full,
            [
                {"dataset_type": "flows", "uuid": "fe0acd60-3ddc-11dd-ac4b-0050c2490048"},
            ],
        )

        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-W1-060",
                    "target_type": "flow",
                    "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "canonical_flow_id": "cf_target_chem",
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "source.json").write_text(json.dumps({"sourceDataSet": {"sourceInformation": {}}}), encoding="utf-8")
        (self.pkg / "console_action_needed.json").write_text(json.dumps({"demand_id": "P2-W1-060"}), encoding="utf-8")
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111111",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "11111111-1111-1111-1111-111111111111",
                        "@version": "01.00.000",
                    },
                },
                {
                    "@dataSetInternalID": "1",
                    "exchangeDirection": "Input",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "22222222-2222-2222-2222-222222222222",
                        "@version": "01.00.000",
                    },
                },
                {
                    "@dataSetInternalID": "2",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "fe0acd60-3ddc-11dd-ac4b-0050c2490048",
                        "@version": "03.00.004",
                    },
                },
            ],
        )
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")

        # 1) Without --reference-documents: EF 3.1 fallback passes
        report = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
        )
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["processes"], 1)
        self.assertEqual(report["summary"]["reference_flows_loaded"], 0)
        self.assertEqual(report["summary"]["checked_tech_exchanges"], 2)
        self.assertEqual(report["summary"]["checked_elementary_exchanges"], 1)

        # 2) With --reference-documents envelope: also passes without false EF 3.1 mutation
        ref_docs = self.refs / "reference-documents.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        self._tidas_flow_doc(
                            "fe0acd60-3ddc-11dd-ac4b-0050c2490048",
                            "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "sulfur dioxide",
                            ver="03.00.004",
                            flow_type="Elementary flow",
                        ),
                        self._tidas_flow_doc(
                            "11111111-1111-1111-1111-111111111111",
                            "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "Target chemical",
                            ver="01.00.000",
                            flow_type="Product flow",
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        report_ref = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
            reference_documents_paths=[ref_docs],
        )
        self.assertTrue(report_ref["ok"], report_ref["issues"])
        self.assertEqual(report_ref["summary"]["reference_flows_loaded"], 2)
        self.assertEqual(report_ref["summary"]["checked_tech_exchanges"], 2)
        self.assertEqual(report_ref["summary"]["checked_elementary_exchanges"], 1)

    def test_reference_documents_elementary_verification_and_fallback_boundaries(self):
        ef31_full = self.refs / "ef31_full.csv"
        self._write_csv(
            ef31_full,
            [
                {"dataset_type": "flows", "uuid": "ef310000-0000-4000-8000-000000000001"},
            ],
        )
        non_ef31_elem_uuid = "0006a87e-e928-3841-a8b5-a06ec99f9bbf"
        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-W1-060",
                    "target_type": "flow",
                    "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "canonical_flow_id": "cf_target_chem",
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "aaaa1111-1111-4111-8111-111111111112",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "11111111-1111-1111-1111-111111111111",
                                "@version": "01.00.000",
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": non_ef31_elem_uuid,
                                "@version": "00.00.001",
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )

        # Without --reference-documents, non-EF-3.1 00.00.001 flow is rejected (no blind bypass list)
        no_ref = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
        )
        self.assertFalse(no_ref["ok"])
        self.assertEqual([i["code"] for i in no_ref["issues"]], ["unresolved-tech-exchange"])

        # Auto-loaded pkg/reference-documents.json proving Elementary flow passes cleanly
        (self.pkg / "reference-documents.json").write_text(
            json.dumps(
                {
                    "documents": [
                        self._tidas_flow_doc(
                            non_ef31_elem_uuid,
                            "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "Legacy elementary emission",
                            ver="00.00.001",
                            flow_type="Elementary flow",
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        auto_ok = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
        )
        self.assertTrue(auto_ok["ok"], auto_ok["issues"])
        self.assertEqual(auto_ok["summary"]["reference_flows_loaded"], 1)
        self.assertEqual(auto_ok["summary"]["checked_elementary_exchanges"], 1)

        # Directory reference-documents & EF 3.1 Product flow must NOT fall back to elementary
        (self.pkg / "reference-documents.json").unlink()
        (self.pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "aaaa1111-1111-4111-8111-111111111112",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "11111111-1111-1111-1111-111111111111",
                                "@version": "01.00.000",
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Input",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "ef310000-0000-4000-8000-000000000001",
                                "@version": "03.00.003",
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )
        ref_dir = self.refs / "ref-flows"
        ref_dir.mkdir()
        # Mismatched unit on catalog flow (Volume m3 vs kg) + EF 3.1 UUID that is Product flow
        (ref_dir / "target.json").write_text(
            json.dumps(
                self._tidas_flow_doc(
                    "11111111-1111-1111-1111-111111111111",
                    "93a60a56-a3c8-22da-a746-0800200c9a66",
                    "Target chemical",
                    ver="01.00.000",
                    flow_type="Product flow",
                )
            ),
            encoding="utf-8",
        )
        (ref_dir / "ef_prod.json").write_text(
            json.dumps(
                self._tidas_flow_doc(
                    "ef310000-0000-4000-8000-000000000001",
                    "93a60a56-a3c8-11da-a746-0800200b9a66",
                    "EF31 Product",
                    ver="03.00.003",
                    flow_type="Product flow",
                )
            ),
            encoding="utf-8",
        )
        dir_bad = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
            reference_documents_paths=[ref_dir],
        )
        self.assertFalse(dir_bad["ok"])
        self.assertEqual(dir_bad["summary"]["reference_flows_loaded"], 2)
        codes = {i["code"] for i in dir_bad["issues"]}
        self.assertIn("exchange-unit-mismatch", codes)
        self.assertIn("unresolved-tech-exchange", codes)

        with self.assertRaises(FileNotFoundError):
            gate.check_package_closure(
                self.pkg,
                catalog_path=self.cat_csv,
                new_flows_path=self.new_csv,
                poisoned_path=self.poisoned_csv,
                ef31_path=ef31_full,
                reference_documents_paths=[self.refs / "does-not-exist.json"],
            )

    def test_real_tidas_net_new_kg_flow_and_held_m3_rejection(self):
        cat_held = self.refs / "catalog_held.csv"
        self._write_csv(
            cat_held,
            [
                *CATALOG_ROWS,
                {
                    "canonical_flow_id": "cf_phosphoric_acid_74839d",
                    "final_flow_key": "TO_CREATE_IN_DW:cf_phosphoric_acid_74839d",
                    "closure_status": "TO_BUILD",
                    "locked_ref_unit": "kg",
                    "name_zh_clean": "工业级磷酸",
                    "name_en_clean": "Phosphoric acid",
                },
            ],
        )
        new_held = self.refs / "new_held.csv"
        self._write_csv(
            new_held,
            [
                {
                    "canonical_flow_id": "cf_phosphoric_acid_74839d",
                    "name_zh_clean": "工业级磷酸",
                    "name_en_clean": "Phosphoric acid",
                    "notes": "TO_CREATE_IN_DW (Post-Phase1 HELD_M3): replaces dirty m3 flow 74839d3b-e031-4551-81f5-a9c0aa852515@01.01.000; author clean kg Flow + Process",
                }
            ],
        )
        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-W1-039",
                    "target_type": "flow",
                    "target_ref": "TO_CREATE_IN_DW:cf_phosphoric_acid_74839d",
                    "canonical_flow_id": "cf_phosphoric_acid_74839d",
                }
            ),
            encoding="utf-8",
        )
        new_flow_uuid = "3d58da88-b639-49c7-b539-5d57b6ea730e"
        (self.pkg / "flow_new.json").write_text(
            json.dumps(self._tidas_flow_doc(new_flow_uuid, "93a60a56-a3c8-11da-a746-0800200b9a66", "Phosphoric acid")),
            encoding="utf-8",
        )
        (self.pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "f36807dc-0705-46f8-a050-8115e09f5b63",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": new_flow_uuid,
                                "@version": "01.01.000",
                            },
                        }
                    ],
                )
            ),
            encoding="utf-8",
        )
        ok_rep = gate.check_package_closure(
            self.pkg,
            catalog_path=cat_held,
            new_flows_path=new_held,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )
        self.assertTrue(ok_rep["ok"], ok_rep["issues"])

        # Wrong unit (Volume m3) on the newly authored flow must fail target-unit-mismatch
        (self.pkg / "flow_new.json").write_text(
            json.dumps(self._tidas_flow_doc(new_flow_uuid, "93a60a56-a3c8-22da-a746-0800200c9a66", "Phosphoric acid")),
            encoding="utf-8",
        )
        bad_unit = gate.check_package_closure(
            self.pkg,
            catalog_path=cat_held,
            new_flows_path=new_held,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )
        self.assertIn("target-unit-mismatch", {i["code"] for i in bad_unit["issues"]})

        # Referencing legacy HELD_M3 UUID must fail with explicit forbidden-held-m3-flow
        (self.pkg / "flow_new.json").write_text(
            json.dumps(self._tidas_flow_doc(new_flow_uuid, "93a60a56-a3c8-11da-a746-0800200b9a66", "Phosphoric acid")),
            encoding="utf-8",
        )
        (self.pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "f36807dc-0705-46f8-a050-8115e09f5b63",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "74839d3b-e031-4551-81f5-a9c0aa852515",
                                "@version": "01.01.000",
                            },
                        }
                    ],
                )
            ),
            encoding="utf-8",
        )
        bad_m3 = gate.check_package_closure(
            self.pkg,
            catalog_path=cat_held,
            new_flows_path=new_held,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )
        self.assertIn("forbidden-held-m3-flow", {i["code"] for i in bad_m3["issues"]})

    def test_real_tidas_ef31_mutation_is_caught_via_common_uuid(self):
        ef31_full = self.refs / "ef31_full.csv"
        self._write_csv(ef31_full, [{"dataset_type": "flows", "uuid": "fe0acd60-3ddc-11dd-ac4b-0050c2490048"}])
        (self.pkg / "ef_mut.json").write_text(
            json.dumps(self._tidas_flow_doc("fe0acd60-3ddc-11dd-ac4b-0050c2490048", "93a60a56-a3c8-11da-a746-0800200b9a66", "SO2", ver="03.00.004")),
            encoding="utf-8",
        )
        rep = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=ef31_full,
        )
        self.assertIn("ef31-protected-mutation", {i["code"] for i in rep["issues"]})

    def test_bilingual_name_parity_and_duplicate_segment_rejected(self):
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111121",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "11111111-1111-1111-1111-111111111111",
                        "@version": "01.00.000",
                    },
                }
            ],
        )
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": [
                {"@xml:lang": "zh", "#text": "废铝熔化和铸锭 ; 再生铝锭 ; 新铝废料"},
                {"@xml:lang": "en", "#text": "Scrap Aluminum Melting and Ingot Casting"},
            ],
            "treatmentStandardsRoutes": {"@xml:lang": "en", "#text": "Production mix, at plant"},
            "mixAndLocationTypes": {"@xml:lang": "en", "#text": "Production mix, at plant"},
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep = self._run()
        self.assertFalse(rep["ok"])
        codes = {i["code"] for i in rep["issues"]}
        self.assertIn("name-segment-language-mismatch", codes)
        self.assertIn("duplicate-name-segment", codes)

    def test_en_chinese_and_fullwidth_punctuation_rejected_with_external_ref_exemption(self):
        new_flow_uuid = "3d58da88-b639-49c7-b539-5d57b6ea730e"
        flow_doc = self._tidas_flow_doc(new_flow_uuid, "93a60a56-a3c8-11da-a746-0800200b9a66", "Acid（98%）")
        flow_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["treatmentStandardsRoutes"] = [
            {"@xml:lang": "zh", "#text": "工业级"},
            {"@xml:lang": "en", "#text": "Industrial grade 含中文"},
        ]
        (self.pkg / "flow_new.json").write_text(json.dumps(flow_doc), encoding="utf-8")
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111122",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": new_flow_uuid,
                        "@version": "01.01.000",
                    },
                },
                {
                    "@dataSetInternalID": "1",
                    "exchangeDirection": "Input",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "22222222-2222-2222-2222-222222222222",
                        "@version": "01.00.000",
                        "common:shortDescription": [
                            {"@xml:lang": "zh", "#text": "中国电力"},
                            {"@xml:lang": "en", "#text": "Electricity CN（legacy fullwidth）"},
                        ],
                    },
                },
            ],
        )
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": [
                {"@xml:lang": "zh", "#text": "工业级测试化学品"},
                {"@xml:lang": "en", "#text": "Industrial chemical，test"},
            ]
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep = self._run()
        self.assertFalse(rep["ok"])
        codes = {i["code"] for i in rep["issues"]}
        self.assertIn("en-contains-chinese", codes)
        self.assertIn("en-contains-fullwidth-punctuation", codes)

        # Now fix author fields while keeping legacy fullwidth punctuation ONLY in external catalog Flow shortDescription
        clean_flow = self._tidas_flow_doc(new_flow_uuid, "93a60a56-a3c8-11da-a746-0800200b9a66", "Phosphoric acid")
        (self.pkg / "flow_new.json").write_text(json.dumps(clean_flow), encoding="utf-8")
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": [
                {"@xml:lang": "zh", "#text": "工业级磷酸"},
                {"@xml:lang": "en", "#text": "Phosphoric acid"},
            ]
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-W1-TEST",
                    "target_type": "flow",
                    "target_ref": "TO_CREATE_IN_DW:cf_authorized_new",
                    "canonical_flow_id": "cf_authorized_new",
                }
            ),
            encoding="utf-8",
        )
        cat2 = self.refs / "cat_auth.csv"
        self._write_csv(
            cat2,
            [
                *CATALOG_ROWS,
                {
                    "canonical_flow_id": "cf_authorized_new",
                    "final_flow_key": "TO_CREATE_IN_DW:cf_authorized_new",
                    "closure_status": "TO_BUILD",
                    "locked_ref_unit": "kg",
                    "name_zh_clean": "授权净新流",
                    "name_en_clean": "Phosphoric acid",
                },
            ],
        )
        rep_clean = gate.check_package_closure(
            self.pkg,
            catalog_path=cat2,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )
        self.assertTrue(rep_clean["ok"], rep_clean["issues"])

    def test_zh_missing_chinese_and_untranslated_boilerplate_rejected_while_technical_acronyms_pass(self):
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111123",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "11111111-1111-1111-1111-111111111111",
                        "@version": "01.00.000",
                    },
                }
            ],
        )
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": [
                {"@xml:lang": "zh", "#text": "废铝熔化；Production mix, at plant"},
                {"@xml:lang": "en", "#text": "Scrap aluminum melting"},
            ],
            "mixAndLocationTypes": [
                {"@xml:lang": "zh", "#text": "Production mix, at plant"},
                {"@xml:lang": "en", "#text": "Production mix, at plant"},
            ],
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep = self._run()
        self.assertFalse(rep["ok"])
        codes = {i["code"] for i in rep["issues"]}
        self.assertIn("zh-contains-untranslated-english", codes)
        self.assertIn("zh-missing-chinese", codes)

        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": [
                {"@xml:lang": "zh", "#text": "多晶硅；GB/T 2091-2008，纯度99.9999%（6N），HDPE防渗，11.0 MPaG"},
                {"@xml:lang": "en", "#text": "Polycrystalline silicon, 6N purity"},
            ],
            "mixAndLocationTypes": [
                {"@xml:lang": "zh", "#text": "生产混合，在工厂"},
                {"@xml:lang": "en", "#text": "Production mix, at plant"},
            ],
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep_ok = self._run()
        self.assertTrue(rep_ok["ok"], rep_ok["issues"])

    def test_single_language_english_candidate_passes_parity(self):
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111124",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "11111111-1111-1111-1111-111111111111",
                        "@version": "01.00.000",
                    },
                }
            ],
        )
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["name"] = {
            "baseName": {"@xml:lang": "en", "#text": "Target chemical"},
            "treatmentStandardsRoutes": {"@xml:lang": "en", "#text": "Contact process"},
            "mixAndLocationTypes": {"@xml:lang": "en", "#text": "Production mix, at plant"},
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep = self._run()
        self.assertTrue(rep["ok"], rep["issues"])

    def test_exchange_general_comment_500_char_limit_enforced_while_dataset_comment_exempt(self):
        proc = self._tidas_process_doc(
            "aaaa1111-1111-4111-8111-111111111125",
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "generalComment": {"@xml:lang": "en", "#text": "x" * 501},
                    "referenceToFlowDataSet": {
                        "@type": "flow data set",
                        "@refObjectId": "11111111-1111-1111-1111-111111111111",
                        "@version": "01.00.000",
                    },
                }
            ],
        )
        proc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"] = {
            "@xml:lang": "en",
            "#text": "Dataset-level free text description. " * 40,
        }
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep = self._run()
        self.assertFalse(rep["ok"])
        self.assertEqual([i["code"] for i in rep["issues"]], ["exchange-general-comment-too-long"])

        proc["processDataSet"]["exchanges"]["exchange"][0]["generalComment"]["#text"] = "x" * 500
        (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        rep_ok = self._run()
        self.assertTrue(rep_ok["ok"], rep_ok["issues"])

    def test_dataset_version_rules_canonical_initial_and_predecessor_increment(self):
        def write_proc_with_version(ver: str, pred_ver: str | None = None):
            proc = self._tidas_process_doc(
                "aaaa1111-1111-4111-8111-111111111126",
                [
                    {
                        "@dataSetInternalID": "0",
                        "exchangeDirection": "Output",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": "11111111-1111-1111-1111-111111111111",
                            "@version": "01.00.000",
                        },
                    }
                ],
                ver=ver,
            )
            if pred_ver is not None:
                pub = proc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]
                pub["common:referenceToPrecedingDataSetVersion"] = {
                    "@type": "process data set",
                    "@refObjectId": "aaaa1111-1111-4111-8111-111111111126",
                    "@version": pred_ver,
                }
            (self.pkg / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
            return self._run()

        for bad_ver in ("00.00.000", "00.00.001"):
            rep = write_proc_with_version(bad_ver)
            self.assertEqual([i["code"] for i in rep["issues"]], ["forbidden-dataset-version"])

        rep_non_canon = write_proc_with_version("01.00.000")
        self.assertEqual([i["code"] for i in rep_non_canon["issues"]], ["non-canonical-initial-version"])

        rep_ok_init = write_proc_with_version("01.01.000")
        self.assertTrue(rep_ok_init["ok"], rep_ok_init["issues"])

        rep_ok_rev = write_proc_with_version("01.01.001", pred_ver="01.01.000")
        self.assertTrue(rep_ok_rev["ok"], rep_ok_rev["issues"])

        rep_bad_rev = write_proc_with_version("01.01.000", pred_ver="01.01.000")
        self.assertEqual([i["code"] for i in rep_bad_rev["issues"]], ["version-not-greater-than-predecessor"])

    def _semantic_flow_doc(
        self,
        uuid_val: str,
        fp_uuid: str,
        *,
        fp_ver: str = "03.00.003",
        short_desc=None,
        name_flow_props=None,
        extra_fps: list[dict] | None = None,
        base_name_zh: str = "语义校验测试流",
        base_name_en: str = "Semantic validation flow",
    ) -> dict:
        doc = self._tidas_flow_doc(uuid_val, fp_uuid, base_name_en)
        fds = doc["flowDataSet"]
        name_obj = fds["flowInformation"]["dataSetInformation"]["name"]
        name_obj["baseName"] = [
            {"@xml:lang": "zh", "#text": base_name_zh},
            {"@xml:lang": "en", "#text": base_name_en},
        ]
        if name_flow_props is not None:
            name_obj["flowProperties"] = name_flow_props
        primary_fp = fds["flowProperties"]["flowProperty"]
        primary_fp["referenceToFlowPropertyDataSet"]["@version"] = fp_ver
        if short_desc is not None:
            primary_fp["referenceToFlowPropertyDataSet"]["common:shortDescription"] = short_desc
        if extra_fps:
            fds["flowProperties"]["flowProperty"] = [primary_fp, *extra_fps]
        return doc

    def test_ilcd_flow_property_uuid_unit_mapping_and_radioactivity_guard(self):
        expected = {
            "93a60a56-a3c8-11da-a746-0800200b9a66": "kg",
            "93a60a56-a3c8-22da-a746-0800200c9a66": "m3",
            "93a60a56-a3c8-11da-a746-0800200c9a66": "MJ",
            "93a60a56-a3c8-14da-a746-0800200c9a66": "MJ",
            "93a60a56-a3c8-19da-a746-0800200c9a66": "m2",
            "93a60a56-a3c8-21da-a746-0800200c9a66": "m2*a",
            "01846770-4cfe-4a25-8ad9-919d8d378345": "Item(s)",
            "838aaa20-0117-11db-92e3-0800200c9a66": "t*km",
            "838aaa23-0117-11db-92e3-0800200c9a66": "m",
            "93a60a56-a3c8-17da-a746-0800200c9a66": "kBq",
        }
        for fp_uuid, unit in expected.items():
            self.assertEqual(gate.ILCD_FP_UUID_TO_UNIT.get(fp_uuid), unit)
            doc = self._semantic_flow_doc(
                "3d58da88-b639-49c7-b539-5d57b6ea7301",
                fp_uuid,
                short_desc=[{"@xml:lang": "en", "#text": "Length"}],
            )
            self.assertEqual(gate._extract_tidas_flow_ref_unit(doc["flowDataSet"]), unit)
        self.assertNotEqual(gate.ILCD_FP_UUID_TO_UNIT["93a60a56-a3c8-17da-a746-0800200c9a66"], "m")

    def test_flow_property_semantic_consistency_all_eight_standard_units_pass(self):
        standard_cases = [
            (
                "kg",
                "93a60a56-a3c8-11da-a746-0800200b9a66",
                "03.00.003",
                [{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
                [{"@xml:lang": "zh", "#text": "质量计量（kg）"}, {"@xml:lang": "en", "#text": "Mass basis (kg)"}],
            ),
            (
                "m3",
                "93a60a56-a3c8-22da-a746-0800200c9a66",
                "03.00.003",
                [{"@xml:lang": "zh", "#text": "体积"}, {"@xml:lang": "en", "#text": "Volume"}],
                [{"@xml:lang": "zh", "#text": "体积计量（m3）"}, {"@xml:lang": "en", "#text": "Volume basis (m3)"}],
            ),
            (
                "MJ",
                "93a60a56-a3c8-11da-a746-0800200c9a66",
                "03.00.003",
                [{"@xml:lang": "zh", "#text": "净热值"}, {"@xml:lang": "en", "#text": "Net calorific value"}],
                [
                    {"@xml:lang": "zh", "#text": "净热值计量（MJ）"},
                    {"@xml:lang": "en", "#text": "Net calorific value basis (MJ)"},
                ],
            ),
            (
                "m2",
                "93a60a56-a3c8-19da-a746-0800200c9a66",
                "03.00.003",
                [{"@xml:lang": "zh", "#text": "面积"}, {"@xml:lang": "en", "#text": "Area"}],
                [{"@xml:lang": "zh", "#text": "面积计量（m2）"}, {"@xml:lang": "en", "#text": "Area basis (m2)"}],
            ),
            (
                "m2*a",
                "93a60a56-a3c8-21da-a746-0800200c9a66",
                "03.00.003",
                [{"@xml:lang": "zh", "#text": "面积乘以时间"}, {"@xml:lang": "en", "#text": "Area * time"}],
                [{"@xml:lang": "zh", "#text": "面积时间计量（m2*a）"}, {"@xml:lang": "en", "#text": "Area-time basis (m2*a)"}],
            ),
            (
                "Item(s)",
                "01846770-4cfe-4a25-8ad9-919d8d378345",
                "03.00.004",
                [{"@xml:lang": "zh", "#text": "物品数量"}, {"@xml:lang": "en", "#text": "Number of items"}],
                [{"@xml:lang": "zh", "#text": "件数计量（Item(s)）"}, {"@xml:lang": "en", "#text": "Item count basis (Item(s))"}],
            ),
            (
                "t*km",
                "838aaa20-0117-11db-92e3-0800200c9a66",
                "03.00.000",
                [
                    {"@xml:lang": "zh", "#text": "货物运输（质量×距离）"},
                    {"@xml:lang": "en", "#text": "Goods transport (mass*distance)"},
                ],
                [
                    {"@xml:lang": "zh", "#text": "货物周转量计量（t*km）"},
                    {"@xml:lang": "en", "#text": "Goods transport basis (t*km)"},
                ],
            ),
            (
                "m",
                "838aaa23-0117-11db-92e3-0800200c9a66",
                "03.00.000",
                [{"@xml:lang": "zh", "#text": "长度"}, {"@xml:lang": "en", "#text": "Length"}],
                [{"@xml:lang": "zh", "#text": "长度计量（m）"}, {"@xml:lang": "en", "#text": "Length basis (m)"}],
            ),
        ]

        for idx, (unit, fp_uuid, fp_ver, short_desc, name_fps) in enumerate(standard_cases):
            flow_uuid = f"3d58da88-b639-49c7-b539-5d57b6ea73{idx:02x}"
            flow_doc = self._semantic_flow_doc(
                flow_uuid,
                fp_uuid,
                fp_ver=fp_ver,
                short_desc=short_desc,
                name_flow_props=name_fps,
            )
            self.assertEqual(check_native_dataset_hygiene(flow_doc, f"flow_{idx}.json"), [], unit)

            case_dir = self.root / f"pkg_unit_{idx}"
            case_dir.mkdir(parents=True, exist_ok=True)
            cat_path = case_dir / "refs_catalog.csv"
            new_path = case_dir / "refs_new.csv"
            cid = f"cf_unit_ok_{idx}"
            self._write_csv(
                cat_path,
                [
                    *CATALOG_ROWS,
                    {
                        "canonical_flow_id": cid,
                        "final_flow_key": f"TO_CREATE_IN_DW:{cid}",
                        "closure_status": "TO_BUILD",
                        "locked_ref_unit": unit,
                        "name_zh_clean": "语义校验测试流",
                        "name_en_clean": "Semantic validation flow",
                    },
                ],
            )
            self._write_csv(
                new_path,
                [{"canonical_flow_id": cid, "name_zh_clean": "语义校验测试流", "name_en_clean": "Semantic validation flow"}],
            )
            pkg_dir = case_dir / "pkg"
            pkg_dir.mkdir()
            (pkg_dir / "demand.json").write_text(
                json.dumps(
                    {
                        "demand_id": f"P2-UNIT-{idx}",
                        "target_type": "flow",
                        "target_ref": f"TO_CREATE_IN_DW:{cid}",
                        "canonical_flow_id": cid,
                    }
                ),
                encoding="utf-8",
            )
            (pkg_dir / "flow.json").write_text(json.dumps(flow_doc), encoding="utf-8")
            (pkg_dir / "proc.json").write_text(
                json.dumps(
                    self._tidas_process_doc(
                        f"f36807dc-0705-46f8-a050-8115e09f5b{idx:02x}",
                        [
                            {
                                "@dataSetInternalID": "0",
                                "exchangeDirection": "Output",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": flow_uuid,
                                    "@version": "01.01.000",
                                },
                            }
                        ],
                    )
                ),
                encoding="utf-8",
            )
            rep = gate.check_package_closure(
                pkg_dir,
                catalog_path=cat_path,
                new_flows_path=new_path,
                poisoned_path=self.poisoned_csv,
                ef31_path=self.ef31_csv,
            )
            self.assertTrue(rep["ok"], (unit, rep["issues"]))

        # Gross calorific value (MJ), valid Radioactivity (kBq), multi-property flow, and technical specs
        gcv_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73aa",
            "93a60a56-a3c8-14da-a746-0800200c9a66",
            short_desc=[{"@xml:lang": "zh", "#text": "总热值"}, {"@xml:lang": "en", "#text": "Gross calorific value"}],
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "总热值计量（MJ）"},
                {"@xml:lang": "en", "#text": "Gross calorific value basis (MJ)"},
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(gcv_doc, "gcv.json"), [])

        rad_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73ab",
            "93a60a56-a3c8-17da-a746-0800200c9a66",
            short_desc=[{"@xml:lang": "zh", "#text": "放射性"}, {"@xml:lang": "en", "#text": "Radioactivity"}],
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "放射性计量（kBq）"},
                {"@xml:lang": "en", "#text": "Radioactivity basis (kBq)"},
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(rad_doc, "rad.json"), [])

        multi_and_spec_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73ac",
            "93a60a56-a3c8-11da-a746-0800200b9a66",
            short_desc=[{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "净热值 42 MJ/kg，质量计量（kg）"},
                {"@xml:lang": "en", "#text": "Net calorific value 42 MJ/kg, mass basis (kg)"},
            ],
            extra_fps=[
                {
                    "@dataSetInternalID": "1",
                    "meanValue": "0.0012",
                    "referenceToFlowPropertyDataSet": {
                        "@type": "flow property data set",
                        "@refObjectId": "93a60a56-a3c8-22da-a746-0800200c9a66",
                        "@version": "03.00.003",
                        "common:shortDescription": [
                            {"@xml:lang": "zh", "#text": "体积"},
                            {"@xml:lang": "en", "#text": "Volume"},
                        ],
                    },
                }
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(multi_and_spec_doc, "multi.json"), [])

        spec_only_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73ad",
            "93a60a56-a3c8-11da-a746-0800200b9a66",
            short_desc={"@xml:lang": "en", "#text": "Mass"},
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "纯度 98%（质量计），密度 1.2 kg/m3"},
                {"@xml:lang": "en", "#text": "Purity 98% by mass, density 1.2 kg/m3"},
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(spec_only_doc, "spec.json"), [])

    def test_flow_property_length_misbound_to_radioactivity_uuid_rejected(self):
        flow_uuid = "3d58da88-b639-49c7-b539-5d57b6ea73e1"
        bad_rad_uuid = "93a60a56-a3c8-17da-a746-0800200c9a66"
        bad_flow = self._semantic_flow_doc(
            flow_uuid,
            bad_rad_uuid,
            short_desc=[{"@xml:lang": "zh", "#text": "长度"}, {"@xml:lang": "en", "#text": "Length"}],
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "长度计量（m）"},
                {"@xml:lang": "en", "#text": "Length basis (m)"},
            ],
            base_name_zh="海底电缆",
            base_name_en="Submarine cable",
        )
        issues = check_native_dataset_hygiene(bad_flow, "bad_length.json")
        self.assertEqual(len(issues), 4)
        self.assertTrue(all(i["code"] == "flow-property-semantic-mismatch" for i in issues))
        self.assertEqual({i["declared_unit"] for i in issues}, {"m"})
        self.assertEqual({i["actual_unit"] for i in issues}, {"kBq"})
        self.assertEqual(
            {i["source_field"] for i in issues},
            {"referenceToFlowPropertyDataSet.common:shortDescription", "name.flowProperties"},
        )

        # Full package closure gate must reject with flow-property-semantic-mismatch AND target-unit-mismatch
        cat_m = self.refs / "catalog_m.csv"
        self._write_csv(
            cat_m,
            [
                *CATALOG_ROWS,
                {
                    "canonical_flow_id": "cf_authorized_new",
                    "final_flow_key": "TO_CREATE_IN_DW:cf_authorized_new",
                    "closure_status": "TO_BUILD",
                    "locked_ref_unit": "m",
                    "name_zh_clean": "海底电缆",
                    "name_en_clean": "Submarine cable",
                },
            ],
        )
        (self.pkg / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": "P2-F003",
                    "target_type": "flow",
                    "target_ref": "TO_CREATE_IN_DW:cf_authorized_new",
                    "canonical_flow_id": "cf_authorized_new",
                }
            ),
            encoding="utf-8",
        )
        (self.pkg / "flow_bad_len.json").write_text(json.dumps(bad_flow), encoding="utf-8")
        (self.pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "f36807dc-0705-46f8-a050-8115e09f5bf1",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": flow_uuid,
                                "@version": "01.01.000",
                            },
                        }
                    ],
                )
            ),
            encoding="utf-8",
        )
        rep = gate.check_package_closure(
            self.pkg,
            catalog_path=cat_m,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
        )
        self.assertFalse(rep["ok"])
        codes = {i["code"] for i in rep["issues"]}
        self.assertIn("flow-property-semantic-mismatch", codes)
        self.assertIn("target-unit-mismatch", codes)

        # Interception when ONLY shortDescription or ONLY name.flowProperties declares Length/(m)
        only_sd = self._semantic_flow_doc(
            flow_uuid,
            bad_rad_uuid,
            short_desc={"@xml:lang": "en", "#text": "Length"},
        )
        self.assertEqual(
            [i["code"] for i in check_native_dataset_hygiene(only_sd, "only_sd.json")],
            ["flow-property-semantic-mismatch"],
        )
        only_name = self._semantic_flow_doc(
            flow_uuid,
            bad_rad_uuid,
            name_flow_props=[
                {"@xml:lang": "zh", "#text": "单维计量（m）"},
                {"@xml:lang": "en", "#text": "Unit basis (m)"},
            ],
        )
        only_name_issues = check_native_dataset_hygiene(only_name, "only_name.json")
        self.assertEqual(len(only_name_issues), 2)
        self.assertTrue(all(i["code"] == "flow-property-semantic-mismatch" for i in only_name_issues))

    def test_flow_property_known_unit_uuid_mismatches_rejected(self):
        mass_uuid = "93a60a56-a3c8-11da-a746-0800200b9a66"
        ncv_uuid = "93a60a56-a3c8-11da-a746-0800200c9a66"
        gcv_uuid = "93a60a56-a3c8-14da-a746-0800200c9a66"
        area_uuid = "93a60a56-a3c8-19da-a746-0800200c9a66"
        area_time_uuid = "93a60a56-a3c8-21da-a746-0800200c9a66"
        length_uuid = "838aaa23-0117-11db-92e3-0800200c9a66"

        mismatch_cases = [
            (
                "mass_with_ncv_uuid",
                ncv_uuid,
                [{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
                [{"@xml:lang": "zh", "#text": "质量计量（kg）"}, {"@xml:lang": "en", "#text": "Mass basis (kg)"}],
            ),
            (
                "volume_with_mass_uuid",
                mass_uuid,
                [{"@xml:lang": "zh", "#text": "体积"}, {"@xml:lang": "en", "#text": "Volume"}],
                [{"@xml:lang": "zh", "#text": "体积计量（m3）"}, {"@xml:lang": "en", "#text": "Volume basis (m3)"}],
            ),
            (
                "area_with_area_time_uuid",
                area_time_uuid,
                [{"@xml:lang": "zh", "#text": "面积"}, {"@xml:lang": "en", "#text": "Area"}],
                [{"@xml:lang": "zh", "#text": "面积计量（m2）"}, {"@xml:lang": "en", "#text": "Area basis (m2)"}],
            ),
            (
                "area_time_with_area_uuid",
                area_uuid,
                [{"@xml:lang": "zh", "#text": "面积乘以时间"}, {"@xml:lang": "en", "#text": "Area * time"}],
                [{"@xml:lang": "zh", "#text": "面积时间计量（m2*a）"}, {"@xml:lang": "en", "#text": "Area-time basis (m2*a)"}],
            ),
            (
                "ncv_with_gcv_uuid",
                gcv_uuid,
                [{"@xml:lang": "zh", "#text": "净热值"}, {"@xml:lang": "en", "#text": "Net calorific value"}],
                None,
            ),
            (
                "gcv_with_ncv_uuid",
                ncv_uuid,
                [{"@xml:lang": "zh", "#text": "总热值"}, {"@xml:lang": "en", "#text": "Gross calorific value"}],
                None,
            ),
            (
                "energy_mj_with_mass_uuid",
                mass_uuid,
                None,
                [{"@xml:lang": "zh", "#text": "能量计量（MJ）"}, {"@xml:lang": "en", "#text": "Energy basis (MJ)"}],
            ),
            (
                "items_with_mass_uuid",
                mass_uuid,
                [{"@xml:lang": "zh", "#text": "物品数量"}, {"@xml:lang": "en", "#text": "Number of items"}],
                [{"@xml:lang": "zh", "#text": "件数计量（Item(s)）"}, {"@xml:lang": "en", "#text": "Item count basis (Item(s))"}],
            ),
            (
                "goods_transport_with_length_uuid",
                length_uuid,
                [
                    {"@xml:lang": "zh", "#text": "货物运输（质量×距离）"},
                    {"@xml:lang": "en", "#text": "Goods transport (mass*distance)"},
                ],
                [
                    {"@xml:lang": "zh", "#text": "货物周转量计量（t*km）"},
                    {"@xml:lang": "en", "#text": "Goods transport basis (t*km)"},
                ],
            ),
        ]

        for label, fp_uuid, short_desc, name_fps in mismatch_cases:
            doc = self._semantic_flow_doc(
                "3d58da88-b639-49c7-b539-5d57b6ea73f0",
                fp_uuid,
                short_desc=short_desc,
                name_flow_props=name_fps,
            )
            issues = check_native_dataset_hygiene(doc, f"{label}.json")
            self.assertTrue(issues, label)
            self.assertTrue(all(i["code"] == "flow-property-semantic-mismatch" for i in issues), (label, issues))

        # Secondary flowProperty entry conflicting with its own @refObjectId must be caught
        secondary_bad = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73f1",
            mass_uuid,
            short_desc=[{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
            extra_fps=[
                {
                    "@dataSetInternalID": "1",
                    "meanValue": "1.0",
                    "referenceToFlowPropertyDataSet": {
                        "@type": "flow property data set",
                        "@refObjectId": "93a60a56-a3c8-17da-a746-0800200c9a66",
                        "@version": "03.00.003",
                        "common:shortDescription": {"@xml:lang": "en", "#text": "Length"},
                    },
                }
            ],
        )
        sec_issues = check_native_dataset_hygiene(secondary_bad, "secondary_bad.json")
        self.assertEqual([i["code"] for i in sec_issues], ["flow-property-semantic-mismatch"])
        self.assertIn("/flowProperties/flowProperty/1/", sec_issues[0]["json_path"])

        # Synthetic/unknown UUID and non-target compound ILCD labels must NOT trigger false positives
        custom_uuid_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73f2",
            "55555555-5555-5555-5555-555555555555",
            short_desc={"@xml:lang": "en", "#text": "Mass"},
        )
        self.assertEqual(check_native_dataset_hygiene(custom_uuid_doc, "custom.json"), [])

        non_target_doc = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73f3",
            "93a60a56-a3c8-22da-a746-0800200c9a66",
            short_desc=[
                {"@xml:lang": "zh", "#text": "标准体积"},
                {"@xml:lang": "en", "#text": "Normal volume"},
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(non_target_doc, "non_target.json"), [])

        non_target_mass_time = self._semantic_flow_doc(
            "3d58da88-b639-49c7-b539-5d57b6ea73f4",
            length_uuid,
            short_desc=[
                {"@xml:lang": "zh", "#text": "质量乘以时间"},
                {"@xml:lang": "en", "#text": "Mass * time"},
            ],
        )
        self.assertEqual(check_native_dataset_hygiene(non_target_mass_time, "mass_time.json"), [])

    def test_full_native_flow_methodology_and_flow_only_mode(self):
        flow_uuid = "3d58da88-b639-49c7-b539-5d57b6ea73f9"
        full_flow = {
            "flowDataSet": {
                "@xmlns": "http://lca.jrc.it/ILCD/Flow",
                "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
                "@xmlns:ecn": "http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber",
                "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                "@version": "1.1",
                "@locations": "../ILCDLocations.xml",
                "flowInformation": {
                    "dataSetInformation": {
                        "common:UUID": flow_uuid,
                        "name": {
                            "baseName": [{"@xml:lang": "zh", "#text": "工业测试化学品"}, {"@xml:lang": "en", "#text": "Industrial test chemical"}],
                            "treatmentStandardsRoutes": [{"@xml:lang": "zh", "#text": "工业级"}, {"@xml:lang": "en", "#text": "industrial grade"}],
                            "mixAndLocationTypes": [{"@xml:lang": "zh", "#text": "生产混合"}, {"@xml:lang": "en", "#text": "production mix"}],
                        },
                        "classificationInformation": {
                            "common:classification": {
                                "@name": "CPC",
                                "common:class": [{"@level": "0", "@classId": "3", "#text": "Other transportable goods"}],
                            }
                        },
                        "common:generalComment": [
                            {"@xml:lang": "zh", "#text": "用于测试独立流门禁的清洁产品流。"},
                            {"@xml:lang": "en", "#text": "Clean product flow for standalone gate testing."},
                        ],
                    },
                    "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                },
                "modellingAndValidation": {
                    "LCIMethod": {"typeOfDataSet": "Product flow"},
                    "complianceDeclarations": {
                        "compliance": {
                            "common:referenceToComplianceSystem": {
                                "@type": "source data set",
                                "@refObjectId": "d92a1a12-2545-49e2-a585-55c259997756",
                                "@version": "20.20.002",
                                "common:shortDescription": [{"@xml:lang": "zh", "#text": "ILCD合规"}, {"@xml:lang": "en", "#text": "ILCD compliance"}],
                            },
                            "common:approvalOfOverallCompliance": "Fully compliant",
                        }
                    },
                },
                "administrativeInformation": {
                    "dataEntryBy": {
                        "common:timeStamp": "2026-11-29T00:00:00Z",
                        "common:referenceToPersonOrEntityEnteringTheData": {
                            "@type": "contact data set",
                            "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                            "@version": "01.00.001",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "天工团队"}, {"@xml:lang": "en", "#text": "Tiangong Team"}],
                        },
                    },
                    "publicationAndOwnership": {
                        "common:dataSetVersion": "01.01.000",
                        "common:permanentDataSetURI": f"https://lcdn.tiangong.earth/datasetdetail/flow.xhtml?uuid={flow_uuid}&version=01.01.000",
                        "common:referenceToOwnershipOfDataSet": {
                            "@type": "contact data set",
                            "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                            "@version": "01.00.001",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "天工团队"}, {"@xml:lang": "en", "#text": "Tiangong Team"}],
                        },
                    },
                },
                "flowProperties": {
                    "flowProperty": {
                        "@dataSetInternalID": "0",
                        "meanValue": "1.0",
                        "referenceToFlowPropertyDataSet": {
                            "@type": "flow property data set",
                            "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "@version": "03.00.003",
                            "common:shortDescription": [{"@xml:lang": "zh", "#text": "质量"}, {"@xml:lang": "en", "#text": "Mass"}],
                        },
                    }
                },
            }
        }
        (self.pkg / "flow.json").write_text(json.dumps(full_flow, ensure_ascii=False), encoding="utf-8")
        rep_ok = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
            manifest_path=self.manifest,
            flow_only=True,
        )
        self.assertTrue(rep_ok["ok"], rep_ok["issues"])
        self.assertEqual(rep_ok["verification_kind"], "flow")
        self.assertIn("flow-synonyms-recommended", {w["code"] for w in rep_ok["warnings"]})

        full_flow["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "质量计量（kg）"},
            {"@xml:lang": "en", "#text": "Mass basis (kg)"},
        ]
        (self.pkg / "flow.json").write_text(json.dumps(full_flow, ensure_ascii=False), encoding="utf-8")
        rep_bad = gate.check_package_closure(
            self.pkg,
            catalog_path=self.cat_csv,
            new_flows_path=self.new_csv,
            poisoned_path=self.poisoned_csv,
            ef31_path=self.ef31_csv,
            manifest_path=self.manifest,
            flow_only=True,
        )
        self.assertFalse(rep_bad["ok"])
        self.assertIn("redundant-name-flow-properties", {i["code"] for i in rep_bad["issues"]})

    def test_real_root_bundled_ef31_index_and_guardrails_pass_without_manifest(self):
        policy = json.loads((ROOT / ".control" / "policy.json").read_text(encoding="utf-8"))
        protection = next(
            p for p in policy["reference_data_protection"]["active_packages"] if p["id"] == "EF-3.1-2-2026"
        )
        ef31_gz = ROOT / protection["local_exclusion_families_path"]
        self.assertTrue(ef31_gz.is_file())
        with gzip.open(ef31_gz, "rb") as stream:
            self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), protection["exclusion_families_sha256"])

        pkg = self.root / "real_root_pkg"
        pkg.mkdir(parents=True)
        local_uuid = "dddddddd-4444-4444-8444-444444444444"
        ext_uuid = "eeeeeeee-5555-4555-8555-555555555555"
        (pkg / "flow_local.json").write_text(
            json.dumps(self._tidas_flow_doc(local_uuid, "93a60a56-a3c8-11da-a746-0800200b9a66", "Local output")),
            encoding="utf-8",
        )
        (pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "ffffffff-6666-4666-8666-666666666666",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": local_uuid,
                                "@version": "01.01.000",
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Input",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": ext_uuid,
                                "@version": "01.00.000",
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )
        ref_docs = self.refs / "real_root_refs.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        self._tidas_flow_doc(
                            ext_uuid,
                            "93a60a56-a3c8-11da-a746-0800200b9a66",
                            "External feed",
                            ver="01.00.000",
                            flow_type="Product flow",
                        )
                    ]
                }
            ),
            encoding="utf-8",
        )
        with patch.object(gate, "DEFAULT_MANIFEST_REL", "workspace/references/nonexistent-manifest.json"):
            rep = gate.check_package_closure(
                pkg,
                reference_documents_paths=[ref_docs],
                overlay_path=self.refs / "empty_overlay.jsonl",
            )
        self.assertTrue(rep["ok"], rep["issues"])
        self.assertEqual(rep["matrix_inputs"]["ef31"]["sha256"], protection["exclusion_families_sha256"])

    def test_elementary_unit_mismatch_documents_unpack_01b_exclusions_and_console_action_validation(self):
        from dataset_checks.references import reference_rows

        pkg = self.root / "elem_and_exclusions_pkg"
        pkg.mkdir(parents=True)
        local_uuid = "11111111-1111-4111-8111-111111111111"
        elem_uuid = "5e50fc01-19c6-4377-a1cc-bc65a12498ea"
        excl_uuid = "395d61a6-83a6-4a9a-aaa3-38a3c6297df7"
        vol_fp_uuid = "93a60a56-a3c8-22da-a746-0800200c9a66"
        mass_fp_uuid = "93a60a56-a3c8-11da-a746-0800200b9a66"

        (pkg / "flow_local.json").write_text(
            json.dumps(self._tidas_flow_doc(local_uuid, mass_fp_uuid, "Local product")),
            encoding="utf-8",
        )
        (pkg / "source_waf.json").write_text(
            json.dumps(
                {
                    "sourceDataSet": {
                        "sourceInformation": {
                            "dataSetInformation": {
                                "common:UUID": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                                "common:shortName": [
                                    {"@xml:lang": "en", "#text": "Sample source"},
                                    {"@xml:lang": "zh", "#text": "示例来源"},
                                ],
                                "common:sourceCitation": "Standard with limit < 10 mg/L",
                            }
                        },
                        "administrativeInformation": {
                            "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        (pkg / "proc.json").write_text(
            json.dumps(
                self._tidas_process_doc(
                    "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": local_uuid,
                                "@version": "01.01.000",
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": elem_uuid,
                                "@version": "00.00.002",
                            },
                        },
                        {
                            "@dataSetInternalID": "2",
                            "exchangeDirection": "Input",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": excl_uuid,
                                "@version": "01.01.001",
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )
        ref_docs = self.refs / "elem_and_excl_refs.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        self._tidas_flow_doc(
                            elem_uuid,
                            vol_fp_uuid,
                            "Water",
                            ver="00.00.002",
                            flow_type="Elementary flow",
                        ),
                        self._tidas_flow_doc(
                            excl_uuid,
                            mass_fp_uuid,
                            "Excluded blasting proxy",
                            ver="01.01.001",
                            flow_type="Product flow",
                        ),
                    ]
                }
            ),
            encoding="utf-8",
        )
        # reference_rows must unpack {"documents": [...]} envelopes cleanly
        self.assertEqual(len(reference_rows(ref_docs)), 2)

        excl_csv = self.refs / "01b_exclusions.csv"
        self._write_csv(excl_csv, [{"flow_key": f"{excl_uuid}@01.01.001", "uuid": excl_uuid}])
        (pkg / "console_action_needed.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-12-01T00:00:00Z",
                    "demand_id": "T-ELEM-01",
                    "persistence_status": "local_only",
                    "blocking_prerequisites": ["raw-string-not-dict"],
                }
            ),
            encoding="utf-8",
        )

        rep = gate.check_package_closure(
            pkg,
            exclusions_path=excl_csv,
            reference_documents_paths=[ref_docs],
            overlay_path=self.refs / "empty_overlay.jsonl",
        )
        self.assertFalse(rep["ok"])
        codes = {i["code"] for i in rep["issues"]}
        self.assertIn("exchange-unit-mismatch", codes)
        self.assertIn("excluded-non-physical-flow", codes)
        self.assertIn("invalid-console-action-json", codes)
        warning_codes = {w["code"] for w in rep["warnings"]}
        self.assertIn("source-citation-waf-chars", warning_codes)

    def test_process_boundary_narrative_pipeline_leaks_and_co2_warning(self):
        broken_doc = {
            "processDataSet": {
                "processInformation": {
                    "dataSetInformation": {
                        "common:UUID": "01aefc25-2cd3-4255-9300-e99827acd513",
                        "name": {
                            "baseName": [
                                {"@xml:lang": "en", "#text": "Alloy steel slab production (BF-BOF route)"},
                                {"@xml:lang": "zh", "#text": "合金钢板坯生产（BF-BOF路线）"},
                            ],
                            "treatmentStandardsRoutes": [
                                {"@xml:lang": "en", "#text": "Integrated BF-BOF steelmaking + continuous casting"},
                                {"@xml:lang": "zh", "#text": "一体化BF-BOF炼钢+连铸"},
                            ],
                            "mixAndLocationTypes": [
                                {"@xml:lang": "en", "#text": "Production mix, at plant"},
                                {"@xml:lang": "zh", "#text": "生产混合，在工厂"},
                            ],
                        },
                        "common:generalComment": [
                            {
                                "@xml:lang": "en",
                                "#text": (
                                    "Upstream integrated ironmaking and steelmaking producing cast slab for "
                                    "subsequent rolling. Includes BF hot metal, BOF crude steel, and casting."
                                ),
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": "上游一体化炼铁与炼钢工艺，生产连铸板坯用于后续轧制。",
                            },
                        ],
                    },
                    "quantitativeReference": {
                        "@type": "Reference flow(s)",
                        "referenceToReferenceFlow": "1",
                        "functionalUnitOrOther": [
                            {"@xml:lang": "en", "#text": "1 kg of of of steel slab (alloy steel), as-cast"},
                            {
                                "@xml:lang": "zh",
                                "#text": "1 单位 除冷轧外未经进一步加工的宽度小于600毫米的合金钢平板轧材",
                            },
                        ],
                    },
                    "technology": {
                        "technologyDescriptionAndIncludedProcesses": [
                            {
                                "@xml:lang": "en",
                                "#text": (
                                    "Cradle-to-gate route producing alloy steel flat-rolled product not further "
                                    "worked than cold-rolled (strip width <600 mm) via BF, BOF, casting, then "
                                    "hot rolling to strip followed by cold rolling and slitting to <600 mm.; "
                                    "Upstream integrated ironmaking and steelmaking producing cast slab for "
                                    "subsequent rolling. Includes BF hot metal, BOF crude steel, and casting."
                                ),
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": (
                                    "从摇篮到工厂大门的路线：通过BF、BOF、连铸，随后热轧成带钢，再冷轧并分条至<600 mm。；"
                                    "上游一体化炼铁与炼钢工艺，生产连铸板坯用于后续轧制。"
                                ),
                            },
                        ]
                    },
                },
                "modellingAndValidation": {
                    "LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"},
                    "dataSourcesTreatmentAndRepresentativeness": {
                        "dataTreatmentAndExtrapolationsPrinciples": [
                            {
                                "@xml:lang": "en",
                                "#text": "Balance review outcome (P1): status=check, exchange_count=2.",
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": "平衡审查结果（P1）：状态=check，exchange_count=2。",
                            },
                        ]
                    },
                },
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"},
                    "common:commissionerAndGoal": {
                        "common:intendedApplications": [
                            {
                                "@xml:lang": "en",
                                "#text": "Product system up to slab, excluding downstream reheating and rolling steps.",
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": "用于板坯阶段评价，不包含后续加热与轧制工序。",
                            },
                        ]
                    },
                },
                "exchanges": {
                    "exchange": [
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Output",
                            "meanAmount": "1",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "85dabc2a-0536-4c6d-9e44-d7541b093b13",
                                "@version": "01.01.000",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "Steel slab"},
                                    {"@xml:lang": "zh", "#text": "钢坯"},
                                ],
                            },
                            "generalComment": [
                                {
                                    "@xml:lang": "en",
                                    "#text": "Reference product output. [tg_io_kind_tag=product] [tg_io_uom_tag=kg]",
                                },
                                {
                                    "@xml:lang": "zh",
                                    "#text": "参考产品输出。[tg_io_kind_tag=product] [tg_io_uom_tag=kg]",
                                },
                            ],
                        },
                        {
                            "@dataSetInternalID": "2",
                            "exchangeDirection": "Input",
                            "meanAmount": "0.35",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "a94c42b1-7fa9-42f3-a9d1-1e7353e8490d",
                                "@version": "01.01.001",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "metallurgical coke; coking; at plant"},
                                    {"@xml:lang": "zh", "#text": "冶金焦; 炼焦; 在工厂"},
                                ],
                            },
                            "generalComment": [
                                {
                                    "@xml:lang": "en",
                                    "#text": "No quantitative values in primary cluster; amount set to null.",
                                },
                                {
                                    "@xml:lang": "zh",
                                    "#text": "主集群中无定量数值；用量设为 null。",
                                },
                            ],
                        },
                    ]
                },
            }
        }
        broken_codes = {i["code"] for i in check_native_dataset_hygiene(broken_doc, "broken.json")}
        self.assertTrue(
            {
                "internal-pipeline-artifact-leak",
                "functional-unit-template-defect",
                "technology-chain-prefix-leak",
                "unit-process-scope-contradiction",
            }.issubset(broken_codes),
            broken_codes,
        )
        broken_warns = {w["code"] for w in check_process_balance_warnings(broken_doc, "broken.json")}
        self.assertIn("carbon-reductant-without-direct-co2", broken_warns)

        # Bilingual baseName + monolingual functionalUnitOrOther must trigger functional-unit-language-mismatch
        fu_lang_doc = json.loads(json.dumps(broken_doc))
        fu_lang_doc["processDataSet"]["processInformation"]["quantitativeReference"]["functionalUnitOrOther"] = [
            {"@xml:lang": "en", "#text": "1 kg continuous-cast steel slab"}
        ]
        fu_lang_codes = {i["code"] for i in check_native_dataset_hygiene(fu_lang_doc, "fu_lang.json")}
        self.assertIn("functional-unit-language-mismatch", fu_lang_codes)

        # Clean / repaired bcd0db4d@01.01.001-style Process with direct CO2 must pass with zero issues & warnings
        clean_doc = {
            "processDataSet": {
                "processInformation": {
                    "dataSetInformation": {
                        "common:UUID": "bcd0db4d-f636-427c-ba28-6ba43cb3eeca",
                        "name": {
                            "baseName": [
                                {"@xml:lang": "en", "#text": "Secondary metallurgy and continuous casting"},
                                {"@xml:lang": "zh", "#text": "二次冶金与连铸"},
                            ],
                            "treatmentStandardsRoutes": [
                                {"@xml:lang": "en", "#text": "Ladle treatment and casting to slab"},
                                {"@xml:lang": "zh", "#text": "钢包精炼与连铸成板坯"},
                            ],
                            "mixAndLocationTypes": [
                                {"@xml:lang": "en", "#text": "Production mix, at plant"},
                                {"@xml:lang": "zh", "#text": "生产混合，在工厂"},
                            ],
                        },
                        "common:generalComment": [
                            {
                                "@xml:lang": "en",
                                "#text": "Gate-to-gate secondary metallurgy and continuous casting to slab.",
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": "门到门二次冶金与连铸钢坯单元过程。",
                            },
                        ],
                    },
                    "quantitativeReference": {
                        "@type": "Reference flow(s)",
                        "referenceToReferenceFlow": "1",
                        "functionalUnitOrOther": [
                            {"@xml:lang": "en", "#text": "1 kg continuous-cast steel slab"},
                            {"@xml:lang": "zh", "#text": "1 千克连铸钢坯"},
                        ],
                    },
                    "technology": {
                        "technologyDescriptionAndIncludedProcesses": [
                            {
                                "@xml:lang": "en",
                                "#text": (
                                    "Gate-to-gate secondary metallurgy and continuous casting of liquid steel into "
                                    "slab. Upstream ironmaking and BOF steelmaking and downstream hot/cold rolling "
                                    "and finishing are outside this unit process and are not inventoried here."
                                ),
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": (
                                    "门到门二次冶金与连铸：将液态粗钢连铸为钢坯。上游炼铁与转炉炼钢、下游热轧/"
                                    "冷轧与精整均不在本单元过程内，此处不列。"
                                ),
                            },
                        ]
                    },
                },
                "modellingAndValidation": {
                    "LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"},
                },
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"},
                    "common:commissionerAndGoal": {
                        "common:intendedApplications": [
                            {
                                "@xml:lang": "en",
                                "#text": "Intended for unit-process slab casting, excluding downstream rolling.",
                            },
                            {
                                "@xml:lang": "zh",
                                "#text": "用于连铸钢坯单元过程建模，不包含下游轧制。",
                            },
                        ]
                    },
                },
                "exchanges": {
                    "exchange": [
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Output",
                            "meanAmount": "1",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "85dabc2a-0536-4c6d-9e44-d7541b093b13",
                                "@version": "01.01.000",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "Steel slab"},
                                    {"@xml:lang": "zh", "#text": "钢坯"},
                                ],
                            },
                        },
                        {
                            "@dataSetInternalID": "2",
                            "exchangeDirection": "Input",
                            "meanAmount": "0.35",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "a94c42b1-7fa9-42f3-a9d1-1e7353e8490d",
                                "@version": "01.01.001",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "metallurgical coke; coking; at plant"},
                                    {"@xml:lang": "zh", "#text": "冶金焦; 炼焦; 在工厂"},
                                ],
                            },
                        },
                        {
                            "@dataSetInternalID": "3",
                            "exchangeDirection": "Output",
                            "meanAmount": "1.1",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": "08a91e70-3ddc-11dd-923d-0050c2490048",
                                "@version": "03.00.004",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "carbon dioxide (fossil)"},
                                    {"@xml:lang": "zh", "#text": "二氧化碳（化石源）"},
                                ],
                            },
                        },
                    ]
                },
            }
        }
        self.assertEqual(check_native_dataset_hygiene(clean_doc, "clean.json"), [])
        self.assertEqual(check_process_balance_warnings(clean_doc, "clean.json"), [])

        # Exemption guards for advisory CO2 warning
        purchased_heat_doc = json.loads(json.dumps(clean_doc))
        purchased_heat_doc["processDataSet"]["exchanges"]["exchange"] = [
            purchased_heat_doc["processDataSet"]["exchanges"]["exchange"][0],
            {
                "@dataSetInternalID": "2",
                "exchangeDirection": "Input",
                "meanAmount": "2.5",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": "99999999-9999-4999-8999-999999999991",
                    "@version": "01.01.000",
                    "common:shortDescription": [
                        {"@xml:lang": "en", "#text": "Heat; Industrial heat generation, natural gas fuel"},
                        {"@xml:lang": "zh", "#text": "热力; 天然气燃料工业供热"},
                    ],
                },
            },
        ]
        self.assertEqual(check_process_balance_warnings(purchased_heat_doc, "heat.json"), [])

        coal_wash_doc = json.loads(json.dumps(clean_doc))
        coal_wash_doc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"] = [
            {"@xml:lang": "en", "#text": "Raw coal washing and physical separation; no combustion."},
            {"@xml:lang": "zh", "#text": "原煤洗选与物理分选，不含燃烧过程。"},
        ]
        coal_wash_doc["processDataSet"]["exchanges"]["exchange"] = [
            coal_wash_doc["processDataSet"]["exchanges"]["exchange"][0],
            {
                "@dataSetInternalID": "2",
                "exchangeDirection": "Input",
                "meanAmount": "1.2",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": "99999999-9999-4999-8999-999999999992",
                    "@version": "01.01.000",
                    "common:shortDescription": [
                        {"@xml:lang": "en", "#text": "raw coal; Run-of-mine coal, unwashed"},
                        {"@xml:lang": "zh", "#text": "原煤; 未洗选原煤"},
                    ],
                },
            },
        ]
        self.assertEqual(check_process_balance_warnings(coal_wash_doc, "wash.json"), [])

        ng_supply_doc = json.loads(json.dumps(clean_doc))
        ng_supply_doc["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["baseName"] = [
            {"@xml:lang": "en", "#text": "Natural gas"},
            {"@xml:lang": "zh", "#text": "天然气"},
        ]
        ng_supply_doc["processDataSet"]["exchanges"]["exchange"] = [
            ng_supply_doc["processDataSet"]["exchanges"]["exchange"][0],
            {
                "@dataSetInternalID": "2",
                "exchangeDirection": "Input",
                "meanAmount": "1.0",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": "99999999-9999-4999-8999-999999999993",
                    "@version": "01.01.000",
                    "common:shortDescription": [
                        {"@xml:lang": "en", "#text": "Natural gas, gaseous; pipeline supply"},
                        {"@xml:lang": "zh", "#text": "天然气，气态; 管道供应"},
                    ],
                },
            },
        ]
        self.assertEqual(check_process_balance_warnings(ng_supply_doc, "ng.json"), [])

        # End-to-end check_package_closure integration
        pkg = self.root / "narrative_closure_pkg"
        pkg.mkdir(parents=True)
        mass_fp_uuid = "93a60a56-a3c8-11da-a746-0800200b9a66"
        slab_uuid = "85dabc2a-0536-4c6d-9e44-d7541b093b13"
        coke_uuid = "a94c42b1-7fa9-42f3-a9d1-1e7353e8490d"
        (pkg / "flow_slab.json").write_text(
            json.dumps(self._tidas_flow_doc(slab_uuid, mass_fp_uuid, "Steel slab")),
            encoding="utf-8",
        )
        ref_docs = self.refs / "coke_ref.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        self._tidas_flow_doc(
                            coke_uuid,
                            mass_fp_uuid,
                            "metallurgical coke",
                            ver="01.01.001",
                        )
                    ]
                }
            ),
            encoding="utf-8",
        )

        # Clean process with metallurgical coke input and no CO2 -> ok=True + advisory warning
        e2e_warn_proc = json.loads(json.dumps(clean_doc))
        e2e_warn_proc["processDataSet"]["exchanges"]["exchange"] = [
            {
                "@dataSetInternalID": "1",
                "exchangeDirection": "Output",
                "meanAmount": "1",
                "unit": "kg",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": slab_uuid,
                    "@version": "01.01.000",
                    "common:shortDescription": [
                        {"@xml:lang": "en", "#text": "Steel slab"},
                        {"@xml:lang": "zh", "#text": "工业测试流"},
                    ],
                },
            },
            {
                "@dataSetInternalID": "2",
                "exchangeDirection": "Input",
                "meanAmount": "0.35",
                "unit": "kg",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": coke_uuid,
                    "@version": "01.01.001",
                    "common:shortDescription": [
                        {"@xml:lang": "en", "#text": "metallurgical coke"},
                        {"@xml:lang": "zh", "#text": "工业测试流"},
                    ],
                },
            },
        ]
        (pkg / "proc.json").write_text(json.dumps(e2e_warn_proc, ensure_ascii=False), encoding="utf-8")
        rep_warn = gate.check_package_closure(
            pkg,
            reference_documents_paths=[ref_docs],
            overlay_path=self.refs / "empty_overlay.jsonl",
        )
        self.assertTrue(rep_warn["ok"], rep_warn["issues"])
        self.assertIn("carbon-reductant-without-direct-co2", {w["code"] for w in rep_warn["warnings"]})

        # Same process with technology-chain-prefix-leak -> ok=False + blocking issue
        e2e_bad_proc = json.loads(json.dumps(e2e_warn_proc))
        e2e_bad_proc["processDataSet"]["processInformation"]["technology"]["technologyDescriptionAndIncludedProcesses"][0]["#text"] = (
            "Cradle-to-gate route producing strip <600 mm via BF, BOF, casting, hot rolling and cold rolling.; "
            + e2e_bad_proc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]["#text"]
        )
        (pkg / "proc.json").write_text(json.dumps(e2e_bad_proc, ensure_ascii=False), encoding="utf-8")
        rep_bad = gate.check_package_closure(
            pkg,
            reference_documents_paths=[ref_docs],
            overlay_path=self.refs / "empty_overlay.jsonl",
        )
        self.assertFalse(rep_bad["ok"])
        self.assertIn("technology-chain-prefix-leak", {i["code"] for i in rep_bad["issues"]})


if __name__ == "__main__":
    unittest.main()
