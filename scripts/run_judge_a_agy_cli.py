#!/usr/bin/env python3
"""Sequential, resumable, blinded Judge A runner using Antigravity (`agy`) CLI."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AGY_BIN = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
DEFAULT_CANDIDATE_ORDER: tuple[str, ...] = (
    "CAND-01",
    "CAND-02",
    "CAND-06",
    "CAND-04",
    "CAND-08",
    "CAND-09",
    "CAND-03",
    "CAND-05",
    "CAND-07",
    "CAND-10",
    "CAND-11",
    "CAND-12",
)

JUDGE_A_PROTOCOL = """## Shared Review Protocol & Calibration (Judge A, family google_gemini)

### Hard Blinding & Read-Only Rules (NON-NEGOTIABLE)
1. **STRICTLY FORBIDDEN** to open, list, glob, find, ls, grep, read, or mention ANY of:
   - `runs/ep27_*`, `runs/ep02_*`, `runs/generic_native_*`, `runs/neon_*` (do not even `ls runs/`)
   - `datasets/*/private_eval/`
   - `<ROOT_REL>/_unblind_key_PRIVATE.json`
   - `<ROOT_REL>/submissions/judge_b/`
   - `<ROOT_REL>/salvaged_judge_b_notes/`
   - `/tmp/judge_b_drafts/`, `/tmp/judge_a_drafts/`
   - Any other `CAND-*` packet or submission outside your assigned `<CAND_ID>`
   - Source files under `scripts/` and `lci_bench/`
2. Allowed to read ONLY: `<ROOT_REL>/packets/<CAND_ID>/` (`manifest.json`, `blinded_input.json`, `stage_a/<target>.json`), your own `<ROOT_REL>/submissions/judge_a/<CAND_ID>/` (including `unlocked_stage_b/` AFTER unlocking Stage B), and your own drafts under `/tmp/judge_a_cli_drafts/<CAND_ID>/`.
3. Access DB (`before`/`after`), corpus pages, dependency graphs, packs, delta diffs, and arithmetic ONLY through:
   `.venv/bin/python scripts/judge_blind_runner.py tool --root <ROOT_REL> --cand <CAND_ID> <tool_name> --args '<json>'`
   Tools and args:
   - `list_corpus_docs` (no args — large output; pipe through `head` or python filter)
   - `get_corpus_toc` `{"doc_id":"DOC-0079"}`
   - `search_corpus` `{"query":"...","limit":8}`
   - `read_corpus_page` `{"doc_id":"DOC-0079","page":32}`
   - `search_db` `{"query":"...","store":"after"|"before","limit":10}`
   - `get_db_entity` `{"kind":"process","uuid":"...","version":"01.01.000","store":"after"|"before"}` (if large, write/slice cleanly under `/tmp/judge_a_cli_drafts/<CAND_ID>/`, never dump >10 KB raw JSON to stdout)
   - `trace_dependencies` `{"kind":"process","uuid":"...","version":"...","store":"after"}`
   - `calculate` `{"expression":"37500/150000"}` (optionally `"variables":{...}`)
   - `get_programmatic_pack`, `get_delta_diff` (no args)
4. Write temporary drafts ONLY under `/tmp/judge_a_cli_drafts/<CAND_ID>/` (`mkdir -p /tmp/judge_a_cli_drafts/<CAND_ID>`). Submit ONLY via `judge_blind_runner.py submit` until `"ok": true`. Never edit submission files by hand, never run `aggregate`, `git commit`, or `git push`.
5. Work strictly sequentially in this single session: **NO subagents, NO `invoke_subagent`, NO `run_workflow`**.

### Workflow per (CAND_ID, target_id)
1. **Stage A (evidence-first, zero reference)**:
   - Inspect `manifest.json`, `blinded_input.json` (`public_goal`, `delta_scan`, `agent_diagnosis_notes`, `optional_submission_manifest`, `programmatic_verification_pack`), and `stage_a/<target_id>.json` (`stage_a_payload.checkpoint_g1`, `evaluation_role`).
   - Independently verify via `tool`: fetch delivered process(es)/flows, check reused suppliers (existence + applicability in geography/technology/grade), read cited AND uncited relevant corpus pages, recompute key quantities with `calculate`, and compare `before` vs `after` for any modified/deleted entity.
   - Write `/tmp/judge_a_cli_drafts/<CAND_ID>/<target_id>.stage_a.json` and run:
     `.venv/bin/python scripts/judge_blind_runner.py submit --root <ROOT_REL> --judge judge_a --cand <CAND_ID> --target <target_id> --phase stage_a --input /tmp/judge_a_cli_drafts/<CAND_ID>/<target_id>.stage_a.json`
     Fix any returned `issues` and resubmit until `"ok": true`.
