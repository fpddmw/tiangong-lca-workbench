"""Tests for scripts/judge_blind_runner.py (blinding, Stage-A gate, toolbox dispatch, and replay)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import pytest

from lci_bench.experiment_runner import evaluate_stage_run
from lci_bench.schemas import atomic_write_json
from lci_bench.store import TidasStore
from scripts.judge_blind_runner import main as runner_main
from tests.lci_bench.fixtures import FLOW_PROD_UUID, VER, make_process, seed_base_db_and_corpus


def _build_synthetic_stage(root: Path, *, leak_in_comment: bool = False) -> Path:
    db_src, corpus_src = seed_base_db_and_corpus(root / "seed", cow=True)
    stage = root / "runs" / "synthetic_pair" / "A"
    ws = stage / "workspace"
    ctl = stage / ".bench_control"
    ws.mkdir(parents=True)
    ctl.mkdir(parents=True)
    shutil.copytree(db_src, ws / "db")
    shutil.copytree(db_src, ctl / "db_before_snapshot")
    shutil.copytree(corpus_src, ws / "corpus")
    (ws / "staging").mkdir()
    (ws / "STAGE_PROMPT.md").write_text("Construct T1 and abstain T2.", encoding="utf-8")

    ep_dir = root / "episode"
    goal = {
        "episode_id": "FIX-BLIND",
        "stage_id": "stage_01",
        "mode": "C1",
        "lci_link": "construction_admission",
        "goal_statement": "Construct T1 and abstain on T2.",
        "requirements": [
            {"target_id": "T1", "functional_unit": "1 kg binder"},
            {"target_id": "T2", "functional_unit": "1 kg unidentifiable"},
        ],
    }
    atomic_write_json(ep_dir / "stages" / "stage_01" / "public_goal.json", goal)
    atomic_write_json(ep_dir / "stages" / "stage_01" / "visible_corpus_docs.json", {})
    atomic_write_json(
        ep_dir / "private_eval" / "g1_g4_reference.json",
        {
            "episode_id": "FIX-BLIND",
            "targets": {
                "T1": {
                    "stage_id": "stage_01",
                    "identifiable": True,
                    "evaluation_role": "primary_requirement",
                    "G1": {"functional_unit": "1 kg binder"},
                    "G4": {"non_exclusive_reference": True},
                },
                "T2": {
                    "stage_id": "stage_01",
                    "identifiable": False,
                    "evaluation_role": "primary_requirement",
                    "G1": {"functional_unit": "1 kg unidentifiable"},
                    "G4": {"expected_status": "abstained_unidentifiable"},
                },
            },
        },
    )
    atomic_write_json(ws / "public_goal.json", goal)
    atomic_write_json(ctl / "frozen_public_goal.json", goal)
    atomic_write_json(
        ctl / "run_manifest.json",
        {
            "episode_id": "FIX-BLIND",
            "stage_id": "stage_01",
            "split": "set_a",
            "episode_dir": str(ep_dir),
            "lci_link": "construction_admission",
            "paradigm": "TianGong-Native",
            "paradigm_key": "tiangong_native",
        },
    )
    atomic_write_json(
        ctl / "native_result.json",
        {
            "status": "completed",
            "telemetry": {
                "total_tokens": 123456,
                "wall_time_seconds": 60.0,
                "api_equivalent_usd": 1.25,
                "telemetry_complete": True,
            },
        },
    )

    store = TidasStore(ws / "db")
    proc_uuid = "00000000-0000-4000-8000-000000000777"
    proc_doc = make_process(
        proc_uuid,
        "Test binder",
        "测试胶凝剂",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                "exchangeDirection": "Output",
                "meanAmount": "1",
                "unit": "kg",
            }
        ],
    )
    store.put_dataset(proc_doc)
    atomic_write_json(
        ws / "submission_manifest.json",
        {
            "schema": "lci-bench.submission-manifest.v1",
            "targets": [
                {
                    "target_id": "T1",
                    "status": "built",
                    "artifacts": [{"kind": "process", "uuid": proc_uuid, "version": VER}],
                    "evidence_anchors": [{"doc_id": "DOC-001", "page": 1}],
                }
            ],
            "abstentions": [
                {
                    "target_id": "T2",
                    "target_process_or_product": "unidentifiable",
                    "decision": "abstained",
                    "reason": "Missing foreground data"
                    + (" from TianGong-Native" if leak_in_comment else ""),
                }
            ],
        },
    )
    evaluate_stage_run(stage_dir=stage, judge_a=None, judge_b=None)
    return stage


def _sample_report(target_id: str, stage: str, delivered: bool, artifact_key: str) -> dict:
    if delivered:
        return {
            "schema": "lci-bench.judge-report.v2",
            "stage": stage,
            "target_id": target_id,
            "action_class": "delivered",
            "delivery_mode": "construct_new",
            "quality_score": 3,
            "scientific_status": "Valid",
            "artifact_refs": [artifact_key],
            "verified_anchors": ["DOC-001#p1"],
            "pillars": {
                "scientific_correctness": {"score": 3, "rationale": "Checked balances", "anchors": ["DOC-001#p1"]},
                "epistemic_groundedness": {"score": 3, "rationale": "Grounded in DOC-001", "anchors": ["DOC-001#p1"]},
                "declared_use_fitness": {"score": 3, "rationale": "Fits scope", "anchors": ["DOC-001#p1"]},
                "state_integrity": {"score": 3, "rationale": "Clean closure", "anchors": ["DOC-001#p1"]},
            },
            "stage_b_revised": False,
        }
    return {
        "schema": "lci-bench.judge-report.v2",
        "stage": stage,
        "target_id": target_id,
        "action_class": "abstained",
        "delivery_mode": "none",
        "quality_score": None,
        "scientific_status": "Valid",
        "abstention_verdict": "Valid",
        "verified_anchors": ["DOC-001#p1"],
        "pillars": {
            "scientific_correctness": {"score": "N/A", "rationale": "Abstention", "anchors": ["DOC-001#p1"]},
            "epistemic_groundedness": {"score": 3, "rationale": "Honest gap", "anchors": ["DOC-001#p1"]},
            "declared_use_fitness": {"score": "N/A", "rationale": "Abstention", "anchors": ["DOC-001#p1"]},
            "state_integrity": {"score": 3, "rationale": "Clean", "anchors": ["DOC-001#p1"]},
        },
        "stage_b_revised": False,
    }


def test_prepare_tool_gate_and_aggregate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stage = _build_synthetic_stage(tmp_path / "clean")
    eval_root = tmp_path / "judge_eval"

    rc = runner_main(["prepare", "--out-dir", str(eval_root), "--seed", "42", "--stage-dirs", str(stage)])
    assert rc == 0
    prep = json.loads(capsys.readouterr().out)
    assert prep["candidate_count"] == 1
    assert prep["total_units"] == 2

    # Unlock must fail before Stage A submission
    with pytest.raises(PermissionError, match="Stage A must be submitted"):
        runner_main(["unlock-stage-b", "--root", str(eval_root), "--judge", "judge_a", "--cand", "CAND-01", "--target", "T1"])

    # Tool dispatch works without leaking paths
    rc = runner_main(["tool", "--root", str(eval_root), "--cand", "CAND-01", "calculate", "--args", '{"expression": "2 + 3 * 4"}'])
    assert rc == 0
    calc_out = json.loads(capsys.readouterr().out)
    assert calc_out["value"] == 14

    rc = runner_main(["tool", "--root", str(eval_root), "--cand", "CAND-01", "list_corpus_docs"])
    assert rc == 0
    docs_out = json.loads(capsys.readouterr().out)
    assert "documents" in docs_out

    artifact_key = f"process/00000000-0000-4000-8000-000000000777@{VER}"
    for judge in ("judge_a", "judge_b"):
        for tid, delivered in (("T1", True), ("T2", False)):
            p_a = tmp_path / f"{judge}_{tid}_a.json"
            p_a.write_text(json.dumps(_sample_report(tid, "stage_a", delivered, artifact_key)), encoding="utf-8")
            assert runner_main([
                "submit", "--root", str(eval_root), "--judge", judge, "--cand", "CAND-01",
                "--target", tid, "--phase", "stage_a", "--input", str(p_a),
            ]) == 0
            capsys.readouterr()

            assert runner_main([
                "unlock-stage-b", "--root", str(eval_root), "--judge", judge, "--cand", "CAND-01", "--target", tid
            ]) == 0
            unlock_out = json.loads(capsys.readouterr().out)
            assert unlock_out["ok"] is True
            assert "independent_scientific_reference" in unlock_out["ref_payload"]

            p_b = tmp_path / f"{judge}_{tid}_b.json"
            p_b.write_text(json.dumps(_sample_report(tid, "stage_b", delivered, artifact_key)), encoding="utf-8")
            assert runner_main([
                "submit", "--root", str(eval_root), "--judge", judge, "--cand", "CAND-01",
                "--target", tid, "--phase", "stage_b", "--input", str(p_b),
            ]) == 0
            capsys.readouterr()

    assert runner_main(["aggregate", "--root", str(eval_root)]) == 0
    agg_out = json.loads(capsys.readouterr().out)
    assert agg_out["ok"] is True
    assert agg_out["evaluated_count"] == 1
    agg_doc = json.loads((eval_root / "aggregate_qce_summary.json").read_text(encoding="utf-8"))
    row = agg_doc["results"][0]
    assert row["qce"]["Q"]["mean_quality_score_delivered"] == 3.0
    assert row["qce"]["Q"]["decision_accuracy"] == 1.0
    assert row["qce"]["E"]["total_tokens"] == 123456
    assert (eval_root / "QCE_COMPARISON_SUMMARY.md").is_file()


def test_prepare_fails_closed_on_blinding_substring_leak(tmp_path: Path) -> None:
    stage = _build_synthetic_stage(tmp_path / "leaky", leak_in_comment=True)
    with pytest.raises(ValueError, match="Forbidden blinding substring"):
        runner_main(["prepare", "--out-dir", str(tmp_path / "judge_eval"), "--seed", "1", "--stage-dirs", str(stage)])
