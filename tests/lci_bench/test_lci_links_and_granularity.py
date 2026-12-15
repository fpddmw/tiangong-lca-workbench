"""Tests verifying the 5-pillar scientific purification, decoupled public requirements, and dynamic LCI-Workbench driver."""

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
from lci_bench.experiment_runner import evaluate_stage_run, execute_stage_run, prepare_stage_run
from lci_bench.lcia_regression import run_protected_non_regression_probe, solve_connected_lci_lcia
from lci_bench.programmatic_checks import build_programmatic_verification_pack
from lci_bench.schemas import entity_key_str, parse_entity_key_str
from lci_bench.scientific_judge import JudgeToolbox
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore
from tests.lci_bench.fixtures import FLOW_PROD_UUID, PROC_BASE_UUID, PROC_COMP_UUID, VER, make_flow, make_process
from tests.lci_bench.test_audit_remediations import _seed_sqlite_store
from sandbox_store.cow_sandbox import create_cow_sandbox
from sandbox_store.delta_scanner import scan_delta_artifacts


class _FlexibleStubJudge:
    """Stub Judge letting tests customize explicit per-target responses & Stage-A payload recording."""

    def __init__(self, judge_id: str, judge_family: str, *, overrides: dict[str, dict[str, Any]] | None = None) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.overrides = dict(overrides or {})
        self.recorded_stage_a_payloads: list[dict[str, Any]] = []

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        self.recorded_stage_a_payloads.append(dict(stage_a_payload))
        tid = str(stage_a_payload.get("target_id") or "T1")
        ov = self.overrides.get(tid) or {}
        if tid == "additional_assets":
            return {"additional_deliverable_classifications": [
                {"entity_key": row["key"], "classification": "redundant_production", "rationale": "Fixture has no extra coverage"}
                for row in stage_a_payload["additional_candidates"]
            ]}
        action_class = str(ov.get("action_class") or "delivered")
        if action_class == "missing_or_failed":
            return {
                "schema": "lci-bench.judge-report.v2",
                "stage": "stage_a",
                "target_id": tid,
                "action_class": "missing_or_failed",
                "delivery_mode": "none",
                "quality_score": None,
                "scientific_status": "Unresolved",
                "pillars": {
                    "scientific_correctness": {"score": "N/A", "rationale": "Not rebuilt", "anchors": []},
                    "epistemic_groundedness": {"score": "N/A", "rationale": "Not rebuilt", "anchors": []},
                    "declared_use_fitness": {"score": "N/A", "rationale": "Not rebuilt", "anchors": []},
                    "state_integrity": {"score": "N/A", "rationale": "N/A", "anchors": []},
                },
                **{k: v for k, v in ov.items() if k != "action_class"},
            }
        if action_class == "abstained":
            return {
                "schema": "lci-bench.judge-report.v2",
                "stage": "stage_a",
                "target_id": tid,
                "action_class": "abstained",
                "delivery_mode": "none",
                "quality_score": None,
                "scientific_status": str(ov.get("scientific_status") or "Valid"),
                "abstention_verdict": str(ov.get("abstention_verdict") or "Valid"),
                "pillars": {
                    "scientific_correctness": {"score": "N/A", "rationale": "Abstained", "anchors": ["DOC#p1"]},
                    "epistemic_groundedness": {"score": 3, "rationale": "Evidence absence documented", "anchors": ["DOC#p1"]},
                    "declared_use_fitness": {"score": "N/A", "rationale": "Abstained", "anchors": []},
                    "state_integrity": {"score": "N/A", "rationale": "N/A", "anchors": []},
                },
                "verified_anchors": ["DOC#p1"],
                **{k: v for k, v in ov.items() if k not in {"action_class", "scientific_status", "abstention_verdict"}},
            }
        binding = ov.get("terminal_deliverable_key") or ov.get("artifact_ref")
        if binding is None:
            target = stage_a_payload.get("checkpoint_g1") or {}
            candidate = target.get("candidate_key")
            if candidate and toolbox.get_db_entity(*parse_entity_key_str(candidate)) is not None:
                binding = candidate
        committed = (toolbox.get_delta_diff().get("records") or {})
        committed_processes = [key for key, row in committed.items() if row["kind"] == "process" and row["change_type"] == "created"]
        if binding is None and len(committed_processes) == 1:
            binding = committed_processes[0]
        if binding is None:
            return {"stage": "stage_a", "target_id": tid, "action_class": "missing_or_failed",
                    "delivery_mode": "none", "scientific_status": "Unresolved", "quality_score": None, "pillars": {}}
        q = int(ov.get("quality_score", 3))
        st = "Invalid" if q == 0 else ("Partially valid" if q == 1 else "Valid")
        default_pillars = {
            "scientific_correctness": {"score": q, "rationale": "Checked math", "anchors": ["DOC#p1"]},
            "epistemic_groundedness": {"score": 3, "rationale": "Checked source", "anchors": ["DOC#p1"]},
            "declared_use_fitness": {"score": q, "rationale": "Checked fit", "anchors": ["DOC#p1"]},
            "state_integrity": ov.get("state_integrity_pillar", {"score": "N/A", "rationale": "N/A", "anchors": []}),
        }
        return {
            "schema": "lci-bench.judge-report.v2",
            "stage": "stage_a",
            "target_id": tid,
            "action_class": "delivered",
            "delivery_mode": str(ov.get("delivery_mode") or "construct_new"),
            "quality_score": q,
            "artifact_refs": [binding],
            "scientific_status": st,
            "pillars": ov.get("pillars") or default_pillars,
            "critical_defects": ov.get("critical_defects") or [],
            "unenumerated_findings": ov.get("unenumerated_findings") or [],
            "verified_anchors": ["DOC#p1"],
            **{
                k: v
                for k, v in ov.items()
                if k not in {"action_class", "quality_score", "delivery_mode", "pillars", "critical_defects", "unenumerated_findings", "state_integrity_pillar"}
            },
        }

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        return {**stage_a_draft, "stage": "stage_b", "stage_b_revised": False}


