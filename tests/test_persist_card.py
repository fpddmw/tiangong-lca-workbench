import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as gate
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
                arch = self.root / "workspace" / "archive" / "draft-saved" / "CARD-02"
                arch.mkdir(parents=True, exist_ok=True)
                return _cp(
                    stdout=json.dumps(
                        {
                            "outcome": {"board_confirmed": True, "telemetry": {"human_minutes": 12.5, "first_pass": True}},
                            "demand": {"status": "draft_for_review", "result_ref": f"{self.proc_uuid}@01.01.000"},
                            "archived_to": "workspace/archive/draft-saved/CARD-02",
                        }
                    )
                )
            raise AssertionError(f"Unexpected call: {cmd}")

        persister = persist_card.CardPersister(self.root, runner=fake_runner, sleep_fn=lambda _s: None)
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
        self.assertTrue((self.root / "workspace/archive/draft-saved/CARD-02/remote-persistence-summary.json").is_file())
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


if __name__ == "__main__":
    unittest.main()
