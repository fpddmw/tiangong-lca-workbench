#!/usr/bin/env python3
"""Offline transactional commit bridge integrating cow_sandbox H_t = Hash(Delta D_t, S_t, E_t) & 6-state terminal outcomes."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

METHOD_WB_ROOT = Path(__file__).resolve().parent.parent
ICML_REPO_ROOT = METHOD_WB_ROOT.parent.parent
EXPERIMENTS_DIR = ICML_REPO_ROOT / "experiments"
for _p in (str(METHOD_WB_ROOT), str(METHOD_WB_ROOT / "bin"), str(EXPERIMENTS_DIR), str(ICML_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.append(_p)

import dataset_checks.references  # noqa: E402,F401  # pre-load from method_workbench/bin
from experiments.lci_bench.schemas import entity_key_str, parse_entity_key_str  # noqa: E402
from experiments.lci_bench.store import extract_dataset_summary  # noqa: E402
from experiments.sandbox_store.cow_sandbox import (  # noqa: E402
    CommitRejectedError,
    atomic_commit_changeset,
    compute_state_commit_hash,
)

# Ensure method_workbench/bin stays ahead of ICML_REPO_ROOT/bin after cow_sandbox import
_root_bin = str(ICML_REPO_ROOT / "bin")
while _root_bin in sys.path:
    sys.path.remove(_root_bin)
for _pin in (str(METHOD_WB_ROOT), str(METHOD_WB_ROOT / "bin")):
    if _pin in sys.path:
        sys.path.remove(_pin)
    sys.path.insert(0, _pin)

MAX_REVIEW_ROUNDS = 2
TERMINAL_STATUSES: tuple[str, ...] = (
    "built",
    "updated",
    "abstained_unidentifiable",
    "unresolved_gate_blocked",
    "budget_exhausted",
    "infra_failed",
)
TERMINAL_STATUS_SET: frozenset[str] = frozenset(TERMINAL_STATUSES)


def enforce_terminal_status(
    *,
    review_round: int,
    verdict: str,
    blocking_findings: list[Any] | None = None,
    requested_status: str | None = None,
    budget_exhausted: bool = False,
    infra_failed: bool = False,
) -> str:
    """Enforce strict 6-state terminal outcome rules and round-2 unresolved gate refusal.

    Round-2 unresolved blocking findings MUST refuse commit and resolve to
    `unresolved_gate_blocked`; attempting to spoof them as `abstained_unidentifiable`
    (or `built`/`updated`) raises `ValueError`.
    """
    if requested_status is not None and requested_status not in TERMINAL_STATUS_SET:
        raise ValueError(f"Unsupported terminal status {requested_status!r}; expected one of {TERMINAL_STATUSES}.")
    if infra_failed:
        return "infra_failed"
    if budget_exhausted:
        return "budget_exhausted"

    has_unresolved = (verdict != "pass") or bool(blocking_findings)
    if review_round >= MAX_REVIEW_ROUNDS and has_unresolved:
        if requested_status in ("abstained_unidentifiable", "built", "updated"):
            raise ValueError(
                f"Round-{review_round} unresolved blocking findings cannot be spoofed as {requested_status!r}; "
                "must refuse commit and resolve to 'unresolved_gate_blocked'."
            )
        return "unresolved_gate_blocked"

    if requested_status is not None:
        if requested_status in ("built", "updated") and has_unresolved:
            raise ValueError(f"Cannot resolve to {requested_status!r} while verdict={verdict!r} has unresolved findings.")
        return requested_status
    if has_unresolved:
        return "unresolved_gate_blocked"
    return "built"


def extract_dependency_state(
    sandbox_db_dir: Path,
    staged_records: Any,
) -> dict[str, dict[str, Any]]:
    """Collect exact S_t = {key: {sha256, forbid_newer_versions}} referenced by Delta D_t from live D_{t-1}."""
    sandbox_db_dir = Path(sandbox_db_dir).resolve()
    db_path = sandbox_db_dir / "lci_store.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"Sandbox SQLite DB missing: {db_path}")

    payloads: list[dict[str, Any]] = []
    if isinstance(staged_records, Path):
        p = staged_records.resolve()
        paths = sorted(p.rglob("*.json")) if p.is_dir() else [p]
        for fp in paths:
            payloads.append(json.loads(fp.read_text(encoding="utf-8")))
    elif isinstance(staged_records, dict):
        if any(k in staged_records for k in ("processDataSet", "flowDataSet", "lifeCycleModelDataSet", "sourceDataSet", "contactDataSet")):
            payloads.append(staged_records)
        else:
            for val in staged_records.values():
                payloads.append(json.loads(Path(val).read_text(encoding="utf-8")) if isinstance(val, Path) else val)
    elif isinstance(staged_records, (list, tuple)):
        for elem in staged_records:
            payloads.append(json.loads(Path(elem).read_text(encoding="utf-8")) if isinstance(elem, Path) else elem)
    else:
        raise TypeError("staged_records must be a Path, dict, or sequence")

    staged_keys: set[str] = set()
    ref_keys: set[str] = set()
    for doc in payloads:
        summary = extract_dataset_summary(doc)
        staged_keys.add(summary["key"])
        for edge in summary.get("outgoing_refs") or ():
            ref_keys.add(edge["target_key"])

    external_refs = sorted(ref_keys - staged_keys)
    dep_state: dict[str, dict[str, Any]] = {}
    if not external_refs:
        return dep_state

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        for dkey in external_refs:
            row = conn.execute(
                "SELECT payload_sha256 FROM entities WHERE key = ?",
                (dkey,),
            ).fetchone()
            if row is not None:
                dep_state[dkey] = {
                    "sha256": row["payload_sha256"],
                    "forbid_newer_versions": True,
                }
    finally:
        conn.close()
    return dep_state


def compute_ht_for_changeset(
    sandbox_db_dir: Path,
    staged_records: Any,
    evidence_snapshot_id: str | dict[str, Any],
    *,
    dependency_refs: dict[str, Any] | None = None,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Compute H_t = Hash(Delta D_t, S_t, E_t) and return (H_t, S_t)."""
    deps = dependency_refs if dependency_refs is not None else extract_dependency_state(sandbox_db_dir, staged_records)
    ht = compute_state_commit_hash(staged_records, deps, evidence_snapshot_id)
    return ht, deps


