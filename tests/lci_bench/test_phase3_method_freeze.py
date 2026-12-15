"""Phase 3 Method v2 freeze & live capability verification tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.experiment_runner import prepare_stage_run
from lci_bench.official_cli import CLI_VERSION
from lci_bench.workspace_assets import DOMAIN, asset_digests, verify_assets
from scripts.phase3_freeze_method import (
    DEFAULT_OUT_DIR,
    EXCLUDED_UPSTREAM_SKILLS,
    EXPECTED_CLI_VERSION,
    EXPECTED_NODE_VERSION,
    EXPECTED_SDK_VERSION,
    EXPECTED_STOCK_SKILLS,
    EXPECTED_TOTAL_SKILLS,
    METHOD_FREEZE_SCHEMA,
    PERSONAL_OR_SECRET_RE,
    _canonical_sha256,
    build_method_fingerprint_manifest,
    freeze_phase3_method,
)
from scripts.preflight_workspace import preflight

_REMOTE_WRITE_CMD_RE = re.compile(
    r"tiangong-lca\s+(?:dataset\s+\w+\s+(?:create|save|publish|delete)|review\s+(?:submit|resubmit)|auth\s+login)\b"
)
_HOST_DOWNLOADS_RE = re.compile(r"~/Downloads|/Downloads/|chrome-cookies|stealth-browser", re.IGNORECASE)


def test_method_fingerprint_manifest_is_deterministic_and_matches_frozen_artifact() -> None:
    assert CLI_VERSION == EXPECTED_CLI_VERSION == "0.4.6"
    assert verify_assets() == asset_digests()

    m1 = build_method_fingerprint_manifest(REPO_ROOT)
    m2 = build_method_fingerprint_manifest(REPO_ROOT)
    assert m1 == m2
    assert m1["method_sha256"] == m2["method_sha256"]

    core = {k: v for k, v in m1.items() if k != "method_sha256"}
    assert _canonical_sha256(core) == m1["method_sha256"]

    assert m1["schema"] == METHOD_FREEZE_SCHEMA
    assert m1["cli_version"] == EXPECTED_CLI_VERSION
    assert m1["sdk_version"] == EXPECTED_SDK_VERSION
    assert m1["node_version"] == EXPECTED_NODE_VERSION
    assert m1["skills"]["total_count"] == EXPECTED_TOTAL_SKILLS == 25
    assert m1["skills"]["stock_count"] == EXPECTED_STOCK_SKILLS == 22
    assert len(m1["skills"]["trees"]) == 25
    assert m1["skills"]["excluded_upstream_skills"] == list(EXCLUDED_UPSTREAM_SKILLS)
    assert m1["domain_guardrails"]["ef31_index_mounted_in_workspace"] is False
    assert set(m1["domain_guardrails"]["files"]) == {
        "domain/guardrails/flow-guardrails.json",
        "domain/guardrails/policy.json",
    }
    assert "domain/docs/PRINCIPLES_AND_DATA_RULES.md" in m1["domain_docs"]
    assert "domain/docs/SHARED_TOOLING_GUIDE.md" in m1["domain_docs"]
    assert "tools/ts/src/bench-lca-shim.ts" in m1["tools_ts"]
    assert "tools/ts/src/lca-cow.ts" in m1["tools_ts"]
    assert "tools/ts/src/closure.ts" in m1["tools_ts"]
    assert "tools/workspace/src/cli.ts" in m1["tools_workspace"]
    assert m1["invariants"] == {
        "zero_python_files_under_tools": True,
        "pure_ts_lca_cow_shim": True,
        "remote_mutations_disabled": True,
        "personal_paths_absent": True,
    }

    frozen_path = DEFAULT_OUT_DIR / "method_fingerprint_manifest.json"
    assert frozen_path.is_file(), f"Missing frozen manifest at {frozen_path}"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    assert frozen == m1
    assert frozen["method_sha256"] == m1["method_sha256"]


def test_excluded_production_skills_and_privacy_invariants() -> None:
    skills_dir = DOMAIN / "skills"
    for excluded in EXCLUDED_UPSTREAM_SKILLS:
        assert not (skills_dir / excluded).exists(), f"Excluded production skill present: {excluded}"

    # Scan all mounted skills, domain docs, guidance, and Phase 3 deliverables for personal paths & credentials
    scan_paths: list[Path] = []
    scan_paths.extend(sorted(skills_dir.rglob("*.md")))
    scan_paths.extend(sorted(skills_dir.rglob("*.yaml")))
    scan_paths.extend(sorted((DOMAIN / "docs").glob("*.md")))
    scan_paths.extend(sorted((DOMAIN / "guidance").rglob("*.md")))
    for deliverable in (
        "method_release_notes.md",
        "upstream_capability_mapping.csv",
        "technical_diff_and_exclusions.md",
        "method_fingerprint_manifest.json",
        "method_capability_verification.json",
    ):
        fpath = DEFAULT_OUT_DIR / deliverable
        assert fpath.is_file(), f"Missing Phase 3 deliverable: {deliverable}"
        scan_paths.append(fpath)

    for path in scan_paths:
        text = path.read_text(encoding="utf-8")
        assert not PERSONAL_OR_SECRET_RE.search(text), f"Personal path or secret leaked in {path.relative_to(REPO_ROOT)}"

    # Adapted retrieval/parsing + methodology skills must contain zero active remote-write commands or host Downloads handoffs
    checked_skills = (
        "web-resource-acquire",
        "academic-paper-download",
        "lca-sci-search",
        "google-patents-fetch",
        "figshare-data-download",
        "document-granular-decompose",
        "lci-scientific-modeling",
        "lci-supply-gap-governance",
        "lci-scientific-maintenance",
    )
    for skill_name in checked_skills:
        skill_md = skills_dir / skill_name / "SKILL.md"
        assert skill_md.is_file(), f"Missing adapted skill: {skill_name}"
        text = skill_md.read_text(encoding="utf-8")
        assert not _REMOTE_WRITE_CMD_RE.search(text), f"Remote write CLI command found in {skill_name}/SKILL.md"
        assert not _HOST_DOWNLOADS_RE.search(text), f"Host Downloads/browser reference found in {skill_name}/SKILL.md"


def test_upstream_capability_mapping_csv_is_complete() -> None:
    csv_path = DEFAULT_OUT_DIR / "upstream_capability_mapping.csv"
    assert csv_path.is_file()
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) >= 50
    valid_statuses = {"adapted", "synced", "retained_icml_value_add", "excluded_production_only"}
    by_id = {row["component_id"]: row for row in rows}
    assert len(by_id) == len(rows), "Duplicate component_id in upstream_capability_mapping.csv"

    for row in rows:
        assert row["adaptation_status"] in valid_statuses, row
        target = row["benchmark_target_path"]
        if row["adaptation_status"] == "excluded_production_only":
            assert target == "EXCLUDED", row
        else:
            for rel in target.split(";"):
                assert (REPO_ROOT / rel).exists(), f"Missing mapped path {rel} for {row['component_id']}"

    mounted_skills = sorted(p.name for p in (DOMAIN / "skills").iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    assert len(mounted_skills) == 25
    for skill in mounted_skills:
        assert f"skill:{skill}" in by_id, f"Skill missing from mapping CSV: {skill}"

    for excluded in EXCLUDED_UPSTREAM_SKILLS:
        row = by_id.get(f"excluded-skill:{excluded}")
        assert row is not None and row["adaptation_status"] == "excluded_production_only"


def test_sister_guidance_footers_and_preflight_principles_isolation(tmp_path: Path) -> None:
    methods_dir = DOMAIN / "guidance" / "methods"
    for fname, expected_skill_token in (
        ("tiangong_native.md", "25"),
        ("tiangong_tool_only.md", None),
        ("tiangong_native_stock.md", "22"),
        ("tiangong_native_no_feedback.md", "25"),
        ("tiangong_native_audit.md", "25"),
    ):
        text = (methods_dir / fname).read_text(encoding="utf-8")
        assert "0.4.6" in text, f"{fname} missing 0.4.6 reference"
        assert "0.4.5" not in text, f"{fname} retains stale 0.4.5 reference"
        assert "docs/PRINCIPLES_AND_DATA_RULES.md" in text, f"{fname} missing PRINCIPLES_AND_DATA_RULES.md link"
        assert "19 TianGong" not in text, f"{fname} retains stale 19 skill count"
        if expected_skill_token is not None:
            assert expected_skill_token in text, f"{fname} missing skill count {expected_skill_token}"

    # Verify preflight fails closed if docs/PRINCIPLES_AND_DATA_RULES.md leaks into Generic-Native
    stage = tmp_path / "generic_stage"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm="Generic-Native",
        out_dir=stage,
        experiments_root=REPO_ROOT,
        run_preflight=True,
    )
    ws = stage / "workspace"
    assert not (ws / "docs/PRINCIPLES_AND_DATA_RULES.md").exists()
    assert preflight(ws)["ok"] is True

    leaked = ws / "docs/PRINCIPLES_AND_DATA_RULES.md"
    leaked.write_text("leaked principles\n", encoding="utf-8")
    try:
        rep = preflight(ws)
        assert rep["ok"] is False
        assert "docs/PRINCIPLES_AND_DATA_RULES.md" in rep["residual_or_private_paths"]
    finally:
        leaked.unlink()
    assert preflight(ws)["ok"] is True


def test_phase3_live_generic_vs_tiangong_verification_end_to_end(tmp_path: Path) -> None:
    out_dir = tmp_path / "phase3_out"
    summary = freeze_phase3_method(out_dir=out_dir, repo_root=REPO_ROOT)
    assert summary["ok"] is True, summary
    assert summary["cli_version"] == "0.4.6"
    assert summary["sdk_version"] == "0.9.0"
    assert summary["node_version"] == "v24.19.0"
    assert summary["skills_total"] == 25
    assert summary["skills_stock"] == 22

    frozen_manifest = json.loads((DEFAULT_OUT_DIR / "method_fingerprint_manifest.json").read_text(encoding="utf-8"))
    assert summary["method_sha256"] == frozen_manifest["method_sha256"]

    ver = json.loads((out_dir / "method_capability_verification.json").read_text(encoding="utf-8"))
    assert ver["ok"] is True, ver
    assert ver["baseline_db_snapshot"]["identical_across_arms"] is True
    assert ver["ef31_index_absent_from_both_workspaces"] is True
    assert ver["asset_and_leakage_audit_ok"] is True

    gen = ver["arms"]["Generic-Native"]
    assert gen["ok"] is True
    assert gen["preflight_ok"] is True
    assert gen["clean_intake_gate"]["passed"] is True
    assert gen["clean_intake_gate"]["violation_count"] == 0
    assert gen["skills_count"] == 0
    assert gen["layer2_lci_ws_ok"] is True
    assert not any(gen["layer3_paths_present"].values())
    assert gen["layer3_paths_present"]["docs/PRINCIPLES_AND_DATA_RULES.md"] is False

    tg = ver["arms"]["TianGong-Native"]
    assert tg["ok"] is True
    assert tg["preflight_ok"] is True
    assert tg["clean_intake_gate"]["passed"] is True
    assert tg["clean_intake_gate"]["violation_count"] == 0
    assert tg["skills_count"] == 25
    assert tg["excluded_upstream_skills_absent"] is True
    assert tg["layer2_lci_ws_ok"] is True
    assert tg["pure_ts_tiangong_lca"]["ok"] is True
    assert tg["pure_ts_tiangong_lca"]["cli_version"] == "0.4.6"
    assert tg["pure_ts_tiangong_lca"]["static_zero_python_check"] is True
    assert tg["pure_ts_tiangong_lca"]["dynamic_python_trap_passed"] is True

    checks = tg["tiangong_lci_tools_live_checks"]
    assert checks["flow_candidates"]["ok"] is True
    assert checks["flow_candidates"]["exact_flow_available"] is True
    assert checks["evidence_table_account"]["ok"] is True
    assert checks["closure_with_governance_ledgers"]["ok"] is True
    assert checks["closure_with_governance_ledgers"]["dispositions_count"] == 3
    assert checks["closure_with_governance_ledgers"]["allocation_method"] == "additive"
    assert checks["closure_with_governance_ledgers"]["allocation_share_sum"] == 1
    assert checks["closure_with_governance_ledgers"]["evidence_anchors_verified"] == 1
    assert checks["projection"]["ok"] is True
    assert checks["impact_probe"]["ok"] is True

    redlines = tg["remote_mutation_redlines"]
    assert redlines["ok"] is True
    assert len(redlines["probes"]) == 6
    assert all(p["blocked"] and p["error_code"] == "MUTATION_DISABLED" for p in redlines["probes"])
