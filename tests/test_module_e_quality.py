"""Module E offline contracts; all writes (including Git revert) use temp roots."""
from copy import deepcopy
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import jsonschema

from agent_execution.prepare import project_tidas_dataset
from agent_execution.summarize import build_summary_and_results
from demand_adapters.base import BOARD_SCHEMA, DemandAdapter
from demand_adapters.file_adapter import FileDemandAdapter
from execution_lease import atomic_json
from workbench_quality import common_sense_sidecar as cs
from workbench_quality import dataset_builder as db
from workbench_quality import evidence_anchors as ea
from workbench_quality import lcia_sanity as ls
from workbench_quality import rule_proposals as rp
from workbench_quality import weekly_report as wr
from workbench_quality.__main__ import main
from workbench_quality._common import SCHEMA_ROOT, read_json, validate_summary

ROOT = Path(__file__).resolve().parents[1]
UID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def process_spec():
    return {"uuid": UID, "name": {"baseName": {"en": "Steam", "zh": "蒸汽"},
        "treatmentStandardsRoutes": {"en": "Heat exchange", "zh": "换热"},
        "mixAndLocationTypes": {"en": "Plant average", "zh": "工厂平均"},
        "functionalUnitFlowProperties": {"en": "1 kg", "zh": "1 千克"}},
        "generalComment": {"en": "Steam production at the heat exchanger.", "zh": "换热器内的蒸汽生产。"},
        "classification": {"@name": "ISIC", "common:class": {"@level": "0", "@classId": "D", "#text": "Energy"}},
        "geography": "CN", "time": 2025,
        "quantitativeReference": {"referenceToReferenceFlow": "0", "functionalUnitOrOther": {"en": "1 kg of steam", "zh": "1 千克蒸汽"}},
        "exchanges": [{"id": "0", "flow_uuid": UID, "flow_version": "01.01.000", "name": {"en": "Steam", "zh": "蒸汽"},
                       "direction": "Output", "amount": 1, "unit": "kg"}]}


def source_spec():
    return {"uuid": UID, "shortName": {"en": "Steam inventory study", "zh": "蒸汽清单研究"},
            "citation": "Research Group (2025). Steam inventory. Journal of Energy.",
            "publicationType": "Article in periodical", "comment": {"en": "Measured material inventory.", "zh": "实测物料清单。"}}


def proposal(category="engineering_retrieval", pid="weekly-test", reason="missing open report"):
    return {"proposal_id": pid, "category": category, "requires_code_change": False,
        "proposed_rule": {"rule_id": "report-search", "category": category, "title": "Use open reports",
            "scope_patterns": ["energy*"], "prompt_clauses": ["Look for public technical reports."],
            "retrieval_hints": ["open report"], "gate_thresholds": {}, "match_parked_reasons": [reason],
            "enabled": True, "source_proposal_id": pid}}


def summary(did, status="parked_gap"):
    return {"schema": "tiangong-lca-workbench.summary.v1", "demand_id": did, "status": status,
            "checks": {"offline_gate": "not_run", "heterogeneous_review": "not_run", "persistence": "not_run"},
            "snapshot_sha256": None, "attempts": 0, "updated_at": "2026-12-01T00:00:00Z"}


def pointer(doc, path):
    for part in path.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        doc = doc[int(part)] if isinstance(doc, list) else doc[part]
    return doc


class TempRoot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="module-e-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_dir(self, did="E-1"):
        path = self.root / "workspace/runs" / did
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_parked(self, did, status="parked_gap", **extra):
        directory = self.run_dir(did)
        atomic_json(directory / "SUMMARY.json", summary(did, status))
        atomic_json(directory / "demand.json", {"demand_id": did, "domain": "energy", "status": "blocked", **extra})
        atomic_json(directory / "parked-gap-report.json", {"demand_id": did, "status": status, "missing_evidence": ["missing open report"]})
        return directory


