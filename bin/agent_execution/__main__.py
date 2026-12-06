"""Thin offline artifact CLI; run/approve explicitly enter the execution pipe."""
import argparse
import json
from pathlib import Path
import sys

from ._common import read_json
from .calibration import evaluate_golden_calibration
from .pdf_fetcher import fetch_pdf
from .pipeline import approve_and_persist_reviewed, execute_card_pipeline
from .prepare import prepare_review_bundle
from .summarize import build_summary_and_results


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Example: PYTHONPATH=bin python3 -m agent_execution prepare /tmp/card /tmp/card/work/process_example.json")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="Create compact-candidates.json and canonical field-map.json")
    prepare.add_argument("run_dir", type=Path)
    prepare.add_argument("candidates", nargs="+", type=Path)
    summarize = sub.add_parser("summarize", help="Independently verify attempts; write SUMMARY.json and results.md")
    summarize.add_argument("run_dir", type=Path)
    summarize.add_argument("--demand-id", required=True)
    summarize.add_argument("--status", default="reviewing")
    summarize.add_argument("--checks", type=Path, help="JSON object of check names to pass/fail/not_run; omitted checks are not_run")
    summarize.add_argument("--snapshot-sha256")
    summarize.add_argument("--review-first", action="store_true", help="Record reviewing status for human inspection; performs no persistence")
    fetch = sub.add_parser("fetch-pdf", help="Fetch an allowlisted PDF/HTML into work_dir/sources without project credentials")
    fetch.add_argument("url")
    fetch.add_argument("--work-dir", required=True, type=Path)
    fetch.add_argument("--allow-domain", action="append", help="Explicit domain allowlist (replaces defaults)")
    fetch.add_argument("--max-bytes", type=int, default=20 * 1024 * 1024)
    calibrate = sub.add_parser("calibrate", help="Evaluate positive pass rate AND negative interception recall")
    calibrate.add_argument("cases", type=Path, help="JSON list with expected_label and predicted_label or boolean passed")
    calibrate.add_argument("--positive-threshold", type=float, default=0.85)
    calibrate.add_argument("--negative-recall-threshold", type=float, default=0.90)
    run = sub.add_parser("run", help="Execute a prepared card through offline gates and heterogeneous review, then persist state=0")
    run.add_argument("demand_id")
    run.add_argument("--root", type=Path, default=Path.cwd())
    run.add_argument("--review-first", action="store_true", help="Pause at reviewing with SUMMARY.json + results.md; never call persistence")
    run.add_argument("--max-rounds", type=int, default=3)
    approve = sub.add_parser("approve", help="Explicitly approve reviewed cards; reverify snapshots before state=0 persistence")
    approve.add_argument("demand_ids", nargs="+")
    approve.add_argument("--root", type=Path, default=Path.cwd())
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        code = 0
        if args.command == "prepare":
            bundle = prepare_review_bundle(args.run_dir, args.candidates)
            payload = {"ok": True, "candidates": len(bundle["candidates"]), "input_dir": str(args.run_dir / "input")}
        elif args.command == "summarize":
            summary, _ = build_summary_and_results(args.run_dir, demand_id=args.demand_id,
                                                   status="reviewing" if args.review_first else args.status,
                                                   checks=read_json(args.checks) if args.checks else {},
                                                   snapshot_sha256=args.snapshot_sha256)
            payload = {"ok": not any(value == "fail" for value in summary["checks"].values()), "summary": summary,
                       "results": str(args.run_dir / "results.md"),
                       "ready_for_persistence": summary["snapshot_sha256"] is not None and
                       all(summary["checks"].get(key) == "pass" for key in ("offline_gate", "heterogeneous_review"))}
            code = 0 if payload["ok"] else 1
        elif args.command == "fetch-pdf":
            payload = {"ok": True, **fetch_pdf(args.url, args.work_dir, allowlist=args.allow_domain, max_bytes=args.max_bytes)}
        elif args.command == "calibrate":
            payload = evaluate_golden_calibration(read_json(args.cases), positive_threshold=args.positive_threshold,
                                                  negative_recall_threshold=args.negative_recall_threshold)
            code = 0 if payload["ok"] else 1
        elif args.command == "run":
            payload = execute_card_pipeline(args.root, args.demand_id, review_first=args.review_first, max_rounds=args.max_rounds)
            code = 0 if payload["status"] in ("reviewing", "draft_for_review") else 1
        else:
            payload = approve_and_persist_reviewed(args.root, args.demand_ids)
            code = 0 if all(item["status"] == "draft_for_review" for item in payload) else 1
        print(json.dumps(payload, ensure_ascii=False))
        return code
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
