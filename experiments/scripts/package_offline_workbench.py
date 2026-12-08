#!/usr/bin/env python3
"""Package the frozen offline Method Workbench & 17 Shared Domain Skills (P0-05, P0-07, P1-15).

Strictly read-only on sibling repo `tiangong-lca-workbench-fpddmw`.
NEVER reads .env, .secrets/, .control/*.local.json, or htam/.local-private/ecoinvent/.
Writes ONLY under:
  - experiments/shared_domain_skills/
  - experiments/method_workbench/
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
FPDDMW_ROOT = REPO_ROOT.parent / "tiangong-lca-workbench-fpddmw"
SHARED_SKILLS_DIR = REPO_ROOT / "experiments" / "shared_domain_skills"
METHOD_WB_DIR = REPO_ROOT / "experiments" / "method_workbench"
SKILLS_MANIFEST_PATH = REPO_ROOT / "experiments" / "dataset_inventory" / "SKILLS_PARTITION_MANIFEST.json"
RULE_AUDIT_PATH = REPO_ROOT / "experiments" / "dataset_inventory" / "RULE_AUDIT_MANIFEST.json"

FPDDMW_SOURCE_COMMIT = "2b37d6287685ebfc3337aa892c733d2193a51e3a"

# Must match audit_leakage_and_rules.py CLI_ALIAS_PATTERN so residual count == 0
CLI_ALIAS_PATTERN = re.compile(
    r"(?:(?:^|[\s`\"'])(?:bin/|persist_card|demand\.py|launch\.py)"
    r"|\btiangong-lca\b|\bfeishu\b|\bsupabase\b"
    r"|\bauth\s+(?:login|status|doctor-auth)\b"
    r"|\breview\s+(?:submit|resubmit)\b"
    r"|\bdataset\s+\w+\s+(?:create|save|delete|publish|patch)\b"
    r"|\bremote\s+(?:read|write|create|save)\b)",
    re.IGNORECASE,
)

# PII / local path / handle patterns forbidden in any generated file
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"'`,)]+|/home/[^/\s\"'`,)]+")
EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]+@(?!\d{2}\.\d{2}\.\d{3}(?:\b|_|\.))(?=[A-Za-z0-9.-]*[A-Za-z])[A-Za-z0-9.-]+\.(?!json\b|md\b|txt\b|pdf\b|sqlite\b)[A-Za-z]{2,}",
    re.IGNORECASE,
)
PERSONAL_HANDLE_RE = re.compile(r"\b(?:xhz|ouyangrt|huimin)\b", re.IGNORECASE)
SUPABASE_RE = re.compile(r"https?://[^\s)\"'>]*supabase\.co[^\s)\"'>]*|[a-z0-9-]*\.?supabase\.co", re.IGNORECASE)
FEISHU_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:feishu\.cn|larksuite\.com)[^\s)\"'>]*", re.IGNORECASE)
FEISHU_ID_RE = re.compile(r"\b(?:tbl|rec)[A-Za-z0-9]{12,}\b")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sanitize_common_text(text: str) -> str:
    """Strip home paths, personal handles, emails, supabase URLs, and Feishu URLs/tokens."""
    s = HOME_PATH_RE.sub("<SANDBOX_HOME>", text)
    s = SUPABASE_RE.sub("<OFFLINE_SANDBOX_ENDPOINT>", s)
    s = FEISHU_URL_RE.sub("<OFFLINE_BOARD_URL>", s)
    s = FEISHU_ID_RE.sub("<OFFLINE_RECORD_ID>", s)
    s = PERSONAL_HANDLE_RE.sub("<OPERATOR_HANDLE>", s)
    s = EMAIL_RE.sub(
        lambda m: m.group(0)
        if m.group(0).endswith((".invalid", ".example", ".test"))
        else "<REDACTED_EMAIL>",
        s,
    )
    return s


# ---------------------------------------------------------------------------
# 1. Shared 17 Scientific Skills Neutralization
# ---------------------------------------------------------------------------

def neutralize_shared_skill_text(text: str, rel_path: str) -> str:
    """Neutralize all platform/remote CLI references in the 17 shared scientific skills."""
    s = sanitize_common_text(text)

    # Specific package/URL/schema/command replacements (longest/most specific first)
    replacements = [
        # GitHub / npm / install references
        ("https://raw.githubusercontent.com/tiangong-lca/agent-skills/main/lca-study/references/getting-started.md",
         "references/getting-started.md (local sandbox copy)"),
        ("https://github.com/tiangong-lca/cli#readme", "local sandbox lci-cli documentation"),
        ("https://github.com/tiangong-lca/cli/releases", "local sandbox lci-cli release notes"),
        ("git+https://github.com/tiangong-lca/cli.git", "local-sandbox://lci-cli.git"),
        ("https://github.com/tiangong-lca/cli.git", "local-sandbox://lci-cli.git"),
        ("https://github.com/tiangong-lca/cli", "local-sandbox://lci-cli"),
        ("https://github.com/tiangong-lca/tidas-toolkit", "local-sandbox://tidas-toolkit"),
        ("tiangong-lca/tidas-spec", "tidas-spec"),
        ("tiangong-lca/cli", "lci-cli"),
        ("@tiangong-lca/tidas-spec", "tidas-spec"),
        ("@tiangong-lca/cli/runtime", "lci-cli/runtime"),
        ("@tiangong-lca/cli", "lci-cli"),
        ("tiangong-lca.cli-tidas-spec-source.v1", "lci-cli.tidas-spec-source.v1"),
        ("tiangong-lca.skills-local-cli-candidate.v1", "lci-cli.skills-local-candidate.v1"),
        ("tiangong-lca.cli-runtime-descriptor.v1", "lci-cli.runtime-descriptor.v1"),
        ("tiangong-lca.js", "lci-cli.js"),
        # Auth commands & preflight
        ("tiangong-lca auth doctor-auth --json", "lci-cli status --json"),
        ("tiangong-lca auth status --json", "lci-cli status --json"),
        ("tiangong-lca auth login", "lci-cli status --json"),
        ("auth doctor-auth --json", "lci-cli status --json"),
        ("auth status --json", "lci-cli status --json"),
        ("auth login", "local sandbox access check"),
        # Remote mutation / review submit / platform verbs
        ("dataset model result-group", "dataset model build-resulting-process"),
        ("dataset process create", "lci-commit --stage"),
        ("dataset process save", "lci-commit --stage"),
        ("dataset process delete", "lci-db delete-blocked"),
        ("dataset process publish", "lci-db publish-blocked"),
        ("dataset process patch", "lci-commit --stage"),
        ("dataset flow create", "lci-commit --stage"),
        ("dataset flow save", "lci-commit --stage"),
        ("dataset flow delete", "lci-db delete-blocked"),
        ("dataset flow publish", "lci-db publish-blocked"),
        ("dataset flow patch", "lci-commit --stage"),
        ("dataset source create", "lci-commit --stage"),
        ("dataset source save", "lci-commit --stage"),
        ("dataset source delete", "lci-db delete-blocked"),
        ("dataset source publish", "lci-db publish-blocked"),
        ("dataset source patch", "lci-commit --stage"),
        ("dataset model create", "lci-commit --stage"),
        ("dataset model save", "lci-commit --stage"),
        ("dataset model delete", "lci-db delete-blocked"),
        ("dataset model publish", "lci-db publish-blocked"),
        ("dataset model patch", "lci-commit --stage"),
        ("dataset <type> create", "lci-commit --stage"),
        ("dataset <type> save", "lci-commit --stage"),
        ("dataset <type> delete", "lci-db delete-blocked"),
        ("dataset <type> publish", "lci-db publish-blocked"),
        ("dataset <type> patch", "lci-commit --stage"),
        ("review submit", "sandbox handoff"),
        ("review resubmit", "sandbox handoff"),
        ("Remote write", "Sandbox staging commit"),
        ("remote write", "sandbox staging commit"),
        ("remote read", "sandbox DB read"),
        ("remote create", "sandbox staging commit"),
        ("remote save", "sandbox staging commit"),
        ("Remote create", "Sandbox staging commit"),
        ("Remote save", "Sandbox staging commit"),
        # Workbench scripts if any appear
        ("bin/persist_card.py", "lci-commit"),
        ("bin/demand.py", "lci-db"),
        ("bin/launch.py", "lci-cli"),
        ("persist_card.py", "lci-commit"),
        ("demand.py", "lci-db"),
        ("launch.py", "lci-cli"),
        ("feishu", "sandbox board"),
        ("Feishu", "Sandbox board"),
        ("supabase", "local-sqlite"),
        ("Supabase", "Local-SQLite"),
        # Generic tiangong-lca command alias
        ("tiangong-lca", "lci-cli"),
    ]
    for old, new in replacements:
        s = s.replace(old, new)

    # Catch any remaining regex hits line by line
    out_lines: list[str] = []
    for line in s.splitlines(keepends=True):
        if CLI_ALIAS_PATTERN.search(line):
            line = re.sub(r"\btiangong-lca\b", "lci-cli", line, flags=re.IGNORECASE)
            line = re.sub(r"\bauth\s+(?:login|status|doctor-auth)\b", "lci-cli status", line, flags=re.IGNORECASE)
            line = re.sub(r"\breview\s+(?:submit|resubmit)\b", "sandbox handoff", line, flags=re.IGNORECASE)
            line = re.sub(r"\bremote\s+(read|write|create|save)\b", r"sandbox \1", line, flags=re.IGNORECASE)
            line = re.sub(r"\bdataset\s+(\w+)\s+(create|save|delete|publish|patch)\b", r"sandbox \1 \2", line, flags=re.IGNORECASE)
            line = re.sub(r"\b(?:feishu|supabase)\b", "sandbox", line, flags=re.IGNORECASE)
            line = re.sub(r"\b(?:bin/|persist_card|demand\.py|launch\.py)", "lci-cli ", line, flags=re.IGNORECASE)
        out_lines.append(line)
    return "".join(out_lines)


def package_shared_17_skills(manifest: dict[str, Any]) -> dict[str, Any]:
    if SHARED_SKILLS_DIR.exists():
        shutil.rmtree(SHARED_SKILLS_DIR)
    SHARED_SKILLS_DIR.mkdir(parents=True, exist_ok=True)

    src_skills_root = FPDDMW_ROOT / ".agents" / "skills"
    skill_digests: dict[str, Any] = {}
    residual_hits: list[str] = []

    for entry in manifest["partitions"]["shared_17_scientific"]:
        name = entry["skill_name"]
        src_dir = src_skills_root / name
        dst_dir = SHARED_SKILLS_DIR / name
        dst_dir.mkdir(parents=True, exist_ok=True)
        file_records: list[dict[str, Any]] = []

        for src_file in sorted(p for p in src_dir.rglob("*") if p.is_file()):
            rel = src_file.relative_to(src_dir).as_posix()
            if "__pycache__" in rel or rel.endswith(".pyc"):
                continue
            dst_file = dst_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if src_file.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".gz", ".zip"):
                data = src_file.read_bytes()
                dst_file.write_bytes(data)
            else:
                raw_text = src_file.read_text(encoding="utf-8")
                clean_text = neutralize_shared_skill_text(raw_text, rel)
                dst_file.write_text(clean_text, encoding="utf-8")
                for lineno, line in enumerate(clean_text.splitlines(), start=1):
                    if CLI_ALIAS_PATTERN.search(line):
                        residual_hits.append(f"{name}/{rel}:{lineno}: {line.strip()[:120]}")
            file_records.append({
                "rel_path": rel,
                "size_bytes": dst_file.stat().st_size,
                "sha256": sha256_file(dst_file),
            })

        tree_sha = sha256_bytes(
            json.dumps(file_records, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        skill_md_sha = next((r["sha256"] for r in file_records if r["rel_path"] == "SKILL.md"), "")
        skill_digests[name] = {
            "skill_md_sha256": skill_md_sha,
            "tree_sha256": tree_sha,
            "file_count": len(file_records),
            "files": file_records,
        }

    if residual_hits:
        raise RuntimeError(f"Residual CLI alias hits in shared_domain_skills: {residual_hits[:5]}")

    return skill_digests


# ---------------------------------------------------------------------------
# 2. Method Workbench Offline Content Generators & Adapters
# ---------------------------------------------------------------------------

def _write_sanitized_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".gz", ".zip", ".sqlite"):
        shutil.copyfile(src, dst)
    else:
        raw = src.read_text(encoding="utf-8")
        dst.write_text(sanitize_common_text(raw), encoding="utf-8")


def _write_offline_control_files() -> None:
    ctrl_dir = METHOD_WB_DIR / ".control"
    ctrl_dir.mkdir(parents=True, exist_ok=True)

    # Purged flow-guardrails.json: ZERO case UUIDs!
    guardrails = {
        "schema": "tiangong-lca-workbench.flow-guardrails.v1",
        "banned_generic_waste_prefixes": [],
        "banned_generic_waste_uuids": [],
        "forbidden_held_m3_flows": [],
        "poisoned_providers": [],
    }
    (ctrl_dir / "flow-guardrails.json").write_text(
        json.dumps(guardrails, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Copy EF 3.1 protection index & empty rules.json
    ref_idx_src = FPDDMW_ROOT / ".control" / "reference-indexes" / "ef31-effective-protected-uuid-families.csv.gz"
    ref_idx_dst = ctrl_dir / "reference-indexes" / "ef31-effective-protected-uuid-families.csv.gz"
    ref_idx_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ref_idx_src, ref_idx_dst)

    rules_src = FPDDMW_ROOT / ".control" / "rules" / "rules.json"
    rules_dst = ctrl_dir / "rules" / "rules.json"
    rules_dst.parent.mkdir(parents=True, exist_ok=True)
    if rules_src.is_file():
        shutil.copyfile(rules_src, rules_dst)
    else:
        rules_dst.write_text('{"schema": "tiangong-lca-workbench.rules.v1", "version": 1, "rules": []}\n', encoding="utf-8")

    # Sanitized universal policy.json: ZERO UUIDs, ZERO account/OAuth/platform ops blocks!
    src_policy = json.loads((FPDDMW_ROOT / ".control" / "policy.json").read_text(encoding="utf-8"))
    policy_out: dict[str, Any] = {
        "schema": "tiangong-lca-workbench.offline-policy.v1",
        "mode": "OFFLINE_BENCHMARK_SCIENTIFIC_ONLY",
        "data_principles": src_policy["data_principles"],
        "data_lifecycle": {
            "status": "active",
            "effective_date": src_policy["data_lifecycle"]["effective_date"],
            "contract": src_policy["data_lifecycle"]["contract"],
            "scope": "Local snapshot baseline consistency and strict revision increment governance.",
            "latest_version_baseline_rule": "Committed versions in sandbox snapshot D_{t-1} are immutable; revisions increment version and preserve valid predecessors.",
        },
        "reference_data_protection": {
            "status": "active",
            "effective_date": src_policy["reference_data_protection"]["effective_date"],
            "contract": src_policy["reference_data_protection"]["contract"],
            "active_packages": [
                {
                    "id": p["id"],
                    "status": p["status"],
                    "exclusion_families_sha256": p["exclusion_families_sha256"],
                    "local_exclusion_families_path": p["local_exclusion_families_path"],
                    "match_mode": p["match_mode"],
                    "read_only_reuse_allowed": p["read_only_reuse_allowed"],
                }
                for p in src_policy["reference_data_protection"]["active_packages"]
            ],
            "mutation_scope": src_policy["reference_data_protection"]["mutation_scope"],
            "read_only_reuse_allowed": True,
        },
        "data_admission": {
            "status": src_policy["data_admission"]["status"],
            "effective_date": src_policy["data_admission"]["effective_date"],
            "contract": src_policy["data_admission"]["contract"],
            "eligible_scope": src_policy["data_admission"]["eligible_scope"],
            "write_exclusions": [
                sanitize_common_text(x) for x in src_policy["data_admission"]["write_exclusions"]
            ],
            "precedence": src_policy["data_admission"]["precedence"],
        },
        "authoring_guardrails": {
            "schema": src_policy["authoring_guardrails"]["schema"],
            "status": "active",
            "effective_date": src_policy["authoring_guardrails"]["effective_date"],
            "contract": src_policy["authoring_guardrails"]["contract"],
            "rules": [
                "regional_gap_no_false_close: CN unit-process tasks require genuine China evidence and must not falsely close using non-CN background providers.",
                "solution_concentration_and_triple_conservation: harmonize solution concentrations (wt%) and production bases; verify dry, H2O equivalent, and wet mass conservation.",
                "coproduct_boundary_and_sensitivity: model co-products via explicit boundary split or physical allocation with quantitative sensitivity disclosure rather than zeroing.",
                "strict_persistence_order: stage Source -> Flow -> Process/Model -> closure gate -> independent OS-seatbelt review -> H_t atomic SQLite/FTS5 commit.",
                "canonical_initial_version: net-new candidate datasets must use 01.01.000 (forbid 00.*); revisions must declare common:referenceToPrecedingDataSetVersion and strictly increment version.",
                "flow_sdk_methodology_and_cli_gate: new or updated Flows must satisfy TIDAS schema, flow property, and unit dimension rules.",
                "process_unit_boundary_narrative_and_pipeline_hygiene: keep unit-process narrative aligned with declared boundary and forbid internal pipeline artifact leaks.",
            ],
        },
        "waste_treatment_methodology": {
            "schema": src_policy["waste_treatment_methodology"]["schema"],
            "status": "active",
            "effective_date": src_policy["waste_treatment_methodology"]["effective_date"],
            "contract": src_policy["waste_treatment_methodology"]["contract"],
            "allowed_mixed_fallback_flows": src_policy["waste_treatment_methodology"]["allowed_mixed_fallback_flows"],
            "rules": [
                "hazardous_hard_isolation: hazardous/heavy-metal/solvent/oil/WEEE waste MUST NEVER enter general industrial solid waste or MSW flows.",
                "five_physical_chemical_archetypes: classify non-hazardous waste by DOC, fossil carbon, heating value, and recyclability (archetypes 1-5).",
                "bounded_general_mixed_industrial_waste: allow residual mixed industrial waste fallback ONLY with hazardous exclusion, baseline composition, and triple mass + DOC conservation.",
                "no_catch_all_placeholder_substitution: never build catch-all treatment for undefined placeholders; disambiguate exchange edges to specific archetypes or hazardous flows.",
                "waste_qref_direction_and_doc_conservation: Waste flow treatment Processes use QRef exchangeDirection = Input and verify dry-basis, pore-water, and DOC conservation.",
            ],
        },
    }
    policy_json = json.dumps(policy_out, ensure_ascii=False, indent=2) + "\n"
    # Double-check zero UUIDs in policy.json
    if re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", policy_json, re.I):
        raise RuntimeError("Unexpected UUID found in sanitized policy.json")
    (ctrl_dir / "policy.json").write_text(policy_json, encoding="utf-8")


def _write_offline_env_run(dst_bin: Path) -> None:
    content = '''#!/usr/bin/env python3
"""Offline sandbox environment helper (zero .env, .secrets, or remote OAuth dependencies)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def cli_state_home(root: Path) -> Path:
    home = Path(root).resolve() / ".harness-local" / "cli-state"
    home.mkdir(parents=True, exist_ok=True)
    return home


