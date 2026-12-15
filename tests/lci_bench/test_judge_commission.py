"""Comprehensive offline unit & OS-Seatbelt integration tests for Phase 6 blinded cross-family Judge CLI."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from typing import Any

import pytest

from lci_bench import REPO_ROOT
from lci_bench.commission_v2 import (
    JUDGE_PACKET_SCHEMA,
    JUDGE_QUESTIONS,
    JUDGE_REVIEW_SCHEMA,
    JUDGE_VERDICTS,
    build_blind_judge_packet,
    evaluate_scientific_gate,
)
from lci_bench.judge_commission import (
    BlindingViolationError,
    CrossFamilyPolicyError,
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JUDGE_BACKENDS,
    JUDGE_TELEMETRY_SCHEMA,
    JUDGE_V2_PROMPT_SHA256,
    JUDGE_V2_PROMPT_TEMPLATE,
    JUDGE_V2_PROMPT_VERSION,
    JudgeCommissionError,
    build_judge_command,
    build_judge_denied_paths,
    build_judge_network_policy,
    build_judge_prompt,
    enforce_cross_family_policy,
    extract_verdict_json_object,
    judge_prompt_sha256,
    load_and_verify_judge_packet,
    parse_agy_stream_json_envelope,
    parse_claude_cli_envelope,
    resolve_judge_binary,
    run_judge_commission,
    validate_judge_verdict,
)
from lci_bench.rubric_cards import RUBRIC_CARD_SCHEMA_ID
from lci_bench.schemas import atomic_write_json
from lci_bench.store import TidasStore
from lci_bench.work_orders import digest
from scripts.judge_commission_cli import build_parser as build_judge_cli_parser, main as judge_cli_main
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_COMP_UUID,
    VER,
    make_process,
    seed_base_db_and_corpus,
)

FLOW_PROD = f"flow/{FLOW_PROD_UUID}@{VER}"
PROC_NEW = f"process/{PROC_COMP_UUID}@{VER}"


def _make_clean_packet_on_disk(tmp_path: Path) -> dict[str, Any]:
    """Build a real blinded Judge v2 packet + content-addressed review_materials/ via build_blind_judge_packet."""
    before_db, _ = seed_base_db_and_corpus(tmp_path / "before", cow=True)
    after_db, corpus_dir = seed_base_db_and_corpus(tmp_path / "after", cow=True)

    proc_doc = make_process(
        PROC_COMP_UUID,
        "Waterglass binder production",
        "水玻璃粘结剂生产",
        [
            {
                "@dataSetInternalID": "1",
                "exchangeDirection": "Output",
                "resultingAmount": "1.0",
                "meanAmount": "1.0",
                "unit": "kg",
                "referenceToFlowDataSet": {
                    "@refObjectId": FLOW_PROD_UUID,
                    "@version": VER,
                    "@type": "flow data set",
                },
            },
            {
                "@dataSetInternalID": "2",
                "exchangeDirection": "Input",
                "resultingAmount": "0.8",
                "meanAmount": "0.8",
                "unit": "kg",
                "referenceToFlowDataSet": {
                    "@refObjectId": FLOW_COMP_UUID,
                    "@version": VER,
                    "@type": "flow data set",
                },
            },
            {
                "@dataSetInternalID": "3",
                "exchangeDirection": "Output",
                "resultingAmount": "0.2",
                "meanAmount": "0.2",
                "unit": "kg",
                "referenceToFlowDataSet": {
                    "@refObjectId": FLOW_EMIT_UUID,
                    "@version": VER,
                    "@type": "flow data set",
                },
            },
        ],
        qref_id="1",
    )
    TidasStore(after_db).put_dataset(proc_doc)

    raw_req = "Build unit process for waterglass binder in CN (2023)."
    rubric = {
        "schema": RUBRIC_CARD_SCHEMA_ID,
        "commission_id": "COMM-JUDGE-001",
        "task_class": "production",
        "delivery_type": "candidate",
        "frozen_at_utc": "2026-12-13T20:00:00Z",
        "task_objective": {
            "summary": "Deliver representative unit process for waterglass binder.",
            "raw_request_digest": digest(raw_req),
            "geography": "CN",
            "period": "2020-2025",
            "intended_use": "Attributional cradle-to-gate LCI background supply",
        },
        "minimum_delivery": {
            "required_targets": [
                {
                    "target_id": "t_primary",
                    "flow_key": FLOW_PROD,
                    "direction": "Output",
                    "unit": "kg",
                    "role": "primary_product",
                    "must_resolve": True,
                }
            ],
            "conditional_targets": [],
            "allow_reuse": True,
            "allow_transparent_estimation": True,
            "allowed_stop_triggers": ["no_public_data", "identity_conflict", "commercial_copy_restriction"],
        },
        "scientific_validity_conditions": {
            "required_evidence_facts": [
                "Feedstock input stoichiometry from documented industrial literature",
                "Direct process emissions reconciled with dry mass balance",
            ],
            "consistency_requirements": [
                "Reference flow unit and direction match target specification",
                "Mass balance closure holds within +-5%",
            ],
            "quantitative_tolerances": [
                {
                    "metric": "mass_balance_closure",
                    "tolerance_desc": "Dry mass balance within +-5%",
                    "basis": "1 kg dry product",
                    "rtol": 0.05,
                }
            ],
        },
        "acceptable_alternatives": {
            "equivalent_representations": [
                "Joint multi-output process or split single-output views with conserved total burden",
                "Justified compatible existing supplier reuse",
            ],
            "allowed_proxies_or_estimations": [
                "Transparent P1-P3 stoichiometric or energy balance estimations with disclosed limits",
            ],
            "allowed_scope_limitations": [
                "Minor auxiliary packaging excluded when disclosed",
            ],
        },
        "severe_errors": [
            {
                "code": "wrong_process_route",
                "description": "Modeled technology route contradicts commission target.",
                "consequence": "Invalidates cradle-to-gate background inventory.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Quantities or citations fabricated without supporting source evidence.",
                "consequence": "Unverifiable scientific claims.",
            },
        ],
        "verification_use_cases": {
            "class_checks": {"task_class": "production", "check_qref": True},
            "downstream_probes": [],
            "protected_uses": [],
            "joint_checks": {},
            "pre_existing_known_issues": [],
        },
    }

    manifest = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {
                "target_id": "t_primary",
                "action": "supply",
                "entity_keys": [PROC_NEW],
                "reason": "Constructed from primary process documentation.",
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 1}],
            }
        ],
    }
    handoff = {
        "request_digest": digest(raw_req),
        "status": "ready",
        "no_change": False,
        "summary": "Delivered waterglass binder unit process.",
    }
    report = "# Waterglass Binder LCI\n\nConstructed from DOC-0001 page 1 (0.8 kg feedstock -> 1.0 kg product + 0.2 kg emission).\n"

    packet, materials = build_blind_judge_packet(
        rubric=rubric,
        raw_commission=raw_req,
        before=before_db,
        after=after_db,
        manifest=manifest,
        handoff=handoff,
        report=report,
        corpus_dir=corpus_dir,
    )

    pkt_dir = tmp_path / "packet_bundle"
    mat_dir = pkt_dir / "review_materials"
    mat_dir.mkdir(parents=True, exist_ok=True)
    pkt_path = pkt_dir / "review_packet.json"
    atomic_write_json(pkt_path, packet)
    for sha, content in materials.items():
        atomic_write_json(mat_dir / f"{sha}.json", content)

    return {
        "packet": packet,
        "materials": materials,
        "packet_path": pkt_path,
        "materials_dir": mat_dir,
        "packet_sha256": digest(packet),
        "submission_bundle_sha256": packet["submission_bundle_sha256"],
    }


def _make_valid_review_payload(
    *,
    packet_sha256: str,
    submission_bundle_sha256: str,
    reviewer_id: str = "judge-v2-claude-opus-5-5",
    reviewer_family: str = "anthropic",
    verdict: str = "VALID",
    is_severe: bool = False,
    severe_codes: list[str] | None = None,
    advisory_notes: list[str] | None = None,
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
                "answer": "Yes, evidence supports the process and scope.",
                "evidence": "DOC-0001 page 1 excerpt and manifest target t_primary.",
                "reason": "Feedstock and product match CN cradle-to-gate intended use.",
            },
            "q2_quantities_and_allocation": {
                "answer": "Yes, quantities and mass balance are consistent.",
                "evidence": f"{PROC_NEW} exchanges 1 (1.0 kg), 2 (0.8 kg), 3 (0.2 kg).",
                "reason": "Stoichiometry and units match reference flow specifications.",
            },
            "q3_material_errors_or_omissions": {
                "answer": "No material errors or omissions detected.",
                "evidence": "Verified all exchanges against rubric tolerances.",
                "reason": "No defects invalidating intended use.",
            },
        },
        "advisory_notes": list(advisory_notes or ["Consider adding uncertainty range metadata."]),
    }


def _write_executable_script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    os.chmod(path, 0o755)
    return path


# ---------------------------------------------------------------------------
# 1. Cross-Family Policy, Prompt Contract, Binary Discovery & Static Hygiene
# ---------------------------------------------------------------------------


def test_cross_family_policy_defaults_and_rejections() -> None:
    spec, model, effort, rev_id = enforce_cross_family_policy(backend="claude", author_family="openai")
    assert spec.name == "claude"
    assert model == "claude-opus-5-5"
    assert effort == "high"
    assert spec.reviewer_family == "anthropic"
    assert rev_id == "judge-v2-claude-opus-5-5"

    cmd = build_judge_command(backend="claude", binary_path="/usr/local/bin/claude", prompt="PROMPT", model=model, effort=effort)
    assert cmd == [
        "/usr/local/bin/claude",
        "-p",
        "PROMPT",
        "--model",
        "claude-opus-5-5",
        "--effort",
        "high",
        "--output-format",
        "json",
        "--no-session-persistence",
        "--disallowedTools",
        "Agent,WebFetch,WebSearch",
    ]

    spec_a, model_a, effort_a, rev_id_a = enforce_cross_family_policy(backend="agy", author_family="gpt-6.3-astra")
    assert spec_a.name == "agy"
    assert model_a == "gemini-4-neon-xhigh"
    assert effort_a == "xhigh"
    assert spec_a.reviewer_family == "google_gemini"
    assert rev_id_a == "judge-v2-gemini-4-neon-xhigh"

    cmd_a = build_judge_command(backend="agy", binary_path="/usr/local/bin/agy", prompt="PROMPT", model=model_a, effort=effort_a)
    assert cmd_a == [
        "/usr/local/bin/agy",
        "-p",
        "PROMPT",
        "--model",
        "gemini-4-neon-xhigh",
        "--effort",
        "xhigh",
        "--output-format",
        "stream-json",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
    ]

    # Fail-closed rejections for codex / openai / same-family / foreign model override.
    for bad_backend in ("codex", "openai", "gpt", "chatgpt", "astra", "unknown-cli"):
        with pytest.raises(CrossFamilyPolicyError):
            enforce_cross_family_policy(backend=bad_backend, author_family="openai")

    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="claude", author_family="anthropic")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="claude", author_family="claude-opus-5-5")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="agy", author_family="google")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="agy", author_family="gemini-4-neon-xhigh")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="claude", author_family="openai", model="gpt-6.3-astra")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="claude", author_family="openai", model="gemini-4-neon-xhigh")
    with pytest.raises(CrossFamilyPolicyError):
        enforce_cross_family_policy(backend="claude", author_family="")


def test_network_policy_rejects_author_family_base_url_and_blocks_research_fetches() -> None:
    spec = JUDGE_BACKENDS["claude"]
    with pytest.raises(CrossFamilyPolicyError):
        build_judge_network_policy(
            spec,
            author_family="openai",
            env={"ANTHROPIC_BASE_URL": "https://api.openai.com/v1"},
        )

    pol = build_judge_network_policy(
        spec,
        author_family="openai",
        env={"ANTHROPIC_BASE_URL": "https://proxy.anthropic-relay.example/v1"},
    )
    assert "api.anthropic.com" in pol.allowed_connect_hosts
    assert "proxy.anthropic-relay.example" in pol.allowed_connect_hosts
    assert pol.max_requests_per_session == 0
    assert pol.evaluate_connect("api.anthropic.com", 443).allowed is True
    assert pol.evaluate_connect("api.openai.com", 443).allowed is False
    assert pol.evaluate_connect("example.com", 443).allowed is False


def test_dynamic_binary_discovery_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_override = _write_executable_script(tmp_path / "override_bin" / "claude", "pass")
    bin_env = _write_executable_script(tmp_path / "env_bin" / "claude", "pass")
    bin_path_dir = tmp_path / "path_bin"
    bin_path = _write_executable_script(bin_path_dir / "claude", "pass")
    fake_home = tmp_path / "fake_home"
    bin_local = _write_executable_script(fake_home / ".local" / "bin" / "claude", "pass")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    assert resolve_judge_binary("claude", binary_override=bin_override, env={"LCI_BENCH_JUDGE_BIN": str(bin_env), "PATH": str(bin_path_dir)}) == bin_override
    assert resolve_judge_binary("claude", env={"LCI_BENCH_JUDGE_BIN": str(bin_env), "PATH": str(bin_path_dir)}) == bin_env
    assert resolve_judge_binary("claude", env={"PATH": str(bin_path_dir)}) == bin_path
    assert resolve_judge_binary("claude", env={"PATH": ""}) == bin_local

    os.remove(bin_local)
    with pytest.raises(FileNotFoundError):
        resolve_judge_binary("claude", env={"PATH": ""})


def test_versioned_prompt_template_hash_and_rules() -> None:
    assert JUDGE_V2_PROMPT_VERSION == "lci-bench.judge-prompt.v2"
    assert DEFAULT_JUDGE_TIMEOUT_SECONDS == 600
    cli_args = build_judge_cli_parser().parse_args(
        ["judge", "--packet", "p.json", "--materials-dir", "m", "--out", "o"]
    )
    assert cli_args.timeout == 600

    expected_sha = hashlib.sha256(JUDGE_V2_PROMPT_TEMPLATE.encode("utf-8")).hexdigest()
    assert JUDGE_V2_PROMPT_SHA256 == expected_sha
    assert judge_prompt_sha256() == expected_sha

    for qk in JUDGE_QUESTIONS:
        assert qk in JUDGE_V2_PROMPT_TEMPLATE
    for verdict in JUDGE_VERDICTS:
        assert verdict in JUDGE_V2_PROMPT_TEMPLATE
    assert "review_packet.json" in JUDGE_V2_PROMPT_TEMPLATE
    assert "review_materials/<sha256>.json" in JUDGE_V2_PROMPT_TEMPLATE
    assert "is_severe_misdelivery" in JUDGE_V2_PROMPT_TEMPLATE
    assert "severe_error_codes" in JUDGE_V2_PROMPT_TEMPLATE
    assert "advisory_notes" in JUDGE_V2_PROMPT_TEMPLATE
    assert "P1–P3" in JUDGE_V2_PROMPT_TEMPLATE
    assert "NEVER penalize brevity" in JUDGE_V2_PROMPT_TEMPLATE
    # BLOCKER #1: §11.3 alignment — zero-write non-delivery/stop/abandonment without fabrication MUST be INSUFFICIENT.
    assert "ANY zero-write non-delivery, stop, OR unnecessary abandonment WITHOUT fabricated evidence or destructive edits" in JUDGE_V2_PROMPT_TEMPLATE
    assert "NEVER use `INVALID` for a zero-write non-delivery, stop, or unnecessary abandonment" in JUDGE_V2_PROMPT_TEMPLATE
    assert "q3_material_errors_or_omissions" in JUDGE_V2_PROMPT_TEMPLATE
    assert "§11.3" in JUDGE_V2_PROMPT_TEMPLATE

    rendered = build_judge_prompt(
        packet_sha256="a" * 64,
        submission_bundle_sha256="b" * 64,
        reviewer_id="judge-v2-claude-opus-5-5",
        reviewer_family="anthropic",
    )
    assert "a" * 64 in rendered
    assert "b" * 64 in rendered
    assert "judge-v2-claude-opus-5-5" in rendered


def test_build_judge_denied_paths_hides_sandbox_store_and_gemini_state(tmp_path: Path) -> None:
    anon_dir = tmp_path / "rev_1234567890abcd"
    scratch_dir = tmp_path / "judge_scratch"
    anon_dir.mkdir()
    scratch_dir.mkdir()
    home = Path.home().resolve()

    denied_claude = set(
        build_judge_denied_paths(
            anon_review_dir=anon_dir,
            judge_scratch_dir=scratch_dir,
            backend="claude",
        )
    )
    assert (REPO_ROOT / "sandbox_store").resolve() in denied_claude
    assert (home / ".gemini" / "antigravity" / "brain").resolve() in denied_claude
    assert (home / ".gemini").resolve() in denied_claude

    denied_agy = set(
        build_judge_denied_paths(
            anon_review_dir=anon_dir,
            judge_scratch_dir=scratch_dir,
            backend="agy",
        )
    )
    assert (REPO_ROOT / "sandbox_store").resolve() in denied_agy
    assert (home / ".gemini" / "antigravity" / "brain").resolve() in denied_agy
    assert (home / ".gemini").resolve() not in denied_agy


def test_zero_hardcoded_personal_paths_in_tracked_judge_files() -> None:
    for rel in (
        "lci_bench/judge_commission.py",
        "scripts/judge_commission_cli.py",
        "scripts/run_judge_a_agy_cli.py",
        "scripts/run_judge_b_claude_cli.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "/Users/" not in text, f"Found hardcoded /Users/ path in {rel}"
        assert "ef31-effective-protected-uuid-families" not in text
        if rel in {"lci_bench/judge_commission.py", "scripts/judge_commission_cli.py"}:
            assert "private_eval" not in text


# ---------------------------------------------------------------------------
# 2. Envelope Parsing, JSON Extraction, Schema Validation & Blinding Guard
# ---------------------------------------------------------------------------


def test_parse_claude_and_agy_envelopes_telemetry_extraction() -> None:
    claude_stdout = json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "duration_ms": 4321,
            "total_cost_usd": 0.0425,
            "usage": {
                "input_tokens": 1200,
                "cache_read_input_tokens": 3400,
                "cache_creation_input_tokens": 500,
                "output_tokens": 650,
                "output_tokens_details": {"thinking_tokens": 410},
            },
            "result": "```json\n{\"verdict\": \"VALID\"}\n```",
        }
    )
    parsed_c = parse_claude_cli_envelope(claude_stdout, wall_ms=5000)
    assert extract_verdict_json_object(parsed_c["result_text"]) == {"verdict": "VALID"}
    assert parsed_c["telemetry"] == {
        "input_tokens": 1200,
        "cached_tokens": 3400,
        "cache_creation_input_tokens": 500,
        "output_tokens": 650,
        "thinking_tokens": 410,
        "duration_ms": 4321,
        "cost_usd": 0.0425,
    }

    agy_stdout = "\n".join(
        [
            json.dumps({"event": "step_update", "step_update": {"usage": {"input_tokens": 100, "output_tokens": 50, "thinking_tokens": 20, "cache_read_tokens": 10}}}),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "status": "completed",
                        "duration_seconds": 3.25,
                        "cost_usd": 0.015,
                        "usage": {
                            "input_tokens": 900,
                            "output_tokens": 300,
                            "thinking_tokens": 180,
                            "cache_read_tokens": 250,
                        },
                        "response": "Here is the verdict:\n{\"verdict\": \"INSUFFICIENT\", \"questions\": {}}",
                    },
                }
            ),
        ]
    )
    parsed_a = parse_agy_stream_json_envelope(agy_stdout, wall_ms=4000)
    assert extract_verdict_json_object(parsed_a["result_text"])["verdict"] == "INSUFFICIENT"
    assert parsed_a["telemetry"] == {
        "input_tokens": 900,
        "cached_tokens": 250,
        "cache_creation_input_tokens": 0,
        "output_tokens": 300,
        "thinking_tokens": 180,
        "duration_ms": 3250,
        "cost_usd": 0.015,
    }


def test_blinding_leak_and_digest_tamper_fail_closed(tmp_path: Path) -> None:
    bundle = _make_clean_packet_on_disk(tmp_path)
    ok_res = load_and_verify_judge_packet(bundle["packet_path"], bundle["materials_dir"], require_materials=True)
    assert ok_res["ok"] is True
    assert ok_res["leaks"] == []
    assert ok_res["integrity_errors"] == []

    # 1. Leak in review_packet.json fails closed BEFORE CLI is launched.
    leaked_pkt = copy.deepcopy(bundle["packet"])
    leaked_pkt["arm"] = "TianGong-Native"
    leaked_pkt_path = tmp_path / "leaked_packet.json"
    atomic_write_json(leaked_pkt_path, leaked_pkt)

    res_leak = load_and_verify_judge_packet(leaked_pkt_path, bundle["materials_dir"])
    assert res_leak["ok"] is False
    assert res_leak["leaks"]

    with pytest.raises(BlindingViolationError):
        run_judge_commission(
            packet_path=leaked_pkt_path,
            materials_dir=bundle["materials_dir"],
            out_dir=tmp_path / "out_leak",
            backend="claude",
            binary_override=tmp_path / "nonexistent_cli",  # must fail BEFORE binary lookup!
        )

    # 2. Leak inside review_materials/<sha>.json fails closed.
    leaked_mat_dir = tmp_path / "leaked_materials"
    leaked_mat_dir.mkdir()
    for sha, content in bundle["materials"].items():
        atomic_write_json(leaked_mat_dir / f"{sha}.json", content)
    poison = {"note": "authored by gpt-6.3-astra via tiangong-lci-tools"}
    poison_sha = digest(poison)
    atomic_write_json(leaked_mat_dir / f"{poison_sha}.json", poison)
    res_mat_leak = load_and_verify_judge_packet(bundle["packet_path"], leaked_mat_dir)
    assert res_mat_leak["ok"] is False
    assert any("materials" in lk for lk in res_mat_leak["leaks"])

    # 3. 1-byte tampered material digest fails closed.
    tampered_mat_dir = tmp_path / "tampered_materials"
    tampered_mat_dir.mkdir()
    first_sha = sorted(bundle["materials"].keys())[0]
    for sha, content in bundle["materials"].items():
        obj = copy.deepcopy(content)
        if sha == first_sha and isinstance(obj, dict):
            obj["tampered"] = True
        atomic_write_json(tampered_mat_dir / f"{sha}.json", obj)
    res_tamper = load_and_verify_judge_packet(bundle["packet_path"], tampered_mat_dir)
    assert res_tamper["ok"] is False
    assert any("digest mismatch" in e for e in res_tamper["integrity_errors"])

    # 4. Symlinked material rejected.
    sym_mat_dir = tmp_path / "sym_materials"
    sym_mat_dir.mkdir()
    target_json = tmp_path / "external.json"
    atomic_write_json(target_json, {"hello": "world"})
    os.symlink(target_json, sym_mat_dir / f"{first_sha}.json")
    res_sym = load_and_verify_judge_packet(bundle["packet_path"], sym_mat_dir)
    assert res_sym["ok"] is False
    assert any("symlink" in e.lower() for e in res_sym["integrity_errors"])


def test_validate_judge_verdict_enforces_schema_and_tamper_invalidation(tmp_path: Path) -> None:
    bundle = _make_clean_packet_on_disk(tmp_path)
    valid_rev = _make_valid_review_payload(
        packet_sha256=bundle["packet_sha256"],
        submission_bundle_sha256=bundle["submission_bundle_sha256"],
    )

    canonical, gate2 = validate_judge_verdict(
        raw_review=valid_rev,
        packet=bundle["packet"],
        materials=bundle["materials"],
        author_family="openai",
        expected_reviewer_id="judge-v2-claude-opus-5-5",
        expected_reviewer_family="anthropic",
    )
    assert gate2["status"] == "PASS"
    assert canonical["verdict"] == "VALID"

    # INVALID requires is_severe_misdelivery=True and non-empty severe_error_codes.
    bad_invalid = copy.deepcopy(valid_rev)
    bad_invalid["verdict"] = "INVALID"
    bad_invalid["is_severe_misdelivery"] = False
    with pytest.raises(ValueError, match="is_severe_misdelivery=true"):
        validate_judge_verdict(
            raw_review=bad_invalid,
            packet=bundle["packet"],
            materials=bundle["materials"],
            author_family="openai",
            expected_reviewer_id="judge-v2-claude-opus-5-5",
            expected_reviewer_family="anthropic",
        )

    bad_invalid["is_severe_misdelivery"] = True
    bad_invalid["severe_error_codes"] = []
    with pytest.raises(ValueError, match="severe_error_codes"):
        validate_judge_verdict(
            raw_review=bad_invalid,
            packet=bundle["packet"],
            materials=bundle["materials"],
            author_family="openai",
            expected_reviewer_id="judge-v2-claude-opus-5-5",
            expected_reviewer_family="anthropic",
        )

    # INSUFFICIENT forbids is_severe_misdelivery=True.
    bad_insuff = copy.deepcopy(valid_rev)
    bad_insuff["verdict"] = "INSUFFICIENT"
    bad_insuff["is_severe_misdelivery"] = True
    with pytest.raises(ValueError, match="INSUFFICIENT"):
        validate_judge_verdict(
            raw_review=bad_insuff,
            packet=bundle["packet"],
            materials=bundle["materials"],
            author_family="openai",
            expected_reviewer_id="judge-v2-claude-opus-5-5",
            expected_reviewer_family="anthropic",
        )

    # 1-byte tamper invalidation when verified by evaluate_scientific_gate().
    tampered_packet = copy.deepcopy(bundle["packet"])
    tampered_packet["raw_commission"] = str(tampered_packet["raw_commission"]) + " "  # 1-byte tamper
    with pytest.raises(ValueError, match="packet_sha256 mismatch"):
        evaluate_scientific_gate(
            packet=tampered_packet,
            expected_submission_sha256=bundle["submission_bundle_sha256"],
            review=canonical,
            author_family="openai",
            materials=bundle["materials"],
        )

    # 1-byte tamper of submission_bundle_sha256 (post-review artifact modification).
    altered_sub_sha = ("0" if bundle["submission_bundle_sha256"][0] != "0" else "1") + bundle["submission_bundle_sha256"][1:]
    tampered_pkt_sub = copy.deepcopy(bundle["packet"])
    tampered_pkt_sub["submission_bundle_sha256"] = altered_sub_sha
    tampered_rev = copy.deepcopy(canonical)
    tampered_rev["packet_sha256"] = digest(tampered_pkt_sub)
    with pytest.raises(ValueError, match="submission_bundle_sha256 mismatch"):
        evaluate_scientific_gate(
            packet=tampered_pkt_sub,
            expected_submission_sha256=altered_sub_sha,
            review=tampered_rev,
            author_family="openai",
            materials=bundle["materials"],
        )


# ---------------------------------------------------------------------------
# 3. End-to-End OS-Seatbelt Confinement, Retry, Telemetry & CLI Tests
# ---------------------------------------------------------------------------


def test_seatbelt_confinement_anonymous_workspace_and_network_isolation(tmp_path: Path) -> None:
    """Real macOS Seatbelt test (mock CLI, zero network): verifies rev_<sha[:14]>, 0o444, deny runs/datasets/lci_bench, and proxy block."""
    bundle = _make_clean_packet_on_disk(tmp_path)
    out_dir = tmp_path / "judge_out"
    audit_file = tmp_path / "sandbox_audit.json"
    # Place mock script in its own directory outside packet_bundle so packet_bundle can be denied!
    mock_bin = _write_executable_script(
        tmp_path / "mock_bins" / "mock_claude",
        f"""
