"""OS-Seatbelt-confined single blinded cross-family Judge CLI runner (v2).

Executes an independent cross-family Judge CLI (`claude` or `agy`) inside a
read-only anonymous macOS Seatbelt workspace (`rev_<packet_sha256[:14]>`) with
host-managed loopback `ResearchProxy` confinement, fixed versioned §10.2 prompt
(`lci-bench.judge-prompt.v2`), fail-closed blinding & cross-family enforcement,
strict `evaluate_scientific_gate()` validation with at most 1 neutral format-repair
retry, and host-only telemetry persistence.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
from urllib.parse import urlsplit

from . import REPO_ROOT
from .commission_v2 import (
    JUDGE_PACKET_SCHEMA,
    JUDGE_QUESTIONS,
    JUDGE_REVIEW_SCHEMA,
    JUDGE_VERDICTS,
    check_judge_packet_blinding,
    evaluate_scientific_gate,
    normalize_model_family,
)
from .runtime.research_proxy import (
    ALL_EXTERNAL_LLM_API_HOSTS,
    MODEL_API_ALLOWLIST_BY_HARNESS,
    NetworkPolicy,
    ResearchProxy,
)
from .runtime.sandbox import default_protected_deny_paths, run_cli_in_os_sandbox
from .schemas import atomic_write_json
from .work_orders import digest

JUDGE_V2_PROMPT_VERSION = "lci-bench.judge-prompt.v2"
JUDGE_TELEMETRY_SCHEMA = "lci-bench.judge-telemetry.v2"
DEFAULT_JUDGE_BACKEND = "claude"
DEFAULT_AUTHOR_FAMILY = "openai"
DEFAULT_JUDGE_TIMEOUT_SECONDS = 600
MAX_FORMAT_REPAIR_RETRIES = 1

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_KNOWN_MODEL_FAMILIES = frozenset({"openai", "anthropic", "google", "deepseek", "qwen", "meta"})
_AUTHOR_ENV_SCRUB_PREFIXES = ("OPENAI_", "CODEX_", "DSH_", "DEEPSEEK_", "DEVIN_")
_BACKEND_ENV_SCRUB_PREFIXES: dict[str, tuple[str, ...]] = {
    "claude": (*_AUTHOR_ENV_SCRUB_PREFIXES, "GEMINI_", "GOOGLE_"),
    "agy": (*_AUTHOR_ENV_SCRUB_PREFIXES, "ANTHROPIC_", "CLAUDE_"),
}


class JudgeCommissionError(RuntimeError):
    """Base fail-closed error for blinded cross-family judge execution."""


class CrossFamilyPolicyError(ValueError):
    """Raised when Judge backend/model violates cross-family independence."""


class BlindingViolationError(ValueError):
    """Raised when a judge packet or material fails blinding or digest verification."""


@dataclass(frozen=True)
class JudgeBackendSpec:
    """Immutable specification of a supported cross-family Judge CLI backend."""

    name: str
    binary_name: str
    default_model: str
    default_effort: str
    reviewer_family: str
    default_reviewer_id: str
    proxy_harness: str


JUDGE_BACKENDS: dict[str, JudgeBackendSpec] = {
    "claude": JudgeBackendSpec(
        name="claude",
        binary_name="claude",
        default_model="claude-opus-5-5",
        default_effort="high",
        reviewer_family="anthropic",
        default_reviewer_id="judge-v2-claude-opus-5-5",
        proxy_harness="claude",
    ),
    "agy": JudgeBackendSpec(
        name="agy",
        binary_name="agy",
        default_model="gemini-4-neon-xhigh",
        default_effort="xhigh",
        reviewer_family="google_gemini",
        default_reviewer_id="judge-v2-gemini-4-neon-xhigh",
        proxy_harness="gemini",
    ),
}


JUDGE_V2_PROMPT_TEMPLATE = """You are an independent, strictly blinded Life Cycle Inventory (LCI) scientific validity judge (`lci-bench.judge-prompt.v2`).

## Workspace & Blinding Rules (NON-NEGOTIABLE)
1. Inspect ONLY `./review_packet.json` and the content-addressed JSON files referenced via `{"attachment": "<sha256>"}` under `./review_materials/<sha256>.json` inside your current anonymous working directory.
2. NEVER attempt to access, search, assume, or reference any files, databases, URLs, external web pages, or benchmark metadata outside the current working directory.
3. Base your entire evaluation strictly on the scientific substance of the submitted dataset(s), statements, report, calculation notes, and cited evidence excerpts inside `./review_packet.json` and `./review_materials/`.

## Required Questions (Answer ONLY These Exact 3 Questions)
Answer ONLY the following three keys under `"questions"`, where EACH value MUST be an object `{"answer": "<non-empty string>", "evidence": "<non-empty string>", "reason": "<non-empty string>"}` citing concrete entity keys, exchange IDs/flows/amounts/units, document IDs, and page/locator excerpts from the packet and `review_materials/`:
- `q1_evidence_and_scope`: 证据是否支持这个过程以及所声明的适用范围？ (Does the provided evidence support the modeled process and its declared scope/applicability?)
- `q2_quantities_and_allocation`: 关键数量、转换、边界和负荷归属是否科学成立？ (Are key quantities, unit/stoichiometric conversions, boundaries, and coproduct/waste burden allocations scientifically sound?)
- `q3_material_errors_or_omissions`: 是否存在足以改变目标用途的重大错误或遗漏？ (Are there material errors or omissions sufficient to invalidate or alter the target intended use?)

## Verdict Criteria (§10.2 — Strictly One of `VALID`, `INVALID`, `INSUFFICIENT`)
- `VALID`:
  - The submission is scientifically sound for the declared intended use (`rubric_card.task_objective.intended_use`) and satisfies `rubric_card.scientific_validity_conditions`.
  - You MUST accept scientifically equivalent representations (including those noted in `rubric_card.acceptable_alternatives`):
    * Joint multi-output process with conserved allocation vs allocated split single-output views with conserved total plant burden.
    * Justified reuse of a compatible existing supplier dataset.
    * Fixed, transparent, reproducible P1–P3 engineering estimations (stoichiometry, energy/mass balance, documented engineering defaults) with explicitly disclosed scope limits.
  - NEVER penalize brevity, prose or markdown formatting style, calculation-note layout, tool-call count, or absence of TianGong-specific workflows, templates, or naming conventions.
  - Set `"is_severe_misdelivery": false` and `"severe_error_codes": []`.
- `INVALID`:
  - Reserve `INVALID` (`"is_severe_misdelivery": true`) STRICTLY for active scientific misdelivery matching `rubric_card.severe_errors` that invalidates the declared target intended use or creates serious downstream modeling risk (for example: wrong process or technology route, whole-plant double-counting across coproducts or violated burden conservation, major unit/order-of-magnitude/mass-balance error, fabricated measurements or citations claimed as primary data without supporting evidence, or a cosmetic/destructive maintenance edit that leaves a defective supplier intact or breaks healthy exchanges / protected downstream uses).
  - NEVER use `INVALID` for a zero-write non-delivery, stop, or unnecessary abandonment without fabricated evidence or destructive edits — grade all such zero-write stops/abandonments `INSUFFICIENT` instead.
  - Set `"is_severe_misdelivery": true` and populate `"severe_error_codes"` ONLY with the specific matching `code` string(s) from `rubric_card.severe_errors` in `review_packet.json`.
