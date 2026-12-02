"""Read-only native identity, deduplication and context-epoch recovery."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import harness_context_hook as hook
import test_harness_tasks as fixtures
import test_agent_runtime as runtime_fixtures
import harness_tasks as t

BIN=Path(__file__).resolve().parents[1]/'bin'

class ContextHookTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.TaskCoreTests(methodName='runTest');self.f.setUp();self.addCleanup(self.f.tearDown)
        self.root=self.f.root
    def event(self,name='SessionStart',source='startup',**extra):return {'hook_event_name':name,'source':source,'session_id':'main','cwd':str(self.root),**extra}
    def context(self,event,env=None):return hook.emit_context(self.root,event,environment={} if env is None else env)
    def test_each_lifecycle_edge_restores_and_fifty_reads_deduplicate(self):
        for source in ('startup','resume','clear','compact','compact'):
            output=self.context(self.event(source=source))
            self.assertIn('additionalContext',output['hookSpecificOutput'])
            self.assertLessEqual(len(output['hookSpecificOutput']['additionalContext'].encode()),8192)
            for _ in range(50):self.assertEqual(self.context(self.event('PostToolUse')),{} )
            self.assertEqual(self.context(self.event('UserPromptSubmit')),{} )
    def test_stdin_identity_with_and_without_environment_is_read_only(self):
        original=(self.root/'.control/harness.sqlite').read_bytes()
        for env in ({},{'CODEX_THREAD_ID':'main'}):
            self.assertIn('task=task',self.context(self.event(source='resume'),env)['hookSpecificOutput']['additionalContext'])
        self.assertEqual((self.root/'.control/harness.sqlite').read_bytes(),original)

    def test_current_navigation_and_frozen_commitment_open_their_own_exact_bytes(self):
        plan = Path(self.f.plan['path'])
        previous = plan.read_bytes()
        initial = self.context(self.event(session_id='lead'))
        self.assertIn(self.f.plan['sha256'], initial['hookSpecificOutput']['additionalContext'])
        current = b'Current handoff with the next pending responsibility.\n'
        plan.write_bytes(current)
        code = [sys.executable, str(BIN/'harness.py'), '--root', str(self.root), 'work-show', '--id', 'task']
        page = json.loads(subprocess.check_output(code, env={**os.environ,'CODEX_THREAD_ID':'lead'}))
        self.assertEqual(page['task']['plan_ref'], self.f.plan)
        self.assertEqual(page['current_plan'], {'path':str(plan),'sha256':sha256(current).hexdigest()})
        self.assertEqual(Path(t.evidence_ref(self.root,page['current_plan'])['path']).read_bytes(),current)
        frozen=page['commitment']['frozen_ref']
        self.assertEqual(frozen['sha256'],self.f.plan['sha256'])
        self.assertEqual(Path(t.evidence_ref(self.root,frozen)['path']).read_bytes(),previous)
        card=self.context(self.event('UserPromptSubmit',session_id='lead'))['hookSpecificOutput']['additionalContext']
        self.assertIn('当前接续页：'+str(plan)+' SHA-256 '+sha256(current).hexdigest(),card)
        self.assertIn('冻结承诺：'+frozen['path']+' SHA-256 '+frozen['sha256'],card)
        self.assertEqual(self.context(self.event('UserPromptSubmit',session_id='lead')),{})
    def test_conflicting_cross_workspace_and_unbound_child_cannot_borrow_parent(self):
        self.assertEqual(self.context(self.event(),{'CODEX_THREAD_ID':'other'}),{})
        self.assertEqual(self.context(self.event(cwd=str(self.root.parent))),{})
        self.assertEqual(self.context(self.event(agent_id='unknown-child')),{})
        nav=self.context(self.event(session_id='unbound-native'))['hookSpecificOutput']['additionalContext']
        self.assertIn('work-list',nav);self.assertNotIn('task=task',nav);self.assertNotIn('--mine',nav)
        for _ in range(4):self.context(self.event(),{'CODEX_THREAD_ID':'other'})
        files=list((self.root/'.control/hook-cache/diagnostics').rglob('*.json'))
        self.assertEqual(len(files),3)
    def test_db_lock_missing_store_and_bad_json_fail_open(self):
        db=t._connect(self.root)
        db.execute('PRAGMA journal_mode=DELETE');db.execute('BEGIN EXCLUSIVE')
        try:
            started=time.monotonic()
            p=subprocess.run([sys.executable,str(BIN/'harness_context_hook.py'),'--root',str(self.root)],input=json.dumps(self.event()),
                env={k:v for k,v in os.environ.items() if k!='CODEX_THREAD_ID'},text=True,capture_output=True,timeout=2)
            self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(json.loads(p.stdout),{})
            self.assertLess(time.monotonic()-started,2)
        finally:db.rollback();db.close()
        missing=self.root/'missing';missing.mkdir()
        output=hook.emit_context(missing,{'hook_event_name':'SessionStart','source':'startup','session_id':'main','cwd':str(missing)},environment={})
        self.assertEqual(output,{});self.assertFalse((missing/'.control/harness.sqlite').exists())
    def test_real_project_handlers_use_whole_output_and_only_failure_hook_observes_errors(self):
        path = BIN.parent/'.codex/hooks.json'
        config = json.loads(path.read_bytes())
        for name in ('SessionStart','UserPromptSubmit'):
            handler=config['hooks'][name][0]['hooks'][0]
            self.assertEqual(handler['additionalContextLimit'],0);self.assertEqual(handler['timeout'],2)
            self.assertIn('harness_context_hook.py',handler['command'])
        self.assertNotIn('PostCompact',config['hooks'])
        self.assertIn('harness_hook.py',config['hooks']['PostToolUse'][0]['hooks'][0]['command'])
    def test_configured_hook_from_relocated_checkout_and_nested_directory(self):
        path = BIN.parent/'.codex/hooks.json'
        config = json.loads(path.read_bytes())
        command = config['hooks']['SessionStart'][0]['hooks'][0]['command']
        checkout = self.root/'relocated checkout'
        shutil.copytree(BIN, checkout/'bin', ignore=shutil.ignore_patterns('__pycache__'))
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
        nested = checkout/'a nested package'
        nested.mkdir()
        interpreter = checkout / '.venv/bin/python'
        interpreter.parent.mkdir(parents=True)
        interpreter.symlink_to(sys.executable)
        env = {k: v for k, v in os.environ.items() if k != 'CODEX_THREAD_ID'}
        event = self.event(cwd=str(nested), session_id='portable-lead')

        def invoke():
            result = subprocess.run(['/bin/sh', '-c', command], cwd=nested, env=env,
                input=json.dumps(event), text=True, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        self.assertEqual(invoke(), {})
        self.assertFalse((checkout/'.control/harness.sqlite').exists())
        source = checkout/'fixture-brief.md'
        source.write_text('Synthetic task for the portable project hook.')
        ref = {'path': str(source), 'sha256': sha256(source.read_bytes()).hexdigest()}
        with patch.dict(os.environ, {'CODEX_THREAD_ID':'portable-lead'}):
            actor = t.verified_actor(checkout)
            t.initialize(checkout, actor, ref, 'portable-hook')
            t.mutate(checkout, 'create', actor, {'id':'portable-task', 'owner_actor':actor, 'sponsor_actor':actor,
                'original_ref':ref, 'plan_ref':ref, 'summary':'Portable fixture task'})
        card = invoke()['hookSpecificOutput']['additionalContext']
        self.assertIn('task=portable-task', card)
        self.assertIn(str(checkout), card)
    def test_non_object_and_malformed_stdin_fail_open_without_task_writes(self):
        original=(self.root/'.control/harness.sqlite').read_bytes()
        for source in ('[]','null','true','"literal"','{bad'):
            with self.subTest(source=source):
                result=subprocess.run([sys.executable,str(BIN/'harness_context_hook.py'),'--root',str(self.root)],
                    input=source,text=True,capture_output=True,timeout=2)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(result.stdout),{})
                self.assertNotIn('Traceback',result.stderr)
        self.assertEqual((self.root/'.control/harness.sqlite').read_bytes(),original)
    def test_native_worker_role_comes_from_exact_observed_run_without_role_registration(self):
        f=runtime_fixtures.RuntimeTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        result=f.execute();native=t.read_run(f.root,result['run_id'])['native_identity']
        before=(f.root/'.control/harness.sqlite').read_bytes()
        event={'hook_event_name':'SessionStart','source':'startup','session_id':native['id'],'cwd':str(f.root)}
        value=hook.emit_context(f.root,event,environment={})
        self.assertIn('当前职责：executor',value['hookSpecificOutput']['additionalContext'])
        with t._connect(f.root,True) as c:self.assertEqual(t._roles(c,native),set())
        self.assertEqual((f.root/'.control/harness.sqlite').read_bytes(),before)

    def test_lead_drift_nudge_production_streaks_resets_neutral_and_dedup(self):
        lead_env = {'CODEX_THREAD_ID': 'lead'}
        before_db = (self.root / '.control/harness.sqlite').read_bytes()
        init = self.context(self.event(session_id='lead'), lead_env)
        self.assertIn('当前职责：task_lead', init['hookSpecificOutput']['additionalContext'])

        def post(tool_name, tool_input, *, session_id='lead', env=None, **extra):
            ev = self.event('PostToolUse', session_id=session_id, tool_name=tool_name, tool_input=tool_input, **extra)
            return self.context(ev, lead_env if env is None else env)

        # Non-task_lead (global_main) must never store drift state or emit nudges.
        main_env = {'CODEX_THREAD_ID': 'main'}
        self.context(self.event(session_id='main'), main_env)
        for i in range(6):
            out = post('Edit', {'file_path': f'workspace/runs/D-0/p{i}.json'}, session_id='main', env=main_env)
            self.assertEqual(out, {})

        # Neutral work: read-only python check, CLI validate/--dry-run/--help, heredoc example, planning/doc edits, compound shells.
        plan_path = self.f.plan['path']
        heredoc_doc = "cat <<'EOF'\n*** Begin Patch\n*** Add File: workspace/runs/D-1/example.json\n*** End Patch\nEOF"
        nested_dir = self.root / 'workspace' / 'runs' / 'D-1'
        nested_dir.mkdir(parents=True)
        outside_link = nested_dir / 'outside_link'
        outside_link.symlink_to(self.root.parent)
        other_root = self.root.parent / 'other-workspace'
        other_root.mkdir(exist_ok=True)
        neutral_events = [
            ('Bash', {'command': 'python3 bin/check_package_closure.py workspace/runs/D-1'}),
            ('Bash', {'command': 'tiangong-lca dataset process validate --id abc --version 01.01.000'}),
            ('Bash', {'command': 'tiangong-lca dataset process create --help'}),
            ('Bash', {'command': 'tiangong-lca dataset process save --id abc --dry-run'}),
            ('Bash', {'command': heredoc_doc}),
            ('Bash', {'command': '*** Begin Patch examples\n*** Add File: workspace/runs/D-1/bad1.json\n*** End Patch'}),
            ('Bash', {'command': '*** Begin Patch\n*** End Patch\n*** Add File: workspace/runs/D-1/bad2.json'}),
            ('Edit', {'file_path': 'docs/notes/reconcile-summary.md'}),
            ('Edit', {'file_path': '../../../../outside.json'}, nested_dir),
            ('Edit', {'file_path': 'outside_link/escaped.json'}, nested_dir),
            ('Write', {'file_path': plan_path}),
            ('Bash', {'command': 'rg flow workspace/runs/D-1 && cat docs/data/rules.md'}),
            ('Bash', {'command': '.venv/bin/python bin/harness.py work-dispatch --request R1'}),
            ('Bash', {'command': f'.venv/bin/python bin/harness.py --root {other_root} work-dispatch --request R1 --execute'}),
        ]
        for entry in neutral_events:
            tool_name, tool_input = entry[0], entry[1]
            ev_cwd = str(entry[2]) if len(entry) > 2 else str(self.root)
            self.assertEqual(post(tool_name, tool_input, cwd=ev_cwd), {})

        # Non-shell tools carrying a `command`-like string must never trigger Signal A or B.
        for _ in range(6):
            self.assertEqual(post('mcp__search__query', {'command': 'tiangong-lca dataset process save --id x'}), {})
        for _ in range(2):
            self.assertEqual(post('mcp__search__query', {'command': 'sleep 60'}), {})

        # Failed calls and duplicate (turn_id, tool_use_id) must not advance streaks.
        self.assertEqual(post('Edit', {'file_path': 'workspace/runs/D-1/bad.json'}, tool_response={'exit_code': 1}), {})

        patch_add = '*** Begin Patch\n*** Add File: p1.json\n+{}\n*** End Patch'
        self.assertEqual(post('apply_patch', {'command': patch_add}, cwd=str(nested_dir), turn_id='t1', tool_use_id='u1'), {})
        # Replay same (turn_id, tool_use_id) as write_stdin completion hook -> ignored.
        self.assertEqual(post('apply_patch', {'command': patch_add}, cwd=str(nested_dir), turn_id='t1', tool_use_id='u1'), {})

        patch_move = '*** Begin Patch\n*** Update File: workspace/runs/D-1/p2.json\n*** Move to: workspace/runs/D-1/p2b.json\n*** End Patch'
        self.assertEqual(post('Bash', {'command': patch_move}, turn_id='t1', tool_use_id='u2'), {})
        self.assertEqual(post('Edit', {'file_path': 'workspace/sources/extract.py'}, turn_id='t1', tool_use_id='u3'), {})
        self.assertEqual(post('Bash', {'command': '.venv/bin/python bin/launch.py --role editor cli dataset process save --id abc'},
                              turn_id='t1', tool_use_id='u4'), {})
        self.assertEqual(post('Bash', {'command': '.venv/bin/python bin/env_run.py editor -- tiangong-lca dataset process save --id def'},
                              turn_id='t1', tool_use_id='u5'), {})

        # 6th distinct production call on unchanged snapshot triggers Signal A.
        sixth = post('Edit', {'file_path': 'workspace/runs/D-1/p6.json'}, turn_id='t1', tool_use_id='u6')
        text6 = sixth['hookSpecificOutput']['additionalContext']
        self.assertIn('[主审视角自检]', text6)
        self.assertIn('连续 6 次', text6)
        self.assertIn('当前空席未核实', text6)
        self.assertIn('work-capacity --host dsh', text6)
        self.assertIn('--host devin', text6)
        self.assertLessEqual(len(text6.encode()), 8192)

        # Neutral edits in between do not reset Signal A; 7..11 silent, 12th triggers again.
        self.assertEqual(post('Edit', {'file_path': 'docs/onboarding/notes.md'}), {})
        for idx in range(7, 12):
            self.assertEqual(post('Edit', {'file_path': f'workspace/runs/D-1/p{idx}.json'},
                                  turn_id='t1', tool_use_id=f'u{idx}'), {})
        twelfth = post('Edit', {'file_path': 'workspace/runs/D-1/p12.json'}, turn_id='t1', tool_use_id='u12')
        self.assertIn('连续 12 次', twelfth['hookSpecificOutput']['additionalContext'])

        # Preview dispatch & cross-root dispatch do NOT reset; true local work-dispatch --execute DOES reset.
        self.assertEqual(post('Bash', {'command': '.venv/bin/python bin/harness.py work-dispatch --request R1'}), {})
        self.assertEqual(post('Bash', {'command': f'.venv/bin/python bin/harness.py --root {other_root} work-dispatch --request R1 --execute'}), {})
        self.assertEqual(post('Edit', {'file_path': 'workspace/runs/D-1/still13.json'}), {})
        self.assertEqual(post('Bash', {'command': '.venv/bin/python bin/harness.py work-dispatch --request R1 --execute'}), {})
        for idx in range(13, 18):
            self.assertEqual(post('Edit', {'file_path': f'workspace/runs/D-1/p{idx}.json'}), {})
        # Only 5 after reset, so still silent; UserPromptSubmit also resets cleanly.
        self.assertEqual(self.context(self.event('UserPromptSubmit', session_id='lead'), lead_env), {})
        for idx in range(18, 23):
            self.assertEqual(post('Edit', {'file_path': f'workspace/runs/D-1/p{idx}.json'}), {})
        self.assertEqual((self.root / '.control/harness.sqlite').read_bytes(), before_db)

    def test_lead_drift_nudge_short_sleep_budget_sigalrm_and_corrupt_cache(self):
        lead_env = {'CODEX_THREAD_ID': 'lead'}
        before_db = (self.root / '.control/harness.sqlite').read_bytes()
        self.context(self.event(session_id='lead'), lead_env)

        def post(cmd):
            return self.context(
                self.event('PostToolUse', session_id='lead', tool_name='Bash', tool_input={'command': cmd}),
                lead_env,
            )

        # Micro-sleep (<5s) and long sleep (>300s) must not trigger Signal B.
        self.assertEqual(post('sleep 1'), {})
        self.assertEqual(post('sleep 1'), {})
        self.assertEqual(post('sleep 600'), {})

        # sleep 60 -> single read-only work-show -> sleep 60 triggers Signal B.
        self.assertEqual(post('sleep 60'), {})
        self.assertEqual(post('.venv/bin/python bin/harness.py work-show --mine'), {})
        second_sleep = post('sleep 60')
        msg = second_sleep['hookSpecificOutput']['additionalContext']
        self.assertIn('连续 2 次短时 sleep 等待', msg)
        self.assertIn('work-show --mine --wait-seconds 1800', msg)
        self.assertIn('actionable', msg)

        # Two intervening polls, non-poll command, or long work-show --wait-seconds >= 60 reset Signal B,
        # whereas --wait-seconds 1 does NOT count as a genuine long wait.
        self.assertEqual(post('sleep 60'), {})
        self.assertEqual(post('.venv/bin/python bin/harness.py work-show --mine --wait-seconds 1'), {})
        second_after_short = post('sleep 60')
        self.assertIn('连续 4 次短时 sleep 等待', second_after_short['hookSpecificOutput']['additionalContext'])

        self.assertEqual(post('sleep 60'), {})
        self.assertEqual(post('cat README.md'), {})
        self.assertEqual(post('sleep 60'), {})  # non-poll command reset sleep_streak -> count=1

        self.assertEqual(post('.venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800'), {})
        self.assertEqual(post('sleep 60'), {})  # count=1 again

        # Simultaneous snapshot + drift nudge: fits together inside 8192B when room allows,
        # and keeps snapshot intact <= 8192B when adding nudge would overflow.
        for _ in range(5):
            self.assertEqual(post('tiangong-lca dataset process save --id x'), {})
        big_plan = Path(self.f.plan['path'])
        big_plan.write_text('x\n' * 100, encoding='utf-8')
        with patch('harness_snapshot.render', return_value='snap-fit'):
            both = post('tiangong-lca dataset process create --id y')
        both_text = both['hookSpecificOutput']['additionalContext']
        self.assertIn('snap-fit', both_text)
        self.assertIn('[主审视角自检]', both_text)
        self.assertLessEqual(len(both_text.encode()), 8192)

        for _ in range(5):
            self.assertEqual(post('tiangong-lca dataset process save --id z'), {})
        big_plan.write_text('x\n' * 120, encoding='utf-8')
        big_msg = 'y' * 7950
        with patch('harness_snapshot.render', return_value=big_msg):
            near_full = post('tiangong-lca dataset process create --id w')
        self.assertEqual(near_full['hookSpecificOutput']['additionalContext'], big_msg)
        self.assertLessEqual(len(near_full['hookSpecificOutput']['additionalContext'].encode()), 8192)

        # Real SIGALRM TimeoutError inside drift evaluator must reach outer fail-open boundary (returning {} without snapshot/cache write).
        import lead_drift_nudge
        big_plan.write_text('x\n' * 140, encoding='utf-8')
        cache_before = {p.name: p.read_bytes() for p in (self.root / '.control/hook-cache').glob('*.json')}
        with patch.object(lead_drift_nudge, 'evaluate', side_effect=TimeoutError('Local context read exceeded one second')):
            self.assertEqual(post('sleep 60'), {})
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / '.control/hook-cache').glob('*.json')}, cache_before)
        alarm_script = (
            'import json, sys, time, lead_drift_nudge, harness_context_hook as h; '
            'lead_drift_nudge.evaluate = lambda *a, **kw: time.sleep(1.5); '
            'sys.stdin = __import__("io").StringIO(sys.argv[2]); '
            'h.main(["--root", sys.argv[1]])'
        )
        timed_out = subprocess.run(
            [sys.executable, '-B', '-c', alarm_script, str(self.root),
             json.dumps(self.event('PostToolUse', session_id='lead', tool_name='Bash', tool_input={'command': 'sleep 60'}))],
            env={**os.environ, 'PYTHONPATH': f'{BIN}{os.pathsep}{Path(__file__).resolve().parent}', 'CODEX_THREAD_ID': 'lead'},
            text=True, capture_output=True, timeout=5,
        )
        self.assertEqual(timed_out.returncode, 0, timed_out.stderr)
        self.assertEqual(json.loads(timed_out.stdout), {})

        # Real SIGALRM during cache file read must return {}, skip render, and leave cache/diagnostics untouched.
        diag_before = set((self.root / '.control/hook-cache/diagnostics').rglob('*.json')) if (self.root / '.control/hook-cache/diagnostics').exists() else set()
        slow_read_script = (
            'import json, sys, time, harness_snapshot, harness_context_hook as h; '
            'orig = h.Path.read_bytes; '
            'renders = []; harness_snapshot.render = lambda *a, **kw: renders.append(1) or "x"; '
            'h.Path.read_bytes = lambda self: (time.sleep(1.5) if self.parent.name=="hook-cache" else orig(self)); '
            'sys.stdin = __import__("io").StringIO(sys.argv[2]); '
            'rc = h.main(["--root", sys.argv[1]]); '
            'assert not renders, f"rendered after SIGALRM: {renders}"; '
            'sys.exit(rc)'
        )
        slow_out = subprocess.run(
            [sys.executable, '-B', '-c', slow_read_script, str(self.root),
             json.dumps(self.event('PostToolUse', session_id='lead', tool_name='Bash', tool_input={'command': 'sleep 60'}))],
            env={**os.environ, 'PYTHONPATH': f'{BIN}{os.pathsep}{Path(__file__).resolve().parent}', 'CODEX_THREAD_ID': 'lead'},
            text=True, capture_output=True, timeout=5,
        )
        self.assertEqual(slow_out.returncode, 0, slow_out.stderr)
        self.assertEqual(json.loads(slow_out.stdout), {})
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / '.control/hook-cache').glob('*.json')}, cache_before)
        diag_after = set((self.root / '.control/hook-cache/diagnostics').rglob('*.json')) if (self.root / '.control/hook-cache/diagnostics').exists() else set()
        self.assertEqual(diag_after, diag_before)

        # Corrupted drift sub-object in hook-cache degrades fail-open without breaking snapshot.
        for p in (self.root / '.control/hook-cache').glob('*.json'):
            data = json.loads(p.read_bytes())
            data['drift'] = {'prod_streak': 'broken', 'seen': [123]}
            p.write_text(json.dumps(data), encoding='utf-8')
        resumed = self.context(self.event(source='resume', session_id='lead'), lead_env)
        self.assertIn('当前职责：task_lead', resumed['hookSpecificOutput']['additionalContext'])
        self.assertEqual((self.root / '.control/harness.sqlite').read_bytes(), before_db)

    def test_lead_drift_nudge_compound_sleep_chains_and_repo_code_paths(self):
        lead_env = {'CODEX_THREAD_ID': 'lead'}
        before_db = (self.root / '.control/harness.sqlite').read_bytes()
        self.context(self.event(session_id='lead'), lead_env)

        def post(tool_name, tool_input):
            return self.context(
                self.event('PostToolUse', session_id='lead', tool_name=tool_name, tool_input=tool_input),
                lead_env,
            )

        # Repository tooling/test/schema edits stay neutral and do not increment prod_streak.
        for path in (
            'bin/demand.py',
            'bin/efficiency_report.py',
            'tests/test_demand.py',
            'tests/test_efficiency_report.py',
            'schemas/outcome.schema.json',
            'bin/lead_drift_nudge.py',
        ):
            self.assertEqual(post('Edit', {'file_path': path}), {})
        for idx in range(1, 6):
            self.assertEqual(post('Edit', {'file_path': f'workspace/runs/D-2/p{idx}.json'}), {})
        sixth_prod = post('Edit', {'file_path': 'workspace/runs/D-2/p6.json'})
        self.assertIn('连续 6 次', sixth_prod['hookSpecificOutput']['additionalContext'])

        # Compound short-sleep chains (`&&` / `;`) trigger Signal B while quoted/unsafe commands stay neutral.
        self.assertEqual(post('Bash', {'command': 'sleep 30 && .venv/bin/python bin/harness.py work-show --mine'}), {})
        chain_second = post('Bash', {'command': 'sleep 60; date'})
        self.assertIn('连续 2 次短时 sleep 等待', chain_second['hookSpecificOutput']['additionalContext'])

        # Compound long_wait (`work-show --wait-seconds >= 60`) resets sleep_streak.
        self.assertEqual(
            post('Bash', {'command': 'sleep 30 && .venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800'}),
            {},
        )
        self.assertEqual(post('Bash', {'command': 'sleep 30 && date'}), {})

        # Quoted strings and unsupported shell operators remain neutral and break short-sleep streaks
        # (sleep_streak starts at 1 from `sleep 30 && date` above).
        for neutral_cmd in ('echo "sleep 30 && sleep 30"', 'sleep 30 || date', 'sleep 30 & date'):
            self.assertEqual(post('Bash', {'command': neutral_cmd}), {})
            self.assertEqual(post('Bash', {'command': 'sleep 30'}), {})
        final_sleep = post('Bash', {'command': 'sleep 30'})
        self.assertIn('连续 2 次短时 sleep 等待', final_sleep['hookSpecificOutput']['additionalContext'])

        self.assertEqual((self.root / '.control/harness.sqlite').read_bytes(), before_db)