class EvidenceTests(TempRoot):
    def evidence(self, base="work/sources"):
        directory = self.run_dir()
        source = directory / base / "inventory.txt"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"reference quantity: 1 kg; gate-to-gate")
        anchor = {"source_relpath": "inventory.txt", "page": 2, "table_header": "Material | kg",
                  "denominator_quote": "1 kg product", "boundary_quote": "gate-to-gate",
                  "conversion_chain": ["g / 1000 -> kg", "kg / reference quantity"]}
        return directory, source, anchor

    def test_build_schema_real_sha_and_tamper(self):
        directory, source, anchor = self.evidence()
        before = deepcopy(anchor)
        doc = ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[anchor])
        self.assertEqual(anchor, before)
        self.assertEqual(doc["anchors"][0]["source_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        jsonschema.validate(doc, read_json(SCHEMA_ROOT / "evidence-anchors.schema.json"))
        self.assertEqual(ea.validate_evidence_anchors(directory)["anchors_verified"], 1)
        source.write_text("tampered")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            ea.validate_evidence_anchors(directory)

    def test_mismatch_schema_failure_and_no_write(self):
        directory, source, anchor = self.evidence("sources")
        anchor["source_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[anchor])
        anchor.pop("source_sha256")
        anchor.pop("denominator_quote")
        with self.assertRaises(jsonschema.ValidationError):
            ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[anchor])
        self.assertFalse((directory / "evidence-anchors.json").exists())

    def test_strict_missing_and_explicit_fallback(self):
        directory = self.run_dir()
        with self.assertRaises(ValueError):
            ea.validate_evidence_anchors(directory)
        with self.assertRaises(ValueError):
            ea.validate_evidence_anchors(directory, require_anchors=False)
        (directory / "evidence-notes.md").write_text("Original denominator in Table 2.")
        result = ea.validate_evidence_anchors(directory, require_anchors=False)
        self.assertEqual(result["mode"], "fallback")
        self.assertEqual(result["fallback"]["evidence_notes"], ["evidence-notes.md"])
        self.assertEqual(result["fallback"]["sources"], ["sources/"])
        self.assertFalse(result["fallback"]["sources_present"])

    def test_paths_symlinks_and_ambiguity_fail_closed(self):
        directory, source, anchor = self.evidence()
        (directory / "sources").mkdir()
        (directory / "sources/inventory.txt").write_text("ambiguous")
        for relative in ("../inventory.txt", str(source), "inventory.txt"):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[{**anchor, "source_relpath": relative}])
        escape = self.root / "external.txt"
        escape.write_text("external")
        (source.parent / "escape.txt").symlink_to(escape)
        with self.assertRaises(ValueError):
            ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[{**anchor, "source_relpath": "work/sources/escape.txt"}])
        source.unlink()
        # A source-directory symlink also fails, even when the target is local.
        (source.parent / "escape.txt").unlink()
        source.parent.rmdir()
        source.parent.symlink_to(directory / "sources", target_is_directory=True)
        with self.assertRaises(ValueError):
            ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[anchor])

    def test_write_false_and_existing_invalid_no_fallback(self):
        directory, source, anchor = self.evidence()
        ea.build_evidence_anchors(directory, demand_id="E-1", anchors=[anchor], write=False)
        self.assertFalse((directory / "evidence-anchors.json").exists())
        atomic_json(directory / "evidence-anchors.json", {"schema": "bad"})
        with self.assertRaises(jsonschema.ValidationError):
            ea.validate_evidence_anchors(directory, require_anchors=False)


