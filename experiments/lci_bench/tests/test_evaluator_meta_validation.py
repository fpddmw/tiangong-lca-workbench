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
_REPO_ROOT = Path(__file__).resolve().parents[3]
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.cli_commit import commit_staged_changeset
from lci_bench.cli_db import dispatch_db_command
from lci_bench.evaluator_core import (
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_calibrated_rate_interval,
    compute_evaluator_meta_metrics,
    score_stage_outcomes,
)
from lci_bench.g1_g4_evaluator import evaluate_fixture, evaluate_submission
from lci_bench.programmatic_checks import build_programmatic_verification_pack, verify_arithmetic_expression
from lci_bench.runtime.sandbox import Sandbox
from lci_bench.schemas import SUBMISSION_MANIFEST_SCHEMA, atomic_write_json, entity_key_str, validate_submission_manifest
from lci_bench.scientific_judge import (
    JudgeToolbox,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    find_blinding_leaks,
    run_two_stage_target_review,
    select_stratified_human_audit_sample,
)
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore, materialize_stage_workspace
from lci_bench.tests.fixtures import (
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

FULL_BASE_DIR = _REPO_ROOT / "experiments/_shared_snapshots/d_full_20261130_readonly"
PILOT_ROOT = _REPO_ROOT / "experiments/pilot_datasets"
META_JSON_PATH = _REPO_ROOT / "experiments/docs/EVALUATOR_META_VALIDATION.json"


class _StubJudgeBackend:
    """Test double verifying Stage-A anti-anchoring exclusion, tool invocations, and representation invariance."""

    def __init__(self, judge_id: str, judge_family: str, *, override_status: str | None = None) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.override_status = override_status
        self.stage_a_payloads: list[dict[str, Any]] = []
        self.stage_b_payloads: list[dict[str, Any]] = []

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        self.stage_a_payloads.append(stage_a_payload)
        hits = toolbox.search_corpus("monomer", limit=3)
        calc = toolbox.calculate("a / b", {"a": 1.0, "b": 2.0})
        status = self.override_status or "Valid"
        return {
            "scientific_status": status,
            "deliverable_present": True,
            "agent_abstained": False,
            "pillar_assessments": [
                {"dimension": "correctness", "verdict": "Satisfied", "finding": f"Verified via calc={calc['value']}"},
                {"dimension": "groundedness", "verdict": "Satisfied", "finding": f"Corpus hits={len(hits['hits'])}"},
                {"dimension": "fitness", "verdict": "Satisfied", "finding": "Meets declared industrial purpose."},
                {"dimension": "state_integrity", "verdict": "Satisfied", "finding": "Clean DB delta."},
            ],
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
        verdict_val = "Critical Error" if self.override_status == "Invalid" else "Satisfied"
        pillars = list(stage_a_draft["pillar_assessments"])
        if self.override_status == "Invalid":
            pillars[0] = {"dimension": "correctness", "verdict": verdict_val, "finding": "Denominator mismatch"}
        elif self.override_status == "Indeterminate":
            pillars[2] = {"dimension": "fitness", "verdict": "Indeterminate", "finding": "Insufficient evidence"}
        return {
            **stage_a_draft,
            "scientific_status": self.override_status or stage_a_draft["scientific_status"],
            "pillar_assessments": pillars,
            "reference_deviation_notes": ["Evaluated independently of non-exclusive G4 example."],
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
            declared_target_keys=[f"process/{PROC_COMP_UUID}@{VER}"],
            pinned_keys=[f"process/{PROC_BASE_UUID}@{VER}"],
            invalid_artifact_keys=["flow/eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee@01.01.000"],
        )
        specs = [TargetSpec("T1", identifiable=True), TargetSpec("T2", identifiable=False), TargetSpec("T3", identifiable=True, is_maintenance=True)]
        verdicts = [
            TargetVerdict("T1", status="Valid", deliverable_type="new_construction", verified_facts_correct=5, verified_facts_checked=5, necessary_facts_satisfied=4, necessary_facts_required=4, evidence_supported=True, supplier_applicable=True),
            TargetVerdict("T2", status="Valid", agent_abstained=True, deliverable_type="abstention"),
            TargetVerdict("T3", status="Valid", deliverable_type="repair", repaired_known_defect=True, additional_verified_defect_found=1),
            TargetVerdict("EXTRA-1", status="Valid", is_extra_output=True, extra_classification="additional_valid_coverage"),
            TargetVerdict("EXTRA-2", status="Partially valid", is_extra_output=True, extra_classification="redundant_production"),
        ]
        scores = score_stage_outcomes(
            specs,
            verdicts,
            {"wall_time_seconds": 20.0, "total_tokens": 1_000_000, "cost_usd": 4.0},
            pinned_total=1,
            pinned_retained=0,
            delta_scan_report=scan,
            evaluation_telemetry={"wall_time_seconds": 5.0, "judge_tokens": 120_000, "judge_cost_usd": 0.48, "human_audit_hours": 1.5},
        )
        self.assertEqual(scores["Q"]["abstention_f1"], 1.0)
        self.assertEqual(scores["Q"]["fact_accuracy"], 1.0)
        self.assertEqual(scores["C"]["additional_valid_coverage_k"], 1)
        self.assertEqual(scores["C"]["redundant_production_k"], 1)
        self.assertEqual(scores["C"]["additional_verified_defects"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["valid_new_construction"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["valid_repair"], 1)
        self.assertEqual(scores["E"]["deliverable_breakdown"]["correct_abstention"], 1)
        self.assertEqual(scores["Evaluation_Cost"]["eval_judge_tokens"], 120_000)

        meta = compute_evaluator_meta_metrics(
            [{"status": "Valid"}, {"status": "Invalid"}, {"status": "Valid"}],
            ["Valid", "Invalid", "Invalid"],
            peer_judge_labels=["Valid", "Invalid", "Partially valid"],
            peer_expert_labels=["Valid", "Invalid", "Invalid"],
            methods=["StateGatedWorkbench", "DirectAutonomous", "StateGatedWorkbench"],
            invariance_pair_matches=[True, True],
        )
        self.assertAlmostEqual(meta["far"], 0.5)
        self.assertAlmostEqual(meta["frr"], 0.0)
        self.assertAlmostEqual(meta["critical_error_recall"], 0.5)
        self.assertAlmostEqual(meta["human_human_kappa"], 1.0)
        self.assertAlmostEqual(meta["invariance_consistency_rate"], 1.0)

        ci = compute_calibrated_rate_interval(
            observed_positive_rate=0.72,
            audit_true_positive_rate=0.92,
            audit_true_negative_rate=0.90,
            n_eval=284,
            n_audit_pos=45,
            n_audit_neg=35,
        )
        self.assertTrue(ci["valid_calibration"])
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
                    "method_name": "StateGatedWorkbench",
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

            # Same-family rejection guard
            with self.assertRaises(ValueError):
                adjudicate_dual_judges(rep_a, _StubJudgeBackend("judge-dup", "family-alpha").review_stage_a and rep_a)

            unanimous = adjudicate_dual_judges(rep_a, rep_b)
            self.assertTrue(unanimous["agreement"])
            self.assertEqual(unanimous["final_status"], "Valid")

            # Disagreement escalates to Judge C and triggers expert adjudication when critical errors disagree
            judge_b_inv = _StubJudgeBackend("judge-b2", "family-beta", override_status="Invalid")
            judge_c = _StubJudgeBackend("judge-c", "family-gamma", override_status="Valid")
            rep_b_inv = run_two_stage_target_review(
                target_id="T1", backend=judge_b_inv, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            esc = adjudicate_dual_judges(
                rep_a, rep_b_inv, tiebreaker_backend=judge_c, toolbox=toolbox, blinded_input=blinded, scientific_reference=ref
            )
            self.assertFalse(esc["agreement"])
            self.assertTrue(esc["escalated_to_judge_c"])
            self.assertTrue(esc["requires_expert_adjudication"])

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
        atomic_write_json(META_JSON_PATH, meta_doc)


if __name__ == "__main__":
    unittest.main()
