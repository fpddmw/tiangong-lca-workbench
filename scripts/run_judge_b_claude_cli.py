#!/usr/bin/env python3
"""Sequential, resumable, blinded Judge B runner using Claude Code CLI (modelhub)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CLAUDE_BIN = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
DEFAULT_CANDIDATE_ORDER: tuple[str, ...] = (
    "CAND-05",
    "CAND-07",
    "CAND-12",
    "CAND-08",
    "CAND-04",
    "CAND-03",
    "CAND-10",
    "CAND-11",
    "CAND-01",
    "CAND-02",
    "CAND-06",
    "CAND-09",
)


def _run_list_tasks(root: Path, judge: str = "judge_b") -> dict[str, Any]:
    """Query blinded judge task completion status via judge_blind_runner.py."""
    python_bin = REPO_ROOT / ".venv/bin/python"
    if not python_bin.exists():
        python_bin = Path(sys.executable)
    out = subprocess.check_output(
        [
            str(python_bin),
            str(REPO_ROOT / "scripts/judge_blind_runner.py"),
            "list-tasks",
            "--root",
            str(root),
            "--judge",
            judge,
        ],
        cwd=str(REPO_ROOT),
        text=True,
    )
    return json.loads(out)


def _list_salvaged_files(root: Path, cand_id: str) -> list[str]:
    """Return compact relative descriptions of salvaged files for one candidate."""
    cand_dir = root / "salvaged_judge_b_notes" / cand_id
    if not cand_dir.exists():
        return []
    items: list[str] = []
    for path in sorted(cand_dir.iterdir()):
        if not path.is_file():
            continue
        kb = path.stat().st_size / 1024.0
        rel = path.relative_to(REPO_ROOT)
        items.append(f"- `{rel}` ({kb:.1f} KB)")
    return items


def _build_candidate_prompt(root: Path, task: dict[str, Any]) -> str:
    """Build a focused, strictly blinded prompt for a single CAND-XX run."""
    cand_id = str(task["cand_id"])
    root_rel = root.relative_to(REPO_ROOT) if root.is_relative_to(REPO_ROOT) else root
    protocol_path = root_rel / "salvaged_judge_b_notes" / "PROTOCOL.md"
    packet_dir = root_rel / "packets" / cand_id
    sub_dir = root_rel / "submissions" / "judge_b" / cand_id
    draft_dir = Path("/tmp/judge_b_drafts") / cand_id

    pending_lines: list[str] = []
    for tgt in task.get("targets", []):
        tid = str(tgt["target_id"])
        role = str(tgt.get("evaluation_role", "primary_requirement"))
        a_done = bool(tgt.get("stage_a_done"))
        b_done = bool(tgt.get("stage_b_done"))
        if a_done and b_done:
            continue
        if a_done and not b_done:
            pending_lines.append(
                f"- `{tid}` ({role}): Stage A ALREADY submitted (`{sub_dir}/stage_a/{tid}.json`). "
                f"ONLY run `unlock-stage-b`, read `{sub_dir}/unlocked_stage_b/{tid}.json`, perform Stage B anti-anchoring verification, "
                f"write `{draft_dir}/{tid}.stage_b.json`, and run `submit --phase stage_b`."
            )
        else:
            pending_lines.append(
                f"- `{tid}` ({role}): NEEDS full `stage_a` -> `submit --phase stage_a` -> `unlock-stage-b` -> "
                f"read `{sub_dir}/unlocked_stage_b/{tid}.json` -> `stage_b` -> `submit --phase stage_b`."
            )

    salvaged_lines = _list_salvaged_files(root, cand_id)
    salvaged_block = (
        "\n".join(salvaged_lines)
        if salvaged_lines
        else "- (no salvaged files; read packet and query DB/corpus tools directly)"
    )

    return f"""You are **Judge B** (`judge_b`, family `anthropic_claude`), performing an independent, strictly method-blinded LCI scientific evaluation for candidate **`{cand_id}`** ONLY (`{task['episode_id']}` / `{task['stage_id']}`, link `{task['lci_link']}`).

