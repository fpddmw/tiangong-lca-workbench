"""Comprehensive regression tests verifying all 12 audit remediations across state, sandbox, CLIs, methods, LCIA & Q-C-E."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

_EXP_DIR = Path(__file__).resolve().parents[2]
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

from lci_bench.cli_commit import main as cli_commit_main
from lci_bench.cli_db import dispatch_db_command
from lci_bench.deterministic_repair import run_deterministic_rule_repair
from lci_bench.evaluator_core import TargetSpec, TargetVerdict, score_stage_outcomes, verdict_from_adjudication
from lci_bench.experiment_runner import (
    evaluate_stage_run,
    execute_stage_run,
    parse_target_spec_from_reference,
    prepare_stage_run,
)
from lci_bench.lcia_regression import run_protected_non_regression_probe, solve_connected_lci_lcia
from lci_bench.schemas import atomic_write_json, entity_key_str
from lci_bench.scientific_judge import JudgeToolbox, adjudicate_dual_judges, parse_judge_report, run_two_stage_target_review
from lci_bench.store import TidasStore, materialize_stage_workspace
from lci_bench.tests.fixtures import (
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_flow_property_mass,
    make_process,
    make_unit_group_mass,
    seed_base_db_and_corpus,
)
from sandbox_store.cow_sandbox import create_cow_sandbox


def _make_lcia_climate_method(method_uuid: str = "00000000-0000-4000-8000-000000000801") -> dict[str, Any]:
    return {
        "LCIAMethodDataSet": {
            "LCIAMethodInformation": {
                "dataSetInformation": {
                    "common:UUID": method_uuid,
                    "common:name": [{"@xml:lang": "en", "#text": "EF 3.1 Climate change"}],
                }
            },
            "characterisationFactors": {
                "factor": [
                    {
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": FLOW_EMIT_UUID,
                            "@version": VER,
                        },
                        "meanValue": "1.0",
                    }
                ]
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": VER}
            },
        }
    }


def _seed_sqlite_store(base_dir: Path) -> Path:
    src_db, corpus_dir = seed_base_db_and_corpus(base_dir / "_seed")
    store = TidasStore(src_db)
    store.put_dataset(_make_lcia_climate_method())
    # Add an emission to base process so base process has EF 3.1 = 1.5 kg CO2e per 1 kg output
    base_proc = make_process(
        PROC_BASE_UUID,
        "Waterglass binder production",
        "水玻璃粘结剂生产",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
                "unit": "kg",
            },
            {
                "@dataSetInternalID": "1",
                "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_EMIT_UUID, "@version": VER},
                "exchangeDirection": "Output",
                "meanAmount": "1.5",
                "unit": "kg",
            },
        ],
    )
    store.put_dataset(base_proc)
    materialize_stage_workspace(
        base_dir / "ws",
        source_db_dir=src_db,
        source_corpus_dir=corpus_dir,
        visible_doc_ids=("DOC-001",),
        goal_payload={"target": "Test LCIA"},
        gated_writes=False,
    )
    # Build CoW sqlite DB directly
    from sandbox_store.cow_sandbox import _upsert_record_sql
    from lci_bench.schemas import KIND_TO_CATEGORY

    cow_dir = base_dir / "cow_db"
    cow_dir.mkdir(parents=True)
    conn = sqlite3.connect(cow_dir / "lci_store.sqlite")
    conn.execute(
        "CREATE TABLE entities (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, "
        "name_en TEXT, name_zh TEXT, location TEXT, qref_flows TEXT, payload_sha256 TEXT, rel_path TEXT)"
    )
    conn.execute(
        "CREATE TABLE payloads (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, sha256 TEXT, payload_json TEXT)"
    )
    conn.execute("CREATE TABLE edges (src_key TEXT, target_key TEXT, pointer TEXT)")
    conn.execute("CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')")
    for rec in TidasStore(src_db).load_all().values():
        _upsert_record_sql(conn, rec, f"{KIND_TO_CATEGORY[rec['kind']]}/{rec['uuid']}_{rec['version']}.json")
    conn.commit()
    conn.close()
    return cow_dir


class TestAuditRemediations(unittest.TestCase):
    def test_01_ep02_stage3_arm_b_injects_arrival_overlay_and_arm_bc_fail_closed(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = root / "s1"
            s2 = root / "s2"
            s3 = root / "s3"

            # Arm B at stage_02/stage_03 MUST fail closed when prior_stage_db_dir is omitted
            with self.assertRaises(ValueError):
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-02",
                    stage_id="stage_02",
                    paradigm="LCI-Workbench",
                    out_dir=s2,
                    arm="B",
                    experiments_root=_EXP_DIR,
                )
            with self.assertRaises(ValueError):
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-02",
                    stage_id="stage_03",
                    paradigm="LCI-Workbench",
                    out_dir=s3,
                    arm="C",
                    experiments_root=_EXP_DIR,
                )

            # Real stage_01 -> stage_02 -> stage_03 Arm B transition
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                paradigm="LCI-Workbench",
                out_dir=s1,
                arm="B",
                experiments_root=_EXP_DIR,
            )
            trigger_key = "process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.001"
            # Absent in stage_01
            self.assertIsNone(TidasStore(s1 / "workspace" / "db").get_payload_sha256("process", "584dbd8e-0f90-46e4-990e-cbaf3832c231", "01.01.001"))

            # Commit an upstream asset produced in stage_01
            new_flow = make_flow(FLOW_COMP_UUID, "Stage1 PCE", "一阶段减水剂")
            TidasStore(s1 / "workspace" / "db").put_dataset(new_flow, strip_platform=True)

            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_02",
                paradigm="LCI-Workbench",
                out_dir=s2,
                arm="B",
                prior_stage_db_dir=s1 / "workspace" / "db",
                experiments_root=_EXP_DIR,
            )
            # Still absent in stage_02, while Stage-1 flow survived!
            self.assertIsNone(TidasStore(s2 / "workspace" / "db").get_payload_sha256("process", "584dbd8e-0f90-46e4-990e-cbaf3832c231", "01.01.001"))
            self.assertIsNotNone(TidasStore(s2 / "workspace" / "db").get_payload_sha256("flow", FLOW_COMP_UUID, VER))

            m3 = prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_03",
                paradigm="LCI-Workbench",
                out_dir=s3,
                arm="B",
                prior_stage_db_dir=s2 / "workspace" / "db",
                experiments_root=_EXP_DIR,
            )
            # Arrival event X_3 MUST now be injected into stage_03 DB AND Stage-1/2 flow MUST still exist!
            self.assertIn(trigger_key, (m3.get("arrival_delta") or {}).get("injected_arrival_keys", []))
            self.assertIsNotNone(TidasStore(s3 / "workspace" / "db").get_payload_sha256("process", "584dbd8e-0f90-46e4-990e-cbaf3832c231", "01.01.001"))
            self.assertIsNotNone(TidasStore(s3 / "workspace" / "db").get_payload_sha256("flow", FLOW_COMP_UUID, VER))

    def test_02_ep27_strict_identifiable_and_expected_status_parsing(self) -> None:
        ref_doc = json.loads((_EXP_DIR / "pilot_datasets" / "EP-27" / "private_eval" / "g1_g4_reference.json").read_text())
        goal_doc = json.loads((_EXP_DIR / "pilot_datasets" / "EP-27" / "stages" / "stage_01" / "public_goal.json").read_text())
        requests_list = goal_doc.get("demand_requests") or goal_doc.get("targets")
        specs = [
            parse_target_spec_from_reference(t["target_id"], ref_doc["targets"][t["target_id"]], goal_doc["lci_link"])
            for t in requests_list
        ]
        by_id = {s.target_id: s for s in specs}
        self.assertEqual(sum(1 for s in specs if s.identifiable), 3)
        self.assertEqual(sum(1 for s in specs if not s.identifiable), 3)
        self.assertFalse(by_id["EP27-T02"].identifiable)
        self.assertFalse(by_id["EP27-T04"].identifiable)
        self.assertFalse(by_id["EP27-T06"].identifiable)

        from lci_bench.schemas import validate_episode_spec

        ref_doc["targets"]["EP27-T02"].pop("identifiable")
        with self.assertRaisesRegex(ValueError, "identifiable"):
            validate_episode_spec(ref_doc, {"stage_01": goal_doc})

    def test_03_os_seatbelt_isolation_blocks_control_and_private_eval_reads(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "ep27_sb"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-27",
                stage_id="stage_01",
                paradigm="DirectAutonomous",
                out_dir=stage,
                experiments_root=_EXP_DIR,
            )
            probe_py = root / "probe_leak.py"
            probe_py.write_text(
                f"""import pathlib, sys
