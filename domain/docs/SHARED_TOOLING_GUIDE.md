# Shared Offline Tooling Guide

Run every command from the workspace root (`.`) using `.venv/bin/python` or `.venv/bin/tiangong-lca`. All scientific tools execute deterministically against the stage Copy-on-Write store (`db/`) and mounted corpus (`corpus/`) inside a network-denied sandbox queue.

---

## 1. Corpus Evidence Retrieval (`lci_bench.cli_corpus`)

```sh
.venv/bin/python -m lci_bench.cli_corpus --stage-root . list
.venv/bin/python -m lci_bench.cli_corpus --stage-root . search --query "<keywords>" --limit 20
.venv/bin/python -m lci_bench.cli_corpus --stage-root . toc --doc-id <DOC_ID>
.venv/bin/python -m lci_bench.cli_corpus --stage-root . read-page --doc-id <DOC_ID> --page <N>
```

---

## 2. Database Search, Lookup & Staging (`lci_bench.cli_db`)

```sh
# Search existing state=100 background flows, processes, or sources
.venv/bin/python -m lci_bench.cli_db --stage-root . search --kind flow --query "<term>" --limit 20
.venv/bin/python -m lci_bench.cli_db --stage-root . list --kind process --limit 50
.venv/bin/python -m lci_bench.cli_db --stage-root . get --kind flow --uuid <UUID> --version <VER>
.venv/bin/python -m lci_bench.cli_db --stage-root . trace-refs --kind process --uuid <UUID> --version <VER>

# Stage canonical datasets under staging/ and inspect/validate
.venv/bin/python -m lci_bench.cli_db --stage-root . validate-schema --input staging/processes/<FILE>.json
.venv/bin/python -m lci_bench.cli_db --stage-root . stage --input <LOCAL_JSON>
.venv/bin/python -m lci_bench.cli_db --stage-root . list-staged
.venv/bin/python -m lci_bench.cli_db --stage-root . check-closure

# Persist explicit abstentions / manifests when needed (must declare schema "lci-bench.submission-manifest.v1")
.venv/bin/python -m lci_bench.cli_db --stage-root . save-manifest --input submission_manifest.json
```

---

## 3. Official `@tiangong-lca/cli@0.4.5` Runtime (`.venv/bin/tiangong-lca`)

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

## 4. Flow Builder & 4-Layer Guardrail Gate (`tools/flow_tool.py`)

Use `tools/flow_tool.py` whenever creating or updating a non-trivial `Product flow` or `Waste flow` so SDK schema, CPC hierarchy, `composeFlowName` length, bilingual hygiene, banned waste sinks, and EF 3.1 protected-UUID checks all run together:

```sh
.venv/bin/python tools/flow_tool.py contract
.venv/bin/python tools/flow_tool.py build --spec <SPEC_JSON> --output staging/flows/<UUID>_01.01.000.json
.venv/bin/python tools/flow_tool.py update --input <OLD_FLOW_JSON> --patch <PATCH_JSON> --output staging/flows/<UUID>_01.01.001.json --mode authoring
.venv/bin/python tools/flow_tool.py validate staging/flows/<FILE>.json --checks schema,business --json
```

---

## 5. Package Closure & Physical Redline Checker (`tools/check_package_closure.py`)

Runs deterministic closure checks across `staging/` (supporting nested `staging/{flows,processes,sources,lifecyclemodels,contacts}/*.json` and flat candidate folders): checks `NET_NEW_GAP` orphan new flows, banned generic waste sinks / placeholder flows (`flow-guardrails.json`), EF 3.1 protected families, UnitGroup dimensional consistency, elementary-flow directionality, initial `01.01.000` versioning, bilingual purity, and carbon-reductant direct `CO2` checks:

```sh
.venv/bin/python tools/check_package_closure.py staging --json
# When validating standalone flow updates only:
.venv/bin/python tools/check_package_closure.py staging --flow-only --json
```

---

## 6. Read-Only Physics Projection & Downstream Impact Probe (`tools/science_check.py`)

Executes read-only diagnostics strictly over `staging/` and the visible workspace database (`db/`) inside the network-denied sandbox queue:

```sh
# Explicit-mass balance totals, boundary projection, balance warnings, and direct biosphere climate estimate
.venv/bin/python tools/science_check.py projection staging --json

# Bounded before/after downstream impact probe across direct visible db/ consumers (with applicability warnings)
.venv/bin/python tools/science_check.py impact-probe staging --json
```

Notes:
- `projection` reports mass sums strictly across explicit mass units and projects only staged upstream suppliers.
- `impact-probe` checks up to 8 direct visible consumers (`max_processes=80`) and surfaces explicit `applicability_warnings` (`open_supply_chain`, `ambiguous_provider_binding`, `process_limit_reached`, etc.) whenever a consumer graph is open or multi-supplier.

---

## 7. Evidence Page Hashing & Submission (`tools/evidence_pages.py` & `lci_bench.cli_commit`)

```sh
# Optional evidence verification / compact summary table
.venv/bin/python tools/evidence_pages.py --help
.venv/bin/python tools/evidence_table.py --help

# Commit staged changeset (or follow your Execution Mode footer if gated)
.venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
```