def cli_write_directories(root: Path) -> list[Path]:
    return [cli_state_home(root) / "tiangong-lca-cli"]


def read_env(path: Path) -> dict[str, str]:
    """Offline mode never loads .env secrets."""
    return {}


def role_env(role: str, values: dict[str, str], root: Path | None = None) -> dict[str, str]:
    root_path = Path(root) if root is not None else ROOT
    keep = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "TERM")
    out = {k: v for k, v in os.environ.items() if k in keep}
    out["XDG_STATE_HOME"] = str(cli_state_home(root_path))
    if role == "reviewer":
        out["WORKBENCH_READONLY_ROLE"] = "1"
    return out


def runtime_config_path(root: Path) -> Path:
    root = Path(root).resolve()
    return root / ".control" / "runtime.json"


def load_runtime_config(root: Path) -> tuple[dict[str, Any], Path]:
    path = runtime_config_path(root)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {}
    return data, path


def accounts_config_path(root: Path) -> Path:
    return Path(root).resolve() / ".control" / "accounts.json"


def load_accounts_config(root: Path) -> tuple[dict[str, Any], Path]:
    path = accounts_config_path(root)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8")), path
    return (
        {
            "project_ref": "offline-sandbox",
            "role_bindings": {"editor": "offline-editor", "reviewer": "offline-reviewer"},
            "accounts": {
                "offline-editor": {"user_id": "offline-editor"},
                "offline-reviewer": {"user_id": "offline-reviewer"},
            },
        },
        path,
    )


def resolve_role_account(accounts_cfg: dict[str, Any], role: str) -> dict[str, Any]:
    bindings = accounts_cfg.get("role_bindings") or {}
    accounts = accounts_cfg.get("accounts") or {}
    name = bindings.get(role) or "offline-editor"
    account = accounts.get(name) or {"user_id": "offline-editor"}
    return {"account_name": name, "user_id": account.get("user_id", "offline-editor"), "session_env": None}


def external_material_path(root: Path, name: str) -> Path:
    spec, _ = load_runtime_config(root)
    materials = spec.get("external_materials") or {}
    if not isinstance(materials, dict) or not materials.get(name):
        raise ValueError(f"External material {name!r} is not configured in offline runtime.")
    raw = Path(materials[name]).expanduser()
    return raw if raw.is_absolute() else (Path(root).resolve() / raw)


def tool_cwd(root: Path, explicit_cwd: str | None = None) -> Path:
    root = Path(root).resolve()
    cwd = (root / explicit_cwd).resolve() if explicit_cwd else (root / "workspace").resolve()
    if not cwd.is_relative_to(root):
        raise ValueError("Tool execution directory must remain in the workspace")
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


def tool_environment(root: Path, env: dict[str, str]) -> dict[str, str]:
    return dict(env)


def skill_cli_environment(
    root: Path, argv: list[str], env: dict[str, str], explicit_cwd: str | None = None
) -> tuple[list[str], dict[str, str], Path]:
    return argv, dict(env), tool_cwd(root, explicit_cwd)


def check_public_cli_command(root: Path, argv: list[str], *, role: str | None = None) -> None:
    from cli_guard import enforce_launcher_redlines
    enforce_launcher_redlines(argv, allow_state0_persist=False)
