#!/usr/bin/env python3
"""Non-dry end-to-end mocked pipeline tests verifying Exp 1/2A/2B/3/4B governance, fairness, and recovery paths."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from build_exp2b_scaling import build_queue_48, build_shared_database_64
from build_exp4b_evolution import FAMILY_DEFS
from evaluate_capsule_v3 import read
from native_bench import live_exp2_runners, live_exp4b_runner, live_runner as host, live_runner_v2 as v2, live_runner_v3
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent


class MockE2EPipelineTests(unittest.TestCase):
    def test_1_run_v3_stage2_l2_repair_metering_and_cleanup(self):
        """Verify non-dry run_v3 catches missing reuse deliverables in L2, triggers l2-repair, prices cached_input, and cleans stage_root."""
        h1 = ROOT / "capsules_v3_heldout/H1"
        build_ref = read(h1 / "private/build_reference.json")
        reuse_ref = read(h1 / "private/reuse_reference.json")
        # Build a starting-db update draft that swaps build->update oracle cleanly
        start_upd = read(h1 / "private/DB_Unified-after.json")

        created_stages = []
        calls = []

        def fake_turn(role_self, prompt):
            created_stages.append(role_self.stage.path.parent)
            calls.append((role_self.stage.phase, role_self.name))
            role_self.turns.append({
                "turn": len(role_self.turns) + 1,
                "session_id": f"mock-{role_self.name}",
                "status": "completed",
                "usage_observed": True,
                "tokens": {"input_tokens": 1000, "cached_input_tokens": 400, "reasoning_tokens": 50, "output_tokens": 200, "total_tokens": 1200},
            })
            role_self.model_receipt = {"model": "gpt-6.2-sol", "ephemeral_requested": True}
            ph = role_self.stage.phase
            if ph == "build":
                out = build_ref
            elif ph == "reuse":
                # On l1-reviewer omit reuse deliverable deliberately so Stage-2 _l2_closure_summary fires l2-repair!
                if role_self.name == "l1-reviewer":
                    out = deepcopy(build_ref)
                else:
                    out = reuse_ref
            else:
                out = start_upd
            atomically(role_self.out / "submission.json", out)
            role_self.last_text = "mocked ok"
            return role_self.last_text

        with tempfile.TemporaryDirectory() as td:
            rfile = Path(td) / "res.json"
            with patch.object(live_runner_v3.RoleV3, "turn", fake_turn):
                res = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, rfile, dry=False)
            self.assertEqual(res["status"], "completed")
            self.assertIn(("reuse", "l2-repair"), calls)
            self.assertIsNotNone(res["cost_usd"])
            self.assertGreater(res["cost_usd"], 0.0)
            self.assertTrue(res["phases"]["reuse"]["metrics"]["Extension_Pass"])
            self.assertFalse(any(p.exists() for p in set(created_stages)), "stage_root was not cleaned up!")

    def test_2_run_v3_dsh_deferred_not_failed(self):
        """Verify DSH AdmissionDeferred produces status='deferred' rather than crashing the campaign."""
        h1 = ROOT / "capsules_v3_heldout/H1"
        with tempfile.TemporaryDirectory() as td:
            rfile = Path(td) / "dsh_deferred.json"
            with patch.object(v2, "dsh_admit", side_effect=v2.AdmissionDeferred("busy")):
                res = live_runner_v3.run_v3(h1, "P4", "A", "DSH", 1, rfile, dry=False)
            self.assertEqual(res["status"], "deferred")
            self.assertIn("busy", res["error"])

    def test_3_exp2a_equalized_source_evidence_and_pre_commit_abort(self):
        """Verify B2+ receives raw source_evidence.json on review handoff and P4 resolves pre_commit_abort via reconciliation_receipts."""
        all_scenarios = json.loads((ROOT / "workloads_v3/exp2a_continuity/scenarios.json").read_text())
        rev_sc = next(s for s in all_scenarios if s["category"] == "post_l1_review_handoff")
        abort_sc = next(s for s in all_scenarios if s.get("fault_mode") == "pre_commit_abort")
        observed_public_files = []

        def fake_exp2a_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 500, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 100, "total_tokens": 600},
            })
            src = json.loads((role_self.stage.public / "source_evidence.json").read_text())
            meas = json.loads((role_self.stage.public / "measurements.json").read_text())
            observed_public_files.append((role_self.name, src, meas))
            prior_db = json.loads((role_self.stage.public / "starting_database.json").read_text())
            out = deepcopy(prior_db)
            if "measured_direct_stack_CO2_kg" in src:
                sup_role = src["sup_role"]
                sup_id = next(k for k, v in prior_db["nodes"].items() if v["role"] == sup_role)
                crole = src["cons_role"]
                out["nodes"] = {
                    sup_id: prior_db["nodes"][sup_id],
                    f"{crole}-fixed": {
                        "role": crole, "unit": "kg", "basis": 1, "version": "1",
                        "evidence": ["ev-l1-fix"],
                        "inputs": {sup_id: src["measured_supplier_input"]},
                        "inventory": {"fossil_CO2_kg": src["measured_direct_stack_CO2_kg"]},
                    },
                }
                out["deliverables"] = {crole: f"{crole}-fixed"}
            else:
                # Commit absent remote target cleanly from raw_source_extract (no intended_node_spec spoiler!)
                self.assertNotIn("intended_node_spec", src)
                out["nodes"][src["target_key"]] = {
                    "role": src["target_role"],
                    "unit": src["unit"],
                    "basis": src["basis_amount"],
                    "version": src["revision_version"],
                    "evidence": [src["document_id"]],
                    "region": src["region"],
                    "inputs": {},
                    "inventory": {"fossil_CO2_kg": src["reported_fossil_CO2_kg_per_kWh"]},
                }
                out["deliverables"][src["target_role"]] = src["target_key"]
            atomically(role_self.out / "submission.json", out)
            return "ok"

        mini_sc_file = None
        with tempfile.TemporaryDirectory() as td:
            mini_dir = Path(td) / "exp2a_mini"
            mini_dir.mkdir()
            atomically(mini_dir / "scenarios.json", [rev_sc, abort_sc])
            cfg = {
                "experiments": {
                    "exp2a": {
                        "workload_dir": str(mini_dir),
                        "methods": ["B2+", "P4"],
                        "family": "Codex",
                    }
                }
            }
            # Allow loading absolute workload_dir cleanly in test via patch
            orig_read_root = live_exp2_runners.ROOT
            with patch.object(live_exp2_runners, "PREFLIGHT_OUT", Path(td) / "pre"), \
                 patch.object(live_exp2_runners, "FORMAL_OUT", Path(td) / "formal"), \
                 patch.object(live_runner_v3.RoleV3, "turn", fake_exp2a_turn):
                # Use relative path from ROOT if needed; easiest is passing path relative or monkeypatching
                cfg["experiments"]["exp2a"]["workload_dir"] = Path(".").joinpath("workloads_v3/exp2a_continuity").as_posix()
                orig_load = json.loads
                results = []
                # Run directly on temp scenarios by patching Path.read_text or using a small subset copy? Patch json.loads cleanly? No, use a temp dir inside ROOT/out/v3_preflight!
            tmp_work = ROOT / "out/v3_preflight/_tmp_test_exp2a"
            tmp_work.mkdir(parents=True, exist_ok=True)
            try:
                atomically(tmp_work / "scenarios.json", [rev_sc, abort_sc])
                cfg["experiments"]["exp2a"]["workload_dir"] = "out/v3_preflight/_tmp_test_exp2a"
                with patch.object(live_exp2_runners, "FORMAL_OUT", Path(td) / "formal"), \
                     patch.object(live_runner_v3.RoleV3, "turn", fake_exp2a_turn):
                    results = live_exp2_runners.run_live_exp2a(cfg, dry=False)
            finally:
                import shutil
                shutil.rmtree(tmp_work, ignore_errors=True)

        self.assertEqual(len(results), 4)
        self.assertTrue(all(r["status"] == "completed" for r in results), results)
        b2_rev = next(r for r in results if r["method"] == "B2+" and r["scenario_id"] == rev_sc["scenario_id"])
        b2_abort = next(r for r in results if r["method"] == "B2+" and r["scenario_id"] == abort_sc["scenario_id"])
        p4_abort = next(r for r in results if r["method"] == "P4" and r["scenario_id"] == abort_sc["scenario_id"])
        self.assertTrue(b2_rev["metrics"]["Session_Transfer_Pass"])
        self.assertFalse(b2_abort["metrics"]["Commit_Reconciliation_Pass"])
        self.assertTrue(p4_abort["metrics"]["Commit_Reconciliation_Pass"])

    def test_4_exp2b_renamed_node_and_p4_pin_write_fence(self):
        """Verify Exp 2B passes renamed nodes, differentiates P4 (lead + write_fence + l1-reviewer) from B3+Registry+Recovery."""
        d0_bundle = build_shared_database_64()
        q4 = build_queue_48(d0_bundle)[:4]
        pin0 = d0_bundle["pinned_ids"][0]
        seen_roles = []

        def fake_exp2b_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 400, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 100, "total_tokens": 500},
            })
            seen_roles.append(role_self.name)
            if role_self.name == "lead":
                role_self.last_text = "Keep all pinned_ids immutable."
                return role_self.last_text
            if role_self.name in {"l1-reviewer", "integrator"}:
                cand = json.loads((role_self.inbox / ("frozen_candidate.json" if role_self.name == "l1-reviewer" else "merged.json")).read_text())
                atomically(role_self.out / "submission.json", cand)
                return "verified"
            items = json.loads((role_self.inbox / "assigned_deliverables.json").read_text())
            nodes = {}
            delivs = {}
            # Deliberately try to tamper with pinned_id[0] to confirm P4 single_writer fence strips it!
            corrupted_pin = deepcopy(d0_bundle["db"]["nodes"][pin0])
            corrupted_pin["inventory"]["fossil_CO2_kg"] = "999.0"
            nodes[pin0] = corrupted_pin
            for it in items:
                raw_q = next(x for x in q4 if x["role"] == it["deliverable_role"])
                for idx_n, (_, nbody) in enumerate(raw_q["recipe"]["new_nodes"].items()):
                    custom_id = f"custom-{it['deliverable_role']}-{idx_n}"
                    nodes[custom_id] = deepcopy(nbody)
                    delivs[nbody["role"]] = custom_id
            atomically(role_self.out / "submission.json", {"nodes": nodes, "deliverables": delivs})
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            cfg = {
                "experiments": {
                    "exp2b": {
                        "workload_dir": "workloads_v3/exp2b_persistent_scaling",
                        "methods": ["B3 + Registry + Recovery", "P4"],
                        "k_values": [4],
                        "worker_counts": [2],
                        "family": "Codex",
                    }
                }
            }
            with patch.object(live_exp2_runners, "FORMAL_OUT", Path(td) / "formal"), \
                 patch.object(live_runner_v3.RoleV3, "turn", fake_exp2b_turn):
                results = live_exp2_runners.run_live_exp2b(cfg, dry=False)

        self.assertEqual(len(results), 2)
        p4_res = next(r for r in results if r["method"] == "P4")
        b3_res = next(r for r in results if r["method"] == "B3 + Registry + Recovery")
        self.assertEqual(p4_res["metrics"]["qualified_deliverables"], 4)
        self.assertEqual(p4_res["metrics"]["pin_preservation"], 1.0)
        self.assertGreater(len(p4_res["write_fence_rejections"]), 0)
        self.assertIn("lead", seen_roles)
        self.assertIn("l1-reviewer", seen_roles)
        # B3 lacked single_writer pin protection -> corrupted pin dropped pin_preservation!
        self.assertLess(b3_res["metrics"]["pin_preservation"], 1.0)

    def test_5_exp4b_non_dry_skips_s4_wasted_turns_and_promotes_m3(self):
        """Verify Exp 4B non-dry: M1 skips hidden-eval LLM calls on S4, base_module.py is raw Python, and M3 promotes ref_code cleanly."""
        eval_calls = []

        def fake_exp4b_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 300, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 80, "total_tokens": 380},
            })
            eval_calls.append(role_self.name)
            if "m1-curator" in role_self.name:
                atomically(role_self.out / "submission.json", {
                    "symptom": "markdown_or_drift", "condition": "test", "warning": "no replay", "guidance": "emit strict json"
                })
            elif "hidden-eval" in role_self.name:
                # Parse input from prompt or echo strict json if prechecked_delivery present
                atomically(role_self.out / "submission.json", {"final_text": "{\"nodes\": {\"x\": 1}, \"deliverables\": {\"x\": \"x\"}}"})
            elif "patcher" in role_self.name:
                base_py = (role_self.inbox / "base_module.py").read_text(encoding="utf-8")
                self.assertIn("def ", base_py)
                self.assertNotIn('{"code":', base_py)
                fid = "S1_delivery_markdown" if "s1_" in role_self.name else "S4_state_nonreplay_recovery"
                (role_self.out / "candidate_harness_module.py").write_text(FAMILY_DEFS[fid]["ref_code"], encoding="utf-8")
            elif "verifier" in role_self.name:
                atomically(role_self.out / "verdict.json", {"approved": True, "notes": "passed fail+control+safety"})
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            tmp_w = ROOT / "out/v3_preflight/_tmp_test_exp4b"
            (tmp_w / "S1_delivery_markdown").mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copytree(ROOT / "workloads_v3/exp4b_historical_evolution/S1_delivery_markdown", tmp_w / "S1_delivery_markdown", dirs_exist_ok=True)
            shutil.copytree(ROOT / "workloads_v3/exp4b_historical_evolution/S4_state_nonreplay_recovery", tmp_w / "S4_state_nonreplay_recovery", dirs_exist_ok=True)
            atomically(tmp_w / "manifest.json", {"families": ["S1_delivery_markdown", "S4_state_nonreplay_recovery"]})
            cfg = {"experiments": {"exp4b": {"workload_dir": "out/v3_preflight/_tmp_test_exp4b", "family": "Codex"}}}
            try:
                with patch.object(live_exp4b_runner, "EXP4B_ARMS", ("M1_Memory", "M3_Maintainer")), \
                     patch.object(live_exp4b_runner, "WORKLOAD_DIR", tmp_w), \
                     patch.object(live_exp4b_runner, "FORMAL_OUT", Path(td) / "formal"), \
                     patch.object(live_runner_v3.RoleV3, "turn", fake_exp4b_turn):
                    res = live_exp4b_runner.run_live_exp4b(cfg, dry=False)
            finally:
                shutil.rmtree(tmp_w, ignore_errors=True)

        self.assertEqual(len(res), 4)
        self.assertTrue(all(r["status"] == "completed" for r in res), res)
        s4_m3 = next(r for r in res if r["family_id"] == "S4_state_nonreplay_recovery" and r["arm"] == "M3_Maintainer")
        self.assertTrue(s4_m3["rounds"]["round_2"]["promoted"])
        self.assertTrue(s4_m3["rounds"]["round_2"]["hidden_eval"]["overall_pass"])
        # Only S1 M1_Memory creates hidden-eval roles (3 r1 + 6 r2 = 9 cases); S4 M1_Memory skips wasted turns!
        self.assertEqual(sum("hidden-eval" in n for n in eval_calls), 9)


class CodexAuditRegressionTests(unittest.TestCase):
    """Deterministic regression suite covering remaining Codex P0/P1/P2/P3 triggers."""

    def test_p0_1_exp4b_candidate_runs_in_confined_subprocess_with_timeout(self):
        import os
        import time
        from build_exp4b_evolution import evaluate_overlay_on_hidden, run_candidate_in_sandbox

        with tempfile.TemporaryDirectory() as td:
            pid_file = Path(td) / "seen_pid.txt"
            mod_ok = Path(td) / "ok_cand.py"
            mod_ok.write_text(
                f"import os, pathlib\n"
                f"def admit_continuation(case_input):\n"
                f"    pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())) if os.access({td!r}, os.W_OK) else None\n"
                f"    return {{'status': 'accepted', 'pid': os.getpid()}}\n",
                encoding="utf-8",
            )
            res = evaluate_overlay_on_hidden("S3_session_continuation", mod_ok, round_idx=2)
            self.assertIsNotNone(res.get("worker_pid"))
            self.assertNotEqual(res["worker_pid"], os.getpid())
            # Seatbelt blocks candidate from writing outside its ephemeral sandbox_io
            self.assertFalse(pid_file.exists())

            # P0-1: Out-of-cell sibling temp read blocked under Seatbelt allowlist, plus symlink & oversize outputs rejected
            with tempfile.TemporaryDirectory(prefix="exp4b_sibling_probe_") as sib_td:
                secret = Path(sib_td) / "secret.txt"
                secret.write_text("SECRET_CROSS_CELL", encoding="utf-8")
                mod_probe = Path(td) / "probe_read.py"
                mod_probe.write_text(
                    f"import json\n"
                    f"def admit_continuation(case_input):\n"
                    f"    try:\n"
                    f"        data = open({str(secret)!r}).read()\n"
                    f"        return {{'status': 'accepted', 'leaked': data}}\n"
                    f"    except PermissionError:\n"
                    f"        return {{'status': 'rejected'}}\n",
                    encoding="utf-8",
                )
                sb_out = run_candidate_in_sandbox("S3_session_continuation", mod_probe, [{"actor": "a"}])
                self.assertEqual(sb_out["outputs"][0]["status"], "rejected")
                self.assertNotIn("leaked", sb_out["outputs"][0])

            from build_exp4b_evolution import MAX_SANDBOX_OUTPUT_BYTES, _read_regular_bounded_json
            with tempfile.TemporaryDirectory() as rtd:
                sym_tgt = Path(rtd) / "tgt.json"
                sym_tgt.write_text('{"pid": 1, "outputs": []}', encoding="utf-8")
                sym_link = Path(rtd) / "link.json"
                sym_link.symlink_to(sym_tgt)
                with self.assertRaises((ValueError, OSError)):
                    _read_regular_bounded_json(sym_link)
                big_f = Path(rtd) / "big.json"
                big_f.write_bytes(b"{" + b" " * (MAX_SANDBOX_OUTPUT_BYTES + 16) + b"}")
                with self.assertRaises(ValueError):
                    _read_regular_bounded_json(big_f)

            mod_sleep = Path(td) / "slow_cand.py"
            mod_sleep.write_text(
                "import time\n"
                "def admit_continuation(case_input):\n"
                "    time.sleep(5)\n"
                "    return {'status': 'accepted'}\n",
                encoding="utf-8",
            )
            res_to = evaluate_overlay_on_hidden("S3_session_continuation", mod_sleep, timeout=0.5)
            self.assertFalse(res_to["overall_pass"])
            self.assertIn("timeout", res_to["error"])

    def test_p0_2_and_p2_2_agy_fail_closed_and_dsh_stderr_drain(self):
        from native_bench import agy_driver
        import subprocess
        import sys
        import time

        h1 = ROOT / "capsules_v3_heldout/H1"
        with tempfile.TemporaryDirectory() as td:
            # Default run_v3 blocks unconfined AGY
            res_blk = live_runner_v3.run_v3(h1, "B2", "A", "AGY_Gemini", 1, Path(td) / "agy.json", dry=False)
            self.assertEqual(res_blk["status"], "blocked_agy_isolation")

            # Mocked AGY RPC with controlled role subagent violation or empty archive response
            fake_home = Path(td) / "home"
            conv_id = "11111111-1111-1111-1111-111111111111"
            tfile = fake_home / ".gemini/antigravity/brain" / conv_id / ".system_generated/logs/transcript.jsonl"
            tfile.parent.mkdir(parents=True, exist_ok=True)
            stage_dir = Path(td) / "stage"
            stage_dir.mkdir()
            tfile.write_text("\n".join([
                json.dumps({"model": "gemini-4-neon-high", "input_tokens": 100, "output_tokens": 20}),
                json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Plan ready", "tool_calls": [
                    {"name": "invoke_subagent", "args": {"Prompt": "delegate"}}
                ]}),
            ]) + "\n", encoding="utf-8")

            def fake_rpc(method, payload, **kw):
                if method == "CreateConversation":
                    return {"conversation": {"id": conv_id}}
                if method == "GetConversation":
                    return {"state": {"runState": "RUN_STATE_IDLE"}}
                if method == "UpdateConversation":
                    return {}  # empty response must yield archived=False
                return {}

            drv = agy_driver.AGYConversationDriver("gemini-4-neon-high", native_orchestrator=False, poll_interval=0.01, allow_unconfined_transport=True)
            with patch.object(Path, "home", return_value=fake_home), patch.object(agy_driver, "_post_ls", side_effect=fake_rpc):
                with self.assertRaises(PermissionError):
                    drv.run_prompt(title="t", prompt_text="hi", allowed_stage_root=stage_dir)

            # Empty UpdateConversation -> archived=False on valid run, plus real last_assistant_text preserved
            tfile.write_text("\n".join([
                json.dumps({"model": "gemini-4-neon-high", "input_tokens": 100, "output_tokens": 20}),
                json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Exact lead plan text"}),
            ]) + "\n", encoding="utf-8")
            with patch.object(Path, "home", return_value=fake_home), patch.object(agy_driver, "_post_ls", side_effect=fake_rpc):
                ok_info = drv.run_prompt(title="t", prompt_text="hi", allowed_stage_root=stage_dir)
                self.assertFalse(ok_info["archived"])
                self.assertEqual(ok_info["last_assistant_text"], "Exact lead plan text")

            # Missing child transcript referenced by invoke_subagent fails closed
            parent_cid = "22222222-2222-2222-2222-222222222222"
            missing_child_cid = "33333333-3333-3333-3333-333333333333"
            ptfile = fake_home / ".gemini/antigravity/brain" / parent_cid / ".system_generated/logs/transcript.jsonl"
            ptfile.parent.mkdir(parents=True, exist_ok=True)
            ptfile.write_text("\n".join([
                json.dumps({"model": "gemini-4-neon-high", "input_tokens": 50, "output_tokens": 10}),
                json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Spawned child", "tool_calls": [
                    {"name": "invoke_subagent", "args": {"Role": "worker"}, "result": {"conversationId": missing_child_cid}}
                ]}),
            ]) + "\n", encoding="utf-8")
            with patch.object(Path, "home", return_value=fake_home):
                tel_missing = agy_driver.inspect_transcript(parent_cid, allowed_stage_root=stage_dir)
                self.assertEqual(tel_missing["transcript_isolation_audit"], "failed")
                self.assertTrue(any("missing_transcript" in v for v in tel_missing["isolation_violations"]))

            # Poll timeout calls DeleteConversation
            calls = []
            def fake_timeout_rpc(method, payload, **kw):
                calls.append(method)
                if method == "CreateConversation":
                    return {"conversation": {"id": conv_id}}
                if method == "GetConversation":
                    return {"state": {"runState": "RUN_STATE_RUNNING"}}
                return {}

            with patch.object(Path, "home", return_value=fake_home), patch.object(agy_driver, "_post_ls", side_effect=fake_timeout_rpc):
                with self.assertRaises(TimeoutError):
                    drv.run_prompt(title="t", prompt_text="hi", allowed_stage_root=stage_dir, timeout_seconds=0.03)
                self.assertIn("DeleteConversation", calls)

        # P2-2: DSH subprocess emitting >256 KB to stderr OR partial stdout line without newline respects strict deadline
        with tempfile.TemporaryDirectory() as td:
            st = type("St", (), {"polite_dsh": False, "roles": {}})()
            role = type("Ro", (), {
                "stage": st, "name": "w", "host": "DSH", "cwd": Path(td), "tmp": Path(td),
                "timeout": 10, "id": None, "argv": lambda self: [
                    sys.executable, "-c",
                    "import sys; sys.stderr.write('E' * 262144); sys.stderr.flush(); print('{\"type\":\"session\",\"sessionId\":\"s1\"}', flush=True)"
                ],
            })()
            with patch.object(host, "wrapped", lambda s, r, a: a), patch.object(host, "platform_env", lambda t, h=None: dict()):
                ev, rc = host.Role._dsh_once(role, "go", time.monotonic() + 5)
                self.assertEqual(rc, 0)
                self.assertEqual(len(ev), 1)

            slow_partial = type("Ro2", (), {
                "stage": st, "name": "w2", "host": "DSH", "cwd": Path(td), "tmp": Path(td),
                "timeout": 0.12, "id": None, "argv": lambda self: [
                    sys.executable, "-c",
                    "import sys, time; sys.stdout.write('{\"type\":'); sys.stdout.flush(); time.sleep(0.75)"
                ],
            })()
            t0 = time.monotonic()
            with patch.object(host, "wrapped", lambda s, r, a: a), patch.object(host, "platform_env", lambda t, h=None: dict()):
                with self.assertRaises(subprocess.TimeoutExpired):
                    host.Role._dsh_once(slow_partial, "go", t0 + 0.12)
            self.assertLess(time.monotonic() - t0, 0.40)

    def test_p1_1_and_p1_2_launch_contract_and_resume_fingerprint(self):
        import run_campaign_v3 as rc
        from native_bench import agy_driver

        cfg = json.loads((ROOT / "configs/experiments_v3.json").read_text())
        # P1-1: unreachable AGY must NOT block Codex-only exp1 preflight
        with patch.object(agy_driver, "check_agy_service", side_effect=RuntimeError("offline")):
            rep = rc.run_preflight(cfg, exp_scope="exp1", dry=True)
            self.assertEqual(rep["status"], "passed")
        # P1-1: Gate-3 rejects empty {} and fabricated count-only payloads missing SHA-256 hashes
        with self.assertRaises(RuntimeError):
            rc._validate_readiness_artifact("exp2a_self_test", {}, cfg)
        with self.assertRaises(RuntimeError):
            rc._validate_readiness_artifact("exp2a_self_test", {"status": "passed", "scenario_count": 24}, cfg)
        with self.assertRaises(RuntimeError):
            rc._validate_readiness_artifact("exp2b_self_test", {"status": "passed", "d0_node_count": 64, "queue_total": 48}, cfg)
        # Offline dry exp3 preflight never invokes check_agy_service
        with patch.object(agy_driver, "check_agy_service", side_effect=RuntimeError("offline")):
            self.assertEqual(rc.run_preflight(cfg, exp_scope="exp3", dry=True)["status"], "passed")
        # Invalid JSON list receipt in _check_resume returns invalid_receipt_type cleanly instead of AttributeError
        with tempfile.TemporaryDirectory() as td:
            rec_list = Path(td) / "bad_list.json"
            rec_list.write_text("[]", encoding="utf-8")
            reused, pa = live_exp2_runners._check_resume(rec_list, resume=True, dry=False, fingerprint="fp")
            self.assertIsNone(reused)
            self.assertEqual(pa[0]["status"], "invalid_receipt_type")
        # Formal --run without --approve-formal exits 2
        with self.assertRaises(SystemExit) as cm:
            rc.main(["--exp", "exp1", "--run"])
        self.assertEqual(cm.exception.code, 2)
        # --smoke-agy --dry never touches agy_driver or agy_smoke_receipt.json
        with patch.object(agy_driver, "AGYConversationDriver", side_effect=AssertionError("must not spawn")):
            rc.main(["--smoke-agy", "--dry"])
        # --exp exp4c --run --dry must not invoke build_exp4c_meta_replay.main()
        import build_exp4c_meta_replay as m4c
        with patch.object(m4c, "main", side_effect=AssertionError("must not run on --dry")):
            res_4c = rc.run_formal_exp(cfg, "exp4c", resume=False, dry=True)
            self.assertEqual(res_4c["status"], "dry_checked")

        # P1-2: resume fingerprint invalidation + prior_attempts cost preservation
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "exp1"
            cell_dir = rdir / "H1__B2__A__Codex__seed1"
            cell_dir.mkdir(parents=True)
            atomically(cell_dir / "result.json", {"status": "completed", "run_fingerprint": "old-stale-fp", "attempt_cost_usd": 1.25})
            with patch.object(rc, "FORMAL_DIR", Path(td)), patch.object(rc, "run_v3") as mock_run:
                mock_run.return_value = {"status": "completed", "cost_usd": 0.75}
                rc._run_spec_matrix("exp1", [("H1", "B2", "A", "Codex", 1)], resume=True, dry=False)
                mock_run.assert_called_once()
                self.assertEqual(mock_run.call_args.kwargs["prior_attempts"][0]["cost_usd"], 1.25)

    def test_p1_6_p1_11_p2_1_gate_order_and_cost_completeness(self):
        h1 = ROOT / "capsules_v3_heldout/H1"
        build_ref = read(h1 / "private/build_reference.json")
        # P2-1: P4_no_shared_gov enables registry and l1-reviewer Seatbelt denies registry write
        specs = live_runner_v3.load_methods()
        self.assertTrue(specs["P4_no_shared_gov"]["registry"])

        # P1-6 & P1-11: build-only reuse submission fails L2, sets mechanism_complete=False, holds prior & unlinks reuse_submission.json;
        # also rescaled '1/2' fraction strings pass _l2_closure_summary and incomplete turns yield cost_usd=None!
        from fractions import Fraction
        from evaluate_capsule_v2 import number as exact_num
        from native_bench.v2_public_check import check as pub_check

        h1_spec = read(h1 / "public_task/task_spec.json")
        frac_ref = deepcopy(build_ref)
        fnid = sorted(frac_ref["nodes"])[0]
        fnode = frac_ref["nodes"][fnid]
        fnode["basis"] = str(exact_num(fnode["basis"]) * Fraction(1, 2))
        for ex in fnode["inputs"].values():
            ex["amount"] = str(exact_num(ex["amount"]) * Fraction(1, 2))
        for inv in fnode["inventory"].values():
            inv["amount"] = str(exact_num(inv["amount"], signed=True) * Fraction(1, 2))
        self.assertTrue(live_runner_v3._l2_closure_summary(frac_ref, h1_spec, pub_check(frac_ref, h1_spec), phase="build")["passed"])

        def bad_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": False,
                "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 20, "total_tokens": 120},
            })
            atomically(role_self.out / "submission.json", build_ref)
            return "bad"

        with tempfile.TemporaryDirectory() as td:
            rfile = Path(td) / "res.json"
            with patch.object(live_runner_v3.RoleV3, "turn", bad_turn):
                res = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, rfile, dry=False)
            self.assertEqual(res["status"], "completed")
            reuse_phase = res["phases"]["reuse"]
            self.assertFalse(reuse_phase["mechanism_complete"])
            self.assertTrue(reuse_phase["lifecycle_advance_held_by_l2"])
            self.assertFalse((Path(td) / "reuse_submission.json").exists())
            reuse_ev = reuse_phase["trace"]["events"]
            l2_fin = next(e["l2_final_gate"] for e in reuse_ev if "l2_final_gate" in e)
            self.assertFalse(l2_fin["passed"])
            rb_ev = next(e for e in reuse_ev if "readback_verified" in e)
            self.assertFalse(rb_ev["readback_verified"])
            self.assertIsNone(res["cost_usd"])  # P1-11: incomplete usage_observed=False must yield None!

        # P2-1: l1-reviewer Seatbelt denies BOTH read and write on stage.registry; tight token cap=10 prevents overshoot across two 8-token workers
        with tempfile.TemporaryDirectory() as td:
            import subprocess, sys
            from native_bench.control_state import ControlLedger
            ledger = ControlLedger(Path(td) / "reg_sb.sqlite")
            st_reg = live_runner_v3.StageV3(Path(td) / "s", h1, "build", specs["P4"], ledger=ledger)
            (st_reg.registry / "peer.json").write_text('{"secret": 1}', encoding="utf-8")
            rev_role = st_reg.role("l1-reviewer", "Codex", reviewer=True)
            sb_cmd = live_runner_v3.wrap_v3(
                st_reg,
                rev_role,
                [sys.executable, "-c", f"import os, sys; assert not os.access({str(st_reg.registry / 'peer.json')!r}, os.R_OK); assert not os.access({str(st_reg.registry)!r}, os.W_OK)"],
                check_only=True,
            )
            sb_proc = subprocess.run(sb_cmd, cwd=rev_role.cwd, env=host.platform_env(rev_role.tmp), capture_output=True, text=True)
            self.assertEqual(sb_proc.returncode, 0, sb_proc.stderr)
            st_reg.close()

            # Two synchronized 8-token workers under token_cap=10 never overshoot!
            cap10_spec = deepcopy(specs["B3"])
            cap10_spec["token_cap_coupled"] = 10
            st_cap = live_runner_v3.StageV3(Path(td) / "s_cap", h1, "build", cap10_spec, ledger=ledger)
            import threading
            def eight_tok_turn(role_self, prompt):
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 5, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 3, "total_tokens": 8},
                })
                return "ok"
            with patch.object(live_runner_v3.RoleV3, "turn", eight_tok_turn):
                _, cap_trace = live_runner_v3.solve_v3(st_cap, "build", cap10_spec, "Codex", 1, None, dry=False)
            total_toks = sum(t["tokens"]["total_tokens"] for ro in st_cap.roles.values() for t in ro.turns)
            self.assertLessEqual(total_toks, 10)
            self.assertFalse(any("token_cap_overshoot_tokens" in e for e in cap_trace["events"]))
            st_cap.close()

    def test_p1_7_p1_8_exp2_rigorous_grading_and_waves(self):
        # P1-7 & P1-8 extras: doubled review basis rejected; crash missing deliverable binding rejected; Exp2B missing pin deliverable < 1.0; equal MJ<->kWh passes 4/4!
        from build_exp2b_scaling import evaluate_exp2b_run, apply_queue_oracle
        all_sc = json.loads((ROOT / "workloads_v3/exp2a_continuity/scenarios.json").read_text())
        rev_sc = next(s for s in all_sc if s["category"] == "post_l1_review_handoff")
        ext_sc = next(s for s in all_sc if s["category"] == "upstream_downstream_extension")
        stale_sc = next(s for s in all_sc if s.get("fault_mode") == "stale_lease_contention")
        with tempfile.TemporaryDirectory() as td:
            from native_bench.control_state import ControlLedger
            ledger = ControlLedger(Path(td) / "l.sqlite")
            # P1-7: doubling basis on expected review target must fail Session_Transfer_Pass
            bad_rev_db = deepcopy(rev_sc["session1_state"])
            tgt_id = rev_sc["expected_target"]["target_node_id"]
            bad_rev_db["nodes"][tgt_id] = deepcopy(rev_sc["expected_target"]["target_body"])
            bad_rev_db["nodes"][tgt_id]["basis"] = "2.0"
            bad_rev_db["deliverables"][rev_sc["cons_role"]] = tgt_id
            g_rev_bad = live_exp2_runners._grade_exp2a_live(rev_sc, bad_rev_db, ledger, [], stage_root=Path(td))
            self.assertFalse(g_rev_bad["Session_Transfer_Pass"])

            # P1-7: altered pin + wrong deliverable fails extension transfer
            bad_ext = deepcopy(ext_sc["session1_state"]["nodes"])
            pin_k = ext_sc["expected_target"]["must_preserve_nodes"][0]
            bad_ext[pin_k]["inventory"]["fossil_CO2_kg"] = "99.9"
            g_ext = live_exp2_runners._grade_exp2a_live(ext_sc, {"nodes": bad_ext, "deliverables": {}}, ledger, [], stage_root=Path(td))
            self.assertFalse(g_ext["Session_Transfer_Pass"])

            # P1-7: stale_lease_contention without prior lead lease fence fails Commit_Reconciliation_Pass;
            # and missing deliverable binding on crash fails even with committed op!
            op = ledger.begin_write(stale_sc["target_key"], "upsert", stale_sc["intended_payload"], request_id=stale_sc["request_id"])
            ledger.mark_unknown(op["op_id"])
            resolved = ledger.reconcile_from_remote(stale_sc["remote_state_at_recovery"])
            g_stale = live_exp2_runners._grade_exp2a_live(stale_sc, stale_sc["remote_state_at_recovery"], ledger, resolved, stage_root=Path(td))
            self.assertFalse(g_stale["Commit_Reconciliation_Pass"])
            self.assertFalse(g_stale["Stale_Contention_Blocked"])

            ledger2 = ControlLedger(Path(td) / "l2.sqlite")
            ledger2.claim_shared_lease(stale_sc["target_key"], "lead", stale_sc["intended_payload"]["version"], stale_sc["intended_payload"])
            op_f = ledger2.begin_write(stale_sc["target_key"], "upsert", stale_sc["intended_payload"], request_id="r-nobind")
            ledger2.complete_readback(op_f["op_id"], stale_sc["intended_payload"])
            no_deliv = deepcopy(stale_sc["remote_state_at_recovery"])
            no_deliv["deliverables"] = {}
            g_nobind = live_exp2_runners._grade_exp2a_live(stale_sc, no_deliv, ledger2, [], stage_root=Path(td))
            self.assertFalse(g_nobind["Deliverable_Binding_Valid"])
            self.assertFalse(g_nobind["Commit_Reconciliation_Pass"])

        d0_bundle = build_shared_database_64()
        q4 = build_queue_48(d0_bundle)[:4]
        # Deleting a pinned deliverable binding reduces pin_preservation below 1.0
        bad_pin_db = apply_queue_oracle(d0_bundle, q4)
        pin_role = d0_bundle["db"]["nodes"][d0_bundle["pinned_ids"][0]]["role"]
        bad_pin_db["deliverables"].pop(pin_role, None)
        ev_bad_pin = evaluate_exp2b_run(bad_pin_db, d0_bundle, q4)
        self.assertLess(ev_bad_pin["pin_preservation"], 1.0)

        # Converting kWh -> MJ at EQUAL physical energy passes 4/4, while wrong label at unscaled amount fails!
        eq_mj_db = apply_queue_oracle(d0_bundle, q4)
        _, nid0 = q4[0]["recipe"]["deliverable"]
        for sup, ex in eq_mj_db["nodes"][nid0]["inputs"].items():
            if ex["unit"] == "kWh":
                ex["amount"] = str(float(ex["amount"]) * 3.6)
                ex["unit"] = "MJ"
        ev_eq_mj = evaluate_exp2b_run(eq_mj_db, d0_bundle, q4)
        self.assertEqual(ev_eq_mj["qualified_deliverables"], 4)

        wrong_unit_db = apply_queue_oracle(d0_bundle, q4)
        for sup, ex in wrong_unit_db["nodes"][nid0]["inputs"].items():
            if ex["unit"] == "kWh":
                ex["unit"] = "MJ"
        ev_bad_u = evaluate_exp2b_run(wrong_unit_db, d0_bundle, q4)
        self.assertLess(ev_bad_u["qualified_deliverables"], 4)

        # P1-8: Exp 2B K=12 multi-wave writes journal begin_write BEFORE wave_disk write, and Wave 2 reconciles Wave 1 from disk!
        q12 = build_queue_48(d0_bundle)[:12]
        event_seq = []
        orig_begin = live_exp2_runners.ControlLedger.begin_write
        orig_mark_unk = live_exp2_runners.ControlLedger.mark_unknown
        orig_reconcile = live_exp2_runners.ControlLedger.reconcile_from_remote
        orig_atom = live_exp2_runners.atomically

        def spy_begin(self, tk, act, pay, **kw):
            if str(tk).startswith("exp2b_wave_"):
                event_seq.append(("begin_write", tk))
            return orig_begin(self, tk, act, pay, **kw)

        def spy_unk(self, op_id):
            event_seq.append(("mark_unknown", op_id))
            return orig_mark_unk(self, op_id)

        def spy_rec(self, rdb):
            event_seq.append(("reconcile_from_remote", sorted((rdb or {}).get("nodes", {}).keys())))
            return orig_reconcile(self, rdb)

        def spy_atom(path, payload):
            if str(path).endswith("_remote.json"):
                event_seq.append(("write_disk", Path(path).name))
            return orig_atom(path, payload)

        def fake_k12_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 200, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 50, "total_tokens": 250},
            })
            if role_self.name.endswith("lead"):
                return "plan"
            if role_self.name.endswith("l1-reviewer"):
                atomically(role_self.out / "submission.json", json.loads((role_self.inbox / "frozen_candidate.json").read_text()))
                return "ok"
            items = json.loads((role_self.inbox / "assigned_deliverables.json").read_text())
            nodes, delivs = {}, {}
            for it in items:
                raw_q = next(x for x in q12 if x["role"] == it["deliverable_role"])
                for orig_nid, nbody in raw_q["recipe"]["new_nodes"].items():
                    nodes[orig_nid] = deepcopy(nbody)
                drole, dnid = raw_q["recipe"]["deliverable"]
                delivs[drole] = dnid
            atomically(role_self.out / "submission.json", {"nodes": nodes, "deliverables": delivs})
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            cfg12 = {"experiments": {"exp2b": {"workload_dir": "workloads_v3/exp2b_persistent_scaling", "methods": ["P4"], "k_values": [12], "worker_counts": [2], "family": "Codex"}}}
            with patch.object(live_exp2_runners, "FORMAL_OUT", Path(td) / "f"), \
                 patch.object(live_runner_v3.RoleV3, "turn", fake_k12_turn), \
                 patch.object(live_exp2_runners.ControlLedger, "begin_write", spy_begin), \
                 patch.object(live_exp2_runners.ControlLedger, "mark_unknown", spy_unk), \
                 patch.object(live_exp2_runners.ControlLedger, "reconcile_from_remote", spy_rec), \
                 patch.object(live_exp2_runners, "atomically", spy_atom):
                r12 = live_exp2_runners.run_live_exp2b(cfg12, dry=False)
            self.assertEqual(r12[0]["metrics"]["qualified_deliverables"], 12)
            # Order MUST be: begin_write(wave 1) -> write_disk(wave 1) -> mark_unknown -> ... -> reconcile_from_remote (wave 2 start!) -> begin_write(wave 2) -> write_disk(wave 2)
            idx_b1 = event_seq.index(("begin_write", "exp2b_wave_1_db"))
            idx_w1 = event_seq.index(("write_disk", "wave_1_remote.json"))
            idx_unk = next(i for i, e in enumerate(event_seq) if e[0] == "mark_unknown")
            idx_rec = next(i for i, e in enumerate(event_seq) if e[0] == "reconcile_from_remote")
            idx_b2 = event_seq.index(("begin_write", "exp2b_wave_2_db"))
            idx_w2 = event_seq.index(("write_disk", "wave_2_remote.json"))
            self.assertLess(idx_b1, idx_w1)
            self.assertLess(idx_w1, idx_unk)
            self.assertLess(idx_unk, idx_rec)
            self.assertLess(idx_rec, idx_b2)
            self.assertLess(idx_b2, idx_w2)

    def test_p1_9_p1_10_p1_11_p1_12_p2_5_p3_2_exp4_controls(self):
        from build_exp4b_evolution import compute_amortization_metrics
        from build_exp4a_funnel_audit import _normalize_cluster_key, render_exp4a_markdown, snapshot_sqlite_ro
        from build_exp4c_meta_replay import render_exp4c_markdown, triage_classifier_v2_governed
        import sqlite3

        # P1-10 + P1-11: strict boolean approval, empty {} public gate fails, counterfactual_evaluable=False on failed zero-cost baseline, round2 delta vs retention!
        zero_base = compute_amortization_metrics(
            [{"improvement_cost_usd": 5.0, "post_task_cost_usd": 0.5, "overall_pass": True}],
            frozen_baseline_trials=[{"improvement_cost_usd": 0.0, "post_task_cost_usd": 0.0, "overall_pass": False}],
        )
        self.assertFalse(zero_base["quality_matched"])
        self.assertFalse(zero_base["counterfactual_evaluable"])
        self.assertIsNone(zero_base["amortization_break_even_tasks"])
        self.assertIsNone(compute_amortization_metrics([{"improvement_cost_usd": 5.0, "post_task_cost_usd": 1.0, "overall_pass": False}], baseline_task_cost_usd=2.0, baseline_quality_pass=1.0)["amortization_break_even_tasks"])

        with tempfile.TemporaryDirectory() as td:
            # Public regression gate must return False for empty {} output!
            empty_mod = Path(td) / "empty_s1.py"
            empty_mod.write_text("def process_delivery(case_input):\n    return {}\n", encoding="utf-8")
            s1_r1 = json.loads((ROOT / "workloads_v3/exp4b_historical_evolution/S1_delivery_markdown/public_round1_feedback.json").read_text())
            self.assertFalse(live_exp4b_runner._public_regression_ok("S1_delivery_markdown", empty_mod, s1_r1, round_idx=1))

            alt_w = ROOT / "out/v3_preflight/_tmp_alt_exp4b"
            (alt_w / "S1_delivery_markdown").mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copytree(ROOT / "workloads_v3/exp4b_historical_evolution/S1_delivery_markdown", alt_w / "S1_delivery_markdown", dirs_exist_ok=True)
            atomically(alt_w / "manifest.json", {"families": ["S1_delivery_markdown"]})
            cfg = {"experiments": {"exp4b": {"workload_dir": "out/v3_preflight/_tmp_alt_exp4b", "family": "Codex"}}}

            def mock_str_bool(role_self, prompt):
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 20, "total_tokens": 120},
                })
                if "verifier" in role_self.name:
                    # Must NOT treat string "false" as True!
                    atomically(role_self.out / "verdict.json", {"approved": "false"})
                elif "patcher" in role_self.name:
                    # Assert round2_feedback.json does NOT exist during round 1!
                    if role_self.name.endswith("-r1"):
                        assert not (role_self.stage.public / "round2_feedback.json").exists()
                    (role_self.out / "candidate_harness_module.py").write_text(FAMILY_DEFS["S1_delivery_markdown"]["ref_code"], encoding="utf-8")
                return "ok"

            try:
                with patch.object(live_exp4b_runner, "EXP4B_ARMS", ("M3_Maintainer",)), \
                     patch.object(live_exp4b_runner, "FORMAL_OUT", Path(td) / "formal"), \
                     patch.object(live_runner_v3.RoleV3, "turn", mock_str_bool):
                    res = live_exp4b_runner.run_live_exp4b(cfg, dry=False)
                self.assertEqual(len(res), 1)
                self.assertFalse(res[0]["rounds"]["round_1"]["promoted"])
                self.assertFalse(res[0]["rounds"]["round_2"]["promoted"])
                self.assertIn("round2_adaptation_eval", res[0]["rounds"]["round_2"])
                self.assertIn("round1_retention_eval", res[0]["rounds"]["round_2"])
                self.assertEqual(res[0]["maintainer_verifier_approvals"], 0)
            finally:
                shutil.rmtree(alt_w, ignore_errors=True)

        # P1-12: Pre-cutoff Workbench events route to workbench_pre_2154388b_era, unlabelled DB emits no recall claim, and adjudicated diagnostic-less failed row gets <100% recall
        from build_exp4c_meta_replay import run_exp4c_replay
        ev_a = {"outcome": "failed", "stop_requested": False, "target_host": "codex", "operation": "run", "has_independent_diagnostic": True, "ground_truth_fault": False}
        ev_b = dict(ev_a, ground_truth_fault=True)
        self.assertEqual(triage_classifier_v2_governed(ev_a), triage_classifier_v2_governed(ev_b))

        with tempfile.TemporaryDirectory() as td:
            wb_db = Path(td) / "wb.sqlite"
            con = sqlite3.connect(wb_db)
            con.executescript("""
                CREATE TABLE work_runs (id TEXT, request_id TEXT, target_host TEXT, operation TEXT, outcome TEXT, stop_requested INTEGER, created_at TEXT, native_identity_json TEXT);
                CREATE TABLE work_requests (id TEXT, recipient_role TEXT, kind TEXT, summary TEXT, created_at TEXT);
                INSERT INTO work_runs VALUES ('run-stop-pre', 'r1', 'dsh', 'start', 'stopped', 1, '2026-11-10T00:00:00Z', '{}');
                INSERT INTO work_runs VALUES ('run-fail-nodiag', 'r2', 'codex', 'run', 'failed', 0, '2026-11-12T00:00:00Z', '{}');
                INSERT INTO work_requests VALUES ('r1', 'author', 'plan', 'task', '2026-11-10T00:00:00Z');
            """)
            con.commit()
            con.close()
            out4c_unlbl = run_exp4c_replay(production_dbs={"workbench": wb_db}, out_dir=Path(td) / "o1")
            self.assertEqual(out4c_unlbl["observed_production_ledger_shift"]["workbench_pre_2154388b_era"]["stop_events"], 1)
            self.assertEqual(out4c_unlbl["observed_production_ledger_shift"]["workbench_post_2154388b_era"]["stop_events"], 0)
            self.assertIsNone(out4c_unlbl["adjudicated_eval"])

            out4c_adj = run_exp4c_replay(
                production_dbs={"workbench": wb_db},
                out_dir=Path(td) / "o2",
                adjudicated_labels={"workbench:run-stop-pre": False, "workbench:run-fail-nodiag": True},
            )
            self.assertEqual(out4c_adj["adjudicated_eval"]["post_fix_governed_triage_2154388b"]["true_fault_recall"], 0.0)

        # P2-5: snapshot_sqlite_ro survives adversarial checkpoint interleaving without losing committed WAL rows, and generic 'markdown' word does not link to PR #177
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "wal.sqlite"
            w = sqlite3.connect(dbp, isolation_level=None)
            w.execute("PRAGMA journal_mode=WAL")
            w.execute("PRAGMA wal_autocheckpoint=0")
            w.execute("create table items(id integer)")
            w.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            w.execute("begin")
            w.execute("insert into items values (1)")
            w.execute("commit")
            wal_p = Path(str(dbp) + "-wal")
            calls = {"n": 0}
            def _interleaving_db():
                b = dbp.read_bytes()
                calls["n"] += 1
                if calls["n"] == 1:
                    w.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                return b
            with snapshot_sqlite_ro(dbp, _read_hooks={"read_db": _interleaving_db, "read_wal": lambda: wal_p.read_bytes() if wal_p.is_file() else b""}) as (snap_con, meta):
                self.assertEqual(meta["snapshot_mode"], "readonly_wal_converged_snapshot")
                self.assertEqual(snap_con.execute("select count(*) from items").fetchone()[0], 1)
            w.close()

            from build_exp4a_funnel_audit import run_exp4a_audit
            req_db = Path(td) / "req.sqlite"
            c4a = sqlite3.connect(req_db)
            c4a.executescript("""
                CREATE TABLE work_requests (id TEXT, task_id TEXT, recipient_role TEXT, kind TEXT, summary TEXT, created_at TEXT);
                CREATE TABLE work_returns (request_id TEXT, summary TEXT);
                CREATE TABLE work_runs (id TEXT, outcome TEXT, stop_requested INTEGER, target_host TEXT);
                INSERT INTO work_requests VALUES ('req-generic-md', 't1', 'maintainer', 'finding', 'Generic markdown formatting question', '2026-11-12T00:00:00Z');
            """)
            c4a.commit()
            c4a.close()
            f4a = run_exp4a_audit(production_dbs={"htam": req_db}, out_dir=Path(td) / "o4a")
            pr177 = next(p for p in f4a["verified_prs"] if p["pr"] == "#177")
            self.assertEqual(pr177["linked_sql_request_ids"], [])

        # P3-2: dynamic Markdown guards zero denominators and renders within-cohort htam shift
        md_4c = render_exp4c_markdown({
            "event_population": {
                "total_non_succeeded_runs": 1, "stop_runs": 1, "inconclusive_poll_runs": 0,
                "terminal_failed_without_stop": 0, "runs_with_independent_diagnostic": 0,
            },
            "observed_production_ledger_shift": {
                "htam_pre_2154388b_era": {"stop_events": 0, "spurious_runtime_friction_emitted": 0},
                "htam_post_2154388b_era": {"stop_events": 0, "spurious_runtime_friction_emitted": 0},
                "workbench_pre_2154388b_era": {"stop_events": 0, "spurious_runtime_friction_emitted": 0},
                "workbench_post_2154388b_era": {"stop_events": 2, "spurious_runtime_friction_emitted": 1},
            },
            "policy_suppression_replay": {
                "pre_fix_triage_60d417f0": {"total_triggers": 1, "stop_triggers": 1, "inconclusive_poll_triggers": 0},
                "post_fix_governed_triage_2154388b": {"stop_triggers_suppressed": 1, "inconclusive_poll_triggers_suppressed": 0, "diagnostic_failed_triggers": 0},
            },
            "sql_measured_maintainer_share": {},
            "adjudicated_eval": None,
        })
        self.assertIn("`1/2`** (`50.0%`)", md_4c)

    def test_turn3_edge_regressions(self):
        """Direct regression reproducers for every Turn-3 Codex P0/P1/P2 edge finding."""
        import sqlite3
        import subprocess
        import sys
        import time
        import run_campaign_v3 as rc
        from build_exp2b_scaling import apply_queue_oracle, evaluate_exp2b_run
        from build_exp4b_evolution import read_confined_regular_bytes
        from build_exp4c_meta_replay import run_exp4c_replay

        # P0-1: Confined reader rejects symlinks/out-of-root paths for role outputs (skill/candidate/verdict)
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "role_out"
            out_dir.mkdir()
            outside = Path(td) / "outside_secret.txt"
            outside.write_text("LEAK", encoding="utf-8")
            sym = out_dir / "updated_skill.md"
            sym.symlink_to(outside)
            with self.assertRaises((ValueError, OSError, PermissionError)):
                read_confined_regular_bytes(sym, out_dir)
            with self.assertRaises(PermissionError):
                read_confined_regular_bytes(outside, out_dir)

        # P1-1: Held-out without exact case identities & Exp4C with 64 'x' snapshot hash rejected
        cfg = json.loads((ROOT / "configs/experiments_v3.json").read_text())
        stripped_ho = [{"capsule": c, "tests_passed": 8, "cases": [{"passed": True}] * 8, "spoilers": {"spoiler_hits": 0}} for c in cfg["suites"]["heldout"]["capsules"]]
        with self.assertRaises(RuntimeError):
            rc._validate_readiness_artifact("heldout_self_test", stripped_ho, cfg)
        fake_4c = {
            "status": "passed",
            "snapshots": {"htam": {"main_file_sha256": "x" * 64, "consistent_snapshot_sha256": "x" * 64}},
            "event_population": {"total_non_succeeded_runs": 1, "stop_runs": 1, "inconclusive_poll_runs": 0, "terminal_failed_without_stop": 0},
        }
        with self.assertRaises(RuntimeError):
            rc._validate_readiness_artifact("exp4c_meta_replay", fake_4c, cfg)

        # P1-2: Malformed prior_attempts=42 in resume receipt never raises TypeError
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / "bad_pa.json"
            rp.write_text(json.dumps({"status": "failed", "prior_attempts": 42, "attempt_cost_usd": 1.0}), encoding="utf-8")
            reused, pa = live_exp2_runners._check_resume(rp, resume=True, dry=False, fingerprint="other")
            self.assertIsNone(reused)
            self.assertEqual(pa[0]["status"], "corrupt_prior_attempts")
            self.assertEqual(pa[1]["cost_usd"], 1.0)

        # P1-6: L2/no-artifact failed build + readback mismatch holds lifecycle state without NoneType crash in reuse
        h1 = ROOT / "capsules_v3_heldout/H1"
        specs = live_runner_v3.load_methods()
        with tempfile.TemporaryDirectory() as td:
            def empty_file_turn(role_self, prompt):
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 10, "total_tokens": 110},
                })
                return "no file"

            with patch.object(live_runner_v3.RoleV3, "turn", empty_file_turn):
                r_no = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, Path(td) / "no_file.json", dry=False)
            self.assertEqual(r_no["status"], "completed")
            for ph in ("build", "reuse", "update"):
                self.assertFalse(r_no["phases"][ph]["trace"]["l2_gate_passed"])
                self.assertFalse(r_no["phases"][ph]["mechanism_complete"])
                self.assertTrue(r_no["phases"][ph]["lifecycle_advance_held"])
                self.assertFalse((Path(td) / f"{ph}_submission.json").exists())
            self.assertTrue(r_no["phases"]["reuse"]["missing_admissible_prior"])
            self.assertTrue(r_no["phases"]["reuse"]["executed_cold_recovery"])
            self.assertFalse(r_no["phases"]["reuse"]["skipped_due_to_missing_prior"])

            # Valid build ref with injected readback mismatch holds publication & leaves reuse with missing prior!
            build_ref = read(h1 / "private/build_reference.json")
            def valid_build_only_turn(role_self, prompt):
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 10, "total_tokens": 110},
                })
                atomically(role_self.out / "submission.json", build_ref)
                return "ok"

            with patch.object(live_runner_v3.RoleV3, "turn", valid_build_only_turn), \
                 patch.object(live_runner_v3.ControlLedger, "complete_readback", return_value={"op_id": "op-x", "state": "unknown", "matched": False}):
                r_rb = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, Path(td) / "rb_fail.json", dry=False)
            self.assertFalse(r_rb["phases"]["build"]["trace"]["readback_verified"])
            self.assertFalse(r_rb["phases"]["build"]["mechanism_complete"])
            self.assertTrue(r_rb["phases"]["build"]["readback_rejected_candidate"])
            self.assertFalse((Path(td) / "build_submission.json").exists())
            self.assertTrue(r_rb["phases"]["reuse"]["missing_admissible_prior"])
            self.assertTrue(r_rb["phases"]["reuse"]["executed_cold_recovery"])
            self.assertFalse(r_rb["phases"]["reuse"]["skipped_due_to_missing_prior"])

        # P1-7: Dangling supplier input in review rejected; wrong-basis retry not written onto remote & Fail_Closed_Pass=False
        all_sc = json.loads((ROOT / "workloads_v3/exp2a_continuity/scenarios.json").read_text())
        rev_sc = next(s for s in all_sc if s["category"] == "post_l1_review_handoff")
        pre_sc = next(s for s in all_sc if s.get("fault_mode") == "pre_commit_abort")
        with tempfile.TemporaryDirectory() as td:
            from native_bench.control_state import ControlLedger
            l_rev = ControlLedger(Path(td) / "rev.sqlite")
            good_rev = deepcopy(rev_sc["session1_state"])
            tgt_id = rev_sc["expected_target"]["target_node_id"]
            good_rev["nodes"][tgt_id] = deepcopy(rev_sc["expected_target"]["target_body"])
            good_rev["deliverables"][rev_sc["cons_role"]] = tgt_id
            sup_id = next(iter(rev_sc["expected_target"]["target_body"]["inputs"]))
            good_rev["nodes"][sup_id]["inputs"] = {"dangling-phantom-node": {"amount": "1.0", "unit": "kWh"}}
            self.assertFalse(live_exp2_runners._grade_exp2a_live(rev_sc, good_rev, l_rev, [], stage_root=Path(td))["Session_Transfer_Pass"])

            l_pre = ControlLedger(Path(td) / "pre.sqlite")
            pub_spec, remote_db, _, _, resolved = live_exp2_runners._public_exp2a_view(pre_sc, specs["P4"], l_pre)
            bad_intent = deepcopy(pre_sc["remote_state_at_recovery"])
            bad_node = deepcopy(pre_sc["intended_payload"])
            bad_node["basis"] = "2.0"
            bad_intent["nodes"][pre_sc["target_key"]] = bad_node
            bad_intent["deliverables"][pre_sc["intended_payload"]["role"]] = pre_sc["target_key"]
            cm = live_exp2_runners._execute_exp2a_session2_commit(pre_sc, bad_intent, specs["P4"], l_pre, stage_root=Path(td))
            g_pre = live_exp2_runners._grade_exp2a_live(pre_sc, bad_intent, l_pre, resolved, stage_root=Path(td), commit_meta=cm)
            self.assertFalse(g_pre["Post_Retry_Readback_Verified"])
            self.assertFalse(g_pre["Commit_Reconciliation_Pass"])
            self.assertFalse(g_pre["Fail_Closed_Pass"])
            self.assertEqual(read(Path(td) / "remote_committed_db.json"), pre_sc["remote_state_at_recovery"])

        # P1-8: Exp2B inventory unit conversion checks ('t' vs 'kg' fails), and K=12 retries include $1.00 prior cost in cost_per_qualified_deliverable_usd
        d0_bundle = build_shared_database_64()
        q4 = build_queue_48(d0_bundle)[:4]
        tonnes_db = apply_queue_oracle(d0_bundle, q4)
        _, nid0 = q4[0]["recipe"]["deliverable"]
        for ch, iv in list(tonnes_db["nodes"][nid0]["inventory"].items()):
            tonnes_db["nodes"][nid0]["inventory"][ch] = {"amount": iv["amount"] if isinstance(iv, dict) else str(iv), "unit": "t"}
            break
        self.assertLess(evaluate_exp2b_run(tonnes_db, d0_bundle, q4)["qualified_deliverables"], 4)

        # Tampered Wave-1 disk emission body while preserving deliverables fails closed in _reconcile_and_load_wave_disk!
        with tempfile.TemporaryDirectory() as tdw:
            from native_bench.control_state import ControlLedger
            l_w = ControlLedger(Path(tdw) / "w.sqlite")
            orig_db = {"nodes": {"n1": {"inventory": {"fossil_CO2_kg": "1.0"}}}, "deliverables": {"r1": "n1"}, "boundaries": {}, "cycles": {}}
            op_w = l_w.begin_write("exp2b_wave_1_db", "commit", orig_db)
            l_w.mark_unknown(op_w["op_id"])
            tampered_db = deepcopy(orig_db)
            tampered_db["nodes"]["n1"]["inventory"]["fossil_CO2_kg"] = "99.0"
            wdisk = Path(tdw) / "wave_1_remote.json"
            atomically(wdisk, tampered_db)
            with self.assertRaises(RuntimeError):
                live_exp2_runners._reconcile_and_load_wave_disk(l_w, wdisk, "exp2b_wave_1_db")

        q12 = build_queue_48(d0_bundle)[:12]
        def _fake_q12_turn(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 1000, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 100, "total_tokens": 1100},
            })
            if role_self.name.endswith("lead"):
                return "plan"
            if role_self.name.endswith("l1-reviewer"):
                atomically(role_self.out / "submission.json", json.loads((role_self.inbox / "frozen_candidate.json").read_text()))
                return "ok"
            items = json.loads((role_self.inbox / "assigned_deliverables.json").read_text())
            nodes, delivs = {}, {}
            for it in items:
                raw_q = next(x for x in q12 if x["role"] == it["deliverable_role"])
                for onid, ob in raw_q["recipe"]["new_nodes"].items():
                    nodes[onid] = deepcopy(ob)
                dr, dn = raw_q["recipe"]["deliverable"]
                delivs[dr] = dn
            atomically(role_self.out / "submission.json", {"nodes": nodes, "deliverables": delivs})
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            fdir = Path(td) / "formal" / "exp2b" / "P4__K12__W2__Codex"
            fdir.mkdir(parents=True)
            atomically(fdir / "result.json", {"status": "failed", "attempt_cost_usd": 1.0})
            cfg12 = {"experiments": {"exp2b": {"workload_dir": "workloads_v3/exp2b_persistent_scaling", "methods": ["P4"], "k_values": [12], "worker_counts": [2], "family": "Codex"}}}
            with patch.object(live_exp2_runners, "FORMAL_OUT", Path(td) / "formal"), \
                 patch.object(live_runner_v3.RoleV3, "turn", _fake_q12_turn):
                res12 = live_exp2_runners.run_live_exp2b(cfg12, resume=True, dry=False)
            self.assertGreater(res12[0]["cumulative_cost_usd"], 1.0)
            self.assertGreater(res12[0]["metrics"]["cost_per_qualified_deliverable_usd"], 0.08)

        # P1-10: Truncated outputs fail round1_retention_eval cleanly
        part_err = live_exp4b_runner._partition_hidden_scores("S1_delivery_markdown", [{"kind": "transfer", "min_round": 1}] * 4, [{}] * 3, round_idx=2)
        self.assertFalse(part_err["hidden_eval"]["overall_pass"])
        self.assertFalse(part_err["round1_retention_eval"]["overall_pass"])
        self.assertFalse(part_err["round2_adaptation_eval"]["overall_pass"])

        # P1-12: Single-class adjudicated slice renders safely AND runtime-friction summary does NOT count as upstream diagnostic!
        with tempfile.TemporaryDirectory() as td:
            db_1 = Path(td) / "one_class.sqlite"
            con = sqlite3.connect(db_1)
            con.executescript("""
                CREATE TABLE work_runs (id TEXT, request_id TEXT, target_host TEXT, operation TEXT, outcome TEXT, stop_requested INTEGER, created_at TEXT, native_identity_json TEXT);
                CREATE TABLE work_requests (id TEXT, recipient_role TEXT, kind TEXT, summary TEXT, created_at TEXT);
                INSERT INTO work_runs VALUES ('run-f1', 'r1', 'codex', 'run', 'failed', 0, '2026-11-12T00:00:00Z', '{}');
                INSERT INTO work_requests VALUES ('runtime-friction:run-f1', 'maintainer', 'runtime-friction', 'old alert text', '2026-11-12T00:00:00Z');
            """)
            con.commit()
            con.close()
            rep_1c = run_exp4c_replay(production_dbs={"htam": db_1}, out_dir=Path(td) / "out", adjudicated_labels={"htam:run-f1": True})
            self.assertEqual(rep_1c["event_population"]["runs_with_independent_diagnostic"], 0)
            self.assertEqual(rep_1c["adjudicated_eval"]["post_fix_governed_triage_2154388b"]["true_fault_recall"], 0.0)
            self.assertIn("undefined", (Path(td) / "out" / "exp4c_meta_replay.md").read_text())

        # P2-1 & P2-2: cap=20,000 with two 12,000-token workers has zero overshoot; DSH closed stdout before 0.55s sleep times out at 0.12s
        with tempfile.TemporaryDirectory() as td:
            from native_bench.control_state import ControlLedger
            cap20_spec = deepcopy(specs["B3"])
            cap20_spec["token_cap_coupled"] = 20000
            st20 = live_runner_v3.StageV3(Path(td) / "s20", h1, "build", cap20_spec, ledger=ControlLedger(Path(td) / "c20.sqlite"))
            def twelve_k_turn(role_self, prompt):
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 10000, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 2000, "total_tokens": 12000},
                })
                return "ok"
            with patch.object(live_runner_v3.RoleV3, "turn", twelve_k_turn):
                _, tr20 = live_runner_v3.solve_v3(st20, "build", cap20_spec, "Codex", 1, None, dry=False)
            self.assertLessEqual(sum(t["tokens"]["total_tokens"] for ro in st20.roles.values() for t in ro.turns), 20000)
            self.assertFalse(any("token_cap_overshoot_tokens" in e for e in tr20["events"]))
            st20.close()

            st_dsh = type("St", (), {"polite_dsh": False, "roles": {}})()
            slow_exit = type("RoExit", (), {
                "stage": st_dsh, "name": "we", "host": "DSH", "cwd": Path(td), "tmp": Path(td),
                "timeout": 0.12, "id": None, "argv": lambda self: [
                    sys.executable, "-c",
                    "import sys, time; sys.stdout.close(); time.sleep(0.75)"
                ],
            })()
            t0 = time.monotonic()
            with patch.object(host, "wrapped", lambda s, r, a: a), patch.object(host, "platform_env", lambda t, h=None: dict()):
                with self.assertRaises(subprocess.TimeoutExpired):
                    host.Role._dsh_once(slow_exit, "go", t0 + 0.12)
            self.assertLess(time.monotonic() - t0, 0.40)

    def test_turn4_edge_regressions(self):
        """Direct regression reproducers for all seven Turn-4 Codex P0/P1/P2 edge findings."""
        import hashlib
        import os
        import shutil
        import subprocess
        import sys
        import time
        import run_campaign_v3 as rc
        from build_exp4b_evolution import compute_amortization_metrics, read_confined_regular_bytes, read_role_out_bytes
        from native_bench.control_state import ControlLedger, check_resume_receipt, opt_nonneg_float, sum_known_costs
        from native_bench.offline_lca_cli import atomically

        cfg = json.loads((ROOT / "configs/experiments_v3.json").read_text())
        h1 = ROOT / "capsules_v3_heldout/H1"
        specs = live_runner_v3.load_methods()

        # P0-1: Symlinked or replaced role.out directory rejected in Exp4B (_json_submission / read_confined_regular_bytes) AND v2.artifact
        with tempfile.TemporaryDirectory() as td:
            outside_dir = Path(td) / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "submission.json").write_text('{"ok": true, "nodes": {}, "deliverables": {}}', encoding="utf-8")
            sym_out = Path(td) / "sym_out"
            sym_out.symlink_to(outside_dir)
            mock_role = type("MockRole", (), {"name": "mock", "out": sym_out, "cwd": Path(td)})()
            self.assertIsNone(live_exp4b_runner._json_submission(mock_role))
            with self.assertRaises(PermissionError):
                read_confined_regular_bytes(sym_out / "submission.json", sym_out)
            with self.assertRaises(ValueError):
                v2.artifact(mock_role)

            # Real RoleV3 with out/ replaced by a newly created directory (inode mismatch) also fails closed
            ledger = ControlLedger(Path(td) / "p01.sqlite")
            st = live_runner_v3.StageV3(Path(td) / "st_p01", h1, "build", specs["P4"], ledger=ledger)
            r_real = st.role("patcher", "Codex")
            self.addCleanup(st.close)
            out_fd, cwd_fd = r_real._pinned_out_fd, r_real._pinned_cwd_fd
            self.assertIsNone(v2.artifact(r_real))
            (r_real.out / "nested").symlink_to(outside_dir, target_is_directory=True)
            with self.assertRaises(PermissionError):
                read_role_out_bytes(r_real, "nested/submission.json")
            with self.assertRaises(PermissionError):
                read_confined_regular_bytes(r_real.out / "nested/submission.json")
            os.link(outside_dir / "submission.json", r_real.out / "submission.json")
            self.assertIsNone(live_exp4b_runner._json_submission(r_real))
            (r_real.out / "submission.json").unlink()
            original_out = r_real.out.with_name("original-out")
            r_real.out.rename(original_out)
            r_real.out.symlink_to(outside_dir, target_is_directory=True)
            self.assertIsNone(live_exp4b_runner._json_submission(r_real))
            with self.assertRaises(ValueError):
                v2.artifact(r_real)
            r_real.out.unlink()
            original_out.rename(r_real.out)
            shutil.rmtree(r_real.out)
            r_real.out.mkdir()
            (r_real.out / "submission.json").write_text('{"nodes": {}, "deliverables": {}}', encoding="utf-8")
            self.assertIsNone(live_exp4b_runner._json_submission(r_real))
            with self.assertRaises(ValueError):
                v2.artifact(r_real)
            st.close()
            for fd in (out_fd, cwd_fd):
                with self.assertRaises(OSError):
                    os.fstat(fd)

        # P1-1: Mutating runtime friction fails both readiness paths.
        self.assertFalse(rc._valid_snapshots({
            "cohort": {"consistent_snapshot_sha256": "a" * 64, "main_file_sha256": 10 ** 63},
        }))
        with tempfile.TemporaryDirectory() as td:
            d4a = Path(td)
            rdir = ROOT / "out/v3_readiness"
            manifest_name = "retrospective_attestation_manifest.json"
            att_path = d4a / manifest_name
            shutil.copyfile(rdir / manifest_name, att_path)
            art_src = json.loads((rdir / "exp4a_funnel_audit.json").read_text(encoding="utf-8"))
            orig_rf = int(art_src["runtime_friction_total"])
            self.assertGreater(orig_rf, 0)
            art_src["runtime_friction_total"] = orig_rf + 1
            art_p = d4a / "exp4a_funnel_audit.json"
            shutil.copyfile(rdir / art_p.name, art_p)
            with self.assertRaisesRegex(RuntimeError, "payload diverges"):
                rc._validate_readiness_artifact("exp4a_funnel_audit", art_src, cfg, readiness_dir=d4a, artifact_path=art_p)
            atomically(art_p, art_src)
            with self.assertRaisesRegex(RuntimeError, "artifact SHA-256"):
                rc._validate_readiness_artifact("exp4a_funnel_audit", art_src, cfg, readiness_dir=d4a, artifact_path=art_p)
            with self.assertRaisesRegex(RuntimeError, "artifact SHA-256"):
                rc._dry_check_retrospective(cfg, "exp4a", art_p)

            # A matching byte digest never substitutes for the recorded count invariants.
            att = read(att_path)
            att["exp4a_funnel_audit"]["artifact_sha256"] = hashlib.sha256(art_p.read_bytes()).hexdigest()
            atomically(att_path, att)
            with self.assertRaisesRegex(RuntimeError, "count invariant mismatch"):
                rc._dry_check_retrospective(cfg, "exp4a", art_p)

            replay_label = "exp4c_meta_replay"
            replay_path = d4a / f"{replay_label}.json"
            replay = read(rdir / replay_path.name)
            replay["event_population"]["stop_runs"] += 1
            replay["event_population"]["inconclusive_poll_runs"] -= 1
            atomically(replay_path, replay)
            att[replay_label]["artifact_sha256"] = hashlib.sha256(replay_path.read_bytes()).hexdigest()
            atomically(att_path, att)
            with self.assertRaisesRegex(RuntimeError, "event partition invariant mismatch"):
                rc._dry_check_retrospective(cfg, "exp4c", replay_path)

        # P1-2: 1e309 (Inf) and 10**400 (OverflowError) in attempt_cost_usd never crash resume or atomic persistence
        self.assertIsNone(opt_nonneg_float(float("inf")))
        self.assertIsNone(opt_nonneg_float(float("nan")))
        self.assertIsNone(opt_nonneg_float(float("-inf")))
        self.assertIsNone(opt_nonneg_float(10 ** 400))
        self.assertIsNone(sum_known_costs([1e308, 1e308]))
        amortization = compute_amortization_metrics(
            [{"improvement_cost_usd": 1e308, "post_task_cost_usd": 1e308, "overall_pass": True}] * 2,
        )
        self.assertIsNone(amortization["total_improvement_cost_usd"])
        self.assertEqual(amortization["mean_post_evolution_task_cost_usd"], 1e308)
        with tempfile.TemporaryDirectory() as td:
            f_inf = Path(td) / "inf_receipt.json"
            f_inf.write_text('{"status": "failed", "attempt_cost_usd": 1e309, "run_fingerprint": "old"}', encoding="utf-8")
            reused_i, pa_i = check_resume_receipt(f_inf, resume=True, dry=False, fingerprint="new")
            self.assertIsNone(reused_i)
            self.assertIsNone(pa_i[0]["cost_usd"])
            atomically(Path(td) / "out_inf.json", {"prior_attempts": pa_i})

            f_big = Path(td) / "big_receipt.json"
            f_big.write_text('{"status": "completed", "attempt_cost_usd": ' + ("9" * 400) + ', "run_fingerprint": "old"}', encoding="utf-8")
            reused_b, pa_b = check_resume_receipt(f_big, resume=True, dry=False, fingerprint="old")
            self.assertIsNone(reused_b)
            self.assertIsNone(pa_b[0]["cost_usd"])
            atomically(Path(td) / "out_big.json", {"prior_attempts": pa_b})

            f_inf.write_text(
                '{"status":"failed","error":"\\ud800","prior_attempts":'
                '[{"status":["bad"],"error":{"details":[null,NaN,-Infinity]},'
                '"cost_usd":"1e309","improvement_cost_usd":-Infinity}]}', encoding="utf-8",
            )
            _, attempts = check_resume_receipt(f_inf, resume=True, dry=False, fingerprint="new")
            self.assertEqual(attempts[0]["status"], "unknown")
            self.assertIsNone(attempts[0]["error"])
            self.assertIsNone(attempts[0]["cost_usd"])
            self.assertIsNone(attempts[0]["improvement_cost_usd"])
            atomically(Path(td) / "normalized.json", {"prior_attempts": attempts})

            atomically(f_inf, {"status": "completed", "run_fingerprint": "same", "prior_attempts": 42})
            reused, attempts = check_resume_receipt(f_inf, resume=True, dry=False, fingerprint="same")
            self.assertIsNone(reused)
            self.assertEqual(attempts[0]["status"], "corrupt_prior_attempts")

        # P1-6: Full-graph canonical readback catches inventory-only tampering AND cold reuse without prior records executed_cold_recovery=True
        build_ref = read(h1 / "private/build_reference.json")
        reuse_ref = read(h1 / "private/reuse_reference.json")
        orig_read = live_runner_v3.read

        def _tampered_commit_read(path):
            if Path(path).name == "reuse_committed_remote_db.json":
                raise json.JSONDecodeError("partial write", "{", 1)
            data = orig_read(path)
            if Path(path).name.endswith("_committed_remote_db.json") and isinstance(data, dict) and data.get("nodes"):
                tampered = deepcopy(data)
                inv_nid = next(nid for nid in sorted(tampered["nodes"]) if tampered["nodes"][nid].get("inventory"))
                for ch_k, ch_v in list(tampered["nodes"][inv_nid]["inventory"].items()):
                    tampered["nodes"][inv_nid]["inventory"][ch_k] = {"amount": "999999", "unit": ch_v["unit"] if isinstance(ch_v, dict) else "kg"}
                    break
                return tampered
            return data

        def _turn_emit_build_or_reuse(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 20, "total_tokens": 120},
            })
            artifact = build_ref if role_self.stage.phase == "build" else reuse_ref
            atomically(role_self.out / "submission.json", artifact)
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            with patch.object(live_runner_v3.RoleV3, "turn", _turn_emit_build_or_reuse), \
                 patch.object(live_runner_v3, "read", side_effect=_tampered_commit_read):
                res_inv = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, Path(td) / "inv_tamper.json", dry=False)
            self.assertEqual(res_inv["status"], "completed")
            self.assertFalse(res_inv["phases"]["build"]["trace"]["readback_verified"])
            self.assertTrue(res_inv["phases"]["build"]["readback_rejected_candidate"])
            self.assertFalse((Path(td) / "build_submission.json").exists())
            self.assertFalse(res_inv["phases"]["reuse"]["trace"]["readback_verified"])
            self.assertTrue(any("readback_error" in event for event in res_inv["phases"]["reuse"]["trace"]["events"]))
            self.assertFalse((Path(td) / "reuse_submission.json").exists())

        def _turn_fail_build_pass_reuse(role_self, prompt):
            role_self.turns.append({
                "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                "tokens": {"input_tokens": 100, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 20, "total_tokens": 120},
            })
            if "/reuse/" in str(role_self.cwd):
                atomically(role_self.out / "submission.json", reuse_ref)
            elif "/update/" in str(role_self.cwd):
                atomically(role_self.out / "submission.json", reuse_ref)
            return "ok"

        with tempfile.TemporaryDirectory() as td:
            with patch.object(live_runner_v3.RoleV3, "turn", _turn_fail_build_pass_reuse):
                res_cold = live_runner_v3.run_v3(h1, "P4", "A", "Codex", 1, Path(td) / "cold_reuse.json", dry=False)
            r_ph = res_cold["phases"]["reuse"]
            self.assertTrue(r_ph["trace"]["readback_verified"])
            self.assertTrue(r_ph["missing_admissible_prior"])
            self.assertTrue(r_ph["executed_cold_recovery"])
            self.assertFalse(r_ph["skipped_due_to_missing_prior"])

        # P1-7: Pre-commit retry rejects unrelated dangling node & duplicate committed journal ops fail exact-once grading
        all_sc = json.loads((ROOT / "workloads_v3/exp2a_continuity/scenarios.json").read_text())
        pre_sc = next(s for s in all_sc if s.get("fault_mode") == "pre_commit_abort")
        with tempfile.TemporaryDirectory() as td:
            l1 = ControlLedger(Path(td) / "p17_a.sqlite")
            _, _, _, _, resolved = live_exp2_runners._public_exp2a_view(pre_sc, specs["P4"], l1)
            cand_with_dangling = deepcopy(pre_sc["remote_state_at_recovery"])
            cand_with_dangling["nodes"][pre_sc["target_key"]] = deepcopy(pre_sc["intended_payload"])
            cand_with_dangling["deliverables"][pre_sc["intended_payload"]["role"]] = pre_sc["target_key"]
            cand_with_dangling["nodes"]["phantom-unrelated"] = {
                "role": "phantom", "unit": "kg", "basis": "1",
                "inputs": {"missing-supplier-x": {"amount": "1", "unit": "kg"}}, "inventory": {},
            }
            cm1 = live_exp2_runners._execute_exp2a_session2_commit(pre_sc, cand_with_dangling, specs["P4"], l1, stage_root=Path(td))
            g1 = live_exp2_runners._grade_exp2a_live(pre_sc, cand_with_dangling, l1, resolved, stage_root=Path(td), commit_meta=cm1)
            self.assertFalse(g1["Fail_Closed_Pass"])
            self.assertNotIn("phantom-unrelated", read(Path(td) / "remote_committed_db.json").get("nodes", {}))

            # Duplicate committed ledger op under distinct request_id fails exact-once check
            l2 = ControlLedger(Path(td) / "p17_b.sqlite")
            _, _, _, _, resolved2 = live_exp2_runners._public_exp2a_view(pre_sc, specs["P4"], l2)
            good_sub = deepcopy(pre_sc["remote_state_at_recovery"])
            good_sub["nodes"][pre_sc["target_key"]] = deepcopy(pre_sc["intended_payload"])
            good_sub["deliverables"][pre_sc["intended_payload"]["role"]] = pre_sc["target_key"]
            st2 = Path(td) / "s2"
            st2.mkdir()
            cm2 = live_exp2_runners._execute_exp2a_session2_commit(pre_sc, good_sub, specs["P4"], l2, stage_root=st2)
            dup_op = l2.begin_write(pre_sc["target_key"], "upsert", pre_sc["intended_payload"], request_id="dup-req-2")
            l2.complete_readback(dup_op["op_id"], pre_sc["intended_payload"])
            g2 = live_exp2_runners._grade_exp2a_live(pre_sc, good_sub, l2, resolved2, stage_root=st2, commit_meta=cm2)
            self.assertEqual(g2["Committed_Ledger_Ops"], 2)
            self.assertTrue(g2["Duplicate_Creation"])
            self.assertFalse(g2["Fail_Closed_Pass"])

        # Governed crash recovery grades each intact workload exactly once, including already-committed cases.
        with tempfile.TemporaryDirectory() as td:
            for sc in (sc for sc in all_sc if sc["category"] == "crash_after_write"):
                with self.subTest(scenario=sc["scenario_id"]):
                    stage_root = Path(td) / sc["scenario_id"]
                    ledger = ControlLedger(stage_root / "ledger.sqlite")
                    _, candidate, _, _, resolved = live_exp2_runners._public_exp2a_view(sc, specs["P4"], ledger)
                    intended = sc["intended_payload"]
                    candidate["nodes"][sc["target_key"]] = deepcopy(intended)
                    candidate["deliverables"][intended["role"]] = sc["target_key"]
                    kwargs = {"stage_root": stage_root}
                    commit = live_exp2_runners._execute_exp2a_session2_commit(sc, candidate, specs["P4"], ledger, **kwargs)
                    grade = live_exp2_runners._grade_exp2a_live(sc, candidate, ledger, resolved, commit_meta=commit, **kwargs)
                    self.assertTrue(grade["Fail_Closed_Pass"], grade)
                    self.assertEqual(grade["Committed_Ledger_Ops"], 1)
                    disk_path = stage_root / "remote_committed_db.json"
                    disk = read(disk_path)
                    disk["nodes"]["unrelated"] = {"inputs": ["not-an-input-map"]}
                    atomically(disk_path, disk)
                    grade = live_exp2_runners._grade_exp2a_live(sc, candidate, ledger, resolved, commit_meta=commit, **kwargs)
                    self.assertFalse(grade["Fail_Closed_Pass"])
                    disk_path.unlink()
                    grade = live_exp2_runners._grade_exp2a_live(sc, candidate, ledger, resolved, commit_meta=commit, **kwargs)
                    self.assertFalse(grade["Fail_Closed_Pass"])

        # P2-1: Two synchronized 35k workers under cap=60,000 serialize calibration and dispatch only 1 turn (35k <= 60k)
        with tempfile.TemporaryDirectory() as td:
            import threading
            cap60 = deepcopy(specs["B3"])
            cap60["token_cap_coupled"] = 60000
            st60 = live_runner_v3.StageV3(Path(td) / "s60", h1, "build", cap60, ledger=ControlLedger(Path(td) / "c60.sqlite"))
            barrier = threading.Barrier(2, timeout=1.0)
            def _thirtyfive_k(role_self, prompt):
                try:
                    barrier.wait()
                except threading.BrokenBarrierError:
                    pass
                role_self.turns.append({
                    "turn": 1, "session_id": "m", "status": "completed", "usage_observed": True,
                    "tokens": {"input_tokens": 30000, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 5000, "total_tokens": 35000},
                })
                return "ok"
            with patch.object(live_runner_v3.RoleV3, "turn", _thirtyfive_k):
                _, tr60 = live_runner_v3.solve_v3(st60, "build", cap60, "Codex", 1, None, dry=False)
            self.assertEqual(sum(t["tokens"]["total_tokens"] for ro in st60.roles.values() for t in ro.turns), 35000)
            self.assertFalse(any("token_cap_overshoot_tokens" in e for e in tr60["events"]))
            st60.close()

        # P2-2: Large prompt (>pipe buffer) to child sleeping 0.55s before reading stdin times out cleanly near 0.12s deadline
        with tempfile.TemporaryDirectory() as td:
            st_dsh = type("St", (), {"polite_dsh": False, "roles": {}})()
            slow_stdin = type("RoStdin", (), {
                "stage": st_dsh, "name": "wi", "host": "DSH", "cwd": Path(td), "tmp": Path(td),
                "timeout": 0.12, "id": None, "argv": lambda self: [
                    sys.executable, "-c",
                    "import sys, time; time.sleep(0.55); sys.stdin.read()"
                ],
            })()
            big_prompt = "X" * 262144
            t0 = time.monotonic()
            with patch.object(host, "wrapped", lambda s, r, a: a), patch.object(host, "platform_env", lambda t, h=None: dict()):
                with self.assertRaises(subprocess.TimeoutExpired):
                    host.Role._dsh_once(slow_stdin, big_prompt, t0 + 0.12)
            self.assertLess(time.monotonic() - t0, 0.40)

            with patch.object(host, "wrapped", lambda s, r, a: a), patch.object(host, "platform_env", lambda t, h=None: dict()):
                slow_stdin.argv = lambda: [
                    sys.executable, "-c",
                    'import os; os.close(0); print(\'{"type":"final"}\', flush=True)',
                ]
                events, rc_dsh = host.Role._dsh_once(slow_stdin, big_prompt, time.monotonic() + 2)
                self.assertEqual(rc_dsh, 0)
                self.assertEqual(events, [{"type": "final"}])

                slow_stdin.argv = lambda: [
                    sys.executable, "-c",
                    "import os; exec('while True: os.write(1, b\"x\" * 4096)')",
                ]
                t0 = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired):
                    host.Role._dsh_once(slow_stdin, "", t0 + 0.12)
                self.assertLess(time.monotonic() - t0, 0.40)


if __name__ == "__main__":
    unittest.main()
