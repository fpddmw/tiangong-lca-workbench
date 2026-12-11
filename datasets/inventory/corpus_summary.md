# Corpus Documents Inventory Summary (`500+` Deduplicated Primary Pool)

> **Scope & Hygiene**: Deduplicated inventory across `tiangong-lca-workbench/workspace/`, `htam/` (strictly excluding `.local-private/` commercial `ecoinvent` data and `.toolchain/`), and live read-only Feishu demand board citations (`2,021` demands). All personal handles, account UUIDs, emails, Feishu/Supabase URLs, and home-directory paths have been stripped.

## 1. Deduplication Funnel (Raw Assets → Deduplicated Ledger)

| Funnel Stage | Count | Notes |
| --- | ---: | --- |
| Raw local PDF files scanned (`workbench` + `htam`) | 3,781 | `workbench`: 1,617; `htam` (excl. `.local-private` & `.toolchain`): 2,164 |
| Raw non-PDF primary source files (`workspace/sources/`) | 65 | `.html`, `.doc`, `.xlsx`, `.csv` |
| Unique local PDF `sha256` hashes | 2,383 | Valid PDF: 1,383; Encrypted PDF: 23; Git LFS pointers (unhydrated): 898; Corrupted/HTML stubs (excluded): 79 |
| Materialized usable local primary files (after DOI/title dedup) | 1,425 | Exceeds the `500+` primary corpus floor (`valid_pdf` + `encrypted_pdf` + `non_pdf_source`) |
| Unique Feishu `url_doi_only` references added | 795 | Deduplicated external URLs/DOIs not yet materialized locally |
| **Total deduplicated records in `corpus_documents_ledger.jsonl`** | **2,220** | Unique `doc_id`s (`DOC-0001`–`DOC-2220`) |

## 2. Breakdown by Document Genre (`doc_genre`)

| `doc_genre` | Total Records | Materialized Local | `post_freeze_eval_eligible` |
| --- | ---: | ---: | ---: |
| `standard_or_yearbook` | 822 | 86 | 567 |
| `distractor_same_domain` | 577 | 577 | 4 |
| `eia_report` | 514 | 514 | 77 |
| `journal_paper` | 195 | 147 | 41 |
| `acceptance_monitoring` | 62 | 62 | 1 |
| `single_metric_or_epd` | 50 | 39 | 11 |

## 3. Breakdown by Industrial Sector (`sector`)

| `sector` | Total Records | Materialized Local | `post_freeze_eval_eligible` |
| --- | ---: | ---: | ---: |
| `general_industrial` | 695 | 354 | 322 |
| `water_wastewater` | 228 | 223 | 3 |
| `metals_metallurgy` | 215 | 147 | 53 |
| `polymers_plastics` | 202 | 131 | 69 |
| `chemicals_chloralkali` | 137 | 34 | 93 |
| `waste_hazwaste` | 127 | 104 | 7 |
| `construction_materials` | 121 | 90 | 21 |
| `pv_silicon_fluoro` | 121 | 97 | 21 |
| `textiles_apparel` | 93 | 80 | 11 |
| `electronics_semiconductor` | 86 | 28 | 50 |
| `electricity_grid` | 81 | 77 | 3 |
| `battery_energy_storage` | 65 | 45 | 16 |
| `forestry_paper_wood` | 21 | 4 | 16 |
| `agri_food_bioferm` | 15 | 2 | 13 |
| `transport_freight` | 13 | 9 | 3 |

## 4. Redistribution, Pre-Parsing & 5-Dimension Exposure Breakdown

| Dimension / Status | Count | Share of Ledger |
| --- | ---: | ---: |
| `open_redistributable` | 2,057 | 92.7% |
| `doi_hash_hydration_only` | 163 | 7.3% |
| `preparsed_status = true` (local `.md`/`.txt` siblings) | 681 | 30.7% |
| `preparsed_status = false` | 1,539 | 69.3% |
| `prior_production = true` | 1,494 | 67.3% |
| `prior_method_or_rule_use = true` | 713 | 32.1% |
| **`post_freeze_eval_eligible = true` (Zero-Exposure Clean Pool)** | **701** | **31.6%** |

### Snapshot Temporality (`snapshot_temporality`)

| Temporality | Count |
| --- | ---: |
| `n/a` | 1,235 |
| `pre_20261130` | 792 |
| `pre_20260921` | 152 |
| `post_20261130` | 41 |
