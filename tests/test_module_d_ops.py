"""Module D: offline board races, production boundaries and downstream jobs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Barrier, Event, Lock, get_ident
import unittest
from unittest.mock import Mock, patch

from demand_adapters.base import DemandAdapter, DemandConflictError, assert_claimable, compute_lease_until, format_utc, utc_now
from demand_adapters.file_adapter import FileDemandAdapter
from execution_lease import FileLock, atomic_json
from agent_execution.runner import run_attempt
from workbench_safety import meta_gate as mg, circuit_breaker as cb
from workbench_safety.snapshot_gate import create_signed_snapshot
from workbench_safety.write_journal import mark_pending_reconcile
from workbench_ops import sharding, bundler, daemon, auditor, flow_reviewer, batch_submit, return_sync, triage
from workbench_ops.__main__ import main

UID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
UID2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ROOT = Path(__file__).resolve().parents[1]


class Board(DemandAdapter):
    """Synchronized atomic board shared by simulated machines."""
    def __init__(self, items):
        self.items = {i["demand_id"]: {"status": "open", **deepcopy(i)} for i in items}
        self.mutex, self.list_calls, self.claims, self.releases = Lock(), 0, [], []
        self.before_claim = None

    def list_demands(self, **kwargs):
        self.list_calls += 1
        return [deepcopy(i) for i in self.items.values() if not kwargs.get("status") or i["status"] == kwargs["status"]]

    def get_demand(self, demand_id):
        with self.mutex:
            return deepcopy(self.items[demand_id])

    def claim_demand(self, demand_id, assignee, *, lease_hours=24.0, force=False):
        if self.before_claim:
            result = self.before_claim(demand_id, assignee)
            if result:
                return result
        with self.mutex:
            item = self.items[demand_id]
            assert_claimable(item, assignee, utc_now(), force=force)
            item.update(status="claimed", assignee=assignee, lease_until=compute_lease_until(lease_hours))
            self.claims.append((demand_id, assignee))
            return deepcopy(item)

    def heartbeat_demand(self, demand_id, assignee, *, lease_hours=24.0):
        item = self.get_demand(demand_id)
        if item.get("assignee") != assignee:
            raise DemandConflictError("Lease lost")
        return self.claim_demand(demand_id, assignee, lease_hours=lease_hours)

    def release_demand(self, demand_id, assignee=None, *, force=False):
        with self.mutex:
            item = self.items[demand_id]
            if not force and item.get("assignee") not in (None, assignee):
                raise DemandConflictError("Foreign holder")
            item.update(status="open", assignee=None, lease_until=None)
            self.releases.append((demand_id, force))
            return deepcopy(item)

    def close_demand(self, demand_id, status, **kwargs):
        with self.mutex:
            self.items[demand_id].update(status=status, **kwargs)
            return deepcopy(self.items[demand_id])


class TempRoot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="module-d-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, rel, value):
        path = self.root / rel
        atomic_json(path, value)
        return path

    def read(self, path):
        return json.loads(Path(path).read_text())

    def reviewed(self, did="CARD", **extra):
        run = self.root / "workspace/runs" / did
        path = run / "work/process.json"
        atomic_json(path, {"processDataSet": {"inventory": [1, 2]}})
        atomic_json(run / "work/evidence-anchors.json", {"page": 3, "denominator": "one kilogram"})
        atomic_json(run / "work/sources/source.json", {"primary_inventory": [1, 2]})
        snapshot = create_signed_snapshot(run, [path])
        atomic_json(run / "review-verdict.json", {"verdict": "PASS", "snapshot_sha256": snapshot["snapshot_sha256"],
            "author_family": "openai", "reviewer_family": "google", "author_model": "a-model", "reviewer_model": "b-model"})
        return {"demand_id": did, "state": 0, "run_dir": str(run), "high_risk": True,
                "author_family": "openai", "reviewer_family": "google", "snapshot_sha256": snapshot["snapshot_sha256"], **extra}

    def pools(self, families=("google", "third", "openai")):
        self.write(".control/pools.json", {"pools": {family: {"engine": "codex", "family": family,
            "allowed_roles": ["author", "reviewer", "auditor"], "slots": 1, "default_model": family + "-model"} for family in families}})

    def audit_executor(self, verdict="PASS", *, tamper=False):
        def executor(root, spec):
            answer = {k: v["const"] for k, v in spec.output_schema["properties"].items() if "const" in v}
            answer.update(verdict=verdict, findings=[] if verdict == "PASS" else [{"blocking": True, "detail": "Wrong source denominator"}])
            def engine(cmd, **kwargs):
                atomic_json(Path(cmd[cmd.index("-o") + 1]), answer)
                if tamper:
                    (spec.snapshot_dir / "snapshot/process.json").write_text("{}")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return run_attempt(root, spec, runner=engine)
        return executor

    def flow(self, did="FLOW", uid=UID, **extra):
        path = self.write("candidates/" + did + ".json", {"flowDataSet": {
            "flowInformation": {"dataSetInformation": {"common:UUID": uid}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}}}})
        return {"demand_id": did, "status": "flow_pending", "uuid": uid, "path": str(path),
                "name": "Steam", "ref_unit": "kg", "canonical_flow_id": "steam", **extra}

    def submission(self, did, **extra):
        return {"demand_id": did, "state": 0, "audit_passed": True, "referenced_flows": [UID], **extra}


class ShardingBundleTests(TempRoot):
    def test_sha256_stability_precedence_and_partition_preserve_order(self):
        item = {"demand_id": "D", "coupling_group": "C", "work_bundle": "W", "scc_id": "S"}
        self.assertEqual(sharding.coupling_key(item), "S")
        for field, expected in (("scc_id", "W"), ("work_bundle", "C"), ("coupling_group", "D")):
            item.pop(field)
            self.assertEqual(sharding.coupling_key(item), expected)
        items = [{"demand_id": str(i), "scc_id": "S" if i % 2 else "T"} for i in range(20)]
        for count in (1, 2, 7, 64):
            all_parts = [sharding.filter_shard_demands(items, shard_index=n, total_shards=count) for n in range(count)]
            self.assertEqual(sum(map(len, all_parts)), len(items))
            self.assertEqual(sharding.assign_shard("S", count), int(hashlib.sha256(b"S").hexdigest(), 16) % count)
            for part in all_parts:
                self.assertEqual(part, [i for i in items if i in part])
        for index, total in ((-1, 2), (2, 2), (0, 0), (True, 2)):
            with self.assertRaises(ValueError):
                sharding.filter_shard_demands([], shard_index=index, total_shards=total)
        groups = bundler.group_coupled_demands(items)
        self.assertEqual(groups, bundler.group_coupled_demands(list(reversed(items))))
        self.assertEqual(len(groups), 2)

    def test_multimachine_simultaneous_preflight_never_splits_coupled_group(self):
        members = ["C" + str(i) for i in range(8)]
        barrier, counts, count_lock = Barrier(6), {}, Lock()
        class RacingBoard(Board):
            def get_demand(self, demand_id):
                snapshot = super().get_demand(demand_id)
                with count_lock:
                    tid = get_ident()
                    counts[tid] = counts.get(tid, 0) + 1
                    rendezvous = counts[tid] == len(members)
                if rendezvous:
                    barrier.wait(timeout=10)
                return snapshot
        board = RacingBoard([{"demand_id": did, "scc_id": "group"} for did in members])
        def worker(n):
            try:
                return bundler.claim_local_bundle(self.root / str(n), board, list(reversed(members)) if n % 2 else members,
                                                  assignee="worker" + str(n))
            except bundler.BundleClaimConflict:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(worker, range(6)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(len({i["assignee"] for i in board.items.values()}), 1)
        self.assertTrue(all(i["status"] == "claimed" for i in board.items.values()))

    def test_partial_claim_error_and_foreign_readback_roll_back_every_success(self):
        for wrong_readback in (False, True):
            board = Board([{"demand_id": "A"}, {"demand_id": "B"}])
            def conflict(did, owner):
                if did == "B":
                    if wrong_readback:
                        return {"demand_id": did, "status": "claimed", "assignee": "someone-else"}
                    raise DemandConflictError("simulated race")
            board.before_claim = conflict
            with self.assertRaises(bundler.BundleClaimConflict) as caught:
                bundler.claim_local_bundle(self.root / str(wrong_readback), board, ["B", "A"], assignee="alice")
            self.assertEqual(caught.exception.rolled_back_ids, ["A"])
            self.assertEqual(caught.exception.failure["demand_id"], "B")
            self.assertTrue(all(i["status"] == "open" for i in board.items.values()))

    def test_preflight_active_closed_blocked_expired_and_local_artifacts(self):
        for status, lease in (("claimed", compute_lease_until(1)), ("open", compute_lease_until(1)), ("blocked", None), ("draft_for_review", None)):
            board = Board([{"demand_id": "A"}, {"demand_id": "B", "status": status, "lease_until": lease, "assignee": "bob"}])
            with self.assertRaises(bundler.BundleClaimConflict):
                bundler.claim_local_bundle(self.root, board, ["A", "B"], assignee="alice")
            self.assertEqual(board.claims, [])
        board = Board([{"demand_id": "A", "status": "claimed", "assignee": "old", "lease_until": format_utc(utc_now() - timedelta(hours=1))}])
        manifest = bundler.claim_local_bundle(self.root, board, ["A"], assignee="alice", decision_sheet={"allocation": "mass"})
        bid = manifest["bundle_id"]
        self.assertTrue((self.root / "workspace/bundles" / bid / "bundle.json").is_file())
        self.assertEqual(bundler.load_shared_decision_sheet(self.root, bid), {"allocation": "mass"})
        bundler.save_shared_decision_sheet(self.root, bid, {"allocation": "energy"})
        self.assertEqual(bundler.load_shared_decision_sheet(self.root, bid)["allocation"], "energy")
        self.assertEqual(bundler.release_local_bundle(self.root, board, bid)["status"], "released")
        self.assertEqual(bundler.release_local_bundle(self.root, board, bid)["released_ids"], [])
        with self.assertRaises(ValueError):
            bundler.save_shared_decision_sheet(self.root, "../escape", {})

    def test_rollback_failure_is_durable_and_release_refuses_unknown_write(self):
        board = Board([{"demand_id": "A"}, {"demand_id": "B"}])
        board.before_claim = lambda did, _: {"assignee": "other"} if did == "B" else None
        with patch.object(board, "release_demand", side_effect=DemandConflictError("network unavailable")):
            with self.assertRaises(bundler.BundleClaimConflict) as error:
                bundler.claim_local_bundle(self.root, board, ["A", "B"], assignee="alice", bundle_id="pair")
        self.assertIn("A", error.exception.rollback_errors)
        self.assertEqual(self.read(self.root / "workspace/bundles/pair/bundle.json")["status"], "rollback_pending")
        mark_pending_reconcile(self.root / "workspace/runs/A", "process_create", "unknown")
        result = bundler.release_local_bundle(self.root, board, "pair")
        self.assertEqual(result["status"], "release_pending")
        self.assertEqual(board.get_demand("A")["status"], "claimed")


class SchedulerTests(TempRoot):
    def cycle(self, board, **kwargs):
        return daemon.run_scheduler_cycle(self.root, board, machine_id="machine", assignee="alice", **kwargs)

    def test_single_lock_prevents_second_board_pull(self):
        entered, finish = Event(), Event()
        board = Board([{"demand_id": "A"}])
        def pipeline(*args, **kwargs):
            entered.set()
            if not finish.wait(10):
                raise TimeoutError("test synchronization failed")
            return {"status": "draft_for_review", "state": 0}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.cycle, board, pipeline_runner=pipeline)
            self.assertTrue(entered.wait(10))
            try:
                self.assertEqual(self.cycle(board, pipeline_runner=pipeline)["status"], "busy")
                self.assertEqual(board.list_calls, 1)
            finally:
                finish.set()
            self.assertEqual(first.result()["items"][0]["result"]["state"], 0)

    def test_shard_triage_group_skip_legacy_and_both_modes(self):
        shard = sharding.assign_shard("group", 2)
        other = next(str(n) for n in range(100) if sharding.assign_shard(str(n), 2) != shard)
        board = Board([{"demand_id": "A", "scc_id": "group"}, {"demand_id": "B", "scc_id": "group"},
            {"demand_id": "OTHER", "scc_id": other}, {"demand_id": "RED", "work_mode": "console_or_deferred"},
            {"demand_id": "LEGACY", "legacy": True, "ef31_protected": True}])
        runner = Mock(return_value={"status": "draft_for_review", "state": 0})
        result = self.cycle(board, shard_index=shard, total_shards=2, pipeline_runner=runner,
                            decision_sheets={"group": {"boundary": "shared"}})
        self.assertEqual({c.args[1] for c in runner.call_args_list}, {"A", "B"})
        self.assertEqual(board.list_calls, 1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.read(self.root / "workspace/runs/A/input/shared-decision-sheet.json"), {"boundary": "shared"})
        board = Board([{"demand_id": "C"}])
        self.cycle(board, mode="review-first", pipeline_runner=runner)
        self.assertEqual(runner.call_args.kwargs["mode"], "review-first")

    def test_hidden_occupied_member_blocks_whole_group_and_conflict_does_not_crash_other_bundle(self):
        board = Board([{"demand_id": "A", "scc_id": "G"}, {"demand_id": "B", "scc_id": "G", "status": "claimed", "assignee": "bob"},
                       {"demand_id": "C"}])
        runner = Mock(return_value={"state": 0})
        self.cycle(board, pipeline_runner=runner)
        self.assertEqual([c.args[1] for c in runner.call_args_list], ["C"])
        board = Board([{"demand_id": "X"}, {"demand_id": "Y"}])
        with patch("workbench_ops.daemon.claim_local_bundle", side_effect=[bundler.BundleClaimConflict("race"),
                {"bundle_id": "local", "items": [{"demand_id": "Y"}]}]):
            self.assertEqual(len(self.cycle(board, pipeline_runner=runner)["items"]), 1)

    def test_production_submission_is_a_hard_error_and_global_stop(self):
        for action in (["review", "submit"], {"from": 0, "to": 20}, {"state": 20}, "0→20"):
            with self.assertRaises(daemon.ProductionBoundaryError):
                daemon.assert_production_no_submit(action)
        daemon.assert_production_no_submit({"state": 0, "status": "draft_for_review"})
        with self.assertRaises(daemon.ProductionBoundaryError):
            self.cycle(Board([{"demand_id": "A"}]), pipeline_runner=lambda *a, **k: {"state": 20})
        with self.assertRaises(cb.EmergencyStopError):
            self.cycle(Board([]), pipeline_runner=Mock())

    def test_l0_integrity_checks_full_tree_and_rejects_partial_tree(self):
        for rel in mg.L0_PROTECTED_RELPATHS:
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, target)
        def tamper(*args, **kwargs):
            (self.root / "bin/env_run.py").write_text("changed")
            return {"state": 0}
        with self.assertRaises(mg.MetaGateViolation):
            self.cycle(Board([{"demand_id": "A"}]), pipeline_runner=tamper)
        (self.root / "bin/env_run.py").unlink()
        with self.assertRaises(mg.MetaGateViolation):
            self.cycle(Board([]), pipeline_runner=Mock())

    def test_local_lane_breaker_pauses_only_affected_bundle(self):
        cfg = {"local_breaker": {"consecutive_failure_limit": 1}}
        self.write(".control/autopilot.json", cfg)
        # A synthetic config-only root is a partial L0 installation; use a full
        # fixture, as production does, rather than weakening the meta gate.
        for rel in mg.L0_PROTECTED_RELPATHS:
            if rel == ".control/autopilot.json":
                continue
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, target)
        cb.record_scoped_outcome(self.root, "lane:chemical", ok=False, audit_ok=False)
        board = Board([{"demand_id": "CHEM", "lane": "chemical"}, {"demand_id": "STEEL", "lane": "steel"}])
        runner = Mock(return_value={"state": 0})
        self.cycle(board, pipeline_runner=runner)
        self.assertEqual([c.args[1] for c in runner.call_args_list], ["STEEL"])

    def test_scheduler_runs_real_module_c_pipe_in_both_modes_without_submission(self):
        from agent_execution.pipeline import execute_card_pipeline
        self.pools()
        board = Board([{"demand_id": "AUTO"}, {"demand_id": "FIRST"}])
        writer = Mock()
        def persist(did, summary, **kwargs):
            self.assertTrue(kwargs["require_snapshot_verdict"])
            board.close_demand(did, "draft_for_review", result_ref=UID + "@01.01.000")
            return {"disposition": "draft_for_review"}
        writer.persist_buildable_card.side_effect = persist
        def executor(root, spec):
            def engine(cmd, **kwargs):
                if spec.role == "author":
                    atomic_json(spec.work_dir / "process_candidate.json", {"processDataSet": {}})
                    answer = {"candidate_paths": ["process_candidate.json"]}
                else:
                    binding = json.loads(spec.prompt.split("Required exact binding:\n")[1])
                    answer = {"schema": "tiangong-lca-workbench.review-verdict.v1", **binding, "verdict": "PASS",
                              "material_issues": [], "non_blocking_notes": [], "summary": "Read-only scientific review"}
                atomic_json(Path(cmd[cmd.index("-o") + 1]), answer)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return run_attempt(root, spec, runner=engine)
        def pipeline(root, did, **kwargs):
            return execute_card_pipeline(root, did, **kwargs, executor=executor, persister=writer,
                gate=lambda _: {"ok": True}, prefer_author_pool="openai")
        auto = self.cycle(board, pipeline_runner=pipeline)
        self.assertTrue(all(i["result"]["status"] == "draft_for_review" for i in auto["items"]))
        self.assertEqual(writer.persist_buildable_card.call_count, 2)
        board = Board([{"demand_id": "PREVIEW"}])
        preview = self.cycle(board, pipeline_runner=pipeline, mode="review-first")
        self.assertEqual(preview["items"][0]["result"]["status"], "reviewing")
        self.assertEqual(writer.persist_buildable_card.call_count, 2)


class AuditorTests(TempRoot):
    def test_all_high_risk_and_at_least_ten_percent_seeded_random(self):
        regular = [{"demand_id": "R%03d" % n} for n in range(93)]
        risky = [{"demand_id": "H1", "high_risk": True}, {"demand_id": "H2", "risk_tier": "high"},
                 {"demand_id": "H3", "arbiter_adopted": True}, {"demand_id": "H4", "tags": ["elevated"]}]
        sample = auditor.select_audit_sample(regular + risky)
        self.assertEqual(sample, auditor.select_audit_sample(list(reversed(regular + risky))))
        self.assertEqual(len(sample), 14)
        self.assertTrue(all(r in sample for r in risky))
        self.assertEqual(len(auditor.select_audit_sample([{"demand_id": "one"}])), 1)

    def test_third_family_readonly_pass_and_archived_source_support(self):
        self.pools()
        card = self.reviewed()
        archive = self.root / "workspace/archive/draft-saved/CARD"
        archive.parent.mkdir(parents=True)
        shutil.move(card["run_dir"], archive)
        card["run_dir"] = str(archive)
        observed = []
        real = self.audit_executor()
        def executor(root, spec):
            observed.append(spec)
            return real(root, spec)
        result = auditor.run_audit_cycle(self.root, Board([card]), [card], executor=executor)
        self.assertEqual(result["passed"], 1)
        self.assertEqual(observed[0].role, "auditor")
        self.assertEqual(result["reports"][0]["auditor_family"], "third")
        self.assertEqual(self.read(archive / "audit-report.json")["snapshot_sha256"], card["snapshot_sha256"])
        self.assertTrue(card["submit_eligible"])

    def test_failure_revokes_eligibility_counts_audit_failure_and_requeues(self):
        self.pools()
        card = self.reviewed(submit_eligible=True, author_pool="openai")
        board = Board([{**card, "status": "draft_for_review"}])
        with patch("workbench_ops.auditor.record_scoped_outcome", wraps=auditor.record_scoped_outcome) as record:
            result = auditor.run_audit_cycle(self.root, board, [card], executor=self.audit_executor("FAIL"))
        self.assertFalse(card["submit_eligible"])
        self.assertTrue(record.call_args.kwargs["audit_failed"])
        self.assertEqual(record.call_args.kwargs["scope"], "pool:openai")
        state = cb.check_dispatch_allowed(self.root, "pool:openai")
        self.assertEqual(state["audit_failure_rate"], 1)
        self.assertFalse(state["outcomes"][-1]["audit_ok"])
        self.assertEqual(board.get_demand("CARD")["status"], "open")
        self.assertTrue(result["reports"][0]["requeued"])
        self.assertFalse(self.read(Path(card["run_dir"]) / "audit-report.json")["submit_eligible"])

    def test_same_family_rejected_and_two_families_can_fallback_to_reviewer(self):
        self.pools(("google", "openai"))
        card = self.reviewed()
        self.assertEqual(auditor.run_audit_cycle(self.root, Board([card]), [card], executor=self.audit_executor())["reports"][0]["auditor_family"], "google")
        fake = {"name": "openai", "family": "openai", "engine": "codex", "default_model": "a-model"}
        executor = Mock()
        with patch("workbench_ops.auditor.select_pool", return_value=fake):
            result = auditor.run_audit_cycle(self.root, Board([card]), [card], executor=executor)
        executor.assert_not_called()
        self.assertEqual(result["failed"], 1)
        self.pools()
        from agent_execution.pools import load_pools_config, reserve_pool
        third = {"name": "third", **load_pools_config(self.root)["pools"]["third"]}
        with reserve_pool(self.root, third):
            result = auditor.run_audit_cycle(self.root, Board([card]), [card], executor=executor)
        executor.assert_not_called()
        self.assertEqual(result["failed"], 1)

    def test_tampered_snapshot_or_readonly_input_and_execution_error_fail_closed(self):
        self.pools()
        for did, mode in (("TAMPER", "snapshot"), ("INPUT", "input"), ("ERROR", "error")):
            card = self.reviewed(did)
            executor = self.audit_executor(tamper=mode == "input")
            if mode == "snapshot":
                next((Path(card["run_dir"]) / "snapshots").glob("*/process.json")).write_text("{}")
            elif mode == "error":
                executor = Mock(side_effect=RuntimeError("engine unavailable"))
            result = auditor.run_audit_cycle(self.root, Board([card]), [card], executor=executor)
            self.assertEqual(result["failed"], 1)
            self.assertFalse(card["submit_eligible"])

    def test_spoofed_author_identity_and_unknown_write_never_dispatch(self):
        self.pools()
        card = self.reviewed(author_family="spoofed-family")
        executor = Mock(side_effect=AssertionError("must not dispatch"))
        result = auditor.run_audit_cycle(self.root, Board([card]), [card], executor=executor)
        self.assertEqual(result["failed"], 1)
        executor.assert_not_called()
        pending = self.reviewed("PENDING")
        board = Board([pending])
        mark_pending_reconcile(Path(pending["run_dir"]), "process_create", "unknown write")
        auditor.run_audit_cycle(self.root, board, [pending], executor=executor)
        self.assertEqual(board.releases, [])
        executor.assert_not_called()
        submitted = self.reviewed("SUBMITTED")
        board = Board([submitted])
        self.write("workspace/runs/SUBMITTED/submission-receipt.json", {"state": 20, "review_id": "in-flight"})
        auditor.run_audit_cycle(self.root, board, [submitted], executor=executor)
        self.assertEqual(board.releases, [])
        executor.assert_not_called()


class FlowAndBatchTests(TempRoot):
    def gate(self, paths, **kwargs):
        self.assertEqual(kwargs["role"], "flow_reviewer")
        return {"ok": True, "files": [{"ok": True, "sdk": {"ok": True}, "cli": {"passed": True},
                                      "hygiene_issues": [], "redline_issues": []}]}

    def plan(self, candidates, **kwargs):
        return batch_submit.plan_batch_submission(self.root, candidates, flow_states={UID: 100},
            in_review_count=kwargs.get("in_review_count", 0), max_in_review_watermark=kwargs.get("watermark", 10))

    def test_flow_dedup_by_canonical_cas_name_unit_uuid_and_promote_four_gates(self):
        for existing, change in (({"canonical_flow_id": "steam", "uuid": UID2}, {}),
                ({"cas": "1-2-3", "unit": "kg", "uuid": UID2}, {"cas": "1-2-3"}),
                ({"name": "STEAM", "unit": "kg", "uuid": UID2}, {}), ({"uuid": UID}, {})):
            promoter = Mock()
            result = flow_reviewer.run_flow_review_cycle(self.root, [self.flow(**change)], existing_flows=[existing], promoter=promoter)
            self.assertEqual(result["items"][0]["decision"], "flow_reuse")
            promoter.assert_not_called()
        promoter = Mock(return_value={"state": 100, "uuid": UID})
        result = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], validator=self.gate, promoter=promoter)
        self.assertEqual(result["items"][0]["decision"], "flow_st100")
        promoter.assert_called_once()
        from flow_registry import load_overlay, resolve_overlay_path
        entry = load_overlay(resolve_overlay_path(self.root))[0]["steam"]
        self.assertEqual((entry["status"], entry["review_status"]), ("state100_published", "lead_verified"))
        again = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], promoter=Mock())
        self.assertEqual(again["items"][0]["decision"], "flow_reuse")

    def test_flow_failed_gate_and_protected_redline_never_promote(self):
        promoter = Mock()
        result = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], validator=lambda *a, **k: {"ok": False}, promoter=promoter)
        self.assertEqual(result["counts"]["flow_rejected"], 1)
        banned = self.flow("BANNED", "31fba8ef-0000-0000-0000-000000000000")
        result = flow_reviewer.run_flow_review_cycle(self.root, [banned], validator=self.gate, promoter=promoter)
        self.assertEqual(result["counts"]["flow_rejected"], 1)
        result = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()],
            validator=lambda *a, **k: {"ok": True, "files": [{"ok": True, "sdk": {"ok": False}}]}, promoter=promoter)
        self.assertEqual(result["counts"]["flow_rejected"], 1)
        promoter.assert_not_called()

    def test_flow_locked_public_catalog_reuse_and_unknown_promotion_no_replay(self):
        path = self.root / "workspace/references/flow-lock-v2/01_final_locked_flow_catalog_v2.csv"
        path.parent.mkdir(parents=True)
        path.write_text("canonical_flow_id,final_flow_key,locked_ref_unit,closure_status\n"
                        f"steam,{UID2}@01.01.000,kg,LIVE_ST100\n")
        promoter = Mock()
        result = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], promoter=promoter)
        self.assertEqual(result["items"][0]["reuse_uuid"], UID2)
        promoter.assert_not_called()
        path.unlink()
        promoter.side_effect = OSError("Lost promotion response")
        flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], validator=self.gate, promoter=promoter)
        again = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], validator=self.gate, promoter=promoter)
        self.assertEqual(again["counts"]["flow_rejected"], 1)
        self.assertEqual(promoter.call_count, 1)

    def test_role_cli_guards_forward_exact_role_and_deny_other_mutations(self):
        with patch("workbench_ops._common.check_public_cli_command") as check:
            flow_reviewer.assert_flow_review_command(self.root, ["dataset", "flow", "create"])
            self.assertEqual(check.call_args.kwargs["role"], "flow_reviewer")
            batch_submit.assert_batch_submit_command(self.root, ["dataset", "review", "submit"])
            self.assertEqual(check.call_args.kwargs["role"], "batch_submitter")
        for verb in ("create", "save", "delete", "publish"):
            with self.assertRaises(PermissionError):
                batch_submit.assert_batch_submit_command(self.root, ["dataset", "process", verb])
            with self.assertRaises(PermissionError):
                flow_reviewer.assert_flow_review_command(self.root, ["dataset", "process", verb])
        for verb in ("delete", "publish"):
            with self.assertRaises(PermissionError):
                flow_reviewer.assert_flow_review_command(self.root, ["dataset", "flow", verb])

    def test_submission_all_filters_and_audit_report_revocation_precedence(self):
        good = self.submission("GOOD")
        pending = self.submission("PENDING")
        mark_pending_reconcile(self.root / "workspace/runs/PENDING", "process_create", "unknown")
        report_card = self.submission("REPORT", run_dir="workspace/runs/REPORT", submit_eligible=True)
        self.write("workspace/runs/REPORT/audit-report.json", {"submit_eligible": False})
        self.write("workspace/runs/STALE/audit-report.json", {"submit_eligible": False})
        items = [good, pending, report_card, self.submission("IN_REVIEW", state=20), self.submission("UNAUDITED", audit_passed=False),
                 self.submission("FLOW_MISSING", referenced_flows=[UID2]), self.submission("STALE")]
        plan = self.plan(items)
        self.assertEqual([c["demand_id"] for c in plan["selected"]], ["GOOD"])
        self.assertEqual(len(plan["rejected"]), 6)
        proof = self.reviewed("REPORT")
        self.write("workspace/runs/REPORT/audit-report.json", {"demand_id": "REPORT", "submit_eligible": True,
            "verdict": "PASS", "snapshot_sha256": proof["snapshot_sha256"]})
        self.assertEqual([c["demand_id"] for c in self.plan([report_card])["selected"]], ["REPORT"])
        next((Path(proof["run_dir"]) / "snapshots").glob("*/process.json")).write_text("tampered")
        self.assertEqual(self.plan([report_card])["selected"], [])

    def test_dag_order_determinism_blocked_upstream_cycles_and_watermark(self):
        items = [self.submission("A-DOWN", upstream_processes=["Z-UP"]), self.submission("Z-UP"), self.submission("M-FREE")]
        order = [i["demand_id"] for i in self.plan(items)["selected"]]
        self.assertEqual(order, ["M-FREE", "Z-UP", "A-DOWN"])
        self.assertEqual(order, [i["demand_id"] for i in self.plan(list(reversed(items)))["selected"]])
        self.assertEqual(len(self.plan(items, in_review_count=9)["selected"]), 1)
        for count in (10, 11):
            plan = self.plan(items, in_review_count=count)
            self.assertTrue(plan["backpressure_paused"])
            self.assertEqual(plan["selected"], [])
        cycle = [self.submission("A", upstream_processes=["B"]), self.submission("B", upstream_processes=["A"]),
                 self.submission("C", upstream_processes=["A"])]
        self.assertEqual(self.plan(cycle)["rejected_cycle"], ["A", "B", "C"])
        self.assertEqual(self.plan(cycle)["selected"], [])
        items[1]["audit_passed"] = False
        self.assertEqual([i["demand_id"] for i in self.plan(items)["selected"]], ["M-FREE"])
        self.assertEqual(self.plan([self.submission("MISSING", upstream_processes=["not-verified"])])["selected"], [])

    def test_submission_readback_receipt_exact_order_and_no_replay_on_unknown(self):
        items = [self.submission("A", upstream_processes=["Z"]), self.submission("Z")]
        observed = []
        def submit(item):
            observed.append(item["demand_id"])
            return {"state": 20, "review_id": "review-" + item["demand_id"]}
        result = batch_submit.run_batch_submit_cycle(self.root, items, flow_states={UID: 100}, in_review_count=0,
            max_in_review_watermark=2, submitter_fn=submit)
        self.assertEqual(observed, ["Z", "A"])
        self.assertEqual(result["in_review_count_after"], 2)
        self.assertEqual(self.read(self.root / "workspace/runs/A/submission-receipt.json")["review_id"], "review-A")
        self.assertEqual(self.plan(items)["selected"], [])
        result = batch_submit.run_batch_submit_cycle(self.root, [self.submission("UNKNOWN")], flow_states={UID: 100},
            in_review_count=0, max_in_review_watermark=2, submitter_fn=lambda _: {"state": 20})
        self.assertTrue(result["failures"][0]["pending_reconcile"])
        self.assertEqual(self.plan([self.submission("UNKNOWN")])["selected"], [])

    def test_flow_audit_batch_integration(self):
        flow = flow_reviewer.run_flow_review_cycle(self.root, [self.flow()], validator=self.gate,
            promoter=lambda _: {"state": 100, "uuid": UID})["items"][0]
        self.pools()
        card = self.reviewed(referenced_flows=[flow["uuid"]])
        auditor.run_audit_cycle(self.root, Board([card]), [card], executor=self.audit_executor())
        result = batch_submit.run_batch_submit_cycle(self.root, [card], flow_states={flow["uuid"]: flow["state"]},
            in_review_count=0, max_in_review_watermark=5, submitter_fn=lambda _: {"state": 20, "review_id": "R-1"})
        self.assertEqual(result["submitted"][0]["review_id"], "R-1")


class ReturnAndTriageTests(TempRoot):
    def test_return_persists_sanitized_feedback_requeues_once_and_revokes_audit(self):
        board = Board([{"demand_id": "A", "status": "draft_for_review"}])
        self.write("workspace/runs/A/audit-report.json", {"submit_eligible": True})
        record = {"demand_id": "A", "return_id": "return1", "review_id": "review1", "previous_state": 20, "current_state": 0,
                  "comments": "Fix\x00 units\x1b\u202e\n" + "x" * 20000}
        state = self.root / "ledger/return_sync_ledger.json"
        first = return_sync.run_return_sync_cycle(self.root, board, [record], state_path=state)
        self.assertEqual(first["requeued"], 1)
        feedback = self.read(self.root / "workspace/runs/A/return-feedback.json")
        self.assertEqual(len(feedback["comments"]), 16000)
        self.assertNotIn("\x00", feedback["comments"])
        self.assertNotIn("\x1b", feedback["comments"])
        self.assertNotIn("\u202e", feedback["comments"])
        self.assertFalse(self.read(self.root / "workspace/runs/A/audit-report.json")["submit_eligible"])
        before = (self.root / "workspace/runs/A/return-feedback.json").read_bytes()
        again = return_sync.run_return_sync_cycle(self.root, board, [record], state_path=state)
        self.assertEqual(again["skipped_duplicate"], 1)
        self.assertEqual(len(board.releases), 1)
        self.assertEqual((self.root / "workspace/runs/A/return-feedback.json").read_bytes(), before)
        self.assertEqual(board.get_demand("A")["status"], "open")

    def test_return_retry_after_lost_response_and_multiple_returns_keep_history(self):
        board = Board([{"demand_id": "A", "status": "draft_for_review"}])
        record = {"demand_id": "A", "return_id": "one", "previous_state": 20, "current_state": 0, "comments": ["Check source"]}
        def lost(did, feedback):
            board.release_demand(did, force=True)
            raise OSError("Lost response")
        result = return_sync.run_return_sync_cycle(self.root, board, [record], requeue_fn=lost)
        self.assertEqual(result["items"][0]["decision"], "requeue_failed")
        return_sync.run_return_sync_cycle(self.root, board, [record], requeue_fn=Mock(side_effect=AssertionError("must not replay")))
        self.assertEqual(len(board.releases), 1)
        return_sync.run_return_sync_cycle(self.root, board, [{**record, "return_id": "two"}])
        self.assertEqual(len(self.read(self.root / "workspace/runs/A/return-feedback.json")["returns"]), 2)
        invalid = return_sync.run_return_sync_cycle(self.root, board, [{**record, "current_state": 100}])
        self.assertEqual(invalid["items"][0]["decision"], "skipped_invalid_transition")

    def test_legacy_three_routes_console_and_unknown_is_not_mechanical(self):
        base = {"demand_id": "A", "primary_inventory_exists": True, "inventory_intact": True, "sources_intact": True}
        cases = [(dict(base, defects=["bilingual", "references", "metadata"]), "mechanical_patch"),
                 (dict(base, inventory_intact=False, defects=["partial_inventory"]), "targeted_source_recheck"),
                 (dict(base, ambiguous_metadata=True), "targeted_source_recheck"),
                 (dict(base, primary_inventory_exists=False), "full_rebuild"),
                 (dict(base, primary_inventory_stale=True), "full_rebuild"),
                 (dict(base, structural_poison=True), "full_rebuild"),
                 (dict(base, ef31_protected=True), "console_blocked"), (dict(base, console_locked=True), "console_blocked"),
                 ({"demand_id": "UNKNOWN"}, "full_rebuild")]
        for record, expected in cases:
            result = triage.triage_legacy_dataset(record)
            self.assertEqual(result["route"], expected)
            self.assertTrue(result["reasons"])
            self.assertTrue(result["estimated_action"])
        batch = triage.triage_backlog_batch([c[0] for c in cases])
        self.assertEqual(sum(batch["counts"].values()), len(cases))

    def test_json_cli_triage_claim_and_plan_only_with_clean_error(self):
        path = self.write("backlog.json", [{"demand_id": "A"}])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["triage", "--root", str(self.root), "--input", str(path)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["counts"]["full_rebuild"], 1)
        board_path = self.root / "board.json"
        FileDemandAdapter(board_path).upsert_demands([{"demand_id": "B"}])
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["bundle-claim", "B", "--root", str(self.root), "--board", str(board_path), "--assignee", "alice"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "claimed")
        candidates = self.write("submit.json", [self.submission("S")])
        states = self.write("states.json", {UID: 100})
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["batch-submit", "--root", str(self.root), "--input", str(candidates), "--flow-states", str(states),
                         "--in-review-count", "0", "--max-in-review-watermark", "5"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["plan_only"])
        self.assertFalse((self.root / "workspace/runs/S/submission-receipt.json").exists())
        out, err = io.StringIO(), io.StringIO()
        self.write("bad.json", {})
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["triage", "--input", str(self.root / "bad.json")])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("JSON array", json.loads(err.getvalue())["message"])


if __name__ == "__main__":
    unittest.main()
