"""Read a selected native thread/export. Never start or steer an agent."""
import json
import os
from datetime import datetime
from pathlib import Path
import re

from tool_evidence import summary

# Keep visible messages and sanitized tool summaries, never internal deliberation.
SECRET = re.compile(r"(?i)\b(?:sk-[\w-]{12,}|gh[pousr]_[\w-]{12,}|bearer\s+\S+|"
                    r"(?:[\w-]*(?:token|password|secret|api_?key))[\"']?\s*[:=]\s*[\"']?[^\s,;\"']+)")
USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
AGY_SYS_BLOCK_RE = re.compile(
    r"<SYSTEM_MESSAGE>((?:(?!<SYSTEM_MESSAGE>).)*)</SYSTEM_MESSAGE>",
    re.DOTALL,
)
AGY_AGENT_MSG_RE = re.compile(
    r"^\[Message\]\s+timestamp=[^\s]+\s+sender=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s+priority=[^\s]+\s+content=(.*)",
    re.DOTALL,
)
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")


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
        return {"event": kind, "call": payload.get("call_id"), "name": payload.get("name"), **summary(payload)}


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


def codex_children(parent_thread, since, *, home=None):
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", parent_thread):
        raise ValueError("Use the native Codex thread UUID")
    home = Path(home) if home is not None else Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    start_ts = timestamp(since).timestamp()
    children = set()
    for folder in ("sessions", "archived_sessions"):
        root = home / folder
        if not root.is_dir() or root.is_symlink():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if not (dp / d).is_symlink())
            for fname in sorted(filenames):
                if not (fname.startswith("rollout-") and fname.endswith(".jsonl")):
                    continue
                path = dp / fname
                if path.is_symlink():
                    continue
                try:
                    if path.stat().st_mtime < start_ts:
                        continue
                    header = None
                    with path.open("rb") as f:
                        for raw in f:
                            if raw.strip():
                                header = json.loads(raw)
                                break
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(header, dict) or header.get("type") != "session_meta":
                    continue
                meta = header.get("payload")
                if not isinstance(meta, dict):
                    continue
                cid = meta.get("id")
                if (meta.get("parent_thread_id") == parent_thread
                        and isinstance(cid, str) and cid != parent_thread):
                    children.add(cid)
    return children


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
                event = {"event": "step", "kind": step["step_type"], "index": step.get("step_index"), **summary(step)}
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
                event = {"event": item["type"], "id": item.get("id"), "status": item.get("status"), **summary(item)}
        if sid:
            sessions.add(sid)
        if event:
            events.append(dict(event, source=path.name, line=n))
    if len(sessions) != 1 or not any(e["event"] != "user" for e in events):
        raise ValueError("Expected one native thread per export with recognizable events")
    session = sessions.pop()
    return {"session": session, "sources": [{"file": path.name}]}, [dict(e, session=session) for e in events]


