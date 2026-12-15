"""Comprehensive tests for Phase 0 quarantine, authentic raw v5 restoration, clustering, and isolation gate."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import random
import re

import pytest

from lci_bench.clean_intake import (
    CANONICAL_SUPPLEMENTED_SOURCE_CODES,
    FORBIDDEN_RAW_COMMISSION_KEYS,
    PERSONAL_PATH_RE,
    RAW_COMMISSION_SCHEMA,
    RAW_V5_COLUMNS,
    REPO_ROOT,
    build_near_duplicate_clusters,
    build_raw_commission,
    find_personal_path_leaks,
    inventory_and_quarantine_delivery,
    load_prior_v5_nominations,
    materialize_clean_sample_workspace,
    parse_raw_v5_csv,
    run_phase0_pipeline,
    sanitize_repo_path,
    verify_author_workspace_clean,
    verify_raw_commission_digest,
)

V5_CSV = (REPO_ROOT / "../tiangong-lca-workbench/workspace/inbox/v5/process_tasks_v5.csv").resolve()
SNAPSHOT_DIR = REPO_ROOT / "datasets/_shared_snapshots/d_full_20261130_readonly"
DELIVERY_DIR = REPO_ROOT / "runs/workbench_delivery_20261213"
PHASE0_DIR = REPO_ROOT / "runs/benchmark_v2/phase0"
QUARANTINE_DIR = REPO_ROOT / "runs/benchmark_v2/dev_eval_reference"

REQUIRED_PROMPT_SOURCE_CODES = {
    "CARROT",
    "CITRUS",
    "DAIRY",
    "DMC",
    "EPVC",
    "FILMPP",
    "HEAT",
    "HOU",
    "OKARA",
    "OLIVE",
    "POTASH",
    "PVCSTD",
    "RAIN",
    "SILCHAIN",
    "SILWATER",
    "SODA",
    "STEAM",
    "TAILGD",
    "TEASH",
    "UREA",
    "WIND2",
    "H2DEL",
    "ROAD",
    "SUBLIME",
    "VRFB",
    "SOFTDTU",
}

EXPECTED_PRIOR_V5_NOMINATIONS = {
    "ACT-6d3313affc2e739ac1195af8",  # tea
    "ACT-5eea9bc06dfd235d3bf4b06e",  # citrus
    "ACT-18972879e1c72dfd5fad0467",  # urea
    "ACT-21accfb426d3d3631713cd1d",  # membrane
    "ACT-4d50030f96620c178c839939",  # epvc
    "ACT-ab39d09be71878372734ad13",  # carrot
    "ACT-23a297b70dedf92387878051",  # gold tailings
    "ACT-2b8b9281269462a8b84f9016",  # dmc
    "ACT-443466e03d51a521f822a7d0",  # hou soda ash
    "ACT-8a17c60576e259b5978f8cad",  # activated silica
    "ACT-17f0bac8a7504c20f6cd4ece",  # wind
    "ACT-4753e2339a62c0f3d835a7d9",  # steam
    "ACT-30fd9a0e7bb698d0fd0d8082",  # lube
    "ACT-f5b0e33fce7a86e24538ace5",  # rainwater
    "ACT-03ce6207c2fa7e553399b415",  # potash
}


def _sample_v5_row(
    *,
    task_id: str = "ACT-111111111111111111111111",
    geo: str = "CN",
    activity: str = "widget production, standard",
    flow_uuid: str = "11111111-2222-3333-4444-555555555555",
    flow_ver: str = "01.00.000",
    role: str = "目标产品",
    direction: str = "Output",
    unit: str = "kg",
    ref_unit: str | None = None,
) -> dict[str, str]:
    target = {
        "产品": "widget",
        "方向": direction,
        "角色": role,
        "单位": unit,
        "属性": "Mass",
        "天工流名称": "Widget; standard; at plant",
        "天工参考单位": unit if ref_unit is None else ref_unit,
        "uuid": flow_uuid,
        "version": flow_ver,
    }
    return {
        "task_id": task_id,
        "地理代码": geo,
        "生产活动英文名": activity,
        "技术路线": "standard",
        "建模类型": "单产品",
        "目标产品": "widget",
        "处置对象": "",
        "待核实联产品": "",
        "待核实能源回收": "",
        "已有Process_UUID列表": "",
        "系统边界要求": "按目标流规格核实交付点、净产出和分配边界",
        "优先级": "P2",
        "下一步操作": "新建带地理过程",
        "天工_Flow_UUID": flow_uuid,
        "目标流明细": json.dumps([target], ensure_ascii=False),
        "任务说明": "按活动统一取证，独立核实真实产品及分配。",
    }


class TestRawCommissionRestoration:
    def test_single_raw_commission_fidelity_and_independent_digest(self) -> None:
        row = _sample_v5_row()
        comm = build_raw_commission(row)

        assert comm["schema"] == RAW_COMMISSION_SCHEMA
        assert comm["attached_materials"] == []
        assert tuple(comm["raw_row"].keys()) == RAW_V5_COLUMNS
        assert comm["raw_row"] == row
        assert not (set(comm.keys()) & FORBIDDEN_RAW_COMMISSION_KEYS)
        assert verify_raw_commission_digest(comm) is True

        target = comm["targets"][0]
        assert set(target.keys()) == {
            "uuid",
            "version",
            "flow_key",
            "产品",
            "单位",
            "天工流名称",
            "属性",
            "方向",
            "角色",
            "primary",
            "obligation",
        }
        assert target["primary"] is True
        assert target["obligation"] == "supply"
        assert target["flow_key"] == f"flow/{target['uuid']}@{target['version']}"

        # Independent of external state: rebuilding gives identical digest.
        assert build_raw_commission(dict(row))["raw_request_digest"] == comm["raw_request_digest"]

        # Mutating any authentic raw field changes digest and fails stale-digest check.
        tampered = dict(comm)
        tampered["geography"] = "US"
        assert verify_raw_commission_digest(tampered) is False

        # Adding non-empty attached_materials or materials lock fails verification.
        with_materials = dict(comm)
        with_materials["materials"] = {"DOC-SODA": "a" * 64}
        assert verify_raw_commission_digest(with_materials) is False

        with_attached = dict(comm)
        with_attached["attached_materials"] = [{"id": "DOC-SODA"}]
        assert verify_raw_commission_digest(with_attached) is False

    def test_raw_commission_validation_rejects_malformed_rows(self) -> None:
        missing_col = _sample_v5_row()
        del missing_col["任务说明"]
        with pytest.raises(ValueError, match="Missing required raw v5 columns"):
            build_raw_commission(missing_col)

        bad_version = _sample_v5_row(flow_ver="1.0")
        with pytest.raises(ValueError, match="Invalid target flow version"):
            build_raw_commission(bad_version)

        bad_direction = _sample_v5_row(role="目标产品", direction="Input")
        with pytest.raises(ValueError, match="Inconsistent role/direction"):
            build_raw_commission(bad_direction)

        bad_unit = _sample_v5_row(unit="kg", ref_unit="t")
        with pytest.raises(ValueError, match="Target reference unit mismatch"):
            build_raw_commission(bad_unit)

    def test_all_1344_real_v5_rows_restored_verbatim(self) -> None:
        assert V5_CSV.is_file(), "Raw process_tasks_v5.csv must be present"
        rows = parse_raw_v5_csv(V5_CSV)
        assert len(rows) == 1344

        jsonl_path = PHASE0_DIR / "restored_raw_commissions.jsonl"
        assert jsonl_path.is_file()
        restored = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line]
        assert len(restored) == 1344

        rows_by_id = {r["task_id"]: r for r in rows}
        for comm in restored:
            assert verify_raw_commission_digest(comm) is True
            assert comm["raw_row"] == rows_by_id[comm["task_id"]]
            assert comm["attached_materials"] == []
            assert not (set(comm.keys()) & FORBIDDEN_RAW_COMMISSION_KEYS)


class TestQuarantineAndSignatures:
    def test_quarantine_manifest_and_signatures_counts(self) -> None:
        manifest_path = QUARANTINE_DIR / "quarantine_manifest.json"
        sig_path = QUARANTINE_DIR / "supplemented_signatures.json"
        assert manifest_path.is_file()
        assert sig_path.is_file()

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sigs = json.loads(sig_path.read_text(encoding="utf-8"))

        counts = manifest["counts"]
        assert counts["acquired_source_evidence_files"] == 28
        assert counts["additional_unindexed_acquired_files_in_sources"] == 2
        assert counts["total_acquired_files_in_sources"] == 30
        assert counts["dev_lithium_pdfs"] == 3
        assert counts["local_eia_docs"] == 3
        assert counts["planned_doc_catalog_files"] == 27
        assert counts["prior_v5_dossiers"] == 15
        assert counts["prior_v5_bound_supplemented_pdfs"] == 18
        assert counts["literature_reconstruction_report_tasks"] == 9
        assert counts["unverified_version_lineage_proposals"] == 8
        assert counts["prior_nominations_total"] == 32
        assert counts["blocked_queue_slots"] == 88
        assert counts["total_queue_slots"] == 88

        # Every prior nomination, dataset artifact, and queue matrix is SUPERSEDED_DEV_REFERENCE.
        assert manifest["quarantine_status"] == "SUPERSEDED_DEV_REFERENCE"
        assert manifest["source_delivery_mutated"] is False
        assert len(manifest["inventory"]["prior_nominations"]) == 32
        assert all(
            item["quarantine_status"] == "SUPERSEDED_DEV_REFERENCE"
            and item["author_workspace_policy"] == "STRICTLY_FORBIDDEN"
            for item in manifest["inventory"]["prior_nominations"]
        )
        assert manifest["inventory"]["queue_run_matrix"]["quarantine_status"] == "SUPERSEDED_DEV_REFERENCE"
        assert all(
            item["quarantine_status"] == "SUPERSEDED_DEV_REFERENCE"
            for item in manifest["inventory"]["dataset_artifacts"]
        )

        # Canonical supplemented source codes include all 26 prompt-specified codes.
        assert REQUIRED_PROMPT_SOURCE_CODES.issubset(set(sigs["supplemented_source_codes"]))
        assert REQUIRED_PROMPT_SOURCE_CODES.issubset(set(CANONICAL_SUPPLEMENTED_SOURCE_CODES))
        assert "10.1002/cssc.202002126" in sigs["supplemented_dois"]
        assert "DOC-SODA" in sigs["static_doc_catalog_ids"]
        assert "DOC-0044" in sigs["static_doc_catalog_ids"]
        assert "DOC-CARROT" in sigs["static_doc_catalog_ids"]
        assert len(sigs["supplemented_file_sha256s"]) >= 34
        assert len(sigs["supplemented_urls"]) >= 40

        # DOC-0011.md from evidence/sources.jsonl must be classified as local_eia_doc, not dev_lithium_pdf / evidence:unknown.
        doc11_sha = "1f1541e040d90d1d019d5583773fedcc30188b5532660fcb5736d77497d03e22"
        doc11_meta = sigs["supplemented_file_sha256s"][doc11_sha]
        assert doc11_meta["category"] == "local_eia_doc"
        assert doc11_meta["id"] == "DOC-0011"
        assert doc11_meta["filename"] == "DOC-0011.md"
        assert all(
            meta.get("id") != "evidence:unknown" for meta in sigs["supplemented_file_sha256s"].values()
        )


class TestPartitionAndClusterRegistry:
    def test_exposure_quarantine_and_partition_conservation(self) -> None:
        summary = json.loads((PHASE0_DIR / "restored_summary.json").read_text(encoding="utf-8"))
        pc = summary["partition_counts"]
        ne = summary["non_exclusive_rule_counts"]

        # Exact conservation across all 1,344 v5 tasks.
        assert sum(pc.values()) == 1344
        assert pc["dev_quarantined"] == 96
        assert pc["screen_flagged"] == 57
        assert pc["missing_snapshot_version"] == 223
        assert pc["formal_candidate_pool"] == 968

        # Reconciliation with prior intake counts.
        assert ne["prior_dev_56"] == 56
        assert ne["prior_v5_nomination_15"] == 15
        assert ne["check_first_outside_prior_dev_56"] == 60
        assert ne["all_triage_flagged"] == 62
        assert summary["snapshot_availability"]["tasks_all_exact_in_snapshot"] == 1110
        assert summary["snapshot_availability"]["tasks_missing_exact_version"] == 234

        with (PHASE0_DIR / "exposure_and_cluster_exclusions.csv").open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 1344
        by_id = {r["task_id"]: r for r in rows}

        # ALL 15 prior v5 nominations (incl. Hou soda ash ACT-443466e0...) must be quarantined.
        loaded_noms = set(load_prior_v5_nominations(DELIVERY_DIR))
        assert loaded_noms == EXPECTED_PRIOR_V5_NOMINATIONS
        for tid in EXPECTED_PRIOR_V5_NOMINATIONS:
            rec = by_id[tid]
            assert rec["partition"] == "dev_quarantined"
            assert "prior_v5_nomination_15" in rec["quarantine_reasons"].split("|")
            assert rec["phase4_eligible"] == "False"

        # Prior dev ACT prefixes & potato/apple & lifecyclemodel/648b9225 must be quarantined.
        dev_56_rows = [r for r in rows if "prior_dev_56" in r["quarantine_reasons"].split("|")]
        assert len(dev_56_rows) == 56
        assert all(r["partition"] == "dev_quarantined" for r in dev_56_rows)

        # Formal candidate pool invariants.
        formal_rows = [r for r in rows if r["partition"] == "formal_candidate_pool"]
        assert len(formal_rows) == 968
        for rec in formal_rows:
            assert rec["all_targets_in_snapshot"] == "True"
            assert rec["quarantine_reasons"] == ""
            assert rec["screen_flags"] == ""
            assert rec["phase4_eligible"] == "True"
            expected_nd_clean = rec["near_duplicate_cluster_has_quarantined"] == "False"
            assert rec["phase4_near_duplicate_cluster_clean"] == str(expected_nd_clean)

        nd_clean_rows = [r for r in formal_rows if r["phase4_near_duplicate_cluster_clean"] == "True"]
        assert len(nd_clean_rows) == 909
        fp = summary["formal_candidate_pool_breakdown"]
        assert fp["near_duplicate_cluster_clean_count"] == 909
        assert fp["near_duplicate_cluster_has_quarantined_sibling_count"] == 59
        assert fp["near_duplicate_cluster_clean_count"] + fp["near_duplicate_cluster_has_quarantined_sibling_count"] == 968

    def test_near_duplicate_cluster_catches_7_cotton_ginning_siblings(self) -> None:
        with (PHASE0_DIR / "exposure_and_cluster_exclusions.csv").open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))

        ginning = [
            r for r in rows if r["activity_name_en"] == "fibre production, cotton, organic, ginning"
        ]
        assert len(ginning) == 7
        assert len({r["activity_cluster_id"] for r in ginning}) == 1
        assert len({r["near_duplicate_cluster_id"] for r in ginning}) == 1
        assert all(int(r["activity_cluster_size"]) == 7 for r in ginning)
        assert all(int(r["near_duplicate_cluster_size"]) == 7 for r in ginning)
        assert all(r["partition"] == "dev_quarantined" for r in ginning)
        assert all("case_dev:CASE-006" in r["quarantine_reasons"].split("|") for r in ginning)

        # Seed-cotton conventional siblings (7 regional clones in formal pool) share 1 cluster.
        seed_cotton = [
            r for r in rows if r["activity_name_en"] == "seed-cotton production, conventional"
        ]
        assert len(seed_cotton) == 7
        assert len({r["activity_cluster_id"] for r in seed_cotton}) == 1
        assert all(int(r["activity_cluster_size"]) == 7 for r in seed_cotton)

        # Regional sibling of prior v5 nomination (DMC RoW) is flagged as having a quarantined sibling.
        by_id = {r["task_id"]: r for r in rows}
        dmc_row = by_id["ACT-3702b7137489b3301d11bd9b"]
        assert dmc_row["activity_cluster_has_quarantined"] == "True"
        assert "ACT-2b8b9281269462a8b84f9016" in dmc_row["cluster_quarantined_siblings"].split("|")
        assert dmc_row["phase4_activity_cluster_clean"] == "False"

    def test_cluster_ids_are_order_independent(self) -> None:
        c1 = build_raw_commission(
            _sample_v5_row(
                task_id="ACT-aaaaaaaaaaaaaaaaaaaaaaaa",
                geo="CN",
                activity="example process, twin",
            )
        )
        c2 = build_raw_commission(
            _sample_v5_row(
                task_id="ACT-bbbbbbbbbbbbbbbbbbbbbbbb",
                geo="US",
                activity="example process, twin",
            )
        )
        c3 = build_raw_commission(
            _sample_v5_row(
                task_id="ACT-cccccccccccccccccccccccc",
                geo="RER",
                activity="other process, same flow",
            )
        )
        first = build_near_duplicate_clusters([c1, c2, c3])
        shuffled = [c3, c1, c2]
        random.Random(42).shuffle(shuffled)
        second = build_near_duplicate_clusters(shuffled)
        assert first["task_clusters"] == second["task_clusters"]
        assert (
            first["task_clusters"][c1["task_id"]]["activity_cluster_id"]
            == first["task_clusters"][c2["task_id"]]["activity_cluster_id"]
        )
        assert (
            first["task_clusters"][c1["task_id"]]["near_duplicate_cluster_id"]
            == first["task_clusters"][c3["task_id"]]["near_duplicate_cluster_id"]
        )


class TestAuthorWorkspaceIsolationGate:
    @pytest.fixture()
    def signatures(self) -> dict:
        return json.loads((QUARANTINE_DIR / "supplemented_signatures.json").read_text(encoding="utf-8"))

    def test_clean_workspace_passes_including_generic_lca_terms(self, tmp_path: Path, signatures: dict) -> None:
        # Check persisted clean sample workspace.
        sample_res = verify_author_workspace_clean(
            PHASE0_DIR / "sample_clean_workspace", signatures, repo_root=REPO_ROOT
        )
        assert sample_res["passed"] is True
        assert sample_res["violation_count"] == 0

        # Ensure generic LCA terms like "heat", "steam", "road", "rain", "tea" do NOT false-positive!
        tricky_row = _sample_v5_row(
            task_id="ACT-999999999999999999999999",
            geo="CN",
            activity="heat and steam recovery for road construction tea drying in rain",
        )
        comm = build_raw_commission(tricky_row)
        ws = materialize_clean_sample_workspace(comm, tmp_path / "clean_generic_terms")
        res = verify_author_workspace_clean(ws, signatures, workspace_label="test://clean_generic_terms")
        assert res["passed"] is True, res["violations"]
        assert res["violation_count"] == 0

    def test_negative_disguised_file_caught_by_sha256(self, tmp_path: Path, signatures: dict) -> None:
        comm = build_raw_commission(_sample_v5_row())
        ws = materialize_clean_sample_workspace(comm, tmp_path / "ws_sha")
        payload = b"synthetic-supplemented-pdf-bytes-for-sha256-gate-test"
        payload_sha = hashlib.sha256(payload).hexdigest()

        extended_sigs = json.loads(json.dumps(signatures))
        extended_sigs["supplemented_file_sha256s"][payload_sha] = {
            "id": "SYNTH-TEST",
            "category": "acquired_source_file",
            "filename": "source.pdf",
        }
        (ws / "evidence" / "innocent_looking_notes.bin").write_bytes(payload)

        res = verify_author_workspace_clean(ws, extended_sigs, workspace_label="test://ws_sha")
        assert res["passed"] is False
        assert "supplemented_file_sha256" in res["violations_by_rule"]

    def test_negative_individual_contamination_vectors_all_fail(self, tmp_path: Path, signatures: dict) -> None:
        comm = build_raw_commission(_sample_v5_row())

        # 1. Supplemented filename & sources/<CODE>/ directory
        ws1 = materialize_clean_sample_workspace(comm, tmp_path / "ws_fname")
        (ws1 / "evidence" / "DOC-SODA.pdf").write_bytes(b"dummy")
        (ws1 / "sources" / "CARROT").mkdir(parents=True)
        (ws1 / "sources" / "CARROT" / "source.pdf").write_bytes(b"dummy2")
        r1 = verify_author_workspace_clean(ws1, signatures, workspace_label="test://ws_fname")
        assert r1["passed"] is False
        assert r1["violations_by_rule"].get("supplemented_filename", 0) >= 2

        # 2. Supplemented DOI & URL in STAGE_PROMPT.md
        ws2 = materialize_clean_sample_workspace(comm, tmp_path / "ws_doi_url")
        prompt = ws2 / "STAGE_PROMPT.md"
        prompt.write_text(
            prompt.read_text(encoding="utf-8")
            + "\nSee 10.1002/cssc.202002126 and https://www.mdpi.com/2071-1050/16/17/7513\n",
            encoding="utf-8",
        )
        r2 = verify_author_workspace_clean(ws2, signatures, workspace_label="test://ws_doi_url")
        assert r2["passed"] is False
        assert "supplemented_doi" in r2["violations_by_rule"]
        assert "supplemented_url" in r2["violations_by_rule"]

        # 3. Static DOC-* catalog ID & forbidden paths in AGENTS.md / evidence/
        ws3 = materialize_clean_sample_workspace(comm, tmp_path / "ws_paths")
        (ws3 / "AGENTS.md").write_text(
            "Check runs/workbench_delivery_20261213/sources and dev_eval_reference and DOC-0044.\n",
            encoding="utf-8",
        )
        r3 = verify_author_workspace_clean(ws3, signatures, workspace_label="test://ws_paths")
        assert r3["passed"] is False
        assert "forbidden_path_reference" in r3["violations_by_rule"]
        assert "static_doc_catalog_id" in r3["violations_by_rule"]

        # 4. Static-bibliography materials hash lock & evidence_files in public_goal.json
        ws4 = materialize_clean_sample_workspace(comm, tmp_path / "ws_materials")
        goal_path = ws4 / "public_goal.json"
        goal_obj = json.loads(goal_path.read_text(encoding="utf-8"))
        goal_obj["materials"] = {"DOC-CARROT": "b" * 64}
        goal_obj["evidence_files"] = [{"id": "DOC-CARROT", "sha256": "b" * 64}]
        goal_obj["attached_materials"] = [{"id": "DOC-CARROT"}]
        goal_path.write_text(json.dumps(goal_obj, indent=2), encoding="utf-8")
        r4 = verify_author_workspace_clean(ws4, signatures, workspace_label="test://ws_materials")
        assert r4["passed"] is False
        assert "static_bibliography_materials_lock" in r4["violations_by_rule"]
        assert "attached_materials_non_empty" in r4["violations_by_rule"]

        # 5. Personal path leak (must fail AND must not echo raw personal path in violation details)
        ws5 = materialize_clean_sample_workspace(comm, tmp_path / "ws_personal")
        fake_home = "/" + "Users" + "/alice_dev/secret/file.txt"
        (ws5 / "AGENTS.md").write_text(f"Read {fake_home}\n", encoding="utf-8")
        r5 = verify_author_workspace_clean(ws5, signatures, workspace_label="test://ws_personal")
        assert r5["passed"] is False
        assert "personal_path_leak" in r5["violations_by_rule"]
        assert find_personal_path_leaks(r5) == []

    def test_persisted_isolation_verification_report_passed(self) -> None:
        report = json.loads(
            (PHASE0_DIR / "isolation_verification_report.json").read_text(encoding="utf-8")
        )
        assert report["overall_verified"] is True
        assert report["clean_workspace_check"]["passed"] is True
        assert report["negative_contaminated_workspace_check"]["passed"] is False
        assert report["negative_contaminated_workspace_check"]["violation_count"] >= 9

    def test_authorized_venv_runtime_symlinks_allowlisted_and_other_symlinks_flagged(
        self, tmp_path: Path, signatures: dict
    ) -> None:
        comm = build_raw_commission(_sample_v5_row())
        ws = materialize_clean_sample_workspace(comm, tmp_path / "ws_venv_ok")
        (ws / ".venv/bin").mkdir(parents=True)
        (ws / ".venv/bin/python").symlink_to(REPO_ROOT / ".venv/bin/python")
        (ws / ".venv/bin/python3").symlink_to("python")
        (ws / ".venv/lib").symlink_to(REPO_ROOT / ".venv/lib", target_is_directory=True)

        ok_res = verify_author_workspace_clean(ws, signatures, repo_root=REPO_ROOT, workspace_label="test://venv_ok")
        assert ok_res["passed"] is True, ok_res["violations"]
        assert ok_res["violation_count"] == 0

        # Direct symlink to resolved Python executable is also authorized for .venv/bin/python.
        (ws / ".venv/bin/python").unlink()
        (ws / ".venv/bin/python").symlink_to((REPO_ROOT / ".venv/bin/python").resolve())
        ok_resolved = verify_author_workspace_clean(
            ws, signatures, repo_root=REPO_ROOT, workspace_label="test://venv_resolved"
        )
        assert ok_resolved["passed"] is True, ok_resolved["violations"]

        # Unauthorized symlink path pointing to repo .venv/bin/python must still fail.
        (ws / "evidence/sneaky_python").symlink_to(REPO_ROOT / ".venv/bin/python")
        bad_path = verify_author_workspace_clean(ws, signatures, repo_root=REPO_ROOT, workspace_label="test://sneaky")
        assert bad_path["passed"] is False
        assert any(
            v["rule"] == "personal_path_leak" and v["path"] == "evidence/sneaky_python"
            for v in bad_path["violations"]
        )
        (ws / "evidence/sneaky_python").unlink()

        # Unauthorized personal target on .venv/bin/python or .venv/lib must fail.
        fake_user_bin = "/" + "Users" + "/alice_dev/evil_python"
        fake_user_lib = "/" + "Users" + "/alice_dev/evil_lib"
        (ws / ".venv/bin/python").unlink()
        (ws / ".venv/bin/python").symlink_to(fake_user_bin)
        (ws / ".venv/lib").unlink()
        (ws / ".venv/lib").symlink_to(fake_user_lib)
        bad_targets = verify_author_workspace_clean(
            ws, signatures, repo_root=REPO_ROOT, workspace_label="test://bad_targets"
        )
        assert bad_targets["passed"] is False
        assert bad_targets["violations_by_rule"].get("personal_path_leak") == 2
        assert find_personal_path_leaks(bad_targets) == []

        # Intermediate personal-path symlink chaining to repo .venv/bin/python must also fail.
        hop_dir = tmp_path / "Users" / "alice_hop"
        hop_dir.mkdir(parents=True)
        hop_link = hop_dir / "python_hop"
        hop_link.symlink_to(REPO_ROOT / ".venv/bin/python")
        (ws / ".venv/bin/python").unlink()
        (ws / ".venv/bin/python").symlink_to(hop_link)
        (ws / ".venv/lib").unlink()
        (ws / ".venv/lib").symlink_to(REPO_ROOT / ".venv/lib", target_is_directory=True)
        bad_hop = verify_author_workspace_clean(ws, signatures, repo_root=REPO_ROOT, workspace_label="test://bad_hop")
        assert bad_hop["passed"] is False
        assert any(
            v["rule"] == "personal_path_leak" and v["path"] == ".venv/bin/python"
            for v in bad_hop["violations"]
        )


class TestZeroPersonalPathsAndReadOnlySafety:
    def test_zero_personal_paths_in_all_phase0_outputs_and_tracked_files(self) -> None:
        tracked_files = [
            REPO_ROOT / "lci_bench/clean_intake.py",
            REPO_ROOT / "scripts/phase0_purge_and_restore.py",
            REPO_ROOT / "tests/lci_bench/test_phase0_purge.py",
        ]
        output_files = list(PHASE0_DIR.rglob("*")) + list(QUARANTINE_DIR.rglob("*"))
        for path in tracked_files + [p for p in output_files if p.is_file()]:
            text = path.read_text(encoding="utf-8", errors="replace")
            matches = PERSONAL_PATH_RE.findall(text)
            assert matches == [], f"Personal path leak in {sanitize_repo_path(path, REPO_ROOT)}: {matches}"

    def test_cli_pipeline_reproducible_in_isolated_temp_out(self, tmp_path: Path) -> None:
        p0_out = tmp_path / "phase0"
        q_out = tmp_path / "dev_eval_reference"
        # Pre-seed a stale file in sample_clean_workspace to prove re-runs purge stale artifacts.
        stale_file = p0_out / "sample_clean_workspace" / "stale_leftover.txt"
        stale_file.parent.mkdir(parents=True, exist_ok=True)
        stale_file.write_text("stale artifact from prior run\n", encoding="utf-8")

        report = run_phase0_pipeline(
            v5_csv=V5_CSV,
            snapshot_dir=SNAPSHOT_DIR,
            workbench_delivery_dir=DELIVERY_DIR,
            phase0_out=p0_out,
            quarantine_out=q_out,
            repo_root=REPO_ROOT,
        )
        assert not stale_file.exists(), "run_phase0_pipeline must clear sample_clean_workspace before materializing"
        assert report["isolation_verification"]["overall_verified"] is True
        assert report["restored_commissions_summary"]["total_raw_commissions"] == 1344
        assert report["quarantine_summary"]["prior_nominations_total"] == 32
        assert find_personal_path_leaks(report) == []

        # Confirm bit-for-bit reproducibility of restored_raw_commissions.jsonl and exclusions CSV.
        assert (p0_out / "restored_raw_commissions.jsonl").read_bytes() == (
            PHASE0_DIR / "restored_raw_commissions.jsonl"
        ).read_bytes()
        assert (p0_out / "exposure_and_cluster_exclusions.csv").read_bytes() == (
            PHASE0_DIR / "exposure_and_cluster_exclusions.csv"
        ).read_bytes()

    def test_sanitize_repo_path_never_exposes_personal_prefix(self) -> None:
        rel = sanitize_repo_path(V5_CSV, REPO_ROOT)
        assert not PERSONAL_PATH_RE.search(rel)
        assert rel == "../tiangong-lca-workbench/workspace/inbox/v5/process_tasks_v5.csv"
        manifest, _ = inventory_and_quarantine_delivery(DELIVERY_DIR, repo_root=REPO_ROOT)
        assert find_personal_path_leaks(manifest) == []
