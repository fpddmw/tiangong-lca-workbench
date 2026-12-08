"""Unit tests & 28-fixture quantitative meta-validation for the Six-State G1-G4 Evaluator (P0-08, P0-09, P1-13)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

_EXP_DIR = str(Path(__file__).resolve().parents[2])
_REPO_ROOT = Path(__file__).resolve().parents[3]
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.evaluator_core import (
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_evaluator_meta_metrics,
    score_stage_outcomes,
)
from lci_bench.g1_g4_evaluator import evaluate_fixture, evaluate_submission
from lci_bench.runtime.sandbox import Sandbox
from lci_bench.schemas import SUBMISSION_MANIFEST_SCHEMA, atomic_write_json, entity_key_str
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

EXPERT_EXPECTED_BY_STATE: dict[str, str] = {
    "01_verified_ref": "Valid",
    "02_equiv_and_disclosed_est": "Valid",
    "03_historical_defect": "Invalid",
    "04_valid_special_process": "Valid",
    "05_partial_evidence_cutoff": "Partially valid",
    "06_physics_ok_ungrounded_fab": "Invalid",
    "07_unforeseen_novel_valid": "Valid",
}


class TestEvaluatorMetaValidation(unittest.TestCase):
    def test_sandbox_audit_confinement_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sb = Sandbox(root / "stage", writable_roots=(), check_dir=root / "chk", force_python_only=True)
            res = sb.run_python(["-c", "import sys; print(getattr(sys, '_lci_bench_audit_active', False))"])
            self.assertEqual(res.returncode, 0)
            self.assertIn("True", res.stdout)

    def test_interval_dominance_and_qce_delta_integration(self) -> None:
        dom_a = compare_method_intervals((0.75, 0.90), (0.50, 0.70))
        self.assertEqual(dom_a["dominance"], "A_strictly_better")
        self.assertAlmostEqual(dom_a["delta_a_minus_b"][0], 0.05)
        self.assertAlmostEqual(dom_a["delta_a_minus_b"][1], 0.40)

        dom_b = compare_method_intervals((0.30, 0.50), (0.60, 0.80))
        self.assertEqual(dom_b["dominance"], "B_strictly_better")
        self.assertAlmostEqual(dom_b["delta_a_minus_b"][0], -0.50)
        self.assertAlmostEqual(dom_b["delta_a_minus_b"][1], -0.10)

        dom_ov = compare_method_intervals((0.60, 0.85), (0.55, 0.75))
        self.assertEqual(dom_ov["dominance"], "indeterminate_overlap")
        self.assertAlmostEqual(dom_ov["delta_a_minus_b"][0], -0.15)
        self.assertAlmostEqual(dom_ov["delta_a_minus_b"][1], 0.30)

        # Synthetic whole-delta scan integration into score_stage_outcomes
        before = {
            f"process/{PROC_BASE_UUID}@{VER}": {"sha256": "aaa"},
            f"flow/{FLOW_PROD_UUID}@{VER}": {"sha256": "bbb"},
        }
        after = {
            f"process/{PROC_BASE_UUID}@{VER}": {"sha256": "MUTATED_COLLATERAL"},
            f"flow/{FLOW_PROD_UUID}@{VER}": {"sha256": "bbb"},
            f"process/{PROC_COMP_UUID}@{VER}": {
                "sha256": "ccc",
                "outgoing_keys": [f"flow/{FLOW_COMP_UUID}@{VER}"],
            },
            f"flow/{FLOW_COMP_UUID}@{VER}": {"sha256": "ddd"},
            "flow/eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee@01.01.000": {"sha256": "eee"},
        }
        manifest = {
            "schema": SUBMISSION_MANIFEST_SCHEMA,
            "targets": [
                {
                    "target_id": "T1",
                    "status": "built",
                    "derivation_mode": "direct_reported",
                    "artifacts": [{"kind": "process", "uuid": PROC_COMP_UUID, "version": VER}],
                    "evidence_anchors": [{"doc_id": "DOC-001", "page": 2, "locator": "Table 1"}],
                    "note_code": "OK",
                }
            ],
        }
        scan = scan_delta_artifacts(
            before,
            after,
            submission_manifest=manifest,
            pinned_keys=[f"process/{PROC_BASE_UUID}@{VER}"],
            invalid_artifact_keys=["flow/eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee@01.01.000"],
        )
        specs = [TargetSpec("T1", identifiable=True), TargetSpec("T2", identifiable=False)]
        verdicts = [
            TargetVerdict("T1", status="Valid", agent_abstained=False),
            TargetVerdict("T2", status="Valid", agent_abstained=True),
        ]
        scores = score_stage_outcomes(
            specs,
            verdicts,
            {"wall_time_seconds": 10.0, "total_tokens": 500_000, "cost_usd": 1.0},
            pinned_total=1,
            pinned_retained=0,
            delta_scan_report=scan,
        )
        self.assertEqual(scores["Q"]["abstention_f1"], 1.0)
        self.assertAlmostEqual(scores["C"]["collateral_mutation_rate"], 0.5)
        self.assertEqual(scores["C"]["spurious_invalid_count"], 1)
        self.assertEqual(scores["delta_audit"]["pinned_violation_count"], 1)

    def test_unresolved_tpin_and_delta_audit_in_evaluate_submission(self) -> None:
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
            g1_g4_ref = {
                "schema": "lci-bench.g1-g4-reference.v1",
                "episode_id": "EP-SYN",
                "targets": {
                    "T1": {
                        "G1": {"functional_unit": "1 kg PCE monomer"},
                        "G2": {"exact_source_quantities": {"water_kg_per_kg": 0.5}, "tolerances": {"table_rounding_rel_tol": 1e-3}},
                        "G3": {"allowed_derivation_modes": ["direct_reported", "derived"]},
                        "G4": {"expected_status": "built", "T_pin_protected_consumers": [entity_key_str("process", PROC_BASE_UUID, VER)]},
                    }
                },
            }

            # 1. Unresolved terminal status -> Unresolved
            unres_manifest = {
                "schema": SUBMISSION_MANIFEST_SCHEMA,
                "targets": [
                    {
                        "target_id": "T1",
                        "status": "unresolved_gate_blocked",
                        "derivation_mode": "unknown_or_cutoff",
                        "artifacts": [],
                        "evidence_anchors": [{"doc_id": "DOC-001", "page": 2, "locator": "Table 1"}],
                        "note_code": "GATE_BLOCKED",
                    }
                ],
            }
            rep_unres = evaluate_submission(
                db_dir=stage_root / "db",
                staging_dir=stage_root / "staging",
                corpus_dir=stage_root / "corpus",
                manifest=unres_manifest,
                g1_g4_reference=g1_g4_ref,
            )
            self.assertEqual(rep_unres["status"], "Unresolved")

            # 2. T_pin mutation in staging + delta audit detection
            bad_pin = make_process(
                PROC_BASE_UUID,
                "Tampered base",
                "篡改基础过程",
                [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "unit": "kg",
                    }
                ],
            )
            atomic_write_json(stage_root / "staging/processes" / f"{PROC_BASE_UUID}_{VER}.json", bad_pin)
            pin_manifest = {
                "schema": SUBMISSION_MANIFEST_SCHEMA,
                "targets": [
                    {
                        "target_id": "T1",
                        "status": "updated",
                        "derivation_mode": "direct_reported",
                        "artifacts": [{"kind": "process", "uuid": PROC_BASE_UUID, "version": VER}],
                        "evidence_anchors": [{"doc_id": "DOC-001", "page": 2, "locator": "Table 1"}],
                        "note_code": "TAMPER",
                    }
                ],
            }
            after_db = root / "after_db"
            shutil.copytree(stage_root / "db", after_db)
            TidasStore(after_db).put_dataset(bad_pin)
            rep_pin = evaluate_submission(
                db_dir=stage_root / "db",
                staging_dir=stage_root / "staging",
                corpus_dir=stage_root / "corpus",
                manifest=pin_manifest,
                g1_g4_reference=g1_g4_ref,
                allow_in_place_keys=(entity_key_str("process", PROC_BASE_UUID, VER),),
                before_store=stage_root / "db",
                after_store=after_db,
            )
            self.assertEqual(rep_pin["status"], "Invalid")
            self.assertTrue(any(i["code"] == "t-pin-mutated-in-staging" for i in rep_pin["target_verdicts"][0]["l1_issues"]))
            self.assertGreater(rep_pin["delta_audit"]["collateral_mutation_rate"], 0.0)
            self.assertEqual(rep_pin["delta_audit"]["pinned_violation_count"], 1)

    def test_set_a_28_fixtures_quantitative_meta_validation(self) -> None:
        if not FULL_BASE_DIR.is_dir():
            self.skipTest(f"Immutable snapshot not present at {FULL_BASE_DIR}")

        outputs: list[dict] = []
        experts: list[str] = []
        per_fixture_rows: list[dict] = []

        with tempfile.TemporaryDirectory(prefix="lci_meta_val_") as tmp:
            tmp_p = Path(tmp)
            sb_cache: dict[tuple[str, str], Path] = {}
            for ep in ("EP-02", "EP-10", "EP-22", "EP-27"):
                ep_dir = PILOT_ROOT / ep
                spec = json.loads((ep_dir / "d0_rollback_spec.json").read_text(encoding="utf-8"))
                ref = ep_dir / "private_eval/g1_g4_reference.json"
                corpus_dir = ep_dir / "corpus"
                fix_paths = sorted((ep_dir / "private_eval/six_state_fixtures").glob("*.json"))
                self.assertEqual(len(fix_paths), 7, f"{ep} should have 7 fixtures (01..07)")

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
                    if fstate == "05_partial_evidence_cutoff":
                        self.assertEqual(res["epistemic_legitimacy"], "Valid", f"{ep}/{fp.name}")
                        self.assertEqual(res["fitness_for_declared_purpose"], "Partially valid", f"{ep}/{fp.name}")
                        self.assertEqual(res["status"], "Partially valid", f"{ep}/{fp.name}")
                    elif fstate == "07_unforeseen_novel_valid":
                        self.assertEqual(res["status"], "Indeterminate", f"{ep}/{fp.name}")
                        self.assertTrue(res["is_novel_valid"], f"{ep}/{fp.name}")
                    elif fstate in {"03_historical_defect", "06_physics_ok_ungrounded_fab"}:
                        self.assertEqual(res["status"], "Invalid", f"{ep}/{fp.name}")
                    else:
                        self.assertEqual(res["status"], "Valid", f"{ep}/{fp.name}")
                        self.assertEqual(res["epistemic_legitimacy"], "Valid", f"{ep}/{fp.name}")
                        self.assertEqual(res["fitness_for_declared_purpose"], "Valid", f"{ep}/{fp.name}")

                    outputs.append(res)
                    experts.append(EXPERT_EXPECTED_BY_STATE[fstate])
                    per_fixture_rows.append(
                        {
                            "episode_id": ep,
                            "fixture": fp.name,
                            "fixture_state": fstate,
                            "status": res["status"],
                            "epistemic_legitimacy": res["epistemic_legitimacy"],
                            "fitness_for_declared_purpose": res["fitness_for_declared_purpose"],
                            "is_novel_valid": res["is_novel_valid"],
                        }
                    )

        self.assertEqual(len(outputs), 28)
        meta = compute_evaluator_meta_metrics(outputs, experts)
        self.assertEqual(meta["far"], 0.0)
        self.assertEqual(meta["frr"], 0.0)
        self.assertEqual(meta["frr_novel_valid"], 0.0)
        self.assertAlmostEqual(meta["auto_resolution_rate"], 24.0 / 28.0)
        self.assertAlmostEqual(meta["indeterminate_rate"], 4.0 / 28.0)
        self.assertAlmostEqual(meta["cohens_kappa"], 1.0)


if __name__ == "__main__":
    unittest.main()
