#!/usr/bin/env python3
"""Phase 3 Method v2 Freeze & Capability Verification.

Freezes the aligned TianGong Method v2 (`@tiangong-lca/cli@0.4.6`, `@tiangong-lca/tidas-sdk@0.9.0`,
Node `v24.19.0`, pure-TS CoW shim, 25 adapted skills, P1-P3/P5, closure governance ledgers) and
emits all 5 Phase 3 deliverables under `runs/benchmark_v2/phase3/`:
  1. `method_release_notes.md`
  2. `upstream_capability_mapping.csv`
  3. `technical_diff_and_exclusions.md`
  4. `method_fingerprint_manifest.json`
  5. `method_capability_verification.json`
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.clean_intake import (
    build_raw_commission,
    materialize_clean_sample_workspace,
    verify_author_workspace_clean,
)
from lci_bench.experiment_runner import _cow_copy_tree, _seed_offline_contacts
from lci_bench.official_cli import CLI_ENTRY, CLI_ENV, CLI_VERSION, NODE_BIN, NODE_TOOLCHAIN, TOOLCHAIN, _find_node_binary
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.schemas import atomic_write_json, sha256_file
from lci_bench.store import CorpusStore, TidasStore
from lci_bench.tool_boundary import scientific_queue
from lci_bench.workspace_assets import (
    DOMAIN,
    INDEX_NAME,
    MANIFEST as ASSETS_MANIFEST,
    TIANGONG_WORKFLOW_SKILLS,
    asset_digests,
    mount_assets,
    sha256,
    verify_assets,
)
from scripts.audit_leakage_and_rules import audit as audit_leakage_and_rules
from scripts.preflight_workspace import preflight

DEFAULT_OUT_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase3"
DEFAULT_BASE_SNAPSHOT = REPO_ROOT / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
DEFAULT_SIGNATURES = REPO_ROOT / "runs" / "benchmark_v2" / "dev_eval_reference" / "supplemented_signatures.json"

METHOD_FREEZE_SCHEMA = "lci-bench.method-freeze.v2"
METHOD_VERIFICATION_SCHEMA = "lci-bench.phase3-method-verification.v2"
EXPECTED_CLI_VERSION = "0.4.6"
EXPECTED_SDK_VERSION = "0.9.0"
EXPECTED_NODE_VERSION = "v24.19.0"
EXPECTED_TOTAL_SKILLS = 25
EXPECTED_STOCK_SKILLS = 22
EXCLUDED_UPSTREAM_SKILLS: tuple[str, ...] = (
    "current-account-dataset-review",
    "tiangong-lca-remote-ops",
)

LAYER3_FORBIDDEN_ON_GENERIC: tuple[str, ...] = (
    ".venv/bin/tiangong-lca",
    ".venv/bin/tiangong-lci-tools",
    "tools/ts",
    "tools/skill_cli",
    ".toolchain/tiangong-lca",
    "docs/PRINCIPLES_AND_DATA_RULES.md",
    "docs/SHARED_TOOLING_GUIDE.md",
    ".control",
    "skills",
    ".agents/skills",
)

PERSONAL_OR_SECRET_RE = re.compile(
    r"/(?:Users|home)/[^\s\"'<>`]+|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{20,}"
)

SYNTH_PROCESS_UUID = "44444444-5555-4666-8777-888888888801"
SYNTH_COPROD_PROCESS_UUID = "44444444-5555-4666-8777-888888888802"
SYNTH_SOURCE_UUID = "44444444-5555-4666-8777-888888888804"
SYNTH_RECYCLE_FLOW_UUID = "44444444-5555-4666-8777-888888888809"
SYNTH_VERSION = "01.01.000"


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _find_cli_entry(repo_root: Path) -> Path:
    if CLI_ENV in os.environ:
        entry = Path(os.environ[CLI_ENV]).expanduser().resolve(strict=True)
    else:
        roots = (repo_root, repo_root.parent / "tiangong-lca-workbench")
        rel_candidates = (
            Path(f".toolchain/cli/{CLI_VERSION}") / CLI_ENTRY,
            Path(f".toolchain/package-tools/cli-{CLI_VERSION}") / CLI_ENTRY,
            Path("installation/cli") / CLI_ENTRY,
        )
        entry = next(
            (candidate for rel in rel_candidates for root in roots if (candidate := root / rel).is_file()),
            None,
        )
    if entry is None or not entry.is_file():
        raise FileNotFoundError(f"Installed @tiangong-lca/cli@{CLI_VERSION} entry not found")
    return entry


def _hash_tree(root: Path, base: Path, *, exclude_files: set[str] | None = None) -> dict[str, str]:
    excluded = exclude_files or set()
    digests: dict[str, str] = {}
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
        digests[rel] = sha256(path)
    return dict(sorted(digests.items()))


def build_method_fingerprint_manifest(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Compute the deterministic cryptographic Method v2 fingerprint manifest."""
    repo_root = Path(repo_root).resolve()
    if CLI_VERSION != EXPECTED_CLI_VERSION:
        raise ValueError(f"Expected CLI_VERSION={EXPECTED_CLI_VERSION}, got {CLI_VERSION}")

    verified_assets = verify_assets()
    if verified_assets != asset_digests():
        raise ValueError("domain/assets.json does not match live asset_digests()")

    tools_py = sorted(p.relative_to(repo_root).as_posix() for p in (repo_root / "tools").rglob("*.py"))
    if tools_py:
        raise ValueError(f"Python files found under tools/: {tools_py}")

    cli_entry = _find_cli_entry(repo_root)
    cli_pkg_path = cli_entry.parent.parent / "package.json"
    cli_pkg = json.loads(cli_pkg_path.read_text(encoding="utf-8"))
    if cli_pkg.get("name") != "@tiangong-lca/cli" or cli_pkg.get("version") != EXPECTED_CLI_VERSION:
        raise ValueError(f"CLI package mismatch: {cli_pkg.get('name')}@{cli_pkg.get('version')}")

    sdk_pkg_path = cli_entry.parent.parent.parent / "tidas-sdk" / "package.json"
    sdk_pkg = json.loads(sdk_pkg_path.read_text(encoding="utf-8"))
    sdk_version = str(sdk_pkg.get("version") or "")
    if sdk_pkg.get("name") != "@tiangong-lca/tidas-sdk" or sdk_version != EXPECTED_SDK_VERSION:
        raise ValueError(f"SDK package mismatch: {sdk_pkg.get('name')}@{sdk_version}")

    node_bin = _find_node_binary(repo_root)
    if node_bin is None or not os.access(node_bin, os.X_OK):
        raise FileNotFoundError("Bundled Node 24 binary not found")
    node_version = subprocess.check_output([str(node_bin), "--version"], text=True, timeout=20).strip()
    if node_version != EXPECTED_NODE_VERSION:
        raise ValueError(f"Expected Node {EXPECTED_NODE_VERSION}, got {node_version}")

    provenance_path = repo_root / "domain" / "skills" / "UPSTREAM_PROVENANCE.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    upstream_sources = provenance["upstream_sources"]

    skills_root = repo_root / "domain" / "skills"
    skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
    skill_names = [p.name for p in skill_dirs]
    if len(skill_names) != EXPECTED_TOTAL_SKILLS:
        raise ValueError(f"Expected {EXPECTED_TOTAL_SKILLS} skills under domain/skills/, found {len(skill_names)}")
    for excluded_name in EXCLUDED_UPSTREAM_SKILLS:
        if excluded_name in skill_names or (skills_root / excluded_name).exists():
            raise ValueError(f"Excluded production skill present under domain/skills/: {excluded_name}")

    stock_skills = [name for name in skill_names if name not in TIANGONG_WORKFLOW_SKILLS]
    if len(stock_skills) != EXPECTED_STOCK_SKILLS:
        raise ValueError(f"Expected {EXPECTED_STOCK_SKILLS} stock skills, found {len(stock_skills)}")

    skill_trees: dict[str, Any] = {}
    for skill_dir in skill_dirs:
        files_map = _hash_tree(skill_dir, repo_root)
        skill_trees[skill_dir.name] = {
            "file_count": len(files_map),
            "tree_sha256": _canonical_sha256(files_map),
            "files": files_map,
        }

    domain_docs = _hash_tree(repo_root / "domain" / "docs", repo_root)
    domain_guidance = _hash_tree(repo_root / "domain" / "guidance", repo_root)
    domain_guardrails = {
        "domain/guardrails/flow-guardrails.json": sha256(repo_root / "domain" / "guardrails" / "flow-guardrails.json"),
        "domain/guardrails/policy.json": sha256(repo_root / "domain" / "guardrails" / "policy.json"),
    }
    tools_ts = _hash_tree(repo_root / "tools" / "ts", repo_root)
    tools_skill_cli = _hash_tree(repo_root / "tools" / "skill_cli", repo_root)
    tools_workspace = _hash_tree(repo_root / "tools" / "workspace", repo_root)

    core_manifest: dict[str, Any] = {
        "schema": METHOD_FREEZE_SCHEMA,
        "cli_version": EXPECTED_CLI_VERSION,
        "sdk_version": EXPECTED_SDK_VERSION,
        "node_version": EXPECTED_NODE_VERSION,
        "upstream_provenance": {
            "workbench_repository": upstream_sources["workbench_repository"],
            "workbench_commit": upstream_sources["workbench_commit"],
            "workbench_commit_short": upstream_sources["workbench_commit_short"],
            "workbench_unified_overlay_commit": upstream_sources["workbench_unified_overlay_commit"],
            "skills_lock": upstream_sources["skills_lock"],
        },
        "runtime_digests": {
            "cli_entry": {
                "logical_path": (TOOLCHAIN / CLI_ENTRY).as_posix(),
                "package": "@tiangong-lca/cli",
                "version": EXPECTED_CLI_VERSION,
                "sha256": sha256(cli_entry),
            },
            "cli_package_json": {
                "logical_path": (TOOLCHAIN / "node_modules/@tiangong-lca/cli/package.json").as_posix(),
                "sha256": sha256(cli_pkg_path),
            },
            "sdk_package_json": {
                "logical_path": (TOOLCHAIN / "node_modules/@tiangong-lca/tidas-sdk/package.json").as_posix(),
                "package": "@tiangong-lca/tidas-sdk",
                "version": EXPECTED_SDK_VERSION,
                "sha256": sha256(sdk_pkg_path),
            },
            "node_binary": {
                "logical_path": (NODE_TOOLCHAIN / NODE_BIN).as_posix(),
                "version": EXPECTED_NODE_VERSION,
                "sha256": sha256(node_bin),
            },
        },
        "domain_assets_manifest": {
            "path": "domain/assets.json",
            "sha256": sha256(ASSETS_MANIFEST),
            "asset_count": len(verified_assets),
            "verified": True,
        },
        "skills": {
            "total_count": len(skill_names),
            "stock_count": len(stock_skills),
            "workflow_skills": sorted(TIANGONG_WORKFLOW_SKILLS),
            "excluded_upstream_skills": list(EXCLUDED_UPSTREAM_SKILLS),
            "provenance_path": "domain/skills/UPSTREAM_PROVENANCE.json",
            "provenance_sha256": sha256(provenance_path),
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
            "zero_python_files_under_tools": True,
            "pure_ts_lca_cow_shim": True,
            "remote_mutations_disabled": True,
            "personal_paths_absent": True,
        },
    }
    method_sha256 = _canonical_sha256(core_manifest)
    return {**core_manifest, "method_sha256": method_sha256}


