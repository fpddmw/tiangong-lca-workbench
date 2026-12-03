#!/usr/bin/env python3
"""Machine-local per-account slot semaphore and shared quota/failure circuit breaker."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from execution_lease import FileLock, atomic_json  # noqa: E402

SCHEMA = "tiangong-lca-workbench.concurrency-guard.v1"
DEFAULT_LOCK_DIR_REL = ".control/concurrency-locks"
DEFAULT_MAX_SLOTS = 8
DEFAULT_TTL_SECONDS = 3600
DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_COOLDOWN_SECONDS = 1800
ACCOUNT_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ConcurrencyGuardError(RuntimeError):
    """Base error for account concurrency limits, cooldowns, and tripped breakers."""


class ConcurrencyLimitError(ConcurrencyGuardError):
    """Raised when all global per-account concurrent slots are currently occupied."""


class CircuitBreakerOpenError(ConcurrencyGuardError):
    """Raised when consecutive failures tripped the shared circuit breaker."""


class QuotaCooldownError(ConcurrencyGuardError):
    """Raised when a shared 429/RESOURCE_EXHAUSTED cooldown window is still active."""


def _utc_now(now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _sanitize_account_key(account_key: str) -> str:
    cleaned = (account_key or "default").strip()
    if not cleaned or not ACCOUNT_KEY_RE.fullmatch(cleaned) or cleaned in (".", ".."):
        raise ValueError(f"Invalid account_key: {account_key!r}")
    return cleaned


def _state_path(root: Path, account_key: str) -> Path:
    return root.resolve() / DEFAULT_LOCK_DIR_REL / f"{_sanitize_account_key(account_key)}.json"


def _default_state(account_key: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "account_key": account_key,
        "slots": [],
        "breaker": {
            "state": "closed",
            "consecutive_failures": 0,
            "cooldown_until": None,
            "last_reason": None,
            "tripped_at": None,
        },
        "updated_at": None,
    }


def _load_and_prune(path: Path, account_key: str, current: datetime) -> dict[str, Any]:
    if not path.is_file():
        return _default_state(account_key)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default_state(account_key)
    if not isinstance(raw, dict):
        return _default_state(account_key)
    slots = []
    for entry in raw.get("slots") or ():
        if not isinstance(entry, dict):
            continue
        exp = _parse_iso(entry.get("expires_at"))
        if exp is not None and exp > current:
            slots.append(entry)
    breaker = raw.get("breaker") if isinstance(raw.get("breaker"), dict) else {}
    cooldown_dt = _parse_iso(breaker.get("cooldown_until"))
    if cooldown_dt is not None and cooldown_dt <= current:
        breaker = {**breaker, "cooldown_until": None}
    return {
        "schema": SCHEMA,
        "account_key": account_key,
        "slots": slots,
        "breaker": {
            "state": breaker.get("state") if breaker.get("state") in ("closed", "open") else "closed",
            "consecutive_failures": int(breaker.get("consecutive_failures") or 0),
            "cooldown_until": breaker.get("cooldown_until"),
            "last_reason": breaker.get("last_reason"),
            "tripped_at": breaker.get("tripped_at"),
        },
        "updated_at": raw.get("updated_at"),
    }


def _guard_lock(root: Path, account_key: str) -> FileLock:
    lock_dir = root.resolve() / DEFAULT_LOCK_DIR_REL / "locks"
    return FileLock(root.resolve(), ["concurrency-guard", _sanitize_account_key(account_key)], directory=lock_dir)


def _summary(state: dict[str, Any], *, max_slots: int, current: datetime) -> dict[str, Any]:
    breaker = state["breaker"]
    cooldown_dt = _parse_iso(breaker.get("cooldown_until"))
    cooldown_active = bool(cooldown_dt is not None and cooldown_dt > current)
    active = len(state["slots"])
    return {
        "schema": SCHEMA,
        "account_key": state["account_key"],
        "max_slots": max_slots,
        "active_slots": active,
        "available_slots": max(0, max_slots - active),
        "breaker_open": breaker["state"] == "open",
        "cooldown_active": cooldown_active,
        "breaker": dict(breaker),
        "slots": list(state["slots"]),
        "updated_at": state.get("updated_at"),
    }


def get_status(
    root: Path,
    *,
    account_key: str = "default",
    max_slots: int = DEFAULT_MAX_SLOTS,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = _sanitize_account_key(account_key)
    current = _utc_now(now)
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        return _summary(state, max_slots=max_slots, current=current)


def assert_can_dispatch(
    root: Path,
    *,
    account_key: str = "default",
    max_slots: int = DEFAULT_MAX_SLOTS,
    now: datetime | None = None,
) -> dict[str, Any]:
    status = get_status(root, account_key=account_key, max_slots=max_slots, now=now)
    breaker = status["breaker"]
    if breaker["state"] == "open":
        raise CircuitBreakerOpenError(
            f"Circuit breaker for account '{status['account_key']}' is OPEN "
            f"(consecutive_failures={breaker['consecutive_failures']}, reason={breaker.get('last_reason')})."
        )
    if status["cooldown_active"]:
        raise QuotaCooldownError(
            f"Quota cooldown for account '{status['account_key']}' active until {breaker['cooldown_until']} "
            f"(reason={breaker.get('last_reason')})."
        )
    return status


def _assert_breaker_ready(state: dict[str, Any], *, key: str, current: datetime) -> None:
    breaker = state["breaker"]
    if breaker["state"] == "open":
        raise CircuitBreakerOpenError(
            f"Circuit breaker for account '{key}' is OPEN "
            f"(consecutive_failures={breaker['consecutive_failures']}, reason={breaker.get('last_reason')})."
        )
    cooldown_dt = _parse_iso(breaker.get("cooldown_until"))
    if cooldown_dt is not None and cooldown_dt > current:
        raise QuotaCooldownError(
            f"Quota cooldown for account '{key}' active until {breaker['cooldown_until']}."
        )


def _try_acquire_many_locked(
    root: Path,
    *,
    key: str,
    owner_id: str,
    demand_ids: list[str],
    max_slots: int,
    ttl_seconds: int,
    current: datetime,
) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        _assert_breaker_ready(state, key=key, current=current)
        used = {int(s["slot_index"]) for s in state["slots"] if "slot_index" in s}
        free_indices = [idx for idx in range(max_slots) if idx not in used]
        if len(free_indices) < len(demand_ids):
            return None, _summary(state, max_slots=max_slots, current=current)
        now_iso = _iso(current)
        exp_iso = _iso(current + timedelta(seconds=ttl_seconds))
        leases: list[dict[str, Any]] = []
        for slot_index, demand_id in zip(free_indices[: len(demand_ids)], demand_ids):
            lease = {
                "slot_index": slot_index,
                "lease_id": uuid.uuid4().hex,
                "owner_id": str(owner_id),
                "demand_id": str(demand_id),
                "acquired_at": now_iso,
                "expires_at": exp_iso,
            }
            state["slots"].append(lease)
            leases.append(lease)
        state["updated_at"] = now_iso
        atomic_json(path, state)
        return leases, _summary(state, max_slots=max_slots, current=current)


def acquire_slot(
    root: Path,
    *,
    account_key: str = "default",
    owner_id: str,
    demand_id: str,
    max_slots: int = DEFAULT_MAX_SLOTS,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any]:
    if max_slots < 1:
        raise ValueError("max_slots must be >= 1")
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds must be >= 1")
    key = _sanitize_account_key(account_key)
    leases, status = _try_acquire_many_locked(
        root,
        key=key,
        owner_id=owner_id,
        demand_ids=[str(demand_id)],
        max_slots=max_slots,
        ttl_seconds=ttl_seconds,
        current=_utc_now(now),
    )
    if leases is None:
        raise ConcurrencyLimitError(
            f"Account '{key}' reached max concurrent slots ({status['active_slots']}/{max_slots}); wait for running cards to finish."
        )
    return {"lease": leases[0], "status": status}


def acquire_slots_batch(
    root: Path,
    *,
    account_key: str = "default",
    owner_id: str,
    demand_ids: list[str] | tuple[str, ...],
    max_slots: int = DEFAULT_MAX_SLOTS,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    wait_seconds: int = 0,
    poll_seconds: float = 15.0,
    now: datetime | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Atomically acquire one slot per demand_id, optionally polling until slots free up or wait_seconds expires."""
    targets = [str(did).strip() for did in demand_ids if str(did).strip()]
    if not targets:
        raise ValueError("demand_ids must contain at least one demand_id")
    if max_slots < 1:
        raise ValueError("max_slots must be >= 1")
    if ttl_seconds < 1:
        raise ValueError("ttl_seconds must be >= 1")
    if wait_seconds < 0:
        raise ValueError("wait_seconds must be >= 0")
    if poll_seconds <= 0:
        raise ValueError("poll_seconds must be > 0")
    key = _sanitize_account_key(account_key)
    if len(targets) > max_slots:
        raise ConcurrencyLimitError(
            f"Account '{key}' batch size {len(targets)} exceeds max_slots ({max_slots}); reduce batch/concurrency."
        )
    deadline = (monotonic_fn() + wait_seconds) if wait_seconds > 0 else None
    while True:
        leases, status = _try_acquire_many_locked(
            root,
            key=key,
            owner_id=owner_id,
            demand_ids=targets,
            max_slots=max_slots,
            ttl_seconds=ttl_seconds,
            current=_utc_now(now),
        )
        if leases is not None:
            return {"leases": leases, "status": status}
        if deadline is None:
            raise ConcurrencyLimitError(
                f"Account '{key}' needs {len(targets)} free slot(s), but only {status['available_slots']}/{max_slots} available."
            )
        remaining = deadline - monotonic_fn()
        if remaining <= 0:
            raise ConcurrencyLimitError(
                f"Account '{key}' timed out after {wait_seconds}s waiting for {len(targets)} free slot(s) "
                f"({status['active_slots']}/{max_slots} still active)."
            )
        sleep_fn(min(poll_seconds, remaining))


