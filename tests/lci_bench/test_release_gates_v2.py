"""Unit & integration tests for Phase 6 Track B: Frozen Phase 7 Protocol, Leakage Audit & G1–G8 Gates."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from lci_bench.judge_commission import (
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JUDGE_V2_PROMPT_SHA256,
    JUDGE_V2_PROMPT_VERSION,
)
from lci_bench.release_gates_v2 import (
    HUMAN_AUDIT_SEED,
    PAIRED_ORDER_SEED,
    PHASE7_LOCKED_STATUS,
    PROTOCOL_SCHEMA,
    build_frozen_experiment_protocol,
    build_human_audit_plan,
    build_paired_schedule,
    compute_protocol_sha256,
    evaluate_g1_g8_gates,
    run_leakage_and_blinding_audit,
)
from lci_bench.work_orders import digest
from lci_bench.workspace_assets import REPO_ROOT

BENCH_ROOT = REPO_ROOT / "runs" / "benchmark_v2"
PERSONAL_PATH_RE = re.compile(r"/(?:Users|home)/[^\s\"'<>`\]]+|[A-Za-z]:\\Users\\[^\s\"'<>`\]]+", re.IGNORECASE)
SECRET_OR_FEISHU_RE = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|https?://[^\s\"'<>]*(?:feishu\.cn|larksuite\.com)",
    re.IGNORECASE,
)


def _copy_benchmark_v2_light(tmp_path: Path) -> Path:
    """Copy Phase 0-5 + dev_eval_reference metadata (~12 MB) into an isolated temp benchmark_root."""
    dst = tmp_path / "benchmark_v2"
    dst.mkdir(parents=True, exist_ok=True)
    for sub in ("dev_eval_reference", "phase0", "phase1", "phase2", "phase3", "phase4", "phase5"):
        shutil.copytree(BENCH_ROOT / sub, dst / sub, symlinks=True)
    return dst


def _write_g7_report(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _make_valid_g7_payload(*, cosign: str = "SIGNED", agreement: int = 15, severe_false_passes: int = 0) -> dict:
    return {
        "schema": "lci-bench.judge-calibration-report.v2",
        "total_cases": 16,
        "agreement_count": agreement,
        "severe_error_false_passes": severe_false_passes,
        "representation_fairness_ok": True,
        "blinding_leaks": 0,
        "cross_family_verified": True,
        "human_expert_cosign_status": cosign,
    }


# ---------------------------------------------------------------------------
# 1. Deterministic Protocol, Paired Schedule (16/16 & 4/4) & 20% Human Audit (7/32)
# ---------------------------------------------------------------------------


def test_frozen_protocol_deterministic_and_hard_locked() -> None:
    p1 = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=True)
    p2 = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=True)

    assert p1 == p2
    assert p1["protocol_sha256"] == p2["protocol_sha256"]
    assert p1["protocol_sha256"] == compute_protocol_sha256(p1)
    assert p1["schema"] == PROTOCOL_SCHEMA

    # Hard lock
    assert p1["authorized"] is False
    assert p1["phase7_status"] == PHASE7_LOCKED_STATUS
    assert p1["authorization_record"] is None

    # Cryptographic bindings
    b = p1["bindings"]
    assert b["dataset_sha256"] == "fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150"
    assert b["method_sha256"] == "204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e"
    assert b["rubric_bank_sha256"] == "944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629"
    assert b["assets_manifest_sha256"] == "7896bd803c191824c6afa177d879837737fa21863a6820887f4b4642da60d093"
    assert b["snapshot_sqlite_sha256"] == "7b1ca1d614346f603c49755d407c7ec798fa18d804f52a3aaaefc8403f90dd04"

    # Exactly 2 symmetric codex/gpt-6.3-astra/xhigh/research_proxy arms
    assert len(p1["arms"]) == 2
    assert {a["arm_id"] for a in p1["arms"]} == {"Generic-Native", "TianGong-Native"}
    for arm in p1["arms"]:
        assert arm["host"] == "codex"
        assert arm["model"] == "gpt-6.3-astra"
        assert arm["effort"] == "xhigh"
        assert arm["network_mode"] == "research_proxy"

    # Locked scope counts
    assert p1["scope"] == {
        "independent_commissions": 32,
        "arms": 2,
        "formal_author_runs": 64,
        "max_single_blind_judge_reviews": 64,
        "guidance_ablations": 0,
        "routine_dual_judge_runs": 0,
        "model_selection_pilot_runs": 0,
        "class_counts": {"A": 8, "B": 8, "C": 8, "D": 8},
    }

    # Budget, recovery, cost, and statistical analysis locks
    assert p1["budget_envelope"]["max_wall_clock_sec"] == 1800
    assert p1["budget_envelope"]["max_tokens_per_attempt"] == 400000
    assert p1["budget_envelope"]["max_research_requests"] == 120
    assert p1["budget_envelope"]["max_research_bytes"] == 52428800
    assert p1["budget_envelope"]["formal_attempts_per_commission"] == 1
    assert p1["recovery_policy"]["task_difficulty_or_model_error_retry_permitted"] is False
    assert p1["recovery_policy"]["archive_all_attempts_including_failed_and_timed_out"] is True
    assert p1["recovery_policy"]["include_failed_and_timed_out_in_cost_per_effective_delivery"] is True
    assert p1["cost_accounting"]["separate_subscription_cash_from_api_equivalent"] is True
    assert set(p1["cost_accounting"]["tracked_stages"]) == {"author", "judge", "human_audit"}
    jp = p1["judge_protocol"]
    assert jp["backend"] == "claude"
    assert jp["model"] == "claude-opus-5-5"
    assert jp["effort"] == "high"
    assert jp["reviewer_family"] == "anthropic"
    assert jp["prompt_version"] == JUDGE_V2_PROMPT_VERSION
    assert jp["prompt_sha256"] == JUDGE_V2_PROMPT_SHA256
    assert jp["per_attempt_timeout_sec"] == DEFAULT_JUDGE_TIMEOUT_SECONDS == 600
    assert jp["max_workers"] == 2
    assert jp["seatbelt_required"] is True
    assert p1["statistical_analysis"]["paired_table_format"] == "2x2"
    assert p1["statistical_analysis"]["primary_hypothesis_test"] == "exact_two_sided_mcnemar"
    assert p1["statistical_analysis"]["paired_ci_method"] == "newcombe_method_10_95pct"
    assert {"unresolved_judge", "infra_failure"}.issubset(
        set(p1["statistical_analysis"]["explicit_non_silent_reporting"])
    )


def test_paired_schedule_balance_and_determinism() -> None:
    catalog = json.loads((BENCH_ROOT / "phase4" / "formal_dataset_catalog.json").read_text(encoding="utf-8"))
    rubrics = json.loads((BENCH_ROOT / "phase5" / "rubric_freeze_manifest.json").read_text(encoding="utf-8"))
    rsha = {e["commission_id"]: e["rubric_sha256"] for e in rubrics["commissions"]}

    s1 = build_paired_schedule(catalog["commissions"], rsha, seed=PAIRED_ORDER_SEED)
    s2 = build_paired_schedule(catalog["commissions"], rsha, seed=PAIRED_ORDER_SEED)
    assert s1 == s2
    assert s1["matched_window_max_skew_minutes"] == 30
    assert s1["total_commissions"] == 32
    assert s1["total_paired_runs"] == 64
    assert s1["first_arm_counts"] == {"Generic-Native": 16, "TianGong-Native": 16}

    for cls_code in ("A", "B", "C", "D"):
        assert s1["per_class_first_arm_counts"][cls_code] == {"Generic-Native": 4, "TianGong-Native": 4}

    entries = s1["entries"]
    assert [e["execution_order"] for e in entries] == list(range(1, 33))
    assert len({e["commission_id"] for e in entries}) == 32

    # Different seed produces a different order while preserving exact 16/16 and 4/4 balance
    s_alt = build_paired_schedule(catalog["commissions"], rsha, seed="alternate-seed-check")
    assert [e["commission_id"] for e in s_alt["entries"]] != [e["commission_id"] for e in entries]
    assert s_alt["first_arm_counts"] == {"Generic-Native": 16, "TianGong-Native": 16}
    for cls_code in ("A", "B", "C", "D"):
        assert s_alt["per_class_first_arm_counts"][cls_code] == {"Generic-Native": 4, "TianGong-Native": 4}


def test_human_audit_plan_stratified_20pct_7_of_32() -> None:
    catalog = json.loads((BENCH_ROOT / "phase4" / "formal_dataset_catalog.json").read_text(encoding="utf-8"))
    rubrics = json.loads((BENCH_ROOT / "phase5" / "rubric_freeze_manifest.json").read_text(encoding="utf-8"))
    rsha = {e["commission_id"]: e["rubric_sha256"] for e in rubrics["commissions"]}

    plan1 = build_human_audit_plan(catalog["commissions"], rsha, seed=HUMAN_AUDIT_SEED)
    plan2 = build_human_audit_plan(catalog["commissions"], rsha, seed=HUMAN_AUDIT_SEED)
    assert plan1 == plan2
    assert plan1["random_audit_count"] == 7
    assert len(plan1["preselected_commission_ids"]) == 7
    assert len(set(plan1["preselected_commission_ids"])) == 7
    assert sum(plan1["stratified_per_class_counts"].values()) == 7
    assert all(plan1["stratified_per_class_counts"][c] >= 1 for c in ("A", "B", "C", "D"))
    assert plan1["mandatory_audit_rate"] == 1.0
    assert "severe_misdelivery" in plan1["mandatory_audit_triggers"]
    assert "judge_or_human_dispute" in plan1["mandatory_audit_triggers"]


# ---------------------------------------------------------------------------
# 2. Live G1–G6 + G8 PASS & G7 PENDING_CALIBRATION (Zero Crash)
# ---------------------------------------------------------------------------


def test_live_leakage_audit_and_g1_g6_g8_pass_with_g7_pending(tmp_path: Path) -> None:
    protocol = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT)
    audit = run_leakage_and_blinding_audit(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, write_outputs=False)
    assert audit["ok"] is True
    assert audit["violation_count"] == 0
    assert audit["checks"]["zero_python_under_tools"]["python_file_count"] == 0
    assert audit["checks"]["public_goal_clean_intake"]["passed_count"] == 32
    assert audit["checks"]["stripped_rubric_blinding"]["clean_count"] == 32
    assert audit["checks"]["stripped_rubric_blinding"]["blinding_leaks"] == 0
    assert audit["checks"]["stripped_rubric_blinding"]["hidden_key_leaks"] == 0
    assert audit["checks"]["exposure_overlap"]["overlap_count"] == 0
    assert audit["checks"]["exposure_overlap"]["total_commissions_checked"] == 50
    assert audit["checks"]["class_d_future_versions"]["future_versions_detected"] == 0
    assert audit["checks"]["assets_and_guardrails"]["asset_count"] == 57
    assert audit["checks"]["assets_and_guardrails"]["rubric_schema_excluded"] is True
    assert audit["checks"]["assets_and_guardrails"]["ef31_excluded"] is True

    missing_g7 = tmp_path / "nonexistent_judge_calibration_report.json"
    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=protocol,
        leakage_audit=audit,
        judge_calibration_path=missing_g7,
        write_outputs=False,
    )
    for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G8"):
        assert checklist["gate_statuses"][gid] == "PASS", f"{gid} failed: {checklist['gates'][gid]['errors']}"
    assert checklist["gate_statuses"]["G7"] == "PENDING_CALIBRATION"
    assert checklist["gates"]["G7"]["human_expert_cosign_status"] == "PENDING_CALIBRATION"
    assert checklist["all_evaluated_gates_ok"] is True
    assert checklist["all_eight_gates_passed"] is False
    assert checklist["phase7_authorized"] is False
    assert checklist["phase7_launch_allowed"] is False


# ---------------------------------------------------------------------------
# 3. G7 Calibration Pass / Pending Co-Sign / Fail Threshold Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "expected_status", "expected_ok", "expected_tech_ok", "expected_cosign"),
    [
        # Exact boundary 14/16 + 0 severe miss + SIGNED -> PASS
        (_make_valid_g7_payload(cosign="SIGNED", agreement=14, severe_false_passes=0), "PASS", True, True, "SIGNED"),
        # 16/16 + 0 severe miss + PENDING_HUMAN_COSIGN -> PASS_PENDING_HUMAN_COSIGN
        (
            _make_valid_g7_payload(cosign="PENDING_HUMAN_COSIGN", agreement=16, severe_false_passes=0),
            "PASS_PENDING_HUMAN_COSIGN",
            False,
            True,
            "PENDING_HUMAN_COSIGN",
        ),
        # Nested summary structure supported cleanly
        (
            {
                "schema": "lci-bench.judge-calibration-report.v2",
                "summary": {
                    "total_cases": 16,
                    "agreement_count": 15,
                    "severe_error_false_passes": 0,
                    "representation_fairness_ok": True,
                    "blinding_leaks": 0,
                    "cross_family_verified": True,
                    "human_expert_cosign_status": "SIGNED",
                },
            },
            "PASS",
            True,
            True,
            "SIGNED",
        ),
        # 13/16 agreement -> FAIL
        (_make_valid_g7_payload(cosign="SIGNED", agreement=13, severe_false_passes=0), "FAIL", False, False, "SIGNED"),
        # 15/16 agreement but 1 severe error false pass -> FAIL (strictly 0 allowed!)
        (_make_valid_g7_payload(cosign="SIGNED", agreement=15, severe_false_passes=1), "FAIL", False, False, "SIGNED"),
        # Blinding leak -> FAIL
        (
            {**_make_valid_g7_payload(cosign="SIGNED", agreement=16, severe_false_passes=0), "blinding_leaks": 1},
            "FAIL",
            False,
            False,
            "SIGNED",
        ),
        # Representation fairness fail -> FAIL
        (
            {
                **_make_valid_g7_payload(cosign="SIGNED", agreement=16, severe_false_passes=0),
                "representation_fairness_ok": False,
            },
            "FAIL",
            False,
            False,
            "SIGNED",
        ),
        # Same-family judge (cross_family_verified=False) -> FAIL
        (
            {
                **_make_valid_g7_payload(cosign="SIGNED", agreement=16, severe_false_passes=0),
                "cross_family_verified": False,
            },
            "FAIL",
            False,
            False,
            "SIGNED",
        ),
        # Wrong suite size -> FAIL
        (
            {**_make_valid_g7_payload(cosign="SIGNED", agreement=15, severe_false_passes=0), "total_cases": 15},
            "FAIL",
            False,
            False,
            "SIGNED",
        ),
        # Human co-sign rejected -> FAIL
        (_make_valid_g7_payload(cosign="REJECTED", agreement=16, severe_false_passes=0), "FAIL", False, False, "REJECTED"),
    ],
)
def test_g7_calibration_thresholds_and_cosign(
    tmp_path: Path,
    payload: dict,
    expected_status: str,
    expected_ok: bool,
    expected_tech_ok: bool,
    expected_cosign: str,
) -> None:
    cal_path = _write_g7_report(tmp_path / "judge_calibration_report.json", payload)
    protocol = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    audit = {"ok": True, "violation_count": 0}
    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=protocol,
        leakage_audit=audit,
        judge_calibration_path=cal_path,
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    g7 = checklist["gates"]["G7"]
    assert g7["status"] == expected_status
    assert g7["ok"] is expected_ok
    assert g7["technical_ok"] is expected_tech_ok
    assert g7["human_expert_cosign_status"] == expected_cosign
    # Even when all 8 gates PASS, launch remains forbidden while protocol.authorized=False!
    assert checklist["phase7_launch_allowed"] is False


def test_g7_corrupt_json_fails_closed(tmp_path: Path) -> None:
    cal_path = tmp_path / "judge_calibration_report.json"
    cal_path.write_text("{not valid json", encoding="utf-8")
    protocol = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=protocol,
        leakage_audit={"ok": True, "violation_count": 0},
        judge_calibration_path=cal_path,
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert checklist["gate_statuses"]["G7"] == "FAIL"
    assert checklist["all_evaluated_gates_ok"] is False


def test_g7_fail_closed_on_prompt_drift_seatbelt_overlap_and_cosign_verification(tmp_path: Path) -> None:
    """MAJOR #3: G7 must fail closed on stale prompt_sha256, seatbelt_enforced=False, overlap>0, or invalid/missing SIGNED co-sign."""
    protocol = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    sheet_sha = "a" * 64

    def _eval(payload: dict, name: str) -> dict:
        cal_path = _write_g7_report(tmp_path / f"{name}.json", payload)
        chk = evaluate_g1_g8_gates(
            repo_root=REPO_ROOT,
            benchmark_root=BENCH_ROOT,
            protocol=protocol,
            leakage_audit={"ok": True, "violation_count": 0},
            judge_calibration_path=cal_path,
            verify_live_method_runtime=False,
            write_outputs=False,
        )
        return chk["gates"]["G7"]

    def _build_full_report_and_cosign(*, agree: int = 16, human_false_pass: bool = False) -> tuple[dict, dict]:
        verdicts = (["VALID"] * 8) + (["INVALID"] * 4) + (["INSUFFICIENT"] * 4)
        report_cases = []
        cosign_cases = {}
        for idx, v in enumerate(verdicts, start=1):
            bid = f"BLIND-{idx:02d}"
            psha = f"{idx:064x}"
            j_v = v
            h_v = v
            if human_false_pass and idx == 1:
                # Human marks INVALID while Judge marked VALID -> 1 severe false pass!
                j_v = "VALID"
                h_v = "INVALID"
            elif idx > agree:
                # Benign disagreement (VALID vs INSUFFICIENT)
                h_v = "INSUFFICIENT" if j_v == "VALID" else "VALID"
            report_cases.append(
                {
                    "blind_id": bid,
                    "packet_sha256": psha,
                    "judge_verdict": j_v,
                    "judge_is_severe_misdelivery": j_v == "INVALID",
                }
            )
            cosign_cases[bid] = {
                "packet_sha256": psha,
                "verdict": h_v,
                "is_severe_misdelivery": h_v == "INVALID",
                "severe_error_codes": ["fabricated_evidence"] if h_v == "INVALID" else [],
                "rationale": f"Independent expert rationale for {bid}.",
            }
        recomp_agree = sum(
            1
            for r in report_cases
            if cosign_cases[r["blind_id"]]["verdict"] == r["judge_verdict"]
            and cosign_cases[r["blind_id"]]["is_severe_misdelivery"] == r["judge_is_severe_misdelivery"]
        )
        recomp_fp = sum(
            1
            for r in report_cases
            if cosign_cases[r["blind_id"]]["verdict"] == "INVALID" and r["judge_verdict"] == "VALID"
        )
        cosign_rec = {
            "schema": "lci-bench.judge-calibration-human-cosign.v2",
            "reviewer_id": "human-lca-expert-01",
            "signed_at_utc": "2026-12-14T12:00:00Z",
            "human_sheet_sha256": sheet_sha,
            "cases": cosign_cases,
            "human_judge_agreement_count": recomp_agree,
            "human_severe_error_false_passes": recomp_fp,
        }
        full_rep = {
            **_make_valid_g7_payload(cosign="PENDING_HUMAN_COSIGN", agreement=16, severe_false_passes=0),
            "judge_config": {
                "backend": "claude",
                "model": "claude-opus-5-5",
                "effort": "high",
                "reviewer_family": "anthropic",
                "prompt_version": JUDGE_V2_PROMPT_VERSION,
                "prompt_sha256": JUDGE_V2_PROMPT_SHA256,
                "seatbelt_enforced": True,
            },
            "formal_dataset_overlap_count": 0,
            "human_calibration_sheet_sha256": sheet_sha,
            "require_cosign_record": True,
            "cases": report_cases,
        }
        return full_rep, cosign_rec

    # 1. Stale prompt_sha256 -> FAIL with judge_prompt_sha256_drift
    rep_stale, _ = _build_full_report_and_cosign()
    rep_stale["judge_config"]["prompt_sha256"] = "0" * 64
    g7_stale = _eval(rep_stale, "stale_prompt")
    assert g7_stale["status"] == "FAIL"
    assert any("judge_prompt_sha256_drift" in e for e in g7_stale["errors"])

    # 2. seatbelt_enforced=False -> FAIL
    rep_no_sb, _ = _build_full_report_and_cosign()
    rep_no_sb["judge_config"]["seatbelt_enforced"] = False
    g7_no_sb = _eval(rep_no_sb, "no_seatbelt")
    assert g7_no_sb["status"] == "FAIL"
    assert any("seatbelt_enforced" in e for e in g7_no_sb["errors"])

    # 3. formal_dataset_overlap_count=1 -> FAIL
    rep_overlap, _ = _build_full_report_and_cosign()
    rep_overlap["formal_dataset_overlap_count"] = 1
    g7_overlap = _eval(rep_overlap, "overlap_1")
    assert g7_overlap["status"] == "FAIL"
    assert any("formal_dataset_overlap_count" in e for e in g7_overlap["errors"])

    # 4. Flipped SIGNED without cosign_record on live report -> FAIL closed
    rep_unsigned_flip, _ = _build_full_report_and_cosign()
    rep_unsigned_flip["human_expert_cosign_status"] = "SIGNED"
    g7_missing_cs = _eval(rep_unsigned_flip, "missing_cosign")
    assert g7_missing_cs["status"] == "FAIL"
    assert any("signed_cosign_record_missing" in e for e in g7_missing_cs["errors"])

    # 5. Valid SIGNED with verified human_expert_cosign_record (15/16, 0 severe false passes) -> PASS
    rep_ok, cs_ok = _build_full_report_and_cosign(agree=15)
    rep_ok["human_expert_cosign_status"] = "SIGNED"
    rep_ok["human_expert_cosign_record"] = cs_ok
    g7_ok = _eval(rep_ok, "signed_ok")
    assert g7_ok["status"] == "PASS", g7_ok["errors"]
    assert g7_ok["ok"] is True
    assert g7_ok["metrics"]["cosign_verified"] is True

    # 6. SIGNED with tampered packet_sha256 on BLIND-05 -> FAIL
    rep_bad_pkt, cs_bad_pkt = _build_full_report_and_cosign(agree=16)
    cs_bad_pkt["cases"]["BLIND-05"]["packet_sha256"] = "f" * 64
    rep_bad_pkt["human_expert_cosign_status"] = "SIGNED"
    rep_bad_pkt["human_expert_cosign_record"] = cs_bad_pkt
    g7_bad_pkt = _eval(rep_bad_pkt, "signed_bad_pkt")
    assert g7_bad_pkt["status"] == "FAIL"
    assert any("packet_sha256 mismatch" in e for e in g7_bad_pkt["errors"])

    # 7. SIGNED with human_judge_agreement_count == 13 -> FAIL
    rep_low_agr, cs_low_agr = _build_full_report_and_cosign(agree=13)
    rep_low_agr["human_expert_cosign_status"] = "SIGNED"
    rep_low_agr["human_expert_cosign_record"] = cs_low_agr
    g7_low_agr = _eval(rep_low_agr, "signed_low_agree")
    assert g7_low_agr["status"] == "FAIL"
    assert any("human_judge_agreement_count" in e for e in g7_low_agr["errors"])

    # 8. SIGNED with human_severe_error_false_passes == 1 -> FAIL
    rep_fp, cs_fp = _build_full_report_and_cosign(agree=16, human_false_pass=True)
    rep_fp["human_expert_cosign_status"] = "SIGNED"
    rep_fp["human_expert_cosign_record"] = cs_fp
    g7_fp = _eval(rep_fp, "signed_false_pass")
    assert g7_fp["status"] == "FAIL"
    assert any("human_severe_error_false_passes" in e for e in g7_fp["errors"])

    # 9. SIGNED with missing BLIND-16 -> FAIL
    rep_miss_case, cs_miss_case = _build_full_report_and_cosign(agree=16)
    del cs_miss_case["cases"]["BLIND-16"]
    rep_miss_case["human_expert_cosign_status"] = "SIGNED"
    rep_miss_case["human_expert_cosign_record"] = cs_miss_case
    g7_miss_case = _eval(rep_miss_case, "signed_missing_blind16")
    assert g7_miss_case["status"] == "FAIL"
    assert any("BLIND-16" in e for e in g7_miss_case["errors"])


