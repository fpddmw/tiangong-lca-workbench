"""Read a selected native thread/export. Never start or steer an agent."""
import json
import os
from datetime import datetime
from pathlib import Path
import re

# Keep only visible messages and tool pointers. Source line numbers stay stable on append.
SECRET = re.compile(r"(?i)\b(?:sk-[\w-]{12,}|gh[pousr]_[\w-]{12,}|bearer\s+\S+|"
                    r"(?:[\w-]*(?:token|password|secret|api_?key))[\"']?\s*[:=]\s*[\"']?[^\s,;\"']+)")


def timestamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return t


def rows(path):
    with path.open("rb") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                yield n, json.loads(line)
            except ValueError:
                raise ValueError(f"Unreadable event: {path.name}:{n}") from None


def visible(payload):
    kind = payload.get("type")
    if kind == "message":
        who = payload.get("role")
        if who == "assistant" and payload.get("phase") not in ("commentary", "final_answer"):
            return
        if who not in ("user", "assistant"):
            return
        text = "\n".join(c["text"] for c in payload.get("content", [])
                         if c.get("type") in ("input_text", "output_text") and isinstance(c.get("text"), str))
        if text and not text.startswith(("# AGENTS.md instructions", "<environment_context>")):
            return {"event": payload.get("phase") or who, "text": SECRET.sub("[redacted]", text)}
    if kind == "agent_message":
        return {"event": "agent_message_ref", "id": payload.get("id")}
    if kind in {"function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"}:
        return {"event": kind, "call": payload.get("call_id"), "name": payload.get("name")}


def codex(thread, since, *, home=None):
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", thread):
        raise ValueError("Use the native Codex thread UUID")
    home = home or Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    start = timestamp(since)
    paths = sorted(p for folder in ("sessions", "archived_sessions")
                   for p in (home / folder).rglob(f"rollout-*-{thread}*.jsonl") if not p.is_symlink())
    events, parents, sources = [], set(), []
    for path in paths:
        if path.stat().st_mtime < start.timestamp():
            continue
        stream = rows(path)
        _, header = next(stream, (None, {}))
        meta = header.get("payload", {})
        if header.get("type") != "session_meta" or meta.get("id") != thread:
            continue
        parents.add(meta.get("parent_thread_id"))
        sources.append({k: meta.get(k) for k in ("id", "session_id", "agent_path", "cli_version")}
                       | {"file": path.name})
        turn = None
        for n, row in stream:
            b = row.get("payload") or {}
            if row["type"] == "turn_context":
                turn = b.get("turn_id")
            if row["type"] != "response_item" or timestamp(row["timestamp"]) < start:
                continue
            event = visible(b)
            if event:
                events.append(dict(event, session=thread, at=row["timestamp"], turn=turn,
                                   source=path.name, line=n))
    if len(parents) != 1 or not events:
        raise ValueError(f"No unambiguous visible Codex record for {thread} since {since}. "
                         "Check thread/time, or link the handoff explicitly.")
    return {"session": thread, "parent": parents.pop(), "sources": sources}, events


def exported(path, host, prompt=None):
    events, sessions = [], set()
    if prompt:
        events.append({"source": prompt.name, "line": 1, "event": "user",
                       "text": SECRET.sub("[redacted]", prompt.read_text(encoding="utf-8"))})
    for n, row in rows(path):
        event = {}
        if host == "agy":
            result = row.get("result") or {}
            step = row.get("step_update") or {}
            sid = row.get("conversation_id") or result.get("conversation_id") or step.get("conversation_id")
            if row.get("event") == "result":
                event = {"event": "result", "status": result.get("status"),
                         "text": SECRET.sub("[redacted]", result.get("response") or "")}
            elif step.get("step_type") in ("tool_call", "command", "run_command", "file_change", "search"):
                event = {"event": "step", "kind": step["step_type"], "index": step.get("step_index")}
        else:
            sid = row.get("thread_id")
            kind = row.get("type")
            item = row.get("item") or {}
            if kind in ("thread.started", "turn.started", "turn.completed", "turn.failed", "error"):
                event = {"event": kind}
            elif kind == "item.completed" and item.get("type") == "agent_message":
                event = {"event": "agent_message", "text": SECRET.sub("[redacted]", item.get("text") or "")}
            elif kind == "item.completed" and item.get("type") in (
                    "command_execution", "file_change", "mcp_tool_call", "web_search", "collab_tool_call"):
                event = {"event": item["type"], "id": item.get("id"), "status": item.get("status")}
        if sid:
            sessions.add(sid)
        if event:
            events.append(dict(event, source=path.name, line=n))
    if len(sessions) != 1 or not any(e["event"] != "user" for e in events):
        raise ValueError("Expected one native thread per export with recognizable events")
    session = sessions.pop()
    return {"session": session, "sources": [{"file": path.name}]}, [dict(e, session=session) for e in events]
