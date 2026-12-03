"""Real isolated processes and public queries; no production sessions/models."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import threading
import unittest
from unittest.mock import patch

import dsh_capacity as capacity
import execution_lease
import harness_tasks as tasks
import test_agent_runtime as fixture
import test_dsh_headless as dsh_fixture
from agent_base import StopRequested

REPO = Path(__file__).resolve().parents[1]
DRIVER = REPO / 'tests/dsh_capacity_fixture.py'


class CapacityTests(unittest.TestCase):
    ref = fixture.RuntimeTests.ref
    create_request = fixture.RuntimeTests.create_request

    def setUp(self):
        fixture.RuntimeTests.setUp(self)
        self.managers, self.native_pids, self.native_handles = [], [], []
        self.number = 0
        self.addCleanup(self.stop_test_processes)

    def stop_test_processes(self):
        for marker in self.root.glob('*.native-ready'):
            self.native_pids.append(int(marker.read_text()))
            (self.root / (marker.name.removesuffix('.native-ready') + '.release')).touch()
        for marker in self.root.glob('*.manager-ready'):
            (self.root / (marker.name.removesuffix('.manager-ready') + '.release')).touch()
        for process in self.managers:
            if process.poll() is None:
                process.terminate()
        for process in self.managers:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=3)
        for pid in set(self.native_pids):
            try:
                if execution_lease._process_markers(pid).get('HTAM_DSH_CAPACITY_ROOT') == str(self.root):
                    os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, OSError):
                pass
        for process in self.native_handles:
            process.wait(timeout=5)

    def seed(self, kind='author', *, task_id='task', host=capacity.DSH):
        self.number += 1
        run_id, request_id = 'capacity-run-' + str(self.number), 'capacity-request-' + str(self.number)
        if task_id != 'task':
            tasks.mutate(self.root, 'create', self.actor, {'id': task_id, 'owner_actor': self.actor,
                'original_ref': self.evidence, 'plan_ref': self.evidence, 'summary': 'Other isolated package', 'required_scope': []})
        review = {}
        if kind == 'review':
            # Queue load uses separate scientific units. The three-round
            # autonomy budget is tested against one unit in test_wave_delivery.
            parent = 'capacity-subject-' + str(self.number)
            self.create_request(id=parent,task_id=task_id,required_scope=[])
            review = {'kind':'review','independent':True,'parent_request_id':parent}
        self.create_request(id=request_id, task_id=task_id, required_scope=[], **review)
        home = self.root / 'work' / run_id
        home.mkdir(parents=True)
        launch = home / 'launch.json'
        launch.write_text(json.dumps({'run_id': run_id, 'request_id': request_id,
                                     'native_cwd': str(self.root), 'work_home': str(home)}))
        tasks.mutate(self.root, 'run-intent', self.actor, {'id': run_id, 'request_id': request_id,
            'config_ref': self.ref(self.config_path), 'input_refs': [self.input_ref, self.ref(launch)],
            'target_host': host, 'operation': 'start'})
        return run_id, request_id, home

    def test_busy_capacity_flush_preserves_original_transition_and_can_be_replayed(self):
        run_id,_,_=self.seed()
        queue_path=capacity._paths(self.root)[0]
        event={'id':run_id,'kind':'author','phase':'admitted','sequence':5,'queue_source':str(queue_path)}
        with tasks.transaction(self.root):
            started=time.monotonic()
            capacity.record_capacity(self.root,self.actor,event)
            self.assertLess(time.monotonic()-started,1)
            pending,=capacity._accounting_home(self.root,capacity.DSH).glob('*.json')
            fact=json.loads(pending.read_text())
            self.assertFalse(any(e['kind']=='capacity' for e in tasks.read_run(self.root,run_id)['events']))
        self.assertTrue(capacity.flush_accounting(self.root))
        self.assertFalse(pending.exists())
        execution_lease.atomic_json(pending,fact)
        self.assertTrue(capacity.flush_accounting(self.root))
        logged,=[e for e in tasks.read_run(self.root,run_id)['events'] if e['kind']=='capacity']
        self.assertEqual(logged['created_at'],fact['at'])
        self.assertEqual(logged['payload']['phase'],'admitted')

    def test_process_reaped_between_kernel_probe_and_ps(self):
        result = subprocess.CompletedProcess(['ps'], 1, stdout='', stderr='')
        with patch.object(execution_lease.subprocess, 'run', return_value=result):
            with patch.object(execution_lease.os, 'kill', side_effect=[None, ProcessLookupError]):
                self.assertIs(execution_lease.matches({'pid': 123}), False)
            with patch.object(execution_lease.os, 'kill', side_effect=[None, None]):
                self.assertIsNone(execution_lease.matches({'pid': 123}))

    def test_review_wait_uses_provider_scope_and_reports_unallocatable_host_seat(self):
        queue = capacity._queue(self.root)
        review = {'kind':'review','provider':capacity.CLUSTER,'sequence':9,'phase':'queued','run_id':'waiting',
                  'manager':{},'queued_at':2,'policy':capacity.POLICY,'admission_policy':capacity.POLICY}
        earlier = {**review,'run_id':'ahead','sequence':8}
        queue['entries'] = [earlier,review]
        active = [{'kind':'review','provider':capacity.CLUSTER,'run_id':str(i),'native_session':None,
                   'reason':'original_native_process'} for i in range(5)]
        active += [{'kind':'author','provider':'other','run_id':str(i),'native_session':None,
                    'reason':'original_native_process'} for i in (5,6)]
        observed = {'occupied':active,'processes':[],'boot':'fixture','at':1,'finished_runs':[],
                    'attribution_issues':[],'catalog':{},'marked_runs':[]}
        with patch.object(capacity,'_queue',return_value=queue), patch.object(capacity,'_observe',return_value=observed):
            report = capacity.waiting_run(self.root,{'id':'waiting','target_host':capacity.DSH})
        self.assertEqual(report['host'],capacity.DSH)
        self.assertEqual(report['provider'],capacity.CLUSTER)
        self.assertEqual(report['host_counts']['occupied'],{'author':2,'review':5,'total':7})
        self.assertEqual(report['counts']['occupied'],{'author':0,'review':5,'total':5})
        self.assertEqual(report['limits'],{'author':5,'review':5,'total':8})
        self.assertEqual(report['nominal_host_spare_seats'],1)
        self.assertEqual(report['allocatable_seats'],0)
        self.assertEqual([row['run_id'] for row in report['eligible_queue_ahead']],['ahead'])

    def test_alternating_packages_and_targeted_new_author_backpressure(self):
        def ticket(sequence, package, kind='review', **extra):
            return {'kind':kind,'provider':capacity.CLUSTER,'sequence':sequence,'phase':'queued',
                    'run_id':str(sequence),'package_id':package,'policy':capacity.POLICY,
                    'admission_policy':capacity.POLICY,**extra}
        queue = capacity._queue(self.root)
        queue['package_admission'] = {capacity.CLUSTER:{'water':10}}
        queue['entries'] = [ticket(1,'water'),ticket(2,'water'),ticket(3,'pkg'),ticket(4,'water'),ticket(5,'pkg')]
        routes = capacity.route_limits(self.root,queue)
        self.assertEqual([e['sequence'] for e in capacity._ordered_tickets(queue,routes)], [3,1,5,2,4])
        reviews = queue['entries'][:2]
        new = ticket(6,'water','author',downstream_review=[capacity.DSH,capacity.CLUSTER])
        revision = ticket(7,'water','author')
        queue['entries'] = [*reviews,new,revision]
        active = [{'kind':'review','provider':capacity.CLUSTER} for _ in range(5)]
        counts = {'author':0,'review':5,'total':5}
        ordered, pressure = capacity._capacity_context(self.root,capacity.DSH,queue,active,counts,routes,{})
        def reason(entry):
            return capacity._waiting_reason(entry,counts,queue,{},active,routes=routes,ordered=ordered,pressure=pressure)
        self.assertEqual(reason(new),'downstream_review_backlog')
        self.assertIsNone(reason(revision))

    def start(self, kind='author', *, ready=True, mode='manager', task_id='task', host=capacity.DSH):
        run_id, request_id, home = self.seed(kind, task_id=task_id, host=host)
        error = (self.root / (run_id + '.stderr')).open('w')
        process = subprocess.Popen([sys.executable, str(DRIVER), mode, str(self.root), run_id, kind, request_id],
            env=os.environ.copy(), stdout=subprocess.DEVNULL, stderr=error)
        error.close()
        self.managers.append(process)
        if ready:
            self.until(lambda: (self.root / (run_id + '.native-ready')).exists(), run_id)
        return run_id, process, home

    def until(self, condition, label, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            exited = [(p.pid, p.returncode) for p in self.managers if p.poll() not in (None, 0)]
            if exited:
                errors = '\n'.join(p.read_text() for p in self.root.glob('*.stderr'))
                for process in self.managers:
                    if process.returncode in (None, 0) or process.stdout is None:
                        continue
                    try:
                        stdout, stderr = process.communicate(timeout=2)
                    except subprocess.TimeoutExpired:
                        continue
                    errors += '\n' + (stdout or '') + (stderr or '')
                self.fail(str(exited) + '\n' + errors)
            time.sleep(.06)
        errors='\n'.join(p.read_text() for pattern in ('transport-handoff.stderr', 'diagnostic-*.json')
                         for p in self.root.rglob(pattern))
        self.fail('Timed out waiting for ' + label + ('\n'+errors if errors else ''))

    def view(self):
        return capacity.snapshot(self.root)

    def release(self, run_id, process):
        (self.root / (run_id + '.release')).touch()
        process.wait(timeout=15)

    def queued(self, run_id):
        return any(e['run_id'] == run_id for e in self.view()['waiting'])

    def test_pilot_selects_earliest_eligible_across_roles_and_keeps_four_total(self):
        from dsh_capacity_handoff import provider_pilot
        authority=self.evidence['path']
        tasks.mutate(self.root,'grant-role',self.actor,{'id':'maintainer','actor':self.actor,
            'org_role':'maintainer','evidence_ref':self.evidence})
        self.assertTrue(provider_pilot(self.root,authority,'configured-dsh',dry_run=True)['eligible'])
        provider_pilot(self.root,authority,'configured-dsh')
        authors=[self.start() for _ in range(3)]
        first=self.start(ready=False)
        self.until(lambda:self.queued(first[0]),'fourth author queued')
        initial_review=self.start('review')  # earlier author is blocked by its role cap
        short=self.start('review',ready=False)
        self.until(lambda:self.queued(short[0]),'fifth invocation queued')
        self.assertEqual(self.view()['provider_pilot']['occupied'],{'author':3,'review':1,'total':4})
        self.assertFalse(provider_pilot(self.root,authority,dry_run=True)['eligible'])
        self.release(*authors[0][:2])
        self.until(lambda:(self.root/(first[0]+'.native-ready')).exists(),'oldest now eligible author')
        self.assertTrue(self.queued(short[0]))
        # A slow ordinary review never grants the short revision priority.
        self.release(*initial_review[:2])
        self.until(lambda:(self.root/(short[0]+'.native-ready')).exists(),'next eligible review')
        for entry in [*authors[1:],first,short]:self.release(*entry[:2])
        self.assertTrue(provider_pilot(self.root,authority,dry_run=True)['eligible'])
        provider_pilot(self.root,authority)
        self.assertNotIn('provider_pilot',self.view())

    def test_eight_seat_provider_limit_and_eligible_fifo(self):
        provider=capacity.CLUSTER
        def ticket(kind,sequence):
            return {'kind':kind,'sequence':sequence,'phase':'queued','provider':provider,
                    'admission_policy':policy,'run_id':str(sequence)}
        def reason(authors,reviews,kind,earlier=()):
            active=[{'kind':role,'provider':provider}
                    for role,count in [('author',authors),('review',reviews)] for _ in range(count)]
            entry=ticket(kind,9)
            queue={'schema':capacity.SCHEMA, 'policy':policy,'entries':[*earlier,entry]}
            if policy==capacity.EIGHT_SEAT_POLICY:
                queue['pilot_provider']=provider
            routes = capacity.route_limits(self.root, queue)
            return capacity._waiting_reason(entry,capacity._pilot_counts(active,provider),queue,{},active,routes=routes)
        for policy in (capacity.POLICY, capacity.EIGHT_SEAT_POLICY):
            with self.subTest(policy=policy):
                for authors,reviews in ((5,3),(4,4),(3,5)):
                    self.assertEqual(reason(authors,reviews,'review'),'provider_total_capacity')
                self.assertEqual(reason(5,0,'author'),'author_capacity')
                self.assertEqual(reason(0,5,'review'),'review_capacity')
                self.assertIsNone(reason(5,2,'review',[ticket('author',1)]))
                self.assertEqual(reason(4,2,'review',[ticket('author',1)]),'earlier_eligible_provider_request')

    def test_persisted_cluster_handoff_finishes_only_after_natural_drain(self):
        from dsh_capacity_handoff import ObservationIncomplete, finish_pending_policy, provider_pilot
        tasks.mutate(self.root,'grant-role',self.actor,{'id':'maintainer','actor':self.actor,
            'org_role':'maintainer','evidence_ref':self.evidence})
        execution_lease.atomic_json(self.root / '.control/runtime.local.json',
                                    {'tiangong_cluster_max_concurrency': 4})
        original = self.start()
        with patch('dsh_recovery_host.service_status',return_value='running'):
            with patch('dsh_capacity_handoff._complete_observation', side_effect=ObservationIncomplete):
                preview = provider_pilot(self.root, self.evidence['path'], capacity.CLUSTER,
                                         dry_run=True, when_idle=True)
            change = provider_pilot(self.root,self.evidence['path'],capacity.CLUSTER,when_idle=True)
        self.assertEqual(preview['reason'], 'process_ownership_unverified')
        self.assertEqual(preview['limits'], change['limits'])
        self.assertEqual(change['state'],'awaiting_verified_empty_queue')
        self.assertEqual(change['limits'], {'author': 4, 'review': 4, 'total': 4})
        self.assertTrue(finish_pending_policy(self.root))
        self.assertEqual(self.view()['protocol_policy'],capacity.POLICY)
        self.assertEqual(self.view()['pending_provider_policy'],capacity.CLUSTER)
        self.release(*original[:2])
        self.until(lambda: not finish_pending_policy(self.root),'verified empty queue applies the original request')
        view = self.view()
        self.assertEqual(view['protocol_policy'],capacity.EIGHT_SEAT_POLICY)
        self.assertNotIn('pending_provider_policy',view)
        self.assertEqual(view['provider_pilot']['limits'], change['limits'])
        self.assertEqual(view['provider_capacity'][capacity.CLUSTER]['limits'], change['limits'])

    def test_cluster_default_is_enforced_without_pilot_activation(self):
        from harness_wave import _author_capacity
        with patch.dict(os.environ, {'TEST_DSH_ROUTE': capacity.CLUSTER}):
            authors = [self.start() for _ in range(5)]
            sixth = self.start(ready=False)
            self.until(lambda: self.queued(sixth[0]), 'sixth author queued')
            reviewers = [self.start('review') for _ in range(3)]
            ninth = self.start('review', ready=False)
            self.until(lambda: self.queued(ninth[0]), 'ninth cluster seat queued')
            result = subprocess.run([sys.executable, str(REPO/'bin/harness.py'), '--root',
                str(self.root), 'work-capacity', '--host', 'dsh'], check=True,
                capture_output=True, text=True, timeout=15)
            view = json.loads(result.stdout)
            self.assertNotIn('provider_pilot', view)
            self.assertEqual(view['provider_capacity'][capacity.CLUSTER], {
                'limits': {'author': 5, 'review': 5, 'total': 8},
                'occupied': {'author': 5, 'review': 3, 'total': 8}})
            self.assertFalse(capacity.recovery_enabled(self.root, capacity.CLUSTER))
            self.assertEqual(capacity.snapshot(self.root, capacity.DEVIN)['provider_capacity'], {})
            self.assertEqual([e['waiting_reason'] for e in view['waiting']], ['provider_total_capacity'] * 2)
            self.release(*authors[0][:2])
            self.until(lambda: (self.root / (sixth[0]+'.native-ready')).exists(), 'original sixth acquires')
            self.assertTrue(self.queued(ninth[0]))
            self.release(*reviewers[0][:2])
            self.until(lambda: (self.root / (ninth[0]+'.native-ready')).exists(), 'original ninth acquires')
            self.assertEqual(_author_capacity(self.view(), capacity.CLUSTER), 0)

    def test_machine_cluster_cap_gates_both_roles_and_drains_after_lowering(self):
        runtime = self.root / '.control/runtime.local.json'
        execution_lease.atomic_json(runtime, {'tiangong_cluster_max_concurrency': 4})
        profile = json.loads(self.config_path.read_bytes())
        profile['providers']['native']['dsh_provider'] = capacity.CLUSTER
        execution_lease.atomic_json(self.config_path, profile)
        public = [sys.executable, str(REPO / 'bin/harness.py'), '--root', str(self.root),
                  'work-capacity', '--host', 'dsh']
        view = json.loads(subprocess.check_output(public, text=True, timeout=15))
        self.assertEqual(view['provider_capacity'][capacity.CLUSTER]['limits'],
                         {'author': 4, 'review': 4, 'total': 4})

        with patch.dict(os.environ, {'TEST_DSH_ROUTE': capacity.CLUSTER}):
            held = [self.start(kind) for kind in ('author', 'review', 'author', 'review')]
            first = self.start('review', ready=False)
            self.until(lambda: self.queued(first[0]), 'fifth cluster request queued')
            later = self.start('author', ready=False)
            self.until(lambda: self.queued(later[0]), 'later cluster author queued behind the review')
        other_config = self.root / 'other-profile.json'
        profile['providers']['native']['dsh_provider'] = 'configured-dsh'
        execution_lease.atomic_json(other_config, profile)
        with patch.object(self, 'config_path', other_config):
            other = self.start('review')
        view = self.view()
        self.assertEqual(view['counts']['occupied']['total'], 5)
        self.assertEqual(view['provider_capacity'][capacity.CLUSTER]['occupied']['total'], 4)
        self.assertEqual([entry['waiting_reason'] for entry in view['waiting']],
                         ['provider_total_capacity'] * 2)

        execution_lease.atomic_json(runtime, {'tiangong_cluster_max_concurrency': 2})
        view = self.view()
        self.assertEqual(view['provider_capacity'][capacity.CLUSTER]['limits']['total'], 2)
        self.assertEqual(view['provider_capacity'][capacity.CLUSTER]['occupied']['total'], 4)
        self.assertTrue(all(process.poll() is None for _, process, _ in [*held, other]))
        for original in held[:2]:
            self.release(*original[:2])
        self.until(lambda: self.view()['provider_capacity'][capacity.CLUSTER]['occupied']['total'] == 2,
                   'original cluster executions drain to the new ceiling')
        self.assertTrue(self.queued(first[0]))
        self.assertTrue(self.queued(later[0]))
        self.release(*held[2][:2])
        self.until(lambda: (self.root / (first[0] + '.native-ready')).exists(), 'oldest eligible review starts')
        self.assertTrue(self.queued(later[0]))
        self.release(*first[:2])
        self.until(lambda: (self.root / (later[0] + '.native-ready')).exists(), 'next eligible author starts')

    def test_machine_cluster_cap_respects_runtime_file_precedence_and_validates(self):
        legacy = self.root / '.control/runtime.json'
        local = self.root / '.control/runtime.local.json'
        key = 'tiangong_cluster_max_concurrency'
        execution_lease.atomic_json(legacy, {key: 6})
        self.assertEqual(self.view()['provider_capacity'][capacity.CLUSTER]['limits'],
                         {'author': 5, 'review': 5, 'total': 6})
        pilot = {**capacity._queue(self.root), 'policy': capacity.PILOT_POLICY, 'pilot_provider': capacity.CLUSTER}
        self.assertEqual(capacity.route_limits(self.root, pilot)[capacity.CLUSTER], capacity.PILOT_LIMITS)
        execution_lease.atomic_json(local, {key: None})
        self.assertEqual(self.view()['provider_capacity'][capacity.CLUSTER]['limits'], capacity.CLUSTER_LIMITS)
        for value in (0, -1, 9, 4.0, '4', False, {}):
            with self.subTest(value=value):
                execution_lease.atomic_json(local, {key: value})
                with self.assertRaisesRegex(ValueError, key):
                    self.view()
                self.assertEqual(capacity.snapshot(self.root, capacity.DEVIN)['limits'], capacity.LIMITS)

    def test_six_worker_and_six_review_seats_across_packages_and_public_query(self):
        held=[self.start(kind,task_id='other-package' if i==3 else 'task')
              for i,kind in enumerate(['author']*6+['review']*6)]
        extra,pending,_=self.start(ready=False)
        self.until(lambda:self.queued(extra),'seventh worker')
        extra_review,_,_=self.start('review',ready=False)
        self.until(lambda:self.queued(extra_review),'seventh reviewer')
        queried=subprocess.run([sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
            'work-capacity'],capture_output=True,text=True,timeout=15)
        self.assertEqual(queried.returncode,0,queried.stderr)
        data=json.loads(queried.stdout)
        self.assertEqual(data['limits'],{'author':6,'review':6,'total':12})
        self.assertEqual(data['counts']['occupied'],{'author':6,'review':6,'total':12})
        self.assertEqual(data['counts']['queued'],{'author':1,'review':1})
        self.assertTrue(data['policy_ready'])
        tasks.mutate(self.root,'run-stop',self.actor,{'id':extra,'summary':'Cancel original isolated waiter'})
        self.until(lambda:(self.root/(extra+'.cancelled')).exists(),'original queued stop')
        pending.wait(timeout=5)
        self.release(*held[0][:2])
        self.assertFalse((self.root/(extra_review+'.native-ready')).exists(),'Idle worker seat cannot enlarge the review pool')
        self.release(*held[6][:2])
        self.until(lambda:(self.root/(extra_review+'.native-ready')).exists(),'next reviewer FIFO head')
        self.assertFalse((self.root/(extra+'.native-ready')).exists())
        self.assertTrue(tasks.read_run(self.root,extra)['stop_requested'])

    def test_full_worker_pool_does_not_block_later_reviewer(self):
        held=[self.start() for _ in range(6)]
        worker,_,_=self.start(ready=False)
        self.until(lambda:self.queued(worker),'seventh worker')
        review,_,_=self.start('review')
        self.assertEqual(self.view()['counts']['occupied'],{'author':6,'review':1,'total':7})
        self.assertFalse((self.root/(worker+'.native-ready')).exists())

    def test_six_authors_yield_for_own_reviews_and_reacquire_worker_pool(self):
        authors=[self.start(mode='controlled-wait') for _ in range(6)]
        self.until(lambda:all(tasks.read_run(self.root,a[0])['native_identity'] for a in authors),'original Session bindings')
        # Earlier turns of the same Session must yield with its current owner,
        # rather than manufacturing replacement occupied seats.
        for author,_,_ in authors:
            history,_,_=self.seed()
            with tasks.transaction(self.root) as c:
                c.execute("UPDATE work_runs SET native_identity_json=?,outcome='unknown' WHERE id=?",
                    (tasks._json(tasks.read_run(self.root,author)['native_identity']),history))
        for run,_,_ in authors:(self.root/(run+'.begin-wait')).touch()
        self.until(lambda:len(self.view()['waiting_review'])==6,'six protected controlled waits')
        self.assertEqual(self.view()['counts']['occupied']['total'],0)
        for run,_,_ in authors:
            self.assertEqual(execution_lease.observe_run(self.root,tasks.read_run(self.root,run))['state'],'active')
        reviews=[self.start('review') for _ in range(6)]
        self.assertEqual(self.view()['counts']['occupied'],{'author':0,'review':6,'total':6})
        for run,_,_ in authors:(self.root/(run+'.review-done')).touch()
        self.until(lambda:all((self.root/(a[0]+'.reacquired')).exists() for a in authors),'all own reviews returned')
        self.assertEqual(self.view()['counts']['occupied'],{'author':6,'review':6,'total':12})
        for review,process,_ in reviews:self.release(review,process)
        for author,process,_ in authors:self.release(author,process)

    def test_wait_marker_without_lease_proof_or_live_manager_cannot_free_native_owner(self):
        run,manager,home=self.start(mode='controlled-wait')
        (self.root/(run+'.begin-wait')).touch()
        self.until(lambda:len(self.view()['waiting_review'])==1,'verified controlled wait')
        path=execution_lease.metadata_path(home,run);meta=json.loads(path.read_bytes())
        self.assertEqual(self.view()['counts']['occupied']['total'],0)
        changed={k:v for k,v in meta.items() if k!='capacity_wait'}
        execution_lease.atomic_json(path,changed)
        self.assertEqual(self.view()['counts']['occupied']['total'],1)
        execution_lease.atomic_json(path,meta)
        manager.kill();manager.wait(timeout=5);self.managers.remove(manager)
        self.assertEqual(self.view()['counts']['occupied']['total'],1)
        self.assertEqual(execution_lease.observe_run(self.root,tasks.read_run(self.root,run))['state'],'active')

    def test_retire_review_wait_requires_exit_of_manager_writer_and_tools(self):
        import dsh_capacity_handoff as handoff
        dsh_home = self.home / 'native-writers'
        config = json.loads(self.config_path.read_bytes())
        config['hosts']['fixture-dsh'] = {'adapter': 'dsh-headless', 'dsh_home': str(dsh_home)}
        self.config_path.write_text(json.dumps(config))
        tasks.mutate(self.root, 'grant-role', self.actor, {'id': 'maintainer', 'actor': self.actor,
                     'org_role': 'maintainer', 'evidence_ref': self.evidence})
        run_id, manager, home = self.start(mode='controlled-wait')
        (self.root / (run_id + '.begin-wait')).touch()
        self.until(lambda: self.view()['waiting_review'], 'original controlled wait')
        path = execution_lease.metadata_path(home, run_id)
        meta = json.loads(path.read_bytes())
        source = self.evidence['path']
        with capacity._lock(self.root):
            queue = capacity._queue(self.root)
            queue.update(policy=capacity.PREVIOUS_POLICY, admission_policy=capacity.POLICY)
            queue['entries'][0].update(policy=capacity.PREVIOUS_POLICY, phase='queued')
            queue['entries'][0].pop('admission_policy')
            execution_lease.atomic_json(capacity._paths(self.root)[0], queue)
        self.assertEqual(handoff.retire_exited_waits(self.root, source, dry_run=True)['exited_waits'], [])
        tasks.mutate(self.root, 'run-stop', self.actor, {'id': run_id, 'summary': 'Original test stop'})
        manager.kill(); manager.wait(timeout=5); self.managers.remove(manager)
        self.assertEqual(handoff.retire_exited_waits(self.root, source, dry_run=True)['exited_waits'], [])
        (self.root / (run_id + '.release')).touch()
        self.until(lambda: execution_lease.execution_observation(path)['state'] == 'exited', 'native group exit')
        lock = dsh_home / 'sessions' / 'cwd-fixture' / meta['native_identity']['id'] / 'session.lock'
        lock.parent.mkdir(parents=True)
        with lock.open('w') as writer:
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(handoff.retire_exited_waits(self.root, source)['retired'], [])
        tool = subprocess.Popen([sys.executable, str(DRIVER), 'child', str(self.root), run_id + '.tool'],
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.native_handles.append(tool)
        path_data = {**meta, 'tools': {'known': {'phase': 'spawned', 'process': execution_lease.process_identity(tool.pid)}}}
        execution_lease.atomic_json(path, path_data)
        self.assertEqual(handoff.retire_exited_waits(self.root, source)['retired'], [])
        self.release(run_id + '.tool', tool)
        execution_lease.atomic_json(path, {**meta, 'tools': {'unobserved': {'phase': 'launch_intent'}}})
        self.assertEqual(handoff.retire_exited_waits(self.root, source)['retired'], [])
        execution_lease.atomic_json(path, meta)
        with tasks.transaction(self.root) as c:
            c.execute("UPDATE work_runs SET outcome='unknown' WHERE id=?", (run_id,))
        before = tasks.read_run(self.root, run_id)
        dry = handoff.retire_exited_waits(self.root, source, dry_run=True)
        self.assertEqual([e['run_id'] for e in dry['exited_waits']], [run_id])
        self.assertEqual(dry['retired'], [])
        self.assertEqual(len(capacity._queue(self.root)['entries']), 1)
        after = handoff.retire_exited_waits(self.root, source)
        self.assertEqual(after['retired'], [run_id])
        self.assertEqual(after['protocol_policy'], capacity.POLICY)
        self.assertEqual(handoff.retire_exited_waits(self.root, source)['retired'], [])
        retained = tasks.read_run(self.root, run_id)
        for key in ('outcome', 'stop_requested', 'native_identity', 'latest_receipt'):
            self.assertEqual(retained[key], before[key])
        self.assertEqual(retained['events'][-1]['payload']['reason'], 'review_wait_execution_exited')
        self.assertEqual(json.loads(path.read_bytes()), meta)

    def test_fifo_and_cancelled_head_does_not_block_later_original_request(self):
        held = [self.start() for _ in range(6)]
        first, first_process, _ = self.start(ready=False)
        self.until(lambda: self.queued(first), 'first queue ticket')
        second, second_process, _ = self.start(ready=False)
        self.until(lambda: self.queued(second), 'second queue ticket')
        self.release(held[0][0], held[0][1])
        self.until(lambda: (self.root / (first + '.native-ready')).exists(), 'FIFO head')
        self.assertFalse((self.root / (second + '.native-ready')).exists())
        self.release(first, first_process)
        self.until(lambda: (self.root / (second + '.native-ready')).exists(), 'same second ticket')
        phases = [e['payload']['phase'] for e in tasks.read_run(self.root, second)['events'] if e['kind'] == 'capacity']
        self.assertEqual(phases, ['queued', 'admitted'])

    def test_queued_original_run_is_readable_before_native_identity_and_on_resume(self):
        from agent_runtime import Runtime
        from scientific_review.author_tools import ReviewService
        import run_worker
        held=[self.start('review') for _ in range(6)]
        pending,_,home=self.start('review',ready=False)
        self.until(lambda:self.queued(pending),'third review waiting')
        run=tasks.read_run(self.root,pending)
        request=tasks.read_request(self.root,run['request_id'])
        worker=Runtime(self.root,adapter_factory=lambda *args: self.fail('Queued run must not read or execute a native turn'))
        result=run_worker._program_read(self.root,worker,request,run)
        self.assertEqual(result['execution_state'],'queued')
        self.assertIsNone(result['native_identity'])
        self.assertEqual(result['capacity']['waiting_reason'],'review_capacity')
        service=ReviewService(worker,tasks.read_request(self.root,'request'),{},'unused',home,lambda:None)
        self.assertEqual(service.result({'review_id':request['id']})['state'],'queued')
        queried=subprocess.run([sys.executable,str(REPO/'bin/agent_runtime.py'),'--root',str(self.root),
            'readresult','--run-id',pending],capture_output=True,text=True,timeout=15)
        self.assertEqual(queried.returncode,0,queried.stderr)
        self.assertEqual(json.loads(queried.stdout)['execution_state'],'queued')
        # A resume waiting for a seat must not read its previous turn as this result.
        native={'host':'deepseek_harness','kind':'session','id':'session-original',
                'instance':'session-original','cwd':str(self.root),'turn_id':'1'}
        with tasks.transaction(self.root) as c:
            c.execute('UPDATE work_runs SET native_identity_json=? WHERE id=?',(tasks._json(native),pending))
        result=run_worker._program_read(self.root,worker,request,tasks.read_run(self.root,pending))
        self.assertEqual(result['execution_state'],'queued')
        self.assertEqual(result['native_identity'],native)
        self.assertEqual(tasks.read_run(self.root,pending)['outcome'],'intent')
        self.assertFalse((self.root/(pending+'.native-ready')).exists())

    def test_unobserved_launch_without_ticket_is_not_reported_as_queued(self):
        from agent_runtime import Runtime
        run,_,home=self.seed('review')
        result=Runtime(self.root).readresult(run_id=run,role='scientific_reviewer',config_path=None,evidence_home=str(home))
        self.assertEqual(result['execution_state'],'launch_unresolved')
        self.assertFalse(result['replay_allowed'])
        self.assertNotIn('capacity',result)
        self.assertEqual(tasks.read_run(self.root,run)['outcome'],'intent')

    def test_other_hosts_do_not_depend_on_dsh_queue_readability(self):
        capacity._paths(self.root)[0].write_text('broken DSH-only queue fixture')
        for host in ('codex','claude_code','devin'):
            self.assertIsNone(capacity.waiting_run(self.root,{'id':'other-run','target_host':host}))

    def test_parent_exit_keeps_native_child_and_start_crash_window_reserved(self):
        held = [self.start(mode='crash-window' if i == 0 else 'manager') for i in range(6)]
        original, manager, _ = held[0]
        manager.kill(); manager.wait(timeout=5)
        self.managers.remove(manager)
        later, _, _ = self.start(ready=False)
        self.until(lambda: self.queued(later), 'wait behind surviving native process')
        self.assertFalse((self.root / (later + '.native-ready')).exists())
        self.assertEqual(self.view()['counts']['occupied']['author'], 6)
        (self.root / (original + '.release')).touch()
        self.until(lambda: (self.root / (later + '.native-ready')).exists(), 'released orphan reservation')

    def test_first_session_binding_does_not_count_execution_and_reservation_twice(self):
        run_id,_,_=self.start()
        native={'host':'deepseek_harness','kind':'session','id':'session-first-bound',
                'instance':'session-first-bound','cwd':str(self.root),'turn_id':'1'}
        with tasks.transaction(self.root) as c:
            c.execute('UPDATE work_runs SET native_identity_json=? WHERE id=?',(tasks._json(native),run_id))
        capacity._paths(self.root)[2].unlink(missing_ok=True)  # Discard only the isolated derived cache.
        view=self.view()
        self.assertEqual(view['counts']['occupied'],{'author':1,'review':0,'total':1})
        self.assertEqual([row['run_id'] for row in view['active']],[run_id])

    def test_native_exit_and_detached_tool_keep_slot_after_manager_exit(self):
        held = [self.start() for _ in range(5)]
        original, manager, _ = self.start(mode='detached-tool')
        manager.wait(timeout=15)
        self.until(lambda: (self.root / (original + '.tool.native-ready')).exists(), 'detached test tool')
        later, _, _ = self.start(ready=False)
        self.until(lambda: self.queued(later), 'tool still owns sixth slot')
        self.assertEqual(self.view()['counts']['occupied']['author'], 6)
        (self.root / (original + '.tool.release')).touch()
        self.until(lambda: (self.root / (later + '.native-ready')).exists(), 'tool natural exit')

    def test_dead_waiting_manager_is_abandoned_without_auto_start(self):
        held = [self.start() for _ in range(6)]
        dead, process, _ = self.start(ready=False)
        self.until(lambda: self.queued(dead), 'stale test waiter')
        process.kill(); process.wait(timeout=5);self.managers.remove(process)
        next_id, _, _ = self.start(ready=False)
        self.until(lambda: self.queued(next_id), 'next waiter')
        self.release(held[0][0], held[0][1])
        self.until(lambda: (self.root / (next_id + '.native-ready')).exists(), 'next after abandoned')
        self.assertFalse((self.root / (dead + '.native-ready')).exists())
        self.assertTrue(any(e['kind'] == 'capacity' and e['payload']['phase'] == 'abandoned'
                            for e in tasks.read_run(self.root, dead)['events']))

    def test_ended_unknown_run_is_not_a_slot_and_live_old_intent_is(self):
        run_id, request_id, home = self.seed()
        with tasks.transaction(self.root) as c:
            c.execute("UPDATE work_runs SET outcome='unknown' WHERE id=?", (run_id,))
        self.assertEqual(self.view()['counts']['occupied']['total'], 0)
        request = tasks.read_request(self.root, request_id)
        with execution_lease.ExecutionLease(self.root, request, home, run_id) as lease:
            lease.intent()
            self.assertEqual(self.view()['counts']['occupied']['author'], 1)
            lease.settled()
        self.assertEqual(self.view()['counts']['occupied']['total'], 0)

    def test_capacity_rejects_reused_groups_and_rechecks_a_child_missing_from_the_os_sample(self):
        run_id, request_id, home = self.seed('review')
        manager = {'pid':401,'pgid':401,'ppid':1,'start':'Wed Nov 18 01:00:00 2026','boot':'same-boot'}
        child = {'pid':402,'pgid':402,'ppid':401,'start':'Wed Nov 18 01:01:00 2026','boot':'same-boot'}
        path = execution_lease.metadata_path(home, run_id)
        path.parent.mkdir(parents=True)
        metadata = {'run_id':run_id, 'request_id':request_id, 'child':child, 'manager':manager, 'phase':'settled'}
        execution_lease.atomic_json(path, metadata)
        replacement = {**child, 'ppid':1, 'start':'Wed Nov 18 01:02:00 2026'}
        with patch.object(execution_lease, 'boot_identity', return_value='same-boot'), \
             patch.object(execution_lease, '_process_markers', return_value={}), \
             patch.object(capacity, '_processes', return_value={402:replacement}):
            self.assertEqual(self.view()['counts']['occupied']['review'], 0)
        execution_lease.atomic_json(path, {**metadata, 'phase':'spawned'})
        with patch.object(execution_lease, 'boot_identity', return_value='same-boot'), \
             patch.object(execution_lease, '_process_markers', return_value={}), \
             patch.object(capacity, '_processes', return_value={401:manager}), \
             patch.object(execution_lease, 'original_group', return_value={'state':'active'}) as observe:
            self.assertEqual(self.view()['counts']['occupied']['review'], 1)
            observe.assert_called_once_with(child)
    def test_original_native_writer_counts_without_manager_metadata_or_terminal(self):
        config=json.loads(self.config_path.read_text())
        config['hosts']['dsh']={'adapter':'dsh-headless','dsh_home':str(self.home)}
        self.config_path.write_text(json.dumps(config))
        run_id,_,_=self.seed()
        native={'host':'deepseek_harness','kind':'session','id':'session-legacy-writer',
                'instance':'session-legacy-writer','cwd':str(self.root),'turn_id':'1'}
        with tasks.transaction(self.root) as c:
            c.execute("UPDATE work_runs SET outcome='unknown',native_identity_json=? WHERE id=?",(tasks._json(native),run_id))
        lock=self.home/'sessions/project/session-legacy-writer/session.lock'
        lock.parent.mkdir(parents=True);lock.touch()
        with lock.open('r') as held:
            fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertEqual(self.view()['counts']['occupied']['total'],1)
        self.assertEqual(self.view()['counts']['occupied']['total'],0)

    def test_multiprocess_shared_readers_do_not_become_writers_or_duplicate_sessions(self):
        config=json.loads(self.config_path.read_text())
        config['hosts']['dsh']={'adapter':'dsh-headless','dsh_home':str(self.home)}
        self.config_path.write_text(json.dumps(config))
        native={'host':'deepseek_harness','kind':'session','id':'session-shared-readers',
            'instance':'session-shared-readers','cwd':str(self.root),'turn_id':'1'}
        for _ in range(4):
            run,_,_=self.seed()
            with tasks.transaction(self.root) as c:
                c.execute("UPDATE work_runs SET outcome='unknown',native_identity_json=? WHERE id=?",(tasks._json(native),run))
        lock=self.home/'sessions/project/session-shared-readers/session.lock'
        lock.parent.mkdir(parents=True);lock.touch()
        script='import fcntl,sys;f=open(sys.argv[1]);fcntl.flock(f,fcntl.LOCK_SH);print("ready",flush=True);sys.stdin.read(1)'
        readers=[subprocess.Popen([sys.executable,'-c',script,str(lock)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) for _ in range(4)]
        try:
            for reader in readers:self.assertEqual(reader.stdout.readline().strip(),'ready')
            for _ in range(3):self.assertEqual(self.view()['counts']['occupied']['total'],0)
        finally:
            for reader in readers:reader.communicate('x',timeout=5)
        with lock.open() as writer:
            fcntl.flock(writer,fcntl.LOCK_EX|fcntl.LOCK_NB)
            view=self.view();self.assertEqual(view['counts']['occupied']['total'],1)
            self.assertEqual(view['occupancy_counts']['unknown_reservation']['author'],1)

    def test_unverified_writer_ownership_is_a_distinct_reservation(self):
        observed={'processes':[],'boot':'test-boot','at':1,'attribution_issues':[],
            'occupied':[{'run_id':'unknown','native_session':'same','kind':'author','reason':'native_writer_ownership_unverified'}]}
        active,counts,_=capacity._effective({'entries':[]},observed)
        self.assertEqual(counts['total'],1)
        self.assertEqual(active[0]['occupancy'],'unknown_reservation')

    def test_legacy_review_occupancy_obeys_its_pool_without_consuming_worker_seats(self):
        # Old managers already executing before admission existed: no queue tickets.
        legacy = []
        for _ in range(6):
            run_id, _, home = self.seed('review')
            process = subprocess.Popen([sys.executable, str(DRIVER), 'child', str(self.root), run_id],
                env={**os.environ, 'HTAM_DSH_CAPACITY_ROOT':str(self.root), 'HTAM_DSH_CAPACITY_RUN_ID':run_id},
                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.native_pids.append(process.pid)
            self.native_handles.append(process)
            execution_lease.atomic_json(execution_lease.metadata_path(home, run_id),
                {'phase': 'spawned', 'run_id': run_id, 'child': execution_lease.process_identity(process.pid)})
            legacy.append((run_id, process))
        author, _, _ = self.start()
        queued_review, _, _ = self.start('review', ready=False)
        self.until(lambda: self.queued(queued_review), 'review over its old limit')
        self.assertEqual(self.view()['counts']['occupied'], {'author': 1, 'review': 6, 'total': 7})
        self.release(*legacy[0])
        self.until(lambda: (self.root / (queued_review + '.native-ready')).exists(), 'natural review降载')

    def test_review_fifo(self):
        held = [self.start('review') for _ in range(6)]
        first, first_process, _ = self.start('review', ready=False)
        self.until(lambda: self.queued(first), 'first independent review')
        second, _, _ = self.start('review', ready=False)
        self.until(lambda: self.queued(second), 'second independent review')
        self.release(held[0][0], held[0][1])
        self.until(lambda: (self.root / (first + '.native-ready')).exists(), 'first review FIFO')
        self.assertFalse((self.root / (second + '.native-ready')).exists())
        self.release(first, first_process)
        self.until(lambda: (self.root / (second + '.native-ready')).exists(), 'second review FIFO')

    def test_legacy_worker_excess_drains_naturally_and_does_not_block_free_review_pool(self):
        legacy = []
        for kind in ['author'] * 7 + ['review'] * 2:
            run_id, _, home = self.seed(kind)
            process = subprocess.Popen([sys.executable, str(DRIVER), 'child', str(self.root), run_id],
                env={**os.environ, 'HTAM_DSH_CAPACITY_ROOT':str(self.root), 'HTAM_DSH_CAPACITY_RUN_ID':run_id},
                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.native_handles.append(process);self.native_pids.append(process.pid)
            execution_lease.atomic_json(execution_lease.metadata_path(home, run_id),
                {'phase':'spawned', 'run_id':run_id, 'child':execution_lease.process_identity(process.pid)})
            legacy.append((run_id, process))
        pending, _, _ = self.start(ready=False)
        self.until(lambda: self.queued(pending), 'old nine executions')
        self.assertEqual(self.view()['counts']['occupied']['total'], 9)
        self.start('review')
        self.assertEqual(self.view()['counts']['occupied']['review'],3)
        self.start('review');self.start('review')
        review,_,_=self.start('review',ready=False)
        self.until(lambda:self.queued(review),'review waits at total twelve despite its free role seat')
        self.assertEqual(self.view()['counts']['occupied']['total'],12)
        self.assertEqual(next(e for e in self.view()['waiting'] if e['run_id']==review)['waiting_reason'],
                         'workspace_total_capacity')
        self.release(*legacy[0])
        self.until(lambda:(self.root/(review+'.native-ready')).exists(),'review uses naturally freed total seat')
        self.assertFalse((self.root / (pending + '.native-ready')).exists(), 'Six existing workers still fill their own pool')
        self.release(*legacy[1])
        self.until(lambda: (self.root / (pending + '.native-ready')).exists(), 'natural total capacity return')

    def test_real_observation_unknown_waits_and_can_cancel_without_failure(self):
        run_id, request_id, home = self.seed()
        failures = []
        def guard():
            if tasks.read_run(self.root, run_id)['stop_requested']:
                raise StopRequested('Explicit isolated cancellation', run_id)
        with execution_lease.ExecutionLease(self.root, tasks.read_request(self.root, request_id), home, run_id) as lease:
            lease.intent()
            def wait():
                try:
                    with capacity.Capacity(self.root, lease, 'author', self.actor).admit(guard):
                        failures.append('Capacity must not be guessed from an unavailable OS observation')
                except StopRequested:
                    pass
                except Exception as exc:
                    failures.append(repr(exc))
            with patch.object(capacity, '_observe', side_effect=OSError('OS observation unavailable')):
                thread = threading.Thread(target=wait)
                thread.start()
                self.until(lambda: len(capacity._queue(self.root)['entries']) == 1, 'unknown capacity waiter')
                view = self.view()
                self.assertIsNone(view['counts']['occupied'])
                self.assertEqual(view['waiting'][0]['waiting_reason'], 'execution_ownership_unavailable')
                self.assertEqual(tasks.read_run(self.root, run_id)['outcome'], 'intent')
                tasks.mutate(self.root, 'run-stop', self.actor, {'id': run_id, 'summary': 'Stop waiting'})
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(failures, [])

    def test_duplicate_capacity_call_does_not_remove_original_ticket(self):
        run_id, request_id, home = self.seed()
        with execution_lease.ExecutionLease(self.root, tasks.read_request(self.root, request_id), home, run_id) as lease:
            lease.intent()
            with capacity.Capacity(self.root, lease, 'author', self.actor).admit(lambda: None):
                with self.assertRaisesRegex(ValueError, 'already owns'):
                    with capacity.Capacity(self.root, lease, 'author', self.actor).admit(lambda: None):
                        self.fail('Duplicate original ticket admitted')
                self.assertEqual([e['run_id'] for e in capacity._queue(self.root)['entries']], [run_id])


class EntrypointTests(unittest.TestCase):
    ref = fixture.RuntimeTests.ref
    seed = CapacityTests.seed
    start = CapacityTests.start
    until = CapacityTests.until
    view = CapacityTests.view
    queued = CapacityTests.queued
    release = CapacityTests.release
    stop_test_processes = CapacityTests.stop_test_processes
    _stream = dsh_fixture.DeepSeekProgramTests._stream
    _dispatch = dsh_fixture.DeepSeekProgramTests._dispatch

    def create_request(self, **changes):
        if changes:
            return fixture.RuntimeTests.create_request(self, **changes)
        return dsh_fixture.DeepSeekProgramTests.create_request(self)

    def setUp(self):
        dsh_fixture.DeepSeekProgramTests.setUp(self)
        self.managers, self.native_pids, self.native_handles, self.number = [], [], [], 0
        self.addCleanup(self.stop_test_processes)

    def test_bare_dispatch_defers_busy_capacity_accounting_and_launches_once(self):
        self._stream(final='Original assignment started after the writer released.')
        command = [str(REPO/'bin/harness.py'), '--root', str(self.root), 'work-dispatch',
                   '--request', 'request', '--config', str(self.config_path), '--execute']
        env = {**os.environ, 'PATH': '/usr/bin:/bin:'+os.environ.get('PATH', '')}

        def intent_registered():
            with contextlib.closing(tasks._connect(self.root, True)) as c:
                return c.execute("SELECT 1 FROM work_runs WHERE request_id='request'").fetchone()

        def pending_admission():
            return any(capacity._read(path, {}).get('payload', {}).get('phase')=='admitted'
                       for path in capacity._accounting_home(self.root, capacity.DSH).glob('*.json'))

        with contextlib.ExitStack() as writer:
            with capacity._lock(self.root):
                process = subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                self.managers.append(process)
                self.until(intent_registered,'bare entry recorded its original launch intent')
                writer.enter_context(tasks.transaction(self.root))
            self.until(pending_admission,'original admission accounting was deferred under SQLite contention')
            self.assertFalse(self.argv_log.exists())
        output,error = process.communicate(timeout=20)
        self.assertEqual(process.returncode,0,error)
        result = json.loads(output)
        self.assertEqual(result['outcome'],'succeeded',result)
        self.assertEqual(len(self.argv_log.read_text().splitlines()),1)
        phases = [e['payload']['phase'] for e in tasks.read_run(self.root,result['run_id'])['events']
                  if e['kind']=='capacity']
        self.assertEqual(phases,['queued','admitted','released'])
        from harness_package import launch_spec
        run = tasks.read_run(self.root,result['run_id'])
        path = execution_lease.metadata_path(launch_spec(self.root,run)['evidence_home'],run['id'])
        metadata = json.loads(path.read_bytes())
        self.assertEqual(metadata['native_launch']['state'],'spawned')
        self.assertGreater(metadata['child']['pid'],0)

    def _initial_cancelled_fixture(self, name, phases, *, child=None, tools=None, archive=False, observation=None):
        import agent_runtime

        request_id,run_id = 'request-'+name,'program:'+name
        self.create_request(id=request_id,required_scope=[])
        worker = agent_runtime.Runtime(self.root)
        home = self.home/name
        launch = worker._launch_ref(home,run_id,request_id,None,str(self.root))
        tasks.mutate(self.root,'run-intent',self.actor,{'id':run_id,'request_id':request_id,
            'config_ref':self.ref(self.config_path),'input_refs':[self.input_ref,launch],
            'target_host':capacity.DSH,'operation':'start'})
        manager = subprocess.Popen(['/bin/sleep','30'],start_new_session=True)
        self.managers.append(manager)
        recorded_manager = execution_lease.process_identity(manager.pid)
        manager.terminate()
        manager.wait(timeout=5)
        path = execution_lease.metadata_path(home,run_id)
        execution_lease.atomic_json(path,{'phase':'launch_intent','run_id':run_id,'request_id':request_id,
            'chain':request_id,'manager':recorded_manager,**({'child':child} if child else {}),
            **({'tools':tools} if tools else {})})
        execution_lease.atomic_json(capacity._paths(self.root)[0],capacity._queue(self.root))
        prior = worker._write(home,run_id,{'schema':agent_runtime.OBSERVATION_SCHEMA,'source':'adapter_exception',
            'host':'dsh-headless','operation':'start','run_id':run_id,'request_id':request_id,
            'config_sha256':self.ref(self.config_path)['sha256'],'observed_at':tasks._now(),
            'error_type':'AttributeError','detail':"module 'sqlite3' has no attribute 'SQLITE_BUSY'",
            'outcome':'unknown',**({'observation':observation} if observation else {})})
        tasks.mutate(self.root,'run-outcome',self.actor,{'id':run_id,'outcome':'unknown','receipt':prior,
            'summary':'Original first startup unresolved'})
        for phase in phases:
            tasks.mutate(self.root,'run-capacity',self.actor,{'id':run_id,'phase':phase,
                'kind':'author','sequence':9,'queue_source':str(capacity._paths(self.root)[0])})
        if archive:
            dispatch = path.parent/'delivery'/'operation-original'/'dispatch.json'
            execution_lease.atomic_json(dispatch,{'operation':'dataset process save','dispatch':'possibly_sent'})
        return request_id,run_id,prior,path.parent

    def _public_initial_read(self, request_id, run_id, *, recover=False):
        command = [sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root)]
        command += (['work-dispatch','--request',request_id,'--run-id',run_id,'--execute','--continue']
                    if recover else ['work-return','--run',run_id])
        reply = subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertEqual(reply.returncode,0,reply.stderr)
        return json.loads(reply.stdout)

    def test_cancelled_initial_dispatch_retains_proof_without_retrying(self):
        import agent_runtime

        for name, phases in (('queued-only',['queued','cancelled_before_start']),
                             ('admitted',['queued','admitted','cancelled_before_start'])):
            with self.subTest(name=name):
                request,run,prior,home=self._initial_cancelled_fixture(name,phases)
                raw = Path(prior['path']).read_bytes()
                value = self._public_initial_read(request,run,recover=name=='admitted')
                self.assertEqual((value['outcome'],value['execution_state']),('failed','not_started'),value)
                self.assertEqual(value['observation']['execution_observation']['capacity_phases'],phases)
                self.assertEqual(value['observation']['prior_unknown_receipt'],prior)
                self.assertFalse(value['replay_allowed'])
                resolved = tasks.read_run(self.root,run)
                self.assertFalse(agent_runtime.Runtime(self.root).confirmed_start_rejection(resolved))
                events = resolved['events']
                files = sorted(home.iterdir())
                for recover in (False,True):
                    repeated = self._public_initial_read(request,run,recover=recover)
                    self.assertEqual(repeated['receipt'],value['receipt'])
                self.assertEqual(tasks.read_run(self.root,run)['events'],events)
                self.assertEqual(sorted(home.iterdir()),files)
                self.assertEqual(Path(prior['path']).read_bytes(),raw)
        self.assertFalse(self.argv_log.exists())

    def test_initial_unknown_stays_unresolved_if_execution_or_effect_is_possible(self):
        cancelled = ['queued','admitted','cancelled_before_start']
        for name, phases, kwargs in (
                ('no-cancellation',['queued','admitted'],{}),
                ('possible-child',cancelled,{'child':{'pid':2147483647}}),
                ('late-tool',cancelled,{'tools':{'operation':{'phase':'launch_intent'}}}),
                ('prompt-submitted',cancelled,{'observation':{'prompt_submitted':True}}),
                ('possible-write',cancelled,{'archive':True})):
            with self.subTest(name=name):
                request,run,prior,home=self._initial_cancelled_fixture(name,phases,**kwargs)
                events = tasks.read_run(self.root,run)['events']
                files = {p:p.read_bytes() for p in home.rglob('*') if p.is_file()}
                for recover in (False,True):
                    value = self._public_initial_read(request,run,recover=recover)
                    self.assertEqual(value['outcome'],'unknown',value)
                    self.assertEqual(value['receipt'],prior)
                    self.assertFalse(value['replay_allowed'])
                self.assertEqual(tasks.read_run(self.root,run)['events'],events)
                self.assertEqual({p:p.read_bytes() for p in home.rglob('*') if p.is_file()},files)
        self.assertFalse(self.argv_log.exists())

    def test_initial_proof_waits_for_sqlite_and_preserves_the_original_stop(self):
        request,run,prior,home = self._initial_cancelled_fixture('stopped-writer',
            ['queued','cancelled_before_start'])
        tasks.mutate(self.root,'run-stop',self.actor,{'id':run,'summary':'Original user stopped this run.'})
        with tasks.transaction(self.root):
            deferred = self._public_initial_read(request,run)
            self.assertEqual(deferred['outcome'],'unknown')
            self.assertEqual(deferred['receipt'],prior)
            self.assertFalse(list(home.glob('runtime-prespawn-*.json')))
        refused = self._public_initial_read(request,run,recover=True)
        self.assertEqual((refused['outcome'],refused['execution_state']),('failed','not_started'))
        self.assertTrue(refused['stop_requested'])
        self.assertFalse(refused['replay_allowed'])
        self.assertFalse(self.argv_log.exists())

    def test_partial_first_launch_fact_never_falls_back_to_the_historical_queue(self):
        request, run, prior, home = self._initial_cancelled_fixture('partial-fact',['queued','cancelled_before_start'])
        path = home/'execution.json'
        metadata = json.loads(path.read_bytes())
        metadata['native_launch'] = {'state':'not_started','reason':'creation_rejected'}
        execution_lease.atomic_json(path, metadata)
        for recover in (False,True):
            result = self._public_initial_read(request,run,recover=recover)
            self.assertEqual((result['outcome'],result['execution_state']),('unknown','launch_unresolved'),result)
            self.assertEqual(result['receipt'],prior)
            self.assertFalse(result['replay_allowed'])
        self.assertFalse(self.argv_log.exists())

    def _first_spawn_fault(self, mode, expected_exit):
        from harness_package import launch_spec
        from run_worker import _selected_run

        request = 'request'
        driver = r'''
import errno
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import dsh_headless
import execution_lease
import harness
import harness_tasks as tasks

mode, root, request, config = sys.argv[1:]
real_popen = subprocess.Popen
real_write = execution_lease.atomic_json
real_spawned = execution_lease.ExecutionLease.spawned
real_refused = execution_lease.ExecutionLease.spawn_refused
real_controlled = dsh_headless.DeepSeekAdapter._spawn_controlled

class Transport:
    def __getattr__(self, name):
        return getattr(subprocess, name)

    def Popen(self, command, **kwargs):
        if mode == 'before-popen':
            os._exit(71)
        if mode == 'os-rejection':
            return real_popen([str(Path(root)/'missing-real-executable')], **kwargs)
        child = real_popen(command, **kwargs)
        if mode == 'after-popen':
            os._exit(72)
        return child

def persist(path, value):
    if mode == 'marker-write-failure' and (value.get('native_launch') or {}).get('state') == 'about_to_spawn':
        raise OSError(errno.EIO, 'isolated durable marker write failed')
    return real_write(path, value)

def spawned(self, child):
    real_spawned(self, child)
    if mode == 'after-spawn-record':
        os._exit(73)

def refused(self, reason, **details):
    real_refused(self, reason, **details)
    if mode == 'os-rejection' and reason == 'creation_rejected':
        os._exit(74)

def controlled(self, *args):
    if mode == 'post-admission-stop':
        run_id = self.config['task_run_id']
        tasks.mutate(root, 'run-stop', tasks.verified_actor(root), {'id':run_id,'summary':'Isolated original stop'})
    return real_controlled(self, *args)

@contextmanager
def bad_admission(*args, **kwargs):
    raise ValueError('isolated generic failure before a native call')
    yield

dsh_headless.subprocess = Transport()
execution_lease.atomic_json = persist
execution_lease.ExecutionLease.spawned = spawned
execution_lease.ExecutionLease.spawn_refused = refused
dsh_headless.DeepSeekAdapter._spawn_controlled = controlled
if mode == 'generic-admission-error':
    tasks.dispatch_admission = bad_admission
harness.main(['--root',root,'work-dispatch','--request',request,'--config',config,'--execute'])
'''
        env={**os.environ,'PYTHONPATH':str(REPO/'bin')}
        completed = subprocess.run([sys.executable,'-c',driver,mode,str(self.root),request,str(self.config_path)],
            env=env,capture_output=True,text=True,timeout=25)
        self.assertEqual(completed.returncode,expected_exit,completed.stderr or completed.stdout)
        run = _selected_run(self.root,request)
        self.assertIsNotNone(run, completed.stderr)
        run = tasks.read_run(self.root,run['id'])
        path = execution_lease.metadata_path(launch_spec(self.root,run)['evidence_home'],run['id'])
        return request, run, path

    def test_first_native_launch_faults_preserve_the_last_proven_boundary(self):
        for mode, code, expected, children in (
                ('marker-write-failure',1,'pending',0), ('generic-admission-error',1,'pending',0),
                ('before-popen',71,'about_to_spawn',0),
                ('after-popen',72,'about_to_spawn',1), ('after-spawn-record',73,'spawned',1)):
            with self.subTest(mode=mode):
                case = EntrypointTests()
                try:
                    case.setUp()
                    case._stream(final='Completed safely in the controlled test process.')
                    request, run, path = case._first_spawn_fault(mode,code)
                    recorded = json.loads(path.read_bytes())
                    self.assertEqual(recorded['native_launch']['state'], expected)
                    self.assertEqual(recorded['native_launch']['config_ref'],run['config_ref'])
                    self.assertIn(recorded['native_launch']['launch_ref'],run['input_refs'])
                    self.assertEqual(bool(recorded.get('child')),mode=='after-spawn-record')
                    if children:
                        case.until(lambda:case.argv_log.exists(),'controlled child started at the original boundary')
                    before = tasks.read_run(case.root,run['id'])
                    for recovery in (False,True,False):
                        result = case._public_initial_read(request,run['id'],recover=recovery)
                        self.assertEqual(result['execution_state'],'launch_unresolved',result)
                        self.assertFalse(result['replay_allowed'])
                    self.assertEqual(tasks.read_run(case.root,run['id'])['events'],before['events'])
                    self.assertEqual(json.loads(path.read_bytes()),recorded)
                    launched = len(case.argv_log.read_text().splitlines()) if case.argv_log.exists() else 0
                    self.assertEqual(launched,children)
                finally:
                    case.doCleanups()

    def test_terminal_creation_refusal_recovers_without_a_runtime_receipt(self):
        from concurrent.futures import ThreadPoolExecutor

        self._stream(final='Must never start after a proven OS refusal.')
        request, run, path = self._first_spawn_fault('os-rejection',74)
        self.assertEqual(run['outcome'],'intent')
        self.assertIsNone(run['latest_receipt'])
        proof = json.loads(path.read_bytes())['native_launch']
        self.assertEqual((proof['state'],proof['reason']),('not_started','creation_rejected'))
        with ThreadPoolExecutor(max_workers=4) as workers:
            reads = list(workers.map(lambda recover:self._public_initial_read(request,run['id'],recover=recover),
                                     (False,True,True,False)))
        eventual = self._public_initial_read(request,run['id'],recover=True)
        self.assertEqual((eventual['outcome'],eventual['execution_state']),('failed','not_started'),eventual)
        self.assertEqual(eventual['observation']['execution_observation']['native_launch'],proof)
        self.assertTrue(all(r['replay_allowed'] is False for r in reads))
        self.assertEqual(len([e for e in tasks.read_run(self.root,run['id'])['events'] if e['kind']=='failed']),1)
        self.assertFalse(self.argv_log.exists())

    def test_post_admission_stop_and_late_effect_leave_original_attempt_unreplayed(self):
        self._stream(final='Stopped before a model prompt.')
        request, run, path = self._first_spawn_fault('post-admission-stop',0)
        self.assertTrue(run['stop_requested'])
        proof = json.loads(path.read_bytes())['native_launch']
        self.assertEqual((proof['state'],proof['reason']),('not_started','stopped'))
        before=self._public_initial_read(request,run['id'],recover=True)
        self.assertEqual(before['execution_state'],'not_started')
        event_count = len(tasks.read_run(self.root,run['id'])['events'])
        dispatch = path.parent/'delivery/operation-late/dispatch.json'
        execution_lease.atomic_json(dispatch,{'schema':'htam.cli-dispatch.v1','run_id':run['id'],
            'request_id':request,'operation':'dataset process save','argv':['dataset','process','save'],'read_only':False})
        for recovery in (False,True):
            result=self._public_initial_read(request,run['id'],recover=recovery)
            self.assertEqual((result['outcome'],result['execution_state']),('unknown','launch_unresolved'),result)
            self.assertEqual(result['receipt'],before['receipt'])
            self.assertEqual(result['execution_observation']['delivery_effect']['state'],'possible_write')
            self.assertTrue(result['stop_requested'])
        self.assertEqual(len(tasks.read_run(self.root,run['id'])['events']),event_count)
        self.assertFalse(self.argv_log.exists())

    def test_same_family_dsh_reviewer_has_a_fresh_readonly_session(self):
        held = [self.start(task_id='held-package-' + str(i)) for i in range(5)]
        # The sixth worker yields and reacquires its own pool; its reviewer
        # advances in the separate reviewer pool with all original leases alive.
        dsh_fixture.DeepSeekProgramTests.test_same_family_dsh_reviewer_has_a_fresh_readonly_session(self)
        self.until(lambda: self.view()['counts']['occupied'] == {'author': 5, 'review': 0, 'total': 5},
                   'only the five held authors remain')

    def test_detached_dispatch_returns_before_native_completion_and_is_idempotent(self):
        release, ready = self.home / 'release', self.home / 'native-ready'
        stream = self._stream(final='Completed the original detached assignment.')
        stream.update(release_events=str(release), before_events_path=str(ready))
        self.state.write_text(json.dumps(stream))
        command = [sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
                   'work-dispatch','--request','request','--config',str(self.config_path),'--execute','--detach']
        first = subprocess.run(command,capture_output=True,text=True,timeout=6)
        self.assertEqual(first.returncode,0,first.stderr)
        receipt = json.loads(first.stdout)
        self.assertEqual(receipt['state'],'dispatch_pending')
        process = json.loads(Path(receipt['receipt_path']).read_bytes())['child']
        try:
            self.until(ready.exists,'detached adapter waiting for release')
            retry = subprocess.run(command,capture_output=True,text=True,timeout=6)
            self.assertEqual(retry.returncode,0,retry.stderr)
            self.assertEqual(json.loads(retry.stdout)['state'],'original_run_exists')
        finally:
            release.touch()
            self.until(lambda:execution_lease.matches(process) is False,'detached job exit',timeout=20)
        self.assertEqual(len(self.argv_log.read_text().splitlines()),1)
        self.assertEqual(json.loads(Path(receipt['stdout_path']).read_bytes())['outcome'],'succeeded')

    def test_detached_dispatch_recovers_manager_exit_before_spawn(self):
        import run_worker

        self._stream(final='Recovered the original detached assignment.')
        command = [str(REPO/'bin/harness.py'), '--root', str(self.root), 'work-dispatch', '--request', 'request',
                   '--config', str(self.config_path), '--execute', '--detach']
        crash = """