class RuleTests(TempRoot):
    def test_real_git_revert_restores_exact_bytes(self):
        # Git mutations are confined to a freshly initialized temporary repo.
        def git(*args):
            return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True)
        git("init", "-q")
        git("config", "user.name", "Module E Test")
        git("config", "user.email", "module-e@example.invalid")
        git("config", "commit.gpgsign", "false")
        path = self.root / ".control/rules/rules.json"
        atomic_json(path, {"schema": "tiangong-lca-workbench.rules.v1", "version": 1, "rules": []})
        original = path.read_bytes()
        git("add", ".control/rules/rules.json")
        git("commit", "-qm", "Initial rules")
        rp.apply_rule_proposal(self.root, proposal())
        self.assertNotEqual(path.read_bytes(), original)
        git("add", ".control/rules/rules.json")
        git("commit", "-qm", "Apply report retrieval rule")
        git("revert", "--no-edit", "HEAD")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(rp.load_effective_rules(self.root)["rules"], [])

    def test_steering_json_and_markdown_precedence(self):
        path = rp.apply_rule_proposal(self.root, proposal())
        doc = read_json(path)
        doc.update(PRIORITY_CHAINS=["old"], FORBIDDEN_METHODOLOGIES=["old"], BACKLOG_PRIORITY_WEIGHTS={"old": 1})
        atomic_json(path, doc)
        (self.root / "steering.md").write_text('''# Steering
```json
{"rules":[{"rule_id":"report-search","enabled":false}]}
```
## PRIORITY_CHAINS
- energy
## FORBIDDEN_METHODOLOGIES
- fabricated proxy
## BACKLOG_PRIORITY_WEIGHTS
- energy: 4
''')
        cfg = rp.load_effective_rules(self.root)
        self.assertEqual(cfg["precedence"], "steering_overrides_declarative")
        self.assertEqual(cfg["PRIORITY_CHAINS"], ["energy"])
        self.assertEqual(cfg["BACKLOG_PRIORITY_WEIGHTS"], {"energy": 4})
        self.assertFalse(cfg["rules"][0]["enabled"])
        (self.root / "steering.md").write_text('PRIORITY_CHAINS: ["steel"]\nFORBIDDEN_METHODOLOGIES: []\nBACKLOG_PRIORITY_WEIGHTS: {"steel": 3}')
        self.assertEqual(rp.load_effective_rules(self.root)["PRIORITY_CHAINS"], ["steel"])

    def test_idempotent_apply_and_category_validation(self):
        path = rp.apply_rule_proposal(self.root, proposal())
        original = path.read_bytes()
        rp.apply_rule_proposal(self.root, proposal())
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(ValueError):
            rp.apply_rule_proposal(self.root, {**proposal(), "category": "mixed"})

    def test_extract_separate_recurring_categories_stable_samples(self):
        records = [{"demand_id": f"E-{i}", "rework_hotspots": [
            {"code": "retrieval-timeout", "requires_code_change": True}, {"reason": "boundary allocation mismatch"}],
            "parked_gaps": ["missing report"]} for i in (1, 2)]
        proposals = rp.extract_rule_proposals(records)
        self.assertEqual(proposals, rp.extract_rule_proposals(list(reversed(records))))
        self.assertEqual(len(proposals), 3)
        self.assertEqual({p["category"] for p in proposals}, set(rp.CATEGORIES))
        for p in proposals:
            self.assertEqual(len(p["trigger_samples"]), 2)
            self.assertEqual(p["review_status"], "pending_review")
            self.assertEqual("pitfall_issue_draft" in p, p["requires_code_change"])
        self.assertEqual(rp.extract_rule_proposals(records[:1]), [])

    def test_scan_and_requeue_both_statuses_with_adapter_and_rule_history(self):
        rp.apply_rule_proposal(self.root, proposal())
        directories = [self.write_parked("E-1"), self.write_parked("E-2", "deferred"), self.write_parked("E-3", domain="metals")]
        adapter = Mock(spec=DemandAdapter)
        adapter.get_demand.return_value = {"status": "blocked"}
        adapter.release_demand.side_effect = lambda did, **kw: {"demand_id": did, "status": "open"}
        dry = rp.requeue_matching_parked_cards(self.root, adapter=adapter, dry_run=True)
        self.assertEqual(len(dry["matched"]), 2)
        adapter.release_demand.assert_not_called()
        checks = read_json(directories[0] / "SUMMARY.json")["checks"]
        result = rp.requeue_matching_parked_cards(self.root, adapter=adapter)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["requeued"]), 2)
        for directory in directories[:2]:
            self.assertEqual(read_json(directory / "SUMMARY.json")["status"], "open")
            self.assertEqual(read_json(directory / "demand.json")["status"], "open")
            self.assertEqual(read_json(directory / "SUMMARY.json")["checks"], checks)
        # The same rule cannot repeatedly reopen a card parked again.
        atomic_json(directories[0] / "SUMMARY.json", summary("E-1"))
        self.assertEqual(rp.requeue_matching_parked_cards(self.root)["matched"], [])

    def test_steering_forbidden_and_active_board_guard(self):
        rp.apply_rule_proposal(self.root, proposal())
        self.write_parked("E-1", methodology="fabricated proxy")
        (self.root / "steering.md").write_text('FORBIDDEN_METHODOLOGIES: ["fabricated proxy"]')
        result = rp.requeue_matching_parked_cards(self.root)
        self.assertEqual(len(result["skipped"]), 1)
        self.assertEqual(result["requeued"], [])
        (self.root / "steering.md").write_text('FORBIDDEN_METHODOLOGIES: []')
        adapter = Mock(spec=DemandAdapter)
        adapter.get_demand.return_value = {"status": "claimed"}
        self.assertFalse(rp.requeue_matching_parked_cards(self.root, adapter=adapter)["ok"])
        adapter.release_demand.assert_not_called()

    def test_pending_write_and_adapter_failure_preserve_summary(self):
        rp.apply_rule_proposal(self.root, proposal())
        directory = self.write_parked("E-1", pending_reconcile=True)
        original = (directory / "SUMMARY.json").read_bytes()
        result = rp.requeue_matching_parked_cards(self.root)
        self.assertFalse(result["ok"])
        self.assertEqual((directory / "SUMMARY.json").read_bytes(), original)
        atomic_json(directory / "demand.json", {"demand_id": "E-1", "domain": "energy"})
        adapter = Mock(spec=DemandAdapter)
        adapter.get_demand.return_value = {"status": "blocked"}
        adapter.release_demand.return_value = {"status": "blocked"}
        self.assertFalse(rp.requeue_matching_parked_cards(self.root, adapter=adapter)["ok"])
        self.assertEqual((directory / "SUMMARY.json").read_bytes(), original)

    def test_real_file_adapter_and_provided_records_create_valid_summary(self):
        rp.apply_rule_proposal(self.root, proposal())
        path = self.root / "board.json"
        atomic_json(path, {"schema": BOARD_SCHEMA, "demands": [{"demand_id": "E-1", "title": "Steam",
            "status": "blocked", "domain": "energy", "reason_code": "missing open report"}]})
        adapter = FileDemandAdapter(path)
        result = rp.requeue_matching_parked_cards(self.root, adapter=adapter,
            parked_records=[{"demand_id": "E-1", "domain": "energy", "status": "deferred", "gap_reason": "missing open report"}])
        self.assertTrue(result["ok"], result)
        self.assertEqual(adapter.get_demand("E-1")["status"], "open")
        doc = read_json(self.root / "workspace/runs/E-1/SUMMARY.json")
        jsonschema.validate(doc, read_json(SCHEMA_ROOT / "summary.schema.json"))
        self.assertTrue(all(c == "not_run" for c in doc["checks"].values()))

    def test_priority_steering_reorders_requeue_and_real_gap_proposals(self):
        p = proposal()
        p["proposed_rule"]["scope_patterns"] = []
        rp.apply_rule_proposal(self.root, p)
        self.write_parked("E-1", domain="metals")
        self.write_parked("E-2", domain="energy")
        (self.root / "steering.md").write_text('BACKLOG_PRIORITY_WEIGHTS: {"energy": 10}')
        result = rp.requeue_matching_parked_cards(self.root, dry_run=True)
        self.assertEqual([i["demand_id"] for i in result["matched"]], ["E-2", "E-1"])
        samples = [{"demand_id": did, "missing_evidence": ["missing open report"]} for did in ("E-1", "E-2")]
        self.assertEqual(len(rp.extract_rule_proposals(samples)), 1)

    def test_requeue_recovers_partial_local_merge_without_second_board_release(self):
        rp.apply_rule_proposal(self.root, proposal())
        directory = self.write_parked("E-1")
        adapter = Mock(spec=DemandAdapter)
        adapter.get_demand.side_effect = [{"status": "blocked"}, {"status": "open"}]
        adapter.release_demand.return_value = {"status": "open"}
        def interrupted(path, payload):
            if Path(path).name == "demand.json":
                raise OSError("simulated crash after summary update")
            atomic_json(path, payload)
        with patch.object(rp, "atomic_json", side_effect=interrupted):
            result = rp.requeue_matching_parked_cards(self.root, adapter=adapter)
        self.assertFalse(result["ok"])
        self.assertFalse(read_json(directory / "rule-requeue.json")["local_state_updated"])
        result = rp.requeue_matching_parked_cards(self.root, adapter=adapter)
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["requeued"]), 1)
        self.assertEqual(adapter.release_demand.call_count, 1)
        self.assertTrue(read_json(directory / "rule-requeue.json")["local_state_updated"])


