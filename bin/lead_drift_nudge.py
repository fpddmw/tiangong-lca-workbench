"""Non-blocking PostToolUse drift nudge for Task Lead sessions."""
import hashlib
from pathlib import Path
import re
import shlex

from harness_hook import failed_tool

PROD_THRESHOLD = 6
SLEEP_THRESHOLD = 2
SEEN_LIMIT = 32
SLEEP_MIN_SECONDS = 5.0
SLEEP_MAX_SECONDS = 300.0
MIN_LONG_WAIT_SECONDS = 60.0
SLEEP_GAP_MAX = 1

PATCH_HEADERS = ('*** Add File:', '*** Update File:', '*** Delete File:', '*** Move to:')
PATCH_TOOL_NAMES = frozenset({'apply_patch', 'applyPatch'})
EDIT_TOOL_NAMES = frozenset({'Edit', 'Write', 'edit_file', 'write_file', 'fileChange'})
BASH_TOOL_NAMES = frozenset({
    'Bash', 'bash', 'shell', 'exec_command', 'commandExecution', 'functions.exec_command', 'functions.exec',
})
UNSAFE_SHELL_META_RE = re.compile(r'[|`\n<>]|\$\(|&&&|(?<!&)&(?!&)')
ENV_ASSIGN_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=.*$')

NEUTRAL_BASENAMES = frozenset({'task_charter.md', 'friction_log.md', 'readme.md', 'agents.md', 'worker_protocol.md'})
NEUTRAL_TOP_DIRS = frozenset({'docs', 'roles', 'workflows', '.agents', '.control', 'bin', 'tests', 'schemas'})
NEUTRAL_MD_STEM_TOKENS = (
    'plan', 'brief', 'decision', 'review', 'note', 'summary', 'handoff',
    'charter', 'friction', 'scope', 'contract', 'report', 'audit', 'checklist',
)
NEUTRAL_JSON_STEM_TOKENS = ('contract', 'scope', 'decision', 'review', 'plan', 'brief', 'handoff')

PROD_PREFIXES = ('workspace/runs/', 'workspace/sources/', 'projects/', 'materials/')
PROD_SUFFIXES = frozenset({'.json', '.xml', '.csv', '.tsv', '.xlsx', '.py', '.sh', '.mjs', '.js', '.r', '.ipynb'})

HARNESS_ORCHESTRATION = frozenset({
    'work-create', 'work-request', 'work-dispose', 'work-revise',
    'work-decision-record', 'work-complete', 'work-wait', 'work-wave', 'work-return',
    'work-pause', 'work-cancel', 'work-reopen', 'work-end', 'work-enroll',
    'work-maintenance-note', 'work-finding',
})
HARNESS_READ_POLLS = frozenset({'work-show', 'work-list', 'work-packages', 'work-capacity'})
DEMAND_ORCHESTRATION = frozenset({
    'claim-package', 'expand-package', 'update-plan-doc', 'review-request',
    'deliver-package', 'verify-flow', 'register-flow', 'import-feishu-csv', 'close',
    'claim',
})
TIANGONG_ENTITIES = frozenset({'process', 'flow', 'source', 'model', 'contact', 'unitgroup', 'flowproperty'})
TIANGONG_MUTATIONS = frozenset({'create', 'save', 'update', 'delete', 'submit', 'publish'})
ENV_RUN_ROLES = frozenset({'editor', 'manager', 'research', 'storage-read', 'database-read'})


def _default_state():
    return {'prod_streak': 0, 'sleep_streak': 0, 'sleep_gap': 0, 'seen': []}


def _normalize_state(raw):
    if not isinstance(raw, dict):
        return _default_state()

    def nonneg_int(key):
        val = raw.get(key)
        return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else 0

    seen_raw = raw.get('seen')
    seen = [s for s in seen_raw if isinstance(s, str) and s][-SEEN_LIMIT:] if isinstance(seen_raw, list) else []
    return {
        'prod_streak': nonneg_int('prod_streak'),
        'sleep_streak': nonneg_int('sleep_streak'),
        'sleep_gap': nonneg_int('sleep_gap'),
        'seen': seen,
    }


def _resolve_best(path):
    try:
        return path.resolve()
    except TimeoutError:
        raise
    except OSError:
        return None


def _resolve_cwd(root, event):
    root_resolved = Path(root).resolve()
    raw = event.get('cwd')
    if isinstance(raw, str) and raw.strip():
        try:
            candidate = Path(raw).resolve()
            if candidate.is_relative_to(root_resolved):
                return root_resolved, candidate
        except TimeoutError:
            raise
        except OSError:
            pass
    return root_resolved, root_resolved


