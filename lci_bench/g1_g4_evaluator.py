"""Deterministic programmatic helper facade & regression runner (NOT a standalone scientific Judge).

All open-ended scientific modeling verdicts (supplier applicability, granularity equivalence,
disclosed estimate credibility, unidentifiable abstention vs fabrication, and multi-solution acceptance)
are rendered by method-blinded, tool-augmented LLM Judges under `SCIENTIFIC_EVALUATION_PROTOCOL.md`.
This module strips all case-specific keyword dictionaries and UUID whitelists and delegates solely to
`programmatic_checks.py` and `delta_scanner.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from typing import Any

from .programmatic_checks import build_programmatic_verification_pack
from .schemas import KIND_TO_CATEGORY, atomic_write_json
from .store import extract_dataset_summary


def evaluate_submission(
    *,
    db_dir: Path,
    staging_dir: Path,
    corpus_dir: Path,
    manifest: dict[str, Any] | Path | None = None,
    g1_g4_reference: dict[str, Any] | Path | None = None,
    pinned_keys: tuple[str, ...] | list[str] = (),
    allow_in_place_keys: tuple[str, ...] | list[str] = (),
    before_store: Path | dict[str, Any] | None = None,
    after_store: Path | dict[str, Any] | None = None,
    authorized_modify_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Run case-agnostic Layer-I state checks, subgraph projections, EF 3.1 estimates, and ΔD_t audit."""
    manifest_doc: dict[str, Any] | None = None
    if isinstance(manifest, Path) and manifest.is_file():
        manifest_doc = json.loads(manifest.read_text(encoding="utf-8"))
    elif isinstance(manifest, dict):
        manifest_doc = manifest

    ref_doc: dict[str, Any] = {}
    if isinstance(g1_g4_reference, Path) and g1_g4_reference.is_file():
        ref_doc = json.loads(g1_g4_reference.read_text(encoding="utf-8"))
    elif isinstance(g1_g4_reference, dict):
        ref_doc = g1_g4_reference

    combined_pinned = list(pinned_keys)
    ref_targets = ref_doc.get("targets") or {}
    targets_list = (manifest_doc or {}).get("targets") or []
    for t_entry in targets_list:
        if isinstance(t_entry, dict) and t_entry.get("target_id"):
            tid = str(t_entry["target_id"])
            for pk in (ref_targets.get(tid, {}).get("G4") or {}).get("T_pin_protected_consumers") or []:
                if pk not in combined_pinned:
                    combined_pinned.append(pk)

    pack = build_programmatic_verification_pack(
        db_dir=db_dir,
        staging_dir=staging_dir,
        corpus_dir=corpus_dir,
        manifest=manifest,
        pinned_keys=combined_pinned,
        allow_in_place_keys=allow_in_place_keys,
        before_store=before_store,
        after_store=after_store,
        authorized_modify_keys=authorized_modify_keys,
    )
    closure = pack["state_closure"]
    return {
        "schema": "lci-bench.programmatic-report.v2",
        "episode_id": str((manifest_doc or {}).get("episode_id") or ref_doc.get("episode_id") or ""),
        "stage_id": str((manifest_doc or {}).get("stage_id") or ""),
        "state_gate_ok": bool(closure.get("ok")),
        "state_gate_issues": list(closure.get("issues", [])),
        "programmatic_pack": pack,
        "delta_audit": pack.get("delta_scan"),
        "requires_independent_judge": True,
    }


def evaluate_fixture(
    fixture: dict[str, Any] | Path,
    *,
    db_dir: Path,
    corpus_dir: Path,
    g1_g4_reference: dict[str, Any] | Path | None = None,
    pinned_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Materialize a fixture into staging and run programmatic helper verification."""
    fix_doc = json.loads(Path(fixture).read_text(encoding="utf-8")) if isinstance(fixture, Path) else fixture
    with tempfile.TemporaryDirectory(prefix="lci_prog_fix_") as tmp:
        tmp_path = Path(tmp)
        staging_dir = tmp_path / "staging"
        for cat in ("flows", "processes", "lifecyclemodels", "sources", "contacts"):
            (staging_dir / cat).mkdir(parents=True, exist_ok=True)
        for _cat_key, ds_list in (fix_doc.get("staging_datasets") or {}).items():
            for ds in ds_list or []:
                summary = extract_dataset_summary(ds)
                cat = KIND_TO_CATEGORY[summary["kind"]]
                atomic_write_json(staging_dir / cat / f"{summary['uuid']}_{summary['version']}.json", summary["payload"])
        manifest_path = tmp_path / "submission_manifest.json"
        if fix_doc.get("submission_manifest") is not None:
            atomic_write_json(manifest_path, fix_doc["submission_manifest"])
        return evaluate_submission(
            db_dir=db_dir,
            staging_dir=staging_dir,
            corpus_dir=corpus_dir,
            manifest=manifest_path if manifest_path.is_file() else None,
            g1_g4_reference=g1_g4_reference,
            pinned_keys=pinned_keys,
        )


__all__ = [
    "evaluate_fixture",
    "evaluate_submission",
]
