"""Verify a bounded cross-workspace DSH author handoff without sending a turn."""
from contextlib import closing, contextmanager
import hashlib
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
from execution_lease import ExecutionBusy, FileLock, native_read_lock, observe_run, session_process_observation
from harness_package import launch_spec
from scientific_review.rounds import completed_return, read_submission, recorded_assessments
from task_ledger.request_contract import effective_contract

MODULE = Path(__file__).with_name('dsh_session_transfer.mjs')
HANDOFF = 'original-session-transferred'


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
    scope_rows = {row['scope_id']:row for row in _scope_rows(c, target)}
    if not set(scope) <= scope_rows.keys():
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
    if task['state'] not in ('active','completed'):
        raise ValueError('The original task is stopped or paused.')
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
    selected_run_id = observed['id']
    if observed['outcome'] in ('failed','unknown') and not observed['stop_requested']:
        from run_worker import _dsh_successor
        if successor := _dsh_successor(tasks.workspace_root(c), observed):
            observed = successor
    opinion = None
    if observed['outcome'] == 'succeeded' and not observed['stop_requested']:
        assessments = recorded_assessments(c,request['task_id'])
        for row in c.execute('SELECT * FROM work_returns WHERE run_id=? ORDER BY created_at DESC,id DESC',
                             (observed['id'],)):
            if (completed_return(c,row)
                    and assessments.get(row['id'],{}).get('conclusion')!='not_assessed'):
                result = tasks._decode(row)
                if _verified_bytes(source, result['result_ref']).strip():
                    opinion = {'id': result['id'], 'ref': result['result_ref']}
                    break
    return {'request_id': review['id'], 'selected_run_id':selected_run_id,
            'run_id': observed['id'], 'outcome': observed['outcome'],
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
            raise ValueError('The original DSH native ownership cannot be verified clear: '+tasks._json(
                {key:value for key,value in processes.items() if key in ('state','reason','unverified_pids','issues')}))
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
    with copy.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return proof, {'path':str(artifact), 'sha256':digest}


@contextmanager
def _inspection(root, source, request_id, binding_path, native_copy):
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
            proof, artifact = native_copy(source, root, scratch, run)
            result = {'state': 'identity_verified', 'request_id': request_id, 'run_id': run['id'],
                      'native_identity': run['native_identity'], 'owner': owner, 'authority_ref': authority,
                      'binding_ref': binding_ref, 'candidate_refs': candidates, 'source_endpoint': source_contract,
                      'platform_account': tasks._text(binding['platform_account'], 'Platform account'),
                      'review': review, 'may_launch': False, 'possible_write_effects_unresolved': False,
                      'waiting_for_original_review': review['opinion'] is None}
            yield result, proof, artifact, binding, task, request, run
    except BlockingIOError as exc:
        raise ValueError('The original native Session is still locked by its writer.') from exc


def verify(root, source, request_id, binding_path, *, native_copy=_native_copy):
    """Read both ledger snapshots, confirm exact authority and prove cwd relocation."""
    with _inspection(root, source, request_id, binding_path, native_copy) as (result, proof, *_):
        return {**result, 'native_transfer': {k:v for k,v in proof.items() if k != 'artifact_path'}}


def handoff(c, task_id, request_id=None):
    sql = "SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=?"
    rows = c.execute(sql + ' ORDER BY id DESC', (task_id,HANDOFF))
    return next((value for row in rows if (value := json.loads(row[0]))
                 and (request_id is None or value['request_id'] == request_id)), None)


def _host_store(root, config):
    host = config['host']
    home = Path(host.get('dsh_home', '')).resolve(strict=True)
    if (host['adapter'] != 'dsh-headless' or not config['programmatic']
            or not home.is_relative_to(root/'.control') or home == root/'.control'):
        raise ValueError('Choose a destination DSH configuration with its own native home under .control.')
    store = home/'sessions'
    if store.resolve() != store:
        raise ValueError('The destination native store must not point to another workspace.')
    return store


def _new_row(c, table, row):
    # Fixed tables and column names originate from this repository's schema.
    columns = ','.join(row)
    values = ','.join('?' for _ in row)
    c.execute(f'INSERT INTO {table} ({columns}) VALUES ({values})', tuple(row.values()))


def _archive(root, source, directory, ref):
    from production_review import _save_fixed
    raw = _verified_bytes(source,ref)
    path = Path(ref['path'])
    return _save_fixed(root,directory/(ref['sha256']+'-'+path.name),raw)


def _locked_artifact(artifact):
    path = Path(artifact['path'])
    if path.is_symlink() or not path.is_file():
        raise ValueError('The original session log is absent.')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=artifact['sha256']:
            raise ValueError('Original native evidence changed; read the original attempt before resuming.')


def _publish_native(root, config, proof, *, prior=None):
    """Install one transferred Session in the configured, separate store."""
    store = _host_store(root,config)
    artifact = Path(proof['artifact_path'])
    session = artifact.parent
    destination = store/session.parent.name/session.name
    if destination.resolve() != destination:
        raise ValueError('The destination session path must stay in the configured store.')
    destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    dest_log = destination/artifact.name
    if prior and prior['path']==str(dest_log) and destination.is_dir():
        _locked_artifact(prior)
        return prior
    if any(store.glob('*/'+session.name)):
        raise ValueError('The destination store already contains the same Session; reconcile its original staging receipt.')
    with TemporaryDirectory(prefix='.session-transfer-',dir=store) as temp:
        copy = Path(temp)/session.name
        shutil.copytree(session,copy)
        copy.rename(destination)
    with dest_log.open('rb') as stream:
        return {'path':str(dest_log),'sha256':hashlib.file_digest(stream,'sha256').hexdigest()}


def _prepare_rows(root, source, actor, result, request, run):
    from production_review import _save_fixed
    from scientific_review.rounds import submission_packet

    directory = root/'workspace/runs/session-transfers'/hashlib.sha256(request['id'].encode()).hexdigest()
    work = directory/'work'
    work.mkdir(parents=True,exist_ok=True,mode=0o700)

    def retained(ref):
        return _archive(root,source,directory/'originals',ref)

    # Retain the historical receipt and original Session exactly. Prepare the
    # destination's brief and launch paths separately with explicit provenance.
    brief = retained(request['input_ref'])
    receipt = retained(run['latest_receipt'])
    prior_config = retained(run['config_ref'])
    launch = {'run_id':run['id'],'request_id':request['id'],'native_cwd':str(root),
              'work_home':str(directory),'requested_session_id':run['native_identity']['id'],
              'original_transfer':True}
    launch_raw = (tasks._json(launch)+'\n').encode()
    launch_ref = _save_fixed(root,directory/'launch.json',launch_raw)
    actor_json = tasks._json(actor)
    native_json = tasks._json(run['native_identity'])
    scope_json = tasks._json(request['required_scope'])
    with TemporaryDirectory(prefix='workbench-transfer-index-') as tmp:
        temp = Path(tmp)
        ledger_snapshot(source,temp)
        with closing(tasks._connect(temp,True)) as old:
            original = dict(tasks._row(old,'work_requests',request['id']))
            checkpoint = dict(tasks._row(old,'work_runs',run['id']))
            original_review = dict(tasks._row(old,'work_requests',result['review']['request_id']))
            review_return = dict(tasks._row(old,'work_returns',result['review']['opinion']['id']))
            review_run = dict(tasks._row(old,'work_runs',result['review']['run_id']))
            reviewer_receipt = tasks._run_view(old, review_run)['latest_receipt']
            if (checkpoint['stop_requested'] or checkpoint['outcome']!='succeeded'
                    or tasks.pending_runs(old,request['id']) or review_run['stop_requested']
                    or review_run['outcome']!='succeeded'
                    or tasks._delegation_decisions(old,request['task_id']).get(request['id'],{}).get('action')=='end'):
                raise ValueError('Original author or review state changed before staging.')
            tasks._native_receipt(source,reviewer_receipt,review_run)
    original.update(sender_actor=actor_json, recipient_actor=native_json,
                    authors_json=tasks._json([run['native_identity']]), input_ref_json=tasks._json(brief),
                    required_scope_json=scope_json, requires_review=1)
    checkpoint.update(config_ref_json=tasks._json(prior_config),
                      input_refs_json=tasks._json([brief, launch_ref]))

    review_ref = result['review']['submission_ref']
    packet = submission_packet(source,review_ref)
    remapped = {**packet, 'artifact_refs':[{**ref,**retained(ref)} for ref in packet['artifact_refs']],
                'evidence_refs':[retained(ref) for ref in packet['evidence_refs']]}
    original_submission = retained(review_ref)
    packet_raw = (tasks._json(remapped)+'\n').encode()
    local_submission = _save_fixed(root,directory/'review-packet.json',packet_raw)
    original_review.update(input_ref_json=tasks._json(local_submission),sender_actor=actor_json)
    local_reviewer_receipt = retained(reviewer_receipt)
    review_run.update(config_ref_json=tasks._json(retained(json.loads(review_run['config_ref_json']))),
                      input_refs_json=tasks._json([local_submission]))
    opinion = retained(result['review']['opinion']['ref'])
    review_return.update(result_ref_json=tasks._json(opinion),
                         native_receipt_json=tasks._json(local_reviewer_receipt),
                         artifact_refs_json=tasks._json([{**ref,**retained(ref)}
                                                        for ref in json.loads(review_return['artifact_refs_json'])]))
    fact = {'request_id':request['id'],'run_id':run['id'],'native_identity':run['native_identity'],
            'scope':request['required_scope'],'source_workspace':str(source),
            'authority_ref':result['authority_ref'],'binding_ref':result['binding_ref'],'account':result['platform_account'],
            'objects':sorted(key.replace(':','/',1).replace('@','/') for key in result['candidate_refs']),
            'source_candidate_refs':result['candidate_refs'],'original_review_ref':original_submission,
            'review_id':original_review['id'],'opinion_ref':opinion,'review_return_id':review_return['id']}
    return fact, ((original, checkpoint, receipt), (original_review, review_run, local_reviewer_receipt)), review_return


def _stage_rows(c, root, target, actor, fact, rows, returned):
    from harness_scope import _scope_rows, contract, set_contract
    task_contract = contract(c,'task',target['id']) or {}
    if task_contract.get('body',{}).get('endpoint') not in ('saved_draft','submitted','published'):
        raise ValueError('The destination contract does not authorize a saved draft.')
    if any(row['scope_id'] in fact['scope'] and row.get('target_endpoint') in ('evidence','candidate')
           for row in _scope_rows(c,target)):
        raise ValueError('The current destination scope restricts this author to local evidence or a candidate.')
    rev = target['plan_revision']
    for request, run, receipt in rows:
        _new_row(c,'work_requests',{**request,'plan_revision':rev})
        _new_row(c,'work_runs',{**run,'plan_revision':rev,'task_revision':target['revision']})
        tasks._run_event(c,tasks._row(c,'work_runs',run['id']),'run-outcome',actor,receipt,
                         {'outcome':'succeeded','source':'original_workspace_checkpoint'})
    _new_row(c,'work_returns',{**returned,'plan_revision':rev})
    authority = fact['authority_ref']
    set_contract(c,root,'request',fact['request_id'],{'endpoint':'saved_draft','review_order':'review_before_draft',
                'authority_refs':[authority]},authority,actor)
    tasks._event(c,tasks._row(c,'work_tasks',target['id']),HANDOFF,actor,fact)


def stage(root, source, request_id, binding_path, config_path, actor, *, native_copy=_native_copy):
    """Register an already reviewed checkpoint once, without launching it."""
    from agent_runtime import load_config
    from task_ledger.sessions import reference
    root, source = (Path(path).resolve(strict=True) for path in (root,source))
    actor = tasks.verified_actor(root,actor)
    binding_ref = reference(root,binding_path)
    binding = json.loads(_verified_bytes(root,binding_ref))
    config = load_config(root,config_path,'executor')
    _host_store(root,config)
    if request_id != binding['exclusive_author']['original_request']:
        raise ValueError('Select the exact original request named by the handoff.')

    def admitted_owner(target):
        if tasks.native_key(target['owner_actor']) != tasks.native_key(actor):
            tasks._fail('scope_authority_required','The current original lead must stage the handoff.',target['id'])

    try:
        with FileLock(root,['original-workspace-handoff',binding['exclusive_author']['id']]):
            with closing(tasks._connect(root,True)) as c:
                target = tasks._row(c,'work_tasks',binding['package_id'])
                admitted_owner(target)
                if prior := handoff(c,target['id'],request_id):
                    if prior['binding_ref'] != binding_ref or prior['worker_config'] != config['config_ref']:
                        raise ValueError('Use the exact existing registered handoff and its original configuration.')
                    return {'state':'already_staged',**prior}
            with _inspection(root,source,request_id,binding_path,native_copy) as (result, proof, artifact, binding, source_task, request, run):
                if result['waiting_for_original_review']:
                    return {**result,'state':'waiting_original_review'}
                with native_read_lock(Path(artifact['path']).with_name('session.lock'),exclusive=True):
                    _locked_artifact(artifact)
                    fact, rows, returned = _prepare_rows(root,source,actor,result,request,run)
                    from execution_lease import atomic_json
                    journal = root/'.control'/('transfer-'+hashlib.sha256(request_id.encode()).hexdigest()+'.json')
                    saved = json.loads(journal.read_bytes()) if journal.is_file() else {}
                    if saved and (saved.get('binding')!=binding_ref or saved.get('source_artifact')!=artifact
                                  or saved.get('config')!=config['config_ref']):
                        raise ValueError('A different original staging attempt needs reconciliation.')
                    # A crash after copy and before the durable journal is left
                    # unresolved, never treated as permission to replace a log.
                    copied = _publish_native(root,config,proof,prior=saved.get('destination_artifact'))
                    atomic_json(journal,{'binding':binding_ref,'source_artifact':artifact,
                                         'config':config['config_ref'],'destination_artifact':copied})
                    fact.update(source_artifact=artifact,destination_artifact=copied,worker_config=config['config_ref'])
                    with tasks.transaction(root) as c:
                        target = tasks._row(c,'work_tasks',binding['package_id'])
                        admitted_owner(target)
                        _workspace_facts(c,root,source_task,binding)
                        _stage_rows(c,root,target,actor,fact,rows,returned)
                    return {'state':'staged',**fact}
    except (ExecutionBusy,BlockingIOError):
        return {'state':'transfer_busy','request_id':request_id,'may_launch':False}


def registered(root, request):
    with closing(tasks._connect(root, True)) as c:
        return handoff(c,request['task_id'],request['id'])


def observe_checkpoint(root, run):
    request = tasks.read_request(root,run['request_id'])
    item = registered(root,request)
    try:
        if (not item or item['run_id']!=run['id'] or item['native_identity']!=run['native_identity']
                or run['stop_requested'] or run['outcome']!='succeeded'):
            raise ValueError('No current unstopped exact source checkpoint.')
        _locked_artifact(item['source_artifact'])
        _locked_artifact(item['destination_artifact'])
        return {'state':'exited','source':HANDOFF}
    except (OSError,ValueError) as exc:
        return {'state':'unknown','source':HANDOFF,'reason':str(exc)}


@contextmanager
def original_session_exclusion(root, request):
    item = registered(root,request)
    if not item:
        yield
        return
    original = item['source_artifact']
    try:
        with native_read_lock(Path(original['path']).with_name('session.lock'),exclusive=True):
            _locked_artifact(original)
            with TemporaryDirectory(prefix='workbench-source-guard-') as temp:
                source = Path(temp)
                original_root = Path(item['source_workspace'])
                ledger_snapshot(original_root,source)
                with closing(tasks._connect(source,True)) as c:
                    task = tasks._row(c,'work_tasks',request['task_id'])
                    latest = c.execute('SELECT id,outcome,stop_requested FROM work_runs WHERE request_id=? '
                                       'ORDER BY created_at DESC,id DESC LIMIT 1',(request['id'],)).fetchone()
                    if (not latest or latest['id']!=item['run_id'] or latest['stop_requested']
                            or latest['outcome']!='succeeded' or task['state'] not in ('active','completed')
                            or tasks._delegation_decisions(c,task['id']).get(request['id'],{}).get('action')=='end'):
                        raise ValueError('The original ledger stopped or advanced this handoff.')
                    original_request = _selected(c,'work_requests',request['id'])
                    if _unresolved_operations(c,original_root,original_request,require_readback=True):
                        raise ValueError('The original ledger still has an unresolved write effect.')
            yield
    except BlockingIOError as exc:
        raise ExecutionBusy('The original native Session is still owned by its source writer.') from exc


def admit_writer(c, request):
    """The transferred scope keeps one original author after staging."""
    for row in c.execute('SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=?',
                         (request['task_id'],HANDOFF)):
        item = json.loads(row[0])
        if (item['request_id'] != request['id']
                and set(item['scope']).intersection(json.loads(request['required_scope_json']))):
            tasks._fail('transferred_writer_conflict','This scope belongs to the transferred original author.',
                        item['request_id'])


def admit_review(c, request):
    if c.execute("""SELECT 1 FROM work_task_events WHERE task_id=? AND kind=?
                 AND json_extract(payload_json,'$.review_id')=?""",
                 (request['task_id'],HANDOFF,request['id'])).fetchone():
        tasks._fail('original_review_delivered','The transferred original independent opinion is already available.',
                    request['id'])
