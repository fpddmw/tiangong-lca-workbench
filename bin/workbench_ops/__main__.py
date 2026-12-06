"""JSON CLI for local production and independently invoked downstream jobs."""
import argparse
from contextlib import redirect_stdout
import importlib
import json
from pathlib import Path
import sys

from demand_adapters import create_adapter
from execution_lease import atomic_json
from ._common import read_json
from .auditor import run_audit_cycle
from .batch_submit import plan_batch_submission, run_batch_submit_cycle
from .bundler import claim_local_bundle
from .daemon import run_scheduler_cycle
from .flow_reviewer import run_flow_review_cycle
from .return_sync import run_return_sync_cycle
from .triage import triage_backlog_batch


def _callback(name):
    if not name:
        return None
    module, separator, attribute = name.partition(":")
    if not separator or not module or not attribute:
        raise ValueError("Callback must be an explicitly configured Python module:callable")
    callback = getattr(importlib.import_module(module), attribute)
    if not callable(callback):
        raise ValueError("Configured callback is not callable")
    return callback


def _records(path):
    value = read_json(path)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("--input must contain a JSON array of objects")
    return value


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Example: PYTHONPATH=bin python3 -m workbench_ops triage --input /tmp/backlog.json. "
        "All input files are JSON; stdout contains one JSON result. No command submits during production."))
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("bundle-claim", "Claim atomic member IDs as a local bundle; rollback on conflict"),
        ("daemon", "Run one machine-locked production cycle, stopping at state=0"),
        ("audit", "Sample persisted cards and run heterogeneous read-only audits"),
        ("flow-review", "Reuse existing Flows or gate net-new candidates for an authorized promoter"),
        ("batch-submit", "Plan DAG-ordered submissions; --submitter explicitly enables execution"),
        ("return-sync", "Persist platform 20->0 feedback and idempotently reopen atomic demands"),
        ("triage", "Classify legacy inventory defects before model execution")):
        command = sub.add_parser(name, help=help_text, description=help_text)
        command.add_argument("--root", type=Path, default=Path.cwd(), help="Workbench root (default: current directory)")
        command.add_argument("--output", type=Path, help="Write full JSON result atomically; stdout reports its path and status")
        if name not in ("bundle-claim", "daemon"):
            command.add_argument("--input", required=True, type=Path, help="JSON array of candidate/record objects with demand_id")
        if name in ("bundle-claim", "daemon", "audit", "return-sync"):
            command.add_argument("--adapter", choices=("file", "feishu", "console", "github"), default="file")
            command.add_argument("--board", type=Path, help="File board path; defaults to the adapter's configured atomic board")
        if name in ("bundle-claim", "daemon"):
            command.add_argument("--assignee", required=True)
            command.add_argument("--lease-hours", type=float, default=24.0)
        if name == "bundle-claim":
            command.add_argument("member_ids", nargs="+")
            command.add_argument("--bundle-id")
            command.add_argument("--decision-sheet", type=Path, help="Local JSON object; never written as a package row to the board")
        elif name == "daemon":
            command.add_argument("--machine-id", required=True)
            command.add_argument("--shard-index", type=int, default=0)
            command.add_argument("--total-shards", type=int, default=1)
            command.add_argument("--mode", choices=("autopilot", "review-first"), default="autopilot")
        elif name == "audit":
            command.add_argument("--min-random-rate", type=float, default=0.10)
            command.add_argument("--seed", type=int, default=42)
        elif name == "flow-review":
            command.add_argument("--existing-flows", type=Path, help="Authoritative JSON list or index of existing Flows")
            command.add_argument("--promoter", help="Authorized Python module:callable(candidate) returning a state=100 readback")
        elif name == "batch-submit":
            command.add_argument("--flow-states", required=True, type=Path, help="JSON object mapping each referenced Flow UUID to state")
            command.add_argument("--in-review-count", required=True, type=int)
            command.add_argument("--max-in-review-watermark", required=True, type=int)
            command.add_argument("--submitter", help="Authorized Python module:callable(candidate) returning {state:20, review_id}; omitted = plan only")
        elif name == "return-sync":
            command.add_argument("--state-path", type=Path, help="Ledger path inside root; default .control/return_sync_ledger.json")
        elif name == "triage":
            command.add_argument("--guardrails", type=Path, help="Optional JSON guardrails object")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        # Adapter/transport diagnostics cannot corrupt the JSON stdout contract.
        with redirect_stdout(sys.stderr):
            adapter = create_adapter(args.adapter, root=args.root, board_path=args.board) if hasattr(args, "adapter") else None
            if args.command == "bundle-claim":
                payload = claim_local_bundle(args.root, adapter, args.member_ids, assignee=args.assignee,
                    lease_hours=args.lease_hours, bundle_id=args.bundle_id,
                    decision_sheet=read_json(args.decision_sheet) if args.decision_sheet else None)
            elif args.command == "daemon":
                payload = run_scheduler_cycle(args.root, adapter, machine_id=args.machine_id, assignee=args.assignee,
                    lease_hours=args.lease_hours, shard_index=args.shard_index, total_shards=args.total_shards, mode=args.mode)
            elif args.command == "audit":
                payload = run_audit_cycle(args.root, adapter, _records(args.input), min_random_rate=args.min_random_rate, seed=args.seed)
            elif args.command == "flow-review":
                payload = run_flow_review_cycle(args.root, _records(args.input),
                    existing_flows=read_json(args.existing_flows) if args.existing_flows else [], promoter=_callback(args.promoter))
            elif args.command == "batch-submit":
                kwargs = {"flow_states": read_json(args.flow_states), "in_review_count": args.in_review_count,
                          "max_in_review_watermark": args.max_in_review_watermark}
                if args.submitter:
                    payload = run_batch_submit_cycle(args.root, _records(args.input), submitter_fn=_callback(args.submitter), **kwargs)
                else:
                    payload = {**plan_batch_submission(args.root, _records(args.input), **kwargs), "plan_only": True}
            elif args.command == "return-sync":
                payload = run_return_sync_cycle(args.root, adapter, _records(args.input), state_path=args.state_path)
            else:
                payload = triage_backlog_batch(_records(args.input), guardrails=read_json(args.guardrails) if args.guardrails else None)
        ok = not (payload.get("failed") or payload.get("failures") or payload.get("rejected_cycle") or payload.get("counts", {}).get("flow_rejected")
                  or payload.get("status") in ("reconciliation_required", "rollback_pending")
                  or any(i.get("decision") == "requeue_failed" for i in payload.get("items", [])))
        if args.output:
            atomic_json(args.output, payload)
            payload = {"ok": ok, "output": str(args.output), "command": args.command}
        print(json.dumps({"ok": ok, **payload}, ensure_ascii=False))
        return 0 if ok else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
