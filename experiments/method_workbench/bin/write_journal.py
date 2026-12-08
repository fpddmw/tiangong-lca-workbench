"""Durable per-card write effects and explicit reconciliation state."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import time

from execution_lease import ExecutionBusy, FileLock, atomic_json

STEPS = (
    "preflight", "source_create", "source_readback", "flow_create", "flow_readback",
    "register_flow", "process_create", "process_readback", "online_validate",
    "dry_run_submit", "board_close", "persist_complete",
)


def _path(run_dir):
    return Path(run_dir) / "receipts/persist-journal.json"


def load_journal(run_dir):
    path = _path(run_dir)
    if not path.exists():
        return {"schema": "tiangong-lca-workbench.persist-journal.v1", "steps": {}, "pending_reconcile": None}
    doc = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(doc, dict) or doc.get("schema") != "tiangong-lca-workbench.persist-journal.v1"
            or not isinstance(doc.get("steps"), dict) or not isinstance(doc.get("history", []), list)):
        raise ValueError("Invalid persist journal; reconcile before replay")
    return doc


@contextmanager
def _locked(run_dir):
    lock = FileLock(run_dir, ["persist-journal"], directory=Path(run_dir) / "receipts/.locks")
    deadline = time.monotonic() + 30
    while True:
        try:
            lock.__enter__()
            break
        except ExecutionBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _now():
    return datetime.now(timezone.utc).isoformat()


def record_step(run_dir, step, status, detail=None):
    if step not in STEPS:
        raise ValueError(f"Unknown persistence step: {step}")
    with _locked(run_dir):
        doc = load_journal(run_dir)
        entry = {"step": step, "status": status, "detail": detail, "at": _now()}
        doc["steps"][step] = entry
        doc.setdefault("history", []).append(entry)
        atomic_json(_path(run_dir), doc)
    return doc


def mark_pending_reconcile(run_dir, step, reason):
    if step not in STEPS:
        raise ValueError(f"Unknown persistence step: {step}")
    with _locked(run_dir):
        doc = load_journal(run_dir)
        doc["pending_reconcile"] = {"step": step, "reason": str(reason), "at": _now()}
        atomic_json(_path(run_dir), doc)
    return doc


def has_pending_reconcile(run_dir) -> bool:
    try:
        doc = load_journal(run_dir)
        history = doc.get("history", [])
        start = doc.get("reconciled_through", 0)
        for index, entry in enumerate(history[start:], start):
            if entry["step"] == "preflight" and entry["status"] == "in_progress":
                start = index
        latest = {}
        for event in history[start:]:
            detail = event.get("detail") or {}
            latest[(event["step"], detail.get("uuid"), detail.get("version"))] = event["status"]
        finished = any(step == "persist_complete" and status == "succeeded"
                       for (step, _, _), status in latest.items())
        # Multiple Sources have separate effects. A later failed Source cannot
        # hide a previously written Source from the same card attempt.
        unsettled = any(
            status in ("in_progress", "succeeded")
            for (step, _, _), status in latest.items() if step in ("source_create", "flow_create", "process_create")
        )
        closing = latest.get(("board_close", None, None)) == "in_progress"
        return bool(doc.get("pending_reconcile")) or (not finished and (unsettled or closing))
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        # An unreadable effect record cannot authorize a replay or card release.
        return True


def clear_pending_reconcile(run_dir, resolution):
    if not str(resolution or "").strip():
        raise ValueError("A reconciliation resolution is required")
    with _locked(run_dir):
        doc = load_journal(run_dir)
        doc["pending_reconcile"] = None
        doc["reconciled_through"] = len(doc.get("history", []))
        doc.setdefault("resolutions", []).append({"resolution": str(resolution), "at": _now()})
        for entry in doc["steps"].values():
            if entry.get("status") == "in_progress":
                entry["status"] = "reconciled"
        atomic_json(_path(run_dir), doc)
    return doc
