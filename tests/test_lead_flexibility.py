"""Tests for DSH default effort, overlay flow sign-off, and auditable lead overrides."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import central_packages
import demand as demand_cli
from demand_adapters.base import DemandConflictError
from demand_adapters.package_board import guard_legacy_demand
import dsh_capacity as capacity
import execution_lease
import harness as harness_cli
import harness_tasks as tasks
from review_fixtures import FLOW_ID, VERSION
import setup_local
import test_agent_runtime as fixture
from test_write_authority import WriteAuthorityTests, flow_type


ROOT = Path(__file__).resolve().parent.parent


class LeadFlexibilityAndProfileTests(unittest.TestCase):
    def test_dsh_default_profiles_use_high_and_dsh_max_preserved(self):
        for rel, roles in (
            (".control/profiles/dsh.json", ("executor", "scientific_reviewer")),
            (".control/profiles/devin-swe2-dsh.json", ("scientific_reviewer",)),
            (".control/profiles/devin-swe21-dsh.json", ("scientific_reviewer",)),
        ):
            spec = json.loads((ROOT / rel).read_text(encoding="utf-8"))
            for role in roles:
                self.assertEqual(spec["roles"][role]["effort"], "high", rel)

        dsh = json.loads((ROOT / ".control/profiles/dsh.json").read_text(encoding="utf-8"))
        dsh_max = json.loads((ROOT / ".control/profiles/dsh-max.json").read_text(encoding="utf-8"))
        self.assertEqual(dsh_max["roles"]["executor"]["effort"], "max")
        self.assertEqual(dsh_max["roles"]["scientific_reviewer"]["effort"], "max")
        self.assertEqual(dsh_max["roles"]["executor"]["native_policy"], dsh["roles"]["executor"]["native_policy"])
        self.assertEqual(
            dsh_max["roles"]["scientific_reviewer"]["native_policy"],
            dsh["roles"]["scientific_reviewer"]["native_policy"],
        )

    def test_overlay_provisional_verify_flow_force_rebind_and_redlines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overlay = root / "overlay.jsonl"
            env = {
                "DEMAND_ASSIGNEE": "xiaoxue",
                "TIANGONG_FLOW_OVERLAY_PATH": str(overlay),
            }
            fk_bad = "bc47862e-1111-4111-8111-111111111111@01.01.000"
            fk_good = "6be4b033-2222-4222-8222-222222222222@01.01.000"

            def run_cli(*argv: str) -> dict:
                buf = io.StringIO()
                with patch.dict(os.environ, env, clear=False), redirect_stdout(buf):
                    rc = demand_cli.main(["--root", str(root), *argv])
                self.assertEqual(rc, 0)
                return json.loads(buf.getvalue())

            reg = run_cli(
                "register-flow",
                "--canonical-id",
                "cf_dry_natural_gas",
                "--flow-key",
                fk_bad,
                "--unit",
                "kg",
                "--demand-id",
                "D-GAS-01",
            )
            self.assertEqual(reg["entry"]["review_status"], "provisional")

            prov = run_cli("list-overlay", "--review-status", "provisional")
            self.assertEqual(prov["count"], 1)
            verified_empty = run_cli("list-overlay", "--review-status", "lead_verified")
            self.assertEqual(verified_empty["count"], 0)

            with patch.dict(os.environ, env, clear=False):
                rc = demand_cli.main(
                    [
                        "--root",
                        str(root),
                        "register-flow",
                        "--canonical-id",
                        "cf_dry_natural_gas",
                        "--flow-key",
                        fk_good,
                        "--unit",
                        "kg",
                        "--demand-id",
                        "D-GAS-01",
                    ]
                )
            self.assertEqual(rc, 1)

            rebound = run_cli(
                "register-flow",
                "--canonical-id",
                "cf_dry_natural_gas",
                "--flow-key",
                fk_good,
                "--unit",
                "kg",
                "--demand-id",
                "D-GAS-01",
                "--force",
                "--review-status",
                "lead_verified",
                "--verified-by",
                "ouyang_lead",
                "--allow-foreign-assignee",
                "--override-reason",
                "Fix coproduct hydrogen trap",
            )
            self.assertEqual(rebound["entry"]["flow_key"], fk_good)
            self.assertEqual(rebound["entry"]["previous_flow_key"], fk_bad)
            self.assertEqual(rebound["entry"]["override_reason"], "Fix coproduct hydrogen trap")
            self.assertEqual(rebound["entry"]["review_status"], "lead_verified")
            self.assertEqual(rebound["entry"]["verified_by"], "ouyang_lead")

            run_cli(
                "register-flow",
                "--canonical-id",
                "cf_steam",
                "--flow-key",
                "aaaa1111-3333-4333-8333-333333333333@01.01.000",
                "--unit",
                "kg",
                "--demand-id",
                "D-STM-01",
            )
            signed = run_cli(
                "verify-flow",
                "--canonical-id",
                "cf_steam",
                "--verified-by",
                "ouyang_lead",
                "--allow-foreign-assignee",
                "--note",
                "Confirmed utility boundary",
            )
            self.assertEqual(signed["entry"]["review_status"], "lead_verified")
            self.assertEqual(signed["entry"]["verification_note"], "Confirmed utility boundary")
            self.assertEqual(run_cli("list-overlay", "--review-status", "lead_verified")["count"], 2)

            # Hard redlines stay non-overridable even with --force and --review-status lead_verified.
            for redline_key in (
                "77777777-4444-4444-8444-444444444444@00.01.000",
                "31fba8ef-0000-0000-0000-000000000000@01.01.000",
            ):
                with patch.dict(os.environ, env, clear=False):
                    rc = demand_cli.main(
                        [
                            "--root",
                            str(root),
                            "register-flow",
                            "--canonical-id",
                            "cf_redline",
                            "--flow-key",
                            redline_key,
                            "--unit",
                            "kg",
                            "--demand-id",
                            "D-RED-01",
                            "--force",
                            "--review-status",
                            "lead_verified",
                        ]
                    )
                self.assertEqual(rc, 1)

    def test_guard_legacy_demand_override_requires_reason_and_returns_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = root / ".control"
            ctrl.mkdir(parents=True)
            cfg_file = ctrl / "runtime.json"
            cfg_data = {"central_board": {"packages_table": "tblp", "demands_table": "tbld"}}
            cfg_file.write_text(json.dumps(cfg_data), encoding="utf-8")
            mock_board = SimpleNamespace(
                rows=lambda table: [
                    {"需求ID": "D-A", "record_id": "rec1", "fields": {"需求ID": "D-A", "工作包分组": "G1"}, "central": {"package_id": "PKG-1"}}
                ]
                if table == "demands"
                else []
            )
            with patch("demand_adapters.package_board.runtime_config_path", return_value=cfg_file), \
                 patch("demand_adapters.package_board.load_runtime_config", return_value=(cfg_data, cfg_file)), \
                 patch("demand_adapters.package_board.open_package_board", return_value=(mock_board, {})):
                with self.assertRaises(DemandConflictError):
                    guard_legacy_demand(root, None, "D-A", "claim")
                with self.assertRaises(ValueError):
                    guard_legacy_demand(root, None, "D-A", "claim", allow_package_override=True, override_reason="   ")
                audit = guard_legacy_demand(
                    root,
                    None,
                    "D-A",
                    "claim",
                    allow_package_override=True,
                    override_reason="Urgent single-card utility hotfix",
                )
            self.assertEqual(
                audit,
                {
                    "overridden": True,
                    "operation": "claim",
                    "demand_id": "D-A",
                    "reason": "Urgent single-card utility hotfix",
                    "guard_reason": "This demand belongs to the central Packages workflow. Use its original package.",
                },
            )

    def test_central_bound_task_work_revise_allows_audited_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".control").mkdir(parents=True)
            notes = root / "workspace" / "notes"
            notes.mkdir(parents=True)
            auth = notes / "auth.md"
            auth.write_text("Authorize scenario task", encoding="utf-8")
            brief = notes / "brief.md"
            brief.write_text("Initial scope brief", encoding="utf-8")
            plan2 = notes / "plan2.md"
            plan2.write_text("Updated scope brief from Feishu", encoding="utf-8")
            task_id = "central-package:task-c"

            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-init", "--authorization", str(auth), "--role", "task_lead"])
                harness_cli.main(["--root", str(root), "work-create", "--brief", str(brief), "--id", task_id])
                task = tasks._read_one(root, "work_tasks", task_id)
                base_sha = task["plan_ref"]["sha256"]
                with tasks.transaction(root) as c:
                    trow = tasks._row(c, "work_tasks", task_id)
                    tasks._event(c, trow, central_packages.BINDING, tasks.verified_actor(root), {
                        "package_id": "PKG-99",
                        "record_id": "rec-pkg",
                        "board_id": "board-1",
                        "source_key": "src-1",
                        "machine": "host-1",
                        "assignment_revision": 1,
                        "lead": "lead",
                        "assignment_ref": task["plan_ref"],
                    })

                with self.assertRaises(tasks.WorkConflict) as ctx:
                    harness_cli.main(
                        [
                            "--root",
                            str(root),
                            "work-revise",
                            "--task",
                            task_id,
                            "--note",
                            str(plan2),
                            "--base-sha256",
                            base_sha,
                            "--reason",
                            "Split scope",
                            "--required-scope",
                            "S2",
                        ]
                    )
                self.assertEqual(ctx.exception.code, "central_scope_change_required")

                buf = io.StringIO()
                with redirect_stdout(buf):
                    harness_cli.main(
                        [
                            "--root",
                            str(root),
                            "work-revise",
                            "--task",
                            task_id,
                            "--note",
                            str(plan2),
                            "--base-sha256",
                            base_sha,
                            "--reason",
                            "Split scope",
                            "--required-scope",
                            "S2",
                            "--override-reason",
                            "Reslice multi-scenario package directly from Feishu rows",
                        ]
                    )
                revised = json.loads(buf.getvalue())
                self.assertEqual(revised["required_scope"], ["S2"])
                with closing(tasks._connect(root, True)) as c:
                    row = c.execute(
                        "SELECT payload_json FROM work_task_events WHERE task_id=? AND kind='revise' ORDER BY id DESC LIMIT 1",
                        (task_id,),
                    ).fetchone()
                    ev = json.loads(row[0])
                self.assertEqual(ev["lead_override_reason"], "Reslice multi-scenario package directly from Feishu rows")
                self.assertEqual(ev["overridden_checks"], ["central_scope_change_required"])

    def test_devin_max_concurrency_caps_host_limits_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ctrl = root / ".control"
            ctrl.mkdir(parents=True)
            auth = root / "auth.md"
            auth.write_text("Authorize host capacity test", encoding="utf-8")
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-init", "--authorization", str(auth), "--role", "task_lead"])
            local = ctrl / "runtime.local.json"

            with patch("dsh_capacity._processes", return_value={}):
                self.assertEqual(capacity.snapshot(root, capacity.DEVIN)["limits"], capacity.LIMITS)

            execution_lease.atomic_json(local, {capacity.DEVIN_CAP_CONFIG: None})
            with patch("dsh_capacity._processes", return_value={}):
                self.assertEqual(capacity.snapshot(root, capacity.DEVIN)["limits"], capacity.LIMITS)

            execution_lease.atomic_json(local, {capacity.DEVIN_CAP_CONFIG: 2})
            with patch("dsh_capacity._processes", return_value={}):
                devin_view = capacity.snapshot(root, capacity.DEVIN)
                dsh_view = capacity.snapshot(root, capacity.DSH)
            self.assertEqual(devin_view["limits"], {"author": 2, "review": 2, "total": 2})
            self.assertEqual(dsh_view["limits"], capacity.LIMITS)
            self.assertEqual(
                capacity._resource_gate(
                    {"kind": "author", "provider": None},
                    {"author": 2, "review": 0, "total": 2},
                    [],
                    {},
                    host_cap=devin_view["limits"],
                ),
                "workspace_total_capacity",
            )

            execution_lease.atomic_json(local, {capacity.DEVIN_CAP_CONFIG: 8})
            with patch("dsh_capacity._processes", return_value={}):
                devin_eight = capacity.snapshot(root, capacity.DEVIN)
            self.assertEqual(devin_eight["limits"], {"author": 6, "review": 6, "total": 8})

            for bad_value in (0, -1, 13, 2.0, "2", False, {}):
                with self.subTest(bad_value=bad_value):
                    execution_lease.atomic_json(local, {capacity.DEVIN_CAP_CONFIG: bad_value})
                    with self.assertRaisesRegex(ValueError, capacity.DEVIN_CAP_CONFIG):
                        capacity.snapshot(root, capacity.DEVIN)
                    self.assertEqual(setup_local._check_runtime(root)["status"], "invalid")
                    with patch("dsh_capacity._processes", return_value={}):
                        self.assertEqual(capacity.snapshot(root, capacity.DSH)["limits"], capacity.LIMITS)


class WriteAuthorityOverrideTests(WriteAuthorityTests):
    def test_workflow_override_unblocks_order_and_endpoint_but_keeps_redlines(self):
        import harness_scope

        body = {
            "sourceDataSet": {
                "sourceInformation": {"dataSetInformation": {"common:UUID": FLOW_ID}},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": VERSION}},
            }
        }
        with tasks.transaction(self.root) as c:
            harness_scope.set_contract(
                c,
                self.root,
                "request",
                "request",
                {
                    "purpose": "Hotfix source dataset",
                    "endpoint": "evidence",
                    "authority_refs": [self.evidence],
                },
                self.evidence,
                self.actor,
            )

        blocked = self.public(self.request(body, "blocked-by-endpoint"), kind="source")
        self.assertEqual(json.loads(blocked.stderr)["status"], "read_only_assignment")

        harness_cli.main(
            [
                "--root",
                str(self.root),
                "work-decision-record",
                "--override",
                "allow_direct_draft",
                "--task",
                "task",
                "--reason",
                "Lead approves direct draft for urgent hotfix",
            ]
        )
        direct_admitted = self.public(self.request(body, "admitted-direct-draft"), kind="source")
        self.assertEqual(direct_admitted.returncode, 0, direct_admitted.stderr)

        with tasks.transaction(self.root) as c:
            harness_scope.set_contract(
                c,
                self.root,
                "request",
                "request",
                {
                    "purpose": "Hotfix source dataset",
                    "endpoint": "saved_draft",
                    "review_order": "review_before_draft",
                    "authority_refs": [self.evidence],
                },
                self.evidence,
                self.actor,
            )
        blocked_review = self.public(self.request(body, "blocked-by-review"), kind="source")
        self.assertEqual(json.loads(blocked_review.stderr)["status"], "independent_review_required")

        harness_cli.main(
            [
                "--root",
                str(self.root),
                "work-decision-record",
                "--override",
                "waive_review_before_draft",
                "--task",
                "task",
                "--package",
                "request",
                "--reason",
                "Lead reviewed utility binding directly; skip pre-draft review",
            ]
        )
        admitted = self.public(self.request(body, "admitted-with-overrides"), kind="source")
        self.assertEqual(admitted.returncode, 0, admitted.stderr)
        self.assertEqual(
            [row["intent"]["requestId"] for row in self.sent()],
            ["admitted-direct-draft", "admitted-with-overrides"],
        )

        # Hard redline 1: Elementary flow / delete STILL requires explicit DATASET_WRITE_GRANT.
        elem_blocked = self.public(self.request(flow_type("Elementary flow"), "elem-no-grant"), kind="flow")
        self.assertEqual(json.loads(elem_blocked.stderr)["status"], "authorization_required")
        self.assertEqual(len(self.sent()), 2)

        # Hard redline 2: Independent scientific reviewer remains strictly read-only.
        with tasks.transaction(self.root) as c:
            c.execute("UPDATE work_requests SET independent=1 WHERE id='request'")
        rev_blocked = self.public(self.request(body, "reviewer-never-writes"), kind="source")
        self.assertEqual(json.loads(rev_blocked.stderr)["status"], "read_only_assignment")
        self.assertEqual(len(self.sent()), 2)


if __name__ == "__main__":
    unittest.main()
