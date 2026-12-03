"""Workspace host admission, with independent Devin and DSH role queues.

The queue owns waiting/reservations, never business or native execution state.
Original run metadata and OS ownership determine occupancy, including old runs.
"""
import contextlib
from collections import defaultdict, deque
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from uuid import uuid4

import execution_lease as execution
import harness_tasks as tasks
from agent_base import StopRequested
from env_run import runtime_config_path

LIMITS = {'author': 6, 'review': 6, 'total': 12}
POLICY = 'six-per-role-fifo-v1'
PREVIOUS_POLICY = 'unified-four-fifo-v1'
PILOT_POLICY = 'provider-four-eligible-fifo-v1'
PILOT_LIMITS = {'author':3,'review':3,'total':4}
EIGHT_SEAT_POLICY = 'provider-eight-eligible-fifo-v1'
CLUSTER = 'tiangong-cluster'
CLUSTER_LIMITS = {'author': 5, 'review': 5, 'total': 8}
CLUSTER_CAP_CONFIG = 'tiangong_cluster_max_concurrency'
DEVIN_CAP_CONFIG = 'devin_max_concurrency'
PROVIDER_LIMITS = {PILOT_POLICY: PILOT_LIMITS, EIGHT_SEAT_POLICY: CLUSTER_LIMITS}
POLL_SECONDS = .2
OBSERVATION_SECONDS = 1.
OBSERVATION_SCHEMA = 'htam.dsh-execution-observation.v4'
SCHEMA = 'htam.dsh-capacity.v1'
DEVIN_SCHEMA = 'htam.devin-capacity.v1'
DEVIN_OBSERVATION_SCHEMA = 'htam.devin-execution-observation.v1'


DSH = 'deepseek_harness'
DEVIN = 'devin_cli'
POOL_NAMES = {DSH: 'dsh', DEVIN: 'devin'}


def _paths(root, host=DSH):
    control = Path(root) / '.control'
    name = POOL_NAMES[host] + '-capacity'
    return tuple(control / (name + suffix) for suffix in ('.json', '.lock', '-observed.json'))


def _accounting_home(root, host):
    return _paths(root,host)[0].with_suffix('.pending')


def flush_accounting(root,host=DSH):
    """Try a brief writer acquisition. The original transition time survives retries."""
    paths = sorted(_accounting_home(root,host).glob('*.json'))
    if not paths:
        return True
    batch = paths[:32]
    facts = [fact for path in batch if (fact := _read(path)) is not None]
    try:
        with tasks.transaction(root,timeout=.025) as c:
            for fact in facts:
                actor=tasks._actor(root,fact['actor'],observed=True)
                tasks._record_capacity(c,root,actor,fact['payload'],observed_at=fact['at'])
    except sqlite3.OperationalError as exc:
        if not tasks.write_contention(exc):
            raise
        return False
    for path in batch:
        path.unlink(missing_ok=True)
    return len(batch)==len(paths)


def record_capacity(root,actor,payload,*,host=DSH):
    # The original queue lock orders these receipts. Queue transitions remain
    # available even if SQLite cannot publish an observation at that instant.
    at=tasks._now()
    path=_accounting_home(root,host)/(at+'-'+uuid4().hex+'.json')
    execution.atomic_json(path,{'at':at,'actor':actor,'payload':payload})
    if not flush_accounting(root,host):
        from dsh_recovery_host import wake
        wake(Path(root))


def _read(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def _queue(root, host=DSH):
    schema = SCHEMA if host == DSH else DEVIN_SCHEMA
    value = _read(_paths(root, host)[0], {'schema': schema, 'policy': POLICY, 'next_sequence': 1, 'entries': []})
    if value.get('schema') != schema or not isinstance(value.get('entries'), list):
        raise ValueError(f'Original {host} capacity queue is unreadable; preserve it for recovery.')
    if value.get('policy') in PROVIDER_LIMITS and (not isinstance(value.get('pilot_provider'),str) or not value['pilot_provider']):
        raise ValueError('The pilot queue is missing its original provider identity.')
    return value


def policy_ready(queue):
    return queue.get('policy') in (POLICY,*PROVIDER_LIMITS) or (queue.get('policy')==PREVIOUS_POLICY
        and queue.get('admission_policy')==POLICY)


def is_pilot_provider(root, provider):
    queue = _queue(root)
    return bool(provider and queue.get('policy') in PROVIDER_LIMITS and queue.get('pilot_provider') == provider)


def recovery_enabled(root, provider):
    if not provider:
        return False
    queue = _queue(root)
    return recovery_managed(root, provider) or (
        queue.get('policy') in PROVIDER_LIMITS and queue.get('pilot_provider') == provider)


def recovery_managed(root, provider):
    config = _read(Path(root) / '.control/dsh-recovery.json', {})
    return bool(provider and config.get('provider') == provider)


def current_ticket(entry):
    return entry.get('policy') in (POLICY,*PROVIDER_LIMITS) or entry.get('admission_policy') in (POLICY,*PROVIDER_LIMITS)


def _finish_protocol_handoff(queue):
    # Already-loaded four-seat managers still read the original wire tag.
    # Retire it only after their tickets have naturally gone; do not reload or
    # interrupt their native executions. All new admissions use role limits.
    if (queue.get('policy')==PREVIOUS_POLICY and policy_ready(queue)
            and all(current_ticket(e) for e in queue['entries'])):
        queue['policy']=POLICY
        for entry in queue['entries']:entry['policy']=POLICY
        return True
    return False


@contextlib.contextmanager
def _lock(root, guard=lambda: None, *, host=DSH):
    path = _paths(root, host)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    os.set_inheritable(fd, False)
    try:
        while True:
            guard()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(POLL_SECONDS)
        yield
    finally:
        os.close(fd)


def _processes():
    command = ['ps', '-axo', 'uid=,pid=,ppid=,pgid=,stat=,lstart=']
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as helper:
        try:
            stdout, stderr = helper.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            helper.kill(); helper.communicate()
            raise
        if helper.returncode:
            raise subprocess.CalledProcessError(helper.returncode, command, stderr=stderr)
    result = {}
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) != 10:
            raise ValueError('Incomplete OS capacity observation')
        if int(parts[0]) == os.getuid() and not parts[4].startswith('Z'):
            result[int(parts[1])] = {'pid': int(parts[1]), 'ppid': int(parts[2]),
                                   'pgid': int(parts[3]), 'start': ' '.join(parts[5:])}
    result.pop(helper.pid, None)
    return result