def heartbeat_slot(
    root: Path,
    *,
    account_key: str = "default",
    lease_id: str,
    max_slots: int = DEFAULT_MAX_SLOTS,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = _sanitize_account_key(account_key)
    current = _utc_now(now)
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        updated = None
        for entry in state["slots"]:
            if entry.get("lease_id") == lease_id:
                entry["expires_at"] = _iso(current + timedelta(seconds=ttl_seconds))
                updated = entry
                break
        if updated is None:
            raise ConcurrencyGuardError(f"Active concurrency slot lease not found: {lease_id}")
        state["updated_at"] = _iso(current)
        atomic_json(path, state)
        return {"lease": updated, "status": _summary(state, max_slots=max_slots, current=current)}


def release_slot(
    root: Path,
    *,
    account_key: str = "default",
    lease_id: str,
    max_slots: int = DEFAULT_MAX_SLOTS,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = _sanitize_account_key(account_key)
    current = _utc_now(now)
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        before = len(state["slots"])
        state["slots"] = [s for s in state["slots"] if s.get("lease_id") != lease_id]
        released = len(state["slots"]) < before
        if released or path.is_file():
            state["updated_at"] = _iso(current)
            atomic_json(path, state)
        return {"released": released, "status": _summary(state, max_slots=max_slots, current=current)}


def record_outcome(
    root: Path,
    *,
    account_key: str = "default",
    ok: bool,
    quota_exhausted: bool = False,
    reason: str | None = None,
    failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
    max_slots: int = DEFAULT_MAX_SLOTS,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = _sanitize_account_key(account_key)
    current = _utc_now(now)
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        breaker = state["breaker"]
        if ok:
            breaker["state"] = "closed"
            breaker["consecutive_failures"] = 0
            breaker["last_reason"] = None
            breaker["tripped_at"] = None
        else:
            if quota_exhausted:
                breaker["cooldown_until"] = _iso(current + timedelta(seconds=max(1, cooldown_seconds)))
                breaker["last_reason"] = reason or "quota_exhausted_429"
            else:
                breaker["consecutive_failures"] = int(breaker.get("consecutive_failures") or 0) + 1
                breaker["last_reason"] = reason or "worker_failure"
                if breaker["consecutive_failures"] >= max(1, failure_threshold):
                    breaker["state"] = "open"
                    breaker["tripped_at"] = _iso(current)
        state["updated_at"] = _iso(current)
        atomic_json(path, state)
        return _summary(state, max_slots=max_slots, current=current)


def reset_breaker(
    root: Path,
    *,
    account_key: str = "default",
    max_slots: int = DEFAULT_MAX_SLOTS,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = _sanitize_account_key(account_key)
    current = _utc_now(now)
    path = _state_path(root, key)
    with _guard_lock(root, key):
        state = _load_and_prune(path, key, current)
        state["breaker"] = {
            "state": "closed",
            "consecutive_failures": 0,
            "cooldown_until": None,
            "last_reason": None,
            "tripped_at": None,
        }
        state["updated_at"] = _iso(current)
        atomic_json(path, state)
        return _summary(state, max_slots=max_slots, current=current)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--account-key", default="default")
    parser.add_argument("--max-slots", type=int, default=DEFAULT_MAX_SLOTS)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Show active slots and circuit-breaker status")

    p_acq = sub.add_parser("acquire", help="Acquire one concurrency slot lease")
    p_acq.add_argument("--owner-id", required=True)
    p_acq.add_argument("--demand-id", required=True)
    p_acq.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)

    p_acqb = sub.add_parser("acquire-batch", help="Atomically acquire a batch of slot leases with optional wait")
    p_acqb.add_argument("--owner-id", required=True)
    p_acqb.add_argument("--demand-id", action="append", required=True, dest="demand_ids")
    p_acqb.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)
    p_acqb.add_argument("--wait-seconds", type=int, default=0)
    p_acqb.add_argument("--poll-seconds", type=float, default=15.0)

    p_hb = sub.add_parser("heartbeat", help="Extend an active slot lease")
    p_hb.add_argument("--lease-id", required=True)
    p_hb.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)

    p_rel = sub.add_parser("release", help="Release an active slot lease")
    p_rel.add_argument("--lease-id", required=True)

    p_rec = sub.add_parser("record-outcome", help="Update failure counter or quota cooldown")
    p_rec.add_argument("--ok", action="store_true")
    p_rec.add_argument("--quota-exhausted", action="store_true")
    p_rec.add_argument("--reason")
    p_rec.add_argument("--failure-threshold", type=int, default=DEFAULT_FAILURE_THRESHOLD)
    p_rec.add_argument("--cooldown-seconds", type=int, default=DEFAULT_COOLDOWN_SECONDS)

    sub.add_parser("reset-breaker", help="Clear circuit breaker and cooldown state")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            res = get_status(args.root, account_key=args.account_key, max_slots=args.max_slots)
        elif args.command == "acquire":
            res = acquire_slot(
                args.root,
                account_key=args.account_key,
                owner_id=args.owner_id,
                demand_id=args.demand_id,
                max_slots=args.max_slots,
                ttl_seconds=args.ttl_seconds,
            )
        elif args.command == "acquire-batch":
            res = acquire_slots_batch(
                args.root,
                account_key=args.account_key,
                owner_id=args.owner_id,
                demand_ids=args.demand_ids,
                max_slots=args.max_slots,
                ttl_seconds=args.ttl_seconds,
                wait_seconds=args.wait_seconds,
                poll_seconds=args.poll_seconds,
            )
        elif args.command == "heartbeat":
            res = heartbeat_slot(
                args.root,
                account_key=args.account_key,
                lease_id=args.lease_id,
                max_slots=args.max_slots,
                ttl_seconds=args.ttl_seconds,
            )
        elif args.command == "release":
            res = release_slot(
                args.root,
                account_key=args.account_key,
                lease_id=args.lease_id,
                max_slots=args.max_slots,
            )
        elif args.command == "record-outcome":
            res = record_outcome(
                args.root,
                account_key=args.account_key,
                ok=args.ok,
                quota_exhausted=args.quota_exhausted,
                reason=args.reason,
                failure_threshold=args.failure_threshold,
                cooldown_seconds=args.cooldown_seconds,
                max_slots=args.max_slots,
            )
        elif args.command == "reset-breaker":
            res = reset_breaker(args.root, account_key=args.account_key, max_slots=args.max_slots)
        else:
            raise ValueError(f"Unsupported command: {args.command}")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except (ConcurrencyGuardError, ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