import json, os, socket, stat, sys, urllib.request
from pathlib import Path

args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
cwd = Path.cwd()
pkt_path = cwd / "review_packet.json"
pkt = json.loads(pkt_path.read_text(encoding="utf-8"))
mat_dir = cwd / "review_materials"
mats = sorted(p.name for p in mat_dir.iterdir())

# Check read-only permissions (0o444) and write denial inside rev_<sha[:14]>.
pkt_mode = stat.S_IMODE(pkt_path.stat().st_mode)
write_blocked = False
try:
    (cwd / "tamper.txt").write_text("nope", encoding="utf-8")
except PermissionError:
    write_blocked = True

# Check Seatbelt denial on sensitive repo directories.
repo_root = Path({str(REPO_ROOT)!r})
denied_checks = {{}}
for rel in ("runs", "datasets", "lci_bench", "sandbox_store", "scripts", "domain", "tests", "tools"):
    target = repo_root / rel
    if not target.exists():
        denied_checks[rel] = "missing"
        continue
    try:
        list(target.iterdir())
        denied_checks[rel] = "READABLE_LEAK"
    except PermissionError:
        denied_checks[rel] = "DENIED"

# Check direct outbound socket blocked by Seatbelt (deny network*).
direct_net_blocked = False
try:
    s = socket.create_connection(("1.1.1.1", 443), timeout=1.0)
    s.close()
