"""Scope-local quality/quota breakers with a separate global redline stop."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re
import time

from execution_lease import ExecutionBusy, FileLock, atomic_json

DEFAULT_CONFIG = {
    "schema": "tiangong-lca-workbench.autopilot.v1",
    "global_emergency_stop": False,
    "emergency_stop_file": ".control/EMERGENCY_STOP",
    "per_card_limits": {"max_rounds": 3, "timeout_seconds": 1800},
    "local_breaker": {"window_size": 10, "min_first_pass_rate": 0.4,
                      "max_audit_failure_rate": 0.2, "consecutive_failure_limit": 3,
                      "cooldown_seconds": 1800},
}


class EmergencyStopError(RuntimeError):
    pass


class ScopedBreakerOpenError(RuntimeError):
    pass


def load_autopilot_config(root, autopilot_cfg=None):
    if autopilot_cfg is None:
        path = Path(root) / ".control/autopilot.json"
        autopilot_cfg = json.loads(path.read_text()) if path.is_file() else {}
    if not isinstance(autopilot_cfg, dict):
        raise ValueError("Autopilot config must be an object")
    cfg = {**DEFAULT_CONFIG, **autopilot_cfg}
    for key in ("per_card_limits", "local_breaker"):
        if not isinstance(autopilot_cfg.get(key, {}), dict):
            raise ValueError(f"Autopilot {key} must be an object")
        cfg[key] = {**DEFAULT_CONFIG[key], **autopilot_cfg.get(key, {})}
    limits, breaker = cfg["per_card_limits"], cfg["local_breaker"]
    for key, value in {**limits, **{k: breaker[k] for k in ("window_size", "consecutive_failure_limit")}}.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"Invalid autopilot limit: {key}")
    cooldown = breaker["cooldown_seconds"]
    if any(int(value) != value for value in (limits["max_rounds"], breaker["window_size"], breaker["consecutive_failure_limit"])):
        raise ValueError("Autopilot round and window limits must be integers")
    if isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) or cooldown < 0:
        raise ValueError("Invalid breaker window or cooldown")
    for key in ("min_first_pass_rate", "max_audit_failure_rate"):
        if isinstance(breaker[key], bool) or not isinstance(breaker[key], (int, float)) or not 0 <= breaker[key] <= 1:
            raise ValueError(f"Invalid breaker rate: {key}")
    return cfg


def _timestamp(now):
    if now is None:
        return time.time()
    if isinstance(now, datetime):
        return now.replace(tzinfo=now.tzinfo or timezone.utc).timestamp()
    return float(now)


def _state_path(root, scope):
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("A non-empty breaker scope is required")
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", scope)[:64]
    safe += "-" + hashlib.sha256(scope.encode()).hexdigest()[:16]
    return Path(root) / ".control/concurrency-locks/breakers" / f"{safe}.json"


@contextmanager
def _locked(root, path):
    lock = FileLock(root, ["scoped-breaker", path.name], directory=path.parent)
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


def _state(path, scope, now):
    state = json.loads(path.read_text()) if path.is_file() else {"scope": scope}
    if state.get("open") and now >= state.get("cooldown_until", 0):
        state.update(open=False, outcomes=[], consecutive_failures=0, reason=None)
    state.setdefault("outcomes", [])
    state.setdefault("consecutive_failures", 0)
    state.setdefault("open", False)
    return state


def _check_emergency(root, cfg):
    root = Path(root).resolve()
    stop = (root / cfg["emergency_stop_file"]).resolve()
    if not stop.is_relative_to(root):
        raise ValueError("Emergency stop file must remain inside workspace")
    if cfg["global_emergency_stop"] or stop.exists() or (root / ".control/EMERGENCY_STOP").exists():
        raise EmergencyStopError("Global emergency stop is active")


def check_dispatch_allowed(root, scope, autopilot_cfg=None, now=None) -> dict:
    cfg = load_autopilot_config(root, autopilot_cfg)
    _check_emergency(root, cfg)
    path = _state_path(root, scope)
    with _locked(root, path):
        state = _state(path, scope, _timestamp(now))
        if state.get("open"):
            raise ScopedBreakerOpenError(f"Scope {scope} paused until {state['cooldown_until']}: {state.get('reason')}")
        return {"allowed": True, **state}


def record_scoped_outcome(root, scope, *, ok: bool, first_pass: bool | None = None,
                          audit_ok: bool | None = None, quota_exhausted: bool = False,
                          redline_violation: bool = False, reason: str | None = None,
                          autopilot_cfg=None, now=None) -> dict:
    cfg = load_autopilot_config(root, autopilot_cfg)
    if redline_violation:
        trigger_emergency_stop(root, reason or "Redline violation")
    stamp = _timestamp(now)
    path = _state_path(root, scope)
    limits = cfg["local_breaker"]
    with _locked(root, path):
        state = _state(path, scope, stamp)
        state["consecutive_failures"] = 0 if ok else state["consecutive_failures"] + 1
        state["outcomes"].append({"ok": ok, "first_pass": first_pass, "audit_ok": audit_ok, "at": stamp})
        state["outcomes"] = state["outcomes"][-int(limits["window_size"]):]
        first = [o["first_pass"] for o in state["outcomes"] if o["first_pass"] is not None]
        audits = [o["audit_ok"] for o in state["outcomes"] if o["audit_ok"] is not None]
        state["first_pass_rate"] = sum(first) / len(first) if first else None
        state["audit_failure_rate"] = sum(not x for x in audits) / len(audits) if audits else None
        trip = "quota exhausted" if quota_exhausted else None
        if state["consecutive_failures"] >= limits["consecutive_failure_limit"]:
            trip = "consecutive failures"
        if len(state["outcomes"]) >= limits["window_size"]:
            if first and state["first_pass_rate"] < limits["min_first_pass_rate"]:
                trip = "first-pass rate below minimum"
            if audits and state["audit_failure_rate"] > limits["max_audit_failure_rate"]:
                trip = "audit failure rate above maximum"
        if trip:
            state.update(open=True, reason=reason or trip, cooldown_until=stamp + limits["cooldown_seconds"])
        atomic_json(path, state)
    return state


def trigger_emergency_stop(root, reason):
    path = Path(root) / ".control/EMERGENCY_STOP"
    atomic_json(path, {"reason": str(reason), "at": datetime.now(timezone.utc).isoformat()})
    return path


def clear_emergency_stop(root):
    (Path(root) / ".control/EMERGENCY_STOP").unlink(missing_ok=True)