def _matches(record, processes, boot):
    if not record or not record.get('pid'):
        return False
    current = processes.get(record['pid'])
    if not current:
        return False
    if not record.get('start') or not record.get('boot') or not boot:
        return None
    return (record['start'], record['boot']) == (current['start'], boot)


def _writer_paths(root, config_ref, native_id):
    if not native_id or not all(c.isalnum() or c in '-_' for c in native_id):
        return []
    config = json.loads(Path(tasks.evidence_ref(root, config_ref)['path']).read_bytes())
    return [str(path) for host in config.get('hosts', {}).values()
            if host.get('adapter') == 'dsh-headless' and host.get('dsh_home')
            for path in (Path(host['dsh_home']) / 'sessions').glob('*/' + native_id + '/session.lock')]


def _provider(root, config_ref, role):
    config=json.loads(Path(tasks.evidence_ref(root,config_ref)['path']).read_bytes())
    key=config.get('roles',{}).get(role,{}).get('provider')
    return config.get('providers',{}).get(key,{}).get('dsh_provider')


def _catalog(root, prior, host=DSH):
    """Cache only exact original launch coordinates, never live occupancy."""
    from harness_package import launch_spec
    result = {}
    with contextlib.closing(tasks._connect(root, True)) as c:
        rows = c.execute('''SELECT r.*,q.independent,q.recipient_role FROM work_runs r
            JOIN work_requests q ON q.id=r.request_id WHERE r.target_host=?
            ORDER BY r.created_at,r.id''', (host,)).fetchall()
    for raw in rows:
        run = tasks._decode(raw)
        signature = hashlib.sha256(tasks._json([run['input_refs'], run.get('native_identity'),
                                                 run['independent'],run['recipient_role']]).encode()).hexdigest()
        old = prior.get(run['id'])
        if old and old['signature'] == signature and 'writer_paths' in old and 'provider' in old:
            result[run['id']] = old
            continue
        # File names narrow reading cost only; launch_spec still verifies bytes
        # and the exact original run/request binding.
        narrowed = [r for r in run['input_refs'] if Path(r.get('path', '')).name.startswith('launch')]
        spec = launch_spec(root, {**run, 'input_refs': narrowed or run['input_refs']})
        if not spec and narrowed:
            spec = launch_spec(root, run)
        native = run.get('native_identity') or {}
        native_id = native.get('id') or spec.get('requested_session_id')
        writer_paths, provider = [], None
        try:
            if host == DSH:
                writer_paths = _writer_paths(root, run['config_ref'], native_id)
                provider = _provider(root,run['config_ref'],'scientific_reviewer' if run['independent'] else run['recipient_role'])
        except (OSError, ValueError):
            writer_paths = []
            provider = None  # Unknown occupancy still consumes a pilot reservation.
        result[run['id']] = {'signature': signature, 'run_id': run['id'], 'request_id': run['request_id'],
            'kind': 'review' if run['independent'] else 'author', 'provider':provider,
            'native_session': native_id, 'writer_paths': writer_paths,
            'execution_path': str(execution.metadata_path(spec['evidence_home'], run['id'])) if spec.get('evidence_home') else None}
    return result


def _writer(path):
    return execution.native_writer(path)


