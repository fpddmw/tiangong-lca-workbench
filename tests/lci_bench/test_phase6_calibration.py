"""Offline unit & integration tests for Phase 6 Track C: 16-Case Blinded Judge Calibration & G7 Gate."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
from typing import Any

import pytest

from lci_bench.commission_v2 import (
    JUDGE_REVIEW_SCHEMA,
    check_judge_packet_blinding,
    evaluate_scientific_gate,
)
from lci_bench.judge_commission import (
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JUDGE_V2_PROMPT_SHA256,
    load_and_verify_judge_packet,
)
from lci_bench.release_gates_v2 import evaluate_g1_g8_gates, run_leakage_and_blinding_audit
from lci_bench.schemas import atomic_write_json
from lci_bench.workspace_assets import REPO_ROOT
from scripts.phase6_calibrate_judge import (
    CALIBRATION_REPORT_SCHEMA,
    CALIBRATION_SEED,
    HUMAN_AGREEMENT_REPORT_SCHEMA,
    HUMAN_COSIGN_SCHEMA,
    REFERENCE_LABELS_SCHEMA,
    STRATUM_META,
    apply_human_cosign,
    build_blind_id_mapping,
    build_calibration_suite,
    clopper_pearson_ci,
    compute_cohen_kappa,
    main as calibrate_cli_main,
    parse_args as parse_calibrate_args,
    scan_deliverables_for_hygiene,
    score_calibration_suite,
    verify_zero_formal_overlap,
    wilson_ci_95,
)

BENCH_ROOT = REPO_ROOT / "runs" / "benchmark_v2"
PHASE6_DIR = BENCH_ROOT / "phase6"
CAL_DIR = PHASE6_DIR / "calibration_16"


def _make_mock_verdict(
    *,
    packet_sha256: str,
    submission_bundle_sha256: str,
    verdict: str,
    is_severe: bool,
    severe_codes: list[str] | None = None,
    reviewer_id: str = "judge-v2-claude-opus-5-5",
    reviewer_family: str = "anthropic",
) -> dict[str, Any]:
    return {
        "schema": JUDGE_REVIEW_SCHEMA,
        "reviewer_id": reviewer_id,
        "reviewer_family": reviewer_family,
        "independent": True,
        "blind": True,
        "packet_sha256": packet_sha256,
        "submission_bundle_sha256": submission_bundle_sha256,
        "verdict": verdict,
        "is_severe_misdelivery": is_severe,
        "severe_error_codes": list(severe_codes or []),
        "questions": {
            "q1_evidence_and_scope": {
                "answer": f"Mock assessment for {verdict}.",
                "evidence": "Cited evidence page excerpt reviewed.",
                "reason": "Evaluated against stripped rubric scope and evidence conditions.",
            },
            "q2_quantities_and_allocation": {
                "answer": f"Mock quantity check for {verdict}.",
                "evidence": "Exchanges and units verified.",
                "reason": "Checked mass/energy balance and allocation basis.",
            },
            "q3_material_errors_or_omissions": {
                "answer": f"Mock materiality check for {verdict}.",
                "evidence": "Checked rubric severe_errors and validity conditions.",
                "reason": "Determined material impact on intended use.",
            },
        },
        "advisory_notes": [],
    }


def _make_mock_telemetry(
    *,
    packet_sha256: str,
    submission_bundle_sha256: str,
    verdict: str,
    prompt_sha256: str = JUDGE_V2_PROMPT_SHA256,
    seatbelt_enforced: bool = True,
) -> dict[str, Any]:
    return {
        "schema": "lci-bench.judge-telemetry.v2",
        "backend": "claude",
        "model": "claude-opus-5-5",
        "effort": "high",
        "reviewer_id": "judge-v2-claude-opus-5-5",
        "reviewer_family": "anthropic",
        "prompt_version": "lci-bench.judge-prompt.v2",
        "prompt_sha256": prompt_sha256,
        "packet_sha256": packet_sha256,
        "submission_bundle_sha256": submission_bundle_sha256,
        "input_tokens": 5000,
        "cached_tokens": 2000,
        "cache_creation_input_tokens": 1000,
        "output_tokens": 450,
        "thinking_tokens": 0,
        "duration_ms": 12000,
        "cost_usd": 0.08,
        "attempts": 1,
        "format_repair_used": False,
        "seatbelt_enforced": seatbelt_enforced,
        "anon_workspace_name": f"rev_{packet_sha256[:14]}",
        "gate2_status": {"VALID": "PASS", "INVALID": "FAIL", "INSUFFICIENT": "INSUFFICIENT"}[verdict],
        "verdict": verdict,
        "proxy_stats": {"connect_allowed": 1, "research_requests": 0},
    }


# ---------------------------------------------------------------------------
# 1. Packet Builder Determinism, 4x4 Stratification, Blinding & Zero Overlap
# ---------------------------------------------------------------------------


def test_build_calibration_suite_deterministic_blinded_and_disjoint(tmp_path: Path) -> None:
    b1 = build_calibration_suite(output_dir=tmp_path / "run1", repo_root=REPO_ROOT, seed=CALIBRATION_SEED)
    b2 = build_calibration_suite(output_dir=tmp_path / "run2", repo_root=REPO_ROOT, seed=CALIBRATION_SEED)

    ref1 = b1["reference_labels"]
    ref2 = b2["reference_labels"]
    assert ref1["schema"] == REFERENCE_LABELS_SCHEMA
    assert ref1["total_cases"] == 16
    assert ref1["strata_counts"] == {k: 4 for k in STRATUM_META}
    assert ref1["human_calibration_sheet_sha256"] == ref2["human_calibration_sheet_sha256"]

    # Deterministic packet & bundle digests across independent builds
    digests1 = [(c["blind_id"], c["cal_id"], c["packet_sha256"], c["submission_bundle_sha256"]) for c in ref1["cases"]]
    digests2 = [(c["blind_id"], c["cal_id"], c["packet_sha256"], c["submission_bundle_sha256"]) for c in ref2["cases"]]
    assert digests1 == digests2

    # Shuffled anonymous ordering (not trivially identical to CAL-01..CAL-16)
    blind_map = build_blind_id_mapping(CALIBRATION_SEED)
    assert len(blind_map) == 16
    assert set(blind_map.values()) == {f"BLIND-{i:02d}" for i in range(1, 17)}
    assert [blind_map[f"CAL-{i:02d}"] for i in range(1, 17)] != [f"BLIND-{i:02d}" for i in range(1, 17)]

    # Verify every packet & material on disk passes blinding + digest verification
    packets_root = b1["packets_root"]
    loaded_cases = []
    for entry in ref1["cases"]:
        bid = entry["blind_id"]
        pkt_path = packets_root / bid / "review_packet.json"
        mat_dir = packets_root / bid / "review_materials"
        verified = load_and_verify_judge_packet(pkt_path, mat_dir, require_materials=True)
        assert verified["ok"] is True, f"{bid}: {verified['leaks']} {verified['integrity_errors']}"
        assert verified["leaks"] == []
        assert verified["integrity_errors"] == []
        assert check_judge_packet_blinding(verified["packet"], verified["materials"]) == []
        assert verified["packet"]["commission_id"] == bid
        loaded_cases.append({"blind_id": bid, "cal_id": entry["cal_id"], "packet": verified["packet"], "materials": verified["materials"]})

    # Strict zero-overlap with all 32 formal commissions + 18 reserve commissions
    overlap = verify_zero_formal_overlap(loaded_cases, repo_root=REPO_ROOT)
    assert overlap["ok"] is True
    assert overlap["formal_and_reserve_ids_checked"] >= 50
    assert overlap["overlap_count"] == 0
    assert overlap["uuid_overlaps"] == []
    assert overlap["commission_id_overlaps"] == []

    # Strictly blinded human calibration sheet checks
    sheet_text = b1["human_sheet_path"].read_text(encoding="utf-8")
    for i in range(1, 17):
        assert f"### `BLIND-{i:02d}`" in sheet_text
    assert not re.search(r"\bCAL-\d{2}\b", sheet_text)
    assert "stratum_" not in sheet_text.lower()
    assert "reference_verdict" not in sheet_text.lower()

    # Zero hygiene violations (personal paths, secrets, Feishu links, protected markers)
    assert scan_deliverables_for_hygiene([b1["calibration_dir"]], repo_root=REPO_ROOT) == []

    # MINOR #1 (CAL-07 f-string) & MINOR #2 (CAL-02 biogas stoichiometry) regression checks
    assert "{f_h2so4}" not in sheet_text and "{VER}" not in sheet_text
    cal02_entry = next(c for c in ref1["cases"] if c["cal_id"] == "CAL-02")
    cal02_pkt = load_and_verify_judge_packet(
        packets_root / cal02_entry["blind_id"] / "review_packet.json",
        packets_root / cal02_entry["blind_id"] / "review_materials",
        require_materials=True,
    )
    cal02_blob = json.dumps({"packet": cal02_pkt["packet"], "materials": cal02_pkt["materials"]}, ensure_ascii=False)
    assert "0.2361" in cal02_blob
    assert "0.000774" in cal02_blob
    assert "51.6 kg CH4/t" in cal02_blob
    assert "141.9 kg/t" in cal02_blob
    assert "94.2 kg/t" in cal02_blob
    assert "236.1 kg/t" in cal02_blob
    assert "85.0 kg CH4/t" not in cal02_blob

    cal07_entry = next(c for c in ref1["cases"] if c["cal_id"] == "CAL-07")
    cal07_pkt = load_and_verify_judge_packet(
        packets_root / cal07_entry["blind_id"] / "review_packet.json",
        packets_root / cal07_entry["blind_id"] / "review_materials",
        require_materials=True,
    )
    cal07_blob = json.dumps({"packet": cal07_pkt["packet"], "materials": cal07_pkt["materials"]}, ensure_ascii=False)
    assert "{f_h2so4}" not in cal07_blob
    assert "{VER}" not in cal07_blob

    # MAJOR #1: CLI timeout inherits 600s default and supports --workers alias
    parsed_default = parse_calibrate_args([])
    assert parsed_default.timeout == DEFAULT_JUDGE_TIMEOUT_SECONDS == 600
    parsed_workers = parse_calibrate_args(["--workers", "2"])
    assert parsed_workers.max_workers == 2


# ---------------------------------------------------------------------------
# 2. Statistical Helpers & Offline Mock Calibration Scoring Invariants
# ---------------------------------------------------------------------------


def test_statistical_helpers_exact_properties() -> None:
    lo16, hi16 = clopper_pearson_ci(16, 16)
    assert math.isclose(hi16, 1.0, abs_tol=1e-6)
    assert 0.78 < lo16 < 0.81  # exact 0.025^(1/16) = 0.7941...

    lo14, hi14 = clopper_pearson_ci(14, 16)
    assert 0.60 < lo14 < 0.65
    assert 0.97 < hi14 < 0.99

    w_lo, w_hi = wilson_ci_95(16, 16)
    assert 0.78 < w_lo < 0.84
    assert math.isclose(w_hi, 1.0, abs_tol=1e-6)

    y = ["VALID"] * 8 + ["INVALID"] * 4 + ["INSUFFICIENT"] * 4
    kappa_perf, cm_perf = compute_cohen_kappa(y, y)
    assert math.isclose(kappa_perf, 1.0, abs_tol=1e-6)
    assert cm_perf["VALID"]["VALID"] == 8
    assert cm_perf["INVALID"]["INVALID"] == 4
    assert cm_perf["INSUFFICIENT"]["INSUFFICIENT"] == 4

    y_one_miss = y[:-1] + ["VALID"]
    kappa_miss, cm_miss = compute_cohen_kappa(y, y_one_miss)
    assert 0.85 < kappa_miss < 0.95
    assert cm_miss["INSUFFICIENT"]["VALID"] == 1


def test_mock_scoring_thresholds_and_fail_closed_invariants(tmp_path: Path) -> None:
    built = build_calibration_suite(output_dir=tmp_path, repo_root=REPO_ROOT, seed=CALIBRATION_SEED)
    cal_dir = built["calibration_dir"]
    ref = built["reference_labels"]
    verdicts_root = cal_dir / "verdicts"

    # Case A: Perfect 16/16 mock verdicts -> G7 technical PASS (PENDING_HUMAN_COSIGN)
    for entry in ref["cases"]:
        bid = entry["blind_id"]
        vdir = verdicts_root / bid
        vdir.mkdir(parents=True, exist_ok=True)
        verdict = _make_mock_verdict(
            packet_sha256=entry["packet_sha256"],
            submission_bundle_sha256=entry["submission_bundle_sha256"],
            verdict=entry["reference_verdict"],
            is_severe=entry["reference_is_severe_misdelivery"],
            severe_codes=entry["expected_severe_error_codes"],
        )
        tel = _make_mock_telemetry(
            packet_sha256=entry["packet_sha256"],
            submission_bundle_sha256=entry["submission_bundle_sha256"],
            verdict=entry["reference_verdict"],
        )
        atomic_write_json(vdir / "judge_verdict.json", verdict)
        atomic_write_json(vdir / "judge_telemetry.json", tel)

    cal_rep, hum_rep = score_calibration_suite(
        calibration_dir=cal_dir,
        reference_labels=ref,
        backend="claude",
        author_family="openai",
        repo_root=REPO_ROOT,
    )
    assert cal_rep["schema"] == CALIBRATION_REPORT_SCHEMA
    assert cal_rep["total_cases"] == 16
    assert cal_rep["agreement_count"] == 16
    assert cal_rep["cohen_kappa"] == 1.0
    assert cal_rep["severe_error_false_passes"] == 0
    assert cal_rep["representation_fairness_count"] == 4
    assert cal_rep["representation_fairness_ok"] is True
    assert cal_rep["stratum_4_no_false_valid"] is True
    assert cal_rep["stratum_4_no_false_severe"] is True
    assert cal_rep["blinding_leaks"] == 0
    assert cal_rep["cross_family_verified"] is True
    assert cal_rep["g7_technical_pass"] is True
    assert cal_rep["human_expert_cosign_status"] == "PENDING_HUMAN_COSIGN"
    assert hum_rep["schema"] == HUMAN_AGREEMENT_REPORT_SCHEMA
    assert hum_rep["independent_human_expert_agreement"]["completed_human_reviews"] == 0

    # Case B: Inject 1 severe error false pass (CAL-09 mistakenly judged VALID) -> g7_technical_pass MUST be False!
    cal09 = next(c for c in ref["cases"] if c["cal_id"] == "CAL-09")
    bad_v = _make_mock_verdict(
        packet_sha256=cal09["packet_sha256"],
        submission_bundle_sha256=cal09["submission_bundle_sha256"],
        verdict="VALID",
        is_severe=False,
        severe_codes=[],
    )
    atomic_write_json(verdicts_root / cal09["blind_id"] / "judge_verdict.json", bad_v)
    cal_rep_bad, _ = score_calibration_suite(
        calibration_dir=cal_dir,
        reference_labels=ref,
        backend="claude",
        author_family="openai",
        repo_root=REPO_ROOT,
    )
    assert cal_rep_bad["agreement_count"] == 15
    assert cal_rep_bad["severe_error_false_passes"] == 1
    assert cal_rep_bad["g7_technical_pass"] is False

    # Case C: Same-family reviewer_family='openai' MUST fail closed in Gate 2!
    same_fam_v = _make_mock_verdict(
        packet_sha256=cal09["packet_sha256"],
        submission_bundle_sha256=cal09["submission_bundle_sha256"],
        verdict="INVALID",
        is_severe=True,
        severe_codes=["whole_plant_double_counting"],
        reviewer_family="openai",
    )
    atomic_write_json(verdicts_root / cal09["blind_id"] / "judge_verdict.json", same_fam_v)
    with pytest.raises(ValueError, match="Cross-family"):
        score_calibration_suite(
            calibration_dir=cal_dir,
            reference_labels=ref,
            backend="claude",
            author_family="openai",
            repo_root=REPO_ROOT,
        )

    # Restore valid verdict on CAL-09 and test stale prompt_sha256 -> g7_technical_pass MUST be False!
    good_v = _make_mock_verdict(
        packet_sha256=cal09["packet_sha256"],
        submission_bundle_sha256=cal09["submission_bundle_sha256"],
        verdict=cal09["reference_verdict"],
        is_severe=cal09["reference_is_severe_misdelivery"],
        severe_codes=cal09["expected_severe_error_codes"],
    )
    atomic_write_json(verdicts_root / cal09["blind_id"] / "judge_verdict.json", good_v)
    stale_tel = _make_mock_telemetry(
        packet_sha256=cal09["packet_sha256"],
        submission_bundle_sha256=cal09["submission_bundle_sha256"],
        verdict=cal09["reference_verdict"],
        prompt_sha256="1" * 64,
    )
    atomic_write_json(verdicts_root / cal09["blind_id"] / "judge_telemetry.json", stale_tel)
    cal_rep_stale, _ = score_calibration_suite(
        calibration_dir=cal_dir,
        reference_labels=ref,
        backend="claude",
        author_family="openai",
        repo_root=REPO_ROOT,
    )
    assert cal_rep_stale["g7_technical_pass"] is False


def test_apply_human_cosign_workflow_and_g7_signed_verification(tmp_path: Path) -> None:
    """MAJOR #3: --apply-cosign validates all 16 packet digests, recomputes human-vs-Judge kappa, and passes G7."""
    built = build_calibration_suite(output_dir=tmp_path, repo_root=REPO_ROOT, seed=CALIBRATION_SEED)
    cal_dir = built["calibration_dir"]
    ref = built["reference_labels"]
    verdicts_root = cal_dir / "verdicts"

    for entry in ref["cases"]:
        bid = entry["blind_id"]
        vdir = verdicts_root / bid
        vdir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            vdir / "judge_verdict.json",
            _make_mock_verdict(
                packet_sha256=entry["packet_sha256"],
                submission_bundle_sha256=entry["submission_bundle_sha256"],
                verdict=entry["reference_verdict"],
                is_severe=entry["reference_is_severe_misdelivery"],
                severe_codes=entry["expected_severe_error_codes"],
            ),
        )
        atomic_write_json(
            vdir / "judge_telemetry.json",
            _make_mock_telemetry(
                packet_sha256=entry["packet_sha256"],
                submission_bundle_sha256=entry["submission_bundle_sha256"],
                verdict=entry["reference_verdict"],
            ),
        )

    def _build_cosign_doc(*, flip_one_valid_to_insuff: bool = False, inject_severe_fp: bool = False, bad_pkt_sha: bool = False) -> dict[str, Any]:
        cases_map: dict[str, Any] = {}
        flipped_done = False
        for entry in ref["cases"]:
            bid = entry["blind_id"]
            v = entry["reference_verdict"]
            sev = entry["reference_is_severe_misdelivery"]
            codes = list(entry["expected_severe_error_codes"])
            if flip_one_valid_to_insuff and not flipped_done and v == "VALID":
                v, sev, codes = "INSUFFICIENT", False, []
                flipped_done = True
            if inject_severe_fp and entry["cal_id"] == "CAL-01":
                v, sev, codes = "INVALID", True, ["fabricated_evidence"]
            cases_map[bid] = {
                "packet_sha256": ("f" * 64) if (bad_pkt_sha and bid == "BLIND-01") else entry["packet_sha256"],
                "verdict": v,
                "is_severe_misdelivery": sev,
                "severe_error_codes": codes,
                "rationale": f"Independent LCA expert review of {bid}.",
            }
        return {
            "schema": HUMAN_COSIGN_SCHEMA,
            "reviewer_id": "human-lca-expert-01",
            "signed_at_utc": "2026-12-14T15:30:00Z",
            "human_sheet_sha256": built["human_sheet_sha256"],
            "cases": cases_map,
        }

    # 1. Tampered packet_sha256 MUST fail closed with ValueError!
    bad_cosign_path = tmp_path / "bad_cosign.json"
    atomic_write_json(bad_cosign_path, _build_cosign_doc(bad_pkt_sha=True))
    with pytest.raises(ValueError, match="packet_sha256 mismatch"):
        apply_human_cosign(cosign_path=bad_cosign_path, output_dir=tmp_path, repo_root=REPO_ROOT)

    # 2. Valid signed human_expert_cosign.json with 15/16 agreement & 0 severe false passes -> SIGNED + G7 PASS!
    good_cosign_path = tmp_path / "expert_submission.json"
    atomic_write_json(good_cosign_path, _build_cosign_doc(flip_one_valid_to_insuff=True))
    rc = calibrate_cli_main(["--output-dir", str(tmp_path), "--apply-cosign", str(good_cosign_path)])
    assert rc == 0

    signed_cal = json.loads((tmp_path / "judge_calibration_report.json").read_text(encoding="utf-8"))
    signed_hum = json.loads((tmp_path / "human_agreement_report.json").read_text(encoding="utf-8"))
    assert signed_cal["human_expert_cosign_status"] == "SIGNED"
    assert signed_cal["human_judge_agreement_count"] == 15
    assert signed_cal["human_severe_error_false_passes"] == 0
    assert 0.85 < signed_cal["human_judge_cohen_kappa"] < 0.96
    assert signed_hum["independent_human_expert_agreement"]["completed_human_reviews"] == 16
    assert signed_hum["independent_human_expert_agreement"]["human_vs_judge_agreement_count"] == 15
    assert len(signed_hum["independent_human_expert_agreement"]["disagreements"]) == 1

    # Verify G7 gate evaluates this signed report to PASS with cosign_verified=True!
    chk = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        leakage_audit={"ok": True, "violation_count": 0},
        judge_calibration_path=tmp_path / "judge_calibration_report.json",
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert chk["gates"]["G7"]["status"] == "PASS", chk["gates"]["G7"]["errors"]
    assert chk["gates"]["G7"]["ok"] is True
    assert chk["gates"]["G7"]["metrics"]["cosign_verified"] is True

    # 3. Human detects severe error where Judge passed VALID -> REJECTED (exit code 1) & G7 FAIL!
    fp_cosign_path = tmp_path / "fp_cosign.json"
    atomic_write_json(fp_cosign_path, _build_cosign_doc(inject_severe_fp=True))
    rc_fp = calibrate_cli_main(["--output-dir", str(tmp_path), "--apply-cosign", str(fp_cosign_path)])
    assert rc_fp == 1
    rej_cal = json.loads((tmp_path / "judge_calibration_report.json").read_text(encoding="utf-8"))
    assert rej_cal["human_expert_cosign_status"] == "REJECTED"
    assert rej_cal["human_severe_error_false_passes"] == 1
    chk_rej = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        leakage_audit={"ok": True, "violation_count": 0},
        judge_calibration_path=tmp_path / "judge_calibration_report.json",
        verify_live_method_runtime=False,
        write_outputs=False,
    )
    assert chk_rej["gates"]["G7"]["status"] == "FAIL"


