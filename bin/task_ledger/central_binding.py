"""Read the central assignment already recorded on the original local task."""

import json

BINDING = "central-package-bound"
CENTRAL_DECISION = "central.package.review"
TASK_PREFIX = "central-package:"


def binding(connection, task_id):
    if not task_id.startswith(TASK_PREFIX):
        return None
    row = connection.execute(
        "SELECT payload_json FROM work_task_events WHERE task_id=? AND kind=? ORDER BY id DESC LIMIT 1",
        (task_id, BINDING),
    ).fetchone()
    return json.loads(row[0]) if row else None


def fenced(connection, task_id):
    item = binding(connection, task_id)
    return item and bool(connection.execute(
        "SELECT 1 FROM work_task_events WHERE task_id=? AND kind='central-package-handoff'"
        " AND json_extract(payload_json,'$.assignment_revision')=?",
        (task_id, item["assignment_revision"]),
    ).fetchone())


def view(connection, task_id):
    if task_id.startswith(TASK_PREFIX):
        from central_packages import package_view
        return package_view(connection, task_id)
    return None
