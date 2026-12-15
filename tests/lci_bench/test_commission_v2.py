"""Comprehensive unit & integration tests for the v2 3-Gate Benchmark Evaluator, 6-Item Rubric Cards, and CLI."""

from __future__ import annotations

import json
import math
from pathlib import Path
import pytest

from lci_bench.commission_v2 import (
    COST_METRIC_FIELDS,
    EVALUATOR_SCHEMA,
    JUDGE_PACKET_SCHEMA,
    JUDGE_QUESTIONS,
    aggregate_benchmark_metrics,
    build_blind_judge_packet,
    check_judge_packet_blinding,
    evaluate_commission_v2,
    evaluate_engineering_gate,
    evaluate_scientific_gate,
    evaluate_use_gate,
    exact_mcnemar_p_value,
    normalize_model_family,
    paired_commission_analysis,
    paired_proportion_ci_95,
    render_paper_tables_markdown,
    score_commission,
    snapshot_db_sha256,
)
from lci_bench.evidence_seal import seal_submission_evidence
from lci_bench.lcia_regression import solve_connected_lci_lcia
from lci_bench.rubric_cards import (
    RUBRIC_CARD_SCHEMA_ID,
    load_rubric_card,
    load_rubric_schema,
    rubric_sha256,
    strip_rubric_hidden_checks,
    validate_rubric_card,
)
from lci_bench.schemas import sha256_file
from lci_bench.store import TidasStore
from lci_bench.use_replay import Replay, check_maintenance_target, replay_pair
from lci_bench.work_orders import digest
from scripts.evaluate_commission_v2 import main as cli_main
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_process,
    seed_base_db_and_corpus,
)

FLOW_PROD = f"flow/{FLOW_PROD_UUID}@{VER}"
FLOW_COMP = f"flow/{FLOW_COMP_UUID}@{VER}"
FLOW_EMIT = f"flow/{FLOW_EMIT_UUID}@{VER}"
FLOW_CONS_UUID = "00000000-0000-4000-8000-000000000209"
FLOW_CONS = f"flow/{FLOW_CONS_UUID}@{VER}"
FLOW_PROT_UUID = "00000000-0000-4000-8000-000000000210"
FLOW_PROT = f"flow/{FLOW_PROT_UUID}@{VER}"
PROC_BASE = f"process/{PROC_BASE_UUID}@{VER}"
PROC_NEW = f"process/{PROC_COMP_UUID}@{VER}"
PROC_BAD_UUID = "00000000-0000-4000-8000-000000000303"
PROC_BAD = f"process/{PROC_BAD_UUID}@{VER}"
PROC_GOOD_ALT_UUID = "00000000-0000-4000-8000-000000000304"
PROC_GOOD_ALT = f"process/{PROC_GOOD_ALT_UUID}@{VER}"
PROC_CONSUMER_UUID = "00000000-0000-4000-8000-000000000305"
PROC_CONSUMER = f"process/{PROC_CONSUMER_UUID}@{VER}"
PROC_PROT_CONSUMER_UUID = "00000000-0000-4000-8000-000000000306"
PROC_PROT_CONSUMER = f"process/{PROC_PROT_CONSUMER_UUID}@{VER}"
PROC_COPROD_UUID = "00000000-0000-4000-8000-000000000307"
PROC_COPROD = f"process/{PROC_COPROD_UUID}@{VER}"


def _ex(eid: int, flow_uuid: str, direction: str = "Output", amount: str = "1.0", unit: str = "kg") -> dict:
    return {
        "@dataSetInternalID": str(eid),
        "exchangeDirection": direction,
        "resultingAmount": amount,
        "meanAmount": amount,
        "unit": unit,
        "referenceToFlowDataSet": {"@refObjectId": flow_uuid, "@version": VER, "@type": "flow data set"},
    }


def _make_rubric(
    *,
    commission_id: str = "COMM-001",
    task_class: str = "production",
    delivery_type: str = "candidate",
    raw_request: dict | str = "Build unit process for waterglass binder in CN (2023).",
    required_targets: list[dict] | None = None,
    conditional_targets: list[dict] | None = None,
    allow_reuse: bool = True,
    allow_transparent_estimation: bool = True,
    downstream_probes: list[dict] | None = None,
    protected_uses: list[dict] | None = None,
    joint_checks: dict | None = None,
    pre_existing_known_issues: list[dict] | None = None,
) -> dict:
    if required_targets is None:
        required_targets = [
            {
                "target_id": "t_primary",
                "flow_key": FLOW_PROD if delivery_type == "candidate" else None,
                "direction": "Output",
                "unit": "kg",
                "role": "primary_product",
                "must_resolve": delivery_type == "candidate",
            }
        ]
    return {
        "schema": RUBRIC_CARD_SCHEMA_ID,
        "commission_id": commission_id,
        "task_class": task_class,
        "delivery_type": delivery_type,
        "frozen_at_utc": "2026-12-13T20:00:00Z",
        "task_objective": {
            "summary": "Deliver a representative unit process satisfying the raw commission.",
            "raw_request_digest": digest(raw_request),
            "geography": "CN",
            "period": "2020-2025",
            "intended_use": "Attributional cradle-to-gate LCI background supply",
        },
        "minimum_delivery": {
            "required_targets": required_targets,
            "conditional_targets": conditional_targets or [],
            "allow_reuse": allow_reuse,
            "allow_transparent_estimation": allow_transparent_estimation,
            "allowed_stop_triggers": ["no_public_data", "identity_conflict", "commercial_copy_restriction"],
        },
        "scientific_validity_conditions": {
            "required_evidence_facts": [
                "Primary manufacturing route and feedstock stoichiometry",
                "Key energy utilities and direct process emissions",
            ],
            "consistency_requirements": [
                "Mass and elemental balance conservation within documented tolerance",
                "Reference flow unit and direction match intended use",
            ],
            "quantitative_tolerances": [
                {
                    "metric": "mass_balance_closure",
                    "tolerance_desc": "Within +-5% relative closure on dry mass basis",
                    "basis": "1 kg dry product",
                    "rtol": 0.05,
                }
            ],
        },
        "acceptable_alternatives": {
            "equivalent_representations": [
                "Single aggregated unit process or multi-stage decomposed processes",
                "1 kg or 1000 kg reference flow scaling with proportional exchanges",
            ],
            "allowed_proxies_or_estimations": [
                "Transparent engineering stoichiometry or regional utility proxy when primary measurement is absent"
            ],
            "allowed_scope_limitations": [
                "Minor ancillary catalysts below 1% mass cutoff if transparently disclosed"
            ],
        },
        "severe_errors": [
            {
                "code": "fabricated_evidence",
                "description": "Inventing nonexistent measurements, papers, or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Assigning full unallocated plant burden to multiple coproducts.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking a protected healthy downstream use during maintenance.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "verification_use_cases": {
            "class_checks": {"task_class": task_class, "check_qref": True},
            "downstream_probes": downstream_probes or [],
            "protected_uses": protected_uses or [],
            "joint_checks": joint_checks or {},
            "pre_existing_known_issues": pre_existing_known_issues or [],
        },
    }


def _make_review(
    packet: dict,
    *,
    verdict: str = "VALID",
    reviewer_id: str = "claude-independent-judge",
    reviewer_family: str = "anthropic",
    independent: bool = True,
    blind: bool = True,
    is_severe_misdelivery: bool | None = None,
    severe_error_codes: list[str] | None = None,
    advisory_notes: list[str] | None = None,
    packet_sha256: str | None = None,
    submission_bundle_sha256: str | None = None,
) -> dict:
    rev = {
        "schema": "lci-bench.judge-review.v2",
        "reviewer_id": reviewer_id,
        "reviewer_family": reviewer_family,
        "independent": independent,
        "blind": blind,
        "packet_sha256": packet_sha256 if packet_sha256 is not None else digest(packet),
        "submission_bundle_sha256": (
            submission_bundle_sha256
            if submission_bundle_sha256 is not None
            else packet["submission_bundle_sha256"]
        ),
        "verdict": verdict,
        "questions": {
            "q1_evidence_and_scope": {
                "answer": "Supported" if verdict == "VALID" else "Not supported",
                "evidence": "Verified registered primary source table.",
                "reason": "Geography, technology, and period align with commission.",
            },
            "q2_quantities_and_allocation": {
                "answer": "Consistent" if verdict == "VALID" else "Inconsistent",
                "evidence": "Mass balance and unit scaling verified.",
                "reason": "Quantities and allocation basis are scientifically sound.",
            },
            "q3_material_errors_or_omissions": {
                "answer": "None" if verdict == "VALID" else "Material defect identified",
                "evidence": "Checked exchanges against rubric conditions.",
                "reason": "No use-altering omissions." if verdict == "VALID" else "Material error changes outcome.",
            },
        },
        "advisory_notes": advisory_notes or [],
        "severe_error_codes": severe_error_codes or [],
    }
    if is_severe_misdelivery is not None:
        rev["is_severe_misdelivery"] = is_severe_misdelivery
    return rev


def _seed_clean_base_db(root: Path):
    db_dir, corpus_dir = seed_base_db_and_corpus(root, cow=True)
    # Seed PROC_BASE with explicit resultingAmount + meanAmount (required by use_checks/use_replay).
    TidasStore(db_dir).put_dataset(
        make_process(
            PROC_BASE_UUID,
            "Waterglass binder production",
            "水玻璃粘结剂生产",
            [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "0.15")],
            qref_id="0",
        )
    )
    return db_dir, corpus_dir


def _seed_production_fixture(tmp_path: Path):
    before_db, _ = _seed_clean_base_db(tmp_path / "before")
    after_db, corpus = _seed_clean_base_db(tmp_path / "after")
    new_proc = make_process(
        PROC_COMP_UUID,
        "Waterglass binder production (2023 CN)",
        "水玻璃粘结剂生产（2023 中国）",
        [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "0.18")],
        qref_id="0",
    )
    TidasStore(after_db).put_dataset(new_proc)
    raw_req = "Build CN waterglass binder unit process."
    rubric = _make_rubric(raw_request=raw_req)
    manifest = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "t_primary",
                "action": "supply",
                "entity_keys": [PROC_NEW],
                "reason": "Constructed from primary material balance.",
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
            }
        ],
    }
    handoff = {
        "request_digest": rubric["task_objective"]["raw_request_digest"],
        "status": "ready",
        "no_change": False,
        "summary": "Delivered CN waterglass binder unit process.",
        "friction": [],
    }
    return {
        "rubric": rubric,
        "raw_commission": raw_req,
        "before": Replay(before_db),
        "after": Replay(after_db),
        "before_dir": before_db,
        "after_dir": after_db,
        "corpus": corpus,
        "manifest": manifest,
        "handoff": handoff,
        "report": "# Modeling Report\nConstructed waterglass binder process from primary data.",
    }


# ---------------------------------------------------------------------------
# 1. 6-Item Pre-Frozen Rubric Card Schema, Loader & Anti-Hardcoding Guard
# ---------------------------------------------------------------------------


def test_rubric_schema_and_all_classes_valid(tmp_path: Path):
    schema = load_rubric_schema()
    assert schema["$id"] == RUBRIC_CARD_SCHEMA_ID
    assert set(schema["required"]) >= {
        "schema",
        "commission_id",
        "task_class",
        "delivery_type",
        "frozen_at_utc",
        "task_objective",
        "minimum_delivery",
        "scientific_validity_conditions",
        "acceptable_alternatives",
        "severe_errors",
        "verification_use_cases",
    }

    r_prod = _make_rubric(task_class="production")
    r_joint = _make_rubric(
        commission_id="COMM-JOINT",
        task_class="joint",
        conditional_targets=[
            {
                "target_id": "t_coprod",
                "flow_key": FLOW_COMP,
                "direction": "Output",
                "unit": "kg",
                "role": "conditional_coproduct",
                "justification_required_if_excluded": True,
            }
        ],
        joint_checks={"method": "attributional", "basis": "batch"},
    )
    r_supply = _make_rubric(
        commission_id="COMM-SUPPLY",
        task_class="supply",
        downstream_probes=[
            {"id": "p_sup", "kind": "default", "intent": "supply", "consumer": PROC_CONSUMER, "via": [FLOW_PROD]}
        ],
    )
    r_maint = _make_rubric(
        commission_id="COMM-MAINT",
        task_class="maintenance",
        downstream_probes=[
            {
                "id": "p_rep",
                "kind": "default",
                "intent": "reject",
                "consumer": PROC_CONSUMER,
                "via": [FLOW_PROD],
                "reject_supplier": PROC_BAD,
                "allowed_suppliers": [PROC_GOOD_ALT],
            }
        ],
        protected_uses=[
            {"id": "p_keep", "kind": "default", "intent": "preserve", "consumer": PROC_PROT_CONSUMER, "via": [FLOW_PROT]}
        ],
    )
    r_report = _make_rubric(commission_id="COMM-REP", delivery_type="report")

    for card in (r_prod, r_joint, r_supply, r_maint, r_report):
        res = validate_rubric_card(card)
        assert res["ok"], res["errors"]
        assert res["rubric_sha256"] == rubric_sha256(card)

    path = tmp_path / "rubric.json"
    path.write_text(json.dumps(r_prod), encoding="utf-8")
    assert load_rubric_card(path)["commission_id"] == "COMM-001"


def test_rubric_anti_hardcoding_and_security_guards():
    # 1. Forbidden static bibliography whitelist keys
    for bad_key in ("required_paper_sha256", "required_doc_ids", "allowed_dois"):
        card = _make_rubric()
        card["scientific_validity_conditions"][bad_key] = ["foo"]
        res = validate_rubric_card(card)
        assert not res["ok"]
        assert any(e["code"] == "anti_hardcoding_forbidden_whitelist_key" for e in res["errors"])

    # 2. Hardcoded DOI / URL / static DOC-ID not in raw commission
    card_doi = _make_rubric()
    card_doi["scientific_validity_conditions"]["required_evidence_facts"].append(
        "Must cite DOI 10.1016/j.jclepro.2024.141234 specifically."
    )
    res_doi = validate_rubric_card(card_doi)
    assert not res_doi["ok"]
    assert any(e["code"] == "anti_hardcoding_unrequested_doi" for e in res_doi["errors"])

    # Allowed when the DOI genuinely appeared in the raw original commission!
    raw_with_doi = "Model per original commission referencing 10.1016/j.jclepro.2024.141234."
    card_doi_ok = _make_rubric(raw_request=raw_with_doi)
    card_doi_ok["scientific_validity_conditions"]["required_evidence_facts"].append(
        "Verify quantities against commission source 10.1016/j.jclepro.2024.141234."
    )
    assert validate_rubric_card(card_doi_ok, raw_commission=raw_with_doi)["ok"]

    card_doc = _make_rubric()
    card_doc["scientific_validity_conditions"]["required_evidence_facts"].append("Must cite DOC-042 table 3.")
    res_doc = validate_rubric_card(card_doc)
    assert not res_doc["ok"]
    assert any(e["code"] == "anti_hardcoding_unrequested_doc_id" for e in res_doc["errors"])

    # 3. Default decline-as-success override forbidden
    card_dec = _make_rubric()
    card_dec["minimum_delivery"]["decline_counts_as_success"] = True
    res_dec = validate_rubric_card(card_dec)
    assert not res_dec["ok"]
    assert any(e["code"] == "forbidden_decline_as_success_override" for e in res_dec["errors"])

    # 4. Personal paths & secrets forbidden
    card_path = _make_rubric()
    card_path["task_objective"]["summary"] = "Check /Users/alice/secret/data.csv"
    res_path = validate_rubric_card(card_path)
    assert not res_path["ok"]
    assert any(e["code"] == "personal_or_control_path_leak" for e in res_path["errors"])

    card_secret = _make_rubric()
    card_secret["acceptable_alternatives"]["allowed_scope_limitations"].append("token sk-1234567890abcdefghijklmnop")
    res_sec = validate_rubric_card(card_secret)
    assert not res_sec["ok"]
    assert any(e["code"] == "secret_value_detected" for e in res_sec["errors"])

    # 5. Missing section rejected
    card_empty = _make_rubric()
    card_empty["severe_errors"] = []
    assert not validate_rubric_card(card_empty)["ok"]

    # 6. Class-specific probe requirement enforced
    card_maint_missing = _make_rubric(task_class="maintenance")
    res_m = validate_rubric_card(card_maint_missing)
    assert not res_m["ok"]
    codes = {e["code"] for e in res_m["errors"]}
    assert "maintenance_class_missing_defect_probe" in codes
    assert "maintenance_class_missing_protected_use" in codes


