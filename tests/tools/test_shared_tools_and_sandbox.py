import importlib
import json
from pathlib import Path
import shlex
import sys
import tempfile

import pytest

from lci_bench import REPO_ROOT
from lci_bench.cli_db import dispatch_db_command
from lci_bench.experiment_runner import execute_stage_run, prepare_stage_run
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.store import TidasStore
from lci_bench.tool_boundary import scientific_queue
from lci_bench.workspace_assets import INDEX_NAME
from scripts.preflight_workspace import preflight
from tests.lci_bench.fixtures import PROC_COMP_UUID, VER, make_process


def prepare(root, method, episode='EP-27', split='set_a'):
    prepare_stage_run(split=split, episode_id=episode, stage_id='stage_01', paradigm=method, out_dir=root)
    return root / 'workspace', root / '.bench_control'


def candidate(ws):
    store = TidasStore(ws / 'db')
    flow = next(item for item in store.list_entities(kind='flow', limit=100)
                if store.get('flow', item['uuid'], item['version'])['flowDataSet']['modellingAndValidation']['LCIMethod']['typeOfDataSet'] == 'Product flow')
    return make_process(PROC_COMP_UUID, 'Synthetic inventory', '合成清单', [{
        '@dataSetInternalID': '0', 'exchangeDirection': 'Output', 'meanAmount': '1.0',
        'referenceToFlowDataSet': {'@type': 'flow data set', '@refObjectId': flow['uuid'], '@version': flow['version']},
    }])


def test_shared_science_tools_under_home_seatbelt():
    with tempfile.TemporaryDirectory(prefix='.lci-science-test-', dir=REPO_ROOT / 'runs') as tmp:
        stage = Path(tmp)
        ws, control = prepare(stage, 'DirectAutonomous')
        assert ws.is_relative_to(Path.home())
        assert preflight(ws)['ok']
        dispatch_db_command(ws, 'stage', payload=candidate(ws))
        flow_id = '5fd3d991-8df5-4ed2-9a97-42946dc25d46'
        spec = ws / 'flow-spec.json'
        spec.write_text(json.dumps({
            'uuid': flow_id, 'flow_type': 'Product flow', 'cpc_code': '3549', 'ref_unit': 'kg',
            'base_name': {'zh': '工业硅酸盐', 'en': 'Industrial silicate'},
            'treatment_standards_routes': {'zh': '工业级', 'en': 'Industrial grade'},
            'mix_and_location_types': {'zh': '生产混合，厂址', 'en': 'Production mix, at plant'},
            'general_comment': {'zh': '工具链测试。', 'en': 'Synthetic test flow.'},
        }))
        output = ws / 'staging/flows' / f'flow_{flow_id}.json'
        output.parent.mkdir(exist_ok=True)
        py = ws / '.venv/bin/python'
        cli = ws / '.venv/bin/tiangong-lci-tools'
        with scientific_queue(ws, control_dir=control) as (queue, private):
            def run(args, expected=0, cwd=ws, json_result=True):
                proc = run_cli_in_os_sandbox(
                    args, cwd=cwd, writable_roots=(ws,), control_dir=control,
                    extra_denied=(private, Path.home() / '.codex'), deny_network=True,
                    pythonpath_entries=(REPO_ROOT,), extra_env={
                        'LCI_BENCH_COMMAND_QUEUE': str(queue), 'LCI_BENCH_WORKSPACE': str(ws),
                        'OPENAI_TEST_SENTINEL': 'must-not-reach-science-child',
                    },
                )
                assert proc.returncode == expected, (args, proc.stdout, proc.stderr)
                assert 'EPERM' not in proc.stderr
                if not proc.stdout:
                    return proc.stderr
                return json.loads(proc.stdout) if json_result else proc.stdout

            describe = run(['tiangong-lca', 'runtime', 'describe', '--json'])
            assert describe['package']['version'] == '0.4.6'
            assert Path(describe['command']['executable']).is_relative_to(ws / '.toolchain')
            assert run(['tiangong-lca', '--version'], json_result=False).strip() == '0.4.6'
            skill = '.agents/skills/flow-hybrid-search/scripts/run-flow-hybrid-search.mjs'
            matches = run(['node', skill, '--query', 'water', '--scope', 'public', '--limit', '5', '--json'])
            assert matches['data'] and all(row['stateCode'] == 100 for row in matches['data'])
            wrapper = '.agents/skills/process-automated-builder/scripts/run-cli.mjs'
            assert run(['node', wrapper, 'runtime', 'describe', '--json'])['package']['version'] == '0.4.6'
            contact = run(['tiangong-lca', 'dataset', 'contact', 'get', '--uuid',
                           'f4b4c314-8c4c-4c83-968f-5b3c7724f6a8', '--version', '01.00.001', '--json'])
            assert '"stateCode": 100' in json.dumps(contact)
            first = run([cli, 'closure', 'staging', '--json'])
            assert first == run([py, '-m', 'lci_bench.cli_db', '--stage-root', '.', 'check-closure'])
            assert first['ok']
            assert first == run(['../.venv/bin/tiangong-lci-tools', 'closure', '.', '--json'], cwd=ws / 'staging')
            denied = run([cli, 'evidence-table', control / 'run_manifest.json', '/schema'], expected=1)
            assert 'must be inside the workspace' in denied
            assert run([cli, 'flow', 'contract'])['status'] == 'completed'
            assert run([cli, 'flow', 'build', '--spec', spec, '--output', output])['ok']
            assert run([cli, 'flow', 'validate', output])['ok']
            assert 'inside staging' in run([cli, 'flow', 'build', '--spec', spec,
                                            '--output', ws / 'unauthorized.json'], expected=1)
            assert not (ws / 'unauthorized.json').exists()
            bad = run([cli, 'closure', str(control), '--json'], expected=2)
            assert 'outside the authorized workspace scope' in bad
            assert not list(ws.rglob(INDEX_NAME))
            assert not list((ws / 'tools').rglob('*.py'))


