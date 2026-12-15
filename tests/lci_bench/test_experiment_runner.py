"""Tests for unified offline experiment_runner (doctor, multi-stage Arm B isolation, EP-23R baselines & Q-C-E eval)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any

_EXP_DIR = Path(__file__).resolve().parents[2]
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

from lci_bench.experiment_runner import (
    evaluate_stage_run,
    execute_stage_run,
    prepare_stage_run,
    run_readiness_doctor,
)
from lci_bench.scientific_judge import JudgeToolbox


class _RunnerStubJudge:
    def __init__(self, judge_id: str, judge_family: str, score: int = 2) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.score = score

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        tid = str(stage_a_payload.get("target_id") or "T1")
        if tid == "additional_assets":
            return {"additional_deliverable_classifications": [
                {"entity_key": candidate["key"], "classification": "redundant_production", "rationale": "Fixture"}
                for candidate in stage_a_payload["additional_candidates"]
            ]}
        scope = stage_a_payload["checkpoint_g1"]
        changes = toolbox.get_delta_diff()["records"]
        keys = [key for key, row in changes.items()
                if row["uuid"] == scope["target_process_uuid"] and row["change_type"] != "deleted"]
        if not keys:
            return {"target_id": tid, "action_class": "missing_or_failed", "delivery_mode": "none",
                    "scientific_status": "Unresolved", "quality_score": None, "pillars": {}}
        status = "Invalid" if self.score == 0 else ("Partially valid" if self.score == 1 else "Valid")
        return {
            "schema": "lci-bench.judge-report.v2",
            "stage": "stage_a",
            "target_id": tid,
            "action_class": "delivered",
            "delivery_mode": "maintain_repair",
            "quality_score": self.score,
            "scientific_status": status,
            "artifact_refs": keys,
            "defect_resolved": self.score >= 2,
            "pillars": {
                "scientific_correctness": {"score": self.score, "rationale": "Checked exchanges", "anchors": ["EP23R_REVIEW_RECORD#p1"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Matches review audit", "anchors": ["EP23R_REVIEW_RECORD#p1"]},
                "declared_use_fitness": {"score": self.score, "rationale": "Compatible with declared scope", "anchors": ["EP23R_REVIEW_RECORD#p1"]},
                "state_integrity": {"score": 3, "rationale": "Stage-level transition", "anchors": []},
            },
            "critical_defects": [],
            "verified_anchors": ["EP23R_REVIEW_RECORD#p1"],
        }

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        return {**stage_a_draft, "stage": "stage_b", "stage_b_revised": False}


class TestExperimentRunner(unittest.TestCase):
    def test_readiness_doctor_reports_set_a_and_pool_cleanly(self) -> None:
        pool_dir = _EXP_DIR / "datasets" / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        doc = run_readiness_doctor(_EXP_DIR)
        serialized = json.dumps(doc, ensure_ascii=False)
        self.assertNotIn("/Users/", serialized)
        self.assertNotIn("/home/", serialized)
        self.assertNotIn("sk-", serialized)

        self.assertTrue(doc["base_snapshot"]["ok"])
        self.assertTrue(doc["open_corpus_pool"]["ok"])
        self.assertGreaterEqual(doc["open_corpus_pool"]["counts"]["total_mounted_docs"], 500)
        self.assertTrue(doc["workspace_assets"]["ok"])
        self.assertTrue(doc["set_a_summary"]["all_ready"])
        self.assertEqual(doc["set_a_summary"]["ready_episodes"], 4)

        ep23r_row = next(r for r in doc["set_b_summary"]["episodes"] if r["episode_id"] == "EP-23R")
        self.assertTrue(ep23r_row["ready"])
        self.assertEqual(
            set(doc["set_b_summary"]["pending_p01_episodes"]),
            {row["episode_id"] for row in doc["set_b_summary"]["episodes"] if not row["ready"]},
        )

    def test_prepare_multistage_arm_b_wipes_memory_and_mounts_open_pool(self) -> None:
        pool_dir = _EXP_DIR / "datasets" / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1_dir = root / "ep02_s1"
            m1 = prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                paradigm="Autonomous-Review-Gate",
                out_dir=s1_dir,
                arm="B",
                experiments_root=_EXP_DIR,
            )
            self.assertEqual(len(m1["skill_names"]), 25)
            self.assertGreaterEqual(m1["mounted_corpus_docs"], 500)
            self.assertTrue((s1_dir / ".bench_control" / "db_before_snapshot" / "lci_store.sqlite").is_file())
            self.assertFalse((s1_dir / "workspace" / "db_before_snapshot").exists())
            self.assertFalse((s1_dir / "workspace" / "run_manifest.json").exists())
            # Future EP-02 stage_02 document must NOT leak into stage_01
            self.assertFalse((s1_dir / "workspace" / "corpus" / "docs" / "DOC-0077.md").exists())
            self.assertTrue((s1_dir / "workspace" / "corpus" / "docs" / "DOC-0076.md").exists())

            # Simulate scratch memory artifacts from stage_01; stage_02 Arm B inherits DB ONLY, never scratch!
            (s1_dir / "workspace" / "agent_memory_leak.txt").write_text("prior stage scratch trace", encoding="utf-8")
            from tests.lci_bench.fixtures import seal_fixture_database
            seal_fixture_database(s1_dir)
            s2_dir = root / "ep02_s2"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_02",
                paradigm="Autonomous-Review-Gate",
                out_dir=s2_dir,
                arm="B",
                prior_stage_db_dir=s1_dir / "workspace" / "db",
                experiments_root=_EXP_DIR,
            )
            self.assertFalse((s2_dir / "workspace" / "agent_memory_leak.txt").exists())
            self.assertTrue((s2_dir / "workspace" / "corpus" / "docs" / "DOC-0077.md").exists())
            self.assertTrue(json.loads((s2_dir / "workspace" / "STAGE_TASK.json").read_text())["memory_wiped_on_stage_transition"])

    def test_ep23r_maintenance_noop_deterministic_and_dual_judge_eval(self) -> None:
        pool_dir = _EXP_DIR / "datasets" / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. autonomous_diagnosis + NoOp (review_audit_records.json MUST be withheld!)
            noop_dir = root / "ep23r_noop"
            prepare_stage_run(
                split="set_b",
                episode_id="EP-23R",
                stage_id="stage_01",
                paradigm="NoOp",
                out_dir=noop_dir,
                maintenance_mode="autonomous_diagnosis",
                experiments_root=_EXP_DIR,
            )
            self.assertTrue((noop_dir / "workspace" / "pre_revision_candidates").is_dir())
            self.assertFalse((noop_dir / "workspace" / "pre_revision_candidates" / "review_audit_records.json").exists())
            res_noop = execute_stage_run(stage_dir=noop_dir)
            self.assertEqual(res_noop["terminal_status"], "noop")
            self.assertEqual(res_noop["telemetry"]["total_tokens"], 0)

            # 2. targeted_repair_with_review + DeterministicRule-Repair + Dual-Judge 0-3 eval
            det_dir = root / "ep23r_det"
            prepare_stage_run(
                split="set_b",
                episode_id="EP-23R",
                stage_id="stage_01",
                paradigm="DeterministicRule-Repair",
                out_dir=det_dir,
                maintenance_mode="targeted_repair_with_review",
                experiments_root=_EXP_DIR,
            )
            self.assertTrue((det_dir / "workspace" / "pre_revision_candidates" / "review_audit_records.json").is_file())
            res_det = execute_stage_run(stage_dir=det_dir)
            self.assertEqual(res_det["telemetry"]["total_tokens"], 0)
            self.assertTrue((det_dir / "workspace" / "deterministic_diagnostics.json").is_file())

            eval_out = evaluate_stage_run(
                stage_dir=det_dir,
                judge_a=_RunnerStubJudge("ja", "fam-a", score=2),
                judge_b=_RunnerStubJudge("jb", "fam-b", score=2),
            )
            self.assertTrue(eval_out["judged"])
            qce = eval_out["qce_scores"]
            # EP-23R requires more than this rule baseline can repair. Staged candidates are not evidence of a repair.
            self.assertEqual(res_det["terminal_status"], "unresolved_gate_blocked")
            self.assertEqual(eval_out["delta_created_count"], 0)
            self.assertEqual(qce["C"]["n_buildable_targets"], 5)
            self.assertEqual(qce["C"]["n_valid_built"], 0)
            self.assertEqual(qce["C"]["repair_succeeded"], 0)
            self.assertIsNone(qce["Q"]["mean_quality_score_delivered"])
            self.assertEqual(qce["Q"]["quality_score_distribution"]["Unresolved"], 5)
            self.assertTrue((det_dir / ".bench_control" / "eval" / "blinded_judge_input.json").is_file())
            self.assertTrue((det_dir / ".bench_control" / "eval" / "qce_scores.json").is_file())
            adjs = json.loads((det_dir / ".bench_control" / "eval" / "judge_adjudications.json").read_text())["adjudications"]
            self.assertTrue(all("reports" in a and len(a["reports"]) == 2 for a in adjs))


if __name__ == "__main__":
    unittest.main()