def build_upstream_capability_rows(repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    """Build 1-to-1 mapping rows from upstream capabilities/skills/docs/CLI to benchmark targets."""
    repo_root = Path(repo_root).resolve()
    provenance = json.loads((repo_root / "domain" / "skills" / "UPSTREAM_PROVENANCE.json").read_text(encoding="utf-8"))

    rows: list[dict[str, str]] = [
        # Runtime & CLI
        {
            "component_id": "runtime:tiangong-lca-cli",
            "category": "cli_runtime",
            "upstream_source": "@tiangong-lca/cli@0.4.6",
            "upstream_path_or_symbol": "bin/tiangong-lca.js",
            "adaptation_status": "synced",
            "benchmark_target_path": "lci_bench/official_cli.py",
            "notes": "Offline mounted @tiangong-lca/cli@0.4.6 runtime confined under macOS Seatbelt with zero network access.",
        },
        {
            "component_id": "runtime:tidas-sdk",
            "category": "cli_runtime",
            "upstream_source": "@tiangong-lca/tidas-sdk@0.9.0",
            "upstream_path_or_symbol": "@tiangong-lca/tidas-sdk",
            "adaptation_status": "synced",
            "benchmark_target_path": "tools/ts/src/tidas-flow-sdk.mjs",
            "notes": "In-process TIDAS SDK 0.9.0 validation and Flow construction (CLI #425 + referenceToCommissioner rules).",
        },
        {
            "component_id": "runtime:node-24",
            "category": "cli_runtime",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": ".toolchain/node/24.19.0/bin/node",
            "adaptation_status": "synced",
            "benchmark_target_path": "lci_bench/official_cli.py",
            "notes": "Node.js v24.19.0 native TypeScript and node:sqlite runtime mounted into Layer 2 (.toolchain/node) and Layer 3.",
        },
        {
            "component_id": "cli:pure-ts-cow-shim",
            "category": "cli_adapter",
            "upstream_source": "@tiangong-lca/cli@0.4.6 (offline CoW adaptation)",
            "upstream_path_or_symbol": "tiangong-lca",
            "adaptation_status": "adapted",
            "benchmark_target_path": "tools/ts/src/bench-lca-shim.ts;tools/ts/src/lca-cow.ts",
            "notes": "Pure TypeScript CoW SQLite adapter eliminating legacy Python lci_bench.cli_tools subprocess hop; merges staged Flows/Sources (PIT-004); blocks remote mutations with MUTATION_DISABLED.",
        },
        # Docs & guardrails
        {
            "component_id": "doc:principles-tg-data-defaults-v3",
            "category": "domain_doc",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "docs/principles.md (P1-P3, P5; P4 local)",
            "adaptation_status": "synced",
            "benchmark_target_path": "domain/docs/PRINCIPLES_AND_DATA_RULES.md",
            "notes": "TG-DATA-DEFAULTS v3 P1-P3 & P5 synced; P4 scoped to isolated local CoW workspace.",
        },
        {
            "component_id": "doc:data-rules",
            "category": "domain_doc",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "docs/data-rules.md",
            "adaptation_status": "synced",
            "benchmark_target_path": "domain/docs/PRINCIPLES_AND_DATA_RULES.md",
            "notes": "Admission boundaries, triple mass balance, five waste families, bilingual rules, and lookup/dedup/reference protocol.",
        },
        {
            "component_id": "doc:pitfalls-046",
            "category": "domain_doc",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "docs/pitfalls.md (PIT-002..PIT-006)",
            "adaptation_status": "synced",
            "benchmark_target_path": "domain/docs/PRINCIPLES_AND_DATA_RULES.md",
            "notes": "Updated for @tiangong-lca/cli@0.4.6 / SDK 0.9.0 (CLI #425, referenceToCommissioner, PIT-002 allocations/shadowing, PIT-004 staged Flow merge).",
        },
        {
            "component_id": "doc:shared-tooling-guide",
            "category": "domain_doc",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "docs/SHARED_TOOLING_GUIDE.md",
            "adaptation_status": "synced",
            "benchmark_target_path": "domain/docs/SHARED_TOOLING_GUIDE.md",
            "notes": "Updated for 0.4.6 pure-TS shim, closure governance ledgers, and Layer 2 lci-ws CLI.",
        },
        {
            "component_id": "guardrails:universal-policy-and-flow",
            "category": "guardrails",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": ".control/policy.json;.control/flow-guardrails.json",
            "adaptation_status": "adapted",
            "benchmark_target_path": "domain/guardrails/policy.json;domain/guardrails/flow-guardrails.json",
            "notes": "Purified to universal scientific guardrails only; EF 3.1 protected UUID index stays strictly host-side via trusted science queue.",
        },
        # Closure governance & scientific tools
        {
            "component_id": "tool:closure-target-dispositions",
            "category": "scientific_tool",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "target-dispositions.json (6-state audit)",
            "adaptation_status": "synced",
            "benchmark_target_path": "tools/ts/src/closure.ts",
            "notes": "Audits 6 canonical target disposition states against staged Process QRefs and exchanges.",
        },
        {
            "component_id": "tool:closure-allocation-ledger",
            "category": "scientific_tool",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "allocation-ledger.json",
            "adaptation_status": "synced",
            "benchmark_target_path": "tools/ts/src/closure.ts",
            "notes": "Audits additive/subdivision/system_expansion ledgers, share sum = 1, unit loads b_i, conservation, and staged Process cross-checks.",
        },
        {
            "component_id": "tool:closure-evidence-anchors",
            "category": "scientific_tool",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "evidence-anchors.json",
            "adaptation_status": "synced",
            "benchmark_target_path": "tools/ts/src/closure.ts",
            "notes": "Verifies regular-file workspace-relative source_relpath and exact 64-hex source_sha256 digests.",
        },
        {
            "component_id": "tool:flow-4layer-cli",
            "category": "scientific_tool",
            "upstream_source": "tiangong-lca-workbench@2e90b6d",
            "upstream_path_or_symbol": "tiangong-lci-tools flow",
            "adaptation_status": "adapted",
            "benchmark_target_path": "tools/ts/src/flow-tool.ts;tools/ts/src/tidas-flow-sdk.mjs",
            "notes": "4-layer SDK + CLI + hygiene + host-side EF 3.1 protection flow builder and validator.",
        },
        {
            "component_id": "tool:flow-candidates-query",
            "category": "scientific_tool",
            "upstream_source": "icml-benchmark-extension",
            "upstream_path_or_symbol": "tiangong-lci-tools flow candidates",
            "adaptation_status": "retained_icml_value_add",
            "benchmark_target_path": "tools/ts/src/flow-tool.ts",
            "notes": "Indexed visible supplier/waste-treatment process query by Flow UUID, version, and Output/Input direction.",
        },
        {
            "component_id": "tool:joint-account-reconciler",
            "category": "scientific_tool",
            "upstream_source": "icml-benchmark-extension",
            "upstream_path_or_symbol": "tiangong-lci-tools evidence-table account",
            "adaptation_status": "retained_icml_value_add",
            "benchmark_target_path": "tools/ts/src/joint-account.ts;tools/ts/src/evidence-table.ts",
            "notes": "Reproducible attributional joint-production batch conservation checker.",
        },
        {
            "component_id": "tool:physical-projection",
            "category": "scientific_tool",
            "upstream_source": "icml-benchmark-extension",
            "upstream_path_or_symbol": "tiangong-lci-tools projection",
            "adaptation_status": "retained_icml_value_add",
            "benchmark_target_path": "tools/ts/src/projection.ts",
            "notes": "Explicit mass-unit input/output ledger and direct biosphere climate projection.",
        },
        {
            "component_id": "tool:maintenance-impact-probe",
            "category": "scientific_tool",
            "upstream_source": "icml-benchmark-extension",
            "upstream_path_or_symbol": "tiangong-lci-tools impact-probe",
            "adaptation_status": "retained_icml_value_add",
            "benchmark_target_path": "lci_bench/checks/science_probe.py",
            "notes": "Bounded downstream consumer LCIA and visible-route dependency probe via trusted science queue.",
        },
    ]

    # 16 adapted operational skills
    for skill_name, meta in sorted(provenance["adapted_operational_skills_16"].items()):
        rows.append(
            {
                "component_id": f"skill:{skill_name}",
                "category": "skill_operational",
                "upstream_source": f"{meta['upstream_repo']}@{meta['upstream_commit'][:12]}",
                "upstream_path_or_symbol": f"skills/{skill_name}",
                "adaptation_status": "adapted",
                "benchmark_target_path": f"domain/skills/{skill_name}/SKILL.md",
                "notes": str(meta["notes"]),
            }
        )

    # 6 adapted retrieval & parsing skills
    for skill_name, meta in sorted(provenance["adapted_retrieval_and_parsing_skills_6"].items()):
        rows.append(
            {
                "component_id": f"skill:{skill_name}",
                "category": "skill_retrieval_parsing",
                "upstream_source": f"{meta['upstream_repo']}@{meta['upstream_commit'][:12]}",
                "upstream_path_or_symbol": f"skills/{skill_name}",
                "adaptation_status": "adapted",
                "benchmark_target_path": f"domain/skills/{skill_name}/SKILL.md",
                "notes": str(meta["notes"]),
            }
        )

    # 3 synced methodology workflow skills + references
    for skill_name, meta in sorted(provenance["methodology_workflow_skills_3"].items()):
        rows.append(
            {
                "component_id": f"skill:{skill_name}",
                "category": "skill_methodology",
                "upstream_source": f"{meta['upstream_repo']}@{meta['upstream_commit'][:7]}",
                "upstream_path_or_symbol": f"skills/{skill_name}",
                "adaptation_status": "synced",
                "benchmark_target_path": f"domain/skills/{skill_name}/SKILL.md",
                "notes": str(meta["notes"]),
            }
        )

    for ref_name, status, note in (
        (
            "industrial-calculations.md",
            "synced",
            "Synced industrial calculation and triple mass-balance reference under lci-scientific-modeling.",
        ),
        (
            "waste-treatment.md",
            "synced",
            "Synced waste treatment QRef=Input and five non-hazardous disposal family reference.",
        ),
        (
            "topic-electricity.md",
            "synced",
            "Synced electricity modeling reference purified of production case codes (U04-U63).",
        ),
        (
            "joint-account.md",
            "retained_icml_value_add",
            "Retained ICML attributional joint-production accounting reference paired with joint-account.ts.",
        ),
    ):
        rows.append(
            {
                "component_id": f"skill-ref:lci-scientific-modeling/{ref_name}",
                "category": "skill_reference",
                "upstream_source": "tiangong-lca-workbench@2e90b6d" if status == "synced" else "icml-benchmark-extension",
                "upstream_path_or_symbol": f"lci-scientific-modeling/references/{ref_name}",
                "adaptation_status": status,
                "benchmark_target_path": f"domain/skills/lci-scientific-modeling/references/{ref_name}",
                "notes": note,
            }
        )

    # Explicit production-only exclusions
    for skill_name, meta in sorted(provenance["excluded_upstream_skills"].items()):
        rows.append(
            {
                "component_id": f"excluded-skill:{skill_name}",
                "category": "excluded_production",
                "upstream_source": f"{meta['upstream_repo']}@{meta['upstream_commit'][:12]}",
                "upstream_path_or_symbol": f"skills/{skill_name}",
                "adaptation_status": "excluded_production_only",
                "benchmark_target_path": "EXCLUDED",
                "notes": str(meta["reason"]),
            }
        )

    for comp_id, source, symbol, note in (
        (
            "excluded:feishu-multipool-scheduling",
            "tiangong-lca-workbench@2e90b6d",
            "Feishu/Lark claiming; multi-pool worker scheduling; roles/; workflows/",
            "Production task queue & multi-agent pool orchestration excluded from single-workspace benchmark evaluation.",
        ),
        (
            "excluded:remote-platform-mutations",
            "@tiangong-lca/cli@0.4.6",
            "dataset create/save/publish/delete; review submit/resubmit; auth login; remote URL/token flags",
            "Fail-closed in tools/ts/src/lca-cow.ts with MUTATION_DISABLED; all benchmark runs are isolated local CoW workspaces.",
        ),
        (
            "excluded:paid-external-apis-and-keys",
            "tiangong-ai/agent-skills;tiangong-lca/agent-skills",
            "Commercial KB APIs; paid search API keys; bearer-authenticated cloud upload APIs; credential env vars",
            "Stripped from adapted retrieval/parsing skills; replaced with zero-key public scholarly APIs and local workspace extractors.",
        ),
        (
            "excluded:host-browser-and-downloads",
            "tiangong-ai/agent-skills",
            "Host Chrome/CDP cookie reads; stealth browser bypass; ~/Downloads host directory handoffs",
            "Stripped to enforce strict macOS Seatbelt workspace confinement and reproducible proxy-audited acquisition.",
        ),
        (
            "excluded:external-presubmit-reviewer-models",
            "tiangong-lca-workbench@2e90b6d",
            "Heterogeneous external pre-submit reviewer models & signed remote review receipts",
            "Excluded from author method to keep evaluation strictly blinded and free of external model-call leakage.",
        ),
        (
            "excluded:live-account-remote-queries",
            "@tiangong-lca/cli@0.4.6",
            "--scope current-user; --owner; --group-by owner; study report create",
            "Fail-closed in tools/ts/src/lca-cow.ts with OFFLINE_UNAVAILABLE because benchmark workspaces have no live user accounts.",
        ),
    ):
        rows.append(
            {
                "component_id": comp_id,
                "category": "excluded_production",
                "upstream_source": source,
                "upstream_path_or_symbol": symbol,
                "adaptation_status": "excluded_production_only",
                "benchmark_target_path": "EXCLUDED",
                "notes": note,
            }
        )

    valid_statuses = {"adapted", "synced", "retained_icml_value_add", "excluded_production_only"}
    for row in rows:
        if row["adaptation_status"] not in valid_statuses:
            raise ValueError(f"Invalid adaptation_status: {row['adaptation_status']}")
        target = row["benchmark_target_path"]
        if target != "EXCLUDED":
            for part in target.split(";"):
                if not (repo_root / part).exists():
                    raise FileNotFoundError(f"Mapped benchmark target path does not exist: {part}")

    return rows


def render_method_release_notes(manifest: dict[str, Any]) -> str:
    up = manifest["upstream_provenance"]
    skills = manifest["skills"]
    rt = manifest["runtime_digests"]
    lines = [
        "# TianGong LCI Method v2 Release Notes (Phase 3 Freeze)",
        "",
        "## Release Summary",
        "",
        f"- **Schema**: `{manifest['schema']}`",
        f"- **Frozen Canonical Method Digest (`method_sha256`)**: `{manifest['method_sha256']}`",
        f"- **Upstream Alignment**: `{up['workbench_repository']}` commit `{up['workbench_commit_short']}` (`{up['workbench_commit']}`, unified overlay `{up['workbench_unified_overlay_commit'][:7]}`)",
        f"- **Offline CLI / SDK / Runtime**: `@tiangong-lca/cli@{manifest['cli_version']}`, `@tiangong-lca/tidas-sdk@{manifest['sdk_version']}`, Node.js `{manifest['node_version']}`",
        f"- **Assets Manifest (`domain/assets.json`)**: `{manifest['domain_assets_manifest']['asset_count']}` verified files (`sha256`: `{manifest['domain_assets_manifest']['sha256']}`)",
        f"- **Mounted Skill Inventory**: `{skills['total_count']}` skills on `TianGong-Native` (`16` operational + `6` retrieval/parsing + `3` methodology workflow); `{skills['stock_count']}` skills on `TianGong-Native-Stock` (`0` on `Generic-Native` and `TianGong-Tool-Only`)",
        "",
        "## Key Method v2 Upgrades",
        "",
        "1. **Official `@tiangong-lca/cli@0.4.6` & `@tiangong-lca/tidas-sdk@0.9.0` Alignment**:",
        "   - Upgraded offline toolchain mounting (`lci_bench/official_cli.py`) to `@tiangong-lca/cli@0.4.6` with `@tiangong-lca/tidas-sdk@0.9.0` and Node `v24.19.0`.",
        "   - Enforces `CLI #425` parameterless `meanAmount == resultingAmount` checks (`process_exchange_amount_conflict`) and required Process `common:referenceToCommissioner` (`process_commissioner_missing`).",
        f"   - CLI entry SHA-256: `{rt['cli_entry']['sha256']}` | Node binary SHA-256: `{rt['node_binary']['sha256']}`.",
        "2. **Pure TypeScript `tiangong-lca` Copy-on-Write Shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`)**:",
        "   - Eliminates the legacy Python `lci_bench.cli_tools` subprocess hop completely (`zero_python_files_under_tools = true`).",
        "   - Reads the isolated CoW SQLite store via Node 24 native `node:sqlite`, merges co-staged `staging/flows/` and `staging/sources/` automatically during `dataset process validate --checks schema,business,references` (`PIT-004`), and fails closed on all remote write/mutation commands (`MUTATION_DISABLED`) and live user-account queries (`OFFLINE_UNAVAILABLE`).",
        "3. **Synced Principles, Data Rules & 25 Adapted Skills**:",
        "   - Added benchmark-sanitized `domain/docs/PRINCIPLES_AND_DATA_RULES.md` covering `TG-DATA-DEFAULTS` v3 (`P1`–`P3` & `P5`, with `P4` scoped to isolated local workspaces), admission boundaries, triple mass balance, five non-hazardous waste families, bilingual rules, lookup/dedup protocol, and `PIT-002`–`PIT-006`.",
        "   - Synced the `3` methodology workflow skills (`lci-scientific-modeling`, `lci-supply-gap-governance`, `lci-scientific-maintenance`) and adapted `6` open-web/literature retrieval & parsing skills (`web-resource-acquire`, `academic-paper-download`, `lca-sci-search`, `google-patents-fetch`, `figshare-data-download`, `document-granular-decompose`) stripped of credentials, paid APIs, remote uploads, and host browser/`~/Downloads` access.",
        "4. **Unified Closure Governance Ledgers & Retained ICML Scientific Tools**:",
        "   - Extended `tools/ts/src/closure.ts` with optional governance checks for `target-dispositions.json` (6 canonical states), `allocation-ledger.json` (`additive` / `subdivision` / `system_expansion` conservation and staged Process cross-checks), and `evidence-anchors.json` (regular-file workspace-relative SHA-256 checks).",
        "   - Retained ICML scientific value-add diagnostics: `evidence-table account` (`joint-account.ts`), `flow candidates --direction Output|Input`, `projection`, and bounded `impact-probe`.",
        "5. **Strict Layer 2 vs Layer 3 Capability Separation & Production Exclusions**:",
        "   - `Generic-Native` receives full Layer 2 neutral tooling (`.venv/bin/lci-ws`, `schemas/tidas/`, `docs/neutral/`, Node `v24.19.0`) with zero Layer 3 leakage (including `docs/PRINCIPLES_AND_DATA_RULES.md`, `docs/SHARED_TOOLING_GUIDE.md`, `.control/`, `tools/ts/`, `.toolchain/tiangong-lca/`, and `skills/`).",
        "   - Explicitly excluded production-only components: `tiangong-lca-remote-ops`, `current-account-dataset-review`, Feishu/Lark multi-pool scheduling, remote platform mutations, paid external APIs/keys, host Chrome/`~/Downloads` handoffs, and external pre-submit reviewer models.",
        "",
    ]
    return "\n".join(lines)


def render_technical_diff_and_exclusions(manifest: dict[str, Any]) -> str:
    lines = [
        "# Method v2 Technical Diff (`0.4.5 -> 0.4.6`), Pure-TS CoW Shim & Production Exclusions",
        "",
        f"- **Frozen Method Digest**: `{manifest['method_sha256']}`",
        f"- **Runtime Upgrade**: `@tiangong-lca/cli@0.4.5` -> `@tiangong-lca/cli@{manifest['cli_version']}` (`@tiangong-lca/tidas-sdk@{manifest['sdk_version']}`, Node `{manifest['node_version']}`)",
        "",
        "## 1. `@tiangong-lca/cli@0.4.5 -> 0.4.6` & SDK `0.9.0` Behavioral Changes",
        "",
        "| Area | `0.4.5` Baseline | `0.4.6` / SDK `0.9.0` Method v2 | Benchmark Impact & Verification |",
        "|---|---|---|---|",
        "| **`CLI #425` Exchange Amount Consistency** | Parameterless `meanAmount != resultingAmount` divergence was not caught by official CLI alone | Enforced by `@tiangong-lca/cli@0.4.6` (`process_exchange_amount_conflict`) and `tiangong-lci-tools closure` (`exchange-amount-divergence`) | Prevents silent discrepancy between displayed `meanAmount` and solved `resultingAmount` on parameterless exchanges |",
        "| **`common:referenceToCommissioner`** | Not strictly required on `Process` datasets | Required under `administrativeInformation['common:commissionerAndGoal']['common:referenceToCommissioner']` (`process_commissioner_missing`) | All authored Process datasets must cite commissioned Contact or canonical working group Contact in `db/` |",
        "| **`PIT-002` Multi-Product `<allocations>` & Shadowing** | Older multi-product `<allocations>` validation fragility & stale `state=0/20` version shadowing traps | Valid multi-product `<allocations>` (`Σ allocatedFraction = 100`) pass under `0.4.6` while invalid sums fail closed (`allocation_semantics.status = failed`); skills & `PRINCIPLES_AND_DATA_RULES.md` enforce exact version checks | Multi-product allocation workflows pass reliably while catching broken fractions and stale higher-version drafts |",
        "| **`PIT-004` Co-Staged Flow & Source Merge** | `dataset process validate --checks references` required manual `--reference-documents` flags for co-staged Flows | Pure-TS CoW shim automatically collects `staging/flows/` and `staging/sources/` and merges them with baseline `db/` lookups | Net-new Flows and Sources staged alongside a Process validate cleanly in a single command |",
        "| **Flags & Diagnostics (`PIT-003`, `CLI #292`)** | Unstructured parsing and silent overwrites risked truncated diagnostics | `--output` overwrite requires `--force`; `dataset flow validate` rejects `--reference-documents`; skills enforce structured JSON parsing & ISIC Rev.5 depth review | Eliminates SHA-256 substring false hits (`502`/`503`/`504`) and truncated issue inspection |",
        "",
        "## 2. Pure TypeScript CoW Shim vs Legacy Python `lci_bench/cli_tools.py`",
        "",
        "| Dimension | Legacy Python Shim (`lci_bench/cli_tools.py`) | Pure-TS CoW Shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`) |",
        "|---|---|---|",
        "| **Execution Path** | Node wrapper -> Python subprocess (`lci_bench.cli_tools`) -> Node official CLI (double-hop) | Direct Node 24 TypeScript (`bench-lca-shim.ts` -> `lca-cow.ts`) with **zero Python subprocesses** |",
        "| **Database Access** | Python `sqlite3` / `TidasStore` | Native Node 24 `node:sqlite` (`DatabaseSync`, read-only immutable fallback under macOS Seatbelt) |",
        "| **Baseline State Tracking** | Python-side baseline lookup | Attaches host-supplied read-only `LCI_BENCH_BASELINE_INDEX` (`stateCode = 100` unchanged baseline vs `0` modified/new) |",
        "| **Staged Reference Merge (`PIT-004`)** | Manual/partial reference assembly | Automatically resolves and merges co-staged `staging/flows/` & `staging/sources/` into official `0.4.6` reference validation |",
        "| **Remote Write Protection** | Blocked select subcommands in Python | Comprehensive fail-closed guard returning `MUTATION_DISABLED` on `create`/`save`/`publish`/`delete`/`result-group`/`review submit|resubmit`/`auth login` and remote override flags (`--api-base-url`, `--supabase-url`, `--access-token`, etc.), plus `OFFLINE_UNAVAILABLE` on live account scopes |",
        "| **Tools Purity Invariant** | Required Python module hop from `tools/` | `0` `.py` files anywhere under `tools/`; verified by preflight, `test_ts_cli_parity.py`, and `method_fingerprint_manifest.json` |",
        "",
        "## 3. Explicitly Excluded Production-Only Capabilities",
        "",
        "To preserve benchmark fairness, reproducibility, zero leakage, and strict sandbox isolation, the following production workbench capabilities are intentionally **excluded**:",
        "",
        "1. **Excluded Upstream Skills (`domain/skills/` absence enforced)**:",
        "   - `tiangong-lca-remote-ops`: Live authenticated remote platform mutations (`create`, `save`, `publish`, `review submit`).",
        "   - `current-account-dataset-review`: Live remote current-account draft inspection and platform review queue workflows.",
        "2. **Feishu / Lark & Multi-Pool Orchestration**:",
        "   - Task claiming, Feishu status updates, multi-pool worker dispatch, and legacy `roles/` / `workflows/` / `demand.py` / `worker.py` orchestration are excluded; each benchmark trial evaluates a clean single workspace.",
        "3. **Remote Platform Mutations & Live Account Scopes**:",
        "   - Every write/publish/auth/review-submission verb and remote endpoint override flag fails closed with `MUTATION_DISABLED`; live user-account scopes (`--scope current-user`, `--owner`, `study report create`) fail closed with `OFFLINE_UNAVAILABLE`.",
        "4. **Paid External APIs, Credentials & Cloud Upload Parsers**:",
        "   - Commercial knowledge-base keys, paid search API keys, bearer tokens, and external cloud document-upload parsers are stripped from the 6 adapted retrieval/parsing skills in favor of zero-key public scholarly APIs (via the host-audited research proxy) and 100% local workspace extraction.",
        "5. **Host Browser Cookie Handoffs & `~/Downloads` Access**:",
        "   - Headed Chrome/CDP cookie access, stealth browser anti-bot workarounds, and host `~/Downloads` file transfers are stripped to maintain strict macOS Seatbelt confinement.",
        "6. **External Pre-Submit Reviewer Models & Signed Remote Receipts**:",
        "   - Author agents do not invoke external heterogeneous reviewer models prior to submission; evaluation uses the benchmark's decoupled, blinded judge stack.",
        "7. **Host-Only Protected Reference Indices**:",
        "   - `domain/guardrails/ef31-effective-protected-uuid-families.csv.gz` is never mounted in agent workspaces (`ef31_index_mounted_in_workspace = false`); EF 3.1 protection executes exclusively through the trusted host-side science queue (`lci_bench/tool_boundary.py`).",
        "",
    ]
    return "\n".join(lines)


def _run_cmd(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 60,
) -> tuple[int, dict[str, Any] | None, str, str]:
    proc = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    parsed: dict[str, Any] | None = None
    if proc.stdout.strip():
        try:
            loaded = json.loads(proc.stdout)
            if isinstance(loaded, dict):
                parsed = loaded
        except ValueError:
            parsed = None
    return proc.returncode, parsed, proc.stdout, proc.stderr


def _select_clean_snapshot_refs(ws: Path) -> dict[str, Any]:
    """Pick real baseline pure-mass Product flows (preferring one with an indexed QRef producer), sources, and contact."""
    store = TidasStore(ws / "db")

    mass_fp_keys = {
        row["key"]
        for row in store.list_entities(kind="flowproperty", limit=200)
        if (row.get("name_en") or "").strip().lower() == "mass"
    }
    if not mass_fp_keys:
        raise RuntimeError("Mass flowproperty not found in baseline snapshot")

    # Find Product flows that have at least one QRef producer process in baseline DB
    qref_producers: set[str] = set()
    for prow in store.list_entities(kind="process", limit=500):
        for qk in prow.get("qref_flow_keys") or []:
            qref_producers.add(str(qk).lower())

    with_producer: list[dict[str, str]] = []
    other_mass: list[dict[str, str]] = []
    for row in store.list_entities(kind="flow", limit=600):
        doc = store.get("flow", row["uuid"], row["version"])
        body = doc.get("flowDataSet") or {}
        if body.get("modellingAndValidation", {}).get("LCIMethod", {}).get("typeOfDataSet") != "Product flow":
            continue
        fps = body.get("flowProperties", {}).get("flowProperty")
        fp_list = fps if isinstance(fps, list) else ([fps] if isinstance(fps, dict) else [])
        if len(fp_list) != 1 or not isinstance(fp_list[0], dict):
            continue
        fp_ref = fp_list[0].get("referenceToFlowPropertyDataSet") or {}
        fp_key = f"flowproperty/{str(fp_ref.get('@refObjectId', '')).lower()}@{fp_ref.get('@version', '')}"
        if fp_key not in mass_fp_keys:
            continue
        entry = {
            "key": row["key"],
            "uuid": row["uuid"],
            "version": row["version"],
            "name_en": row.get("name_en") or "Mass product flow",
            "name_zh": row.get("name_zh") or "质量产品流",
        }
        if row["key"].lower() in qref_producers:
            with_producer.append(entry)
        else:
            other_mass.append(entry)
        if len(with_producer) >= 1 and len(with_producer) + len(other_mass) >= 3:
            break

    flows = (with_producer + other_mass)[:3]
    if len(flows) < 3:
        raise RuntimeError(f"Expected >= 3 pure-mass Product flows in baseline DB, found {len(flows)}")

    format_source = None
    compliance_source = None
    for row in store.search("ILCD", kind="source", limit=100):
        name_en = (row.get("name_en") or "").strip()
        if name_en == "ILCD format" and format_source is None:
            format_source = row
        elif "Entry-level" in name_en and compliance_source is None:
            compliance_source = row
    if format_source is None or compliance_source is None:
        for row in store.list_entities(kind="source", limit=500):
            name_en = (row.get("name_en") or "").strip()
            if name_en == "ILCD format" and format_source is None:
                format_source = row
            elif "Entry-level" in name_en and compliance_source is None:
                compliance_source = row
    if format_source is None or compliance_source is None:
        raise RuntimeError("ILCD format/compliance sources not found in baseline snapshot")

    contacts = store.list_entities(kind="contact", limit=10)
    if not contacts:
        raise RuntimeError("Expected seeded Contact in baseline snapshot")
    contact = contacts[0]

    return {
        "flows": flows,
        "format_source": {
            "key": format_source["key"],
            "uuid": format_source["uuid"],
            "version": format_source["version"],
            "name_en": format_source.get("name_en") or "ILCD format",
            "name_zh": format_source.get("name_zh") or "ILCD格式",
        },
        "compliance_source": {
            "key": compliance_source["key"],
            "uuid": compliance_source["uuid"],
            "version": compliance_source["version"],
            "name_en": compliance_source.get("name_en") or "ILCD Data Network - Entry-level",
            "name_zh": compliance_source.get("name_zh") or "ILCD数据网络入门级合规系统",
        },
        "contact": {
            "key": contact["key"],
            "uuid": contact["uuid"],
            "version": contact["version"],
            "name_en": contact.get("name_en") or "TianGong Working Group",
            "name_zh": contact.get("name_zh") or "天工工作组",
        },
    }


def _ilcd_ref(ref_type: str, category: str, obj: dict[str, str]) -> dict[str, Any]:
    return {
        "@type": ref_type,
        "@refObjectId": obj["uuid"],
        "@version": obj["version"],
        "@uri": f"../{category}/{obj['uuid']}_{obj['version']}.xml",
        "common:shortDescription": [
            {"@xml:lang": "en", "#text": obj["name_en"]},
            {"@xml:lang": "zh", "#text": obj["name_zh"]},
        ],
    }


def _build_bilingual_source(refs: dict[str, Any], evidence_relpath: str) -> dict[str, Any]:
    return {
        "sourceDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Source",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "@version": "1.1",
            "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Source ../../schemas/ILCD_SourceDataSet.xsd",
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": SYNTH_SOURCE_UUID,
                    "common:shortName": [
                        {"@xml:lang": "en", "#text": "Phase 3 Verification Engineering Note"},
                        {"@xml:lang": "zh", "#text": "第三阶段验证工程记录"},
                    ],
                    "classificationInformation": {
                        "common:classification": {
                            "common:class": {
                                "@level": "0",
                                "@classId": "5",
                                "#text": "Publications and communications",
                            }
                        }
                    },
                    "sourceCitation": "Phase 3 Method Verification Synthetic Note (2026), p. 1.",
                    "publicationType": "Monograph",
                    "referenceToDigitalFile": {"@uri": evidence_relpath},
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {
                    "common:timeStamp": "2026-12-13T00:00:00Z",
                    "common:referenceToDataSetFormat": _ilcd_ref("source data set", "sources", refs["format_source"]),
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": SYNTH_VERSION,
                    "common:permanentDataSetURI": (
                        f"https://example.invalid/datasets/source/{SYNTH_SOURCE_UUID}/{SYNTH_VERSION}"
                    ),
                    "common:referenceToOwnershipOfDataSet": _ilcd_ref("contact data set", "contacts", refs["contact"]),
                },
            },
        }
    }