def _never_admitted(root, run_id, ticket, metadata):
    if ticket:
        return (ticket['phase'] == 'queued' and not ticket.get('wait_token')
                and ticket['manager'] == metadata.get('manager'))
    with contextlib.closing(tasks._connect(root, True)) as connection:
        last = connection.execute(
            "SELECT json_extract(payload_json, '$.phase') FROM work_run_events "
            "WHERE run_id=? AND kind='capacity' ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
    return bool(last and last[0] in ('abandoned', 'cancelled_before_start'))


def _observe_devin(root, old):
    # ACP persists every run's original manager, child and client tool groups.
    # Existing pre-admission runs have these same leases, including on resume.
    catalog = _catalog(root, old.get('catalog', {}), DEVIN)
    processes, boot = _processes(), execution.boot_identity()
    occupied, finished, exited_files = [], [], {}
    tickets = {e['run_id']: e for e in _queue(root, DEVIN)['entries']}
    for rid, row in catalog.items():
        path = Path(row['execution_path']) if row['execution_path'] else None
        reason = 'launch_ownership_unverified'
        if path:
            try:
                stamp = path.stat()
                key = [stamp.st_ino, stamp.st_mtime_ns]
                if old.get('exited_files', {}).get(rid) == key:
                    finished.append(rid)
                    exited_files[rid] = key
                    continue
                meta = json.loads(path.read_bytes())
                if (meta.get('run_id'), meta.get('request_id')) != (rid, row['request_id']):
                    raise ValueError('Execution metadata belongs to another run')
                if meta.get('phase') == 'settled':
                    state = 'exited'
                elif _matches(meta.get('child'), processes, boot) is True:
                    state, reason = 'active', 'original_native_process'
                else:
                    state = execution.execution_observation(path)['state']
                    if (state == 'unknown' and meta.get('phase') == 'launch_intent'
                            and not meta.get('child') and not meta.get('tools')
                            and _matches(meta.get('manager'), processes, boot) is False):
                        if _never_admitted(root, rid, tickets.get(rid), meta):
                            state = 'exited'  # The original transport died before obtaining a seat.
                    if state == 'active':
                        reason = ('original_manager_starting' if not meta.get('child')
                                  else 'original_manager_or_process_group')
                if state == 'exited':
                    finished.append(rid)
                    exited_files[rid] = key
                    continue
            except (OSError, ValueError):
                pass  # Keep a reservation while execution ownership is unknown.
        occupied.append({**row, 'reason': reason})
    return {'schema': DEVIN_OBSERVATION_SCHEMA, 'at': time.time(), 'boot': boot,
            'occupied': occupied, 'catalog': catalog, 'processes': list(processes.values()),
            'marked_runs': [], 'finished_runs': finished, 'exited_files': exited_files,
            'attribution_issues': []}


def _observe(root, *, cached=True, save=False, host=DSH):
    """One shared short-lived OS scan. No native query or model invocation."""
    path = _paths(root, host)[2]
    old = _read(path, {})
    schema = OBSERVATION_SCHEMA if host == DSH else DEVIN_OBSERVATION_SCHEMA
    if cached and old.get('schema')==schema and old.get('boot') == execution.boot_identity() and 0 <= time.time() - old.get('at', 0) < OBSERVATION_SECONDS:
        return old
    if host == DEVIN:
        value = _observe_devin(root, old)
        if save:
            execution.atomic_json(path, value)
        return value
    sampled_from = time.time()
    processes, boot = _processes(), execution.boot_identity()
    by_session, by_run, checked, markers_by_pid = {}, {}, {}, {}
    for _ in range(3):
        for pid, process in processes.items():
            if checked.get(pid) == process:
                continue
            try:
                markers_by_pid[pid] = execution._process_markers(pid)
                checked[pid] = process
            except (OSError, ValueError):
                markers_by_pid.pop(pid, None)
        current = _processes()
        issues = [pid for pid in current if checked.get(pid) != current[pid]]
        processes = current
        if not issues:
            break
    for pid, process in processes.items():
        if checked.get(pid) != process:
            continue
        markers = markers_by_pid[pid]
        session = markers.get('DSH_SESSION_ID')
        for ident in [session, *markers.get('session_arguments', [])]:
            if ident:
                by_session.setdefault(ident, []).append(pid)
        if markers.get('HTAM_DSH_CAPACITY_ROOT') == str(Path(root).resolve()):
            if ident := markers.get('HTAM_DSH_CAPACITY_RUN_ID'):
                by_run.setdefault(ident, []).append(pid)
    catalog = _catalog(root, old.get('catalog', {}))
    occupied, finished, closed_sessions = [], [], set()
    groups = {p['pgid'] for p in processes.values()}
    for record in catalog.values():
        try:
            meta = _read(Path(record['execution_path']), {}) if record['execution_path'] else {}
        except (OSError, ValueError):
            meta = {}  # A broken legacy receipt alone is not actual execution.
        child, manager = meta.get('child'), meta.get('manager')
        native = record['native_session']
        if (meta.get('run_id') == record['run_id'] and meta.get('request_id') == record['request_id']
                and meta.get('model_closed') is True):
            finished.append(record['run_id'])
            if native and (_matches(child, processes, boot) is True or by_run.get(record['run_id'])):
                closed_sessions.add(native)
            continue
        reason = None
        if _matches(child, processes, boot) is True:
            reason = 'original_native_process'
        elif (child and child.get('boot') == boot and child.get('pgid') in groups
              and not execution.reused_group_leader(child, {**processes.get(child['pid'], {}), 'boot': boot})):
            reason = 'launch_ownership_unverified' if child['pid'] in processes else 'original_process_group'
        elif by_run.get(record['run_id']) or native and by_session.get(native):
            reason = 'original_session_or_run_process'
        elif not child and meta.get('phase') != 'settled' and _matches(manager, processes, boot) is not False:
            reason = 'original_manager_starting' if _matches(manager,processes,boot) is True else 'launch_ownership_unverified'
        elif child and meta.get('phase') == 'spawned' and manager and _matches(manager, processes, boot) is not False:
            # The OS sample can predate the child's registration. Only settle
            # this live manager's ticket after an exact, fresh group check.
            state = execution.original_group(child)['state']
            if state != 'exited':
                reason = 'original_process_group' if state == 'active' else 'launch_ownership_unverified'
        if reason is None:
            writers=[_writer(path) for path in record.get('writer_paths',[])]
            if True in writers:reason='native_writer_owner_unattributed'
            elif None in writers:reason='native_writer_ownership_unverified'
        if reason:
            occupied.append({**record, 'reason': reason})
        elif child or meta.get('phase') == 'settled':
            finished.append(record['run_id'])
    value = {'schema':OBSERVATION_SCHEMA,'at': time.time(), 'sampled_from': sampled_from,
             'boot': boot, 'occupied': occupied, 'catalog': catalog,
             'processes': list(processes.values()), 'marked_runs': sorted(by_run),
             'closed_model_sessions': sorted(closed_sessions),
             'finished_runs': finished, 'attribution_issues': issues}
    if save:
        execution.atomic_json(path, value)
    return value


def _pending_wait(entry):
    return entry['phase'] in ('waiting_review', 'waiting_retry', 'queued') and bool(entry.get('wait_token'))


def _wait_metadata(queue, entry):
    retry = entry.get('model_retry') is True
    if entry.get('policy') != queue.get('policy') or not (retry or entry['kind'] == 'author'):
        return None
    try:
        meta = _read(Path(entry['execution_path']), {})
        wait = meta.get('capacity_wait') or {}
        if (meta.get('run_id') == entry['run_id'] and meta.get('request_id') == entry['request_id']
                and meta.get('manager') == entry['manager'] and wait.get('token') == entry['wait_token']
                and (wait.get('source') == 'controlled_model_retry' if retry else
                     wait.get('source') == 'controlled_review_result' and wait.get('review_id') == entry.get('review_id'))):
            return meta
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _controlled_waits(queue, observed):
    """Match the wait to its execution lease and the native reentry boundary."""
    if not policy_ready(queue):
        return {}
    processes = {p['pid']: p for p in observed['processes']}
    return {e['run_id']: {**e, 'execution_protected': True, 'seat_held': False}
            for e in queue['entries'] if _pending_wait(e) and _wait_metadata(queue, e)
            and (e.get('model_retry') is True or _matches(e['manager'], processes, observed['boot']) is True
                 and execution.matches(e['manager']) is True)}


def _exited_review_waits(root, queue, observed, host=DSH):
    """Prove that a wait cannot return to its original execution owner."""
    if not policy_ready(queue) or not observed['boot'] or observed['attribution_issues']:
        return {}
    processes = {p['pid']: p for p in observed['processes']}
    finished = set(observed['finished_runs']) - set(observed['marked_runs'])
    occupied_sessions = {r.get('native_session') for r in observed['occupied']}
    exited = {}
    for entry in queue['entries']:
        run_id, session = entry['run_id'], entry.get('native_session')
        if (not _pending_wait(entry) or run_id not in finished or not session or session in occupied_sessions
                or max(entry['queued_at'], entry.get('manager_attached_at', 0)) >= observed['at']
                or _matches(entry['manager'], processes, observed['boot']) is not False):
            continue
        record = observed['catalog'].get(run_id, {})
        if (record.get('execution_path') != entry['execution_path'] or record.get('native_session') != session
                or record.get('request_id') != entry['request_id'] or record.get('kind') != entry['kind']):
            continue
        meta = _wait_metadata(queue, entry)
        if not meta or not all(isinstance(record, dict) and all(record.get(key) for key in ('pid', 'boot', 'start', 'pgid'))
                               for record in (entry['manager'], meta.get('child'))):
            continue
        if execution.matches(entry['manager']) is not False:
            continue
        try:
            run = tasks.read_run(root, run_id)
            native = run.get('native_identity') or {}
            if native != meta.get('native_identity') or native.get('id') != session:
                continue
            # A cached catalog may predate creation of the native writer lock.
            if host == DSH and any(_writer(p) is not False for p in _writer_paths(root, run['config_ref'], session)):
                continue
            fact = execution.execution_observation(entry['execution_path'])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if fact['state'] == 'exited':
            exited[run_id] = {'run_id': run_id, 'request_id': entry['request_id'], 'native_session': session,
                              'sequence': entry['sequence'], 'stop_requested': run['stop_requested'],
                              'run_outcome': run['outcome'], 'execution': fact}
    return exited


def _retire_exited_waits(root, queue, actor, waits, *, authority=None, host=DSH):
    # The caller holds the original capacity lock. Keep business and execution
    # receipts intact, including an unknown outcome or an original stop.
    for entry in sorted(queue['entries'], key=lambda e: e['sequence']):
        if entry['run_id'] not in waits:
            continue
        payload = {'id': entry['run_id'], 'phase': 'abandoned', 'kind': entry['kind'],
                   'sequence': entry['sequence'], 'queue_source': str(_paths(root, host)[0]),
                   'reason': 'model_retry_execution_exited' if entry.get('model_retry') else 'review_wait_execution_exited'}
        if authority is not None:
            payload['authority_ref'] = authority
        record_capacity(root, actor, payload, host=host)
        queue['entries'].remove(entry)


def _effective(queue, observed, *, suspended=None, exited_waits=()):
    processes = {p['pid']: p for p in observed['processes']}
    boot, items, stale = observed['boot'], {}, []
    queued = {e['run_id'] for e in queue['entries'] if e['phase'] in ('queued','handoff')}
    if suspended is None:
        suspended = _controlled_waits(queue, observed)
    admitted_sessions = {e.get('native_session') for e in queue['entries'] if e['phase'] == 'admitted'}
    suspended_sessions = {e['native_session'] for e in suspended.values() if e.get('native_session')} - admitted_sessions
    closed_sessions = set(observed.get('closed_model_sessions', ())) - admitted_sessions
    for row in observed['occupied']:
        if row['run_id'] in suspended or row.get('native_session') in suspended_sessions:continue
        if row.get('native_session') in closed_sessions and row['reason'] in (
                'original_session_or_run_process', 'native_writer_owner_unattributed', 'native_writer_ownership_unverified'):
            continue
        if row['run_id'] in queued and row['reason'] == 'original_manager_starting':
            continue
        key = row['native_session'] or row['run_id']
        items[key] = row
    for entry in queue['entries']:
        owner = _matches(entry['manager'], processes, boot)
        if max(entry['queued_at'], entry.get('manager_attached_at', 0), entry.get('admitted_at', 0)) >= observed.get('sampled_from', observed['at']):
            owner = True  # This ticket was born after the shared OS snapshot.
        key = entry.get('native_session') or entry['run_id']
        if entry['run_id'] in exited_waits:
            stale.append(entry)
            continue
        if entry['run_id'] in suspended or entry['phase']=='handoff':continue
        if _pending_wait(entry):
            if key not in items and not any(row['run_id'] == entry['run_id'] for row in items.values()):
                items[key] = {**entry, 'reason': 'launch_ownership_unverified'}
            continue
        if entry['phase'] == 'queued':
            if owner is False:
                if policy_ready(queue) and current_ticket(entry) and not entry.get('handoff_token'):
                    stale.append(entry)
            continue
        if key in items or any(row['run_id'] == entry['run_id'] for row in items.values()):
            continue
        if (entry['run_id'] in observed.get('finished_runs', [])
                and entry.get('admitted_at', 0) < observed.get('sampled_from', observed['at'])):
            stale.append(entry)
            continue
        if owner is not False or entry['run_id'] in observed['marked_runs']:
            items[key] = {**entry, 'reason': 'admitted_launch_reservation'}
        elif observed['attribution_issues'] and entry['manager'].get('boot') == boot:
            items[key] = {**entry, 'reason': 'launch_ownership_unverified'}
        else:
            stale.append(entry)
    rows = [{**r,'occupancy':'unknown_reservation' if r['reason'] in (
        'native_writer_owner_unattributed','native_writer_ownership_unverified',
        'original_native_writer_or_unverified_lock','original_native_writer','launch_ownership_unverified') else
        'launch_reservation' if r['reason'] in ('admitted_launch_reservation','original_manager_starting') else
        'confirmed_execution'} for r in items.values()]
    counts = {kind: sum(r['kind'] == kind for r in rows) for kind in ('author', 'review')}
    counts['total'] = len(rows)
    return rows, counts, stale


def _refresh_identities(queue, observed):
    """Link first-Session reservations to the already observed original run."""
    changed = False
    for entry in queue['entries']:
        native = observed['catalog'].get(entry['run_id'], {}).get('native_session')
        if native and not entry.get('native_session'):
            entry['native_session'] = native
            changed = True
        elif native and entry.get('native_session') != native:
            raise ValueError('Original capacity ticket and native Session binding disagree')
    return changed


def _pilot_counts(active, provider):
    rows=[row for row in active if row.get('provider') in (None,provider)]
    return {**{kind:sum(row['kind']==kind for row in rows) for kind in ('author','review')},'total':len(rows)}


def cluster_limits(total):
    if total is None:
        return CLUSTER_LIMITS
    maximum = CLUSTER_LIMITS['total']
    if type(total) is not int or not 1 <= total <= maximum:
        raise ValueError(f'{CLUSTER_CAP_CONFIG} must be an integer from 1 to {maximum} or null')
    return {kind: min(limit, total) for kind, limit in CLUSTER_LIMITS.items()}


def devin_limits(total):
    if total is None:
        return LIMITS
    maximum = LIMITS['total']
    if type(total) is not int or not 1 <= total <= maximum:
        raise ValueError(f'{DEVIN_CAP_CONFIG} must be an integer from 1 to {maximum} or null')
    return {kind: min(limit, total) for kind, limit in LIMITS.items()}


def host_limits(root, queue):
    """Apply optional machine-local host ceiling without cross-host coupling."""
    if queue.get('schema') == DEVIN_SCHEMA:
        runtime = _read(runtime_config_path(root), {})
        if not isinstance(runtime, dict):
            raise ValueError('Local runtime config must be an object')
        return devin_limits(runtime.get(DEVIN_CAP_CONFIG))
    return LIMITS


def route_limits(root, queue):
    """Apply local seats within the provider policy recorded by the queue."""
    limits = {}
    if queue.get('schema') == SCHEMA:
        runtime = _read(runtime_config_path(root), {})
        if not isinstance(runtime, dict):
            raise ValueError('Local runtime config must be an object')
        limits[CLUSTER] = cluster_limits(runtime.get(CLUSTER_CAP_CONFIG))
    if queue.get('policy') in PROVIDER_LIMITS:
        provider = queue['pilot_provider']
        requested = PROVIDER_LIMITS[queue['policy']]
        ceiling = limits.get(provider, LIMITS)
        limits[provider] = {k: min(requested[k], ceiling[k]) for k in LIMITS}
    return limits


def _queue_gate(entry, queue, suspended):
    if not policy_ready(queue):return 'policy_handoff_required'
    if _pending_wait(entry) and entry['run_id'] not in suspended:
        return 'retry_reentry_ownership_unverified' if entry.get('model_retry') else 'review_reentry_ownership_unverified'
    if queue.get('policy') in PROVIDER_LIMITS and entry.get('admission_policy') != queue['policy']:
        return 'legacy_manager_cannot_use_pilot'


def _resource_gate(entry, counts, active, routes, *, host_cap=LIMITS):
    if counts['total']>=host_cap['total']:return 'workspace_total_capacity'
    if counts[entry['kind']]>=host_cap[entry['kind']]:return entry['kind']+'_capacity'
    provider = entry.get('provider')
    if provider in routes:
        limits, usage = routes[provider], _pilot_counts(active, provider)
        if usage['total'] >= limits['total']:
            return 'provider_total_capacity'
        if usage[entry['kind']] >= limits[entry['kind']]:
            return entry['kind'] + '_capacity'


def _lane(entry, routes):
    provider = entry.get('provider')
    return provider if provider in routes else tasks._json([provider, entry['kind']])


def _ordered_tickets(queue, routes):
    """Rotate contending packages within each route, keeping their own FIFO."""
    ordered = sorted((entry for entry in queue['entries'] if entry['phase'] in ('queued','handoff')),
                     key=lambda entry: entry['sequence'])
    served = queue.get('package_admission', {})
    groups = defaultdict(list)
    segment = 0
    for index, entry in enumerate(ordered):
        if (entry['phase'] == 'handoff' or entry.get('manager_attached_at')
                or not current_ticket(entry) or not entry.get('package_id')):
            segment += 1  # An original handoff or legacy ticket keeps its barrier.
            continue
        groups[segment, _lane(entry, routes)].append(index)
    for (_, lane), indexes in groups.items():
        packages = defaultdict(deque)
        for index in indexes:
            entry = ordered[index]
            packages[entry['package_id']].append(entry)
        ready = deque(sorted(packages.values(), key=lambda tickets: (
            served.get(lane, {}).get(tickets[0]['package_id'], 0), tickets[0]['sequence'])))
        for index in indexes:
            tickets = ready.popleft()
            ordered[index] = tickets.popleft()
            if tickets:
                ready.append(tickets)
    return ordered


def _ahead(entry, ordered, counts, queue, suspended, active, routes, *, capacity=True, pressure=None, host_cap=LIMITS):
    provider = entry.get('provider')
    ahead = []
    for earlier in ordered:
        if earlier['run_id'] == entry['run_id']:
            break
        shared_route = earlier.get('provider') == provider and provider in routes
        if earlier['kind'] != entry['kind'] and not shared_route or _queue_gate(earlier, queue, suspended):
            continue
        if capacity and (_resource_gate(earlier, counts, active, routes, host_cap=host_cap) or pressure and pressure(earlier)):
            continue
        ahead.append(earlier)
    return ahead


def _waiting_reason(entry, counts, queue, suspended, active, *, routes, ordered=None, pressure=None, host_cap=LIMITS):
    if entry['phase']=='handoff':return 'transport_handoff_pending'
    if reason := _queue_gate(entry, queue, suspended):
        return reason
    if not current_ticket(entry):
        # A live old Python invocation keeps its already-loaded four-seat
        # decision until it returns. Show that real limit, never claim a reload.
        if counts['total']>=4:return 'legacy_runtime_total_capacity'
        if any(e['phase'] in ('queued','handoff') and e['sequence']<entry['sequence'] for e in queue['entries']):
            return 'legacy_runtime_earlier_request'
        return None
    if reason := _resource_gate(entry, counts, active, routes, host_cap=host_cap):
        return reason
    if pressure and pressure(entry):
        return 'downstream_review_backlog'
    ordered = ordered if ordered is not None else _ordered_tickets(queue, routes)
    ahead = _ahead(entry, ordered, counts, queue, suspended, active, routes, pressure=pressure, host_cap=host_cap)
    if ahead:
        provider = entry.get('provider')
        return ('earlier_eligible_provider_request' if ahead[0].get('provider') == provider and provider in routes
                else 'earlier_same_role_request')
    # The loaded four-seat loop also waits for every earlier ticket. Let earlier
    # work through and keep later arrivals from continuously refilling its seats.
    if any(not current_ticket(e) and e['phase'] == 'queued' and e['sequence'] < entry['sequence']
           for e in suspended.values()):
        return 'legacy_reentry_draining'
    return None


def _spare(limits, counts, kind):
    return max(0, min(limits[kind]-counts[kind], limits['total']-counts['total']))


def _capacity_context(root, host, queue, active, counts, routes, suspended, *, host_cap=None):
    """One scheduling calculation supplies admission and receipts."""
    ordered = _ordered_tickets(queue, routes)
    own_cap = host_cap if host_cap is not None else host_limits(root, queue)
    pressures = {}

    def pressure(entry):
        target = entry.get('downstream_review')
        if not target or _pending_wait(entry):
            return False
        review_host, provider = target
        key = (review_host, provider)
        if key not in pressures:
            try:
                if review_host == host:
                    q, used, total, policies, waits, cap = queue, active, counts, routes, suspended, own_cap
                else:
                    q = _queue(root, review_host)
                    observed = _observe(root, host=review_host)
                    waits = _controlled_waits(q, observed)
                    used, total, stale = _effective(q, observed, suspended=waits)
                    q = {**q, 'entries': [e for e in q['entries'] if e not in stale]}
                    policies = route_limits(root, q)
                    cap = host_limits(root, q)
                free = _spare(cap, total, 'review')
                if provider in policies:
                    free = min(free, _spare(policies[provider], _pilot_counts(used, provider), 'review'))
                backlog = sum(ticket['kind'] == 'review' and ticket['phase'] in ('queued','handoff')
                    and (provider not in policies or ticket.get('provider') == provider)
                    and not _queue_gate(ticket, q, waits) for ticket in q['entries'])
                pressures[key] = backlog > free
            except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
                pressures[key] = False
        return pressures[key]

    return ordered, pressure


def snapshot(root, host=DSH):
    """Read-only global query; no queue cleanup or business mutation."""
    root = Path(root).resolve()
    queue = _queue(root, host)
    routes = route_limits(root, queue)
    cap = host_limits(root, queue)
    try:
        observed = _observe(root, host=host)
        suspended = _controlled_waits(queue, observed)
        exited_waits = _exited_review_waits(root, queue, observed, host)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        reason = ('Harness ledger could not be read' if isinstance(exc, sqlite3.Error)
                  else 'execution ownership could not be observed')
        waiting = [{**e, 'waiting_reason': 'execution_ownership_unavailable'}
                   for e in queue['entries'] if e['phase'] in ('queued','handoff')]
        return {'schema': queue['schema'], 'host': host, 'workspace': str(root), 'limits': cap,
                'counts': {'occupied': None, 'queued': {k: sum(e['kind'] == k for e in waiting) for k in ('author', 'review')}},
                'provider_capacity': {p: {'limits': lim, 'occupied': None} for p, lim in routes.items()},
                'active': None, 'waiting': waiting, 'observation_status': 'unknown',
                'reason': f'{type(exc).__name__}: {reason}; no new admission',
                'queue_source': str(_paths(root, host)[0])}
    active, counts, stale = _effective(queue, observed, suspended=suspended, exited_waits=exited_waits)
    stale_ids = {e['run_id'] for e in stale}
    pending_queue = {**queue, 'entries': [e for e in queue['entries'] if e['run_id'] not in stale_ids]}
    ordered, pressure = _capacity_context(root, host, pending_queue, active, counts, routes, suspended, host_cap=cap)
    waiting = []
    for entry in ordered:
        provider, kind = entry.get('provider'), entry['kind']
        limits = routes.get(provider, cap)
        usage = _pilot_counts(active, provider) if provider in routes else counts
        reason = _waiting_reason(entry, counts, pending_queue, suspended, active, routes=routes,
                                 ordered=ordered, pressure=pressure, host_cap=cap)
        ahead = _ahead(entry, ordered, counts, pending_queue, suspended, active, routes,
                       capacity=not _resource_gate(entry, counts, active, routes, host_cap=cap),
                       pressure=pressure, host_cap=cap)
        waiting.append({**entry, 'waiting_reason':reason or 'awaiting_fifo_admission',
            'capacity_scope':{'host':host,'provider':provider,'limits':limits,'occupied':usage},
            'eligible_queue_ahead':[{'run_id':e['run_id'],'sequence':e['sequence'],'kind':e['kind']}
                                    for e in ahead],
            'nominal_host_spare_seats':_spare(cap, counts, kind),
            'route_spare_seats':min(_spare(cap, counts, kind), _spare(limits, usage, kind)),
            'allocatable_seats':0 if reason else min(_spare(cap, counts, kind), _spare(limits, usage, kind))})
    pilot=queue.get('pilot_provider') if queue.get('policy') in PROVIDER_LIMITS else None
    default_scope = ('Six author and six reviewer seats, twelve total. ' if cap == LIMITS else
                     f"Up to {cap['author']} author and {cap['review']} reviewer seats, {cap['total']} total. ")
    return {'schema': queue['schema'], 'host': host, 'workspace': str(root), 'limits': cap,
            'provider_capacity': {p: {'limits': lim, 'occupied': _pilot_counts(active, p)} for p, lim in routes.items()},
            **({'provider_pilot':{'provider':pilot,'limits':routes[pilot],
                                 'occupied':_pilot_counts(active,pilot)}} if pilot else {}),
            'policy':queue.get('admission_policy',queue.get('policy')),'protocol_policy':queue.get('policy'),
            **({'pending_provider_policy':queue['pending_cluster_policy']['provider']} if 'pending_cluster_policy' in queue else {}),
            'policy_ready':policy_ready(queue),
            'legacy_runtime_tickets':[e for e in queue['entries'] if not current_ticket(e)],
            'waiting_review':[e for e in suspended.values() if not e.get('model_retry')],
            'waiting_retry':[e for e in suspended.values() if e.get('model_retry')],
            'observed_at_unix': observed['at'],
            'counts': {'occupied': counts, 'queued': {k: sum(e['kind'] == k for e in waiting) for k in ('author', 'review')}},
            'occupancy_counts': {category:{kind:sum(r['kind']==kind and r['occupancy']==category for r in active) for kind in ('author','review')}
                for category in ('confirmed_execution','launch_reservation','unknown_reservation')},
            'active': active, 'waiting': waiting, 'stale_wait_or_reservations': stale,
            'scope': ('Each listed provider uses its own ceiling within the host limits and the earliest eligible ticket. '
                      if routes else default_scope) +
                     'Contending packages alternate within a route and retain their own FIFO. '
                     'Verified review waits yield the model seat. The same invocation takes a new ticket to reenter. '
                     'Seats belong to this host. Execution ownership and original stops remain protected.',
            'queue_source': str(_paths(root, host)[0]), 'observation_source': 'original execution metadata and OS process ownership'}


def waiting_run(root, run):
    """Project an existing ticket; observing it never admits or restarts work."""
    host = run.get('target_host')
    if host not in POOL_NAMES:
        return None  # Other hosts do not depend on this service's queue or quota.
    run_id = run['id']
    if not any(e['run_id'] == run_id and e['phase'] in ('queued','handoff')
               for e in _queue(Path(root).resolve(),host)['entries']):
        return None
    view = snapshot(root, host)
    for entry in view['waiting']:
        if entry['run_id'] == run_id:
            scope = entry.get('capacity_scope', {})
            provider = scope.get('provider')
            relevant = [e for e in view['waiting'] if provider not in view['provider_capacity'] or e.get('provider') == provider]
            return {**entry, 'host':host, 'limits':scope.get('limits',view['limits']),
                    'counts':{'occupied':scope.get('occupied',view['counts']['occupied']),
                              'queued':{k:sum(e['kind']==k for e in relevant) for k in ('author','review')}},
                    'host_limits':view['limits'], 'host_counts':view['counts'],
                    'observed_at_unix': view.get('observed_at_unix'),
                    'queue_source': view['queue_source'],
                    'observation_status': view.get('observation_status', 'observed')}
    return None


def _release_model(root, run_id, actor, execution_path, metadata):
    """Publish a proven closed model after acquiring the original queue lock."""
    queue = _queue(root)
    entry = next((e for e in queue['entries'] if e['run_id'] == run_id), None)
    metadata['model_closed'] = True
    execution.atomic_json(execution_path, metadata)
    if entry:
        queue['entries'].remove(entry)
        execution.atomic_json(_paths(root)[0], queue)
        record_capacity(root, actor, {'id':run_id, 'phase':'released', 'kind':entry['kind'],
            'sequence':entry['sequence'], 'queue_source':str(_paths(root)[0])})
    _paths(root)[2].unlink(missing_ok=True)  # Only the derived OS snapshot.


class Capacity:
    def __init__(self, root, lease, kind, actor, *, handoff=None, provider=None, host=DSH, downstream_review=None):
        self.host = host
        if kind not in ('author','review'):raise ValueError('Capacity role must be author or review')
        self.root,self.lease,self.kind,self.actor=Path(root).resolve(),lease,kind,actor
        self.run_id=lease.value['run_id'];self.handoff=handoff
        self.provider=provider
        self.downstream_review = downstream_review
        self.launched=self.enqueued=False

    @property
    def environment(self):
        if self.host == DEVIN:
            return {'HTAM_DEVIN_ROOT': str(self.root), 'HTAM_DEVIN_RUN': self.run_id}
        return {'HTAM_DSH_CAPACITY_ROOT':str(self.root),'HTAM_DSH_CAPACITY_RUN_ID':self.run_id}

    def _event(self,entry,phase):
        record_capacity(self.root,self.actor,{'id':entry['run_id'],'phase':phase,
            'kind':entry['kind'],'sequence':entry['sequence'],'queue_source':str(_paths(self.root, self.host)[0])},host=self.host)

    def _remove(self,phase,*,launched=False):
        if not self.enqueued:return
        with _lock(self.root, host=self.host):
            queue=_queue(self.root, self.host)
            entry=next((e for e in queue['entries'] if e['run_id']==self.run_id),None)
            if entry is None:return
            if launched:
                try:observed=_observe(self.root,cached=False,save=True, host=self.host)
                except (OSError,ValueError,subprocess.SubprocessError):return
                active,_,_=_effective(queue,observed)
                if any(r['run_id']==self.run_id and r['reason']!='admitted_launch_reservation' for r in active):return
            queue['entries'].remove(entry)
            execution.atomic_json(_paths(self.root, self.host)[0],queue);self._event(entry,phase)

    def _await(self,guard):
        while True:
            guard()
            with _lock(self.root, guard, host=self.host):
                queue=_queue(self.root, self.host)
                for stopped in list(queue['entries']):
                    if stopped['phase']=='handoff':
                        run=tasks.read_run(self.root,stopped['run_id'])
                        if run['stop_requested'] and run['outcome']=='intent' and run['native_identity'] is None:
                            queue['entries'].remove(stopped);self._event(stopped,'cancelled_before_start')
                            execution.atomic_json(_paths(self.root, self.host)[0],queue)
                entry=next((e for e in queue['entries'] if e['run_id']==self.run_id),None)
                if entry is None:raise ValueError('Original FIFO ticket is missing; preserve the original run')
                routes = route_limits(self.root, queue)
                cap = host_limits(self.root, queue)
                try:observed=_observe(self.root,save=True, host=self.host)
                except (OSError,ValueError,subprocess.SubprocessError):observed=None
                if observed is not None:
                    changed=_refresh_identities(queue,observed)
                    suspended = _controlled_waits(queue, observed)
                    exited_waits = _exited_review_waits(self.root, queue, observed, self.host)
                    active,counts,stale=_effective(queue, observed, suspended=suspended, exited_waits=exited_waits)
                    _retire_exited_waits(self.root, queue, self.actor, exited_waits, host=self.host)
                    for old in stale:
                        if old['run_id'] not in exited_waits:
                            queue['entries'].remove(old);self._event(old,'abandoned' if old['phase']=='queued' else 'released')
                    changed=_finish_protocol_handoff(queue) or changed
                    ordered, pressure = _capacity_context(self.root, self.host, queue, active, counts, routes, suspended, host_cap=cap)
                    if _waiting_reason(entry,counts,queue,suspended,active,routes=routes,
                                       ordered=ordered,pressure=pressure,host_cap=cap) is None:
                        guard();entry.update(phase='admitted',admitted_at=time.time())
                        if package := entry.get('package_id'):
                            serial = queue['admission_serial'] = queue.get('admission_serial', 0) + 1
                            queue.setdefault('package_admission', {}).setdefault(_lane(entry, routes), {})[package] = serial
                        execution.atomic_json(_paths(self.root, self.host)[0],queue);self._event(entry,'admitted');return
                    if stale or changed:execution.atomic_json(_paths(self.root, self.host)[0],queue)
            time.sleep(POLL_SECONDS)

    @contextlib.contextmanager
    def admit(self,guard):
        from harness_hosts import NativeStartRejected

        try:
            with _lock(self.root, guard, host=self.host):
                queue=_queue(self.root, self.host)
                entry=next((e for e in queue['entries'] if e['run_id']==self.run_id),None)
                if entry is not None:
                    if (not self.handoff or entry.get('claimed_handoff')!=self.handoff or entry['kind']!=self.kind
                            or entry['manager']!=self.lease.value['manager'] or not current_ticket(entry)):
                        raise ValueError('Original run already owns a capacity ticket; observe without replay')
                    if self.host == DSH and self.provider is not None:
                        # A restored ticket can predate the original provider field.
                        if entry.get('provider') not in (None, self.provider):
                            raise ValueError('Original capacity ticket and execution provider disagree')
                        entry['provider'] = self.provider
                    entry.pop('claimed_handoff')
                else:
                    admission_policy=queue['policy'] if queue.get('policy') in PROVIDER_LIMITS else POLICY
                    if admission_policy in PROVIDER_LIMITS and not self.provider:
                        raise ValueError('Identify the original provider before entering the pilot queue.')
                    request = tasks.read_request(self.root, self.lease.value['request_id'])
                    entry={'run_id':self.run_id,'request_id':request['id'],'kind':self.kind,
                        'sequence':queue['next_sequence'],'phase':'queued','queued_at':time.time(),
                        'manager':self.lease.value['manager'],'execution_path':str(self.lease.path),
                        'native_session':(self.lease.native or {}).get('id'),'policy':queue.get('policy'),
                        'admission_policy':admission_policy,'provider':self.provider,
                        'package_id':request['task_id'],
                        **({'downstream_review':self.downstream_review} if self.downstream_review else {})}
                    queue['next_sequence']+=1;queue['entries'].append(entry)
                execution.atomic_json(_paths(self.root, self.host)[0],queue);self.enqueued=True;self._event(entry,'queued')
            self._await(guard)
            yield self
        except StopRequested as exc:
            if not self.launched:
                if self.host == DSH and self.lease.value.get('native_launch'):
                    self.lease.spawn_refused('stopped')
                exc.observation={**getattr(exc,'observation',{}),'capacity_phase':'cancelled_before_start','native_started':False}
            raise
        except NativeStartRejected as exc:
            if self.host == DSH and self.lease.value.get('native_launch'):
                self.lease.admission_refused(exc)
            raise
        finally:
            fact = self.lease.value.get('native_launch') or {}
            if self.launched or fact.get('state') != 'about_to_spawn':
                self._remove('released' if self.launched else 'cancelled_before_start',launched=self.launched)

    def _yield_model(self, guard, *, phase, source, **detail):
        guard()
        token = uuid4().hex
        with _lock(self.root, guard, host=self.host):
            queue = _queue(self.root, self.host)
            entry = next((e for e in queue['entries'] if e['run_id'] == self.run_id), None)
            if not entry or entry['phase'] != 'admitted' or not current_ticket(entry):
                raise ValueError('Only the original admitted current-policy invocation can yield its seat')
            with self.lease.metadata_lock:
                self.lease.value['capacity_wait'] = {'token': token, 'source': source, **detail}
                execution.atomic_json(self.lease.path, self.lease.value)
            entry.update(phase=phase, wait_token=token, model_retry=phase == 'waiting_retry', **detail)
            entry['native_session'] = (self.lease.value.get('native_identity') or {}).get('id') or entry['native_session']
            execution.atomic_json(_paths(self.root, self.host)[0], queue)
            self._event(entry, phase)

    def _reacquire_model(self, guard):
        guard()
        with _lock(self.root, guard, host=self.host):
            queue = _queue(self.root, self.host)
            entry = next((e for e in queue['entries'] if e['run_id'] == self.run_id), None)
            if not entry or not _pending_wait(entry) or not _wait_metadata(queue, entry):
                raise ValueError('Original model wait ticket is missing or changed')
            entry.update(phase='queued', sequence=queue['next_sequence'], queued_at=time.time())
            queue['next_sequence'] += 1
            execution.atomic_json(_paths(self.root, self.host)[0], queue)
            self._event(entry, 'queued')
        self._await(guard)
        with self.lease.metadata_lock:
            self.lease.value.pop('capacity_wait', None)
            execution.atomic_json(self.lease.path, self.lease.value)

    def wait_for_retry(self, guard):
        self._yield_model(guard, phase='waiting_retry', source='controlled_model_retry')

    def admit_model_request(self, guard):
        if self.lease.value.get('model_closed'):
            raise ValueError('Original invocation has closed model access')
        if (self.lease.value.get('capacity_wait') or {}).get('source') == 'controlled_model_retry':
            self._reacquire_model(guard)
        with _lock(self.root, guard):
            entry = next((e for e in _queue(self.root)['entries'] if e['run_id'] == self.run_id), None)
            if not entry or entry['phase'] != 'admitted' or entry['manager'] != self.lease.value['manager']:
                raise ValueError('Original DSH model request has no admitted capacity ticket')
            guard()

    def close_model(self):
        """The adapter has closed the current stream and disallowed more calls."""
        if self.host != DSH or not self.launched or self.lease.value.get('model_closed'):
            return
        with _lock(self.root):
            with self.lease.metadata_lock:
                _release_model(self.root, self.run_id, self.actor, self.lease.path, self.lease.value)

    @contextlib.contextmanager
    def review_wait(self, guard, review_id):
        """Yield only the model seat; original execution/writer ownership stays."""
        self._yield_model(guard, phase='waiting_review', source='controlled_review_result', review_id=review_id)
        try:
            yield
        finally:
            try:
                self._reacquire_model(guard)
            except StopRequested:raise
            except (OSError,ValueError,KeyError,StopIteration,subprocess.SubprocessError) as exc:
                from agent_base import CapabilityUnavailable
                raise CapabilityUnavailable('Original model seat was not reacquired; advancement withheld: '+type(exc).__name__) from exc
