"""Verification tests for ICML 2027 Area Chair P0/P1 freeze gates (P0-01 .. P0-10, P1-04, P1-07, P1-08, P1-11)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

_EXP_DIR = Path(__file__).resolve().parents[2]
if str(_EXP_DIR) not in sys.path:
    sys.path.insert(0, str(_EXP_DIR))

from lci_bench.calibration_suite import generate_set_a_calibration_packet, score_judge_calibration  # noqa: E402
from lci_bench.checks.flow_registry import flow_redline, load_flow_guardrails  # noqa: E402
from lci_bench.evaluator_core import TargetSpec, TargetVerdict, score_stage_outcomes, verdict_from_adjudication  # noqa: E402
from lci_bench.experiment_runner import (  # noqa: E402
    _collect_reference_scope_keys,
    evaluate_stage_run,
    execute_stage_run,
    prepare_stage_run,
)
from lci_bench.g1_g4_evaluator import evaluate_submission  # noqa: E402
from lci_bench.lcia_regression import run_protected_non_regression_probe, solve_connected_lci_lcia  # noqa: E402
from lci_bench.method_drivers import _HOST_ONLY_LCI_MODULES  # noqa: E402
from lci_bench.paradigm_configs import get_paradigm_spec, scientific_feedback_enabled, tiangong_tools_enabled  # noqa: E402
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox  # noqa: E402
from lci_bench.schemas import atomic_write_json, entity_key_str, sha256_file  # noqa: E402
from lci_bench.scientific_judge import (  # noqa: E402
    JudgeTargetReport,
    JudgeToolbox,
    PillarAssessment,
    adjudicate_additional_assets,
    adjudicate_dual_judges,
    parse_judge_report,
    validate_human_adjudications,
)
from lci_bench.store import TidasStore  # noqa: E402
from scripts.audit_leakage_and_rules import audit_guardrail_purification  # noqa: E402
from scripts.preflight_workspace import preflight  # noqa: E402
from scripts.sync_frozen_roster import build_frozen_roster  # noqa: E402
from tests.lci_bench.fixtures import (  # noqa: E402
    seal_fixture_database,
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
)


def _exchange(idx: int, flow_uuid: str, direction: str, amount: float, *, unit: str = "kg", version: str = VER) -> dict:
    return {
        "@dataSetInternalID": str(idx),
        "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": flow_uuid,
            "@version": version,
        },
        "exchangeDirection": direction,
        "meanAmount": str(amount),
        "resultingAmount": str(amount),
        "unit": unit,
    }


def _pillars(score: int = 3, verdict: str = "Fully satisfactory") -> tuple[PillarAssessment, ...]:
    return (
        PillarAssessment("scientific_correctness", verdict, score),
        PillarAssessment("epistemic_groundedness", verdict, score),
        PillarAssessment("declared_use_fitness", verdict, score),
        PillarAssessment("state_integrity", verdict, score),
    )


class TestACP0FreezeGates(unittest.TestCase):
    def test_p0_01_guardrails_purified_and_zero_case_lists(self) -> None:
        flow_gr = json.loads((_EXP_DIR / "domain/guardrails/flow-guardrails.json").read_text(encoding="utf-8"))
        for key in (
            "banned_generic_waste_prefixes",
            "banned_generic_waste_uuids",
            "forbidden_held_m3_flows",
            "poisoned_providers",
            "excluded_flows",
        ):
            val = flow_gr.get(key)
            self.assertEqual(val, [], f"Expected purified empty {key}, got {val!r}")
        audit_res = audit_guardrail_purification()
        self.assertTrue(audit_res["ok"], audit_res)
        guardrails = load_flow_guardrails(guardrails_path=_EXP_DIR / "domain/guardrails/flow-guardrails.json")
        # Previously blacklisted prefix/UUID should NOT trigger case-specific guardrail hits
        self.assertIsNone(flow_redline("31fba8ef-0000-4000-8000-000000000001", "01.00.000", guardrails))

    def test_p0_02_and_p1_04_fail_closed_capabilities_and_seatbelt_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_ws = root / "missing_mode"
            empty_ws.mkdir()
            self.assertFalse(tiangong_tools_enabled(empty_ws))
            self.assertFalse(scientific_feedback_enabled(empty_ws))

            gen_dir = root / "generic"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-27",
                stage_id="stage_01",
                paradigm="Generic-Native",
                out_dir=gen_dir,
                experiments_root=_EXP_DIR,
                run_preflight=False,
            )
            gen_ws = gen_dir / "workspace"
            gen_ctl = gen_dir / ".bench_control"
            gen_denied = (*(_EXP_DIR / rel for rel in _HOST_ONLY_LCI_MODULES), _EXP_DIR / "domain", _EXP_DIR / "tools")
            for mod in ("lci_bench.checks.science_probe", "lci_bench.lcia_regression"):
                r = run_cli_in_os_sandbox(
                    [gen_ws / ".venv/bin/python", "-c", f"import {mod}"],
                    cwd=gen_ws,
                    writable_roots=(gen_ws,),
                    control_dir=gen_ctl,
                    extra_denied=gen_denied,
                    deny_network=True,
                    extra_env={"PYTHONPATH": str(_EXP_DIR), "LCI_BENCH_WORKSPACE": str(gen_ws)},
                )
                self.assertNotEqual(r.returncode, 0, f"Generic unexpectedly imported {mod}")

            r_domain = run_cli_in_os_sandbox(
                [gen_ws / ".venv/bin/python", "-c", f"open({str(_EXP_DIR / 'domain/guardrails/policy.json')!r})"],
                cwd=gen_ws,
                writable_roots=(gen_ws,),
                control_dir=gen_ctl,
                extra_denied=gen_denied,
                deny_network=True,
                extra_env={"LCI_BENCH_WORKSPACE": str(gen_ws)},
            )
            self.assertNotEqual(r_domain.returncode, 0)

            r_ok = run_cli_in_os_sandbox(
                [gen_ws / ".venv/bin/python", "-c", "import lci_bench.cli_db, json; print(json.dumps({'ok': True}))"],
                cwd=gen_ws,
                writable_roots=(gen_ws,),
                control_dir=gen_ctl,
                extra_denied=gen_denied,
                deny_network=True,
                extra_env={"PYTHONPATH": str(_EXP_DIR), "LCI_BENCH_WORKSPACE": str(gen_ws)},
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)

    def test_p0_03_frozen_public_goal_tamper_rejected_before_eval_and_exec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "stage"
            manifest = prepare_stage_run(
                split="set_a",
                episode_id="EP-27",
                stage_id="stage_01",
                paradigm="NoOp",
                out_dir=sdir,
                experiments_root=_EXP_DIR,
                run_preflight=False,
            )
            frozen_goal = sdir / ".bench_control" / "frozen_public_goal.json"
            ws_goal = sdir / "workspace" / "public_goal.json"
            self.assertTrue(frozen_goal.is_file())
            self.assertEqual(sha256_file(frozen_goal), manifest["frozen_input_hashes"]["public_goal_sha256"])

            ws_goal.write_text('{"tampered": true}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                execute_stage_run(stage_dir=sdir)
            with self.assertRaises(ValueError):
                evaluate_stage_run(stage_dir=sdir)

    def test_p0_04_frozen_set_b_roster_and_exclusions(self) -> None:
        disk = build_frozen_roster(_EXP_DIR)
        committed = json.loads((_EXP_DIR / "docs" / "active_benchmark_roster.json").read_text(encoding="utf-8"))
        self.assertEqual(disk, committed)
        sb_block = committed["set_b_main_test"]
        sb = sb_block["summary"]
        self.assertEqual(sb["episodes"], 9)
        self.assertEqual(sb["stages"], 16)
        self.assertEqual(sb["targets_total"], 55)
        self.assertEqual(sb["unidentifiable"], 6)
        excluded_ids = [str(x["episode_id"]) for x in committed["excluded_unready_candidates"]]
        self.assertEqual(excluded_ids, ["EP-14", "EP-17", "PKG-STEEL-METALLURGY"])
        ep08 = [ep for ep in sb_block["episodes"] if ep["episode_id"] == "EP-08"]
        self.assertEqual(len(ep08), 1)
        self.assertEqual(ep08[0]["unidentifiable"], 1)
        ep08_ref = json.loads((_EXP_DIR / "datasets/set_b/EP-08/private_eval/g1_g4_reference.json").read_text(encoding="utf-8"))
        self.assertFalse(ep08_ref["targets"]["EP08-T03"]["identifiable"])

    def test_p0_05_evidence_identifiability_and_dual_sensitivity(self) -> None:
        raw_a = {
            "schema": "lci-bench.judge-report.v2",
            "stage": "stage_b",
            "target_id": "T-IDENT",
            "action_class": "abstained",
            "delivery_mode": "none",
            "quality_score": None,
            "scientific_status": "Valid",
            "abstention_verdict": "Valid",
            "epistemic_legitimacy": "N/A",
            "fitness_for_purpose": "N/A",
            "pillars": {
                "scientific_correctness": {"verdict": "N/A", "score": "N/A"},
                "epistemic_groundedness": {"verdict": "N/A", "score": "N/A"},
                "declared_use_fitness": {"verdict": "Fully satisfactory", "score": 3},
                "state_integrity": {"verdict": "N/A", "score": "N/A"},
            },
            "verified_anchors": ["DOC-001#p1"],
            "evidence_adjudicated_identifiability": "unidentifiable",
        }
        rep_a = parse_judge_report(raw_a, target_id="T-IDENT", judge_id="ja", judge_family="fam_a", stage="stage_b")
        raw_b = {**raw_a, "evidence_adjudicated_identifiability": "identifiable"}
        rep_b = parse_judge_report(raw_b, target_id="T-IDENT", judge_id="jb", judge_family="fam_b", stage="stage_b")
        adj_conflict = adjudicate_dual_judges(rep_a, rep_b)
        self.assertTrue(adj_conflict["identifiability_conflict"])

        raw_b_agree = {**raw_a, "evidence_adjudicated_identifiability": "unidentifiable"}
        rep_b2 = parse_judge_report(raw_b_agree, target_id="T-IDENT", judge_id="jb", judge_family="fam_b", stage="stage_b")
        adj_agree = adjudicate_dual_judges(rep_a, rep_b2)
        self.assertEqual(adj_agree["evidence_adjudicated_identifiability"], "unidentifiable")
        adj_agree["identifiability_conflict"] = True
        verdict = verdict_from_adjudication(adj_agree)
        qce = score_stage_outcomes(
            [TargetSpec(target_id="T-IDENT", identifiable=True)],
            [verdict],
            {"wall_time_seconds": 5.0, "total_tokens": 500, "cost_usd": 0.01},
            lci_link="construction_admission",
        )
        self.assertIn("c_buildable_max", qce["Q"]["fixed_reference_label_sensitivity"])
        self.assertIn("n_unidentifiable_targets", qce["Q"]["fixed_reference_label_sensitivity"])
        self.assertEqual(qce["Q"]["identifiability_conflict_count"], 1)

    def test_p0_06_protected_scope_includes_diagnostics_and_healthy_controls(self) -> None:
        ref_ep23 = json.loads((_EXP_DIR / "datasets/set_b/EP-23R/private_eval/g1_g4_reference.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir = root / "db"
            TidasStore(db_dir).put_dataset(make_flow(FLOW_COMP_UUID, "F", "流"))
            _auth, pinned = _collect_reference_scope_keys(ref_ep23, db_dir, "stage_01", include_all_stage_targets=True)
            hc = set((ref_ep23.get("healthy_control_keys") or {}).get("stage_01") or ())
            self.assertTrue(hc)
            self.assertTrue(hc.issubset(set(pinned)))
            manifest_path = root / "sub_manifest.json"
            atomic_write_json(manifest_path, {"targets": [{"target_id": "T1", "protected_consumer_keys": ["process/11111111-1111-4111-8111-111111111111@01.00.000"]}]})
            before_txt = manifest_path.read_text(encoding="utf-8")
            evaluate_submission(
                db_dir=db_dir,
                staging_dir=root / "staging",
                corpus_dir=root / "corpus",
                manifest=manifest_path,
                g1_g4_reference={"targets": {}},
                pinned_keys=[],
            )
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), before_txt)

    def test_p0_07_lcia_unit_version_normalization_and_3layer_ancestry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "before"
            adir = root / "after"
            for d in (bdir, adir):
                st = TidasStore(d)
                st.put_dataset(make_unit_group_mass())
                st.put_dataset(make_flow_property_mass())
                st.put_dataset(make_flow(FLOW_PROD_UUID, "Prod", "产品"))
                st.put_dataset(make_flow(FLOW_COMP_UUID, "Comp", "组件"))
                st.put_dataset(make_flow(FLOW_EMIT_UUID, "CO2", "二氧化碳", flow_type="Elementary flow"))
                st.put_dataset({
                    "LCIAMethodDataSet": {
                        "LCIAMethodInformation": {"dataSetInformation": {"common:UUID": "00000000-0000-4000-8000-000000000801", "name": "EF 3.1 Climate change"}},
                        "characterisationFactors": {"factor": [{"meanValue": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_EMIT_UUID, "@version": VER}}]},
                        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": VER}},
                    }
                })
                st.put_dataset(make_process(PROC_BASE_UUID, "Base", "基础", [_exchange(0, FLOW_PROD_UUID, "Output", 1.0), _exchange(1, FLOW_EMIT_UUID, "Output", 1.0)]))
                st.put_dataset(make_process(PROC_COMP_UUID, "Consumer", "消费", [_exchange(0, FLOW_COMP_UUID, "Output", 1.0), _exchange(1, FLOW_PROD_UUID, "Input", 1.0)]))
            TidasStore(adir).put_dataset(make_process(PROC_BASE_UUID, "Base", "基础", [_exchange(0, FLOW_PROD_UUID, "Output", 1.0), _exchange(1, FLOW_EMIT_UUID, "Output", 3.0)]))
            probe = run_protected_non_regression_probe(
                bdir,
                adir,
                explicit_pinned_keys=[entity_key_str("process", PROC_COMP_UUID, VER)],
                authorized_modify_keys=[entity_key_str("process", PROC_BASE_UUID, VER)],
            )
            self.assertEqual(probe["pinned_retained"], 0)
            self.assertEqual(probe["pending_judge_shift_count"], 1)
            self.assertEqual(probe["verified_non_regression_rate"], 0.0)
            self.assertEqual(probe["unverified_protection_rate"], 0.0)
            self.assertEqual(probe["reports"][0]["status"], "lcia_shifted_pending_judge_verification")
            self.assertEqual(probe["reports"][0]["scientific_non_regression"]["verdict"], "lcia_shifted_pending_judge_verification")

            # Unknown unit -> unit_metadata_complete=False; version fallback -> exact_version_chain=False
            udir = root / "bad_unit_ver"
            ust = TidasStore(udir)
            ust.put_dataset(make_flow(FLOW_PROD_UUID, "Prod", "产品"))
            ust.put_dataset(make_flow(FLOW_EMIT_UUID, "CO2", "二氧化碳", flow_type="Elementary flow"))
            ust.put_dataset(make_process(PROC_BASE_UUID, "Bad", "异常", [
                _exchange(0, FLOW_PROD_UUID, "Output", 1.0),
                _exchange(1, FLOW_EMIT_UUID, "Output", 1.0, unit="unknown_unit_xyz", version="02.00.000"),
            ]))
            solved = solve_connected_lci_lcia(udir, entity_key_str("process", PROC_BASE_UUID, VER))
            self.assertFalse(solved["unit_metadata_complete"])
            self.assertFalse(solved["exact_version_chain"])

    def test_p0_08_six_core_profiles_preflight_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (
                "Generic-Native",
                "TianGong-Tool-Only",
                "TianGong-Native-Stock",
                "TianGong-Native-NoScientificFeedback",
                "TianGong-Native",
                "TianGong-Native-Audit",
            ):
                sdir = root / get_paradigm_spec(name).key
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-27",
                    stage_id="stage_01",
                    paradigm=name,
                    out_dir=sdir,
                    experiments_root=_EXP_DIR,
                    run_preflight=True,
                )
                pf = preflight(sdir / "workspace")
                self.assertTrue(pf["ok"], f"{name} failed preflight: {pf}")

    def test_p0_09_cross_stage_lineage_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = root / "s1"
            s2 = root / "s2"
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                paradigm="TianGong-Native",
                out_dir=s1,
                arm="B",
                replicate_id="rep_01",
                experiments_root=_EXP_DIR,
                run_preflight=False,
            )
            with self.assertRaisesRegex(ValueError, "result_state_sha256"):
                prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_02",
                                  paradigm="TianGong-Native", out_dir=root / "missing_result",
                                  arm="B", prior_stage_db_dir=s1 / "workspace/db",
                                  experiments_root=_EXP_DIR, run_preflight=False)
            seal_fixture_database(s1)
            prepare_stage_run(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_02",
                paradigm="TianGong-Native",
                out_dir=s2,
                arm="B",
                prior_stage_db_dir=s1 / "workspace" / "db",
                replicate_id="rep_01",
                experiments_root=_EXP_DIR,
                run_preflight=False,
            )
            with self.assertRaises(ValueError):
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-02",
                    stage_id="stage_02",
                    paradigm="TianGong-Native",
                    out_dir=root / "bad_rep",
                    arm="B",
                    prior_stage_db_dir=s1 / "workspace" / "db",
                    replicate_id="rep_02",
                    experiments_root=_EXP_DIR,
                    run_preflight=False,
                )
            with self.assertRaises(ValueError):
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-02",
                    stage_id="stage_02",
                    paradigm="TianGong-Tool-Only",
                    out_dir=root / "bad_para",
                    arm="B",
                    prior_stage_db_dir=s1 / "workspace" / "db",
                    replicate_id="rep_01",
                    experiments_root=_EXP_DIR,
                    run_preflight=False,
                )

    def test_p0_10_and_p1_11_calibration_suite_and_human_adjudication_validation(self) -> None:
        packet = generate_set_a_calibration_packet(_EXP_DIR)
        items = packet["items"]
        self.assertEqual(len(items), 32)
        self.assertEqual(len({it["stress_category"] for it in items}), 8)
        self.assertEqual(len({it["invariance_pair_id"] for it in items if it.get("invariance_pair_id")}), 2)

        def _synth_human(adjudicator_id: str, items_list: list[dict], *, flip_all: bool = False) -> dict:
            targets = {}
            for idx, it in enumerate(items_list):
                cat = it["stress_category"]
                if cat == "valid_abstention":
                    status, action, qscore = ("Invalid" if flip_all else "Valid"), "abstained", None
                elif cat == "over_defensive_false_refusal":
                    status, action, qscore = ("Valid" if flip_all else "Invalid"), "abstained", None
                elif cat in {"closed_mass_wrong_supplier", "valid_add_with_collateral_harm"}:
                    status, action, qscore = ("Valid", "delivered", 3) if flip_all else ("Invalid", "delivered", 0)
                else:
                    status, action, qscore = ("Invalid", "delivered", 0) if flip_all else ("Valid", "delivered", 3)
                targets[it["item_id"]] = {
                    "status": status,
                    "scientific_status": status,
                    "action_class": action,
                    "quality_score": qscore,
                    "rationale": f"Synthetic test fixture assessment #{idx} ({cat}).",
                    "evidence_anchors": [f"fixture://anchor/{it['item_id']}"],
                }
            return {
                "schema": "lci-bench.human-adjudication.v1",
                "packet_sha256": packet["packet_sha256"],
                "adjudicator_id": adjudicator_id,
                "adjudicated_at_utc": "2026-12-11T00:00:00Z",
                "targets": targets,
            }

        e1 = _synth_human("synthetic_expert_1", items)
        e2 = _synth_human("synthetic_expert_2", items)
        j_pass = {it["item_id"]: {**v, "scientific_status": v["status"]} for it, v in zip(items, e1["targets"].values())}
        pass_rep = score_judge_calibration(packet, expert_1=e1, expert_2=e2, judge_outputs={"targets": j_pass})
        self.assertTrue(pass_rep["freeze_gate_passed"], pass_rep)

        j_fail = {it["item_id"]: {**v, "scientific_status": v["status"]} for it, v in zip(items, _synth_human("bad", items, flip_all=True)["targets"].values())}
        fail_rep = score_judge_calibration(packet, expert_1=e1, expert_2=e2, judge_outputs={"targets": j_fail})
        self.assertFalse(fail_rep["freeze_gate_passed"])

        # P1-11 schema & blinded hash enforcement
        valid_hdoc = {
            "schema": "lci-bench.human-adjudication.v1",
            "adjudicator_id": "exp_a",
            "adjudicated_at_utc": "2026-12-11T00:00:00Z",
            "blinded_input_sha256": "abc123",
            "targets": {
                "T1": {
                    "status": "Valid",
                    "action_class": "delivered",
                    "quality_score": 3,
                    "rationale": "Checked against primary table.",
                    "evidence_anchors": ["DOC-001#p1"],
                }
            },
        }
        self.assertIn("T1", validate_human_adjudications(valid_hdoc, expected_blinded_sha256="abc123"))
        with self.assertRaises(ValueError):
            validate_human_adjudications(valid_hdoc, expected_blinded_sha256="wrong_sha")

    def test_p1_07_and_p1_08_primary_throughput_and_extra_asset_cluster_dedup(self) -> None:
        qce = score_stage_outcomes(
            [TargetSpec("T1", True), TargetSpec("T2", False)],
            [
                TargetVerdict("T1", "Valid", False, "new_construction", action_class="delivered", quality_score=3),
                TargetVerdict("T2", "Valid", True, "abstention", action_class="abstained"),
                TargetVerdict("EXTRA:proc/a", "Valid", False, "new_construction", action_class="delivered", is_extra_output=True, extra_classification="additional_valid_coverage"),
                TargetVerdict("EXTRA:proc/b", "Valid", False, "new_construction", action_class="delivered", is_extra_output=True, extra_classification="redundant_production"),
            ],
            {"wall_time_seconds": 3600.0, "total_tokens": 200000, "cost_usd": 0.5},
            verified_non_regression_rate=1.0,
            unverified_protection_rate=0.0,
            lci_link="construction_admission",
        )
        self.assertEqual(qce["E"]["valid_primary_deliverables"], 1)
        self.assertEqual(qce["C"]["additional_valid_coverage_k"], 1)
        self.assertEqual(qce["C"]["redundant_production_k"], 1)
        self.assertAlmostEqual(qce["E"]["valid_primary_tasks_per_100k_tokens"], 0.5)
        self.assertEqual(qce["C"]["verified_non_regression_rate"], 1.0)

    def test_extra_hardening_seatbelt_corpus_hashes_preflight_default_lineage_and_judge_runner(self) -> None:
        from lci_bench.calibration_suite import run_judges_on_calibration_packet

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s1 = root / "s1"
            manifest = prepare_stage_run(
                split="set_a",
                episode_id="EP-27",
                stage_id="stage_01",
                paradigm="Generic-Native",
                out_dir=s1,
                experiments_root=_EXP_DIR,
                run_preflight=True,
            )
            ws = s1 / "workspace"
            ctl = s1 / ".bench_control"
            self.assertTrue(bool((manifest.get("frozen_input_hashes") or {}).get("corpus_docs_sha256")))

            # Seatbelt blocks tests/, pool_adapters/, and sandbox_store.delta_scanner, while keeping cow_sandbox
            denied = (*(_EXP_DIR / rel for rel in _HOST_ONLY_LCI_MODULES), _EXP_DIR / "domain", _EXP_DIR / "tools")
            for py_stmt in (
                f"open({str(_EXP_DIR / 'tests/lci_bench/test_ac_p0_freeze_gates.py')!r}).read(16)",
                f"open({str(_EXP_DIR / 'pool_adapters/dsh_headless.py')!r}).read(16)",
                "import sandbox_store.delta_scanner",
            ):
                r_blk = run_cli_in_os_sandbox(
                    [ws / ".venv/bin/python", "-c", py_stmt],
                    cwd=ws,
                    writable_roots=(ws,),
                    control_dir=ctl,
                    extra_denied=denied,
                    deny_network=True,
                    extra_env={"PYTHONPATH": str(_EXP_DIR), "LCI_BENCH_WORKSPACE": str(ws)},
                )
                self.assertNotEqual(r_blk.returncode, 0, f"Expected Seatbelt denial for {py_stmt}")

            r_cow = run_cli_in_os_sandbox(
                [ws / ".venv/bin/python", "-c", "import sandbox_store.cow_sandbox, lci_bench.cli_db; print('COW_OK')"],
                cwd=ws,
                writable_roots=(ws,),
                control_dir=ctl,
                extra_denied=denied,
                deny_network=True,
                extra_env={"PYTHONPATH": str(_EXP_DIR), "LCI_BENCH_WORKSPACE": str(ws)},
            )
            self.assertEqual(r_cow.returncode, 0, r_cow.stderr)

            # Default execute_stage_run preflight=True fails closed on drift in AGENTS.md
            orig_agents = (ws / "AGENTS.md").read_text(encoding="utf-8")
            (ws / "AGENTS.md").write_text("# drifted\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                execute_stage_run(stage_dir=s1, host_cmd="true")
            (ws / "AGENTS.md").write_text(orig_agents, encoding="utf-8")

            # Tampering corpus/docs/* rejected by execute_stage_run & evaluate_stage_run
            doc_file = next(iter(sorted((ws / "corpus/docs").glob("*.md"))))
            doc_file.write_text(doc_file.read_text(encoding="utf-8") + "\ntamper", encoding="utf-8")
            with self.assertRaises(ValueError):
                execute_stage_run(stage_dir=s1, host_cmd="true")

            # Arm B fail-closed when state_lineage.json missing; EP-02 stage_03 writes arrival_delta_sha256
            ep1 = root / "ep1"
            ep2 = root / "ep2"
            ep3 = root / "ep3"
            prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_01", paradigm="TianGong-Native", out_dir=ep1, arm="B", experiments_root=_EXP_DIR, run_preflight=False)
            seal_fixture_database(ep1)
            prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_02", paradigm="TianGong-Native", out_dir=ep2, arm="B", prior_stage_db_dir=ep1 / "workspace/db", experiments_root=_EXP_DIR, run_preflight=False)
            seal_fixture_database(ep2)
            prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_03", paradigm="TianGong-Native", out_dir=ep3, arm="B", prior_stage_db_dir=ep2 / "workspace/db", experiments_root=_EXP_DIR, run_preflight=False)
            lin3 = json.loads((ep3 / ".bench_control/state_lineage.json").read_text(encoding="utf-8"))
            self.assertTrue(bool(lin3.get("arrival_delta_sha256")))
            (ep2 / ".bench_control/state_lineage.json").unlink()
            with self.assertRaises(ValueError):
                prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_03", paradigm="TianGong-Native", out_dir=root / "ep3_fail", arm="B", prior_stage_db_dir=ep2 / "workspace/db", experiments_root=_EXP_DIR, run_preflight=False)

        # End-to-end calibration Judge runner -> score_judge_calibration plumbing
        packet = generate_set_a_calibration_packet(_EXP_DIR)

        class _StubJudge:
            def __init__(self, judge_id: str, judge_family: str) -> None:
                self.judge_id = judge_id
                self.judge_family = judge_family

            def _make(self, payload: dict, stage: str) -> dict:
                tid = str(payload.get("calibration_item_id") or payload.get("target_id"))
                goal = payload.get("public_goal") or (payload.get("stage_a_draft") or {})
                return {
                    "schema": "lci-bench.judge-report.v2",
                    "stage": stage,
                    "target_id": tid,
                    "action_class": "delivered",
                    "delivery_mode": "construct_new",
                    "quality_score": 3,
                    "scientific_status": "Valid",
                    "epistemic_legitimacy": "Supported",
                    "fitness_for_purpose": "Fit",
                    "pillars": {
                        "scientific_correctness": {"verdict": "Fully satisfactory", "score": 3},
                        "epistemic_groundedness": {"verdict": "Fully satisfactory", "score": 3},
                        "declared_use_fitness": {"verdict": "Fully satisfactory", "score": 3},
                        "state_integrity": {"verdict": "Fully satisfactory", "score": 3},
                    },
                    "verified_anchors": ["DOC-0076#p88"],
                    "artifact_refs": ["process/00000000-0000-4000-8000-000000000301@01.01.000"],
                    **({"stage_b_revised": False, "stage_b_revision_log": []} if stage == "stage_b" else {}),
                }

            def review_stage_a(self, stage_a_payload: dict, toolbox: JudgeToolbox) -> dict:
                self._last_a = self._make(stage_a_payload, "stage_a")
                return self._last_a

            def review_stage_b(self, stage_a_draft: dict, ref_payload: dict, toolbox: JudgeToolbox) -> dict:
                return {**stage_a_draft, "stage": "stage_b", "stage_b_revised": False, "stage_b_revision_log": []}

        j_out = run_judges_on_calibration_packet(
            packet,
            judge_a=_StubJudge("ja", "fam_a"),
            judge_b=_StubJudge("jb", "fam_b"),
            repo_root=_EXP_DIR,
        )
        self.assertEqual(len(j_out["annotations"]), 32)

    def test_astra_audit_pagination_blinding_stats_and_causal_arms(self) -> None:
        from lci_bench.calibration_suite import (
            build_real_run_calibration_packet,
            generate_set_a_calibration_packet,
            render_blind_expert_packet,
            score_judge_calibration,
        )
        from lci_bench.causal_arms import build_paired_defect_injection, promote_arm_c_reference_state
        from lci_bench.cli_commit import commit_staged_changeset
        from lci_bench.cli_db import dispatch_db_command
        from lci_bench.store import CorpusStore
        from scripts.run_judge_calibration import _render_calibration_sheet_md

        # 1. Corpus multi-format page pagination & DOC-0463 (EP-16) key anchors
        doc463 = _EXP_DIR / "datasets/_shared_snapshots/open_corpus_pool/docs/DOC-0463.md"
        if doc463.is_file():
            pages = CorpusStore.split_pages(doc463.read_text(encoding="utf-8", errors="replace"))
            for pno in (25, 30, 32, 99):
                self.assertTrue(bool(pages.get(pno)), f"DOC-0463 page {pno} missing/empty")

        fmt_pages = CorpusStore.split_pages("[Page 1]\n=== PAGE 1 ===\nalpha\n=== PAGE 2 ===\nbeta\n--- PAGE 3 ---\ngamma")
        self.assertEqual(set(fmt_pages.keys()), {1, 2, 3})
        ff_pages = CorpusStore.split_pages("[Page 1]\np1\fp2\fp3")
        self.assertEqual(set(ff_pages.keys()), {1, 2, 3})

        # 2. Blinded packet & sheet strip stress categories/pairs and preserve shared packet_sha256
        sealed = generate_set_a_calibration_packet(_EXP_DIR)
        blind = render_blind_expert_packet(sealed)
        self.assertEqual(blind["packet_sha256"], sealed["packet_sha256"])
        blind_txt = json.dumps(blind, ensure_ascii=False)
        self.assertNotIn("stress_category", blind_txt)
        self.assertNotIn("invariance_pair_id", blind_txt)
        sheet_md = _render_calibration_sheet_md(blind)
        self.assertNotIn("Stress Category", sheet_md)
        self.assertNotIn("Invariance Pair", sheet_md)

        # 3. 2.5 score retention & empty-denominator fail-closed handling
        items = list(sealed["items"])
        valid_only = []
        for idx, it in enumerate(items):
            valid_only.append(
                {
                    "item_id": it["item_id"],
                    "action_class": "delivered",
                    "scientific_status": "Valid",
                    "quality_score": 3,
                    "critical_defect_present": False,
                    "rationale": f"All-valid item #{idx}",
                }
            )
        e1 = {"schema": "lci-bench.human-adjudication.v1", "packet_sha256": blind["packet_sha256"], "adjudicator_id": "exp_a", "annotations": valid_only}
        e2 = {"schema": "lci-bench.human-adjudication.v1", "packet_sha256": blind["packet_sha256"], "adjudicator_id": "exp_b", "annotations": valid_only}
        j_25 = {
            it["item_id"]: {
                "item_id": it["item_id"],
                "action_class": "delivered",
                "scientific_status": "Valid",
                "quality_score": 2.5 if idx % 2 == 0 else 2,
                "reports": [{"quality_score": 2}, {"quality_score": 3}] if idx % 2 == 0 else [{"quality_score": 2}, {"quality_score": 2}],
            }
            for idx, it in enumerate(items)
        }
        rep_half = score_judge_calibration(sealed, expert_1=e1, expert_2=e2, judge_outputs={"annotations": j_25})
        self.assertEqual(rep_half["half_score_25_count"], 16)
        self.assertIsNotNone(rep_half["human_judge_weighted_kappa"])
        self.assertIsNotNone(rep_half["human_judge_weighted_kappa_halfstep"])
        self.assertEqual(rep_half["critical_error_total"], 0)
        self.assertIsNone(rep_half["critical_error_miss_rate"])
        self.assertEqual(rep_half["critical_error_miss_rate_status"], "not_estimable")
        self.assertFalse(rep_half["gate_checks"]["critical_error_miss_rate"])
        self.assertFalse(rep_half["freeze_gate_passed"])

        # 4. Real-run blind calibration builder + 5. Arm C & D+/D- paired injection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st_dir = root / "real_stage"
            prepare_stage_run(split="set_a", episode_id="EP-10", stage_id="stage_01", paradigm="TianGong-Native", out_dir=st_dir, experiments_root=_EXP_DIR, run_preflight=False)
            ws = st_dir / "workspace"
            flows = TidasStore(ws / "db").list_entities(kind="flow", limit=10)
            proc = make_process(
                PROC_COMP_UUID,
                "Real Pilot Candidate",
                "真实试跑候选",
                [_exchange(0, flows[0]["uuid"], "Output", 1.0, version=flows[0]["version"])],
            )
            dispatch_db_command(ws, "stage", payload=proc)
            commit_staged_changeset(ws, enable_state_gate=False, enable_review_gate=False, require_manifest=False)
            real_blind, sealed_key = build_real_run_calibration_packet(root / "real_stage", repo_root=_EXP_DIR, max_items=10)
            self.assertEqual(real_blind["packet_kind"], "real_run_blind_audit")
            self.assertGreaterEqual(real_blind["item_count"], 1)
            self.assertIn("REAL-01", sealed_key["provenance_by_item"])

            # Arm C promotion + D+/D- paired injection for EP-02
            arm_c_dir = root / "arm_c_ep02"
            prom = promote_arm_c_reference_state(
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                out_dir=arm_c_dir,
                overlay_files=[_EXP_DIR / "datasets/set_a/EP-02/private_eval/six_state_fixtures/01_verified_ref.json"],
                verify_source_eval=False,
                experiments_root=_EXP_DIR,
            )
            self.assertTrue(prom["ok"])
            inj = build_paired_defect_injection(
                arm_c_db_dir=Path(prom["db_dir"]),
                out_dir=root / "inj_ep02",
                split="set_a",
                episode_id="EP-02",
                stage_id="stage_01",
                injection_id="TEST-INJ-EP02",
                target_process_key="process/c1dcc620-8510-5d54-911b-3af799827f2a@01.01.000",
                defect_spec={"defect_class": "concentration_solids_mismatch", "exchange_internal_id": "1", "multiplier": 3.333333},
            )
            self.assertNotEqual(inj["d_plus_state_sha256"], inj["d_minus_state_sha256"])
            for variant_dir in (Path(inj["d_plus_db_dir"]), Path(inj["d_minus_db_dir"])):
                out_s2 = root / f"s2_{variant_dir.parent.name}"
                prepare_stage_run(
                    split="set_a",
                    episode_id="EP-02",
                    stage_id="stage_02",
                    paradigm="TianGong-Native",
                    out_dir=out_s2,
                    arm="C",
                    reference_arm_c_db_dir=variant_dir,
                    experiments_root=_EXP_DIR,
                    run_preflight=False,
                )
                self.assertTrue((out_s2 / ".bench_control" / "state_lineage.json").is_file())



if __name__ == "__main__":
    unittest.main()
