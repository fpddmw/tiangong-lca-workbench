## Mounted Capabilities & Commit (`Generic-Native`)

- **Shared Neutral Workspace CLI (`.venv/bin/lci-ws`)**: Pure TypeScript / Node.js 24 CLI mounted for neutral database inspection, validation, staging, commit, and evidence management:
  - Database queries & diff: `db search`, `db list`, `db get`, `db trace-refs`, `db diff`
  - Neutral validation: `validate` (TIDAS schema, required fields, exact references, unit dimensions, allocation sums, manifest/handoff and evidence SHA-256 digests)
  - Staging & local commit: `stage`, `list-staged`, `save-manifest`, `commit`
  - Evidence handling: `evidence list`, `evidence search`, `evidence toc`, `evidence read-page`, `evidence register`, `evidence verify`, `evidence fetch`
- **Neutral Reference Docs & Schemas**: Read `docs/neutral/DATABASE_OBJECTS_AND_FIELDS.md`, `docs/neutral/WORKSPACE_CLI_AND_FORMAT.md`, `docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md`, and the neutral JSON Schemas under `schemas/tidas/`.
- **Local Scripting**: Standard local tools (`.venv/bin/python`, shell utilities, `.venv/bin/node`) are available for calculations, document/table parsing, and self-written checks.
- **Baseline Boundary**: Specialized TianGong tools, domain Skills, and TianGong scientific feedback checkers are not mounted in this baseline.
- **Autonomy**: Solve the commission autonomously end-to-end using native host capabilities, the configured open research environment, and mounted neutral workspace tools and documentation.
- **Validate & Commit**: For `candidate` commissions with local datasets staged under `staging/`, validate and commit locally (do not stage or commit on `report`-only commissions):
  ```sh
  .venv/bin/lci-ws validate staging --json
  .venv/bin/lci-ws commit --json
  ```
