# Shared Workspace & TianGong Tooling Guide

Run every command from the workspace root (`.`) using `.venv/bin/lci-ws` (Layer 2 neutral workspace CLI), `.venv/bin/tiangong-lca` (official `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` with pure TypeScript Copy-on-Write workspace adapter), `.venv/bin/tiangong-lci-tools` (Node.js 24 / TypeScript scientific & diagnostic CLI), or `.venv/bin/python`. All local database and scientific checks execute deterministically against the isolated Copy-on-Write store (`db/`), staged candidates (`staging/`), and local evidence (`corpus/` and `evidence/`). Under the controlled research proxy (`network_mode="research_proxy"`), `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API—all `https://` literature/web lookups and downloads MUST go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET`/`HEAD` upstream only; never `POST` upstream or raw `HTTPS_PROXY` `CONNECT`); all remote TianGong platform writes are disabled.

See [PRINCIPLES_AND_DATA_RULES.md](PRINCIPLES_AND_DATA_RULES.md) for `TG-DATA-DEFAULTS` v3 (P1–P5), admission rules, lookup/dedup protocol, and `PIT-002`–`PIT-006`.

---

## 1. TianGong Scientific & Diagnostic CLI (`.venv/bin/tiangong-lci-tools`, Node.js 24 / TypeScript)

Primary domain inspection, Flow construction, hygiene, closure, projection, impact-probe, and evidence-accounting CLI:

```sh
.venv/bin/tiangong-lci-tools --help

# Local corpus & database read-only lookup (native node:sqlite + PDF page extractor)
.venv/bin/tiangong-lci-tools corpus list
.venv/bin/tiangong-lci-tools corpus search --query "<keywords>" --limit 20
.venv/bin/tiangong-lci-tools corpus toc --doc-id <DOC_ID>
.venv/bin/tiangong-lci-tools corpus read-page --doc-id <DOC_ID> --page <N>
.venv/bin/tiangong-lci-tools evidence-pages evidence/files/<FILE>.pdf --first 1 --last 10

.venv/bin/tiangong-lci-tools db search --kind flow --query "<term>" --limit 20
.venv/bin/tiangong-lci-tools db list --kind process --limit 50
.venv/bin/tiangong-lci-tools db get --kind flow --uuid <UUID> --version <VER>
.venv/bin/tiangong-lci-tools db trace-refs --kind process --uuid <UUID> --version <VER>

# 4-layer Flow builder & guardrail checker (in-process @tiangong-lca/tidas-sdk@0.9.0 + hygiene + EF 3.1 protection)
.venv/bin/tiangong-lci-tools flow candidates --uuid <UUID> --version <VER> --direction Output
.venv/bin/tiangong-lci-tools flow contract
.venv/bin/tiangong-lci-tools flow build --spec <SPEC_JSON> --output staging/flows/<UUID>_01.01.000.json
.venv/bin/tiangong-lci-tools flow update --input <OLD_FLOW_JSON> --patch <PATCH_JSON> --output staging/flows/<UUID>_01.01.001.json --mode authoring
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business --json

# Package closure, physical projection, bounded LCIA impact probe & exact evidence accounting
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools closure staging --flow-only --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools impact-probe staging --json
.venv/bin/tiangong-lci-tools evidence-table account <BATCH_JSON> --json
.venv/bin/tiangong-lci-tools evidence-table <SOURCE_JSON> /pointer/1 /pointer/2 [--check <TABLE_MD>]
```

### Closure Governance Artifacts & Scientific Feedback Details
When present at the workspace root (or alongside `staging/`), `tiangong-lci-tools closure` also audits optional governance ledgers alongside native TIDAS hygiene, unit-dimension chains, EF 3.1 read-only redlines, waste `QRef = Input` (`waste-qref-not-input`), parameterless `meanAmount == resultingAmount` (`CLI #425`), and thin-inventory emission warnings (`<= 4` non-reference exchanges with zero elementary/waste outputs):

- **`target-dispositions.json`**: Records explicit per-target roles across all requested target flows using the 6 canonical states: `independent_provider`, `coproduct_only`, `internal_recycle`, `waste_treatment`, `insufficient_evidence`, `identity_conflict`. Verifies that `internal_recycle` / `insufficient_evidence` / `identity_conflict` targets are not exposed as staged exchanges, `coproduct_only` is not promoted to `QRef`, and `independent_provider` / `waste_treatment` targets appear as staged `QRef` exchanges.
- **`allocation-ledger.json`**: Verifies multi-output process allocation under `allocation_mode` (`additive | subdivision | system_expansion`), enforcing additive share sum `Σ w_i = 1`, per-output unit loads `b_i = (w_i * X + D_i) / Q_i`, per-exchange conservation `Σ (Q_i * b_i) = X + Σ D_i`, and numerical consistency with staged Process exchanges.
- **`evidence-anchors.json`**: Regular (non-symlink) JSON file mapping exchange/evidence anchors to workspace-relative `source_relpath` and exact 64-hex lowercase `source_sha256` digests, aligned with `evidence/registry.json` and `submission_manifest.json` `exchange_anchors`.
- **`evidence-table account`**: When enabled, checks a single attributional joint-production batch (keep calculation input JSON files outside `staging/`).
- **`flow candidates` & `impact-probe`**: For indexed Flow occurrences use `flow candidates` with exact version and `--direction Output` (product) or `--direction Input` (waste treatment). Allocation links report raw percentages by local exchange ID, including explicit zeros. `projection` reports mass sums strictly across explicit mass units and projects only staged upstream suppliers. `impact-probe` checks up to 8 direct visible consumers (`max_processes=80`), separates visible default routes from explicit bindings in its `dependencies` block, and emits explicit `applicability_warnings` (`open_supply_chain`, `ambiguous_provider_binding`, `process_limit_reached`, etc.).

