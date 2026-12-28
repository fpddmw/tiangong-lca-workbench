from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import runpy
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


def _require_solver(tc):
    if os.environ.get("SKIP_SOLVER_TESTS") == "1":
        tc.skipTest("skipped in fast make test (run make test-full or make test-e2e)")
    if not _solver_ready():
        tc.skipTest("Local tiangong-lca solver not ready")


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


def _write_local_supplier(folder, co2_factor=3.0, seed=200):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p_sup, f_mat, fp_id, ug_id = _uid(seed + 1), _uid(seed + 2), _uid(seed + 3), _uid(seed + 4)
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


def _write_minimal_pdf(path, text):
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 40 720 Td ({safe}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    Path(path).write_bytes(bytes(buf))


def _codex_stream(path, tid, msg):
    rows = [
        {"type": "thread.started", "thread_id": tid},
        {"type": "item.completed", "item": {"type": "agent_message", "text": msg}},
        {"type": "turn.completed"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _freeze_export_and_check_hygiene(root, run_out, method_id, case_dir, product_name, indicator="EF3.1-25"):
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
        "scope": "Synthetic check", "boundary": "cradle-to-gate", "indicators": [indicator],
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
    assert json.loads((pkg / "manifest.json").read_text())["indicators"] == [indicator]
    assert isinstance(lcia, dict) and lcia["count"] == (1 if indicator == "GWP100" else 25)
    assert "/Users/" not in json.dumps(lcia)
    return lcia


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

    def test_batch_and_single_results_for_the_same_inputs(self):
        _require_solver(self)
        solver = pr.probe_tools(self.root)["solver"]
        if not (solver["batch"] and solver["kind_all"] and solver["threads"]):
            self.skipTest("This local toolchain only supports single calculation")
        self.assertTrue(solver["engine_sha256"] and solver["cache_manifest_sha256"])

        def cli(*args, fail=False):
            binary = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
            p = subprocess.run([binary, *args, "--json"], cwd=self.root,
                               capture_output=True, text=True, timeout=75)
            self.assertEqual(p.returncode != 0, fail, p.stdout[:600] + p.stderr[:200])
            return json.loads(p.stdout)

        cache = Path(cli("setup", "model-calculation", "--check")["data"]["staticCache"])
        cached = json.loads((cache / "lciamethods/cache_manifest.json").read_text())
        methods = [{"id": m["method_id"], "version": m["method_version"]} for m in cached["methods"]]
        items = []
        for key, amount in (("a", 1.0), ("b", 2.0)):
            request = _write_two_process_request(self.root / key, amount, methods)
            cli("dataset", "model", "prepare", "--input", str(request), "--output", key + ".json")
            cli("dataset", "model", "calculate", "--file", key + ".json", "--output-dir", key + "-single")
            items.append(dict(id=key, file=key + ".json", outputDir=key + "-batch"))
        manifest = self.root / "batch.json"
        manifest.write_text(json.dumps(dict(schemaVersion="lca.model-batch-input.v1", items=items)))
        cli("dataset", "model", "calculate", "--batch", str(manifest), "--jobs", "2", "--threads", "1")
        for key in ("a", "b"):
            results = []
            for mode in ("single", "batch"):
                name = key + "-" + mode
                cli("calculation", "result", "--dir", name, "--kind", "all", "--output-dir", name + "-out")
                result = {}
                for kind in ("lcia", "activities", "lci", "contributions"):
                    obj = json.loads((self.root / (name + "-out") / (kind + ".json")).read_text())
                    obj.pop("outputDirectory", None)
                    result[kind] = obj
                self.assertEqual(result["lcia"]["count"], len(methods))
                results.append(result)
            self.assertEqual(*results)
        bad = [dict(items[0], outputDir="x"), dict(items[1], file="missing.json", outputDir="y")]
        manifest.write_text(json.dumps(dict(schemaVersion="lca.model-batch-input.v1", items=bad)))
        self.assertEqual(cli("dataset", "model", "calculate", "--batch", str(manifest), fail=True)["status"], "failed")

    def test_all_six_methods_present_and_isolated(self):
        expected_ids = ["ai-agents-for-lca", "generic-native", "lciminer", "parakeet-bom", "sdai-lca-skills", "tiangong-multiproduct"]
        self.assertEqual(sorted(p.parent.name for p in (REPO_ROOT / "methods").glob("*/method.json")), expected_ids)
        expected_counts = {
            "generic-native": 5, "tiangong-multiproduct": 20, "sdai-lca-skills": 33,
            "parakeet-bom": 6, "ai-agents-for-lca": 6, "lciminer": 6,
        }
        for mid in expected_ids:
            out = self.root / f"iso_{mid}"
            res = pr.prepare_run(method_id=mid, run_id=f"iso_{mid}", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=False)
            rj = json.loads((out / "record/run.json").read_text(encoding="utf-8"))
            self.assertEqual(len(rj["visibility"]["work_skills"]), expected_counts[mid], mid)
            self.assertTrue((out / "record/human_log.jsonl").is_file())
            self.assertEqual(check_skill_lock.sha256_file(out / "work/common-capabilities.md"),
                             check_skill_lock.sha256_file(REPO_ROOT / "infra/common-capabilities.md"))
            self.assertTrue(res["method"]["content_sha256"])
            if mid != "tiangong-multiproduct":
                self.assertNotIn("lca-production", rj["visibility"]["work_skills"])
                self.assertNotIn("lca-research-planning", rj["visibility"]["work_skills"])
                self.assertNotIn("lca-modeling-decisions", rj["visibility"]["work_skills"])
                self.assertNotIn("process-automated-builder", rj["visibility"]["work_skills"])

    def test_versioned_parakeet_process_and_full_unit_chain(self):
        script = REPO_ROOT / "methods/parakeet-bom/scripts/bom_linker.py"
        function = runpy.run_path(str(script))["_enrich_candidate"]
        pid, flow = _write_local_supplier(self.root / "sup")
        docs = {"process": ("supplier", pid), "flow": ("f_mat", flow),
                "flowproperty": ("fp", _uid(203)), "unitgroup": ("ug", _uid(204))}
        calls = []

        def read_cli(args):
            kind, action = args[1:3]
            source, expected_id = docs[kind]
            self.assertEqual(args[3:7], ["--id", expected_id, "--version", "01.00.000"])
            calls.append((kind, action))
            if action == "get-result":
                path = Path(args[args.index("--output") + 1])
                path.write_text(json.dumps(dict(complete=True, data=dict(nonzeroCount=8))))
                return 0, {"status": "completed"}
            data = json.loads((self.root / "sup" / (source + ".json")).read_text())
            return 0, {"status": "completed", "data": {"content": data}}

        function.__globals__["_run_cli"] = read_cli
        candidate = dict(process_uuid=pid, process_version="01.00.000")
        function(candidate, [])
        self.assertEqual(calls, [(kind, "get") for kind in docs] + [("process", "get-result")])
        self.assertEqual((candidate["reference_unit"], candidate["lci_status"]), ("kg", "ok"))
        def incomplete_cli(args):
            rc, data = read_cli(args)
            if args[2] == "get-result":
                path = Path(args[args.index("--output") + 1])
                path.write_text(json.dumps(dict(complete=False, data=dict(nonzeroCount=8))))
            return rc, data

        function.__globals__["_run_cli"] = incomplete_cli
        candidate = dict(process_uuid=pid, process_version="01.00.000")
        function(candidate, [])
        self.assertEqual(candidate["lci_status"], "incomplete")
        supplier = self.root / "sup/supplier.json"
        raw = json.loads(supplier.read_text())
        raw["processDataSet"]["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"] = "99"
        supplier.write_text(json.dumps(raw))
        candidate = dict(process_uuid=pid, process_version="01.00.000")
        warnings = []
        function(candidate, warnings)
        self.assertEqual(candidate["detail_status"], "unresolved_reference")
        self.assertNotIn("reference_unit", candidate)
        self.assertTrue(warnings)

    def test_parallel_study_updates_and_rerun(self):
        script = REPO_ROOT / "methods/sdai-lca-skills/scripts/tiangong_bridge.py"
        save = runpy.run_path(str(script))["_save_study_tables"]
        scenarios = {f"P{i}::baseline" for i in range(12)}
        directory = self.root / "results/processed"
        impact, contribution = directory / "impact-results.csv", directory / "contribution-results.csv"

        def write(key):
            rows = [dict(scenario=key, value=1)]
            save(self.root, key, rows, rows)

        def read(path):
            with path.open(newline="") as fh:
                rows = list(csv.DictReader(fh))
            result = {row["scenario"]: row["value"] for row in rows}
            self.assertEqual(len(rows), len(result))
            return result

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(write, scenarios))
        key = "P1::baseline"
        save(self.root, key, [dict(scenario=key, value=7)], [])
        self.assertEqual(set(read(impact)), scenarios)
        self.assertEqual(read(impact)[key], "7")
        self.assertEqual(set(read(contribution)), scenarios - {key})
        contribution.write_text("bad_header\n")
        with self.assertRaisesRegex(ValueError, "header"):
            write(key)
        self.assertEqual(read(impact)[key], "7")

    def test_single_gwp_for_native_and_four_adapters(self):
        """Same synthetic 6 kg CO2 result through each real compiler and package exporter."""
        _require_solver(self)
        self.task.write_text("Synthetic product A at factory gate. GWP100 only.\n")
        methods = [dict(id=GWP_ID, version=GWP_VER)]
        local = {
            "ai-agents-for-lca": ("inventory_to_tidas.py", "--inventory"),
            "lciminer": ("lci_to_tidas.py", "--lci"),
            "parakeet-bom": ("bom_to_tidas.py", "--linked"),
        }
        for mid in ["generic-native", "sdai-lca-skills", *local]:
            with self.subTest(method=mid):
                out = self.root / mid
                pr.prepare_run(method_id=mid, run_id="single", task_file=self.task,
                               materials_dir=self.mat, out_dir=out, probe_env=False)
                work = out / "work"
                case = work / "run"

                def run(*cmd):
                    p = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
                    self.assertEqual(p.returncode, 0, p.stderr + p.stdout)

                if mid == "generic-native":
                    request = _write_two_process_request(work / "src", 6, methods)
                    cli = os.environ.get("TIANGONG_LCA_BIN") or "tiangong-lca"
                    run(cli, "dataset", "model", "prepare", "--input", request, "--output", "input.json", "--json")
                    run(cli, "dataset", "model", "calculate", "--file", "input.json", "--output-dir", "run", "--json")
                    run(cli, "calculation", "result", "--dir", "run", "--kind", "lcia", "--output", "run/lcia_25.json", "--json")
                elif mid == "sdai-lca-skills":
                    for pid, value in (("A", 6), ("B", 7)):
                        request = _write_two_process_request(work / pid, value, methods)
                        run(sys.executable, "scripts/tiangong_bridge.py", "calculate", "--request", request,
                            "--out-dir", "run" if pid == "A" else "run-B", "--study-dir", "study",
                            "--product-id", pid, "--functional-unit", "1 " + pid)
                    with (work / "study/results/processed/impact-results.csv").open() as fh:
                        rows = list(csv.DictReader(fh))
                    self.assertEqual([(r["scenario"], r["functional_unit"], float(r["value"])) for r in rows],
                                     [("A::baseline", "1 A", 6), ("B::baseline", "1 B", 7)])
                else:
                    supplier, flow = _write_local_supplier(work / "local_ds", co2_factor=3.0)
                    item = dict(item_id="item", field_path="materials.sheet", raw_name="Alloy", raw_amount=2,
                                raw_unit="kg", unit_conversion_factor=1, linked_amount=2, linked_unit="kg",
                                process_uuid=supplier, process_version="01.00.000", flow_uuid=flow,
                                flow_version="01.00.000", flow_type="Product flow", direction="Input",
                                confidence="high", source_doc="spec.csv", source_url_or_doc="spec.csv",
                                stage="manufacturing", source_page=1, source_table="T1",
                                provenance="synthetic", rationale="synthetic")
                    doc = dict(product=dict(name="Product A", amount=1, unit="unit", version="01.00.000",
                                            geography="CN"), methods=methods, direct_emissions=[], unlinked_items=[])
                    doc["links" if mid == "parakeet-bom" else "items"] = [item]
                    if mid == "ai-agents-for-lca":
                        doc["self_play"] = dict(rounds=2, critique_is_complete=True)
                    if mid == "lciminer":
                        doc["audit_status"] = dict(numeric_passed=True, logic_passed=True, struct_passed=True,
                                                   reflection_attempts=1, reflection_result="0")
                    (work / "linked.json").write_text(json.dumps(doc))
                    script, flag = local[mid]
                    run(sys.executable, "scripts/" + script, "compile", flag, "linked.json",
                        "--local-datasets-dir", "local_ds", "--out-dir", "run", "--calculate")
                result = _freeze_export_and_check_hygiene(self.root, out, mid, case, "P1", "GWP100")
                item, = result["items"]
                self.assertEqual((item["id"], item["version"]), (GWP_ID, GWP_VER))
                self.assertAlmostEqual(float(item["amount"]), 6)

    def test_sdai_workspace_bridge_25_axis_and_neutral_export(self):
        _require_solver(self)
        out = self.root / "R_SDAI"
        pr.prepare_run(method_id="sdai-lca-skills", run_id="R_SDAI", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        work = out / "work"
        subprocess.run([sys.executable, "scripts/new_study.py", "syn-a", "--title", "Synthetic A"], cwd=work, check=True, capture_output=True)
        doc_p = subprocess.run([sys.executable, "scripts/tiangong_bridge.py", "doctor", "--json"], cwd=work, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(doc_p.stdout)["status"], "PASS")
        req_p = _write_two_process_request(work / "req_src", co2_factor=2.5, methods="EF3.1-25")
        case_dir = work / "case_sdai"
        subprocess.run([sys.executable, "scripts/tiangong_bridge.py", "calculate", "--request", str(req_p),
                        "--out-dir", str(case_dir), "--study-dir", "lca/studies/syn-a", "--scenario", "baseline"],
                       cwd=work, check=True, capture_output=True, text=True)
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["outputDirectory"], "case_sdai")
        gwp_item = next(x for x in lcia["items"] if x["id"] == GWP_ID and x["version"] == GWP_VER)
        self.assertAlmostEqual(float(gwp_item["amount"]), 2.5, places=6)
        with (work / "lca/studies/syn-a/results/processed/impact-results.csv").open(encoding="utf-8") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), 25)
        _freeze_export_and_check_hygiene(self.root, out, "sdai-lca-skills", case_dir, "SDAI_A")

    def test_parakeet_bom_prompts_aggregation_and_neutral_export(self):
        _require_solver(self)
        out = self.root / "R_PK"
        pr.prepare_run(method_id="parakeet-bom", run_id="R_PK", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        work = out / "work"
        for stage in ("text_clean", "reference_prods", "best_eif"):
            p = subprocess.run([sys.executable, "prompts/parakeet_prompts.py", "show", stage], cwd=work, check=True, capture_output=True, text=True)
            self.assertGreater(len(p.stdout), 500)
        self.assertTrue((work / "LICENSE.txt").is_file() and (work / "NOTICE.txt").is_file())

        local_dir = work / "local_ds"
        p_sup, f_mat = _write_local_supplier(local_dir, co2_factor=3.0, seed=200)
        linked = {
            "product": {"name": "Widget A", "version": "01.00.000", "amount": 1.0, "unit": "unit", "geography": "CN"},
            "methods": "EF3.1-25",
            "links": [
                {"item_id": "BOM-001", "raw_name": "Housing part", "raw_amount": 500, "raw_unit": "g",
                 "unit_conversion_factor": 0.001, "linked_amount": 0.5, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "confidence": "high", "rationale": "sheet", "provenance": "spec p.1"},
                {"item_id": "BOM-002", "raw_name": "Frame part", "raw_amount": 1.5, "raw_unit": "kg",
                 "unit_conversion_factor": 1.0, "linked_amount": 1.5, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "confidence": "high", "rationale": "same", "provenance": "spec p.2"},
            ],
            "unlinked_items": [],
        }
        lp = work / "bom_linked.json"
        lp.write_text(json.dumps(linked), encoding="utf-8")
        case_dir = work / "case_pk"
        p_comp = subprocess.run([sys.executable, "scripts/bom_to_tidas.py", "compile", "--linked", str(lp),
                                 "--local-datasets-dir", str(local_dir), "--out-dir", str(case_dir), "--calculate"],
                                cwd=work, check=True, capture_output=True, text=True)
        summary = json.loads(p_comp.stdout)
        self.assertEqual((summary["method_count"], summary["raw_link_count"], summary["aggregated_exchange_count"]), (25, 2, 1))
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["outputDirectory"], "case_pk")
        self.assertAlmostEqual(float(next(x for x in lcia["items"] if x["id"] == GWP_ID)["amount"]), 6.0, places=6)
        for mut in (
            lambda d: d["links"][0].update({"linked_amount": 0.9}),
            lambda d: d["links"][0].update({"direction": "Output"}),
            lambda d: d["links"][0].update({"flow_type": "Elementary flow"}),
        ):
            bad = json.loads(json.dumps(linked)); mut(bad)
            bp = work / "bad_pk.json"; bp.write_text(json.dumps(bad), encoding="utf-8")
            self.assertNotEqual(subprocess.run([sys.executable, "scripts/bom_to_tidas.py", "compile", "--linked", str(bp), "--out-dir", str(work / "bad_pk_out")], cwd=work, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "scripts/bom_linker.py", "search", "--help"], cwd=work, capture_output=True).returncode, 0)
        _freeze_export_and_check_hygiene(self.root, out, "parakeet-bom", case_dir, "PK_A")

    def test_ai_agents_selfplay_compile_25_axis_and_neutral_export(self):
        _require_solver(self)
        out = self.root / "R_AIA"
        pr.prepare_run(method_id="ai-agents-for-lca", run_id="R_AIA", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        work = out / "work"
        self.assertTrue((work / "LICENSE").is_file() and (work / "THIRD_PARTY_NOTICES.md").is_file())
        self.assertTrue((work / "upstream_ref/agents/self_play.py").is_file() and (work / "upstream_ref/schemas/delta_lca.py").is_file())

        local_dir = work / "local_ds"
        p_sup, f_mat = _write_local_supplier(local_dir, co2_factor=3.0, seed=300)
        inv = {
            "product": {"name": "Device A", "version": "01.00.000", "amount": 1.0, "unit": "unit", "geography": "CN"},
            "self_play": {"rounds": 2, "critique_is_complete": True, "schema_ref": "selfplay/device/schema.json", "final_feedback": "Complete"},
            "methods": "EF3.1-25",
            "direct_emissions": [],
            "items": [
                {"item_id": "SP-001", "field_path": "materials.housing", "raw_name": "Alloy", "raw_amount": 1000, "raw_unit": "g",
                 "unit_conversion_factor": 0.001, "linked_amount": 1.0, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "source_url_or_doc": "teardown.md", "rationale": "sheet"},
                {"item_id": "SP-002", "field_path": "materials.bracket", "raw_name": "Alloy", "raw_amount": 0.5, "raw_unit": "kg",
                 "unit_conversion_factor": 1.0, "linked_amount": 0.5, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "source_url_or_doc": "spec.pdf p.2", "rationale": "same"},
            ],
            "unlinked_items": [],
        }
        ip = work / "inv.json"; ip.write_text(json.dumps(inv), encoding="utf-8")
        case_dir = work / "case_aia"
        subprocess.run([sys.executable, "scripts/inventory_to_tidas.py", "compile", "--inventory", str(ip),
                        "--local-datasets-dir", str(local_dir), "--out-dir", str(case_dir), "--calculate"],
                       cwd=work, check=True, capture_output=True, text=True)
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["outputDirectory"], "case_aia")
        self.assertAlmostEqual(float(next(x for x in lcia["items"] if x["id"] == GWP_ID)["amount"]), 4.5, places=6)

        extended = json.loads(json.dumps(inv))
        extended["self_play"]["rounds"] = 6
        (work / "extra.json").write_text(json.dumps(extended))
        subprocess.run([sys.executable, "scripts/inventory_to_tidas.py", "compile", "--inventory", "extra.json",
                        "--out-dir", "extended"], cwd=work, check=True, capture_output=True)
        status = json.loads((work / "extended/compile_summary.json").read_text())
        self.assertEqual((status["self_play_rounds"], status["self_play_status"]), (6, "over_limit"))
        inc = json.loads(json.dumps(inv)); inc["self_play"]["critique_is_complete"] = False
        inc_p = work / "inv_inc.json"; inc_p.write_text(json.dumps(inc), encoding="utf-8")
        self.assertNotEqual(subprocess.run([sys.executable, "scripts/inventory_to_tidas.py", "compile", "--inventory", str(inc_p), "--out-dir", str(work / "inc_out")], cwd=work, capture_output=True).returncode, 0)
        subprocess.run([sys.executable, "scripts/inventory_to_tidas.py", "compile", "--inventory", str(inc_p), "--out-dir", str(work / "inc_ok"), "--allow-incomplete"], cwd=work, check=True, capture_output=True)
        self.assertEqual(json.loads((work / "inc_ok/compile_summary.json").read_text(encoding="utf-8"))["self_play_status"], "incomplete")
        _freeze_export_and_check_hygiene(self.root, out, "ai-agents-for-lca", case_dir, "AIA_A")

    def test_lciminer_pdf_helper_reflection_gate_and_neutral_export(self):
        _require_solver(self)
        out = self.root / "R_LCI"
        pr.prepare_run(method_id="lciminer", run_id="R_LCI", task_file=self.task, materials_dir=self.mat, out_dir=out, probe_env=True)
        work = out / "work"
        pdf_p = work / "sample_eia.pdf"
        _write_minimal_pdf(pdf_p, "Table 1 Energy 100 kWh Steel 2.0 kg CO2 8.0 kg")
        scan_p = work / "scan.json"
        subprocess.run([sys.executable, "scripts/pdf_page_helper.py", "scan", "--pdf", str(pdf_p), "--out", str(scan_p)], cwd=work, check=True, capture_output=True)
        self.assertEqual(json.loads(scan_p.read_text(encoding="utf-8"))["page_count"], 1)
        rend_dir = work / "rendered"
        subprocess.run([sys.executable, "scripts/pdf_page_helper.py", "render", "--pdf", str(pdf_p), "--pages", "1", "--out-dir", str(rend_dir)], cwd=work, check=True, capture_output=True)
        self.assertTrue((rend_dir / "render_manifest.json").is_file())

        local_dir = work / "local_ds"
        p_sup, f_mat = _write_local_supplier(local_dir, co2_factor=4.0, seed=400)
        lci = {
            "product": {"name": "Material A", "version": "01.00.000", "amount": 1.0, "unit": "unit", "geography": "CN"},
            "audit_status": {"numeric_passed": True, "logic_passed": True, "struct_passed": True, "reflection_attempts": 1, "reflection_result": "0"},
            "methods": "EF3.1-25",
            "direct_emissions": [],
            "items": [
                {"item_id": "LCI-001", "stage": "manufacturing", "raw_name": "Alloy", "raw_amount": 1200, "raw_unit": "g",
                 "unit_conversion_factor": 0.001, "linked_amount": 1.2, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "source_doc": "sample_eia.pdf", "source_page": 1, "source_table": "Table 1"},
                {"item_id": "LCI-002", "stage": "manufacturing", "raw_name": "Alloy", "raw_amount": 0.8, "raw_unit": "kg",
                 "unit_conversion_factor": 1.0, "linked_amount": 0.8, "linked_unit": "kg",
                 "process_uuid": p_sup, "process_version": "01.00.000", "flow_uuid": f_mat, "flow_version": "01.00.000",
                 "flow_type": "Product flow", "direction": "Input", "source_doc": "sample_eia.pdf", "source_page": 1, "source_table": "Table 1"},
            ],
            "unlinked_items": [],
        }
        lp = work / "lci_linked.json"; lp.write_text(json.dumps(lci), encoding="utf-8")
        case_dir = work / "case_lci"
        subprocess.run([sys.executable, "scripts/lci_to_tidas.py", "compile", "--lci", str(lp),
                        "--local-datasets-dir", str(local_dir), "--out-dir", str(case_dir), "--calculate"],
                       cwd=work, check=True, capture_output=True, text=True)
        lcia = json.loads((case_dir / "lcia_25.json").read_text(encoding="utf-8"))
        self.assertEqual(lcia["outputDirectory"], "case_lci")
        self.assertAlmostEqual(float(next(x for x in lcia["items"] if x["id"] == GWP_ID)["amount"]), 8.0, places=6)

        extended = json.loads(json.dumps(lci))
        extended["audit_status"]["reflection_attempts"] = 4
        (work / "extra.json").write_text(json.dumps(extended))
        subprocess.run([sys.executable, "scripts/lci_to_tidas.py", "compile", "--lci", "extra.json",
                        "--out-dir", "extended"], cwd=work, check=True, capture_output=True)
        status = json.loads((work / "extended/compile_summary.json").read_text())
        self.assertEqual((status["audit_status"]["reflection_attempts"], status["audit_gate_status"]), (4, "over_limit"))
        bad_refl = json.loads(json.dumps(lci)); bad_refl["audit_status"]["reflection_result"] = "1"
        bp = work / "bad_refl.json"; bp.write_text(json.dumps(bad_refl), encoding="utf-8")
        self.assertNotEqual(subprocess.run([sys.executable, "scripts/lci_to_tidas.py", "compile", "--lci", str(bp), "--out-dir", str(work / "refl_bad")], cwd=work, capture_output=True).returncode, 0)
        subprocess.run([sys.executable, "scripts/lci_to_tidas.py", "compile", "--lci", str(bp), "--out-dir", str(work / "refl_ok"), "--allow-unresolved"], cwd=work, check=True, capture_output=True)
        self.assertEqual(json.loads((work / "refl_ok/compile_summary.json").read_text(encoding="utf-8"))["audit_gate_status"], "unresolved")
        _freeze_export_and_check_hygiene(self.root, out, "lciminer", case_dir, "LCI_A")


if __name__ == "__main__":
    unittest.main()