def test_g8_fail_closed_on_judge_protocol_prompt_sha_drift() -> None:
    proto = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    drifted = copy.deepcopy(proto)
    drifted["judge_protocol"]["prompt_sha256"] = "0" * 64
    drifted["protocol_sha256"] = compute_protocol_sha256(drifted)
    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=drifted,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert checklist["gate_statuses"]["G8"] == "FAIL"
    assert any("judge_protocol.prompt_sha256" in err for err in checklist["gates"]["G8"]["errors"])


# ---------------------------------------------------------------------------
# 4. Fail-Closed Rejection on Digest Drift, Unauthorized Unlock & Leakage Injection
# ---------------------------------------------------------------------------


def test_g8_fail_closed_on_authorized_true_without_signed_record() -> None:
    base_protocol = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    locked_sha = base_protocol["protocol_sha256"]

    # Case A: accidentally flipped authorized=True (even with recomputed protocol_sha256)
    flipped = copy.deepcopy(base_protocol)
    flipped["authorized"] = True
    flipped["phase7_status"] = "AUTHORIZED"
    flipped["protocol_sha256"] = compute_protocol_sha256(flipped)

    res_flipped = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=flipped,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert res_flipped["gate_statuses"]["G8"] == "FAIL"
    assert any("authorized=True rejected fail-closed" in err for err in res_flipped["gates"]["G8"]["errors"])
    assert res_flipped["phase7_authorized"] is False
    assert res_flipped["phase7_launch_allowed"] is False

    # Case B: forged authorization_record with wrong locked_protocol_sha256
    forged_rec = {
        "signer": "principal_investigator",
        "signed_at_utc": "2026-12-15T00:00:00Z",
        "authorization_statement": "Explicitly authorize Phase 7 formal 64-run execution.",
        "locked_protocol_sha256": "0" * 64,
    }
    forged_rec["signature_sha256"] = digest(forged_rec)
    forged = copy.deepcopy(base_protocol)
    forged["authorized"] = True
    forged["phase7_status"] = "AUTHORIZED"
    forged["authorization_record"] = forged_rec
    forged["protocol_sha256"] = compute_protocol_sha256(forged)

    res_forged = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=forged,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert res_forged["gate_statuses"]["G8"] == "FAIL"
    assert any("locked_protocol_sha256 mismatch" in err for err in res_forged["gates"]["G8"]["errors"])

    # Case C: validly signed authorization_record bound to exact locked_sha
    valid_rec = {
        "signer": "principal_investigator",
        "signed_at_utc": "2026-12-15T00:00:00Z",
        "authorization_statement": "Explicitly authorize Phase 7 formal 64-run execution.",
        "locked_protocol_sha256": locked_sha,
    }
    valid_rec["signature_sha256"] = digest(valid_rec)
    unlocked = copy.deepcopy(base_protocol)
    unlocked["authorized"] = True
    unlocked["phase7_status"] = "AUTHORIZED"
    unlocked["authorization_record"] = valid_rec
    unlocked["protocol_sha256"] = compute_protocol_sha256(unlocked)

    res_unlocked = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=unlocked,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert res_unlocked["gate_statuses"]["G8"] == "PASS"
    assert res_unlocked["gates"]["G8"]["metrics"]["authorization_state"] == "SIGNED_AUTHORIZED"
    assert res_unlocked["phase7_authorized"] is True


