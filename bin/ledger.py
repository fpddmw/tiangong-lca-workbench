#!/usr/bin/env python3
"""Minimal SQLite ledger (.control/workbench.sqlite): facts only, zero identity locks."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator, Sequence
import uuid

from cli_guard import body_identity, canonical_body, content_digest

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    package_id TEXT,
    title TEXT,
    scope_json TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    caller TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS units (
    unit_id TEXT PRIMARY KEY,
    task_id TEXT,
    title TEXT,
    run_dir TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    candidate_sha256 TEXT,
    pass_review_id TEXT,
    result_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    task_id TEXT,
    unit_id TEXT NOT NULL,
    role TEXT NOT NULL,
    pool_id TEXT,
    host TEXT,
    model TEXT,
    status TEXT NOT NULL,
    pid INTEGER,
    pid_identity_json TEXT,
    native_id TEXT,
    log_path TEXT,
    summary_path TEXT,
    error_code TEXT,
    error_message TEXT,
    attempts_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL,
    run_id TEXT,
    reviewer_run_id TEXT,
    candidate_sha256 TEXT NOT NULL,
    artifacts_json TEXT NOT NULL,
    question TEXT,
    review_kind TEXT NOT NULL DEFAULT 'delivery_ready',
    pool_id TEXT,
    status TEXT NOT NULL,
    verdict TEXT,
    blocking_count INTEGER NOT NULL DEFAULT 0,
    blocking_findings_json TEXT,
    advisory_notes_json TEXT,
    report_path TEXT,
    attempts_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_units_task ON units(task_id, status);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status, unit_id);
CREATE INDEX IF NOT EXISTS idx_reviews_unit ON reviews(unit_id, candidate_sha256, status);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_path(root: Path) -> Path:
    return Path(root).resolve() / ".control" / "workbench.sqlite"


def passive_caller_tag() -> str:
    """Best-effort caller tag for human logs only; NEVER used as an access gate."""
    if tid := os.environ.get("CODEX_THREAD_ID"):
        return f"codex:{tid[:16]}"
    if cid := os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
        return f"antigravity:{cid[:16]}"
    if sid := os.environ.get("DSH_SESSION_ID"):
        return f"dsh:{sid[:16]}"
    if op := os.environ.get("DEMAND_ASSIGNEE"):
        return f"operator:{op}"
    return f"cli:pid-{os.getpid()}"


_INITIALIZED_DBS: set[tuple[str, int]] = set()


def _empty_readonly_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def _ensure_schema(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        key = (str(path), path.stat().st_ino)
        if key in _INITIALIZED_DBS:
            return
    mconn = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    try:
        mconn.execute("PRAGMA busy_timeout=5000")
        mconn.execute("PRAGMA journal_mode=WAL")
        mconn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in SCHEMA_SQL.split(";"):
                cleaned = stmt.strip()
                if cleaned:
                    mconn.execute(cleaned)
            cols = {row[1] for row in mconn.execute("PRAGMA table_info(runs)").fetchall()}
            if "pid_identity_json" not in cols:
                mconn.execute("ALTER TABLE runs ADD COLUMN pid_identity_json TEXT")
            mconn.execute("COMMIT")
        except BaseException:
            mconn.execute("ROLLBACK")
            raise
    finally:
        mconn.close()
    if path.is_file():
        _INITIALIZED_DBS.add((str(path), path.stat().st_ino))


def connect(root: Path, *, readonly: bool = False) -> sqlite3.Connection:
    path = db_path(root)
    if readonly:
        if not path.is_file():
            return _empty_readonly_conn()
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        if _tables_missing(conn):
            conn.close()
            return _empty_readonly_conn()
        return conn
    _ensure_schema(path)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _tables_missing(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='units'").fetchone()
    return not row or int(row[0]) == 0


@contextmanager
def transaction(root: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(root, readonly=False)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in tuple(out):
        if key.endswith("_json") and isinstance(out[key], str):
            try:
                out[key[:-5]] = json.loads(out[key])
            except ValueError:
                out[key[:-5]] = None
    return out


def compute_candidate_sha256(paths: Sequence[Path]) -> str:
    """Compute a deterministic digest over canonical TIDAS candidate bodies (Order-independent)."""
    items: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw_path in paths:
        path = Path(raw_path).resolve()
        if not path.is_file():
            raise ValueError(f"Candidate file not found for hashing: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        body = canonical_body(payload)
        ident = body_identity(body)
        if not ident:
            raise ValueError(f"File is not a canonical TIDAS dataset: {path}")
        kind, uid, version = ident
        key = (kind, uid)
        if key in seen:
            raise ValueError(f"Duplicate candidate identity in submission: {kind}/{uid}")
        seen.add(key)
        stripped = {k: v for k, v in body.items() if k != "semantic_context"} if isinstance(body, dict) else body
        items.append({"id": uid, "kind": kind, "sha256": content_digest(stripped), "version": version})
    if not items:
        raise ValueError("At least one candidate TIDAS dataset file is required.")
    items.sort(key=lambda row: (row["kind"], row["id"], row["version"]))
    encoded = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def upsert_task(
    root: Path,
    task_id: str,
    *,
    package_id: str | None = None,
    title: str | None = None,
    scope: dict[str, Any] | None = None,
    status: str = "active",
) -> dict[str, Any]:
    ts = now_utc()
    caller = passive_caller_tag()
    scope_json = json.dumps(scope, ensure_ascii=False) if scope is not None else None
    with transaction(root) as c:
        c.execute(
            """INSERT INTO tasks (task_id, package_id, title, scope_json, status, caller, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                   package_id = COALESCE(excluded.package_id, tasks.package_id),
                   title = COALESCE(excluded.title, tasks.title),
                   scope_json = COALESCE(excluded.scope_json, tasks.scope_json),
                   status = excluded.status,
                   caller = COALESCE(excluded.caller, tasks.caller),
                   updated_at = excluded.updated_at""",
            (task_id, package_id, title, scope_json, status, caller, ts, ts),
        )
        row = c.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _row_dict(row) or {}


def get_task(root: Path, task_id: str) -> dict[str, Any] | None:
    with connect(root, readonly=True) as c:
        row = c.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return _row_dict(row)


def upsert_unit(
    root: Path,
    unit_id: str,
    *,
    task_id: str | None = None,
    title: str | None = None,
    run_dir: Path | str | None = None,
    status: str | None = None,
    candidate_sha256: str | None = None,
    pass_review_id: str | None = None,
    result_ref: str | None = None,
) -> dict[str, Any]:
    ts = now_utc()
    resolved_dir = str(Path(run_dir)) if run_dir is not None else f"workspace/runs/{unit_id}"
    with transaction(root) as c:
        c.execute(
            """INSERT INTO units (unit_id, task_id, title, run_dir, status, candidate_sha256, pass_review_id, result_ref, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(unit_id) DO UPDATE SET
                   task_id = COALESCE(excluded.task_id, units.task_id),
                   title = COALESCE(excluded.title, units.title),
                   run_dir = COALESCE(?, units.run_dir),
                   status = COALESCE(?, units.status),
                   candidate_sha256 = COALESCE(excluded.candidate_sha256, units.candidate_sha256),
                   pass_review_id = COALESCE(excluded.pass_review_id, units.pass_review_id),
                   result_ref = COALESCE(excluded.result_ref, units.result_ref),
                   updated_at = excluded.updated_at""",
            (
                unit_id, task_id, title, resolved_dir, status or "open",
                candidate_sha256, pass_review_id, result_ref, ts, ts,
                str(run_dir) if run_dir is not None else None, status,
            ),
        )
        row = c.execute("SELECT * FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
    return _row_dict(row) or {}


def get_unit(root: Path, unit_id: str) -> dict[str, Any] | None:
    with connect(root, readonly=True) as c:
        row = c.execute("SELECT * FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
    return _row_dict(row)


def list_units(root: Path, *, task_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect(root, readonly=True) as c:
        rows = c.execute(f"SELECT * FROM units {where} ORDER BY updated_at DESC, unit_id", params).fetchall()
    return [_row_dict(r) for r in rows if r is not None]


def create_run(
    root: Path,
    *,
    unit_id: str,
    role: str,
    task_id: str | None = None,
    pool_id: str | None = None,
    host: str | None = None,
    model: str | None = None,
    status: str = "queued",
    pid: int | None = None,
    pid_identity: dict[str, Any] | None = None,
    log_path: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
    ts = now_utc()
    pid_ident_json = json.dumps(pid_identity, ensure_ascii=False) if pid_identity is not None else None
    with transaction(root) as c:
        c.execute(
            """INSERT INTO runs (run_id, task_id, unit_id, role, pool_id, host, model, status, pid, pid_identity_json, log_path, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (rid, task_id, unit_id, role, pool_id, host, model, status, pid, pid_ident_json, log_path, ts, ts),
        )
        row = c.execute("SELECT * FROM runs WHERE run_id = ?", (rid,)).fetchone()
    return _row_dict(row) or {}


def transition_queued_run(
    root: Path,
    run_id: str,
    *,
    pid: int,
    pid_identity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Promote a still-queued run to running without clobbering a fast child exit."""
    ts = now_utc()
    pid_ident_json = json.dumps(pid_identity, ensure_ascii=False) if pid_identity is not None else None
    with transaction(root) as c:
        c.execute(
            """UPDATE runs SET status = 'running', pid = ?, pid_identity_json = COALESCE(?, pid_identity_json), updated_at = ?
               WHERE run_id = ? AND status = 'queued'""",
            (pid, pid_ident_json, ts, run_id),
        )
        row = c.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return _row_dict(row) or {}


def upsert_launched_run(
    root: Path,
    *,
    run_id: str,
    unit_id: str,
    role: str,
    task_id: str | None = None,
    pool_id: str | None = None,
    host: str | None = None,
    model: str | None = None,
    pid: int,
    pid_identity: dict[str, Any] | None = None,
    log_path: str | None = None,
) -> dict[str, Any]:
    """Record a launched run atomically once a real OS PID exists without clobbering child state."""
    ts = now_utc()
    pid_ident_json = json.dumps(pid_identity, ensure_ascii=False) if pid_identity is not None else None
    with transaction(root) as c:
        c.execute(
            """INSERT INTO runs (run_id, task_id, unit_id, role, pool_id, host, model, status, pid, pid_identity_json, log_path, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)
               ON CONFLICT(run_id) DO UPDATE SET
                   pid = COALESCE(runs.pid, excluded.pid),
                   pid_identity_json = COALESCE(runs.pid_identity_json, excluded.pid_identity_json),
                   log_path = COALESCE(runs.log_path, excluded.log_path),
                   task_id = COALESCE(runs.task_id, excluded.task_id),
                   updated_at = excluded.updated_at""",
            (run_id, task_id, unit_id, role, pool_id, host, model, pid, pid_ident_json, log_path, ts, ts),
        )
        row = c.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return _row_dict(row) or {}


def update_run(root: Path, run_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {
        "pool_id", "host", "model", "status", "pid", "pid_identity", "native_id", "log_path",
        "summary_path", "error_code", "error_message", "attempts", "finished_at",
    }
    updates: dict[str, Any] = {"updated_at": now_utc()}
    for k, v in fields.items():
        if k not in allowed:
            raise ValueError(f"Unsupported run field: {k}")
        if k == "attempts":
            updates["attempts_json"] = json.dumps(v, ensure_ascii=False)
        elif k == "pid_identity":
            updates["pid_identity_json"] = json.dumps(v, ensure_ascii=False) if v is not None else None
        else:
            updates[k] = v
    if fields.get("status") in ("succeeded", "failed", "stopped") and "finished_at" not in updates:
        updates["finished_at"] = updates["updated_at"]
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = [*updates.values(), run_id]
    with transaction(root) as c:
        c.execute(f"UPDATE runs SET {cols} WHERE run_id = ?", vals)
        row = c.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return _row_dict(row) or {}


def get_run(root: Path, run_id: str) -> dict[str, Any] | None:
    with connect(root, readonly=True) as c:
        row = c.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return _row_dict(row)


def list_runs(
    root: Path,
    *,
    unit_id: str | None = None,
    task_id: str | None = None,
    statuses: Sequence[str] | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if unit_id:
        clauses.append("unit_id = ?")
        params.append(unit_id)
    if task_id:
        clauses.append("task_id = ?")
        params.append(task_id)
    if role:
        clauses.append("role = ?")
        params.append(role)
    if statuses:
        placeholders = ",".join("?" for _ in statuses)
        clauses.append(f"status IN ({placeholders})")
        params.extend(statuses)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect(root, readonly=True) as c:
        rows = c.execute(f"SELECT * FROM runs {where} ORDER BY created_at DESC, run_id DESC", params).fetchall()
    return [_row_dict(r) for r in rows if r is not None]


def _pid_alive(pid: int) -> bool:
    try:
        waited_pid, _ = os.waitpid(pid, os.WNOHANG)
        if waited_pid == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def reconcile_dead_runs(root: Path) -> list[str]:
    """Mark any active run whose recorded OS process is dead/recycled or stale queued-without-PID as failed."""
    from execution_lease import matches

    if not db_path(root).is_file():
        return []
    reconciled: list[str] = []
    now = datetime.now(timezone.utc)
    active = list_runs(root, statuses=("queued", "running"))
    for row in active:
        pid = row.get("pid")
        pid_ident = row.get("pid_identity")
        dead = False
        err_code = "worker_process_died"
        err_msg = f"Recorded worker PID {pid} is no longer alive."
        if isinstance(pid_ident, dict) and pid_ident.get("start") and pid_ident.get("boot"):
            if matches(pid_ident) is False:
                dead = True
        elif isinstance(pid, int) and pid > 0:
            if not _pid_alive(pid):
                dead = True
        elif row.get("status") == "queued":
            try:
                created = datetime.fromisoformat(str(row.get("created_at") or ""))
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if (now - created).total_seconds() > 30.0:
                    dead = True
                    err_code = "abandoned_queue"
                    err_msg = "Queued run has no OS PID after launch timeout."
            except ValueError:
                pass
        if dead:
            update_run(
                root,
                row["run_id"],
                status="failed",
                error_code=err_code,
                error_message=err_msg,
            )
            reconciled.append(row["run_id"])
    return reconciled


def create_review(
    root: Path,
    *,
    unit_id: str,
    candidate_sha256: str,
    artifacts: list[dict[str, Any]],
    question: str = "",
    review_kind: str = "delivery_ready",
    run_id: str | None = None,
    review_id: str | None = None,
) -> dict[str, Any]:
    rvid = review_id or f"rev-{uuid.uuid4().hex[:12]}"
    ts = now_utc()
    with transaction(root) as c:
        c.execute(
            """INSERT INTO reviews (review_id, unit_id, run_id, candidate_sha256, artifacts_json, question, review_kind, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
            (rvid, unit_id, run_id, candidate_sha256, json.dumps(artifacts, ensure_ascii=False), question, review_kind, ts, ts),
        )
        row = c.execute("SELECT * FROM reviews WHERE review_id = ?", (rvid,)).fetchone()
    return _row_dict(row) or {}


def update_review(root: Path, review_id: str, **fields: Any) -> dict[str, Any]:
    allowed = {
        "reviewer_run_id", "pool_id", "status", "verdict", "blocking_count",
        "blocking_findings", "advisory_notes", "report_path", "attempts", "completed_at",
    }
    updates: dict[str, Any] = {"updated_at": now_utc()}
    for k, v in fields.items():
        if k not in allowed:
            raise ValueError(f"Unsupported review field: {k}")
        if k in ("blocking_findings", "advisory_notes", "attempts"):
            updates[f"{k}_json"] = json.dumps(v, ensure_ascii=False)
        else:
            updates[k] = v
    if fields.get("status") in ("completed", "failed") and "completed_at" not in updates:
        updates["completed_at"] = updates["updated_at"]
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = [*updates.values(), review_id]
    with transaction(root) as c:
        c.execute(f"UPDATE reviews SET {cols} WHERE review_id = ?", vals)
        row = c.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
        doc = _row_dict(row)
        if doc and doc.get("status") == "completed" and doc.get("verdict") == "pass":
            c.execute(
                "UPDATE units SET candidate_sha256=?, pass_review_id=?, updated_at=? WHERE unit_id=?",
                (doc["candidate_sha256"], doc["review_id"], updates["updated_at"], doc["unit_id"]),
            )
    return doc or {}


def get_review(root: Path, review_id: str) -> dict[str, Any] | None:
    with connect(root, readonly=True) as c:
        row = c.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
    return _row_dict(row)


def verify_pass_review(
    root: Path,
    *,
    unit_id: str,
    candidate_sha256: str,
    review_id: str | None = None,
) -> dict[str, Any] | None:
    """Return a completed PASS review whose candidate_sha256 matches the exact files on disk."""
    with connect(root, readonly=True) as c:
        if review_id:
            row = c.execute(
                """SELECT * FROM reviews
                   WHERE review_id = ? AND unit_id = ? AND status = 'completed' AND verdict = 'pass'""",
                (review_id, unit_id),
            ).fetchone()
        else:
            row = c.execute(
                """SELECT * FROM reviews
                   WHERE unit_id = ? AND candidate_sha256 = ? AND status = 'completed' AND verdict = 'pass'
                   ORDER BY completed_at DESC, created_at DESC LIMIT 1""",
                (unit_id, candidate_sha256),
            ).fetchone()
    doc = _row_dict(row)
    if doc and doc.get("candidate_sha256") == candidate_sha256 and int(doc.get("blocking_count") or 0) == 0:
        return doc
    return None


def mark_unit_persisted(
    root: Path,
    unit_id: str,
    *,
    result_ref: str,
    candidate_sha256: str,
    pass_review_id: str | None = None,
    status: str = "persisted_draft",
) -> dict[str, Any]:
    return upsert_unit(
        root,
        unit_id,
        status=status,
        result_ref=result_ref,
        candidate_sha256=candidate_sha256,
        pass_review_id=pass_review_id,
    )
