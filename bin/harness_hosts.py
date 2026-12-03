"""Identity and observation shapes for the built-in managed adapters."""

from __future__ import annotations

from dataclasses import dataclass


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


MANAGEMENT_HOST = NativeHost('codex', 'thread', 'codex-app-server', 'native_rpc', 'S',
                             ('codex_adapter', 'CodexAdapter'), capabilities=frozenset({'author_review', 'native_goal'}))
HOSTS = {item.host: item for item in (
    MANAGEMENT_HOST,
    NativeHost('claude_code', 'session', 'claude-code-print', 'native_cli_json', 'D',
               ('native_hosts.claude_adapter', 'ClaudeAdapter')),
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


def supports(host, capability):
    selected = HOSTS.get(host)
    return selected is not None and capability in selected.capabilities


def is_observed_actor(host, kind):
    selected = HOSTS.get(host)
    return selected is not None and selected.kind == kind


def observed_shell_identity(environ):
    hints = []
    for item in HOSTS.values():
        if item.shell_env is not None:
            identity_key, marker_key, marker = item.shell_env
            if (identity := environ.get(identity_key)) and environ.get(marker_key) == marker:
                hints.append((item.host, item.kind, identity))
    # A shell hint can only help locate a matching retained observation.
    return hints[0] if len(hints) == 1 else None


def confirmed_not_started(observation, *, host, run_id, request_id, config_sha256, native_identity=None):
    if not isinstance(observation, dict) or host not in HOSTS:
        return False
    expected = {'schema': 'data-workspace.agent-runtime-observation.v1', 'source': 'adapter_exception',
                'host': host, 'run_id': run_id, 'request_id': request_id, 'config_sha256': config_sha256,
                'native_status': 'not_started', 'outcome': 'failed'}
    facts = observation.get('observation')
    if (not all(observation.get(key) == value for key, value in expected.items())
            or not isinstance(facts, dict) or facts.get('native_submission') != 'not_started'):
        return False
    if native_identity is None:
        return not observation.get('native_identity') and 'phase' not in facts
    ready_kind,phase=('thread','before_turn') if host=='codex' else ('session','before_prompt')
    return (host in ('codex','devin_cli') and native_identity.get('host') == host
            and native_identity.get('kind') == ready_kind and 'turn_id' not in native_identity
            and observation.get('native_identity') == native_identity and facts.get('phase') == phase)


class NativeStartRejected(Exception):
    """The adapter can establish that the original invocation never opened."""

    def __init__(self, category, exit_code=None, *, ready_thread=None, phase='before_turn'):
        super().__init__('Native invocation did not start: ' + category)
        self.observation = {'native_submission': 'not_started', 'category': category, 'exit_code': exit_code}
        self.ready_thread = ready_thread
        if ready_thread:
            self.observation['phase'] = phase


def bound_profile(root, path, *, source=None):
    """Freeze a shared profile with this installation's paths for native reads and resumes."""
    import hashlib
    import json
    import os
    from pathlib import Path
    import shutil
    import tempfile
    from env_run import load_runtime_config, runtime_config_path
    from workspace_files import safe_path

    root = Path(root).resolve()
    path = safe_path(root, path)
    if path.parent != root / '.control/profiles':
        return path
    profile = json.loads(source if source is not None else path.read_bytes())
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
            host.update(binary=str(contents / 'Resources/runtime/cli/bin/dsh'),
                        node=str(contents / 'MacOS/DeepSeek Harness'),
                        module_entry=str(contents / 'Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'),
                        dsh_home=str((root / Path(locations.get('dsh_home', home / '.dsh')).expanduser()).resolve()))
        elif adapter == 'devin-acp':
            executable = locations.get('devin') or shutil.which('devin') or home / '.local/bin/devin'
            host['binary'] = str((root / Path(executable).expanduser()).absolute())
        host['tool_path'] = tools

    raw = (json.dumps(profile, sort_keys=True, ensure_ascii=False, indent=2) + '\n').encode()
    digest = hashlib.sha256(raw).hexdigest()
    target = safe_path(root, root / '.control/installed-profiles' / (digest + '.json'), must_exist=False)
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


def effort_profile(root, path, raw, overrides, *, validate=()):
    """Prepare exact profile bytes and validate the selected native roles before installation."""
    import json
    from agent_runtime import select_config
    from agent_base import CapabilityUnavailable

    profile = json.loads(raw)
    for role, effort in overrides.items():
        if not isinstance(effort, str) or effort not in EFFORT_LEVELS:
            raise ValueError(f'Unsupported reasoning effort for {role}: {effort!r}')
        row = (profile.get('roles') or {}).get(role)
        if not isinstance(row, dict):
            raise ValueError(f'Selected profile does not configure role: {role}')
        row['effort'] = effort
    def encode():
        return (json.dumps(profile, sort_keys=True, ensure_ascii=False, indent=2) + '\n').encode()

    if overrides:
        raw = encode()
    for role in dict.fromkeys((*validate, *overrides)):
        try:
            config = select_config(root, path, raw, role)
            if config['host'].get('enabled') is not True:
                raise CapabilityUnavailable('Selected host is disabled.')
            adapter = config['host']['adapter']
            if adapter == 'dsh-headless' and config.get('effort') is not None:
                from dsh_headless import validate_reasoning_effort
                validate_reasoning_effort(config)
            if role in overrides and adapter == 'devin-acp':
                profile['roles'][role]['model'] = config['model']
                profile['roles'][role].pop('effort')
        except CapabilityUnavailable as exc:
            raise ValueError(str(exc)) from exc
    return encode() if overrides else raw


def install_effort_profile(root, raw):
    """Install the already validated bytes as an immutable content-addressed profile."""
    import hashlib
    import os
    from pathlib import Path
    import tempfile
    from workspace_files import safe_path

    root = Path(root).resolve()
    digest = hashlib.sha256(raw).hexdigest()
    target = safe_path(root, root / '.control/installed-profiles' / (digest + '.json'), must_exist=False)
    target.parent.mkdir(parents=True, exist_ok=True)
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
        raise ValueError('Materialized effort profile differs from its bound digest.')
    return target


def materialize_effort_profile(root, config_path, *, executor_effort=None, review_effort=None, role='executor'):
    """Bind a profile and apply explicit overrides to their exact native role."""
    bound = bound_profile(root, config_path)
    overrides = {name: effort for name, effort in ((role, executor_effort), ('scientific_reviewer', review_effort))
                 if effort is not None}
    if not overrides:
        return bound
    return install_effort_profile(root, effort_profile(root, bound, bound.read_bytes(), overrides))


def installed_program(root):
    """Select one local runtime. Explicit selections must resolve and match."""
    import hashlib
    from pathlib import Path
    from env_run import load_runtime_config, runtime_config_path
    from workspace_files import safe_path

    root = Path(root).resolve()
    runtime = load_runtime_config(root)[0] if runtime_config_path(root).is_file() else {}
    binding = runtime.get('programmatic_worker')
    if binding is None:
        return None
    if not isinstance(binding, dict) or not isinstance(binding.get('path'), str) or not binding['path'].strip():
        raise ValueError('runtime.programmatic_worker needs an explicit configuration path.')
    path = safe_path(root, binding['path'])
    source = path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if binding.get('sha256', digest) != digest:
        raise ValueError('The installed programmatic worker configuration differs from its selected digest.')
    bound = bound_profile(root, path, source=source)
    return {'path': str(bound), 'sha256': digest if bound == path else bound.stem}
