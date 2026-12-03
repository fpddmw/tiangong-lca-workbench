"""Tests for DSH default effort, overlay flow sign-off, and auditable lead overrides."""
from contextlib import closing, redirect_stdout
from hashlib import sha256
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
from demand_adapters import FileDemandAdapter
from demand_adapters.base import DemandConflictError
from demand_adapters.package_board import guard_legacy_demand
import dsh_capacity as capacity
import execution_lease
import harness as harness_cli
import harness_tasks as tasks
from review_fixtures import FLOW_ID, VERSION
import setup_local
from task_ledger import decisions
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

    def test_guard_legacy_demand_records_operator_and_blocks_managed_worker_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctrl = root / ".control"
            ctrl.mkdir(parents=True)
            notes = root / "workspace" / "notes"
            notes.mkdir(parents=True)
            auth = notes / "auth.md"
            auth.write_text("Authorize roles", encoding="utf-8")
            cfg_file = ctrl / "runtime.json"
            cfg_data = {"central_board": {"packages_table": "tblp", "demands_table": "tbld"}}
            cfg_file.write_text(json.dumps(cfg_data), encoding="utf-8")

            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-init", "--authorization", str(auth), "--role", "task_lead"])
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "exec-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-enroll", "--authorization", str(auth), "--role", "executor"])
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-thread"}, clear=False):
                lead_actor = {"host": "codex", "kind": "thread", "id": "lead-thread", "instance": "lead-thread", "cwd": str(root)}
                ref = {"path": str(auth), "sha256": sha256(auth.read_bytes()).hexdigest()}
                tasks.mutate(root, "create", lead_actor, {
                    "id": "t-guard", "owner_actor": lead_actor, "sponsor_actor": lead_actor,
                    "original_ref": ref, "plan_ref": ref, "summary": "Guard test",
                })
                with tasks.transaction(root) as c:
                    worker_actor = {"host": "codex", "kind": "thread", "id": "run-worker-thread", "instance": "run-worker-thread", "cwd": str(root)}
                    c.execute(
                        """INSERT INTO work_requests (id,task_id,kind,sender_actor,recipient_actor,recipient_role,
                           input_ref_json,summary,plan_revision,required_scope_json,independent,requires_review,authors_json,created_at)
                           VALUES ('req-w','t-guard','plan',?,?,'executor',?,'Run worker',1,'["S1"]',0,0,'[]','2026-12-01T00:00:00Z')""",
                        (tasks.actor_key(lead_actor), tasks.actor_key(worker_actor), tasks._json(ref)),
                    )
                    c.execute(
                        """INSERT INTO work_runs (id,request_id,dispatcher_actor,plan_revision,task_revision,
                           config_ref_json,input_refs_json,target_host,operation,outcome,native_identity_json,stop_requested,created_at,updated_at)
                           VALUES ('run-w','req-w',?,1,1,?,'[]','codex','execute','active',?,0,'2026-12-01T00:00:00Z','2026-12-01T00:00:00Z')""",
                        (tasks.actor_key(lead_actor), tasks._json(ref), tasks._json(worker_actor)),
                    )

            mock_board = SimpleNamespace(
                rows=lambda table: [
                    {"需求ID": "D-A", "record_id": "rec1", "fields": {"需求ID": "D-A"}, "central": {"package_id": "PKG-1"}}
                ]
                if table == "demands"
                else []
            )
            clean_env = {k: v for k, v in os.environ.items() if k not in ("CODEX_THREAD_ID", "CLAUDE_SESSION_ID", "DSH_SESSION_ID", "DSH_SHELL")}
            with patch("demand_adapters.package_board.runtime_config_path", return_value=cfg_file), \
                 patch("demand_adapters.package_board.load_runtime_config", return_value=(cfg_data, cfg_file)), \
                 patch("demand_adapters.package_board.open_package_board", return_value=(mock_board, {})):
                for blocked_thread in ("exec-thread", "run-worker-thread"):
                    with patch.dict(os.environ, {**clean_env, "CODEX_THREAD_ID": blocked_thread}, clear=True):
                        with self.assertRaisesRegex(DemandConflictError, "Managed executor/scientific_reviewer"):
                            guard_legacy_demand(
                                root, None, "D-A", "claim",
                                allow_package_override=True, override_reason="Worker bypass", operator="worker",
                            )
                with patch.dict(os.environ, {**clean_env, "CODEX_THREAD_ID": "lead-thread"}, clear=True):
                    lead_audit = guard_legacy_demand(
                        root, None, "D-A", "claim",
                        allow_package_override=True, override_reason="Lead hotfix", operator="huimin",
                    )
                self.assertEqual(lead_audit["operator"], "huimin")
                self.assertIn("recorded_at", lead_audit)
                with patch.dict(os.environ, clean_env, clear=True):
                    human_audit = guard_legacy_demand(
                        root, None, "D-A", "close",
                        allow_package_override=True, override_reason="Human terminal hotfix", operator="huimin",
                    )
                self.assertEqual(human_audit["operator"], "huimin")
                self.assertEqual(human_audit["operation"], "close")

    def test_demand_cli_package_override_persists_to_demand_json_and_outcome_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".control").mkdir(parents=True)
            (root / "workspace" / "inbox").mkdir(parents=True)
            cfg_file = root / ".control" / "runtime.json"
            cfg_data = {"central_board": {"packages_table": "tblp", "demands_table": "tbld"}}
            cfg_file.write_text(json.dumps(cfg_data), encoding="utf-8")
            board_path = root / "workspace" / "inbox" / "demands.json"
            adapter = FileDemandAdapter(board_path)
            adapter.upsert_demands([
                {
                    "demand_id": "D-HOT-1",
                    "title": "Hotfix single card",
                    "domain": "long-tail",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "process",
                    "target_ref": "TO_CREATE_IN_DW:cf_hot",
                }
            ])
            mock_board = SimpleNamespace(
                rows=lambda table: [
                    {"需求ID": "D-HOT-1", "record_id": "rec1", "fields": {"需求ID": "D-HOT-1"}, "central": {"package_id": "PKG-9"}}
                ]
                if table == "demands"
                else []
            )
            clean_env = {k: v for k, v in os.environ.items() if k not in ("CODEX_THREAD_ID", "CLAUDE_SESSION_ID", "DSH_SESSION_ID", "DSH_SHELL")}

            def run_demand(*argv: str) -> dict:
                buf = io.StringIO()
                with patch.dict(os.environ, {**clean_env, "DEMAND_ASSIGNEE": "huimin"}, clear=True), \
                     redirect_stdout(buf):
                    rc = demand_cli.main(["--root", str(root), "--adapter", "file", "--board", str(board_path), *argv])
                self.assertEqual(rc, 0)
                return json.loads(buf.getvalue())

            with patch("demand_adapters.package_board.runtime_config_path", return_value=cfg_file), \
                 patch("demand_adapters.package_board.load_runtime_config", return_value=(cfg_data, cfg_file)), \
                 patch("demand_adapters.package_board.open_package_board", return_value=(mock_board, {})):
                claimed = run_demand(
                    "claim", "D-HOT-1", "--allow-package-override", "--override-reason", "Hotfix claim"
                )
                self.assertEqual(claimed["package_override"]["reason"], "Hotfix claim")
                demand_json = json.loads((root / "workspace" / "runs" / "D-HOT-1" / "demand.json").read_text(encoding="utf-8"))
                self.assertEqual(demand_json["package_override"]["operation"], "claim")
                self.assertEqual(len(demand_json["package_overrides"]), 1)

                hb = run_demand(
                    "heartbeat", "D-HOT-1", "--allow-package-override", "--override-reason", "Extend hotfix"
                )
                self.assertEqual(hb["package_override"]["operation"], "heartbeat")
                demand_json = json.loads((root / "workspace" / "runs" / "D-HOT-1" / "demand.json").read_text(encoding="utf-8"))
                self.assertEqual(demand_json["package_override"]["reason"], "Extend hotfix")
                self.assertEqual([item["operation"] for item in demand_json["package_overrides"]], ["claim", "heartbeat"])

                closed = run_demand(
                    "close", "D-HOT-1",
                    "--status", "draft_for_review",
                    "--summary", "Hotfix saved",
                    "--result-ref", "11111111-1111-1111-1111-111111111111@01.01.000",
                    "--allow-package-override",
                    "--override-reason", "Hotfix close",
                )
                self.assertEqual(closed["package_override"]["operation"], "close")
                archived = root / "workspace" / "archive" / "draft-saved" / "D-HOT-1"
                outcome = json.loads((archived / "OUTCOME.json").read_text(encoding="utf-8"))
                self.assertEqual(outcome["package_override"]["reason"], "Hotfix close")
                self.assertEqual(outcome["package_override"]["operator"], "huimin")
                receipt = json.loads((archived / ".outcomes" / f"{outcome['receipt_id']}.json").read_text(encoding="utf-8"))
                self.assertEqual(receipt["package_override"], outcome["package_override"])

    def test_central_override_blocks_other_task_lead_allows_global_main_and_flags_sync(self):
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
            plan2.write_text("Updated scope brief from global main", encoding="utf-8")
            task_id = "central-package:task-c2"

            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-owner"}, clear=False):
                harness_cli.main(["--root", str(root), "work-init", "--authorization", str(auth), "--role", "task_lead"])
                harness_cli.main(["--root", str(root), "work-create", "--brief", str(brief), "--id", task_id])
                task = tasks._read_one(root, "work_tasks", task_id)
                base_sha = task["plan_ref"]["sha256"]
                with tasks.transaction(root) as c:
                    trow = tasks._row(c, "work_tasks", task_id)
                    tasks._event(c, trow, central_packages.BINDING, tasks.verified_actor(root), {
                        "package_id": "PKG-100",
                        "record_id": "rec-pkg",
                        "board_id": "board-1",
                        "source_key": "src-1",
                        "machine": "host-1",
                        "assignment_revision": 1,
                        "lead": "lead",
                        "assignment_ref": task["plan_ref"],
                    })
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "other-lead"}, clear=False):
                harness_cli.main(["--root", str(root), "work-enroll", "--authorization", str(auth), "--role", "task_lead"])
                with self.assertRaises(tasks.WorkConflict) as ctx:
                    harness_cli.main([
                        "--root", str(root), "work-revise", "--task", task_id,
                        "--note", str(plan2), "--base-sha256", base_sha,
                        "--reason", "Other lead takeover", "--override-reason", "Should be rejected",
                    ])
                self.assertEqual(ctx.exception.code, "central_package_owner_required")

            with patch.dict(os.environ, {"CODEX_THREAD_ID": "global-main-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-enroll", "--authorization", str(auth), "--role", "global_main"])
                buf = io.StringIO()
                with redirect_stdout(buf):
                    harness_cli.main([
                        "--root", str(root), "work-revise", "--task", task_id,
                        "--note", str(plan2), "--base-sha256", base_sha,
                        "--reason", "Global main reslice", "--required-scope", "S2",
                        "--override-reason", "Global coordinator resliced scope",
                    ])
                revised = json.loads(buf.getvalue())
                self.assertEqual(revised["required_scope"], ["S2"])
                with closing(tasks._connect(root, True)) as c:
                    row = c.execute(
                        "SELECT payload_json FROM work_task_events WHERE task_id=? AND kind='revise' ORDER BY id DESC LIMIT 1",
                        (task_id,),
                    ).fetchone()
                    ev = json.loads(row[0])
                self.assertEqual(ev["overridden_checks"], ["central_package_owner_required", "central_scope_change_required"])
                self.assertTrue(ev["central_board_sync_required"])

    def test_decisions_non_conflict_waiver_only_applies_to_workflow_override_subject(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".control").mkdir(parents=True)
            notes = root / "workspace" / "notes"
            notes.mkdir(parents=True)
            auth = notes / "auth.md"
            auth.write_text("Authorize decision test", encoding="utf-8")
            brief = notes / "brief.md"
            brief.write_text("Brief", encoding="utf-8")

            with patch.dict(os.environ, {"CODEX_THREAD_ID": "lead-thread"}, clear=False):
                harness_cli.main(["--root", str(root), "work-init", "--authorization", str(auth), "--role", "task_lead"])
                harness_cli.main(["--root", str(root), "work-create", "--brief", str(brief), "--id", "task-d"])
                decisions.record_override(root, "task-d", "allow_direct_draft", "Reason 1")
                decisions.record_override(root, "task-d", "waive_review_before_draft", "Reason 2")
                resolved_override = decisions.resolve(root, {"task": "task-d"}, subject=decisions.WORKFLOW_OVERRIDE)
                self.assertEqual(resolved_override["subjects"][0]["status"], "applicable")
                self.assertEqual(len(resolved_override["subjects"][0]["decisions"]), 2)

                ref_src = {"path": str(auth), "sha256": sha256(auth.read_bytes()).hexdigest(), "locator": "file", "decided_by": "codex:thread:lead-thread"}
                for idx, stmt in enumerate(("allow_direct_draft", "waive_review_before_draft")):
                    decisions.add(root, {
                        "id": f"decision:custom-{idx}",
                        "scope": {"task": "task-d"},
                        "subject": "custom.policy",
                        "statement": stmt,
                        "source_ref": ref_src,
                    })
                resolved_custom = decisions.resolve(root, {"task": "task-d"}, subject="custom.policy")
                self.assertEqual(resolved_custom["subjects"][0]["status"], "conflict")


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