class WeeklyTests(TempRoot):
    def records(self):
        statuses = ["draft_for_review", "reviewing", "claimed", "parked_gap", "deferred", "submitted", "published", "blocked"]
        return [{"demand_id": f"E-{i}", "status": status, "claimed": True,
            "reviewed": i in (0, 1, 5, 6), "persisted_st0": i in (0, 5, 6),
            "returned_st0": i == 7, "source_links": [f"sources/E-{i}.pdf"],
            "evidence_links": [f"runs/E-{i}/evidence-notes.md"],
            "attempt_records": [{"attempt_id": 1, "pool": "codex-sub", "ok": True, "usage": {"input_tokens": 100, "output_tokens": 20}}]}
            for i, status in enumerate(statuses)]

    def test_exact_funnel_deterministic_spots_usage_and_payload(self):
        records = self.records()
        audits = [{"demand_id": "E-0", "verdict": "PASS"}, {"demand_id": "E-5", "verdict": "FAIL"}]
        kw = dict(week_label="2026-49", run_records=records + [deepcopy(records[0])], audit_reports=audits)
        result = wr.build_weekly_report(self.root, **kw)
        self.assertEqual(result["funnel"], {"claimed": 8, "reviewed": 4, "persisted_st0": 3,
            "audit_sampled": 2, "audit_passed": 1, "audit_failed": 1, "submitted_st20": 1,
            "published_st100": 1, "returned_st0": 1, "parked_gap": 1, "deferred": 1})
        self.assertEqual(result["token_usage"], {"input_tokens": 800, "output_tokens": 160})
        self.assertEqual(result["pool_stats"]["codex-sub"]["attempts"], 8)
        self.assertEqual(result["title"], "Autopilot Weekly 2026-49")
        self.assertEqual(len(result["spot_checks"]), 5)
        self.assertTrue(all(c["source_links"] and c["evidence_links"] for c in result["spot_checks"]))
        self.assertEqual(result["counts_llm_calls"], 0)
        self.assertEqual(result, wr.build_weekly_report(self.root, **{**kw, "run_records": list(reversed(kw["run_records"]))}))
        self.assertEqual(result["feishu_summary"]["msg_type"], "text")

    def test_usage_from_real_attempt_events_and_summary_count_not_double_counted(self):
        directory = self.run_dir()
        attempt = directory / "attempts/1"
        atomic_json(attempt / "status.json", {"pool": "gemini-ag", "ok": True, "usage": {"input_tokens": 999}})
        (attempt / "events.jsonl").write_text(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 123, "output_tokens": 12}}) + "\n")
        with patch.object(wr, "summarize_usage", wraps=wr.summarize_usage) as reused:
            report = wr.build_weekly_report(self.root, week_label="2026-49", run_records=[summary("E-1")], audit_reports=[])
            reused.assert_called_once()
        self.assertEqual(report["token_usage"]["input_tokens"], 123)
        self.assertEqual(report["pool_stats"]["gemini-ag"]["attempts"], 1)

    def test_redaction_fingerprint_dedup_and_each_kind_rate_limit(self):
        # Assemble synthetic patterns at runtime: no token or home-path literals in tracked text.
        token = "sk-" + "test" * 14
        home = "/" + "Users" + "/someone/private/file.pdf"
        records = []
        for i in range(8):
            records.append({"demand_id": f"E-{i}", "status": "claimed", "issues": [
                {"kind": kind, "title": f"fix-{i}", "detail": f"API_TOKEN={token} {home}", "api_key": token}
                for kind in wr.ISSUE_KINDS]})
        records.append(deepcopy(records[0]))
        report = wr.build_weekly_report(self.root, week_label="2026-49", run_records=records,
                    audit_reports=[], max_issues_per_kind=2)
        self.assertEqual(len(report["issue_drafts"]), 8)
        self.assertEqual(len({i["fingerprint"] for i in report["issue_drafts"]}), 8)
        self.assertEqual(set(report["issues_rate_limited"].values()), {6})
        rendered = json.dumps(report)
        self.assertNotIn(token, rendered)
        self.assertNotIn(home, rendered)
        self.assertIn("[REDACTED]", rendered)
        self.assertIn("[HOME_PATH]", rendered)

    def test_console_approval_and_split_rule_proposals(self):
        proposals = [{**proposal(category, pid="p-" + str(i)), "title": "proposal"} for i, category in enumerate(rp.CATEGORIES)]
        report = wr.build_weekly_report(self.root, week_label="2026-49", run_records=[], audit_reports=[],
            console_batches=[{"batch_id": "batch-a", "status": "pending_approval"},
                             {"batch_id": "batch-b", "approved": True}], rule_proposals=proposals)
        self.assertEqual(len(report["console_batches_awaiting_approval"]), 1)
        self.assertEqual(len(report["issue_drafts"]), 3)
        self.assertEqual({i["kind"] for i in report["issue_drafts"]}, {"needs-console", "needs-principle", "system-optimization"})
        self.assertTrue(all(len(v) == 1 for v in report["rule_proposals"].values()))

    def test_missing_audit_verdict_is_not_pass_and_empty_zero_limit(self):
        result = wr.build_weekly_report(self.root, week_label="2026-49", run_records=[],
                  audit_reports=[{"demand_id": "E-1", "verdict": "NOT_RUN"}], max_spot_checks=0, max_issues_per_kind=0)
        self.assertEqual(result["funnel"]["audit_sampled"], 1)
        self.assertEqual(result["funnel"]["audit_passed"], 0)
        self.assertEqual(result["spot_checks"], [])
        with self.assertRaises(ValueError):
            wr.build_weekly_report(self.root, week_label="invalid", run_records=[], audit_reports=[])

    def test_mechanism_dedup_and_multiline_private_key_redaction(self):
        private = "-----BEGIN " + "PRIVATE KEY-----\nsynthetic-sensitive-body\n-----END " + "PRIVATE KEY-----"
        records = [{"demand_id": f"E-{i}", "issues": [{"kind": "pitfall-or-gate-fix", "code": "same-gate",
            "title": "Fix the gate", "detail": f"sample {i}: {private}"}]} for i in range(2)]
        report = wr.build_weekly_report(self.root, week_label="2026-49", run_records=records, audit_reports=[])
        self.assertEqual(len(report["issue_drafts"]), 1)
        self.assertEqual(report["issue_drafts"][0]["trigger_samples"], ["E-0", "E-1"])
        self.assertNotIn("synthetic-sensitive-body", json.dumps(report))


