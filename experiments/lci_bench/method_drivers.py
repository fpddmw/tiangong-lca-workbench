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

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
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
from .schemas import atomic_write_json
from .state_gate import check_state_closure
from .store import TidasStore


def resolve_host_cmd_template(
    *,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
) -> str:
    """Backward-compatible wrapper resolving a single CLI command template."""
    rcfg = resolve_routing_config(host_cmd=host_cmd, cli_harness=cli_harness)
    return build_host_command(rcfg.default_chain[0])


def _staged_dataset_files(staging_dir: Path) -> list[Path]:
    if not staging_dir.is_dir():
        return []
    return sorted(p for p in staging_dir.rglob("*.json") if p.is_file())


def _manifest_declares_all_abstained(manifest_path: Path) -> bool:
    if not manifest_path.is_file():
        return False
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    targets = doc.get("targets") or []
    return bool(targets) and all(
        isinstance(t, dict) and t.get("status") == "abstained_unidentifiable"
        for t in targets
    )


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

    for attempt_idx, base_ep in enumerate(chain, start=1):
        eff_policy = subagent_policy if subagent_policy != "default" else base_ep.subagent_policy
        ep = base_ep.with_subagent_policy(eff_policy)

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
                        shell=True,
                        extra_env=env_map,
                        pythonpath_entries=(EXPERIMENTS_DIR, BIN_DIR),
                        timeout_seconds=session_timeout,
                        allow_degraded=allow_degraded_sandbox,
                    )
                    rc = proc.returncode
                    stdout_text = proc.stdout or ""
                    stderr_text = proc.stderr or ""
                except subprocess.TimeoutExpired as exc:
                    timed_out = True
                    rc = 124
                    stdout_text = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
                    stderr_text = ((exc.stderr or "") if isinstance(exc.stderr, str) else "") + "\nTimeoutExpired"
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

        (logs_dir / f"{session_id}_{role}_a{attempt_idx}.stdout.log").write_text(stdout_text, encoding="utf-8")
        (logs_dir / f"{session_id}_{role}_a{attempt_idx}.stderr.log").write_text(stderr_text, encoding="utf-8")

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

        if rc == 0 or timed_out or not routing_config.allow_cross_pool_failover:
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
        + "  `python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n"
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
        + "  `python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n"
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
        "to `.modular_rag/01_evidence.json`.\n"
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
        "Write exact mapped entity/unit bindings to `.modular_rag/02_mapping.json`.\n"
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
        "`python3 -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate`\n"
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


