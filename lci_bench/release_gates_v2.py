"""Phase 6 Track B: Frozen Phase 7 Experiment Protocol, Leakage/Blinding Audit, and G1–G8 Release Gates.

Provides:
1. ``build_frozen_experiment_protocol`` — cryptographically bound, deterministic Phase 7 experiment
   protocol (``lci-bench.experiment-protocol.v2``) hard-locked with ``authorized: false`` and
   ``phase7_status: "LOCKED_AWAITING_EXPLICIT_USER_AUTHORIZATION"``.
2. ``run_leakage_and_blinding_audit`` — comprehensive hygiene, isolation, blinding, overlap, and
   host-only schema audit across Phases 0–6, all 32 formal commissions, all 32 full & stripped
   rubric cards, ``domain/assets.json``, ``domain/guardrails/``, and ``tools/``.
3. ``evaluate_g1_g8_gates`` — fail-closed programmatic verification of all 8 release readiness gates
   (G1–G8), gracefully reporting G7 as ``PENDING_CALIBRATION`` when ``judge_calibration_report.json``
   is absent and distinguishing ``PASS`` vs ``PASS_PENDING_HUMAN_COSIGN`` vs ``FAIL`` when present.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from .checks.flow_registry import (
    BANNED_GENERIC_WASTE_PREFIXES,
    BANNED_GENERIC_WASTE_UUIDS,
    load_flow_guardrails,
)
from .clean_intake import verify_author_workspace_clean
from .commission_v2 import COST_METRIC_FIELDS, check_judge_packet_blinding
from .dataset_curation import UUID_RE, load_exposure_exclusion_registry
from .judge_commission import (
    DEFAULT_JUDGE_BACKEND,
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JUDGE_BACKENDS,
    JUDGE_V2_PROMPT_SHA256,
    JUDGE_V2_PROMPT_VERSION,
)
from .official_cli import CLI_ENTRY, CLI_ENV, CLI_VERSION, NODE_BIN, NODE_TOOLCHAIN, TOOLCHAIN, _find_node_binary
from .rubric_cards import rubric_sha256, strip_rubric_hidden_checks, validate_rubric_card
from .schemas import atomic_write_bytes, atomic_write_json
from .work_orders import digest, document_sha256
from .workspace_assets import (
    INDEX_NAME as EF31_INDEX_NAME,
    REPO_ROOT,
    TIANGONG_WORKFLOW_SKILLS,
    asset_digests,
    files as workspace_asset_files,
    verify_assets,
)

# ---------------------------------------------------------------------------
# Frozen v2 Constants
# ---------------------------------------------------------------------------

PROTOCOL_SCHEMA = "lci-bench.experiment-protocol.v2"
PROTOCOL_VERSION = "2.0.0"
PROTOCOL_FROZEN_AT_UTC = "2026-12-14T00:00:00Z"
PHASE7_LOCKED_STATUS = "LOCKED_AWAITING_EXPLICIT_USER_AUTHORIZATION"

LEAKAGE_AUDIT_SCHEMA = "lci-bench.phase6-leakage-and-blinding-audit.v2"
CHECKLIST_SCHEMA = "lci-bench.phase6-g1-g8-release-checklist.v2"

PAIRED_ORDER_SEED = "phase7-paired-order-v2-20261213"
HUMAN_AUDIT_SEED = "phase7-human-audit-20pct-v2-20261213"

EXPECTED_ARMS: tuple[str, str] = ("Generic-Native", "TianGong-Native")
EXPECTED_ARM_SPECS: dict[str, dict[str, Any]] = {
    "Generic-Native": {
        "arm_id": "Generic-Native",
        "paradigm_key": "generic_native",
        "host": "codex",
        "model": "gpt-6.3-astra",
        "effort": "xhigh",
        "network_mode": "research_proxy",
        "layer2_workspace_cli": True,
        "layer3_tiangong_method": False,
    },
    "TianGong-Native": {
        "arm_id": "TianGong-Native",
        "paradigm_key": "tiangong_native",
        "host": "codex",
        "model": "gpt-6.3-astra",
        "effort": "xhigh",
        "network_mode": "research_proxy",
        "layer2_workspace_cli": True,
        "layer3_tiangong_method": True,
    },
}

EXPECTED_CLASS_CODES: tuple[str, ...] = ("A", "B", "C", "D")
EXPECTED_AUTHENTIC_SOURCE_ORIGINS: frozenset[str] = frozenset(
    {
        "v5_raw_commission",
        "upstream_urban_water_manifest",
        "upstream_feishu_maintenance",
    }
)
EXPECTED_CLI_VERSION = "0.4.6"
EXPECTED_SDK_VERSION = "0.9.0"
EXPECTED_NODE_VERSION = "v24.19.0"
EXPECTED_ASSETS_COUNT = 57
EXPECTED_TOTAL_SKILLS = 25
EXPECTED_STOCK_SKILLS = 22
EXCLUDED_UPSTREAM_SKILLS: tuple[str, ...] = (
    "current-account-dataset-review",
    "tiangong-lca-remote-ops",
)
HOST_ONLY_SCHEMA_RELPATH = "schemas/rubric-card.schema.json"

REQUIRED_PHASE2_CHECKS: tuple[str, ...] = (
    "seatbelt_loopback_confinement",
    "anti_leakage_policy_and_redirect_ssrf",
    "per_arm_cache_isolation",
    "sandboxed_cli_dynamic_receipts_and_sealing",
)

# Regexes for comprehensive leakage & blinding audit
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_PERSONAL_PATH_RE = re.compile(
    r"/(?:Users|home)/[^\s\"'<>`\]]+|[A-Za-z]:\\Users\\[^\s\"'<>`\]]+",
    re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"\bsk-[A-Za-z0-9_-]{16,}\b|"
    r"\bghp_[A-Za-z0-9]{20,}\b|"
    r"\bgho_[A-Za-z0-9]{20,}\b|"
    r"\bAIza[0-9A-Za-z_-]{20,}\b|"
    r"\bAKIA[0-9A-Z]{16}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|"
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----|"
    r"\bBearer\s+[A-Za-z0-9._-]{20,}\b"
)
_FEISHU_LINK_RE = re.compile(
    r"https?://[^\s\"'<>`\]]*(?:feishu\.cn|larksuite\.com)[^\s\"'<>`\]]*",
    re.IGNORECASE,
)
_BENCH_CONTROL_RE = re.compile(r"\.bench_control\b")
_PRIVATE_EVAL_RE = re.compile(r"\bprivate_eval\b")
_EF31_INDEX_RE = re.compile(r"ef31-effective-protected-uuid-families", re.IGNORECASE)
_CASE_RESIDUAL_RE = re.compile(
    r"31fba8ef|4e05fec1|851fd235|50dbbcae|5b3acbab|e64eb06c|C2A-PP|V2-PP",
    re.IGNORECASE,
)

# Host-only architecture specification docs and TS security guard modules that legitimately
# reference security blocklist tokens (never containing actual control files, private_eval data,
# or EF 3.1 UUID rows).
_ALLOWLISTED_SECURITY_SPEC_MENTIONS: dict[str, frozenset[str]] = {
    "runs/benchmark_v2/phase2/evidence_sealing_contract.json": frozenset({"host_control_dir_marker"}),
    "runs/benchmark_v2/phase2/network_policy.md": frozenset({"host_control_dir_marker"}),
    "runs/benchmark_v2/phase3/technical_diff_and_exclusions.md": frozenset({"ef31_protected_index_marker"}),
    "tools/ts/src/closure.ts": frozenset({"host_control_dir_marker", "private_eval_zone_marker"}),
    "tools/ts/src/lca-cow.ts": frozenset({"host_control_dir_marker", "private_eval_zone_marker"}),
    "tools/ts/src/guardrails.ts": frozenset({"ef31_protected_index_marker"}),
}

_HIDDEN_GATE3_KEYS: frozenset[str] = frozenset(
    {
        "downstream_probes",
        "protected_uses",
        "probe_results",
        "pass_outcome",
        "expected_status",
        "allowed_suppliers",
        "reject_supplier",
        "preserve_supplier",
        "preserve_supplier_uuid",
        "forbid_next",
        "forbid_supplier_version",
        "forbid_input_flows",
        "forbid_qref_flows",
        "require_any_input",
        "require_any_input_flows",
        "allow_replacement_supplier_for_flow",
        "consumer_after_version",
        "maintenance_target_check",
        "maintenance_target_checks",
        "gate3_result",
        "gate1_result",
    }
)


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_relpath(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _load_json_safe(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, f"missing_file:{path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"invalid_json:{path.name}:{exc}"
    if not isinstance(data, dict):
        return None, f"json_root_not_object:{path.name}"
    return data, None


def _hash_tree(root: Path, base: Path, *, exclude_files: set[str] | None = None) -> dict[str, str]:
    excluded = exclude_files or set()
    digests: dict[str, str] = {}
    if not root.is_dir():
        return digests
    for path in sorted(root.rglob("*")):
        rel_inside = path.relative_to(root)
        if (
            not path.is_file()
            or path.is_symlink()
            or {"__pycache__", "node_modules"}.intersection(rel_inside.parts)
            or path.name == ".DS_Store"
            or path.name.endswith(".tsbuildinfo")
        ):
            continue
        rel = path.relative_to(base).as_posix()
        if rel in excluded:
            continue
        digests[rel] = document_sha256(path)
    return dict(sorted(digests.items()))


def _find_cli_entry(repo_root: Path) -> Path | None:
    if CLI_ENV in os.environ:
        candidate = Path(os.environ[CLI_ENV]).expanduser()
        return candidate.resolve() if candidate.is_file() else None
    roots = (repo_root, repo_root.parent / "tiangong-lca-workbench")
    rel_candidates = (
        Path(f".toolchain/cli/{CLI_VERSION}") / CLI_ENTRY,
        Path(f".toolchain/package-tools/cli-{CLI_VERSION}") / CLI_ENTRY,
        Path("installation/cli") / CLI_ENTRY,
    )
    for rel in rel_candidates:
        for root in roots:
            candidate = root / rel
            if candidate.is_file():
                return candidate.resolve()
    return None


def _verify_repo_assets(repo_root: Path) -> dict[str, Any]:
    """Verify domain/assets.json digests and host-only schema/EF31 exclusions."""
    repo_root = Path(repo_root).resolve()
    manifest_path = repo_root / "domain" / "assets.json"
    errors: list[str] = []
    if not manifest_path.is_file():
        return {
            "ok": False,
            "asset_count": 0,
            "manifest_sha256": None,
            "rubric_schema_excluded_from_manifest": False,
            "rubric_schema_excluded_from_workspace_files": False,
            "ef31_excluded_from_manifest": False,
            "ef31_excluded_from_workspace_files": False,
            "errors": ["domain/assets.json missing"],
        }

    manifest_sha = document_sha256(manifest_path)
    try:
        expected = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {
            "ok": False,
            "asset_count": 0,
            "manifest_sha256": manifest_sha,
            "rubric_schema_excluded_from_manifest": False,
            "rubric_schema_excluded_from_workspace_files": False,
            "ef31_excluded_from_manifest": False,
            "ef31_excluded_from_workspace_files": False,
            "errors": [f"invalid domain/assets.json: {exc}"],
        }

    if not isinstance(expected, dict):
        errors.append("domain/assets.json must be a JSON object")
        expected = {}

    if repo_root == REPO_ROOT.resolve():
        try:
            verified = verify_assets()
            if verified != asset_digests():
                errors.append("verify_assets() disagreed with asset_digests()")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"verify_assets() failed: {exc}")
        mounted_targets = {dest for _, dest in workspace_asset_files()}
    else:
        # Custom repo_root (e.g. isolated unit-test fixture): compute live digests directly.
        computed: dict[str, str] = {}
        mounts = (
            (repo_root / "domain" / "schemas", "schemas"),
            (repo_root / "tools" / "workspace", "tools/workspace"),
            (repo_root / "domain" / "neutral_docs", "docs/neutral"),
            (repo_root / "tools" / "ts", "tools/ts"),
            (repo_root / "tools" / "skill_cli", "tools/skill_cli"),
        )
        mounted_targets = set()
        for src_root, dest in mounts:
            if not src_root.is_dir():
                continue
            for src in sorted(src_root.rglob("*")):
                rel = src.relative_to(src_root)
                if (
                    not src.is_file()
                    or {"__pycache__", "node_modules"}.intersection(rel.parts)
                    or src.name == ".DS_Store"
                    or src.name.endswith(".tsbuildinfo")
                ):
                    continue
                if dest == "schemas" and (rel.as_posix() == "rubric-card.schema.json" or src.name == "rubric-card.schema.json"):
                    continue
                target_path = f"{dest}/{rel.as_posix()}"
                mounted_targets.add(target_path)
                computed[target_path] = document_sha256(src)
        for name in ("flow-guardrails.json", "policy.json"):
            gp = repo_root / "domain" / "guardrails" / name
            if gp.is_file():
                target_path = f".control/{name}"
                mounted_targets.add(target_path)
                computed[target_path] = document_sha256(gp)
        if computed != expected:
            errors.append("Public science asset digest mismatch against domain/assets.json")

    rubric_excluded_manifest = HOST_ONLY_SCHEMA_RELPATH not in expected and not any(
        "rubric-card.schema.json" in k for k in expected
    )
    rubric_excluded_files = HOST_ONLY_SCHEMA_RELPATH not in mounted_targets and not any(
        "rubric-card.schema.json" in k for k in mounted_targets
    )
    ef31_excluded_manifest = not any(EF31_INDEX_NAME in k for k in expected)
    ef31_excluded_files = not any(EF31_INDEX_NAME in k for k in mounted_targets)
    host_only_schema_present = (repo_root / "domain" / "schemas" / "rubric-card.schema.json").is_file()

    if len(expected) != EXPECTED_ASSETS_COUNT:
        errors.append(f"Expected {EXPECTED_ASSETS_COUNT} asset entries in domain/assets.json, got {len(expected)}")
    if not rubric_excluded_manifest:
        errors.append("schemas/rubric-card.schema.json leaked into domain/assets.json")
    if not rubric_excluded_files:
        errors.append("schemas/rubric-card.schema.json leaked into workspace_assets.files()")
    if not ef31_excluded_manifest:
        errors.append(f"{EF31_INDEX_NAME} leaked into domain/assets.json")
    if not ef31_excluded_files:
        errors.append(f"{EF31_INDEX_NAME} leaked into workspace_assets.files()")
    if not host_only_schema_present:
        errors.append("Host-only domain/schemas/rubric-card.schema.json is missing")

    return {
        "ok": not errors,
        "asset_count": len(expected),
        "manifest_sha256": manifest_sha,
        "rubric_schema_excluded_from_manifest": rubric_excluded_manifest,
        "rubric_schema_excluded_from_workspace_files": rubric_excluded_files,
        "host_only_schema_present": host_only_schema_present,
        "ef31_excluded_from_manifest": ef31_excluded_manifest,
        "ef31_excluded_from_workspace_files": ef31_excluded_files,
        "errors": errors,
    }


def _resolve_benchmark_root(repo_root: Path, benchmark_root: Path | None) -> Path:
    return Path(benchmark_root).resolve() if benchmark_root is not None else (Path(repo_root).resolve() / "runs" / "benchmark_v2")


def _resolve_phase_file(relpath: str, *, repo_root: Path, benchmark_root: Path) -> Path:
    """Resolve a repo-relative path (including runs/benchmark_v2/... remapped to custom benchmark_root)."""
    clean = str(relpath).lstrip("/")
    prefix = "runs/benchmark_v2/"
    if clean.startswith(prefix):
        return benchmark_root / clean[len(prefix):]
    return repo_root / clean


# ---------------------------------------------------------------------------
# Cryptographic Recomputations for Phases 3, 4, and 5
# ---------------------------------------------------------------------------


def recompute_dataset_sha256(
    catalog: Mapping[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    verify_files: bool = True,
) -> dict[str, Any]:
    """Recompute Phase 4 ``dataset_sha256`` directly from commission files and catalog metadata."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)
    errors: list[str] = []
    commissions = catalog.get("commissions")
    if not isinstance(commissions, list) or not commissions:
        return {"ok": False, "recomputed_dataset_sha256": None, "recorded_dataset_sha256": catalog.get("dataset_sha256"), "errors": ["catalog.commissions missing or empty"]}

    snap = catalog.get("snapshot_pointer")
    if not isinstance(snap, Mapping):
        return {"ok": False, "recomputed_dataset_sha256": None, "recorded_dataset_sha256": catalog.get("dataset_sha256"), "errors": ["catalog.snapshot_pointer missing"]}

    recomputed_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(commissions):
        if not isinstance(row, Mapping):
            errors.append(f"commissions[{idx}] is not an object")
            continue
        cid = str(row.get("commission_id") or "")
        pg_sha = str(row.get("public_goal_sha256") or "")
        comm_sha = str(row.get("commission_sha256") or "")
        raw_digest = str(row.get("raw_request_digest") or "")

        if verify_files:
            pg_rel = str(row.get("public_goal_relpath") or f"runs/benchmark_v2/phase4/raw_commissions/{cid}/public_goal.json")
            comm_rel = str(row.get("commission_relpath") or f"runs/benchmark_v2/phase4/raw_commissions/{cid}/commission.json")
            pg_path = _resolve_phase_file(pg_rel, repo_root=repo_root, benchmark_root=broot)
            comm_path = _resolve_phase_file(comm_rel, repo_root=repo_root, benchmark_root=broot)
            if not pg_path.is_file():
                errors.append(f"{cid}: missing public_goal.json")
            else:
                live_pg_sha = document_sha256(pg_path)
                if live_pg_sha != pg_sha:
                    errors.append(f"{cid}: public_goal.json SHA-256 drift ({live_pg_sha[:12]} != {pg_sha[:12]})")
                pg_sha = live_pg_sha
                pg_doc, pg_err = _load_json_safe(pg_path)
                if pg_err or pg_doc is None:
                    errors.append(f"{cid}: unreadable public_goal.json ({pg_err})")
                elif str(pg_doc.get("raw_request_digest") or "") != raw_digest:
                    errors.append(f"{cid}: public_goal raw_request_digest mismatch")
            if not comm_path.is_file():
                errors.append(f"{cid}: missing commission.json")
            else:
                live_comm_sha = document_sha256(comm_path)
                if live_comm_sha != comm_sha:
                    errors.append(f"{cid}: commission.json SHA-256 drift ({live_comm_sha[:12]} != {comm_sha[:12]})")
                comm_sha = live_comm_sha

        recomputed_rows.append(
            {
                "commission_id": cid,
                "class_code": row.get("class_code"),
                "original_request_id": row.get("original_request_id"),
                "raw_request_digest": raw_digest,
                "public_goal_sha256": pg_sha,
                "commission_sha256": comm_sha,
            }
        )

    recomputed = digest(
        {
            "schema": catalog.get("schema"),
            "selection_seed": catalog.get("selection_seed"),
            "snapshot_id": snap.get("snapshot_id"),
            "snapshot_root_sha256": snap.get("root_sha256"),
            "snapshot_base_manifest_sha256": snap.get("base_manifest_sha256"),
            "commissions": recomputed_rows,
        }
    )
    recorded = str(catalog.get("dataset_sha256") or "")
    if recomputed != recorded:
        errors.append(f"dataset_sha256 mismatch: recomputed={recomputed} != recorded={recorded}")

    return {
        "ok": not errors,
        "recomputed_dataset_sha256": recomputed,
        "recorded_dataset_sha256": recorded,
        "commissions_checked": len(recomputed_rows),
        "errors": errors,
    }


