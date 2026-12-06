"""Offline Module E JSON CLI; writes are explicit and no network calls are made."""
import argparse
import json
from pathlib import Path
import sys
from subprocess import SubprocessError

from jsonschema.exceptions import ValidationError
from agent_execution._common import atomic_text
from ._common import atomic_json, read_json, sanitize
from .common_sense_sidecar import prepare_common_sense_batch, summarize_common_sense_responses
from .dataset_builder import build_dataset, verify_hygiene_equivalence
from .evidence_anchors import validate_evidence_anchors
from .lcia_sanity import run_lcia_sanity_screen
from .rule_proposals import apply_rule_proposal, requeue_matching_parked_cards
from .weekly_report import build_weekly_report


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Example: PYTHONPATH=bin python3 -m workbench_quality weekly-report telemetry.json --week 2026-49 --output report.json"))
    sub = parser.add_subparsers(dest="command", required=True)
    anchors = sub.add_parser("validate-anchors", help="Verify source hashes/schema; --allow-fallback checks legacy originals")
    anchors.add_argument("run_dir", type=Path)
    anchors.add_argument("--allow-fallback", action="store_true")
    rule = sub.add_parser("apply-rule", help="Atomically apply one reviewed proposal JSON object to Git-tracked rules")
    rule.add_argument("proposal", type=Path)
    rule.add_argument("--root", type=Path, default=Path.cwd())
    requeue = sub.add_parser("requeue-parked", help="Reopen parked/deferred local cards matching newly active rules")
    requeue.add_argument("--root", type=Path, default=Path.cwd())
    requeue.add_argument("--records", type=Path, help="Optional JSON list instead of scanning workspace/runs")
    requeue.add_argument("--dry-run", action="store_true", help="List matches without writing local state")
    weekly = sub.add_parser("weekly-report", help="Read {run_records,audit_reports,console_batches,rule_proposals}; counts use no LLM")
    weekly.add_argument("input", type=Path)
    weekly.add_argument("--week", required=True, help="ISO week YYYY-WW, e.g. 2026-49")
    weekly.add_argument("--root", type=Path, default=Path.cwd())
    weekly.add_argument("--seed", type=int, default=42)
    common = sub.add_parser("common-sense", help="Prepare a dataset JSON list, or summarize Batch result JSON/JSONL with --responses")
    common.add_argument("input", type=Path)
    common.add_argument("--responses", action="store_true")
    common.add_argument("--prompt-version", default="v1")
    common.add_argument("--output-dir", type=Path, help="Write batch-input.jsonl, compact-candidates.json and field-map.json")
    lcia = sub.add_parser("lcia-sanity", help="Direct-only EF 3.1 magnitude screen; optionally merge advisory SUMMARY.sidecars")
    lcia.add_argument("input", type=Path)
    lcia.add_argument("--factors", type=Path, help="JSON dictionary of exact flow keys to {factor,unit,compartment}")
    lcia.add_argument("--peers", type=Path, help="JSON list with the same functional basis and boundary")
    lcia.add_argument("--min-peer-samples", type=int, default=5)
    lcia.add_argument("--summary", type=Path)
    builder = sub.add_parser("build-dataset", help="Build Process/Source canonical JSON from bilingual spec; --use-sdk uses configured runtime")
    builder.add_argument("input", type=Path)
    builder.add_argument("--dataset-type", choices=("process", "source"), default="process")
    builder.add_argument("--use-sdk", action="store_true")
    for command in (anchors, rule, requeue, weekly, common, lcia, builder):
        command.add_argument("--output", type=Path, help="Atomically save full JSON; stdout contains only a bounded receipt")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate-anchors":
            result = validate_evidence_anchors(args.run_dir, require_anchors=not args.allow_fallback)
        elif args.command == "apply-rule":
            path = apply_rule_proposal(args.root, read_json(args.proposal))
            result = {"ok": True, "rules_path": str(path), "next_action": "Review git diff; sync rules through your normal Git workflow."}
        elif args.command == "requeue-parked":
            result = requeue_matching_parked_cards(args.root, parked_records=read_json(args.records) if args.records else None, dry_run=args.dry_run)
        elif args.command == "weekly-report":
            payload = read_json(args.input)
            result = build_weekly_report(args.root, week_label=args.week, seed=args.seed,
                run_records=payload["run_records"], audit_reports=payload.get("audit_reports", []),
                console_batches=payload.get("console_batches"), rule_proposals=payload.get("rule_proposals"))
        elif args.command == "common-sense":
            if args.input.suffix == ".jsonl":
                payload = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines() if line.strip()]
            else:
                payload = read_json(args.input)
            if args.responses:
                result = summarize_common_sense_responses(payload)
            else:
                result = prepare_common_sense_batch(payload, prompt_version=args.prompt_version)
                if args.output_dir:
                    directory = args.output_dir
                    atomic_json(directory / "field-map.json", result["field-map.json"])
                    atomic_json(directory / "compact-candidates.json", result["candidates"])
                    atomic_text(directory / "batch-input.jsonl", "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in result["requests"]))
                    result = {"ok": True, "sidecar_only": True, "requests": len(result["requests"]), "output_dir": str(directory)}
        elif args.command == "lcia-sanity":
            result = run_lcia_sanity_screen(read_json(args.input),
                characterization_factors=read_json(args.factors) if args.factors else None,
                peer_magnitudes=read_json(args.peers) if args.peers else None,
                min_peer_samples=args.min_peer_samples, summary_path=args.summary)
        else:
            dataset = build_dataset(read_json(args.input), dataset_type=args.dataset_type, use_sdk=args.use_sdk)
            result = {"dataset": dataset, **verify_hygiene_equivalence(dataset)}
        ok = result.get("ok", True)
        if args.output:
            atomic_json(args.output, result)
            result = {"ok": ok, "output_path": str(args.output), "complete": True}
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
        return 0 if ok else 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ValidationError, SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": sanitize(str(exc)),
              "next_action": "Check the input shape and paths with this command's --help, then retry."}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
