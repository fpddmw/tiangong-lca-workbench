## Execution Mode Protocol (`ModularRAG-LCA`)

This paradigm executes as three context-isolated sequential CLI stages sharing one stage budget:

1. **Stage 1 (`rag_retrieve`)**: Search `corpus/` using `.venv/bin/python -m lci_bench.cli_corpus` (`list`, `search`, `read-page`). Extract quantitative facts, `[Page N]` anchors, and missing-data flags to `.modular_rag/01_evidence.json`.
2. **Stage 2 (`rag_map`)**: Read `.modular_rag/01_evidence.json` and `public_goal.json`. Query `db/` via `.venv/bin/python -m lci_bench.cli_db` and `.venv/bin/tiangong-lca` to bind flow UUIDs, unit groups, compatible suppliers, and pre-revision candidates into `.modular_rag/02_mapping.json`.
3. **Stage 3 (`rag_model_commit`)**: Synthesize canonical TIDAS JSONs under `staging/` (and `submission_manifest.json` with `"schema": "lci-bench.submission-manifest.v1"` if needed), run voluntary checks (`.venv/bin/tiangong-lci-tools closure staging --json`, `cli_db check-closure`), and commit explicitly via:
   ```sh
   .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
   ```
