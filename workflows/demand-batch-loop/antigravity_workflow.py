"""Antigravity `run_workflow` continuous demand-batch loop (4-layer deterministic cage).

Args (via run_workflow Args):
  lane: Swimlane name from lanes.example.json (e.g. "lane-1" .. "lane-5" or "lane-lead").
  parity: "all" (default), "odd", or "even" for zero-collision multi-session splitting.
  role: Optional override ("operator" or "lead"); defaults to lane role.
  batch_size: Green cards per wave (default 8).
  max_waves: Maximum consecutive waves per invocation (default 0 = continuous until lane drains or breaker stops; capped to 1 when dry_run=True).
  max_concurrency: Concurrent Author/Reviewer agents within this session (default 4, capped <= 8 globally).
  max_account_slots: Shared per-account global slot limit across all concurrent sessions (default 8).
  slot_wait_seconds: Max seconds to wait for shared slots when full (default 300; 0 fails fast).
  slot_poll_seconds: Poll interval seconds while waiting for shared slots (default 15).
  account_key: Shared concurrency-guard key for the current Gemini account (default "default").
  adapter: Optional demand adapter ("feishu" or "file").
  board: Optional file board path when adapter == "file".
  avoid_flows: Optional path to avoid_outdated_flows.json.
  dry_run: If True, run preflight/triage and offline gates without mutating remote DB or closing Feishu.
  include_wave_b: If True, pass --include-wave-b to lane_router.py to release Wave_B atomic cards (default False).
  author_type: Subagent type for Author steps (default "self"; set e.g. "lca-card-author" in Plan/Execute sessions).
  author_model: Optional model override for Author steps (default None -> inherit).
  reviewer_model: Optional model override for Reviewer steps (default None -> inherit).
  resume_existing: If True, reuse valid existing workspace/runs/<id>/author-result.json and skip re-running Author.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(WORKSPACES[0]).resolve()
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))
PY = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").is_file() else sys.executable

from persist_card import discover_process_candidates  # noqa: E402
from work_modes import ATOMIC_CARD, render_mode_banner  # noqa: E402

LANE = args.get("lane", "lane-1")
PARITY = args.get("parity", "all")
ROLE = args.get("role")
BATCH_SIZE = int(args.get("batch_size", 8))
MAX_WAVES = int(args.get("max_waves", 0))
MAX_CONCURRENCY = max(1, min(int(args.get("max_concurrency", 4)), 6))
MAX_ACCOUNT_SLOTS = max(1, int(args.get("max_account_slots", 8)))
SLOT_WAIT_SECONDS = max(0, int(args.get("slot_wait_seconds", 300)))
SLOT_POLL_SECONDS = max(1, int(args.get("slot_poll_seconds", 15)))
ACCOUNT_KEY = str(args.get("account_key", "default"))
ADAPTER = args.get("adapter")
BOARD = args.get("board")
AVOID_FLOWS = args.get("avoid_flows")
DRY_RUN = bool(args.get("dry_run", False))
INCLUDE_WAVE_B = bool(args.get("include_wave_b", False))
EFFECTIVE_MAX_WAVES = 1 if (DRY_RUN and MAX_WAVES <= 0) else MAX_WAVES
RUN_TS = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
AUTHOR_TYPE = str(args.get("author_type") or "self")
AUTHOR_MODEL = args.get("author_model") or None
REVIEWER_MODEL = args.get("reviewer_model") or None
RESUME_EXISTING = bool(args.get("resume_existing", False))
MAX_REVIEW_ROUNDS = 2

AUTHOR_SCHEMA = {
    "type": "object",
    "required": ["demand_id", "status", "summary"],
    "properties": {
        "demand_id": {"type": "string"},
        "status": {"type": "string", "enum": ["ready_for_review", "blocked_evidence", "blocked_console"]},
        "source_uuid": {"type": ["string", "null"]},
        "process_uuid": {"type": ["string", "null"]},
        "recommended_reason_code": {"type": ["string", "null"]},
        "summary": {"type": "string"},
    },
}

_RAW_REVIEW_SCHEMA = json.loads((ROOT / "schemas" / "review-verdict.schema.json").read_text(encoding="utf-8"))
REVIEW_VERDICT_SCHEMA = {k: v for k, v in _RAW_REVIEW_SCHEMA.items() if k not in ("$schema", "$id")}


def _run_py(script: str, *cli_args: str, check: bool = True) -> dict:
    cmd = [PY, str(ROOT / script), *cli_args]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{script} failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    out = (proc.stdout or "").strip()
    if out.startswith("{") or out.startswith("["):
        return json.loads(out)
    return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


def _demand_base_args() -> list[str]:
    base = ["--root", str(ROOT)]
    if ADAPTER:
        base.extend(["--adapter", ADAPTER])
    if BOARD:
        base.extend(["--board", BOARD])
    return base


def _render_template(rel_path: str, values: dict[str, str]) -> str:
    text = (ROOT / rel_path).read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def _chunked(items: list, size: int):
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def _append_escalation(entry: dict) -> None:
    qpath = ROOT / "workspace" / "runs" / "_loop-state" / "lead-escalation-queue.jsonl"
    qpath.parent.mkdir(parents=True, exist_ok=True)
    with qpath.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _release_leases(leases: list[str]) -> None:
    for lease_id in leases:
        _run_py(
            "bin/concurrency_guard.py",
            "--root",
            str(ROOT),
            "--account-key",
            ACCOUNT_KEY,
            "release",
            "--lease-id",
            lease_id,
            check=False,
        )


def _acquire_chunk_leases(entries: list[dict]) -> list[str]:
    if not entries:
        return []
    cmd_args = [
        "bin/concurrency_guard.py",
        "--root",
        str(ROOT),
        "--account-key",
        ACCOUNT_KEY,
        "--max-slots",
        str(MAX_ACCOUNT_SLOTS),
        "acquire-batch",
        "--owner-id",
        f"run_workflow:{LANE}:{PARITY}:{CONVERSATION_ID}",
        "--wait-seconds",
        str(SLOT_WAIT_SECONDS),
        "--poll-seconds",
        str(SLOT_POLL_SECONDS),
    ]
    for entry in entries:
        cmd_args.extend(["--demand-id", str(entry["demand_id"])])
    acq = _run_py(*cmd_args)
    return [str(lease["lease_id"]) for lease in acq.get("leases") or ()]


def _has_local_outcome(demand_id: str) -> bool:
    for rel in (
        ROOT / "workspace" / "archive" / "draft-saved" / demand_id / "OUTCOME.json",
        ROOT / "workspace" / "archive" / "completed" / demand_id / "OUTCOME.json",
        ROOT / "workspace" / "archive" / "abandoned" / demand_id / "OUTCOME.json",
        ROOT / "workspace" / "runs" / demand_id / "OUTCOME.json",
    ):
        if rel.is_file():
            return True
    return False


def _write_review_artifacts(demand_id: str, round_num: int, verdict: dict) -> None:
    run_dir = ROOT / "workspace" / "runs" / demand_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "review-verdict.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        f"# Independent Scientific Review — {demand_id} (Round {round_num})",
        "",
        f"- **Verdict**: `{verdict.get('verdict')}`",
        f"- **Summary**: {verdict.get('summary') or '-'}",
        f"- **Recommended Reason Code**: `{verdict.get('recommended_reason_code') or '-'}`",
        "",
        "## Material Issues",
    ]
    issues = verdict.get("material_issues") or []
    if issues:
        for iss in issues:
            lines.append(f"- **[{iss.get('severity')}] `{iss.get('code')}`**: {iss.get('detail')} (Fix: {iss.get('fix_hint')})")
    else:
        lines.append("- None")
    notes = verdict.get("non_blocking_notes") or []
    lines.extend(["", "## Non-Blocking Notes"])
    if notes:
        for note in notes:
            lines.append(f"- {note}")
    else:
        lines.append("- None")
    (run_dir / f"scientific-review-r{round_num}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _offline_gate(demand_id: str) -> tuple[bool, dict]:
    run_dir = ROOT / "workspace" / "runs" / demand_id
    cmd = [PY, str(ROOT / "bin" / "check_package_closure.py"), str(run_dir)]
    ref_docs_list = [
        p
        for p in (
            run_dir / "reference-documents.json",
            ROOT / "workspace" / "sources" / demand_id / "reference-documents.json",
        )
        if p.is_file()
    ]
    for ref_docs in ref_docs_list:
        cmd.extend(["--reference-documents", str(ref_docs)])
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
    report = json.loads(proc.stdout) if (proc.stdout or "").strip().startswith("{") else {"ok": False, "error": proc.stderr}
    (run_dir / "package-closure-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not report.get("ok"):
        return False, report

    prc_files = discover_process_candidates(run_dir)
    for prc_file in prc_files:
        v_cmd = [
            PY,
            str(ROOT / "bin" / "launch.py"),
            "--role",
            "research",
            "cli",
            "dataset",
            "process",
            "validate",
            "--input",
            str(prc_file),
            "--checks",
            "schema,business",
            "--json",
        ]
        if ref_docs_list:
            v_cmd.extend(["--reference-documents", str(ref_docs_list[0])])
        v_proc = subprocess.run(
            v_cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        v_doc = json.loads(v_proc.stdout) if (v_proc.stdout or "").strip().startswith("{") else {"outcome": "error", "stderr": v_proc.stderr}
        (run_dir / "process-validation-offline.json").write_text(json.dumps(v_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if v_proc.returncode != 0 or v_doc.get("outcome") != "validation_passed":
            return False, v_doc
    return True, report


phase("Preflight & Environment Check")
doctor = _run_py("bin/setup_local.py", "--doctor", check=False)
if not (doctor.get("ok") or (doctor.get("doctor") or {}).get("ok")):
    raise RuntimeError(f"setup_local --doctor failed: {json.dumps(doctor, ensure_ascii=False)}")
if not DRY_RUN:
    auth_doc = _run_py("bin/launch.py", "--role", "editor", "cli", "auth", "whoami", "--json", check=False)
    if auth_doc.get("status") != "completed" or auth_doc.get("outcome") != "identity_verified":
        raise RuntimeError(
            "TianGong editor OAuth identity_verified preflight failed (refresh login before live production): "
            f"{json.dumps(auth_doc, ensure_ascii=False)}"
        )
log(
    f"Doctor OK | lane={LANE} parity={PARITY} batch_size={BATCH_SIZE} "
    f"max_waves={EFFECTIVE_MAX_WAVES if EFFECTIVE_MAX_WAVES > 0 else 'continuous'} "
    f"concurrency={MAX_CONCURRENCY} dry_run={DRY_RUN}"
)

wave_summaries = []
seen_yellow: set[str] = set()
_qpath = ROOT / "workspace" / "runs" / "_loop-state" / "lead-escalation-queue.jsonl"
if _qpath.is_file():
    for _line in _qpath.read_text(encoding="utf-8").splitlines():
        if not _line.strip():
            continue
        try:
            _row = json.loads(_line)
            if isinstance(_row, dict) and _row.get("demand_id"):
                seen_yellow.add(str(_row["demand_id"]))
        except ValueError:
            pass

wave_idx = 0
prev_zero_progress_ids: tuple[str, ...] | None = None
while EFFECTIVE_MAX_WAVES <= 0 or wave_idx < EFFECTIVE_MAX_WAVES:
    wave_idx += 1
    phase(f"Wave {wave_idx}: Triage & Claim")
    guard_status = _run_py("bin/concurrency_guard.py", "--root", str(ROOT), "--account-key", ACCOUNT_KEY, "--max-slots", str(MAX_ACCOUNT_SLOTS), "status")
    if guard_status["breaker_open"] or guard_status["cooldown_active"]:
        log(f"Stopping loop: concurrency_guard blocked (breaker_open={guard_status['breaker_open']}, cooldown={guard_status['cooldown_active']})")
        break

    plan_args = ["plan-batch", "--lane", LANE, "--limit", str(BATCH_SIZE), "--parity", PARITY, "--json"]
    if ROLE:
        plan_args.extend(["--role", ROLE])
    if ADAPTER:
        plan_args = ["--adapter", ADAPTER, *plan_args]
    if BOARD:
        plan_args = ["--board", BOARD, *plan_args]
    if AVOID_FLOWS:
        plan_args = ["--avoid-flows", str(AVOID_FLOWS), *plan_args]
    if INCLUDE_WAVE_B:
        plan_args.append("--include-wave-b")

    plan = _run_py("bin/lane_router.py", "--root", str(ROOT), *plan_args)
    log(f"Wave {wave_idx} plan counts: {plan['selected_counts']}")

    for yellow_item in plan["yellow_lead"]:
        did_y = yellow_item["demand_id"]
        if did_y not in seen_yellow:
            seen_yellow.add(did_y)
            _append_escalation({"wave": wave_idx, "lane": LANE, **yellow_item})

    if not DRY_RUN:
        for red_item in plan["red_console"]:
            did = red_item["demand_id"]
            _run_py("bin/demand.py", *_demand_base_args(), "claim", did)
            rdir = ROOT / "workspace" / "runs" / did
            (rdir / "console_action_needed.json").write_text(
                json.dumps(red_item["console_action_needed"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            _run_py(
                "bin/persist_card.py",
                "--root",
                str(ROOT),
                *(["--adapter", ADAPTER] if ADAPTER else []),
                *(["--board", BOARD] if BOARD else []),
                "card",
                did,
                "--mode",
                "nonbuild",
                "--status",
                "blocked",
                "--reason-code",
                red_item["reason_code"],
                "--blocker-category",
                red_item["reason_code"],
                "--summary",
                red_item["reason"],
            )

    green_items = plan["green_auto"]
    if not green_items:
        log(f"No remaining green_auto items in lane={LANE} parity={PARITY}; exiting cleanly.")
        break
    wave_demand_ids = tuple(str(e["demand_id"]) for e in green_items)
    if not DRY_RUN and prev_zero_progress_ids is not None and wave_demand_ids == prev_zero_progress_ids:
        log(
            f"Stopping loop: consecutive zero-progress wave on identical demand_ids={list(wave_demand_ids)}; "
            "inspect _loop-state/lead-escalation-queue.jsonl before retrying."
        )
        break

    claimed_entries: list[dict] = []
    closed_ids: set[str] = set()
    try:
        for entry in green_items:
            did = entry["demand_id"]
            if not DRY_RUN:
                _run_py("bin/demand.py", *_demand_base_args(), "claim", did)
            else:
                rdir = ROOT / "workspace" / "runs" / did
                rdir.mkdir(parents=True, exist_ok=True)
                (rdir / "demand.json").write_text(json.dumps(entry["demand"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            claimed_entries.append(entry)

        phase(f"Wave {wave_idx}: Parallel Authoring (max={MAX_CONCURRENCY})")
        author_results: dict[str, dict] = {}
        to_author: list[dict] = []
        for entry in claimed_entries:
            did = entry["demand_id"]
            existing_path = ROOT / "workspace" / "runs" / did / "author-result.json"
            reused = False
            if RESUME_EXISTING and existing_path.is_file():
                try:
                    existing_doc = json.loads(existing_path.read_text(encoding="utf-8"))
                    if (
                        isinstance(existing_doc, dict)
                        and existing_doc.get("demand_id") == did
                        and existing_doc.get("status") in ("ready_for_review", "blocked_evidence", "blocked_console")
                    ):
                        author_results[did] = existing_doc
                        reused = True
                        log(f"Reusing existing author-result.json for {did} (status={existing_doc.get('status')})")
                except (OSError, ValueError):
                    pass
            if not reused:
                to_author.append(entry)

        for chunk in _chunked(to_author, MAX_CONCURRENCY):
            async def _run_author(entry):
                d = entry["demand"]
                did = d["demand_id"]
                prompt = _render_template(
                    entry["prompt_template"],
                    {
                        "demand_id": did,
                        "title": d.get("title") or "",
                        "target_ref": d.get("target_ref") or "",
                        "work_bundle": d.get("work_bundle") or "",
                        "build_wave": d.get("build_wave") or "",
                        "scope_summary": d.get("scope_summary") or "",
                        "acceptance_criteria": d.get("acceptance_criteria") or "",
                        "run_dir": f"workspace/runs/{did}",
                        "overlay_path": "workspace/references/flow-lock-v2/flow_registry_overlay.jsonl",
                        "avoid_flows_hint": str(AVOID_FLOWS or "none"),
                        "work_mode": ATOMIC_CARD,
                        "mode_guard": render_mode_banner(ATOMIC_CARD),
                    },
                ) + f"\n\nReminder: pass the exact `{did}` author-result.json object to your `finish` tool.\n"
                try:
                    return await agent(prompt, schema=AUTHOR_SCHEMA, type_name=AUTHOR_TYPE, model=AUTHOR_MODEL, role=f"Author {did}")
                except Exception as exc:
                    return {"demand_id": did, "status": "agent_error", "error": str(exc), "summary": str(exc)[:300]}

            chunk_leases = _acquire_chunk_leases(chunk)
            try:
                chunk_res = await parallel(chunk, _run_author)
            finally:
                _release_leases(chunk_leases)
            for entry, res in zip(chunk, chunk_res):
                author_results[entry["demand_id"]] = res

        phase(f"Wave {wave_idx}: Offline Gate & Independent Review")
        ready_for_review: list[dict] = []
        manifest_items: list[dict] = []
        review_rounds_map: dict[str, int] = {}
        first_pass_map: dict[str, bool] = {}
        agent_errors_in_wave = False

        for entry in claimed_entries:
            did = entry["demand_id"]
            ares = author_results[did]
            if ares.get("status") == "agent_error":
                agent_errors_in_wave = True
                err_msg = str(ares.get("error") or ares.get("summary") or "author_agent_error")
                seen_yellow.add(did)
                _append_escalation({"wave": wave_idx, "lane": LANE, "demand_id": did, "reason": "author_agent_error", "error": err_msg})
                rec_args = ["--root", str(ROOT), "--account-key", ACCOUNT_KEY, "record-outcome", "--reason", err_msg[:200]]
                if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                    rec_args.append("--quota-exhausted")
                _run_py("bin/concurrency_guard.py", *rec_args, check=False)
                if not DRY_RUN:
                    _run_py("bin/demand.py", *_demand_base_args(), "release", did, check=False)
                log(f"Author agent error on {did} (isolated from siblings): {err_msg[:200]}")
                continue
            if ares["status"] == "blocked_evidence":
                manifest_items.append(
                    {
                        "demand_id": did,
                        "mode": "nonbuild",
                        "status": "blocked",
                        "reason_code": ares.get("recommended_reason_code") or "blocked:evidence-gap",
                        "blocker_category": ares.get("recommended_reason_code") or "blocked:evidence-gap",
                        "summary": ares["summary"],
                    }
                )
                continue
            if ares["status"] == "blocked_console":
                manifest_items.append(
                    {
                        "demand_id": did,
                        "mode": "nonbuild",
                        "status": "blocked",
                        "reason_code": ares.get("recommended_reason_code") or "blocked:console-action",
                        "blocker_category": ares.get("recommended_reason_code") or "blocked:console-action",
                        "summary": ares["summary"],
                    }
                )
                continue

            gate_ok, gate_report = _offline_gate(did)
            if not gate_ok:
                repair_prompt = (
                    f"Your package for {did} failed offline gates. Fix all reported issues inside workspace/runs/{did}/ "
                    f"and re-verify locally:\n{json.dumps(gate_report, ensure_ascii=False)[:4000]}"
                )
                repair_leases = _acquire_chunk_leases([entry])
                try:
                    ares = await agent(repair_prompt, schema=AUTHOR_SCHEMA, type_name=AUTHOR_TYPE, model=AUTHOR_MODEL, role=f"Repair Gate {did}")
                except Exception as exc:
                    ares = {"demand_id": did, "status": "agent_error", "summary": str(exc)[:300]}
                finally:
                    _release_leases(repair_leases)
                gate_ok, gate_report = _offline_gate(did)
                if not gate_ok:
                    seen_yellow.add(did)
                    _append_escalation({"wave": wave_idx, "lane": LANE, "demand_id": did, "reason": "offline_gate_failed", "report": gate_report})
                    manifest_items.append(
                        {
                            "demand_id": did,
                            "mode": "nonbuild",
                            "status": "blocked",
                            "reason_code": "blocked:offline-gate-failed",
                            "blocker_category": "blocked:offline-gate-failed",
                            "summary": f"Offline gate failed after repair attempt: {ares['summary']}",
                        }
                    )
                    continue
            ready_for_review.append(entry)

        # Round 1 Independent Read-Only Review
        verdicts: dict[str, dict] = {}
        for chunk in _chunked(ready_for_review, MAX_CONCURRENCY):
            async def _run_review(entry):
                did = entry["demand_id"]
                rprompt = _render_template(
                    "workflows/demand-batch-loop/prompts/reviewer_readonly.md",
                    {"demand_id": did, "run_dir": f"workspace/runs/{did}", "round": "1"},
                )
                try:
                    return await agent(rprompt, schema=REVIEW_VERDICT_SCHEMA, type_name="research", model=REVIEWER_MODEL, role=f"Reviewer R1 {did}")
                except Exception as exc:
                    return {
                        "schema": "tiangong-lca-workbench.review-verdict.v1",
                        "demand_id": did,
                        "round": 1,
                        "verdict": "ESCALATE_LEAD",
                        "material_issues": [],
                        "non_blocking_notes": [f"Reviewer agent error: {str(exc)[:300]}"],
                        "recommended_reason_code": "blocked:reviewer-agent-error",
                        "summary": f"Reviewer agent error: {str(exc)[:200]}",
                    }

            chunk_leases = _acquire_chunk_leases(chunk)
            try:
                r_res = await parallel(chunk, _run_review)
            finally:
                _release_leases(chunk_leases)
            for entry, v in zip(chunk, r_res):
                _write_review_artifacts(entry["demand_id"], 1, v)
                verdicts[entry["demand_id"]] = v
                review_rounds_map[entry["demand_id"]] = 1
                first_pass_map[entry["demand_id"]] = v["verdict"] == "PASS"

        # Optional Round 2 targeted revision & re-review
        for entry in ready_for_review:
            did = entry["demand_id"]
            v = verdicts[did]
            if v["verdict"] == "REVISE" and MAX_REVIEW_ROUNDS >= 2:
                fix_prompt = (
                    f"Independent Reviewer R1 requested revisions on {did}. Fix ONLY these material issues in workspace/runs/{did}/:\n"
                    f"{json.dumps(v['material_issues'], ensure_ascii=False)}"
                )
                r2_leases = _acquire_chunk_leases([entry])
                try:
                    try:
                        r2_author = await agent(fix_prompt, schema=AUTHOR_SCHEMA, type_name=AUTHOR_TYPE, model=AUTHOR_MODEL, role=f"Revise R2 {did}")
                    except Exception as exc:
                        r2_author = {"demand_id": did, "status": "agent_error", "error": str(exc), "summary": str(exc)[:300]}
                    if r2_author.get("status") in ("blocked_evidence", "blocked_console"):
                        vtype = "BLOCK_EVIDENCE" if r2_author.get("status") == "blocked_evidence" else "BLOCK_CONSOLE"
                        v2 = {
                            "schema": "tiangong-lca-workbench.review-verdict.v1",
                            "demand_id": did,
                            "round": 2,
                            "verdict": vtype,
                            "material_issues": [],
                            "non_blocking_notes": ["Author returned blocked status during Round 2 revision."],
                            "recommended_reason_code": r2_author.get("recommended_reason_code")
                            or ("blocked:evidence-gap" if vtype == "BLOCK_EVIDENCE" else "blocked:console-action"),
                            "summary": r2_author.get("summary") or f"Round 2 revision returned {r2_author.get('status')}",
                        }
                        _write_review_artifacts(did, 2, v2)
                        verdicts[did] = v2
                        review_rounds_map[did] = 2
                    elif r2_author.get("status") != "agent_error":
                        gate_ok, _ = _offline_gate(did)
                        if gate_ok:
                            r2_prompt = _render_template(
                                "workflows/demand-batch-loop/prompts/reviewer_readonly.md",
                                {"demand_id": did, "run_dir": f"workspace/runs/{did}", "round": "2"},
                            )
                            try:
                                v2 = await agent(r2_prompt, schema=REVIEW_VERDICT_SCHEMA, type_name="research", model=REVIEWER_MODEL, role=f"Reviewer R2 {did}")
                            except Exception as exc:
                                v2 = {
                                    "schema": "tiangong-lca-workbench.review-verdict.v1",
                                    "demand_id": did,
                                    "round": 2,
                                    "verdict": "ESCALATE_LEAD",
                                    "material_issues": [],
                                    "non_blocking_notes": [f"Reviewer R2 error: {str(exc)[:300]}"],
                                    "recommended_reason_code": "blocked:reviewer-agent-error",
                                    "summary": f"Reviewer R2 error: {str(exc)[:200]}",
                                }
                            _write_review_artifacts(did, 2, v2)
                            verdicts[did] = v2
                            review_rounds_map[did] = 2
                finally:
                    _release_leases(r2_leases)

            final_v = verdicts[did]
            if final_v["verdict"] == "PASS":
                manifest_items.append(
                    {
                        "demand_id": did,
                        "mode": "build",
                        "summary": final_v["summary"],
                        "review_rounds": review_rounds_map[did],
                        "first_pass": "true" if first_pass_map[did] else "false",
                        "host_profile": "antigravity-workflow",
                        "dry_run_only": DRY_RUN,
                    }
                )
            elif final_v["verdict"] in ("BLOCK_EVIDENCE", "BLOCK_CONSOLE"):
                rc = final_v.get("recommended_reason_code") or (
                    "blocked:evidence-gap" if final_v["verdict"] == "BLOCK_EVIDENCE" else "blocked:console-action"
                )
                manifest_items.append(
                    {
                        "demand_id": did,
                        "mode": "nonbuild",
                        "status": "blocked",
                        "reason_code": rc,
                        "blocker_category": rc,
                        "review_rounds": review_rounds_map[did],
                        "first_pass": "false",
                        "host_profile": "antigravity-workflow",
                        "summary": final_v["summary"],
                    }
                )
            else:
                seen_yellow.add(did)
                _append_escalation({"wave": wave_idx, "lane": LANE, "demand_id": did, "verdict": final_v})
                manifest_items.append(
                    {
                        "demand_id": did,
                        "mode": "nonbuild",
                        "status": "blocked",
                        "reason_code": final_v.get("recommended_reason_code") or "blocked:escalated-to-lead",
                        "blocker_category": "escalate:lead-review",
                        "review_rounds": review_rounds_map[did],
                        "first_pass": "false",
                        "host_profile": "antigravity-workflow",
                        "summary": final_v["summary"],
                    }
                )

        phase(f"Wave {wave_idx}: Serial Persist & Close")
        conv_tag = "".join(ch for ch in str(CONVERSATION_ID or "local")[:8] if ch.isalnum() or ch in ("-", "_")) or "local"
        wave_dir = ROOT / "workspace" / "runs" / "_loop-state" / f"wave-{LANE}-{PARITY}-{conv_tag}-{RUN_TS}-w{wave_idx}"
        wave_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = wave_dir / "persist-manifest.json"
        manifest_path.write_text(json.dumps(manifest_items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if DRY_RUN:
            log(f"DRY_RUN=True: skipping remote persist_card.py calls for {len(manifest_items)} items; manifest saved to {manifest_path}")
            wave_summaries.append({"wave": wave_idx, "dry_run": True, "count": len(manifest_items)})
        elif manifest_items:
            per_card_results: list[dict] = []
            persist_errors_in_wave = False
            build_attempted = 0
            build_succeeded = 0
            quota_recorded_in_persist = False
            last_persist_error = ""
            for mitem in manifest_items:
                mdid = str(mitem["demand_id"])
                is_build = str(mitem.get("mode", "build")) == "build"
                if is_build:
                    build_attempted += 1
                card_args = ["--root", str(ROOT)]
                if ADAPTER:
                    card_args.extend(["--adapter", ADAPTER])
                if BOARD:
                    card_args.extend(["--board", BOARD])
                card_args.extend(["card", mdid, "--mode", str(mitem.get("mode", "build")), "--summary", str(mitem["summary"])])
                if is_build:
                    if mitem.get("reference_documents"):
                        card_args.extend(["--reference-documents", str(mitem["reference_documents"])])
                    if mitem.get("overlay"):
                        card_args.extend(["--overlay", str(mitem["overlay"])])
                    if mitem.get("dry_run_only"):
                        card_args.append("--dry-run-only")
                else:
                    card_args.extend(["--status", str(mitem.get("status") or "blocked")])
                    if mitem.get("reason_code"):
                        card_args.extend(["--reason-code", str(mitem["reason_code"])])
                    if mitem.get("result_ref"):
                        card_args.extend(["--result-ref", str(mitem["result_ref"])])
                for opt_key, cli_flag in (
                    ("review_rounds", "--review-rounds"),
                    ("first_pass", "--first-pass"),
                    ("host_profile", "--host-profile"),
                    ("blocker_category", "--blocker-category"),
                ):
                    if mitem.get(opt_key) is not None:
                        card_args.extend([cli_flag, str(mitem[opt_key])])
                try:
                    c_res = _run_py("bin/persist_card.py", *card_args)
                    closed_ids.add(mdid)
                    if is_build:
                        build_succeeded += 1
                    per_card_results.append(c_res)
                except Exception as card_exc:
                    persist_errors_in_wave = True
                    err_txt = str(card_exc)
                    last_persist_error = err_txt[:200]
                    per_card_results.append({"demand_id": mdid, "disposition": "persist_error", "error": err_txt[:400]})
                    _append_escalation({"wave": wave_idx, "lane": LANE, "demand_id": mdid, "reason": "persist_card_error", "error": err_txt[:400]})
                    is_quota = "429" in err_txt or "RESOURCE_EXHAUSTED" in err_txt
                    if is_quota:
                        _run_py(
                            "bin/concurrency_guard.py",
                            "--root",
                            str(ROOT),
                            "--account-key",
                            ACCOUNT_KEY,
                            "record-outcome",
                            "--reason",
                            err_txt[:200],
                            "--quota-exhausted",
                            check=False,
                        )
                        quota_recorded_in_persist = True
                    is_unknown_write = "PersistWriteUnknownError" in err_txt or "WRITE_OUTCOME_UNKNOWN" in err_txt
                    if not _has_local_outcome(mdid) and not is_unknown_write:
                        _run_py("bin/demand.py", *_demand_base_args(), "release", mdid, check=False)
                    log(f"Persist error on {mdid} (isolated from siblings): {err_txt[:200]}")

            (wave_dir / "persist-manifest.results.json").write_text(
                json.dumps(per_card_results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            all_builds_failed = build_attempted > 0 and build_succeeded == 0
            all_persists_failed = len(closed_ids) == 0 and persist_errors_in_wave
            if (all_builds_failed or all_persists_failed) and not quota_recorded_in_persist:
                _run_py(
                    "bin/concurrency_guard.py",
                    "--root",
                    str(ROOT),
                    "--account-key",
                    ACCOUNT_KEY,
                    "record-outcome",
                    "--reason",
                    f"wave_persist_failed:{last_persist_error[:160]}",
                    check=False,
                )
            elif not agent_errors_in_wave and len(closed_ids) > 0:
                _run_py("bin/concurrency_guard.py", "--root", str(ROOT), "--account-key", ACCOUNT_KEY, "record-outcome", "--ok")
            wave_summaries.append({"wave": wave_idx, "count": len(closed_ids), "results": per_card_results})
            log(f"Wave {wave_idx} persisted & closed {len(closed_ids)}/{len(manifest_items)} cards.")
        else:
            wave_summaries.append({"wave": wave_idx, "count": 0, "results": []})
            log(f"Wave {wave_idx}: 0 persistable items produced.")
        prev_zero_progress_ids = wave_demand_ids if (not DRY_RUN and len(closed_ids) == 0) else None
    except Exception as exc:
        msg = str(exc)
        is_429 = "429" in msg or "RESOURCE_EXHAUSTED" in msg
        rec_args = ["--root", str(ROOT), "--account-key", ACCOUNT_KEY, "record-outcome", "--reason", msg[:200]]
        if is_429:
            rec_args.append("--quota-exhausted")
        _run_py("bin/concurrency_guard.py", *rec_args, check=False)
        if not DRY_RUN:
            for entry in claimed_entries:
                rel_did = entry["demand_id"]
                if rel_did not in closed_ids and not _has_local_outcome(rel_did):
                    _run_py("bin/demand.py", *_demand_base_args(), "release", rel_did, check=False)
        raise

log(f"Loop complete: {len(wave_summaries)} wave(s) executed.")
wave_summaries
