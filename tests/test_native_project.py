import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import native_events
import project
import trace as trace_module

PARENT = "12345678-1234-1234-1234-123456789abc"
CHILD = "12345678-1234-1234-1234-123456789def"
AT = "2020-12-17T12:00:00Z"


def dump(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def event(kind, **fields):
    return {"type": "response_item", "timestamp": AT, "payload": {"type": kind, **fields}}


def msg(role, body, phase=None):
    return event("message", phase=phase, role=role, content=[{"type": "input_text", "text": body}])


class NativeProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for ctx in (patch.object(project, "BASE", self.root / "projects"),
                    patch.dict(os.environ, CODEX_HOME=str(self.root), CODEX_THREAD_ID=PARENT)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.p = project.init("company", "scope")
        self.r = project.add(self.p, "a", "request")
        self.logs = self.root / "sessions" / "2026"
        self.logs.mkdir(parents=True)
        self.output = self.r / "report.md"
        self.output.write_text("t0")
        (self.r / ".env").write_text("excluded")

    def call(self, *args):
        stream = io.StringIO()
        with patch("sys.argv", ["trace.py", args[0], "company", *args[1:]]), \
                contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            trace_module.main()
        return stream.getvalue()

    def native(self, thread, parent=None, suffix=""):
        path = self.logs / f"rollout-time-{thread}{suffix}.jsonl"
        dump(path, [
            {"type": "session_meta", "payload": {"id": thread, "parent_thread_id": parent}},
            dict(msg("user", "out of range"), timestamp="2019-01-01T00:00:00Z"),
            msg("developer", "excluded"), msg("system", "excluded"),
            msg("assistant", "excluded", "analysis"), event("reasoning", text="excluded"),
            msg("user", "public question"), msg("assistant", "public result API_KEY=excluded", "final_answer"),
            event("function_call", name="get", call_id="c1", arguments="excluded"),
            event("function_call_output", call_id="c1", output="excluded")])
        return path

    def test_handoff_scope_and_automatic_child(self):
        self.native(PARENT, suffix="_segment")
        self.native(CHILD, PARENT)
        project.write(self.r / "handoff.json", {"parent_thread_id": PARENT, "thread_id": CHILD})
        self.call("capture", "t0", "--task", "a", "--since", AT)
        manifest = trace_module.verify(self.p, "t0")
        self.assertEqual(manifest["children"][0]["session"], CHILD)
        self.assertEqual(manifest["count"], 8)
        self.assertNotIn("runs/a/.env", manifest["files"])
        content = (self.p / "trajectory/t0/events.jsonl").read_text()
        for value in ("excluded", "out of range"):
            self.assertNotIn(value, content)
        self.assertIn("public question", content)
        self.assertIn("public result", content)
        self.assertIn("c1", content)

    def test_unchanged_product_is_an_input_not_an_active_child(self):
        self.native(PARENT)
        handoff = self.r / "handoff.json"
        project.write(handoff, {"parent_thread_id": PARENT, "thread_id": CHILD})
        os.utime(handoff, (1, 1))
        self.call("capture", "t1", "--task", "a", "--since", AT)
        m = trace_module.verify(self.p, "t1")
        self.assertEqual(m["children"], [])
        self.assertIn("runs/a/report.md", m["files"])

    def test_original_survives_followup_and_tampering_is_detected(self):
        (self.p / "distillation/b3ae-case/case.md").write_text("question")
        for label in ("t0", "t1"):
            self.output.write_text(label)
            self.call("capture", label, "--task", "a", "--link", PARENT)
        self.assertIn("handoff-only", self.call("verify"))
        m0, m1 = [trace_module.verify(self.p, label) for label in ("t0", "t1")]
        self.assertIn("distillation/b3ae-case/case.md", m1["files"])
        key = "runs/a/report.md"
        self.assertNotEqual(m0["files"][key], m1["files"][key])
        blob = self.p / "trajectory/_files" / m0["files"][key]
        self.assertEqual(blob.read_text(), "t0")
        with self.assertRaises(SystemExit):
            self.call("capture", "t0", "--link", PARENT)
        blob.write_text("different")
        with self.assertRaises(ValueError):
            trace_module.verify(self.p, "t0")
        trace_module.verify(self.p, "t1")
        (self.p / "trajectory/t1/events.jsonl").write_text("modified")
        with self.assertRaises(ValueError):
            trace_module.verify(self.p, "t1")

    def test_wrong_parent_or_missing_thread_has_no_partial_record(self):
        self.native(PARENT)
        self.native(CHILD, "other")
        for flag, value in (("--agent", f"a={CHILD}"), ("--thread", "a" * 32)):
            with self.assertRaises(SystemExit):
                self.call("capture", "bad", "--since", AT, flag, value)
            self.assertFalse((self.p / "trajectory/bad").exists())

    def test_reject_escape_symlink_or_overwrite(self):
        for name in ("../private", ".", "..", "/tmp", "a/b"):
            with self.assertRaises(ValueError):
                project.add(self.p, name, "request")
        with self.assertRaises(FileExistsError):
            project.add(self.p, "a", "replacement")
        (self.r / "sources/ext").symlink_to(self.output)
        with self.assertRaises(ValueError):
            trace_module.archive(self.p, ["a"])

    def test_codex_stream(self):
        p = self.root / "cli.jsonl"
        dump(p, [{"type": "thread.started", "thread_id": CHILD},
                 {"type": "item.completed", "item": {"type": "reasoning", "text": "excluded"}},
                 {"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}},
                 {"type": "turn.completed"}])
        m, events = native_events.exported(p, "codex")
        self.assertEqual(m["session"], CHILD)
        self.assertEqual(events[1]["text"], "answer")
        self.assertNotIn("excluded", str(events))

    def test_agy_resume_and_mixed_sessions(self):
        p = self.root / "agy.jsonl"
        for label in ("t0", "t1"):
            dump(p, [{"event": "init", "conversation_id": CHILD},
                     {"event": "step_update", "step_update": {"step_type": "thinking", "text_delta": "excluded"}},
                     {"event": "result", "result": {"status": "SUCCESS", "conversation_id": CHILD, "response": label}}])
            self.call("capture", label, "--stream", str(p), "--host", "agy", "--task", "a")
            m = trace_module.verify(self.p, label)
            self.assertEqual(m["session"], CHILD)
            self.assertEqual(m["count"], 1)
        dump(p, [{"event": "init", "conversation_id": PARENT},
                 {"event": "result", "result": {"conversation_id": CHILD}}])
        with self.assertRaises(ValueError):
            native_events.exported(p, "agy")
