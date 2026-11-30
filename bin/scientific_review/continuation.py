"""Offer a completed opinion to its original author Session after clean exit."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import execution_lease as execution
import harness_tasks as tasks
from scientific_review import rounds


def pending(root, *, request_id=None):
    """The booking, original run, return and successor are all durable facts."""
    with closing(tasks._connect(root, True)) as c:
        rows = c.execute("""SELECT a.id AS author_run_id, q.id AS review_id, ret.id AS return_id
            FROM work_task_events booked
            JOIN work_runs a ON a.id=json_extract(booked.payload_json,'$.bound_author_run_id')
            JOIN work_tasks t ON t.id=booked.task_id AND t.state='active'
            JOIN work_requests q ON q.id=json_extract(booked.payload_json,'$.review_id')
                AND q.parent_request_id=a.request_id AND q.independent=1
            JOIN work_returns ret ON ret.request_id=q.id
            JOIN work_runs reviewer ON reviewer.id=ret.run_id AND reviewer.outcome='succeeded'
            WHERE booked.kind=? AND a.outcome='succeeded' AND a.stop_requested=0
                AND (? IS NULL OR ? IN (a.request_id,q.id))
                AND NOT EXISTS (SELECT 1 FROM work_runs newer WHERE newer.request_id=a.request_id
                    AND (newer.created_at,newer.id)>(a.created_at,a.id))
                AND NOT EXISTS (SELECT 1 FROM work_run_events e WHERE e.kind='review-delivered'
                    AND e.run_id=a.id AND json_extract(e.payload_json,'$.review_id')=q.id)
            ORDER BY ret.created_at,ret.id""", (rounds.RESERVED, request_id, request_id))
        return [dict(row) for row in rows]


def _dispatch_targets(root, run):
    from delivery_evidence import _json, operation, operation_effect
    from harness_package import launch_spec

    home = launch_spec(root, run).get('evidence_home')
    if not home:
        return
    for path in (Path(home) / 'runs' / run['id'] / 'delivery').glob('operation-*/dispatch.json'):
        if path.with_name('record.json').exists():
            continue
        journal = json.loads(path.read_bytes())
        argv = journal.get('argv')
        output = _json(root, journal.get('input_ref'))
        action = operation(argv)
        if (journal.get('schema') != 'htam.cli-dispatch.v1' or journal.get('run_id') != run['id']
                or journal.get('request_id') != run['request_id'] or action != journal.get('operation')
                or operation_effect(argv, output) != 'possible_write' or not isinstance(output, dict)):
            continue
        parts = action.split()
        if parts[0] == 'dataset' and len(parts) >= 3:
            ident = output.get('modelId' if parts[2] == 'result-group' else 'id')
            if isinstance(ident, str):
                yield ('lifecyclemodel' if parts[1] == 'model' else parts[1]), ident.lower()


def _ready(c, root, source, control, *, next_run_id=None):
    from agent_base import read_receipt
    from dsh_auto_resume import _unresolved_operations
    from harness_hosts import supports
    from harness_package import author_lineage, latest_author
    from scientific_review.queue import _links, subjects, withheld

    review = tasks._decode(tasks._row(c, 'work_requests', control['review_id']))
    returned = tasks._row(c, 'work_returns', control['return_id'])
    author = tasks._decode(tasks._row(c, 'work_requests', source['request_id']))
    booking = next((p for p, _, _ in rounds._events(c, author['task_id'], rounds.RESERVED)
                    if p['review_id'] == review['id']), None)
    if (source['outcome'] != 'succeeded' or source['stop_requested'] or not source['native_identity_json']
            or not supports(source['target_host'], 'tracked_processes')
            or not review['independent'] or review['parent_request_id'] != author['id']
            or returned['request_id'] != review['id'] or not returned['run_id']
            or not rounds.completed_return(c, returned) or not booking
            or booking.get('bound_author_run_id') != source['id']
            or withheld(c, review) or _links(c, review['task_id'], 'superseded_review_id', review['id'])):
        return False
    task = tasks._row(c, 'work_tasks', author['task_id'])
    tasks._admit_request(c, task, tasks._row(c, 'work_requests', author['id']), side_effect=True)
    latest = latest_author(c, author)
    if latest['id'] != (next_run_id or source['id']) or c.execute("""SELECT 1 FROM work_run_events WHERE run_id=?
        AND kind='review-delivered' AND json_extract(payload_json,'$.review_id')=?""",
        (source['id'], review['id'])).fetchone():
        return False
    run = tasks._run_view(c, source)
    if not run['latest_receipt'] or execution.observe_run(root, run)['state'] != 'exited':
        return False
    receipt = read_receipt(root, run['latest_receipt'])
    result = receipt.get('result') or {}
    if (receipt.get('run_id') != run['id'] or receipt.get('request_id') != author['id']
            or receipt.get('native_identity') != run['native_identity'] or result.get('native_status') != 'completed'
            or review['id'] not in (result.get('requested_review_ids') or ())
            or returned['id'] in (result.get('collected_review_return_ids') or ())
            or result.get('input_issues') or (result.get('turn_activity') or {}).get('unreturned_tools')):
        return False
    if source['target_host'] == 'deepseek_harness':
        from dsh_capacity import _writer_paths
        if any(execution.native_writer(path) is not False
               for path in _writer_paths(root, run['config_ref'], run['native_identity']['id'])):
            return False
    for request_id in author_lineage(c, author):
        if any(row['id'] != next_run_id for row in tasks.pending_runs(c, request_id)):
            return False
    # Match the exact assignment or an exact object in another active author's
    # frozen packet. The runtime and data CLI also retain their native locks.
    _, packet = rounds.read_submission(root, c, review)
    objects = subjects(root, packet)
    for row in c.execute("""SELECT DISTINCT q.* FROM work_requests q JOIN work_runs r ON r.request_id=q.id
        WHERE q.id!=? AND q.kind='plan' AND q.independent=0 AND r.outcome IN ('intent','running','unknown')""",
        (author['id'],)):
        other = tasks._decode(row)
        active = tasks.pending_runs(c, other['id'])
        if not active:
            continue
        if other['task_id'] == author['task_id'] and set(other['required_scope']) & set(author['required_scope']):
            return False
        if objects:
            if any(objects.intersection(_dispatch_targets(root, tasks._decode(run))) for run in active):
                return False
            for candidate in c.execute('SELECT * FROM work_requests WHERE parent_request_id=? AND independent=1',
                                       (other['id'],)):
                _, other_packet = rounds.read_submission(root, c, tasks._decode(candidate))
                if objects & subjects(root, other_packet):
                    return False
    return not _unresolved_operations(c, root, author, require_readback=True)


def guard(c, root, request, previous, config_ref_json, control, *, next_run_id=None):
    source = tasks._row(c, 'work_runs', previous)
    if (source['request_id'] != request['id'] or source['config_ref_json'] != config_ref_json
            or control['author_run_id'] != previous or not _ready(c, root, source, control, next_run_id=next_run_id)):
        tasks._fail('review_continuation_withheld',
                    'The original author, returned opinion, execution, stop or write effects could not be confirmed for continuation.',
                    previous)


def resume(root, worker, control):
    import agent_runtime
    import run_worker
    from production_review import _save_fixed

    try:
        author_run_id = control['author_run_id']
        with execution.FileLock(root, ['review-continuation', author_run_id]):
            with closing(tasks._connect(root, True)) as c:
                c.execute('BEGIN')
                source = tasks._row(c, 'work_runs', author_run_id)
                request = tasks._decode(tasks._row(c, 'work_requests', source['request_id']))
                guard(c, root, request, author_run_id, source['config_ref_json'], control)
                original = tasks._run_view(c, source)
                review = tasks._decode(tasks._row(c, 'work_requests', control['review_id']))
                opinion = rounds.opinion_view(c, root, review, return_id=control['return_id'])
            if not opinion or not opinion['opinion']['text'].strip():
                return None
            config = agent_runtime.load_config(root, original['config_ref']['path'], request['recipient_role'])
            if not config['programmatic'] or config['config_ref'] != original['config_ref']:
                return None
            instruction = (
                'Continue this original author Session using the returned independent scientific opinion. '
                'Revise and deliver within the original contract. Use review_result with '
                f'review_id {control["review_id"]} to record receipt of the exact opinion.\n\n'
                f'Original opinion {opinion["ref"]["path"]}\n\n{opinion["opinion"]["text"]}'
            )
            ref = _save_fixed(root, Path(original['latest_receipt']['path']).parent /
                              ('review-continuation-' + agent_runtime.digest(instruction.encode()) + '.md'),
                              instruction.encode())
            return run_worker._program_turn(root, worker, request, request, config, previous=original,
                technical_recovery={'ref': ref, 'review_continuation': control,
                                    'evidence_refs': [opinion['ref'], opinion['submission_ref']]})
    except (execution.ExecutionBusy, tasks.WorkConflict, OSError, ValueError, KeyError, TypeError,
            RuntimeError, sqlite3.Error):
        # Original results and any durable intent remain available for explicit recovery.
        return None
