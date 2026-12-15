# TianGong LCI Method v2 Release Notes (Phase 3 Freeze)

## Release Summary

- **Schema**: `lci-bench.method-freeze.v2`
- **Frozen Canonical Method Digest (`method_sha256`)**: `204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e`
- **Upstream Alignment**: `tiangong-lca-workbench` commit `2e90b6d` (`2e90b6df35ec787d0f597b201dc3c7c4bc77dc9d`, unified overlay `6d86490`)
- **Offline CLI / SDK / Runtime**: `@tiangong-lca/cli@0.4.6`, `@tiangong-lca/tidas-sdk@0.9.0`, Node.js `v24.19.0`
- **Assets Manifest (`domain/assets.json`)**: `57` verified files (`sha256`: `7896bd803c191824c6afa177d879837737fa21863a6820887f4b4642da60d093`)
- **Mounted Skill Inventory**: `25` skills on `TianGong-Native` (`16` operational + `6` retrieval/parsing + `3` methodology workflow); `22` skills on `TianGong-Native-Stock` (`0` on `Generic-Native` and `TianGong-Tool-Only`)

## Key Method v2 Upgrades

1. **Official `@tiangong-lca/cli@0.4.6` & `@tiangong-lca/tidas-sdk@0.9.0` Alignment**:
   - Upgraded offline toolchain mounting (`lci_bench/official_cli.py`) to `@tiangong-lca/cli@0.4.6` with `@tiangong-lca/tidas-sdk@0.9.0` and Node `v24.19.0`.
   - Enforces `CLI #425` parameterless `meanAmount == resultingAmount` checks (`process_exchange_amount_conflict`) and required Process `common:referenceToCommissioner` (`process_commissioner_missing`).
   - CLI entry SHA-256: `b1f0de360a5ccf1acbe94fb8c39dd9da53df4f040605d92e5599335f41adca81` | Node binary SHA-256: `27db838bb204ef7c21df2931f5656e4c8fb32e6e947f363a402b49714d32b5b1`.
2. **Pure TypeScript `tiangong-lca` Copy-on-Write Shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`)**:
   - Eliminates the legacy Python `lci_bench.cli_tools` subprocess hop completely (`zero_python_files_under_tools = true`).
   - Reads the isolated CoW SQLite store via Node 24 native `node:sqlite`, merges co-staged `staging/flows/` and `staging/sources/` automatically during `dataset process validate --checks schema,business,references` (`PIT-004`), and fails closed on all remote write/mutation commands (`MUTATION_DISABLED`) and live user-account queries (`OFFLINE_UNAVAILABLE`).
3. **Synced Principles, Data Rules & 25 Adapted Skills**:
   - Added benchmark-sanitized `domain/docs/PRINCIPLES_AND_DATA_RULES.md` covering `TG-DATA-DEFAULTS` v3 (`P1`–`P3` & `P5`, with `P4` scoped to isolated local workspaces), admission boundaries, triple mass balance, five non-hazardous waste families, bilingual rules, lookup/dedup protocol, and `PIT-002`–`PIT-006`.
   - Synced the `3` methodology workflow skills (`lci-scientific-modeling`, `lci-supply-gap-governance`, `lci-scientific-maintenance`) and adapted `6` open-web/literature retrieval & parsing skills (`web-resource-acquire`, `academic-paper-download`, `lca-sci-search`, `google-patents-fetch`, `figshare-data-download`, `document-granular-decompose`) stripped of credentials, paid APIs, remote uploads, and host browser/`~/Downloads` access.
4. **Unified Closure Governance Ledgers & Retained ICML Scientific Tools**:
   - Extended `tools/ts/src/closure.ts` with optional governance checks for `target-dispositions.json` (6 canonical states), `allocation-ledger.json` (`additive` / `subdivision` / `system_expansion` conservation and staged Process cross-checks), and `evidence-anchors.json` (regular-file workspace-relative SHA-256 checks).
   - Retained ICML scientific value-add diagnostics: `evidence-table account` (`joint-account.ts`), `flow candidates --direction Output|Input`, `projection`, and bounded `impact-probe`.
5. **Strict Layer 2 vs Layer 3 Capability Separation & Production Exclusions**:
   - `Generic-Native` receives full Layer 2 neutral tooling (`.venv/bin/lci-ws`, `schemas/tidas/`, `docs/neutral/`, Node `v24.19.0`) with zero Layer 3 leakage (including `docs/PRINCIPLES_AND_DATA_RULES.md`, `docs/SHARED_TOOLING_GUIDE.md`, `.control/`, `tools/ts/`, `.toolchain/tiangong-lca/`, and `skills/`).
   - Explicitly excluded production-only components: `tiangong-lca-remote-ops`, `current-account-dataset-review`, Feishu/Lark multi-pool scheduling, remote platform mutations, paid external APIs/keys, host Chrome/`~/Downloads` handoffs, and external pre-submit reviewer models.
