#!/usr/bin/env python3
"""Unified CLI entrypoint for LCI Benchmark pre-flight diagnostics, stage preparation, execution & blinded evaluation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPERIMENTS_DIR = REPO_ROOT
if str(EXPERIMENTS_DIR) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS_DIR))

from lci_bench.experiment_runner import (  # noqa: E402
    evaluate_stage_run,
    execute_stage_run,
    prepare_stage_run,
    run_readiness_doctor,
)
from lci_bench.judge_backends import PROVIDER_DEFAULT_KEY_ENVS, ToolCallingLLMJudgeBackend  # noqa: E402
from lci_bench.paradigm_configs import PARADIGM_SPECS, get_paradigm_spec
from lci_bench.timeline_checkpoints import DEFAULT_TIME_GRID_SECONDS, DEFAULT_TOKEN_GRID, evaluate_stage_timeline  # noqa: E402


def _make_judge_backend(
    role_id: str,
    provider: str | None,
    model: str | None,
    base_url: str | None,
    api_key_env: str | None,
) -> ToolCallingLLMJudgeBackend | None:
    if not provider or not model:
        return None
    default_env = PROVIDER_DEFAULT_KEY_ENVS.get(provider, "OPENAI_API_KEY")
    return ToolCallingLLMJudgeBackend(
        judge_id=role_id,
        judge_family=f"{provider}:{model}",
        model=model,
        provider=provider,
        base_url=base_url,
        api_key_env=api_key_env or default_env,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LCI Benchmark unified experiment orchestrator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Audit Set A/B dataset, open_corpus_pool, shared science assets, and env readiness.")

    p_prep = sub.add_parser("prepare-stage", help="Materialize an isolated, memory-wiped stage workspace.")
    p_prep.add_argument("--split", required=True, choices=["set_a", "set_b"])
    p_prep.add_argument("--episode", required=True)
    p_prep.add_argument("--stage", required=True)
    def parse_paradigm(value: str) -> str:
        try:
            return get_paradigm_spec(value).name
        except KeyError as exc:
            raise argparse.ArgumentTypeError(f"Unknown paradigm {value!r}") from exc

    p_prep.add_argument("--paradigm", required=True, type=parse_paradigm, choices=tuple(PARADIGM_SPECS))
    p_prep.add_argument("--out-dir", required=True)
    p_prep.add_argument("--arm", default="B", choices=["A", "B", "C"])
    p_prep.add_argument("--corpus-mode", default="temporally_scoped_open_pool", choices=["temporally_scoped_open_pool", "oracle_assisted"])
    p_prep.add_argument("--maintenance-mode", default="targeted_repair_with_review", choices=["targeted_repair_with_review", "autonomous_diagnosis"])
    p_prep.add_argument("--routing-profile", choices=["homo-codex", "homo-dsh", "homo-gemini"])
    p_prep.add_argument("--replicate-id", default="rep_01")
    p_prep.add_argument("--skip-preflight", action="store_true")
    p_prep.add_argument("--prior-stage-db", default=None)
    p_prep.add_argument("--arm-c-db", default=None)
    p_prep.add_argument(
        "--network-mode",
        choices=("offline", "research_proxy"),
        default="offline",
        help="Network confinement mode for stage execution ('offline' or loopback-only 'research_proxy').",
    )

    p_run = sub.add_parser("run-stage", help="Execute NoOp, DeterministicRule-Repair, or native CLI/routing harness on a prepared stage.")
    p_run.add_argument("--stage-dir", required=True)
    p_run.add_argument("--host-cmd", default=None)
    p_run.add_argument("--cli-harness", choices=["codex", "dsh", "devin", "gemini", "claude"], default=None)
    p_run.add_argument("--routing-profile", choices=["homo-codex", "homo-dsh", "homo-gemini"], default=None)
    p_run.add_argument("--routing-config", default=None)
    p_run.add_argument(
        "--timeout",
        type=int,
        default=14400,
        help="Anti-deadlock wall-clock safety fuse in seconds (default: 14400 = 4 hours; natural completion with no cumulative throttling unless --max-cumulative-agent-seconds is explicitly set).",
    )
    p_run.add_argument("--max-cumulative-agent-seconds", type=float, default=None)
    p_run.add_argument("--max-stage-tokens", type=int, default=None)
    p_run.add_argument("--max-concurrency", type=int, default=4)
    p_run.add_argument("--checkpoint-interval", type=float, default=300.0, help="Periodic APFS CoW checkpoint interval in seconds (commit checkpoints always trigger immediately).")
    p_run.add_argument("--allow-degraded-sandbox", action="store_true")
    p_run.add_argument("--require-complete-telemetry", action="store_true")
    p_run.add_argument("--skip-preflight", action="store_true")
    p_run.add_argument(
        "--network-mode",
        choices=("offline", "research_proxy"),
        default="offline",
        help="Network confinement mode for stage execution ('offline' or loopback-only 'research_proxy').",
    )

    p_eval = sub.add_parser("evaluate-stage", help="Run programmatic verification, blinding, and optional Dual+C LLM Judges.")
    p_eval.add_argument("--stage-dir", required=True)
    p_eval.add_argument("--checkpoint", default=None, help="Optional snapshot_id under .bench_control/checkpoints/ to evaluate.")
    p_eval.add_argument("--programmatic-only", action="store_true")
    p_eval.add_argument("--output-dir", type=Path)
    p_eval.add_argument("--judge-a-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_eval.add_argument("--judge-a-model", default=None)
    p_eval.add_argument("--judge-a-base-url", default=None)
    p_eval.add_argument("--judge-a-key-env", default=None)
    p_eval.add_argument("--judge-b-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_eval.add_argument("--judge-b-model", default=None)
    p_eval.add_argument("--judge-b-base-url", default=None)
    p_eval.add_argument("--judge-b-key-env", default=None)
    p_eval.add_argument("--judge-c-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_eval.add_argument("--judge-c-model", default=None)
    p_eval.add_argument("--judge-c-base-url", default=None)
    p_eval.add_argument("--judge-c-key-env", default=None)
    p_eval.add_argument("--human-adjudications", default=None)

    p_tl = sub.add_parser("evaluate-timeline", help="Evaluate deduplicated periodic/commit checkpoints into Q(t) & Q(Tokens) curves.")
    p_tl.add_argument("--stage-dir", required=True)
    p_tl.add_argument("--time-grid", default=",".join(str(int(x)) for x in DEFAULT_TIME_GRID_SECONDS))
    p_tl.add_argument("--token-grid", default=",".join(str(int(x)) for x in DEFAULT_TOKEN_GRID))
    p_tl.add_argument("--programmatic-only", action="store_true")
    p_tl.add_argument("--output-dir", type=Path)
    p_tl.add_argument("--judge-a-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_tl.add_argument("--judge-a-model", default=None)
    p_tl.add_argument("--judge-a-base-url", default=None)
    p_tl.add_argument("--judge-a-key-env", default=None)
    p_tl.add_argument("--judge-b-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_tl.add_argument("--judge-b-model", default=None)
    p_tl.add_argument("--judge-b-base-url", default=None)
    p_tl.add_argument("--judge-b-key-env", default=None)
    p_tl.add_argument("--judge-c-provider", choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
    p_tl.add_argument("--judge-c-model", default=None)
    p_tl.add_argument("--judge-c-base-url", default=None)
    p_tl.add_argument("--judge-c-key-env", default=None)

    args = parser.parse_args(argv)
    out: dict[str, Any]
    if args.cmd == "doctor":
        out = run_readiness_doctor()
    elif args.cmd == "prepare-stage":
        out = prepare_stage_run(
            split=args.split,
            routing_profile=args.routing_profile,
            episode_id=args.episode,
            stage_id=args.stage,
            paradigm=args.paradigm,
            out_dir=Path(args.out_dir),
            arm=args.arm,
            corpus_mode=args.corpus_mode,
            maintenance_mode=args.maintenance_mode,
            prior_stage_db_dir=Path(args.prior_stage_db) if args.prior_stage_db else None,
            reference_arm_c_db_dir=Path(args.arm_c_db) if args.arm_c_db else None,
            replicate_id=args.replicate_id,
            run_preflight=not bool(args.skip_preflight),
            network_mode=args.network_mode,
        )
    elif args.cmd == "run-stage":
        out = execute_stage_run(
            stage_dir=Path(args.stage_dir),
            host_cmd=args.host_cmd,
            cli_harness=args.cli_harness,
            routing_profile=args.routing_profile,
            routing_config_path=Path(args.routing_config) if args.routing_config else None,
            timeout_seconds=args.timeout,
            max_cumulative_agent_seconds=args.max_cumulative_agent_seconds,
            max_stage_tokens=args.max_stage_tokens,
            max_concurrency=args.max_concurrency,
            checkpoint_interval_seconds=args.checkpoint_interval,
            allow_degraded_sandbox=bool(args.allow_degraded_sandbox),
            require_complete_telemetry=bool(args.require_complete_telemetry),
            require_preflight=not bool(args.skip_preflight),
            network_mode=args.network_mode,
        )
    elif args.cmd == "evaluate-stage":
        ja = jb = jc = None
        if not args.programmatic_only:
            ja = _make_judge_backend("judge-a", args.judge_a_provider, args.judge_a_model, args.judge_a_base_url, args.judge_a_key_env)
            jb = _make_judge_backend("judge-b", args.judge_b_provider, args.judge_b_model, args.judge_b_base_url, args.judge_b_key_env)
            jc = _make_judge_backend("judge-c", args.judge_c_provider, args.judge_c_model, args.judge_c_base_url, args.judge_c_key_env)
            if ja is None or jb is None:
                raise SystemExit("Both --judge-a-* and --judge-b-* are required unless --programmatic-only is set.")
        out = evaluate_stage_run(
            stage_dir=Path(args.stage_dir),
            judge_a=ja,
            judge_b=jb,
            judge_c=jc,
            human_adjudications_path=Path(args.human_adjudications) if args.human_adjudications else None,
            checkpoint_id=args.checkpoint,
            output_dir=args.output_dir,
        )
    elif args.cmd == "evaluate-timeline":
        ja = jb = jc = None
        if not args.programmatic_only:
            ja = _make_judge_backend("judge-a", args.judge_a_provider, args.judge_a_model, args.judge_a_base_url, args.judge_a_key_env)
            jb = _make_judge_backend("judge-b", args.judge_b_provider, args.judge_b_model, args.judge_b_base_url, args.judge_b_key_env)
            jc = _make_judge_backend("judge-c", args.judge_c_provider, args.judge_c_model, args.judge_c_base_url, args.judge_c_key_env)
            if ja is None or jb is None:
                raise SystemExit("Both --judge-a-* and --judge-b-* are required unless --programmatic-only is set.")
        t_grid = tuple(float(x.strip()) for x in str(args.time_grid).split(",") if x.strip())
        k_grid = tuple(int(x.strip()) for x in str(args.token_grid).split(",") if x.strip())
        out = evaluate_stage_timeline(
            stage_dir=Path(args.stage_dir),
            time_grid_seconds=t_grid,
            token_grid=k_grid,
            judge_a=ja,
            judge_b=jb,
            judge_c=jc,
            output_dir=args.output_dir,
        )
    else:
        raise SystemExit(2)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
