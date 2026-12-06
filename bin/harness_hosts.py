"""Host registry, portable profile binding, and role config loader."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from agent_base import CapabilityUnavailable, RuntimeError, digest


@dataclass(frozen=True)
class NativeHost:
    host: str
    kind: str
    adapter: str
    source: str
    route: str
    implementation: tuple[str, str]
    managed_entry: str | None = None
    shell_env: tuple[str, str, str] | None = None
    capabilities: frozenset[str] = frozenset()


HOSTS = {item.host: item for item in (
    NativeHost('codex', 'thread', 'codex-app-server', 'native_rpc', 'S',
               ('codex_adapter', 'CodexAdapter'), capabilities=frozenset({'author_review', 'native_goal'})),
    NativeHost('claude_code', 'session', 'claude-code-print', 'native_cli_json', 'D',
               ('native_hosts.claude_adapter', 'ClaudeAdapter')),
    NativeHost('openai_responses', 'response', 'openai-responses', 'native_api', 'API',
               ('native_hosts.openai_responses_adapter', 'OpenAIResponsesAdapter')),
    NativeHost('deepseek_harness', 'session', 'dsh-headless', 'native_cli_json', 'DSH',
               ('dsh_headless', 'DeepSeekAdapter'), managed_entry='headless', shell_env=('DSH_SESSION_ID', 'DSH_SHELL', '1'),
               capabilities=frozenset({'author_review', 'native_goal', 'interrupted_resume', 'tracked_processes'})),
    NativeHost('devin_cli', 'session', 'devin-acp', 'native_rpc', 'DEVIN',
               ('devin_adapter', 'DevinAdapter'),
               capabilities=frozenset({'author_review', 'interrupted_resume', 'tracked_processes'})),
)}
ADAPTERS = {item.adapter: item for item in HOSTS.values()}
ADAPTER_HOSTS = {adapter: item.host for adapter, item in ADAPTERS.items()}
ROUTE_ADAPTERS = {item.route: item.adapter for item in HOSTS.values()}
EFFORT_LEVELS = ('off', 'low', 'medium', 'high', 'xhigh', 'max')
ROLES = ('global_main', 'task_lead', 'executor', 'scientific_reviewer', 'maintainer')
CONFIG_SCHEMA = 'data-workspace.agent-runtime-config.v1'


def supports(host, capability_name):
    selected = HOSTS.get(host)
    return selected is not None and capability_name in selected.capabilities


class NativeStartRejected(Exception):
    """Raised when a native host fails cleanly before starting or mutating state."""

    def __init__(self, category, exit_code=None, *, ready_thread=None, phase='before_turn'):
        super().__init__('Native invocation did not start: ' + category)
        self.category = category
        self.observation = {'native_submission': 'not_started', 'category': category, 'exit_code': exit_code}
        self.ready_thread = ready_thread
        if ready_thread:
            self.observation['phase'] = phase


def render_bound_profile(root, path, *, source=None):
    """Resolve host binaries and expanded paths for a profile cleanly in memory."""
    from env_run import load_runtime_config, runtime_config_path
    from workspace_files import safe_path

    root = Path(root).resolve()
    path = safe_path(root, path)
    raw_source = source if source is not None else path.read_bytes()
    if path.parent != root / '.control/profiles':
        return raw_source, hashlib.sha256(raw_source).hexdigest(), path
    profile = json.loads(raw_source)
    if any(host.get('adapter') == 'openai-responses' for host in profile['hosts'].values()):
        from native_hosts.openai_responses_adapter import reject_inline_keys
        reject_inline_keys(profile)
    runtime = load_runtime_config(root)[0] if runtime_config_path(root).is_file() else {}
    locations = runtime.get('host_paths', {})
    home = Path.home()
    tools = [str(root / '.venv/bin')]
    if runtime.get('node'):
        tools.append(str((root / runtime['node']).parent))
    tools.append(str(home / '.local/bin'))
    for host in profile['hosts'].values():
        adapter = host['adapter']
        if adapter == 'dsh-headless':
            app = locations.get('dsh_app')
            if not app:
                user_app = home / 'Applications/DeepSeek Harness.app'
                app = user_app if user_app.is_dir() else '/Applications/DeepSeek Harness.app'
            contents = (root / Path(app).expanduser()).resolve() / 'Contents'
            host.update(
                binary=str(contents / 'Resources/runtime/cli/bin/dsh'),
                node=str(contents / 'MacOS/DeepSeek Harness'),
                module_entry=str(contents / 'Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'),
                dsh_home=str((root / Path(locations.get('dsh_home', home / '.dsh')).expanduser()).resolve()),
            )
        elif adapter == 'devin-acp':
            executable = locations.get('devin') or shutil.which('devin') or home / '.local/bin/devin'
            host['binary'] = str((root / Path(executable).expanduser()).absolute())
        elif adapter == 'openai-responses':
            python = root / '.venv/bin/python'
            host['binary'] = str(python) if shutil.which(str(python)) else sys.executable
            key_file = host.get('api_key_file')
            if isinstance(key_file, str) and key_file.strip() and '\x00' not in key_file:
                host['api_key_file'] = str((root / Path(key_file).expanduser()).resolve())
        elif adapter in {'codex-app-server', 'claude-code-print'}:
            command, path_field = ('codex', 'codex_home') if adapter == 'codex-app-server' else ('claude', 'settings_file')
            executable = locations.get(command) or host.get('binary') or command
            if not locations.get(command) and executable == command and shutil.which(command) is None:
                if command == 'codex':
                    candidates = (
                        '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex',
                        '/Applications/Codex.app/Contents/Resources/codex',
                    )
                    executable = next((candidate for candidate in candidates if shutil.which(candidate)), command)
                else:
                    executable = home / '.local/bin/claude'
            if isinstance(executable, (str, Path)) and os.path.dirname(executable):
                executable = str((root / Path(executable).expanduser()).absolute())
            host['binary'] = executable
            configured_path = host.get(path_field)
            if isinstance(configured_path, str) and configured_path.strip() and '\x00' not in configured_path:
                host[path_field] = str((root / Path(configured_path).expanduser()).resolve())
        host['tool_path'] = tools

    raw = (json.dumps(profile, sort_keys=True, ensure_ascii=False, indent=2) + '\n').encode()
    digest_val = hashlib.sha256(raw).hexdigest()
    target = safe_path(root, root / '.control/installed-profiles' / (digest_val + '.json'), must_exist=False)
    return raw, digest_val, target


def bound_profile(root, path, *, source=None):
    """Freeze a shared profile with local host paths into .control/installed-profiles/."""
    from workspace_files import safe_path

    root = Path(root).resolve()
    raw, _digest, target = render_bound_profile(root, path, source=source)
    if target.parent != root / '.control/installed-profiles':
        return target
    target.parent.mkdir(exist_ok=True)
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                pass
    if target.read_bytes() != raw:
        raise ValueError('Installed profile differs from its bound digest.')
    return target


def installed_program(root):
    """Resolve and bind runtime.local.json's programmatic_worker profile if configured."""
    from env_run import load_runtime_config, runtime_config_path
    from workspace_files import safe_path

    root = Path(root).resolve()
    if not runtime_config_path(root).is_file():
        return None
    spec, _ = load_runtime_config(root)
    pw = spec.get('programmatic_worker')
    if not isinstance(pw, dict) or not isinstance(pw.get('path'), str) or not pw['path'].strip():
        return None
    raw_path = safe_path(root, pw['path'])
    expected_sha = pw.get('sha256')
    if expected_sha is not None and hashlib.sha256(raw_path.read_bytes()).hexdigest() != expected_sha:
        raise ValueError('Programmatic worker profile does not match selected digest.')
    target = bound_profile(root, raw_path)
    return {'path': str(target), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}