## First Step (Read Protocol & Existing Work Before Any Tool Queries)
1. Read `{protocol_path}` in full for exact rules, tool syntax, calibration, and `lci-bench.judge-report.v2` schema.
2. Check existing packet files in `{packet_dir}/`:
   - `manifest.json`
   - `blinded_input.json`
   - `stage_a/<target_id>.json` (for targets needing Stage A, or to inspect Stage A criteria)
3. Reuse salvaged pre-extracted research in `{root_rel}/salvaged_judge_b_notes/{cand_id}/` instead of re-fetching huge raw JSON files (avoid printing >10 KB files directly to stdout; inspect large JSON with concise `python3` slices):
{salvaged_block}
4. If Stage A is already submitted for a target, read `{sub_dir}/stage_a/<target_id>.json` first so Stage B preserves every unchanged field verbatim or logs newly tool-verified changes in `stage_b_revision_log` with `stage_b_revised: true`.

## Hard Blinding & Discipline Rules (Non-Negotiable)
- **STRICTLY FORBIDDEN** to read, list, glob, grep, or mention: `runs/ep27_*`, `runs/ep02_*`, `runs/generic_native_*`, `datasets/*/private_eval/`, `{root_rel}/_unblind_key_PRIVATE.json`, `{root_rel}/submissions/judge_a/`, any other `CAND-*` packet or submission outside `{cand_id}`, or source files under `scripts/` and `lci_bench/`.
- Write temporary drafts ONLY under `{draft_dir}/` (ensure directory exists with `mkdir -p {draft_dir}`).
- Never edit submissions by hand; submit ONLY via `.venv/bin/python scripts/judge_blind_runner.py submit ...` and confirm `"ok": true` for every pending phase.
- Never run `aggregate`, `git commit`, or `git push`. Work sequentially in this single session (do NOT spawn subagents).

## Pending Targets for `{cand_id}`
{chr(10).join(pending_lines)}