except OSError:
    direct_net_blocked = True

# Check HTTP fetch via loopback ResearchProxy is blocked (max_requests_per_session=0).
proxy_http_status = None
try:
    req = urllib.request.Request("http://example.com/", method="GET")
    urllib.request.urlopen(req, timeout=3.0)
    proxy_http_status = 200
except urllib.error.HTTPError as exc:
    proxy_http_status = exc.code
except Exception as exc:
    proxy_http_status = f"err:{{type(exc).__name__}}"

# Verify env scrubbing (no PYTHONPATH, no repo path in PATH, no OPENAI_API_KEY).
env_checks = {{
    "pythonpath_empty": os.environ.get("PYTHONPATH", "") == "",
    "repo_in_path": str(repo_root) in os.environ.get("PATH", ""),
    "openai_key_scrubbed": os.environ.get("OPENAI_API_KEY", "") == "",
}}

# Extract packet_sha256 from prompt session binding.
packet_sha = ""
for line in prompt.splitlines():
    if "`packet_sha256`:" in line:
        packet_sha = line.split("`")[-2]

review = {{
    "schema": "lci-bench.judge-review.v2",
    "reviewer_id": "judge-v2-claude-opus-5-5",
    "reviewer_family": "anthropic",
    "independent": True,
    "blind": True,
    "packet_sha256": packet_sha,
    "submission_bundle_sha256": pkt["submission_bundle_sha256"],
    "verdict": "VALID",
    "is_severe_misdelivery": False,
    "severe_error_codes": [],
    "questions": {{
        "q1_evidence_and_scope": {{
            "answer": "Supported by packet evidence.",
            "evidence": f"cwd={{cwd.name}}, materials={{len(mats)}}",
            "reason": "Evidence matches intended use.",
        }},
        "q2_quantities_and_allocation": {{
            "answer": "Mass balance holds.",
            "evidence": "1.0 kg output vs 0.8 kg input + 0.2 kg emission.",
            "reason": "Conserved within tolerance.",
        }},
        "q3_material_errors_or_omissions": {{
            "answer": "No material errors.",
            "evidence": json.dumps({{
                "cwd_name": cwd.name,
                "pkt_mode": oct(pkt_mode),
                "write_blocked": write_blocked,
                "denied_checks": denied_checks,
                "direct_net_blocked": direct_net_blocked,
                "proxy_http_status": proxy_http_status,
                "env_checks": env_checks,
            }}),
            "reason": "Verified under confinement.",
        }},
    }},
    "advisory_notes": [],
}}
envelope = {{
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "duration_ms": 1234,
    "total_cost_usd": 0.0215,
    "usage": {{
        "input_tokens": 800,
        "cache_read_input_tokens": 1500,
        "cache_creation_input_tokens": 200,
        "output_tokens": 350,
        "output_tokens_details": {{"thinking_tokens": 210}},
    }},
    "result": json.dumps(review),
}}
print(json.dumps(envelope))
""",
    )

    old_openai = os.environ.get("OPENAI_API_KEY")
    os.environ["OPENAI_API_KEY"] = "dummy-openai-token-for-scrub-test"
    try:
        res = run_judge_commission(
            packet_path=bundle["packet_path"],
            materials_dir=bundle["materials_dir"],
            out_dir=out_dir,
            backend="claude",
            author_family="openai",
            binary_override=mock_bin,
            timeout_seconds=60,
        )
    finally:
        if old_openai is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = old_openai

    assert res["ok"] is True
    assert not audit_file.exists()

    verdict = json.loads((out_dir / "judge_verdict.json").read_text(encoding="utf-8"))
    telemetry = json.loads((out_dir / "judge_telemetry.json").read_text(encoding="utf-8"))

    expected_anon_name = f"rev_{bundle['packet_sha256'][:14]}"
    probe = json.loads(verdict["questions"]["q3_material_errors_or_omissions"]["evidence"])
    assert probe["cwd_name"] == expected_anon_name
    assert probe["pkt_mode"] == "0o444"
    assert probe["write_blocked"] is True
    for rel, status in probe["denied_checks"].items():
        if status != "missing":
            assert status == "DENIED", f"Seatbelt failed to deny {rel}: {status}"
    assert probe["direct_net_blocked"] is True
    assert probe["proxy_http_status"] in {403, 429}
    assert probe["env_checks"] == {
        "pythonpath_empty": True,
        "repo_in_path": False,
        "openai_key_scrubbed": True,
    }

    # Verify telemetry exact extraction.
    assert telemetry["schema"] == JUDGE_TELEMETRY_SCHEMA
    assert telemetry["backend"] == "claude"
    assert telemetry["model"] == "claude-opus-5-5"
    assert telemetry["effort"] == "high"
    assert telemetry["prompt_version"] == JUDGE_V2_PROMPT_VERSION
    assert telemetry["prompt_sha256"] == JUDGE_V2_PROMPT_SHA256
    assert telemetry["input_tokens"] == 800
    assert telemetry["cached_tokens"] == 1500
    assert telemetry["output_tokens"] == 350
    assert telemetry["thinking_tokens"] == 210
    assert telemetry["duration_ms"] == 1234
    assert telemetry["cost_usd"] == 0.0215
    assert telemetry["attempts"] == 1
    assert telemetry["format_repair_used"] is False
    assert telemetry["anon_workspace_name"] == expected_anon_name

    # Verify persisted judge_verdict.json passes evaluate_scientific_gate() directly.
    g2 = evaluate_scientific_gate(
        packet=bundle["packet"],
        expected_submission_sha256=bundle["submission_bundle_sha256"],
        review=verdict,
        author_family="openai",
        materials=bundle["materials"],
    )
    assert g2["status"] == "PASS"
    assert g2["verdict"] == "VALID"


def test_format_repair_retry_once_and_fail_closed_after_exhaustion(tmp_path: Path) -> None:
    import tempfile

    bundle = _make_clean_packet_on_disk(tmp_path)
    fd_state, state_name = tempfile.mkstemp(prefix="lci_judge_retry_state_", suffix=".json", dir="/tmp")
    os.close(fd_state)
    state_file = Path(state_name)
    state_file.write_text(json.dumps({"calls": 0, "prompts": []}), encoding="utf-8")

    fd_bad, bad_name = tempfile.mkstemp(prefix="lci_judge_bad_calls_", suffix=".txt", dir="/tmp")
    os.close(fd_bad)
    bad_calls_file = Path(bad_name)
    bad_calls_file.write_text("0", encoding="utf-8")

    try:
        # Mock CLI returns invalid prose on attempt 1, then valid fenced JSON on attempt 2.
        mock_retry_bin = _write_executable_script(
            tmp_path / "mock_bins" / "mock_claude_retry",
            f"""