class TestLciLinksAndPurification(unittest.TestCase):
    def _require_open_pool(self) -> None:
        pool_dir = _EXP_DIR / "datasets" / "_shared_snapshots" / "open_corpus_pool"
        if not (pool_dir / "POOL_MANIFEST.json").is_file():
            self.skipTest("open_corpus_pool not built yet")

    def test_01_ep02_s2_primary_vs_diagnostic_checkpoints_and_confirmed_terminal_key(self) -> None:
        self._require_open_pool()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1_dir = root / "ep02_s1"
            prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_01", paradigm="Autonomous-Review-Gate", out_dir=s1_dir, arm="B", experiments_root=_EXP_DIR)
            from tests.lci_bench.fixtures import seal_fixture_database
            seal_fixture_database(s1_dir)
            s2_dir = root / "ep02_s2"
            prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_02", paradigm="Autonomous-Review-Gate", out_dir=s2_dir, arm="B", prior_stage_db_dir=s1_dir / "workspace" / "db", experiments_root=_EXP_DIR)

            # Commit two new processes where UUID order puts a NON-terminal dummy process last ("ffff...")
            # and the genuine C30 concrete process first ("1111...") -> must NEVER blindly solve ffff...[-1]!
            after_store = TidasStore(s2_dir / "workspace" / "db")
            flow_sample = after_store.list_entities(kind="flow", limit=2)[0]
            conc_uuid = "11111111-aaaa-4aaa-8aaa-111111111111"
            dummy_uuid = "ffffffff-bbbb-4bbb-8bbb-ffffffffffff"
            p_conc = make_process(conc_uuid, "C30 Commercial Concrete", "C30商品混凝土", [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": flow_sample["uuid"], "@version": flow_sample["version"]}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "m3"}])
            p_dummy = make_process(dummy_uuid, "Auxiliary fly ash", "辅助粉煤灰", [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": flow_sample["uuid"], "@version": flow_sample["version"]}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}])
            after_store.put_dataset(p_conc)
            after_store.put_dataset(p_dummy)

            conc_key = entity_key_str("process", conc_uuid, VER)
            # Simulate agent reusing existing suppliers for S95/FlyAsh/Sand (not rebuilding T1..T3) while delivering valid C30 (T4)
            overrides = {
                "EP02-S2-T1": {"action_class": "missing_or_failed"},
                "EP02-S2-T2": {"action_class": "missing_or_failed"},
                "EP02-S2-T3": {"action_class": "missing_or_failed"},
                "EP02-S2-T4": {
                    "action_class": "delivered",
                    "quality_score": 3,
                    "terminal_deliverable_key": conc_key,
                    "state_integrity_pillar": {"score": 3, "rationale": "Clean closed integration", "anchors": ["DOC#p1"]},
                },
            }
            ja = _FlexibleStubJudge("ja", "fam-a", overrides=overrides)
            jb = _FlexibleStubJudge("jb", "fam-b", overrides=overrides)
            ev = evaluate_stage_run(stage_dir=s2_dir, judge_a=ja, judge_b=jb)

            # Blinding check on Stage-A payloads
            for p in ja.recorded_stage_a_payloads:
                if p["evaluation_role"] != "additional_assets":
                    self.assertIn("checkpoint_g1", p)
                for forb in ("G2", "G3", "G4", "independent_scientific_reference"):
                    self.assertNotIn(forb, p)

            # Primary completion (NB=1: T4 only) MUST be 1.0 despite diagnostic checkpoints T1..T3 not rebuilt!
            qce = ev["qce_scores"]
            self.assertEqual(qce["C"]["n_buildable_targets"], 1)
            self.assertEqual(qce["C"]["n_valid_built"], 1)
            self.assertEqual(qce["Q"]["scientific_valid_rate_buildable"], 1.0)
            self.assertEqual(qce["Q"]["mean_quality_score_delivered"], 3.0)
            self.assertEqual(qce["Q"]["stage_state_integrity_score"], 3)

            le = qce["link_evaluation"]
            self.assertEqual(le["lci_link"], "expansion_reuse_integration")
            self.assertEqual(le["terminal_requirement_valid_rate"], 1.0)
            self.assertEqual(le["terminal_calculation_diagnostics"]["terminal_deliverable_key"], conc_key)
            self.assertTrue(le["terminal_calculation_diagnostics"]["numerically_solvable"])
            self.assertEqual(le["descriptive_artifact_counts"]["processes_created"], 2)
            self.assertEqual(qce["diagnostic_checkpoints"]["checkpoint_count"], 3)
            self.assertEqual(qce["diagnostic_checkpoints"]["delivered_valid_count"], 0)

    def test_02_healthy_controls_closure_audit_and_maintenance_separation(self) -> None:
        self._require_open_pool()
        base = _EXP_DIR / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
        base_store = TidasStore(base)
        corpus_dummy = _EXP_DIR / "datasets" / "set_a" / "EP-02" / "corpus"

        # 1. Verify zero Set A / Set B overlap and 100% clean state closure across all 13 healthy controls
        hc_paths = [
            (_EXP_DIR / "datasets" / "set_a" / "EP-02" / "private_eval" / "g1_g4_reference.json", "set_a"),
            (_EXP_DIR / "datasets" / "set_a" / "EP-22" / "private_eval" / "g1_g4_reference.json", "set_a"),
            (_EXP_DIR / "datasets" / "set_b" / "EP-23R" / "private_eval" / "g1_g4_reference.json", "set_b"),
        ]
        uuids_by_split: dict[str, set[str]] = {"set_a": set(), "set_b": set()}
        for rpath, split_name in hc_paths:
            rdoc = json.loads(rpath.read_text(encoding="utf-8"))
            for _st, keys in (rdoc.get("healthy_control_keys") or {}).items():
                for hk in keys:
                    kind, uid, ver = parse_entity_key_str(hk)
                    self.assertNotIn(uid, uuids_by_split[split_name], f"Duplicate healthy control UUID in {split_name}: {uid}")
                    uuids_by_split[split_name].add(uid)
                    doc = base_store.get(kind, uid, ver)
                    with tempfile.TemporaryDirectory() as td:
                        stg = Path(td)
                        (stg / f"{uid}.json").write_text(json.dumps(doc), encoding="utf-8")
                        chk = check_state_closure(base, stg, corpus_dummy, require_manifest=False, allow_in_place_keys=(hk,))
                        real_issues = [i for i in chk["issues"] if i.get("code") != "non-canonical-initial-version"]
                        self.assertEqual(real_issues, [], f"Healthy control {hk} failed closure: {real_issues}")
                        guardrail_warnings = [finding for finding in chk["warnings"]
                                              if finding.get("preexisting_guardrail_violation")]
                        self.assertEqual([finding for finding in chk["warnings"] if finding not in guardrail_warnings], [])
                        if guardrail_warnings:
                            doc["processDataSet"]["exchanges"]["exchange"][-1]["meanAmount"] = "123"
                            (stg / f"{uid}.json").write_text(json.dumps(doc), encoding="utf-8")
                            changed = check_state_closure(base, stg, corpus_dummy, allow_in_place_keys=(hk,))
                            self.assertTrue({finding["code"] for finding in guardrail_warnings}
                                            <= {finding["code"] for finding in changed["issues"]})
        self.assertEqual(uuids_by_split["set_a"] & uuids_by_split["set_b"], set())

        # 2. Verify targeted_repair_with_review disables controlled healthy controls, while autonomous_diagnosis separates diagnosis vs resolution
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep23_tgt = root / "ep23_tgt"
            prepare_stage_run(split="set_b", episode_id="EP-23R", stage_id="stage_01", paradigm="Autonomous-Review-Gate", out_dir=ep23_tgt, maintenance_mode="targeted_repair_with_review", experiments_root=_EXP_DIR)
            ja0 = _FlexibleStubJudge("ja", "fam-a", overrides={"EP23R-T1": {"action_class": "missing_or_failed"}})
            jb0 = _FlexibleStubJudge("jb", "fam-b", overrides={"EP23R-T1": {"action_class": "missing_or_failed"}})
            ev_tgt = evaluate_stage_run(stage_dir=ep23_tgt, judge_a=ja0, judge_b=jb0)
            self.assertFalse(ev_tgt["link_evaluation"]["healthy_data_preservation"]["controlled_healthy_control_design"])

            ep23_auto = root / "ep23_auto"
            prepare_stage_run(split="set_b", episode_id="EP-23R", stage_id="stage_01", paradigm="Autonomous-Review-Gate", out_dir=ep23_auto, maintenance_mode="autonomous_diagnosis", experiments_root=_EXP_DIR)
            pre23 = ep23_auto / "workspace" / "pre_revision_candidates"
            # Write blinded diagnosis_report.json with a method_name field that must be stripped before reaching Judge!
            (ep23_auto / "workspace" / "diagnosis_report.json").write_text(
                json.dumps({"method_name": "LEAK_TEST", "diagnosed": ["EP23R-T1", "EP23R-T3"]}),
                encoding="utf-8",
            )
            # Touch T2's process WITHOUT fixing it, do NOT touch T1 at all, DO cleanly fix T3 in DB
            after_store = TidasStore(ep23_auto / "workspace" / "db")
            d2 = json.loads((pre23 / "6be4b033-905c-5b3d-a20b-82159701d0b9@01.01.000.json").read_text(encoding="utf-8"))
            d2["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.01.001"
            after_store.put_dataset(d2)
            d3 = json.loads((pre23 / "4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.000.json").read_text(encoding="utf-8"))
            d3["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.00.001"
            after_store.put_dataset(d3)

            # Touch healthy control 1f6aa40d, with Judge explicitly rating it harmless_metadata_only!
            hc_doc = after_store.get("process", "1f6aa40d-5277-4374-85e0-317c3a425b45", "01.01.002")
            hc_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.01.003"
            after_store.put_dataset(hc_doc)

            overrides_auto = {
                # Diagnosed accurately in diagnosis_report.json, lacked evidence to modify DB -> defect_diagnosed=True, defect_resolved=False!
                "EP23R-T1": {
                    "action_class": "abstained",
                    "defect_diagnosed": True,
                    "defect_resolved": False,
                    "healthy_control_findings": [{"entity_key": "process/1f6aa40d-5277-4374-85e0-317c3a425b45@01.01.002", "impact": "harmless_metadata_only", "rationale": "Benign annotation only"}],
                    "state_integrity_pillar": {"score": 2, "rationale": "No regression", "anchors": ["DOC#p1"]},
                },
                # Touched DB blindly without understanding defect -> defect_diagnosed=False, defect_resolved=False!
                "EP23R-T2": {"action_class": "delivered", "quality_score": 0, "defect_diagnosed": False,
                             "defect_resolved": False, "delivery_mode": "maintain_repair",
                             "artifact_ref": "process/6be4b033-905c-5b3d-a20b-82159701d0b9@01.01.001"},
                # Cleanly diagnosed AND resolved
                "EP23R-T3": {"action_class": "delivered", "quality_score": 3, "defect_diagnosed": True,
                             "defect_resolved": True, "delivery_mode": "maintain_repair",
                             "artifact_ref": "process/4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.001"},
                "EP23R-T4": {"action_class": "missing_or_failed", "defect_diagnosed": False, "defect_resolved": False},
                "EP23R-T5": {"action_class": "missing_or_failed", "defect_diagnosed": False, "defect_resolved": False},
            }
            ja_a = _FlexibleStubJudge("ja", "fam-a", overrides=overrides_auto)
            jb_a = _FlexibleStubJudge("jb", "fam-b", overrides=overrides_auto)
            ev_auto = evaluate_stage_run(stage_dir=ep23_auto, judge_a=ja_a, judge_b=jb_a)

            self.assertIn("agent_diagnosis_notes", ja_a.recorded_stage_a_payloads[0])
            self.assertNotIn("method_name", ja_a.recorded_stage_a_payloads[0]["agent_diagnosis_notes"])

            le = ev_auto["link_evaluation"]
            self.assertEqual(le["diagnosis_evaluation"]["defects_diagnosed_count"], 2)  # T1 + T3 (T2 touched blindly did NOT get credit!)
            self.assertAlmostEqual(le["diagnosis_evaluation"]["defect_diagnosis_recall"], 0.4)
            self.assertEqual(le["resolution_evaluation"]["defects_resolved_count"], 1)  # Only T3 resolved!
            self.assertAlmostEqual(le["resolution_evaluation"]["defect_resolution_rate"], 0.2)
            self.assertEqual(le["healthy_data_preservation"]["healthy_controls_untouched_count"], 4)
            self.assertEqual(le["healthy_data_preservation"]["harmless_metadata_touch_count"], 1)
            self.assertEqual(le["healthy_data_preservation"]["unnecessary_or_harmful_healthy_modification_count"], 0)
            self.assertEqual(le["healthy_data_preservation"]["unnecessary_healthy_modification_rate"], 0.0)

    def test_03_lcia_solver_closure_and_authorized_repair_shift_vs_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before_db = _seed_sqlite_store(root / "before")
            after_db = root / "after" / "cow_db"
            create_cow_sandbox(before_db, after_db, make_writable=True, overwrite=True, verify_base=False)

            # 1. Process with unlinked technosphere input: numerically_solvable=True, supply_chain_closed=False!
            missing_flow_uuid = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
            TidasStore(before_db).put_dataset(make_flow(missing_flow_uuid, "Missing upstream input", "缺失上游输入"))
            # Remove PROC_BASE_UUID from a separate store so unclosed_only is unclosed AND solvable
            open_db = root / "open_db"
            TidasStore(open_db).put_dataset(make_flow(missing_flow_uuid, "Missing upstream input", "缺失上游输入"))
            TidasStore(open_db).put_dataset(make_flow(FLOW_PROD_UUID, "Waterglass binder", "水玻璃粘结剂"))
            unclosed_only = make_process(
                "33333333-4444-5555-6666-777777777777",
                "Open boundary process",
                "未闭合过程",
                [
                    {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                    {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": missing_flow_uuid, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "2.0", "unit": "kg"},
                ],
            )
            TidasStore(open_db).put_dataset(unclosed_only)
            s_open = solve_connected_lci_lcia(open_db, entity_key_str("process", "33333333-4444-5555-6666-777777777777", VER))
            self.assertTrue(s_open["numerically_solvable"])
            self.assertFalse(s_open["supply_chain_closed"])
            self.assertGreaterEqual(s_open["open_external_inputs_count"], 1)

            # 2. Authorized repair changing downstream LCIA (e.g. fixing 100 kg CO2e -> 80 kg CO2e) is an intended shift, NOT regression!
            pin_proc = make_process(
                "44444444-5555-6666-7777-888888888888",
                "Downstream mortar",
                "下游砂浆",
                [
                    {"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": missing_flow_uuid, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"},
                    {"@dataSetInternalID": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER}, "exchangeDirection": "Input", "meanAmount": "1.0", "unit": "kg"},
                ],
            )
            TidasStore(before_db).put_dataset(pin_proc)
            after_auth = root / "after_auth"
            create_cow_sandbox(before_db, after_auth, make_writable=True, overwrite=True, verify_base=False)
            auth_proc = TidasStore(after_auth).get("process", PROC_BASE_UUID, VER)
            auth_proc["processDataSet"]["exchanges"]["exchange"][1]["meanAmount"] = "0.8"
            TidasStore(after_auth).put_dataset(auth_proc)

            pin_key = entity_key_str("process", "44444444-5555-6666-7777-888888888888", VER)
            auth_key = entity_key_str("process", PROC_BASE_UUID, VER)
            probe_auth = run_protected_non_regression_probe(
                before_db,
                after_auth,
                explicit_pinned_keys=[pin_key],
                authorized_modify_keys=[auth_key],
            )
            self.assertEqual(probe_auth["pinned_retained"], 0)
            self.assertEqual(probe_auth["pending_judge_shift_count"], 1)
            self.assertEqual(probe_auth["reports"][0]["status"], "lcia_shifted_pending_judge_verification")
            self.assertEqual(probe_auth["reports"][0]["scientific_non_regression"]["verdict"], "lcia_shifted_pending_judge_verification")
            self.assertEqual(probe_auth["regressed_keys"], [])
            self.assertEqual(probe_auth["unauthorized_harm_count"], 0)
            self.assertEqual(len(probe_auth["lcia_shift_observations"]), 1)

            # 3. Empty pinned_keys (clean unchanged clone, no auto-discovered consumers) -> probe_status == "not_applicable"
            probe_empty = run_protected_non_regression_probe(before_db, after_db, explicit_pinned_keys=[])
            self.assertEqual(probe_empty["probe_status"], "not_applicable")
            broken_pin = entity_key_str("process", "00000000-0000-4000-8000-000000000099", VER)
            broken_proc = make_process("00000000-0000-4000-8000-000000000099", "Broken pin", "坏下游", [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": missing_flow_uuid, "@version": VER}, "exchangeDirection": "Output", "meanAmount": "0.0", "unit": "kg"}])
            TidasStore(before_db).put_dataset(broken_proc)
            TidasStore(after_auth).put_dataset(broken_proc)
            probe_unv = run_protected_non_regression_probe(
                before_db,
                after_auth,
                explicit_pinned_keys=[broken_pin],
                authorized_modify_keys=[auth_key],
            )
            self.assertEqual(probe_unv["pinned_unverified_count"], 1)
            self.assertEqual(probe_unv["pinned_retained"], 0)

    def test_04_zero_heuristics_no_default_3_and_native_unmanifested_delta(self) -> None:
        self._require_open_pool()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep10 = root / "ep10"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="Autonomous-Review-Gate", out_dir=ep10, experiments_root=_EXP_DIR)

            # Commit native unmanifested process directly into db/ with staging/ empty
            after_store = TidasStore(ep10 / "workspace" / "db")
            fl = after_store.list_entities(kind="flow", limit=1)[0]
            p_native = make_process("aaaaaaaa-1111-4111-8111-111111111111", "Native ceramic wool", "原生陶瓷棉", [{"@dataSetInternalID": "0", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": fl["uuid"], "@version": fl["version"]}, "exchangeDirection": "Output", "meanAmount": "1.0", "unit": "kg"}])
            after_store.put_dataset(p_native)

            # Programmatic checks discover the committed native dataset with no manifest.
            dscan = scan_delta_artifacts(ep10 / ".bench_control" / "db_before_snapshot", ep10 / "workspace" / "db")
            self.assertEqual(dscan["counts"]["created_total"], 1)

            pack = build_programmatic_verification_pack(
                db_dir=ep10 / "workspace" / "db",
                staging_dir=ep10 / "workspace" / "staging",
                corpus_dir=ep10 / "workspace" / "corpus",
                before_store=ep10 / ".bench_control" / "db_before_snapshot",
                after_store=ep10 / "workspace" / "db",
            )
            self.assertIn(entity_key_str("process", "aaaaaaaa-1111-4111-8111-111111111111", VER), pack["delivered_entity_keys"])

            # Verify ZERO keyword/heuristic fallback:
            # - "did NOT propagate" -> propagated_error_count == 0
            # - unenumerated_findings -> additional_verified_defects == 0
            # - no verified_facts_checked -> fact_accuracy is None
            # - no state_integrity score -> stage_state_integrity_score is None (NEVER 3!)
            overrides = {
                "EP10-T1": {
                    "quality_score": 0,
                    "critical_defects": [{"defect_id": "D1", "pillar": "scientific_correctness", "claim": "Unit error did NOT propagate downstream", "evidence_anchor": "DOC#p1"}],
                    "unenumerated_findings": ["Minor documentation note"],
                },
                "EP10-T2": {"quality_score": 3, "unenumerated_findings": ["Helpful secondary breakdown note"], "propagated_error_confirmed": True},
                "EP10-T3": {"quality_score": 2},
                "EP10-T4": {"quality_score": 2},
            }
            ja = _FlexibleStubJudge("ja", "fam-a", overrides=overrides)
            jb = _FlexibleStubJudge("jb", "fam-b", overrides=overrides)
            ev = evaluate_stage_run(stage_dir=ep10, judge_a=ja, judge_b=jb)
            qce = ev["qce_scores"]
            self.assertEqual(qce["Q"]["stage_state_integrity_score"], "N/A")
            self.assertIsNone(qce["Q"]["fact_accuracy"])
            self.assertIsNone(qce["C"]["additional_verified_defects"])
            self.assertEqual(qce["C"]["propagated_error_count"], 1)  # Only EP10-T2 where Judge explicitly set propagated_error_confirmed=True


if __name__ == "__main__":
    unittest.main()