def adapter_type(name):
    if name not in ADAPTERS:
        raise CapabilityUnavailable(f'Unsupported host adapter: {name}')
    module, implementation = ADAPTERS[name].implementation
    return getattr(importlib.import_module(module), implementation)


def select_config(root, path, raw, role):
    """Validate and resolve a role configuration from raw profile bytes."""
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get('schema') != CONFIG_SCHEMA or not isinstance(value.get('version'), str):
        raise RuntimeError('Expected a versioned agent runtime configuration.')
    if type(value.get('programmatic', False)) is not bool:
        raise RuntimeError('Runtime programmatic selection must be a boolean.')
    roles, hosts, providers = (value.get(key) for key in ('roles', 'hosts', 'providers'))
    if not all(isinstance(container, dict) for container in (roles, hosts, providers)):
        raise RuntimeError('Runtime roles, hosts and providers must be configuration objects.')
    if role not in ROLES:
        raise RuntimeError('Unknown organizational role.')
    if role not in roles:
        raise CapabilityUnavailable('The selected organizational role has no runtime profile: ' + role)
    row = roles[role]
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k] for k in ('host', 'provider', 'model')):
        raise RuntimeError('The selected role needs explicit host, provider and model identifiers.')
    if row['host'] not in hosts or row['provider'] not in providers:
        raise RuntimeError('Selected role references an unknown host or provider.')
    profile = row.get('profile', 'read-only-evidence')
    if profile not in ('native-workspace', 'read-only-evidence'):
        raise CapabilityUnavailable('Unsupported role tool profile.')
    if role == 'scientific_reviewer' and profile == 'native-workspace':
        raise CapabilityUnavailable('Independent reviewers use read-only-evidence.')
    selected = {**row, 'profile': profile}
    host, provider = hosts[selected['host']], providers[selected['provider']]
    if not isinstance(host, dict) or not isinstance(provider, dict):
        raise RuntimeError('Host and provider configurations must be objects.')
    if host.get('adapter') not in ADAPTER_HOSTS:
        raise CapabilityUnavailable('Configured host has no implemented adapter.')
    if host['adapter'] == 'openai-responses':
        from native_hosts.openai_responses_adapter import reject_inline_keys
        reject_inline_keys(value)
        if 'binary' not in host:
            python = str(Path(root) / '.venv/bin/python')
            host = {**host, 'binary': shutil.which(python) or sys.executable}
    binary = host.get('binary')
    if not isinstance(binary, str) or not binary or '\x00' in binary:
        raise RuntimeError('Host binary must be an explicit executable path or name.')
    selected.update(
        role=role,
        host_id=selected['host'],
        host=host,
        provider_id=selected['provider'],
        provider=provider,
        config_version=value['version'],
        programmatic=value.get('programmatic', False),
        config_ref={'path': str(path), 'sha256': digest(raw)},
    )
    if selected.get('profile') == 'native-workspace':
        policy = selected.get('native_policy')
        if not isinstance(policy, dict):
            raise RuntimeError('Native worker needs an explicit host tool policy.')
    adapter_type(host['adapter']).configure(root, selected)
    return selected


def load_config(root, path, role):
    path = bound_profile(root, path)
    return select_config(root, path, path.read_bytes(), role)


def capability(config):
    adapter = adapter_type(config['host']['adapter'])
    return {
        'host': config['host_id'],
        'adapter': config['host']['adapter'],
        'configured_model': config['model'],
        'configured_provider': config['provider_id'],
        'enabled': config['host'].get('enabled') is True,
        'executable_found': shutil.which(config['host']['binary']) is not None,
        'profile': config.get('profile', 'read-only-evidence'),
        'tool_boundary': adapter.tool_boundary,
        'capabilities': sorted(HOSTS[ADAPTER_HOSTS[config['host']['adapter']]].capabilities),
    }


def adapter_for(root, config):
    if config['host'].get('enabled') is not True:
        raise CapabilityUnavailable('Configured host is disabled; no native invocation admitted.')
    if not shutil.which(config['host']['binary']):
        raise CapabilityUnavailable('Configured host executable is unavailable in this environment.')
    return adapter_type(config['host']['adapter'])(root, config)