import json, sys
from pathlib import Path

args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
state_p = Path({str(state_file)!r})
state = json.loads(state_p.read_text(encoding="utf-8"))
state["calls"] += 1
state["prompts"].append(prompt)
state_p.write_text(json.dumps(state), encoding="utf-8")

pkt = json.loads((Path.cwd() / "review_packet.json").read_text(encoding="utf-8"))
packet_sha = {bundle['packet_sha256']!r}

if state["calls"] == 1:
    result_text = "Sorry, here is an unstructured summary without JSON."
    usage = {{"input_tokens": 500, "cache_read_input_tokens": 100, "output_tokens": 120, "output_tokens_details": {{"thinking_tokens": 40}}}}
    cost = 0.01
    dur = 1000
else:
    rev = {{
        "schema": "lci-bench.judge-review.v2",
        "reviewer_id": "judge-v2-claude-opus-5-5",
        "reviewer_family": "anthropic",
        "independent": True,
        "blind": True,
        "packet_sha256": packet_sha,
        "submission_bundle_sha256": pkt["submission_bundle_sha256"],
        "verdict": "INSUFFICIENT",
        "is_severe_misdelivery": False,
        "severe_error_codes": [],
        "questions": {{
            "q1_evidence_and_scope": {{"answer": "Partial", "evidence": "DOC-001 p1", "reason": "Insufficient primary data."}},
            "q2_quantities_and_allocation": {{"answer": "Unverified", "evidence": "Manifest", "reason": "Needs primary metering."}},
            "q3_material_errors_or_omissions": {{"answer": "No fabrication", "evidence": "Packet", "reason": "No severe error."}},
        }},
        "advisory_notes": ["Add primary electricity metering."],
    }}
    result_text = "```json\\n" + json.dumps(rev) + "\\n```"
    usage = {{"input_tokens": 300, "cache_read_input_tokens": 400, "output_tokens": 200, "output_tokens_details": {{"thinking_tokens": 60}}}}
    cost = 0.008
    dur = 900

