"""Tests for dual-track parallel Work Modes (atomic_card vs scenario_package)."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

import harness_tasks  # noqa: E402
import lane_router  # noqa: E402
import work_modes  # noqa: E402
import worker_loop  # noqa: E402
from demand_adapters.feishu_bitable import FeishuBitableAdapter, SCENARIO_MODE_ERROR  # noqa: E402


class WorkModesRegistryAndClassifierTests(unittest.TestCase):
    def test_modes_expose_distinct_harness_prompt_registry_and_efforts(self):
        atomic = work_modes.WORK_MODES[work_modes.ATOMIC_CARD]
        package = work_modes.WORK_MODES[work_modes.SCENARIO_PACKAGE]
        self.assertNotEqual(atomic["harness"]["name"], package["harness"]["name"])
        self.assertNotEqual(atomic["harness"]["state_store"], package["harness"]["state_store"])
        self.assertNotEqual(atomic["prompt_injection"]["surface"], package["prompt_injection"]["surface"])
        self.assertNotEqual(
            set(atomic["agent_registry"]["roles"]),
            set(package["agent_registry"]["roles"]),
        )
        self.assertIn("medium", package["recommended_effort_by_host"]["devin-acp"]["swe-2-1"]["supported"])
        self.assertNotIn("medium", atomic["recommended_effort_by_host"]["dsh-headless"]["deepseek-v41-1M"]["supported"])

    def test_classify_demand_mode_precedence_and_rules(self):
        items = [
            {"demand_id": "D-SCC-1", "scc_id": "SCC_MULTI"},
            {"demand_id": "D-SCC-2", "scc_id": "SCC_MULTI"},
            {"demand_id": "D-SCC-SINGLE", "scc_id": "SCC_SINGLE"},
        ]
        scc_counts = work_modes.compute_scc_counts(items)

        # 1. Package-managed overrides explicit atomic_card
        pkg_override = work_modes.classify_demand_mode(
            {"demand_id": "D-PKG", "central_package_id": "PKG-01", "work_mode": "atomic_card"},
            scc_counts=scc_counts,
        )
        self.assertEqual(pkg_override["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(pkg_override["reason_code"], "mode:package-managed")

        # 2. Explicit work_mode and source_hints override structural defaults
        explicit = work_modes.classify_demand_mode(
            {"demand_id": "D-EXP", "source_hints": ["mode:scenario_package"]},
            scc_counts=scc_counts,
        )
        self.assertEqual(explicit["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(explicit["reason_code"], "mode:explicit-scenario_package")

        # 3. Special topic / coupled model
        elec = work_modes.classify_demand_mode(
            {"demand_id": "D-ELEC", "build_wave": "Electricity-2023"},
            scc_counts=scc_counts,
        )
        self.assertEqual(elec["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(elec["reason_code"], "mode:coupled-system-or-topic")

        # 4. Multi-node SCC -> scenario_package; singleton SCC -> atomic_card
        multi = work_modes.classify_demand_mode(items[0], scc_counts=scc_counts)
        single = work_modes.classify_demand_mode(items[2], scc_counts=scc_counts)
        self.assertEqual(multi["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(multi["reason_code"], "mode:coupled-scc-cycle")
        self.assertEqual(single["work_mode"], work_modes.ATOMIC_CARD)
        self.assertEqual(single["reason_code"], "mode:bounded-single-card")

        # 5. Shared backbone super-hub
        hub = work_modes.classify_demand_mode({"demand_id": "D-HUB", "demand_edges": 25}, scc_counts=scc_counts)
        self.assertEqual(hub["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(hub["reason_code"], "mode:shared-backbone-super-hub")

        # 6. Net-new flow
        new_flow = work_modes.classify_demand_mode(
            {"demand_id": "D-NF", "flow_status": "缺UUID（随Process新建）"},
            scc_counts=scc_counts,
        )
        self.assertEqual(new_flow["work_mode"], work_modes.SCENARIO_PACKAGE)
        self.assertEqual(new_flow["reason_code"], "mode:net-new-flow")

        # 7. Default bounded unit card
        atomic = work_modes.classify_demand_mode({"demand_id": "D-OK", "demand_edges": 3}, scc_counts=scc_counts)
        self.assertEqual(atomic["work_mode"], work_modes.ATOMIC_CARD)
        self.assertEqual(atomic["reason_code"], "mode:bounded-single-card")

    def test_cli_list_modes_and_classify_snapshot_and_board(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = work_modes.main(["list-modes", "--json"])
        self.assertEqual(rc, 0)
        listed = json.loads(buf.getvalue())
        self.assertEqual(listed["schema"], work_modes.SCHEMA)
        self.assertEqual(set(listed["modes"]), {work_modes.ATOMIC_CARD, work_modes.SCENARIO_PACKAGE})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board = root / "board.json"
            board.write_text(
                json.dumps(
                    {
                        "schema": "tiangong-lca-workbench.demand-board.v1",
                        "demands": [
                            {
                                "demand_id": "A-1",
                                "title": "Simple acid production",
                                "domain": "chem",
                                "priority": "P1",
                                "status": "open",
                                "target_type": "process",
                            },
                            {
                                "demand_id": "S-1",
                                "title": "Complex assembly",
                                "domain": "pv",
                                "priority": "P0",
                                "status": "open",
                                "target_type": "model",
                                "work_mode": "scenario_package",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = work_modes.main(["classify", "--root", str(root), "--adapter", "file", "--board", str(board), "--json"])
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["counts_by_mode"], {"atomic_card": 1, "scenario_package": 1})

            snap = root / "raw_feishu.json"
            snap.write_text(
                json.dumps(
                    {
                        "demands": {
                            "records": [
                                {
                                    "record_id": "rec_1",
                                    "fields": {
                                        "需求ID": [{"text": "F-1"}],
                                        "标题": [{"text": "Atomic card"}],
                                        "领域": [{"text": "chem"}],
                                        "优先级": "P1",
                                        "状态": "open",
                                        "对象类型": "process",
                                        "工作模式": "原子单卡",
                                    },
                                },
                                {
                                    "record_id": "rec_2",
                                    "fields": {
                                        "需求ID": [{"text": "F-2"}],
                                        "标题": [{"text": "Scenario card"}],
                                        "领域": [{"text": "pv"}],
                                        "优先级": "P0",
                                        "状态": "open",
                                        "对象类型": "process",
                                        "工作模式": "系统场景包",
                                    },
                                },
                            ]
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = work_modes.main(["classify", "--snapshot", str(snap), "--json"])
            self.assertEqual(rc, 0)
            srep = json.loads(buf.getvalue())
            self.assertEqual(srep["counts_by_mode"], {"atomic_card": 1, "scenario_package": 1})

            wrapped_snap = root / "wrapped_feishu_snapshot.json"
            wrapped_snap.write_text(
                json.dumps(
                    {
                        "schema": "tiangong-lca-workbench.feishu-readonly-snapshot.v1",
                        "demands": [
                            {
                                "record_id": "rec_a",
                                "demand_id": "W-1",
                                "package_managed": False,
                                "normalized_item": {
                                    "demand_id": "W-1",
                                    "title": "Single process",
                                    "domain": "chem",
                                    "priority": "P1",
                                    "status": "open",
                                    "target_type": "process",
                                },
                                "raw_fields": {"需求ID": "W-1"},
                            },
                            {
                                "record_id": "rec_b",
                                "demand_id": "W-2",
                                "package_managed": True,
                                "normalized_item": {
                                    "demand_id": "W-2",
                                    "title": "Package member",
                                    "domain": "pv",
                                    "priority": "P0",
                                    "status": "draft_for_review",
                                    "target_type": "process",
                                },
                                "raw_fields": {"需求ID": "W-2", "承接包号": "PKG-08"},
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = work_modes.main(["classify", "--snapshot", str(wrapped_snap), "--json"])
            self.assertEqual(rc, 0)
            wrep = json.loads(buf.getvalue())
            self.assertEqual(wrep["counts_by_mode"], {"atomic_card": 1, "scenario_package": 1})
            self.assertEqual(wrep["counts_by_status"]["draft_for_review"]["scenario_package"], 1)


class WorkModesIntegrationTests(unittest.TestCase):
    def test_feishu_adapter_isolates_scenario_package_from_single_card_claims(self):
        from demand_adapters.base import DemandConflictError

        records = [
            (
                "rec_a",
                {
                    "需求ID": "AT-01",
                    "标题": "Bounded process",
                    "领域": "chem",
                    "优先级": "P1",
                    "状态": "open",
                    "对象类型": "process",
                    "工作模式": "atomic_card",
                },
            ),
            (
                "rec_s",
                {
                    "需求ID": "SC-01",
                    "标题": "Coupled scenario unit",
                    "领域": "pv",
                    "优先级": "P0",
                    "状态": "open",
                    "对象类型": "process",
                    "工作模式": "scenario_package",
                },
            ),
        ]
        adapter = FeishuBitableAdapter(app_id="id", app_secret="sec", app_token="app", table_id="tbl")
        with patch.object(adapter, "raw_records", return_value=records):
            open_default = adapter.list_demands(status="open")
            self.assertEqual([it["demand_id"] for it in open_default], ["AT-01"])
            self.assertEqual(open_default[0]["work_mode"], "atomic_card")

            with self.assertRaisesRegex(DemandConflictError, "scenario_package"):
                adapter.claim_demand("SC-01", "alice")

    def test_lane_router_escalates_explicit_scenario_mode_and_multi_node_scc(self):
        items = [
            {
                "demand_id": "G-01",
                "title": "Bounded chemical card",
                "domain": "chem",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "05-芳烃烯烃与高分子合成链",
                "scope_summary": "CN chemical",
            },
            {
                "demand_id": "S-EXP",
                "title": "Explicit scenario unit",
                "domain": "chem",
                "priority": "P0",
                "status": "open",
                "target_type": "process",
                "work_bundle": "05-芳烃烯烃与高分子合成链",
                "scope_summary": "CN chemical",
                "work_mode": "scenario_package",
            },
            {
                "demand_id": "S-SCC-1",
                "title": "Cycle unit A",
                "domain": "chem",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "05-芳烃烯烃与高分子合成链",
                "scc_id": "SCC_09",
                "scope_summary": "CN chemical",
            },
            {
                "demand_id": "S-SCC-2",
                "title": "Cycle unit B",
                "domain": "chem",
                "priority": "P1",
                "status": "open",
                "target_type": "process",
                "work_bundle": "05-芳烃烯烃与高分子合成链",
                "scc_id": "SCC_09",
                "scope_summary": "CN chemical",
            },
        ]
        scc_counts = work_modes.compute_scc_counts(items)
        t_exp = lane_router.triage_demand(items[1], role="operator", scc_counts=scc_counts)
        self.assertEqual(t_exp["triage"], "yellow_lead")
        self.assertEqual(t_exp["reason_code"], "escalate:work-mode-scenario-package")
        self.assertEqual(t_exp["work_mode"], work_modes.SCENARIO_PACKAGE)

        t_scc = lane_router.triage_demand(items[2], role="operator", scc_counts=scc_counts)
        self.assertEqual(t_scc["triage"], "yellow_lead")
        self.assertEqual(t_scc["reason_code"], "escalate:coupled-scc-cycle")
        self.assertEqual(t_scc["work_mode"], work_modes.SCENARIO_PACKAGE)

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            board = troot / "board.json"
            board.write_text(json.dumps({"demands": items}), encoding="utf-8")
            (troot / "lanes.json").write_text(
                (ROOT / "workflows/demand-batch-loop/lanes.example.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            plan = lane_router.plan_lane_batch(
                troot,
                lane="lane-3",
                adapter_name="file",
                board_path=board,
                lanes_file=troot / "lanes.json",
            )
        self.assertEqual(plan["work_mode"], work_modes.ATOMIC_CARD)
        self.assertEqual([row["demand_id"] for row in plan["green_auto"]], ["G-01"])
        self.assertEqual([row["demand_id"] for row in plan["yellow_lead"]], ["S-SCC-1", "S-SCC-2"])

    def test_harness_tasks_work_dispatch_accepts_off_effort(self):
        import argparse

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd", required=True)
        harness_tasks.add_parsers(sub)
        parsed = parser.parse_args(["work-dispatch", "--request", "REQ-1", "--effort", "off", "--review-effort", "off"])
        self.assertEqual(parsed.effort, "off")
        self.assertEqual(parsed.review_effort, "off")

    def test_distinct_track_prompts_and_convergence_wording(self):
        rendered_atomic = worker_loop.render_locked_prompt(
            ROOT,
            "workflows/demand-batch-loop/prompts/author_process.md",
            {
                "demand_id": "AT-99",
                "title": "Chlorine production",
                "target_ref": "uuid@01.01.000",
                "work_bundle": "06",
                "build_wave": "Wave_1",
                "scope_summary": "CN unit",
                "acceptance_criteria": "Mass balanced",
            },
        )
        self.assertIn("[Work Mode: atomic_card", rendered_atomic)
        self.assertNotIn("{mode_guard}", rendered_atomic)

        pkg_banner = work_modes.render_mode_banner(work_modes.SCENARIO_PACKAGE, role="executor")
        self.assertIn("[Work Mode: scenario_package", pkg_banner)
        self.assertIn("saved_draft", pkg_banner)
        self.assertIn("0 Blocking", pkg_banner)

        reviewer_tpl = (ROOT / "workflows/demand-batch-loop/prompts/reviewer_readonly.md").read_text(encoding="utf-8")
        self.assertIn("high GWP/toxicity", reviewer_tpl)
        self.assertIn("Blocking", reviewer_tpl)


if __name__ == "__main__":
    unittest.main()
