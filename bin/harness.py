#!/usr/bin/env python3
"""Minimal host-agnostic compatibility CLI wrapping worker.py, pools.py, ledger.py, and demand.py."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import ledger  # noqa: E402
import pools  # noqa: E402
import worker  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=ROOT)
    sub = p.add_subparsers(dest='cmd', required=True)

    p_cap = sub.add_parser('work-capacity', help='Show configured pools and live concurrency slots')
    p_cap.add_argument('--host', default='pools')

    p_list = sub.add_parser('work-list', help='List units and runs from workbench ledger')
    p_list.add_argument('--task')

    p_pkgs = sub.add_parser('work-packages', help='List central packages from Feishu/board')
    p_pkgs.add_argument('--status')

    p_show = sub.add_parser('work-show', help='Inspect tasks/units/runs; optionally wait for active workers')
    p_show.add_argument('task_id', nargs='?')
    p_show.add_argument('--mine', action='store_true')
    p_show.add_argument('--wait-seconds', type=float, default=0.0)

    p_req = sub.add_parser('work-request', help='Register/update a deliverable unit in ledger')
    p_req.add_argument('--unit', '--request', dest='unit', required=True)
    p_req.add_argument('--task')
    p_req.add_argument('--title')
    p_req.add_argument('--run-dir', type=Path)

    p_disp = sub.add_parser('work-dispatch', help='Dispatch an Author worker onto a pool')
    p_disp.add_argument('--unit', '--request', dest='unit', required=True)
    p_disp.add_argument('--task')
    p_disp.add_argument('--pool', default='auto')
    p_disp.add_argument('--review-pool', default='auto')
    p_disp.add_argument('--prompt')
    p_disp.add_argument('--prompt-file', type=Path)
    p_disp.add_argument('--run-dir', type=Path)
    p_disp.add_argument('--effort')
    p_disp.add_argument('--execute', action='store_true')
    p_disp.add_argument('--detach', action='store_true')

    p_stop = sub.add_parser('work-stop', help='Stop an active worker run')
    p_stop.add_argument('--run-id')
    p_stop.add_argument('--unit', '--request', dest='unit')

    p_wait = sub.add_parser('wait', help='Block until at least one active worker finishes')
    p_wait.add_argument('--unit')
    p_wait.add_argument('--task')
    p_wait.add_argument('--timeout', '--wait-seconds', dest='timeout', type=float, default=1800.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    out: Any
    if args.cmd == 'work-capacity':
        out = pools.snapshot(root)
    elif args.cmd == 'work-list':
        ledger.reconcile_dead_runs(root)
        runs = ledger.list_runs(root, task_id=args.task)
        active_cnt = sum(1 for r in runs if r.get('status') in ('queued', 'running'))
        advisory = worker._status_poll_advisory(root, active_cnt)
        out = {
            'units': ledger.list_units(root, task_id=args.task),
            'runs': runs,
            **({'advisory': advisory} if advisory else {}),
        }
    elif args.cmd == 'work-packages':
        import central_packages
        out = central_packages.list_packages(root)
    elif args.cmd == 'work-show':
        if args.wait_seconds and args.wait_seconds > 0:
            wait_res = worker.wait_for_runs(root, task_id=args.task_id, timeout_seconds=args.wait_seconds)
            advisory = None
        else:
            ledger.reconcile_dead_runs(root)
            wait_res = None
            active_cnt = len(ledger.list_runs(root, task_id=args.task_id, statuses=('queued', 'running')))
            advisory = worker._status_poll_advisory(root, active_cnt)
        out = {
            'units': ledger.list_units(root, task_id=args.task_id),
            'runs': ledger.list_runs(root, task_id=args.task_id),
            **({'wait': wait_res} if wait_res is not None else {}),
            **({'advisory': advisory} if advisory else {}),
        }
    elif args.cmd == 'work-request':
        out = ledger.upsert_unit(
            root,
            args.unit,
            task_id=args.task,
            title=args.title,
            run_dir=str(args.run_dir) if args.run_dir else None,
        )
    elif args.cmd == 'work-dispatch':
        prompt = args.prompt_file.read_text(encoding='utf-8') if args.prompt_file else args.prompt
        out = worker.dispatch_worker(
            root,
            unit_id=args.unit,
            task_id=args.task,
            pool=args.pool,
            review_pool=args.review_pool,
            prompt=prompt,
            run_dir=args.run_dir,
            effort=args.effort,
            detach=args.detach,
        )
    elif args.cmd == 'work-stop':
        if args.run_id:
            out = worker.stop_run(root, args.run_id)
        elif args.unit:
            active = ledger.list_runs(root, unit_id=args.unit, statuses=('queued', 'running'))
            out = {'stopped': [worker.stop_run(root, r['run_id']) for r in active]}
        else:
            raise ValueError('Specify --run-id or --unit.')
    elif args.cmd == 'wait':
        out = worker.wait_for_runs(root, unit_id=args.unit, task_id=args.task, timeout_seconds=args.timeout)
    else:
        raise ValueError(f'Unknown command: {args.cmd}')
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