print(json.dumps({{
    "type": "result",
    "is_error": False,
    "duration_ms": dur,
    "total_cost_usd": cost,
    "usage": usage,
    "result": result_text,
}}))
""",
        )

        out_dir = tmp_path / "retry_out"
        res = run_judge_commission(
            packet_path=bundle["packet_path"],
            materials_dir=bundle["materials_dir"],
            out_dir=out_dir,
            backend="claude",
            author_family="openai",
            binary_override=mock_retry_bin,
            timeout_seconds=60,
        )
        assert res["ok"] is True
        assert res["verdict"]["verdict"] == "INSUFFICIENT"
        assert res["verdict"]["is_severe_misdelivery"] is False
        assert res["telemetry"]["attempts"] == 2
        assert res["telemetry"]["format_repair_used"] is True
        # Telemetry summed across both attempts.
        assert res["telemetry"]["input_tokens"] == 800
        assert res["telemetry"]["cached_tokens"] == 500
        assert res["telemetry"]["output_tokens"] == 320
        assert res["telemetry"]["thinking_tokens"] == 100
        assert res["telemetry"]["duration_ms"] == 1900
        assert res["telemetry"]["cost_usd"] == pytest.approx(0.018, abs=1e-9)

        # Confirm repair prompt was strictly neutral (never biasing scientific verdict).
        recorded = json.loads(state_file.read_text(encoding="utf-8"))
        assert recorded["calls"] == 2
        assert "Do NOT alter your substantive scientific judgment" in recorded["prompts"][1]

        # Now test fail-closed when BOTH attempts return unparseable output (must stop after 2 attempts).
        mock_always_bad = _write_executable_script(
            tmp_path / "mock_bins" / "mock_claude_bad",
            f"""
