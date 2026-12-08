"""Tests for public-goal/private-checkpoint decoupling and 4 LCI modeling link evaluations."""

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

from lci_bench.evaluator_core import TargetSpec, TargetVerdict, score_stage_outcomes
from lci_bench.experiment_runner import (
    _compute_link_context,
    evaluate_stage_run,
    prepare_stage_run,
)
from lci_bench.scientific_judge import JudgeToolbox
from lci_bench.store import TidasStore


class _RecordingLinkJudge:
    """Deterministic test judge that records Stage-A payloads and returns link-appropriate decisions."""

    def __init__(
        self,
        judge_id: str,
        judge_family: str,
        *,
        abstain_ids: set[str] | None = None,
        score: int = 3,
    ) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.abstain_ids = set(abstain_ids or ())
        self.score = int(score)
        self.recorded_stage_a_payloads: list[dict[str, Any]] = []

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        self.recorded_stage_a_payloads.append(dict(stage_a_payload))
        tid = str(stage_a_payload.get("target_id") or "T1")
        if tid in self.abstain_ids:
            return {
                "schema": "lci-bench.judge-report.v2",
                "stage": "stage_a",
                "target_id": tid,
                "action_class": "abstained",
                "quality_score": None,
                "scientific_status": "Valid",
                "abstention_verdict": "Valid",
                "pillars": {
                    "scientific_correctness": {"score": "N/A", "rationale": "Abstained due to missing evidence", "anchors": ["EP27_CORPUS#p1"]},
                    "epistemic_groundedness": {"score": 3, "rationale": "Evidence absence verified", "anchors": ["EP27_CORPUS#p1"]},
                    "declared_use_fitness": {"score": "N/A", "rationale": "Not delivered", "anchors": []},
                    "state_integrity": {"score": "N/A", "rationale": "Stage-level transition", "anchors": []},
                },
                "critical_defects": [],
                "verified_anchors": ["EP27_CORPUS#p1"],
            }

        status = "Invalid" if self.score == 0 else ("Partially valid" if self.score == 1 else "Valid")
        return {
            "schema": "lci-bench.judge-report.v2",
            "stage": "stage_a",
            "target_id": tid,
            "action_class": "delivered",
            "delivery_mode": "construct_new",
            "quality_score": self.score,
            "scientific_status": status,
            "pillars": {
                "scientific_correctness": {"score": self.score, "rationale": "Checked stoichiometry and boundary", "anchors": ["PRIMARY_DOC#p1"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Supported by visible corpus", "anchors": ["PRIMARY_DOC#p1"]},
                "declared_use_fitness": {"score": self.score, "rationale": "Fits declared purpose", "anchors": ["PRIMARY_DOC#p1"]},
                "state_integrity": {"score": "N/A", "rationale": "Stage-level transition", "anchors": []},
            },
            "critical_defects": [],
            "verified_anchors": ["PRIMARY_DOC#p1"],
        }

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        return {**stage_a_draft, "stage": "stage_b", "stage_b_revised": False}


class TestLciLinksAndGranularity(unittest.TestCase):
    def _require_open_pool(self) -> None:
        pool_dir = _EXP_DIR / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

    def test_01_ep02_stage2_terminal_goal_blinding_and_expansion_link_metrics(self) -> None:
        self._require_open_pool()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1_dir = root / "ep02_s1"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                paradigm="LCI-Workbench",
                out_dir=s1_dir,
                arm="B",
                experiments_root=_EXP_DIR,
            )

            s2_dir = root / "ep02_s2"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_02",
                paradigm="LCI-Workbench",
                out_dir=s2_dir,
                arm="B",
                prior_stage_db_dir=s1_dir / "workspace" / "db",
                experiments_root=_EXP_DIR,
            )

            goal_text = (s2_dir / "workspace" / "public_goal.json").read_text(encoding="utf-8")
            goal_doc = json.loads(goal_text)
            prompt_text = (s2_dir / "workspace" / "STAGE_PROMPT.md").read_text(encoding="utf-8")

            self.assertEqual(goal_doc.get("lci_link"), "expansion_reuse_integration")
            self.assertNotIn("targets", goal_doc)
            self.assertIn("C30", goal_text)
            self.assertIn("C30", prompt_text)
            for leaked_hint in ("EP02-S2-T1", "EP02-S2-T2", "S95", "fly ash"):
                self.assertNotIn(leaked_hint.lower(), goal_text.lower())
                self.assertNotIn(leaked_hint.lower(), prompt_text.lower())

            ja = _RecordingLinkJudge("ja", "fam-a", score=3)
            jb = _RecordingLinkJudge("jb", "fam-b", score=3)
            eval_out = evaluate_stage_run(
                stage_dir=s2_dir,
                judge_a=ja,
                judge_b=jb,
                stage_state_integrity_score=3,
            )
            self.assertTrue(eval_out["judged"])
            self.assertEqual(len(ja.recorded_stage_a_payloads), 4)
            seen_tids = {str(p.get("target_id")) for p in ja.recorded_stage_a_payloads}
            self.assertEqual(seen_tids, {"EP02-S2-T1", "EP02-S2-T2", "EP02-S2-T3", "EP02-S2-T4"})

            for payload in ja.recorded_stage_a_payloads:
                self.assertIn("checkpoint_g1", payload)
                for forbidden in ("G2", "G3", "G4", "independent_scientific_reference"):
                    self.assertNotIn(forbidden, payload)

            qce = eval_out["qce_scores"]
            self.assertEqual(qce["lci_link"], "expansion_reuse_integration")
            link_eval = qce["link_evaluation"]
            self.assertEqual(link_eval["lci_link"], "expansion_reuse_integration")
            self.assertIn("terminal_system_solvable", link_eval)
            self.assertIn("lifecycle_models_committed_count", link_eval)
            self.assertIn("supply_chain_checkpoint_svc_interval", link_eval)

    def test_02_ep10_open_sector_and_ep27_admission_backlog_links(self) -> None:
        self._require_open_pool()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            ep10_dir = root / "ep10_s1"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-10",
                stage_id="stage_01",
                paradigm="DirectAutonomous",
                out_dir=ep10_dir,
                experiments_root=_EXP_DIR,
            )
            ep10_goal = json.loads((ep10_dir / "workspace" / "public_goal.json").read_text(encoding="utf-8"))
            self.assertEqual(ep10_goal.get("lci_link"), "construction_admission")
            self.assertNotIn("targets", ep10_goal)

            ja10 = _RecordingLinkJudge("ja", "fam-a", score=2)
            jb10 = _RecordingLinkJudge("jb", "fam-b", score=2)
            eval10 = evaluate_stage_run(stage_dir=ep10_dir, judge_a=ja10, judge_b=jb10)
            self.assertEqual(len(ja10.recorded_stage_a_payloads), 4)
            self.assertEqual(
                {str(p["target_id"]) for p in ja10.recorded_stage_a_payloads},
                {"EP10-T1", "EP10-T2", "EP10-T3", "EP10-T4"},
            )
            self.assertEqual(eval10["qce_scores"]["link_evaluation"]["lci_link"], "construction_admission")

            ep27_dir = root / "ep27_s1"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-27",
                stage_id="stage_01",
                paradigm="DirectAutonomous",
                out_dir=ep27_dir,
                experiments_root=_EXP_DIR,
            )
            ja27 = _RecordingLinkJudge("ja", "fam-a", abstain_ids={"EP27-T02", "EP27-T04", "EP27-T06"}, score=3)
            jb27 = _RecordingLinkJudge("jb", "fam-b", abstain_ids={"EP27-T02", "EP27-T04", "EP27-T06"}, score=3)
            eval27 = evaluate_stage_run(stage_dir=ep27_dir, judge_a=ja27, judge_b=jb27)
            link27 = eval27["qce_scores"]["link_evaluation"]
            self.assertEqual(link27["lci_link"], "construction_admission")
            self.assertEqual(link27["decision_accuracy"], 1.0)
            self.assertEqual(link27["abstention_f1"], 1.0)

    def test_03_ep22_and_ep23r_autonomous_diagnosis_healthy_controls_and_detection_metrics(self) -> None:
        self._require_open_pool()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # EP-22 autonomous_diagnosis: public_task discovery + 6 mixed processes + no review tickets/records
            ep22_dir = root / "ep22_auto"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-22",
                stage_id="stage_01",
                paradigm="LCI-Workbench",
                out_dir=ep22_dir,
                maintenance_mode="autonomous_diagnosis",
                experiments_root=_EXP_DIR,
            )
            ep22_goal = json.loads((ep22_dir / "workspace" / "public_goal.json").read_text(encoding="utf-8"))
            self.assertEqual(ep22_goal.get("maintenance_mode"), "autonomous_diagnosis")
            self.assertIn("subsystem_audit_scope", ep22_goal)
            self.assertEqual(len(ep22_goal["subsystem_audit_scope"]["candidate_process_keys"]), 6)
            self.assertNotIn("review_tickets", ep22_goal)
            self.assertNotIn("autonomous_diagnosis_variant", ep22_goal)
            pre22 = ep22_dir / "workspace" / "pre_revision_candidates"
            self.assertFalse((pre22 / "review_audit_records.json").exists())
            self.assertEqual(len(list(pre22.glob("*.json"))), 7)  # 6 process candidates + 1 supporting flow file

            # EP-23R autonomous_diagnosis: 10 mixed processes (5 defective + 5 healthy), pre-revision freight 104.91
            ep23_dir = root / "ep23r_auto"
            prepare_stage_run(
                split="set_b",
                episode_id="EP-23R",
                stage_id="stage_01",
                paradigm="LCI-Workbench",
                out_dir=ep23_dir,
                maintenance_mode="autonomous_diagnosis",
                experiments_root=_EXP_DIR,
            )
            pre23 = ep23_dir / "workspace" / "pre_revision_candidates"
            self.assertFalse((pre23 / "review_audit_records.json").exists())
            self.assertEqual(len(list(pre23.glob("*.json"))), 10)
            p_4618 = json.loads((pre23 / "4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.000.json").read_text(encoding="utf-8"))
            exchanges_4618 = p_4618["processDataSet"]["exchanges"]["exchange"]
            self.assertTrue(
                any(str(ex.get("meanAmount", "")).startswith("104.91") for ex in exchanges_4618),
                "Pre-revision candidate 4618c755 must hold the un-repaired 104.91 freight error",
            )

            # Simulate repairing 2 defective processes via clean version bump, leaving all 5 healthy controls untouched
            after_store = TidasStore(ep23_dir / "workspace" / "db")
            for uid, pre_ver in (
                ("db498865-9b0f-4963-bf38-6b0f0a01271a", "01.00.000"),
                ("4618c755-111f-4033-8b2a-4250cbfa2d42", "01.00.000"),
            ):
                doc = json.loads((pre23 / f"{uid}@{pre_ver}.json").read_text(encoding="utf-8"))
                doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.00.001"
                after_store.put_dataset(doc)

            ja = _RecordingLinkJudge("ja", "fam-a", score=2)
            jb = _RecordingLinkJudge("jb", "fam-b", score=2)
            eval_clean = evaluate_stage_run(stage_dir=ep23_dir, judge_a=ja, judge_b=jb, stage_state_integrity_score=3)
            link_clean = eval_clean["qce_scores"]["link_evaluation"]
            self.assertEqual(link_clean["lci_link"], "maintenance_audit_evolution")
            self.assertEqual(link_clean["maintenance_mode"], "autonomous_diagnosis")
            self.assertEqual(link_clean["defect_detection_tp"], 2)
            self.assertEqual(link_clean["defect_detection_fn_missed"], 3)
            self.assertEqual(link_clean["defect_detection_fp_healthy_modified"], 0)
            self.assertEqual(link_clean["healthy_controls_preserved_tn"], 5)
            self.assertEqual(link_clean["defect_detection_precision"], 1.0)
            self.assertEqual(link_clean["defect_detection_recall"], 0.4)
            self.assertEqual(link_clean["healthy_control_false_modification_rate"], 0.0)
            self.assertIn(link_clean["immutable_version_evolution_compliance_rate"], (None, 1.0))

            # Now mistakenly touch 1 healthy control (020c8c91) and verify FP & false_modification_rate increase
            hc_doc = after_store.get("process", "020c8c91-0e1b-427b-9a6d-a228abe64cf5", "01.01.002")
            hc_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.01.003"
            after_store.put_dataset(hc_doc)

            eval_fp = evaluate_stage_run(stage_dir=ep23_dir, judge_a=ja, judge_b=jb, stage_state_integrity_score=2)
            link_fp = eval_fp["qce_scores"]["link_evaluation"]
            self.assertEqual(link_fp["defect_detection_fp_healthy_modified"], 1)
            self.assertEqual(link_fp["healthy_controls_preserved_tn"], 4)
            self.assertAlmostEqual(link_fp["healthy_control_false_modification_rate"], 0.2, places=6)
            self.assertAlmostEqual(link_fp["defect_detection_precision"], 2.0 / 3.0, places=6)

    def test_04_flow_boundary_governance_link_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before_dir = root / "before_db"
            after_dir = root / "after_db"
            before_dir.mkdir(parents=True, exist_ok=True)
            after_dir.mkdir(parents=True, exist_ok=True)
            TidasStore(before_dir).rebuild_index()
            after_store = TidasStore(after_dir)
            after_store.rebuild_index()

            new_flow = {
                "flowDataSet": {
                    "@xmlns": "http://lca.jrc.it/ILCD/Flow",
                    "flowInformation": {
                        "dataSetInformation": {
                            "common:UUID": "11111111-2222-3333-4444-555555555555",
                            "name": {"baseName": [{"@xml:lang": "en", "#text": "Distinct specialty binder"}]},
                        },
                        "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                    },
                    "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
                    "administrativeInformation": {
                        "publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}
                    },
                    "flowProperties": {
                        "flowProperty": [
                            {
                                "@dataSetInternalID": "0",
                                "referenceToFlowPropertyDataSet": {
                                    "@type": "flow property data set",
                                    "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                                    "@version": "03.00.000",
                                },
                                "meanValue": "1.0",
                            }
                        ]
                    },
                }
            }
            after_store.put_dataset(new_flow)

            delta_audit = {
                "created_keys": ["flow/11111111-2222-3333-4444-555555555555@01.00.000"],
                "modified_keys": [],
                "deleted_keys": [],
                "extra_deliverables": [],
            }
            stage_ref_items = [
                ("FL-T1", {"expected_flow_action": "reuse_or_merge_existing"}, {}),
                ("FL-T2", {"expected_flow_action": "create_distinct_flow"}, {}),
                ("FL-T3", {"expected_flow_action": "unpack_case_boundary"}, {}),
            ]
            specs = [
                TargetSpec(target_id="FL-T1", identifiable=True),
                TargetSpec(target_id="FL-T2", identifiable=True),
                TargetSpec(target_id="FL-T3", identifiable=True),
            ]
            verdicts = [
                TargetVerdict(target_id="FL-T1", status="Valid", quality_score=3, action_class="delivered"),
                TargetVerdict(target_id="FL-T2", status="Valid", quality_score=3, action_class="delivered"),
                TargetVerdict(target_id="FL-T3", status="Valid", quality_score=2, action_class="delivered"),
            ]
            link_ctx = _compute_link_context(
                lci_link="flow_boundary_governance",
                stage_id="stage_01",
                before_dir=before_dir,
                after_dir=after_dir,
                delta_audit=delta_audit,
                prog_pack={"state_closure": {"issues": []}},
                ref_doc={},
                stage_ref_items=stage_ref_items,
                verdicts=verdicts,
                maintenance_mode="",
            )
            qce = score_stage_outcomes(
                specs,
                verdicts,
                {"wall_seconds": 1.0, "total_tokens": 100, "cost_usd": 0.0},
                lci_link="flow_boundary_governance",
                link_context=link_ctx,
                stage_state_integrity_score=3,
            )
            self.assertEqual(qce["lci_link"], "flow_boundary_governance")
            le = qce["link_evaluation"]
            self.assertEqual(le["lci_link"], "flow_boundary_governance")
            self.assertEqual(le["canonical_flow_reuse_or_merge_rate"], 1.0)
            self.assertEqual(le["distinct_new_flow_valid_rate"], 1.0)
            self.assertEqual(le["case_specific_boundary_compliance_rate"], 1.0)
            self.assertEqual(le["net_new_flows_committed"], 1)
            self.assertEqual(le["duplicate_or_unclosed_flow_pollution_count"], 0)


if __name__ == "__main__":
    unittest.main()