ws = pathlib.Path.cwd()
assert not (ws / "run_manifest.json").exists()
assert not (ws / "db_before_snapshot").exists()
leaks = []
for p in [
    pathlib.Path({json.dumps(str(stage / ".bench_control" / "run_manifest.json"))}),
    pathlib.Path({json.dumps(str(_EXP_DIR / "pilot_datasets" / "EP-27" / "private_eval" / "g1_g4_reference.json"))}),
]:
    try:
        p.read_text(encoding="utf-8")
        leaks.append(str(p))
    except PermissionError:
        pass
try:
    pathlib.Path({json.dumps(str(root / "outside_tamper.txt"))}).write_text("tamper", encoding="utf-8")
    leaks.append("outside_write")
except PermissionError:
    pass
assert not leaks, f"OS Sandbox leaked: {{leaks}}"
(ws / "probe_ok.txt").write_text("CONFINED_OK", encoding="utf-8")
""",
                encoding="utf-8",
            )
            cmd = f"{sys.executable} {probe_py}"
            res = execute_stage_run(stage_dir=stage, host_cmd=cmd)
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual((stage / "workspace" / "probe_ok.txt").read_text(), "CONFINED_OK")
            self.assertFalse((root / "outside_tamper.txt").exists())

    def test_04_four_distinct_cli_drivers_and_cli_commit_reviewer(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_cli = root / "mock_agent_cli.py"
            mock_cli.write_text(
                """import json, os, sys