def _normalize_card_entries(raw_cards: Any, *, default_title: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(raw_cards, list):
        for idx, item in enumerate(raw_cards, start=1):
            if isinstance(item, str) and item.strip():
                cid = item.strip()
                entries.append(
                    {"card_id": cid, "title": cid, "scope": "", "depends_on": [], "shared_flow_bindings": []}
                )
            elif isinstance(item, dict):
                cid = str(item.get("card_id") or item.get("id") or item.get("target_id") or f"CARD-{idx:02d}").strip()
                deps = [str(d).strip() for d in (item.get("depends_on") or ()) if str(d).strip()]
                entries.append(
                    {
                        "card_id": cid,
                        "title": str(item.get("title") or item.get("label") or cid).strip(),
                        "scope": str(item.get("scope") or item.get("scope_summary") or item.get("goal") or "").strip(),
                        "depends_on": deps,
                        "shared_flow_bindings": list(item.get("shared_flow_bindings") or ()),
                    }
                )
    if not entries:
        entries.append(
            {
                "card_id": "CARD-MAIN",
                "title": default_title,
                "scope": "Stage primary objective",
                "depends_on": [],
                "shared_flow_bindings": [],
            }
        )
    return entries


def _parse_workbench_cards(cards_path: Path, *, default_title: str) -> tuple[list[dict[str, Any]], list[Any], bool]:
    if not cards_path.is_file():
        return _normalize_card_entries([], default_title=default_title), [], False
    try:
        doc = json.loads(cards_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _normalize_card_entries([], default_title=default_title), [], False
    if isinstance(doc, list):
        return _normalize_card_entries(doc, default_title=default_title), [], False
    if isinstance(doc, dict):
        return (
            _normalize_card_entries(doc.get("cards"), default_title=default_title),
            list(doc.get("shared_flows") or ()),
            bool(doc.get("reconcile_after_wave", False)),
        )
    return _normalize_card_entries([], default_title=default_title), [], False


def _reset_and_copy_staging(src_dir: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    if not src_dir.is_dir():
        return
    for fp in sorted(p for p in src_dir.rglob("*.json") if p.is_file()):
        rel = fp.relative_to(src_dir)
        out = dst_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fp, out)


def _sync_root_to_card_if_needed(root_staging: Path, card_staging: Path) -> None:
    if not _staged_dataset_files(card_staging) and _staged_dataset_files(root_staging):
        _reset_and_copy_staging(root_staging, card_staging)
        shutil.rmtree(root_staging)
        root_staging.mkdir(parents=True, exist_ok=True)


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
    """LCI-Workbench & gated ablations using Task Lead waves, parallel Authors, Seatbelt Review & H_t commit."""
    from method_workbench.bin import ledger, offline_store_bridge, seatbelt_reviewer

    t0 = time.monotonic()
    wb_dir = workspace_dir / ".workbench"
    wb_dir.mkdir(parents=True, exist_ok=True)
    prompts_dir = workspace_dir / ".cli_prompts"
    db_dir = workspace_dir / "db"
    staging_dir = workspace_dir / "staging"
    corpus_dir = workspace_dir / "corpus"
    manifest_path = workspace_dir / "submission_manifest.json"
    base_prompt = (workspace_dir / "STAGE_PROMPT.md").read_text(encoding="utf-8")

    task_id = f"task-{spec.key}"
    ledger.upsert_task(workspace_dir, task_id=task_id, title=f"{spec.name} stage task", scope={"paradigm": spec.name})

    max_rounds = max(1, int(spec.max_review_rounds)) if spec.enable_independent_review else 1
    max_expansion_waves = 2
    invocations: list[dict[str, Any]] = []

    cards_file = wb_dir / "demand_cards.json"
    if spec.use_task_lead:
        p_lead = (
            f"{base_prompt}\n## Workbench Role: Task Lead (`{spec.name}`)\n"
            "Inspect `public_goal.json`, `db/`, and `corpus/`. Dynamically decide whether to handle as 1 unit or decompose into coupled work cards "
            "with explicit dependencies and shared boundary flows.\n"
            f"Write structured JSON to `{cards_file}`: "
            '`{"shared_flows": [...], "reconcile_after_wave": false, "cards": [{"card_id": "CARD-01", "title": "...", "scope": "...", "depends_on": []}]}` '
            "(do NOT fabricate or directly write dataset JSONs).\n"
        )
        inv_lead = _invoke_cli_session(
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            role="task_lead",
            session_id="wb_s01_lead",
            prompt_text=p_lead,
            prompt_file=prompts_dir / "wb_01_task_lead.md",
            writable_roots=(workspace_dir,),
            extra_format={"paradigm": spec.name},
            allow_degraded_sandbox=allow_degraded_sandbox,
        )
        invocations.append(inv_lead)
        if inv_lead["returncode"] != 0:
            term = offline_store_bridge.enforce_terminal_status(
                review_round=0,
                verdict="blocked",
                budget_exhausted=inv_lead["timed_out"],
                infra_failed=not inv_lead["timed_out"],
            )
            return _finalize_telemetry_gate(
                {
                    "exit_code": inv_lead["returncode"],
                    "terminal_status": term,
                    "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                    "blocking_findings": [],
                    "invocations": _strip_io_fields(invocations),
                },
                require_complete_telemetry=require_complete_telemetry,
            )

    initial_cards, shared_flows, reconcile_requested = _parse_workbench_cards(cards_file, default_title=spec.name)
    cards_by_id: dict[str, dict[str, Any]] = {}
    card_states: dict[str, str] = {}
    card_indices: dict[str, int] = {}
    card_order: list[str] = []

    def _register_cards(entries: list[dict[str, Any]], *, shared: list[Any], reset_existing: bool = False) -> None:
        for entry in entries:
            cid = entry["card_id"]
            if cid not in cards_by_id:
                card_indices[cid] = len(card_order)
                card_order.append(cid)
                card_states[cid] = "pending"
            elif reset_existing:
                card_states[cid] = "pending"
            cards_by_id[cid] = entry
            cdir = wb_dir / "cards" / cid
            cstaging = cdir / "staging"
            cstaging.mkdir(parents=True, exist_ok=True)
            ledger.upsert_unit(
                workspace_dir,
                unit_id=cid,
                task_id=task_id,
                title=entry["title"],
                run_dir=f".workbench/cards/{cid}",
            )
            atomic_write_json(
                cdir / "demand.json",
                {
                    "card_id": cid,
                    "title": entry["title"],
                    "scope": entry["scope"],
                    "depends_on": entry["depends_on"],
                    "shared_flows": shared,
                    "shared_flow_bindings": entry.get("shared_flow_bindings") or [],
                },
            )

    _register_cards(initial_cards, shared=shared_flows)

    final_verdict = "needs_revision"
    final_blocking: list[dict[str, Any]] = []
    final_round = 0
    requested_terminal: str | None = None
    any_committed = False
    wave_idx = 0
    expansion_waves_used = 0
    reconcile_file = wb_dir / "lead_reconcile.json"

    def _run_author_for_card(
        entry: dict[str, Any],
        *,
        wave_num: int,
        single_legacy_card: bool,
        parallel_workers: int,
    ) -> dict[str, Any]:
        cid = entry["card_id"]
        cdir = wb_dir / "cards" / cid
        cstaging = cdir / "staging"
        cfile = cdir / "demand.json"
        sid = "wb_s02_author" if (single_legacy_card and wave_num == 1) else f"wb_w{wave_num}_{cid}_author"
        cards_hint = (
            f"Read your assigned work card contract `{cfile}` (and `{cards_file}` if present).\n"
            "- Current live database entities (including prior waves) are in `db/`.\n"
            f"- Stage ONLY this card's TIDAS JSON datasets inside `{cstaging}` (or `staging/` for single-card runs).\n"
            if spec.use_task_lead
            else f"- Stage TIDAS JSON datasets inside `{cstaging}` (or `staging/`).\n"
        )
        p_author = (
            f"{base_prompt}\n## Workbench Role: Data Author (`{spec.name}` | Card `{cid}`)\n"
            f"{cards_hint}"
            "Also write `submission_manifest.json` if recording unidentifiable abstentions. "
            "Stop at staging so the closure gate & independent Reviewer inspect before commit.\n"
        )
        return _invoke_cli_session(
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            role="author",
            session_id=sid,
            prompt_text=p_author,
            prompt_file=prompts_dir / f"{sid}.md",
            writable_roots=(workspace_dir,),
            parallel_workers=parallel_workers,
            card_index=card_indices[cid],
            subagent_policy="default" if spec.allow_native_subagents else "disabled",
            extra_format={"paradigm": spec.name, "card_id": cid, "card_staging_dir": str(cstaging)},
            extra_env={
                "LCI_BENCH_CARD_ID": cid,
                "LCI_BENCH_CARD_FILE": str(cfile),
                "LCI_BENCH_CARD_STAGING": str(cstaging),
            },
            allow_degraded_sandbox=allow_degraded_sandbox,
        )

    while True:
        pending_cards = [cards_by_id[cid] for cid in card_order if card_states.get(cid) == "pending"]
        if not pending_cards:
            break
        wave_idx += 1
        ready_wave = [
            c
            for c in pending_cards
            if all(card_states.get(dep) in {"persisted", "abstained"} for dep in c.get("depends_on") or ())
        ]
        if not ready_wave:
            for c in pending_cards:
                card_states[c["card_id"]] = "blocked"
            final_verdict = "blocked"
            final_blocking.append({"code": "dependency_deadlock", "detail": "Upstream dependency blocked or cyclic."})
            break

        single_legacy_card = len(ready_wave) == 1 and len(cards_by_id) == 1 and wave_idx == 1
        author_runs: dict[str, dict[str, Any]] = {}
        for c in ready_wave:
            cid = c["card_id"]
            author_runs[cid] = ledger.create_run(workspace_dir, unit_id=cid, task_id=task_id, role="executor", status="running")

        wave_invocations: list[tuple[dict[str, Any], dict[str, Any]]] = []
        n_workers = min(max(1, budget_envelope.max_concurrency), len(ready_wave))
        if len(ready_wave) == 1:
            c0 = ready_wave[0]
            inv0 = _run_author_for_card(c0, wave_num=wave_idx, single_legacy_card=single_legacy_card, parallel_workers=1)
            wave_invocations.append((c0, inv0))
        else:
            with ThreadPoolExecutor(max_workers=n_workers) as pool:
                fut_pairs = [
                    (c, pool.submit(_run_author_for_card, c, wave_num=wave_idx, single_legacy_card=False, parallel_workers=n_workers))
                    for c in ready_wave
                ]
                for c, fut in fut_pairs:
                    wave_invocations.append((c, fut.result()))

        for c, inv_auth in wave_invocations:
            cid = c["card_id"]
            invocations.append(inv_auth)
            ledger.update_run(
                workspace_dir,
                author_runs[cid]["run_id"],
                status="succeeded" if inv_auth["returncode"] == 0 else "failed",
            )
            if inv_auth["returncode"] != 0:
                card_states[cid] = "blocked"
                if inv_auth["timed_out"]:
                    term = offline_store_bridge.enforce_terminal_status(
                        review_round=final_round,
                        verdict="blocked",
                        budget_exhausted=True,
                    )
                    return _finalize_telemetry_gate(
                        {
                            "exit_code": inv_auth["returncode"],
                            "terminal_status": term,
                            "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                            "blocking_findings": final_blocking,
                            "invocations": _strip_io_fields(invocations),
                        },
                        require_complete_telemetry=require_complete_telemetry,
                    )

        for c in ready_wave:
            cid = c["card_id"]
            if card_states.get(cid) == "blocked":
                continue
            cdir = wb_dir / "cards" / cid
            cstaging = cdir / "staging"
            cfile = cdir / "demand.json"
            if len(ready_wave) == 1:
                _sync_root_to_card_if_needed(staging_dir, cstaging)

            card_committed = False
            card_abstained = False
            card_verdict = "needs_revision"
            card_blocking: list[dict[str, Any]] = []
            card_round = 0

            for round_idx in range(1, max_rounds + 1):
                card_round = round_idx
                final_round = max(final_round, round_idx)
                _reset_and_copy_staging(cstaging, staging_dir)
                staged_files = _staged_dataset_files(staging_dir)

                if not staged_files and _manifest_declares_all_abstained(manifest_path):
                    closure = check_state_closure(
                        db_dir, staging_dir, corpus_dir, manifest_path=manifest_path, require_manifest=False
                    )
                    if not spec.enable_closure_gate or closure.get("ok"):
                        card_verdict = "pass"
                        card_blocking = []
                        card_abstained = True
                        requested_terminal = requested_terminal or "abstained_unidentifiable"
                        break

                closure = check_state_closure(
                    db_dir, staging_dir, corpus_dir, manifest_path=manifest_path if manifest_path.is_file() else None, require_manifest=False
                )
                if spec.enable_closure_gate and not closure.get("ok"):
                    card_verdict = "needs_revision"
                    card_blocking = list(closure.get("issues") or [])
                    if round_idx < max_rounds and spec.enable_independent_review:
                        fb_path = cdir / f"round_{round_idx}_closure_feedback.json"
                        atomic_write_json(fb_path, {"card_id": cid, "round": round_idx, "gate": "closure", "blocking_findings": card_blocking})
                        rev_sid = f"wb_revise_r{round_idx}" if single_legacy_card else f"wb_w{wave_idx}_{cid}_revise_r{round_idx}"
                        inv_fix = _invoke_cli_session(
                            routing_config=routing_config,
                            budget_envelope=budget_envelope,
                            workspace_dir=workspace_dir,
                            control_dir=control_dir,
                            role="author_revise",
                            session_id=rev_sid,
                            prompt_text=(
                                f"Fix physical/closure gate errors for card `{cid}` in `{cstaging}` before review:\n"
                                f"{json.dumps(card_blocking, ensure_ascii=False, indent=2)}\n"
                            ),
                            prompt_file=prompts_dir / f"{rev_sid}.md",
                            writable_roots=(workspace_dir,),
                            card_index=card_indices[cid],
                            extra_format={"paradigm": spec.name, "card_id": cid, "card_staging_dir": str(cstaging)},
                            extra_env={"LCI_BENCH_CARD_ID": cid, "LCI_BENCH_CARD_FILE": str(cfile), "LCI_BENCH_CARD_STAGING": str(cstaging)},
                            allow_degraded_sandbox=allow_degraded_sandbox,
                        )
                        invocations.append(inv_fix)
                        if len(ready_wave) == 1:
                            _sync_root_to_card_if_needed(staging_dir, cstaging)
                        if inv_fix["returncode"] != 0:
                            card_states[cid] = "blocked"
                            if inv_fix["timed_out"]:
                                term = offline_store_bridge.enforce_terminal_status(
                                    review_round=card_round,
                                    verdict="blocked",
                                    blocking_findings=card_blocking,
                                    budget_exhausted=True,
                                )
                                return _finalize_telemetry_gate(
                                    {
                                        "exit_code": inv_fix["returncode"],
                                        "terminal_status": term,
                                        "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                                        "blocking_findings": card_blocking,
                                        "review_round": card_round,
                                        "invocations": _strip_io_fields(invocations),
                                    },
                                    require_complete_telemetry=require_complete_telemetry,
                                )
                            break
                        continue
                    break

                if not spec.enable_independent_review:
                    commit_res = commit_staged_changeset(
                        workspace_dir,
                        enable_state_gate=spec.enable_closure_gate,
                        enable_review_gate=False,
                        require_manifest=False,
                    )
                    card_committed = bool(commit_res.get("committed"))
                    if card_committed:
                        card_verdict = "pass"
                        card_blocking = []
                        any_committed = True
                        ledger.upsert_unit(workspace_dir, unit_id=cid, status="persisted_draft", result_ref=str(commit_res.get("receipt_path") or "committed"))
                    else:
                        card_verdict = "needs_revision"
                        card_blocking = list(commit_res.get("issues") or [{"detail": commit_res.get("reason", "Commit failed")}])
                    break

                rev_dir = wb_dir / "reviews" / (f"round_{round_idx}" if single_legacy_card else f"{cid}_round_{round_idx}")
                rev_dir.mkdir(parents=True, exist_ok=True)
                frozen = freeze_review_packet(
                    staging_dir,
                    manifest_path if manifest_path.is_file() else None,
                    closure,
                    workspace_dir / "packets",
                    db_dir=db_dir,
                    corpus_dir=corpus_dir,
                )
                cand_sha = str(frozen["changeset_sha256"])
                ht_digest = str(frozen.get("state_commit_hash") or "")
                review_id = f"rev-{cid}-r{round_idx}-{cand_sha[:8]}"
                ledger.create_review(
                    workspace_dir,
                    review_id=review_id,
                    unit_id=cid,
                    run_id=author_runs[cid]["run_id"],
                    candidate_sha256=cand_sha,
                    artifacts=[{"frozen_packet": str(frozen["packet_path"])}],
                    question=f"Independent audit for card {cid}: closure, balances, dimensions, supplier compatibility, and corpus anchors.",
                )

                rev_packet_clean = seatbelt_reviewer.strip_author_cot(frozen["packet"])
                clean_pkt_path = rev_dir / "cot_stripped_packet.json"
                atomic_write_json(clean_pkt_path, rev_packet_clean)
                verdict_file = rev_dir / "verdict.json"

                rev_sid = f"wb_rev_r{round_idx}" if single_legacy_card else f"wb_w{wave_idx}_{cid}_rev_r{round_idx}"
                rev_prompt = (
                    f"# Independent OS-Seatbelt Read-Only Scientific Review (`{cid}`, Round {round_idx}/{max_rounds})\n\n"
                    f"- CoT-stripped frozen candidate packet: `{clean_pkt_path}`\n"
                    f"- Candidate SHA-256: `{cand_sha}` | H_t: `{ht_digest}`\n"
                    "- Write permissions to `db/` and staging dirs are DENIED by macOS Seatbelt.\n"
                    "- Inspect `corpus/` and `db/` read-only, then write JSON "
                    "`{\"verdict\": \"pass\"|\"needs_revision\"|\"blocked\", \"summary\": \"...\", \"blocking_findings\": [...]}` "
                    f"to `{verdict_file}`.\n"
                )
                rev_run = ledger.create_run(workspace_dir, unit_id=cid, task_id=task_id, role="reviewer", status="running")
                inv_rev = _invoke_cli_session(
                    routing_config=routing_config,
                    budget_envelope=budget_envelope,
                    workspace_dir=workspace_dir,
                    control_dir=control_dir,
                    role="independent_reviewer",
                    session_id=rev_sid,
                    prompt_text=rev_prompt,
                    prompt_file=prompts_dir / f"{rev_sid}.md",
                    writable_roots=(rev_dir,),
                    write_denied_paths=(db_dir, staging_dir, cstaging),
                    card_index=card_indices[cid],
                    subagent_policy="disabled",
                    extra_format={
                        "paradigm": spec.name,
                        "packet_file": str(clean_pkt_path),
                        "verdict_file": str(verdict_file),
                        "card_id": cid,
                    },
                    extra_env={"LCI_BENCH_CARD_ID": cid},
                    allow_degraded_sandbox=allow_degraded_sandbox,
                )
                invocations.append(inv_rev)
                ledger.update_run(workspace_dir, rev_run["run_id"], status="succeeded" if inv_rev["returncode"] == 0 else "failed")

                if inv_rev["returncode"] != 0:
                    card_verdict = "blocked"
                    card_blocking = [{"code": "reviewer_cli_failed", "detail": inv_rev["stderr"][:400]}]
                    if inv_rev["timed_out"]:
                        term = offline_store_bridge.enforce_terminal_status(
                            review_round=card_round,
                            verdict="blocked",
                            blocking_findings=card_blocking,
                            budget_exhausted=True,
                        )
                        return _finalize_telemetry_gate(
                            {
                                "exit_code": inv_rev["returncode"],
                                "terminal_status": term,
                                "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                                "blocking_findings": card_blocking,
                                "review_round": card_round,
                                "invocations": _strip_io_fields(invocations),
                            },
                            require_complete_telemetry=require_complete_telemetry,
                        )
                    break

                raw_verdict_txt = verdict_file.read_text(encoding="utf-8") if verdict_file.is_file() else inv_rev["stdout"]
                parsed = parse_reviewer_verdict(raw_verdict_txt)
                card_verdict = str(parsed["verdict"])
                card_blocking = list(parsed["blocking_findings"])

                receipt = {
                    **parsed,
                    "review_id": review_id,
                    "card_id": cid,
                    "packet_path": str(frozen["packet_path"]),
                    "packet_sha256": frozen["packet_sha256"],
                    "changeset_sha256": cand_sha,
                    "dependency_state_s_t": frozen.get("dependency_state_s_t"),
                    "evidence_snapshot_digest": frozen.get("evidence_snapshot_digest"),
                    "state_commit_hash": ht_digest,
                }
                atomic_write_json(rev_dir / "review_receipt.json", receipt)
                ledger.update_review(
                    workspace_dir,
                    review_id,
                    reviewer_run_id=rev_run["run_id"],
                    status="completed",
                    verdict=card_verdict,
                    blocking_count=len(card_blocking),
                    blocking_findings=card_blocking,
                    report_path=str(verdict_file),
                )

                if card_verdict == "pass" and not card_blocking:
                    ledger_pass = ledger.verify_pass_review(
                        workspace_dir,
                        unit_id=cid,
                        candidate_sha256=cand_sha,
                        review_id=review_id,
                    )
                    if ledger_pass is None:
                        card_verdict = "needs_revision"
                        card_blocking = [{"code": "ledger_pass_review_mismatch", "detail": "Candidate hash missing PASS record in ledger"}]
                        continue
                    commit_res = commit_staged_changeset(
                        workspace_dir,
                        existing_review_receipt=receipt,
                        enable_state_gate=spec.enable_closure_gate,
                        enable_review_gate=True,
                        require_manifest=False,
                    )
                    card_committed = bool(commit_res.get("committed"))
                    if card_committed:
                        any_committed = True
                        ledger.mark_unit_persisted(
                            workspace_dir,
                            unit_id=cid,
                            candidate_sha256=cand_sha,
                            pass_review_id=review_id,
                            result_ref=str(commit_res.get("receipt_path") or "committed"),
                        )
                        break
                    card_verdict = "needs_revision"
                    card_blocking = [{"code": commit_res.get("error_code", "commit_rejected"), "detail": commit_res.get("reason", "")}]

                if round_idx < max_rounds:
                    fb_path = cdir / f"round_{round_idx}_review_feedback.json"
                    atomic_write_json(fb_path, receipt)
                    fix_sid = f"wb_revise_r{round_idx}" if single_legacy_card else f"wb_w{wave_idx}_{cid}_revise_r{round_idx}"
                    inv_fix = _invoke_cli_session(
                        routing_config=routing_config,
                        budget_envelope=budget_envelope,
                        workspace_dir=workspace_dir,
                        control_dir=control_dir,
                        role="author_revise",
                        session_id=fix_sid,
                        prompt_text=(
                            f"# Author Revision Required (`{cid}`, Round {round_idx}/{max_rounds})\n\n"
                            f"Address all Reviewer blocking findings from `{fb_path}`:\n"
                            f"{json.dumps(card_blocking, ensure_ascii=False, indent=2)}\n"
                            f"Update `{cstaging}` (or `staging/`) and `submission_manifest.json` if needed.\n"
                        ),
                        prompt_file=prompts_dir / f"{fix_sid}.md",
                        writable_roots=(workspace_dir,),
                        card_index=card_indices[cid],
                        extra_format={"paradigm": spec.name, "card_id": cid, "card_staging_dir": str(cstaging)},
                        extra_env={"LCI_BENCH_CARD_ID": cid, "LCI_BENCH_CARD_FILE": str(cfile), "LCI_BENCH_CARD_STAGING": str(cstaging)},
                        allow_degraded_sandbox=allow_degraded_sandbox,
                    )
                    invocations.append(inv_fix)
                    if len(ready_wave) == 1:
                        _sync_root_to_card_if_needed(staging_dir, cstaging)
                    if inv_fix["returncode"] != 0:
                        card_states[cid] = "blocked"
                        if inv_fix["timed_out"]:
                            term = offline_store_bridge.enforce_terminal_status(
                                review_round=card_round,
                                verdict="blocked",
                                blocking_findings=card_blocking,
                                budget_exhausted=True,
                            )
                            return _finalize_telemetry_gate(
                                {
                                    "exit_code": inv_fix["returncode"],
                                    "terminal_status": term,
                                    "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                                    "blocking_findings": card_blocking,
                                    "review_round": card_round,
                                    "invocations": _strip_io_fields(invocations),
                                },
                                require_complete_telemetry=require_complete_telemetry,
                            )
                        break

            if card_abstained:
                card_states[cid] = "abstained"
            elif card_committed:
                card_states[cid] = "persisted"
            else:
                card_states[cid] = "blocked"
                final_blocking.extend(card_blocking)

        wave_had_block = any(card_states.get(c["card_id"]) == "blocked" for c in ready_wave)
        still_pending = any(st == "pending" for st in card_states.values())
        should_reconcile = bool(
            spec.use_task_lead
            and expansion_waves_used < max_expansion_waves
            and (len(cards_by_id) > 1 or reconcile_requested or (wave_had_block and not still_pending))
        )
        if should_reconcile:
            db_snapshot_keys = [e["key"] for e in TidasStore(db_dir).list_entities(limit=200)]
            rec_sid = f"wb_w{wave_idx}_lead_reconcile"
            p_rec = (
                f"{base_prompt}\n## Workbench Role: Task Lead Reconciliation (After Wave {wave_idx})\n"
                f"- Card statuses: `{json.dumps(card_states, ensure_ascii=False)}`\n"
                f"- Blocking findings (if any): `{json.dumps(final_blocking, ensure_ascii=False)}`\n"
                f"- Current `db/` entities sample count: {len(db_snapshot_keys)}\n"
                f"Write `{reconcile_file}` with either `{{\"action\": \"finalize\"}}` OR "
                '`{"action": "expand_or_redispatch", "shared_flows": [...], "cards": [{"card_id": "...", "title": "...", "scope": "...", "depends_on": [...]}]}`.\n'
            )
            inv_rec = _invoke_cli_session(
                routing_config=routing_config,
                budget_envelope=budget_envelope,
                workspace_dir=workspace_dir,
                control_dir=control_dir,
                role="task_lead_reconcile",
                session_id=rec_sid,
                prompt_text=p_rec,
                prompt_file=prompts_dir / f"{rec_sid}.md",
                writable_roots=(workspace_dir,),
                extra_format={"paradigm": spec.name},
                allow_degraded_sandbox=allow_degraded_sandbox,
            )
            invocations.append(inv_rec)
            if inv_rec["timed_out"]:
                term = offline_store_bridge.enforce_terminal_status(
                    review_round=final_round,
                    verdict="blocked",
                    blocking_findings=final_blocking,
                    budget_exhausted=True,
                )
                return _finalize_telemetry_gate(
                    {
                        "exit_code": inv_rec["returncode"],
                        "terminal_status": term,
                        "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
                        "blocking_findings": final_blocking,
                        "review_round": final_round,
                        "invocations": _strip_io_fields(invocations),
                    },
                    require_complete_telemetry=require_complete_telemetry,
                )
            if reconcile_file.is_file():
                try:
                    rec_doc = json.loads(reconcile_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    rec_doc = {}
                reconcile_file.unlink(missing_ok=True)
                if isinstance(rec_doc, dict) and str(rec_doc.get("action") or "").strip().lower() == "expand_or_redispatch":
                    exp_cards = _normalize_card_entries(rec_doc.get("cards"), default_title="Bridge card")
                    exp_flows = list(rec_doc.get("shared_flows") or shared_flows)
                    _register_cards(exp_cards, shared=exp_flows, reset_existing=True)
                    expansion_waves_used += 1
                    reconcile_requested = bool(rec_doc.get("reconcile_after_wave", False))

    all_ok = all(st in {"persisted", "abstained"} for st in card_states.values()) and bool(card_states)
    final_verdict = "pass" if (all_ok and not final_blocking) else "needs_revision"
    final_req_status = (
        requested_terminal
        if (all_ok and not any_committed and requested_terminal == "abstained_unidentifiable")
        else ("built" if (all_ok and any_committed) else None)
    )
    terminal_status = offline_store_bridge.enforce_terminal_status(
        review_round=final_round,
        verdict=final_verdict,
        blocking_findings=final_blocking,
        requested_status=final_req_status,
    )
    return _finalize_telemetry_gate(
        {
            "exit_code": 0 if (terminal_status in {"built", "updated", "abstained_unidentifiable"}) else 1,
            "terminal_status": terminal_status,
            "telemetry": _aggregate_invocations(invocations, t0, budget_envelope=budget_envelope, routing_config=routing_config, spec=spec),
            "blocking_findings": final_blocking,
            "review_round": final_round,
            "verdict": final_verdict,
            "card_states": dict(card_states),
            "invocations": _strip_io_fields(invocations),
        },
        require_complete_telemetry=require_complete_telemetry,
    )


def dispatch_agent_paradigm(
    *,
    spec: Any,
    workspace_dir: Path,
    control_dir: Path,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
    routing_profile: str | None = None,
    routing_config_path: Path | None = None,
    timeout_seconds: int = 2400,
    max_cumulative_agent_seconds: float | None = None,
    max_stage_tokens: int | None = None,
    max_concurrency: int = 4,
    allow_astra: bool = False,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
) -> dict[str, Any]:
    """Dispatch an agent paradigm or ablation under a unified stage budget and routing config."""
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

    if spec.key in {"direct_autonomous", "strict_single_agent"}:
        return run_direct_autonomous(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
    if spec.key == "native_orchestrator":
        return run_native_orchestrator(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
    if spec.key == "modular_rag_lca":
        return run_modular_rag_lca(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
    if spec.key == "role_pipeline_mas":
        return run_role_pipeline_mas(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
    if spec.key in {
        "lci_workbench",
        "ablation_no_closure_gate",
        "ablation_no_independent_review",
        "ablation_autonomous_review_gate",
        "ablation_single_author_gated",
        "frozen_rule_transfer",
    }:
        return run_workbench_method(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            routing_config=routing_config,
            budget_envelope=budget_envelope,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
    raise ValueError(f"No CLI execution driver registered for paradigm {spec.name!r} ({spec.key})")


__all__ = [
    "dispatch_agent_paradigm",
    "resolve_host_cmd_template",
    "run_direct_autonomous",
    "run_modular_rag_lca",
    "run_native_orchestrator",
    "run_role_pipeline_mas",
    "run_workbench_method",
]
