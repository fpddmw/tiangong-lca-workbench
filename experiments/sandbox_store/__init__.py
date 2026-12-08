"""Immutable de-platformed snapshot builder, APFS CoW sandbox, H_t atomic commit, and delta scanner."""

from __future__ import annotations

from .cow_sandbox import (
    CommitRejectedError,
    IntegrityError,
    atomic_commit_changeset,
    compute_state_commit_hash,
    create_cow_sandbox,
    export_tidas_tree,
    lookup_entity,
    search_entities,
    verify_base_integrity,
)
from .delta_scanner import (
    check_collateral_mutations,
    check_spurious_invalid_artifacts,
    scan_delta_artifacts,
)
from .materialize_base import (
    DEFAULT_BASE_OUTPUT_DIR,
    DEFAULT_FROZEN_DIR,
    Sanitizer,
    materialize_full_base,
)

__all__ = [
    "CommitRejectedError",
    "DEFAULT_BASE_OUTPUT_DIR",
    "DEFAULT_FROZEN_DIR",
    "IntegrityError",
    "Sanitizer",
    "atomic_commit_changeset",
    "check_collateral_mutations",
    "check_spurious_invalid_artifacts",
    "compute_state_commit_hash",
    "create_cow_sandbox",
    "export_tidas_tree",
    "lookup_entity",
    "materialize_full_base",
    "scan_delta_artifacts",
    "search_entities",
    "verify_base_integrity",
]
