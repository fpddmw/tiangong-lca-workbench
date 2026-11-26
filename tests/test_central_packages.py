"""Offline central assignments, board recovery and independent decision authority."""

from contextlib import closing, redirect_stdout, redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

import central_packages
import demand
from demand_adapters.base import DemandEffectUnknownError
from demand_adapters.file_adapter import FileDemandAdapter
from demand_adapters.package_board import FilePackageBoard, FeishuPackageBoard
from demand_adapters.feishu_bitable import FeishuBitableAdapter
import harness_tasks as tasks
from task_ledger import decisions

BIN = Path(demand.__file__).parent


def create_fixture(root, lead, *, package="PKG-01", machine=None, path=None):
    control = root / ".control"
    control.mkdir(exist_ok=True)
    path = path or root / "central.json"
    config = {"board_id": "offline-board", "central_principals": ["central-operator"],
              "central_file": str(path), "board_url": "https://example.invalid/central-base"}
    runtime_path = control / "runtime.local.json"
    runtime = json.loads(runtime_path.read_bytes()) if runtime_path.is_file() else {}
    runtime_path.write_text(json.dumps({**runtime, "central_board": config}))
    brief = root / "original.md"
    brief.write_text("Use the two verified local deliveries and retain the original limits.\n")
    assignment = {"board_id": config["board_id"], "package_id": package, "decided_by": "central-operator",
                  "assignment_revision": 1, "state": "assigned", "assigned_at": "2026-11-26T08:00:00+00:00",
                  "lead": {"host": "codex", "kind": "thread", "id": lead},
                  "machine": machine or socket.gethostname(),
                  "purpose": "Verify the package for the original use",
                  "brief_ref": "https://example.invalid/original-brief",
                  "brief_sha256": hashlib.sha256(brief.read_bytes()).hexdigest()}
    if not path.is_file():
        path.write_text(json.dumps({
            "board_id": config["board_id"],
            "packages": [{"package_id": package, "record_id": "package-row", "central": assignment}],
            "demands": [{"需求ID": "DEMAND-A", "record_id": "demand-row", "central": {
                "decided_by": "central-operator", "package_id": package, "assignment_revision": 1,
                "target_uuid": "11111111-1111-1111-1111-111111111111", "writer_package_id": package,
            }}],
            "reviews": [],
        }))
    return config, brief, path


class CentralPackagesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.config, self.brief, self.central = create_fixture(self.root, "lead")
        self.board = FileDemandAdapter(self.root / "workspace/inbox/demands.json")
        self.env = patch.dict(os.environ, {"CODEX_THREAD_ID": "lead", "DEMAND_ADAPTER": "file"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def cli(self, *args, code=0, root=None, actor="lead", command="demand"):
        root = root or self.root
        result = subprocess.run([sys.executable, str(BIN / (command + ".py")), "--root", str(root), *args],
                                env={**os.environ, "CODEX_THREAD_ID": actor}, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        response = result.stdout or result.stderr
        try:
            return json.loads(response)
        except json.JSONDecodeError:
            if code and command == "harness":
                return {"message": response}
            raise

    def local_cli(self, *args, code=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = demand.main(["--root", str(self.root), *args])
        self.assertEqual(result, code, stderr.getvalue())
        return json.loads(stdout.getvalue() or stderr.getvalue())

    def claim(self):
        return self.cli("claim-package", "PKG-01", "--brief", str(self.brief))

    def central_review(self, rid, **values):
        raw = json.loads(self.central.read_bytes())
        row = next((item for item in raw["reviews"] if item["review_id"] == rid), None)
        if row is None:
            row = {"review_id": rid, "record_id": "row-" + rid}
            raw["reviews"].append(row)
        row["central"] = {"board_id": "offline-board", "package_id": "PKG-01", "review_id": rid,
                          "assignment_revision": 1, "decided_by": "central-operator",
                          "original_text": "Original central decision retained.", **values}
        self.central.write_text(json.dumps(raw))

    def test_correct_machine_only_and_duplicate_claim_uses_original_task(self):
        raw = json.loads(self.central.read_bytes())
        raw["packages"][0]["central"]["machine"] = "another-machine"
        self.central.write_text(json.dumps(raw))
        denied = self.cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)
        self.assertIn("machine", denied["message"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())
        raw["packages"][0]["central"]["machine"] = socket.gethostname()
        self.central.write_text(json.dumps(raw))
        first = self.claim()
        again = self.claim()
        self.assertEqual(first["task"]["id"], again["task"]["id"])
        self.assertEqual(first["receipt"], again["receipt"])
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM work_tasks").fetchone()[0], 1)
            self.assertEqual(tasks._roles(c, tasks.verified_actor(self.root)), {"task_lead"})
        partial = self.cli("expand-package", "PKG-01", "--demand", "DEMAND-A", "--demand", "not-assigned", code=1)
        self.assertEqual([d["status"] for d in partial["members"]], ["attached", "pending"])
        original = self.cli("expand-package", "PKG-01", "--demand", "DEMAND-A")
        self.assertEqual(partial["members"][0]["receipt"], original["members"][0]["receipt"])
        legacy = self.cli("claim", "DEMAND-A", "--force", code=1)
        self.assertIn("central Packages", legacy["message"])
        context = self.cli("--package", "PKG-01", command="context")
        work = context["current"]["work"]
        self.assertEqual(work["central_package"]["package_id"], "PKG-01")

    def test_lost_claim_and_delivery_responses_only_reconcile_board_action(self):
        publish = FilePackageBoard.publish
        attempts = []

        def response_lost(board, table, ident, operation, event):
            attempts.append(operation)
            publish(board, table, ident, operation, event)
            raise DemandEffectUnknownError("offline reply lost after applying")

        with patch.object(FilePackageBoard, "publish", response_lost):
            error = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)
        self.assertIn("receipt", error["message"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write")):
            initial = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
        evidence = self.root / "delivery.json"
        originals = []
        for kind, object_key in (
            ("draft", "process/11111111-1111-1111-1111-111111111111/01.00.000"),
            ("submitted", "process/22222222-2222-2222-2222-222222222222/01.00.001"),
            ("evidence", None),
        ):
            original = self.root / (kind + ".receipt.json")
            original.write_text(json.dumps({"fixture": kind, "object": object_key}))
            member = {"kind": kind, "receipt_ref": f"https://example.invalid/{kind}-receipt",
                      "receipt": {"path": str(original), "sha256": hashlib.sha256(original.read_bytes()).hexdigest()}}
            if object_key:
                member["object"] = object_key
            if kind == "submitted":
                member["review_id"] = "isolated-review-1"
            originals.append(member)
        evidence.write_text(json.dumps({"members": originals}))
        args = ("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/result-a",
                "--summary", "Mixed package with exact component references", "--evidence", str(evidence))
        with patch.object(FilePackageBoard, "publish", response_lost):
            self.local_cli(*args, code=1)
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write")):
            delivered = self.local_cli(*args)
        self.assertEqual(attempts, ["claim", "delivery"])
        self.assertEqual(initial["task"]["id"], delivered["task_id"])
        self.assertEqual(delivered["receipt"]["evidence_sha256"], hashlib.sha256(evidence.read_bytes()).hexdigest())
        self.central_review("bundle-accept", revision=2, plan_revision=1, action="accepted",
                            delivery_receipt_id=delivered["receipt"]["receipt_id"])
        synced = self.cli("sync", "--package", "PKG-01")
        self.assertEqual(synced["status"], "accepted")
        self.assertEqual(synced["package"]["delivery"]["receipt"]["receipt_id"], delivered["receipt"]["receipt_id"])
        original = synced["package"]["current_decisions"][0]
        self.assertEqual(original["source_ref"]["decided_by"], "central-operator")
        self.assertEqual(original["recorded_by"]["id"], "lead")
        accepted = synced["package"]["delivery"]["receipt"]["members"]
        self.assertEqual([member["receipt_sha256"] for member in accepted],
                         [member["receipt"]["sha256"] for member in originals])
        self.assertEqual(accepted[1]["review_id"], "isolated-review-1")
        self.assertEqual(accepted[0]["object"], originals[0]["object"])
        self.assertEqual(self.cli("sync", "--package", "PKG-01")["decisions"][0]["status"], "already-indexed")
        self.central_review("bundle-accept", revision=1, plan_revision=1, action="returned",
                            delivery_receipt_id=delivered["receipt"]["receipt_id"])
        self.assertEqual(self.cli("sync", "--package", "PKG-01")["status"], "accepted")
        with self.assertRaisesRegex(ValueError, "controlled central board"):
            decisions.withdraw(self.root, original["id"], original["source_ref"])
        with self.assertRaisesRegex(ValueError, "controlled board source"):
            decisions.add(self.root, {"id": "fake", "subject": central_packages.CENTRAL_DECISION,
                                       "scope": original["scope"], "statement": "accepted",
                                       "source_ref": original["source_ref"]})

    def test_handoff_fences_old_holder_and_requires_an_observed_stop(self):
        initial = self.claim()
        ident = initial["task"]["id"]
        board = json.loads(self.central.read_bytes())
        assignment = board["packages"][0]["central"]
        self.cli("work-pause", "--task", ident, "--note", str(self.brief), command="harness")
        changed = {**assignment, "assignment_revision": 2, "lead": {**assignment["lead"], "id": "successor"},
                   "previous_handoff_receipt": "unobserved"}
        board["packages"][0]["central"] = changed
        self.central.write_text(json.dumps(board))
        self.assertIn("observed handoff", self.cli("claim-package", "PKG-01", "--brief", str(self.brief),
                                                   actor="successor", code=1)["message"])
        board["packages"][0]["central"] = assignment
        self.central.write_text(json.dumps(board))
        observed = FilePackageBoard.publish

        def fail_after_apply(board, table, ident, operation, event):
            observed(board, table, ident, operation, event)
            raise DemandEffectUnknownError("lost handoff response")

        with patch.object(FilePackageBoard, "publish", fail_after_apply):
            self.local_cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief), code=1)
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(c, self.root, ident), "original_package_handed_off")
        handoff = self.cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief))
        changed["previous_handoff_receipt"] = handoff["receipt"]["receipt_id"]
        board["packages"][0]["central"] = changed
        self.central.write_text(json.dumps(board))
        self.assertIn("different native lead", self.cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)["message"])
        same_task = self.cli("claim-package", "PKG-01", "--brief", str(self.brief), actor="successor")
        self.assertEqual(same_task["task"]["id"], ident)
        self.assertEqual(same_task["task"]["state"], "paused")
        self.assertEqual(same_task["task"]["sponsor_actor"]["id"], "lead")
        self.cli("work-resume", "--task", ident, "--note", str(self.brief), command="harness", code=1)

    def test_stop_blocks_queued_native_start_and_preserves_original_unknown(self):
        from test_agent_runtime import configuration

        task = self.claim()["task"]
        queued_brief = self.root / "queued.md"
        queued_brief.write_text("Original queued write coordination.")
        unknown_brief = self.root / "unknown.md"
        unknown_brief.write_text("Read the original native mutation attempt.")
        requests = [self.cli("work-request", "--task", task["id"], "--brief", str(brief), command="harness")
                    for brief in (queued_brief, unknown_brief)]
        config = self.root / "offline-runtime.json"
        config.write_text(json.dumps(configuration()))
        conf = {"path": str(config), "sha256": hashlib.sha256(config.read_bytes()).hexdigest()}
        actor = tasks.verified_actor(self.root)
        for name, request in zip(("queued-run", "unknown-run"), requests):
            payload = {"id": name, "request_id": request["id"], "plan_revision": 1, "config_ref": conf,
                       "input_refs": [request["input_ref"]], "target_host": "codex", "operation": "start"}
            self.assertTrue(tasks.mutate(self.root, "run-intent", actor, payload)["may_launch"])
        tasks.mutate(self.root, "run-outcome", actor, {"id": "unknown-run", "outcome": "unknown", "summary": "No reply"})
        self.cli("work-pause", "--task", task["id"], "--note", str(self.brief), command="harness")
        with self.assertRaises(tasks.WorkConflict):
            with tasks.dispatch_admission(self.root, task["id"], actor, request_id=requests[0]["id"], run_id="queued-run"):
                self.fail("The original queued writer started after the stop")
        snapshot = self.cli("work-show", "--id", task["id"], "--detail", command="harness")
        self.assertEqual([run["id"] for run in snapshot["runs"]], ["queued-run", "unknown-run"])
        self.assertTrue(all(run["stop_requested"] for run in snapshot["runs"]))
        self.assertIsNone(snapshot["runs"][0]["native_identity"])
        self.assertEqual(snapshot["runs"][1]["outcome"], "unknown")
        blocked = self.cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief), code=1)
        self.assertIn("original in-flight and unknown runs", blocked["message"])

    def test_object_fence_is_scoped_and_central_plan_change_is_exact(self):
        task = self.claim()["task"]
        ident = task["id"]
        board = json.loads(self.central.read_bytes())
        board["demands"][0]["central"]["write_state"] = "reconciling"
        self.central.write_text(json.dumps(board))
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(
                c, self.root, ident, ["process/11111111-1111-1111-1111-111111111111/01.00.000"]),
                "central_original_effect_unknown")
            self.assertIsNone(central_packages.write_block(
                c, self.root, ident, ["process/22222222-2222-2222-2222-222222222222/01.00.000"]))
        request = self.cli("review-request", "PKG-01", "--review-id", "scope-change",
                           "--question", "Confirm the requested central scope change.",
                           "--basis-ref", "https://example.invalid/evidence")["receipt"]
        revised = self.root / "revised.md"
        revised.write_text("New authorized scope: assess an extra dependency.")
        digest = hashlib.sha256(revised.read_bytes()).hexdigest()
        self.central_review("scope-change", revision=1, plan_revision=1, action="approved",
                            request_receipt_id=request["receipt_id"],
                            approved_change={"plan_sha256": digest, "required_scope": ["dependency"]})
        linked = self.cli("sync", "--package", "PKG-01")["decisions"][0]["decision_id"]
        args = ("work-revise", "--task", ident, "--note", str(revised), "--reason-file", str(self.brief),
                "--base-sha256", task["plan_ref"]["sha256"], "--central-review", linked)
        revised.write_text("Unrelated changed scope.")
        self.cli(*args, command="harness", code=1)
        revised.write_text("New authorized scope: assess an extra dependency.")
        changed = self.cli(*args, command="harness")
        self.assertEqual(changed["plan_revision"], 2)
        self.assertEqual(changed["required_scope"], ["dependency"])
        self.assertEqual(self.cli(*args, command="harness"), changed)

    def test_feishu_three_tables_send_only_worker_columns(self):
        transport = FeishuBitableAdapter(app_id="test", app_secret="test", app_token="base-fixture", table_id="demands")
        config = {"board_id": "offline-board", "central_authority": "protected-fields",
                  "tables": {key: key for key in ("packages", "demands", "reviews")}}
        board = FeishuPackageBoard(config, transport)
        data = {"packages": [("rec-package", {"package_id": "PKG-01", "assignment_json": '{"decided_by":"central"}'})],
                "demands": [("rec-demand", {"需求ID": "D-01", "coordination_json": '{"writer_package_id":"PKG-01"}'})],
                "reviews": []}
        requests = []

        def api(method, path, *, body=None, token=None):
            table = path.split("/tables/")[1].split("/")[0]
            if method == "GET":
                return {"data": {"items": [{"record_id": key, "fields": dict(fields)} for key, fields in data[table]]}}
            requests.append((method, path, body))
            if method == "POST":
                self.assertEqual(uuid.UUID(path.split("?client_token=")[1]).version, 4)
                data[table].append(("rec-review", body["fields"]))
            if method == "PUT":
                data[table][0][1].update(body["fields"])
            return {"data": {}}

        with patch.object(transport, "_http_json", side_effect=api), patch.object(transport, "_get_token", return_value="offline"):
            for table, ident, operation in (("packages", "PKG-01", "claim"), ("demands", "D-01", "member"),
                                             ("reviews", "R-01", "request"), ("packages", "PKG-01", "delivery")):
                event = {"receipt_id": "offline-" + operation, "client_token": str(uuid.uuid4())}
                central_packages.publish_worker(board, table, ident, operation, event)
                central_packages.publish_worker(board, table, ident, operation, event)
        self.assertEqual(len(requests), 4)
        self.assertEqual([set(body["fields"]) for _, _, body in requests],
                         [{"claim_json"}, {"member_json"}, {"review_id", "request_json"}, {"delivery_json"}])
        self.assertEqual(data["packages"][0][1]["assignment_json"], '{"decided_by":"central"}')
