import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import concurrency_guard as cg
import lane_router as lr
import worker_loop as wl
from demand_adapters.file_adapter import FileDemandAdapter


class ConcurrencyGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_slot_cap_ttl_reclaim_heartbeat_and_release(self):
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        s0 = cg.acquire_slot(
            self.root,
            account_key="acct-a",
            owner_id="w0",
            demand_id="D-01",
            max_slots=2,
            ttl_seconds=60,
            now=t0,
        )
        s1 = cg.acquire_slot(
            self.root,
            account_key="acct-a",
            owner_id="w1",
            demand_id="D-02",
            max_slots=2,
            ttl_seconds=60,
            now=t0,
        )
        self.assertEqual(s0["lease"]["slot_index"], 0)
        self.assertEqual(s1["lease"]["slot_index"], 1)
        self.assertEqual(s1["status"]["available_slots"], 0)

        with self.assertRaises(cg.ConcurrencyLimitError):
            cg.acquire_slot(
                self.root,
                account_key="acct-a",
                owner_id="w2",
                demand_id="D-03",
                max_slots=2,
                ttl_seconds=60,
                now=t0 + timedelta(seconds=10),
            )

        # Extend lease 0, let lease 1 expire at t0 + 61s.
        hb = cg.heartbeat_slot(
            self.root,
            account_key="acct-a",
            lease_id=s0["lease"]["lease_id"],
            max_slots=2,
            ttl_seconds=120,
            now=t0 + timedelta(seconds=50),
        )
        self.assertEqual(hb["lease"]["slot_index"], 0)

        s2 = cg.acquire_slot(
            self.root,
            account_key="acct-a",
            owner_id="w2",
            demand_id="D-03",
            max_slots=2,
            ttl_seconds=60,
            now=t0 + timedelta(seconds=61),
        )
        self.assertEqual(s2["lease"]["slot_index"], 1)

        rel = cg.release_slot(
            self.root,
            account_key="acct-a",
            lease_id=s0["lease"]["lease_id"],
            max_slots=2,
            now=t0 + timedelta(seconds=62),
        )
        self.assertTrue(rel["released"])
        self.assertEqual(rel["status"]["active_slots"], 1)

    def test_circuit_breaker_and_429_cooldown_and_reset(self):
        t0 = datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
        st1 = cg.record_outcome(self.root, account_key="acct-b", ok=False, reason="fail1", failure_threshold=3, now=t0)
        st2 = cg.record_outcome(self.root, account_key="acct-b", ok=False, reason="fail2", failure_threshold=3, now=t0)
        self.assertFalse(st1["breaker_open"])
        self.assertFalse(st2["breaker_open"])

        st3 = cg.record_outcome(self.root, account_key="acct-b", ok=False, reason="fail3", failure_threshold=3, now=t0)
        self.assertTrue(st3["breaker_open"])
        with self.assertRaises(cg.CircuitBreakerOpenError):
            cg.assert_can_dispatch(self.root, account_key="acct-b", now=t0 + timedelta(seconds=5))

        cg.reset_breaker(self.root, account_key="acct-b", now=t0 + timedelta(seconds=10))
        ok_status = cg.assert_can_dispatch(self.root, account_key="acct-b", now=t0 + timedelta(seconds=11))
        self.assertFalse(ok_status["breaker_open"])

        cg.record_outcome(
            self.root,
            account_key="acct-b",
            ok=False,
            quota_exhausted=True,
            cooldown_seconds=1800,
            now=t0 + timedelta(seconds=20),
        )
        with self.assertRaises(cg.QuotaCooldownError):
            cg.assert_can_dispatch(self.root, account_key="acct-b", now=t0 + timedelta(seconds=100))

        recovered = cg.assert_can_dispatch(self.root, account_key="acct-b", now=t0 + timedelta(seconds=1821))
        self.assertFalse(recovered["cooldown_active"])

    def test_acquire_slots_batch_atomic_wait_and_fail_fast(self):
        t0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
        held = cg.acquire_slots_batch(
            self.root,
            account_key="acct-batch",
            owner_id="session-1",
            demand_ids=["D-01", "D-02"],
            max_slots=3,
            ttl_seconds=120,
            now=t0,
        )
        self.assertEqual(len(held["leases"]), 2)
        self.assertEqual(held["status"]["available_slots"], 1)

        # Fail fast without partial allocation when batch wants 2 slots and only 1 is free.
        with self.assertRaises(cg.ConcurrencyLimitError):
            cg.acquire_slots_batch(
                self.root,
                account_key="acct-batch",
                owner_id="session-2",
                demand_ids=["D-03", "D-04"],
                max_slots=3,
                wait_seconds=0,
                now=t0,
            )
        self.assertEqual(cg.get_status(self.root, account_key="acct-batch", max_slots=3, now=t0)["active_slots"], 2)

        # Batch wait polls and succeeds cleanly once session-1 releases one of its leases.
        clock = [0.0]
        sleeps: list[float] = []

        def fake_monotonic() -> float:
            return clock[0]

        def fake_sleep(dt: float) -> None:
            sleeps.append(dt)
            clock[0] += dt
            if len(sleeps) == 1:
                cg.release_slot(
                    self.root,
                    account_key="acct-batch",
                    lease_id=held["leases"][0]["lease_id"],
                    max_slots=3,
                    now=t0 + timedelta(seconds=10),
                )

        acquired = cg.acquire_slots_batch(
            self.root,
            account_key="acct-batch",
            owner_id="session-2",
            demand_ids=["D-03", "D-04"],
            max_slots=3,
            wait_seconds=60,
            poll_seconds=15.0,
            now=t0 + timedelta(seconds=10),
            sleep_fn=fake_sleep,
            monotonic_fn=fake_monotonic,
        )
        self.assertEqual(sleeps, [15.0])
        self.assertEqual(len(acquired["leases"]), 2)
        self.assertEqual(acquired["status"]["active_slots"], 3)

        # Clean up held leases and test timeout + fail-fast guards.
        for lease in [held["leases"][1], *acquired["leases"]]:
            cg.release_slot(self.root, account_key="acct-batch", lease_id=lease["lease_id"], max_slots=3, now=t0 + timedelta(seconds=20))

        # Batch larger than max_slots fails immediately with 0 sleeps.
        ff_sleeps: list[float] = []
        with self.assertRaises(cg.ConcurrencyLimitError):
            cg.acquire_slots_batch(
                self.root,
                account_key="acct-batch",
                owner_id="session-3",
                demand_ids=["D-01", "D-02", "D-03", "D-04"],
                max_slots=3,
                wait_seconds=60,
                sleep_fn=ff_sleeps.append,
            )
        self.assertEqual(ff_sleeps, [])

        # Active quota cooldown fails fast with 0 sleeps (never wastes wait_seconds polling).
        cg.record_outcome(
            self.root,
            account_key="acct-batch",
            ok=False,
            quota_exhausted=True,
            cooldown_seconds=1800,
            now=t0 + timedelta(seconds=30),
        )
        with self.assertRaises(cg.QuotaCooldownError):
            cg.acquire_slots_batch(
                self.root,
                account_key="acct-batch",
                owner_id="session-3",
                demand_ids=["D-05"],
                max_slots=3,
                wait_seconds=60,
                now=t0 + timedelta(seconds=31),
                sleep_fn=ff_sleeps.append,
            )
        self.assertEqual(ff_sleeps, [])

        # CLI acquire-batch subcommand smoke test.
        cli_proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "bin" / "concurrency_guard.py"),
                "--root",
                str(self.root),
                "--account-key",
                "acct-cli",
                "--max-slots",
                "4",
                "acquire-batch",
                "--owner-id",
                "cli-owner",
                "--demand-id",
                "D-CLI-1",
                "--demand-id",
                "D-CLI-2",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(cli_proc.returncode, 0, msg=cli_proc.stderr)
        cli_doc = json.loads(cli_proc.stdout)
        self.assertEqual(len(cli_doc["leases"]), 2)


class LaneRouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        wf_dst = self.root / "workflows" / "demand-batch-loop"
        wf_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "workflows" / "demand-batch-loop", wf_dst)
        self.board_path = self.root / "workspace" / "inbox" / "demands.json"
        self.board_path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_five_lane_partition_zero_overlap_and_odd_even_split(self):
        cfg = lr.load_lanes_config(self.root)
        operator_lanes = [f"lane-{i}" for i in range(1, 6)]
        seen_bundles: list[str] = []
        for lname in operator_lanes:
            bundles = cfg["lanes"][lname]["work_bundles"]
            self.assertEqual(len(set(bundles) & set(seen_bundles)), 0, f"Duplicate bundle in {lname}")
            seen_bundles.extend(bundles)
        self.assertEqual(
            set(seen_bundles),
            {
                "01-公用工程与末端处置底座",
                "02-钢铁合金与金属制品链",
                "03-铝铜与特种有色金属链",
                "04-氟化工硅材与光伏电子链",
                "05-芳烃烯烃与高分子合成链",
                "06-无机酸碱盐与精细助剂链",
                "07-油品溶剂涂料与胶粘剂链",
                "08-建材矿产与无机非金属链",
                "09-农林发酵与纸木包装链",
            },
        )

        demands = [
            {
                "demand_id": "P2-W1-001",
                "title": "Steam utility CN",
                "domain": "phase2-gap-closure",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "01-公用工程与末端处置底座",
                "build_wave": "Wave_1",
                "closure_status": "TO_BUILD",
                "demand_edges": 5,
            },
            {
                "demand_id": "P2-W1-002",
                "title": "Corrugated paper CN",
                "domain": "phase2-gap-closure",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "09-农林发酵与纸木包装链",
                "build_wave": "Wave_1",
                "closure_status": "TO_BUILD",
                "demand_edges": 4,
            },
            {
                "demand_id": "P2-W1-003",
                "title": "Steel billet CN",
                "domain": "phase2-gap-closure",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "02-钢铁合金与金属制品链",
                "build_wave": "Wave_1",
                "closure_status": "TO_BUILD",
                "demand_edges": 6,
            },
            {
                "demand_id": "P2-W1-004",
                "title": "Aluminum ingot CN",
                "domain": "phase2-gap-closure",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "03-铝铜与特种有色金属链",
                "build_wave": "Wave_1",
                "closure_status": "TO_BUILD",
                "demand_edges": 3,
            },
            {
                "demand_id": "P2-W1-005",
                "title": "Package-managed card excluded",
                "domain": "phase2-gap-closure",
                "priority": "P0",
                "status": "open",
                "target_type": "process",
                "work_bundle": "01-公用工程与末端处置底座",
                "build_wave": "Wave_1",
                "closure_status": "TO_BUILD",
                "source_hints": ["package:PKG-TEST-01"],
            },
            {
                "demand_id": "P2-ELEC-006",
                "title": "Grid mix 2023 CN",
                "domain": "electricity-2023",
                "priority": "P0",
                "status": "open",
                "target_type": "process",
                "work_bundle": "10-电力2023专题",
                "build_wave": "Electricity-2023",
                "closure_status": "ELECTRICITY",
            },
        ]
        FileDemandAdapter(self.board_path).upsert_demands(demands, merge=False)

        lane_ids: dict[str, set[str]] = {}
        for lname in operator_lanes:
            plan = lr.plan_lane_batch(
                self.root,
                lane=lname,
                limit=20,
                adapter_name="file",
                board_path=self.board_path,
            )
            ids = {x["demand_id"] for x in plan["green_auto"] + plan["yellow_lead"] + plan["red_console"]}
            lane_ids[lname] = ids
            self.assertNotIn("P2-W1-005", ids)
            self.assertNotIn("P2-ELEC-006", ids)

        self.assertEqual(lane_ids["lane-1"], {"P2-W1-001"})
        self.assertEqual(lane_ids["lane-2"], {"P2-W1-002"})
        self.assertEqual(lane_ids["lane-4"], {"P2-W1-003", "P2-W1-004"})

        odd_plan = lr.plan_lane_batch(
            self.root, lane="lane-4", parity="odd", limit=20, adapter_name="file", board_path=self.board_path
        )
        even_plan = lr.plan_lane_batch(
            self.root, lane="lane-4", parity="even", limit=20, adapter_name="file", board_path=self.board_path
        )
        self.assertEqual([x["demand_id"] for x in odd_plan["green_auto"]], ["P2-W1-003"])
        self.assertEqual([x["demand_id"] for x in even_plan["green_auto"]], ["P2-W1-004"])

        lead_plan = lr.plan_lane_batch(
            self.root, lane="lane-lead", limit=20, adapter_name="file", board_path=self.board_path
        )
        self.assertEqual([x["demand_id"] for x in lead_plan["green_auto"]], ["P2-ELEC-006"])

    def test_tricolor_pre_flight_triage(self):
        console_schema = json.loads((ROOT / "schemas" / "console-action.schema.json").read_text(encoding="utf-8"))
        guardrails = {
            "held_m3_keys": set(),
            "held_m3_uuids": {"dead0001-0000-0000-0000-000000000001"},
            "banned_generic_waste_prefixes": ("31fba8ef-",),
            "poisoned_flows": set(),
            "excluded_flow_keys": set(),
            "excluded_flow_uuids": set(),
        }

        red_cases = [
            {
                "demand_id": "R-01",
                "title": "Needs version upgrade",
                "flow_status": "需Console先升版本",
                "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                "scope_summary": "CN process",
            },
            {
                "demand_id": "R-02",
                "title": "Avoid flow list hit",
                "target_ref": "22222222-2222-2222-2222-222222222222@01.00.000",
                "scope_summary": "CN process",
            },
            {
                "demand_id": "R-03",
                "title": "Non-CN grid proxy",
                "scope_summary": "Electricity medium voltage (KR) from South Korea",
            },
            {
                "demand_id": "R-04",
                "title": "Freight transport",
                "scope_summary": "单位=kg; transport factor per tkm",
            },
            {
                "demand_id": "R-05",
                "title": "Banned generic waste",
                "target_ref": "31fba8ef-0000-0000-0000-000000000001@01.00.000",
                "scope_summary": "CN waste",
            },
        ]
        for item in red_cases:
            res = lr.triage_demand(
                item,
                role="operator",
                guardrails=guardrails,
                avoid_flow_uuids={"22222222-2222-2222-2222-222222222222"},
            )
            self.assertEqual(res["triage"], "red_console", msg=f"{item['demand_id']} got {res}")
            jsonschema.validate(instance=res["console_action_needed"], schema=console_schema)

        yellow_hub = lr.triage_demand(
            {"demand_id": "Y-01", "title": "Steam super hub", "demand_edges": 25, "scope_summary": "CN steam"},
            role="operator",
            super_hub_edge_threshold=20,
        )
        self.assertEqual(yellow_hub["triage"], "yellow_lead")
        self.assertEqual(yellow_hub["reason_code"], "escalate:super-hub-threshold")

        yellow_new_flow = lr.triage_demand(
            {"demand_id": "Y-02", "title": "New flow", "flow_status": "缺UUID（随Process新建）", "scope_summary": "CN"},
            role="operator",
        )
        self.assertEqual(yellow_new_flow["triage"], "yellow_lead")
        self.assertEqual(lr.triage_demand({"demand_id": "Y-02", "title": "New flow", "flow_status": "缺UUID（随Process新建）", "scope_summary": "CN"}, role="lead")["triage"], "green_auto")

        yellow_poisoned = lr.triage_demand(
            {"demand_id": "Y-03", "title": "Poisoned QRef replacement", "closure_status": "POISONED_REPLACE", "scope_summary": "CN"},
            role="operator",
        )
        self.assertEqual(yellow_poisoned["triage"], "yellow_lead")
        self.assertEqual(yellow_poisoned["reason_code"], "escalate:special-topic-or-model")
        self.assertEqual(
            lr.triage_demand(
                {"demand_id": "Y-03", "title": "Poisoned QRef replacement", "closure_status": "POISONED_REPLACE", "scope_summary": "CN"},
                role="lead",
            )["triage"],
            "green_auto",
        )

        green_proc = lr.triage_demand(
            {"demand_id": "G-01", "title": "Chlorine production", "closure_status": "TO_BUILD", "scope_summary": "CN"},
            role="operator",
        )
        self.assertEqual(green_proc["triage"], "green_auto")
        self.assertEqual(green_proc["prompt_template"], "workflows/demand-batch-loop/prompts/author_process.md")

        green_waste = lr.triage_demand(
            {"demand_id": "G-02", "title": "Industrial wastewater", "closure_status": "WASTE_HUB", "scope_summary": "CN"},
            role="operator",
        )
        self.assertEqual(green_waste["triage"], "green_auto")
        self.assertEqual(green_waste["prompt_template"], "workflows/demand-batch-loop/prompts/author_waste.md")


class WorkerLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        wf_dst = self.root / "workflows" / "demand-batch-loop"
        wf_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / "workflows" / "demand-batch-loop", wf_dst)
        for rel in (
            "workspace/inbox",
            "workspace/runs",
            "workspace/archive/completed",
            "workspace/archive/draft-saved",
            "workspace/archive/abandoned",
        ):
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        self.board_path = self.root / "workspace" / "inbox" / "demands.json"
        self.adapter = FileDemandAdapter(self.board_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _base_card(self, did: str, **overrides) -> dict:
        card = {
            "demand_id": did,
            "title": f"Unit process {did} (CN)",
            "domain": "phase2-gap-closure",
            "priority": "P1",
            "status": "open",
            "target_type": "process",
            "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
            "work_bundle": "01-公用工程与末端处置底座",
            "build_wave": "Wave_1",
            "closure_status": "TO_BUILD",
            "demand_edges": 3,
            "scope_summary": "CN unit process",
            "acceptance_criteria": "Balanced inputs and outputs",
        }
        card.update(overrides)
        return card

    def test_worker_loop_tri_color_triage_and_green_completion(self):
        console_schema = json.loads((ROOT / "schemas" / "console-action.schema.json").read_text(encoding="utf-8"))
        self.adapter.upsert_demands(
            [
                self._base_card("P2-W1-001", priority="P0", flow_status="需Console先升版本", demand_edges=8),
                self._base_card("P2-W1-002", priority="P0", demand_edges=25),
                self._base_card("P2-W1-003", priority="P1", demand_edges=4),
            ],
            merge=False,
        )

        seen_prompts: list[tuple[str, str]] = []

        def fake_dispatch(root, *, backend, demand_id, lane, prompt_text, **kwargs):
            seen_prompts.append((demand_id, prompt_text))
            out_dir = root / "workspace" / "runs" / demand_id
            (out_dir / "OUTCOME.json").write_text(
                json.dumps(
                    {
                        "schema": "tiangong-lca-workbench.outcome.v1",
                        "demand_id": demand_id,
                        "status": "draft_for_review",
                        "closed_at": datetime.now(timezone.utc).isoformat(),
                        "board_confirmed": True,
                        "summary": "Mocked complete unit process",
                    }
                ),
                encoding="utf-8",
            )
            return 0, "ok", ""

        res = wl.run_worker_loop(
            self.root,
            lane="lane-1",
            adapter="file",
            board=str(self.board_path),
            assignee="operator-1",
            account_key="acct-main",
            max_cards=5,
            dispatch_fn=fake_dispatch,
        )
        self.assertEqual(res["red_handled"], 1)
        self.assertEqual(res["yellow_escalated"], 1)
        self.assertEqual(res["processed_count"], 1)
        self.assertEqual(res["processed"][0]["demand_id"], "P2-W1-003")
        self.assertEqual(res["processed"][0]["status"], "completed")
        self.assertEqual(seen_prompts[0][0], "P2-W1-003")
        self.assertIn("P2-W1-003", seen_prompts[0][1])

        red_run = self.root / "workspace" / "runs" / "P2-W1-001" / "console_action_needed.json"
        self.assertTrue(red_run.is_file())
        self.assertEqual(self.adapter.get_demand("P2-W1-001")["status"], "blocked")
        jsonschema.validate(instance=json.loads(red_run.read_text(encoding="utf-8")), schema=console_schema)

        q_path = self.root / "workspace" / "runs" / "_loop-state" / "lead-escalation-queue.jsonl"
        self.assertTrue(q_path.is_file())
        self.assertIn("P2-W1-002", q_path.read_text(encoding="utf-8"))

        status = cg.get_status(self.root, account_key="acct-main")
        self.assertEqual(status["active_slots"], 0)
        self.assertFalse(status["breaker_open"])

    def test_worker_loop_three_consecutive_failures_trip_breaker_and_release_claims(self):
        self.adapter.upsert_demands(
            [
                self._base_card("P2-W1-011", priority="P0"),
                self._base_card("P2-W1-012", priority="P1"),
                self._base_card("P2-W1-013", priority="P2"),
            ],
            merge=False,
        )

        def fail_dispatch(*args, **kwargs):
            return 1, "", "worker exploded"

        res = wl.run_worker_loop(
            self.root,
            lane="lane-1",
            adapter="file",
            board=str(self.board_path),
            assignee="operator-1",
            account_key="acct-fail",
            max_cards=5,
            dispatch_fn=fail_dispatch,
        )
        self.assertEqual(res["processed_count"], 3)
        self.assertTrue(all(item["status"] == "failed_released" for item in res["processed"]))
        self.assertIn("Circuit breaker tripped", res["halted_reason"] or "")

        for did in ("P2-W1-011", "P2-W1-012", "P2-W1-013"):
            self.assertEqual(self.adapter.get_demand(did)["status"], "open")

        st = cg.get_status(self.root, account_key="acct-fail")
        self.assertTrue(st["breaker_open"])
        self.assertEqual(st["active_slots"], 0)

    def test_worker_loop_429_quota_exhausted_triggers_cooldown_and_releases_claim(self):
        self.adapter.upsert_demands(
            [
                self._base_card("P2-W1-021", priority="P0"),
                self._base_card("P2-W1-022", priority="P1"),
            ],
            merge=False,
        )

        def quota_dispatch(*args, **kwargs):
            return 1, "", "RPC error: RESOURCE_EXHAUSTED (code 429)"

        res = wl.run_worker_loop(
            self.root,
            lane="lane-1",
            adapter="file",
            board=str(self.board_path),
            assignee="operator-1",
            account_key="acct-429",
            max_cards=5,
            dispatch_fn=quota_dispatch,
        )
        self.assertEqual(res["processed_count"], 1)
        self.assertEqual(res["processed"][0]["status"], "quota_cooldown_429")
        self.assertIn("Quota cooldown tripped", res["halted_reason"] or "")
        self.assertEqual(self.adapter.get_demand("P2-W1-021")["status"], "open")

        st = cg.get_status(self.root, account_key="acct-429")
        self.assertTrue(st["cooldown_active"])
        self.assertEqual(st["active_slots"], 0)

    def test_antigravity_api_backend_create_and_poll_idle(self):
        calls: list[tuple[str, dict]] = []
        poll_states = iter(["RUN_STATE_RUNNING", "RUN_STATE_IDLE"])

        def mock_api(method: str, body: dict) -> dict:
            calls.append((method, body))
            if method == "CreateConversation":
                return {"conversation": {"id": "conv-mock-123"}}
            if method == "GetConversation":
                return {"conversation": {"id": "conv-mock-123", "state": {"runState": next(poll_states)}}}
            raise AssertionError(f"Unexpected method {method}")

        slept: list[float] = []
        with patch.dict(os.environ, {"ANTIGRAVITY_PROJECT_ID": "proj-1"}, clear=False):
            rc, stdout, stderr = wl.dispatch_worker_backend(
                self.root,
                backend="antigravity-api",
                demand_id="P2-W1-030",
                lane="lane-1",
                prompt_text="Author P2-W1-030",
                api_call=mock_api,
                sleep_fn=slept.append,
            )
        self.assertEqual(rc, 0, stderr)
        self.assertEqual(slept, [10.0])
        self.assertEqual([c[0] for c in calls], ["CreateConversation", "GetConversation", "GetConversation"])
        self.assertEqual(calls[0][1]["projectId"], "proj-1")
        self.assertTrue((self.root / "workspace" / "runs" / "P2-W1-030" / "worker-prompt.md").is_file())

    def test_golden_calibration_passes_with_five_clean_cards_and_fails_on_issue(self):
        cal_dir = self.root / "workspace" / "calibration"
        for idx in range(1, 6):
            (cal_dir / f"card-0{idx}").mkdir(parents=True, exist_ok=True)

        with patch("worker_loop.check_package_closure", return_value={"ok": True, "issues": []}):
            rep_ok = wl.run_golden_calibration(
                self.root,
                calibration_dir=cal_dir,
                lane="lane-1",
                skip_doctor=True,
            )
        self.assertTrue(rep_ok["calibration_passed"])
        self.assertEqual(rep_ok["checked_cards"], 5)
        self.assertEqual(rep_ok["passed_cards"], 5)

        def fail_third(cdir, **kwargs):
            if Path(cdir).name == "card-03":
                return {"ok": False, "issues": [{"code": "balance-error"}]}
            return {"ok": True, "issues": []}

        with patch("worker_loop.check_package_closure", side_effect=fail_third):
            rep_fail = wl.run_golden_calibration(
                self.root,
                calibration_dir=cal_dir,
                lane="lane-1",
                skip_doctor=True,
            )
        self.assertFalse(rep_fail["calibration_passed"])
        self.assertEqual(rep_fail["passed_cards"], 4)

    def test_golden_calibration_accepts_nested_doctor_payload(self):
        cal_dir = self.root / "workspace" / "calibration-doc"
        for idx in range(1, 6):
            (cal_dir / f"card-0{idx}").mkdir(parents=True, exist_ok=True)
        nested_stdout = json.dumps({"doctor": {"ok": True, "env": {"status": "ready"}}})

        with (
            patch("worker_loop.subprocess.run") as mock_run,
            patch("worker_loop.check_package_closure", return_value={"ok": True, "issues": []}),
        ):
            mock_run.return_value = type("Proc", (), {"returncode": 0, "stdout": nested_stdout, "stderr": ""})()
            rep = wl.run_golden_calibration(
                self.root,
                calibration_dir=cal_dir,
                lane="lane-1",
                skip_doctor=False,
            )
        self.assertTrue(rep["doctor_ok"])
        self.assertTrue(rep["calibration_passed"])

    def test_scan_console_handoffs_detects_pending_and_dispatched(self):
        ch1 = self.root / "workspace" / "runs" / "R-01" / "console_handoff"
        ch1.mkdir(parents=True)
        (ch1 / "HANDOFF_MANIFEST.json").write_text("{}", encoding="utf-8")
        (ch1 / "CONSOLE_HANDOFF_PROMPT.md").write_text("# prompt\n", encoding="utf-8")
        (ch1 / "step1_repoint.sql").write_text("-- sql\n", encoding="utf-8")
        (ch1 / "edge_decisions.csv").write_text("col\n", encoding="utf-8")

        ch2 = self.root / "workspace" / "runs" / "R-02" / "console_handoff"
        ch2.mkdir(parents=True)
        (ch2 / "HANDOFF_MANIFEST.json").write_text("{}", encoding="utf-8")
        (ch2 / ".phase1-dispatched").write_text("done\n", encoding="utf-8")

        scan = wl.scan_console_handoffs(self.root, console_root=self.root / "console-stub")
        self.assertEqual(scan["total"], 2)
        self.assertEqual(scan["pending_count"], 1)
        by_id = {item["run_id"]: item for item in scan["handoffs"]}
        self.assertEqual(by_id["R-01"]["status"], "pending_phase1_precheck")
        self.assertEqual(by_id["R-01"]["sql_count"], 1)
        self.assertEqual(by_id["R-01"]["decision_csvs"], ["edge_decisions.csv"])
        self.assertEqual(by_id["R-02"]["status"], "dispatched")

    def test_workflow_artifacts_compile_and_schemas_validate(self):
        wf_path = ROOT / "workflows" / "demand-batch-loop" / "antigravity_workflow.py"
        src = wf_path.read_text(encoding="utf-8")
        compile(src, str(wf_path), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        self.assertIn("acquire-batch", src)
        self.assertIn("wave-{LANE}-{PARITY}-{conv_tag}-{RUN_TS}-w{wave_idx}", src)
        self.assertIn('MAX_WAVES = int(args.get("max_waves", 0))', src)
        self.assertIn("EFFECTIVE_MAX_WAVES", src)
        self.assertIn("all_builds_failed", src)
        self.assertIn("wave_persist_failed", src)
        self.assertIn("PersistWriteUnknownError", src)

        verdict_schema = json.loads((ROOT / "schemas" / "review-verdict.schema.json").read_text(encoding="utf-8"))
        valid_verdict = {
            "schema": "tiangong-lca-workbench.review-verdict.v1",
            "demand_id": "P2-W1-003",
            "round": 1,
            "verdict": "PASS",
            "material_issues": [],
            "non_blocking_notes": ["Minor formatting suggestion"],
            "recommended_reason_code": None,
            "summary": "Physical balance and bilingual hygiene verified.",
        }
        jsonschema.validate(instance=valid_verdict, schema=verdict_schema)

        bad_verdict = dict(valid_verdict, verdict="SHIP_IT")
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(instance=bad_verdict, schema=verdict_schema)


if __name__ == "__main__":
    unittest.main()
