## Mounted Capabilities & Commit (`Generic-Native`)

- **Available Environment**: Standard offline Python (`.venv/bin/python`), read-only workspace inputs (`corpus/`, `db/`, `schemas/`), and neutral stage I/O (`python3 -m lci_bench.cli_corpus`, `python3 -m lci_bench.cli_db` basic `search`/`list`/`get`/`stage`/`validate-schema`). TianGong specialized CLI, checking tools, and Skills are intentionally not mounted in this baseline.
- **Autonomy**: Plan, extract evidence, perform calculations, validate JSON outputs, and model end-to-end using standard Python and workspace files.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
