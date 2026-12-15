"""Unit and integration tests for Phase 4 formal benchmark dataset curation."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

import pytest

from lci_bench.clean_intake import (
    CANONICAL_CASE_DEV_SIGNATURES,
    FORBIDDEN_RAW_COMMISSION_KEYS,
    PERSONAL_PATH_RE,
    REPO_ROOT,
    _open_frozen_sqlite,
    find_personal_path_leaks,
    verify_author_workspace_clean,
    verify_raw_commission_digest,
)
from lci_bench.dataset_curation import (
    CATALOG_SCHEMA,
    COVERAGE_GAP_REPORT_SCHEMA,
    DEFAULT_PHASE4_OUT_REL_PATH,
    DEFAULT_UPSTREAM_WORKSPACE_REL_PATH,
    DOI_RE,
    FEISHU_ID_RE,
    FORMAL_COMMISSION_SCHEMA,
    FORMAL_DATASET_SEED,
    FUTURE_LEAKAGE_AUDIT_SCHEMA,
    PUBLIC_GOAL_SCHEMA,
    SECRET_RE,
    URL_RE,
    SnapshotGraphInspector,
    _strip_pii_row,
    assign_canonical_target_ids,
    load_exposure_exclusion_registry,
    load_snapshot_metadata,
    run_phase4_curation,
    sanitize_authentic_text,
)
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.use_replay import Replay
from lci_bench.work_orders import digest, document_sha256
from lci_bench.workspace_assets import asset_digests, files as workspace_asset_files, verify_assets

PHASE0_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase0"
DEV_REF_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "dev_eval_reference"
SNAPSHOT_DIR = REPO_ROOT / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
UPSTREAM_WS = (REPO_ROOT / DEFAULT_UPSTREAM_WORKSPACE_REL_PATH).resolve()
PHASE4_OUT = REPO_ROOT / DEFAULT_PHASE4_OUT_REL_PATH


@pytest.fixture(scope="module")
def catalog_json() -> dict:
    path = PHASE4_OUT / "formal_dataset_catalog.json"
    assert path.is_file(), f"Missing Phase 4 catalog: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def catalog_csv_rows() -> list[dict[str, str]]:
    path = PHASE4_OUT / "formal_dataset_catalog.csv"
    assert path.is_file()
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def reserve_csv_rows() -> list[dict[str, str]]:
    path = PHASE4_OUT / "reserve_commissions.csv"
    assert path.is_file()
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def exposure_registry() -> dict:
    return load_exposure_exclusion_registry(
        phase0_dir=PHASE0_DIR,
        dev_ref_dir=DEV_REF_DIR,
        repo_root=REPO_ROOT,
    )


def test_phase4_deliverables_exist_and_frozen_digests_valid(
    catalog_json: dict,
    catalog_csv_rows: list[dict[str, str]],
) -> None:
    expected_files = (
        "formal_dataset_catalog.csv",
        "formal_dataset_catalog.json",
        "reserve_commissions.csv",
        "source_clusters_and_exclusions.csv",
        "future_version_leakage_audit.json",
        "coverage_gap_report.md",
        "coverage_gap_report.json",
    )
    for fname in expected_files:
        assert (PHASE4_OUT / fname).is_file(), f"Missing deliverable {fname}"

    assert catalog_json["schema"] == CATALOG_SCHEMA
    assert catalog_json["selection_seed"] == FORMAL_DATASET_SEED
    assert catalog_json["total_formal_commissions"] == len(catalog_csv_rows)
    assert catalog_json["total_formal_commissions"] == len(catalog_json["commissions"])
    assert 1 <= catalog_json["total_formal_commissions"] <= 32

    # Verify snapshot pointer matches frozen d_full_20261130_readonly manifests
    snap_meta = load_snapshot_metadata(SNAPSHOT_DIR, repo_root=REPO_ROOT)
    assert catalog_json["snapshot_pointer"]["snapshot_id"] == "d_full_20261130_readonly"
    assert catalog_json["snapshot_pointer"]["root_sha256"] == snap_meta["root_sha256"]
    assert catalog_json["snapshot_pointer"]["base_manifest_sha256"] == snap_meta["base_manifest_sha256"]
    assert catalog_json["snapshot_pointer"]["sqlite_sha256"] == snap_meta["sqlite_sha256"]

    # Recompute dataset_sha256 from files on disk and verify exact match
    recomputed_entries = []
    for row in catalog_json["commissions"]:
        cid = row["commission_id"]
        pg_path = PHASE4_OUT / "raw_commissions" / cid / "public_goal.json"
        cm_path = PHASE4_OUT / "raw_commissions" / cid / "commission.json"
        assert pg_path.is_file()
        assert cm_path.is_file()
        assert document_sha256(pg_path) == row["public_goal_sha256"]
        assert document_sha256(cm_path) == row["commission_sha256"]
        pg_obj = json.loads(pg_path.read_text(encoding="utf-8"))
        cm_obj = json.loads(cm_path.read_text(encoding="utf-8"))
        assert pg_obj["schema"] == PUBLIC_GOAL_SCHEMA
        assert cm_obj["schema"] == FORMAL_COMMISSION_SCHEMA
        assert pg_obj["attached_materials"] == []
        recomputed_entries.append(
            {
                "commission_id": row["commission_id"],
                "class_code": row["class_code"],
                "original_request_id": row["original_request_id"],
                "raw_request_digest": row["raw_request_digest"],
                "public_goal_sha256": row["public_goal_sha256"],
                "commission_sha256": row["commission_sha256"],
            }
        )

    expected_dataset_sha = digest(
        {
            "schema": CATALOG_SCHEMA,
            "selection_seed": FORMAL_DATASET_SEED,
            "snapshot_id": snap_meta["snapshot_id"],
            "snapshot_root_sha256": snap_meta["root_sha256"],
            "snapshot_base_manifest_sha256": snap_meta["base_manifest_sha256"],
            "commissions": recomputed_entries,
        }
    )
    assert catalog_json["dataset_sha256"] == expected_dataset_sha


def test_deterministic_reproducibility(
    tmp_path: Path,
    catalog_json: dict,
    reserve_csv_rows: list[dict[str, str]],
) -> None:
    alt_out = tmp_path / "phase4_rerun"
    rerun_catalog = run_phase4_curation(
        phase0_dir=PHASE0_DIR,
        dev_ref_dir=DEV_REF_DIR,
        snapshot_dir=SNAPSHOT_DIR,
        upstream_workspace=UPSTREAM_WS,
        phase4_out=alt_out,
        seed=FORMAL_DATASET_SEED,
        repo_root=REPO_ROOT,
    )
    assert rerun_catalog["dataset_sha256"] == catalog_json["dataset_sha256"]
    assert [
        (r["commission_id"], r["original_request_id"], r["raw_request_digest"], r["public_goal_sha256"])
        for r in rerun_catalog["commissions"]
    ] == [
        (r["commission_id"], r["original_request_id"], r["raw_request_digest"], r["public_goal_sha256"])
        for r in catalog_json["commissions"]
    ]
    with (alt_out / "reserve_commissions.csv").open(encoding="utf-8-sig", newline="") as fh:
        rerun_reserves = list(csv.DictReader(fh))
    assert [r["original_request_id"] for r in rerun_reserves] == [
        r["original_request_id"] for r in reserve_csv_rows
    ]


def test_zero_overlap_with_phase0_quarantine_set_ab_and_case_dev(
    catalog_csv_rows: list[dict[str, str]],
    reserve_csv_rows: list[dict[str, str]],
    exposure_registry: dict,
) -> None:
    phase0_by_id = {r["task_id"]: r for r in exposure_registry["phase0_rows"]}

    all_selected = [("formal", r) for r in catalog_csv_rows] + [("reserve", r) for r in reserve_csv_rows]
    for bucket, row in all_selected:
        oid = row["original_request_id"]
        nd_cl = row["near_duplicate_cluster_id"]
        act_cl = row["activity_cluster_id"]
        f_uid = row["primary_flow_uuid"].lower().strip()
        p_key = row["target_process_key"]
        p_uid = p_key.split("/", 1)[1].split("@", 1)[0].lower() if "@" in p_key else ""
        act_low = row["activity_name_en"].strip().lower()

        # Zero Phase 0 quarantine or prior nomination overlap
        assert oid not in exposure_registry["quarantined_task_ids"], f"{bucket} {oid} quarantined!"
        assert oid not in exposure_registry["prior_nomination_v5_ids"], f"{bucket} {oid} prior v5 nom!"
        assert oid not in exposure_registry["prior_nomination_request_keys"], f"{bucket} {oid} prior nom!"
        assert nd_cl not in exposure_registry["quarantined_nd_clusters"], f"{bucket} {oid} quarantined nd!"
        assert act_cl not in exposure_registry["quarantined_activity_clusters"], f"{bucket} {oid} quarantined act!"
        if f_uid:
            assert f_uid not in exposure_registry["quarantined_flow_uuids"], f"{bucket} {oid} quarantined flow!"
            assert f_uid not in exposure_registry["case_flow_uuids"], f"{bucket} {oid} CASE flow!"
            assert f_uid not in exposure_registry["set_ab_episodes_by_uuid"], (
                f"{bucket} {oid} flow exposed in {exposure_registry['set_ab_episodes_by_uuid'][f_uid]}"
            )
        if p_uid:
            assert p_uid not in exposure_registry["case_process_uuids"], f"{bucket} {oid} CASE proc!"
            assert p_uid not in exposure_registry["set_ab_episodes_by_uuid"], (
                f"{bucket} {oid} proc exposed in {exposure_registry['set_ab_episodes_by_uuid'][p_uid]}"
            )

        for case_id, sig in CANONICAL_CASE_DEV_SIGNATURES.items():
            for pref in sig.get("activity_prefixes", ()):
                assert not act_low.startswith(pref), f"{bucket} {oid} matches {case_id} prefix {pref!r}"

        # Explicit cotton-ginning clone check
        assert "cotton, organic, ginning" not in act_low, f"Cotton ginning clone leaked: {oid}"

        # For v5 tasks, strictly require phase4_near_duplicate_cluster_clean == True
        if row["source_origin"] == "v5_raw_commission":
            p0 = phase0_by_id[oid]
            assert p0["partition"] == "formal_candidate_pool"
            assert p0["phase4_near_duplicate_cluster_clean"] == "True"


def test_strict_cross_commission_independence(
    catalog_json: dict,
    reserve_csv_rows: list[dict[str, str]],
) -> None:
    seen_ids: set[str] = set()
    seen_nd: set[str] = set()
    seen_act: set[str] = set()
    seen_flow_uuids: set[str] = set()
    seen_proc_uuids: set[str] = set()
    seen_defect: set[str] = set()

    # Check formal set + reserve set together so reserves have ZERO overlap with formal set or each other!
    for row in catalog_json["commissions"]:
        cid = row["commission_id"]
        cm_obj = json.loads(
            (PHASE4_OUT / "raw_commissions" / cid / "commission.json").read_text(encoding="utf-8")
        )
        oid = row["original_request_id"]
        assert oid not in seen_ids, f"Duplicate request id {oid}"
        seen_ids.add(oid)

        nd = row["near_duplicate_cluster_id"]
        assert nd not in seen_nd, f"Duplicate near_duplicate_cluster_id {nd}"
        seen_nd.add(nd)

        ac = row["activity_cluster_id"]
        assert ac not in seen_act, f"Duplicate activity_cluster_id {ac}"
        seen_act.add(ac)

        dc = row["source_defect_cluster"]
        assert dc not in seen_defect, f"Duplicate source_defect_cluster {dc}"
        seen_defect.add(dc)

        for fuid in cm_obj["clusters"]["target_flow_uuids"]:
            assert fuid not in seen_flow_uuids, f"Shared target flow UUID {fuid} across commissions!"
            seen_flow_uuids.add(fuid)

        for puid in cm_obj["clusters"]["target_process_uuids"]:
            assert puid not in seen_proc_uuids, f"Shared target process UUID {puid} across commissions!"
            seen_proc_uuids.add(puid)

    for rrow in reserve_csv_rows:
        oid = rrow["original_request_id"]
        assert oid not in seen_ids, f"Reserve overlaps formal/reserve request id {oid}"
        seen_ids.add(oid)
        assert rrow["near_duplicate_cluster_id"] not in seen_nd, (
            f"Reserve {oid} overlaps near_duplicate_cluster_id"
        )
        seen_nd.add(rrow["near_duplicate_cluster_id"])
        assert rrow["activity_cluster_id"] not in seen_act, f"Reserve {oid} overlaps activity_cluster_id"
        seen_act.add(rrow["activity_cluster_id"])
        fuid = rrow["primary_flow_uuid"].lower().strip()
        if fuid:
            assert fuid not in seen_flow_uuids, f"Reserve {oid} overlaps flow UUID {fuid}"
            seen_flow_uuids.add(fuid)
        pkey = rrow["target_process_key"]
        if "@" in pkey:
            puid = pkey.split("/", 1)[1].split("@", 1)[0].lower()
            assert puid not in seen_proc_uuids, f"Reserve {oid} overlaps process UUID {puid}"
            seen_proc_uuids.add(puid)


def test_exact_snapshot_existence_and_replay_probes(catalog_json: dict) -> None:
    con = _open_frozen_sqlite(SNAPSHOT_DIR / "lci_store.sqlite")
    replay = Replay(SNAPSHOT_DIR)
    try:
        for row in catalog_json["commissions"]:
            cid = row["commission_id"]
            cm_obj = json.loads(
                (PHASE4_OUT / "raw_commissions" / cid / "commission.json").read_text(encoding="utf-8")
            )
            pg_obj = json.loads(
                (PHASE4_OUT / "raw_commissions" / cid / "public_goal.json").read_text(encoding="utf-8")
            )

            # Verify raw v5 digest integrity if v5 origin
            if row["source_origin"] == "v5_raw_commission":
                assert verify_raw_commission_digest(pg_obj["commission"])

            # 100% exact target flow keys exist in frozen SQLite
            for fk in cm_obj["clusters"]["target_flow_keys"]:
                assert con.execute("SELECT 1 FROM entities WHERE key = ?", (fk,)).fetchone() is not None, (
                    f"{cid}: missing exact flow key {fk} in snapshot"
                )

            # Class-specific DB graph invariants
            if row["class_code"] == "B" and row["modeling_type"] == "废物处置":
                assert cm_obj["db_graph_context"]["primary_flow_type"].casefold() == "waste flow"
                assert cm_obj["db_graph_context"]["primary_direction"] == "Input"
            elif row["class_code"] in {"A", "C"}:
                assert cm_obj["db_graph_context"]["primary_flow_type"].casefold() == "product flow"
                assert cm_obj["db_graph_context"]["primary_direction"] == "Output"

            if row["class_code"] == "C":
                assert cm_obj["db_graph_context"]["existing_exact_supplier_count"] == 0
                assert cm_obj["db_graph_context"]["downstream_consumer_count"] >= 1
                probes = cm_obj["db_graph_context"]["replay_probes"]
                assert len(probes) >= 1, f"{cid}: Class C missing verified Replay probes"
                for probe in probes:
                    res = replay.probe(
                        {
                            "id": probe["id"],
                            "kind": probe["kind"],
                            "intent": "supply",
                            "consumer": probe["consumer"],
                            "via": probe["via"],
                        }
                    )
                    assert res["status"] == "unverified"
                    assert res["reason"] == "unresolved_supply"

            if row["class_code"] == "D":
                pkey = cm_obj["clusters"]["target_process_key"]
                assert pkey and con.execute("SELECT 1 FROM entities WHERE key = ?", (pkey,)).fetchone()
                assert cm_obj["db_graph_context"]["target_process_exists_exact"] is True
                # Verify all recorded Class D probes execute cleanly on baseline snapshot
                for probe in cm_obj["db_graph_context"]["replay_probes"]:
                    res = replay.probe(
                        {
                            "id": probe["id"],
                            "kind": probe["kind"],
                            "intent": "supply",
                            "consumer": probe["consumer"],
                            "via": probe["via"],
                        }
                    )
                    assert res["status"] == probe["pre_replay_status"]
                    assert res["reason"] == probe["pre_replay_reason"]
    finally:
        con.close()


def test_100_percent_clean_author_isolation_and_zero_hygiene_leaks(
    catalog_json: dict,
    exposure_registry: dict,
) -> None:
    signatures = exposure_registry["signatures"]

    for row in catalog_json["commissions"]:
        cid = row["commission_id"]
        pg_path = PHASE4_OUT / "raw_commissions" / cid / "public_goal.json"
        pg_obj = json.loads(pg_path.read_text(encoding="utf-8"))
        pg_text = pg_path.read_text(encoding="utf-8")

        # 1. verify_author_workspace_clean() must PASS with 0 violations on EVERY formal public_goal.json!
        with tempfile.TemporaryDirectory(prefix=f"test_p4_clean_{cid}_") as tmpdir:
            ws = Path(tmpdir) / cid
            ws.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pg_path, ws / "public_goal.json")
            res = verify_author_workspace_clean(ws, signatures, workspace_label=f"test://{cid}")
        assert res["passed"] is True, f"{cid} failed clean isolation: {res['violations']}"
        assert res["violation_count"] == 0

        # 2. Zero forbidden keys, zero URLs/DOIs, zero Feishu IDs, zero personal paths, zero secrets
        assert pg_obj["attached_materials"] == []
        assert not (set(pg_obj.keys()) & FORBIDDEN_RAW_COMMISSION_KEYS)
        assert not find_personal_path_leaks(pg_obj)
        assert not URL_RE.search(pg_text), f"Raw URL leaked in {cid}/public_goal.json"
        assert not DOI_RE.search(pg_text), f"Raw DOI leaked in {cid}/public_goal.json"
        assert not FEISHU_ID_RE.search(pg_text), f"Feishu ID leaked in {cid}/public_goal.json"
        assert not SECRET_RE.search(pg_text), f"Secret leaked in {cid}/public_goal.json"

    # 3. Scan EVERY generated file under runs/benchmark_v2/phase4/ for personal paths, secrets, Feishu IDs
    for out_file in sorted(PHASE4_OUT.rglob("*")):
        if not out_file.is_file():
            continue
        text = out_file.read_text(encoding="utf-8")
        assert not PERSONAL_PATH_RE.search(text), f"Personal path leak in {out_file.name}"
        assert not SECRET_RE.search(text), f"Secret leak in {out_file.name}"
        assert not FEISHU_ID_RE.search(text), f"Feishu ID leak in {out_file.name}"


def test_class_d_zero_future_version_leakage_live_and_synthetic(tmp_path: Path) -> None:
    # 1. Verify live Phase 4 future_version_leakage_audit.json
    audit = json.loads((PHASE4_OUT / "future_version_leakage_audit.json").read_text(encoding="utf-8"))
    assert audit["schema"] == FUTURE_LEAKAGE_AUDIT_SCHEMA
    assert audit["all_eligible_verified_zero_future_leakage"] is True
    assert audit["all_selected_formal_zero_future_leakage"] is True
    assert audit["candidates_with_future_versions_detected"] == 0
    assert audit["candidates_with_repaired_outputs_in_snapshot"] == 0

    selected_entries = [
        e for e in audit["entries"] if str(e.get("phase4_disposition", "")).startswith("selected_formal:")
    ]
    assert len(selected_entries) == audit["selected_formal_class_d_count"]
    for entry in selected_entries:
        assert entry["target_present_in_snapshot"] is True
        assert entry["future_versions_found"] == []
        assert entry["repaired_output_keys_in_snapshot"] == []
        assert entry["post_exclusion_future_versions_remaining"] == []
        assert entry["zero_future_leakage_verified"] is True

    # 2. Unit-test future-version detection & exclusion stripping on a synthetic multi-version SQLite DB
    synth_dir = tmp_path / "synth_snapshot"
    synth_dir.mkdir(parents=True, exist_ok=True)
    db_path = synth_dir / "lci_store.sqlite"
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE entities (key TEXT PRIMARY KEY, kind TEXT NOT NULL, uuid TEXT NOT NULL, "
        "version TEXT NOT NULL, name_en TEXT NOT NULL, name_zh TEXT NOT NULL, location TEXT NOT NULL, "
        "qref_flows TEXT NOT NULL, payload_sha256 TEXT NOT NULL, rel_path TEXT NOT NULL)"
    )
    con.execute(
        "CREATE TABLE payloads (key TEXT PRIMARY KEY, kind TEXT NOT NULL, uuid TEXT NOT NULL, "
        "version TEXT NOT NULL, sha256 TEXT NOT NULL, payload_json TEXT NOT NULL)"
    )
    con.execute("CREATE TABLE edges (src_key TEXT NOT NULL, target_key TEXT NOT NULL, pointer TEXT NOT NULL)")
    target_uid = "11111111-2222-3333-4444-555555555555"
    repaired_uid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    for key, kind, uid, ver in (
        (f"process/{target_uid}@01.00.000", "process", target_uid, "01.00.000"),
        (f"process/{target_uid}@01.01.000", "process", target_uid, "01.01.000"),
        (f"process/{target_uid}@01.01.001", "process", target_uid, "01.01.001"),
        (f"process/{repaired_uid}@01.01.000", "process", repaired_uid, "01.01.000"),
    ):
        con.execute(
            "INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (key, kind, uid, ver, "Test proc", "", "CN", "[]", "0" * 64, ""),
        )
        con.execute(
            "INSERT INTO payloads VALUES (?, ?, ?, ?, ?, ?)",
            (key, kind, uid, ver, "0" * 64, "{}"),
        )
    con.commit()
    con.close()

    with SnapshotGraphInspector(synth_dir) as inspector:
        res = inspector.audit_future_versions(
            "process",
            target_uid,
            "01.01.000",
            extra_repaired_uuids=(repaired_uid,),
        )
    assert res["target_present_in_snapshot"] is True
    assert res["older_snapshot_versions"] == [f"process/{target_uid}@01.00.000"]
    assert res["future_versions_found"] == [f"process/{target_uid}@01.01.001"]
    assert res["repaired_output_keys_in_snapshot"] == [f"process/{repaired_uid}@01.01.000"]
    assert set(res["initial_db_exclusions"]) == {
        f"process/{target_uid}@01.01.001",
        f"process/{repaired_uid}@01.01.000",
    }
    assert res["post_exclusion_future_versions_remaining"] == []
    assert res["post_exclusion_repaired_outputs_remaining"] == []
    assert res["zero_future_leakage_verified"] is True


def test_three_axis_preclassification_and_honest_coverage_gap_report(
    catalog_json: dict,
    catalog_csv_rows: list[dict[str, str]],
) -> None:
    valid_levels = {"simple", "complex"}
    ev_vals, mod_vals, db_vals = set(), set(), set()
    for row in catalog_csv_rows:
        assert row["evidence_complexity"] in valid_levels
        assert row["modeling_complexity"] in valid_levels
        assert row["db_complexity"] in valid_levels
        ev_vals.add(row["evidence_complexity"])
        mod_vals.add(row["modeling_complexity"])
        db_vals.add(row["db_complexity"])

    # Formal dataset must span BOTH routine (simple) and complex along all 3 axes!
    assert ev_vals == valid_levels
    assert mod_vals == valid_levels
    assert db_vals == valid_levels

    # Class A spans 8 distinct industrial sectors and both simple/complex on evidence & db
    class_a = catalog_json["class_summary"]["A"]
    assert class_a["formal_count"] == 8
    assert len(class_a["distinct_sectors"]) == 8
    assert set(class_a["complexity_counts"]["evidence_complexity"]) == valid_levels
    assert set(class_a["complexity_counts"]["db_complexity"]) == valid_levels

    # Coverage gap report honestly documents exact multi-product depletion & Class D audit
    cov_json = json.loads((PHASE4_OUT / "coverage_gap_report.json").read_text(encoding="utf-8"))
    cov_md = (PHASE4_OUT / "coverage_gap_report.md").read_text(encoding="utf-8")
    assert cov_json["schema"] == COVERAGE_GAP_REPORT_SCHEMA
    assert cov_json["dataset_sha256"] == catalog_json["dataset_sha256"]

    mp = cov_json["multi_product_v5_accounting"]
    assert mp["total_raw_v5_multi_product"] == 31
    assert mp["remaining_clean_multi_product_count"] == 1
    assert mp["remaining_clean_multi_product_task_ids"] == ["ACT-eafec122e31ff2029b3c2163"]
    assert mp["cotton_ginning_clones_excluded"] == 7
    assert mp["quarantined_sibling_excluded_task_ids"] == ["ACT-3702b7137489b3301d11bd9b"]
    assert "ACT-eafec122e31ff2029b3c2163" in cov_md
    assert "silicon tetrachloride production" in cov_md

    # Class B includes ACT-eafec122e31ff2029b3c2163
    class_b_ids = {r["original_request_id"] for r in catalog_csv_rows if r["class_code"] == "B"}
    assert "ACT-eafec122e31ff2029b3c2163" in class_b_ids

    # Class D excludes EP-02 gypsum (FZ-W0-DEFECT-WB-PR-0002) and ALL PAYWALL_CHECK items (P1/P2/P3),
    # promoting FZ-W0-DEFECT-WB-PR-0005 into FORMAL-D-01 with 8 POISONED_REPLACE formal commissions & 0 reserves.
    class_d_rows = [r for r in catalog_csv_rows if r["class_code"] == "D"]
    class_d_ids = {r["original_request_id"] for r in class_d_rows}
    assert len(class_d_rows) == 8
    assert "FZ-W0-DEFECT-WB-PR-0002" not in class_d_ids
    assert "P2-PAYWALL-P1" not in class_d_ids
    assert "P2-PAYWALL-P2" not in class_d_ids
    assert "P2-PAYWALL-P3" not in class_d_ids
    d01 = next(r for r in class_d_rows if r["commission_id"] == "FORMAL-D-01")
    assert d01["original_request_id"] == "FZ-W0-DEFECT-WB-PR-0005"
    assert d01["target_process_key"] == "process/44fa277c-7a2e-4732-b7a7-5f9f31cf6d29@01.01.001"
    assert all(r["sub_source"] == "maintenance_live_poisoned_replace" for r in class_d_rows)
    assert catalog_json["class_summary"]["D"]["formal_count"] == 8
    assert catalog_json["class_summary"]["D"]["reserve_count"] == 0
    cd_acct = cov_json["class_d_maintenance_accounting"]
    assert cd_acct["formal_poisoned_replace_count"] == 8
    assert cd_acct["remaining_class_d_reserves"] == 0
    assert cd_acct["promoted_to_formal_d01"] == "FZ-W0-DEFECT-WB-PR-0005"
    assert cd_acct["feishu_paywall_check_excluded_ids"] == [
        "P2-PAYWALL-P1",
        "P2-PAYWALL-P2",
        "P2-PAYWALL-P3",
    ]
    assert "FZ-W0-DEFECT-WB-PR-0002" in cov_md
    assert "P2-PAYWALL-P1" in cov_md
    assert "FZ-W0-DEFECT-WB-PR-0005" in cov_md
    assert "chen-si.docx" in cov_md


def test_explicit_canonical_target_ids_and_digest_parity(
    catalog_json: dict,
    catalog_csv_rows: list[dict[str, str]],
) -> None:
    assert len(catalog_json["commissions"]) == 32
    csv_by_id = {r["commission_id"]: r for r in catalog_csv_rows}
    for row in catalog_json["commissions"]:
        cid = row["commission_id"]
        pg_obj = json.loads(
            (PHASE4_OUT / "raw_commissions" / cid / "public_goal.json").read_text(encoding="utf-8")
        )
        cm_obj = json.loads(
            (PHASE4_OUT / "raw_commissions" / cid / "commission.json").read_text(encoding="utf-8")
        )

        # (a) Every target in all 32 public_goal.json & commission.json files has a non-empty unique target_id
        pg_targets = pg_obj["targets"]
        cm_targets = cm_obj["targets"]
        assert isinstance(pg_targets, list) and len(pg_targets) >= 1
        assert pg_targets == cm_targets
        tids = [t.get("target_id") for t in pg_targets]
        assert all(isinstance(tid, str) and tid.strip() == tid and len(tid) > 0 for tid in tids), (
            f"{cid}: invalid target_id(s): {tids}"
        )
        assert len(set(tids)) == len(tids), f"{cid}: duplicate target_ids: {tids}"
        assert "t_primary" in tids, f"{cid}: missing t_primary in {tids}"
        primary_entries = [t for t in pg_targets if t.get("primary")]
        assert len(primary_entries) == 1 and primary_entries[0]["target_id"] == "t_primary"

        if cid == "FORMAL-B-01":
            assert tids == ["t_primary", "t_coprod_co"]
        else:
            assert tids == ["t_primary"], f"{cid}: expected single t_primary, got {tids}"

        # Deterministic raw_request_digest parity across public_goal, commission, and catalog CSV/JSON
        expected_digest = row["raw_request_digest"]
        assert len(expected_digest) == 64
        assert pg_obj["raw_request_digest"] == expected_digest
        assert cm_obj["raw_request_digest"] == expected_digest
        assert csv_by_id[cid]["raw_request_digest"] == expected_digest
        if row["source_origin"] == "v5_raw_commission":
            assert verify_raw_commission_digest(pg_obj["commission"])
            assert pg_obj["commission"]["raw_request_digest"] == expected_digest
            assert pg_obj["commission"]["targets"] == pg_targets
        else:
            assert digest(pg_obj["commission"]) == expected_digest
            assert pg_obj["commission"]["target_id"] == "t_primary"


def test_public_goal_sanitization_hygiene_zero_artifacts(catalog_json: dict) -> None:
    forbidden_substrings = (
        "[Wave_0]",
        "[Wave_1]",
        "[Wave_2]",
        "[Wave_3]",
        "[Wave 0",
        "st=100",
        "st=0",
        "WB-PR-",
        "WB-BG-",
        "WB-RL-",
        "lca-workbench",
        "交 按",
        "由 核实",
        "交 纠正",
    )
    dangling_in_re = re.compile(r"\bin\s*$")

    for row in catalog_json["commissions"]:
        cid = row["commission_id"]
        pg_path = PHASE4_OUT / "raw_commissions" / cid / "public_goal.json"
        pg_text = pg_path.read_text(encoding="utf-8")
        pg_obj = json.loads(pg_text)

        for token in forbidden_substrings:
            assert token not in pg_text, f"{cid}/public_goal.json retains hygiene artifact {token!r}"

        # Check all string fields for dangling " in" endings (e.g. FORMAL-C-06 prior bug)
        def _walk_strings(obj: object, path: str = "$") -> None:
            if isinstance(obj, str):
                assert not dangling_in_re.search(obj), f"{cid} {path} ends with dangling ' in': {obj!r}"
            elif isinstance(obj, dict):
                for k, v in obj.items():
                    _walk_strings(v, f"{path}.{k}")
            elif isinstance(obj, list):
                for idx, item in enumerate(obj):
                    _walk_strings(item, f"{path}[{idx}]")

        _walk_strings(pg_obj)


def test_host_only_rubric_schema_excluded_from_workspace_assets() -> None:
    all_targets = [dst for _, dst in workspace_asset_files()]
    assert not any("rubric-card.schema.json" in dst for dst in all_targets)

    for paradigm_key in ("generic_native", "tiangong_native"):
        caps = get_paradigm_spec(paradigm_key).workspace_capabilities
        mounted_targets = [dst for _, dst in workspace_asset_files(**caps)]
        assert not any("rubric-card.schema.json" in dst for dst in mounted_targets), (
            f"Host-only rubric-card.schema.json leaked into {paradigm_key} workspace assets"
        )

    digests = asset_digests()
    assert len(digests) == 57
    assert "schemas/rubric-card.schema.json" not in digests
    assert verify_assets() == digests


def test_assign_canonical_target_ids_unit() -> None:
    single = assign_canonical_target_ids([{"uuid": "a" * 32, "primary": True, "产品": "urea"}])
    assert [t["target_id"] for t in single] == ["t_primary"]

    multi = assign_canonical_target_ids(
        [
            {"uuid": "1" * 32, "primary": True, "产品": "silicon tetrachloride"},
            {"uuid": "2" * 32, "primary": False, "产品": "carbon monoxide"},
            {"uuid": "3" * 32, "primary": False, "产品": "hydrogen chloride"},
        ]
    )
    assert [t["target_id"] for t in multi] == ["t_primary", "t_coprod_co", "t_coprod_hydrogen_chloride"]


def test_sanitize_authentic_text_and_pii_strip_unit() -> None:
    dirty = (
        "[Wave 0 优先替换｜05a WB-PR-0001] [Wave_0] 在役 st=100 负责人 /" + "Users" + "/alice/secret.md "
        "https://feishu.cn/base/reczz123456789 10.1016/j.ecolind.2022.108660 "
        "ou_0123456789abcdef0123456789abcdef 遵循 docs/data/rules.md "
        "交lca-workbench按实际 QRef 核验；由lca-workbench核实原始工艺；"
        "暂缓撤回至 st=0。产出=94be56d1-fe78-4bca-b9a2-a889056eedd7 "
        "rechargeable battery crude oil input=0.00426 | Build process for BG_BASIC_CHEMICALS_AUX in lca-workbench"
    )
    cleaned = sanitize_authentic_text(
        dirty,
        strip_uuids={"94be56d1-fe78-4bca-b9a2-a889056eedd7"},
    )
    assert not PERSONAL_PATH_RE.search(cleaned)
    assert not URL_RE.search(cleaned)
    assert not DOI_RE.search(cleaned)
    assert not FEISHU_ID_RE.search(cleaned)
    assert "94be56d1-fe78-4bca-b9a2-a889056eedd7" not in cleaned
    assert "docs/data/rules.md" not in cleaned
    assert "[Wave_0]" not in cleaned
    assert "st=100" not in cleaned
    assert "st=0" not in cleaned
    assert "WB-PR-" not in cleaned
    assert "交 按" not in cleaned
    assert "由 核实" not in cleaned
    assert "需按实际 QRef 核验" in cleaned
    assert "需核实原始工艺" in cleaned
    assert "暂缓撤回。" in cleaned
    assert not cleaned.endswith(" in")
    assert cleaned.endswith("for BG_BASIC_CHEMICALS_AUX")
    assert "rechargeable battery" in cleaned
    assert "crude oil input=0.00426" in cleaned

    row = {
        "需求ID": "FZ-W0-DEFECT-WB-PR-0001",
        "标题": "Gasoline",
        "认领人": "Alice",
        "assignee": "bob",
        "外部记录ID": "reczz123456789",
        "feishu_url": "https://feishu.cn/example",
        "建议归属轨道": "本人负责",
    }
    stripped = _strip_pii_row(row)
    assert set(stripped.keys()) == {"需求ID", "标题"}
