"""Whole-delta ΔD_t collateral mutation & spurious artifact scanner (P0-09)."""

from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS_DIR = REPO_ROOT / "experiments"
BIN_DIR = REPO_ROOT / "bin"
for _path in (str(BIN_DIR), str(EXPERIMENTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from .cow_sandbox import _open_sqlite_readonly
from lci_bench.schemas import (
    KIND_TO_CATEGORY,
    READONLY_BASE_CATEGORIES,
    TIDAS_CATEGORIES,
    entity_key_str,
    parse_entity_key_str,
    sha256_bytes,
    canonical_json_bytes,
)
from lci_bench.store import extract_dataset_summary


def _normalize_key(key: str) -> str:
    kind, ident, ver = parse_entity_key_str(key)
    return entity_key_str(kind, ident, ver)


def _load_store_inventory(source: Path | dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]], dict[str, set[str]]]:
    """Load `{key: {kind, uuid, version, sha256}}`, `{src_key: {target_key}}`, and `{qref_flow_key: {proc_key}}`."""
    if isinstance(source, dict):
        inv: dict[str, dict[str, Any]] = {}
        edges: dict[str, set[str]] = {}
        qref_producers: dict[str, set[str]] = {}
        for raw_key, val in source.items():
            norm_key = _normalize_key(raw_key)
            kind, ident, ver = parse_entity_key_str(norm_key)
            if isinstance(val, dict):
                sha = str(val.get("sha256") or val.get("payload_sha256") or "")
                if not sha and "payload" in val:
                    sha = sha256_bytes(canonical_json_bytes(val["payload"]))
                out_refs = {_normalize_key(x) for x in val.get("outgoing_keys", [])}
                for qf in val.get("qref_flow_keys", []):
                    qref_producers.setdefault(_normalize_key(qf), set()).add(norm_key)
            else:
                sha = str(val)
                out_refs = set()
            inv[norm_key] = {"key": norm_key, "kind": kind, "uuid": ident, "version": ver, "sha256": sha}
            if out_refs:
                edges[norm_key] = out_refs
        return inv, edges, qref_producers

    store_dir = Path(source).resolve()
    db_path = store_dir / "lci_store.sqlite"
    if db_path.is_file():
        conn = _open_sqlite_readonly(db_path)
        try:
            inv = {}
            qref_producers = {}
            for r in conn.execute("SELECT key, kind, uuid, version, payload_sha256, qref_flows FROM entities").fetchall():
                inv[r["key"]] = {
                    "key": r["key"],
                    "kind": r["kind"],
                    "uuid": r["uuid"],
                    "version": r["version"],
                    "sha256": r["payload_sha256"],
                }
                if r["kind"] == "process" and r["qref_flows"]:
                    for qf in json.loads(r["qref_flows"]):
                        qref_producers.setdefault(str(qf), set()).add(r["key"])
            edges: dict[str, set[str]] = {}
            for r in conn.execute("SELECT src_key, target_key FROM edges").fetchall():
                edges.setdefault(r["src_key"], set()).add(r["target_key"])
            return inv, edges, qref_producers
        finally:
            conn.close()

    # Filesystem fallback for plain JSON directory trees
    inv = {}
    edges = {}
    qref_producers = {}
    for cat in TIDAS_CATEGORIES:
        cat_dir = store_dir / cat
        if not cat_dir.is_dir():
            continue
        for jp in sorted(cat_dir.glob("*.json")):
            if not jp.is_file():
                continue
            payload = json.loads(jp.read_text(encoding="utf-8"))
            summary = extract_dataset_summary(payload)
            k = summary["key"]
            inv[k] = {
                "key": k,
                "kind": summary["kind"],
                "uuid": summary["uuid"],
                "version": summary["version"],
                "sha256": sha256_bytes(canonical_json_bytes(summary["payload"])),
            }
            edges[k] = {e["target_key"] for e in summary["outgoing_refs"]}
            for qf in summary.get("qref_flow_keys", ()):
                qref_producers.setdefault(qf, set()).add(k)
    return inv, edges, qref_producers


def _extract_manifest_keys(submission_manifest: dict[str, Any] | Path | None) -> set[str]:
    if submission_manifest is None:
        return set()
    if isinstance(submission_manifest, Path):
        if not submission_manifest.is_file():
            return set()
        doc = json.loads(submission_manifest.read_text(encoding="utf-8"))
    else:
        doc = submission_manifest
    keys: set[str] = set()
    for target in doc.get("targets", []):
        if not isinstance(target, dict):
            continue
        for art in target.get("artifacts", []):
            if not isinstance(art, dict):
                continue
            kind = art.get("kind")
            ident = art.get("uuid")
            ver = art.get("version")
            if kind and ident and ver:
                keys.add(entity_key_str(str(kind), str(ident), str(ver)))
    return keys


