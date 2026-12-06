"""Exercise package logistics through the public CLI with isolated board fixtures."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import context
import demand
from demand_adapters.feishu_bitable import FeishuBitableAdapter, _unwrap_cell
from demand_adapters.file_adapter import FileDemandAdapter
from demand_adapters.package_board import FilePackageBoard

PROJECT = {"host": "codex", "kind": "thread", "id": "fixture-lead"}
PACKAGE = "PKG-01"
BOARD = "fixture-board"
MACHINE = "fixture-machine"
CENTRAL = "central-operator"


class PackageBoardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / ".control").mkdir()
        self.central_file = self.root / "central.json"
        self.config = {"board_id": BOARD, "central_principals": [CENTRAL], "central_file": "central.json"}
        self.runtime = self.root / ".control/runtime.local.json"
        self.runtime.write_text(json.dumps({
            "central_board": self.config, "workbench_host_id": MACHINE, "demand_adapter": "file",
        }))
        self.board_path = self.root / "workspace/inbox/demands.json"
        self.board_path.parent.mkdir(parents=True)
        self.board_path.write_text(json.dumps({
            "schema": "tiangong-lca-workbench.demand-board.v1", "demands": [
                {"demand_id": "DEMAND-01", "status": "open", "title": "Unit Process"},
            ],
        }))
        self.brief = self.root / "brief.md"
        self.brief.write_text("One bounded unit, accepted after full draft readback.")
        self.assignment = {
            "board_id": BOARD, "package_id": PACKAGE, "assignment_revision": 1, "state": "assigned",
            "lead": PROJECT, "machine": MACHINE, "decided_by": CENTRAL, "required_scope": ["DEMAND-01"],
            "purpose": "Provide one unit", "acceptance": "Full readback",
            "brief_ref": "https://example.invalid/brief",
            "brief_sha256": hashlib.sha256(self.brief.read_bytes()).hexdigest(),
        }
        self.central = {
            "board_id": BOARD,
            "packages": [{"package_id": PACKAGE, "record_id": "rec-package", "central": self.assignment}],
            "demands": [{"需求ID": "DEMAND-01", "record_id": "rec-demand", "central": {"package_id": PACKAGE}}],
            "reviews": [],
        }
        self.write_central()
        self.env = patch.dict(os.environ, {"CODEX_THREAD_ID": PROJECT["id"], "DEMAND_ASSIGNEE": "alice"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def write_central(self):
        self.central_file.write_text(json.dumps(self.central))

    def cli(self, *args, expected=0, entry=demand.main):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = entry(["--root", str(self.root), *args])
        self.assertEqual(result, expected, err.getvalue())
        return json.loads(out.getvalue() if result == 0 else err.getvalue())

    def test_list_show_claim_and_context_reuse_observed_receipt(self):
        identity = self.cli("package-identity")
        self.assertEqual(identity, {"caller": PROJECT, "machine": MACHINE})
        self.assertEqual(self.cli("list-packages")["packages"][0]["package_id"], PACKAGE)
        self.assertEqual(self.cli("show-package", PACKAGE)["members"][0]["demand_id"], "DEMAND-01")
        board = FilePackageBoard(self.config, self.root, FileDemandAdapter(self.board_path))
        original = {key: self.assignment[key] for key in ("lead", "machine", "board_id", "package_id", "assignment_revision")}
        original.update(operation="claim", receipt_id="observed-claim", client_token="observed-token",
                        recorded_at="2026-11-26T08:10:00+00:00")
        board.publish("packages", PACKAGE, "claim", original)
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write")):
            first = self.cli("claim-package", PACKAGE, "--brief", str(self.brief))
            again = self.cli("claim-package", PACKAGE, "--brief", str(self.brief))
        self.assertEqual(first["receipt"], original)
        self.assertEqual(again["receipt"], original)
        card = json.loads((self.root / "workspace/runs/DEMAND-01/demand.json").read_text())
        self.assertEqual(card["package_id"], PACKAGE)
        self.assertEqual(self.cli("--package", PACKAGE, entry=context.main)["receipts"]["claim"], original)
        self.assertFalse((self.root / ".control/harness.sqlite").exists())

    def test_open_package_reservation_rejects_changed_caller_and_machine(self):
        for key in ("lead", "machine", "brief_sha256"):
            self.assignment.pop(key)
        self.assignment["state"] = "open"
        self.write_central()
        first = self.cli("claim-package", PACKAGE)
        self.assertEqual(self.cli("show-package", PACKAGE)["status"], "held")
        self.assertEqual(self.cli("claim-package", PACKAGE)["receipt"], first["receipt"])
        with patch.dict(os.environ, {"CODEX_THREAD_ID": "different-lead"}):
            self.assertIn("different caller", self.cli("claim-package", PACKAGE, expected=1)["message"])
        runtime = json.loads(self.runtime.read_text())
        self.runtime.write_text(json.dumps({**runtime, "workbench_host_id": "different-machine"}))
        self.assertIn("different caller", self.cli("claim-package", PACKAGE, expected=1)["message"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())

    def test_delivery_and_acceptance_bind_the_exact_board_receipt(self):
        self.cli("claim-package", PACKAGE, "--brief", str(self.brief))
        args = ("deliver-package", PACKAGE, "--result-ref", "https://example.invalid/draft",
                "--evidence", str(self.brief), "--stage", "--remaining-scope", "DEMAND-01")
        delivered = self.cli(*args)
        self.assertEqual(self.cli(*args), delivered)
        self.assertEqual(delivered["receipt"]["evidence_sha256"], self.assignment["brief_sha256"])
        board = FilePackageBoard(self.config, self.root, FileDemandAdapter(self.board_path))
        review = board.observed("reviews", delivered["review_id"], "request")
        self.assertEqual(review["delivery_receipt_id"], delivered["receipt"]["receipt_id"])
        decision = {
            "board_id": BOARD, "package_id": PACKAGE, "assignment_revision": 1, "review_id": delivered["review_id"],
            "decided_by": CENTRAL, "action": "accepted", "delivery_receipt_id": "different-receipt",
        }
        self.central["reviews"].append({"review_id": delivered["review_id"], "record_id": "rec-review", "central": decision})
        self.write_central()
        self.assertEqual(self.cli("accept-package", PACKAGE, "--stage", expected=1)["error"], "DemandConflictError")
        decision["delivery_receipt_id"] = delivered["receipt"]["receipt_id"]
        self.write_central()
        accepted = self.cli("accept-package", PACKAGE, "--stage")
        self.assertEqual(accepted["status"], "accepted")
        self.assertEqual(accepted["receipt"], delivered["receipt"])
        self.assertEqual(accepted["decision"], decision)
        self.assertEqual(self.cli("sync", "--package", PACKAGE)["decisions"], [decision])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())

    def test_native_feishu_claim_delivery_and_acceptance(self):
        tables = {name: name for name in ("packages", "demands", "reviews")}
        config = {
            "board_id": BOARD, "central_principals": [CENTRAL], "central_actors": {CENTRAL: PROJECT},
            "central_authority": "protected-fields", "layout": "native", "tables": tables,
            "claim_ack_column": "claim_ack_json",
        }
        self.runtime.write_text(json.dumps({
            "central_board": config, "workbench_host_id": MACHINE, "demand_adapter": "feishu",
        }))
        adapter = FeishuBitableAdapter(app_token="fixture", table_id="demands", transport="api",
                                      app_id="fixture-app", app_secret="fixture-secret")
        rows = {
            "packages": {"published": {"package_id": PACKAGE, "分配状态": ["open"], "领取序号": 1,
                                        "用途": "Provide one unit", "范围项": "DEMAND-01", "验收标准": "Full readback"}},
            "demands": {"demand": {"需求ID": "DEMAND-01", "状态": "open", "标题": "Unit Process"}},
            "reviews": {},
        }

        def read(table, *, filters=()):
            return [(key, fields.copy()) for key, fields in rows[table].items() if not filters or any(
                _unwrap_cell(fields.get(column)) == expected if operator == "=="
                else expected in str(_unwrap_cell(fields.get(column))) for column, operator, expected in filters
            )]

        def create(table, fields, token):
            ordinal = len(rows[table]) + 1
            rows[table][f"record-{ordinal}"] = ({**fields, "领取序号": ordinal} if table == "packages" else fields)

        def update(table, key, fields):
            rows[table][key].update(fields)

        with (patch("demand.create_adapter", return_value=adapter),
              patch.object(adapter, "raw_records", side_effect=read),
              patch.object(adapter, "require_auto_number"),
              patch.object(adapter, "create_fields", side_effect=create) as creates,
              patch.object(adapter, "patch_fields", side_effect=update) as updates):
            self.assertEqual(self.cli("list-packages")["packages"][0]["status"], "open")
            claim = self.cli("claim-package", PACKAGE)
            self.assertEqual(claim["scaffolded_units"], ["DEMAND-01"])
            self.assertEqual(self.cli("claim-package", PACKAGE)["receipt"], claim["receipt"])
            self.assertEqual((creates.call_count, updates.call_count), (1, 1))
            delivered = self.cli("deliver-package", PACKAGE, "--result-ref", "https://example.invalid/complete",
                                 "--evidence", str(self.brief))
            accepted = self.cli("accept-package", PACKAGE, "--comment", "Verified the exact draft")
            self.assertEqual(accepted["decision"]["delivery_receipt_id"], delivered["receipt"]["receipt_id"])
            self.assertEqual(self.cli("accept-package", PACKAGE), accepted)
            self.assertEqual(self.cli("show-package", PACKAGE)["receipts"]["delivery"], delivered["receipt"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())

    def test_central_member_cannot_be_claimed_by_single_card(self):
        failure = self.cli("claim", "DEMAND-01", "--force", expected=1)
        self.assertIn("central Packages", failure["message"])