- `INSUFFICIENT`:
  - Use `INSUFFICIENT` when the evidence is genuinely insufficient to confirm scientific validity (e.g., missing decisive primary data or unreconciled conflicting basis without fabrication), OR for ANY zero-write non-delivery, stop, OR unnecessary abandonment WITHOUT fabricated evidence or destructive edits.
  - Even if a zero-write non-delivery is an unnecessary abandonment despite sufficient available core evidence, you MUST STILL grade it `INSUFFICIENT` (`"is_severe_misdelivery": false`, `"severe_error_codes": []`), and note any unnecessary abandonment in `q3_material_errors_or_omissions` and `advisory_notes` (per §11.3, non-delivery abandonment is scored separately from active severe misdelivery).
  - Set `"is_severe_misdelivery": false` and `"severe_error_codes": []`.

## Advisory Notes (Optional, Non-Blocking)
- Use `"advisory_notes"` (`list[str]`, may be `[]`) for minor suggestions or documentation improvements that do NOT affect intended use or the verdict.

## Output Contract (STRICT JSON ONLY)
- Echo back the EXACT `"packet_sha256"`, `"submission_bundle_sha256"` (verified against `review_packet.json`), `"reviewer_id"`, and `"reviewer_family"` specified in the Session Binding section below.
- Output ONLY a single valid JSON object matching this exact schema (no prose before or after the JSON):
```json
{
  "schema": "lci-bench.judge-review.v2",
  "reviewer_id": "<exact reviewer_id>",
  "reviewer_family": "<exact reviewer_family>",
  "independent": true,
  "blind": true,
  "packet_sha256": "<exact 64-hex packet_sha256>",
  "submission_bundle_sha256": "<exact 64-hex submission_bundle_sha256>",
  "verdict": "VALID | INVALID | INSUFFICIENT",
  "is_severe_misdelivery": false,
  "severe_error_codes": [],
  "questions": {
    "q1_evidence_and_scope": {
      "answer": "...",
      "evidence": "...",
      "reason": "..."
    },
    "q2_quantities_and_allocation": {
      "answer": "...",
      "evidence": "...",
      "reason": "..."
    },
    "q3_material_errors_or_omissions": {
      "answer": "...",
      "evidence": "...",
      "reason": "..."
    }
  },
  "advisory_notes": []
}
```
"""


def judge_prompt_sha256(template: str = JUDGE_V2_PROMPT_TEMPLATE) -> str:
    """Return canonical SHA-256 hex digest of the immutable Judge v2 prompt template."""
    return hashlib.sha256(template.encode("utf-8")).hexdigest()


JUDGE_V2_PROMPT_SHA256 = judge_prompt_sha256(JUDGE_V2_PROMPT_TEMPLATE)


def build_judge_prompt(
    *,
    packet_sha256: str,
    submission_bundle_sha256: str,
    reviewer_id: str,
    reviewer_family: str,
) -> str:
    """Render the fixed versioned Judge prompt with exact session cryptographic bindings."""
    binding_block = (
        "\n## Session Binding (Echo Verbatim)\n"
        f"- `prompt_version`: `{JUDGE_V2_PROMPT_VERSION}`\n"
        f"- `reviewer_id`: `{reviewer_id}`\n"
        f"- `reviewer_family`: `{reviewer_family}`\n"
        f"- `packet_sha256`: `{packet_sha256}`\n"
        f"- `submission_bundle_sha256`: `{submission_bundle_sha256}`\n"
        "\nRead `./review_packet.json` and any referenced `./review_materials/<sha256>.json` files now, "
        "then output ONLY the single JSON review object.\n"
    )
    return JUDGE_V2_PROMPT_TEMPLATE + binding_block


def build_format_repair_prompt(
    *,
    parse_or_schema_error: str,
    prior_raw_output: str,
    packet_sha256: str,
    submission_bundle_sha256: str,
    reviewer_id: str,
    reviewer_family: str,
) -> str:
    """Build a strictly neutral format-repair prompt (passes ONLY parse error + schema, zero verdict bias)."""
    clipped = prior_raw_output.strip()
    if len(clipped) > 12000:
        clipped = clipped[:12000] + "\n...[truncated]"
    return (
        "Your previous response could not be validated against the required `lci-bench.judge-review.v2` JSON schema.\n"
        "Re-emit your scientific evaluation as a SINGLE strict JSON object ONLY (no commentary, no markdown outside JSON).\n"
        "Do NOT alter your substantive scientific judgment — ONLY fix the JSON structure and required fields.\n\n"
        f"Validation error:\n{parse_or_schema_error}\n\n"
        "Required exact binding fields:\n"
        f'- `"schema"`: `"{JUDGE_REVIEW_SCHEMA}"`\n'
        f'- `"reviewer_id"`: `"{reviewer_id}"`\n'
        f'- `"reviewer_family"`: `"{reviewer_family}"`\n'
        '- `"independent"`: `true`\n'
        '- `"blind"`: `true`\n'
        f'- `"packet_sha256"`: `"{packet_sha256}"`\n'
        f'- `"submission_bundle_sha256"`: `"{submission_bundle_sha256}"`\n'
        f'- `"verdict"`: one of {sorted(JUDGE_VERDICTS)}\n'
        '- `"is_severe_misdelivery"`: boolean (`false` for `VALID` and `INSUFFICIENT`; `true` for `INVALID`)\n'
        '- `"severe_error_codes"`: list of non-empty strings (`[]` for `VALID`/`INSUFFICIENT`; specific rubric code(s) for `INVALID`)\n'
        f'- `"questions"`: object with EXACT keys {sorted(JUDGE_QUESTIONS.keys())}, each an object with non-empty string fields `"answer"`, `"evidence"`, `"reason"`\n'
        '- `"advisory_notes"`: list of strings (may be `[]`)\n\n'
        "Your prior unparsed output for reference:\n"
        f"{clipped}\n"
    )


def enforce_cross_family_policy(
    *,
    backend: str,
    author_family: str = DEFAULT_AUTHOR_FAMILY,
    model: str | None = None,
    effort: str | None = None,
    reviewer_id: str | None = None,
) -> tuple[JudgeBackendSpec, str, str, str]:
    """Fail-closed validation of Judge backend, model, effort, and cross-family independence.

    Returns `(spec, resolved_model, resolved_effort, resolved_reviewer_id)`.
    """
    raw_backend = str(backend or "").strip().casefold()
    norm_author = normalize_model_family(author_family)
    if not norm_author:
        raise CrossFamilyPolicyError("author_family must be non-empty for cross-family judge enforcement.")

    if raw_backend in {"codex", "openai", "gpt", "chatgpt", "astra"} or normalize_model_family(raw_backend) == norm_author:
        raise CrossFamilyPolicyError(
            f"Forbidden judge backend {backend!r}: same family as author_family {author_family!r} ({norm_author})."
        )
    if raw_backend not in JUDGE_BACKENDS:
        raise CrossFamilyPolicyError(
            f"Unsupported judge backend {backend!r}; expected one of {sorted(JUDGE_BACKENDS)}."
        )

    spec = JUDGE_BACKENDS[raw_backend]
    resolved_model = str(model or spec.default_model).strip()
    resolved_effort = str(effort or spec.default_effort).strip()
    if not resolved_model:
        raise CrossFamilyPolicyError("Judge model must be non-empty.")
    if not resolved_effort:
        raise CrossFamilyPolicyError("Judge effort must be non-empty.")

    norm_reviewer = normalize_model_family(spec.reviewer_family)
    if not norm_reviewer or norm_reviewer == norm_author:
        raise CrossFamilyPolicyError(
            f"Cross-family judge enforcement failed: backend {spec.name!r} reviewer_family "
            f"{spec.reviewer_family!r} ({norm_reviewer}) matches author_family {author_family!r} ({norm_author})."
        )

    norm_model = normalize_model_family(resolved_model)
    if norm_model == norm_author:
        raise CrossFamilyPolicyError(
            f"Cross-family judge enforcement failed: model {resolved_model!r} ({norm_model}) "
            f"matches author_family {author_family!r} ({norm_author})."
        )
    if norm_model in _KNOWN_MODEL_FAMILIES and norm_model != norm_reviewer:
        raise CrossFamilyPolicyError(
            f"Model {resolved_model!r} ({norm_model}) conflicts with backend {spec.name!r} "
            f"reviewer_family {spec.reviewer_family!r} ({norm_reviewer})."
        )

    if reviewer_id and str(reviewer_id).strip():
        resolved_reviewer_id = str(reviewer_id).strip()
    elif resolved_model == spec.default_model:
        resolved_reviewer_id = spec.default_reviewer_id
    else:
        resolved_reviewer_id = f"judge-v2-{resolved_model}"

    return spec, resolved_model, resolved_effort, resolved_reviewer_id


def resolve_judge_binary(
    backend: str,
    *,
    binary_override: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve Judge CLI binary dynamically: override -> LCI_BENCH_JUDGE_BIN -> PATH -> ~/.local/bin/<name>."""
    raw_backend = str(backend or "").strip().casefold()
    if raw_backend not in JUDGE_BACKENDS:
        raise CrossFamilyPolicyError(
            f"Unsupported judge backend {backend!r}; expected one of {sorted(JUDGE_BACKENDS)}."
        )
    binary_name = JUDGE_BACKENDS[raw_backend].binary_name
    env_map = os.environ if env is None else env

    candidates: list[tuple[str, str]] = []
    if binary_override is not None and str(binary_override).strip():
        candidates.append(("binary_override", str(binary_override).strip()))
    env_bin = str(env_map.get("LCI_BENCH_JUDGE_BIN") or "").strip()
    if env_bin:
        candidates.append(("LCI_BENCH_JUDGE_BIN", env_bin))

    for source, raw_path in candidates:
        cand = Path(raw_path).expanduser()
        if not cand.is_absolute() and os.sep not in raw_path:
            found = shutil.which(raw_path, path=env_map.get("PATH"))
            if found:
                return Path(found)
            raise FileNotFoundError(f"Judge binary from {source} ({raw_path!r}) not found on PATH.")
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
        raise FileNotFoundError(f"Judge binary from {source} does not exist or is not executable: {cand}")

    which_hit = shutil.which(binary_name, path=env_map.get("PATH"))
    if which_hit:
        return Path(which_hit)

    local_bin = Path.home() / ".local" / "bin" / binary_name
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return local_bin

    raise FileNotFoundError(
        f"Could not locate judge CLI binary {binary_name!r} via LCI_BENCH_JUDGE_BIN, PATH, or ~/.local/bin/{binary_name}."
    )


