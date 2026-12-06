#!/usr/bin/env python3
"""Initialize and diagnose machine-local workspace configuration without exposing secrets."""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from demand_adapters.base import DemandConfigError, validate_operator_handle  # noqa: E402
from env_run import accounts_config_path, load_accounts_config, load_runtime_config, read_env, role_env, runtime_config_path, resolve_role_account  # noqa: E402
from agent_execution.pools import load_pools_config  # noqa: E402
import lca_gate  # noqa: E402


PLACEHOLDER_MARKERS = ('<', '>', 'replace_with_')


def _is_placeholder(value):
    if not isinstance(value, str) or not value.strip():
        return True
    return any(marker in value for marker in PLACEHOLDER_MARKERS)


def _set_env_key(env_path, key, value):
    """Set or replace a single KEY=VALUE line in .env atomically while preserving 0600 mode."""
    pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=")
    lines = env_path.read_text(encoding='utf-8').splitlines(keepends=True) if env_path.exists() else []
    out_lines = []
    replaced = False
    for line in lines:
        if pattern.match(line):
            if not replaced:
                out_lines.append(f"{key}={value}\n")
                replaced = True
        else:
            out_lines.append(line)
    if not replaced:
        if out_lines and not out_lines[-1].endswith('\n'):
            out_lines[-1] += '\n'
        out_lines.append(f"{key}={value}\n")

    tmp_path = env_path.with_name(f".{env_path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.writelines(out_lines)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, env_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def init_local(root, *, assignee=None):
    """Create missing machine-local config files from tracked templates; never overwrite existing files."""
    root = Path(root).resolve()
    clean_assignee = validate_operator_handle(assignee) if assignee is not None else None
    created = []
    skipped = []
    updated = []

    env_target = root / '.env'
    env_template = root / '.env.example'
    if env_target.exists():
        skipped.append({'path': '.env', 'reason': 'already_exists'})
    elif env_template.is_file():
        shutil.copyfile(env_template, env_target)
        os.chmod(env_target, 0o600)
        created.append({'path': '.env', 'from': '.env.example', 'mode': '0600'})
    else:
        skipped.append({'path': '.env', 'reason': 'template_missing'})

    if clean_assignee is not None and env_target.is_file():
        _set_env_key(env_target, 'DEMAND_ASSIGNEE', clean_assignee)
        updated.append({'path': '.env', 'key': 'DEMAND_ASSIGNEE', 'value': clean_assignee, 'mode': '0600'})

    pairs = (
        ('.control/runtime.template.json', '.control/runtime.local.json', '.control/runtime.json'),
        ('.control/accounts.template.json', '.control/accounts.local.json', '.control/accounts.json'),
    )
    for template_rel, local_rel, legacy_rel in pairs:
        local_target = root / local_rel
        legacy_target = root / legacy_rel
        template_path = root / template_rel
        if local_target.exists():
            skipped.append({'path': local_rel, 'reason': 'already_exists'})
        elif legacy_target.exists():
            skipped.append({'path': local_rel, 'reason': f'using_existing:{legacy_rel}'})
        elif template_path.is_file():
            local_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(template_path, local_target)
            created.append({'path': local_rel, 'from': template_rel})
        else:
            skipped.append({'path': local_rel, 'reason': 'template_missing'})

    payload = {'schema': 'data-workspace.local-init.v1', 'created': created, 'skipped': skipped}
    if updated:
        payload['updated'] = updated
    return payload


def _check_env(root):
    path = root / '.env'
    if not path.exists():
        return {'status': 'missing', 'path': '.env', 'configured_roles': [], 'hint': 'Run python3 bin/setup_local.py --init and fill .env (chmod 0600).'}
    try:
        info = path.lstat()
        mode = stat.S_IMODE(info.st_mode)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (mode & 0o077):
            return {'status': 'insecure_permissions', 'path': '.env', 'mode': oct(mode), 'hint': 'Run chmod 600 .env'}
        values = read_env(path)
    except (OSError, ValueError) as exc:
        return {'status': 'invalid', 'path': '.env', 'error': str(exc)}
    nonempty = {k for k, v in values.items() if isinstance(v, str) and v.strip()}
    roles = set()
    if 'DATA_EDITOR_SESSION_FILE' in nonempty and 'TIANGONG_LCA_API_BASE_URL' in nonempty:
        roles.add('editor')
    if 'DATA_MANAGER_SESSION_FILE' in nonempty and 'TIANGONG_LCA_API_BASE_URL' in nonempty:
        roles.add('manager')
    if 'TIANGONG_LCA_API_BASE_URL' in nonempty:
        try:
            accounts, _ = load_accounts_config(root)
            bindings = accounts.get('role_bindings') if isinstance(accounts, dict) else None
            for role in bindings if isinstance(bindings, dict) else ():
                try:
                    account = resolve_role_account(accounts, role)
                except ValueError:
                    continue
                key = account['session_env']
                if isinstance(key, str) and key in nonempty and not _is_placeholder(account['user_id']):
                    roles.add(role)
        except (OSError, ValueError):
            pass  # _check_accounts reports missing or invalid bindings.
    if 'CONN' in nonempty:
        roles.add('database-read')
    if {'S3_ACCESS_KEY_ID', 'S3_SECRET_ACCESS_KEY', 'S3_BUCKET'} <= nonempty:
        roles.add('storage-read')
    if any(k.startswith(('TIANGONG_LCA_KB_SEARCH_', 'TIANGONG_LCA_UNSTRUCTURED_', 'TIANGONG_AI_', 'TIANGONG_SCI_', 'TIANGONG_REPORT_', 'DIFY_', 'UNSTRUCTURED_')) for k in nonempty):
        roles.add('research')
    research_tools = {}
    research_warnings = []
    if 'research' in roles:
        eff = role_env('research', values, root)
        eff_nonempty = {k for k, v in eff.items() if isinstance(v, str) and v.strip()}
        unstructured_missing = [k for k in ('UNSTRUCTURED_API_BASE_URL', 'UNSTRUCTURED_AUTH_TOKEN') if k not in eff_nonempty]
        research_tools['mineru_unstructured'] = 'ready' if not unstructured_missing else f"missing:{','.join(unstructured_missing)}"
        research_tools['kb_sci_search'] = 'ready' if (eff.get('TIANGONG_SCI_APIKEY') or eff.get('TIANGONG_AI_APIKEY')) else 'missing:TIANGONG_SCI_APIKEY|TIANGONG_AI_APIKEY'
        research_tools['kb_report_search'] = 'ready' if (eff.get('TIANGONG_REPORT_APIKEY') or eff.get('TIANGONG_AI_APIKEY')) else 'missing:TIANGONG_REPORT_APIKEY|TIANGONG_AI_APIKEY'
        dify_missing = [k for k in ('DIFY_API_BASE_URL', 'DIFY_KNOWLEDGE_API_KEY') if k not in eff_nonempty]
        research_tools['dify_knowledge'] = 'ready' if not dify_missing else f"missing:{','.join(dify_missing)}"
        for tool_name, tool_state in research_tools.items():
            if tool_state != 'ready':
                research_warnings.append(f"{tool_name}:{tool_state}")
    remote_board = (
        values.get('DEMAND_ADAPTER', '').strip().lower() in ('feishu', 'github', 'console')
        or bool((values.get('FEISHU_BITABLE_APP_TOKEN') or '').strip())
        or bool((values.get('FEISHU_BITABLE_TABLE_ID') or '').strip())
    )
    if not remote_board:
        try:
            rt_spec, _ = load_runtime_config(root)
            if isinstance(rt_spec, dict) and str(rt_spec.get('demand_adapter') or '').strip().lower() in ('feishu', 'github', 'console'):
                remote_board = True
        except (OSError, ValueError):
            pass

    raw_assignee = (values.get('DEMAND_ASSIGNEE') or '').strip()
    if raw_assignee:
        try:
            clean_assignee = validate_operator_handle(raw_assignee)
            demand_assignee = {'status': 'ready', 'value': clean_assignee}
        except DemandConfigError as exc:
            demand_assignee = {
                'status': 'invalid',
                'error': str(exc),
                'hint': 'Set DEMAND_ASSIGNEE=<your-handle> in .env using a lowercase personal handle.',
            }
    elif remote_board:
        demand_assignee = {
            'status': 'missing_for_remote_board',
            'hint': 'Run python3 bin/setup_local.py --init --assignee <your-handle> or set DEMAND_ASSIGNEE=<your-handle> in .env.',
        }
    else:
        demand_assignee = {
            'status': 'optional_unset',
            'hint': 'Set DEMAND_ASSIGNEE=<your-handle> in .env before claiming cards on a shared board.',
        }

    env_payload = {'status': 'ready' if nonempty else 'empty', 'path': '.env', 'mode': oct(mode),
                   'configured_key_count': len(nonempty), 'configured_roles': sorted(roles),
                   'demand_assignee': demand_assignee}
    if research_tools:
        env_payload['research_tools'] = research_tools
        env_payload['research_warnings'] = research_warnings
    return env_payload


def _check_runtime(root):
    path = runtime_config_path(root)
    rel = path.relative_to(root).as_posix()
    if not path.is_file():
        return {'status': 'missing', 'path': rel, 'hint': 'Copy .control/runtime.template.json to .control/runtime.local.json'}
    try:
        spec, _ = load_runtime_config(root)
    except (OSError, ValueError) as exc:
        return {'status': 'invalid', 'path': rel, 'error': str(exc)}
    checks = {}
    issues = []
    for key in ('node', 'cli'):
        raw = spec.get(key)
        if _is_placeholder(raw):
            checks[key] = 'unconfigured'
            issues.append(f'runtime.{key} is unconfigured')
        else:
            target = root / raw
            ok = target.is_file()
            checks[key] = 'ok' if ok else 'missing_file'
            if not ok:
                issues.append(f'runtime.{key} file missing: {raw}')
    for optional_key in ('foundry_runtime_cli', 'ai_cli'):
        raw = spec.get(optional_key)
        if not raw:
            checks[optional_key] = 'optional_unset'
        elif _is_placeholder(raw):
            checks[optional_key] = 'unconfigured'
        else:
            ok = (root / raw).is_file()
            checks[optional_key] = 'ok' if ok else 'missing_file'
            if not ok:
                issues.append(f'runtime.{optional_key} file missing: {raw}')
    manifest_raw = spec.get('manifest')
    manifest_sha = spec.get('manifest_sha256')
    if manifest_raw and not _is_placeholder(manifest_raw):
        mpath = root / manifest_raw
        if not mpath.is_file():
            checks['manifest'] = 'missing_file'
            issues.append(f'runtime.manifest missing: {manifest_raw}')
        elif manifest_sha and not _is_placeholder(manifest_sha):
            actual = hashlib.sha256(mpath.read_bytes()).hexdigest()
            checks['manifest'] = 'ok' if actual == manifest_sha else 'sha256_mismatch'
            if actual != manifest_sha:
                issues.append('runtime.manifest_sha256 mismatch')
        else:
            checks['manifest'] = 'unverified_no_sha256'
    else:
        checks['manifest'] = 'optional_unset'
    ext = {}
    if isinstance(spec.get('external_materials'), dict):
        for name, loc in spec['external_materials'].items():
            if not loc or _is_placeholder(loc):
                ext[name] = 'unset'
            else:
                target = Path(loc).expanduser()
                if not target.is_absolute():
                    target = root / target
                ext[name] = 'ok' if target.exists() else 'missing_path'
    return {'status': 'ready' if not issues else 'incomplete', 'path': rel,
            'checks': checks, 'external_materials': ext, 'issues': issues}


def _check_accounts(root):
    path = accounts_config_path(root)
    rel = path.relative_to(root).as_posix()
    if not path.is_file():
        return {'status': 'missing', 'path': rel, 'hint': 'Copy .control/accounts.template.json to .control/accounts.local.json'}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return {'status': 'invalid', 'path': rel, 'error': str(exc)}
    issues = []
    if not isinstance(data, dict):
        return {'status': 'invalid', 'path': rel, 'error': 'Accounts config must be an object'}
    project_ref = data.get('project_ref')
    if 'accounts' in data or 'role_bindings' in data:
        bindings = data.get('role_bindings')
        if not isinstance(data.get('accounts'), dict) or not isinstance(bindings, dict):
            return {'status': 'invalid', 'path': rel, 'error': 'Accounts config requires accounts and role_bindings objects'}
        for role in bindings:
            try:
                account = resolve_role_account(data, role)
            except ValueError as exc:
                issues.append(str(exc))
                continue
            session_env = account['session_env']
            if not isinstance(session_env, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', session_env):
                issues.append(f'Invalid session environment binding for role {role}')
    editor_id = None
    for role in ('author', 'editor'):
        try:
            editor_id = resolve_role_account(data, role)['user_id']
        except ValueError:
            continue
        if not _is_placeholder(editor_id):
            break
    try:
        manager_id = resolve_role_account(data, 'manager')['user_id']
    except ValueError:
        manager_id = None
    if _is_placeholder(project_ref):
        issues.append('accounts.project_ref is unconfigured')
    if _is_placeholder(editor_id):
        issues.append('accounts.editor.user_id is unconfigured')
    return {
        'status': 'ready' if not issues else 'incomplete',
        'path': rel,
        'project_configured': not _is_placeholder(project_ref),
        'editor_configured': not _is_placeholder(editor_id),
        'manager_configured': not _is_placeholder(manager_id),
        'issues': issues,
    }


def _check_skills(root):
    lock = root / 'skills-lock.json'
    result = lca_gate.skill_binding(root)
    if lock.is_file():
        try:
            spec = json.loads(lock.read_text(encoding='utf-8'))
            result['primary_source'] = spec.get('source')
            result['additional_sources'] = spec.get('additional_sources', [])
        except (OSError, ValueError):
            pass
    return result


def _check_pools(root):
    path = root / '.control/pools.json'
    rel = path.relative_to(root).as_posix()
    if not path.is_file():
        return {'status': 'missing', 'path': rel, 'issues': ['Restore the shared pools configuration']}
    try:
        pools = load_pools_config(root)['pools']
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'invalid', 'path': rel, 'issues': [str(exc)]}
    return {'status': 'ready', 'path': rel, 'pools': sorted(pools), 'issues': []}


CORE_FLOW_LOCK_TABLES = (
    '01_final_locked_flow_catalog_v2.csv',
    'panoramic_process_skeletons.jsonl',
)


def _check_references(root):
    """Read-only pre-check for local Flow-Lock v2 upstream tables vs. overlay."""
    ref_dir = root / 'workspace' / 'references' / 'flow-lock-v2'
    overlay_path = ref_dir / 'flow_registry_overlay.jsonl'
    overlay_present = overlay_path.is_file()
    if not ref_dir.is_dir():
        return {
            'path': 'workspace/references/flow-lock-v2',
            'status': 'not_present',
            'overlay_present': False,
            'present_upstream_tables': [],
            'missing_core_tables': list(CORE_FLOW_LOCK_TABLES),
            'empty_core_tables': [],
            'inspection': 'file_presence_and_size',
            'advisory': 'Flow-Lock v2 reference directory is absent; copy or symlink upstream lock/graph tables if using demand/closure tools.',
        }
    non_overlay_files = sorted(
        p.name for p in ref_dir.iterdir()
        if p.is_file() and not p.name.startswith('.') and p.name != 'flow_registry_overlay.jsonl'
    )
    missing_core = [name for name in CORE_FLOW_LOCK_TABLES if not (ref_dir / name).is_file()]
    empty_core = [name for name in CORE_FLOW_LOCK_TABLES
                  if name not in missing_core and (ref_dir / name).stat().st_size == 0]
    if overlay_present and not non_overlay_files:
        status = 'overlay_only_missing_upstream_tables'
        advisory = (
            'Only flow_registry_overlay.jsonl is present under workspace/references/flow-lock-v2/; '
            'copy or symlink the upstream Flow-Lock v2 lock/graph tables (e.g. '
            + ', '.join(CORE_FLOW_LOCK_TABLES)
            + ') before running demand scaffolding or closure checks.'
        )
    elif not non_overlay_files:
        status = 'empty_missing_upstream_tables'
        advisory = (
            'workspace/references/flow-lock-v2/ has no upstream lock/graph tables yet; '
            'copy or symlink them from the shared package data before running demand/closure tools.'
        )
    elif missing_core or empty_core:
        status = 'partial'
        details = ([f"missing: {', '.join(missing_core)}"] if missing_core else [])
        if empty_core:
            details.append(f"empty: {', '.join(empty_core)}")
        advisory = 'Core Flow-Lock files ' + '. '.join(details)
    else:
        status = 'core_files_present'
        advisory = 'File size and presence observed. Closure checks validate the references they use.'
    return {
        'path': 'workspace/references/flow-lock-v2',
        'status': status,
        'overlay_present': overlay_present,
        'present_upstream_tables': non_overlay_files,
        'missing_core_tables': missing_core,
        'empty_core_tables': empty_core,
        'inspection': 'file_presence_and_size',
        'advisory': advisory,
    }


def doctor(root):
    root = Path(root).resolve()
    env_info = _check_env(root)
    runtime_info = _check_runtime(root)
    accounts_info = _check_accounts(root)
    skills_info = _check_skills(root)
    pools = _check_pools(root)
    references_info = _check_references(root)
    research_tools = env_info.get('research_tools') or {}
    research_ok = True
    if research_tools:
        research_ok = any(v == 'ready' for v in research_tools.values())
    assignee_ok = env_info.get('demand_assignee', {}).get('status') in (None, 'ready', 'optional_unset')
    ok = (
        env_info['status'] == 'ready'
        and assignee_ok
        and runtime_info['status'] == 'ready'
        and accounts_info['status'] == 'ready'
        and skills_info.get('status') == 'lock_verified'
        and research_ok
        and pools['status'] == 'ready'
    )
    return {
        'schema': 'data-workspace.local-doctor.v1',
        'ok': ok,
        'env': env_info,
        'runtime': runtime_info,
        'accounts': accounts_info,
        'skills': skills_info,
        'pools': pools,
        'references': references_info,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=str(ROOT), help='Workspace root directory')
    parser.add_argument('--init', action='store_true', help='Create missing local config files from templates')
    parser.add_argument('--assignee', help='Set canonical lowercase operator handle (DEMAND_ASSIGNEE) in .env during --init')
    parser.add_argument('--doctor', action='store_true', help='Inspect local config readiness (default)')
    args = parser.parse_args(argv)
    if args.assignee and not args.init:
        print(json.dumps({'error': 'DemandConfigError', 'message': '--assignee must be used together with --init'}, ensure_ascii=False), file=sys.stderr)
        return 1
    root = Path(args.root).resolve()
    payload = {}
    if args.init:
        try:
            payload['init'] = init_local(root, assignee=args.assignee)
        except DemandConfigError as exc:
            print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    if args.doctor or not args.init:
        payload['doctor'] = doctor(root)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if 'doctor' in payload and not payload['doctor']['ok']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