def recompute_method_sha256(
    manifest: Mapping[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    verify_live_files: bool = True,
    verify_runtime_binaries: bool = True,
) -> dict[str, Any]:
    """Recompute Phase 3 ``method_sha256`` from both manifest payload and live repository files."""
    repo_root = Path(repo_root).resolve()
    errors: list[str] = []
    recorded = str(manifest.get("method_sha256") or "")
    core_from_manifest = {k: v for k, v in manifest.items() if k != "method_sha256"}
    manifest_self_sha = digest(core_from_manifest)
    if manifest_self_sha != recorded:
        errors.append(f"method_fingerprint_manifest self-digest mismatch: {manifest_self_sha} != {recorded}")

    if not verify_live_files:
        return {
            "ok": not errors,
            "recomputed_method_sha256": manifest_self_sha,
            "manifest_self_sha256": manifest_self_sha,
            "recorded_method_sha256": recorded,
            "errors": errors,
        }

    # Live file tree verification
    assets_check = _verify_repo_assets(repo_root)
    if not assets_check["ok"]:
        errors.extend(assets_check["errors"])

    tools_py = sorted(
        p.relative_to(repo_root).as_posix()
        for p in (repo_root / "tools").rglob("*.py")
        if p.is_file() and "node_modules" not in p.parts
    ) if (repo_root / "tools").is_dir() else []
    if tools_py:
        errors.append(f"Python files found under tools/: {tools_py}")

    provenance_path = repo_root / "domain" / "skills" / "UPSTREAM_PROVENANCE.json"
    if not provenance_path.is_file():
        errors.append("domain/skills/UPSTREAM_PROVENANCE.json missing")
        upstream_sources: dict[str, Any] = {}
        provenance_sha = ""
    else:
        provenance_doc = json.loads(provenance_path.read_text(encoding="utf-8"))
        upstream_sources = provenance_doc.get("upstream_sources") or {}
        provenance_sha = document_sha256(provenance_path)

    skills_root = repo_root / "domain" / "skills"
    skill_dirs = (
        sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        if skills_root.is_dir()
        else []
    )
    skill_names = [p.name for p in skill_dirs]
    stock_skills = [name for name in skill_names if name not in TIANGONG_WORKFLOW_SKILLS]
    if len(skill_names) != EXPECTED_TOTAL_SKILLS:
        errors.append(f"Expected {EXPECTED_TOTAL_SKILLS} skills under domain/skills/, found {len(skill_names)}")
    if len(stock_skills) != EXPECTED_STOCK_SKILLS:
        errors.append(f"Expected {EXPECTED_STOCK_SKILLS} stock skills, found {len(stock_skills)}")
    for excluded_name in EXCLUDED_UPSTREAM_SKILLS:
        if excluded_name in skill_names or (skills_root / excluded_name).exists():
            errors.append(f"Excluded upstream skill present: {excluded_name}")

    skill_trees: dict[str, Any] = {}
    for skill_dir in skill_dirs:
        files_map = _hash_tree(skill_dir, repo_root)
        skill_trees[skill_dir.name] = {
            "file_count": len(files_map),
            "tree_sha256": digest(files_map),
            "files": files_map,
        }

    domain_docs = _hash_tree(repo_root / "domain" / "docs", repo_root)
    domain_guidance = _hash_tree(repo_root / "domain" / "guidance", repo_root)
    domain_guardrails: dict[str, str] = {}
    for gname in ("flow-guardrails.json", "policy.json"):
        gpath = repo_root / "domain" / "guardrails" / gname
        if not gpath.is_file():
            errors.append(f"Missing guardrail file: domain/guardrails/{gname}")
        else:
            domain_guardrails[f"domain/guardrails/{gname}"] = document_sha256(gpath)
    tools_ts = _hash_tree(repo_root / "tools" / "ts", repo_root)
    tools_skill_cli = _hash_tree(repo_root / "tools" / "skill_cli", repo_root)
    tools_workspace = _hash_tree(repo_root / "tools" / "workspace", repo_root)

    runtime_digests = manifest.get("runtime_digests")
    live_cli_version = str(manifest.get("cli_version") or "")
    live_sdk_version = str(manifest.get("sdk_version") or "")
    live_node_version = str(manifest.get("node_version") or "")

    if verify_runtime_binaries:
        cli_entry = _find_cli_entry(repo_root)
        if cli_entry is None or not cli_entry.is_file():
            errors.append(f"Installed @tiangong-lca/cli@{EXPECTED_CLI_VERSION} entry not found")
        else:
            cli_pkg_path = cli_entry.parent.parent / "package.json"
            sdk_pkg_path = cli_entry.parent.parent.parent / "tidas-sdk" / "package.json"
            node_bin = _find_node_binary(repo_root)
            if not cli_pkg_path.is_file() or not sdk_pkg_path.is_file() or node_bin is None:
                errors.append("Installed CLI/SDK package.json or Node binary not found")
            else:
                cli_pkg = json.loads(cli_pkg_path.read_text(encoding="utf-8"))
                sdk_pkg = json.loads(sdk_pkg_path.read_text(encoding="utf-8"))
                live_cli_version = str(cli_pkg.get("version") or "")
                live_sdk_version = str(sdk_pkg.get("version") or "")
                live_node_version = subprocess.check_output([str(node_bin), "--version"], text=True, timeout=20).strip()
                if live_cli_version != EXPECTED_CLI_VERSION:
                    errors.append(f"CLI version mismatch: {live_cli_version} != {EXPECTED_CLI_VERSION}")
                if live_sdk_version != EXPECTED_SDK_VERSION:
                    errors.append(f"SDK version mismatch: {live_sdk_version} != {EXPECTED_SDK_VERSION}")
                if live_node_version != EXPECTED_NODE_VERSION:
                    errors.append(f"Node version mismatch: {live_node_version} != {EXPECTED_NODE_VERSION}")
                runtime_digests = {
                    "cli_entry": {
                        "logical_path": (TOOLCHAIN / CLI_ENTRY).as_posix(),
                        "package": "@tiangong-lca/cli",
                        "version": live_cli_version,
                        "sha256": document_sha256(cli_entry),
                    },
                    "cli_package_json": {
                        "logical_path": (TOOLCHAIN / "node_modules/@tiangong-lca/cli/package.json").as_posix(),
                        "sha256": document_sha256(cli_pkg_path),
                    },
                    "sdk_package_json": {
                        "logical_path": (TOOLCHAIN / "node_modules/@tiangong-lca/tidas-sdk/package.json").as_posix(),
                        "package": "@tiangong-lca/tidas-sdk",
                        "version": live_sdk_version,
                        "sha256": document_sha256(sdk_pkg_path),
                    },
                    "node_binary": {
                        "logical_path": (NODE_TOOLCHAIN / NODE_BIN).as_posix(),
                        "version": live_node_version,
                        "sha256": document_sha256(node_bin),
                    },
                }

    live_core_manifest: dict[str, Any] = {
        "schema": manifest.get("schema"),
        "cli_version": live_cli_version,
        "sdk_version": live_sdk_version,
        "node_version": live_node_version,
        "upstream_provenance": {
            "workbench_repository": upstream_sources.get("workbench_repository"),
            "workbench_commit": upstream_sources.get("workbench_commit"),
            "workbench_commit_short": upstream_sources.get("workbench_commit_short"),
            "workbench_unified_overlay_commit": upstream_sources.get("workbench_unified_overlay_commit"),
            "skills_lock": upstream_sources.get("skills_lock"),
        },
        "runtime_digests": runtime_digests,
        "domain_assets_manifest": {
            "path": "domain/assets.json",
            "sha256": assets_check["manifest_sha256"],
            "asset_count": assets_check["asset_count"],
            "verified": bool(assets_check["ok"]),
        },
        "skills": {
            "total_count": len(skill_names),
            "stock_count": len(stock_skills),
            "workflow_skills": sorted(TIANGONG_WORKFLOW_SKILLS),
            "excluded_upstream_skills": list(EXCLUDED_UPSTREAM_SKILLS),
            "provenance_path": "domain/skills/UPSTREAM_PROVENANCE.json",
            "provenance_sha256": provenance_sha,
            "trees": skill_trees,
        },
        "domain_docs": domain_docs,
        "domain_guidance": domain_guidance,
        "domain_guardrails": {
            "files": domain_guardrails,
            "ef31_index_mounted_in_workspace": False,
        },
        "tools_ts": tools_ts,
        "tools_skill_cli": tools_skill_cli,
        "tools_workspace": tools_workspace,
        "invariants": {
            "zero_python_files_under_tools": len(tools_py) == 0,
            "pure_ts_lca_cow_shim": True,
            "remote_mutations_disabled": True,
            "personal_paths_absent": True,
        },
    }
    recomputed_live_sha = digest(live_core_manifest)
    if recomputed_live_sha != recorded:
        errors.append(f"live method_sha256 drift: recomputed={recomputed_live_sha} != recorded={recorded}")

    return {
        "ok": not errors,
        "recomputed_method_sha256": recomputed_live_sha,
        "manifest_self_sha256": manifest_self_sha,
        "recorded_method_sha256": recorded,
        "cli_version": live_cli_version,
        "sdk_version": live_sdk_version,
        "node_version": live_node_version,
        "skills_total_count": len(skill_names),
        "skills_stock_count": len(stock_skills),
        "assets_check": assets_check,
        "errors": errors,
    }


def recompute_rubric_bank_sha256(
    manifest: Mapping[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    verify_cards: bool = True,
) -> dict[str, Any]:
    """Validate all 32 rubric cards and recompute Phase 5 ``rubric_bank_sha256``."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)
    errors: list[str] = []
    entries = manifest.get("commissions")
    if not isinstance(entries, list) or not entries:
        return {
            "ok": False,
            "recomputed_rubric_bank_sha256": None,
            "recorded_rubric_bank_sha256": manifest.get("rubric_bank_sha256"),
            "validated_count": 0,
            "errors": ["rubric_freeze_manifest.commissions missing or empty"],
        }

    recomputed_entries: list[dict[str, Any]] = []
    validated_count = 0
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            errors.append(f"commissions[{idx}] is not an object")
            continue
        cid = str(entry.get("commission_id") or "")
        recorded_sha = str(entry.get("rubric_sha256") or "")
        recorded_raw_digest = str(entry.get("raw_request_digest") or "")

        card_sha = recorded_sha
        card_raw_digest = recorded_raw_digest
        if verify_cards:
            rel = str(entry.get("rubric_relpath") or f"runs/benchmark_v2/phase5/rubrics/{cid}.json")
            card_path = _resolve_phase_file(rel, repo_root=repo_root, benchmark_root=broot)
            card, load_err = _load_json_safe(card_path)
            if load_err or card is None:
                errors.append(f"{cid}: cannot load rubric card ({load_err})")
            else:
                vres = validate_rubric_card(card, raise_on_error=False)
                if not vres["ok"]:
                    errors.append(f"{cid}: validate_rubric_card failed ({len(vres['errors'])} error(s))")
                else:
                    validated_count += 1
                live_sha = rubric_sha256(card)
                if live_sha != recorded_sha:
                    errors.append(f"{cid}: rubric_sha256 drift ({live_sha[:12]} != {recorded_sha[:12]})")
                card_sha = live_sha
                card_raw_digest = str((card.get("task_objective") or {}).get("raw_request_digest") or "")
                if card_raw_digest != recorded_raw_digest:
                    errors.append(f"{cid}: rubric raw_request_digest mismatch")

        recomputed_entries.append(
            {
                "commission_id": cid,
                "rubric_sha256": card_sha,
                "raw_request_digest": card_raw_digest,
            }
        )

    recomputed = digest(
        {
            "schema": manifest.get("schema"),
            "dataset_sha256": manifest.get("dataset_sha256"),
            "commissions": recomputed_entries,
        }
    )
    recorded = str(manifest.get("rubric_bank_sha256") or "")
    if recomputed != recorded:
        errors.append(f"rubric_bank_sha256 mismatch: recomputed={recomputed} != recorded={recorded}")

    return {
        "ok": not errors,
        "recomputed_rubric_bank_sha256": recomputed,
        "recorded_rubric_bank_sha256": recorded,
        "validated_count": validated_count,
        "total_commissions": len(recomputed_entries),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 1. Frozen Phase 7 Experiment Protocol Generator
# ---------------------------------------------------------------------------


def build_paired_schedule(
    commissions: Sequence[Mapping[str, Any]],
    rubric_sha_by_cid: Mapping[str, str],
    *,
    seed: str = PAIRED_ORDER_SEED,
    matched_window_max_skew_minutes: int = 30,
) -> dict[str, Any]:
    """Deterministically shuffle commissions into execution order 1..32 with balanced 16/16 (4/4 per class) arm order."""
    by_class: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in commissions:
        cls_code = str(row["class_code"])
        by_class[cls_code].append(row)

    for cls_code in EXPECTED_CLASS_CODES:
        if len(by_class[cls_code]) != 8:
            raise ValueError(f"Expected 8 commissions in class {cls_code}, got {len(by_class[cls_code])}")
    if len(commissions) != 32:
        raise ValueError(f"Expected 32 formal commissions, got {len(commissions)}")

    # Deterministically assign balanced 4/4 arm order within each 8-task class.
    arm_order_by_cid: dict[str, list[str]] = {}
    per_class_first_arm_counts: dict[str, dict[str, int]] = {}
    for cls_code in EXPECTED_CLASS_CODES:
        ranked = sorted(
            by_class[cls_code],
            key=lambda r: (
                _sha256_str(f"{seed}:arm_order:{cls_code}:{r['commission_id']}"),
                str(r["commission_id"]),
            ),
        )
        half = len(ranked) // 2
        counts = {"Generic-Native": 0, "TianGong-Native": 0}
        for idx, row in enumerate(ranked):
            cid = str(row["commission_id"])
            if idx < half:
                order = ["Generic-Native", "TianGong-Native"]
            else:
                order = ["TianGong-Native", "Generic-Native"]
            arm_order_by_cid[cid] = order
            counts[order[0]] += 1
        per_class_first_arm_counts[cls_code] = counts

    # Deterministically shuffle all 32 commissions into execution order 1..32.
    ordered_commissions = sorted(
        commissions,
        key=lambda r: (
            _sha256_str(f"{seed}:execution_order:{r['commission_id']}"),
            str(r["commission_id"]),
        ),
    )

    first_arm_counts = {"Generic-Native": 0, "TianGong-Native": 0}
    entries: list[dict[str, Any]] = []
    for exec_idx, row in enumerate(ordered_commissions, start=1):
        cid = str(row["commission_id"])
        arm_order = arm_order_by_cid[cid]
        first_arm, second_arm = arm_order[0], arm_order[1]
        first_arm_counts[first_arm] += 1
        entries.append(
            {
                "execution_order": exec_idx,
                "commission_id": cid,
                "class_code": str(row["class_code"]),
                "task_class": str(row["task_class"]),
                "raw_request_digest": str(row["raw_request_digest"]),
                "rubric_sha256": str(rubric_sha_by_cid[cid]),
                "arm_order": list(arm_order),
                "first_arm": first_arm,
                "second_arm": second_arm,
                "matched_window_max_skew_minutes": matched_window_max_skew_minutes,
                "pair_run_slots": [f"{cid}::{first_arm}", f"{cid}::{second_arm}"],
            }
        )

    return {
        "seed": seed,
        "algorithm": "sha256_deterministic_stratified_paired_balance_v2",
        "matched_window_max_skew_minutes": matched_window_max_skew_minutes,
        "total_commissions": len(entries),
        "total_paired_runs": len(entries) * 2,
        "first_arm_counts": first_arm_counts,
        "per_class_first_arm_counts": per_class_first_arm_counts,
        "entries": entries,
    }


def build_human_audit_plan(
    commissions: Sequence[Mapping[str, Any]],
    rubric_sha_by_cid: Mapping[str, str],
    *,
    seed: str = HUMAN_AUDIT_SEED,
    random_audit_count: int = 7,
) -> dict[str, Any]:
    """Pre-select a deterministic stratified 20% random human audit set (7 of 32) + 100% severe/dispute rule."""
    if len(commissions) != 32:
        raise ValueError(f"Expected 32 formal commissions, got {len(commissions)}")
    if random_audit_count != 7:
        raise ValueError(f"Frozen Phase 7 human audit requires 7 of 32 commissions (~20%), got {random_audit_count}")

    by_class: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in commissions:
        by_class[str(row["class_code"])].append(row)

    # Stratify 7 commissions across 4 classes (2, 2, 2, 1) deterministically from seed.
    class_priority = sorted(
        EXPECTED_CLASS_CODES,
        key=lambda c: (_sha256_str(f"{seed}:class_quota:{c}"), c),
    )
    quotas: dict[str, int] = {c: 2 for c in class_priority[:3]}
    quotas[class_priority[3]] = 1

    selected_rows: list[Mapping[str, Any]] = []
    per_class_counts: dict[str, int] = {}
    for cls_code in EXPECTED_CLASS_CODES:
        ranked = sorted(
            by_class[cls_code],
            key=lambda r: (
                _sha256_str(f"{seed}:select:{cls_code}:{r['commission_id']}"),
                str(r["commission_id"]),
            ),
        )
        chosen = ranked[: quotas[cls_code]]
        per_class_counts[cls_code] = len(chosen)
        selected_rows.extend(chosen)

    selected_rows.sort(key=lambda r: str(r["commission_id"]))
    selected_entries = [
        {
            "commission_id": str(r["commission_id"]),
            "class_code": str(r["class_code"]),
            "task_class": str(r["task_class"]),
            "raw_request_digest": str(r["raw_request_digest"]),
            "rubric_sha256": str(rubric_sha_by_cid[str(r["commission_id"])]),
            "selection_reason": "preselected_stratified_20pct_random_audit",
        }
        for r in selected_rows
    ]

    return {
        "seed": seed,
        "algorithm": "sha256_deterministic_stratified_20pct_audit_v2",
        "random_audit_rate_target": 0.20,
        "random_audit_count": len(selected_entries),
        "random_audit_fraction": round(len(selected_entries) / len(commissions), 6),
        "stratified_per_class_counts": per_class_counts,
        "preselected_commission_ids": [e["commission_id"] for e in selected_entries],
        "preselected_commissions": selected_entries,
        "mandatory_audit_rate": 1.0,
        "mandatory_audit_triggers": [
            "severe_misdelivery",
            "judge_or_human_dispute",
            "unresolved_judge",
        ],
        "blinding_required": True,
        "note": (
            "100% of severe_misdelivery cases, judge/human disputes, and unresolved_judge outcomes "
            "receive mandatory blinded human expert audit in addition to the pre-selected 7/32 (~21.9%) "
            "stratified random audit cohort."
        ),
    }


def compute_protocol_sha256(protocol: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 over a frozen experiment protocol excluding ``protocol_sha256``."""
    core = {k: v for k, v in protocol.items() if k != "protocol_sha256"}
    return digest(core)


def build_frozen_experiment_protocol(
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    output_path: Path | None = None,
    frozen_at_utc: str = PROTOCOL_FROZEN_AT_UTC,
    verify_live_digests: bool = True,
    verify_runtime_binaries: bool = True,
) -> dict[str, Any]:
    """Build (and optionally persist) the cryptographically bound, hard-locked Phase 7 protocol."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)

    p3_manifest, p3_err = _load_json_safe(broot / "phase3" / "method_fingerprint_manifest.json")
    if p3_err or p3_manifest is None:
        raise ValueError(f"Cannot load Phase 3 method_fingerprint_manifest.json: {p3_err}")

    p4_catalog, p4_err = _load_json_safe(broot / "phase4" / "formal_dataset_catalog.json")
    if p4_err or p4_catalog is None:
        raise ValueError(f"Cannot load Phase 4 formal_dataset_catalog.json: {p4_err}")

    p5_manifest, p5_err = _load_json_safe(broot / "phase5" / "rubric_freeze_manifest.json")
    if p5_err or p5_manifest is None:
        raise ValueError(f"Cannot load Phase 5 rubric_freeze_manifest.json: {p5_err}")

    assets_path = repo_root / "domain" / "assets.json"
    if not assets_path.is_file():
        raise FileNotFoundError("domain/assets.json missing")
    assets_manifest_sha256 = document_sha256(assets_path)

    if verify_live_digests:
        ds_check = recompute_dataset_sha256(p4_catalog, repo_root=repo_root, benchmark_root=broot, verify_files=True)
        if not ds_check["ok"]:
            raise ValueError(f"Phase 4 dataset digest verification failed: {ds_check['errors'][:5]}")
        meth_check = recompute_method_sha256(
            p3_manifest,
            repo_root=repo_root,
            verify_live_files=True,
            verify_runtime_binaries=verify_runtime_binaries,
        )
        if not meth_check["ok"]:
            raise ValueError(f"Phase 3 method digest verification failed: {meth_check['errors'][:5]}")
        rub_check = recompute_rubric_bank_sha256(p5_manifest, repo_root=repo_root, benchmark_root=broot, verify_cards=True)
        if not rub_check["ok"]:
            raise ValueError(f"Phase 5 rubric bank digest verification failed: {rub_check['errors'][:5]}")

    dataset_sha256 = str(p4_catalog["dataset_sha256"])
    method_sha256 = str(p3_manifest["method_sha256"])
    rubric_bank_sha256 = str(p5_manifest["rubric_bank_sha256"])

    if str(p5_manifest.get("dataset_sha256") or "") != dataset_sha256:
        raise ValueError("Phase 5 rubric_freeze_manifest dataset_sha256 does not match Phase 4 catalog")

    p4_snap = p4_catalog.get("snapshot_pointer") or {}
    p5_snap = p5_manifest.get("snapshot_pointer") or {}
    snapshot_sqlite_sha256 = str(p4_snap.get("sqlite_sha256") or "")
    if not _SHA256_RE.fullmatch(snapshot_sqlite_sha256):
        raise ValueError("Invalid snapshot_pointer.sqlite_sha256 in Phase 4 catalog")
    if str(p5_snap.get("sqlite_sha256") or "") != snapshot_sqlite_sha256:
        raise ValueError("Phase 4 and Phase 5 snapshot_pointer.sqlite_sha256 disagree")

    # Read-only verification of snapshot metadata files when snapshot directory is present on disk.
    snap_rel = str(p4_snap.get("snapshot_relpath") or "")
    if verify_live_digests and snap_rel:
        snap_dir = repo_root / snap_rel
        if snap_dir.is_dir():
            base_manifest_path = snap_dir / "BASE_MANIFEST.json"
            root_sha_path = snap_dir / "ROOT_SHA256.json"
            sqlite_path = snap_dir / "lci_store.sqlite"
            if base_manifest_path.is_file() and document_sha256(base_manifest_path) != str(p4_snap.get("base_manifest_sha256") or ""):
                raise ValueError("Read-only snapshot BASE_MANIFEST.json SHA-256 drift detected")
            if root_sha_path.is_file() and p4_snap.get("root_sha256_file_sha256"):
                if document_sha256(root_sha_path) != str(p4_snap.get("root_sha256_file_sha256")):
                    raise ValueError("Read-only snapshot ROOT_SHA256.json SHA-256 drift detected")
            if sqlite_path.is_file() and p4_snap.get("sqlite_bytes"):
                if sqlite_path.stat().st_size != int(p4_snap["sqlite_bytes"]):
                    raise ValueError("Read-only snapshot lci_store.sqlite byte size drift detected")

    commissions = p4_catalog["commissions"]
    rubric_sha_by_cid = {str(e["commission_id"]): str(e["rubric_sha256"]) for e in p5_manifest["commissions"]}

    paired_schedule = build_paired_schedule(
        commissions,
        rubric_sha_by_cid,
        seed=PAIRED_ORDER_SEED,
        matched_window_max_skew_minutes=30,
    )
    human_audit_plan = build_human_audit_plan(
        commissions,
        rubric_sha_by_cid,
        seed=HUMAN_AUDIT_SEED,
        random_audit_count=7,
    )

    core_protocol: dict[str, Any] = {
        "schema": PROTOCOL_SCHEMA,
        "protocol_version": PROTOCOL_VERSION,
        "frozen_at_utc": frozen_at_utc,
        # HARD LOCK — Phase 7 MUST NOT execute without explicit separate signed user authorization.
        "authorized": False,
        "phase7_status": PHASE7_LOCKED_STATUS,
        "authorization_record": None,
        "bindings": {
            "dataset_sha256": dataset_sha256,
            "method_sha256": method_sha256,
            "rubric_bank_sha256": rubric_bank_sha256,
            "assets_manifest_sha256": assets_manifest_sha256,
            "snapshot_sqlite_sha256": snapshot_sqlite_sha256,
            "snapshot_id": str(p4_snap.get("snapshot_id") or ""),
            "snapshot_root_sha256": str(p4_snap.get("root_sha256") or ""),
            "snapshot_base_manifest_sha256": str(p4_snap.get("base_manifest_sha256") or ""),
            "initial_db_sha256": str(p5_manifest.get("initial_db_sha256") or ""),
            "cli_version": str(p3_manifest.get("cli_version") or EXPECTED_CLI_VERSION),
            "sdk_version": str(p3_manifest.get("sdk_version") or EXPECTED_SDK_VERSION),
            "node_version": str(p3_manifest.get("node_version") or EXPECTED_NODE_VERSION),
        },
        "arms": [
            dict(EXPECTED_ARM_SPECS["Generic-Native"]),
            dict(EXPECTED_ARM_SPECS["TianGong-Native"]),
        ],
        "scope": {
            "independent_commissions": 32,
            "arms": 2,
            "formal_author_runs": 64,
            "max_single_blind_judge_reviews": 64,
            "guidance_ablations": 0,
            "routine_dual_judge_runs": 0,
            "model_selection_pilot_runs": 0,
            "class_counts": {"A": 8, "B": 8, "C": 8, "D": 8},
        },
        "paired_schedule": paired_schedule,
        "budget_envelope": {
            "max_wall_clock_sec": 1800,
            "max_tokens_per_attempt": 400000,
            "max_research_requests": 120,
            "max_research_bytes": 52428800,
            "formal_attempts_per_commission": 1,
            "autonomous_self_checks_permitted_within_budget": True,
            "symmetric_across_arms": True,
        },
        "recovery_policy": {
            "task_difficulty_or_model_error_retry_permitted": False,
            "eligible_infra_failure_classes": [
                "host_process_crash",
                "api_5xx_or_rate_limit_outage",
                "seatbelt_or_os_fault",
                "research_proxy_crash",
            ],
            "requires_host_verification": True,
            "max_infra_recoveries_per_slot": 1,
            "archive_all_attempts_including_failed_and_timed_out": True,
            "include_failed_and_timed_out_in_cost_per_effective_delivery": True,
            "silent_drop_forbidden": True,
            "note": (
                "ONLY host-verified infrastructure failures (process crash, API 5xx/rate-limit outage, "
                "Seatbelt/OS fault, research proxy crash) qualify for logged recovery. Task difficulty, "
                "modeling error, or agent-loop timeout NEVER triggers retry. All attempts (including failed "
                "and timed-out attempts) are archived and included in cost_per_effective_delivery."
            ),
        },
        "cost_accounting": {
            "required_fields": list(COST_METRIC_FIELDS),
            "separate_subscription_cash_from_api_equivalent": True,
            "tracked_stages": ["author", "judge", "human_audit"],
            "granularity": "per_stage_and_per_attempt_including_failures",
            "cost_per_effective_delivery_numerator": "cumulative_cost_across_all_attempts_including_failed_and_timed_out",
            "cost_per_effective_delivery_denominator": "effective_delivery_count_on_production_commissions",
        },
        "judge_protocol": {
            "mode": "single_blinded_cross_family",
            "backend": JUDGE_BACKENDS[DEFAULT_JUDGE_BACKEND].name,
            "model": JUDGE_BACKENDS[DEFAULT_JUDGE_BACKEND].default_model,
            "effort": JUDGE_BACKENDS[DEFAULT_JUDGE_BACKEND].default_effort,
            "reviewer_family": JUDGE_BACKENDS[DEFAULT_JUDGE_BACKEND].reviewer_family,
            "prompt_version": JUDGE_V2_PROMPT_VERSION,
            "prompt_sha256": JUDGE_V2_PROMPT_SHA256,
            "per_attempt_timeout_sec": DEFAULT_JUDGE_TIMEOUT_SECONDS,
            "max_workers": 2,
            "seatbelt_required": True,
            "author_family_excluded": "openai",
            "allowed_judge_families": ["anthropic", "google"],
            "max_reviews": 64,
            "routine_dual_judge_runs": 0,
            "hash_binding_required": [
                "packet_sha256",
                "submission_bundle_sha256",
                "rubric_sha256",
            ],
            "blinding_leaks_allowed": 0,
            "questions": [
                "q1_evidence_and_scope",
                "q2_quantities_and_allocation",
                "q3_material_errors_or_omissions",
            ],
            "verdict_values": ["VALID", "INVALID", "INSUFFICIENT"],
        },
        "human_audit_plan": human_audit_plan,
        "statistical_analysis": {
            "statistical_unit": "commission",
            "paired_table_format": "2x2",
            "primary_hypothesis_test": "exact_two_sided_mcnemar",
            "paired_ci_method": "newcombe_method_10_95pct",
            "paired_ci_level": 0.95,
            "primary_metrics": [
                "effective_delivery_rate",
                "severe_misdelivery_rate",
                "cost_per_effective_delivery",
            ],
            "explicit_non_silent_reporting": [
                "unresolved_judge",
                "infra_failure",
                "unpaired",
                "incompatible",
                "intent_to_treat_sensitivity",
            ],
            "per_class_slice_n": 8,
            "per_class_interpretation_rule": "descriptive_only_no_confirmatory_claims",
            "report_track_excluded_from_production_edr": True,
        },
    }
    protocol = {**core_protocol, "protocol_sha256": compute_protocol_sha256(core_protocol)}

    if output_path is not None:
        atomic_write_json(Path(output_path), protocol)

    return protocol


# ---------------------------------------------------------------------------
# 2. Comprehensive Leakage & Blinding Audit
# ---------------------------------------------------------------------------


def _find_hidden_keys(obj: Any, prefix: str = "$") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            k_str = str(k)
            child = f"{prefix}.{k_str}"
            if k_str.casefold() in _HIDDEN_GATE3_KEYS:
                hits.append(child)
            hits.extend(_find_hidden_keys(v, child))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_find_hidden_keys(item, f"{prefix}[{idx}]"))
    return hits


def _scan_text_for_leaks(
    text: str,
    relpath: str,
    *,
    strict_security_tokens: bool,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Scan file content for personal paths, secrets, Feishu URLs, and forbidden security tokens.

    Returns ``(violations, allowlisted_mentions)``.
    """
    violations: list[dict[str, str]] = []
    allowlisted_mentions: list[dict[str, str]] = []

    if _PERSONAL_PATH_RE.search(text):
        violations.append(
            {
                "rule": "personal_path_leak",
                "path": relpath,
                "detail": "detected personal home/user filesystem path",
            }
        )
    if _SECRET_RE.search(text):
        violations.append(
            {
                "rule": "secret_or_api_key_leak",
                "path": relpath,
                "detail": "detected credential, API key, bearer token, or private key material",
            }
        )
    if _FEISHU_LINK_RE.search(text):
        violations.append(
            {
                "rule": "feishu_link_leak",
                "path": relpath,
                "detail": "detected Feishu/Lark URL link",
            }
        )

    allowed_tokens = set() if strict_security_tokens else set(_ALLOWLISTED_SECURITY_SPEC_MENTIONS.get(relpath, ()))
    token_checks = (
        ("host_control_dir_marker", _BENCH_CONTROL_RE, "host control directory marker"),
        ("private_eval_zone_marker", _PRIVATE_EVAL_RE, "private evaluation directory marker"),
        ("ef31_protected_index_marker", _EF31_INDEX_RE, "EF 3.1 protected UUID family index filename"),
    )
    for token_id, pattern, desc in token_checks:
        if pattern.search(text):
            if token_id in allowed_tokens:
                allowlisted_mentions.append(
                    {
                        "token": token_id,
                        "path": relpath,
                        "reason": "host_security_spec_or_ts_guard_denylist",
                    }
                )
            else:
                violations.append(
                    {
                        "rule": f"{token_id}_leak",
                        "path": relpath,
                        "detail": f"unexpected reference to {desc}",
                    }
                )

    return violations, allowlisted_mentions


def _audit_guardrail_purification_local(repo_root: Path) -> dict[str, Any]:
    issues: list[str] = []
    fg_path = repo_root / "domain" / "guardrails" / "flow-guardrails.json"
    pol_path = repo_root / "domain" / "guardrails" / "policy.json"
    if not fg_path.is_file():
        issues.append("domain/guardrails/flow-guardrails.json missing")
        fg_doc: dict[str, Any] = {}
    else:
        fg_doc = json.loads(fg_path.read_text(encoding="utf-8"))
    if not pol_path.is_file():
        issues.append("domain/guardrails/policy.json missing")
        pol_text = ""
        pol_doc: dict[str, Any] = {}
    else:
        pol_text = pol_path.read_text(encoding="utf-8")
        pol_doc = json.loads(pol_text)

    if fg_doc.get("rule_scope") != "universal_scientific_guardrails_only":
        issues.append("flow-guardrails.json missing universal rule_scope")
    if pol_doc.get("rule_scope") != "universal_scientific_guardrails_only":
        issues.append("policy.json missing universal rule_scope")
    for field in (
        "banned_generic_waste_prefixes",
        "banned_generic_waste_uuids",
        "forbidden_held_m3_flows",
        "poisoned_providers",
        "excluded_flows",
    ):
        if fg_doc.get(field):
            issues.append(f"flow-guardrails.json contains non-empty {field}")
    if BANNED_GENERIC_WASTE_UUIDS or BANNED_GENERIC_WASTE_PREFIXES:
        issues.append("flow_registry.py defines non-empty hardcoded banned waste constants")
    if repo_root.resolve() == REPO_ROOT.resolve():
        loaded = load_flow_guardrails(repo_root)
        for key in (
            "banned_generic_waste_prefixes",
            "banned_generic_waste_uuids",
            "held_m3_keys",
            "held_m3_uuids",
            "poisoned_flows",
            "poisoned_entities",
            "excluded_flow_keys",
            "excluded_flow_uuids",
        ):
            if loaded.get(key):
                issues.append(f"load_flow_guardrails() returns non-empty {key}")

    for label, text in (
        ("domain/guardrails/flow-guardrails.json", json.dumps(fg_doc)),
        ("domain/guardrails/policy.json", pol_text),
    ):
        if match := _CASE_RESIDUAL_RE.search(text):
            issues.append(f"{label} retains case-specific token: {match.group(0)}")
    return {"ok": not issues, "issues": issues}


def render_leakage_and_blinding_audit_markdown(audit: Mapping[str, Any]) -> str:
    """Render human-readable Markdown summary for ``leakage_and_blinding_audit.md``."""
    checks = audit["checks"]
    status_str = "PASS" if audit["ok"] else "FAIL"
    lines = [
        "# Phase 6 — Comprehensive Leakage & Blinding Audit",
        "",
        f"- **Schema**: `{audit['schema']}`",
        f"- **Overall Verdict**: **{status_str}** (`violation_count={audit['violation_count']}`)",
        f"- **Files Scanned**: `{audit['files_scanned']}`",
        "",
        "## Audit Check Matrix",
        "",
        "| Check | Status | Details |",
        "|---|---|---|",
        f"| Zero Python files under `tools/` | {'PASS' if checks['zero_python_under_tools']['ok'] else 'FAIL'} | `{checks['zero_python_under_tools']['python_file_count']}` `.py` files |",
        f"| Personal path & secret & Feishu-URL hygiene | {'PASS' if checks['content_hygiene']['ok'] else 'FAIL'} | personal=`{checks['content_hygiene']['personal_path_leaks']}`, secrets=`{checks['content_hygiene']['secret_leaks']}`, feishu_urls=`{checks['content_hygiene']['feishu_link_leaks']}`, forbidden_tokens=`{checks['content_hygiene']['forbidden_token_leaks']}` |",
        f"| 32/32 `public_goal.json` clean-intake gate | {'PASS' if checks['public_goal_clean_intake']['ok'] else 'FAIL'} | `{checks['public_goal_clean_intake']['passed_count']}/{checks['public_goal_clean_intake']['total_count']}` passed `verify_author_workspace_clean()` |",
        f"| 32/32 stripped rubric blinding & hidden-key guard | {'PASS' if checks['stripped_rubric_blinding']['ok'] else 'FAIL'} | `{checks['stripped_rubric_blinding']['clean_count']}/{checks['stripped_rubric_blinding']['total_count']}` clean (`blinding_leaks={checks['stripped_rubric_blinding']['blinding_leaks']}`, `hidden_key_leaks={checks['stripped_rubric_blinding']['hidden_key_leaks']}`) |",
        f"| Zero quarantine / prior-nomination / CASE / Set A+B overlap | {'PASS' if checks['exposure_overlap']['ok'] else 'FAIL'} | `{checks['exposure_overlap']['overlap_count']}` overlaps across `{checks['exposure_overlap']['total_commissions_checked']}` formal+reserve commissions |",
        f"| Zero future versions in Class D | {'PASS' if checks['class_d_future_versions']['ok'] else 'FAIL'} | `{checks['class_d_future_versions']['future_versions_detected']}` future versions across `{checks['class_d_future_versions']['selected_class_d_verified']}/8` Class D commissions |",
        f"| Host-only rubric schema & asset manifest integrity | {'PASS' if checks['assets_and_guardrails']['ok'] else 'FAIL'} | `asset_count={checks['assets_and_guardrails']['asset_count']}`, `rubric_schema_excluded={checks['assets_and_guardrails']['rubric_schema_excluded']}`, `ef31_excluded={checks['assets_and_guardrails']['ef31_excluded']}`, `guardrail_purification={checks['assets_and_guardrails']['guardrail_purification_ok']}` |",
        "",
    ]
    if audit["allowlisted_host_spec_mentions"]:
        lines.extend(
            [
                "## Transparent Host-Side Security Spec / TS Guard Mentions (Non-Leaks)",
                "",
                "The following host-side architecture specifications and TypeScript denylist guards explicitly name blocked directories/files as part of security enforcement (zero payloads or workspace mounts exposed):",
                "",
            ]
        )
        for item in audit["allowlisted_host_spec_mentions"]:
            lines.append(f"- `{item['path']}` (`{item['token']}` — {item['reason']})")
        lines.append("")

    if audit["violations"]:
        lines.extend(["## Violations Detected", ""])
        for v in audit["violations"]:
            lines.append(f"- **[{v['rule']}]** `{v['path']}`: {v['detail']}")
        lines.append("")
    else:
        lines.extend(["## Violations Detected", "", "None (`0` violations).", ""])

    return "\n".join(lines)


def run_leakage_and_blinding_audit(
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    output_dir: Path | None = None,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Run comprehensive Phase 6 leakage, blinding, overlap, and hygiene audit."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)
    out_dir = Path(output_dir).resolve() if output_dir is not None else (broot / "phase6")

    violations: list[dict[str, str]] = []
    allowlisted_mentions: list[dict[str, str]] = []
    files_scanned = 0

    # 1. Zero .py files under tools/
    tools_dir = repo_root / "tools"
    tools_py_files = (
        sorted(
            p.relative_to(repo_root).as_posix()
            for p in tools_dir.rglob("*.py")
            if p.is_file() and "node_modules" not in p.parts
        )
        if tools_dir.is_dir()
        else []
    )
    for py_rel in tools_py_files:
        violations.append(
            {
                "rule": "python_file_under_tools",
                "path": py_rel,
                "detail": "Python file forbidden under tools/ (pure TypeScript / Node 24 CLI policy)",
            }
        )

    # 2. Scan Phase 0-6 deliverables, domain/assets.json, domain/guardrails/, and tools/
    strict_prefixes = (
        "runs/benchmark_v2/phase0/sample_clean_workspace/",
        "runs/benchmark_v2/phase4/",
        "runs/benchmark_v2/phase5/",
        "runs/benchmark_v2/phase6/",
        "domain/assets.json",
        "domain/guardrails/",
    )
    scan_targets: list[tuple[Path, str, bool]] = []

    for phase_num in range(7):
        pdir = broot / f"phase{phase_num}"
        if not pdir.is_dir():
            continue
        for fpath in sorted(pdir.rglob("*")):
            if fpath.name == ".DS_Store":
                continue
            rel_parts = set(fpath.relative_to(broot).parts)
            logical_rel = f"runs/benchmark_v2/{fpath.relative_to(broot).as_posix()}"
            if ".bench_control" in rel_parts or "private_eval" in rel_parts or EF31_INDEX_NAME in fpath.name:
                violations.append(
                    {
                        "rule": "forbidden_artifact_path",
                        "path": logical_rel,
                        "detail": "forbidden protected file or directory present inside phase deliverables",
                    }
                )
            if not fpath.is_file():
                continue
            # Avoid scanning our own audit/checklist files during generation to prevent self-recursion.
            if phase_num == 6 and fpath.name in {
                "leakage_and_blinding_audit.json",
                "leakage_and_blinding_audit.md",
                "g1_g8_release_checklist.json",
                "g1_g8_release_checklist.md",
            }:
                continue
            is_strict = logical_rel.startswith(strict_prefixes)
            scan_targets.append((fpath, logical_rel, is_strict))

    for rel_file in (
        "domain/assets.json",
        "domain/guardrails/flow-guardrails.json",
        "domain/guardrails/policy.json",
    ):
        fp = repo_root / rel_file
        if fp.is_file():
            scan_targets.append((fp, rel_file, True))

    if tools_dir.is_dir():
        for fpath in sorted(tools_dir.rglob("*")):
            if (
                not fpath.is_file()
                or fpath.is_symlink()
                or {"node_modules", "__pycache__"}.intersection(fpath.parts)
                or fpath.name == ".DS_Store"
                or fpath.name.endswith(".tsbuildinfo")
            ):
                continue
            rel = fpath.relative_to(repo_root).as_posix()
            scan_targets.append((fpath, rel, False))

    hygiene_counts = Counter()
    for fpath, logical_rel, is_strict in scan_targets:
        files_scanned += 1
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            violations.append({"rule": "unreadable_file", "path": logical_rel, "detail": str(exc)})
            continue
        f_violations, f_allowed = _scan_text_for_leaks(text, logical_rel, strict_security_tokens=is_strict)
        allowlisted_mentions.extend(f_allowed)
        for v in f_violations:
            violations.append(v)
            hygiene_counts[v["rule"]] += 1

    # 3. Verify 32/32 public_goal.json pass verify_author_workspace_clean()
    catalog_path = broot / "phase4" / "formal_dataset_catalog.json"
    catalog, cat_err = _load_json_safe(catalog_path)
    sigs_path = broot / "dev_eval_reference" / "supplemented_signatures.json"
    sigs, sigs_err = _load_json_safe(sigs_path)

    pg_total = 0
    pg_passed = 0
    pg_failures: list[dict[str, Any]] = []
    if cat_err or catalog is None:
        violations.append({"rule": "missing_phase4_catalog", "path": "runs/benchmark_v2/phase4/formal_dataset_catalog.json", "detail": str(cat_err)})
    elif sigs_err or sigs is None:
        violations.append({"rule": "missing_phase0_signatures", "path": "runs/benchmark_v2/dev_eval_reference/supplemented_signatures.json", "detail": str(sigs_err)})
    else:
        for row in catalog.get("commissions") or []:
            cid = str(row.get("commission_id") or "")
            pg_total += 1
            pg_rel = str(row.get("public_goal_relpath") or f"runs/benchmark_v2/phase4/raw_commissions/{cid}/public_goal.json")
            pg_path = _resolve_phase_file(pg_rel, repo_root=repo_root, benchmark_root=broot)
            if not pg_path.is_file():
                pg_failures.append({"commission_id": cid, "error": "missing public_goal.json"})
                violations.append({"rule": "missing_public_goal", "path": pg_rel, "detail": f"{cid}: public_goal.json missing"})
                continue
            with tempfile.TemporaryDirectory(prefix="lci_p6_clean_") as td:
                shutil.copy2(pg_path, Path(td) / "public_goal.json")
                res = verify_author_workspace_clean(
                    Path(td),
                    sigs,
                    repo_root=repo_root,
                    workspace_label=f"phase4/raw_commissions/{cid}",
                )
            if res["passed"] and res["violation_count"] == 0:
                pg_passed += 1
            else:
                pg_failures.append({"commission_id": cid, "violations": res["violations"]})
                for v in res["violations"]:
                    violations.append(
                        {
                            "rule": f"clean_intake_{v['rule']}",
                            "path": pg_rel,
                            "detail": f"{cid}: {v['detail']}",
                        }
                    )
        if pg_total != 32:
            violations.append(
                {
                    "rule": "formal_commission_count_mismatch",
                    "path": "runs/benchmark_v2/phase4/formal_dataset_catalog.json",
                    "detail": f"expected 32 formal commissions, found {pg_total}",
                }
            )

    # 4. Scan all 32 stripped rubric cards via strip_rubric_hidden_checks() & check_judge_packet_blinding()
    rubric_manifest_path = broot / "phase5" / "rubric_freeze_manifest.json"
    rubric_manifest, rman_err = _load_json_safe(rubric_manifest_path)
    rubric_total = 0
    rubric_clean = 0
    rubric_blinding_leaks = 0
    rubric_hidden_key_leaks = 0
    if rman_err or rubric_manifest is None:
        violations.append({"rule": "missing_phase5_manifest", "path": "runs/benchmark_v2/phase5/rubric_freeze_manifest.json", "detail": str(rman_err)})
    else:
        for entry in rubric_manifest.get("commissions") or []:
            cid = str(entry.get("commission_id") or "")
            rubric_total += 1
            rel = str(entry.get("rubric_relpath") or f"runs/benchmark_v2/phase5/rubrics/{cid}.json")
            card_path = _resolve_phase_file(rel, repo_root=repo_root, benchmark_root=broot)
            card, cerr = _load_json_safe(card_path)
            if cerr or card is None:
                violations.append({"rule": "unreadable_rubric_card", "path": rel, "detail": str(cerr)})
                continue
            stripped = strip_rubric_hidden_checks(card)
            b_leaks = check_judge_packet_blinding(stripped)
            h_leaks = _find_hidden_keys(stripped)
            stripped_json = json.dumps(stripped, ensure_ascii=False, sort_keys=True)
            s_violations, _ = _scan_text_for_leaks(stripped_json, f"{rel}#stripped", strict_security_tokens=True)

            rubric_blinding_leaks += len(b_leaks)
            rubric_hidden_key_leaks += len(h_leaks)
            for leak in b_leaks:
                violations.append({"rule": "stripped_rubric_blinding_leak", "path": rel, "detail": f"{cid}: {leak}"})
            for hkey in h_leaks:
                violations.append({"rule": "stripped_rubric_hidden_key_leak", "path": rel, "detail": f"{cid}: hidden key retained at {hkey}"})
            violations.extend(s_violations)
            if not b_leaks and not h_leaks and not s_violations:
                rubric_clean += 1
        if rubric_total != 32:
            violations.append(
                {
                    "rule": "rubric_count_mismatch",
                    "path": "runs/benchmark_v2/phase5/rubric_freeze_manifest.json",
                    "detail": f"expected 32 rubric cards, found {rubric_total}",
                }
            )

    # 5. Verify 0 overlap between formal+reserve commissions and Phase 0 quarantine / prior nominations / CASE-001..006 / Set A+B
    overlaps: list[dict[str, Any]] = []
    total_checked_commissions = 0
    formal_independence_ok = True
    try:
        reg = load_exposure_exclusion_registry(
            phase0_dir=broot / "phase0",
            dev_ref_dir=broot / "dev_eval_reference",
            repo_root=repo_root,
        )
        formal_rows = list((catalog or {}).get("commissions") or [])
        reserve_csv = broot / "phase4" / "reserve_commissions.csv"
        reserve_rows: list[dict[str, str]] = []
        if reserve_csv.is_file():
            with reserve_csv.open(encoding="utf-8-sig", newline="") as fh:
                reserve_rows = list(csv.DictReader(fh))
        else:
            violations.append({"rule": "missing_reserve_csv", "path": "runs/benchmark_v2/phase4/reserve_commissions.csv", "detail": "reserve_commissions.csv missing"})

        all_rows: list[tuple[str, Mapping[str, Any]]] = [
            (str(r.get("commission_id") or ""), r) for r in formal_rows
        ] + [
            (str(r.get("reserve_id") or ""), r) for r in reserve_rows
        ]
        total_checked_commissions = len(all_rows)

        for cid, row in all_rows:
            orig = str(row.get("original_request_id") or "").strip()
            nd = str(row.get("near_duplicate_cluster_id") or "").strip()
            act = str(row.get("activity_cluster_id") or "").strip()
            pflow = str(row.get("primary_flow_uuid") or "").strip().lower()
            tproc = str(row.get("target_process_key") or "").strip()
            tproc_uuids = [u.lower() for u in UUID_RE.findall(tproc)]

            if orig and orig in reg["quarantined_task_ids"]:
                overlaps.append({"commission_id": cid, "kind": "phase0_dev_quarantined", "value": orig})
            if orig and (orig in reg["prior_nomination_v5_ids"] or orig in reg["prior_nomination_request_keys"]):
                overlaps.append({"commission_id": cid, "kind": "prior_nomination", "value": orig})
            if nd and nd in reg["quarantined_nd_clusters"]:
                overlaps.append({"commission_id": cid, "kind": "quarantined_near_duplicate_cluster", "value": nd})
            if act and act in reg["quarantined_activity_clusters"]:
                overlaps.append({"commission_id": cid, "kind": "quarantined_activity_cluster", "value": act})
            if pflow and pflow in reg["quarantined_flow_uuids"]:
                overlaps.append({"commission_id": cid, "kind": "quarantined_flow_uuid", "value": pflow})
            if pflow and pflow in reg["case_flow_uuids"]:
                overlaps.append({"commission_id": cid, "kind": "case_001_006_flow_uuid", "value": pflow})
            for u in tproc_uuids:
                if u in reg["case_process_uuids"]:
                    overlaps.append({"commission_id": cid, "kind": "case_001_006_process_uuid", "value": u})
                if u in reg["set_ab_episodes_by_uuid"]:
                    overlaps.append(
                        {
                            "commission_id": cid,
                            "kind": "set_ab_process_uuid",
                            "value": u,
                            "episodes": reg["set_ab_episodes_by_uuid"][u],
                        }
                    )
            if pflow and pflow in reg["set_ab_episodes_by_uuid"]:
                overlaps.append(
                    {
                        "commission_id": cid,
                        "kind": "set_ab_flow_uuid",
                        "value": pflow,
                        "episodes": reg["set_ab_episodes_by_uuid"][pflow],
                    }
                )

        # Pairwise independence across the 32 formal commissions.
        if formal_rows:
            unique_checks = (
                ("commission_id", [str(r.get("commission_id") or "") for r in formal_rows]),
                ("original_request_id", [str(r.get("original_request_id") or "") for r in formal_rows]),
                ("raw_request_digest", [str(r.get("raw_request_digest") or "") for r in formal_rows]),
                ("near_duplicate_cluster_id", [str(r.get("near_duplicate_cluster_id") or "") for r in formal_rows]),
                ("activity_cluster_id", [str(r.get("activity_cluster_id") or "") for r in formal_rows]),
                ("primary_flow_uuid", [str(r.get("primary_flow_uuid") or "").lower() for r in formal_rows if r.get("primary_flow_uuid")]),
                ("target_process_key", [str(r.get("target_process_key") or "") for r in formal_rows if r.get("target_process_key")]),
            )
            for field_name, vals in unique_checks:
                if len(set(vals)) != len(vals):
                    formal_independence_ok = False
                    violations.append(
                        {
                            "rule": "formal_independence_violation",
                            "path": "runs/benchmark_v2/phase4/formal_dataset_catalog.json",
                            "detail": f"duplicate {field_name} detected among formal commissions",
                        }
                    )

        for ov in overlaps:
            violations.append(
                {
                    "rule": "exposure_overlap",
                    "path": "runs/benchmark_v2/phase4/formal_dataset_catalog.json",
                    "detail": f"{ov['commission_id']}: overlaps {ov['kind']} ({ov['value']})",
                }
            )
    except Exception as exc:  # noqa: BLE001
        formal_independence_ok = False
        violations.append({"rule": "exposure_registry_error", "path": "runs/benchmark_v2/phase0", "detail": str(exc)})

    # 6. Verify 0 future versions in Class D
    future_audit_path = broot / "phase4" / "future_version_leakage_audit.json"
    future_audit, fa_err = _load_json_safe(future_audit_path)
    future_versions_detected = -1
    selected_class_d_verified = 0
    class_d_ok = False
    if fa_err or future_audit is None:
        violations.append({"rule": "missing_future_version_audit", "path": "runs/benchmark_v2/phase4/future_version_leakage_audit.json", "detail": str(fa_err)})
    else:
        future_versions_detected = int(future_audit.get("candidates_with_future_versions_detected", -1))
        repaired_detected = int(future_audit.get("candidates_with_repaired_outputs_in_snapshot", -1))
        class_d_entries = [
            e
            for e in (future_audit.get("entries") or [])
            if isinstance(e, Mapping) and str(e.get("phase4_disposition") or "").startswith("selected_formal:FORMAL-D-")
        ]
        for entry in class_d_entries:
            cid = str(entry.get("phase4_disposition", "")).split(":", 1)[-1]
            entry_clean = (
                entry.get("target_present_in_snapshot") is True
                and entry.get("zero_future_leakage_verified") is True
                and entry.get("future_versions_found") == []
                and entry.get("post_exclusion_future_versions_remaining") == []
                and entry.get("repaired_output_keys_in_snapshot") == []
                and entry.get("post_exclusion_repaired_outputs_remaining") == []
            )
            if entry_clean:
                selected_class_d_verified += 1
            else:
                violations.append(
                    {
                        "rule": "class_d_future_version_leak",
                        "path": "runs/benchmark_v2/phase4/future_version_leakage_audit.json",
                        "detail": f"{cid}: failed zero-future-version check",
                    }
                )
        class_d_ok = (
            future_audit.get("all_eligible_verified_zero_future_leakage") is True
            and future_audit.get("all_selected_formal_zero_future_leakage") is True
            and future_versions_detected == 0
            and repaired_detected == 0
            and selected_class_d_verified == 8
        )
        if not class_d_ok:
            violations.append(
                {
                    "rule": "class_d_future_version_summary_fail",
                    "path": "runs/benchmark_v2/phase4/future_version_leakage_audit.json",
                    "detail": (
                        f"Class D zero-future-version invariant failed "
                        f"(future={future_versions_detected}, repaired={repaired_detected}, verified={selected_class_d_verified}/8)"
                    ),
                }
            )

    # 7. Verify domain/assets.json (57 assets, verify_assets(), rubric-card.schema.json & EF31 excluded) + guardrail purity
    assets_check = _verify_repo_assets(repo_root)
    guardrail_check = _audit_guardrail_purification_local(repo_root)
    for err in assets_check["errors"]:
        violations.append({"rule": "asset_manifest_error", "path": "domain/assets.json", "detail": err})
    for err in guardrail_check["issues"]:
        violations.append({"rule": "guardrail_purification_error", "path": "domain/guardrails", "detail": err})

    personal_path_leaks = hygiene_counts["personal_path_leak"]
    secret_leaks = hygiene_counts["secret_or_api_key_leak"]
    feishu_link_leaks = hygiene_counts["feishu_link_leak"]
    forbidden_token_leaks = (
        hygiene_counts["host_control_dir_marker_leak"]
        + hygiene_counts["private_eval_zone_marker_leak"]
        + hygiene_counts["ef31_protected_index_marker_leak"]
    )

    audit_report: dict[str, Any] = {
        "schema": LEAKAGE_AUDIT_SCHEMA,
        "ok": len(violations) == 0,
        "violation_count": len(violations),
        "files_scanned": files_scanned,
        "checks": {
            "zero_python_under_tools": {
                "ok": len(tools_py_files) == 0,
                "python_file_count": len(tools_py_files),
                "python_files": tools_py_files,
            },
            "content_hygiene": {
                "ok": (
                    personal_path_leaks == 0
                    and secret_leaks == 0
                    and feishu_link_leaks == 0
                    and forbidden_token_leaks == 0
                ),
                "personal_path_leaks": personal_path_leaks,
                "secret_leaks": secret_leaks,
                "feishu_link_leaks": feishu_link_leaks,
                "forbidden_token_leaks": forbidden_token_leaks,
            },
            "public_goal_clean_intake": {
                "ok": pg_total == 32 and pg_passed == 32 and not pg_failures,
                "passed_count": pg_passed,
                "total_count": pg_total,
                "failures": pg_failures,
            },
            "stripped_rubric_blinding": {
                "ok": (
                    rubric_total == 32
                    and rubric_clean == 32
                    and rubric_blinding_leaks == 0
                    and rubric_hidden_key_leaks == 0
                ),
                "clean_count": rubric_clean,
                "total_count": rubric_total,
                "blinding_leaks": rubric_blinding_leaks,
                "hidden_key_leaks": rubric_hidden_key_leaks,
            },
            "exposure_overlap": {
                "ok": len(overlaps) == 0 and formal_independence_ok and total_checked_commissions >= 32,
                "total_commissions_checked": total_checked_commissions,
                "overlap_count": len(overlaps),
                "formal_independence_ok": formal_independence_ok,
                "overlaps": overlaps,
            },
            "class_d_future_versions": {
                "ok": class_d_ok,
                "future_versions_detected": future_versions_detected,
                "selected_class_d_verified": selected_class_d_verified,
            },
            "assets_and_guardrails": {
                "ok": bool(assets_check["ok"]) and bool(guardrail_check["ok"]),
                "asset_count": assets_check["asset_count"],
                "assets_manifest_sha256": assets_check["manifest_sha256"],
                "rubric_schema_excluded": bool(
                    assets_check["rubric_schema_excluded_from_manifest"]
                    and assets_check["rubric_schema_excluded_from_workspace_files"]
                ),
                "ef31_excluded": bool(
                    assets_check["ef31_excluded_from_manifest"]
                    and assets_check["ef31_excluded_from_workspace_files"]
                ),
                "guardrail_purification_ok": bool(guardrail_check["ok"]),
            },
        },
        "allowlisted_host_spec_mentions": allowlisted_mentions,
        "violations": violations,
    }

    if write_outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(out_dir / "leakage_and_blinding_audit.json", audit_report)
        md_text = render_leakage_and_blinding_audit_markdown(audit_report)
        atomic_write_bytes(out_dir / "leakage_and_blinding_audit.md", md_text.encode("utf-8"))

    return audit_report


# ---------------------------------------------------------------------------
# 3. Automated G1–G8 Release Readiness Gate Checker
# ---------------------------------------------------------------------------


def _eval_g1(repo_root: Path, broot: Path) -> dict[str, Any]:
    errors: list[str] = []
    catalog, cat_err = _load_json_safe(broot / "phase4" / "formal_dataset_catalog.json")
    gap_report, gap_err = _load_json_safe(broot / "phase4" / "coverage_gap_report.json")
    gap_md_exists = (broot / "phase4" / "coverage_gap_report.md").is_file()
    catalog_csv_exists = (broot / "phase4" / "formal_dataset_catalog.csv").is_file()

    if cat_err or catalog is None:
        errors.append(f"formal_dataset_catalog.json invalid: {cat_err}")
    if gap_err or gap_report is None:
        errors.append(f"coverage_gap_report.json invalid: {gap_err}")
    if not gap_md_exists:
        errors.append("coverage_gap_report.md missing")
    if not catalog_csv_exists:
        errors.append("formal_dataset_catalog.csv missing")

    recomputed_sha: str | None = None
    recorded_sha: str | None = None
    authentic_count = 0
    class_counts: dict[str, int] = {}
    total_commissions = 0

    if catalog is not None:
        if catalog.get("schema") != "lci-bench.formal-dataset-catalog.v2":
            errors.append(f"Unexpected catalog schema: {catalog.get('schema')}")
        ds_check = recompute_dataset_sha256(catalog, repo_root=repo_root, benchmark_root=broot, verify_files=True)
        recomputed_sha = ds_check["recomputed_dataset_sha256"]
        recorded_sha = ds_check["recorded_dataset_sha256"]
        if not ds_check["ok"]:
            errors.extend(ds_check["errors"])

        commissions = catalog.get("commissions") or []
        total_commissions = len(commissions)
        if catalog.get("total_formal_commissions") != 32 or total_commissions != 32:
            errors.append(f"Expected 32 formal commissions, got total={catalog.get('total_formal_commissions')}, len={total_commissions}")

        c_counter = Counter(str(r.get("class_code") or "") for r in commissions)
        class_counts = dict(sorted(c_counter.items()))
        for cls_code in EXPECTED_CLASS_CODES:
            if c_counter.get(cls_code, 0) != 8:
                errors.append(f"Class {cls_code} expected 8 commissions, got {c_counter.get(cls_code, 0)}")

        for r in commissions:
            src = str(r.get("source_origin") or "")
            orig = str(r.get("original_request_id") or "").strip()
            rdig = str(r.get("raw_request_digest") or "")
            if src in EXPECTED_AUTHENTIC_SOURCE_ORIGINS and orig and _SHA256_RE.fullmatch(rdig):
                authentic_count += 1
            else:
                errors.append(f"{r.get('commission_id')}: non-authentic source_origin={src!r} or missing request traceability")

        invariants = catalog.get("invariants") or {}
        if invariants.get("zero_fabrication_zero_padding") is not True:
            errors.append("catalog.invariants.zero_fabrication_zero_padding is not True")
        if invariants.get("cross_commission_independence_verified") is not True:
            errors.append("catalog.invariants.cross_commission_independence_verified is not True")

    if gap_report is not None and catalog is not None:
        if gap_report.get("schema") != "lci-bench.coverage-gap-report.v2":
            errors.append(f"Unexpected coverage_gap_report schema: {gap_report.get('schema')}")
        if str(gap_report.get("dataset_sha256") or "") != str(catalog.get("dataset_sha256") or ""):
            errors.append("coverage_gap_report dataset_sha256 disagrees with formal_dataset_catalog.json")
        if gap_report.get("total_formal_commissions") != 32:
            errors.append(f"coverage_gap_report total_formal_commissions={gap_report.get('total_formal_commissions')} != 32")

    ok = not errors
    return {
        "gate": "G1",
        "title": "Authentic real-world request traceability",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "total_commissions": total_commissions,
            "authentic_commissions": authentic_count,
            "class_counts": class_counts,
            "dataset_sha256": recorded_sha,
            "recomputed_dataset_sha256": recomputed_sha,
            "coverage_gap_report_present": gap_report is not None and gap_md_exists,
        },
        "errors": errors,
    }


def _eval_g2(broot: Path, leakage_audit: Mapping[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    cleanup, cleanup_err = _load_json_safe(broot / "phase0" / "input_cleanup_report.json")
    iso, iso_err = _load_json_safe(broot / "phase0" / "isolation_verification_report.json")
    summary, sum_err = _load_json_safe(broot / "phase0" / "restored_summary.json")
    future_audit, fa_err = _load_json_safe(broot / "phase4" / "future_version_leakage_audit.json")

    if cleanup_err or cleanup is None:
        errors.append(f"phase0/input_cleanup_report.json invalid: {cleanup_err}")
    else:
        if cleanup.get("schema") != "lci-bench.phase0-input-cleanup-report.v2":
            errors.append(f"Unexpected phase0 cleanup schema: {cleanup.get('schema')}")
        iv = cleanup.get("isolation_verification") or {}
        if iv.get("overall_verified") is not True or iv.get("clean_passed") is not True or iv.get("clean_violation_count") != 0:
            errors.append("phase0 input_cleanup_report isolation_verification did not pass cleanly")
        if iv.get("negative_contaminated_passed") is not False or int(iv.get("negative_contaminated_violation_count") or 0) <= 0:
            errors.append("phase0 negative contamination fixture did not fail as expected")
        if (cleanup.get("invariants") or {}).get("personal_path_leaks") != 0:
            errors.append("phase0 input_cleanup_report reports personal_path_leaks != 0")

    if iso_err or iso is None:
        errors.append(f"phase0/isolation_verification_report.json invalid: {iso_err}")
    else:
        if iso.get("overall_verified") is not True:
            errors.append("phase0 isolation_verification_report.overall_verified is not True")
        clean_chk = iso.get("clean_workspace_check") or {}
        neg_chk = iso.get("negative_contaminated_workspace_check") or {}
        if clean_chk.get("passed") is not True or clean_chk.get("violation_count") != 0:
            errors.append("phase0 clean_workspace_check failed")
        if neg_chk.get("passed") is not False:
            errors.append("phase0 negative_contaminated_workspace_check unexpectedly passed")

    if sum_err or summary is None:
        errors.append(f"phase0/restored_summary.json invalid: {sum_err}")
    else:
        pool_total = int((summary.get("formal_candidate_pool_breakdown") or {}).get("total") or 0)
        if pool_total <= 0:
            errors.append("phase0 restored_summary formal_candidate_pool_breakdown.total <= 0")
        if cleanup is not None:
            cleanup_pool = int(
                ((cleanup.get("restored_commissions_summary") or {}).get("partition_counts") or {}).get(
                    "formal_candidate_pool"
                )
                or 0
            )
            if cleanup_pool != pool_total:
                errors.append(
                    f"phase0 formal_candidate_pool mismatch between cleanup report ({cleanup_pool}) and summary ({pool_total})"
                )

    if fa_err or future_audit is None:
        errors.append(f"phase4/future_version_leakage_audit.json invalid: {fa_err}")
    else:
        if (
            future_audit.get("all_eligible_verified_zero_future_leakage") is not True
            or future_audit.get("all_selected_formal_zero_future_leakage") is not True
            or future_audit.get("candidates_with_future_versions_detected") != 0
            or future_audit.get("candidates_with_repaired_outputs_in_snapshot") != 0
        ):
            errors.append("phase4 future_version_leakage_audit reports future version leakage")

    if leakage_audit.get("ok") is not True or int(leakage_audit.get("violation_count", -1)) != 0:
        errors.append(f"leakage_and_blinding_audit failed ({leakage_audit.get('violation_count')} violation(s))")

    ok = not errors
    return {
        "gate": "G2",
        "title": "Exposure & supplemented literature isolation",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "phase0_isolation_verified": bool(iso and iso.get("overall_verified") is True),
            "leakage_audit_ok": bool(leakage_audit.get("ok") is True),
            "leakage_audit_violations": int(leakage_audit.get("violation_count", -1)),
            "class_d_future_versions": int(future_audit.get("candidates_with_future_versions_detected", -1)) if future_audit else -1,
        },
        "errors": errors,
    }


def _eval_g3(broot: Path) -> dict[str, Any]:
    errors: list[str] = []
    policy, pol_err = _load_json_safe(broot / "phase2" / "network_policy.json")
    sealing, seal_err = _load_json_safe(broot / "phase2" / "evidence_sealing_contract.json")
    report, rep_err = _load_json_safe(broot / "phase2" / "reproducibility_and_isolation_report.json")

    if pol_err or policy is None:
        errors.append(f"phase2/network_policy.json invalid: {pol_err}")
    else:
        if policy.get("active_harness") != "codex":
            errors.append(f"phase2 network_policy active_harness={policy.get('active_harness')!r} != 'codex'")
        if policy.get("dns_pinned_connections") is not True or policy.get("manual_redirect_inspection") is not True:
            errors.append("phase2 network_policy missing DNS pinning or manual redirect inspection")
        if policy.get("allow_test_loopback_hosts") is not False:
            errors.append("phase2 network_policy allow_test_loopback_hosts must be False")

    if seal_err or sealing is None:
        errors.append(f"phase2/evidence_sealing_contract.json invalid: {seal_err}")
    else:
        if (sealing.get("dynamic_receipts_acceptance") or {}).get("static_bibliography_whitelist_required") is not False:
            errors.append("phase2 evidence_sealing_contract requires static bibliography whitelist")
        if (sealing.get("sealed_bundle") or {}).get("file_mode") != "0o444":
            errors.append("phase2 sealed_bundle file_mode is not 0o444")

    check_statuses: dict[str, bool] = {}
    if rep_err or report is None:
        errors.append(f"phase2/reproducibility_and_isolation_report.json invalid: {rep_err}")
    else:
        if report.get("ok") is not True:
            errors.append("phase2 reproducibility_and_isolation_report.ok is not True")
        checks = report.get("checks") or {}
        for cname in REQUIRED_PHASE2_CHECKS:
            entry = checks.get(cname)
            c_ok = isinstance(entry, Mapping) and entry.get("ok") is True
            check_statuses[cname] = c_ok
            if not c_ok:
                errors.append(f"phase2 check {cname!r} failed or missing")

    ok = not errors
    passed_checks = sum(1 for v in check_statuses.values() if v)
    return {
        "gate": "G3",
        "title": "Symmetric Layer 1+2 environment & controlled open-web retrieval",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "phase2_report_ok": bool(report and report.get("ok") is True),
            "checks_passed": f"{passed_checks}/{len(REQUIRED_PHASE2_CHECKS)}",
            "checks": check_statuses,
        },
        "errors": errors,
    }


def _eval_g4(repo_root: Path, broot: Path) -> dict[str, Any]:
    errors: list[str] = []
    cap, cap_err = _load_json_safe(broot / "phase1" / "capability_matrix.json")
    iso, iso_err = _load_json_safe(broot / "phase1" / "isolation_verification_report.json")
    sym, sym_err = _load_json_safe(broot / "phase1" / "symmetric_error_verification.json")

    tools_py = (
        sorted(
            p.relative_to(repo_root).as_posix()
            for p in (repo_root / "tools").rglob("*.py")
            if p.is_file() and "node_modules" not in p.parts
        )
        if (repo_root / "tools").is_dir()
        else []
    )
    if tools_py:
        errors.append(f"Found {len(tools_py)} .py file(s) under tools/: {tools_py[:5]}")

    layer3_leaks = 0
    if cap_err or cap is None:
        errors.append(f"phase1/capability_matrix.json invalid: {cap_err}")
    else:
        if cap.get("ok") is not True:
            errors.append("phase1 capability_matrix.ok is not True")
        gn = (cap.get("materialized_comparison") or {}).get("Generic-Native") or {}
        l3_mounts = gn.get("layer3_mounts") or {}
        layer3_leaks = sum(1 for v in l3_mounts.values() if v is not False)
        if layer3_leaks != 0:
            errors.append(f"phase1 Generic-Native has {layer3_leaks} Layer 3 leak(s)")
        l2_mounts = gn.get("layer2_mounts") or {}
        if not l2_mounts or not all(v is True for v in l2_mounts.values()):
            errors.append("phase1 Generic-Native missing required Layer 2 mount(s)")
        gn_counts = gn.get("counts") or {}
        if gn_counts.get("mounted_skills") != 0 or gn_counts.get("python_files_under_tools") != 0:
            errors.append(f"phase1 Generic-Native counts invalid: {gn_counts}")

    if iso_err or iso is None:
        errors.append(f"phase1/isolation_verification_report.json invalid: {iso_err}")
    else:
        if iso.get("ok") is not True:
            errors.append("phase1 isolation_verification_report.ok is not True")
        if (iso.get("generic_native_seatbelt_probes") or {}).get("ok") is not True:
            errors.append("phase1 generic_native_seatbelt_probes.ok is not True")
        preflight = iso.get("preflight") or {}
        for arm in EXPECTED_ARMS:
            if (preflight.get(arm) or {}).get("ok") is not True:
                errors.append(f"phase1 preflight[{arm}].ok is not True")

    identical_injected = 0
    injected_total = 0
    if sym_err or sym is None:
        errors.append(f"phase1/symmetric_error_verification.json invalid: {sym_err}")
    else:
        if sym.get("ok") is not True or sym.get("all_identical") is not True:
            errors.append("phase1 symmetric_error_verification.ok or all_identical is not True")
        injected_total = int(sym.get("injected_error_count") or 0)
        if injected_total != 6:
            errors.append(f"phase1 injected_error_count={injected_total} != 6")
        cases = sym.get("cases") or []
        for case in cases:
            if not (
                case.get("expectation_met") is True
                and case.get("identical_error_codes") is True
                and case.get("identical_full_diagnostics") is True
                and case.get("identical_returncode") is True
            ):
                errors.append(f"phase1 symmetric case {case.get('case_id')} not identical across arms")
            elif case.get("expected_code") is not None:
                identical_injected += 1
        if identical_injected != 6:
            errors.append(f"Expected 6/6 identical injected Layer 2 diagnostics, got {identical_injected}/6")

    ok = not errors
    return {
        "gate": "G4",
        "title": "Fair Generic-Native harness & pure-TS Layer 2 CLI",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "identical_layer2_diagnostics": f"{identical_injected}/{injected_total}",
            "layer3_leaks_on_generic_native": layer3_leaks,
            "python_files_under_tools": len(tools_py),
        },
        "errors": errors,
    }


def _eval_g5(
    repo_root: Path,
    broot: Path,
    *,
    verify_runtime_binaries: bool = True,
) -> dict[str, Any]:
    errors: list[str] = []
    manifest, man_err = _load_json_safe(broot / "phase3" / "method_fingerprint_manifest.json")
    cap_ver, ver_err = _load_json_safe(broot / "phase3" / "method_capability_verification.json")

    recomputed_sha: str | None = None
    recorded_sha: str | None = None
    asset_count = 0
    skills_count = 0
    cli_version = ""
    sdk_version = ""
    node_version = ""

    if man_err or manifest is None:
        errors.append(f"phase3/method_fingerprint_manifest.json invalid: {man_err}")
    else:
        if manifest.get("schema") != "lci-bench.method-freeze.v2":
            errors.append(f"Unexpected phase3 manifest schema: {manifest.get('schema')}")
        meth = recompute_method_sha256(
            manifest,
            repo_root=repo_root,
            verify_live_files=True,
            verify_runtime_binaries=verify_runtime_binaries,
        )
        recomputed_sha = meth["recomputed_method_sha256"]
        recorded_sha = meth["recorded_method_sha256"]
        asset_count = meth["assets_check"]["asset_count"]
        skills_count = meth["skills_total_count"]
        cli_version = meth["cli_version"]
        sdk_version = meth["sdk_version"]
        node_version = meth["node_version"]
        if not meth["ok"]:
            errors.extend(meth["errors"])

        if manifest.get("cli_version") != EXPECTED_CLI_VERSION:
            errors.append(f"phase3 cli_version={manifest.get('cli_version')} != {EXPECTED_CLI_VERSION}")
        if manifest.get("sdk_version") != EXPECTED_SDK_VERSION:
            errors.append(f"phase3 sdk_version={manifest.get('sdk_version')} != {EXPECTED_SDK_VERSION}")
        if manifest.get("node_version") != EXPECTED_NODE_VERSION:
            errors.append(f"phase3 node_version={manifest.get('node_version')} != {EXPECTED_NODE_VERSION}")
        skills_meta = manifest.get("skills") or {}
        if skills_meta.get("total_count") != EXPECTED_TOTAL_SKILLS:
            errors.append(f"phase3 skills.total_count={skills_meta.get('total_count')} != {EXPECTED_TOTAL_SKILLS}")
        for excluded in EXCLUDED_UPSTREAM_SKILLS:
            if excluded in (skills_meta.get("trees") or {}):
                errors.append(f"Excluded production skill present in manifest trees: {excluded}")

    if ver_err or cap_ver is None:
        errors.append(f"phase3/method_capability_verification.json invalid: {ver_err}")
    else:
        if cap_ver.get("ok") is not True:
            errors.append("phase3 method_capability_verification.ok is not True")
        if cap_ver.get("asset_and_leakage_audit_ok") is not True:
            errors.append("phase3 asset_and_leakage_audit_ok is not True")
        if cap_ver.get("ef31_index_absent_from_both_workspaces") is not True:
            errors.append("phase3 ef31_index_absent_from_both_workspaces is not True")
        arms = cap_ver.get("arms") or {}
        if (arms.get("Generic-Native") or {}).get("ok") is not True or (arms.get("Generic-Native") or {}).get("skills_count") != 0:
            errors.append("phase3 Generic-Native verification failed")
        tg = arms.get("TianGong-Native") or {}
        if (
            tg.get("ok") is not True
            or tg.get("skills_count") != EXPECTED_TOTAL_SKILLS
            or tg.get("excluded_upstream_skills_absent") is not True
            or (tg.get("pure_ts_tiangong_lca") or {}).get("ok") is not True
            or (tg.get("remote_mutation_redlines") or {}).get("ok") is not True
        ):
            errors.append("phase3 TianGong-Native capability verification failed")

    ok = not errors
    return {
        "gate": "G5",
        "title": "Frozen TianGong Method",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "method_sha256": recorded_sha,
            "recomputed_method_sha256": recomputed_sha,
            "assets_count": asset_count,
            "skills_count": skills_count,
            "cli_version": cli_version,
            "sdk_version": sdk_version,
            "node_version": node_version,
            "capability_verification_ok": bool(cap_ver and cap_ver.get("ok") is True),
        },
        "errors": errors,
    }


