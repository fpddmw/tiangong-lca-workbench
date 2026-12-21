# Public Operational Capabilities for LCI Production

This document describes the neutral, publicly shared tools, interfaces, formats, and output conventions available in this workspace. It covers **how** to inspect schemas, query existing data, validate files, run local calculations, acquire public documents, and package reproducible outputs. Modeling choices (flow selection, proxy substitution, multi-product allocation, cut-off rules, and iterative refinement strategy) are left entirely to your own scientific judgment and the active task brief (`task.md`).

> **Scope & Priority**: Always follow the objectives, functional unit, system boundary, indicator scope, and constraints stated in `task.md` and the files under `inputs/`. Do not fabricate missing activity data, emission factors, or calculation outputs.

---

## 1. Installed CLIs and Read-Only Database Queries

Before querying remote datasets or running local tools, inspect the installed CLI help and version directly:

```sh
tiangong-lca --version
tiangong-lca --help
tiangong-lca dataset --help
```

### Read-Only Discovery and Exact Readback

Use typed `dataset <type> <action>` commands (types: `flow`, `process`, `model`, `source`, `contact`, `flowproperty`, `unitgroup`, `lciamethod`). Always inspect `<action> --help --json` for exact supported options and result structure.

```sh
# Search published background candidates (--scope public applies to search, not get)
tiangong-lca dataset process search --query "<keywords>" --scope public --state 100 --limit 10 --output search.json --json
tiangong-lca dataset flow search --query "<keywords>" --scope public --limit 10 --output flow-search.json --json
tiangong-lca dataset model search --query "<keywords>" --scope public --limit 10 --output model-search.json --json

# Exact version readback and metadata inspection
tiangong-lca dataset process get --id <uuid> --version <ver> --output proc.json --json
tiangong-lca dataset process versions --id <uuid> --json
tiangong-lca dataset process list-references --id <uuid> --version <ver> --json
tiangong-lca dataset flow get --id <flow_uuid> --version <ver> --output flow.json --json
tiangong-lca dataset flowproperty get --id <fp_uuid> --version <ver> --output fp.json --json
tiangong-lca dataset unitgroup get --id <ug_uuid> --version <ver> --output ug.json --json

# Read published LCI or LCIA results for an exact Process version (if available)
tiangong-lca dataset process get-result --id <uuid> --version <ver> --kind lci --output proc-lci.json --json
tiangong-lca dataset process get-result --id <uuid> --version <ver> --kind lcia --output proc-lcia.json --json
```

Operational notes:
- Do not write, save, submit, or publish datasets to remote services unless explicitly authorized in the task brief.
- Do not pass `--scope public` to `get` commands.
- Always inspect `status`, `outcome`, `completeness`, and `error` in the JSON envelope; a search response with a finite `--limit` is bounded, and an empty result or transport/auth error does not prove non-existence.
- When verifying units, trace `flow` → `flowproperty` → `unitgroup` rather than inferring units from display names alone.
- Record the access timestamp, exact UUID, and exact version of every external dataset read and used.

---

## 2. TIDAS Schema Contracts and Local Validation

Local contract lookup and validation do not require remote writes or login:

```sh
# Fetch canonical schema, methodology, and public ruleset for a dataset type
tiangong-lca dataset process contract --include schema,methodology,ruleset --output process-contract.json --json
tiangong-lca dataset flow contract --include schema,methodology,ruleset --output flow-contract.json --json
tiangong-lca dataset model contract --include schema,methodology,ruleset --output model-contract.json --json

# Validate a local canonical dataset JSON file
tiangong-lca dataset process validate --input process.json --json
tiangong-lca dataset flow validate --input flow.json --json
tiangong-lca dataset model validate --input model.json --json

# Optional local structural diff between two canonical versions
tiangong-lca dataset process diff --help --json
```

---

## 3. Local Model Preparation, Calculation, and Result Extraction

