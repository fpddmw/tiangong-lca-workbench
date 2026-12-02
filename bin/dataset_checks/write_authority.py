"""Admission for exact managed dataset mutations at the trusted CLI launcher."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from task_ledger import decisions
import harness_tasks as tasks
from delivery_evidence import operation_effect, public_argv
from task_ledger.finite_work import _package_id, request_configs
from dataset_checks.references import UUID, VERSION, reference_body
from dataset_checks.native_journal import pending_writes


FLOW_TYPES = ('Elementary flow', 'Product flow', 'Waste flow')


def exact_action(argv):
    argv = public_argv(argv)
    if (operation_effect(argv)=='possible_write' and len(argv)>=3
            and argv[0]=='dataset' and argv[2] in ('create','save','delete')):
        return argv[1], argv[2]
    if argv[:3]==['dataset','model','result-group'] and operation_effect(argv)=='possible_write':
        return 'model','result-group'
    return None


def _flow_type(content):
    try:
        kind = content['flowDataSet']['modellingAndValidation']['LCIMethod']['typeOfDataSet']
    except (KeyError, TypeError):
        kind = None
    if kind not in FLOW_TYPES:
        raise ValueError('The exact Flow content must establish its elementary, product or waste category.')
    return kind


def _identity(kind, ident, version):
    if not isinstance(ident, str) or not UUID.fullmatch(ident) or not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('Managed mutation requires an exact native UUID and version.')
    return f'{kind}/{ident.lower()}/{version}'


def _binding(value, env):
    account = env.get('TIANGONG_LCA_EXPECTED_USER_ID')
    project = env.get('TIANGONG_LCA_EXPECTED_PROJECT_REF')
    environment = value.get('expectedEnvironment')
    origin = urlsplit(environment) if isinstance(environment, str) else None
    configured_url = env.get('TIANGONG_LCA_API_BASE_URL')
    configured = urlsplit(configured_url) if configured_url else None
    if (not account or not project or value.get('expectedActor') != account
            or origin is None or origin.scheme not in ('https', 'http') or not origin.hostname
            or (configured and (origin.scheme, origin.netloc) != (configured.scheme, configured.netloc))):
        raise ValueError('Managed mutation request conflicts with the configured actor or project.')
    return account, project, environment


def literal_request(action, raw, env):
    """Bind the exact target and both the compare-and-swap and proposed bodies."""
    kind, verb = action
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Managed mutation requires an exact native request object.')
    if verb=='result-group':
        if value.get('action') in ('inspect','recover'):
            return None
        if value.get('action')!='save' or 'baseline' not in value:
            raise ValueError('Use the documented Model result-group save, inspect or recover request.')
        account,project,environment=_binding(value,env)
        target=_identity(kind,value.get('modelId'),value.get('version'))
        return {'object':target,'action':verb,'account':account,'project':project,'environment':environment,
                'categories':[],'request':value,'requires_grant':False}
    ident, version = value.get('id'), value.get('version')
    target = _identity(kind, ident, version)
    content = value.get('expectedContent') if verb == 'delete' else value.get('content')
    canonical_kind = 'lifecyclemodel' if kind == 'model' else kind
    bodies = [content, value.get('expectedContent')] if verb == 'save' else [content]
    for body in bodies:
        key, _ = reference_body(body)
        if key != (canonical_kind, ident, version):
            raise ValueError('Managed mutation target conflicts with the candidate or expected content identity.')
    categories = sorted({_flow_type(body) for body in bodies}) if kind == 'flow' else []
    account, project, environment = _binding(value, env)
    return {'object':target, 'action':verb, 'account':account, 'project':project,
            'environment':environment, 'categories':categories, 'request':value,
            'requires_grant': verb == 'delete' or 'Elementary flow' in categories}


def freeze_group_input(root, home, raw, original_path):
    """Preserve the installed adapter's relative-file semantics for frozen stdin."""
    value=json.loads(raw)
    if not isinstance(value,dict) or value.get('action')!='save':
        return raw, []
    from production_review import scientific_path, _save_fixed
    def resolved(value):
        path=Path(value)
        if not path.is_absolute():
            if original_path is None:
                raise ValueError('A Model result-group request on stdin uses absolute file references.')
            path=original_path.parent/path
        return str(scientific_path(root,path))

    members=[]
    if value.get('baseline') is not None:
        source=Path(resolved(value['baseline']))
        source_bytes=source.read_bytes()
        before=json.loads(source_bytes)
        if (before.get('modelId')!=value.get('modelId') or before.get('version')!=value.get('version')
                or before.get('expectedActor')!=value.get('expectedActor')
                or before.get('expectedEnvironment')!=value.get('expectedEnvironment')):
            raise ValueError('The Model result-group baseline does not bind this exact Model, account and environment.')
        members=[_identity('process',item.get('id'),item.get('version')) for item in before['snapshot']['members']]
        value['baseline']=_save_fixed(root,home/'model-group-baseline.json',source_bytes)['path']
    generation=value.get('generation',{})
    model=generation.get('source_model',{})
    sources=generation.get('process_sources',{})
    if name:=model.get('json_ordered_path'):
        model['json_ordered_path']=resolved(name)
    if name:=sources.get('process_catalog_path'):
        sources['process_catalog_path']=resolved(name)
    for field in ('process_json_files','process_json_dirs','run_dirs'):
        if sources.get(field):
            sources[field]=[resolved(name) for name in sources[field]]
    return json.dumps(value,ensure_ascii=False).encode(), members