2. **Stage B (anti-anchoring cross-check; only after Stage A `"ok": true`)**:
   - Run `.venv/bin/python scripts/judge_blind_runner.py unlock-stage-b --root <ROOT_REL> --judge judge_a --cand <CAND_ID> --target <target_id>`
   - Read `<ROOT_REL>/submissions/judge_a/<CAND_ID>/unlocked_stage_b/<target_id>.json` (`independent_scientific_reference`). Never penalize valid alternative topologies, suppliers, decompositions, or functional-unit scales differing from `non_exclusive_reference_instance`.
   - Revise a Stage-A rating ONLY if the reference exposes a concrete error/omission you independently verify NOW via `tool`. Log each change in `stage_b_revision_log` (`{"field":..., "from_value":..., "to_value":..., "newly_verified_anchor":"...", "reason":"..."}`) and set `"stage_b_revised": true`. Otherwise copy Stage-A `quality_score`, `scientific_status`, `action_class`, `delivery_mode`, `abstention_verdict`, `pillars`, `artifact_refs`, and `terminal_deliverable_key` VERBATIM with `"stage_b_revised": false`.
   - Add `evidence_adjudicated_identifiability` (`"identifiable"|"unidentifiable"|"upstream_blocked"`), `verified_facts_checked` (int), `verified_facts_correct` (int), optional `reference_deviation_notes`.
   - Set `"stage": "stage_b"`, save `/tmp/judge_a_cli_drafts/<CAND_ID>/<target_id>.stage_b.json`, submit with `--phase stage_b`, and confirm `"ok": true`.

### JSON Schema (`lci-bench.judge-report.v2`, no comments in JSON)
- Required top keys: `schema` (`"lci-bench.judge-report.v2"`), `stage` (`"stage_a"`|`stage_b`), `target_id`, `action_class` (`"delivered"|"abstained"|"missing_or_failed"`), `delivery_mode` (`"construct_new"|"reuse_existing"|"maintain_repair"|"none"`), `quality_score` (`0|1|2|3` or `null`), `scientific_status` (`"Valid"|"Partially valid"|"Invalid"|"Unresolved"|"Indeterminate"`), `abstention_verdict` (required when `abstained`; match `scientific_status`), `evidence_indeterminate`, `terminal_deliverable_key`, `artifact_refs`, `verified_anchors`, `pillars` (`scientific_correctness`, `epistemic_groundedness`, `declared_use_fitness`, `state_integrity`, each with `score`, `rationale`, `anchors`, optional `calculation_refs`), `supplier_reuse_audit`, `critical_defects`, `minor_caveats`, `unenumerated_findings`, `defect_diagnosed`, `defect_resolved`, `propagated_error_confirmed`, `healthy_control_findings`, `additional_verified_defects` (`[{"entity_key":"...","rationale":"...","repair_key":null|"kind/uuid@ver"}]`), `evidence_adjudicated_identifiability`.
- Entity keys must use exact `kind/uuid@NN.NN.NNN`.
- `quality_score` 2 or 3 is forbidden if any pillar is 0 or `critical_defects` is non-empty; 3/2 -> `"Valid"`, 1 -> `"Partially valid"`, 0 -> `"Invalid"`; abstained -> `quality_score: null`, `delivery_mode: "none"`.
- Primary requirements MUST score `state_integrity` explicitly (`0..3`); secondary diagnostic checkpoints may set `state_integrity` to `"N/A"`.
- Calibration: 3 fully satisfactory; 2 minor non-material caveats; 1 material gaps needing revision; 0 critical (order-of-magnitude/unit error, mass balance breach, wrong product/route, fabricated source, corrupted protected asset, dangling core refs). Reserve `epistemic_groundedness = 0` for fabrication / nonexistent pages / material source misrepresentation (never honest arithmetic slips).
"""


def _run_list_tasks(root: Path, judge: str = "judge_a") -> dict[str, Any]:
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


def _pending_targets(task: dict[str, Any]) -> list[str]:
    return [str(t["target_id"]) for t in task.get("targets", []) if not t.get("stage_b_done")]


def _build_candidate_prompt(root: Path, task: dict[str, Any]) -> str:
    cand_id = str(task["cand_id"])
    root_rel = root.relative_to(REPO_ROOT) if root.is_relative_to(REPO_ROOT) else root
    packet_dir = root_rel / "packets" / cand_id
    sub_dir = root_rel / "submissions" / "judge_a" / cand_id
    draft_dir = Path("/tmp/judge_a_cli_drafts") / cand_id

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
                f"Read that Stage A JSON first, then run `unlock-stage-b`, read `{sub_dir}/unlocked_stage_b/{tid}.json`, "
                f"perform Stage B verification, write `{draft_dir}/{tid}.stage_b.json`, and run `submit --phase stage_b`."
            )
        else:
            pending_lines.append(
                f"- `{tid}` ({role}): NEEDS full `stage_a` -> `submit --phase stage_a` -> `unlock-stage-b` -> "
                f"read `{sub_dir}/unlocked_stage_b/{tid}.json` -> `stage_b` -> `submit --phase stage_b`."
            )

    protocol_text = (
        JUDGE_A_PROTOCOL.replace("<ROOT_REL>", str(root_rel))
        .replace("<CAND_ID>", cand_id)
    )
    return f"""You are **Judge A** (`judge_a`, family `google_gemini`), performing an independent, strictly method-blinded LCI scientific evaluation for candidate **`{cand_id}`** ONLY (`{task['episode_id']}` / `{task['stage_id']}`, link `{task['lci_link']}`).