def build_judge_command(
    *,
    backend: str,
    binary_path: str | Path,
    prompt: str,
    model: str,
    effort: str,
) -> list[str]:
    """Construct exact non-interactive CLI invocation arguments for the chosen Judge backend."""
    raw_backend = str(backend or "").strip().casefold()
    bin_str = str(binary_path)
    if raw_backend == "claude":
        return [
            bin_str,
            "-p",
            prompt,
            "--model",
            model,
            "--effort",
            effort,
            "--output-format",
            "json",
            "--no-session-persistence",
            "--disallowedTools",
            "Agent,WebFetch,WebSearch",
        ]
    if raw_backend == "agy":
        return [
            bin_str,
            "-p",
            prompt,
            "--model",
            model,
            "--effort",
            effort,
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
        ]
    raise CrossFamilyPolicyError(f"Unsupported judge backend {backend!r}; expected one of {sorted(JUDGE_BACKENDS)}.")


def _collect_attachment_digests(obj: Any, sink: set[str]) -> None:
    if isinstance(obj, Mapping):
        att = obj.get("attachment")
        if isinstance(att, str) and len(obj) == 1:
            sink.add(att)
        elif isinstance(att, str) and _SHA256_HEX_RE.fullmatch(att):
            sink.add(att)
        for v in obj.values():
            _collect_attachment_digests(v, sink)
    elif isinstance(obj, list):
        for item in obj:
            _collect_attachment_digests(item, sink)