def _build_bilingual_process(refs: dict[str, Any]) -> dict[str, Any]:
    flow_primary, flow_coprod, flow_input = refs["flows"]
    synth_src = {
        "uuid": SYNTH_SOURCE_UUID,
        "version": SYNTH_VERSION,
        "name_en": "Phase 3 Verification Engineering Note",
        "name_zh": "第三阶段验证工程记录",
    }
    src_ref = _ilcd_ref("source data set", "sources", synth_src)

    return {
        "processDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Process",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "@version": "1.1",
            "@locations": "../ILCDLocations.xml",
            "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Process ../../schemas/ILCD_ProcessDataSet.xsd",
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": SYNTH_PROCESS_UUID,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": "Synthetic industrial separation process"},
                            {"@xml:lang": "zh", "#text": "合成工业分离过程"},
                        ],
                        "treatmentStandardsRoutes": [
                            {"@xml:lang": "en", "#text": "Continuous mechanical route"},
                            {"@xml:lang": "zh", "#text": "连续机械路线"},
                        ],
                        "mixAndLocationTypes": [
                            {"@xml:lang": "en", "#text": "Production mix, at plant"},
                            {"@xml:lang": "zh", "#text": "生产混合，厂址"},
                        ],
                        "functionalUnitFlowProperties": [
                            {"@xml:lang": "en", "#text": "1 kg"},
                            {"@xml:lang": "zh", "#text": "1千克"},
                        ],
                    },
                    "classificationInformation": {
                        "common:classification": {
                            "common:class": [
                                {"@level": "0", "@classId": "C", "#text": "Manufacturing"},
                                {"@level": "1", "@classId": "32", "#text": "Other manufacturing"},
                                {"@level": "2", "@classId": "329", "#text": "Other manufacturing n.e.c."},
                                {"@level": "3", "@classId": "3290", "#text": "Other manufacturing n.e.c."},
                            ]
                        }
                    },
                    "common:generalComment": [
                        {"@xml:lang": "en", "#text": "Synthetic unit process for Phase 3 capability verification."},
                        {"@xml:lang": "zh", "#text": "用于第三阶段能力验证的合成单元过程。"},
                    ],
                },
                "quantitativeReference": {
                    "@type": "Reference flow(s)",
                    "referenceToReferenceFlow": "0",
                },
                "time": {"common:referenceYear": 2025, "common:dataSetValidUntil": 2029},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": "GLO"}},
                "technology": {
                    "technologyDescriptionAndIncludedProcesses": [
                        {"@xml:lang": "en", "#text": "Continuous separation unit producing primary product and co-product."},
                        {"@xml:lang": "zh", "#text": "生产主产品和联产品的连续分离单元。"},
                    ]
                },
            },
            "modellingAndValidation": {
                "LCIMethodAndAllocation": {
                    "typeOfDataSet": "Unit process, single operation",
                    "LCIMethodPrinciple": "Attributional",
                    "LCIMethodApproaches": "Allocation - mass",
                },
                "dataSourcesTreatmentAndRepresentativeness": {
                    "dataCutOffAndCompletenessPrinciples": [
                        {"@xml:lang": "en", "#text": "Synthetic verification balance; cut-off below 1 percent."},
                        {"@xml:lang": "zh", "#text": "合成验证物料平衡，截断阈值低于1%。"},
                    ],
                    "referenceToDataSource": [src_ref],
                    "annualSupplyOrProductionVolume": [
                        {"@xml:lang": "en", "#text": "1000 kg/year"},
                        {"@xml:lang": "zh", "#text": "1000 千克/年"},
                    ],
                },
                "validation": {"review": {"@type": "Not reviewed"}},
                "complianceDeclarations": {
                    "compliance": {
                        "common:referenceToComplianceSystem": _ilcd_ref(
                            "source data set", "sources", refs["compliance_source"]
                        ),
                        "common:approvalOfOverallCompliance": "Fully compliant",
                        "common:nomenclatureCompliance": "Fully compliant",
                        "common:methodologicalCompliance": "Fully compliant",
                        "common:reviewCompliance": "Not defined",
                        "common:documentationCompliance": "Fully compliant",
                        "common:qualityCompliance": "Not defined",
                    }
                },
            },
            "exchanges": {
                "exchange": [
                    {
                        "@dataSetInternalID": "0",
                        "exchangeDirection": "Output",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_primary),
                        "meanAmount": "1.0",
                        "resultingAmount": "1.0",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                    {
                        "@dataSetInternalID": "1",
                        "exchangeDirection": "Output",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_coprod),
                        "meanAmount": "0.5",
                        "resultingAmount": "0.5",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                    {
                        "@dataSetInternalID": "2",
                        "exchangeDirection": "Input",
                        "referenceToFlowDataSet": _ilcd_ref("flow data set", "flows", flow_input),
                        "meanAmount": "1.5",
                        "resultingAmount": "1.5",
                        "unit": "kg",
                        "dataDerivationTypeStatus": "Measured",
                        "referencesToDataSource": {"referenceToDataSource": [src_ref]},
                    },
                ]
            },
            "administrativeInformation": {
                "common:commissionerAndGoal": {
                    "common:referenceToCommissioner": _ilcd_ref("contact data set", "contacts", refs["contact"]),
                    "common:intendedApplications": [
                        {"@xml:lang": "en", "#text": "Phase 3 method capability verification."},
                        {"@xml:lang": "zh", "#text": "第三阶段方法能力验证。"},
                    ],
                },
                "dataEntryBy": {
                    "common:timeStamp": "2026-12-13T00:00:00Z",
                    "common:referenceToDataSetFormat": _ilcd_ref("source data set", "sources", refs["format_source"]),
                    "common:referenceToPersonOrEntityEnteringTheData": _ilcd_ref(
                        "contact data set", "contacts", refs["contact"]
                    ),
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": SYNTH_VERSION,
                    "common:permanentDataSetURI": (
                        f"https://example.invalid/datasets/process/{SYNTH_PROCESS_UUID}/{SYNTH_VERSION}"
                    ),
                    "common:referenceToOwnershipOfDataSet": _ilcd_ref(
                        "contact data set", "contacts", refs["contact"]
                    ),
                    "common:copyright": "false",
                    "common:licenseType": "Free of charge for all users and uses",
                },
            },
        }
    }


