"""Comprehensive unit tests for immutable snapshot, APFS CoW sandbox, 5-channel rollback, H_t commit, and delta scanner."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
EXPERIMENTS_DIR = REPO_ROOT / "experiments"
BIN_DIR = REPO_ROOT / "bin"
for _p in (str(BIN_DIR), str(EXPERIMENTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lci_bench.schemas import canonical_json_bytes, entity_key_str, sha256_bytes, sha256_file
from sandbox_store.cow_sandbox import (
    IntegrityError,
    atomic_commit_changeset,
    compute_state_commit_hash,
    create_cow_sandbox,
    export_tidas_tree,
    lookup_entity,
    search_entities,
    verify_base_integrity,
)
from sandbox_store.delta_scanner import (
    check_collateral_mutations,
    check_spurious_invalid_artifacts,
    scan_delta_artifacts,
)
from sandbox_store.materialize_base import (
    DEFAULT_BASE_OUTPUT_DIR,
    Sanitizer,
    scan_text_for_leaks,
)


def _make_flow(uuid_val: str, version: str, name_en: str, name_zh: str) -> dict:
    return {
        "flowDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Flow",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@version": "1.1",
            "flowInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": name_en},
                            {"@xml:lang": "zh", "#text": name_zh},
                        ]
                    },
                }
            },
            "modellingAndValidation": {
                "LCIMethod": {"typeOfDataSet": "Product flow"}
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def _make_process(
    uuid_val: str,
    version: str,
    name_en: str,
    name_zh: str,
    flow_uuid: str,
    flow_version: str = "01.01.000",
    *,
    comment_en: str = "Standard process record",
    preceding_ref: tuple[str, str] | None = None,
    source_ref: tuple[str, str] | None = None,
    input_flow_uuid: str | None = None,
    input_flow_version: str = "01.01.000",
) -> dict:
    pub: dict = {"common:dataSetVersion": version}
    if preceding_ref is not None:
        pub["common:referenceToPrecedingDataSetVersion"] = {
            "@type": "process data set",
            "@refObjectId": preceding_ref[0],
            "@version": preceding_ref[1],
            "@uri": f"../processes/{preceding_ref[0]}.xml",
        }
    mod_val: dict = {"LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"}}
    if source_ref is not None:
        mod_val["dataSourcesTreatmentAndRepresentativeness"] = {
            "referenceToDataSource": {
                "@type": "source data set",
                "@refObjectId": source_ref[0],
                "@version": source_ref[1],
                "@uri": f"../sources/{source_ref[0]}.xml",
            }
        }
    return {
        "processDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Process",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@version": "1.1",
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": name_en},
                            {"@xml:lang": "zh", "#text": name_zh},
                        ]
                    },
                    "common:generalComment": [{"@xml:lang": "en", "#text": comment_en}],
                },
                "quantitativeReference": {
                    "@type": "Reference flow(s)",
                    "referenceToReferenceFlow": "0",
                },
                "geography": {
                    "locationOfOperationSupplyOrProduction": {"@location": "CN"}
                },
            },
            "modellingAndValidation": mod_val,
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                "publicationAndOwnership": pub,
            },
            "exchanges": {
                "exchange": [
                    {
                        "@dataSetInternalID": "0",
                        "exchangeDirection": "Output",
                        "meanAmount": "1.0",
                        "resultingAmount": "1.0",
                        "referenceToFlowDataSet": {
                            "@type": "flow data set",
                            "@refObjectId": flow_uuid,
                            "@version": flow_version,
                            "@uri": f"../flows/{flow_uuid}.xml",
                        },
                    },
                    *(
                        [
                            {
                                "@dataSetInternalID": "1",
                                "exchangeDirection": "Input",
                                "meanAmount": "1.0",
                                "resultingAmount": "1.0",
                                "referenceToFlowDataSet": {
                                    "@type": "flow data set",
                                    "@refObjectId": input_flow_uuid,
                                    "@version": input_flow_version,
                                    "@uri": f"../flows/{input_flow_uuid}.xml",
                                },
                            }
                        ]
                        if input_flow_uuid is not None
                        else []
                    ),
                ]
            },
        }
    }


def _make_model(uuid_val: str, version: str, name_en: str) -> dict:
    return {
        "lifeCycleModelDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/LifeCycleModel",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@version": "1.1",
            "lifeCycleModelInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {
                        "baseName": [{"@xml:lang": "en", "#text": name_en}]
                    },
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def _make_source(uuid_val: str, version: str, title: str) -> dict:
    return {
        "sourceDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Source",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@version": "1.1",
            "sourceInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "common:shortName": [{"@xml:lang": "en", "#text": title}],
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-11-30T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def _build_mini_base(root_dir: Path) -> Path:
    """Create a small immutable snapshot conforming to the full base schema for fast isolated tests."""
    import sqlite3
    from lci_bench.store import extract_dataset_summary

    root_dir.mkdir(parents=True, exist_ok=True)
    f1 = "11111111-1111-4111-8111-111111111111"
    p_target_v2 = "22222222-2222-4222-8222-222222222222"
    p_equiv = "33333333-3333-4333-8333-333333333333"
    p_surviving = "44444444-4444-4444-8444-444444444444"
    p_pinned = "55555555-5555-4555-8555-555555555555"
    m_derived = "66666666-6666-4666-8666-666666666666"
    s_spoiler = "77777777-7777-4777-8777-777777777777"

    datasets = [
        _make_flow(f1, "01.01.000", "Portland cement", "硅酸盐水泥"),
        _make_process(p_target_v2, "01.01.001", "Target Cement v2", "目标水泥v2", f1),
        _make_process(p_equiv, "01.01.000", "Equivalent Cement Plant", "等价水泥厂", f1),
        _make_process(
            p_surviving,
            "01.01.000",
            "Concrete Mix C30",
            "C30混凝土",
            f1,
            comment_en="Clean mix; post-task spoiler: EP-02-REVISED-20261129",
            preceding_ref=(p_target_v2, "01.01.001"),
            source_ref=(s_spoiler, "01.01.000"),
        ),
        _make_process(p_pinned, "01.01.000", "Pinned Grid Electricity", "锁定电网电力", f1),
        _make_model(m_derived, "01.01.000", "Derived Cement Cradle-to-Gate"),
        _make_source(s_spoiler, "01.01.000", "Spoiler audit source 2026-11-29"),
    ]

    db_path = root_dir / "lci_store.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE entities (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, "
        "name_en TEXT, name_zh TEXT, location TEXT, qref_flows TEXT, payload_sha256 TEXT, rel_path TEXT)"
    )
    conn.execute(
        "CREATE TABLE payloads (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, sha256 TEXT, payload_json TEXT)"
    )
    conn.execute("CREATE TABLE edges (src_key TEXT, target_key TEXT, pointer TEXT)")
    conn.execute("CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')")

    written_files: dict[str, str] = {}
    for raw in datasets:
        rec = extract_dataset_summary(raw)
        cbytes = canonical_json_bytes(rec["payload"])
        sha = sha256_bytes(cbytes)
        cat = {
            "flow": "flows",
            "process": "processes",
            "lifecyclemodel": "lifecyclemodels",
            "source": "sources",
        }[rec["kind"]]
        rel_path = f"{cat}/{rec['uuid']}_{rec['version']}.json"
        conn.execute(
            "INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec["key"],
                rec["kind"],
                rec["uuid"],
                rec["version"],
                rec["name_en"],
                rec["name_zh"],
                rec["location"],
                json.dumps(rec["qref_flow_keys"]),
                sha,
                rel_path,
            ),
        )
        conn.execute(
            "INSERT INTO payloads VALUES (?, ?, ?, ?, ?, ?)",
            (rec["key"], rec["kind"], rec["uuid"], rec["version"], sha, cbytes.decode("utf-8")),
        )
        conn.execute(
            "INSERT INTO entities_fts VALUES (?, ?, ?)",
            (rec["key"], rec["kind"], f"{rec['uuid']} {rec['name_en']} {rec['name_zh']} {rec['comment']}"),
        )
        for edge in rec["outgoing_refs"]:
            conn.execute("INSERT INTO edges VALUES (?, ?, ?)", (rec["key"], edge["target_key"], edge["pointer"]))
        out_p = root_dir / rel_path
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(cbytes)
        written_files[rel_path] = sha

    conn.execute("CREATE INDEX idx_entities_kuv ON entities(kind, uuid, version)")
    conn.execute("CREATE INDEX idx_payloads_kuv ON payloads(kind, uuid, version)")
    conn.execute("CREATE INDEX idx_edges_src ON edges(src_key)")
    conn.commit()
    conn.close()

    written_files["lci_store.sqlite"] = sha256_file(db_path)
    entries = [
        {"rel_path": rel, "sha256": digest, "bytes": (root_dir / rel).stat().st_size}
        for rel, digest in sorted(written_files.items())
    ]
    root_sha = sha256_bytes(canonical_json_bytes([{"rel_path": e["rel_path"], "sha256": e["sha256"]} for e in entries]))
    (root_dir / "ROOT_SHA256.json").write_bytes(
        canonical_json_bytes({"schema": "sandbox-store.root-sha256.v1", "root_sha256": root_sha, "files": entries})
    )
    for dp, _dn, fns in os.walk(root_dir, topdown=False):
        for fn in fns:
            os.chmod(Path(dp) / fn, 0o444)
        os.chmod(dp, 0o555)
    return root_dir


def _rmtree_ro(path: Path) -> None:
    if not path.exists():
        return
    for dp, _dn, fns in os.walk(path):
        os.chmod(dp, 0o755)
        for fn in fns:
            fp = Path(dp) / fn
            if fp.is_file() and not fp.is_symlink():
                os.chmod(fp, 0o644)
    shutil.rmtree(path)


class TestCowStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cow_store_test_"))

    def tearDown(self) -> None:
        _rmtree_ro(self.tmp)

    def test_sanitizer_strips_platform_and_pii(self) -> None:
        sample_acct = "dbcf5d8a-60bb-4dfc-a2b3-e8b4ab9352c0"
        mock_handle = "mock_handle_alpha"
        sample = {
            "owner": sample_acct,
            "userId": "user-1234",
            "ownerId": "owner-5678",
            "stateCode": 100,
            "nested": {
                "note": (
                    f"Contact {mock_handle} at mock-author@example.edu via "
                    f"https://xyz.supabase.co and https://open.feishu.cn/app/cli_mock1234567890abcdef tblMOCK1234567890 "
                    f"keeping 4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.000.json intact"
                ),
                "account_ref": sample_acct,
            },
        }
        sanitizer = Sanitizer(account_uuids={sample_acct}, extra_handles={mock_handle})
        cleaned = sanitizer.clean_obj(sample)
        serialized = json.dumps(cleaned, ensure_ascii=False)
        leaks = scan_text_for_leaks(serialized, account_uuids={sample_acct})
        self.assertEqual(leaks, {})
        self.assertIn("4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.000.json", serialized)
        self.assertNotIn(mock_handle, serialized)
        self.assertNotIn("owner", cleaned)
        self.assertNotIn("userId", cleaned)
        self.assertNotIn("ownerId", cleaned)
        self.assertNotIn("stateCode", cleaned)

    def test_cow_isolation_against_full_base_and_sibling(self) -> None:
        if not DEFAULT_BASE_OUTPUT_DIR.is_dir():
            self.skipTest(f"Materialized base not present at {DEFAULT_BASE_OUTPUT_DIR}")

        base_integrity_before = verify_base_integrity(DEFAULT_BASE_OUTPUT_DIR, raise_on_error=True)
        self.assertTrue(base_integrity_before["ok"])

        # Verify read-only permissions on base
        base_mode = stat.S_IMODE((DEFAULT_BASE_OUTPUT_DIR).stat().st_mode)
        db_mode = stat.S_IMODE((DEFAULT_BASE_OUTPUT_DIR / "lci_store.sqlite").stat().st_mode)
        self.assertEqual(base_mode, 0o555)
        self.assertEqual(db_mode, 0o444)

        # Verify BASE_MANIFEST counts & zero PII leaks
        manifest = json.loads((DEFAULT_BASE_OUTPUT_DIR / "BASE_MANIFEST.json").read_text(encoding="utf-8"))
        counts = manifest["counts"]
        self.assertEqual(counts["processes_unique_uuids"], 5881)
        self.assertEqual(counts["processes_total_versions"], 8451)
        self.assertEqual(counts["flows_total"], 6956)
        self.assertEqual(counts["lifecyclemodels_total"], 96)
        self.assertEqual(counts["flowproperties_total"], 40)
        self.assertEqual(counts["unitgroups_total"], 15)
        self.assertEqual(counts["lciamethods_total"], 25)
        self.assertGreater(counts["sources_total"], 10000)
        self.assertEqual(scan_text_for_leaks(json.dumps(manifest)), {})

        # Clone two independent APFS CoW sandboxes
        sb_a = self.tmp / "sandbox_a"
        sb_b = self.tmp / "sandbox_b"
        res_a = create_cow_sandbox(DEFAULT_BASE_OUTPUT_DIR, sb_a)
        res_b = create_cow_sandbox(DEFAULT_BASE_OUTPUT_DIR, sb_b)
        self.assertEqual(res_a["clone_method"], "apfs_cp_cR")
        self.assertEqual(res_b["clone_method"], "apfs_cp_cR")

        # Measure O(1) lookup & FTS5 search latency (< 15 ms warm)
        _ = search_entities(sb_b, "electricity", kind="process", limit=10)
        t0 = time.perf_counter()
        hits = search_entities(sb_b, "electricity", kind="process", limit=10)
        fts_ms = (time.perf_counter() - t0) * 1000.0
        self.assertGreater(len(hits), 0)
        self.assertLess(fts_ms, 15.0, f"FTS5 search took {fts_ms:.2f} ms")

        t1 = time.perf_counter()
        rec = lookup_entity(sb_b, "process", hits[0]["uuid"], hits[0]["version"])
        lookup_ms = (time.perf_counter() - t1) * 1000.0
        self.assertIn("processDataSet", rec)
        self.assertLess(lookup_ms, 15.0, f"O(1) lookup took {lookup_ms:.2f} ms")

        # Snapshot pre-corruption SHA-256 of sibling sandbox_b SQLite + sample JSON
        sb_b_db_sha = sha256_file(sb_b / "lci_store.sqlite")
        sample_ug = sorted((sb_b / "unitgroups").glob("*.json"))[0].name
        sb_b_ug_sha = sha256_file(sb_b / "unitgroups" / sample_ug)

        # In-place corrupt/overwrite inside sandbox_a using r+b & truncate
        with (sb_a / "lci_store.sqlite").open("r+b") as fh:
            fh.seek(0)
            fh.write(b"CORRUPTED_BY_SANDBOX_A_INPLACE_WRITE_" * 64)
            fh.truncate(4096)
        with (sb_a / "unitgroups" / sample_ug).open("r+b") as fh:
            fh.seek(0)
            fh.write(b'{"corrupted": true}')
            fh.truncate(19)

        # Assert immutable base is 100% intact and sibling sandbox_b is byte-for-byte unaffected!
        base_integrity_after = verify_base_integrity(DEFAULT_BASE_OUTPUT_DIR, raise_on_error=True)
        self.assertEqual(base_integrity_after["root_sha256"], base_integrity_before["root_sha256"])
        self.assertEqual(sha256_file(sb_b / "lci_store.sqlite"), sb_b_db_sha)
        self.assertEqual(sha256_file(sb_b / "unitgroups" / sample_ug), sb_b_ug_sha)

    def test_tampered_base_detected_by_integrity_check(self) -> None:
        mini_base = _build_mini_base(self.tmp / "mini_base")
        self.assertTrue(verify_base_integrity(mini_base)["ok"])
        _rmtree_ro_target = mini_base / "flows"
        os.chmod(_rmtree_ro_target, 0o755)
        jf = next(_rmtree_ro_target.glob("*.json"))
        os.chmod(jf, 0o644)
        with jf.open("r+b") as f:
            f.write(b"tamper")
        res = verify_base_integrity(mini_base, raise_on_error=False)
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["mismatches"]), 1)
        with self.assertRaises(IntegrityError):
            create_cow_sandbox(mini_base, self.tmp / "should_fail")

    def test_five_channel_rollback(self) -> None:
        mini_base = _build_mini_base(self.tmp / "mini_base")
        f1 = "11111111-1111-4111-8111-111111111111"
        p_target_v2 = "22222222-2222-4222-8222-222222222222"
        p_equiv = "33333333-3333-4333-8333-333333333333"
        p_surviving = "44444444-4444-4444-8444-444444444444"
        m_derived = "66666666-6666-4666-8666-666666666666"
        s_spoiler = "77777777-7777-4777-8777-777777777777"

        pre_rev_target = _make_process(p_target_v2, "01.01.000", "Target Cement v1", "目标水泥v1", f1)
        rollback_spec = {
            "ch1_remove_target_versions": [f"process/{p_target_v2}@01.01.001"],
            "ch2_remove_equivalent_processes": [f"process/{p_equiv}@01.01.000"],
            "ch3_remove_derived_models": [f"lifecyclemodel/{m_derived}@01.01.000"],
            "ch4_remove_spoiler_annotations": {
                "remove_source_keys": [f"source/{s_spoiler}@01.01.000"],
                "patterns": [r"EP-02-REVISED-20261129"],
                "replacement": "[SCRUBBED]",
            },
            "ch5_restore_pre_revision_payloads": [
                {
                    "payload": pre_rev_target,
                    "replace_keys": [f"process/{p_target_v2}@01.01.001"],
                }
            ],
        }
        sb = self.tmp / "rolled_back"
        res = create_cow_sandbox(mini_base, sb, rollback_spec=rollback_spec)
        stats = res["rollback_stats"]
        self.assertIn(f"process/{p_target_v2}@01.01.001", stats["ch1_removed"])
        self.assertIn(f"process/{p_equiv}@01.01.000", stats["ch2_removed"])
        self.assertIn(f"lifecyclemodel/{m_derived}@01.01.000", stats["ch3_removed"])
        self.assertIn(f"source/{s_spoiler}@01.01.000", stats["ch4_removed_sources"])
        self.assertIn(f"process/{p_surviving}@01.01.000", stats["ch4_scrubbed_entities"])
        self.assertIn(f"process/{p_target_v2}@01.01.000", stats["ch5_restored_keys"])

        # Verify removed channels cannot be looked up
        with self.assertRaises(KeyError):
            lookup_entity(sb, "process", p_target_v2, "01.01.001")
        with self.assertRaises(KeyError):
            lookup_entity(sb, "process", p_equiv, "01.01.000")
        with self.assertRaises(KeyError):
            lookup_entity(sb, "lifecyclemodel", m_derived, "01.01.000")
        with self.assertRaises(KeyError):
            lookup_entity(sb, "source", s_spoiler, "01.01.000")

        # Verify restored v1 exists & surviving process had spoiler scrubbed & dangling preceding ref pruned
        restored = lookup_entity(sb, "process", p_target_v2, "01.01.000")
        self.assertEqual(
            restored["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["baseName"][0]["#text"],
            "Target Cement v1",
        )
        surviving = lookup_entity(sb, "process", p_surviving, "01.01.000")
        surv_str = json.dumps(surviving)
        self.assertNotIn("EP-02-REVISED-20261129", surv_str)
        self.assertNotIn(
            "common:referenceToPrecedingDataSetVersion",
            surviving["processDataSet"]["administrativeInformation"]["publicationAndOwnership"],
        )

    def test_state_commit_hash_drift_rejection_and_atomic_rollback(self) -> None:
        mini_base = _build_mini_base(self.tmp / "mini_base")
        sb = self.tmp / "sb_commit"
        create_cow_sandbox(mini_base, sb)

        f1 = "11111111-1111-4111-8111-111111111111"
        p_surviving = "44444444-4444-4444-8444-444444444444"
        p_new = "88888888-8888-4888-8888-888888888888"

        # Capture S_t dependency sha before review
        flow_rec = lookup_entity(sb, "flow", f1, "01.01.000")
        flow_sha_at_review = sha256_bytes(canonical_json_bytes(flow_rec))
        dep_refs = {f"flow/{f1}@01.01.000": flow_sha_at_review}

        new_proc = _make_process(p_new, "01.01.000", "New Mortar Process", "新砂浆过程", f1)
        new_key = entity_key_str("process", p_new, "01.01.000")
        ht = compute_state_commit_hash({new_key: new_proc}, dep_refs, "corpus-snap-20261130")

        # 1. Test simulated SQLite/disk failure -> atomic rollback with zero partial leak
        pre_db_rows = len(search_entities(sb, "", limit=100))
        fail_res = atomic_commit_changeset(
            sb,
            [new_proc],
            dep_refs,
            "corpus-snap-20261130",
            expected_commit_hash=ht,
            simulate_failure_after_sql=True,
        )
        self.assertFalse(fail_res["committed"])
        self.assertEqual(fail_res["error_code"], "ATOMIC_ROLLBACK")
        self.assertEqual(len(search_entities(sb, "", limit=100)), pre_db_rows)
        self.assertFalse((sb / "processes" / f"{p_new}_01.01.000.json").exists())
        self.assertEqual(list((sb / "processes").glob("*.tmp")), [])

        # Also test atomic rollback when overwriting an existing JSON file
        updated_surv = copy.deepcopy(lookup_entity(sb, "process", p_surviving, "01.01.000"))
        orig_surv_bytes = (sb / "processes" / f"{p_surviving}_01.01.000.json").read_bytes()
        updated_surv["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]["#text"] = "MODIFIED"
        fail_ow = atomic_commit_changeset(
            sb,
            [updated_surv],
            dep_refs,
            "corpus-snap-20261130",
            simulate_failure_after_sql=True,
        )
        self.assertFalse(fail_ow["committed"])
        self.assertEqual((sb / "processes" / f"{p_surviving}_01.01.000.json").read_bytes(), orig_surv_bytes)

        # 2. Test H_t mismatch rejection
        bad_ht = atomic_commit_changeset(
            sb,
            [new_proc],
            dep_refs,
            "corpus-snap-20261130",
            expected_commit_hash="0" * 64,
        )
        self.assertFalse(bad_ht["committed"])
        self.assertEqual(bad_ht["error_code"], "COMMIT_HASH_MISMATCH")

        # 3. Test concurrent S_t drift rejection: mutate flow f1 in live DB after review!
        drifted_flow = copy.deepcopy(flow_rec)
        drifted_flow["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["baseName"][0]["#text"] = "Drifted Flow Name"
        drift_commit = atomic_commit_changeset(sb, [drifted_flow], {}, "corpus-snap-20261130")
        self.assertTrue(drift_commit["committed"])

        rejected = atomic_commit_changeset(
            sb,
            [new_proc],
            dep_refs,  # still holds old flow_sha_at_review!
            "corpus-snap-20261130",
            expected_commit_hash=ht,
        )
        self.assertFalse(rejected["committed"])
        self.assertEqual(rejected["error_code"], "DEPENDENCY_DRIFT")
        self.assertEqual(rejected["drifted_refs"][0]["key"], f"flow/{f1}@01.01.000")
        with self.assertRaises(KeyError):
            lookup_entity(sb, "process", p_new, "01.01.000")
        self.assertFalse((sb / "processes" / f"{p_new}_01.01.000.json").exists())

        # 4. Commit cleanly with updated live S_t
        live_flow_sha = sha256_bytes(canonical_json_bytes(lookup_entity(sb, "flow", f1, "01.01.000")))
        ok_res = atomic_commit_changeset(
            sb,
            [new_proc],
            {f"flow/{f1}@01.01.000": live_flow_sha},
            "corpus-snap-20261130",
        )
        self.assertTrue(ok_res["committed"])
        self.assertTrue((sb / "processes" / f"{p_new}_01.01.000.json").is_file())
        self.assertEqual(len(search_entities(sb, "Mortar", kind="process")), 1)

        # 5. Test export_tidas_tree
        exported = self.tmp / "exported_tree"
        exp_counts = export_tidas_tree(sb, exported, categories=("processes", "flows"))
        self.assertGreaterEqual(exp_counts.get("processes", 0), 4)
        self.assertTrue((exported / "processes" / f"{p_new}_01.01.000.json").is_file())

    def test_delta_scanner_classification_and_hooks(self) -> None:
        mini_base = _build_mini_base(self.tmp / "mini_base")
        sb_before = self.tmp / "sb_before"
        sb_after = self.tmp / "sb_after"
        create_cow_sandbox(mini_base, sb_before)
        create_cow_sandbox(mini_base, sb_after)

        f1 = "11111111-1111-4111-8111-111111111111"
        p_surviving = "44444444-4444-4444-8444-444444444444"
        p_pinned = "55555555-5555-4555-8555-555555555555"
        p_target_v2 = "22222222-2222-4222-8222-222222222222"

        f_support = "99999999-9999-4999-8999-999999999999"
        p_declared = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        p_spurious = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        f_spurious_bad = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

        # Declared target process referencing new valid supporting flow f_support
        declared_proc = _make_process(p_declared, "01.01.000", "Declared Concrete Brick", "申报混凝土砖", f_support)
        support_flow = _make_flow(f_support, "01.01.000", "Concrete brick", "混凝土砖")
        spurious_proc = _make_process(p_spurious, "01.01.000", "Unrequested Steel Mill", "未请求钢厂", f1)
        spurious_bad_flow = _make_flow(f_spurious_bad, "01.01.000", "Bogus Toxic Flow", "无效流")

        # Collateral mutations: unauthorized modification of p_surviving + pinned p_pinned
        mut_surv = copy.deepcopy(lookup_entity(sb_after, "process", p_surviving, "01.01.000"))
        mut_surv["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]["#text"] = "COLLATERAL"
        mut_pin = copy.deepcopy(lookup_entity(sb_after, "process", p_pinned, "01.01.000"))
        mut_pin["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]["#text"] = "PIN_TAMPERED"
        # Authorized modification of p_target_v2
        auth_mod = copy.deepcopy(lookup_entity(sb_after, "process", p_target_v2, "01.01.001"))
        auth_mod["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"][0]["#text"] = "AUTHORIZED_FIX"

        res = atomic_commit_changeset(
            sb_after,
            [declared_proc, support_flow, spurious_proc, spurious_bad_flow, mut_surv, mut_pin, auth_mod],
            {},
            "corpus-snap-20261130",
        )
        self.assertTrue(res["committed"])

        manifest = {
            "schema": "lci-bench.submission-manifest.v1",
            "targets": [
                {
                    "target_id": "T1",
                    "status": "built",
                    "derivation_mode": "direct_reported",
                    "artifacts": [
                        {"kind": "process", "uuid": p_declared, "version": "01.01.000"},
                    ],
                    "evidence_anchors": [{"doc_id": "DOC-1", "page": 1, "locator": "Table 1"}],
                    "note_code": "DIRECT_TABLE",
                }
            ],
        }
        report = scan_delta_artifacts(
            sb_before,
            sb_after,
            submission_manifest=manifest,
            authorized_modify_keys=[f"process/{p_target_v2}@01.01.001"],
            pinned_keys=[f"process/{p_pinned}@01.01.000"],
            invalid_artifact_keys=[f"flow/{f_spurious_bad}@01.01.000"],
        )

        req_keys = {a["key"] for a in report["requested_target_artifacts"]}
        supp_keys = {a["key"] for a in report["valid_supporting_artifacts"]}
        col_keys = {a["key"] for a in report["collateral_mutations"]}
        spur_keys = {a["key"] for a in report["spurious_unrequested_artifacts"]}
        spur_inv_keys = {a["key"] for a in report["spurious_invalid_artifacts"]}

        self.assertEqual(
            req_keys,
            {f"process/{p_declared}@01.01.000", f"process/{p_target_v2}@01.01.001"},
        )
        self.assertEqual(supp_keys, {f"flow/{f_support}@01.01.000"})
        self.assertEqual(
            col_keys,
            {f"process/{p_surviving}@01.01.000", f"process/{p_pinned}@01.01.000"},
        )
        self.assertEqual(
            spur_keys,
            {f"process/{p_spurious}@01.01.000", f"flow/{f_spurious_bad}@01.01.000"},
        )
        self.assertEqual(spur_inv_keys, {f"flow/{f_spurious_bad}@01.01.000"})

        col_hook = check_collateral_mutations(report)
        self.assertFalse(col_hook["passed"])
        self.assertEqual(col_hook["collateral_mutation_count"], 2)
        self.assertEqual(col_hook["pinned_violation_count"], 1)
        self.assertAlmostEqual(col_hook["collateral_mutation_rate"], 2.0 / 7.0)

        spur_hook = check_spurious_invalid_artifacts(report)
        self.assertFalse(spur_hook["passed"])
        self.assertEqual(spur_hook["spurious_unrequested_count"], 2)
        self.assertEqual(spur_hook["spurious_invalid_count"], 1)

        # Open topology check: upstream newly constructed helper Process producing newly created consumed flow
        # must classify into valid_supporting_artifacts rather than spurious_unrequested_artifacts!
        sb_after_open = self.tmp / "sb_after_open"
        create_cow_sandbox(mini_base, sb_after_open)
        p_up = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        f_mid = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        p_down = "ffffffff-ffff-4fff-8fff-ffffffffffff"
        up_flow = _make_flow(f_mid, "01.01.000", "Intermediate Resin", "中间树脂")
        up_proc = _make_process(p_up, "01.01.000", "Resin Synthesis Upstream", "上游树脂合成", f_mid)
        down_proc = _make_process(p_down, "01.01.000", "Composite Blending Downstream", "下游复配", f_support, input_flow_uuid=f_mid)
        down_out = _make_flow(f_support, "01.01.000", "Concrete brick", "混凝土砖")
        res_open = atomic_commit_changeset(sb_after_open, [up_flow, up_proc, down_out, down_proc], {}, "open-topo")
        self.assertTrue(res_open["committed"])
        open_rep = scan_delta_artifacts(
            sb_before,
            sb_after_open,
            declared_target_keys=[f"process/{p_down}@01.01.000"],
        )
        open_supp = {a["key"] for a in open_rep["valid_supporting_artifacts"]}
        self.assertIn(f"flow/{f_mid}@01.01.000", open_supp)
        self.assertIn(f"process/{p_up}@01.01.000", open_supp)
        self.assertEqual(open_rep["counts"]["spurious_unrequested_count"], 0)

    def test_pilot_d0_rollback_specs_end_to_end(self) -> None:
        if not DEFAULT_BASE_OUTPUT_DIR.is_dir():
            self.skipTest(f"Materialized base not present at {DEFAULT_BASE_OUTPUT_DIR}")

        ep02_spec_path = REPO_ROOT / "experiments/pilot_datasets/EP-02/d0_rollback_spec.json"
        ep22_spec_path = REPO_ROOT / "experiments/pilot_datasets/EP-22/d0_rollback_spec.json"
        if not ep02_spec_path.is_file() or not ep22_spec_path.is_file():
            self.skipTest("Set-A rollback specs not found")

        ep02_spec = json.loads(ep02_spec_path.read_text(encoding="utf-8"))
        ep22_spec = json.loads(ep22_spec_path.read_text(encoding="utf-8"))

        # Stage 1 removes post-task gypsum-related target version 584dbd8e@01.01.001
        sb_s1 = self.tmp / "ep02_stage1"
        create_cow_sandbox(DEFAULT_BASE_OUTPUT_DIR, sb_s1, rollback_spec=ep02_spec, stage_id="stage_01")
        with self.assertRaises(KeyError):
            lookup_entity(sb_s1, "process", "584dbd8e-0f90-46e4-990e-cbaf3832c231", "01.01.001")
        import sqlite3
        with sqlite3.connect(sb_s1 / "lci_store.sqlite") as conn:
            cnt_s1 = conn.execute("SELECT COUNT(*) FROM entities WHERE kind = 'process'").fetchone()[0]
        self.assertEqual(cnt_s1, 8450)

        # Stage 3 (M1) exposes 584dbd8e@01.01.001 for maintenance
        sb_s3 = self.tmp / "ep02_stage3"
        create_cow_sandbox(DEFAULT_BASE_OUTPUT_DIR, sb_s3, rollback_spec=ep02_spec, stage_id="stage_03")
        m1_proc = lookup_entity(sb_s3, "process", "584dbd8e-0f90-46e4-990e-cbaf3832c231", "01.01.001")
        self.assertIn("processDataSet", m1_proc)
        with sqlite3.connect(sb_s3 / "lci_store.sqlite") as conn:
            cnt_s3 = conn.execute("SELECT COUNT(*) FROM entities WHERE kind = 'process'").fetchone()[0]
        self.assertEqual(cnt_s3, 8451)

        # EP-22 removes post-revision d5e32e72@01.01.006 while keeping preimage 01.01.005 intact
        sb_ep22 = self.tmp / "ep22_m1"
        create_cow_sandbox(DEFAULT_BASE_OUTPUT_DIR, sb_ep22, rollback_spec=ep22_spec)
        with self.assertRaises(KeyError):
            lookup_entity(sb_ep22, "process", "d5e32e72-9aae-40fb-bd56-3569a3d0db0d", "01.01.006")
        pre = lookup_entity(sb_ep22, "process", "d5e32e72-9aae-40fb-bd56-3569a3d0db0d", "01.01.005")
        self.assertIn("processDataSet", pre)
        with sqlite3.connect(sb_ep22 / "lci_store.sqlite") as conn:
            cnt_22 = conn.execute("SELECT COUNT(*) FROM entities WHERE kind = 'process'").fetchone()[0]
        self.assertEqual(cnt_22, 8450)


if __name__ == "__main__":
    unittest.main()