class CommonSenseTests(TempRoot):
    def test_drafts_legacy_reuse_projection_and_canonical_field_map(self):
        dataset = db.build_dataset(process_spec())
        records = [{"state_code": state, "content": deepcopy(dataset), "checks": {"offline_gate": "fail"}} for state in (0, 100)]
        original = deepcopy(records)
        with patch.object(cs, "project_tidas_dataset", wraps=project_tidas_dataset) as reused:
            batch = cs.prepare_common_sense_batch(records)
            self.assertEqual(reused.call_count, 2)
        self.assertEqual(records, original)
        self.assertEqual(len(batch["requests"]), 2)
        self.assertEqual({c["state_code"] for c in batch["candidates"]}, {0, 100})
        self.assertTrue(batch["sidecar_only"])
        self.assertFalse(batch["mutates_deterministic_gate"])
        for request in batch["requests"]:
            self.assertEqual(request["method"], "POST")
            self.assertEqual(json.loads(json.dumps(request)), request)
            self.assertIn(">50%", request["body"]["messages"][0]["content"])
            for target in batch["field-map.json"][request["custom_id"]].values():
                pointer(dataset, target)

    def test_batch_result_errors_thresholds_counts_and_no_gate_mutation(self):
        finding = {"severity": "P1", "json_pointer": "/processDataSet/exchanges/exchange/0/meanAmount", "deviation_fraction": 0.6, "detail": "Material consumption differs by 60%."}
        rows = [{"custom_id": "cs-1", "response": {"status_code": 200, "body": {"choices": [{"message": {
            "content": json.dumps({"findings": [finding, {**finding, "severity": "P0"}, {**finding, "deviation_fraction": 0.5}]})}, "finish_reason": "stop"}]}},
            "checks": {"offline_gate": "fail"}, "verdict": "FAIL"},
            {"custom_id": "cs-error", "error": {"message": "failed"}},
            {"custom_id": "cs-bad", "findings": [{**finding, "json_pointer": "/projection/exchanges/0"}]}]
        original = deepcopy(rows)
        result = cs.summarize_common_sense_responses(rows + [deepcopy(rows[0])], output_path=self.root / "sidecar.json")
        self.assertEqual(rows, original)
        self.assertEqual(result["counts"], {"P0": 1, "P1": 1})
        self.assertEqual(len(result["errors"]), 2)
        self.assertFalse(result["mutates_deterministic_gate"])
        self.assertEqual(read_json(self.root / "sidecar.json"), result)
        self.assertNotIn("checks", result)

    def test_invalid_state_refusal_and_map_validation(self):
        with self.assertRaises(ValueError):
            cs.prepare_common_sense_batch([{"state_code": 20, "content": db.build_dataset(process_spec())}])
        row = {"custom_id": "cs-1", "findings": [{"severity": "P1", "json_pointer": "/processDataSet/invented", "deviation_fraction": 0.9, "detail": "finding"}], "field-map.json": {"/name": "/processDataSet/processInformation"}}
        self.assertFalse(cs.summarize_common_sense_responses([row])["ok"])

    def test_conflicting_responses_and_model_selection(self):
        doc = db.build_dataset(process_spec())
        result = cs.prepare_common_sense_batch([{"content": doc, "model": "model-a"}, {"content": doc, "model": "model-b"}])
        self.assertEqual(len(result["requests"]), 2)
        rows = [{"custom_id": "same", "findings": []}, {"custom_id": "same", "findings": [{"severity": "P0"}]}]
        report = cs.summarize_common_sense_responses(rows)
        self.assertEqual(report["findings"], [])
        self.assertEqual(len(report["errors"]), 1)