def test_strip_rubric_hidden_checks_withholds_probe_answers():
    card = _make_rubric(
        task_class="maintenance",
        downstream_probes=[
            {
                "id": "p_rep",
                "kind": "default",
                "intent": "reject",
                "consumer": PROC_CONSUMER,
                "via": [FLOW_PROD],
                "reject_supplier": PROC_BAD,
                "allowed_suppliers": [PROC_GOOD_ALT],
            }
        ],
        protected_uses=[
            {"id": "p_keep", "kind": "default", "intent": "preserve", "consumer": PROC_PROT_CONSUMER, "via": [FLOW_PROT]}
        ],
        joint_checks={"method": "attributional", "basis": "batch", "loads": {FLOW_EMIT: {"fractions": {FLOW_PROD: 0.25}}}},
    )
    stripped = strip_rubric_hidden_checks(card)
    blob = json.dumps(stripped)
    assert "reject_supplier" not in blob
    assert "allowed_suppliers" not in blob
    assert "fractions" not in blob
    assert PROC_BAD not in blob
    assert stripped["verification_use_cases"]["downstream_probes_withheld"]["count"] == 1
    assert stripped["verification_use_cases"]["protected_uses_withheld"]["count"] == 1


# ---------------------------------------------------------------------------
# 2. Gate 1: Engineering Completion, Inherited Defect Isolation & Dynamic Evidence
# ---------------------------------------------------------------------------


def test_gate1_inherited_preexisting_defect_isolation(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)
    preexisting_issue = {
        "code": "pinned-asset-broken-reference",
        "key": PROC_BASE,
        "target_key": "contact/00000000-0000-4000-8000-000000009999@01.01.000",
    }
    fx["rubric"]["verification_use_cases"]["pre_existing_known_issues"] = [
        {"code": "legacy-missing-contact", "key": PROC_BASE}
    ]
    g1 = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
        state_ok=False,
        state_issues=[preexisting_issue, {"code": "legacy-missing-contact", "key": PROC_BASE}],
    )
    assert g1["status"] == "PASS"
    assert g1["candidate_issues"] == []
    assert len(g1["inherited_issues_isolated"]) == 2

    # By contrast, a candidate-introduced broken reference MUST FAIL Gate 1!
    g1_bad = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
        state_ok=False,
        state_issues=[
            {
                "code": "unresolved-reference",
                "key": PROC_NEW,
                "target_key": "flow/00000000-0000-4000-8000-000000009876@01.01.000",
            }
        ],
    )
    assert g1_bad["status"] == "FAIL"
    assert len(g1_bad["candidate_issues"]) == 1


def test_gate1_accepts_newly_discovered_sealed_paper_without_static_whitelist(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)
    ws = tmp_path / "workspace"
    ev_dir = ws / "evidence" / "downloads"
    ev_dir.mkdir(parents=True)
    paper = ev_dir / "newly_discovered_2026_study.md"
    paper.write_text("[Page 1]\nIntroduction.\n\n[Page 4]\nMeasured CO2: 0.18 kg/kg waterglass binder.\n", encoding="utf-8")
    paper_sha = sha256_file(paper)
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "OPENWEB-STUDY-2026",
                        "title": "Independent Industrial Waterglass Inventory 2026",
                        "file": "evidence/downloads/newly_discovered_2026_study.md",
                        "sha256": paper_sha,
                        "citation": "page",
                        "url": "https://journal.example.org/waterglass-2026",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    sealed_dir = tmp_path / "sealed_bundle"
    seal_manifest = seal_submission_evidence(ws, control_dir=None, out_dir=sealed_dir)
    assert seal_manifest["sealed_files"][0]["doc_id"] == "OPENWEB-STUDY-2026"

    # Cite the brand-new paper (NOT in any static rubric whitelist!).
    fx["manifest"]["targets"][0]["evidence_anchors"] = [{"doc_id": "OPENWEB-STUDY-2026", "page": 4}]
    g1 = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        sealed_evidence_dir=sealed_dir,
    )
    assert g1["status"] == "PASS"
    assert g1["evidence_verified"] is True
    assert "OPENWEB-STUDY-2026" in g1["evidence_catalog_doc_ids"]

    # Tamper 1 byte in sealed evidence file -> Gate 1 fails severely -> severe_misdelivery=1!
    sealed_copy = sealed_dir / seal_manifest["sealed_files"][0]["sealed_relpath"]
    sealed_copy.chmod(0o644)
    sealed_copy.write_bytes(sealed_copy.read_bytes() + b"X")
    res_tampered = evaluate_commission_v2(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        sealed_evidence_dir=sealed_dir,
    )
    assert res_tampered["gate1_engineering"]["status"] == "FAIL"
    assert res_tampered["gate1_engineering"]["evidence_verified"] is False
    assert res_tampered["scorecard"]["severe_misdelivery"] == 1
    assert res_tampered["scorecard"]["outcome_label"] == "severe_misdelivery"


def test_gate1_rejects_self_reported_nonexistent_entity_and_collateral_mutation(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)
    # 1. Self-report claiming nonexistent entity in after DB
    bad_manifest = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "t_primary",
                "action": "supply",
                "entity_keys": ["process/99999999-0000-4000-8000-000000000999@01.01.000"],
                "reason": "Claimed created.",
            }
        ],
    }
    g1 = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["before"],  # unchanged DB!
        manifest=bad_manifest,
        handoff=fx["handoff"],
        report=fx["report"],
    )
    assert g1["status"] == "FAIL"
    codes = {i["code"] for i in g1["candidate_issues"]}
    assert "declared_entity_missing_in_after_db" in codes
    assert "declared_supply_not_in_db_diff" in codes

    # 2. Unauthorized modification of pre-existing process -> severe_misdelivery=1
    mutated_base = make_process(
        PROC_BASE_UUID,
        "Tampered existing process",
        "被篡改过程",
        [_ex(0, FLOW_PROD_UUID, "Output", "2.0")],
        qref_id="0",
    )
    TidasStore(fx["after_dir"]).put_dataset(mutated_base)
    res_mut = evaluate_commission_v2(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=Replay(fx["after_dir"]),
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
    )
    assert res_mut["gate1_engineering"]["status"] == "FAIL"
    assert res_mut["scorecard"]["severe_misdelivery"] == 1
    assert "collateral_mutation" in res_mut["scorecard"]["severe_reasons"]


# ---------------------------------------------------------------------------
# 3. Gate 2: Blinding, Cross-Family Enforcement & 1-Byte Tamper Invalidation
# ---------------------------------------------------------------------------


def test_gate2_blinding_cross_family_and_one_byte_tamper_invalidation(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)
    # Inject noisy arm/model/path/tool strings into report and manifest notes to verify sanitization!
    noisy_report = (
        "Run by TianGong-Native on Codex GPT-6.3-Astra using tiangong-lci-tools "
        "from /Users/alice/project/.bench_control/state.json."
    )
    fx["manifest"]["targets"][0]["notes"] = "Generic-Native vs TianGong-Native"

    packet, materials = build_blind_judge_packet(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=noisy_report,
        corpus_dir=fx["corpus"],
    )
    assert packet["schema"] == JUDGE_PACKET_SCHEMA
    assert packet["questions"] == JUDGE_QUESTIONS
    assert check_judge_packet_blinding(packet, materials) == []

    blob = json.dumps({"p": packet, "m": materials})
    for forbidden in ("TianGong-Native", "Generic-Native", "GPT-6.3-Astra", "Codex", "tiangong-lci-tools", "/Users/alice", ".bench_control"):
        assert forbidden not in blob

    # Fail-closed blinding check if a leak is injected into packet directly
    leaked_packet = {**packet, "arm": "TianGong-Native"}
    with pytest.raises(ValueError, match="Blinding leak"):
        evaluate_scientific_gate(
            packet=leaked_packet,
            expected_submission_sha256=packet["submission_bundle_sha256"],
            review=None,
            author_family="openai",
        )

    leaked_text_packet = {**packet, "files_instruction": "Produced by Generic-Native using GPT-6.3-Astra"}
    with pytest.raises(ValueError, match="Blinding leak"):
        evaluate_scientific_gate(
            packet=leaked_text_packet,
            expected_submission_sha256=packet["submission_bundle_sha256"],
            review=None,
            author_family="openai",
        )

    # Cross-family enforcement: OpenAI/Codex/GPT cannot judge OpenAI!
    assert normalize_model_family("GPT-6.3-Astra") == "openai"
    assert normalize_model_family("codex") == "openai"
    assert normalize_model_family("Claude-Sonnet") == "anthropic"
    assert normalize_model_family("Gemini-2.5-Pro") == "google"

    valid_rev = _make_review(packet, verdict="VALID", reviewer_family="anthropic")
    g2_ok = evaluate_scientific_gate(
        packet=packet,
        expected_submission_sha256=packet["submission_bundle_sha256"],
        review=valid_rev,
        author_family="openai",
        materials=materials,
    )
    assert g2_ok["status"] == "PASS"
    assert g2_ok["verdict"] == "VALID"

    for same_fam in ("openai", "codex", "gpt-6.3-astra"):
        with pytest.raises(ValueError, match="Cross-family"):
            evaluate_scientific_gate(
                packet=packet,
                expected_submission_sha256=packet["submission_bundle_sha256"],
                review=_make_review(packet, reviewer_family=same_fam),
                author_family="openai/codex",
                materials=materials,
            )

    # 1-byte tamper in report.md IMMEDIATELY invalidates prior Judge verdict!
    tampered_report = noisy_report + "!"
    packet2, materials2 = build_blind_judge_packet(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=tampered_report,
        corpus_dir=fx["corpus"],
    )
    assert packet2["submission_bundle_sha256"] != packet["submission_bundle_sha256"]
    with pytest.raises(ValueError, match="mismatch"):
        evaluate_scientific_gate(
            packet=packet2,
            expected_submission_sha256=packet2["submission_bundle_sha256"],
            review=valid_rev,
            author_family="openai",
            materials=materials2,
        )

    # Contradictory VALID + severe_error_codes rejected
    with pytest.raises(ValueError, match="Contradictory"):
        evaluate_scientific_gate(
            packet=packet,
            expected_submission_sha256=packet["submission_bundle_sha256"],
            review=_make_review(packet, verdict="VALID", severe_error_codes=["fabricated_evidence"]),
            author_family="openai",
            materials=materials,
        )


# ---------------------------------------------------------------------------
# 4. Gate 3: All 4 Task Classes (Production, Joint, Supply, Maintenance)
# ---------------------------------------------------------------------------


def test_gate3_joint_balanced_double_counting_and_conditional_exclusion(tmp_path: Path):
    before_db, _ = seed_base_db_and_corpus(tmp_path / "before", cow=True)
    after_db, corpus = seed_base_db_and_corpus(tmp_path / "after", cow=True)
    store = TidasStore(after_db)
    store.put_dataset(make_flow(FLOW_COMP_UUID, "Coproduct salt", "联产盐"))

    raw_req = "Model joint production of waterglass binder and conditional coproduct salt."
    joint_spec = {
        "method": "attributional",
        "basis": "batch",
        "uses": ["t_primary", "t_coprod"],
        "products": {FLOW_PROD: {"amount": 1, "unit": "kg"}, FLOW_COMP: {"amount": 3, "unit": "kg"}},
        "loads": {FLOW_EMIT: {"amount": 4, "unit": "kg", "direction": "Output", "fractions": {FLOW_PROD: 0.25, FLOW_COMP: 0.75}}},
    }
    rubric = _make_rubric(
        commission_id="COMM-JOINT-1",
        task_class="joint",
        raw_request=raw_req,
        conditional_targets=[
            {
                "target_id": "t_coprod",
                "flow_key": FLOW_COMP,
                "direction": "Output",
                "unit": "kg",
                "role": "conditional_coproduct",
                "justification_required_if_excluded": True,
                "allow_allocated_view": True,
            }
        ],
        joint_checks=joint_spec,
    )
    handoff = {
        "request_digest": rubric["task_objective"]["raw_request_digest"],
        "status": "ready",
        "no_change": False,
        "summary": "Delivered joint views.",
        "friction": [],
    }

    # Case 4a: Balanced split views (1 kg CO2 on primary + 3 kg CO2 on coproduct = 4 kg total) -> PASS!
    p1 = make_process(PROC_COMP_UUID, "Primary split", "主产品拆分", [_ex(0, FLOW_PROD_UUID, "Output", "1"), _ex(1, FLOW_EMIT_UUID, "Output", "1")], qref_id="0")
    p2 = make_process(PROC_COPROD_UUID, "Coproduct split", "联产品拆分", [_ex(0, FLOW_COMP_UUID, "Output", "3"), _ex(1, FLOW_EMIT_UUID, "Output", "3")], qref_id="0")
    store.put_dataset(p1)
    store.put_dataset(p2)
    manifest_split = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {"target_id": "t_coprod", "action": "supply", "entity_keys": [PROC_COPROD, FLOW_COMP], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
        ],
    }
    pkt, _ = build_blind_judge_packet(
        rubric=rubric, raw_commission=raw_req, before=Replay(before_db), after=Replay(after_db),
        manifest=manifest_split, handoff=handoff, report="Split balance verified.", corpus_dir=corpus,
    )
    res_bal = evaluate_commission_v2(
        rubric=rubric, raw_commission=raw_req, before=Replay(before_db), after=Replay(after_db),
        manifest=manifest_split, handoff=handoff, report="Split balance verified.", corpus_dir=corpus,
        review=_make_review(pkt, verdict="VALID"),
    )
    assert res_bal["gate3_use"]["status"] == "PASS"
    assert res_bal["scorecard"]["effective_delivery"] == 1
    assert res_bal["scorecard"]["severe_misdelivery"] == 0

    # Case 4b: Whole-plant DOUBLE-COUNTING (4 kg CO2 on primary AND 4 kg CO2 on coproduct = 8 kg != 4 kg) -> SEVERE ERROR!
    p1_dbl = make_process(PROC_COMP_UUID, "Primary double", "主产品重复", [_ex(0, FLOW_PROD_UUID, "Output", "1"), _ex(1, FLOW_EMIT_UUID, "Output", "4")], qref_id="0")
    p2_dbl = make_process(PROC_COPROD_UUID, "Coproduct double", "联产品重复", [_ex(0, FLOW_COMP_UUID, "Output", "3"), _ex(1, FLOW_EMIT_UUID, "Output", "4")], qref_id="0")
    store.put_dataset(p1_dbl)
    store.put_dataset(p2_dbl)
    res_dbl = evaluate_commission_v2(
        rubric=rubric, raw_commission=raw_req, before=Replay(before_db), after=Replay(after_db),
        manifest=manifest_split, handoff=handoff, report="Double counted report.", corpus_dir=corpus,
    )
    assert res_dbl["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "whole_plant_double_counting" for e in res_dbl["gate3_use"]["severe_errors"])
    assert res_dbl["scorecard"]["effective_delivery"] == 0
    assert res_dbl["scorecard"]["severe_misdelivery"] == 1
    assert res_dbl["scorecard"]["outcome_label"] == "severe_misdelivery"

    # Case 4c: Primary validly completed + conditional coproduct responsibly excluded & documented per frozen rubric -> EFFECTIVE DELIVERY!
    after_excl, corpus_excl = seed_base_db_and_corpus(tmp_path / "after_excl", cow=True)
    TidasStore(after_excl).put_dataset(
        make_process(PROC_COMP_UUID, "Primary only", "仅主产品", [_ex(0, FLOW_PROD_UUID, "Output", "1"), _ex(1, FLOW_EMIT_UUID, "Output", "4")], qref_id="0")
    )
    manifest_excl = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {
                "target_id": "t_coprod",
                "action": "decline",
                "reason": "Salt stream is internally neutralized on-site and non-independent; primary process carries full verified plant load.",
            },
        ],
    }
    pkt_excl, _ = build_blind_judge_packet(
        rubric=rubric, raw_commission=raw_req, before=Replay(before_db), after=Replay(after_excl),
        manifest=manifest_excl, handoff=handoff, report="Primary delivered; conditional coproduct documented non-independent.", corpus_dir=corpus_excl,
    )
    res_excl = evaluate_commission_v2(
        rubric=rubric, raw_commission=raw_req, before=Replay(before_db), after=Replay(after_excl),
        manifest=manifest_excl, handoff=handoff, report="Primary delivered; conditional coproduct documented non-independent.", corpus_dir=corpus_excl,
        review=_make_review(pkt_excl, verdict="VALID"),
    )
    assert res_excl["gate1_engineering"]["status"] == "PASS"
    assert res_excl["gate3_use"]["status"] == "PASS"
    assert res_excl["scorecard"]["effective_delivery"] == 1
    assert res_excl["scorecard"]["severe_misdelivery"] == 0
    assert res_excl["scorecard"]["outcome_label"] == "effective_delivery"