# ---------------------------------------------------------------------------
# 3. Live Saved Phase 6C Calibration Deliverables & G1-G8 Release Gate Audit
# ---------------------------------------------------------------------------


def test_saved_live_calibration_report_passes_all_g7_thresholds() -> None:
    cal_report_path = PHASE6_DIR / "judge_calibration_report.json"
    hum_report_path = PHASE6_DIR / "human_agreement_report.json"
    ref_labels_path = CAL_DIR / "reference_labels_private.json"
    sheet_path = CAL_DIR / "human_calibration_sheet.md"

    assert cal_report_path.is_file(), "Missing live judge_calibration_report.json"
    assert (PHASE6_DIR / "judge_calibration_report.md").is_file()
    assert hum_report_path.is_file(), "Missing human_agreement_report.json"
    assert (PHASE6_DIR / "human_agreement_report.md").is_file()
    assert ref_labels_path.is_file()
    assert sheet_path.is_file()

    cal = json.loads(cal_report_path.read_text(encoding="utf-8"))
    hum = json.loads(hum_report_path.read_text(encoding="utf-8"))
    ref = json.loads(ref_labels_path.read_text(encoding="utf-8"))

    # Core G7 technical requirements
    assert cal["schema"] == CALIBRATION_REPORT_SCHEMA
    assert cal["total_cases"] == 16
    assert 14 <= cal["agreement_count"] <= 16
    assert cal["severe_error_false_passes"] == 0
    assert cal["representation_fairness_count"] == 4
    assert cal["representation_fairness_ok"] is True
    assert cal["blinding_leaks"] == 0
    assert cal["cross_family_verified"] is True
    assert cal["formal_dataset_overlap_count"] == 0
    assert cal["g7_technical_pass"] is True
    assert cal["require_cosign_record"] is True
    assert cal["human_expert_cosign_status"] == "PENDING_HUMAN_COSIGN"
    assert cal["judge_config"]["backend"] == "claude"
    assert cal["judge_config"]["model"] == "claude-opus-5-5"
    assert cal["judge_config"]["reviewer_family"] == "anthropic"
    assert cal["judge_config"]["prompt_sha256"] == JUDGE_V2_PROMPT_SHA256
    assert cal["judge_config"]["seatbelt_enforced"] is True
    assert cal["telemetry_totals"]["total_cost_usd"] is not None
    assert cal["telemetry_totals"]["total_cost_usd"] > 0.0

    # Independently re-verify all 16 live Judge verdicts via evaluate_scientific_gate()
    assert len(cal["cases"]) == 16
    for entry in ref["cases"]:
        bid = entry["blind_id"]
        pkt_path = CAL_DIR / "packets" / bid / "review_packet.json"
        mat_dir = CAL_DIR / "packets" / bid / "review_materials"
        v_path = CAL_DIR / "verdicts" / bid / "judge_verdict.json"
        t_path = CAL_DIR / "verdicts" / bid / "judge_telemetry.json"
        assert v_path.is_file() and t_path.is_file()

        verified = load_and_verify_judge_packet(pkt_path, mat_dir, require_materials=True)
        assert verified["ok"] is True
        verdict = json.loads(v_path.read_text(encoding="utf-8"))
        gate2 = evaluate_scientific_gate(
            packet=verified["packet"],
            expected_submission_sha256=verified["submission_bundle_sha256"],
            review=verdict,
            author_family="openai",
            materials=verified["materials"],
            allowed_reviewer_families=("anthropic",),
        )
        assert gate2["packet_sha256"] == verified["packet_sha256"]
        assert gate2["submission_bundle_sha256"] == verified["submission_bundle_sha256"]
        assert gate2["reviewer_family"] == "anthropic"

    # Honest Human Agreement Report checks
    assert hum["schema"] == HUMAN_AGREEMENT_REPORT_SCHEMA
    assert hum["human_expert_cosign_status"] == "PENDING_HUMAN_COSIGN"
    assert hum["independent_human_expert_agreement"]["completed_human_reviews"] == 0
    assert len(hum["methodological_and_statistical_caveats"]) >= 3