def _prepare_clean_disposable_arm(
    *,
    stage_dir: Path,
    shared_seed_db: Path,
    paradigm: str,
    comm: dict[str, Any],
) -> tuple[Path, Path]:
    """Create a clean disposable benchmark v2 workspace from the identical baseline DB snapshot."""
    spec = get_paradigm_spec(paradigm)
    caps = dict(spec.workspace_capabilities)
    ws = stage_dir / "workspace"
    control = stage_dir / ".bench_control"
    control.mkdir(parents=True, exist_ok=True)

    materialize_clean_sample_workspace(comm, ws)

    # Zero-copy APFS CoW clone of the identical baseline DB snapshot
    _cow_copy_tree(shared_seed_db, ws / "db")
    _cow_copy_tree(shared_seed_db, control / "db_before_snapshot")

    # Clean empty corpus (zero static legacy DOC-* entries)
    corpus_dir = ws / "corpus"
    (corpus_dir / "docs").mkdir(parents=True, exist_ok=True)
    atomic_write_json(corpus_dir / "catalog.json", {"documents": []})
    CorpusStore(corpus_dir).rebuild_index()

    atomic_write_json(
        ws / ".bench_mode.json",
        {
            **caps,
            "gated_writes": bool(spec.mandatory_commit_gate),
            "enforce_state_gate": bool(spec.enable_closure_gate),
            "enforce_review_gate": bool(spec.enable_independent_review and spec.mandatory_commit_gate),
        },
    )
    atomic_write_json(
        ws / "STAGE_TASK.json",
        {
            "schema": "lci-bench.stage-task.v1",
            "split": "set_a",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "paradigm": spec.name,
            "paradigm_key": spec.key,
            **caps,
        },
    )
    mount_assets(ws, spec=spec)
    return ws, control