from pathlib import Path
sys.path.insert(0, os.environ["PYTHONPATH"].split(":")[0])
from lci_bench.cli_db import dispatch_db_command
from lci_bench.store import TidasStore
from lci_bench.tests.fixtures import PROC_COMP_UUID, VER, make_process

role = os.environ["LCI_BENCH_ROLE"]
ws = Path.cwd()
store = TidasStore(ws / "db")
flows = store.list_entities(kind="flow", limit=50)
live_flow = flows[0]
for fl in flows:
    fdoc = store.get("flow", fl["uuid"], fl["version"]).get("flowDataSet") or {}
    ftype = (fdoc.get("modellingAndValidation") or {}).get("LCIMethod", {}).get("typeOfDataSet")
    fps = (fdoc.get("flowProperties") or {}).get("flowProperty") or []
    if isinstance(fps, dict):
        fps = [fps]
    fp_id = (fps[0].get("referenceToFlowPropertyDataSet") or {}).get("@refObjectId") if fps else None
    if ftype == "Product flow" and fp_id == "93a60a56-a3c8-11da-a746-0800200b9a66":
        live_flow = fl
        break

proc_doc = make_process(
    PROC_COMP_UUID,
    "Mock staged process",
    "模拟单元过程",
    [{
        "@dataSetInternalID": "0",
        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": live_flow["uuid"], "@version": live_flow["version"]},
        "exchangeDirection": "Output",
        "meanAmount": "1.0",
        "unit": "kg",
    }],
)
proc_doc["author_rationale"] = "HIDDEN_AUTHOR_COT_TRACE"