class LciaTests(TempRoot):
    def dataset(self):
        dataset = db.build_dataset(process_spec())
        dataset["processDataSet"]["exchanges"]["exchange"] += [
            {"@dataSetInternalID": str(i), "exchangeDirection": "Output", "meanAmount": str(amt), "unit": "kg", "flow_type": "Elementary flow",
             "referenceToFlowDataSet": {"@refObjectId": f"gas-{i}", "common:shortDescription": [{"@xml:lang": "en", "#text": name}]}}
            for i, name, amt in [(1, "CO2", 100), (2, "N2O", 1), (3, "uncharacterized gas", 1)]]
        return dataset

    def test_direct_total_coverage_insufficient_benchmark(self):
        dataset = self.dataset()
        before = deepcopy(dataset)
        report = ls.run_lcia_sanity_screen(dataset, peer_magnitudes=[10, 10])
        self.assertEqual(dataset, before)
        self.assertEqual(report["scope"], "direct_only")
        self.assertEqual(report["direct_total"], 373)
        self.assertEqual(report["matched_flows"], 2)
        self.assertEqual(report["total_elementary_flows"], 3)
        self.assertAlmostEqual(report["coverage_ratio"], 2 / 3)
        self.assertEqual(report["benchmark_status"], "insufficient_benchmark")
        self.assertFalse(report["mutates_deterministic_gate"])

    def test_outliers_sufficient_samples_both_directions_and_boundary(self):
        self.assertTrue(ls.run_lcia_sanity_screen(self.dataset(), peer_magnitudes=[10] * 5)["outlier"])
        self.assertTrue(ls.run_lcia_sanity_screen(self.dataset(), peer_magnitudes=[10000] * 5)["outlier"])
        self.assertFalse(ls.run_lcia_sanity_screen(self.dataset(), peer_magnitudes=[37.3] * 5)["outlier"])
        report = ls.run_lcia_sanity_screen(self.dataset(), peer_magnitudes=[373] * 5)
        self.assertEqual(report["median_ratio"], 1)

    def test_cf_override_unit_conversion_input_and_product_excluded(self):
        dataset = self.dataset()
        rows = dataset["processDataSet"]["exchanges"]["exchange"]
        rows[1]["unit"] = "g"
        rows += [{**deepcopy(rows[1]), "exchangeDirection": "Input"}, {**deepcopy(rows[1]), "flow_type": "Product flow"}]
        result = ls.run_lcia_sanity_screen(dataset, characterization_factors={"gas-1": {"factor": 2, "unit": "kg", "compartment": "air"}})
        self.assertAlmostEqual(result["direct_total"], 273.2)
        self.assertEqual(result["total_elementary_flows"], 3)
        rows[1]["unit"] = "m3"
        self.assertEqual(ls.run_lcia_sanity_screen(dataset)["matched_flows"], 1)

    def test_summary_non_destructive_merge_and_schema_failure_no_write(self):
        directory = self.run_dir()
        base, _ = build_summary_and_results(directory, demand_id="E-1", status="reviewing", checks={"offline_gate": "fail"})
        base["sidecars"] = {"other_screen": {"ok": True}}
        path = directory / "SUMMARY.json"
        atomic_json(path, base)
        result = ls.run_lcia_sanity_screen(self.dataset(), summary_path=path)
        merged = read_json(path)
        validate_summary(merged)
        jsonschema.validate(merged, read_json(SCHEMA_ROOT / "summary.schema.json"))
        self.assertEqual({k: v for k, v in merged.items() if k != "sidecars"}, {k: v for k, v in base.items() if k != "sidecars"})
        self.assertEqual(merged["sidecars"]["lcia_sanity"], result)
        self.assertEqual(merged["sidecars"]["other_screen"], {"ok": True})
        merged["checks"]["offline_gate"] = "invalid"
        atomic_json(path, merged)
        original = path.read_bytes()
        with self.assertRaises(jsonschema.ValidationError):
            ls.run_lcia_sanity_screen(self.dataset(), summary_path=path)
        self.assertEqual(path.read_bytes(), original)

    def test_empty_zero_peers_and_nonfinite_rejected(self):
        dataset = db.build_dataset(process_spec())
        result = ls.run_lcia_sanity_screen(dataset)
        self.assertEqual(result["coverage_ratio"], 0)
        self.assertEqual(ls.run_lcia_sanity_screen(dataset, peer_magnitudes=[0] * 5)["benchmark_status"], "zero_peer_median")
        with self.assertRaises(ValueError):
            ls.run_lcia_sanity_screen(dataset, peer_magnitudes=[float("nan")])

    def test_canonical_reference_aliases_without_flow_type_and_ghg_factors(self):
        doc = db.build_dataset(process_spec())
        doc["processDataSet"]["exchanges"]["exchange"] = [{"exchangeDirection": "Output", "meanAmount": "1", "unit": "kg",
            "referenceToFlowDataSet": {"common:shortDescription": [{"@xml:lang": "en", "#text": gas}]}}
            for gas in ("Carbon dioxide, fossil", "Methane, fossil", "Nitrous oxide", "Sulphur hexafluoride")]
        result = ls.run_lcia_sanity_screen(doc)
        self.assertEqual(result["matched_flows"], 4)
        self.assertEqual(result["coverage_ratio"], 1)
        self.assertEqual(result["direct_total"], 1 + 29.8 + 273 + 25200)


