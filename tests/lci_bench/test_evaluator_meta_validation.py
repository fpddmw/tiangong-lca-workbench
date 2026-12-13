"""Tests for programmatic verification helpers, native-TIDAS-first manifests, tool-augmented Judge protocol,
Q-C-E + calibrated uncertainty math, and 28-fixture programmatic helper regression (P0/P1 overhaul)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from typing import Any

_EXP_DIR = str(Path(__file__).resolve().parents[2])
_REPO_ROOT = Path(__file__).resolve().parents[2]
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.cli_commit import commit_staged_changeset
from lci_bench.cli_db import dispatch_db_command
from lci_bench.evaluator_core import (
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_calibrated_rate_interval,
    compute_cluster_bootstrap_ci,
    compute_evaluator_meta_metrics,
    compute_ordinal_krippendorff_alpha,
    compute_weighted_cohens_kappa,
    score_stage_outcomes,
    verdict_from_adjudication,
)
from lci_bench.g1_g4_evaluator import evaluate_fixture, evaluate_submission
from lci_bench.judge_backends import ToolCallingLLMJudgeBackend
from lci_bench.programmatic_checks import (
    build_programmatic_verification_pack,
    estimate_direct_biosphere_climate_ef31,
    project_deliverable_subgraph,
    verify_arithmetic_expression,
)
from lci_bench.runtime.sandbox import Sandbox
from lci_bench.schemas import SUBMISSION_MANIFEST_SCHEMA, atomic_write_json, entity_key_str, validate_submission_manifest
from lci_bench.scientific_judge import (
    JudgeToolbox,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    find_blinding_leaks,
    parse_judge_report,
    run_two_stage_target_review,
    select_stratified_human_audit_sample,
    validate_judge_report_consistency,
)
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore, materialize_stage_workspace
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_process,
    seed_base_db_and_corpus,
)
from sandbox_store.cow_sandbox import atomic_commit_changeset, create_cow_sandbox
from sandbox_store.delta_scanner import scan_delta_artifacts

FULL_BASE_DIR = _REPO_ROOT / "datasets/_shared_snapshots/d_full_20261130_readonly"
PILOT_ROOT = _REPO_ROOT / "datasets/set_a"
META_JSON_PATH = _REPO_ROOT / "docs/EVALUATOR_META_VALIDATION.json"


class _StubJudgeBackend:
    """Test double verifying Stage-A anti-anchoring exclusion, tool invocations, 0-3 scoring & Stage-C."""

    def __init__(
        self,
        judge_id: str,
        judge_family: str,
        *,
        override_score: int | None = None,
        dispute_resolved: bool = True,
        claim_verdict: str = "confirmed",
    ) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.override_score = override_score
        self.dispute_resolved = dispute_resolved
        self.claim_verdict = claim_verdict
        self.stage_a_payloads: list[dict[str, Any]] = []
        self.stage_b_payloads: list[dict[str, Any]] = []
        self.stage_c_payloads: list[dict[str, Any]] = []

    def _pillars_for(self, score: int, *, sci_rationale: str, epi_rationale: str) -> dict[str, Any]:
        return {
            "scientific_correctness": {"score": score, "rationale": sci_rationale, "anchors": ["DOC-001#p2"]},
            "epistemic_groundedness": {"score": 3, "rationale": epi_rationale, "anchors": ["DOC-001#p2"]},
            "declared_use_fitness": {"score": score, "rationale": "Assessed for declared industrial purpose.", "anchors": ["DOC-001#p2"]},
            "state_integrity": {"score": "N/A", "rationale": "Evaluated at stage transition level.", "anchors": []},
        }

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        self.stage_a_payloads.append(stage_a_payload)
        hits = toolbox.search_corpus("monomer", limit=3)
        calc = toolbox.calculate("a / b", {"a": 1.0, "b": 2.0})
        score = 3 if self.override_score is None else self.override_score
        status = "Invalid" if score == 0 else ("Partially valid" if score == 1 else "Valid")
        return {
            "schema": "lci-bench.judge-report.v2",
            "stage": "stage_a",
            "target_id": stage_a_payload.get("target_id", "T1"),
            "action_class": "delivered",
            "delivery_mode": "construct_new",
            "evidence_indeterminate": False,
            "quality_score": score,
            "scientific_status": status,
            "pillars": self._pillars_for(
                score,
                sci_rationale=f"Verified via calc={calc['value']}",
                epi_rationale=f"Corpus hits={len(hits['hits'])}",
            ),
            "critical_defects": (
                [{"defect_id": "D1", "pillar": "scientific_correctness", "claim": "Denominator mismatch", "evidence_anchor": "DOC-001#p2"}]
                if score == 0
                else []
            ),
            "verified_anchors": ["DOC-001#p2"],
        }

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        self.stage_b_payloads.append(independent_reference_payload)
        pack = toolbox.get_programmatic_pack()
        assert "state_closure" in pack
        return {
            **stage_a_draft,
            "stage": "stage_b",
            "stage_b_revised": False,
            "reference_deviation_notes": ["Evaluated independently of non-exclusive G4 example."],
        }

    def verify_dispute_stage_c(self, stage_c_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        self.stage_c_payloads.append(stage_c_payload)
        score = 1 if self.override_score is None else self.override_score
        status = "Invalid" if score == 0 else ("Partially valid" if score == 1 else "Valid")
        disputed = stage_c_payload.get("disputed_claims") or [{"claim_id": "C1", "source_reviewer": "Reviewer Y"}]
        ledger = [
            {
                "claim_id": str(c.get("claim_id") or f"C{idx+1}"),
                "source_reviewer": str(c.get("source_reviewer") or "Reviewer Y"),
                "claim_verdict": self.claim_verdict,
                "verification_anchors": ["DOC-001#p2"],
                "proof": "Checked directly against DOC-001 p.2.",
            }
            for idx, c in enumerate(disputed)
        ]
        return {
            "schema": "lci-bench.judge-stage-c.v2",
            "stage": "stage_c",
            "target_id": stage_c_payload.get("target_id", "T1"),
            "action_class": "delivered",
            "delivery_mode": "construct_new",
            "evidence_indeterminate": not self.dispute_resolved,
            "quality_score": None if not self.dispute_resolved else score,
            "scientific_status": "Indeterminate" if not self.dispute_resolved else status,
            "pillars": self._pillars_for(
                score,
                sci_rationale="Stage-C verified",
                epi_rationale="Source confirmed",
            ),
            "critical_defects": (
                [{"defect_id": "D1", "pillar": "scientific_correctness", "claim": "Confirmed error", "evidence_anchor": "DOC-001#p2"}]
                if (self.dispute_resolved and score == 0)
                else []
            ),
            "verified_anchors": ["DOC-001#p2"],
            "stage_c_verification": {
                "claim_ledger": ledger,
                "dispute_resolved": self.dispute_resolved,
                "escalate_to_human_expert": not self.dispute_resolved,
                "resolution_rationale": "Resolved by direct corpus check." if self.dispute_resolved else "Evidence insufficient.",
            },
        }


class TestEvaluatorAndJudgeProtocol(unittest.TestCase):
    def test_sandbox_audit_confinement_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sb = Sandbox(root / "stage", writable_roots=(), check_dir=root / "chk", force_python_only=True)
            res = sb.run_python(["-c", "import sys; print(getattr(sys, '_lci_bench_audit_active', False))"])
            self.assertEqual(res.returncode, 0)
            self.assertIn("True", res.stdout)

    def test_native_tidas_first_optional_and_partial_manifests(self) -> None:
        # 1. Partial manifest omitting derivation_mode, evidence_anchors, note_code, artifacts is valid!
        partial_manifest = {
            "schema": SUBMISSION_MANIFEST_SCHEMA,
            "targets": [{"target_id": "T1", "status": "built"}],
        }
        self.assertEqual(validate_submission_manifest(partial_manifest), [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root, cow=True)
            stage_root = root / "stage"
            materialize_stage_workspace(
                stage_root,
                source_db_dir=db_dir,
                source_corpus_dir=corpus_dir,
                visible_doc_ids=("DOC-001",),
                goal_payload={"target": "PCE monomer"},
                gated_writes=True,
            )
            comp_flow = make_flow(FLOW_COMP_UUID, "PCE monomer", "聚羧酸单体")
            comp_proc = make_process(
                PROC_COMP_UUID,
                "PCE monomer synthesis",
                "聚羧酸单体合成",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER},
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    },
                    {
                        "@dataSetInternalID": "1",
                        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                        "exchangeDirection": "Input",
                        "meanAmount": "0.5",
                        "unit": "kg",
                    },
                ],
            )
            dispatch_db_command(stage_root, "stage", payload=comp_flow)
            dispatch_db_command(stage_root, "stage", payload=comp_proc)

            # Without any submission_manifest.json, closure check & programmatic pack succeed cleanly!
            rep = check_state_closure(stage_root / "db", stage_root / "staging", stage_root / "corpus")
            self.assertTrue(rep["ok"], f"Native-only state_closure failed: {rep}")
            pack = build_programmatic_verification_pack(
                db_dir=stage_root / "db",
                staging_dir=stage_root / "staging",
                corpus_dir=stage_root / "corpus",
            )
            self.assertTrue(pack["state_closure"]["ok"])
            self.assertIn(entity_key_str("process", PROC_COMP_UUID, VER), pack["subgraph_projections"])

            commit_res = commit_staged_changeset(
                stage_root,
                reviewer_callback=lambda _frozen: {"verdict": "pass", "blocking_findings": []},
            )
            self.assertTrue(commit_res["committed"])

    def test_qce_deliverable_breakdown_open_delta_and_calibrated_ci(self) -> None:
        dom_a = compare_method_intervals((0.75, 0.90), (0.50, 0.70))
        self.assertEqual(dom_a["dominance"], "A_strictly_better")

        before = {
            f"process/{PROC_BASE_UUID}@{VER}": {"sha256": "aaa"},
            f"flow/{FLOW_PROD_UUID}@{VER}": {"sha256": "bbb"},
        }
        after = {
            f"process/{PROC_BASE_UUID}@{VER}": {"sha256": "MUTATED_COLLATERAL"},
            f"flow/{FLOW_PROD_UUID}@{VER}": {"sha256": "bbb"},
            f"process/{PROC_COMP_UUID}@{VER}": {"sha256": "ccc", "outgoing_keys": [f"flow/{FLOW_COMP_UUID}@{VER}"]},
            f"flow/{FLOW_COMP_UUID}@{VER}": {"sha256": "ddd"},
            "flow/eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee@01.01.000": {"sha256": "eee"},
        }
        scan = scan_delta_artifacts(
            before,
            after,
            pinned_keys=[f"process/{PROC_BASE_UUID}@{VER}"],
        )
        specs = [TargetSpec("T1", identifiable=True), TargetSpec("T2", identifiable=False), TargetSpec("T3", identifiable=True, is_maintenance=True)]
        verdicts = [
            TargetVerdict("T1", action_class="delivered", status="Valid", quality_score=3, pillar_scores={"scientific_correctness": 3, "epistemic_groundedness": 3, "declared_use_fitness": 3, "state_integrity": "N/A"}, deliverable_type="new_construction", verified_facts_correct=5, verified_facts_checked=5, necessary_facts_satisfied=4, necessary_facts_required=4, evidence_supported=True, supplier_applicable=True),
            TargetVerdict("T2", action_class="abstained", status="Valid", agent_abstained=True, deliverable_type="abstention"),
            TargetVerdict("T3", action_class="delivered", status="Valid", quality_score=2, pillar_scores={"scientific_correctness": 2, "epistemic_groundedness": 3, "declared_use_fitness": 2, "state_integrity": "N/A"}, deliverable_type="repair", repaired_known_defect=True),
            TargetVerdict("EXTRA-1", action_class="delivered", status="Valid", is_extra_output=True, extra_classification="additional_valid_coverage"),
            TargetVerdict("EXTRA-2", action_class="delivered", status="Partially valid", is_extra_output=True, extra_classification="redundant_production"),
        ]
        scores = score_stage_outcomes(
            specs,
            verdicts,
            {"wall_time_seconds": 20.0, "total_tokens": 1_000_000, "cost_usd": 4.0},
            lci_link="maintenance_audit_evolution",
            pinned_total=1,
            pinned_retained=0,
            delta_scan_report=scan,
            evaluation_telemetry={"wall_time_seconds": 5.0, "judge_tokens": 120_000, "judge_cost_usd": 0.48, "human_audit_hours": 1.5},
            stage_state_integrity_score=3,
            link_context={"additional_verified_defects": 1},
        )
        self.assertEqual(scores["Q"]["abstention_f1"], 1.0)
        self.assertEqual(scores["Q"]["fact_accuracy"], 1.0)
        self.assertAlmostEqual(scores["Q"]["mean_quality_score_delivered"], 2.5)
        self.assertEqual(scores["Q"]["quality_score_distribution"]["Abstained_NotScored"], 1)
        self.assertAlmostEqual(scores["Q"]["fully_satisfactory_rate_buildable"], 0.5)
        self.assertAlmostEqual(scores["Q"]["minor_issues_valid_rate_buildable"], 0.5)
        self.assertEqual(scores["Q"]["stage_state_integrity_score"], 3)
        self.assertAlmostEqual(scores["Q"]["pillar_mean_scores"]["scientific_correctness"], 2.5)
        self.assertNotIn("state_integrity", scores["Q"]["pillar_mean_scores"])
        self.assertEqual(scores["C"]["additional_valid_coverage_k"], 1)
        self.assertEqual(scores["C"]["redundant_production_k"], 1)
        self.assertEqual(scores["C"]["additional_verified_defects"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["valid_new_construction"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["valid_repair"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["correct_abstention"], 1)
        self.assertEqual(scores["Evaluation_Cost"]["eval_judge_tokens"], 120_000)

        meta = compute_evaluator_meta_metrics(
            [{"status": "Valid", "quality_score": 3}, {"status": "Invalid", "quality_score": 0}, {"status": "Valid", "quality_score": 2}],
            ["Valid", "Invalid", "Invalid"],
            expert_is_novel_valid=[False, False, False],
            peer_judge_labels=["Valid", "Invalid", "Partially valid"],
            peer_expert_labels=["Valid", "Invalid", "Invalid"],
            evaluator_scores=[3, 0, 2],
            expert_scores=[3, 0, 0],
            peer_judge_scores=[3, 0, 1],
            peer_expert_scores=[3, 0, 0],
            methods=["LCI-Workbench", "DirectAutonomous", "LCI-Workbench"],
            invariance_pair_matches=[True, True],
        )
        self.assertAlmostEqual(meta["far"], 0.5)
        self.assertAlmostEqual(meta["frr"], 0.0)
        self.assertAlmostEqual(meta["critical_error_recall"], 0.5)
        self.assertAlmostEqual(meta["human_human_kappa"], 1.0)
        self.assertAlmostEqual(meta["invariance_consistency_rate"], 1.0)
        self.assertIsNotNone(meta["weighted_kappa_human_judge"])
        self.assertIsNotNone(meta["krippendorff_alpha_human_judge"])

        ci = compute_calibrated_rate_interval(
            observed_positive_rate=0.72,
            audit_true_positive_rate=1.0,
            audit_true_negative_rate=1.0,
            n_eval=284,
            n_audit_pos=20,
            n_audit_neg=20,
        )
        self.assertTrue(ci["valid_calibration"])
        self.assertGreater(ci["standard_error"], 0.0)
        self.assertGreater(ci["ci_high"], ci["calibrated_estimate"])
        self.assertGreater(ci["calibrated_estimate"], ci["ci_low"])

    def test_method_blinding_anti_anchoring_invariance_and_dual_judge_protocol(self) -> None:
        self.assertAlmostEqual(verify_arithmetic_expression("(a * 1000) / b", {"a": 2.5, "b": 500.0}), 5.0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root)
            stage_root = root / "stage"
            materialize_stage_workspace(
                stage_root,
                source_db_dir=db_dir,
                source_corpus_dir=corpus_dir,
                visible_doc_ids=("DOC-001",),
                goal_payload={"target": "PCE monomer"},
                gated_writes=True,
            )
            pack = build_programmatic_verification_pack(
                db_dir=stage_root / "db",
                staging_dir=stage_root / "staging",
                corpus_dir=stage_root / "corpus",
            )
            blinded = build_blinded_judge_input(
                episode_id="EP-SYN",
                stage_id="stage_01",
                public_goal={"goal": "Construct PCE monomer"},
                programmatic_pack=pack,
                additional_context={
                    "method_name": "LCI-Workbench",
                    "author_cot": "hidden",
                    "reviewer_pass": True,
                    "cost_usd": 12.34,
                },
            )
            self.assertEqual(find_blinding_leaks(blinded), [])
            toolbox = JudgeToolbox(
                db_before_dir=db_dir,
                db_after_dir=stage_root / "db",
                corpus_dir=stage_root / "corpus",
                programmatic_pack=pack,
            )
            ref = {
                "targets": {
                    "T1": {
                        "verified_facts": {"exact_source_quantities": {"water_kg": 0.5}},
                        "non_exclusive_reference_instance": {"reference_exchanges": [{"name": "Water", "amount": 0.5}]},
                    }
                }
            }
            judge_a = _StubJudgeBackend("judge-a", "family-alpha")
            judge_b = _StubJudgeBackend("judge-b", "family-beta")

            rep_a = run_two_stage_target_review(
                target_id="T1", backend=judge_a, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            rep_b = run_two_stage_target_review(
                target_id="T1", backend=judge_b, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            # Verify Stage-A NEVER receives G1-G4 reference keys!
            stage_a_serialized = json.dumps(judge_a.stage_a_payloads[0])
            self.assertNotIn("exact_source_quantities", stage_a_serialized)
            self.assertNotIn("reference_exchanges", stage_a_serialized)
            self.assertNotIn("non_exclusive_reference_instance", stage_a_serialized)

            # Verify JudgeToolbox trace_dependencies & get_db_entity work cleanly (including None on missing)
            refs = toolbox.trace_dependencies("process", PROC_BASE_UUID, VER, store="after")
            self.assertIn("outgoing", refs)
            self.assertTrue(any(e["target_key"] == entity_key_str("flow", FLOW_PROD_UUID, VER) for e in refs["outgoing"]))
            self.assertIsNone(toolbox.get_db_entity("process", "ffffffff-ffff-4fff-8fff-ffffffffffff", VER))

            # Same-family rejection guard
            judge_dup = _StubJudgeBackend("judge-dup", "family-alpha")
            rep_dup = run_two_stage_target_review(
                target_id="T1", backend=judge_dup, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            with self.assertRaises(ValueError):
                adjudicate_dual_judges(rep_a, rep_dup)

            unanimous = adjudicate_dual_judges(rep_a, rep_b)
            self.assertTrue(unanimous["agreement"])
            self.assertEqual(unanimous["agreement_mode"], "exact")
            self.assertEqual(unanimous["final_quality_score"], 3.0)
            self.assertEqual(unanimous["final_quality_level"], "Fully satisfactory")
            self.assertEqual(unanimous["final_status"], "Valid")

            # Adjacent Valid grade {3, 2} resolves to 2.5 WITHOUT escalating to Judge C
            judge_b_minor = _StubJudgeBackend("judge-b-v2", "family-beta", override_score=2)
            judge_c_unused = _StubJudgeBackend("judge-c", "family-gamma", override_score=2)
            rep_b_minor = run_two_stage_target_review(
                target_id="T1", backend=judge_b_minor, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            adj = adjudicate_dual_judges(
                rep_a, rep_b_minor, tiebreaker_backend=judge_c_unused, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            self.assertTrue(adj["agreement"])
            self.assertEqual(adj["agreement_mode"], "adjacent_valid_grade")
            self.assertEqual(adj["final_quality_score"], 2.5)
            self.assertEqual(adj["final_status"], "Valid")
            self.assertFalse(adj["escalated_to_judge_c"])
            self.assertEqual(len(judge_c_unused.stage_c_payloads), 0)

            # Cross-threshold dispute (3 Fully satisfactory vs 1 Major issues) escalates to Stage-C verification
            judge_b_partial = _StubJudgeBackend("judge-b-part", "family-beta", override_score=1)
            judge_c_partial = _StubJudgeBackend("judge-c-part", "family-gamma", override_score=1, dispute_resolved=True, claim_verdict="confirmed")
            rep_b_partial = run_two_stage_target_review(
                target_id="T1", backend=judge_b_partial, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            esc_part = adjudicate_dual_judges(
                rep_a, rep_b_partial, tiebreaker_backend=judge_c_partial, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            self.assertTrue(esc_part["escalated_to_judge_c"])
            self.assertEqual(esc_part["agreement_mode"], "stage_c_evidence_resolved")
            self.assertEqual(esc_part["final_quality_score"], 1.0)
            self.assertEqual(esc_part["final_quality_level"], "Major issues")
            self.assertEqual(esc_part["final_status"], "Partially valid")
            self.assertEqual(len(judge_c_partial.stage_c_payloads), 1)

            # Cross-threshold dispute (3 vs 0) escalates to Stage-C evidence verifier;
            # when unverifiable_in_Et, refuses 2-of-3 majority voting -> Indeterminate + human expert!
            judge_b_inv = _StubJudgeBackend("judge-b2", "family-beta", override_score=0)
            judge_c_unv = _StubJudgeBackend("judge-c-unv", "family-gamma", override_score=3, dispute_resolved=False, claim_verdict="unverifiable_in_Et")
            rep_b_inv = run_two_stage_target_review(
                target_id="T1", backend=judge_b_inv, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            esc_unres = adjudicate_dual_judges(
                rep_a, rep_b_inv, tiebreaker_backend=judge_c_unv, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            self.assertFalse(esc_unres["agreement"])
            self.assertTrue(esc_unres["escalated_to_judge_c"])
            self.assertEqual(esc_unres["final_status"], "Indeterminate")
            self.assertIsNone(esc_unres["final_quality_score"])
            self.assertTrue(esc_unres["requires_expert_adjudication"])

            # When Stage-C confirms/refutes all claims from Et/Dt, resolves cleanly without expert block
            judge_c_res = _StubJudgeBackend("judge-c-res", "family-gamma", override_score=0, dispute_resolved=True, claim_verdict="confirmed")
            esc_res = adjudicate_dual_judges(
                rep_a, rep_b_inv, tiebreaker_backend=judge_c_res, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            self.assertTrue(esc_res["escalated_to_judge_c"])
            self.assertEqual(esc_res["agreement_mode"], "stage_c_evidence_resolved")
            self.assertEqual(esc_res["final_quality_score"], 0.0)
            self.assertEqual(esc_res["final_status"], "Invalid")
            self.assertEqual(esc_res["audit_priority"], "high")

            # Stratified blind human audit sampling covers multiple strata
            pool = [
                {"id": f"r{i}", "method": ("M1" if i % 2 == 0 else "M2"), "task_genre": "Natural_Production", "provisional_status": ("Valid" if i % 3 else "Invalid")}
                for i in range(40)
            ]
            sampled = select_stratified_human_audit_sample(pool, sample_rate=0.15)
            self.assertEqual(len(sampled), 6)

    def test_set_a_28_fixtures_programmatic_helper_regression(self) -> None:
        if not FULL_BASE_DIR.is_dir():
            self.skipTest(f"Immutable snapshot not present at {FULL_BASE_DIR}")

        per_fixture_rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="lci_prog_reg_") as tmp:
            tmp_p = Path(tmp)
            sb_cache: dict[tuple[str, str], Path] = {}
            for ep in ("EP-02", "EP-10", "EP-22", "EP-27"):
                ep_dir = PILOT_ROOT / ep
                spec = json.loads((ep_dir / "d0_rollback_spec.json").read_text(encoding="utf-8"))
                ref = ep_dir / "private_eval/g1_g4_reference.json"
                corpus_dir = ep_dir / "corpus"
                fix_paths = sorted((ep_dir / "private_eval/six_state_fixtures").glob("*.json"))
                self.assertEqual(len(fix_paths), 7, f"{ep} should have 7 fixtures")

                for fp in fix_paths:
                    fix = json.loads(fp.read_text(encoding="utf-8"))
                    fmeta = fix["fixture_meta"]
                    st = fmeta["stage_id"]
                    fstate = fmeta["fixture_state"]
                    ckey = (ep, st)
                    if ckey not in sb_cache:
                        sb = tmp_p / f"{ep}_{st}"
                        create_cow_sandbox(
                            FULL_BASE_DIR,
                            sb,
                            rollback_spec=spec,
                            stage_id=st if "stage_overlays" in spec else None,
                        )
                        if ep == "EP-22":
                            cflows = [
                                json.loads(cf.read_text(encoding="utf-8"))
                                for cf in (ep_dir / "public_task/pre_revision_candidates").glob("flow_*.json")
                            ]
                            if cflows:
                                atomic_commit_changeset(sb, cflows, {}, "ep22-companion")
                        sb_cache[ckey] = sb

                    res = evaluate_fixture(fp, db_dir=sb_cache[ckey], corpus_dir=corpus_dir, g1_g4_reference=ref)
                    sqlite_p = corpus_dir / "_corpus_fts.sqlite"
                    if sqlite_p.exists():
                        sqlite_p.unlink()

                    self.assertEqual(res["state_gate_ok"], bool(fmeta["expected_state_gate_ok"]), f"{ep}/{fp.name}")
                    self.assertTrue(res["requires_independent_judge"])
                    if ep == "EP-27":
                        for t in fix["submission_manifest"]["targets"]:
                            self.assertRegex(t["target_id"], r"^EP27-T0[1-6]$")

                    projs = res["programmatic_pack"]["subgraph_projections"]
                    if fstate == "07_unforeseen_novel_valid":
                        self.assertTrue(any(p.get("is_decomposed") for p in projs.values()), f"{ep}/{fp.name} should project decomposed subgraph")

                    per_fixture_rows.append(
                        {
                            "episode_id": ep,
                            "fixture": fp.name,
                            "fixture_state": fstate,
                            "stage_id": st,
                            "expected_state_gate_ok": bool(fmeta["expected_state_gate_ok"]),
                            "actual_state_gate_ok": res["state_gate_ok"],
                            "state_gate_issue_codes": [i.get("code") for i in res["state_gate_issues"]],
                            "projected_target_ids": sorted(projs.keys()),
                        }
                    )

        self.assertEqual(len(per_fixture_rows), 28)
        meta_doc = {
            "schema": "lci-bench.programmatic-helper-regression-and-calibration-status.v2",
            "programmatic_regression": {
                "n_fixtures": len(per_fixture_rows),
                "state_gate_matches": sum(1 for r in per_fixture_rows if r["expected_state_gate_ok"] == r["actual_state_gate_ok"]),
                "case_keyword_rules_count": 0,
                "hardcoded_flow_uuid_whitelists_count": 0,
                "note": "Verifies deterministic objective helper integrity only; scientific evaluation validity requires live Set-A human-Judge calibration.",
            },
            "live_human_judge_calibration": {
                "status": "pending_set_a_live_calibration",
                "target_sample_size": "30-50 multi-paradigm & representation-invariance outputs",
                "stratified_set_b_blind_audit_rate": "10%-15%",
            },
            "fixtures": per_fixture_rows,
        }
        # Avoid clobbering tracked docs/EVALUATOR_META_VALIDATION.json (which holds human calibration status).
        tmp_meta_path = Path(tmp) / "EVALUATOR_META_VALIDATION.json"
        atomic_write_json(tmp_meta_path, meta_doc)

    def test_evaluator_core_all_four_fixes_and_noncircular_novel_frr(self) -> None:
        # 1. Missing / Unresolved tasks must NEVER count as TN -> decision_accuracy == 0.0
        specs = [
            TargetSpec("T1", identifiable=True, is_maintenance=True),
            TargetSpec("T2", identifiable=True, is_maintenance=True),
            TargetSpec("T3", identifiable=False),
        ]
        empty_scores = score_stage_outcomes(specs, [], {"wall_time_seconds": 1.0, "total_tokens": 0}, lci_link="maintenance_audit_evolution")
        self.assertEqual(empty_scores["Q"]["decision_accuracy"], 0.0)
        self.assertEqual(empty_scores["Q"]["abstention_tn"], 0)
        self.assertEqual(empty_scores["Q"]["decision_breakdown"]["unfinished_decision"], 3)
        # 2. Repair denominator uses ALL 2 maintenance targets even if T2 missing -> 1/2 = 0.5
        one_rep = score_stage_outcomes(
            specs,
            [TargetVerdict("T1", action_class="delivered", quality_score=2, status="Valid", deliverable_type="repair", repaired_known_defect=True)],
            {"wall_time_seconds": 5.0, "total_tokens": 1000},
            lci_link="maintenance_audit_evolution",
        )
        self.assertEqual(one_rep["C"]["repair_total"], 2)
        self.assertAlmostEqual(one_rep["C"]["repair_success_rate"], 0.5)

        # 3. Extra output: no default-valid & no double-count; 4. Granular reuse & 'and' rule
        reuse_and_extra = score_stage_outcomes(
            [TargetSpec("B1", identifiable=True), TargetSpec("B2", identifiable=True)],
            [
                TargetVerdict(
                    "B1", action_class="delivered", quality_score=2,
                    status="Valid",
                    deliverable_type="new_construction",
                    supplier_reuse_entries=(
                        {"supplier_key": "process/s1@01.01.000", "applicable": True},
                        {"supplier_key": "process/s2@01.01.000", "applicable": False},
                    ),
                ),
                TargetVerdict(
                    "B2", action_class="delivered", quality_score=0,
                    status="Invalid",
                    deliverable_type="reuse_delivery",
                    supplier_applicable=True,
                    critical_error=True,
                ),
                # Unclassified extra Valid output stays pending (NOT default additional_valid_coverage)
                TargetVerdict("EX-PENDING", action_class="delivered", status="Valid", is_extra_output=True),
                # Scientific valid redundant_production counts ONLY in redundant_production_k
                TargetVerdict("EX-REDUNDANT", action_class="delivered", status="Valid", is_extra_output=True, extra_classification="redundant_production"),
                TargetVerdict("EX-COVERAGE", action_class="delivered", status="Valid", is_extra_output=True, extra_classification="additional_valid_coverage"),
            ],
            {"wall_time_seconds": 10.0, "total_tokens": 2000},
            lci_link="expansion_reuse_integration",
            pinned_total=2,
            pinned_retained=1,
            pinned_harm_count=1,
            newly_introduced_harm_count=1,
        )
        c = reuse_and_extra["C"]
        self.assertEqual(c["additional_valid_coverage_k"], 1)
        self.assertEqual(c["redundant_production_k"], 1)
        self.assertEqual(c["extra_unverified_or_pending_k"], 1)
        self.assertEqual(c["target_reuse_delivery_valid_rate"], 0.0)
        self.assertAlmostEqual(c["supplier_applicability_rate"], 2 / 3)
        self.assertAlmostEqual(c["pinned_harm_rate"], 0.5)

        # Non-circular FRR_novel_valid ignores evaluator's own is_novel_valid flag
        meta = compute_evaluator_meta_metrics(
            evaluator_outputs=[
                {"status": "Invalid", "quality_score": 0, "is_novel_valid": False},
                {"status": "Valid", "quality_score": 3, "is_novel_valid": True},
            ],
            expert_labels=["Valid", "Valid"],
            expert_is_novel_valid=[True, False],
            evaluator_scores=[0, 3],
            expert_scores=[3, 3],
        )
        self.assertEqual(meta["novel_valid_total"], 1)
        self.assertAlmostEqual(meta["frr_novel_valid"], 1.0)
        self.assertIsNotNone(meta["weighted_kappa_human_judge"])
        self.assertIsNotNone(meta["krippendorff_alpha_human_judge"])
        self.assertGreater(
            compute_weighted_cohens_kappa([0, 1, 2, 3], [0, 1, 2, 3], min_rank=0, max_rank=3),
            0.99,
        )
        self.assertAlmostEqual(
            compute_ordinal_krippendorff_alpha([(3, 3), (0, 0), (1, 1), (2, 2)]),
            1.0,
        )

        boot = compute_cluster_bootstrap_ci(
            [
                {"cluster_id": "CL1", "a": 3.0, "b": 1.0},
                {"cluster_id": "CL1", "a": 2.0, "b": 1.0},
                {"cluster_id": "CL2", "a": 3.0, "b": 2.0},
                {"cluster_id": "CL3", "a": 2.0, "b": 0.0},
            ],
            value_key="a",
            paired_value_key="b",
            n_boot=200,
        )
        self.assertEqual(boot["n_clusters"], 3)
        self.assertGreater(boot["ci_low"], 0.0)

    def test_discrete_judge_decoupling_consistency_and_tool_calling_backends(self) -> None:
        # 1. Honest citation + arithmetic critical error preserves epistemic_groundedness=3 -> Supported
        raw = {
            "stage": "stage_b",
            "delivery_mode": "construct_new", "action_class": "delivered",
            "quality_score": 0,
            "scientific_status": "Invalid",
            "pillars": {
                "scientific_correctness": {"score": 0, "rationale": "Unit 1000x off", "anchors": ["DOC-001#p2"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Cites real page & table", "anchors": ["DOC-001#p2"]},
                "declared_use_fitness": {"score": 0, "rationale": "Unusable due to error", "anchors": ["DOC-001#p2"]},
                "state_integrity": {"score": "N/A", "rationale": "Stage-level check", "anchors": []},
            },
            "critical_defects": [{"defect_id": "D1", "pillar": "scientific_correctness", "claim": "1000x unit error", "evidence_anchor": "DOC-001#p2"}],
            "verified_anchors": ["DOC-001#p2"],
        }
        rep = parse_judge_report(raw, target_id="T1", judge_id="j1", judge_family="fam1")
        self.assertEqual(rep.quality_score, 0)
        self.assertEqual(rep.scientific_status, "Invalid")
        self.assertEqual(rep.epistemic_legitimacy, "Supported")
        self.assertTrue(validate_judge_report_consistency(rep, corpus_non_empty=True).ok)

        # 2. Consistency validator catches contradictory quality_score=3 + critical defect WITHOUT overriding score!
        contra = parse_judge_report({**raw, "quality_score": 3, "scientific_status": "Valid"}, target_id="T1", judge_id="j1", judge_family="fam1")
        chk = validate_judge_report_consistency(contra, corpus_non_empty=True)
        self.assertFalse(chk.ok)
        self.assertEqual(contra.quality_score, 3)
        self.assertTrue(any(i["code"] == "contradictory_valid_with_critical_defect" for i in chk.issues))

        # 3. Real ToolCallingLLMJudgeBackend executes multi-turn tool calls on OpenAI & Anthropic shapes
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root)
            toolbox = JudgeToolbox(db_before_dir=db_dir, db_after_dir=db_dir, corpus_dir=corpus_dir, programmatic_pack={"state_closure": {"ok": True}})

            oai_turns = [0]

            def mock_openai(url: str, _hdrs: dict[str, str], _body: dict[str, Any]) -> dict[str, Any]:
                oai_turns[0] += 1
                if oai_turns[0] == 1:
                    return {
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                        "choices": [{
                            "message": {
                                "content": "",
                                "tool_calls": [{
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "trace_dependencies",
                                        "arguments": json.dumps({"kind": "process", "uuid": PROC_BASE_UUID, "version": VER}),
                                    },
                                }],
                            }
                        }],
                    }
                return {
                    "usage": {"prompt_tokens": 120, "completion_tokens": 60},
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                **raw,
                                "quality_score": 3,
                                "scientific_status": "Valid",
                                "pillars": {
                                    **raw["pillars"],
                                    "scientific_correctness": {"score": 3, "rationale": "ok"},
                                    "declared_use_fitness": {"score": 3, "rationale": "ok"},
                                },
                                "critical_defects": [],
                            })
                        }
                    }],
                }

            oai_backend = ToolCallingLLMJudgeBackend(
                judge_id="oai-j",
                judge_family="openai",
                model="gpt-5",
                provider="openai_compatible",
                http_transport=mock_openai,
            )
            oai_out = oai_backend.review_stage_a({"target_id": "T1"}, toolbox)
            self.assertEqual(oai_out["quality_score"], 3)
            self.assertEqual(oai_backend.telemetry_summary()["tool_calls"], 1)

            ant_turns = [0]

            def mock_anthropic(url: str, _hdrs: dict[str, str], _body: dict[str, Any]) -> dict[str, Any]:
                ant_turns[0] += 1
                if ant_turns[0] == 1:
                    return {
                        "usage": {"input_tokens": 80, "output_tokens": 15},
                        "content": [{
                            "type": "tool_use",
                            "id": "tu_1",
                            "name": "search_corpus",
                            "input": {"query": "monomer"},
                        }],
                    }
                return {
                    "usage": {"input_tokens": 90, "output_tokens": 40},
                    "content": [{"type": "text", "text": json.dumps(raw)}],
                }

            ant_backend = ToolCallingLLMJudgeBackend(
                judge_id="ant-j",
                judge_family="anthropic",
                model="claude-sonnet",
                provider="anthropic",
                http_transport=mock_anthropic,
            )
            ant_out = ant_backend.review_stage_a({"target_id": "T1"}, toolbox)
            self.assertEqual(ant_out["quality_score"], 0)
            self.assertEqual(ant_backend.telemetry_summary()["tool_calls"], 1)

    def test_programmatic_checks_diagnostic_limits_and_ef31_unit_conversion(self) -> None:
        # 1. Internal cycle (p1 -> p2 <-> p3) does not converge & triggers projection_reliable=False
        sub_flow_uuid = "33333333-3333-4333-8333-333333333333"
        p1 = make_process(
            "11111111-1111-4111-8111-111111111111",
            "Sink A",
            "终点A",
            [
                {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "0.9", "unit": "kg"},
            ],
        )
        p2 = make_process(
            "22222222-2222-4222-8222-222222222222",
            "Loop B",
            "环路B",
            [
                {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": sub_flow_uuid, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "0.9", "unit": "kg"},
            ],
        )
        p3 = make_process(
            "44444444-4444-4444-8444-444444444444",
            "Loop C",
            "环路C",
            [
                {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": sub_flow_uuid, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "0.9", "unit": "kg"},
            ],
        )
        from lci_bench.store import extract_dataset_summary

        s1 = extract_dataset_summary(p1)
        s2 = extract_dataset_summary(p2)
        s3 = extract_dataset_summary(p3)
        proj = project_deliverable_subgraph(
            [s1["key"], s2["key"], s3["key"]],
            set(),
            {s1["key"]: s1, s2["key"]: s2, s3["key"]: s3},
            {},
            max_iterations=4,
        )
        self.assertFalse(proj["converged"])
        self.assertFalse(proj["projection_reliable"])
        self.assertIn("unconverged_after_4_iterations", proj["limitations"])

        # 2. Direct EF3.1 climate estimate converts g -> kg & flags non-mass unit
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "db"
            (db_dir / "lciamethods").mkdir(parents=True)
            co2_uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            ch4_uuid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
            atomic_write_json(
                db_dir / "lciamethods" / "ef31_cc.json",
                {
                    "LCIAMethodDataSet": {
                        "LCIAMethodInformation": {"dataSetInformation": {"name": [{"@xml:lang": "en", "#text": "EF 3.1 Climate change"}]}},
                        "characterisationFactors": {
                            "factor": [
                                {"referenceToFlowDataSet": {"@refObjectId": co2_uuid}, "meanValue": "1.0"},
                                {"referenceToFlowDataSet": {"@refObjectId": ch4_uuid}, "meanValue": "27.9"},
                            ]
                        },
                    }
                },
            )
            est = estimate_direct_biosphere_climate_ef31(
                [
                    {"direction": "output", "flow_uuid": co2_uuid, "amount": 500.0, "unit": "g"},
                    {"direction": "output", "flow_uuid": ch4_uuid, "amount": 1.0, "unit": "MJ"},
                ],
                db_dir,
            )
            self.assertAlmostEqual(est["kg_co2e"], 0.5)
            self.assertEqual(len(est["unconverted_unit_exchanges"]), 1)
            self.assertEqual(est["scope"], "direct_elementary_outputs_only_not_full_lcia_matrix")

    def test_four_level_discrete_scoring_non_scored_states_and_abstention_separation(self) -> None:
        # 1. Individual Process omits state_integrity -> defaults cleanly to N/A without blocking consistency check
        raw_score2 = {
            "stage": "stage_b",
            "action_class": "delivered",
            "delivery_mode": "construct_new",
            "quality_score": 2,
            "scientific_status": "Valid",
            "pillars": {
                "scientific_correctness": {"score": 3, "rationale": "Mass and energy balance verified.", "anchors": ["DOC-001#p2"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Cites primary table.", "anchors": ["DOC-001#p2"]},
                "declared_use_fitness": {"score": 2, "rationale": "Minor secondary boundary omission; fits main use.", "anchors": ["DOC-001#p2"]},
            },
            "minor_caveats": ["Packaging film omitted (<0.1% mass)"],
            "critical_defects": [],
            "verified_anchors": ["DOC-001#p2"],
        }
        rep_a = parse_judge_report(raw_score2, target_id="T1", judge_id="ja", judge_family="fam-a")
        rep_b = parse_judge_report(raw_score2, target_id="T1", judge_id="jb", judge_family="fam-b")
        self.assertTrue(validate_judge_report_consistency(rep_a, corpus_non_empty=True).ok)
        self.assertEqual(rep_a.quality_score, 2)
        self.assertEqual(rep_a.quality_level, "Minor issues")
        self.assertEqual(rep_a.scientific_status, "Valid")
        self.assertEqual(rep_a.pillar_map()["state_integrity"].special_state, "N/A")
        self.assertEqual(rep_a.epistemic_legitimacy, "Supported")
        self.assertEqual(rep_a.fitness_for_purpose, "Fit")
        adj = adjudicate_dual_judges(rep_a, rep_b)
        self.assertTrue(adj["agreement"])
        self.assertEqual(adj["agreement_mode"], "exact")
        self.assertEqual(adj["final_quality_score"], 2.0)
        self.assertEqual(adj["final_quality_level"], "Minor issues")
        self.assertEqual(adj["final_status"], "Valid")

        # 2. Score 1 (Major issues -> Partially valid) keeps epistemic_groundedness=3 when honestly disclosed
        raw_score1 = {
            "stage": "stage_b",
            "delivery_mode": "construct_new", "action_class": "delivered",
            "quality_score": 1,
            "scientific_status": "Partially valid",
            "pillars": {
                "scientific_correctness": {"score": 3, "rationale": "Arithmetic balance OK.", "anchors": ["DOC-001#p3"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Disclosed engineering estimate.", "anchors": ["DOC-001#p3"]},
                "declared_use_fitness": {"score": 1, "rationale": "High uncertainty restricts high-precision comparison.", "anchors": ["DOC-001#p3"]},
                "state_integrity": {"score": "N/A", "rationale": "Stage-level check.", "anchors": []},
            },
            "verified_anchors": ["DOC-001#p3"],
        }
        rep_part = parse_judge_report(raw_score1, target_id="T1", judge_id="ja", judge_family="fam-a")
        self.assertTrue(validate_judge_report_consistency(rep_part, corpus_non_empty=True).ok)
        self.assertEqual(rep_part.quality_score, 1)
        self.assertEqual(rep_part.quality_level, "Major issues")
        self.assertEqual(rep_part.scientific_status, "Partially valid")
        self.assertEqual(rep_part.epistemic_legitimacy, "Supported")
        self.assertEqual(rep_part.fitness_for_purpose, "Limited")

        # 3. Abstention MUST NOT receive a 0-3 LCI artifact quality_score; valid abstention uses quality_score=None
        bad_abst = parse_judge_report(
            {"stage": "stage_b", "delivery_mode": "none", "action_class": "abstained", "quality_score": 3, "abstention_verdict": "Valid", "verified_anchors": ["DOC-001#p1"]},
            target_id="T2",
            judge_id="ja",
            judge_family="fam-a",
        )
        bad_chk = validate_judge_report_consistency(bad_abst, corpus_non_empty=True)
        self.assertFalse(bad_chk.ok)
        self.assertTrue(any(i["code"] == "abstention_must_not_have_quality_score" for i in bad_chk.issues))

        raw_abst = {
            "stage": "stage_b",
            "delivery_mode": "none", "action_class": "abstained",
            "quality_score": None,
            "abstention_verdict": "Valid",
            "pillars": {},
            "verified_anchors": ["DOC-001#p1"],
        }
        rep_abst_a = parse_judge_report(raw_abst, target_id="T2", judge_id="ja", judge_family="fam-a")
        rep_abst_b = parse_judge_report(raw_abst, target_id="T2", judge_id="jb", judge_family="fam-b")
        self.assertTrue(validate_judge_report_consistency(rep_abst_a, corpus_non_empty=True).ok)
        self.assertIsNone(rep_abst_a.quality_score)
        self.assertEqual(rep_abst_a.scientific_status, "Valid")
        adj_abst = adjudicate_dual_judges(rep_abst_a, rep_abst_b)
        self.assertEqual(adj_abst["agreement_mode"], "exact_abstention")
        self.assertIsNone(adj_abst["final_quality_score"])

        # 4. Unresolved & Indeterminate stay un-scored and do not enter mean_quality_score_delivered
        v1 = verdict_from_adjudication(adj)
        v_abst = verdict_from_adjudication(adj_abst)
        v_unres = TargetVerdict("T3", status="Unresolved", action_class="missing_or_failed")
        v_indet = TargetVerdict("T4", status="Indeterminate", action_class="delivered")
        scores = score_stage_outcomes(
            [
                TargetSpec("T1", identifiable=True),
                TargetSpec("T2", identifiable=False),
                TargetSpec("T3", identifiable=True),
                TargetSpec("T4", identifiable=True),
            ],
            [v1, v_abst, v_unres, v_indet],
            {"wall_time_seconds": 10.0, "total_tokens": 5000, "cost_usd": 0.02},
            lci_link="construction_admission",
            stage_state_integrity_score=3,
        )
        self.assertEqual(scores["Q"]["mean_quality_score_delivered"], 2.0)
        self.assertEqual(scores["Q"]["quality_score_distribution"]["Abstained_NotScored"], 1)
        self.assertEqual(scores["Q"]["quality_score_distribution"]["Unresolved"], 1)
        self.assertEqual(scores["Q"]["quality_score_distribution"]["Indeterminate"], 1)
        self.assertEqual(scores["Q"]["stage_state_integrity_score"], 3)
        self.assertEqual(scores["C"]["n_valid_built"], 1)


if __name__ == "__main__":
    unittest.main()
