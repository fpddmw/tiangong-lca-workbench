# Phase 4 Formal Benchmark Dataset Coverage Gap & Provenance Report

- **Frozen Dataset SHA-256**: `fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150`
- **Selection Seed**: `formal-dataset-v2-20261213`
- **Baseline Snapshot**: `d_full_20261130_readonly` (root SHA-256 `511fd83eff1244522333c95a23cede88ded9e1c8d5817efac2e7e958caf2f17b`, manifest SHA-256 `5785fe1b9e65e884634d71c80d792017dcfa220c32cc82857ef10620bedc267c`)
- **Total Formal Commissions Frozen**: `32` / `32` (zero fabrication, zero fake padding, zero regional clones)
- **Total Disjoint Clean Reserves**: `18`

## 1. Per-Class Counts & Provenance Breakdown

| Class | Task Class | Target Cap | Formal Count | Gap vs Cap | Reserve Count | Sub-Source Provenance Breakdown |
|---|---|---:|---:|---:|---:|---|
| Class A | `production` | 8 | 8 | 0 | 6 | `single_product_v5`=8 |
| Class B | `joint` | 8 | 8 | 0 | 6 | `material_recycling_v5`=3, `multi_product_v5`=1, `waste_treatment_recovery_v5`=4 |
| Class C | `supply` | 8 | 8 | 0 | 6 | `supply_gap_upstream_water`=3, `supply_gap_v5`=5 |
| Class D | `maintenance` | 8 | 8 | 0 | 0 | `maintenance_live_poisoned_replace`=8 |

## 2. Three-Axis Pre-Classification Coverage (Formal Set)

| Class | `evidence_complexity` (simple / complex) | `modeling_complexity` (simple / complex) | `db_complexity` (simple / complex) |
|---|---|---|---|
| Class A | 5 / 3 | 8 / 0 | 3 / 5 |
| Class B | 4 / 4 | 0 / 8 | 2 / 6 |
| Class C | 5 / 3 | 8 / 0 | 0 / 8 |
| Class D | 3 / 5 | 2 / 6 | 0 / 8 |

## 3. Honest Coverage Gap Analysis — Class B Multi-Product (`多产品`) Depletion

Raw `process_tasks_v5.csv` contains `31` rows labeled `多产品`. After strict anti-contamination, snapshot-version, and near-duplicate cluster exclusion, **only `1` completely fresh, unexposed, exact-version `多产品` v5 commission remains**: `ACT-eafec122e31ff2029b3c2163` (`GLO`, `silicon tetrachloride production`, primary `silicon tetrachloride` + coproduct to verify `carbon monoxide`).

Exact accounting of all other `多产品` rows:
- `dev_quarantined`: `22` (includes `7` regional cotton-ginning clones under `CASE-006`, plus `prior_dev_56`, `CASE-003`, and `prior_v5_nomination_15` tasks such as `DMC`, `Hou's soda ash`, `LDPE`, and `diethyl carbonate`).
- `missing_snapshot_version`: `7` (missing >=1 exact target flow version in `d_full_20261130_readonly`).
- `formal_candidate_pool` but `phase4_near_duplicate_cluster_clean == False`: `1` (`ACT-3702b7137489b3301d11bd9b` — excluded because its exact activity/flow sibling was quarantined as a prior v5 nomination).

Rather than fabricating synthetic co-product work orders or reusing cotton-ginning clones, Class B combines this **`1` genuine fresh `多产品` v5 commission** with **`7` genuine unexposed waste-treatment, incineration, sorting, and material-recycling v5 commissions** (`waste_treatment_recovery_v5`: `4`, `material_recycling_v5`: `3`), explicitly excluding trivial zero-burden `Recycled Content cut-off` stubs and unlinked upstream `PKG-WASTE-BENCHMARK` cards lacking locked flow versions in `d_full_20261130_readonly`.

## 4. Honest Coverage & Exclusion Analysis — Class D Data Maintenance

All five authentic upstream TianGong maintenance/return channels were audited (strictly excluding Dec 11–13 ICML benchmark/audit folders and stripping all PII/assignee/Feishu URL columns):

- **Live-DB `POISONED_REPLACE` (`feishu-inventory-20261203`)**: `8` verified, zero-future-leakage, self-contained live-DB `POISONED_REPLACE` maintenance commissions qualified (`8` selected into the formal set + `0` remaining Class D reserves). Every selected process exists natively in `d_full_20261130_readonly/lci_store.sqlite` with `0` missing exchange flows, `0` paywall or unattached-SI dependencies, and `0` post-repair future versions.
  - Excluded `FZ-W0-DEFECT-WB-PR-0002` (gypsum `9388e829`) due to `Set A EP-02` / `CASE-001` exposure.
  - Excluded `P2-PAYWALL-P1` (hot-rolled steel `9c3a6c6e`) under the exact same `PAYWALL_CHECK` exclusion rule as `P2-PAYWALL-P2` / `P2-PAYWALL-P3`: upstream status `draft_for_review` targeting post-snapshot draft `9c3a6c6e@01.01.004`, CLI HTTP 403 Elsevier PDF requiring browser download, and dependency on an unattached archived SI file (`chen-si.docx`).
  - Excluded `P2-PAYWALL-P2` and `P2-PAYWALL-P3` because they require closed subscription-paywall articles.
  - Promoted authentic, live-DB, zero-leakage `FZ-W0-DEFECT-WB-PR-0005` (`process/44fa277c-7a2e-4732-b7a7-5f9f31cf6d29@01.01.001`, transformer metal stock -> generic copper wire, 36+ real downstream consumers, 0 future versions, 0 paywall/SI dependency) into `FORMAL-D-01`, yielding `8` formal `POISONED_REPLACE` live-DB commissions and `0` remaining Class D reserves.
  - Excluded `32` `ELEC-2023-CN-*` provincial electricity rows because they depend on an unattached internal workbook (`20261124-for-discussion-updated.xlsx`).
  - Excluded `3` abandoned flow cards.
- **`archive/draft-saved/` (`21` runs, `130` `needs_revision` verdicts)**: Audited in full and excluded from zero-attachment formal execution because post-Nov-30 draft reviews explicitly reference unattached local author scripts (`calc_balance.py`), private EIA PDFs, newly minted Dec 3–6 flows absent from `d_full_20261130_readonly`, or follow-up repair attempts of live-DB defects (which must stay out to prevent answer leakage).
- **`central-packages/` (`101` wait-reason memos, `10` `member-*.json`)**: Wait-reason memos are orchestration/queue states rather than standalone dataset revision orders, and all 10 `member-*.json` cards lack locked target flow versions in `d_full_20261130_readonly`.
- **`validation/maintenance-20261126/` (`10` memos)**: Audited (strictly excluding Dec 12 `lci_*_20261212` folders) and excluded because they are workbench CLI/runtime engineering maintenance returns (`DSH concurrency`, `artifact-scope`, `flow-lock CLI`, `kaolin expand-package`) rather than LCI process maintenance orders.
- **`inbox/htam-retirement/` (`28` wait/revision memos)**: Orchestration handoff notes without standalone pre-revision target processes in `d_full_20261130_readonly`.

## 5. Verification Gates Passed

- Clean author isolation (`verify_author_workspace_clean` on every formal `public_goal.json`): **32 / 32 PASS (0 violations)**
- Zero future-version leakage in Class D (`future_version_leakage_audit.json`): **VERIFIED**
- Cross-commission independence (unique near-duplicate cluster, activity cluster, primary flow UUID, target process UUID, and defect source across all formal commissions): **VERIFIED**
- Personal path / PII / secret leaks across all Phase 4 deliverables: **`0`**
