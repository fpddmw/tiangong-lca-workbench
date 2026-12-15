#!/usr/bin/env python3
"""Phase 4 CLI: curate authentic, uncontaminated, independent formal benchmark dataset.

Strictly read-only on Phase 0 outputs, ``datasets/_shared_snapshots/d_full_20261130_readonly``,
and the sibling upstream TianGong workspace (``../tiangong-lca-workbench/workspace`` by default).
Writes all frozen Phase 4 deliverables under ``runs/benchmark_v2/phase4/``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.clean_intake import (
    DEFAULT_PHASE0_OUT_REL_PATH,
    DEFAULT_QUARANTINE_OUT_REL_PATH,
    DEFAULT_SNAPSHOT_REL_PATH,
    find_personal_path_leaks,
)
from lci_bench.dataset_curation import (
    DEFAULT_PHASE4_OUT_REL_PATH,
    DEFAULT_UPSTREAM_WORKSPACE_REL_PATH,
    FORMAL_DATASET_SEED,
    run_phase4_curation,
)


def _resolve_repo_relative(raw_path: Path, repo_root: Path) -> Path:
    if raw_path.is_absolute():
        return raw_path
    return (repo_root / raw_path).resolve()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--phase0-dir",
        type=Path,
        default=DEFAULT_PHASE0_OUT_REL_PATH,
        help="Read-only Phase 0 output directory (default: runs/benchmark_v2/phase0)",
    )
    parser.add_argument(
        "--dev-ref-dir",
        type=Path,
        default=DEFAULT_QUARANTINE_OUT_REL_PATH,
        help="Read-only dev/eval reference directory with supplemented_signatures.json",
    )
    parser.add_argument(
        "--snapshot-dir",
        type=Path,
        default=DEFAULT_SNAPSHOT_REL_PATH,
        help="Read-only frozen snapshot directory (default: datasets/_shared_snapshots/d_full_20261130_readonly)",
    )
    parser.add_argument(
        "--upstream-workspace",
        type=Path,
        default=DEFAULT_UPSTREAM_WORKSPACE_REL_PATH,
        help="Read-only sibling upstream TianGong workspace (default: ../tiangong-lca-workbench/workspace)",
    )
    parser.add_argument(
        "--phase4-out",
        type=Path,
        default=DEFAULT_PHASE4_OUT_REL_PATH,
        help="Output directory for frozen Phase 4 deliverables (default: runs/benchmark_v2/phase4)",
    )
    parser.add_argument(
        "--seed",
        type=str,
        default=FORMAL_DATASET_SEED,
        help=f"Deterministic selection seed (default: {FORMAL_DATASET_SEED})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    phase0_dir = _resolve_repo_relative(args.phase0_dir, REPO_ROOT)
    dev_ref_dir = _resolve_repo_relative(args.dev_ref_dir, REPO_ROOT)
    snapshot_dir = _resolve_repo_relative(args.snapshot_dir, REPO_ROOT)
    upstream_ws = _resolve_repo_relative(args.upstream_workspace, REPO_ROOT)
    phase4_out = _resolve_repo_relative(args.phase4_out, REPO_ROOT)

    catalog = run_phase4_curation(
        phase0_dir=phase0_dir,
        dev_ref_dir=dev_ref_dir,
        snapshot_dir=snapshot_dir,
        upstream_workspace=upstream_ws,
        phase4_out=phase4_out,
        seed=args.seed,
        repo_root=REPO_ROOT,
    )
    leaks = find_personal_path_leaks(catalog)
    if leaks:
        raise RuntimeError(f"Personal path leak detected in Phase 4 catalog: {leaks[:3]}")

    summary = {
        "schema": catalog["schema"],
        "dataset_sha256": catalog["dataset_sha256"],
        "selection_seed": catalog["selection_seed"],
        "snapshot_id": catalog["snapshot_pointer"]["snapshot_id"],
        "snapshot_root_sha256": catalog["snapshot_pointer"]["root_sha256"],
        "total_formal_commissions": catalog["total_formal_commissions"],
        "total_reserve_commissions": catalog["total_reserve_commissions"],
        "class_summary": catalog["class_summary"],
        "invariants": catalog["invariants"],
        "artifacts": catalog["artifacts"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
