## Mounted Capabilities & Commit (`TianGong-Native-NoScientificFeedback`)

- **Mounted Environment**: Offline TianGong `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` CLI and basic object/corpus tools documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) and [docs/PRINCIPLES_AND_DATA_RULES.md](docs/PRINCIPLES_AND_DATA_RULES.md) (`.venv/bin/tiangong-lca` and `.venv/bin/tiangong-lci-tools` for `flow`, `evidence-table`, `evidence-pages`, `db`, `corpus`), the shared neutral workspace CLI `.venv/bin/lci-ws` (`db`, `evidence`, `stage`, `list-staged`, `save-manifest`, `validate`, `commit`), `docs/neutral/`, and `schemas/tidas/`, paired with all `25` TianGong `skills/`. Scientific feedback checkers (`closure`, `projection`, `impact-probe`, `evidence-table account`) are disabled in this ablation configuration.
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted tools and Skills.
- **Validate & Commit**: Stage outputs under `staging/` (and `submission_manifest.json` via `.venv/bin/lci-ws save-manifest` if needed), validate, and commit explicitly via:
  ```sh
  .venv/bin/lci-ws validate staging --json
  .venv/bin/lci-ws commit --json
  ```
