"""Canonical native TIDAS schemas, manifest contracts, and atomic JSON helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from lci_bench.checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION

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


def array(value: Any) -> list[Any]:
    return [] if value is None else value if isinstance(value, list) else [value]


def at(value: Any, *fields: str) -> Any:
    for field in fields:
        value = value.get(field) if isinstance(value, dict) else None
    return value


EVALUATION_ROLES = frozenset({"primary_requirement", "diagnostic_checkpoint"})
ADDITIONAL_ASSET_CLASSES = frozenset({
    "additional_valid_coverage", "valid_supporting_decomposition",
    "redundant_production", "scientific_pollution",
})


def validate_episode_spec(
    reference: dict[str, Any], public_goals: dict[str, dict[str, Any]]
) -> None:
    """Validate the scoring roster without exposing private labels to authors."""
    episode = reference["episode_id"]
    targets = reference["targets"]
    if not isinstance(targets, dict) or not targets:
        raise ValueError(f"{episode}: targets must be a nonempty object")
    primary = {stage: set() for stage in public_goals}
    for target_id, target in targets.items():
        prefix = f"{episode}/{target_id}"
        if not isinstance(target, dict) or not target_id.strip():
            raise ValueError(f"{prefix}: invalid target")
        stage = target.get("stage_id")
        if not isinstance(stage, str) or stage not in primary:
            raise ValueError(f"{prefix}: invalid or missing stage_id")
        if type(target.get("identifiable")) is not bool:
            raise ValueError(f"{prefix}: identifiable must be a boolean")
        role = target.get("evaluation_role")
        if not isinstance(role, str) or role not in EVALUATION_ROLES:
            raise ValueError(f"{prefix}: invalid or missing evaluation_role")
        if role == "primary_requirement":
            primary[stage].add(target_id)

    for stage, goal in public_goals.items():
        if goal["episode_id"] != episode or goal["stage_id"] != stage:
            raise ValueError(f"{episode}/{stage}: public goal identity mismatch")
        if not primary[stage]:
            raise ValueError(f"{episode}/{stage}: no primary requirements")
        # Autonomous maintenance exposes a search scope, not the private list of defects.
        if goal.get("maintenance_mode") == "autonomous_diagnosis":
            continue
        public_ids = [
            entry["target_id"]
            for field in ("requirements", "demand_requests", "review_tickets", "targets")
            for entry in goal.get(field, [])
        ]
        if len(public_ids) != len(set(public_ids)) or set(public_ids) != primary[stage]:
            raise ValueError(f"{episode}/{stage}: public target IDs differ from primary requirements")


def permits_missing_external_reference(key: str, *, has_contacts: bool) -> bool:
    """The de-identified benchmark omits its administrative contacts as a category."""
    return not has_contacts and parse_entity_key_str(key)[0] == "contact"


def hash_state_commit(changeset_sha256: str, dependencies: dict, evidence_digest: str) -> str:
    return sha256_bytes(canonical_json_bytes({
        "schema": "lci-bench.state-commit-hash.v1",
        "changeset_sha256": changeset_sha256,
        "dependency_state_s_t": dependencies,
        "evidence_snapshot_e_t": evidence_digest,
    }))


def validate_submission_manifest(doc: Any) -> list[str]:
    """Validate optional lightweight submission_manifest.json structure (native TIDAS datasets remain primary)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["Manifest must be a JSON object."]
    schema = doc.get("schema")
    if schema is not None and schema != SUBMISSION_MANIFEST_SCHEMA:
        errors.append(f"Manifest schema must be {SUBMISSION_MANIFEST_SCHEMA!r} when declared.")
    abstentions = doc.get("abstentions", [])
    if not isinstance(abstentions, list):
        errors.append("Manifest 'abstentions' must be a list.")
    else:
        ids = set()
        for row in abstentions:
            target = row.get("target_id") if isinstance(row, dict) else None
            if not isinstance(target, str) or not target.strip() or target in ids:
                errors.append("Each abstention needs a unique nonempty target_id.")
            else:
                ids.add(target)
    targets = doc.get("targets")
    if targets is None:
        return errors
    if not isinstance(targets, list):
        errors.append("Manifest 'targets' must be a list when provided.")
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

        # derivation_mode is optional; native dataset provenance is authoritative at parameter level
        mode = entry.get("derivation_mode")
        if mode is not None and mode not in DERIVATION_MODES:
            errors.append(f"Target {tid!r}: invalid derivation_mode {mode!r}.")

        artifacts = entry.get("artifacts", [])
        if not isinstance(artifacts, list):
            errors.append(f"Target {tid!r}: 'artifacts' must be a list.")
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
        else:
            for c_idx, anc in enumerate(anchors):
                if not isinstance(anc, dict):
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}] must be an object.")
                    continue
                if anc.get("doc_id") is not None and (not isinstance(anc.get("doc_id"), str) or not anc["doc_id"].strip()):
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: invalid doc_id.")
                page = anc.get("page")
                if page is not None and (type(page) is not int or page < 1):
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: page must be int >= 1.")
                loc = anc.get("locator")
                if loc is not None and (not isinstance(loc, str) or not loc.strip()):
                    errors.append(f"Target {tid!r}.evidence_anchors[{c_idx}]: invalid locator.")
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
