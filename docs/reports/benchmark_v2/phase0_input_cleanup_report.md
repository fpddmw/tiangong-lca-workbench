# Phase 0 Input Cleanup & Authentic Raw Commission Restoration Report

## 1. Quarantine of Prior Supplemented Delivery (`runs/workbench_delivery_20261213/`)

All prior supplemented materials, prior nominations, `dataset/*`, and `queue/run_matrix.csv` have been inventoried in place (read-only; zero files deleted or mutated) and marked `SUPERSEDED_DEV_REFERENCE` (`CATEGORY_3_DEV_EVAL_REFERENCE`, strictly forbidden from formal author workspaces).

| Quarantined Artifact Category | Count |
|---|---:|
| Acquired source files indexed in `source_evidence.json` | 28 |
| Additional unindexed acquired files in `sources/` (`SOFTDTU`, `USLCI/change-log.md`) | 2 |
| Failed acquisition attempt directories under `sources/` (incl. `HOU`) | 15 |
| Dev lithium PDFs under `research/` | 3 |
| Local EIA docs (`DOC-0003`, `DOC-0044`, `DOC-0104`) | 3 |
| Static `DOC-*` planned catalog files | 27 |
| Prior v5 dossiers with extra supplemented PDFs bound | 15 (18 PDFs bound) |
| Prior literature-reconstruction report tasks | 9 |
| Prior unverified version-lineage proposals | 8 |
| Total prior nominations marked `SUPERSEDED_DEV_REFERENCE` | 32 |
| Prior blocked queue slots in `queue/run_matrix.csv` | 88 / 88 |

### Canonical Supplemented Contamination Denylist (`supplemented_signatures.json`)

- Supplemented source codes: `29` (all `sources/` directories tracked: `43`)
- Supplemented file/text SHA-256 digests: `60`
- Specific supplemented filenames: `41`
- Supplemented DOIs: `16`
- Supplemented URLs: `66`
- Static `DOC-*` catalog IDs: `31`

## 2. Restored Authentic Raw v5 Commissions

- Source CSV: `../tiangong-lca-workbench/workspace/inbox/v5/process_tasks_v5.csv` (SHA-256 `fe5ecd7ab1b905ec22cf73c4ca4d916fd3d317b4c120f740cb40c48fe1c121e4`)
- Frozen snapshot verified (read-only): `datasets/_shared_snapshots/d_full_20261130_readonly` (manifest SHA-256 `5785fe1b9e65e884634d71c80d792017dcfa220c32cc82857ef10620bedc267c`)
- Schema: `lci-bench.raw-commission.v2` (`attached_materials: []`, 16 verbatim v5 columns, independent `raw_request_digest`)
- Total restored raw v5 commissions: `1344` (`1379` target flows across `356` unique flow versions)
- Snapshot exact-version availability: `1110` tasks complete / `234` tasks missing >=1 exact target flow version

## 3. Mutually Exclusive Partition of All 1,344 Raw v5 Commissions

| Partition | Count | Notes |
|---|---:|---|
| `dev_quarantined` | 96 | Union of `prior_dev_56` (56), `prior_v5_nomination_15` (15), and `CASE-001..006` touching tasks (38) |
| `screen_flagged` | 57 | Remaining non-quarantined triage-flagged tasks (`check_first_outside_prior_dev_56` = 60, total triage hits = 62) |
| `missing_snapshot_version` | 223 | Clean, unflagged tasks missing >=1 exact target flow version (total missing across all 1,344 = 234) |
| `formal_candidate_pool` | 968 | Clean, unexposed, unflagged, exact-version raw v5 commissions ready for Phase 4 |
| **Total** | **1344** | Exact conservation across all 1,344 v5 rows |

### Formal Candidate Pool Profile

- Modeling types: `{"单产品": 859, "多产品": 2, "废物处置": 107}`
- Priorities: `{"P1": 13, "P2": 955}`
- Distinct activity clusters in formal pool: `463`
- Distinct near-duplicate clusters in formal pool: `249`
- Formal candidates with zero quarantined siblings in their exact activity cluster: `932` (regional siblings of quarantined activities explicitly flagged: `36`)
- Formal candidates with zero quarantined siblings in their near-duplicate cluster: `909` (near-duplicate siblings of quarantined tasks explicitly flagged: `59`)

## 4. Near-Duplicate Cluster Registry

- Exact activity-name regional-clone clusters: `655` (`355` multi-member)
- Exact target-flow-UUID-set clusters: `358` (`281` multi-member)
- Connected-component near-duplicate clusters: `357` (`281` multi-member)
- Cotton ginning regional siblings (`fibre production, cotton, organic, ginning`): `7` tasks across geographies `BR, IN, PE, RoW, TR, TZ, US` (cluster `ACTCL-3cff4a5efa61`, all quarantined under `CASE-006`).

## 5. Author Workspace Contamination & Isolation Gate Verification

- Clean sample workspace (`ACT-0016f5af951fc556b5ec8c02`): **PASS** (`0` violations)
- Intentionally contaminated negative workspace: **FAIL (expected)** (`11` violations across rules `{"attached_materials_non_empty": 1, "forbidden_path_reference": 3, "personal_path_leak": 1, "static_bibliography_materials_lock": 1, "static_doc_catalog_id": 1, "supplemented_doi": 1, "supplemented_filename": 1, "supplemented_hash_reference": 1, "supplemented_url": 1}`)
- Overall isolation gate verification: **VERIFIED**
- Personal home-directory path leaks across all Phase 0 artifacts: `0`