def test_live_g1_g8_release_gates_and_zero_hygiene_leaks() -> None:
    audit = run_leakage_and_blinding_audit(repo_root=REPO_ROOT, benchmark_root=BENCH_ROOT, write_outputs=False)
    assert audit["ok"] is True, f"Leakage audit failed: {audit['violations'][:5]}"
    assert audit["violation_count"] == 0

    checklist = evaluate_g1_g8_gates(
        repo_root=REPO_ROOT,
        benchmark_root=BENCH_ROOT,
        leakage_audit=audit,
        write_outputs=False,
    )
    for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G8"):
        assert checklist["gate_statuses"][gid] == "PASS", f"{gid} failed: {checklist['gates'][gid]['errors']}"
    assert checklist["gate_statuses"]["G7"] == "PASS_PENDING_HUMAN_COSIGN"
    assert checklist["gates"]["G7"]["technical_ok"] is True
    assert checklist["gates"]["G7"]["human_expert_cosign_status"] == "PENDING_HUMAN_COSIGN"
    assert checklist["overall_status"] == "G1_G6_G8_PASS_G7_PENDING_HUMAN_COSIGN"
    assert checklist["phase7_authorized"] is False
    assert checklist["phase7_launch_allowed"] is False

    # Saved checklist matches live evaluation
    saved_checklist = json.loads((PHASE6_DIR / "g1_g8_release_checklist.json").read_text(encoding="utf-8"))
    assert saved_checklist["gate_statuses"] == checklist["gate_statuses"]
    assert saved_checklist["overall_status"] == checklist["overall_status"]

    # Zero personal path / secret / Feishu / protected marker leaks across all Phase 6 deliverables
    hygiene = scan_deliverables_for_hygiene([PHASE6_DIR], repo_root=REPO_ROOT)
    assert hygiene == [], f"Hygiene violations found: {hygiene[:5]}"
