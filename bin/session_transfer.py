"""Verify a bounded cross-workspace DSH author handoff without sending a turn."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

import harness_tasks as tasks
from agent_base import child_environment, read_receipt
from dataset_checks.references import reference_body
from dsh_auto_resume import _unresolved_operations
from dsh_headless import query_session
from execution_lease import native_read_lock, observe_run, session_process_observation
from harness_package import launch_spec
from scientific_review.rounds import completed_return, read_submission
from task_ledger.request_contract import effective_contract

MODULE = Path(__file__).with_name('dsh_session_transfer.mjs')


def ledger_snapshot(source, target):
    """Read source bytes only, even if SQLite would need a writable WAL index."""
    original = source / '.control'
    local = target / '.control'
    local.mkdir(parents=True)
    names = ('harness.sqlite', 'harness.sqlite-wal')

    def signature():
        return {name: (item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
                for name in names if (path := original / name).exists() for item in [path.stat()]}

    for _ in range(3):
        try:
            before = signature()
            if names[0] not in before:
                break
            for name in names:
                if name in before:
                    shutil.copyfile(original / name, local / name)
                else:
                    (local / name).unlink(missing_ok=True)
            if before != signature():
                continue
            with closing(sqlite3.connect(local / names[0])) as c:
                if c.execute('PRAGMA quick_check').fetchone()[0] == 'ok':
                    return
        except FileNotFoundError:
            continue
    raise ValueError('Could not read a stable snapshot of the original ledger.')


def _selected(c, table, ident):
    return tasks._decode(tasks._row(c, table, ident))


def _verified_bytes(root, ref):
    return Path(tasks.evidence_ref(root, ref)['path']).read_bytes()


def _workspace_facts(c, root, source_task, binding):
    from harness_scope import _scope_rows, contract

    target = tasks._row(c, 'work_tasks', binding['package_id'])
    owner = json.loads(target['owner_actor'])
    if tasks.native_key(owner) != tasks.native_key(source_task['owner_actor']):
        raise ValueError('The destination must hold the same original lead appointment.')
    tasks._admit_scope(c, target)
    authority = tasks.evidence_ref(root, binding['user_confirmation'])
    current = contract(c, 'task', target['id']) or {}
    authorized = current.get('body', {}).get('authority_refs', ())
    if authority not in authorized:
        raise ValueError('The destination contract does not bind the exact user confirmation.')
    scope = sorted(tasks._list(binding['scope'], 'Transferred scope', nonempty=True))
    if not set(scope) <= {row['scope_id'] for row in _scope_rows(c, target)}:
        raise ValueError('The original scope is missing from the current destination task.')
    writer = binding['exclusive_author']
    if tasks._delegation_decisions(c, target['id']).get(writer['original_request'], {}).get('action') == 'end':
        raise ValueError('The destination has stopped the original assignment.')
    for row in c.execute("""SELECT q.id,q.required_scope_json,r.id AS run_id,r.native_identity_json
            FROM work_requests q JOIN work_runs r ON r.request_id=q.id
            WHERE q.independent=0 AND (q.task_id=? OR json_extract(r.native_identity_json,'$.id')=?)
            AND r.outcome IN ('intent','unknown','running')""", (target['id'], writer['id'])):
        native = json.loads(row['native_identity_json'] or '{}')
        if native.get('id') == writer['id'] or set(json.loads(row['required_scope_json'])).intersection(scope):
            raise ValueError('A destination writer is active or unresolved: ' + row['run_id'])
    if c.execute('SELECT 1 FROM work_requests WHERE id=?', (writer['original_request'],)).fetchone():
        raise ValueError('The destination already has the original request. Use its registered run.')
    return owner, authority


def _original_facts(c, source, binding, request_id):
    writer = binding['exclusive_author']
    if request_id != writer['original_request']:
        raise ValueError('Select the exact author request in the user-confirmed binding.')
    request = _selected(c, 'work_requests', request_id)
    task = _selected(c, 'work_tasks', request['task_id'])
    if (request['task_id'] != binding['package_id'] or request['kind'] != 'plan'
            or request['independent'] or request['recipient_role'] != 'executor'
            or sorted(request['required_scope']) != sorted(binding['scope'])):
        raise ValueError('The original request differs from the bound author assignment.')
    if tasks._delegation_decisions(c, task['id']).get(request_id, {}).get('action') == 'end':
        raise ValueError('The original author assignment is stopped.')
    for key in ('original_owner', 'original_sponsor'):
        if tasks.native_key(binding['predecessor'][key]) != tasks.native_key(task[key.removeprefix('original_')+'_actor']):
            raise ValueError('The original lead or sponsor differs from the recorded predecessor.')
    latest = c.execute('SELECT * FROM work_runs WHERE request_id=? ORDER BY created_at DESC,id DESC LIMIT 1',
                       (request_id,)).fetchone()
    if latest is None:
        raise ValueError('The original author has no registered run.')
    run = tasks._run_view(c, latest)
    native = run['native_identity'] or {}
    if (run['id'] != writer['original_terminal_run'] or run['outcome'] != 'succeeded' or run['stop_requested']
            or tasks.pending_runs(c, request_id) or run['target_host'] != 'deepseek_harness'
            or native.get('id') != writer['id'] or native.get('host') != writer['host']
            or native.get('kind') != 'session' or not native.get('turn_id') or native.get('cwd') != str(source)):
        raise ValueError('The exact unstopped original terminal Session is unavailable.')
    attempts = [_selected(c, 'work_runs', row['id']) for row in c.execute(
        'SELECT id FROM work_runs WHERE request_id=?', (request_id,))]
    if any(not launch_spec(source, attempt).get('evidence_home') for attempt in attempts):
        raise ValueError('Original execution or write evidence is unavailable.')
    if unresolved := _unresolved_operations(c, source, request, require_readback=True):
        raise ValueError('Original write effect unresolved: ' + tasks._json(unresolved))
    receipt = read_receipt(source, run['latest_receipt'])
    if (receipt.get('run_id') != run['id'] or receipt.get('request_id') != request_id
            or receipt.get('native_identity') != native or receipt.get('native_status') != 'completed'):
        raise ValueError('Original terminal receipt differs from the exact Session binding.')
    if observe_run(source, run)['state'] != 'exited':
        raise ValueError('The original author execution is active or cannot be verified.')
    return task, request, run


def _original_review(c, source, request, run, binding):
    selected = binding['pending_independent_review']
    review = _selected(c, 'work_requests', selected['request'])
    observed = _selected(c, 'work_runs', selected['run'])
    if (review['parent_request_id'] != request['id'] or review['task_id'] != request['task_id']
            or not review['independent'] or observed['request_id'] != review['id']
            or sorted(review['required_scope']) != sorted(request['required_scope'])):
        raise ValueError('Independent review differs from the original author assignment.')
    ref, packet = read_submission(source, c, review)
    if not any(tasks.native_key(author) == tasks.native_key(run['native_identity'])
               for author in packet.get('authors') or review['authors']):
        raise ValueError('The frozen opinion request belongs to a different author.')
    subjects = set(tasks._list(binding['subject_refs'], 'Exact platform objects', nonempty=True))
    candidates = {}
    for member in packet['artifact_refs']:
        raw = _verified_bytes(source, member)
        if Path(member['path']).suffix.lower() != '.json':
            continue
        identity, body = reference_body(json.loads(raw))
        if body:
            kind, ident, version = identity
            subject = f'{kind}:{ident}@{version}'
            if subject in subjects:
                previous = candidates.setdefault(subject, member)
                if previous['sha256'] != member['sha256']:
                    raise ValueError('The original frozen review has conflicting candidate bytes.')
    if candidates.keys() != subjects:
        raise ValueError('The original frozen review does not contain every authorized exact candidate.')
    opinion = None
    if observed['outcome'] == 'succeeded' and not observed['stop_requested']:
        for row in c.execute('SELECT * FROM work_returns WHERE run_id=? ORDER BY created_at DESC,id DESC',
                             (observed['id'],)):
            if completed_return(c, row):
                result = tasks._decode(row)
                if _verified_bytes(source, result['result_ref']).strip():
                    opinion = {'id': result['id'], 'ref': result['result_ref']}
                    break
    return {'request_id': review['id'], 'run_id': observed['id'], 'outcome': observed['outcome'],
            'submission_ref': ref, 'opinion': opinion}, candidates


def _native_copy(source, target, scratch, run):
    native = run['native_identity']
    config = json.loads(_verified_bytes(source, run['config_ref']))
    host = config['hosts'][config['roles']['executor']['host']]
    if host['adapter'] != 'dsh-headless':
        raise ValueError('The original host does not support DSH persistence operations.')
    store = Path(host['dsh_home']).resolve(strict=True) / 'sessions'
    original = query_session(host, native, source, env=child_environment())
    if (original.get('session_id') != native['id'] or original.get('cwd') != str(source)
            or str(original.get('latest_turn')) != native['turn_id'] or original.get('terminal') != 'completed'
            or original.get('unreturned_tool_calls') != [] or original.get('read_observation_issue')):
        raise ValueError('The installed DSH host cannot read the exact terminal original turn.')
    artifact = Path(original['artifact_path']).resolve(strict=True)
    artifact.relative_to(store)
    with native_read_lock(artifact.with_name('session.lock')):
        processes = session_process_observation(native, store.parent)
        if processes['state'] != 'clear':
            raise ValueError('The original DSH native ownership cannot be verified clear.')
        # Preserve the original native log layout in scratch. The host API
        # writes only the recreated destination log, with the same event stream.
        copy = scratch / 'native-original' / artifact.relative_to(store)
        copy.parent.mkdir(parents=True)
        shutil.copyfile(artifact, copy)
        if query_session(host, native, source, env=child_environment()) != original:
            raise ValueError('The original DSH turn changed during verification.')
    target_store = scratch / 'native-target'
    target_store.mkdir()
    desktop = host.get('launch_mode') == 'desktop-cli'
    env = child_environment()
    if desktop:
        env['ELECTRON_RUN_AS_NODE'] = '1'
    command = [host['node'], *(['--expose-internals'] if desktop else []), str(MODULE),
               host['module_entry'] if desktop else host['binary'], str(scratch/'native-original'),
               str(target_store), native['id'], native['turn_id'], str(source), str(target)]
    result = subprocess.run(command, cwd=target, env=env, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise ValueError('Installed DSH could not materialize the exact relocated Session: ' + result.stderr.strip()[:500])
    proof = json.loads(result.stdout)
    proof.pop('artifact_path')  # The scratch copy is deliberately transient.
    return proof


def verify(root, source, request_id, binding_path, *, native_copy=_native_copy):
    """Read both ledger snapshots, confirm exact authority and prove cwd relocation."""
    root, source = (Path(path).resolve(strict=True) for path in (root, source))
    if root == source or root.is_relative_to(source) or source.is_relative_to(root):
        raise ValueError('Use separate source and destination workspaces.')
    binding_file = Path(binding_path).resolve(strict=True)
    binding = json.loads(binding_file.read_bytes())
    from task_ledger.sessions import reference
    binding_ref = reference(root, binding_file)
    try:
        with TemporaryDirectory(prefix='workbench-dsh-transfer-') as scratch:
            scratch = Path(scratch).resolve()
            # Snapshots keep any SQLite WAL index writes in scratch.
            ledger_snapshot(source, scratch / 'source')
            ledger_snapshot(root, scratch / 'target')
            with closing(tasks._connect(scratch/'source', True)) as old, closing(tasks._connect(scratch/'target', True)) as new:
                task, request, run = _original_facts(old, source, binding, request_id)
                owner, authority = _workspace_facts(new, root, task, binding)
                review, candidates = _original_review(old, source, request, run, binding)
                source_contract = effective_contract(old, request)['body'].get('endpoint')
            proof = native_copy(source, root, scratch, run)
    except BlockingIOError as exc:
        raise ValueError('The original native Session is still locked by its writer.') from exc
    return {'state': 'identity_verified', 'request_id': request_id, 'run_id': run['id'],
            'native_identity': run['native_identity'], 'native_transfer': proof, 'owner': owner,
            'authority_ref': authority, 'binding_ref': binding_ref,
            'candidate_refs': candidates, 'source_endpoint': source_contract,
            'platform_account': tasks._text(binding['platform_account'], 'Platform account'),
            'review': review, 'may_launch': False, 'possible_write_effects_unresolved': False,
            'waiting_for_original_review': review['opinion'] is None}