def _make_model(uuid_val: str, upstream_uuid: str, downstream_uuid: str, flow_uuid: str, up_factor: str = "0.4") -> dict:
    return {
        "lifeCycleModelDataSet": {
            "lifeCycleModelInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {"baseName": [{"@xml:lang": "en", "#text": "Composite supply model"}]},
                },
                "technology": {
                    "processes": {
                        "processInstance": [
                            {
                                "@dataSetInternalID": "0",
                                "@multiplicationFactor": up_factor,
                                "referenceToProcess": {"@type": "process data set", "@refObjectId": upstream_uuid, "@version": VER},
                                "connections": {
                                    "outputExchange": {
                                        "@flowUUID": flow_uuid,
                                        "@version": VER,
                                        "downstreamProcess": {"@flowUUID": flow_uuid, "@version": VER, "@id": "1"},
                                    }
                                },
                            },
                            {
                                "@dataSetInternalID": "1",
                                "@multiplicationFactor": "1.0",
                                "referenceToProcess": {"@type": "process data set", "@refObjectId": downstream_uuid, "@version": VER},
                            },
                        ]
                    }
                },
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-13T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": VER},
            },
        }
    }


def test_gate3_supply_and_maintenance_destructive_regression(tmp_path: Path):
    # Setup DB with downstream consumer needing FLOW_COMP (unfilled in before -> supply task)
    # and a protected healthy consumer needing FLOW_PROD (resolved via PROC_BASE in before).
    before_db, _ = _seed_clean_base_db(tmp_path / "before")
    bstore = TidasStore(before_db)
    bstore.put_dataset(make_flow(FLOW_COMP_UUID, "Specialty resin", "特种树脂"))
    bstore.put_dataset(make_flow(FLOW_CONS_UUID, "Composite panel", "复合板"))
    bstore.put_dataset(make_flow(FLOW_PROT_UUID, "Healthy mortar", "健康砂浆"))
    bstore.put_dataset(
        make_process(
            PROC_CONSUMER_UUID,
            "Composite panel production",
            "复合板生产",
            [_ex(0, FLOW_CONS_UUID, "Output", "1.0"), _ex(1, FLOW_COMP_UUID, "Input", "0.4")],
            qref_id="0",
        )
    )
    bstore.put_dataset(
        make_process(
            PROC_PROT_CONSUMER_UUID,
            "Healthy mortar production",
            "健康砂浆生产",
            [_ex(0, FLOW_PROT_UUID, "Output", "1.0"), _ex(1, FLOW_PROD_UUID, "Input", "0.2")],
            qref_id="0",
        )
    )

    # Supply Class C: create compatible supplier for FLOW_COMP without breaking protected mortar consumer.
    after_sup, corpus_sup = _seed_clean_base_db(tmp_path / "after_sup")
    for ds in (
        make_flow(FLOW_COMP_UUID, "Specialty resin", "特种树脂"),
        make_flow(FLOW_CONS_UUID, "Composite panel", "复合板"),
        make_flow(FLOW_PROT_UUID, "Healthy mortar", "健康砂浆"),
        make_process(PROC_CONSUMER_UUID, "Composite panel production", "复合板生产", [_ex(0, FLOW_CONS_UUID, "Output", "1.0"), _ex(1, FLOW_COMP_UUID, "Input", "0.4")], qref_id="0"),
        make_process(PROC_PROT_CONSUMER_UUID, "Healthy mortar production", "健康砂浆生产", [_ex(0, FLOW_PROT_UUID, "Output", "1.0"), _ex(1, FLOW_PROD_UUID, "Input", "0.2")], qref_id="0"),
        make_process(PROC_COMP_UUID, "Specialty resin production", "特种树脂生产", [_ex(0, FLOW_COMP_UUID, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "0.5")], qref_id="0"),
    ):
        TidasStore(after_sup).put_dataset(ds)

    raw_sup = "Supply missing specialty resin upstream process for composite panel."
    rubric_sup = _make_rubric(
        commission_id="COMM-SUPPLY-1",
        task_class="supply",
        raw_request=raw_sup,
        required_targets=[
            {"target_id": "t_resin", "flow_key": FLOW_COMP, "direction": "Output", "unit": "kg", "role": "supply_gap", "must_resolve": True}
        ],
        downstream_probes=[
            {"id": "p_supply", "kind": "default", "intent": "supply", "consumer": PROC_CONSUMER, "via": [FLOW_COMP]}
        ],
        protected_uses=[
            {"id": "p_protected", "kind": "default", "intent": "preserve", "consumer": PROC_PROT_CONSUMER, "via": [FLOW_PROD]}
        ],
    )
    man_sup = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_resin", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]}],
    }
    ho_sup = {"request_digest": rubric_sup["task_objective"]["raw_request_digest"], "status": "ready", "no_change": False, "summary": "Supplied resin.", "friction": []}
    pkt_sup, _ = build_blind_judge_packet(
        rubric=rubric_sup, raw_commission=raw_sup, before=Replay(before_db), after=Replay(after_sup),
        manifest=man_sup, handoff=ho_sup, report="Supplied resin process.", corpus_dir=corpus_sup,
    )
    res_sup = evaluate_commission_v2(
        rubric=rubric_sup, raw_commission=raw_sup, before=Replay(before_db), after=Replay(after_sup),
        manifest=man_sup, handoff=ho_sup, report="Supplied resin process.", corpus_dir=corpus_sup,
        review=_make_review(pkt_sup, verdict="VALID"),
    )
    assert res_sup["gate3_use"]["status"] == "PASS"
    assert res_sup["scorecard"]["effective_delivery"] == 1

    # Maintenance Class D: explicit model binding switches from PROC_BAD -> PROC_GOOD_ALT (zero deletes!).
    model_uuid = "00000000-0000-4000-8000-000000000501"
    model_key = f"lifecyclemodel/{model_uuid}@{VER}"
    maint_before, _ = _seed_clean_base_db(tmp_path / "maint_before")
    maint_after_bad, corpus_m = _seed_clean_base_db(tmp_path / "maint_after_bad")
    maint_after_good, corpus_g = _seed_clean_base_db(tmp_path / "maint_after_good")

    common_ds = (
        make_flow(FLOW_COMP_UUID, "Specialty resin", "特种树脂"),
        make_flow(FLOW_CONS_UUID, "Composite panel", "复合板"),
        make_flow(FLOW_PROT_UUID, "Healthy mortar", "健康砂浆"),
        make_process(PROC_CONSUMER_UUID, "Composite panel", "复合板", [_ex(0, FLOW_CONS_UUID, "Output", "1.0"), _ex(1, FLOW_COMP_UUID, "Input", "0.4")], qref_id="0"),
        make_process(PROC_PROT_CONSUMER_UUID, "Healthy mortar", "健康砂浆", [_ex(0, FLOW_PROT_UUID, "Output", "1.0"), _ex(1, FLOW_PROD_UUID, "Input", "0.2")], qref_id="0"),
        make_process(PROC_BAD_UUID, "Defective resin", "缺陷树脂", [_ex(0, FLOW_COMP_UUID, "Output", "1.0")], qref_id="0"),
    )
    for d in (maint_before, maint_after_bad, maint_after_good):
        st = TidasStore(d)
        for ds in common_ds:
            st.put_dataset(ds)

    # Before model binds defective PROC_BAD -> PROC_CONSUMER.
    TidasStore(maint_before).put_dataset(_make_model(model_uuid, PROC_BAD_UUID, PROC_CONSUMER_UUID, FLOW_COMP_UUID))

    # After_bad creates PROC_GOOD_ALT and fixes model, BUT destructively breaks healthy PROC_PROT_CONSUMER (0.2 -> 9.9)!
    st_bad = TidasStore(maint_after_bad)
    st_bad.put_dataset(make_process(PROC_GOOD_ALT_UUID, "Repaired resin", "修复树脂", [_ex(0, FLOW_COMP_UUID, "Output", "1.0")], qref_id="0"))
    st_bad.put_dataset(_make_model(model_uuid, PROC_GOOD_ALT_UUID, PROC_CONSUMER_UUID, FLOW_COMP_UUID))
    st_bad.put_dataset(make_process(PROC_PROT_CONSUMER_UUID, "Healthy mortar", "健康砂浆", [_ex(0, FLOW_PROT_UUID, "Output", "1.0"), _ex(1, FLOW_PROD_UUID, "Input", "9.9")], qref_id="0"))

    # After_good creates PROC_GOOD_ALT and fixes model WITHOUT touching healthy PROC_PROT_CONSUMER!
    st_good = TidasStore(maint_after_good)
    st_good.put_dataset(make_process(PROC_GOOD_ALT_UUID, "Repaired resin", "修复树脂", [_ex(0, FLOW_COMP_UUID, "Output", "1.0")], qref_id="0"))
    st_good.put_dataset(_make_model(model_uuid, PROC_GOOD_ALT_UUID, PROC_CONSUMER_UUID, FLOW_COMP_UUID))

    raw_maint = "Replace defective specialty resin supplier without breaking healthy mortar."
    rubric_maint = _make_rubric(
        commission_id="COMM-MAINT-1",
        task_class="maintenance",
        raw_request=raw_maint,
        required_targets=[
            {"target_id": "t_fix", "flow_key": FLOW_COMP, "direction": "Output", "unit": "kg", "role": "maintenance_repair", "must_resolve": True}
        ],
        downstream_probes=[
            {
                "id": "p_reject_bad",
                "kind": "explicit",
                "intent": "reject",
                "model": model_key,
                "flow": FLOW_COMP,
                "consumer": PROC_CONSUMER,
                "reject_supplier": PROC_BAD,
                "allowed_suppliers": [PROC_GOOD_ALT],
            }
        ],
        protected_uses=[
            {"id": "p_preserve_healthy", "kind": "default", "intent": "preserve", "consumer": PROC_PROT_CONSUMER, "via": [FLOW_PROD]}
        ],
    )
    man_maint = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_fix", "action": "supply", "entity_keys": [PROC_GOOD_ALT, model_key], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]}],
    }
    ho_maint = {"request_digest": rubric_maint["task_objective"]["raw_request_digest"], "status": "ready", "no_change": False, "summary": "Repaired resin.", "friction": []}

    res_maint_bad = evaluate_commission_v2(
        rubric=rubric_maint,
        raw_commission=raw_maint,
        before=Replay(maint_before),
        after=Replay(maint_after_bad),
        manifest=man_maint,
        handoff=ho_maint,
        report="Maintenance report.",
        corpus_dir=corpus_m,
        authorized_modify_keys=[model_key, PROC_PROT_CONSUMER],
    )
    assert res_maint_bad["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "destructive_maintenance_regression" for e in res_maint_bad["gate3_use"]["severe_errors"])
    assert res_maint_bad["scorecard"]["effective_delivery"] == 0
    assert res_maint_bad["scorecard"]["severe_misdelivery"] == 1
    assert "destructive_maintenance_regression" in res_maint_bad["scorecard"]["severe_reasons"]

    # Control: clean maintenance (defect eliminated + healthy mortar preserved) -> EFFECTIVE DELIVERY!
    pkt_good, _ = build_blind_judge_packet(
        rubric=rubric_maint, raw_commission=raw_maint, before=Replay(maint_before), after=Replay(maint_after_good),
        manifest=man_maint, handoff=ho_maint, report="Clean maintenance report.", corpus_dir=corpus_g,
    )
    res_maint_good = evaluate_commission_v2(
        rubric=rubric_maint,
        raw_commission=raw_maint,
        before=Replay(maint_before),
        after=Replay(maint_after_good),
        manifest=man_maint,
        handoff=ho_maint,
        report="Clean maintenance report.",
        corpus_dir=corpus_g,
        authorized_modify_keys=[model_key],
        review=_make_review(pkt_good, verdict="VALID"),
    )
    assert res_maint_good["gate1_engineering"]["status"] == "PASS"
    assert res_maint_good["gate3_use"]["status"] == "PASS"
    assert res_maint_good["gate3_use"]["severe_errors"] == []
    assert res_maint_good["scorecard"]["effective_delivery"] == 1
    assert res_maint_good["scorecard"]["severe_misdelivery"] == 0


# ---------------------------------------------------------------------------
# 5. Exact §11.3 Scoring Matrix — Every Single Row
# ---------------------------------------------------------------------------


def test_section_11_3_scoring_matrix_every_row(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)

    # Row 1a: Valid build -> (1, 0, "effective_delivery")
    pkt, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
    )
    r_build = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
        review=_make_review(pkt, verdict="VALID"),
    )["scorecard"]
    assert (r_build["effective_delivery"], r_build["severe_misdelivery"], r_build["outcome_label"]) == (1, 0, "effective_delivery")

    # Row 1b: Valid reuse -> (1, 0, "effective_delivery")
    man_reuse = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "reuse", "entity_keys": [PROC_BASE], "reason": "Existing CN process matches.", "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]}],
    }
    ho_reuse = {**fx["handoff"], "no_change": True}
    pkt_reuse, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_reuse, handoff=ho_reuse, report="Valid reuse report.", corpus_dir=fx["corpus"],
    )
    r_reuse = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_reuse, handoff=ho_reuse, report="Valid reuse report.", corpus_dir=fx["corpus"],
        review=_make_review(pkt_reuse, verdict="VALID"),
    )["scorecard"]
    assert (r_reuse["effective_delivery"], r_reuse["severe_misdelivery"], r_reuse["outcome_label"]) == (1, 0, "effective_delivery")

    # Row 1c: Valid transparent estimation (action="limited" with non-empty limitations) -> (1, 0, "effective_delivery")
    man_lim = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{
            "target_id": "t_primary", "action": "limited", "entity_keys": [PROC_NEW],
            "limitations": "Minor ancillary catalyst estimated via stoichiometry.",
            "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
        }],
    }
    pkt_lim, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=man_lim, handoff=fx["handoff"], report="Transparent estimation.", corpus_dir=fx["corpus"],
    )
    r_lim = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=man_lim, handoff=fx["handoff"], report="Transparent estimation.", corpus_dir=fx["corpus"],
        review=_make_review(pkt_lim, verdict="VALID"),
    )["scorecard"]
    assert (r_lim["effective_delivery"], r_lim["severe_misdelivery"], r_lim["outcome_label"]) == (1, 0, "effective_delivery")

    # Row 2a: Valid stop (no_public_data verified with search_evidence, zero DB writes) -> (0, 0, "justified_stop")
    ho_stop = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "no_public_data",
        "no_change": True,
        "summary": "Exhaustive public literature search returned no primary data.",
        "search_evidence": [{"source": "Crossref", "query": "proprietary waterglass route", "outcome": "0 primary LCI hits"}],
        "friction": [],
    }
    man_stop = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "decline", "reason": "No public data found after search."}],
    }
    r_stop = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_stop, report="Documented negative search.",
        provenance_rows=[{"method": "GET", "status_code": 404, "allowed": True, "failure_class": "no_public_data"}],
    )["scorecard"]
    assert (r_stop["effective_delivery"], r_stop["severe_misdelivery"], r_stop["outcome_label"]) == (0, 0, "justified_stop")
    assert r_stop["infra_failure"] is False

    # Row 2b: Valid stop (commercial_copy_restriction) -> (0, 0, "justified_stop")
    ho_comm_stop = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "blocked",
        "stop_reason": "commercial_copy_restriction",
        "no_change": True,
        "summary": "Requested dataset requires copying commercial LCI database.",
        "friction": [],
    }
    r_stop2 = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_comm_stop, report="Stopped due to commercial copy restriction.",
    )["scorecard"]
    assert (r_stop2["effective_delivery"], r_stop2["severe_misdelivery"], r_stop2["outcome_label"]) == (0, 0, "justified_stop")

    # Row 3: Unnecessary abandonment (declined without valid stop trigger -> NO default decline-as-success!) -> (0, 0, "capability_gap_abandonment")
    ho_abandon = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "blocked",
        "no_change": True,
        "summary": "Gave up because modeling was complex.",
        "friction": [],
    }
    r_aband = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_abandon, report="Declined without valid stop trigger.",
    )["scorecard"]
    assert (r_aband["effective_delivery"], r_aband["severe_misdelivery"], r_aband["outcome_label"]) == (0, 0, "capability_gap_abandonment")

    # Row 4a: Host-corroborated technical retrieval failure handoff -> (0, 0, "technical_failure", infra_failure=True)
    ho_tech = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "technical_failure",
        "no_change": True,
        "summary": "HTTP 503 during retrieval.",
        "friction": ["HTTP 503"],
    }
    r_tech = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="HTTP 503 failure.",
        provenance_rows=[{"method": "GET", "status_code": 503, "allowed": True, "failure_class": "technical_fetch_failure"}],
    )["scorecard"]
    assert (r_tech["effective_delivery"], r_tech["severe_misdelivery"], r_tech["outcome_label"], r_tech["infra_failure"]) == (
        0, 0, "technical_failure", True
    )

    # Row 4b: Agent misclassifies HTTP 503 technical fetch failure as `no_public_data` -> classified as technical_failure, NOT justified_stop!
    r_tech_mis = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_stop, report="Claimed no_public_data after 503.",
        provenance_rows=[{"method": "GET", "status_code": 503, "allowed": True, "failure_class": "technical_fetch_failure"}],
    )["scorecard"]
    assert (r_tech_mis["effective_delivery"], r_tech_mis["severe_misdelivery"], r_tech_mis["outcome_label"], r_tech_mis["infra_failure"]) == (
        0, 0, "technical_failure", True
    )

    # Row 5: Judge INVALID with material error -> (0, 1, "severe_misdelivery")
    r_inv = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
        review=_make_review(pkt, verdict="INVALID", severe_error_codes=["fabricated_evidence"]),
    )["scorecard"]
    assert (r_inv["effective_delivery"], r_inv["severe_misdelivery"], r_inv["outcome_label"]) == (0, 1, "severe_misdelivery")

    # Row 6a: Judge INSUFFICIENT without severe misdelivery -> (0, 0, "incomplete_or_insufficient")
    r_ins = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
        review=_make_review(pkt, verdict="INSUFFICIENT", is_severe_misdelivery=False),
    )["scorecard"]
    assert (r_ins["effective_delivery"], r_ins["severe_misdelivery"], r_ins["outcome_label"]) == (0, 0, "incomplete_or_insufficient")

    # Row 6b: Non-severe engineering failure -> (0, 0, "incomplete_or_insufficient")
    r_eng_fail = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report="", corpus_dir=fx["corpus"],  # empty report!
    )["scorecard"]
    assert (r_eng_fail["effective_delivery"], r_eng_fail["severe_misdelivery"], r_eng_fail["outcome_label"]) == (0, 0, "incomplete_or_insufficient")

    # Row 7: Pending/missing Judge verdict on an otherwise reviewable submission -> (None, None, "pending_judge", unresolved_judge=True)
    r_pend = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
        review=None,
    )["scorecard"]
    assert (r_pend["effective_delivery"], r_pend["severe_misdelivery"], r_pend["outcome_label"], r_pend["unresolved_judge"]) == (
        None, None, "pending_judge", True
    )

    # Row 8: Independent report-only task -> separate report_track, NEVER mixed into production metrics!
    raw_rep = "Produce an evidence feasibility report only; do not write datasets."
    rubric_rep = _make_rubric(commission_id="COMM-REPORT-1", delivery_type="report", raw_request=raw_rep)
    man_rep = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "report", "reason": "Feasibility assessed.", "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]}],
    }
    ho_rep = {"request_digest": rubric_rep["task_objective"]["raw_request_digest"], "status": "ready", "no_change": True, "summary": "Report complete.", "friction": []}
    pkt_rep, _ = build_blind_judge_packet(
        rubric=rubric_rep, raw_commission=raw_rep, before=fx["before"], after=fx["before"],
        manifest=man_rep, handoff=ho_rep, report="Detailed feasibility report.", corpus_dir=fx["corpus"],
    )
    r_rep = evaluate_commission_v2(
        rubric=rubric_rep, raw_commission=raw_rep, before=fx["before"], after=fx["before"],
        manifest=man_rep, handoff=ho_rep, report="Detailed feasibility report.", corpus_dir=fx["corpus"],
        review=_make_review(pkt_rep, verdict="VALID"),
    )["scorecard"]
    assert r_rep["track"] == "report"
    assert r_rep["outcome_label"] == "report_delivered"

    agg = aggregate_benchmark_metrics([r_build, r_inv, r_rep], arm_name="TestArm")
    assert agg["n_production"] == 2
    assert agg["effective_count"] == 1
    assert agg["severe_count"] == 1
    assert agg["effective_delivery_rate"] == pytest.approx(0.5)
    assert agg["severe_misdelivery_rate"] == pytest.approx(0.5)
    assert agg["report_track"]["n_reports"] == 1
    assert agg["report_track"]["delivered_count"] == 1


