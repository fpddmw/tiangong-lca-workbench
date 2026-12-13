"""Immutable de-platformed snapshot builder, APFS CoW sandbox, H_t atomic commit, and delta scanner."""

from __future__ import annotations

import importlib
from typing import Any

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
from .materialize_base import (
    DEFAULT_BASE_OUTPUT_DIR,
    DEFAULT_FROZEN_DIR,
    Sanitizer,
    materialize_full_base,
)

_LAZY_DELTA_SCANNER_EXPORTS = frozenset(
    {
        "check_collateral_mutations",
        "scan_delta_artifacts",
        "partition_delta_artifacts",
    }
)


def __getattr__(name: str) -> Any:
    """Resolve delta_scanner symbols lazily so importing cow_sandbox under Seatbelt does not read delta_scanner.py."""
    if name in _LAZY_DELTA_SCANNER_EXPORTS:
        module = importlib.import_module(".delta_scanner", __name__)
        value = getattr(module, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "CommitRejectedError",
    "DEFAULT_BASE_OUTPUT_DIR",
    "DEFAULT_FROZEN_DIR",
    "IntegrityError",
    "Sanitizer",
    "atomic_commit_changeset",
    "check_collateral_mutations",
    "compute_state_commit_hash",
    "create_cow_sandbox",
    "export_tidas_tree",
    "lookup_entity",
    "materialize_full_base",
    "partition_delta_artifacts",
    "scan_delta_artifacts",
    "search_entities",
    "verify_base_integrity",
]