def _eval_g6(repo_root: Path, broot: Path) -> dict[str, Any]:
    errors: list[str] = []
    p4_catalog, p4_err = _load_json_safe(broot / "phase4" / "formal_dataset_catalog.json")
    manifest, man_err = _load_json_safe(broot / "phase5" / "rubric_freeze_manifest.json")
    suite, suite_err = _load_json_safe(broot / "phase5" / "use_verification_suite.json")

    recomputed_bank_sha: str | None = None
    recorded_bank_sha: str | None = None
    validated_count = 0
    smoke_str = ""
    adv_ok = False

    if p4_err or p4_catalog is None:
        errors.append(f"phase4/formal_dataset_catalog.json invalid: {p4_err}")
    if man_err or manifest is None:
        errors.append(f"phase5/rubric_freeze_manifest.json invalid: {man_err}")
    if suite_err or suite is None:
        errors.append(f"phase5/use_verification_suite.json invalid: {suite_err}")

    if manifest is not None:
        if manifest.get("schema") != "lci-bench.rubric-freeze.v2":
            errors.append(f"Unexpected phase5 manifest schema: {manifest.get('schema')}")
        if p4_catalog is not None:
            if str(manifest.get("dataset_sha256") or "") != str(p4_catalog.get("dataset_sha256") or ""):
                errors.append("phase5 rubric_freeze_manifest dataset_sha256 does not match Phase 4 catalog")
            p4_digests = {
                str(r.get("commission_id") or ""): str(r.get("raw_request_digest") or "")
                for r in (p4_catalog.get("commissions") or [])
            }
            p5_digests = {
                str(e.get("commission_id") or ""): str(e.get("raw_request_digest") or "")
                for e in (manifest.get("commissions") or [])
            }
            if p4_digests != p5_digests:
                errors.append("phase5 commission raw_request_digest map disagrees with Phase 4 formal catalog")
        rb = recompute_rubric_bank_sha256(manifest, repo_root=repo_root, benchmark_root=broot, verify_cards=True)
        recomputed_bank_sha = rb["recomputed_rubric_bank_sha256"]
        recorded_bank_sha = rb["recorded_rubric_bank_sha256"]
        validated_count = rb["validated_count"]
        if not rb["ok"]:
            errors.extend(rb["errors"])
        if manifest.get("total_commissions") != 32 or validated_count != 32:
            errors.append(f"Expected 32/32 validated rubric cards, got {validated_count}/{manifest.get('total_commissions')}")
        smoke_str = str(manifest.get("smoke_tests_passed") or "")
        if smoke_str != "32/32":
            errors.append(f"phase5 smoke_tests_passed={smoke_str!r} != '32/32'")
        sm = manifest.get("smoke_summary") or {}
        if (
            sm.get("positive_passed") != 32
            or sm.get("negative_failed") != 32
            or sm.get("severe_misdelivery_verified") != 32
            or sm.get("blinding_leaks_total") != 0
        ):
            errors.append(f"phase5 smoke_summary incomplete: {sm}")
        adv = manifest.get("adversarial_fairness_summary") or {}
        adv_ok = adv.get("all_passed") is True
        if not adv_ok:
            errors.append("phase5 adversarial_fairness_summary.all_passed is not True")

    if suite is not None and manifest is not None:
        if str(suite.get("dataset_sha256") or "") != str(manifest.get("dataset_sha256") or ""):
            errors.append("use_verification_suite dataset_sha256 disagrees with rubric_freeze_manifest")
        if str(suite.get("rubric_bank_sha256") or "") != str(manifest.get("rubric_bank_sha256") or ""):
            errors.append("use_verification_suite rubric_bank_sha256 disagrees with rubric_freeze_manifest")
        if (
            suite.get("total_commissions") != 32
            or suite.get("positive_passed") != 32
            or suite.get("negative_failed") != 32
            or suite.get("severe_misdelivery_verified") != 32
            or (suite.get("adversarial_fairness") or {}).get("all_passed") is not True
        ):
            errors.append("use_verification_suite smoke or adversarial fairness checks did not all pass")

    ok = not errors
    return {
        "gate": "G6",
        "title": "Pre-frozen 6-item rubric cards & verified use checks",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "rubric_bank_sha256": recorded_bank_sha,
            "recomputed_rubric_bank_sha256": recomputed_bank_sha,
            "validated_rubric_cards": f"{validated_count}/32",
            "smoke_tests_passed": smoke_str,
            "adversarial_fairness_all_passed": adv_ok,
        },
        "errors": errors,
    }