When finished, return a brief JSON summary listing `{cand_id}` targets submitted and confirmed `"ok": true`.
"""


def _parse_claude_json(stdout_text: str) -> dict[str, Any]:
    """Parse JSON envelope returned by `claude --output-format json`."""
    raw = stdout_text.strip()
    if not raw:
        return {"parse_error": "empty stdout"}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
        return {"parse_error": "non-json stdout", "stdout_tail": raw[-1000:]}


def _pending_targets(task: dict[str, Any]) -> list[str]:
    return [str(t["target_id"]) for t in task.get("targets", []) if not t.get("stage_b_done")]


def _run_claude_once(
    *,
    claude_bin: str,
    model: str,
    effort: str,
    prompt: str,
    timeout_s: int,
) -> tuple[int, dict[str, Any], str]:
    cmd = [
        claude_bin,
        "-p",
        prompt,
        "--model",
        model,
        "--effort",
        effort,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--no-session-persistence",
        "--disallowedTools",
        "Agent,WebFetch,WebSearch",
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            text=True,
            capture_output=True,
            timeout=timeout_s,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        parsed = _parse_claude_json(proc.stdout)
        if "duration_ms" not in parsed:
            parsed["duration_ms"] = elapsed_ms
        return proc.returncode, parsed, proc.stderr.strip()
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return (
            124,
            {
                "is_error": True,
                "subtype": "timeout",
                "duration_ms": elapsed_ms,
                "result": f"Timeout after {timeout_s}s",
            },
            (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")).strip(),
        )


def _append_ledger(ledger_path: Path, entry: dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sequential single-candidate Judge B runner via Claude Code CLI.")
    parser.add_argument("--root", default="runs/judge_eval_20261212", help="Blinded evaluation root directory.")
    parser.add_argument("--model", default="claude-opus-5-5", help="Claude CLI model name (default: claude-opus-5-5).")
    parser.add_argument("--effort", default="high", help="Claude CLI effort level (default: high).")
    parser.add_argument("--claude-bin", default=DEFAULT_CLAUDE_BIN, help="Path to Claude Code CLI binary.")
    parser.add_argument("--cands", default="", help="Optional comma-separated CAND-XX subset.")
    parser.add_argument("--timeout", type=int, default=900, help="Per-invocation timeout in seconds (default: 900).")
    parser.add_argument("--max-retries", type=int, default=1, help="Retries per candidate if targets stay incomplete.")
    parser.add_argument("--dry-run", action="store_true", help="Print candidate prompts without invoking Claude CLI.")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_absolute():
        root = (REPO_ROOT / root).resolve()
    ledger_path = root / "judge_b_cli_ledger.jsonl"

    initial = _run_list_tasks(root, judge="judge_b")
    tasks_by_id = {str(t["cand_id"]): t for t in initial.get("tasks", [])}

    if args.cands.strip():
        selected = [c.strip() for c in args.cands.split(",") if c.strip()]
    else:
        ordered = [c for c in DEFAULT_CANDIDATE_ORDER if c in tasks_by_id]
        extras = [c for c in sorted(tasks_by_id) if c not in ordered]
        selected = ordered + extras

    print(
        f"[init] judge_b stage_a={initial['units_stage_a_done']}/{initial['units_total']} "
        f"stage_b={initial['units_stage_b_done']}/{initial['units_total']} model={args.model} effort={args.effort}",
        flush=True,
    )

    for cand_id in selected:
        task = tasks_by_id.get(cand_id)
        if not task:
            print(f"[skip] unknown candidate {cand_id}", flush=True)
            continue
        missing_before = _pending_targets(task)
        if not missing_before:
            print(f"[skip] {cand_id} already complete ({task['targets_total']}/{task['targets_total']} Stage B)", flush=True)
            continue

        if args.dry_run:
            prompt = _build_candidate_prompt(root, task)
            print(f"=== DRY RUN PROMPT FOR {cand_id} (pending={missing_before}) ===\n{prompt}\n", flush=True)
            continue

        max_attempts = 1 + max(0, args.max_retries)
        for attempt in range(1, max_attempts + 1):
            latest_state = _run_list_tasks(root, judge="judge_b")
            latest_task = next(t for t in latest_state["tasks"] if t["cand_id"] == cand_id)
            targets_before = _pending_targets(latest_task)
            if not targets_before:
                break

            print(
                f"[run] {cand_id} attempt={attempt}/{max_attempts} pending={targets_before}",
                flush=True,
            )
            prompt = _build_candidate_prompt(root, latest_task)
            rc, parsed, stderr_tail = _run_claude_once(
                claude_bin=args.claude_bin,
                model=args.model,
                effort=args.effort,
                prompt=prompt,
                timeout_s=args.timeout,
            )

            after_state = _run_list_tasks(root, judge="judge_b")
            after_task = next(t for t in after_state["tasks"] if t["cand_id"] == cand_id)
            targets_after = _pending_targets(after_task)

            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "cand_id": cand_id,
                "model": args.model,
                "effort": args.effort,
                "attempt": attempt,
                "exit_code": rc,
                "duration_ms": parsed.get("duration_ms"),
                "is_error": parsed.get("is_error"),
                "subtype": parsed.get("subtype"),
                "total_cost_usd": parsed.get("total_cost_usd"),
                "usage": parsed.get("usage"),
                "modelUsage": parsed.get("modelUsage"),
                "targets_before": targets_before,
                "targets_after": targets_after,
                "stderr_tail": stderr_tail[-500:] if stderr_tail else "",
                "result_preview": str(parsed.get("result", ""))[:500],
            }
            _append_ledger(ledger_path, entry)

            cost = parsed.get("total_cost_usd")
            cost_s = f"${cost:.4f}" if isinstance(cost, (int, float)) else str(cost)
            print(
                f"[done] {cand_id} attempt={attempt} rc={rc} err={parsed.get('is_error')} "
                f"cost={cost_s} remaining={targets_after} "
                f"overall=({after_state['units_stage_a_done']}/{after_state['units_total']} A, "
                f"{after_state['units_stage_b_done']}/{after_state['units_total']} B)",
                flush=True,
            )
            if not targets_after:
                break
            if rc != 0 and ("429" in stderr_tail or "429" in str(parsed.get("result", ""))):
                print(f"[abort] rate/quota error detected on {cand_id}; stopping cleanly.", flush=True)
                return 2

    final_state = _run_list_tasks(root, judge="judge_b")
    print(
        f"[final] judge_b stage_a={final_state['units_stage_a_done']}/{final_state['units_total']} "
        f"stage_b={final_state['units_stage_b_done']}/{final_state['units_total']}",
        flush=True,
    )
    if args.dry_run:
        return 0
    return 0 if final_state["units_stage_b_done"] == final_state["units_total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