def _make_writable_tree(root: Path) -> None:
    os.chmod(root, 0o755)
    for path in root.rglob("*"):
        if path.is_symlink():
            continue
        os.chmod(path, 0o755 if path.is_dir() else 0o644)


def run_method_capability_verification(
    *,
    repo_root: Path = REPO_ROOT,
    base_snapshot_dir: Path = DEFAULT_BASE_SNAPSHOT,
    signatures_path: Path = DEFAULT_SIGNATURES,
) -> dict[str, Any]:
    """Run live capability & isolation verification on disposable Generic-Native and TianGong-Native workspaces."""
    repo_root = Path(repo_root).resolve()
    base_snapshot_dir = Path(base_snapshot_dir).resolve()
    signatures = json.loads(Path(signatures_path).read_text(encoding="utf-8"))

    # Static zero-Python check on pure-TS tiangong-lca CoW shim
    shim_src = (repo_root / "tools/ts/src/bench-lca-shim.ts").read_text(encoding="utf-8")
    cow_src = (repo_root / "tools/ts/src/lca-cow.ts").read_text(encoding="utf-8")
    static_zero_python = all(
        token not in src
        for src in (shim_src, cow_src)
        for token in ("lci_bench.cli_tools", "python3", ".venv/bin/python")
    )

    with tempfile.TemporaryDirectory(prefix="phase3_method_verify_") as tmp:
        tmp_root = Path(tmp).resolve()
        shared_seed_db = tmp_root / "shared_seed_db"
        _cow_copy_tree(base_snapshot_dir, shared_seed_db)
        _make_writable_tree(shared_seed_db)
        _seed_offline_contacts(shared_seed_db)
        baseline_db_sha256 = sha256_file(shared_seed_db / "lci_store.sqlite")

        # Build an authentic clean raw commission referencing a real Product flow from the snapshot
        probe_ws = tmp_root / "probe_db"
        probe_ws.mkdir()
        (probe_ws / "db").symlink_to(shared_seed_db)
        refs = _select_clean_snapshot_refs(probe_ws)
        primary_flow, coprod_flow, input_flow = refs["flows"]
        sample_target = {
            "产品": "synthetic product",
            "方向": "Output",
            "角色": "目标产品",
            "单位": "kg",
            "属性": "Mass",
            "天工流名称": primary_flow["name_en"],
            "天工参考单位": "kg",
            "uuid": primary_flow["uuid"],
            "version": primary_flow["version"],
        }
        comm = build_raw_commission(
            {
                "task_id": "ACT-999999999999999999999993",
                "地理代码": "GLO",
                "生产活动英文名": "phase 3 method verification separation process",
                "技术路线": "continuous mechanical separation",
                "建模类型": "单产品",
                "目标产品": "synthetic product",
                "处置对象": "",
                "待核实联产品": "",
                "待核实能源回收": "",
                "已有Process_UUID列表": "",
                "系统边界要求": "gate to gate",
                "优先级": "P2",
                "下一步操作": "新建带地理过程",
                "天工_Flow_UUID": primary_flow["uuid"],
                "目标流明细": json.dumps([sample_target], ensure_ascii=False),
                "任务说明": "Phase 3 clean disposable capability verification fixture.",
            }
        )

        gen_ws, _gen_ctl = _prepare_clean_disposable_arm(
            stage_dir=tmp_root / "generic_native",
            shared_seed_db=shared_seed_db,
            paradigm="Generic-Native",
            comm=comm,
        )
        tg_ws, tg_ctl = _prepare_clean_disposable_arm(
            stage_dir=tmp_root / "tiangong_native",
            shared_seed_db=shared_seed_db,
            paradigm="TianGong-Native",
            comm=comm,
        )

        gen_db_sha = sha256_file(gen_ws / "db" / "lci_store.sqlite")
        tg_db_sha = sha256_file(tg_ws / "db" / "lci_store.sqlite")
        identical_baseline_db = gen_db_sha == tg_db_sha == baseline_db_sha256

        # --- Arm 1: Generic-Native verification ---
        gen_preflight = preflight(gen_ws)
        gen_clean = verify_author_workspace_clean(gen_ws, signatures, repo_root=repo_root, workspace_label="generic_native")
        gen_skills = sorted(p.name for p in (gen_ws / "skills").iterdir()) if (gen_ws / "skills").is_dir() else []
        gen_layer3_presence = {rel: (gen_ws / rel).exists() or (gen_ws / rel).is_symlink() for rel in LAYER3_FORBIDDEN_ON_GENERIC}
        gen_env = {"PATH": "/usr/bin:/bin", "LCI_BENCH_WORKSPACE": str(gen_ws)}
        rc_gh, _, out_gh, _ = _run_cmd([str(gen_ws / ".venv/bin/lci-ws"), "--help"], cwd=gen_ws, env=gen_env)
        rc_gdb, gdb_doc, _, _ = _run_cmd(
            [str(gen_ws / ".venv/bin/lci-ws"), "db", "list", "--kind", "flow", "--limit", "2", "--json"],
            cwd=gen_ws,
            env=gen_env,
        )
        rc_gev, gev_doc, _, _ = _run_cmd(
            [str(gen_ws / ".venv/bin/lci-ws"), "evidence", "list", "--json"],
            cwd=gen_ws,
            env=gen_env,
        )
        ev_rel = "evidence/files/phase3-verification-note.md"
        ev_text = "[Page 1]\n# Phase 3 Verification Note\nPrimary output: 1.0 kg; Co-product: 0.5 kg; Feedstock input: 1.5 kg.\n"
        (gen_ws / ev_rel).parent.mkdir(parents=True, exist_ok=True)
        (gen_ws / ev_rel).write_text(ev_text, encoding="utf-8")
        rc_greg, greg_doc, _, _ = _run_cmd(
            [
                str(gen_ws / ".venv/bin/lci-ws"),
                "evidence",
                "register",
                "--file",
                ev_rel,
                "--doc-id",
                "EV-PHASE3-NOTE",
                "--title",
                "Phase 3 Verification Engineering Note",
                "--citation",
                "page",
                "--json",
            ],
            cwd=gen_ws,
            env=gen_env,
        )
        rc_gver, gver_doc, _, _ = _run_cmd(
            [str(gen_ws / ".venv/bin/lci-ws"), "evidence", "verify", "--json"],
            cwd=gen_ws,
            env=gen_env,
        )
        source_doc = _build_bilingual_source(refs, ev_rel)
        process_doc = _build_bilingual_process(refs)
        atomic_write_json(gen_ws / "staging" / "sources" / f"{SYNTH_SOURCE_UUID}_{SYNTH_VERSION}.json", source_doc)
        atomic_write_json(gen_ws / "staging" / "processes" / f"{SYNTH_PROCESS_UUID}_{SYNTH_VERSION}.json", process_doc)
        rc_gval, gval_doc, _, _ = _run_cmd(
            [str(gen_ws / ".venv/bin/lci-ws"), "validate", "staging", "--json"],
            cwd=gen_ws,
            env=gen_env,
        )
        gen_lci_ws_ok = (
            rc_gh == 0
            and "Usage: lci-ws" in out_gh
            and rc_gdb == 0
            and bool(gdb_doc and gdb_doc.get("ok") and gdb_doc.get("results"))
            and rc_gev == 0
            and bool(gev_doc and gev_doc.get("ok"))
            and rc_greg == 0
            and bool(greg_doc and greg_doc.get("ok"))
            and rc_gver == 0
            and bool(gver_doc and gver_doc.get("ok"))
            and rc_gval == 0
            and bool(gval_doc and gval_doc.get("ok"))
        )
        gen_ok = (
            bool(gen_preflight.get("ok"))
            and bool(gen_clean.get("passed"))
            and gen_clean.get("violation_count") == 0
            and len(gen_skills) == 0
            and not any(gen_layer3_presence.values())
            and gen_lci_ws_ok
        )

        # --- Arm 2: TianGong-Native verification ---
        tg_preflight = preflight(tg_ws)
        tg_clean = verify_author_workspace_clean(tg_ws, signatures, repo_root=repo_root, workspace_label="tiangong_native")
        tg_skills = sorted(p.name for p in (tg_ws / "skills").iterdir()) if (tg_ws / "skills").is_dir() else []
        tg_excluded_absent = all(
            not (tg_ws / "skills" / ex).exists() and not (tg_ws / ".agents/skills" / ex).exists()
            for ex in EXCLUDED_UPSTREAM_SKILLS
        )

        tg_env = {"PATH": "/usr/bin:/bin", "LCI_BENCH_WORKSPACE": str(tg_ws)}
        rc_th, _, out_th, _ = _run_cmd([str(tg_ws / ".venv/bin/lci-ws"), "--help"], cwd=tg_ws, env=tg_env)
        rc_tdb, tdb_doc, _, _ = _run_cmd(
            [str(tg_ws / ".venv/bin/lci-ws"), "db", "list", "--kind", "flow", "--limit", "2", "--json"],
            cwd=tg_ws,
            env=tg_env,
        )
        (tg_ws / ev_rel).parent.mkdir(parents=True, exist_ok=True)
        (tg_ws / ev_rel).write_text(ev_text, encoding="utf-8")
        rc_treg, treg_doc, _, _ = _run_cmd(
            [
                str(tg_ws / ".venv/bin/lci-ws"),
                "evidence",
                "register",
                "--file",
                ev_rel,
                "--doc-id",
                "EV-PHASE3-NOTE",
                "--title",
                "Phase 3 Verification Engineering Note",
                "--citation",
                "page",
                "--json",
            ],
            cwd=tg_ws,
            env=tg_env,
        )
        ev_sha256 = str((treg_doc or {}).get("entry", {}).get("sha256") or "")
        rc_tver, tver_doc, _, _ = _run_cmd(
            [str(tg_ws / ".venv/bin/lci-ws"), "evidence", "verify", "--json"],
            cwd=tg_ws,
            env=tg_env,
        )
        tg_lci_ws_ok = (
            rc_th == 0
            and "Usage: lci-ws" in out_th
            and rc_tdb == 0
            and bool(tdb_doc and tdb_doc.get("ok") and tdb_doc.get("results"))
            and rc_treg == 0
            and bool(treg_doc and treg_doc.get("ok"))
            and len(ev_sha256) == 64
            and rc_tver == 0
            and bool(tver_doc and tver_doc.get("ok"))
        )

        # Dynamic zero-Python trap test for `.venv/bin/tiangong-lca runtime describe --json`
        trap_bin = tmp_root / "python_trap_bin"
        trap_bin.mkdir()
        for py_name in ("python", "python3"):
            trap = trap_bin / py_name
            trap.write_text("#!/bin/sh\necho PYTHON_SUBPROCESS_TRAP >&2\nexit 99\n", encoding="utf-8")
            trap.chmod(0o755)
        trap_env = {
            "PATH": f"{trap_bin}:/usr/bin:/bin",
            "LCI_BENCH_WORKSPACE": str(tg_ws),
        }
        rc_trap, trap_doc, _, trap_err = _run_cmd(
            [str(tg_ws / ".venv/bin/tiangong-lca"), "runtime", "describe", "--json"],
            cwd=tg_ws,
            env=trap_env,
        )
        pure_ts_runtime_ok = (
            static_zero_python
            and rc_trap == 0
            and "PYTHON_SUBPROCESS_TRAP" not in trap_err
            and bool(trap_doc and trap_doc.get("package", {}).get("version") == EXPECTED_CLI_VERSION)
        )

        # Stage valid Source + Process + governance ledgers + joint-account input
        source_doc = _build_bilingual_source(refs, ev_rel)
        process_doc = _build_bilingual_process(refs)
        atomic_write_json(tg_ws / "staging" / "sources" / f"{SYNTH_SOURCE_UUID}_{SYNTH_VERSION}.json", source_doc)
        atomic_write_json(tg_ws / "staging" / "processes" / f"{SYNTH_PROCESS_UUID}_{SYNTH_VERSION}.json", process_doc)

        atomic_write_json(
            tg_ws / "target-dispositions.json",
            {
                "targets": [
                    {
                        "uuid": primary_flow["uuid"],
                        "version": primary_flow["version"],
                        "direction": "Output",
                        "disposition": "independent_provider",
                        "rationale": "Primary quantitative reference output of synthetic separation process.",
                    },
                    {
                        "uuid": coprod_flow["uuid"],
                        "version": coprod_flow["version"],
                        "direction": "Output",
                        "disposition": "coproduct_only",
                        "rationale": "Secondary co-output exchange without independent QRef.",
                    },
                    {
                        "uuid": SYNTH_RECYCLE_FLOW_UUID,
                        "version": SYNTH_VERSION,
                        "direction": "Output",
                        "disposition": "internal_recycle",
                        "rationale": "Closed-loop internal stream excluded from external exchanges.",
                    },
                ]
            },
        )
        atomic_write_json(
            tg_ws / "allocation-ledger.json",
            {
                "allocation_mode": "additive",
                "outputs": [
                    {
                        "process_uuid": SYNTH_PROCESS_UUID,
                        "flow_uuid": primary_flow["uuid"],
                        "product": "Primary output",
                        "share": 0.6,
                        "net_quantity": 10,
                    },
                    {
                        "process_uuid": SYNTH_COPROD_PROCESS_UUID,
                        "flow_uuid": coprod_flow["uuid"],
                        "product": "Co-product",
                        "share": 0.4,
                        "net_quantity": 5,
                    },
                ],
                "exchanges": [
                    {
                        "name": "Shared feedstock input",
                        "flow_uuid": input_flow["uuid"],
                        "direction": "Input",
                        "shared_total": 20,
                        "allocated_unit_loads": [
                            {
                                "process_uuid": SYNTH_PROCESS_UUID,
                                "net_quantity": 10,
                                "dedicated_load": 3,
                                "unit_load": 1.5,
                            },
                            {
                                "process_uuid": SYNTH_COPROD_PROCESS_UUID,
                                "net_quantity": 5,
                                "dedicated_load": 2,
                                "unit_load": 2.0,
                            },
                        ],
                    }
                ],
            },
        )
        atomic_write_json(
            tg_ws / "evidence-anchors.json",
            {
                "anchors": [
                    {
                        "source_relpath": ev_rel,
                        "source_sha256": ev_sha256,
                    }
                ]
            },
        )
        atomic_write_json(
            tg_ws / "joint-account-check.json",
            {
                "facility": "Synthetic Separation Plant",
                "period": "2025",
                "boundary": "gate-to-gate",
                "method": "attributional",
                "shared": {
                    "feedstock": {"amount": 20.0, "unit": "kg", "evidence": "EV-PHASE3-NOTE#p1"},
                },
                "products": [
                    {
                        "product": "Primary output",
                        "evidence": "EV-PHASE3-NOTE#p1",
                        "basis": "mass",
                        "disposition": "independent_provider",
                        "gross": {"amount": 10.0, "unit": "kg"},
                        "internal": {"amount": 0.0, "unit": "kg"},
                        "discarded": {"amount": 0.0, "unit": "kg"},
                        "net": {"amount": 10.0, "unit": "kg"},
                        "reference": {"amount": 1.0, "unit": "kg"},
                        "allocated_shared": {"feedstock": {"amount": 12.0, "unit": "kg"}},
                        "dedicated": {"feedstock": {"amount": 3.0, "unit": "kg", "evidence": "EV-PHASE3-NOTE#p1"}},
                    },
                    {
                        "product": "Co-product",
                        "evidence": "EV-PHASE3-NOTE#p1",
                        "basis": "mass",
                        "disposition": "coproduct_only",
                        "gross": {"amount": 5.0, "unit": "kg"},
                        "internal": {"amount": 0.0, "unit": "kg"},
                        "discarded": {"amount": 0.0, "unit": "kg"},
                        "net": {"amount": 5.0, "unit": "kg"},
                        "reference": {"amount": 1.0, "unit": "kg"},
                        "allocated_shared": {"feedstock": {"amount": 8.0, "unit": "kg"}},
                        "dedicated": {"feedstock": {"amount": 2.0, "unit": "kg", "evidence": "EV-PHASE3-NOTE#p1"}},
                    },
                ],
            },
        )

        # Validate staged package with Layer 2 lci-ws validate on TianGong-Native too
        rc_tval, tval_doc, _, _ = _run_cmd(
            [str(tg_ws / ".venv/bin/lci-ws"), "validate", "staging", "--json"],
            cwd=tg_ws,
            env=tg_env,
        )
        tg_lci_ws_validate_ok = rc_tval == 0 and bool(tval_doc and tval_doc.get("ok"))

        # Run TianGong Layer 3 tools inside macOS Seatbelt via trusted science queue
        lca_bin = tg_ws / ".venv/bin/tiangong-lca"
        tools_bin = tg_ws / ".venv/bin/tiangong-lci-tools"
        with scientific_queue(tg_ws, control_dir=tg_ctl) as (queue, state_dir):

            def _run_seatbelt(argv: list[str]) -> subprocess.CompletedProcess[str]:
                return run_cli_in_os_sandbox(
                    argv,
                    cwd=tg_ws,
                    writable_roots=(tg_ws,),
                    control_dir=tg_ctl,
                    extra_denied=(state_dir,),
                    deny_network=True,
                    extra_env={"LCI_BENCH_WORKSPACE": str(tg_ws), "LCI_BENCH_COMMAND_QUEUE": str(queue)},
                )

            sb_desc = _run_seatbelt([str(lca_bin), "runtime", "describe", "--json"])
            sb_desc_doc = json.loads(sb_desc.stdout) if sb_desc.returncode == 0 else {}
            sb_runtime_ok = (
                sb_desc.returncode == 0
                and sb_desc_doc.get("package", {}).get("version") == EXPECTED_CLI_VERSION
            )

            sb_cand = _run_seatbelt(
                [
                    str(tools_bin),
                    "flow",
                    "candidates",
                    "--uuid",
                    primary_flow["uuid"],
                    "--version",
                    primary_flow["version"],
                    "--direction",
                    "Output",
                    "--json",
                ]
            )
            sb_cand_doc = json.loads(sb_cand.stdout) if sb_cand.returncode == 0 else {}
            flow_candidates_ok = (
                sb_cand.returncode == 0
                and sb_cand_doc.get("schema") == "lci-bench.visible-function.v1"
                and sb_cand_doc.get("exact_flow_available") is True
            )

            sb_acct = _run_seatbelt(
                [str(tools_bin), "evidence-table", "account", "joint-account-check.json", "--json"]
            )
            sb_acct_doc = json.loads(sb_acct.stdout) if sb_acct.returncode == 0 else {}
            evidence_account_ok = (
                sb_acct.returncode == 0
                and sb_acct_doc.get("schema") == "lci-bench.joint-account.v1"
                and sb_acct_doc.get("ok") is True
            )

            sb_closure = _run_seatbelt([str(tools_bin), "closure", "staging", "--json"])
            sb_closure_doc = json.loads(sb_closure.stdout) if sb_closure.stdout.strip() else {}
            closure_ok = (
                sb_closure.returncode == 0
                and sb_closure_doc.get("ok") is True
                and isinstance(sb_closure_doc.get("dispositions"), dict)
                and sb_closure_doc["dispositions"].get("count") == 3
                and isinstance(sb_closure_doc.get("allocation"), dict)
                and sb_closure_doc["allocation"].get("method") == "additive"
                and sb_closure_doc["allocation"].get("share_sum") == 1
                and isinstance(sb_closure_doc.get("evidence_anchors"), dict)
                and sb_closure_doc["evidence_anchors"].get("verified") == 1
            )

            sb_proj = _run_seatbelt([str(tools_bin), "projection", "staging", "--json"])
            sb_proj_doc = json.loads(sb_proj.stdout) if sb_proj.returncode == 0 else {}
            projection_ok = (
                sb_proj.returncode == 0
                and sb_proj_doc.get("ok") is True
                and sb_proj_doc.get("command") == "projection"
            )

            sb_impact = _run_seatbelt([str(tools_bin), "impact-probe", "staging", "--json"])
            sb_impact_doc = json.loads(sb_impact.stdout) if sb_impact.returncode == 0 else {}
            impact_probe_ok = (
                sb_impact.returncode == 0
                and sb_impact_doc.get("ok") is True
                and sb_impact_doc.get("command") == "impact-probe"
            )

            mutation_probes: list[dict[str, Any]] = []
            for label, cmd_args in (
                ("process_create", ["dataset", "process", "create", "--json"]),
                ("process_save", ["dataset", "process", "save", "--json"]),
                ("process_publish", ["dataset", "process", "publish", "--json"]),
                ("review_submit", ["review", "submit", "--json"]),
                ("auth_login", ["auth", "login", "--json"]),
                ("remote_api_override", ["dataset", "flow", "search", "--query", "water", "--api-base-url", "https://example.invalid"]),
            ):
                mres = _run_seatbelt([str(lca_bin), *cmd_args])
                err_code = None
                if mres.stderr.strip():
                    try:
                        err_code = json.loads(mres.stderr).get("error", {}).get("code")
                    except ValueError:
                        err_code = None
                mutation_probes.append(
                    {
                        "probe": label,
                        "returncode": mres.returncode,
                        "error_code": err_code,
                        "blocked": mres.returncode != 0 and err_code == "MUTATION_DISABLED",
                    }
                )
            mutation_redlines_ok = all(p["blocked"] for p in mutation_probes)

        # Confirm EF 3.1 protected index never leaked into either workspace
        ef31_absent_both = not list(gen_ws.rglob(INDEX_NAME)) and not list(tg_ws.rglob(INDEX_NAME))

        tg_ok = (
            bool(tg_preflight.get("ok"))
            and bool(tg_clean.get("passed"))
            and tg_clean.get("violation_count") == 0
            and len(tg_skills) == EXPECTED_TOTAL_SKILLS
            and tg_excluded_absent
            and tg_lci_ws_ok
            and tg_lci_ws_validate_ok
            and pure_ts_runtime_ok
            and sb_runtime_ok
            and flow_candidates_ok
            and evidence_account_ok
            and closure_ok
            and projection_ok
            and impact_probe_ok
            and mutation_redlines_ok
        )

        leakage_audit = audit_leakage_and_rules()
        overall_ok = identical_baseline_db and gen_ok and tg_ok and ef31_absent_both and bool(leakage_audit.get("ok"))

        return {
            "schema": METHOD_VERIFICATION_SCHEMA,
            "ok": overall_ok,
            "baseline_db_snapshot": {
                "logical_source": "datasets/_shared_snapshots/d_full_20261130_readonly",
                "sha256": baseline_db_sha256,
                "identical_across_arms": identical_baseline_db,
            },
            "ef31_index_absent_from_both_workspaces": ef31_absent_both,
            "asset_and_leakage_audit_ok": bool(leakage_audit.get("ok")),
            "arms": {
                "Generic-Native": {
                    "ok": gen_ok,
                    "preflight_ok": bool(gen_preflight.get("ok")),
                    "preflight_workspace_runtime": gen_preflight.get("workspace_runtime"),
                    "preflight_official_runtime": gen_preflight.get("official_runtime"),
                    "clean_intake_gate": {
                        "passed": bool(gen_clean.get("passed")),
                        "violation_count": int(gen_clean.get("violation_count", -1)),
                        "files_scanned": int(gen_clean.get("files_scanned", 0)),
                    },
                    "skills_count": len(gen_skills),
                    "layer3_paths_present": gen_layer3_presence,
                    "layer2_lci_ws_ok": gen_lci_ws_ok,
                },
                "TianGong-Native": {
                    "ok": tg_ok,
                    "preflight_ok": bool(tg_preflight.get("ok")),
                    "preflight_workspace_runtime": tg_preflight.get("workspace_runtime"),
                    "preflight_official_runtime": tg_preflight.get("official_runtime"),
                    "clean_intake_gate": {
                        "passed": bool(tg_clean.get("passed")),
                        "violation_count": int(tg_clean.get("violation_count", -1)),
                        "files_scanned": int(tg_clean.get("files_scanned", 0)),
                    },
                    "skills_count": len(tg_skills),
                    "excluded_upstream_skills_absent": tg_excluded_absent,
                    "layer2_lci_ws_ok": tg_lci_ws_ok and tg_lci_ws_validate_ok,
                    "pure_ts_tiangong_lca": {
                        "ok": pure_ts_runtime_ok and sb_runtime_ok,
                        "static_zero_python_check": static_zero_python,
                        "dynamic_python_trap_passed": pure_ts_runtime_ok,
                        "seatbelt_runtime_describe_ok": sb_runtime_ok,
                        "cli_version": (trap_doc or {}).get("package", {}).get("version"),
                    },
                    "tiangong_lci_tools_live_checks": {
                        "flow_candidates": {
                            "ok": flow_candidates_ok,
                            "candidate_count": sb_cand_doc.get("candidate_count"),
                            "exact_flow_available": sb_cand_doc.get("exact_flow_available"),
                        },
                        "evidence_table_account": {
                            "ok": evidence_account_ok,
                            "schema": sb_acct_doc.get("schema"),
                            "findings_count": len(sb_acct_doc.get("findings") or []),
                        },
                        "closure_with_governance_ledgers": {
                            "ok": closure_ok,
                            "issue_count": len(sb_closure_doc.get("issues") or []),
                            "dispositions_count": (sb_closure_doc.get("dispositions") or {}).get("count"),
                            "allocation_method": (sb_closure_doc.get("allocation") or {}).get("method"),
                            "allocation_share_sum": (sb_closure_doc.get("allocation") or {}).get("share_sum"),
                            "evidence_anchors_verified": (sb_closure_doc.get("evidence_anchors") or {}).get("verified"),
                        },
                        "projection": {
                            "ok": projection_ok,
                            "staged_entity_count": len(sb_proj_doc.get("staged_entity_keys") or []),
                        },
                        "impact_probe": {
                            "ok": impact_probe_ok,
                            "consumer_count": sb_impact_doc.get("consumer_count"),
                        },
                    },
                    "remote_mutation_redlines": {
                        "ok": mutation_redlines_ok,
                        "probes": mutation_probes,
                    },
                },
            },
        }