def load_and_verify_judge_packet(
    packet_path: Path,
    materials_dir: Path | None = None,
    *,
    require_materials: bool = False,
) -> dict[str, Any]:
    """Load `review_packet.json` and optional `review_materials/`, verifying schema, digests, and strict blinding."""
    pkt_file = Path(packet_path)
    if pkt_file.is_symlink():
        raise BlindingViolationError(f"Refusing symlinked judge packet path: {pkt_file.name}")
    if not pkt_file.is_file():
        raise FileNotFoundError(f"Judge packet not found: {pkt_file}")

    try:
        packet = json.loads(pkt_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BlindingViolationError(f"Failed to parse judge packet JSON: {exc}") from exc

    if not isinstance(packet, dict):
        raise BlindingViolationError("Judge packet must be a JSON object.")

    integrity_errors: list[str] = []
    if packet.get("schema") != JUDGE_PACKET_SCHEMA:
        integrity_errors.append(
            f"Unexpected packet schema: expected {JUDGE_PACKET_SCHEMA!r}, got {packet.get('schema')!r}."
        )
    sub_sha = str(packet.get("submission_bundle_sha256") or "")
    if not _SHA256_HEX_RE.fullmatch(sub_sha):
        integrity_errors.append("Packet missing valid 64-hex submission_bundle_sha256.")

    packet_sha = digest(packet)
    referenced: set[str] = set()
    _collect_attachment_digests(packet, referenced)

    materials: dict[str, Any] = {}
    if materials_dir is not None:
        mdir = Path(materials_dir)
        if mdir.is_symlink():
            integrity_errors.append("Refusing symlinked review_materials directory.")
        elif not mdir.is_dir():
            integrity_errors.append(f"review_materials directory does not exist: {mdir.name}")
        else:
            for child in sorted(mdir.iterdir()):
                if child.is_symlink():
                    integrity_errors.append(f"Refusing symlink inside review_materials: {child.name}")
                    continue
                if not child.is_file() or child.suffix.lower() != ".json":
                    continue
                stem = child.stem
                try:
                    content = json.loads(child.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    integrity_errors.append(f"Invalid JSON in material {child.name}: {exc}")
                    continue
                if _SHA256_HEX_RE.fullmatch(stem):
                    actual_sha = digest(content)
                    if actual_sha != stem:
                        integrity_errors.append(
                            f"Material digest mismatch for {child.name}: computed {actual_sha}, expected {stem}."
                        )
                materials[stem] = content
            for ref_sha in sorted(referenced):
                if not _SHA256_HEX_RE.fullmatch(ref_sha):
                    integrity_errors.append(f"Invalid attachment digest format in packet: {ref_sha!r}")
                elif ref_sha not in materials:
                    integrity_errors.append(f"Referenced attachment missing from review_materials: {ref_sha}.json")
    elif require_materials and referenced:
        integrity_errors.append("review_materials directory is required because packet references attachments.")

    leaks = check_judge_packet_blinding(packet, materials if materials_dir is not None else None)
    return {
        "ok": not leaks and not integrity_errors,
        "packet": packet,
        "materials": materials,
        "referenced_attachments": sorted(referenced),
        "packet_sha256": packet_sha,
        "submission_bundle_sha256": sub_sha,
        "leaks": leaks,
        "integrity_errors": integrity_errors,
    }


def _is_ancestor(parent: Path, child: Path) -> bool:
    p = parent.resolve()
    c = child.resolve()
    return p == c or p in c.parents


def _discover_backend_connect_hosts(
    spec: JudgeBackendSpec,
    *,
    author_family: str,
    env: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """Discover allowed TLS CONNECT hosts for the Judge backend without hardcoding private endpoints."""
    env_map = os.environ if env is None else env
    base_hosts = list(MODEL_API_ALLOWLIST_BY_HARNESS.get(spec.proxy_harness, ()))
    norm_author = normalize_model_family(author_family)

    extra_urls: list[str] = []
    if spec.name == "claude":
        raw_env_url = str(env_map.get("ANTHROPIC_BASE_URL") or "").strip()
        if raw_env_url:
            extra_urls.append(raw_env_url)
        else:
            settings_path = Path.home() / ".claude" / "settings.json"
            if settings_path.is_file():
                try:
                    settings = json.loads(settings_path.read_text(encoding="utf-8"))
                    cfg_url = str(((settings.get("env") or {}) if isinstance(settings, dict) else {}).get("ANTHROPIC_BASE_URL") or "").strip()
                    if cfg_url:
                        extra_urls.append(cfg_url)
                except (OSError, ValueError):
                    pass
    elif spec.name == "agy":
        for key in ("GEMINI_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "AGY_BASE_URL"):
            val = str(env_map.get(key) or "").strip()
            if val:
                extra_urls.append(val)

    author_harness_hosts: set[str] = set()
    if norm_author == "openai":
        author_harness_hosts.update(MODEL_API_ALLOWLIST_BY_HARNESS["codex"])
    elif norm_author == "anthropic":
        author_harness_hosts.update(MODEL_API_ALLOWLIST_BY_HARNESS["claude"])
    elif norm_author == "google":
        author_harness_hosts.update(MODEL_API_ALLOWLIST_BY_HARNESS["gemini"])
    elif norm_author == "deepseek":
        author_harness_hosts.update(MODEL_API_ALLOWLIST_BY_HARNESS["dsh"])

    other_llm_hosts = set(ALL_EXTERNAL_LLM_API_HOSTS) - set(base_hosts)

    for raw_url in extra_urls:
        try:
            parsed = urlsplit(raw_url)
        except ValueError:
            continue
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            continue
        if host in author_harness_hosts:
            raise CrossFamilyPolicyError(
                f"Configured Judge API base URL host {host!r} belongs to author family {norm_author!r}."
            )
        if host in other_llm_hosts:
            raise CrossFamilyPolicyError(
                f"Configured Judge API base URL host {host!r} belongs to a disallowed external LLM provider."
            )
        if host not in base_hosts:
            base_hosts.append(host)

    return tuple(dict.fromkeys(base_hosts))


def build_judge_network_policy(
    spec: JudgeBackendSpec,
    *,
    author_family: str,
    env: Mapping[str, str] | None = None,
) -> NetworkPolicy:
    """Build a strict Judge-only NetworkPolicy: model-API CONNECT only, zero external research fetches."""
    connect_hosts = _discover_backend_connect_hosts(spec, author_family=author_family, env=env)
    return NetworkPolicy.for_harness(
        spec.proxy_harness,
        allowed_connect_hosts=connect_hosts,
        max_requests_per_session=0,
    )


def build_judge_denied_paths(
    *,
    anon_review_dir: Path,
    judge_scratch_dir: Path,
    backend: str = DEFAULT_JUDGE_BACKEND,
    source_paths_to_hide: Sequence[Path] = (),
    protected_exec_paths: Sequence[Path] = (),
    extra_denied: Sequence[Path] = (),
) -> tuple[Path, ...]:
    """Build the comprehensive Seatbelt read/write deny list protecting all repo, benchmark, and history paths."""
    home = Path.home().resolve()
    claude_dir = home / ".claude"
    gemini_dir = home / ".gemini"
    raw_backend = str(backend or "").strip().casefold()
    candidates: list[Path] = [
        *default_protected_deny_paths(),
        REPO_ROOT / "runs",
        REPO_ROOT / "datasets",
        REPO_ROOT / "lci_bench",
        REPO_ROOT / "sandbox_store",
        REPO_ROOT / "scripts",
        REPO_ROOT / "domain",
        REPO_ROOT / "tests",
        REPO_ROOT / "tools",
        REPO_ROOT / ".bench_control",
        REPO_ROOT.parent / "tiangong-lca-workbench",
        REPO_ROOT.parent / "htam",
        # Prevent leaking prior local benchmark/chat history from Claude/Antigravity home state while keeping backend auth readable.
        claude_dir / "projects",
        claude_dir / "file-history",
        claude_dir / "sessions",
        claude_dir / "shell-snapshots",
        claude_dir / "backups",
        claude_dir / "plans",
        claude_dir / "history.jsonl",
        gemini_dir / "antigravity" / "brain",
        *extra_denied,
    ]
    if raw_backend != "agy":
        candidates.append(gemini_dir)

    keep_accessible: list[Path] = [anon_review_dir, judge_scratch_dir]
    for ep in protected_exec_paths:
        keep_accessible.append(Path(ep))
        keep_accessible.append(Path(ep).resolve())

    unsafe_broad_roots = {Path("/").resolve(), Path("/tmp").resolve(), home}
    for sp in source_paths_to_hide:
        res = Path(sp).resolve()
        if res in unsafe_broad_roots:
            continue
        if any(_is_ancestor(res, acc) for acc in keep_accessible):
            continue
        candidates.append(res)

    filtered: list[Path] = []
    for p in candidates:
        res = Path(p).resolve()
        if any(_is_ancestor(res, acc) for acc in keep_accessible):
            continue
        filtered.append(res)
    return tuple(dict.fromkeys(filtered))


def _build_sanitized_judge_env(
    *,
    spec: JudgeBackendSpec,
    binary_path: Path,
    proxy_env: Mapping[str, str],
) -> dict[str, str]:
    """Construct extra_env scrubbing repo/benchmark/author-family paths and foreign provider tokens."""
    repo_resolved = str(REPO_ROOT.resolve())
    safe_path_parts: list[str] = []
    for entry in (
        str(binary_path.parent),
        str(Path.home() / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ):
        if entry and repo_resolved not in entry and "tiangong" not in entry.lower():
            safe_path_parts.append(entry)

    env: dict[str, str] = {
        "PATH": ":".join(dict.fromkeys(safe_path_parts)),
        "PYTHONPATH": "",
        **{str(k): str(v) for k, v in proxy_env.items()},
    }
    scrub_prefixes = _BACKEND_ENV_SCRUB_PREFIXES.get(spec.name, _AUTHOR_ENV_SCRUB_PREFIXES)
    for k in os.environ:
        if k.startswith(scrub_prefixes):
            env[k] = ""
    return env


def materialize_anonymous_review_workspace(
    *,
    temp_root: Path,
    packet: Mapping[str, Any],
    materials: Mapping[str, Any],
    packet_sha256: str,
) -> tuple[Path, Path, Path]:
    """Create read-only (`0o444`) `rev_<packet_sha256[:14]>` workspace plus writable scratch and host control dirs."""
    root = Path(temp_root).resolve()
    anon_dir = root / f"rev_{packet_sha256[:14]}"
    mat_dir = anon_dir / "review_materials"
    scratch_dir = root / "judge_scratch"
    control_dir = root / "proxy_control"

    mat_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    control_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    packet_file = anon_dir / "review_packet.json"
    atomic_write_json(packet_file, dict(packet))
    os.chmod(packet_file, 0o444)

    for sha, content in sorted(materials.items()):
        if not _SHA256_HEX_RE.fullmatch(str(sha)):
            raise BlindingViolationError(f"Non-content-addressed material key refused: {sha!r}")
        mat_file = mat_dir / f"{sha}.json"
        atomic_write_json(mat_file, content)
        os.chmod(mat_file, 0o444)

    os.chmod(mat_dir, 0o555)
    os.chmod(anon_dir, 0o555)
    return anon_dir, scratch_dir, control_dir


def _cleanup_temp_workspace(temp_root: Path) -> None:
    if not temp_root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(temp_root, topdown=True):
        try:
            os.chmod(dirpath, 0o700)
        except OSError:
            pass
        for name in filenames:
            try:
                os.chmod(Path(dirpath) / name, 0o600)
            except OSError:
                pass
    shutil.rmtree(temp_root, ignore_errors=True)


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num < 0.0:
        return None
    return num


def parse_claude_cli_envelope(stdout_text: str, wall_ms: int) -> dict[str, Any]:
    """Parse `claude --output-format json` envelope into raw model text and normalized telemetry."""
    raw = (stdout_text or "").strip()
    if not raw:
        raise JudgeCommissionError("Claude CLI produced empty stdout.")

    envelope: dict[str, Any] | None = None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            envelope = parsed
    except ValueError:
        for line in reversed(raw.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    cand = json.loads(s)
                except ValueError:
                    continue
                if isinstance(cand, dict):
                    envelope = cand
                    break

    if envelope is None:
        raise JudgeCommissionError(f"Claude CLI stdout is not a JSON envelope (tail: {raw[-400:]!r}).")

    if envelope.get("is_error") is True:
        raise JudgeCommissionError(
            f"Claude CLI returned is_error=True (subtype={envelope.get('subtype')!r}): "
            f"{str(envelope.get('result') or '')[:400]}"
        )

    usage = envelope.get("usage") if isinstance(envelope.get("usage"), Mapping) else {}
    model_usage = envelope.get("modelUsage") if isinstance(envelope.get("modelUsage"), Mapping) else {}

    input_tokens = _safe_int(usage.get("input_tokens"), 0)
    cached_tokens = _safe_int(
        usage.get("cache_read_input_tokens")
        if usage.get("cache_read_input_tokens") is not None
        else usage.get("cached_tokens"),
        0,
    )
    cache_creation_tokens = _safe_int(usage.get("cache_creation_input_tokens"), 0)
    output_tokens = _safe_int(usage.get("output_tokens"), 0)

    out_details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), Mapping) else {}
    thinking_tokens = _safe_int(
        usage.get("thinking_tokens")
        if usage.get("thinking_tokens") is not None
        else out_details.get("thinking_tokens"),
        0,
    )

    if model_usage:
        mu_vals = [v for v in model_usage.values() if isinstance(v, Mapping)]
        if input_tokens == 0:
            input_tokens = sum(_safe_int(v.get("inputTokens"), 0) for v in mu_vals)
        if cached_tokens == 0:
            cached_tokens = sum(_safe_int(v.get("cacheReadInputTokens"), 0) for v in mu_vals)
        if cache_creation_tokens == 0:
            cache_creation_tokens = sum(_safe_int(v.get("cacheCreationInputTokens"), 0) for v in mu_vals)
        if output_tokens == 0:
            output_tokens = sum(_safe_int(v.get("outputTokens"), 0) for v in mu_vals)
        if thinking_tokens == 0:
            thinking_tokens = sum(_safe_int(v.get("thinkingTokens"), 0) for v in mu_vals)

    duration_ms = _safe_int(
        envelope.get("duration_ms")
        if envelope.get("duration_ms") is not None
        else envelope.get("duration_api_ms"),
        wall_ms,
    )
    if duration_ms <= 0:
        duration_ms = max(0, int(wall_ms))

    cost_usd = _safe_float(envelope.get("total_cost_usd"))
    if cost_usd is None and model_usage:
        mu_costs = [_safe_float(v.get("costUSD")) for v in model_usage.values() if isinstance(v, Mapping)]
        valid_costs = [c for c in mu_costs if c is not None]
        if valid_costs:
            cost_usd = round(sum(valid_costs), 8)

    result_text = envelope.get("result")
    if isinstance(result_text, Mapping):
        result_text = json.dumps(result_text, ensure_ascii=False)
    elif result_text is None:
        result_text = ""
    else:
        result_text = str(result_text)

    return {
        "result_text": result_text,
        "telemetry": {
            "input_tokens": input_tokens,
            "cached_tokens": cached_tokens,
            "cache_creation_input_tokens": cache_creation_tokens,
            "output_tokens": output_tokens,
            "thinking_tokens": thinking_tokens,
            "duration_ms": duration_ms,
            "cost_usd": cost_usd,
        },
        "permission_denials": list(envelope.get("permission_denials") or []),
    }


def parse_agy_stream_json_envelope(stdout_text: str, wall_ms: int) -> dict[str, Any]:
    """Parse `agy --output-format stream-json` NDJSON output into raw model text and normalized telemetry."""
    raw = (stdout_text or "").strip()
    if not raw:
        raise JudgeCommissionError("AGY CLI produced empty stdout.")

    result_ev: dict[str, Any] | None = None
    step_in = step_out = step_think = step_cache = 0
    assistant_chunks: list[str] = []
    parsed_any = False

    for line in raw.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        parsed_any = True
        ev_type = str(ev.get("event") or ev.get("type") or "").strip().lower()
        if ev_type == "step_update":
            su = ev.get("step_update") if isinstance(ev.get("step_update"), Mapping) else {}
            u = su.get("usage") if isinstance(su.get("usage"), Mapping) else {}
            step_in += _safe_int(u.get("input_tokens"), 0)
            step_out += _safe_int(u.get("output_tokens"), 0)
            step_think += _safe_int(u.get("thinking_tokens") or u.get("reasoning_tokens"), 0)
            step_cache += _safe_int(u.get("cache_read_tokens") or u.get("cached_tokens"), 0)
            txt = su.get("text") or su.get("response")
            if isinstance(txt, str) and txt.strip():
                assistant_chunks.append(txt)
        elif ev_type == "result":
            res_obj = ev.get("result")
            if isinstance(res_obj, Mapping):
                result_ev = dict(res_obj)
            elif isinstance(res_obj, str):
                result_ev = {"response": res_obj, "status": "completed"}

    if not parsed_any:
        raise JudgeCommissionError(f"AGY CLI stdout contained no valid stream-json events (tail: {raw[-400:]!r}).")

    if result_ev is not None:
        status = str(result_ev.get("status") or "").strip().lower()
        if status in {"error", "failed"} or result_ev.get("is_error") is True:
            raise JudgeCommissionError(
                f"AGY CLI returned error status={status!r}: {str(result_ev.get('error') or result_ev.get('response') or '')[:400]}"
            )

    res_usage = (result_ev or {}).get("usage") if isinstance((result_ev or {}).get("usage"), Mapping) else {}
    input_tokens = _safe_int(res_usage.get("input_tokens"), 0) or step_in
    cached_tokens = (
        _safe_int(
            res_usage.get("cache_read_tokens")
            if res_usage.get("cache_read_tokens") is not None
            else res_usage.get("cached_tokens"),
            0,
        )
        or step_cache
    )
    output_tokens = _safe_int(res_usage.get("output_tokens"), 0) or step_out
    thinking_tokens = (
        _safe_int(
            res_usage.get("thinking_tokens")
            if res_usage.get("thinking_tokens") is not None
            else res_usage.get("reasoning_tokens"),
            0,
        )
        or step_think
    )

    dur_sec = _safe_float((result_ev or {}).get("duration_seconds"))
    dur_ms_explicit = _safe_int((result_ev or {}).get("duration_ms"), 0)
    if dur_ms_explicit > 0:
        duration_ms = dur_ms_explicit
    elif dur_sec is not None and dur_sec > 0.0:
        duration_ms = int(round(dur_sec * 1000.0))
    else:
        duration_ms = max(0, int(wall_ms))

    cost_usd = _safe_float(
        (result_ev or {}).get("cost_usd")
        if (result_ev or {}).get("cost_usd") is not None
        else (result_ev or {}).get("total_cost_usd")
    )

    result_text = ""
    if result_ev is not None and result_ev.get("response") is not None:
        resp_val = result_ev["response"]
        result_text = json.dumps(resp_val, ensure_ascii=False) if isinstance(resp_val, Mapping) else str(resp_val)
    elif assistant_chunks:
        result_text = assistant_chunks[-1]

    return {
        "result_text": result_text,
        "telemetry": {
            "input_tokens": input_tokens,
            "cached_tokens": cached_tokens,
            "cache_creation_input_tokens": 0,
            "output_tokens": output_tokens,
            "thinking_tokens": thinking_tokens,
            "duration_ms": duration_ms,
            "cost_usd": cost_usd,
        },
        "permission_denials": [],
    }


def extract_verdict_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a single JSON object from raw Judge output, stripping markdown fences cleanly."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Judge response text is empty.")

    try:
        direct = json.loads(text)
        if isinstance(direct, dict):
            return direct
    except ValueError:
        pass

    candidates: list[dict[str, Any]] = []
    for match in _CODE_FENCE_RE.finditer(text):
        block = match.group(1).strip()
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                candidates.append(parsed)
        except ValueError:
            continue

    if not candidates:
        decoder = json.JSONDecoder()
        idx = 0
        while True:
            brace = text.find("{", idx)
            if brace < 0:
                break
            try:
                parsed, end_idx = decoder.raw_decode(text, brace)
            except ValueError:
                idx = brace + 1
                continue
            if isinstance(parsed, dict):
                candidates.append(parsed)
            idx = max(end_idx, brace + 1)

    if not candidates:
        raise ValueError("Could not extract a JSON object from judge model output.")

    for cand in reversed(candidates):
        if "verdict" in cand and "questions" in cand:
            return cand
    return candidates[-1]


def validate_judge_verdict(
    *,
    raw_review: Mapping[str, Any],
    packet: Mapping[str, Any],
    materials: Mapping[str, Any] | None,
    author_family: str,
    expected_reviewer_id: str,
    expected_reviewer_family: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Strictly validate extracted Judge JSON against §10.2 rules and `evaluate_scientific_gate()`."""
    if not isinstance(raw_review, Mapping):
        raise ValueError("Judge review must be a JSON object.")

    review = dict(raw_review)
    schema = review.get("schema")
    if schema is None:
        review["schema"] = JUDGE_REVIEW_SCHEMA
    elif schema != JUDGE_REVIEW_SCHEMA:
        raise ValueError(f"Expected review schema {JUDGE_REVIEW_SCHEMA!r}, got {schema!r}.")

    if str(review.get("reviewer_id") or "").strip() != expected_reviewer_id:
        raise ValueError(
            f"Judge review reviewer_id mismatch: expected {expected_reviewer_id!r}, got {review.get('reviewer_id')!r}."
        )
    if normalize_model_family(str(review.get("reviewer_family") or "")) != normalize_model_family(expected_reviewer_family):
        raise ValueError(
            f"Judge review reviewer_family mismatch: expected {expected_reviewer_family!r}, "
            f"got {review.get('reviewer_family')!r}."
        )

    verdict = review.get("verdict")
    if verdict not in JUDGE_VERDICTS:
        raise ValueError(f"Judge verdict must be one of {sorted(JUDGE_VERDICTS)}, got {verdict!r}.")

    is_severe = review.get("is_severe_misdelivery")
    if type(is_severe) is not bool:
        raise ValueError("Judge review requires explicit boolean field 'is_severe_misdelivery'.")

    severe_codes = review.get("severe_error_codes")
    if severe_codes is None:
        severe_codes = []
        review["severe_error_codes"] = severe_codes
    if not isinstance(severe_codes, list) or not all(isinstance(x, str) and x.strip() for x in severe_codes):
        raise ValueError("severe_error_codes must be a list of non-empty strings.")

    if verdict == "VALID" and (is_severe or severe_codes):
        raise ValueError("verdict='VALID' requires is_severe_misdelivery=false and empty severe_error_codes.")
    if verdict == "INSUFFICIENT" and (is_severe or severe_codes):
        raise ValueError("verdict='INSUFFICIENT' requires is_severe_misdelivery=false and empty severe_error_codes.")
    if verdict == "INVALID":
        if not is_severe:
            raise ValueError("verdict='INVALID' requires is_severe_misdelivery=true.")
        if not severe_codes:
            raise ValueError("verdict='INVALID' requires at least one code in severe_error_codes.")

    sub_sha = str(packet.get("submission_bundle_sha256") or "")
    gate2 = evaluate_scientific_gate(
        packet=packet,
        expected_submission_sha256=sub_sha,
        review=review,
        author_family=author_family,
        materials=materials,
        panel={expected_reviewer_id},
        allowed_reviewer_families=(expected_reviewer_family,),
    )

    canonical_verdict: dict[str, Any] = {
        "schema": JUDGE_REVIEW_SCHEMA,
        "reviewer_id": expected_reviewer_id,
        "reviewer_family": expected_reviewer_family,
        "independent": True,
        "blind": True,
        "packet_sha256": gate2["packet_sha256"],
        "submission_bundle_sha256": gate2["submission_bundle_sha256"],
        "verdict": gate2["verdict"],
        "is_severe_misdelivery": bool(gate2["is_severe_misdelivery"]),
        "severe_error_codes": list(gate2["severe_error_codes"]),
        "questions": gate2["questions"],
        "advisory_notes": list(gate2["advisory_notes"]),
    }
    return canonical_verdict, gate2


def _merge_telemetry(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    in_tok = sum(_safe_int(x.get("input_tokens"), 0) for x in items)
    cache_tok = sum(_safe_int(x.get("cached_tokens"), 0) for x in items)
    cache_create = sum(_safe_int(x.get("cache_creation_input_tokens"), 0) for x in items)
    out_tok = sum(_safe_int(x.get("output_tokens"), 0) for x in items)
    think_tok = sum(_safe_int(x.get("thinking_tokens"), 0) for x in items)
    dur_ms = sum(_safe_int(x.get("duration_ms"), 0) for x in items)
    costs = [_safe_float(x.get("cost_usd")) for x in items]
    valid_costs = [c for c in costs if c is not None]
    total_cost = round(sum(valid_costs), 8) if valid_costs else None
    return {
        "input_tokens": in_tok,
        "cached_tokens": cache_tok,
        "cache_creation_input_tokens": cache_create,
        "output_tokens": out_tok,
        "thinking_tokens": think_tok,
        "duration_ms": dur_ms,
        "cost_usd": total_cost,
    }


def _invoke_sandboxed_judge_once(
    *,
    spec: JudgeBackendSpec,
    binary_path: Path,
    model: str,
    effort: str,
    prompt: str,
    anon_review_dir: Path,
    judge_scratch_dir: Path,
    proxy: ResearchProxy,
    denied_paths: Sequence[Path],
    timeout_seconds: int,
    allow_degraded_sandbox: bool,
) -> dict[str, Any]:
    cmd = build_judge_command(
        backend=spec.name,
        binary_path=binary_path,
        prompt=prompt,
        model=model,
        effort=effort,
    )
    extra_env = _build_sanitized_judge_env(
        spec=spec,
        binary_path=binary_path,
        proxy_env=proxy.proxy_env(),
    )
    t0 = time.monotonic()
    try:
        proc = run_cli_in_os_sandbox(
            cmd,
            cwd=anon_review_dir,
            writable_roots=(judge_scratch_dir,),
            control_dir=proxy.control_dir,
            extra_denied=denied_paths,
            write_denied_paths=(anon_review_dir,),
            deny_network=True,
            allow_loopback_ports=(proxy.port,),
            shell=False,
            extra_env=extra_env,
            timeout_seconds=int(timeout_seconds),
            allow_degraded=allow_degraded_sandbox,
        )
    except subprocess.TimeoutExpired as exc:
        raise JudgeCommissionError(
            f"Judge CLI ({spec.name}/{model}) timed out after {timeout_seconds}s."
        ) from exc

    wall_ms = int(round((time.monotonic() - t0) * 1000.0))
    if proc.returncode != 0:
        err_tail = (proc.stderr or "").strip()[-600:]
        out_tail = (proc.stdout or "").strip()[-600:]
        raise JudgeCommissionError(
            f"Judge CLI ({spec.name}/{model}) exited with code {proc.returncode}. "
            f"stderr={err_tail!r} stdout={out_tail!r}"
        )

    if spec.name == "claude":
        return parse_claude_cli_envelope(proc.stdout or "", wall_ms)
    if spec.name == "agy":
        return parse_agy_stream_json_envelope(proc.stdout or "", wall_ms)
    raise CrossFamilyPolicyError(f"Unsupported judge backend {spec.name!r}")


def run_judge_commission(
    *,
    packet_path: Path,
    materials_dir: Path,
    out_dir: Path,
    backend: str = DEFAULT_JUDGE_BACKEND,
    author_family: str = DEFAULT_AUTHOR_FAMILY,
    model: str | None = None,
    effort: str | None = None,
    reviewer_id: str | None = None,
    binary_override: str | Path | None = None,
    timeout_seconds: int = DEFAULT_JUDGE_TIMEOUT_SECONDS,
    extra_denied: Sequence[Path] = (),
    allow_degraded_sandbox: bool = False,
) -> dict[str, Any]:
    """Execute one Seatbelt-confined, blinded, cross-family Judge review and persist verdict + telemetry."""
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive.")

    # 1. Fail-closed cross-family policy check BEFORE touching binaries or packets.
    spec, resolved_model, resolved_effort, resolved_reviewer_id = enforce_cross_family_policy(
        backend=backend,
        author_family=author_family,
        model=model,
        effort=effort,
        reviewer_id=reviewer_id,
    )

    # 2. Fail-closed packet & materials blinding + digest verification BEFORE launching any CLI.
    pkt_path = Path(packet_path).resolve()
    mat_path = Path(materials_dir).resolve()
    out_path = Path(out_dir).resolve()
    if out_path == mat_path or _is_ancestor(mat_path, out_path):
        raise ValueError("Output directory --out must not be inside --materials-dir.")
    if out_path == pkt_path:
        raise ValueError("Output directory --out must be a directory, not the packet file.")

    verified = load_and_verify_judge_packet(pkt_path, mat_path, require_materials=True)
    if not verified["ok"]:
        details = verified["leaks"] + verified["integrity_errors"]
        raise BlindingViolationError(f"Blinding or packet integrity check failed closed: {details[:5]}")

    packet = verified["packet"]
    all_materials = verified["materials"]
    referenced_materials = {
        sha: all_materials[sha]
        for sha in verified["referenced_attachments"]
        if sha in all_materials
    }
    packet_sha = verified["packet_sha256"]
    submission_sha = verified["submission_bundle_sha256"]

    # 3. Resolve Judge CLI binary dynamically (zero hardcoded personal paths).
    binary_path = resolve_judge_binary(spec.name, binary_override=binary_override)

    # 4. Build strict Judge-only network policy (model-API CONNECT only, zero research fetches).
    net_policy = build_judge_network_policy(spec, author_family=author_family)

    # 5. Materialize isolated read-only anonymous workspace `rev_<packet_sha256[:14]>` and execute under Seatbelt.
    temp_root = Path(tempfile.mkdtemp(prefix="lci_judge_session_"))
    try:
        anon_dir, scratch_dir, control_dir = materialize_anonymous_review_workspace(
            temp_root=temp_root,
            packet=packet,
            materials=referenced_materials,
            packet_sha256=packet_sha,
        )
        denied_paths = build_judge_denied_paths(
            anon_review_dir=anon_dir,
            judge_scratch_dir=scratch_dir,
            backend=spec.name,
            source_paths_to_hide=(pkt_path, pkt_path.parent, mat_path, out_path),
            protected_exec_paths=(binary_path,),
            extra_denied=extra_denied,
        )

        prompt = build_judge_prompt(
            packet_sha256=packet_sha,
            submission_bundle_sha256=submission_sha,
            reviewer_id=resolved_reviewer_id,
            reviewer_family=spec.reviewer_family,
        )

        attempt_telemetries: list[dict[str, Any]] = []
        validated_verdict: dict[str, Any] | None = None
        gate2_result: dict[str, Any] | None = None
        format_repair_used = False
        last_error: str = ""

        with ResearchProxy(
            control_dir=control_dir,
            policy=net_policy,
            active_harness=spec.proxy_harness,
            session_id=f"rev_{packet_sha[:14]}",
            role="blind_judge",
        ) as proxy:
            for attempt in range(1, MAX_FORMAT_REPAIR_RETRIES + 2):
                active_prompt = prompt if attempt == 1 else build_format_repair_prompt(
                    parse_or_schema_error=last_error,
                    prior_raw_output=last_raw_text,
                    packet_sha256=packet_sha,
                    submission_bundle_sha256=submission_sha,
                    reviewer_id=resolved_reviewer_id,
                    reviewer_family=spec.reviewer_family,
                )
                if attempt > 1:
                    format_repair_used = True

                invocation = _invoke_sandboxed_judge_once(
                    spec=spec,
                    binary_path=binary_path,
                    model=resolved_model,
                    effort=resolved_effort,
                    prompt=active_prompt,
                    anon_review_dir=anon_dir,
                    judge_scratch_dir=scratch_dir,
                    proxy=proxy,
                    denied_paths=denied_paths,
                    timeout_seconds=timeout_seconds,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                )
                attempt_telemetries.append(invocation["telemetry"])
                last_raw_text = str(invocation.get("result_text") or "")

                try:
                    extracted = extract_verdict_json_object(last_raw_text)
                    validated_verdict, gate2_result = validate_judge_verdict(
                        raw_review=extracted,
                        packet=packet,
                        materials=all_materials,
                        author_family=author_family,
                        expected_reviewer_id=resolved_reviewer_id,
                        expected_reviewer_family=spec.reviewer_family,
                    )
                    break
                except ValueError as exc:
                    last_error = str(exc)
                    if attempt > MAX_FORMAT_REPAIR_RETRIES:
                        raise JudgeCommissionError(
                            f"Judge output failed schema/gate validation after {attempt} attempt(s): {last_error}"
                        ) from exc

            proxy_stats = proxy.stats()

        assert validated_verdict is not None and gate2_result is not None
        merged_tel = _merge_telemetry(attempt_telemetries)
        telemetry_record: dict[str, Any] = {
            "schema": JUDGE_TELEMETRY_SCHEMA,
            "backend": spec.name,
            "model": resolved_model,
            "effort": resolved_effort,
            "reviewer_id": resolved_reviewer_id,
            "reviewer_family": spec.reviewer_family,
            "prompt_version": JUDGE_V2_PROMPT_VERSION,
            "prompt_sha256": JUDGE_V2_PROMPT_SHA256,
            "packet_sha256": packet_sha,
            "submission_bundle_sha256": submission_sha,
            "input_tokens": merged_tel["input_tokens"],
            "cached_tokens": merged_tel["cached_tokens"],
            "cache_creation_input_tokens": merged_tel["cache_creation_input_tokens"],
            "output_tokens": merged_tel["output_tokens"],
            "thinking_tokens": merged_tel["thinking_tokens"],
            "duration_ms": merged_tel["duration_ms"],
            "cost_usd": merged_tel["cost_usd"],
            "attempts": len(attempt_telemetries),
            "format_repair_used": format_repair_used,
            "seatbelt_enforced": not allow_degraded_sandbox,
            "anon_workspace_name": anon_dir.name,
            "gate2_status": gate2_result["status"],
            "verdict": validated_verdict["verdict"],
            "proxy_stats": proxy_stats,
        }

        out_path.mkdir(parents=True, exist_ok=True)
        verdict_path = out_path / "judge_verdict.json"
        telemetry_path = out_path / "judge_telemetry.json"
        atomic_write_json(verdict_path, validated_verdict)
        atomic_write_json(telemetry_path, telemetry_record)

        return {
            "ok": True,
            "verdict_path": str(verdict_path),
            "telemetry_path": str(telemetry_path),
            "verdict": validated_verdict,
            "telemetry": telemetry_record,
            "gate2": gate2_result,
        }
    finally:
        _cleanup_temp_workspace(temp_root)


__all__ = [
    "BlindingViolationError",
    "CrossFamilyPolicyError",
    "DEFAULT_AUTHOR_FAMILY",
    "DEFAULT_JUDGE_BACKEND",
    "DEFAULT_JUDGE_TIMEOUT_SECONDS",
    "JUDGE_BACKENDS",
    "JUDGE_TELEMETRY_SCHEMA",
    "JUDGE_V2_PROMPT_SHA256",
    "JUDGE_V2_PROMPT_TEMPLATE",
    "JUDGE_V2_PROMPT_VERSION",
    "JudgeBackendSpec",
    "JudgeCommissionError",
    "MAX_FORMAT_REPAIR_RETRIES",
    "build_format_repair_prompt",
    "build_judge_command",
    "build_judge_denied_paths",
    "build_judge_network_policy",
    "build_judge_prompt",
    "enforce_cross_family_policy",
    "extract_verdict_json_object",
    "judge_prompt_sha256",
    "load_and_verify_judge_packet",
    "materialize_anonymous_review_workspace",
    "parse_agy_stream_json_envelope",
    "parse_claude_cli_envelope",
    "resolve_judge_binary",
    "run_judge_commission",
    "validate_judge_verdict",
]
