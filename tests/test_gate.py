import hashlib
from contextlib import chdir
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import gate

ROOT = Path(__file__).resolve().parents[1] / "methods/tiangong-multiproduct"
VALID_PROC_UID = "11111111-1111-4111-8111-111111111111"
VALID_FLOW_UID = "22222222-2222-4222-8222-222222222222"


def _make_process(uid=VALID_PROC_UID, ver="01.01.000", name="Cement production", mix="At plant", source="Test journal paper", tds="Unit process, single operation", inputs=True, flow_uid=VALID_FLOW_UID):
    exs = [{"@dataSetInternalID": "1", "exchangeDirection": "Output", "meanAmount": "1.0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": flow_uid, "@version": "01.01.000"}}]
    if inputs:
        exs.append({"@dataSetInternalID": "2", "exchangeDirection": "Input", "meanAmount": "1.2", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": "33333333-3333-4333-8333-333333333333", "@version": "01.01.000"}})
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {"common:UUID": uid, "name": {"baseName": [{"@xml:lang": "en", "#text": name}], "mixAndLocationTypes": [{"@xml:lang": "en", "#text": mix}]}},
                "quantitativeReference": {"referenceToReferenceFlow": "1"},
            },
            "modellingAndValidation": {"LCIMethodAndAllocation": {"typeOfDataSet": tds}, "dataSourcesTreatmentAndRepresentativeness": {"source": source}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            "exchanges": {"exchange": exs},
        }
    }


