"""Module A: real local locks, immutable review inputs and no remote services."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import jsonschema

import env_run
import execution_lease
import launch
import persist_card as pc
import repository
import setup_local
import worker_loop as wl
from workbench_safety import circuit_breaker as cb, meta_gate as mg, snapshot_gate as sg, write_journal as wj

ROOT = Path(__file__).resolve().parents[1]
CLAIM = "2026-12-06T00:00:00Z"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def cp(value=None, rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, json.dumps(value or {}), stderr)


class TempRoot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()


class RoleAccountTests(TempRoot):
    def config(self):
        cfg = json.loads((ROOT / ".control/accounts.template.json").read_text())
        cfg["project_ref"] = "fixture"
        for name, account in cfg["accounts"].items():
            account["user_id"] = name + "-fixture-user"
        write_json(self.root / ".control/accounts.local.json", cfg)
        return cfg

    def test_new_roles_bind_exactly_one_account_and_missing_sessions_fail(self):
        cfg = self.config()
        values = {a["session_env"]: name + "-fixture-session" for name, a in cfg["accounts"].items()}
        with patch.dict(os.environ, {"AWS_SECRET_ACCESS_KEY": "inherited", "TIANGONG_LCA_SESSION_FILE": "foreign"}):
            for role in env_run.WRITE_ROLES:
                with self.subTest(role=role):
                    account = env_run.resolve_role_account(cfg, role)
                    out = env_run.role_env(role, values, self.root)
                    self.assertEqual(out["TIANGONG_LCA_SESSION_FILE"], values[account["session_env"]])
                    self.assertEqual(out["TIANGONG_LCA_EXPECTED_USER_ID"], account["user_id"])
                    self.assertEqual(out["TIANGONG_LCA_EXPECTED_PROJECT_REF"], "fixture")
                    self.assertEqual(out["WORKBENCH_ROLE"], role)
                    self.assertEqual(out["TIANGONG_LCA_AUTH_MODE"], "oauth")
                    self.assertFalse(any(k.startswith("DATA_") for k in out))
                    self.assertNotIn("AWS_SECRET_ACCESS_KEY", out)
                    with self.assertRaisesRegex(ValueError, "Missing session"):
                        env_run.role_env(role, {}, self.root)
        self.assertEqual(setup_local._check_accounts(self.root)["status"], "ready")

    def test_legacy_aliases_defaults_custom_env_and_hybrid_fallback(self):
        cfg = {"project_ref": "fixture", "editor": {"user_id": "ed"}, "manager": {"user_id": "mgr"}}
        write_json(self.root / ".control/accounts.json", cfg)
        values = {"DATA_EDITOR_SESSION_FILE": "ed-session", "DATA_MANAGER_SESSION_FILE": "mgr-session"}
        for role, name in (("editor", "editor"), ("author", "editor"), ("manager", "manager"), ("batch_submitter", "manager")):
            self.assertEqual(env_run.resolve_role_account(cfg, role)["account_name"], name)
            self.assertEqual(env_run.role_env(role, values, self.root)["TIANGONG_LCA_EXPECTED_USER_ID"], cfg[name]["user_id"])
        self.assertEqual(setup_local._check_accounts(self.root)["status"], "ready")
        with self.assertRaisesRegex(ValueError, "flow_reviewer"):
            env_run.resolve_role_account(cfg, "flow_reviewer")
        cfg["editor"]["session_env"] = "CUSTOM_SESSION"
        write_json(self.root / ".control/accounts.json", cfg)
        self.assertEqual(env_run.role_env("editor", {"CUSTOM_SESSION": "custom"}, self.root)["TIANGONG_LCA_SESSION_FILE"], "custom")
        self.assertEqual(env_run.role_env("author", values, self.root)["TIANGONG_LCA_SESSION_FILE"], "ed-session")
        cfg.update(accounts={}, role_bindings={})
        self.assertEqual(env_run.resolve_role_account(cfg, "editor")["user_id"], "ed")
        with self.assertRaisesRegex(ValueError, "binding"):
            env_run.resolve_role_account(cfg, "author")

    def test_readonly_never_falls_back_to_writer_or_inherited_session(self):
        cfg = self.config()
        writer_values = {"DATA_EDITOR_SESSION_FILE": "ed", "DATA_MANAGER_SESSION_FILE": "mgr",
                         "DATA_SUBMITTER_SESSION_FILE": "sub", "DATA_FLOW_REVIEWER_SESSION_FILE": "flow"}
        for role in env_run.READONLY_ROLES:
            with self.subTest(role=role), patch.dict(os.environ, {"TIANGONG_LCA_SESSION_FILE": "inherited"}):
                out = env_run.role_env(role, writer_values, self.root)
                self.assertEqual(out["WORKBENCH_READONLY_ROLE"], "1")
                self.assertEqual(out["WORKBENCH_ROLE"], role)
                self.assertEqual(out["TIANGONG_LCA_EXPECTED_PROJECT_REF"], "fixture")
                self.assertNotIn("TIANGONG_LCA_SESSION_FILE", out)
                out = env_run.role_env(role, {**writer_values, "DATA_READONLY_SESSION_FILE": "reader"}, self.root)
                self.assertEqual(out["TIANGONG_LCA_SESSION_FILE"], "reader")
        cfg["accounts"]["readonly_viewer"]["session_env"] = "DATA_EDITOR_SESSION_FILE"
        write_json(self.root / ".control/accounts.local.json", cfg)
        # Deliberately shared bindings are explicit; they do not remove the read-only role guard.
        self.assertEqual(env_run.role_env("reviewer", writer_values, self.root)["TIANGONG_LCA_SESSION_FILE"], "ed")
        cfg["role_bindings"] = {}
        write_json(self.root / ".control/accounts.local.json", cfg)
        self.assertNotIn("TIANGONG_LCA_SESSION_FILE", env_run.role_env("reviewer", writer_values, self.root))

    def test_bad_accounts_and_optional_readonly_accounts(self):
        for cfg in ([], {"accounts": {}}, {"accounts": {}, "role_bindings": {"author": "absent"}}):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                env_run.resolve_role_account(cfg, "author")
        self.assertNotIn("TIANGONG_LCA_SESSION_FILE", env_run.role_env("auditor", {}, self.root))
        write_json(self.root / ".control/accounts.json", [])
        self.assertEqual(setup_local._check_accounts(self.root)["status"], "invalid")
        cfg = self.config()
        cfg["accounts"]["author_bot"]["user_id"] = "<unset>"
        write_json(self.root / ".control/accounts.local.json", cfg)
        self.assertEqual(setup_local._check_accounts(self.root)["status"], "incomplete")

    def test_cli_role_mutations_are_rejected_before_launch(self):
        commands = [["dataset", "process", verb] for verb in ("create", "save", "delete", "publish")]
        commands += [["review", "submit"], ["review", "resubmit"], ["dataset", "model", "result-group"]]
        for role in (*env_run.READONLY_ROLES, "research"):
            for cmd in commands:
                with self.subTest(role=role, cmd=cmd), self.assertRaises(PermissionError):
                    launch.enforce_role_cli_guard(role, ["--json", *cmd])
            launch.enforce_role_cli_guard(role, ["dataset", "process", "get", "--id", "create"])
        for role in ("author", "editor"):
            for cmd in (["review", "submit"], ["review", "resubmit"], ["dataset", "flow", "publish"]):
                with self.assertRaises(PermissionError):
                    launch.enforce_role_cli_guard(role, cmd)
                launch.enforce_role_cli_guard(role, [*cmd, "--dry-run"])
                launch.enforce_role_cli_guard(role, cmd, explicitly_authorized=True)
            launch.enforce_role_cli_guard(role, ["dataset", "process", "create"])
        launch.enforce_role_cli_guard("flow_reviewer", ["dataset", "flow", "create"])
        launch.enforce_role_cli_guard("flow_reviewer", ["dataset", "flow", "save"])
        launch.enforce_role_cli_guard("flow_reviewer", ["dataset", "process", "delete", "--dry-run"])
        for cmd in (["dataset", "process", "create"], ["dataset", "process", "save"], ["dataset", "flow", "delete"], ["dataset", "flow", "publish"]):
            with self.assertRaises(PermissionError):
                launch.enforce_role_cli_guard("flow_reviewer", cmd)
        launch.enforce_role_cli_guard("batch_submitter", ["review", "submit"])
        for cmd in (["dataset", "flow", "create"], ["dataset", "process", "save"], ["dataset", "process", "delete"], ["dataset", "process", "publish"]):
            with self.assertRaises(PermissionError):
                launch.enforce_role_cli_guard("batch_submitter", cmd)
        with patch.object(launch, "prepare_tool") as prepare, patch("sys.argv", ["launch.py", "--role", "reviewer", "cli", "dataset", "flow", "save"]):
            with self.assertRaises(PermissionError):
                launch.main()
            prepare.assert_not_called()
        with patch.object(env_run, "ROOT", self.root), patch.object(env_run, "read_env") as read, patch("sys.argv", ["env_run.py", "auditor", "--", "tiangong-lca", "dataset", "flow", "delete"]):
            with self.assertRaises(PermissionError):
                env_run.main()
            read.assert_not_called()


class MetaGateTests(TempRoot):
    def test_every_l0_file_is_hashed_and_tampering_or_removal_is_rejected(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original\n")
        baseline = mg.capture_l0_digests(self.root)
        self.assertTrue(mg.verify_l0_integrity(self.root, baseline)["ok"])
        for rel in baseline:
            with self.subTest(rel=rel):
                path = self.root / rel
                path.write_text("changed\n")
                with self.assertRaises(mg.MetaGateViolation):
                    mg.verify_l0_integrity(self.root, baseline)
                path.write_text("original\n")
                with self.assertRaises(mg.MetaGateViolation):
                    mg.assert_path_not_l0_protected(self.root, path)
        path.unlink()
        with self.assertRaises(mg.MetaGateViolation):
            mg.verify_l0_integrity(self.root, baseline)

    def test_new_safety_python_paths_and_symlinks_cannot_bypass_protection(self):
        with self.assertRaises(mg.MetaGateViolation):
            mg.assert_path_not_l0_protected(self.root, "bin/workbench_safety/future/nested.py")
        mg.assert_path_not_l0_protected(self.root, "work/candidate.json")
        (self.root / "alias").symlink_to(self.root / ".control/policy.json")
        with self.assertRaises(mg.MetaGateViolation):
            mg.assert_path_not_l0_protected(self.root, "alias")
        with self.assertRaises(mg.MetaGateViolation):
            mg.assert_path_not_l0_protected(self.root, "../outside")

    def test_new_python_gate_files_require_a_new_baseline(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        baseline = mg.capture_l0_digests(self.root)
        (self.root / "bin/workbench_safety/added.py").touch()
        with self.assertRaises(mg.MetaGateViolation):
            mg.verify_l0_integrity(self.root, baseline)


class CircuitBreakerTests(TempRoot):
    def test_consecutive_failures_and_quota_pause_only_the_named_scope(self):
        for n in range(3):
            state = cb.record_scoped_outcome(self.root, "lane/a", ok=False, now=n)
        self.assertTrue(state["open"])
        with self.assertRaises(cb.ScopedBreakerOpenError):
            cb.check_dispatch_allowed(self.root, "lane/a", now=3)
        self.assertTrue(cb.check_dispatch_allowed(self.root, "lane/b", now=3)["allowed"])
        self.assertFalse((self.root / ".control/EMERGENCY_STOP").exists())
        self.assertTrue(cb.check_dispatch_allowed(self.root, "lane/a", now=1802)["allowed"])
        state = cb.record_scoped_outcome(self.root, "lane/a", ok=True, now=1803)
        self.assertEqual(len(state["outcomes"]), 1)
        cb.record_scoped_outcome(self.root, "pool/quota", ok=False, quota_exhausted=True, now=10)
        with self.assertRaises(cb.ScopedBreakerOpenError):
            cb.check_dispatch_allowed(self.root, "pool/quota", now=11)
        self.assertTrue(cb.check_dispatch_allowed(self.root, "pool/other", now=11)["allowed"])

    def test_sliding_window_first_pass_and_audit_thresholds(self):
        for scope, first, audit in (("low-first", False, True), ("bad-audit", True, False)):
            for n in range(9):
                cb.record_scoped_outcome(self.root, scope, ok=True, first_pass=first, audit_ok=audit, now=n)
            self.assertTrue(cb.check_dispatch_allowed(self.root, scope, now=9)["allowed"])
            cb.record_scoped_outcome(self.root, scope, ok=True, first_pass=first, audit_ok=audit, now=9)
            with self.assertRaises(cb.ScopedBreakerOpenError):
                cb.check_dispatch_allowed(self.root, scope, now=10)
        for n in range(10):
            state = cb.record_scoped_outcome(self.root, "boundary", ok=True, first_pass=n < 4, audit_ok=n >= 2, now=n)
        self.assertEqual(state["first_pass_rate"], 0.4)
        self.assertEqual(state["audit_failure_rate"], 0.2)
        self.assertTrue(cb.check_dispatch_allowed(self.root, "boundary", now=11)["allowed"])

    def test_redline_file_and_config_global_stops(self):
        cb.record_scoped_outcome(self.root, "a", ok=False, redline_violation=True, reason="fixture redline", now=0)
        self.assertIn("fixture redline", (self.root / ".control/EMERGENCY_STOP").read_text())
        for scope in ("a", "b"):
            with self.assertRaises(cb.EmergencyStopError):
                cb.check_dispatch_allowed(self.root, scope, now=1)
        cb.clear_emergency_stop(self.root)
        self.assertTrue(cb.check_dispatch_allowed(self.root, "b", now=1)["allowed"])
        write_json(self.root / ".control/autopilot.json", {"global_emergency_stop": True})
        with self.assertRaises(cb.EmergencyStopError):
            cb.check_dispatch_allowed(self.root, "b")
        self.assertIn("EMERGENCY_STOP", repository.CONTROL_STATE)
        self.assertIn("/.control/EMERGENCY_STOP", (ROOT / ".gitignore").read_text())

    def test_concurrent_outcomes_are_atomic_and_scope_names_cannot_escape(self):
        errors = []
        def record():
            try:
                cb.record_scoped_outcome(self.root, "../../other", ok=True,
                                         autopilot_cfg={"local_breaker": {"window_size": 20}}, now=0)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=record) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
            self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        states = list((self.root / ".control/concurrency-locks/breakers").glob("*.json"))
        self.assertEqual(len(states), 1)
        self.assertEqual(len(json.loads(states[0].read_text())["outcomes"]), 12)
        with self.assertRaises(ValueError):
            cb.check_dispatch_allowed(self.root, " ")
        with self.assertRaises(ValueError):
            cb.check_dispatch_allowed(self.root, "a", {"local_breaker": {"window_size": 0}})


class SnapshotTests(TempRoot):
    def snapshot(self):
        self.paths = [self.root / "work/a.json", self.root / "work/b.json"]
        for n, p in enumerate(self.paths):
            write_json(p, {"n": n})
        self.manifest = sg.create_signed_snapshot(self.root, self.paths)
        self.verdict = {"verdict": "PASS", "snapshot_sha256": self.manifest["snapshot_sha256"],
                        "author_model": "author-model", "author_family": "author-family",
                        "reviewer_model": "review-model", "reviewer_family": "review-family"}
        write_json(self.root / "review-verdict.json", self.verdict)
        return Path(sg.verify_review_snapshot_binding(self.root)["snapshot_dir"])

    def test_snapshot_is_order_stable_and_independent_of_working_files(self):
        directory = self.snapshot()
        self.assertEqual(self.manifest, sg.create_signed_snapshot(self.root, reversed(self.paths)))
        self.paths[0].write_text("mutated working file")
        verified = sg.verify_review_snapshot_binding(self.root, require_heterogeneous=True)
        self.assertEqual(json.loads((directory / "a.json").read_text()), {"n": 0})
        self.assertEqual(verified["snapshot_sha256"], self.manifest["snapshot_sha256"])
        changed = sg.create_signed_snapshot(self.root, self.paths)
        self.assertNotEqual(changed["snapshot_sha256"], self.manifest["snapshot_sha256"])

    def test_verdict_missing_fail_mismatch_and_tampered_bytes_are_rejected(self):
        directory = self.snapshot()
        for bad in ({}, {"verdict": "REVISE"}, {"verdict": "PASS", "snapshot_sha256": "a" * 64},
                    {"verdict": "PASS", "snapshot_sha256": "bad"}):
            write_json(self.root / "review-verdict.json", bad)
            with self.assertRaises(sg.SnapshotGateError):
                sg.verify_review_snapshot_binding(self.root)
        write_json(self.root / "review-verdict.json", self.verdict)
        (directory / "a.json").write_text("tampered")
        with self.assertRaises(sg.SnapshotGateError):
            sg.verify_review_snapshot_binding(self.root)
        with self.assertRaises(sg.SnapshotGateError):
            sg.create_signed_snapshot(self.root, self.paths)
        (self.root / "review-verdict.json").unlink()
        with self.assertRaises(sg.SnapshotGateError):
            sg.verify_review_snapshot_binding(self.root)

    def test_heterogeneous_requires_distinct_models_and_families(self):
        self.snapshot()
        for field in ("reviewer_model", "reviewer_family", "author_model", "author_family"):
            for mode in ("missing", "same"):
                verdict = dict(self.verdict)
                if mode == "missing":
                    verdict.pop(field)
                else:
                    other = field.replace("reviewer_", "author_") if field.startswith("reviewer_") else field.replace("author_", "reviewer_")
                    verdict[field] = verdict[other]
                write_json(self.root / "review-verdict.json", verdict)
                with self.subTest(field=field, mode=mode), self.assertRaises(sg.SnapshotGateError):
                    sg.verify_review_snapshot_binding(self.root, require_heterogeneous=True)
        verdict = {k: v for k, v in self.verdict.items() if not k.startswith("author_")}
        write_json(self.root / "review-verdict.json", verdict)
        sg.verify_review_snapshot_binding(self.root, require_heterogeneous=True,
                                          author_model="author-model", author_family="author-family")

    def test_snapshot_rejects_empty_external_duplicate_and_manifest_tampering(self):
        with self.assertRaises(sg.SnapshotGateError):
            sg.create_signed_snapshot(self.root, [])
        with self.assertRaises(sg.SnapshotGateError):
            sg.create_signed_snapshot(self.root, [ROOT / "Makefile"])
        directory = self.snapshot()
        duplicate = self.root / "other/a.json"
        write_json(duplicate, {})
        with self.assertRaises(sg.SnapshotGateError):
            sg.create_signed_snapshot(self.root, [self.paths[0], duplicate])
        data = json.loads((directory / "manifest.json").read_text())
        data["files"][0]["relative_path"] = "different.json"
        write_json(directory / "manifest.json", data)
        with self.assertRaises(sg.SnapshotGateError):
            sg.verify_review_snapshot_binding(self.root)

    def test_snapshot_storage_and_snapshot_file_symlinks_are_rejected(self):
        directory = self.snapshot()
        file = directory / "a.json"
        file.unlink()
        file.symlink_to(self.paths[0])
        with self.assertRaises(sg.SnapshotGateError):
            sg.verify_review_snapshot_binding(self.root)
        other_run = self.root / "other-run"
        other_run.mkdir()
        (other_run / "snapshots").symlink_to(directory)
        path = other_run / "candidate.json"
        write_json(path, {})
        with self.assertRaises(sg.SnapshotGateError):
            sg.create_signed_snapshot(other_run, [path])

    def test_verdict_schema_stays_compatible_and_rejects_bad_digest(self):
        schema = json.loads((ROOT / "schemas/review-verdict.schema.json").read_text())
        verdict = {"schema": "tiangong-lca-workbench.review-verdict.v1", "demand_id": "A", "round": 1,
                   "verdict": "PASS", "material_issues": [], "non_blocking_notes": [], "summary": "reviewed"}
        jsonschema.validate(verdict, schema)
        jsonschema.validate({**verdict, "snapshot_sha256": "a" * 64, "reviewer_family": "b"}, schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({**verdict, "snapshot_sha256": "xyz"}, schema)


class JournalTests(TempRoot):
    def test_step_history_reconcile_and_interrupted_write(self):
        self.assertFalse(wj.has_pending_reconcile(self.root))
        for step in wj.STEPS:
            wj.record_step(self.root, step, "succeeded", {"fixture": True})
        self.assertEqual(set(wj.load_journal(self.root)["steps"]), set(wj.STEPS))
        wj.mark_pending_reconcile(self.root, "process_create", "unknown effect")
        self.assertTrue(wj.has_pending_reconcile(self.root))
        with self.assertRaises(ValueError):
            wj.clear_pending_reconcile(self.root, " ")
        wj.clear_pending_reconcile(self.root, "original request read back")
        self.assertFalse(wj.has_pending_reconcile(self.root))
        wj.record_step(self.root, "source_create", "in_progress")
        self.assertTrue(wj.has_pending_reconcile(self.root))
        wj.clear_pending_reconcile(self.root, "confirmed no mutation")
        self.assertFalse(wj.has_pending_reconcile(self.root))
        wj.record_step(self.root, "preflight", "in_progress")
        wj.record_step(self.root, "source_create", "succeeded", {"reused": False})
        self.assertTrue(wj.has_pending_reconcile(self.root), "a crash after partial success must retain the card")
        wj.clear_pending_reconcile(self.root, "confirmed original Source before controlled continuation")
        self.assertFalse(wj.has_pending_reconcile(self.root))
        with self.assertRaises(ValueError):
            wj.record_step(self.root, "invented-step", "succeeded")
        (self.root / "receipts/persist-journal.json").write_text("corrupt")
        self.assertTrue(wj.has_pending_reconcile(self.root))


class FakeRemote:
    """Exercise the complete persister using deterministic local CLI receipts."""
    def __init__(self, actor="fixture-author"):
        self.actor = actor
        self.objects = {}
        self.calls = []
        self.fail = None
        self.on_create = None

    def __call__(self, cmd, **kwargs):
        args = cmd[cmd.index("cli") + 1:] if "cli" in cmd else cmd[cmd.index("--root") + 2:]
        self.calls.append(args)
        if self.fail:
            failure = self.fail(args)
            if failure is not None:
                return failure
        if args[:1] == ["auth"]:
            return cp({"data": {"receipt": {"status": "passed", "identity": {"user_id": self.actor}}}})
        if args[0] == "close":
            return cp({"outcome": {"board_confirmed": True}, "demand": {"status": "draft_for_review"}})
        if args[0] == "register-flow":
            return cp({"ok": True})
        if args[:2] == ["review", "submit"]:
            return cp({"outcome": "preview_completed"})
        kind, verb = args[1:3]
        if verb == "validate":
            value = {"local": {"issue_count": 0}, "references": {"status": "passed_remote_verification",
                     "blockers": [], "counts": {"blockers": 0}}, "flow_reference_names": {"status": "passed"}}
            write_json(Path(args[args.index("--output") + 1]), value)
            return cp({"outcome": "validation_passed"})
        if verb == "list-references":
            return cp({"data": {"references": []}})
        if verb == "get":
            uid, version = args[args.index("--id") + 1], args[args.index("--version") + 1]
            content = self.objects.get((kind, uid, version))
            if content is None:
                return cp({"error": {"code": "DATASET_NOT_FOUND"}}, rc=1)
            write_json(Path(args[args.index("--output") + 1]), content)
            return cp({"data": {"subject": {"id": uid, "version": version, "owner": self.actor, "stateCode": 0}}})
        if verb == "create":
            request = json.loads(Path(args[args.index("--input") + 1]).read_text())
            if "--dry-run" in args:
                return cp({"outcome": "preview_completed"})
            if self.on_create:
                self.on_create(kind, request)
            self.objects[kind, request["id"], request["version"]] = request["content"]
            return cp({"data": {"readback": {"contentMatchesIntent": True}}})
        raise AssertionError(args)


class PersistenceSafetyTests(TempRoot):
    def setUp(self):
        super().setUp()
        self.remote = FakeRemote()
        self.gate = patch.object(pc, "check_package_closure", return_value={"ok": True, "issues": []})
        self.gate_mock = self.gate.start()
        self.addCleanup(self.gate.stop)

    def persister(self, **kwargs):
        return pc.CardPersister(self.root, expected_actor=self.remote.actor, expected_env="https://fixture.invalid",
                                runner=self.remote, remote_lock_poll_seconds=0.005,
                                remote_lock_timeout_seconds=3, **kwargs)

    def card(self, did="CARD", *, source_id=None, process_id=None, flow=False, **meta):
        run = self.root / "workspace/runs" / did
        write_json(run / "demand.json", {"demand_id": did, "work_bundle": "ordinary bundle", **meta})
        identities = [("source", source_id or str(uuid.uuid4())), ("process", process_id or str(uuid.uuid4()))]
        if flow:
            identities.append(("flow", str(uuid.uuid4())))
        for kind, uid in identities:
            doc = {f"{kind}DataSet": {f"{kind}Information": {"dataSetInformation": {"common:UUID": uid}},
                    "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}}
            write_json(run / f"{kind}_{uid}.json", doc)
        return run

    def test_full_pipeline_journals_all_steps_in_order_and_reuses_identical_drafts(self):
        run = self.card(flow=True, canonical_flow_id="fixture-flow")
        p = self.persister()
        first = p.persist_buildable_card("CARD", "fixture")
        self.assertFalse(first["process_reused"])
        journal = wj.load_journal(run)
        self.assertEqual(list(journal["steps"]), sorted(wj.STEPS))  # atomic_json writes sorted keys
        self.assertTrue(all(e["status"] == "succeeded" for e in journal["steps"].values()))
        self.assertFalse(wj.has_pending_reconcile(run))
        order = [e["step"] for e in journal["history"] if e["status"] == "succeeded"]
        self.assertEqual(order, list(wj.STEPS))
        again = p.persist_buildable_card("CARD", "fixture reuse")
        self.assertTrue(again["source_reused"])
        self.assertTrue(again["process_reused"])

    def test_snapshot_persistence_uses_reviewed_bytes_after_working_files_change(self):
        run = self.card()
        manifest = sg.create_signed_snapshot(run, sorted(run.glob("*_*.json")))
        write_json(run / "review-verdict.json", {"verdict": "PASS", "snapshot_sha256": manifest["snapshot_sha256"]})
        working = next(run.glob("source_*.json"))
        original = working.read_bytes()
        working.write_text("invalid mutable candidate")
        def check_view(directory, **kwargs):
            self.assertEqual(json.loads((directory / "demand.json").read_text())["demand_id"], "CARD")
            self.assertEqual(json.loads((directory / working.name).read_text()), json.loads(original))
            return {"ok": True, "issues": []}
        self.gate_mock.side_effect = check_view
        self.persister(require_snapshot_verdict=True).persist_buildable_card("CARD", "snapshot")
        req = json.loads((run / "receipts/source-create-request.json").read_text())
        self.assertEqual(req["content"], json.loads(original))

    def test_snapshot_auto_detection_and_required_missing_verdict_reject_before_remote(self):
        run = self.card()
        with self.assertRaises(pc.PersistCardError):
            self.persister().persist_buildable_card("CARD", "missing", require_snapshot_verdict=True)
        self.assertEqual(self.remote.calls, [])
        manifest = sg.create_signed_snapshot(run, run.glob("*_*.json"))
        write_json(run / "review-verdict.json", {"verdict": "PASS", "snapshot_sha256": manifest["snapshot_sha256"]})
        snap = run / "snapshots" / manifest["snapshot_sha256"][:16]
        next(snap.glob("source_*.json")).write_text("tampered snapshot")
        with self.assertRaises(pc.PersistCardError):
            self.persister().persist_buildable_card("CARD", "tampered")
        self.assertEqual(self.remote.calls, [])

    def test_unknown_write_keeps_original_error_type_and_refuses_replay(self):
        run = self.card()
        self.remote.fail = lambda a: cp({"error": {"code": "WRITE_OUTCOME_UNKNOWN"}}, rc=1) if a[:3] == ["dataset", "source", "create"] and "--dry-run" not in a else None
        with self.assertRaises(pc.PersistWriteUnknownError) as caught:
            self.persister().persist_buildable_card("CARD", "unknown")
        self.assertIsInstance(caught.exception, pc.PersistReconcileRequiredError)
        self.assertIsInstance(caught.exception, pc.PersistCardError)
        self.assertTrue(wj.has_pending_reconcile(run))
        count = len(self.remote.calls)
        with self.assertRaises(pc.PersistReconcileRequiredError):
            self.persister().persist_buildable_card("CARD", "replay")
        self.assertEqual(len(self.remote.calls), count)

    def test_partial_success_readback_failure_and_board_close_failure_require_reconcile(self):
        for failed_step in ("process_create", "source_readback", "register_flow", "online_validate", "board_close"):
            with self.subTest(step=failed_step):
                did = "CARD-" + failed_step
                run = self.card(did, flow=True, canonical_flow_id="fixture")
                self.remote = FakeRemote()
                def fail(a):
                    if failed_step == "process_create" and a[:3] == ["dataset", "process", "create"] and "--dry-run" not in a:
                        return cp({"error": {"code": "CREATE_CONFLICT"}}, rc=1)
                    if failed_step == "source_readback" and a[:3] == ["dataset", "source", "get"] and self.remote.objects:
                        return cp({"error": {"code": "BAD_READBACK"}}, rc=1)
                    if failed_step == "register_flow" and a[0] == "register-flow":
                        return cp(rc=1)
                    if failed_step == "online_validate" and a[:3] == ["dataset", "process", "list-references"]:
                        return cp(rc=1)
                    if failed_step == "board_close" and a[0] == "close":
                        return cp(rc=1)
                self.remote.fail = fail
                with self.assertRaises(pc.PersistReconcileRequiredError):
                    self.persister().persist_buildable_card(did, "partial")
                self.assertTrue(wj.has_pending_reconcile(run))
                self.assertEqual(wj.load_journal(run)["pending_reconcile"]["step"], failed_step)

    def test_first_deterministic_failure_has_no_reconcile_and_package_gate_is_prewrite(self):
        run = self.card()
        self.remote.fail = lambda a: cp({"error": {"code": "CREATE_CONFLICT"}}, rc=1) if a[:3] == ["dataset", "source", "create"] and "--dry-run" not in a else None
        with self.assertRaises(pc.PersistCardError) as caught:
            self.persister().persist_buildable_card("CARD", "failed")
        self.assertNotIsInstance(caught.exception, pc.PersistReconcileRequiredError)
        self.assertFalse(wj.has_pending_reconcile(run))
        for field in ("package_id", "central_package_id", "coordination_json", "member_json"):
            self.card("PKG-" + field, **{field: "managed"})
            self.remote.calls.clear()
            with self.assertRaisesRegex(pc.PersistCardError, "package-managed"):
                self.persister().persist_buildable_card("PKG-" + field, "blocked")
            self.assertEqual(self.remote.calls, [])
        with self.assertRaisesRegex(ValueError, "override-reason"):
            self.persister().persist_buildable_card("PKG-member_json", "blocked", allow_package_override=True)
        self.remote.fail = None
        result = self.persister().persist_buildable_card("PKG-member_json", "authorized", allow_package_override=True, override_reason="named maintainer recovery")
        self.assertEqual(result["disposition"], "draft_for_review")

    def test_target_preflight_is_outside_write_locks_and_locks_release_on_failure(self):
        run = self.card()
        p = self.persister()
        targets = [(kind, *pc._extract_dataset_identity(json.loads(path.read_text()), kind))
                   for kind, path in pc.discover_card_datasets(run).items() if path is not None]
        original = p._preflight_online_references
        observed = []
        def preflight(**kwargs):
            with ExitStack() as stack:
                for kind, uid, ver in targets:
                    stack.enter_context(execution_lease.FileLock(self.root, ["target-lock", p.expected_env, f"{kind}:{uid}@{ver}"]))
                observed.append(True)
                return original(**kwargs)
        with patch.object(p, "_preflight_online_references", side_effect=preflight):
            p.persist_buildable_card("CARD", "preflight", dry_run_only=True)
        self.assertEqual(observed, [True])
        with p._acquire_target_locks(list(reversed(targets)) + targets):
            with self.assertRaises(execution_lease.ExecutionBusy):
                execution_lease.FileLock(self.root, ["target-lock", p.expected_env, f"{targets[0][0]}:{targets[0][1]}@{targets[0][2]}"]).__enter__()
        with p._acquire_target_locks(targets):
            pass
        with self.assertRaises(ValueError):
            self.persister(lock_mode="invalid")

    def test_disjoint_cards_persist_concurrently_and_overlapping_cards_serialize(self):
        for shared in (False, True):
            with self.subTest(shared=shared):
                remote = self.remote = FakeRemote()
                common = str(uuid.uuid4()) if shared else None
                ids = [f"{shared}-A", f"{shared}-B"]
                for did in ids:
                    self.card(did, source_id=common)
                active, maximum, errors, results = [0], [0], [], []
                mutex = threading.Lock()
                simultaneous = threading.Barrier(2)
                def creating(kind, request):
                    with mutex:
                        active[0] += 1
                        maximum[0] = max(maximum[0], active[0])
                    try:
                        if not shared and kind == "source":
                            simultaneous.wait(timeout=2)
                        time.sleep(0.02)
                    finally:
                        with mutex:
                            active[0] -= 1
                remote.on_create = creating
                def run(did):
                    try:
                        results.append(self.persister().persist_buildable_card(did, "concurrent"))
                    except Exception as exc:
                        errors.append(exc)
                threads = [threading.Thread(target=run, args=(did,)) for did in ids]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=5)
                    self.assertFalse(t.is_alive(), "ordered target locks deadlocked")
                self.assertEqual(errors, [])
                self.assertEqual(len(results), 2)
                self.assertEqual(maximum[0], 1 if shared else 2)

    def test_target_lock_timeout_unwinds_already_acquired_objects(self):
        p = self.persister()
        p.remote_lock_timeout_seconds = 0
        targets = [("source", "z", "01.01.000"), ("process", "a", "01.01.000")]
        def lock(target):
            kind, uid, ver = target
            return execution_lease.FileLock(self.root, ["target-lock", p.expected_env, f"{kind}:{uid}@{ver}"])
        with lock(targets[0]):
            with self.assertRaisesRegex(pc.PersistCardError, "target-lock"):
                with p._acquire_target_locks(targets):
                    self.fail("overlapping target lock unexpectedly acquired")
            # Process sorts first and must have been released after source timed out.
            with lock(targets[1]):
                pass


class WorkerSafetyTests(TempRoot):
    def outcome(self, path, **overrides):
        write_json(path, {"schema": "tiangong-lca-workbench.outcome.v1", "demand_id": "CARD",
                         "status": "draft_for_review", "closed_at": CLAIM, "summary": "fixture",
                         "board_confirmed": True, **overrides})

    def test_fresh_outcome_requires_board_confirmation_and_current_claim(self):
        path = self.root / "OUTCOME.json"
        self.outcome(path)
        self.assertTrue(wl._validate_outcome_file(path, "CARD", claimed_at=CLAIM)[0])
        for overrides in ({"board_confirmed": False}, {"board_confirmed": "true"}, {"closed_at": "2026-12-05T23:59:59Z"},
                          {"closed_at": "bad"}, {"closed_at": "2026-12-06T00:00:00"}, {"demand_id": "other"}):
            self.outcome(path, **overrides)
            self.assertFalse(wl._validate_outcome_file(path, "CARD", claimed_at=CLAIM)[0])
        self.outcome(path, board_confirmed=False)
        self.assertTrue(wl._validate_outcome_file(path, "CARD", require_board_confirmed=False)[0])

    def test_outcome_selection_skips_stale_archive_and_prefers_current_run(self):
        run = self.root / "workspace/runs/CARD/OUTCOME.json"
        archive = self.root / "workspace/archive/draft-saved/CARD/OUTCOME.json"
        self.outcome(archive, closed_at="2026-12-01T00:00:00Z")
        self.assertIsNone(wl._find_card_outcome(self.root, "CARD", claimed_at=CLAIM))
        self.outcome(run)
        self.assertEqual(wl._find_card_outcome(self.root, "CARD", claimed_at=CLAIM), run)
        self.outcome(archive)
        self.assertEqual(wl._find_card_outcome(self.root, "CARD", claimed_at=CLAIM), run)
        run.unlink()
        self.assertEqual(wl._find_card_outcome(self.root, "CARD", claimed_at=CLAIM), archive)

    def test_codex_isolated_work_directory_env_and_every_disabled_feature(self):
        with patch.dict(os.environ, {"PATH": "/bin", "HOME": str(self.root), "DATA_EDITOR_SESSION_FILE": "private",
                                     "OPENAI_API_KEY": "private", "CODEX_HOME": "/foreign", "TIANGONG_LCA_SESSION_FILE": "private"}, clear=True), \
                patch.object(wl.subprocess, "run", return_value=cp()) as run:
            self.assertEqual(wl.dispatch_worker_backend(self.root, backend="codex-cli", demand_id="CARD", lane="a", prompt_text="fixture")[0], 0)
        args, kwargs = run.call_args.args[0], run.call_args.kwargs
        work = self.root / "workspace/runs/CARD/work"
        self.assertEqual(kwargs["cwd"], str(work))
        self.assertEqual(args[args.index("-C") + 1], str(work))
        self.assertEqual(kwargs["env"], {"PATH": "/bin", "HOME": str(self.root), "CODEX_HOME": str(self.root / ".harness-local/codex-homes/author")})
        self.assertIn("--ignore-user-config", args)
        self.assertEqual([args[i+1] for i, a in enumerate(args) if a == "--disable"],
                         ["hooks", "plugins", "apps", "computer_use", "browser_use", "multi_agent", "multi_agent_v2"])
        self.assertTrue(work.is_dir())
        with patch.object(wl.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 1)):
            self.assertEqual(wl.dispatch_worker_backend(self.root, backend="codex-cli", demand_id="CARD", lane="a", prompt_text="fixture", timeout_seconds=1)[0], 124)

    def run_mock_loop(self, *, dispatch=None, persister=None, heartbeat=None, auto_persist=False):
        run_dir = self.root / "workspace/runs/CARD"
        calls = []
        def demand(cmd, **kwargs):
            args = cmd[cmd.index("--root") + 2:]
            calls.append(args)
            if args[0] == "claim":
                item = {"demand_id": "CARD", "claimed_at": CLAIM, "assignee": "fixture"}
                write_json(run_dir / "demand.json", item)
                return cp({"demand": item, "run_dir": "workspace/runs/CARD"})
            return cp()
        plan = {"yellow_lead": [], "red_console": [], "green_auto": [
            {"demand_id": "CARD", "demand": {"demand_id": "CARD"}, "prompt_template": "fixture"}]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(wl, "_load_dotenv"))
            stack.enter_context(patch.object(wl, "load_lanes_config", return_value={}))
            stack.enter_context(patch.object(wl, "plan_lane_batch", return_value=plan))
            stack.enter_context(patch.object(wl, "render_locked_prompt", return_value="fixture"))
            stack.enter_context(patch.object(wl.subprocess, "run", side_effect=demand))
            if heartbeat:
                stack.enter_context(patch.object(wl, "_HeartbeatThread", heartbeat))
            result = wl.run_worker_loop(self.root, lane="fixture", assignee="fixture", max_cards=1,
                                        dispatch_fn=dispatch or (lambda *a, **k: (1, "", "failed")),
                                        persister=persister, auto_persist=auto_persist)
        return result, calls

    def test_worker_preserves_claim_for_reconcile_error_or_pending_journal_even_on_quota(self):
        for mode in ("exception", "journal", "quota"):
            with self.subTest(mode=mode):
                run = self.root / "workspace/runs/CARD"
                if (run / "receipts/persist-journal.json").is_file():
                    wj.clear_pending_reconcile(run, "fixture reset")
                def dispatch(*args, **kwargs):
                    if mode == "exception":
                        raise pc.PersistWriteUnknownError("unknown")
                    wj.mark_pending_reconcile(run, "source_create", "unknown")
                    return 1, "", "HTTP 429" if mode == "quota" else "failed"
                result, calls = self.run_mock_loop(dispatch=dispatch)
                self.assertEqual(result["processed"][0]["status"], "pending_reconcile")
                self.assertFalse(any(a[0] == "release" for a in calls))

    def test_heartbeat_covers_auto_persist_and_outcome_readback(self):
        active, events = [False], []
        owner = self
        class Heartbeat:
            def __init__(self, **kwargs):
                pass
            def __enter__(self):
                active[0] = True
                events.append("start")
            def __exit__(self, *args):
                active[0] = False
                events.append("stop")
        def dispatch(*args, **kwargs):
            self.assertTrue(active[0])
            events.append("dispatch")
            run = self.root / "workspace/runs/CARD"
            write_json(run / "author-result.json", {"status": "ready"})
            write_json(run / "review-verdict.json", {"verdict": "PASS"})
            return 0, "", ""
        def persist(*args, **kwargs):
            self.assertTrue(active[0])
            events.append("persist")
            owner.outcome(self.root / "workspace/runs/CARD/OUTCOME.json")
        original = wl._validate_outcome_file
        def validate(*args, **kwargs):
            self.assertTrue(active[0])
            self.assertEqual(kwargs["claimed_at"], CLAIM)
            events.append("readback")
            return original(*args, **kwargs)
        with patch.object(wl, "_validate_outcome_file", side_effect=validate):
            result, _ = self.run_mock_loop(dispatch=dispatch, heartbeat=Heartbeat, auto_persist=True,
                                           persister=SimpleNamespace(ensure_auth=lambda: None, persist_buildable_card=persist))
        self.assertEqual(result["processed"][0]["status"], "completed")
        self.assertLess(events.index("persist"), events.index("readback", events.index("persist")))
        self.assertEqual(events[-1], "stop")

    def test_heartbeat_records_nonzero_return_and_exceptions(self):
        hb = wl._HeartbeatThread(root=self.root, demand_id="CARD", account_key="fixture", lease_id="fixture",
                                 interval_seconds=1, adapter=None, board=None, assignee=None, slot_ttl=60)
        for effect in (cp(rc=7, stderr="board denied"), OSError("heartbeat unavailable")):
            hb.stop_event = SimpleNamespace(wait=unittest.mock.Mock(side_effect=[False, True]))
            with patch.object(wl, "heartbeat_slot"), patch.object(wl.subprocess, "run", side_effect=[effect]):
                hb._run()
            if not isinstance(effect, Exception):
                self.assertEqual(hb.last_returncode, 7)
                self.assertEqual(hb.last_error, "board denied")
        self.assertEqual(hb.failure_count, 2)
        self.assertIsNone(hb.last_returncode)
        self.assertIn("unavailable", hb.last_error)

    def test_emergency_stop_halts_worker_before_claim(self):
        cb.trigger_emergency_stop(self.root, "fixture stop")
        result, calls = self.run_mock_loop()
        self.assertIn("emergency stop", result["halted_reason"])
        self.assertEqual(calls, [])

    def test_round_limit_blocks_auto_persistence_and_timeout_is_capped(self):
        def dispatch(*args, **kwargs):
            self.assertEqual(kwargs["timeout_seconds"], 2)
            run = self.root / "workspace/runs/CARD"
            write_json(run / "author-result.json", {"status": "ready"})
            write_json(run / "review-verdict.json", {"verdict": "PASS", "round": 4})
            return 0, "", ""
        write_json(self.root / ".control/autopilot.json", {"per_card_limits": {"timeout_seconds": 2}})
        persist = SimpleNamespace(ensure_auth=unittest.mock.Mock(), persist_buildable_card=unittest.mock.Mock())
        result, calls = self.run_mock_loop(dispatch=dispatch, persister=persist, auto_persist=True)
        persist.ensure_auth.assert_not_called()
        persist.persist_buildable_card.assert_not_called()
        self.assertIn("round limit", result["processed"][0]["error"])
        self.assertTrue(any(a[0] == "release" for a in calls))

    def test_worker_loop_records_scoped_breaker_heartbeat_failures_and_non_json_claim(self):
        class FailingHeartbeat:
            def __init__(self, **kwargs):
                self.failure_count = 3
                self.last_error = "lease dropped"
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return None

        run_dir = self.root / "workspace/runs/CARD"
        def non_json_claim(cmd, **kwargs):
            args = cmd[cmd.index("--root") + 2:]
            if args[0] == "claim":
                write_json(run_dir / "demand.json", {"demand_id": "CARD", "claimed_at": CLAIM, "assignee": "fixture"})
                return subprocess.CompletedProcess([], 0, "WARNING: plain claim output\n", "")
            return cp()

        def ok_dispatch(*args, **kwargs):
            self.outcome(run_dir / "OUTCOME.json")
            return 0, "", ""

        plan = {"yellow_lead": [], "red_console": [], "green_auto": [
            {"demand_id": "CARD", "demand": {"demand_id": "CARD"}, "prompt_template": "fixture"}]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(wl, "_load_dotenv"))
            stack.enter_context(patch.object(wl, "load_lanes_config", return_value={}))
            stack.enter_context(patch.object(wl, "plan_lane_batch", return_value=plan))
            stack.enter_context(patch.object(wl, "render_locked_prompt", return_value="fixture"))
            stack.enter_context(patch.object(wl.subprocess, "run", side_effect=non_json_claim))
            stack.enter_context(patch.object(wl, "_HeartbeatThread", FailingHeartbeat))
            result = wl.run_worker_loop(self.root, lane="fixture", assignee="fixture", max_cards=1, dispatch_fn=ok_dispatch)
        self.assertEqual(result["processed"][0]["status"], "completed")
        self.assertEqual(result["processed"][0]["heartbeat_failures"], 3)
        self.assertEqual(result["processed"][0]["heartbeat_last_error"], "lease dropped")
        state = cb.check_dispatch_allowed(self.root, "fixture:default")
        self.assertEqual(len(state["outcomes"]), 1)
        self.assertTrue(state["outcomes"][0]["ok"])

        # Trigger scoped failure breaker via consecutive failures recorded from worker_loop
        for _ in range(3):
            res_fail, _ = self.run_mock_loop()
        self.assertIn("Circuit breaker tripped", res_fail["halted_reason"] or "")
        with self.assertRaises(cb.ScopedBreakerOpenError):
            cb.check_dispatch_allowed(self.root, "fixture:default")

    def test_worker_loop_meta_gate_tamper_triggers_emergency_stop(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}\n" if p.suffix == ".json" else "clean\n", encoding="utf-8")

        def tamper_dispatch(*args, **kwargs):
            (self.root / "bin/persist_card.py").write_text("tampered\n", encoding="utf-8")
            write_json(self.root / "workspace/runs/CARD/author-result.json", {"status": "ready"})
            write_json(self.root / "workspace/runs/CARD/review-verdict.json", {"verdict": "PASS"})
            return 0, "", ""

        persist = SimpleNamespace(ensure_auth=unittest.mock.Mock(), persist_buildable_card=unittest.mock.Mock())
        result, _ = self.run_mock_loop(dispatch=tamper_dispatch, auto_persist=True, persister=persist)
        persist.ensure_auth.assert_not_called()
        self.assertIn("L0 integrity mismatch", result["halted_reason"] or "")
        self.assertTrue((self.root / ".control/EMERGENCY_STOP").is_file())


if __name__ == "__main__":
    unittest.main()