### Checking the Local Calculation Engine

Check whether the local numerical engine and LCIA characterization factor cache are installed and ready:

```sh
tiangong-lca setup model-calculation --check --json
```

Do **not** invoke the `tiangong-lca study` command family (which includes cloud/project write operations) for local offline calculations. Use the three-step local calculation pipeline below:

1. **Prepare** (`dataset model prepare`): resolves local model/process/flow/flowproperty/unitgroup files and optional background LCI files into a complete `lca.model-input.v1` JSON file. Set `"allowRemoteLookup": false` for strictly offline preparation.
2. **Calculate** (`dataset model calculate`): runs the local solver (`model_calculate`) against the installed LCIA static cache and writes a new output directory containing `prepared.json`, `result.json`, and `summary.json`.
3. **Extract results** (`calculation get`, `calculation result`, `calculation compare`): exports LCIA scores, LCI inventory, process activity levels, or process contributions from a completed local Run directory.

```sh
tiangong-lca dataset model prepare --input request.json --output model-input.json --json
tiangong-lca dataset model calculate --file model-input.json --output-dir run --json
tiangong-lca calculation get --dir run --json
tiangong-lca calculation result --dir run --kind lcia --output run/lcia_25.json --json
tiangong-lca calculation result --dir run --kind lci --output run/lci.json --json
tiangong-lca calculation result --dir run --kind activities --output run/activities.json --json
tiangong-lca calculation result --dir run --kind contributions --output run/contributions.json --json
```

### Common Local Engine Errors & Diagnostics

| Outcome / Error | Meaning |
|---|---|
| `study_exchange_limit` | Model exchange count exceeds default engine budget (`limits.maxExchanges`, default `4096`); raise `limits.maxExchanges` in `request.json` if needed within host limits. |
| `study_consumed_reference_unsupported` | A connected downstream reference exchange uses an unsupported consumed-reference pattern in the current local solver. |
| `PROCESS_RESULT_UNAVAILABLE` | Remote process metadata exists, but `get-result --kind lci` is unavailable for that version. |
| Empty LCI (`nonzeroCount == 0`) | `get-result` succeeded with zero non-zero elementary flows; verify before linking as a background process. |
| `preparedArtifactSha256` / `modelHash` mismatch | `result.json` does not match the exact `prepared.json` bytes; re-run `calculate` into a clean directory. |

### Minimal Domain-Unrelated Toy Example

The minimal synthetic JSON files below illustrate only the **technical file structure** required by `dataset model prepare` → `calculate` → `calculation result` (one abstract 1 kg product output with one 1 kg elementary emission evaluated under one installed EF 3.1 method, completely unrelated to any real industry):

- `request.json` (paths are resolved relative to `request.json`):

```json
{
  "model": { "file": "model.json" },
  "datasets": [
    { "file": "process.json" },
    { "file": "product-flow.json" },
    { "file": "elementary-flow.json" },
    { "file": "flow-property.json" },
    { "file": "unit-group.json" }
  ],
  "methods": [
    { "id": "6209b35f-9447-40b5-b68c-a1099e3674a0", "version": "01.00.000" }
  ],
  "amount": 1,
  "cutoffs": [],
  "allowRemoteLookup": false
}
```

- Minimal dataset skeleton roles:
  - `unit-group.json` (`unitGroupDataSet`): defines reference unit `0` (`"name": "kg"`, `"meanValue": "1"`).
  - `flow-property.json` (`flowPropertyDataSet`): references the unit group UUID/version.
  - `product-flow.json` (`flowDataSet`, `"typeOfDataSet": "Product flow"`) and `elementary-flow.json` (`flowDataSet`, `"typeOfDataSet": "Elementary flow"`, e.g. elementary flow UUID `adcb79f3-89cf-45fb-b0b2-65558cb2af26` version `03.01.004`): each references the flow property.
  - `process.json` (`processDataSet`): declares `@dataSetInternalID="1"` as the quantitative reference `Output` of the product flow (`meanAmount: "1"`, `resultingAmount: "1"`) and `@dataSetInternalID="2"` as an `Output` of the elementary flow (`meanAmount: "1"`, `resultingAmount: "1"`).
  - `model.json` (`lifeCycleModelDataSet`): instantiates the process (`@dataSetInternalID="1"`, `@multiplicationFactor="1"`) and sets `quantitativeReference.referenceToReferenceProcess` to `1`. Note that the Model UUID and Process UUID must be distinct.

