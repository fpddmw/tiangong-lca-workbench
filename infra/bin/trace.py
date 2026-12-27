#!/usr/bin/env python3
"""Preserve evidence and native session references at a handoff, without owning execution."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

import dsh_trace
from check_skill_lock import sha256_file
from native_events import _agy_transcript_path, agy, agy_children, codex, codex_children, exported, SECRET, timestamp
from project import child, project, now, read, write

PRIVATE = {"auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json",
           "session.json", "node_modules", "__pycache__"}
RESERVED_PROJECT_TOP = {"brief.md", "project.json", "enterprise", "frozen-flow-catalog.json",
                        "runs", "trajectory", "releases", "self_eval"}
SKIP_EXTRA_DIRS = {".git", ".venv", "venv", ".cache", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
SKIP_SUFFIXES = (".key", ".pem", ".p12", ".log", ".stderr",
                 ".sqlite", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")
RAW_SESSION_RE = re.compile(r"(?i)(?:rollout|transcript).*\.jsonl$")


def _discover_tasks(p):
    runs = p / "runs"
    if not runs.is_dir() or runs.is_symlink():
        return []
    found = []
    for entry in sorted(runs.iterdir(), key=lambda x: x.name):
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir():
            continue
        task_json = entry / "task.json"
        if task_json.is_file() and not task_json.is_symlink():
            found.append(entry.name)
    return found


def _store_file(blobs, p, src, files):
    rel = src.relative_to(p)
    digest = sha256_file(src)
    dest = child(blobs, digest)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=blobs) as tmp, src.open("rb") as original:
            shutil.copyfileobj(original, tmp)
            tmp.flush()
            if sha256_file(tmp.name) != digest:
                raise ValueError(f"File changed while copying: {rel}")
            try:
                os.link(tmp.name, dest)
            except FileExistsError:
                pass
    files[rel.as_posix()] = digest


def _iter_extra_files(entry, p):
    if entry.is_symlink():
        return
    rel = entry.relative_to(p)
    if any(s.startswith(".") or s.lower() in PRIVATE or s.lower() in SKIP_EXTRA_DIRS for s in rel.parts):
        return
    if entry.is_file():
        if not entry.name.lower().endswith(SKIP_SUFFIXES) and not RAW_SESSION_RE.search(entry.name):
            yield entry
        return
    if not entry.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(entry, followlinks=False):
        dp = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".")
            and d.lower() not in PRIVATE
            and d.lower() not in SKIP_EXTRA_DIRS
            and not (dp / d).is_symlink()
        )
        for fname in sorted(filenames):
            if fname.startswith(".") or fname.lower() in PRIVATE:
                continue
            if fname.lower().endswith(SKIP_SUFFIXES) or RAW_SESSION_RE.search(fname):
                continue
            fpath = dp / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            yield fpath


def archive(p, tasks, *, include_project_extras=False):
    targets = ["brief.md", "project.json", "enterprise", "frozen-flow-catalog.json"]
    targets.extend(f"runs/{t}" for t in tasks)
    blobs = child(p / "trajectory", "_files")
    blobs.mkdir(exist_ok=True)
    files = {}
    for name in targets:
        root = p / name
        if root.is_symlink():
            raise ValueError(f"Cannot archive symlink: {root}")
        for src in sorted(root.rglob("*")) if root.is_dir() else [root]:
            rel = src.relative_to(p)
            if any(s.startswith(".") or s.lower() in PRIVATE for s in rel.parts):
                continue
            if src.is_symlink():
                raise ValueError(f"Cannot archive symlink: {rel}")
            if not src.is_file() or src.suffix.lower() in (".key", ".pem", ".p12", ".log", ".stderr"):
                continue
            _store_file(blobs, p, src, files)
    if include_project_extras:
        task_set = set(tasks)
        runs = p / "runs"
        if runs.is_dir() and not runs.is_symlink():
            for entry in sorted(runs.iterdir(), key=lambda x: x.name):
                if entry.name in task_set:
                    continue
                for src in _iter_extra_files(entry, p):
                    _store_file(blobs, p, src, files)
        for entry in sorted(p.iterdir(), key=lambda x: x.name):
            if entry.name in RESERVED_PROJECT_TOP:
                continue
            for src in _iter_extra_files(entry, p):
                _store_file(blobs, p, src, files)
    return files


def capture(p, args):
    folder = child(p / "trajectory", args.label)
    if folder.exists() or args.label == "_files":
        raise ValueError(f"Choose a new checkpoint label: {args.label}")
    since = args.since or read(p / "project.json")["created"]
    tasks = list(dict.fromkeys(args.task))
    if args.all_tasks:
        for discovered in _discover_tasks(p):
            if discovered not in tasks:
                tasks.append(discovered)
    agents = []
    for spec in args.agent:
        task, sep, thread = spec.partition("=")
        if not sep or not thread:
            raise ValueError("Expected --agent task=child-thread-uuid")
        agents.append((task, thread))
        if task not in tasks:
            tasks.append(task)
    for task in tasks:
        if not (child(p / "runs", task) / "task.json").is_file():
            raise ValueError(f"Unknown task: {task}")
    if (args.stream or args.link) and args.since:
        raise ValueError("--since applies to native logs only")
    if not args.stream and args.prompt:
        raise ValueError("--prompt requires --stream")
    if args.agent and (args.link or args.stream):
        raise ValueError("Map native children on the parent thread")
    if args.auto_children and (args.link or args.stream):
        raise ValueError("Auto-discover native children on the parent thread")
    if args.dsh_stream and (args.stream or args.link):
        raise ValueError("Attach DSH traces to a native Codex or AGY parent")
    if args.host == "dsh":
        if not args.stream or args.prompt:
            raise ValueError("Use --host dsh --stream FILE filtered by dsh_trace.py")
        allow_partial = bool(getattr(args, "allow_partial", False))
        meta, events = dsh_trace.load(args.stream, allow_partial=allow_partial)
        meta.pop("host")
        origin = getattr(args, "origin", None) or "unknown"
        handoff_from = getattr(args, "handoff_from", None)
        handoff_sha = getattr(args, "handoff_sha256", None)
        for event in events:
            if event["event"] == "agent_message_in":
                event["origin"] = origin
                if origin == "human":
                    event["event"] = "user"
                    event["human_in_the_loop"] = True
                else:
                    event["human_in_the_loop"] = False
                if handoff_from:
                    event["forwarded_from"] = handoff_from
                if handoff_sha:
                    event["handoff_sha256"] = handoff_sha
    elif args.stream:
        meta, events = exported(args.stream, args.host, args.prompt)
    elif args.link:
        warned = False
        if args.host == "agy":
            try:
                local_path = _agy_transcript_path(args.link)
            except ValueError:
                local_path = None
            if local_path is not None:
                print(
                    f"warning: --link records 0 events (coverage=handoff-only); native agy transcript exists for {args.link} ({local_path}); "
                    "use --thread instead of --link to preserve sanitized visible events",
                    file=sys.stderr,
                )
                warned = True
        if not warned:
            print(
                f"warning: --link records 0 events (coverage=handoff-only) for {args.host}:{args.link}; "
                "use --thread or --stream when native logs are available",
                file=sys.stderr,
            )
        meta, events = {"session": args.link, "sources": []}, []
    elif args.host == "codex":
        thread = args.thread or os.environ.get("CODEX_THREAD_ID")
        if not thread:
            raise ValueError("Provide --thread, --stream or --link")
        meta, events = codex(thread, since)
    else:
        thread = (
            args.thread
            or (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
            or (os.environ.get("AGY_CONVERSATION_ID") or "").strip()
        )
        if not thread:
            raise ValueError("Provide --thread, --stream or --link")
        meta, events = agy(thread, since)
    children = []
    if not args.stream and not args.link:
        for task in tasks:
            handoff = p / "runs" / task / "handoff.json"
            if handoff.is_symlink():
                raise ValueError(f"Unexpected symlink: {handoff}")
            if (handoff.is_file() and handoff.stat().st_mtime >= timestamp(since).timestamp()
                    and not any(t == task for t, _ in agents)):
                h = read(handoff)
                parent_id = h.get("parent_thread_id") or h.get("parent_conversation_id")
                child_id = h.get("thread_id") or h.get("conversation_id")
                if parent_id == meta["session"] and child_id:
                    agents.append((task, child_id))
    seen = set()
    raw_agy_children = None
    allowed_agy_children = None
    if args.host == "agy" and (agents or args.auto_children) and not args.stream and not args.link:
        raw_agy_children = agy_children(meta["session"])
        allowed_agy_children = {c.lower() for c in raw_agy_children}
    for task, thread in dict.fromkeys(agents):
        if args.host == "agy":
            if thread.lower() not in (allowed_agy_children or set()):
                raise ValueError(f"Wrong parent for {thread}")
            sub, extra = agy(thread, since)
            sub["parent"] = meta["session"]
        else:
            sub, extra = codex(thread, since)
            if sub["parent"] != meta["session"]:
                raise ValueError(f"Wrong parent for {thread}")
        children.append(dict(sub, task=task))
        key = thread.lower() if args.host == "agy" else thread
        if key not in seen:
            events.extend(extra)
            seen.add(key)
    unresolved_children = []
    if args.auto_children and not args.stream and not args.link:
        if args.host == "agy":
            known = {t.lower() for _, t in agents}
            discovered_children = sorted(raw_agy_children or set())
        else:
            known = {t for _, t in agents}
            discovered_children = sorted(codex_children(meta["session"], since))
        for cid in discovered_children:
            key = cid.lower() if args.host == "agy" else cid
            if key in known:
                continue
            known.add(key)
            try:
                if args.host == "agy":
                    sub, extra = agy(cid, since)
                    sub["parent"] = meta["session"]
                else:
                    sub, extra = codex(cid, since)
                    if sub["parent"] != meta["session"]:
                        raise ValueError(f"Wrong parent for {cid}")
            except (ValueError, OSError) as exc:
                unresolved_children.append({"session": cid, "reason": str(exc)})
                continue
            children.append(dict(sub, task="auto"))
            if key not in seen:
                events.extend(extra)
                seen.add(key)
    # DSH is a separate CLI. Link only the invocations explicitly supplied by
    # the operator, never infer parentage from local folder names or timestamps.
    linked = {}
    imported = set()
    for path in args.dsh_stream:
        sub, extra = dsh_trace.load(path)
        digest = sub["sources"][0]["sha256"]
        if digest in imported:
            raise ValueError("Duplicate DSH trace")
        imported.add(digest)
        thread = sub["session"]
        if thread not in linked:
            linked[thread] = dict(session=thread, host="dsh", task="explicit", sources=[])
            children.append(linked[thread])
        linked[thread]["sources"].append(dict(sub["sources"][0], status=sub["status"]))
        events.extend(extra)
    if children:
        events.sort(key=lambda e: timestamp(e["at"]))
    files = archive(p, tasks, include_project_extras=args.all_tasks)
    versions={}
    if args.related_to:
        prior=child(p/"trajectory",args.related_to)/"manifest.json"
        if prior.exists():
            if prior.is_symlink():
                raise ValueError("linked predecessor")
            previous=read(prior)
            common=set(tasks)&set(previous["tasks"])
            def in_scope(k):
                if args.all_tasks:
                    return True
                return k.startswith("enterprise/") or any(k.startswith(f"runs/{t}/") for t in common)
            changes=[dict(path=k,before=previous["files"].get(k),after=files.get(k))
                      for k in sorted(files.keys()|previous["files"].keys()) if in_scope(k)
                      and files.get(k)!=previous["files"].get(k)]
            versions=dict(predecessor_sha256=sha256_file(prior),changes=changes)
            prev_session = previous.get("session")
            cur_session = meta.get("session")
            handoff_from = getattr(args, "handoff_from", None)
            handoff_sha = getattr(args, "handoff_sha256", None)
            if prev_session and cur_session and prev_session != cur_session:
                versions["session_transition"] = {
                    "kind": "handoff" if handoff_from else "successor",
                    "predecessor_label": args.related_to,
                    "predecessor_session_ref": sha256(str(prev_session).encode("utf-8")).hexdigest()[:20],
                    "successor_session_ref": sha256(str(cur_session).encode("utf-8")).hexdigest()[:20],
                    "handoff_from": handoff_from,
                    "handoff_sha256": handoff_sha,
                }
            elif handoff_from or handoff_sha:
                versions["session_transition"] = {
                    "kind": "handoff_same_session",
                    "predecessor_label": args.related_to,
                    "handoff_from": handoff_from,
                    "handoff_sha256": handoff_sha,
                }
    origin_val = getattr(args, "origin", None)
    record = dict(meta, **versions, label=args.label, created=now(), tasks=tasks, host=args.host,
                  role=args.role, related_to=args.related_to, children=children,
                  since=None if args.stream or args.link else since,
                  coverage="handoff-only" if args.link else ("partial-export" if meta.get("partial") else "export") if args.stream else "visible-events",
                  note=SECRET.sub("[redacted]", args.note), files=files, count=len(events))
    if origin_val:
        record["origin"] = origin_val
    if unresolved_children:
        record["unresolved_children"] = unresolved_children
    with tempfile.TemporaryDirectory(dir=folder.parent) as td:
        data = Path(td) / "events.jsonl"
        with data.open("x", encoding="utf-8") as out:
            for e in events:
                out.write(json.dumps(e, ensure_ascii=False) + "\n")
        record["events_sha256"] = sha256_file(data)
        write(Path(td) / "manifest.json", record)
        Path(td).rename(folder)
    print(folder, record["session"], f"{len(events)} events, {len(files)} files")


def verify(p, label):
    folder = child(p / "trajectory", label)
    m = read(folder / "manifest.json")
    if sha256_file(folder / "events.jsonl") != m["events_sha256"]:
        raise ValueError(f"Changed events: {label}")
    for rel, digest in m["files"].items():
        if sha256_file(child(folder.parent / "_files", digest)) != digest:
            raise ValueError(f"Changed archive: {label}/{rel}")
    return m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("capture", "show", "verify"):
        s = sub.add_parser(cmd)
        s.add_argument("project")
        if cmd == "verify":
            continue
        s.add_argument("label")
        if cmd == "show":
            s.add_argument("path", nargs="?", help="project-relative file, defaults to manifest")
            continue
        s.add_argument("--task", action="append", default=[])
        s.add_argument("--all-tasks", action="store_true",
                       help="include all registered tasks and extra project files")
        s.add_argument("--agent", action="append", default=[], metavar="TASK=CHILD_UUID")
        s.add_argument("--auto-children", action="store_true",
                       help="discover direct native child sessions automatically")
        s.add_argument("--dsh-stream", action="append", type=Path, default=[],
                       help="Attach a filtered DSH invocation to this native session (repeatable)")
        s.add_argument("--host", choices=("codex", "agy", "dsh"), default="codex")
        s.add_argument("--role", default="main")
        s.add_argument("--origin", choices=("human", "proxy", "method", "system", "unknown"),
                       help="Verified sender origin for incoming prompt events (distinguishes outer proxy vs real human)")
        s.add_argument("--handoff-from", help="Predecessor snapshot label or session ref when forwarding an enterprise-written handoff")
        s.add_argument("--handoff-sha256", help="SHA-256 digest of the verbatim enterprise-written handoff text")
        s.add_argument("--allow-partial", action="store_true", help="Allow capturing an interrupted DSH stream marked partial")
        s.add_argument("--related-to", help="project checkpoint for this side conversation")
        s.add_argument("--note", default="")
        s.add_argument("--since", help="ISO timestamp, default project creation")
        source = s.add_mutually_exclusive_group()
        source.add_argument(
            "--thread",
            help=(
                "native Codex thread or agy conversation UUID "
                "(CODEX_THREAD_ID / ANTIGRAVITY_CONVERSATION_ID, fallback AGY_CONVERSATION_ID); "
                "extracts visible events and redacted summaries only, safe for export-pkg"
            ),
        )
        source.add_argument("--stream", type=Path, help="one native JSONL export")
        source.add_argument(
            "--link",
            help=(
                "native ID ONLY when native logs do not exist on disk "
                "(records 0 events / coverage=handoff-only; do NOT use --link to avoid privacy leaks)"
            ),
        )
        s.add_argument("--prompt", type=Path, help="public prompt accompanying an export")
    a = parser.parse_args()
    try:
        p = project(a.project)
        if a.command == "capture":
            if a.related_to:
                verify(p, a.related_to)
            capture(p, a)
        elif a.command == "show":
            m = verify(p, a.label)
            if a.path:
                with child(p / "trajectory/_files", m["files"][a.path]).open("rb") as f:
                    shutil.copyfileobj(f, sys.stdout.buffer)
            else:
                print(json.dumps(m, ensure_ascii=False, indent=2))
        else:
            records = sorted((p / "trajectory").glob("*/manifest.json"))
            if not records:
                raise ValueError("No captures")
            for path in records:
                m = verify(p, path.parent.name)
                print(m["label"], m["coverage"], m["count"], "events", len(m["files"]), "files OK")
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