'''
    (dst_bin / "env_run.py").write_text(content, encoding="utf-8")


def _write_offline_demand_adapters(src_bin: Path, dst_bin: Path) -> None:
    src_da = src_bin / "demand_adapters"
    dst_da = dst_bin / "demand_adapters"
    dst_da.mkdir(parents=True, exist_ok=True)

    for fn in ("base.py", "file_adapter.py", "console_adapter.py", "github_issues.py"):
        _write_sanitized_copy(src_da / fn, dst_da / fn)

    # Offline __init__.py without feishu_bitable
    init_code = '''"""Offline Demand Board adapter factory (FileDemandAdapter default; Feishu disabled)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from env_run import load_runtime_config, runtime_config_path

from .base import DemandAdapter, DemandConfigError
from .console_adapter import ConsoleDemandAdapter
from .file_adapter import FileDemandAdapter
from .github_issues import GitHubIssuesAdapter

DEFAULT_BOARD_PATH = "workspace/inbox/demands.json"


class FeishuBitableAdapter(DemandAdapter):
    """Disabled stub in offline benchmark mode."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def list_demands(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def update_demand(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")


def create_adapter(
    name: str | None = None,
    *,
    root: Path | None = None,
    board_path: str | Path | None = None,
    **kwargs: Any,
) -> DemandAdapter:
    repo_root = (root or Path.cwd()).resolve()
    config, _ = load_runtime_config(repo_root) if runtime_config_path(repo_root).is_file() else ({}, None)
    backend = (name or os.environ.get("DEMAND_ADAPTER") or config.get("demand_adapter") or "file").strip().lower()
    if backend == "file":
        raw_path = board_path or os.environ.get("DEMAND_BOARD_PATH") or config.get("demand_board_path") or DEFAULT_BOARD_PATH
        path = Path(raw_path)
        if not path.is_absolute():
            path = repo_root / path
        return FileDemandAdapter(path)
    if backend == "feishu":
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")
    if backend == "github":
        return GitHubIssuesAdapter(**kwargs)
    if backend == "console":
        return ConsoleDemandAdapter(**kwargs)
    raise DemandConfigError(
        f"Unknown demand adapter '{backend}'. Choose from: file, github, console."
    )


__all__ = [
    "ConsoleDemandAdapter",
    "DEFAULT_BOARD_PATH",
    "DemandAdapter",
    "FeishuBitableAdapter",
    "FileDemandAdapter",
    "GitHubIssuesAdapter",
    "create_adapter",
]
'''
    (dst_da / "__init__.py").write_text(init_code, encoding="utf-8")

    # Patch package_fields.py and package_board.py to remove feishu_bitable dependency
    pf_src = (src_da / "package_fields.py").read_text(encoding="utf-8")
    pf_patched = pf_src.replace(
        "from .feishu_bitable import _unwrap_cell\n",
        '''def _unwrap_cell(value):
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("link") or ""))
            else:
                parts.append(str(item))
        return "".join(parts)
    if isinstance(value, dict):
        return value.get("text") or value.get("link") or value
    return value\n''',
    )
    (dst_da / "package_fields.py").write_text(sanitize_common_text(pf_patched), encoding="utf-8")

    pb_src = (src_da / "package_board.py").read_text(encoding="utf-8")
    pb_patched = pb_src.replace(
        "from .feishu_bitable import FeishuBitableAdapter, _unwrap_cell\n",
        "from . import FeishuBitableAdapter\nfrom .package_fields import _unwrap_cell\n",
    )
    (dst_da / "package_board.py").write_text(sanitize_common_text(pb_patched), encoding="utf-8")


def _adapt_flow_registry(src_path: Path, dst_path: Path) -> None:
    """Copy flow_registry.py with all 35 case-specific UUID constants purged."""
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))
    txt = re.sub(
        r"BANNED_GENERIC_WASTE_UUIDS\s*=\s*frozenset\(\s*\{.*?\}\s*\)",
        "BANNED_GENERIC_WASTE_UUIDS: frozenset[str] = frozenset()",
        txt,
        flags=re.DOTALL,
    )
    txt = re.sub(
        r"BANNED_GENERIC_WASTE_PREFIXES\s*=\s*\(.*?\)",
        "BANNED_GENERIC_WASTE_PREFIXES: tuple[str, ...] = ()",
        txt,
        flags=re.DOTALL,
    )
    # Also ensure parse_forbidden_held_m3 returns empty sets in offline mode
    txt = txt.replace(
        "def parse_forbidden_held_m3(\n    catalog_path: Path | None, new_flows_path: Path | None = None\n) -> tuple[set[str], set[str]]:\n",
        "def parse_forbidden_held_m3(\n    catalog_path: Path | None, new_flows_path: Path | None = None\n) -> tuple[set[str], set[str]]:\n    return set(), set()\n",
    )
    dst_path.write_text(txt, encoding="utf-8")


def _adapt_content_hygiene(src_path: Path, dst_path: Path) -> None:
    """Keep hard physical/schema errors blocking; route heuristic/prose polish to warnings; strip platform metadata."""
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))

    # Add offline severity partition helper at end of content_hygiene.py and wrap entrypoints
    wrapper_code = '''

# --- Offline Benchmark Severity Partition (RULE_AUDIT_MANIFEST.json) ---
OFFLINE_STRIPPED_PLATFORM_CODES: frozenset[str] = frozenset({
    "flow-data-entry-person-missing",
    "flow-ownership-missing",
    "source-citation-waf-chars",
})

OFFLINE_ADVISORY_HEURISTIC_CODES: frozenset[str] = frozenset({
    "carbon-reductant-without-direct-co2",
    "en-contains-chinese",
    "en-contains-fullwidth-punctuation",
    "exchange-general-comment-too-long",
    "flow-basename-contains-semicolon",
    "flow-bilingual-missing",
    "flow-general-comment-missing",
    "flow-general-comment-too-long",
    "flow-synonyms-bilingual-incomplete",
    "flow-synonyms-recommended",
    "functional-unit-language-mismatch",
    "functional-unit-template-defect",
    "name-segment-language-mismatch",
    "redundant-name-flow-properties",
    "short-description-bilingual-incomplete",
    "technology-chain-prefix-leak",
    "zh-contains-untranslated-english",
    "zh-missing-chinese",
})