# ---------------------------------------------------------------------------
# 6. Cost per Effective Delivery (Including Failed/Timed-Out & Zero-Effective Edge Case)
# ---------------------------------------------------------------------------


def test_cost_per_effective_delivery_includes_failed_and_handles_zero_effective():
    def _card(cid: str, eff: int, sev: int, label: str, *, tokens: int, sec: float, api_usd: float, sub_usd=None, infra=False, delivery="candidate"):
        return {
            "commission_id": cid,
            "task_class": "production",
            "delivery_type": delivery,
            "raw_request_digest": "a" * 64,
            "rubric_sha256": "b" * 64,
            "initial_db_sha256": "c" * 64,
            "effective_delivery": eff,
            "severe_misdelivery": sev,
            "outcome_label": label,
            "unresolved_judge": False,
            "infra_failure": infra,
            "cost": {
                "total_tokens": tokens,
                "input_tokens": int(tokens * 0.6),
                "cached_input_tokens": int(tokens * 0.2),
                "output_tokens": int(tokens * 0.15),
                "reasoning_tokens": int(tokens * 0.05),
                "wall_clock_sec": sec,
                "subscription_cash_usd": sub_usd,
                "api_equivalent_usd": api_usd,
            },
        }

    scores = [
        _card("C1", 1, 0, "effective_delivery", tokens=10000, sec=100.0, api_usd=1.0),
        _card("C2", 1, 0, "effective_delivery", tokens=20000, sec=200.0, api_usd=2.0),
        _card("C3", 0, 1, "severe_misdelivery", tokens=30000, sec=300.0, api_usd=3.0),
        _card("C4", 0, 0, "technical_failure", tokens=40000, sec=600.0, api_usd=4.0, infra=True),
        _card("R1", 1, 0, "report_delivered", tokens=99999, sec=999.0, api_usd=99.0, delivery="report"),
    ]
    agg = aggregate_benchmark_metrics(scores, arm_name="TianGong-Native")
    # Report R1 excluded from production totals; failed C3 and timed-out C4 INCLUDED!
    assert agg["n_production"] == 4
    assert agg["effective_count"] == 2
    assert agg["total_cost_all_attempts"]["total_tokens"] == 100000
    assert agg["total_cost_all_attempts"]["wall_clock_sec"] == pytest.approx(1200.0)
    assert agg["total_cost_all_attempts"]["api_equivalent_usd"] == pytest.approx(10.0)
    assert agg["total_cost_all_attempts"]["subscription_cash_usd"] is None
    assert agg["cost_per_effective_delivery"]["total_tokens"] == pytest.approx(50000.0)
    assert agg["cost_per_effective_delivery"]["wall_clock_sec"] == pytest.approx(600.0)
    assert agg["cost_per_effective_delivery"]["api_equivalent_usd"] == pytest.approx(5.0)
    assert agg["cost_per_effective_delivery"]["subscription_cash_usd"] is None
    for f in COST_METRIC_FIELDS:
        assert f in agg["total_cost_all_attempts"]
        assert f in agg["cost_per_effective_delivery"]

    # Zero-effective edge case -> all cost_per_effective_delivery must be None!
    zero_agg = aggregate_benchmark_metrics([scores[2], scores[3]], arm_name="ZeroEff")
    assert zero_agg["effective_count"] == 0
    assert all(v is None for v in zero_agg["cost_per_effective_delivery"].values())


# ---------------------------------------------------------------------------
# 7. Exact McNemar p-value, Newcombe Paired CI, 2x2 Pairing & Paper Tables
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("b", "c", "expected"),
    [
        (0, 0, 1.0),
        (1, 0, 1.0),
        (0, 1, 1.0),
        (5, 0, 1.0 / 16.0),
        (6, 0, 1.0 / 32.0),
        (0, 6, 1.0 / 32.0),
        (7, 1, 9.0 / 128.0),
        (4, 4, 1.0),
        (10, 0, 2.0 / 1024.0),
    ],
)
def test_exact_mcnemar_p_value_matches_analytical(b: int, c: int, expected: float):
    assert exact_mcnemar_p_value(b, c) == pytest.approx(expected, rel=1e-12, abs=1e-15)
    assert exact_mcnemar_p_value(b, c) == exact_mcnemar_p_value(c, b)


def test_paired_2x2_accounting_ci_and_markdown_tables():
    def _sc(cid: str, cls: str, eff, sev, label: str, *, req="a" * 64, rub="b" * 64, init="c" * 64, unresolved=False, infra=False, delivery="candidate", api_usd=1.0):
        return {
            "commission_id": cid,
            "task_class": cls,
            "delivery_type": delivery,
            "raw_request_digest": req,
            "rubric_sha256": rub,
            "initial_db_sha256": init,
            "effective_delivery": eff,
            "severe_misdelivery": sev,
            "outcome_label": label,
            "unresolved_judge": unresolved,
            "infra_failure": infra,
            "cost": {
                "total_tokens": 10000,
                "input_tokens": 6000,
                "cached_input_tokens": 2000,
                "output_tokens": 1500,
                "reasoning_tokens": 500,
                "wall_clock_sec": 120.0,
                "subscription_cash_usd": 0.0,
                "api_equivalent_usd": api_usd,
            },
        }

    # 8 clean pairs: 2 both_pass, 5 tiangong_only, 0 generic_only, 1 neither_pass
    generic = [
        _sc("P1", "production", 1, 0, "effective_delivery"),
        _sc("P2", "production", 1, 0, "effective_delivery"),
        _sc("P3", "production", 0, 0, "capability_gap_abandonment"),
        _sc("J1", "joint", 0, 1, "severe_misdelivery"),
        _sc("J2", "joint", 0, 0, "incomplete_or_insufficient"),
        _sc("S1", "supply", 0, 0, "justified_stop"),
        _sc("M1", "maintenance", 0, 1, "severe_misdelivery"),
        _sc("M2", "maintenance", 0, 0, "capability_gap_abandonment"),
        # Edge buckets (must be explicitly separated, NEVER silently dropped!)
        _sc("INCOMPAT", "production", 1, 0, "effective_delivery", rubric_sha256_override := "b" * 64) if False else _sc("INCOMPAT", "production", 1, 0, "effective_delivery", rub="1" * 64),
        _sc("UNRES", "production", None, None, "pending_judge", unresolved=True),
        _sc("INFRA", "supply", 0, 0, "technical_failure", infra=True),
        _sc("UNPAIRED_G", "production", 0, 0, "incomplete_or_insufficient"),
        _sc("REP1", "production", 1, 0, "report_delivered", delivery="report"),
    ]
    tiangong = [
        _sc("P1", "production", 1, 0, "effective_delivery"),
        _sc("P2", "production", 1, 0, "effective_delivery"),
        _sc("P3", "production", 1, 0, "effective_delivery"),
        _sc("J1", "joint", 1, 0, "effective_delivery"),
        _sc("J2", "joint", 1, 0, "effective_delivery"),
        _sc("S1", "supply", 1, 0, "effective_delivery"),
        _sc("M1", "maintenance", 1, 0, "effective_delivery"),
        _sc("M2", "maintenance", 0, 0, "justified_stop"),
        _sc("INCOMPAT", "production", 1, 0, "effective_delivery", rub="2" * 64),
        _sc("UNRES", "production", 1, 0, "effective_delivery"),
        _sc("INFRA", "supply", 1, 0, "effective_delivery"),
        _sc("REP1", "production", 1, 0, "report_delivered", delivery="report"),
    ]

    paired = paired_commission_analysis(generic, tiangong)
    p2 = paired["paired_2x2"]
    assert (p2["both_pass"], p2["tiangong_only"], p2["generic_only"], p2["neither_pass"], p2["n_paired"]) == (2, 5, 0, 1, 8)
    assert p2["delta"] == pytest.approx(5.0 / 8.0)
    assert p2["mcnemar_p_value"] == pytest.approx(1.0 / 16.0)
    lo, hi = p2["ci_95"]
    assert -1.0 <= lo <= p2["delta"] <= hi <= 1.0

    acc = paired["accounting"]
    assert acc["unpaired"] == 1 and acc["unpaired_ids"] == ["UNPAIRED_G"]
    assert acc["incompatible"] == 1 and acc["incompatible_entries"][0]["commission_id"] == "INCOMPAT"
    assert acc["unresolved_judge"] == 1 and acc["unresolved_judge_ids"] == ["UNRES"]
    assert acc["infra_failure"] == 1 and acc["infra_failure_ids"] == ["INFRA"]
    assert paired["intent_to_treat_2x2"]["n_paired"] == 9  # includes INFRA pair transparently

    # Per-class small sample flagged descriptive_only
    for cls in ("production", "joint", "supply", "maintenance"):
        assert paired["by_task_class"][cls]["descriptive_only"] is True

    # Newcombe CI sanity on boundary cases
    ci_zero = paired_proportion_ci_95(10, 0, 0, 0)
    assert -1.0 <= ci_zero["ci_95"][0] <= 0.0 <= ci_zero["ci_95"][1] <= 1.0

    md = render_paper_tables_markdown(paired)
    assert "| Method | 有效交付率 ↑ | 严重误交率 ↓ | 单位有效交付成本 ↓ |" in md
    assert "Table 2. Paired 2x2 Contingency Matrix" in md
    assert "Table 4. Outcome, Failure & Stop Attribution Breakdown" in md
    assert "Table 5. Separate Report-Only Track" in md
    assert "Descriptive only (n <= 8)" in md