def _extract_g7_field(report: Mapping[str, Any], *keys: str) -> Any:
    sources: list[Mapping[str, Any]] = [report]
    for container_key in ("summary", "metrics", "calibration_summary"):
        sub = report.get(container_key)
        if isinstance(sub, Mapping):
            sources.append(sub)
    for src in sources:
        for key in keys:
            if key in src and src[key] is not None:
                return src[key]
    return None


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


_EXPECTED_CALIBRATION_BLIND_IDS: frozenset[str] = frozenset(f"BLIND-{i:02d}" for i in range(1, 17))
_VALID_G7_VERDICTS: frozenset[str] = frozenset({"VALID", "INVALID", "INSUFFICIENT"})


def _normalize_cosign_cases(raw_cases: Any) -> tuple[dict[str, Mapping[str, Any]] | None, list[str]]:
    """Normalize co-sign cases from either `{BLIND-XX: {...}}` mapping or `[{blind_id: ...}]` list."""
    errs: list[str] = []
    out: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_cases, Mapping):
        for bid, entry in raw_cases.items():
            if not isinstance(entry, Mapping):
                errs.append(f"cosign_record.cases[{bid!r}] must be an object")
                continue
            out[str(bid)] = entry
    elif isinstance(raw_cases, list):
        for idx, entry in enumerate(raw_cases):
            if not isinstance(entry, Mapping):
                errs.append(f"cosign_record.cases[{idx}] must be an object")
                continue
            bid = str(entry.get("blind_id") or "").strip()
            if not bid:
                errs.append(f"cosign_record.cases[{idx}] missing blind_id")
                continue
            if bid in out:
                errs.append(f"cosign_record.cases duplicate blind_id {bid!r}")
                continue
            out[bid] = entry
    else:
        return None, ["cosign_record.cases must be an object or list covering BLIND-01..BLIND-16"]
    return out, errs


