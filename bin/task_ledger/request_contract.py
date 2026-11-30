"""Read a delegated scope now or at the exact ledger event that consumed it."""
import json

import harness_tasks as t


def bound_contracts(c,request,*,event_id=None):
    # Later contract edits at the same plan version also cannot widen this
    # delegation. Use the last parent contract actually available at binding.
    row=c.execute('''SELECT json_extract(payload_json,'$.after') FROM work_task_events
        WHERE task_id=? AND kind='contract-updated' AND plan_revision<=? AND created_at<=?
          AND json_extract(payload_json,'$.after.subject_kind')='task' ORDER BY id DESC LIMIT 1''',
        (request['task_id'],request['plan_revision'],request['created_at'])).fetchone()
    parent=json.loads(row[0]) if row else None
    if parent is None:
        original=c.execute('''SELECT json_extract(payload_json,'$.baseline.contract') FROM work_task_events
            WHERE task_id=? AND plan_revision=? AND created_at<=? AND kind IN ('create','revise','reopen')
            ORDER BY id DESC LIMIT 1''',(request['task_id'],request['plan_revision'],request['created_at'])).fetchone()
        parent=json.loads(original[0]) if original and original[0] else None
    if event_id is None:
        from harness_scope import contract
        return contract(c,'request',request['id']),parent
    own=c.execute('''SELECT json_extract(payload_json,'$.after') FROM work_task_events
        WHERE task_id=? AND id<=? AND kind='contract-updated'
        AND json_extract(payload_json,'$.after.subject_kind')='request'
        AND json_extract(payload_json,'$.after.subject_id')=? ORDER BY id DESC LIMIT 1''',
        (request['task_id'],event_id,request['id'])).fetchone()
    return (json.loads(own[0]) if own else None),parent


def effective_contract(c,request,*,event_id=None):
    own,parent=bound_contracts(c,request,event_id=event_id)
    sources=[parent['source_ref']] if parent else []
    inherited=(parent or {}).get('body',{})
    parent_exclusions=inherited.get('scope_boundary',{}).get('out_of_scope')
    if request['kind']=='plan' and (previous:=t.finite.request_configs(c,request['task_id']).get(request['id'],{}).get('continues_request_id')):
        original=effective_contract(c,t._decode(t._row(c,'work_requests',previous)),event_id=event_id)
        inherited=original['body']
        sources.extend(original['source_refs'])
    change=(own or {}).get('body',{})
    body={**inherited,**change}
    if request['independent']:
        body['endpoint'] = 'evidence'
    elif request['kind'] == 'plan' and body.get('endpoint') in ('saved_draft','submitted','published'):
        from delivery_evidence import _json
        brief = _json(t.workspace_root(c), request['input_ref'])
        if isinstance(brief, dict) and brief.get('data_support') is False:
            body['endpoint'] = 'evidence'
    for name in ('scope_boundary','acceptance','interfaces'):
        first,second=inherited.get(name,{}),change.get(name,{})
        if first or second:
            body[name]={**first,**second}
            if name!='scope_boundary' and (first.get('refs') or second.get('refs')):
                body[name]['refs']=list({t._json(ref):ref for ref in first.get('refs',[])+second.get('refs',[])}.values())
    boundary=body.get('scope_boundary',{})
    exclusions=list(dict.fromkeys(value for value in (parent_exclusions,inherited.get('scope_boundary',{}).get('out_of_scope'),
                                                      change.get('scope_boundary',{}).get('out_of_scope')) if value))
    if exclusions:
        boundary['out_of_scope']='\n'.join(exclusions)
    authority=inherited.get('authority_refs',[])+change.get('authority_refs',[])
    if body.get('endpoint') in ('evidence','candidate'):
        body.pop('review_order', None)
        if inherited.get('endpoint') in ('saved_draft','submitted','published'):
            # An explicit narrower endpoint still retains its own cited
            # evidence, including a named scope/authority source for reading.
            authority = change.get('authority_refs',[])
        body['authority_refs'] = list({t._json(ref):ref for ref in authority}.values())
    elif authority:
        body['authority_refs']=list({t._json(ref):ref for ref in authority}.values())
    return {'body':body,'plan_revision':request['plan_revision'],'scope_ids':request['required_scope'],
            'brief_ref':request['input_ref'],'source_refs':list({t._json(ref):ref for ref in
                 [*sources,*([own['source_ref']] if own else [])]}.values())}
