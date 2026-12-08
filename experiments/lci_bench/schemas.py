"""Canonical native TIDAS schemas, manifest contracts, and atomic JSON helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from dataset_checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION

TIDAS_CATEGORIES: tuple[str, ...] = (
    "processes",
    "flows",
    "lifecyclemodels",
    "sources",
    "contacts",
    "flowproperties",
    "unitgroups",
    "lciamethods",
)
READONLY_BASE_CATEGORIES: frozenset[str] = frozenset({"flowproperties", "unitgroups", "lciamethods"})
WRITABLE_CATEGORIES: tuple[str, ...] = ("processes", "flows", "lifecyclemodels", "sources", "contacts")

KIND_TO_CATEGORY: dict[str, str] = {
    "process": "processes",
    "flow": "flows",
    "lifecyclemodel": "lifecyclemodels",
    "source": "sources",
    "contact": "contacts",
    "flowproperty": "flowproperties",
    "unitgroup": "unitgroups",
    "lciamethod": "lciamethods",
}
CATEGORY_TO_KIND: dict[str, str] = {cat: kind for kind, cat in KIND_TO_CATEGORY.items()}
ROOT_KEY_TO_KIND: dict[str, str] = {root_key: meta[0] for root_key, meta in KINDS.items()}

SUBMISSION_MANIFEST_SCHEMA = "lci-bench.submission-manifest.v1"
TARGET_STATUSES: frozenset[str] = frozenset(
    {"built", "updated", "abstained_unidentifiable", "unresolved_gate_blocked", "budget_exhausted"}
)
DERIVATION_MODES: frozenset[str] = frozenset(
    {"direct_reported", "derived", "disclosed_estimate", "unknown_or_cutoff"}
)
PLATFORM_STRIP_KEYS: frozenset[str] = frozenset(
    {"owner", "stateCode", "state_code", "user_id", "created_by", "updated_by", "email"}
)


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize JSON deterministically for hashing and immutable packets."""
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def atomic_write_bytes(path: Path, data: bytes) -> str:
    """Atomically write bytes to *path* and return its SHA-256 hex digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("xb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return sha256_bytes(data)


def atomic_write_json(path: Path, value: Any) -> str:
    return atomic_write_bytes(path, canonical_json_bytes(value))


def strip_platform_fields(payload: Any) -> Any:
    """Remove platform/account metadata keys recursively when materializing neutral sandboxes."""
    if isinstance(payload, dict):
        return {
            key: strip_platform_fields(val)
            for key, val in payload.items()
            if key not in PLATFORM_STRIP_KEYS
        }
    if isinstance(payload, list):
        return [strip_platform_fields(item) for item in payload]
    return payload


def entity_key_str(kind: str, ident: str, version: str) -> str:
    return f"{kind.lower()}/{ident.lower()}@{version}"


def parse_entity_key_str(key: str) -> tuple[str, str, str]:
    kind, rest = key.split("/", 1)
    ident, version = rest.split("@", 1)
    return kind.lower(), ident.lower(), version


def validate_submission_manifest(doc: Any) -> list[str]:
    """Validate minimal auditable submission_manifest.json structure (zero prose grading)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["Manifest must be a JSON object."]
    if doc.get("schema") != SUBMISSION_MANIFEST_SCHEMA:
        errors.append(f"Manifest schema must be {SUBMISSION_MANIFEST_SCHEMA!r}.")
    targets = doc.get("targets")
    if not isinstance(targets, list) or not targets:
        errors.append("Manifest 'targets' must be a non-empty list.")
        return errors

    seen_ids: set[str] = set()
    for idx, entry in enumerate(targets):
        if not isinstance(entry, dict):
            errors.append(f"Target[{idx}] must be an object.")
            continue
        tid = entry.get("target_id")
        if not isinstance(tid, str) or not tid.strip():
            errors.append(f"Target[{idx}].target_id must be a non-empty string.")
        elif tid in seen_ids:
            errors.append(f"Duplicate target_id {tid!r} in manifest.")
        else:
            seen_ids.add(tid)

        status = entry.get("status")
        if status not in TARGET_STATUSES:
            errors.append(f"Target {tid!r}: invalid status {status!r}.")

        mode = entry.get("derivation_mode")
        if mode not in DERIVATION_MODES:
            errors.append(f"Target {tid!r}: invalid derivation_mode {mode!r}.")

        artifacts = entry.get("artifacts", [])
        if not isinstance(artifacts, list):
            errors.append(f"Target {tid!r}: 'artifacts' must be a list.")
        elif status in {"built", "updated"} and not artifacts:
            errors.append(f"Target {tid!r} with status={status!r} must list artifacts.")
        else:
            for a_idx, art in enumerate(artifacts):
                if not isinstance(art, dict):
                    errors.append(f"Target {tid!r}.artifacts[{a_idx}] must be an object.")
                    continue
                akind = str(art.get("kind", "")).lower()
                auuid = art.get("uuid")
                aver = art.get("version")
                if akind not in KIND_TO_CATEGORY:
                    errors.append(f"Target {tid!r}.artifacts[{a_idx}]: unknown kind {akind!r}.")
                if not isinstance(auuid, str) or not UUID.fullmatch(auuid):
                    errors.append(f"Target {tid!r}.artifacts[{a_idx}]: invalid UUID {auuid!r}.")
                if not isinstance(aver, str) or not VERSION.fullmatch(aver):
                    errors.append(f"Target {tid!r}.artifacts[{a_idx}]: invalid version {aver!r}.")

        anchors = entry.get("evidence_anchors", [])
        if not isinstance(anchors, list):
            errors.append(f"Target {tid!r}: 'evidence_anchors' must be a list.")
        elif status in {"built", "updated"} and not anchors:
            errors.append(f"Target {tid!r} with status={status!r} requires at least one evidence_anchor.")
        else:
            for c_idx, anc in enumerate(anchors):
                if not isinstance(anc, dict):
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}] must be an object.")
                    continue
                if not isinstance(anc.get("doc_id"), str) or not anc["doc_id"].strip():
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: missing doc_id.")
                page = anc.get("page")
                if type(page) is not int or page < 1:
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: page must be int >= 1.")
                loc = anc.get("locator")
                if not isinstance(loc, str) or not loc.strip():
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: missing locator.")

        note_code = entry.get("note_code")
        if not isinstance(note_code, str) or not note_code.strip():
            errors.append(f"Target {tid!r}: missing note_code.")
    return errors