def target_lock(root, request):
    from env_run import cli_state_home
    from execution_lease import FileLock
    return FileLock(root, ['dataset-mutation',request['environment'],request['object']],
                    directory=cli_state_home(root)/'tiangong-lca-cli'/'target-locks')


def _review_precedes_draft(c, root, request, mutation):
    from harness_package import author_lineage
    from scientific_review.delta import packet_bodies
    from scientific_review.rounds import completed_return, read_submission, recorded_assessments, _original_text

    targets = {tuple(key.split('/')) for key in (mutation['object'], *mutation.get('members', ()))}
    targets = {('lifecyclemodel' if kind == 'model' else kind, ident.lower(), version)
               for kind, ident, version in targets}
    indexes = recorded_assessments(c, request['task_id'])
    lineage = author_lineage(c, request)
    for row in c.execute("""SELECT ret.* FROM work_returns ret JOIN work_requests q ON q.id=ret.request_id
            WHERE q.independent=1 AND q.parent_request_id IN (SELECT value FROM json_each(?))""", (tasks._json(lineage),)):
        if (not completed_return(c, row) or indexes.get(row['id'], {}).get('conclusion') == 'not_assessed'
                or not _original_text(root, json.loads(row['result_ref_json'])).strip()):
            continue
        review = tasks._decode(tasks._row(c, 'work_requests', row['request_id']))
        _, packet = read_submission(root, c, review)
        bodies, missing, ambiguous = packet_bodies(root, packet)
        if not missing and not ambiguous:
            targets.difference_update(bodies)
        if not targets:
            return True
    return False


