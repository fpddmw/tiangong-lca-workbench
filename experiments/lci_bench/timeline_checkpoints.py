"""Live token/time trajectory logging, periodic + commit APFS CoW checkpoints, and scaling curve evaluation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from typing import Any, Sequence

from .evaluator_core import production_efficiency
from .host_routing import HostEndpointSpec, parse_host_telemetry
from .schemas import atomic_write_json

DEFAULT_TIME_GRID_SECONDS: tuple[float, ...] = (300.0, 600.0, 900.0, 1800.0, 2700.0, 3600.0, 5400.0, 7200.0)
DEFAULT_TOKEN_GRID: tuple[int, ...] = (1_000_000, 2_500_000, 5_000_000, 10_000_000, 20_000_000, 40_000_000)


def _slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", text).strip("_")[:32] or "tick"


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cow_copy_db_tree_excluding_sqlite(src_db: Path, dst_db: Path) -> None:
    if dst_db.exists():
        shutil.rmtree(dst_db)
    dst_db.mkdir(parents=True, exist_ok=True)
    for child in sorted(src_db.iterdir()):
        if child.name.startswith("lci_store.sqlite") or child.name == ".commit.lock":
            continue
        target = dst_db / child.name
        if child.is_dir():
            try:
                res = subprocess.run(["cp", "-cR", str(child), str(target)], capture_output=True, text=True, check=False)
                if res.returncode == 0 and target.exists():
                    continue
            except OSError:
                pass
            shutil.copytree(child, target)
        elif child.is_file():
            shutil.copy2(child, target)


def _snapshot_sqlite_online(src_sqlite: Path, dst_sqlite: Path) -> None:
    if not src_sqlite.is_file():
        return
    src_conn = sqlite3.connect(f"file:{src_sqlite}?mode=ro", uri=True, timeout=10.0)
    dst_conn = sqlite3.connect(str(dst_sqlite), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _inspect_workspace_state(workspace_dir: Path) -> dict[str, Any]:
    """Read current committed/staged/manifest state signature cleanly without mutating workspace."""
    db_dir = workspace_dir / "db"
    sqlite_path = db_dir / "lci_store.sqlite"
    db_rows_digest = ""
    entity_count = 0
    if sqlite_path.is_file():
        conn = sqlite3.connect(f"{sqlite_path.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
        try:
            rows = conn.execute("SELECT key, payload_sha256 FROM entities ORDER BY key").fetchall()
        finally:
            conn.close()
        entity_count = len(rows)
        db_rows_digest = hashlib.sha256("\n".join(f"{key}:{digest}" for key, digest in rows).encode()).hexdigest()
    native_digest = hashlib.sha256()
    for path in sorted(db_dir.glob("*/*.json")):
        native_digest.update(path.relative_to(db_dir).as_posix().encode())
        native_digest.update(hashlib.sha256(path.read_bytes()).digest())
    db_signature = hashlib.sha256(f"{db_rows_digest}:{native_digest.hexdigest()}".encode()).hexdigest()

    receipts_dir = workspace_dir / "receipts"
    commit_receipts = sorted(receipts_dir.glob("commit-*.json")) if receipts_dir.is_dir() else []

    staged_files: list[Path] = []
    staging_root = workspace_dir / "staging"
    if staging_root.is_dir():
        staged_files.extend(p for p in staging_root.rglob("*.json") if p.is_file())
    cards_dir = workspace_dir / ".workbench" / "cards"
    if cards_dir.is_dir():
        for cstaging in cards_dir.glob("*/staging"):
            if cstaging.is_dir():
                staged_files.extend(p for p in cstaging.rglob("*.json") if p.is_file())

    manifest_sha = _file_sha256(workspace_dir / "submission_manifest.json")
    diag_sha = _file_sha256(workspace_dir / "diagnosis_report.json")
    sig_blob = "|".join(
        [
            db_signature,
            str(len(commit_receipts)),
            manifest_sha,
            diag_sha,
        ]
    )
    return {
        "db_state_signature": hashlib.sha256(sig_blob.encode("utf-8")).hexdigest(),
        "persisted_db_signature": db_signature,
        "db_entity_count": entity_count,
        "commit_receipts_count": len(commit_receipts),
        "staged_files_count": len(staged_files),
        "staged_paths": sorted(staged_files),
    }


class StageTimelineRecorder:
    """Thread-safe recorder capturing live token/time telemetry and periodic + commit CoW snapshots."""

    def __init__(
        self,
        *,
        workspace_dir: Path,
        control_dir: Path,
        checkpoint_interval_seconds: float = 300.0,
        default_endpoint: HostEndpointSpec | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir).resolve()
        self.control_dir = Path(control_dir).resolve()
        self.checkpoint_interval_seconds = max(0.05, float(checkpoint_interval_seconds))
        self.default_endpoint = default_endpoint

        self.checkpoints_dir = self.control_dir / "checkpoints"
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        self.timeline_path = self.control_dir / "timeline.jsonl"
        self.timeline_summary_path = self.control_dir / "timeline_summary.json"
        self.timeline_path.write_text("", encoding="utf-8")

        self.start_monotonic = time.monotonic()
        self.start_epoch = time.time()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._bg_thread: threading.Thread | None = None

        self._sessions: dict[str, dict[str, Any]] = {}
        self._seq = 0
        self._last_snapshot_id = ""
        self._last_snapshot_sig = ""
        self._last_commit_count = 0
        self._last_periodic_monotonic = self.start_monotonic
        self._points: list[dict[str, Any]] = []
        self._checkpoints_meta: list[dict[str, Any]] = []

    def __enter__(self) -> "StageTimelineRecorder":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def start(self) -> None:
        self.record_point(trigger="initial", force_snapshot=True)
        poll_sec = min(2.0, max(0.05, self.checkpoint_interval_seconds / 2.0))

        def _loop() -> None:
            while not self._stop_event.wait(timeout=poll_sec):
                try:
                    self._poll_once()
                except Exception as exc:
                    self._background_error = exc
                    return

        self._background_error = None
        self._bg_thread = threading.Thread(target=_loop, name="lci-timeline-recorder", daemon=True)
        self._bg_thread.start()

    def close(self) -> dict[str, Any]:
        self._stop_event.set()
        if self._bg_thread is not None and self._bg_thread.is_alive():
            self._bg_thread.join()
        if getattr(self, "_background_error", None) is not None:
            raise RuntimeError("Timeline checkpoint failed") from self._background_error
        self.record_point(trigger="final", force_snapshot=False)
        with self._lock:
            final_pt = self._points[-1] if self._points else {}
            summary = {
                "schema": "lci-bench.timeline-summary.v1",
                "checkpoint_interval_seconds": self.checkpoint_interval_seconds,
                "points_count": len(self._points),
                "checkpoints_materialized": len(self._checkpoints_meta),
                "checkpoints": list(self._checkpoints_meta),
                "final_wall_seconds": final_pt.get("elapsed_wall_seconds", 0.0),
                "final_cumulative_agent_seconds": final_pt.get("cumulative_agent_seconds", 0.0),
                "final_tokens": final_pt.get("total_tokens", 0),
                "timeline_path": str(self.timeline_path),
            }
            atomic_write_json(self.timeline_summary_path, summary)
            return summary

    def mark_session_start(
        self,
        *,
        session_id: str,
        role: str,
        stdout_path: Path,
        stderr_path: Path,
        export_file: Path | None,
        endpoint: HostEndpointSpec | None,
    ) -> None:
        with self._lock:
            self._sessions[session_id] = {
                "session_id": session_id,
                "role": role,
                "stdout_path": stdout_path,
                "stderr_path": stderr_path,
                "export_file": export_file,
                "endpoint": endpoint,
                "started_at": time.monotonic(),
                "ended_wall_seconds": None,
                "final_telemetry": None,
            }

    def mark_session_end(
        self,
        *,
        session_id: str,
        wall_seconds: float,
        final_telemetry: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            s = self._sessions.get(session_id)
            if s is not None:
                s["ended_wall_seconds"] = float(wall_seconds)
                if final_telemetry is not None:
                    s["final_telemetry"] = dict(final_telemetry)

    def _compute_live_telemetry_locked(self, now_mono: float) -> dict[str, Any]:
        total_tokens = 0
        input_tokens = 0
        output_tokens = 0
        reasoning_tokens = 0
        cached_tokens = 0
        actual_billed = 0.0
        api_equiv = 0.0
        agent_sec = 0.0
        active_sessions = 0

        for s in self._sessions.values():
            if s["ended_wall_seconds"] is not None:
                agent_sec += float(s["ended_wall_seconds"])
            else:
                active_sessions += 1
                agent_sec += max(0.0, now_mono - float(s["started_at"]))

            if s["final_telemetry"] is not None:
                tel = s["final_telemetry"]
                total_tokens += int(tel.get("tokens", tel.get("total_tokens", 0)) or 0)
                input_tokens += int(tel.get("input_tokens") or 0)
                output_tokens += int(tel.get("output_tokens") or 0)
                reasoning_tokens += int(tel.get("reasoning_tokens") or 0)
                cached_tokens += int(tel.get("cached_tokens") or 0)
                actual_billed += float(tel.get("actual_billed_usd") or 0.0)
                api_equiv += float(tel.get("api_equivalent_usd") or 0.0)
            else:
                out_p = Path(s["stdout_path"])
                err_p = Path(s["stderr_path"])
                exp_p = Path(s["export_file"]) if s.get("export_file") else None
                out_txt = out_p.read_text(encoding="utf-8", errors="ignore") if out_p.is_file() else ""
                err_txt = err_p.read_text(encoding="utf-8", errors="ignore") if err_p.is_file() else ""
                tel = parse_host_telemetry(
                    stdout_text=out_txt,
                    stderr_text=err_txt,
                    export_file=exp_p,
                    endpoint=s.get("endpoint") or self.default_endpoint,
                )
                total_tokens += int(tel["total_tokens"])
                input_tokens += int(tel["input_tokens"])
                output_tokens += int(tel["output_tokens"])
                reasoning_tokens += int(tel["reasoning_tokens"])
                cached_tokens += int(tel["cached_tokens"])
                actual_billed += float(tel["actual_billed_usd"])
                api_equiv += float(tel["api_equivalent_usd"])

        return {
            "total_tokens": total_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "reasoning_tokens": reasoning_tokens,
            "cached_tokens": cached_tokens,
            "actual_billed_usd": round(actual_billed, 6),
            "api_equivalent_usd": round(api_equiv, 6),
            "cumulative_agent_seconds": round(agent_sec, 4),
            "active_sessions": active_sessions,
            "sessions_seen": len(self._sessions),
        }

    def _materialize_checkpoint_locked(
        self,
        *,
        snapshot_id: str,
        trigger: str,
        elapsed_wall: float,
        tel: dict[str, Any],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        ckpt_dir = self.checkpoints_dir / snapshot_id
        ckpt_db = ckpt_dir / "db"
        if trigger == "initial" and (self.control_dir / "db_before_snapshot").is_dir():
            _cow_copy_db_tree_excluding_sqlite(self.control_dir / "db_before_snapshot", ckpt_db)
            src_sql = self.control_dir / "db_before_snapshot" / "lci_store.sqlite"
            if src_sql.is_file():
                _snapshot_sqlite_online(src_sql, ckpt_db / "lci_store.sqlite")
        else:
            src_db = self.workspace_dir / "db"
            _cow_copy_db_tree_excluding_sqlite(src_db, ckpt_db)
            _snapshot_sqlite_online(src_db / "lci_store.sqlite", ckpt_db / "lci_store.sqlite")

        for fname in ("submission_manifest.json", "diagnosis_report.json"):
            src_f = self.workspace_dir / fname
            if src_f.is_file():
                shutil.copy2(src_f, ckpt_dir / fname)

        meta = {
            "snapshot_id": snapshot_id,
            "trigger": trigger,
            "elapsed_wall_seconds": round(elapsed_wall, 4),
            "cumulative_agent_seconds": tel["cumulative_agent_seconds"],
            "total_tokens": tel["total_tokens"],
            "api_equivalent_usd": tel["api_equivalent_usd"],
            "commit_receipts_count": state["commit_receipts_count"],
            "db_entity_count": state["db_entity_count"],
            "staged_files_count": state["staged_files_count"],
            "db_state_signature": state["db_state_signature"],
            "persisted_db_signature": state["persisted_db_signature"],
        }
        atomic_write_json(ckpt_dir / "checkpoint_meta.json", meta)
        self._checkpoints_meta.append(meta)
        return meta

    def _poll_once(self) -> None:
        self.record_point(trigger="poll")

    def _record_point_locked(
        self,
        *,
        now_mono: float,
        state: dict[str, Any],
        trigger: str,
        force_snapshot: bool,
    ) -> dict[str, Any]:
        elapsed_wall = max(0.0, now_mono - self.start_monotonic)
        tel = self._compute_live_telemetry_locked(now_mono)

        need_snapshot = force_snapshot or (state["db_state_signature"] != self._last_snapshot_sig) or not self._last_snapshot_id
        materialized = False
        if need_snapshot:
            snap_id = f"ckpt_{self._seq:04d}_{_slug(trigger)}_{int(round(elapsed_wall))}s"
            self._materialize_checkpoint_locked(
                snapshot_id=snap_id,
                trigger=trigger,
                elapsed_wall=elapsed_wall,
                tel=tel,
                state=state,
            )
            self._last_snapshot_id = snap_id
            self._last_snapshot_sig = state["db_state_signature"]
            self._last_commit_count = max(self._last_commit_count, state["commit_receipts_count"])
            materialized = True

        pt = {
            "seq": self._seq,
            "trigger": trigger,
            "timestamp_epoch": round(self.start_epoch + elapsed_wall, 4),
            "elapsed_wall_seconds": round(elapsed_wall, 4),
            "cumulative_agent_seconds": tel["cumulative_agent_seconds"],
            "total_tokens": tel["total_tokens"],
            "input_tokens": tel["input_tokens"],
            "output_tokens": tel["output_tokens"],
            "reasoning_tokens": tel["reasoning_tokens"],
            "cached_tokens": tel["cached_tokens"],
            "actual_billed_usd": tel["actual_billed_usd"],
            "api_equivalent_usd": tel["api_equivalent_usd"],
            "active_sessions": tel["active_sessions"],
            "sessions_seen": tel["sessions_seen"],
            "commit_receipts_count": state["commit_receipts_count"],
            "db_entity_count": state["db_entity_count"],
            "staged_files_count": state["staged_files_count"],
            "db_state_signature": state["db_state_signature"],
            "persisted_db_signature": state["persisted_db_signature"],
            "snapshot_id": self._last_snapshot_id,
            "snapshot_materialized": materialized,
        }
        self._seq += 1
        self._points.append(pt)
        with self.timeline_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(pt, ensure_ascii=False) + "\n")
            fh.flush()
        return pt

    def record_point(self, *, trigger: str, force_snapshot: bool = False) -> dict[str, Any]:
        from sandbox_store.cow_sandbox import cow_store_lock

        with self._lock, cow_store_lock(self.workspace_dir / "db", exclusive=False):
            now_mono = time.monotonic()
            state = _inspect_workspace_state(self.workspace_dir)
            if trigger == "poll":
                changed = state["db_state_signature"] != self._last_snapshot_sig
                due = now_mono - self._last_periodic_monotonic >= self.checkpoint_interval_seconds
                if not changed and not due:
                    return {}
                trigger = "state_changed" if changed else "periodic"
                if due:
                    self._last_periodic_monotonic = now_mono
            return self._record_point_locked(
                now_mono=now_mono, state=state, trigger=trigger, force_snapshot=force_snapshot
            )


def _step_sample(points: Sequence[dict[str, Any]], key: str, threshold: float) -> dict[str, Any] | None:
    if not points or threshold > points[-1][key]:
        return None
    eligible = [p for p in points if p[key] <= threshold]
    return eligible[-1] if eligible else None


def evaluate_stage_timeline(
    *,
    stage_dir: Path,
    time_grid_seconds: Sequence[float] = DEFAULT_TIME_GRID_SECONDS,
    token_grid: Sequence[int] = DEFAULT_TOKEN_GRID,
    judge_a: Any = None,
    judge_b: Any = None,
    judge_c: Any = None,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Evaluate deduplicated checkpoints along a stage's timeline to produce Q(t) and Q(Tokens) scaling curves."""
    from .experiment_runner import evaluate_stage_run, resolve_stage_layout

    stage_root, _ws, control_dir = resolve_stage_layout(stage_dir)
    timeline_path = control_dir / "timeline.jsonl"
    if not timeline_path.is_file():
        raise FileNotFoundError(f"Timeline ledger not found: {timeline_path}")

    points: list[dict[str, Any]] = []
    for line in timeline_path.read_text(encoding="utf-8").splitlines():
        ls = line.strip()
        if ls:
            points.append(json.loads(ls))

    if not points:
        raise ValueError("Empty timeline")
    run_manifest = json.loads((control_dir / "run_manifest.json").read_text())
    result_path = control_dir / "execution_result.json"
    terminal_status = json.loads(result_path.read_text())["terminal_status"] if result_path.is_file() else None
    complete = points[-1]["trigger"] == "final" and terminal_status is not None
    formal_endpoint = complete and terminal_status != "infra_failed"
    eval_cache: dict[str, dict[str, Any]] = {}
    unique_snaps = list(dict.fromkeys(str(p["snapshot_id"]) for p in points if p.get("snapshot_id")))
    for sid in unique_snaps:
        ckpt_dir = control_dir / "checkpoints" / sid
        meta_path = ckpt_dir / "checkpoint_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        has_side_artifacts = any(
            (ckpt_dir / f).is_file() for f in ("submission_manifest.json", "committed_manifest.json", "diagnosis_report.json")
        )
        # Skip expensive external Judge API calls on initial unchanged baseline state
        use_judges = judge_a is not None and judge_b is not None
        if meta["trigger"] == "initial" and not has_side_artifacts:
            use_judges = False
        eval_res = evaluate_stage_run(
            stage_dir=stage_root,
            judge_a=judge_a if use_judges else None,
            judge_b=judge_b if use_judges else None,
            judge_c=judge_c if use_judges else None,
            checkpoint_id=sid,
            output_dir=output_dir / "checkpoints" / sid if output_dir is not None else None,
        )
        qce = eval_res.get("qce_scores") or {}
        q_part = qce.get("Q") or {}
        c_part = qce.get("C") or {}
        eval_cache[sid] = {
            "snapshot_id": sid,
            "judged": bool(eval_res.get("judged")),
            "state_gate_ok": bool(eval_res.get("state_gate_ok")),
            "state_gate_issues_count": len(eval_res.get("state_gate_issues") or []),
            "delta_created_count": eval_res.get("delta_created_count", 0),
            "delta_modified_count": eval_res.get("delta_modified_count", 0),
            "processes_created_count": eval_res.get("processes_created_count", 0),
            "scientific_valid_rate_buildable": q_part.get("scientific_valid_rate_buildable"),
            "mean_quality_score_delivered": q_part.get("mean_quality_score_delivered"),
            "svc_buildable_interval": c_part.get("svc_buildable_interval"),
            "valid_built": c_part.get("n_valid_built"),
            "total_valid_lci_assets": (qce.get("E") or {}).get("total_valid_lci_assets"),
        }

    trajectory: list[dict[str, Any]] = []
    for p in points:
        sid = str(p.get("snapshot_id") or "")
        ev = eval_cache[sid]
        effort = {"total_tokens": p["total_tokens"], "wall_time_seconds": p["elapsed_wall_seconds"],
                  "cost_usd": p["api_equivalent_usd"], "actual_billed_usd": p["actual_billed_usd"],
                  "api_equivalent_usd": p["api_equivalent_usd"]}
        efficiency = production_efficiency(effort, ev["valid_built"], ev["total_valid_lci_assets"])
        trajectory.append({**p, "evaluation": {**ev, **efficiency}})


    curve_by_wall_time: list[dict[str, Any]] = []
    for t_sec in sorted({float(x) for x in time_grid_seconds}):
        pt = _step_sample(trajectory, "elapsed_wall_seconds", t_sec)
        curve_by_wall_time.append(
            {
                "budget_wall_seconds": t_sec,
                "reached": pt is not None,
                **({"sample": pt} if pt is not None else {}),
            }
        )
    if formal_endpoint:
        curve_by_wall_time.append({"budget_wall_seconds": "final", "reached": True, "sample": trajectory[-1]})

    curve_by_tokens: list[dict[str, Any]] = []
    for tok in sorted({int(x) for x in token_grid}):
        pt = _step_sample(trajectory, "total_tokens", float(tok))
        curve_by_tokens.append(
            {
                "budget_tokens": tok,
                "reached": pt is not None,
                **({"sample": pt} if pt is not None else {}),
            }
        )
    if formal_endpoint:
        curve_by_tokens.append({"budget_tokens": "final", "reached": True, "sample": trajectory[-1]})

    report = {
        "schema": "lci-bench.timeline-curves.v2",
        "timeline_complete": complete,
        "episode_id": run_manifest["episode_id"],
        "stage_id": run_manifest["stage_id"],
        "terminal_status": terminal_status,
        "formal_endpoint_available": formal_endpoint,
        "unique_checkpoints_evaluated": len(eval_cache),
        "trajectory_points": trajectory,
        "curve_by_wall_time": curve_by_wall_time,
        "curve_by_tokens": curve_by_tokens,
    }
    eval_dir = output_dir or control_dir / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(eval_dir / "timeline_curves.json", report)
    return report


__all__ = [
    "DEFAULT_TIME_GRID_SECONDS",
    "DEFAULT_TOKEN_GRID",
    "StageTimelineRecorder",
    "evaluate_stage_timeline",
]