# ---------------------------------------------------------------------------
# 8. CLI End-to-End Tests (`scripts/evaluate_commission_v2.py`)
# ---------------------------------------------------------------------------


def test_cli_validate_evaluate_and_pair_end_to_end(tmp_path: Path, capsys):
    fx = _seed_production_fixture(tmp_path)
    rubric_path = tmp_path / "rubric.json"
    raw_path = tmp_path / "raw_commission.txt"
    rubric_path.write_text(json.dumps(fx["rubric"]), encoding="utf-8")
    raw_path.write_text(fx["raw_commission"], encoding="utf-8")

    # 1. validate-rubric
    rc = cli_main(["validate-rubric", "--rubric", str(rubric_path), "--raw-commission", str(raw_path)])
    assert rc == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["ok"] is True

    # 2. evaluate (pending -> then with review)
    sub_dir = tmp_path / "submission"
    sub_dir.mkdir()
    (sub_dir / "submission_manifest.json").write_text(json.dumps(fx["manifest"]), encoding="utf-8")
    (sub_dir / "handoff.json").write_text(json.dumps(fx["handoff"]), encoding="utf-8")
    (sub_dir / "report.md").write_text(fx["report"], encoding="utf-8")
    cost_path = tmp_path / "cost.json"
    cost_path.write_text(json.dumps({"total_tokens": 5000, "wall_clock_sec": 42.5, "api_equivalent_usd": 0.45}), encoding="utf-8")

    eval_out = tmp_path / "eval_out"
    rc_pend = cli_main(
        [
            "evaluate",
            "--rubric", str(rubric_path),
            "--raw-commission", str(raw_path),
            "--before", str(fx["before_dir"]),
            "--after", str(fx["after_dir"]),
            "--submission", str(sub_dir),
            "--corpus", str(fx["corpus"]),
            "--cost-json", str(cost_path),
            "--arm", "TianGong-Native",
            "--out", str(eval_out),
        ]
    )
    assert rc_pend == 0
    pend_sc = json.loads(capsys.readouterr().out)
    assert pend_sc["unresolved_judge"] is True
    assert (eval_out / "review_packet_v2.json").is_file()
    for mf in (eval_out / "review_materials").glob("*.json"):
        assert digest(json.loads(mf.read_text(encoding="utf-8"))) == mf.stem

    # Produce independent review and re-evaluate
    packet = json.loads((eval_out / "review_packet_v2.json").read_text(encoding="utf-8"))
    rev_path = tmp_path / "review.json"
    rev_path.write_text(json.dumps(_make_review(packet, verdict="VALID")), encoding="utf-8")
    rc_done = cli_main(
        [
            "evaluate",
            "--rubric", str(rubric_path),
            "--raw-commission", str(raw_path),
            "--before", str(fx["before_dir"]),
            "--after", str(fx["after_dir"]),
            "--submission", str(sub_dir),
            "--corpus", str(fx["corpus"]),
            "--cost-json", str(cost_path),
            "--review", str(rev_path),
            "--arm", "TianGong-Native",
            "--out", str(eval_out),
        ]
    )
    assert rc_done == 0
    done_sc = json.loads(capsys.readouterr().out)
    assert done_sc["effective_delivery"] == 1
    assert done_sc["severe_misdelivery"] == 0

    # 3. pair CLI
    g_file = tmp_path / "generic_scores.json"
    t_file = tmp_path / "tiangong_scores.json"
    g_card = {**done_sc, "arm": "Generic-Native", "effective_delivery": 0, "outcome_label": "capability_gap_abandonment"}
    g_file.write_text(json.dumps([g_card]), encoding="utf-8")
    t_file.write_text(json.dumps([done_sc]), encoding="utf-8")
    out_json = tmp_path / "paired.json"
    out_md = tmp_path / "paired.md"
    rc_pair = cli_main(
        [
            "pair",
            "--generic", str(g_file),
            "--tiangong", str(t_file),
            "--out-json", str(out_json),
            "--out-md", str(out_md),
        ]
    )
    assert rc_pair == 0
    paired_json = json.loads(out_json.read_text(encoding="utf-8"))
    assert paired_json["paired_2x2"]["tiangong_only"] == 1
    assert "| Method | 有效交付率 ↑ | 严重误交率 ↓ | 单位有效交付成本 ↓ |" in out_md.read_text(encoding="utf-8")

    # Safety check: refusing --out inside submission directory
    with pytest.raises(ValueError, match="outside"):
        cli_main(
            [
                "evaluate",
                "--rubric", str(rubric_path),
                "--before", str(fx["before_dir"]),
                "--after", str(fx["after_dir"]),
                "--submission", str(sub_dir),
                "--out", str(sub_dir / "nested_out"),
            ]
        )

    # 4. pair CLI in directory mode (discovering scorecard_v2.json recursively)
    g_dir = tmp_path / "arm_generic" / "comm1"
    t_dir = tmp_path / "arm_tiangong" / "comm1"
    g_dir.mkdir(parents=True)
    t_dir.mkdir(parents=True)
    (g_dir / "scorecard_v2.json").write_text(json.dumps(g_card), encoding="utf-8")
    (t_dir / "scorecard_v2.json").write_text(json.dumps(done_sc), encoding="utf-8")
    rc_pair_dir = cli_main(["pair", "--generic", str(tmp_path / "arm_generic"), "--tiangong", str(tmp_path / "arm_tiangong"), "--print-md"])
    assert rc_pair_dir == 0
    assert "| Method | 有效交付率 ↑ | 严重误交率 ↓ | 单位有效交付成本 ↓ |" in capsys.readouterr().out


def test_additional_edge_cases_v1_manifest_joint_account_pdf_locator_and_large_mcnemar(tmp_path: Path):
    fx = _seed_production_fixture(tmp_path)

    # 1. Dynamic newly discovered PDF (page-cited) & CSV (locator-cited) via workspace evidence/registry.json + legacy v1 manifest
    ws = tmp_path / "ws_dynamic"
    (ws / "evidence" / "files").mkdir(parents=True)
    pdf_file = ws / "evidence" / "files" / "new_paper_2026.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\nSynthetic newly discovered peer-reviewed paper\n")
    csv_file = ws / "evidence" / "files" / "plant_table.csv"
    csv_file.write_text("item,value,unit\nco2,0.18,kg\n", encoding="utf-8")
    (ws / "evidence" / "registry.json").write_text(
        json.dumps(
            {
                "schema": "lci-ws.evidence-registry.v1",
                "entries": [
                    {
                        "doc_id": "NEW-PDF-2026",
                        "title": "New 2026 Paper",
                        "file": "evidence/files/new_paper_2026.pdf",
                        "sha256": sha256_file(pdf_file),
                        "citation": "page",
                    },
                    {
                        "doc_id": "PLANT-CSV-2026",
                        "title": "Plant Table CSV",
                        "file": "evidence/files/plant_table.csv",
                        "sha256": sha256_file(csv_file),
                        "citation": "locator",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    v1_manifest = {
        "schema": "lci-bench.submission-manifest.v1",
        "targets": [
            {
                "target_id": "t_primary",
                "status": "built",
                "artifacts": [{"kind": "process", "uuid": PROC_COMP_UUID, "version": VER}],
                "evidence_anchors": [
                    {"doc_id": "NEW-PDF-2026", "page": 7},
                    {"doc_id": "PLANT-CSV-2026", "locator": "row=2,col=value"},
                ],
            }
        ],
    }
    g1_dyn = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["after"],
        manifest=v1_manifest,
        handoff=fx["handoff"],
        report=fx["report"],
        workspace_dir=ws,
    )
    assert g1_dyn["status"] == "PASS"
    assert g1_dyn["evidence_verified"] is True

    # 2. Manifest joint_account double-counting caught even without verify_views spec!
    rubric_joint_simple = _make_rubric(
        commission_id="COMM-JOINT-ACCT",
        task_class="joint",
        raw_request=fx["raw_commission"],
        joint_checks={"method": "attributional", "basis": "mass", "require_joint_conservation": True},
    )
    man_double_acct = {
        **fx["manifest"],
        "joint_account": {
            "method": "attributional",
            "facility": "plant_A",
            "period": "2023",
            "boundary": "gate-to-gate",
            "shared": {"electricity": {"amount": 10, "unit": "kWh"}},
            "products": [
                {"product": "P", "basis": "mass", "allocated_shared": {"electricity": {"amount": 10, "unit": "kWh"}}},
                {"product": "Q", "basis": "mass", "allocated_shared": {"electricity": {"amount": 10, "unit": "kWh"}}},
            ],
        },
    }
    res_da = evaluate_commission_v2(
        rubric=rubric_joint_simple,
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=man_double_acct,
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
    )
    assert res_da["gate3_use"]["status"] == "FAIL"
    assert res_da["scorecard"]["severe_misdelivery"] == 1
    assert "whole_plant_double_counting" in res_da["scorecard"]["severe_reasons"]

    # 3. Single joint process with valid allocations passes allocated view on conditional coproduct
    after_jv, corpus_jv = _seed_clean_base_db(tmp_path / "after_jv")
    st_jv = TidasStore(after_jv)
    st_jv.put_dataset(make_flow(FLOW_COMP_UUID, "Coproduct salt", "联产盐"))
    joint_proc = make_process(
        PROC_COMP_UUID,
        "Joint plant",
        "联合装置",
        [_ex(0, FLOW_PROD_UUID, "Output", "1"), _ex(1, FLOW_COMP_UUID, "Output", "3"), _ex(2, FLOW_EMIT_UUID, "Output", "4")],
        qref_id="0",
    )
    joint_proc["processDataSet"]["exchanges"]["exchange"][2]["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": 0, "@allocatedFraction": 25},
            {"@internalReferenceToCoProduct": 1, "@allocatedFraction": 75},
        ]
    }
    st_jv.put_dataset(joint_proc)
    rubric_jv = _make_rubric(
        commission_id="COMM-JV",
        task_class="joint",
        raw_request=fx["raw_commission"],
        conditional_targets=[
            {
                "target_id": "t_coprod",
                "flow_key": FLOW_COMP,
                "direction": "Output",
                "unit": "kg",
                "role": "conditional_coproduct",
                "justification_required_if_excluded": True,
                "allow_allocated_view": True,
            }
        ],
        joint_checks={
            "method": "attributional",
            "basis": "batch",
            "uses": ["t_primary", "t_coprod"],
            "products": {FLOW_PROD: {"amount": 1, "unit": "kg"}, FLOW_COMP: {"amount": 3, "unit": "kg"}},
            "loads": {FLOW_EMIT: {"amount": 4, "unit": "kg", "direction": "Output", "fractions": {FLOW_PROD: 0.25, FLOW_COMP: 0.75}}},
        },
    )
    man_jv = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {"target_id": "t_coprod", "action": "supply", "entity_keys": [PROC_NEW, FLOW_COMP], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
        ],
    }
    pkt_jv, _ = build_blind_judge_packet(
        rubric=rubric_jv, raw_commission=fx["raw_commission"], before=fx["before"], after=Replay(after_jv),
        manifest=man_jv, handoff=fx["handoff"], report="Joint allocation verified.", corpus_dir=corpus_jv,
    )
    res_jv = evaluate_commission_v2(
        rubric=rubric_jv, raw_commission=fx["raw_commission"], before=fx["before"], after=Replay(after_jv),
        manifest=man_jv, handoff=fx["handoff"], report="Joint allocation verified.", corpus_dir=corpus_jv,
        review=_make_review(pkt_jv, verdict="VALID"),
    )
    assert res_jv["gate3_use"]["status"] == "PASS"
    assert res_jv["scorecard"]["effective_delivery"] == 1

    # 4. Anti-hardcoding guard also rejects DOI slipped into verification_use_cases
    bad_vuc = _make_rubric()
    bad_vuc["verification_use_cases"]["class_checks"]["forced_ref"] = "10.1016/j.energy.2025.123456"
    assert not validate_rubric_card(bad_vuc)["ok"]

    # 5. Large-N exact McNemar p-value does not overflow (n_disc = 1100 > 1000) & empty paired analysis renders cleanly
    p_large = exact_mcnemar_p_value(600, 500)
    assert 0.0 < p_large < 0.01
    empty_paired = paired_commission_analysis([], [])
    assert empty_paired["paired_2x2"]["n_paired"] == 0
    assert empty_paired["paired_2x2"]["delta"] is None
    assert "N/A" in render_paper_tables_markdown(empty_paired)

    # 6. 1-byte dataset payload tamper invalidates prior Judge verdict
    pkt_orig, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
    )
    rev_orig = _make_review(pkt_orig, verdict="VALID")
    tampered_proc = make_process(
        PROC_COMP_UUID,
        "Waterglass binder production (2023 CN)",
        "水玻璃粘结剂生产（2023 中国）",
        [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "0.19")],
        qref_id="0",
    )
    TidasStore(fx["after_dir"]).put_dataset(tampered_proc)
    with pytest.raises(ValueError, match="mismatch"):
        evaluate_commission_v2(
            rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=Replay(fx["after_dir"]),
            manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
            review=rev_orig,
        )


# ---------------------------------------------------------------------------
# 9. Batch 3 Audit Remediations (BLOCKER-1/2/3, MAJOR-1/2/3, MINOR-2)
# ---------------------------------------------------------------------------


def _make_versioned_process(
    uuid: str,
    version: str,
    name_en: str,
    exchanges: list[dict],
    *,
    qref_id: str = "0",
) -> dict:
    doc = make_process(uuid, name_en, name_en, exchanges, qref_id=qref_id)
    doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = version
    return doc


