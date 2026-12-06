#!/usr/bin/env python3
"""Unattended single-card outer loop, golden calibration, and Console handoff scanner."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from check_package_closure import check_package_closure  # noqa: E402
from concurrency_guard import (  # noqa: E402
    ConcurrencyGuardError,
    acquire_slot,
    assert_can_dispatch,
    heartbeat_slot,
    record_outcome,
    release_slot,
)
from demand import _load_dotenv  # noqa: E402
from lane_router import load_lanes_config, plan_lane_batch  # noqa: E402
from persist_card import CardPersister, PersistCardError, PersistReconcileRequiredError  # noqa: E402
from workbench_safety.write_journal import has_pending_reconcile  # noqa: E402
from workbench_safety.circuit_breaker import (  # noqa: E402
    check_dispatch_allowed,
    load_autopilot_config,
    record_scoped_outcome,
    trigger_emergency_stop,
    EmergencyStopError,
    ScopedBreakerOpenError,
)
from workbench_safety.meta_gate import (  # noqa: E402
    L0_PROTECTED_RELPATHS,
    MetaGateViolation,
    capture_l0_digests,
    verify_l0_integrity,
)

SCHEMA = "tiangong-lca-workbench.worker-loop.v1"
CALIBRATION_SCHEMA = "tiangong-lca-workbench.calibration-report.v1"
HANDOFF_SCAN_SCHEMA = "tiangong-lca-workbench.console-handoff-scan.v1"
OUTCOME_REQUIRED_FIELDS = ("schema", "demand_id", "status", "closed_at", "summary")
OUTCOME_STATUSES = frozenset({"draft_for_review", "submitted", "published", "blocked", "abandoned"})


class WorkerLoopError(RuntimeError):
    """Raised on configuration or unrecoverable outer-loop failures."""


def _default_python(root: Path) -> str:
    venv_py = root / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.is_file() else sys.executable


def _bin_tool(root: Path, filename: str) -> Path:
    cand = root / "bin" / filename
    return cand if cand.is_file() else (BIN_DIR / filename)


def _is_quota_429(text: str) -> bool:
    lowered = (text or "").lower()
    return "resource_exhausted" in lowered or "code 429" in lowered or "http 429" in lowered or "individual quota reached" in lowered


def render_locked_prompt(root: Path, template_rel: str, item: dict[str, Any], *, avoid_flows: Path | None = None) -> str:
    from work_modes import ATOMIC_CARD, render_mode_banner

    did = str(item.get("demand_id") or "")
    tpl = (root / template_rel).read_text(encoding="utf-8")
    values = {
        "demand_id": did,
        "title": str(item.get("title") or ""),
        "target_ref": str(item.get("target_ref") or ""),
        "work_bundle": str(item.get("work_bundle") or ""),
        "build_wave": str(item.get("build_wave") or ""),
        "scope_summary": str(item.get("scope_summary") or ""),
        "acceptance_criteria": str(item.get("acceptance_criteria") or ""),
        "run_dir": f"workspace/runs/{did}",
        "overlay_path": "workspace/references/flow-lock-v2/flow_registry_overlay.jsonl",
        "avoid_flows_hint": str(avoid_flows) if avoid_flows else "none",
        "work_mode": ATOMIC_CARD,
        "mode_guard": render_mode_banner(ATOMIC_CARD),
    }
    for k, v in values.items():
        tpl = tpl.replace("{" + k + "}", v)
    return tpl


def _validate_outcome_file(path: Path, expected_demand_id: str, *, claimed_at=None,
                           require_board_confirmed=True) -> tuple[bool, str]:
    if not path.is_file():
        return False, f"Missing OUTCOME.json at {path}"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"Invalid OUTCOME.json JSON: {exc}"
    if not isinstance(doc, dict):
        return False, "OUTCOME.json must be an object"
    for key in OUTCOME_REQUIRED_FIELDS:
        if not doc.get(key):
            return False, f"OUTCOME.json missing required field '{key}'"
    if doc.get("schema") != "tiangong-lca-workbench.outcome.v1":
        return False, f"Unexpected OUTCOME schema: {doc.get('schema')!r}"
    if doc.get("demand_id") != expected_demand_id:
        return False, f"OUTCOME demand_id {doc.get('demand_id')!r} != {expected_demand_id!r}"
    if doc.get("status") not in OUTCOME_STATUSES:
        return False, f"Invalid OUTCOME status: {doc.get('status')!r}"
    if require_board_confirmed and doc.get("board_confirmed") is not True:
        return False, "OUTCOME board_confirmed must be true"
    try:
        closed = datetime.fromisoformat(doc["closed_at"].replace("Z", "+00:00"))
        if closed.tzinfo is None:
            return False, "OUTCOME closed_at must include timezone"
        if claimed_at is not None:
            claim = datetime.fromisoformat(str(claimed_at).replace("Z", "+00:00"))
            if claim.tzinfo is None or closed < claim:
                return False, "OUTCOME predates current claim or claim lacks timezone"
    except (ValueError, TypeError, AttributeError):
        return False, "Invalid OUTCOME/claim timestamp"
    return True, "ok"


def _find_card_outcome(root: Path, demand_id: str, *, claimed_at=None) -> Path | None:
    candidates = [
        root / "workspace" / "runs" / demand_id / "OUTCOME.json",
        root / "workspace" / "archive" / "draft-saved" / demand_id / "OUTCOME.json",
        root / "workspace" / "archive" / "completed" / demand_id / "OUTCOME.json",
        root / "workspace" / "archive" / "abandoned" / demand_id / "OUTCOME.json",
    ]
    for cand in candidates:
        if _validate_outcome_file(cand, demand_id, claimed_at=claimed_at)[0]:
            return cand
    return None


def _append_yellow_escalation(root: Path, entry: dict[str, Any]) -> Path:
    qpath = root / "workspace" / "runs" / "_loop-state" / "lead-escalation-queue.jsonl"
    qpath.parent.mkdir(parents=True, exist_ok=True)
    with qpath.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return qpath


def _antigravity_api_call(method: str, body: dict[str, Any], *, timeout: float = 30.0) -> dict[str, Any]:
    addr = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        raise WorkerLoopError("Missing ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN for antigravity-api backend")
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/{method}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def dispatch_worker_backend(
    root: Path,
    *,
    backend: str,
    demand_id: str,
    lane: str,
    prompt_text: str,
    timeout_seconds: int = 1800,
    worker_cmd: str | None = None,
    antigravity_model: str = "pro",
    api_call: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, str, str]:
    run_dir = root / "workspace" / "runs" / demand_id
    run_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = run_dir / "worker-prompt.md"
    prompt_path.write_text(prompt_text, encoding="utf-8")

    if backend == "codex-cli":
        work_dir = run_dir / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        codex_home = (root / ".harness-local/codex-homes/author").resolve()
        codex_home.mkdir(parents=True, exist_ok=True)
        safe_vars = ('PATH', 'HOME', 'USER', 'LOGNAME', 'TMPDIR', 'LANG', 'LC_ALL', 'TERM',
                     'SSL_CERT_FILE', 'SSL_CERT_DIR')
        isolated_env = {k: os.environ[k] for k in safe_vars if k in os.environ}
        isolated_env['CODEX_HOME'] = str(codex_home)
        cmd = [
            "codex",
            "exec",
            "--ignore-user-config",
            *[arg for feature in ('hooks', 'plugins', 'apps', 'computer_use', 'browser_use',
                                 'multi_agent', 'multi_agent_v2') for arg in ('--disable', feature)],
            "-s",
            "workspace-write",
            "-c",
            'approval_policy="never"',
            "-C",
            str(work_dir),
            prompt_text,
        ]
        try:
            proc = subprocess.run(cmd, cwd=str(work_dir), env=isolated_env, capture_output=True,
                                  text=True, timeout=timeout_seconds, check=False)
            return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"codex-cli timed out after {timeout_seconds}s"

    if backend == "command":
        if not worker_cmd:
            raise WorkerLoopError("--worker-cmd is required when --backend command is used")
        formatted = (
            worker_cmd.replace("{demand_id}", demand_id)
            .replace("{run_dir}", str(run_dir))
            .replace("{prompt_file}", str(prompt_path))
            .replace("{lane}", lane)
        )
        try:
            proc = subprocess.run(formatted, cwd=str(root), shell=True, capture_output=True, text=True, timeout=timeout_seconds, check=False)
            return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"command timed out after {timeout_seconds}s"

    if backend == "antigravity-api":
        call_fn = api_call or _antigravity_api_call
        payload: dict[str, Any] = {
            "title": f"[{lane}] {demand_id}",
            "model": antigravity_model,
            "tags": ["workbench-loop", lane, demand_id],
            "prompt": [{"text": prompt_text}],
        }
        project_id = (os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
        if project_id:
            payload["projectId"] = project_id
        created = call_fn("CreateConversation", payload)
        conv = created.get("conversation") or {}
        conv_id = str(conv.get("id") or "")
        if not conv_id:
            return 1, "", f"CreateConversation returned no conversation id: {created}"
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            status = call_fn("GetConversation", {"conversationId": conv_id})
            state = ((status.get("conversation") or {}).get("state") or {})
            run_state = state.get("runState")
            if run_state == "RUN_STATE_IDLE":
                return 0, json.dumps(status, ensure_ascii=False), ""
            if run_state == "RUN_STATE_CANCELLING":
                return 1, json.dumps(status, ensure_ascii=False), "Conversation cancelled"
            sleep_fn(10.0)
        return 124, "", f"Conversation {conv_id} timed out after {timeout_seconds}s"

    raise WorkerLoopError(f"Unsupported backend: {backend}")


class _HeartbeatThread:
    def __init__(
        self,
        *,
        root: Path,
        demand_id: str,
        account_key: str,
        lease_id: str,
        interval_seconds: int,
        adapter: str | None,
        board: str | None,
        assignee: str | None,
        slot_ttl: int,
    ) -> None:
        self.root = root
        self.demand_id = demand_id
        self.account_key = account_key
        self.lease_id = lease_id
        self.interval_seconds = max(1, int(interval_seconds))
        self.adapter = adapter
        self.board = board
        self.assignee = assignee
        self.slot_ttl = slot_ttl
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.py = _default_python(root)
        self.failure_count = 0
        self.last_returncode = None
        self.last_error = None

    def _run(self) -> None:
        while not self.stop_event.wait(self.interval_seconds):
            try:
                heartbeat_slot(
                    self.root,
                    account_key=self.account_key,
                    lease_id=self.lease_id,
                    ttl_seconds=self.slot_ttl,
                )
            except Exception as exc:
                self.failure_count += 1
                self.last_error = str(exc)
            cmd = [self.py, str(_bin_tool(self.root, "demand.py")), "--root", str(self.root)]
            if self.adapter:
                cmd.extend(["--adapter", self.adapter])
            if self.board:
                cmd.extend(["--board", self.board])
            cmd.extend(["heartbeat", self.demand_id])
            if self.assignee:
                cmd.extend(["--assignee", self.assignee])
            try:
                result = subprocess.run(cmd, cwd=str(self.root), capture_output=True, text=True, check=False,
                                        timeout=max(1, self.interval_seconds))
                self.last_returncode = result.returncode
                if result.returncode != 0:
                    self.failure_count += 1
                    self.last_error = result.stderr or result.stdout or f'heartbeat exit={result.returncode}'
            except Exception as exc:
                self.failure_count += 1
                self.last_returncode = None
                self.last_error = str(exc)

    def __enter__(self) -> "_HeartbeatThread":
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)


def run_worker_loop(
    root: Path,
    *,
    lane: str,
    parity: str = "all",
    role: str | None = None,
    backend: str = "codex-cli",
    worker_cmd: str | None = None,
    adapter: str | None = None,
    board: str | None = None,
    assignee: str | None = None,
    account_key: str = "default",
    lanes_file: Path | None = None,
    avoid_flows: Path | None = None,
    overlay: Path | None = None,
    max_cards: int = 10,
    max_slots: int | None = None,
    card_timeout_seconds: int | None = None,
    heartbeat_interval_seconds: int | None = None,
    auto_persist: bool = False,
    dry_run: bool = False,
    persister: CardPersister | None = None,
    dispatch_fn: Callable[..., tuple[int, str, str]] = dispatch_worker_backend,
) -> dict[str, Any]:
    root = root.resolve()
    _load_dotenv(root / ".env")
    cfg = load_lanes_config(root, lanes_file)
    defaults = cfg.get("defaults") or {}
    eff_max_slots = max_slots if max_slots is not None else int(defaults.get("max_account_slots", 8))
    eff_timeout = card_timeout_seconds if card_timeout_seconds is not None else int(defaults.get("card_timeout_seconds", 1800))
    autopilot = load_autopilot_config(root)
    eff_timeout = min(eff_timeout, int(autopilot["per_card_limits"]["timeout_seconds"]))
    eff_hb = heartbeat_interval_seconds if heartbeat_interval_seconds is not None else int(defaults.get("heartbeat_interval_seconds", 300))
    eff_ttl = int(defaults.get("slot_ttl_seconds", 3600))
    eff_fail_limit = int(defaults.get("consecutive_failure_limit", 3))
    eff_cooldown = int(defaults.get("quota_cooldown_seconds", 1800))
    py = _default_python(root)
    eff_assignee = assignee or (os.environ.get("DEMAND_ASSIGNEE") or "").strip() or None

    def _run_demand_cli(*args: str) -> subprocess.CompletedProcess[str]:
        cmd = [py, str(_bin_tool(root, "demand.py")), "--root", str(root)]
        if adapter:
            cmd.extend(["--adapter", adapter])
        if board:
            cmd.extend(["--board", board])
        cmd.extend(args)
        return subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, check=False)

    processed: list[dict[str, Any]] = []
    red_handled = 0
    yellow_escalated = 0
    seen_yellow: set[str] = set()
    qpath = root / "workspace" / "runs" / "_loop-state" / "lead-escalation-queue.jsonl"
    if qpath.is_file():
        for line in qpath.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                if isinstance(entry, dict) and entry.get("demand_id"):
                    seen_yellow.add(str(entry["demand_id"]))
            except ValueError:
                pass
    halted_reason: str | None = None
    scope = f"{lane}:{account_key}"
    l0_baseline: dict[str, str] | None = None
    if all((root / rel).is_file() for rel in L0_PROTECTED_RELPATHS):
        try:
            l0_baseline = capture_l0_digests(root)
        except MetaGateViolation as exc:
            trigger_emergency_stop(root, str(exc))
            halted_reason = str(exc)

    def _record_breakers(
        *,
        ok: bool,
        first_pass: bool = False,
        quota_exhausted: bool = False,
        reason: str = "",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        acct_st = record_outcome(
            root,
            account_key=account_key,
            ok=ok,
            quota_exhausted=quota_exhausted,
            reason=reason,
            failure_threshold=eff_fail_limit,
            cooldown_seconds=eff_cooldown,
            max_slots=eff_max_slots,
        )
        scoped_st = record_scoped_outcome(
            root,
            scope,
            ok=ok,
            first_pass=first_pass,
            quota_exhausted=quota_exhausted,
            reason=reason,
        )
        return acct_st, scoped_st

    def _check_l0_or_stop() -> str | None:
        if l0_baseline is None:
            return None
        try:
            verify_l0_integrity(root, l0_baseline)
            return None
        except MetaGateViolation as exc:
            trigger_emergency_stop(root, str(exc))
            return str(exc)

    while halted_reason is None and len(processed) < max_cards:
        l0_err = _check_l0_or_stop()
        if l0_err:
            halted_reason = l0_err
            break
        try:
            check_dispatch_allowed(root, scope)
            assert_can_dispatch(root, account_key=account_key, max_slots=eff_max_slots)
        except (ConcurrencyGuardError, EmergencyStopError, ScopedBreakerOpenError) as exc:
            halted_reason = str(exc)
            break

        plan = plan_lane_batch(
            root,
            lane=lane,
            limit=1,
            parity=parity,
            role=role,
            adapter_name=adapter,
            board_path=board,
            lanes_file=lanes_file,
            avoid_flows_path=avoid_flows,
            overlay_path=overlay,
        )

        for y_item in plan["yellow_lead"]:
            did_y = y_item["demand_id"]
            if did_y in seen_yellow:
                continue
            seen_yellow.add(did_y)
            _append_yellow_escalation(
                root,
                {
                    "lane": lane,
                    "demand_id": did_y,
                    "reason_code": y_item["reason_code"],
                    "reason": y_item["reason"],
                },
            )
            yellow_escalated += 1

        if not dry_run:
            for r_item in plan["red_console"]:
                did = r_item["demand_id"]
                c_res = _run_demand_cli("claim", did, *(["--assignee", eff_assignee] if eff_assignee else []))
                if c_res.returncode != 0:
                    continue
                rdir = root / "workspace" / "runs" / did
                (rdir / "console_action_needed.json").write_text(
                    json.dumps(r_item["console_action_needed"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                close_res = _run_demand_cli(
                    "close",
                    did,
                    "--status",
                    "blocked",
                    "--reason-code",
                    r_item["reason_code"],
                    "--blocker-category",
                    r_item["reason_code"],
                    "--summary",
                    r_item["reason"],
                    *(["--assignee", eff_assignee] if eff_assignee else []),
                )
                if close_res.returncode == 0:
                    red_handled += 1

        if not plan["green_auto"]:
            halted_reason = "no_remaining_green_cards"
            break

        target = plan["green_auto"][0]
        did = target["demand_id"]
        item = target["demand"]
        prompt_text = render_locked_prompt(root, target["prompt_template"], item, avoid_flows=avoid_flows)

        if dry_run:
            processed.append({"demand_id": did, "status": "dry_run_planned", "prompt_template": target["prompt_template"]})
            break

        try:
            acq = acquire_slot(
                root,
                account_key=account_key,
                owner_id=f"worker_loop:{lane}:{os.getpid()}",
                demand_id=did,
                max_slots=eff_max_slots,
                ttl_seconds=eff_ttl,
            )
        except ConcurrencyGuardError as exc:
            halted_reason = str(exc)
            break

        lease_id = acq["lease"]["lease_id"]
        claimed_ok = False
        run_dir = root / "workspace/runs" / did
        claim_meta = {}
        hb_thread: _HeartbeatThread | None = None
        review_rounds_seen: int | None = None

        def _hb_fields() -> dict[str, Any]:
            if hb_thread is None:
                return {}
            fields: dict[str, Any] = {"heartbeat_failures": int(getattr(hb_thread, "failure_count", 0) or 0)}
            last_err = getattr(hb_thread, "last_error", None)
            if last_err:
                fields["heartbeat_last_error"] = str(last_err)
            return fields

        try:
            claim_started_at = datetime.now(timezone.utc).isoformat()
            c_res = _run_demand_cli("claim", did, *(["--assignee", eff_assignee] if eff_assignee else []))
            if c_res.returncode != 0:
                acct_st, scoped_st = _record_breakers(ok=False, reason=f"claim_failed:{did}")
                processed.append({"demand_id": did, "status": "claim_failed", "error": c_res.stderr or c_res.stdout})
                if acct_st["breaker_open"] or scoped_st.get("open"):
                    halted_reason = (
                        f"Circuit breaker tripped (scoped) for {scope}"
                        if scoped_st.get("open")
                        else f"Circuit breaker tripped after {acct_st['breaker']['consecutive_failures']} consecutive failures"
                    )
                    break
                continue
            claimed_ok = True
            claim_payload: dict[str, Any] = {}
            if c_res.stdout.strip():
                try:
                    parsed_claim = json.loads(c_res.stdout)
                    if isinstance(parsed_claim, dict):
                        claim_payload = parsed_claim
                except ValueError:
                    claim_payload = {}
            claim_item = claim_payload.get("demand") or {}
            if (run_dir / "demand.json").is_file():
                claim_item = {**json.loads((run_dir / "demand.json").read_text()), **claim_item}
            claim_meta = {"claimed_at": claim_item.get("claimed_at") or claim_started_at,
                          "assignee": claim_item.get("assignee") or eff_assignee,
                          "run_dir": claim_payload.get("run_dir") or str(run_dir)}

            l0_err = _check_l0_or_stop()
            if l0_err:
                _run_demand_cli("release", did, *(["--assignee", eff_assignee] if eff_assignee else []))
                halted_reason = l0_err
                break

            hb_thread = _HeartbeatThread(
                root=root,
                demand_id=did,
                account_key=account_key,
                lease_id=lease_id,
                interval_seconds=eff_hb,
                adapter=adapter,
                board=board,
                assignee=eff_assignee,
                slot_ttl=eff_ttl,
            )
            with hb_thread:
                rc, stdout, stderr = dispatch_fn(
                    root,
                    backend=backend,
                    demand_id=did,
                    lane=lane,
                    prompt_text=prompt_text,
                    timeout_seconds=eff_timeout,
                    worker_cmd=worker_cmd,
                )

                combined = f"{stdout}\n{stderr}"
                if has_pending_reconcile(run_dir):
                    raise PersistReconcileRequiredError(f"{did} has pending remote effects; retain claim")
                if _is_quota_429(combined):
                    _run_demand_cli("release", did, *(["--assignee", eff_assignee] if eff_assignee else []))
                    status_after, _ = _record_breakers(
                        ok=False,
                        quota_exhausted=True,
                        reason="HTTP 429 RESOURCE_EXHAUSTED",
                    )
                    processed.append({"demand_id": did, "status": "quota_cooldown_429", **_hb_fields()})
                    halted_reason = f"Quota cooldown tripped until {status_after['breaker'].get('cooldown_until')}"
                    break

                v_path = run_dir / "review-verdict.json"
                if v_path.is_file():
                    try:
                        review_rounds_seen = int(json.loads(v_path.read_text(encoding="utf-8")).get("round") or 1)
                    except (OSError, ValueError, TypeError):
                        review_rounds_seen = None

                if rc == 0 and auto_persist and _find_card_outcome(root, did, claimed_at=claim_meta["claimed_at"]) is None:
                    l0_err = _check_l0_or_stop()
                    if l0_err:
                        raise MetaGateViolation(l0_err)
                    # Optionally bridge Author/Review output directly through deterministic persist_card.py
                    run_dir = root / "workspace" / "runs" / did
                    ares_path = run_dir / "author-result.json"
                    active_persister = persister or CardPersister(root, assignee=eff_assignee, adapter=adapter, board=board)
                    if ares_path.is_file():
                        ares = json.loads(ares_path.read_text(encoding="utf-8"))
                        astatus = ares.get("status")
                        if astatus in ("blocked_evidence", "blocked_console"):
                            bcode = ares.get("recommended_reason_code") or (
                                "blocked:evidence-gap" if astatus == "blocked_evidence" else "blocked:console-action"
                            )
                            active_persister.close_nonbuild_card(
                                did,
                                status="blocked",
                                summary=str(ares.get("summary") or bcode),
                                reason_code=bcode,
                                blocker_category=bcode,
                                host_profile=backend,
                            )
                        elif v_path.is_file():
                            verdict_doc = json.loads(v_path.read_text(encoding="utf-8"))
                            if verdict_doc.get("verdict") == "PASS":
                                review_rounds_seen = int(verdict_doc.get("round") or 1)
                                if review_rounds_seen > autopilot["per_card_limits"]["max_rounds"]:
                                    raise PersistCardError(f"{did} exceeds per-card review round limit")
                                active_persister.ensure_auth()
                                active_persister.persist_buildable_card(
                                    did,
                                    str(verdict_doc.get("summary") or ares.get("summary") or "Verified unit process."),
                                    review_rounds=review_rounds_seen,
                                    first_pass="true" if review_rounds_seen == 1 else "false",
                                    host_profile=backend,
                                )

                outcome_path = _find_card_outcome(root, did, claimed_at=claim_meta["claimed_at"])
                valid_outcome, out_msg = (
                    _validate_outcome_file(outcome_path, did, claimed_at=claim_meta["claimed_at"]) if outcome_path is not None else (False, "Missing OUTCOME.json")
                )
            if has_pending_reconcile(run_dir):
                raise PersistReconcileRequiredError(f"{did} has pending remote effects; retain claim")
            if rc == 0 and valid_outcome:
                _, scoped_st = _record_breakers(
                    ok=True,
                    first_pass=(review_rounds_seen == 1 if review_rounds_seen is not None else True),
                )
                processed.append({"demand_id": did, "status": "completed", "outcome_path": str(outcome_path), **_hb_fields()})
                if scoped_st.get("open"):
                    halted_reason = f"Scoped breaker tripped for {scope}"
                    break
            else:
                if claimed_ok:
                    _run_demand_cli("release", did, *(["--assignee", eff_assignee] if eff_assignee else []))
                reason = f"worker_rc={rc}: {out_msg}"
                st, scoped_st = _record_breakers(ok=False, reason=reason)
                processed.append({"demand_id": did, "status": "failed_released", "error": reason, **_hb_fields()})
                if st["breaker_open"] or scoped_st.get("open"):
                    halted_reason = (
                        f"Circuit breaker tripped (scoped) for {scope}"
                        if scoped_st.get("open")
                        else f"Circuit breaker tripped after {st['breaker']['consecutive_failures']} consecutive failures"
                    )
                    break
        except Exception as exc:
            if isinstance(exc, MetaGateViolation):
                trigger_emergency_stop(root, str(exc))
            pending = isinstance(exc, PersistReconcileRequiredError) or has_pending_reconcile(run_dir)
            if claimed_ok and not pending:
                _run_demand_cli("release", did, *(["--assignee", eff_assignee] if eff_assignee else []))
            st, scoped_st = _record_breakers(ok=False, reason=str(exc)[:200])
            processed.append({
                "demand_id": did,
                "status": "pending_reconcile" if pending else "persist_failed_released",
                "error": str(exc),
                **_hb_fields(),
            })
            if isinstance(exc, MetaGateViolation):
                halted_reason = str(exc)
                break
            if st["breaker_open"] or scoped_st.get("open"):
                halted_reason = (
                    f"Circuit breaker tripped (scoped): {exc}"
                    if scoped_st.get("open")
                    else f"Circuit breaker tripped: {exc}"
                )
                break
        finally:
            release_slot(root, account_key=account_key, lease_id=lease_id, max_slots=eff_max_slots)

    return {
        "schema": SCHEMA,
        "lane": lane,
        "parity": parity,
        "backend": backend,
        "processed_count": len(processed),
        "red_handled": red_handled,
        "yellow_escalated": yellow_escalated,
        "halted_reason": halted_reason,
        "processed": processed,
    }


def run_golden_calibration(
    root: Path,
    *,
    calibration_dir: Path,
    lane: str,
    lanes_file: Path | None = None,
    skip_doctor: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    cfg = load_lanes_config(root, lanes_file)
    if lane not in cfg["lanes"]:
        raise ValueError(f"Unknown lane '{lane}'")
    required_count = int((cfg.get("calibration") or {}).get("required_card_count", 5))
    if not calibration_dir.is_dir():
        raise FileNotFoundError(f"Calibration directory not found: {calibration_dir}")

    doctor_ok = True
    doctor_payload: dict[str, Any] = {"skipped": True}
    if not skip_doctor:
        py = _default_python(root)
        proc = subprocess.run([py, str(_bin_tool(root, "setup_local.py")), "--doctor"], cwd=str(root), capture_output=True, text=True, check=False)
        doctor_payload = json.loads(proc.stdout) if (proc.stdout or "").strip().startswith("{") else {"ok": False, "stderr": proc.stderr}
        doctor_ok = bool(doctor_payload.get("ok") or (doctor_payload.get("doctor") or {}).get("ok"))

    card_dirs = [p for p in sorted(calibration_dir.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    results = []
    passed = 0
    for cdir in card_dirs:
        ref_candidates = [
            cand
            for cand in (
                cdir / "reference-documents.json",
                root / "workspace" / "sources" / cdir.name / "reference-documents.json",
            )
            if cand.is_file()
        ]
        overlay_cand = cdir / "flow_registry_overlay.jsonl"
        rep = check_package_closure(
            cdir,
            reference_documents_paths=ref_candidates or None,
            overlay_path=overlay_cand if overlay_cand.is_file() else None,
        )
        ok = bool(rep.get("ok"))
        if ok:
            passed += 1
        results.append({"card": cdir.name, "ok": ok, "issue_count": len(rep.get("issues") or []), "issues": rep.get("issues") or []})

    calibration_passed = doctor_ok and len(card_dirs) >= required_count and passed == len(card_dirs)
    return {
        "schema": CALIBRATION_SCHEMA,
        "lane": lane,
        "doctor_ok": doctor_ok,
        "doctor": doctor_payload,
        "required_cards": required_count,
        "checked_cards": len(card_dirs),
        "passed_cards": passed,
        "calibration_passed": calibration_passed,
        "cards": results,
    }


def scan_console_handoffs(root: Path, *, console_root: Path | None = None) -> dict[str, Any]:
    root = root.resolve()
    runs_dir = root / "workspace" / "runs"
    handoffs: list[dict[str, Any]] = []
    if runs_dir.is_dir():
        for ch_dir in sorted(runs_dir.glob("*/console_handoff")):
            if not ch_dir.is_dir():
                continue
            run_name = ch_dir.parent.name
            manifest_path = ch_dir / "HANDOFF_MANIFEST.json"
            prompt_path = ch_dir / "CONSOLE_HANDOFF_PROMPT.md"
            marker_path = ch_dir / ".phase1-dispatched"
            if not manifest_path.is_file() and not prompt_path.is_file():
                continue
            status = "dispatched" if marker_path.is_file() else "pending_phase1_precheck"
            sql_files = sorted(str(p.relative_to(ch_dir)) for p in ch_dir.rglob("*.sql"))
            decision_csvs = sorted(str(p.relative_to(ch_dir)) for p in ch_dir.rglob("*decisions*.csv"))
            target_console = str(console_root.resolve()) if console_root else None
            handoffs.append(
                {
                    "run_id": run_name,
                    "handoff_dir": str(ch_dir),
                    "status": status,
                    "has_manifest_json": manifest_path.is_file(),
                    "has_prompt_md": prompt_path.is_file(),
                    "sql_count": len(sql_files),
                    "decision_csvs": decision_csvs,
                    "console_root": target_console,
                    "requires_human_approval_before_phase2": True,
                }
            )
    return {
        "schema": HANDOFF_SCAN_SCHEMA,
        "total": len(handoffs),
        "pending_count": sum(1 for h in handoffs if h["status"] == "pending_phase1_precheck"),
        "handoffs": handoffs,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run unattended single-card loop in a swimlane")
    p_run.add_argument("--lane", required=True)
    p_run.add_argument("--parity", choices=("all", "odd", "even"), default="all")
    p_run.add_argument("--role", choices=("operator", "lead"))
    p_run.add_argument("--backend", choices=("codex-cli", "antigravity-api", "command"), default="codex-cli")
    p_run.add_argument("--worker-cmd", help="Shell command template when --backend command")
    p_run.add_argument("--adapter", choices=("file", "feishu", "github", "console"))
    p_run.add_argument("--board")
    p_run.add_argument("--assignee")
    p_run.add_argument("--account-key", default="default")
    p_run.add_argument("--lanes-file", type=Path)
    p_run.add_argument("--avoid-flows", type=Path)
    p_run.add_argument("--overlay", type=Path)
    p_run.add_argument("--max-cards", type=int, default=10)
    p_run.add_argument("--max-slots", type=int)
    p_run.add_argument("--card-timeout-seconds", type=int)
    p_run.add_argument("--heartbeat-interval-seconds", type=int)
    p_run.add_argument("--auto-persist", action="store_true")
    p_run.add_argument("--dry-run", action="store_true")

    p_cal = sub.add_parser("calibrate", help="Run 5-card Golden Calibration check before live production")
    p_cal.add_argument("--lane", required=True)
    p_cal.add_argument("--calibration-dir", type=Path, required=True)
    p_cal.add_argument("--lanes-file", type=Path)
    p_cal.add_argument("--skip-doctor", action="store_true")

    p_scan = sub.add_parser("scan-handoffs", help="List Console handoff packages awaiting Phase 1 read-only precheck")
    p_scan.add_argument("--console-root", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            res = run_worker_loop(
                args.root,
                lane=args.lane,
                parity=args.parity,
                role=args.role,
                backend=args.backend,
                worker_cmd=args.worker_cmd,
                adapter=args.adapter,
                board=args.board,
                assignee=args.assignee,
                account_key=args.account_key,
                lanes_file=args.lanes_file,
                avoid_flows=args.avoid_flows,
                overlay=args.overlay,
                max_cards=args.max_cards,
                max_slots=args.max_slots,
                card_timeout_seconds=args.card_timeout_seconds,
                heartbeat_interval_seconds=args.heartbeat_interval_seconds,
                auto_persist=args.auto_persist,
                dry_run=args.dry_run,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if args.command == "calibrate":
            res = run_golden_calibration(
                args.root,
                calibration_dir=args.calibration_dir,
                lane=args.lane,
                lanes_file=args.lanes_file,
                skip_doctor=args.skip_doctor,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res["calibration_passed"] else 1
        if args.command == "scan-handoffs":
            res = scan_console_handoffs(args.root, console_root=args.console_root)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        raise ValueError(f"Unsupported command: {args.command}")
    except (WorkerLoopError, ConcurrencyGuardError, FileNotFoundError, ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
