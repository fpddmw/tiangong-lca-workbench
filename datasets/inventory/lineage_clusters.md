# Lineage Clusters & Layer 3 / Layer 4 Accounting

## 1. Layer 3 & Layer 4 Summary Counts

| Metric | Count | Definition |
| --- | ---: | --- |
| Candidate Episodes (`EP-01`–`EP-30`) | 30 | `Group I` (9), `Group II` (11), `Group III` (6), `Group IV` (4) |
| Total Natural Stages ($\sum K_i$) | 51 | Strictly reflects natural dependency (`K=1..3`; zero forced 3-act stitching) |
| **Layer 3 · Independent Clusters (`EP-01`–`EP-30`)** | **28** | Collapses `EP-02` + `EP-10` + `EP-11` Stage 1 into `CLUSTER-PKG08` |
| **Layer 3 · Total Clusters (incl. Pure `open` Reserve)** | **32** | Adds `PKG-PV-FLUORO-SILICON`, `PKG-STEEL-METALLURGY`, `PKG-NONFERROUS-CIRCULAR`, `Wave_A_ready_now` |
| **Layer 4 · `post_freeze_eval_eligible` Episodes (`EP-*`)** | **6** | EP-14, EP-15, EP-16, EP-17, EP-24, EP-28 |
| **Layer 4 · `post_freeze_eval_eligible` `EP-*` Clusters** | **6** | Zero `prior_production` AND zero `prior_method_or_rule_use` (incl. `general_policy_rule_only`) |
| **Layer 4 · Strict Zero-Exposure `open` Reserve Slices** | **8** | `PKG-PV-FLUORO-SILICON`, `PKG-STEEL-METALLURGY`, `PKG-ELECTRONICS-SEMI`, `PKG-PAPER-PRINT-WOOD`, `PKG-BATTERY-RECYCLE`, `PKG-AGRI-FOOD-BIOFERM`, `Wave_A_ready_now` |
| **Layer 4 · Clean Zero-Exposure Corpus Documents** | **701** | Materialized local: 85; `url_doi_only`: 616 |

## 2. Primary Lineage Cluster Collapse (`CLUSTER-*`)

| Cluster ID | Member Episodes / Reserve | Collapse Rationale & Cross-Cluster Dependencies | `post_freeze_eval_eligible` |
| --- | --- | --- | :---: |
| `CLUSTER-AG-PASTE` | EP-12 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-AGRI-BIOFERM` | EP-17 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-AIRSEP` | EP-05 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-APPLE-REUSE` | EP-20 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-BATTERY` | EP-16 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-CCU-ACETONE` | EP-18 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-CHLORALKALI` | EP-08 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-COPPER-POISON` | EP-21 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-ELEC` | EP-01 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-ELECTRONICS` | EP-14 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-EP27-ADMISSION` | EP-27 | Controlled mix of `rejected:admission-boundary` + `Wave_A_ready_now`; general `data_admission` policy in `policy.json` only | `false` |
| `CLUSTER-GOVERN-CASE-UNPACK` | EP-30 | Feishu `govern_repoint_or_unpack` pool; `EP-29` shares waste-archetype policy linkage with `EP-06`, `EP-30` shares case-detachment principle with `EP-21`/`EP-26` | `false` |
| `CLUSTER-GOVERN-WASTE` | EP-29 | Feishu `govern_repoint_or_unpack` pool; `EP-29` shares waste-archetype policy linkage with `EP-06`, `EP-30` shares case-detachment principle with `EP-21`/`EP-26` | `false` |
| `CLUSTER-GRANULARITY-DIAG` | EP-28 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-HELD-M3-CTUE` | EP-25 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-MATRIX-AUDIT-TOPO` | EP-24 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-OFFSHORE` | EP-13 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-PAPER-WOOD` | EP-15 | Distinct domain/source/audit lineage | `true` |
| `CLUSTER-PKG08` | EP-02, EP-10, EP-11 | Shared `PKG-08` building-materials engineering lineage (`EP-02` + `EP-10` + `EP-11`) | `false` |
| `CLUSTER-POISON-VS-FP` | EP-26 | Combines `.control/flow-guardrails.json` poisoned providers (cross-linked with `EP-02`/`EP-05`/`EP-06`/`EP-21`) + `matrix-audit` 158 false positives | `false` |
| `CLUSTER-POLYMER` | EP-09 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-PV` | EP-07 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-REO-SC` | EP-19 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-REVIEW-A` | EP-22 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-STEEL-REVIEW-B` | EP-23 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-TEXTILE` | EP-03 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-WASTE` | EP-06 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-WATER` | EP-04 | Distinct domain/source/audit lineage | `false` |
| `CLUSTER-NONFERROUS-CIRCULAR` | PKG-NONFERROUS-CIRCULAR | Untouched Feishu `open` reserve slice (zero production/rule overlap) | `true` |
| `CLUSTER-OPEN-WAVE-A` | Wave_A_ready_now | Untouched Feishu `open` reserve slice (zero production/rule overlap) | `true` |
| `CLUSTER-PV-FLUORO-SILICON` | PKG-PV-FLUORO-SILICON | Untouched Feishu `open` reserve slice (zero production/rule overlap) | `true` |
| `CLUSTER-STEEL-METALLURGY` | PKG-STEEL-METALLURGY | Untouched Feishu `open` reserve slice (zero production/rule overlap) | `true` |

## 3. Zero-Exposure `open` Reserve Shortlist (Live Board Audit)

| Package / Slice | Tier | Total | Live `open` | With URL/DOI | With Source Hints | `prior_production` | `prior_method_or_rule_scope` | Clean Reserve Eligible |
| --- | --- | ---: | ---: | ---: | ---: | :---: | --- | :---: |
| `PKG-CHLORALKALI-INORG` | P0-联产与共享底座 | 71 | 70 | 43 | 70 | `false` | `general_policy_rule_only` | `false` |
| `PKG-PV-FLUORO-SILICON` | P1-重点产业链 | 37 | 37 | 19 | 37 | `false` | `none` | `true` |
| `PKG-STEEL-METALLURGY` | P1-重点产业链 | 31 | 30 | 16 | 30 | `false` | `none` | `true` |
| `PKG-TEXTILE-02` | P1-重点产业链 | 31 | 30 | 12 | 30 | `false` | `none` | `true` |
| `PKG-NONFERROUS-CIRCULAR` | P1-重点产业链 | 34 | 33 | 13 | 33 | `true` | `none` | `false` |
| `PKG-BATTERY-RECYCLE` | P1-重点产业链 | 16 | 16 | 9 | 16 | `false` | `none` | `true` |
| `PKG-PAPER-PRINT-WOOD` | P2-空白行业重建 | 30 | 30 | 16 | 30 | `false` | `none` | `true` |
| `PKG-ELECTRONICS-SEMI` | P2-空白行业重建 | 22 | 22 | 10 | 22 | `false` | `none` | `true` |
| `PKG-AGRI-FOOD-BIOFERM` | P2-空白行业重建 | 69 | 69 | 37 | 69 | `false` | `none` | `true` |
| `Wave_A_ready_now` | Atomic-Wave-A | 131 | 63 | 28 | 63 | `false` | `none` | `true` |
