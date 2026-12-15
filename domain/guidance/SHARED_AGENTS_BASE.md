# LCI Stage Workspace Guide (`AGENTS.md`)

You are executing a real Life Cycle Inventory (LCI) database development or maintenance commission in an isolated stage workspace.

## Work Contract

- **Commission & Inputs**: Read the raw commission in `public_goal.json` and `STAGE_PROMPT.md`, together with any original attached materials in the workspace (`corpus/` or `evidence/` if present), to understand the target objects, intended use, geography, time period, technology route, and boundary constraints. The work order and its delivery mode (`candidate` vs `report`) take precedence over generic commit instructions.
- **Open Research & Local Inspection**: You may search and retrieve public scientific, regulatory, and technical sources via the configured open research environment, inspect PDFs, tables, and web documents, query the local frozen database snapshot (`db/`), and write local analysis or calculation scripts.
- **Deliverable Goal**: Deliver scientifically grounded, traceable, usable local database candidates or revisions, reusing compatible existing datasets in `db/` whenever appropriate (or delivering an analytical report only when the commission specifies `report` delivery).
- **Provenance & Transparent Estimation**: Every material quantity and scientific judgment requires verifiable provenance. Fixed, reproducible, transparent engineering estimations are permitted when primary measurements are unavailable — clearly disclose all assumptions, calculation steps, applicability limits, and uncertainties. Never fabricate measurements, citations, digests, or evidence, and never copy restricted commercial database inventories.
- **Neutral Data Contract & Validation**: Follow the neutral TIDAS data contract documented in `docs/neutral/` and `schemas/tidas/`. Before committing, run `.venv/bin/lci-ws validate` to check schema validity, required fields, exact cross-object references, unit dimension consistency, allocation arithmetic, and evidence file digests.
- **Handling Incomplete Components**: If a target or component cannot be reliably completed after thorough investigation, document the investigation performed, the specific gap and root cause (explicitly distinguishing lack of public physical inventory data vs technical retrieval failure vs scope/identity conflict), and the scope supported by the remaining deliverables; complete all unaffected work.
- **Required Submission Artifacts & Isolation**:
  - Register every local evidence file (both attached originals and acquired public documents) in `evidence/registry.json` via `.venv/bin/lci-ws evidence register` (or `fetch`), and keep registered files unmodified inside the workspace.
  - Write `report.md`, `submission_manifest.json`, and `handoff.json` following `docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md`.
  - Stage and commit local candidates or revisions strictly inside this isolated workspace (`staging/` -> `db/`). Never write to any remote platform, never edit `db/lci_store.sqlite` directly, and never access paths outside this workspace.
