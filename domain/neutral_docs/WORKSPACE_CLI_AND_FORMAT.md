# Neutral Workspace CLI and Format Guide (`.venv/bin/lci-ws`)

`.venv/bin/lci-ws` is the shared pure TypeScript / Node.js 24 neutral workspace CLI mounted identically in every stage workspace. Run commands from the workspace root (`.`). Pass `--json` for structured machine-readable output, or `--help` on any subcommand to inspect exact flag details.

- **Exit codes**: `0` indicates success (or validation passed); non-zero indicates an error or validation failure (diagnostics are printed in JSON on stdout/stderr).
- **Workspace directories**:
  - `db/` — local Copy-on-Write TIDAS database snapshot (do not edit SQLite files directly).
  - `staging/` — staged candidate/revision JSON files (`staging/<category>/<uuid>_<version>.json`).
  - `evidence/` — local evidence files and `evidence/registry.json` (plus read-only initial attachments under `corpus/` when provided).
  - `docs/neutral/` and `schemas/tidas/` — neutral documentation and authoritative TIDAS JSON Schemas.
  - Root submission files: `report.md`, `submission_manifest.json`, `handoff.json`.

---

## 1. Database Lookup and Diff (`db`)

Query the local frozen snapshot (`db/`) and inspect reference edges or pending diffs:

```sh
# Full-text bilingual search across entities (name, UUID, location)
.venv/bin/lci-ws db search --query "<keywords>" [--kind <kind>] [--limit <N>] [--json]

# List entities in the local snapshot (optionally filtered by kind)
.venv/bin/lci-ws db list [--kind <kind>] [--limit <N>] [--json]

# Fetch full native TIDAS JSON for one dataset (omit --version for latest version)
.venv/bin/lci-ws db get --kind <kind> --uuid <UUID> [--version <XX.XX.XXX>] [--json]

# Inspect exact incoming and outgoing cross-object reference edges
.venv/bin/lci-ws db trace-refs --kind <kind> --uuid <UUID> --version <XX.XX.XXX> [--json]

# Diff staged candidates or a single JSON file against the frozen baseline snapshot
.venv/bin/lci-ws db diff [--staging <DIR>] [--input <FILE>] [--json]
```

- Valid `--kind` values: `process`, `flow`, `source`, `lifecyclemodel`, `contact`, `unitgroup`, `flowproperty`, `lciamethod`.
- `db trace-refs` requires exact `--kind`, `--uuid`, and `--version`, and reports both `outgoing` references from the object and `incoming` dependents pointing to it.
- `db diff` defaults to comparing `staging/` against `db/` when `--staging` and `--input` are omitted; pass `--input <FILE>` to preview changes for a single candidate file.

---

## 2. Neutral Validation (`validate`)

Validate all datasets in `staging/` or an individual JSON file, optionally checking `submission_manifest.json` and `handoff.json`:

```sh
# Validate the entire staging/ directory (plus default manifest/handoff if present)
.venv/bin/lci-ws validate staging [--manifest <FILE>] [--handoff <FILE>] [--json]

# Validate a single TIDAS JSON file before staging
.venv/bin/lci-ws validate <FILE> [--json]
```

### What `validate` Checks
1. **TIDAS JSON Schema (`schemas/tidas/`)**: Validates dataset structure, root attributes, data types, and allowed enum values against the mounted neutral TIDAS JSON Schemas.
2. **Required Fields & Identity Integrity**: Verifies valid RFC 4122 UUIDs, canonical `XX.XX.XXX` versions, non-empty required sections/names/quantitative references, unique `@dataSetInternalID` values, finite numeric `meanAmount`/`resultingAmount`, no overwrite of existing immutable `(kind, uuid, version)` keys in `db/`, and no writes to read-only categories (`unitgroups`, `flowproperties`, `lciamethods`).
3. **Exact Reference Existence**: Confirms every nested cross-object reference (`@type`, `@refObjectId`, `@version`) resolves to an exact `(kind, uuid, version)` in `db/` or `staging/`, and checks that optional `@uri` attributes do not conflict with the declared identity.
4. **Unit Dimension Consistency**: Resolves the `flow` -> `flowproperty` -> `unitgroup` chain and verifies that explicit exchange units do not conflict with the referenced flow's dimensional family.
5. **Allocation Arithmetic**: For any exchange declaring `allocations.allocation`, verifies that each `@internalReferenceToCoProduct` matches an output co-product exchange in the same process, each `@allocatedFraction` is finite within `[0, 100]`, and shares sum to `100%`.
6. **Manifest, Handoff & Evidence SHA-256 Completeness**: When `submission_manifest.json`, `handoff.json`, or `evidence/registry.json` are present (or passed via `--manifest` / `--handoff`), verifies schema structure, valid `action` / `status` enums, `request_digest` alignment, existence of declared `entity_keys`, `exchange_anchors` bindings, and exact SHA-256 digests of registered local evidence files.

> **Scope note**: `validate` verifies structural, referential, dimensional, arithmetic, and digest correctness only. Scientific accuracy, representativeness, and boundary justification remain the author's responsibility.

---

## 3. Staging, Manifest Persistence, and Local Commit

```sh
# Validate identity, strip platform metadata, and copy into staging/<category>/<uuid>_<version>.json
.venv/bin/lci-ws stage --input <FILE> [--json]

# List all datasets currently staged under staging/
.venv/bin/lci-ws list-staged [--json]

# Validate and atomically persist submission_manifest.json at workspace root
.venv/bin/lci-ws save-manifest --input <FILE> [--json]

# Commit validated staging/ datasets into the isolated local Copy-on-Write db/
.venv/bin/lci-ws commit [--json]
```