def _resolve_target(base_cwd, raw_path):
    if not isinstance(raw_path, str):
        return None
    text = raw_path.strip().strip('"').strip("'")
    if not text or '\0' in text:
        return None
    p = Path(text)
    if not p.is_absolute():
        p = base_cwd / p
    return _resolve_best(p)


def _bound_neutral_paths(root_resolved, bundle):
    paths = set()
    if not isinstance(bundle, dict):
        return paths
    for task_view in bundle.get('tasks') or ():
        if not isinstance(task_view, dict):
            continue
        candidates = (
            task_view.get('original_brief'),
            task_view.get('current_plan'),
            (task_view.get('commitment') or {}).get('source_ref'),
            (task_view.get('commitment') or {}).get('frozen_ref'),
        )
        for ref in candidates:
            if isinstance(ref, dict) and isinstance(ref.get('path'), str):
                rp = _resolve_best(Path(ref['path']))
                if rp is not None and rp.is_relative_to(root_resolved):
                    paths.add(rp)
    return paths


def _is_neutral_path(resolved, root_resolved, bound_paths):
    if resolved is None or not resolved.is_relative_to(root_resolved):
        return True
    if resolved in bound_paths:
        return True
    rel = resolved.relative_to(root_resolved).as_posix()
    rel_lower = rel.lower()
    name_lower = resolved.name.lower()
    stem_lower = resolved.stem.lower()
    top = rel.split('/', 1)[0]
    if name_lower in NEUTRAL_BASENAMES:
        return True
    if top in NEUTRAL_TOP_DIRS:
        return True
    if rel_lower.startswith(('workspace/notes/', 'workspace/inbox/')):
        return True
    if resolved.suffix.lower() == '.md' and any(tok in stem_lower for tok in NEUTRAL_MD_STEM_TOKENS):
        return True
    if resolved.suffix.lower() == '.json' and any(tok in stem_lower for tok in NEUTRAL_JSON_STEM_TOKENS):
        return True
    return False


def _is_production_target(resolved, root_resolved, bound_paths):
    if _is_neutral_path(resolved, root_resolved, bound_paths):
        return False
    rel_lower = resolved.relative_to(root_resolved).as_posix().lower()
    if rel_lower.startswith(PROD_PREFIXES):
        return True
    return resolved.suffix.lower() in PROD_SUFFIXES


def _is_raw_patch(text):
    if not isinstance(text, str):
        return False
    lines = text.strip().splitlines()
    return len(lines) >= 2 and lines[0].strip() == '*** Begin Patch' and lines[-1].strip() == '*** End Patch'


def _extract_patch_paths(patch_text, event_cwd):
    targets = []
    in_patch = False
    for line in patch_text.splitlines():
        trimmed = line.strip()
        if not in_patch:
            if trimmed == '*** Begin Patch':
                in_patch = True
            continue
        if trimmed == '*** End Patch':
            break
        for header in PATCH_HEADERS:
            if line.startswith(header):
                targets.append(_resolve_target(event_cwd, line[len(header):]))
                break
    return targets


def _strip_env_prefix(argv):
    idx = 0
    while idx < len(argv) and idx < 4:
        if argv[idx] == 'env' and idx == 0:
            idx += 1
            continue
        if ENV_ASSIGN_RE.match(argv[idx]):
            idx += 1
            continue
        break
    return argv[idx:]


def _unwrap_script(root_resolved, event_cwd, argv):
    """Return normalized script relative path if invoking workspace python/node script, else (None, argv)."""
    if not argv:
        return None, argv
    prog = Path(argv[0]).name
    rest = argv[1:]
    if prog.startswith('python'):
        while rest and rest[0] in ('-B', '-u', '-E', '-s', '-O'):
            rest = rest[1:]
        if not rest or rest[0] in ('-c', '-m', '-'):
            return None, argv
        script = _resolve_target(event_cwd, rest[0])
        if script is not None and script.is_relative_to(root_resolved):
            return script.relative_to(root_resolved).as_posix(), rest[1:]
        return None, argv
    if prog == 'node' and rest:
        script = _resolve_target(event_cwd, rest[0])
        if script is not None and script.is_relative_to(root_resolved):
            return script.relative_to(root_resolved).as_posix(), rest[1:]
    return None, argv


def _parse_sleep_seconds(token):
    m = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)([smhdSMHD]?)', token.strip())
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    mult = {'': 1.0, 's': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0}[unit]
    return val * mult