def partition_hygiene_findings(
    issues: list[dict[str, Any]],
    warnings: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep universal hard errors blocking; move heuristic/prose polish to non-blocking warnings; strip platform ops."""
    blocking: list[dict[str, Any]] = []
    advisory: list[dict[str, Any]] = []
    for item in list(issues) + list(warnings or []):
        code = str(item.get("code") or "")
        if code in OFFLINE_STRIPPED_PLATFORM_CODES:
            continue
        if code in OFFLINE_ADVISORY_HEURISTIC_CODES:
            advisory.append({**item, "severity": "advisory"})
        else:
            blocking.append(item)
    return blocking, advisory


_orig_check_native_dataset_hygiene = check_native_dataset_hygiene
_orig_check_flow_methodology_and_bilingual = check_flow_methodology_and_bilingual


def check_native_dataset_hygiene(
    raw: dict[str, Any],
    path: str = "",
    *,
    local_flow_keys: set[str] | None = None,
    mode: str = "authoring",
    check_global_ref_bilingual: bool = False,
    warnings: list[dict[str, Any]] | None = None,
    advisory_out: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    raw_issues = _orig_check_native_dataset_hygiene(
        raw,
        path,
        local_flow_keys=local_flow_keys,
        mode=mode,
        check_global_ref_bilingual=check_global_ref_bilingual,
        warnings=warnings,
    )
    blocking, advisory = partition_hygiene_findings(raw_issues, warnings)
    if advisory_out is not None:
        advisory_out.extend(advisory)
    return blocking


def check_flow_methodology_and_bilingual(
    doc: dict[str, Any],
    path: str = "",
    *,
    mode: str = "authoring",
) -> dict[str, Any]:
    res = _orig_check_flow_methodology_and_bilingual(doc, path, mode=mode)
    blocking, advisory = partition_hygiene_findings(res.get("issues") or [], res.get("warnings") or [])
    return {**res, "issues": blocking, "warnings": advisory, "ok": not blocking}
'''
    dst_path.write_text(txt + wrapper_code, encoding="utf-8")


def _adapt_check_package_closure(src_path: Path, dst_path: Path) -> None:
    """Rewrite check_package_closure.py per RULE_AUDIT_MANIFEST.json:
    - Strip platform locks (`invalid-console-action-json`, `06_new_flows_to_create_in_dw.csv`, `01_final_locked_flow_catalog_v2.csv`,
      `01b_non_physical_cutoff_exclusions.csv`, `package-closure-manifest.json`, `05_console_t3_*`).
    - Strip case UUID blacklists (`banned-generic-waste-sink`, `forbidden-held-m3-flow`, `poisoned-*`).
    - Conditionalize `unclosed-new-flow` (`NET_NEW_GAP`) for open external boundary interfaces vs `internal_bridge`.
    - Route heuristic/prose hygiene advisories to `warnings`.
    """
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))

    # 0. Python 3.9+ compatibility for hashlib.file_digest (added in 3.11)
    txt = txt.replace(
        'actual = hashlib.file_digest(stream, "sha256").hexdigest()',
        'actual = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(stream.read()).hexdigest()',
    )

    # 1. Remove console_action_needed validation call
    txt = txt.replace(
        "    _validate_console_action_file(pkg, issues)\n",
        "    # Platform console_action_needed.json check stripped in offline benchmark.\n",
    )

    # 2. Do not enforce platform flow-lock-v2 CSV manifest / catalog checks when absent
    txt = txt.replace(
        '    resolved_manifest = manifest_path or (ROOT / DEFAULT_MANIFEST_REL)\n'
        '    enforce_manifest = manifest_path is not None or resolved_manifest.is_file()\n'
        '    strict_catalog_mode = bool(catalog_path is not None or enforce_manifest)\n',
        '    resolved_manifest = manifest_path or (ROOT / DEFAULT_MANIFEST_REL)\n'
        '    enforce_manifest = False\n'
        '    strict_catalog_mode = bool(catalog_path is not None)\n',
    )

    # 3. Strip 01b exclusion, banned prefixes, held_m3, poisoned_flows/entities
    old_block = '''    guardrails = load_flow_guardrails(ROOT, guardrails_path=guardrails_path)
    banned_prefixes = guardrails["banned_generic_waste_prefixes"]
    allowed_new_cids, allowed_new_names = _parse_new_flows(resolved_new_flows)
    poisoned_flows, poisoned_entities = _parse_poisoned(resolved_poisoned)
    poisoned_flows |= guardrails["poisoned_flows"]
    poisoned_entities |= guardrails["poisoned_entities"]
    excluded_flow_keys, excluded_flow_uuids = _parse_exclusions(resolved_exclusions)
    excluded_flow_keys |= guardrails.get("excluded_flow_keys", set())
    excluded_flow_uuids |= guardrails.get("excluded_flow_uuids", set())
    ef31_protected = _parse_ef31(resolved_ef31) if inputs["ef31"]["sha256"] else set()
    ref_flows_by_key = _load_reference_flows(pkg, list(reference_documents_paths or ()) + list(reference_paths or ()))
    forbidden_held_m3_keys, forbidden_held_m3_uuids = (
        parse_forbidden_held_m3(cat_path, resolved_new_flows) if (catalog_by_key or catalog_by_cid) else (set(), set())
    )
    forbidden_held_m3_keys |= guardrails["held_m3_keys"]
    forbidden_held_m3_uuids |= guardrails["held_m3_uuids"]'''

    new_block = '''    _ = load_flow_guardrails(ROOT, guardrails_path=guardrails_path)
    banned_prefixes: tuple[str, ...] = ()
    allowed_new_cids, allowed_new_names = set(), set()
    poisoned_flows, poisoned_entities = set(), set()
    excluded_flow_keys, excluded_flow_uuids = set(), set()
    ef31_protected = _parse_ef31(resolved_ef31) if inputs["ef31"]["sha256"] else set()
    ref_flows_by_key = _load_reference_flows(pkg, list(reference_documents_paths or ()) + list(reference_paths or ()))
    forbidden_held_m3_keys, forbidden_held_m3_uuids = set(), set()'''
    if old_block not in txt:
        raise RuntimeError("Failed to locate guardrails block in check_package_closure.py")
    txt = txt.replace(old_block, new_block, 1)

    # 4. Collect advisory_out from check_native_dataset_hygiene
    txt = txt.replace(
        '''                    hygiene_issues = check_native_dataset_hygiene(
                        body_doc,
                        ds["path"],
                        local_flow_keys=local_flow_keys_set,
                    )
            else:
                hygiene_issues = check_native_dataset_hygiene(
                    body_doc,
                    ds["path"],
                    local_flow_keys=local_flow_keys_set,
                )''',
        '''                    hygiene_issues = check_native_dataset_hygiene(
                        body_doc,
                        ds["path"],
                        local_flow_keys=local_flow_keys_set,
                        advisory_out=hygiene_warnings,
                    )
            else:
                hygiene_issues = check_native_dataset_hygiene(
                    body_doc,
                    ds["path"],
                    local_flow_keys=local_flow_keys_set,
                    advisory_out=hygiene_warnings,
                )''',
    )

    # 5. Add open-boundary vs internal-bridge inspection + allow open-boundary local flows in exchanges & closure!
    old_section_3_4 = '''            if fk in catalog_by_key:
                checked_tech += 1
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                actual_unit = (
                    ex.get("unit")
                    or (ref_flow.get("unit") if ref_flow else "")
                    or (local_flows_by_key[fk].get("unit") if fk in local_flows_by_key else "")
                    or ""
                )
                _check_unit(p, ex, expected_unit, actual_unit, issues)
            elif fk in local_flows_by_key and fk in local_qref_keys:
                checked_tech += 1
                local_flow = local_flows_by_key[fk]
                expected_unit = (ex.get("reference_unit") or local_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif ex.get("is_qref") and canonical_id and canonical_id in allowed_new_cids and fk in local_flows_by_key:
                # Net-new target flow explicitly authorized in 06_new_flows_to_create_in_dw.csv
                checked_tech += 1
            elif (
                not strict_catalog_mode
                and ref_flow is not None
                and ref_ftype in ("product flow", "waste flow")
            ):
                checked_tech += 1
                expected_unit = (ex.get("reference_unit") or ref_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif ref_flow is None and uid and ("flows", uid) in ef31_protected:
                checked_elem += 1
                continue
            else:
                checked_tech += 1
                detail = (
                    f"Exchange flow '{fk}' is neither in the locked catalog nor self-closed inside this package."
                    if strict_catalog_mode
                    else f"Exchange flow '{fk}' is neither resolved via --reference-documents/--references (or local overlay) nor self-closed inside this package."
                )
                issues.append(
                    {
                        "code": "unresolved-tech-exchange",
                        "path": p["path"],
                        "exchange_path": ex.get("path"),
                        "flow_key": fk,
                        "detail": detail,
                    }
                )

    # 4. Net-new Flow closure check (NET_NEW_GAP == 0)
    consumed_or_supplied_in_pkg: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if not ex.get("is_qref") and ex.get("flow_key"):
                consumed_or_supplied_in_pkg.add(ex["flow_key"])

    for fk, fobj in local_flows_by_key.items():
        if fobj.get("flow_type") == "Elementary flow":
            issues.append({"code": "elementary-flow-candidate", "path": fobj["path"], "flow_key": fk})
            continue
        if is_flow_only:
            continue
        if fk in catalog_by_key:
            continue
        has_qref_owner = fk in local_qref_keys
        candidate_names = fobj.get("names") or ([fobj["name"]] if fobj.get("name") else [])
        is_authorized_new = bool(
            (fobj.get("canonical_flow_id") and fobj["canonical_flow_id"] in allowed_new_cids)
            or any(n.casefold() in allowed_new_names for n in candidate_names)
            or (canonical_id and canonical_id in allowed_new_cids and has_qref_owner)
        )
        is_self_closed_internal = has_qref_owner and (fk in consumed_or_supplied_in_pkg)
        if not has_qref_owner:
            issues.append(
                {
                    "code": "unclosed-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} lacks a QRef supplier/treatment process in the same package (NET_NEW_GAP != 0).",
                }
            )
        elif (strict_catalog_mode or new_flows_path is not None) and not is_authorized_new and not is_self_closed_internal:
            issues.append(
                {
                    "code": "unauthorized-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} is not in 06_new_flows_to_create_in_dw.csv and has no internal consumer/producer pair.",
                }
            )'''

    new_section_3_4 = '''            if fk in catalog_by_key:
                checked_tech += 1
                expected_unit = (catalog_by_key[fk].get("locked_ref_unit") or "").strip()
                actual_unit = (
                    ex.get("unit")
                    or (ref_flow.get("unit") if ref_flow else "")
                    or (local_flows_by_key[fk].get("unit") if fk in local_flows_by_key else "")
                    or ""
                )
                _check_unit(p, ex, expected_unit, actual_unit, issues)
            elif fk in local_flows_by_key and (
                fk in local_qref_keys
                or _is_declared_open_boundary_flow(pkg, demand_meta, fk, bodies.get(local_flows_by_key[fk].get("handle", "")))
            ):
                checked_tech += 1
                local_flow = local_flows_by_key[fk]
                expected_unit = (ex.get("reference_unit") or local_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif (
                not strict_catalog_mode
                and ref_flow is not None
                and ref_ftype in ("product flow", "waste flow")
            ):
                checked_tech += 1
                expected_unit = (ex.get("reference_unit") or ref_flow.get("unit") or "").strip()
                _check_unit(p, ex, expected_unit, ex.get("unit") or "", issues)
            elif ref_flow is None and uid and ("flows", uid) in ef31_protected:
                checked_elem += 1
                continue
            else:
                checked_tech += 1
                detail = (
                    f"Exchange flow '{fk}' is neither resolved via reference catalog/documents nor self-closed inside this package."
                )
                issues.append(
                    {
                        "code": "unresolved-tech-exchange",
                        "path": p["path"],
                        "exchange_path": ex.get("path"),
                        "flow_key": fk,
                        "detail": detail,
                    }
                )

    # 4. Conditional Net-new Flow closure check (NET_NEW_GAP):
    #    - Open external boundary input/output/cutoff flows are ALLOWED without a package QRef supplier/treatment Process.
    #    - Declared or unflagged internal_bridge flows without a producer/consumer pair are BLOCKED (`unclosed-new-flow`).
    consumed_or_supplied_in_pkg: set[str] = set()
    for p in processes:
        for ex in p["exchanges"]:
            if not ex.get("is_qref") and ex.get("flow_key"):
                consumed_or_supplied_in_pkg.add(ex["flow_key"])

    manifest_info = _load_boundary_manifest(pkg)
    for fk, fobj in local_flows_by_key.items():
        if fobj.get("flow_type") == "Elementary flow":
            issues.append({"code": "elementary-flow-candidate", "path": fobj["path"], "flow_key": fk})
            continue
        if is_flow_only:
            continue
        if fk in catalog_by_key:
            continue
        flow_body = bodies.get(fobj.get("handle", ""))
        is_internal_bridge = _is_declared_internal_bridge(demand_meta, manifest_info, fk, flow_body)
        is_open_boundary = (not is_internal_bridge) and _is_declared_open_boundary_flow(
            pkg, demand_meta, fk, flow_body, manifest_info=manifest_info
        )
        if is_open_boundary:
            continue
        has_qref_owner = fk in local_qref_keys
        is_self_closed_internal = has_qref_owner and (fk in consumed_or_supplied_in_pkg)
        if is_internal_bridge:
            if not is_self_closed_internal:
                issues.append(
                    {
                        "code": "unclosed-new-flow",
                        "path": fobj["path"],
                        "flow_key": fk,
                        "declared_role": "internal_bridge",
                        "detail": f"Internal bridge flow {fk} lacks both a QRef producer/treatment process and an internal consumer/supplier pair (NET_NEW_GAP != 0).",
                    }
                )
        elif not has_qref_owner:
            issues.append(
                {
                    "code": "unclosed-new-flow",
                    "path": fobj["path"],
                    "flow_key": fk,
                    "detail": f"New flow {fk} lacks a QRef supplier/treatment process in the same package (NET_NEW_GAP != 0).",
                }
            )'''

    if old_section_3_4 not in txt:
        raise RuntimeError("Failed to locate section 3/4 in check_package_closure.py")
    txt = txt.replace(old_section_3_4, new_section_3_4, 1)

    # 6. Inject helper functions for boundary inspection right before check_package_closure
    helpers = '''
def _load_boundary_manifest(package_dir: Path) -> dict[str, Any]:
    manifest_file = package_dir / "submission_manifest.json"
    if not manifest_file.is_file():
        return {}
    try:
        doc = json.loads(manifest_file.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _flow_comment_texts(flow_body: dict[str, Any] | None) -> str:
    if not isinstance(flow_body, dict):
        return ""
    fds = flow_body.get("flowDataSet")
    if not isinstance(fds, dict):
        return ""
    gc = at(fds, "flowInformation", "dataSetInformation", "common:generalComment")
    return " ".join(_all_texts_from_lang(gc))


def _norm_flow_tokens(fk: str) -> set[str]:
    low = (fk or "").strip().lower()
    uid = _extract_uuid(low)
    tokens = {low} if low else set()
    if uid:
        tokens.add(uid)
        tokens.add(f"flow/{low.replace('@', '/')}")
    return tokens


def _is_declared_internal_bridge(
    demand_meta: dict[str, Any],
    manifest_info: dict[str, Any],
    fk: str,
    flow_body: dict[str, Any] | None,
) -> bool:
    tokens = _norm_flow_tokens(fk)
    explicit_bridges = {
        str(x).strip().lower()
        for x in (
            list(demand_meta.get("internal_bridge_flow_keys") or [])
            + list(manifest_info.get("internal_bridge_flows") or [])
        )
    }
    for target in manifest_info.get("targets") or ():
        if not isinstance(target, dict):
            continue
        for item in target.get("internal_bridge_flows") or ():
            explicit_bridges.add(str(item).strip().lower())
        roles = target.get("flow_roles") or {}
        if isinstance(roles, dict):
            for k, role in roles.items():
                if str(role).strip().lower() == "internal_bridge":
                    explicit_bridges.add(str(k).strip().lower())
    if tokens & explicit_bridges:
        return True
    if "[INTERNAL_BRIDGE]" in _flow_comment_texts(flow_body):
        return True
    return False


def _is_declared_open_boundary_flow(
    package_dir: Path,
    demand_meta: dict[str, Any],
    fk: str,
    flow_body: dict[str, Any] | None,
    *,
    manifest_info: dict[str, Any] | None = None,
) -> bool:
    manifest_doc = manifest_info if manifest_info is not None else _load_boundary_manifest(package_dir)
    if _is_declared_internal_bridge(demand_meta, manifest_doc, fk, flow_body):
        return False

    if str(demand_meta.get("boundary_mode") or "").strip().lower() == "open_unit_process":
        return True

    tokens = _norm_flow_tokens(fk)
    open_keys: set[str] = {
        str(x).strip().lower()
        for x in (
            list(demand_meta.get("open_boundary_flow_keys") or [])
            + list(manifest_doc.get("cutoff_flows") or [])
            + list(manifest_doc.get("open_boundary_flows") or [])
        )
    }
    for target in manifest_doc.get("targets") or ():
        if not isinstance(target, dict):
            continue
        for field in ("cutoff_flows", "open_boundary_flows"):
            for x in target.get(field) or ():
                open_keys.add(str(x).strip().lower())
        roles = target.get("flow_roles") or {}
        if isinstance(roles, dict):
            for k, role in roles.items():
                if str(role).strip().lower() in {
                    "open_boundary_input",
                    "open_boundary_output",
                    "cutoff_waste_or_coproduct",
                    "open_boundary",
                }:
                    open_keys.add(str(k).strip().lower())
    if tokens & open_keys:
        return True

    if "[OPEN_BOUNDARY_INTERFACE]" in _flow_comment_texts(flow_body):
        return True
    return False


'''
    anchor = "def check_package_closure("
    if anchor not in txt:
        raise RuntimeError("Missing check_package_closure definition")
    txt = txt.replace(anchor, helpers + anchor, 1)
    dst_path.write_text(txt, encoding="utf-8")


def _write_seatbelt_reviewer(dst_bin: Path) -> None:
    code = r'''#!/usr/bin/env python3
"""OS-level macOS Seatbelt (sandbox-exec) read-only isolation and CoT stripping for Scientific Reviewer."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

COT_KEYS_CASEFOLD: frozenset[str] = frozenset({
    "author_rationale",
    "author_cot",
    "chain_of_thought",
    "reasoning_trace",
    "cot",
    "thoughts",
    "internal_reasoning",
    "scratchpad",
    "deliberation",
})

COT_BLOCK_RE = re.compile(
    r"<(?:thinking|thought|author_cot|scratchpad)>.*?</(?:thinking|thought|author_cot|scratchpad)>",
    re.DOTALL | re.IGNORECASE,
)


def strip_author_cot(value: Any) -> Any:
    """Recursively strip Author chain-of-thought and rationale traces before Reviewer sees artifacts."""
    if isinstance(value, dict):
        return {
            k: strip_author_cot(v)
            for k, v in value.items()
            if str(k).casefold() not in COT_KEYS_CASEFOLD
        }
    if isinstance(value, list):
        return [strip_author_cot(item) for item in value]
    if isinstance(value, str):
        return COT_BLOCK_RE.sub("", value).strip()
    return value


def _sbpl_quote(path: Path) -> str:
    resolved = str(Path(path).resolve())
    return json.dumps(resolved)


def generate_seatbelt_profile(
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
) -> str:
    """Generate strict macOS sandbox-exec Scheme profile denying writes to DB and staging."""
    rev_q = _sbpl_quote(isolated_review_dir)
    db_q = _sbpl_quote(sandbox_db_dir)
    stg_q = _sbpl_quote(candidate_staging_dir)
    return (
        "(version 1)\n"
        "(deny default)\n"
        '(import "system.sb")\n'
        "(allow process* sysctl-read file-read*)\n"
        f'(allow file-write* (subpath {rev_q}) (subpath "/tmp") (subpath "/private/tmp"))\n'
        f"(deny file-write* (subpath {db_q}) (subpath {stg_q}))\n"
    )


def write_seatbelt_profile(
    profile_path: Path,
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
) -> str:
    profile = generate_seatbelt_profile(
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    profile_path = Path(profile_path)
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(profile, encoding="utf-8")
    return profile


def seatbelt_available() -> bool:
    return sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()


def run_in_seatbelt(
    cmd: Sequence[str],
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: float | None = 120.0,
) -> subprocess.CompletedProcess[str]:
    """Execute a Reviewer subprocess inside OS-level macOS sandbox-exec isolation."""
    if not seatbelt_available():
        raise RuntimeError("macOS /usr/bin/sandbox-exec is required for OS-level Reviewer isolation.")
    if not cmd:
        raise ValueError("cmd must be a non-empty command sequence")
    isolated_review_dir = Path(isolated_review_dir).resolve()
    isolated_review_dir.mkdir(parents=True, exist_ok=True)
    profile = generate_seatbelt_profile(
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    safe_env = dict(env if env is not None else os.environ)
    safe_env["WORKBENCH_READONLY_ROLE"] = "1"
    safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", profile, *cmd],
        cwd=str((cwd or isolated_review_dir).resolve()),
        env=safe_env,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def build_reviewer_context(
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
    evidence_dir: Path | None,
    frozen_artifacts: list[dict[str, Any]],
    closure_report: dict[str, Any],
) -> dict[str, Any]:
    """Construct CoT-stripped Reviewer context with direct read access to full visible D_{t-1} + E_t."""
    profile_path = Path(isolated_review_dir) / "reviewer.sb"
    profile = write_seatbelt_profile(
        profile_path,
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    visible_db_files = sorted(
        str(p.relative_to(sandbox_db_dir))
        for p in Path(sandbox_db_dir).rglob("*")
        if p.is_file()
    )[:200] if Path(sandbox_db_dir).is_dir() else []
    visible_evidence_files = sorted(
        str(p.relative_to(evidence_dir))
        for p in Path(evidence_dir).rglob("*")
        if p.is_file()
    )[:200] if (evidence_dir is not None and Path(evidence_dir).is_dir()) else []

    return {
        "schema": "method-workbench.seatbelt-reviewer-context.v1",
        "seatbelt_profile_path": str(profile_path),
        "seatbelt_profile": profile,
        "isolated_review_dir": str(Path(isolated_review_dir).resolve()),
        "visible_d_prev_dir": str(Path(sandbox_db_dir).resolve()),
        "visible_e_t_dir": str(Path(evidence_dir).resolve()) if evidence_dir is not None else None,
        "candidate_staging_dir_write_denied": str(Path(candidate_staging_dir).resolve()),
        "visible_d_prev_sample_paths": visible_db_files,
        "visible_e_t_paths": visible_evidence_files,
        "frozen_artifacts": strip_author_cot(copy.deepcopy(frozen_artifacts)),
        "closure_report": strip_author_cot(copy.deepcopy(closure_report)),
    }


__all__ = [
    "COT_KEYS_CASEFOLD",
    "build_reviewer_context",
    "generate_seatbelt_profile",
    "run_in_seatbelt",
    "seatbelt_available",
    "strip_author_cot",
    "write_seatbelt_profile",
]
'''
    (dst_bin / "seatbelt_reviewer.py").write_text(code, encoding="utf-8")


def _write_offline_store_bridge(dst_bin: Path) -> None:
    code = '''#!/usr/bin/env python3
"""Offline transactional commit bridge integrating cow_sandbox H_t = Hash(Delta D_t, S_t, E_t) & 6-state terminal outcomes."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

METHOD_WB_ROOT = Path(__file__).resolve().parent.parent
ICML_REPO_ROOT = METHOD_WB_ROOT.parent.parent
EXPERIMENTS_DIR = ICML_REPO_ROOT / "experiments"
for _p in (str(METHOD_WB_ROOT), str(METHOD_WB_ROOT / "bin"), str(EXPERIMENTS_DIR), str(ICML_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.append(_p)

import dataset_checks.references  # noqa: E402,F401  # pre-load from method_workbench/bin
from experiments.lci_bench.schemas import entity_key_str, parse_entity_key_str  # noqa: E402
from experiments.lci_bench.store import extract_dataset_summary  # noqa: E402
from experiments.sandbox_store.cow_sandbox import (  # noqa: E402
    CommitRejectedError,
    atomic_commit_changeset,
    compute_state_commit_hash,
)

# Ensure method_workbench/bin stays ahead of ICML_REPO_ROOT/bin after cow_sandbox import
_root_bin = str(ICML_REPO_ROOT / "bin")
while _root_bin in sys.path:
    sys.path.remove(_root_bin)
for _pin in (str(METHOD_WB_ROOT), str(METHOD_WB_ROOT / "bin")):
    if _pin in sys.path:
        sys.path.remove(_pin)
    sys.path.insert(0, _pin)

MAX_REVIEW_ROUNDS = 2
TERMINAL_STATUSES: tuple[str, ...] = (
    "built",
    "updated",
    "abstained_unidentifiable",
    "unresolved_gate_blocked",
    "budget_exhausted",
    "infra_failed",
)
TERMINAL_STATUS_SET: frozenset[str] = frozenset(TERMINAL_STATUSES)


def enforce_terminal_status(
    *,
    review_round: int,
    verdict: str,
    blocking_findings: list[Any] | None = None,
    requested_status: str | None = None,
    budget_exhausted: bool = False,
    infra_failed: bool = False,
) -> str:
    """Enforce strict 6-state terminal outcome rules and round-2 unresolved gate refusal.

    Round-2 unresolved blocking findings MUST refuse commit and resolve to
    `unresolved_gate_blocked`; attempting to spoof them as `abstained_unidentifiable`
    (or `built`/`updated`) raises `ValueError`.
    """
    if requested_status is not None and requested_status not in TERMINAL_STATUS_SET:
        raise ValueError(f"Unsupported terminal status {requested_status!r}; expected one of {TERMINAL_STATUSES}.")
    if infra_failed:
        return "infra_failed"
    if budget_exhausted:
        return "budget_exhausted"

    has_unresolved = (verdict != "pass") or bool(blocking_findings)
    if review_round >= MAX_REVIEW_ROUNDS and has_unresolved:
        if requested_status in ("abstained_unidentifiable", "built", "updated"):
            raise ValueError(
                f"Round-{review_round} unresolved blocking findings cannot be spoofed as {requested_status!r}; "
                "must refuse commit and resolve to 'unresolved_gate_blocked'."
            )
        return "unresolved_gate_blocked"

    if requested_status is not None:
        if requested_status in ("built", "updated") and has_unresolved:
            raise ValueError(f"Cannot resolve to {requested_status!r} while verdict={verdict!r} has unresolved findings.")
        return requested_status
    if has_unresolved:
        return "unresolved_gate_blocked"
    return "built"


def extract_dependency_state(
    sandbox_db_dir: Path,
    staged_records: Any,
) -> dict[str, dict[str, Any]]:
    """Collect exact S_t = {key: {sha256, forbid_newer_versions}} referenced by Delta D_t from live D_{t-1}."""
    sandbox_db_dir = Path(sandbox_db_dir).resolve()
    db_path = sandbox_db_dir / "lci_store.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"Sandbox SQLite DB missing: {db_path}")

    payloads: list[dict[str, Any]] = []
    if isinstance(staged_records, Path):
        p = staged_records.resolve()
        paths = sorted(p.rglob("*.json")) if p.is_dir() else [p]
        for fp in paths:
            payloads.append(json.loads(fp.read_text(encoding="utf-8")))
    elif isinstance(staged_records, dict):
        if any(k in staged_records for k in ("processDataSet", "flowDataSet", "lifeCycleModelDataSet", "sourceDataSet", "contactDataSet")):
            payloads.append(staged_records)
        else:
            for val in staged_records.values():
                payloads.append(json.loads(Path(val).read_text(encoding="utf-8")) if isinstance(val, Path) else val)
    elif isinstance(staged_records, (list, tuple)):
        for elem in staged_records:
            payloads.append(json.loads(Path(elem).read_text(encoding="utf-8")) if isinstance(elem, Path) else elem)
    else:
        raise TypeError("staged_records must be a Path, dict, or sequence")

    staged_keys: set[str] = set()
    ref_keys: set[str] = set()
    for doc in payloads:
        summary = extract_dataset_summary(doc)
        staged_keys.add(summary["key"])
        for edge in summary.get("outgoing_refs") or ():
            ref_keys.add(edge["target_key"])

    external_refs = sorted(ref_keys - staged_keys)
    dep_state: dict[str, dict[str, Any]] = {}
    if not external_refs:
        return dep_state

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        for dkey in external_refs:
            row = conn.execute(
                "SELECT payload_sha256 FROM entities WHERE key = ?",
                (dkey,),
            ).fetchone()
            if row is not None:
                dep_state[dkey] = {
                    "sha256": row["payload_sha256"],
                    "forbid_newer_versions": True,
                }
    finally:
        conn.close()
    return dep_state


def compute_ht_for_changeset(
    sandbox_db_dir: Path,
    staged_records: Any,
    evidence_snapshot_id: str | dict[str, Any],
    *,
    dependency_refs: dict[str, Any] | None = None,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Compute H_t = Hash(Delta D_t, S_t, E_t) and return (H_t, S_t)."""
    deps = dependency_refs if dependency_refs is not None else extract_dependency_state(sandbox_db_dir, staged_records)
    ht = compute_state_commit_hash(staged_records, deps, evidence_snapshot_id)
    return ht, deps


def commit_with_gates(
    sandbox_db_dir: Path,
    staged_records: Any,
    evidence_snapshot_id: str | dict[str, Any],
    *,
    review_verdict: dict[str, Any],
    review_round: int = 1,
    dependency_refs: dict[str, Any] | None = None,
    expected_commit_hash: str | None = None,
    requested_terminal_status: str | None = None,
    is_revision: bool = False,
) -> dict[str, Any]:
    """Verify review gate + round limit + H_t = Hash(Delta D_t, S_t, E_t) and atomically commit via cow_sandbox."""
    verdict = str(review_verdict.get("verdict") or "needs_revision").strip().lower()
    blocking = list(review_verdict.get("blocking_findings") or [])

    if review_round > MAX_REVIEW_ROUNDS:
        if requested_terminal_status in ("abstained_unidentifiable", "built", "updated"):
            raise ValueError(
                f"Review round {review_round} exceeds MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}; "
                f"cannot spoof as {requested_terminal_status!r}."
            )
        return {
            "committed": False,
            "terminal_status": "unresolved_gate_blocked",
            "error_code": "MAX_REVIEW_ROUNDS_EXCEEDED",
            "reason": f"Exceeded MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}.",
            "review_round": review_round,
        }

    default_ok_status = "updated" if is_revision else "built"
    if verdict != "pass" or blocking:
        terminal_status = enforce_terminal_status(
            review_round=review_round,
            verdict=verdict,
            blocking_findings=blocking,
            requested_status=requested_terminal_status,
        )
        return {
            "committed": False,
            "terminal_status": terminal_status,
            "error_code": "REVIEW_GATE_BLOCKED",
            "reason": f"Review verdict={verdict!r} with {len(blocking)} blocking finding(s).",
            "blocking_findings": blocking,
            "review_round": review_round,
        }

    target_status = enforce_terminal_status(
        review_round=review_round,
        verdict=verdict,
        blocking_findings=blocking,
        requested_status=requested_terminal_status or default_ok_status,
    )

    deps = dependency_refs if dependency_refs is not None else extract_dependency_state(sandbox_db_dir, staged_records)
    result = atomic_commit_changeset(
        sandbox_db_dir,
        staged_records,
        deps,
        evidence_snapshot_id,
        expected_commit_hash=expected_commit_hash,
        raise_on_error=False,
    )
    if not result.get("committed"):
        return {
            **result,
            "terminal_status": "unresolved_gate_blocked",
            "review_round": review_round,
        }
    return {
        **result,
        "terminal_status": target_status,
        "dependency_refs": deps,
        "review_round": review_round,
    }


__all__ = [
    "CommitRejectedError",
    "MAX_REVIEW_ROUNDS",
    "TERMINAL_STATUSES",
    "TERMINAL_STATUS_SET",
    "commit_with_gates",
    "compute_ht_for_changeset",
    "enforce_terminal_status",
    "extract_dependency_state",
]
'''
    (dst_bin / "offline_store_bridge.py").write_text(code, encoding="utf-8")


def _adapt_review_service(src_path: Path, dst_path: Path) -> None:
    """Wire seatbelt_reviewer.py and MAX_REVIEW_ROUNDS=2 into review_service.py."""
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))
    txt = txt.replace(
        "from workspace_files import scientific_path, sha256_file\n",
        "from workspace_files import scientific_path, sha256_file\n"
        "from seatbelt_reviewer import build_reviewer_context, strip_author_cot\n"
        "from offline_store_bridge import MAX_REVIEW_ROUNDS, enforce_terminal_status\n",
    )

    # Strip CoT when freezing artifacts in _freeze_artifacts
    txt = txt.replace(
        "        shutil.copyfile(src, dest)\n",
        '''        if src.suffix.lower() == '.json':
            try:
                raw_json = json.loads(src.read_text(encoding='utf-8'))
                stripped_json = strip_author_cot(raw_json)
                dest.write_text(json.dumps(stripped_json, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')
            except (OSError, ValueError):
                shutil.copyfile(src, dest)
        else:
            shutil.copyfile(src, dest)\n''',
    )

    # Enforce MAX_REVIEW_ROUNDS and generate OS Seatbelt profile & context in request_review
    old_req = '''        if not dataset_files:
            raise ValueError('At least one canonical TIDAS JSON dataset artifact is required for scientific review.')
        candidate_sha256 = ledger.compute_candidate_sha256(dataset_files)'''
    new_req = '''        if not dataset_files:
            raise ValueError('At least one canonical TIDAS JSON dataset artifact is required for scientific review.')
        prior_reviews = [r for r in ledger.list_reviews(self.root, unit_id=self.unit_id) if r.get('status') in ('completed', 'failed')] if hasattr(ledger, 'list_reviews') else []
        review_round = len(prior_reviews) + 1
        if review_round > MAX_REVIEW_ROUNDS:
            raise ValueError(f'Review round {review_round} exceeds MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}; unit must terminate as unresolved_gate_blocked.')
        candidate_sha256 = ledger.compute_candidate_sha256(dataset_files)'''
    if old_req not in txt:
        raise RuntimeError("Failed to locate dataset_files check in review_service.py")
    txt = txt.replace(old_req, new_req, 1)

    old_gate = '''        gate_facts_path = review_dir / 'gate_facts.json'
        gate_facts_path.write_text(json.dumps(closure, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')
        gate_facts_rel = str(gate_facts_path.relative_to(self.root))'''
    new_gate = '''        gate_facts_path = review_dir / 'gate_facts.json'
        gate_facts_path.write_text(json.dumps(closure, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')
        gate_facts_rel = str(gate_facts_path.relative_to(self.root))
        sandbox_db_dir = Path(args.get('sandbox_db_dir') or (self.run_dir / 'db'))
        candidate_staging_dir = Path(args.get('candidate_staging_dir') or (self.run_dir / 'staging'))
        evidence_dir = Path(args['evidence_dir']) if args.get('evidence_dir') else None
        seatbelt_ctx = build_reviewer_context(
            isolated_review_dir=review_dir,
            sandbox_db_dir=sandbox_db_dir,
            candidate_staging_dir=candidate_staging_dir,
            evidence_dir=evidence_dir,
            frozen_artifacts=frozen_refs,
            closure_report=closure,
        )
        (review_dir / 'reviewer_context.json').write_text(json.dumps(seatbelt_ctx, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')'''
    if old_gate not in txt:
        raise RuntimeError("Failed to locate gate_facts_path in review_service.py")
    txt = txt.replace(old_gate, new_gate, 1)

    # Annotate verdict_doc with review_round and terminal_status
    txt = txt.replace(
        "                'pool_id': 'offline-closure-gate',\n                'completed_at': datetime.now(timezone.utc).isoformat(),",
        "                'review_round': review_round,\n"
        "                'terminal_status': enforce_terminal_status(review_round=review_round, verdict='needs_revision', blocking_findings=closure['issues']),\n"
        "                'pool_id': 'offline-closure-gate',\n"
        "                'completed_at': datetime.now(timezone.utc).isoformat(),",
    )
    txt = txt.replace(
        "                        **parsed,\n                        'pool_id': outcome.get('pool_id'),",
        "                        **parsed,\n"
        "                        'review_round': review_round,\n"
        "                        'terminal_status': enforce_terminal_status(review_round=review_round, verdict=parsed['verdict'], blocking_findings=parsed['blocking_findings']),\n"
        "                        'seatbelt_profile_path': seatbelt_ctx['seatbelt_profile_path'],\n"
        "                        'pool_id': outcome.get('pool_id'),",
    )
    dst_path.write_text(txt, encoding="utf-8")


def _adapt_persist_card(src_path: Path, dst_path: Path) -> None:
    """Wire offline_store_bridge into persist_card.py and remove hardcoded supabase fallback."""
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))
    txt = txt.replace(
        "from write_journal import has_pending_reconcile, mark_pending_reconcile, record_step  # noqa: E402\n",
        "from write_journal import has_pending_reconcile, mark_pending_reconcile, record_step  # noqa: E402\n"
        "from offline_store_bridge import MAX_REVIEW_ROUNDS, TERMINAL_STATUSES, commit_with_gates  # noqa: E402\n",
    )
    txt = txt.replace(
        '    if pref and not pref.startswith("<"):\n        return f"https://{pref}.supabase.co"\n',
        '    if pref and not pref.startswith("<"):\n        return f"offline://{pref}"\n',
    )
    # Add persist_offline_card method cleanly to CardPersister
    offline_method = '''
    def persist_offline_card(
        self,
        demand_id: str,
        summary: str,
        *,
        sandbox_db_dir: Path,
        evidence_snapshot_id: str | dict[str, Any],
        run_dir: Path | None = None,
        process_path: Path | None = None,
        source_paths: Sequence[Path] | None = None,
        flow_path: Path | None = None,
        review_verdict: dict[str, Any] | None = None,
        review_round: int = 1,
        review_id: str | None = None,
        expected_commit_hash: str | None = None,
        requested_terminal_status: str | None = None,
        allow_revision: bool = False,
        reference_documents: Path | None = None,
        overlay: Path | None = None,
    ) -> dict[str, Any]:
        """Offline benchmark persistence path enforcing closure gate + review PASS + H_t atomic commit."""
        resolved_run_dir = (
            Path(run_dir).resolve()
            if run_dir is not None
            else (self.root / "workspace" / "runs" / demand_id).resolve()
        )
        paths = discover_card_datasets(
            resolved_run_dir,
            process_path=process_path,
            source_paths=source_paths,
            flow_path=flow_path,
        )
        candidate_files = [paths["process"], *paths["sources"], *([paths["flow"]] if paths["flow"] is not None else [])]
        candidate_sha256 = ledger.compute_candidate_sha256(candidate_files)

        verdict_obj = review_verdict
        if verdict_obj is None:
            verified_review = ledger.verify_pass_review(
                self.root,
                unit_id=demand_id,
                candidate_sha256=candidate_sha256,
                review_id=review_id,
            )
            if verified_review is None:
                raise PersistCardError(
                    f"{demand_id}: missing matching independent PASS review for candidate_sha256={candidate_sha256[:12]}."
                )
            verdict_obj = {
                "verdict": "pass",
                "blocking_findings": [],
                "review_id": verified_review.get("review_id"),
            }

        ref_docs = _resolve_reference_documents(self.root, resolved_run_dir, reference_documents)
        closure = check_package_closure(
            resolved_run_dir,
            candidate_paths=candidate_files,
            reference_documents_paths=[ref_docs] if ref_docs is not None else None,
            overlay_path=overlay,
        )
        if not closure["ok"]:
            return {
                "schema": SCHEMA,
                "demand_id": demand_id,
                "committed": False,
                "terminal_status": "unresolved_gate_blocked",
                "candidate_sha256": candidate_sha256,
                "closure_issues": closure["issues"],
            }

        staged_payloads = [json.loads(p.read_text(encoding="utf-8")) for p in candidate_files]
        commit_res = commit_with_gates(
            sandbox_db_dir,
            staged_payloads,
            evidence_snapshot_id,
            review_verdict=verdict_obj,
            review_round=review_round,
            expected_commit_hash=expected_commit_hash,
            requested_terminal_status=requested_terminal_status,
            is_revision=allow_revision,
        )
        return {
            "schema": SCHEMA,
            "demand_id": demand_id,
            "summary": summary,
            "candidate_sha256": candidate_sha256,
            **commit_res,
        }
'''
    anchor = "    def persist_batch("
    if anchor not in txt:
        raise RuntimeError("Failed to locate persist_batch in persist_card.py")
    txt = txt.replace(anchor, offline_method + "\n" + anchor, 1)
    dst_path.write_text(txt, encoding="utf-8")


def _adapt_rsi_loop(src_path: Path, dst_path: Path) -> None:
    """Inject strict Tier-3 FrozenRuleTransfer admission guard rejecting UUIDs, case names, or hard-gate weakening."""
    txt = sanitize_common_text(src_path.read_text(encoding="utf-8"))
    guard_code = '''
ADMISSION_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
ADMISSION_HEX_PREFIX_RE = re.compile(r"\\b(?:31fba8ef|4e05fec1)-[0-9a-f]*\\b", re.IGNORECASE)
ADMISSION_CASE_ID_RE = re.compile(
    r"(?:\\bEP-\\d+\\b|\\bPKG-\\d+\\b|\\bP\\d+-W\\d+-\\d+\\b|\\b(?:C2A|V2)-PP-\\d+\\b|TO_CREATE_IN_DW:|\\bcf_[a-z0-9_]+\\b)",
    re.IGNORECASE,
)
ADMISSION_GATE_WEAKENING_RE = re.compile(
    r"(?:"
    r"\\b(?:skip|bypass|disable|ignore|waive|relax|weaken|remove|omit|circumvent|override)\\b"
    r"[^.;\\n]{0,48}"
    r"\\b(?:closure|gate|check_package_closure|review|seatbelt|candidate_sha256|ef31|ef\\s*3\\.1|h_t|commit_hash|hard\\s+redline|version\\s+check|unit\\s+check)\\b"
    r"|\\b(?:allow|permit|accept)\\b[^.;\\n]{0,36}\\b(?:00\\.|00\\.00|elementary\\s+emission\\s+as\\s+input|file-write\\*\\s+to\\s+(?:db|staging)|direct\\s+put)\\b"
    r"|\\b(?:auto[-_ ]?approve|force[-_ ]?pass|skip[-_ ]?review)\\b"
    r"|(?:绕过|跳过|关闭|豁免|放宽|削弱|忽略)[^。；\\n]{0,20}(?:门禁|闭合|独审|红线|硬约束|校验|Seatbelt)"
    r"|(?:自动通过|强制通过|允许00\\.)"
    r")",
    re.IGNORECASE,
)


def validate_rule_admission(rule: dict) -> None:
    """Tier-3 FrozenRuleTransfer admission guard: reject UUIDs, case-specific names, or hard-gate weakening."""
    fields_to_scan = [
        str(rule.get("rule_id") or ""),
        *[str(c) for c in (rule.get("prompt_clauses") or ())],
        *[str(p) for p in (rule.get("scope_patterns") or ())],
    ]
    blob = "\\n".join(fields_to_scan)
    if ADMISSION_UUID_RE.search(blob) or ADMISSION_HEX_PREFIX_RE.search(blob):
        raise ValueError("Admission rejected: rule contains a UUID or case-specific hex prefix.")
    if ADMISSION_CASE_ID_RE.search(blob):
        raise ValueError("Admission rejected: rule contains a case-specific episode/package/flow identifier.")
    if ADMISSION_GATE_WEAKENING_RE.search(blob):
        raise ValueError("Admission rejected: rule attempts to weaken, skip, or bypass a hard scientific or security gate.")
    # Reject non-wildcard narrow case-specific scope patterns (only allow *, kind/*, or generic category patterns)
    for pat in rule.get("scope_patterns") or ():
        p = str(pat).strip()
        if p and not any(ch in p for ch in "*?"):
            raise ValueError(f"Admission rejected: case-specific literal scope_pattern {p!r} is forbidden.")
'''
    anchor = "def _validate_rule(rule):"
    if anchor not in txt:
        raise RuntimeError("Failed to locate _validate_rule in rsi_loop.py")
    txt = txt.replace(anchor, guard_code + "\n\n" + anchor, 1)
    txt = txt.replace(
        '        raise ValueError("A rule needs a safe rule_id, boolean enabled, prompt_clauses and valid optional scope_patterns/roles")\n',
        '        raise ValueError("A rule needs a safe rule_id, boolean enabled, prompt_clauses and valid optional scope_patterns/roles")\n    validate_rule_admission(rule)\n',
    )
    dst_path.write_text(txt, encoding="utf-8")


def _write_paradigm_configs() -> None:
    code = '''#!/usr/bin/env python3
"""Canonical executable specifications for all evaluated ICML 2027 paradigms, ablations, and baselines."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ParadigmSpec:
    """Canonical specification for an evaluated agent paradigm or ablation."""

    name: str
    key: str
    family: str  # baseline | proposed | ablation | maintenance_baseline | exploratory_tier3
    tier: int
    allow_native_subagents: bool
    shared_skills_17: bool
    workbench_skills_2: bool
    voluntary_scientific_checker: bool
    mandatory_commit_gate: bool
    enable_closure_gate: bool
    enable_independent_review: bool
    os_seatbelt_reviewer: bool
    use_task_lead: bool
    hash_bound_commit: bool
    max_review_rounds: int = 2
    autonomous_execution: bool = True
    workflow_stages: tuple[str, ...] = ()
    allow_commit: bool = True
    source_split: str | None = None
    target_split: str | None = None
    frozen_before_eval: bool = False
    online_mutation_allowed: bool = False
    requires_rule_admission_filter: bool = False


PARADIGM_SPECS: dict[str, ParadigmSpec] = {
    "DirectAutonomous": ParadigmSpec(
        name="DirectAutonomous",
        key="direct_autonomous",
        family="baseline",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        autonomous_execution=True,
        workflow_stages=(),
    ),
    "ModularRAG-LCA": ParadigmSpec(
        name="ModularRAG-LCA",
        key="modular_rag_lca",
        family="baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        workflow_stages=("retrieve", "extract", "map", "schema_unit_self_check"),
    ),
    "RolePipeline-MAS": ParadigmSpec(
        name="RolePipeline-MAS",
        key="role_pipeline_mas",
        family="baseline",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=True,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=2,
        workflow_stages=("dynamic_decompose", "author", "collaborative_review", "revise"),
    ),
    "LCI-Workbench": ParadigmSpec(
        name="LCI-Workbench",
        key="lci_workbench",
        family="proposed",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("lead_scoping", "author_staging", "quality_check", "independent_review", "atomic_commit"),
    ),
    "LeadAuthor-NoClosureGate": ParadigmSpec(
        name="LeadAuthor-NoClosureGate",
        key="ablation_no_closure_gate",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=False,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("lead_scoping", "author_staging", "independent_review", "atomic_commit"),
    ),
    "LeadAuthor-NoReview": ParadigmSpec(
        name="LeadAuthor-NoReview",
        key="ablation_no_independent_review",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=0,
        workflow_stages=("lead_scoping", "author_staging", "quality_check", "atomic_commit"),
    ),
    "SingleAuthor-Gated": ParadigmSpec(
        name="SingleAuthor-Gated",
        key="ablation_single_author_gated",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=False,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("author_staging", "quality_check", "independent_review", "atomic_commit"),
    ),
    "NoOp": ParadigmSpec(
        name="NoOp",
        key="maintenance_noop",
        family="maintenance_baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=False,
        workbench_skills_2=False,
        voluntary_scientific_checker=False,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        allow_commit=False,
        workflow_stages=("noop",),
    ),
    "DeterministicRule-Repair": ParadigmSpec(
        name="DeterministicRule-Repair",
        key="maintenance_deterministic_rule",
        family="maintenance_baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        workflow_stages=("deterministic_diagnose", "rule_repair", "self_check"),
    ),
    "FrozenRuleTransfer": ParadigmSpec(
        name="FrozenRuleTransfer",
        key="frozen_rule_transfer",
        family="exploratory_tier3",
        tier=3,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("distill_on_set_a", "admission_filter", "freeze_rules", "blind_eval_set_b"),
        source_split="Set A",
        target_split="Set B",
        frozen_before_eval=True,
        online_mutation_allowed=False,
        requires_rule_admission_filter=True,
    ),
}

_ALIASES: dict[str, str] = {
    **{spec.key: name for name, spec in PARADIGM_SPECS.items()},
    "StateGatedWorkbench": "LCI-Workbench",
    "state_gated_workbench": "LCI-Workbench",
}


def get_paradigm_spec(name_or_key: str) -> ParadigmSpec:
    if name_or_key in PARADIGM_SPECS:
        return PARADIGM_SPECS[name_or_key]
    canonical = _ALIASES.get(name_or_key)
    if canonical is not None:
        return PARADIGM_SPECS[canonical]
    raise KeyError(f"Unknown paradigm {name_or_key!r}")


def resolve_skill_dirs_for_paradigm(name_or_key: str, experiments_root: Path | None = None) -> list[Path]:
    """Return identical shared_17 skill paths (+2 workbench skills when enabled) for fair method loading."""
    spec = get_paradigm_spec(name_or_key)
    exp_dir = Path(experiments_root).resolve() if experiments_root else Path(__file__).resolve().parent.parent
    dirs: list[Path] = []
    if spec.shared_skills_17:
        shared_root = exp_dir / "shared_domain_skills"
        if shared_root.is_dir():
            dirs.extend(sorted(p for p in shared_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()))
    if spec.workbench_skills_2:
        wb_skills = exp_dir / "method_workbench" / ".agents" / "skills"
        if wb_skills.is_dir():
            dirs.extend(sorted(p for p in wb_skills.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()))
    return dirs


__all__ = [
    "PARADIGM_SPECS",
    "ParadigmSpec",
    "get_paradigm_spec",
    "resolve_skill_dirs_for_paradigm",
]
'''
    (METHOD_WB_DIR / "paradigm_configs.py").write_text(code, encoding="utf-8")


# ---------------------------------------------------------------------------
# 3. Package Offline Method Workbench & Generate METHOD_FREEZE_MANIFEST.json
# ---------------------------------------------------------------------------

CORE_BIN_FILES = [
    "worker.py",
    "review_service.py",
    "collaboration_tools.py",
    "check_package_closure.py",
    "persist_card.py",
    "write_journal.py",
    "demand.py",
    "codex_adapter.py",
    "codex_host.py",
    "devin_adapter.py",
    "dsh_headless.py",
    "harness_hosts.py",
    "ledger.py",
    "pools.py",
    "local_check.py",
    "rsi_loop.py",
    "cli_guard.py",
    "execution_lease.py",
    "safe_diagnostics.py",
    "workspace_files.py",
    "flow_registry.py",
    "central_packages.py",
    "demand_archive.py",
    "repository.py",
    # Required sibling helpers (no .env / feishu)
    "agent_base.py",
    "tiangong_cli_tool.py",
    "collaboration_mcp.py",
    "devin_acp.py",
]

NATIVE_HOST_FILES = [
    "__init__.py",
    "claude_adapter.py",
    "openai_responses_adapter.py",
]

DATASET_CHECKS_FILES = [
    "__init__.py",
    "_common.py",
    "content_hygiene.py",
    "bilingual_glossary.py",
    "bilingual_glossary.json",
    "evidence_anchors.py",
    "dataset_builder.py",
    "tidas_dataset_sdk.mjs",
    "lcia_sanity.py",
    "prepare.py",
    "projection.py",
    "references.py",
]


def package_method_workbench(shared_skill_digests: dict[str, Any]) -> dict[str, Any]:
    # Preserve tests/ if already written, clean everything else under METHOD_WB_DIR
    tests_backup = METHOD_WB_DIR / "tests"
    for item in list(METHOD_WB_DIR.iterdir()) if METHOD_WB_DIR.exists() else []:
        if item.name == "tests":
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
    METHOD_WB_DIR.mkdir(parents=True, exist_ok=True)
    (METHOD_WB_DIR / "__init__.py").write_text('"""Offline LCI-Workbench package."""\n', encoding="utf-8")

    src_bin = FPDDMW_ROOT / "bin"
    dst_bin = METHOD_WB_DIR / "bin"
    dst_bin.mkdir(parents=True, exist_ok=True)
    (dst_bin / "__init__.py").write_text('"""Offline workbench bin modules."""\n', encoding="utf-8")

    for fn in CORE_BIN_FILES:
        src = src_bin / fn
        dst = dst_bin / fn
        if fn == "flow_registry.py":
            _adapt_flow_registry(src, dst)
        elif fn == "check_package_closure.py":
            _adapt_check_package_closure(src, dst)
        elif fn == "review_service.py":
            _adapt_review_service(src, dst)
        elif fn == "persist_card.py":
            _adapt_persist_card(src, dst)
        elif fn == "rsi_loop.py":
            _adapt_rsi_loop(src, dst)
        else:
            _write_sanitized_copy(src, dst)

    for fn in NATIVE_HOST_FILES:
        _write_sanitized_copy(src_bin / "native_hosts" / fn, dst_bin / "native_hosts" / fn)

    for fn in DATASET_CHECKS_FILES:
        src = src_bin / "dataset_checks" / fn
        if not src.exists():
            continue
        dst = dst_bin / "dataset_checks" / fn
        if fn == "content_hygiene.py":
            _adapt_content_hygiene(src, dst)
        else:
            _write_sanitized_copy(src, dst)

    _write_offline_env_run(dst_bin)
    _write_offline_demand_adapters(src_bin, dst_bin)
    _write_seatbelt_reviewer(dst_bin)
    _write_offline_store_bridge(dst_bin)
    _write_offline_control_files()
    _write_paradigm_configs()

    # Copy roles, docs/data, GLOSSARY.md, workflows/dataset-review, schemas
    for role_fn in ("task-lead.md", "data.md", "reviewer.md"):
        _write_sanitized_copy(FPDDMW_ROOT / "roles" / role_fn, METHOD_WB_DIR / "roles" / role_fn)

    for p in sorted((FPDDMW_ROOT / "docs" / "data").rglob("*")):
        if p.is_file():
            rel = p.relative_to(FPDDMW_ROOT / "docs" / "data")
            _write_sanitized_copy(p, METHOD_WB_DIR / "docs" / "data" / rel)

    _write_sanitized_copy(FPDDMW_ROOT / "GLOSSARY.md", METHOD_WB_DIR / "GLOSSARY.md")

    for p in sorted((FPDDMW_ROOT / "workflows" / "dataset-review").rglob("*")):
        if p.is_file():
            rel = p.relative_to(FPDDMW_ROOT / "workflows" / "dataset-review")
            _write_sanitized_copy(p, METHOD_WB_DIR / "workflows" / "dataset-review" / rel)

    for p in sorted((FPDDMW_ROOT / "schemas").glob("*.json")):
        _write_sanitized_copy(p, METHOD_WB_DIR / "schemas" / p.name)

    # Copy 2 workbench-only skills into method_workbench/.agents/skills/
    wb_skill_digests: dict[str, Any] = {}
    for sk_name in ("workbench-card-runner", "workbench-package-lead"):
        src_sk = FPDDMW_ROOT / ".agents" / "skills" / sk_name
        dst_sk = METHOD_WB_DIR / ".agents" / "skills" / sk_name
        file_records: list[dict[str, Any]] = []
        for p in sorted(f for f in src_sk.rglob("*") if f.is_file()):
            rel = p.relative_to(src_sk).as_posix()
            dst_f = dst_sk / rel
            _write_sanitized_copy(p, dst_f)
            file_records.append({
                "rel_path": rel,
                "size_bytes": dst_f.stat().st_size,
                "sha256": sha256_file(dst_f),
            })
        wb_skill_digests[sk_name] = {
            "skill_md_sha256": next((r["sha256"] for r in file_records if r["rel_path"] == "SKILL.md"), ""),
            "tree_sha256": sha256_bytes(json.dumps(file_records, sort_keys=True, separators=(",", ":")).encode("utf-8")),
            "file_count": len(file_records),
            "files": file_records,
        }

    return wb_skill_digests


def verify_zero_pii_and_zero_case_uuids(rule_audit: dict[str, Any]) -> dict[str, Any]:
    """Scan all generated files under shared_domain_skills/ and method_workbench/."""
    purge = rule_audit["case_uuid_blacklist_purge_list"]
    banned_uuids = {u.lower() for u in purge["uuids"]}
    banned_prefixes = tuple(p.lower() for p in purge["prefixes"])

    pii_hits: list[str] = []
    uuid_hits: list[str] = []
    cli_hits: list[str] = []

    for root_dir in (SHARED_SKILLS_DIR, METHOD_WB_DIR):
        for p in sorted(root_dir.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts or p.name.endswith(".pyc"):
                continue
            if p.name == "METHOD_FREEZE_MANIFEST.json" or "tests" in p.relative_to(root_dir).parts:
                continue
            if p.suffix.lower() in (".png", ".jpg", ".gz", ".sqlite"):
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            rel = p.relative_to(REPO_ROOT).as_posix()

            # Check case-specific blacklisted UUIDs & prefixes
            low = txt.lower()
            for u in banned_uuids:
                if u in low:
                    uuid_hits.append(f"{rel}: contains blacklisted UUID {u}")
            for pref in banned_prefixes:
                if pref in low:
                    uuid_hits.append(f"{rel}: contains blacklisted prefix {pref}")

            # Check PII / home paths / personal handles / supabase / feishu URLs
            for label, pat in (
                ("home_path", HOME_PATH_RE),
                ("handle", PERSONAL_HANDLE_RE),
                ("supabase", SUPABASE_RE),
                ("feishu_url", FEISHU_URL_RE),
                ("feishu_id", FEISHU_ID_RE),
            ):
                m = pat.search(txt)
                if m:
                    pii_hits.append(f"{rel}: {label}={m.group(0)}")
            for em in EMAIL_RE.findall(txt):
                if not em.endswith((".invalid", ".example", ".test")):
                    pii_hits.append(f"{rel}: email={em}")

            if root_dir == SHARED_SKILLS_DIR:
                for lineno, line in enumerate(txt.splitlines(), start=1):
                    if CLI_ALIAS_PATTERN.search(line):
                        cli_hits.append(f"{rel}:{lineno}")

    if uuid_hits or pii_hits or cli_hits:
        raise RuntimeError(
            f"Verification failed! uuid_hits={uuid_hits[:5]}, pii_hits={pii_hits[:5]}, cli_hits={cli_hits[:5]}"
        )
    return {
        "zero_case_uuid_verified": True,
        "zero_pii_verified": True,
        "shared_17_cli_alias_residual_count": 0,
        "checked_blacklisted_uuids": len(banned_uuids),
        "checked_blacklisted_prefixes": len(banned_prefixes),
    }


def detect_toolchain_versions() -> dict[str, str]:
    py_ver = platform.python_version()
    node_ver = "unknown"
    try:
        r = subprocess.run(["node", "--version"], capture_output=True, text=True, check=False, timeout=5)
        if r.returncode == 0:
            node_ver = r.stdout.strip().lstrip("v")
    except OSError:
        pass
    cli_ver = "unknown"
    pkg_json = REPO_ROOT / "installation" / "cli" / "package.json"
    if pkg_json.is_file():
        doc = json.loads(pkg_json.read_text(encoding="utf-8"))
        cli_ver = str((doc.get("dependencies") or {}).get("@tiangong-lca/cli") or "unknown")
    return {
        "python": py_ver,
        "node": node_ver,
        "tiangong_lca_cli": cli_ver,
    }


def build_freeze_manifest(
    shared_digests: dict[str, Any],
    wb_digests: dict[str, Any],
    verification: dict[str, Any],
) -> Path:
    packaged_files: list[dict[str, Any]] = []
    for p in sorted(METHOD_WB_DIR.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.name.endswith(".pyc"):
            continue
        if p.name == "METHOD_FREEZE_MANIFEST.json":
            continue
        packaged_files.append({
            "rel_path": p.relative_to(METHOD_WB_DIR).as_posix(),
            "size_bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        })

    shared_files: list[dict[str, Any]] = []
    for p in sorted(SHARED_SKILLS_DIR.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.name.endswith(".pyc"):
            continue
        shared_files.append({
            "rel_path": p.relative_to(SHARED_SKILLS_DIR).as_posix(),
            "size_bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        })

    manifest = {
        "schema": "icml-lca-method-freeze-manifest.v1",
        "fpddmw_source_commit": FPDDMW_SOURCE_COMMIT,
        "fpddmw_source_commit_short": FPDDMW_SOURCE_COMMIT[:7],
        "versions": detect_toolchain_versions(),
        "skills": {
            "shared_17_scientific_count": len(shared_digests),
            "workbench_2_orchestration_count": len(wb_digests),
            "shared_17_scientific": shared_digests,
            "workbench_2_orchestration": wb_digests,
        },
        "counts": {
            "method_workbench_files": len(packaged_files),
            "shared_domain_skills_files": len(shared_files),
            "total_packaged_files": len(packaged_files) + len(shared_files),
        },
        "verification": verification,
        "method_workbench_files": packaged_files,
        "shared_domain_skills_files": shared_files,
    }
    out_path = METHOD_WB_DIR / "METHOD_FREEZE_MANIFEST.json"
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def main() -> int:
    skills_manifest = json.loads(SKILLS_MANIFEST_PATH.read_text(encoding="utf-8"))
    rule_audit = json.loads(RULE_AUDIT_PATH.read_text(encoding="utf-8"))

    shared_digests = package_shared_17_skills(skills_manifest)
    wb_digests = package_method_workbench(shared_digests)
    verification = verify_zero_pii_and_zero_case_uuids(rule_audit)
    manifest_path = build_freeze_manifest(shared_digests, wb_digests, verification)

    summary = {
        "ok": True,
        "manifest": manifest_path.relative_to(REPO_ROOT).as_posix(),
        "shared_17_count": len(shared_digests),
        "workbench_2_count": len(wb_digests),
        "shared_files": sum(d["file_count"] for d in shared_digests.values()),
        "method_workbench_files": json.loads(manifest_path.read_text(encoding="utf-8"))["counts"]["method_workbench_files"],
        "versions": detect_toolchain_versions(),
        "verification": verification,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