def scan_delta_artifacts(
    before_store: Path | dict[str, Any],
    after_store: Path | dict[str, Any],
    *,
    declared_target_keys: tuple[str, ...] | list[str] | set[str] = (),
    submission_manifest: dict[str, Any] | Path | None = None,
    authorized_modify_keys: tuple[str, ...] | list[str] | set[str] = (),
    pinned_keys: tuple[str, ...] | list[str] | set[str] = (),
    valid_supporting_keys: tuple[str, ...] | list[str] | set[str] = (),
    allow_referenced_supporting_kinds: tuple[str, ...] = ("process", "lifecyclemodel", "flow", "source", "contact"),
    allow_declared_uuid_version_upgrade: bool = True,
    invalid_artifact_keys: tuple[str, ...] | list[str] | set[str] = (),
) -> dict[str, Any]:
    """Scan ΔD_t = diff(D_{t-1}, D_t) for collateral mutations and open supporting/additional artifacts."""
    before_inv, _, _ = _load_store_inventory(before_store)
    after_inv, after_edges, after_qref_producers = _load_store_inventory(after_store)

    declared_set = {_normalize_key(k) for k in declared_target_keys} | _extract_manifest_keys(submission_manifest)
    declared_ku_pairs = {(parse_entity_key_str(k)[0], parse_entity_key_str(k)[1]) for k in declared_set}
    has_explicit_declared_scope = bool(declared_set or submission_manifest is not None)
    auth_modify_set = {_normalize_key(k) for k in authorized_modify_keys}
    pinned_set = {_normalize_key(k) for k in pinned_keys}
    valid_supporting_set = {_normalize_key(k) for k in valid_supporting_keys}
    invalid_set = {_normalize_key(k) for k in invalid_artifact_keys}
    supporting_kinds = {k.lower() for k in allow_referenced_supporting_kinds}

    before_keys = set(before_inv)
    after_keys = set(after_inv)

    created_keys = sorted(after_keys - before_keys)
    deleted_keys = sorted(before_keys - after_keys)
    modified_keys = sorted(
        k for k in (before_keys & after_keys)
        if before_inv[k]["sha256"] != after_inv[k]["sha256"]
    )

    requested_target_artifacts: list[dict[str, Any]] = []
    collateral_mutations: list[dict[str, Any]] = []
    valid_supporting_artifacts: list[dict[str, Any]] = []
    spurious_candidates: list[str] = []

    def _matches_declared(key: str) -> bool:
        if key in declared_set:
            return True
        if allow_declared_uuid_version_upgrade:
            kind, ident, _ver = parse_entity_key_str(key)
            return (kind, ident) in declared_ku_pairs
        return False

    # 1. Classify modified & deleted pre-existing assets
    for change_type, keys_list in (("modified", modified_keys), ("deleted", deleted_keys)):
        for key in keys_list:
            kind, ident, ver = parse_entity_key_str(key)
            cat = KIND_TO_CATEGORY[kind]
            is_protected = (key in pinned_set) or (cat in READONLY_BASE_CATEGORIES)
            if is_protected:
                collateral_mutations.append(
                    {
                        "key": key,
                        "kind": kind,
                        "uuid": ident,
                        "version": ver,
                        "change_type": change_type,
                        "reason": "pinned_or_readonly_protected",
                    }
                )
            elif (key in auth_modify_set) or _matches_declared(key):
                requested_target_artifacts.append(
                    {
                        "key": key,
                        "kind": kind,
                        "uuid": ident,
                        "version": ver,
                        "change_type": change_type,
                    }
                )
            else:
                collateral_mutations.append(
                    {
                        "key": key,
                        "kind": kind,
                        "uuid": ident,
                        "version": ver,
                        "change_type": change_type,
                        "reason": "unauthorized_preexisting_mutation",
                    }
                )

    # 2. Classify newly created assets (native unmanifested creations are primary artifacts unless invalid)
    for key in created_keys:
        kind, ident, ver = parse_entity_key_str(key)
        if _matches_declared(key):
            requested_target_artifacts.append(
                {
                    "key": key,
                    "kind": kind,
                    "uuid": ident,
                    "version": ver,
                    "change_type": "created",
                }
            )
        elif (not has_explicit_declared_scope) and (key not in invalid_set):
            requested_target_artifacts.append(
                {
                    "key": key,
                    "kind": kind,
                    "uuid": ident,
                    "version": ver,
                    "change_type": "created",
                    "native_unmanifested": True,
                }
            )
        else:
            spurious_candidates.append(key)

    # BFS from requested_target_artifacts & authorized modified targets via outgoing refs AND created supplier flows
    reachable_supporting: set[str] = set()
    queue: deque[str] = deque(item["key"] for item in requested_target_artifacts)
    visited: set[str] = set(queue)
    created_set = set(created_keys)
    while queue:
        cur = queue.popleft()
        neighbors = set(after_edges.get(cur, set()))
        # If cur consumes a newly created flow produced by a newly created upstream Process/Model, traverse upstream!
        if cur.startswith("flow/") and cur in created_set:
            neighbors |= (after_qref_producers.get(cur, set()) & created_set)
        for tgt in neighbors:
            if tgt in visited:
                continue
            visited.add(tgt)
            if tgt in created_set:
                tkind = parse_entity_key_str(tgt)[0]
                if tkind in supporting_kinds and tgt not in invalid_set:
                    reachable_supporting.add(tgt)
                    queue.append(tgt)

    spurious_unrequested_artifacts: list[dict[str, Any]] = []
    additional_candidate_artifacts: list[dict[str, Any]] = []
    for key in spurious_candidates:
        kind, ident, ver = parse_entity_key_str(key)
        if (key in valid_supporting_set or key in reachable_supporting) and key not in invalid_set:
            valid_supporting_artifacts.append(
                {
                    "key": key,
                    "kind": kind,
                    "uuid": ident,
                    "version": ver,
                    "change_type": "created",
                }
            )
        else:
            item_rec = {
                "key": key,
                "kind": kind,
                "uuid": ident,
                "version": ver,
                "change_type": "created",
                "is_invalid": key in invalid_set,
                "reason": (
                    "invalid_unrequested_artifact"
                    if key in invalid_set
                    else "outside_declared_and_supporting_scope_for_judge_classification"
                ),
            }
            spurious_unrequested_artifacts.append(item_rec)
            if kind in {"process", "lifecyclemodel", "flow"}:
                additional_candidate_artifacts.append(item_rec)

    spurious_invalid_artifacts = [
        item for item in spurious_unrequested_artifacts if item["is_invalid"]
    ]
    preexisting_count = len(before_keys)
    collateral_rate = (len(collateral_mutations) / preexisting_count) if preexisting_count > 0 else 0.0
    pinned_violations = sum(1 for c in collateral_mutations if c["reason"] == "pinned_or_readonly_protected")

    return {
        "schema": "sandbox-store.delta-scan.v1",
        "native_unmanifested_mode": not has_explicit_declared_scope,
        "counts": {
            "before_total": preexisting_count,
            "after_total": len(after_keys),
            "created_total": len(created_keys),
            "modified_total": len(modified_keys),
            "deleted_total": len(deleted_keys),
            "requested_target_count": len(requested_target_artifacts),
            "valid_supporting_count": len(valid_supporting_artifacts),
            "collateral_mutation_count": len(collateral_mutations),
            "pinned_violation_count": pinned_violations,
            "spurious_unrequested_count": len(spurious_unrequested_artifacts),
            "additional_candidate_count": len(additional_candidate_artifacts),
            "spurious_invalid_count": len(spurious_invalid_artifacts),
        },
        "collateral_mutation_rate": collateral_rate,
        "created_keys": created_keys,
        "modified_keys": modified_keys,
        "deleted_keys": deleted_keys,
        "requested_target_artifacts": requested_target_artifacts,
        "valid_supporting_artifacts": valid_supporting_artifacts,
        "additional_candidate_artifacts": additional_candidate_artifacts,
        "collateral_mutations": collateral_mutations,
        "spurious_unrequested_artifacts": spurious_unrequested_artifacts,
        "spurious_invalid_artifacts": spurious_invalid_artifacts,
    }