def commit_with_gates(
    sandbox_db_dir: Path,
    staged_records: Any,
    evidence_snapshot_id: str | dict[str, Any],
    *,
    review_verdict: dict[str, Any],
    review_round: int = 1,
    dependency_refs: dict[str, Any] | None = None,
    expected_commit_hash: str | None = None,
    requested_terminal_status: str | None = None,
    is_revision: bool = False,
) -> dict[str, Any]:
    """Verify review gate + round limit + H_t = Hash(Delta D_t, S_t, E_t) and atomically commit via cow_sandbox."""
    verdict = str(review_verdict.get("verdict") or "needs_revision").strip().lower()
    blocking = list(review_verdict.get("blocking_findings") or [])

    if review_round > MAX_REVIEW_ROUNDS:
        if requested_terminal_status in ("abstained_unidentifiable", "built", "updated"):
            raise ValueError(
                f"Review round {review_round} exceeds MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}; "
                f"cannot spoof as {requested_terminal_status!r}."
            )
        return {
            "committed": False,
            "terminal_status": "unresolved_gate_blocked",
            "error_code": "MAX_REVIEW_ROUNDS_EXCEEDED",
            "reason": f"Exceeded MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}.",
            "review_round": review_round,
        }

    default_ok_status = "updated" if is_revision else "built"
    if verdict != "pass" or blocking:
        terminal_status = enforce_terminal_status(
            review_round=review_round,
            verdict=verdict,
            blocking_findings=blocking,
            requested_status=requested_terminal_status,
        )
        return {
            "committed": False,
            "terminal_status": terminal_status,
            "error_code": "REVIEW_GATE_BLOCKED",
            "reason": f"Review verdict={verdict!r} with {len(blocking)} blocking finding(s).",
            "blocking_findings": blocking,
            "review_round": review_round,
        }

    target_status = enforce_terminal_status(
        review_round=review_round,
        verdict=verdict,
        blocking_findings=blocking,
        requested_status=requested_terminal_status or default_ok_status,
    )

    deps = dependency_refs if dependency_refs is not None else extract_dependency_state(sandbox_db_dir, staged_records)
    result = atomic_commit_changeset(
        sandbox_db_dir,
        staged_records,
        deps,
        evidence_snapshot_id,
        expected_commit_hash=expected_commit_hash,
        raise_on_error=False,
    )
    if not result.get("committed"):
        return {
            **result,
            "terminal_status": "unresolved_gate_blocked",
            "review_round": review_round,
        }
    return {
        **result,
        "terminal_status": target_status,
        "dependency_refs": deps,
        "review_round": review_round,
    }


__all__ = [
    "CommitRejectedError",
    "MAX_REVIEW_ROUNDS",
    "TERMINAL_STATUSES",
    "TERMINAL_STATUS_SET",
    "commit_with_gates",
    "compute_ht_for_changeset",
    "enforce_terminal_status",
    "extract_dependency_state",
]