import os, runpy, sys
import dispatch_job

write = dispatch_job.atomic_json
def exit_after_receipt(path, value):
    write(path, value)
    if 'manager' in value and 'child' not in value:
        os._exit(77)

dispatch_job.atomic_json = exit_after_receipt
script = sys.argv.pop(1)
sys.argv[0] = script
runpy.run_path(script, run_name='__main__')
"""
        crashed = subprocess.run([sys.executable, '-c', crash, *command], capture_output=True, text=True, timeout=10,
            env={**os.environ, 'PYTHONPATH':str(REPO/'bin')})
        self.assertEqual(crashed.returncode, 77, crashed.stderr)
        self.assertIsNone(run_worker._selected_run(self.root, 'request'))

        retry = subprocess.run([sys.executable, *command], capture_output=True, text=True, timeout=6)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        dispatched = json.loads(retry.stdout)
        self.assertEqual(dispatched['state'], 'dispatch_pending')
        receipt = json.loads(Path(dispatched['receipt_path']).read_bytes())
        self.until(lambda: execution_lease.matches(receipt['child']) is False, 'recovered dispatch exit')
        original = run_worker._selected_run(self.root, 'request')
        self.assertIsNotNone(original)
        self.assertEqual(original['outcome'], 'succeeded')
        duplicate = subprocess.run([sys.executable, *command], capture_output=True, text=True, timeout=6)
        self.assertEqual(json.loads(duplicate.stdout)['run_id'], original['id'])
        self.assertEqual(len(self.argv_log.read_text().splitlines()), 1)

    def test_detached_dispatch_reports_unverifiable_manager_or_child(self):
        import dispatch_job

        request = tasks.read_request(self.root, 'request')
        ref = self.ref(self.config_path)
        receipt = dispatch_job._directory(self.root, request['id']) / 'dispatch.json'
        for owner in ('manager', 'child'):
            with self.subTest(owner=owner):
                saved = {'binding':{'config_ref':ref},owner:{'pid':os.getpid()}}
                execution_lease.atomic_json(receipt, saved)
                with patch.object(dispatch_job, 'matches', return_value=None), patch.object(subprocess, 'Popen') as spawn:
                    result = dispatch_job.launch(self.root, self.actor, request, ref)
                self.assertEqual(result['state'], 'dispatch_unknown')
                self.assertEqual(result['reason'], owner + '_identity_unverified')
                self.assertEqual(result['receipt_path'], str(receipt))
                self.assertEqual(json.loads(receipt.read_bytes()), saved)
                spawn.assert_not_called()

    def test_detached_dispatch_fences_delayed_child_and_preserves_claimed_execution(self):
        import dispatch_job

        request = tasks.read_request(self.root, 'request')
        ref = self.ref(self.config_path)
        directory = dispatch_job._directory(self.root, request['id'])
        receipt = directory / 'dispatch.json'
        execution_lease.atomic_json(receipt,
            {'binding':{'config_ref':ref}, 'manager':{'pid':99}, 'child':{'pid':100}, 'attempt_id':'old'})
        with (execution_lease.FileLock(self.root, ['detached-work-execution', request['id']]),
              patch.object(dispatch_job, 'matches', return_value=False),
              patch.object(subprocess, 'Popen') as spawn):
            held = dispatch_job.launch(self.root, self.actor, request, ref)
        self.assertEqual(held['state'], 'dispatch_unknown')
        self.assertEqual(held['reason'], 'execution_lock_held')
        spawn.assert_not_called()
        with (patch.object(dispatch_job, 'matches', return_value=False),
              patch.object(dispatch_job, 'process_identity', return_value={'pid':101}),
              patch.object(subprocess, 'Popen') as spawn):
            result = dispatch_job.launch(self.root, self.actor, request, ref)
        self.assertEqual(result['state'], 'dispatch_pending')
        spawn.assert_called_once()
        with patch.object(dispatch_job.run_worker, 'programmatic') as execute:
            self.assertEqual(dispatch_job.run(self.root, request['id'], 'old')['state'], 'dispatch_superseded')
            execute.assert_not_called()
        saved = json.loads(receipt.read_bytes())
        execution_lease.atomic_json(directory / 'execution.json',
            {'attempt_id':saved['attempt_id'], 'child':saved['child']})
        with patch.object(dispatch_job, 'matches', return_value=False), patch.object(subprocess, 'Popen') as spawn:
            result = dispatch_job.launch(self.root, self.actor, request, ref)
        self.assertEqual(result['state'], 'dispatch_unknown')
        self.assertEqual(result['reason'], 'execution_claimed_without_run')
        self.assertEqual(json.loads(receipt.read_bytes()), saved)
        spawn.assert_not_called()

    def test_public_dispatch_start_and_resume_each_queue_once_on_the_same_session(self):
        holders = [self.start() for _ in range(6)]
        self._stream(final='First original Session report.')
        command = [sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
                   'work-dispatch','--request','request','--config',str(self.config_path),'--execute']
        first = subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.managers.append(first)
        self.until(lambda: any(e['request_id']=='request' for e in self.view()['waiting']), 'public first dispatch')
        self.assertFalse(self.argv_log.exists(), 'Queued dispatch has not called the native CLI')
        self.release(holders[0][0],holders[0][1])
        output,error=first.communicate(timeout=20)
        self.assertEqual(first.returncode,0,error)
        original=json.loads(output)
        self.assertEqual(original['outcome'],'succeeded',original)
        holders.append(self.start())
        self._stream(turn=5,final='Continued the same original Session.')
        instructions=self.home/'original-continuation.md'
        instructions.write_text('Continue the exact original bounded task; retain all original history.')
        resumed=subprocess.Popen(command+['--instructions',str(instructions),'--run-id',original['run_id']],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.managers.append(resumed)
        self.until(lambda:any(e['request_id']=='request' for e in self.view()['waiting']), 'public resume queued')
        self.assertEqual(len(self.argv_log.read_text().splitlines()),1)
        self.release(holders[1][0],holders[1][1])
        output,error=resumed.communicate(timeout=20)
        self.assertEqual(resumed.returncode,0,error)
        continued=json.loads(output)
        self.assertEqual(continued['outcome'],'succeeded',continued)
        self.assertEqual(continued['native_identity']['id'],original['native_identity']['id'])
        launches=[json.loads(line) for line in self.argv_log.read_text().splitlines()]
        self.assertEqual(len(launches),2)
        self.assertIn('--session-id',launches[1]['argv'])

    def test_owner_continues_proven_abandoned_resume_at_original_fifo_position(self):
        profile = json.loads(self.config_path.read_bytes())
        profile['providers']['dsh']['dsh_provider'] = capacity.CLUSTER
        execution_lease.atomic_json(self.config_path, profile)
        execution_lease.atomic_json(self.root / '.control/runtime.local.json', {
            'programmatic_worker': {'path': str(self.config_path)}, 'tiangong_cluster_max_concurrency': 1})
        self._stream(final='Original Session terminal report.')
        command = [sys.executable, str(REPO/'bin/harness.py'), '--root', str(self.root),
                   'work-dispatch', '--request', 'request', '--config', str(self.config_path), '--execute']
        first = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(first.returncode, 0, first.stderr)
        initial = json.loads(first.stdout)
        self.assertEqual(initial['outcome'], 'succeeded', initial)
        with patch.dict(os.environ, {'TEST_DSH_ROUTE': capacity.CLUSTER}):
            holder = self.start()
        self._stream(turn=5, final='Same Session continued after a never-started queue transport exited.')
        instructions = self.home/'original-wire-continuation.md'
        instructions.write_text('Continue this exact original task in the original Session.')
        lost = subprocess.Popen(command + ['--instructions', str(instructions), '--run-id', initial['run_id']],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.managers.append(lost)
        self.until(lambda:any(e['request_id']=='request' for e in self.view()['waiting']), 'queued original resume')
        ticket = next(e for e in self.view()['waiting'] if e['request_id']=='request')
        run_id = ticket['run_id']
        lost.kill(); lost.communicate(timeout=5); self.managers.remove(lost)
        with patch.dict(os.environ, {'TEST_DSH_ROUTE': capacity.CLUSTER}):
            later = self.start(ready=False)
        self.until(lambda:any(e['payload'].get('phase')=='abandoned' for e in tasks.read_run(self.root,run_id)['events']),
                   'normal cleanup recorded the original unadmitted queue exit')
        before = tasks.read_run(self.root,run_id)
        read = [sys.executable, str(REPO/'bin/run_worker.py'), '--root', str(self.root),
                '--request', 'request', '--run-id', run_id, '--read-result']
        observed = subprocess.run(read, capture_output=True, text=True, timeout=15)
        self.assertEqual(observed.returncode, 0, observed.stderr)
        observation = json.loads(observed.stdout)
        self.assertEqual(observation['execution_state'], 'abandoned_before_start', observation)
        self.assertEqual(observation['sequence'], ticket['sequence'])
        self.assertEqual(observation['requested_session_id'], initial['native_identity']['id'])
        self.assertFalse(observation['replay_allowed'])
        self.assertEqual(len(self.argv_log.read_text().splitlines()), 1)
        command += ['--run-id', run_id, '--continue']
        recovered = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.managers.append(recovered)
        self.until(lambda:any(e['run_id']==run_id and e.get('provider')==capacity.CLUSTER
            and e['waiting_reason']=='provider_total_capacity' for e in self.view()['waiting']),
            'original owner recovered the earlier queue slot under the cluster ceiling')
        self.assertEqual(len(self.argv_log.read_text().splitlines()), 1)
        self.release(*holder[:2])
        output, error = recovered.communicate(timeout=20)
        self.assertEqual(recovered.returncode, 0, error)
        result = json.loads(output)
        self.assertEqual(result['outcome'], 'succeeded', result)
        self.assertEqual(result['native_identity']['id'], initial['native_identity']['id'])
        retained = tasks.read_run(self.root, run_id)
        self.assertEqual(retained['input_refs'], before['input_refs'])
        self.assertEqual(retained['config_ref'], before['config_ref'])
        self.assertEqual([e['payload']['sequence'] for e in retained['events']
                          if e['kind']=='capacity' and e['payload']['phase']=='admitted'], [ticket['sequence']])
        self.assertEqual(len([e for e in retained['events'] if e['kind']=='intent']), 1)
        self.assertEqual(len(self.argv_log.read_text().splitlines()), 2)
        self.until(lambda: (self.root / (later[0] + '.native-ready')).exists(), 'later cluster author advances')

    def test_public_queued_dispatch_stop_never_starts_a_native_session(self):
        from harness_package import launch_spec

        holders=[self.start() for _ in range(6)]
        self._stream(final='Must not run after original stop.')
        command=[sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
                 'work-dispatch','--request','request','--config',str(self.config_path),'--execute']
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.managers.append(process)
        self.until(lambda:any(e['request_id']=='request' for e in self.view()['waiting']), 'public stop candidate queued')
        entry=next(e for e in self.view()['waiting'] if e['request_id']=='request')
        tasks.mutate(self.root,'run-stop',self.actor,{'id':entry['run_id'],'summary':'Explicit original stop while queued'})
        process.communicate(timeout=8)
        self.assertFalse(self.argv_log.exists())
        run=tasks.read_run(self.root,entry['run_id'])
        self.assertTrue(run['stop_requested'])
        self.assertIsNone(run['native_identity'])
        receipt=json.loads(Path(run['latest_receipt']['path']).read_bytes())
        self.assertEqual(receipt['observation'],{'capacity_phase':'cancelled_before_start','native_started':False})
        self.assertTrue(any(e['kind']=='capacity' and e['payload']['phase']=='cancelled_before_start' for e in run['events']))
        path = execution_lease.metadata_path(launch_spec(self.root,run)['evidence_home'],run['id'])
        proof = json.loads(path.read_bytes())['native_launch']
        self.assertEqual((proof['state'],proof['reason']),('not_started','stopped'))
        observed = self._public_initial_read('request',run['id'],recover=True)
        self.assertTrue(observed['stop_requested'])
        self.assertEqual(observed['execution_state'],'not_started')

    def test_original_contract_is_rechecked_after_capacity_wait(self):
        import harness_scope
        holders=[self.start() for _ in range(6)]
        self._stream(final='Must not launch against changed original authority/acceptance.')
        process=subprocess.Popen([sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
            'work-dispatch','--request','request','--config',str(self.config_path),'--execute'],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.managers.append(process)
        self.until(lambda:any(e['request_id']=='request' for e in self.view()['waiting']), 'dispatch before contract change')
        entry=next(e for e in self.view()['waiting'] if e['request_id']=='request')
        contract=harness_scope.read_contract(self.root,'request','request')['contract']['body']
        contract['acceptance']['text']+=' New exact acceptance basis while queued.'
        path=self.home/'revised-contract.json';path.write_text(json.dumps(contract))
        harness_scope.save_contract(self.root,self.actor,'request','request',path,self.evidence['path'])
        self.release(holders[0][0],holders[0][1])
        output,error=process.communicate(timeout=15)
        self.assertEqual(json.loads(output)['outcome'],'failed',output+error)
        self.assertIn('original_dispatch_guard_rejected',json.loads(output)['diagnostic'])
        self.assertFalse(self.argv_log.exists())
        self.assertIsNone(tasks.read_run(self.root,entry['run_id'])['native_identity'])

    def test_original_public_queued_transport_reattaches_without_new_intent(self):
        self._assert_original_queued_transport_reattaches()

    def test_original_public_queued_resume_reattaches_without_new_intent_or_session(self):
        self._assert_original_queued_transport_reattaches(resume=True)

    def _assert_original_queued_transport_reattaches(self, *, resume=False):
        import dsh_capacity_handoff as handoff
        command=[sys.executable,str(REPO/'bin/harness.py'),'--root',str(self.root),
                 'work-dispatch','--request','request','--config',str(self.config_path),'--execute']
        if resume:
            self._stream(final='First original Session report.')
            first=subprocess.run(command,capture_output=True,text=True,env=os.environ.copy(),timeout=20)
            self.assertEqual(first.returncode,0,first.stderr)
            first_run=json.loads(first.stdout)
            instructions=self.home/'original-queued-continuation.md'
            instructions.write_text('Continue the exact original Session and bounded task.')
            command+=['--instructions',str(instructions),'--run-id',first_run['run_id']]
        holders=[self.start() for _ in range(6)]
        self._stream(turn=5 if resume else 4,final='Original queued run completed after explicit policy adoption.')
        process=subprocess.Popen(command,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
        self.managers.append(process)
        self.until(lambda:any(e['request_id']=='request' for e in self.view()['waiting']),'original public waiter')
        with capacity._lock(self.root):
            queue=capacity._queue(self.root);queue.pop('policy')
            entry=next(e for e in queue['entries'] if e['request_id']=='request');entry.pop('policy');entry.pop('admission_policy',None)
            before=dict(entry);original=tasks.read_run(self.root,entry['run_id'])
            execution_lease.atomic_json(capacity._paths(self.root)[0],queue)
        tasks.mutate(self.root,'grant-role',self.actor,{'id':'maintainer','actor':self.actor,
            'org_role':'maintainer','evidence_ref':self.evidence})
        actual=handoff.adopt(self.root,self.evidence['path'])
        process.communicate(timeout=5);self.managers.remove(process)
        self.assertEqual(process.returncode,-signal.SIGTERM)
        self.until(lambda:any(e['run_id']==before['run_id'] and e['phase']=='queued' and e['manager']!=before['manager']
            for e in capacity._queue(self.root)['entries']),'same run claimed by fresh transport')
        self.release(*holders[0][:2])
        self.until(lambda:tasks.read_run(self.root,before['run_id'])['outcome']!='intent','same original native start')
        self.until(lambda:tasks.read_run(self.root,before['run_id'])['outcome']=='succeeded','same original completion')
        after=tasks.read_run(self.root,before['run_id'])
        self.assertEqual(after['input_refs'],original['input_refs'])
        self.assertEqual(after['operation'],'resume' if resume else 'start')
        if resume:self.assertEqual(after['native_identity']['id'],first_run['native_identity']['id'])
        with contextlib.closing(tasks._connect(self.root,True)) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_runs WHERE request_id=?',('request',)).fetchone()[0],2 if resume else 1)
        self.assertEqual(len(self.argv_log.read_text().splitlines()),2 if resume else 1)
        self.assertEqual(actual['transports'][0]['sequence'],before['sequence'])
        self.until(lambda:execution_lease.matches(actual['reattached'][0]['manager']) is False,'handoff transport natural exit')


class HandoffTests(unittest.TestCase):
    ref=CapacityTests.ref
    create_request=CapacityTests.create_request
    setUp=CapacityTests.setUp
    seed=CapacityTests.seed
    start=CapacityTests.start
    until=CapacityTests.until
    view=CapacityTests.view
    queued=CapacityTests.queued
    release=CapacityTests.release
    stop_test_processes=CapacityTests.stop_test_processes

    def legacy_waiter(self):
        self.holders=[self.start('review') for _ in range(6)]
        original=self.start('review',ready=False)
        self.until(lambda:self.queued(original[0]),'original legacy waiter')
        with capacity._lock(self.root):
            queue=capacity._queue(self.root);queue.pop('policy')
            entry=next(e for e in queue['entries'] if e['run_id']==original[0]);entry.pop('policy');entry.pop('admission_policy',None)
            execution_lease.atomic_json(capacity._paths(self.root)[0],queue)
        tasks.mutate(self.root,'grant-role',self.actor,{'id':'maintainer','actor':self.actor,
            'org_role':'maintainer','evidence_ref':self.evidence})
        return original,dict(entry)

    def test_fenced_original_run_keeps_sequence_inputs_and_exactly_one_claim(self):
        import dsh_capacity_handoff as handoff
        original,before=self.legacy_waiter();run_id,process,home=original
        row=tasks.read_run(self.root,run_id)
        dry=handoff.adopt(self.root,self.evidence['path'],dry_run=True)
        self.assertEqual([t['run_id'] for t in dry['transports']],[run_id])
        self.assertIsNone(process.poll())
        with patch.object(handoff,'_spawn',return_value={'pid':99999999,'exists':False}):
            actual=handoff.adopt(self.root,self.evidence['path'])
        process.wait(timeout=5);self.managers.remove(process)
        self.assertEqual(process.returncode,-signal.SIGTERM)
        entry=next(e for e in capacity._queue(self.root)['entries'] if e['run_id']==run_id)
        self.assertEqual((entry['phase'],entry['sequence']),('handoff',before['sequence']))
        self.assertEqual(tasks.read_run(self.root,run_id)['input_refs'],row['input_refs'])
        self.assertIsNone(tasks.read_run(self.root,run_id)['native_identity'])
        request=tasks.read_request(self.root,row['request_id'])
        with execution_lease.ExecutionLease(self.root,request,home,run_id) as lease:
            handoff.claim(self.root,row,lease,entry['handoff_token']);lease.intent()
            with self.assertRaisesRegex(ValueError,'already claimed'):
                handoff.claim(self.root,row,lease,entry['handoff_token'])
            self.release(*self.holders[0][:2])
            with capacity.Capacity(self.root,lease,'review',self.actor,handoff=entry['handoff_token']).admit(lambda:None):
                self.assertEqual(self.view()['counts']['occupied']['total'],6)
                current=next(e for e in capacity._queue(self.root)['entries'] if e['run_id']==run_id)
                self.assertEqual(current['sequence'],before['sequence'])
            lease.settled()
        self.assertEqual(tasks.read_run(self.root,run_id)['outcome'],'intent')

    def test_stop_or_child_or_unverified_pid_refuses_before_signal(self):
        import dsh_capacity_handoff as handoff
        original,before=self.legacy_waiter();run_id,process,home=original
        path=execution_lease.metadata_path(home,run_id);meta=json.loads(path.read_bytes())
        for change in ({'child':execution_lease.process_identity(os.getpid())},
                       {'manager':{**meta['manager'],'start':'reused PID'}}):
            execution_lease.atomic_json(path,{**meta,**change})
            with self.assertRaises(ValueError),patch.object(handoff.os,'kill') as signal_call:
                handoff.adopt(self.root,self.evidence['path'])
            signal_call.assert_not_called()
        execution_lease.atomic_json(path,meta)
        tasks.mutate(self.root,'run-stop',self.actor,{'id':run_id,'summary':'Original explicit stop'})
        with self.assertRaises(ValueError),patch.object(handoff.os,'kill') as signal_call:
            handoff.adopt(self.root,self.evidence['path'])
        signal_call.assert_not_called()
        self.assertTrue(tasks.read_run(self.root,run_id)['stop_requested'])

    def test_transport_crash_after_claim_recovers_same_original_fifo(self):
        import dsh_capacity_handoff as handoff
        original,before=self.legacy_waiter();run_id,process,home=original
        with patch.object(handoff,'_spawn',return_value={'pid':99999999,'exists':False}):
            handoff.adopt(self.root,self.evidence['path'])
        process.wait(timeout=5);self.managers.remove(process)
        entry=next(e for e in capacity._queue(self.root)['entries'] if e['run_id']==run_id)
        helper=subprocess.Popen([sys.executable,str(DRIVER),'claim-wait',str(self.root),run_id,
            'review',entry['request_id'],entry['handoff_token']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.managers.append(helper)
        self.until(lambda:(self.root/(run_id+'.claim-ready')).exists(),'claimed but never admitted transport')
        helper.kill();helper.wait(timeout=5);self.managers.remove(helper)
        self.assertTrue(self.queued(run_id),'A fenced original ticket is retained after transport crash')
        with patch.object(handoff,'_spawn',return_value={'pid':99999999,'exists':False}):
            recovered=handoff.adopt(self.root,self.evidence['path'])
        self.assertEqual(recovered['reattached'][0]['run_id'],run_id)
        self.assertEqual(recovered['reattached'][0]['sequence'],before['sequence'])
        self.assertIsNone(tasks.read_run(self.root,run_id)['native_identity'])
        self.assertEqual(tasks.read_run(self.root,run_id)['outcome'],'intent')

    def test_fenced_spawn_failure_is_recoverable_and_original_stop_cancels_barrier(self):
        import dsh_capacity_handoff as handoff
        original,before=self.legacy_waiter();run_id,process,home=original
        with patch.object(handoff,'_spawn',side_effect=OSError('Isolated helper spawn failed')):
            with self.assertRaises(OSError):handoff.adopt(self.root,self.evidence['path'])
        process.wait(timeout=5);self.managers.remove(process)
        self.assertTrue(self.queued(run_id))
        with patch.object(handoff,'_spawn',return_value={'pid':99999999,'exists':False}):
            recovered=handoff.adopt(self.root,self.evidence['path'])
        self.assertEqual(recovered['reattached'][0]['sequence'],before['sequence'])
        tasks.mutate(self.root,'run-stop',self.actor,{'id':run_id,'summary':'Stop original pending handoff'})
        with patch.object(handoff,'_spawn') as spawn:
            handoff.adopt(self.root,self.evidence['path'])
        spawn.assert_not_called()
        self.assertFalse(self.queued(run_id))
        self.assertTrue(tasks.read_run(self.root,run_id)['stop_requested'])
        self.assertIsNone(tasks.read_run(self.root,run_id)['native_identity'])


if __name__ == '__main__':
    unittest.main()
