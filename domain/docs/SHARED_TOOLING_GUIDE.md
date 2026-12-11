# Shared Offline Tooling Guide

Run every command from the workspace root (`.`) using `.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools` (native TypeScript / Node.js 24 CLI), or `.venv/bin/python`. All scientific tools execute deterministically against the stage Copy-on-Write store (`db/`) and mounted corpus (`corpus/`) inside a network-denied sandbox queue.

---

## 1. Unified TypeScript / Node.js CLI (`.venv/bin/tiangong-lci-tools`)

Primary Node.js companion to `.venv/bin/tiangong-lca`, sharing exact parity with the Python reference checkers:

```sh
.venv/bin/tiangong-lci-tools --help

# Corpus & database read-only lookup (native node:sqlite over corpus_fts.sqlite & lci_store.sqlite)
.venv/bin/tiangong-lci-tools corpus list
.venv/bin/tiangong-lci-tools corpus search --query "<keywords>" --limit 20
.venv/bin/tiangong-lci-tools corpus toc --doc-id <DOC_ID>
.venv/bin/tiangong-lci-tools corpus read-page --doc-id <DOC_ID> --page <N>

.venv/bin/tiangong-lci-tools db search --kind flow --query "<term>" --limit 20
.venv/bin/tiangong-lci-tools db list --kind process --limit 50
.venv/bin/tiangong-lci-tools db get --kind flow --uuid <UUID> --version <VER>
.venv/bin/tiangong-lci-tools db trace-refs --kind process --uuid <UUID> --version <VER>

# 4-layer Flow builder & guardrail checker (in-process @tiangong-lca/tidas-sdk + hygiene + EF 3.1 protection)
.venv/bin/tiangong-lci-tools flow contract
.venv/bin/tiangong-lci-tools flow build --spec <SPEC_JSON> --output staging/flows/<UUID>_01.01.000.json
.venv/bin/tiangong-lci-tools flow update --input <OLD_FLOW_JSON> --patch <PATCH_JSON> --output staging/flows/<UUID>_01.01.001.json --mode authoring
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business --json

# Package closure, physical projection & exact evidence table checks
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools closure staging --flow-only --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools evidence-table <SOURCE_JSON> /pointer/1 /pointer/2 [--check <TABLE_MD>]
```

---

## 2. Official `@tiangong-lca/cli@0.4.5` Runtime (`.venv/bin/tiangong-lca`)

Used directly or via the shared skills under `skills/` (`.agents/skills/`):

```sh
.venv/bin/tiangong-lca --help
.venv/bin/tiangong-lca runtime describe --json

# Search public baseline flows & fetch exact versions
.venv/bin/tiangong-lca dataset flow search --query "<term>" --scope public --state 100 --limit 15 --json
.venv/bin/tiangong-lca dataset flow get --uuid <UUID> --version <VER> --json

# Retrieve schema/methodology contracts and validate staged JSONs locally (with CoW reference audit)
.venv/bin/tiangong-lca dataset process contract --include schema,methodology,ruleset --json
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
.venv/bin/tiangong-lca dataset flow validate --input staging/flows/<FILE>.json --checks schema,business --json
.venv/bin/tiangong-lca dataset source validate --input staging/sources/<FILE>.json --checks schema,business --json
```

### Known `@tiangong-lca/cli@0.4.5` Operational Pitfalls
- **Remote mutations disabled offline**: `create`, `save`, `publish`, `review submit`, and online `auth` mutations are disabled in offline workspaces.
- **Flag & `--output` behavior**: `dataset flow validate` does NOT accept `--reference-documents` (use `dataset process validate --checks schema,business,references`); overwriting an existing `--output` path requires `--force`; `dataset get --output <file>` writes only the canonical dataset JSON (`subject.modifiedAt`/`stateCode` live in the stdout JSON envelope `data.subject`).
- **Full validation output**: `dataset process validate --checks references` may truncate large diagnostic lists on stdout—pass `--output <ABS_PATH> --force --json` to inspect the full `validation` object.
- **`version_outdated` & `<allocations>` caveats**: A published `state=100` Flow masked by a higher-version `state=0/20` draft can trigger `version_outdated`, multi-product `<allocations>` validation and high-concurrency `dataset process versions` (`>=6` parallel calls) have known `0.4.5` quirks, and `--checks schema` may miss parameterless `meanAmount`/`resultingAmount` conflicts (`CLI #425`). Always parse structured JSON fields (`outcome` / `error.code` / `blockers[].code`)—never match raw strings like `"502"`/`"503"`/`"504"` (false hits inside SHA-256 hashes).

---

## 3. Python Staging, Sparse-Matrix Impact Probe & PDF Evidence Helpers

Python equivalents (`tools/flow_tool.py`, `tools/check_package_closure.py`, `tools/evidence_table.py`, `tools/science_check.py projection`) remain available alongside the specialized Python utilities below:

```sh
# Bounded before/after sparse-matrix LCIA impact probe across direct visible db/ consumers
.venv/bin/python tools/science_check.py impact-probe staging --json

# PDF layout-preserving page text + SHA-256 extraction
.venv/bin/python tools/evidence_pages.py corpus/<FILE>.pdf --first 1 --last 10

# Staging helpers, manifest persistence & stage commit (or follow your Execution Mode footer if gated)
.venv/bin/python -m lci_bench.cli_db --stage-root . stage --input <LOCAL_JSON>
.venv/bin/python -m lci_bench.cli_db --stage-root . list-staged
.venv/bin/python -m lci_bench.cli_db --stage-root . save-manifest --input submission_manifest.json
.venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
```

Notes:
- `projection` reports mass sums strictly across explicit mass units and projects only staged upstream suppliers.
- `impact-probe` checks up to 8 direct visible consumers (`max_processes=80`) and surfaces explicit `applicability_warnings` (`open_supply_chain`, `ambiguous_provider_binding`, `process_limit_reached`, etc.) whenever a consumer graph is open or multi-supplier.
