"""Unit tests for the minimal 5-redline security & physical-truth boundary."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate  # noqa: E402
import cli_guard  # noqa: E402
from demand_adapters.base import DemandConflictError  # noqa: E402
from demand_adapters.feishu_bitable import FeishuBitableAdapter  # noqa: E402
import demand  # noqa: E402
import flow_registry  # noqa: E402
import ledger  # noqa: E402
import local_check  # noqa: E402
import persist_card  # noqa: E402


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["mock"], returncode, stdout=stdout, stderr=stderr)


def _source_doc(uid: str, name: str = "Source A", version: str = "01.01.000") -> dict:
    return {
        "sourceDataSet": {
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": uid,
                    "common:shortName": [
                        {"@xml:lang": "en", "#text": name},
                        {"@xml:lang": "zh", "#text": name},
                    ],
                    "common:sourceCitation": "Standard Technical Report 2024",
                }
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": version}
            },
        }
    }


def _process_doc(
    proc_uid: str,
    *,
    version: str = "01.01.000",
    exchanges: list[dict],
) -> dict:
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": proc_uid,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": "Sample Unit Process"},
                            {"@xml:lang": "zh", "#text": "示例单元过程"},
                        ]
                    },
                },
                "quantitativeReference": {"referenceToReferenceFlow": "0"},
            },
            "modellingAndValidation": {
                "LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"}
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": version}
            },
            "exchanges": {"exchange": exchanges},
        }
    }


class RedlinesAndSandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".control").mkdir(parents=True)
        (self.root / ".control" / "policy.json").write_text('{"schema":"policy"}\n', encoding="utf-8")
        (self.root / ".control" / "flow-guardrails.json").write_text('{"schema":"guardrails"}\n', encoding="utf-8")
        self.actor = "11111111-1111-4111-8111-111111111111"
        (self.root / ".control" / "accounts.local.json").write_text(
            json.dumps({"editor": {"user_id": self.actor}, "secret_marker": "PRIVATE_ACCOUNT"}),
            encoding="utf-8",
        )
        (self.root / ".env").write_text(
            "TIANGONG_LCA_API_BASE_URL=https://example.supabase.co\nDEMAND_ASSIGNEE=alice\n",
            encoding="utf-8",
        )
        (self.root / ".env").chmod(0o600)

    @unittest.skipUnless(local_check.available(), "macOS sandbox-exec required")
    def test_sandbox_allows_public_control_and_denies_secrets_in_both_modes(self) -> None:
        py = sys.executable
        for reviewer_ro in (False, True):
            with self.subTest(reviewer_read_only=reviewer_ro):
                ok_res = local_check.execute(
                    self.root,
                    self.root,
                    [
                        py,
                        "-c",
                        (
                            "from pathlib import Path; "
                            "p=Path('.control/policy.json').read_text(); "
                            "g=Path('.control/flow-guardrails.json').read_text(); "
                            "print(len(p)+len(g))"
                        ),
                    ],
                    reviewer_read_only=reviewer_ro,
                )
                self.assertEqual(ok_res["exit_code"], 0, ok_res["stderr"])

                for blocked in (".env", ".control/accounts.local.json"):
                    deny_res = local_check.execute(
                        self.root,
                        self.root,
                        [py, "-c", f"from pathlib import Path; print(Path({blocked!r}).read_text())"],
                        reviewer_read_only=reviewer_ro,
                    )
                    self.assertNotEqual(deny_res["exit_code"], 0, f"{blocked} unexpectedly readable")

    def test_cli_guard_blocks_irreversible_sinks_and_bypass_writes(self) -> None:
        blocked = [
            ["dataset", "process", "publish", "--id", "x"],
            ["dataset", "flow", "delete", "--id", "x"],
            ["review", "submit", "--id", "x"],
            ["review", "resubmit", "--id", "x"],
            ["dataset", "model", "result-group", "--input", "x.json"],
            ["dataset", "process", "create", "--input", "p.json"],
            ["dataset", "flow", "save", "--input", "f.json"],
        ]
        for argv in blocked:
            with self.subTest(blocked_argv=argv):
                with self.assertRaisesRegex(ValueError, "Hard redline"):
                    cli_guard.enforce_launcher_redlines(argv, allow_state0_persist=False)

        allowed_ro = [
            ["dataset", "process", "get", "--id", "x"],
            ["dataset", "process", "validate", "--input", "p.json"],
            ["review", "submit", "--dry-run", "--id", "x"],
            ["dataset", "process", "create", "--dry-run", "--input", "p.json"],
        ]
        for argv in allowed_ro:
            cli_guard.enforce_launcher_redlines(argv, allow_state0_persist=False)

        # TIANGONG_PERSIST_SINK=1 permits state=0 create/save while still blocking publish/delete/submit.
        cli_guard.enforce_launcher_redlines(["dataset", "process", "create", "--input", "p.json"], allow_state0_persist=True)
        cli_guard.enforce_launcher_redlines(["dataset", "flow", "save", "--input", "f.json"], allow_state0_persist=True)
        with self.assertRaisesRegex(ValueError, "Hard redline"):
            cli_guard.enforce_launcher_redlines(["dataset", "process", "publish", "--id", "x"], allow_state0_persist=True)

    def test_closure_gate_candidate_paths_ignores_reviews_and_catches_physical_redlines(self) -> None:
        pkg = self.root / "workspace" / "runs" / "UNIT-REDLINE"
        (pkg / "reviews" / "rev-old").mkdir(parents=True)
        (pkg / "reviews" / "rev-old" / "stale.json").write_text("{not valid json", encoding="utf-8")

        elem_uid = "99999999-9999-4999-8999-999999999999"
        prod_uid = "88888888-8888-4888-8888-888888888888"
        proc_uid = "77777777-7777-4777-8777-777777777777"
        ref_docs = pkg / "reference-documents.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        {
                            "flowDataSet": {
                                "flowInformation": {
                                    "dataSetInformation": {
                                        "common:UUID": elem_uid,
                                        "name": {"baseName": [{"@xml:lang": "en", "#text": "Carbon dioxide"}]},
                                        "classificationInformation": {
                                            "common:elementaryFlowCategorization": {
                                                "common:category": [{"#text": "Emissions to air"}]
                                            }
                                        },
                                    },
                                    "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                                },
                                "flowProperties": {
                                    "flowProperty": {
                                        "@dataSetInternalID": "0",
                                        "referenceToFlowPropertyDataSet": {
                                            "@type": "flow property data set",
                                            "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                                            "@version": "03.00.000",
                                        },
                                    }
                                },
                                "ref_unit": "kg",
                                "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Elementary flow"}},
                                "administrativeInformation": {
                                    "publicationAndOwnership": {"common:dataSetVersion": "03.00.000"}
                                },
                            }
                        },
                        {
                            "flowDataSet": {
                                "flowInformation": {
                                    "dataSetInformation": {
                                        "common:UUID": prod_uid,
                                        "name": {"baseName": [{"@xml:lang": "en", "#text": "Clean product"}]},
                                    },
                                    "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
                                },
                                "flowProperties": {
                                    "flowProperty": {
                                        "@dataSetInternalID": "0",
                                        "referenceToFlowPropertyDataSet": {
                                            "@type": "flow property data set",
                                            "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                                            "@version": "03.00.000",
                                        },
                                    }
                                },
                                "ref_unit": "kg",
                                "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
                                "administrativeInformation": {
                                    "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                                },
                            }
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )

        clean_proc = pkg / f"process_{proc_uid}.json"
        clean_proc.write_text(
            json.dumps(
                _process_doc(
                    proc_uid,
                    exchanges=[
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": prod_uid,
                                "@version": "01.01.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Clean product"}],
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": elem_uid,
                                "@version": "03.00.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Carbon dioxide"}],
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )
        ok_report = gate.check_package_closure(
            pkg, candidate_paths=[clean_proc], reference_documents_paths=[ref_docs]
        )
        self.assertTrue(ok_report["ok"], ok_report["issues"])

        # Put emission elementary flow on Input with incompatible energy unit MJ -> catches both physical redlines.
        bad_proc = pkg / f"process_{proc_uid}.json"
        bad_proc.write_text(
            json.dumps(
                _process_doc(
                    proc_uid,
                    exchanges=[
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": prod_uid,
                                "@version": "01.01.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Clean product"}],
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Input",
                            "unit": "MJ",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": elem_uid,
                                "@version": "03.00.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Carbon dioxide"}],
                            },
                        },
                    ],
                )
            ),
            encoding="utf-8",
        )
        bad_report = gate.check_package_closure(
            pkg, candidate_paths=[bad_proc], reference_documents_paths=[ref_docs]
        )
        codes = {iss["code"] for iss in bad_report["issues"]}
        self.assertFalse(bad_report["ok"])
        self.assertIn("elementary-emission-as-input", codes)
        self.assertIn("exchange-unit-mismatch", codes)

    def test_persist_card_multi_source_sha_tamper_override_and_single_uuid_fuse(self) -> None:
        src1_uid = "aaaaaaaa-1111-4111-8111-111111111111"
        src2_uid = "bbbbbbbb-2222-4222-8222-222222222222"
        prc_uid = "cccccccc-3333-4333-8333-333333333333"
        prc2_uid = "dddddddd-4444-4444-8444-444444444444"
        flow_uid = "eeeeeeee-5555-4555-8555-555555555555"

        def setup_unit(unit_id: str, proc_uid: str, *, s1_uid: str = src1_uid) -> tuple[Path, list[Path]]:
            run_dir = self.root / "workspace" / "runs" / unit_id
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "demand.json").write_text(
                json.dumps({"demand_id": unit_id, "target_type": "process", "target_ref": f"{proc_uid}@01.01.000"}),
                encoding="utf-8",
            )
            s1 = run_dir / f"source_{s1_uid}.json"
            s2 = run_dir / f"source_{src2_uid}.json"
            p = run_dir / f"process_{proc_uid}.json"
            s1.write_text(json.dumps(_source_doc(s1_uid, "Primary Yearbook")), encoding="utf-8")
            s2.write_text(json.dumps(_source_doc(src2_uid, "Secondary Monograph")), encoding="utf-8")
            p.write_text(
                json.dumps(
                    _process_doc(
                        proc_uid,
                        exchanges=[
                            {
                                "@dataSetInternalID": "0",
                                "exchangeDirection": "Output",
                                "unit": "kg",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": flow_uid,
                                    "@version": "01.01.000",
                                    "common:shortDescription": [{"@xml:lang": "en", "#text": "Demo product"}],
                                },
                            }
                        ],
                    )
                ),
                encoding="utf-8",
            )
            return run_dir, [p, s1, s2]

        run_a, files_a = setup_unit("MULTI-01", prc_uid)
        cand_sha = ledger.compute_candidate_sha256(files_a)
        rev = ledger.create_review(
            self.root,
            unit_id="MULTI-01",
            candidate_sha256=cand_sha,
            artifacts=[{"path": str(f)} for f in files_a],
            question="Ready?",
        )
        ledger.update_review(self.root, rev["review_id"], status="completed", verdict="pass", blocking_count=0)

        # Post-review edit alters candidate_sha256 -> blocked!
        edited_s1 = json.loads(files_a[1].read_text(encoding="utf-8"))
        edited_s1["sourceDataSet"]["sourceInformation"]["dataSetInformation"]["common:sourceCitation"] = "Tampered after review"
        files_a[1].write_text(json.dumps(edited_s1), encoding="utf-8")

        persisted_cmds: list[list[str]] = []
        saved_bodies: dict[tuple[str, str], dict] = {}

        def fake_runner(cmd, **_kwargs):
            persisted_cmds.append(cmd)
            joined = " ".join(cmd)
            if "doctor-auth" in cmd:
                return _cp(stdout=json.dumps({"data": {"receipt": {"status": "passed", "identity": {"user_id": self.actor}}}}))
            if "validate" in cmd:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {"status": "passed_remote_verification", "blockers": []},
                            "flow_reference_names": {"status": "passed", "issue_count": 0},
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "source get" in joined:
                uid = cmd[cmd.index("--id") + 1].lower()
                out_p = Path(cmd[cmd.index("--output") + 1])
                if ("source", uid) in saved_bodies:
                    doc = saved_bodies[("source", uid)]
                    out_p.write_text(json.dumps({"data": {"state_code": 0, "json": doc, "id": uid, "version": "01.01.000"}}), encoding="utf-8")
                    return _cp(stdout=json.dumps({"data": {"subject": {"id": uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}))
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "process get" in joined:
                uid = cmd[cmd.index("--id") + 1].lower()
                out_p = Path(cmd[cmd.index("--output") + 1])
                if ("process", uid) in saved_bodies:
                    pdoc = saved_bodies[("process", uid)]
                    out_p.write_text(json.dumps({"data": {"state_code": 0, "json": pdoc, "id": uid, "version": "01.01.000"}}), encoding="utf-8")
                    return _cp(stdout=json.dumps({"data": {"subject": {"id": uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}))
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "list-references" in cmd:
                return _cp(stdout=json.dumps({"data": {"items": [], "unresolved_count": 0}}))
            if "review" in cmd and "submit" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "create" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "create" in cmd:
                kind = "source" if "source" in cmd else ("flow" if "flow" in cmd else "process")
                inp = json.loads(Path(cmd[cmd.index("--input") + 1]).read_text(encoding="utf-8"))
                uid = str(inp.get("id") or "").lower()
                # Verify P0-2 pre-spawn intent journal exists on disk before create completes.
                fuse_file = self.root / ".control" / "unknown-writes" / f"{kind}-{uid}-01.01.000.json"
                self.assertTrue(fuse_file.is_file(), f"Missing pre-spawn fuse before create: {fuse_file}")
                saved_bodies[(kind, uid)] = inp["content"]
                return _cp(
                    stdout=json.dumps(
                        {
                            "data": {
                                "id": uid,
                                "version": "01.01.000",
                                "state_code": 0,
                                "readback": {"contentMatchesIntent": True},
                            }
                        }
                    )
                )
            if "close" in cmd:
                return _cp(stdout=json.dumps({"outcome": {"board_confirmed": True}, "demand": {"status": "draft_for_review"}, "archived_to": None}))
            raise AssertionError(f"Unexpected cmd: {cmd}")

        p_tamper = persist_card.CardPersister(self.root, runner=fake_runner, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "missing matching independent PASS review"):
                p_tamper.persist_buildable_card("MULTI-01", "Blocked tamper")

            # Lead override succeeds and writes audit-overrides.jsonl + persists BOTH sources + process.
            res = p_tamper.persist_buildable_card(
                "MULTI-01",
                "Persisted multi-source",
                override_reason="Lead verified typo fix in sourceCitation",
                skip_board_close=True,
            )

        self.assertEqual(len(res["sources"]), 2)
        audit_log = self.root / ".control" / "audit-overrides.jsonl"
        self.assertTrue(audit_log.is_file())
        self.assertIn("Lead verified typo fix", audit_log.read_text(encoding="utf-8"))

        # Single-UUID unknown-write fuse blocks only prc_uid, leaving OTHER clean card prc2_uid unblocked!
        (self.root / ".control" / "unknown-writes").mkdir(parents=True, exist_ok=True)
        (self.root / ".control" / "unknown-writes" / f"process-{prc_uid}-01.01.000.json").write_text(
            json.dumps({"kind": "process", "uuid": prc_uid, "version": "01.01.000"}),
            encoding="utf-8",
        )
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaises(persist_card.PersistWriteUnknownError):
                p_tamper.persist_buildable_card(
                    "MULTI-01", "Blocked by UUID fuse", override_reason="retest", skip_board_close=True
                )

            _run_b, files_b = setup_unit("MULTI-02", prc2_uid, s1_uid="ffffffff-6666-4666-8666-666666666666")
            sha_b = ledger.compute_candidate_sha256(files_b)
            rev_b = ledger.create_review(
                self.root, unit_id="MULTI-02", candidate_sha256=sha_b, artifacts=[{"path": str(f)} for f in files_b], question="Clean?"
            )
            ledger.update_review(self.root, rev_b["review_id"], status="completed", verdict="pass", blocking_count=0)
            res_b = p_tamper.persist_buildable_card("MULTI-02", "Unrelated UUID unaffected", skip_board_close=True)
            self.assertEqual(res_b["process_uuid"], prc2_uid)

    def test_feishu_draft_for_review_requires_verified_state0_readback(self) -> None:
        from demand_archive import close_and_archive
        import types

        run_dir = self.root / "workspace" / "runs" / "FS-01"
        run_dir.mkdir(parents=True)
        prc_uid = "90000000-0000-4000-8000-000000000001"
        pdoc = _process_doc(prc_uid, exchanges=[])

        adapter = FeishuBitableAdapter(
            app_id="fixture", app_secret="fixture", app_token="base", table_id="tbl", transport="api"
        )
        board_row = {
            "需求ID": "FS-01",
            "标题": "Feishu close verification",
            "领域": ["chemicals"],
            "优先级": ["P1"],
            "状态": ["claimed"],
            "认领人": "alice",
            "对象类型": ["process"],
        }

        def fake_raw(_table_id, **_kw):
            return [("rec_1", dict(board_row))]

        def fake_patch(_table_id, _rec_id, updates):
            board_row.update(updates)

        args = types.SimpleNamespace(
            demand_id="FS-01",
            status="draft_for_review",
            reason_code="draft_saved:ready-for-submit",
            result_ref=f"{prc_uid}@01.01.000",
            summary="Ready",
            review_id=None,
            receipt_id=None,
            no_archive=True,
            archive_blocked=False,
            override_reason=None,
        )
        with (
            patch.object(FeishuBitableAdapter, "raw_records", side_effect=fake_raw),
            patch.object(FeishuBitableAdapter, "patch_fields", side_effect=fake_patch),
        ):
            # 1. Missing readback blocks draft_for_review on Feishu.
            with self.assertRaisesRegex(DemandConflictError, "verified TianGong state=0 readback"):
                close_and_archive(adapter, self.root, args, assignee="alice")

            # 2. Seed mismatched result_ref readback -> still blocked.
            (run_dir / "readbacks").mkdir(parents=True, exist_ok=True)
            (run_dir / "receipts").mkdir(parents=True, exist_ok=True)
            (run_dir / "readbacks" / "process-readback.json").write_text(json.dumps(pdoc), encoding="utf-8")
            (run_dir / "receipts" / "process-get-meta.json").write_text(
                json.dumps({"data": {"subject": {"id": prc_uid, "version": "01.01.000", "stateCode": 100}}}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(DemandConflictError, "stateCode is 100"):
                close_and_archive(adapter, self.root, args, assignee="alice")

            # 3. Valid stateCode == 0 readback -> closes cleanly.
            (run_dir / "receipts" / "process-get-meta.json").write_text(
                json.dumps({"data": {"subject": {"id": prc_uid, "version": "01.01.000", "stateCode": 0}}}),
                encoding="utf-8",
            )
            confirmed, outcome = close_and_archive(adapter, self.root, args, assignee="alice")
            self.assertEqual(confirmed["status"], "draft_for_review")
            self.assertEqual(outcome["readback_verification"]["stateCode"], 0)

    def test_zero_local_source_00_version_ban_and_body_digest_mismatch(self) -> None:
        run_dir = self.root / "workspace" / "runs" / "ZERO-SRC"
        run_dir.mkdir(parents=True)
        prc_uid = "91000000-0000-4000-8000-000000000001"
        (run_dir / "demand.json").write_text(json.dumps({"demand_id": "ZERO-SRC", "target_type": "process"}), encoding="utf-8")

        # Legacy 00.* version rejected even with allow_revision=True.
        bad_proc = run_dir / f"process_{prc_uid}.json"
        bad_doc = _process_doc(prc_uid, exchanges=[])
        bad_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "00.01.000"
        bad_proc.write_text(json.dumps(bad_doc), encoding="utf-8")
        p = persist_card.CardPersister(self.root, runner=lambda *_, **__: _cp(), sleep_fn=lambda _s: None)
        with self.assertRaisesRegex(persist_card.PersistCardError, "00\\.\\* version forbidden"):
            p.persist_buildable_card("ZERO-SRC", "Bad ver", allow_revision=True, skip_board_close=True, require_review=False)

        # Valid 01.01.000 with 0 local sources: dry_run_only also previews Process create --dry-run!
        good_doc = _process_doc(prc_uid, exchanges=[])
        bad_proc.write_text(json.dumps(good_doc), encoding="utf-8")
        dry_cmds: list[list[str]] = []

        def fake_dry(cmd, **_kwargs):
            dry_cmds.append(cmd)
            if "validate" in cmd:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(json.dumps({"local": {"issue_count": 0}, "references": {"status": "passed_remote_verification", "blockers": []}}), encoding="utf-8")
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process get" in " ".join(cmd):
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "process create" in " ".join(cmd) and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            raise AssertionError(f"Unexpected cmd: {cmd}")

        p_dry = persist_card.CardPersister(self.root, runner=fake_dry, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            res_dry = p_dry.persist_buildable_card("ZERO-SRC", "Dry run", dry_run_only=True)
        self.assertEqual(res_dry["sources"], [])
        self.assertIsNone(res_dry["source"])
        self.assertTrue(res_dry["process_dry_run"]["dry_run_passed"])
        self.assertTrue(any("process" in c and "create" in c and "--dry-run" in c for c in dry_cmds))

        # Tampered get readback body after create fails digest check.
        def fake_tamper_get(cmd, **_kwargs):
            if "validate" in cmd:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(json.dumps({"local": {"issue_count": 0}, "references": {"status": "passed_remote_verification", "blockers": []}}), encoding="utf-8")
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process get" in " ".join(cmd):
                if any("process" in c and "create" in c and "--dry-run" not in c for c in seen_calls):
                    out_p = Path(cmd[cmd.index("--output") + 1])
                    tampered = _process_doc(prc_uid, exchanges=[{"@dataSetInternalID": "99", "exchangeDirection": "Input"}])
                    out_p.write_text(json.dumps(tampered), encoding="utf-8")
                    return _cp(stdout=json.dumps({"data": {"subject": {"id": prc_uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}))
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "create" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "create" in cmd:
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            raise AssertionError(f"Unexpected cmd: {cmd}")

        seen_calls: list[list[str]] = []

        def tracking_tamper(cmd, **_kwargs):
            seen_calls.append(cmd)
            return fake_tamper_get(cmd, **_kwargs)

        p_bad_rb = persist_card.CardPersister(self.root, runner=tracking_tamper, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "readback body digest mismatches"):
                p_bad_rb.persist_buildable_card(
                    "ZERO-SRC", "Tampered rb", override_reason="test override", skip_board_close=True
                )

    def test_overlay_preserves_lead_verified_and_reviewer_sandbox_blocks_fork_exec(self) -> None:
        (self.root / ".control" / "flow-guardrails.json").write_text(
            json.dumps({"schema": flow_registry.FLOW_GUARDRAILS_SCHEMA}),
            encoding="utf-8",
        )
        overlay_path = self.root / ".control" / "flow_registry_overlay.jsonl"
        f_uid = "92000000-0000-4000-8000-000000000001"
        flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_shared_power",
            flow_key=f"{f_uid}@01.01.000",
            ref_unit="kWh",
            origin_demand_id="D-POWER-01",
            status="state0_saved",
            registered_by="alice",
            review_status="lead_verified",
            verified_by="lead_bob",
            overlay_path=overlay_path,
        )
        # Re-registering same flow_key & demand_id with provisional MUST preserve lead_verified + verified_by!
        retried = flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_shared_power",
            flow_key=f"{f_uid}@01.01.000",
            ref_unit="kWh",
            origin_demand_id="D-POWER-01",
            status="state0_saved",
            registered_by="alice",
            review_status="provisional",
            overlay_path=overlay_path,
        )
        self.assertEqual(retried["review_status"], "lead_verified")
        self.assertEqual(retried["verified_by"], "lead_bob")

            # Different origin_demand_id without --force raises ValueError.
        with self.assertRaisesRegex(ValueError, "origin_demand_id"):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_shared_power",
                flow_key=f"{f_uid}@01.01.000",
                ref_unit="kWh",
                origin_demand_id="D-OTHER-99",
                status="state0_saved",
                registered_by="alice",
                review_status="provisional",
                overlay_path=overlay_path,
            )

        # Updating status + archive readback_ref preserves lead_verified; altering ref_unit without --force rejects.
        archived = flow_registry.register_overlay_flow(
            self.root,
            canonical_flow_id="cf_shared_power",
            flow_key=f"{f_uid}@01.01.000",
            ref_unit="kWh",
            origin_demand_id="D-POWER-01",
            status="submitted",
            readback_ref="workspace/archive/draft-saved/D-POWER-01/readbacks/flow-readback.json",
            registered_by="alice",
            review_status="provisional",
            overlay_path=overlay_path,
        )
        self.assertEqual(archived["review_status"], "lead_verified")
        with self.assertRaisesRegex(ValueError, "ref_unit"):
            flow_registry.register_overlay_flow(
                self.root,
                canonical_flow_id="cf_shared_power",
                flow_key=f"{f_uid}@01.01.000",
                ref_unit="MJ",
                origin_demand_id="D-POWER-01",
                status="state0_saved",
                registered_by="alice",
                review_status="provisional",
                overlay_path=overlay_path,
            )

        # Cross-directory mismatched readback/meta on Feishu close is rejected; custom --run-dir + --override-reason work cleanly.
        from demand_archive import close_and_archive
        import types

        arc_dir = self.root / "workspace" / "archive" / "draft-saved" / "CROSS-01"
        run_dir = self.root / "workspace" / "runs" / "CROSS-01"
        (arc_dir / "readbacks").mkdir(parents=True)
        (run_dir / "receipts").mkdir(parents=True)
        c_uid = "93000000-0000-4000-8000-000000000001"
        (arc_dir / "readbacks" / "process-readback.json").write_text(json.dumps(_process_doc(c_uid, exchanges=[])), encoding="utf-8")
        (run_dir / "receipts" / "process-get-meta.json").write_text(
            json.dumps({"data": {"subject": {"id": c_uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}),
            encoding="utf-8",
        )
        cross_adapter = FeishuBitableAdapter(app_id="fixture", app_secret="fixture", app_token="base", table_id="tbl", transport="api")
        cross_row = {"需求ID": "CROSS-01", "标题": "Cross dir", "领域": ["chemicals"], "优先级": ["P1"], "状态": ["claimed"], "认领人": "alice", "对象类型": ["process"]}
        cross_args = types.SimpleNamespace(
            demand_id="CROSS-01",
            status="draft_for_review",
            reason_code="draft_saved:ready-for-submit",
            result_ref=f"{c_uid}@01.01.000",
            summary="Cross",
            review_id=None,
            receipt_id=None,
            run_dir=None,
            no_archive=True,
            archive_blocked=False,
            override_reason=None,
        )
        with (
            patch.object(FeishuBitableAdapter, "raw_records", return_value=[("rec_c", cross_row)]),
            patch.object(FeishuBitableAdapter, "patch_fields", side_effect=lambda _t, _r, u: cross_row.update(u)),
        ):
            with self.assertRaisesRegex(DemandConflictError, "same-directory"):
                close_and_archive(cross_adapter, self.root, cross_args, assignee="alice")

        # Custom --run-dir passes --run-dir to close_cmd when closing via persist_card!
        custom_dir = self.root / "workspace" / "custom-pkg" / "SUB-01"
        custom_dir.mkdir(parents=True)
        sub_uid = "94000000-0000-4000-8000-000000000001"
        (custom_dir / "demand.json").write_text(json.dumps({"demand_id": "SUB-01", "target_type": "process"}), encoding="utf-8")
        (custom_dir / f"process_{sub_uid}.json").write_text(json.dumps(_process_doc(sub_uid, exchanges=[])), encoding="utf-8")
        sub_cmds: list[list[str]] = []

        def fake_custom_run(cmd, **_kwargs):
            sub_cmds.append(cmd)
            if "doctor-auth" in cmd:
                return _cp(stdout=json.dumps({"data": {"receipt": {"status": "passed", "identity": {"user_id": self.actor}}}}))
            if "validate" in cmd:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(json.dumps({"local": {"issue_count": 0}, "references": {"status": "passed_remote_verification", "blockers": []}}), encoding="utf-8")
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process get" in " ".join(cmd):
                if any("process" in c and "create" in c and "--dry-run" not in c for c in sub_cmds):
                    out_p = Path(cmd[cmd.index("--output") + 1])
                    out_p.write_text(json.dumps(_process_doc(sub_uid, exchanges=[])), encoding="utf-8")
                    return _cp(stdout=json.dumps({"data": {"subject": {"id": sub_uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}))
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "list-references" in cmd:
                return _cp(stdout=json.dumps({"data": {"items": []}}))
            if "review" in cmd and "submit" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "create" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "create" in cmd:
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            if "close" in cmd:
                self.assertIn("--run-dir", cmd)
                return _cp(stdout=json.dumps({"outcome": {"board_confirmed": True}, "demand": {"status": "draft_for_review"}, "archived_to": None}))
            raise AssertionError(f"Unexpected cmd: {cmd}")

        p_custom = persist_card.CardPersister(self.root, runner=fake_custom_run, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            res_sub = p_custom.persist_buildable_card(
                "SUB-01", "Custom dir persist", run_dir=custom_dir, override_reason="test override"
            )
        self.assertEqual(res_sub["process_uuid"], sub_uid)

        if local_check.available():
            # Under reviewer_read_only=True: Python itself executes cleanly, but fork/exec child /bin/echo is denied!
            ok_res = local_check.execute(
                self.root,
                self.root,
                [sys.executable, "-c", "import json; print(json.loads(open('.control/policy.json').read())['schema'])"],
                reviewer_read_only=True,
                timeout=15,
            )
            self.assertEqual(ok_res["exit_code"], 0, ok_res["stderr"])
            self.assertEqual(ok_res["stdout"].strip(), "policy")

            fork_res = local_check.execute(
                self.root,
                self.root,
                [sys.executable, "-c", "import subprocess; subprocess.run(['/bin/echo', 'hi'], check=True)"],
                reviewer_read_only=True,
                timeout=15,
            )
            self.assertNotEqual(fork_res["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
