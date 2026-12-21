#!/usr/bin/env python3
"""Preserve evidence and native session references at a handoff, without owning execution."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from check_skill_lock import sha256_file
from native_events import agy, agy_children, codex, exported, SECRET, timestamp
from project import child, project, now, read, write

PRIVATE = {"auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json",
           "session.json", "node_modules", "__pycache__"}


def archive(p, tasks):
    targets = ["brief.md", "project.json", "enterprise", "frozen-flow-catalog.json", "evaluation", "distillation"]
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
    return files


def capture(p, args):
    folder = child(p / "trajectory", args.label)
    if folder.exists() or args.label == "_files":
        raise ValueError(f"Choose a new checkpoint label: {args.label}")
    since = args.since or read(p / "project.json")["created"]
    tasks = list(dict.fromkeys(args.task))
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
    if args.stream:
        meta, events = exported(args.stream, args.host, args.prompt)
    elif args.link:
        meta, events = {"session": args.link, "sources": []}, []
    elif args.host == "codex":
        thread = args.thread or os.environ.get("CODEX_THREAD_ID")
        if not thread:
            raise ValueError("Provide --thread, --stream or --link")
        meta, events = codex(thread, since)
    else:
        thread = args.thread or os.environ.get("AGY_CONVERSATION_ID")
        if not thread:
            raise ValueError("Provide --thread, --stream or --link")
        meta, events = agy(thread, since)
    if (args.stream or args.link) and args.since:
        raise ValueError("--since applies to native logs only")
    if not args.stream and args.prompt:
        raise ValueError("--prompt requires --stream")
    if args.agent and (args.link or args.stream):
        raise ValueError("Map native children on the parent thread")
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
    allowed_agy_children = None
    if args.host == "agy" and agents and not args.stream and not args.link:
        allowed_agy_children = {c.lower() for c in agy_children(meta["session"])}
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
        if thread not in seen:
            events.extend(extra)
            seen.add(thread)
    if agents:
        events.sort(key=lambda e: timestamp(e["at"]))
    files = archive(p, tasks)
    versions={}
    if args.related_to:
        prior=child(p/"trajectory",args.related_to)/"manifest.json"
        if prior.exists():
            if prior.is_symlink():
                raise ValueError("linked predecessor")
            previous=read(prior)
            common=set(tasks)&set(previous["tasks"])
            def in_scope(k):
                return k.startswith("enterprise/") or any(k.startswith(f"runs/{t}/") for t in common)
            changes=[dict(path=k,before=previous["files"].get(k),after=files.get(k))
                      for k in sorted(files.keys()|previous["files"].keys()) if in_scope(k)
                      and files.get(k)!=previous["files"].get(k)]
            versions=dict(predecessor_sha256=sha256_file(prior),changes=changes)
    record = dict(meta, **versions, label=args.label, created=now(), tasks=tasks, host=args.host,
                  role=args.role, related_to=args.related_to, children=children,
                  since=None if args.stream or args.link else since,
                  coverage="handoff-only" if args.link else "export" if args.stream else "visible-events",
                  note=SECRET.sub("[redacted]", args.note), files=files, count=len(events))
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
        s.add_argument("--agent", action="append", default=[], metavar="TASK=CHILD_UUID")
        s.add_argument("--host", choices=("codex", "agy"), default="codex")
        s.add_argument("--role", default="main")
        s.add_argument("--related-to", help="project checkpoint for this side conversation")
        s.add_argument("--note", default="")
        s.add_argument("--since", help="ISO timestamp, default project creation")
        source = s.add_mutually_exclusive_group()
        source.add_argument("--thread", help="native Codex thread or agy conversation UUID (CODEX_THREAD_ID / AGY_CONVERSATION_ID)")
        source.add_argument("--stream", type=Path, help="one native JSONL export")
        source.add_argument("--link", help="native ID when no event export is available")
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
