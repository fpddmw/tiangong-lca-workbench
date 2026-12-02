"""Original cross-workspace handoff checks with two isolated ledgers."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from agent_base import identity
from execution_lease import atomic_json
import harness_scope
import harness_tasks as tasks
import review_fixtures as data
import run_worker
import session_transfer
import test_agent_runtime as fixture
import agent_runtime as runtime


class SessionTransferTests(unittest.TestCase):
    def setUp(self):
        self.source, self.target = fixture.RuntimeTests('runTest'), fixture.RuntimeTests('runTest')
        for workspace in (self.source, self.target):
            self.addCleanup(workspace.doCleanups)
            workspace.setUp()
        source = self.source
        source.create_request(id='transfer-original')
        self.request = tasks.read_request(source.root, 'transfer-original')
        self.native = identity('deepseek_harness', 'session', 'test-original', source.root, '2')
        home = source.home / 'transfer'
        home.mkdir()
        self.launch = home / 'launch.json'
        atomic_json(self.launch, {'run_id':'transfer-run', 'request_id':self.request['id'],
                                 'work_home':str(home), 'native_cwd':str(source.root)})
        self.run_home = home
        self._intent(source, 'transfer-run', self.request['id'], source.ref(self.launch))
        with tasks.transaction(source.root) as c:
            c.execute("UPDATE work_runs SET native_identity_json=?,outcome='running' WHERE id='transfer-run'",
                      (tasks._json(self.native),))
        candidate = home / 'candidate.json'
        body = data.process()
        atomic_json(candidate, body)
        from dataset_checks.references import reference_body
        kind, ident, version = reference_body(body)[0]
        review = run_worker._program_review_request(source.root, SimpleNamespace(actor=source.actor), self.request,
            {'authors':[self.native], 'author_run_id':'transfer-run', 'review_scope':'Read the original joint evidence',
             'artifact_refs':[{'id':'candidate', **source.ref(candidate)}], 'evidence_refs':[source.input_ref]})
        self._intent(source, 'transfer-review-run', review['id'])
        self.review = review
        receipt = home / 'receipt.json'
        atomic_json(receipt, {'schema':'data-workspace.agent-runtime-observation.v1', 'run_id':'transfer-run',
                              'request_id':self.request['id'], 'native_status':'completed', 'native_identity':self.native})
        with tasks.transaction(source.root) as c:
            c.execute("UPDATE work_runs SET outcome='succeeded' WHERE id='transfer-run'")
            tasks._run_event(c, tasks._row(c,'work_runs','transfer-run'), 'run-outcome',
                             source.actor, source.ref(receipt), {})
        self.binding = self.target.home / 'binding.json'
        atomic_json(self.binding, {'package_id':'task', 'scope':['science'],
                    'subject_refs':[f'{kind}:{ident}@{version}'], 'platform_account':'isolated-account',
                    'exclusive_author':{'host':'deepseek_harness','id':self.native['id'],
                        'original_request':self.request['id'],'original_terminal_run':'transfer-run'},
                    'predecessor':{'original_owner':source.actor,'original_sponsor':source.actor},
                    'pending_independent_review':{'request':review['id'],'run':'transfer-review-run'},
                    'user_confirmation':self.target.evidence})
        with tasks.transaction(self.target.root) as c:
            harness_scope.set_contract(c,self.target.root,'task','task',{'endpoint':'saved_draft',
                'authority_refs':[self.target.evidence]},self.target.evidence,self.target.actor)

    def _intent(self, fixture, ident, request_id, *extra):
        tasks.mutate(fixture.root, 'run-intent', fixture.actor, {'id':ident,'request_id':request_id,
            'config_ref':fixture.ref(fixture.config_path),'input_refs':[fixture.input_ref,*extra],
            'target_host':'deepseek_harness','operation':'start'})

    def verify(self, root=None):
        return session_transfer.verify(root or self.target.root, self.source.root, self.request['id'], self.binding,
            native_copy=lambda *args: ({'session_id':self.native['id'], 'latest_turn':2}, None))

    def test_duplicate_and_parallel_verification_never_claim_or_launch(self):
        snapshot = lambda fixture: hashlib.sha256((fixture.root/'.control/harness.sqlite').read_bytes()).hexdigest()
        old, new = snapshot(self.source), snapshot(self.target)
        with (patch('session_transfer.observe_run', return_value={'state':'exited'}),
              ThreadPoolExecutor(max_workers=2) as workers):
            one, two = list(workers.map(lambda _:self.verify(), range(2)))
        self.assertEqual(one, two)
        self.assertFalse(one['may_launch'])
        self.assertTrue(one['waiting_for_original_review'])
        self.assertEqual(one['review']['run_id'], 'transfer-review-run')
        self.assertEqual(one['native_identity']['turn_id'], '2')
        self.assertEqual((snapshot(self.source), snapshot(self.target)), (old,new))
        with self.assertRaises(tasks.WorkConflict):
            tasks.read_request(self.target.root, self.request['id'])

    def test_active_target_writer_and_source_stop_block_verification(self):
        self._intent(self.target, 'competing-writer', 'request')
        with patch('session_transfer.observe_run', return_value={'state':'exited'}):
            with self.assertRaisesRegex(ValueError, 'destination writer is active'):
                self.verify()
        with tasks.transaction(self.source.root) as c:
            c.execute("UPDATE work_runs SET stop_requested=1 WHERE id='transfer-run'")
        with self.assertRaisesRegex(ValueError, 'unstopped original'):
            self.verify()

    def test_an_unfinished_operation_cannot_be_replayed(self):
        (self.run_home/'runs/transfer-run/delivery/operation-write').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'Original write effect unresolved'):
            self.verify()

    def test_staging_carries_the_original_opinion_and_admits_the_same_author_once(self):
        source, target = self.source, self.target
        opinion = source.home/'review-opinion.md'
        opinion.write_text('Use the original material balance and save only this exact draft.')
        review_receipt = source.home/'review-terminal.json'
        reviewer = identity('deepseek_harness','session','reviewer',source.root,'1')
        atomic_json(review_receipt,{'schema':'data-workspace.agent-runtime-observation.v1',
            'run_id':'transfer-review-run','request_id':self.review['id'],
            'native_identity':reviewer,'native_status':'completed','source':'native_cli_json',
            'host':'deepseek_harness','config_sha256':source.ref(source.config_path)['sha256'],
            'observed_at':tasks._now()})
        with tasks.transaction(source.root) as c:
            c.execute("UPDATE work_runs SET native_identity_json=?,outcome='succeeded' WHERE id='transfer-review-run'",
                      (tasks._json(reviewer),))
            tasks._run_event(c,tasks._row(c,'work_runs','transfer-review-run'),'run-outcome',source.actor,
                             source.ref(review_receipt),{'outcome':'succeeded'})
        tasks.mutate(source.root,'return',source.actor,{'id':'opinion','request_id':self.review['id'],
            'run_id':'transfer-review-run','native_receipt':source.ref(review_receipt),
            'result_ref':source.ref(opinion),'summary':opinion.read_text()})

        store = target.root/'.control/native-target'
        store.mkdir()
        cfg = json.loads(target.config_path.read_bytes())
        cfg['programmatic'] = True
        cfg['hosts']['dsh'] = {'adapter':'dsh-headless','entry':'headless','enabled':True,
                             'binary':'/fixture/dsh','node':'/fixture/node','dsh_home':str(store)}
        cfg['providers']['dsh'] = {'selection':'existing-host-configuration','dsh_provider':'fixture'}
        cfg['roles']['executor'].update(host='dsh',provider='dsh')
        atomic_json(target.config_path,cfg)
        source_log = source.home/'native-session'
        source_log.write_text('retained native events')
        (source_log.parent/'session.lock').touch()
        source_ref = source.ref(source_log)

        def copy(source_root, target_root, scratch, run):
            path = scratch/'native-target'/'project'/'test-original'/'session.v4.jsonl.zstd'
            path.parent.mkdir(parents=True)
            path.write_text('target relocated native events')
            (path.parent/'session.lock').touch()
            return {'session_id':self.native['id'],'latest_turn':2,'artifact_path':str(path)}, source_ref

        def stage():
            return session_transfer.stage(target.root,source.root,self.request['id'],self.binding,
                                          target.config_path,target.actor,native_copy=copy)

        with patch('session_transfer.observe_run',return_value={'state':'exited'}):
            with patch.dict('os.environ',CODEX_THREAD_ID='another-holder'):
                with self.assertRaises(tasks.WorkConflict):
                    stage()
            first = stage()
            self.assertEqual(stage()['state'],'already_staged')
        self.assertEqual(first['state'],'staged')
        self.assertEqual(first['review_return_id'],'opinion')
        self.assertEqual(tasks.read_return(target.root,'opinion')['result_ref']['sha256'],source.ref(opinion)['sha256'])
        self.assertEqual(tasks.read_run(target.root,'transfer-run')['native_identity'],self.native)
        self.assertEqual(source.ref(source_log),source_ref)
        with self.assertRaises(tasks.WorkConflict) as competing:
            self._intent(target,'another-author','request')
        self.assertEqual(competing.exception.code,'transferred_writer_conflict')

        instruction = target.home/'continue-original.md'
        instruction.write_text('Carry out the original independent opinion without any new object.')
        native = {**self.native,'cwd':str(target.root),'turn_id':'3'}
        adapters = []
        def factory(root, config):
            adapter = fixture.CompletedAdapter(root,config,author=native)
            adapters.append(adapter)
            return adapter
        options = {'exact_run_id':'transfer-run','instructions_path':str(instruction),'config_path':str(target.config_path),
                   'runtime_factory':lambda root: runtime.Runtime(root,adapter_factory=factory)}
        with session_transfer.native_read_lock(source_log.parent/'session.lock',exclusive=True):
            with self.assertRaisesRegex(ValueError,'source writer'):
                run_worker.programmatic(target.root,self.request['id'],**options)
        unreturned = self.run_home/'runs/transfer-run/delivery/operation-late-write'
        unreturned.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,'unresolved write effect'):
            run_worker.programmatic(target.root,self.request['id'],**options)
        unreturned.rmdir()
        final = run_worker.programmatic(target.root,self.request['id'],**options)
        repeated = run_worker.programmatic(target.root,self.request['id'],**options)
        self.assertEqual(final['outcome'],'succeeded')
        self.assertEqual(repeated['run_id'],final['run_id'])
        self.assertEqual(len(adapters),1)
        self.assertEqual((adapters[0].kwargs['previous']['id'],adapters[0].kwargs['previous']['turn_id']),
                         (self.native['id'],'2'))


if __name__ == '__main__':
    unittest.main()
