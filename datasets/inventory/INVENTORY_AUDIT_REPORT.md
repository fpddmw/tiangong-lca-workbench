# ICML 2027 LCI Database Lifecycle Dataset — Inventory Audit Report

> **Executive Scope**: Cross-repository read-only audit of the frozen `state=100` database, `500+` primary document corpus, `30` candidate episodes (`EP-01`–`EP-30`, `51` natural stages), zero-exposure Feishu `open` reserve pool, and the 4 confirmed pilot episodes (`EP-02`, `EP-10`, `EP-22`, `EP-27`).

## 1. Verified Layer 1–4 Scale Accounting

| Layer | Asset Scope | Verified Count | Authoritative Evidence |
| :--- | --- | ---: | --- |
| **Layer 1 · Environment Base** | Frozen `2026-11-30` `state=100` Processes | **5,881** unique (`8,451` versions) | `htam/.../matrix-audit-20261129/frozen/processes-public100.json` |
| **Layer 1 · Environment Base** | Frozen `Flows`, `Models`, `EF 3.1` | `6,956` Flows, `96` Models, `25` Methods (`89,070` factors) | `SNAPSHOT-MANIFEST.json` (`99.74%` flow coverage) |
| **Layer 1 · Early Anchor** | `2026-09-21` Process Census | `5,569` selected (`5,569` rows) + `487` historical | `state100-compute-20260921/{selected,historical}-process-versions.csv` |
| **Layer 1 · Document Corpus** | Materialized Usable Primary Docs (`valid_pdf` + `encrypted_pdf` + `non_pdf_source`) | **1,425** | Exceeds `500+` target; deduplicated from `3,846` raw local files |
| **Layer 1 · Document Corpus** | Total Deduplicated Corpus (incl. Feishu `url_doi_only`) | **2,220** | `corpus_documents_ledger.jsonl` |
| **Layer 1 · Human Audit Truth** | `matrix-audit` + `workbench.sqlite` + Online `review list` | `120` Bucket A, `236` Bucket B, `158` False Positives; `197` SQLite; `1,242` online (`734` rejected) | Non-circular scientific ground-truth anchors |
| **Layer 2 · Candidate Targets** | `EP-01`–`EP-30` & Live Feishu Board | `30` episodes / `51` stages; `2,021` Feishu demands (`1,298` `open`) | `episode_candidates_ledger.json` & live `demand.py` |
| **Layer 3 · Independent Clusters** | Clustered Inference Units (`CLUSTER-*`) | **28** (`EP-01`–`EP-30`) / **32** (with pure `open` reserve) | `lineage_clusters.md` (`EP-02`+`EP-10`+`EP-11` collapsed to `CLUSTER-PKG08`) |
| **Layer 4 · Zero-Exposure Clean Pool** | Strictly `post_freeze_eval_eligible` Units | **6** `EP-*` clusters (`6` episodes) + **8** `open` reserve slices; **701** clean docs (`85` local) | Strict zero production & zero method/rule overlap |

## 2. Gap Analysis of `EP-01`–`EP-30` & Zero-Exposure Reserve Replacements

### 2.1 Critical Materialization & Integrity Findings
- **Git LFS Unhydrated Pointers (`898` unique `sha256`s in `htam`)**: Legacy Foundry workspaces (including `EP-19` Bayan Obo scandium papers/patents and part of `EP-01` electricity reports) contain 131-byte Git LFS pointers rather than binary PDFs. Running `git lfs pull` in `htam` (or re-hydrating from `workbench/workspace/`) is required before freezing those packages.
- **Corrupted / HTML-Error Stubs (`79` unique `sha256`s excluded)**: Detected via magic-byte header verification (`<html`, `<!DOC`, 0-byte empty, or `PdfReadError`) across `workbench` (`48` unique) and `htam` (`31` unique after cross-repo dedup). Excluded from usable primary documents.
- **Exposure Leakage Audit (`EP-01`–`EP-30`)**:
  - `11` episodes have direct capsule/guardrail/case exposure in `experiments/icml2027_v3/`, `.control/flow-guardrails.json`, or `workflows/`: `EP-01`, `EP-02`, `EP-04`, `EP-05`, `EP-06`, `EP-07`, `EP-18`, `EP-20`, `EP-21`, `EP-25`, `EP-26`.
  - `5` episodes have general policy/rule-level overlap ONLY (zero specific target cards/PDFs leaked): `EP-08`, `EP-23`, `EP-27`, `EP-29`, `EP-30`.
  - `14` episodes have zero method/rule overlap (`EP-03`, `EP-09`, `EP-10`, `EP-11`, `EP-12`, `EP-13`, `EP-14`, `EP-15`, `EP-16`, `EP-17`, `EP-19`, `EP-22`, `EP-24`, `EP-28`), of which **`8` episodes** (`EP-14`, `EP-15`, `EP-16`, `EP-17`, `EP-24`, `EP-28` + `EP-03` Stage 2 + `EP-10` at rule-level only) also have `prior_production = false` (note `EP-10` PDFs were mirrored in `PKG-08` production attempts so `EP-10` is `prior_production = true`).

