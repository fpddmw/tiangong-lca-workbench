#!/usr/bin/env python3
"""Filter DSH headless --json as it runs. Never spawn, resume or schedule a task."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from check_skill_lock import sha256_file
from native_events import SECRET, rows, timestamp
from tool_evidence import SAFE_PROGRAMS, summary


def _visible(text):
    if not isinstance(text, str):
        return ""
    text = SECRET.sub("[redacted]", text)
    return re.sub(r"/(?:Users|home)/[^/\s]+", "[home]", text)


def _safe(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,128}", value) and not SECRET.search(value) else None


def _evidence(raw):
    """Accept only known summary fields, even if a filtered file was edited."""
    if not isinstance(raw, dict):
        return {}
    result = {}
    if _safe(raw.get("status")):
        result["status"] = raw["status"]
    if type(raw.get("exit_code")) is int:
        result["exit_code"] = raw["exit_code"]
    for key in ("input", "output"):
        obj = raw.get(key)
        if isinstance(obj, dict) and re.fullmatch("[0-9a-f]{64}", str(obj.get("sha256"))):
            result[key] = {"sha256": obj["sha256"]}
            for name in ("bytes", "lines", "items", "results", "rows", "matches"):
                if type(obj.get(name)) is int:
                    result[key][name] = obj[name]
    params = raw.get("parameters")
    if isinstance(params, dict):
        safe = summary({"input": params})["evidence"].get("parameters", {})
        if isinstance(params.get("program"), str) and params["program"] in SAFE_PROGRAMS:
            safe["program"] = params["program"]
        result["parameters"] = safe
    return result


def record(stream, output, prompt=None, *, allow_partial=False):
    """Project a single invocation to visible events, using UTC receipt times."""
    session = turn = reason = None
    tools = {}

    def emit(kind, native_at=None, **fields):
        event = dict(session=session, at=datetime.now(timezone.utc).isoformat(),
                     event=kind, turn=turn, **fields)
        if isinstance(native_at, str) and native_at.strip():
            try:
                timestamp(native_at.strip())
                event["native_at"] = native_at.strip()
            except ValueError:
                pass
        output.write(json.dumps(event, ensure_ascii=False) + "\n")
        output.flush()

    for line in stream:
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or reason is not None:
            raise ValueError("Expected one DSH invocation")
        kind = row.get("type")
        nat = row.get("timestamp") or row.get("at")
        if kind == "session":
            sid = row.get("sessionId")
            if session or not isinstance(sid, str) or not re.fullmatch(r"session-[\da-fA-F-]{36}", sid):
                raise ValueError("Expected one DSH session UUID")
            session = sid
            emit("session", native_at=nat)
            if prompt:
                emit("agent_message_in", text=_visible(prompt))
        elif not session:
            raise ValueError("Expected DSH session header")
        elif kind == "status" and row.get("phase") == "turn_start":
            if type(row.get("turn")) is int:
                turn = row["turn"]
        elif kind in ("tool_call", "tool_result"):
            raw_call = row.get("callId")
            call = sha256(raw_call.encode()).hexdigest()[:24] if isinstance(raw_call, str) else None
            if kind == "tool_call":
                tools[call] = _safe(row.get("tool"))
            emit(kind, native_at=nat, call=call, name=tools.get(call), **summary(row))
        elif kind == "final":
            if row.get("sessionId") != session:
                raise ValueError("DSH final does not match session header")
            reason = _safe((row.get("reason") or {}).get("kind")) or "unknown"
            emit("result", native_at=nat, text=_visible(row.get("text")), evidence={"status": reason})
        # Intentionally exclude thinking, raw tools, status payloads and duplicate text deltas.
    if reason is None:
        if allow_partial and session is not None:
            return "partial"
        raise ValueError("DSH stream ended without final; keep partial log for diagnosis")
    return reason


def load(path, *, allow_partial=False):
    """Read only filtered records. Reject mixed sessions and (unless allow_partial) incomplete files."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("Select a local DSH trace file")
    digest = sha256_file(path)
    events = []
    session = None
    for n, row in rows(path):
        if not isinstance(row, dict):
            raise ValueError("Invalid DSH trace record")
        ev = row.get("event")
        if ev not in {"session", "agent_message_in", "tool_call", "tool_result", "result"}:
            raise ValueError("Use dsh_trace.py to filter the DSH stream first")
        if not events:
            session = row.get("session")
            if ev != "session" or not isinstance(session, str) or not re.fullmatch(r"session-[\da-fA-F-]{36}", session):
                raise ValueError("Missing DSH session header")
        elif ev == "session" or session != row.get("session") or events[-1]["event"] == "result":
            raise ValueError("Mixed or concatenated DSH invocations")
        if not isinstance(row.get("at"), str):
            raise ValueError("Missing DSH event time")
        timestamp(row["at"])
        event = dict(event=ev, session=session, at=row["at"], line=n, source=path.name)
        if isinstance(row.get("native_at"), str):
            timestamp(row["native_at"])
            event["native_at"] = row["native_at"]
        if type(row.get("turn")) is int:
            event["turn"] = row["turn"]
        if ev in ("agent_message_in", "result"):
            event["text"] = _visible(row.get("text"))
        if ev.startswith("tool_"):
            event.update(name=_safe(row.get("name")), call=_safe(row.get("call")))
        event["evidence"] = _evidence(row.get("evidence"))
        # Stable within a resumed conversation, even after delivery removes raw IDs.
        event["evidence"]["session_ref"] = sha256(session.encode()).hexdigest()[:20]
        event["evidence"]["invocation_ref"] = digest[:20]
        events.append(event)
    if not events or sha256_file(path) != digest:
        raise ValueError("Incomplete or changed DSH trace")
    is_complete = events[-1]["event"] == "result"
    if not is_complete and not allow_partial:
        raise ValueError("Incomplete or changed DSH trace")
    status = events[-1]["evidence"].get("status") if is_complete else "partial"
    return {"session": session, "host": "dsh", "status": status, "partial": not is_complete,
            "sources": [{"file": path.name, "sha256": digest}]}, events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New file outside the product workspace")
    parser.add_argument("--prompt", type=Path, help="Optional public task sent to DSH via stdin")
    parser.add_argument("--allow-partial", action="store_true", help="Exit 0 and mark partial if stream ends without final")
    args = parser.parse_args()
    try:
        prompt = args.prompt.read_text(encoding="utf-8") if args.prompt else None
        with open(args.out, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
            reason = record(sys.stdin, out, prompt, allow_partial=args.allow_partial)
        if reason not in ("completed", "partial") or (reason == "partial" and not args.allow_partial):
            raise ValueError(f"DSH ended with {reason}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
