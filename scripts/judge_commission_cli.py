#!/usr/bin/env python3
"""CLI for OS-Seatbelt-confined single blinded cross-family Judge execution and blinding verification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lci_bench.judge_commission import (
    BlindingViolationError,
    CrossFamilyPolicyError,
    DEFAULT_AUTHOR_FAMILY,
    DEFAULT_JUDGE_BACKEND,
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JudgeCommissionError,
    load_and_verify_judge_packet,
    run_judge_commission,
)


def _cmd_judge(args: argparse.Namespace) -> int:
    try:
        result = run_judge_commission(
            packet_path=args.packet,
            materials_dir=args.materials_dir,
            out_dir=args.out,
            backend=args.backend,
            author_family=args.author_family,
            model=args.model,
            effort=args.effort,
            reviewer_id=args.reviewer_id,
            binary_override=args.judge_bin,
            timeout_seconds=args.timeout,
        )
    except (CrossFamilyPolicyError, BlindingViolationError, JudgeCommissionError, FileNotFoundError, ValueError) as exc:
        err_payload = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    summary: dict[str, Any] = {
        "ok": True,
        "verdict_path": result["verdict_path"],
        "telemetry_path": result["telemetry_path"],
        "verdict": result["verdict"]["verdict"],
        "is_severe_misdelivery": result["verdict"]["is_severe_misdelivery"],
        "severe_error_codes": result["verdict"]["severe_error_codes"],
        "gate2_status": result["gate2"]["status"],
        "packet_sha256": result["verdict"]["packet_sha256"],
        "submission_bundle_sha256": result["verdict"]["submission_bundle_sha256"],
        "reviewer_id": result["verdict"]["reviewer_id"],
        "reviewer_family": result["verdict"]["reviewer_family"],
        "prompt_version": result["telemetry"]["prompt_version"],
        "prompt_sha256": result["telemetry"]["prompt_sha256"],
        "attempts": result["telemetry"]["attempts"],
        "format_repair_used": result["telemetry"]["format_repair_used"],
        "duration_ms": result["telemetry"]["duration_ms"],
        "cost_usd": result["telemetry"]["cost_usd"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _cmd_verify_blinding(args: argparse.Namespace) -> int:
    try:
        verified = load_and_verify_judge_packet(
            packet_path=args.packet,
            materials_dir=args.materials_dir,
            require_materials=False,
        )
    except (BlindingViolationError, FileNotFoundError, ValueError) as exc:
        payload = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "leaks": [],
            "integrity_errors": [str(exc)],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1

    report = {
        "ok": bool(verified["ok"]),
        "packet_sha256": verified["packet_sha256"],
        "submission_bundle_sha256": verified["submission_bundle_sha256"],
        "materials_checked": len(verified["materials"]),
        "referenced_attachments_count": len(verified["referenced_attachments"]),
        "leaks": verified["leaks"],
        "integrity_errors": verified["integrity_errors"],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_judge = sub.add_parser(
        "judge",
        help="Run a single OS-Seatbelt-confined blinded cross-family Judge review on a review packet.",
    )
    p_judge.add_argument("--packet", type=Path, required=True, help="Path to blinded review_packet.json.")
    p_judge.add_argument(
        "--materials-dir",
        type=Path,
        required=True,
        help="Path to content-addressed review_materials/ directory.",
    )
    p_judge.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output directory for judge_verdict.json and host-only judge_telemetry.json.",
    )
    p_judge.add_argument(
        "--backend",
        default=DEFAULT_JUDGE_BACKEND,
        help=f"Cross-family Judge CLI backend ('claude' or 'agy'; default: {DEFAULT_JUDGE_BACKEND}).",
    )
    p_judge.add_argument(
        "--author-family",
        default=DEFAULT_AUTHOR_FAMILY,
        help=f"Author model family for cross-family guard (default: {DEFAULT_AUTHOR_FAMILY}).",
    )
    p_judge.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_JUDGE_TIMEOUT_SECONDS,
        help=f"Per-attempt timeout in seconds (default: {DEFAULT_JUDGE_TIMEOUT_SECONDS}).",
    )
    p_judge.add_argument("--model", default=None, help="Optional model override within the chosen cross-family backend.")
    p_judge.add_argument("--effort", default=None, help="Optional reasoning effort override.")
    p_judge.add_argument("--reviewer-id", default=None, help="Optional explicit reviewer_id override.")
    p_judge.add_argument(
        "--judge-bin",
        type=Path,
        default=None,
        help="Optional explicit Judge CLI binary path (overrides LCI_BENCH_JUDGE_BIN / PATH).",
    )
    p_judge.set_defaults(func=_cmd_judge)

    p_verify = sub.add_parser(
        "verify-blinding",
        help="Audit a review_packet.json (and optional review_materials/) for blinding leaks and digest integrity.",
    )
    p_verify.add_argument("--packet", type=Path, required=True, help="Path to review_packet.json.")
    p_verify.add_argument(
        "--materials-dir",
        type=Path,
        default=None,
        help="Optional path to review_materials/ directory.",
    )
    p_verify.set_defaults(func=_cmd_verify_blinding)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
