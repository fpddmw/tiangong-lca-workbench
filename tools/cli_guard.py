"""Hard mutation-sink redlines and canonical TIDAS dataset identity helpers."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_body(value: Any) -> Any:
    if isinstance(value, dict) and isinstance(value.get('json_ordered'), dict):
        inner = value['json_ordered']
        identity = body_identity(inner)
        if identity and all(value.get(key, expected) == expected
                            for key, expected in zip(('type', 'id', 'version'), identity)):
            return inner
    return value


def body_identity(body: Any) -> tuple[str, str, str] | None:
    if not isinstance(body, dict):
        return None
    body = canonical_body(body)
    for kind, key, info in (
        ('process', 'processDataSet', 'processInformation'),
        ('flow', 'flowDataSet', 'flowInformation'),
        ('source', 'sourceDataSet', 'sourceInformation'),
        ('contact', 'contactDataSet', 'contactInformation'),
        ('model', 'lifeCycleModelDataSet', 'lifeCycleModelInformation'),
    ):
        data = body.get(key)
        if not isinstance(data, dict):
            continue
        try:
            dsi = data[info]['dataSetInformation']
            admin = data['administrativeInformation']['publicationAndOwnership']
            ident = dsi.get('common:UUID') or dsi.get('UUID')
            version = admin.get('common:dataSetVersion') or admin.get('dataSetVersion')
        except (KeyError, TypeError, AttributeError):
            return None
        if isinstance(ident, str) and ident.strip() and isinstance(version, str) and version.strip():
            return (kind, ident.strip().lower(), version.strip())
    return None


def content_digest(body: Any, *, ordered: bool = False) -> str:
    raw = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=not ordered,
        separators=(',', ':'),
        allow_nan=False,
    ).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def public_argv(argv: list[str]) -> list[str]:
    if argv[:1] == ['--'] and argv[1:2] != ['--']:
        return argv[1:]
    if argv[:1] == ['--json'] and len(argv) > 1:
        tail = argv[1:]
        split = tail.index('--') if '--' in tail else len(tail)
        return [*tail[:split], '--json', *tail[split:]]
    return argv


def operation(argv: Any) -> str | None:
    if not isinstance(argv, list) or any(not isinstance(a, str) for a in argv):
        return None
    argv = public_argv(argv)
    if len(argv) >= 3 and argv[0] == 'dataset' and argv[2] in ('validate', 'create', 'save', 'get', 'delete', 'publish'):
        return ' '.join(argv[:3])
    if argv[:3] == ['dataset', 'model', 'result-group']:
        return 'dataset model result-group'
    if len(argv) >= 2 and argv[0] == 'review' and argv[1] in ('submit', 'resubmit'):
        return ' '.join(argv[:2])
    return None


def operation_effect(argv: Any, body: Any = None) -> str | None:
    action = operation(argv)
    if not action:
        return None
    args = public_argv(list(argv))[len(action.split()):]
    options = args[:args.index('--')] if '--' in args else args
    if action.endswith((' get', ' validate')) or any(flag in options for flag in ('--help', '-h')):
        return 'read_only'
    if action == 'dataset model result-group':
        return 'read_only' if isinstance(body, dict) and body.get('action') in ('inspect', 'recover') else 'possible_write'
    if '--dry-run' in options:
        return 'read_only'
    return 'possible_write'


def enforce_launcher_redlines(argv: list[str], *, allow_state0_persist: bool = False) -> None:
    """Block irreversible remote mutations and bypass writes at the CLI launcher."""
    normalized = public_argv(argv)
    op = operation(normalized)
    if not op:
        return
    effect = operation_effect(normalized)
    if effect == 'read_only':
        return
    if op.endswith(' publish'):
        raise ValueError('Hard redline: dataset publish is disabled in workbench launch.py; human operator owns publication.')
    if op.endswith(' delete'):
        raise ValueError('Hard redline: dataset delete is disabled in workbench launch.py; human operator owns deletion.')
    if op in ('review submit', 'review resubmit'):
        raise ValueError('Hard redline: live review submit/resubmit is disabled in workbench launch.py; --dry-run remains allowed.')
    if op == 'dataset model result-group':
        raise ValueError('Hard redline: dataset model result-group write is disabled without explicit inspect/recover or human operator control.')
    if (op.endswith(' create') or op.endswith(' save')) and not allow_state0_persist:
        raise ValueError(
            'Hard redline: direct dataset create/save from worker CLI is blocked. '
            'Use persist_card (bin/persist_card.py) after independent PASS review and closure gate checks.'
        )
