"""Tests for neutral native-TIDAS store, FTS5 bilingual search, corpus isolation, and CLIs."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_EXP_DIR = str(Path(__file__).resolve().parents[2])
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.cli_corpus import dispatch_corpus_command
from lci_bench.cli_db import dispatch_db_command
from lci_bench.schemas import entity_key_str
from lci_bench.store import materialize_stage_workspace
from lci_bench.tests.fixtures import (
    FLOW_COMP_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    VER,
    make_flow,
    seed_base_db_and_corpus,
)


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


if __name__ == "__main__":
    unittest.main()