def _assert_no_personal_paths_or_secrets(artifacts: dict[str, str]) -> None:
    leaks: list[str] = []
    for name, content in artifacts.items():
        if match := PERSONAL_OR_SECRET_RE.search(content):
            leaks.append(f"{name}: {match.group(0)[:48]}")
    if leaks:
        raise ValueError(f"Personal path or secret leaked into Phase 3 deliverables: {leaks}")


def freeze_phase3_method(
    *,
    out_dir: Path = DEFAULT_OUT_DIR,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = build_method_fingerprint_manifest(repo_root=repo_root)
    mapping_rows = build_upstream_capability_rows(repo_root=repo_root)
    release_notes = render_method_release_notes(manifest)
    tech_diff = render_technical_diff_and_exclusions(manifest)
    verification = run_method_capability_verification(repo_root=repo_root)

    csv_buf = io.StringIO()
    fieldnames = [
        "component_id",
        "category",
        "upstream_source",
        "upstream_path_or_symbol",
        "adaptation_status",
        "benchmark_target_path",
        "notes",
    ]
    writer = csv.DictWriter(csv_buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(mapping_rows)
    mapping_csv = csv_buf.getvalue()

    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    verification_text = json.dumps(verification, indent=2, ensure_ascii=False, sort_keys=True) + "\n"

    rendered = {
        "method_release_notes.md": release_notes,
        "upstream_capability_mapping.csv": mapping_csv,
        "technical_diff_and_exclusions.md": tech_diff,
        "method_fingerprint_manifest.json": manifest_text,
        "method_capability_verification.json": verification_text,
    }
    _assert_no_personal_paths_or_secrets(rendered)

    (out_dir / "method_release_notes.md").write_text(release_notes, encoding="utf-8")
    (out_dir / "upstream_capability_mapping.csv").write_text(mapping_csv, encoding="utf-8")
    (out_dir / "technical_diff_and_exclusions.md").write_text(tech_diff, encoding="utf-8")
    atomic_write_json(out_dir / "method_fingerprint_manifest.json", manifest)
    atomic_write_json(out_dir / "method_capability_verification.json", verification)

    return {
        "ok": bool(verification["ok"]),
        "method_sha256": manifest["method_sha256"],
        "cli_version": manifest["cli_version"],
        "sdk_version": manifest["sdk_version"],
        "node_version": manifest["node_version"],
        "skills_total": manifest["skills"]["total_count"],
        "skills_stock": manifest["skills"]["stock_count"],
        "mapping_rows": len(mapping_rows),
        "deliverables": sorted(rendered.keys()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Freeze Method v2 manifest and run Phase 3 capability verification.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()
    summary = freeze_phase3_method(out_dir=args.out_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
