"""Unit tests for machine-local onboarding templates, setup_local.py and accounts localization."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BIN_DIR = Path(__file__).resolve().parents[1] / 'bin'
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import env_run
import setup_local


class SetupLocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / '.control').mkdir(parents=True)
        (self.root / '.env.example').write_text('TIANGONG_LCA_API_BASE_URL=\nDATA_EDITOR_SESSION_FILE=\n', encoding='utf-8')
        (self.root / '.control/runtime.template.json').write_text(json.dumps({
            'schema': 'data-workspace.launchers.v1',
            'node': '.toolchain/node/bin/node',
            'cli': '.toolchain/cli/bin/tiangong-lca.js',
            'external_materials': {'ef31_source_package': ''},
        }), encoding='utf-8')
        (self.root / '.control/accounts.template.json').write_text(json.dumps({
            'project_ref': '<supabase-project-ref>',
            'editor': {'user_id': '<your-editor-user-uuid>'},
        }), encoding='utf-8')

    def test_init_creates_missing_local_files_with_0600_env_and_preserves_existing(self):
        result = setup_local.init_local(self.root)
        created_paths = {item['path'] for item in result['created']}
        self.assertEqual(created_paths, {'.env', '.control/runtime.local.json', '.control/accounts.local.json'})
        self.assertEqual(stat.S_IMODE((self.root / '.env').stat().st_mode), 0o600)

        # Second init must never overwrite existing files
        (self.root / '.control/accounts.local.json').write_text('{"custom": true}\n', encoding='utf-8')
        second = setup_local.init_local(self.root)
        self.assertEqual(second['created'], [])
        self.assertEqual(json.loads((self.root / '.control/accounts.local.json').read_text()), {'custom': True})

    def test_init_respects_existing_legacy_runtime_and_accounts_files(self):
        (self.root / '.control/runtime.json').write_text('{"legacy": true}\n', encoding='utf-8')
        (self.root / '.control/accounts.json').write_text('{"legacy": true}\n', encoding='utf-8')
        result = setup_local.init_local(self.root)
        self.assertEqual([item['path'] for item in result['created']], ['.env'])
        self.assertFalse((self.root / '.control/runtime.local.json').exists())
        self.assertFalse((self.root / '.control/accounts.local.json').exists())

    def test_doctor_rejects_an_invalid_machine_cluster_cap(self):
        key = 'tiangong_cluster_max_concurrency'
        (self.root / '.control/runtime.local.json').write_text(json.dumps({key: True}), encoding='utf-8')
        report = setup_local.doctor(self.root)
        self.assertEqual(report['runtime']['status'], 'invalid')
        self.assertIn(key, report['runtime']['error'])

    def test_doctor_reports_worker_pools_and_unshackled_upstream_status(self):
        report = setup_local.doctor(self.root)
        self.assertIn(report['workers']['status'], {'not_configured', 'configured'})
        self.assertEqual(report['upstream_updates']['status'], 'disabled_in_unshackled_harness')
        self.assertEqual(report['upstream_updates']['blocking_updates'], [])

    def test_accounts_local_overrides_legacy_and_external_material_resolves(self):
        (self.root / '.control/accounts.json').write_text(json.dumps({
            'project_ref': 'legacy-proj', 'editor': {'user_id': 'legacy-user'}
        }), encoding='utf-8')
        (self.root / '.control/accounts.local.json').write_text(json.dumps({
            'project_ref': 'local-proj', 'editor': {'user_id': 'local-user'}
        }), encoding='utf-8')
        env = env_run.role_env('editor', {
            'DATA_EDITOR_SESSION_FILE': '/tmp/session.json',
            'TIANGONG_LCA_API_BASE_URL': 'https://example.invalid',
        }, self.root)
        self.assertEqual(env['TIANGONG_LCA_EXPECTED_PROJECT_REF'], 'local-proj')
        self.assertEqual(env['TIANGONG_LCA_EXPECTED_USER_ID'], 'local-user')

        ext_dir = self.root / 'external-ef31'
        ext_dir.mkdir()
        (self.root / '.control/runtime.local.json').write_text(json.dumps({
            'node': 'bin/node', 'cli': 'bin/cli.js',
            'external_materials': {'ef31_source_package': str(ext_dir)},
        }), encoding='utf-8')
        self.assertEqual(env_run.external_material_path(self.root, 'ef31_source_package'), ext_dir)
        with self.assertRaises(ValueError):
            env_run.external_material_path(self.root, 'missing_pack')

    def test_doctor_reports_ready_and_never_leaks_secrets(self):
        secret = 'super-secret-value-never-print-987654'
        env_path = self.root / '.env'
        env_path.write_text(
            f'TIANGONG_LCA_API_BASE_URL=https://api.example.invalid\n'
            f'DATA_EDITOR_SESSION_FILE=/tmp/editor-session.json\n'
            f'S3_SECRET_ACCESS_KEY={secret}\n',
            encoding='utf-8',
        )
        os.chmod(env_path, 0o600)

        node_bin = self.root / '.toolchain/node/bin/node'
        cli_bin = self.root / '.toolchain/cli/bin/tiangong-lca.js'
        manifest = self.root / 'runtime-manifests/foundry.json'
        for p, body in ((node_bin, b'node'), (cli_bin, b'cli'), (manifest, b'{"ok":true}')):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)

        (self.root / '.control/runtime.local.json').write_text(json.dumps({
            'node': '.toolchain/node/bin/node',
            'cli': '.toolchain/cli/bin/tiangong-lca.js',
            'manifest': 'runtime-manifests/foundry.json',
            'manifest_sha256': hashlib.sha256(b'{"ok":true}').hexdigest(),
        }), encoding='utf-8')
        (self.root / '.control/accounts.local.json').write_text(json.dumps({
            'project_ref': 'proj-123',
            'editor': {'user_id': '11111111-1111-1111-1111-111111111111'},
        }), encoding='utf-8')

        skill_file = self.root / '.agents/skills/scripts/run-cli.mjs'
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        skill_file.write_bytes(b'export default 1;\n')
        os.chmod(skill_file, 0o755)
        (self.root / 'skills-lock.json').write_text(json.dumps({
            'schema': 'data-workspace.skills-lock.v1',
            'source': {'repository': 'tiangong-lca/agent-skills', 'commit': 'abc'},
            'skills': [],
            'support_files': [{
                'path': '.agents/skills/scripts/run-cli.mjs',
                'sha256': hashlib.sha256(b'export default 1;\n').hexdigest(),
                'mode': '0o755',
            }],
        }), encoding='utf-8')

        report = setup_local.doctor(self.root)
        serialized = json.dumps(report)
        self.assertTrue(report['ok'], serialized)
        self.assertNotIn(secret, serialized)
        self.assertEqual(report['env']['configured_roles'], ['editor'])
        self.assertEqual(report['runtime']['status'], 'ready')
        self.assertEqual(report['accounts']['status'], 'ready')
        self.assertEqual(report['skills']['status'], 'lock_verified')

        # Insecure permissions on .env must be flagged
        os.chmod(env_path, 0o644)
        bad = setup_local.doctor(self.root)
        self.assertFalse(bad['ok'])
        self.assertEqual(bad['env']['status'], 'insecure_permissions')

    def test_doctor_reports_research_tool_readiness_with_aliases(self):
        env_path = self.root / '.env'
        env_path.write_text(
            '\n'.join(
                [
                    'TIANGONG_LCA_API_BASE_URL=https://api.example.invalid',
                    'DATA_EDITOR_SESSION_FILE=/tmp/editor-session.json',
                    'TIANGONG_LCA_UNSTRUCTURED_API_BASE_URL=https://mineru.example.invalid',
                    'TIANGONG_LCA_UNSTRUCTURED_API_KEY=mineru-secret-never-leak',
                    'TIANGONG_LCA_KB_SEARCH_API_KEY=kb-secret-never-leak',
                    'DIFY_API_BASE_URL=https://dify.example.invalid',
                    'DIFY_KNOWLEDGE_API_KEY=dify-secret-never-leak',
                ]
            )
            + '\n',
            encoding='utf-8',
        )
        os.chmod(env_path, 0o600)
        env_info = setup_local._check_env(self.root)
        serialized = json.dumps(env_info)
        self.assertNotIn('mineru-secret-never-leak', serialized)
        self.assertNotIn('kb-secret-never-leak', serialized)
        self.assertEqual(
            env_info['research_tools'],
            {
                'mineru_unstructured': 'ready',
                'kb_sci_search': 'ready',
                'kb_report_search': 'ready',
                'dify_knowledge': 'ready',
            },
        )
        self.assertEqual(env_info['research_warnings'], [])

        # Partial broken research env must report missing keys explicitly
        env_path.write_text('TIANGONG_LCA_UNSTRUCTURED_API_BASE_URL=https://mineru.example.invalid\n', encoding='utf-8')
        os.chmod(env_path, 0o600)
        partial = setup_local._check_env(self.root)
        self.assertEqual(partial['research_tools']['mineru_unstructured'], 'missing:UNSTRUCTURED_AUTH_TOKEN')
        self.assertTrue(partial['research_warnings'])

    def test_init_with_assignee_and_doctor_remote_board_validation(self):
        from demand_adapters.base import DemandConfigError

        # Reject invalid operator handles on init without writing .env.
        for bad in ('a17919', 'auto-worker-1', 'nat-w1-batch1', 'local-operator', '<your-name>', 'Alice'):
            with self.assertRaises(DemandConfigError):
                setup_local.init_local(self.root, assignee=bad)
        self.assertFalse((self.root / '.env').exists())

        # Valid assignee initializes .env with 0600 and preserves existing values on subsequent runs.
        res = setup_local.init_local(self.root, assignee='alice')
        self.assertEqual(stat.S_IMODE((self.root / '.env').stat().st_mode), 0o600)
        self.assertIn('DEMAND_ASSIGNEE=alice\n', (self.root / '.env').read_text(encoding='utf-8'))
        self.assertEqual(res['updated'][0]['value'], 'alice')

        # Build ready runtime, accounts, and skills lock for doctor checks.
        (self.root / '.env').write_text(
            'TIANGONG_LCA_API_BASE_URL=https://api.example.invalid\n'
            'DATA_EDITOR_SESSION_FILE=/tmp/editor-session.json\n'
            'DEMAND_ADAPTER=feishu\n'
            'FEISHU_BITABLE_APP_TOKEN=app_tok\n'
            'FEISHU_BITABLE_TABLE_ID=tbl_tok\n',
            encoding='utf-8',
        )
        os.chmod(self.root / '.env', 0o600)
        node_bin = self.root / '.toolchain/node/bin/node'
        cli_bin = self.root / '.toolchain/cli/bin/tiangong-lca.js'
        for p, body in ((node_bin, b'node'), (cli_bin, b'cli')):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)
        (self.root / '.control/runtime.local.json').write_text(json.dumps({
            'node': '.toolchain/node/bin/node',
            'cli': '.toolchain/cli/bin/tiangong-lca.js',
        }), encoding='utf-8')
        (self.root / '.control/accounts.local.json').write_text(json.dumps({
            'project_ref': 'proj-123',
            'editor': {'user_id': '11111111-1111-1111-1111-111111111111'},
        }), encoding='utf-8')
        skill_file = self.root / '.agents/skills/scripts/run-cli.mjs'
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        skill_file.write_bytes(b'export default 1;\n')
        os.chmod(skill_file, 0o755)
        (self.root / 'skills-lock.json').write_text(json.dumps({
            'schema': 'data-workspace.skills-lock.v1',
            'source': {'repository': 'tiangong-lca/agent-skills', 'commit': 'abc'},
            'skills': [],
            'support_files': [{
                'path': '.agents/skills/scripts/run-cli.mjs',
                'sha256': hashlib.sha256(b'export default 1;\n').hexdigest(),
                'mode': '0o755',
            }],
        }), encoding='utf-8')

        missing = setup_local.doctor(self.root, check_upstream=False)
        self.assertFalse(missing['ok'])
        self.assertEqual(missing['env']['demand_assignee']['status'], 'missing_for_remote_board')

        # Invalid handle fails doctor even when populated.
        setup_local._set_env_key(self.root / '.env', 'DEMAND_ASSIGNEE', 'a17919')
        invalid = setup_local.doctor(self.root, check_upstream=False)
        self.assertFalse(invalid['ok'])
        self.assertEqual(invalid['env']['demand_assignee']['status'], 'invalid')

        # Updating via --init --assignee fixes DEMAND_ASSIGNEE while preserving Feishu/LCA keys.
        rc = setup_local.main(['--root', str(self.root), '--init', '--assignee', 'alice', '--doctor', '--no-upstream-check'])
        self.assertEqual(rc, 0)
        env_text = (self.root / '.env').read_text(encoding='utf-8')
        self.assertIn('DEMAND_ASSIGNEE=alice\n', env_text)
        self.assertIn('FEISHU_BITABLE_APP_TOKEN=app_tok\n', env_text)
        self.assertEqual(stat.S_IMODE((self.root / '.env').stat().st_mode), 0o600)

    def test_doctor_references_precheck_levels_and_keeps_ok_unaffected(self):
        import shutil
        missing = setup_local.doctor(self.root, check_upstream=False)
        self.assertEqual(missing['references']['status'], 'not_present')
        self.assertFalse(missing['references']['overlay_present'])

        ref_dir = self.root / 'workspace/references/flow-lock-v2'
        ref_dir.mkdir(parents=True)
        (ref_dir / 'flow_registry_overlay.jsonl').write_text('{}\n', encoding='utf-8')
        overlay_only = setup_local.doctor(self.root, check_upstream=False)
        self.assertEqual(overlay_only['references']['status'], 'overlay_only_missing_upstream_tables')
        self.assertTrue(overlay_only['references']['overlay_present'])
        self.assertIn('01_final_locked_flow_catalog_v2.csv', overlay_only['references']['advisory'])

        (ref_dir / '01_final_locked_flow_catalog_v2.csv').write_text('h\n', encoding='utf-8')
        partial = setup_local.doctor(self.root, check_upstream=False)
        self.assertEqual(partial['references']['status'], 'partial')
        self.assertEqual(partial['references']['missing_core_tables'], ['panoramic_process_skeletons.jsonl'])

        for name in setup_local.CORE_FLOW_LOCK_TABLES:
            (ref_dir / name).write_bytes(b'')
        empty = setup_local.doctor(self.root, check_upstream=False)
        self.assertEqual(empty['references']['status'], 'partial')
        self.assertEqual(empty['references']['empty_core_tables'], list(setup_local.CORE_FLOW_LOCK_TABLES))
        self.assertEqual(empty['ok'], missing['ok'])

        (ref_dir / '01_final_locked_flow_catalog_v2.csv').write_text('h\n', encoding='utf-8')
        (ref_dir / 'panoramic_process_skeletons.jsonl').write_text('{}\n', encoding='utf-8')
        ready = setup_local.doctor(self.root, check_upstream=False)
        self.assertEqual(ready['references']['status'], 'core_files_present')
        self.assertEqual(ready['references']['inspection'], 'file_presence_and_size')
        self.assertEqual(ready['references']['missing_core_tables'], [])
        self.assertIn('Closure checks validate', ready['references']['advisory'])
        shutil.rmtree(ref_dir)


if __name__ == '__main__':
    unittest.main()
