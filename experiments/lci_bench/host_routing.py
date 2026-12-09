"""Multi-host CLI resolution, role compute routing, unified stage budget envelope, and parent+subagent telemetry."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request

from .scientific_judge import JudgeToolbox

DEFAULT_CODEX_MODEL = "gpt-6.2-sol"
DEFAULT_CODEX_EFFORT = "xhigh"
DEFAULT_DSH_MODEL = "deepseek-v41-1M"
DEFAULT_DSH_EFFORT = "high"
DEFAULT_DEVIN_MODEL = "swe-2-1-max"
DEFAULT_GEMINI_MODEL = "gemini-2.5-pro"
DEFAULT_ANTI_DEADLOCK_WALL_SECONDS = 14400

SUPPORTED_HARNESSES = frozenset(
    {"codex", "dsh", "devin", "gemini", "claude", "openai_responses_reviewer", "custom_cmd"}
)

# Reference API-equivalent blended prices (USD per 1M tokens) for standardized accounting when CLI does not report USD.
_DEFAULT_API_RATE_PER_1M: dict[str, float] = {
    "codex": 6.0,
    "openai_responses_reviewer": 6.0,
    "dsh": 1.2,
    "devin": 5.0,
    "gemini": 3.5,
    "claude": 6.0,
    "custom_cmd": 4.0,
}

_HARNESS_BINARY_ENV: dict[str, str] = {
    "codex": "CODEX_BIN",
    "dsh": "DSH_BIN",
    "devin": "DEVIN_BIN",
    "gemini": "GEMINI_BIN",
    "claude": "CLAUDE_BIN",
}


class StageBudgetExhausted(RuntimeError):
    """Raised when the unified stage wall-clock, cumulative agent-seconds, or token envelope is exhausted."""


def _candidate_binary_paths(harness: str) -> tuple[Path, ...]:
    home = Path.home()
    if harness == "codex":
        return (
            home / ".local" / "bin" / "codex",
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex"),
        )
    if harness == "dsh":
        return (
            home / ".local" / "bin" / "dsh",
            Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"),
            home / "Applications" / "DeepSeek Harness.app" / "Contents" / "Resources" / "runtime" / "cli" / "bin" / "dsh",
        )
    if harness == "devin":
        return (home / ".local" / "bin" / "devin",)
    if harness == "gemini":
        return (
            home / ".local" / "bin" / "gemini",
            Path("/opt/homebrew/bin/gemini"),
            Path("/usr/local/bin/gemini"),
        )
    if harness == "claude":
        return (home / ".local" / "bin" / "claude",)
    return ()


def discover_cli_binary(harness: str, *, explicit_bin: str | None = None) -> str | None:
    """Resolve an installed CLI binary path dynamically without embedding user paths."""
    key = harness.strip().lower()
    if explicit_bin:
        p = Path(explicit_bin).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        resolved = shutil.which(explicit_bin)
        if resolved:
            return resolved
    env_var = _HARNESS_BINARY_ENV.get(key)
    if env_var:
        env_val = os.environ.get(env_var, "").strip()
        if env_val:
            ep = Path(env_val).expanduser()
            if ep.is_file() and os.access(ep, os.X_OK):
                return str(ep)
            resolved = shutil.which(env_val)
            if resolved:
                return resolved
    which_hit = shutil.which(key)
    if which_hit:
        return which_hit
    for cand in _candidate_binary_paths(key):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def discover_all_harnesses() -> dict[str, str | None]:
    """Return discovered binary paths for supported native CLI hosts."""
    return {h: discover_cli_binary(h) for h in ("codex", "dsh", "devin", "gemini", "claude")}


def _default_model_for_harness(harness: str) -> str:
    return {
        "codex": DEFAULT_CODEX_MODEL,
        "openai_responses_reviewer": DEFAULT_CODEX_MODEL,
        "dsh": DEFAULT_DSH_MODEL,
        "devin": DEFAULT_DEVIN_MODEL,
        "gemini": DEFAULT_GEMINI_MODEL,
        "claude": "claude-sonnet",
        "custom_cmd": "custom-host",
    }.get(harness, "unknown")


def _default_effort_for_harness(harness: str) -> str | None:
    if harness == "codex":
        return DEFAULT_CODEX_EFFORT
    if harness in {"dsh", "openai_responses_reviewer"}:
        return DEFAULT_DSH_EFFORT
    return None


@dataclass(frozen=True)
class HostEndpointSpec:
    """Frozen specification for one Model–Harness Stack endpoint."""

    harness: str
    model: str = ""
    effort: str | None = None
    billing_mode: str = "subscription"  # subscription | grant_api | metered_api
    api_rate_per_1m_tokens_usd: float | None = None
    subagent_policy: str = "default"  # default | disabled | explicit_orchestrator
    allow_astra: bool = False
    binary_override: str | None = None
    custom_template: str | None = None
    api_base_url: str | None = None
    api_key_env: str = "OPENAI_API_KEY"
    pool_id: str = ""

    def __post_init__(self) -> None:
        h = self.harness.strip().lower()
        if h not in SUPPORTED_HARNESSES:
            raise ValueError(f"Unsupported harness {self.harness!r}; expected one of {sorted(SUPPORTED_HARNESSES)}")
        object.__setattr__(self, "harness", h)
        if not self.model:
            object.__setattr__(self, "model", _default_model_for_harness(h))
        if self.effort is None:
            object.__setattr__(self, "effort", _default_effort_for_harness(h))
        if self.api_rate_per_1m_tokens_usd is None:
            object.__setattr__(self, "api_rate_per_1m_tokens_usd", _DEFAULT_API_RATE_PER_1M.get(h, 4.0))
        if h in {"codex", "openai_responses_reviewer"} and "astra" in self.model.lower() and not self.allow_astra:
            raise ValueError(
                f"Model {self.model!r} is forbidden by Codex collaboration protocol unless allow_astra=True is explicitly granted."
            )
        if self.subagent_policy not in {"default", "disabled", "explicit_orchestrator"}:
            raise ValueError(f"Invalid subagent_policy {self.subagent_policy!r}")
        if not self.pool_id:
            object.__setattr__(self, "pool_id", f"{h}:{self.model}")

    def with_subagent_policy(self, policy: str) -> "HostEndpointSpec":
        return HostEndpointSpec(
            harness=self.harness,
            model=self.model,
            effort=self.effort,
            billing_mode=self.billing_mode,
            api_rate_per_1m_tokens_usd=self.api_rate_per_1m_tokens_usd,
            subagent_policy=policy,
            allow_astra=self.allow_astra,
            binary_override=self.binary_override,
            custom_template=self.custom_template,
            api_base_url=self.api_base_url,
            api_key_env=self.api_key_env,
            pool_id=self.pool_id,
        )

    def to_frozen_dict(self) -> dict[str, Any]:
        return {
            "pool_id": self.pool_id,
            "harness": self.harness,
            "model": self.model,
            "effort": self.effort,
            "billing_mode": self.billing_mode,
            "api_rate_per_1m_tokens_usd": self.api_rate_per_1m_tokens_usd,
            "subagent_policy": self.subagent_policy,
            "allow_astra": self.allow_astra,
        }


def build_host_command(endpoint: HostEndpointSpec, *, subagent_policy: str | None = None) -> str:
    """Build deterministic non-interactive CLI template for an endpoint inside OS Seatbelt confinement."""
    eff_policy = subagent_policy or endpoint.subagent_policy
    if endpoint.harness == "custom_cmd":
        if not endpoint.custom_template or not endpoint.custom_template.strip():
            raise ValueError("custom_cmd endpoint requires custom_template")
        return endpoint.custom_template.strip()

    if endpoint.harness == "openai_responses_reviewer":
        return "__builtin_openai_responses_reviewer__"

    bin_path = discover_cli_binary(endpoint.harness, explicit_bin=endpoint.binary_override)
    if not bin_path:
        raise FileNotFoundError(
            f"Native CLI binary for harness {endpoint.harness!r} not found on PATH, ~/.local/bin, or app bundles."
        )
    qbin = shlex.quote(bin_path)

    if endpoint.harness == "codex":
        parts = [
            qbin,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox",
            "--json",
            "-m",
            shlex.quote(endpoint.model),
        ]
        if endpoint.effort:
            parts.extend(["-c", shlex.quote(f'model_reasoning_effort="{endpoint.effort}"')])
        if eff_policy == "disabled":
            parts.extend(["--disable", "multi_agent", "-c", "features.multi_agent=false"])
        elif eff_policy == "explicit_orchestrator":
            parts.extend(["--enable", "multi_agent", "-c", "features.multi_agent=true"])
        parts.extend(["-", "<", "{prompt_file}"])
        return " ".join(parts)

    if endpoint.harness == "dsh":
        parts = [
            qbin,
            "--profile",
            "headless",
            "--json",
            "--approval-policy",
            "never",
            "--permission-mode",
            "danger-full-access",
            "-",
            "<",
            "{prompt_file}",
        ]
        return " ".join(parts)

    if endpoint.harness == "devin":
        parts = [
            qbin,
            "-p",
            "--respect-workspace-trust",
            "false",
            "--export",
            "{export_file}",
            '"$(cat {prompt_file})"',
        ]
        return " ".join(parts)

    if endpoint.harness == "gemini":
        parts = [
            qbin,
            "-p",
            '"$(cat {prompt_file})"',
            "--output-format",
            "json",
            "--yolo",
            "-m",
            shlex.quote(endpoint.model),
        ]
        return " ".join(parts)

    if endpoint.harness == "claude":
        return f"{qbin} -p \"$(cat {{prompt_file}})\" --output-format json"

    raise ValueError(f"Unsupported harness {endpoint.harness!r}")


@dataclass(frozen=True)
class RoleRoutingConfig:
    """Frozen role-level stack routing table separating controlled homogeneous runs from heterogeneous prod runs."""

    profile_name: str
    allow_cross_pool_failover: bool
    default_chain: tuple[HostEndpointSpec, ...]
    role_chains: dict[str, tuple[HostEndpointSpec, ...]] = field(default_factory=dict)
    deterministic_author_slot_rotation: bool = False

    def chain_for_role(self, role: str, *, card_index: int = 0) -> tuple[HostEndpointSpec, ...]:
        rkey = role.strip().lower()
        if rkey in {"author", "author_revise"} and self.deterministic_author_slot_rotation:
            base = list(self.role_chains.get("author") or self.role_chains.get(rkey) or self.default_chain)
            if len(base) >= 2 and (card_index % len(base)) != 0:
                shift = card_index % len(base)
                base = base[shift:] + base[:shift]
            if not self.allow_cross_pool_failover:
                return (base[0],)
            return tuple(base)

        chain = self.role_chains.get(rkey)
        if not chain and rkey in {"task_lead", "task_lead_reconcile"}:
            chain = self.role_chains.get("task_lead")
        if not chain and rkey in {"author", "author_revise"}:
            chain = self.role_chains.get("author")
        if not chain and rkey in {"independent_reviewer", "reviewer"}:
            chain = self.role_chains.get("independent_reviewer")
        selected = chain or self.default_chain
        if not self.allow_cross_pool_failover:
            return (selected[0],)
        return tuple(selected)

    def to_frozen_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "allow_cross_pool_failover": self.allow_cross_pool_failover,
            "deterministic_author_slot_rotation": self.deterministic_author_slot_rotation,
            "default_chain": [e.to_frozen_dict() for e in self.default_chain],
            "role_chains": {
                k: [e.to_frozen_dict() for e in v] for k, v in sorted(self.role_chains.items())
            },
        }


def resolve_routing_config(
    *,
    routing_profile: str | None = None,
    routing_config_path: Path | None = None,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
    allow_astra: bool = False,
) -> RoleRoutingConfig:
    """Resolve explicit routing config from JSON file, named profile, `--cli-harness`, or `--host-cmd`."""
    if routing_config_path is not None:
        raw = json.loads(Path(routing_config_path).read_text(encoding="utf-8"))
        default_chain = tuple(HostEndpointSpec(**item) for item in (raw.get("default_chain") or []))
        if not default_chain:
            raise ValueError("routing_config JSON must define non-empty `default_chain`")
        role_chains = {
            str(role): tuple(HostEndpointSpec(**item) for item in items)
            for role, items in (raw.get("role_chains") or {}).items()
        }
        return RoleRoutingConfig(
            profile_name=str(raw.get("profile_name") or Path(routing_config_path).stem),
            allow_cross_pool_failover=bool(raw.get("allow_cross_pool_failover", False)),
            default_chain=default_chain,
            role_chains=role_chains,
            deterministic_author_slot_rotation=bool(raw.get("deterministic_author_slot_rotation", False)),
        )

    if host_cmd and host_cmd.strip():
        ep = HostEndpointSpec(
            harness="custom_cmd",
            model="custom-host",
            effort=None,
            billing_mode="subscription",
            custom_template=host_cmd.strip(),
            allow_astra=allow_astra,
            pool_id="custom_cmd",
        )
        return RoleRoutingConfig(
            profile_name="custom_cmd",
            allow_cross_pool_failover=False,
            default_chain=(ep,),
        )

    if routing_profile and routing_profile.strip():
        prof = routing_profile.strip().lower()
        codex_ep = HostEndpointSpec(
            harness="codex",
            model=DEFAULT_CODEX_MODEL,
            effort=DEFAULT_CODEX_EFFORT,
            billing_mode="subscription",
            allow_astra=allow_astra,
            pool_id="codex-sub-sol",
        )
        dsh_ep = HostEndpointSpec(
            harness="dsh",
            model=DEFAULT_DSH_MODEL,
            effort=DEFAULT_DSH_EFFORT,
            billing_mode="subscription",
            pool_id="dsh-cluster",
        )
        devin_ep = HostEndpointSpec(
            harness="devin",
            model=DEFAULT_DEVIN_MODEL,
            effort=None,
            billing_mode="subscription",
            pool_id="devin-pro",
        )
        gemini_ep = HostEndpointSpec(
            harness="gemini",
            model=DEFAULT_GEMINI_MODEL,
            effort=None,
            billing_mode="subscription",
            pool_id="gemini-cli",
        )
        grant_rev_ep = HostEndpointSpec(
            harness="openai_responses_reviewer",
            model=DEFAULT_CODEX_MODEL,
            effort="high",
            billing_mode="grant_api",
            allow_astra=allow_astra,
            pool_id="openai-grant-review",
        )
        codex_rev_ep = HostEndpointSpec(
            harness="codex",
            model=DEFAULT_CODEX_MODEL,
            effort="high",
            billing_mode="subscription",
            allow_astra=allow_astra,
            pool_id="codex-sub-sol-review",
        )
        if prof == "homo-codex":
            return RoleRoutingConfig(profile_name="homo-codex", allow_cross_pool_failover=False, default_chain=(codex_ep,))
        if prof == "homo-dsh":
            return RoleRoutingConfig(profile_name="homo-dsh", allow_cross_pool_failover=False, default_chain=(dsh_ep,))
        if prof == "homo-gemini":
            return RoleRoutingConfig(profile_name="homo-gemini", allow_cross_pool_failover=False, default_chain=(gemini_ep,))
        if prof == "wb-production":
            return RoleRoutingConfig(
                profile_name="wb-production",
                allow_cross_pool_failover=True,
                deterministic_author_slot_rotation=True,
                default_chain=(codex_ep,),
                role_chains={
                    "task_lead": (codex_ep,),
                    "task_lead_reconcile": (codex_ep,),
                    "author": (dsh_ep, devin_ep),
                    "author_revise": (dsh_ep, devin_ep),
                    "independent_reviewer": (grant_rev_ep, codex_rev_ep),
                },
            )
        if prof == "wb-codex-devin":
            return RoleRoutingConfig(
                profile_name="wb-codex-devin",
                allow_cross_pool_failover=False,
                default_chain=(codex_ep,),
                role_chains={
                    "task_lead": (codex_ep,),
                    "task_lead_reconcile": (codex_ep,),
                    "author": (devin_ep,),
                    "author_revise": (devin_ep,),
                    "independent_reviewer": (codex_rev_ep,),
                },
            )
        raise ValueError(
            f"Unknown routing_profile {routing_profile!r}; expected one of "
            "['homo-codex', 'homo-dsh', 'homo-gemini', 'wb-production', 'wb-codex-devin']."
        )

    if cli_harness and cli_harness.strip():
        h = cli_harness.strip().lower()
        ep = HostEndpointSpec(
            harness=h,
            billing_mode="subscription",
            allow_astra=allow_astra,
            pool_id=f"cli-{h}",
        )
        return RoleRoutingConfig(
            profile_name=f"homo-{h}",
            allow_cross_pool_failover=False,
            default_chain=(ep,),
        )

    raise ValueError("Agent paradigms require --routing-profile, --routing-config, --host-cmd, or --cli-harness.")


class StageBudgetEnvelope:
    """Thread-safe stage resource ledger defaulting to unbounded natural completion (4h anti-deadlock fuse)."""

    def __init__(
        self,
        *,
        max_wall_seconds: int = DEFAULT_ANTI_DEADLOCK_WALL_SECONDS,
        max_cumulative_agent_seconds: float | None = None,
        max_stage_tokens: int | None = None,
        max_concurrency: int = 4,
    ) -> None:
        self.max_wall_seconds = max(1, int(max_wall_seconds))
        self.max_cumulative_agent_seconds = (
            float(max_cumulative_agent_seconds) if max_cumulative_agent_seconds is not None else None
        )
        self.max_stage_tokens = int(max_stage_tokens) if max_stage_tokens is not None else None
        self.max_concurrency = max(1, int(max_concurrency))
        self.start_monotonic = time.monotonic()
        self.used_agent_seconds = 0.0
        self.used_tokens = 0
        self.sessions_started = 0
        self._lock = threading.Lock()

    def allocate_timeout(self, *, parallel_workers: int = 1) -> int:
        with self._lock:
            elapsed_wall = time.monotonic() - self.start_monotonic
            rem_wall = self.max_wall_seconds - elapsed_wall
            if rem_wall <= 0.05:
                raise StageBudgetExhausted(
                    f"Anti-deadlock stage wall-clock fuse reached (rem_wall={rem_wall:.2f}s)."
                )
            if self.max_stage_tokens is not None and self.used_tokens >= self.max_stage_tokens:
                raise StageBudgetExhausted(
                    f"Stage token ceiling reached ({self.used_tokens}/{self.max_stage_tokens})."
                )
            if self.max_cumulative_agent_seconds is not None:
                rem_agent = self.max_cumulative_agent_seconds - self.used_agent_seconds
                if rem_agent <= 0.05:
                    raise StageBudgetExhausted(
                        f"Cumulative stage agent budget exhausted (rem_agent={rem_agent:.2f}s)."
                    )
                alloc = min(rem_wall, rem_agent / max(1, int(parallel_workers)))
            else:
                alloc = rem_wall
            self.sessions_started += 1
            return max(1, int(alloc)) if alloc >= 1.0 else 1

    def record_invocation(self, *, wall_seconds: float, tokens: int) -> None:
        with self._lock:
            self.used_agent_seconds += max(0.0, float(wall_seconds))
            self.used_tokens += max(0, int(tokens))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            elapsed_wall = time.monotonic() - self.start_monotonic
            return {
                "max_wall_seconds": self.max_wall_seconds,
                "max_cumulative_agent_seconds": self.max_cumulative_agent_seconds,
                "max_stage_tokens": self.max_stage_tokens,
                "max_concurrency": self.max_concurrency,
                "elapsed_wall_seconds": round(elapsed_wall, 4),
                "used_agent_seconds": round(self.used_agent_seconds, 4),
                "used_tokens": self.used_tokens,
                "sessions_started": self.sessions_started,
            }


def _collect_usage_from_node(node: Any, acc: dict[str, Any], seen_threads: set[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_usage_from_node(item, acc, seen_threads)
        return
    if not isinstance(node, dict):
        return

    tid = node.get("thread_id") or node.get("session_id") or node.get("sessionId") or node.get("subagent_id")
    if isinstance(tid, str) and tid.strip():
        seen_threads.add(tid.strip())

    ev_type = str(node.get("type") or node.get("event") or "").lower()
    tool_name = str(node.get("tool") or "").lower()
    item = node.get("item") if isinstance(node.get("item"), dict) else {}
    item_type = str(item.get("type") or "").lower()
    if (
        any(tok in ev_type for tok in ("subagent", "agent_spawn", "collab", "delegate"))
        or any(tok in item_type for tok in ("subagent", "collab", "agent"))
        or (ev_type == "tool_call" and "subagent" in tool_name)
    ):
        acc["subagent_events_counted"] += 1

    # Claude / OpenAI / Codex / DSH `usage` objects (snake_case & camelCase)
    usage = node.get("usage")
    if isinstance(usage, dict):
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("inputTokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or usage.get("outputTokens") or 0)
        cached = int(
            usage.get("cached_input_tokens")
            or usage.get("cache_read_input_tokens")
            or usage.get("cacheReadTokens")
            or 0
        )
        cache_write = int(usage.get("cacheWriteTokens") or usage.get("cache_creation_input_tokens") or 0)
        reasoning = int(
            usage.get("reasoning_output_tokens")
            or usage.get("reasoning_tokens")
            or usage.get("reasoningTokens")
            or usage.get("reasoningOutputTokens")
            or 0
        )
        tot = int(usage.get("total_tokens") or usage.get("totalTokens") or 0)
        if tot == 0 and (inp or out or reasoning or cached or cache_write):
            tot = inp + out + (cached if "inputTokens" in usage else 0) + (cache_write if "inputTokens" in usage else 0)
        acc["input_tokens"] += inp
        acc["output_tokens"] += out
        acc["cached_tokens"] += cached
        acc["reasoning_tokens"] += reasoning
        acc["total_tokens"] += tot

    # Gemini CLI `--output-format json` `stats.models.<name>.tokens`
    stats = node.get("stats")
    if isinstance(stats, dict) and isinstance(stats.get("models"), dict):
        for model_stats in stats["models"].values():
            if isinstance(model_stats, dict) and isinstance(model_stats.get("tokens"), dict):
                tk = model_stats["tokens"]
                inp = int(tk.get("prompt") or tk.get("input") or 0)
                out = int(tk.get("candidates") or tk.get("output") or 0)
                cached = int(tk.get("cached") or 0)
                thoughts = int(tk.get("thoughts") or 0)
                tot = int(tk.get("total") or 0) or (inp + out + thoughts)
                acc["input_tokens"] += inp
                acc["output_tokens"] += out
                acc["cached_tokens"] += cached
                acc["reasoning_tokens"] += thoughts
                acc["total_tokens"] += tot

    for ck in ("total_cost_usd", "cost_usd"):
        val = node.get(ck)
        if isinstance(val, (int, float)):
            acc["reported_cost_usd"] += float(val)
            acc["has_reported_cost"] = True

    for key, val in node.items():
        if key in {"usage", "stats"}:
            continue
        if isinstance(val, (dict, list)):
            _collect_usage_from_node(val, acc, seen_threads)


def parse_host_telemetry(
    *,
    stdout_text: str,
    stderr_text: str,
    export_file: Path | None = None,
    endpoint: HostEndpointSpec | None = None,
) -> dict[str, Any]:
    """Parse parent + subagent token/cost telemetry across Codex JSONL, DSH JSONL, Gemini JSON, Devin exports, and Claude JSON."""
    acc: dict[str, Any] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
        "subagent_events_counted": 0,
        "reported_cost_usd": 0.0,
        "has_reported_cost": False,
    }
    seen_threads: set[str] = set()
    parsed_any_json = False

    def _consume_blob(blob: str) -> None:
        nonlocal parsed_any_json
        txt = (blob or "").strip()
        if not txt:
            return
        try:
            doc = json.loads(txt)
            parsed_any_json = True
            _collect_usage_from_node(doc, acc, seen_threads)
            return
        except ValueError:
            pass
        for line in txt.splitlines():
            line_s = line.strip()
            if not line_s or not (line_s.startswith("{") or line_s.startswith("[")):
                continue
            try:
                doc = json.loads(line_s)
                parsed_any_json = True
                _collect_usage_from_node(doc, acc, seen_threads)
            except ValueError:
                continue

    _consume_blob(stdout_text)
    _consume_blob(stderr_text)
    if export_file is not None and export_file.is_file():
        try:
            _consume_blob(export_file.read_text(encoding="utf-8"))
        except OSError:
            pass

    if acc["total_tokens"] == 0:
        for blob in (stdout_text, stderr_text):
            for m in re.finditer(r'"total_tokens"\s*:\s*(\d+)', blob or ""):
                acc["total_tokens"] += int(m.group(1))
        if acc["total_tokens"] == 0 and (acc["input_tokens"] or acc["output_tokens"]):
            acc["total_tokens"] = acc["input_tokens"] + acc["output_tokens"]

    if len(seen_threads) > 1:
        acc["subagent_events_counted"] = max(acc["subagent_events_counted"], len(seen_threads) - 1)

    total_tok = int(acc["total_tokens"])
    rate = float(endpoint.api_rate_per_1m_tokens_usd) if (endpoint and endpoint.api_rate_per_1m_tokens_usd) else 4.0
    api_equiv = round(
        acc["reported_cost_usd"] if acc["has_reported_cost"] else (total_tok / 1_000_000.0) * rate,
        6,
    )
    billing_mode = endpoint.billing_mode if endpoint else "subscription"
    actual_billed = round(api_equiv if billing_mode == "metered_api" else 0.0, 6)

    return {
        "total_tokens": total_tok,
        "input_tokens": int(acc["input_tokens"]),
        "output_tokens": int(acc["output_tokens"]),
        "cached_tokens": int(acc["cached_tokens"]),
        "reasoning_tokens": int(acc["reasoning_tokens"]),
        "subagent_events_counted": int(acc["subagent_events_counted"]),
        "telemetry_complete": total_tok > 0,
        "parsed_structured_json": parsed_any_json,
        "billing_mode": billing_mode,
        "actual_billed_usd": actual_billed,
        "api_equivalent_usd": api_equiv,
    }


def run_openai_responses_readonly_reviewer(
    *,
    endpoint: HostEndpointSpec,
    workspace_dir: Path,
    clean_packet_path: Path,
    verdict_file: Path,
    prompt_text: str,
    timeout_seconds: int = 300,
    max_tool_turns: int = 12,
    cancel_event: threading.Event | None = None,
    http_transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute read-only OpenAI grant/API scientific reviewer over frozen CoT-stripped candidate packet."""
    t0 = time.monotonic()
    api_key = os.environ.get(endpoint.api_key_env, "").strip()
    if not api_key and http_transport is None:
        dt = round(time.monotonic() - t0, 4)
        return {
            "returncode": 2,
            "timed_out": False,
            "wall_time_seconds": dt,
            "stdout": "",
            "stderr": f"Missing {endpoint.api_key_env} for {endpoint.pool_id}",
            **parse_host_telemetry(stdout_text="", stderr_text="", endpoint=endpoint),
        }

    db_dir = workspace_dir / "db"
    corpus_dir = workspace_dir / "corpus"
    toolbox = JudgeToolbox(
        corpus_dir=corpus_dir,
        db_before_dir=db_dir,
        db_after_dir=db_dir,
        programmatic_pack={},
        delta_scan={},
    )
    readonly_names = {
        "list_corpus_docs",
        "get_corpus_toc",
        "search_corpus",
        "read_corpus_page",
        "search_db",
        "get_db_entity",
        "trace_dependencies",
        "calculate",
    }
    tools = [t for t in toolbox.tool_schemas() if (t.get("function") or {}).get("name") in readonly_names]
    packet_txt = clean_packet_path.read_text(encoding="utf-8") if clean_packet_path.is_file() else "{}"
    base_url = (endpoint.api_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key or 'mock-grant-token'}",
    }
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are an independent read-only LCI scientific reviewer. "
                "Verify physical balances, units, source [Page N] groundedness, and database compatibility using only read tools. "
                "Return ONLY JSON: {\"verdict\": \"pass\"|\"needs_revision\"|\"blocked\", \"summary\": \"...\", \"blocking_findings\": [...]}"
            ),
        },
        {"role": "user", "content": f"{prompt_text}\n\nCoT-stripped Candidate Packet:\n```json\n{packet_txt}\n```"},
    ]

    total_inp = 0
    total_out = 0
    total_tok = 0
    last_content = ""
    try:
        for _turn in range(max_tool_turns):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Reviewer cancelled")
            if (time.monotonic() - t0) > timeout_seconds:
                raise TimeoutError("openai_responses_reviewer timeout exceeded")
            body = {
                "model": endpoint.model,
                "temperature": 0.0,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
            }
            if http_transport is not None:
                resp = http_transport(url, headers, body)
            else:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=min(120, max(10, int(timeout_seconds)))) as r:
                    resp = json.loads(r.read().decode("utf-8"))

            usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
            inp = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            out = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            tot = int(usage.get("total_tokens") or 0) or (inp + out)
            total_inp += inp
            total_out += out
            total_tok += tot

            msg = ((resp.get("choices") or [{}])[0].get("message") or {})
            tcalls = msg.get("tool_calls") or []
            if tcalls:
                messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tcalls})
                for tc in tcalls:
                    fn = tc.get("function") or {}
                    tname = str(fn.get("name") or "")
                    raw_args = fn.get("arguments")
                    parsed_args = (
                        raw_args
                        if isinstance(raw_args, dict)
                        else (json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else {})
                    )
                    out_payload = (
                        toolbox.dispatch_tool(tname, parsed_args)
                        if tname in readonly_names
                        else {"error": f"Write or unauthorized tool {tname!r} denied"}
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id") or tname,
                            "content": json.dumps(out_payload, ensure_ascii=False),
                        }
                    )
                continue

            last_content = str(msg.get("content") or "")
            break
    except TimeoutError as exc:
        dt = round(time.monotonic() - t0, 4)
        tel_blob = json.dumps({"usage": {"input_tokens": total_inp, "output_tokens": total_out, "total_tokens": total_tok}})
        return {
            "returncode": 124,
            "timed_out": True,
            "wall_time_seconds": dt,
            "stdout": last_content,
            "stderr": str(exc),
            **parse_host_telemetry(stdout_text=tel_blob, stderr_text="", endpoint=endpoint),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
        dt = round(time.monotonic() - t0, 4)
        tel_blob = json.dumps({"usage": {"input_tokens": total_inp, "output_tokens": total_out, "total_tokens": total_tok}})
        return {
            "returncode": 1,
            "timed_out": False,
            "wall_time_seconds": dt,
            "stdout": last_content,
            "stderr": f"{type(exc).__name__}: {exc}",
            **parse_host_telemetry(stdout_text=tel_blob, stderr_text="", endpoint=endpoint),
        }

    verdict_file.parent.mkdir(parents=True, exist_ok=True)
    verdict_file.write_text(last_content, encoding="utf-8")
    dt = round(time.monotonic() - t0, 4)
    tel_blob = json.dumps({"usage": {"input_tokens": total_inp, "output_tokens": total_out, "total_tokens": total_tok}})
    return {
        "returncode": 0,
        "timed_out": False,
        "wall_time_seconds": dt,
        "stdout": last_content,
        "stderr": "",
        **parse_host_telemetry(stdout_text=tel_blob, stderr_text="", endpoint=endpoint),
    }


__all__ = [
    "DEFAULT_CODEX_EFFORT",
    "DEFAULT_CODEX_MODEL",
    "DEFAULT_DEVIN_MODEL",
    "DEFAULT_DSH_EFFORT",
    "DEFAULT_DSH_MODEL",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_ANTI_DEADLOCK_WALL_SECONDS",
    "HostEndpointSpec",
    "RoleRoutingConfig",
    "SUPPORTED_HARNESSES",
    "StageBudgetEnvelope",
    "StageBudgetExhausted",
    "build_host_command",
    "discover_all_harnesses",
    "discover_cli_binary",
    "parse_host_telemetry",
    "resolve_routing_config",
    "run_openai_responses_readonly_reviewer",
]
