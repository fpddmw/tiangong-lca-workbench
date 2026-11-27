import csv
import hashlib
import json
import subprocess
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


if __name__ == "__main__":
    unittest.main()