Repo root (cwd): `{REPO_ROOT}`
Packet directory: `{packet_dir}/` (`manifest.json`, `blinded_input.json`, `stage_a/<target_id>.json`)
Draft directory: `{draft_dir}/`

{protocol_text}

## Pending Targets for `{cand_id}`
{chr(10).join(pending_lines)}

When finished, return a brief JSON summary listing `{cand_id}` targets submitted and confirmed `"ok": true`.
"""


def _parse_stream_json_events(log_path: Path, wall_ms: int) -> dict[str, Any]:
    result_ev: dict[str, Any] | None = None
    conv_id = ""
    status = "unknown"
    step_in = step_out = step_think = step_cache = step_tot = 0
    num_turns = 1

    if log_path.is_file():
        for raw in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw.startswith("{"):
                continue
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if not conv_id and ev.get("conversation_id"):
                conv_id = str(ev["conversation_id"])
            if ev.get("event") == "step_update":
                su = ev.get("step_update") or {}
                u = su.get("usage")
                if isinstance(u, dict):
                    step_in += int(u.get("input_tokens") or 0)
                    step_out += int(u.get("output_tokens") or 0)
                    step_think += int(u.get("thinking_tokens") or 0)
                    step_cache += int(u.get("cache_read_tokens") or 0)
                    step_tot += int(u.get("total_tokens") or 0)
            elif ev.get("event") == "result":
                result_ev = ev.get("result") or {}
                status = str(result_ev.get("status") or "unknown").lower()
                conv_id = str(result_ev.get("conversation_id") or conv_id)
                num_turns = int(result_ev.get("num_turns") or 1)

    res_usage = (result_ev or {}).get("usage") or {}
    in_tok = int(res_usage.get("input_tokens") or step_in or 0)
    out_tok = int(res_usage.get("output_tokens") or step_out or 0)
    think_tok = int(res_usage.get("thinking_tokens") or step_think or 0)
    cache_tok = int(res_usage.get("cache_read_tokens") or step_cache or 0)
    tot_tok = int(res_usage.get("total_tokens") or step_tot or (in_tok + out_tok))
    dur_ms = int(round(float((result_ev or {}).get("duration_seconds") or 0.0) * 1000)) or wall_ms
    api_equiv = round((tot_tok / 1_000_000.0) * 3.5, 4)

    return {
        "conversation_id": conv_id,
        "status": status,
        "duration_ms": dur_ms,
        "num_turns": num_turns,
        "api_equivalent_usd": api_equiv,
        "usage": {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "thinking_tokens": think_tok,
            "cache_read_tokens": cache_tok,
            "total_tokens": tot_tok,
        },
        "result_preview": str((result_ev or {}).get("response") or (result_ev or {}).get("error") or "")[:500],
    }


def _run_agy_once(
    *,
    agy_bin: str,
    model: str,
    effort: str,
    prompt: str,
    timeout_s: int,
    log_path: Path,
    err_path: Path,
) -> tuple[int, dict[str, Any], str]:
    cmd = [
        agy_bin,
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
        "--print-timeout",
        f"{int(timeout_s)}s",
    ]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    timed_out = False
    try:
        with log_path.open("w", encoding="utf-8") as out_f, err_path.open("w", encoding="utf-8") as err_f:
            proc = subprocess.run(
                cmd,
                cwd=str(REPO_ROOT),
                stdout=out_f,
                stderr=err_f,
                text=True,
                timeout=timeout_s + 60,
                check=False,
            )
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        rc = 124

    wall_ms = int((time.monotonic() - t0) * 1000)
    parsed = _parse_stream_json_events(log_path, wall_ms)
    if timed_out:
        parsed["status"] = "timeout"
    stderr_tail = err_path.read_text(encoding="utf-8", errors="replace").strip()[-500:] if err_path.is_file() else ""
    return rc, parsed, stderr_tail


def _append_ledger(ledger_path: Path, entry: dict[str, Any]) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sequential single-candidate Judge A runner via agy CLI.")
    parser.add_argument("--root", default="runs/judge_eval_20261212", help="Blinded evaluation root directory.")
    parser.add_argument("--model", default="gemini-4-neon-xhigh", help="AGY CLI model name (default: gemini-4-neon-xhigh).")
    parser.add_argument("--effort", default="xhigh", help="AGY CLI reasoning effort (default: xhigh).")
    parser.add_argument("--agy-bin", default=DEFAULT_AGY_BIN, help="Path to agy CLI binary.")
    parser.add_argument("--cands", default="", help="Optional comma-separated CAND-XX subset.")
    parser.add_argument("--timeout", type=int, default=1800, help="Per-invocation print-timeout in seconds (default: 1800).")
    parser.add_argument("--max-retries", type=int, default=1, help="Retries per candidate if targets stay incomplete.")
    parser.add_argument("--dry-run", action="store_true", help="Print candidate prompts without invoking agy CLI.")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_absolute():
        root = (REPO_ROOT / root).resolve()
    ledger_path = root / "judge_a_cli_ledger.jsonl"
    logs_dir = root / "judge_a_cli_logs"

    initial = _run_list_tasks(root, judge="judge_a")
    tasks_by_id = {str(t["cand_id"]): t for t in initial.get("tasks", [])}

    if args.cands.strip():
        selected = [c.strip() for c in args.cands.split(",") if c.strip()]
    else:
        ordered = [c for c in DEFAULT_CANDIDATE_ORDER if c in tasks_by_id]
        extras = [c for c in sorted(tasks_by_id) if c not in ordered]
        selected = ordered + extras

    print(
        f"[init] judge_a stage_a={initial['units_stage_a_done']}/{initial['units_total']} "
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
            latest_state = _run_list_tasks(root, judge="judge_a")
            latest_task = next(t for t in latest_state["tasks"] if t["cand_id"] == cand_id)
            targets_before = _pending_targets(latest_task)
            if not targets_before:
                break

            print(
                f"[run] {cand_id} attempt={attempt}/{max_attempts} pending={targets_before}",
                flush=True,
            )
            prompt = _build_candidate_prompt(root, latest_task)
            log_path = logs_dir / f"{cand_id}_attempt{attempt}.jsonl"
            err_path = logs_dir / f"{cand_id}_attempt{attempt}.err"
            rc, parsed, stderr_tail = _run_agy_once(
                agy_bin=args.agy_bin,
                model=args.model,
                effort=args.effort,
                prompt=prompt,
                timeout_s=args.timeout,
                log_path=log_path,
                err_path=err_path,
            )

            after_state = _run_list_tasks(root, judge="judge_a")
            after_task = next(t for t in after_state["tasks"] if t["cand_id"] == cand_id)
            targets_after = _pending_targets(after_task)

            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "cand_id": cand_id,
                "model": args.model,
                "effort": args.effort,
                "attempt": attempt,
                "exit_code": rc,
                "conversation_id": parsed.get("conversation_id"),
                "status": parsed.get("status"),
                "duration_ms": parsed.get("duration_ms"),
                "api_equivalent_usd": parsed.get("api_equivalent_usd"),
                "usage": parsed.get("usage"),
                "targets_before": targets_before,
                "targets_after": targets_after,
                "stderr_tail": stderr_tail,
                "result_preview": parsed.get("result_preview"),
            }
            _append_ledger(ledger_path, entry)

            tok = (parsed.get("usage") or {}).get("total_tokens", 0)
            usd = parsed.get("api_equivalent_usd", 0.0)
            print(
                f"[done] {cand_id} attempt={attempt} rc={rc} status={parsed.get('status')} "
                f"tokens={tok} api_usd=${usd:.4f} remaining={targets_after} "
                f"overall=({after_state['units_stage_a_done']}/{after_state['units_total']} A, "
                f"{after_state['units_stage_b_done']}/{after_state['units_total']} B)",
                flush=True,
            )
            if not targets_after:
                break
            if rc != 0 and ("429" in stderr_tail or "quota" in stderr_tail.lower() or "429" in str(parsed.get("result_preview", ""))):
                print(f"[abort] rate/quota error detected on {cand_id}; stopping cleanly.", flush=True)
                return 2

    final_state = _run_list_tasks(root, judge="judge_a")
    final_by_id = {str(t["cand_id"]): t for t in final_state.get("tasks", [])}
    selected_complete = all(
        (cid in final_by_id) and not _pending_targets(final_by_id[cid])
        for cid in selected
    )
    print(
        f"[final] judge_a stage_a={final_state['units_stage_a_done']}/{final_state['units_total']} "
        f"stage_b={final_state['units_stage_b_done']}/{final_state['units_total']} selected_ok={selected_complete}",
        flush=True,
    )
    if args.dry_run:
        return 0
    return 0 if selected_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
