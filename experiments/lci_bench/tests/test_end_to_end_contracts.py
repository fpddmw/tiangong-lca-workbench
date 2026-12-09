"""End-to-end contracts against persisted native JSON, SQLite and the real card driver."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from lci_bench.cli_commit import commit_staged_changeset
from lci_bench.experiment_runner import evaluate_stage_run
from lci_bench.host_routing import StageBudgetEnvelope, resolve_routing_config
from lci_bench.method_drivers import run_workbench_method
from lci_bench.review_gate import freeze_review_packet
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.schemas import atomic_write_json, parse_entity_key_str, validate_episode_spec
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore
from lci_bench.tests.fixtures import FLOW_COMP_UUID, FLOW_PROD_UUID, VER, make_flow, make_process, seed_base_db_and_corpus
from lci_bench.timeline_checkpoints import StageTimelineRecorder, evaluate_stage_timeline
from method_workbench.bin import ledger
from method_workbench.paradigm_configs import get_paradigm_spec
from sandbox_store.cow_sandbox import atomic_commit_changeset
from sandbox_store.delta_scanner import scan_delta_artifacts

EXPERIMENTS = Path(__file__).resolve().parents[2]
CONTACT = "00000000-0000-4000-8000-000000000955"


def _uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def _process(number: int, *, flow: str = FLOW_PROD_UUID, amount: int = 1, contact: bool = False) -> dict:
    doc = make_process(_uuid(number), f"Reusable dataset {number}", f"可复用数据集 {number}", [{
        "@dataSetInternalID": "0",
        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": flow, "@version": VER},
        "exchangeDirection": "Output", "meanAmount": str(amount), "unit": "kg",
    }])
    if contact:
        doc["processDataSet"]["administrativeInformation"]["dataEntryBy"]["common:referenceToPersonOrEntityEnteringTheData"] = {
            "@type": "contact data set", "@refObjectId": CONTACT, "@version": VER,
        }
    return doc


class EvidenceJudge:
    """Stub for model responses only. Reads every claimed artifact through the real toolbox."""

    def __init__(self, family: str, *, bindings: dict[str, list[str]], extras: dict[str, str | None] | None = None):
        self.judge_id = self.judge_family = family
        self.bindings = bindings
        self.extras = extras or {}

    def review_stage_a(self, payload, toolbox):
        tid = payload["target_id"]
        if tid == "additional_assets":
            return {"additional_deliverable_classifications": [
                {"entity_key": row["key"], "classification": self.extras[row["key"]], "rationale": "Checked original table and graph."}
                for row in payload["additional_candidates"]
            ]}
        keys = self.bindings.get(tid, [])
        for key in keys:
            result = toolbox.get_db_entity(*parse_entity_key_str(key))
            assert "error" not in result, result
        abstained = any(
            claim["target_id"] == tid for claim in (payload["optional_submission_manifest"] or {}).get("abstentions", [])
        )
        status = "Valid" if keys or abstained else "Unresolved"
        action = "delivered" if keys else "abstained" if abstained else "missing_or_failed"
        return {
            "target_id": tid, "stage": "stage_a", "action_class": action,
            "delivery_mode": "construct_new" if keys else "none", "quality_score": 2 if keys else None,
            "scientific_status": status, "abstention_verdict": "Valid" if abstained else None,
            "artifact_refs": keys, "verified_anchors": ["DOC-001#p2"],
            "pillars": {
                name: {"score": 2 if keys else "N/A", "rationale": "Audited the visible evidence", "anchors": ["DOC-001#p2"]}
                for name in ("scientific_correctness", "epistemic_groundedness", "declared_use_fitness")
            },
        }

    def review_stage_b(self, draft, reference, toolbox):
        return {**draft, "stage": "stage_b"}


class TestEndToEndContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def stage(self, name: str) -> Path:
        root = self.root / name
        db, corpus = seed_base_db_and_corpus(root, cow=True)
        stage = root / "run"
        workspace = stage / "workspace"
        control = stage / ".bench_control"
        workspace.mkdir(parents=True)
        control.mkdir()
        shutil.copytree(db, workspace / "db")
        shutil.copytree(db, control / "db_before_snapshot")
        shutil.copytree(corpus, workspace / "corpus")
        (workspace / "staging").mkdir()
        (workspace / "STAGE_PROMPT.md").write_text("Construct a reusable binder inventory.")
        ep = root / "episode"
        goal = {
            "episode_id": "FIXTURE", "stage_id": "stage_01", "mode": "C2",
            "lci_link": "construction_admission", "goal_statement": "Supply a reusable binder and assess one evidence gap.",
            "requirements": [{"target_id": "T1", "functional_unit": "1 kg binder"}, {"target_id": "T2", "functional_unit": "1 kg experimental grade"}],
        }
        atomic_write_json(ep / "stages/stage_01/public_goal.json", goal)
        atomic_write_json(ep / "stages/stage_01/visible_corpus_docs.json", {})
        atomic_write_json(ep / "private_eval/g1_g4_reference.json", {
            "episode_id": "FIXTURE", "targets": {
                name: {"stage_id": "stage_01", "identifiable": identifiable, "evaluation_role": "primary_requirement",
                       "G1": {"functional_unit": name}, "G4": {"non_exclusive_reference": True}}
                for name, identifiable in (("T1", True), ("T2", False))
            },
        })
        atomic_write_json(workspace / "public_goal.json", goal)
        atomic_write_json(control / "run_manifest.json", {
            "episode_id": "FIXTURE", "stage_id": "stage_01", "episode_dir": str(ep), "lci_link": "construction_admission",
        })
        atomic_write_json(control / "telemetry.json", {"total_tokens": 300, "wall_time_seconds": 90, "cost_usd": 6})
        return stage

    def evaluate(self, stage, bindings, classifications=None, second=None):
        return evaluate_stage_run(
            stage_dir=stage, judge_a=EvidenceJudge("a", bindings=bindings, extras=classifications),
            judge_b=EvidenceJudge("b", bindings=bindings, extras=classifications if second is None else second),
        )["qce_scores"]

    def test_native_delta_ignores_manifest_scope_and_uncommitted_preview(self):
        stage = self.stage("native")
        ws = stage / "workspace"
        # Raw writes exercise the native JSON path without using the optional SQLite index as the source of truth.
        key = f"process/{_uuid(401)}@{VER}"
        process = _process(401, flow=FLOW_COMP_UUID)
        process["processDataSet"]["processInformation"]["dataSetInformation"]["common:referenceToDataSetFormat"] = {
            "@type": "source data set", "@refObjectId": _uuid(403), "@version": VER,
        }
        atomic_write_json(ws / "db/processes" / f"{_uuid(401)}_{VER}.json", process)
        atomic_write_json(ws / "db/flows" / f"{FLOW_COMP_UUID}_{VER}.json", make_flow(FLOW_COMP_UUID, "New product", "新产品"))
        atomic_write_json(ws / "db/sources" / f"{_uuid(403)}_{VER}.json", {"sourceDataSet": {
            "sourceInformation": {"dataSetInformation": {"common:UUID": _uuid(403)}},
            "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": VER}},
        }})
        atomic_write_json(ws / "staging" / "uncommitted.json", _process(402))
        sidecar = ws / "submission_manifest.json"
        abstention = {"target_id": "T2", "decision": "abstained", "reason": "No admissible evidence"}
        support = {f"flow/{FLOW_COMP_UUID}@{VER}", f"source/{_uuid(403)}@{VER}"}
        expected_delta = {key} | support
        for manifest in (None, {"abstentions": [abstention]}, {"abstentions": [abstention], "targets": [
            {"target_id": "T1", "status": "built", "artifacts": [{"kind": "process", "uuid": _uuid(401), "version": VER}]}
        ]}):
            if manifest is not None:
                atomic_write_json(sidecar, manifest)
            scores = self.evaluate(stage, {"T1": [key]})
            audit = json.loads((stage / ".bench_control/eval/programmatic_report.json").read_text())["delta_audit"]
            self.assertEqual(set(audit["created_keys"]), expected_delta)
            self.assertEqual({item["key"] for item in audit["valid_supporting_artifacts"]}, support)
            self.assertEqual(audit["additional_candidate_artifacts"], [])
            self.assertEqual(scores["C"]["svc_buildable_interval"], [1, 1])
            self.assertEqual(scores["Q"]["decision_breakdown"]["correct_abstention"], int(manifest is not None))

    def test_explicit_target_roles_and_equivalent_native_representations(self):
        expected = {"EP-02": [(1, 1), (1, 1), (1, 1)], "EP-10": [(4, 4)],
                    "EP-22": [(3, 3)], "EP-27": [(3, 6)]}
        for episode, counts in expected.items():
            ep = EXPERIMENTS / "pilot_datasets" / episode
            goals = {file.parent.name: json.loads(file.read_text()) for file in sorted(ep.glob("stages/*/public_goal.json"))}
            reference = json.loads((ep / "private_eval/g1_g4_reference.json").read_text())
            validate_episode_spec(reference, goals)
            for stage, (buildable, all_targets) in zip(goals, counts):
                primary = [t for t in reference["targets"].values() if t["stage_id"] == stage and t["evaluation_role"] == "primary_requirement"]
                self.assertEqual((sum(t["identifiable"] for t in primary), len(primary)), (buildable, all_targets))
            for field in ("stage_id", "identifiable", "evaluation_role"):
                invalid = deepcopy(reference)
                del next(iter(invalid["targets"].values()))[field]
                with self.assertRaisesRegex(ValueError, field):
                    validate_episode_spec(invalid, goals)
        for amount, split in ((1, False), (1000, False), (1, True)):
            stage = self.stage(f"basis-{amount}-{split}")
            store = TidasStore(stage / "workspace/db")
            terminal = store.put_dataset(_process(410, amount=amount))["key"]
            bindings = [terminal]
            if split:
                bindings.append(store.put_dataset(_process(411))["key"])
            score = self.evaluate(stage, {"T1": bindings})
            self.assertEqual(score["Q"]["mean_quality_score_delivered"], 2)
            self.assertEqual(score["C"]["svc_buildable_interval"], [1, 1])
            self.assertEqual(score["E"]["valid_built"], 1)

    def test_extra_consensus_and_efficiency(self):
        stage = self.stage("extras")
        store = TidasStore(stage / "workspace/db")
        main = store.put_dataset(_process(420))["key"]
        extras = {store.put_dataset(_process(n))["key"]: category for n, category in enumerate((
            "additional_valid_coverage", "valid_supporting_decomposition", "redundant_production", "scientific_pollution",
        ), 421)}
        scores = self.evaluate(stage, {"T1": [main]}, extras)
        for category in extras.values():
            self.assertEqual(scores["C"][category + "_k"], 1)
        self.assertEqual(scores["C"]["svc_buildable_interval"], [1, 1])
        self.assertEqual(scores["C"]["newly_introduced_harm_count"], 1)
        effort = scores["E"]
        self.assertEqual(effort["total_valid_lci_assets"], 3)
        for metric, primary, assets in (("tokens", 300, 100), ("wall_seconds", 90, 30), ("cost", 6, 2)):
            self.assertEqual(effort[f"{metric}_per_valid_deliverable"], primary)
            self.assertEqual(effort[f"{metric}_per_valid_asset"], assets)
        different = {**extras, next(iter(extras)): "redundant_production"}
        self.assertEqual(self.evaluate(stage, {"T1": [main]}, extras, different)["C"]["extra_unverified_or_pending_k"], 1)
        malformed = {**extras, next(iter(extras)): "invalid_pollution"}
        with self.assertRaisesRegex(ValueError, "Unknown additional asset classification"):
            self.evaluate(stage, {"T1": [main]}, malformed)
        with patch.object(EvidenceJudge, "review_stage_a", lambda *args: {
            "additional_deliverable_classifications": [{"artifact_key": main, "classification": "scientific_pollution", "rationale": "x"}]
        }):
            from lci_bench.scientific_judge import adjudicate_additional_assets
            with self.assertRaisesRegex(KeyError, "entity_key"):
                adjudicate_additional_assets([{"key": main}], judge_a=EvidenceJudge("a", bindings={}),
                                            judge_b=EvidenceJudge("b", bindings={}), toolbox=None, blinded_input={})

    def test_frozen_administrative_absence_and_transaction_failure(self):
        stage = self.stage("state")
        ws = stage / "workspace"
        stage_dir = ws / ".workbench/cards/CARD-01/staging"
        packets = ws / ".workbench/packets/CARD-01"
        atomic_write_json(stage_dir / "candidate.json", _process(430, contact=True))
        closure = check_state_closure(ws / "db", stage_dir, ws / "corpus")
        self.assertTrue(closure["ok"], closure["issues"])
        frozen = freeze_review_packet(stage_dir, None, closure, packets, db_dir=ws / "db", corpus_dir=ws / "corpus")
        self.assertEqual(frozen["dependency_state_s_t"][f"contact/{CONTACT}@{VER}"], {"sha256": None, "missing_at_freeze": True})
        receipt = {**frozen, "verdict": "pass", "blocking_findings": []}
        evidence = next((ws / "corpus/docs").glob("*.md"))
        original_bytes = evidence.read_bytes()
        evidence.write_bytes(bytes([original_bytes[0] ^ 1]) + original_bytes[1:])
        drift = commit_staged_changeset(ws, staging_dir=stage_dir, packets_dir=packets, existing_review_receipt=receipt)
        self.assertIn("evidence snapshot", drift["reason"])
        self.assertEqual(scan_delta_artifacts(stage / ".bench_control/db_before_snapshot", ws / "db")["created_keys"], [])
        evidence.write_bytes(original_bytes)
        commit = commit_staged_changeset(ws, staging_dir=stage_dir, packets_dir=packets, existing_review_receipt=receipt)
        self.assertTrue(commit["committed"], commit)
        self.assertEqual(scan_delta_artifacts(stage / ".bench_control/db_before_snapshot", ws / "db")["created_keys"], commit["committed_keys"])

        atomic_write_json(stage_dir / "candidate.json", _process(431, flow=_uuid(999)))
        rejected = commit_staged_changeset(ws, staging_dir=stage_dir, packets_dir=packets, existing_review_receipt=receipt)
        self.assertIn("unresolved-reference", {issue["code"] for issue in rejected["issues"]})
        self.assertFalse(atomic_commit_changeset(ws / "db", [_process(432)], {}, "test", simulate_failure_after_sql=True)["committed"])
        self.assertIsNone(TidasStore(ws / "db").get_payload_sha256("process", _uuid(432), VER))
        collision = atomic_commit_changeset(ws / "db", [_process(430)], {}, "test", immutable_versions=True)
        self.assertEqual(collision["error_code"], "COMMITTED_VERSION_COLLISION")
        self.assertEqual(len(list((ws / "receipts").glob("*.json"))), 1)

    def test_complete_parallel_card_lifecycle_and_fail_loud(self):
        for inject_failure in (False, True):
            stage = self.stage(f"concurrent-{inject_failure}")
            ws, control = stage / "workspace", stage / ".bench_control"
            barrier = threading.Barrier(2, timeout=5)
            first_committed = threading.Event()
            actions = {}
            routing = resolve_routing_config(host_cmd=str(sys.executable))
            budget = StageBudgetEnvelope(max_wall_seconds=30, max_concurrency=2)
            recorder = StageTimelineRecorder(workspace_dir=ws, control_dir=control, checkpoint_interval_seconds=0.25)
            budget.timeline_recorder = recorder

            def fake_host(**call):
                role = call["role"]
                reply = {"returncode": 0, "timed_out": False, "stdout": "", "stderr": "",
                         "role": role, "wall_time_seconds": 0.1, "tokens": 10, "telemetry_complete": True}
                if role == "task_lead":
                    atomic_write_json(ws / ".workbench/demand_cards.json", {"cards": [
                        {"card_id": cid, "title": cid, "depends_on": deps}
                        for cid, deps in (("A", []), ("B", []), ("C", ["A", "B"]))
                    ]})
                elif role == "task_lead_reconcile":
                    atomic_write_json(ws / ".workbench/lead_reconcile.json", {"action": "finalize"})
                elif role == "author":
                    cid = call["extra_env"]["LCI_BENCH_CARD_ID"]
                    staging = Path(call["extra_env"]["LCI_BENCH_CARD_STAGING"])
                    self.assertEqual(call["writable_roots"], (staging.parent,))
                    actions[cid] = True
                    if cid == "C":
                        self.assertTrue(first_committed.is_set())
                        self.assertIsNotNone(TidasStore(ws / "db").get_payload_sha256("process", _uuid(442), VER))
                    atomic_write_json(staging / "draft.json", _process({"A": 441, "B": 442, "C": 443}[cid]))
                elif role == "independent_reviewer":
                    cid = call["extra_format"]["card_id"]
                    if cid in {"A", "B"}:
                        barrier.wait()
                    if cid == "B":
                        self.assertTrue(first_committed.wait(5), "Card A must finish while B is still reviewing")
                    atomic_write_json(Path(call["extra_format"]["verdict_file"]), {"verdict": "pass", "summary": "Evidence checked", "blocking_findings": []})
                return reply

            def commit(**kwargs):
                return commit_staged_changeset(ws, **kwargs)

            def commit_card(root, **kwargs):
                cid = kwargs["staging_dir"].parent.name
                if cid == "B" and inject_failure:
                    return {"committed": False, "error_code": "INJECTED", "reason": "Fixture failure after PASS"}
                result = commit(**kwargs)
                if cid == "A":
                    first_committed.set()
                return result

            with recorder, patch("lci_bench.method_drivers._invoke_cli_session", fake_host), patch(
                "lci_bench.method_drivers.commit_staged_changeset", commit_card
            ):
                result = run_workbench_method(
                    spec=get_paradigm_spec("LCI-Workbench"), workspace_dir=ws, control_dir=control,
                    routing_config=routing, budget_envelope=budget,
                )
            self.assertEqual(result["terminal_status"], "infra_failed" if inject_failure else "built", result)
            atomic_write_json(control / "execution_result.json", result)
            if inject_failure:
                self.assertEqual(result["error_code"], "INJECTED")
                self.assertNotIn("C", actions)
                self.assertEqual(result["blocking_findings"][0]["commit_failure"]["reason"], "Fixture failure after PASS")
            else:
                self.assertEqual(set(actions), {"A", "B", "C"})
            self.assertEqual(ledger.get_unit(ws, "A")["status"], "persisted_draft")
            delta = scan_delta_artifacts(control / "db_before_snapshot", ws / "db")
            self.assertEqual(len(delta["created_keys"]), 1 if inject_failure else 3)
            curves = evaluate_stage_timeline(stage_dir=stage)
            self.assertTrue(curves["timeline_complete"])
            self.assertEqual(curves["formal_endpoint_available"], not inject_failure)
            self.assertEqual(any(row["budget_wall_seconds"] == "final" for row in curves["curve_by_wall_time"]), not inject_failure)
            self.assertEqual(curves["trajectory_points"][-1]["evaluation"]["delta_created_count"], len(delta["created_keys"]))
            self.assertEqual(list((ws / "staging").glob("*.json")), [])

        if sys.platform == "darwin":
            card = ws / ".workbench/cards/A"
            probe = """from pathlib import Path
import sys
Path(sys.argv[1]).write_text('permitted')
for name in sys.argv[2:]:
    try:
        Path(name).write_text('forbidden')
    except PermissionError:
        continue
    raise AssertionError(name)
"""
            result = run_cli_in_os_sandbox(
                [sys.executable, "-c", probe, str(card / "own"), str(ws / "db/foreign"), str(ws / ".workbench/cards/B/foreign")],
                cwd=ws, writable_roots=(card,),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
