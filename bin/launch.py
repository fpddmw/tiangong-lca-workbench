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
    parser.add_argument('--role', choices=['editor', 'manager', 'research'], default='editor')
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
        from delivery_evidence import authorize_review_launcher
        authorize_review_launcher(argv)
    spec, command, env, cwd = prepare_tool(ROOT, args.role, args.surface)
    if args.surface == 'foundry':
        manifest = ROOT / spec['manifest']
        if hashlib.sha256(manifest.read_bytes()).hexdigest() != spec['manifest_sha256']:
            raise ValueError('Original Foundry runtime manifest changed')
        command += ['runtime', 'exec', '--manifest', str(manifest), '--manifest-sha256', spec['manifest_sha256'],
                    '--cache-dir', str(ROOT / spec['cache']), '--entry', 'foundry',
                    '--cwd', str(ROOT / spec['foundry_workspace']), '--']
    if args.surface == 'cli':
        from delivery_evidence import execute_native
        raise SystemExit(execute_native(ROOT,command,argv,env=env,cwd=cwd))
    raise SystemExit(subprocess.call(command + argv, env=env, cwd=cwd))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        sys.exit(1)
