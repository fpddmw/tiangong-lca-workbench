#!/usr/bin/env python3
"""Phase 6B CLI: Freeze Phase 7 Experiment Protocol, Run Leakage/Blinding Audit, and Verify G1–G8 Gates.

Generates/verifies under ``runs/benchmark_v2/phase6/``:
  1. ``experiment_protocol_frozen.json`` (hard-locked ``authorized: false``)
  2. ``leakage_and_blinding_audit.{md,json}``
  3. ``g1_g8_release_checklist.{md,json}``
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.release_gates_v2 import run_phase6_release_verification


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Freeze Phase 7 experiment protocol, run leakage/blinding audit, and evaluate G1–G8 gates."
    )
    parser.add_argument(
        "--benchmark-root",
        type=Path,
        default=None,
        help="Path to benchmark_v2 root (default: runs/benchmark_v2).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for phase6 deliverables (default: <benchmark-root>/phase6).",
    )
    parser.add_argument(
        "--judge-calibration-report",
        type=Path,
        default=None,
        help="Optional explicit path to judge_calibration_report.json for G7 verification.",
    )
    parser.add_argument(
        "--verify-existing-protocol",
        action="store_true",
        help="Verify existing experiment_protocol_frozen.json on disk without regenerating it.",
    )
    parser.add_argument(
        "--strict-all-gates",
        action="store_true",
        help="Exit non-zero unless ALL 8 gates (G1–G8, including G7 human co-sign) are PASS.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON summary to stdout.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = run_phase6_release_verification(
        repo_root=REPO_ROOT,
        benchmark_root=args.benchmark_root,
        output_dir=args.output_dir,
        verify_existing_protocol=args.verify_existing_protocol,
        judge_calibration_path=args.judge_calibration_report,
    )
    checklist = result["checklist"]
    audit = result["leakage_audit"]
    protocol = result["protocol"]

    summary = {
        "overall_status": checklist["overall_status"],
        "protocol_sha256": protocol["protocol_sha256"],
        "phase7_authorized": checklist["phase7_authorized"],
        "phase7_launch_allowed": checklist["phase7_launch_allowed"],
        "leakage_audit_ok": audit["ok"],
        "leakage_audit_violations": audit["violation_count"],
        "gate_statuses": checklist["gate_statuses"],
        "bindings": checklist["bindings"],
        "outputs": result["outputs"],
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print("=== Benchmark v2 Phase 6B — G1–G8 Release Readiness Verification ===")
        print(f"Overall Status      : {summary['overall_status']}")
        print(f"Protocol SHA-256    : {summary['protocol_sha256']}")
        print(f"Phase 7 Authorized  : {summary['phase7_authorized']} (launch_allowed={summary['phase7_launch_allowed']})")
        print(f"Leakage Audit       : {'PASS' if audit['ok'] else 'FAIL'} ({audit['violation_count']} violations across {audit['files_scanned']} files)")
        print("Gate Statuses       :")
        for gid in ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"):
            g = checklist["gates"][gid]
            suffix = ""
            if g.get("errors"):
                suffix = f" — {g['errors'][0]}"
            elif gid == "G7" and g.get("human_expert_cosign_status"):
                suffix = f" (cosign={g['human_expert_cosign_status']})"
            print(f"  {gid}: {g['status']}{suffix}")
        print("Outputs Written     :")
        for out in summary["outputs"]:
            print(f"  - {out}")

    if args.strict_all_gates:
        return 0 if checklist["all_eight_gates_passed"] else 1
    return 0 if checklist["all_evaluated_gates_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
