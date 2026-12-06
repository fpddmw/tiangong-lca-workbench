#!/usr/bin/env python3
"""Multi-pool compute registry, priority routing, and OS flock slot management."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator

from agent_base import CapabilityUnavailable
from env_run import load_runtime_config, runtime_config_path
import harness_hosts
import ledger
from workspace_files import safe_path

SCHEMA = "tiangong-lca-workbench.worker-pools.v1"
POOLS_REL = Path(".control/worker-pools.local.json")
DEFAULT_PRIORITY = ("grant_api", "subscription", "modelhub_api")
DEFAULT_CONCURRENCY = {
    "devin-acp": 2,
    "dsh-headless": 8,
    "codex-app-server": 4,
    "openai-responses": 6,
    "claude-code-print": 4,
}


class PoolBusy(RuntimeError):
    """All local concurrency slots for a pool are currently occupied."""


def resolve_path(root: Path, value: str | Path) -> Path:
    return safe_path(root, value, must_exist=False)


def normalize_role(role: str) -> str:
    mapping = {
        "author": "executor",
        "executor": "executor",
        "reviewer": "scientific_reviewer",
        "scientific_reviewer": "scientific_reviewer",
    }
    if role not in mapping:
        raise ValueError(f"Unsupported worker role: {role!r}")
    return mapping[role]


def is_auto_eligible(entry: dict[str, Any], tier: str) -> bool:
    cost_model = str(entry.get("cost_model") or "").strip().lower()
    eid = str(entry.get("id") or "").strip().lower()
    profile = str(entry.get("profile") or "").strip().lower()
    backend = str(entry.get("backend") or "").strip().lower()
    paid = (
        tier == "modelhub_api"
        or cost_model == "pay_per_use"
        or "modelhub" in eid
        or "modelhub" in profile
        or "modelhub" in backend
    )
    if paid or entry.get("auto_eligible") is False:
        return False
    return True


def pools_path(root: Path) -> Path:
    return resolve_path(root, POOLS_REL)


def load_pools(root: Path) -> tuple[dict[str, Any], str] | tuple[None, None]:
    root = Path(root).resolve()
    path = pools_path(root)
    if not path.is_file():
        return None, None
    raw = path.read_bytes()
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError(f"Unsupported worker pools schema in {path}")
    raw_pools = doc.get("pools")
    if not isinstance(raw_pools, dict):
        raise ValueError(f"Expected 'pools' object in {path}")
    priority = doc.get("priority_order")
    if priority is None:
        priority = [t for t in DEFAULT_PRIORITY if t in raw_pools] + [t for t in raw_pools if t not in DEFAULT_PRIORITY]
    elif not isinstance(priority, list) or not all(isinstance(t, str) and t.strip() for t in priority):
        raise ValueError(f"'priority_order' must be a list of tier names in {path}")
    for tier, rows in raw_pools.items():
        if not isinstance(rows, list):
            raise ValueError(f"Pool tier '{tier}' must map to a list of entries in {path}")
        for idx, row in enumerate(rows):
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
                raise ValueError(f"Pool entry {tier}[{idx}] requires a non-empty string 'id'")
            if not isinstance(row.get("profile"), str) or not row["profile"].strip():
                raise ValueError(f"Pool entry '{row['id']}' requires a non-empty string 'profile'")
    normalized = {
        "schema": SCHEMA,
        "priority_order": list(dict.fromkeys(priority)),
        "routing_rules": [str(r) for r in (doc.get("routing_rules") or []) if isinstance(r, str) and r.strip()],
        "pools": raw_pools,
    }
    return normalized, hashlib.sha256(raw).hexdigest()


def _pool_limit(root: Path, entry: dict[str, Any], adapter: str | None) -> int:
    if isinstance(entry.get("max_concurrency"), int) and entry["max_concurrency"] > 0:
        return int(entry["max_concurrency"])
    if adapter == "devin-acp":
        try:
            rt = load_runtime_config(root)[0] if runtime_config_path(root).is_file() else {}
            if isinstance(rt.get("devin_max_concurrency"), int) and rt["devin_max_concurrency"] > 0:
                return int(rt["devin_max_concurrency"])
        except (OSError, ValueError):
            pass
    return DEFAULT_CONCURRENCY.get(adapter or "", 4)


def _occupied_slots(root: Path, pool_id: str, limit: int) -> int:
    slot_dir = Path(root).resolve() / ".control" / "pool-slots"
    if not slot_dir.is_dir():
        return 0
    occupied = 0
    for idx in range(limit):
        p = slot_dir / f"{pool_id}.slot.{idx}.lock"
        try:
            fd = os.open(p, os.O_RDONLY | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
        except BlockingIOError:
            occupied += 1
        finally:
            os.close(fd)
    return occupied


@contextmanager
def acquire_pool_slot(root: Path, pool_id: str, limit: int) -> Iterator[int]:
    """Acquire an OS-backed flock slot for pool_id; auto-released on exit or process crash."""
    slot_dir = Path(root).resolve() / ".control" / "pool-slots"
    slot_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(max(1, limit)):
        p = slot_dir / f"{pool_id}.slot.{idx}.lock"
        fd = os.open(p, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
        os.set_inheritable(fd, False)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            continue
        try:
            yield idx
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        return
    raise PoolBusy(f"Pool '{pool_id}' has reached its concurrency limit ({limit}).")


def _profile_meta(root: Path, profile_rel: str) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "ready_roles": [],
        "role_errors": {},
        "host_adapter": None,
        "target_host": None,
        "model": None,
        "effort": None,
        "bound_path": None,
        "bound_sha256": None,
        "raw_sha256": None,
    }
    try:
        resolved = resolve_path(root, profile_rel)
        if not resolved.is_file():
            meta["role_errors"] = {"executor": "Profile file not found", "scientific_reviewer": "Profile file not found"}
            return meta
        meta["raw_sha256"] = hashlib.sha256(resolved.read_bytes()).hexdigest()
        raw, digest_val, target = harness_hosts.render_bound_profile(root, resolved)
        meta["bound_path"] = str(target)
        meta["bound_sha256"] = digest_val
    except (OSError, ValueError, RuntimeError) as exc:
        meta["role_errors"] = {"executor": str(exc), "scientific_reviewer": str(exc)}
        return meta

    for role in ("executor", "scientific_reviewer"):
        try:
            cfg = harness_hosts.select_config(root, resolved, raw, role)
            adapter = cfg["host"]["adapter"]
            meta["host_adapter"] = meta["host_adapter"] or adapter
            meta["target_host"] = meta["target_host"] or harness_hosts.ADAPTER_HOSTS.get(adapter)
            meta["model"] = meta["model"] or cfg.get("model")
            meta["effort"] = meta["effort"] or cfg.get("effort")
            cap = harness_hosts.capability(cfg)
            if not cap["enabled"] or not cap["executable_found"]:
                raise CapabilityUnavailable("Host disabled or executable missing")
            meta["ready_roles"].append(role)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            meta["role_errors"][role] = str(exc)
    return meta


def snapshot(root: Path, *, reconcile: bool = False) -> dict[str, Any]:
    root = Path(root).resolve()
    doc, doc_sha = load_pools(root)
    if doc is None:
        return {
            "schema": SCHEMA,
            "status": "not_configured",
            "path": str(POOLS_REL),
            "priority_order": list(DEFAULT_PRIORITY),
            "pools": [],
            "message": "No .control/worker-pools.local.json configured.",
        }

    tiers_ordered = [t for t in doc["priority_order"] if t in doc["pools"]] + [
        t for t in doc["pools"] if t not in doc["priority_order"]
    ]
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    active_by_pool: dict[str, int] = {}
    recent_fail_by_pool: dict[str, int] = {}
    if ledger.db_path(root).is_file():
        if reconcile:
            ledger.reconcile_dead_runs(root)
        for row in ledger.list_runs(root, statuses=("queued", "running")):
            pid = row.get("pool_id") or ""
            active_by_pool[pid] = active_by_pool.get(pid, 0) + 1
        for row in ledger.list_runs(root, statuses=("failed",)):
            if (row.get("updated_at") or "") >= cutoff:
                pid = row.get("pool_id") or ""
                recent_fail_by_pool[pid] = recent_fail_by_pool.get(pid, 0) + 1

    grouped: list[dict[str, Any]] = []
    for tier in tiers_ordered:
        entries_out: list[dict[str, Any]] = []
        for raw_entry in doc["pools"][tier]:
            eid = raw_entry["id"]
            meta = _profile_meta(root, raw_entry["profile"])
            if "roles" in raw_entry:
                declared = raw_entry["roles"]
                for role_key, alias in (("executor", "author"), ("scientific_reviewer", "reviewer")):
                    if role_key not in declared and alias not in declared:
                        meta["role_errors"][role_key] = "Role not declared for this pool entry"
                        if role_key in meta["ready_roles"]:
                            meta["ready_roles"].remove(role_key)
            limit = _pool_limit(root, raw_entry, meta.get("host_adapter"))
            slots_busy = _occupied_slots(root, eid, limit)
            entries_out.append({
                "id": eid,
                "tier": tier,
                "auto_eligible": is_auto_eligible(raw_entry, tier),
                "profile": raw_entry["profile"],
                "backend": raw_entry.get("backend"),
                "host_adapter": meta.get("host_adapter"),
                "model": raw_entry.get("model") or meta.get("model"),
                "effort": raw_entry.get("effort") or meta.get("effort"),
                "declared_roles": list(raw_entry.get("roles") or ["author", "reviewer"]),
                "ready_roles": meta["ready_roles"],
                **({"role_errors": meta["role_errors"]} if meta["role_errors"] else {}),
                "target_host": meta.get("target_host"),
                "max_concurrency": limit,
                "occupied_slots": slots_busy,
                "active_runs": active_by_pool.get(eid, 0),
                "recent_failures_30m": recent_fail_by_pool.get(eid, 0),
                **({"notes": raw_entry["notes"]} if raw_entry.get("notes") else {}),
            })
        grouped.append({"tier": tier, "entries": entries_out})

    return {
        "schema": SCHEMA,
        "status": "configured",
        "path": str(POOLS_REL),
        "sha256": doc_sha,
        "priority_order": tiers_ordered,
        "routing_rules": doc["routing_rules"],
        "pools": grouped,
    }


def select_candidates(
    root: Path,
    role: str,
    requested: str = "auto",
    *,
    exclude_pools: tuple[str, ...] | list[str] = (),
) -> list[dict[str, Any]]:
    """Return ordered list of ready pool entries matching role and selector."""
    canonical_role = normalize_role(role)
    snap = snapshot(root)
    if snap["status"] != "configured":
        raise ValueError("No .control/worker-pools.local.json is configured on this workspace.")
    excluded = set(exclude_pools)
    flat = [entry for group in snap["pools"] for entry in group["entries"]]

    exact = next((e for e in flat if e["id"] == requested), None)
    if exact is not None:
        if exact["id"] in excluded:
            raise ValueError(f"Pool '{requested}' was excluded.")
        if canonical_role not in exact["ready_roles"]:
            reason = (exact.get("role_errors") or {}).get(canonical_role, "role unavailable")
            raise ValueError(f"Pool entry '{requested}' is not ready for {canonical_role}: {reason}")
        return [exact]

    if requested == "auto":
        tiers = snap["priority_order"]
        allow_paid = False
    elif any(g["tier"] == requested for g in snap["pools"]):
        tiers = [requested]
        allow_paid = (requested == "modelhub_api")
    else:
        known = ", ".join([*snap["priority_order"], *(e["id"] for e in flat)])
        raise ValueError(f"Unknown pool selector '{requested}'. Available: auto, {known}")

    candidates = [
        e for t in tiers for g in snap["pools"] if g["tier"] == t for e in g["entries"]
        if e["id"] not in excluded
        and (allow_paid or e.get("auto_eligible") is True)
        and canonical_role in e["ready_roles"]
    ]
    if not candidates:
        raise ValueError(
            f"No eligible ready pool entry for role {canonical_role} (selector={requested!r})."
        )
    # Sort within allowed tier priority: available capacity + 0 recent failures first, while preserving tier order.
    tier_rank = {t: i for i, t in enumerate(tiers)}
    candidates.sort(
        key=lambda e: (
            1 if e["occupied_slots"] >= e["max_concurrency"] else 0,
            tier_rank.get(e["tier"], 99),
            e["recent_failures_30m"],
            e["occupied_slots"],
        )
    )
    return candidates
