# Method v2 Technical Diff (`0.4.5 -> 0.4.6`), Pure-TS CoW Shim & Production Exclusions

- **Frozen Method Digest**: `204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e`
- **Runtime Upgrade**: `@tiangong-lca/cli@0.4.5` -> `@tiangong-lca/cli@0.4.6` (`@tiangong-lca/tidas-sdk@0.9.0`, Node `v24.19.0`)

## 1. `@tiangong-lca/cli@0.4.5 -> 0.4.6` & SDK `0.9.0` Behavioral Changes

| Area | `0.4.5` Baseline | `0.4.6` / SDK `0.9.0` Method v2 | Benchmark Impact & Verification |
|---|---|---|---|
| **`CLI #425` Exchange Amount Consistency** | Parameterless `meanAmount != resultingAmount` divergence was not caught by official CLI alone | Enforced by `@tiangong-lca/cli@0.4.6` (`process_exchange_amount_conflict`) and `tiangong-lci-tools closure` (`exchange-amount-divergence`) | Prevents silent discrepancy between displayed `meanAmount` and solved `resultingAmount` on parameterless exchanges |
| **`common:referenceToCommissioner`** | Not strictly required on `Process` datasets | Required under `administrativeInformation['common:commissionerAndGoal']['common:referenceToCommissioner']` (`process_commissioner_missing`) | All authored Process datasets must cite commissioned Contact or canonical working group Contact in `db/` |
| **`PIT-002` Multi-Product `<allocations>` & Shadowing** | Older multi-product `<allocations>` validation fragility & stale `state=0/20` version shadowing traps | Valid multi-product `<allocations>` (`Σ allocatedFraction = 100`) pass under `0.4.6` while invalid sums fail closed (`allocation_semantics.status = failed`); skills & `PRINCIPLES_AND_DATA_RULES.md` enforce exact version checks | Multi-product allocation workflows pass reliably while catching broken fractions and stale higher-version drafts |
| **`PIT-004` Co-Staged Flow & Source Merge** | `dataset process validate --checks references` required manual `--reference-documents` flags for co-staged Flows | Pure-TS CoW shim automatically collects `staging/flows/` and `staging/sources/` and merges them with baseline `db/` lookups | Net-new Flows and Sources staged alongside a Process validate cleanly in a single command |
| **Flags & Diagnostics (`PIT-003`, `CLI #292`)** | Unstructured parsing and silent overwrites risked truncated diagnostics | `--output` overwrite requires `--force`; `dataset flow validate` rejects `--reference-documents`; skills enforce structured JSON parsing & ISIC Rev.5 depth review | Eliminates SHA-256 substring false hits (`502`/`503`/`504`) and truncated issue inspection |

## 2. Pure TypeScript CoW Shim vs Legacy Python `lci_bench/cli_tools.py`

| Dimension | Legacy Python Shim (`lci_bench/cli_tools.py`) | Pure-TS CoW Shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`) |
|---|---|---|
| **Execution Path** | Node wrapper -> Python subprocess (`lci_bench.cli_tools`) -> Node official CLI (double-hop) | Direct Node 24 TypeScript (`bench-lca-shim.ts` -> `lca-cow.ts`) with **zero Python subprocesses** |
| **Database Access** | Python `sqlite3` / `TidasStore` | Native Node 24 `node:sqlite` (`DatabaseSync`, read-only immutable fallback under macOS Seatbelt) |
| **Baseline State Tracking** | Python-side baseline lookup | Attaches host-supplied read-only `LCI_BENCH_BASELINE_INDEX` (`stateCode = 100` unchanged baseline vs `0` modified/new) |
| **Staged Reference Merge (`PIT-004`)** | Manual/partial reference assembly | Automatically resolves and merges co-staged `staging/flows/` & `staging/sources/` into official `0.4.6` reference validation |
| **Remote Write Protection** | Blocked select subcommands in Python | Comprehensive fail-closed guard returning `MUTATION_DISABLED` on `create`/`save`/`publish`/`delete`/`result-group`/`review submit|resubmit`/`auth login` and remote override flags (`--api-base-url`, `--supabase-url`, `--access-token`, etc.), plus `OFFLINE_UNAVAILABLE` on live account scopes |
| **Tools Purity Invariant** | Required Python module hop from `tools/` | `0` `.py` files anywhere under `tools/`; verified by preflight, `test_ts_cli_parity.py`, and `method_fingerprint_manifest.json` |

## 3. Explicitly Excluded Production-Only Capabilities

To preserve benchmark fairness, reproducibility, zero leakage, and strict sandbox isolation, the following production workbench capabilities are intentionally **excluded**:

1. **Excluded Upstream Skills (`domain/skills/` absence enforced)**:
   - `tiangong-lca-remote-ops`: Live authenticated remote platform mutations (`create`, `save`, `publish`, `review submit`).
   - `current-account-dataset-review`: Live remote current-account draft inspection and platform review queue workflows.
2. **Feishu / Lark & Multi-Pool Orchestration**:
   - Task claiming, Feishu status updates, multi-pool worker dispatch, and legacy `roles/` / `workflows/` / `demand.py` / `worker.py` orchestration are excluded; each benchmark trial evaluates a clean single workspace.
3. **Remote Platform Mutations & Live Account Scopes**:
   - Every write/publish/auth/review-submission verb and remote endpoint override flag fails closed with `MUTATION_DISABLED`; live user-account scopes (`--scope current-user`, `--owner`, `study report create`) fail closed with `OFFLINE_UNAVAILABLE`.
4. **Paid External APIs, Credentials & Cloud Upload Parsers**:
   - Commercial knowledge-base keys, paid search API keys, bearer tokens, and external cloud document-upload parsers are stripped from the 6 adapted retrieval/parsing skills in favor of zero-key public scholarly APIs (via the host-audited research proxy) and 100% local workspace extraction.
5. **Host Browser Cookie Handoffs & `~/Downloads` Access**:
   - Headed Chrome/CDP cookie access, stealth browser anti-bot workarounds, and host `~/Downloads` file transfers are stripped to maintain strict macOS Seatbelt confinement.
6. **External Pre-Submit Reviewer Models & Signed Remote Receipts**:
   - Author agents do not invoke external heterogeneous reviewer models prior to submission; evaluation uses the benchmark's decoupled, blinded judge stack.
7. **Host-Only Protected Reference Indices**:
   - `domain/guardrails/ef31-effective-protected-uuid-families.csv.gz` is never mounted in agent workspaces (`ef31_index_mounted_in_workspace = false`); EF 3.1 protection executes exclusively through the trusted host-side science queue (`lci_bench/tool_boundary.py`).
