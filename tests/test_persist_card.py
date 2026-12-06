import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate
import execution_lease
import persist_card


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["mock"], returncode, stdout=stdout, stderr=stderr)


class PersistCardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".control").mkdir(parents=True)
        self.actor = "11111111-1111-4111-8111-111111111111"
        self.env_url = "https://example.supabase.co"
        (self.root / ".control" / "accounts.local.json").write_text(
            json.dumps({"editor": {"user_id": self.actor}}), encoding="utf-8"
        )
        (self.root / ".env").write_text(
            f"TIANGONG_LCA_API_BASE_URL={self.env_url}\nDEMAND_ASSIGNEE=alice\n",
            encoding="utf-8",
        )
        (self.root / ".env").chmod(0o600)
        # Copy minimal EF3.1 index + flow guardrails or patch check_package_closure
        self.source_uuid = "22222222-2222-4222-8222-222222222222"
        self.proc_uuid = "33333333-3333-4333-8333-333333333333"
        self.ext_flow_uuid = "44444444-4444-4444-8444-444444444444"

    def _write_card(self, demand_id: str, *, version: str = "01.01.000", waf_source: bool = False) -> Path:
        run_dir = self.root / "workspace" / "runs" / demand_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "demand.json").write_text(
            json.dumps(
                {
                    "demand_id": demand_id,
                    "target_type": "flow",
                    "target_ref": f"{self.ext_flow_uuid}@01.01.000",
                    "claimed_at": "2026-12-01T10:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        sdoc = {
            "sourceDataSet": {
                "sourceInformation": {
                    "dataSetInformation": {
                        "common:UUID": self.source_uuid,
                        "common:shortName": [
                            {"@xml:lang": "en", "#text": "Sample source"},
                            {"@xml:lang": "zh", "#text": "示例来源"},
                        ],
                        "common:sourceCitation": "Limit < 10 mg/L" if waf_source else "Sample Standard 2024",
                    }
                },
                "administrativeInformation": {
                    "publicationAndOwnership": {"common:dataSetVersion": version}
                },
            }
        }
        pdoc = {
            "processDataSet": {
                "processInformation": {
                    "dataSetInformation": {
                        "common:UUID": self.proc_uuid,
                        "name": {
                            "baseName": [
                                {"@xml:lang": "en", "#text": "Demo product"},
                                {"@xml:lang": "zh", "#text": "示例产品"},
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
                "exchanges": {
                    "exchange": [
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "unit": "kg",
                            "referenceToFlowDataSet": {
                                "@type": "flow data set",
                                "@refObjectId": self.ext_flow_uuid,
                                "@version": "01.01.000",
                                "common:shortDescription": [
                                    {"@xml:lang": "en", "#text": "Demo flow"},
                                    {"@xml:lang": "zh", "#text": "示例流"},
                                ],
                            },
                        }
                    ]
                },
            }
        }
        (run_dir / f"source_{self.source_uuid}.json").write_text(json.dumps(sdoc), encoding="utf-8")
        (run_dir / f"process_{self.proc_uuid}.json").write_text(json.dumps(pdoc), encoding="utf-8")
        ref_docs = run_dir / "reference-documents.json"
        ref_docs.write_text(
            json.dumps(
                {
                    "documents": [
                        {
                            "flowDataSet": {
                                "flowInformation": {
                                    "dataSetInformation": {
                                        "common:UUID": self.ext_flow_uuid,
                                        "name": {"baseName": [{"@xml:lang": "en", "#text": "Demo flow"}]},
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
                                "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": "Product flow"}},
                                "administrativeInformation": {
                                    "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                                },
                            }
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return run_dir

    def _companion_flow_case(self, *, unavailable_uuid):
        run = self._write_card("COMPANION")
        documents = json.loads((run / "reference-documents.json").read_text())["documents"]
        (run / f"flow_{self.ext_flow_uuid}.json").write_text(json.dumps(documents[0]))
        calls = []
        saved = {}

        def runner(cmd, **kwargs):
            calls.append(cmd)
            if "close" in cmd:
                archive = self.root / "workspace/archive/draft-saved/COMPANION"
                archive.parent.mkdir(parents=True)
                run.rename(archive)
                return _cp(stdout=json.dumps({
                    "outcome": {"board_confirmed": True, "delivery_dir": str(archive.relative_to(self.root))}
                }))
            if "review" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            kind, verb = cmd[cmd.index("dataset") + 1:cmd.index("dataset") + 3]
            if verb == "validate":
                output = Path(cmd[cmd.index("--output") + 1])
                preflight = "preflight" in output.name
                flow_names = {"status": "passed", "issue_count": 0}
                if preflight:
                    flow_names = {
                        "status": "unresolved",
                        "issue_count": 1,
                        "issues": [{
                            "code": "flow_reference_evidence_unavailable", "params": {"uuid": unavailable_uuid}
                        }],
                        "coverage": [{"uuid": unavailable_uuid, "status": "unresolved"}],
                    }
                val = {
                    "local": {"issue_count": 0},
                    "references": {"status": "passed_remote_verification", "blockers": []},
                    "flow_reference_names": flow_names,
                }
                output.write_text(json.dumps(val))
                return _cp(stdout=json.dumps({
                    "outcome": "validation_incomplete" if preflight else "validation_passed"
                }), returncode=int(preflight))
            if verb == "get":
                if kind not in saved:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                body = saved[kind]
                Path(cmd[cmd.index("--output") + 1]).write_text(json.dumps(body["content"]))
                return _cp(stdout=json.dumps({"data": {"subject": {
                    "id": body["id"], "version": body["version"], "stateCode": 0, "owner": self.actor
                }}}))
            if verb == "create":
                if "--dry-run" in cmd:
                    return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
                saved[kind] = json.loads(Path(cmd[cmd.index("--input") + 1]).read_text())
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            if verb == "list-references":
                return _cp(stdout=json.dumps({"data": {"references": []}}))
            self.fail(f"Unexpected CLI call: {cmd}")

        return persist_card.CardPersister(self.root, runner=runner), calls, saved

    def test_preflight_allows_only_missing_evidence_for_companion_flow(self):
        persister, _, saved = self._companion_flow_case(unavailable_uuid=self.ext_flow_uuid.upper())
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            result = persister.persist_buildable_card("COMPANION", "Companion Flow")
        self.assertEqual(result["flow_uuid"], self.ext_flow_uuid)
        self.assertEqual(list(saved), ["source", "flow", "process"])
        archived = self.root / result["archived_to"]
        self.assertEqual(persist_card.load_journal(archived)["steps"]["board_close"]["status"], "succeeded")

    def test_preflight_blocks_external_flow_before_any_create(self):
        persister, calls, saved = self._companion_flow_case(unavailable_uuid="99999999-aaaa-4aaa-8aaa-999999999999")
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "flow_reference_names preflight"):
                persister.persist_buildable_card("COMPANION", "External missing evidence")
        self.assertFalse(any("create" in cmd for cmd in calls))
        self.assertEqual(saved, {})

    def test_auth_retry_and_whoami_fallback_and_version_outdated_preflight_blocks_before_create(self):
        self._write_card("CARD-01")
        calls: list[list[str]] = []

        def fake_runner(cmd, **_kwargs):
            calls.append(cmd)
            if "doctor-auth" in cmd:
                return _cp(
                    stdout=json.dumps(
                        {"outcome": "authentication", "error": {"code": "AUTH_IDENTITY_REMOTE_REQUEST_FAILED"}}
                    ),
                    returncode=1,
                )
            if "whoami" in cmd:
                return _cp(
                    stdout=json.dumps(
                        {
                            "data": {
                                "receipt": {
                                    "status": "passed",
                                    "identity": {"user_id": self.actor},
                                    "session": {"expires_at_utc": "2026-12-03T00:00:00Z"},
                                }
                            }
                        }
                    )
                )
            if "validate" in cmd:
                out_path = Path(cmd[cmd.index("--output") + 1])
                out_path.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {
                                "status": "blocked_remote_verification",
                                "blockers": [
                                    {"code": "version_outdated", "table": "flows", "id": self.ext_flow_uuid}
                                ],
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_failed"}), returncode=1)
            raise AssertionError(f"Unexpected call after preflight should have stopped: {cmd}")

        persister = persist_card.CardPersister(self.root, runner=fake_runner, sleep_fn=lambda _s: None)
        auth_info = persister.ensure_auth()
        self.assertEqual(auth_info["via"], "whoami")

        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "version_outdated"):
                persister.persist_buildable_card("CARD-01", "Test card")
        self.assertFalse(any("create" in c for c in calls))

    def test_end_to_end_idempotent_source_reuse_sha502_non_retry_and_telemetry_close(self):
        run_dir = self._write_card("CARD-02")
        archive = self.root / "workspace/archive/draft-saved/CARD-02"
        close_lock = execution_lease.FileLock(
            self.root, ["demand-close", "CARD-02"], directory=self.root / "workspace/.demand-close/locks"
        )
        self.addCleanup(close_lock.__exit__, None, None, None)
        close_waits = []
        sdoc = json.loads((run_dir / f"source_{self.source_uuid}.json").read_text(encoding="utf-8"))
        pdoc = json.loads((run_dir / f"process_{self.proc_uuid}.json").read_text(encoding="utf-8"))
        # Include "502" inside a digest string to prove we NEVER substring-match "502" on stdout!
        sha_with_502 = "a" * 30 + "502" + "b" * 31
        calls: list[list[str]] = []
        proc_created = False

        def fake_runner(cmd, **_kwargs):
            nonlocal proc_created
            calls.append(cmd)
            joined = " ".join(cmd)
            if "doctor-auth" in cmd:
                return _cp(
                    stdout=json.dumps(
                        {
                            "data": {
                                "receipt": {
                                    "status": "passed",
                                    "live": {
                                        "identity": {"user_id": self.actor},
                                        "session": {"expires_at_utc": "2026-12-03T00:00:00Z"},
                                    },
                                }
                            }
                        }
                    )
                )
            if "source get" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(sdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.source_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process get" in joined:
                if not proc_created:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(pdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.proc_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process create" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "dry_run_passed", "digest": sha_with_502}))
            if "process create" in joined:
                proc_created = True
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            if "process validate" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                if not proc_created:
                    # Preflight before source/process creation: source already exists, zero blockers; contains 502 in hash!
                    out_p.write_text(
                        json.dumps(
                            {
                                "local": {"issue_count": 0},
                                "references": {
                                    "status": "passed_remote_verification",
                                    "counts": {"references": 2, "checked": 2, "blockers": 0, "by_status": {"ok": 2}},
                                    "blockers": [],
                                    "digest": sha_with_502,
                                },
                            }
                        ),
                        encoding="utf-8",
                    )
                    return _cp(stdout=json.dumps({"outcome": "validation_passed", "digest": sha_with_502}))
                out_p.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {
                                "status": "passed_remote_verification",
                                "counts": {"references": 2, "checked": 2, "blockers": 0, "by_status": {"ok": 2}},
                                "blockers": [],
                            },
                            "flow_reference_names": {"status": "passed"},
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process list-references" in joined:
                return _cp(stdout=json.dumps({"data": {"references": []}}))
            if "review submit" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed", "data": {"request": {"bodyDigest": "deadbeef"}}}))
            if "close" in cmd:
                self.assertIn("--human-minutes", cmd)
                self.assertIn("12.5", cmd)
                self.assertIn("--review-rounds", cmd)
                self.assertIn("1", cmd)
                self.assertIn("--first-pass", cmd)
                self.assertIn("true", cmd)
                close_lock.__enter__()
                return _cp(
                    stdout=json.dumps(
                        {
                            "outcome": {
                                "board_confirmed": True,
                                "delivery_dir": str(run_dir.relative_to(self.root)),
                                "telemetry": {"human_minutes": 12.5, "first_pass": True},
                            },
                            "demand": {"status": "draft_for_review", "result_ref": f"{self.proc_uuid}@01.01.000"},
                            "archived_to": None,
                        }
                    )
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        def finish_archive(delay):
            close_waits.append(delay)
            self.assertIsNotNone(close_lock.fd)
            self.assertFalse((run_dir / "remote-persistence-summary.json").exists())
            archive.parent.mkdir(parents=True)
            run_dir.rename(archive)
            close_lock.__exit__(None, None, None)

        persister = persist_card.CardPersister(self.root, runner=fake_runner, sleep_fn=finish_archive)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            rec = persister.persist_buildable_card(
                "CARD-02",
                "Verified unit process.",
                human_minutes=12.5,
                human_interventions=0,
                review_rounds=1,
                first_pass="true",
                host_profile="antigravity",
            )
        self.assertTrue(rec["source_reused"])
        self.assertFalse(rec["process_reused"])
        self.assertEqual(rec["online_refs_ok"], 2)
        self.assertEqual(len(close_waits), 1)
        self.assertFalse(run_dir.exists())
        self.assertEqual(json.loads((archive / "remote-persistence-summary.json").read_text()), rec)
        self.assertEqual(persist_card.load_journal(archive)["steps"]["board_close"]["status"], "succeeded")
        # Ensure source create was NEVER called because source was reused, and validate ran only twice (preflight + post)
        self.assertFalse(any("source create" in " ".join(c) for c in calls))
        self.assertEqual(sum("process validate" in " ".join(c) for c in calls), 2)

    def test_write_outcome_unknown_never_replays_and_nonbuild_validates_console_issue(self):
        self._write_card("CARD-03")

        def fake_unknown(cmd, **_kwargs):
            joined = " ".join(cmd)
            if "source get" in joined or "process get" in joined:
                return _cp(returncode=1, stdout="{}")
            if "process validate" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(json.dumps({"local": {"issue_count": 0}, "references": {"blockers": []}}), encoding="utf-8")
                return _cp(stdout="{}")
            if "source create" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "dry_run_passed"}))
            if "source create" in joined:
                return _cp(
                    stdout=json.dumps({"outcome": "write_outcome_unknown", "error": {"code": "WRITE_OUTCOME_UNKNOWN"}}),
                    returncode=1,
                )
            raise AssertionError(f"Must not replay after WRITE_OUTCOME_UNKNOWN: {cmd}")

        persister = persist_card.CardPersister(self.root, runner=fake_unknown, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaises(persist_card.PersistWriteUnknownError):
                persister.persist_buildable_card("CARD-03", "Test unknown")

        # Nonbuild exports console issue first
        run_dir = self.root / "workspace" / "runs" / "CARD-03"
        (run_dir / "console_action_needed.json").write_text(
            json.dumps(
                {
                    "schema": "tiangong-lca-workbench.console-action-needed.v1",
                    "generated_at": "2026-12-01T00:00:00Z",
                    "demand_id": "CARD-03",
                    "persistence_status": "local_only",
                }
            ),
            encoding="utf-8",
        )
        seen: list[list[str]] = []

        def fake_nonbuild(cmd, **_kwargs):
            seen.append(cmd)
            if "export-console-issue" in cmd:
                return _cp(stdout=json.dumps({"demand_id": "CARD-03"}))
            if "close" in cmd:
                return _cp(
                    stdout=json.dumps(
                        {
                            "outcome": {"board_confirmed": True},
                            "demand": {"status": "blocked", "result_ref": None},
                            "archived_to": None,
                        }
                    )
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        nb_persister = persist_card.CardPersister(self.root, runner=fake_nonbuild, sleep_fn=lambda _s: None)
        res = nb_persister.close_nonbuild_card("CARD-03", status="blocked", summary="Needs console", reason_code="blocked:console")
        self.assertEqual(res["disposition"], "blocked")
        self.assertTrue(any("export-console-issue" in c for c in seen))

    def test_resolve_env_url_strips_functions_path_and_falls_back_to_project_ref(self) -> None:
        (self.root / ".env").write_text(
            "TIANGONG_LCA_API_BASE_URL=https://projabc.supabase.co/functions/v1/\nDEMAND_ASSIGNEE=alice\n",
            encoding="utf-8",
        )
        (self.root / ".env").chmod(0o600)
        p1 = persist_card.CardPersister(self.root, runner=lambda *_a, **_k: _cp(), sleep_fn=lambda _s: None)
        self.assertEqual(p1.expected_env, "https://projabc.supabase.co")

        (self.root / ".env").write_text("DEMAND_ASSIGNEE=alice\n", encoding="utf-8")
        (self.root / ".env").chmod(0o600)
        (self.root / ".control" / "accounts.local.json").write_text(
            json.dumps({"project_ref": "projfallback", "editor": {"user_id": self.actor}}),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"TIANGONG_LCA_API_BASE_URL": ""}, clear=False):
            p2 = persist_card.CardPersister(self.root, runner=lambda *_a, **_k: _cp(), sleep_fn=lambda _s: None)
        self.assertEqual(p2.expected_env, "https://projfallback.supabase.co")

    def test_flow_reference_evidence_conflict_auto_refreshes_and_blocks_before_create_if_unresolved(self) -> None:
        run_dir = self._write_card("CARD-04")
        ref_path = run_dir / "reference-documents.json"
        stale_flow = {
            "flowDataSet": {
                "flowInformation": {"dataSetInformation": {"common:UUID": self.ext_flow_uuid, "common:synonyms": "stale"}},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}},
            }
        }
        fresh_flow = {
            "flowDataSet": {
                "flowInformation": {"dataSetInformation": {"common:UUID": self.ext_flow_uuid, "common:synonyms": "fresh"}},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}},
            }
        }
        ref_path.write_text(json.dumps({"documents": [stale_flow]}), encoding="utf-8")

        val_attempt = 0

        def fake_runner_refresh(cmd, **_kwargs):
            nonlocal val_attempt
            if "doctor-auth" in cmd:
                return _cp(stdout=json.dumps({"data": {"receipt": {"status": "passed", "identity": {"user_id": self.actor}}}}))
            if "flow" in cmd and "get" in cmd:
                out_file = Path(cmd[cmd.index("--output") + 1])
                out_file.write_text(json.dumps(fresh_flow), encoding="utf-8")
                return _cp(stdout=json.dumps({"data": {"subject": {"id": self.ext_flow_uuid}}}))
            if "validate" in cmd and "preflight" in str(cmd):
                val_attempt += 1
                out_path = Path(cmd[cmd.index("--output") + 1])
                current_ref = json.loads(ref_path.read_text(encoding="utf-8"))["documents"][0]
                if current_ref == fresh_flow:
                    out_path.write_text(
                        json.dumps(
                            {
                                "local": {"issue_count": 0},
                                "references": {"status": "passed_remote_verification", "counts": {"blockers": 0, "references": 1, "checked": 1}},
                                "flow_reference_names": {"status": "passed", "issue_count": 0},
                            }
                        ),
                        encoding="utf-8",
                    )
                    return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
                out_path.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {"status": "passed_remote_verification", "blockers": []},
                            "flow_reference_names": {
                                "status": "unresolved",
                                "issue_count": 1,
                                "issues": [
                                    {
                                        "code": "flow_reference_evidence_conflict",
                                        "params": {"uuid": self.ext_flow_uuid, "version": "01.01.000"},
                                    }
                                ],
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_incomplete"}))
            if "create" in cmd and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "dry_run_passed"}))
            if ("source" in cmd or "process" in cmd) and "get" in cmd:
                return _cp(stdout=json.dumps({"outcome": "not_found"}), returncode=1)
            raise AssertionError(f"Stop at dry_run_only; unexpected: {cmd}")

        persister = persist_card.CardPersister(self.root, runner=fake_runner_refresh, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            res = persister.persist_buildable_card("CARD-04", "Auto refresh ref doc", dry_run_only=True)
        self.assertEqual(res["disposition"], "dry_run_only")
        self.assertEqual(val_attempt, 2)
        self.assertEqual(json.loads(ref_path.read_text(encoding="utf-8"))["documents"][0], fresh_flow)

        # If conflict remains unresolved after refresh, block BEFORE any remote create!
        seen_cmds: list[list[str]] = []

        def fake_runner_still_bad(cmd, **_kwargs):
            seen_cmds.append(cmd)
            if "flow" in cmd and "get" in cmd:
                out_file = Path(cmd[cmd.index("--output") + 1])
                out_file.write_text(json.dumps(fresh_flow), encoding="utf-8")
                return _cp(stdout=json.dumps({"data": {"subject": {"id": self.ext_flow_uuid}}}))
            if "validate" in cmd:
                out_path = Path(cmd[cmd.index("--output") + 1])
                out_path.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {"status": "passed_remote_verification", "blockers": []},
                            "flow_reference_names": {
                                "status": "unresolved",
                                "issue_count": 1,
                                "issues": [{"code": "flow_reference_evidence_conflict", "params": {"uuid": self.ext_flow_uuid, "version": "01.01.000"}}],
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_incomplete"}))
            raise AssertionError(f"Must never reach create when frn conflict remains: {cmd}")

        p_bad = persist_card.CardPersister(self.root, runner=fake_runner_still_bad, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "flow_reference_names preflight blocked"):
                p_bad.persist_buildable_card("CARD-04", "Still bad", dry_run_only=False)
        self.assertFalse(any("create" in c for c in seen_cmds))

    def test_discover_process_candidates_ignores_validation_reports(self):
        run_dir = self.root / "workspace" / "runs" / "CAND-01"
        run_dir.mkdir(parents=True, exist_ok=True)
        # '-' sorts before '.' in ASCII, so *-validation.json previously came first in sorted glob
        val_report = run_dir / "process_ad873ea7-fb54-4cd2-99ff-73c7adfe0e47-validation.json"
        val_report.write_text(json.dumps({"outcome": "validation_passed"}), encoding="utf-8")
        real_proc = run_dir / "process_ad873ea7-fb54-4cd2-99ff-73c7adfe0e47.json"
        real_proc.write_text(json.dumps({"processDataSet": {}}), encoding="utf-8")
        extra_aux = run_dir / "process_ad873ea7-fb54-4cd2-99ff-73c7adfe0e47-extra-notes.json"
        extra_aux.write_text(json.dumps({"note": "not a dataset"}), encoding="utf-8")

        cands = persist_card.discover_process_candidates(run_dir)
        self.assertEqual(cands, [real_proc])

        # A genuinely malformed wrapper without processDataSet is still returned so validation catches it
        bad_dir = self.root / "workspace" / "runs" / "CAND-02"
        bad_dir.mkdir(parents=True, exist_ok=True)
        malformed = bad_dir / "process_11111111-1111-4111-8111-111111111111.json"
        malformed.write_text(json.dumps({"wrong": 1}), encoding="utf-8")
        self.assertEqual(persist_card.discover_process_candidates(bad_dir), [malformed])

    def test_transient_flow_name_lookup_failed_retries_and_blocks_before_create_when_exhausted(self) -> None:
        self._write_card("CARD-05")
        preflight_calls = 0
        dryrun_calls = 0

        # Dry-run verifies preflight retries non-validation transient CLI errors before stopping at dry_run_only.
        def fake_preflight_retry_dryrun(cmd, **_kwargs):
            nonlocal preflight_calls
            joined = " ".join(cmd)
            if "validate" in cmd and "preflight" in joined:
                preflight_calls += 1
                out_p = Path(cmd[cmd.index("--output") + 1])
                if preflight_calls == 1:
                    err_doc = {
                        "status": "failed",
                        "outcome": "service",
                        "error": {"category": "service", "code": "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED"},
                    }
                    out_p.write_text(json.dumps(err_doc), encoding="utf-8")
                    return _cp(stdout=json.dumps(err_doc), returncode=1)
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
                return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
            if "source create" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            raise AssertionError(f"Unexpected call in dry_run_only: {cmd}")

        p_ok = persist_card.CardPersister(self.root, runner=fake_preflight_retry_dryrun, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            res = p_ok.persist_buildable_card("CARD-05", "Preflight retry test", dry_run_only=True)
        self.assertEqual(res["disposition"], "dry_run_only")
        self.assertEqual(preflight_calls, 2)

        # Verify process create --dry-run retries PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED when source is reused.
        run_dir = self.root / "workspace" / "runs" / "CARD-05"
        sdoc = json.loads((run_dir / f"source_{self.source_uuid}.json").read_text(encoding="utf-8"))
        pdoc = json.loads((run_dir / f"process_{self.proc_uuid}.json").read_text(encoding="utf-8"))
        proc_created = False

        def fake_proc_dryrun_retry(cmd, **_kwargs):
            nonlocal dryrun_calls, proc_created
            joined = " ".join(cmd)
            if "source get" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(sdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.source_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process get" in joined:
                if not proc_created:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(pdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.proc_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process create" in joined and "--dry-run" in cmd:
                dryrun_calls += 1
                if dryrun_calls == 1:
                    return _cp(
                        stdout=json.dumps(
                            {
                                "status": "failed",
                                "outcome": "service",
                                "error": {"category": "service", "code": "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED"},
                            }
                        ),
                        returncode=1,
                    )
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "process create" in joined:
                proc_created = True
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            if "process validate" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {"status": "passed_remote_verification", "counts": {"references": 1, "checked": 1, "blockers": 0, "by_status": {"ok": 1}}, "blockers": []},
                            "flow_reference_names": {"status": "passed", "issue_count": 0},
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process list-references" in joined:
                return _cp(stdout=json.dumps({"data": {"references": []}}))
            if "review submit" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed", "data": {"request": {"bodyDigest": "abc"}}}))
            if "close" in cmd:
                self.assertIn("--allow-package-override", cmd)
                self.assertIn("--override-reason", cmd)
                self.assertIn("Mid-run reassignment", cmd)
                arch = self.root / "workspace" / "archive" / "draft-saved" / "CARD-05"
                arch.parent.mkdir(parents=True, exist_ok=True)
                (self.root / "workspace/runs/CARD-05").rename(arch)
                return _cp(
                    stdout=json.dumps(
                        {
                            "outcome": {"board_confirmed": True},
                            "demand": {"status": "draft_for_review", "result_ref": f"{self.proc_uuid}@01.01.000"},
                            "archived_to": "workspace/archive/draft-saved/CARD-05",
                        }
                    )
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        p_full = persist_card.CardPersister(self.root, runner=fake_proc_dryrun_retry, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(ValueError, "--override-reason"):
                p_full.persist_buildable_card("CARD-05", "Missing reason", allow_package_override=True, override_reason="  ")
            rec = p_full.persist_buildable_card(
                "CARD-05",
                "Recovered dryrun and override close",
                allow_package_override=True,
                override_reason="Mid-run reassignment",
            )
        self.assertEqual(dryrun_calls, 2)
        self.assertEqual(rec["disposition"], "draft_for_review")

        # Exhausted non-validation preflight error MUST block before any create call!
        seen_exhausted: list[list[str]] = []

        def fake_preflight_always_service_fail(cmd, **_kwargs):
            seen_exhausted.append(cmd)
            if "validate" in cmd:
                err_doc = {
                    "status": "failed",
                    "outcome": "service",
                    "error": {"category": "service", "code": "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED"},
                }
                return _cp(stdout=json.dumps(err_doc), returncode=1)
            raise AssertionError(f"Must never reach create when preflight fails: {cmd}")

        self._write_card("CARD-05-EXHAUSTED")
        p_fail = persist_card.CardPersister(self.root, runner=fake_preflight_always_service_fail, sleep_fn=lambda _s: None)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            with self.assertRaisesRegex(persist_card.PersistCardError, "preflight validate did not return structured JSON"):
                p_fail.persist_buildable_card("CARD-05-EXHAUSTED", "Always fails preflight")
        self.assertFalse(any("create" in c for c in seen_exhausted))

    def test_create_retries_pre_dispatch_reference_check_failed_bounded_only_when_no_mutation_dispatched(self) -> None:
        # 1. Pre-dispatch REFERENCE_CHECK_FAILED ("no mutation was dispatched") retries and succeeds on attempt 2.
        calls_ok = 0

        def fake_retry_ok(*_cmd, **_kwargs):
            nonlocal calls_ok
            calls_ok += 1
            if calls_ok == 1:
                return _cp(
                    stdout=json.dumps(
                        {
                            "status": "failed",
                            "outcome": "precondition",
                            "error": {
                                "category": "precondition",
                                "code": "REFERENCE_CHECK_FAILED",
                                "message": "Candidate reference admission failed; no mutation was dispatched.",
                            },
                        }
                    ),
                    returncode=1,
                )
            return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}), returncode=0)

        p1 = persist_card.CardPersister(self.root, runner=fake_retry_ok, sleep_fn=lambda _s: None)
        res_ok = p1.run_cli_create_with_auth_retry("dataset", "process", "create", "--input", "req.json", "--json")
        self.assertEqual(res_ok.returncode, 0)
        self.assertEqual(calls_ok, 2)

        # 2. Persistent pre-dispatch REFERENCE_CHECK_FAILED stops at 3 total attempts (at most 2 retries, not 5).
        calls_cap = 0

        def fake_retry_capped(*_cmd, **_kwargs):
            nonlocal calls_cap
            calls_cap += 1
            return _cp(
                stdout=json.dumps(
                    {
                        "status": "failed",
                        "outcome": "precondition",
                        "error": {
                            "category": "precondition",
                            "code": "REFERENCE_CHECK_FAILED",
                            "message": "Candidate reference admission failed; no mutation was dispatched.",
                        },
                    }
                ),
                returncode=1,
            )

        p2 = persist_card.CardPersister(self.root, runner=fake_retry_capped, sleep_fn=lambda _s: None)
        res_cap = p2.run_cli_create_with_auth_retry("dataset", "process", "create", "--input", "req.json", "--json")
        self.assertEqual(res_cap.returncode, 1)
        self.assertEqual(calls_cap, 3)

        # 3. REFERENCE_CHECK_FAILED without "no mutation was dispatched" (or different outcome) stops on attempt 1.
        calls_unsafe = 0

        def fake_unsafe(*_cmd, **_kwargs):
            nonlocal calls_unsafe
            calls_unsafe += 1
            return _cp(
                stdout=json.dumps(
                    {
                        "status": "failed",
                        "outcome": "precondition",
                        "error": {
                            "category": "precondition",
                            "code": "REFERENCE_CHECK_FAILED",
                            "message": "Reference check failed after dispatch.",
                        },
                    }
                ),
                returncode=1,
            )

        p3 = persist_card.CardPersister(self.root, runner=fake_unsafe, sleep_fn=lambda _s: None)
        res_unsafe = p3.run_cli_create_with_auth_retry("dataset", "process", "create", "--input", "req.json", "--json")
        self.assertEqual(res_unsafe.returncode, 1)
        self.assertEqual(calls_unsafe, 1)

    def test_formal_create_retries_flow_name_evidence_lookup_failed_and_records_backoff(self) -> None:
        run_dir = self._write_card("CARD-06")
        sdoc = json.loads((run_dir / f"source_{self.source_uuid}.json").read_text(encoding="utf-8"))
        pdoc = json.loads((run_dir / f"process_{self.proc_uuid}.json").read_text(encoding="utf-8"))
        create_calls = 0
        proc_created = False
        sleeps: list[float] = []

        def fake_runner(cmd, **_kwargs):
            nonlocal create_calls, proc_created
            joined = " ".join(cmd)
            if "source get" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(sdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.source_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process get" in joined:
                if not proc_created:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(pdoc), encoding="utf-8")
                return _cp(
                    stdout=json.dumps(
                        {"data": {"subject": {"id": self.proc_uuid, "version": "01.01.000", "stateCode": 0, "owner": self.actor}}}
                    )
                )
            if "process create" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
            if "process create" in joined:
                create_calls += 1
                if create_calls <= 2:
                    return _cp(
                        stdout=json.dumps(
                            {
                                "schemaVersion": 1,
                                "operation": "dataset process create",
                                "status": "failed",
                                "outcome": "service",
                                "summary": "Operation failed. Inspect the command contract, target service and authentication.",
                                "error": {
                                    "category": "service",
                                    "code": "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED",
                                    "message": "Operation failed. Inspect the command contract, target service and authentication.",
                                },
                            }
                        ),
                        returncode=1,
                    )
                proc_created = True
                return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}))
            if "process validate" in joined:
                out_p = Path(cmd[cmd.index("--output") + 1])
                out_p.write_text(
                    json.dumps(
                        {
                            "local": {"issue_count": 0},
                            "references": {
                                "status": "passed_remote_verification",
                                "counts": {"references": 1, "checked": 1, "blockers": 0, "by_status": {"ok": 1}},
                                "blockers": [],
                            },
                            "flow_reference_names": {"status": "passed", "issue_count": 0},
                        }
                    ),
                    encoding="utf-8",
                )
                return _cp(stdout=json.dumps({"outcome": "validation_passed"}))
            if "process list-references" in joined:
                return _cp(stdout=json.dumps({"data": {"references": []}}))
            if "review submit" in joined and "--dry-run" in cmd:
                return _cp(stdout=json.dumps({"outcome": "preview_completed", "data": {"request": {"bodyDigest": "ok123"}}}))
            if "close" in cmd:
                arch = self.root / "workspace" / "archive" / "draft-saved" / "CARD-06"
                arch.parent.mkdir(parents=True, exist_ok=True)
                (self.root / "workspace/runs/CARD-06").rename(arch)
                return _cp(
                    stdout=json.dumps(
                        {
                            "outcome": {"board_confirmed": True},
                            "demand": {"status": "draft_for_review", "result_ref": f"{self.proc_uuid}@01.01.000"},
                            "archived_to": "workspace/archive/draft-saved/CARD-06",
                        }
                    )
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        persister = persist_card.CardPersister(self.root, runner=fake_runner, sleep_fn=sleeps.append)
        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            rec = persister.persist_buildable_card("CARD-06", "Recover formal create lookup timeout")

        self.assertEqual(create_calls, 3)
        self.assertEqual(sleeps, [5.0, 10.0])
        self.assertEqual(rec["disposition"], "draft_for_review")
        archive = self.root / rec["archived_to"]
        receipt = json.loads((archive / "receipts" / "process-create-receipt.json").read_text(encoding="utf-8"))
        self.assertTrue(receipt["data"]["readback"]["contentMatchesIntent"])

        # Persistent PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED exhausts at 5 attempts with 5/10/15/20s backoff.
        ex_calls = 0
        ex_sleeps: list[float] = []

        def fake_always_lookup_fail(*_cmd, **_kwargs):
            nonlocal ex_calls
            ex_calls += 1
            return _cp(
                stdout=json.dumps(
                    {
                        "schemaVersion": 1,
                        "operation": "dataset process create",
                        "status": "failed",
                        "outcome": "service",
                        "error": {"category": "service", "code": "PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED"},
                    }
                ),
                returncode=1,
            )

        p_ex = persist_card.CardPersister(self.root, runner=fake_always_lookup_fail, sleep_fn=ex_sleeps.append)
        res_ex = p_ex.run_cli_create_with_pre_dispatch_retry("dataset", "process", "create", "--input", "req.json", "--json")
        self.assertEqual(res_ex.returncode, 1)
        self.assertEqual(ex_calls, 5)
        self.assertEqual(ex_sleeps, [5.0, 10.0, 15.0, 20.0])

    def test_formal_create_retries_other_pre_dispatch_lookup_and_auth_errors(self) -> None:
        cases = [
            ("service", "DATASET_READ_FAILED", "Dataset read failed."),
            ("precondition", "STATE_LOCK_TIMEOUT", "Timed out acquiring state lock."),
            ("authentication", "SUPABASE_OAUTH_REFRESH_UNAVAILABLE", "OAuth refresh could not complete."),
        ]
        for outcome, code, message in cases:
            with self.subTest(code=code):
                calls = 0
                sleeps: list[float] = []

                def fake_once(*_cmd, **_kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        return _cp(
                            stdout=json.dumps(
                                {
                                    "status": "failed",
                                    "outcome": outcome,
                                    "error": {"category": outcome, "code": code, "message": message},
                                }
                            ),
                            returncode=1,
                        )
                    return _cp(stdout=json.dumps({"data": {"readback": {"contentMatchesIntent": True}}}), returncode=0)

                p = persist_card.CardPersister(self.root, runner=fake_once, sleep_fn=sleeps.append)
                res = p.run_cli_create_with_pre_dispatch_retry("dataset", "process", "create", "--input", "req.json", "--json")
                self.assertEqual(res.returncode, 0)
                self.assertEqual(calls, 2)
                self.assertEqual(sleeps, [5.0])

    def test_formal_create_never_retries_write_unknown_or_non_transient_errors(self) -> None:
        # 1. WRITE_OUTCOME_UNKNOWN and status=="unknown" (even with rc=0) raise PersistWriteUnknownError on attempt 1.
        unknown_cases = [
            _cp(
                stdout=json.dumps({"status": "unknown", "outcome": "write_outcome_unknown", "error": {"code": "WRITE_OUTCOME_UNKNOWN"}}),
                returncode=1,
            ),
            _cp(
                stdout=json.dumps({"status": "unknown", "outcome": "service", "error": {"code": "DATASET_READ_FAILED"}}),
                returncode=0,
            ),
        ]
        for idx, reply in enumerate(unknown_cases):
            with self.subTest(unknown_case=idx):
                calls = 0
                sleeps: list[float] = []

                def fake_unknown(*_cmd, _reply=reply, **_kwargs):
                    nonlocal calls
                    calls += 1
                    return _reply

                p = persist_card.CardPersister(self.root, runner=fake_unknown, sleep_fn=sleeps.append)
                with self.assertRaises(persist_card.PersistWriteUnknownError):
                    p.run_cli_create_with_pre_dispatch_retry("dataset", "process", "create", "--input", "req.json", "--json")
                self.assertEqual(calls, 1)
                self.assertEqual(sleeps, [])

        # 2. Deterministic failures, service_rejected, and unstructured timeouts MUST stop on attempt 1 with 0 sleeps.
        non_retry_cases = [
            _cp(
                stdout=json.dumps(
                    {
                        "status": "failed",
                        "outcome": "precondition",
                        "error": {"category": "precondition", "code": "PROCESS_FLOW_NAME_ADMISSION_BLOCKED"},
                    }
                ),
                returncode=1,
            ),
            _cp(
                stdout=json.dumps(
                    {
                        "status": "failed",
                        "outcome": "conflict",
                        "error": {"category": "conflict", "code": "CREATE_CONFLICT"},
                    }
                ),
                returncode=1,
            ),
            _cp(
                stdout=json.dumps(
                    {
                        "status": "failed",
                        "outcome": "service_rejected",
                        "error": {"category": "service", "code": "DATASET_READ_FAILED"},
                    }
                ),
                returncode=1,
            ),
            _cp(stdout="", stderr="Request timed out", returncode=1),
        ]
        for idx, reply in enumerate(non_retry_cases):
            with self.subTest(non_retry_case=idx):
                calls = 0
                sleeps: list[float] = []

                def fake_non_retry(*_cmd, _reply=reply, **_kwargs):
                    nonlocal calls
                    calls += 1
                    return _reply

                p = persist_card.CardPersister(self.root, runner=fake_non_retry, sleep_fn=sleeps.append)
                res = p.run_cli_create_with_pre_dispatch_retry("dataset", "process", "create", "--input", "req.json", "--json")
                self.assertEqual(res.returncode, 1)
                self.assertEqual(calls, 1)
                self.assertEqual(sleeps, [])

    def test_remote_persist_filelock_wait_timeout_and_thread_serialization(self) -> None:
        self._write_card("CARD-07")
        ext_lock = execution_lease.FileLock(self.root, ["remote-persist", self.env_url, self.actor])
        ext_lock.__enter__()
        try:
            # Fail fast when remote_lock_timeout_seconds == 0 and external lock is held.
            cli_calls: list[list[str]] = []

            def fake_never_called(cmd, **_kwargs):
                cli_calls.append(cmd)
                return _cp()

            p_fast = persist_card.CardPersister(
                self.root,
                lock_mode="actor",
                runner=fake_never_called,
                sleep_fn=lambda _s: None,
                remote_lock_timeout_seconds=0.0,
            )
            with self.assertRaisesRegex(persist_card.PersistCardError, "Timed out after 0.0s waiting for local remote-persist lock"):
                p_fast.ensure_auth()
            self.assertEqual(cli_calls, [])

            # Polling waits for lock release, runs remote operations cleanly, and releases lock on exit.
            clock = [0.0]
            lock_sleeps: list[float] = []
            released_external = False

            def fake_sleep_release(dt: float) -> None:
                nonlocal released_external
                lock_sleeps.append(dt)
                clock[0] += dt
                if not released_external:
                    ext_lock.__exit__(None, None, None)
                    released_external = True

            def fake_dryrun(cmd, **_kwargs):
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
                if ("source" in cmd or "process" in cmd) and "get" in cmd:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                if "create" in cmd and "--dry-run" in cmd:
                    return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
                raise AssertionError(f"Unexpected call in dry_run_only: {cmd}")

            p_wait = persist_card.CardPersister(
                self.root,
                lock_mode="actor",
                runner=fake_dryrun,
                sleep_fn=fake_sleep_release,
                monotonic_fn=lambda: clock[0],
                remote_lock_timeout_seconds=10.0,
                remote_lock_poll_seconds=1.0,
            )
            auth = p_wait.ensure_auth()
            self.assertEqual(auth["actor"], self.actor)
            self.assertEqual(lock_sleeps, [1.0])
            with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
                res = p_wait.persist_buildable_card("CARD-07", "Lock wait dry run", dry_run_only=True)
            self.assertEqual(res["disposition"], "dry_run_only")
        finally:
            ext_lock.__exit__(None, None, None)

        # Lock is free after persist_buildable_card exits.
        with execution_lease.FileLock(self.root, ["remote-persist", self.env_url, self.actor]):
            pass

        # Real two-thread contention proves FileLock serializes remote TianGong operations.
        self._write_card("CARD-LOCK-A")
        self._write_card("CARD-LOCK-B")
        state_lock = threading.Lock()
        active_remote = 0
        max_active_remote = 0
        thread_errors: list[BaseException] = []
        results: dict[str, dict] = {}

        def make_thread_runner():
            def _runner(cmd, **_kwargs):
                nonlocal active_remote, max_active_remote
                if "validate" in cmd or ("create" in cmd and "--dry-run" in cmd):
                    with state_lock:
                        active_remote += 1
                        max_active_remote = max(max_active_remote, active_remote)
                    try:
                        time.sleep(0.03)
                    finally:
                        with state_lock:
                            active_remote -= 1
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
                if ("source" in cmd or "process" in cmd) and "get" in cmd:
                    return _cp(stdout=json.dumps({"error": {"code": "DATASET_NOT_FOUND"}}), returncode=1)
                if "create" in cmd and "--dry-run" in cmd:
                    return _cp(stdout=json.dumps({"outcome": "preview_completed"}))
                raise AssertionError(f"Unexpected thread call: {cmd}")

            return _runner

        def run_card(card_id: str) -> None:
            try:
                p = persist_card.CardPersister(
                    self.root,
                    lock_mode="actor",
                    runner=make_thread_runner(),
                    remote_lock_timeout_seconds=10.0,
                    remote_lock_poll_seconds=0.01,
                )
                results[card_id] = p.persist_buildable_card(card_id, f"Threaded {card_id}", dry_run_only=True)
            except BaseException as exc:  # pragma: no cover - surfaced in assertion below
                thread_errors.append(exc)

        with patch("persist_card.check_package_closure", return_value={"ok": True, "issues": []}):
            t1 = threading.Thread(target=run_card, args=("CARD-LOCK-A",))
            t2 = threading.Thread(target=run_card, args=("CARD-LOCK-B",))
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)

        self.assertEqual(thread_errors, [])
        self.assertEqual(max_active_remote, 1)
        self.assertEqual(results["CARD-LOCK-A"]["disposition"], "dry_run_only")
        self.assertEqual(results["CARD-LOCK-B"]["disposition"], "dry_run_only")

        parsed = persist_card.build_parser().parse_args(
            ["--lock-timeout-seconds", "12.5", "card", "CARD-07", "--summary", "ok"]
        )
        self.assertEqual(parsed.lock_timeout_seconds, 12.5)


if __name__ == "__main__":
    unittest.main()