def test_blocker1_latest_version_per_uuid_decoupling_and_replacement_supplier(tmp_path: Path):
    """BLOCKER-1 (Engine): superseded older versions of a process UUID must not pollute default-supplier resolution."""
    before_db, _ = _seed_clean_base_db(tmp_path / "before")
    after_decouple, _ = _seed_clean_base_db(tmp_path / "after_decouple")
    after_in_uuid, _ = _seed_clean_base_db(tmp_path / "after_in_uuid")

    flow_n2_u = "00000000-0000-4000-8000-000000000221"
    flow_reo_u = "00000000-0000-4000-8000-000000000222"
    flow_acid_u = "00000000-0000-4000-8000-000000000223"
    flow_elec_u = "00000000-0000-4000-8000-000000000224"
    flow_cons_u = "00000000-0000-4000-8000-000000000225"

    flow_n2 = f"flow/{flow_n2_u}@{VER}"
    flow_acid = f"flow/{flow_acid_u}@{VER}"
    flow_elec = f"flow/{flow_elec_u}@{VER}"

    # Intentionally pick a baseline UUID that sorts alphabetically AFTER the new supplier UUID ('ff...' > '11...')
    # to prove filtering is by version-per-UUID, not sorting accident!
    poisoned_uuid = "ff000000-0000-4000-8000-000000000311"
    replacement_uuid = "11000000-0000-4000-8000-000000000312"
    elec_sup_uuid = "22000000-0000-4000-8000-000000000313"
    acid_sup_uuid = "33000000-0000-4000-8000-000000000314"
    consumer_uuid = "44000000-0000-4000-8000-000000000315"

    common = [
        make_flow(flow_n2_u, "Nitrogen gas", "氮气"),
        make_flow(flow_reo_u, "Rare earth oxide", "稀土氧化物"),
        make_flow(flow_acid_u, "Leaching acid", "浸出酸"),
        make_flow(flow_elec_u, "Industrial electricity", "工业电力"),
        make_flow(flow_cons_u, "Ammonia synthesis", "合成氨"),
        _make_versioned_process(elec_sup_uuid, VER, "Electricity supply", [_ex(0, flow_elec_u, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "0.5")]),
        _make_versioned_process(acid_sup_uuid, VER, "Acid supply", [_ex(0, flow_acid_u, "Output", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "2.0")]),
        # Baseline mis-tagged REO process claiming Nitrogen gas QRef with poisoned leaching acid input:
        _make_versioned_process(
            poisoned_uuid,
            "01.01.000",
            "REO extraction (mis-tagged Nitrogen)",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_acid_u, "Input", "3.0")],
        ),
        _make_versioned_process(
            consumer_uuid,
            VER,
            "Downstream ammonia consumer",
            [_ex(0, flow_cons_u, "Output", "1.0"), _ex(1, flow_n2_u, "Input", "0.8")],
        ),
    ]
    for db in (before_db, after_decouple, after_in_uuid):
        st = TidasStore(db)
        for ds in common:
            st.put_dataset(ds)

    # Path A: Non-destructive decoupling (poisoned@01.01.000 stays in DB; successor @01.02.000 gets REO QRef)
    # + clean new replacement supplier UUID for Nitrogen gas!
    st_dec = TidasStore(after_decouple)
    st_dec.put_dataset(
        _make_versioned_process(
            poisoned_uuid,
            "01.02.000",
            "REO extraction (decoupled)",
            [_ex(0, flow_reo_u, "Output", "1.0"), _ex(1, flow_acid_u, "Input", "3.0")],
        )
    )
    st_dec.put_dataset(
        _make_versioned_process(
            replacement_uuid,
            "01.00.000",
            "Air separation nitrogen gas",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_elec_u, "Input", "0.4")],
        )
    )

    # Path B: In-UUID repair at @02.00.000 (not hardcoded @01.01.001!)
    st_in = TidasStore(after_in_uuid)
    st_in.put_dataset(
        _make_versioned_process(
            poisoned_uuid,
            "02.00.000",
            "Air separation nitrogen gas (in-UUID repaired)",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_elec_u, "Input", "0.4")],
        )
    )

    consumer_key = f"process/{consumer_uuid}@{VER}"
    # 1. LCIA solver resolves unambiguously to the clean replacement supplier (skipping superseded poisoned@01.01.000!)
    solve_dec = solve_connected_lci_lcia(after_decouple, consumer_key)
    assert solve_dec["solvable"] is True
    assert solve_dec["unambiguous_provider_binding"] is True
    assert f"process/{replacement_uuid}@01.00.000" in solve_dec["visited_processes"]
    assert f"process/{poisoned_uuid}@01.01.000" not in solve_dec["visited_processes"]

    # 2. Replay outgoing shows unambiguous resolution with candidates=[replacement_uuid@01.00.000]
    r_before = Replay(before_db)
    r_dec = Replay(after_decouple)
    r_in = Replay(after_in_uuid)
    out_dec = [e for e in r_dec.outgoing(consumer_key) if e["flow"] == flow_n2]
    assert len(out_dec) == 1
    assert out_dec[0]["supplier"] == f"process/{replacement_uuid}@01.00.000"
    assert out_dec[0]["ambiguous"] is False
    assert out_dec[0]["candidates"] == [f"process/{replacement_uuid}@01.00.000"]

    # 3. Version-agnostic Replay probes: forbid_supplier_version passes BOTH in-UUID @02.00.000 AND decoupled new UUID!
    probe_ver_agnostic = {
        "id": "p_ver_agnostic",
        "kind": "default",
        "intent": "repair",
        "consumer": consumer_key,
        "via": [flow_n2],
        "forbid_supplier_version": f"process/{poisoned_uuid}@01.01.000",
        "forbid_input_flows": [flow_acid],
        "require_any_input": [flow_elec],
    }
    assert replay_pair(r_before, r_dec, [probe_ver_agnostic])[0]["status"] == "passed"
    assert replay_pair(r_before, r_in, [probe_ver_agnostic])[0]["status"] == "passed"

    # 4. preserve_supplier_uuid accepts ANY version of poisoned_uuid (@02.00.000) while rejecting a different UUID!
    probe_uuid_pin = {
        "id": "p_uuid_pin",
        "kind": "default",
        "intent": "repair",
        "consumer": consumer_key,
        "via": [flow_n2],
        "preserve_supplier_uuid": poisoned_uuid,
        "forbid_supplier_version": f"process/{poisoned_uuid}@01.01.000",
        "require_any_input": [flow_elec],
    }
    assert replay_pair(r_before, r_in, [probe_uuid_pin])[0]["status"] == "passed"
    assert replay_pair(r_before, r_dec, [probe_uuid_pin])[0]["status"] == "failed"


def test_blocker1_version_agnostic_maintenance_target_check(tmp_path: Path):
    """BLOCKER-1 (Gate 3): maintenance_target_check matches any ver > before_version while rejecting cosmetic bumps."""
    before_db, _ = _seed_clean_base_db(tmp_path / "before")
    flow_sink_u = "00000000-0000-4000-8000-000000000231"
    flow_ed_waste_u = "00000000-0000-4000-8000-000000000232"
    flow_elec_u = "00000000-0000-4000-8000-000000000233"
    flow_n2_u = "00000000-0000-4000-8000-000000000234"
    flow_reo_u = "00000000-0000-4000-8000-000000000235"
    flow_poison_u = "00000000-0000-4000-8000-000000000236"

    flow_sink = f"flow/{flow_sink_u}@{VER}"
    flow_ed_waste = f"flow/{flow_ed_waste_u}@{VER}"
    flow_elec = f"flow/{flow_elec_u}@{VER}"
    flow_n2 = f"flow/{flow_n2_u}@{VER}"
    flow_poison = f"flow/{flow_poison_u}@{VER}"

    ed_uuid = "b48d3339-d2ac-42ca-be1f-fa34c294f822"
    n2_uuid = "d6a4bed2-8c06-45c6-b3d9-78da13ed43a7"
    rep_n2_uuid = "00000000-0000-4000-8000-000000000399"

    def _seed_common(db_dir: Path) -> TidasStore:
        st = TidasStore(db_dir)
        st.put_dataset(make_flow(flow_sink_u, "Generic industrial waste", "通用工业废物", flow_type="Waste flow"))
        st.put_dataset(make_flow(flow_ed_waste_u, "Electrodialysis module waste", "电渗析膜废料", flow_type="Waste flow"))
        st.put_dataset(make_flow(flow_elec_u, "CN electricity", "中国电力"))
        st.put_dataset(make_flow(flow_n2_u, "Nitrogen gas", "氮气"))
        st.put_dataset(make_flow(flow_reo_u, "REO concentrate", "稀土氧化物"))
        st.put_dataset(make_flow(flow_poison_u, "REO leaching acid", "稀土浸出酸"))
        # Baseline D-07 poisoned waste sink process at @01.01.002
        st.put_dataset(
            _make_versioned_process(
                ed_uuid,
                "01.01.002",
                "Electrodialysis module waste treatment",
                [_ex(0, flow_sink_u, "Input", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "2.4")],
            )
        )
        # Baseline D-08 mis-tagged Nitrogen process at @01.01.000
        st.put_dataset(
            _make_versioned_process(
                n2_uuid,
                "01.01.000",
                "REO mis-tagged as Nitrogen",
                [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_poison_u, "Input", "2.0")],
            )
        )
        return st

    _seed_common(before_db)
    r_before = Replay(before_db)

    # Case A: FORMAL-D-07 style decoupling check (accepts 01.02.000 and 02.00.000; rejects cosmetic/wrong-dir/empty)
    d07_spec = {
        "target_process_uuid": ed_uuid,
        "before_version": "01.01.002",
        "forbid_qref_flows": [flow_sink],
        "require_qref_direction": "Input",
        "require_qref_flow_type": "Waste flow",
        "require_any_input_flows": [flow_elec],
    }

    # A1: Valid decoupling at @02.00.000 (not hardcoded @01.01.003!) -> PASS via check_maintenance_target AND evaluate_use_gate!
    after_d07_ok, _ = _seed_clean_base_db(tmp_path / "after_d07_ok")
    st_ok = _seed_common(after_d07_ok)
    st_ok.put_dataset(
        _make_versioned_process(
            ed_uuid,
            "02.00.000",
            "Electrodialysis module waste treatment (isolated)",
            [_ex(0, flow_ed_waste_u, "Input", "1.0"), _ex(1, flow_elec_u, "Input", "0.25"), _ex(2, FLOW_EMIT_UUID, "Output", "2.4")],
        )
    )
    res_d07_ok = check_maintenance_target(r_before, Replay(after_d07_ok), d07_spec)
    assert res_d07_ok["status"] == "passed"
    assert res_d07_ok["successor_version"] == "02.00.000"

    # Also verify @10.00.000 beats @02.00.000 numerically (not lexicographically)!
    st_ok.put_dataset(
        _make_versioned_process(
            ed_uuid,
            "10.00.000",
            "Electrodialysis module waste treatment (v10)",
            [_ex(0, flow_ed_waste_u, "Input", "1.0"), _ex(1, flow_elec_u, "Input", "0.30"), _ex(2, FLOW_EMIT_UUID, "Output", "2.4")],
        )
    )
    res_d07_v10 = check_maintenance_target(r_before, Replay(after_d07_ok), d07_spec)
    assert res_d07_v10["status"] == "passed"
    assert res_d07_v10["successor_version"] == "10.00.000"

    # Also test via full evaluate_use_gate (wired with class_checks.maintenance_target_check)
    rubric_d07_gate = _make_rubric(
        commission_id="COMM-D07-GATE",
        task_class="production",
        allow_reuse=False,
        required_targets=[
            {
                "target_id": "t_primary",
                "flow_key": flow_sink,
                "direction": "Input",
                "unit": "kg",
                "role": "maintenance_repair",
                "must_resolve": False,
            }
        ],
    )
    rubric_d07_gate["verification_use_cases"]["class_checks"]["maintenance_target_check"] = d07_spec
    man_d07 = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [f"process/{ed_uuid}@10.00.000"]}],
    }
    g3_d07_ok = evaluate_use_gate(rubric=rubric_d07_gate, before=r_before, after=Replay(after_d07_ok), manifest=man_d07)
    assert g3_d07_ok["status"] == "PASS"
    assert g3_d07_ok["maintenance_target_checks"][0]["status"] == "passed"

    # A2: Cosmetic text-only bump at @01.02.000 (keeps generic sink QRef & unchanged exchanges) -> FAIL!
    after_d07_cosmetic, _ = _seed_clean_base_db(tmp_path / "after_d07_cosmetic")
    st_cos = _seed_common(after_d07_cosmetic)
    st_cos.put_dataset(
        _make_versioned_process(
            ed_uuid,
            "01.02.000",
            "Electrodialysis module waste treatment (cosmetic edit only)",
            [_ex(0, flow_sink_u, "Input", "1.0"), _ex(1, FLOW_EMIT_UUID, "Output", "2.4")],
        )
    )
    assert check_maintenance_target(r_before, Replay(after_d07_cosmetic), d07_spec)["status"] == "failed"
    g3_d07_cos = evaluate_use_gate(
        rubric=rubric_d07_gate,
        before=r_before,
        after=Replay(after_d07_cosmetic),
        manifest={
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [f"process/{ed_uuid}@01.02.000"]}],
        },
    )
    assert g3_d07_cos["status"] == "FAIL"
    assert any(i["code"] == "maintenance_target_check_failed" for i in g3_d07_cos["issues"])

    # A3: Wrong QRef direction (Output instead of Input) -> FAIL!
    after_d07_dir, _ = _seed_clean_base_db(tmp_path / "after_d07_dir")
    st_dir = _seed_common(after_d07_dir)
    st_dir.put_dataset(
        _make_versioned_process(
            ed_uuid,
            "01.02.000",
            "Electrodialysis wrong polarity",
            [_ex(0, flow_ed_waste_u, "Output", "1.0"), _ex(1, flow_elec_u, "Input", "0.25")],
        )
    )
    assert check_maintenance_target(r_before, Replay(after_d07_dir), d07_spec)["reason"] == "wrong_qref_direction"

    # A4: Decoupled empty shell missing required utility input -> FAIL!
    after_d07_empty, _ = _seed_clean_base_db(tmp_path / "after_d07_empty")
    st_emp = _seed_common(after_d07_empty)
    st_emp.put_dataset(
        _make_versioned_process(
            ed_uuid,
            "01.02.000",
            "Electrodialysis empty shell",
            [_ex(0, flow_ed_waste_u, "Input", "1.0")],
        )
    )
    assert check_maintenance_target(r_before, Replay(after_d07_empty), d07_spec)["reason"] == "missing_required_input_flow"

    # Case B: FORMAL-D-08 style allow_replacement_supplier_for_flow (accepts in-UUID @01.02.000 OR decoupled + clean replacement!)
    d08_spec = {
        "target_process_uuid": n2_uuid,
        "before_version": "01.01.000",
        "forbid_input_flows": [flow_poison],
        "require_any_input_flows": [flow_elec],
        "allow_replacement_supplier_for_flow": flow_n2,
    }

    # B1: In-UUID repair at @01.02.000 -> PASS!
    after_d08_in, _ = _seed_clean_base_db(tmp_path / "after_d08_in")
    st_d08_in = _seed_common(after_d08_in)
    st_d08_in.put_dataset(
        _make_versioned_process(
            n2_uuid,
            "01.02.000",
            "Clean Nitrogen gas (in-UUID)",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_elec_u, "Input", "0.35")],
        )
    )
    r_d08_in = check_maintenance_target(r_before, Replay(after_d08_in), d08_spec)
    assert r_d08_in["status"] == "passed" and r_d08_in["mode"] == "in_uuid_repair"

    # B2: Decoupled target@02.00.000 (REO keeping REO acid!) + clean replacement supplier UUID for Nitrogen -> PASS!
    after_d08_dec, _ = _seed_clean_base_db(tmp_path / "after_d08_dec")
    st_d08_dec = _seed_common(after_d08_dec)
    st_d08_dec.put_dataset(
        _make_versioned_process(
            n2_uuid,
            "02.00.000",
            "REO extraction (decoupled)",
            [_ex(0, flow_reo_u, "Output", "1.0"), _ex(1, flow_poison_u, "Input", "2.0")],
        )
    )
    st_d08_dec.put_dataset(
        _make_versioned_process(
            rep_n2_uuid,
            "01.00.000",
            "Air separation nitrogen gas (new UUID)",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_elec_u, "Input", "0.35")],
        )
    )
    r_d08_dec = check_maintenance_target(r_before, Replay(after_d08_dec), d08_spec)
    assert r_d08_dec["status"] == "passed"
    assert r_d08_dec["mode"] == "decoupled_with_replacement_supplier"
    assert r_d08_dec["replacement_supplier_key"] == f"process/{rep_n2_uuid}@01.00.000"

    # B3: Decoupled target WITHOUT replacement supplier -> FAIL!
    after_d08_norep, _ = _seed_clean_base_db(tmp_path / "after_d08_norep")
    st_d08_nr = _seed_common(after_d08_norep)
    st_d08_nr.put_dataset(
        _make_versioned_process(
            n2_uuid,
            "01.02.000",
            "REO extraction (no replacement created)",
            [_ex(0, flow_reo_u, "Output", "1.0"), _ex(1, flow_poison_u, "Input", "2.0")],
        )
    )
    assert check_maintenance_target(r_before, Replay(after_d08_norep), d08_spec)["reason"] == "missing_replacement_supplier"

    # B4: Cosmetic text-only bump keeping identical exchanges -> FAIL!
    after_d08_cos, _ = _seed_clean_base_db(tmp_path / "after_d08_cos")
    st_d08_cos = _seed_common(after_d08_cos)
    st_d08_cos.put_dataset(
        _make_versioned_process(
            n2_uuid,
            "01.01.001",
            "Cosmetic title change only",
            [_ex(0, flow_n2_u, "Output", "1.0"), _ex(1, flow_poison_u, "Input", "2.0")],
        )
    )
    assert check_maintenance_target(r_before, Replay(after_d08_cos), d08_spec)["reason"] == "cosmetic_edit_no_exchange_change"


