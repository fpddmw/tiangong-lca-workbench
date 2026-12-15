"""Phase 1 Track 2C unit & integration tests: Layer 2 mounting, unified contracts, isolation & symmetric errors."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.clean_intake import (
    build_raw_commission,
    materialize_clean_sample_workspace,
    verify_author_workspace_clean,
)
from lci_bench.cli_db import dispatch_db_command
from lci_bench.experiment_runner import prepare_stage_run
from lci_bench.method_drivers import _HOST_ONLY_LCI_MODULES
from lci_bench.official_cli import (
    CLI_VERSION,
    NODE_BIN,
    NODE_TOOLCHAIN,
    TOOLCHAIN,
    mount_node_runtime,
    mount_official_cli,
)
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.schemas import (
    SUBMISSION_MANIFEST_SCHEMA,
    SUBMISSION_MANIFEST_SCHEMA_V2,
    TARGET_ACTIONS,
    validate_submission_manifest,
)
from lci_bench.work_orders import collect_local, digest, make_order, public_instructions, receipt_matches
from lci_bench.workspace_assets import asset_digests, mount_assets, verify_assets
from scripts.phase1_verify_harness import run_phase1_verification
from scripts.preflight_workspace import preflight
from tests.lci_bench.fixtures import (
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_process,
    seed_base_db_and_corpus,
)


def test_split_node_runtime_and_official_cli(tmp_path: Path) -> None:
    assert CLI_VERSION == "0.4.6"
    ws = tmp_path / "ws"
    ws.mkdir()

    node_path = mount_node_runtime(ws, REPO_ROOT)
    assert node_path == ws / NODE_TOOLCHAIN / NODE_BIN
    assert node_path.is_file() and not node_path.is_symlink()
    assert os.access(node_path, os.X_OK)
    assert not (ws / TOOLCHAIN).exists()

    ver = subprocess.check_output([str(node_path), "--version"], text=True).strip()
    assert ver.startswith("v24.")

    mount_official_cli(ws, REPO_ROOT)
    assert (ws / TOOLCHAIN / NODE_BIN).is_file()
    assert (ws / TOOLCHAIN / "node_modules/@tiangong-lca/cli/package.json").is_file()


def test_paradigm_capabilities_layer2_vs_layer3() -> None:
    gen = get_paradigm_spec("Generic-Native").workspace_capabilities
    assert gen == {
        "mount_workspace_cli": True,
        "mount_tiangong_tools": False,
        "mount_tiangong_skills": False,
        "mount_skill_references": False,
        "mount_scientific_feedback": False,
    }

    tg = get_paradigm_spec("TianGong-Native").workspace_capabilities
    assert tg == {
        "mount_workspace_cli": True,
        "mount_tiangong_tools": True,
        "mount_tiangong_skills": True,
        "mount_skill_references": True,
        "mount_scientific_feedback": True,
    }

    noop = get_paradigm_spec("NoOp").workspace_capabilities
    assert all(v is False for v in noop.values())

    for profile in (
        "TianGong-Tool-Only",
        "TianGong-Native-Stock",
        "TianGong-Native-NoScientificFeedback",
        "TianGong-Native-Audit",
    ):
        assert get_paradigm_spec(profile).workspace_capabilities["mount_workspace_cli"] is True

    digests = asset_digests()
    assert verify_assets() == digests
    assert "tools/workspace/src/cli.ts" in digests
    assert "tools/ts/src/cli.ts" in digests
    assert "tools/skill_cli/run-cli.mjs" in digests
    assert ".control/policy.json" in digests
    assert "schemas/review-verdict.schema.json" in digests
    assert "schemas/tidas/tidas_processes.json" in digests
    assert len([k for k in digests if k.startswith("schemas/tidas/")]) == 18
    assert "docs/neutral/DATABASE_OBJECTS_AND_FIELDS.md" in digests
    assert "docs/neutral/WORKSPACE_CLI_AND_FORMAT.md" in digests
    assert "docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md" in digests


def test_unified_submission_manifest_v2_and_v1_validation() -> None:
    assert TARGET_ACTIONS == frozenset({"supply", "reuse", "limited", "decline", "report"})
    proc_key = f"process/{PROC_COMP_UUID}@{VER}"
    src_uuid = "11111111-2222-4333-8444-555555555504"
    sha_ok = "a" * 64

    v2_doc = {
        "schema": SUBMISSION_MANIFEST_SCHEMA_V2,
        "targets": [
            {
                "target_id": "T-01",
                "action": "supply",
                "reason": "Constructed from primary mass balance.",
                "limitations": [],
                "entity_keys": [proc_key],
                "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
                "quantities": {"main_output": {"value": 1.0, "unit": "kg"}},
            },
            {
                "target_id": "T-02",
                "action": "limited",
                "reason": "Gate-to-gate scope only.",
                "limitations": ["Excludes downstream transport."],
                "entity_keys": [proc_key],
                "evidence_anchors": [{"doc_id": "DOC-002", "locator": "Sheet1!B4"}],
            },
        ],
        "exchange_anchors": [
            {
                "process_key": proc_key,
                "exchange_id": "0",
                "source_uuid": src_uuid,
                "source_version": VER,
                "source_relpath": "evidence/files/report.pdf",
                "source_sha256": sha_ok,
            }
        ],
    }
    assert validate_submission_manifest(v2_doc) == []

    # v1 backward compatibility
    v1_doc = {
        "schema": SUBMISSION_MANIFEST_SCHEMA,
        "targets": [{"target_id": "T-01", "status": "built"}],
    }
    assert validate_submission_manifest(v1_doc) == []
    assert validate_submission_manifest({"abstentions": []}) == []

    # Reject missing/empty limitations when action == "limited"
    bad_limited = {
        "schema": SUBMISSION_MANIFEST_SCHEMA_V2,
        "targets": [{"target_id": "T-LIM", "action": "limited", "limitations": []}],
    }
    assert any("limitations" in err for err in validate_submission_manifest(bad_limited))

    # Reject unknown schema & bad action
    assert validate_submission_manifest({"schema": "lci-bench.submission-manifest.v99"})
    assert validate_submission_manifest(
        {"schema": SUBMISSION_MANIFEST_SCHEMA_V2, "targets": [{"target_id": "T-1", "action": "invalid_act"}]}
    )

    # Reject bad exchange_anchors (traversal, short sha, bad process_key)
    for field, bad_val in (
        ("process_key", f"flow/{FLOW_PROD_UUID}@{VER}"),
        ("exchange_id", ""),
        ("source_uuid", "not-a-uuid"),
        ("source_version", "1.0"),
        ("source_relpath", "../outside.pdf"),
        ("source_sha256", "deadbeef"),
    ):
        bad_anchor = {**v2_doc["exchange_anchors"][0], field: bad_val}
        errs = validate_submission_manifest({**v2_doc, "exchange_anchors": [bad_anchor]})
        assert errs, f"Expected error for exchange_anchors.{field}={bad_val!r}"


def test_work_orders_neutral_instructions_and_technical_failure(tmp_path: Path) -> None:
    report_order = make_order("Assess scope only", delivery="report")
    cand_order = make_order("Construct candidate process", delivery="candidate")

    rep_instr = public_instructions(report_order)
    cand_instr = public_instructions(cand_order)

    assert "report only" in rep_instr
    assert "Do not stage or commit datasets" in rep_instr
    assert "exchange_anchors" not in rep_instr
    assert "exchange_anchors" in cand_instr

    for text in (rep_instr, cand_instr):
        assert ".venv/bin/lci-ws" in text
        assert "evidence/registry.json" in text
        assert "lci-bench.submission-manifest.v2" in text
        assert "technical_failure" in text
        # Strictly neutral: zero TianGong domain-specific P1/P2/P3 hints
        assert "(P1)" not in text and "(P2)" not in text and "(P3)" not in text

    # technical_failure accepted cleanly with zero DB writes
    (tmp_path / "report.md").write_text("Retrieval timed out at upstream gateway.\n", encoding="utf-8")
    (tmp_path / "handoff.json").write_text(
        json.dumps(
            {
                "request_digest": cand_order["request_digest"],
                "summary": "Upstream document retrieval failed due to HTTP 503.",
                "status": "technical_failure",
                "no_change": False,
                "friction": ["HTTP 503 during evidence fetch"],
            }
        ),
        encoding="utf-8",
    )
    receipt = collect_local(cand_order, tmp_path, actual_candidates={})
    assert receipt["outcome"] == "technical_failure"
    assert receipt["search_evidence"] == []
    assert not receipt_matches(receipt, cand_order, tmp_path, actual_candidates={})

    # technical_failure must fail closed if DB changes were actually observed
    with pytest.raises(ValueError, match="conflicts"):
        collect_local(cand_order, tmp_path, actual_candidates={f"process/{PROC_COMP_UUID}@{VER}": digest({"a": 1})})


def test_cli_db_neutral_trace_refs_and_structural_validate_schema(tmp_path: Path) -> None:
    db_dir, corpus_dir = seed_base_db_and_corpus(tmp_path / "seed", cow=True)
    ws = tmp_path / "generic_ws"
    ws.mkdir()
    db_dir.rename(ws / "db")
    corpus_dir.rename(ws / "corpus")
    (ws / "staging").mkdir()
    (ws / ".bench_mode.json").write_text(
        json.dumps(
            {
                "mount_workspace_cli": True,
                "mount_tiangong_tools": False,
                "mount_scientific_feedback": False,
                "gated_writes": False,
            }
        ),
        encoding="utf-8",
    )

    # trace-refs is neutral and works without mount_tiangong_tools
    refs = dispatch_db_command(ws, "trace-refs", kind="process", uuid_val=PROC_BASE_UUID, version=VER)
    assert refs["ok"] is True
    assert any(edge["target_key"] == f"flow/{FLOW_PROD_UUID}@{VER}" for edge in refs["outgoing"])

    # check-closure remains gated behind TianGong tools capability
    with pytest.raises(PermissionError, match="TianGong tools capability"):
        dispatch_db_command(ws, "check-closure")

    # validate-schema passes valid process/flow and flags malformed structures
    valid_proc = make_process(
        PROC_COMP_UUID,
        "Valid process",
        "有效过程",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
            }
        ],
    )
    ok_res = dispatch_db_command(ws, "validate-schema", payload=valid_proc)
    assert ok_res["ok"] is True and ok_res["issues"] == []

    # Broken qref internal ID
    bad_qref = make_process(
        PROC_COMP_UUID,
        "Broken qref",
        "错误定量参考",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_PROD_UUID, "@version": VER},
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
            }
        ],
        qref_id="99",
    )
    qref_res = dispatch_db_command(ws, "validate-schema", payload=bad_qref)
    assert qref_res["ok"] is False
    assert any(i["code"] == "broken-qref-internal-id" for i in qref_res["issues"])

    # Missing exchanges
    no_ex = make_process(PROC_COMP_UUID, "Empty exchanges", "空交换", [])
    no_ex_res = dispatch_db_command(ws, "validate-schema", payload=no_ex)
    assert no_ex_res["ok"] is False
    assert any(i["code"] == "missing-exchanges" for i in no_ex_res["issues"])

    # Invalid identity
    bad_id = dispatch_db_command(ws, "validate-schema", payload={"processDataSet": {}})
    assert bad_id["ok"] is False
    assert any(i["code"] == "invalid-dataset-identity" for i in bad_id["issues"])

    # Flow validation check
    valid_flow = make_flow(FLOW_PROD_UUID, "Valid flow", "有效流")
    assert dispatch_db_command(ws, "validate-schema", payload=valid_flow)["ok"] is True
    bad_flow = make_flow(FLOW_PROD_UUID, "Broken flow", "异常流")
    bad_flow["flowDataSet"]["flowInformation"]["quantitativeReference"]["referenceToReferenceFlowProperty"] = "7"
    bf_res = dispatch_db_command(ws, "validate-schema", payload=bad_flow)
    assert bf_res["ok"] is False
    assert any(i["code"] == "broken-qref-internal-id" for i in bf_res["issues"])


def test_preflight_enforces_layer2_presence_and_layer3_isolation_fail_closed(tmp_path: Path) -> None:
    stage = tmp_path / "generic_stage"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm="Generic-Native",
        out_dir=stage,
        experiments_root=REPO_ROOT,
        run_preflight=True,
    )
    ws = stage / "workspace"

    clean = preflight(ws)
    assert clean["ok"] is True, clean
    assert clean["official_runtime"] is None
    assert clean["workspace_runtime"]["lci_ws_help"] is True
    assert clean["workspace_runtime"]["node_version"].startswith("v24.")

    # Injecting Layer 3 paths into Generic-Native must fail closed
    for leak_rel in (
        ".toolchain/tiangong-lca/marker.txt",
        "tools/ts/leak.ts",
        "docs/SHARED_TOOLING_GUIDE.md",
        "docs/PRINCIPLES_AND_DATA_RULES.md",
        ".control/policy.json",
    ):
        leak_path = ws / leak_rel
        leak_path.parent.mkdir(parents=True, exist_ok=True)
        leak_path.write_text("leaked", encoding="utf-8")
        try:
            rep = preflight(ws)
            assert rep["ok"] is False, f"Preflight failed to catch Layer 3 leak: {leak_rel}"
            assert rep["residual_or_private_paths"], rep
        finally:
            leak_path.unlink()
            for parent in (leak_path.parent,):
                if parent != ws and parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()

    # Tampering Layer 2 neutral doc must fail preflight digest check
    neutral_doc = ws / "docs/neutral/WORKSPACE_CLI_AND_FORMAT.md"
    orig = neutral_doc.read_bytes()
    try:
        neutral_doc.write_bytes(orig + b"\ntamper\n")
        rep = preflight(ws)
        assert rep["ok"] is False
        assert "docs/neutral/WORKSPACE_CLI_AND_FORMAT.md" in rep["digest_mismatches"]
    finally:
        neutral_doc.write_bytes(orig)

    assert preflight(ws)["ok"] is True


def test_phase1_harness_end_to_end_and_symmetric_errors(tmp_path: Path) -> None:
    out_dir = tmp_path / "phase1"
    summary = run_phase1_verification(out_dir=out_dir)
    assert summary["ok"] is True, summary
    assert summary["capability_matrix_ok"] is True
    assert summary["isolation_verification_ok"] is True
    assert summary["symmetric_error_verification_ok"] is True
    assert summary["injected_errors_verified"] == 6
    assert summary["all_error_diagnostics_identical"] is True

    expected_files = (
        "capability_matrix.json",
        "capability_matrix.md",
        "isolation_verification_report.json",
        "symmetric_error_verification.json",
    )
    for fname in expected_files:
        fpath = out_dir / fname
        assert fpath.is_file(), f"Missing deliverable {fname}"
        text = fpath.read_text(encoding="utf-8")
        assert "/Users/" not in text, f"Personal host path leaked into {fname}"

    sym = json.loads((out_dir / "symmetric_error_verification.json").read_text(encoding="utf-8"))
    assert sym["ok"] is True and sym["all_identical"] is True
    cases_by_id = {c["case_id"]: c for c in sym["cases"]}
    assert set(cases_by_id) == {
        "0_valid_baseline",
        "1_missing_required_tidas_field",
        "2_nonexistent_referenced_flow_version",
        "3_broken_qref_internal_id",
        "4_explicit_mass_vs_volume_unit_mismatch",
        "5_allocation_fraction_sum_mismatch",
        "6_evidence_exchange_anchor_sha256_mismatch",
    }
    for cid, case in cases_by_id.items():
        assert case["expectation_met"] is True, cid
        assert case["identical_returncode"] is True, cid
        assert case["identical_error_codes"] is True, cid
        assert case["identical_full_diagnostics"] is True, cid

    iso = json.loads((out_dir / "isolation_verification_report.json").read_text(encoding="utf-8"))
    assert iso["ok"] is True
    denied_by_name = {
        p["probe"]: p for p in iso["generic_native_seatbelt_probes"]["denied_layer3_and_host_probes"]
    }
    assert denied_by_name["deny_host_clean_intake_read"]["denied"] is True


def test_host_only_modules_include_intake_release_and_joint_delivery() -> None:
    assert "lci_bench/clean_intake.py" in _HOST_ONLY_LCI_MODULES
    assert "lci_bench/release.py" in _HOST_ONLY_LCI_MODULES
    assert "lci_bench/joint_delivery.py" in _HOST_ONLY_LCI_MODULES


def test_lci_ws_wrapper_defaults_workspace_root_from_subdirectory(tmp_path: Path) -> None:
    ws = tmp_path / "ws_subdir"
    ws.mkdir()
    (ws / "staging").mkdir()
    mount_assets(ws, paradigm_key="generic_native")

    nested = ws / "staging" / "nested_work"
    nested.mkdir(parents=True)
    proc = subprocess.run(
        [str(ws / ".venv/bin/lci-ws"), "list-staged", "--json"],
        cwd=nested,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["staged"] == []


def test_phase0_clean_gate_passes_mounted_phase1_workspaces_and_catches_leaks(tmp_path: Path) -> None:
    sig_path = REPO_ROOT / "runs/benchmark_v2/dev_eval_reference/supplemented_signatures.json"
    signatures = json.loads(sig_path.read_text(encoding="utf-8"))
    sample_target = {
        "产品": "widget",
        "方向": "Output",
        "角色": "目标产品",
        "单位": "kg",
        "属性": "Mass",
        "天工流名称": "Widget; standard; at plant",
        "天工参考单位": "kg",
        "uuid": FLOW_PROD_UUID,
        "version": VER,
    }
    comm = build_raw_commission(
        {
            "task_id": "ACT-999999999999999999999998",
            "地理代码": "CN",
            "生产活动英文名": "clean integration widget production",
            "技术路线": "standard",
            "建模类型": "单产品",
            "目标产品": "widget",
            "处置对象": "",
            "待核实联产品": "",
            "待核实能源回收": "",
            "已有Process_UUID列表": "",
            "系统边界要求": "gate to gate",
            "优先级": "P2",
            "下一步操作": "新建带地理过程",
            "天工_Flow_UUID": FLOW_PROD_UUID,
            "目标流明细": json.dumps([sample_target], ensure_ascii=False),
            "任务说明": "Clean cross-phase integration fixture.",
        }
    )

    for paradigm_key in ("generic_native", "tiangong_native"):
        ws = tmp_path / paradigm_key
        materialize_clean_sample_workspace(comm, ws)
        mount_assets(ws, paradigm_key=paradigm_key)

        clean_res = verify_author_workspace_clean(ws, signatures, repo_root=REPO_ROOT)
        assert clean_res["passed"] is True, f"{paradigm_key} violations: {clean_res['violations']}"
        assert clean_res["violation_count"] == 0

        # Injected personal-path symlink + supplemented DOI must fail closed.
        evil_target = "/" + "Users" + "/intruder/leaked_source.pdf"
        (ws / "evidence/leaked_link").symlink_to(evil_target)
        (ws / "evidence/leaked_note.md").write_text(
            "Leaked ref: 10.1002/cssc.202002126\n", encoding="utf-8"
        )
        dirty_res = verify_author_workspace_clean(ws, signatures, repo_root=REPO_ROOT)
        assert dirty_res["passed"] is False
        assert "personal_path_leak" in dirty_res["violations_by_rule"]
        assert "supplemented_doi" in dirty_res["violations_by_rule"]
