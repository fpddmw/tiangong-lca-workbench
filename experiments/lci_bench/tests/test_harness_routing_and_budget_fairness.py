"""Deterministic unit tests for multi-host routing, unified stage budget fairness, orchestrators & 2x2 review."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_EXP_DIR = Path(__file__).resolve().parents[2]
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

from lci_bench.experiment_runner import evaluate_stage_run, execute_stage_run, prepare_stage_run, run_readiness_doctor  # noqa: E402
from lci_bench.timeline_checkpoints import evaluate_stage_timeline  # noqa: E402
from lci_bench.frozen_review_study import run_frozen_review_matrix  # noqa: E402
from lci_bench.host_routing import (  # noqa: E402
    HostEndpointSpec,
    StageBudgetEnvelope,
    StageBudgetExhausted,
    build_host_command,
    discover_cli_binary,
    parse_host_telemetry,
    resolve_routing_config,
)
from lci_bench.judge_backends import ToolCallingLLMJudgeBackend  # noqa: E402
from lci_bench.review_gate import freeze_review_packet  # noqa: E402
from lci_bench.schemas import atomic_write_json  # noqa: E402
from lci_bench.scientific_judge import compute_judge_stack_bias_report  # noqa: E402
from lci_bench.state_gate import check_state_closure  # noqa: E402
from lci_bench.store import TidasStore  # noqa: E402
from lci_bench.tests.fixtures import (  # noqa: E402
    FLOW_PROD_UUID,
    PROC_COMP_UUID,
    VER,
    make_process,
    seed_base_db_and_corpus,
)
from method_workbench.paradigm_configs import PARADIGM_SPECS, get_paradigm_spec  # noqa: E402


class TestHarnessRoutingAndBudgetFairness(unittest.TestCase):
    def test_01_host_endpoint_astra_guard_and_command_builders(self) -> None:
        # Astra forbidden unless explicitly allowed
        with self.assertRaises(ValueError):
            HostEndpointSpec(harness="codex", model="gpt-6.2-astra", effort="xhigh")
        allowed_astra = HostEndpointSpec(harness="codex", model="gpt-6.2-astra", effort="xhigh", allow_astra=True)
        self.assertEqual(allowed_astra.model, "gpt-6.2-astra")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = {}
            for name in ("codex", "dsh", "devin", "gemini"):
                p = root / name
                p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(p, 0o755)
                fake_bin[name] = str(p)

            codex_ep = HostEndpointSpec(harness="codex", binary_override=fake_bin["codex"])
            self.assertEqual(codex_ep.model, "gpt-6.2-sol")
            self.assertEqual(codex_ep.effort, "xhigh")

            cmd_strict = build_host_command(codex_ep, subagent_policy="disabled")
            self.assertIn("--disable multi_agent", cmd_strict)
            self.assertIn("features.multi_agent=false", cmd_strict)
            self.assertIn("--ephemeral", cmd_strict)
            self.assertIn("gpt-6.2-sol", cmd_strict)

            cmd_orch = build_host_command(codex_ep, subagent_policy="explicit_orchestrator")
            self.assertIn("--enable multi_agent", cmd_orch)
            self.assertIn("features.multi_agent=true", cmd_orch)

            dsh_cmd = build_host_command(HostEndpointSpec(harness="dsh", binary_override=fake_bin["dsh"]))
            self.assertIn("--profile headless --json --approval-policy never --permission-mode danger-full-access", dsh_cmd)

            devin_cmd = build_host_command(HostEndpointSpec(harness="devin", binary_override=fake_bin["devin"]))
            self.assertIn("--respect-workspace-trust false --export {export_file}", devin_cmd)

            gemini_cmd = build_host_command(HostEndpointSpec(harness="gemini", binary_override=fake_bin["gemini"]))
            self.assertIn("--output-format json --yolo -m gemini-2.5-pro", gemini_cmd)

    def test_02_role_routing_failover_rules_and_wb_production_slot_rotation(self) -> None:
        homo = resolve_routing_config(routing_profile="homo-codex")
        self.assertFalse(homo.allow_cross_pool_failover)
        self.assertEqual(len(homo.chain_for_role("author")), 1)
        self.assertEqual(homo.chain_for_role("author")[0].harness, "codex")

        prod = resolve_routing_config(routing_profile="wb-production")
        self.assertTrue(prod.allow_cross_pool_failover)
        self.assertEqual(prod.chain_for_role("task_lead")[0].harness, "codex")
        self.assertEqual([e.harness for e in prod.chain_for_role("author", card_index=0)], ["dsh", "devin"])
        self.assertEqual([e.harness for e in prod.chain_for_role("author", card_index=1)], ["devin", "dsh"])
        self.assertEqual(
            [e.harness for e in prod.chain_for_role("independent_reviewer")],
            ["openai_responses_reviewer", "codex"],
        )

    def test_03_parent_and_subagent_telemetry_parsing_and_judge_providers(self) -> None:
        codex_jsonl = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "th-main"}),
                json.dumps({"type": "item.completed", "item": {"type": "collab_tool_call"}, "thread_id": "th-sub-1"}),
                json.dumps({"type": "turn.completed", "thread_id": "th-sub-1", "usage": {"input_tokens": 1200, "cached_input_tokens": 300, "output_tokens": 400}}),
                json.dumps({"type": "turn.completed", "thread_id": "th-main", "usage": {"input_tokens": 2000, "output_tokens": 500}}),
            ]
        )
        t_codex = parse_host_telemetry(stdout_text=codex_jsonl, stderr_text="", endpoint=HostEndpointSpec(harness="codex"))
        self.assertEqual(t_codex["input_tokens"], 3200)
        self.assertEqual(t_codex["output_tokens"], 900)
        self.assertEqual(t_codex["total_tokens"], 4100)
        self.assertGreaterEqual(t_codex["subagent_events_counted"], 1)
        self.assertTrue(t_codex["telemetry_complete"])
        self.assertEqual(t_codex["actual_billed_usd"], 0.0)
        self.assertGreater(t_codex["api_equivalent_usd"], 0.0)

        dsh_jsonl = "\n".join(
            [
                json.dumps({"type": "session", "sessionId": "session-1"}),
                json.dumps({"type": "tool_call", "tool": "subagent", "input": {"task": "check"}}),
                json.dumps({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 35, "outputTokens": 62, "totalTokens": 5857, "cacheReadTokens": 5568, "cacheWriteTokens": 192}}),
                json.dumps({"type": "status", "phase": "step_end", "turn": 1, "step": 2, "usage": {"inputTokens": 46, "outputTokens": 22, "totalTokens": 5892, "cacheReadTokens": 5824}}),
            ]
        )
        t_dsh = parse_host_telemetry(stdout_text=dsh_jsonl, stderr_text="", endpoint=HostEndpointSpec(harness="dsh"))
        self.assertEqual(t_dsh["input_tokens"], 81)
        self.assertEqual(t_dsh["output_tokens"], 84)
        self.assertEqual(t_dsh["cached_tokens"], 11392)
        self.assertEqual(t_dsh["total_tokens"], 11749)
        self.assertEqual(t_dsh["subagent_events_counted"], 1)
        self.assertTrue(t_dsh["telemetry_complete"])

        gemini_json = json.dumps(
            {
                "response": "done",
                "stats": {
                    "models": {
                        "gemini-2.5-pro": {
                            "tokens": {"prompt": 1000, "candidates": 250, "cached": 100, "thoughts": 150, "total": 1400}
                        }
                    }
                },
            }
        )
        t_gem = parse_host_telemetry(stdout_text=gemini_json, stderr_text="", endpoint=HostEndpointSpec(harness="gemini", billing_mode="metered_api"))
        self.assertEqual(t_gem["total_tokens"], 1400)
        self.assertEqual(t_gem["reasoning_tokens"], 150)
        self.assertGreater(t_gem["actual_billed_usd"], 0.0)

        ja = ToolCallingLLMJudgeBackend(judge_id="ja", judge_family="gemini", model="gemini-2.5-pro", provider="gemini")
        self.assertIn("generativelanguage.googleapis.com", ja.base_url)
        self.assertEqual(ja.api_key_env, "GEMINI_API_KEY")
        jc = ToolCallingLLMJudgeBackend(judge_id="jc", judge_family="deepseek", model="deepseek-chat", provider="deepseek")
        self.assertIn("api.deepseek.com", jc.base_url)
        self.assertEqual(jc.api_key_env, "DEEPSEEK_API_KEY")

        bias = compute_judge_stack_bias_report(
            [
                {"production_stack": "homo-codex", "paradigm": "LCI-Workbench", "judge_a_score": 3, "judge_b_score": 2, "judge_a_status": "Valid", "judge_b_status": "Valid"},
                {"production_stack": "homo-dsh", "paradigm": "DirectAutonomous", "judge_a_score": 1, "judge_b_score": 2, "judge_a_status": "Partially valid", "judge_b_status": "Valid"},
            ]
        )
        self.assertEqual(bias["by_production_stack"]["homo-codex"]["mean_score_delta_a_minus_b"], 1.0)
        self.assertEqual(bias["by_production_stack"]["homo-dsh"]["cross_threshold_disagreement_rate"], 1.0)

    def test_04_unified_stage_budget_envelope_and_driver_enforcement(self) -> None:
        # Default envelope runs in natural-completion mode: 4h anti-deadlock wall fuse and NO divide-by-N throttling
        unbounded_env = StageBudgetEnvelope()
        self.assertEqual(unbounded_env.max_wall_seconds, 14400)
        self.assertIsNone(unbounded_env.max_cumulative_agent_seconds)
        self.assertGreaterEqual(unbounded_env.allocate_timeout(parallel_workers=4), 14399)

        env = StageBudgetEnvelope(max_wall_seconds=100, max_cumulative_agent_seconds=100, max_stage_tokens=1000, max_concurrency=4)
        self.assertGreaterEqual(env.allocate_timeout(parallel_workers=1), 99)
        env.record_invocation(wall_seconds=40.0, tokens=600)
        # Parallel workers split remaining cumulative agent budget fairly
        self.assertEqual(env.allocate_timeout(parallel_workers=2), 30)
        env.record_invocation(wall_seconds=60.0, tokens=400)
        with self.assertRaises(StageBudgetExhausted):
            env.allocate_timeout(parallel_workers=1)

        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Mock CLI: emits zero tokens when NO_TOKENS=1, else non-zero JSON tokens; tests Strict-Single, Native-Orch & telemetry gate
            mock_cli = root / "mock_cli.py"
            mock_cli.write_text(
                """import json, os, sys
