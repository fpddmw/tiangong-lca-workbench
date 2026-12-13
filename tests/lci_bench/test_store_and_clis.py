"""Tests for neutral native-TIDAS store, FTS5 bilingual search, corpus isolation, and CLIs."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_EXP_DIR = str(Path(__file__).resolve().parents[2])
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.cli_corpus import dispatch_corpus_command
from lci_bench.cli_db import dispatch_db_command
from lci_bench.schemas import KIND_TO_CATEGORY, atomic_write_json, entity_key_str
from lci_bench.store import TidasStore, materialize_stage_workspace
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    VER,
    make_flow,
    seed_base_db_and_corpus,
)
from sandbox_store.cow_sandbox import _upsert_record_sql


class TestStoreAndClis(unittest.TestCase):
    def test_materialization_strips_platform_fields_and_isolates_future_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root)
            stage_root = root / "stage1"
            materialize_stage_workspace(
                stage_root,
                source_db_dir=db_dir,
                source_corpus_dir=corpus_dir,
                visible_doc_ids=("DOC-001",),
                goal_payload={"target": "PCE production"},
                gated_writes=True,
                capabilities={"mount_tiangong_tools": True},
            )

            # Future doc must NOT be physically present in stage corpus
            self.assertFalse((stage_root / "corpus" / "docs" / "DOC-FUTURE.md").exists())
            docs_res = dispatch_corpus_command(stage_root, "list")
            self.assertEqual([d["doc_id"] for d in docs_res["documents"]], ["DOC-001"])

            # Page search and read-page work cleanly
            hits = dispatch_corpus_command(stage_root, "search", query="monomer")
            self.assertEqual(len(hits["hits"]), 1)
            self.assertEqual(hits["hits"][0]["page"], 2)
            p2 = dispatch_corpus_command(stage_root, "read-page", doc_id="DOC-001", page=2)
            self.assertIn("Waterglass binder", p2["content"])

            # Bilingual FTS5 search & exact get verify stripped platform fields
            zh_hits = dispatch_db_command(stage_root, "search", query="水玻璃")
            self.assertTrue(any(r["uuid"] == FLOW_PROD_UUID for r in zh_hits["results"]))
            got = dispatch_db_command(stage_root, "get", kind="process", uuid_val=PROC_BASE_UUID, version=VER)
            self.assertNotIn("owner", got["dataset"])
            self.assertNotIn("stateCode", got["dataset"])

            # Reference trace works
            refs = dispatch_db_command(stage_root, "trace-refs", kind="process", uuid_val=PROC_BASE_UUID, version=VER)
            self.assertTrue(any(e["target_key"] == entity_key_str("flow", FLOW_PROD_UUID, VER) for e in refs["outgoing"]))

            # Direct put is forbidden in gated mode, while stage succeeds
            comp_flow = make_flow(FLOW_COMP_UUID, "PCE monomer", "聚羧酸单体")
            with self.assertRaises(PermissionError):
                dispatch_db_command(stage_root, "put", payload=comp_flow)
            staged = dispatch_db_command(stage_root, "stage", payload=comp_flow)
            self.assertTrue(staged["staged"])
            self.assertEqual(len(dispatch_db_command(stage_root, "list-staged")["staged"]), 1)

    def test_tidas_store_reads_cow_sqlite_and_open_pool_v2_materialization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_dir, corpus_dir = seed_base_db_and_corpus(root)

            # 1. Build CoW lci_store.sqlite without exporting JSONs -> TidasStore queries SQLite directly
            sb_dir = root / "cow_sb"
            sb_dir.mkdir(parents=True)
            conn = sqlite3.connect(sb_dir / "lci_store.sqlite")
            conn.execute(
                "CREATE TABLE entities (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, "
                "name_en TEXT, name_zh TEXT, location TEXT, qref_flows TEXT, payload_sha256 TEXT, rel_path TEXT)"
            )
            conn.execute(
                "CREATE TABLE payloads (key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, sha256 TEXT, payload_json TEXT)"
            )
            conn.execute("CREATE TABLE edges (src_key TEXT, target_key TEXT, pointer TEXT)")
            conn.execute("CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')")
            for rec in TidasStore(db_dir).load_all().values():
                cat = KIND_TO_CATEGORY[rec["kind"]]
                _upsert_record_sql(conn, rec, f"{cat}/{rec['uuid']}_{rec['version']}.json")
            conn.commit()
            conn.close()

            cow_store = TidasStore(sb_dir)
            self.assertTrue(cow_store._uses_cow_sqlite)
            got = cow_store.get("process", PROC_BASE_UUID, VER)
            self.assertEqual(got["processDataSet"]["processInformation"]["dataSetInformation"]["common:UUID"], PROC_BASE_UUID)
            refs = cow_store.trace_refs("process", PROC_BASE_UUID, VER)
            self.assertTrue(any(e["target_key"] == entity_key_str("flow", FLOW_PROD_UUID, VER) for e in refs["outgoing"]))
            self.assertIn(entity_key_str("process", PROC_BASE_UUID, VER), cow_store.load_all())

            # 2. v2 temporally_scoped_open_pool materializes background pool + excludes future docs
            bg_dir = root / "bg_pool"
            (bg_dir / "docs").mkdir(parents=True)
            (bg_dir / "docs" / "DOC-BG-01.md").write_text("[Page 1]\nBackground industrial report.", encoding="utf-8")
            atomic_write_json(
                bg_dir / "catalog.json",
                {"documents": [{"doc_id": "DOC-BG-01", "title": "BG report", "parsed_pages": 1}]},
            )
            cfg = {
                "schema": "lci-bench.visible-corpus-config.v2",
                "corpus_mode": "temporally_scoped_open_pool",
                "mount_clean_background_pool": True,
                "excluded_future_or_leaked_doc_ids": ["DOC-FUTURE"],
                "stage_local_corpus_doc_ids": ["DOC-001"],
            }
            stage_open = root / "stage_open"
            materialize_stage_workspace(
                stage_open,
                source_db_dir=sb_dir,
                source_corpus_dir=corpus_dir,
                visible_corpus_config=cfg,
                background_corpus_dir=bg_dir,
                goal_payload={"target": "Open corpus test"},
                gated_writes=True,
            )
            self.assertFalse((stage_open / "corpus" / "docs" / "DOC-FUTURE.md").exists())
            self.assertTrue((stage_open / "corpus" / "docs" / "DOC-BG-01.md").exists())
            self.assertTrue((stage_open / "corpus" / "docs" / "DOC-001.md").exists())
            self.assertTrue(TidasStore(stage_open / "db")._uses_cow_sqlite)

            # Fail closed when mount_clean_background_pool=True and no valid pool exists
            with self.assertRaises(ValueError):
                materialize_stage_workspace(
                    root / "stage_missing_bg",
                    source_db_dir=sb_dir,
                    source_corpus_dir=corpus_dir,
                    visible_corpus_config=cfg,
                    background_corpus_dir=root / "nonexistent_bg_pool",
                    goal_payload={"target": "Open corpus fail-closed test"},
                    gated_writes=True,
                )


if __name__ == "__main__":
    unittest.main()
