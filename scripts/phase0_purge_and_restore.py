"""Phase 0 CLI: quarantine supplemented delivery artifacts and restore pure raw v5 commissions.

Strictly read-only on ``runs/workbench_delivery_20261213/`` and ``datasets/_shared_snapshots/``.
Outputs quarantine manifests under ``runs/benchmark_v2/dev_eval_reference/`` and restored raw
commissions, partition/cluster exclusions, isolation verification, and cleanup reports under
``runs/benchmark_v2/phase0/``.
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
    DEFAULT_V5_REL_PATH,
    DEFAULT_WORKBENCH_DELIVERY_REL_PATH,
    find_personal_path_leaks,
    run_phase0_pipeline,
)


def _resolve_repo_relative(raw_path: Path, repo_root: Path) -> Path:
    if raw_path.is_absolute():
        return raw_path
    return (repo_root / raw_path).resolve()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--v5-csv",
        type=Path,
        default=DEFAULT_V5_REL_PATH,
        help="Path to raw process_tasks_v5.csv (default: ../tiangong-lca-workbench/workspace/inbox/v5/process_tasks_v5.csv)",
    )
    parser.add_argument(
        "--snapshot-dir",
        type=Path,
        default=DEFAULT_SNAPSHOT_REL_PATH,
        help="Read-only frozen snapshot directory containing lci_store.sqlite",
    )
    parser.add_argument(
        "--workbench-delivery-dir",
        type=Path,
        default=DEFAULT_WORKBENCH_DELIVERY_REL_PATH,
        help="Read-only prior workbench delivery directory to inventory and quarantine",
    )
    parser.add_argument(
        "--phase0-out",
        type=Path,
        default=DEFAULT_PHASE0_OUT_REL_PATH,
        help="Output directory for Phase 0 deliverables",
    )
    parser.add_argument(
        "--quarantine-out",
        type=Path,
        default=DEFAULT_QUARANTINE_OUT_REL_PATH,
        help="Output directory for Category 3 dev/eval quarantine manifest and signatures",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    v5_csv = _resolve_repo_relative(args.v5_csv, REPO_ROOT)
    snapshot_dir = _resolve_repo_relative(args.snapshot_dir, REPO_ROOT)
    delivery_dir = _resolve_repo_relative(args.workbench_delivery_dir, REPO_ROOT)
    phase0_out = _resolve_repo_relative(args.phase0_out, REPO_ROOT)
    quarantine_out = _resolve_repo_relative(args.quarantine_out, REPO_ROOT)

    report = run_phase0_pipeline(
        v5_csv=v5_csv,
        snapshot_dir=snapshot_dir,
        workbench_delivery_dir=delivery_dir,
        phase0_out=phase0_out,
        quarantine_out=quarantine_out,
        repo_root=REPO_ROOT,
    )
    leaks = find_personal_path_leaks(report)
    if leaks:
        raise RuntimeError(f"Personal path leak detected in CLI report: {leaks[:3]}")
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
