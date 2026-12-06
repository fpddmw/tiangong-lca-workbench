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

        def setup_unit(unit_id: str, proc_uid: str) -> tuple[Path, list[Path]]:
            run_dir = self.root / "workspace" / "runs" / unit_id
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "demand.json").write_text(
                json.dumps({"demand_id": unit_id, "target_type": "process", "target_ref": f"{proc_uid}@01.01.000"}),
                encoding="utf-8",
            )
            s1 = run_dir / f"source_{src1_uid}.json"
            s2 = run_dir / f"source_{src2_uid}.json"
            p = run_dir / f"process_{proc_uid}.json"
            s1.write_text(json.dumps(_source_doc(src1_uid, "Primary Yearbook")), encoding="utf-8")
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
                uid = cmd[cmd.index("--id") + 1]
                out_p = Path(cmd[cmd.index("--output") + 1])
                if any("source" in c and "create" in c and uid in c for c in persisted_cmds) or any(
                    "source" in c and "create" in c and "--input" in c and uid in Path(c[c.index("--input") + 1]).read_text()
                    for c in persisted_cmds
                ):
                    doc = _source_doc(uid, "Saved Source")
                    out_p.write_text(json.dumps({"data": {"state_code": 0, "json": doc, "id": uid, "version": "01.01.000"}}), encoding="utf-8")
                    return _cp(stdout=json.dumps({"data": {"subject": {"id": uid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}))
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "process get" in joined:
                uid = cmd[cmd.index("--id") + 1]
                out_p = Path(cmd[cmd.index("--output") + 1])
                if any(
                    "process" in c and "create" in c and "--input" in c and uid in Path(c[c.index("--input") + 1]).read_text()
                    for c in persisted_cmds
                ):
                    pdoc = _process_doc(uid, exchanges=[])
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
                inp = json.loads(Path(cmd[cmd.index("--input") + 1]).read_text(encoding="utf-8"))
                uid = (
                    (inp.get("data") or inp).get("sourceDataSet", {}).get("sourceInformation", {}).get("dataSetInformation", {}).get("common:UUID")
                    or (inp.get("data") or inp).get("processDataSet", {}).get("processInformation", {}).get("dataSetInformation", {}).get("common:UUID")
                    or inp.get("id")
                )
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

            _run_b, files_b = setup_unit("MULTI-02", prc2_uid)
            sha_b = ledger.compute_candidate_sha256(files_b)
            rev_b = ledger.create_review(
                self.root, unit_id="MULTI-02", candidate_sha256=sha_b, artifacts=[{"path": str(f)} for f in files_b], question="Clean?"
            )
            ledger.update_review(self.root, rev_b["review_id"], status="completed", verdict="pass", blocking_count=0)
            res_b = p_tamper.persist_buildable_card("MULTI-02", "Unrelated UUID unaffected", skip_board_close=True)
            self.assertEqual(res_b["process_uuid"], prc2_uid)


if __name__ == "__main__":
    unittest.main()