from pathlib import Path
role = os.environ["LCI_BENCH_ROLE"]
if os.environ.get("EMIT_TOKENS") == "1":
    print(json.dumps({"usage": {"input_tokens": 500, "output_tokens": 120, "total_tokens": 620}}))
else:
    print("PLAIN_OUTPUT_NO_TOKENS")
""",
                encoding="utf-8",
            )

            # 1. Incomplete telemetry gate blocks silent 0-token run
            d_strict = root / "run_strict"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="Strict-Single-Agent", out_dir=d_strict, experiments_root=_EXP_DIR)
            res_no_tok = execute_stage_run(
                stage_dir=d_strict,
                host_cmd=f"EMIT_TOKENS=0 {sys.executable} {mock_cli}",
                require_complete_telemetry=True,
            )
            self.assertEqual(res_no_tok["terminal_status"], "infra_failed")
            self.assertEqual(res_no_tok.get("error_code"), "telemetry_incomplete")

            # 2. Native-Orchestrator records explicit orchestrator flag & full telemetry
            d_orch = root / "run_orch"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="Native-Orchestrator", out_dir=d_orch, experiments_root=_EXP_DIR)
            res_orch = execute_stage_run(
                stage_dir=d_orch,
                host_cmd=f"EMIT_TOKENS=1 {sys.executable} {mock_cli}",
                timeout_seconds=1200,
                max_cumulative_agent_seconds=1200,
                require_complete_telemetry=True,
            )
            self.assertEqual(res_orch["exit_code"], 0)
            self.assertTrue(res_orch["telemetry"]["telemetry_complete"])
            self.assertEqual(res_orch["telemetry"]["total_tokens"], 620)
            self.assertTrue(res_orch["telemetry"]["frozen_runtime_config"]["explicit_native_orchestrator"])
            self.assertIn("budget_envelope", res_orch["telemetry"])

    def test_05_transport_only_failover_and_2x2_frozen_review_matrix(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Transport failover vs scientific rejection in wb-production-like routing config:
            # 1) Lead works, Author primary fails transport (rc=2) -> backup succeeds (rc=0);
            # 2) Reviewer succeeds (rc=0) with verdict="needs_revision" -> MUST NOT trigger failover to backup reviewer!
            cli_py = root / "routing_mock.py"
            cli_py.write_text(
                """import json, os, sys
