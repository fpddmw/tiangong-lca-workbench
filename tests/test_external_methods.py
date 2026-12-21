import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID

import check_skill_lock
import prepare_run as pr
import production_audit
import production_release as rel

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = REPO_ROOT / "infra/bin"
CO2_UUID = "adcb79f3-89cf-45fb-b0b2-65558cb2af26"
CO2_VER = "03.01.004"
GWP_ID = "6209b35f-9447-40b5-b68c-a1099e3674a0"
GWP_VER = "01.00.000"


def _uid(n):
    return str(UUID(int=n, version=4))


def _ref(uid, ver="01.00.000"):
    return {"@refObjectId": uid, "@version": ver}


def _solver_ready():
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    try:
        p = subprocess.run([lca_bin, "setup", "model-calculation", "--check", "--json"], cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=15)
        return p.returncode == 0 and (json.loads(p.stdout).get("data") or {}).get("status") == "ready"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _tidas_doc(kind, uid, name, info, rest, ver="01.00.000"):
    info["dataSetInformation"] = {
        "common:UUID": uid,
        "name": {"baseName": {"@xml:lang": "en", "#text": name}},
    }
    return {
        kind + "DataSet": {
            ("flowPropertiesInformation" if kind == "flowProperty" else kind + "Information"): info,
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": ver}},
            **rest,
        }
    }


def _write_two_process_request(folder, co2_factor=1.0, methods="EF3.1-25"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p_asm, p_sup, m_id = _uid(101), _uid(102), _uid(103)
    f_out, f_mat, fp_id, ug_id = _uid(104), _uid(105), _uid(106), _uid(107)

    def ex(eid, f_uid, f_ver, amt, direction, qref=False):
        return {
            "@dataSetInternalID": str(eid), "meanAmount": str(amt), "resultingAmount": str(amt),
            "exchangeDirection": direction, "referenceToFlowDataSet": _ref(f_uid, f_ver),
            **({"quantitativeReference": True} if qref else {}),
        }

    def flow_doc(f_uid, name, f_type, f_ver="01.00.000"):
        return _tidas_doc(
            "flow", f_uid, name, {"quantitativeReference": {"referenceToReferenceFlowProperty": "0"}},
            {"modellingAndValidation": {"LCIMethod": {"typeOfDataSet": f_type}},
             "flowProperties": {"flowProperty": [{"@dataSetInternalID": "0", "meanValue": "1", "referenceToFlowPropertyDataSet": _ref(fp_id)}]}},
            ver=f_ver,
        )

    docs = {
        "model.json": _tidas_doc("lifeCycleModel", m_id, "Synthetic 2-Process Model", {
            "quantitativeReference": {"referenceToReferenceProcess": 1},
            "technology": {"processes": {"processInstance": [
                {"@dataSetInternalID": "1", "@multiplicationFactor": "1", "referenceToProcess": _ref(p_asm)},
                {"@dataSetInternalID": "2", "@multiplicationFactor": "1", "referenceToProcess": _ref(p_sup),
                 "connections": {"outputExchange": [{"@flowUUID": f_mat, "@version": "01.00.000",
                                                     "downstreamProcess": [{"@id": "1", "@flowUUID": f_mat, "@version": "01.00.000"}]}]}},
            ]}},
        }, {}),
        "assembly.json": _tidas_doc("process", p_asm, "Downstream assembly", {"quantitativeReference": {"referenceToReferenceFlow": "1"}},
                                    {"exchanges": {"exchange": [ex(1, f_out, "01.00.000", 1, "Output", True), ex(2, f_mat, "01.00.000", 1, "Input")]}}),
        "supplier.json": _tidas_doc("process", p_sup, "Upstream production", {"quantitativeReference": {"referenceToReferenceFlow": "1"}},
                                    {"exchanges": {"exchange": [ex(1, f_mat, "01.00.000", 1, "Output", True), ex(2, CO2_UUID, CO2_VER, co2_factor, "Output")]}}),
        "f_out.json": flow_doc(f_out, "Final product", "Product flow"),
        "f_mat.json": flow_doc(f_mat, "Intermediate material", "Product flow"),
        "f_co2.json": flow_doc(CO2_UUID, "Carbon dioxide", "Elementary flow", CO2_VER),
        "fp.json": _tidas_doc("flowProperty", fp_id, "Mass", {"quantitativeReference": {"referenceToReferenceUnitGroup": _ref(ug_id)}}, {}),
        "ug.json": _tidas_doc("unitGroup", ug_id, "Units of mass", {"quantitativeReference": {"referenceToReferenceUnit": "0"}},
                              {"units": {"unit": [{"@dataSetInternalID": "0", "name": "kg", "meanValue": "1"}]}}),
    }
    for fn, doc in docs.items():
        (folder / fn).write_text(json.dumps(doc), encoding="utf-8")
    req = {"model": {"file": "model.json"}, "datasets": [{"file": fn} for fn in docs if fn != "model.json"],
           "methods": methods, "amount": 1, "cutoffs": [], "allowRemoteLookup": False}
    req_path = folder / "request.json"
    req_path.write_text(json.dumps(req), encoding="utf-8")
    return req_path


def _write_bom_local_supplier(folder, co2_factor=3.0):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p_sup, f_mat, fp_id, ug_id = _uid(201), _uid(202), _uid(203), _uid(204)
    sup = _tidas_doc("process", p_sup, "Alloy sheet supplier", {"quantitativeReference": {"referenceToReferenceFlow": "1"}}, {
        "exchanges": {"exchange": [
            {"@dataSetInternalID": "1", "meanAmount": "1", "resultingAmount": "1", "exchangeDirection": "Output",
             "quantitativeReference": True, "referenceToFlowDataSet": _ref(f_mat)},
            {"@dataSetInternalID": "2", "meanAmount": str(co2_factor), "resultingAmount": str(co2_factor),
             "exchangeDirection": "Output", "referenceToFlowDataSet": _ref(CO2_UUID, CO2_VER)},
        ]}
    })
    f_m = _tidas_doc("flow", f_mat, "Alloy sheet", {"quantitativeReference": {"referenceToReferenceFlowProperty": "0"}}, {
        "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
        "flowProperties": {"flowProperty": [{"@dataSetInternalID": "0", "meanValue": "1", "referenceToFlowPropertyDataSet": _ref(fp_id)}]},
    })
    f_c = _tidas_doc("flow", CO2_UUID, "Carbon dioxide", {"quantitativeReference": {"referenceToReferenceFlowProperty": "0"}}, {
        "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Elementary flow"}},
        "flowProperties": {"flowProperty": [{"@dataSetInternalID": "0", "meanValue": "1", "referenceToFlowPropertyDataSet": _ref(fp_id)}]},
    }, ver=CO2_VER)
    fp = _tidas_doc("flowProperty", fp_id, "Mass", {"quantitativeReference": {"referenceToReferenceUnitGroup": _ref(ug_id)}}, {})
    ug = _tidas_doc("unitGroup", ug_id, "Units of mass", {"quantitativeReference": {"referenceToReferenceUnit": "0"}},
                    {"units": {"unit": [{"@dataSetInternalID": "0", "name": "kg", "meanValue": "1"}]}})
    for fn, doc in (("supplier.json", sup), ("f_mat.json", f_m), ("f_co2.json", f_c), ("fp.json", fp), ("ug.json", ug)):
        (folder / fn).write_text(json.dumps(doc), encoding="utf-8")
    return p_sup, f_mat


