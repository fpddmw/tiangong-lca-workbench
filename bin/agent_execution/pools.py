"""Role/family routing, local quota cooldowns and atomic per-pool slot leases."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import time

from execution_lease import ExecutionBusy, FileLock, atomic_json
from workbench_safety import circuit_breaker as cb
from ._common import inside, read_json, safe_name
from .models import ROLES
from .runner import parse_usage

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / ".control/pools.json"


class NoPoolAvailable(RuntimeError):
    pass


def load_pools_config(root):
    path = Path(root) / ".control/pools.json"
    cfg = read_json(path if path.is_file() else DEFAULT_CONFIG)
    pools = cfg.get("pools") if isinstance(cfg, dict) else None
    if not isinstance(pools, dict) or not pools:
        raise ValueError("pools.json must define a non-empty pools object")
    for name, pool in pools.items():
        safe_name(name)
        if not isinstance(pool, dict) or pool.get("engine") not in ("codex", "gemini", "dsh", "openai-batch"):
            raise ValueError("Invalid pool engine")
        if not isinstance(pool.get("family"), str) or not pool["family"].strip():
            raise ValueError("Pool requires a model family")
        if not isinstance(pool.get("slots"), int) or isinstance(pool["slots"], bool) or pool["slots"] < 1:
            raise ValueError("Pool slots must be a positive integer")
        if not isinstance(pool.get("allowed_roles"), list) or not set(pool["allowed_roles"]) <= ROLES:
            raise ValueError("Invalid pool allowed_roles")
        if not isinstance(pool.get("default_model"), str) or not pool["default_model"].strip():
            raise ValueError("Pool requires an explicit default_model")
    return cfg


def _stamp(now):
    return now.replace(tzinfo=now.tzinfo or timezone.utc).timestamp() if isinstance(now, datetime) else (time.time() if now is None else float(now))


def _pool_home(root, name):
    return inside(root, Path(".control/concurrency-locks/pools") / safe_name(name))


def _check_pool(root, name, now):
    cb.check_dispatch_allowed(root, f"pool:{name}", now=now)
    home = _pool_home(root, name)
    state = read_json(home / "cooldown.json") if (home / "cooldown.json").is_file() else {}
    if state.get("cooldown_until", 0) > _stamp(now):
        raise NoPoolAvailable(f"Pool {name} is in cooldown")


def _take_slot(root, name, pool):
    home = _pool_home(root, name)
    for index in range(pool["slots"]):
        lock = FileLock(root, ["engine-pool", name, index], directory=home)
        try:
            lock.__enter__()
            return lock
        except ExecutionBusy:
            continue
    raise NoPoolAvailable(f"Pool {name} has no free slots")


def select_pool(root, *, role, exclude_pools=(), prefer_pool=None, author_family=None, now=None):
    if role not in ROLES:
        raise ValueError("Unknown pool role")
    if role in ("reviewer", "auditor") and (not isinstance(author_family, str) or not author_family.strip()):
        raise ValueError("Heterogeneous review/audit requires author_family")
    pools = load_pools_config(root)["pools"]
    order = sorted(pools, key=lambda name: (name != prefer_pool, list(pools).index(name)))
    for name in order:
        pool = pools[name]
        if name in exclude_pools or role not in pool["allowed_roles"] or pool["engine"] == "openai-batch":
            continue
        if role in ("reviewer", "auditor") and pool["family"].strip().casefold() == author_family.strip().casefold():
            continue
        try:
            _check_pool(root, name, now)
            lock = _take_slot(root, name, pool)
            lock.__exit__(None, None, None)
        except (cb.ScopedBreakerOpenError, NoPoolAvailable):
            continue
        return {"name": name, **pool}
    raise NoPoolAvailable(f"No eligible, available heterogeneous pool for {role}")


@contextmanager
def reserve_pool(root, pool, *, now=None):
    """Recheck at dispatch, then retain the OS lock for the whole attempt."""
    _check_pool(root, pool["name"], now)
    lock = _take_slot(root, pool["name"], pool)
    try:
        yield pool
    finally:
        lock.__exit__(None, None, None)


def record_pool_outcome(root, pool, result, *, now=None):
    events = result.attempt_dir / "events.jsonl"
    stderr = result.attempt_dir / "stderr.txt"
    text = "\n".join(path.read_text(encoding="utf-8") for path in (events, stderr) if path.is_file())
    import re
    quota = not result.ok and bool(re.search(r"\b429\b|RESOURCE_EXHAUSTED|rate.limit", text, re.IGNORECASE))
    if quota:
        home = _pool_home(root, pool["name"])
        atomic_json(home / "cooldown.json", {"cooldown_until": _stamp(now) + pool.get("cooldown_seconds", 1800), "reason": "429/quota"})
    cb.record_scoped_outcome(root, f"pool:{pool['name']}", ok=result.ok, quota_exhausted=quota, now=now)
    return {"quota_exhausted": quota, "usage": parse_usage(text)}


def summarize_usage(results):
    totals = {}
    for result in results:
        path = result.attempt_dir / "events.jsonl"
        for key, value in parse_usage(path.read_text(encoding="utf-8")).items():
            totals[key] = totals.get(key, 0) + value
    return totals