class LeadDraftCeilingAndNudgeTests(unittest.TestCase):
    def test_direct_workbench_review_writes_require_managed_entry_for_each_role(self):
        import env_run
        import launch
        from tiangong_cli_tool import execute

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'installation').mkdir()
            cli = root / 'installation/native.js'
            (cli.parent / 'toolchain.json').write_text(json.dumps({'cli':{'path':str(cli.relative_to(root))}}))
            for action in ('submit', 'resubmit'):
                for command in (['tiangong-lca'], [str(cli)], ['node', str(cli)]):
                    with self.assertRaisesRegex(ValueError, 'Use work-submit-batch'):
                        env_run.check_public_cli_command(root, [*command, 'review', action])
                    env_run.check_public_cli_command(root, [*command, 'review', action, '--dry-run'])
                for role in ('editor', 'manager', 'research'):
                    argv = ['review', action, '--input', 'exact.json']
                    with self.subTest(role=role, action=action), patch.object(launch, 'ROOT', root), patch(
                            'sys.argv', ['launch.py', '--role', role, 'cli', '--', *argv]), patch.object(
                            launch, 'prepare_tool') as prepare:
                        with self.assertRaisesRegex(ValueError, 'Use work-submit-batch'):
                            launch.main()
                        prepare.assert_not_called()
                    if role != 'manager':
                        with self.assertRaisesRegex(ValueError, 'Use work-submit-batch'):
                            execute(root, {'role':role, 'surface':'cli', 'argv':argv},
                                    guard=lambda: None, cancelled=lambda: False)
                with patch.object(launch, 'ROOT', root), patch(
                        'sys.argv', ['launch.py', 'cli', '--', 'review', action, '--dry-run']), patch.object(
                        launch, 'prepare_tool', side_effect=ValueError('preview reached native configuration')):
                    with self.assertRaisesRegex(ValueError, 'preview reached native configuration'):
                        launch.main()

    def test_lead_drift_nudge_reminds_on_review_submit_and_execute_batch(self):
        import lead_drift_nudge

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for cmd in (
                "node tools/cli/bin/tiangong-lca.js review submit --id abc --version 01.01.000",
                "tiangong-lca review resubmit --id abc",
                ".venv/bin/python bin/harness.py work-submit-batch --task T-1 --execute",
            ):
                event = {
                    "hook_event_name": "PostToolUse",
                    "tool_name": "Bash",
                    "tool_input": {"command": cmd},
                    "cwd": str(root),
                }
                state, nudge = lead_drift_nudge.evaluate(root, "task_lead", event, None, False)
                self.assertIsNotNone(nudge, f"Expected reminder for {cmd}")
                self.assertIn("state=0", nudge)
                self.assertIn("saved_draft", nudge)

            for benign in (
                "tiangong-lca review submit --id abc --dry-run",
                ".venv/bin/python bin/harness.py work-submit-batch --task T-1",
            ):
                event = {
                    "hook_event_name": "PostToolUse",
                    "tool_name": "Bash",
                    "tool_input": {"command": benign},
                    "cwd": str(root),
                }
                _, nudge = lead_drift_nudge.evaluate(root, "task_lead", event, None, False)
                self.assertIsNone(nudge, f"Did not expect reminder for {benign}")


if __name__ == "__main__":
    unittest.main()
