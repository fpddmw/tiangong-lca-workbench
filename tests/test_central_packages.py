"""Offline central assignments, board recovery and independent decision authority."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from contextlib import closing, contextmanager, redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import urllib.error
import uuid
import warnings
from unittest.mock import patch

import central_packages
import demand
from demand_adapters.base import DemandConfigError, DemandConflictError, DemandEffectUnknownError, DemandError, parse_utc
from demand_adapters.file_adapter import FileDemandAdapter
from demand_adapters.package_board import (
    FilePackageBoard, FeishuPackageBoard, guard_legacy_demand, open_package_board,
)
from demand_adapters.feishu_bitable import FeishuBitableAdapter, _unwrap_cell
import harness_tasks as tasks
from task_ledger import decisions

BIN = Path(demand.__file__).parent


def filtered_records(records, filters=()):
    result = []
    for record, fields in records:
        for column, operator, expected in filters:
            value = _unwrap_cell(fields.get(column))
            if (operator == "==" and value == expected) or (operator == "intersects" and expected in str(value)):
                break
        else:
            if filters:
                continue
        result.append((record, fields))
    return result


def create_fixture(root, lead, *, package="PKG-01", machine=None, path=None):
    control = root / ".control"
    control.mkdir(exist_ok=True)
    path = path or root / "central.json"
    config = {"board_id": "offline-board", "central_principals": ["central-operator"],
              "central_file": str(path), "board_url": "https://example.invalid/central-base"}
    runtime_path = control / "runtime.local.json"
    runtime = json.loads(runtime_path.read_bytes()) if runtime_path.is_file() else {}
    runtime_path.write_text(json.dumps({**runtime, "central_board": config}))
    brief = root / "original.md"
    brief.write_text("Use the two verified local deliveries and retain the original limits.\n")
    assignment = {"board_id": config["board_id"], "package_id": package, "decided_by": "central-operator",
                  "assignment_revision": 1, "state": "assigned", "assigned_at": "2026-11-26T08:00:00+00:00",
                  "lead": {"host": "codex", "kind": "thread", "id": lead},
                  "machine": machine or socket.gethostname(),
                  "purpose": "Verify the package for the original use",
                  "brief_ref": "https://example.invalid/original-brief",
                  "brief_sha256": hashlib.sha256(brief.read_bytes()).hexdigest()}
    if not path.is_file():
        path.write_text(json.dumps({
            "board_id": config["board_id"],
            "packages": [{"package_id": package, "record_id": "package-row", "central": assignment}],
            "demands": [{"需求ID": "DEMAND-A", "record_id": "demand-row", "central": {
                "decided_by": "central-operator", "package_id": package, "assignment_revision": 1,
                "target_uuid": "11111111-1111-1111-1111-111111111111", "writer_package_id": package,
            }}],
            "reviews": [],
        }))
    return config, brief, path


class CentralPackagesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.config, self.brief, self.central = create_fixture(self.root, "lead")
        self.board = FileDemandAdapter(self.root / "workspace/inbox/demands.json")
        self.env = patch.dict(os.environ, {"CODEX_THREAD_ID": "lead", "DEMAND_ADAPTER": "file"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def cli(self, *args, code=0, root=None, actor="lead", command="demand"):
        root = root or self.root
        result = subprocess.run([sys.executable, str(BIN / (command + ".py")), "--root", str(root), *args],
                                env={**os.environ, "CODEX_THREAD_ID": actor}, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        response = result.stdout or result.stderr
        try:
            return json.loads(response)
        except json.JSONDecodeError:
            if code and command == "harness":
                return {"message": response}
            raise

    def local_cli(self, *args, code=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with warnings.catch_warnings(), redirect_stdout(stdout), redirect_stderr(stderr):
            warnings.simplefilter("ignore", ResourceWarning)
            result = demand.main(["--root", str(self.root), *args])
        self.assertEqual(result, code, stderr.getvalue())
        return json.loads(stdout.getvalue() or stderr.getvalue())

    def claim(self):
        return self.cli("claim-package", "PKG-01", "--brief", str(self.brief))

    def central_review(self, rid, **values):
        raw = json.loads(self.central.read_bytes())
        row = next((item for item in raw["reviews"] if item["review_id"] == rid), None)
        if row is None:
            row = {"review_id": rid, "record_id": "row-" + rid}
            raw["reviews"].append(row)
        row["central"] = {"board_id": "offline-board", "package_id": "PKG-01", "review_id": rid,
                          "assignment_revision": 1, "decided_by": "central-operator",
                          "original_text": "Original central decision retained.", **values}
        self.central.write_text(json.dumps(raw))

    def open_offer(self):
        data = json.loads(self.central.read_bytes())
        offer = data["packages"][0]["central"]
        for field in ("machine", "lead", "assigned_at", "brief_sha256"):
            del offer[field]
        offer.update(state="open", required_scope=["S-01"], work_bundle="water", allow_bundle_expansion=True)
        self.central.write_text(json.dumps(data))
        return data

    @contextmanager
    def native_claim_journal(self, rows, *, last_number, **settings):
        config = {**self.config, "central_authority": "protected-fields", "layout": "native",
                  "central_actors": {"central-operator": {"host": "codex", "kind": "thread", "id": "operator"}},
                  **settings}
        (self.root / ".control/runtime.local.json").write_text(json.dumps({"central_board": config}))
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared", transport="api",
                                       app_id="test", app_secret="test")

        def create(table, fields, token):
            nonlocal last_number
            last_number += 1
            rows[f"record-{last_number}"] = {**fields, "领取序号": last_number}

        with (patch("demand.create_adapter", return_value=adapter),
              patch("demand_adapters.create_adapter", return_value=adapter),
              patch.object(adapter, "raw_records", side_effect=lambda table, *, filters=(): filtered_records(rows.items(), filters)),
              patch.object(adapter, "require_auto_number"),
              patch.object(adapter, "create_fields", side_effect=create),
              patch.object(adapter, "patch_fields", side_effect=lambda table, key, updates: rows[key].update(updates))):
            yield

    def native_offer_fields(self):
        return {"package_id": "PKG-01", "分配状态": ["open"], "用途": "Exact original use",
                "范围项": "S-01", "验收标准": "Reproduce S-01", "领取序号": 1}

    def test_open_package_race_across_checkouts_continues_into_delivery(self):
        self.open_offer()
        self.assertEqual(self.cli("list-packages")["packages"][0]["status"], "open")
        other = self.root / "second-checkout"
        other.mkdir()
        create_fixture(other, "other-lead", path=self.central)
        roots = {"lead": self.root, "other-lead": other}
        processes = {
            name: subprocess.Popen([sys.executable, str(BIN / "demand.py"), "--root", str(root),
                                    "claim-package", "PKG-01"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env={**os.environ, "CODEX_THREAD_ID": name})
            for name, root in roots.items()
        }
        outputs = {name: process.communicate(timeout=25) for name, process in processes.items()}
        self.assertEqual(sorted(p.returncode for p in processes.values()), [0, 1], outputs)
        winner = next(name for name, process in processes.items() if process.returncode == 0)
        loser = next(name for name in roots if name != winner)
        self.assertIn(winner, json.loads(outputs[loser][1])["message"])
        self.assertFalse((roots[loser] / ".control/harness.sqlite").exists())
        def won(*args, **kw):
            return self.cli(*args, actor=winner, root=roots[winner], **kw)
        first = json.loads(outputs[winner][0])
        self.assertEqual(won("claim-package", "PKG-01"), first)
        self.assertEqual(won("list-packages")["packages"][0]["lead"]["id"], winner)
        self.assertEqual(won("--package", "PKG-01", command="context")["current"]["work"]["task"]["id"],
                         first["task"]["id"])
        child = won("expand-package", "PKG-01", "--new", "intermediate", "--title", "Intermediate",
                    "--target-type", "flow", "--scope-summary", "Needed for S-01")
        self.assertEqual(child["status"], "attached")
        delivered = won("deliver-package", "PKG-01", "--stage", "--result-ref", "https://example.invalid/verified",
                        "--evidence", str(roots[winner] / "original.md"))
        self.central_review("stage-accept", revision=1, plan_revision=1, action="accepted",
                            delivery_receipt_id=delivered["receipt"]["receipt_id"])
        self.assertEqual(won("sync", "--package", "PKG-01")["status"], "partially_delivered")

        task_id = first["task"]["id"]
        brief = roots[winner] / "original.md"
        original = {"path": str(brief), "sha256": hashlib.sha256(brief.read_bytes()).hexdigest()}
        contract = roots[winner] / "contract.json"
        contract.write_text(json.dumps({"purpose": "Deliver the reproducible fixture evidence", "endpoint": "evidence",
            "scope_boundary": {"in_scope": "S-01", "out_of_scope": "Platform writes"},
            "acceptance": {"text": "Verify the fixture result", "refs": [original]}, "authority_refs": []}))
        def work(*args):
            return won(*args, command="harness")
        work("work-contract", "--task", task_id, "--set", str(contract), "--source", str(brief))
        request = work("work-request", "--task", task_id, "--brief", str(brief), "--contract", str(contract),
                       "--scope", "S-01")
        scope = roots[winner] / "scope.json"
        scope.write_text(json.dumps({"items": [{"scope_id": "S-01", "kind": "deliverable",
            "label": "Original use", "target_endpoint": "evidence", "source_refs": [original]}],
            "source_ref": original, "links": [{"request_id": request["id"], "scope_ids": ["S-01"]}],
            "verified_scope_ids": ["S-01"]}))
        work("work-scope", "--task", task_id, "--apply", str(scope))
        returned = work("work-return", "--request", request["id"], "--result", str(brief), "--scope", "S-01")
        work("work-dispose", "--return-id", returned["id"], "--use", "adopt", "--decision", str(brief),
             "--scope", "S-01", "--acceptance", "final")
        whole = won("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/result",
                    "--evidence", str(brief))
        self.central_review("whole-accept", revision=1, plan_revision=1, action="accepted",
                            delivery_receipt_id=whole["receipt"]["receipt_id"])
        self.assertEqual(won("sync", "--package", "PKG-01")["status"], "accepted")

    def test_published_scope_change_or_withdrawal_fences_original(self):
        data = self.open_offer()
        self.cli("claim-package", "PKG-01")
        data["packages"][0]["central"]["purpose"] = "A different purpose"
        self.central.write_text(json.dumps(data))
        self.assertIn("changed", self.cli("heartbeat-package", "PKG-01", code=1)["message"])
        self.assertIn("changed", self.cli("claim-package", "PKG-01", actor="another", code=1)["message"])
        data["packages"][0]["central"]["state"] = "withdrawn"
        self.central.write_text(json.dumps(data))
        self.assertFalse(self.cli("list-packages")["packages"])
        self.cli("heartbeat-package", "PKG-01", code=1)

    def test_native_open_offer_lost_ack_and_out_of_order_visibility(self):
        config = {**self.config, "central_authority": "protected-fields", "layout": "native", "central_principals": [], "claim_ack_column": "claim_ack_json"}
        (self.root / ".control/runtime.local.json").write_text(json.dumps({"central_board": config}))
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared", transport="api", app_id="test", app_secret="test")
        rows = {"pub": {"package_id": "PKG-01", "分配状态": ["open"], "用途": "Exact original use",
                        "范围项": "S-01", "验收标准": "Reproduce S-01", "工作包分组": "water", "允许组内接入": True,
                        "领取序号": "0001"}}
        creates = []
        def create(table, fields, token):
            self.assertEqual(uuid.UUID(token).version, 4)
            self.assertEqual(set(fields), {"claim_json"})
            creates.append(token)
            rows["claim"] = {**fields, "领取序号": "0002"}
            raise DemandEffectUnknownError("reply lost after append")
        with (patch("demand.create_adapter", return_value=adapter),
              patch.object(adapter, "raw_records", side_effect=lambda table, *, filters=(): filtered_records(rows.items(), filters)),
              patch.object(adapter, "_get_token", return_value="fixture"),
              patch.object(adapter, "_http_json", return_value={"data": {"has_more": False, "items": [
                  {"field_name": "领取序号", "type": 1005}]}}),
              patch.object(adapter, "create_fields", side_effect=create),
              patch.object(adapter, "patch_fields", side_effect=lambda table, key, updates: rows[key].update(updates))):
            available = self.local_cli("list-packages")["packages"][0]
            self.assertEqual(available.get("acceptance"), "Reproduce S-01", available)
            self.assertIn("record=pub", available["brief_ref"])
            self.assertIn("lost", self.local_cli("claim-package", "PKG-01", code=1)["message"])
            self.assertFalse((self.root / ".control/harness.sqlite").exists())
            rows["claim"]["领取序号"] = "0003"
            self.assertIn("incomplete", self.local_cli("claim-package", "PKG-01", code=1)["message"])
            rows["earlier"] = {"领取序号": "0002", "需求ID": "D-water", "工作包分组": "water", "状态": "open"}
            self.assertEqual(self.local_cli("claim-package", "PKG-01")["status"], "claimed")
            self.assertEqual(len(creates), 1)
            self.assertIn("claim_ack_json", rows["pub"])
            self.assertNotIn("claim_json", rows["pub"])
            rows["occupied"] = {"领取序号": 4, "需求ID": "D-busy", "工作包分组": "water", "认领人": "prior-author"}
            rows["elsewhere"] = {"领取序号": 5, "需求ID": "D-other", "工作包分组": "other"}
            attached = self.local_cli("expand-package", "PKG-01")
            self.assertEqual([m["demand_id"] for m in attached["members"]], ["D-water"])
            self.assertEqual(self.local_cli("expand-package", "PKG-01"), attached)
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "competitor"}):
                self.assertIn("held by lead", self.local_cli("claim-package", "PKG-01", code=1)["message"])

    def test_settled_claim_survives_deletion_for_package_operations(self):
        rows = {"pub": self.native_offer_fields(), "unrelated": {"领取序号": 2}}
        with self.native_claim_journal(rows, last_number=2, claim_ack_column="claim_ack_json"):
            claimed = self.local_cli("claim-package", "PKG-01")
            ident = claimed["task"]["id"]
            self.assertEqual(json.loads(rows["pub"]["claim_ack_json"]), claimed["receipt"])
            recorded_at = parse_utc(json.loads(rows["record-3"]["claim_json"])["recorded_at"])
            del rows["unrelated"]
            with patch("demand_adapters.package_board.utc_now", return_value=recorded_at):
                active, = self.local_cli("list-packages")["packages"]
                self.assertEqual((active["status"], active["lead"]["id"]), ("held", "lead"))
                self.assertEqual(self.local_cli("sync", "--package", "PKG-01")["status"], "claimed")
                self.assertEqual(self.local_cli("heartbeat-package", "PKG-01")["status"], "recorded")
                with closing(tasks._connect(self.root, True)) as c:
                    self.assertEqual(central_packages.write_block_detail(c, self.root, ident), (None, None))
                with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                    assigned = self.local_cli("assign-package", "PKG-01")
                    self.assertEqual(assigned["assignment"]["assignment_revision"], 1)

                # Older package rows can still have their acknowledgement in claim_json.
                rows["pub"]["claim_json"] = rows["pub"].pop("claim_ack_json")
                delivered = self.local_cli("deliver-package", "PKG-01", "--stage", "--result-ref",
                                           "https://example.invalid/verified", "--evidence", str(self.brief))
                self.assertEqual(delivered["status"], "partially_delivered")
                self.cli("work-pause", "--task", ident, "--note", str(self.brief), command="harness")
                handoff = self.local_cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief))
                self.assertEqual(handoff["status"], "handoff-ready")

    def test_deleted_ordinal_before_claim_requires_visibility_settle_window(self):
        rows = {"pub": self.native_offer_fields(), "unrelated": {"领取序号": 2}}
        with (self.native_claim_journal(rows, last_number=2, claim_settle_seconds=30),
              patch("demand_adapters.package_board.utc_now", return_value=datetime(2000, 1, 1, tzinfo=timezone.utc)) as now):
            del rows["unrelated"]
            self.assertIn("incomplete", self.local_cli("claim-package", "PKG-01", code=1)["message"])
            self.assertNotIn("claim_json", rows["pub"])
            self.assertFalse((self.root / ".control/harness.sqlite").exists())
            original = rows["record-3"]["claim_json"]
            recorded_at = parse_utc(json.loads(original)["recorded_at"])
            now.return_value = recorded_at + timedelta(seconds=29)
            self.assertIn("incomplete", self.local_cli("claim-package", "PKG-01", code=1)["message"])
            now.return_value = recorded_at + timedelta(seconds=30)
            self.assertEqual(self.local_cli("claim-package", "PKG-01")["status"], "claimed")
            self.assertEqual(set(rows), {"pub", "record-3"})
            self.assertEqual(rows["record-3"]["claim_json"], original)

    def test_unrelated_claim_cells_do_not_block_native_single_table(self):
        offer = self.native_offer_fields()
        pretend_claim = {"reservation_key": central_packages.claim_key({"package_id": "PKG-01", "assignment_revision": 1}),
                         "operation": "not-a-claim"}
        rows = {"pub": offer,
                "stray-text": {"领取序号": 2, "claim_json": "not JSON"},
                "stray-list": {"领取序号": 3, "claim_json": '["not an object"]'},
                "demand": {"领取序号": 4, "需求ID": [{"text": "D-A"}], "claim_json": pretend_claim},
                "review": {"领取序号": 5, "review_id": ["R-A"], "claim_json": pretend_claim},
                "blank": {"领取序号": None, "claim_json": "also not JSON"}}
        with self.native_claim_journal(rows, last_number=5):
            self.assertEqual(self.local_cli("list-packages")["packages"][0]["status"], "open")
            self.assertEqual(self.local_cli("claim-package", "PKG-01")["status"], "claimed")
            self.assertEqual(self.local_cli("list-packages")["packages"][0]["status"], "held")

    def test_feishu_claim_settle_seconds_config_validation(self):
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared")
        config = {**self.config, "central_authority": "protected-fields"}
        self.assertEqual(FeishuPackageBoard(config, adapter).claim_settle_seconds, 15)
        for value in (0, 1.5):
            self.assertEqual(FeishuPackageBoard({**config, "claim_settle_seconds": value}, adapter).claim_settle_seconds,
                             value)
        for value in (False, True, -1, -0.5, float("nan"), float("inf"), float("-inf"), "15", None):
            with self.subTest(value=value), self.assertRaisesRegex(DemandConfigError, "claim_settle_seconds"):
                FeishuPackageBoard({**config, "claim_settle_seconds": value}, adapter)

    def test_feishu_journal_keeps_ordinal_and_operation_guards(self):
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared")
        board = FeishuPackageBoard({**self.config, "central_authority": "protected-fields"}, adapter)
        intent = {"reservation_key": "key", "operation": "self-claim", "recorded_at": "2000-01-01T00:00:00Z"}
        offer = {"package_id": "PKG-01", "领取序号": 2}
        claim = {"领取序号": 3, "claim_json": intent}
        invalid = [
            ([("pub", {**offer, "领取序号": None})], "missing or duplicate"),
            ([("pub", offer), ("claim", {**claim, "领取序号": None})], "missing or duplicate"),
            ([("pub", offer), (None, claim)], "missing or duplicate"),
            ([("pub", offer), ("claim", claim), ("other", {"领取序号": 3})], "missing or duplicate"),
            ([("pub", offer), ("claim", {**claim, "领取序号": 1}), ("later", claim)], "incomplete"),
            ([("pub", offer), ("claim", claim), ("bad", {"领取序号": 4,
              "claim_json": {**intent, "operation": "wrong"}})], "Original claim journal entry is unreadable"),
        ]
        with patch.object(adapter, "require_auto_number"):
            for snapshot, message in invalid:
                with self.subTest(snapshot=snapshot), self.assertRaisesRegex(DemandConflictError, message):
                    board.reservation("key", anchor="pub", snapshot=snapshot)

    def test_earlier_visible_claim_requires_its_own_matching_acknowledgement(self):
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared")
        board = FeishuPackageBoard({**self.config, "central_authority": "protected-fields"}, adapter)
        later = {"reservation_key": "key", "operation": "self-claim", "board_id": board.id, "package_id": "PKG-01",
                 "assignment_revision": 1, "lead": {"host": "codex", "kind": "thread", "id": "lead"},
                 "machine": "host"}
        ack = {**later, "operation": "claim"}
        snapshot = [("pub", {"package_id": "PKG-01", "领取序号": 1, "claim_json": ack}),
                    ("later", {"领取序号": 4, "claim_json": later})]
        with patch.object(adapter, "require_auto_number"):
            self.assertEqual(board.reservation("key", anchor="pub", snapshot=snapshot), later)
            earlier = {**later, "recorded_at": "invalid timestamp", "lead": {**later["lead"], "id": "earlier"}}
            snapshot.append(("earlier", {"领取序号": 3, "claim_json": earlier}))
            with self.assertRaisesRegex(DemandConflictError, "incomplete"):
                board.reservation("key", anchor="pub", snapshot=snapshot)
            snapshot.append(("other", {"领取序号": 2}))
            self.assertEqual(board.reservation("key", anchor="pub", snapshot=snapshot), earlier)

    def test_feishu_concurrent_appends_choose_the_first_server_record(self):
        adapter = FeishuBitableAdapter(app_token="base", table_id="shared")
        config = {**self.config, "central_authority": "protected-fields", "layout": "native"}
        clients = [FeishuPackageBoard(config, adapter) for _ in range(2)]
        ready = Barrier(2)
        lock = Lock()
        records = [("pub", {"领取序号": 18, "package_id": "PKG-01"})]
        def append(table, fields, token):
            ready.wait(timeout=5)
            with lock:
                seq = len(records) + 18
                records.append((str(seq), {**fields, "领取序号": seq}))
        def read(table):
            with lock:
                return list(reversed(records))
        def contend(n):
            intent = {"operation": "self-claim", "lead": n, "client_token": str(uuid.uuid4())}
            return clients[n].reservation("wb-claim-fixture", intent, anchor="pub")
        with (patch.object(adapter, "create_fields", side_effect=append),
              patch.object(adapter, "raw_records", side_effect=read),
              patch.object(adapter, "require_auto_number"), ThreadPoolExecutor(2) as pool):
            owners = list(pool.map(contend, range(2)))
        self.assertEqual(len(records), 3)
        self.assertEqual(owners, [json.loads(records[1][1]["claim_json"])] * 2)

    def test_correct_machine_only_and_duplicate_claim_uses_original_task(self):
        raw = json.loads(self.central.read_bytes())
        raw["packages"][0]["central"]["machine"] = "another-machine"
        self.central.write_text(json.dumps(raw))
        denied = self.cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)
        self.assertIn("machine", denied["message"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())
        raw["packages"][0]["central"]["machine"] = socket.gethostname()
        self.central.write_text(json.dumps(raw))
        first = self.claim()
        again = self.claim()
        self.assertEqual(first["task"]["id"], again["task"]["id"])
        self.assertEqual(first["receipt"], again["receipt"])
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM work_tasks").fetchone()[0], 1)
            self.assertEqual(tasks._roles(c, tasks.verified_actor(self.root)), {"task_lead"})
        partial = self.cli("expand-package", "PKG-01", "--demand", "DEMAND-A", "--demand", "not-assigned", code=1)
        self.assertEqual([d["status"] for d in partial["members"]], ["attached", "pending"])
        original = self.cli("expand-package", "PKG-01", "--demand", "DEMAND-A")
        self.assertEqual(partial["members"][0]["receipt"], original["members"][0]["receipt"])
        legacy = self.cli("claim", "DEMAND-A", "--force", code=1)
        self.assertIn("central Packages", legacy["message"])
        context = self.cli("--package", "PKG-01", command="context")
        work = context["current"]["work"]
        self.assertEqual(work["central_package"]["package_id"], "PKG-01")

    def test_claim_reuses_observed_receipt_without_local_worker_event(self):
        assignment = json.loads(self.central.read_bytes())["packages"][0]["central"]
        recorded = {"board_id": assignment["board_id"], "package_id": assignment["package_id"],
                    "assignment_revision": assignment["assignment_revision"], "operation": "claim",
                    "lead": assignment["lead"], "machine": assignment["machine"],
                    "receipt_id": "original-claim", "recorded_at": "2026-11-26T08:10:00+00:00",
                    "client_token": "original-client-token"}
        board = FilePackageBoard(self.config, self.root, self.board)
        board.publish("packages", "PKG-01", "claim", recorded)
        with (patch("central_packages.worker_event", side_effect=AssertionError("new claim receipt")),
              patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write"))):
            first = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
            again = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
        self.assertEqual(first["receipt"], recorded)
        self.assertEqual(again["receipt"], recorded)
        self.assertEqual(first["task"]["id"], again["task"]["id"])

    def test_lost_claim_and_delivery_responses_only_reconcile_board_action(self):
        publish = FilePackageBoard.publish
        attempts = []

        def response_lost(board, table, ident, operation, event):
            attempts.append(operation)
            publish(board, table, ident, operation, event)
            raise DemandEffectUnknownError("offline reply lost after applying")

        with patch.object(FilePackageBoard, "publish", response_lost):
            error = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)
        self.assertIn("receipt", error["message"])
        self.assertFalse((self.root / ".control/harness.sqlite").exists())
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write")):
            initial = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
        evidence = self.root / "delivery.json"
        originals = []
        for kind, object_key in (
            ("draft", "process/11111111-1111-1111-1111-111111111111/01.00.000"),
            ("submitted", "process/22222222-2222-2222-2222-222222222222/01.00.001"),
            ("evidence", None),
        ):
            original = self.root / (kind + ".receipt.json")
            original.write_text(json.dumps({"fixture": kind, "object": object_key}))
            member = {"kind": kind, "receipt_ref": f"https://example.invalid/{kind}-receipt",
                      "receipt": {"path": str(original), "sha256": hashlib.sha256(original.read_bytes()).hexdigest()}}
            if object_key:
                member["object"] = object_key
            if kind == "submitted":
                member["review_id"] = "isolated-review-1"
            originals.append(member)
        evidence.write_text(json.dumps({"members": originals}))
        args = ("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/result-a",
                "--summary", "Mixed package with exact component references", "--evidence", str(evidence))
        with patch.object(FilePackageBoard, "publish", response_lost):
            self.local_cli(*args, code=1)
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate board write")):
            delivered = self.local_cli(*args)
        self.assertEqual(attempts, ["claim", "delivery"])
        self.assertEqual(initial["task"]["id"], delivered["task_id"])
        self.assertEqual(delivered["receipt"]["evidence_sha256"], hashlib.sha256(evidence.read_bytes()).hexdigest())
        self.central_review("bundle-accept", revision=2, plan_revision=1, action="accepted",
                            delivery_receipt_id=delivered["receipt"]["receipt_id"])
        synced = self.cli("sync", "--package", "PKG-01")
        self.assertEqual(synced["status"], "accepted")
        self.assertEqual(synced["package"]["delivery"]["receipt"]["receipt_id"], delivered["receipt"]["receipt_id"])
        original = synced["package"]["current_decisions"][0]
        self.assertEqual(original["source_ref"]["decided_by"], "central-operator")
        self.assertEqual(original["recorded_by"]["id"], "lead")
        accepted = synced["package"]["delivery"]["receipt"]["members"]
        self.assertEqual([member["receipt_sha256"] for member in accepted],
                         [member["receipt"]["sha256"] for member in originals])
        self.assertEqual(accepted[1]["review_id"], "isolated-review-1")
        self.assertEqual(accepted[0]["object"], originals[0]["object"])
        self.assertEqual(self.cli("sync", "--package", "PKG-01")["decisions"][0]["status"], "already-indexed")
        self.central_review("bundle-accept", revision=1, plan_revision=1, action="returned",
                            delivery_receipt_id=delivered["receipt"]["receipt_id"])
        self.assertEqual(self.cli("sync", "--package", "PKG-01")["status"], "accepted")
        with self.assertRaisesRegex(ValueError, "controlled central board"):
            decisions.withdraw(self.root, original["id"], original["source_ref"])
        with self.assertRaisesRegex(ValueError, "controlled board source"):
            decisions.add(self.root, {"id": "fake", "subject": central_packages.CENTRAL_DECISION,
                                       "scope": original["scope"], "statement": "accepted",
                                       "source_ref": original["source_ref"]})

    def test_handoff_fences_old_holder_and_requires_an_observed_stop(self):
        initial = self.claim()
        ident = initial["task"]["id"]
        board = json.loads(self.central.read_bytes())
        assignment = board["packages"][0]["central"]
        self.cli("work-pause", "--task", ident, "--note", str(self.brief), command="harness")
        changed = {**assignment, "assignment_revision": 2, "lead": {**assignment["lead"], "id": "successor"},
                   "previous_handoff_receipt": "unobserved"}
        board["packages"][0]["central"] = changed
        self.central.write_text(json.dumps(board))
        self.assertIn("observed handoff", self.cli("claim-package", "PKG-01", "--brief", str(self.brief),
                                                   actor="successor", code=1)["message"])
        board["packages"][0]["central"] = assignment
        self.central.write_text(json.dumps(board))
        observed = FilePackageBoard.publish

        def fail_after_apply(board, table, ident, operation, event):
            observed(board, table, ident, operation, event)
            raise DemandEffectUnknownError("lost handoff response")

        with patch.object(FilePackageBoard, "publish", fail_after_apply):
            self.local_cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief), code=1)
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(c, self.root, ident), "original_package_handed_off")
        handoff = self.cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief))
        changed["previous_handoff_receipt"] = handoff["receipt"]["receipt_id"]
        board["packages"][0]["central"] = changed
        self.central.write_text(json.dumps(board))
        self.assertIn("different native lead", self.cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)["message"])
        same_task = self.cli("claim-package", "PKG-01", "--brief", str(self.brief), actor="successor")
        self.assertEqual(same_task["task"]["id"], ident)
        self.assertEqual(same_task["task"]["state"], "paused")
        self.assertEqual(same_task["task"]["sponsor_actor"]["id"], "lead")
        self.cli("work-resume", "--task", ident, "--note", str(self.brief), command="harness", code=1)

    def test_stop_blocks_queued_native_start_and_preserves_original_unknown(self):
        from test_agent_runtime import configuration

        task = self.claim()["task"]
        queued_brief = self.root / "queued.md"
        queued_brief.write_text("Original queued write coordination.")
        unknown_brief = self.root / "unknown.md"
        unknown_brief.write_text("Read the original native mutation attempt.")
        requests = [self.cli("work-request", "--task", task["id"], "--brief", str(brief), command="harness")
                    for brief in (queued_brief, unknown_brief)]
        config = self.root / "offline-runtime.json"
        config.write_text(json.dumps(configuration()))
        conf = {"path": str(config), "sha256": hashlib.sha256(config.read_bytes()).hexdigest()}
        actor = tasks.verified_actor(self.root)
        for name, request in zip(("queued-run", "unknown-run"), requests):
            payload = {"id": name, "request_id": request["id"], "plan_revision": 1, "config_ref": conf,
                       "input_refs": [request["input_ref"]], "target_host": "codex", "operation": "start"}
            self.assertTrue(tasks.mutate(self.root, "run-intent", actor, payload)["may_launch"])
        tasks.mutate(self.root, "run-outcome", actor, {"id": "unknown-run", "outcome": "unknown", "summary": "No reply"})
        self.cli("work-pause", "--task", task["id"], "--note", str(self.brief), command="harness")
        with self.assertRaises(tasks.WorkConflict):
            with tasks.dispatch_admission(self.root, task["id"], actor, request_id=requests[0]["id"], run_id="queued-run"):
                self.fail("The original queued writer started after the stop")
        snapshot = self.cli("work-show", "--id", task["id"], "--detail", command="harness")
        self.assertEqual([run["id"] for run in snapshot["runs"]], ["queued-run", "unknown-run"])
        self.assertTrue(all(run["stop_requested"] for run in snapshot["runs"]))
        self.assertIsNone(snapshot["runs"][0]["native_identity"])
        self.assertEqual(snapshot["runs"][1]["outcome"], "unknown")
        blocked = self.cli("prepare-handoff", "PKG-01", "--evidence", str(self.brief), code=1)
        self.assertIn("original in-flight and unknown runs", blocked["message"])

    def test_object_fence_is_scoped_and_central_plan_change_is_exact(self):
        task = self.claim()["task"]
        ident = task["id"]
        board = json.loads(self.central.read_bytes())
        board["demands"][0]["central"]["write_state"] = "reconciling"
        self.central.write_text(json.dumps(board))
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(
                c, self.root, ident, ["process/11111111-1111-1111-1111-111111111111/01.00.000"]),
                "central_original_effect_unknown")
            self.assertIsNone(central_packages.write_block(
                c, self.root, ident, ["process/22222222-2222-2222-2222-222222222222/01.00.000"]))
        request = self.cli("review-request", "PKG-01", "--review-id", "scope-change",
                           "--question", "Confirm the requested central scope change.",
                           "--basis-ref", "https://example.invalid/evidence")["receipt"]
        revised = self.root / "revised.md"
        revised.write_text("New authorized scope: assess an extra dependency.")
        digest = hashlib.sha256(revised.read_bytes()).hexdigest()
        self.central_review("scope-change", revision=1, plan_revision=1, action="approved",
                            request_receipt_id=request["receipt_id"],
                            approved_change={"plan_sha256": digest, "required_scope": ["dependency"]})
        linked = self.cli("sync", "--package", "PKG-01")["decisions"][0]["decision_id"]
        args = ("work-revise", "--task", ident, "--note", str(revised), "--reason-file", str(self.brief),
                "--base-sha256", task["plan_ref"]["sha256"], "--central-review", linked)
        revised.write_text("Unrelated changed scope.")
        self.cli(*args, command="harness", code=1)
        revised.write_text("New authorized scope: assess an extra dependency.")
        changed = self.cli(*args, command="harness")
        self.assertEqual(changed["plan_revision"], 2)
        self.assertEqual(changed["required_scope"], ["dependency"])
        self.assertEqual(self.cli(*args, command="harness"), changed)

    def test_feishu_three_tables_send_only_worker_columns(self):
        transport = FeishuBitableAdapter(app_id="test", app_secret="test", app_token="base-fixture", table_id="demands")
        config = {"board_id": "offline-board", "central_authority": "protected-fields",
                  "tables": {key: key for key in ("packages", "demands", "reviews")}}
        board = FeishuPackageBoard(config, transport)
        data = {"packages": [("rec-package", {"package_id": "PKG-01", "assignment_json": '{"decided_by":"central"}'})],
                "demands": [("rec-demand", {"需求ID": "D-01", "coordination_json": '{"writer_package_id":"PKG-01"}'})],
                "reviews": []}
        requests = []

        def api(method, path, *, body=None, token=None, write=False):
            table = path.split("/tables/")[1].split("/")[0].split("?")[0]
            if not write:
                conditions = (body or {}).get("filter", {}).get("conditions", [])
                filters = tuple((item["field_name"], "==", item["value"][0]) for item in conditions)
                return {"data": {"items": [{"record_id": key, "fields": dict(fields)}
                                          for key, fields in filtered_records(data[table], filters)]}}
            requests.append((method, path, body))
            if method == "POST":
                self.assertEqual(uuid.UUID(path.split("?client_token=")[1]).version, 4)
                data[table].append(("rec-review", body["fields"]))
            if method == "PUT":
                data[table][0][1].update(body["fields"])
            return {"data": {}}

        with patch.object(transport, "_http_json", side_effect=api), patch.object(transport, "_get_token", return_value="offline"):
            for table, ident, operation in (("packages", "PKG-01", "claim"), ("demands", "D-01", "member"),
                                             ("reviews", "R-01", "request"), ("packages", "PKG-01", "delivery")):
                event = {"receipt_id": "offline-" + operation, "client_token": str(uuid.uuid4())}
                central_packages.publish_worker(board, table, ident, operation, event)
                central_packages.publish_worker(board, table, ident, operation, event)
        self.assertEqual(len(requests), 4)
        self.assertEqual([set(body["fields"]) for _, _, body in requests],
                         [{"claim_json"}, {"member_json"}, {"review_id", "request_json"}, {"delivery_json"}])
        self.assertEqual(data["packages"][0][1]["assignment_json"], '{"decided_by":"central"}')

    def test_pending_flow_is_a_member_reference_before_it_has_a_platform_uuid(self):
        self.open_offer()
        cid = "cf_kaolin_clay_cn"
        refs = {"PLAIN": "TO_CREATE_IN_DW", "KEYED": f"TO_CREATE_IN_DW:{cid}",
                "WRONG": "TO_CREATE_IN_DW:another_flow", "INVALID": "not-a-uuid"}
        with self.board._locked_board(write=True) as data:
            data["demands"] = [{"demand_id": ident, "work_bundle": "water", "target_ref": ref,
                                "canonical_flow_id": cid} for ident, ref in refs.items()]
        self.local_cli("claim-package", "PKG-01")
        for ident, ref in refs.items():
            args = ("expand-package", "PKG-01", "--demand", ident)
            if ident in ("WRONG", "INVALID"):
                self.assertEqual(self.local_cli(*args, code=1)["members"][0]["status"], "pending")
                continue
            member = self.local_cli(*args)["members"][0]
            self.assertEqual(member["receipt"]["target_ref"], ref)
            self.assertEqual(member["receipt"]["canonical_flow_id"], cid)
            self.assertNotIn("target_uuid", member["receipt"])
            self.assertEqual(self.local_cli(*args)["members"][0], member)

    def test_exclusive_group_attaches_open_cards_and_registers_a_child(self):
        source = json.loads(self.central.read_bytes())
        assignment = source["packages"][0]["central"]
        assignment.update(work_bundle="group-a", allow_bundle_expansion=True, required_scope=["original-scope"])
        self.central.write_text(json.dumps(source))
        uuid_key = "22222222-2222-2222-2222-222222222222"
        with self.board._locked_board(write=True) as data:
            data["demands"] = [
                {"demand_id": "OPEN", "work_bundle": "group-a", "target_ref": uuid_key + "@01.00.000"},
                {"demand_id": "EXPIRED", "work_bundle": "group-a", "status": "claimed",
                 "assignee": "original-holder", "lease_until": "2000-01-01T00:00:00Z"},
                {"demand_id": "OTHER", "work_bundle": "group-b"},
            ]
        task = self.claim()["task"]
        self.assertIn("reserved group", self.cli("claim", "OPEN", "--force", code=1)["message"])
        object_key = "flow/" + uuid_key + "/01.00.000"
        publish = FilePackageBoard.publish

        def lose_reply(board, table, identity, operation, event):
            publish(board, table, identity, operation, event)
            raise DemandEffectUnknownError("Member saved before timeout")

        with patch.object(FilePackageBoard, "publish", lose_reply):
            self.local_cli("expand-package", "PKG-01", "--demand", "OPEN", code=1)
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(c, self.root, task["id"], [object_key]),
                             "central_object_writer_unassigned")
        members = self.cli("expand-package", "PKG-01", "--demand", "OPEN", "--demand", "EXPIRED",
                           "--demand", "OTHER", code=1)["members"]
        self.assertEqual([m["status"] for m in members], ["attached", "pending", "pending"])
        self.assertEqual(members[0]["receipt"]["origin"], "bundle_attachment")
        self.assertEqual(self.cli("expand-package", "PKG-01", "--demand", "OPEN")["members"], members[:1])
        self.cli("release", "EXPIRED", "--assignee", "original-holder")
        self.assertEqual(self.cli("expand-package", "PKG-01", "--demand", "EXPIRED")["status"], "attached")
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block(c, self.root, task["id"], [object_key]),
                             "central_object_writer_unassigned")
            source["demands"].append({"需求ID": "OPEN", "record_id": "open-row", "central": {
                "target_uuid": uuid_key, "package_id": "PKG-01", "writer_package_id": "PKG-01",
                "assignment_revision": 1, "decided_by": "central-operator",
            }})
            self.central.write_text(json.dumps(source))
            self.assertIsNone(central_packages.write_block(c, self.root, task["id"], [object_key]))

        child_args = ("expand-package", "PKG-01", "--new", "intermediate", "--title", "Intermediate flow",
                      "--target-type", "flow", "--scope-summary", "Original scope needs this intermediate")
        child = self.cli(*child_args)["members"][0]
        self.assertEqual(child["receipt"]["origin"], "lead_expanded")
        self.assertEqual(self.board.get_demand(child["demand_id"])["target_type"], "flow")
        self.assertEqual(self.cli(*child_args)["members"], [child])
        self.assertEqual(self.cli("work-show", "--id", task["id"], "--detail", command="harness")["task"]["required_scope"],
                         ["original-scope"])
        source["packages"].append({"package_id": "PKG-02", "record_id": "other-row",
                                   "central": {**assignment, "package_id": "PKG-02"}})
        self.central.write_text(json.dumps(source))
        denied = self.cli(*child_args, code=1)["members"][0]
        self.assertIn("only expansion grant", denied["reason"])

    def test_stage_receipt_preserves_pending_scope_and_can_be_accepted_separately(self):
        source = json.loads(self.central.read_bytes())
        source["packages"][0]["central"]["required_scope"] = ["blocked-item"]
        self.central.write_text(json.dumps(source))
        ident = self.claim()["task"]["id"]
        args = ("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/stage",
                "--evidence", str(self.brief))
        self.assertIn("--stage", self.cli(*args, code=1)["message"])
        stage_args = (*args, "--stage", "--pending-dependency", "Wait for the original source")
        publish = FilePackageBoard.publish

        def lose_reply(board, table, identity, operation, event):
            publish(board, table, identity, operation, event)
            raise DemandEffectUnknownError("Stage saved on board before timeout")

        with patch.object(FilePackageBoard, "publish", lose_reply):
            self.local_cli(*stage_args, code=1)
        error = self.cli(*args, "--stage", "--summary", "Another submission", code=1)
        self.assertIn("original stage delivery", error["message"])
        with patch.object(FilePackageBoard, "publish", side_effect=AssertionError("duplicate stage write")):
            first = self.local_cli(*stage_args)
        receipt = first["receipt"]
        self.assertEqual(receipt["remaining_scope"], ["blocked-item"])
        self.assertEqual(receipt["pending_dependencies"], ["Wait for the original source"])
        self.central_review("stage-accept", revision=1, plan_revision=1, action="accepted",
                            delivery_receipt_id=receipt["receipt_id"])
        view = self.cli("sync", "--package", "PKG-01")["package"]
        self.assertEqual((view["status"], view["stage_review"], view["delivery"]),
                         ("partially_delivered", "accepted", None))
        next_stage = self.cli(*args, "--stage", "--summary", "Second staged result")
        again = self.cli(*stage_args)
        self.assertEqual(again, first)
        view = self.cli("sync", "--package", "PKG-01")["package"]
        self.assertEqual(view["stage_delivery"]["receipt"], next_stage["receipt"])
        self.assertIsNone(view["stage_review"])
        self.assertEqual(next_stage["task_id"], ident)
        self.assertIn("--stage", self.cli(*args, code=1)["message"])

    def test_stable_host_id_and_authorized_same_machine_thread_continuation(self):
        runtime_path = self.root / ".control/runtime.local.json"
        runtime = json.loads(runtime_path.read_bytes())
        source = json.loads(self.central.read_bytes())
        source["packages"][0]["central"]["machine"] = "stable-machine"
        self.central.write_text(json.dumps(source))
        env_file = self.root / ".env"
        env_file.write_text("WORKBENCH_HOST_ID=stable-machine\n")
        env_file.chmod(0o600)
        with patch("demand_adapters.package_board.socket.gethostname", return_value="changed-host"):
            self.assertEqual(self.local_cli("package-identity")["machine"], "stable-machine")
            initial = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
        runtime_path.write_text(json.dumps({**runtime, "workbench_host_id": "other-machine"}))
        self.assertIn("different Workbench machine", self.local_cli("heartbeat-package", "PKG-01", code=1)["message"])
        runtime_path.write_text(json.dumps({**runtime, "workbench_host_id": "stable-machine"}))
        ident = initial["task"]["id"]
        self.cli("work-pause", "--task", ident, "--note", str(self.brief), command="harness")
        self.cli("claim-package", "PKG-01", "--brief", str(self.brief), actor="successor", code=1)
        command = ("handoff-local-package", "PKG-01", "--successor-thread", "successor", "--evidence", str(self.brief))
        offer = self.cli(*command)
        self.assertEqual(self.cli(*command), offer)
        self.cli("claim-package", "PKG-01", "--brief", str(self.brief), actor="bystander", code=1)
        successor = self.cli("claim-package", "PKG-01", "--brief", str(self.brief), actor="successor")
        self.assertEqual(successor["receipt"], initial["receipt"])
        self.assertEqual(successor["task"]["id"], ident)
        self.assertEqual(successor["task"]["owner_actor"]["id"], "successor")
        self.assertEqual(successor["task"]["sponsor_actor"]["id"], "lead")
        self.assertEqual(successor["task"]["state"], "paused")
        self.cli("work-resume", "--task", ident, "--note", str(self.brief), command="harness", code=1)
        self.cli("work-resume", "--task", ident, "--note", str(self.brief), command="harness", actor="successor")
        self.cli("heartbeat-package", "PKG-01", code=1)
        heartbeat = self.cli("heartbeat-package", "PKG-01", actor="successor")
        self.assertEqual(heartbeat["receipt"]["lead"]["id"], "successor")
        self.assertEqual(heartbeat["receipt"]["assignment_revision"], 1)
        self.cli("work-request", "--task", ident, "--brief", str(self.brief), command="harness", code=1)

    def test_native_feishu_lark_cli_seals_assignments_and_recovers_created_records(self):
        native = {**self.config, "central_authority": "protected-fields", "layout": "native",
                  "tables": {key: key for key in ("packages", "demands", "reviews")},
                  "central_actors": {"central-operator": {"host": "codex", "kind": "thread", "id": "operator"}},
                  "lead_bindings": {"lead-person": {"actor": {"host": "codex", "kind": "thread", "id": "lead"},
                                                    "machine": "stable-machine"}}}
        runtime = self.root / ".control/runtime.local.json"
        runtime.write_text(json.dumps({"workbench_host_id": "stable-machine", "central_board": native}))
        transport = FeishuBitableAdapter(app_token="base-fixture", table_id="demands", transport="lark-cli")
        data = {
            "packages": {"pack-row": {"package_id": "PKG-01", "分配状态": ["assigned"], "标题": "Original package",
                                     "主审": [{"id": "lead-person"}], "指派人": [{"id": "central-operator"}],
                                     "原委派链接": "[Brief](https://example.invalid/brief)",
                                     "用途": [{"text": "Original work"}], "范围项": "S-01",
                                     "工作包分组": ["group-a"], "允许组内接入": True}},
            "demands": {"open-row": {"需求ID": "OPEN", "工作包分组": ["group-a"], "状态": ["open"]}},
            "reviews": {},
        }
        creates, updates = [], []

        def lark(cmd, **kwargs):
            def option(name):
                return cmd[cmd.index(name) + 1]

            if cmd[1:3] == ["base", "+record-list"]:
                records = data[option("--table-id")]
                fields = list(dict.fromkeys(key for row in records.values() for key in row))
                result = {"record_id_list": list(records), "fields": fields,
                          "data": [[row.get(field) for field in fields] for row in records.values()]}
            elif cmd[1:3] == ["base", "+record-upsert"]:
                table, record = option("--table-id"), option("--record-id")
                fields = json.loads(option("--json"))
                updates.append((table, record, fields))
                data[table][record].update(fields)
                result = {}
            else:
                self.assertEqual(cmd[1:3], ["api", "POST"])
                table = cmd[3].split("/tables/")[1].split("/")[0]
                token = json.loads(option("--params"))["client_token"]
                self.assertEqual(uuid.UUID(token).version, 4)
                fields = json.loads(option("--data"))["fields"]
                creates.append((table, fields, token))
                data[table][f"record-{len(creates)}"] = fields
                if len(creates) == 1:
                    raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
                result = {}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "data": result}), "")

        with (patch("demand.create_adapter", return_value=transport),
              patch.object(transport, "_resolve_transport", return_value="lark-cli"),
              patch("demand_adapters.feishu_bitable.subprocess.run", side_effect=lark)):
            self.assertIn("Seal", self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)["message"])
            self.local_cli("assign-package", "PKG-01", "--brief", str(self.brief), code=1)
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                sealed = self.local_cli("assign-package", "PKG-01", "--brief", str(self.brief))
                self.assertEqual(self.local_cli("assign-package", "PKG-01", "--brief", str(self.brief)), sealed)
            self.assertEqual(sealed["assignment"]["brief_sha256"], hashlib.sha256(self.brief.read_bytes()).hexdigest())
            self.assertEqual(set(updates[0][2]), {"assignment_json", "分配版次"})
            self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief))
            self.assertEqual(updates[-1][2]["工作状态"], ["claimed"])
            data["packages"]["pack-row"]["用途"] = "Unsealed edit"
            self.assertIn("Seal", self.local_cli("heartbeat-package", "PKG-01", code=1)["message"])
            data["packages"]["pack-row"]["用途"] = [{"text": "Original work"}]
            request_args = ("review-request", "PKG-01", "--review-id", "R-scope",
                            "--question", "Approve proposed scope", "--basis-ref", "https://example.invalid/proposal")
            error = self.local_cli(*request_args, code=1)
            self.assertIn("receipt", error["message"])
            request = self.local_cli(*request_args)["receipt"]
            self.assertEqual(len(creates), 1)
            self.assertEqual(creates[0][2], request["client_token"])
            self.assertEqual(creates[0][1]["依据链接"]["link"], request["basis"])
            self.assertNotIn("decision_json", creates[0][1])
            self.local_cli("expand-package", "PKG-01", "--demand", "OPEN")
            self.assertEqual(set(updates[-1][2]), {"member_json", "承接包号", "成员来源"})
            self.assertEqual(updates[-1][2]["成员来源"], ["bundle_attachment"])
            self.local_cli("expand-package", "PKG-01", "--new", "child", "--title", "New child",
                           "--target-type", "process", "--scope-summary", "Supports S-01")
            self.assertEqual(creates[-1][1]["对象类型"], "process")
            self.assertNotIn("coordination_json", creates[-1][1])

            proposed = self.root / "revised.md"
            proposed.write_text("Centrally approved new plan.")
            review_args = ("review-decide", "PKG-01", "--review-id", "R-scope", "--action", "approved",
                           "--comment", "Adopt the proposed plan", "--plan", str(proposed), "--scope", "S-02")
            self.local_cli(*review_args, code=1)
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                decision = self.local_cli(*review_args)
                self.assertEqual(decision, self.local_cli(*review_args))
            self.assertEqual(decision["decision"]["request_receipt_id"], request["receipt_id"])
            self.assertEqual(decision["decision"]["approved_change"]["plan_sha256"],
                             hashlib.sha256(proposed.read_bytes()).hexdigest())
            self.assertEqual(updates[-1][2]["批复结论"], ["approved"])
            snapshot_url = "https://example.invalid/cross-host-plan"
            cross_host = self.local_cli(
                "review-request", "PKG-01", "--review-id", "R-cross-host", "--question", "Adopt it across hosts?",
                "--basis-ref", snapshot_url, "--proposed-plan", str(proposed), "--proposed-plan-ref", snapshot_url,
            )["receipt"]
            downloaded = self.root / "downloaded.md"
            downloaded.write_text("A different plan")
            decide_cross_host = ("review-decide", "PKG-01", "--review-id", "R-cross-host", "--action", "approved",
                                 "--comment", "Verified on the central machine", "--scope", "S-01",
                                 "--verified-plan", str(downloaded),
                                 "--plan-sha256", cross_host["proposed_plan"]["sha256"])
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                self.local_cli(*decide_cross_host, "--plan-ref", snapshot_url, code=1)
                downloaded.write_bytes(proposed.read_bytes())
                self.local_cli(*decide_cross_host, "--plan-ref", "https://example.invalid/other", code=1)
                approved = self.local_cli(*decide_cross_host, "--plan-ref", snapshot_url)
                self.assertEqual(approved["decision"]["request_receipt_id"], cross_host["receipt_id"])
                notice_args = ("publish-guidance", "PKG-01", "--guidance-id", "G-criterion",
                               "--ref", snapshot_url, "--note", "A supplement with its own original")
                notice = self.local_cli(*notice_args)
                self.assertEqual(creates[-1][1]["请求事项"], notice["guidance"]["note"])
                self.assertEqual(creates[-1][1]["依据链接"], {"text": snapshot_url, "link": snapshot_url})
                self.assertEqual(self.local_cli(*notice_args), notice)
                notice_row = next(row for row in data["reviews"].values() if row["review_id"] == "G-criterion")
                del notice_row["请求事项"]
                del notice_row["依据链接"]
                self.assertEqual(self.local_cli(*notice_args), notice)
                self.assertEqual(notice_row["请求事项"], notice["guidance"]["note"])
                self.assertEqual(notice_row["依据链接"], snapshot_url)
                self.assertNotIn("批复结论", notice_row)
                notice_row["请求事项"] = "A different visible note"
                self.local_cli(*notice_args, code=1)
                notice_row["请求事项"] = notice["guidance"]["note"]
            synced = self.local_cli("sync", "--package", "PKG-01")
            self.assertEqual(synced["decisions"][0]["status"], "current")
            self.assertEqual(synced["package"]["central_guidance"][0]["review_id"], "G-criterion")
            stage = self.local_cli("deliver-package", "PKG-01", "--stage", "--evidence", str(self.brief),
                                   "--result-ref", "https://example.invalid/stage")
            stage_row = next(row for row in data["reviews"].values() if row["review_id"] == stage["review_id"])
            stage_row.update(批复结论=["accepted"], 批复人=[{"id": "central-operator"}], 批复意见="核看本阶段说明")
            view = self.local_cli("sync", "--package", "PKG-01")["package"]
            self.assertEqual((view["status"], view["stage_review"]), ("partially_delivered", "accepted"))
            self.assertEqual(stage_row["未决范围"], "S-01")
            board, _ = open_package_board(self.root, transport)
            self.assertEqual(board.observed("reviews", stage["review_id"], "request")["delivery_receipt_id"],
                             stage["receipt"]["receipt_id"])

    def test_plan_doc_and_central_guidance_are_synced_without_changing_the_assignment(self):
        self.claim()
        board = FilePackageBoard(self.config, self.root, self.board)
        before = board.rows("packages")[0]
        original = central_packages.offer_fingerprint(before, before["central"])
        data = json.loads(self.central.read_bytes())
        data["packages"][0]["fields"] = {"补充说明链接": {"link": "https://example.invalid/supplement"}}
        note = {"board_id": self.config["board_id"], "package_id": "PKG-01", "review_id": "N-01",
                "assignment_revision": 1, "decided_by": "central-operator",
                "url": "https://example.invalid/note", "note": "Constraint before the next stage"}
        data["reviews"] = [
            {"review_id": "N-01", "record_id": "trusted", "fields": {"decision_json": {"central_guidance": note}}},
            {"review_id": "N-bogus", "record_id": "untrusted",
             "fields": {"decision_json": {"central_guidance": {**note, "review_id": "N-bogus", "decided_by": "worker"}}}},
        ]
        self.central.write_text(json.dumps(data))
        args = ("update-plan-doc", "PKG-01", "--url", "https://example.invalid/live",
                "--snapshot-ref", "https://example.invalid/snapshot", "--revision", "1",
                "--local-mirror", str(self.brief), "--summary", "First stage")
        first = self.cli(*args)
        self.assertEqual(first, self.cli(*args))
        second = self.cli(*args[:-1], "Reused revision", code=1)
        self.assertIn("revision", second["message"])
        snapshot = self.cli("sync", "--package", "PKG-01")
        self.assertEqual(snapshot["decisions"], [])
        package = snapshot["package"]
        self.assertEqual(package["latest_plan_doc"], first["receipt"])
        self.assertEqual(package["supplement_ref"], "https://example.invalid/supplement")
        self.assertEqual(package["central_guidance"], [{**note, "record_id": "trusted"}])
        listed = self.cli("list-packages")["packages"][0]
        self.assertEqual(listed["plan_doc_ref"], package["plan_doc_ref"])
        self.assertEqual(listed["plan_doc_sha256"], package["plan_doc_sha256"])
        after = board.rows("packages")[0]
        self.assertEqual(central_packages.offer_fingerprint(after, after["central"]), original)
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(central_packages.write_block_detail(c, self.root, snapshot["task_id"]), (None, None))
        context = self.cli("--package", "PKG-01", command="context")
        self.assertIn('"latest_plan_doc"', json.dumps(context))
        self.assertIn('"central_guidance"', json.dumps(context))

    def test_central_disposition_only_applies_with_its_plan_and_survives_further_revisions(self):
        from harness_scope import projection

        fixture = json.loads(self.central.read_bytes())
        fixture["packages"][0]["central"]["required_scope"] = ["S-01"]
        self.central.write_text(json.dumps(fixture))
        task = self.claim()["task"]
        ident = task["id"]
        indexed = self.root / "scope.json"
        source = central_packages.reference(self.root, self.brief)
        indexed.write_text(json.dumps({"items": [{"scope_id": "S-01", "kind": "deliverable", "label": "S-01",
                                                 "source_refs": [source], "target_endpoint": "evidence"}],
                                       "source_ref": source, "verified_scope_ids": ["S-01"]}))
        self.cli("work-scope", "--task", ident, "--apply", str(indexed), command="harness")
        change = self.root / "change.md"
        change.write_text("Remove the duplicate commitment exactly as agreed.\n")
        uri = "https://example.invalid/fixed-original"
        request = self.cli("review-request", "PKG-01", "--review-id", "R-remove",
                           "--question", "Remove the duplicate?", "--basis-ref", uri,
                           "--proposed-plan", str(change), "--proposed-plan-ref", uri)["receipt"]
        digest = request["proposed_plan"]["sha256"]
        approved = {"plan_ref": uri, "plan_sha256": digest, "required_scope": [],
                    "scope_dispositions": [{"scope_id": "S-01", "action": "cancel", "reason": "Exact duplicate"}]}
        self.central_review("R-remove", revision=1, plan_revision=1, action="approved",
                            request_receipt_id=request["receipt_id"], approved_change=approved)
        decision = self.cli("sync", "--package", "PKG-01")["decisions"][0]
        self.assertEqual(decision["status"], "current")
        with closing(tasks._connect(self.root, True)) as c:
            self.assertEqual(projection(c, self.root, ident)["remaining_scope"], ["S-01"])
        revised = self.cli("work-revise", "--task", ident, "--note", str(change), "--reason-file", str(self.brief),
                           "--base-sha256", task["plan_ref"]["sha256"], "--central-review", decision["decision_id"],
                           command="harness")
        change.write_text("Same approved scope. Update the delivery sequence.\n")
        self.cli("work-revise", "--task", ident, "--note", str(change), "--reason-file", str(self.brief),
                 "--base-sha256", revised["plan_ref"]["sha256"], command="harness")
        self.cli("sync", "--package", "PKG-01")
        with closing(tasks._connect(self.root, True)) as c:
            scoped = projection(c, self.root, ident)
        self.assertEqual(scoped["remaining_scope"], [])
        self.assertEqual(scoped["scope_items"][0]["state"], "dispositioned")
        self.assertEqual(scoped["scope_items"][0]["disposition"]["decision_id"], decision["decision_id"])
        delivered = self.cli("deliver-package", "PKG-01", "--result-ref", uri, "--evidence", str(self.brief))
        self.assertEqual(delivered["status"], "delivered")

    def test_cross_group_publication_opens_last_and_recovers_the_original_attempt(self):
        from demand_adapters.package_fields import encode_columns

        runtime = self.root / ".control/runtime.local.json"
        native = {**self.config, "central_authority": "protected-fields", "layout": "native",
                  "tables": {key: key for key in ("packages", "demands", "reviews")},
                  "central_actors": {"central-operator": {"host": "codex", "kind": "thread", "id": "operator"}}}
        runtime.write_text(json.dumps({"central_board": native}))
        transport = FeishuBitableAdapter(app_token="base-fixture", table_id="demands", transport="lark-cli")
        tables = {"packages": {}, "reviews": {}, "demands": {
            "a": {"需求ID": "D-A", "状态": ["open"], "工作包分组": ["group-a"]},
            "b": {"需求ID": "D-B", "状态": ["open"], "工作包分组": ["group-b"]},
            "free": {"需求ID": "D-FREE", "状态": ["open"], "工作包分组": ["group-a"]},
        }}
        tokens = []
        updates = []

        def create(table, columns, token):
            tokens.append(token)
            ordinal = len(tables[table]) + 1
            record = "original-offer" if not tables[table] else f"record-{ordinal}"
            tables[table][record] = {**columns, "领取序号": ordinal}

        def write(table, row, columns):
            tables[table][row].update(columns)
            updates.append((table, row))
            if len(updates) == 1:
                raise DemandEffectUnknownError("Response lost after binding the first member")

        demands = self.root / "members.json"
        demands.write_text('["D-A","D-B"]')
        args = ("publish-package", "PKG-X", "--purpose", "Support a common consumer", "--brief-ref",
                "https://example.feishu.cn/docx/Example", "--brief", str(self.brief), "--acceptance", "Recalculate",
                "--demands-file", str(demands))
        with (patch("demand.create_adapter", return_value=transport),
              patch("demand_adapters.create_adapter", return_value=transport),
              patch.object(transport, "_resolve_transport", return_value="lark-cli"),
              patch.object(transport, "raw_records", side_effect=lambda table, *, filters=(): filtered_records(tables[table].items(), filters)) as raw_records,
              patch.object(transport, "list_demands", return_value=[{"demand_id": d} for d in ("D-A","D-B","D-FREE")]),
              patch.object(transport, "create_fields", side_effect=create),
              patch.object(transport, "_run_lark_cli", return_value={"ok": True}),
              patch.object(transport, "require_readable_fields") as writer_fields,
              patch.object(transport, "require_auto_number"),
              patch("central_publication.encode_columns", wraps=encode_columns) as encoder,
              patch.object(transport, "patch_fields", side_effect=write)):
            preview = self.local_cli(*args, "--dry-run")
            self.assertEqual(preview["dependencies"]["undeclared"], ["graph:D-A", "graph:D-B"])
            self.assertEqual(updates, [])
            acknowledged = ("--ack-pending-dep", "graph:D-A", "--ack-pending-dep", "graph:D-B")
            self.local_cli(*args, "--apply", *acknowledged, code=1)
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                tables["demands"]["b"]["认领人"] = "Someone else"
                self.local_cli(*args, "--apply", *acknowledged, code=1)
                self.assertFalse(tokens)
                del tables["demands"]["b"]["认领人"]
                failed = self.local_cli(*args, "--apply", *acknowledged, code=1)
                self.assertIn("Reconcile original publication", failed["message"])
                self.assertEqual(self.local_cli("list-packages")["packages"], [])
                raw_records.reset_mock()
                opened = self.local_cli(*args, "--apply", *acknowledged)
                demand_queries = [call.kwargs.get("filters", ()) for call in raw_records.call_args_list
                                  if call.args == ("demands",)]
                self.assertEqual(demand_queries.count(()), 1)
                self.assertIn((("需求ID", "==", "D-B"),), demand_queries)
                self.assertEqual(opened, self.local_cli(*args, "--apply", *acknowledged))
            self.assertEqual(opened["status"], "open")
            self.assertEqual(len(tokens), 1)
            self.assertEqual(updates, [("demands", "a"), ("demands", "b"), ("packages", "original-offer")])
            self.assertEqual([call.kwargs["lark_shortcut"] for call in encoder.call_args_list
                              if "中央调度包号" in call.args[0]], [True, True])
            result = self.local_cli("list-packages")["packages"][0]
            self.assertEqual(result["required_scope"], ["D-A", "D-B"])
            guard_legacy_demand(self.root, transport, "D-FREE", "claim")
            with self.assertRaises(DemandConflictError):
                guard_legacy_demand(self.root, transport, "D-A", "claim")
            tables["demands"]["a"]["认领人"] = "Late single-card claim"
            result = self.local_cli("list-packages")["packages"][0]
            self.assertEqual(result["status"], "unavailable")
            self.assertIn("The original demand changed during publication", result["reason"])
            self.local_cli("claim-package", "PKG-X", "--brief", str(self.brief), code=1)
            del tables["demands"]["a"]["认领人"]

            claimed = self.local_cli("claim-package", "PKG-X", "--brief", str(self.brief))
            tables["demands"]["a"].update({"状态": ["draft_for_review"],
                                         "目标UUID@版本": "11111111-1111-1111-1111-111111111111@01.00.001"})
            self.assertEqual(self.local_cli("sync", "--package", "PKG-X")["status"], "claimed")
            stage = self.local_cli("deliver-package", "PKG-X", "--stage", "--evidence", str(self.brief),
                                   "--result-ref", "https://example.invalid/draft-readback")
            self.assertEqual(stage["status"], "partially_delivered")
            self.assertEqual(stage["receipt"]["remaining_scope"], ["D-A", "D-B"])
            tables["demands"]["a"]["状态"] = ["submitted"]
            target = "11111111-1111-1111-1111-111111111111"
            objects = [f"process/{target}/01.01.000"]
            raw_records.reset_mock()
            with closing(tasks._connect(self.root, True)) as c:
                task_id = claimed["task"]["id"]
                self.assertEqual(central_packages.write_block_detail(c, self.root, task_id, objects), (None, None))
                self.assertTrue(raw_records.call_args_list)
                self.assertIn(unittest.mock.call("demands"), raw_records.call_args_list)
                writer_fields.assert_called_with("demands", {"需求ID", "coordination_json", "member_json",
                    "目标UUID@版本", "共享对象UUID", "写者包号", "写入状态", "调度人"})
                writer_fields.side_effect = DemandConfigError("Missing shared writer scope")
                self.assertEqual(central_packages.write_block_detail(c, self.root, task_id, objects)[0],
                                 "central_assignment_unverified")
                writer_fields.side_effect = None
                tables["demands"]["writer"] = {"需求ID": "OUTSIDE", "共享对象UUID": target,
                                               "写者包号": "PKG-OTHER", "调度人": [{"id": "central-operator"}]}
                self.assertEqual(central_packages.write_block_detail(c, self.root, task_id, objects)[0],
                                 "central_object_writer_conflict")
                writer_row = tables["demands"]["writer"]
                del writer_row["需求ID"]
                code, detail = central_packages.write_block_detail(c, self.root, task_id, objects)
                self.assertEqual(code, "central_assignment_unverified")
                self.assertIn("需求ID", detail)
                writer_row["需求ID"] = "OUTSIDE"
                read_board = raw_records.side_effect

                def read_with_incomplete_demands(table, *, filters=()):
                    if table == "demands":
                        return FeishuBitableAdapter.raw_records(transport, table, filters=filters)
                    return read_board(table, filters=filters)

                with (patch.object(transport, "raw_records", side_effect=read_with_incomplete_demands),
                      patch.object(transport, "_run_lark_cli", return_value={"ok": True, "data": {}})):
                    code, detail = central_packages.write_block_detail(c, self.root, task_id, objects)
                self.assertEqual(code, "central_assignment_unverified")
                self.assertIn("invalid record page", detail)
                tables["demands"]["writer"]["写入状态"] = ["reconciling"]
                self.assertEqual(central_packages.write_block_detail(c, self.root, task_id, objects)[0],
                                 "central_original_effect_unknown")
                tables["demands"]["writer"] = {"需求ID": "OUTSIDE", "member_json": json.dumps({
                    "target_uuid": target, "origin": "bundle_attachment", "board_id": native["board_id"], "package_id": "PKG-X",
                })}
                self.assertEqual(central_packages.write_block_detail(c, self.root, task_id, objects)[0],
                                 "central_object_writer_unassigned")
                mixed = "abcdef01-aBcD-abcd-abcd-abcdef012345"
                tables["demands"]["writer"] = {"需求ID": "OUTSIDE", "coordination_json": json.dumps({
                    "target_uuid": mixed, "decided_by": "central-operator", "writer_package_id": "PKG-OTHER",
                })}
                tables["demands"]["unrelated"] = {"需求ID": "UNRELATED", "coordination_json": "malformed -aBcD- metadata"}
                mixed_result = central_packages.write_block_detail(c, self.root, task_id, [f"flow/{mixed.lower()}/01.01.000"])
                self.assertEqual(mixed_result[0], "central_object_writer_conflict")
                del tables["demands"]["writer"]
                del tables["demands"]["unrelated"]

            demands.write_text('["D-FREE"]')
            with patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}):
                self.local_cli(args[0], "PKG-Y", *args[2:], "--apply", "--ack-pending-dep", "graph:D-FREE")
            raw_records.reset_mock()
            listed = self.local_cli("list-packages")["packages"]
            self.assertEqual({row["package_id"]: row["status"] for row in listed}, {"PKG-X": "held", "PKG-Y": "open"})
            self.assertEqual(sum(call.args == ("demands",) for call in raw_records.call_args_list), 1)

            tables["demands"]["a"]["中央调度包号"] = "PKG-Y"
            with closing(tasks._connect(self.root, True)) as c:
                code, detail = central_packages.write_block_detail(c, self.root, claimed["task"]["id"])
            self.assertEqual(code, "central_assignment_unverified")
            self.assertIn("no longer belongs", detail)

    def test_abort_staged_publication_releases_members_and_preserves_the_aborted_id(self):
        native = {**self.config, "central_authority": "protected-fields", "layout": "native",
                  "tables": {key: key for key in ("packages", "demands", "reviews")},
                  "central_actors": {"central-operator": {"host": "codex", "kind": "thread", "id": "operator"}}}
        (self.root / ".control/runtime.local.json").write_text(json.dumps({"central_board": native}))
        transport = FeishuBitableAdapter(app_token="base-fixture", table_id="demands", transport="lark-cli")
        target = "11111111-1111-1111-1111-111111111111@01.00.001"
        tables = {"packages": {}, "reviews": {}, "demands": {
            "a": {"需求ID": "D-A", "状态": ["open"], "工作包分组": ["group-a"], "目标UUID@版本": target},
            "b": {"需求ID": "D-B", "状态": ["open"], "工作包分组": ["group-b"]},
        }}
        original_members = json.loads(json.dumps(tables["demands"]))

        def create(table, columns, token):
            self.assertEqual(table, "packages")
            self.assertFalse(tables[table])
            tables[table]["original-offer"] = {**columns, "领取序号": 1}

        def write(table, row, columns):
            if table == "demands" and row == "b" and columns.get("中央调度包号"):
                raise DemandConflictError("The second member changed before staging")
            tables[table][row].update(columns)

        demands = self.root / "members.json"
        demands.write_text('["D-A","D-B"]')
        args = ("publish-package", "PKG-X", "--purpose", "Support a common consumer", "--brief-ref",
                "https://example.feishu.cn/docx/Example", "--brief", str(self.brief), "--acceptance", "Recalculate",
                "--demands-file", str(demands), "--ack-pending-dep", "graph:D-A", "--ack-pending-dep", "graph:D-B")
        with (patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"}),
              patch("demand.create_adapter", return_value=transport),
              patch("demand_adapters.create_adapter", return_value=transport),
              patch.object(transport, "_resolve_transport", return_value="lark-cli"),
              patch.object(transport, "raw_records", side_effect=lambda table, *, filters=(): filtered_records(tables[table].items(), filters)),
              patch.object(transport, "list_demands", return_value=[{"demand_id": d} for d in ("D-A", "D-B")]),
              patch.object(transport, "create_fields", side_effect=create) as created,
              patch.object(transport, "_run_lark_cli", return_value={"ok": True}),
              patch.object(transport, "patch_fields", side_effect=write) as patched):
            failed = self.local_cli(*args, "--apply", code=1)
            self.assertIn("second member changed", failed["message"])
            staged = json.loads(tables["packages"]["original-offer"]["assignment_json"])
            self.assertEqual(staged["publication_state"], "staging")
            publication_id = staged["publication"]["publication_id"]
            self.assertEqual(tables["demands"]["a"]["中央调度包号"], "PKG-X")
            self.assertEqual(json.loads(tables["demands"]["a"]["coordination_json"])["publication_id"], publication_id)
            self.assertEqual(tables["demands"]["b"], original_members["b"])
            self.assertEqual(self.local_cli("list-packages")["packages"], [])

            aborted = self.local_cli("publish-package", "PKG-X", "--abort-staged")
            self.assertEqual(aborted, {"status": "aborted", "publication_id": publication_id})
            for column in ("中央调度包号", "调度人", "分配版次", "coordination_json", "共享对象UUID"):
                self.assertIsNone(tables["demands"]["a"][column])
            self.assertEqual({key: tables["demands"]["a"][key] for key in original_members["a"]}, original_members["a"])
            self.assertEqual(tables["demands"]["b"], original_members["b"])
            marker = json.loads(tables["packages"]["original-offer"]["assignment_json"])
            self.assertEqual(marker, {**staged, "publication_state": "aborted"})
            writes_after_abort = patched.call_count
            self.assertEqual(self.local_cli("publish-package", "PKG-X", "--abort-staged"), aborted)
            self.assertEqual(patched.call_count, writes_after_abort)
            reused = self.local_cli(*args, "--apply", code=1)
            self.assertIn("Use a new package ID after an aborted publication", reused["message"])
            self.assertEqual(created.call_count, 1)
            self.assertEqual(patched.call_count, writes_after_abort)

    def test_board_writes_do_not_hold_sqlite_write_lock_and_reject_stale_delivery_replay(self):
        source = json.loads(self.central.read_bytes())
        source["packages"][0]["central"].update(work_bundle="group-a", allow_bundle_expansion=True)
        self.central.write_text(json.dumps(source))
        with self.board._locked_board(write=True) as data:
            data["demands"] = [{"demand_id": "OPEN", "work_bundle": "group-a"}]
        self.claim()

        orig_publish = central_packages.publish_worker
        observed_ops = []

        def publish_without_sqlite_lock(board, table, identity, operation, event):
            with tasks.transaction(self.root, timeout=0.05) as c:
                c.execute("SELECT count(*) FROM work_tasks").fetchone()
            observed_ops.append(operation)
            return orig_publish(board, table, identity, operation, event)

        with patch("central_packages.publish_worker", side_effect=publish_without_sqlite_lock):
            self.local_cli("heartbeat-package", "PKG-01")
            self.local_cli("expand-package", "PKG-01", "--demand", "OPEN")
            first = self.local_cli("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/d1",
                                   "--evidence", str(self.brief), "--summary", "First delivery")
        self.assertEqual(observed_ops, ["heartbeat", "member", "delivery"])

        self.central_review("delivery-r1", revision=1, plan_revision=1, action="returned",
                            delivery_receipt_id=first["receipt"]["receipt_id"])
        self.cli("sync", "--package", "PKG-01")
        second_ev = self.root / "second-delivery.md"
        second_ev.write_text("Second revised delivery.")
        self.local_cli("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/d2",
                       "--evidence", str(second_ev), "--summary", "Second delivery")
        replayed = self.local_cli("deliver-package", "PKG-01", "--result-ref", "https://example.invalid/d1",
                                  "--evidence", str(self.brief), "--summary", "First delivery", code=1)
        self.assertIn("newer delivery", replayed["message"])

    def test_review_hardening_bundle_guard_context_detail_withdrawn_and_feishu_post_errors(self):
        native = {**self.config, "central_authority": "protected-fields", "layout": "native",
                  "tables": {key: key for key in ("packages", "demands", "reviews")},
                  "central_actors": {"central-operator": {"host": "codex", "kind": "thread", "id": "operator"}},
                  "lead_bindings": {"lead-person": {"actor": {"host": "codex", "kind": "thread", "id": "lead"},
                                                    "machine": socket.gethostname()}}}
        runtime_path = self.root / ".control/runtime.local.json"
        runtime_path.write_text(json.dumps({"central_board": native}))
        transport = FeishuBitableAdapter(app_token="base-fixture", table_id="demands", transport="lark-cli")
        raw_tables = {
            "packages": [("pack-row", {"package_id": "PKG-01", "分配状态": ["assigned"], "标题": "Original package",
                                       "主审": [{"id": "lead-person"}], "指派人": [{"id": "central-operator"}],
                                       "原委派链接": "[Brief](https://example.invalid/brief)",
                                       "用途": [{"text": "Original work"}], "范围项": "S-01",
                                       "工作包分组": ["group-a"], "允许组内接入": True})],
            "demands": [("open-row", {"需求ID": "OPEN", "工作包分组": ["group-a"], "状态": ["open"]})],
            "reviews": [],
        }
        with patch.object(transport, "raw_records", side_effect=lambda table_id: raw_tables[table_id]):
            with self.assertRaisesRegex(DemandConflictError, "reserved group"):
                guard_legacy_demand(self.root, transport, "OPEN", "claim")

        # Sealing withdrawn on an unclaimed package is allowed cleanly.
        with (patch("demand.create_adapter", return_value=transport),
              patch.object(transport, "_resolve_transport", return_value="lark-cli"),
              patch.object(transport, "raw_records", side_effect=lambda table, *, filters=(): filtered_records(raw_tables[table], filters)),
              patch.object(transport, "patch_fields",
                           side_effect=lambda table_id, rec_id, fields: raw_tables["packages"][0][1].update(fields)),
              patch.dict(os.environ, {"CODEX_THREAD_ID": "operator"})):
            raw_tables["packages"][0][1]["分配状态"] = ["withdrawn"]
            sealed = self.local_cli("assign-package", "PKG-01", "--brief", str(self.brief))
            self.assertEqual(sealed["status"], "withdrawn")

        # write_block_detail surfaces failure details, and context --package fails cleanly when central_board is null.
        runtime_path.write_text(json.dumps({"central_board": self.config}))
        task = self.claim()["task"]
        self.central.unlink()
        with closing(tasks._connect(self.root, True)) as c:
            code, detail = central_packages.write_block_detail(c, self.root, task["id"])
        self.assertEqual(code, "central_assignment_unverified")
        self.assertIn("FileNotFoundError", detail)

        runtime_path.write_text(json.dumps({"central_board": None}))
        ctx_err = self.cli("--package", "PKG-01", code=1, command="context")
        self.assertIn("central_board.board_id", ctx_err["error"])

        # _get_token POST 500 stays DemandError while create_fields POST 500 becomes DemandEffectUnknownError.
        api_adapter = FeishuBitableAdapter(app_id="a", app_secret="s", app_token="t", table_id="tbl", transport="api")
        http_500 = urllib.error.HTTPError("https://open.feishu.cn", 500, "Server Error", {}, None)
        with patch("urllib.request.urlopen", side_effect=http_500):
            with self.assertRaises(DemandError) as tok_ctx:
                api_adapter._get_token()
            self.assertNotIsInstance(tok_ctx.exception, DemandEffectUnknownError)
            with patch.object(api_adapter, "_get_token", return_value="tok"):
                with self.assertRaises(DemandEffectUnknownError):
                    api_adapter.create_fields("tbl", {"review_id": "R-1"}, str(uuid.uuid4()))

    def test_freshness_gate_blocks_claim_and_publish_unless_bypassed_or_aborted(self):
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

        blocked_claim = self.local_cli("claim-package", "PKG-01", "--brief", str(self.brief), code=1)
        self.assertEqual(blocked_claim["error"], "StaleToolchainError")

        resumed_claim = self.local_cli(
            "claim-package", "PKG-01", "--brief", str(self.brief), "--allow-stale-tools"
        )
        self.assertEqual(resumed_claim["upstream_freshness"]["gate_status"], "bypassed_explicitly")

        with patch("central_publication.publish_package", return_value={"status": "open"}) as mock_pub:
            blocked_pub = self.local_cli("publish-package", "PKG-X", "--dry-run", code=1)
            self.assertEqual(blocked_pub["error"], "StaleToolchainError")
            self.assertEqual(mock_pub.call_count, 0)

            bypassed_pub = self.local_cli(
                "publish-package", "PKG-X", "--dry-run", "--allow-stale-tools"
            )
            self.assertEqual(bypassed_pub["upstream_freshness"]["gate_status"], "bypassed_explicitly")
            self.assertEqual(mock_pub.call_count, 1)

            aborted_pub = self.local_cli("publish-package", "PKG-X", "--abort-staged")
            self.assertEqual(aborted_pub, {"status": "open"})
            self.assertNotIn("upstream_freshness", aborted_pub)
            self.assertEqual(mock_pub.call_count, 2)

    def test_verify_brief_access_reads_and_checks_exact_base_target_as_user(self):
        from central_publication import verify_brief_access
        from demand_adapters.base import DemandConflictError, DemandError

        base = "https://example.feishu.cn/base/AppToken"
        app = "/open-apis/bitable/v1/apps/AppToken"
        table = app + "/tables/tbl123"
        ok = lambda data: {"ok": True, "identity": "user", "data": data}
        empty = ok({"items": [], "has_more": False})

        class StubAdapter:
            lark_cli_as = "user"
            _resolve_transport = lambda self: "lark-cli"

        board = SimpleNamespace(adapter=StubAdapter())
        for url, paths, replies in (
                (base, [app], [ok({"app":{"app_token":"AppToken"}})]),
                (base + "?table=tbl123", [table+"/records"], [empty]),
                (base + "?table=tbl123&view=vew321", [table+"/views/vew321", table+"/records"],
                 [ok({"view":{"view_id":"vew321"}}), empty]),
                (base + "?table=tbl123&record=rec789", [table+"/records/rec789"],
                 [ok({"record":{"record_id":"rec789"}})])):
            with self.subTest(url=url), patch.object(StubAdapter, "_run_lark_cli", create=True,
                                                    side_effect=replies) as run:
                verify_brief_access(board, url)
                self.assertEqual([call.args[0][2] for call in run.call_args_list], paths)
                for call in run.call_args_list:
                    self.assertEqual(call.args[0][:2], ["api", "GET"])
                    self.assertEqual(call.args[0][3:5], ["--as", "user"])
                if paths[-1].endswith("/records"):
                    self.assertEqual(json.loads(run.call_args.args[0][-1]),
                                     {"page_size":1, **({"view_id":"vew321"} if "view=" in url else {})})

        for url, reply in (
                (base, ok({"app":{"app_token":"different"}})),
                (base+"?table=tbl123&view=vew321", ok({"view":{"view_id":"different"}})),
                (base+"?table=tbl123&recordId=rec789", ok({"record":{"record_id":"different"}})),
                (base+"?table=tbl123", ok({})),
                (base+"?table=tbl123", {**empty, "identity":"bot"}),
                (base+"?table=tbl123", DemandError("access denied"))):
            with self.subTest(url=url, reply=reply), patch.object(StubAdapter, "_run_lark_cli", create=True,
                                                                  side_effect=[reply]):
                with self.assertRaises(DemandConflictError):
                    verify_brief_access(board, url)

        for invalid in ("https://example.feishu.cn/base/", base+"?view=vew321", base+"?table=",
                        base+"?table=tbl123&table=other", "https://example.com/base/AppToken"):
            with self.subTest(url=invalid), patch.object(StubAdapter, "_run_lark_cli", create=True) as run:
                with self.assertRaises(ValueError):
                    verify_brief_access(board, invalid)
                run.assert_not_called()
        with patch.object(StubAdapter, "_run_lark_cli", create=True) as run:
            for kind in ("docx", "wiki"):
                verify_brief_access(board, f"https://example.feishu.cn/{kind}/DocToken")
                self.assertEqual(run.call_args.args[0][:4], ["docs", "+fetch", "--as", "user"])
