#!/usr/bin/env python3
"""Read the current policy, principles and workspace route catalogue."""
import argparse
import json
import re
import sys
from pathlib import Path
from execution_lease import atomic_json
import workspace_files as files

ROOT = Path(__file__).resolve().parent.parent


class ContextError(ValueError):
    pass


def parse(payload, fmt, label):
    try:
        if fmt == "jsonl":
            result = [json.loads(line) for line in payload.splitlines() if line.strip()]
            if not all(isinstance(item, dict) for item in result):
                raise ContextError("Expected object rows.")
            return result
        if fmt == "json":
            result = json.loads(payload)
            if not isinstance(result, dict):
                raise ContextError("Expected object.")
            return result
        if fmt == "text":
            return payload.decode("utf-8")
        raise ContextError("Unsupported format.")
    except (UnicodeError, ValueError) as exc:
        raise ContextError(f"Invalid structured source: {label}.") from exc


def principles_projection(root, policy):
    """Read the selected original guidance; historical approval is separate evidence."""
    config = policy.get('data_principles')
    if not config:
        return None
    raw, ref = source_ref(root, config['document']['path'], 'data principles')
    return {'document': ref, 'text': raw.decode('utf-8'),
            'authorization': config.get('authorization'),
            'integrity': 'Current original document read; historical authorization retained as a separate reference.'}


def relative_path(value, label):
    """Validate untrusted manifest paths before touching the filesystem."""
    if not isinstance(value, str) or not value or any(ord(c) < 32 for c in value):
        raise ContextError(f"Invalid path: {label}.")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value == ".":
        raise ContextError(f"Expected normalized project-relative path: {label}.")
    if files.is_credential_path(path) or '.git' in path.parts:
        raise ContextError(f"Credential or private path is forbidden: {label}.")
    return path


def safe_path(root, value, label, directory=False):
    relative = relative_path(value, label)
    try:
        path = files.safe_path(root, relative, must_exist=not directory)
        relative_path(str(path.relative_to(Path(root).resolve())), label)
        if not (path.is_dir() if directory else path.is_file()):
            raise ContextError(f"Wrong path type: {label}.")
        return path
    except (OSError, files.ProductionError) as exc:
        raise ContextError(f"Missing source: {label}; no files are initialized.") from exc


def source_ref(root, value, label, expected=None, max_bytes=None):
    path = safe_path(root, value, label)
    if max_bytes is None:
        payload = path.read_bytes()
    else:
        # Only callers with an explicitly bounded local operation opt in.
        with path.open('rb') as stream:
            payload = stream.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ContextError(f"Oversized source: {label}.")
    digest = files.sha256(payload)
    if expected is not None and (not isinstance(expected, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected) or digest != expected):
        raise ContextError(f"Changed or invalid source: {label}; select evidence explicitly.")
    return payload, {"path": value, "sha256": digest}


def policy_value(policy, key):
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", key):
        raise ContextError("Policy key must be a dot-separated object key or list index.")
    value = policy
    try:
        for part in key.split("."):
            if isinstance(value, list):
                if not part.isdecimal() or str(int(part)) != part:
                    raise KeyError(part)
                value = value[int(part)]
            elif isinstance(value, dict):
                value = value[part]
            else:
                raise KeyError(part)
        return value
    except (KeyError, IndexError) as exc:
        raise ContextError(f"Unknown policy key: {key}.") from exc


def selected_policy(policy, key, sources):
    return {"schema": "data-workspace.policy-selection.v1", "source": sources["policy"], "key": key,
            "value": policy_value(policy, key),
            "authority": "Exact selected policy subtree; check bound source evidence and current native state before action."}


def route_matches_query(route, terms):
    text = " ".join([route["id"], route["path"], *route["keywords"]]).casefold()
    return all(bool(re.search(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", text))
               if re.fullmatch(r"[0-9]+", term) else term in text for term in terms)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--role', help='Optional reader label; grants no role or operation permission.')
    parser.add_argument('--query')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--output')
    parser.add_argument('--json', action='store_true', help='Output is always JSON original-record data.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--principles', action='store_true')
    mode.add_argument('--policy-key')
    mode.add_argument('--routes', action='store_true')
    mode.add_argument('--scope')
    mode.add_argument('--package', help='Read the current central package and member receipts')
    parser.add_argument('--include-history', action='store_true')
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if not 1 <= args.limit <= 100 or args.offset < 0:
            raise ValueError('Use limit 1..100 and a nonnegative offset.')
        if args.principles or args.policy_key:
            raw, source = source_ref(root, '.control/policy.json', 'current policy')
            policy = parse(raw, 'json', 'current policy')
            value = ({'data_principles': principles_projection(root, policy), 'source': source} if args.principles
                     else selected_policy(policy, args.policy_key, {'policy': source}))
        elif args.package:
            from central_packages import show_package
            from demand_adapters.base import DemandError
            from demand_adapters.package_board import open_package_board
            from demand_archive import validate_demand_id
            validate_demand_id(args.package)
            try:
                board, config = open_package_board(root)
                value = show_package(board, config, args.package)
            except DemandError as exc:
                raise ContextError(str(exc)) from exc
        else:
            raw, source = source_ref(root, '.control/agent.json', 'route catalogue')
            routes = parse(raw, 'json', 'route catalogue')['routes']
            selected = [r for r in routes if r['id'] == args.scope] if args.scope else [
                r for r in routes if (args.include_history or r['kind'] != 'history')
                and route_matches_query(r, (args.query or '').casefold().split())]
            if args.scope and not selected:
                raise ValueError('No route with the selected id.')
            value = {'source': source, 'routes': selected[args.offset:args.offset + args.limit],
                     'total': len(selected), 'offset': args.offset,
                     'next_offset': args.offset + args.limit if args.offset + args.limit < len(selected) else None}
            if not (args.routes or args.scope):
                value.update(schema='data-workspace.daily-context.v1', workspace=str(root),
                             role=args.role, entry=str(root / 'AGENTS.md'))
        if args.output:
            relative = relative_path(args.output, 'context output')
            output = root / relative
            if (output.resolve() != output or not output.is_relative_to(root / 'workspace')
                    or output.suffix != '.json'):
                raise ContextError('Context output must be a regular JSON path under workspace/.')
            atomic_json(output, value)
            value = {'output': str(output), 'sha256': files.sha256(output.read_bytes())}
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, KeyError, TypeError, OSError, UnicodeError) as exc:
        print(json.dumps({'status': 'unavailable', 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