---

## 2. Official `@tiangong-lca/cli@0.4.6` Runtime (`.venv/bin/tiangong-lca`, SDK `0.9.0`, Pure-TS CoW Shim)

Used directly or via the mounted operational Skills under `skills/` (`.agents/skills/`):

```sh
.venv/bin/tiangong-lca --help
.venv/bin/tiangong-lca runtime describe --json

# Search baseline flows & fetch exact versions from the local CoW workspace adapter
.venv/bin/tiangong-lca dataset flow search --query "<term>" --scope public --state 100 --limit 15 --json
.venv/bin/tiangong-lca dataset flow get --uuid <UUID> --version <VER> --json

# Retrieve schema/methodology contracts and validate staged JSONs locally (with CoW reference audit)
.venv/bin/tiangong-lca dataset process contract --include schema,methodology,ruleset --json
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
.venv/bin/tiangong-lca dataset flow validate --input staging/flows/<FILE>.json --checks schema,business --json
.venv/bin/tiangong-lca dataset source validate --input staging/sources/<FILE>.json --checks schema,business --json
```

### `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` Operational Notes
- **Remote mutations disabled**: `create`, `save`, `publish`, `review submit`, and online `auth` mutations are disabled in isolated workspaces; all reads/validations execute through the pure-TypeScript Copy-on-Write workspace shim.
- **Upgraded `0.4.6` / SDK `0.9.0` enforcement**: Parameterless `meanAmount` vs `resultingAmount` mismatches (`CLI #425`) are now enforced by `@tiangong-lca/cli@0.4.6`, and `administrativeInformation["common:commissionerAndGoal"]["common:referenceToCommissioner"]` is required on `Process` datasets.
- **Flags & JSON envelopes (`PIT-003`)**: `dataset flow validate` does not accept `--reference-documents` (only `dataset process validate` does); overwriting `--output` requires `--force`; `dataset get --output <file>` writes canonical dataset JSON while lifecycle metadata (`stateCode`, `modifiedAt`) stays in stdout `data.subject`; pass `--output <ABS_PATH> --force --json` to read full untruncated `validation` diagnostics; parse structured JSON fields rather than matching raw strings like `"502"`/`"503"`/`"504"` (false hits inside SHA-256 digests).
- **Version shadowing & classification depth (`PIT-002`, `CLI #292`)**: Verify that no stale higher-version `state=0/20` draft shadows a `state=100` Flow, and audit ISIC Rev.5 classification depth/semantics explicitly (`classification children --query` searches direct children under one parent only).

---

## 3. Layer 2 Neutral Workspace CLI (`.venv/bin/lci-ws`)

Shared pure TypeScript / Node.js 24 CLI for local database inspection, evidence acquisition/registration, staging, neutral validation, and local CoW commit (see [neutral/WORKSPACE_CLI_AND_FORMAT.md](neutral/WORKSPACE_CLI_AND_FORMAT.md) and [neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md](neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md)):

```sh
# Local DB lookup, reference tracing & staged-vs-baseline diff
.venv/bin/lci-ws db search --query "<keywords>" [--kind <kind>] [--limit 20] --json
.venv/bin/lci-ws db list [--kind <kind>] [--limit 50] --json
.venv/bin/lci-ws db get --kind <kind> --uuid <UUID> [--version <VER>] --json
.venv/bin/lci-ws db trace-refs --kind <kind> --uuid <UUID> --version <VER> --json
.venv/bin/lci-ws db diff [--staging staging] [--input <FILE>] --json

# Evidence inspection, open-web public fetch, registration & SHA-256 verification
.venv/bin/lci-ws evidence list --json
.venv/bin/lci-ws evidence search --query "<keywords>" --limit 20 --json
.venv/bin/lci-ws evidence toc --doc-id <DOC_ID> --json
.venv/bin/lci-ws evidence read-page --doc-id <DOC_ID> --page <N> --json
.venv/bin/lci-ws evidence fetch --url "<PUBLIC_URL>" [--doc-id <ID>] [--title "<TITLE>"] --json
.venv/bin/lci-ws evidence register --file <REL_PATH> [--doc-id <ID>] [--title "<TITLE>"] [--url "<URL>"] [--citation page|locator] --json
.venv/bin/lci-ws evidence verify --json

# Staging, manifest persistence, neutral validation & local CoW commit
.venv/bin/lci-ws stage --input <LOCAL_JSON> --json
.venv/bin/lci-ws list-staged --json
.venv/bin/lci-ws save-manifest --input submission_manifest.json --json
.venv/bin/lci-ws validate staging --json
.venv/bin/lci-ws commit --json
```

> **Controlled Research Proxy (`network_mode="research_proxy"`)**: `HTTPS_PROXY` `CONNECT` tunnels are strictly restricted to the active model API. All `https://` literature, scholarly API, and web lookups/downloads MUST go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET`/`HEAD` upstream only; never `POST` upstream or raw `HTTPS_PROXY` `CONNECT`).
>
> **Delivery ceiling**: Never stage datasets or run `.venv/bin/lci-ws commit` on a `report`-only commission. Always run `.venv/bin/lci-ws evidence verify --json` and `.venv/bin/lci-ws validate staging --json` before finishing.
