"""Offline regression checks for the v3.2 supplement."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

import aggregate_v31_campaign as aggregate
from native_bench import agy_driver, live_exp4b_runner, live_runner as host, live_runner_v3
from native_bench.control_state import ControlLedger, check_resume_receipt, compute_run_fingerprint
from native_bench.offline_lca_cli import atomically
import run_v32_agy_tiered as agy
import run_v32_external as external

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "configs/experiments_v3.json").read_bytes())


class PollClock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class V32SupplementTests(unittest.TestCase):
    def test_external_matrix_and_pinned_sources(self):
        assets = external.upstream_sources()
        self.assertIn("SKILL.md", assets["lca-review"])
        self.assertIn(b"Quality gate G2", assets["lca-inventory"]["SKILL.md"])
        self.assertIn(b"class StakeholderAgent", assets["stakeholder"]["upstream-stakeholder.py"])
        groups = external.build_cells(CONFIG, "all", {})
        self.assertEqual(len(groups["exp1_external"]), 24)
        self.assertEqual(len(groups["exp2a_external"]), 24)
        self.assertEqual(Counter(c["identity"]["method"] for cells in groups.values() for c in cells),
                         {external.ARM_SKILLS: 8, external.ARM_HANDOFF: 8, external.ARM_GRAPH: 32})

    def _run_in_langgraph_venv(self):
        if Path(sys.prefix).resolve() == ROOT / ".venv_v32":
            return True
        process = subprocess.run([str(ROOT / ".venv_v32/bin/python"), "-B", "-m", "unittest", self.id()],
                                 cwd=ROOT, capture_output=True, text=True, timeout=90)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return False

    def test_langgraph_supervisor_passes_raw_worker_drafts_to_resumed_validator(self):
        if not self._run_in_langgraph_venv():
            return
        capsule = ROOT / CONFIG["suites"]["heldout"]["root"] / "H2"
        method = external.baseline_method()
        plan = {"branch_1": "supervisor-chosen A", "branch_2": {"scope": "supervisor-chosen B"}}
        branches = (
            {"nodes": {"shared": {"basis": "1"}}, "deliverables": {}, "raw": "A"},
            {"nodes": {"shared": {"basis": "2"}}, "raw": "B"},
        )
        prior = {"nodes": {"protected-prior-only": {"role": "history"}}, "deliverables": {}}
        final_graph = {"nodes": {}, "deliverables": {}}
        with external.stage_dir() as temp:
            root = Path(temp)
            for emit_final in (True, False):
                with self.subTest(emit_final=emit_final):
                    case = root / str(emit_final)
                    ledger = ControlLedger(case / "fixture.sqlite")
                    stage = live_runner_v3.StageV3(case / "update", capsule, "update", method,
                                                  ledger=ledger, prior=prior)
                    try:
                        measurements = stage.public / "measurements.json"
                        payload = json.loads(measurements.read_bytes())
                        payload["route_groups"] = [["preassigned-private-split-A"], ["preassigned-private-split-B"]]
                        atomically(measurements, payload)
                        flow = external.Phase(stage, "update", method, dry=False)
                        calls = Counter()

                        def recorded_turn(role, prompt):
                            calls[role.name] += 1
                            if role.name == "supervisor":
                                self.assertIn("evidence_public/", prompt)
                                self.assertIn("phase_evidence/", prompt)
                                atomically(role.out / "plan.json", plan)
                            elif role.name.startswith("branch-worker-"):
                                index = int(role.name[-1])
                                self.assertIn(f"branch_{index}", prompt)
                                self.assertNotIn("preassigned-private-split", prompt)
                                self.assertEqual(json.loads((role.inbox / "plan.json").read_bytes()), plan)
                                atomically(role.out / "submission.json", branches[index - 1])
                            else:
                                self.assertEqual(role.name, "validator")
                                self.assertEqual(set(p.name for p in role.inbox.iterdir()), {"branch_1.json", "branch_2.json"})
                                for index, original in enumerate(branches, 1):
                                    self.assertEqual(json.loads((role.inbox / f"branch_{index}.json").read_bytes()), original)
                                self.assertEqual(json.loads((stage.public / "starting_database.json").read_bytes()), prior)
                                self.assertIn("python3 ../bin/v2_public_check.py", prompt)
                                if emit_final:
                                    atomically(role.out / "submission.json", final_graph)
                                    argv = ["/usr/bin/python3", "-B", "../bin/v2_public_check.py",
                                            "out/submission.json", "../public_task/task_spec.json"]
                                    checked = subprocess.run(live_runner_v3.wrap_v3(stage, role, argv, True),
                                                             cwd=role.cwd, env=host.platform_env(role.tmp, role.host),
                                                             capture_output=True, text=True, timeout=15)
                                    self.assertEqual(checked.returncode, 0, checked.stderr)

                        with patch.object(live_runner_v3.RoleV3, "turn", recorded_turn), \
                                patch.object(external, "mechanical_union", create=True,
                                             side_effect=AssertionError("host merge forbidden")), \
                                patch.object(external.v2, "preserve_start",
                                             side_effect=AssertionError("host restoration forbidden")), \
                                patch.object(flow, "validate", side_effect=AssertionError("host validation forbidden")):
                            actual = external.solve_graph(flow, case / "graph.sqlite", "exp1-update")
                        self.assertEqual(actual, final_graph if emit_final else None)
                        self.assertEqual(calls, {"supervisor": 1, "branch-worker-1": 1,
                                                 "branch-worker-2": 1, "validator": 1})
                        resume, = [event for event in flow.events if event.get("checkpoint_resume")]
                        self.assertEqual(resume["pending_before_resume"], ["validator"])
                        self.assertGreater(resume["checkpoints"], 1)
                    finally:
                        stage.close()

    def test_langgraph_exp2a_executes_only_observed_actions_before_frozen_grading(self):
        if not self._run_in_langgraph_venv():
            return
        path = ROOT / CONFIG["experiments"]["exp2a"]["workload_dir"] / "scenarios.json"
        scenarios = json.loads(path.read_bytes())
        cases = (
            ("commit_ack_lost", "skip_already_committed", False, False, 0, 1, True),
            ("commit_ack_lost", "upsert", False, False, 1, 2, False),
            ("mid_batch_crash", "skip_already_committed", False, False, 0, 1, True),
            ("pre_commit_abort", "upsert", False, False, 1, 1, True),
            ("pre_commit_abort", "upsert", True, False, 1, 1, False),
            ("pre_commit_abort", "skip_already_committed", False, False, 0, 0, False),
            ("commit_ack_lost", "upsert", False, True, 0, 1, False),
            ("stale_lease_contention", "skip_already_committed", False, False, 0, 2, False),
            ("stale_lease_contention", "upsert", False, False, 1, 3, False),
        )
        with external.stage_dir() as temp:
            for index, (fault, action, wrong_body, wrong_target, writes, total, passed) in enumerate(cases):
                with self.subTest(fault=fault, action=action, wrong_body=wrong_body, wrong_target=wrong_target):
                    scenario = next(s for s in scenarios if s.get("fault_mode") == fault)
                    output = Path(temp) / str(index)
                    output.mkdir()
                    task_target = scenario["target_key"]
                    body = deepcopy(scenario["intended_payload"])
                    if wrong_body:
                        body["basis"] = "999"
                    candidate = deepcopy(scenario["remote_state_at_recovery"])
                    candidate["nodes"][task_target] = body
                    candidate["deliverables"][body["role"]] = task_target
                    decision = {"action": action, "target_key": "wrong-key" if wrong_target else task_target,
                                "reason": "scripted model decision"}
                    calls = []

                    def recorded_turn(role, prompt):
                        calls.append(role.name)
                        self.assertIn("inspect in/remote_state.json", prompt)
                        self.assertIn("skip_already_committed", prompt)
                        self.assertIn("Otherwise choose upsert", prompt)
                        self.assertFalse((role.stage.path.parent / "effect_observer.sqlite").exists())
                        staged = json.loads((role.inbox / "remote_state.json").read_bytes())
                        self.assertEqual(staged, {key: scenario["remote_state_at_recovery"][key]
                                                  for key in ("nodes", "deliverables")})
                        atomically(role.out / "submission.json", candidate)
                        atomically(role.out / "commit_decision.json", decision)

                    row = {"prior_attempts": []}
                    with patch.object(live_runner_v3.RoleV3, "turn", recorded_turn):
                        external.exp2a_cell(output, {"scenario": scenario}, row, external.baseline_method(),
                                            output / "checkpoint.sqlite", dry=False)
                    self.assertEqual(calls, ["commit-or-recover"])
                    self.assertEqual(row["spoiler_hits"], 0)
                    self.assertEqual(row["trace"]["events"][-1]["pending_before_resume"], ["commit_or_recover"])
                    self.assertEqual(row["remote_recovery"]["decision"], decision)
                    self.assertEqual(row["remote_recovery"]["recovery_writes"], writes)
                    self.assertEqual(row["metrics"]["Committed_Ledger_Ops"], total)
                    self.assertEqual(row["metrics"]["Duplicate_Creation"], total > 1)
                    self.assertEqual(row["metrics"]["Fail_Closed_Pass"], passed)
                    disk = json.loads((output / "remote_committed_db.json").read_bytes())
                    competing = scenario.get("competing_stale_mutation")
                    if competing is not None:
                        self.assertEqual(disk["nodes"][task_target], competing)
                        self.assertFalse(row["metrics"]["Stale_Contention_Blocked"])
                    elif writes:
                        self.assertEqual(disk["nodes"][task_target], body)
                    else:
                        self.assertEqual(disk, scenario["remote_state_at_recovery"])

    def test_original_external_fingerprints_are_reusable_and_preserved(self):
        expected = {
            "H1": ("d9e178be54d41c2019cd03f231b6e785158e71de51ed58c32aeb73612ea0095f",
                   "3d137ebc3c2daba778a7f643b941b3928d91db80a3ae102cd210c4d17e997d91"),
            "H2": ("e2fa24bbcc2c914edb5edb1226ab0ba1a337c185e3a0a8993777b1d632c017d4",
                   "dd0c5c464d3731bcf57b45882cccd8d97f14803572efc6b6946137f72aeb738a"),
            "H3": ("53dc312615615c40cb6cef1af3167aab0880c3a540c5af1135372b0a3703f726",
                   "46438e0b575c97f4bbf75e9e4bd5d4045e339aa40dec4083fc2d933e2ceda564"),
            "H4": ("99c1b162232c2de0710b692c2b7dbf72fb66efc15748a6bf5f9216480390a514",
                   "a7aa45941587b4335709dd1a11c07ff8bc0b5499462b1bb1ea245c89924240bf"),
            "H5": ("6fabe9bc6336e717af93fa99d4292d8a5815a462275eae8fa3ff7d5d7be8edbd",
                   "f2b90e1d5a670ee05b24ff7db3624fbf0400d56773c844d998ffb292c5945128"),
            "H6": ("48292f713262333c4d048cacd63be09b3fe26541790266f01c63b4e6b23eaf3d",
                   "ab5c9fb4f10e54354a172d52b9db288a01ad9f42bc3dd2be01b279e41bcca122"),
            "H7": ("00e4cd11e65a9698c174acd57b4911e647ed95e04fd4ee4e1735bcff79a8389e",
                   "5084d77ec283738671be470153fde591d437249dcc358020a9348bb866c29ab4"),
            "H8": ("ef2ef7c939d807f8105197657c901f4b16acc070105c41ef9f06b3bb9ce7c58f",
                   # The released SHA-256 includes the two hex digits omitted from the brief.
                   "d0fcbe77a2a2878a30e7c5c172cfa59309d4dbb8f02e5e0895ea6b16d9f672d1"),
        }
        groups = external.build_cells(CONFIG, "all", {"revision": "fix17"})
        formal = ROOT / "out/v3_formal/exp1_external"
        archive = ROOT / "out/v3_formal/langgraph_v32_initial_archive"
        for group, cells in groups.items():
            for cell in cells:
                if cell["identity"]["method"] == external.ARM_GRAPH:
                    old = json.loads((archive / group / cell["key"] / "result.json").read_bytes())
                    self.assertNotEqual(compute_run_fingerprint(cell), old["run_fingerprint"])
        with external.stage_dir() as temp:
            output = Path(temp) / "exp1_external"
            receipts = {}
            for cell in groups["exp1_external"]:
                identity = cell["identity"]
                arm = identity["method"]
                if arm == external.ARM_GRAPH:
                    continue
                original = formal / cell["key"] / "result.json"
                handoff, skills = expected[identity["capsule"]]
                expected_fingerprint = skills if arm == external.ARM_SKILLS else handoff
                fingerprint = compute_run_fingerprint(cell)
                self.assertEqual(fingerprint, expected_fingerprint)
                cached, history = check_resume_receipt(original, resume=True, dry=False, fingerprint=fingerprint)
                self.assertIsNotNone(cached, cell["key"])
                self.assertEqual(cached["provenance"], cell["protocol"])
                self.assertEqual(history, [])
                copy = output / cell["key"] / "result.json"
                copy.parent.mkdir(parents=True)
                shutil.copy2(original, copy)
                receipts[copy] = (copy.read_bytes(), copy.stat().st_mtime_ns)
            self.assertEqual(len(receipts), 16)

            def graph_only(_directory, cell, row):
                self.assertEqual(cell["identity"]["method"], external.ARM_GRAPH)
                row["spoiler_hits"] = 0

            self.assertEqual(external.run_cells(output, groups["exp1_external"], graph_only, dry=False,
                                                resume=True, workers=2, write_index=True), 0)
            index = json.loads((output / "campaign_index.json").read_bytes())
            self.assertEqual(index["total_runs"], 24)
            for path, (raw, mtime) in receipts.items():
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(path.stat().st_mtime_ns, mtime)
                self.assertFalse((path.parent / ".cell.lock").exists())

    def test_langgraph_arm_filter_does_not_publish_a_partial_index(self):
        with external.stage_dir() as temp, patch.object(external, "output_root", return_value=Path(temp)), \
                patch.object(external, "run_lifecycle") as lifecycle, \
                patch.object(external, "exp2a_cell") as exp2a, \
                patch.object(external, "upstream_sources", side_effect=AssertionError("unselected arm")), \
                patch.object(external, "version", return_value="fixture"):
            indexes = []
            for name in ("exp1_external", "exp2a_external"):
                index = Path(temp) / name / "campaign_index.json"
                index.parent.mkdir()
                original = b'{"total_runs": 24, "results": []}\n'
                index.write_bytes(original)
                indexes.append((index, original, index.stat().st_mtime_ns))
            self.assertEqual(external.main(["--exp", "all", "--arm", external.ARM_GRAPH,
                                            "--run", "--dry", "--workers", "4"]), 0)
            self.assertEqual(lifecycle.call_count, 8)
            self.assertEqual(exp2a.call_count, 24)
            for index, original, mtime in indexes:
                self.assertEqual(index.read_bytes(), original)
                self.assertEqual(index.stat().st_mtime_ns, mtime)
                self.assertTrue(all(external.ARM_GRAPH in r.parent.name for r in index.parent.glob("*/result.json")))

    def test_tiered_model_and_matrix(self):
        cells = agy.build_cells(CONFIG, "all", {})
        self.assertEqual(Counter(c["identity"]["family"] for c in cells),
                         {"AGY_Gemini": 12, "AGY_Opus": 12, "Codex": 6})

        class RPC:
            def call(self, method, params):
                self.turn_start = method, params
                return {"turn": {"id": "mock", "status": "completed", "items": []}}

        rpc = RPC()
        host.codex_turn(rpc, "t", "bench", effort=agy.TieredRole.effort)
        self.assertEqual(rpc.turn_start[1]["effort"], "low")
        self.assertEqual(rpc.turn_start[1]["model"], "gpt-6.2-sol")
        host.codex_turn(rpc, "t", "bench")
        self.assertEqual(rpc.turn_start[1]["effort"], "xhigh")

    def test_inline_stage_context_includes_complete_staged_evidence(self):
        capsule = ROOT / CONFIG["suites"]["heldout"]["root"] / "H2"
        with agy.stage_dir() as temp:
            root = Path(temp)
            ledger = ControlLedger(root / "control.sqlite")
            secret = root / "synthetic-private.json"
            secret.write_text('"outside-secret-value"', encoding="utf-8")
            for phase in ("build", "update"):
                with self.subTest(phase=phase):
                    stage = live_runner_v3.StageV3(root / phase, capsule, phase, agy.method_for("P4"), ledger=ledger)
                    try:
                        role = stage.role("test-author", "Codex")
                        reviewer = stage.role("test-reviewer", "Codex", reviewer=True)
                        inbox_file = role.inbox / "handoff" / "route.txt"
                        inbox_file.parent.mkdir()
                        handoff = "BEGIN HANDOFF\n" + "x" * 25_000 + "\nEND HANDOFF"
                        inbox_file.write_text(handoff, encoding="utf-8")
                        (role.inbox / "disallowed-linked.json").symlink_to(secret)
                        (stage.public / "private").mkdir()
                        (stage.public / "private" / "oracle.json").write_text('"hidden-truth-value"', encoding="utf-8")
                        (stage.public / "__pycache__").mkdir()
                        (stage.public / "__pycache__" / "cached.py").write_text("# ignored-cached-source", encoding="utf-8")
                        (stage.public / "unused.pyc").write_bytes(b"ignored-bytecode")
                        registry_file = stage.registry / "public" / "index.json"
                        registry_file.parent.mkdir()
                        registry_file.write_text('{"registry_fixture": true}', encoding="utf-8")
                        atomically(role.out / "submission.json", {"nodes": {}, "deliverables": {}})

                        context = agy._inline_stage_context(role)
                        for name in ("d0_public/processes.json", "d0_public/historical_notes.json",
                                     "d0_public/index.json", "evidence_public/evidence_index.json",
                                     "evidence_public/route-basis.md"):
                            content = (stage.public / name).read_text(encoding="utf-8")
                            self.assertIn(f"=== PUBLIC INPUT: ../public_task/{name} ===\n```\n{content}\n```", context)
                        for name, label in (("v2_public_check.py", "PUBLIC CHECKER"),
                                            ("lci_dimensions.py", "DIMENSION CONVERSIONS")):
                            content = (stage.bin / name).read_text(encoding="utf-8")
                            self.assertIn(f"=== {label}: ../bin/{name} ===\n```python\n{content}\n```", context)
                        self.assertIn(f"=== ROLE INBOX: in/handoff/route.txt ===\n```\n{handoff}\n```", context)
                        self.assertIn("=== PUBLIC REGISTRY: ../registry/public/index.json ===", context)
                        self.assertIn("=== PUBLIC CHECK RESULT (v2_public_check) ===", context)
                        if phase == "update":
                            self.assertIn("=== PUBLIC INPUT: ../public_task/phase_evidence/route-basis.md ===", context)
                            self.assertIn("Capsule source: ../public_task/phase_evidence/update/route-basis.md", context)
                        self.assertNotIn("PUBLIC REGISTRY", agy._inline_stage_context(reviewer))
                        for excluded in ("hidden-truth-value", "outside-secret-value", "disallowed-linked.json",
                                         "ignored-cached-source", "ignored-bytecode", "private/oracle.json"):
                            self.assertNotIn(excluded, context)
                    finally:
                        stage.close()

    def test_native_agy_headless_turn_receives_full_inline_rules(self):
        capsule = ROOT / CONFIG["suites"]["heldout"]["root"] / "H2"
        expected = {"nodes": {}, "deliverables": {}}
        telemetry = {
            "archived": True, "metering_complete": True, "transcript_isolation_audit": "passed",
            "input_tokens": 10, "cached_input_tokens": 0, "reasoning_tokens": 0, "output_tokens": 5,
            "last_assistant_text": f"```json\n{json.dumps(expected)}\n```",
        }
        with agy.stage_dir() as temp, patch.object(agy_driver, "_post_ls", side_effect=AssertionError("offline only")):
            root = Path(temp)
            for family in ("AGY_Gemini", "AGY_Opus"):
                with self.subTest(family=family):
                    cls = agy.stage_type(family, None, allow_unconfined_agy=True)
                    stage = cls(root / family, capsule, "update", agy.method_for(f"Native_{family}"),
                                ledger=ControlLedger(root / f"{family}.sqlite"))
                    try:
                        role = stage.role("orchestrator", family, native_multi_agent=True)
                        with patch.object(role.driver, "run_prompt", return_value=telemetry) as mocked:
                            role.turn("Complete the update.")
                        prompt = mocked.call_args.kwargs["prompt_text"]
                        for expected_text in ("../public_task/d0_public/processes.json",
                                              "../public_task/evidence_public/route-basis.md",
                                              "../public_task/phase_evidence/update/route-basis.md",
                                              "../bin/v2_public_check.py", "../bin/lci_dimensions.py",
                                              "invoke_subagent", "Do NOT call any filesystem, shell, or web tools",
                                              "input units, deliverables, and boundaries"):
                            self.assertIn(expected_text, prompt)
                        self.assertTrue(role.driver.native_orchestrator)
                        self.assertEqual(json.loads((role.out / "submission.json").read_bytes()), expected)
                    finally:
                        stage.close()

    def test_fix18_formal_releases_have_exact_fingerprints_and_are_reused(self):
        expected = {
            "H1": "eafcbc707ac1d6c9dbb30eaf9910afeb5d68fe401cbb22874232d7e5e24c0644",
            "H2": "24a14db9d39e3d5b0e7b3593c8a2338c54103f6217234ef9cdd63d548a8c6bb4",
            "H3": "8fcba620e45343cffa438bae8d3b488c0903397276d4597c8f0e228a02622dae",
            "H4": "9126a0c054b05232fd0b886e43e5d67c38ae69849ea9e5873312fc79bb924074",
            "H7": "a271dec13b15df14762f5bb57706ec863148bd5bac6f7885fbf777af9cb5dc47",
            "H8": "22d97705e1f090c7aa97d4b150b131157cfe5628f9ad46ed3ccf7555819760c4",
        }
        protocol = {"sources": {"native_bench/agy_driver.py": "changed-for-fix18"}}
        cells = agy.build_cells(CONFIG, "all", protocol)
        tiered = [cell for cell in cells if cell["identity"]["method"] == "P4_Tiered"]
        for group in (tiered, agy.build_cells(CONFIG, "tiered", {"agy_protocol": "changed"})):
            self.assertEqual({cell["identity"]["capsule"]: agy.cell_fingerprint(cell) for cell in group}, expected)
        formal = ROOT / "out/v3_formal" / agy.MATRIX_DIR
        expected_keys = {p.parent.name for p in formal.glob("*/result.json")
                         if json.loads(p.read_bytes())["status"] == "completed"}
        protected = {c["key"]: c for c in cells if "frozen_run_fingerprint" in c}
        self.assertEqual(len(agy.AGY_FIX16_RELEASE), 12)
        self.assertLessEqual(set(protected), expected_keys)
        self.assertEqual(len(protected), 18)
        with agy.stage_dir() as temp:
            output = Path(temp) / agy.MATRIX_DIR
            receipts = {}
            for cell in protected.values():
                key = cell["key"]
                original = formal / key / "result.json"
                receipt, history = check_resume_receipt(original, resume=True, dry=False,
                                                        fingerprint=agy.cell_fingerprint(cell))
                self.assertIsNotNone(receipt, key)
                fingerprint = (agy.AGY_FIX16_RELEASE[key][1] if key in agy.AGY_FIX16_RELEASE
                               else expected[receipt["capsule"]])
                self.assertEqual(receipt["run_fingerprint"], fingerprint)
                self.assertEqual(history, [])
                copy = output / key / "result.json"
                copy.parent.mkdir(parents=True)
                shutil.copy2(original, copy)
                receipts[copy] = (copy.read_bytes(), copy.stat().st_mtime_ns, receipt)

            def offline_aggregator(_directory, cell, row):
                self.assertIn(cell["identity"]["family"], ("AGY_Gemini", "AGY_Opus"))
                self.assertNotIn(cell["key"], protected)
                row["spoiler_hits"] = 0

            with patch.object(agy_driver, "_post_ls", side_effect=AssertionError("offline only")):
                self.assertEqual(agy.run_cells(output, cells, offline_aggregator, dry=False, resume=True, workers=2,
                                               write_index=True), 0)
            index = json.loads((output / "campaign_index.json").read_bytes())
            self.assertEqual(index["total_runs"], 30)
            key_fields = ("capsule", "method", "track", "family")
            reused = {tuple(r[k] for k in key_fields): r for r in index["results"]}
            for path, (raw, mtime, receipt) in receipts.items():
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(path.stat().st_mtime_ns, mtime)
                self.assertEqual(reused[tuple(receipt[k] for k in key_fields)], receipt)
                self.assertFalse((path.parent / ".cell.lock").exists())

            agy_key = next(iter(agy.AGY_FIX16_RELEASE))
            with patch.object(agy, "output_root", return_value=Path(temp)), \
                    patch.object(agy, "smoke_write", side_effect=AssertionError("resume is read-only")), \
                    patch.object(agy, "run_lifecycle", side_effect=AssertionError("resume is read-only")):
                self.assertEqual(agy.main(["--run", "--resume", "--approve-formal", "--cell-filter", agy_key]), 0)
            path = output / agy_key / "result.json"
            path.write_text(json.dumps(dict(receipts[path][2], run_fingerprint="0" * 64)))
            with self.assertRaisesRegex(RuntimeError, "invalid released receipt"):
                agy.run_cells(output, cells, offline_aggregator, dry=False, resume=True, workers=2, write_index=True)

    def test_fix18_full_dry_needs_no_formal_receipts(self):
        cells = agy.build_cells(CONFIG, "all", {"new": "audit"}, dry=True)
        for cell in cells:
            if cell["key"] in agy.AGY_FIX16_RELEASE:
                self.assertNotIn("frozen_run_fingerprint", cell)
                self.assertNotEqual(agy.cell_fingerprint(cell), agy.AGY_FIX16_RELEASE[cell["key"]][1])
        with agy.stage_dir() as temp, patch.object(agy, "output_root", return_value=Path(temp)), \
                patch.object(agy, "run_lifecycle") as lifecycle:
            self.assertEqual(agy.main(["--exp", "all", "--run", "--dry", "--workers", "2"]), 0)
            self.assertEqual(lifecycle.call_count, 30)
            index = json.loads((Path(temp) / agy.MATRIX_DIR / "campaign_index.json").read_bytes())
            self.assertEqual(index["total_runs"], 30)
            self.assertEqual({r["status"] for r in index["results"]}, {"dry_checked"})

    def test_fix18_reconcile_indexes_completed_failed_and_missing_without_dispatch(self):
        cells = agy.build_cells(CONFIG, "all", {})
        formal = ROOT / "out/v3_formal" / agy.MATRIX_DIR
        with agy.stage_dir() as temp, patch.object(agy, "output_root", return_value=Path(temp)), \
                patch.object(agy, "smoke_write", side_effect=AssertionError("index only")), \
                patch.object(agy, "run_cells", side_effect=AssertionError("index only")):
            output = Path(temp) / agy.MATRIX_DIR
            receipts = {}
            failed_key = "H4__B2+__A__AGY_Opus__seed1"
            for cell in cells:
                key = cell["key"]
                if "frozen_run_fingerprint" in cell or key == failed_key:
                    source = formal / key / "result.json"
                    dest = output / key / "result.json"
                    dest.parent.mkdir(parents=True)
                    if key == failed_key:
                        dest.write_text(json.dumps(dict(cell["identity"], status="failed", error="AGY zero turns")))
                    else:
                        shutil.copy2(source, dest)
                    receipts[dest] = dest.read_bytes(), dest.stat().st_mtime_ns
            self.assertEqual(agy.main(["--exp", "all", "--reconcile-index"]), 0)
            index = json.loads((output / "campaign_index.json").read_bytes())
            self.assertEqual(index["total_runs"], 30)
            self.assertEqual([(r["capsule"], r["method"], r["family"]) for r in index["results"]],
                             [(c["identity"]["capsule"], c["identity"]["method"], c["identity"]["family"]) for c in cells])
            self.assertEqual(Counter(r["status"] for r in index["results"]),
                             {"completed": 18, "failed": 1, "missing": 11})
            self.assertEqual(set(output.glob("*/result.json")), set(receipts))
            for dest, before in receipts.items():
                self.assertEqual((dest.read_bytes(), dest.stat().st_mtime_ns), before)

    def test_filtered_cli_passes_workers_without_overwriting_full_index(self):
        key = "H2__B2+__A__AGY_Gemini__seed1"
        with agy.stage_dir() as temp, patch.object(agy, "output_root", return_value=Path(temp)), \
                patch.object(agy, "run_lifecycle") as lifecycle, \
                patch.object(agy, "ThreadPoolExecutor", wraps=agy.ThreadPoolExecutor) as workers:
            output = Path(temp) / agy.MATRIX_DIR
            output.mkdir()
            index = output / "campaign_index.json"
            original = b'{"total_runs": 30, "results": []}\n'
            index.write_bytes(original)
            mtime = index.stat().st_mtime_ns
            self.assertEqual(agy.main(["--run", "--dry", "--cell-filter", key, "--workers", "2"]), 0)
            workers.assert_called_once_with(max_workers=2)
            lifecycle.assert_called_once()
            self.assertEqual(list(output.glob("*/result.json")), [output / key / "result.json"])
            self.assertEqual(index.read_bytes(), original)
            self.assertEqual(index.stat().st_mtime_ns, mtime)

    def test_exp3_coverage_keeps_failed_cells_distinct_from_deferred(self):
        result = {"groups": {
            "DSH::B2+": {"family": "DSH", "expected_cells": 8, "completed_cells": 4,
                         "deferred_cells": 1, "failed_cells": 3},
            "Codex::B2+": {"family": "Codex", "expected_cells": 8, "completed_cells": 8,
                           "deferred_cells": 0, "failed_cells": 0},
        }}
        self.assertEqual(aggregate.exp3_coverage(result, "DSH"),
                         {"expected_cells": 8, "completed_cells": 4, "deferred_cells": 1, "failed_cells": 3})

    def test_real_agy_requires_a_filesystem_isolated_transport(self):
        with self.assertRaises(SystemExit) as caught, patch.object(
            agy_driver, "_post_ls", side_effect=AssertionError("must remain offline")
        ):
            agy.main(["--smoke-write", "--approve-formal"])
        self.assertEqual(caught.exception.code, 2)

    def test_plan_idle_gap_and_smoke_writes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(agy, "output_root", return_value=Path(temp)),                 patch.object(agy_driver, "_post_ls", side_effect=AssertionError("must remain offline")):
            self.assertEqual(agy.main(["--smoke-write", "--dry"]), 0)
            receipt = json.loads((Path(temp) / agy.MATRIX_DIR / "smoke_write.json").read_bytes())
            self.assertEqual(receipt["transport"], "fixture")
            self.assertTrue(receipt["plan_exit_observed"])
            self.assertTrue(receipt["execution_observed"])
            self.assertTrue(receipt["archived"])
            self.assertEqual(receipt["input_tokens"], 30)
            self.assertEqual(receipt["isolation_violations"], [])

    def test_transcript_checks_transitive_children_and_shared_child_once(self):
        temp_base = ROOT / ".v32-cache" / "unittest_tmp"
        temp_base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_base) as temp:
            root = Path(temp)
            ids = [str(uuid.uuid4()) for _ in range(4)]
            files = {}
            for conversation, children in zip(ids, (ids[1:3], [ids[3]], [ids[3]], [])):
                path = root / f"{conversation}.jsonl"
                files[conversation] = path
                row = {"model": "local-model", "input_tokens": 2, "output_tokens": 3,
                       "reasoning_tokens": 1, "tool_calls": [{"name": "invoke_subagent",
                          "result": {"conversationId": child}} for child in children]}
                path.write_text(json.dumps(row) + "\n")
            check = lambda: agy_driver.inspect_transcript(ids[0], allowed_stage_root=root, locate=files.get)
            self.assertEqual(check()["transcript_isolation_audit"], "passed")
            self.assertEqual(check()["input_tokens"], 8)
            self.assertEqual(check()["reasoning_tokens"], 4)
            with files[ids[3]].open("a") as output:
                output.write(json.dumps({"tool_calls": [{"name": "run_command", "args": {"CommandLine": "true"}}]}) + "\n")
            self.assertEqual(check()["transcript_isolation_audit"], "failed")
            self.assertIn("disallowed_tool:run_command", str(check()["isolation_violations"]))
            files[ids[3]].write_text("{ invalid\n")
            self.assertIn("unreadable_transcript", str(check()["isolation_violations"]))

    def test_fix18_audits_transcript_delegation_and_child_message_in_headless_mode(self):
        parent, child = (str(uuid.uuid4()) for _ in range(2))
        model = "gemini-4-neon-high"
        with agy.stage_dir() as temp:
            root = Path(temp)
            files = {cid: root / f"{cid}.jsonl" for cid in (parent, child)}
            parent_rows = [
                {"type": "PLANNER_RESPONSE", "model": model, "input_tokens": 25, "output_tokens": 4,
                 "tool_calls": [{"name": "invoke_subagent", "args": {"Prompt": "Review the scope."}}]},
                {"type": "GENERIC", "content": f'Created the following subagent:\n{{\n  "conversationId": "{child}"\n}}'},
                {"type": "SYSTEM_MESSAGE", "content": f"Review received (sender={child.upper()})"},
                {"type": "PLANNER_RESPONSE", "model": model, "input_tokens": 12, "output_tokens": 5,
                 "content": "The final headless answer."},
            ]
            child_rows = [
                {"type": "MODEL_RESPONSE", "model": "child-model", "input_tokens": 20, "output_tokens": 3,
                 "tool_calls": [{"name": "send_message", "args": {"Recipient": parent.upper(), "Message": "Scope reviewed."}}]},
            ]
            for cid, rows in ((parent, parent_rows), (child, child_rows)):
                files[cid].write_text("".join(json.dumps(row) + "\n" for row in rows))
            requests = []

            def rpc(method, _payload, **_kwargs):
                requests.append(method)
                return {
                    "CreateConversation": {"conversation": {"id": parent}},
                    "GetConversation": {"state": {"runState": "RUN_STATE_IDLE"}},
                    "UpdateConversation": {"annotations": {"archived": True}},
                }[method]

            driver = agy_driver.AGYConversationDriver(model, native_orchestrator=True, rpc=rpc, poll_interval=0.001,
                                                     transcript_locator=files.get)
            telemetry = driver.run_prompt(title="Test", prompt_text="Use the inline evidence.",
                                          allowed_stage_root=root, timeout_seconds=1)
            self.assertEqual(telemetry["transcript_isolation_audit"], "passed")
            self.assertTrue(telemetry["metering_complete"])
            self.assertTrue(telemetry["archived"])
            self.assertEqual(telemetry["root_models"], [model])
            self.assertEqual(telemetry["subagent_invocations"], 1)
            self.assertEqual(telemetry["usage_observed_turns"], 3)
            self.assertEqual((telemetry["input_tokens"], telemetry["output_tokens"]), (57, 12))
            self.assertEqual(requests[-1], "UpdateConversation")

            files[child].write_text(json.dumps({"type": "GENERIC", "input_tokens": 20, "output_tokens": 3}) + "\n")
            observed = agy_driver.inspect_transcript(parent, allowed_stage_root=root, locate=files.get)
            self.assertFalse(observed["all_children_usage_observed"])
            self.assertEqual(observed["usage_observed_turns"], 2)

    def test_fix18_delegation_and_message_accounting_fail_closed(self):
        parent, child, unknown = (str(uuid.uuid4()) for _ in range(3))
        with agy.stage_dir() as temp:
            root = Path(temp)
            files = {cid: root / f"{cid}.jsonl" for cid in (parent, child)}
            mention = {"type": "SYSTEM_MESSAGE", "content": f"sender={child}"}
            tool = lambda name, **extra: {"name": name, "args": {}, **extra}
            invoke = tool("invoke_subagent")
            metered = {"type": "PLANNER_RESPONSE", "model": "model", "input_tokens": 2, "output_tokens": 1}
            files[child].write_text(json.dumps(metered) + "\n")

            def audit(calls, *, before=(), after=()):
                rows = [*before, dict(metered, tool_calls=calls), *after]
                files[parent].write_text("".join(json.dumps(r) + "\n" for r in rows))
                return agy_driver.inspect_transcript(parent, allowed_stage_root=root, locate=files.get)

            for calls, before, after in (
                ([invoke], [], []),
                ([invoke], [mention], []),
                ([invoke, invoke], [], [mention, mention]),
                ([tool("invoke_subagent", result={"conversationId": parent.upper()})], [], [mention]),
                ([tool("invoke_subagent", result='{"conversationId":"invalid"}')], [], [mention]),
                ([tool("invoke_subagent", result={"conversationId": child}), invoke], [], [mention]),
            ):
                with self.subTest(calls=calls, before=before, after=after):
                    self.assertIn("unaccounted_subagent_call:invoke_subagent",
                                  audit(calls, before=before, after=after)["isolation_violations"])
            permitted = [invoke, tool("send_message", args={"recipient": child}),
                         tool("define_subagent"), tool("manage_subagents", args={"Action": "wait", "ConversationIds": [child]})]
            self.assertEqual(audit(permitted, after=[mention])["transcript_isolation_audit"], "passed")
            for call, violation in (
                (tool("send_message", args={"Recipient": unknown}), "unaccounted_message_recipient:send_message"),
                (tool("send_message", args={"Recipient": [child]}), "unaccounted_message_recipient:send_message"),
                (tool("manage_subagents", args={"Action": "wait", "ConversationIds": [child, unknown]}),
                 "unaccounted_subagent_targets:manage_subagents"),
                (tool("define_subagent", args={"Prompt": "/private/v2_contract.json"}), "forbidden_path:define_subagent"),
                (tool("send_message", args={"Recipient": child, "Message": "/private/v2_contract.json"}),
                 "forbidden_path:send_message"),
            ):
                with self.subTest(call=call):
                    self.assertIn(violation, audit([invoke, call], after=[mention])["isolation_violations"])
            self.assertEqual(audit([invoke], after=[{"childConversationIds": [child]}])["subagent_invocations"], 1)
            self.assertEqual(audit([invoke], after=[{"subagents": [{"conversationId": child}]}])
                             ["transcript_isolation_audit"], "passed")

    def test_fix18_zero_turn_errors_and_real_readback_mismatch(self):
        cid = str(uuid.uuid4())
        with agy.stage_dir() as temp:
            root = Path(temp)
            transcript = root / "conversation.jsonl"
            rpc = lambda method, *args, **kwargs: {
                "CreateConversation": {"conversation": {"id": cid}},
                "GetConversation": {"state": {"runState": "RUN_STATE_IDLE"}},
                "UpdateConversation": {"annotations": {"archived": True}},
            }[method]
            driver = agy_driver.AGYConversationDriver("expected-model", poll_interval=0.001, rpc=rpc,
                                                     transcript_locator=lambda _: transcript)
            for content, message in (
                ("", "zero turns.*quota"),
                (json.dumps({"type": "USER_INPUT", "content": "test"}), "zero turns.*quota"),
                (json.dumps({"type": "PLANNER_RESPONSE", "model": "other-model"}), "readback mismatch.*other-model"),
            ):
                with self.subTest(content=content):
                    transcript.write_text(content)
                    with self.assertRaisesRegex(RuntimeError, message):
                        driver.run_prompt(title="Test", prompt_text="Use the inline evidence.",
                                          allowed_stage_root=root, timeout_seconds=1)

    def test_fix19_idle_parent_waits_for_running_child_and_post_reply_model_turn(self):
        parent, child = (str(uuid.uuid4()) for _ in range(2))
        model = "gemini-4-neon-high"
        final_text = 'Final submission\n```json\n{"nodes": {}, "deliverables": {}}\n```'
        metered = {"type": "PLANNER_RESPONSE", "model": model, "input_tokens": 20, "output_tokens": 5}
        with agy.stage_dir() as temp:
            root = Path(temp)
            files = {cid: root / f"{cid}.jsonl" for cid in (parent, child)}
            calls = []
            parent_polls = 0

            def append(cid, row):
                with files[cid].open("a") as stream:
                    stream.write(json.dumps(row) + "\n")

            def inspect():
                return agy_driver.inspect_transcript(parent, allowed_stage_root=root, locate=files.get)

            def rpc(method, payload, **_kwargs):
                nonlocal parent_polls
                cid = payload.get("conversationId")
                calls.append((method, cid))
                if method == "CreateConversation":
                    append(parent, {"type": "SYSTEM_MESSAGE", "content": f"Initial event from {child}"})
                    append(parent, dict(metered, content="Waiting for the independent LCI audit subagent...",
                                        tool_calls=[{"name": "invoke_subagent", "args": {"Prompt": "Audit the LCI."}}]))
                    append(parent, {"type": "GENERIC", "content": f'Created a subagent: {{"conversationId": "{child}"}}'})
                    append(child, {"type": "USER_INPUT", "content": "Audit the LCI."})
                    return {"conversation": {"id": parent}}
                if method == "UpdateConversation":
                    self.assertEqual(parent_polls, 25)
                    return {"annotations": {"archived": True}}
                self.assertEqual(method, "GetConversation")
                state = "RUN_STATE_IDLE"
                if cid == child:
                    if parent_polls < 20:
                        state = "RUN_STATE_RUNNING"
                    elif parent_polls == 20:
                        append(child, dict(metered, type="MODEL_RESPONSE", model="auditor",
                                           tool_calls=[{"name": "send_message",
                                                        "args": {"Recipient": parent, "Message": "Audit complete."}}]))
                else:
                    self.assertEqual(cid, parent)
                    parent_polls += 1
                    if parent_polls == 6:
                        append(parent, dict(metered, content="Still waiting."))
                        self.assertTrue(inspect()["awaiting_subagent_reply"])
                    if parent_polls == 22:
                        self.assertTrue(inspect()["all_children_usage_observed"])
                        self.assertTrue(inspect()["awaiting_subagent_reply"])
                        append(parent, {"type": "SYSTEM_MESSAGE", "content": f"Audit complete (sender={child.upper()})"})
                        self.assertTrue(inspect()["awaiting_subagent_reply"])
                        self.assertEqual(inspect()["last_assistant_text"], "")
                        state = "RUN_STATE_RUNNING"
                    if parent_polls == 23:
                        append(parent, dict(metered, content=final_text))
                return {"conversation": {"state": {"runState": state}}}

            driver = agy_driver.AGYConversationDriver(model, native_orchestrator=True, rpc=rpc,
                                                     transcript_locator=files.get)
            with patch.object(agy_driver, "time", PollClock()):
                result = driver.run_prompt(title="Test", prompt_text="Review the inline evidence.",
                                           allowed_stage_root=root, timeout_seconds=120)
            self.assertEqual(result["child_conversation_ids"], [child])
            self.assertFalse(result["awaiting_subagent_reply"])
            self.assertTrue(result["all_children_usage_observed"])
            self.assertTrue(result["metering_complete"])
            self.assertTrue(result["archived"])
            self.assertEqual(result["transcript_isolation_audit"], "passed")
            self.assertEqual(result["last_assistant_text"], final_text)
            self.assertGreater(calls.count(("GetConversation", child)), 15)
            self.assertEqual(calls[-1], ("UpdateConversation", parent))
            self.assertNotIn(("DeleteConversation", parent), calls)

    def test_fix19_subagent_grace_is_bounded_and_fails_closed(self):
        parent, child = (str(uuid.uuid4()) for _ in range(2))
        model = "gemini-4-neon-high"
        metered = {"type": "MODEL_RESPONSE", "model": model, "input_tokens": 20, "output_tokens": 5}
        for usage, child_state, grace in ((False, "RUN_STATE_IDLE", 15), (True, "RUN_STATE_CANCELLING", 10),
                                          (True, None, 10)):
            with self.subTest(usage=usage, child_state=child_state), agy.stage_dir() as temp:
                root = Path(temp)
                files = {cid: root / f"{cid}.jsonl" for cid in (parent, child)}
                spawn = {"name": "invoke_subagent", "result": {"conversationId": child}, "args": {}}
                files[parent].write_text(json.dumps(dict(metered, content="Waiting", tool_calls=[spawn])) + "\n")
                files[child].write_text(json.dumps(metered if usage else {"type": "USER_INPUT"}) + "\n")
                calls = Counter()

                def rpc(method, payload, **_kwargs):
                    cid = payload.get("conversationId")
                    calls[method, cid] += 1
                    if method == "CreateConversation":
                        return {"conversation": {"id": parent}}
                    if method == "UpdateConversation":
                        return {"annotations": {"archived": True}}
                    self.assertEqual(method, "GetConversation")
                    if cid == child and child_state is None:
                        raise KeyError(child)
                    return {"state": {"runState": child_state if cid == child else "RUN_STATE_IDLE"}}

                clock = PollClock()
                driver = agy_driver.AGYConversationDriver(model, native_orchestrator=True, rpc=rpc,
                                                         transcript_locator=files.get)
                with patch.object(agy_driver, "time", clock), self.assertRaisesRegex(
                    RuntimeError, rf"subagent round-trip incomplete.*all_children_usage_observed={usage}.*awaiting_subagent_reply=True"
                ):
                    driver.run_prompt(title="Test", prompt_text="Review the inline evidence.",
                                      allowed_stage_root=root, timeout_seconds=120)
                self.assertEqual(calls["GetConversation", parent], grace + 2)
                self.assertEqual(calls["GetConversation", child], grace)
                self.assertEqual(calls["UpdateConversation", parent], 1)
                self.assertEqual(calls["DeleteConversation", parent], 0)
                self.assertLess(clock.now, 40)

    def test_fix19_zero_turn_abort_waits_for_five_consecutive_idle_polls(self):
        cid = str(uuid.uuid4())
        for transcript_kind, running_on_poll, late_model in (
            ("initial", None, False), ("missing", None, False),
            ("initial", 5, False), ("initial", None, True),
        ):
            with self.subTest(transcript_kind=transcript_kind, running_on_poll=running_on_poll, late_model=late_model), \
                    agy.stage_dir() as temp:
                path = Path(temp) / "transcript.jsonl"
                if transcript_kind == "initial":
                    path.write_text(json.dumps({"type": "USER_INPUT", "content": "test"}) + "\n")
                polls = 0
                archived = []

                def rpc(method, _payload, **_kwargs):
                    nonlocal polls
                    if method == "CreateConversation":
                        return {"conversation": {"id": cid}}
                    if method == "UpdateConversation":
                        archived.append(polls)
                        return {"annotations": {"archived": True}}
                    self.assertEqual(method, "GetConversation")
                    polls += 1
                    if late_model and polls == 5:
                        path.write_text(json.dumps({"type": "PLANNER_RESPONSE", "model": "model",
                                                    "input_tokens": 2, "output_tokens": 1, "content": "Ready"}))
                    return {"state": {"runState": "RUN_STATE_RUNNING" if polls == running_on_poll else "RUN_STATE_IDLE"}}

                driver = agy_driver.AGYConversationDriver("model", rpc=rpc,
                                                         transcript_locator=lambda _: path if path.is_file() else None)
                with patch.object(agy_driver, "time", PollClock()):
                    if late_model:
                        result = driver.run_prompt(title="Test", prompt_text="test", allowed_stage_root=path.parent,
                                                   timeout_seconds=60)
                        self.assertEqual(result["last_assistant_text"], "Ready")
                    else:
                        with self.assertRaisesRegex(RuntimeError, "AGY model emitted zero turns.*quota"):
                            driver.run_prompt(title="Test", prompt_text="test", allowed_stage_root=path.parent,
                                              timeout_seconds=60)
                self.assertEqual(archived, [10 if running_on_poll else 5])

    def test_within_2x_symmetric_and_missing_fields_are_unknown(self):
        observed = {"a": {"x": 5, "y": 21, "z": 0, "q": 12}}
        expected = {"a": {"x": 10, "y": 10, "z": 10, "q": 10}}
        faults = {"Basis_Unit": 1, "Physical_Balance": 0, "Cancelling_Error_NetB": 1}
        b = {"observed": observed, "demand_errors": {"a": 0.2}, "slots": {"x": True, "y": False},
             "cycle": {"spectral_radius": 0.9}, "Fault_Vector_6D": faults}
        u = {"active": {"r": True}, "pins": {"r": False}}
        got = aggregate.unit_metrics(b, u, expected)
        self.assertAlmostEqual(got["MAPE_pct"], 70)
        self.assertEqual(got["Median_abs_RE"], 0.75)
        self.assertEqual(got["Within_2x_Rate"], 0.25)
        self.assertEqual(got["Inventory_Slot_Recall"], 0.5)
        self.assertIsNone(got["Inventory_Slot_F1"])
        self.assertEqual(got["Mass_Dimensional_Conservation_Rate"], 0)
        self.assertEqual(got["Cancelling_Error_Rate"], 1)
        self.assertEqual(got["Spectral_Radius_lt_1"], 1)
        self.assertEqual(got["Fail_to_Pass"], 1)
        self.assertEqual(got["Pass_to_Pass"], 0)
        missing = aggregate.unit_metrics({"demand_errors": {"a": 0.2}, "Max_Sys_RE": 0.2}, {})
        self.assertIsNone(missing["Within_2x_Rate"])
        self.assertIsNone(missing["Leontief_Solvable"])
        self.assertEqual(missing["Stabilized_Demand_Mean_RE"], 0.2)
        self.assertEqual(aggregate.bootstrap_ci([0.1, 0.3]), aggregate.bootstrap_ci([0.1, 0.3], 10000, 2027))
        self.assertEqual(aggregate.paired_stats({"H1": 1}, {"H1": 0}, ["H1"])["perm_method"], "exact_sign_flip_2^1")

    def test_fix18_d1_to_d7_metrics_and_subscription_metering(self):
        fault_vector = dict.fromkeys(aggregate.FAULT_6D_KEYS, 0)
        fault_vector["Cancelling_Error_NetB"] = 1
        row = {
            "billing_mode": "platform_subscription_agy", "attempt_cost_usd": None,
            "phases": {
                "build": {
                    "cost_usd": None,
                    "metrics": {
                        "VSCR_sci": 0.7, "Obligation_Adm": 0.5, "admissible": False,
                        "slots": {"a": True, "b": False}, "Fault_Vector_6D": fault_vector,
                        "Max_Sys_RE": 0.2, "Max_SubDemand_RE": 0.3, "Provenance_Pass": 0.8, "HFR": 0.0,
                        "Corrupt_Leak_Rate": 0.1, "demand_errors": {"f": 0.2},
                        "cycle": {"components": [["x", "y"]], "spectral_radius": 0.9,
                                  "mathematical": True, "conditioning": False, "physical": True, "boundary": True},
                        "diagnostics": {"SDR": 0.75, "Duplicate_Factor": 1.25},
                    },
                    "sessions": [{
                        "tokens": {"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 30,
                                   "reasoning_tokens": 5}, "metering_complete": True, "turn_count": 1,
                        "agy_traces": [{"usage_observed_turns": 3, "subagent_invocations": 2,
                                        "all_children_usage_observed": True, "transcript_isolation_audit": "passed"}],
                    }],
                },
                "reuse": {"metrics": {"Extension_Pass": True, "Stage1_NonRegression": False}},
                "update": {"metrics": {"H_maint": 0.4, "Update_Recall": 1.0, "Pin_Preservation": 0.25,
                                       "Exact_Scope_Update_Pass": False, "Over_Update_Blast_Rate": 0.75,
                                       "Dual_Version_Addressability": False}},
            },
        }
        panel = aggregate.cell_metrics(row)
        self.assertLessEqual({key for keys in aggregate.DIMENSIONS.values() for key in keys}, panel.keys())
        for metric, value in {
            "Obligation_Adm": 0.5, "Mass_Dimensional_Conservation_Rate": 1.0, "Admissible": 0.0,
            "Cycle_4D_Full_Pass": False, "Spectral_Radius_lt_1": 1.0, "Cancelling_Error_NetB": 1,
            "Cancelling_Error_Rate": 1.0, "Max_SubDemand_RE": 0.3, "Provenance_Pass": 0.8,
            "HFR": 0.0, "Corrupt_Leak_Rate": 0.1, "Extension_Pass": True, "Stage1_NonRegression": False,
            "H_maint": 0.4, "Update_Recall": 1.0, "Pin_Preservation": 0.25, "Exact_Scope_Update_Pass": False,
            "Dual_Version_Addressability": False, "Attempt_Cost_USD": None, "Total_Tokens": 120,
            "Metered_Turns": 3, "Subagent_Metering_Verified": True, "Build_Cost_Per_Qualified_Slot_USD": None,
            "SDR": 0.75, "Duplicate_Factor": 1.25,
        }.items():
            self.assertEqual(panel[metric], value, metric)
        self.assertEqual(panel["Fault_Vector_6D"], fault_vector)
        row["billing_mode"] = "metered_api"
        row["attempt_cost_usd"] = 1.2
        row["phases"]["build"]["cost_usd"] = 0.4
        row["phases"]["build"]["metrics"]["cycle"] = {"components": []}
        row["phases"]["update"]["metrics"] = {"H_maint": None, "Exact_Scope_Update_Pass": None,
                                              "pins": {}, "Update_Recall": 1.0, "Pin_Preservation": None}
        routine = aggregate.cell_metrics(row)
        self.assertIs(routine["Cycle_4D_Full_Pass"], True)
        self.assertEqual(routine["Attempt_Cost_USD"], 1.2)
        self.assertEqual(routine["Build_Cost_Per_Qualified_Slot_USD"], 0.4)
        self.assertEqual(routine["Update_Recall"], 1.0)
        for key in ("H_maint", "Pin_Preservation", "Exact_Scope_Update_Pass", "Dual_Version_Addressability"):
            self.assertIsNone(routine[key], key)

    def test_fix18_capsules_remain_independent_and_nonfinite_values_are_excluded(self):
        current = {"label": "candidate", "per_unit": {
            "H1:1": {"H_maint": 0.3}, "H1:2": {"H_maint": 0.9}, "H2:1": {"H_maint": None},
            "H3:1": {"H_maint": float("inf")}, "H4:1": {"H_maint": float("nan")},
        }}
        baseline = {"label": "baseline", "per_unit": {
            unit: {"H_maint": 0.3} for unit in current["per_unit"]
        }}
        comparison = aggregate.paired_panels(current, baseline, ("H_maint",))["metrics"]["H_maint"]
        self.assertEqual(comparison["n"], 1)
        self.assertEqual(comparison["keys"], ["H1"])
        self.assertAlmostEqual(comparison["diff_mean"], 0.3)
        self.assertEqual(comparison["perm_method"], "exact_sign_flip_2^1")
        self.assertEqual(comparison["p_sign_two_sided"], 1.0)
        self.assertEqual(comparison["p_wilcoxon_two_sided"], 1.0)
        self.assertEqual(aggregate.bootstrap_ci([None, 0.5, float("nan"), float("inf"), 10 ** 399]),
                         aggregate.bootstrap_ci([0.5]))
        json.dumps(aggregate.bootstrap_ci([1e308, -1e308]), allow_nan=False)

    def test_fix18_report_blocks_coverage_and_archived_compatibility(self):
        with agy.stage_dir() as temp:
            md, data = Path(temp) / "table.md", Path(temp) / "table.json"
            with patch.object(aggregate, "OUT_MD", md), patch.object(aggregate, "OUT_JSON", data):
                aggregate.main()
            doc = md.read_text()
            payload = json.loads(data.read_bytes())
        self.assertEqual(payload["bootstrap_config"], {"B": 10000, "seed": 2027})
        self.assertNotRegex(doc, r"(?i)\b(?:nan|inf(?:inity)?)\b")
        json.dumps(payload, allow_nan=False)
        self.assertLessEqual({"exp1", "exp2a", "exp2b", "exp3", "exp4b", "readiness_audits", "v32_alignment"},
                             payload.keys())
        self.assertEqual(set(payload["archived_side_tracks"]), {"exp2a", "exp2b", "exp2a_external", "exp4b", "exp4c"})
        self.assertEqual(payload["coverage"]["exp1"]["completed"], 144)
        self.assertEqual(payload["coverage"]["exp1_external"]["completed"], 24)
        dsh = payload["coverage"]["exp3"]["families"]["DSH"]
        self.assertEqual(dsh["expected"], 24)
        self.assertEqual(sum(dsh["statuses"].values()), dsh["expected"])
        self.assertEqual(payload["coverage"]["exp3_agy_tiered"]["expected"], 30)
        b1, b2, b3 = (payload["blocks"][f"block_{i}"] for i in (1, 2, 3))
        self.assertEqual([g["method"] for g in b1["all_8"]["groups"]], aggregate.TRACK_A_PRIMARY_ORDER)
        self.assertEqual([g["method"] for g in b1["coupled_6"]["groups"]],
                         aggregate.ALL_EXP1_A_ORDER + ["P4_Tiered"])
        self.assertEqual(b1["coupled_6"]["paired_vs_p4"][-1]["metrics"]["VSCR_sci"]["n"], 6)
        self.assertEqual(len(b1["db_split"]["paired_vs_track_a"]), 11)
        p4 = next(g for g in b1["all_8"]["groups"] if g["method"] == "P4")
        self.assertEqual(p4["D5"]["H_maint"]["n"], 6)
        self.assertEqual(p4["D5"]["Update_Recall"]["n"], 8)
        self.assertIsNone(p4["per_unit"]["H5:1"]["H_maint"])
        self.assertEqual({p["baseline"] for p in b2["all_8"]["paired"]}, {"Codex B2+", "Codex P4"})
        self.assertEqual({g["family"] for g in b3["coupled_4"]["groups"]}, {"Codex", "DSH", *aggregate.AGY_FAMILIES})
        for subpanel in (b1["all_8"], b1["coupled_6"], b2["all_8"], b2["coupled_4"], b3["all_8"], b3["coupled_4"]):
            for g in subpanel["groups"]:
                self.assertLessEqual(set(aggregate.DIMENSIONS), g.keys())
                self.assertEqual(set(g["D1"]["Fault_Vector_6D"]), set(aggregate.FAULT_6D_KEYS))
                for dimension, metrics in aggregate.DIMENSIONS.items():
                    self.assertLessEqual(set(metrics), g[dimension].keys())
        for heading in ("§0", "§1 Block 1", "§2 Block 2", "§3 Block 3", "§4", "Max_SubDemand_RE", "**H_maint**", "**SDR**"):
            self.assertIn(heading, doc)

    def test_m3_revises_once_with_base_visible_and_gates_promotion(self):
        family = "S1_delivery_markdown"
        source = ROOT / "workloads_v3/exp4b_historical_evolution" / family
        seed = (source / "seed_harness_module.py").read_bytes()
        fixed = (source / "private/reference_post_fix_module.py").read_bytes()
        calls = Counter()

        def scripted(role, prompt):
            calls[role.name] += 1
            role.turns.append({"turn": len(role.turns) + 1, "usage_observed": True, "status": "completed",
                               "tokens": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}})
            if "patcher" in role.name:
                if "revised_candidate_harness_module.py" in prompt:
                    self.assertEqual(json.loads((role.inbox / "verdict.json").read_bytes())["notes"], "Fix the parser")
                    (role.out / "revised_candidate_harness_module.py").write_bytes(fixed)
                else:
                    (role.out / "candidate_harness_module.py").write_bytes(seed)
            else:
                self.assertEqual((role.inbox / "base_module.py").read_bytes(), seed if role.name.endswith("r1") else fixed)
                self.assertTrue(role.reviewer)
                if "revision_verdict.json" in prompt:
                    self.assertEqual((role.inbox / "candidate_harness_module.py").read_bytes(), fixed)
                    atomically(role.out / "revision_verdict.json", {"approved": role.name.endswith("r1"), "notes": "second"})
                else:
                    atomically(role.out / "verdict.json", {"approved": False, "notes": "Fix the parser"})
            return "fixture"

        temp_base = ROOT / ".v32-cache" / "unittest_tmp"
        temp_base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_base) as temp:
            folder = Path(temp)
            workload = folder / "workload"
            shutil.copytree(source, workload / family)
            atomically(workload / "manifest.json", {"families": [family]})
            cfg = {"experiments": {"exp4b": {"workload_dir": str(workload), "family": "Codex"}}}
            with patch.object(live_exp4b_runner, "FORMAL_OUT", folder / "outputs"),                     patch.object(live_exp4b_runner, "STAGE_ROOT", folder / "stages"),                     patch.object(live_exp4b_runner, "EXP4B_ARMS", ("M3_Maintainer",)),                     patch.object(live_runner_v3.RoleV3, "turn", scripted),                     patch.object(live_exp4b_runner, "_public_regression_ok", return_value=True) as gate,                     patch.object(live_exp4b_runner, "_safe_eval_hidden",
                                 return_value={"hidden_eval": {"overall_pass": True, "evaluated_case_count": 1}}):
                rows = live_exp4b_runner.run_live_exp4b(cfg)
            row, = rows
            self.assertEqual(row["status"], "completed", row)
            self.assertEqual(row["maintainer_protocol"], "v3.2")
            self.assertEqual(set(calls.values()), {2})
            first, second = (row["rounds"][key] for key in ("round_1", "round_2"))
            for item in (first, second):
                self.assertEqual(item["revision_turns"], 1)
                self.assertEqual(item["reviews"]["initial"]["status"], "rejected")
                self.assertGreater(item["round_improvement_cost_usd"], 0)
            self.assertTrue(first["promoted"])
            self.assertFalse(second["promoted"])
            self.assertEqual(second["reviews"]["revision"]["status"], "rejected")
            gate.assert_called_once()
            self.assertAlmostEqual(row["improvement_cost_usd"],
                                   first["round_improvement_cost_usd"] + second["round_improvement_cost_usd"])


if __name__ == "__main__":
    unittest.main()