class BuilderTests(TempRoot):
    def test_deterministic_process_source_metadata_and_hygiene(self):
        for kind, spec in (("process", process_spec()), ("source", source_spec())):
            original = deepcopy(spec)
            with self.subTest(kind=kind):
                doc = db.build_dataset(spec, dataset_type=kind)
                self.assertEqual(doc, db.build_dataset(spec, dataset_type=kind))
                self.assertEqual(spec, original)
                result = db.verify_hygiene_equivalence(doc)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["warnings"], [])
                self.assertEqual(doc[kind + "DataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"], "01.01.000")
                _, mapping = project_tidas_dataset(doc)
                self.assertIn("/uuid", mapping)
        doc = db.build_dataset(process_spec())
        info = doc["processDataSet"]["processInformation"]
        self.assertEqual(info["geography"]["locationOfOperationSupplyOrProduction"]["@location"], "CN")
        self.assertEqual(info["time"]["common:referenceYear"], "2025")

    def test_mock_sdk_for_both_types_and_invalid_output(self):
        def runner(document, *, dataset_type):
            document[dataset_type + "DataSet"]["sdk_metadata"] = {"normalized": True}
            return document
        for kind, spec in (("process", process_spec()), ("source", source_spec())):
            mocked = Mock(side_effect=runner)
            doc = db.build_dataset(spec, dataset_type=kind, use_sdk=True, sdk_runner=mocked)
            mocked.assert_called_once()
            self.assertTrue(doc[kind + "DataSet"]["sdk_metadata"]["normalized"])
            self.assertTrue(db.verify_hygiene_equivalence(doc)["ok"])
            with self.assertRaises(ValueError):
                db.build_dataset(spec, dataset_type=kind, use_sdk=True, sdk_runner=lambda *a, **k: {})

    def test_hygiene_keeps_existing_version_language_and_length_rules(self):
        for change, expected in (("version", "non-canonical-initial-version"), ("language", "en-contains-chinese"), ("length", "exchange-general-comment-too-long")):
            doc = db.build_dataset(process_spec())
            if change == "version":
                doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.00.000"
            elif change == "language":
                node = doc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]
                node["#text"] = "中文"
            else:
                doc["processDataSet"]["exchanges"]["exchange"][0]["generalComment"] = [{"@xml:lang": "en", "#text": "x" * 501}]
            result = db.verify_hygiene_equivalence(doc)
            self.assertFalse(result["ok"])
            self.assertIn(expected, {i["code"] for i in result["blocking_issues"]})

    def test_source_waf_and_process_balance_warnings_reused(self):
        spec = source_spec()
        spec["citation"] = "Research (2025), diameter <5 mm."
        result = db.verify_hygiene_equivalence(db.build_dataset(spec, dataset_type="source"))
        self.assertTrue(result["ok"])
        self.assertIn("source-citation-waf-chars", {w["code"] for w in result["warnings"]})
        spec = process_spec()
        spec["exchanges"].append({"id": "1", "flow_uuid": UID, "name": {"en": "Hard coal", "zh": "煤炭"}, "amount": 1, "direction": "Input"})
        result = db.verify_hygiene_equivalence(db.build_dataset(spec))
        self.assertIn("carbon-reductant-without-direct-co2", {w["code"] for w in result["warnings"]})

    def test_malformed_specs_no_fabricated_references(self):
        for field, value in (("uuid", "bad"), ("version", "00.99.999"), ("name", {"en": "Steam"}), ("quantitativeReference", {"referenceToReferenceFlow": "999"})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                db.build_dataset({**process_spec(), field: value})
        self.assertFalse(db.verify_hygiene_equivalence({})["ok"])


class CliTests(TempRoot):
    def invoke(self, args):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(args)
        return code, json.loads(output.getvalue())

    def test_cli_all_commands_json_and_artifacts(self):
        src = self.root / "spec.json"
        atomic_json(src, process_spec())
        code, built = self.invoke(["build-dataset", str(src)])
        self.assertEqual(code, 0, built)
        atomic_json(src, built["dataset"])
        code, _ = self.invoke(["lcia-sanity", str(src)])
        self.assertEqual(code, 0)
        directory = self.run_dir()
        (directory / "evidence-notes.md").write_text("Evidence")
        self.assertEqual(self.invoke(["validate-anchors", str(directory), "--allow-fallback"])[0], 0)
        atomic_json(src, proposal())
        self.assertEqual(self.invoke(["apply-rule", str(src), "--root", str(self.root)])[0], 0)
        self.assertEqual(self.invoke(["requeue-parked", "--root", str(self.root), "--dry-run"])[0], 0)
        atomic_json(src, {"run_records": [], "audit_reports": []})
        self.assertEqual(self.invoke(["weekly-report", str(src), "--week", "2026-49", "--root", str(self.root), "--output", str(self.root / "report.json")])[0], 0)
        atomic_json(src, [{"state_code": 0, "content": built["dataset"]}])
        self.assertEqual(self.invoke(["common-sense", str(src), "--output-dir", str(self.root / "batch")])[0], 0)
        self.assertTrue((self.root / "batch/field-map.json").exists())
        request = json.loads((self.root / "batch/batch-input.jsonl").read_text().strip())
        self.assertEqual(request["url"], "/v1/chat/completions")
        atomic_json(src, [{"custom_id": request["custom_id"], "findings": []}])
        self.assertEqual(self.invoke(["common-sense", str(src), "--responses"])[0], 0)

    def test_cli_error_nonzero_json_and_output_file_receipt(self):
        code, result = self.invoke(["validate-anchors", str(self.root)])
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertIn("next_action", result)


if __name__ == "__main__":
    unittest.main()
