#!/usr/bin/env python3
"""Transport one authorized fresh work-dispatch outside the lead's invocation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import uuid4

from agent_base import child_environment, digest
from execution_lease import ExecutionBusy, FileLock, atomic_json, matches, process_identity
import harness_tasks as tasks
import run_worker


def _directory(root, request_id):
    return Path(root) / '.control/production/dispatch' / digest(request_id.encode())


def launch(root, actor, request, config_ref):
    request_id = request['id']
    tasks.admission(root, request['task_id'], actor, request_id=request_id, side_effect=True)
    directory = _directory(root, request_id)
    receipt = directory / 'dispatch.json'
    execution = directory / 'execution.json'
    stdout = directory / 'dispatch.stdout'
    stderr = directory / 'dispatch.stderr'
    details = {'request_id': request_id, 'receipt_path': str(receipt),
               'stdout_path': str(stdout), 'stderr_path': str(stderr)}
    with FileLock(root, ['detached-work-dispatch', request_id]):
        if original := run_worker._selected_run(root, request_id):
            return {'request_id': request_id, 'state': 'original_run_exists', 'run_id': original['id']}
        ref = tasks.evidence_ref(root, config_ref)
        binding = {'request_id': request_id, 'task_id': request['task_id'], 'plan_revision': request['plan_revision'],
                   'config_ref': ref, 'actor': actor}
        saved = json.loads(receipt.read_bytes()) if receipt.exists() else None
        if saved is not None:
            if saved['binding']['config_ref'] != ref:
                raise ValueError('Detached dispatch retains the exact original configuration.')
            child = saved.get('child')
            owner = 'child' if child is not None else 'manager'
            alive = matches(saved.get(owner))
            if alive is True:
                return {**details, 'state': 'dispatch_pending'}
            if alive is None:
                return {**details, 'state': 'dispatch_unknown', 'reason': owner + '_identity_unverified'}
        try:
            with FileLock(root, ['detached-work-execution', request_id]):
                if original := run_worker._selected_run(root, request_id):
                    return {'request_id': request_id, 'state': 'original_run_exists', 'run_id': original['id']}
                # The child claims under this same lock before entering the runtime.
                # A child in the spawn window must validate the new attempt ID.
                if execution.exists():
                    return {**details, 'state': 'dispatch_unknown', 'reason': 'execution_claimed_without_run',
                            'execution_path': str(execution)}
                if saved is not None and 'attempt_id' not in saved and (
                        saved.get('child') is not None or any(path.exists() and path.stat().st_size for path in (stdout, stderr))):
                    return {**details, 'state': 'dispatch_unknown', 'reason': 'legacy_execution_unverified'}
                attempt = {'attempt_id': uuid4().hex, 'binding': binding, 'manager': process_identity(os.getpid())}
                atomic_json(receipt, attempt)
        except ExecutionBusy:
            return {**details, 'state': 'dispatch_unknown', 'reason': 'execution_lock_held'}
        try:
            with stdout.open('ab') as out, stderr.open('ab') as err:
                child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--root', str(root),
                    '--request', request_id, '--attempt-id', attempt['attempt_id']],
                    env=child_environment(), cwd=root, stdin=subprocess.DEVNULL,
                    stdout=out, stderr=err, start_new_session=True, close_fds=True)
        except OSError:
            receipt.unlink()
            raise
        atomic_json(receipt, {**attempt, 'child': process_identity(child.pid)})
        threading.Thread(target=child.wait, name='dispatch-reaper', daemon=True).start()
    return {**details, 'state': 'dispatch_pending'}


def run(root, request_id, attempt_id=None):
    directory = _directory(root, request_id)
    with FileLock(root, ['detached-work-execution', request_id]):
        receipt = json.loads((directory / 'dispatch.json').read_bytes())
        if receipt.get('attempt_id') != attempt_id:
            return {'request_id': request_id, 'state': 'dispatch_superseded'}
        if (directory / 'execution.json').exists():
            return {'request_id': request_id, 'state': 'dispatch_already_claimed'}
        binding = receipt['binding']
        request = tasks.read_request(root, request_id)
        if (binding['request_id'] != request_id or binding['task_id'] != request['task_id']
                or binding['plan_revision'] != request['plan_revision']):
            raise ValueError('The original detached dispatch no longer binds this assignment.')
        if request['kind'] == 'plan' and not request['independent']:
            task = tasks.read_task(root, request['task_id'])['task']
            if tasks.native_key(task['owner_actor']) != tasks.native_key(binding['actor']):
                raise ValueError('Task lead changed before detached dispatch.')
        ref = tasks.evidence_ref(root, binding['config_ref'])
        atomic_json(directory / 'execution.json', {'attempt_id': attempt_id, 'child': process_identity(os.getpid())})
        return run_worker.programmatic(root, request_id, config_path=ref['path'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--request', required=True)
    parser.add_argument('--attempt-id')
    args = parser.parse_args()
    print(json.dumps(run(args.root.resolve(strict=True), args.request, args.attempt_id), ensure_ascii=False))
