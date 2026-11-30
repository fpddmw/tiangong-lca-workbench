"""Deliver actionable lead cards to an explicitly bound local external bridge."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import stat
import time

from execution_lease import FileLock
import harness_tasks as tasks
import harness_wave

ROUTE = 'lead-wakeup-route'
ACK = 'lead-wakeup-ack'
POLL_SECONDS = 5


def _socket_path(path):
    path = Path(path).resolve(strict=True)
    metadata = path.stat()
    if not stat.S_ISSOCK(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
        raise ValueError('Use a local Unix socket owned by this user with owner-only permissions.')
    return str(path)


def bind(root, actor, task_id, path):
    from harness_scope import _owner
    actor = tasks.verified_actor(root, actor)
    route = {'target': list(tasks.native_key(actor)), 'socket': _socket_path(path)}
    with tasks.transaction(root) as c:
        task = tasks._row(c, 'work_tasks', task_id)
        _owner(c, task, actor)
        if route != _route(c, task_id):
            tasks._event(c, task, ROUTE, actor, route)
    from dsh_recovery_host import wake
    wake(Path(root))
    return {'task_id':task_id, **route}


def _route(c, task_id):
    row = c.execute('SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=? ORDER BY id DESC LIMIT 1',
                    (task_id, ROUTE)).fetchone()
    return json.loads(row[0]) if row else None


def registered(root):
    with closing(tasks._connect(root, True)) as c:
        if not tasks._exists(c, 'work_task_events'):
            return []
        return [row[0] for row in c.execute("""SELECT DISTINCT e.task_id
            FROM work_task_events e JOIN work_tasks t ON t.id=e.task_id
            WHERE e.kind=? AND t.state='active'""", (ROUTE,))]


def _stopped(c, task, item):
    request_id = item.get('request_id')
    if not request_id:
        return False
    request = tasks._row(c, 'work_requests', request_id)
    related = [request_id]
    if request['independent']:
        related.append(request['parent_request_id'])
    controls = tasks._delegation_decisions(c, task['id'])
    for ident in related:
        latest = c.execute('SELECT stop_requested,outcome FROM work_runs WHERE request_id=? '
                           'ORDER BY created_at DESC,id DESC LIMIT 1', (ident,)).fetchone()
        if controls.get(ident, {}).get('action') == 'end' or latest and (
                latest['stop_requested'] or latest['outcome'] == 'stopped'):
            return True
    return False


def _send(path, event):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        connection.connect(_socket_path(path))
        connection.sendall((tasks._json(event) + '\n').encode())
        with connection.makefile('rb') as stream:
            return json.loads(stream.readline(4096)) == {'ack':event['id']}


def _active_route(c, task):
    if task['state'] == 'active':
        route = _route(c, task['id'])
        if route and route['target'] == list(tasks.native_key(task['owner_actor'])):
            return route
    return None


def _acknowledged(c, task_id, ident):
    return c.execute("""SELECT 1 FROM work_task_events WHERE task_id=? AND kind=?
                       AND json_extract(payload_json, '$.id')=? LIMIT 1""",
                     (task_id, ACK, ident)).fetchone() is not None


def _project(root, task_id):
    from harness_scope import projection

    with closing(tasks._connect(root, True)) as c:
        c.execute('BEGIN')
        task = tasks._row(c, 'work_tasks', task_id)
        route = _active_route(c, task)
        if route is None:
            return None, []
        scope = projection(c, root, task_id, compact=True)
        cards = harness_wave.project(c, root, task, scope, actor=json.loads(task['owner_actor']))['actionable']
        acknowledged = {json.loads(row[0])['id'] for row in c.execute(
            'SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=?', (task_id, ACK))}
        pending = []
        for item in cards:
            ident = harness_wave._digest([task_id, harness_wave._display_key(item),
                                        harness_wave._signature(item), route['target']])
            if ident in acknowledged or _stopped(c, task, item):
                continue
            event = {'schema':'workbench.lead-wakeup.v1','id':ident,'task_id':task_id,'target':route['target'],
                     'card': {key:item[key] for key in
                              ('item_id','action','object','request_id','return_id','source_ref','reason') if key in item}}
            pending.append((item, event))
        return route, pending


def flush(root):
    """Reproject durable actionable state after restart and record exact acknowledgements."""
    sent = []
    actor = tasks.verified_actor(root)
    for task_id in registered(root):
        try:
            # Serialize local producers without reserving the ledger writer.
            with FileLock(root, ['lead-wakeup', task_id]):
                route, pending = _project(root, task_id)
                for item, event in pending:
                    ident = event['id']
                    with closing(tasks._connect(root, True)) as c:
                        c.execute('BEGIN')
                        task = tasks._row(c, 'work_tasks', task_id)
                        if _active_route(c, task) != route:
                            break
                        if _acknowledged(c, task_id, ident) or _stopped(c, task, item):
                            continue
                    # The bridge persists the ID before acknowledging, including on retries.
                    if not _send(route['socket'], event):
                        break
                    with tasks.transaction(root, timeout=1) as c:
                        if _acknowledged(c, task_id, ident):
                            continue
                        task = tasks._row(c, 'work_tasks', task_id)
                        tasks._event(c, task, ACK, actor, {'id':ident,'target':route['target']})
                    sent.append(ident)
        except (OSError, ValueError, sqlite3.Error):
            continue  # Unacknowledged decisions stay visible and are retried.
    return sent


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--once', action='store_true', help='Deliver pending cards once and report acknowledged IDs')
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if args.once:
        print(json.dumps({'acknowledged':flush(root)}))
    else:
        while True:
            flush(root)
            time.sleep(POLL_SECONDS)
