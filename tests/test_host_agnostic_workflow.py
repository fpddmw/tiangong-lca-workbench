"""Unit tests verifying host-agnostic execution across Antigravity, Codex, and bare CLI callers."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from demand_adapters.base import DemandConflictError  # noqa: E402
from demand_adapters.package_board import FeishuPackageBoard  # noqa: E402
import central_packages  # noqa: E402
import demand  # noqa: E402
import harness  # noqa: E402
import ledger  # noqa: E402
import worker  # noqa: E402


class FakeBoard:
    id = "board_fixture"

    def __init__(self, pkg_row: dict, demand_rows: list[dict]) -> None:
        self.pkg_row = pkg_row
        self.demand_rows = demand_rows
        self.reservations: dict[str, dict] = {}
        self.events: list[tuple] = []

    def rows(self, table: str, identities=None):
        if table == "packages":
            return [self.pkg_row]
        if table == "demands":
            return self.demand_rows
        return []

    def reservation(self, key: str, proposal=None, anchor=None, snapshot=None):
        if proposal is not None and key not in self.reservations:
            self.reservations[key] = proposal
        return self.reservations.get(key)


class HostAgnosticWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".control").mkdir(parents=True)
        (self.root / "workspace" / "inbox").mkdir(parents=True)
        (self.root / "workspace" / "inbox" / "demands.json").write_text(
            json.dumps(
                {
                    "demands": [
                        {
                            "demand_id": "HOST-U1",
                            "title": "Host-agnostic unit 1",
                            "domain": "chemicals",
                            "priority": "P1",
                            "status": "open",
                            "target_type": "process",
                            "target_ref": "",
                        },
                        {
                            "demand_id": "HOST-U2",
                            "title": "Host-agnostic unit 2",
                            "domain": "chemicals",
                            "priority": "P1",
                            "status": "open",
                            "target_type": "process",
                            "target_ref": "",
                        },
                        {
                            "demand_id": "HOST-U3",
                            "title": "Host-agnostic unit 3",
                            "domain": "chemicals",
                            "priority": "P1",
                            "status": "open",
                            "target_type": "process",
                            "target_ref": "",
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )

    def test_demand_worker_and_harness_under_all_caller_hosts(self) -> None:
        cases = [
            ("HOST-U1", {"ANTIGRAVITY_CONVERSATION_ID": "agy-conv-123456789"}, "antigravity:"),
            ("HOST-U2", {"CODEX_THREAD_ID": "codex-thread-987654321"}, "codex:"),
            ("HOST-U3", {}, "cli:pid-"),
        ]
        for uid, caller_env, expected_prefix in cases:
            with self.subTest(unit_id=uid, caller_env=caller_env):
                with patch.dict(os.environ, caller_env, clear=True):
                    tag = ledger.passive_caller_tag()
                    self.assertTrue(tag.startswith(expected_prefix), f"{tag!r} missing {expected_prefix!r}")

                    for args in (
                        ["--root", str(self.root), "--adapter", "file", "list"],
                        ["--root", str(self.root), "--adapter", "file", "claim", uid, "--assignee", "alice"],
                        ["--root", str(self.root), "--adapter", "file", "summary"],
                    ):
                        buf = io.StringIO()
                        with redirect_stdout(buf):
                            rc = demand.main(args)
                        self.assertEqual(rc, 0)

                    for fn, cli_args in (
                        (worker.main, ["--root", str(self.root), "status", "--json"]),
                        (harness.main, ["--root", str(self.root), "work-capacity"]),
                        (harness.main, ["--root", str(self.root), "work-list"]),
                    ):
                        buf = io.StringIO()
                        with redirect_stdout(buf):
                            rc = fn(cli_args)
                        self.assertEqual(rc, 0)
                        payload = json.loads(buf.getvalue())
                        self.assertIsInstance(payload, dict)

    def test_central_packages_claim_scaffolds_units_without_identity_lock(self) -> None:
        pkg_row = {
            "record_id": "rec-pkg-1",
            "package_id": "PKG-AGY",
            "central": {
                "decided_by": "central_main",
                "package_id": "PKG-AGY",
                "board_id": "board_fixture",
                "assignment_revision": 1,
                "state": "assigned",
                "lead": {"host": "antigravity", "kind": "caller", "id": "agy-123"},
                "purpose": "Package test for Antigravity Lead",
                "required_scope": ["HOST-M1", "HOST-M2"],
                "bundle_expansion_close": {
                    "decided_by": "central_main",
                    "reason": "Sealed after Wave 1",
                    "assignment": {
                        "decided_by": "central_main",
                        "package_id": "PKG-AGY",
                        "board_id": "board_fixture",
                        "assignment_revision": 1,
                        "state": "assigned",
                        "lead": {"host": "antigravity", "kind": "caller", "id": "agy-123"},
                        "purpose": "Package test for Antigravity Lead",
                        "required_scope": ["HOST-M1", "HOST-M2"],
                    },
                },
            },
        }
        demand_rows = [
            {
                "record_id": "rec-d1",
                "需求ID": "HOST-M1",
                "fields": {
                    "标题": "Member 1",
                    "对象类型": "flow",
                    "闭环分类": "TO_BUILD",
                    "交付形态": "Flow + Process",
                    "验收标准": "Complete balance",
                    "文献/数据来源线索": "Report A\nReport B",
                },
            },
            {"record_id": "rec-d2", "需求ID": "HOST-M2", "fields": {"标题": "Member 2"}},
        ]
        board = FakeBoard(pkg_row, demand_rows)
        cfg = {"central_principals": ["central_main"]}

        # Even from a Codex thread or bare shell (different host from pkg lead), claim scaffolds cleanly without identity locks.
        with (
            patch.dict(os.environ, {"CODEX_THREAD_ID": "different-host-session"}, clear=True),
            patch("central_packages.publish_worker"),
        ):
            res = central_packages.claim(self.root, board, cfg, "PKG-AGY", None)

        self.assertEqual(res["status"], "claimed")
        self.assertEqual(res["scaffolded_units"], ["HOST-M1", "HOST-M2"])
        m1_doc = json.loads((self.root / "workspace" / "runs" / "HOST-M1" / "demand.json").read_text(encoding="utf-8"))
        self.assertEqual(m1_doc["deliverable_type"], "Flow + Process")
        self.assertEqual(m1_doc["closure_status"], "TO_BUILD")
        self.assertEqual(m1_doc["acceptance_criteria"], "Complete balance")
        self.assertEqual(m1_doc["source_hints"], ["Report A", "Report B"])
        self.assertTrue((self.root / "workspace" / "runs" / "HOST-M2" / "demand.json").is_file())
        units = {u["unit_id"]: u for u in ledger.list_units(self.root, task_id=res["task_id"])}
        self.assertEqual(set(units.keys()), {"HOST-M1", "HOST-M2"})

        # Package-managed open member card (assignee=None) closes cleanly to draft_for_review, while still blocking cross-owner closes & unassigned single cards!
        board_file = self.root / "workspace" / "inbox" / "demands.json"
        board_doc = json.loads(board_file.read_text(encoding="utf-8"))
        board_doc["demands"].append(
            {
                "demand_id": "HOST-M1",
                "title": "Member 1",
                "domain": "chemicals",
                "priority": "P1",
                "status": "open",
                "target_type": "flow",
                "target_ref": "",
                "package_id": "PKG-AGY",
            }
        )
        board_file.write_text(json.dumps(board_doc), encoding="utf-8")

        close_buf = io.StringIO()
        with redirect_stdout(close_buf):
            rc_close = demand.main(
                [
                    "--root", str(self.root),
                    "--adapter", "file",
                    "close", "HOST-M1",
                    "--status", "draft_for_review",
                    "--result-ref", "11111111-1111-4111-8111-111111111111@01.01.000",
                    "--assignee", "alice",
                    "--summary", "Package member draft saved",
                ]
            )
        self.assertEqual(rc_close, 0)
        self.assertEqual(json.loads(close_buf.getvalue())["demand"]["status"], "draft_for_review")

        # Ordinary non-package open single card still rejects unassigned close.
        err_buf = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err_buf):
            rc_bad = demand.main(
                [
                    "--root", str(self.root),
                    "--adapter", "file",
                    "close", "HOST-U1",
                    "--status", "draft_for_review",
                    "--result-ref", "22222222-2222-4222-8222-222222222222@01.01.000",
                    "--assignee", "alice",
                    "--summary", "Should fail for unclaimed single card",
                ]
            )
        self.assertEqual(rc_bad, 1)
        self.assertEqual(json.loads(err_buf.getvalue())["error"], "DemandConflictError")

    def test_central_packages_native_columns_idempotent_receipts_and_scoping(self) -> None:
        import types

        # 1. worker_event idempotently reuses exact receipt_id & recorded_at on retry.
        pkg_row = {
            "record_id": "rec-pkg-native",
            "package_id": "PKG-NAT",
            "fields": {},
            "central": {
                "decided_by": "ou_central",
                "package_id": "PKG-NAT",
                "board_id": "board_fixture",
                "assignment_revision": 2,
                "state": "assigned",
                "required_scope": ["D-01", "D-02"],
                "allow_bundle_expansion": False,
                "work_bundle": "wb-1",
                "brief_sha256": "deadbeef" * 8,
            },
        }
        demand_rows = [
            {
                "record_id": "rec-d1",
                "需求ID": "D-01",
                "fields": {"需求ID": "D-01", "标题": "Unit 1", "目标UUID@版本": "11111111-1111-4111-8111-111111111111@01.01.000", "状态": "open"},
                "central": None,
                "member": None,
            },
            {
                "record_id": "rec-d2",
                "需求ID": "D-02",
                "fields": {"需求ID": "D-02", "标题": "Unit 2", "状态": "open"},
                "central": None,
                "member": None,
            },
            {
                "record_id": "rec-other",
                "需求ID": "D-OTHER",
                "fields": {"需求ID": "D-OTHER", "标题": "Unrelated bundle card", "工作包分组": "wb-1", "状态": "open"},
                "central": None,
                "member": None,
            },
        ]

        class FakeAdapter:
            def __init__(self):
                self.patched: list[tuple[str, str, dict]] = []

            def _resolve_transport(self):
                return "api"

            def patch_fields(self, table_id, record_id, cols):
                self.patched.append((table_id, record_id, cols))
                for r in demand_rows:
                    if r["record_id"] == record_id:
                        r["fields"].update(cols)
                        if "coordination_json" in cols:
                            r["central"] = json.loads(cols["coordination_json"])

        fake_adapter = FakeAdapter()
        board = FeishuPackageBoard.__new__(FeishuPackageBoard)
        board.id = "board_fixture"
        board.source = "feishu:board_fixture"
        board.native = True
        board.tables = {"packages": "tbl_p", "demands": "tbl_d", "reviews": "tbl_r"}
        board.adapter = fake_adapter
        board.authority = "protected-fields"
        board.publication_source = "native-board"
        board.claim_ack_column = "claim_ack_json"
        board.rows = lambda table, identities=None: (  # type: ignore[assignment]
            [pkg_row]
            if table == "packages"
            else [r for r in demand_rows if identities is None or r["需求ID"] in identities]
        )
        cfg = {"central_principals": ["ou_central"]}
        ident = central_packages.task_id(board.id, "PKG-NAT")
        ev1 = central_packages.worker_event(self.root, board, ident, pkg_row["central"], "heartbeat", {"observed_at": "2026-12-05T00:00:00+00:00"})
        ev2 = central_packages.worker_event(self.root, board, ident, pkg_row["central"], "heartbeat", {"observed_at": "2026-12-05T00:00:00+00:00"})
        self.assertEqual(ev1, ev2)
        self.assertIn("client_token", ev1)

        # 2. claim-package checks brief sha256 BEFORE reserving open package, and does NOT over-pull D-OTHER.
        bad_brief = self.root / "workspace" / "inbox" / "bad-brief.md"
        bad_brief.write_text("wrong content\n", encoding="utf-8")
        with patch("central_packages.publish_worker"):
            with self.assertRaisesRegex(DemandConflictError, "brief sha256"):
                central_packages.claim(self.root, board, cfg, "PKG-NAT", bad_brief)
            members = central_packages._collect_package_members(board, "PKG-NAT", pkg_row["central"])
        self.assertEqual([m["demand_id"] for m in members], ["D-01", "D-02"])

        # 3. bind-package-demands writes native 调度人 & 共享对象UUID and reads back cleanly.
        res_bind = central_packages.bind_demands(self.root, board, cfg, "PKG-NAT", ["D-01", "D-02"], principal="ou_central")
        self.assertEqual(len(res_bind["members"]), 2)
        first_patch = fake_adapter.patched[0][2]
        self.assertEqual(first_patch["调度人"], [{"id": "ou_central"}])
        self.assertEqual(first_patch["共享对象UUID"], "11111111-1111-4111-8111-111111111111")

        # 4. expand-package enforces allow_bundle_expansion=False, and stage delivery / review-request carry required fields.
        with self.assertRaisesRegex(DemandConflictError, "allow_bundle_expansion disabled"):
            central_packages.expand(self.root, board, cfg, "PKG-NAT", types.SimpleNamespace(demand=["D-OTHER"], new=None))

        ev_file = self.root / "workspace" / "inbox" / "stage.md"
        ev_file.write_text("Stage delivery evidence.\n", encoding="utf-8")
        published_events: list[tuple] = []
        with patch("central_packages.publish_worker", side_effect=lambda *a: published_events.append(a)):
            stage_res = central_packages.submit_package_event(
                self.root,
                board,
                cfg,
                "PKG-NAT",
                types.SimpleNamespace(
                    result_ref="https://example.invalid/stage",
                    evidence=ev_file,
                    summary="Stage 1",
                    stage=True,
                    remaining_scope=["D-02"],
                    pending_dependency=["Waiting S2"],
                ),
                kind="stage_delivery",
            )
            req_res = central_packages.submit_package_event(
                self.root,
                board,
                cfg,
                "PKG-NAT",
                types.SimpleNamespace(
                    review_id="REV-PKG-01",
                    question="Approve expansion?",
                    basis_ref="https://example.invalid/basis",
                    proposed_plan=None,
                    proposed_plan_ref=None,
                    plan_revision=2,
                ),
                kind="request",
            )
        self.assertEqual(stage_res["receipt"]["remaining_scope"], ["D-02"])
        self.assertEqual(stage_res["receipt"]["pending_dependencies"], ["Waiting S2"])
        self.assertEqual(req_res["receipt"]["plan_revision"], 2)


if __name__ == "__main__":
    unittest.main()