from pathlib import Path
sys.path.insert(0, os.environ["PYTHONPATH"].split(":")[0])
from lci_bench.cli_db import dispatch_db_command
from lci_bench.store import TidasStore
from lci_bench.tests.fixtures import PROC_COMP_UUID, make_process

role = os.environ["LCI_BENCH_ROLE"]
pool_id = os.environ.get("LCI_BENCH_POOL_ID", "")
ws = Path.cwd()
if role == "task_lead":
    (ws / ".workbench" / "demand_cards.json").write_text('{"cards": [{"card_id": "CARD-1", "title": "Card 1", "depends_on": []}]}', encoding="utf-8")
    print(json.dumps({"usage": {"total_tokens": 100}}))
elif role == "author":
    if pool_id == "dsh-primary":
        sys.stderr.write("429 rate limited")
        sys.exit(2)
    store = TidasStore(ws / "db")
    fl = store.list_entities(kind="flow", limit=5)[0]
    p = make_process(PROC_COMP_UUID, "Fallback build", "备用构建", [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": fl["uuid"], "@version": fl["version"]}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}])
    dispatch_db_command(ws, "stage", payload=p)
    print(json.dumps({"usage": {"total_tokens": 250}}))
elif role == "author_revise":
    print(json.dumps({"usage": {"total_tokens": 120}}))
elif role == "task_lead_reconcile":
    (ws / ".workbench" / "lead_reconcile.json").write_text(json.dumps({"action": "finalize"}), encoding="utf-8")
    print(json.dumps({"usage": {"total_tokens": 90}}))
elif role == "independent_reviewer":
    if pool_id == "rev-backup":
        raise AssertionError("MUST NOT fail over on scientific needs_revision verdict!")
    vpath = Path(os.environ["VERDICT_OUT_PATH"])
    vpath.write_text(json.dumps({"verdict": "needs_revision", "summary": "missing balance", "blocking_findings": [{"code": "mass-balance"}]}), encoding="utf-8")
    print(json.dumps({"usage": {"total_tokens": 300}}))
""",
                encoding="utf-8",
            )
            cmd_tmpl = f"VERDICT_OUT_PATH={{verdict_file}} {sys.executable} {cli_py}"
            rcfg_path = root / "prod_test_routing.json"
            atomic_write_json(
                rcfg_path,
                {
                    "profile_name": "wb-test-failover",
                    "allow_cross_pool_failover": True,
                    "default_chain": [{"harness": "custom_cmd", "model": "lead", "custom_template": cmd_tmpl, "pool_id": "lead-pool"}],
                    "role_chains": {
                        "task_lead": [{"harness": "custom_cmd", "model": "lead", "custom_template": cmd_tmpl, "pool_id": "lead-pool"}],
                        "author": [
                            {"harness": "custom_cmd", "model": "dsh", "custom_template": cmd_tmpl, "pool_id": "dsh-primary"},
                            {"harness": "custom_cmd", "model": "devin", "custom_template": cmd_tmpl, "pool_id": "devin-backup"},
                        ],
                        "author_revise": [{"harness": "custom_cmd", "model": "devin", "custom_template": cmd_tmpl, "pool_id": "devin-backup"}],
                        "independent_reviewer": [
                            {"harness": "custom_cmd", "model": "gpt", "custom_template": cmd_tmpl, "pool_id": "rev-primary"},
                            {"harness": "custom_cmd", "model": "gpt-bak", "custom_template": cmd_tmpl, "pool_id": "rev-backup"},
                        ],
                    },
                },
            )
            st_dir = root / "wb_failover_stage"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="LCI-Workbench", out_dir=st_dir, experiments_root=_EXP_DIR)
            res = execute_stage_run(stage_dir=st_dir, routing_config_path=rcfg_path, require_complete_telemetry=True)
            # Fails at closure or round-2 block cleanly WITHOUT firing rev-backup!
            self.assertGreaterEqual(res["telemetry"]["failover_count"], 1)
            self.assertEqual(res["terminal_status"], "unresolved_gate_blocked")

            # 2x2 Frozen-Candidate Review Matrix test
            db_dir, corpus_dir = seed_base_db_and_corpus(root / "_2x2_seed")
            staging_bad = root / "staging_bad"
            staging_bad.mkdir()
            p_doc = make_process(
                PROC_COMP_UUID,
                "Frozen defect cand",
                "待审缺陷候选",
                [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}],
            )
            p_doc["author_rationale"] = "SECRET_COT_MUST_BE_STRIPPED"
            atomic_write_json(staging_bad / f"process_{PROC_COMP_UUID}.json", p_doc)

            rev_script = root / "mock_2x2_rev.py"
            rev_script.write_text(
                """import json, os, sys
from pathlib import Path
pkt = Path(os.environ["PKT"]).read_text(encoding="utf-8")
assert "SECRET_COT_MUST_BE_STRIPPED" not in pkt
fam = sys.argv[1]
verdict = {"verdict": "needs_revision", "summary": f"caught by {fam}", "blocking_findings": [{"code": "defect-found"}]} if fam == "gpt" else {"verdict": "pass", "summary": "missed", "blocking_findings": []}
Path(os.environ["VOUT"]).write_text(json.dumps(verdict), encoding="utf-8")
print(json.dumps({"usage": {"total_tokens": 180}}))
""",
                encoding="utf-8",
            )
            report = run_frozen_review_matrix(
                candidates=[
                    {
                        "candidate_id": "CAND-GPT-1",
                        "author_family": "gpt",
                        "db_dir": str(db_dir),
                        "corpus_dir": str(corpus_dir),
                        "staging_dir": str(staging_bad),
                        "ground_truth_has_blocking_defect": True,
                    },
                    {
                        "candidate_id": "CAND-DS-1",
                        "author_family": "deepseek",
                        "db_dir": str(db_dir),
                        "corpus_dir": str(corpus_dir),
                        "staging_dir": str(staging_bad),
                        "ground_truth_has_blocking_defect": True,
                    },
                ],
                reviewers=[
                    {
                        "reviewer_id": "rev_gpt",
                        "reviewer_family": "gpt",
                        "harness": "custom_cmd",
                        "host_cmd": f"PKT={{packet_file}} VOUT={{verdict_file}} {sys.executable} {rev_script} gpt",
                    },
                    {
                        "reviewer_id": "rev_ds",
                        "reviewer_family": "deepseek",
                        "harness": "custom_cmd",
                        "host_cmd": f"PKT={{packet_file}} VOUT={{verdict_file}} {sys.executable} {rev_script} deepseek",
                    },
                ],
                out_dir=root / "frozen_2x2_out",
            )
            self.assertEqual(report["overall"]["n_cells"], 4)
            self.assertEqual(report["by_author_reviewer_pair"]["deepseek__reviewed_by__gpt"]["defect_detection_rate"], 1.0)
            self.assertEqual(report["by_author_reviewer_pair"]["deepseek__reviewed_by__deepseek"]["defect_detection_rate"], 0.0)

        doc = run_readiness_doctor(_EXP_DIR)
        self.assertEqual(doc["method_workbench"]["paradigms_defined"], len(PARADIGM_SPECS))
        self.assertTrue(doc["environment_boolean_checks"]["set_b_v3_inventory_present"])

    def test_06_live_streaming_timeline_checkpoints_and_curve_evaluation(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st_dir = root / "ep10_timeline"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-10",
                stage_id="stage_01",
                paradigm="DirectAutonomous",
                out_dir=st_dir,
                experiments_root=_EXP_DIR,
            )

            stream_cli = root / "streaming_cli.py"
            stream_cli.write_text(
                """import json, os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ["PYTHONPATH"].split(":")[0])
from lci_bench.cli_commit import commit_staged_changeset
from lci_bench.cli_db import dispatch_db_command
from lci_bench.store import TidasStore
from lci_bench.tests.fixtures import PROC_COMP_UUID, VER, make_process

ws = Path.cwd()
print(json.dumps({"usage": {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}}), flush=True)
time.sleep(0.25)

store = TidasStore(ws / "db")
live_flow = next(
    fl for fl in store.list_entities(kind="flow", limit=50)
    if (store.get("flow", fl["uuid"], fl["version"]).get("flowDataSet", {}).get("modellingAndValidation", {}).get("LCIMethod", {}).get("typeOfDataSet") == "Product flow")
)
proc_doc = make_process(
    PROC_COMP_UUID,
    "Timeline streamed process",
    "时间线流式过程",
    [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": live_flow["uuid"], "@version": live_flow["version"]}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}],
)
dispatch_db_command(ws, "stage", payload=proc_doc)
commit_staged_changeset(ws, enable_state_gate=False, enable_review_gate=False, require_manifest=False)
print(json.dumps({"usage": {"input_tokens": 200, "output_tokens": 50, "total_tokens": 250}}), flush=True)
time.sleep(0.25)
""",
                encoding="utf-8",
            )
            res = execute_stage_run(
                stage_dir=st_dir,
                host_cmd=f"{sys.executable} {stream_cli}",
                checkpoint_interval_seconds=0.1,
                require_complete_telemetry=True,
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(res["telemetry"]["total_tokens"], 400)
            self.assertGreaterEqual(res["telemetry"]["timeline_summary"]["points_count"], 3)
            self.assertGreaterEqual(res["telemetry"]["timeline_summary"]["checkpoints_materialized"], 2)

            tl_lines = [
                json.loads(line)
                for line in (st_dir / ".bench_control" / "timeline.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            # Monotonic elapsed time and tokens across timeline points
            times = [p["elapsed_wall_seconds"] for p in tl_lines]
            toks = [p["total_tokens"] for p in tl_lines]
            self.assertEqual(times, sorted(times))
            self.assertEqual(toks, sorted(toks))
            self.assertGreaterEqual(toks[-1], 400)
            self.assertGreaterEqual(tl_lines[-1]["commit_receipts_count"], 1)

            # Evaluate historical initial checkpoint vs final checkpoint
            init_snap = tl_lines[0]["snapshot_id"]
            init_eval = evaluate_stage_run(stage_dir=st_dir, checkpoint_id=init_snap)
            self.assertEqual(init_eval["processes_created_count"], 0)

            curves = evaluate_stage_timeline(
                stage_dir=st_dir,
                time_grid_seconds=(0.05, 5.0),
                token_grid=(100, 1000),
            )
            self.assertTrue((st_dir / ".bench_control" / "eval" / "timeline_curves.json").is_file())
            self.assertEqual(curves["curve_by_wall_time"][0]["sample"]["evaluation"]["processes_created_count"], 0)
            self.assertEqual(curves["curve_by_wall_time"][-1]["sample"]["evaluation"]["processes_created_count"], 1)
            self.assertEqual(curves["curve_by_tokens"][-1]["sample"]["evaluation"]["processes_created_count"], 1)


if __name__ == "__main__":
    unittest.main()
