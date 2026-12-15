## Mounted Capabilities & Commit (`TianGong-Native`)

- **Shared Neutral Workspace CLI & Contract (Layer 2)**:
  - Pure TypeScript / Node.js 24 neutral workspace CLI `.venv/bin/lci-ws` (`db search|list|get|trace-refs|diff`, `validate`, `stage`, `list-staged`, `save-manifest`, `commit`, `evidence list|search|toc|read-page|register|verify|fetch`).
  - Neutral reference docs under `docs/neutral/` (`DATABASE_OBJECTS_AND_FIELDS.md`, `WORKSPACE_CLI_AND_FORMAT.md`, `SUBMISSION_CONTRACT_AND_EXAMPLE.md`) and neutral JSON Schemas under `schemas/tidas/`.
  - Standard local scripting (`.venv/bin/python`, shell utilities, `.venv/bin/node`) for calculations, document/table inspection, and self-written checks.
- **TianGong Method Stack (Layer 3)**:
  - **Official Offline CLI (`.venv/bin/tiangong-lca`)**: Local `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` runtime with pure TypeScript Copy-on-Write workspace adapter for local dataset lookup, schema/methodology contracts, and validation (all remote writes disabled).
  - **TianGong Scientific & Domain CLI (`.venv/bin/tiangong-lci-tools`)**: Domain inspection and scientific feedback commands covering `flow`, `closure` (including optional `target-dispositions.json`, `allocation-ledger.json`, and `evidence-anchors.json` audits), `projection`, `impact-probe`, `evidence-table`, `evidence-table account`, and `evidence-pages`.
  - **TianGong Skills & Domain Guides**: `25` mounted TianGong Skills under `skills/` (`.agents/skills/`) — `16` adapted upstream operational Skills + `6` adapted retrieval/parsing Skills + `3` methodology Skills — paired with [docs/PRINCIPLES_AND_DATA_RULES.md](docs/PRINCIPLES_AND_DATA_RULES.md) and [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md).
- **Autonomy**: Solve the commission autonomously end-to-end using native host capabilities, the configured open research environment, shared neutral workspace tools, and mounted TianGong tools and Skills.
- **Validate & Commit**: For `candidate` commissions with local datasets staged under `staging/`, verify evidence digests, run validation, and commit locally (do not stage or commit on `report`-only commissions):
  ```sh
  .venv/bin/lci-ws evidence verify --json
  .venv/bin/lci-ws validate staging --json
  .venv/bin/lci-ws commit --json
  ```
