#!/usr/bin/env python3
"""Transport one authorized fresh work-dispatch outside the lead's invocation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from agent_base import child_environment, digest
from execution_lease import FileLock, atomic_json, matches, process_identity
import harness_tasks as tasks
import run_worker


def _directory(root, request_id):
    return Path(root) / '.control/production/dispatch' / digest(request_id.encode())


def launch(root, actor, request, config_ref):
    request_id = request['id']
    tasks.admission(root, request['task_id'], actor, request_id=request_id, side_effect=True)
    directory = _directory(root, request_id)
    receipt = directory / 'dispatch.json'
    with FileLock(root, ['detached-work-dispatch', request_id]):
        if original := run_worker._selected_run(root, request_id):
            return {'request_id': request_id, 'state': 'original_run_exists', 'run_id': original['id']}
        ref = tasks.evidence_ref(root, config_ref)
        binding = {'request_id': request_id, 'task_id': request['task_id'], 'plan_revision': request['plan_revision'],
                   'config_ref': ref, 'actor': actor}
        if receipt.exists():
            saved = json.loads(receipt.read_bytes())
            if saved['binding']['config_ref'] != ref:
                raise ValueError('Detached dispatch retains the exact original configuration.')
            if saved.get('child') is None or matches(saved['child']) is not False:
                return {'request_id': request_id, 'state': 'dispatch_pending', 'receipt_path': str(receipt)}
        atomic_json(receipt, {'binding': binding, 'manager': process_identity(os.getpid())})
        try:
            with (directory / 'dispatch.stdout').open('ab') as out, (directory / 'dispatch.stderr').open('ab') as err:
                child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--root', str(root),
                    '--request', request_id], env=child_environment(), cwd=root, stdin=subprocess.DEVNULL,
                    stdout=out, stderr=err, start_new_session=True, close_fds=True)
        except OSError:
            receipt.unlink()
            raise
        atomic_json(receipt, {'binding': binding, 'child': process_identity(child.pid)})
        threading.Thread(target=child.wait, name='dispatch-reaper', daemon=True).start()
    return {'request_id': request_id, 'state': 'dispatch_pending', 'receipt_path': str(receipt),
            'stdout_path': str(directory / 'dispatch.stdout'), 'stderr_path': str(directory / 'dispatch.stderr')}


def run(root, request_id):
    with FileLock(root, ['detached-work-execution', request_id]):
        binding = json.loads((_directory(root, request_id) / 'dispatch.json').read_bytes())['binding']
        request = tasks.read_request(root, request_id)
        if (binding['request_id'] != request_id or binding['task_id'] != request['task_id']
                or binding['plan_revision'] != request['plan_revision']):
            raise ValueError('The original detached dispatch no longer binds this assignment.')
        if request['kind'] == 'plan' and not request['independent']:
            task = tasks.read_task(root, request['task_id'])['task']
            if tasks.native_key(task['owner_actor']) != tasks.native_key(binding['actor']):
                raise ValueError('Task lead changed before detached dispatch.')
        ref = tasks.evidence_ref(root, binding['config_ref'])
        return run_worker.programmatic(root, request_id, config_path=ref['path'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--request', required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.root.resolve(strict=True), args.request), ensure_ascii=False))
