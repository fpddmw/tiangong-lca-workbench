from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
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
from demand_adapters.base import DemandConfigError, DemandConflictError, DemandEffectUnknownError, DemandError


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

        # Releasing a closed demand without --force must fail instead of reopening it.
        with self.assertRaises(DemandConflictError):
            self.adapter.release_demand("T-ELEC-01", "alice", force=False)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "submitted")
        reopened = self.adapter.release_demand("T-ELEC-01", "alice", force=True)
        self.assertEqual(reopened["status"], "open")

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
                "draft_for_review", "--summary", "Draft and evidence"]
        with redirect_stderr(io.StringIO()):
            self.assertEqual(demand_cli.main(args + ["--assignee", "bob", "--result-ref", "local-result"]), 1)
            self.assertEqual(demand_cli.main(args + ["--assignee", "alice"]), 1)
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "claimed")
        self.assertFalse((self.root / "workspace/archive/draft-saved/T-ELEC-01").exists())
        with self.assertRaisesRegex(DemandConflictError, "recorded holder"):
            self.adapter.close_demand("T-ELEC-01", "draft_for_review", assignee="bob", result_ref="local-result")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(demand_cli.main(args + ["--assignee", "alice", "--result-ref", "local-result"]), 0)
        observed = self.adapter.get_demand("T-ELEC-01")
        self.assertEqual(observed["status"], "draft_for_review")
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
                body = {"code": 0, "tenant_access_token": "tok-123", "expire": 7200}
            elif req.get_method() == "GET" or "/records/search?" in url:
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

    def test_feishu_package_cards_are_hidden_and_guarded_without_central_config(self):
        control = self.root / ".control"
        control.mkdir()
        runtime = {"demand_adapter": "feishu"}
        (control / "runtime.local.json").write_text(json.dumps(runtime))
        self.assertNotIn("central_board", runtime)
        with patch.dict("os.environ", {}, clear=True):
            adapter = create_adapter(
                root=self.root, app_id="cli_x", app_secret="sec_x",
                app_token="app_x", table_id="tbl_x", transport="api",
            )
        base_fields = {
            "标题": "Package collision regression", "状态": ["open"],
            "领域": ["chemicals"], "优先级": ["P1"], "对象类型": ["process"],
        }
        markers = [
            ("中央调度包号", [{"text": "PKG-01"}]),
            ("coordination_json", '{"package_id":"PKG-01"}'),
            ("承接包号", ["PKG-01"]),
            ("member_json", {"package_id": "PKG-01"}),
        ]
        records = [("rec_free", {**base_fields, "需求ID": "FREE-01"})] + [
            (f"rec_managed_{index}", {**base_fields, "需求ID": f"MANAGED-{index}", column: value})
            for index, (column, value) in enumerate(markers)
        ]
        all_ids = [fields["需求ID"] for _, fields in records]
        message = "This demand belongs to the central Packages workflow. Use its original package."
        with patch.object(adapter, "raw_records", return_value=records), patch.object(
            adapter, "patch_fields"
        ) as write:
            self.assertEqual([item["demand_id"] for item in adapter.list_demands(status="open")], ["FREE-01"])
            self.assertEqual([item["demand_id"] for item in adapter.list_demands(include_expired=True)], all_ids)
            self.assertEqual(
                [item["demand_id"] for item in adapter.list_demands(status="open", include_package_managed=True)],
                all_ids,
            )
            self.assertEqual(
                [item["demand_id"] for item in adapter.list_demands(include_package_managed=False)], ["FREE-01"]
            )
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch("demand.create_adapter", return_value=adapter), redirect_stdout(stdout), redirect_stderr(stderr):
                rc = demand_cli.main(["--root", str(self.root), "pull", "--status", "open"])
            self.assertEqual(rc, 0, stderr.getvalue())
            pulled = json.loads(stdout.getvalue())
            self.assertEqual(pulled["count"], 1)
            self.assertEqual([item["demand_id"] for item in pulled["demands"]], ["FREE-01"])
            for index, (column, _) in enumerate(markers):
                demand_id = f"MANAGED-{index}"
                actions = [
                    (adapter.claim_demand, (demand_id, "worker"), {"force": False}),
                    (adapter.claim_demand, (demand_id, "worker"), {"force": True}),
                    (adapter.heartbeat_demand, (demand_id, "worker"), {}),
                    (adapter.release_demand, (demand_id, "worker"), {"force": False}),
                    (adapter.release_demand, (demand_id, "worker"), {"force": True}),
                    (adapter.close_demand, (demand_id, "blocked"), {"assignee": "worker"}),
                ]
                for action, args, kwargs in actions:
                    with self.subTest(column=column, action=action.__name__, kwargs=kwargs):
                        with self.assertRaises(DemandConflictError) as conflict:
                            action(*args, **kwargs)
                        self.assertEqual(str(conflict.exception), message)
            write.assert_not_called()

    def test_feishu_empty_package_markers_preserve_single_card_workflow(self):
        adapter = FeishuBitableAdapter(
            app_id="cli_x", app_secret="sec_x", app_token="app_x", table_id="tbl_x", transport="api"
        )
        for empty in (None, "", "  ", [], {}, ["  "], [{"text": "  "}]):
            with self.subTest(empty=empty):
                fields = {
                    "需求ID": "FREE-01", "状态": ["open"], "对象类型": ["process"],
                    **{column: empty for column in ("中央调度包号", "承接包号", "coordination_json", "member_json")},
                }

                def apply_patch_fields(table_id, record_id, updates):
                    self.assertEqual((table_id, record_id), ("tbl_x", "rec_free"))
                    fields.update(updates)

                with patch.object(adapter, "raw_records", side_effect=lambda *args, **kwargs: [("rec_free", dict(fields))]), patch.object(
                    adapter, "patch_fields", side_effect=apply_patch_fields
                ):
                    self.assertEqual([item["demand_id"] for item in adapter.list_demands(status="open")], ["FREE-01"])
                    self.assertEqual(adapter.claim_demand("FREE-01", "worker")["assignee"], "worker")

    def test_feishu_claim_cas_rejects_package_attachment_during_write(self):
        for transport in ("api", "lark-cli"):
            for marker in ("中央调度包号", "coordination_json", "承接包号", "member_json"):
                with self.subTest(transport=transport, marker=marker):
                    adapter = FeishuBitableAdapter(
                        app_id="cli_x", app_secret="sec_x", app_token="app_x", table_id="tbl_x", transport=transport
                    )
                    fields = {"需求ID": "ATTACH-01", "状态": ["open"], "对象类型": ["process"]}

                    def attach_during_write(table_id, record_id, updates):
                        self.assertEqual((table_id, record_id), ("tbl_x", "rec_attach"))
                        fields.update(updates)
                        fields[marker] = "PKG-ATTACHED"

                    with patch("shutil.which", return_value="/usr/local/bin/lark-cli"), patch.object(
                        adapter, "raw_records", side_effect=lambda *args, **kwargs: [("rec_attach", dict(fields))]
                    ) as reads, patch.object(adapter, "patch_fields", side_effect=attach_during_write) as write:
                        with self.assertRaises(DemandConflictError) as conflict:
                            adapter.claim_demand("ATTACH-01", "worker", force=True)
                        self.assertEqual(
                            str(conflict.exception),
                            "This demand belongs to the central Packages workflow. Use its original package.",
                        )
                        write.assert_called_once()
                        self.assertEqual(reads.call_count, 3)
                        expected_kwargs = {"demand_id": "ATTACH-01"}
                        for call in reads.call_args_list:
                            self.assertEqual(call.args, ("tbl_x",))
                            self.assertEqual(call.kwargs, expected_kwargs)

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

    def test_lark_refresh_uses_only_the_original_user_profile_and_package_record(self):
        from subprocess import CompletedProcess
        adapter = FeishuBitableAdapter(app_token="base", table_id="demands", transport="lark-cli",
                                      lark_cli_bin=sys.executable, lark_cli_as="user", lark_cli_profile="original")
        for status, reads in (("ready", 0), ("missing", 0), ("needs_refresh", 1)):
            identity = json.dumps({"identities": {"user": {"status": status}}})
            with patch("subprocess.run", side_effect=[CompletedProcess([], 0, identity, ""),
                                                      CompletedProcess([], 0, '{"ok": true}', "")]) as run:
                adapter.refresh_user_for_record("packages", "rec-origin")
            self.assertEqual(run.call_count, 1 + reads)
            self.assertEqual(run.call_args_list[0].args[0][1:], ["auth", "status", "--json", "--profile", "original"])
            if reads:
                self.assertEqual(run.call_args.args[0][1:], ["base", "+record-get", "--as", "user",
                                 "--base-token", "base", "--table-id", "packages", "--record-id", "rec-origin",
                                 "--format", "json", "--profile", "original"])
        failed = CompletedProcess([], 5, "", "token storage is not writable while refreshing: unrelated private text")
        with patch("subprocess.run", return_value=failed):
            for write, expected in ((False, DemandError), (True, DemandEffectUnknownError)):
                with self.assertRaisesRegex(expected, "credential store") as result:
                    adapter._run_lark_cli([], write=write)
                self.assertNotIn("private text", str(result.exception))
        api_failure = CompletedProcess([], 1, "", '{"error":{"code":800030201,"hint":"private data"}}')
        with patch("subprocess.run", return_value=api_failure):
            for write, expected in ((False, DemandError), (True, DemandEffectUnknownError)):
                with self.assertRaisesRegex(expected, "API error 800030201") as result:
                    adapter._run_lark_cli([], write=write)
                self.assertNotIn("private data", str(result.exception))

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
        filter_queries = []
        row_state = {
            "需求ID": "FORM-NEW-01",
            "标题": "Form intake",
            "领域": ["chemicals"],
            "优先级": ["P1"],
            "状态": None,
            "对象类型": ["process"],
            "认领人": None,
            "认领时间": None,
            "租约截止": None,
            "更新时间": None,
        }

        class FakeCompleted:
            def __init__(self, stdout, returncode=0):
                self.stdout = stdout
                self.stderr = ""
                self.returncode = returncode

        def fake_run(cmd, capture_output=True, text=True, timeout=20, check=False):
            if "+record-list" in cmd:
                if "--filter-json" in cmd:
                    filter_queries.append(json.loads(cmd[cmd.index("--filter-json") + 1]))
                cols = list(row_state.keys())
                return FakeCompleted(
                    json.dumps(
                        {
                            "ok": True,
                            "data": {
                                "fields": cols,
                                "record_id_list": ["rec_form_01"],
                                "data": [[row_state[c] for c in cols]],
                                "has_more": False,
                            },
                        }
                    )
                )
            if "+record-upsert" in cmd:
                payload = json.loads(cmd[cmd.index("--json") + 1])
                upserts.append((cmd[cmd.index("--record-id") + 1], payload))
                row_state["标题"] = "concurrent editor"
                row_state.update(payload)
                return FakeCompleted(json.dumps({"ok": True, "data": {}}))
            raise AssertionError(f"Unexpected lark-cli invocation: {cmd}")

        with patch("shutil.which", return_value="/opt/homebrew/bin/lark-cli"), patch(
            "subprocess.run", side_effect=fake_run
        ):
            items = adapter.list_demands(status="open")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["demand_id"], "FORM-NEW-01")
            self.assertEqual(items[0]["status"], "open")
            self.assertEqual(filter_queries, [])

            observed = adapter.claim_demand("FORM-NEW-01", "worker-1", lease_hours=4)
            self.assertEqual(observed["status"], "claimed")
            self.assertEqual(observed["assignee"], "worker-1")
            self.assertEqual(observed["title"], "concurrent editor")
            self.assertNotIn("标题", upserts[-1][1])
            self.assertGreaterEqual(len(filter_queries), 2)
            self.assertEqual(
                filter_queries[-1],
                {"logic": "and", "conditions": [["需求ID", "==", "FORM-NEW-01"]]},
            )
            self.assertEqual(upserts[-1][0], "rec_form_01")
            self.assertEqual(upserts[-1][1]["状态"], ["claimed"])
            self.assertEqual(upserts[-1][1]["认领人"], "worker-1")

            adapter.release_demand("FORM-NEW-01", "worker-1", force=True)
            self.assertEqual(upserts[-1][1]["状态"], ["open"])
            self.assertIsNone(upserts[-1][1]["认领人"])
            self.assertIsNone(upserts[-1][1]["租约截止"])

    def test_feishu_claim_and_heartbeat_cas_lost_race_raise_conflict(self):
        adapter = FeishuBitableAdapter(
            app_token="app_tok",
            table_id="tbl_tok",
            transport="lark-cli",
            lark_cli_bin="lark-cli",
            lark_cli_as="user",
        )

        class FakeCompleted:
            def __init__(self, stdout, returncode=0):
                self.stdout = stdout
                self.stderr = ""
                self.returncode = returncode

        row_state = {
            "需求ID": "RACE-01",
            "标题": "Concurrent card",
            "领域": ["chemicals"],
            "优先级": ["P1"],
            "状态": ["open"],
            "对象类型": ["process"],
            "认领人": None,
            "认领时间": None,
            "租约截止": None,
            "更新时间": None,
        }

        def fake_race_claim(cmd, capture_output=True, text=True, timeout=20, check=False):
            if "+record-list" in cmd:
                cols = list(row_state.keys())
                return FakeCompleted(
                    json.dumps(
                        {
                            "ok": True,
                            "data": {
                                "fields": cols,
                                "record_id_list": ["rec_race_01"],
                                "data": [[row_state[c] for c in cols]],
                                "has_more": False,
                            },
                        }
                    )
                )
            if "+record-upsert" in cmd:
                # Simulate another worker overwriting the same Feishu row before readback CAS check.
                row_state["状态"] = ["claimed"]
                row_state["认领人"] = "worker-b"
                row_state["认领时间"] = "2099-01-01T00:00:00Z"
                return FakeCompleted(json.dumps({"ok": True, "data": {}}))
            raise AssertionError(f"Unexpected lark-cli invocation: {cmd}")

        with patch("shutil.which", return_value="/opt/homebrew/bin/lark-cli"), patch(
            "subprocess.run", side_effect=fake_race_claim
        ):
            with self.assertRaises(DemandConflictError) as ctx:
                adapter.claim_demand("RACE-01", "worker-a", lease_hours=4)
            self.assertIn("CAS readback conflict", str(ctx.exception))
            self.assertIn("worker-b", str(ctx.exception))

        # Now test heartbeat CAS loss: initial readback matches worker-a, upsert gets hijacked by worker-b.
        hb_state = {
            "需求ID": "RACE-02",
            "标题": "Heartbeat race card",
            "领域": ["chemicals"],
            "优先级": ["P1"],
            "状态": ["claimed"],
            "对象类型": ["process"],
            "认领人": "worker-a",
            "认领时间": "2099-01-01T00:00:00Z",
            "租约截止": "2099-01-02T00:00:00Z",
            "更新时间": "2099-01-01T00:00:00Z",
        }

        def fake_race_heartbeat(cmd, capture_output=True, text=True, timeout=20, check=False):
            if "+record-list" in cmd:
                cols = list(hb_state.keys())
                return FakeCompleted(
                    json.dumps(
                        {
                            "ok": True,
                            "data": {
                                "fields": cols,
                                "record_id_list": ["rec_race_02"],
                                "data": [[hb_state[c] for c in cols]],
                                "has_more": False,
                            },
                        }
                    )
                )
            if "+record-upsert" in cmd:
                hb_state["认领人"] = "worker-b"
                return FakeCompleted(json.dumps({"ok": True, "data": {}}))
            raise AssertionError(f"Unexpected lark-cli invocation: {cmd}")

        with patch("shutil.which", return_value="/opt/homebrew/bin/lark-cli"), patch(
            "subprocess.run", side_effect=fake_race_heartbeat
        ):
            with self.assertRaises(DemandConflictError) as hb_ctx:
                adapter.heartbeat_demand("RACE-02", "worker-a", lease_hours=8)
            self.assertIn("CAS readback conflict", str(hb_ctx.exception))
            self.assertIn("worker-b", str(hb_ctx.exception))

    def test_only_holder_or_force_can_claim_blocked_card(self):
        remote = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                      table_id="table", transport="api")
        fields = {"需求ID": "BLOCKED-01"}
        for adapter in (self.adapter, remote):
            for holder, assignee, force, allowed in (
                ("alice", "bob", False, False), (None, "bob", False, False),
                ("alice", "alice", False, True), ("alice", "bob", True, True),
            ):
                with self.subTest(adapter=type(adapter).__name__, holder=holder, assignee=assignee, force=force):
                    self.adapter.upsert_demands([{"demand_id": "BLOCKED-01", "status": "blocked", "assignee": holder}])
                    fields.update({"状态": "blocked", "认领人": holder})
                    with (patch.object(remote, "raw_records", side_effect=lambda *args, **kwargs: [("row", dict(fields))]),
                          patch.object(remote, "patch_fields", side_effect=lambda table, record, updates: fields.update(updates)) as write,
                          patch("demand_adapters.feishu_bitable.sleep", create=True)):
                        if allowed:
                            self.assertEqual(adapter.claim_demand("BLOCKED-01", assignee, force=force)["assignee"], assignee)
                        else:
                            with self.assertRaisesRegex(DemandConflictError, "blocked.*--force"):
                                adapter.claim_demand("BLOCKED-01", assignee)
                            write.assert_not_called()
                            self.assertEqual(adapter.get_demand("BLOCKED-01")["assignee"], holder)

    def test_feishu_claim_refuses_changed_preimage_even_with_force(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                       table_id="table", transport="api")
        initial = {"需求ID": "STALE-01", "状态": "open"}
        changed = {**initial, "状态": "claimed", "认领人": "other"}
        with (patch.object(adapter, "raw_records", side_effect=[[('row', initial)], [('row', changed)]]),
              patch.object(adapter, "patch_fields") as write):
            with self.assertRaisesRegex(DemandConflictError, "changed before claim"):
                adapter.claim_demand("STALE-01", "worker", force=True)
            write.assert_not_called()

    def test_feishu_claim_accepts_expired_lease_and_protects_live_lease(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                       table_id="table", transport="api")
        fields = {"需求ID": "LEASE-01", "状态": "claimed", "认领人": "other", "租约截止": "2099-01-02T00:00:00Z"}
        with (patch.object(adapter, "raw_records", side_effect=lambda *args, **kwargs: [("row", dict(fields))]),
              patch.object(adapter, "patch_fields", side_effect=lambda table, record, updates: fields.update(updates)) as write,
              patch("demand_adapters.feishu_bitable.sleep")):
            with self.assertRaisesRegex(DemandConflictError, "actively claimed"):
                adapter.claim_demand("LEASE-01", "worker")
            write.assert_not_called()
            fields["租约截止"] = "2000-01-01T00:00:00Z"
            self.assertEqual(adapter.claim_demand("LEASE-01", "worker")["assignee"], "worker")

    def test_feishu_claim_late_overwrite_allows_only_winner_to_scaffold(self):
        board_fields = {"需求ID": "LATE-01", "状态": "open"}
        row_lock = threading.Lock()
        both_ready = threading.Barrier(2, timeout=5)
        first_readback = threading.Event()
        second_write = threading.Event()

        def run(assignee):
            adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                           table_id="table", transport="api")
            run_root = (self.root / assignee).resolve()
            run_root.mkdir()
            args = demand_cli.build_parser().parse_args(["claim", "LATE-01", "--assignee", assignee, "--allow-foreign-assignee"])

            def records(*args, **kwargs):
                with row_lock:
                    snapshot = dict(board_fields)
                if assignee == "first" and snapshot.get("认领人") == "first":
                    first_readback.set()
                return [("row", snapshot)]

            def write(table, record, updates):
                both_ready.wait()
                if assignee == "second":
                    self.assertTrue(first_readback.wait(5))
                with row_lock:
                    board_fields.update(updates)
                if assignee == "second":
                    second_write.set()

            with patch.object(adapter, "raw_records", side_effect=records), patch.object(adapter, "patch_fields", side_effect=write):
                try:
                    return demand_cli.cmd_claim(adapter, run_root, args)["demand"]["assignee"]
                except DemandConflictError as exc:
                    return str(exc)

        def settle(seconds):
            self.assertGreater(seconds, 0)
            self.assertTrue(second_write.wait(5))

        with (patch("demand_adapters.feishu_bitable.sleep", side_effect=settle, create=True),
              ThreadPoolExecutor(max_workers=2) as pool):
            first = pool.submit(run, "first")
            second = pool.submit(run, "second")
            self.assertEqual(second.result(timeout=10), "second")
            self.assertIn("readback conflict", first.result(timeout=10))
        self.assertFalse((self.root / "first/workspace/runs/LATE-01").exists())
        self.assertTrue((self.root / "second/workspace/runs/LATE-01/demand.json").is_file())

    def test_feishu_filtered_reads_follow_all_pages_on_both_transports(self):
        filters = (("需求ID", "==", "D-01"), ("coordination_json", "intersects", "fixture-uuid"))
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                       table_id="table", transport="lark-cli")
        with (patch.object(adapter, "_resolve_transport", return_value="lark-cli"),
              patch.object(adapter, "_run_lark_cli", side_effect=[
                  {"data": {"fields": ["需求ID"], "data": [["D-01"]], "record_id_list": ["one"], "has_more": True}},
                  {"data": {"fields": ["需求ID"], "data": [["D-02"]], "record_id_list": ["two"], "has_more": False}},
              ]) as invoke):
            self.assertEqual([key for key, _ in adapter.raw_records("table", filters=filters)], ["one", "two"])
            for call in invoke.call_args_list:
                argv = call.args[0]
                self.assertEqual(json.loads(argv[argv.index("--filter-json") + 1]), {
                    "logic": "or", "conditions": [list(item) for item in filters],
                })
            self.assertEqual(invoke.call_args.args[0][-2:], ["--offset", "1"])

        adapter.transport = "api"
        pages = [
            {"data": {"items": [{"record_id": "one", "fields": {"需求ID": "D-01"}}],
                      "has_more": True, "page_token": "next"}},
            {"data": {"items": [{"record_id": "two", "fields": {"需求ID": "D-02"}}], "has_more": False}},
        ]
        with (patch.object(adapter, "_get_token", return_value="fixture-token"),
              patch("urllib.request.urlopen", side_effect=[io.BytesIO(json.dumps(page).encode()) for page in pages]) as open_url):
            self.assertEqual([key for key, _ in adapter.raw_records("table", filters=filters)], ["one", "two"])
            for index, call in enumerate(open_url.call_args_list):
                request = call.args[0]
                self.assertEqual(request.method, "POST")
                route = urllib.parse.urlsplit(request.full_url)
                self.assertTrue(route.path.endswith("/records/search"))
                self.assertEqual(urllib.parse.parse_qs(route.query).get("page_token"), ["next"] if index else None)
                self.assertEqual(json.loads(request.data), {"filter": {"conjunction": "or", "conditions": [
                    {"field_name": "需求ID", "operator": "is", "value": ["D-01"]},
                    {"field_name": "coordination_json", "operator": "contains", "value": ["fixture-uuid"]},
                ]}})

    def test_feishu_filtered_reads_distinguish_incomplete_pages_from_empty_results(self):
        filters = (("coordination_json", "intersects", "fixture-uuid"),)
        for mode, call, empty, incomplete in (
            ("api", "_api_json", {"items": [], "has_more": False},
             {"items": [{"record_id": "writer"}], "has_more": False}),
            ("lark-cli", "_run_lark_cli", {"data": [], "record_id_list": [], "has_more": False},
             {"data": [], "record_id_list": ["writer"], "has_more": False}),
        ):
            adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                           table_id="table", transport=mode)
            with patch.object(adapter, "_resolve_transport", return_value=mode):
                with patch.object(adapter, call, return_value={"data": empty}):
                    self.assertEqual(adapter.raw_records("table", filters=filters), [])
                for response in ({}, {"data": {}}, {"data": incomplete}):
                    with self.subTest(transport=mode, response=response), patch.object(adapter, call, return_value=response):
                        with self.assertRaisesRegex(DemandError, "invalid record"):
                            adapter.raw_records("table", filters=filters)

    def test_writer_field_visibility_follows_pages_and_preserves_unknowns(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                        table_id="demands", transport="api")
        visible = {"field_name": "member_json"}
        first = {"data": {"items": [visible], "has_more": True, "page_token": "next"}}
        last = {"data": {"items": [{"field_name": "coordination_json"}], "has_more": False}}
        required = {"member_json", "coordination_json"}
        with patch.object(adapter, "_api_json", side_effect=[first, last]) as read:
            adapter.require_readable_fields("demands", required)
            self.assertIn("page_token=next", read.call_args.args[1])
        with patch.object(adapter, "_api_json", return_value={"data": {"items": [visible], "has_more": False}}):
            with self.assertRaisesRegex(DemandConfigError, "coordination_json"):
                adapter.require_readable_fields("demands", required)
        with patch.object(adapter, "_api_json", return_value=first):
            with self.assertRaisesRegex(DemandError, "pagination"):
                adapter.require_readable_fields("demands", required)

    def test_feishu_tenant_token_refreshes_with_server_expiry(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                       table_id="table", transport="api")
        with (patch("demand_adapters.feishu_bitable.monotonic", side_effect=[100, 6999, 7000]),
              patch.object(adapter, "_http_json", side_effect=[
                  {"tenant_access_token": "first", "expire": 7200}, {"tenant_access_token": "refreshed", "expire": 7200},
              ]) as auth):
            self.assertEqual([adapter._get_token() for _ in range(3)], ["first", "first", "refreshed"])
            self.assertEqual(auth.call_count, 2)

    def test_feishu_tenant_rejection_retries_read_once_and_keeps_create_token(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                       table_id="table", transport="api")
        first = {"tenant_access_token": "first", "expire": 7200}
        next_token = {"tenant_access_token": "next", "expire": 7200}
        rejected = {"code": 99991663, "msg": "Invalid token"}
        reply = {"data": {"items": [], "has_more": False}}

        def response(payload):
            return io.BytesIO(json.dumps(payload).encode())

        denied_http = urllib.error.HTTPError("https://example.invalid", 401, "Unauthorized", {}, response(rejected))
        with patch("urllib.request.urlopen", side_effect=[response(first), denied_http, response(next_token), response(reply)]) as http:
            self.assertEqual(adapter.raw_records("table", demand_id="D-01"), [])
            writes = [http.call_args_list[i].args[0] for i in (1, 3)]
            self.assertEqual([req.get_header("Authorization") for req in writes], ["Bearer first", "Bearer next"])
            self.assertEqual(writes[0].data, writes[1].data)

        with patch("urllib.request.urlopen", side_effect=[response(rejected), response(first), response(reply)]) as http:
            adapter.create_fields("table", {"需求ID": "D-01"}, "stable-attempt")
            first_create, refreshed_create = [http.call_args_list[i].args[0] for i in (0, 2)]
            self.assertEqual(first_create.full_url, refreshed_create.full_url)
            self.assertIn("client_token=stable-attempt", first_create.full_url)
            self.assertEqual(first_create.data, refreshed_create.data)

        with patch("urllib.request.urlopen", side_effect=[response(rejected), response(next_token), response(rejected)]) as http:
            with self.assertRaisesRegex(DemandError, "99991663"):
                adapter.raw_records("table")
            self.assertEqual(http.call_count, 3)

    def test_feishu_does_not_replay_guarded_update_or_unknown_write(self):
        adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base",
                                      table_id="table", transport="api")
        def response(payload):
            return io.BytesIO(json.dumps(payload).encode())

        auth = {"tenant_access_token": "fixture-token", "expire": 7200}
        with patch("urllib.request.urlopen", side_effect=[response(auth), response({"code": 99991665})]) as http:
            with self.assertRaisesRegex(DemandError, "99991665"):
                adapter.patch_fields("table", "row", {"状态": "claimed"})
            self.assertEqual(http.call_count, 2)
        with patch("urllib.request.urlopen", side_effect=[response(auth), TimeoutError()]) as http:
            with self.assertRaises(DemandEffectUnknownError):
                adapter.create_fields("table", {"需求ID": "D-01"}, "stable-attempt")
            self.assertEqual(http.call_count, 2)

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

    def test_remapped_skeleton_normalizes_legacy_m3_ref_unit_to_locked_kg(self):
        refs = self.root / "workspace" / "references" / "flow-lock-v2"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "locked_skeleton_flow_remapping.json").write_text(
            json.dumps(
                {
                    "v1_to_v2_canonical_id": {},
                    "v2_canonical_flow_keys": {
                        "cf_held_m3_target": {
                            "final_flow_key": "TO_CREATE_IN_DW:cf_held_m3_target",
                            "locked_ref_unit": "kg",
                            "closure_status": "TO_BUILD",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        (refs / "panoramic_process_skeletons.jsonl").write_text(
            json.dumps(
                {
                    "skeleton_id": "skel_cf_held_m3_target",
                    "layer_type": "UNIT_PROCESS_BASE",
                    "target_flow_id": "cf_held_m3_target",
                    "ref_unit": "m3",
                    "inputs": [],
                    "outputs": [
                        {
                            "flow_ref": "cf_held_m3_target",
                            "is_qref": True,
                            "coeff_est": 1.0,
                            "unit": "m3",
                        }
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        self.adapter.upsert_demands(
            [
                {
                    "demand_id": "P2-HELD-M3",
                    "title": "Held M3 Replacement",
                    "domain": "phase2-gap-closure",
                    "priority": "P1",
                    "status": "open",
                    "target_type": "flow",
                    "target_ref": "TO_CREATE_IN_DW:cf_held_m3_target",
                    "canonical_flow_id": "cf_held_m3_target",
                    "build_wave": "Wave_1_Foundation",
                    "closure_status": "TO_BUILD",
                    "deliverable_type": "Flow + Process",
                    "flow_status": "缺UUID（随Process新建）",
                }
            ],
            merge=True,
        )
        rc = demand_cli.main(
            ["--root", str(self.root), "--adapter", "file", "claim", "P2-HELD-M3", "--assignee", "bob"]
        )
        self.assertEqual(rc, 0)
        skel = json.loads((self.root / "workspace" / "runs" / "P2-HELD-M3" / "skeleton.json").read_text(encoding="utf-8"))
        self.assertEqual(skel["ref_unit"], "kg")
        self.assertEqual(skel["legacy_skeleton_ref_unit"], "m3")
        self.assertIn("unit_basis_warning", skel)
        self.assertEqual(skel["outputs"][0]["unit"], "kg")
        self.assertEqual(skel["outputs"][0]["legacy_unit"], "m3")
        self.assertEqual(skel["outputs"][0]["locked_flow_key"], "TO_CREATE_IN_DW:cf_held_m3_target")

    def test_close_draft_for_review_archives_protects_claim_and_exports_console_issue(self):
        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "--adapter", "file", "claim", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        run_dir = self.root / "workspace" / "runs" / "T-ELEC-01"
        (run_dir / "console_action_needed.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-11-26T12:00:00Z",
                    "demand_id": "T-ELEC-01",
                    "persistence_status": "state0_saved_and_readback_verified",
                    "post_publish_console_migration": {
                        "action_type": "REPLACE_HELD_M3_FLOW_AND_CONVERT_EDGES",
                        "affected_live_consumer_edge_count": 3,
                    },
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(
            demand_cli.main(
                [
                    "--root",
                    str(self.root),
                    "--adapter",
                    "file",
                    "close",
                    "T-ELEC-01",
                    "--assignee",
                    "alice",
                    "--status",
                    "draft_for_review",
                    "--reason-code",
                    "draft_saved:ready-for-submit",
                    "--result-ref",
                    "5a489596@01.01.000",
                    "--summary",
                    "State=0 saved and readback verified, awaiting submit authorization.",
                ]
            ),
            0,
        )
        self.assertFalse(run_dir.exists())
        draft_dir = self.root / "workspace" / "archive" / "draft-saved" / "T-ELEC-01"
        outcome = json.loads((draft_dir / "OUTCOME.json").read_text(encoding="utf-8"))
        self.assertEqual(outcome["status"], "draft_for_review")
        self.assertEqual(outcome["archived_to"], "workspace/archive/draft-saved/T-ELEC-01")
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "draft_for_review")

        with self.assertRaises(DemandConflictError):
            self.adapter.claim_demand("T-ELEC-01", "bob")

        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "export-console-issue", "T-ELEC-01"]),
            0,
        )

    def test_export_console_issue_supports_locked_flow_metadata_cleanup(self):
        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "--adapter", "file", "claim", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        run_dir = self.root / "workspace" / "runs" / "T-ELEC-01"
        (run_dir / "console_action_needed.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-11-26T13:47:00Z",
                    "demand_id": "T-ELEC-01",
                    "persistence_status": "state0_saved_and_readback_verified",
                    "net_new_artifacts": {
                        "process": {"uuid": "7d60aa5b-8b43-4903-9585-6f5620daf599", "version": "01.00.000", "location": "CN"}
                    },
                    "post_publish_console_migration": {
                        "action_type": "HARMONIZE_LOCKED_FLOW_PRESSURE_METADATA_AND_TSR_MLT",
                        "target_locked_flow": {
                            "uuid": "293f9fd9-5182-4d35-8aa5-ce73d4f322b7",
                            "version": "01.01.000",
                            "current_flowProperties_label": "11.0 MPaG",
                            "unit": "kg",
                            "defects": ["Pressure label mismatch against ~1.0 MPa demand"],
                        },
                        "affected_live_consumer_edge_count": 275,
                        "audit_warning": "Audit high-pressure steam edges before harmonizing label.",
                    },
                }
            ),
            encoding="utf-8",
        )
        out_md = self.root / "workspace" / "archive" / "console-handoff" / "T-ELEC-01.md"
        self.assertEqual(
            demand_cli.main(
                ["--root", str(self.root), "export-console-issue", "T-ELEC-01", "--output", str(out_md)]
            ),
            0,
        )
        rendered = out_md.read_text(encoding="utf-8")
        self.assertIn("Target Locked Flow (No Net-New Flow)", rendered)
        self.assertIn("293f9fd9-5182-4d35-8aa5-ce73d4f322b7@01.01.000", rendered)
        self.assertIn("### 4. Locked Flow Metadata Cleanup Scope", rendered)
        self.assertIn("current label: `11.0 MPaG`", rendered)
        self.assertIn("Target Flow Defects", rendered)
        self.assertNotIn("- -> -", rendered)

    def test_close_rolls_back_local_state_on_deterministic_board_error(self):
        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "--adapter", "file", "claim", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        args = [
            "--root", str(self.root), "--adapter", "file", "close", "T-ELEC-01",
            "--assignee", "alice", "--status", "draft_for_review",
            "--reason-code", "draft_saved:ready-for-submit",
            "--result-ref", "5a489596@01.01.000",
            "--summary", "Ready for submit.",
        ]
        with patch.object(FileDemandAdapter, "close_demand", side_effect=DemandConflictError("simulated HTTP 400")), redirect_stderr(io.StringIO()):
            self.assertEqual(demand_cli.main(args), 1)
        self.assertTrue((self.root / "workspace" / "runs" / "T-ELEC-01").is_dir())
        self.assertFalse((self.root / "workspace" / "archive" / "draft-saved" / "T-ELEC-01").exists())
        self.assertEqual(list((self.root / "workspace" / ".demand-close").rglob("*.json")), [])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(demand_cli.main(args), 0)
        self.assertTrue((self.root / "workspace" / "archive" / "draft-saved" / "T-ELEC-01").is_dir())
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "draft_for_review")

    def test_close_retry_normalizes_env_assignee_with_explicit_flag(self):
        import os

        self.assertEqual(
            demand_cli.main(["--root", str(self.root), "--adapter", "file", "claim", "T-ELEC-01", "--assignee", "alice"]),
            0,
        )
        base_args = [
            "--root", str(self.root), "--adapter", "file", "close", "T-ELEC-01",
            "--status", "draft_for_review",
            "--reason-code", "draft_saved:ready-for-submit",
            "--result-ref", "5a489596@01.01.000",
            "--summary", "Ready for submit.",
        ]
        with patch.dict(os.environ, {"DEMAND_ASSIGNEE": "alice"}):
            with patch.object(FileDemandAdapter, "close_demand", side_effect=OSError("network down")), redirect_stderr(io.StringIO()):
                self.assertEqual(demand_cli.main(base_args), 1)
            pending = list((self.root / "workspace" / ".demand-close").rglob("*.json"))
            self.assertEqual(len(pending), 1)
            self.assertFalse(json.loads(pending[0].read_text(encoding="utf-8"))["outcome"]["board_confirmed"])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(demand_cli.main(base_args + ["--assignee", "alice"]), 0)
        self.assertTrue(json.loads(pending[0].read_text(encoding="utf-8"))["outcome"]["board_confirmed"])
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "draft_for_review")

    def test_claim_enforces_freshness_gate_unless_allow_stale_tools(self):
        import check_upstream_updates

        (self.root / "skills-lock.json").write_text(
            json.dumps(
                {
                    "schema": "data-workspace.skills-lock.v1",
                    "source": {"repository": "tiangong-lca/agent-skills", "commit": "1" * 40},
                }
            ),
            encoding="utf-8",
        )
        cache_path = self.root / ".harness-local" / "upstream-updates" / "latest.json"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "schema": check_upstream_updates.SCHEMA,
                    "checked_at": check_upstream_updates._utc_iso(),
                    "local_binding_fingerprint": check_upstream_updates._local_binding_fingerprint(self.root),
                    "updates_available": True,
                    "all_checks_succeeded": True,
                    "blocking_updates": [
                        {
                            "name": "@tiangong-lca/cli",
                            "kind": "npm",
                            "local": "0.4.5",
                            "remote": "0.4.6",
                            "status": "update_available",
                        }
                    ],
                    "advisory_updates": [],
                    "items": [],
                }
            ),
            encoding="utf-8",
        )

        err = io.StringIO()
        with redirect_stderr(err):
            rc_blocked = demand_cli.main(
                ["--root", str(self.root), "--adapter", "file", "claim", "T-ELEC-01", "--assignee", "alice"]
            )
        self.assertEqual(rc_blocked, 1)
        err_payload = json.loads(err.getvalue())
        self.assertEqual(err_payload["error"], "StaleToolchainError")
        self.assertIn("@tiangong-lca/cli", err_payload["message"])
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "open")
        self.assertFalse((self.root / "workspace" / "runs" / "T-ELEC-01" / "demand.json").exists())

        out = io.StringIO()
        with redirect_stdout(out):
            rc_allowed = demand_cli.main(
                [
                    "--root",
                    str(self.root),
                    "--adapter",
                    "file",
                    "claim",
                    "T-ELEC-01",
                    "--assignee",
                    "alice",
                    "--allow-stale-tools",
                ]
            )
        self.assertEqual(rc_allowed, 0)
        ok_payload = json.loads(out.getvalue())
        self.assertEqual(ok_payload["upstream_freshness"]["gate_status"], "bypassed_explicitly")
        self.assertEqual(self.adapter.get_demand("T-ELEC-01")["status"], "claimed")

    def test_remote_board_requires_valid_demand_assignee_and_blocks_worker_aliases(self):
        remote = FeishuBitableAdapter(
            app_id="fixture", app_secret="fixture", app_token="base", table_id="table", transport="api"
        )
        board_rows = [
            (
                "rec_01",
                {
                    "需求ID": "FEISHU-01",
                    "标题": "Canonical owner check",
                    "领域": ["chemicals"],
                    "优先级": ["P1"],
                    "状态": ["open"],
                    "对象类型": ["process"],
                },
            )
        ]

        def fake_patch(_table_id, _record_id, updates):
            board_rows[0][1].update(updates)

        # Unset DEMAND_ASSIGNEE on remote board fails closed (no USER fallback, no invented worker names).
        with (
            patch.dict(os.environ, {"USER": "a17919"}, clear=True),
            patch("demand.create_adapter", return_value=remote),
            patch.object(remote, "raw_records", side_effect=lambda *args, **kwargs: [(k, dict(v)) for k, v in board_rows]),
            patch.object(remote, "patch_fields", side_effect=fake_patch) as write,
        ):
            for extra in ([], ["--assignee", "nat-w1-batch1"]):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = demand_cli.main(
                        ["--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01", "--no-scaffold", *extra]
                    )
                self.assertEqual(rc, 1)
                self.assertEqual(json.loads(err.getvalue())["error"], "DemandConfigError")
            write.assert_not_called()

            # Read-only pull --assignee still works without DEMAND_ASSIGNEE.
            out = io.StringIO()
            with redirect_stdout(out):
                rc_pull = demand_cli.main(["--root", str(self.root), "--adapter", "feishu", "pull", "--assignee", "other"])
            self.assertEqual(rc_pull, 0)

        # Invalid handles (asset username, worker alias, uppercase, placeholder) are rejected.
        for bad_handle in ("a17919", "auto-worker-1", "nat-w1-batch1", "local-operator", "<your-name>", "Alice"):
            with (
                patch.dict(os.environ, {"DEMAND_ASSIGNEE": bad_handle}, clear=True),
                patch("demand.create_adapter", return_value=remote),
                patch.object(remote, "raw_records", return_value=board_rows),
                patch.object(remote, "patch_fields") as write,
                redirect_stderr(io.StringIO()),
            ):
                rc = demand_cli.main(["--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01", "--no-scaffold"])
                self.assertEqual(rc, 1, bad_handle)
                write.assert_not_called()

        # Valid DEMAND_ASSIGNEE allows omitting --assignee, same handle, or <handle>/<tag>, and rejects foreign aliases unless --allow-foreign-assignee.
        with (
            patch.dict(os.environ, {"DEMAND_ASSIGNEE": "alice"}, clear=True),
            patch("demand.create_adapter", return_value=remote),
            patch.object(remote, "raw_records", side_effect=lambda *args, **kwargs: [(k, dict(v)) for k, v in board_rows]),
            patch.object(remote, "patch_fields", side_effect=fake_patch),
        ):
            for bad_explicit in ("bob", "nat-w1-batch1", "alice/", "alice/a/b"):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = demand_cli.main(
                        ["--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01", "--assignee", bad_explicit, "--no-scaffold"]
                    )
                self.assertEqual(rc, 1, bad_explicit)
                self.assertEqual(json.loads(err.getvalue())["error"], "DemandConflictError")

            # Omit --assignee -> resolves to alice.
            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main(["--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01", "--no-scaffold"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "alice")

            # <handle>/<tag> sub-batch tag -> allowed for claim, heartbeat, and close.
            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main(["--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01", "--assignee", "alice/w1-batch1", "--force", "--no-scaffold"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "alice/w1-batch1")

            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main(["--root", str(self.root), "--adapter", "feishu", "heartbeat", "FEISHU-01", "--assignee", "alice/w1-batch1"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "alice/w1-batch1")

            # Close with matching <handle>/<tag> works; mismatched foreign alias fails ownership check.
            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main([
                    "--root", str(self.root), "--adapter", "feishu", "close", "FEISHU-01",
                    "--status", "blocked", "--assignee", "alice/w1-batch1", "--summary", "blocked self",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "alice/w1-batch1")

            err = io.StringIO()
            with redirect_stderr(err):
                rc = demand_cli.main([
                    "--root", str(self.root), "--adapter", "feishu", "close", "FEISHU-01",
                    "--status", "blocked", "--assignee", "nat-w1-batch1", "--summary", "blocked",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(err.getvalue())["error"], "DemandConflictError")

            # --allow-foreign-assignee lets an explicit override claim & close for another assignee.
            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main([
                    "--root", str(self.root), "--adapter", "feishu", "claim", "FEISHU-01",
                    "--assignee", "bob", "--allow-foreign-assignee", "--force", "--no-scaffold",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "bob")

            out = io.StringIO()
            with redirect_stdout(out):
                rc = demand_cli.main([
                    "--root", str(self.root), "--adapter", "feishu", "close", "FEISHU-01",
                    "--status", "blocked", "--assignee", "bob", "--allow-foreign-assignee", "--summary", "override",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["demand"]["assignee"], "bob")

    def test_feishu_default_timeout_45s_and_read_only_backoff_retry(self):
        default_adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base", table_id="table")
        self.assertEqual(default_adapter.timeout_seconds, 45.0)
        with patch.dict(os.environ, {"FEISHU_TIMEOUT_SECONDS": "60", "FEISHU_READ_RETRIES": "4"}):
            env_adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base", table_id="table")
            self.assertEqual(env_adapter.timeout_seconds, 60.0)
            self.assertEqual(env_adapter.read_retries, 4)

        # Read-only lark-cli timeout retries cleanly; write timeout NEVER retries.
        cli_adapter = FeishuBitableAdapter(
            app_token="base", table_id="table", transport="lark-cli", read_retries=3, retry_backoff_seconds=0.0
        )
        ok_proc = subprocess.CompletedProcess(
            ["lark-cli"],
            0,
            stdout=json.dumps({"ok": True, "data": {"fields": [], "record_id_list": [], "data": [], "has_more": False}}),
            stderr="",
        )
        with (
            patch("shutil.which", return_value="/usr/bin/lark-cli"),
            patch("subprocess.run", side_effect=[subprocess.TimeoutExpired(["lark-cli"], 45), ok_proc]) as run_mock,
        ):
            self.assertEqual(cli_adapter.raw_records("table"), [])
            self.assertEqual(run_mock.call_count, 2)

        with (
            patch("shutil.which", return_value="/usr/bin/lark-cli"),
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["lark-cli"], 45)) as run_mock,
        ):
            with self.assertRaises(DemandEffectUnknownError):
                cli_adapter.patch_fields("table", "rec_1", {"状态": ["claimed"]})
            self.assertEqual(run_mock.call_count, 1)

        # Read-only HTTP API timeout retries cleanly; write HTTP timeout NEVER retries.
        http_adapter = FeishuBitableAdapter(
            app_id="fixture", app_secret="fixture", app_token="base", table_id="table",
            transport="api", read_retries=3, retry_backoff_seconds=0.0,
        )
        auth_ok = io.BytesIO(json.dumps({"tenant_access_token": "tok", "expire": 7200}).encode())
        read_ok = io.BytesIO(json.dumps({"data": {"items": [], "has_more": False}}).encode())
        with patch("urllib.request.urlopen", side_effect=[auth_ok, TimeoutError(), read_ok]) as url_mock:
            self.assertEqual(http_adapter.raw_records("table"), [])
            self.assertEqual(url_mock.call_count, 3)

        http_adapter_write = FeishuBitableAdapter(
            app_id="fixture", app_secret="fixture", app_token="base", table_id="table",
            transport="api", read_retries=3, retry_backoff_seconds=0.0,
        )
        auth_ok2 = io.BytesIO(json.dumps({"tenant_access_token": "tok", "expire": 7200}).encode())
        with patch("urllib.request.urlopen", side_effect=[auth_ok2, TimeoutError()]) as url_mock:
            with self.assertRaises(DemandEffectUnknownError):
                http_adapter_write.patch_fields("table", "rec_1", {"状态": "claimed"})
            self.assertEqual(url_mock.call_count, 2)

    def test_render_console_issue_rejects_string_items_in_structured_fields(self):
        with self.assertRaisesRegex(ValueError, "blocking_prerequisites\\[0\\]"):
            demand_cli._render_console_issue_markdown(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-12-01T00:00:00Z",
                    "demand_id": "D-BAD-01",
                    "persistence_status": "local_only",
                    "blocking_prerequisites": ["must-be-dict"],
                },
                "workspace/runs/D-BAD-01/console_action_needed.json",
            )
        with self.assertRaisesRegex(ValueError, "legacy_held_flow"):
            demand_cli._render_console_issue_markdown(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-12-01T00:00:00Z",
                    "demand_id": "D-BAD-02",
                    "persistence_status": "local_only",
                    "post_publish_console_migration": {
                        "action_type": "REPOINT",
                        "legacy_held_flow": "not-a-dict",
                    },
                },
                "workspace/runs/D-BAD-02/console_action_needed.json",
            )


if __name__ == "__main__":
    unittest.main()
