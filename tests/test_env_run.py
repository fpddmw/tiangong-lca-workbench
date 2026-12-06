import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / 'bin'
SPEC = importlib.util.spec_from_file_location('tested_env_run', BIN / 'env_run.py')
env_run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(env_run)


class SkillCliEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / '.control').mkdir(); (self.root / 'work').mkdir()
        self.spec = {'node': '.toolchain/node/bin/node',
                     'cli': '.toolchain/lca/node_modules/@tiangong-lca/cli/bin/tiangong-lca.js',
                     'ai_cli': '.toolchain/ai/node_modules/@tiangong-ai/cli/bin/tiangong-ai.js'}
        for value in self.spec.values():
            path = self.root / value; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
        (self.root / '.control/runtime.json').write_text(json.dumps(self.spec))
        (self.root / '.control/accounts.json').write_text(json.dumps({'project_ref':'fixture', 'editor':{'user_id':'editor'}}))
        self.script = self.root / '.agents/skills/process-automated-builder/scripts/run.mjs'
        self.script.parent.mkdir(parents=True); self.script.touch()
        self.env = {'PATH':'/usr/bin:/bin', 'HOME':str(self.root)}
        self.argv = ['node',str(self.script),'--help']

    def bind(self, argv=None):
        return env_run.skill_cli_environment(self.root, argv or self.argv, self.env)

    def test_direct_and_wrapped_calls_use_same_installed_cli(self):
        argv, env, cwd = self.bind()
        self.assertEqual(argv[0], str(self.root/self.spec['node']))
        self.assertEqual(env['TIANGONG_LCA_CLI_COMMAND'], str(self.root/self.spec['cli']))
        self.assertEqual(env['TIANGONG_AI_CLI_BIN'], str(self.root/self.spec['ai_cli']))
        self.assertEqual(cwd, self.root/'work')
        self.assertFalse(any('EXPECTATION' in key for key in env))
        for name in ('tiangong-lca','tiangong-ai'):
            _, direct, directory = self.bind([name,'--help'])
            self.assertEqual(direct, env); self.assertEqual(directory, cwd)
        self.assertNotIn('TIANGONG_LCA_CLI_COMMAND', self.env)

    def test_ai_shell_script_is_resolved_before_changing_cwd(self):
        script=self.root/'.agents/skills/tiangong-kb-sci-search/scripts/sci_search.sh'
        script.parent.mkdir(parents=True);script.touch()
        argv,env,cwd=self.bind(['bash',str(script.relative_to(self.root)),'{"query":"test","dry_run":true}'])
        self.assertEqual(argv[:2],['bash',str(script)])
        self.assertIn('TIANGONG_AI_CLI_BIN',env)
        self.assertEqual(cwd,self.root/'work')

    def test_original_foundry_and_unrelated_commands_are_not_rebound(self):
        for argv in [['node','.agents/skills/foundry-tidas-import/scripts/run-foundry.mjs','task','resume'],
                     ['python3','original-task.py'],['node','--eval','1']]:
            self.assertEqual(self.bind(argv),(argv,self.env,self.root))

    def test_external_symlink_does_not_receive_skill_environment(self):
        outside=self.root/'outside.mjs';outside.touch();self.script.unlink();self.script.symlink_to(outside)
        self.assertEqual(self.bind(),(self.argv,self.env,self.root))

    def test_dotenv_autoload_cannot_expose_other_roles(self):
        (self.root/'.env').write_text('CONN=private\n')
        probe=self.root/'probe.py';probe.write_text("from pathlib import Path\nprint((Path.cwd()/'.env').exists())\n")
        _,env,cwd=self.bind()
        self.assertEqual(subprocess.check_output([sys.executable,str(probe)],env=env,cwd=cwd,text=True).strip(),'False')
        (self.root/'work/.env').symlink_to(self.root/'missing.env')
        with self.assertRaisesRegex(ValueError,'nested .env'):self.bind()

    def test_only_selected_tool_must_be_installed(self):
        self.spec['node']=sys.executable
        (self.root/'.control/runtime.json').write_text(json.dumps(self.spec))
        for selected,missing,name in [('cli','ai_cli','tiangong-lca'),('ai_cli','cli','tiangong-ai')]:
            (self.root/self.spec[selected]).write_text("print('selected tool executed')\n")
            (self.root/self.spec[missing]).unlink(missing_ok=True)
            argv,env,cwd=self.bind([name,'--help'])
            self.assertEqual(subprocess.check_output(argv,env=env,cwd=cwd,text=True).strip(),'selected tool executed')

    def test_credential_filter_preserves_only_selected_role(self):
        values={'DATA_EDITOR_SESSION_FILE':'editor-session','DATA_MANAGER_SESSION_FILE':'manager-session',
                'TIANGONG_SCI_APIKEY':'sci-private','TIANGONG_REPORT_APIKEY':'report-private','CONN':'db-private'}
        with patch.dict(os.environ,{'PATH':'/bin','HOME':str(self.root),'AWS_SECRET_ACCESS_KEY':'inherited','TIANGONG_AI_CLI':'foreign'},clear=True):
            research=env_run.role_env('research',values,self.root)
            editor=env_run.role_env('editor',values,self.root)
        self.assertEqual(research['TIANGONG_REPORT_APIKEY'],'report-private')
        self.assertNotIn('TIANGONG_LCA_SESSION_FILE',research)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY',research)
        self.assertNotIn('TIANGONG_AI_CLI',research)
        self.assertEqual(editor['TIANGONG_LCA_SESSION_FILE'],'editor-session')
        self.assertNotIn('TIANGONG_SCI_APIKEY',editor)
        self.assertNotIn('CONN',editor)

    def test_offline_main_uses_isolated_home_and_no_credentials(self):
        with patch.object(env_run,'ROOT',self.root), patch.object(sys,'argv',['env_run.py','research','--without-project-env','--',*self.argv]), patch.object(env_run.subprocess,'call',return_value=0) as execute:
            with self.assertRaises(SystemExit) as result:env_run.main()
        self.assertEqual(result.exception.code,0)
        self.assertNotEqual(execute.call_args.kwargs['env']['HOME'],os.environ.get('HOME'))
        self.assertNotIn('TIANGONG_LCA_SESSION_FILE',execute.call_args.kwargs['env'])

    def test_public_research_runs_in_requested_package_without_touching_project_env(self):
        package = self.root / 'workspace' / 'runs' / 'original'
        # Use argv for the expected path so the command also exercises environment filtering.
        probe = ("import os, pathlib, sys; p=pathlib.Path; assert p.cwd() == p(sys.argv[1]); "
                 "assert p(os.environ['HOME']) in p(os.environ['XDG_STATE_HOME']).parents; "
                 "assert 'TIANGONG_AI_APIKEY' not in os.environ")
        args = ['env_run.py', 'research', '--without-project-env', '--cwd', str(package),
                '--', sys.executable, '-c', probe, str(package)]
        with patch.object(env_run, 'ROOT', self.root), patch.object(sys, 'argv', args), \
                patch.object(env_run, 'read_env', side_effect=AssertionError('private env accessed')), \
                patch.dict(os.environ, {'TIANGONG_AI_APIKEY': 'synthetic-private'}):
            with self.assertRaises(SystemExit) as result:
                env_run.main()
        self.assertEqual(result.exception.code, 0)

    def test_research_aliases_and_isolated_tool_cwd(self):
        values={
            'TIANGONG_LCA_UNSTRUCTURED_API_BASE_URL':'https://mineru.example.invalid',
            'TIANGONG_LCA_UNSTRUCTURED_API_KEY':'mineru-secret',
            'TIANGONG_LCA_UNSTRUCTURED_PROVIDER':'mineru',
            'TIANGONG_LCA_UNSTRUCTURED_MODEL':'vlm',
            'TIANGONG_LCA_KB_SEARCH_API_KEY':'kb-secret',
            'TIANGONG_LCA_KB_SEARCH_API_BASE_URL':'https://kb.example.invalid',
            'TIANGONG_LCA_KB_SEARCH_REGION':'cn',
        }
        research=env_run.role_env('research',values,self.root)
        self.assertEqual(research['UNSTRUCTURED_API_BASE_URL'],'https://mineru.example.invalid')
        self.assertEqual(research['UNSTRUCTURED_AUTH_TOKEN'],'mineru-secret')
        self.assertEqual(research['TIANGONG_AI_APIKEY'],'kb-secret')
        self.assertEqual(research['TIANGONG_SCI_APIKEY'],'kb-secret')
        self.assertEqual(research['TIANGONG_REPORT_APIKEY'],'kb-secret')
        self.assertEqual(research['TIANGONG_RESEARCH_API_BASE_URL'],'https://kb.example.invalid')
        self.assertEqual(research['TIANGONG_REGION'],'cn')

        isolated=env_run.tool_cwd(self.root,'workspace/runs/P2-W1-060')
        self.assertEqual(isolated,(self.root/'workspace/runs/P2-W1-060').resolve())
        with self.assertRaisesRegex(ValueError,'remain in the workspace'):
            env_run.tool_cwd(self.root,'../outside')

    def test_shared_profile_resolves_per_checkout_and_retains_each_exact_installation(self):
        from harness_hosts import bound_profile, installed_program

        profiles = self.root / '.control/profiles'
        profiles.mkdir()
        profile = profiles/'dsh.json'
        original = (BIN.parent/'.control/profiles/dsh.json').read_bytes()
        profile.write_bytes(original)
        runtime = self.root/'.control/runtime.local.json'
        def select(app):
            runtime.write_text(json.dumps({**self.spec, 'programmatic_worker': {'path': '.control/profiles/dsh.json'},
                                           'host_paths': {'dsh_app': app, 'dsh_home': 'test home'}}))
        select('Applications A/DSH.app')
        first = installed_program(self.root)
        self.assertEqual(str(bound_profile(self.root, profile)), first['path'])
        previous = Path(first['path']).read_bytes()
        actual = json.loads(previous)
        self.assertEqual(actual['roles'], json.loads(original)['roles'])
        self.assertEqual(actual['hosts']['dsh']['dsh_home'], str(self.root/'test home'))
        self.assertIn(str(self.root/self.spec['node'].rsplit('/', 1)[0]), actual['hosts']['dsh']['tool_path'])
        select('Applications B/DSH.app')
        latest = installed_program(self.root)
        self.assertNotEqual(latest['sha256'], first['sha256'])
        self.assertEqual(Path(first['path']).read_bytes(), previous)
        self.assertEqual(profile.read_bytes(), original)
        self.assertEqual(bound_profile(self.root, first['path']), Path(first['path']))

    def test_programmatic_worker_local_configuration_selection(self):
        from harness_hosts import installed_program

        control = self.root / '.control'
        fallback = control / 'host.local.json'
        default = control / 'programmatic-worker.local.json'
        chosen = control / 'explicit-worker.local.json'
        fallback.write_text('{}')
        self.assertIsNone(installed_program(self.root))
        default.write_text('{"default": true}')
        self.assertIsNone(installed_program(self.root))
        chosen.write_text('{"selected": true}')
        expected = hashlib.sha256(chosen.read_bytes()).hexdigest()
        (control / 'runtime.local.json').write_text(json.dumps({
            **self.spec, 'programmatic_worker': {'path': str(chosen), 'sha256': expected},
        }))
        self.assertEqual(installed_program(self.root), {'path': str(chosen), 'sha256': expected})
        chosen.write_text('{"changed": true}')
        with self.assertRaisesRegex(ValueError, 'selected digest'):
            installed_program(self.root)


    def test_tool_paths_fall_back_when_the_repository_root_is_read_only(self):
        work = self.root / 'workspace/runs/CARD/work'
        work.mkdir(parents=True)
        regular_mkdir = Path.mkdir

        def restricted_mkdir(path, *args, **kwargs):
            if path in (self.root / 'work', self.root / '.harness-local/cli-state'):
                raise PermissionError('Read-only repository root')
            return regular_mkdir(path, *args, **kwargs)

        with patch.object(Path, 'cwd', return_value=work), patch.dict(os.environ, {}, clear=True), \
             patch.object(Path, 'mkdir', autospec=True, side_effect=restricted_mkdir):
            self.assertEqual(env_run.tool_cwd(self.root), work)
            self.assertEqual(env_run.cli_state_home(self.root), work / '.cli-state')
            with self.assertRaises(PermissionError):
                env_run.tool_cwd(self.root, 'work')
            (work / '.env').touch()
            with self.assertRaisesRegex(ValueError, 'nested .env'):
                env_run.tool_cwd(self.root)

if __name__=='__main__': unittest.main()