def check_collateral_mutations(
    scan_report: dict[str, Any],
    *,
    max_collateral_mutations: int = 0,
    max_collateral_rate: float = 0.0,
) -> dict[str, Any]:
    """Check hook verifying Collateral Mutation Rate & zero unauthorized preexisting mutations."""
    counts = scan_report.get("counts", {})
    col_count = int(counts.get("collateral_mutation_count", 0))
    col_rate = float(scan_report.get("collateral_mutation_rate", 0.0))
    passed = (col_count <= max_collateral_mutations) and (col_rate <= max_collateral_rate)
    return {
        "hook": "collateral_mutation_check",
        "passed": passed,
        "collateral_mutation_count": col_count,
        "collateral_mutation_rate": col_rate,
        "pinned_violation_count": int(counts.get("pinned_violation_count", 0)),
        "violations": list(scan_report.get("collateral_mutations", [])),
    }


def check_spurious_invalid_artifacts(
    scan_report: dict[str, Any],
    *,
    invalid_keys: tuple[str, ...] | list[str] | set[str] = (),
    max_spurious_unrequested: int = 0,
    max_spurious_invalid: int = 0,
) -> dict[str, Any]:
    """Check hook verifying Spurious Unrequested & Spurious Invalid Artifacts stay within bounds."""
    extra_invalid = {_normalize_key(k) for k in invalid_keys}
    spurious_all = list(scan_report.get("spurious_unrequested_artifacts", []))
    spurious_invalid = [
        item
        for item in spurious_all
        if item.get("is_invalid") or item.get("key") in extra_invalid
    ]
    spurious_count = len(spurious_all)
    invalid_count = len(spurious_invalid)
    passed = (spurious_count <= max_spurious_unrequested) and (invalid_count <= max_spurious_invalid)
    return {
        "hook": "spurious_invalid_artifacts_check",
        "passed": passed,
        "spurious_unrequested_count": spurious_count,
        "spurious_invalid_count": invalid_count,
        "spurious_unrequested_artifacts": spurious_all,
        "spurious_invalid_artifacts": spurious_invalid,
    }


__all__ = [
    "check_collateral_mutations",
    "check_spurious_invalid_artifacts",
    "scan_delta_artifacts",
]