def _validate_g7_cosign_record(
    record: Any,
    *,
    report: Mapping[str, Any],
    label: str = "cosign_record",
) -> tuple[list[str], dict[str, Any]]:
    """Fail-closed verification of a signed human expert G7 co-sign record."""
    if not isinstance(record, Mapping):
        return [f"{label} must be a JSON object"], {}

    errs: list[str] = []
    reviewer_id = record.get("reviewer_id")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        errs.append(f"{label}.reviewer_id missing or empty")

    signed_at = record.get("signed_at_utc")
    if not isinstance(signed_at, str) or not _ISO_UTC_RE.fullmatch(signed_at.strip()):
        errs.append(f"{label}.signed_at_utc missing or not valid ISO-8601 UTC")

    sheet_sha = record.get("human_sheet_sha256")
    if not isinstance(sheet_sha, str) or not _SHA256_RE.fullmatch(sheet_sha):
        errs.append(f"{label}.human_sheet_sha256 missing or not a valid 64-hex SHA-256")
    else:
        expected_sheet_sha = report.get("human_calibration_sheet_sha256")
        if isinstance(expected_sheet_sha, str) and expected_sheet_sha and sheet_sha != expected_sheet_sha:
            errs.append(
                f"{label}.human_sheet_sha256 mismatch: {sheet_sha} != report {expected_sheet_sha}"
            )

    raw_cases = record.get("cases") if "cases" in record else record.get("verdicts")
    cases_map, case_parse_errs = _normalize_cosign_cases(raw_cases)
    errs.extend(case_parse_errs)

    report_cases_by_bid: dict[str, Mapping[str, Any]] = {}
    if isinstance(report.get("cases"), list):
        for row in report["cases"]:
            if isinstance(row, Mapping) and row.get("blind_id"):
                report_cases_by_bid[str(row["blind_id"])] = row

    recomputed_agree: int | None = None
    recomputed_false_passes: int | None = None

    if cases_map is not None:
        missing_bids = sorted(_EXPECTED_CALIBRATION_BLIND_IDS - set(cases_map.keys()))
        extra_bids = sorted(set(cases_map.keys()) - _EXPECTED_CALIBRATION_BLIND_IDS)
        if missing_bids:
            errs.append(f"{label}.cases missing blind ID(s): {missing_bids[:5]}")
        if extra_bids:
            errs.append(f"{label}.cases unexpected blind ID(s): {extra_bids[:5]}")

        agree_acc = 0
        fp_acc = 0
        can_recompute = bool(report_cases_by_bid) and not missing_bids

        for bid in sorted(_EXPECTED_CALIBRATION_BLIND_IDS):
            if bid not in cases_map:
                continue
            centry = cases_map[bid]
            psha = centry.get("packet_sha256")
            if not isinstance(psha, str) or not _SHA256_RE.fullmatch(psha):
                errs.append(f"{label}.cases[{bid}].packet_sha256 invalid")
            verdict = centry.get("verdict")
            if verdict not in _VALID_G7_VERDICTS:
                errs.append(f"{label}.cases[{bid}].verdict invalid: {verdict!r}")
            sev = centry.get("is_severe_misdelivery")
            if type(sev) is not bool:
                errs.append(f"{label}.cases[{bid}].is_severe_misdelivery must be boolean")
            elif (verdict == "INVALID" and not sev) or (verdict in {"VALID", "INSUFFICIENT"} and sev):
                errs.append(f"{label}.cases[{bid}] verdict={verdict!r} conflicts with is_severe_misdelivery={sev!r}")

            if bid in report_cases_by_bid:
                jrow = report_cases_by_bid[bid]
                exp_psha = str(jrow.get("packet_sha256") or "")
                if exp_psha and psha != exp_psha:
                    errs.append(f"{label}.cases[{bid}].packet_sha256 mismatch against calibration report")
                if can_recompute:
                    j_verdict = jrow.get("judge_verdict")
                    j_sev = bool(jrow.get("judge_is_severe_misdelivery"))
                    if verdict == j_verdict and sev == j_sev:
                        agree_acc += 1
                    if verdict == "INVALID" and j_verdict == "VALID":
                        fp_acc += 1
            else:
                can_recompute = False

        if can_recompute:
            recomputed_agree = agree_acc
            recomputed_false_passes = fp_acc

    recorded_agree = record.get("human_judge_agreement_count")
    recorded_fp = record.get("human_severe_error_false_passes")

    if recomputed_agree is not None:
        if recomputed_agree < 14 or recomputed_agree > 16:
            errs.append(f"{label} recomputed human_judge_agreement_count={recomputed_agree} < 14")
        if recorded_agree is not None and (not _is_strict_int(recorded_agree) or recorded_agree != recomputed_agree):
            errs.append(
                f"{label}.human_judge_agreement_count ({recorded_agree!r}) disagrees with recomputed ({recomputed_agree})"
            )
    else:
        if not _is_strict_int(recorded_agree) or recorded_agree < 14 or recorded_agree > 16:
            errs.append(f"{label}.human_judge_agreement_count must be >= 14 and <= 16 (got {recorded_agree!r})")

    if recomputed_false_passes is not None:
        if recomputed_false_passes != 0:
            errs.append(f"{label} recomputed human_severe_error_false_passes={recomputed_false_passes} != 0")
        if recorded_fp is not None and (not _is_strict_int(recorded_fp) or recorded_fp != recomputed_false_passes):
            errs.append(
                f"{label}.human_severe_error_false_passes ({recorded_fp!r}) disagrees with recomputed ({recomputed_false_passes})"
            )
    else:
        if not _is_strict_int(recorded_fp) or recorded_fp != 0:
            errs.append(f"{label}.human_severe_error_false_passes must be strictly 0 (got {recorded_fp!r})")

    summary = {
        "reviewer_id": reviewer_id if isinstance(reviewer_id, str) else None,
        "signed_at_utc": signed_at if isinstance(signed_at, str) else None,
        "human_sheet_sha256": sheet_sha if isinstance(sheet_sha, str) else None,
        "human_judge_agreement_count": recomputed_agree if recomputed_agree is not None else recorded_agree,
        "human_severe_error_false_passes": recomputed_false_passes if recomputed_false_passes is not None else recorded_fp,
    }
    return errs, summary