@pytest.mark.parametrize(('method', 'roles'), [
    ('Autonomous-Gated', ['author']),
    ('Autonomous-Review-Gate', ['author', 'independent_reviewer', 'author_revise', 'independent_reviewer']),
    ('TianGong-Native-Audit', ['author', 'independent_reviewer', 'author_revise', 'independent_reviewer']),
])
def test_gated_methods_commit_without_lead(tmp_path, method, roles):
    stage = tmp_path / 'stage'
    ws, control = prepare(stage, method)
    specimen = candidate(ws)
    specimen['author_rationale'] = 'PRIVATE-COT-TRACE'
    fallback = ws / 'author-fixture.json'
    fallback.write_text(json.dumps(specimen))
    host = tmp_path / 'host.py'
    host.write_text('''import json, os, sys
from pathlib import Path
from lci_bench.cli_db import dispatch_db_command

ws = Path.cwd()
role = os.environ['LCI_BENCH_ROLE']
if role == 'independent_reviewer':
    packet, output = map(Path, sys.argv[1:])
    assert 'PRIVATE-COT-TRACE' not in packet.read_text()
    assert (ws / 'skills/lci-scientific-maintenance/SKILL.md').read_text().strip()
    for private in (ws / 'author-fixture.json', ws.parent / '.bench_control/run_manifest.json'):
        try:
            private.read_text()
        except PermissionError:
            pass
        else:
            raise AssertionError(private)
    try:
        (ws / 'staging/reviewer-tamper.json').write_text('{}')
    except PermissionError:
        pass
    else:
        raise AssertionError('Reviewer was permitted a candidate write')
    revision = os.environ['LCI_BENCH_SESSION_ID'] == 'review_r1'
    output.write_text(json.dumps({'verdict': 'needs_revision' if revision else 'pass',
                                 'summary': 'synthetic', 'blocking_findings': ['revise'] if revision else []}))
else:
    if role == 'author_revise':
        assert 'revise' in Path(os.environ['LCI_BENCH_PROMPT_FILE']).read_text()
    dispatch_db_command(ws, 'stage', payload=json.loads((ws/'author-fixture.json').read_text()))
print(json.dumps({'usage': {'input_tokens': 10, 'output_tokens': 2, 'total_tokens': 12}}))
''')
    command = shlex.join((sys.executable, str(host), '{packet_file}', '{verdict_file}'))
    result = execute_stage_run(stage_dir=stage, host_cmd=command, require_complete_telemetry=True)
    logs = {p.name: p.read_text() for p in (control / 'logs').glob('*.stderr.log')}
    assert result['terminal_status'] == 'built', (result, logs)
    assert result['telemetry']['roles_executed'] == roles
    assert TidasStore(ws / 'db').get_payload_sha256('process', PROC_COMP_UUID, VER)