def _agy_transcript_path(conversation_id, *, home=None):
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", conversation_id):
        raise ValueError("Use the native agy conversation UUID")
    if home is not None:
        base = Path(home)
    else:
        env_base = (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip() or (os.environ.get("AGY_HOME") or "").strip()
        base = Path(env_base) if env_base else (Path.home() / ".gemini" / "antigravity")
    cur = base
    for part in ("brain", conversation_id, ".system_generated", "logs", "transcript.jsonl"):
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Unexpected symlink in agy transcript path: {cur}")
    if not cur.is_file():
        raise ValueError(f"No native agy transcript for {conversation_id}")
    return cur


def agy_children(conversation_id, *, home=None):
    path = _agy_transcript_path(conversation_id, home=home)
    pending_invoke_slots = 0
    children = set()
    for _, row in rows(path):
        kind = row.get("type")
        if kind == "PLANNER_RESPONSE":
            tcs = row.get("tool_calls") or []
            if isinstance(tcs, list) and any(
                    isinstance(tc, dict) and tc.get("name") == "invoke_subagent" for tc in tcs):
                pending_invoke_slots = len(tcs)
            else:
                pending_invoke_slots = 0
        elif kind == "USER_INPUT":
            pending_invoke_slots = 0
        elif kind == "GENERIC" and pending_invoke_slots > 0:
            pending_invoke_slots -= 1
            content = row.get("content")
            if isinstance(content, str):
                for uid in UUID_RE.findall(content):
                    if uid.lower() != conversation_id.lower():
                        children.add(uid)
    return children


def agy(conversation_id, since, *, home=None):
    path = _agy_transcript_path(conversation_id, home=home)
    start = timestamp(since)
    events = []
    source_name = f"{conversation_id}/{path.name}"
    if path.stat().st_mtime >= start.timestamp():
        for n, row in rows(path):
            created_at = row.get("created_at")
            if not isinstance(created_at, str) or timestamp(created_at) < start:
                continue
            kind = row.get("type")
            if kind == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
                raw = row.get("content")
                if isinstance(raw, str):
                    match = USER_REQUEST_RE.search(raw)
                    text = (match.group(1) if match else raw).strip()
                    if text:
                        events.append({
                            "event": "user",
                            "text": SECRET.sub("[redacted]", text),
                            "session": conversation_id,
                            "at": created_at,
                            "step": row.get("step_index"),
                            "source": source_name,
                            "line": n,
                        })
            elif kind == "SYSTEM_MESSAGE":
                # Strict whitelist: inter-agent messages from a pure 36-char UUID sender only.
                # Parse each <SYSTEM_MESSAGE>...</SYSTEM_MESSAGE> block independently so concatenated
                # blocks (e.g. coordinator + task noise + peer) never swallow each other.
                raw = row.get("content")
                if isinstance(raw, str):
                    blocks = AGY_SYS_BLOCK_RE.findall(raw)
                    if not blocks and "<SYSTEM_MESSAGE>" not in raw:
                        blocks = [raw]
                    for block in blocks:
                        match = AGY_AGENT_MSG_RE.match(block.strip())
                        if not match:
                            continue
                        sender_id, body = match.group(1), match.group(2).strip()
                        if sender_id.lower() != conversation_id.lower() and body:
                            events.append({
                                "event": "agent_message_in",
                                "sender": sender_id,
                                "text": SECRET.sub("[redacted]", body),
                                "session": conversation_id,
                                "at": created_at,
                                "step": row.get("step_index"),
                                "source": source_name,
                                "line": n,
                            })
            elif kind == "PLANNER_RESPONSE":
                content = row.get("content")
                if isinstance(content, str) and content.strip():
                    events.append({
                        "event": "assistant",
                        "text": SECRET.sub("[redacted]", content.strip()),
                        "session": conversation_id,
                        "at": created_at,
                        "step": row.get("step_index"),
                        "source": source_name,
                        "line": n,
                    })
                tcs = row.get("tool_calls")
                if isinstance(tcs, list):
                    for idx, tc in enumerate(tcs):
                        if isinstance(tc, dict) and isinstance(tc.get("name"), str) and tc["name"]:
                            events.append({
                                "event": "tool_call",
                                "name": tc["name"], **summary(tc),
                                "call": f"s{row.get('step_index')}-{idx}",
                                "native_id": tc.get("id") or tc.get("tool_call_id"),
                                "session": conversation_id,
                                "at": created_at,
                                "step": row.get("step_index"),
                                "source": source_name,
                                "line": n,
                            })
            elif kind in ("TOOL_RESULT","TOOL_RESPONSE","GENERIC") and row.get("tool_call_id"):
                # Never infer an association solely from chronological proximity.
                call=row["tool_call_id"]
                origin=next((e for e in reversed(events) if e.get("native_id")==call),None)
                if origin:
                    events.append(dict(event="tool_result",session=conversation_id,at=created_at,
                                       step=row.get("step_index"),source=source_name,line=n,
                                       call=origin["call"],name=origin["name"],
                                       **summary({"output":row.get("output",row.get("content")), "status":row.get("status")})))
    for e in events:
        e.pop("native_id",None)
    if not events:
        raise ValueError(f"No unambiguous visible agy record for {conversation_id} since {since}. "
                         "Check thread/time, or link the handoff explicitly.")
    return {"session": conversation_id, "parent": None,
            "sources": [{"id": conversation_id, "file": source_name}]}, events
