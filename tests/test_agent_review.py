"""Durable review observation and bounded waits, independent of author lifetime."""
from types import SimpleNamespace
import contextlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import ANY, Mock, patch
from scientific_review.author_tools import ReviewService
from agent_runtime import StopRequested

class ReviewWaitingTests(unittest.TestCase):
    def setUp(self):
        self.service = ReviewService(SimpleNamespace(root='/fixture'), {'id':'author','task_id':'task'}, {},
                                     'author-run', '/fixture', lambda:None)
        self.service.cancelled = Mock(wraps=threading.Event())
        self.service.availability=Mock(return_value=[])
        self.service.record_delivery=Mock()
        request = patch('harness_tasks.read_request', return_value={
            'id':'review','task_id':'task','parent_request_id':'author','independent':True})
        request.start(); self.addCleanup(request.stop)
        # Unit fixtures have no ledger; queue withdrawal itself is covered
        # against an actual ledger by test_review_revision.
        for name, value in [('harness_tasks._connect', Mock()), ('scientific_review.queue._links', None),
                            ('scientific_review.queue.withheld', None), ('run_worker._direct_return_id', None)]:
            lookup = patch(name, return_value=value)
            lookup.start(); self.addCleanup(lookup.stop)
        reader = patch('run_worker._program_read')
        self.reader = reader.start(); self.addCleanup(reader.stop)
        read_run = patch('harness_tasks.read_run')
        self.read_run = read_run.start(); self.addCleanup(read_run.stop)
    def test_default_is_immediate_and_reconciles_original_native(self):
        config_path = '/fixture/.control/installed-profiles/exact-reviewer.json'
        run = {'id':'run','outcome':'running','updated_at':'original-receipt-time',
               'config_ref':{'path':config_path}}
        self.read_run.return_value=run
        activity={'at':'newer-tool-start','source':'original_tool_spawn'}
        with patch('run_worker._selected_run',return_value=run), patch('execution_lease.tool_activity',return_value=activity):
            value=self.service.result({'review_id':'review'})
        self.assertEqual(value['state'],'running')
        self.assertEqual(value['run_updated_at'],'original-receipt-time')
        self.assertEqual(value['last_tool_activity'],activity)
        self.read_run.assert_called_once_with('/fixture','run')
        self.reader.assert_called_once_with('/fixture', self.service.worker,
                                            ANY, run, config_path=config_path)
        self.service.cancelled.wait.assert_not_called()
    def test_explicit_wait_collects_reconciled_result(self):
        running={'id':'run','outcome':'running'};done={'id':'run','outcome':'succeeded'}
        opinion={'return_id':'original-return','opinion':{'text':'Fix denominator','submission':{'artifact_refs':[]}}}
        self.read_run.side_effect=[running,done]
        with patch('run_worker._selected_run',side_effect=[running,done]),patch('run_worker._program_opinion',return_value=opinion):
            value=self.service.result({'review_id':'review','wait_seconds':10})
        self.assertEqual(value['return_id'],'original-return')
        self.service.record_delivery.assert_called_once_with('review',opinion)
        self.assertEqual(self.service.cancelled.wait.call_count,1)

    def test_unindexed_original_final_remains_readable_without_false_delivery_record(self):
        done={'id':'run','outcome':'succeeded'}
        self.read_run.return_value=done
        opinion={'return_id':None,'opinion':{'text':'Complete original opinion before indexing.',
            'submission':{'artifact_refs':[]}}}
        with patch('run_worker._selected_run',return_value=done),patch('run_worker._program_opinion',return_value=opinion):
            value=self.service.result({'review_id':'review'})
        self.assertEqual(value['state'],'received')
        self.assertEqual(value['opinion']['text'],opinion['opinion']['text'])
        self.assertEqual(value['delivery_recording']['status'],'index_pending')
        self.service.record_delivery.assert_not_called()

    def test_complete_opinion_is_delivered_only_after_model_seat_reacquisition(self):
        from concurrent.futures import ThreadPoolExecutor
        reacquiring=threading.Event();admitted=threading.Event();order=[]
        @contextlib.contextmanager
        def review_wait(guard,review_id):
            order.append('released');yield
            reacquiring.set()
            if not admitted.wait(5):raise TimeoutError('Isolated test did not admit original author')
            order.append('reacquired')
        self.service.config['_dsh_capacity']=SimpleNamespace(review_wait=review_wait)
        running={'id':'run','outcome':'running'};done={'id':'run','outcome':'succeeded'}
        opinion={'return_id':'original-return','opinion':{'text':'Fix denominator','submission':{'artifact_refs':[]}}}
        self.service.record_delivery.side_effect=lambda *args:order.append('full_delivery')
        self.read_run.side_effect=[running,done]
        with patch('run_worker._selected_run',side_effect=[running,done]),patch('run_worker._program_opinion',return_value=opinion),ThreadPoolExecutor(max_workers=1) as pool:
            result=pool.submit(self.service.result,{'review_id':'review','wait_seconds':10})
            try:
                self.assertTrue(reacquiring.wait(3))
                self.assertFalse(result.done());self.service.record_delivery.assert_not_called()
            finally:admitted.set()
            self.assertEqual(result.result(timeout=3)['state'],'received')
        self.assertEqual(order,['released','reacquired','full_delivery'])
    def test_author_stop_and_wait_cancel_preserve_review(self):
        value=self.service.result({'review_id':'review'},cancelled=lambda:True)
        self.assertEqual(value['state'],'wait_cancelled')
        self.assertFalse(self.service.cancelled.is_set())
        self.service.guard=Mock(side_effect=StopRequested('Explicit stop','author-run'))
        with self.assertRaises(StopRequested):self.service.result({'review_id':'review'})
    def test_wait_bounds_and_failure_are_not_completion(self):
        for invalid in (-1,601,float('inf'),float('nan'),True,'60'):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.service.result({'review_id':'review','wait_seconds':invalid})
        receipt = {'path':'original-failure'}
        failed = {'id':'run','outcome':'failed','latest_receipt':receipt, 'target_host':'deepseek_harness'}
        self.read_run.return_value=failed
        self.reader.return_value={'receipt':receipt,'result':{'result':'Partial stream text.', 'native_error':{
            'code':'PI_AI_ERROR', 'message':'Error reading response: malformed server-sent event JSON.'}}}
        with patch('run_worker._selected_run',return_value=failed):
            result=self.service.result({'review_id':'review','wait_seconds':600})
        self.assertEqual(result['state'],'failed')
        self.assertIsNone(result['last_tool_activity'])
        self.assertEqual(result['transport_diagnostic']['kind'],'sse_json_decode')
        self.assertEqual(result['transport_diagnostic']['phase'],'unobserved')
        self.assertNotIn('opinion',result)
        self.assertFalse(result['replay_allowed'])
        with patch('run_worker._selected_run',return_value=None):
            self.assertEqual(self.service.result({'review_id':'review'})['state'],'not_started_or_launch_unresolved')
    def test_wait_reports_exited_launcher_but_preserves_live_and_unobserved_launches(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / 'reviews' / 'review'
            home.mkdir(parents=True)
            launch = home / 'launch.json'
            request = {'id':'review', 'parent_request_id':'author','task_id':'task','independent': True,
                       'input_ref':{'path':str(home / 'packet.json')}}
            launch.write_text(json.dumps({'review_request':'review','parent_request':'author',
                                         'phase':'spawned','child':{'pid':123}}))
            with (patch('harness_tasks.read_request', return_value=request),
                  patch('run_worker._selected_run',return_value=None),
                  patch('execution_lease.matches') as matches):
                for observation in (True, None):
                    matches.return_value = observation
                    self.assertEqual(self.service.result({'review_id':'review'})['state'],
                                     'not_started_or_launch_unresolved')
                matches.return_value = False
                result = self.service.result({'review_id':'review','wait_seconds':600})
                self.assertEqual(result['state'],'launcher_exited_before_run')
                self.assertEqual(result['launch_path'],str(launch))
                self.assertFalse(result['replay_allowed'])
                self.service.cancelled.wait.assert_not_called()

    def test_close_never_joins_children(self):
        child=Mock();self.service.jobs={'review':{'thread':child}}
        self.service.close();self.service.wait()
        child.join.assert_not_called()

    def test_projection_failure_preserves_collected_opinion_and_author_final(self):
        import sqlite3
        self.service.submissions={'original-review':{'artifact_refs':[]}}
        self.service.collected={'original-review':{'return_id':'original-return'}}
        self.service.availability=Mock(side_effect=sqlite3.OperationalError('locked'))
        value=self.service.finish()
        self.assertEqual(value['collected_review_return_ids'],['original-return'])
        self.assertEqual(value['requested_review_ids'],['original-review'])
        self.assertEqual(value['review_availability_issue']['status'],'unavailable')

    def test_queue_observation_reaches_author_without_claiming_native_start(self):
        run={'id':'run','outcome':'intent'}
        self.read_run.return_value=run
        self.reader.return_value={'run_id':'run','outcome':'intent','execution_state':'queued',
            'capacity':{'waiting_reason':'workspace_total_capacity'},'replay_allowed':False}
        with patch('run_worker._selected_run',return_value=run):
            value=self.service.result({'review_id':'review'})
        self.assertEqual(value['state'],'queued')
        self.assertEqual(value['capacity']['waiting_reason'],'workspace_total_capacity')
        self.assertIsNone(value['last_tool_activity'])
        self.assertFalse(value['replay_allowed'])

    def test_tool_activity_is_bound_to_the_original_execution_and_turn(self):
        from execution_lease import metadata_path, tool_activity
        with tempfile.TemporaryDirectory() as binding:
            native={'host':'deepseek_harness','kind':'session','id':'session','turn_id':'1'}
            run={'id':'run','request_id':'review','native_identity':native}
            path=metadata_path(binding,'run')
            path.parent.mkdir(parents=True)
            tools={'legacy':{'phase':'spawned','process':{'start':'Fri Nov 20 16:19:53 2026'}},
                   'intent':{'phase':'launch_intent','started_at':'2026-11-21T05:00:00+00:00'}}
            record={'run_id':'run','request_id':'review','native_identity':native,'tools':tools}
            path.write_text(json.dumps(record))
            with patch('harness_package.launch_spec',return_value={'evidence_home':binding}):
                self.assertEqual(tool_activity(binding,run),{'at':'Fri Nov 20 16:19:53 2026',
                    'source':'original_tool_os_start','clock':'original_host_local_time'})
                tools['utc']={'phase':'spawned','started_at':'2026-11-21T00:44:05+00:00'}
                path.write_text(json.dumps(record))
                self.assertEqual(tool_activity(binding,run),{'at':'2026-11-21T00:44:05+00:00',
                    'source':'original_tool_spawn'})
                self.assertIsNone(tool_activity(binding,{**run,'native_identity':{**native,'turn_id':'2'}}))
                self.assertIsNone(tool_activity(binding,{**run,'request_id':'other-review'}))
                path.unlink()
                self.assertIsNone(tool_activity(binding,run))


class LiveReviewScopeTests(unittest.TestCase):
    from test_agent_runtime import RuntimeTests as Fixture
    setUp=Fixture.setUp
    ref=Fixture.ref
    create_request=Fixture.create_request
    execute=Fixture.execute
    prepare_review=Fixture.prepare_review

    def test_native_success_before_return_index_uses_retained_read_to_repair_same_opinion(self):
        import agent_runtime
        from test_agent_runtime import CompletedAdapter
        import harness_tasks as tasks
        import run_worker
        author,packet=self.prepare_review()
        worker=agent_runtime.Runtime(self.root,adapter_factory=lambda root,config:CompletedAdapter(root,config,
            author=agent_runtime.identity('codex','thread','isolated-reviewer',root,'review-turn')))
        original=worker._return;received=[]
        def during_publication(run_id,receipt,result):
            run=tasks.read_run(self.root,run_id)
            self.assertEqual(run['outcome'],'succeeded');self.assertEqual(run['return_ids'],[])
            reader=agent_runtime.Runtime(self.root,adapter_factory=lambda *_:self.fail('Retained review read cannot start a model'))
            opinion=run_worker._program_opinion(self.root,reader,tasks.read_request(self.root,'request'),run)
            self.assertEqual(opinion['return_id'],'runtime-return:'+run_id)
            self.assertIn('Reviewed exact supplied scope',opinion['opinion']['text'])
            received.append(opinion)
            return original(run_id,receipt,result)
        with patch.object(worker,'_return',side_effect=during_publication):
            done=worker.execute(config_path='runtime.json',role='scientific_reviewer',task_id='task',
                request_id='review',run_id='review-run',plan_revision=1,input_path=str(packet),
                input_sha256=self.ref(packet)['sha256'],evidence_home=str(self.home))
        self.assertEqual(done['outcome'],'succeeded');self.assertEqual(len(received),1)
        self.assertEqual(tasks.read_run(self.root,'review-run')['return_ids'],['runtime-return:review-run'])

    def test_long_lived_author_inherits_current_explicit_scope_for_new_review(self):
        import harness_scope
        import harness_tasks as tasks
        import run_worker
        import json
        self.execute()
        service=self.adapters[0].review_service
        self.assertEqual(service.request['required_scope'],['science'])
        harness_scope.apply_scope(self.root,'task',{
            'items':[{'scope_id':sid,'kind':'requirement','label':sid,'source_refs':[self.evidence]} for sid in ('A11','A12')],
            'links':[{'request_id':'request','scope_ids':['A11','A12']}],
            'source_ref':self.evidence},self.actor)
        artifact=self.home/'candidate.json';artifact.write_text('{"mass_kg": 1}')
        # Keep this test on the registration/check boundary, without a model job.
        existing={'id':'fixture-review-run','outcome':'intent','latest_receipt':None}
        with patch('run_worker._selected_run',return_value=existing):
            response=service.request_review({'question':'Check original mass and source basis.','artifacts':[str(artifact)]})
        review=tasks.read_request(self.root,response['review_id'])
        packet=run_worker._review_packet(self.root,review['input_ref'])
        self.assertEqual(review['required_scope'],['A11','A12'])
        self.assertEqual(packet['scope_keys'],['A11','A12'])
        self.assertEqual(service.request['required_scope'],['science'])
        self.assertTrue(harness_scope.check(self.root,'request',review['id'],'dispatch')['ready'])
        # Reusing the frozen question/candidate keeps its original review and bytes.
        original_bytes=json.dumps(packet,sort_keys=True)
        again=run_worker._program_review_request(self.root,service.worker,service.request,packet)
        self.assertEqual(again['id'],review['id'])
        self.assertEqual(json.dumps(run_worker._review_packet(self.root,again['input_ref']),sort_keys=True),original_bytes)

    def test_delivery_checks_fail_before_booking_and_boundary_review_keeps_access(self):
        import harness_scope
        import harness_tasks as tasks
        from scientific_review import mechanical

        with tasks.transaction(self.root) as c:
            body = harness_scope.read_contract(self.root,'request','request')['contract']['body']
            harness_scope.set_contract(c,self.root,'request','request',
                {**body,'endpoint':'saved_draft','authority_refs':[self.evidence]},self.evidence,self.actor)
        self.execute()
        service = self.adapters[0].review_service
        source = self.home/'source.json'
        value = {'sourceDataSet':{
            'sourceInformation':{'dataSetInformation':{'common:UUID':'88888888-1111-4111-8111-111111111111',
                'common:generalComment':[{'@xml:lang':'en','#text':'错误语言'}]}},
            'administrativeInformation':{'publicationAndOwnership':{'common:dataSetVersion':'01.01.000'}}}}
        source.write_text(json.dumps(value))
        args = {'artifacts':[str(source)],'question':'Verify the original source scope.'}
        with patch('run_worker._register_review_packet',side_effect=AssertionError('Mechanical failure cannot book a round')):
            blocked = service.request_review(args)
        self.assertEqual(blocked['state'],'mechanical_checks_failed')
        value['sourceDataSet']['sourceInformation']['dataSetInformation']['common:generalComment'][0]['#text'] = 'Source scope'
        source.write_text(json.dumps(value))
        preview = service.request_review({**args,'dry_run':True})
        self.assertEqual(preview['state'],'inputs_checked',preview)
        with patch.object(mechanical,'check_native_dataset_hygiene',side_effect=AssertionError('Reuse exact checked inputs')):
            self.assertTrue(service.request_review({**args,'dry_run':True})['checks']['ok'])
        for kind in ('boundary_dispute','partial_revision'):
            with self.subTest(kind=kind), patch.object(mechanical,'check',side_effect=AssertionError('Scoped scientific review')):
                self.assertEqual(service.request_review({**args,'review_kind':kind,'dry_run':True})['state'],'inputs_checked')

    def test_delivery_review_runs_closure_on_exact_candidate_selection(self):
        from scientific_review import mechanical
        from test_delivery_evidence import candidate
        selected = self.home/'selected.json'
        selected.write_text(json.dumps(candidate(ident='88888888-1111-4111-8111-111111111111')))
        ignored = self.home/'unselected.json'
        ignored.write_text('{}')
        calls = []
        def closure(directory, **options):
            calls.append(options)
            original, = directory.glob('*.json')
            self.assertEqual(json.loads(original.read_bytes()),json.loads(selected.read_bytes()))
            return {'ok':False,'issues':[{'code':'missing-flow','path':original.name,'detail':'Exact reference'}]}
        cache = {}
        with patch('check_package_closure.check_package_closure',side_effect=closure):
            ref = {'id':'selected.json',**self.ref(selected)}
            result = mechanical.check(self.root,[ref],[],cache)
            self.assertEqual(mechanical.check(self.root,[ref],[],cache),result)
        self.assertEqual(len(calls),1)
        self.assertEqual(result['issues'][0]['path'],'selected.json')

    def test_draft_parent_inherits_exact_authority_and_respects_narrow_delegations(self):
        import harness_scope
        import harness_tasks as tasks
        parent = {'purpose':'Local isolated draft delivery','endpoint':'saved_draft','authority_refs':[self.evidence],
                  'review_order':'review_before_draft'}
        with tasks.transaction(self.root) as c:
            harness_scope.set_contract(c,self.root,'task','task',parent,self.evidence,self.actor)
        readonly = self.home/'readonly.json'
        readonly.write_text('{"data_support":false}')
        for ident, endpoint, changes in (
                ('inherited-draft','saved_draft',{}),
                ('explicit-candidate','candidate',{'delivery_contract':{'endpoint':'candidate'}}),
                ('explicit-evidence','evidence',{'delivery_contract':{'endpoint':'evidence'}}),
                ('readonly-brief','evidence',{'input_ref':self.ref(readonly)})):
            with self.subTest(ident=ident):
                self.create_request(id=ident, **({'delivery_contract':None} | changes))
                terms = harness_scope.read_contract(self.root,'request',ident)['effective']['body']
                self.assertEqual(terms['endpoint'],endpoint)
                self.assertEqual(terms['authority_refs'],[self.evidence] if endpoint=='saved_draft' else [])
                self.assertEqual(terms.get('review_order'),'review_before_draft' if endpoint=='saved_draft' else None)


class DeliveryLoopReplay(unittest.TestCase):
    """Real host service, ledger and launch boundaries with isolated transports."""
    from test_native_collaboration_flow import NativeCollaborationTests as Fixture
    setUp = Fixture.setUp
    ref = Fixture.ref
    create_request = Fixture.create_request
    configure_review = Fixture.configure_review
    release_reviews = Fixture.release_reviews
    object_id = '88888888-1111-4111-8111-111111111111'

    def adapter(self, root, config):
        import agent_runtime as runtime
        from collaboration_tools import ControlledTools
        from test_delivery_evidence import DeliveryEvidenceTests, candidate

        case = self

        class Adapter:
            def execute(self, text, observe, guard, *, previous, boundary, **kwargs):
                with boundary():
                    guard()
                review = config['role'] == 'scientific_reviewer'
                native = runtime.identity('deepseek_harness', 'session',
                    previous['id'] if previous else 'isolated-reviewer' if review else 'isolated-author',
                    root, str(int(previous['turn_id']) + 1) if previous else '1')
                observe(native, 'running', {})
                if review:
                    return {'native_identity': native, 'native_status': 'completed',
                            'result': 'Use the verified dry mass of 5 kg in the final delivery.'}
                tool = ControlledTools(root, root)
                tool.review_service = self.review_service
                if previous:
                    case.resumed.append((previous, native, text))
                    handle = next(handle for handle in case.reviews if handle in text)
                    self_review = tool.dispatch('review_result', json.dumps({'review_id': handle}))
                    case.assertTrue(self_review['accepted'], self_review)
                    case.assertEqual(self_review['diagnostic']['state'], 'received')
                    case.assertIn(self_review['diagnostic']['opinion']['text'], text)
                    for frozen in self_review['diagnostic']['reviewed_artifacts']:
                        case.assertIn(frozen['path'], text)
                        case.assertIn(frozen['sha256'], text)
                    if case.save_draft:
                        case.write_fixture_draft(config['_execution_lease'], case.candidate_path,
                                                candidate(ident=case.object_id, amount='5'), DeliveryEvidenceTests)
                else:
                    for i in range(case.rounds):
                        case.reviews.append(case.register(tool, i))
                return {'native_identity': native, 'native_status': 'completed',
                        'result': 'Revised the original draft and verified the dry mass.' if previous
                                  else 'Original executor yields while waiting for the independent opinion.'}

            def close(self):
                pass

        return Adapter()

    def write_fixture_draft(self, lease, path, revised, evidence):
        from delivery_evidence import CLI_SCHEMA, content_digest
        path.write_text(json.dumps(revised))
        self.revised_ref = self.ref(path)
        operation = lease.path.parent / 'delivery/operation-fixture-save'
        operation.mkdir(parents=True)
        receipt = evidence.receipt(self, 'dataset process save', revised)
        subject = receipt['data']['subject']
        receipt['data'].update(contentDigest=content_digest(revised),
            readback={'contentMatchesIntent': True, 'subject': {**subject, 'stateCode': 0}})
        reply = operation / 'stdout.json'
        reply.write_text(json.dumps(receipt))
        (operation / 'record.json').write_text(json.dumps({
            'schema': CLI_SCHEMA, 'source': 'trusted_public_cli', 'run_id': lease.value['run_id'],
            'request_id': 'request', 'operation': 'dataset process save', 'argv': ['dataset', 'process', 'save'],
            'candidate_ref': {'id': 'revised', 'version': '01.00.000', **self.revised_ref},
            'stdout_ref': self.ref(reply), 'capture_complete': True, 'input_unchanged': True, 'exit_code': 0}))
        validation = self.home / 'revised-validation.json'
        validation.write_text(json.dumps(evidence.validation(self, revised)))
        self.validation_path = validation

    def register(self, tool, i):
        args = {'artifacts': [str(self.candidate_path)], 'question': f'Check original dry mass, pass {i + 1}.'}
        if self.save_draft:
            args['review_kind'] = 'partial_revision'
        preview = tool.dispatch('request_review', json.dumps({**args, 'dry_run': True}))
        self.assertTrue(preview['accepted'], preview)
        self.assertEqual(preview['diagnostic']['state'], 'inputs_checked')
        live = tool.dispatch('request_review', json.dumps(args))
        self.assertTrue(live['accepted'], live)
        return live['diagnostic']['review_id']

    def start_author(self, *, rounds=1, save_draft=False):
        import agent_runtime as runtime
        from agent_base import child_environment
        import harness_tasks as tasks
        import harness_scope
        import run_worker
        from test_delivery_evidence import candidate

        self.reviews, self.resumed, self.rounds, self.save_draft = [], [], rounds, save_draft
        self.candidate_path = self.home / 'original-candidate.json'
        self.candidate_path.write_text(json.dumps(candidate(ident=self.object_id, amount='8')))
        parent = tasks.read_request(self.root, 'request')
        if save_draft:
            body = harness_scope.read_contract(self.root, 'request', 'request')['contract']['body']
            body.update(endpoint='saved_draft', authority_refs=[self.evidence])
            with tasks.transaction(self.root) as c:
                harness_scope.set_contract(c, self.root, 'task', 'task', body, self.evidence, self.actor)
                harness_scope.set_contract(c, self.root, 'request', 'request', body, self.evidence, self.actor)
        # Exercise the controlled host with no inherited chat identity, while
        # leaving launch.json as the real detached transport's durable input.
        with patch.dict(os.environ, child_environment(), clear=True):
            self.worker = runtime.Runtime(self.root, adapter_factory=self.adapter)
            self.assertEqual(tasks.native_key(self.worker.actor)[:2], ('local', 'process'))
            config = runtime.load_config(self.root, self.config_path, 'executor')
            child = Mock(pid=os.getpid())
            with patch('scientific_review.author_tools.subprocess', SimpleNamespace(Popen=Mock(return_value=child))):
                result = run_worker._program_turn(self.root, self.worker, parent, parent, config)
        self.assertEqual(result['outcome'], 'succeeded')
        self.original = tasks.read_run(self.root, result['run_id'])
        for handle in self.reviews:
            review = tasks.read_request(self.root, handle)
            self.assertEqual(tasks.native_key(review['sender_actor']), tasks.native_key(self.original['native_identity']))
        return parent

    def finish_review(self, handle):
        from agent_base import child_environment
        import review_job
        with (patch.dict(os.environ, child_environment(), clear=True),
              patch('review_job.agent_runtime.Runtime', return_value=self.worker)):
            return review_job.run(self.root, 'request', handle, self.config_path)

    def test_urban_water_author_returns_to_same_session_saves_and_lead_adopts(self):
        import harness_tasks as tasks
        import run_worker
        self.start_author(save_draft=True)
        review = self.finish_review(self.reviews[0])
        self.assertEqual(review['outcome'], 'succeeded')
        previous, native, _ = self.resumed[0]
        self.assertEqual(previous, self.original['native_identity'])
        self.assertEqual((native['id'], native['turn_id']), (previous['id'], '2'))
        resumed = tasks.read_run(self.root, review['review_continuation']['run_id'])
        returned = run_worker.return_result(self.root, self.actor, run_id=resumed['id'], scope_ids=['science'],
            artifact_paths=[str(self.validation_path)], candidate_paths=[str(self.candidate_path)])
        self.assertEqual(returned['delivery_effects']['object_counts'], {'saved_draft': 1})
        note = self.home / 'lead-adoption.md'
        note.write_text('Adopt the revised isolated draft for the original bounded use.')
        adoption = tasks.dispose_result(self.root, self.actor, returned['id'], str(note),
            disposition='adopt', acceptance='final', scope_ids=['science'],
            apply_review_ids=[review['management_return']['return_id']], handling_paths=[str(note)])
        self.assertEqual(adoption['disposition'], 'adopt')
        self.assertEqual(self.finish_review(self.reviews[0])['state'], 'original_run_exists')
        self.assertEqual(len(self.resumed), 1)

    def test_legacy_review_bookings_return_opinions_without_automatic_continuation(self):
        import harness_tasks as tasks
        import harness_wave
        from scientific_review import continuation, rounds

        self.start_author(rounds=2)
        with tasks.transaction(self.root) as c:
            updated = c.execute("""UPDATE work_task_events
                SET payload_json=json_remove(payload_json, '$.bound_author_run_id')
                WHERE task_id=? AND kind=?""", ('task',rounds.RESERVED))
            self.assertEqual(updated.rowcount, 2)

        self.assertEqual(continuation.pending(self.root, request_id='request'), [])
        returns = []
        with patch.object(continuation, 'resume', wraps=continuation.resume) as automatic:
            for review_id in self.reviews:
                result = self.finish_review(review_id)
                self.assertEqual(result['outcome'], 'succeeded')
                returns.append(result['management_return']['return_id'])
            automatic.assert_not_called()
        self.assertEqual(continuation.pending(self.root, request_id='request'), [])
        with patch('run_worker._program_turn') as launch:
            result = continuation.resume(self.root, self.worker, {
                'author_run_id':self.original['id'], 'review_id':self.reviews[0], 'return_id':returns[0]})
            self.assertIsNone(result)
            launch.assert_not_called()
        with contextlib.closing(tasks._connect(self.root, True)) as c:
            cards = harness_wave.receipt_items(c, tasks._row(c, 'work_tasks', 'task'), return_ids=returns)
        self.assertEqual({card['return_id'] for card in cards}, set(returns))
        for card in cards:
            self.assertEqual(card['action'], 'review')
            self.assertEqual(tasks.native_key(card['responsible']), tasks.native_key(self.original['native_identity']))
            self.assertEqual(card['source_ref'], tasks.read_return(self.root, card['return_id'])['result_ref'])
        self.assertEqual(self.resumed, [])

    def test_pkg08_dispatcher_and_request_cannot_lend_authority(self):
        from agent_base import child_environment
        import harness_tasks as tasks
        import run_worker
        parent = self.start_author()
        self.assertIsNone(parent['recipient_actor'])
        self.assertEqual(parent['authors'], [])
        other = self.create_request(id='unrelated-assignment')
        review = tasks.read_request(self.root, self.reviews[0])
        packet = run_worker._review_packet(self.root, review['input_ref'])
        with patch.dict(os.environ, child_environment(), clear=True):
            for dry_run in (True, False):
                with self.subTest(dry_run=dry_run):
                    with self.assertRaises(tasks.WorkConflict) as bare:
                        run_worker._program_review_request(self.root, self.worker, parent, packet, dry_run=dry_run)
                    self.assertEqual(bare.exception.code, 'review_authority_required')
                    service = ReviewService(self.worker, other, {}, self.original['id'], self.home, lambda: None)
                    with self.assertRaisesRegex(tasks.WorkConflict, 'ledger request=') as crossed:
                        service.request_review({'artifacts': [str(self.candidate_path)], 'question': 'Check scope.',
                                                'dry_run': dry_run})
                    self.assertEqual(crossed.exception.code, 'review_authority_required')

    def test_stop_and_unknown_write_never_continue_author(self):
        import harness_tasks as tasks
        from harness_package import launch_spec
        self.start_author(rounds=2)
        home = Path(launch_spec(self.root, self.original)['evidence_home']) / 'runs' / self.original['id']
        (home / 'delivery/operation-unknown').mkdir(parents=True)
        self.finish_review(self.reviews[0])
        self.assertEqual(self.resumed, [])
        (home / 'delivery/operation-unknown').rmdir()
        tasks.mutate(self.root, 'run-stop', self.actor, {'id': self.original['id'], 'summary': 'User stop'})
        self.finish_review(self.reviews[1])
        self.assertEqual(self.resumed, [])
        self.assertTrue(tasks.read_run(self.root, self.original['id'])['stop_requested'])

    def test_active_writer_on_assignment_withholds_continuation(self):
        import harness_tasks as tasks
        self.start_author()
        sibling = self.create_request(id='concurrent-assignment')
        tasks.mutate(self.root, 'run-intent', self.actor, {'id': 'active-writer',
            'request_id': sibling['id'], 'operation': 'start', 'target_host': 'deepseek_harness',
            'config_ref': self.ref(self.config_path), 'input_refs': [self.input_ref]})
        self.finish_review(self.reviews[0])
        self.assertEqual(self.resumed, [])
        self.assertFalse(tasks.read_run(self.root, self.original['id'])['stop_requested'])

    def test_active_native_writer_lock_withholds_continuation(self):
        import fcntl
        self.start_author()
        lock = self.dsh_home / 'sessions/project/isolated-author/session.lock'
        lock.parent.mkdir(parents=True)
        with lock.open('w') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.finish_review(self.reviews[0])
        self.assertEqual(self.resumed, [])

    def test_cross_package_native_write_to_same_object_withholds_continuation(self):
        import harness_tasks as tasks
        self.start_author()
        tasks.mutate(self.root, 'create', self.actor, {'id': 'other-task', 'owner_actor': self.actor,
            'original_ref': self.evidence, 'plan_ref': self.evidence, 'summary': 'Other package', 'required_scope': []})
        self.create_request(id='other-writer', task_id='other-task', required_scope=[])
        launch = self.home / 'other-launch.json'
        launch.write_text(json.dumps({'run_id': 'other-run', 'request_id': 'other-writer',
            'native_cwd': str(self.root), 'work_home': str(self.home)}))
        tasks.mutate(self.root, 'run-intent', self.actor, {'id': 'other-run', 'request_id': 'other-writer',
            'operation': 'start', 'target_host': 'deepseek_harness', 'config_ref': self.ref(self.config_path),
            'input_refs': [self.input_ref, self.ref(launch)]})
        operation = self.home / 'runs/other-run/delivery/operation-active'
        operation.mkdir(parents=True)
        body = operation / 'input.json'
        body.write_text(json.dumps({'id': self.object_id, 'version': '01.00.000'}))
        (operation / 'dispatch.json').write_text(json.dumps({'schema': 'htam.cli-dispatch.v1',
            'run_id': 'other-run', 'request_id': 'other-writer', 'operation': 'dataset process save',
            'argv': ['dataset', 'process', 'save'], 'input_ref': self.ref(body)}))
        self.finish_review(self.reviews[0])
        self.assertEqual(self.resumed, [])

    def test_third_opinion_is_delivered_fourth_registration_is_withheld(self):
        from agent_base import child_environment
        import harness_tasks as tasks
        from scientific_review import continuation, rounds
        parent = self.start_author(rounds=3)
        # Keep delivery pending until all reviewers have finished. A later
        # host pass discovers the third return from durable facts.
        resume = continuation.resume
        with patch.object(continuation, 'resume', return_value=None):
            for handle in self.reviews:
                self.finish_review(handle)
        third, = [ticket for ticket in continuation.pending(self.root) if ticket['review_id'] == self.reviews[2]]
        with patch.dict(os.environ, child_environment(), clear=True):
            resumed = resume(self.root, self.worker, third)
            self.assertEqual(resumed['outcome'], 'succeeded')
            self.assertIsNone(resume(self.root, self.worker, third))
            service = ReviewService(self.worker, parent, {}, resumed['run_id'], self.home, lambda: None)
            args = {'artifacts': [str(self.candidate_path)], 'question': 'Fourth new review question.'}
            before = tasks.read_task(self.root, 'task')
            self.assertEqual(service.request_review({**args, 'dry_run': True})['state'], 'review_round_budget')
            self.assertEqual(tasks.read_task(self.root, 'task'), before)
            self.assertEqual(service.request_review(args)['state'], 'review_round_budget')
        with contextlib.closing(tasks._connect(self.root, True)) as c:
            self.assertEqual([state for _, state in rounds.unit_state(c, 'task', 'request')], ['used'] * 3)
        self.assertEqual(len(self.resumed), 1)

    def test_request_review_effort_materializes_reviewer_profile_and_rejects_invalid(self):
        import agent_runtime as runtime
        from agent_base import child_environment
        from types import SimpleNamespace
        from unittest.mock import Mock

        parent = self.start_author(rounds=1)
        config = runtime.load_config(self.root, self.config_path, 'executor')
        with patch.dict(os.environ, child_environment(), clear=True):
            service = ReviewService(self.worker, parent, config, self.original['id'], self.home, lambda: None)
            with self.assertRaisesRegex(ValueError, 'Select reviewer effort from'):
                service.request_review({'artifacts': [str(self.candidate_path)],
                                        'question': 'Bad effort check.', 'effort': 'ultra'})

            popen_mock = Mock(return_value=Mock(pid=os.getpid()))
            with patch('scientific_review.author_tools.subprocess', SimpleNamespace(Popen=popen_mock)):
                res = service.request_review({'artifacts': [str(self.candidate_path)],
                                              'question': 'Check with low effort.', 'effort': 'low'})
        launch_path = self.home / 'reviews' / res['review_id'] / 'launch.json'
        launch = json.loads(launch_path.read_text(encoding='utf-8'))
        mat_path = Path(launch['config_ref']['path'])
        self.assertEqual(mat_path.parent, (self.root / '.control/installed-profiles').resolve())
        mat_profile = json.loads(mat_path.read_bytes())
        self.assertEqual(mat_profile['roles']['scientific_reviewer']['effort'], 'low')
        argv = popen_mock.call_args.args[0]
        self.assertEqual(argv[argv.index('--config') + 1], str(mat_path))


    def test_old_devin_invalid_replacement_leaves_original_and_no_new_booking(self):
        import agent_runtime as runtime
        import harness_tasks as tasks
        from agent_base import child_environment
        from contextlib import closing

        parent = self.start_author()
        original = self.reviews[0]
        self.candidate_path.write_text(json.dumps({'updated_evidence': 'new comparison'}))
        profile = json.loads(self.config_path.read_bytes())
        profile['hosts']['devin'] = {'adapter':'devin-acp', 'binary':'devin', 'enabled':True}
        profile['providers']['devin'] = {'selection':'existing-host-configuration'}
        profile['roles']['scientific_reviewer'] = {'host':'devin', 'provider':'devin', 'model':'swe-2-high'}
        self.config_path.write_text(json.dumps(profile))
        config = runtime.load_config(self.root, self.config_path, 'executor')
        service = ReviewService(self.worker, parent, config, self.original['id'], self.home, lambda: None)
        args = {'artifacts':[str(self.candidate_path)], 'question':'Check the updated evidence.',
                'review_kind':'boundary_dispute', 'supersedes_review_id':original}

        def bookings():
            with closing(tasks._connect(self.root, True)) as c:
                return c.execute('SELECT COUNT(*) FROM work_requests WHERE independent=1').fetchone()[0]

        from scientific_review.queue import replaced
        count = bookings()
        launches = set(self.home.glob('reviews/*/launch.json'))
        child = Mock(pid=os.getpid())
        with patch.dict(os.environ, child_environment(), clear=True), patch(
                'scientific_review.author_tools.subprocess', SimpleNamespace(Popen=Mock(return_value=child))) as process:
            for dry in (True, False, False):
                with self.assertRaisesRegex(ValueError, 'Unsupported Devin reasoning effort.*xhigh'):
                    service.request_review({**args, 'dry_run':dry, 'effort':'xhigh'})
            self.assertEqual(bookings(), count)
            self.assertEqual(set(self.home.glob('reviews/*/launch.json')), launches)
            self.assertFalse(replaced(self.root, tasks.read_request(self.root, original)))
            process.Popen.assert_not_called()

            request = {'artifacts':[str(self.candidate_path)], 'question':'Check the updated evidence.',
                       'review_kind':'boundary_dispute', 'effort':'max'}
            self.assertEqual(service.request_review({**request, 'dry_run':True})['state'], 'inputs_checked')
            self.assertEqual(bookings(), count)
            first = service.request_review(request)
            self.assertEqual(service.request_review(request)['review_id'], first['review_id'])
            process.Popen.assert_called_once()
            self.assertEqual(bookings(), count + 1)
            self.assertEqual(runtime.load_config(self.root, process.Popen.call_args.args[0][-1],
                                                'scientific_reviewer')['model'], 'swe-2-max')

    def test_dsh_reviewer_effort_is_selected_from_native_provider_model(self):
        import agent_runtime as runtime
        from agent_base import child_environment

        parent = self.start_author()
        config = runtime.load_config(self.root, self.config_path, 'executor')
        service = ReviewService(self.worker, parent, config, self.original['id'], self.home, lambda: None)
        args = {'artifacts':[str(self.candidate_path)], 'question':'Check configured native effort.'}
        with patch.dict(os.environ, child_environment(), clear=True):
            for invalid in ('medium', 'xhigh'):
                for dry in (True, False):
                    with self.assertRaisesRegex(ValueError, 'offline/same-family.*high, low, max, off'):
                        service.request_review({**args, 'effort':invalid, 'dry_run':dry})
            for supported in ('off', 'low', 'high', 'max'):
                result = service.request_review({**args, 'effort':supported, 'dry_run':True})
                self.assertEqual(result['state'], 'inputs_checked')
