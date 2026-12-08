#!/usr/bin/env python3
"""Unified Author/Reviewer worker runner with transparent failover and blocking wait."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any, Callable
import uuid

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from agent_base import CapabilityUnavailable, scope_workspace_writes  # noqa: E402
from demand_archive import demand_path  # noqa: E402
from execution_lease import ExecutionBusy, FileLock, atomic_json, matches as pid_matches, process_identity  # noqa: E402
import harness_hosts  # noqa: E402
import ledger  # noqa: E402
import pools  # noqa: E402
from review_service import ReviewService  # noqa: E402
from rsi_loop import append_rules  # noqa: E402

PERSISTENCE_SUMMARIES = ('remote-persistence-summary.json', 'receipts/persist-card-summary.json')


def _validate_effort(effort: str | None) -> str | None:
    if effort is None:
        return None
    if effort not in harness_hosts.EFFORT_LEVELS:
        raise ValueError(f'Unsupported effort level {effort!r}; expected one of {harness_hosts.EFFORT_LEVELS}.')
    return effort


def _build_role_config(
    root: Path,
    entry: dict[str, Any],
    role: str,
    *,
    run_dir: Path | None = None,
    effort: str | None = None,
    diagnostic_directory: Path | None = None,
) -> dict[str, Any]:
    profile_path = pools.resolve_path(root, entry['profile'])
    raw, _digest, bound_path = harness_hosts.render_bound_profile(root, profile_path)
    cfg = harness_hosts.select_config(root, bound_path, raw, role)
    if effort:
        cfg['effort'] = effort
    if run_dir is not None:
        run_dir = run_dir.resolve()
        cfg['native_cwd'] = str(root)
        cfg['program_work_home'] = str(run_dir)
        cfg = scope_workspace_writes(root, cfg, work=run_dir)
        # Ensure Author can write cleanly inside this unit's run_dir.
        if cfg.get('profile') == 'native-workspace':
            policy = dict(cfg.get('native_policy') or {})
            roots = list(policy.get('writable_roots') or [])
            if str(run_dir) not in roots:
                roots.append(str(run_dir))
            policy['writable_roots'] = sorted(set(roots))
            cfg['native_policy'] = policy
    if diagnostic_directory is not None:
        cfg['diagnostic_directory'] = str(diagnostic_directory)
    return cfg


def _failure_code_from_result(result: dict[str, Any]) -> str:
    diag = (result.get('native_failure') or result.get('native_diagnostic') or '').strip()
    if diag:
        return diag
    err = result.get('native_error')
    if isinstance(err, dict) and err.get('code'):
        return str(err['code'])
    t_diag = result.get('transport_diagnostic')
    if isinstance(t_diag, dict) and t_diag.get('kind'):
        return str(t_diag['kind'])
    return str(result.get('native_status') or 'failed')


def _unit_archive_dirs(root: Path, unit_id: str) -> tuple[Path, ...]:
    archive = root / 'workspace' / 'archive'
    return tuple(archive / bucket / unit_id for bucket in ('draft-saved', 'completed', 'abandoned'))


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _unit_has_remote_side_effect(root: Path, unit_id: str, run_dir: Path) -> bool:
    unit = ledger.get_unit(root, unit_id) or {}
    if unit.get('result_ref') or unit.get('status') in ('persisted_draft', 'closed', 'completed', 'submitted', 'published'):
        return True
    archives = _unit_archive_dirs(root, unit_id)
    candidate_dirs = (run_dir, *archives, *(nested for archive in archives for nested in archive.glob('runs/*')))
    for directory in candidate_dirs:
        if any((directory / name).is_file() for name in (*PERSISTENCE_SUMMARIES, 'OUTCOME.json', 'readbacks/process-readback.json')):
            return True
        if any((directory / 'receipts').glob('*-create-receipt.json')):
            return True
    return any(
        _read_json_object(path).get('demand_id') == unit_id
        for path in (root / '.control' / 'unknown-writes').glob('*.json')
    )


def _unit_verified_persisted(root: Path, unit_id: str, run_dir: Path) -> bool:
    unit = ledger.get_unit(root, unit_id) or {}
    if unit.get('status') != 'persisted_draft':
        return False
    draft_archive = _unit_archive_dirs(root, unit_id)[0]
    for directory in (run_dir, draft_archive, *draft_archive.glob('runs/*')):
        state = _read_json_object(directory / 'remote-persistence-summary.json').get('stateCode')
        if type(state) is int and state == 0:
            return True
    return False


def _finalize_persisted_unit_dir(root: Path, unit_id: str, run_dir: Path, run_id: str) -> Path:
    archives = _unit_archive_dirs(root, unit_id)
    if not run_dir.exists():
        candidates = (*(archive / 'runs' / run_id for archive in archives), *archives)
        return next((directory for directory in candidates if directory.is_dir()), run_dir)

    if (run_dir.parent == root / 'workspace' / 'runs' and run_dir.name == unit_id and run_dir.is_dir()
            and not (run_dir / 'demand.json').exists() and not (run_dir / 'OUTCOME.json').exists()):
        arch = next((d for d in archives if (d / 'OUTCOME.json').is_file() or (d / 'remote-persistence-summary.json').is_file()), None)
        if arch is not None:
            demand_path(root, run_dir)
            arch = demand_path(root, arch)
            for child in run_dir.iterdir():
                target = arch / child.name
                if not target.exists() and not target.is_symlink():
                    child.rename(target)
            shutil.rmtree(run_dir)
            return arch

    outcome = _read_json_object(run_dir / 'OUTCOME.json')
    if not run_dir.is_dir() or outcome.get('board_confirmed') is not True or outcome.get('status') != 'draft_for_review':
        return run_dir

    dest = demand_path(root, archives[0])
    if dest.exists() and dest != run_dir:
        dest = demand_path(root, dest / 'runs' / run_id)
    if dest != run_dir:
        if dest.exists():
            raise FileExistsError(f'Author archive already exists: {dest}')
        dest.parent.mkdir(parents=True, exist_ok=True)
        run_dir.rename(dest)

    relative_dest = dest.relative_to(root).as_posix()
    for path in (dest / 'OUTCOME.json', *(dest / name for name in PERSISTENCE_SUMMARIES), *(dest / '.outcomes').glob('*.json')):
        record = _read_json_object(path)
        if record:
            atomic_json(path, {**record, 'archived_to': relative_dest, 'delivery_dir': relative_dest})
    return dest


def execute_reviewer_with_failover(
    root: Path,
    *,
    unit_id: str,
    review_id: str,
    review_dir: Path,
    prompt: str,
    pool: str = 'auto',
    effort: str | None = None,
    adapter_factory: Callable[[Path, dict[str, Any]], Any] = harness_hosts.adapter_for,
) -> dict[str, Any]:
    """Run independent read-only review, failing over transparently across eligible pools."""
    root = Path(root).resolve()
    _validate_effort(effort)
    candidates = pools.select_candidates(root, 'scientific_reviewer', pool)
    attempts: list[dict[str, Any]] = []
    tried_pools: set[str] = set()
    for cand in candidates:
        pid = cand['id']
        if pid in tried_pools:
            continue
        tried_pools.add(pid)
        rev_run = ledger.create_run(
            root,
            unit_id=unit_id,
            role='reviewer',
            pool_id=pid,
            host=cand.get('target_host'),
            model=cand.get('model'),
            status='running',
        )
        run_id = rev_run['run_id']
        try:
            with pools.acquire_pool_slot(root, pid, int(cand['max_concurrency'])):
                cfg = _build_role_config(
                    root,
                    cand,
                    'scientific_reviewer',
                    effort=effort,
                    diagnostic_directory=review_dir / f'diag-{pid}',
                )
                adapter = adapter_factory(root, cfg)
                try:
                    raw = adapter.execute(
                        prompt,
                        lambda *_: None,
                        lambda: None,
                    )
                finally:
                    adapter.close()
        except pools.PoolBusy as exc:
            attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': 'PoolBusy', 'detail': str(exc)})
            ledger.update_run(root, run_id, status='failed', error_code='PoolBusy', error_message=str(exc))
            continue
        except harness_hosts.NativeStartRejected as exc:
            code = getattr(exc, 'category', None) or (exc.observation or {}).get('category') or 'not_started'
            attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': code, 'detail': str(exc)})
            ledger.update_run(root, run_id, status='failed', error_code=code, error_message=str(exc))
            continue
        except CapabilityUnavailable as exc:
            attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': 'CapabilityUnavailable', 'detail': str(exc)})
            ledger.update_run(root, run_id, status='failed', error_code='CapabilityUnavailable', error_message=str(exc))
            continue
        except Exception as exc:
            attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': type(exc).__name__, 'detail': str(exc)})
            ledger.update_run(root, run_id, status='failed', error_code=type(exc).__name__, error_message=str(exc))
            continue

        if raw.get('native_status') == 'completed' and raw.get('result'):
            attempts.append({'pool_id': pid, 'status': 'completed', 'run_id': run_id})
            ledger.update_run(
                root,
                run_id,
                status='succeeded',
                native_id=json.dumps(raw.get('native_identity'), ensure_ascii=False) if raw.get('native_identity') else None,
            )
            return {
                'status': 'completed',
                'pool_id': pid,
                'reviewer_run_id': run_id,
                'result': raw['result'],
                'attempts': attempts,
            }

        fail_code = _failure_code_from_result(raw)
        attempts.append({'pool_id': pid, 'status': 'failed', 'run_id': run_id, 'error_code': fail_code})
        ledger.update_run(root, run_id, status='failed', error_code=fail_code)

    return {
        'status': 'failed',
        'error_code': attempts[-1]['error_code'] if attempts else 'no_reviewer_pool',
        'error_message': f'All reviewer pools exhausted ({len(attempts)} attempt(s)).',
        'attempts': attempts,
    }


def _default_author_prompt(root: Path, unit_id: str, run_dir: Path) -> str:
    rel_dir = run_dir.relative_to(root) if run_dir.is_relative_to(root) else run_dir
    return (
        f'Author deliverable unit `{unit_id}` strictly inside `{rel_dir}/` (NEVER modify tracked repo code in `bin/`, `tests/`, or `AGENTS.md`).\n'
        f'1. Read `{rel_dir}/demand.json` and `{rel_dir}/skeleton.json` (if present) plus referenced sources.\n'
        '   For package members, `claim-package` already scaffolded `demand.json`. Do not run single-card `demand.py claim`.\n'
        f'2. Produce valid canonical TIDAS JSON candidates (`source_<uuid>.json` [1+], optional `flow_<uuid>.json`, `process_<uuid>.json`) with initial version `01.01.000` inside `{rel_dir}/`.\n'
        '   Apply TG-DATA-DEFAULTS v3 P1–P3 (`docs/data/principles.md`). When plant metering is missing or sources give ranges, '
        'derive a fixed, reproducible baseline from stoichiometry, rated equipment duty per throughput, or a justified design value or midpoint. '
        'Separate source facts, estimates, ranges, and exclusions in comments or `useAdviceForDataSet`.\n'
        '   Keep decisive feedstocks, core utilities, and major emissions in `exchanges`. Reuse a suitable Flow, create an admissible '
        '`flow_<uuid>.json` for the card if needed, or ask the Lead for a bridge via `expand-package --new`. '
        'Produce a Process candidate whenever a valid scoped route exists.\n'
        f'3. Check offline closure with `local_check`: `.venv/bin/python bin/check_package_closure.py {rel_dir}`.\n'
        f'4. Call `request_review` + `review_result` for independent scientific review and resolve all blocking findings.\n'
        '5. Once independent review returns `verdict: "pass"`, call `persist_card` directly. It persists verified state=0 drafts '
        'with readback and automatically moves the Feishu card to `draft_for_review` for standalone and package member cards.'
    )


def _status_poll_advisory(root: Path, active_count: int) -> str | None:
    """Emit a gentle anti-polling reminder if active runs exist and status is polled <120s apart."""
    marker = Path(root).resolve() / '.control' / 'pool-slots' / '_last_status_poll.json'
    if active_count <= 0:
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    now = time.time()
    prev_ts: float | None = None
    try:
        if marker.is_file():
            doc = json.loads(marker.read_text(encoding='utf-8'))
            if isinstance(doc, dict) and isinstance(doc.get('ts'), (int, float)):
                prev_ts = float(doc['ts'])
    except (OSError, ValueError):
        prev_ts = None
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({'ts': now}) + '\n', encoding='utf-8')
    except OSError:
        pass
    if prev_ts is not None and (now - prev_ts) < 120.0:
        return (
            '检测到高频轮询 status：单个 Worker 完成取证+建模+独审通常需 20–40 分钟，'
            '短频查询会大量消耗主审上下文 Token。请直接运行 `.venv/bin/python bin/worker.py wait --timeout 1800` '
            '阻塞等待（任一在途 Worker 结束会立即唤醒返回）。'
        )
    return None


def execute_author_with_failover(
    root: Path,
    *,
    run_id: str,
    unit_id: str,
    run_dir: Path,
    prompt: str,
    pool: str = 'auto',
    review_pool: str = 'auto',
    effort: str | None = None,
    adapter_factory: Callable[[Path, dict[str, Any]], Any] = harness_hosts.adapter_for,
) -> dict[str, Any]:
    """Run an Author turn in foreground, failing over pre-mutation if a pool fails cleanly."""
    root = Path(root).resolve()
    _validate_effort(effort)
    candidates = pools.select_candidates(root, 'executor', pool)
    attempts: list[dict[str, Any]] = []
    tried_pools: set[str] = set()
    raw: dict[str, Any] = {}
    completed = False
    with FileLock(root, ['unit-author', unit_id], directory=root / '.control' / 'target-locks'):
        ledger.upsert_unit(root, unit_id, run_dir=run_dir.relative_to(root) if run_dir.is_relative_to(root) else str(run_dir))

        for cand in candidates:
            pid = cand['id']
            if pid in tried_pools:
                continue
            tried_pools.add(pid)
            raw = {}
            ledger.update_run(
                root,
                run_id,
                pool_id=pid,
                host=cand.get('target_host'),
                model=cand.get('model'),
                status='running',
                attempts=attempts,
            )
            try:
                with pools.acquire_pool_slot(root, pid, int(cand['max_concurrency'])):
                    cfg = _build_role_config(
                        root,
                        cand,
                        'executor',
                        run_dir=run_dir,
                        effort=effort,
                        diagnostic_directory=run_dir / f'diag-{run_id}',
                    )
                    adapter = adapter_factory(root, cfg)
                    adapter.review_service = ReviewService(
                        root,
                        unit_id=unit_id,
                        author_run_id=run_id,
                        run_dir=run_dir,
                        review_pool=review_pool,
                    )
                    try:
                        raw = adapter.execute(prompt, lambda *_: None, lambda: None)
                    finally:
                        adapter.close()
            except pools.PoolBusy as exc:
                attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': 'PoolBusy', 'detail': str(exc)})
            except harness_hosts.NativeStartRejected as exc:
                code = getattr(exc, 'category', None) or (exc.observation or {}).get('category') or 'not_started'
                attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': code, 'detail': str(exc)})
            except CapabilityUnavailable as exc:
                attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': 'CapabilityUnavailable', 'detail': str(exc)})
            except Exception as exc:
                attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': type(exc).__name__, 'detail': str(exc)})
            else:
                if raw.get('native_status') == 'completed':
                    attempts.append({'pool_id': pid, 'status': 'completed'})
                    completed = True
                    break
                attempts.append({'pool_id': pid, 'status': 'failed', 'error_code': _failure_code_from_result(raw)})

            if _unit_has_remote_side_effect(root, unit_id, run_dir):
                break

        if completed or _unit_verified_persisted(root, unit_id, run_dir):
            delivery_dir = _finalize_persisted_unit_dir(root, unit_id, run_dir, run_id)
            summary_path = delivery_dir / f'author-result-{run_id}.json'
            native_identity = raw.get('native_identity')
            summary = {
                'run_id': run_id,
                'unit_id': unit_id,
                'pool_id': attempts[-1]['pool_id'],
                'native_identity': native_identity,
                'result': raw.get('result'),
                'finished_at': datetime.now(timezone.utc).isoformat(),
            }
            if not completed:
                summary['verified_persistence'] = True
                summary['transport_warning'] = attempts[-1]
            atomic_json(summary_path, summary)
            ledger.update_run(
                root,
                run_id,
                status='succeeded',
                native_id=json.dumps(native_identity, ensure_ascii=False) if native_identity else None,
                summary_path=str(summary_path.relative_to(root) if summary_path.is_relative_to(root) else summary_path),
                attempts=attempts,
            )
            return ledger.get_run(root, run_id) or {}

        last_code = attempts[-1]['error_code'] if attempts else 'dispatch_failed'
        last_detail = attempts[-1].get('detail') or f'All candidate pools failed ({len(attempts)} attempt(s)).' if attempts else 'No candidate pool available.'
        ledger.update_run(
            root,
            run_id,
            status='failed',
            error_code=last_code,
            error_message=last_detail,
            attempts=attempts,
        )
        return ledger.get_run(root, run_id) or {}


def dispatch_worker(
    root: Path,
    *,
    unit_id: str,
    task_id: str | None = None,
    pool: str = 'auto',
    review_pool: str = 'auto',
    prompt: str | None = None,
    run_dir: Path | None = None,
    effort: str | None = None,
    detach: bool = False,
) -> dict[str, Any]:
    root = Path(root).resolve()
    _validate_effort(effort)
    resolved_dir = Path(run_dir).resolve() if run_dir is not None else (root / 'workspace' / 'runs' / unit_id).resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    # Fail fast if pool selector is invalid or has 0 eligible entries before creating background process.
    candidates = pools.select_candidates(root, 'executor', pool)
    first = candidates[0]
    prompt_text = prompt.strip() if prompt and prompt.strip() else _default_author_prompt(root, unit_id, resolved_dir)
    prompt_text = append_rules(prompt_text, root, role='author', unit_id=unit_id)
    run_id = f'run-{uuid.uuid4().hex[:12]}'
    log_path = resolved_dir / 'logs' / f'{run_id}.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)

    with FileLock(root, ['unit-dispatch', unit_id], directory=root / '.control' / 'target-locks'):
        ledger.reconcile_dead_runs(root)
        active_authors = ledger.list_runs(root, unit_id=unit_id, role='author', statuses=('queued', 'running'))
        if active_authors:
            raise ExecutionBusy(
                f"Unit '{unit_id}' already has an active author run ({active_authors[0]['run_id']}); "
                'wait for completion or stop it before dispatching another author.'
            )
        ledger.upsert_unit(
            root,
            unit_id,
            task_id=task_id,
            run_dir=str(resolved_dir.relative_to(root)) if resolved_dir.is_relative_to(root) else str(resolved_dir),
        )
        log_rel = str(log_path.relative_to(root)) if log_path.is_relative_to(root) else str(log_path)

        if not detach:
            ledger.create_run(
                root,
                run_id=run_id,
                unit_id=unit_id,
                task_id=task_id,
                role='author',
                pool_id=first['id'],
                host=first.get('target_host'),
                model=first.get('model'),
                status='running',
                pid=os.getpid(),
                pid_identity=process_identity(os.getpid()),
                log_path=log_rel,
            )
            exec_fn = lambda: execute_author_with_failover(
                root,
                run_id=run_id,
                unit_id=unit_id,
                run_dir=resolved_dir,
                prompt=prompt_text,
                pool=pool,
                review_pool=review_pool,
                effort=effort,
            )
        else:
            prompt_file = resolved_dir / 'logs' / f'{run_id}.prompt.txt'
            prompt_file.write_text(prompt_text, encoding='utf-8')
            cmd = [
                sys.executable,
                str(Path(__file__).resolve()),
                '--root',
                str(root),
                '_run-entry',
                '--run-id',
                run_id,
                '--unit',
                unit_id,
                '--run-dir',
                str(resolved_dir),
                '--pool',
                pool,
                '--review-pool',
                review_pool,
                '--prompt-file',
                str(prompt_file),
            ]
            if effort:
                cmd.extend(['--effort', effort])
            try:
                with log_path.open('wb') as log_fd:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(root),
                        stdin=subprocess.DEVNULL,
                        stdout=log_fd,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                        close_fds=True,
                    )
            except Exception as exc:
                ledger.create_run(
                    root,
                    run_id=run_id,
                    unit_id=unit_id,
                    task_id=task_id,
                    role='author',
                    pool_id=first['id'],
                    host=first.get('target_host'),
                    model=first.get('model'),
                    status='failed',
                    log_path=log_rel,
                )
                ledger.update_run(root, run_id, status='failed', error_code='spawn_failed', error_message=str(exc))
                raise
            proc_ident = process_identity(proc.pid)
            return ledger.upsert_launched_run(
                root,
                run_id=run_id,
                unit_id=unit_id,
                task_id=task_id,
                role='author',
                pool_id=first['id'],
                host=first.get('target_host'),
                model=first.get('model'),
                pid=proc.pid,
                pid_identity=proc_ident,
                log_path=log_rel,
            )

    return exec_fn()


def wait_for_runs(
    root: Path,
    *,
    unit_id: str | None = None,
    task_id: str | None = None,
    timeout_seconds: float = 1800.0,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """Block until at least one active run in scope completes or timeout expires.

    Returns immediately if 0 runs are active at entry.
    """
    root = Path(root).resolve()
    ledger.reconcile_dead_runs(root)
    active = ledger.list_runs(root, unit_id=unit_id, task_id=task_id, statuses=('queued', 'running'))
    if not active:
        return {
            'status': 'idle',
            'reason': 'no_active_runs',
            'active_runs': 0,
            'completed': [],
        }

    tracked_ids = {row['run_id'] for row in active}
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        ledger.reconcile_dead_runs(root)
        finished = [
            r for rid in sorted(tracked_ids)
            if (r := ledger.get_run(root, rid)) is not None and r['status'] not in ('queued', 'running')
        ]
        if finished:
            remaining = ledger.list_runs(root, unit_id=unit_id, task_id=task_id, statuses=('queued', 'running'))
            return {
                'status': 'woke_on_completion',
                'active_runs': len(remaining),
                'completed': finished,
            }
        now = time.monotonic()
        if now >= deadline:
            remaining = ledger.list_runs(root, unit_id=unit_id, task_id=task_id, statuses=('queued', 'running'))
            return {
                'status': 'timeout',
                'active_runs': len(remaining),
                'completed': [],
            }
        time.sleep(min(poll_interval, max(0.05, deadline - now)))


def stop_run(root: Path, run_id: str) -> dict[str, Any]:
    root = Path(root).resolve()
    run = ledger.get_run(root, run_id)
    if run is None:
        raise ValueError(f'Unknown run_id: {run_id}')
    if run.get('status') not in ('queued', 'running'):
        return run
    pid = run.get('pid')
    pid_ident = run.get('pid_identity')
    safe_to_signal = (
        isinstance(pid, int)
        and pid > 0
        and pid != os.getpid()
        and isinstance(pid_ident, dict)
        and bool(pid_ident.get('start'))
        and bool(pid_ident.get('boot'))
        and pid_matches(pid_ident) is True
    )
    if safe_to_signal:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except ProcessLookupError:
                break
            except PermissionError:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    break
            time.sleep(0.2)
    return ledger.update_run(root, run_id, status='stopped', error_code='stopped_by_user')


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=ROOT)
    sub = p.add_subparsers(dest='cmd', required=True)

    p_pools = sub.add_parser('pools', help='Inspect configured worker pools and live slot occupancy')
    p_pools.add_argument('--json', action='store_true')

    p_disp = sub.add_parser('dispatch', help='Dispatch an Author run onto a pool (with auto failover)')
    p_disp.add_argument('--unit', required=True)
    p_disp.add_argument('--task')
    p_disp.add_argument('--pool', default='auto')
    p_disp.add_argument('--review-pool', default='auto')
    p_disp.add_argument('--prompt')
    p_disp.add_argument('--prompt-file', type=Path)
    p_disp.add_argument('--run-dir', type=Path)
    p_disp.add_argument('--effort')
    p_disp.add_argument('--detach', action='store_true')
    p_disp.add_argument('--json', action='store_true')

    p_rev = sub.add_parser('review', help='Run an independent read-only review on frozen artifacts')
    p_rev.add_argument('--unit', required=True)
    p_rev.add_argument('--artifacts', nargs='+', required=True)
    p_rev.add_argument('--question', required=True)
    p_rev.add_argument('--pool', default='auto')
    p_rev.add_argument('--review-kind', default='delivery_ready')
    p_rev.add_argument('--reference-documents', nargs='*')
    p_rev.add_argument('--run-dir', type=Path)
    p_rev.add_argument('--effort')
    p_rev.add_argument('--dry-run', action='store_true')
    p_rev.add_argument('--wait', action='store_true')
    p_rev.add_argument('--json', action='store_true')

    p_status = sub.add_parser('status', help='Show units and runs from the SQLite ledger')
    p_status.add_argument('--unit')
    p_status.add_argument('--task')
    p_status.add_argument('--run-id')
    p_status.add_argument('--active', action='store_true')
    p_status.add_argument('--json', action='store_true')

    p_wait = sub.add_parser('wait', help='Block until at least one active worker run completes')
    p_wait.add_argument('--unit')
    p_wait.add_argument('--task')
    p_wait.add_argument('--timeout', type=float, default=1800.0)
    p_wait.add_argument('--poll-interval', type=float, default=1.0)
    p_wait.add_argument('--json', action='store_true')

    p_stop = sub.add_parser('stop', help='Stop an active worker run')
    p_stop.add_argument('--run-id')
    p_stop.add_argument('--unit')
    p_stop.add_argument('--json', action='store_true')

    p_entry = sub.add_parser('_run-entry')
    p_entry.add_argument('--run-id', required=True)
    p_entry.add_argument('--unit', required=True)
    p_entry.add_argument('--run-dir', type=Path, required=True)
    p_entry.add_argument('--pool', default='auto')
    p_entry.add_argument('--review-pool', default='auto')
    p_entry.add_argument('--prompt-file', type=Path, required=True)
    p_entry.add_argument('--effort')
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    if args.cmd == 'pools':
        out = pools.snapshot(root)
    elif args.cmd == 'dispatch':
        prompt = args.prompt_file.read_text(encoding='utf-8') if args.prompt_file else args.prompt
        out = dispatch_worker(
            root,
            unit_id=args.unit,
            task_id=args.task,
            pool=args.pool,
            review_pool=args.review_pool,
            prompt=prompt,
            run_dir=args.run_dir,
            effort=args.effort,
            detach=args.detach,
        )
    elif args.cmd == 'review':
        svc = ReviewService(root, unit_id=args.unit, run_dir=args.run_dir, review_pool=args.pool)
        out = svc.request_review(
            {
                'artifacts': args.artifacts,
                'question': args.question,
                'review_kind': args.review_kind,
                'review_pool': args.pool,
                'effort': args.effort,
                'reference_documents': args.reference_documents or [],
                'dry_run': args.dry_run,
            },
            wait=True,
        )
    elif args.cmd == 'status':
        ledger.reconcile_dead_runs(root)
        if args.run_id:
            out = ledger.get_run(root, args.run_id) or {'error': 'not_found', 'run_id': args.run_id}
        else:
            runs = ledger.list_runs(
                root,
                unit_id=args.unit,
                task_id=args.task,
                statuses=('queued', 'running') if args.active else None,
            )
            units = ledger.list_units(root, task_id=args.task)
            active_cnt = sum(1 for r in runs if r.get('status') in ('queued', 'running'))
            advisory = _status_poll_advisory(root, active_cnt)
            out = {'units': units, 'runs': runs, **({'advisory': advisory} if advisory else {})}
    elif args.cmd == 'wait':
        out = wait_for_runs(root, unit_id=args.unit, task_id=args.task, timeout_seconds=args.timeout, poll_interval=args.poll_interval)
    elif args.cmd == 'stop':
        if args.run_id:
            out = stop_run(root, args.run_id)
        elif args.unit:
            active = ledger.list_runs(root, unit_id=args.unit, statuses=('queued', 'running'))
            out = {'stopped': [stop_run(root, r['run_id']) for r in active]}
        else:
            raise ValueError('Specify --run-id or --unit.')
    elif args.cmd == '_run-entry':
        ledger.upsert_launched_run(
            root,
            run_id=args.run_id,
            unit_id=args.unit,
            role='author',
            pid=os.getpid(),
            pid_identity=process_identity(os.getpid()),
        )
        prompt_text = args.prompt_file.read_text(encoding='utf-8')
        out = execute_author_with_failover(
            root,
            run_id=args.run_id,
            unit_id=args.unit,
            run_dir=args.run_dir,
            prompt=prompt_text,
            pool=args.pool,
            review_pool=args.review_pool,
            effort=args.effort,
        )
    else:
        raise ValueError(f'Unknown command: {args.cmd}')
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