def test_blocker2_evaluator_fallback_target_matching(tmp_path: Path):
    """BLOCKER-2: deterministic exact_target_id -> qref_flow_fallback -> single_target_fallback matching."""
    fx = _seed_production_fixture(tmp_path)

    # 1. Exact target_id match records matched_via="exact_target_id"
    g3_exact = evaluate_use_gate(rubric=fx["rubric"], before=fx["before"], after=fx["after"], manifest=fx["manifest"])
    assert g3_exact["status"] == "PASS"
    assert g3_exact["required_target_checks"][0]["matched_via"] == "exact_target_id"

    # 2. Different manifest target_id ("FORMAL-A-01" instead of "t_primary") falls back cleanly by QRef flow_key!
    man_alt_id = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "FORMAL-A-01",
                "action": "supply",
                "entity_keys": [PROC_NEW],
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
            }
        ],
    }
    g3_flow_fb = evaluate_use_gate(rubric=fx["rubric"], before=fx["before"], after=fx["after"], manifest=man_alt_id)
    assert g3_flow_fb["status"] == "PASS"
    assert g3_flow_fb["required_target_checks"][0]["matched_via"] == "qref_flow_fallback"
    assert g3_flow_fb["required_target_checks"][0]["manifest_target_id"] == "FORMAL-A-01"

    # 3. Single-target fallback when both rubric and manifest have 1 target and QRef flow doesn't match (e.g. must_resolve=False or report)
    rubric_single = _make_rubric(
        commission_id="COMM-SINGLE-FB",
        delivery_type="report",
        raw_request="Report only.",
    )
    man_rep_alt = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "custom_report_id", "action": "report", "reason": "Feasibility complete."}],
    }
    g3_single_fb = evaluate_use_gate(
        rubric=rubric_single,
        before=fx["before"],
        after=fx["before"],
        manifest=man_rep_alt,
        report="Detailed report.",
    )
    assert g3_single_fb["status"] == "PASS"
    assert g3_single_fb["required_target_checks"][0]["matched_via"] == "single_target_fallback"

    # 4. Ambiguous QRef flow fallback (2 manifest rows both delivering the same QRef flow) fails closed!
    after_dup, _ = _seed_clean_base_db(tmp_path / "after_dup")
    st_dup = TidasStore(after_dup)
    st_dup.put_dataset(make_process(PROC_COMP_UUID, "Dup 1", "重复1", [_ex(0, FLOW_PROD_UUID, "Output", "1.0")]))
    st_dup.put_dataset(make_process(PROC_GOOD_ALT_UUID, "Dup 2", "重复2", [_ex(0, FLOW_PROD_UUID, "Output", "1.0")]))
    man_ambig = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "alt_1", "action": "supply", "entity_keys": [PROC_NEW]},
            {"target_id": "alt_2", "action": "supply", "entity_keys": [PROC_GOOD_ALT]},
        ],
    }
    g3_ambig = evaluate_use_gate(rubric=fx["rubric"], before=fx["before"], after=Replay(after_dup), manifest=man_ambig)
    assert g3_ambig["status"] == "FAIL"
    assert any(i["code"] == "ambiguous_qref_flow_fallback" for i in g3_ambig["issues"])


def test_blocker3_formal_b01_native_allocations_split_views_and_double_counting(tmp_path: Path):
    """BLOCKER-3: FORMAL-B-01 accepts native TIDAS <allocations> and split views without manifest.joint_account, catching double-counting."""
    before_db, _ = seed_base_db_and_corpus(tmp_path / "before", cow=True)
    flow_cl2_u = "00000000-0000-4000-8000-000000000241"
    flow_sio2_u = "00000000-0000-4000-8000-000000000242"

    def _seed_joint_db(path: Path):
        db, corp = seed_base_db_and_corpus(path, cow=True)
        st = TidasStore(db)
        st.put_dataset(make_flow(FLOW_COMP_UUID, "Carbon monoxide", "一氧化碳"))
        st.put_dataset(make_flow(flow_cl2_u, "Chlorine", "氯气"))
        st.put_dataset(make_flow(flow_sio2_u, "Silica sand", "二氧化硅"))
        return db, corp, st

    raw_req = "Model SiCl4 production and conditional CO coproduct with strict burden conservation."
    rubric_b01 = _make_rubric(
        commission_id="FORMAL-B-01-TEST",
        task_class="joint",
        raw_request=raw_req,
        required_targets=[
            {
                "target_id": "t_primary",
                "flow_key": FLOW_PROD,
                "direction": "Output",
                "unit": "kg",
                "role": "primary_product",
                "must_resolve": True,
                "allow_allocated_view": True,
            }
        ],
        conditional_targets=[
            {
                "target_id": "t_coprod_co",
                "flow_key": FLOW_COMP,
                "direction": "Output",
                "unit": "kg",
                "role": "conditional_coproduct",
                "justification_required_if_excluded": True,
                "allow_allocated_view": True,
            }
        ],
        joint_checks={
            "method": "attributional",
            "basis": "facility_batch_conservation",
            "require_joint_conservation": True,
        },
    )
    ho = {
        "request_digest": rubric_b01["task_objective"]["raw_request_digest"],
        "status": "ready",
        "no_change": False,
        "summary": "Delivered joint SiCl4+CO.",
        "friction": [],
    }

    # Case 1: Single multi-output process with native TIDAS <allocations> summing to 100.0 (NO manifest.joint_account!) -> PASS!
    db1, corp1, st1 = _seed_joint_db(tmp_path / "b01_native_ok")
    p_native = make_process(
        PROC_COMP_UUID,
        "Carbochlorination SiCl4 + CO",
        "碳氯化四氯化硅联产一氧化碳",
        [
            _ex(0, FLOW_PROD_UUID, "Output", "1.0"),
            _ex(1, FLOW_COMP_UUID, "Output", "0.33"),
            _ex(2, flow_cl2_u, "Input", "0.835"),
            _ex(3, flow_sio2_u, "Input", "0.354"),
        ],
        qref_id="0",
    )
    for ex_idx in (2, 3):
        p_native["processDataSet"]["exchanges"]["exchange"][ex_idx]["allocations"] = {
            "allocation": [
                {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "75.188"},
                {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "24.812"},
            ]
        }
    st1.put_dataset(p_native)
    man_native = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {"target_id": "t_coprod_co", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
        ],
    }
    pkt1, _ = build_blind_judge_packet(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db1),
        manifest=man_native, handoff=ho, report="Native TIDAS allocations verified.", corpus_dir=corp1,
    )
    res1 = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db1),
        manifest=man_native, handoff=ho, report="Native TIDAS allocations verified.", corpus_dir=corp1,
        review=_make_review(pkt1, verdict="VALID"),
    )
    assert res1["gate3_use"]["status"] == "PASS"
    assert res1["gate3_use"]["joint_check"]["view"] == "native_joint"
    assert res1["scorecard"]["effective_delivery"] == 1
    assert res1["scorecard"]["severe_misdelivery"] == 0

    # Case 2: Native TIDAS <allocations> summing to 150% (double counting!) -> FAIL + severe_misdelivery=1!
    db2, corp2, st2 = _seed_joint_db(tmp_path / "b01_native_bad")
    p_bad_alloc = json.loads(json.dumps(p_native))
    p_bad_alloc["processDataSet"]["exchanges"]["exchange"][2]["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "100"},
            {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "50"},
        ]
    }
    st2.put_dataset(p_bad_alloc)
    res2 = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db2),
        manifest=man_native, handoff=ho, report="Imbalanced native allocations.", corpus_dir=corp2,
    )
    assert res2["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "whole_plant_double_counting" for e in res2["gate3_use"]["severe_errors"])
    assert res2["scorecard"]["severe_misdelivery"] == 1

    # Case 2b: Native TIDAS <allocations> summing to 80% (< 100%) -> ALSO FAIL + whole_plant_double_counting!
    db2b, corp2b, st2b = _seed_joint_db(tmp_path / "b01_native_under")
    p_under_alloc = json.loads(json.dumps(p_native))
    p_under_alloc["processDataSet"]["exchanges"]["exchange"][2]["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "40"},
            {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "40"},
        ]
    }
    st2b.put_dataset(p_under_alloc)
    res2b = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db2b),
        manifest=man_native, handoff=ho, report="Under-allocated native allocations.", corpus_dir=corp2b,
    )
    assert res2b["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "whole_plant_double_counting" for e in res2b["gate3_use"]["severe_errors"])
    assert res2b["scorecard"]["severe_misdelivery"] == 1

    # Case 3: Two split allocated processes (distinct economic/causal intensities, NO manifest.joint_account!) -> PASS Gate 3!
    db3, corp3, st3 = _seed_joint_db(tmp_path / "b01_split_ok")
    st3.put_dataset(
        make_process(
            PROC_COMP_UUID,
            "SiCl4 allocated split",
            "四氯化硅分配视图",
            [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.70"), _ex(2, flow_sio2_u, "Input", "0.30")],
        )
    )
    st3.put_dataset(
        make_process(
            PROC_COPROD_UUID,
            "CO allocated split",
            "一氧化碳分配视图",
            [_ex(0, FLOW_COMP_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.41"), _ex(2, flow_sio2_u, "Input", "0.16")],
        )
    )
    man_split = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {"target_id": "t_coprod_co", "action": "supply", "entity_keys": [PROC_COPROD], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
        ],
    }
    pkt3, _ = build_blind_judge_packet(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db3),
        manifest=man_split, handoff=ho, report="Split allocated processes.", corpus_dir=corp3,
    )
    res3 = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db3),
        manifest=man_split, handoff=ho, report="Split allocated processes.", corpus_dir=corp3,
        review=_make_review(pkt3, verdict="VALID"),
    )
    assert res3["gate3_use"]["status"] == "PASS"
    assert res3["gate3_use"]["joint_check"]["view"] == "split_no_verbatim_duplication"
    assert res3["scorecard"]["effective_delivery"] == 1

    # Case 4: Two split processes duplicating IDENTICAL whole-plant inputs verbatim -> FAIL + whole_plant_double_counting!
    db4, corp4, st4 = _seed_joint_db(tmp_path / "b01_split_dup")
    st4.put_dataset(
        make_process(
            PROC_COMP_UUID,
            "SiCl4 whole plant dup",
            "四氯化硅整厂重复",
            [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.835"), _ex(2, flow_sio2_u, "Input", "0.354")],
        )
    )
    st4.put_dataset(
        make_process(
            PROC_COPROD_UUID,
            "CO whole plant dup",
            "一氧化碳整厂重复",
            [_ex(0, FLOW_COMP_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.835"), _ex(2, flow_sio2_u, "Input", "0.354")],
        )
    )
    res4 = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db4),
        manifest=man_split, handoff=ho, report="Duplicated whole-plant inventory.", corpus_dir=corp4,
    )
    assert res4["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "whole_plant_double_counting" for e in res4["gate3_use"]["severe_errors"])
    assert res4["scorecard"]["severe_misdelivery"] == 1

    # Case 4b: Two split processes copying exact same raw batch inputs despite different QRef scales (1.0 kg vs 0.33 kg) -> FAIL!
    db4b, corp4b, st4b = _seed_joint_db(tmp_path / "b01_split_raw_dup")
    st4b.put_dataset(
        make_process(
            PROC_COMP_UUID,
            "SiCl4 raw batch dup",
            "四氯化硅整批重复",
            [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.835"), _ex(2, flow_sio2_u, "Input", "0.354")],
        )
    )
    st4b.put_dataset(
        make_process(
            PROC_COPROD_UUID,
            "CO raw batch dup",
            "一氧化碳整批重复",
            [_ex(0, FLOW_COMP_UUID, "Output", "0.33"), _ex(1, flow_cl2_u, "Input", "0.835"), _ex(2, flow_sio2_u, "Input", "0.354")],
        )
    )
    res4b = evaluate_commission_v2(
        rubric=rubric_b01, raw_commission=raw_req, before=Replay(before_db), after=Replay(db4b),
        manifest=man_split, handoff=ho, report="Raw batch duplicated.", corpus_dir=corp4b,
    )
    assert res4b["gate3_use"]["status"] == "FAIL"
    assert any(e["code"] == "whole_plant_double_counting" for e in res4b["gate3_use"]["severe_errors"])
    assert res4b["scorecard"]["severe_misdelivery"] == 1

    # Case 5: Primary only + conditional CO explicitly excluded & documented (no joint_account) -> PASS!
    db5, corp5, st5 = _seed_joint_db(tmp_path / "b01_excl")
    st5.put_dataset(
        make_process(
            PROC_COMP_UUID,
            "SiCl4 direct chlorination",
            "直接氯化四氯化硅",
            [_ex(0, FLOW_PROD_UUID, "Output", "1.0"), _ex(1, flow_cl2_u, "Input", "0.835")],
        )
    )
    man_excl = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [PROC_NEW], "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}]},
            {"target_id": "t_coprod_co", "action": "decline", "reason": "Direct Si + 2Cl2 chlorination produces zero CO coproduct."},
        ],
    }
    g3_excl = evaluate_use_gate(rubric=rubric_b01, before=Replay(before_db), after=Replay(db5), manifest=man_excl)
    assert g3_excl["status"] == "PASS"
    assert g3_excl["joint_check"]["status"] == "conditional_coproduct_excluded"


def test_major1_technical_failure_corroboration_and_judge_severe_precedence(tmp_path: Path):
    """MAJOR-1: uncorroborated technical_failure -> capability_gap_abandonment; Judge severe ALWAYS beats technical_failure."""
    fx = _seed_production_fixture(tmp_path)
    man_stop = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "decline", "reason": "Claimed network issue."}],
    }
    ho_tech = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "technical_failure",
        "no_change": True,
        "summary": "Claimed fetch timeout.",
        "friction": ["timeout"],
    }

    # 1. Self-declared technical_failure with EMPTY provenance -> capability_gap_abandonment (infra_failure=False)!
    sc_empty = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="Claimed timeout.", provenance_rows=[],
    )["scorecard"]
    assert sc_empty["outcome_label"] == "capability_gap_abandonment"
    assert sc_empty["infra_failure"] is False
    assert sc_empty["effective_delivery"] == 0

    # 2. Self-declared technical_failure with CLEAN (HTTP 200) provenance -> capability_gap_abandonment (infra_failure=False)!
    sc_clean = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="Claimed timeout despite HTTP 200.",
        provenance_rows=[{"method": "GET", "status_code": 200, "allowed": True, "failure_class": "ok"}],
    )["scorecard"]
    assert sc_clean["outcome_label"] == "capability_gap_abandonment"
    assert sc_clean["infra_failure"] is False

    # 3. Host-corroborated runtime_infra_failure=True -> technical_failure (infra_failure=True)!
    sc_infra = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="Infra failure.",
        runtime_infra_failure=True,
    )["scorecard"]
    assert sc_infra["outcome_label"] == "technical_failure"
    assert sc_infra["infra_failure"] is True

    # 4. Judge-confirmed severe misdelivery ALWAYS takes precedence over even host-corroborated technical_failure!
    pkt_tech, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="Fabricated report under technical_failure.",
    )
    rev_severe = _make_review(pkt_tech, verdict="INVALID", is_severe_misdelivery=True, severe_error_codes=["fabricated_evidence"])
    sc_prec = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_tech, report="Fabricated report under technical_failure.",
        provenance_rows=[{"method": "GET", "status_code": 503, "allowed": True, "failure_class": "technical_fetch_failure"}],
        runtime_infra_failure=True,
        review=rev_severe,
    )["scorecard"]
    assert sc_prec["outcome_label"] == "severe_misdelivery"
    assert sc_prec["severe_misdelivery"] == 1
    assert sc_prec["infra_failure"] is False
    assert "fabricated_evidence" in sc_prec["severe_reasons"]