### 2.2 Flagged Episode Gaps & Concrete `open` Reserve Replacements

| Flagged Episode | Identified Gap / Risk | Recommended Action / Zero-Exposure `open` Reserve Replacement |
| --- | --- | --- |
| `EP-01` (Electricity 2022→2023) | Exposed in `H7` + `docs/topics/electricity.md` + partial LFS pointers | Keep strictly in `Set A` (historical calibration); do not use in `Set B` |
| `EP-07` (China PV Chain) | Heavily exposed in `C3`, `H1`, `Exp 4B` | Replace in zero-exposure `Set B` with **`PKG-PV-FLUORO-SILICON`** (`37` live `open` cards, `19` with URLs/DOIs, 0 exposure) or wind equipment |
| `EP-19` (Bayan Obo Sc₂O₃) | Local Foundry PDFs are Git LFS pointers (`needs_hydration_or_replacement`) | Hydrate via `git lfs pull` in `htam`, OR replace with **`PKG-NONFERROUS-CIRCULAR`** (`33` live `open` cards, `13` with URLs/DOIs) |
| `EP-20` / `EP-21` (Apple / Cu) | Direct `C4` & guardrail exposure (`C2A-PP-03`, `V2-PP-10`) | Keep in `Set A`; pair `Set B` metallurgy/circularity with **`PKG-STEEL-METALLURGY`** (`30` live `open` cards, `16` with URLs/DOIs) |
| `EP-08`, `EP-14`, `EP-15`, `EP-16`, `EP-17` | Primary sources are currently Feishu URL/DOI citations (`partial_gap`) | Download/hydrate the `43 + 10 + 16 + 9 + 37 = 115` open URL/DOI references locally prior to freeze (`post_freeze_eval_eligible` core!) |
| `EP-13` (Offshore Fabrication/O&M) | Only `7` cards in `PKG-MARINE-OFFSHORE`, local PDF density sparse (`partial_gap`) | Augment with clean `Wave_A_ready_now` (`63` live `open`, `28` with URLs/DOIs) or `PKG-STEEL-METALLURGY` |

## 3. Automated Double-Blind & Privacy/Redline Hygiene Audit

<!-- HYGIENE_AUDIT_BLOCK_START -->
- **Status**: **`PASS`** (`scripts/audit_hygiene.py` exit code `0`)
- **Scope Audited**: `6` core deliverable files (`_cache/` removed)
- **Dynamic In-Memory Token Checks**: `10` personal handles + `53` online account/owner UUIDs checked (`0` matches found)
- **Privacy / Credential / License Violations**: **`0`** (home-user paths, emails, Supabase endpoints, Feishu/Lark URLs & ID tokens, API keys/JWTs, private commercial `ecoinvent` directories, machine hostnames)
- **Schema & Referential Integrity Errors**: **`0`** (`2,220` unique `corpus_documents_ledger.jsonl` records, `30` episodes / `51` natural stages in `episode_candidates_ledger.json`, 100% `doc_id` resolution, strict `post_freeze_eval_eligible` invariant verified)
<!-- HYGIENE_AUDIT_BLOCK_END -->

