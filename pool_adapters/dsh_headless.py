import json
import os
from pathlib import Path
import subprocess

from ._common import CapabilityUnavailable

MODULE = Path(__file__).with_name("dsh_native.mjs")


def command(binary: str) -> list[str]:
    return [binary, "--profile", "headless", "--json", "--approval-policy", "never",
            "--permission-mode", "danger-full-access"]


def query_session(host, native, cwd, *, env=None):
    """Read an exact persisted Session without auth, new turns or write handles."""
    if not native.get('turn_id') or not host.get('node') or not host.get('binary'):
        return {'read_observation_issue': 'Original native turn or query executable unavailable'}
    try:
        desktop = host.get('launch_mode') == 'desktop-cli'
        env = dict(os.environ if env is None else env)
        if desktop:
            env['ELECTRON_RUN_AS_NODE'] = '1'
        command = [host['node'], '--expose-internals'] if desktop else [host['node']]
        module_entry = host['module_entry'] if desktop else host['binary']
        call = subprocess.run(command + [str(MODULE), '--query', module_entry,
            str(Path(host['dsh_home']) / 'sessions'), native['id'], native['turn_id']],
            cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
        doc = json.loads(call.stdout)
        if not isinstance(doc, dict):
            return {'read_observation_issue': 'Native result is not an observation'}
        if call.returncode:
            doc.setdefault('read_observation_issue', 'Native query failed')
        return doc
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        return {'read_observation_issue': type(exc).__name__}


def _total_usage(steps, usage):
    if not steps or set(usage) != steps or any(not isinstance(row, dict) for row in usage.values()):
        return None
    fields = {'inputTokens': 'input_tokens', 'outputTokens': 'output_tokens', 'totalTokens': 'total_tokens',
              'cacheReadTokens': 'cached_input_tokens', 'cacheWriteTokens': 'cache_write_input_tokens',
              'reasoningTokens': 'reasoning_output_tokens'}
    return {field: sum(row[key] for row in usage.values()) for key, field in fields.items()
            if all(type(row.get(key)) is int and row[key] >= 0 for row in usage.values())} or None

def validate_reasoning_effort(config):
    """Read the selected model declaration in the native headless profile."""
    host = config['host']
    profile = Path(host['dsh_home']) / 'profiles/headless'
    provider = config['provider']['dsh_provider']
    model = config['model']
    declaration = None
    try:
        for path in (profile / 'cordis.yml', profile / 'cordis.patch.yml'):
            if not path.is_file():
                continue
            try:
                entries = json.loads(path.read_bytes())
            except ValueError:
                # Use the YAML dependency shipped with this exact host. This
                # reads its local profile only and opens no native Session.
                env = {"PATH": "/usr/bin:/bin"}
                if host.get('launch_mode') == 'desktop-cli':
                    env['ELECTRON_RUN_AS_NODE'] = '1'
                reply = subprocess.run([host['node'], '-e',
                    'const yaml = require("node:module").createRequire(process.argv[1])("js-yaml");'
                    'const fs = require("node:fs");'
                    'const rows = yaml.load(fs.readFileSync(process.argv[2], "utf8"));'
                    'const provider = process.argv[3];'
                    'console.log(JSON.stringify(rows.filter(r => r.id === "llm-pi-ai").map(r => '
                    '({id:r.id, disabled:r.disabled, config:{providers:{[provider]: '
                    '{models:r.config?.providers?.[provider]?.models?.map(m => '
                    '({id:m.id, reasoningEfforts:m.reasoningEfforts}))}}}}))));',
                    host.get('module_entry', host['binary']), str(path), provider],
                    env=env, capture_output=True, timeout=5, check=True)
                entries = json.loads(reply.stdout)
            for entry in entries:
                if entry.get('id') != 'llm-pi-ai':
                    continue
                native_provider = ((entry.get('config') or {}).get('providers') or {}).get(provider) or {}
                if 'models' in native_provider:
                    models = [row for row in native_provider['models'] if row.get('id') == model]
                    declaration = models[0] if len(models) == 1 else None
                if entry.get('disabled') is True:
                    declaration = None
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError) as exc:
        raise CapabilityUnavailable(f'Cannot verify native DSH effort for {provider}/{model}.') from exc
    if declaration is None:
        raise CapabilityUnavailable(f'No verifiable native DSH model declaration for {provider}/{model}.')
    efforts = declaration.get('reasoningEfforts')
    allowed = set(efforts) if isinstance(efforts, dict) else set()
    if config['effort'] not in allowed:
        options = ', '.join(sorted(allowed)) or 'none declared'
        raise CapabilityUnavailable(f'Unsupported DSH reasoning effort {config["effort"]!r} for '
                                    f'{provider}/{model}. Native declaration: {options}.')

