#!/usr/bin/env python3
"""Persist an explicitly intended, validated draft and verify its exact readback."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from gate import discover_datasets, run_gate, write_atomic_json

_BIN = Path(__file__).resolve().parent
ROOT = _BIN.parent.parent if _BIN.name == "_lib" else _BIN.parent
DEPENDENCY_ORDER = {"source": 0, "contact": 0, "flow": 1, "process": 2, "model": 3}


def _run_cli(root, args):
    if os.environ.get("WORKBENCH_READONLY") == "1" or os.environ.get("WORKBENCH_WORKER") == "1":
        raise RuntimeError("Readonly execution cannot use the persistence entry")
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    if os.environ.get("TIANGONG_LCA_SESSION_FILE"):
        cmd = [lca_bin, *args]
    else:
        env_runner = root / "infra/bin/env_run.py"
        if not env_runner.is_file() and root.parent.name == "methods":
            repo_env_runner = root.parent.parent / "infra/bin/env_run.py"
            if repo_env_runner.is_file():
                env_runner = repo_env_runner
        if not env_runner.is_file() and (root / "bin/env_run.py").is_file():
            env_runner = root / "bin/env_run.py"
        if not env_runner.is_file():
            raise RuntimeError(
                "No env_run.py available in this isolated workspace; authorized remote persistence "
                "requires TIANGONG_LCA_SESSION_FILE or repo-level infra/bin/env_run.py"
            )
        cmd = [sys.executable, "-B", str(env_runner), "author", "--", lca_bin, *args]
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=90)
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        payload = {}
    return proc.returncode, payload, proc.stderr.strip()


def _identity_binding(root):
    rc, payload, err = _run_cli(root, ["auth", "identity-receipt", "--json"])
    if rc or payload.get("status") != "completed":
        raise RuntimeError(payload.get("summary") or err or "auth identity-receipt failed")
    ctx = payload.get("context") or {}
    actor, origin = (ctx.get("actor") or {}).get("id"), ctx.get("environment")
    live = (payload.get("data") or {}).get("receipt", {}).get("live", {})
    actor = actor or (live.get("identity") or {}).get("user_id")
    origin = origin or (live.get("project") or {}).get("project_base_url")
    if not actor or not origin:
        raise RuntimeError("Missing expectedActor or expectedEnvironment from identity-receipt")
    return actor, origin


@contextmanager
def _lock(path, *, nonblocking=False):
    if path.is_symlink():
        raise RuntimeError("Lock path must not be a symlink")
    with path.open("a+", encoding="utf-8") as handle:
        os.chmod(path, 0o600)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        except BlockingIOError as exc:
            raise RuntimeError("Persistence is already running for this task") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _append_result(root, row, *, workspace=None):
    ws = Path(workspace).resolve() if workspace is not None else Path(root).resolve() / "workspace"
    ws.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = ws / "results.jsonl"
    if path.is_symlink():
        raise RuntimeError("Result path must not be a symlink")
    with path.open("a+", encoding="utf-8") as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        if row["status"] == "SAVED_DRAFT":
            def ids(r):
                return {(d["kind"], d["uuid"], d["version"]) for d in r["dataset_refs"]}
            out.seek(0)
            for old in (json.loads(line) for line in out if line.strip()):
                if old["task_id"] == row["task_id"] and old["status"] == row["status"]:
                    if ids(old) != ids(row):
                        raise RuntimeError("Task already recorded with a different dataset scope")
                    return
        os.chmod(path, 0o600)
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.flush()
        os.fsync(out.fileno())


def _intent(run_dir, intent, delivery):
    path = run_dir / "task.json"
    task = json.loads(path.read_text()) if path.is_file() else {}
    actual_delivery = task.get("delivery")
    if actual_delivery is not None and actual_delivery != "draft":
        raise RuntimeError("This task's delivery does not authorize persistence")
    if delivery not in (None, "draft"):
        raise RuntimeError("Only draft delivery can use persistence")
    mode_intent = {"create": "create", "rework": "save"}.get(task.get("mode"))
    if task.get("mode") in ("review", "report"):
        raise RuntimeError("Review/report task cannot persist")
    if intent and mode_intent and intent != mode_intent:
        raise RuntimeError("Requested intent conflicts with the task")
    selected = intent or mode_intent
    if selected not in ("create", "save"):
        raise RuntimeError("An explicit create/save intent or create/rework task mode is required")
    return selected, task


def _exact(payload, ds, actor, *, content=None):
    data = payload.get("data") or {}
    subject = data.get("subject") or {}
    expected = {"type": ds["kind"], "id": ds["uuid"], "version": ds["version"], "owner": actor, "stateCode": 0}
    return (payload.get("status") == "completed" and isinstance(data.get("content"), dict)
            and type(subject.get("stateCode")) is int and
            all(subject.get(k) == value for k, value in expected.items()) and
            (content is None or data["content"] == content))


def _resolve_workspace(run_dir, workspace):
    raw_run = Path(os.path.abspath(run_dir))
    raw_ws = Path(os.path.abspath(workspace)) if workspace is not None else raw_run.parent.parent
    if any(path.is_symlink() for path in (raw_run, raw_run.parent, raw_ws, raw_ws / "runs")):
        raise ValueError("Workspace, runs and task directories must not be symlinks")
    ws, run_dir = raw_ws.resolve(), raw_run.resolve()
    if raw_run.parent.name != "runs" or run_dir.parent != ws / "runs":
        raise ValueError("Task must be a direct child of the selected workspace/runs")
    if not run_dir.is_dir():
        raise ValueError("Task directory does not exist")
    if any(path.is_symlink() for path in run_dir.rglob("*")):
        raise ValueError("Task directory must not contain symlinks")
    if (ws / "results.jsonl").is_symlink():
        raise ValueError("Result path must not be a symlink")
    return ws, run_dir


def persist_run(run_dir, *, root=ROOT, dry_run=False, reference_documents=None, flow_catalog=None,
                workspace=None, intent=None, delivery=None):
    if os.environ.get("WORKBENCH_WORKER") == "1" or os.environ.get("WORKBENCH_READONLY") == "1":
        raise RuntimeError("Workers and readonly executions cannot invoke persistence")
    root = Path(root).resolve()
    workspace, run_dir = _resolve_workspace(run_dir, workspace)
    with _lock(run_dir / ".persist.lock", nonblocking=True):
        return _persist_locked(run_dir, root=root, dry_run=dry_run, reference_documents=reference_documents,
                               flow_catalog=flow_catalog, workspace=workspace, intent=intent, delivery=delivery)


def _persist_locked(run_dir, *, root, dry_run, reference_documents, flow_catalog, workspace, intent, delivery):
    action, task = _intent(run_dir, intent, delivery)
    journal_path = run_dir / "persist-journal.json"
    journal = json.loads(journal_path.read_text()) if journal_path.is_file() else {"task_id": run_dir.name, "entries": {}}
    entries = journal.setdefault("entries", {})
    if any(entry.get("status") != "verified" for entry in entries.values()):
        raise RuntimeError("Unresolved dispatched/pending entry; recover the original request before retrying")
    if reference_documents is None and (run_dir / "refs/checked-flows.json").is_file():
        reference_documents = run_dir / "refs/checked-flows.json"
    if flow_catalog is None:
        flow_catalog = workspace / "frozen-flow-catalog.json"
    if Path(flow_catalog).is_symlink():
        raise ValueError("Frozen flow catalog must not be a symlink")
    if task.get("delivery") == "draft" and not Path(flow_catalog).is_file():
        raise RuntimeError("Draft persistence requires a frozen-flow-catalog.json file")
    options = {"strict": True} if task.get("delivery") == "draft" else {}
    report = run_gate(run_dir, root=root, reference_documents=reference_documents, flow_catalog=flow_catalog, offline=False, **options)
    if not report["ok"]:
        raise RuntimeError(f"Gate failed with {len(report['issues'])} issue(s); refusing persistence")
    datasets = sorted(discover_datasets(run_dir), key=lambda d: (DEPENDENCY_ORDER.get(d["kind"], 9), d["uuid"], d["version"]))
    if not any(d["kind"] in ("process", "model") for d in datasets):
        raise RuntimeError("A production delivery requires a Process or Model, not support rows alone")
    if task.get("mode") == "rework":
        raw = task.get("raw") or {}
        target = raw.get("process_uuid") or raw.get("天工_Process_UUID")
        processes = [d for d in datasets if d["kind"] in ("process", "model")]
        if not target or len(processes) != 1 or processes[0]["kind"] != "process" or processes[0]["uuid"] != target:
            raise RuntimeError("Rework may only save the exact Process bound in the task")
        if len(datasets) != 1:
            raise RuntimeError("Rework requires separate approval for supporting objects; no changes dispatched")
    keys = {f"{d['kind']}:{d['uuid']}@{d['version']}" for d in datasets}
    if len(keys) != len(datasets) or not set(entries) <= keys:
        raise RuntimeError("Duplicate identities or changed journal scope")
    actor, origin = _identity_binding(root)
    binding = root / ".control/accounts.local.json"
    if binding.is_file():
        accounts = json.loads(binding.read_text())
        editor = accounts["accounts"][accounts["role_bindings"]["author"]]["user_id"]
        if actor != editor or origin != f'https://{accounts["project_ref"]}.supabase.co':
            raise RuntimeError("Current identity does not match configured author and project")
    if ((task.get("expected_actor") and task["expected_actor"] != actor) or
            (task.get("expected_environment") and task["expected_environment"] != origin)):
        raise RuntimeError("Current identity does not match the task")
    refs, actions = [], []
    for ds in datasets:
        kind, uid, ver, content = (ds[k] for k in ("kind", "uuid", "version", "content"))
        digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        key = f"{kind}:{uid}@{ver}"
        previous = entries.get(key)
        if previous and (previous.get("content_sha256") != digest or
                         previous.get("actor", actor) != actor or previous.get("environment", origin) != origin):
            raise RuntimeError(f"Verified candidate or account changed: {key}")
        rc, before, error = _run_cli(root, ["dataset", kind, "get", "--id", uid, "--version", ver, "--json"])
        if previous:
            if rc or not _exact(before, ds, actor, content=content):
                raise RuntimeError(f"Cached readback no longer matches: {key}")
            refs.append({"kind": kind, "uuid": uid, "version": ver, "action": "cached"})
            continue
        request = {"id": uid, "version": ver, "content": content, "expectedActor": actor, "expectedEnvironment": origin}
        if action == "create":
            if (not rc or before.get("status") != "failed" or
                    (before.get("error") or {}).get("code") != "DATASET_NOT_FOUND"):
                raise RuntimeError(f"Create preflight blocked; existing or unreadable target: {key}")
        else:
            if rc or not _exact(before, ds, actor):
                raise RuntimeError(f"Save target is missing, foreign, public or unreadable: {key}")
            baseline = run_dir / "refs/before" / f"{kind}-{uid}-{ver}.json"
            if not baseline.is_file() or json.loads(baseline.read_text()) != before["data"]["content"]:
                raise RuntimeError(f"A matching reviewed before-content is required at {baseline}")
            request["expectedContent"] = before["data"]["content"]
        req_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{run_dir.name}:{key}:{digest}:{action}"))
        request["requestId"] = req_id
        if not dry_run:
            entries[key] = {"status": "dispatched", "action": action, "requestId": req_id,
                            "content_sha256": digest, "actor": actor, "environment": origin}
            write_atomic_json(journal_path, journal)
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as handle:
            json.dump(request, handle, ensure_ascii=False)
            req_file = Path(handle.name)
        try:
            args = ["dataset", kind, action, "--input", str(req_file), "--json"] + (["--dry-run"] if dry_run else [])
            rc, result, error = _run_cli(root, args)
            write_atomic_json(run_dir / f"{'dry-run' if dry_run else 'mutation'}-{kind}-{uid}.json", result)
            if rc or result.get("status") != "completed":
                raise RuntimeError(result.get("summary") or error or "Unconfirmed mutation")
            if not dry_run:
                rc, readback, error = _run_cli(root, ["dataset", kind, "get", "--id", uid, "--version", ver, "--json"])
                write_atomic_json(run_dir / f"readback-{kind}-{uid}.json", readback)
                if rc or not _exact(readback, ds, actor, content=content):
                    raise RuntimeError(error or "Readback content, identity, owner or draft state did not match")
                entries[key].update(status="verified", verified_at=datetime.now(timezone.utc).isoformat())
                write_atomic_json(journal_path, journal)
        except Exception as exc:
            if not dry_run:
                entries[key].update(status="pending_reconcile", error=type(exc).__name__)
                write_atomic_json(journal_path, journal)
            raise
        finally:
            req_file.unlink(missing_ok=True)
        refs.append({"kind": kind, "uuid": uid, "version": ver, "action": action})
        actions.append(action)
    summary = {"task_id": run_dir.name, "status": "DRY_RUN" if dry_run else "SAVED_DRAFT", "dataset_refs": refs,
               "actions": actions, "timestamp": datetime.now(timezone.utc).isoformat()}
    summary.update({k: task[k] for k in ("source_id", "delivery", "request_digest") if k in task})
    if not dry_run:
        _append_result(root, summary, workspace=workspace)
    return summary


def record_no_public_data(run_dir, reason, *, root=ROOT, workspace=None):
    if os.environ.get("WORKBENCH_WORKER") == "1" or os.environ.get("WORKBENCH_READONLY") == "1":
        raise RuntimeError("Workers and readonly executions cannot record NO_PUBLIC_DATA")
    workspace, run_dir = _resolve_workspace(run_dir, workspace)
    if not reason.strip():
        raise ValueError("Missing no-public-data reason")
    with _lock(run_dir / ".persist.lock", nonblocking=True):
        if (run_dir / "persist-journal.json").exists():
            raise RuntimeError("Cannot mark an active or dispatched task as NO_PUBLIC_DATA")
        summary = {"task_id": run_dir.name, "status": "NO_PUBLIC_DATA", "reason": reason, "timestamp": datetime.now(timezone.utc).isoformat()}
        if (run_dir / "task.json").is_file():
            task = json.loads((run_dir / "task.json").read_text())
            if task.get("delivery") == "report" or task.get("mode") in ("report", "review"):
                raise RuntimeError("Report/review task cannot be recorded as NO_PUBLIC_DATA")
            summary.update({k: task[k] for k in ("source_id", "delivery", "request_digest") if k in task})
        write_atomic_json(run_dir / "no-public-data.json", summary)
        _append_result(root, summary, workspace=workspace)
        return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--intent", choices=("create", "save"))
    parser.add_argument("--delivery", choices=("report", "candidate", "draft"))
    parser.add_argument("--workspace")
    parser.add_argument("--no-public-data")
    parser.add_argument("--reference-documents")
    parser.add_argument("--flow-catalog")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    summary = (record_no_public_data(args.run_dir, args.no_public_data, workspace=args.workspace) if args.no_public_data else
               persist_run(args.run_dir, dry_run=args.dry_run, reference_documents=args.reference_documents,
                           flow_catalog=args.flow_catalog, workspace=args.workspace, intent=args.intent, delivery=args.delivery))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
