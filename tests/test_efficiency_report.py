from contextlib import redirect_stdout
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import demand as demand_cli
from demand_adapters import FileDemandAdapter
import efficiency_report
import lca_gate


class EfficiencyTelemetryAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "workspace" / "inbox").mkdir(parents=True)
        (self.root / "workspace" / "runs").mkdir(parents=True)
        (self.root / "workspace" / "archive" / "completed").mkdir(parents=True)
        (self.root / "workspace" / "archive" / "abandoned").mkdir(parents=True)
        self.board_path = self.root / "workspace" / "inbox" / "demands.json"
        self.adapter = FileDemandAdapter(self.board_path)
        self.adapter.upsert_demands(
            [
                {
                    "demand_id": "D-OUYANG-01",
                    "title": "Single process test A",
                    "domain": "long-tail",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "process",
                    "target_ref": "TO_CREATE_IN_DW:cf_test_a",
                },
                {
                    "demand_id": "D-OUYANG-02",
                    "title": "Single process test B",
                    "domain": "long-tail",
                    "priority": "P2",
                    "status": "open",
                    "target_type": "process",
                    "target_ref": "TO_CREATE_IN_DW:cf_test_b",
                },
                {
                    "demand_id": "D-XUE-01",
                    "title": "Blocked ecoinvent item",
                    "domain": "ecoinvent-gap",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "process",
                    "target_ref": "TO_CREATE_IN_DW:cf_test_c",
                },
            ]
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run_demand(self, *args: str) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = demand_cli.main(["--root", str(self.root), "--adapter", "file", "--board", str(self.board_path), *args])
        self.assertEqual(rc, 0)
        return json.loads(buf.getvalue())

    def test_close_records_wall_minutes_without_optional_flags(self):
        self._run_demand("claim", "D-OUYANG-01", "--assignee", "ouyang")
        res = self._run_demand(
            "close",
            "D-OUYANG-01",
            "--assignee",
            "ouyang",
            "--status",
            "draft_for_review",
            "--summary",
            "Completed without telemetry flags",
            "--result-ref",
            "11111111-1111-1111-1111-111111111111@01.01.000",
        )
        outcome = res["outcome"]
        telemetry = outcome.get("telemetry")
        self.assertIsInstance(telemetry, dict)
        self.assertIn("wall_minutes", telemetry)
        self.assertGreaterEqual(telemetry["wall_minutes"], 0.0)
        self.assertNotIn("human_minutes", telemetry)
        draft_outcome = json.loads(
            (self.root / "workspace" / "archive" / "draft-saved" / "D-OUYANG-01" / "OUTCOME.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(draft_outcome["telemetry"]["wall_minutes"], telemetry["wall_minutes"])

    def test_close_records_full_optional_telemetry_and_aggregates_report(self):
        self._run_demand("claim", "D-OUYANG-01", "--assignee", "ouyang")
        self._run_demand(
            "close",
            "D-OUYANG-01",
            "--assignee",
            "ouyang",
            "--status",
            "submitted",
            "--summary",
            "Passed online validation",
            "--result-ref",
            "11111111-1111-1111-1111-111111111111@01.01.000",
            "--human-minutes",
            "14.5",
            "--human-interventions",
            "2",
            "--review-rounds",
            "1",
            "--first-pass",
            "true",
            "--host-profile",
            "codex",
        )

        self._run_demand("claim", "D-OUYANG-02", "--assignee", "ouyang")
        self._run_demand(
            "close",
            "D-OUYANG-02",
            "--assignee",
            "ouyang",
            "--status",
            "published",
            "--summary",
            "Published after 1 revision",
            "--result-ref",
            "22222222-2222-2222-2222-222222222222@01.01.000",
            "--human-minutes",
            "25.5",
            "--human-interventions",
            "4",
            "--review-rounds",
            "2",
            "--first-pass",
            "false",
            "--host-profile",
            "antigravity",
        )

        self._run_demand("claim", "D-XUE-01", "--assignee", "xiaoxue")
        self._run_demand(
            "close",
            "D-XUE-01",
            "--assignee",
            "xiaoxue",
            "--status",
            "blocked",
            "--summary",
            "Missing upstream steam process",
            "--reason-code",
            "missing_upstream",
            "--blocker-category",
            "upstream_dependency",
        )

        report = efficiency_report.build_efficiency_report(
            self.root, target_demands=1000, team_size=10, workdays=10
        )
        self.assertEqual(report["overall"]["total"], 3)
        self.assertEqual(report["overall"]["completed"], 2)
        self.assertEqual(report["overall"]["blocked"], 1)
        self.assertEqual(report["overall"]["avg_human_minutes"], 20.0)
        self.assertEqual(report["overall"]["median_human_minutes"], 20.0)
        self.assertEqual(report["overall"]["avg_human_interventions"], 3.0)
        self.assertEqual(report["overall"]["avg_review_rounds"], 1.5)
        self.assertEqual(report["overall"]["first_pass_rate"], 0.5)
        self.assertEqual(report["by_assignee"]["ouyang"]["completed"], 2)
        self.assertEqual(report["by_assignee"]["ouyang"]["completed_per_active_day"], 2.0)
        self.assertEqual(report["by_assignee"]["xiaoxue"]["blocked"], 1)
        self.assertEqual(report["blockers"], [{"category": "upstream_dependency", "count": 1}])
        self.assertEqual(report["projection"]["observed_per_person_per_day"], 2.0)
        self.assertEqual(report["projection"]["estimated_workdays_at_observed_rate"], 50.0)
        self.assertEqual(report["projection"]["estimated_total_human_hours"], 333.33)

        md_buf = io.StringIO()
        with redirect_stdout(md_buf):
            rc = efficiency_report.main(
                ["--root", str(self.root), "--target-demands", "1000", "--markdown"]
            )
        self.assertEqual(rc, 0)
        md_text = md_buf.getvalue()
        self.assertIn("Workbench Pilot Efficiency Report", md_text)
        self.assertIn("`ouyang`", md_text)
        self.assertIn("`upstream_dependency`: 1", md_text)

    def test_empty_archive_report_and_skill_lock_unaffected(self):
        empty_report = efficiency_report.build_efficiency_report(self.root)
        self.assertEqual(empty_report["overall"]["total"], 0)
        self.assertEqual(empty_report["by_assignee"], {})
        self.assertIsNone(empty_report["projection"]["observed_per_person_per_day"])
        md = efficiency_report.render_markdown(empty_report)
        self.assertIn("(no archived outcomes)", md)

        binding = lca_gate.skill_binding(ROOT)
        self.assertEqual(binding["status"], "lock_verified")

    def test_boolean_and_nonfinite_telemetry_values_are_ignored(self):
        bool_dir = self.root / "workspace" / "archive" / "completed" / "D-BOOL-01"
        bool_dir.mkdir(parents=True)
        (bool_dir / "OUTCOME.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.outcome.v1",
                    "demand_id": "D-BOOL-01",
                    "status": "submitted",
                    "assignee": "ouyang",
                    "closed_at": "2026-12-01T10:00:00Z",
                    "summary": "Corrupt boolean telemetry fields",
                    "telemetry": {
                        "wall_minutes": False,
                        "human_minutes": True,
                        "human_interventions": True,
                        "review_rounds": False,
                        "first_pass": True,
                    },
                }
            ),
            encoding="utf-8",
        )
        report = efficiency_report.build_efficiency_report(self.root)
        self.assertEqual(report["overall"]["completed"], 1)
        self.assertEqual(report["overall"]["first_pass_rate"], 1.0)
        self.assertIsNone(report["overall"]["avg_wall_minutes"])
        self.assertIsNone(report["overall"]["avg_human_minutes"])
        self.assertIsNone(report["overall"]["avg_human_interventions"])
        self.assertIsNone(report["overall"]["avg_review_rounds"])
        self.assertIsNone(report["projection"]["estimated_total_human_hours"])

    def test_sibling_demand_json_claimed_at_backfills_wall_minutes_for_legacy_outcomes(self):
        legacy_dir = self.root / "workspace" / "archive" / "draft-saved" / "D-LEGACY-01"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "demand.json").write_text(
            json.dumps({"demand_id": "D-LEGACY-01", "claimed_at": "2026-12-01T10:00:00Z"}),
            encoding="utf-8",
        )
        (legacy_dir / "OUTCOME.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.outcome.v1",
                    "demand_id": "D-LEGACY-01",
                    "status": "draft_for_review",
                    "assignee": "alice",
                    "closed_at": "2026-12-01T10:25:00Z",
                    "summary": "Legacy close without telemetry block",
                }
            ),
            encoding="utf-8",
        )
        report = efficiency_report.build_efficiency_report(self.root)
        self.assertEqual(report["overall"]["total"], 1)
        self.assertEqual(report["overall"]["avg_wall_minutes"], 25.0)
        self.assertEqual(report["overall"]["median_wall_minutes"], 25.0)
        self.assertEqual(report["by_assignee"]["alice"]["avg_wall_minutes"], 25.0)


if __name__ == "__main__":
    unittest.main()