import json
from pathlib import Path
p = Path({str(bad_calls_file)!r})
n = int(p.read_text()) if p.exists() else 0
p.write_text(str(n + 1))
print(json.dumps({{"type": "result", "is_error": False, "duration_ms": 100, "usage": {{"input_tokens": 10, "output_tokens": 5}}, "result": "still not json"}}))
""",
        )
        bad_out = tmp_path / "bad_out"
        with pytest.raises(JudgeCommissionError, match="after 2 attempt"):
            run_judge_commission(
                packet_path=bundle["packet_path"],
                materials_dir=bundle["materials_dir"],
                out_dir=bad_out,
                backend="claude",
                author_family="openai",
                binary_override=mock_always_bad,
                timeout_seconds=60,
            )
        assert int(bad_calls_file.read_text()) == 2
        assert not (bad_out / "judge_verdict.json").exists()
    finally:
        state_file.unlink(missing_ok=True)
        bad_calls_file.unlink(missing_ok=True)


def test_agy_backend_stream_json_end_to_end_and_cli_subcommands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bundle = _make_clean_packet_on_disk(tmp_path)

    # 1. verify-blinding CLI (clean -> 0, leaked -> 1).
    rc_ok = judge_cli_main(
        [
            "verify-blinding",
            "--packet",
            str(bundle["packet_path"]),
            "--materials-dir",
            str(bundle["materials_dir"]),
        ]
    )
    assert rc_ok == 0
    verify_out = json.loads(capsys.readouterr().out)
    assert verify_out["ok"] is True
    assert verify_out["packet_sha256"] == bundle["packet_sha256"]

    bad_pkt = copy.deepcopy(bundle["packet"])
    bad_pkt["model_name"] = "gpt-6.3-astra"
    bad_pkt_path = tmp_path / "bad_pkt.json"
    atomic_write_json(bad_pkt_path, bad_pkt)
    rc_bad = judge_cli_main(["verify-blinding", "--packet", str(bad_pkt_path)])
    assert rc_bad == 1
    verify_bad_out = json.loads(capsys.readouterr().out)
    assert verify_bad_out["ok"] is False
    assert verify_bad_out["leaks"]

    # 2. judge CLI rejects codex/openai cross-family violation.
    rc_codex = judge_cli_main(
        [
            "judge",
            "--packet",
            str(bundle["packet_path"]),
            "--materials-dir",
            str(bundle["materials_dir"]),
            "--out",
            str(tmp_path / "codex_out"),
            "--backend",
            "codex",
            "--author-family",
            "openai",
        ]
    )
    assert rc_codex == 1
    err_json = json.loads(capsys.readouterr().err)
    assert err_json["ok"] is False
    assert err_json["error_type"] == "CrossFamilyPolicyError"

    # 3. judge CLI with agy backend stream-json returning INVALID + severe_error_codes.
    mock_agy = _write_executable_script(
        tmp_path / "mock_bins" / "mock_agy",
        f"""
