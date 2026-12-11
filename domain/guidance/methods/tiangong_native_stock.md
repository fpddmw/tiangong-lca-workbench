## Mounted Capabilities & Commit (`TianGong-Native-Stock`)

- **Available Capabilities**: TianGong domain tools ([docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md)) paired with the upstream stock TianGong `skills/` only (without distilled shared scientific `references/`).
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