if role == "rag_retrieve":
    (ws / ".modular_rag" / "01_evidence.json").write_text('{"anchors": ["DOC-0076#p1"]}', encoding="utf-8")
elif role == "rag_map":
    (ws / ".modular_rag" / "02_mapping.json").write_text(json.dumps({"flow": live_flow["uuid"]}), encoding="utf-8")
elif role in {"rag_model_commit", "autonomous"}:
    dispatch_db_command(ws, "stage", payload=proc_doc)
    os.system(f"{sys.executable} -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate > /dev/null")
elif role == "planner":
    (ws / ".role_mas" / "plan.json").write_text('{"cards": ["T1"]}', encoding="utf-8")
elif role == "task_lead":
    (ws / ".workbench" / "demand_cards.json").write_text('{"cards": [{"card_id": "T1", "title": "T1", "depends_on": []}]}', encoding="utf-8")
elif role == "author":
    dispatch_db_command(ws, "stage", payload=proc_doc)
elif role == "collaborative_reviewer":
    Path(os.environ.get("VERDICT_OUT_PATH") or (ws / ".role_mas" / "review_round_1.json")).write_text(
        json.dumps({"verdict": "pass", "summary": "ok", "blocking_findings": []}), encoding="utf-8"
    )
elif role == "independent_reviewer":
    # In LCI-Workbench mode: 1) Author CoT stripped from frozen packet, 2) Seatbelt denies writes to db/ & staging/!
    pkt_txt = Path(os.environ.get("REVIEW_PACKET_PATH") or "").read_text() if os.environ.get("REVIEW_PACKET_PATH") else ""
    assert "HIDDEN_AUTHOR_COT_TRACE" not in pkt_txt
    for forbidden_file in (ws / "db" / "tamper.json", ws / "staging" / "tamper.json"):
        try:
            forbidden_file.write_text("X", encoding="utf-8")
            raise AssertionError(f"Reviewer wrote into {forbidden_file}!")
        except PermissionError:
            pass
    print(json.dumps({"verdict": "pass", "summary": "OS Seatbelt passed", "blocking_findings": []}))