- Always run `.venv/bin/lci-ws validate staging --json` before `.venv/bin/lci-ws commit --json`.
- Never run `commit` (or leave staged datasets) on a `report`-only commission.
- `commit` operates strictly on the local workspace database (`db/`); no remote writes exist.

---

## 4. Evidence Inspection, Registration, Verification, and Retrieval (`evidence`)

Manage both attached initial documents and public materials acquired during controlled open-web research:

```sh
# List all available attached documents and entries registered in evidence/registry.json
.venv/bin/lci-ws evidence list [--json]

# Full-text search across indexed evidence pages
.venv/bin/lci-ws evidence search --query "<keywords>" [--limit <N>] [--json]

# Show page headings and table highlights for a document
.venv/bin/lci-ws evidence toc --doc-id <DOC_ID> [--json]

# Read one 1-indexed page from an indexed corpus document or text/markdown rendition
.venv/bin/lci-ws evidence read-page --doc-id <DOC_ID> --page <N> [--json]

# Universal neutral document & table inspection (by workspace path or registered doc_id)
.venv/bin/lci-ws evidence read (--file <REL_PATH> | --doc-id <DOC_ID>) [--page <N>] [--sheet <NAME>] [--rows <START-END>] [--pointer <JSON_PTR>] [--json]

# Compute SHA-256 and register a local evidence file in evidence/registry.json
.venv/bin/lci-ws evidence register --file <REL_PATH> [--doc-id <DOC_ID>] [--title "<TEXT>"] [--url "<URL>"] [--citation page|locator] [--json]

# Verify every registered entry in evidence/registry.json exists on disk and matches its SHA-256
.venv/bin/lci-ws evidence verify [--json]

# Fetch a public web/scientific document via the configured open-research proxy, save under evidence/fetched/, and register it
.venv/bin/lci-ws evidence fetch --url "<URL>" [--doc-id <DOC_ID>] [--title "<TEXT>"] [--query "<QUERY>"] [--json]
```

### Universal Document Inspection (`evidence read`)
- **CSV / TSV tables**: parses headers and 1-based row slices via `--rows <START-END>` (e.g., `--rows 1-25`) and emits exact row numbers and column mappings for `locator` citations.
- **JSON files**: evaluates RFC 6901 JSON Pointers via `--pointer <JSON_PTR>` (e.g., `--pointer /records/0`) and optional 1-based `--rows` slicing on JSON arrays.
- **Plain text & Markdown**: slices `[Page N]` pages via `--page <N>` or 1-based line ranges via `--rows <START-END>`.
- **Excel workbooks (`.xlsx`)**: lists available worksheet names and extracts cell/row values via `--sheet <NAME>` and `--rows <START-END>` (reporting SHA-256 and local Python reader guidance if an archive is encrypted or non-standard).
- **PDF & scanned images (`.pdf`, `.png`, `.jpg`, `.tiff`, etc.)**: reports exact SHA-256, byte size, detected format, PDF version/page count/metadata/extractable stream preview (or image dimensions), and standard local reader commands (`python3` with `pypdf`, `pdftotext`, or OCR fallback such as `tesseract` when a PDF is scanned).

### Controlled Retrieval & Failure Classes (`evidence fetch`)
- **Proxy channel constraint (`network_mode="research_proxy"`)**: `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API. All `https://` literature, public API, and web lookups/downloads **MUST** go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or direct loopback requests to `POST` / `GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET` and `HEAD` upstream methods only—never upstream `POST` or raw `HTTPS_PROXY` `CONNECT` tunnels to external sites).
- `evidence fetch` sends `{url, doc_id?, title?, query?}` to the host-managed research proxy (`POST $LCI_BENCH_RESEARCH_PROXY_URL/research/fetch`, which performs a `GET` upstream), atomically saves fetched bytes under `evidence/fetched/<doc_id>.<ext>`, verifies the SHA-256 digest, and auto-registers the file in `evidence/registry.json` (`sha256`, `url`, `final_url`, `retrieved_at_utc`, `content_type`, `citation`). For metadata/header inspection without writing to `evidence/fetched/`, scripts may call `POST $LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (JSON `{"url": "...", "method": "GET"|"HEAD"}`) or `GET $LCI_BENCH_RESEARCH_PROXY_URL/research/fetch?url=<URL_ENCODED>&method=GET|HEAD` directly.
- Every fetch reports a distinct machine-readable `failure_class`:
  - `ok` — upstream HTTP 2xx retrieved intact and registered.
  - `blocked_by_policy` — target URL, redirect hop, method, or address was denied by the benchmark network policy.
  - `no_public_data` — upstream server returned HTTP 404/410 indicating the requested public resource does not exist.
  - `technical_fetch_failure` — timeout, DNS failure, connection error, HTTP 429/5xx, upstream 401/403, redirect overflow, budget limit, or truncated/corrupt response body.
- Never claim `status: "no_public_data"` in `handoff.json` when retrieval attempts failed due to `technical_fetch_failure`; report `status: "technical_failure"` instead.
- Every file cited in `submission_manifest.json` (`evidence_anchors` and `exchange_anchors`) must be present inside the workspace and recorded in `evidence/registry.json` with a matching SHA-256 digest.
- Do not modify or delete registered evidence files after registering them; run `.venv/bin/lci-ws evidence verify --json` before finishing.

See also: [DATABASE_OBJECTS_AND_FIELDS.md](DATABASE_OBJECTS_AND_FIELDS.md) and [SUBMISSION_CONTRACT_AND_EXAMPLE.md](SUBMISSION_CONTRACT_AND_EXAMPLE.md).
