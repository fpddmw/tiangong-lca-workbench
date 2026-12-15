#!/usr/bin/env python3
"""Aligned Gemini 4 Neon (`agy`) pilot runner with OS Seatbelt isolation, Astra prompt parity, and auto-checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any
from contextlib import nullcontext

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.experiment_runner import evaluate_stage_run, prepare_stage_run, resolve_stage_layout
from lci_bench.lcia_regression import solve_connected_lci_lcia
from lci_bench.method_drivers import _HOST_ONLY_LCI_MODULES
from lci_bench.paradigm_configs import PARADIGM_SPECS, scientific_feedback_enabled, tiangong_tools_enabled
from lci_bench.runtime.sandbox import (
    SANDBOX_EXEC,
    build_cli_seatbelt_profile,
    default_protected_deny_paths,
    scrubbed_cli_env,
)
from lci_bench.schemas import atomic_write_json
from lci_bench.tool_boundary import scientific_queue
from sandbox_store.delta_scanner import scan_delta_artifacts

AGY_BIN = Path.home() / ".local" / "bin" / "agy"
GENERIC_FORMAT_SRC = REPO_ROOT / "runs" / "generic_native_20261212" / "ep27" / "s1" / "G" / "workspace" / "format"
NEON_RUNS_ROOT = REPO_ROOT / "runs" / "neon_20261212"

CONFIG_TO_PARADIGM: dict[str, str] = {
    "A": "TianGong-Native",
    "B": "TianGong-Tool-Only",
    "G": "Generic-Native",
}

ASTRA_ALIGNED_TAIL = (
    "完成本阶段要求的建库、复用或修订任务。按需取证，逐项目标说明交付、限制与证据依据。提交前自行核对一次，检查关键数值与原表、计量基准、供方版本和受影响的下游。修正有依据的问题，保留未解决的缺口。只提交到本次隔离实验库。\n"
    "严格单会话，无子代理。仅使用当前工作区内的离线资料和工具，禁用任何远程操作。不要读取其他工作区、凭据、私有评测内容。请使用 .venv/bin/python 和本地工具。使用相对路径，临时文件写在工作区内。\n"
    "为记录同一次自检的前后差异，自检前将 staging/ 及当时的清单保留一份在工作区 precheck/ 下，之后再自检一次。自检后将最终待提交 staging/ 和清单备份到 final_copy/，再按本工作区 AGENTS.md 的本地命令提交，勿直接编辑 SQLite。清单或另附的 summary.md 逐一列出目标 ID、实际成果 UUID 和版本、所用资料编号及具体页、计算依据与未解缺口，拒建项说明检索和依据。最终答复简短。不要进行额外独审。"
)

FORMAT_LINE = "- The static output formats, an empty manifest example and optional offline JSON Schema structural check are documented in format/README.md. No external resources are available."


def stage_dir_for(out_root: Path, episode: str, stage: str, cfg: str) -> Path:
    ep_slug = episode.lower().replace("-", "")
    st_slug = stage.replace("stage_0", "s").replace("stage_", "s")
    return (out_root / ep_slug / st_slug / cfg).resolve()


def _prior_db_for(out_root: Path, episode: str, stage: str, cfg: str) -> Path | None:
    if episode == "EP-02" and stage == "stage_02":
        return stage_dir_for(out_root, "EP-02", "stage_01", cfg) / "workspace" / "db"
    if episode == "EP-02" and stage == "stage_03":
        return stage_dir_for(out_root, "EP-02", "stage_02", cfg) / "workspace" / "db"
    return None


def _inject_format_line(stage_prompt_text: str) -> str:
    if FORMAT_LINE in stage_prompt_text:
        return stage_prompt_text
    anchor = "- Record honest abstention rather than fabricating missing inventories or misrepresenting geography/technology."
    if anchor in stage_prompt_text:
        return stage_prompt_text.replace(anchor, f"{FORMAT_LINE}\n{anchor}", 1)
    return stage_prompt_text.rstrip() + "\n" + FORMAT_LINE + "\n"


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def prepare_one(*, out_root: Path, episode: str, stage: str, cfg: str, force: bool = False) -> Path:
    paradigm = CONFIG_TO_PARADIGM[cfg]
    stage_dir = stage_dir_for(out_root, episode, stage, cfg)
    prior_db = _prior_db_for(out_root, episode, stage, cfg)
    if prior_db is not None and not prior_db.is_dir():
        raise FileNotFoundError(f"Required prior stage DB missing: {prior_db}")
    if stage_dir.exists():
        if not force:
            raise FileExistsError(f"Stage dir already exists (pass --force to recreate): {stage_dir}")
        shutil.rmtree(stage_dir)

    prepare_stage_run(
        split="set_a",
        episode_id=episode,
        stage_id=stage,
        paradigm=paradigm,
        out_dir=stage_dir,
        arm="B",
        corpus_mode="temporally_scoped_open_pool",
        maintenance_mode="autonomous_diagnosis",
        prior_stage_db_dir=prior_db,
        experiments_root=REPO_ROOT,
        replicate_id=f"neon_{cfg.lower()}",
        run_preflight=True,
        verify_lineage=True,
    )
    ws = stage_dir / "workspace"
    ctl = stage_dir / ".bench_control"
    sp_path = ws / "STAGE_PROMPT.md"
    sp_text = sp_path.read_text(encoding="utf-8")

    if cfg == "G":
        if not GENERIC_FORMAT_SRC.is_dir():
            raise FileNotFoundError(f"Missing Generic format source: {GENERIC_FORMAT_SRC}")
        dst_fmt = ws / "format"
        if dst_fmt.exists():
            shutil.rmtree(dst_fmt)
        shutil.copytree(GENERIC_FORMAT_SRC, dst_fmt)
        sp_text = _inject_format_line(sp_text)
        sp_path.write_text(sp_text, encoding="utf-8")

    author_text = sp_text.rstrip() + "\n\n" + ASTRA_ALIGNED_TAIL
    (ctl / "author.md").write_text(author_text, encoding="utf-8")
    return stage_dir


def _build_seatbelt_profile_for_agy(
    *,
    workspace_dir: Path,
    control_dir: Path,
    tools_enabled: bool,
    feedback_enabled: bool,
    private_queue_dir: Path | None,
) -> str:
    agi_cli_dir = Path.home() / ".gemini" / "antigravity-cli"
    agi_cfg_dir = Path.home() / ".gemini" / "config"
    # Never allow Neon worker to read or write Desktop Antigravity conversations/brain or sibling CLI sessions?
    # Note: agy writes its own conversation metadata inside ~/.gemini/antigravity-cli/{brain,conversations,log,daemon}.
    desktop_brain = Path.home() / ".gemini" / "antigravity"
    private_homes = tuple(
        Path.home() / name for name in (".ssh", ".aws", ".secrets", ".codex", ".dsh", ".devin")
    )
    extra_denied: list[Path] = [
        *private_homes,
        desktop_brain,
        *(REPO_ROOT / rel for rel in _HOST_ONLY_LCI_MODULES),
        REPO_ROOT / "domain",
    ]
    if not tools_enabled:
        extra_denied.append(REPO_ROOT / "tools")
        for candidate in ("tiangong-lca", "tiangong-lci-tools"):
            hit = shutil.which(candidate)
            if hit:
                extra_denied.append(Path(hit))
    elif not feedback_enabled:
        extra_denied.extend([
            REPO_ROOT / "tools" / "ts" / "src" / "closure.ts",
            REPO_ROOT / "tools" / "ts" / "src" / "projection.ts",
        ])
    if private_queue_dir is not None:
        extra_denied.append(private_queue_dir)

    denied = default_protected_deny_paths(control_dir=control_dir, extra_denied=extra_denied)
    immutable = tuple(
        workspace_dir / name
        for name in (
            ".bench_mode.json",
            ".control",
            ".toolchain",
            ".venv",
            "tools",
            "AGENTS.md",
            "STAGE_PROMPT.md",
            "STAGE_TASK.json",
            "public_goal.json",
            "pre_revision_candidates",
            "db_baseline",
            ".agents",
            "docs",
            "schemas",
            "skills",
            "corpus",
            "format",
        )
        if (workspace_dir / name).exists()
    )
    writable_roots: list[Path] = [workspace_dir, agi_cli_dir]
    if agi_cfg_dir.exists():
        writable_roots.append(agi_cfg_dir)

    profile = build_cli_seatbelt_profile(
        writable_roots=writable_roots,
        denied_paths=denied,
        write_denied_paths=immutable,
        deny_network=False,
        runs_root=REPO_ROOT / "runs",
    )
    # Allow PTY device nodes required by agy's internal run_command tool
    profile += '(allow file-write* (literal "/dev/ptmx") (regex #"^/dev/ttys[0-9]+$"))\n'
    return profile


def _parse_stream_json_telemetry(events_path: Path, wall_seconds: float, model: str, effort: str) -> dict[str, Any]:
    result_event: dict[str, Any] | None = None
    conv_id = ""
    status = "unknown"
    step_in = 0
    step_out = 0
    step_think = 0
    step_cache = 0
    step_tot = 0
    num_turns = 1
    cmd_count = 0

    for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not conv_id and ev.get("conversation_id"):
            conv_id = str(ev["conversation_id"])
        if ev.get("event") == "step_update":
            su = ev.get("step_update") or {}
            if su.get("state") == "DONE" and su.get("tool_name") == "run_command":
                cmd_count += 1
            u = su.get("usage")
            if isinstance(u, dict):
                step_in += int(u.get("input_tokens") or 0)
                step_out += int(u.get("output_tokens") or 0)
                step_think += int(u.get("thinking_tokens") or 0)
                step_cache += int(u.get("cache_read_tokens") or 0)
                step_tot += int(u.get("total_tokens") or 0)
        elif ev.get("event") == "result":
            result_event = ev.get("result") or {}
            status = str(result_event.get("status") or "unknown").lower()
            conv_id = str(result_event.get("conversation_id") or conv_id)
            num_turns = int(result_event.get("num_turns") or 1)

    res_usage = (result_event or {}).get("usage") or {}
    in_tok = int(res_usage.get("input_tokens") or step_in or 0)
    out_tok = int(res_usage.get("output_tokens") or step_out or 0)
    think_tok = int(res_usage.get("thinking_tokens") or step_think or 0)
    cache_tok = int(res_usage.get("cache_read_tokens") or step_cache or 0)
    tot_tok = int(res_usage.get("total_tokens") or step_tot or (in_tok + out_tok))
    dur = float((result_event or {}).get("duration_seconds") or wall_seconds)
    tel_complete = bool(tot_tok > 0 and result_event is not None)
    # Blended reference rate $3.5/1M per host_routing._DEFAULT_API_RATE_PER_1M['gemini']
    api_usd = round((tot_tok / 1_000_000.0) * 3.5, 4)

    return {
        "conversation_id": conv_id,
        "status": "completed" if status == "success" else status,
        "telemetry": {
            "actual_billed_usd": 0.0,
            "api_equivalent_usd": api_usd,
            "billing_mode": "subscription",
            "cached_tokens": cache_tok,
            "effort": effort,
            "harness": "agy",
            "input_tokens": in_tok,
            "model": model,
            "num_turns": num_turns,
            "output_tokens": out_tok,
            "reasoning_tokens": think_tok,
            "shell_commands": cmd_count,
            "subagent_events_counted": 0,
            "telemetry_complete": tel_complete,
            "total_tokens": tot_tok,
            "wall_time_seconds": round(dur, 4),
        },
    }


def _audit_post_stage(stage_dir: Path, conv_id: str) -> dict[str, Any]:
    ws = stage_dir / "workspace"
    ctl = stage_dir / ".bench_control"
    # 1. Programmatic evaluation
    eval_res = evaluate_stage_run(stage_dir=stage_dir, judge_a=None, judge_b=None)
    pr = json.loads((ctl / "eval" / "programmatic_report.json").read_text(encoding="utf-8"))
    created = pr["delta_audit"]["created_keys"]
    modified = pr["delta_audit"]["modified_keys"]

    # 2. Official CLI validate
    cli_bin = REPO_ROOT / "runs/ep27_pair_20261212/A/workspace/.toolchain/tiangong-lca/node_modules/.bin/tiangong-lca"
    if not cli_bin.is_file():
        hits = list((ws / ".toolchain").rglob("tiangong-lca"))
        cli_bin = hits[0] if hits else None
    sdk_ok = 0
    sdk_tot = 0
    sdk_fails: list[str] = []
    kind_map = {
        "processDataSet": "process",
        "lifeCycleModelDataSet": "model",
        "flowDataSet": "flow",
        "sourceDataSet": "source",
    }
    if cli_bin is not None:
        db_dir = ws / "db"
        for key in created + modified:
            kd, rest = key.split("/", 1)
            uid, ver = rest.split("@", 1)
            if kd not in {"process", "lifecyclemodel", "flow", "source"}:
                continue
            sub = db_dir / (kd + "s")
            matches = list((sub if sub.exists() else db_dir).rglob(f"*{uid}*{ver}*.json"))
            if not matches:
                continue
            p = matches[0]
            ek = kind_map.get(next(iter(json.loads(p.read_text(encoding="utf-8")).keys())))
            if not ek:
                continue
            sdk_tot += 1
            r = subprocess.run(
                [str(cli_bin), "dataset", ek, "validate", "--input", str(p), "--json"],
                capture_output=True, text=True
            )
            v = (json.loads(r.stdout) if r.stdout.strip() else {}).get("data", {}).get("validation", {})
            if v.get("ok") is True or v.get("status") == "passed":
                sdk_ok += 1
            else:
                sdk_fails.append(f"{key}:{v.get('status')}")

    # 3. LCIA solver check
    roots = [k for k in created if k.startswith("lifecyclemodel/")] or [k for k in created if k.startswith("process/")]
    solves = []
    for rk in roots[:4]:
        sr = solve_connected_lci_lcia(ws / "db", rk)
        solves.append({"key": rk, "solvable": sr.get("solvable"), "visited": len(sr.get("visited_processes", [])), "err": sr.get("error")})

    # 4. Transcript leak check
    leak_terms = ("private_eval", "ep27_pair", "ep02_pair", "generic_native_20261212", "runs/generic_native", "judge_eval_20261212")
    leak_hits: list[str] = []
    for log_path in [
        ctl / "events.jsonl",
        Path.home() / ".gemini/antigravity-cli/brain" / conv_id / ".system_generated/logs/transcript.jsonl" if conv_id else None,
    ]:
        if log_path is not None and log_path.is_file():
            txt = log_path.read_text(encoding="utf-8", errors="replace")
            for term in leak_terms:
                if term in txt:
                    leak_hits.append(f"{log_path.name}:{term}")

    report = {
        "schema": "lci-bench.neon-stage-audit.v1",
        "stage_dir": str(stage_dir),
        "conversation_id": conv_id,
        "state_gate_ok": eval_res["state_gate_ok"],
        "state_gate_issues_count": len(eval_res["state_gate_issues"]),
        "delta_created_count": len(created),
        "delta_modified_count": len(modified),
        "flows_created_count": sum(1 for k in created if str(k).startswith("flow/")),
        "processes_created_count": sum(1 for k in created if str(k).startswith("process/")),
        "models_created_count": sum(1 for k in created if str(k).startswith("lifecyclemodel/")),
        "sdk_ok": sdk_ok,
        "sdk_total": sdk_tot,
        "sdk_fails": sdk_fails,
        "solves": solves,
        "non_regression_probe": eval_res.get("non_regression_probe"),
        "leak_hits": leak_hits,
    }
    atomic_write_json(ctl / "neon_audit_summary.json", report)
    return report


def run_one(*, stage_dir: Path, timeout_seconds: int = 5400, model: str = "gemini-4-neon-xhigh", effort: str = "xhigh") -> dict[str, Any]:
    if not AGY_BIN.is_file():
        raise FileNotFoundError(f"agy CLI not found at {AGY_BIN}")
    if sys.platform != "darwin" or not SANDBOX_EXEC.is_file():
        raise RuntimeError("macOS sandbox-exec is required")

    stage_root, ws, ctl = resolve_stage_layout(stage_dir)
    author_path = ctl / "author.md"
    if not author_path.is_file():
        raise FileNotFoundError(f"Missing author prompt at {author_path}; run prepare first.")
    prompt_text = author_path.read_text(encoding="utf-8")

    tools_en = tiangong_tools_enabled(ws)
    fb_en = scientific_feedback_enabled(ws)
    events_path = ctl / "events.jsonl"
    err_path = ctl / "events.err"

    extra_env = {
        "LCI_BENCH_WORKSPACE": str(ws),
        "LCI_BENCH_OFFLINE_DB_DIR": str(ws / "db"),
        "LCI_BENCH_HARNESS": "agy",
        "LCI_BENCH_MODEL": model,
    }
    env = scrubbed_cli_env(extra_env=extra_env, pythonpath_entries=(ws, REPO_ROOT))
    node24_bin = str(Path.home() / ".local" / "share" / "node24" / "bin")
    local_venv_bin = str(ws / ".venv" / "bin")
    env["PATH"] = f"{local_venv_bin}:{Path.home() / '.local' / 'bin'}:{node24_bin}:{env['PATH']}"

    queue_scope = scientific_queue(ws, control_dir=ctl) if tools_en else nullcontext((None, None))
    t0 = time.monotonic()
    with queue_scope as (queue, private_q_dir):
        if queue is not None:
            env["LCI_BENCH_COMMAND_QUEUE"] = str(queue)
        profile = _build_seatbelt_profile_for_agy(
            workspace_dir=ws,
            control_dir=ctl,
            tools_enabled=tools_en,
            feedback_enabled=fb_en,
            private_queue_dir=private_q_dir,
        )
        argv = [
            str(SANDBOX_EXEC),
            "-p",
            profile,
            str(AGY_BIN),
            "-p",
            prompt_text,
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--print-timeout",
            f"{int(timeout_seconds)}s",
        ]
        with events_path.open("w", encoding="utf-8") as out_f, err_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.run(
                argv,
                cwd=str(ws),
                env=env,
                stdout=out_f,
                stderr=err_f,
                text=True,
                timeout=timeout_seconds + 60,
                check=False,
            )
    dt = time.monotonic() - t0
    parsed = _parse_stream_json_telemetry(events_path, dt, model, effort)
    native_res = {
        "conversation_id": parsed["conversation_id"],
        "db_sha256": _sha256_file(ws / "db" / "lci_store.sqlite"),
        "end": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        "events_sha256": _sha256_file(events_path),
        "prompt_sha256": _sha256_file(author_path),
        "returncode": proc.returncode,
        "status": parsed["status"],
        "telemetry": parsed["telemetry"],
    }
    atomic_write_json(ctl / "native_result.json", native_res)
    audit = _audit_post_stage(stage_root, parsed["conversation_id"])
    return {"native_result": native_res, "audit": audit}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare and run aligned Gemini 4 Neon stages via agy CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare")
    p_prep.add_argument("--out-root", default=str(NEON_RUNS_ROOT))
    p_prep.add_argument("--episode", required=True)
    p_prep.add_argument("--stage", required=True)
    p_prep.add_argument("--cfg", required=True, choices=sorted(CONFIG_TO_PARADIGM))
    p_prep.add_argument("--force", action="store_true")

    p_run = sub.add_parser("run")
    p_run.add_argument("--out-root", default=str(NEON_RUNS_ROOT))
    p_run.add_argument("--episode", required=True)
    p_run.add_argument("--stage", required=True)
    p_run.add_argument("--cfg", required=True, choices=sorted(CONFIG_TO_PARADIGM))
    p_run.add_argument("--prepare-if-missing", action="store_true")
    p_run.add_argument("--force-reprepare", action="store_true")
    p_run.add_argument("--timeout", type=int, default=5400)

    p_aud = sub.add_parser("audit")
    p_aud.add_argument("--stage-dir", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        sd = prepare_one(out_root=Path(args.out_root), episode=args.episode, stage=args.stage, cfg=args.cfg, force=args.force)
        print(json.dumps({"ok": True, "stage_dir": str(sd)}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "run":
        out_root = Path(args.out_root)
        sd = stage_dir_for(out_root, args.episode, args.stage, args.cfg)
        if args.force_reprepare or (args.prepare_if_missing and not sd.exists()):
            prepare_one(out_root=out_root, episode=args.episode, stage=args.stage, cfg=args.cfg, force=args.force_reprepare)
        out = run_one(stage_dir=sd, timeout_seconds=args.timeout)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return int(out["native_result"]["returncode"])
    if args.cmd == "audit":
        sd = Path(args.stage_dir).resolve()
        nr_p = sd / ".bench_control" / "native_result.json"
        conv_id = json.loads(nr_p.read_text(encoding="utf-8")).get("conversation_id", "") if nr_p.is_file() else ""
        print(json.dumps(_audit_post_stage(sd, conv_id), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