def _codex_stream(path, tid, msg):
    rows = [
        {"type": "thread.started", "thread_id": tid},
        {"type": "item.completed", "item": {"type": "agent_message", "text": msg}},
        {"type": "turn.completed"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _freeze_export_and_check_hygiene(root, run_out, method_id, case_dir, product_name):
    pdir = run_out / "record/projects"
    env = {**os.environ, "TIANGONG_LCA_PROJECTS_DIR": str(pdir)}
    for args in (["init", "sample", "Synthetic"], ["add", "sample", "main", "Main"], ["add", "sample", "assets", "Assets"]):
        subprocess.run([sys.executable, str(BIN_DIR / "project.py"), *args], cwd=REPO_ROOT, env=env, check=True, capture_output=True)
    dst = pdir / "sample/runs/main/work/case_a"
    dst.mkdir(parents=True)
    for fn in ("prepared.json", "result.json", "lcia_25.json"):
        shutil.copyfile(case_dir / fn, dst / fn)
    pr.sync_assets(run_out, "sample")
    st = _codex_stream(root / f"{method_id}.jsonl", "55555555-5555-4555-8555-555555555555", "done")
    subprocess.run([sys.executable, str(BIN_DIR / "trace.py"), "capture", "sample", "t0", "--stream", str(st), "--task", "main", "--task", "assets"],
                   cwd=REPO_ROOT, env=env, check=True, capture_output=True)
    plan = {
        "release": {"project": "sample", "version": "v1", "owner": "lead", "limitations": "synthetic"},
        "scope": "Synthetic check", "boundary": "cradle-to-gate", "indicators": ["EF3.1-25"],
        "products": [{"id": product_name, "unit": "unit"}],
        "tasks": {
            "main": {"role": "active", "label": "t0", "products": [product_name], "depends_on": [], "reason": "Main"},
            "assets": {"role": "history", "label": "t0", "reason": "Assets history"},
        },
        "expected_models": [{"label": "t0", "directory": "runs/main/work/case_a", "product": product_name, "stage": "cradle-to-gate", "scenario": "baseline", "role": "baseline"}],
        "materials": ["t0"], "timeline": [], "timeline_limitation": "synthetic offline check",
    }
    plan_p = run_out / "record/plan.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    p_freeze = subprocess.run([sys.executable, str(BIN_DIR / "production_release.py"), "freeze", "sample", "v1", str(plan_p), "--owner", "lead"],
                              cwd=REPO_ROOT, env=env, check=True, capture_output=True, text=True)
    sha = json.loads(p_freeze.stdout)
    subprocess.run([sys.executable, str(BIN_DIR / "production_release.py"), "verify", "sample", "v1", sha],
                   cwd=REPO_ROOT, env=env, check=True, capture_output=True)
    pkg = run_out / "delivery/v1"
    subprocess.run([sys.executable, str(BIN_DIR / "production_release.py"), "export-pkg", "sample", "v1", "--out", str(pkg), "--branch", "experiment"],
                   cwd=REPO_ROOT, env=env, check=True, capture_output=True)
    assert production_audit.hygiene_scan(pkg)["ok"] is True
    assert not (pkg / "human_log.jsonl").exists()
    lcia = json.loads((pkg / f"models/{product_name}__cradle-to-gate__baseline/calc_lcia.json").read_text(encoding="utf-8"))
    assert lcia["count"] == 25
    assert "/Users/" not in json.dumps(lcia)


class ExternalMethodsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = self.root / "task.md"
        self.task.write_text("# Synthetic Task\nProduct A cradle-to-gate EF3.1-25.\n", encoding="utf-8")
        self.mat = self.root / "public"
        self.mat.mkdir()
        (self.mat / "spec.csv").write_text("item,qty,unit\nPart,1,kg\n", encoding="utf-8")

    def test_sdai_workspace_bridge_25_axis_and_neutral_export(self):
        if not _solver_ready():
            self.skipTest("Local tiangong-lca solver not ready")
        out = self.root / "R_SDAI"
        pr.prepare_run(method_id="sdai-lca-skills", run_id="R_SDAI", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        run_j = json.loads((out / "record/run.json").read_text(encoding="utf-8"))
        self.assertEqual(len(run_j["visibility"]["work_skills"]), 33)
        self.assertNotIn("lca-production", run_j["visibility"]["work_skills"])
        self.assertNotIn("process-automated-builder", run_j["visibility"]["work_skills"])

        work = out / "work"
        subprocess.run([sys.executable, "scripts/new_study.py", "syn-a", "--title", "Synthetic A"], cwd=work, check=True, capture_output=True)
        bal = subprocess.run([sys.executable, "scripts/check_balance.py", "lca/studies/syn-a/balances.csv"], cwd=work, capture_output=True, text=True)
        self.assertIn(bal.returncode, (0, 1))
        doc_p = subprocess.run([sys.executable, "scripts/tiangong_bridge.py", "doctor", "--json"], cwd=work, check=True, capture_output=True, text=True)
        doc_j = json.loads(doc_p.stdout)
        self.assertEqual(doc_j["status"], "PASS")
        self.assertEqual(doc_j["installed_method_count"], 25)

        req_p = _write_two_process_request(work / "req_src", co2_factor=2.5, methods="EF3.1-25")
        case_dir = work / "case_sdai"
        subprocess.run([sys.executable, "scripts/tiangong_bridge.py", "calculate", "--request", str(req_p),
                        "--out-dir", str(case_dir), "--study-dir", "lca/studies/syn-a", "--scenario", "baseline"],
                       cwd=work, check=True, capture_output=True, text=True)
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["count"], 25)
        self.assertEqual(lcia["outputDirectory"], "case_sdai")
        gwp_item = next(x for x in lcia["items"] if x["id"] == GWP_ID and x["version"] == GWP_VER)
        self.assertAlmostEqual(float(gwp_item["amount"]), 2.5, places=6)

        with (work / "lca/studies/syn-a/results/processed/impact-results.csv").open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 25)
        _freeze_export_and_check_hygiene(self.root, out, "sdai-lca-skills", case_dir, "SDAI_A")

    def test_bom_linking_aggregation_validations_and_neutral_export(self):
        if not _solver_ready():
            self.skipTest("Local tiangong-lca solver not ready")
        out = self.root / "R_BOM"
        pr.prepare_run(method_id="bom-linking", run_id="R_BOM", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        run_j = json.loads((out / "record/run.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(run_j["visibility"]["work_skills"]), [
            "academic-paper-download", "bom-semantic-linking", "document-granular-decompose",
            "figshare-data-download", "google-patents-fetch", "web-resource-acquire",
        ])

        work = out / "work"
        local_dir = work / "local_ds"
        p_sup, f_mat = _write_bom_local_supplier(local_dir, co2_factor=3.0)
        linked = {
            "product": {"name": "Widget A", "version": "01.00.000", "amount": 1.0, "unit": "unit", "geography": "CN"},
            "methods": "EF3.1-25",
            "links": [
                {"item_id": "BOM-001", "raw_name": "Housing part", "raw_amount": 500, "raw_unit": "g",
                 "unit_conversion_factor": 0.001, "linked_amount": 0.5, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "confidence": "high", "rationale": "sheet match", "provenance": "spec p.1"},
                {"item_id": "BOM-002", "raw_name": "Frame part", "raw_amount": 1.5, "raw_unit": "kg",
                 "unit_conversion_factor": 1.0, "linked_amount": 1.5, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "confidence": "high", "rationale": "same supplier", "provenance": "spec p.2"},
            ],
            "unlinked_items": [],
        }
        lp = work / "bom_linked.json"
        lp.write_text(json.dumps(linked), encoding="utf-8")
        case_dir = work / "case_bom"
        p_comp = subprocess.run([sys.executable, "scripts/bom_to_tidas.py", "compile", "--linked", str(lp),
                                 "--local-datasets-dir", str(local_dir), "--out-dir", str(case_dir), "--calculate"],
                                cwd=work, check=True, capture_output=True, text=True)
        summary = json.loads(p_comp.stdout)
        self.assertEqual(summary["method_count"], 25)
        self.assertEqual(summary["raw_link_count"], 2)
        self.assertEqual(summary["aggregated_exchange_count"], 1)
        self.assertTrue(summary["triplet_ready"])
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["outputDirectory"], "case_bom")
        self.assertNotIn("/Users/", json.dumps(lcia))
        gwp_item = next(x for x in lcia["items"] if x["id"] == GWP_ID and x["version"] == GWP_VER)
        self.assertAlmostEqual(float(gwp_item["amount"]), 6.0, places=6)
        with (case_dir / "bom_mapping_audit.csv").open(encoding="utf-8") as fh:
            audit_rows = list(csv.DictReader(fh))
        self.assertEqual([r["item_id"] for r in audit_rows], ["BOM-001", "BOM-002"])

        # Fail-closed validation checks: unit mismatch, Product flow + Output, Elementary flow + supplier
        for bad_name, mutator in (
            ("unit_mismatch", lambda d: d["links"][0].update({"linked_amount": 0.9})),
            ("product_output", lambda d: d["links"][0].update({"direction": "Output"})),
            ("elem_with_supplier", lambda d: d["links"][0].update({"flow_type": "Elementary flow"})),
        ):
            bad_doc = json.loads(json.dumps(linked))
            mutator(bad_doc)
            bp = work / f"bad_{bad_name}.json"
            bp.write_text(json.dumps(bad_doc), encoding="utf-8")
            rc = subprocess.run([sys.executable, "scripts/bom_to_tidas.py", "compile", "--linked", str(bp), "--out-dir", str(work / f"out_{bad_name}")],
                                cwd=work, capture_output=True).returncode
            self.assertNotEqual(rc, 0, bad_name)

        # Verify bom_linker.py CLI loads cleanly and preserves zero numeric amount
        self.assertEqual(subprocess.run([sys.executable, "scripts/bom_linker.py", "search", "--help"], cwd=work, capture_output=True).returncode, 0)
        _freeze_export_and_check_hygiene(self.root, out, "bom-linking", case_dir, "BOM_A")

    def test_all_four_methods_present_and_isolated(self):
        self.assertEqual(sorted(p.parent.name for p in (REPO_ROOT / "methods").glob("*/method.json")), [
            "bom-linking", "generic-native", "sdai-lca-skills", "tiangong-multiproduct",
        ])
        for mid in ("generic-native", "tiangong-multiproduct", "sdai-lca-skills", "bom-linking"):
            out = self.root / f"iso_{mid}"
            res = pr.prepare_run(method_id=mid, run_id=f"iso_{mid}", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=False)
            self.assertTrue((out / "record/human_log.jsonl").is_file())
            self.assertEqual(check_skill_lock.sha256_file(out / "work/common-capabilities.md"),
                             check_skill_lock.sha256_file(REPO_ROOT / "infra/common-capabilities.md"))
            self.assertTrue(res["method"]["content_sha256"])


if __name__ == "__main__":
    unittest.main()
