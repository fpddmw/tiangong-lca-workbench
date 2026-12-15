"""Native host execution, stage budgets, and optional transaction gates."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import threading
import time
from typing import Any

from . import REPO_ROOT
from .cli_commit import _read_gate_mode, commit_staged_changeset
from .evidence_seal import SEALED_MANIFEST_NAME, seal_submission_evidence
from .paradigm_configs import scientific_feedback_enabled, tiangong_tools_enabled
from .runtime.research_proxy import NetworkPolicy, ResearchProxy
from .tool_boundary import scientific_queue
from .workspace_assets import TIANGONG_WORKFLOW_SKILLS

VALID_NETWORK_MODES = frozenset({"offline", "research_proxy"})


def _validate_network_mode(network_mode: str) -> str:
    mode = (network_mode or "offline").strip().lower()
    if mode not in VALID_NETWORK_MODES:
        raise ValueError(f"Unsupported network_mode {network_mode!r}; expected one of {sorted(VALID_NETWORK_MODES)}")
    return mode

_HOST_ONLY_LCI_MODULES: tuple[str, ...] = (
    "lci_bench/calibration_suite.py",
    "lci_bench/causal_arms.py",
    "lci_bench/clean_intake.py",
    "lci_bench/cli_tools.py",
    "lci_bench/deterministic_repair.py",
    "lci_bench/evaluator_core.py",
    "lci_bench/evidence_seal.py",
    "lci_bench/experiment_runner.py",
    "lci_bench/frozen_review_study.py",
    "lci_bench/g1_g4_evaluator.py",
    "lci_bench/host_routing.py",
    "lci_bench/joint_delivery.py",
    "lci_bench/judge_backends.py",
    "lci_bench/lcia_regression.py",
    "lci_bench/method_drivers.py",
    "lci_bench/offline_references.py",
    "lci_bench/official_cli.py",
    "lci_bench/programmatic_checks.py",
    "lci_bench/receipts.py",
    "lci_bench/release.py",
    "lci_bench/commission.py",
    "lci_bench/allocated_delivery.py",
    "lci_bench/use_checks.py",
    "lci_bench/use_replay.py",
    "lci_bench/work_orders.py",
    "lci_bench/scientific_judge.py",
    "lci_bench/state_gate.py",
    "lci_bench/timeline_checkpoints.py",
    "lci_bench/tool_boundary.py",
    "lci_bench/workspace_assets.py",
    "lci_bench/runtime/research_proxy.py",
    "lci_bench/checks/cli_guard.py",
    "lci_bench/checks/content_hygiene.py",
    "lci_bench/checks/evidence_pages.py",
    "lci_bench/checks/flow_registry.py",
    "lci_bench/checks/projection.py",
    "lci_bench/checks/science_probe.py",
    "lci_bench/__pycache__",
    "lci_bench/checks/__pycache__",
)
from .host_routing import (
    HostEndpointSpec,
    RoleRoutingConfig,
    StageBudgetEnvelope,
    StageBudgetExhausted,
    build_host_command,
    parse_host_telemetry,
    resolve_routing_config,
    run_openai_responses_readonly_reviewer,
)
from .review_gate import freeze_review_packet, parse_reviewer_verdict
from .runtime.sandbox import run_cli_in_os_sandbox
from .schemas import atomic_write_json
from .state_gate import check_state_closure
from .timeline_checkpoints import StageTimelineRecorder


def resolve_host_cmd_template(
    *,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
) -> str:
    """Backward-compatible wrapper resolving a single CLI command template."""
    rcfg = resolve_routing_config(host_cmd=host_cmd, cli_harness=cli_harness)
    return build_host_command(rcfg.default_chain[0])


_BENCHMARK_CLI_NOTE = (
    "python3 -m lci_bench.cli_corpus --stage-root . --help\n"
    "python3 -m lci_bench.cli_db --stage-root . check-closure\n"
    ".venv/bin/tiangong-lca --help\n"
)


def _is_decline_only_manifest(doc: Any) -> bool:
    """Return True when a valid submission manifest declares ONLY declines/abstentions."""
    from .schemas import validate_submission_manifest

    if not isinstance(doc, dict) or validate_submission_manifest(doc):
        return False
    targets = doc.get("targets")
    if doc.get("abstentions") and not targets:
        return True
    if isinstance(targets, list) and len(targets) > 0:
        return all(
            isinstance(entry, dict)
            and str(entry.get("action") or entry.get("status") or "").strip().lower() == "decline"
            for entry in targets
        )
    return False


def _staged_dataset_files(staging_dir: Path) -> list[Path]:
    if not staging_dir.is_dir():
        return []
    return sorted(p for p in staging_dir.rglob("*.json") if p.is_file())


def _strip_io_fields(invocations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in inv.items() if k not in {"stdout", "stderr"}} for inv in invocations]


def _parse_cli_reviewer_verdict(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    doc = json.loads(fence.group(1) if fence else text)
    if isinstance(doc, dict) and isinstance(doc.get("blocking_findings"), list):
        doc = dict(doc)
        doc["blocking_findings"] = [
            {"code": "review_finding", "detail": item} if isinstance(item, str) else item
            for item in doc["blocking_findings"]
        ]
    return parse_reviewer_verdict(doc)


def _invoke_cli_session(
    *,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    workspace_dir: Path,
    control_dir: Path,
    role: str,
    session_id: str,
    prompt_text: str,
    prompt_file: Path,
    writable_roots: tuple[Path, ...],
    write_denied_paths: tuple[Path, ...] = (),
    read_denied_paths: tuple[Path, ...] = (),
    cancel_event: threading.Event | None = None,
    parallel_workers: int = 1,
    card_index: int = 0,
    subagent_policy: str = "default",
    extra_format: dict[str, str] | None = None,
    extra_env: dict[str, str] | None = None,
    allow_degraded_sandbox: bool = False,
    workspace_reads: tuple[Path, ...] | None = None,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    """Run one context-isolated CLI/API role session inside OS Seatbelt confinement with shared budget."""
    network_mode = _validate_network_mode(network_mode)
    if network_mode == "research_proxy" and research_proxy is None:
        raise ValueError("network_mode='research_proxy' requires a running ResearchProxy instance")
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    if role != "independent_reviewer":
        inherited = [workspace_dir / "AGENTS.md", workspace_dir / "STAGE_PROMPT.md"]
        prompt_text = "\n\n".join(
            [text for path in inherited if path.is_file() and (text := path.read_text()) not in prompt_text] + [prompt_text]
        )
    prompt_file.write_text(prompt_text, encoding="utf-8")

    logs_dir = control_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    chain = routing_config.chain_for_role(role, card_index=card_index)
    attempts: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None
    recorder = getattr(budget_envelope, "timeline_recorder", None)
    attempt_idx = 0
    cum_wall = 0.0
    cum_tokens = 0
    cum_input = 0
    cum_output = 0
    cum_reasoning = 0
    cum_cached = 0
    cum_subagent = 0
    cum_billed = 0.0
    cum_api_equiv = 0.0

    for ep_idx, base_ep in enumerate(chain):
        eff_policy = subagent_policy if subagent_policy != "default" else base_ep.subagent_policy
        ep = base_ep.with_subagent_policy(eff_policy)
        has_backup_endpoint = routing_config.allow_cross_pool_failover and (ep_idx + 1 < len(chain))
        max_same_endpoint_retries = 0 if has_backup_endpoint else 2

        for retry_num in range(max_same_endpoint_retries + 1):
            attempt_idx += 1
            stdout_log_path = logs_dir / f"{session_id}_{role}_a{attempt_idx}.stdout.log"
            stderr_log_path = logs_dir / f"{session_id}_{role}_a{attempt_idx}.stderr.log"
            archived_export_file = logs_dir / f"{session_id}_{role}_a{attempt_idx}.export.json"
            export_tmp_dir = Path(tempfile.mkdtemp(prefix="lci_bench_export_", dir="/tmp"))
            live_export_file = export_tmp_dir / f"{session_id}_{role}_a{attempt_idx}.export.json"
            attempt_session_key = f"{session_id}__a{attempt_idx}"

            try:
                session_timeout = budget_envelope.allocate_timeout(parallel_workers=parallel_workers)
            except StageBudgetExhausted as exc:
                shutil.rmtree(export_tmp_dir, ignore_errors=True)
                return {
                    "session_id": session_id,
                    "role": role,
                    "returncode": 124,
                    "timed_out": True,
                    "budget_exhausted": True,
                    "wall_time_seconds": round(cum_wall, 4),
                    "tokens": cum_tokens,
                    "input_tokens": cum_input,
                    "output_tokens": cum_output,
                    "reasoning_tokens": cum_reasoning,
                    "cached_tokens": cum_cached,
                    "subagent_events_counted": cum_subagent,
                    "telemetry_complete": False,
                    "billing_mode": ep.billing_mode,
                    "actual_billed_usd": round(cum_billed, 6),
                    "api_equivalent_usd": round(cum_api_equiv, 6),
                    "cost_usd": round(cum_api_equiv, 6),
                    "pool_id": ep.pool_id,
                    "harness": ep.harness,
                    "model": ep.model,
                    "effort": ep.effort,
                    "subagent_policy": eff_policy,
                    "attempts": attempts,
                    "stdout": "",
                    "stderr": str(exc),
                }

            try:
                if recorder is not None:
                    recorder.mark_session_start(
                        session_id=attempt_session_key,
                        role=role,
                        stdout_path=stdout_log_path,
                        stderr_path=stderr_log_path,
                        export_file=live_export_file,
                        endpoint=ep,
                    )

                t0 = time.monotonic()
                timed_out = False
                rc = 1
                stdout_text = ""
                stderr_text = ""
                parsed_tel: dict[str, Any] | None = None

                if ep.harness == "openai_responses_reviewer":
                    clean_pkt = Path(str((extra_format or {}).get("packet_file") or ""))
                    verdict_out = Path(str((extra_format or {}).get("verdict_file") or (writable_roots[0] / "verdict.json")))
                    res_api = run_openai_responses_readonly_reviewer(
                        endpoint=ep,
                        workspace_dir=workspace_dir,
                        clean_packet_path=clean_pkt,
                        verdict_file=verdict_out,
                        prompt_text=prompt_text,
                        timeout_seconds=session_timeout,
                    )
                    rc = int(res_api["returncode"])
                    timed_out = bool(res_api["timed_out"])
                    dt = float(res_api["wall_time_seconds"])
                    stdout_text = str(res_api.get("stdout") or "")
                    stderr_text = str(res_api.get("stderr") or "")
                    parsed_tel = res_api
                else:
                    try:
                        cmd_tmpl = build_host_command(ep, subagent_policy=eff_policy)
                        fmt_vars = {
                            "stage_dir": str(workspace_dir),
                            "workspace_dir": str(workspace_dir),
                            "prompt_file": str(prompt_file),
                            "export_file": str(live_export_file),
                            "role": role,
                            "session_id": session_id,
                            "writable_dir": str(writable_roots[0]),
                            "review_dir": str(writable_roots[0]),
                            "packet_file": str((extra_format or {}).get("packet_file", "")),
                            "verdict_file": str((extra_format or {}).get("verdict_file", "")),
                            "paradigm": str((extra_format or {}).get("paradigm", "")),
                            "card_id": str((extra_format or {}).get("card_id", "")),
                            "card_staging_dir": str((extra_format or {}).get("card_staging_dir", "")),
                        }
                        if extra_format:
                            fmt_vars.update(extra_format)
                        if ep.harness != "custom_cmd":
                            for key in ("prompt_file", "export_file"):
                                fmt_vars[key] = shlex.quote(fmt_vars[key])
                        formatted_cmd = cmd_tmpl.format(**fmt_vars)

                        env_map = {
                            "LCI_BENCH_ROLE": role,
                            "LCI_BENCH_SESSION_ID": session_id,
                            "LCI_BENCH_PROMPT_FILE": str(prompt_file),
                            "LCI_BENCH_POOL_ID": ep.pool_id,
                            "LCI_BENCH_HARNESS": ep.harness,
                            "LCI_BENCH_MODEL": ep.model,
                            **(extra_env or {}),
                        }
                        import subprocess

                        try:
                            author = role != "independent_reviewer"
                            author_private = (workspace_dir / ".review",) if author else ()
                            immutable = tuple(workspace_dir / name for name in (
                                ".bench_mode.json", ".control", ".toolchain", ".venv", "tools", "AGENTS.md",
                                "STAGE_PROMPT.md", "STAGE_TASK.json", "public_goal.json", "pre_revision_candidates",
                                "db_baseline", ".agents", "docs", "schemas", "skills", "corpus",
                            ))
                            gated_db = (workspace_dir / "db",) if author and any(_read_gate_mode(workspace_dir)) else ()
                            env_map.update(LCI_BENCH_WORKSPACE=str(workspace_dir),
                                           LCI_BENCH_OFFLINE_DB_DIR=str(workspace_dir / "db"))
                            tools_enabled = tiangong_tools_enabled(workspace_dir)
                            feedback_enabled = scientific_feedback_enabled(workspace_dir)
                            host_internal_denied = (*(REPO_ROOT / rel for rel in _HOST_ONLY_LCI_MODULES), REPO_ROOT / "domain")
                            unavailable_tools = host_internal_denied if tools_enabled else (
                                *host_internal_denied,
                                REPO_ROOT / "tools/ts",
                                REPO_ROOT / "tools/skill_cli",
                                REPO_ROOT / "installation",
                            )
                            if tools_enabled and not feedback_enabled:
                                unavailable_tools = (
                                    *unavailable_tools,
                                    REPO_ROOT / "tools/ts/src/closure.ts",
                                    REPO_ROOT / "tools/ts/src/projection.ts",
                                    REPO_ROOT / "tools/ts/src/joint-account.ts",
                                )
                            installed_cli = shutil.which("tiangong-lca") if not tools_enabled else None
                            if installed_cli:
                                unavailable_tools += (Path(installed_cli),)
                            queue_scope = (scientific_queue(workspace_dir, control_dir=control_dir)
                                           if author and tools_enabled else nullcontext((None, None)))
                            sandbox_deny_network = False
                            sandbox_loopback_ports: tuple[int, ...] = ()
                            if network_mode == "research_proxy":
                                assert research_proxy is not None
                                research_proxy.set_session_context(
                                    session_id=attempt_session_key,
                                    role=role,
                                    active_harness=ep.harness,
                                )
                                env_map.update(research_proxy.proxy_env())
                                sandbox_deny_network = True
                                sandbox_loopback_ports = (research_proxy.port,)
                            with queue_scope as (queue, private):
                                if queue is not None:
                                    env_map["LCI_BENCH_COMMAND_QUEUE"] = str(queue)
                                proc = run_cli_in_os_sandbox(
                                    formatted_cmd,
                                    cwd=workspace_dir,
                                    writable_roots=(*writable_roots, export_tmp_dir) if not author else writable_roots,
                                    control_dir=control_dir,
                                    write_denied_paths=write_denied_paths + immutable + gated_db,
                                    extra_denied=read_denied_paths + ((private,) if private else ()) + author_private + unavailable_tools,
                                    deny_network=sandbox_deny_network,
                                    allow_loopback_ports=sandbox_loopback_ports,
                                    cancel_event=cancel_event,
                                    shell=True,
                                    extra_env=env_map,
                                    workspace_reads=workspace_reads,
                                    pythonpath_entries=(workspace_dir, REPO_ROOT),
                                    timeout_seconds=session_timeout,
                                    allow_degraded=allow_degraded_sandbox,
                                    live_stdout_path=stdout_log_path,
                                    live_stderr_path=stderr_log_path,
                                )
                            rc = proc.returncode
                            stdout_text = proc.stdout or ""
                            stderr_text = proc.stderr or ""
                        except subprocess.TimeoutExpired as exc:
                            timed_out = True
                            rc = 124
                            raw_out = exc.stdout
                            raw_err = exc.stderr
                            stdout_text = (
                                raw_out.decode("utf-8", errors="replace")
                                if isinstance(raw_out, (bytes, bytearray))
                                else (raw_out if isinstance(raw_out, str) else "")
                            )
                            err_prefix = (
                                raw_err.decode("utf-8", errors="replace")
                                if isinstance(raw_err, (bytes, bytearray))
                                else (raw_err if isinstance(raw_err, str) else "")
                            )
                            stderr_text = err_prefix + "\nTimeoutExpired"
                    except Exception as exc:
                        rc = 1
                        stdout_text = ""
                        stderr_text = f"{type(exc).__name__}: {exc}"
                    dt = round(time.monotonic() - t0, 4)

                tel = parsed_tel or parse_host_telemetry(
                    stdout_text=stdout_text,
                    stderr_text=stderr_text,
                    export_file=live_export_file,
                    endpoint=ep,
                )
            finally:
                if live_export_file.is_file():
                    try:
                        shutil.copy2(live_export_file, archived_export_file)
                    except OSError:
                        pass
                shutil.rmtree(export_tmp_dir, ignore_errors=True)
            budget_envelope.record_invocation(wall_seconds=dt, tokens=int(tel["total_tokens"]))

            stdout_log_path.write_text(stdout_text, encoding="utf-8")
            stderr_log_path.write_text(stderr_text, encoding="utf-8")

            if recorder is not None:
                recorder.mark_session_end(
                    session_id=attempt_session_key,
                    wall_seconds=dt,
                    final_telemetry=tel,
                )
                recorder.record_point(trigger=f"session_end:{role}", force_snapshot=False)

            cum_wall = round(cum_wall + dt, 4)
            cum_tokens += int(tel["total_tokens"])
            cum_input += int(tel["input_tokens"])
            cum_output += int(tel["output_tokens"])
            cum_reasoning += int(tel["reasoning_tokens"])
            cum_cached += int(tel["cached_tokens"])
            cum_subagent += int(tel["subagent_events_counted"])
            cum_billed = round(cum_billed + float(tel["actual_billed_usd"]), 6)
            cum_api_equiv = round(cum_api_equiv + float(tel["api_equivalent_usd"]), 6)

            attempts.append(
                {
                    "attempt": attempt_idx,
                    "pool_id": ep.pool_id,
                    "harness": ep.harness,
                    "model": ep.model,
                    "effort": ep.effort,
                    "billing_mode": ep.billing_mode,
                    "returncode": rc,
                    "timed_out": timed_out,
                    "wall_time_seconds": dt,
                    "tokens": int(tel["total_tokens"]),
                    "telemetry_complete": bool(tel["telemetry_complete"]),
                    "actual_billed_usd": float(tel["actual_billed_usd"]),
                    "api_equivalent_usd": float(tel["api_equivalent_usd"]),
                }
            )

            last_result = {
                "session_id": session_id,
                "role": role,
                "returncode": rc,
                "timed_out": timed_out,
                "budget_exhausted": timed_out,
                "wall_time_seconds": cum_wall,
                "tokens": cum_tokens,
                "input_tokens": cum_input,
                "output_tokens": cum_output,
                "reasoning_tokens": cum_reasoning,
                "cached_tokens": cum_cached,
                "subagent_events_counted": cum_subagent,
                "telemetry_complete": bool(tel["telemetry_complete"]),
                "billing_mode": ep.billing_mode,
                "actual_billed_usd": cum_billed,
                "api_equivalent_usd": cum_api_equiv,
                "cost_usd": cum_api_equiv,
                "pool_id": ep.pool_id,
                "harness": ep.harness,
                "model": ep.model,
                "effort": ep.effort,
                "subagent_policy": eff_policy,
                "attempts": attempts,
                "stdout": stdout_text,
                "stderr": stderr_text,
            }

            transport_failure = bool(re.search(
                r"rate.limit|connection (?:reset|refused)|network is unreachable|service unavailable|"
                r"malformed server-sent event|PI_AI_ERROR|ECONNRESET|ETIMEDOUT|socket hang up|"
                r"upstream stalled|proxy timeout|dsh:\s*TIMEOUT|Missing\s+[A-Z0-9_]+_API_KEY|"
                r"(?:HTTP(?: Error)?|status(?: code)?)\s*[:=]?\s*(?:429|50[234])\b",
                f"{stderr_text}\n{stdout_text[-2000:]}",
                re.IGNORECASE,
            ))
            if rc == 0 or not transport_failure or timed_out or (cancel_event and cancel_event.is_set()):
                assert last_result is not None
                return last_result

            if retry_num < max_same_endpoint_retries:
                if ep.harness != "custom_cmd":
                    backoff_s = 5.0 * (retry_num + 1)
                    if cancel_event is not None:
                        if cancel_event.wait(timeout=backoff_s):
                            return last_result
                    else:
                        time.sleep(backoff_s)
                continue
            break

        if not has_backup_endpoint:
            break

    assert last_result is not None
    return last_result


def _aggregate_invocations(
    invocations: list[dict[str, Any]],
    start_t: float,
    *,
    budget_envelope: StageBudgetEnvelope,
    routing_config: RoleRoutingConfig,
    spec: Any,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    total_tokens = sum(int(inv.get("tokens") or 0) for inv in invocations)
    input_tokens = sum(int(inv.get("input_tokens") or 0) for inv in invocations)
    output_tokens = sum(int(inv.get("output_tokens") or 0) for inv in invocations)
    reasoning_tokens = sum(int(inv.get("reasoning_tokens") or 0) for inv in invocations)
    cached_tokens = sum(int(inv.get("cached_tokens") or 0) for inv in invocations)
    subagent_events = sum(int(inv.get("subagent_events_counted") or 0) for inv in invocations)
    actual_billed = round(sum(float(inv.get("actual_billed_usd") or 0.0) for inv in invocations), 6)
    api_equiv = round(sum(float(inv.get("api_equivalent_usd") or 0.0) for inv in invocations), 6)
    all_complete = bool(invocations) and all(bool(inv.get("telemetry_complete")) for inv in invocations)
    failovers = sum(
        1
        for inv in invocations
        for a, b in zip(inv.get("attempts") or (), (inv.get("attempts") or ())[1:])
        if a.get("pool_id") != b.get("pool_id")
    )
    transport_retries = sum(
        1
        for inv in invocations
        for a, b in zip(inv.get("attempts") or (), (inv.get("attempts") or ())[1:])
        if a.get("pool_id") == b.get("pool_id")
    )

    return {
        "wall_time_seconds": round(time.monotonic() - start_t, 4),
        "total_tokens": total_tokens,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "cached_tokens": cached_tokens,
        "subagent_events_counted": subagent_events,
        "telemetry_complete": all_complete,
        "actual_billed_usd": actual_billed,
        "api_equivalent_usd": api_equiv,
        "cost_usd": api_equiv,
        "cli_sessions_count": len(invocations),
        "roles_executed": [inv["role"] for inv in invocations],
        "failover_count": failovers,
        "transport_retry_count": transport_retries,
        "budget_envelope": budget_envelope.snapshot(),
        "frozen_runtime_config": {
            "paradigm": spec.name,
            "paradigm_key": spec.key,
            **spec.workspace_capabilities,
            "allow_native_subagents": bool(spec.allow_native_subagents),
            "explicit_native_orchestrator": spec.key == "native_orchestrator",
            "network_policy": (
                {
                    "network_mode": "research_proxy",
                    "agent_session_model_api_allowed": True,
                    "agent_session_deny_network": True,
                    "loopback_proxy_only": True,
                    "science_tools_deny_network": True,
                    "sandbox_mode": "macos_seatbelt",
                    "provenance_log": "network_provenance.jsonl",
                    "proxy_stats": research_proxy.stats() if research_proxy is not None else None,
                    "disclosure": (
                        "Agent session executes under deny-network Seatbelt with loopback-only host ResearchProxy "
                        "(anti-leakage denylist, model API CONNECT passthrough, per-arm cache, provenance log); "
                        "science tools execute strictly under deny-network Seatbelt."
                    ),
                }
                if network_mode == "research_proxy"
                else {
                    "network_mode": "offline",
                    "agent_session_model_api_allowed": True,
                    "science_tools_deny_network": True,
                    "sandbox_mode": "macos_seatbelt",
                    "disclosure": "Agent harness requires upstream model API access; science tools execute strictly under deny-network Seatbelt.",
                }
            ),
            "routing": routing_config.to_frozen_dict(),
        },
    }


def _finalize_telemetry_gate(
    result: dict[str, Any],
    *,
    require_complete_telemetry: bool,
) -> dict[str, Any]:
    tel = result.get("telemetry") or {}
    if require_complete_telemetry and result.get("terminal_status") not in {"budget_exhausted", "infra_failed"}:
        if not tel.get("telemetry_complete", False):
            out = dict(result)
            out["exit_code"] = 1
            out["terminal_status"] = "infra_failed"
            out["error_code"] = "telemetry_incomplete"
            return out
    return result


def run_direct_autonomous(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    """DirectAutonomous / Strict-Single-Agent: single native CLI session."""
    t0 = time.monotonic()
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
    strict_single = not bool(spec.allow_native_subagents)
    sub_policy = "disabled" if strict_single else "default"
    mode_note = (
        f"\n## Execution Mode (`{spec.name}`)\n"
        + (
            "- Strict single-agent run: do NOT spawn or delegate to subagents.\n"
            if strict_single
            else "- Solve end-to-end autonomously in this workspace; native host subagents are permitted if desired.\n"
        )
        + "- For `candidate` commissions, validate staged datasets and commit locally via:\n"
        + "  `.venv/bin/lci-ws validate staging --json`\n"
        + "  `.venv/bin/lci-ws commit --json`\n"
        + "  (For `report`-only commissions, do not stage or commit datasets.)\n\n"
        + (
            ".venv/bin/lci-ws --help\n.venv/bin/tiangong-lca --help\n.venv/bin/tiangong-lci-tools --help\n"
            if spec.mount_tiangong_tools
            else ".venv/bin/lci-ws --help\n"
        )
    )
    inv = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="autonomous",
        session_id="s01",
        prompt_text=base_prompt + mode_note,
        prompt_file=workspace_dir / ".cli_prompts" / "01_autonomous.md",
        writable_roots=(workspace_dir,),
        subagent_policy=sub_policy,
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    tel = _aggregate_invocations(
        [inv],
        t0,
        budget_envelope=budget_envelope,
        routing_config=routing_config,
        spec=spec,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    infra_failed = inv["returncode"] != 0 and not inv["timed_out"]
    violations: list[dict[str, Any]] = []
    if strict_single and inv.get("subagent_events_counted", 0) > 0:
        violations.append(
            {
                "code": "strict_single_agent_subagent_violation",
                "detail": f"Observed {inv['subagent_events_counted']} subagent event(s) with allow_native_subagents=False.",
            }
        )
    return _finalize_telemetry_gate(
        {
            "exit_code": inv["returncode"],
            "terminal_status": "budget_exhausted" if inv["timed_out"] else ("infra_failed" if infra_failed else "completed"),
            "telemetry": tel,
            "blocking_findings": violations,
            "invocations": _strip_io_fields([inv]),
        },
        require_complete_telemetry=require_complete_telemetry,
    )


def run_native_orchestrator(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    """Native-Orchestrator: explicit official host multi-agent orchestration without Workbench domain gates."""
    t0 = time.monotonic()
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
    prompt = (
        base_prompt
        + "\n## Execution Mode (`Native-Orchestrator`)\n"
        + "- Use the host's official native orchestrator / subagent delegation to decompose coupled unit processes, "
        + "verify primary `[Page N]` evidence, run voluntary `python3 -m lci_bench.cli_db --stage-root . check-closure` checks, "
        + "and integrate results cleanly in `staging/`.\n"
        + "- Commit completed datasets via:\n"
        + "  `python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n\n"
        + _BENCHMARK_CLI_NOTE
    )
    inv = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="native_orchestrator",
        session_id="s01_orchestrator",
        prompt_text=prompt,
        prompt_file=workspace_dir / ".cli_prompts" / "01_native_orchestrator.md",
        writable_roots=(workspace_dir,),
        subagent_policy="explicit_orchestrator",
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    tel = _aggregate_invocations(
        [inv],
        t0,
        budget_envelope=budget_envelope,
        routing_config=routing_config,
        spec=spec,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    infra_failed = inv["returncode"] != 0 and not inv["timed_out"]
    return _finalize_telemetry_gate(
        {
            "exit_code": inv["returncode"],
            "terminal_status": "budget_exhausted" if inv["timed_out"] else ("infra_failed" if infra_failed else "completed"),
            "telemetry": tel,
            "blocking_findings": [],
            "invocations": _strip_io_fields([inv]),
        },
        require_complete_telemetry=require_complete_telemetry,
    )


def run_modular_rag_lca(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    """ModularRAG-LCA: 3 context-isolated sequential CLI stages sharing the unified stage budget."""
    t0 = time.monotonic()
    rag_dir = workspace_dir / ".modular_rag"
    rag_dir.mkdir(parents=True, exist_ok=True)
    goal_txt = (workspace_dir / "public_goal.json").read_text(encoding="utf-8")
    prompts_dir = workspace_dir / ".cli_prompts"
    invocations: list[dict[str, Any]] = []

    p1 = (
        "# ModularRAG-LCA Stage 1/3: Evidence Retrieval & Target Identifiability\n\n"
        "Search `corpus/` via `python3 -m lci_bench.cli_corpus` (`list`, `search`, `read-page`).\n"
        f"Goal JSON:\n```json\n{goal_txt}\n```\n"
        "Write ONLY structured extracted quantitative facts, `[Page N]` anchors, and missing-data flags "
        "to `.modular_rag/01_evidence.json`.\n\n"
        + _BENCHMARK_CLI_NOTE
    )
    inv1 = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="rag_retrieve",
        session_id="s01_retrieve",
        prompt_text=p1,
        prompt_file=prompts_dir / "01_rag_retrieve.md",
        writable_roots=(workspace_dir,),
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    invocations.append(inv1)
    if inv1["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv1["returncode"],
                "terminal_status": "budget_exhausted" if inv1["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy),
                "blocking_findings": [],
                "invocations": _strip_io_fields(invocations),
            },
            require_complete_telemetry=require_complete_telemetry,
        )

    p2 = (
        "# ModularRAG-LCA Stage 2/3: Database Flow, UnitGroup & Supplier Mapping\n\n"
        "Read `.modular_rag/01_evidence.json` and `public_goal.json`.\n"
        "Query `db/` via `python3 -m lci_bench.cli_db` (`search`, `get`, `trace-refs`) to map exact flow UUIDs, "
        "unit groups, existing compatible suppliers, and pre-revision candidate entities.\n"
        "Write exact mapped entity/unit bindings to `.modular_rag/02_mapping.json`.\n\n"
        + _BENCHMARK_CLI_NOTE
    )
    inv2 = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="rag_map",
        session_id="s02_map",
        prompt_text=p2,
        prompt_file=prompts_dir / "02_rag_map.md",
        writable_roots=(workspace_dir,),
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    invocations.append(inv2)
    if inv2["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv2["returncode"],
                "terminal_status": "budget_exhausted" if inv2["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy),
                "blocking_findings": [],
                "invocations": _strip_io_fields(invocations),
            },
            require_complete_telemetry=require_complete_telemetry,
        )

    p3 = (
        "# ModularRAG-LCA Stage 3/3: TIDAS Dataset Synthesis, Self-Check & Commit\n\n"
        "Read `.modular_rag/01_evidence.json` and `.modular_rag/02_mapping.json`.\n"
        "Stage canonical TIDAS JSONs into `staging/` (and `submission_manifest.json` if recording abstentions or explicit mappings), "
        "run voluntary schema/unit check (`python3 -m lci_bench.cli_db --stage-root . check-closure`), and commit via:\n"
        "`python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n\n"
        + _BENCHMARK_CLI_NOTE
    )
    inv3 = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="rag_model_commit",
        session_id="s03_model",
        prompt_text=p3,
        prompt_file=prompts_dir / "03_rag_model.md",
        writable_roots=(workspace_dir,),
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    invocations.append(inv3)
    tel = _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy)
    return _finalize_telemetry_gate(
        {
            "exit_code": inv3["returncode"],
            "terminal_status": "budget_exhausted" if inv3["timed_out"] else ("infra_failed" if inv3["returncode"] != 0 else "completed"),
            "telemetry": tel,
            "blocking_findings": [],
            "invocations": _strip_io_fields(invocations),
        },
        require_complete_telemetry=require_complete_telemetry,
    )


def run_role_pipeline_mas(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    network_mode: str = "offline",
    research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    """RolePipeline-MAS: separate Planner -> Author -> Collaborative Reviewer -> Author Revision CLI sessions."""
    if routing_config.profile_name == "homo-codex":
        routing_config = replace(routing_config, role_chains={})
    t0 = time.monotonic()
    mas_dir = workspace_dir / ".role_mas"
    mas_dir.mkdir(parents=True, exist_ok=True)
    prompts_dir = workspace_dir / ".cli_prompts"
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
    max_rounds = max(1, int(spec.max_review_rounds or 2))
    invocations: list[dict[str, Any]] = []

    p_plan = (
        f"{base_prompt}\n## Role: Planner (`RolePipeline-MAS`)\n"
        "Inspect `public_goal.json`, `db/`, and `corpus/`. Output a structured modeling & sourcing plan to `.role_mas/plan.json`.\n"
    )
    inv_plan = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="planner",
        session_id="s01_planner",
        prompt_text=p_plan,
        prompt_file=prompts_dir / "01_planner.md",
        writable_roots=(workspace_dir,),
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    invocations.append(inv_plan)
    if inv_plan["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv_plan["returncode"],
                "terminal_status": "budget_exhausted" if inv_plan["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy),
                "blocking_findings": [],
                "invocations": _strip_io_fields(invocations),
            },
            require_complete_telemetry=require_complete_telemetry,
        )

    p_author = (
        f"{base_prompt}\n## Role: Author (`RolePipeline-MAS`)\n"
        "Follow `.role_mas/plan.json` and stage TIDAS datasets in `staging/` (and `submission_manifest.json` if needed). "
        "Do NOT commit yet; leave outputs in `staging/` for peer review.\n"
    )
    inv_author = _invoke_cli_session(
        routing_config=routing_config,
        budget_envelope=budget_envelope,
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        role="author",
        session_id="s02_author",
        prompt_text=p_author,
        prompt_file=prompts_dir / "02_author.md",
        writable_roots=(workspace_dir,),
        extra_format={"paradigm": spec.name},
        allow_degraded_sandbox=allow_degraded_sandbox,
        network_mode=network_mode,
        research_proxy=research_proxy,
    )
    invocations.append(inv_author)
    if inv_author["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv_author["returncode"],
                "terminal_status": "budget_exhausted" if inv_author["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy),
                "blocking_findings": [],
                "invocations": _strip_io_fields(invocations),
            },
            require_complete_telemetry=require_complete_telemetry,
        )

    for r in range(1, max_rounds + 1):
        rev_file = mas_dir / f"review_round_{r}.json"
        p_rev = (
            f"# Role: Collaborative Peer Reviewer (Round {r}/{max_rounds})\n\n"
            "Inspect `.role_mas/plan.json`, `staging/`, `db/`, and `corpus/`. "
            f"Write ONLY valid JSON to `{rev_file}` matching "
            '{"verdict": "pass"|"needs_revision"|"blocked", "summary": "...", '
            '"blocking_findings": [{"code": "<short_slug>", "detail": "<evidence-backed issue>"}], "advisory_notes": []}. '
            'Every element of `blocking_findings` MUST be a JSON object (use `[]` when `verdict` is `"pass"`).\n\n'
            + _BENCHMARK_CLI_NOTE
        )
        inv_rev = _invoke_cli_session(
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            role="collaborative_reviewer",
            session_id=f"s03_peer_r{r}",
            prompt_text=p_rev,
            prompt_file=prompts_dir / f"03_peer_r{r}.md",
            writable_roots=(workspace_dir,),
            extra_format={"paradigm": spec.name, "verdict_file": str(rev_file)},
            allow_degraded_sandbox=allow_degraded_sandbox,
            network_mode=network_mode,
            research_proxy=research_proxy,
        )
        invocations.append(inv_rev)
        if inv_rev["returncode"] != 0:
            break
        raw_rev = rev_file.read_text(encoding="utf-8") if rev_file.is_file() else inv_rev["stdout"]
        parsed_rev = _parse_cli_reviewer_verdict(raw_rev)
        if parsed_rev["verdict"] == "pass" and not parsed_rev["blocking_findings"]:
            break
        if r < max_rounds:
            p_fix = (
                f"# Role: Author Revision (Round {r})\n\n"
                f"Address peer feedback in `{rev_file}`:\n{json.dumps(parsed_rev, ensure_ascii=False, indent=2)}\n"
                "Update `staging/` accordingly.\n"
            )
            inv_fix = _invoke_cli_session(
                routing_config=routing_config,
                budget_envelope=budget_envelope,
                workspace_dir=workspace_dir,
                control_dir=control_dir,
                role="author_revise",
                session_id=f"s04_revise_r{r}",
                prompt_text=p_fix,
                prompt_file=prompts_dir / f"04_revise_r{r}.md",
                writable_roots=(workspace_dir,),
                extra_format={"paradigm": spec.name},
                allow_degraded_sandbox=allow_degraded_sandbox,
                network_mode=network_mode,
                research_proxy=research_proxy,
            )
            invocations.append(inv_fix)

    staged_now = _staged_dataset_files(workspace_dir / "staging")
    commit = None
    if staged_now and invocations[-1]["returncode"] == 0:
        commit = commit_staged_changeset(
            workspace_dir,
            enable_state_gate=False,
            enable_review_gate=False,
            require_manifest=False,
        )

    last_inv = invocations[-1]
    if commit is not None and not commit.get("committed"):
        return {"exit_code": 1, "terminal_status": "infra_failed",
                "blocking_findings": [commit], "error_code": "stage_commit_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope,
                                                    routing_config=routing_config, spec=spec,
                                                    network_mode=network_mode, research_proxy=research_proxy),
                "invocations": _strip_io_fields(invocations)}
    tel = _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec, network_mode=network_mode, research_proxy=research_proxy)
    return _finalize_telemetry_gate(
        {
            "exit_code": last_inv["returncode"],
            "terminal_status": "budget_exhausted" if last_inv["timed_out"] else ("infra_failed" if last_inv["returncode"] != 0 else "completed"),
            "telemetry": tel,
            "blocking_findings": [],
            "invocations": _strip_io_fields(invocations),
        },
        require_complete_telemetry=require_complete_telemetry,
    )


def _run_gated(
    *, spec: Any, workspace_dir: Path, control_dir: Path, routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope, require_complete_telemetry: bool = False, review: bool,
    network_mode: str = "offline", research_proxy: ResearchProxy | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    invocations = []
    review_root = workspace_dir / ".review"
    review_root.mkdir(exist_ok=True)
    if review and any(endpoint.harness == "openai_responses_reviewer"
                      for endpoint in routing_config.chain_for_role("independent_reviewer")):
        raise ValueError("Autonomous-Review-Gate requires an OS-sandboxed reviewer executable")
    rounds = spec.max_review_rounds if review else 1
    feedback = {}
    findings = []
    status = "unresolved_gate_blocked"

    def invoke(role: str, session: str, payload: str, **kwargs) -> dict:
        inv = _invoke_cli_session(
            routing_config=routing_config, budget_envelope=budget_envelope, workspace_dir=workspace_dir,
            control_dir=control_dir, role=role, session_id=session, prompt_text=payload,
            prompt_file=kwargs.pop("prompt_file", workspace_dir / ".cli_prompts" / f"{session}.md"),
            extra_format={"paradigm": spec.name, **kwargs.pop("extra_format", {})},
            allow_degraded_sandbox=False,
            network_mode=network_mode, research_proxy=research_proxy, **kwargs,
        )
        invocations.append(inv)
        return inv

    for round_index in range(rounds):
        author = invoke(
            "author" if round_index == 0 else "author_revise", f"author_r{round_index + 1}",
            json.dumps({"staging": "staging", "round": round_index + 1, "findings": feedback}, ensure_ascii=False),
            writable_roots=(workspace_dir,),
        )
        if author["returncode"]:
            status = "budget_exhausted" if author["timed_out"] else "infra_failed"
            break
        if not _staged_dataset_files(workspace_dir / "staging"):
            path = workspace_dir / "submission_manifest.json"
            if path.is_file():
                try:
                    doc = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    doc = None
                if _is_decline_only_manifest(doc):
                    status = "abstained_unidentifiable"
            break

        disposition = {}
        reviewer_failure = None

        def reviewer(frozen: dict) -> dict:
            nonlocal reviewer_failure
            turn = review_root / f"r{round_index + 1}"
            turn.mkdir(exist_ok=False)
            outcome = turn / "verdict.json"
            packet = Path(frozen["packet_path"])
            guidance = workspace_dir / "AGENTS.md"
            schema = workspace_dir / "schemas/review-verdict.schema.json"
            prompt = (guidance.read_text() if guidance.is_file() else "") + "\n" + json.dumps({
                "packet_path": str(packet), "verdict_file": str(outcome), "round": round_index + 1,
                "verdict_schema": str(schema),
            })
            inv = invoke(
                "independent_reviewer", f"review_r{round_index + 1}", prompt,
                prompt_file=turn / "INPUT.md", writable_roots=(turn,),
                workspace_reads=(packet, turn, schema, workspace_dir / "corpus", workspace_dir / "docs", *(
                    tuple(p for name in sorted(TIANGONG_WORKFLOW_SKILLS)
                          for p in (workspace_dir / ".agents/skills" / name, workspace_dir / "skills" / name))
                    if spec.mount_skill_references else ()
                )),
                read_denied_paths=(workspace_dir / "staging", workspace_dir / ".cli_prompts"),
                extra_format={"packet_file": str(packet), "verdict_file": str(outcome)},
                subagent_policy="disabled",
            )
            if inv["returncode"]:
                reviewer_failure = "budget_exhausted" if inv["timed_out"] else "infra_failed"
                return {"verdict": "blocked", "summary": reviewer_failure,
                        "blocking_findings": [{"code": reviewer_failure}]}
            try:
                parsed = _parse_cli_reviewer_verdict(outcome.read_text() if outcome.is_file() else inv["stdout"])
            except (OSError, ValueError, TypeError, KeyError):
                reviewer_failure = "infra_failed"
                return {"verdict": "blocked", "summary": reviewer_failure,
                        "blocking_findings": [{"code": "invalid_review_verdict"}]}
            disposition.update(parsed)
            return parsed

        feedback = commit_staged_changeset(
            workspace_dir, packets_dir=review_root / "packets", enable_state_gate=True,
            enable_review_gate=review, reviewer_callback=reviewer if review else None,
        )
        if feedback["committed"]:
            status = "built"
            break
        findings = disposition.get("blocking_findings") or feedback.get("issues") or [feedback]
        if reviewer_failure:
            status = reviewer_failure
            break
        if feedback.get("gate_stage") == "atomic_commit" or disposition.get("verdict") == "pass":
            status = "infra_failed"
            break
        if disposition.get("verdict") == "blocked":
            break
        feedback = {"blocking_findings": findings}

    return _finalize_telemetry_gate({
        "exit_code": 0 if status in {"built", "abstained_unidentifiable"} else 1,
        "terminal_status": status, "blocking_findings": findings if status != "built" else [],
        "invocations": _strip_io_fields(invocations),
        "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope,
                                            routing_config=routing_config, spec=spec,
                                            network_mode=network_mode, research_proxy=research_proxy),
    }, require_complete_telemetry=require_complete_telemetry)


def run_autonomous_gated(**kwargs) -> dict[str, Any]:
    return _run_gated(review=False, **kwargs)


def run_autonomous_review_gate(**kwargs) -> dict[str, Any]:
    return _run_gated(review=True, **kwargs)


def dispatch_agent_paradigm(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
    routing_profile: str | None = None,
    routing_config_path: Path | None = None,
    timeout_seconds: int = 14400,
    max_cumulative_agent_seconds: float | None = None,
    max_stage_tokens: int | None = None,
    max_concurrency: int = 4,
    checkpoint_interval_seconds: float = 300.0,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    network_mode: str = "offline",
    network_policy: NetworkPolicy | None = None,
) -> dict[str, Any]:
    """Dispatch an agent paradigm or ablation under a unified stage budget, routing config, and live timeline."""
    network_mode = _validate_network_mode(network_mode)
    routing_config = resolve_routing_config(
        routing_profile=routing_profile,
        routing_config_path=routing_config_path,
        host_cmd=host_cmd,
        cli_harness=cli_harness,
    )
    if spec.key == "tiangong_native_audit" and routing_config.profile_name == "homo-codex":
        routing_config = replace(routing_config, role_chains={})
    budget_envelope = StageBudgetEnvelope(
        max_wall_seconds=timeout_seconds,
        max_cumulative_agent_seconds=max_cumulative_agent_seconds,
        max_stage_tokens=max_stage_tokens,
        max_concurrency=max_concurrency,
    )

    recorder = StageTimelineRecorder(
        workspace_dir=workspace_dir,
        control_dir=control_dir,
        checkpoint_interval_seconds=checkpoint_interval_seconds,
        default_endpoint=routing_config.default_chain[0],
    )
    budget_envelope.timeline_recorder = recorder  # type: ignore[attr-defined]
    recorder.start()
    proxy_scope = (
        ResearchProxy(
            control_dir=control_dir,
            policy=network_policy,
            active_harness=routing_config.default_chain[0].harness,
        )
        if network_mode == "research_proxy"
        else nullcontext(None)
    )
    out: dict[str, Any] = {}
    try:
        with proxy_scope as proxy:
            if spec.key in {"direct_autonomous", "strict_single_agent", "generic_native", "tiangong_tool_only",
                            "tiangong_native", "tiangong_native_stock", "tiangong_native_no_feedback"}:
                out = run_direct_autonomous(
                    spec=spec,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                    require_complete_telemetry=require_complete_telemetry,
                    network_mode=network_mode,
                    research_proxy=proxy,
                )
            elif spec.key == "native_orchestrator":
                out = run_native_orchestrator(
                    spec=spec,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                    require_complete_telemetry=require_complete_telemetry,
                    network_mode=network_mode,
                    research_proxy=proxy,
                )
            elif spec.key == "modular_rag_lca":
                out = run_modular_rag_lca(
                    spec=spec,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                    require_complete_telemetry=require_complete_telemetry,
                    network_mode=network_mode,
                    research_proxy=proxy,
                )
            elif spec.key == "role_pipeline_mas":
                out = run_role_pipeline_mas(
                    spec=spec,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                    require_complete_telemetry=require_complete_telemetry,
                    network_mode=network_mode,
                    research_proxy=proxy,
                )
            elif spec.key in {"autonomous_gated", "autonomous_review_gate", "tiangong_native_audit"}:
                runner = run_autonomous_review_gate if spec.enable_independent_review else run_autonomous_gated
                out = runner(
                    spec=spec,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    require_complete_telemetry=require_complete_telemetry,
                    network_mode=network_mode,
                    research_proxy=proxy,
                )
            else:
                raise ValueError(f"No CLI execution driver registered for paradigm {spec.name!r} ({spec.key})")
    finally:
        tl_summary = recorder.close()

    if network_mode == "research_proxy" and isinstance(out, dict):
        bundle_dir = control_dir / "sealed_evidence_bundle"
        try:
            sealed = seal_submission_evidence(workspace_dir, control_dir, bundle_dir)
            out["sealed_evidence"] = {
                "ok": True,
                "bundle_dir": str(bundle_dir),
                "manifest_path": str(bundle_dir / SEALED_MANIFEST_NAME),
                "evidence_bundle_sha256": sealed["evidence_bundle_sha256"],
                "merkle_root_sha256": sealed["merkle_root_sha256"],
                "sealed_files_count": len(sealed["sealed_files"]),
                "provenance_summary": sealed["provenance_summary"],
            }
        except (OSError, ValueError) as exc:
            out["sealed_evidence"] = {
                "ok": False,
                "bundle_dir": str(bundle_dir),
                "error": str(exc),
            }
            out.setdefault("blocking_findings", []).append(
                {"code": "evidence_sealing_failed", "detail": str(exc)}
            )

    if isinstance(out, dict) and isinstance(out.get("telemetry"), dict):
        out["telemetry"]["timeline_summary"] = {
            "points_count": tl_summary["points_count"],
            "checkpoints_materialized": tl_summary["checkpoints_materialized"],
            "timeline_path": tl_summary["timeline_path"],
        }
    return out


__all__ = [
    "dispatch_agent_paradigm",
    "resolve_host_cmd_template",
    "run_direct_autonomous",
    "run_modular_rag_lca",
    "run_native_orchestrator",
    "run_role_pipeline_mas",
    "run_autonomous_gated",
    "run_autonomous_review_gate",
]
