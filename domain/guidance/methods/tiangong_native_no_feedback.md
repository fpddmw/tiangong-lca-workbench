## Mounted Capabilities & Commit (`TianGong-Native-NoScientificFeedback`)

- **Mounted Environment**: Offline TianGong CLI and basic object/corpus tools (`.venv/bin/tiangong-lca` and `.venv/bin/tiangong-lci-tools` for `flow`, `evidence-table`, `evidence-pages`, `db`, `corpus`) paired with all 19 TianGong `skills/`. Scientific feedback checkers (`closure`, `projection`, `impact-probe`, `cli_db check-closure`) are disabled in this ablation configuration.
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted tools and Skills.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
