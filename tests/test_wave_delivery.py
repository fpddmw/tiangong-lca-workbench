"""Isolated delivery, scientific round and batch execution checks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import delivery_evidence as evidence
import harness
from task_ledger import decisions
from platform_review import submission as batch
import harness_scope as scope
import harness_tasks as tasks
import harness_wave as wave
import review_fixtures
from scientific_review import rounds
import run_worker
import test_wave_coordination as fixture


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        fixture.WaveTests.setUp(self)
        self.submission_config = self.root / '.control/runtime.local.json'
        self.submission_config.write_text('{"disable_lead_review_submit": false}')
    tearDown = fixture.WaveTests.tearDown
    actor = fixture.WaveTests.actor
    save = fixture.WaveTests.save
    call = fixture.WaveTests.call
    request = fixture.WaveTests.request
    cli = fixture.WaveTests.cli
    decision = fixture.WaveTests.decision
    current = fixture.WaveTests.current

    def reviewer_return(self, review, label, text):
        source = self.root / (label + '.md')
        source.write_text(text, encoding='utf-8')
        result = self.cli('work-return', '--request', review['id'], '--result', str(source), actor=self.reviewer)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def register(self, number, previous=None, *, second_object=False):
        parent=tasks.read_request(self.root,'request')
        candidate=self.save('candidate-'+str(number),review_fixtures.process(amount=str(number)))
        artifacts=[candidate]
        if second_object:
            artifacts.append(self.save('flow-'+str(number),review_fixtures.flow(label='Input '+str(number))))
        packet = {'authors':[self.worker], 'review_scope':('按原含水率换算，湿料 0.8 t 对应 0.6 t 干基，请复核。'
                                                           if number==2 else '核实这一版每吨干产品的上游负担。'),
                  'artifact_refs':artifacts, 'evidence_refs':[candidate]}
        if previous:
            opinion = tasks.read_return(self.root, run_worker._direct_return_id(self.root, previous['id']))
            packet['prior_review']={'review_id':previous['id'],'submission_ref':previous['input_ref'],
                                    'return_id':opinion['id'],'opinion_ref':opinion['result_ref']}
        with patch.dict('os.environ',CODEX_THREAD_ID='lead'):
            return run_worker._program_review_request(self.root,SimpleNamespace(actor=self.lead),parent,packet)

    def test_real_recurrence_and_one_explicit_extra_round(self):
        self.request()
        defect = '投入按吨湿料、产品按干基，这会改变消费者的单位负担，请按原含水率换算并复算。\n'
        first=self.register(1)
        self.reviewer_return(first,'first',defect)
        second=self.register(2,first)
        corrected=self.reviewer_return(second,'second','我用原含水率复算了第二版，产品和投入已统一到同一干基。')
        self.assertFalse(any(item['action']=='review_correction' for item in self.current()['actionable']))
        third=self.register(3,second)
        returned=self.reviewer_return(third,'third',defect+'第二版已按原含水率修复，第三版重新用了吨湿料。')
        self.assertFalse(any(item['action']=='review_correction' for item in self.current()['actionable']))
        result=self.cli('work-review-record','--return-id',returned['id'],'--conclusion','material_issue',
                        '--basis',returned['result_ref']['path'],'--recurs-after',corrected['id'],actor=self.reviewer)
        self.assertEqual(result.returncode,0,result.stderr)
        pending=self.current()['actionable']
        raised, = [item for item in pending if item['action']=='review_correction']
        self.assertEqual(raised['return_id'],returned['id'])
        self.assertEqual(raised['recurs_after'],corrected['id'])
        with closing(tasks._connect(self.root,True)) as c:
            self.assertEqual([state for _,state in rounds.unit_state(c,'task','request')],['used']*3)
            readback=rounds.opinion_view(c,self.root,second)['opinion']
        self.assertIn('已统一',readback['text'])
        self.assertEqual(readback['tracking']['prior_review']['review_id'],first['id'])
        self.assertEqual(readback['author_handling'][0]['pointer'],'/review_scope')
        self.assertEqual(readback['tracking']['current']['conclusions'],[])
        self.assertEqual(self.register(3,second)['id'],third['id'])
        with self.assertRaises(tasks.WorkConflict) as blocked:
            self.register(4,third)
        self.assertEqual(blocked.exception.code,'review_round_budget')
        unit=blocked.exception.record_id
        self.assertIn(unit,{item['object'] for item in self.current()['actionable']})
        args=('work-decision-record','--review',blocked.exception.review_request,'--add','1','--reason','复核原干基分母')
        self.assertNotEqual(self.cli(*args,actor=self.worker).returncode,0)
        grant=self.cli(*args)
        self.assertEqual(grant.returncode,0,grant.stderr)
        self.assertEqual(json.loads(self.cli(*args).stdout),json.loads(grant.stdout))
        four=self.register(4,third)
        self.reviewer_return(four,'four',defect)
        with self.assertRaises(tasks.WorkConflict):
            self.register(5,four)
        handoff=self.save('same-unit-handoff',{'purpose':'The same use and original remaining revision.'})
        assigned=self.cli('work-request','--task','task','--brief',handoff['path'],'--continues','request',
                          '--scope','a','--scope','b')
        self.assertEqual(assigned.returncode,0,assigned.stderr)
        successor=json.loads(assigned.stdout)['id']
        another=self.save('same-unit-review',{'purpose':'Review the same open scientific issue.'})
        blocked=self.cli('work-request','--task','task','--review-of',successor,'--brief',another['path'])
        self.assertEqual(json.loads(blocked.stderr)['code'],'review_round_budget')

    def test_consumed_grant_and_exact_active_resubmission_retires_old_budget_card(self):
        self.request()
        for number in range(1,4):
            original = self.register(number)
            self.reviewer_return(original, f'original-{number}', 'Use the original dry mass for this decision.')
        with self.assertRaises(tasks.WorkConflict) as held:
            self.register(4)
        old_id = held.exception.review_request
        self.assertIn(old_id, {i.get('review_id') for i in self.current()['actionable']})
        grant = self.cli('work-decision-record','--review',old_id,'--add','1','--reason','Review exact revised draft.')
        self.assertEqual(grant.returncode, 0, grant.stderr)
        parent = tasks.read_request(self.root, 'request')
        with closing(tasks._connect(self.root, True)) as c:
            original, _, _ = rounds._events(c,'task',rounds.HELD)[-1]
        packet = rounds.submission_packet(self.root, original['submission_ref'])
        packet.pop('request_identity', None)
        packet['review_scope'] = 'Please assess the same exact revised dry-mass candidate.'
        with patch.dict(os.environ, CODEX_THREAD_ID='lead'):
            new = run_worker._program_review_request(self.root, SimpleNamespace(actor=self.lead), parent, packet)
        self.assertNotEqual(new['id'], old_id)
        projected = self.current()
        self.assertFalse(any(i.get('review_id') == old_id for i in projected['actionable']))
        resolved, = [i for i in projected['resolved'] if i['review_id'] == old_id]
        self.assertEqual(resolved['successor_review_id'], new['id'])

    def test_seen_unhandled_budget_card_wakes_exact_lead_after_producer_restart(self):
        self.request()
        for number in range(1,4):
            original = self.register(number)
            self.reviewer_return(original, f'for-wakeup-{number}', 'The original use still needs another decision.')
        with self.assertRaises(tasks.WorkConflict) as held:
            self.register(4)
        first = json.loads(self.cli('work-show','--mine').stdout)
        seen = json.loads(self.cli('work-show','--mine','--after',first['cursor']).stdout)
        self.assertEqual(seen['new'], [])
        self.assertEqual(seen['status'], 'actionable')
        endpoint = self.root / 'wake.sock'
        script = str(Path(run_worker.__file__).with_name('lead_wakeup.py'))
        command = [sys.executable,script,'--root',str(self.root),'--once']
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener, ThreadPoolExecutor(1) as pool:
            listener.bind(str(endpoint))
            endpoint.chmod(0o600)
            listener.listen()
            listener.settimeout(6)
            denied = self.cli('work-wakeup','--task','task','--socket',str(endpoint),actor=self.other)
            self.assertNotEqual(denied.returncode,0)
            bound = self.cli('work-wakeup','--task','task','--socket',str(endpoint))
            self.assertEqual(bound.returncode,0,bound.stderr)

            def receive():
                connection, _ = listener.accept()
                with connection, connection.makefile('rb') as stream:
                    event = json.loads(stream.readline())
                    connection.sendall((json.dumps({'ack':event['id']}) + '\n').encode())
                    return event

            delivery = pool.submit(receive)
            producer = subprocess.run(command,capture_output=True,text=True,timeout=8)
            self.assertEqual(producer.returncode,0,producer.stderr)
            event = delivery.result(timeout=7)
            self.assertEqual(event['target'], list(tasks.native_key(self.lead)))
            self.assertEqual(event['card']['reason'], 'round_budget')
            self.assertEqual(json.loads(producer.stdout)['acknowledged'],[event['id']])
            restarted = subprocess.run(command,capture_output=True,text=True,timeout=8)
            self.assertEqual(json.loads(restarted.stdout)['acknowledged'],[])
            # A newer actionable card on this exact assignment still respects stop priority.
            with patch.dict(os.environ, CODEX_THREAD_ID='lead'):
                tasks.mutate(self.root,'run-intent',self.lead,{'id':'stopped-author','request_id':'request',
                    'operation':'start','target_host':'codex','config_ref':self.evidence,'input_refs':[self.evidence]})
                tasks.mutate(self.root,'run-stop',self.lead,{'id':'stopped-author','summary':'Original user stop'})
            with self.assertRaises(tasks.WorkConflict):
                self.register(5)
            stopped = subprocess.run(command,capture_output=True,text=True,timeout=8)
            self.assertEqual(json.loads(stopped.stdout)['acknowledged'],[])

    def test_lead_wakeup_leaves_sqlite_writer_free_until_socket_ack(self):
        import lead_wakeup

        self.request()
        self.call(self.worker, 'return', {'id':'waiting-for-adoption', 'request_id':'request',
            'result_ref':self.evidence, 'summary':'Completed a handoff for the lead.',
            'artifact_refs':[], 'coverage':['a'], 'remaining_scope':['b']})
        endpoint = self.root/'wake.sock'
        command = [sys.executable, str(Path(lead_wakeup.__file__)), '--root', str(self.root), '--once']
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener, ThreadPoolExecutor(1) as pool:
            listener.bind(str(endpoint))
            endpoint.chmod(0o600)
            listener.listen()
            listener.settimeout(6)
            bound = self.cli('work-wakeup', '--task', 'task', '--socket', str(endpoint))
            self.assertEqual(bound.returncode, 0, bound.stderr)

            def receive():
                connection, _ = listener.accept()
                with connection, connection.makefile('rb') as stream:
                    event = json.loads(stream.readline())
                    with closing(sqlite3.connect(self.root/'.control/harness.sqlite', timeout=.23)) as writer:
                        writer.execute('BEGIN IMMEDIATE')
                        writer.rollback()
                    connection.sendall((json.dumps({'ack':event['id']})+'\n').encode())
                    return event['id']

            delivery = pool.submit(receive)
            producer = subprocess.run(command, capture_output=True, text=True, timeout=8)
            ident = delivery.result(timeout=7)
            self.assertEqual(producer.returncode, 0, producer.stderr)
            self.assertEqual(json.loads(producer.stdout)['acknowledged'], [ident])
            self.assertEqual(lead_wakeup.flush(self.root), [])
            with closing(tasks._connect(self.root, True)) as c:
                rows = c.execute('SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=?',
                                 ('task',lead_wakeup.ACK)).fetchall()
            self.assertEqual([json.loads(row[0])['id'] for row in rows], [ident])

    def test_public_review_shares_atomic_budget_and_incomplete_original_frees_round(self):
        self.request()
        early=self.register(1)
        stopped=self.reviewer_return(early,'summary','The tool stopped before assessing the evidence.')
        marked=self.cli('work-review-record','--return-id',stopped['id'],'--conclusion','not_assessed',
                        '--basis',stopped['result_ref']['path'],actor=self.reviewer)
        self.assertEqual(marked.returncode,0,marked.stderr)
        self.register(2)
        self.register(3)
        a=self.save('public-a',{'goal':'Review original public A'})
        b=self.save('public-b',{'goal':'Review original public B'})
        def submit(ref):
            return self.cli('work-request','--task','task','--review-of','request','--brief',ref['path'])
        with ThreadPoolExecutor(2) as pool:
            one,two=pool.map(submit,(a,b))
        self.assertEqual(sorted((one.returncode,two.returncode)),[0,1])
        rejected=one if one.returncode else two
        self.assertEqual(json.loads(rejected.stderr)['code'],'review_round_budget')

    def test_three_plain_opinions_block_a_fourth_without_an_index(self):
        self.request()
        text = '投入按吨湿料、产品按干基，这会改变消费者的单位负担，请按原含水率换算并复算。'
        originals = [self.reviewer_return(self.register(number), str(number), text) for number in range(1,4)]
        with closing(tasks._connect(self.root, True)) as c:
            self.assertFalse(rounds.recorded_assessments(c, 'task'))
            self.assertEqual([state for _, state in rounds.unit_state(c,'task','request')], ['used']*3)
        with patch.dict('os.environ', CODEX_THREAD_ID='worker'):
            readback = run_worker.programmatic(self.root, originals[-1]['request_id'], read_result=True)
        self.assertEqual(readback['original_opinion']['opinion']['text'], text)
        with self.assertRaises(tasks.WorkConflict) as blocked:
            self.register(4)
        self.assertEqual(blocked.exception.code, 'review_round_budget')

    def test_held_review_selects_exact_object_and_extra_round_is_atomic(self):
        self.request()
        for number in range(1,4):
            original=self.register(number,second_object=True)
            self.reviewer_return(original,'original-'+str(number),'The dry-mass denominator needs the original moisture correction.')
        with self.assertRaises(tasks.WorkConflict) as denied:
            self.register(4,second_object=True)
        args=('work-decision-record','--review',denied.exception.review_request,'--add','1','--reason','Assess the amended denominator.')
        choices=json.loads(self.cli(*args).stdout)
        self.assertEqual(choices['state'],'select_object')
        self.assertEqual(set(choices['objects']),{'process/'+review_fixtures.PROCESS_ID,'flow/'+review_fixtures.FLOW_ID})
        for object_id in choices['objects']:
            granted=self.cli(*args,'--object',object_id)
            self.assertEqual(granted.returncode,0,granted.stderr)
        def compete(number):
            try:
                return self.register(number,second_object=True)['id']
            except tasks.WorkConflict as error:
                return error.code
        with patch.dict('os.environ',CODEX_THREAD_ID='lead'), ThreadPoolExecutor(2) as pool:
            result=list(pool.map(compete,(4,5)))
        self.assertEqual(result.count('review_round_budget'),1,result)

    def test_later_evidence_contract_preserves_original_production_review_units(self):
        self.request()
        self.register(1,second_object=True)
        with tasks.transaction(self.root) as c:
            scope.set_contract(c,self.root,'request','request',{'purpose':'Check new supporting evidence',
                'endpoint':'evidence'},self.evidence,self.lead)
            # An in-flight author may still have the two-argument scope API in memory.
            current_contract = scope.effective_contract
            with patch.object(scope,'effective_contract',lambda conn,req: current_contract(conn,req)):
                booked=list(rounds.budget_records(c,'task'))
                self.assertTrue(rounds.evidence_assignment(c,tasks._decode(tasks._row(c,'work_requests','request'))))
        self.assertEqual(set(booked[0]['objects']),{'process/'+review_fixtures.PROCESS_ID,'flow/'+review_fixtures.FLOW_ID})

    def test_evidence_delivery_with_suppliers_has_one_budget_and_one_held_item(self):
        self.request(delivery_contract={'purpose':'Verify supplier measurements','endpoint':'evidence'})
        for number in range(1,4):
            submitted = self.register(number,second_object=True)
            self.reviewer_return(submitted,'opinion-'+str(number),'The supplier basis needs verification.')
        for _ in range(2):
            with self.assertRaises(tasks.WorkConflict) as held:
                self.register(4,second_object=True)
            self.assertEqual(list(held.exception.review_units),['@assignment'])
        with closing(tasks._connect(self.root,True)) as c:
            self.assertEqual(len(rounds._events(c,'task',rounds.HELD)),1)
        grant = self.cli('work-decision-record','--review',held.exception.review_request,
                         '--add','1','--reason','Verify the revised calculation.')
        self.assertEqual(json.loads(grant.stdout)['object'],'@assignment')
        self.assertTrue(self.register(4,second_object=True)['independent'])

    def test_reserve_requires_core_endpoint_or_named_external_blocker(self):
        setup={'items':[{'scope_id':sid,'kind':'deliverable','label':sid,'source_refs':[self.brief],
                         'target_endpoint':'evidence'} for sid in ('a','b')],
                 'verified_scope_ids':['a','b'],'source_ref':self.evidence}
        with patch.dict('os.environ',CODEX_THREAD_ID='lead'):
            scope.apply_scope(self.root,'task',setup,self.lead)
            with tasks.transaction(self.root) as c:
                scope.set_contract(c,self.root,'task','task',{'purpose':'Deliver both declared source uses.','endpoint':'evidence',
                    'reserve':{'scope_ids':['b'],'core_scope_ids':['a'],'max_requests':1}},self.evidence,self.lead)
        self.request('core',scope=['a'])
        req=self.request(scope=['b'])
        def gate():
            with patch.dict('os.environ',CODEX_THREAD_ID='lead'):
                return tasks.admission(self.root,'task',self.lead,request_id=req['id'],side_effect=True)
        with self.assertRaisesRegex(tasks.WorkConflict,'Core commitments'):
            gate()
        from task_ledger.sessions import reference
        missing=self.root/'external-measurement.md'
        report=self.root/'core.md';report.write_text('The external measurement is still outstanding.')
        self.call(self.worker,'return',{'id':'core-report','request_id':'core','result_ref':reference(self.root,report),
             'summary':'Original external dependency','artifact_refs':[],'coverage':[]})
        item=next(i for i in self.current()['actionable'] if i['return_id']=='core-report')
        deferred=self.cli('work-wait','--task','task','--item',item['item_id'],'--for-file',str(missing),'--external')
        self.assertEqual(deferred.returncode,0,deferred.stderr)
        self.assertEqual(gate()['state'],'active')
        missing.write_text('Original data are now available.')
        with self.assertRaisesRegex(tasks.WorkConflict,'Core commitments'):
            gate()

    def approved(self, name, body, *, use=False, related=(), authorize=True, action='submit',
                 prior=None, select=False, native_scope=False, include_related=True, grant_by=None, operator=None):
        request=self.request(ident='author-'+name,scope=['a'])
        original=self.save('candidate-for-'+name,body)
        target=evidence.body_identity(body)
        refs = [{'id':name,'version':target[2],**original}]
        if prior is not None:
            refs.append({'id':name+'-prior','version':target[2],**self.save(name+'-prior', prior)})
        if select:
            refs.extend(evidence.selected_files(self.root, [original['path']], home=self.root))
        returned=self.call(self.worker,'return',{'id':'return-'+name,'request_id':request['id'],
             'result_ref':self.evidence,'artifact_refs':refs,'summary':'Exact original candidate'})
        snap=tasks.read_task(self.root,'task')['task']
        adoption_note=self.root/f'adopt-{name}.md'
        adoption_note.write_text('Adopt the exact candidate as an independent reference for comparing dry inputs.\n')
        from task_ledger.sessions import reference
        adopted=self.call(self.lead,'dispose',{'id':'adoption-'+name,'return_id':returned['id'],'disposition':'adopt',
            'expected_task_revision':snap['revision'],'plan_revision':snap['plan_revision'],'scope':['a'],
            'evidence_ref':reference(self.root,adoption_note),'summary':'Adopt accuracy and use of the whole candidate'})
        native = self.save('native-request-'+name,{'requestId':name,'expectedActor':'account','expectedEnvironment':'https://isolated.invalid',
                          'targets':[dict(zip(('type','id','version'),target))],'includeRelated':include_related})
        selected={'task':'task','object':'/'.join(target),'action':action,'account':'account','project':'project'}
        issuer = grant_by or self.lead
        body={'id':'approve-'+name,'scope':selected,'subject':batch.SUBMISSION,'statement':'allow',
              'source_ref':{**self.evidence,'locator':'file','decided_by':issuer['id']},'details':{
                   'operator':operator or self.lead,'authorized_related':list(related),
                   **({'related_policy':batch.NATIVE_SCOPE,'adoption_id':adopted['id'],'request_ref':native}
                      if native_scope else {})}}
        if authorize:
            with patch.dict('os.environ',CODEX_THREAD_ID=issuer['id']):
                decisions.add(self.root,body)
        return {'adoption':adopted['id'],'request':native['path'],**({'use':'L1'} if use else {})}

    def batch_call(self, driver, ids, *, execute=False, actor='lead'):
        path=self.save('batch',{'roots':ids})['path']
        argv=['--root',str(self.root),'work-submit-batch','--task','task','--input',path]
        if execute:
            argv.append('--execute')
        with patch.dict('os.environ',CODEX_THREAD_ID=actor),patch.object(batch,'NativeReview',return_value=driver),patch('builtins.print') as output:
            harness.main(argv)
        return json.loads(output.call_args.args[0])['roots']

    def test_formal_submit_ceiling_for_new_and_legacy_config_and_named_central_executor(self):
        body = review_fixtures.process()
        root = self.approved('new-ordinary-lead', body)
        driver = LocalReviewReceiver(self, [body])
        self.submission_config.unlink()
        for config in (None, '{}', '{"disable_lead_review_submit": true}'):
            if config is not None:
                self.submission_config.write_text(config)
            self.assertEqual(self.batch_call(driver, [root])[0]['state'], 'ready')
            self.assertEqual(self.batch_call(driver, [root], execute=True)[0]['state'],
                             'submission_handoff_required')
        self.assertEqual(driver.sent, [])
        revised = review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf89')
        resubmit = self.approved('ordinary-resubmit', revised, action='resubmit')
        self.assertEqual(self.batch_call(driver, [resubmit], execute=True)[0]['state'],
                         'submission_handoff_required')
        central_body = review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf90')
        central = self.approved('central-delegation', central_body, grant_by=self.main, operator=self.worker)
        driver = LocalReviewReceiver(self, [central_body])
        result, = self.batch_call(driver, [central], execute=True, actor=self.worker['id'])
        self.assertEqual(result['state'], 'accepted')
        returned, = self.batch_call(driver, [central], execute=True, actor=self.worker['id'])
        self.assertEqual(returned['state'], 'accepted')
        self.assertEqual(driver.sent, ['central-delegation'])

    def test_batch_preserves_partial_success_and_recovers_one_lost_reply(self):
        bodies = [review_fixtures.process(identifier=ident) for ident in
                  ('f78c724a-cb91-47a2-9d70-bd673a3edf81','f78c724a-cb91-47a2-9d70-bd673a3edf82')]
        flow = review_fixtures.flow('00.00.009')
        approvals=[self.approved('lost',bodies[0]),self.approved('unused',flow),self.approved('good',bodies[1])]
        driver=LocalReviewReceiver(self,[*bodies,flow],missing='lost')
        preview=self.batch_call(driver,approvals)
        self.assertEqual([r['state'] for r in preview],['ready','usage_missing','ready'])
        self.assertEqual(driver.sent,[])
        results=self.batch_call(driver,approvals,execute=True)
        self.assertEqual([r['state'] for r in results],['unknown','usage_missing','accepted'])
        self.assertEqual(driver.sent,['lost','good'])
        self.submission_config.write_text('{}')
        results=self.batch_call(driver,[approvals[0], approvals[2]],execute=True)
        self.assertEqual([r['state'] for r in results],['accepted','accepted'])
        self.assertEqual(driver.sent,['lost','good'])

    def test_single_and_batch_use_exact_adoption_and_known_consumers(self):
        flow=review_fixtures.flow()
        process=review_fixtures.process()
        standalone=review_fixtures.flow('00.00.009')
        root=self.approved('flow-linked',flow)
        self.approved('process-consumer',process)
        independent=self.approved('flow-own-use',standalone,use=True)
        driver=LocalReviewReceiver(self,[flow,process,standalone])
        direct=['--root',str(self.root),'work-submit-batch','--task','task',
                '--adoption',root['adoption'],'--request',root['request']]
        with patch.dict('os.environ',CODEX_THREAD_ID='lead'),patch.object(batch,'NativeReview',return_value=driver),patch('builtins.print') as output:
            harness.main(direct)
        result=json.loads(output.call_args.args[0])['roots'][0]
        self.assertEqual(result,self.batch_call(driver,[root])[0])
        self.assertEqual(result['state'],'ready')
        self.assertEqual({tuple(hit['consumer']) for hit in result['usage']['known_consumers']},{evidence.body_identity(process)})
        own=self.batch_call(driver,[independent])[0]
        self.assertEqual(own['state'],'ready')
        self.assertEqual(own['usage']['independent_use']['adoption_id'],independent['adoption'])
        driver.related_unknown=True
        held=self.batch_call(driver,[root],execute=True)[0]
        self.assertEqual(held['state'],'related_scope_unverified')
        self.assertIn('complete related scope',held['reason'])
        self.assertEqual(driver.sent,[])

    def test_stage_preview_uses_chosen_revision_among_same_version_bodies(self):
        current = review_fixtures.process(amount='2')
        prior = review_fixtures.process(amount='1')
        driver = LocalReviewReceiver(self, [current])
        selected = self.approved('selected', current, prior=prior, select=True, authorize=False)
        ambiguous = self.approved('ambiguous', current, prior=prior, authorize=False)
        self.assertEqual(self.batch_call(driver, [selected])[0]['state'], 'authorization_missing')
        with closing(tasks._connect(self.root, True)) as c:
            task = tasks._row(c, 'work_tasks', 'task')
            with self.assertRaisesRegex(ValueError, 'unambiguous'):
                batch._selection(c, self.root, task, self.lead, ambiguous, driver)
        self.assertEqual(driver.sent, [])

    def test_scientific_adoption_does_not_authorize_native_submission(self):
        body=review_fixtures.process()
        root=self.approved('no-grant',body,authorize=False)
        driver=LocalReviewReceiver(self,[body])
        result=self.batch_call(driver,[root],execute=True)[0]
        self.assertEqual(result['state'],'authorization_missing')
        self.assertEqual(driver.sent,[])

    def test_ungranted_preview_reports_exact_remote_body_drift(self):
        body = review_fixtures.process()
        adopted = self.approved('ungranted-preview',body,authorize=False)
        driver = LocalReviewReceiver(self,[review_fixtures.process(amount='0.999')])
        result = self.batch_call(driver,[adopted])[0]
        self.assertEqual(result['state'],'authorization_missing')
        self.assertTrue(result['native_preview_bound'])
        self.assertFalse(result['preimage_matches_adoption'])
        self.assertTrue(any(path.endswith('/meanAmount') for path in result['preimage_changed_fields']))
        self.assertEqual(driver.sent,[])

    def test_resubmit_uses_its_exact_grant_and_the_cli_submitted_outcome(self):
        body=review_fixtures.process()
        selected=self.approved('retry-review',body,action='resubmit')
        driver=LocalReviewReceiver(self,[body])
        result=self.batch_call(driver,[selected],execute=True)[0]
        self.assertEqual(result['state'],'accepted')
        self.assertEqual(result['action'],'resubmit')
        self.assertEqual(driver.sent,['retry-review'])

    def test_unexpected_related_effect_stays_unverified_on_repeated_recovery(self):
        process=review_fixtures.process()
        flow=review_fixtures.flow()
        related=evidence.body_identity(flow)
        selected=self.approved('cascade',process,related=['/'.join(related)])
        driver=LocalReviewReceiver(self,[process,flow])
        driver.related=[related]
        selected_without_grant=self.approved('no-cascade',review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf82'))
        held=self.batch_call(driver,[selected_without_grant],execute=True)[0]
        self.assertEqual(held['state'],'related_scope_unverified')
        self.assertIn('outside',held['reason'])
        self.assertEqual(driver.sent,[])
        driver.related=[]  # A stale preview failed to report the change applied by the receiver.
        driver.unexpected=[related]
        for _ in range(2):
            result=self.batch_call(driver,[selected],execute=True)[0]
            self.assertEqual(result['state'],'accepted_effect_unverified')
            self.assertEqual(result['unexpected_related'],['/'.join(related)])
        self.assertEqual(driver.sent,['cascade'])

    def test_atomic_scope_change_refuses_zero_effects_and_missing_binding_stays_local(self):
        process,flow=review_fixtures.process(),review_fixtures.flow()
        related=evidence.body_identity(flow)
        selected=self.approved('atomic-cascade',process,related=['/'.join(related)])
        driver=LocalReviewReceiver(self,[process,flow])
        driver.binds_related_scope_at_commit=False
        held=self.batch_call(driver,[selected],execute=True)[0]
        self.assertEqual(held['state'],'related_scope_unverified')
        self.assertIn('at commit',held['reason'])
        self.assertEqual(driver.sent,[])
        driver.binds_related_scope_at_commit=True
        driver.enforce_preview=True
        driver.before_start=lambda: driver.related.append(related)
        rejected=self.batch_call(driver,[selected],execute=True)[0]
        self.assertEqual(rejected['state'],'rejected')
        self.assertEqual(driver.reviewed,{})
        self.assertEqual(driver.sent,['atomic-cascade'])
        repeated=self.batch_call(driver,[selected],execute=True)[0]
        self.assertEqual(repeated['state'],'rejected')
        self.assertEqual(driver.sent,['atomic-cascade'])

    def test_native_submit_carries_the_exact_approved_scope_and_refuses_drift_atomically(self):
        process = review_fixtures.process()
        other = review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf82')
        flow = review_fixtures.flow()
        target, linked = evidence.body_identity(process), evidence.body_identity(flow)
        granted = self.approved('bound',process,related=['/'.join(linked)])
        drift = self.approved('scope-drift',other)
        driver = ScopeBindingReceiver(self,[process,other,flow])
        driver.related = [linked]
        ready, = self.batch_call(driver,[granted])
        self.assertEqual(ready['state'],'ready')
        self.assertEqual(set(ready['verified_scope']['objects']),{'/'.join(target),'/'.join(linked)})
        self.assertFalse(driver.sent)
        accepted, = self.batch_call(driver,[granted],execute=True)
        self.assertEqual(accepted['state'],'accepted')
        self.assertEqual(set(driver.reviewed),{target,linked})
        sent = json.loads(Path(accepted['bound_request_ref']['path']).read_bytes())
        self.assertEqual(sent['expectedScopeDigest'], ready['verified_scope']['digest'])
        self.assertEqual({entry['id'] for entry in sent['expectedScopeTargets']},{target[1],linked[1]})
        driver.related = []
        driver.before_start = lambda: driver.related.append(linked)
        original_states = dict(driver.reviewed)
        rejected, = self.batch_call(driver,[drift],execute=True)
        self.assertEqual(rejected['state'],'rejected')
        self.assertEqual(rejected['reason'],'REVIEW_SCOPE_DRIFT')
        self.assertEqual(driver.reviewed,original_states)
        repeated, = self.batch_call(driver,[drift],execute=True)
        self.assertEqual(repeated['state'],'rejected')
        self.assertEqual(driver.sent,['bound','scope-drift'])

    def test_explicit_native_scope_uses_bound_preview_and_preserves_root_only(self):
        first = review_fixtures.process()
        second = review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf82')
        native = self.approved('native',first,native_scope=True)
        exact = self.approved('root-only',second,include_related=False)
        driver = LocalReviewReceiver(self,[first,second,review_fixtures.flow()])
        driver.binds_related_scope_at_commit = False
        driver.related_unknown = True
        preview = self.batch_call(driver,[native,exact])
        self.assertEqual([root['state'] for root in preview],['ready','related_scope_unverified'])
        self.assertEqual(driver.sent,[])
        self.assertEqual(self.batch_call(driver,[native,exact],execute=True)[0]['state'],'accepted')
        self.assertEqual(driver.sent,['native'])

    def test_native_surprise_records_actual_effect_and_holds_later_roots(self):
        first = review_fixtures.process()
        second = review_fixtures.process(identifier='f78c724a-cb91-47a2-9d70-bd673a3edf82')
        flow = review_fixtures.flow('00.00.002')
        native = self.approved('native-surprise',first,native_scope=True)
        later = self.approved('later',second,native_scope=True)
        driver = LocalReviewReceiver(self,[first,second,flow,review_fixtures.flow()])
        driver.binds_related_scope_at_commit = False
        driver.related_unknown = True
        driver.unexpected = [evidence.body_identity(flow)]
        surprise, held = self.batch_call(driver,[native,later],execute=True)
        key = '/'.join(evidence.body_identity(flow))
        self.assertEqual(surprise['state'],'accepted_effect_unverified')
        self.assertEqual(surprise['effect_readbacks'][key]['state'],20)
        self.assertTrue(surprise['review_readback_verified'])
        self.assertEqual(held['state'],'original_effect_unknown')
        self.assertEqual(driver.sent,['native-surprise'])

    def test_batch_stops_immediately_before_native_initiation(self):
        body=review_fixtures.process()
        ident=self.approved('stop',body)
        driver=LocalReviewReceiver(self,[body])
        revision=tasks.read_task(self.root,'task')['task']['revision']
        driver.before_start=lambda: self.call(self.main,'pause',{'id':'pause','task_id':'task','expected_task_revision':revision,
            'evidence_ref':self.evidence,'summary':'Original stop before the root sends.'})
        outputs=self.batch_call(driver,[ident],execute=True)
        self.assertEqual(outputs[0]['state'],'stopped_before_send')
        self.assertEqual(driver.sent,[])

    def test_wait_does_not_reproject_when_idle_and_wakes_on_dependency_file_change(self):
        from datetime import datetime, timedelta, timezone
        import threading
        import time

        from task_ledger.sessions import reference

        self.request('idle-wait', scope=['a'])
        missing = self.root / 'external-dep.md'
        report = self.root / 'idle-report.md'
        report.write_text('Waiting on external file.', encoding='utf-8')
        self.call(self.worker, 'return', {'id': 'idle-ret', 'request_id': 'idle-wait',
                  'result_ref': reference(self.root, report), 'summary': 'Pending dep',
                  'artifact_refs': [], 'coverage': []})
        item = next(i for i in self.current()['actionable'] if i['return_id'] == 'idle-ret')
        future = (datetime.now(timezone.utc) + timedelta(seconds=300)).isoformat()
        deferred = self.cli('work-wait', '--task', 'task', '--item', item['item_id'],
                            '--for-file', str(missing), '--until', future, '--external')
        self.assertEqual(deferred.returncode, 0, deferred.stderr)
        with patch.dict(os.environ, CODEX_THREAD_ID='lead'), patch('harness_wave.project', wraps=wave.project) as spy:
            res = wave.wait(self.root, ('task',), None, 2)
            self.assertEqual(res['status'], 'timeout')
            self.assertEqual(spy.call_count, 1)

        def write_dep():
            time.sleep(0.35)
            missing.write_text('External dependency arrived.', encoding='utf-8')

        t = threading.Thread(target=write_dep, daemon=True)
        t.start()
        started = time.monotonic()
        with patch.dict(os.environ, CODEX_THREAD_ID='lead'):
            woken = wave.wait(self.root, ('task',), None, 5)
        elapsed = time.monotonic() - started
        self.assertEqual(woken['status'], 'actionable')
        self.assertLess(elapsed, 2.5)
        self.assertEqual(woken['new'][0]['return_id'], 'idle-ret')

    def test_wait_wakes_promptly_when_recheck_timer_expires(self):
        from datetime import datetime, timedelta, timezone
        import time

        from task_ledger.sessions import reference

        self.request('timer-wait', scope=['a'])
        report = self.root / 'timer-report.md'
        report.write_text('Recheck shortly.', encoding='utf-8')
        self.call(self.worker, 'return', {'id': 'timer-ret', 'request_id': 'timer-wait',
                  'result_ref': reference(self.root, report), 'summary': 'Timer wait',
                  'artifact_refs': [], 'coverage': []})
        item = next(i for i in self.current()['actionable'] if i['return_id'] == 'timer-ret')
        soon = (datetime.now(timezone.utc) + timedelta(milliseconds=450)).isoformat()
        deferred = self.cli('work-wait', '--task', 'task', '--item', item['item_id'], '--until', soon)
        self.assertEqual(deferred.returncode, 0, deferred.stderr)
        started = time.monotonic()
        with patch.dict(os.environ, CODEX_THREAD_ID='lead'):
            woken = wave.wait(self.root, ('task',), None, 5)
        elapsed = time.monotonic() - started
        self.assertEqual(woken['status'], 'actionable')
        self.assertLess(elapsed, 2.5)
        self.assertEqual(woken['new'][0]['return_id'], 'timer-ret')


class LocalReviewReceiver:
    binds_related_scope_at_commit = True

    def __init__(self,test,bodies,*,missing=None):
        self.bodies={evidence.body_identity(b):b for b in bodies}
        self.sent=[]
        self.responses={}
        self.reviewed={}
        self.test=test
        self.missing=missing
        self.related_unknown=False
        self.related=[]
        self.unexpected=[]
        self.enforce_preview=False
        self.previews={}
        self.before_start=lambda:None

    def matches(self, selection):
        return (selection['account'],selection['project'])==('account','project')

    def pending_dataset_writes(self, objects, native):
        return []

    def frozen_input(self, ref):
        return ref['path']

    def env(self, **kwargs):
        return {'schemaVersion':1,'context':{'environment':'https://isolated.invalid','actor':{'id':'account'},
                'observation':{'source':'remote','time':'2026-11-22T20:00:00Z'}},**kwargs}

    def preview(self, action, path):
        value=json.loads(Path(path).read_bytes())
        target,=value['targets']
        self.previews[value['requestId']]=set(self.related)
        output=self.env(status='completed',outcome='preview_completed',operation='review '+action,
                        data={'request':{'target':target},'related':[dict(zip(('type','id','version'),key)) for key in self.related]},
                        completeness={'dryRun':True,'relatedScopeComplete':not self.related_unknown,
                                      'notChecked':['server_related_scope'] if self.related_unknown else []})
        output['context']['requestId']=value['requestId']
        return output,self.test.save('preview-'+value['requestId']+str(self.related_unknown),output)

    def get_body(self, target):
        status=20 if target in self.reviewed else 0
        row=dict(zip(('type','id','version'),target)) | {'stateCode':status,'owner':'account','modifiedAt':'2026-11-22T20:00:00Z'}
        doc=self.env(status='completed',outcome='dataset_read',operation='dataset '+target[0]+' get',
                     data={'content':self.bodies[target],'subject':row},completeness={'returned':1,'truncated':False,'hasMore':False})
        doc['context']['actor'] = {'status':'not_independently_verified'}
        return doc,self.test.save('read-'+target[1]+'-'+target[2]+'-'+str(status),doc)

    def submit(self, action, path, boundary, guard):
        value=json.loads(Path(path).read_bytes())
        name=value['requestId']
        raw,=value['targets']
        target=evidence._subject(raw)
        self.before_start()
        with boundary():
            self.sent.append(name)
            if self.enforce_preview and set(self.related)!=self.previews[name]:
                result=self.env(status='failed',outcome='service_rejected',operation='review '+action,
                                data={'request':{'target':raw},'receipt':{'ok':False,'code':'REVIEW_STATE_CONFLICT'}})
                result['context']['requestId']=name
                self.responses[name]=result
                return result,self.test.save('review-rejection-'+name,result)
            review_id='review-'+name
            affected=[]
            for member in (target,*self.related,*self.unexpected):
                self.reviewed[member]=review_id
                table=next(key for key,kind in batch.TABLES.items() if kind==member[0])
                affected.append({'id':member[1],'version':member[2],'table':table,'previous_state_code':0,'state_code':20})
            result=self.env(status='accepted',outcome='review_submitted',operation='review '+action,
                            data={'reviewId':review_id,'request':{'target':raw},'receipt':{'data':{
                                'affectedDatasets':affected}}})
            result['context']['requestId']=name
            self.responses[name]=result
            ref=self.test.save('review-native-'+name,result)
        if name==self.missing:
            raise OSError('The isolated first reply was dropped after acceptance.')
        return result,ref

    def recover(self,native,target,action):
        value=self.responses.get(native['requestId'])
        return (value,self.test.save('review-native-'+native['requestId'],value)) if value else None

    def get_review(self,review_id):
        target=next(key for key,value in self.reviewed.items() if value==review_id)
        doc=self.env(status='completed',outcome='review_records_read',operation='review get',
                     data={'review':{'id':review_id,'data_id':target[1],'data_version':target[2]}})
        return doc,self.test.save('read-'+review_id,doc)


class ScopeBindingReceiver(LocalReviewReceiver):
    """Isolated receiver for the public CLI's server-bound scope contract."""
    binds_related_scope_at_commit = False

    def _scope(self, root):
        import hashlib
        rows=[]
        for member in (root,*self.related):
            table=next(key for key,kind in batch.TABLES.items() if kind==member[0])
            rows.append({'table':table,'id':member[1],'version':member[2],'is_root':member==root,
                         'previous_state_code':0,'proposed_state_code':20,'owner_match':True})
        return {'submissionMode':'root','targets':rows,
                'scopeDigest':hashlib.sha256(tasks._json(rows).encode()).hexdigest()}

    def preview(self, action, path):
        value=json.loads(Path(path).read_bytes())
        target=evidence._subject(value['targets'][0])
        doc, _ = super().preview(action,path)
        doc['data'].pop('related')
        doc['data']['scope']=self._scope(target)
        doc['completeness'].pop('relatedScopeComplete')
        return doc,self.test.save('scope-preview-'+value['requestId'],doc)

    def submit(self, action, path, boundary, guard):
        value=json.loads(Path(path).read_bytes())
        name=value['requestId']
        raw,=value['targets']
        original=evidence._subject(raw)
        self.before_start()
        scope=self._scope(original)
        actual={(r['table'],r['id'],r['version'],r['proposed_state_code']) for r in scope['targets']}
        expected={(r['table'],r['id'],r['version'],r['proposedStateCode']) for r in value['expectedScopeTargets']}
        if scope['scopeDigest']!=value['expectedScopeDigest'] or actual!=expected:
            with boundary():
                self.sent.append(name)
                result=self.env(status='failed',outcome='service_rejected',operation='review '+action,
                    data={'request':{'target':raw},'receipt':{'ok':False,'code':'REVIEW_SCOPE_DRIFT'}})
                result['context']['requestId']=name
                return result,self.test.save('scope-drift-'+name,result)
        return super().submit(action,path,boundary,guard)