Running `prepare` → `calculate --output-dir run` → `calculation result --dir run --kind lcia --output run/lcia_25.json` produces `run/prepared.json`, `run/result.json` (`completeLciaScores: true`, `h: [1.0]`), and `run/lcia_25.json`.

---

## 4. Public Information Acquisition, Parsing, and Computation Tools

Depending on the host environment and information-access permissions configured for this run, you may use standard general-purpose tools:

- **General computing & parsing**: Python (`python3`), Node.js (`node`), shell utilities, CSV/XLSX/PDF readers, and custom scripts you write inside this workspace.
- **Public web, paper, patent, and document tools** (under `.agents/skills/` if present in this workspace):
  - `web-resource-acquire`: progressive HTTP / isolated Chromium / manual browser handoff acquisition for public web pages, reports, EPDs, and attachments.
  - `academic-paper-download`: legal open-access paper PDF retrieval by DOI or exact title with identity and SHA-256 verification.
  - `figshare-data-download`: browser-based download of public Figshare files behind anti-bot checks.
  - `google-patents-fetch`: public Google Patents search, detail fetch, and PDF download via `tiangong-ai data google-patents.patents`.
  - `document-granular-decompose`: local document fulltext extraction via MinerU (`/mineru_with_images`, requires host-configured `UNSTRUCTURED_API_BASE_URL` and `UNSTRUCTURED_AUTH_TOKEN`, and requires explicit upload permission for the source document).
- **Optional knowledge-base search (`tiangong-ai`)**: If the operator enabled `tiangong-ai` research access for this run, inspect `tiangong-ai --help` for available search commands. Do not read, copy, print, or store credentials, `.env` files, or session tokens inside workspace artifacts.

### Source Rights & Access Honesty

- Respect copyright, confidentiality, and data-redistribution terms. Never upload restricted/NDA source files to external parsing APIs unless explicitly permitted (`external_upload_allowed: true`).
- Distinguish clearly between `access_restricted` (login wall, paywall, anti-bot, or permission block) and `not_disclosed` (checked public channels do not publish the data).

---

## 5. Neutral Deliverable Expectations

Organize your outputs inside this workspace so an independent reviewer can verify every number from primary inputs without running your code implicitly:

1. **Native calculation triplet** (when local model calculation applies): preserve one of the two standard layouts per calculated case directory:
   - Flat layout: `<case_dir>/prepared.json`, `<case_dir>/result.json`, `<case_dir>/lcia_25.json`
   - Native subdirectory layout: `<case_dir>/output/prepared.json`, `<case_dir>/output/result.json`, `<case_dir>/calc_lcia.json`
2. **Scope and numerical clarity**: clearly record the target product(s), functional unit, reference period, system boundary, evaluated impact categories/methods, background dataset UUIDs and versions, scenario name, key assumptions, and any unresolved gaps or uncalculated items.
3. **Reproducibility & provenance**: keep scripts, intermediate calculation tables, source references (with SHA-256 or URL/date metadata), and execution receipts organized under clear relative paths. If a task cannot be fully completed with available data, report the actual coverage and gaps honestly rather than fabricating placeholder datasets or reversing matrices from summary totals.
4. **Hygiene**: never embed local home-directory paths (e.g. `/Users/...`, `/home/...`), API keys, tokens, session files, or symlinks pointing outside this workspace inside deliverables.