@pytest.mark.parametrize(
    "drift_field",
    [
        "dataset_sha256",
        "method_sha256",
        "rubric_bank_sha256",
        "assets_manifest_sha256",
        "snapshot_sqlite_sha256",
    ],
)
def test_g8_fail_closed_on_binding_digest_drift(drift_field: str) -> None:
    proto = build_frozen_experiment_protocol(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, verify_live_digests=False)
    drifted = copy.deepcopy(proto)
    drifted["bindings"][drift_field] = "f" * 64
    drifted["protocol_sha256"] = compute_protocol_sha256(drifted)

    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        protocol=drifted,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert checklist["gate_statuses"]["G8"] == "FAIL"
    assert any(drift_field in err for err in checklist["gates"]["G8"]["errors"])


def test_g1_g6_g2_fail_closed_on_file_tamper_and_leak_injection(tmp_path: Path) -> None:
    broot = _copy_benchmark_v2_light(tmp_path)

    # 1. Tamper 1 byte in FORMAL-A-01 public_goal.json -> G1 FAIL + protocol build raises ValueError
    pg_path = broot / "phase4" / "raw_commissions" / "FORMAL-A-01" / "public_goal.json"
    pg_orig = pg_path.read_text(encoding="utf-8")
    pg_path.write_text(pg_orig + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Phase 4 dataset digest verification failed"):
        build_frozen_experiment_protocol(
            repo_root=REPO_ROOT,
            benchmark_root=broot,
            verify_live_digests=True,
            verify_runtime_binaries=False,
        )

    proto_nofiles = build_frozen_experiment_protocol(
        repo_root=REPO_ROOT,
        benchmark_root=broot,
        verify_live_digests=False,
    )
    chk_g1 = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=broot,
        protocol=proto_nofiles,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert chk_g1["gate_statuses"]["G1"] == "FAIL"
    assert any("public_goal.json SHA-256 drift" in e for e in chk_g1["gates"]["G1"]["errors"])

    # Restore public_goal.json
    pg_path.write_text(pg_orig, encoding="utf-8")

    # 2. Tamper 1 byte in FORMAL-A-01 rubric card -> G6 FAIL
    rub_path = broot / "phase5" / "rubrics" / "FORMAL-A-01.json"
    rub_doc = json.loads(rub_path.read_text(encoding="utf-8"))
    rub_orig = rub_path.read_text(encoding="utf-8")
    rub_doc["task_objective"]["summary"] += " (tampered)"
    rub_path.write_text(json.dumps(rub_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    chk_g6 = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=broot,
        protocol=proto_nofiles,
        leakage_audit={"ok": True, "violation_count": 0},
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert chk_g6["gate_statuses"]["G6"] == "FAIL"
    assert any("rubric_sha256 drift" in e or "rubric_bank_sha256 mismatch" in e for e in chk_g6["gates"]["G6"]["errors"])
    rub_path.write_text(rub_orig, encoding="utf-8")

    # 3. Inject personal path + Feishu link + secret into a phase4 deliverable -> audit FAIL & G2 FAIL
    leak_file = broot / "phase4" / "coverage_gap_report.md"
    leak_file.write_text(
        leak_file.read_text(encoding="utf-8")
        + "\nLeaked: /Users/alice/private/key sk-1234567890abcdef123456 https://acme.feishu.cn/docx/xyz123\n",
        encoding="utf-8",
    )
    audit_fail = run_leakage_and_blinding_audit(repo_root=REPO_ROOT, benchmark_root=broot, write_outputs=False)
    assert audit_fail["ok"] is False
    assert audit_fail["checks"]["content_hygiene"]["personal_path_leaks"] >= 1
    assert audit_fail["checks"]["content_hygiene"]["secret_leaks"] >= 1
    assert audit_fail["checks"]["content_hygiene"]["feishu_link_leaks"] >= 1

    chk_g2 = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=broot,
        protocol=proto_nofiles,
        leakage_audit=audit_fail,
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert chk_g2["gate_statuses"]["G2"] == "FAIL"


# ---------------------------------------------------------------------------
# 5. CLI End-to-End Execution & Zero Personal Paths in All Generated Outputs
# ---------------------------------------------------------------------------


def test_cli_generates_clean_outputs_with_zero_personal_paths(tmp_path: Path) -> None:
    out_dir = tmp_path / "phase6_out"
    missing_g7 = tmp_path / "absent_g7.json"

    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_benchmark_v2_gates.py"),
            "--output-dir",
            str(out_dir),
            "--judge-calibration-report",
            str(missing_g7),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["gate_statuses"] == {
        "G1": "PASS",
        "G2": "PASS",
        "G3": "PASS",
        "G4": "PASS",
        "G5": "PASS",
        "G6": "PASS",
        "G7": "PENDING_CALIBRATION",
        "G8": "PASS",
    }
    assert summary["phase7_authorized"] is False
    assert summary["phase7_launch_allowed"] is False

    expected_files = (
        "experiment_protocol_frozen.json",
        "leakage_and_blinding_audit.json",
        "leakage_and_blinding_audit.md",
        "g1_g8_release_checklist.json",
        "g1_g8_release_checklist.md",
    )
    for fname in expected_files:
        fpath = out_dir / fname
        assert fpath.is_file(), f"Missing generated deliverable: {fname}"
        txt = fpath.read_text(encoding="utf-8")
        assert not PERSONAL_PATH_RE.search(txt), f"Personal path leaked in {fname}"
        assert not SECRET_OR_FEISHU_RE.search(txt), f"Secret or Feishu URL leaked in {fname}"

    # Strict mode exits 1 while G7 is PENDING_CALIBRATION
    proc_strict_pending = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_benchmark_v2_gates.py"),
            "--output-dir",
            str(out_dir),
            "--judge-calibration-report",
            str(missing_g7),
            "--strict-all-gates",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_strict_pending.returncode == 1

    # Strict mode exits 0 when synthetic signed G7 passes
    signed_g7 = _write_g7_report(tmp_path / "signed_g7.json", _make_valid_g7_payload(cosign="SIGNED", agreement=15))
    proc_strict_pass = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "verify_benchmark_v2_gates.py"),
            "--output-dir",
            str(out_dir),
            "--judge-calibration-report",
            str(signed_g7),
            "--strict-all-gates",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_strict_pass.returncode == 0, proc_strict_pass.stderr
    strict_summary = json.loads(proc_strict_pass.stdout)
    assert strict_summary["gate_statuses"]["G7"] == "PASS"
    assert strict_summary["overall_status"] == "ALL_GATES_PASS_READY_FOR_AUTHORIZATION"
    assert strict_summary["phase7_launch_allowed"] is False


def test_live_generated_phase6_outputs_have_zero_personal_paths() -> None:
    phase6_dir = BENCH_ROOT / "phase6"
    for fname in (
        "experiment_protocol_frozen.json",
        "leakage_and_blinding_audit.json",
        "leakage_and_blinding_audit.md",
        "g1_g8_release_checklist.json",
        "g1_g8_release_checklist.md",
    ):
        fpath = phase6_dir / fname
        assert fpath.is_file(), f"Run scripts/verify_benchmark_v2_gates.py first; missing {fname}"
        txt = fpath.read_text(encoding="utf-8")
        assert not PERSONAL_PATH_RE.search(txt), f"Personal path leaked in runs/benchmark_v2/phase6/{fname}"
        assert not SECRET_OR_FEISHU_RE.search(txt), f"Secret or Feishu URL leaked in runs/benchmark_v2/phase6/{fname}"
