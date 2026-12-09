"""Genuine Native-CLI execution drivers with multi-host routing and unified stage budget envelopes.

Never replaces `LCI-Workbench` (or baselines) with a superficial prompt hint:
- `DirectAutonomous`: native autonomous CLI session retaining full host subagent capabilities.
- `Strict-Single-Agent`: native CLI session with subagents explicitly disabled (`allow_native_subagents=False`).
- `Native-Orchestrator`: official host multi-agent orchestration (e.g., Codex `multi_agent`) without Workbench gates.
- `ModularRAG-LCA`: 3 sequential context-isolated native CLI sessions sharing one unified stage budget envelope.
- `RolePipeline-MAS`: context-isolated `Planner -> Author -> Peer Reviewer -> Revise` sessions (no Seatbelt/hash gate).
- `LCI-Workbench` & gated ablations (`Autonomous-Review-Gate`, `NoClosureGate`, `NoReview`): real orchestration
  via `method_workbench/bin/` + OS-Seatbelt CoT-stripped independent Reviewer + hash-bound `cli_commit`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from . import BIN_DIR, EXPERIMENTS_DIR
from .cli_commit import commit_staged_changeset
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
from .schemas import atomic_write_json, validate_submission_manifest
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
    "## Local Offline Workspace & CLI Reference\n"
    "- Offline benchmark workspace: use ONLY files in this workspace (`public_goal.json`, `corpus/`, `db/`, `skills/`, `staging/`) "
    "and the `lci_bench` CLIs below. Do NOT inspect repository source code under `bin/` or `experiments/lci_bench/`, "
    "and do NOT run repo `bin/*.py` scripts or remote `tiangong-lca` CLI commands.\n"
    "- Corpus CLI: `python3 -m lci_bench.cli_corpus --stage-root . {list | search --query <Q> [--limit N] | toc --doc-id <ID> | read-page --doc-id <ID> --page <N>}`\n"
    "- Database CLI: `python3 -m lci_bench.cli_db --stage-root . {search [--query <Q>] [--kind <K>] [--limit N] | list [--kind <K>] | get --kind <K> --uuid <U> [--version <V>] | trace-refs --kind <K> --uuid <U> --version <V> | validate-schema --input <FILE> | stage --input <FILE> | list-staged | check-closure | save-manifest --input <FILE>}`\n"
    "- Optional `submission_manifest.json` (used when recording abstentions): whenever written, it MUST declare `\"schema\": \"lci-bench.submission-manifest.v1\"`.\n"
)


def _staged_dataset_files(staging_dir: Path) -> list[Path]:
    if not staging_dir.is_dir():
        return []
    return sorted(p for p in staging_dir.rglob("*.json") if p.is_file())


def _manifest_declares_all_abstained(manifest_path: Path) -> bool:
    if not manifest_path.is_file():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if issues := validate_submission_manifest(manifest):
        raise ValueError("; ".join(issues))
    targets = manifest.get("targets", [])
    return all(row["status"] == "abstained_unidentifiable" for row in targets) and bool(
        targets or manifest.get("abstentions")
    )


def _aggregate_committed_card_manifests(wb_dir: Path, card_states: dict[str, str], root_manifest: Path) -> None:
    merged: dict[str, Any] = {"schema": "lci-bench.submission-manifest.v1"}
    seen: dict[tuple[str, str], dict] = {}
    for card, state in card_states.items():
        source = wb_dir / "cards" / card / "submission_manifest.json"
        if state not in {"persisted", "abstained"} or not source.is_file():
            continue
        manifest = json.loads(source.read_text(encoding="utf-8"))
        for field in ("targets", "abstentions"):
            for item in manifest.get(field, []):
                key = field, item["target_id"]
                if key not in seen:
                    merged.setdefault(field, []).append(item)
                    seen[key] = item
                elif item != seen[key]:
                    raise ValueError(f"Conflicting card manifest claims for {item['target_id']}")
    if seen:
        atomic_write_json(root_manifest, merged)


def _strip_io_fields(invocations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in inv.items() if k not in {"stdout", "stderr"}} for inv in invocations]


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
) -> dict[str, Any]:
    """Run one context-isolated CLI/API role session inside OS Seatbelt confinement with shared budget."""
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(prompt_text, encoding="utf-8")

    logs_dir = control_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    export_file = logs_dir / f"{session_id}_{role}.export.json"

    chain = routing_config.chain_for_role(role, card_index=card_index)
    attempts: list[dict[str, Any]] = []
    last_result: dict[str, Any] | None = None
    recorder = getattr(budget_envelope, "timeline_recorder", None)

    for attempt_idx, base_ep in enumerate(chain, start=1):
        eff_policy = subagent_policy if subagent_policy != "default" else base_ep.subagent_policy
        ep = base_ep.with_subagent_policy(eff_policy)
        stdout_log_path = logs_dir / f"{session_id}_{role}_a{attempt_idx}.stdout.log"
        stderr_log_path = logs_dir / f"{session_id}_{role}_a{attempt_idx}.stderr.log"
        attempt_session_key = f"{session_id}__a{attempt_idx}"

        try:
            session_timeout = budget_envelope.allocate_timeout(parallel_workers=parallel_workers)
        except StageBudgetExhausted as exc:
            return {
                "session_id": session_id,
                "role": role,
                "returncode": 124,
                "timed_out": True,
                "budget_exhausted": True,
                "wall_time_seconds": 0.0,
                "tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "subagent_events_counted": 0,
                "telemetry_complete": False,
                "billing_mode": ep.billing_mode,
                "actual_billed_usd": 0.0,
                "api_equivalent_usd": 0.0,
                "cost_usd": 0.0,
                "pool_id": ep.pool_id,
                "harness": ep.harness,
                "model": ep.model,
                "effort": ep.effort,
                "subagent_policy": eff_policy,
                "attempts": attempts,
                "stdout": "",
                "stderr": str(exc),
            }

        if recorder is not None:
            recorder.mark_session_start(
                session_id=attempt_session_key,
                role=role,
                stdout_path=stdout_log_path,
                stderr_path=stderr_log_path,
                export_file=export_file,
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
                    "export_file": str(export_file),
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
                formatted_cmd = cmd_tmpl.format(**fmt_vars)

                env_map = {
                    "LCI_BENCH_ROLE": role,
                    "LCI_BENCH_SESSION_ID": session_id,
                    "LCI_BENCH_PROMPT_FILE": str(prompt_file),
                    "LCI_BENCH_POOL_ID": ep.pool_id,
                    "LCI_BENCH_HARNESS": ep.harness,
                    "LCI_BENCH_MODEL": ep.model,
                    **({"WORKBENCH_READONLY_ROLE": "1"} if role == "independent_reviewer" else {}),
                    **(extra_env or {}),
                }
                import subprocess

                try:
                    proc = run_cli_in_os_sandbox(
                        formatted_cmd,
                        cwd=workspace_dir,
                        writable_roots=writable_roots,
                        control_dir=control_dir,
                        write_denied_paths=write_denied_paths,
                        extra_denied=read_denied_paths,
                        cancel_event=cancel_event,
                        shell=True,
                        extra_env=env_map,
                        pythonpath_entries=(EXPERIMENTS_DIR, BIN_DIR),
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
            export_file=export_file,
            endpoint=ep,
        )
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
            "wall_time_seconds": dt,
            "tokens": int(tel["total_tokens"]),
            "input_tokens": int(tel["input_tokens"]),
            "output_tokens": int(tel["output_tokens"]),
            "reasoning_tokens": int(tel["reasoning_tokens"]),
            "cached_tokens": int(tel["cached_tokens"]),
            "subagent_events_counted": int(tel["subagent_events_counted"]),
            "telemetry_complete": bool(tel["telemetry_complete"]),
            "billing_mode": ep.billing_mode,
            "actual_billed_usd": float(tel["actual_billed_usd"]),
            "api_equivalent_usd": float(tel["api_equivalent_usd"]),
            "cost_usd": float(tel["api_equivalent_usd"]),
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
            r"(?:HTTP(?: Error)?|status(?: code)?)\s*[:=]?\s*(?:429|50[234])\b",
            stderr_text, re.IGNORECASE,
        ))
        if not (rc and transport_failure and routing_config.allow_cross_pool_failover
                and not timed_out and not (cancel_event and cancel_event.is_set())):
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
    failovers = sum(max(0, len(inv.get("attempts") or ()) - 1) for inv in invocations)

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
        "budget_envelope": budget_envelope.snapshot(),
        "frozen_runtime_config": {
            "paradigm": spec.name,
            "paradigm_key": spec.key,
            "allow_native_subagents": bool(spec.allow_native_subagents),
            "explicit_native_orchestrator": bool(getattr(spec, "explicit_native_orchestrator", False)),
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
) -> dict[str, Any]:
    """DirectAutonomous / Strict-Single-Agent: single native CLI session with identical shared 17 skills."""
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
        + "- After staging under `staging/`, commit via:\n"
        + "  `python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n\n"
        + _BENCHMARK_CLI_NOTE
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
    )
    tel = _aggregate_invocations([inv], t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec)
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
) -> dict[str, Any]:
    """Native-Orchestrator: explicit official host multi-agent orchestration without Workbench domain gates."""
    t0 = time.monotonic()
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
    prompt = (
        base_prompt
        + "\n## Execution Mode (`Native-Orchestrator`)\n"
        + "- Use the host's official native orchestrator / subagent delegation to decompose coupled unit processes, "
        + "verify primary `[Page N]` evidence, run voluntary `python3 -m lci_bench.cli_state_check` checks, "
        + "and integrate results cleanly in `staging/`.\n"
        + "- No LCI-Workbench Task Lead shared-flow contract, Closure Gate, or OS-Seatbelt reviewer is imposed.\n"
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
    )
    tel = _aggregate_invocations([inv], t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec)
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
    )
    invocations.append(inv1)
    if inv1["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv1["returncode"],
                "terminal_status": "budget_exhausted" if inv1["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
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
    )
    invocations.append(inv2)
    if inv2["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv2["returncode"],
                "terminal_status": "budget_exhausted" if inv2["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                "blocking_findings": [],
                "invocations": _strip_io_fields(invocations),
            },
            require_complete_telemetry=require_complete_telemetry,
        )

    p3 = (
        "# ModularRAG-LCA Stage 3/3: TIDAS Dataset Synthesis, Self-Check & Commit\n\n"
        "Read `.modular_rag/01_evidence.json` and `.modular_rag/02_mapping.json`.\n"
        "Stage canonical TIDAS JSONs into `staging/` (and `submission_manifest.json` if recording abstentions or explicit mappings), "
        "run voluntary schema/unit check (`python3 -m lci_bench.cli_state_check` or `state_gate`), and commit via:\n"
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
    )
    invocations.append(inv3)
    tel = _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec)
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
) -> dict[str, Any]:
    """RolePipeline-MAS: separate Planner -> Author -> Collaborative Reviewer -> Author Revision CLI sessions."""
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
    )
    invocations.append(inv_plan)
    if inv_plan["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv_plan["returncode"],
                "terminal_status": "budget_exhausted" if inv_plan["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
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
    )
    invocations.append(inv_author)
    if inv_author["returncode"] != 0:
        return _finalize_telemetry_gate(
            {
                "exit_code": inv_author["returncode"],
                "terminal_status": "budget_exhausted" if inv_author["timed_out"] else "infra_failed",
                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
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
            f"Write JSON verdict `{{\"verdict\": \"pass\"|\"needs_revision\", \"summary\": \"...\", \"blocking_findings\": [...]}}` "
            f"to `{rev_file}`.\n"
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
        )
        invocations.append(inv_rev)
        if inv_rev["returncode"] != 0:
            break
        raw_rev = rev_file.read_text(encoding="utf-8") if rev_file.is_file() else inv_rev["stdout"]
        parsed_rev = parse_reviewer_verdict(raw_rev)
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
            )
            invocations.append(inv_fix)

    staged_now = _staged_dataset_files(workspace_dir / "staging")
    if staged_now:
        commit_staged_changeset(
            workspace_dir,
            enable_state_gate=False,
            enable_review_gate=False,
            require_manifest=False,
        )

    last_inv = invocations[-1]
    tel = _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec)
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


def _read_card_plan(path: Path) -> tuple[list[dict[str, Any]], list[Any]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    cards = doc["cards"]
    shared = doc.get("shared_flows", [])
    if not isinstance(cards, list) or not cards or not isinstance(shared, list):
        raise ValueError("Workbench plan requires a nonempty cards list and optional shared_flows list")
    for card in cards:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", card["card_id"]):
            raise ValueError(f"Invalid card id: {card['card_id']!r}")
        if not isinstance(card["title"], str) or not card["title"].strip():
            raise ValueError("Workbench card title must be a nonempty string")
        if not isinstance(card["depends_on"], list) or not all(isinstance(x, str) for x in card["depends_on"]):
            raise ValueError("Workbench card depends_on must be a list of card IDs")
    return cards, shared


def run_workbench_method(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    routing_config: RoleRoutingConfig,
    budget_envelope: StageBudgetEnvelope,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
) -> dict[str, Any]:
    """Run the complete card lifecycle concurrently within each dependency wave."""
    from method_workbench.bin import ledger
    from sandbox_store.cow_sandbox import cow_store_lock

    t0 = time.monotonic()
    wb = workspace_dir / ".workbench"
    wb.mkdir(parents=True, exist_ok=True)
    db = workspace_dir / "db"
    corpus = workspace_dir / "corpus"
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")
    task_id = f"task-{spec.key}"
    ledger.upsert_task(workspace_dir, task_id=task_id, title=spec.name, scope={"paradigm": spec.name})
    cards: dict[str, dict[str, Any]] = {}
    states: dict[str, str] = {}
    invocations: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    stop = threading.Event()
    rounds = max(1, int(spec.max_review_rounds)) if spec.enable_independent_review else 1

    def session(role: str, sid: str, prompt: str, writable: Path, **kwargs: Any) -> dict[str, Any]:
        return _invoke_cli_session(
            routing_config=routing_config, budget_envelope=budget_envelope,
            workspace_dir=workspace_dir, control_dir=control_dir,
            role=role, session_id=sid, prompt_text=prompt,
            prompt_file=workspace_dir / ".cli_prompts" / f"{sid}.md",
            writable_roots=(writable,), allow_degraded_sandbox=allow_degraded_sandbox,
            subagent_policy="default" if role == "author" and spec.allow_native_subagents else "disabled",
            cancel_event=stop, **kwargs,
        )

    def finalize(terminal: str, *, error: str | None = None) -> dict[str, Any]:
        _aggregate_committed_card_manifests(wb, states, workspace_dir / "submission_manifest.json")
        return _finalize_telemetry_gate({
            "exit_code": 0 if terminal in {"built", "abstained_unidentifiable"} else 1,
            "terminal_status": terminal, "card_states": dict(states), "blocking_findings": findings,
            "telemetry": _aggregate_invocations(
                invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec
            ),
            "invocations": _strip_io_fields(invocations),
            **({"error_code": error} if error else {}),
        }, require_complete_telemetry=require_complete_telemetry)

    def register(new_cards: list[dict[str, Any]], shared: list[Any]) -> None:
        ids = [card["card_id"] for card in new_cards]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate workbench card")
        known = cards.keys() | set(ids)
        for card in new_cards:
            cid = card["card_id"]
            if cid in cards or any(dep == cid or dep not in known for dep in card["depends_on"]):
                raise ValueError(f"Invalid workbench card or dependency: {cid}")
            cards[cid] = card
            states[cid] = "pending"
            cdir = wb / "cards" / cid
            (cdir / "staging").mkdir(parents=True, exist_ok=True)
            ledger.upsert_unit(workspace_dir, unit_id=cid, task_id=task_id, title=card["title"],
                               run_dir=f".workbench/cards/{cid}")
            atomic_write_json(cdir / "demand.json", {**card, "shared_flows": shared})

    plan_file = wb / "demand_cards.json"
    try:
        if spec.use_task_lead:
            lead = session("task_lead", "wb_s01_lead", (
                f"{base_prompt}\nPlan independently executable cards and shared interfaces. "
                f"Write {plan_file} with cards [{'{'}card_id, title, scope, depends_on (list){'}'}] "
                "and optional shared_flows. Use dependencies only for true upstream prerequisites. "
                "Then exit.\n" + _BENCHMARK_CLI_NOTE
            ), wb, write_denied_paths=(db, wb / "cards", wb / "reviews", wb / "packets"))
            invocations.append(lead)
            if lead["returncode"]:
                findings.append({"code": "lead_failed", "role": "task_lead", "returncode": lead["returncode"]})
                return finalize("budget_exhausted" if lead["timed_out"] else "infra_failed", error="lead_failed")
            register(*_read_card_plan(plan_file))
        else:
            register([{"card_id": "CARD-MAIN", "title": spec.name, "depends_on": []}], [])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        findings.append({"code": "invalid_card_plan", "detail": str(exc)})
        return finalize("infra_failed", error="invalid_card_plan")

    def run_card(cid: str, wave: int, workers: int, card_index: int) -> tuple[str, list, list]:
        cdir = wb / "cards" / cid
        staging = cdir / "staging"
        manifest = cdir / "submission_manifest.json"
        packets = wb / "packets" / cid
        card_invocations = []
        card_findings = []
        prefix = f"wb_w{wave}_{cid}"
        env = {"LCI_BENCH_CARD_ID": cid, "LCI_BENCH_CARD_FILE": str(cdir / "demand.json"),
               "LCI_BENCH_CARD_STAGING": str(staging)}
        staging_note = (
            f"Read {cdir / 'demand.json'}. Write candidates only in {staging} and record optional "
            f"abstentions in {manifest}. The local database CLI stages into this card. "
            "Choose the modeling approach supported by the evidence and exit when ready.\n"
        )
        prompt = base_prompt + "\n" + staging_note + _BENCHMARK_CLI_NOTE
        approval = None
        try:
            for round_idx in range(1, rounds + 1):
                if stop.is_set():
                    return "cancelled", card_invocations, card_findings
                author_role = "author" if round_idx == 1 else "author_revise"
                sid = f"{prefix}_author" if round_idx == 1 else f"{prefix}_revise_r{round_idx - 1}"
                author_run = ledger.create_run(workspace_dir, unit_id=cid, task_id=task_id, role="executor", status="running")
                author = session(
                    author_role, sid, prompt, cdir, extra_env=env, parallel_workers=workers, card_index=card_index,
                    write_denied_paths=(cdir / "demand.json", db),
                    read_denied_paths=tuple(wb / "cards" / other for other in cards if other != cid)
                    + (wb / "reviews", wb / "packets"),
                )
                card_invocations.append(author)
                ledger.update_run(workspace_dir, author_run["run_id"], status="failed" if author["returncode"] else "succeeded")
                if stop.is_set():
                    return "cancelled", card_invocations, card_findings
                if author["returncode"]:
                    stop.set()
                    return ("budget_exhausted" if author["timed_out"] else "infra_failed",
                            card_invocations, [{"card_id": cid, "code": "author_failed", "round": round_idx}])

                has_datasets = bool(_staged_dataset_files(staging))
                with cow_store_lock(db, exclusive=False):
                    closure = check_state_closure(db, staging, corpus, manifest_path=manifest)
                    if has_datasets and spec.enable_independent_review and (closure["ok"] or not spec.enable_closure_gate):
                        frozen = freeze_review_packet(
                            staging, manifest, closure, packets, db_dir=db, corpus_dir=corpus,
                            require_closed=spec.enable_closure_gate,
                        )
                    else:
                        frozen = None
                if not has_datasets and _manifest_declares_all_abstained(manifest) and closure["ok"]:
                    ledger.upsert_unit(workspace_dir, unit_id=cid, status="abstained_unidentifiable")
                    return "abstained", card_invocations, []
                if not has_datasets or (spec.enable_closure_gate and not closure["ok"]):
                    card_findings = closure["issues"] or [{"code": "empty_candidate"}]
                else:
                    if frozen is not None:
                        rdir = wb / "reviews" / cid / f"wave_{wave}_round_{round_idx}"
                        rdir.mkdir(parents=True)
                        sha = frozen["changeset_sha256"]
                        rid = f"rev-{prefix}-r{round_idx}-{sha[:12]}"
                        ledger.create_review(workspace_dir, review_id=rid, unit_id=cid, run_id=author_run["run_id"],
                                             candidate_sha256=sha, artifacts=[{"frozen_packet": str(frozen["packet_path"])}],
                                             question="Independent evidence, physics and supply-chain audit")
                        reviewer_run = ledger.create_run(workspace_dir, unit_id=cid, task_id=task_id, role="reviewer", status="running")
                        verdict_file = rdir / "verdict.json"
                        reviewer = session(
                            "independent_reviewer", f"{prefix}_rev_r{round_idx}",
                            f"Independently audit {frozen['packet_path'].relative_to(workspace_dir)} against the corpus and database. "
                            f"Write {verdict_file.relative_to(workspace_dir)} with verdict (pass, needs_revision, or blocked), summary, and blocking_findings.",
                            rdir, extra_format={"packet_file": str(frozen["packet_path"]), "verdict_file": str(verdict_file), "card_id": cid},
                            parallel_workers=workers, card_index=card_index,
                            read_denied_paths=(wb / "cards",)
                            + tuple(wb / "reviews" / other for other in cards if other != cid)
                            + tuple(wb / "packets" / other for other in cards if other != cid),
                            write_denied_paths=(db, wb / "packets"),
                        )
                        card_invocations.append(reviewer)
                        ledger.update_run(workspace_dir, reviewer_run["run_id"],
                                          status="failed" if reviewer["returncode"] else "succeeded")
                        if stop.is_set() or reviewer["returncode"]:
                            ledger.update_review(workspace_dir, rid, status="failed", reviewer_run_id=reviewer_run["run_id"])
                        if stop.is_set():
                            return "cancelled", card_invocations, card_findings
                        if reviewer["returncode"]:
                            stop.set()
                            return ("budget_exhausted" if reviewer["timed_out"] else "infra_failed", card_invocations,
                                    [{"card_id": cid, "code": "reviewer_failed", "round": round_idx}])
                        parsed = parse_reviewer_verdict(verdict_file.read_text() if verdict_file.is_file() else reviewer["stdout"])
                        receipt = {**parsed, "review_id": rid, "card_id": cid,
                                   **{field: frozen[field] for field in (
                                       "packet_sha256", "changeset_sha256", "dependency_state_s_t",
                                       "evidence_snapshot_digest", "state_commit_hash"
                                   )}}
                        atomic_write_json(rdir / "review_receipt.json", receipt)
                        ledger.update_review(
                            workspace_dir, rid, status="completed", verdict=parsed["verdict"], reviewer_run_id=reviewer_run["run_id"],
                            blocking_count=len(parsed["blocking_findings"]), blocking_findings=parsed["blocking_findings"],
                            report_path=str(rdir / "review_receipt.json"),
                        )
                        card_findings = parsed["blocking_findings"]
                        if parsed["verdict"] == "pass" and not card_findings:
                            approval = receipt
                            if ledger.verify_pass_review(workspace_dir, unit_id=cid, candidate_sha256=sha, review_id=rid) is None:
                                raise ValueError("Frozen PASS absent from ledger")
                        elif not card_findings:
                            card_findings = [{"code": "review_blocked", "detail": parsed["summary"]}]

                    if approval is not None or not spec.enable_independent_review:
                        if stop.is_set():
                            return "cancelled", card_invocations, card_findings
                        result = commit_staged_changeset(
                            workspace_dir, staging_dir=staging, manifest_path=manifest, packets_dir=packets,
                            existing_review_receipt=approval, enable_state_gate=spec.enable_closure_gate,
                            enable_review_gate=spec.enable_independent_review, cancel_event=stop,
                        )
                        if not result["committed"]:
                            if result.get("error_code") == "CANCELLED":
                                return "cancelled", card_invocations, card_findings
                            stop.set()
                            return "infra_failed", card_invocations, [{
                                "card_id": cid, "round": round_idx, "code": result.get("error_code", "commit_rejected"),
                                "commit_failure": result,
                            }]
                        ledger.mark_unit_persisted(
                            workspace_dir, unit_id=cid, candidate_sha256=result["changeset_sha256"],
                            pass_review_id=approval["review_id"] if approval else None,
                            result_ref=result["receipt_path"],
                        )
                        recorder = getattr(budget_envelope, "timeline_recorder", None)
                        if recorder is not None:
                            recorder.record_point(trigger="commit", force_snapshot=False)
                        return "persisted", card_invocations, []

                prompt = (
                    f"{base_prompt}\nRevise the candidate against the documented findings.\n"
                    f"{json.dumps(card_findings, ensure_ascii=False)}\n{staging_note}" + _BENCHMARK_CLI_NOTE
                )
        except Exception as exc:
            stop.set()
            return "infra_failed", card_invocations, [{
                "card_id": cid, "round": round_idx, "code": "card_contract_failure", "detail": str(exc)
            }]
        return "blocked", card_invocations, [{"card_id": cid, **item} for item in card_findings]

    wave = expansions = 0
    while any(state == "pending" for state in states.values()):
        ready = [
            cid for cid, state in states.items() if state == "pending"
            and all(states[dep] == "persisted" for dep in cards[cid]["depends_on"])
        ]
        if not ready:
            for cid, state in tuple(states.items()):
                if state == "pending":
                    states[cid] = "blocked"
            findings.append({"code": "dependency_not_persisted"})
            break
        wave += 1
        workers = min(budget_envelope.max_concurrency, len(ready))
        wave_findings = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(run_card, cid, wave, workers, list(cards).index(cid)): cid for cid in ready}
            for future in as_completed(futures):
                cid = futures[future]
                states[cid], sessions, wave_findings[cid] = future.result()
                invocations.extend(sessions)
        for cid in ready:
            findings.extend(wave_findings[cid])
        if "infra_failed" in states.values():
            return finalize("infra_failed", error=next(item["code"] for item in findings
                            if states.get(item.get("card_id")) == "infra_failed"))
        if "budget_exhausted" in states.values():
            return finalize("budget_exhausted")
        if spec.use_task_lead and len(cards) > 1 and expansions < 2:
            reconcile_file = wb / "lead_reconcile.json"
            reconcile_file.unlink(missing_ok=True)
            reconciliation = session("task_lead_reconcile", f"wb_w{wave}_lead_reconcile", (
                f"{base_prompt}\nCard states {json.dumps(states)}. "
                f"Write {reconcile_file} with action finalize or expand_or_redispatch with additional cards. "
                "Bridge only remaining material interfaces or requirements."
            ), wb, write_denied_paths=(wb / "cards", wb / "reviews", wb / "packets", db))
            invocations.append(reconciliation)
            if reconciliation["returncode"]:
                return finalize("budget_exhausted" if reconciliation["timed_out"] else "infra_failed", error="reconcile_failed")
            try:
                action = json.loads(reconcile_file.read_text())["action"]
                if action == "expand_or_redispatch":
                    register(*_read_card_plan(reconcile_file))
                    expansions += 1
                elif action != "finalize":
                    raise ValueError(f"Unknown reconcile action: {action!r}")
            except (OSError, KeyError, TypeError, ValueError) as exc:
                findings.append({"code": "invalid_reconciliation", "detail": str(exc)})
                return finalize("infra_failed", error="invalid_reconciliation")

    if any(state == "blocked" for state in states.values()):
        return finalize("unresolved_gate_blocked")
    return finalize("built" if "persisted" in states.values() else "abstained_unidentifiable")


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
    allow_astra: bool = False,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
) -> dict[str, Any]:
    """Dispatch an agent paradigm or ablation under a unified stage budget, routing config, and live timeline."""
    routing_config = resolve_routing_config(
        routing_profile=routing_profile,
        routing_config_path=routing_config_path,
        host_cmd=host_cmd,
        cli_harness=cli_harness,
        allow_astra=allow_astra,
    )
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
    try:
        if spec.key in {"direct_autonomous", "strict_single_agent"}:
            out = run_direct_autonomous(
                spec=spec,
                workspace_dir=workspace_dir,
                control_dir=control_dir,
                routing_config=routing_config,
                budget_envelope=budget_envelope,
                allow_degraded_sandbox=allow_degraded_sandbox,
                require_complete_telemetry=require_complete_telemetry,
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
            )
        elif spec.key in {
            "lci_workbench",
            "ablation_no_closure_gate",
            "ablation_no_independent_review",
            "ablation_autonomous_review_gate",
            "ablation_single_author_gated",
            "frozen_rule_transfer",
        }:
            out = run_workbench_method(
                spec=spec,
                workspace_dir=workspace_dir,
                control_dir=control_dir,
                routing_config=routing_config,
                budget_envelope=budget_envelope,
                allow_degraded_sandbox=allow_degraded_sandbox,
                require_complete_telemetry=require_complete_telemetry,
            )
        else:
            raise ValueError(f"No CLI execution driver registered for paradigm {spec.name!r} ({spec.key})")
    finally:
        tl_summary = recorder.close()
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
    "run_workbench_method",
]
