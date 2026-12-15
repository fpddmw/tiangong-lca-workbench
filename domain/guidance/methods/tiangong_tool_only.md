## Mounted Capabilities & Commit (`TianGong-Tool-Only`)

- **Mounted Environment**: Full TianGong offline `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` CLI and scientific feedback tools documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) and [docs/PRINCIPLES_AND_DATA_RULES.md](docs/PRINCIPLES_AND_DATA_RULES.md) (`.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools` covering `flow`, `closure`, `projection`, `impact-probe`, `evidence-table`, `evidence-pages`, `db`, `corpus`), plus the shared neutral workspace CLI `.venv/bin/lci-ws` (`db`, `evidence`, `stage`, `list-staged`, `save-manifest`, `validate`, `commit`), `docs/neutral/`, and `schemas/tidas/`. Domain Skills are not mounted in this configuration.
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted tools.
- **Validate & Commit**: Stage outputs under `staging/` (and `submission_manifest.json` via `.venv/bin/lci-ws save-manifest` if needed), validate, and commit explicitly via:
  ```sh
  .venv/bin/lci-ws validate staging --json
  .venv/bin/lci-ws commit --json
  ```
