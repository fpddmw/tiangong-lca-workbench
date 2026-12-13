## Mounted Capabilities & Commit (`Generic-Native`)

- **Mounted Environment**: Standard offline Python (`.venv/bin/python`), read-only workspace inputs (`corpus/`, `db/`, `schemas/`), and neutral stage I/O (`.venv/bin/python -m lci_bench.cli_corpus`, `.venv/bin/python -m lci_bench.cli_db` `search`/`list`/`get`/`validate-schema`/`stage`/`save-manifest`/`list-staged`). Specialized TianGong tools, scientific feedback checkers, and domain Skills are not mounted in this baseline.
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted workspace files.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