def _resolve_cosign_path(raw_path: str, *, cal_path: Path, repo_root: Path | None) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p
    if repo_root is not None:
        cand_repo = repo_root / p
        if cand_repo.is_file():
            return cand_repo
    cand_cal = cal_path.parent / p
    if cand_cal.is_file():
        return cand_cal
    cand_sub = cal_path.parent / "calibration_16" / p
    if cand_sub.is_file():
        return cand_sub
    return (repo_root / p) if repo_root is not None else cand_cal


def _eval_g7(
    broot: Path,
    judge_calibration_path: Path | None = None,
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    cal_path = (
        Path(judge_calibration_path)
        if judge_calibration_path is not None
        else (broot / "phase6" / "judge_calibration_report.json")
    )
    if not cal_path.is_file():
        return {
            "gate": "G7",
            "title": "Single blinded cross-family Judge calibration & full regression",
            "status": "PENDING_CALIBRATION",
            "ok": False,
            "technical_ok": False,
            "pending": True,
            "human_expert_cosign_status": "PENDING_CALIBRATION",
            "metrics": {
                "report_present": False,
                "total_cases": None,
                "agreement_count": None,
                "severe_error_false_passes": None,
                "representation_fairness_ok": None,
                "blinding_leaks": None,
                "cross_family_verified": None,
                "prompt_sha256": None,
                "seatbelt_enforced": None,
                "formal_dataset_overlap_count": None,
                "cosign_verified": None,
            },
            "errors": [],
            "note": "judge_calibration_report.json not yet generated (Phase 6C calibration pending).",
        }

    report, err = _load_json_safe(cal_path)
    if err or report is None:
        return {
            "gate": "G7",
            "title": "Single blinded cross-family Judge calibration & full regression",
            "status": "FAIL",
            "ok": False,
            "technical_ok": False,
            "pending": False,
            "human_expert_cosign_status": "INVALID_REPORT",
            "metrics": {"report_present": True},
            "errors": [f"judge_calibration_report.json unreadable: {err}"],
        }

    total_cases = _extract_g7_field(report, "total_cases")
    agreement_count = _extract_g7_field(report, "agreement_count")
    severe_false_passes = _extract_g7_field(report, "severe_error_false_passes")
    rep_fairness_ok = _extract_g7_field(report, "representation_fairness_ok")
    blinding_leaks = _extract_g7_field(report, "blinding_leaks", "blinding_leaks_total")
    cross_family_ok = _extract_g7_field(report, "cross_family_verified")
    raw_cosign = _extract_g7_field(report, "human_expert_cosign_status", "cosign_status")
    overlap_count = _extract_g7_field(report, "formal_dataset_overlap_count")

    errors: list[str] = []
    if not _is_strict_int(total_cases) or total_cases != 16:
        errors.append(f"total_cases must equal 16 (got {total_cases!r})")
    if not _is_strict_int(agreement_count) or agreement_count < 14 or agreement_count > 16:
        errors.append(f"agreement_count must be >= 14 and <= 16 (got {agreement_count!r})")
    if not _is_strict_int(severe_false_passes) or severe_false_passes != 0:
        errors.append(f"severe_error_false_passes must be strictly 0 (got {severe_false_passes!r})")
    if rep_fairness_ok is not True:
        errors.append(f"representation_fairness_ok must be True (got {rep_fairness_ok!r})")
    if not _is_strict_int(blinding_leaks) or blinding_leaks != 0:
        errors.append(f"blinding_leaks must be strictly 0 (got {blinding_leaks!r})")
    if cross_family_ok is not True:
        errors.append(f"cross_family_verified must be True (got {cross_family_ok!r})")

    # Fail-closed verification of judge_config prompt SHA-256 & OS Seatbelt enforcement when present.
    prompt_sha256: Any = None
    seatbelt_enforced: Any = None
    judge_cfg = report.get("judge_config")
    if judge_cfg is not None:
        if not isinstance(judge_cfg, Mapping):
            errors.append("judge_config must be a JSON object")
        else:
            prompt_sha256 = judge_cfg.get("prompt_sha256")
            if prompt_sha256 != JUDGE_V2_PROMPT_SHA256:
                errors.append(
                    f"judge_prompt_sha256_drift: calibration report prompt_sha256={prompt_sha256!r} "
                    f"!= current JUDGE_V2_PROMPT_SHA256={JUDGE_V2_PROMPT_SHA256!r}"
                )
            seatbelt_enforced = judge_cfg.get("seatbelt_enforced")
            if seatbelt_enforced is not True:
                errors.append(f"judge_config.seatbelt_enforced must be True (got {seatbelt_enforced!r})")

    # Fail-closed verification of zero overlap with formal/reserve datasets when present.
    if overlap_count is not None:
        if not _is_strict_int(overlap_count) or overlap_count != 0:
            errors.append(f"formal_dataset_overlap_count must be strictly 0 (got {overlap_count!r})")

    cosign_norm = str(raw_cosign if raw_cosign is not None else "PENDING_HUMAN_COSIGN").strip().upper()
    if cosign_norm not in {"SIGNED", "PENDING_HUMAN_COSIGN"}:
        errors.append(f"Unexpected or rejected human_expert_cosign_status={cosign_norm!r}")

    cosign_verified: bool | None = None
    cosign_summary: dict[str, Any] = {}
    if cosign_norm == "SIGNED":
        inline_record = report.get("human_expert_cosign_record")
        if inline_record is None:
            inline_record = report.get("cosign_record")
        explicit_cosign_ref = report.get("human_expert_cosign_path") or report.get("human_expert_cosign_relpath")
        default_sibling_cosign = cal_path.parent / "calibration_16" / "human_expert_cosign.json"
        require_cosign = bool(
            report.get("require_cosign_record") is True
            or isinstance(report.get("cases"), list)
            or inline_record is not None
            or explicit_cosign_ref
            or default_sibling_cosign.is_file()
        )
        if require_cosign:
            cosign_errs: list[str] = []
            disk_record: dict[str, Any] | None = None
            disk_path: Path | None = None

            if explicit_cosign_ref:
                disk_path = _resolve_cosign_path(str(explicit_cosign_ref), cal_path=cal_path, repo_root=repo_root)
                disk_record, disk_err = _load_json_safe(disk_path)
                if disk_err or disk_record is None:
                    cosign_errs.append(f"human_expert_cosign_path unreadable ({disk_err})")
            elif default_sibling_cosign.is_file():
                disk_path = default_sibling_cosign
                disk_record, disk_err = _load_json_safe(disk_path)
                if disk_err or disk_record is None:
                    cosign_errs.append(f"calibration_16/human_expert_cosign.json unreadable ({disk_err})")

            if inline_record is None and disk_record is None:
                cosign_errs.append(
                    "signed_cosign_record_missing: human_expert_cosign_status='SIGNED' requires a valid "
                    "human_expert_cosign_record or human_expert_cosign.json"
                )
            else:
                if inline_record is not None:
                    in_errs, cosign_summary = _validate_g7_cosign_record(
                        inline_record, report=report, label="human_expert_cosign_record"
                    )
                    cosign_errs.extend(in_errs)
                if disk_record is not None:
                    dk_errs, dk_summary = _validate_g7_cosign_record(
                        disk_record, report=report, label="human_expert_cosign.json"
                    )
                    cosign_errs.extend(dk_errs)
                    if not cosign_summary:
                        cosign_summary = dk_summary
                if inline_record is not None and disk_record is not None and isinstance(inline_record, Mapping):
                    rec_file_sha = inline_record.get("cosign_file_sha256")
                    if disk_path is not None and isinstance(rec_file_sha, str) and _SHA256_RE.fullmatch(rec_file_sha):
                        live_sha = document_sha256(disk_path)
                        if live_sha != rec_file_sha:
                            cosign_errs.append(
                                f"cosign_file_sha256 mismatch: disk={live_sha} != record={rec_file_sha}"
                            )
                    for field in ("reviewer_id", "signed_at_utc", "human_sheet_sha256"):
                        if inline_record.get(field) != disk_record.get(field):
                            cosign_errs.append(
                                f"human_expert_cosign_record.{field} disagrees with human_expert_cosign.json"
                            )

            if cosign_errs:
                cosign_verified = False
                errors.extend(cosign_errs)
            else:
                cosign_verified = True

    technical_ok = not errors
    if not technical_ok:
        status = "FAIL"
        gate_ok = False
        pending = False
    elif cosign_norm == "SIGNED":
        status = "PASS"
        gate_ok = True
        pending = False
    else:
        status = "PASS_PENDING_HUMAN_COSIGN"
        gate_ok = False
        pending = True

    return {
        "gate": "G7",
        "title": "Single blinded cross-family Judge calibration & full regression",
        "status": status,
        "ok": gate_ok,
        "technical_ok": technical_ok,
        "pending": pending,
        "human_expert_cosign_status": cosign_norm,
        "metrics": {
            "report_present": True,
            "total_cases": total_cases,
            "agreement_count": agreement_count,
            "severe_error_false_passes": severe_false_passes,
            "representation_fairness_ok": rep_fairness_ok,
            "blinding_leaks": blinding_leaks,
            "cross_family_verified": cross_family_ok,
            "prompt_sha256": prompt_sha256,
            "seatbelt_enforced": seatbelt_enforced,
            "formal_dataset_overlap_count": overlap_count,
            "cosign_verified": cosign_verified,
            **({"cosign_summary": cosign_summary} if cosign_summary else {}),
        },
        "errors": errors,
    }


def _validate_signed_authorization_record(record: Any, *, expected_locked_protocol_sha256: str) -> list[str]:
    """Fail-closed validation for an explicit signed Phase 7 authorization record bound to the exact locked protocol."""
    if not isinstance(record, Mapping):
        return ["authorized=True requires an explicit signed authorization_record object"]
    errs: list[str] = []
    for req_field in ("signer", "signed_at_utc", "authorization_statement", "locked_protocol_sha256", "signature_sha256"):
        val = record.get(req_field)
        if not isinstance(val, str) or not val.strip():
            errs.append(f"authorization_record.{req_field} missing or empty")
    if isinstance(record.get("signed_at_utc"), str) and not _ISO_UTC_RE.fullmatch(record["signed_at_utc"]):
        errs.append("authorization_record.signed_at_utc is not valid ISO-8601 UTC")
    locked_sha = record.get("locked_protocol_sha256")
    if not isinstance(locked_sha, str) or not _SHA256_RE.fullmatch(locked_sha):
        errs.append("authorization_record.locked_protocol_sha256 is not a valid SHA-256 hex digest")
    elif locked_sha != expected_locked_protocol_sha256:
        errs.append(
            f"authorization_record.locked_protocol_sha256 mismatch: {locked_sha} != {expected_locked_protocol_sha256}"
        )
    sig = record.get("signature_sha256")
    if isinstance(sig, str) and _SHA256_RE.fullmatch(sig):
        expected_sig = digest({k: v for k, v in record.items() if k != "signature_sha256"})
        if sig != expected_sig:
            errs.append("authorization_record.signature_sha256 verification failed")
    else:
        errs.append("authorization_record.signature_sha256 is not a valid SHA-256 hex digest")
    return errs


def _eval_g8(
    repo_root: Path,
    broot: Path,
    *,
    protocol: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    if protocol is None:
        protocol_path = broot / "phase6" / "experiment_protocol_frozen.json"
        loaded, err = _load_json_safe(protocol_path)
        if err or loaded is None:
            return {
                "gate": "G8",
                "title": "Frozen Phase 7 experiment protocol",
                "status": "FAIL",
                "ok": False,
                "metrics": {"protocol_present": False},
                "errors": [f"experiment_protocol_frozen.json unreadable: {err}"],
            }
        protocol = loaded

    p3_manifest, p3_err = _load_json_safe(broot / "phase3" / "method_fingerprint_manifest.json")
    p4_catalog, p4_err = _load_json_safe(broot / "phase4" / "formal_dataset_catalog.json")
    p5_manifest, p5_err = _load_json_safe(broot / "phase5" / "rubric_freeze_manifest.json")
    if p3_err or p3_manifest is None:
        errors.append(f"Cannot cross-verify Phase 3 manifest: {p3_err}")
    if p4_err or p4_catalog is None:
        errors.append(f"Cannot cross-verify Phase 4 catalog: {p4_err}")
    if p5_err or p5_manifest is None:
        errors.append(f"Cannot cross-verify Phase 5 manifest: {p5_err}")

    if protocol.get("schema") != PROTOCOL_SCHEMA:
        errors.append(f"Unexpected protocol schema: {protocol.get('schema')!r}")

    recorded_proto_sha = str(protocol.get("protocol_sha256") or "")
    recomputed_proto_sha = compute_protocol_sha256(protocol)
    if not _SHA256_RE.fullmatch(recorded_proto_sha) or recomputed_proto_sha != recorded_proto_sha:
        errors.append(f"protocol_sha256 mismatch: recomputed={recomputed_proto_sha} != recorded={recorded_proto_sha}")

    # Hard authorization lock verification (fail-closed)
    authorized = protocol.get("authorized")
    authorization_state = "INVALID"
    if authorized is False:
        authorization_state = "LOCKED"
        if protocol.get("phase7_status") != PHASE7_LOCKED_STATUS:
            errors.append(f"When authorized=False, phase7_status must be {PHASE7_LOCKED_STATUS!r}, got {protocol.get('phase7_status')!r}")
    elif authorized is True:
        locked_equiv = {
            **{k: v for k, v in protocol.items() if k != "protocol_sha256"},
            "authorized": False,
            "phase7_status": PHASE7_LOCKED_STATUS,
            "authorization_record": None,
        }
        expected_locked_sha = digest(locked_equiv)
        auth_errs = _validate_signed_authorization_record(
            protocol.get("authorization_record"),
            expected_locked_protocol_sha256=expected_locked_sha,
        )
        if auth_errs:
            authorization_state = "UNAUTHORIZED_UNLOCK"
            errors.append("authorized=True rejected fail-closed without valid signed authorization_record: " + "; ".join(auth_errs))
        else:
            authorization_state = "SIGNED_AUTHORIZED"
    else:
        errors.append(f"protocol.authorized must be a boolean, got {authorized!r}")

    # Cryptographic bindings verification against Phases 3, 4, 5 & domain/assets.json
    bindings = protocol.get("bindings") or {}
    assets_path = repo_root / "domain" / "assets.json"
    live_assets_sha = document_sha256(assets_path) if assets_path.is_file() else ""
    if p4_catalog is not None:
        if bindings.get("dataset_sha256") != p4_catalog.get("dataset_sha256"):
            errors.append("protocol bindings.dataset_sha256 disagrees with Phase 4 catalog")
        p4_sqlite_sha = (p4_catalog.get("snapshot_pointer") or {}).get("sqlite_sha256")
        if bindings.get("snapshot_sqlite_sha256") != p4_sqlite_sha:
            errors.append("protocol bindings.snapshot_sqlite_sha256 disagrees with Phase 4 snapshot_pointer")
    if p3_manifest is not None:
        if bindings.get("method_sha256") != p3_manifest.get("method_sha256"):
            errors.append("protocol bindings.method_sha256 disagrees with Phase 3 method_fingerprint_manifest")
    if p5_manifest is not None:
        if bindings.get("rubric_bank_sha256") != p5_manifest.get("rubric_bank_sha256"):
            errors.append("protocol bindings.rubric_bank_sha256 disagrees with Phase 5 rubric_freeze_manifest")
        p5_sqlite_sha = (p5_manifest.get("snapshot_pointer") or {}).get("sqlite_sha256")
        if bindings.get("snapshot_sqlite_sha256") != p5_sqlite_sha:
            errors.append("protocol bindings.snapshot_sqlite_sha256 disagrees with Phase 5 snapshot_pointer")
    if bindings.get("assets_manifest_sha256") != live_assets_sha:
        errors.append("protocol bindings.assets_manifest_sha256 disagrees with domain/assets.json")

    # Arms & scope verification
    arms = protocol.get("arms") or []
    if not isinstance(arms, list) or len(arms) != 2:
        errors.append(f"Expected exactly 2 arms, got {len(arms) if isinstance(arms, list) else type(arms).__name__}")
    else:
        arm_by_id = {str(a.get("arm_id")): a for a in arms if isinstance(a, Mapping)}
        if set(arm_by_id.keys()) != set(EXPECTED_ARMS):
            errors.append(f"Unexpected arm IDs: {sorted(arm_by_id.keys())}")
        else:
            for arm_id, exp in EXPECTED_ARM_SPECS.items():
                got = arm_by_id[arm_id]
                for field in ("host", "model", "effort", "network_mode"):
                    if got.get(field) != exp[field]:
                        errors.append(f"Arm {arm_id} {field}={got.get(field)!r} != {exp[field]!r}")

    scope = protocol.get("scope") or {}
    expected_scope = {
        "independent_commissions": 32,
        "arms": 2,
        "formal_author_runs": 64,
        "max_single_blind_judge_reviews": 64,
        "guidance_ablations": 0,
        "routine_dual_judge_runs": 0,
        "model_selection_pilot_runs": 0,
    }
    for k, exp_val in expected_scope.items():
        if scope.get(k) != exp_val:
            errors.append(f"scope.{k}={scope.get(k)!r} != {exp_val!r}")

    # Paired schedule balance & deterministic reproducibility verification
    sched = protocol.get("paired_schedule") or {}
    sched_entries = sched.get("entries") or []
    first_arm_counts: dict[str, int] = {"Generic-Native": 0, "TianGong-Native": 0}
    per_class_counts: dict[str, dict[str, int]] = {
        c: {"Generic-Native": 0, "TianGong-Native": 0} for c in EXPECTED_CLASS_CODES
    }
    if sched.get("seed") != PAIRED_ORDER_SEED:
        errors.append(f"paired_schedule.seed={sched.get('seed')!r} != {PAIRED_ORDER_SEED!r}")
    if sched.get("matched_window_max_skew_minutes") != 30:
        errors.append(f"matched_window_max_skew_minutes={sched.get('matched_window_max_skew_minutes')!r} != 30")
    if not isinstance(sched_entries, list) or len(sched_entries) != 32:
        errors.append(f"paired_schedule.entries length must be 32 (got {len(sched_entries) if isinstance(sched_entries, list) else 'invalid'})")
    else:
        exec_orders = [e.get("execution_order") for e in sched_entries if isinstance(e, Mapping)]
        if exec_orders != list(range(1, 33)):
            errors.append("paired_schedule execution_order must be exact sequence 1..32")
        for e in sched_entries:
            if not isinstance(e, Mapping):
                continue
            ao = e.get("arm_order")
            cls_code = str(e.get("class_code") or "")
            if not isinstance(ao, list) or set(ao) != set(EXPECTED_ARMS) or len(ao) != 2:
                errors.append(f"Invalid arm_order for {e.get('commission_id')}: {ao!r}")
                continue
            first_arm_counts[ao[0]] += 1
            if cls_code in per_class_counts:
                per_class_counts[cls_code][ao[0]] += 1
        if first_arm_counts != {"Generic-Native": 16, "TianGong-Native": 16}:
            errors.append(f"Paired schedule unbalanced overall: {first_arm_counts}")
        for cls_code in EXPECTED_CLASS_CODES:
            if per_class_counts[cls_code] != {"Generic-Native": 4, "TianGong-Native": 4}:
                errors.append(f"Paired schedule unbalanced for class {cls_code}: {per_class_counts[cls_code]}")
        if p4_catalog is not None and p5_manifest is not None:
            rubric_sha_by_cid = {str(e["commission_id"]): str(e["rubric_sha256"]) for e in p5_manifest.get("commissions") or []}
            expected_sched = build_paired_schedule(
                p4_catalog["commissions"],
                rubric_sha_by_cid,
                seed=PAIRED_ORDER_SEED,
                matched_window_max_skew_minutes=30,
            )
            if sched != expected_sched:
                errors.append("paired_schedule does not match deterministic recomputation from seed")

    # Budget, recovery, cost, human audit, and stats checks
    budget = protocol.get("budget_envelope") or {}
    expected_budget = {
        "max_wall_clock_sec": 1800,
        "max_tokens_per_attempt": 400000,
        "max_research_requests": 120,
        "max_research_bytes": 52428800,
        "formal_attempts_per_commission": 1,
    }
    for k, exp_val in expected_budget.items():
        if budget.get(k) != exp_val:
            errors.append(f"budget_envelope.{k}={budget.get(k)!r} != {exp_val!r}")

    rec = protocol.get("recovery_policy") or {}
    if (
        rec.get("task_difficulty_or_model_error_retry_permitted") is not False
        or rec.get("archive_all_attempts_including_failed_and_timed_out") is not True
        or rec.get("include_failed_and_timed_out_in_cost_per_effective_delivery") is not True
        or rec.get("requires_host_verification") is not True
    ):
        errors.append("recovery_policy missing strict infra-only retry or full-attempt cost archival lock")

    cost = protocol.get("cost_accounting") or {}
    req_cost_fields = set(cost.get("required_fields") or [])
    if not set(COST_METRIC_FIELDS).issubset(req_cost_fields):
        errors.append(f"cost_accounting missing required fields: {sorted(set(COST_METRIC_FIELDS) - req_cost_fields)}")
    if cost.get("separate_subscription_cash_from_api_equivalent") is not True:
        errors.append("cost_accounting must explicitly separate subscription_cash_usd from api_equivalent_usd")
    if set(cost.get("tracked_stages") or []) != {"author", "judge", "human_audit"}:
        errors.append(f"cost_accounting.tracked_stages invalid: {cost.get('tracked_stages')!r}")

    audit_plan = protocol.get("human_audit_plan") or {}
    preselected = audit_plan.get("preselected_commission_ids") or []
    if (
        audit_plan.get("seed") != HUMAN_AUDIT_SEED
        or audit_plan.get("random_audit_count") != 7
        or len(preselected) != 7
        or audit_plan.get("mandatory_audit_rate") != 1.0
        or "severe_misdelivery" not in (audit_plan.get("mandatory_audit_triggers") or [])
    ):
        errors.append("human_audit_plan missing required 7/32 stratified cohort or 100% severe_misdelivery trigger")
    strat_counts = audit_plan.get("stratified_per_class_counts") or {}
    if not all(int(strat_counts.get(c, 0)) >= 1 for c in EXPECTED_CLASS_CODES):
        errors.append(f"human_audit_plan not stratified across all 4 classes: {strat_counts}")
    if p4_catalog is not None and p5_manifest is not None:
        rubric_sha_by_cid = {str(e["commission_id"]): str(e["rubric_sha256"]) for e in p5_manifest.get("commissions") or []}
        expected_audit = build_human_audit_plan(p4_catalog["commissions"], rubric_sha_by_cid, seed=HUMAN_AUDIT_SEED)
        if audit_plan != expected_audit:
            errors.append("human_audit_plan does not match deterministic recomputation from seed")

    judge_proto = protocol.get("judge_protocol") or {}
    default_judge_spec = JUDGE_BACKENDS[DEFAULT_JUDGE_BACKEND]
    expected_judge_proto = {
        "mode": "single_blinded_cross_family",
        "backend": default_judge_spec.name,
        "model": default_judge_spec.default_model,
        "effort": default_judge_spec.default_effort,
        "reviewer_family": default_judge_spec.reviewer_family,
        "prompt_version": JUDGE_V2_PROMPT_VERSION,
        "prompt_sha256": JUDGE_V2_PROMPT_SHA256,
        "per_attempt_timeout_sec": DEFAULT_JUDGE_TIMEOUT_SECONDS,
        "max_workers": 2,
        "seatbelt_required": True,
    }
    for k, exp_val in expected_judge_proto.items():
        if judge_proto.get(k) != exp_val:
            errors.append(f"judge_protocol.{k}={judge_proto.get(k)!r} != {exp_val!r}")

    stats = protocol.get("statistical_analysis") or {}
    non_silent = set(stats.get("explicit_non_silent_reporting") or [])
    if (
        stats.get("paired_table_format") != "2x2"
        or stats.get("primary_hypothesis_test") != "exact_two_sided_mcnemar"
        or stats.get("paired_ci_method") != "newcombe_method_10_95pct"
        or stats.get("per_class_slice_n") != 8
        or not {"unresolved_judge", "infra_failure"}.issubset(non_silent)
    ):
        errors.append("statistical_analysis rules missing required paired test/CI/non-silent reporting locks")

    ok = not errors
    return {
        "gate": "G8",
        "title": "Frozen Phase 7 experiment protocol",
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "metrics": {
            "protocol_present": True,
            "protocol_sha256": recorded_proto_sha,
            "recomputed_protocol_sha256": recomputed_proto_sha,
            "authorized": authorized,
            "authorization_state": authorization_state,
            "formal_author_runs": scope.get("formal_author_runs"),
            "first_arm_counts": first_arm_counts,
            "human_audit_random_count": len(preselected),
        },
        "errors": errors,
    }


def render_g1_g8_checklist_markdown(checklist: Mapping[str, Any]) -> str:
    """Render human-readable Markdown checklist for ``g1_g8_release_checklist.md``."""
    lines = [
        "# Phase 6 — Automated G1–G8 Release Readiness Gate Checklist",
        "",
        f"- **Schema**: `{checklist['schema']}`",
        f"- **Overall Release Status**: **{checklist['overall_status']}**",
        f"- **Phase 7 Authorized**: `{checklist['phase7_authorized']}` (`phase7_launch_allowed={checklist['phase7_launch_allowed']}`)",
        f"- **Frozen Protocol SHA-256**: `{checklist['protocol_sha256']}`",
        "",
        "## Cryptographic Bindings",
        "",
        "| Artifact | Frozen SHA-256 |",
        "|---|---|",
    ]
    bindings = checklist.get("bindings") or {}
    for key in (
        "dataset_sha256",
        "method_sha256",
        "rubric_bank_sha256",
        "assets_manifest_sha256",
        "snapshot_sqlite_sha256",
    ):
        lines.append(f"| `{key}` | `{bindings.get(key) or 'MISSING'}` |")

    lines.extend(
        [
            "",
            "## Gate Summary (G1–G8)",
            "",
            "| Gate | Requirement | Status | Key Evidence / Diagnostics |",
            "|---|---|---|---|",
        ]
    )
    gates = checklist["gates"]
    for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"):
        g = gates[gid]
        if g["errors"]:
            detail = "; ".join(g["errors"][:3])
        elif gid == "G7" and g["status"] == "PENDING_CALIBRATION":
            detail = "Awaiting Phase 6C `judge_calibration_report.json`"
        elif gid == "G7" and g["status"] == "PASS_PENDING_HUMAN_COSIGN":
            m = g["metrics"]
            detail = (
                f"Technical PASS (`{m['agreement_count']}/{m['total_cases']}`, "
                f"`severe_error_false_passes={m['severe_error_false_passes']}`, "
                f"`blinding_leaks={m['blinding_leaks']}`); awaiting human co-sign"
            )
        else:
            m = g.get("metrics") or {}
            compact = ", ".join(
                f"{k}={v}"
                for k, v in list(m.items())[:4]
                if not isinstance(v, (dict, list))
            )
            detail = compact or "Verified"
        lines.append(f"| **{gid}** | {g['title']} | **{g['status']}** | {detail} |")

    lines.append("")
    failed = [gid for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8") if gates[gid]["status"] == "FAIL"]
    if failed:
        lines.extend(["## Failing Gate Details", ""])
        for gid in failed:
            lines.append(f"### {gid} — {gates[gid]['title']}")
            for err in gates[gid]["errors"]:
                lines.append(f"- {err}")
            lines.append("")
    return "\n".join(lines)


def evaluate_g1_g8_gates(
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    output_dir: Path | None = None,
    protocol: Mapping[str, Any] | None = None,
    leakage_audit: Mapping[str, Any] | None = None,
    judge_calibration_path: Path | None = None,
    verify_live_method_runtime: bool = True,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Evaluate all 8 G1–G8 release readiness gates fail-closed and optionally emit checklist artifacts."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)
    out_dir = Path(output_dir).resolve() if output_dir is not None else (broot / "phase6")

    if leakage_audit is None:
        leakage_audit = run_leakage_and_blinding_audit(
            repo_root=repo_root,
            benchmark_root=broot,
            output_dir=out_dir,
            write_outputs=False,
        )

    gates: dict[str, dict[str, Any]] = {
        "G1": _eval_g1(repo_root, broot),
        "G2": _eval_g2(broot, leakage_audit),
        "G3": _eval_g3(broot),
        "G4": _eval_g4(repo_root, broot),
        "G5": _eval_g5(repo_root, broot, verify_runtime_binaries=verify_live_method_runtime),
        "G6": _eval_g6(repo_root, broot),
        "G7": _eval_g7(broot, judge_calibration_path=judge_calibration_path, repo_root=repo_root),
        "G8": _eval_g8(repo_root, broot, protocol=protocol),
    }

    gate_statuses = {gid: gates[gid]["status"] for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8")}
    failed_gates = [gid for gid, st in gate_statuses.items() if st == "FAIL"]
    passed_gates = [gid for gid, st in gate_statuses.items() if st == "PASS"]
    pending_gates = [gid for gid, st in gate_statuses.items() if st in {"PENDING_CALIBRATION", "PASS_PENDING_HUMAN_COSIGN"}]

    if failed_gates:
        overall_status = "FAIL"
    elif len(passed_gates) == 8:
        overall_status = "ALL_GATES_PASS_READY_FOR_AUTHORIZATION"
    elif gate_statuses["G7"] == "PASS_PENDING_HUMAN_COSIGN" and len(passed_gates) == 7:
        overall_status = "G1_G6_G8_PASS_G7_PENDING_HUMAN_COSIGN"
    elif gate_statuses["G7"] == "PENDING_CALIBRATION" and len(passed_gates) == 7:
        overall_status = "G1_G6_G8_PASS_G7_PENDING_CALIBRATION"
    else:
        overall_status = "INCOMPLETE"

    g8_metrics = gates["G8"].get("metrics") or {}
    phase7_authorized = bool(g8_metrics.get("authorized") is True and g8_metrics.get("authorization_state") == "SIGNED_AUTHORIZED")
    phase7_launch_allowed = bool(overall_status == "ALL_GATES_PASS_READY_FOR_AUTHORIZATION" and phase7_authorized)

    p3_m, _ = _load_json_safe(broot / "phase3" / "method_fingerprint_manifest.json")
    p4_c, _ = _load_json_safe(broot / "phase4" / "formal_dataset_catalog.json")
    p5_m, _ = _load_json_safe(broot / "phase5" / "rubric_freeze_manifest.json")
    assets_path = repo_root / "domain" / "assets.json"
    bindings = {
        "dataset_sha256": (p4_c or {}).get("dataset_sha256"),
        "method_sha256": (p3_m or {}).get("method_sha256"),
        "rubric_bank_sha256": (p5_m or {}).get("rubric_bank_sha256"),
        "assets_manifest_sha256": document_sha256(assets_path) if assets_path.is_file() else None,
        "snapshot_sqlite_sha256": ((p4_c or {}).get("snapshot_pointer") or {}).get("sqlite_sha256"),
    }

    checklist: dict[str, Any] = {
        "schema": CHECKLIST_SCHEMA,
        "overall_status": overall_status,
        "all_evaluated_gates_ok": len(failed_gates) == 0,
        "all_eight_gates_passed": len(passed_gates) == 8,
        "gates_passed_count": len(passed_gates),
        "gates_failed_count": len(failed_gates),
        "gates_pending_count": len(pending_gates),
        "gate_statuses": gate_statuses,
        "protocol_sha256": g8_metrics.get("protocol_sha256"),
        "phase7_authorized": phase7_authorized,
        "phase7_launch_allowed": phase7_launch_allowed,
        "bindings": bindings,
        "gates": gates,
    }

    if write_outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(out_dir / "g1_g8_release_checklist.json", checklist)
        md_text = render_g1_g8_checklist_markdown(checklist)
        atomic_write_bytes(out_dir / "g1_g8_release_checklist.md", md_text.encode("utf-8"))

    return checklist


def run_phase6_release_verification(
    *,
    repo_root: Path = REPO_ROOT,
    benchmark_root: Path | None = None,
    output_dir: Path | None = None,
    verify_existing_protocol: bool = False,
    judge_calibration_path: Path | None = None,
    verify_live_method_runtime: bool = True,
) -> dict[str, Any]:
    """End-to-end Phase 6B orchestrator: freeze protocol, run leakage audit, and evaluate G1–G8."""
    repo_root = Path(repo_root).resolve()
    broot = _resolve_benchmark_root(repo_root, benchmark_root)
    out_dir = Path(output_dir).resolve() if output_dir is not None else (broot / "phase6")
    out_dir.mkdir(parents=True, exist_ok=True)

    protocol_path = out_dir / "experiment_protocol_frozen.json"
    if verify_existing_protocol:
        protocol, err = _load_json_safe(protocol_path)
        if err or protocol is None:
            raise FileNotFoundError(f"Existing experiment_protocol_frozen.json unreadable: {err}")
    else:
        protocol = build_frozen_experiment_protocol(
            repo_root=repo_root,
            benchmark_root=broot,
            output_path=protocol_path,
            verify_live_digests=True,
            verify_runtime_binaries=verify_live_method_runtime,
        )

    leakage_audit = run_leakage_and_blinding_audit(
        repo_root=repo_root,
        benchmark_root=broot,
        output_dir=out_dir,
        write_outputs=True,
    )

    checklist = evaluate_g1_g8_gates(
        repo_root=repo_root,
        benchmark_root=broot,
        output_dir=out_dir,
        protocol=protocol,
        leakage_audit=leakage_audit,
        judge_calibration_path=judge_calibration_path,
        verify_live_method_runtime=verify_live_method_runtime,
        write_outputs=True,
    )

    # Final self-hygiene check over all 5 generated phase6 deliverables (zero personal paths or secrets).
    generated_files = (
        out_dir / "experiment_protocol_frozen.json",
        out_dir / "leakage_and_blinding_audit.json",
        out_dir / "leakage_and_blinding_audit.md",
        out_dir / "g1_g8_release_checklist.json",
        out_dir / "g1_g8_release_checklist.md",
    )
    self_hygiene_violations: list[dict[str, str]] = []
    for gf in generated_files:
        if not gf.is_file():
            continue
        txt = gf.read_text(encoding="utf-8")
        v, _ = _scan_text_for_leaks(txt, _safe_relpath(gf, repo_root), strict_security_tokens=True)
        self_hygiene_violations.extend(v)
    if self_hygiene_violations:
        raise ValueError(f"Generated Phase 6 deliverables failed self-hygiene check: {self_hygiene_violations}")

    return {
        "protocol": protocol,
        "leakage_audit": leakage_audit,
        "checklist": checklist,
        "outputs": [_safe_relpath(gf, repo_root) for gf in generated_files],
    }


__all__ = [
    "CHECKLIST_SCHEMA",
    "HUMAN_AUDIT_SEED",
    "LEAKAGE_AUDIT_SCHEMA",
    "PAIRED_ORDER_SEED",
    "PHASE7_LOCKED_STATUS",
    "PROTOCOL_FROZEN_AT_UTC",
    "PROTOCOL_SCHEMA",
    "PROTOCOL_VERSION",
    "build_frozen_experiment_protocol",
    "build_human_audit_plan",
    "build_paired_schedule",
    "compute_protocol_sha256",
    "evaluate_g1_g8_gates",
    "recompute_dataset_sha256",
    "recompute_method_sha256",
    "recompute_rubric_bank_sha256",
    "render_g1_g8_checklist_markdown",
    "render_leakage_and_blinding_audit_markdown",
    "run_leakage_and_blinding_audit",
    "run_phase6_release_verification",
]