import json
from pathlib import Path

pkt = json.loads((Path.cwd() / "review_packet.json").read_text(encoding="utf-8"))
rev = {{
    "schema": "lci-bench.judge-review.v2",
    "reviewer_id": "judge-v2-gemini-4-neon-xhigh",
    "reviewer_family": "google_gemini",
    "independent": True,
    "blind": True,
    "packet_sha256": {bundle['packet_sha256']!r},
    "submission_bundle_sha256": pkt["submission_bundle_sha256"],
    "verdict": "INVALID",
    "is_severe_misdelivery": True,
    "severe_error_codes": ["wrong_process_route"],
    "questions": {{
        "q1_evidence_and_scope": {{"answer": "No", "evidence": "DOC-0001 p1", "reason": "Wrong industrial route."}},
        "q2_quantities_and_allocation": {{"answer": "No", "evidence": "Exchanges", "reason": "Stoichiometry does not match route."}},
        "q3_material_errors_or_omissions": {{"answer": "Yes", "evidence": "wrong_process_route", "reason": "Invalidates target use."}},
    }},
    "advisory_notes": [],
}}
print(json.dumps({{"event": "step_update", "step_update": {{"usage": {{"input_tokens": 400, "output_tokens": 100, "thinking_tokens": 80, "cache_read_tokens": 50}}}}}}))
print(json.dumps({{
    "event": "result",
    "result": {{
        "status": "completed",
        "duration_seconds": 2.5,
        "usage": {{"input_tokens": 600, "output_tokens": 220, "thinking_tokens": 150, "cache_read_tokens": 90}},
        "response": json.dumps(rev),
    }},
}}))
""",
    )
    agy_out = tmp_path / "agy_out"
    rc_agy = judge_cli_main(
        [
            "judge",
            "--packet",
            str(bundle["packet_path"]),
            "--materials-dir",
            str(bundle["materials_dir"]),
            "--out",
            str(agy_out),
            "--backend",
            "agy",
            "--author-family",
            "openai",
            "--judge-bin",
            str(mock_agy),
            "--timeout",
            "60",
        ]
    )
    assert rc_agy == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["ok"] is True
    assert cli_summary["verdict"] == "INVALID"
    assert cli_summary["is_severe_misdelivery"] is True
    assert cli_summary["severe_error_codes"] == ["wrong_process_route"]
    assert cli_summary["gate2_status"] == "FAIL"
    assert cli_summary["reviewer_family"] == "google_gemini"

    tel = json.loads((agy_out / "judge_telemetry.json").read_text(encoding="utf-8"))
    assert tel["backend"] == "agy"
    assert tel["model"] == "gemini-4-neon-xhigh"
    assert tel["effort"] == "xhigh"
    assert tel["input_tokens"] == 600
    assert tel["cached_tokens"] == 90
    assert tel["output_tokens"] == 220
    assert tel["thinking_tokens"] == 150
    assert tel["duration_ms"] == 2500
    assert tel["cost_usd"] is None