def admit(root, run, mutation, env, *, pending=None):
    """Resolve live controls and authorizations for the exact typed request."""
    account, project = mutation['account'], mutation['project']

    with closing(tasks._connect(root, True, timeout=1)) as c:
        tasks.ensure_schema(c)
        row = tasks._row(c, 'work_runs', run['id'])
        request_id = row['request_id']
        if request_id != run['request_id']:
            raise ValueError('Managed mutation run does not match its original request.')
        request = tasks._decode(tasks._row(c, 'work_requests', request_id))
        task = request['task_id']
        package = _package_id(request, request_configs(c, task))
        scope = {'task': task, 'package': package, 'object':mutation['object'],
                 'action':mutation['action'], 'project':project, 'account':account}
        result = {'scope':scope, 'decisions':[], 'flow_categories':mutation['categories']}
        from session_transfer import handoff
        if transfer := handoff(c,task,request_id):
            identity = json.loads(row['native_identity_json'] or 'null')
            if (not identity or tasks.native_key(identity) != tasks.native_key(transfer['native_identity'])
                    or account != transfer['account'] or mutation['object'] not in transfer['objects']
                    or mutation['action'] != 'save' or mutation.get('members')):
                return {**result,'status':'transferred_writer_scope_mismatch'}
        from harness_scope import effective_contract, endpoint
        agreement = effective_contract(c, request)
        if request['independent']:
            return {**result,'status':'read_only_assignment'}
        workflow_overrides = decisions.resolve(
            root,
            {'task': task, 'package': package},
            subject=decisions.WORKFLOW_OVERRIDE,
            connection=c,
        )['subjects']
        active_overrides: dict[str, list[str]] = {}
        for rule in workflow_overrides:
            if rule['status'] == 'applicable':
                for item in rule['decisions']:
                    active_overrides.setdefault(item['statement'], []).append(item['id'])
        if endpoint(agreement) in ('evidence','candidate'):
            if 'allow_direct_draft' in active_overrides:
                result['decisions'].extend(active_overrides['allow_direct_draft'])
            else:
                return {**result,'status':'read_only_assignment'}
        from delivery_evidence import _json
        brief = _json(root,request['input_ref'])
        if isinstance(brief,dict) and brief.get('data_support') is False:
            if 'allow_direct_draft' in active_overrides:
                for did in active_overrides['allow_direct_draft']:
                    if did not in result['decisions']:
                        result['decisions'].append(did)
            else:
                return {**result,'status':'read_only_assignment'}
        original_task = tasks._row(c, 'work_tasks', task)
        controls = tasks._delegation_decisions(c, task)
        if (original_task['state']!='active' or row['stop_requested'] or row['outcome'] in ('stopped','failed','unknown','succeeded')
                or controls.get(request_id,{}).get('action')=='end'):
            return {**result, 'status':'stopped'}
        from task_ledger.central_binding import binding
        if binding(c, task):
            from central_packages import write_block_detail
            targets = [mutation['object'], *mutation.get('members', [])]
            blocked, detail = write_block_detail(c, root, task, targets)
            if blocked:
                return {**result, 'status': blocked, **({'detail': detail} if detail else {})}
        expanded=[scope]
        if mutation['action']=='result-group':
            expanded.append({**scope, 'action':'save' if mutation['request'].get('baseline') is not None else 'create'})
            expanded.extend({**scope,'action':action,'object':member}
                            for member in mutation.get('members',[]) for action in ('save','delete'))
        controls = [d for item in expanded
                    for d in decisions.resolve(root,item,subject=decisions.DATASET_WRITE,connection=c)['subjects']]
        grants = decisions.resolve(root, scope, subject=decisions.DATASET_WRITE_GRANT, connection=c)['subjects'] if mutation['requires_grant'] else []
    for rule in controls:
        result['decisions'].extend(d['id'] for d in rule['decisions'])
        if rule['status'] != 'applicable':
            return {**result, 'status': rule['status']}
        if any(d['statement']=='stop' for d in rule['decisions']):
            return {**result, 'status': 'stopped'}
    if mutation['requires_grant']:
        if not grants:
            return {**result,'status':'authorization_required'}
        grant, = grants
        result['decisions'].extend(d['id'] for d in grant['decisions'])
        if grant['status']!='applicable' or not all(d['statement']=='allow' and d['scope']==scope for d in grant['decisions']):
            return {**result,'status':'authorization_unverified'}
    if pending is None:
        pending = pending_writes(env,mutation)
    if pending:
        return {**result,'status':'original_effect_unknown','attempts':pending}
    if (agreement['body'].get('review_order') == 'review_before_draft'
            and mutation['action'] in ('create','save','result-group')):
        with closing(tasks._connect(root, True, timeout=1)) as c:
            if not _review_precedes_draft(c, root, request, mutation):
                if 'waive_review_before_draft' in active_overrides:
                    for did in active_overrides['waive_review_before_draft']:
                        if did not in result['decisions']:
                            result['decisions'].append(did)
                else:
                    return {**result,'status':'independent_review_required'}
    return {**result, 'status': 'admitted'}