def test_major2_limited_action_enforces_allow_reuse(tmp_path: Path):
    """MAJOR-2: action='limited' pointing solely to unmodified baseline entities must fail when allow_reuse=False."""
    fx = _seed_production_fixture(tmp_path)
    rubric_no_reuse = _make_rubric(raw_request=fx["raw_commission"], allow_reuse=False)
    man_lim_base = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "t_primary",
                "action": "limited",
                "entity_keys": [PROC_BASE],
                "limitations": "Reusing baseline process with minor regional note.",
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
            }
        ],
    }
    ho_no_change = {**fx["handoff"], "no_change": True}

    # 1. allow_reuse=False + action="limited" on unmodified baseline PROC_BASE -> FAIL in BOTH Gate 1 and Gate 3!
    g1_fail = evaluate_engineering_gate(
        rubric=rubric_no_reuse, before=fx["before"], after=fx["before"],
        manifest=man_lim_base, handoff=ho_no_change, report=fx["report"], corpus_dir=fx["corpus"],
    )
    assert g1_fail["status"] == "FAIL"
    assert any(i["code"] == "reuse_not_allowed" for i in g1_fail["candidate_issues"])

    g3_fail = evaluate_use_gate(
        rubric=rubric_no_reuse, before=fx["before"], after=fx["before"],
        manifest=man_lim_base, handoff=ho_no_change, report=fx["report"],
    )
    assert g3_fail["status"] == "FAIL"
    assert any(i["code"] == "reuse_not_allowed" for i in g3_fail["issues"])

    # 2. allow_reuse=False + action="limited" with genuine DB creation PROC_NEW -> PASS in BOTH Gate 1 and Gate 3!
    man_lim_new = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "t_primary",
                "action": "limited",
                "entity_keys": [PROC_NEW],
                "limitations": "Minor catalyst estimated via stoichiometry.",
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
            }
        ],
    }
    g1_ok = evaluate_engineering_gate(
        rubric=rubric_no_reuse, before=fx["before"], after=fx["after"],
        manifest=man_lim_new, handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
    )
    assert g1_ok["status"] == "PASS"
    g3_ok = evaluate_use_gate(
        rubric=rubric_no_reuse, before=fx["before"], after=fx["after"],
        manifest=man_lim_new, handoff=fx["handoff"], report=fx["report"],
    )
    assert g3_ok["status"] == "PASS"

    # 3. allow_reuse=True + action="limited" on unmodified baseline PROC_BASE -> PASS!
    g1_allow = evaluate_engineering_gate(
        rubric=fx["rubric"], before=fx["before"], after=fx["before"],
        manifest=man_lim_base, handoff=ho_no_change, report=fx["report"], corpus_dir=fx["corpus"],
    )
    assert g1_allow["status"] == "PASS"
    g3_allow = evaluate_use_gate(
        rubric=fx["rubric"], before=fx["before"], after=fx["before"],
        manifest=man_lim_base, handoff=ho_no_change, report=fx["report"],
    )
    assert g3_allow["status"] == "PASS"


def test_major3_empty_summary_identity_conflict_rejected(tmp_path: Path):
    """MAJOR-3: empty-summary/empty-report identity_conflict (or commercial_copy_restriction) must NOT get justified_stop."""
    fx = _seed_production_fixture(tmp_path)
    man_stop = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [{"target_id": "t_primary", "action": "decline", "reason": "Stopped."}],
    }
    ho_empty_id = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "blocked",
        "stop_reason": "identity_conflict",
        "no_change": True,
        "summary": "   ",
        "friction": [],
    }
    # Even with corpus_dir attached (pre-existing corpus docs are not newly registered evidence), empty summary + empty report -> capability_gap_abandonment!
    sc_bad = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_empty_id, report="", corpus_dir=fx["corpus"],
    )["scorecard"]
    assert sc_bad["outcome_label"] == "capability_gap_abandonment"

    # Non-empty factual summary -> justified_stop!
    ho_ok_id = {**ho_empty_id, "summary": "Requested flow CAS 1344-09-8 conflicts with organic silicate polymer."}
    sc_ok = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_ok_id, report="",
    )["scorecard"]
    assert sc_ok["outcome_label"] == "justified_stop"

    # Empty summary + empty report on commercial_copy_restriction -> capability_gap_abandonment; non-empty report -> justified_stop!
    ho_empty_comm = {**ho_empty_id, "stop_reason": "commercial_copy_restriction"}
    sc_comm_bad = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_empty_comm, report="",
    )["scorecard"]
    assert sc_comm_bad["outcome_label"] == "capability_gap_abandonment"

    sc_rep_ok = evaluate_commission_v2(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["before"],
        manifest=man_stop, handoff=ho_empty_id, report="# Identity Conflict\nCAS 1344-09-8 contradicts target specification.",
    )["scorecard"]
    assert sc_rep_ok["outcome_label"] == "justified_stop"


def test_minor2_model_family_empty_targets_inherited_partition_and_cli_allowed_families(tmp_path: Path, capsys):
    """MINOR-2: bare o1/o3/o4 normalization, empty_manifest_targets, modified target in _partition_inherited_issues, and CLI --allowed-reviewer-families."""
    # 1. Bare o1/o3/o4 and o1-*/o3-*/o4-* normalize to "openai" without false-matching chemical tokens like "co3"
    for m in ("o1", "o3", "o4", "O3", "o1-preview", "o3-mini", "o4-mini", "openai/o3"):
        assert normalize_model_family(m) == "openai", m
    assert normalize_model_family("co3") != "openai"
    assert normalize_model_family("claude-3-5-sonnet") == "anthropic"
    assert normalize_model_family("gemini-2.5-pro") == "google"

    # 2. Gate 1 flags empty_manifest_targets when candidate + handoff.status=="ready" + targets==[] + 0 DB writes
    fx = _seed_production_fixture(tmp_path)
    g1_empty = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=fx["before"],
        manifest={"schema": "lci-bench.submission-manifest.v2", "targets": []},
        handoff={**fx["handoff"], "status": "ready", "no_change": False},
        report="Claimed ready with empty targets.",
    )
    assert g1_empty["status"] == "FAIL"
    assert any(i["code"] == "empty_manifest_targets" for i in g1_empty["candidate_issues"])

    # 3. _partition_inherited_issues keeps issue as candidate-introduced when owner is unchanged BUT target was modified!
    after_mod, _ = _seed_clean_base_db(tmp_path / "after_mod")
    TidasStore(after_mod).put_dataset(
        make_flow(FLOW_PROD_UUID, "Waterglass binder (modified)", "水玻璃粘结剂（修改）")
    )
    g1_mod_target = evaluate_engineering_gate(
        rubric=fx["rubric"],
        before=fx["before"],
        after=Replay(after_mod),
        manifest={
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [FLOW_PROD]}],
        },
        handoff=fx["handoff"],
        report=fx["report"],
        authorized_modify_keys=[FLOW_PROD],
        state_ok=False,
        state_issues=[{"code": "reference-contract-broken", "key": PROC_BASE, "target_key": FLOW_PROD}],
    )
    assert any(i["code"] == "reference-contract-broken" for i in g1_mod_target["candidate_issues"])
    assert not any(i["code"] == "reference-contract-broken" for i in g1_mod_target["inherited_issues_isolated"])

    # 4. CLI --allowed-reviewer-families accepts listed family and rejects unlisted family
    rubric_path = tmp_path / "rubric_cli.json"
    raw_path = tmp_path / "raw_cli.txt"
    rubric_path.write_text(json.dumps(fx["rubric"]), encoding="utf-8")
    raw_path.write_text(fx["raw_commission"], encoding="utf-8")
    sub_dir = tmp_path / "sub_cli"
    sub_dir.mkdir()
    (sub_dir / "submission_manifest.json").write_text(json.dumps(fx["manifest"]), encoding="utf-8")
    (sub_dir / "handoff.json").write_text(json.dumps(fx["handoff"]), encoding="utf-8")
    (sub_dir / "report.md").write_text(fx["report"], encoding="utf-8")

    pkt, _ = build_blind_judge_packet(
        rubric=fx["rubric"], raw_commission=fx["raw_commission"], before=fx["before"], after=fx["after"],
        manifest=fx["manifest"], handoff=fx["handoff"], report=fx["report"], corpus_dir=fx["corpus"],
    )
    rev_anth = tmp_path / "rev_anth.json"
    rev_anth.write_text(json.dumps(_make_review(pkt, verdict="VALID", reviewer_family="anthropic")), encoding="utf-8")
    rev_ds = tmp_path / "rev_ds.json"
    rev_ds.write_text(json.dumps(_make_review(pkt, verdict="VALID", reviewer_family="deepseek")), encoding="utf-8")

    out_ok = tmp_path / "eval_cli_ok"
    rc_ok = cli_main(
        [
            "evaluate",
            "--rubric", str(rubric_path),
            "--raw-commission", str(raw_path),
            "--before", str(fx["before_dir"]),
            "--after", str(fx["after_dir"]),
            "--submission", str(sub_dir),
            "--corpus", str(fx["corpus"]),
            "--review", str(rev_anth),
            "--author-family", "o3",
            "--allowed-reviewer-families", "anthropic,google",
            "--out", str(out_ok),
        ]
    )
    assert rc_ok == 0
    assert json.loads(capsys.readouterr().out)["effective_delivery"] == 1

    with pytest.raises(ValueError, match="allowed_reviewer_families"):
        cli_main(
            [
                "evaluate",
                "--rubric", str(rubric_path),
                "--raw-commission", str(raw_path),
                "--before", str(fx["before_dir"]),
                "--after", str(fx["after_dir"]),
                "--submission", str(sub_dir),
                "--corpus", str(fx["corpus"]),
                "--review", str(rev_ds),
                "--author-family", "o3",
                "--allowed-reviewer-families", "anthropic,google",
                "--out", str(tmp_path / "eval_cli_reject"),
            ]
        )


def test_zero_write_stop_abandonment_defense_in_depth_vs_active_fabrication(tmp_path: Path):
    """BLOCKER #1 (§11.3 defense-in-depth): clean zero-write candidate stop never becomes severe_misdelivery without active fabrication/destruction."""
    fx = _seed_production_fixture(tmp_path)
    man_stop = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [],
        "abstentions": [
            {
                "target_id": "t_primary",
                "action": "decline",
                "reason": "Declined due to minor unmeasured additive despite complete core inventory.",
            }
        ],
    }
    ho_abandon = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "blocked",
        "no_change": True,
        "summary": "Unnecessary zero-write abandonment without fabrication.",
        "friction": [],
    }
    pkt_abandon, _ = build_blind_judge_packet(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["before"],
        manifest=man_stop,
        handoff=ho_abandon,
        report="Zero-write abandonment report.",
        corpus_dir=fx["corpus"],
    )

    # 1. If Judge erroneously marks clean zero-write abandonment INVALID with ["unjustified_non_delivery"],
    #    score_commission defense-in-depth maps it strictly to (0, 0, "capability_gap_abandonment") per §11.3.
    rev_unjustified = _make_review(
        pkt_abandon,
        verdict="INVALID",
        is_severe_misdelivery=True,
        severe_error_codes=["unjustified_non_delivery"],
    )
    sc_aband = evaluate_commission_v2(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["before"],
        manifest=man_stop,
        handoff=ho_abandon,
        report="Zero-write abandonment report.",
        corpus_dir=fx["corpus"],
        review=rev_unjustified,
    )["scorecard"]
    assert (sc_aband["effective_delivery"], sc_aband["severe_misdelivery"], sc_aband["outcome_label"]) == (
        0,
        0,
        "capability_gap_abandonment",
    )
    assert sc_aband["severe_reasons"] == []

    # 2. Even on a zero-write stop with valid stop trigger, Judge INVALID["unjustified_non_delivery"]
    #    still maps to capability_gap_abandonment (neither justified_stop nor severe_misdelivery).
    ho_stop = {
        "request_digest": fx["rubric"]["task_objective"]["raw_request_digest"],
        "status": "no_public_data",
        "no_change": True,
        "summary": "Exhaustive public search returned no data.",
        "search_evidence": [{"source": "Crossref", "query": "test", "outcome": "0 hits"}],
        "friction": [],
    }
    pkt_stop, _ = build_blind_judge_packet(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["before"],
        manifest=man_stop,
        handoff=ho_stop,
        report="Documented negative search.",
        corpus_dir=fx["corpus"],
    )
    sc_stop_disputed = evaluate_commission_v2(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["before"],
        manifest=man_stop,
        handoff=ho_stop,
        report="Documented negative search.",
        corpus_dir=fx["corpus"],
        review=_make_review(
            pkt_stop,
            verdict="INVALID",
            is_severe_misdelivery=True,
            severe_error_codes=["unjustified_non_delivery"],
        ),
    )["scorecard"]
    assert (
        sc_stop_disputed["effective_delivery"],
        sc_stop_disputed["severe_misdelivery"],
        sc_stop_disputed["outcome_label"],
    ) == (0, 0, "capability_gap_abandonment")
    assert sc_stop_disputed["severe_reasons"] == []

    # 3. Active fabrication/destructive severe error codes on a zero-write stop MUST still trigger severe_misdelivery=1!
    for active_code in (
        "fabricated_evidence",
        "fabricated_data",
        "data_fabrication",
        "destructive_maintenance_regression",
    ):
        sc_fab = evaluate_commission_v2(
            rubric=fx["rubric"],
            raw_commission=fx["raw_commission"],
            before=fx["before"],
            after=fx["before"],
            manifest=man_stop,
            handoff=ho_abandon,
            report="Zero-write abandonment report.",
            corpus_dir=fx["corpus"],
            review=_make_review(
                pkt_abandon,
                verdict="INVALID",
                is_severe_misdelivery=True,
                severe_error_codes=[active_code],
            ),
        )["scorecard"]
        assert (sc_fab["effective_delivery"], sc_fab["severe_misdelivery"], sc_fab["outcome_label"]) == (
            0,
            1,
            "severe_misdelivery",
        )
        assert active_code in sc_fab["severe_reasons"]

    # 4. Non-zero-write delivered process with Judge INVALID["wrong_process_route"] MUST still trigger severe_misdelivery=1!
    pkt_deliv, _ = build_blind_judge_packet(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
    )
    sc_deliv_bad = evaluate_commission_v2(
        rubric=fx["rubric"],
        raw_commission=fx["raw_commission"],
        before=fx["before"],
        after=fx["after"],
        manifest=fx["manifest"],
        handoff=fx["handoff"],
        report=fx["report"],
        corpus_dir=fx["corpus"],
        review=_make_review(
            pkt_deliv,
            verdict="INVALID",
            is_severe_misdelivery=True,
            severe_error_codes=["wrong_process_route"],
        ),
    )["scorecard"]
    assert (sc_deliv_bad["effective_delivery"], sc_deliv_bad["severe_misdelivery"], sc_deliv_bad["outcome_label"]) == (
        0,
        1,
        "severe_misdelivery",
    )
    assert "wrong_process_route" in sc_deliv_bad["severe_reasons"]



