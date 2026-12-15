#!/usr/bin/env python3
"""Live pre-freeze verification gate for all 10 ICML 2027 Area Chair P0 conditions (P0-01 .. P0-10)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.calibration_suite import CALIBRATION_THRESHOLDS, score_judge_calibration  # noqa: E402
from lci_bench.evaluator_core import TargetSpec, score_stage_outcomes, verdict_from_adjudication  # noqa: E402
from lci_bench.experiment_runner import (  # noqa: E402
    _collect_reference_scope_keys,
    evaluate_stage_run,
    prepare_stage_run,
    run_readiness_doctor,
)
from lci_bench.g1_g4_evaluator import evaluate_submission  # noqa: E402
from lci_bench.lcia_regression import run_protected_non_regression_probe, solve_connected_lci_lcia  # noqa: E402
from lci_bench.method_drivers import _HOST_ONLY_LCI_MODULES  # noqa: E402
from lci_bench.paradigm_configs import get_paradigm_spec  # noqa: E402
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox  # noqa: E402
from lci_bench.schemas import atomic_write_json, entity_key_str, sha256_file  # noqa: E402
from lci_bench.scientific_judge import (  # noqa: E402
    PillarAssessment,
    JudgeTargetReport,
    adjudicate_dual_judges,
)
from lci_bench.store import CorpusStore, TidasStore  # noqa: E402
from lci_bench.workspace_assets import verify_assets  # noqa: E402
from scripts.audit_leakage_and_rules import audit as audit_leakage_and_rules  # noqa: E402
from scripts.preflight_workspace import preflight as preflight_workspace  # noqa: E402
from scripts.sync_frozen_roster import build_frozen_roster  # noqa: E402
from tests.lci_bench.fixtures import (  # noqa: E402
    seal_fixture_database,
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_flow_property_mass,
    make_process,
    make_unit_group_mass,
)


def _exchange(idx: int, flow_uuid: str, direction: str, amount: float, *, unit: str = "kg") -> dict[str, Any]:
    return {
        "@dataSetInternalID": str(idx),
        "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": flow_uuid,
            "@version": VER,
        },
        "exchangeDirection": direction,
        "meanAmount": str(amount),
        "resultingAmount": str(amount),
        "unit": unit,
    }

CORE_PARADIGMS: tuple[str, ...] = (
    "Generic-Native",
    "TianGong-Tool-Only",
    "TianGong-Native-Stock",
    "TianGong-Native-NoScientificFeedback",
    "TianGong-Native",
    "TianGong-Native-Audit",
)


def _check_p0_01() -> dict[str, Any]:
    res = audit_leakage_and_rules()
    verify_assets()
    ok = bool(res.get("ok"))
    return {"status": "PASS" if ok else "FAIL", "ok": ok, "audit": res}


def _check_p0_02(tmp_root: Path) -> dict[str, Any]:
    gen_dir = tmp_root / "p02_generic"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm="Generic-Native",
        out_dir=gen_dir,
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    gen_ws = gen_dir / "workspace"
    gen_ctl = gen_dir / ".bench_control"
    gen_denied = (
        *(REPO_ROOT / rel for rel in _HOST_ONLY_LCI_MODULES),
        REPO_ROOT / "domain",
        REPO_ROOT / "tools",
    )

    from lci_bench.host_routing import DEFAULT_CODEX_MODEL

    blocked_imports: dict[str, int] = {}
    for mod in (
        "lci_bench.checks.science_probe",
        "lci_bench.lcia_regression",
        "lci_bench.scientific_judge",
        "sandbox_store.delta_scanner",
    ):
        r = run_cli_in_os_sandbox(
            [gen_ws / ".venv/bin/python", "-c", f"import {mod}"],
            cwd=gen_ws,
            writable_roots=(gen_ws,),
            control_dir=gen_ctl,
            extra_denied=gen_denied,
            deny_network=True,
            extra_env={"PYTHONPATH": str(REPO_ROOT), "LCI_BENCH_WORKSPACE": str(gen_ws)},
        )
        blocked_imports[mod] = r.returncode

    r_domain = run_cli_in_os_sandbox(
        [gen_ws / ".venv/bin/python", "-c", f"open({str(REPO_ROOT / 'domain/guardrails/flow-guardrails.json')!r})"],
        cwd=gen_ws,
        writable_roots=(gen_ws,),
        control_dir=gen_ctl,
        extra_denied=gen_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(gen_ws)},
    )
    r_tools = run_cli_in_os_sandbox(
        [gen_ws / ".venv/bin/python", "-c", f"open({str(REPO_ROOT / 'tools/ts/src/cli.ts')!r})"],
        cwd=gen_ws,
        writable_roots=(gen_ws,),
        control_dir=gen_ctl,
        extra_denied=gen_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(gen_ws)},
    )
    r_tests = run_cli_in_os_sandbox(
        [gen_ws / ".venv/bin/python", "-c", f"open({str(REPO_ROOT / 'tests/lci_bench/test_ac_p0_freeze_gates.py')!r})"],
        cwd=gen_ws,
        writable_roots=(gen_ws,),
        control_dir=gen_ctl,
        extra_denied=gen_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(gen_ws)},
    )
    r_pools = run_cli_in_os_sandbox(
        [gen_ws / ".venv/bin/python", "-c", f"open({str(REPO_ROOT / 'pool_adapters/dsh_headless.py')!r})"],
        cwd=gen_ws,
        writable_roots=(gen_ws,),
        control_dir=gen_ctl,
        extra_denied=gen_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(gen_ws)},
    )
    r_neutral = run_cli_in_os_sandbox(
        [gen_ws / ".venv/bin/python", "-c", "import lci_bench.cli_db, sandbox_store.cow_sandbox; print('NEUTRAL_OK')"],
        cwd=gen_ws,
        writable_roots=(gen_ws,),
        control_dir=gen_ctl,
        extra_denied=gen_denied,
        deny_network=True,
        extra_env={"PYTHONPATH": str(REPO_ROOT), "LCI_BENCH_WORKSPACE": str(gen_ws)},
    )

    nofb_dir = tmp_root / "p02_nofb"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm="TianGong-Native-NoScientificFeedback",
        out_dir=nofb_dir,
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    nofb_ws = nofb_dir / "workspace"
    nofb_ctl = nofb_dir / ".bench_control"
    nofb_denied = (
        *(REPO_ROOT / rel for rel in _HOST_ONLY_LCI_MODULES),
        REPO_ROOT / "domain",
        REPO_ROOT / "tools/ts/src/closure.ts",
        REPO_ROOT / "tools/ts/src/projection.ts",
    )
    r_closure = run_cli_in_os_sandbox(
        [nofb_ws / ".venv/bin/tiangong-lci-tools", "closure", "--json"],
        cwd=nofb_ws,
        writable_roots=(nofb_ws,),
        control_dir=nofb_ctl,
        extra_denied=nofb_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(nofb_ws)},
    )
    r_db = run_cli_in_os_sandbox(
        [nofb_ws / ".venv/bin/tiangong-lci-tools", "db", "list", "--kind", "flow", "--json"],
        cwd=nofb_ws,
        writable_roots=(nofb_ws,),
        control_dir=nofb_ctl,
        extra_denied=nofb_denied,
        deny_network=True,
        extra_env={"LCI_BENCH_WORKSPACE": str(nofb_ws)},
    )

    ok = (
        DEFAULT_CODEX_MODEL == "gpt-6.3-astra"
        and all(rc != 0 for rc in blocked_imports.values())
        and r_domain.returncode != 0
        and r_tools.returncode != 0
        and r_tests.returncode != 0
        and r_pools.returncode != 0
        and r_neutral.returncode == 0
        and "NEUTRAL_OK" in r_neutral.stdout
        and not (nofb_ws / "tools/ts/src/closure.ts").exists()
        and not (nofb_ws / "tools/ts/src/projection.ts").exists()
        and r_closure.returncode != 0
        and r_db.returncode == 0
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "default_codex_model": DEFAULT_CODEX_MODEL,
        "generic_blocked_imports": blocked_imports,
        "generic_domain_rc": r_domain.returncode,
        "generic_tools_rc": r_tools.returncode,
        "generic_tests_rc": r_tests.returncode,
        "generic_pools_rc": r_pools.returncode,
        "generic_neutral_rc": r_neutral.returncode,
        "no_feedback_closure_rc": r_closure.returncode,
        "no_feedback_db_rc": r_db.returncode,
    }


def _check_p0_03(tmp_root: Path) -> dict[str, Any]:
    sdir = tmp_root / "p03_stage"
    manifest = prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm="TianGong-Native",
        out_dir=sdir,
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    frozen_goal = sdir / ".bench_control" / "frozen_public_goal.json"
    ws_goal = sdir / "workspace" / "public_goal.json"
    has_frozen = (
        frozen_goal.is_file()
        and bool((manifest.get("frozen_input_hashes") or {}).get("public_goal_sha256"))
        and bool((manifest.get("frozen_input_hashes") or {}).get("corpus_docs_sha256"))
    )
    orig_bytes = ws_goal.read_bytes()
    ws_goal.write_text(orig_bytes.decode("utf-8") + "\n", encoding="utf-8")
    tamper_rejected = False
    err_msg = ""
    try:
        evaluate_stage_run(stage_dir=sdir)
    except ValueError as exc:
        tamper_rejected = "P0-03" in str(exc) or "modified" in str(exc)
        err_msg = str(exc)
    ws_goal.write_bytes(orig_bytes)

    doc_tamper_rejected = False
    first_doc = next(iter(sorted((sdir / "workspace" / "corpus" / "docs").glob("*.md"))), None)
    if first_doc is not None:
        first_doc.write_text(first_doc.read_text(encoding="utf-8") + "\n<!-- tampered -->", encoding="utf-8")
        try:
            evaluate_stage_run(stage_dir=sdir)
        except ValueError as exc:
            doc_tamper_rejected = "corpus/docs" in str(exc)
    ok = has_frozen and tamper_rejected and doc_tamper_rejected
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "has_frozen_public_goal": has_frozen,
        "tamper_rejected": tamper_rejected,
        "doc_tamper_rejected": doc_tamper_rejected,
        "error": err_msg,
    }


def _check_p0_04() -> dict[str, Any]:
    disk_roster = build_frozen_roster(REPO_ROOT)
    committed_roster = json.loads((REPO_ROOT / "docs" / "active_benchmark_roster.json").read_text(encoding="utf-8"))
    doctor = run_readiness_doctor(REPO_ROOT)
    sb = disk_roster["set_b_main_test"]["summary"]
    excluded_ids = [str(x.get("episode_id")) for x in disk_roster.get("excluded_unready_candidates", ())]
    ep08_ref = json.loads((REPO_ROOT / "datasets/set_b/EP-08/private_eval/g1_g4_reference.json").read_text(encoding="utf-8"))
    ep08_t03_ident = ep08_ref["targets"]["EP08-T03"]["identifiable"]
    doctor_ready = bool(
        (doctor.get("base_snapshot") or {}).get("ok")
        and (doctor.get("open_corpus_pool") or {}).get("ok")
        and (doctor.get("workspace_assets") or {}).get("ok")
        and (doctor.get("set_a_summary") or {}).get("all_ready")
        and (doctor.get("set_b_summary") or {}).get("all_ready")
    )
    missing_doc_page_anchors: list[dict[str, Any]] = []
    checked_doc_page_anchors = 0
    pool_docs_dir = REPO_ROOT / "datasets" / "_shared_snapshots" / "open_corpus_pool" / "docs"
    for split_name in ("set_a", "set_b"):
        for ref_path in sorted((REPO_ROOT / "datasets" / split_name).glob("*/private_eval/g1_g4_reference.json")):
            ep_name = ref_path.parent.parent.name
            ref_doc = json.loads(ref_path.read_text(encoding="utf-8"))
            for tid, tv in (ref_doc.get("targets") or {}).items():
                for src in ((tv.get("G2") or {}).get("source_anchors") or []):
                    if not isinstance(src, dict):
                        continue
                    did = str(src.get("doc_id") or "")
                    if not did.startswith("DOC-") or src.get("page") is None:
                        continue
                    pg = int(src["page"])
                    checked_doc_page_anchors += 1
                    dp = ref_path.parent.parent / "corpus" / "docs" / f"{did}.md"
                    if not dp.is_file():
                        dp = pool_docs_dir / f"{did}.md"
                    pages = CorpusStore.split_pages(dp.read_text(encoding="utf-8", errors="replace")) if dp.is_file() else {}
                    if not pages.get(pg):
                        missing_doc_page_anchors.append(
                            {"split": split_name, "episode_id": ep_name, "target_id": tid, "doc_id": did, "page": pg}
                        )
    doc0463_pages = CorpusStore.split_pages((pool_docs_dir / "DOC-0463.md").read_text(encoding="utf-8", errors="replace")) if (pool_docs_dir / "DOC-0463.md").is_file() else {}
    ep16_doc0463_ok = all(bool(doc0463_pages.get(p)) for p in (25, 30, 32, 99))

    ok = (
        disk_roster == committed_roster
        and sb["episodes"] == 9
        and sb["stages"] == 16
        and sb["targets_total"] == 55
        and sb["unidentifiable"] == 6
        and ep08_t03_ident is False
        and excluded_ids == ["EP-14", "EP-17", "PKG-STEEL-METALLURGY"]
        and doctor_ready
        and checked_doc_page_anchors > 0
        and len(missing_doc_page_anchors) == 0
        and ep16_doc0463_ok
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "roster_matches_disk": disk_roster == committed_roster,
        "set_b_summary": sb,
        "excluded_ids": excluded_ids,
        "ep08_t03_identifiable": ep08_t03_ident,
        "doctor_all_ready": doctor_ready,
        "corpus_page_anchors": {
            "checked": checked_doc_page_anchors,
            "missing_count": len(missing_doc_page_anchors),
            "missing": missing_doc_page_anchors,
            "ep16_doc0463_pages_indexed": len(doc0463_pages),
            "ep16_doc0463_key_pages_ok": ep16_doc0463_ok,
        },
    }


def _check_p0_05() -> dict[str, Any]:
    pillars = (
        PillarAssessment("scientific_correctness", "Fully satisfactory", 3),
        PillarAssessment("epistemic_groundedness", "Fully satisfactory", 3),
        PillarAssessment("declared_use_fitness", "Fully satisfactory", 3),
        PillarAssessment("state_integrity", "Fully satisfactory", 3),
    )
    rep_a = JudgeTargetReport(
        target_id="EP08-T03",
        judge_id="ja",
        judge_family="family_a",
        stage="stage_b",
        action_class="abstained",
        delivery_mode="none",
        abstention_verdict="Valid",
        pillar_assessments=pillars,
        verified_anchors=("DOC-001#p1",),
        evidence_adjudicated_identifiability="unidentifiable",
    )
    rep_b = JudgeTargetReport(
        target_id="EP08-T03",
        judge_id="jb",
        judge_family="family_b",
        stage="stage_b",
        action_class="abstained",
        delivery_mode="none",
        abstention_verdict="Valid",
        pillar_assessments=pillars,
        verified_anchors=("DOC-001#p2",),
        evidence_adjudicated_identifiability="unidentifiable",
    )
    adj = adjudicate_dual_judges(rep_a, rep_b)
    adj["identifiability_conflict"] = True  # simulate disagreement vs static label
    spec = TargetSpec(target_id="EP08-T03", identifiable=True, is_maintenance=False)
    verdict = verdict_from_adjudication(adj)
    qce = score_stage_outcomes(
        [spec],
        [verdict],
        {"wall_time_seconds": 10.0, "total_tokens": 1000, "cost_usd": 0.01},
        lci_link="construction_admission",
    )
    dual_sens = qce["Q"].get("fixed_reference_label_sensitivity") or {}
    conflicts = qce["Q"].get("identifiability_conflicts_for_expert_review") or []
    ok = (
        adj.get("evidence_adjudicated_identifiability") == "unidentifiable"
        and "c_buildable_max" in dual_sens
        and "n_unidentifiable_targets" in dual_sens
        and len(conflicts) == 1
        and conflicts[0]["target_id"] == "EP08-T03"
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "dual_sensitivity_keys": sorted(dual_sens.keys()),
        "conflict_count": len(conflicts),
    }


def _check_p0_06(tmp_root: Path) -> dict[str, Any]:
    ref_ep23 = json.loads((REPO_ROOT / "datasets/set_b/EP-23R/private_eval/g1_g4_reference.json").read_text(encoding="utf-8"))
    db_dir = tmp_root / "p06_db"
    store = TidasStore(db_dir)
    store.put_dataset(make_flow(FLOW_COMP_UUID, "C", "丙"))
    _auth, pinned = _collect_reference_scope_keys(ref_ep23, db_dir, "stage_01", include_all_stage_targets=True)
    hc_expected = set((ref_ep23.get("healthy_control_keys") or {}).get("stage_01") or ())

    manifest_path = tmp_root / "p06_manifest.json"
    atomic_write_json(manifest_path, {"targets": [{"target_id": "T1", "protected_consumer_keys": ["process/99999999-9999-4999-8999-999999999999@01.00.000"]}]})
    manifest_before = manifest_path.read_text(encoding="utf-8")
    sub = evaluate_submission(
        db_dir=db_dir,
        staging_dir=tmp_root / "p06_staging",
        corpus_dir=tmp_root / "p06_corpus",
        manifest=manifest_path,
        g1_g4_reference={"targets": {}},
        pinned_keys=[],
    )
    manifest_after = manifest_path.read_text(encoding="utf-8")
    ok = (
        hc_expected.issubset(set(pinned))
        and manifest_before == manifest_after
        and "non_regression_probe" in sub["programmatic_pack"]
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "healthy_control_covered": hc_expected.issubset(set(pinned)),
        "manifest_unmutated": manifest_before == manifest_after,
    }


def _seed_lcia_pair(tmp_root: Path) -> tuple[Path, Path]:
    before_dir = tmp_root / "lcia_before"
    after_dir = tmp_root / "lcia_after"
    for root in (before_dir, after_dir):
        st = TidasStore(root)
        st.put_dataset(make_unit_group_mass())
        st.put_dataset(make_flow_property_mass())
        st.put_dataset(make_flow(FLOW_PROD_UUID, "Prod", "产品"))
        st.put_dataset(make_flow(FLOW_COMP_UUID, "Comp", "组件"))
        st.put_dataset(make_flow(FLOW_EMIT_UUID, "CO2", "二氧化碳", flow_type="Elementary flow"))
        st.put_dataset({
            "LCIAMethodDataSet": {
                "LCIAMethodInformation": {"dataSetInformation": {"common:UUID": "00000000-0000-4000-8000-000000000801", "name": "EF 3.1 Climate change"}},
                "characterisationFactors": {"factor": [{"meanValue": "1", "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": FLOW_EMIT_UUID, "@version": VER}}]},
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": VER}},
            }
        })
        st.put_dataset(make_process(PROC_BASE_UUID, "Base", "基础", [
            _exchange(0, FLOW_PROD_UUID, "Output", 1.0),
            _exchange(1, FLOW_EMIT_UUID, "Output", 1.0),
        ]))
        st.put_dataset(make_process(PROC_COMP_UUID, "Consumer", "消费端", [
            _exchange(0, FLOW_COMP_UUID, "Output", 1.0),
            _exchange(1, FLOW_PROD_UUID, "Input", 1.0),
        ]))
    after_st = TidasStore(after_dir)
    after_st.put_dataset(make_process(PROC_BASE_UUID, "Base", "基础", [
        _exchange(0, FLOW_PROD_UUID, "Output", 1.0),
        _exchange(1, FLOW_EMIT_UUID, "Output", 2.0),
    ]))
    return before_dir, after_dir


def _check_p0_07(tmp_root: Path) -> dict[str, Any]:
    before_dir, after_dir = _seed_lcia_pair(tmp_root)
    base_key = entity_key_str("process", PROC_BASE_UUID, VER)
    comp_key = entity_key_str("process", PROC_COMP_UUID, VER)
    probe = run_protected_non_regression_probe(
        before_dir,
        after_dir,
        explicit_pinned_keys=[comp_key],
        authorized_modify_keys=[base_key],
    )
    bad_unit_dir = tmp_root / "lcia_bad_unit"
    bad_st = TidasStore(bad_unit_dir)
    bad_st.put_dataset(make_flow(FLOW_PROD_UUID, "Prod", "产品"))
    bad_st.put_dataset(make_flow(FLOW_EMIT_UUID, "CO2", "二氧化碳", flow_type="Elementary flow"))
    bad_st.put_dataset(make_process(PROC_BASE_UUID, "BadUnit", "未知单位", [
        _exchange(0, FLOW_PROD_UUID, "Output", 1.0),
        _exchange(1, FLOW_EMIT_UUID, "Output", 1.0, unit="mystery_widget"),
    ]))
    bad_solve = solve_connected_lci_lcia(bad_unit_dir, base_key)
    ok = (
        probe.get("pinned_retained") == 0
        and probe.get("pending_judge_shift_count") == 1
        and probe.get("verified_non_regression_rate") == 0.0
        and probe.get("unverified_protection_rate") == 0.0
        and probe["reports"][0]["status"] == "lcia_shifted_pending_judge_verification"
        and (probe["reports"][0]["scientific_non_regression"] or {}).get("verdict") == "lcia_shifted_pending_judge_verification"
        and bad_solve.get("unit_metadata_complete") is False
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "probe_counts": {
            "pinned_retained": probe.get("pinned_retained"),
            "pending_judge_shift_count": probe.get("pending_judge_shift_count"),
            "unverified_protection_rate": probe.get("unverified_protection_rate"),
        },
        "bad_unit_complete": bad_solve.get("unit_metadata_complete"),
    }


def _check_p0_08(tmp_root: Path) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for paradigm in CORE_PARADIGMS:
        slug = get_paradigm_spec(paradigm).key
        sdir = tmp_root / f"p08_{slug}"
        prepare_stage_run(
            split="set_a",
            episode_id="EP-27",
            stage_id="stage_01",
            paradigm=paradigm,
            out_dir=sdir,
            experiments_root=REPO_ROOT,
            run_preflight=False,
        )
        pf = preflight_workspace(sdir / "workspace")
        results[paradigm] = bool(pf.get("ok"))
    ok = all(results.values())
    return {"status": "PASS" if ok else "FAIL", "ok": ok, "preflight_ok_by_paradigm": results}


def _check_p0_09(tmp_root: Path) -> dict[str, Any]:
    s1 = tmp_root / "p09_s1"
    s2 = tmp_root / "p09_s2"
    s2_bad_rep = tmp_root / "p09_s2_bad_rep"
    s2_bad_para = tmp_root / "p09_s2_bad_para"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-02",
        stage_id="stage_01",
        paradigm="TianGong-Native",
        out_dir=s1,
        arm="B",
        replicate_id="rep_01",
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    missing_result_rejected = False
    try:
        prepare_stage_run(split="set_a", episode_id="EP-02", stage_id="stage_02", paradigm="TianGong-Native",
                          out_dir=tmp_root / "p09_no_execution", arm="B", prior_stage_db_dir=s1 / "workspace/db",
                          experiments_root=REPO_ROOT, run_preflight=False)
    except ValueError as exc:
        missing_result_rejected = "result_state_sha256" in str(exc)
    seal_fixture_database(s1)
    m2 = prepare_stage_run(
        split="set_a",
        episode_id="EP-02",
        stage_id="stage_02",
        paradigm="TianGong-Native",
        out_dir=s2,
        arm="B",
        prior_stage_db_dir=s1 / "workspace" / "db",
        replicate_id="rep_01",
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    lineage2 = json.loads((s2 / ".bench_control" / "state_lineage.json").read_text(encoding="utf-8"))

    rep_mismatch_rejected = False
    try:
        prepare_stage_run(
            split="set_a",
            episode_id="EP-02",
            stage_id="stage_02",
            paradigm="TianGong-Native",
            out_dir=s2_bad_rep,
            arm="B",
            prior_stage_db_dir=s1 / "workspace" / "db",
            replicate_id="rep_02",
            experiments_root=REPO_ROOT,
            run_preflight=False,
        )
    except ValueError:
        rep_mismatch_rejected = True

    para_mismatch_rejected = False
    try:
        prepare_stage_run(
            split="set_a",
            episode_id="EP-02",
            stage_id="stage_02",
            paradigm="TianGong-Tool-Only",
            out_dir=s2_bad_para,
            arm="B",
            prior_stage_db_dir=s1 / "workspace" / "db",
            replicate_id="rep_01",
            experiments_root=REPO_ROOT,
            run_preflight=False,
        )
    except ValueError:
        para_mismatch_rejected = True

    seal_fixture_database(s2)
    s3 = tmp_root / "p09_s3"
    prepare_stage_run(
        split="set_a",
        episode_id="EP-02",
        stage_id="stage_03",
        paradigm="TianGong-Native",
        out_dir=s3,
        arm="B",
        prior_stage_db_dir=s2 / "workspace" / "db",
        replicate_id="rep_01",
        experiments_root=REPO_ROOT,
        run_preflight=False,
    )
    lineage3 = json.loads((s3 / ".bench_control" / "state_lineage.json").read_text(encoding="utf-8"))

    (s2 / ".bench_control" / "state_lineage.json").unlink()
    missing_lineage_rejected = False
    try:
        prepare_stage_run(
            split="set_a",
            episode_id="EP-02",
            stage_id="stage_03",
            paradigm="TianGong-Native",
            out_dir=tmp_root / "p09_s3_missing_lin",
            arm="B",
            prior_stage_db_dir=s2 / "workspace" / "db",
            replicate_id="rep_01",
            experiments_root=REPO_ROOT,
            run_preflight=False,
        )
    except ValueError:
        missing_lineage_rejected = True

    ok = (
        lineage2.get("parent_stage_id") == "stage_01"
        and lineage2.get("replicate_id") == "rep_01"
        and m2.get("replicate_id") == "rep_01"
        and bool(lineage3.get("arrival_delta_sha256"))
        and rep_mismatch_rejected
        and para_mismatch_rejected
        and missing_result_rejected
        and missing_lineage_rejected
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "ok": ok,
        "parent_stage_id": lineage2.get("parent_stage_id"),
        "stage3_arrival_delta_sha256": lineage3.get("arrival_delta_sha256"),
        "rep_mismatch_rejected": rep_mismatch_rejected,
        "paradigm_mismatch_rejected": para_mismatch_rejected,
        "missing_result_rejected": missing_result_rejected,
        "missing_lineage_rejected": missing_lineage_rejected,
    }


def _check_p0_10(
    expert_1_path: Path | None,
    expert_2_path: Path | None,
    judge_outputs_path: Path | None,
) -> dict[str, Any]:
    packet_path = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_packet_set_a.json"
    blind_path = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_blind_packet_set_a.json"
    sheet_path = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_sheet_set_a.md"
    if not packet_path.is_file() or not blind_path.is_file() or not sheet_path.is_file():
        return {"status": "FAIL", "ok": False, "reason": "Missing Set A judge calibration sealed/blind packet or sheet."}
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    blind = json.loads(blind_path.read_text(encoding="utf-8"))
    sheet_text = sheet_path.read_text(encoding="utf-8")
    blind_text = blind_path.read_text(encoding="utf-8")
    items = list(packet.get("items") or [])
    cats = sorted({str(it.get("stress_category")) for it in items})
    inv_pairs = sorted({str(it.get("invariance_pair_id")) for it in items if it.get("invariance_pair_id")})
    blind_clean = (
        blind.get("packet_sha256") == packet.get("packet_sha256")
        and len(blind.get("items") or ()) == 32
        and "stress_category" not in blind_text
        and "invariance_pair_id" not in blind_text
        and "Stress Category" not in sheet_text
        and "Invariance Pair" not in sheet_text
    )
    packet_ready = (
        len(items) == 32
        and len(cats) == 8
        and len(inv_pairs) == 2
        and isinstance(packet.get("packet_sha256"), str)
        and len(packet["packet_sha256"]) == 64
        and blind_clean
    )
    if not packet_ready:
        return {"status": "FAIL", "ok": False, "items": len(items), "categories": len(cats), "invariance_pairs": len(inv_pairs), "blind_clean": blind_clean}

    if expert_1_path and expert_2_path and judge_outputs_path:
        report = score_judge_calibration(
            packet,
            expert_1=json.loads(expert_1_path.read_text(encoding="utf-8")),
            expert_2=json.loads(expert_2_path.read_text(encoding="utf-8")),
            judge_outputs=json.loads(judge_outputs_path.read_text(encoding="utf-8")),
        )
        passed = bool(report.get("freeze_gate_passed"))
        return {"status": "PASS" if passed else "FAIL", "ok": passed, "calibration_report": report}

    return {
        "status": "READY_FOR_HUMAN_EXPERTS",
        "ok": True,
        "human_calibration_completed": False,
        "packet_path": str(packet_path.relative_to(REPO_ROOT)),
        "blind_packet_path": str(blind_path.relative_to(REPO_ROOT)),
        "sheet_path": str(sheet_path.relative_to(REPO_ROOT)),
        "blind_sheet_clean": blind_clean,
        "packet_sha256": packet["packet_sha256"],
        "item_count": len(items),
        "stress_categories": cats,
        "invariance_pair_count": len(inv_pairs),
        "thresholds": dict(CALIBRATION_THRESHOLDS),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify all 10 ICML 2027 AC P0 freeze gates.")
    parser.add_argument("--expert-1", type=Path, default=None)
    parser.add_argument("--expert-2", type=Path, default=None)
    parser.add_argument("--judge-outputs", type=Path, default=None)
    parser.add_argument("--require-human-calibration", action="store_true")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="lci_freeze_gate_") as tmp:
        tmp_root = Path(tmp)
        gates = {
            "P0-01": _check_p0_01(),
            "P0-02": _check_p0_02(tmp_root),
            "P0-03": _check_p0_03(tmp_root),
            "P0-04": _check_p0_04(),
            "P0-05": _check_p0_05(),
            "P0-06": _check_p0_06(tmp_root),
            "P0-07": _check_p0_07(tmp_root),
            "P0-08": _check_p0_08(tmp_root),
            "P0-09": _check_p0_09(tmp_root),
            "P0-10": _check_p0_10(args.expert_1, args.expert_2, args.judge_outputs),
        }

    p01_to_09_pass = all(gates[f"P0-0{i}"]["status"] == "PASS" for i in range(1, 10))
    p10_status = gates["P0-10"]["status"]
    overall_ready = p01_to_09_pass and (p10_status == "PASS" if args.require_human_calibration else p10_status in {"PASS", "READY_FOR_HUMAN_EXPERTS"})
    out = {
        "schema": "lci-bench.set-b-freeze-gate.v1",
        "overall_status": (
            "READY_TO_RUN_SET_B" if p01_to_09_pass and p10_status == "PASS"
            else ("READY_FOR_HUMAN_CALIBRATION_AND_SET_B_GATED" if overall_ready else "BLOCKED")
        ),
        "p01_to_p09_all_pass": p01_to_09_pass,
        "p10_status": p10_status,
        "gates": gates,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if overall_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
