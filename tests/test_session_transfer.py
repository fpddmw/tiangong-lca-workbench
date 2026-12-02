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
            native_copy=lambda *args: {'session_id':self.native['id'], 'latest_turn':2})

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


if __name__ == '__main__':
    unittest.main()