class GateTests(unittest.TestCase):
    def test_only_same_identity_earlier_version_exempts_a_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "work").mkdir()
            proc = _make_process(ver="01.01.001")
            pub = proc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]
            ref = {"@refObjectId": VALID_PROC_UID, "@version": "01.01.000"}
            pub["common:referenceToPrecedingDataSetVersion"] = [ref]

            def codes():
                (run / "work/p.json").write_text(json.dumps(proc))
                return {i["code"] for i in gate.run_gate(run, offline=True)["issues"]}

            self.assertEqual(codes(), set())
            pub["anotherReference"] = ref
            self.assertIn("PACKAGE_VERSION_MISMATCH", codes())
            del pub["anotherReference"]
            for uid, version in [(VALID_FLOW_UID, "01.01.000"), (VALID_PROC_UID, "01.01.001"),
                                 (VALID_PROC_UID, "01.01.002"), (VALID_PROC_UID, ["01.01.000"])]:
                ref.update({"@refObjectId": uid, "@version": version})
                self.assertIn("INVALID_PREDECESSOR", codes())

    def test_array_references_and_case_insensitive_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "work").mkdir()
            uid = "02B1A828-181B-4CAE-B8B2-C3CABE1DF991"
            proc = _make_process(uid=uid, flow_uid="31FBA8EF-0000-0000-0000-000000000000")
            proc["processDataSet"]["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"] = ["2"]
            (run / "work/p.json").write_text(json.dumps(proc))
            refs = [{"@refObjectId": uid.lower()}, {"@refObjectId": "absent"}]
            model = {"lifeCycleModelDataSet": {"lifeCycleModelInformation": {
                "dataSetInformation": {"common:UUID": VALID_PROC_UID},
                "quantitativeReference": {"referenceToResultingProcess": refs}},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}}
            (run / "work/m.json").write_text(json.dumps(model))
            issues = gate.run_gate(run, offline=True)["issues"]
            self.assertCountEqual([i["code"] for i in issues], [
                "EF31_PROTECTED_UUID", "GUARDRAIL_REF_BLOCKED", "SINGLE_GHG_PSEUDO", "MODEL_PROCESS_MISSING"])

    def test_valid_process_with_anchors_and_mocked_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "task1"
            (run_dir / "work").mkdir(parents=True)
            (run_dir / "sources").mkdir(parents=True)
            pdf = run_dir / "sources/paper.pdf"
            pdf.write_bytes(b"%PDF-1.4\nhello")
            (run_dir / "evidence-anchors.json").write_text(json.dumps([{"source_relpath": "sources/paper.pdf", "source_sha256": hashlib.sha256(b"%PDF-1.4\nhello").hexdigest()}]), encoding="utf-8")
            (run_dir / "work/proc.json").write_text(json.dumps(_make_process()), encoding="utf-8")
            ok_proc = subprocess.CompletedProcess([], 0, json.dumps({"status": "completed", "data": {"validation": {"status": "passed"}}}), "")
            with patch.object(gate.subprocess, "run", return_value=ok_proc):
                rep = gate.run_gate(run_dir, root=ROOT, offline=False)
            self.assertTrue(rep["ok"], rep)
            self.assertTrue((run_dir / "gate-report.json").is_file())

    def test_rejects_redlines_ef31_guardrails_and_freeze_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "task_bad"
            (run_dir / "work").mkdir(parents=True)
            catalog = Path(tmp) / "frozen.json"
            catalog.write_text(json.dumps({"flows": ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"]}), encoding="utf-8")
            (run_dir / "work/p.json").write_text(json.dumps(_make_process(
                uid="02b1a828-181b-4cae-b8b2-c3cabe1df991", ver="00.00.001",
                name="Market for steel", source="Copied from ELCD database", inputs=False,
                flow_uid="31fba8ef-0000-0000-0000-000000000000",
            )), encoding="utf-8")
            (run_dir / "work/f.json").write_text(json.dumps({
                "flowDataSet": {
                    "flowInformation": {"dataSetInformation": {"common:UUID": VALID_FLOW_UID}},
                    "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}},
                }
            }), encoding="utf-8")
            (run_dir / "evidence-anchors.json").write_text(json.dumps([{"source_relpath": "sources/missing.pdf", "source_sha256": "0" * 64}]), encoding="utf-8")
            rep = gate.run_gate(run_dir, root=ROOT, flow_catalog=catalog, offline=True)
            codes = {i["code"] for i in rep["issues"]}
            self.assertFalse(rep["ok"])
            self.assertTrue({"EF31_PROTECTED_UUID", "INVALID_VERSION", "BANNED_SOURCE_DB", "SINGLE_GHG_PSEUDO", "GUARDRAIL_REF_BLOCKED", "UNFROZEN_SHARED_FLOW", "ANCHOR_SHA_MISMATCH"}.issubset(codes), codes)



class StrictGateTests(unittest.TestCase):
    def make_case(self, base):
        run = base / "task"
        (run / "work").mkdir(parents=True)
        (run / "sources").mkdir()
        source = run / "sources/paper.txt"
        source.write_bytes(b"quantities")
        proc = _make_process()
        sid = "44444444-4444-4444-8444-444444444444"
        for ex in proc["processDataSet"]["exchanges"]["exchange"]:
            ex["referencesToDataSource"] = {"referenceToDataSource": {"@refObjectId": sid, "@version": "01.01.000"}}
        (run / "work/process.json").write_text(json.dumps(proc))
        anchors = [{"exchange_id": str(i), "source_uuid": sid, "source_relpath": "sources/paper.txt", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()} for i in (1, 2)]
        (run / "work/evidence-anchors.json").write_text(json.dumps({"anchors": anchors}))
        docs = []
        for ex in proc["processDataSet"]["exchanges"]["exchange"]:
            docs.append({"flowDataSet": {"flowInformation": {"dataSetInformation": {"common:UUID": ex["referenceToFlowDataSet"]["@refObjectId"]}}, "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}})
        refs = base / "refs.json"
        refs.write_text(json.dumps({"documents": docs}))
        (run / "task.json").write_text(json.dumps({"raw": {"目标流明细": json.dumps([{"uuid": VALID_FLOW_UID, "version": "01.01.000", "方向": "Output"}])}}))
        payload = {"status": "completed", "outcome": "validation_passed", "data": {"validation": {"status": "passed", "issue_count": 0, "validation_layers": {"schema": {"status": "passed"}}, "flow_reference_names": {"status": "passed", "complete": True, "issue_count": 0}}}}
        return run, refs, payload

    def test_strict_pass_and_diagnostics_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            payload["completeness"] = {"notChecked": ["scientific_assessment"]}
            with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")):
                report = gate.run_gate(run, root=ROOT, reference_documents=refs, strict=True)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["cli_diagnostics"][0]["result"], payload)

    def test_worker_relative_refs_and_auxiliary_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            (run / "work/calculations.json").write_text('{"ratios": [1, 2]}')
            with chdir(run), patch.object(gate.subprocess, "run",
                                         return_value=subprocess.CompletedProcess([], 0, json.dumps(payload))) as cli:
                report = gate.run_gate(".", strict=True, reference_documents="../refs.json")
            self.assertTrue(report["ok"], report)
            cmd = cli.call_args.args[0]
            self.assertEqual(Path(cmd[cmd.index("--reference-documents") + 1]).resolve(), refs.resolve())

    def test_staged_flow_completes_refs_but_cannot_override_a_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            docs = json.loads(refs.read_text())["documents"]
            (run / "work/flow.json").write_text(json.dumps(docs[0]))
            catalog = run / "catalog.json"
            catalog.write_text(json.dumps({"flows": [VALID_FLOW_UID]}))

            def validate(cmd, **kwargs):
                if cmd[2] == "process":
                    path = Path(cmd[cmd.index("--reference-documents") + 1])
                    self.assertCountEqual(json.loads(path.read_text())["documents"], docs)
                return subprocess.CompletedProcess(cmd, 0, json.dumps(payload))

            def check(documents):
                refs.write_text(json.dumps({"documents": documents}))
                return gate.run_gate(run, strict=True, reference_documents=refs, flow_catalog=catalog)

            with patch.object(gate.subprocess, "run", side_effect=validate):
                self.assertTrue(check(docs[1:])["ok"])
                self.assertTrue(check(docs)["ok"])
            docs[0]["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"] = "different"
            with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload))):
                report = check(docs)
            self.assertIn("REFERENCE_CONTEXT_INVALID", {i["code"] for i in report["issues"]})
            self.assertFalse(report["ok"])

    def test_cli_preview_needs_complete_artifact_when_truncated(self):
        v = {"id": "test", "status": "passed", "issue_count": 0}
        data = {"status": "completed", "data": {"validation": v},
                "completeness": {"scope": "local_validation", "truncated": True}}
        proc = subprocess.CompletedProcess([], 0, json.dumps(data), "")
        self.assertFalse(gate._cli_check(proc)[0])
        self.assertFalse(gate._cli_check(proc, full={**v, "id": "wrong"})[0])
        ok, record = gate._cli_check(proc, full=v)
        self.assertTrue(ok)
        self.assertEqual(record["complete_validation"], v)

    def test_empty_incomplete_and_contradictory_success_fail_closed(self):
        samples = ["", "not json", "[]", "{}", '{"status":"completed","data":[]}',
                   '{"status":"completed","data":{"validation":"passed"}}',
                   '{"status":"completed","data":{"validation":{"status":"passed","validation_layers":[1]}}}',
                   json.dumps({"status":"completed", "completeness":{"complete":False}, "data":{"validation":{"status":"passed"}}}),
                   json.dumps({"status": "completed", "outcome": "validation_failed", "data": {"validation": {"status": "passed"}}}),
                   json.dumps({"status": "completed", "data": {"validation": {"status": "incomplete"}}}),
                   json.dumps({"status": "completed", "data": {"validation": {"status": "passed", "issue_count": 1, "issues": []}}}),
                   json.dumps({"status": "completed", "data": {"validation": {"status": "passed", "validation_layers": {"authoring_evidence": {"status": "failed", "issue_count": 1}}}}})]
        for stdout in samples:
            with self.subTest(stdout=stdout):
                ok, diagnostic = gate._cli_check(subprocess.CompletedProcess([], 0, stdout, ""))
                self.assertFalse(ok, diagnostic)

    def test_strict_missing_context_anchor_and_target(self):
        mutations = [
            ("anchors", lambda run, refs, p: (run / "work/evidence-anchors.json").unlink(), "EXCHANGE_ANCHOR_MISSING"),
            ("source", lambda run, refs, p: self.change_anchors(run, source_uuid="other"), "EXCHANGE_ANCHOR_MISSING"),
            ("hash", lambda run, refs, p: self.change_anchors(run, source_sha256="0" * 64), "ANCHOR_SHA_MISMATCH"),
            ("context", lambda run, refs, p: refs.write_text('{"documents": []}'), "EXACT_FLOW_CONTEXT_MISSING"),
            ("qref", lambda run, refs, p: (run / "task.json").write_text(json.dumps({"target_flows": [{"uuid": VALID_FLOW_UID, "version": "01.01.000", "direction": "Input"}]})), "TARGET_QREF_MISMATCH"),
        ]
        for name, mutate, expected in mutations:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                run, refs, payload = self.make_case(Path(tmp))
                mutate(run, refs, payload)
                with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")):
                    report = gate.run_gate(run, root=ROOT, reference_documents=refs, strict=True)
                self.assertIn(expected, {i["code"] for i in report["issues"]})
                self.assertFalse(report["ok"])

    def change_anchors(self, run, **updates):
        file = run / "work/evidence-anchors.json"
        data = json.loads(file.read_text())
        for anchor in data["anchors"]:
            anchor.update(updates)
        file.write_text(json.dumps(data))

    def test_strict_requires_explicit_cli_flow_name_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            del payload["data"]["validation"]["flow_reference_names"]
            with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")):
                report = gate.run_gate(run, root=ROOT, reference_documents=refs, strict=True)
            self.assertFalse(report["ok"])
            self.assertIn("CLI_VALIDATE_FAILED", {i["code"] for i in report["issues"]})

    def test_process_json_and_anchor_invalid_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            (run / "work/evidence-anchors.json").write_text('{"anchors": [null]}')
            with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")):
                report = gate.run_gate(run, root=ROOT, reference_documents=refs, strict=True)
            self.assertIn("ANCHORS_INVALID", {i["code"] for i in report["issues"]})
            (run / "work/process.json").write_text('{')
            report = gate.run_gate(run, root=ROOT, offline=True, strict=True)
            self.assertIn("DATASET_READ_FAILED", {i["code"] for i in report["issues"]})


    def test_support_rows_alone_do_not_complete_strict_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs, payload = self.make_case(Path(tmp))
            (run / "work/process.json").unlink()
            (run / "work/source.json").write_text(json.dumps({"sourceDataSet": {
                "sourceInformation": {"dataSetInformation": {"common:UUID": VALID_PROC_UID}},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}}))
            (run / "work/evidence-anchors.json").unlink()
            with patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")):
                ordinary = gate.run_gate(run, root=ROOT)
                strict = gate.run_gate(run, root=ROOT, strict=True)
            self.assertTrue(ordinary["ok"])
            self.assertIn("PROCESS_MISSING", {i["code"] for i in strict["issues"]})


if __name__ == "__main__":
    unittest.main()
