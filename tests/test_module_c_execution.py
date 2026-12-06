"""Module C: all engines and transports are mocked; artifacts live in temp roots."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import jsonschema

from execution_lease import atomic_json
from workbench_safety import circuit_breaker as cb, meta_gate as mg
from workbench_safety.snapshot_gate import create_signed_snapshot, verify_review_snapshot_binding
from agent_execution import AttemptSpec, run_attempt
from agent_execution import adapters, calibration, pipeline, pools, prepare, summarize
from agent_execution.__main__ import main
from agent_execution._common import SCHEMA_ROOT, read_json, sha256
from agent_execution.pdf_fetcher import FetchError, fetch_pdf

ROOT = Path(__file__).resolve().parents[1]
UID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def dataset(kind="process"):
    info = {"dataSetInformation": {"common:UUID": UID,
                "name": {"baseName": [{"@xml:lang": "en", "#text": "Steam"}, {"@xml:lang": "zh", "#text": "蒸汽"}]},
                "common:generalComment": [{"@xml:lang": "en", "#text": "Evidence"}, {"@xml:lang": "zh", "#text": "证据"}],
                "classificationInformation": {"common:classification": {"common:class": {"@level": "0", "#text": "Energy"}}}},
            "geography": {"locationOfOperationSupplyOrProduction": {"@location": "CN"}},
            "time": {"common:referenceYear": "2025"},
            "quantitativeReference": {"referenceToReferenceFlow": "0"}}
    body = {f"{kind}Information": info,
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}
    if kind == "process":
        body["exchanges"] = {"exchange": [{"@dataSetInternalID": "0", "exchangeDirection": "Output", "meanAmount": "1",
                                "resultingAmount": "1", "unit": "kg", "referenceToFlowDataSet": {"@refObjectId": UID},
                                "allocations": {"allocation": {"@allocatedFraction": "1"}}}]}
    if kind == "flow":
        body["flowProperties"] = {"flowProperty": {"meanValue": "1", "referenceToFlowPropertyDataSet": {"@refObjectId": UID}}}
    return {f"{kind}DataSet": body}


def pointer(document, path):
    for token in path.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        document = document[int(key)] if isinstance(document, list) else document[key]
    return document


class TempRoot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="module-c-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def spec(self, **kwargs):
        return replace(AttemptSpec("CARD-1", "author", "codex", "codex-sub", "Test prompt",
                                   [{"file": "input.json", "sha256": "a" * 64}], {"type": "object"}, 5), **kwargs)

    def run_dir(self, task="CARD-1"):
        run = self.root / "workspace/runs" / task
        run.mkdir(parents=True, exist_ok=True)
        return run

    def completed(self, cmd, **kwargs):
        if "-o" in cmd:
            atomic_json(Path(cmd[cmd.index("-o") + 1]), {"answer": 42})
        events = [{"type": "thread.started", "thread_id": "thread-1"},
                  {"type": "turn.completed", "usage": {"input_tokens": 20, "cached_input_tokens": 5, "output_tokens": 3}},
                  {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 4}}]
        return subprocess.CompletedProcess(cmd, 0, "\n".join(json.dumps(e) for e in events), "diagnostic")


class AttemptTests(TempRoot):
    def test_isolation_atomic_parent_receipt_hashes_usage_and_tamper(self):
        observed = []
        def engine(cmd, **kwargs):
            observed.append(kwargs)
            answer = Path(cmd[cmd.index("-o") + 1])
            atomic_json(answer.parent / "status.json", {"ok": True, "untrusted": True})
            return self.completed(cmd, **kwargs)
        ticks = iter([10.0, 11.25])
        with patch("agent_execution.runner.atomic_json", wraps=atomic_json) as atomic:
            one = run_attempt(self.root, self.spec(), runner=engine, monotonic=lambda: next(ticks))
            self.assertEqual(atomic.call_args.args[0], one.attempt_dir / "status.json")
        two = run_attempt(self.root, self.spec(task_id="CARD-2"), runner=self.completed)
        three = run_attempt(self.root, self.spec(), runner=self.completed)
        self.assertTrue(one.ok)
        self.assertEqual(one.attempt_dir.name, "001")
        self.assertEqual(three.attempt_dir.name, "002")
        self.assertNotEqual(one.attempt_dir, two.attempt_dir)
        self.assertEqual(one.usage, {"input_tokens": 30, "cached_input_tokens": 5, "output_tokens": 7})
        self.assertEqual(one.elapsed_s, 1.25)
        self.assertEqual(one.session_id, "thread-1")
        status = read_json(one.attempt_dir / "status.json")
        self.assertNotIn("untrusted", status)
        self.assertEqual(status["prompt_sha256"], sha256((one.attempt_dir / "prompt.txt").read_bytes()))
        self.assertTrue(summarize.verify_attempt_status(one.attempt_dir)[0])
        for filename, content in (("prompt.txt", "tampered"), ("answer.json", "{}"), ("input-manifest.json", "[]"),
                                  ("output-schema.json", '{"type":"null"}'), ("events.jsonl", "")):
            path = one.attempt_dir / filename
            original = path.read_bytes()
            path.write_text(content)
            self.assertFalse(summarize.verify_attempt_status(one.attempt_dir)[0], filename)
            path.write_bytes(original)
        self.assertTrue(summarize.verify_attempt_status(one.attempt_dir)[0])
        self.assertEqual(observed[0]["cwd"], self.run_dir() / "work")

    def test_parallel_attempt_allocation_has_no_collisions(self):
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(lambda _: run_attempt(self.root, self.spec(), runner=self.completed), range(12)))
        self.assertEqual({r.attempt_dir.name for r in results}, {f"{i:03d}" for i in range(1, 13)})

    def test_timeout_exit_missing_and_invalid_json_are_receipts(self):
        for mode in ("timeout", "nonzero", "missing", "invalid", "bad_schema", "launch"):
            with self.subTest(mode=mode):
                def engine(cmd, **kwargs):
                    if mode == "timeout":
                        raise subprocess.TimeoutExpired(cmd, 5, output=b'{"type":"turn.completed","usage":{"input_tokens":1}}\n', stderr=b"timeout")
                    if mode == "launch":
                        raise FileNotFoundError("mock binary missing")
                    path = Path(cmd[cmd.index("-o") + 1])
                    if mode == "invalid":
                        path.write_text("broken")
                    if mode == "bad_schema":
                        atomic_json(path, [])
                    return subprocess.CompletedProcess(cmd, 7 if mode == "nonzero" else 0, "", "")
                result = run_attempt(self.root, self.spec(), runner=engine)
                self.assertFalse(result.ok)
                self.assertFalse(summarize.verify_attempt_status(result.attempt_dir)[0])
                self.assertTrue((result.attempt_dir / "status.json").is_file())
                if mode == "timeout":
                    self.assertEqual(result.returncode, 124)
                    self.assertEqual(result.usage["input_tokens"], 1)

    def test_json_stdout_and_engine_wrappers_are_normalized(self):
        for engine, stdout in (("gemini", '{"response":"{\\"ok\\":true}","stats":{}}'),
                               ("dsh", '{"ok":true}'),
                               ("codex", '{"type":"item.completed","item":{"type":"agent_message","text":"{\\"ok\\":true}"}}\n')):
            result = run_attempt(self.root, self.spec(engine=engine), runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout, ""))
            self.assertTrue(result.ok, result.errors)
            self.assertEqual(result.answer, {"ok": True})

    def test_path_traversal_symlinks_and_bad_timeouts_rejected(self):
        for task in ("../escape", "..", "/tmp/escape"):
            with self.assertRaises(ValueError):
                run_attempt(self.root, self.spec(task_id=task), runner=self.completed)
        for timeout in (0, -1, True, float("nan")):
            with self.assertRaises(ValueError):
                run_attempt(self.root, self.spec(timeout_s=timeout), runner=self.completed)
        run = self.run_dir()
        target = self.root / "other"
        target.mkdir()
        (run / "attempts").symlink_to(target)
        with self.assertRaises(ValueError):
            run_attempt(self.root, self.spec(), runner=self.completed)

    def test_child_cannot_relax_schema_or_redirect_parent_capture(self):
        sentinel = self.root / "sentinel.txt"
        sentinel.write_text("untouched")
        def engine(cmd, **kwargs):
            attempt = Path(cmd[cmd.index("-o") + 1]).parent
            atomic_json(attempt / "output-schema.json", {"type": "array"})
            (attempt / "events.jsonl").symlink_to(sentinel)
            atomic_json(attempt / "answer.json", [])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        result = run_attempt(self.root, self.spec(), runner=engine)
        self.assertFalse(result.ok)
        self.assertEqual(sentinel.read_text(), "untouched")
        self.assertFalse(summarize.verify_attempt_status(result.attempt_dir)[0])


class AdapterTests(TempRoot):
    def build(self, **kwargs):
        directory = self.run_dir() / "attempts/001"
        directory.mkdir(parents=True, exist_ok=True)
        return adapters.build_engine_command(self.root, self.spec(**kwargs), directory, directory / "answer.json")

    def test_exact_codex_flags_and_environment_allowlist(self):
        dirty = {"TIANGONG_LCA_API_KEY": "project", "TIANGONG_OTHER": "secret", "AWS_SECRET_ACCESS_KEY": "aws",
                 "OPENAI_API_KEY": "foreign", "HTTP_PROXY": "http://proxy", "CODEX_HOME": "/tmp/foreign",
                 "PATH": "/usr/bin:/bin", "HOME": "/tmp/test-home", "USER": "test"}
        with patch.dict(os.environ, dirty, clear=True):
            cmd, cwd, env = self.build(model="test-model", reasoning_effort="high", web_search="cached", resume_from="thread-123")
        self.assertEqual(cmd[:3], ["codex", "exec", "--ignore-user-config"])
        self.assertIn('approval_policy="never"', cmd)
        self.assertIn('model_reasoning_effort="high"', cmd)
        self.assertIn('web_search="cached"', cmd)
        self.assertEqual(cmd[cmd.index("-m") + 1], "test-model")
        disabled = [cmd[i + 1] for i, item in enumerate(cmd) if item == "--disable"]
        self.assertEqual(disabled, list(adapters.DISABLED_FEATURES))
        self.assertEqual(len(disabled), 7)
        self.assertTrue(all("," not in item for item in disabled))
        self.assertEqual(cmd[cmd.index("-s") + 1], "workspace-write")
        self.assertEqual(cwd, self.run_dir() / "work")
        self.assertEqual(cmd[-3:], ["resume", "thread-123", "Test prompt"])
        self.assertLess(cmd.index("--output-schema"), cmd.index("resume"))
        self.assertIn("--json", cmd)
        self.assertNotIn("--ephemeral", cmd)
        self.assertEqual(set(env), {"PATH", "HOME", "USER", "CODEX_HOME"})
        self.assertEqual(env["CODEX_HOME"], str(self.root / ".harness-local/codex-homes/codex-sub"))

    def test_readonly_roles_snapshot_and_explicit_home(self):
        snapshot = self.run_dir() / "snapshots/frozen"
        snapshot.mkdir(parents=True)
        for role in ("reviewer", "auditor", "arbiter_planner", "flow_reviewer", "screen"):
            cmd, cwd, env = self.build(role=role, snapshot_dir=snapshot, codex_home=self.root / "auth/codex")
            self.assertEqual(cmd[cmd.index("-s") + 1], "read-only")
            self.assertIn("--ephemeral", cmd)
            self.assertEqual(cwd, snapshot)
            self.assertEqual(env["CODEX_HOME"], str(self.root / "auth/codex"))
        cmd, cwd, _ = self.build(role="screen")
        self.assertEqual(cwd, self.run_dir() / "input")
        with self.assertRaises(ValueError):
            self.build(work_dir=self.root)
        with self.assertRaises(ValueError):
            self.build(extra_config={"env": {"TIANGONG_LCA_API_KEY": "x"}})
        schema_path = self.root / "schema.json"
        atomic_json(schema_path, {"type": "object", "required": ["ok"]})
        cmd, _, _ = self.build(output_schema=schema_path)
        self.assertEqual(read_json(Path(cmd[cmd.index("--output-schema") + 1]))["required"], ["ok"])

    def test_gemini_and_dsh_structured_headless(self):
        cmd, cwd, env = self.build(engine="gemini", role="reviewer", extra_config={"runner_cli": ["mock-gemini"]})
        self.assertEqual(cmd[0], "mock-gemini")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertIn("Return only JSON", cmd[cmd.index("-p") + 1])
        self.assertIn("--policy", cmd)
        self.assertEqual(cmd[cmd.index("--approval-mode") + 1], "default")
        cmd, _, _ = self.build(engine="dsh", role="reviewer")
        self.assertEqual(cmd, ["dsh", "--profile", "headless", "--permission-mode", "read-only", "--approval-policy", "never", "-"])
        cmd, _, _ = self.build(engine="dsh")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "workspace-write")
        captured = []
        def engine(cmd, **kwargs):
            captured.append(kwargs["input"])
            return subprocess.CompletedProcess(cmd, 0, "{}", "")
        self.assertTrue(run_attempt(self.root, self.spec(engine="dsh"), runner=engine).ok)
        self.assertIn("Test prompt", captured[0])
        self.assertIn("Return only JSON", captured[0])


class PrepareSummaryTests(TempRoot):
    def test_projection_and_every_pointer_roundtrip(self):
        for kind in ("process", "flow", "source"):
            canonical = dataset(kind)
            projected, mapping = prepare.project_tidas_dataset(canonical)
            self.assertEqual(projected["uuid"], UID)
            self.assertEqual(projected["version"], "01.01.000")
            self.assertEqual(projected["text_lengths"]["/generalComment/1/#text"], 2)
            for short, source in mapping.items():
                actual = pointer(canonical, source)
                compact = pointer(projected, short)
                if short == "/dataset_type":
                    self.assertIsInstance(actual, dict)
                elif short.startswith("/text_lengths/"):
                    self.assertEqual(compact, len(actual))
                else:
                    self.assertEqual(compact, actual, short)
            if kind == "process":
                self.assertIn("/exchanges/0/referenceToFlowDataSet/@refObjectId", mapping)
                self.assertEqual(projected["exchanges"][0]["allocations"]["allocation"]["@allocatedFraction"], "1")
        canonical = dataset()
        canonical["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["a/b~c"] = "escaped"
        _, mapping = prepare.project_tidas_dataset(canonical)
        self.assertIn("/name/a~1b~0c", mapping)
        self.assertEqual(pointer(canonical, mapping["/name/a~1b~0c"]), "escaped")

    def test_singleton_exchanges_and_bundle_files(self):
        canonical = dataset()
        canonical["processDataSet"]["exchanges"]["exchange"] = canonical["processDataSet"]["exchanges"]["exchange"][0]
        projected, mapping = prepare.project_tidas_dataset(canonical)
        self.assertEqual(mapping["/exchanges/0/meanAmount"], "/processDataSet/exchanges/exchange/meanAmount")
        run = self.run_dir()
        candidate = run / "process.json"
        atomic_json(candidate, canonical)
        bundle = prepare.prepare_review_bundle(run, [candidate])
        self.assertEqual(bundle["candidates"][0]["sha256"], sha256(candidate.read_bytes()))
        self.assertTrue((run / "input/field-map.json").is_file())
        with self.assertRaises(ValueError):
            prepare.project_tidas_dataset({"data": {}})

    def test_summary_schema_not_run_visibility_results_and_attempts(self):
        result = run_attempt(self.root, self.spec(), runner=self.completed)
        run = self.run_dir()
        summary, markdown = summarize.build_summary_and_results(run, demand_id="CARD-1", status="reviewing", checks={"offline_gate": "pass"},
                                                               metadata={"deliverables": ["candidate.json"], "errors": ["example error"]})
        jsonschema.validate(summary, read_json(SCHEMA_ROOT / "summary.schema.json"))
        self.assertEqual(summary["checks"]["heterogeneous_review"], "not_run")
        self.assertEqual(summary["checks"]["persistence"], "not_run")
        self.assertIn("not_run", markdown)
        self.assertIn("input_tokens", markdown)
        self.assertIn("example error", markdown)
        self.assertEqual((run / "results.md").read_text(), markdown)
        self.assertEqual(summary["attempts"], 1)
        (result.attempt_dir / "answer.json").write_text("{}")
        summary, _ = summarize.build_summary_and_results(run, demand_id="CARD-1", status="reviewing", checks={})
        self.assertEqual(summary["checks"]["attempt_integrity"], "fail")

    def test_invalid_checks_and_snapshot_never_green(self):
        run = self.run_dir()
        for value in (True, None, "PASS", "skip", ""):
            with self.assertRaises(ValueError):
                summarize.build_summary_and_results(run, demand_id="CARD-1", status="reviewing", checks={"gate": value})
        for status in ("persisted", "draft_for_review"):
            with self.assertRaises((ValueError, jsonschema.ValidationError)):
                summarize.build_summary_and_results(run, demand_id="CARD-1", status=status,
                                                   checks=dict.fromkeys(summarize.REQUIRED_CHECKS, "pass"))
        with self.assertRaises(ValueError):
            summarize.build_summary_and_results(run, demand_id="CARD-1", status="draft_for_review", checks={"offline_gate": "pass"}, snapshot_sha256="a" * 64)

    def test_missing_schema_invalid_schema_and_remote_refs_fail_offline(self):
        result = run_attempt(self.root, self.spec(), runner=self.completed)
        (result.attempt_dir / "output-schema.json").unlink()
        self.assertFalse(summarize.verify_attempt_status(result.attempt_dir)[0])
        result = run_attempt(self.root, self.spec(output_schema={"$ref": "https://example.invalid/schema"}), runner=self.completed)
        self.assertFalse(result.ok)


class PoolTests(TempRoot):
    def test_roles_strict_heterogeneity_and_slot_bounds(self):
        author = pools.select_pool(self.root, role="author", prefer_pool="codex-sub")
        self.assertEqual(author["name"], "codex-sub")
        for role in ("reviewer", "auditor"):
            selected = pools.select_pool(self.root, role=role, author_family=" OPENAI ", prefer_pool="codex-grant")
            self.assertNotEqual(selected["family"], "openai")
            with self.assertRaises(ValueError):
                pools.select_pool(self.root, role=role)
            with self.assertRaises(pools.NoPoolAvailable):
                pools.select_pool(self.root, role=role, author_family="openai", exclude_pools=("gemini-ag", "dsh-pool"))
        pool = pools.select_pool(self.root, role="author", prefer_pool="dsh-pool")
        with pools.reserve_pool(self.root, pool):
            with self.assertRaises(pools.NoPoolAvailable):
                with pools.reserve_pool(self.root, pool):
                    pass
            selected = pools.select_pool(self.root, role="author", prefer_pool="dsh-pool")
            self.assertNotEqual(selected["name"], "dsh-pool")
        self.assertEqual(pools.select_pool(self.root, role="author", prefer_pool="dsh-pool")["name"], "dsh-pool")

    def test_429_cooldown_breaker_failover_and_expiry(self):
        pool = pools.select_pool(self.root, role="author", prefer_pool="codex-sub", now=100)
        result = run_attempt(self.root, self.spec(), runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "HTTP 429 quota exhausted"))
        outcome = pools.record_pool_outcome(self.root, pool, result, now=100)
        self.assertTrue(outcome["quota_exhausted"])
        self.assertNotEqual(pools.select_pool(self.root, role="author", prefer_pool="codex-sub", now=101)["name"], "codex-sub")
        self.assertEqual(pools.select_pool(self.root, role="author", prefer_pool="codex-sub", now=2000)["name"], "codex-sub")
        cb.trigger_emergency_stop(self.root, "fixture stop")
        with self.assertRaises(cb.EmergencyStopError):
            pools.select_pool(self.root, role="author")

    def test_usage_is_recomputed_from_events(self):
        one = run_attempt(self.root, self.spec(), runner=self.completed)
        two = run_attempt(self.root, self.spec(), runner=self.completed)
        one.usage = {"input_tokens": 99999}
        self.assertEqual(pools.summarize_usage([one, two])["input_tokens"], 60)


class PipelineTests(TempRoot):
    def setUp(self):
        super().setUp()
        self.run = self.run_dir()
        atomic_json(self.run / "demand.json", {"demand_id": "CARD-1", "title": "Steam"})
        self.specs = []
        self.verdicts = []
        self.arbiters = []
        self.corrupt_binding = False
        self.writer = Mock()
        def persist(demand_id, summary, **kwargs):
            self.assertTrue((self.run / "SUMMARY.json").is_file())
            self.assertTrue((self.run / "results.md").is_file())
            verified = verify_review_snapshot_binding(self.run, require_heterogeneous=True)
            self.assertEqual(read_json(self.run / "SUMMARY.json")["status"], "reviewing")
            self.assertTrue(kwargs["require_snapshot_verdict"])
            self.assertTrue(Path(verified["snapshot_dir"]).is_dir())
            return {"disposition": "draft_for_review"}
        self.writer.persist_buildable_card.side_effect = persist

    def executor(self, root, spec):
        self.specs.append(spec)
        def engine(cmd, **kwargs):
            if spec.role == "author":
                work = spec.work_dir
                for kind in ("source", "process"):
                    atomic_json(work / f"{kind}_{UID}.json", dataset(kind))
                answer = {"candidate_paths": [f"source_{UID}.json", f"process_{UID}.json"]}
            else:
                binding = json.loads(spec.prompt.split("Required exact binding:\n")[1])
                verdict = (self.arbiters.pop(0) if self.arbiters else "PASS") if spec.role == "arbiter_planner" else (self.verdicts.pop(0) if self.verdicts else "PASS")
                answer = {"schema": "tiangong-lca-workbench.review-verdict.v1", **binding, "verdict": verdict,
                          "material_issues": [], "non_blocking_notes": [], "summary": "Read-only evidence review"}
                if self.corrupt_binding:
                    answer["snapshot_sha256"] = "0" * 64
            if "-o" in cmd:
                atomic_json(Path(cmd[cmd.index("-o") + 1]), answer)
                stdout = '{"type":"thread.started","thread_id":"thread-fixture"}\n'
            else:
                stdout = json.dumps({"response": json.dumps(answer)}) if spec.engine == "gemini" else json.dumps(answer)
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        return run_attempt(root, spec, runner=engine)

    def execute(self, **kwargs):
        return pipeline.execute_card_pipeline(self.root, "CARD-1", executor=self.executor, persister=self.writer,
                                              gate=lambda path: {"ok": True, "issues": []}, prefer_author_pool="codex-sub", **kwargs)

    def test_green_fast_path_signs_reviews_and_persists_exact_snapshot(self):
        with patch("agent_execution.pipeline.create_signed_snapshot", wraps=create_signed_snapshot) as signed:
            result = self.execute()
        self.assertEqual(result["status"], "draft_for_review", (self.run / "results.md").read_text())
        signed.assert_called_once()
        self.writer.persist_buildable_card.assert_called_once()
        author, reviewer = self.specs
        config = pools.load_pools_config(self.root)["pools"]
        self.assertNotEqual(config[author.pool]["family"], config[reviewer.pool]["family"])
        self.assertEqual(reviewer.role, "reviewer")
        self.assertEqual(reviewer.snapshot_dir.name, result["snapshot_sha256"][:16])
        self.assertEqual(result["checks"]["persistence"], "pass")

    def test_review_first_and_batch_approval_reverify_before_write(self):
        result = self.execute(review_first=True)
        self.assertEqual(result["status"], "reviewing")
        self.assertEqual(result["checks"]["persistence"], "not_run")
        self.writer.persist_buildable_card.assert_not_called()
        # Mutable author files cannot replace what was signed and reviewed.
        (self.run / f"work/process_{UID}.json").write_text("unreviewed")
        results = pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer, gate=lambda path: {"ok": True})
        self.assertEqual(results[0]["status"], "draft_for_review")
        self.writer.persist_buildable_card.assert_called_once()
        with self.assertRaises(pipeline.PipelineError):
            pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer)

    def test_batch_rejects_tampered_snapshot_verdict_attempt_and_offline_gate(self):
        self.execute(review_first=True)
        context = read_json(self.run / "review-context.json")
        snapshot = self.run / "snapshots" / context["snapshot_sha256"][:16]
        targets = [snapshot / f"process_{UID}.json", self.run / "review-verdict.json",
                   self.run / context["approved_attempts"][0] / "prompt.txt"]
        for target in targets:
            original = target.read_bytes()
            target.write_text("{}")
            with self.assertRaises(Exception):
                pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer, gate=lambda path: {"ok": True})
            target.write_bytes(original)
        with self.assertRaises(pipeline.PipelineError):
            pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer, gate=lambda path: {"ok": False})
        self.writer.persist_buildable_card.assert_not_called()

    def test_revision_uses_resume_then_resnapshot_and_review(self):
        self.verdicts = ["REVISE", "PASS"]
        result = self.execute()
        self.assertEqual(result["status"], "draft_for_review")
        authors = [s for s in self.specs if s.role == "author"]
        self.assertEqual(len(authors), 2)
        self.assertEqual(authors[1].resume_from, "thread-fixture")
        self.assertIn("blocking findings", authors[1].prompt)
        self.assertEqual(len(list((self.run / "snapshots").iterdir())), 2)

    def test_implicit_partial_repair_keeps_unchanged_dependencies(self):
        work = self.run / "work"
        work.mkdir()
        source = work / f"source_{UID}.json"
        process = work / f"process_{UID}.json"
        atomic_json(source, dataset("source"))
        atomic_json(process, dataset())
        before = {str(path): sha256(path.read_bytes()) for path in (source, process)}
        body = dataset()
        body["processDataSet"]["exchanges"]["exchange"][0]["meanAmount"] = "2"
        atomic_json(process, body)
        self.assertEqual(set(pipeline._harvest(work, {}, before, [source, process])), {source, process})

    def test_source_evidence_is_frozen_and_approval_rejects_changed_demand(self):
        work = self.run / "work"
        sources = work / "sources"
        sources.mkdir(parents=True)
        (sources / "paper.pdf").write_bytes(b"%PDF-evidence")
        (work / "evidence-notes.md").write_text("Page 4: inventory denominator 1 kg")
        atomic_json(work / "evidence-anchors.json", {"page": 4})
        result = self.execute(review_first=True)
        self.assertEqual(result["status"], "reviewing")
        directory = self.run / "snapshots" / result["snapshot_sha256"][:16]
        self.assertEqual((directory / "paper.pdf").read_bytes(), b"%PDF-evidence")
        self.assertTrue((directory / "evidence-anchors.json").is_file())
        atomic_json(self.run / "demand.json", {"demand_id": "CARD-1", "title": "Changed scope"})
        with self.assertRaises(pipeline.PipelineError):
            pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer, gate=lambda path: {"ok": True})
        self.writer.persist_buildable_card.assert_not_called()

    def test_three_round_cap_and_consensus_adoption(self):
        self.verdicts = ["REVISE"] * 5
        result = self.execute(max_rounds=8)
        self.assertEqual(result["status"], "draft_for_review")
        self.assertEqual(sum(s.role == "author" for s in self.specs), 3)
        self.assertEqual(sum(s.role == "arbiter_planner" for s in self.specs), 2)
        self.assertTrue(read_json(self.run / "arbiter-consensus.json")["adopted"])

    def test_conflict_escalates_immediately_and_disagreement_defers(self):
        self.verdicts = ["ESCALATE_LEAD"]
        self.arbiters = ["PASS", "REVISE"]
        result = self.execute()
        self.assertEqual(result["status"], "deferred")
        self.assertEqual(sum(s.role == "author" for s in self.specs), 1)
        report = read_json(self.run / "parked-gap-report.json")
        jsonschema.validate(report, read_json(SCHEMA_ROOT / "parked-gap-report.schema.json"))
        self.writer.persist_buildable_card.assert_not_called()

    def test_binding_mismatch_blocks_and_offline_failure_cannot_be_overruled(self):
        self.corrupt_binding = True
        result = self.execute()
        self.assertEqual(result["status"], "blocked")
        self.writer.persist_buildable_card.assert_not_called()

    def test_offline_gate_failure_stays_parked_after_round_limit(self):
        result = pipeline.execute_card_pipeline(self.root, "CARD-1", executor=self.executor, persister=self.writer,
                                               gate=lambda path: {"ok": False, "issues": [{"code": "bad_amount"}]}, max_rounds=1)
        self.assertEqual(result["status"], "parked_gap")
        self.assertEqual(result["checks"]["offline_gate"], "fail")
        self.writer.persist_buildable_card.assert_not_called()

    def test_persistence_unknown_stops_replay(self):
        self.writer.persist_buildable_card.side_effect = RuntimeError("response lost after create")
        result = self.execute()
        self.assertEqual(result["status"], "pending_reconcile")
        with self.assertRaises(pipeline.PipelineError):
            self.execute()
        self.assertEqual(self.writer.persist_buildable_card.call_count, 1)

    def test_persistence_archive_keeps_summary_with_the_original_delivery(self):
        def persist(demand_id, summary, **kwargs):
            archived = self.root / "workspace/archive/draft-saved" / demand_id
            archived.parent.mkdir(parents=True)
            self.assertTrue((self.run / "results.md").is_file())
            self.run.rename(archived)
            return {"disposition": "draft_for_review", "archived_to": archived.relative_to(self.root).as_posix()}
        self.writer.persist_buildable_card.side_effect = persist
        result = self.execute()
        self.assertEqual(result["status"], "draft_for_review")
        self.assertFalse(self.run.exists())
        archived = self.root / "workspace/archive/draft-saved/CARD-1"
        self.assertEqual(read_json(archived / "SUMMARY.json")["status"], "draft_for_review")
        self.assertIn("draft_for_review", (archived / "results.md").read_text())

    def test_batch_approval_handles_multiple_cards_without_reexecuting_engines(self):
        self.execute(review_first=True)
        other = self.run_dir("CARD-2")
        atomic_json(other / "demand.json", {"demand_id": "CARD-2"})
        second = pipeline.execute_card_pipeline(self.root, "CARD-2", executor=self.executor, review_first=True,
                                                gate=lambda path: {"ok": True})
        self.assertEqual(second["status"], "reviewing")
        attempts_before = len(self.specs)
        writer = Mock()
        writer.persist_buildable_card.return_value = {"disposition": "draft_for_review"}
        results = pipeline.approve_and_persist_reviewed(self.root, ["CARD-1", "CARD-2", "CARD-1"], persister=writer,
                                                        gate=lambda path: {"ok": True})
        self.assertEqual([row["status"] for row in results], ["draft_for_review"] * 2)
        self.assertEqual(writer.persist_buildable_card.call_count, 2)
        self.assertEqual(len(self.specs), attempts_before)

    def test_approval_after_crashed_dispatch_is_not_replayed(self):
        self.execute(review_first=True)
        atomic_json(self.run / "persistence-dispatch.json", {"state": "in_progress"})
        with self.assertRaises(pipeline.PipelineError):
            pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer)
        self.writer.persist_buildable_card.assert_not_called()

    def test_approval_checks_original_l0_baseline(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, target)
        result = self.execute(review_first=True)
        self.assertEqual(result["status"], "reviewing")
        (self.root / "bin/persist_card.py").write_text("changed L0")
        with self.assertRaises(mg.MetaGateViolation):
            pipeline.approve_and_persist_reviewed(self.root, ["CARD-1"], persister=self.writer)
        self.writer.persist_buildable_card.assert_not_called()

    def test_429_author_failover_rebinds_family_and_reviews_heterogeneously(self):
        original = self.executor
        def execute(root, spec):
            if not self.specs:
                self.specs.append(spec)
                return run_attempt(root, spec, runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "HTTP 429"))
            return original(root, spec)
        result = pipeline.execute_card_pipeline(self.root, "CARD-1", executor=execute, persister=self.writer,
                                               gate=lambda path: {"ok": True}, prefer_author_pool="codex-sub")
        self.assertEqual(result["status"], "draft_for_review")
        verdict = read_json(self.run / "review-verdict.json")
        self.assertNotEqual(verdict["author_family"], verdict["reviewer_family"])
        self.assertNotEqual(self.specs[0].pool, self.specs[1].pool)

    def test_l0_change_during_attempt_prevents_persistence(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, target)
        original = self.executor
        def execute(root, spec):
            result = original(root, spec)
            (root / "bin/persist_card.py").write_text("changed L0")
            return result
        result = pipeline.execute_card_pipeline(self.root, "CARD-1", executor=execute, persister=self.writer, gate=lambda path: {"ok": True})
        self.assertEqual(result["status"], "blocked")
        self.writer.persist_buildable_card.assert_not_called()

    def test_global_emergency_stop_prevents_dispatch(self):
        cb.trigger_emergency_stop(self.root, "stop")
        with self.assertRaises(cb.EmergencyStopError):
            self.execute()
        self.assertEqual(self.specs, [])


class FakeResponse:
    def __init__(self, body=b"%PDF-1.7 test", status=200, headers=None):
        self.stream = io.BytesIO(body)
        self.status = status
        self.headers = {"Content-Type": "application/pdf", **(headers or {})}
        self.closed = False

    def read(self, size):
        return self.stream.read(size)

    def close(self):
        self.closed = True


def public_dns(host, port, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]


class FetchTests(TempRoot):
    def fetch(self, **kwargs):
        return fetch_pdf(kwargs.pop("url", "https://arxiv.org/paper.pdf"), self.root / "work",
                         resolver=kwargs.pop("resolver", public_dns), transport=kwargs.pop("transport", lambda *a, **kw: FakeResponse()), **kwargs)

    def test_atomic_source_save_hash_manifest_and_no_credentials(self):
        captured = []
        response = FakeResponse()
        def transport(url, addresses, **kwargs):
            captured.append(kwargs["headers"])
            return response
        with patch.dict(os.environ, {"TIANGONG_LCA_API_KEY": "secret", "HTTP_PROXY": "http://127.0.0.1:1", "AUTHORIZATION": "secret"}):
            result = self.fetch(transport=transport)
        self.assertTrue(response.closed)
        self.assertEqual(result["sha256"], sha256(Path(result["path"]).read_bytes()))
        manifest = read_json(Path(result["manifest"]))
        self.assertEqual(manifest["sources"][0]["url"], "https://arxiv.org/paper.pdf")
        self.assertFalse(any("secret" in str(headers) for headers in captured))
        self.assertFalse(any(k.lower() in ("authorization", "cookie", "proxy-authorization") for k in captured[0]))
        self.assertFalse(list((self.root / "work/sources").glob(".source-*")))

    def test_scheme_domain_embedded_auth_and_private_addresses_blocked(self):
        transport = Mock(return_value=FakeResponse())
        for url in ("file:///etc/passwd", "ftp://arxiv.org/a.pdf", "https://evil.example/a.pdf", "https://arxiv.org.evil.example/a.pdf", "https://user:pass@arxiv.org/a.pdf"):
            with self.subTest(url=url), self.assertRaises(FetchError):
                self.fetch(url=url, transport=transport)
        for ip in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "::1", "fc00::1", "fe80::1", "::ffff:127.0.0.1"):
            def resolver(host, port, **kw):
                return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
            with self.subTest(ip=ip), self.assertRaises(FetchError):
                self.fetch(resolver=resolver, transport=transport)
        transport.assert_not_called()

    def test_redirect_to_loopback_rejected_even_if_explicitly_allowlisted(self):
        first = FakeResponse(status=302, headers={"Location": "http://127.0.0.1/private.pdf"})
        calls = []
        def resolver(host, port, **kw):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1" if host == "127.0.0.1" else "8.8.8.8", port))]
        def transport(url, addresses, **kw):
            calls.append(url)
            return first
        with self.assertRaises(FetchError):
            self.fetch(resolver=resolver, transport=transport, allowlist=["arxiv.org", "127.0.0.1"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(first.closed)

    def test_redirect_revalidates_and_dns_mixed_answers_fail_closed(self):
        responses = [FakeResponse(status=302, headers={"Location": "/final.pdf"}), FakeResponse()]
        resolver = Mock(side_effect=public_dns)
        result = self.fetch(resolver=resolver, transport=lambda *a, **kw: responses.pop(0))
        self.assertEqual(result["final_url"], "https://arxiv.org/final.pdf")
        self.assertEqual(resolver.call_count, 2)
        def mixed(host, port, **kwargs):
            return public_dns(host, port) + [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]
        with self.assertRaises(FetchError):
            self.fetch(resolver=mixed)

    def test_default_transport_pins_validated_ip_and_verifies_tls_hostname(self):
        from agent_execution import pdf_fetcher
        connection, sock, context = Mock(), Mock(), Mock()
        connection.getresponse.return_value = FakeResponse()
        context.wrap_socket.return_value = sock
        addresses = public_dns("arxiv.org", 443)
        with patch.object(pdf_fetcher.socket, "socket", return_value=sock), \
             patch.object(pdf_fetcher.http.client, "HTTPConnection", return_value=connection), \
             patch.object(pdf_fetcher.ssl, "create_default_context", return_value=context):
            response = pdf_fetcher._transport("https://arxiv.org/a.pdf", addresses, timeout=3, headers={"Accept": "application/pdf"})
            response.close()
        sock.connect.assert_called_once_with(("8.8.8.8", 443))
        context.wrap_socket.assert_called_once_with(sock, server_hostname="arxiv.org")
        connection.request.assert_called_once_with("GET", "/a.pdf", headers={"Accept": "application/pdf"})

    def test_content_type_size_cap_redirect_and_truncation(self):
        responses = [FakeResponse(headers={"Content-Type": "application/json"}),
                     FakeResponse(headers={"Content-Length": "99999999"}),
                     FakeResponse(body=b"x" * 12), FakeResponse(body=b"x", headers={"Content-Length": "2"}),
                     FakeResponse(status=302, headers={"Location": "https://evil.example/a"})]
        for response in responses:
            with self.subTest(response=response), self.assertRaises(FetchError):
                self.fetch(transport=lambda *a, **kw: response, max_bytes=10)
            self.assertTrue(response.closed)
        for content_type in ("text/html; charset=utf-8", "application/xhtml+xml", "application/octet-stream"):
            response = FakeResponse(body=b"test", headers={"Content-Type": content_type})
            result = self.fetch(transport=lambda *a, **kw: response)
            self.assertEqual(result["bytes"], 4)
        with self.assertRaises(FetchError):
            self.fetch(max_bytes=21 * 1024 * 1024)

    def test_sources_symlink_cannot_escape_work(self):
        work = self.root / "work"
        work.mkdir()
        (work / "sources").symlink_to(self.root)
        with self.assertRaises(ValueError):
            self.fetch()


class CalibrationCLITests(TempRoot):
    def test_split_calibration_both_thresholds_and_missing_class(self):
        good = [{"expected_label": "positive", "passed": i < 85} for i in range(100)]
        bad = [{"expected_label": "negative", "passed": i >= 90} for i in range(100)]
        result = calibration.evaluate_golden_calibration(good + bad)
        self.assertTrue(result["ok"])
        self.assertEqual(result["positive_pass_rate"], 0.85)
        self.assertEqual(result["negative_recall"], 0.9)
        self.assertEqual(result["confusion_matrix"]["false_positive"], 10)
        high_accuracy = [{"expected_label": "positive", "passed": True}] * 1000 + [{"expected_label": "negative", "passed": True}] * 10
        self.assertFalse(calibration.evaluate_golden_calibration(high_accuracy)["ok"])
        for cases in ([], good, bad):
            self.assertFalse(calibration.evaluate_golden_calibration(cases)["ok"])
        with self.assertRaises(ValueError):
            calibration.evaluate_golden_calibration([{"expected_label": "unknown", "passed": True}])

    def test_cli_json_errors_calibration_prepare_and_review_first(self):
        cases = self.root / "cases.json"
        atomic_json(cases, [{"expected_label": "positive", "predicted_label": "positive"}, {"expected_label": "negative", "predicted_label": "negative"}])
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(["calibrate", str(cases)]), 0)
        self.assertTrue(json.loads(stdout.getvalue())["ok"])
        run = self.run_dir()
        candidate = run / "process.json"
        atomic_json(candidate, dataset())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["prepare", str(run), str(candidate)]), 0)
            self.assertEqual(main(["summarize", str(run), "--demand-id", "CARD-1", "--review-first"]), 0)
        self.assertEqual(read_json(run / "SUMMARY.json")["checks"]["offline_gate"], "not_run")
        with redirect_stderr(stderr):
            self.assertEqual(main(["calibrate", str(self.root / "missing.json")]), 1)
        self.assertFalse(json.loads(stderr.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
