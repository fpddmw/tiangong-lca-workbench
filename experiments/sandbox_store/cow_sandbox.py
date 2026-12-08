"""APFS Copy-on-Write (`cp -cR`) sandbox lifecycle, 5-channel rollback, and H_t atomic commits."""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS_DIR = REPO_ROOT / "experiments"
BIN_DIR = REPO_ROOT / "bin"
for _path in (str(BIN_DIR), str(EXPERIMENTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from dataset_checks.references import REFERENCE_TYPES, UUID, VERSION, nested_references
from lci_bench.schemas import (
    KIND_TO_CATEGORY,
    READONLY_BASE_CATEGORIES,
    TIDAS_CATEGORIES,
    atomic_write_bytes,
    canonical_json_bytes,
    entity_key_str,
    parse_entity_key_str,
    sha256_bytes,
    sha256_file,
)
from lci_bench.store import extract_dataset_summary

from .materialize_base import Sanitizer


class IntegrityError(RuntimeError):
    """Raised when an immutable base snapshot fails ROOT_SHA256 verification."""


class CommitRejectedError(RuntimeError):
    """Raised when an atomic commit is rejected due to dependency drift, hash mismatch, or rollback."""


def _make_writable_tree(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, _dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_file() and not fp.is_symlink():
                os.chmod(fp, 0o644)


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    if os.access(db_path, os.W_OK) and os.access(db_path.parent, os.W_OK):
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA query_only=ON")
    else:
        conn = sqlite3.connect(f"file:{db_path}?immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _open_sqlite_rw(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def verify_base_integrity(base_dir: Path, *, raise_on_error: bool = False) -> dict[str, Any]:
    """Verify every file and aggregate root digest in *base_dir* against `ROOT_SHA256.json`."""
    base_dir = Path(base_dir).resolve()
    root_manifest_path = base_dir / "ROOT_SHA256.json"
    if not root_manifest_path.is_file():
        res = {
            "ok": False,
            "base_dir": str(base_dir),
            "error": "Missing ROOT_SHA256.json",
            "mismatches": [],
            "missing": ["ROOT_SHA256.json"],
            "extra": [],
            "checked_files": 0,
        }
        if raise_on_error:
            raise IntegrityError(res["error"])
        return res

    doc = json.loads(root_manifest_path.read_text(encoding="utf-8"))
    expected_files = doc.get("files", [])
    expected_map = {str(item["rel_path"]): item for item in expected_files}

    mismatches: list[dict[str, Any]] = []
    missing: list[str] = []
    symlinks: list[str] = []

    for rel_path, meta in sorted(expected_map.items()):
        fp = base_dir / rel_path
        if fp.is_symlink():
            symlinks.append(rel_path)
            continue
        if not fp.is_file():
            missing.append(rel_path)
            continue
        actual_sha = sha256_file(fp)
        if actual_sha != meta["sha256"]:
            mismatches.append(
                {
                    "rel_path": rel_path,
                    "expected_sha256": meta["sha256"],
                    "actual_sha256": actual_sha,
                }
            )

    actual_rel_files = {
        str(p.relative_to(base_dir))
        for p in base_dir.rglob("*")
        if p.is_file() or p.is_symlink()
    }
    extra = sorted(actual_rel_files - set(expected_map) - {"ROOT_SHA256.json"})

    merkle_payload = canonical_json_bytes(
        [{"rel_path": e["rel_path"], "sha256": e["sha256"]} for e in sorted(expected_files, key=lambda x: x["rel_path"])]
    )
    computed_root = sha256_bytes(merkle_payload)
    root_match = computed_root == doc.get("root_sha256")
    if not root_match:
        mismatches.append(
            {
                "rel_path": "ROOT_SHA256.json#root_sha256",
                "expected_sha256": doc.get("root_sha256"),
                "actual_sha256": computed_root,
            }
        )

    ok = not (mismatches or missing or symlinks or extra)
    res = {
        "ok": ok,
        "base_dir": str(base_dir),
        "root_sha256": doc.get("root_sha256"),
        "checked_files": len(expected_map),
        "mismatches": mismatches,
        "missing": missing,
        "symlinks": symlinks,
        "extra": extra,
    }
    if not ok and raise_on_error:
        raise IntegrityError(
            f"Base integrity check failed for {base_dir}: "
            f"mismatches={len(mismatches)}, missing={len(missing)}, symlinks={len(symlinks)}, extra={len(extra)}"
        )
    return res


def _upsert_record_sql(conn: sqlite3.Connection, rec: dict[str, Any], rel_path: str) -> None:
    key = rec["key"]
    cbytes = canonical_json_bytes(rec["payload"])
    payload_json = cbytes.decode("utf-8")
    payload_sha = sha256_bytes(cbytes)
    conn.execute(
        "INSERT OR REPLACE INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            key,
            rec["kind"],
            rec["uuid"],
            rec["version"],
            rec["name_en"],
            rec["name_zh"],
            rec["location"],
            json.dumps(rec["qref_flow_keys"], ensure_ascii=False),
            payload_sha,
            rel_path,
        ),
    )
    conn.execute(
        "INSERT OR REPLACE INTO payloads VALUES (?, ?, ?, ?, ?, ?)",
        (key, rec["kind"], rec["uuid"], rec["version"], payload_sha, payload_json),
    )
    conn.execute("DELETE FROM edges WHERE src_key = ?", (key,))
    for edge in rec["outgoing_refs"]:
        conn.execute(
            "INSERT INTO edges VALUES (?, ?, ?)",
            (key, edge["target_key"], edge["pointer"]),
        )
    conn.execute("DELETE FROM entities_fts WHERE key = ?", (key,))
    search_blob = " ".join(
        p for p in (rec["uuid"], rec["name_en"], rec["name_zh"], rec["location"], rec["comment"]) if p
    )
    conn.execute("INSERT INTO entities_fts VALUES (?, ?, ?)", (key, rec["kind"], search_blob))


def _delete_key_sql(conn: sqlite3.Connection, key: str, sandbox_dir: Path) -> bool:
    row = conn.execute("SELECT rel_path FROM entities WHERE key = ?", (key,)).fetchone()
    if row is None:
        return False
    rel_path = row["rel_path"]
    conn.execute("DELETE FROM entities WHERE key = ?", (key,))
    conn.execute("DELETE FROM payloads WHERE key = ?", (key,))
    conn.execute("DELETE FROM edges WHERE src_key = ?", (key,))
    conn.execute("DELETE FROM entities_fts WHERE key = ?", (key,))
    disk_file = sandbox_dir / rel_path
    if disk_file.is_file():
        disk_file.unlink()
    return True


def _prune_dangling_preceding_refs(obj: Any, conn: sqlite3.Connection) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k == "common:referenceToPrecedingDataSetVersion":
                items = v if isinstance(v, list) else [v]
                kept = []
                for item in items:
                    if isinstance(item, dict):
                        rk = REFERENCE_TYPES.get(str(item.get("@type") or "").casefold())
                        rid, rver = item.get("@refObjectId"), item.get("@version")
                        if rk and isinstance(rid, str) and isinstance(rver, str):
                            tkey = entity_key_str(rk, rid, rver)
                            exists = conn.execute("SELECT 1 FROM entities WHERE key = ?", (tkey,)).fetchone()
                            if exists is not None:
                                kept.append(item)
                if kept:
                    out[k] = kept if isinstance(v, list) else kept[0]
                continue
            out[k] = _prune_dangling_preceding_refs(v, conn)
        return out
    if isinstance(obj, list):
        return [_prune_dangling_preceding_refs(x, conn) for x in obj]
    return obj


def _scrub_patterns(obj: Any, regexes: list[re.Pattern[str]], replacement: str) -> tuple[Any, bool]:
    if isinstance(obj, dict):
        changed = False
        out: dict[str, Any] = {}
        for k, v in obj.items():
            nv, ch = _scrub_patterns(v, regexes, replacement)
            out[k] = nv
            changed = changed or ch
        return out, changed
    if isinstance(obj, list):
        changed = False
        out_list = []
        for item in obj:
            nv, ch = _scrub_patterns(item, regexes, replacement)
            out_list.append(nv)
            changed = changed or ch
        return out_list, changed
    if isinstance(obj, str):
        new_s = obj
        for pat in regexes:
            new_s = pat.sub(replacement, new_s)
        return new_s, (new_s != obj)
    return obj, False


def _normalize_key_spec(spec: str | dict[str, Any]) -> str:
    if isinstance(spec, str):
        kind, ident, ver = parse_entity_key_str(spec)
        return entity_key_str(kind, ident, ver)
    kind = str(spec["kind"]).lower()
    ident = str(spec["uuid"]).lower()
    ver = str(spec["version"])
    return entity_key_str(kind, ident, ver)


def normalize_rollback_spec(
    rollback_spec: dict[str, Any],
    *,
    stage_id: str | None = None,
) -> dict[str, Any]:
    """Translate nested pilot `d0_rollback_spec.json` (`rollback_channels` + `stage_overlays`) into flat channels."""
    if not isinstance(rollback_spec, dict):
        return {}
    if "rollback_channels" not in rollback_spec and "stage_overlays" not in rollback_spec:
        return dict(rollback_spec)

    out: dict[str, Any] = {
        "ch1_remove_target_versions": list(rollback_spec.get("ch1_remove_target_versions") or rollback_spec.get("remove_target_versions") or []),
        "ch2_remove_equivalent_processes": list(rollback_spec.get("ch2_remove_equivalent_processes") or rollback_spec.get("remove_equivalent_processes") or []),
        "ch3_remove_derived_models": list(rollback_spec.get("ch3_remove_derived_models") or rollback_spec.get("remove_derived_models") or []),
        "ch4_remove_spoiler_annotations": dict(rollback_spec.get("ch4_remove_spoiler_annotations") or rollback_spec.get("scrub_spoiler_annotations") or {}),
        "ch5_restore_pre_revision_payloads": list(rollback_spec.get("ch5_restore_pre_revision_payloads") or rollback_spec.get("restore_pre_revision_payloads") or []),
        "prune_dangling_preceding_refs": rollback_spec.get("prune_dangling_preceding_refs", True),
    }
    rc = rollback_spec.get("rollback_channels") or {}
    stage_overlays = rollback_spec.get("stage_overlays") or {}
    if stage_id and stage_id in stage_overlays:
        ov = stage_overlays[stage_id]
        out["ch1_remove_target_versions"].extend(ov.get("remove_process_versions") or [])
    else:
        ch1 = rc.get("ch1_same_uuid_versions") or {}
        if "remove_process_versions" in ch1:
            out["ch1_remove_target_versions"].extend(ch1.get("remove_process_versions") or [])
        elif stage_overlays:
            first_stage = sorted(stage_overlays)[0]
            out["ch1_remove_target_versions"].extend(stage_overlays[first_stage].get("remove_process_versions") or [])

    ch2 = rc.get("ch2_different_uuid_equivalents") or {}
    out["ch2_remove_equivalent_processes"].extend(ch2.get("removed_post_task_duplicates") or [])

    ch3 = rc.get("ch3_derived_lifecycle_models") or {}
    out["ch3_remove_derived_models"].extend(ch3.get("removed_model_versions") or [])

    ch4 = rc.get("ch4_comment_and_source_backrefs") or {}
    base_sanitized_regexes = {r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"}
    raw_regexes = [r for r in (ch4.get("scrub_regexes") or []) if r not in base_sanitized_regexes]
    if raw_regexes and not out["ch4_remove_spoiler_annotations"].get("patterns"):
        out["ch4_remove_spoiler_annotations"]["patterns"] = raw_regexes

    return out


def apply_five_channel_rollback(
    sandbox_dir: Path,
    rollback_spec: dict[str, Any],
    *,
    stage_id: str | None = None,
) -> dict[str, Any]:
    """Apply deterministic 5-channel temporal rollback inside a writable CoW sandbox."""
    rollback_spec = normalize_rollback_spec(rollback_spec, stage_id=stage_id)
    sandbox_dir = Path(sandbox_dir).resolve()
    db_path = sandbox_dir / "lci_store.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"Sandbox SQLite DB missing: {db_path}")

    stats: dict[str, Any] = {
        "ch1_removed": [],
        "ch2_removed": [],
        "ch3_removed": [],
        "ch4_removed_sources": [],
        "ch4_scrubbed_entities": [],
        "ch5_restored_keys": [],
        "ch5_replaced_keys": [],
    }

    conn = _open_sqlite_rw(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Channel 1: Remove post-task target versions
        ch1_items = rollback_spec.get("ch1_remove_target_versions") or rollback_spec.get("remove_target_versions") or []
        for item in ch1_items:
            key = _normalize_key_spec(item)
            if _delete_key_sql(conn, key, sandbox_dir):
                stats["ch1_removed"].append(key)

        # Channel 2: Remove different-UUID scientifically equivalent post-task processes
        ch2_items = (
            rollback_spec.get("ch2_remove_equivalent_processes")
            or rollback_spec.get("remove_equivalent_processes")
            or []
        )
        for item in ch2_items:
            if isinstance(item, str) and "/" not in item and "@" not in item and UUID.fullmatch(item):
                rows = conn.execute(
                    "SELECT key FROM entities WHERE kind = 'process' AND uuid = ?",
                    (item.lower(),),
                ).fetchall()
                for r in rows:
                    if _delete_key_sql(conn, r["key"], sandbox_dir):
                        stats["ch2_removed"].append(r["key"])
            else:
                key = _normalize_key_spec(item)
                if _delete_key_sql(conn, key, sandbox_dir):
                    stats["ch2_removed"].append(key)

        # Channel 3: Remove derived lifecycle models / resulting processes
        ch3_items = rollback_spec.get("ch3_remove_derived_models") or rollback_spec.get("remove_derived_models") or []
        for item in ch3_items:
            key = _normalize_key_spec(item)
            if _delete_key_sql(conn, key, sandbox_dir):
                stats["ch3_removed"].append(key)

        # Channel 4: Remove spoiler annotations / spoiler sources / post-task text clues
        ch4 = (
            rollback_spec.get("ch4_remove_spoiler_annotations")
            or rollback_spec.get("scrub_spoiler_annotations")
            or {}
        )
        if isinstance(ch4, dict) and ch4:
            for skey_raw in ch4.get("remove_source_keys", []):
                skey = _normalize_key_spec(skey_raw)
                if _delete_key_sql(conn, skey, sandbox_dir):
                    stats["ch4_removed_sources"].append(skey)
            patterns = [re.compile(p, re.IGNORECASE) for p in ch4.get("patterns", [])]
            replacement = str(ch4.get("replacement", "[REDACTED_SPOILER]"))
            if patterns:
                target_keys = ch4.get("target_keys")
                if target_keys:
                    norm_targets = [_normalize_key_spec(t) for t in target_keys]
                    placeholders = ",".join("?" for _ in norm_targets)
                    rows = conn.execute(
                        f"SELECT p.key, p.payload_json, e.rel_path FROM payloads p "
                        f"JOIN entities e ON p.key = e.key WHERE p.key IN ({placeholders})",
                        norm_targets,
                    ).fetchall()
                else:
                    # Scan process/flow/lifecyclemodel/source payloads via fast SQL LIKE prefilter if literal or full scan
                    rows = conn.execute(
                        "SELECT p.key, p.payload_json, e.rel_path FROM payloads p JOIN entities e ON p.key = e.key"
                    ).fetchall()
                for r in rows:
                    raw_text = r["payload_json"]
                    if not any(pat.search(raw_text) for pat in patterns):
                        continue
                    obj = json.loads(raw_text)
                    cleaned_obj, changed = _scrub_patterns(obj, patterns, replacement)
                    if changed:
                        rec = extract_dataset_summary(cleaned_obj)
                        _upsert_record_sql(conn, rec, r["rel_path"])
                        disk_file = sandbox_dir / r["rel_path"]
                        if disk_file.is_file():
                            atomic_write_bytes(disk_file, canonical_json_bytes(rec["payload"]))
                        stats["ch4_scrubbed_entities"].append(r["key"])

        # Channel 5: Restore pre-revision payloads (and prune dangling preceding refs across surviving entities)
        ch5_items = (
            rollback_spec.get("ch5_restore_pre_revision_payloads")
            or rollback_spec.get("restore_pre_revision_payloads")
            or []
        )
        sanitizer = Sanitizer()
        prune_preceding = bool(rollback_spec.get("prune_dangling_preceding_refs", True))
        for item in ch5_items:
            if isinstance(item, dict) and "payload" in item:
                payload = item["payload"]
                replace_keys = list(item.get("replace_keys") or [])
                if item.get("replace_key"):
                    replace_keys.append(item["replace_key"])
                replace_same_uuid = bool(item.get("replace_same_uuid", False))
            else:
                payload = item
                replace_keys = []
                replace_same_uuid = False

            cleaned = sanitizer.clean_obj(payload)
            if prune_preceding:
                cleaned = _prune_dangling_preceding_refs(cleaned, conn)
            rec = extract_dataset_summary(cleaned)
            key = rec["key"]
            cat = KIND_TO_CATEGORY[rec["kind"]]
            rel_path = f"{cat}/{rec['uuid']}_{rec['version']}.json"

            for rkey_raw in replace_keys:
                rkey = _normalize_key_spec(rkey_raw)
                if rkey != key and _delete_key_sql(conn, rkey, sandbox_dir):
                    stats["ch5_replaced_keys"].append(rkey)
            if replace_same_uuid:
                rows = conn.execute(
                    "SELECT key FROM entities WHERE kind = ? AND uuid = ? AND key != ?",
                    (rec["kind"], rec["uuid"], key),
                ).fetchall()
                for r in rows:
                    if _delete_key_sql(conn, r["key"], sandbox_dir):
                        stats["ch5_replaced_keys"].append(r["key"])

            _upsert_record_sql(conn, rec, rel_path)
            disk_file = sandbox_dir / rel_path
            if disk_file.parent.is_dir():
                atomic_write_bytes(disk_file, canonical_json_bytes(rec["payload"]))
            stats["ch5_restored_keys"].append(key)

        if prune_preceding:
            # Prune dangling common:referenceToPrecedingDataSetVersion edges on surviving datasets
            dangling_rows = conn.execute(
                "SELECT DISTINCT e.src_key, ent.rel_path, p.payload_json "
                "FROM edges e "
                "JOIN entities ent ON e.src_key = ent.key "
                "JOIN payloads p ON e.src_key = p.key "
                "WHERE e.pointer LIKE '%referenceToPrecedingDataSetVersion%' "
                "AND NOT EXISTS (SELECT 1 FROM entities t WHERE t.key = e.target_key)"
            ).fetchall()
            for r in dangling_rows:
                cleaned_obj = _prune_dangling_preceding_refs(json.loads(r["payload_json"]), conn)
                rec = extract_dataset_summary(cleaned_obj)
                _upsert_record_sql(conn, rec, r["rel_path"])
                disk_file = sandbox_dir / r["rel_path"]
                if disk_file.is_file():
                    atomic_write_bytes(disk_file, canonical_json_bytes(rec["payload"]))

        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
    return stats


def apply_stage_arrival_delta(
    sandbox_dir: Path,
    base_dir: Path,
    rollback_spec: dict[str, Any],
    *,
    prior_stage_id: str | None,
    current_stage_id: str,
) -> dict[str, Any]:
    """Apply $D_t^{\\mathrm{input}} = D_{t-1}^{\\mathrm{output}} \\oplus X_t$ for multi-stage Arm B/C transitions.

    Injects stage-released entities (`prev_removed - curr_removed` from `stage_overlays` plus any explicit
    `arrival_entities` on `stage_overlays[current_stage_id]`) from immutable *base_dir* into *sandbox_dir*
    without overwriting entities already produced by prior stages.
    """
    sandbox_dir = Path(sandbox_dir).resolve()
    base_dir = Path(base_dir).resolve()
    db_path = sandbox_dir / "lci_store.sqlite"
    base_db_path = base_dir / "lci_store.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"Sandbox SQLite DB missing: {db_path}")
    if not base_db_path.is_file():
        raise FileNotFoundError(f"Base SQLite DB missing: {base_db_path}")

    curr_norm = normalize_rollback_spec(rollback_spec, stage_id=current_stage_id)
    curr_removed = {
        _normalize_key_spec(item)
        for item in (curr_norm.get("ch1_remove_target_versions") or [])
    }

    prev_removed: set[str] = set()
    if prior_stage_id:
        prev_norm = normalize_rollback_spec(rollback_spec, stage_id=prior_stage_id)
        prev_removed = {
            _normalize_key_spec(item)
            for item in (prev_norm.get("ch1_remove_target_versions") or [])
        }

    stage_overlays = rollback_spec.get("stage_overlays") or {}
    curr_ov = stage_overlays.get(current_stage_id) or {}
    explicit_arrivals = [
        _normalize_key_spec(item)
        for item in (curr_ov.get("arrival_entities") or [])
    ]
    arrival_keys = sorted((prev_removed - curr_removed) | set(explicit_arrivals))

    stats: dict[str, Any] = {
        "schema": "sandbox-store.stage-arrival-delta.v1",
        "prior_stage_id": prior_stage_id,
        "current_stage_id": current_stage_id,
        "arrival_candidate_keys": arrival_keys,
        "injected_arrival_keys": [],
        "skipped_existing_keys": [],
    }
    if not arrival_keys:
        return stats

    ch4 = curr_norm.get("ch4_remove_spoiler_annotations") or {}
    patterns = [re.compile(p, re.IGNORECASE) for p in (ch4.get("patterns") or [])]
    replacement = str(ch4.get("replacement", "[REDACTED_SPOILER]"))
    prune_preceding = bool(curr_norm.get("prune_dangling_preceding_refs", True))
    sanitizer = Sanitizer()

    base_conn = _open_sqlite_readonly(base_db_path)
    conn = _open_sqlite_rw(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for akey in arrival_keys:
            existing = conn.execute("SELECT 1 FROM entities WHERE key = ?", (akey,)).fetchone()
            if existing is not None:
                stats["skipped_existing_keys"].append(akey)
                continue

            row = base_conn.execute(
                "SELECT p.payload_json, e.rel_path FROM payloads p JOIN entities e ON p.key = e.key WHERE p.key = ?",
                (akey,),
            ).fetchone()
            if row is None:
                raise KeyError(
                    f"Stage arrival entity {akey!r} for {current_stage_id!r} not found in base snapshot {base_dir}"
                )

            payload_obj = json.loads(row["payload_json"])
            cleaned_obj = sanitizer.clean_obj(payload_obj)
            if patterns:
                cleaned_obj, _ = _scrub_patterns(cleaned_obj, patterns, replacement)
            if prune_preceding:
                cleaned_obj = _prune_dangling_preceding_refs(cleaned_obj, conn)

            rec = extract_dataset_summary(cleaned_obj)
            rel_path = row["rel_path"]
            _upsert_record_sql(conn, rec, rel_path)
            disk_file = sandbox_dir / rel_path
            if disk_file.parent.is_dir():
                atomic_write_bytes(disk_file, canonical_json_bytes(rec["payload"]))
            stats["injected_arrival_keys"].append(rec["key"])
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        base_conn.close()
        conn.close()

    return stats


def export_tidas_tree(
    source_dir: Path,
    dest_dir: Path,
    *,
    categories: tuple[str, ...] | list[str] | None = None,
) -> dict[str, int]:
    """Export canonical TIDAS JSON files from `lci_store.sqlite` into `<dest_dir>/<category>/`."""
    source_dir = Path(source_dir).resolve()
    dest_dir = Path(dest_dir).resolve()
    db_path = source_dir / "lci_store.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite store not found: {db_path}")

    cats = tuple(categories) if categories else TIDAS_CATEGORIES
    kind_filter = {
        k
        for k, cat in KIND_TO_CATEGORY.items()
        if cat in cats
    }
    counts: dict[str, int] = {}
    conn = _open_sqlite_readonly(db_path)
    try:
        rows = conn.execute(
            "SELECT p.kind, p.payload_json, e.rel_path FROM payloads p JOIN entities e ON p.key = e.key"
        ).fetchall()
        for r in rows:
            kind = r["kind"]
            if kind not in kind_filter:
                continue
            out_path = dest_dir / r["rel_path"]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(r["payload_json"], encoding="utf-8")
            cat = KIND_TO_CATEGORY[kind]
            counts[cat] = counts.get(cat, 0) + 1
    finally:
        conn.close()
    return counts


def create_cow_sandbox(
    base_dir: Path,
    target_dir: Path,
    *,
    rollback_spec: dict[str, Any] | None = None,
    stage_id: str | None = None,
    verify_base: bool = True,
    make_writable: bool = True,
    overwrite: bool = False,
    export_categories: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Clone immutable *base_dir* into isolated *target_dir* via APFS `cp -cR` (CoW) and optional 5-channel rollback."""
    base_dir = Path(base_dir).resolve()
    target_dir = Path(target_dir).resolve()

    integrity = verify_base_integrity(base_dir, raise_on_error=verify_base)

    if target_dir.exists():
        if not overwrite:
            raise FileExistsError(f"Sandbox target directory already exists: {target_dir}")
        _make_writable_tree(target_dir)
        shutil.rmtree(target_dir)

    target_dir.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    clone_method = "apfs_cp_cR"
    cp_proc = subprocess.run(
        ["cp", "-cR", str(base_dir), str(target_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    if cp_proc.returncode != 0:
        if target_dir.exists():
            _make_writable_tree(target_dir)
            shutil.rmtree(target_dir)
        shutil.copytree(base_dir, target_dir)
        clone_method = "copytree_fallback"
    clone_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    if make_writable:
        _make_writable_tree(target_dir)
        db_path = target_dir / "lci_store.sqlite"
        if db_path.is_file():
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            finally:
                conn.close()

    rollback_stats = None
    if rollback_spec is not None:
        if not make_writable:
            raise ValueError("Cannot apply rollback_spec when make_writable=False")
        rollback_stats = apply_five_channel_rollback(target_dir, rollback_spec, stage_id=stage_id)

    exported_counts = None
    if export_categories:
        exported_counts = export_tidas_tree(target_dir, target_dir, categories=export_categories)

    meta = {
        "schema": "sandbox-store.sandbox-meta.v1",
        "base_dir": str(base_dir),
        "base_root_sha256": integrity.get("root_sha256"),
        "clone_method": clone_method,
        "clone_ms": clone_ms,
        "writable": make_writable,
        "rollback_applied": rollback_stats,
        "exported_categories": exported_counts,
    }
    if make_writable:
        atomic_write_bytes(target_dir / "SANDBOX_META.json", canonical_json_bytes(meta))

    return {
        "sandbox_dir": str(target_dir),
        "base_root_sha256": integrity.get("root_sha256"),
        "clone_method": clone_method,
        "clone_ms": clone_ms,
        "rollback_stats": rollback_stats,
        "exported_categories": exported_counts,
    }


def lookup_entity(
    store_dir: Path,
    kind: str,
    uuid_val: str,
    version: str | None = None,
) -> dict[str, Any]:
    """O(1) lookup of a canonical TIDAS JSON payload by `(kind, uuid, version)`."""
    store_dir = Path(store_dir).resolve()
    db_path = store_dir / "lci_store.sqlite"
    conn = _open_sqlite_readonly(db_path)
    try:
        k_low = kind.lower()
        u_low = uuid_val.lower()
        if version is not None:
            row = conn.execute(
                "SELECT payload_json FROM payloads WHERE kind = ? AND uuid = ? AND version = ?",
                (k_low, u_low, version),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT payload_json FROM payloads WHERE kind = ? AND uuid = ? ORDER BY version DESC LIMIT 1",
                (k_low, u_low),
            ).fetchone()
        if row is None:
            raise KeyError(f"Dataset not found: {k_low}/{u_low}@{version or '*'}")
        return json.loads(row["payload_json"])
    finally:
        conn.close()


def search_entities(
    store_dir: Path,
    query: str,
    *,
    kind: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Fast SQLite FTS5 search with deterministic CJK LIKE fallback (< 15 ms)."""
    store_dir = Path(store_dir).resolve()
    db_path = store_dir / "lci_store.sqlite"
    tokens = [t for t in re.split(r"\s+", (query or "").strip()) if t]
    conn = _open_sqlite_readonly(db_path)
    try:
        if not tokens:
            sql = "SELECT key, kind, uuid, version, name_en, name_zh, location, qref_flows, payload_sha256 FROM entities"
            params: list[Any] = []
            if kind:
                sql += " WHERE kind = ?"
                params.append(kind.lower())
            sql += " ORDER BY key LIMIT ?"
            params.append(int(limit))
            rows = conn.execute(sql, params).fetchall()
        else:
            fts_expr = " ".join('"' + tok.replace('"', '""') + '"*' for tok in tokens)
            sql = (
                "SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, "
                "e.qref_flows, e.payload_sha256 "
                "FROM entities_fts f JOIN entities e ON f.key = e.key "
                "WHERE entities_fts MATCH ?"
            )
            params = [fts_expr]
            if kind:
                sql += " AND e.kind = ?"
                params.append(kind.lower())
            sql += " ORDER BY bm25(entities_fts) LIMIT ?"
            params.append(int(limit))
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = []

            if not rows:
                like_clause = "(e.name_zh LIKE ? OR e.name_en LIKE ? OR e.uuid LIKE ? OR e.location LIKE ?)"
                like_params: list[Any] = []
                for tok in tokens:
                    pat = f"%{tok}%"
                    like_params.extend([pat, pat, pat, pat])
                sql2 = (
                    "SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, "
                    "e.qref_flows, e.payload_sha256 "
                    "FROM entities e WHERE " + " AND ".join([like_clause] * len(tokens))
                )
                if kind:
                    sql2 += " AND e.kind = ?"
                    like_params.append(kind.lower())
                sql2 += " ORDER BY e.key LIMIT ?"
                like_params.append(int(limit))
                rows = conn.execute(sql2, like_params).fetchall()

        return [
            {
                "key": r["key"],
                "kind": r["kind"],
                "uuid": r["uuid"],
                "version": r["version"],
                "name_en": r["name_en"],
                "name_zh": r["name_zh"],
                "location": r["location"],
                "qref_flow_keys": json.loads(r["qref_flows"]),
                "payload_sha256": r["payload_sha256"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def _normalize_delta_entries(delta_files: Any) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    if isinstance(delta_files, dict):
        items = delta_files.items()
    elif isinstance(delta_files, (list, tuple)):
        items = []
        for idx, elem in enumerate(delta_files):
            if isinstance(elem, (str, Path)):
                p = Path(elem)
                items.append((str(p), p))
            elif isinstance(elem, tuple) and len(elem) == 2:
                items.append((str(elem[0]), elem[1]))
            elif isinstance(elem, dict) and ("key" in elem or "rel_path" in elem):
                k = str(elem.get("key") or elem.get("rel_path"))
                v = elem.get("payload") if "payload" in elem else elem.get("sha256", elem)
                items.append((k, v))
            elif isinstance(elem, dict):
                summary = extract_dataset_summary(elem)
                items.append((summary["key"], elem))
            else:
                items.append((f"item_{idx}", elem))
    else:
        raise TypeError("delta_files must be a dict or sequence")

    for name, val in items:
        if isinstance(val, Path):
            raw = val.read_bytes()
            try:
                parsed = json.loads(raw.decode("utf-8"))
                digest = sha256_bytes(canonical_json_bytes(parsed))
            except Exception:
                digest = sha256_bytes(raw)
        elif isinstance(val, bytes):
            digest = sha256_bytes(val)
        elif isinstance(val, dict):
            digest = sha256_bytes(canonical_json_bytes(val))
        elif isinstance(val, str) and re.fullmatch(r"[0-9a-f]{64}", val.strip().lower()):
            digest = val.strip().lower()
        else:
            digest = sha256_bytes(canonical_json_bytes(val))
        entries.append({"id": str(name), "sha256": digest})

    entries.sort(key=lambda x: x["id"])
    return entries


def _normalize_dependency_refs(dependency_refs: Any) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    if isinstance(dependency_refs, dict):
        for raw_key, val in dependency_refs.items():
            kind, ident, ver = parse_entity_key_str(raw_key)
            norm_key = entity_key_str(kind, ident, ver)
            if isinstance(val, dict):
                sha = val.get("sha256") or val.get("payload_sha256")
                refs.append({"key": norm_key, "sha256": sha})
            elif isinstance(val, str):
                refs.append({"key": norm_key, "sha256": val})
            else:
                refs.append({"key": norm_key, "sha256": None})
    elif isinstance(dependency_refs, (list, tuple)):
        for elem in dependency_refs:
            if isinstance(elem, str):
                kind, ident, ver = parse_entity_key_str(elem)
                refs.append({"key": entity_key_str(kind, ident, ver), "sha256": None})
            elif isinstance(elem, dict):
                kind, ident, ver = parse_entity_key_str(str(elem["key"]))
                sha = elem.get("sha256") or elem.get("payload_sha256")
                refs.append({"key": entity_key_str(kind, ident, ver), "sha256": sha})
            else:
                raise TypeError(f"Unsupported dependency_ref entry: {type(elem)!r}")
    else:
        raise TypeError("dependency_refs must be a dict or sequence")

    refs.sort(key=lambda x: x["key"])
    return refs


def compute_state_commit_hash(
    delta_files: Any,
    dependency_refs: Any,
    evidence_snapshot_id: str | dict[str, Any],
) -> str:
    """Compute state-dependent commit hash H_t = Hash(ΔD_t, S_t, E_t)."""
    norm_delta = _normalize_delta_entries(delta_files)
    norm_deps = _normalize_dependency_refs(dependency_refs)
    if isinstance(evidence_snapshot_id, dict):
        ev_token = sha256_bytes(canonical_json_bytes(evidence_snapshot_id))
    else:
        ev_token = str(evidence_snapshot_id)

    envelope = {
        "schema": "sandbox-store.state-commit-hash.v1",
        "delta_d_t": norm_delta,
        "dependency_state_s_t": norm_deps,
        "evidence_snapshot_e_t": ev_token,
    }
    return sha256_bytes(canonical_json_bytes(envelope))


def _load_staged_records(staged_records: Any) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    if isinstance(staged_records, Path):
        p = Path(staged_records).resolve()
        if p.is_dir():
            for jf in sorted(x for x in p.rglob("*.json") if x.is_file()):
                payloads.append(json.loads(jf.read_text(encoding="utf-8")))
        elif p.is_file():
            payloads.append(json.loads(p.read_text(encoding="utf-8")))
    elif isinstance(staged_records, dict):
        if any(k in staged_records for k in ("processDataSet", "flowDataSet", "lifeCycleModelDataSet", "sourceDataSet", "contactDataSet")):
            payloads.append(staged_records)
        else:
            for _k, v in sorted(staged_records.items()):
                payloads.append(json.loads(Path(v).read_text(encoding="utf-8")) if isinstance(v, Path) else v)
    elif isinstance(staged_records, (list, tuple)):
        for elem in staged_records:
            payloads.append(json.loads(Path(elem).read_text(encoding="utf-8")) if isinstance(elem, Path) else elem)
    else:
        raise TypeError("staged_records must be a Path, dict, or sequence")

    sanitizer = Sanitizer()
    summaries: list[dict[str, Any]] = []
    for raw in payloads:
        cleaned = sanitizer.clean_obj(raw)
        summaries.append(extract_dataset_summary(cleaned))
    summaries.sort(key=lambda r: r["key"])
    return summaries


def atomic_commit_changeset(
    sandbox_dir: Path,
    staged_records: Any,
    dependency_refs: Any,
    evidence_snapshot_id: str | dict[str, Any],
    *,
    expected_commit_hash: str | None = None,
    export_json: bool = True,
    simulate_failure_after_sql: bool = False,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """Lock sandbox, verify S_t dependency versions & H_t, and atomically commit JSON + SQLite FTS5."""
    sandbox_dir = Path(sandbox_dir).resolve()
    db_path = sandbox_dir / "lci_store.sqlite"
    lock_path = sandbox_dir / ".commit.lock"
    if not db_path.is_file():
        raise FileNotFoundError(f"Sandbox SQLite DB missing: {db_path}")

    summaries = _load_staged_records(staged_records)

    # Check readonly category protection before lock
    for rec in summaries:
        cat = KIND_TO_CATEGORY[rec["kind"]]
        if cat in READONLY_BASE_CATEGORIES:
            res = {
                "committed": False,
                "error_code": "READONLY_CATEGORY_VIOLATION",
                "reason": f"Cannot mutate readonly base category {cat!r} via commit ({rec['key']}).",
            }
            if raise_on_error:
                raise CommitRejectedError(res["reason"])
            return res

    delta_map = {rec["key"]: rec["payload"] for rec in summaries}
    computed_ht = compute_state_commit_hash(delta_map, dependency_refs, evidence_snapshot_id)
    if expected_commit_hash is not None and computed_ht != expected_commit_hash:
        res = {
            "committed": False,
            "error_code": "COMMIT_HASH_MISMATCH",
            "reason": "State-dependent commit hash H_t does not match expected_commit_hash.",
            "computed_commit_hash": computed_ht,
            "expected_commit_hash": expected_commit_hash,
        }
        if raise_on_error:
            raise CommitRejectedError(res["reason"])
        return res

    norm_deps = _normalize_dependency_refs(dependency_refs)

    with lock_path.open("a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            conn = _open_sqlite_rw(db_path)
            backups: list[tuple[Path, bytes | None]] = []
            temp_files: list[Path] = []
            try:
                conn.execute("BEGIN IMMEDIATE")

                # Verify dependency versions S_t in live sandbox DB haven't drifted
                drifted: list[dict[str, Any]] = []
                for dep in norm_deps:
                    dkey = dep["key"]
                    exp_sha = dep.get("sha256")
                    row = conn.execute(
                        "SELECT payload_sha256, version FROM entities WHERE key = ?",
                        (dkey,),
                    ).fetchone()
                    if row is None:
                        drifted.append({"key": dkey, "reason": "missing_in_live_db", "expected_sha256": exp_sha})
                        continue
                    if exp_sha is not None and row["payload_sha256"] != exp_sha:
                        drifted.append(
                            {
                                "key": dkey,
                                "reason": "payload_sha256_drifted",
                                "expected_sha256": exp_sha,
                                "live_sha256": row["payload_sha256"],
                            }
                        )
                        continue
                    # Also check if a newer version of the same (kind, uuid) appeared after review
                    dkind, duuid, dver = parse_entity_key_str(dkey)
                    newer_rows = conn.execute(
                        "SELECT key, version FROM entities WHERE kind = ? AND uuid = ? AND version > ?",
                        (dkind, duuid, dver),
                    ).fetchall()
                    if newer_rows and isinstance(dependency_refs, dict) and isinstance(dependency_refs.get(dkey), dict):
                        if dependency_refs[dkey].get("forbid_newer_versions"):
                            drifted.append(
                                {
                                    "key": dkey,
                                    "reason": "newer_version_appeared",
                                    "newer_keys": [nr["key"] for nr in newer_rows],
                                }
                            )

                if drifted:
                    conn.execute("ROLLBACK")
                    res = {
                        "committed": False,
                        "error_code": "DEPENDENCY_DRIFT",
                        "reason": "Referenced dependency state S_t drifted since review.",
                        "drifted_refs": drifted,
                        "commit_hash": computed_ht,
                    }
                    if raise_on_error:
                        raise CommitRejectedError(res["reason"])
                    return res

                # Stage JSON writes to temp files & capture backups before modifying disk targets
                committed_keys: list[str] = []
                for rec in summaries:
                    cat = KIND_TO_CATEGORY[rec["kind"]]
                    rel_path = f"{cat}/{rec['uuid']}_{rec['version']}.json"
                    _upsert_record_sql(conn, rec, rel_path)
                    committed_keys.append(rec["key"])
                    if export_json:
                        dest = sandbox_dir / rel_path
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        prev_bytes = dest.read_bytes() if dest.is_file() else None
                        backups.append((dest, prev_bytes))
                        tmp = dest.with_name(f".{dest.name}.{os.getpid()}.commit.tmp")
                        with tmp.open("wb") as tf:
                            tf.write(canonical_json_bytes(rec["payload"]))
                            tf.flush()
                            os.fsync(tf.fileno())
                        temp_files.append(tmp)

                if simulate_failure_after_sql:
                    raise RuntimeError("Simulated commit failure after SQLite update")

                # Swap staged JSON files into place and commit SQLite transaction
                for dest, tmp in zip((b[0] for b in backups), temp_files):
                    os.replace(tmp, dest)
                temp_files.clear()
                conn.execute("COMMIT")

                return {
                    "committed": True,
                    "commit_hash": computed_ht,
                    "committed_keys": committed_keys,
                    "dependency_count": len(norm_deps),
                    "evidence_snapshot_id": str(evidence_snapshot_id),
                }
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                for tmp in temp_files:
                    if tmp.exists():
                        tmp.unlink()
                for dest, prev_bytes in reversed(backups):
                    if prev_bytes is None:
                        if dest.exists():
                            dest.unlink()
                    else:
                        atomic_write_bytes(dest, prev_bytes)
                res = {
                    "committed": False,
                    "error_code": "ATOMIC_ROLLBACK",
                    "reason": str(exc),
                    "commit_hash": computed_ht,
                }
                if raise_on_error:
                    raise CommitRejectedError(res["reason"]) from exc
                return res
            finally:
                conn.close()
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


__all__ = [
    "CommitRejectedError",
    "IntegrityError",
    "apply_five_channel_rollback",
    "apply_stage_arrival_delta",
    "atomic_commit_changeset",
    "compute_state_commit_hash",
    "create_cow_sandbox",
    "export_tidas_tree",
    "lookup_entity",
    "search_entities",
    "verify_base_integrity",
]