def _root_matches(root_resolved, event_cwd, args):
    """Verify optional --root belongs to the current workspace root."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == '--':
            break
        if tok == '--root':
            if i + 1 >= len(args):
                return False
            resolved = _resolve_target(event_cwd, args[i + 1])
            if resolved != root_resolved:
                return False
            i += 2
            continue
        if tok.startswith('--root='):
            resolved = _resolve_target(event_cwd, tok.split('=', 1)[1])
            if resolved != root_resolved:
                return False
        i += 1
    return True


def _first_subcommand(args):
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == '--':
            break
        if tok == '--root':
            i += 2
            continue
        if tok.startswith('--root='):
            i += 1
            continue
        if tok.startswith('-'):
            i += 1
            continue
        return tok
    return None


def _wait_seconds_value(args):
    for i, tok in enumerate(args):
        if tok == '--wait-seconds' and i + 1 < len(args):
            try:
                return float(args[i + 1])
            except ValueError:
                return None
        if tok.startswith('--wait-seconds='):
            try:
                return float(tok.split('=', 1)[1])
            except ValueError:
                return None
    return None


def _unwrap_launch_cli(script_args):
    """Extract inner tiangong-lca args from `bin/launch.py ... cli ...`."""
    i = 0
    while i < len(script_args):
        tok = script_args[i]
        if tok == '--role':
            i += 2
            continue
        if tok.startswith('--role='):
            i += 1
            continue
        if tok.startswith('-'):
            return None
        if tok == 'cli':
            tail = script_args[i + 1:]
            return tail[1:] if tail and tail[0] == '--' else tail
        return None
    return None


def _unwrap_env_run_cli(root_resolved, event_cwd, script_args):
    """Extract inner tiangong-lca args from `bin/env_run.py <role> ...`."""
    role = None
    i = 0
    while i < len(script_args):
        tok = script_args[i]
        if tok == '--':
            i += 1
            break
        if tok == '--cwd':
            i += 2
            continue
        if tok.startswith('--cwd='):
            i += 1
            continue
        if tok in ('--without-project-env',):
            i += 1
            continue
        if tok == '--check':
            return None
        if tok.startswith('-'):
            return None
        if role is None and tok in ENV_RUN_ROLES:
            role = tok
            i += 1
            continue
        break
    if role is None or i >= len(script_args):
        return None
    rest = script_args[i:]
    inner_rel, inner_args = _unwrap_script(root_resolved, event_cwd, rest)
    if inner_rel and inner_rel.endswith('tiangong-lca.js'):
        return inner_args
    if Path(rest[0]).name in ('tiangong-lca', 'tiangong-lca.js'):
        return rest[1:]
    return None


def _classify_tiangong_cli(cli_args):
    if cli_args is None:
        return None
    if '--dry-run' in cli_args or '--help' in cli_args or '-h' in cli_args:
        return 'neutral'
    if 'review' in cli_args:
        idx = cli_args.index('review')
        tail = [tok for tok in cli_args[idx + 1:] if not tok.startswith('-')]
        if tail and tail[0] in ('submit', 'resubmit'):
            return 'review_submit'
    try:
        idx = cli_args.index('dataset')
    except ValueError:
        return 'neutral'
    tail = [tok for tok in cli_args[idx + 1:] if not tok.startswith('-')]
    if len(tail) >= 2 and tail[0] in TIANGONG_ENTITIES and tail[1] in TIANGONG_MUTATIONS:
        return 'production'
    return 'neutral'


def _split_safe_chain(command):
    lex = shlex.shlex(command, posix=True, punctuation_chars=';&')
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        return None
    segments, cur = [], []
    for tok in tokens:
        if tok in ('&&', ';'):
            if cur:
                segments.append(cur)
                cur = []
        elif tok.startswith('&') or tok.startswith(';'):
            return None
        else:
            cur.append(tok)
    if cur:
        segments.append(cur)
    return segments or None


def _classify_argv(root_resolved, event_cwd, argv):
    argv = _strip_env_prefix(argv)
    if not argv or '--help' in argv or '-h' in argv:
        return 'neutral'

    prog = Path(argv[0]).name
    if prog == 'sleep' and len(argv) == 2:
        secs = _parse_sleep_seconds(argv[1])
        if secs is None:
            return 'neutral'
        if SLEEP_MIN_SECONDS <= secs <= SLEEP_MAX_SECONDS:
            return 'short_sleep'
        if secs > SLEEP_MAX_SECONDS:
            return 'long_wait'
        return 'neutral'

    script_rel, script_args = _unwrap_script(root_resolved, event_cwd, argv)
    if script_rel == 'bin/harness.py':
        if not _root_matches(root_resolved, event_cwd, script_args):
            return 'neutral'
        sub = _first_subcommand(script_args)
        if sub == 'work-show':
            wait_val = _wait_seconds_value(script_args)
            if wait_val is not None and wait_val >= MIN_LONG_WAIT_SECONDS:
                return 'long_wait'
            return 'read_poll'
        if sub in HARNESS_READ_POLLS:
            return 'read_poll'
        if sub == 'work-submit-batch':
            return 'review_submit' if '--execute' in script_args else 'neutral'
        if sub == 'work-dispatch':
            return 'orchestration' if '--execute' in script_args else 'neutral'
        if sub in HARNESS_ORCHESTRATION:
            return 'orchestration'
        if sub == 'work-scope' and '--apply' in script_args:
            return 'orchestration'
        if sub == 'work-contract' and '--set' in script_args:
            return 'orchestration'
        return 'neutral'

    if script_rel == 'bin/demand.py':
        if not _root_matches(root_resolved, event_cwd, script_args):
            return 'neutral'
        sub = _first_subcommand(script_args)
        if sub in DEMAND_ORCHESTRATION:
            return 'orchestration'
        return 'neutral'

    if script_rel == 'bin/launch.py':
        cli_args = _unwrap_launch_cli(script_args)
        res = _classify_tiangong_cli(cli_args)
        return res or 'neutral'

    if script_rel == 'bin/env_run.py':
        cli_args = _unwrap_env_run_cli(root_resolved, event_cwd, script_args)
        res = _classify_tiangong_cli(cli_args)
        return res or 'neutral'

    direct_cli = (
        script_args if (script_rel and script_rel.endswith('tiangong-lca.js')) else (
            argv[1:] if prog in ('tiangong-lca', 'tiangong-lca.js') else None
        )
    )
    if direct_cli is not None:
        return _classify_tiangong_cli(direct_cli)

    return 'neutral'


def _classify_command(root_resolved, event_cwd, command):
    if not isinstance(command, str) or not command.strip() or len(command) > 8192:
        return 'neutral'
    if UNSAFE_SHELL_META_RE.search(command):
        return 'neutral'
    if ';' not in command and '&&' not in command:
        try:
            argv = shlex.split(command)
        except ValueError:
            return 'neutral'
        return _classify_argv(root_resolved, event_cwd, argv)

    segments = _split_safe_chain(command)
    if not segments:
        return 'neutral'
    if len(segments) == 1:
        return _classify_argv(root_resolved, event_cwd, segments[0])
    signals = [_classify_argv(root_resolved, event_cwd, seg) for seg in segments]
    if 'review_submit' in signals:
        return 'review_submit'
    if 'orchestration' in signals:
        return 'orchestration'
    if 'long_wait' in signals:
        return 'long_wait'
    if 'short_sleep' in signals:
        return 'short_sleep'
    return 'neutral'


def _classify(root, event, bundle):
    root_resolved, event_cwd = _resolve_cwd(root, event)
    bound_paths = _bound_neutral_paths(root_resolved, bundle)
    tool_name = str(event.get('tool_name') or '').strip()
    tool_input = event.get('tool_input') if isinstance(event.get('tool_input'), dict) else {}
    raw_cmd = tool_input.get('command')
    command = raw_cmd if isinstance(raw_cmd, str) and raw_cmd else (
        tool_input.get('cmd') if isinstance(tool_input.get('cmd'), str) else ''
    )

    touched = []
    if tool_name in PATCH_TOOL_NAMES:
        for candidate in (command, tool_input.get('patch'), tool_input.get('input')):
            if _is_raw_patch(candidate):
                touched = _extract_patch_paths(candidate, event_cwd)
                break
    elif tool_name in EDIT_TOOL_NAMES:
        for candidate in (tool_input.get('patch'), tool_input.get('input'), command):
            if _is_raw_patch(candidate):
                touched = _extract_patch_paths(candidate, event_cwd)
                break
        if not touched:
            for key in ('file_path', 'path'):
                raw_target = tool_input.get(key)
                if raw_target is not None:
                    touched.append(_resolve_target(event_cwd, raw_target))
                    break
            changes = tool_input.get('changes')
            if isinstance(changes, list):
                for item in changes:
                    if isinstance(item, dict) and item.get('path') is not None:
                        touched.append(_resolve_target(event_cwd, item.get('path')))
    elif tool_name in BASH_TOOL_NAMES and _is_raw_patch(command):
        touched = _extract_patch_paths(command, event_cwd)

    if touched:
        if any(_is_production_target(path, root_resolved, bound_paths) for path in touched):
            return 'production'
        return 'neutral'

    if tool_name in BASH_TOOL_NAMES:
        return _classify_command(root_resolved, event_cwd, command)
    return 'neutral'


def evaluate(root, role, event, bundle, cache_drift):
    """Update non-blocking drift counters and optionally return a factual reminder."""
    if role != 'task_lead':
        return None, None
    state = _normalize_state(cache_drift)
    name = event.get('hook_event_name') if isinstance(event, dict) else None
    if name == 'SessionStart':
        return _default_state(), None
    if name == 'UserPromptSubmit':
        return {'prod_streak': 0, 'sleep_streak': 0, 'sleep_gap': 0, 'seen': state['seen']}, None
    if name != 'PostToolUse':
        return state, None

    if failed_tool(event) is not None:
        return state, None

    tool_use_id = event.get('tool_use_id') or event.get('call_id')
    dedup_key = None
    if isinstance(tool_use_id, str) and tool_use_id:
        raw_key = f"{event.get('turn_id') or ''}:{tool_use_id}"
        dedup_key = hashlib.sha256(raw_key.encode()).hexdigest()[:16]
        if dedup_key in state['seen']:
            return state, None

    signal = _classify(root, event, bundle)

    if signal == 'review_submit':
        state['sleep_streak'] = 0
        state['sleep_gap'] = 0
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        nudge = (
            "[主审视角自检] 主审交付终点已统一收口为经完整读回核验的 `state=0` 草稿（`saved_draft`）"
            "与精确版本清单；平台正式送审（`review submit` / `work-submit-batch --execute`）由上游老师端统一提交把关，"
            "正式重提也由中央具名执行人按原授权办理。请保留准确 UUID、版本、读回 SHA-256 与限制说明用于交接。"
            "本提示仅作提醒，不阻断任何操作。"
        )
        return state, nudge

    if signal == 'orchestration':
        state['prod_streak'] = 0
        state['sleep_streak'] = 0
        state['sleep_gap'] = 0
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        return state, None

    if signal == 'long_wait':
        state['sleep_streak'] = 0
        state['sleep_gap'] = 0
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        return state, None

    if signal == 'production':
        state['prod_streak'] += 1
        state['sleep_streak'] = 0
        state['sleep_gap'] = 0
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        if state['prod_streak'] >= PROD_THRESHOLD and state['prod_streak'] % PROD_THRESHOLD == 0:
            nudge = (
                f"[主审视角自检] 观察到本轮连续 {state['prod_streak']} 次一线生产目标改动或平台写库调用"
                "（期间未见派工、裁决、签字或交付编排）。请核对当前是在做影响关键边界/总装的针对性深核或显式破例介入，"
                "还是已不知不觉滑入单卡一线生产；若可拆出有界单元交由作者/独审承担，请先核实实时容量"
                "（当前空席未核实，可运行 `.venv/bin/python bin/harness.py work-capacity --host dsh` 与 `--host devin`）再决定派工。"
                "本提示仅作提醒，不阻断任何操作。"
            )
            return state, nudge
        return state, None

    if signal == 'short_sleep':
        state['sleep_streak'] += 1
        state['sleep_gap'] = 0
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        if state['sleep_streak'] >= SLEEP_THRESHOLD and state['sleep_streak'] % SLEEP_THRESHOLD == 0:
            nudge = (
                f"[主审视角自检] 观察到本轮连续 {state['sleep_streak']} 次短时 sleep 等待。"
                "若主审层的规划、抽检与可推进派工已落定、所选责任范围均已无 `actionable` 待办"
                "（仅剩自动进入 `waiting` 的依赖/容量项，或已在途运行与具名外部依赖），"
                "可改用单次 `.venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800` 等待；"
                "注意 `--after` 只按同一身份与任务选择过滤 `new`。本提示仅作提醒，不阻断任何操作。"
            )
            return state, nudge
        return state, None

    if signal == 'read_poll' and state['sleep_streak'] > 0:
        state['sleep_gap'] += 1
        if dedup_key:
            state['seen'] = [*state['seen'], dedup_key][-SEEN_LIMIT:]
        if state['sleep_gap'] > SLEEP_GAP_MAX:
            state['sleep_streak'] = 0
            state['sleep_gap'] = 0
        return state, None

    # Non-poll neutral command breaks short-sleep polling sequence without updating seen cache.
    if state['sleep_streak'] > 0:
        state['sleep_streak'] = 0
        state['sleep_gap'] = 0
    return state, None
