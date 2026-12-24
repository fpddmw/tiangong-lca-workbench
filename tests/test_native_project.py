import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dsh_trace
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

    def test_dsh_explicit_parallel_and_resume(self):
        self.native(PARENT)
        args = []
        for label, thread in (("a1", CHILD), ("b1", PARENT), ("a2", CHILD)):
            log = self.root / (label + ".jsonl")
            sid = "session-" + thread
            raw = [
                {"type": "session", "sessionId": sid, "cwd": "/Users/excluded"},
                {"type": "status", "phase": "turn_start", "turn": 2 if label == "a2" else 1},
                {"type": "thinking", "text": "excluded"},
                {"type": "tool_call", "tool": "bash", "callId": "call_0|item_1",
                 "input": {"command": "cat excluded"}},
                {"type": "tool_result", "callId": "call_0|item_1", "result": "excluded"},
                {"type": "text", "text": "excluded"},
                {"type": "final", "sessionId": sid, "reason": {"kind": "completed"},
                 "text": "done " + label + " API_KEY=excluded"},
            ]
            with log.open("w") as out:
                dsh_trace.record(map(json.dumps, raw), out, "check " + label)
            self.assertNotIn("excluded", log.read_text())
            args.extend(("--dsh-stream", str(log)))
        self.call("capture", "mix", "--since", AT, *args)
        m = trace_module.verify(self.p, "mix")
        self.assertEqual([len(c["sources"]) for c in m["children"]], [2, 1])
        data = (self.p / "trajectory/mix/events.jsonl").read_text()
        events = [e for e in map(json.loads, data.splitlines()) if e["session"].startswith("session-")]
        self.assertNotIn("excluded", json.dumps(events))
        self.assertEqual(sum(e["event"] == "result" for e in events), 3)
        self.assertEqual(len({e["evidence"]["session_ref"] for e in events}), 2)
        self.assertEqual(len({e["evidence"]["invocation_ref"] for e in events}), 3)
        calls = [e["call"] for e in events if e["event"].startswith("tool_")]
        self.assertTrue(all(calls))
        self.assertEqual(calls[0], calls[1])
        self.call("capture", "standalone", "--host", "dsh", "--stream", str(log))
        self.assertEqual(trace_module.verify(self.p, "standalone")["session"], sid)
        with self.assertRaises(SystemExit):
            self.call("capture", "dup", "--since", AT, *args, *args[:2])

    def test_dsh_reject_mixed_partial_and_raw(self):
        header = {"type": "session", "sessionId": "session-" + PARENT}
        output = io.StringIO()
        with self.assertRaises(ValueError):
            dsh_trace.record([json.dumps(header)], output)
        with self.assertRaises(ValueError):
            dsh_trace.record([json.dumps(header)] * 2, output)
        path = self.root / "raw.jsonl"
        dump(path, [header, {"type": "thinking", "text": "excluded"}])
        with self.assertRaises(ValueError):
            dsh_trace.load(path)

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
        (self.p / "enterprise/overview.md").write_text("shared facts")
        # Legacy evaluation/distillation dirs are NOT created by init and NOT scooped into new production archives
        self.assertFalse((self.p / "evaluation").exists())
        self.assertFalse((self.p / "distillation").exists())
        self.assertTrue((self.p / "releases").is_dir())
        (self.p / "evaluation").mkdir()
        (self.p / "evaluation/legacy.md").write_text("isolated")
        for label in ("t0", "t1"):
            self.output.write_text(label)
            self.call("capture", label, "--task", "a", "--link", PARENT)
        self.assertIn("handoff-only", self.call("verify"))
        m0, m1 = [trace_module.verify(self.p, label) for label in ("t0", "t1")]
        self.assertIn("enterprise/overview.md", m1["files"])
        self.assertNotIn("evaluation/legacy.md", m1["files"])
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

    def test_projects_base_env_and_dotenv_resolution(self):
        env_dir = self.root / "custom-projects"
        alias_dir = self.root / "alias-projects"
        dotenv_file = self.root / ".env.test"
        dotenv_file.write_text(f"TIANGONG_LCA_PROJECTS_DIR={self.root / 'dotenv-projects'}\n", encoding="utf-8")
        with patch.object(project, "BASE", project.DEFAULT_BASE):
            self.assertEqual(
                project.projects_base(env={"TIANGONG_LCA_PROJECTS_DIR": str(env_dir)}, env_file=dotenv_file),
                env_dir,
            )
            self.assertEqual(
                project.projects_base(env={"LCA_PROJECTS_DIR": str(alias_dir)}, env_file=dotenv_file),
                alias_dir,
            )
            self.assertEqual(
                project.projects_base(env={}, env_file=dotenv_file),
                self.root / "dotenv-projects",
            )
            self.assertEqual(
                project.projects_base(env={}, env_file=self.root / "missing.env"),
                project.DEFAULT_BASE,
            )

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

    def test_delta_and_tool_hashes(self):
        self.native(PARENT)
        self.call("capture","old","--task","a","--since",AT)
        self.output.write_text("new value")
        self.call("capture","new","--task","a","--since",AT,"--related-to","old")
        m=trace_module.verify(self.p,"new")
        self.assertEqual(m["changes"][0]["before"],trace_module.verify(self.p,"old")["files"]["runs/a/report.md"])
        self.assertEqual(m["changes"][0]["after"],m["files"]["runs/a/report.md"])
        rows=[json.loads(line) for line in (self.p/"trajectory/new/events.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows[-2]["evidence"]["input"]["sha256"]),64)
        self.assertEqual(rows[-1]["evidence"]["output"]["lines"],1)

    def test_agy_summary_explicit_join_only(self):
        home=self.root/"agy"
        self._agy_transcript(PARENT,[
            dict(type="PLANNER_RESPONSE",step_index=1,created_at=AT,
                tool_calls=[dict(id="foo",name="search",args=dict(query="recycled glass",token="sensitive")),
                    dict(id="bar",name="command",args=dict(CommandLine="python3 foo.py --password sensitive",
                    TargetFile="/Users/private/sensitive.json"))]),
            dict(type="GENERIC",created_at=AT,content="sensitive"),
            dict(type="TOOL_RESULT",tool_call_id="foo",created_at=AT,
                 output={"items":["sensitive","sensitive"]},status="completed")],agy_home=home)
        _, events=native_events.agy(PARENT,AT,home=home)
        self.assertEqual(len(events),3)
        self.assertEqual(events[0]["evidence"]["parameters"],{"query":"recycled glass"})
        self.assertEqual(events[1]["evidence"]["parameters"],{"program":"python3"})
        self.assertEqual(events[2]["call"],events[0]["call"])
        self.assertEqual(events[2]["evidence"]["output"]["items"],2)
        self.assertNotIn("sensitive",json.dumps(events))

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

    def _agy_transcript(self, conv_id, rows_list, *, agy_home):
        logs_dir = agy_home / "brain" / conv_id / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        path = logs_dir / "transcript.jsonl"
        dump(path, rows_list)
        return path

    def test_agy_native_capture_filters_private_fields_and_links_subagent(self):
        agy_home = self.root / "agy_home"
        with patch.dict(os.environ, AGY_HOME=str(agy_home), AGY_CONVERSATION_ID=PARENT, ANTIGRAVITY_APP_DATA_DIR="", ANTIGRAVITY_CONVERSATION_ID=""):
            self._agy_transcript(PARENT, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2019-01-01T00:00:00Z",
                 "content": "<USER_REQUEST>\nout of range\n</USER_REQUEST>"},
                {"step_index": 1, "source": "SYSTEM_INJECTED", "type": "USER_INPUT", "created_at": AT,
                 "content": "hidden system prompt"},
                {"step_index": 2, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": AT,
                 "content": "<USER_REQUEST>\npublic agy task\n</USER_REQUEST>\n<ADDITIONAL_METADATA>secret-meta</ADDITIONAL_METADATA>"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": AT,
                 "thinking": "private-chain-of-thought",
                 "tool_calls": [{"name": "invoke_subagent", "args": {"Prompt": "secret-arg"}}]},
                {"step_index": 4, "source": "MODEL", "type": "GENERIC", "created_at": AT,
                 "content": f"Subagent launched with conversationId: {CHILD} raw-generic-secret"},
                {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": AT,
                 "thinking": "private-thought-2",
                 "content": "agy answer API_KEY=excluded-token"},
            ], agy_home=agy_home)
            self._agy_transcript(CHILD, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": AT,
                 "content": "<USER_REQUEST>\nchild task\n</USER_REQUEST>"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": AT,
                 "thinking": "child-private-thinking", "content": "child finished"},
            ], agy_home=agy_home)
            project.write(self.r / "handoff.json", {"parent_conversation_id": PARENT, "conversation_id": CHILD})
            self.call("capture", "t0", "--host", "agy", "--task", "a", "--since", AT)
            m = trace_module.verify(self.p, "t0")
            self.assertEqual(m["host"], "agy")
            self.assertEqual(m["coverage"], "visible-events")
            self.assertEqual(m["session"], PARENT)
            self.assertEqual(len(m["children"]), 1)
            self.assertEqual(m["children"][0]["session"], CHILD)
            self.assertEqual(m["children"][0]["parent"], PARENT)
            content = (self.p / "trajectory/t0/events.jsonl").read_text()
            for hidden in ("out of range", "hidden system prompt", "secret-meta",
                           "private-chain-of-thought", "secret-arg", "raw-generic-secret",
                           "private-thought-2", "excluded-token", "child-private-thinking"):
                self.assertNotIn(hidden, content)
            for visible_text in ("public agy task", "invoke_subagent", "agy answer", "child task", "child finished"):
                self.assertIn(visible_text, content)

    def test_agy_native_rejects_wrong_parent_missing_and_symlink(self):
        agy_home = self.root / "agy_home"
        other = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        with patch.dict(os.environ, AGY_HOME=str(agy_home), AGY_CONVERSATION_ID=PARENT, ANTIGRAVITY_APP_DATA_DIR="", ANTIGRAVITY_CONVERSATION_ID=""):
            self._agy_transcript(PARENT, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": AT,
                 "content": "<USER_REQUEST>\nparent\n</USER_REQUEST>"},
                {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": AT,
                 "content": "no subagents"},
            ], agy_home=agy_home)
            self._agy_transcript(CHILD, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": AT,
                 "content": "<USER_REQUEST>\nunrelated\n</USER_REQUEST>"},
            ], agy_home=agy_home)
            for flag, value in (("--agent", f"a={CHILD}"), ("--thread", other)):
                with self.assertRaises(SystemExit):
                    self.call("capture", "bad", "--host", "agy", "--since", AT, flag, value)
                self.assertFalse((self.p / "trajectory/bad").exists())
            sym_dir = agy_home / "brain" / other / ".system_generated" / "logs"
            sym_dir.mkdir(parents=True)
            (sym_dir / "transcript.jsonl").symlink_to(agy_home / "brain" / PARENT / ".system_generated" / "logs" / "transcript.jsonl")
            with self.assertRaises(ValueError):
                native_events.agy(other, AT, home=agy_home)

    def test_agy_native_t1_resume_keeps_parent_verified_from_t0(self):
        agy_home = self.root / "agy_home"
        t1_at = "2020-12-18T12:00:00Z"
        with patch.dict(os.environ, AGY_HOME=str(agy_home), AGY_CONVERSATION_ID=PARENT, ANTIGRAVITY_APP_DATA_DIR="", ANTIGRAVITY_CONVERSATION_ID=""):
            self._agy_transcript(PARENT, [
                {"step_index": 0, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": AT,
                 "tool_calls": [{"name": "invoke_subagent", "args": {}}]},
                {"step_index": 1, "source": "MODEL", "type": "GENERIC", "created_at": AT,
                 "content": f"spawned {CHILD}"},
                {"step_index": 2, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": t1_at,
                 "content": "<USER_REQUEST>\nfollowup\n</USER_REQUEST>"},
                {"step_index": 3, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": t1_at,
                 "content": "followup done"},
            ], agy_home=agy_home)
            self._agy_transcript(CHILD, [
                {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": AT,
                 "content": "<USER_REQUEST>\nt0 child\n</USER_REQUEST>"},
                {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": t1_at,
                 "content": "<USER_REQUEST>\nt1 child\n</USER_REQUEST>"},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": t1_at,
                 "content": "child revised"},
            ], agy_home=agy_home)
            self.call("capture", "t1", "--host", "agy", "--agent", f"a={CHILD}", "--since", t1_at)
            m = trace_module.verify(self.p, "t1")
            self.assertEqual(m["children"][0]["session"], CHILD)
            content = (self.p / "trajectory/t1/events.jsonl").read_text()
            self.assertNotIn("t0 child", content)
            self.assertIn("t1 child", content)
            self.assertIn("child revised", content)

    def _call_project(self, *args):
        stream = io.StringIO()
        with patch("sys.argv", ["project.py", *args]), \
                contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            project.main()
        return stream.getvalue()

    def test_init_creates_evidence_registry_and_shared_facts(self):
        ev_reg = self.p / "enterprise/evidence-registry.json"
        sf_path = self.p / "enterprise/shared-facts.json"
        q_path = self.p / "enterprise/questions.md"
        prod_csv = self.p / "enterprise/products.csv"
        self.assertTrue(ev_reg.is_file())
        self.assertTrue(sf_path.is_file())
        self.assertTrue(q_path.is_file())
        self.assertIn("family,role,depth", prod_csv.read_text(encoding="utf-8").splitlines()[0])
        # Initial template questions.md produces no OPEN_QUESTIONS noise in status
        self.assertNotIn("OPEN_QUESTIONS", self._call_project("status", "company"))
        self.assertEqual(
            project.read(ev_reg),
            {"schema": "lca-evidence-registry/1", "sources": []},
        )
        self.assertEqual(
            project.read(sf_path),
            {"schema": "lca-shared-facts/1", "facts": []},
        )

    def test_shared_fact_set_propagation_ack_list_and_status(self):
        # 1. Create initial shared fact -> no needs_recheck yet
        out1 = json.loads(
            self._call_project(
                "shared-fact", "set", "company", "grid_ef",
                "--value", "0.5703", "--unit", "kg CO2e/kWh",
                "--products", "P1,P2", "--source", "esg-2025-p42",
                "--note", "initial factor",
            )
        )
        self.assertEqual(out1["id"], "grid_ef")
        self.assertEqual(out1["version"], 1)
        self.assertEqual(out1["products"], ["P1", "P2"])
        self.assertEqual(out1["needs_recheck"], {})
        self.assertEqual(len(out1["history"]), 1)
        self.assertEqual(out1["history"][0]["version"], 1)
        self.assertNotIn("NEEDS_RECHECK", self._call_project("status", "company"))

        # 2. Updating note only does NOT trigger needs_recheck or bump version
        out_note = json.loads(
            self._call_project(
                "shared-fact", "set", "company", "grid_ef",
                "--value", "0.5703", "--unit", "kg CO2e/kWh",
                "--products", "P1,P2", "--source", "esg-2025-p42",
                "--note", "clarified page ref",
            )
        )
        self.assertEqual(out_note["version"], 1)
        self.assertEqual(out_note["needs_recheck"], {})

        # 3. Updating value and products bumps version to 2 and flags union(old, new) = {P1, P2, P3}
        out2 = json.loads(
            self._call_project(
                "shared-fact", "set", "company", "grid_ef",
                "--value", "0.5200", "--unit", "kg CO2e/kWh",
                "--products", "P2,P3", "--source", "esg-2025-revised",
            )
        )
        self.assertEqual(out2["version"], 2)
        self.assertEqual(sorted(out2["needs_recheck"].keys()), ["P1", "P2", "P3"])
        for prod in ("P1", "P2", "P3"):
            self.assertEqual(out2["needs_recheck"][prod]["reason"], "shared_fact_updated")
            self.assertEqual(out2["needs_recheck"][prod]["version"], 2)
        self.assertEqual(len(out2["history"]), 3)
        self.assertEqual(out2["history"][-1]["version"], 2)

        # 4. status prints NEEDS_RECHECK alerts and list summarizes pending (with version)
        st = self._call_project("status", "company")
        for prod in ("P1", "P2", "P3"):
            self.assertIn(f"NEEDS_RECHECK grid_ef {prod} shared_fact_updated", st)
        listed = json.loads(self._call_project("shared-fact", "list", "company"))
        self.assertEqual(len(listed["pending_rechecks"]), 3)
        self.assertTrue(all(item["version"] == 2 for item in listed["pending_rechecks"]))

        # 5. Stale --version ack is rejected without clearing needs_recheck
        with self.assertRaises(SystemExit):
            self._call_project(
                "shared-fact", "ack", "company", "grid_ef",
                "--product", "P1", "--version", "1", "--note", "stale ack",
            )
        still_pending = json.loads(self._call_project("shared-fact", "list", "company"))["pending_rechecks"]
        self.assertEqual(len(still_pending), 3)

        # Matching --version ack clears P1 and persists version/note
        ack1 = json.loads(
            self._call_project(
                "shared-fact", "ack", "company", "grid_ef",
                "--product", "P1", "--version", "2", "--note", "核对后确属不同批次，合理保留原值",
            )
        )
        self.assertTrue(ack1["cleared"])
        self.assertEqual(ack1["version"], 2)
        self.assertEqual(ack1["note"], "核对后确属不同批次，合理保留原值")
        self.assertEqual(ack1["remaining_rechecks"], ["P2", "P3"])
        sf_doc = project.read(self.p / "enterprise/shared-facts.json")
        self.assertEqual(sf_doc["facts"][0]["history"][-1]["note"], "核对后确属不同批次，合理保留原值")
        self.assertEqual(sf_doc["facts"][0]["history"][-1]["version"], 2)
        st2 = self._call_project("status", "company")
        self.assertNotIn("NEEDS_RECHECK grid_ef P1", st2)
        self.assertIn("NEEDS_RECHECK grid_ef P2", st2)

        for prod in ("P2", "P3"):
            self._call_project("shared-fact", "ack", "company", "grid_ef", "--product", prod, "--version", "2")
        # Re-acking an already cleared associated product (P2) does not echo unpersisted --note
        ack_noop = json.loads(
            self._call_project(
                "shared-fact", "ack", "company", "grid_ef",
                "--product", "P2", "--note", "不应伪称已落盘",
            )
        )
        self.assertFalse(ack_noop["cleared"])
        self.assertNotIn("note", ack_noop)
        listed_done = json.loads(self._call_project("shared-fact", "list", "company"))
        self.assertEqual(listed_done["pending_rechecks"], [])
        self.assertNotIn("NEEDS_RECHECK", self._call_project("status", "company"))

        # 6. A change in applicability bumps the version and flags the symmetric difference.
        out_prods = json.loads(
            self._call_project(
                "shared-fact", "set", "company", "grid_ef",
                "--value", "0.5200", "--unit", "kg CO2e/kWh",
                "--products", "P3,P4", "--source", "esg-2025-revised",
            )
        )
        self.assertEqual(out_prods["version"], 3)
        # Old was [P2, P3], new is [P3, P4] -> symmetric difference is {P2, P4}
        self.assertEqual(sorted(out_prods["needs_recheck"].keys()), ["P2", "P4"])
        for prod in ("P2", "P4"):
            self.assertEqual(
                out_prods["needs_recheck"][prod]["reason"],
                "shared_fact_products_changed",
            )
        self.assertNotIn("P3", out_prods["needs_recheck"])
        st3 = self._call_project("status", "company")
        self.assertIn("NEEDS_RECHECK grid_ef P2 shared_fact_products_changed", st3)
        self.assertIn("NEEDS_RECHECK grid_ef P4 shared_fact_products_changed", st3)
        self.assertNotIn("NEEDS_RECHECK grid_ef P3", st3)
        for prod in ("P2", "P4"):
            ack = json.loads(
                self._call_project("shared-fact", "ack", "company", "grid_ef", "--product", prod, "--version", "3")
            )
            self.assertTrue(ack["cleared"])
        self.assertEqual(
            json.loads(self._call_project("shared-fact", "list", "company"))["pending_rechecks"],
            [],
        )

    def test_scope_revision_preserves_unrelated_pending_checks(self):
        def revise(value, products, note=""):
            return project.shared_fact_set(self.p, "fuel", value=value, products=products,
                                           source="report", unit="kg", note=note)

        revise("1", "A,B")
        revise("2", "A,B")
        self.assertEqual(revise("2", "B,A", "note")["version"], 2)
        updated = revise("2", "B,C")
        self.assertEqual(updated["version"], 3)
        before = project.shared_fact_list(self.p)
        items = {item["product"]: item for item in before["pending_rechecks"]}
        self.assertEqual(set(items), {"A", "B", "C"})
        self.assertEqual(items["B"]["trigger_version"], 2)
        self.assertTrue(all(x["version"] == 3 for x in items.values()))
        for version in (None, 2):
            with self.assertRaisesRegex(ValueError, "version"):
                project.shared_fact_ack(self.p, "fuel", "A", version=version)
        self.assertEqual(project.shared_fact_list(self.p), before)
        ack = project.shared_fact_ack(self.p, "fuel", "A", version=3)
        self.assertEqual(ack["remaining_rechecks"], ["B", "C"])

    def test_all_tasks_extras_history_and_auto_children_codex(self):
        # Create main, assets, line_a, line_b, shared_util, plus unregistered extra script & project-level script
        p = self.p
        for tid in ("main", "assets", "line_a", "line_b", "shared_util"):
            project.add(p, tid, f"Task {tid}")
        (p / "runs/main/main.py").write_text("print('main v1')\n", encoding="utf-8")
        (p / "runs/line_a/product.py").write_text("print('a v1')\n", encoding="utf-8")
        (p / "runs/line_b/b.py").write_text("print('b v1')\n", encoding="utf-8")
        (p / "runs/shared_util/energy.py").write_text("print('energy v1')\n", encoding="utf-8")
        (p / "runs/unregistered_dir").mkdir()
        (p / "runs/unregistered_dir/helper.py").write_text("print('unreg')\n", encoding="utf-8")
        (p / "scripts").mkdir()
        (p / "scripts/proj_helper.py").write_text("print('proj')\n", encoding="utf-8")
        (p / "cache_tmp.sqlite").write_text("skip", encoding="utf-8")
        (p / "secrets.key").write_text("skip", encoding="utf-8")
        (p / "self_eval").mkdir(exist_ok=True)
        (p / "self_eval/skip.txt").write_text("skip", encoding="utf-8")

        # Synthetic Codex parent + 1 active child (no handoff.json!) + 1 empty/unresolved child
        EMPTY_CHILD = "12345678-1234-1234-1234-123456789000"
        dump(self.logs / f"rollout-2026-{PARENT}.jsonl", [
            {"type": "session_meta", "payload": {"id": PARENT, "parent_thread_id": None}},
            {"type": "response_item", "timestamp": "2099-01-01T00:00:00Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Build enterprise LCA"}]}},
        ])
        dump(self.logs / f"rollout-2026-{CHILD}.jsonl", [
            {"type": "session_meta", "payload": {"id": CHILD, "parent_thread_id": PARENT}},
            {"type": "response_item", "timestamp": "2099-01-01T00:01:00Z", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "Child worked on line_a"}]}},
        ])
        dump(self.logs / f"rollout-2026-{EMPTY_CHILD}.jsonl", [
            {"type": "session_meta", "payload": {"id": EMPTY_CHILD, "parent_thread_id": PARENT}},
        ])
        dump(self.logs / "rollout-2026-corrupt.jsonl", [{"bad": "line"}])
        (self.logs / "rollout-2026-broken.jsonl").write_text("{not json\n", encoding="utf-8")

        # s0: --all-tasks --auto-children (no manual listing of line_a/line_b/shared_util or CHILD!)
        self.call("capture", "s0", "--host", "codex", "--thread", PARENT, "--all-tasks", "--auto-children")
        m0 = json.loads(self.call("show", "s0"))
        self.assertTrue({"main", "assets", "line_a", "line_b", "shared_util"}.issubset(set(m0["tasks"])))
        for rel in (
            "runs/main/main.py", "runs/line_a/product.py", "runs/line_b/b.py",
            "runs/shared_util/energy.py", "runs/unregistered_dir/helper.py", "scripts/proj_helper.py",
        ):
            self.assertIn(rel, m0["files"], rel)
        for skipped in ("cache_tmp.sqlite", "secrets.key", "self_eval/skip.txt"):
            self.assertNotIn(skipped, m0["files"], skipped)
        self.assertEqual([c["session"] for c in m0["children"]], [CHILD])
        self.assertEqual(m0["children"][0]["task"], "auto")
        self.assertEqual([u["session"] for u in m0["unresolved_children"]], [EMPTY_CHILD])

        # s1: modify line_a/product.py, add dynamic task line_c, delete shared_util/energy.py
        (p / "runs/line_a/product.py").write_text("print('a v2')\n", encoding="utf-8")
        project.add(p, "line_c", "Dynamic product C")
        (p / "runs/line_c/c.py").write_text("print('c v1')\n", encoding="utf-8")
        (p / "runs/shared_util/energy.py").unlink()
        self.call("capture", "s1", "--host", "codex", "--thread", PARENT, "--all-tasks", "--auto-children", "--related-to", "s0")

        m1 = json.loads(self.call("show", "s1"))
        def _blob(manifest, rel):
            return (p / "trajectory/_files" / manifest["files"][rel]).read_text(encoding="utf-8")
        self.assertEqual(_blob(m0, "runs/line_a/product.py"), "print('a v1')\n")
        self.assertEqual(_blob(m1, "runs/line_a/product.py"), "print('a v2')\n")
        self.assertEqual(_blob(m0, "runs/shared_util/energy.py"), "print('energy v1')\n")
        self.assertEqual(_blob(m1, "runs/line_c/c.py"), "print('c v1')\n")
        self.assertIn("line_c", m1["tasks"])
        changed_paths = {c["path"] for c in m1["changes"]}
        self.assertTrue({"runs/line_a/product.py", "runs/line_c/c.py", "runs/shared_util/energy.py"}.issubset(changed_paths), changed_paths)
        self.call("verify")

    def test_auto_children_agy_without_handoff(self):
        agy_home = self.root / "agy_home"
        p_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        c_ok = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        c_miss = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        def _agy_log(cid, rows):
            f = agy_home / "brain" / cid / ".system_generated/logs/transcript.jsonl"
            f.parent.mkdir(parents=True, exist_ok=True)
            dump(f, rows)
        _agy_log(p_id, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2099-01-01T00:00:00Z", "step_index": 0, "content": "<USER_REQUEST>Start</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "created_at": "2099-01-01T00:00:05Z", "step_index": 1, "tool_calls": [{"name": "invoke_subagent"}, {"name": "invoke_subagent"}]},
            {"type": "GENERIC", "created_at": "2099-01-01T00:00:06Z", "step_index": 2, "content": f"created {c_ok}"},
            {"type": "GENERIC", "created_at": "2099-01-01T00:00:06Z", "step_index": 3, "content": f"created {c_miss}"},
        ])
        _agy_log(c_ok, [
            {"type": "PLANNER_RESPONSE", "created_at": "2099-01-01T00:00:10Z", "step_index": 0, "content": "Child analysis done"},
        ])
        with patch.dict(os.environ, AGY_HOME=str(agy_home), ANTIGRAVITY_APP_DATA_DIR="", ANTIGRAVITY_CONVERSATION_ID=""):
            self.call("capture", "ag0", "--host", "agy", "--thread", p_id, "--all-tasks", "--auto-children")
        m = json.loads(self.call("show", "ag0"))
        self.assertEqual([c["session"] for c in m["children"]], [c_ok])
        self.assertEqual([u["session"] for u in m["unresolved_children"]], [c_miss])

    def test_questions_status_and_codex_link_warning(self):
        # Add live open questions, resolved item, Chinese resolved heading, and a subsequent open section
        (self.p / "enterprise/questions.md").write_text(
            "# 当前关键问题（活白板）\n\n"
            "> 自由读写\n\n"
            "---\n\n"
            "- [P1/电力] 厂级绿电比例是否影响排序？\n"
            "- [x] [P2] 已核实旧批次\n\n"
            "## 已解决问题\n"
            "- [P3] 不应再回显\n\n"
            "### 子小节\n"
            "- [P3b] 仍属已解决段\n\n"
            "## 待核实\n"
            "- [P4] 仍需核查\n",
            encoding="utf-8",
        )
        st_q = self._call_project("status", "company")
        self.assertIn("OPEN_QUESTIONS (enterprise/questions.md):", st_q)
        self.assertIn("- [P1/电力] 厂级绿电比例是否影响排序？", st_q)
        self.assertIn("- [P4] 仍需核查", st_q)
        self.assertNotIn("已核实旧批次", st_q)
        self.assertNotIn("不应再回显", st_q)
        self.assertNotIn("仍属已解决段", st_q)
        self.assertNotIn("---", st_q)

        # --link warns explicitly on stderr even when host is codex (0 events / handoff-only)
        err_codex = io.StringIO()
        with patch("sys.argv", ["trace.py", "capture", self.p.name, "cx_link", "--host", "codex", "--link", PARENT, "--task", "a"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_codex):
            trace_module.main()
        self.assertIn("handoff-only", err_codex.getvalue())
        self.assertIn("0 events", err_codex.getvalue())

    def test_agy_env_precedence_agent_message_in_and_link_warning(self):
        agy_app = self.root / "agy_app"
        wrong_home = self.root / "wrong_agy_home"
        coord = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        worker = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        f = agy_app / "brain" / worker / ".system_generated/logs/transcript.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        dump(f, [
            {
                "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": "2099-01-01T00:00:00Z", "step_index": 0,
                "content": f"The following is a <SYSTEM_MESSAGE>\n\n<SYSTEM_MESSAGE>\n[Message] timestamp=2099-01-01T00:00:00Z sender={coord} priority=MESSAGE_PRIORITY_HIGH content=Start task batch 1 (do not break on </SYSTEM_MESSAGE> text)\n</SYSTEM_MESSAGE>",
            },
            {
                "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": "2099-01-01T00:00:05Z", "step_index": 1,
                "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp=2099-01-01T00:00:05Z sender={worker}/task-99 priority=MESSAGE_PRIORITY_HIGH content=TASK_NOISE_MARKER\n</SYSTEM_MESSAGE>",
            },
            {
                "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": "2099-01-01T00:00:06Z", "step_index": 2,
                "content": "<SYSTEM_MESSAGE>\nPlan mode is off. INTERNAL_HARNESS_MARKER\n</SYSTEM_MESSAGE>",
            },
            {"type": "PLANNER_RESPONSE", "created_at": "2099-01-01T00:00:10Z", "step_index": 3, "content": "Batch 1 complete"},
        ])
        with patch.dict(
            os.environ,
            ANTIGRAVITY_APP_DATA_DIR=str(agy_app),
            ANTIGRAVITY_CONVERSATION_ID=worker,
            AGY_HOME=str(wrong_home),
            AGY_CONVERSATION_ID=coord,
        ):
            self.call("capture", "ag_env", "--host", "agy", "--all-tasks")
            m = json.loads(self.call("show", "ag_env"))
            self.assertEqual(m["session"], worker)
            self.assertEqual(m["coverage"], "visible-events")
            evs = [json.loads(line) for line in (self.p / "trajectory/ag_env/events.jsonl").read_text().splitlines()]
            self.assertEqual([e["event"] for e in evs], ["agent_message_in", "assistant"])
            self.assertEqual(evs[0]["sender"], coord)
            self.assertEqual(evs[0]["text"], "Start task batch 1 (do not break on </SYSTEM_MESSAGE> text)")
            joined = json.dumps(evs, ensure_ascii=False)
            self.assertNotIn("TASK_NOISE_MARKER", joined)
            self.assertNotIn("INTERNAL_HARNESS_MARKER", joined)
            self.assertNotIn("<SYSTEM_MESSAGE>", joined)

            # --link warns to stderr when native AGY transcript exists on disk
            err = io.StringIO()
            with patch("sys.argv", ["trace.py", "capture", self.p.name, "ag_link", "--host", "agy", "--link", worker, "--task", "a"]), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                trace_module.main()
            self.assertIn("use --thread instead of --link", err.getvalue())
            self.assertIn("handoff-only", err.getvalue())
            self.assertIn("0 events", err.getvalue())

    def test_shared_fact_legacy_version_and_concurrent_flock(self):
        import concurrent.futures

        # Legacy shared-facts.json lacking version defaults to 1
        sf_path = self.p / "enterprise/shared-facts.json"
        sf_path.write_text(
            json.dumps({
                "schema": "lca-shared-facts/1",
                "facts": [{
                    "id": "legacy_ef",
                    "value": "0.80",
                    "unit": "kg CO2e/kWh",
                    "products": ["P1", "P2"],
                    "source": "old-doc",
                    "note": "",
                    "needs_recheck": {"P1": {"at": "2026-12-01T00:00:00Z", "reason": "shared_fact_updated"}},
                    "history": [],
                }],
            }),
            encoding="utf-8",
        )
        listed = project.shared_fact_list(self.p)
        self.assertEqual(listed["pending_rechecks"][0]["version"], 1)
        updated = project.shared_fact_set(
            self.p, "legacy_ef", value="0.75", unit="kg CO2e/kWh", products=["P1", "P2"], source="new-doc"
        )
        self.assertEqual(updated["version"], 2)
        with self.assertRaisesRegex(ValueError, "version mismatch"):
            project.shared_fact_ack(self.p, "legacy_ef", "P1", version=1)
        acked = project.shared_fact_ack(self.p, "legacy_ef", "P1", version=2)
        self.assertTrue(acked["cleared"])

        # Concurrent multi-threaded writes protected by flock must lose zero facts
        def _writer(idx):
            for j in range(2):
                fid = f"fact_{idx}_{j}"
                project.shared_fact_set(
                    self.p, fid, value=f"{idx}.{j}", unit="kg", products=["P1"], source="concurrent-test"
                )

        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            futs = [pool.submit(_writer, i) for i in range(12)]
            for f in futs:
                f.result()

        final_doc = project.read(sf_path)
        ids = {f["id"] for f in final_doc["facts"]}
        expected = {f"fact_{i}_{j}" for i in range(12) for j in range(2)}
        self.assertTrue(expected.issubset(ids), f"Missing facts: {expected - ids}")
        lock_file = self.p / "enterprise/.shared-facts.lock"
        self.assertTrue(lock_file.is_file() and not lock_file.is_symlink())

    def test_agy_concatenated_system_message_blocks(self):
        agy_home = self.root / "agy_concat"
        coord = "11111111-1111-4111-8111-111111111111"
        peer = "22222222-2222-4222-8222-222222222222"
        worker = "33333333-3333-4333-8333-333333333333"
        combined = (
            f"<SYSTEM_MESSAGE>\n[Message] timestamp={AT} sender={coord} "
            f"priority=MESSAGE_PRIORITY_HIGH content=First block (literal </SYSTEM_MESSAGE> inside)\n</SYSTEM_MESSAGE>\n"
            f"<SYSTEM_MESSAGE>\n[Message] timestamp={AT} sender={worker}/task-7 "
            f"priority=MESSAGE_PRIORITY_HIGH content=TASK_NOISE_DO_NOT_KEEP\n</SYSTEM_MESSAGE>\n"
            f"<SYSTEM_MESSAGE>\n[Message] timestamp={AT} sender={peer} "
            f"priority=MESSAGE_PRIORITY_HIGH content=Second peer message\n</SYSTEM_MESSAGE>"
        )
        self._agy_transcript(worker, [
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": AT,
             "step_index": 0, "content": combined},
        ], agy_home=agy_home)
        _, evs = native_events.agy(worker, AT, home=agy_home)
        self.assertEqual(len(evs), 2)
        self.assertEqual([e["sender"] for e in evs], [coord, peer])
        self.assertEqual(evs[0]["text"], "First block (literal </SYSTEM_MESSAGE> inside)")
        self.assertEqual(evs[1]["text"], "Second peer message")
        self.assertNotIn("TASK_NOISE_DO_NOT_KEEP", json.dumps(evs))

        # Trailing text after </SYSTEM_MESSAGE> still parses, and unclosed tag with long whitespace avoids ReDoS
        import time
        self._agy_transcript(worker, [
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": AT,
             "step_index": 0, "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp={AT} sender={coord} priority=MESSAGE_PRIORITY_HIGH content=Footer safe\n</SYSTEM_MESSAGE>\ntrailing footer"},
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "created_at": AT,
             "step_index": 1, "content": "<SYSTEM_MESSAGE>" + (" " * 5000) + "x"},
        ], agy_home=agy_home)
        t0 = time.monotonic()
        _, evs_re = native_events.agy(worker, AT, home=agy_home)
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual([e["text"] for e in evs_re], ["Footer safe"])

