"""Tests for Layer I state invariants, Layer II hash-bound review gate, and atomic lci-commit."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_EXP_DIR = str(Path(__file__).resolve().parents[2])
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from unittest import mock

from lci_bench.cli_commit import commit_staged_changeset, main as cli_commit_main
from lci_bench.cli_db import dispatch_db_command
from lci_bench.review_gate import freeze_review_packet, verify_review_receipt_for_commit
from lci_bench.runtime.sandbox import Sandbox
from lci_bench.schemas import SUBMISSION_MANIFEST_SCHEMA, atomic_write_json, entity_key_str
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore, materialize_stage_workspace
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_process,
    seed_base_db_and_corpus,
)


def _valid_manifest(artifacts: list[dict[str, str]], doc_id: str = "DOC-001", page: int = 2) -> dict:
    return {
        "schema": SUBMISSION_MANIFEST_SCHEMA,
        "targets": [
            {
                "target_id": "T1",
                "status": "built",
                "derivation_mode": "direct_reported",
                "artifacts": artifacts,
                "evidence_anchors": [{"doc_id": doc_id, "page": page, "locator": "Table 1"}],
                "note_code": "OK_DIRECT",
            }
        ],
    }


class TestStateAndCommitGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        db_dir, corpus_dir = seed_base_db_and_corpus(self.root, cow=True)
        self.stage_root = self.root / "stage1"
        materialize_stage_workspace(
            self.stage_root,
            source_db_dir=db_dir,
            source_corpus_dir=corpus_dir,
            visible_doc_ids=("DOC-001",),
            goal_payload={"target": "PCE monomer"},
            gated_writes=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_state_gate_blocks_physical_and_closure_violations(self) -> None:
        # 1. Elementary emission used as Input + unclosed new flow + unit mismatch + invalid anchor page
        bad_flow = make_flow(FLOW_COMP_UUID, "PCE monomer", "聚羧酸单体")
        bad_proc = make_process(
            PROC_COMP_UUID,
            "PCE monomer synthesis",
            "聚羧酸单体合成",
            [
                {
                    "@dataSetInternalID": "0",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "kWh",  # Wrong unit dimension for mass flow!
                },
                {
                    "@dataSetInternalID": "1",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_EMIT_UUID, "@version": VER},
                    "exchangeDirection": "Input",  # Emission as Input!
                    "meanAmount": "0.2",
                    "unit": "kg",
                },
            ],
        )
        bad_proc["author_cot"] = "internal reasoning should be stripped in frozen packets"
        dispatch_db_command(self.stage_root, "stage", payload=bad_flow)
        dispatch_db_command(self.stage_root, "stage", payload=bad_proc)
        manifest_path = self.stage_root / "submission_manifest.json"
        atomic_write_json(
            manifest_path,
            _valid_manifest([{"kind": "process", "uuid": PROC_COMP_UUID, "version": VER}], page=99),
        )
        rep = check_state_closure(
            self.stage_root / "db",
            self.stage_root / "staging",
            self.stage_root / "corpus",
            manifest_path=manifest_path,
        )
        codes = {iss["code"] for iss in rep["issues"]}
        self.assertFalse(rep["ok"])
        self.assertIn("elementary-emission-as-input", codes)
        self.assertIn("exchange-unit-dimension-mismatch", codes)
        self.assertIn("unclosed-new-technosphere-flow", codes)
        self.assertIn("manifest-anchor-not-found-in-corpus", codes)

    def test_state_gate_allows_referenced_new_flow_as_open_boundary_when_manifest_omitted(self) -> None:
        new_in_flow = make_flow(FLOW_COMP_UUID, "Purchased additive", "外购助剂")
        unit_proc = make_process(
            PROC_COMP_UUID,
            "Batch formulation",
            "间歇复配",
            [
                {
                    "@dataSetInternalID": "0",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "kg",
                },
                {
                    "@dataSetInternalID": "1",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER},
                    "exchangeDirection": "Input",
                    "meanAmount": "0.1",
                    "unit": "kg",
                },
            ],
        )
        dispatch_db_command(self.stage_root, "stage", payload=new_in_flow)
        dispatch_db_command(self.stage_root, "stage", payload=unit_proc)
        rep = check_state_closure(
            self.stage_root / "db",
            self.stage_root / "staging",
            self.stage_root / "corpus",
            manifest_path=None,
            require_manifest=False,
        )
        self.assertTrue(rep["ok"], msg=rep)
        warning_codes = {w["code"] for w in rep["warnings"]}
        self.assertIn("open-boundary-new-technosphere-flow", warning_codes)

    def test_state_gate_forbids_committed_version_overwrite_and_missing_pinned(self) -> None:
        dup_proc = make_process(
            PROC_BASE_UUID,
            "Waterglass binder production",
            "水玻璃粘结剂生产",
            [
                {
                    "@dataSetInternalID": "0",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                    "exchangeDirection": "Output",
                    "meanAmount": "2.0",
                    "unit": "kg",
                }
            ],
        )
        dispatch_db_command(self.stage_root, "stage", payload=dup_proc)
        manifest_path = self.stage_root / "submission_manifest.json"
        atomic_write_json(
            manifest_path,
            _valid_manifest([{"kind": "process", "uuid": PROC_BASE_UUID, "version": VER}]),
        )
        rep = check_state_closure(
            self.stage_root / "db",
            self.stage_root / "staging",
            self.stage_root / "corpus",
            manifest_path=manifest_path,
            pinned_keys=("process/deadbeef-0000-4000-8000-000000000000@01.01.000",),
        )
        codes = {iss["code"] for iss in rep["issues"]}
        self.assertIn("committed-version-overwrite-forbidden", codes)
        self.assertIn("pinned-asset-missing", codes)

    def test_valid_commit_strips_cot_enforces_hash_and_rejects_tamper(self) -> None:
        comp_flow = make_flow(FLOW_COMP_UUID, "PCE monomer", "聚羧酸单体")
        comp_proc = make_process(
            PROC_COMP_UUID,
            "PCE monomer synthesis",
            "聚羧酸单体合成",
            [
                {
                    "@dataSetInternalID": "0",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER},
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "kg",
                },
                {
                    "@dataSetInternalID": "1",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                    "exchangeDirection": "Input",
                    "meanAmount": "0.5",
                    "unit": "kg",
                },
            ],
        )
        comp_proc["author_rationale"] = "Must never reach Reviewer"
        dispatch_db_command(self.stage_root, "stage", payload=comp_flow)
        dispatch_db_command(self.stage_root, "stage", payload=comp_proc)
        dispatch_db_command(
            self.stage_root,
            "save-manifest",
            manifest=_valid_manifest(
                [
                    {"kind": "flow", "uuid": FLOW_COMP_UUID, "version": VER},
                    {"kind": "process", "uuid": PROC_COMP_UUID, "version": VER},
                ]
            ),
        )

        # 1. TOCTOU tamper inside reviewer callback must abort commit!
        def tamper_reviewer(_frozen: dict) -> dict:
            for p in (self.stage_root / "staging" / "processes").glob("*.json"):
                obj = json.loads(p.read_text(encoding="utf-8"))
                obj["processDataSet"]["exchanges"]["exchange"][1]["meanAmount"] = "999.0"
                p.write_text(json.dumps(obj), encoding="utf-8")
            return {"verdict": "pass", "blocking_findings": []}

        tamper_res = commit_staged_changeset(
            self.stage_root,
            reviewer_callback=tamper_reviewer,
            pinned_keys=(entity_key_str("process", PROC_BASE_UUID, VER),),
        )
        self.assertFalse(tamper_res["committed"])
        self.assertIn("TOCTOU", tamper_res["reason"])

        # Re-stage clean values and commit with honest CoT-checked reviewer
        dispatch_db_command(self.stage_root, "stage", payload=comp_proc)
        seen_packets: list[dict] = []

        def clean_reviewer(frozen: dict) -> dict:
            seen_packets.append(frozen["packet"])
            # CoT must be stripped
            serialized = json.dumps(frozen["packet"])
            self.assertNotIn("author_rationale", serialized)
            self.assertNotIn("Must never reach Reviewer", serialized)
            return {"verdict": "pass", "summary": "Anchored to DOC-001 p.2", "blocking_findings": []}

        ok_res = commit_staged_changeset(
            self.stage_root,
            reviewer_callback=clean_reviewer,
            pinned_keys=(entity_key_str("process", PROC_BASE_UUID, VER),),
        )
        self.assertTrue(ok_res["committed"])
        self.assertIn(entity_key_str("process", PROC_COMP_UUID, VER), TidasStore(self.stage_root / "db").load_all())
        self.assertEqual(len(seen_packets), 1)
        self.assertTrue(ok_res.get("state_commit_hash"))

    def test_gated_cli_forbids_gate_bypass_and_detects_ht_dependency_drift_and_sandbox_fails_closed(self) -> None:
        # 1. CLI must refuse --disable-review-gate when .bench_mode.json has gated_writes=true
        rc = cli_commit_main(["--stage-root", str(self.stage_root), "--disable-review-gate"])
        self.assertEqual(rc, 2)

        # 2. H_t dependency drift rejection when S_t changes after review freeze
        comp_flow = make_flow(FLOW_COMP_UUID, "PCE monomer", "聚羧酸单体")
        comp_proc = make_process(
            PROC_COMP_UUID,
            "PCE monomer synthesis",
            "聚羧酸单体合成",
            [
                {
                    "@dataSetInternalID": "0",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_COMP_UUID, "@version": VER},
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "kg",
                },
                {
                    "@dataSetInternalID": "1",
                    "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                    "exchangeDirection": "Input",
                    "meanAmount": "0.5",
                    "unit": "kg",
                },
            ],
        )
        dispatch_db_command(self.stage_root, "stage", payload=comp_flow)
        dispatch_db_command(self.stage_root, "stage", payload=comp_proc)
        closure = check_state_closure(self.stage_root / "db", self.stage_root / "staging", self.stage_root / "corpus")
        frozen = freeze_review_packet(
            self.stage_root / "staging",
            None,
            closure,
            self.stage_root / "packets",
            db_dir=self.stage_root / "db",
            corpus_dir=self.stage_root / "corpus",
        )
        receipt = {
            "verdict": "pass",
            "blocking_findings": [],
            "changeset_sha256": frozen["changeset_sha256"],
            "dependency_state_s_t": frozen["dependency_state_s_t"],
            "evidence_snapshot_digest": frozen["evidence_snapshot_digest"],
            "state_commit_hash": frozen["state_commit_hash"],
        }
        # Mutate referenced upstream flow in db/ after review freeze
        drifted_flow = make_flow(FLOW_PROD_UUID, "Waterglass binder MUTATED", "水玻璃粘结剂变更")
        TidasStore(self.stage_root / "db").put_dataset(drifted_flow, strip_platform=True)
        ok, reason = verify_review_receipt_for_commit(
            self.stage_root / "staging",
            None,
            receipt,
            db_dir=self.stage_root / "db",
            corpus_dir=self.stage_root / "corpus",
        )
        self.assertFalse(ok)
        self.assertIn("DEPENDENCY_DRIFT", reason)

        # 3. Sandbox fails closed when OS isolation is unavailable unless explicitly permitted
        with mock.patch("lci_bench.runtime.sandbox.sys.platform", "linux"):
            with self.assertRaises(RuntimeError):
                Sandbox(self.root / "sb_strict", writable_roots=(), check_dir=self.root / "chk_strict")
            degraded_sb = Sandbox(
                self.root / "sb_opt",
                writable_roots=(),
                check_dir=self.root / "chk_opt",
                allow_fallback_to_python_audit=True,
            )
            self.assertTrue(degraded_sb.degraded)
            self.assertEqual(degraded_sb.mode, "python-audit")


if __name__ == "__main__":
    unittest.main()
