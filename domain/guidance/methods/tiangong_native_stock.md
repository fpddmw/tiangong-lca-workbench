## Mounted Capabilities & Commit (`TianGong-Native-Stock`)

- **Mounted Environment**: Full TianGong offline CLI and scientific feedback tools documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) (`.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools`), plus the 16 localized upstream TianGong `skills/` only (excluding the 3 study workflow Skills and topic references).
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted tools and Skills.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