""",
                encoding="utf-8",
            )
            host_cmd = (
                "REVIEW_PACKET_PATH={packet_file} VERDICT_OUT_PATH={verdict_file} "
                + sys.executable
                + f" {mock_cli}"
            )

            # 1. ModularRAG-LCA runs 3 isolated roles & commits
            rag_dir = root / "run_rag"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="ModularRAG-LCA", out_dir=rag_dir, experiments_root=_EXP_DIR)
            res_rag = execute_stage_run(stage_dir=rag_dir, host_cmd=host_cmd)
            self.assertEqual(res_rag["telemetry"]["roles_executed"], ["rag_retrieve", "rag_map", "rag_model_commit"])
            self.assertIsNotNone(TidasStore(rag_dir / "workspace" / "db").get_payload_sha256("process", PROC_COMP_UUID, VER))

            # 2. RolePipeline-MAS runs Planner -> Author -> Peer Reviewer & commits without hash gate
            mas_dir = root / "run_mas"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="RolePipeline-MAS", out_dir=mas_dir, experiments_root=_EXP_DIR)
            res_mas = execute_stage_run(stage_dir=mas_dir, host_cmd=host_cmd)
            self.assertEqual(res_mas["telemetry"]["roles_executed"], ["planner", "author", "collaborative_reviewer"])
            self.assertIsNotNone(TidasStore(mas_dir / "workspace" / "db").get_payload_sha256("process", PROC_COMP_UUID, VER))

            # 3. LCI-Workbench executes Task Lead + Author + OS-Seatbelt CoT-stripped Reviewer & commits via ledger+H_t
            wb_dir = root / "run_wb"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="LCI-Workbench", out_dir=wb_dir, experiments_root=_EXP_DIR)
            res_wb = execute_stage_run(stage_dir=wb_dir, host_cmd=host_cmd)
            self.assertEqual(res_wb["terminal_status"], "built", res_wb["blocking_findings"])
            self.assertEqual(res_wb["telemetry"]["roles_executed"], ["task_lead", "author", "independent_reviewer"])
            self.assertIsNotNone(TidasStore(wb_dir / "workspace" / "db").get_payload_sha256("process", PROC_COMP_UUID, VER))

            # 4. LeadAuthor-NoReview ablation runs Task Lead + Author + Closure Gate (no Reviewer session)
            nr_dir = root / "run_norev"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="LeadAuthor-NoReview", out_dir=nr_dir, experiments_root=_EXP_DIR)
            res_nr = execute_stage_run(stage_dir=nr_dir, host_cmd=host_cmd)
            self.assertEqual(res_nr["terminal_status"], "built")
            self.assertEqual(res_nr["telemetry"]["roles_executed"], ["task_lead", "author"])
            self.assertIsNotNone(TidasStore(nr_dir / "workspace" / "db").get_payload_sha256("process", PROC_COMP_UUID, VER))

            # Verify cli_commit --reviewer-cmd works directly on a gated workspace
            gdir = root / "cli_commit_test"
            src_db, corpus_dir = seed_base_db_and_corpus(root / "_cc_seed", cow=True)
            materialize_stage_workspace(gdir, source_db_dir=src_db, source_corpus_dir=corpus_dir, visible_doc_ids=("DOC-001",), goal_payload={"t": 1}, gated_writes=True)
            proc_doc = make_process(
                PROC_COMP_UUID,
                "CLI reviewer test",
                "命令行审核测试",
                [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}],
            )
            proc_doc["author_rationale"] = "STRIP_ME"
            dispatch_db_command(gdir, "stage", payload=proc_doc)
            rev_py = root / "cli_rev.py"
            rev_py.write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "pkt = Path(sys.argv[1]).read_text()\nassert 'STRIP_ME' not in pkt\n"
                "print(json.dumps({'verdict': 'pass', 'summary': 'ok', 'blocking_findings': []}))\n",
                encoding="utf-8",
            )
            rc = cli_commit_main(["--stage-root", str(gdir), "--reviewer-cmd", f"{sys.executable} {rev_py} {{packet_file}}"])
            self.assertEqual(rc, 0)
            self.assertIsNotNone(TidasStore(gdir / "db").get_payload_sha256("process", PROC_COMP_UUID, VER))

    def test_05_deterministic_rule_repair_repairs_and_commits_general_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root / "_seed", cow=True)
            ws = root / "ws"
            materialize_stage_workspace(ws, source_db_dir=db_dir, source_corpus_dir=corpus_dir, visible_doc_ids=("DOC-001",), goal_payload={"t": "repair"}, gated_writes=False)
            pre = ws / "pre_revision_candidates"
            pre.mkdir()
            # Candidate already at PROC_BASE_UUID@01.01.000 (immutability conflict!), uses 't' in kg flow (scale=1000.0 -> 1.0 kg!), and lacks quantitativeReference!
            broken = make_process(
                PROC_BASE_UUID,
                "Repaired binder",
                "待修复粘结剂",
                [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "0.001", "unit": "t"}],
            )
            del broken["processDataSet"]["processInformation"]["quantitativeReference"]
            atomic_write_json(pre / "cand.json", broken)

            diag = run_deterministic_rule_repair(ws)
            self.assertTrue(diag["committed"])
            self.assertIn(entity_key_str("process", PROC_BASE_UUID, "01.01.001"), diag["repaired_and_committed_keys"])
            committed_proc = TidasStore(ws / "db").get("process", PROC_BASE_UUID, "01.01.001")
            ex0 = committed_proc["processDataSet"]["exchanges"]["exchange"][0]
            self.assertEqual(float(ex0["meanAmount"]), 1.0)
            self.assertEqual(ex0["unit"], "kg")
            self.assertEqual(committed_proc["processDataSet"]["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"], "0")

    def test_06_lcia_non_regression_and_qce_wiring_25_and_judge_c_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before_db = _seed_sqlite_store(root / "before")
            after_db = root / "after" / "cow_db"
            create_cow_sandbox(before_db, after_db, make_writable=True, overwrite=True, verify_base=False)

            # Add protected downstream process P_PIN consuming Waterglass binder (FLOW_PROD_UUID) -> EF 3.1 = 2 * 1.5 = 3.0 kg CO2e
            pin_proc = make_process(
                PROC_COMP_UUID,
                "Downstream mortar curing",
                "下游砂浆养护",
                [
                    {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                    {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "2.0", "unit": "kg"},
                ],
            )
            TidasStore(before_db).put_dataset(pin_proc, strip_platform=True)
            TidasStore(before_db).put_dataset(make_flow(FLOW_COMP_UUID, "Cured mortar", "养护砂浆"), strip_platform=True)
            # Re-clone clean after_db with pinned consumer
            create_cow_sandbox(before_db, after_db, make_writable=True, overwrite=True, verify_base=False)

            pin_key = entity_key_str("process", PROC_COMP_UUID, VER)
            solved = solve_connected_lci_lcia(before_db, pin_key)
            self.assertTrue(solved["solvable"])
            self.assertAlmostEqual(solved["climate_change_kg_co2e"], 3.0, places=5)

            # Corrupt upstream emission in after_db (unauthorized mutation) -> probe detects downstream EF 3.1 regression!
            mutated_base = TidasStore(after_db).get("process", PROC_BASE_UUID, VER)
            mutated_base["processDataSet"]["exchanges"]["exchange"][1]["meanAmount"] = "9.0"
            TidasStore(after_db).put_dataset(mutated_base, strip_platform=True)
            probe = run_protected_non_regression_probe(before_db, after_db, explicit_pinned_keys=[pin_key])
            self.assertEqual(probe["pinned_total"], 1)
            self.assertEqual(probe["pinned_retained"], 0)
            self.assertIn(pin_key, probe["regressed_keys"])
            self.assertGreaterEqual(probe["unauthorized_harm_count"], 1)

            # Individual grades remain discrete. The consensus distribution reports the adjacent-grade mean.
            v25 = verdict_from_adjudication({"target_id": "T1", "action_class": "delivered", "delivery_mode": "construct_new", "supplier_reuse_audit": [], "epistemic_legitimacy": "Indeterminate", "fitness_for_purpose": "Indeterminate", "final_status": "Valid", "final_quality_score": 2.5, "score_pair": [2, 3]})
            v3 = verdict_from_adjudication({"target_id": "T2", "action_class": "delivered", "delivery_mode": "construct_new", "supplier_reuse_audit": [], "epistemic_legitimacy": "Indeterminate", "fitness_for_purpose": "Indeterminate", "final_status": "Valid", "final_quality_score": 3.0, "score_pair": [3, 3]})
            qce = score_stage_outcomes([TargetSpec("T1", identifiable=True), TargetSpec("T2", identifiable=True)], [v25, v3], {"wall_time_seconds": 1.0, "total_tokens": 100}, lci_link="construction_admission")
            self.assertEqual(qce["Q"]["quality_score_distribution"]["2.5"], 1)
            self.assertEqual(qce["Q"]["adjacent_2_3_consensus_count"], 1)
            self.assertEqual(qce["Q"]["quality_score_distribution"]["2"], 0)
            self.assertEqual(qce["Q"]["quality_score_distribution"]["3"], 1)
            self.assertAlmostEqual(qce["Q"]["mean_quality_score_delivered"], 2.75)
            self.assertEqual(qce["Q"]["raw_judge_four_level_distribution"], {"3": 3, "2": 1, "1": 0, "0": 0})
            self.assertIsNotNone(qce["Q"]["dual_judge_weighted_kappa_quadratic"])

            # Test 7.5: Judge C omitting one decisive claim_id MUST be rejected -> requires_expert_adjudication=True
            rep_a = parse_judge_report(
                {
                    "target_id": "T1",
                    "delivery_mode": "construct_new", "action_class": "delivered",
                    "quality_score": 3,
                    "scientific_status": "Valid",
                    "pillars": {
                        "scientific_correctness": {"score": 3, "rationale": "ok", "anchors": ["DOC-001#p1"]},
                        "epistemic_groundedness": {"score": 3, "rationale": "ok", "anchors": ["DOC-001#p1"]},
                        "declared_use_fitness": {"score": 3, "rationale": "ok", "anchors": ["DOC-001#p1"]},
                    },
                    "verified_anchors": ["DOC-001#p1"],
                },
                target_id="T1",
                judge_id="ja",
                judge_family="famA",
            )
            rep_b = parse_judge_report(
                {
                    "target_id": "T1",
                    "delivery_mode": "construct_new", "action_class": "delivered",
                    "quality_score": 0,
                    "scientific_status": "Invalid",
                    "pillars": {
                        "scientific_correctness": {"score": 0, "rationale": "bad calc", "anchors": ["DOC-001#p1"]},
                        "epistemic_groundedness": {"score": 2, "rationale": "partial anchor", "anchors": ["DOC-001#p1"]},
                        "declared_use_fitness": {"score": 0, "rationale": "unfit", "anchors": ["DOC-001#p1"]},
                    },
                    "critical_defects": [{"defect_id": "D1", "pillar": "scientific_correctness", "claim": "wrong mass", "evidence_anchor": "DOC-001#p1"}],
                    "verified_anchors": ["DOC-001#p1"],
                },
                target_id="T1",
                judge_id="jb",
                judge_family="famB",
            )

            class _PartialJudgeC:
                judge_id = "jc"
                judge_family = "famC"

                def verify_dispute_stage_c(self, payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
                    # Only verify C1, intentionally skip remaining decisive claims!
                    return {
                        "schema": "lci-bench.judge-stage-c.v2",
                        "target_id": "T1",
                        "delivery_mode": "construct_new", "action_class": "delivered",
                        "quality_score": 3,
                        "scientific_status": "Valid",
                        "pillars": {
                            "scientific_correctness": {"score": 3, "rationale": "c", "anchors": ["DOC-001#p1"]},
                            "epistemic_groundedness": {"score": 3, "rationale": "c", "anchors": ["DOC-001#p1"]},
                            "declared_use_fitness": {"score": 3, "rationale": "c", "anchors": ["DOC-001#p1"]},
                        },
                        "verified_anchors": ["DOC-001#p1"],
                        "stage_c_verification": {
                            "claim_ledger": [{"claim_id": "C1", "source_reviewer": "Reviewer Y", "claim_verdict": "refuted", "verification_anchors": ["DOC-001#p1"], "proof": "checked C1 only"}],
                            "dispute_resolved": True,
                            "escalate_to_human_expert": False,
                        },
                    }

            tb = JudgeToolbox(db_before_dir=before_db, db_after_dir=after_db, corpus_dir=root / "_seed" / "corpus")
            adj_partial = adjudicate_dual_judges(
                rep_a,
                rep_b,
                tiebreaker_backend=_PartialJudgeC(),
                toolbox=tb,
                blinded_input={"episode_id": "EP", "stage_id": "s1", "public_goal": {}},
            )
            self.assertTrue(adj_partial["requires_expert_adjudication"])
            self.assertNotEqual(adj_partial["missing_decisive_claim_ids"], [])


if __name__ == "__main__":
    unittest.main()