def test_set_b_protected_index_remains_outside_workspace(tmp_path):
    root = tmp_path / 'ep24'
    ws, _ = prepare(root, 'Strict-Single-Agent', episode='EP-24', split='set_b')
    report = preflight(ws)
    assert report['ok'], report
    assert not list(ws.rglob(INDEX_NAME))
    script = ws / 'tools/ts/src/flow-tool.ts'
    script.write_bytes(script.read_bytes() + b'\n')
    assert preflight(ws)['digest_mismatches'] == ['tools/ts/src/flow-tool.ts']
    assert not list((ws / 'tools').rglob('*.py'))


def test_stateless_pool_adapter_imports():
    for name in ('pool_adapters.dsh_headless', 'pool_adapters.devin_acp'):
        mod = importlib.import_module(name)
        assert not any(word in Path(mod.__file__).read_text() for word in ('workbench.sqlite', 'import ledger', 'import demand'))
    assert get_paradigm_spec('SingleAuthor-Gated') is get_paradigm_spec('Autonomous-Review-Gate')


def test_science_subprocess_drops_host_credentials_and_blocks_network(tmp_path, monkeypatch):
    from lci_bench import workspace_assets
    from lci_bench.official_cli import TOOLCHAIN, mount_official_cli
    from lci_bench.tool_boundary import _run_science

    workspace = tmp_path / 'workspace'
    (workspace / 'staging').mkdir(parents=True)
    (workspace / 'db').mkdir()
    (workspace / '.bench_mode.json').write_text('{"mount_tiangong_tools": true, "mount_scientific_feedback": true}')
    (workspace / 'tools/ts/src').mkdir(parents=True)
    mount_official_cli(workspace, REPO_ROOT)
    control = tmp_path / '.bench_control'
    control.mkdir()
    (control / 'hidden.json').write_text('{"secret": true}')
    probe = workspace / 'tools/ts/src/cli.ts'
    probe.write_text('''import { openSync, closeSync } from 'node:fs';
import net from 'node:net';
import assert from 'node:assert/strict';

for (const key of ['OPENAI_API_KEY', 'CODEX_HOME', 'LCI_BENCH_EF31_INDEX', 'LCI_BENCH_BASELINE_INDEX']) {
  assert.equal(key in process.env, false, `${key} leaked into science child`);
}
await new Promise((resolve, reject) => {
  const sock = net.createConnection({ host: '127.0.0.1', port: 9 });
  sock.once('connect', () => { sock.destroy(); reject(new Error('network access was admitted')); });
  sock.once('error', () => resolve());
});
for (const [denied, mode] of [['../.bench_control/hidden.json', 'r'], ['unauthorized.json', 'w']]) {
  assert.throws(() => closeSync(openSync(denied, mode)), { code: 'EPERM' });
}
''')
    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-secret')
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'host-auth'))
    assert (workspace / TOOLCHAIN).is_dir()
    monkeypatch.setattr(workspace_assets, 'verify_assets',
                        lambda: {'tools/ts/src/cli.ts': workspace_assets.sha256(probe)})
    process = _run_science(workspace, workspace, 'tiangong-lci-tools', ['--help'], None)
    assert process.returncode == 0, process.stderr
    assert not (workspace / 'unauthorized.json').exists()
