from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import demand as demand_cli
from demand_adapters import (
    ConsoleDemandAdapter,
    FeishuBitableAdapter,
    FileDemandAdapter,
    GitHubIssuesAdapter,
    create_adapter,
)
from demand_adapters.base import DemandConfigError, DemandConflictError, DemandEffectUnknownError


class DemandBoardTests(unittest.TestCase):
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
                    "demand_id": "T-ELEC-01",
                    "title": "Verify CN-AH electricity mix",
                    "domain": "electricity-2023",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "process",
                    "target_ref": "5a489596@01.00.000",
                    "demand_edges": 4,
                    "scope_summary": "Check 2023 yearbook values",
                    "acceptance_criteria": "Balanced inputs",
                    "source_hints": ["NBS 2024", "https://example.org/doc"],
                },
                {
                    "demand_id": "T-CHEM-02",
                    "title": "Author hydrogen peroxide unit process",
                    "domain": "phase2-gap-closure",
                    "priority": "P2",
                    "status": "claimed",
                    "target_type": "process",
                    "assignee": "worker-stale",
                    "claimed_at": "2025-01-01T00:00:00Z",
                    "lease_until": "2025-01-02T00:00:00Z",
                },
            ],
            merge=False,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_pull_and_expired_lease_reclaim(self):
        open_items = self.adapter.list_demands(status="open")
        self.assertEqual([i["demand_id"] for i in open_items], ["T-ELEC-01", "T-CHEM-02"])
        self.assertEqual(open_items[1]["expired_previous_assignee"], "worker-stale")

        claimed = self.adapter.claim_demand("T-CHEM-02", "operator-b", lease_hours=12)
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual(claimed["assignee"], "operator-b")

        with self.assertRaises(DemandConflictError):
            self.adapter.claim_demand("T-CHEM-02", "operator-c", lease_hours=12)

    def test_cli_claim_heartbeat_release_and_archive_completed(self):
        rc = demand_cli.main(
            ["--root", str(self.root), "claim", "T-ELEC-01", "--assignee", "alice", "--lease-hours", "4"]
        )
        self.assertEqual(rc, 0)
        run_dir = self.root / "workspace" / "runs" / "T-ELEC-01"
        self.assertTrue((run_dir / "demand.json").is_file())
        self.assertTrue((run_dir / "README.md").is_file())

        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "heartbeat", "T-ELEC-01", "--assignee", "alice", "--lease-hours", "8"]),
            0,
        )
        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "release", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "open")

        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "claim", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        self.assertEqual(
            demand_cli.main(
                [
                    "--root",
                    str(self.root),
                    "close",
                    "T-ELEC-01",
                    "--assignee", "alice",
                    "--status",
                    "submitted",
                    "--result-ref",
                    "5a489596@01.01.000",
                    "--review-id",
                    "rev-123",
                    "--summary",
                    "Submitted after independent review",
                ]
            ),
            0,
        )
        self.assertFalse(run_dir.exists())
        completed_dir = self.root / "workspace" / "archive" / "completed" / "T-ELEC-01"
        self.assertTrue((completed_dir / "OUTCOME.json").is_file())
        outcome = json.loads((completed_dir / "OUTCOME.json").read_text(encoding="utf-8"))
        self.assertEqual(outcome["status"], "submitted")
        self.assertEqual(outcome["review_id"], "rev-123")
        self.assertEqual(outcome["archived_to"], "workspace/archive/completed/T-ELEC-01")

    def test_close_abandoned_and_blocked(self):
        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "claim", "T-CHEM-02", "--assignee", "bob"]),
            0,
        )
        self.assertEqual(
            demand_cli.main(
                [
                    "--root",
                    str(self.root),
                    "close",
                    "T-CHEM-02",
                    "--assignee", "bob",
                    "--status",
                    "abandoned",
                    "--reason-code",
                    "rejected:admission-boundary",
                    "--summary",
                    "GHG-only source with no physical mass/energy inputs.",
                ]
            ),
            0,
        )
        abandoned_dir = self.root / "workspace" / "archive" / "abandoned" / "T-CHEM-02"
        self.assertTrue((abandoned_dir / "WHY.md").is_file())
        self.assertTrue((abandoned_dir / "OUTCOME.json").is_file())

        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "claim", "T-ELEC-01", "--assignee", "bob"]),
            0,
        )
        self.assertEqual(
            demand_cli.main(
                [
                    "--root",
                    str(self.root),
                    "close",
                    "T-ELEC-01",
                    "--assignee", "bob",
                    "--status",
                    "blocked",
                    "--reason-code",
                    "blocked:paywall",
                    "--summary",
                    "Waiting for Elsevier PDF download.",
                ]
            ),
            0,
        )
        # Blocked tasks remain in workspace/runs/ so operator can resume once unblocked.
        self.assertTrue((self.root / "workspace" / "runs" / "T-ELEC-01" / "OUTCOME.json").is_file())

    def test_close_retries_local_archive_and_board_readback_independently(self):
        args = ["--root", str(self.root), "--adapter", "file"]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(demand_cli.main(args + ["claim", "T-ELEC-01", "--assignee", "alice"]), 0)
        run = self.root / "workspace/runs/T-ELEC-01"
        archive = self.root / "workspace/archive/completed/T-ELEC-01"
        (run / "delivery.json").write_bytes(b'{"original": true}\n')
        submitted = args + ["close", "T-ELEC-01", "--assignee", "alice", "--status", "submitted", "--summary", "Sent",
                            "--result-ref", "dataset@01.00.000", "--review-id", "review-1"]
        method = FileDemandAdapter.close_demand
        with patch.object(FileDemandAdapter, "close_demand", side_effect=OSError("board offline")):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(demand_cli.main(submitted), 1)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "claimed")
        self.assertFalse(run.exists())
        self.assertEqual((archive / "delivery.json").read_bytes(), b'{"original": true}\n')

        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(demand_cli.main(submitted), 0)
        first = json.loads(output.getvalue())["outcome"]
        old = (archive / "OUTCOME.json").read_bytes()

        def interrupted(adapter, *args, **kwargs):
            method(adapter, *args, **kwargs)
            raise DemandEffectUnknownError("connection ended after board write")

        published = args + ["close", "T-ELEC-01", "--assignee", "alice", "--status", "published", "--summary", "Published",
                           "--result-ref", "dataset@01.00.000", "--review-id", "review-1"]
        with patch.object(FileDemandAdapter, "close_demand", interrupted):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(demand_cli.main(published), 1)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "published")
        with patch.object(FileDemandAdapter, "close_demand", side_effect=AssertionError("unexpected write")):
            for call in (published, published, submitted):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(demand_cli.main(call), 0)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "published")
        self.assertEqual((archive / "OUTCOME.json").read_bytes(), old)
        self.assertEqual((archive / "delivery.json").read_bytes(), b'{"original": true}\n')
        outcomes = [json.loads(path.read_text()) for path in (archive / ".outcomes").glob("*.json")]
        self.assertEqual({item["status"] for item in outcomes}, {"submitted", "published"})
        self.assertTrue(all(item["board_confirmed"] for item in outcomes))
        self.assertIn(first["receipt_id"], {item["receipt_id"] for item in outcomes})

    def test_close_rejects_mismatched_archive_before_board_write(self):
        self.adapter.claim_demand("T-ELEC-01", "alice")
        archive = self.root / "workspace/archive/completed/T-ELEC-01"
        archive.mkdir()
        (archive / "OUTCOME.json").write_text('{"demand_id": "some-other-card"}')
        with redirect_stderr(io.StringIO()):
            self.assertEqual(demand_cli.main(["--root", str(self.root), "--adapter", "file", "close",
                                             "T-ELEC-01", "--assignee", "alice", "--status", "submitted", "--summary", "Sent"]), 1)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "claimed")

    def test_single_card_delivery_requires_the_recorded_holder_and_a_result(self):
        self.adapter.claim_demand("T-ELEC-01", "alice")
        args = ["--root", str(self.root), "--adapter", "file", "close", "T-ELEC-01", "--status",
                "delivered", "--summary", "Draft and evidence"]
        with redirect_stderr(io.StringIO()):
            self.assertEqual(demand_cli.main(args + ["--assignee", "bob", "--result-ref", "local-result"]), 1)
            self.assertEqual(demand_cli.main(args + ["--assignee", "alice"]), 1)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "claimed")
        self.assertFalse((self.root / "workspace/archive/completed/T-ELEC-01").exists())
        with self.assertRaisesRegex(DemandConflictError, "recorded holder"):
            self.adapter.close_demand("T-ELEC-01", "delivered", assignee="bob", result_ref="local-result")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(demand_cli.main(args + ["--assignee", "alice", "--result-ref", "local-result"]), 0)
        observed = self.adapter.get_demand("T-ELEC-01")
        self.assertEqual(observed["status"], "delivered")
        self.assertEqual(observed["assignee"], "alice")
        self.assertIsNone(observed["review_id"])

    def test_feishu_csv_round_trip(self):
        csv_path = self.root / "workspace" / "inbox" / "feishu.csv"
        exported = self.adapter.export_feishu_csv(csv_path)
        self.assertEqual(exported, 2)
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["需求ID"], "T-ELEC-01")
        self.assertEqual(rows[0]["来源线索"], "NBS 2024; https://example.org/doc")

        target_board = FileDemandAdapter(self.root / "workspace" / "inbox" / "reimported.json")
        stats = target_board.import_feishu_csv(csv_path, merge=False)
        self.assertEqual(stats, {"inserted": 2, "updated": 0, "total": 2})
        self.assertEqual(target_board.get_demand("T-ELEC-01")["source_hints"], ["NBS 2024", "https://example.org/doc"])

    def test_feishu_bitable_mock_and_adapter_factory(self):
        with self.assertRaises(DemandConfigError):
            create_adapter("unknown-backend", root=self.root)
        with self.assertRaises(DemandConfigError):
            FeishuBitableAdapter(app_id="", app_secret="", app_token="", table_id="").list_demands()
        with self.assertRaises(NotImplementedError):
            GitHubIssuesAdapter(repo="changmillet/tiangong-lca-workbench").list_demands()
        with self.assertRaises(NotImplementedError):
            ConsoleDemandAdapter(base_url="https://api.example.invalid").list_demands()

        adapter = FeishuBitableAdapter(
            app_id="cli_x", app_secret="sec_x", app_token="app_x", table_id="tbl_x"
        )

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        row = {"需求ID": "FEISHU-01", "标题": "Feishu row", "领域": "electricity-2023",
               "优先级": "P1", "状态": "open", "对象类型": "process", "验收标准": "original"}
        sent = []

        def fake_urlopen(req, timeout=15):
            url = req.full_url
            if "tenant_access_token" in url:
                body = {"code": 0, "tenant_access_token": "tok-123"}
            elif req.get_method() == "GET":
                body = {"code": 0, "data": {"has_more": False,
                                          "items": [{"record_id": "rec_01", "fields": dict(row)}]}}
            elif req.get_method() == "PUT":
                payload = json.loads(req.data.decode("utf-8"))["fields"]
                sent.append(payload)
                row["验收标准"] = "changed by a reviewer"
                row.update(payload)
                body = {"code": 0, "data": {"record": {"record_id": "rec_01", "fields": {}}}}
            else:
                raise AssertionError(f"Unexpected HTTP call: {req.get_method()} {url}")
            return FakeResp(json.dumps(body).encode("utf-8"))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            items = adapter.list_demands(status="open")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["external_id"], "rec_01")
            claimed = adapter.claim_demand("FEISHU-01", "feishu-bot", lease_hours=6)
            self.assertEqual(claimed["status"], "claimed")
            self.assertEqual(claimed["assignee"], "feishu-bot")
            self.assertEqual(sent[0]["状态"], "claimed")
            self.assertNotIn("验收标准", sent[0])
            self.assertEqual(claimed["acceptance_criteria"], "changed by a reviewer")

    def test_shared_configuration_precedence_for_board_and_hook(self):
        import hashlib
        import harness_hook

        control = self.root / ".control"
        control.mkdir()
        legacy = control / "runtime.json"
        legacy.write_text('{"demand_board_path": "workspace/inbox/legacy.json"}')
        local = control / "runtime.local.json"
        local.write_text('{"demand_board_path": "workspace/inbox/new.json"}')
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(create_adapter(root=self.root).board_path.name, "new.json")
            self.assertEqual(create_adapter(root=self.root, board_path="explicit.json").board_path.name, "explicit.json")
            observed = harness_hook.runtime_binding(self.root, {})
            self.assertEqual(observed["config_sha256"], hashlib.sha256(local.read_bytes()).hexdigest())
            local.unlink()
            self.assertEqual(create_adapter(root=self.root).board_path.name, "legacy.json")

    def test_dotenv_loader_and_lark_cli_transport(self):
        env_file = self.root / ".env"
        env_file.write_text(
            '# Comment\nDEMAND_ADAPTER=feishu\nFEISHU_TRANSPORT="lark-cli"\nPRESET_KEY=from-file\n',
            encoding="utf-8",
        )
        env_file.chmod(0o600)
        with patch.dict("os.environ", {"PRESET_KEY": "explicit-env"}, clear=False):
            demand_cli._load_dotenv(env_file)
            import os

            self.assertEqual(os.environ.get("PRESET_KEY"), "explicit-env")
            self.assertEqual(os.environ.get("FEISHU_TRANSPORT"), "lark-cli")

        adapter = FeishuBitableAdapter(
            app_token="app_tok",
            table_id="tbl_tok",
            transport="lark-cli",
            lark_cli_bin="lark-cli",
            lark_cli_as="user",
        )
        upserts = []

        class FakeCompleted:
            def __init__(self, stdout, returncode=0):
                self.stdout = stdout
                self.stderr = ""
                self.returncode = returncode

        row = {"需求ID": "FORM-NEW-01", "标题": "Form intake", "领域": ["chemicals"],
               "优先级": ["P1"], "状态": None, "对象类型": ["process"], "认领人": None}

        def fake_run(cmd, capture_output=True, text=True, timeout=20, check=False):
            if "+record-list" in cmd:
                return FakeCompleted(json.dumps({"ok": True, "data": {
                    "fields": list(row), "record_id_list": ["rec_form_01"],
                    "data": [list(row.values())], "has_more": False,
                }}))
            if "+record-upsert" in cmd:
                payload = json.loads(cmd[cmd.index("--json") + 1])
                upserts.append((cmd[cmd.index("--record-id") + 1], payload))
                row["标题"] = "concurrent editor"
                row.update(payload)
                return FakeCompleted(json.dumps({"ok": True, "data": {}}))
            raise AssertionError(f"Unexpected lark-cli invocation: {cmd}")

        with patch("shutil.which", return_value="/opt/homebrew/bin/lark-cli"), patch(
            "subprocess.run", side_effect=fake_run
        ):
            items = adapter.list_demands(status="open")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["demand_id"], "FORM-NEW-01")
            self.assertEqual(items[0]["status"], "open")
            observed = adapter.claim_demand("FORM-NEW-01", "worker-1", lease_hours=4)
            self.assertEqual(observed["title"], "concurrent editor")
            self.assertNotIn("标题", upserts[-1][1])
            self.assertEqual(upserts[-1][0], "rec_form_01")
            self.assertEqual(upserts[-1][1]["状态"], ["claimed"])
            self.assertEqual(upserts[-1][1]["认领人"], "worker-1")
            adapter.release_demand("FORM-NEW-01", "worker-1", force=True)
            self.assertEqual(upserts[-1][1]["状态"], ["open"])
            self.assertIsNone(upserts[-1][1]["认领人"])
            self.assertIsNone(upserts[-1][1]["租约截止"])

    def test_wave_filtering_and_remapped_skeleton_scaffolding(self):
        refs = self.root / "workspace" / "references" / "flow-lock-v2"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "locked_skeleton_flow_remapping.json").write_text(
            json.dumps(
                {
                    "v1_to_v2_canonical_id": {"cf_old_input": "cf_v2_elec"},
                    "v2_canonical_flow_keys": {
                        "cf_v2_elec": {
                            "final_flow_key": "22222222-2222-2222-2222-222222222222@01.00.000",
                            "locked_ref_unit": "kWh",
                            "closure_status": "LIVE_ST100",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        (refs / "panoramic_process_skeletons.jsonl").write_text(
            json.dumps(
                {
                    "skeleton_id": "skel_cf_demo",
                    "layer_type": "UNIT_PROCESS_BASE",
                    "target_flow_id": "cf_demo",
                    "inputs": [{"flow_ref": "cf_old_input", "unit": "kWh"}],
                    "outputs": [{"flow_ref": "cf_demo", "is_qref": True, "unit": "kg"}],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self.adapter.upsert_demands(
            [
                {
                    "demand_id": "P2-W1-TEST",
                    "title": "Demo Wave 1 closure package",
                    "domain": "phase2-gap-closure",
                    "priority": "P0",
                    "status": "open",
                    "target_type": "flow",
                    "target_ref": "11111111-1111-1111-1111-111111111111@01.00.000",
                    "canonical_flow_id": "cf_demo",
                    "build_wave": "Wave_1_Foundation",
                    "closure_status": "TO_BUILD",
                    "deliverable_type": "Flow + Process",
                    "work_bundle": "04-氟化工硅材与光伏电子链",
                    "flow_status": "缺UUID（随Process新建）",
                    "scc_id": "SCC_04",
                }
            ],
            merge=True,
        )
        w1 = self.adapter.list_demands(
            wave="Wave_1_Foundation",
            bundle="04-氟化工硅材与光伏电子链",
            flow_status="缺UUID（随Process新建）",
        )
        self.assertEqual([i["demand_id"] for i in w1], ["P2-W1-TEST"])
        rc = demand_cli.main(
            ["--root", str(self.root), "--adapter", "file", "claim", "P2-W1-TEST", "--assignee", "alice"]
        )
        self.assertEqual(rc, 0)
        skel_file = self.root / "workspace" / "runs" / "P2-W1-TEST" / "skeleton.json"
        self.assertTrue(skel_file.is_file())
        skel = json.loads(skel_file.read_text(encoding="utf-8"))
        self.assertEqual(skel["inputs"][0]["v2_canonical_flow_id"], "cf_v2_elec")
        self.assertEqual(
            skel["inputs"][0]["locked_flow_key"], "22222222-2222-2222-2222-222222222222@01.00.000"
        )
        self.assertEqual(demand_cli.main(["--root", str(self.root), "--adapter", "file", "summary"]), 0)


if __name__ == "__main__":
    unittest.main()
