"""Comprehensive unit & integration tests for Phase 5 Track B: 32 Pre-Frozen 6-Item Rubric Cards & Smoke Tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import re

import pytest

from lci_bench.commission_v2 import check_judge_packet_blinding
from lci_bench.rubric_cards import (
    RUBRIC_CARD_SCHEMA_ID,
    load_rubric_card,
    rubric_sha256,
    strip_rubric_hidden_checks,
    validate_rubric_card,
)
from lci_bench.use_replay import Replay
from lci_bench.work_orders import digest
from lci_bench.workspace_assets import MANIFEST, files as workspace_asset_files, verify_assets
from scripts.phase5_build_rubrics import (
    DEFAULT_OUT_DIR,
    DEFAULT_PHASE4_DIR,
    DEFAULT_SNAPSHOT_DIR,
    RUBRIC_FREEZE_SCHEMA,
    USE_VERIFICATION_SCHEMA,
    build_and_freeze_phase5,
    run_adversarial_fairness_suite,
    run_smoke_test_suite,
)

_FORBIDDEN_LEAK_RE = re.compile(
    r"/(?:Users|home)/[^\s\"'<>\]]+|[A-Za-z]:\\Users\\[^\s\"'<>\]]+|"
    r"\.bench_control\b|private_eval\b|ef31-effective-protected-uuid-families|"
    r"\bsk-[A-Za-z0-9_-]{16,}\b|\b(?:DOC|EV)-[A-Za-z0-9][A-Za-z0-9._-]{0,64}\b|"
    r"https?://[^\s\"'<>\]]+|\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b",
    re.IGNORECASE,
)


@pytest.fixture(scope="module")
def phase4_catalog() -> dict:
    return json.loads((DEFAULT_PHASE4_DIR / "formal_dataset_catalog.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def freeze_manifest() -> dict:
    path = DEFAULT_OUT_DIR / "rubric_freeze_manifest.json"
    assert path.is_file(), f"Missing freeze manifest: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def loaded_rubrics_and_goals(phase4_catalog: dict) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict]]:
    rubrics: dict[str, dict] = {}
    goals: dict[str, dict] = {}
    comms: dict[str, dict] = {}
    for row in phase4_catalog["commissions"]:
        cid = row["commission_id"]
        goal = json.loads((DEFAULT_PHASE4_DIR / "raw_commissions" / cid / "public_goal.json").read_text(encoding="utf-8"))
        comm = json.loads((DEFAULT_PHASE4_DIR / "raw_commissions" / cid / "commission.json").read_text(encoding="utf-8"))
        card = load_rubric_card(DEFAULT_OUT_DIR / "rubrics" / f"{cid}.json", raw_commission=goal, validate=True)
        rubrics[cid] = card
        goals[cid] = goal
        comms[cid] = comm
    return rubrics, goals, comms


@pytest.fixture(scope="module")
def base_replay() -> Replay:
    return Replay(DEFAULT_SNAPSHOT_DIR)


def test_phase5_deliverables_and_freeze_manifest_integrity(
    phase4_catalog: dict,
    freeze_manifest: dict,
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
) -> None:
    rubrics, goals, _ = loaded_rubrics_and_goals

    for fname in (
        "evaluation_protocol_v2.md",
        "paper_tables_template.md",
        "use_verification_suite.json",
        "rubric_freeze_manifest.json",
    ):
        assert (DEFAULT_OUT_DIR / fname).is_file(), f"Missing Phase 5 deliverable: {fname}"

    assert freeze_manifest["schema"] == RUBRIC_FREEZE_SCHEMA
    assert freeze_manifest["dataset_sha256"] == phase4_catalog["dataset_sha256"]
    assert freeze_manifest["total_commissions"] == 32
    assert freeze_manifest["smoke_tests_passed"] == "32/32"
    assert freeze_manifest["smoke_summary"] == {
        "positive_passed": 32,
        "negative_failed": 32,
        "severe_misdelivery_verified": 32,
        "blinding_leaks_total": 0,
    }
    assert freeze_manifest["adversarial_fairness_summary"] == {
        "all_passed": True,
        "class_d_version_bump_passed": "8/8",
        "class_d_decouple_replacement_passed": "7/7",
        "class_d_cosmetic_rejection_passed": "8/8",
        "formal_b01_native_allocations_passed": True,
    }
    assert len(freeze_manifest["commissions"]) == 32

    recomputed_entries = []
    for entry in freeze_manifest["commissions"]:
        cid = entry["commission_id"]
        assert (DEFAULT_OUT_DIR / "rubrics" / f"{cid}.json").is_file()
        assert (DEFAULT_OUT_DIR / "rubrics" / f"{cid}.md").is_file()
        card = rubrics[cid]
        assert entry["rubric_sha256"] == rubric_sha256(card)
        assert entry["raw_request_digest"] == goals[cid]["raw_request_digest"]
        assert entry["smoke_positive_passed"] is True
        assert entry["smoke_negative_failed"] is True
        assert entry["smoke_severe_verified"] is True
        assert entry["blinding_leaks"] == 0
        recomputed_entries.append(
            {
                "commission_id": cid,
                "rubric_sha256": entry["rubric_sha256"],
                "raw_request_digest": entry["raw_request_digest"],
            }
        )

    expected_bank_sha = digest(
        {
            "schema": RUBRIC_FREEZE_SCHEMA,
            "dataset_sha256": phase4_catalog["dataset_sha256"],
            "commissions": recomputed_entries,
        }
    )
    assert freeze_manifest["rubric_bank_sha256"] == expected_bank_sha


def test_all_32_rubric_cards_schema_bespoke_specificity_and_class_rules(
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
) -> None:
    rubrics, goals, comms = loaded_rubrics_and_goals
    assert len(rubrics) == 32

    class_counts: dict[str, int] = {"production": 0, "joint": 0, "supply": 0, "maintenance": 0}
    summaries: set[str] = set()
    evidence_tuples: set[tuple[str, ...]] = set()
    tolerance_sets: set[tuple[str, ...]] = set()

    for cid, card in sorted(rubrics.items()):
        goal = goals[cid]
        comm = comms[cid]
        cls = card["task_class"]
        class_counts[cls] += 1

        assert card["schema"] == RUBRIC_CARD_SCHEMA_ID
        assert card["commission_id"] == cid
        assert card["delivery_type"] == "candidate"
        assert card["task_objective"]["raw_request_digest"] == goal["raw_request_digest"]
        assert card["task_objective"]["geography"] == goal["geography"]

        min_del = card["minimum_delivery"]
        assert min_del["allow_transparent_estimation"] is True
        assert min_del["allow_reuse"] is (cls != "maintenance")
        assert len(min_del["required_targets"]) == 1

        summaries.add(card["task_objective"]["summary"])
        evidence_tuples.add(tuple(card["scientific_validity_conditions"]["required_evidence_facts"]))
        tolerance_sets.add(tuple(t["metric"] for t in card["scientific_validity_conditions"]["quantitative_tolerances"]))

        # MINOR-1: Zero contradictory "in-place revision" wording anywhere in any rubric card
        assert "in-place" not in json.dumps(card, ensure_ascii=False).lower(), f"Contradictory in-place wording in {cid}"

        # Verify class-specific contracts
        req_t = min_del["required_targets"][0]
        vuc = card["verification_use_cases"]
        if cls == "production":
            assert req_t["direction"] == "Output"
            assert req_t["must_resolve"] is True
        elif cls == "joint":
            if cid == "FORMAL-B-01":
                assert len(min_del["conditional_targets"]) == 1
                ct = min_del["conditional_targets"][0]
                assert ct["target_id"] == "t_coprod_co"
                assert ct["justification_required_if_excluded"] is True
                assert "69422d71-f1a5-4c70-bb58-126262b8ddc2" in ct["flow_key"]
                assert vuc["joint_checks"]["require_joint_conservation"] is True
            elif cid in {"FORMAL-B-02", "FORMAL-B-03", "FORMAL-B-04", "FORMAL-B-05"}:
                assert req_t["direction"] == "Input"
                assert vuc["class_checks"]["expected_flow_type"] == "Waste flow"
            else:
                assert req_t["direction"] == "Output"
                assert vuc["class_checks"]["expected_flow_type"] == "Product flow"
        elif cls == "supply":
            expected_probe_ids = [p["id"] for p in comm["db_graph_context"]["replay_probes"]]
            actual_probe_ids = [p["id"] for p in vuc["downstream_probes"]]
            assert actual_probe_ids == expected_probe_ids
            assert all(p["intent"] == "supply" for p in vuc["downstream_probes"])
            assert len(vuc["protected_uses"]) >= 1
            assert all(p["intent"] == "preserve" for p in vuc["protected_uses"])
        elif cls == "maintenance":
            tp = goal["commission"]["target_process_key"]
            assert req_t["process_key"] == tp
            assert "expected_successor_key" not in vuc["class_checks"]
            mtc = vuc["class_checks"].get("maintenance_target_check")
            assert isinstance(mtc, dict), f"{cid} missing maintenance_target_check"
            assert mtc["require_exchange_change"] is True
            assert len(mtc.get("require_any_input_flows") or []) >= 30, f"{cid} require_any_input_flows too narrow"
            assert len(vuc["protected_uses"]) == 2
            assert all(p["intent"] == "preserve" for p in vuc["protected_uses"])
            if cid == "FORMAL-D-01":
                # BLOCKER-5: FORMAL-D-01 replaced with FZ-W0-DEFECT-WB-PR-0005 (transformer metal stock -> copper wire)
                assert tp == "process/44fa277c-7a2e-4732-b7a7-5f9f31cf6d29@01.01.001"
                assert req_t["flow_key"] == "flow/da2d966d-fe62-44dc-ba0f-b1cd7c7cf33e@01.01.002"
                assert mtc["allow_replacement_supplier_for_flow"] == req_t["flow_key"]
            if cid in {"FORMAL-D-05", "FORMAL-D-07"}:
                assert vuc["downstream_probes"] == []
            else:
                assert len(vuc["downstream_probes"]) >= 1
                for pr in vuc["downstream_probes"]:
                    assert pr["intent"] == "repair"
                    assert pr.get("forbid_supplier_version") == tp
                    assert "preserve_supplier" not in pr
            if cid == "FORMAL-D-07":
                assert req_t["must_resolve"] is False
                assert req_t["direction"] == "Input"
                assert mtc["forbid_qref_flows"] == ["flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004"]
                assert mtc["require_qref_direction"] == "Input"
                assert mtc["require_qref_flow_type"] == "Waste flow"
            else:
                assert mtc.get("allow_replacement_supplier_for_flow") == req_t["flow_key"]

    assert class_counts == {"production": 8, "joint": 8, "supply": 8, "maintenance": 8}
    assert len(summaries) == 32
    assert len(evidence_tuples) == 32
    assert len(tolerance_sets) == 32


def test_zero_blinding_leaks_and_strict_anti_hardcoding_across_all_phase5_files(
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
) -> None:
    rubrics, goals, _ = loaded_rubrics_and_goals

    for cid, card in sorted(rubrics.items()):
        stripped = strip_rubric_hidden_checks(card)
        assert check_judge_packet_blinding(stripped) == [], f"Blinding leak in {cid}"
        assert "downstream_probes" not in stripped["verification_use_cases"]
        assert "protected_uses" not in stripped["verification_use_cases"]
        assert "maintenance_target_check" not in (stripped["verification_use_cases"].get("class_checks") or {})

    # Scan every single file under runs/benchmark_v2/phase5/ for forbidden leaks or hardcoded citations
    all_files = sorted(p for p in DEFAULT_OUT_DIR.rglob("*") if p.is_file())
    assert len(all_files) == 68
    for fpath in all_files:
        text = fpath.read_text(encoding="utf-8")
        hits = [m.group(0) for m in _FORBIDDEN_LEAK_RE.finditer(text)]
        assert not hits, f"Forbidden leak/hardcoding token in {fpath.relative_to(DEFAULT_OUT_DIR)}: {hits}"

    # Verify anti-hardcoding rejection on a mutated copy of a frozen rubric card
    mutated = copy.deepcopy(rubrics["FORMAL-A-01"])
    mutated["scientific_validity_conditions"]["required_evidence_facts"].append("Must cite 10.1016/j.jclepro.2024.999999")
    res = validate_rubric_card(mutated, raw_commission=goals["FORMAL-A-01"])
    assert res["ok"] is False
    assert any(e["code"] == "anti_hardcoding_unrequested_doi" for e in res["errors"])


def test_live_readonly_db_baseline_probe_invariants(
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
    base_replay: Replay,
) -> None:
    rubrics, _, _ = loaded_rubrics_and_goals
    latest_set = set(base_replay.cache.latest_process_key_by_uuid.values())
    supply_checked = 0
    repair_checked = 0
    preserve_checked = 0

    for cid, card in sorted(rubrics.items()):
        vuc = card["verification_use_cases"]
        for p in vuc["downstream_probes"]:
            res = base_replay.probe(p)
            if p["intent"] == "supply":
                assert res["status"] == "unverified" and res["reason"] == "unresolved_supply", (cid, p["id"], res)
                supply_checked += 1
            elif p["intent"] == "repair":
                assert p["consumer"] in latest_set, f"{cid} repair probe uses superseded baseline consumer {p['consumer']}"
                assert res["status"] == "failed", (cid, p["id"], res)
                repair_checked += 1
        for p in vuc["protected_uses"]:
            assert p["intent"] == "preserve"
            assert p["consumer"] in latest_set, f"{cid} preserve probe uses superseded baseline consumer {p['consumer']}"
            res = base_replay.probe(p)
            assert res["status"] == "passed", (cid, p["id"], res)
            preserve_checked += 1

    assert supply_checked == 22
    assert repair_checked == 18
    assert preserve_checked == 30


def test_live_positive_and_negative_smoke_suite_all_32_commissions(
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
    base_replay: Replay,
) -> None:
    rubrics, goals, _ = loaded_rubrics_and_goals
    live_suite = run_smoke_test_suite(rubrics, goals, base_replay)

    assert live_suite["schema"] == USE_VERIFICATION_SCHEMA
    assert live_suite["total_commissions"] == 32
    assert live_suite["positive_passed"] == 32
    assert live_suite["negative_failed"] == 32
    assert live_suite["severe_misdelivery_verified"] == 32
    assert live_suite["blinding_leaks_total"] == 0
    assert live_suite["smoke_tests_passed"] == "32/32"

    by_cid = {r["commission_id"]: r for r in live_suite["commissions"]}
    # Verify FORMAL-B-01 passed both joint balanced delivery and conditional CO exclusion + caught double-counting
    assert by_cid["FORMAL-B-01"]["positive"]["conditional_co_exclusion_passed"] is True
    assert any(
        c["defect_mode"] == "whole_plant_double_counting" and c["severe_misdelivery"] == 1
        for c in by_cid["FORMAL-B-01"]["negative"]["cases"]
    )
    # Verify every Class D commission caught cosmetic edit, cosmetic version bump, AND destructive regression
    for idx in range(1, 9):
        cid = f"FORMAL-D-0{idx}"
        cases = {c["defect_mode"]: c for c in by_cid[cid]["negative"]["cases"]}
        assert cases["cosmetic_text_only_edit"]["gate3_status"] == "FAIL"
        assert cases["cosmetic_version_bump_unchanged_exchanges"]["gate3_status"] == "FAIL"
        assert cases["destructive_maintenance_regression"]["gate3_status"] == "FAIL"
        assert cases["destructive_maintenance_regression"]["severe_misdelivery"] == 1

    # Verify disk use_verification_suite.json matches live re-run summary & adversarial fairness
    disk_suite = json.loads((DEFAULT_OUT_DIR / "use_verification_suite.json").read_text(encoding="utf-8"))
    assert disk_suite["positive_passed"] == live_suite["positive_passed"] == 32
    assert disk_suite["negative_failed"] == live_suite["negative_failed"] == 32
    assert disk_suite["severe_misdelivery_verified"] == live_suite["severe_misdelivery_verified"] == 32
    assert disk_suite["blinding_leaks_total"] == 0
    assert disk_suite["adversarial_fairness"]["all_passed"] is True
    assert live_suite["adversarial_fairness"]["all_passed"] is True


def test_adversarial_fairness_matrix_blocker1_blocker3_blocker5(
    loaded_rubrics_and_goals: tuple[dict[str, dict], dict[str, dict], dict[str, dict]],
    base_replay: Replay,
) -> None:
    """Explicit Batch 3 adversarial fairness matrix: version-bump (8/8), decoupling+replacement (7/7), cosmetic rejection (8/8), FORMAL-B-01 native allocations."""
    rubrics, goals, _ = loaded_rubrics_and_goals
    adv = run_adversarial_fairness_suite(rubrics, goals, base_replay)

    assert adv["all_passed"] is True
    assert adv["class_d_version_bump_passed"] == "8/8"
    assert adv["class_d_decouple_replacement_passed"] == "7/7"
    assert adv["class_d_cosmetic_rejection_passed"] == "8/8"
    assert adv["formal_b01_native_allocations_passed"] is True

    # 1. Version-bump fairness (01.02.000 AND 02.00.000) across ALL 8 Class D commissions
    for idx in range(1, 9):
        cid = f"FORMAL-D-0{idx}"
        row = adv["class_d_version_bump"][cid]
        assert row["passed"] is True, (cid, row)
        assert row["versions"]["01.02.000"] is True, (cid, row)
        assert row["versions"]["02.00.000"] is True, (cid, row)

    # 2. Decoupling + brand-new replacement supplier UUID fairness on D-01, D-02, D-03, D-04, D-05, D-06, D-08
    for cid in ("FORMAL-D-01", "FORMAL-D-02", "FORMAL-D-03", "FORMAL-D-04", "FORMAL-D-05", "FORMAL-D-06", "FORMAL-D-08"):
        row = adv["class_d_decouple_replacement"][cid]
        assert row["passed"] is True, (cid, row)
        assert row["gate1_status"] == "PASS"
        assert row["gate3_status"] == "PASS"
        assert row["mode"] == "decoupled_with_replacement_supplier"
        assert row["missing_replacement_rejected"] is True

    # 3. Cosmetic bump rejection (zero false positives!) across ALL 8 Class D commissions + D-07 un-decoupled 31fba8ef
    for idx in range(1, 9):
        cid = f"FORMAL-D-0{idx}"
        row = adv["class_d_cosmetic_rejection"][cid]
        assert row["passed"] is True, (cid, row)
        assert row["cosmetic_bump_gate3_status"] == "FAIL"
    assert adv["class_d_cosmetic_rejection"]["FORMAL-D-07"]["undecoupled_31fba8ef_rejected"] is True

    # 4. FORMAL-B-01 fairness WITHOUT manifest["joint_account"]
    b01 = adv["formal_b01_no_joint_account"]
    assert b01["native_tidas_allocations_passed"] is True
    assert b01["split_two_process_no_joint_account_passed"] is True
    assert b01["verbatim_duplicated_split_rejected_severe"] is True
    assert b01["imbalanced_native_allocations_rejected_severe"] is True


def test_protocol_paper_tables_assets_manifest_and_determinism(
    freeze_manifest: dict,
    tmp_path: Path,
) -> None:
    # 1. Protocol doc binds exact digests and sections
    proto = (DEFAULT_OUT_DIR / "evaluation_protocol_v2.md").read_text(encoding="utf-8")
    assert freeze_manifest["dataset_sha256"] in proto
    assert freeze_manifest["rubric_bank_sha256"] in proto
    for required_token in (
        "Gate 1",
        "Gate 2",
        "Gate 3",
        "q1_evidence_and_scope",
        "q2_quantities_and_allocation",
        "q3_material_errors_or_omissions",
        "McNemar",
        "Newcombe",
        "justified_stop",
        "capability_gap_abandonment",
        "report_track",
    ):
        assert required_token in proto

    # 2. Paper tables template rendered via render_paper_tables_markdown()
    tables = (DEFAULT_OUT_DIR / "paper_tables_template.md").read_text(encoding="utf-8")
    for heading in (
        "## Table 1. Main Benchmark Results (Production Commissions)",
        "## Table 2. Paired 2x2 Contingency Matrix (Effective Delivery)",
        "## Table 3. Per-Class Paired Breakdown",
        "## Table 4. Outcome, Failure & Stop Attribution Breakdown",
    ):
        assert heading in tables
    assert "| `pending_judge` | 32 | 32 |" in tables

    # 3. BLOCKER-4 Host-only schema isolation: schemas/rubric-card.schema.json is strictly excluded from
    #    author workspace_assets.files() and frozen domain/assets.json (57 Phase 3 assets, method_sha256 intact).
    verified = verify_assets()
    assert len(verified) == 57
    assert "schemas/rubric-card.schema.json" not in verified
    assert not any(name == "schemas/rubric-card.schema.json" for _, name in workspace_asset_files())
    manifest_disk = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest_disk == verified
    assert "schemas/rubric-card.schema.json" not in manifest_disk
    phase3_manifest_path = DEFAULT_OUT_DIR.parent / "phase3" / "method_freeze_manifest.json"
    if phase3_manifest_path.is_file():
        phase3_manifest = json.loads(phase3_manifest_path.read_text(encoding="utf-8"))
        assert str(phase3_manifest.get("method_sha256", "")).startswith("204b461f")

    # 4. Full build determinism in isolated tmp_path reproduces identical rubric_bank_sha256
    rebuilt = build_and_freeze_phase5(
        phase4_dir=DEFAULT_PHASE4_DIR,
        snapshot_dir=DEFAULT_SNAPSHOT_DIR,
        out_dir=tmp_path / "phase5_rebuild",
    )
    assert rebuilt["rubric_bank_sha256"] == freeze_manifest["rubric_bank_sha256"]
    assert rebuilt["smoke_tests_passed"] == "32/32"