@dataclass(frozen=True)
class EpisodeStageSpec:
    """Definition of one natural stage within an LCI lifecycle episode."""

    episode_id: str
    stage_index: int
    stage_type: str  # Construction | Expansion | Maintenance
    task_genre: str  # Natural_Production | Historical_Reconstruction | Controlled_Diagnostic
    goal: dict[str, Any]
    visible_doc_ids: tuple[str, ...] = ()
    pinned_keys: tuple[str, ...] = ()
    target_specs: tuple[dict[str, Any], ...] = ()
    extra_metadata: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "CATEGORY_TO_KIND",
    "DERIVATION_MODES",
    "EpisodeStageSpec",
    "KIND_TO_CATEGORY",
    "PLATFORM_STRIP_KEYS",
    "READONLY_BASE_CATEGORIES",
    "REFERENCE_TYPES",
    "ROOT_KEY_TO_KIND",
    "SUBMISSION_MANIFEST_SCHEMA",
    "TARGET_STATUSES",
    "TIDAS_CATEGORIES",
    "WRITABLE_CATEGORIES",
    "atomic_write_bytes",
    "atomic_write_json",
    "canonical_json_bytes",
    "entity_key_str",
    "parse_entity_key_str",
    "sha256_bytes",
    "sha256_file",
    "strip_platform_fields",
    "validate_submission_manifest",
]
