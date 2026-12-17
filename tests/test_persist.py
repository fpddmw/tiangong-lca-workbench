import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import persist

FLOW_UID = "22222222-2222-4222-8222-222222222222"
PROC_UID = "11111111-1111-4111-8111-111111111111"


def _doc(kind):
    node, info = ("flowDataSet", "flowInformation") if kind == "flow" else ("processDataSet", "processInformation")
    return {node: {info: {"dataSetInformation": {"common:UUID": FLOW_UID if kind == "flow" else PROC_UID}},
                   "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}}


class PersistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "isolated"
        self.run = self.workspace / "runs/t1"
        (self.run / "work").mkdir(parents=True)
        self.task = {"mode": "create", "delivery": "draft"}
        self.write_task()
        (self.workspace / "frozen-flow-catalog.json").write_text('{"flows": []}')
        (self.run / "work/proc.json").write_text(json.dumps(_doc("process")))
        self.state, self.calls = {}, []
        self.failure = None
        self.after_write = None
        self.intent_seen = []
        self.gate = patch.object(persist, "run_gate", return_value={"ok": True, "issues": []})
        self.gate_mock = self.gate.start()
        self.addCleanup(self.gate.stop)
        self.cli = patch.object(persist, "_run_cli", side_effect=self.fake_cli)
        self.cli.start()
        self.addCleanup(self.cli.stop)

    def write_task(self):
        (self.run / "task.json").write_text(json.dumps(self.task))

    def packet(self, kind):
        return {"status": "completed", "data": {"subject": {"type": kind, "id": FLOW_UID if kind == "flow" else PROC_UID,
                "version": "01.01.000", "stateCode": 0, "owner": "user-1"}, "content": self.state[kind]}}

    def fake_cli(self, root, args):
        self.calls.append(args)
        if args[:2] == ["auth", "identity-receipt"]:
            return 0, {"status": "completed", "context": {"actor": {"id": "user-1"}, "environment": "https://proj.example"}}, ""
        kind, action = args[1:3]
        if action == "get":
            if self.failure:
                return self.failure
            if kind in self.state:
                result = self.packet(kind)
                if self.after_write and self.intent_seen:
                    self.after_write(result)
                return 0, result, ""
            return 1, {"status": "failed", "error": {"code": "DATASET_NOT_FOUND"}}, "not found"
        if action in ("create", "save"):
            req = json.loads(Path(args[args.index("--input") + 1]).read_text())
            self.intent_seen.append(action)
            self.assertEqual(req["expectedActor"], "user-1")
            self.assertEqual(req["expectedEnvironment"], "https://proj.example")
            if action == "save":
                self.assertEqual(req["expectedContent"], self.state[kind])
            if "--dry-run" not in args:
                self.state[kind] = req["content"]
            return 0, {"status": "completed"}, ""
        raise AssertionError(args)

    def persist(self, **kwargs):
        return persist.persist_run(self.run, root=self.root, workspace=self.workspace, **kwargs)

    def test_create_readback_cache_and_isolated_accounting(self):
        (self.run / "work/flow.json").write_text(json.dumps(_doc("flow")))
        result = self.persist()
        self.assertEqual(result["actions"], ["create", "create"])
        self.assertEqual(result["status"], "SAVED_DRAFT")
        second = self.persist()
        self.assertEqual([r["action"] for r in second["dataset_refs"]], ["cached", "cached"])
        self.assertEqual(len((self.workspace / "results.jsonl").read_text().splitlines()), 1)
        self.assertFalse((self.root / "workspace/results.jsonl").exists())
        self.assertEqual(self.intent_seen, ["create", "create"])
        self.assertEqual(json.loads((self.run / "persist-journal.json").read_text())["entries"][f"process:{PROC_UID}@01.01.000"]["status"], "verified")

    def test_create_never_saves_existing_identity(self):
        self.state["process"] = {"old": True}
        with self.assertRaisesRegex(RuntimeError, "Create preflight blocked"):
            self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_save_requires_exact_reviewed_preimage_and_cas(self):
        self.task.update(mode="rework", raw={"process_uuid": PROC_UID})
        self.write_task()
        self.state["process"] = {"old": True}
        with self.assertRaisesRegex(RuntimeError, "reviewed before-content"):
            self.persist()
        baseline = self.run / f"refs/before/process-{PROC_UID}-01.01.000.json"
        baseline.parent.mkdir(parents=True)
        baseline.write_text(json.dumps({"data": {"content": self.state["process"]}}))
        with self.assertRaisesRegex(RuntimeError, "reviewed before-content"):
            self.persist()
        baseline.write_text(json.dumps(self.state["process"]))
        self.assertEqual(self.persist()["actions"], ["save"])

    def test_get_failure_or_visibility_error_is_not_create(self):
        for failure in ((1, {"status": "failed", "error": {"code": "DATASET_READ_FAILED"}}, "service"),
                        (1, {"status": "failed", "error": {"code": "FORBIDDEN"}}, "visibility"),
                        (0, {}, "malformed")):
            self.failure = failure
            with self.assertRaisesRegex(RuntimeError, "Create preflight blocked"):
                self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_save_missing_does_not_become_create(self):
        self.task.update(mode="rework", raw={"process_uuid": PROC_UID})
        self.write_task()
        with self.assertRaisesRegex(RuntimeError, "Save target"):
            self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_dispatched_and_pending_do_not_replay(self):
        for status in ("dispatched", "pending_reconcile"):
            (self.run / "persist-journal.json").write_text(json.dumps({"entries": {"x": {"status": status}}}))
            with self.assertRaisesRegex(RuntimeError, "original request"):
                self.persist()
        self.assertEqual(self.calls, [])

    def test_wrong_readback_remains_pending(self):
        variations = [lambda j: j["data"]["subject"].update(stateCode=100),
                      lambda j: j["data"]["subject"].update(owner="someone-else"),
                      lambda j: j["data"]["subject"].update(version="01.01.001"),
                      lambda j: j["data"].update(content={"different": True})]
        for mutate in variations:
            with self.subTest(mutate=mutate):
                self.state.clear()
                self.intent_seen.clear()
                (self.run / "persist-journal.json").unlink(missing_ok=True)
                self.after_write = mutate
                with self.assertRaisesRegex(RuntimeError, "Readback"):
                    self.persist()
                journal = json.loads((self.run / "persist-journal.json").read_text())
                self.assertEqual(next(iter(journal["entries"].values()))["status"], "pending_reconcile")
                with self.assertRaisesRegex(RuntimeError, "original request"):
                    self.persist()
                self.assertEqual(self.intent_seen, ["create"])
        self.assertFalse((self.workspace / "results.jsonl").exists())

    def test_mutation_exception_keeps_original_attempt_pending(self):
        original = self.fake_cli
        def timeout(root, args):
            if args[2:3] == ["create"]:
                raise TimeoutError("transport stopped")
            return original(root, args)
        with patch.object(persist, "_run_cli", side_effect=timeout):
            with self.assertRaises(TimeoutError):
                self.persist()
        entry = next(iter(json.loads((self.run / "persist-journal.json").read_text())["entries"].values()))
        self.assertEqual(entry["status"], "pending_reconcile")
        request = entry["requestId"]
        with self.assertRaisesRegex(RuntimeError, "original request"):
            self.persist()
        self.assertEqual(next(iter(json.loads((self.run / "persist-journal.json").read_text())["entries"].values()))["requestId"], request)

    def test_save_rejects_foreign_or_public_target(self):
        self.task.update(mode="rework", raw={"process_uuid": PROC_UID})
        self.write_task()
        self.state["process"] = {"old": True}
        original = self.fake_cli
        for change in ({"stateCode": 100}, {"owner": "other"}):
            def protected(root, args):
                rc, payload, err = original(root, args)
                if args[2:3] == ["get"]:
                    payload["data"]["subject"].update(change)
                return rc, payload, err
            with patch.object(persist, "_run_cli", side_effect=protected):
                with self.assertRaisesRegex(RuntimeError, "Save target"):
                    self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_cache_changed_remote_content_never_claims_success(self):
        self.persist()
        self.state["process"] = {"modified": True}
        with self.assertRaisesRegex(RuntimeError, "Cached readback"):
            self.persist()
        self.assertEqual(len((self.workspace / "results.jsonl").read_text().splitlines()), 1)

    def test_changed_candidate_and_actor_are_not_replayed(self):
        self.persist()
        doc = _doc("process")
        doc["processDataSet"]["changed"] = True
        (self.run / "work/proc.json").write_text(json.dumps(doc))
        with self.assertRaisesRegex(RuntimeError, "candidate or account changed"):
            self.persist()

    def test_report_candidate_review_and_identity_constraints(self):
        for delivery in ("report", "candidate"):
            self.task["delivery"] = delivery
            self.write_task()
            with self.assertRaisesRegex(RuntimeError, "delivery"):
                self.persist(delivery="draft")
        self.task.update(delivery="draft", mode="review")
        self.write_task()
        with self.assertRaisesRegex(RuntimeError, "Review/report"):
            self.persist(intent="create")
        self.task.update(mode="create", expected_actor="other")
        self.write_task()
        with self.assertRaisesRegex(RuntimeError, "identity"):
            self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_source_only_cannot_record_process_success(self):
        (self.run / "work/proc.json").unlink()
        (self.run / "work/flow.json").write_text(json.dumps(_doc("flow")))
        with self.assertRaisesRegex(RuntimeError, "production delivery"):
            self.persist()
        self.assertEqual(self.calls, [])

    def test_duplicate_run_lock_and_workspace_bound(self):
        with persist._lock(self.run / ".persist.lock"):
            with self.assertRaisesRegex(RuntimeError, "already running"):
                self.persist()
        with self.assertRaises(ValueError):
            persist.persist_run(self.run, root=self.root, workspace=self.root / "other")

    def test_old_cli_needs_explicit_intent_and_dry_run_has_no_journal(self):
        (self.run / "task.json").unlink()
        with self.assertRaisesRegex(RuntimeError, "explicit"):
            self.persist()
        self.assertEqual(self.persist(intent="create", dry_run=True)["status"], "DRY_RUN")
        self.assertFalse((self.run / "persist-journal.json").exists())
        self.assertFalse((self.workspace / "results.jsonl").exists())
        self.assertEqual(self.state, {})

    def test_worker_cannot_call_parent_writer(self):
        for key in ("WORKBENCH_WORKER", "WORKBENCH_READONLY"):
            with patch.dict(persist.os.environ, {key: "1"}):
                with self.assertRaisesRegex(RuntimeError, "Workers"):
                    self.persist()
        self.assertEqual(self.calls, [])

    def test_rework_rejects_unbound_process(self):
        self.task.update(mode="rework", raw={"process_uuid": FLOW_UID})
        self.write_task()
        with self.assertRaisesRegex(RuntimeError, "exact Process"):
            self.persist()
        self.assertEqual(self.calls, [])

    def test_draft_ledger_preserves_source_id_and_request(self):
        self.task.update(source_id="stable", request_digest="abc")
        self.write_task()
        self.persist()
        receipt = json.loads((self.workspace / "results.jsonl").read_text())
        self.assertEqual((receipt["source_id"], receipt["request_digest"]), ("stable", "abc"))
        with self.assertRaises(RuntimeError):
            persist.record_no_public_data(self.run, "conflict", root=self.root, workspace=self.workspace)

    def test_author_mapping_mismatch_stops_before_preflight(self):
        config = self.root / ".control"
        config.mkdir()
        (config / "accounts.local.json").write_text(json.dumps({
            "accounts": {"editor": {"user_id": "other"}}, "role_bindings": {"author": "editor"},
            "project_ref": "example"}))
        with self.assertRaisesRegex(RuntimeError, "configured author"):
            self.persist()
        self.assertEqual(self.intent_seen, [])

    def test_mixed_repair_stops_before_creating_support_objects(self):
        self.task.update(mode="rework", raw={"process_uuid": PROC_UID})
        self.write_task()
        (self.run / "work/flow.json").write_text(json.dumps(_doc("flow")))
        with self.assertRaisesRegex(RuntimeError, "supporting objects"):
            self.persist()
        self.assertEqual(self.calls, [])

    def test_no_public_data_uses_selected_workspace(self):
        row = persist.record_no_public_data(self.run, "No open inventory after search", root=self.root, workspace=self.workspace)
        self.assertEqual(row["status"], "NO_PUBLIC_DATA")
        self.assertTrue((self.workspace / "results.jsonl").exists())

    def test_inferred_workspace_uses_its_ledger_catalog_and_existing_refs(self):
        refs = self.run / "refs/checked-flows.json"
        refs.parent.mkdir()
        refs.write_text("[]")
        result = persist.persist_run(self.run, root=self.root)
        self.assertEqual(result["status"], "SAVED_DRAFT")
        options = self.gate_mock.call_args.kwargs
        self.assertEqual(options["reference_documents"], refs.resolve())
        self.assertEqual(options["flow_catalog"], (self.workspace / "frozen-flow-catalog.json").resolve())
        self.assertTrue(options["strict"])
        self.assertTrue((self.workspace / "results.jsonl").is_file())
        self.assertFalse((self.root / "workspace").exists())

    def test_explicit_gate_inputs_are_preserved(self):
        catalog, refs = self.root / "catalog.json", self.root / "refs.json"
        catalog.write_text('{"flows": []}')
        refs.write_text("[]")
        self.persist(flow_catalog=catalog, reference_documents=refs)
        options = self.gate_mock.call_args.kwargs
        self.assertEqual((options["flow_catalog"], options["reference_documents"]), (catalog, refs))

    def test_draft_missing_frozen_catalog_stops_before_gate_or_cli(self):
        (self.workspace / "frozen-flow-catalog.json").unlink()
        with self.assertRaisesRegex(RuntimeError, "frozen-flow-catalog"):
            self.persist()
        self.gate_mock.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertFalse((self.workspace / "results.jsonl").exists())

    def test_both_entries_reject_nonstandard_nested_wrong_and_missing_runs(self):
        outside = self.root / "outside"
        nested = self.workspace / "runs/group/task"
        outside.mkdir()
        nested.mkdir(parents=True)
        cases = [(outside, None), (outside, self.workspace), (nested, None),
                 (nested, self.workspace), (self.run, self.root / "other"),
                 (self.workspace / "runs/missing", None)]
        for run, workspace in cases:
            for entry in (lambda: persist.persist_run(run, root=self.root, workspace=workspace),
                          lambda: persist.record_no_public_data(run, "search exhausted", root=self.root, workspace=workspace)):
                with self.subTest(run=run, workspace=workspace), self.assertRaises(ValueError):
                    entry()
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / "workspace").exists())
        self.assertFalse((self.workspace / "results.jsonl").exists())

    def test_both_entries_reject_workspace_runs_task_and_content_symlinks(self):
        alias = self.root / "workspace-alias"
        alias.symlink_to(self.workspace, target_is_directory=True)
        runs_alias = self.root / "runs-alias-workspace"
        runs_alias.mkdir()
        (runs_alias / "runs").symlink_to(self.workspace / "runs", target_is_directory=True)
        task_alias = self.workspace / "runs/task-alias"
        task_alias.symlink_to(self.run, target_is_directory=True)
        cases = [(alias / "runs/t1", None), (self.run, alias),
                 (runs_alias / "runs/t1", runs_alias), (task_alias, self.workspace)]
        for run, workspace in cases:
            for entry in (lambda: persist.persist_run(run, root=self.root, workspace=workspace),
                          lambda: persist.record_no_public_data(run, "search exhausted", root=self.root, workspace=workspace)):
                with self.subTest(run=run, workspace=workspace), self.assertRaises(ValueError):
                    entry()
        (self.run / "linked.json").symlink_to(self.root / "missing.json")
        with self.assertRaisesRegex(ValueError, "contain symlinks"):
            self.persist()
        with self.assertRaisesRegex(ValueError, "contain symlinks"):
            persist.record_no_public_data(self.run, "search exhausted", root=self.root)
        self.assertEqual(self.calls, [])

    def test_ledger_and_catalog_symlinks_rejected_before_mutation(self):
        ledger = self.workspace / "results.jsonl"
        ledger.symlink_to(self.root / "other-ledger")
        with self.assertRaisesRegex(ValueError, "Result path"):
            self.persist()
        with self.assertRaisesRegex(ValueError, "Result path"):
            persist.record_no_public_data(self.run, "search exhausted", root=self.root)
        ledger.unlink()
        catalog = self.workspace / "frozen-flow-catalog.json"
        catalog.unlink()
        catalog.symlink_to(self.root / "other-catalog")
        with self.assertRaisesRegex(ValueError, "catalog"):
            self.persist()
        self.assertEqual(self.calls, [])

    def test_no_public_data_infers_workspace_and_preserves_task_provenance(self):
        self.task.update(source_id="stable", request_digest="abc", delivery="candidate")
        self.write_task()
        (self.workspace / "frozen-flow-catalog.json").unlink()
        row = persist.record_no_public_data(self.run, "search exhausted", root=self.root)
        self.assertEqual((row["source_id"], row["request_digest"], row["delivery"]), ("stable", "abc", "candidate"))
        self.assertEqual(json.loads((self.workspace / "results.jsonl").read_text()), row)
        self.assertFalse((self.root / "workspace").exists())

    def test_no_public_data_checks_roles_lock_report_review_and_existing_journal(self):
        def record():
            return persist.record_no_public_data(self.run, "search exhausted", root=self.root)
        for key in ("WORKBENCH_WORKER", "WORKBENCH_READONLY"):
            with patch.dict(persist.os.environ, {key: "1"}), self.assertRaisesRegex(RuntimeError, "readonly"):
                record()
        with persist._lock(self.run / ".persist.lock"):
            with self.assertRaisesRegex(RuntimeError, "already running"):
                record()
        for mode, delivery in (("create", "report"), ("report", "candidate"), ("review", "draft")):
            self.task.update(mode=mode, delivery=delivery)
            self.write_task()
            with self.assertRaisesRegex(RuntimeError, "Report/review"):
                record()
        self.task.update(mode="create", delivery="draft")
        self.write_task()
        for status in ("dispatched", "pending_reconcile", "verified"):
            (self.run / "persist-journal.json").write_text(json.dumps({"entries": {"x": {"status": status}}}))
            with self.assertRaisesRegex(RuntimeError, "active or dispatched"):
                record()
        self.assertFalse((self.run / "no-public-data.json").exists())
        self.assertFalse((self.workspace / "results.jsonl").exists())
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
