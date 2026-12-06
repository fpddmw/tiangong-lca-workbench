#!/usr/bin/env python3
"""Select the installed tool and role environment; native tools own their commands."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from env_run import load_runtime_config, read_env, role_env, tool_environment, tool_cwd

ROOT = Path(__file__).resolve().parent.parent
CLI_PATH_FLAGS = frozenset({
    '--input',
    '--output',
    '--reference-documents',
    '--references',
    '--manifest',
    '--file',
})


def public_argv(argv):
    # Match the installed CLI's outer argument normalization.
    if argv[:1] == ['--'] and argv[1:2] != ['--']:
        return argv[1:]
    if argv[:1] == ['--json'] and len(argv) > 1:
        tail = argv[1:]
        split = tail.index('--') if '--' in tail else len(tail)
        return [*tail[:split], '--json', *tail[split:]]
    return argv


def operation(argv):
    """Only actual public dataset/review operations; never auth responses."""
    if not isinstance(argv, list) or any(not isinstance(a, str) for a in argv):
        return None
    argv = public_argv(argv)
    if len(argv) >= 3 and argv[0] == 'dataset' and argv[2] in ('validate','create','save','get','delete','publish'):
        return ' '.join(argv[:3])
    if argv[:3] == ['dataset', 'model', 'result-group']:
        return 'dataset model result-group'
    if len(argv) >= 2 and argv[0] == 'review' and argv[1] in ('submit', 'resubmit'):
        return ' '.join(argv[:2])
    return None


def operation_effect(argv, body=None):
    """Classify the actual public invocation before trusting its command name."""
    action = operation(argv)
    if not action:
        return None
    args = public_argv(argv)[len(action.split()):]
    options = args[:args.index('--')] if '--' in args else args
    if action.endswith((' get',' validate')) or any(flag in options for flag in ('--help','-h')):
        return 'read_only'
    if action == 'dataset model result-group':
        return 'read_only' if isinstance(body,dict) and body.get('action') in ('inspect','recover') else 'possible_write'
    if '--dry-run' in options:
        return 'read_only'
    return 'possible_write'


def enforce_role_cli_guard(role, argv, *, explicitly_authorized=False):
    public = public_argv(list(argv))
    effect = operation_effect(public)
    head = public[:4]
    dataset_kind = head[1] if len(head) >= 2 and head[0] == 'dataset' else ''
    dataset_verb = head[2] if len(head) >= 3 and head[0] == 'dataset' else ''
    review_submit = len(head) >= 2 and head[0] == 'review' and head[1] in ('submit', 'resubmit')
    mutation = (head[:1] == ['dataset'] and dataset_verb in
                ('create', 'save', 'delete', 'submit', 'resubmit', 'publish')) or review_submit
    result_group = public[:3] == ['dataset', 'model', 'result-group']
    if role in ('reviewer', 'auditor', 'arbiter_planner', 'research'):
        if mutation or (result_group and effect != 'read_only') or effect == 'possible_write':
            raise PermissionError(f'Role {role} cannot perform remote mutations')
    if role == 'flow_reviewer' and effect == 'possible_write':
        if dataset_verb in ('delete', 'publish') or (
                dataset_verb in ('create', 'save') and dataset_kind != 'flow'):
            raise PermissionError('Role flow_reviewer is restricted to flow governance')
    if role == 'batch_submitter' and effect == 'possible_write':
        if dataset_verb in ('create', 'save', 'delete', 'publish'):
            raise PermissionError('Role batch_submitter is restricted to managed review submissions')
    if role in ('author', 'editor') and not explicitly_authorized and effect == 'possible_write':
        if review_submit or (head[:1] == ['dataset'] and dataset_verb == 'publish'):
            raise PermissionError(f'Role {role} requires separate authorization for submission/publication')


def _resolve_cli_path(value: str, caller_cwd: Path) -> str:
    if not value or value == '-':
        return value
    candidate = Path(value)
    if candidate.is_absolute():
        return value
    return str((caller_cwd / candidate).resolve())


def normalize_cli_path_args(argv: list[str], caller_cwd: Path | None = None) -> list[str]:
    """Resolve relative file-path CLI arguments against caller_cwd before running inside tool_cwd (work/)."""
    base = Path(caller_cwd).resolve() if caller_cwd is not None else Path.cwd().resolve()
    normalized: list[str] = []
    expect_path = False
    for arg in argv:
        if expect_path:
            normalized.append(_resolve_cli_path(arg, base))
            expect_path = False
            continue
        if arg in CLI_PATH_FLAGS:
            normalized.append(arg)
            expect_path = True
            continue
        matched = False
        for flag in CLI_PATH_FLAGS:
            prefix = flag + '='
            if arg.startswith(prefix):
                normalized.append(prefix + _resolve_cli_path(arg[len(prefix):], base))
                matched = True
                break
        if not matched:
            normalized.append(arg)
    return normalized


def prepare_tool(root, role, surface):
    spec, _ = load_runtime_config(root)
    cwd = tool_cwd(root)
    envfile = root / '.env'
    env = tool_environment(root, role_env(role, read_env(envfile) if envfile.exists() else {}, root))
    if surface == 'cli':
        cli_rel = spec.get('cli')
    elif surface == 'ai':
        cli_rel = spec.get('ai_cli')
    else:
        cli_rel = spec.get('foundry_runtime_cli') or spec.get('cli')
    if not cli_rel:
        raise ValueError(f'{surface} executable is not configured in local runtime config')
    return spec, [str(root / spec['node']), str(root / cli_rel)], env, cwd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--role', choices=['editor', 'manager', 'research', 'author', 'reviewer', 'auditor',
                                         'arbiter_planner', 'flow_reviewer', 'batch_submitter'], default='editor')
    parser.add_argument('surface', choices=['cli', 'ai', 'foundry', 'utilities'])
    parser.add_argument('argv', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    argv = args.argv[1:] if args.argv and args.argv[0] == '--' else args.argv
    if not argv:
        raise ValueError('Explicit public command required')
    if args.surface == 'utilities':
        from utilities_tools import run
        raise SystemExit(run(ROOT, argv))
    caller_cwd = Path.cwd().resolve()
    argv = normalize_cli_path_args(argv, caller_cwd=caller_cwd)
    if args.surface == 'cli':
        enforce_role_cli_guard(args.role, argv)
    spec, command, env, cwd = prepare_tool(ROOT, args.role, args.surface)
    if args.surface == 'foundry':
        manifest = ROOT / spec['manifest']
        if hashlib.sha256(manifest.read_bytes()).hexdigest() != spec['manifest_sha256']:
            raise ValueError('Original Foundry runtime manifest changed')
        command += ['runtime', 'exec', '--manifest', str(manifest), '--manifest-sha256', spec['manifest_sha256'],
                    '--cache-dir', str(ROOT / spec['cache']), '--entry', 'foundry',
                    '--cwd', str(ROOT / spec['foundry_workspace']), '--']
    raise SystemExit(subprocess.call(command + argv, env=env, cwd=cwd))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        sys.exit(1)
