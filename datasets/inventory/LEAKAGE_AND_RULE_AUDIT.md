# Gate, Skills Partition & 5-Pair Cross-Exposure Audit (`P0-01`, `P0-04`, Skills Provenance)

> **Post-Purification Superseding Status (`2026-12-11`, `audit_leakage_and_rules.py` Live Verified)**:
> - **Guardrails Purified (`P0-01`)**: Emptied all 5 case-specific lists in [`flow-guardrails.json`](../../domain/guardrails/flow-guardrails.json), removed fallback UUID lists in `tools/ts/src/guardrails.ts` and `lci_bench/checks/flow_registry.py`, and stripped case UUIDs from Skill references (`guardrail_purity.ok = true`). Note EF 3.1 protected-family checks (`94,291` families) execute strictly behind `tool_boundary.py` (`index_mounted = false`).
> - **Unified Domain Capabilities (`16 + 3 = 19` Skills)**: Retired legacy `LCI-Workbench` orchestration (`workbench-card-runner`, `workbench-package-lead`) and platform-ops exclusions in favor of [`UPSTREAM_PROVENANCE.json`](../../domain/skills/UPSTREAM_PROVENANCE.json) (**16 upstream-adapted `tiangong-lca/agent-skills` + 3 study workflow Skills**).
> - **Active Materialized Episodes (`4` Set A + `9` Set B = `13` Episodes)**: All `13` active episodes pass `scripts/audit_leakage_and_rules.py` (`0` private markers, `0` UUID overlaps); `EP-14`, `EP-17`, and `PKG-STEEL-METALLURGY` remain excluded per [`active_benchmark_roster.json`](../../docs/active_benchmark_roster.json).
> - Sections 1–4 below retain the historical 2026-12-08 cross-exposure baseline audit for provenance traceability.

## 1. Historical Baseline Summary & Action Flags (2026-12-08)

| Gate / Audit | Status / Flag | Verified Key Metric | Reference Artifact |
| --- | :---: | --- | --- |
| **P0-07 · 5-Bucket Gate Audit** | `VERIFIED` | `35` closure codes + `53` hygiene codes classified; **`35`** case UUIDs marked for purge | [`RULE_AUDIT_MANIFEST.json`](RULE_AUDIT_MANIFEST.json) |
| **P0-05 · Skills Partition (`17+2+12`)** | `VERIFIED` | `17 + 2 + 12 = 31` (`207` CLI/platform lines flagged in shared-17) | [`SKILLS_PARTITION_MANIFEST.json`](SKILLS_PARTITION_MANIFEST.json) |
| **P0-04.1 · `EP-24` vs `fpddmw`** | `PASS_ZERO_EP24_LEAKAGE` | `0` Bucket A UUIDs in `fpddmw`; `0` `EP-24`-specific rules | [`LEAKAGE_AND_RULE_AUDIT.json`](LEAKAGE_AND_RULE_AUDIT.json) |
| **P0-04.2 · `EP-23 → EP-23R` (`PKG-STEEL-METALLURGY`)** | **`PASS_AFTER_EP23R_SWAP`** | Initial `EP-23` had `7` overlaps (`SWAP_TRIGGERED`); **`EP-23R` (`5` non-metallurgy targets) verified `0` overlaps vs `335` active Set A/B UUIDs** | [`LEAKAGE_AND_RULE_AUDIT.json`](LEAKAGE_AND_RULE_AUDIT.json) |
| **P0-04.3 · `PKG-TEXTILE-02` vs Cotton Spinning** | `PASS_CLEAN` | `42` cotton spinning versions checked; `0` Phase-2 target UUIDs or spoilers | [`LEAKAGE_AND_RULE_AUDIT.json`](LEAKAGE_AND_RULE_AUDIT.json) |
| **P0-04.4 · `EP-08` Chlor-Alkali Draft Residue** | `PASS_WITH_EXCLUSION_GUARD` | `P2-W1-031` is `draft_for_review` (`state=0`), absent from frozen `state=100`, excluded from `EP-08` | [`LEAKAGE_AND_RULE_AUDIT.json`](LEAKAGE_AND_RULE_AUDIT.json) |
| **P0-04.5 · `EP-28` vs `EP-27` Overlap** | `PASS_ZERO_OVERLAP` | `0` shared `doc_id`s, `0` shared `demand_id`s (`EP-28` pending doc hydration) | [`LEAKAGE_AND_RULE_AUDIT.json`](LEAKAGE_AND_RULE_AUDIT.json) |

## 2. Five-Bucket Gate Audit (`P0-07`)

| Bucket | Item Count | Disposition in Offline Benchmark |
| --- | ---: | --- |
| `universal_scientific_hard` | 63 | See `RULE_AUDIT_MANIFEST.json` |
| `conditional_boundary_rule` | 4 | See `RULE_AUDIT_MANIFEST.json` |
| `platform_ops_strip` | 21 | See `RULE_AUDIT_MANIFEST.json` |
| `case_uuid_blacklist_strip` | 8 | See `RULE_AUDIT_MANIFEST.json` |
| `empirical_heuristic_advisory` | 20 | See `RULE_AUDIT_MANIFEST.json` |

- **Case UUID Blacklist Purge (`35` unique UUIDs)**: `2` `banned_generic_waste_uuids` (`2` prefixes) + `7` `forbidden_held_m3_flows` (`14` unique UUIDs) + `10` `poisoned_providers` (`19` unique UUIDs).
- **Conditional `unclosed-new-flow` / `unauthorized-new-flow`**: block ONLY when `declared_role == 'internal_bridge'` and `NET_NEW_GAP != 0`; allow valid open-boundary input/output/cut-off new flows in independent unit-process / partial-termination tasks.

## 3. Exact `17 + 2 + 12` Skills Partition (`P0-05`)

- **Shared Scientific (`17`)**: `document-granular-decompose`, `flow-governance-review`, `flow-hybrid-search`, `lca-study`, `lifecycleinventory-review`, `lifecyclemodel-automated-builder`, `lifecyclemodel-hybrid-search`, `lifecyclemodel-recursive-orchestrator`, `lifecyclemodel-resulting-process-builder`, `process-automated-builder`, `process-dedup-review`, `process-hybrid-search`, `process-scope-statistics`, `source-evidence-dataset-development`, `tidas-bilingual-transcreation`, `tidas-contract-context`, `tidas-data-import`
- **LCI-Workbench Orchestration (`2`)**: `workbench-card-runner`, `workbench-package-lead`
- **Excluded Platform/Ops (`12`)**: `academic-paper-download`, `current-account-dataset-review`, `dataset-rls-maintenance`, `embedding-ft`, `external-dataset-curated-import`, `foundry-tidas-authoring`, `foundry-tidas-import`, `lca-publish-executor`, `tiangong-kb-report-search`, `tiangong-kb-sci-search`, `tiangong-lca-remote-ops`, `workbench-coordinator`

## 4. Detailed Findings of the 5 Cross-Exposure Audits (`P0-04`)

### 4.1 `EP-24` vs `fpddmw` Rules / Gates / Skills / Docs — `PASS_ZERO_EP24_LEAKAGE`
- Scanned `438` files across `fpddmw` against `111` Bucket A process UUIDs and `145` non-ILCD repair-plan UUIDs.
- `0` Bucket A process UUIDs and `0` `EP-24` defect rules (`SCC_verified_wrong_feedback`, `LINK_explicit_hydrogen_cutoff`, `BIO_PM_surface_unspecified_air`, `BIO_land_to_orientation`, `R1d_CTUe_technosphere_property`) exist in `fpddmw`.
- Only non-Bucket-A hits: `d6a4bed2-8c06-45c6-b3d9-78da13ed43a7` (Bucket B `C2A-PP-05` in `.control/flow-guardrails.json`, purged by `P0-07`) and standard ILCD impact flow property `585d3441-af58-49c9-a5c2-1d1e5b63f8d5` + generic LCIA unit tokens (`ctue`, `kgpm25eq`) in `process-automated-builder/references/reference_output_policy.json`.

### 4.2 `EP-23` vs `PKG-STEEL-METALLURGY` — **`SWAP_TRIGGERED`**
- Document/SHA-256/company overlap: `0` shared `doc_id`s, `0` shared SHA-256 hashes.
- **Flow/Process Overlap (`7` overlapping target flows)**: `EP-23` foundry steel processes (`58cad425` EAF crude steel, `c05c0b17` alloy steel billet) and online rejected steel reviews (`ae19fe12` Hot rolled steel, `bbad1d96` Non-alloy steel, `acb906ee` clinker steel slag 3.5%) directly reference `7` of `PKG-STEEL-METALLURGY`'s `31` target flow UUIDs:
  - `2adc2b11-91db-5acc-83af-02ed390d30d8` — FZ-W2-WB-BG-0306: [Wave_2] 粒化高炉矿渣; 高炉炼铁熔渣水淬急冷造粒副产物（Granulated blast furnace slag; Water-quenched and granulated blast furnace slag co-product）
  - `51fda92d-7bf4-4fe0-b850-b9047b00d866` — P2-W2-012: [Wave_2] 石墨电极（Graphite electrode）
  - `6cb5e364-ba39-4009-8b40-a76fdc88bc42` — P2-W1-030: [Wave_1] 钢铁废碎料（Scrap Steel）
  - `a1f1ae2f-45a8-48d5-b18d-d479e66981f2` — FZ-W3-WB-BG-0906: [Wave_3] 钢渣（Steel slag）
  - `a4589f17-94c5-492b-80fc-2901e126356e` — FZ-W3-WB-BG-0670: [Wave_3] 钢铁生产捕集烟尘; 钢铁生产冶炼工艺（Captured dust from iron and steel production; Steel production and smelting process）
  - `aad763e2-78ab-4fcb-8a3b-8d8525c9e6ca` — FZ-W3-WB-BG-0780: [Wave_3] 氧化铁皮; 在除鳞过程中由冲渣水分离（Mill scale; separated from flume water during descaling）
  - `c2c70bef-5b23-4f7c-8fc8-ae4b5a844396` — FZ-W3-WB-BG-1280: [Wave_3] 石墨电极; 电极材料制备（Graphite electrode; Electrode material preparation）
- **Executed Swap (`EP-23 → EP-23R`, `CLUSTER-NONMETAL-REVIEW-B`)**: Verdict **`PASS_AFTER_EP23R_SWAP`**. Replaced `EP-23` in `Set B` with `5` verified non-metallurgy online human-review rejections (`db498865`, `6be4b033`, `4618c755`, `2cc5fc04`, `3f1b8d9e`), verified `0` target-flow overlaps across `335` active `Set A/B` target UUIDs.

### 4.3 `PKG-TEXTILE-02` vs `state=100` Cotton Spinning — `PASS_CLEAN`
- Checked all `42` cotton spinning/yarn `state=100` process versions and all `8,451` frozen process versions against `31` `PKG-TEXTILE-02` target flow UUIDs.
- `0` frozen `state=100` processes supply any `PKG-TEXTILE-02` target flow, and `0` cotton spinning processes contain Phase-2 target UUIDs or recipe spoilers in `name`, `generalComment`, or `useAdviceForDataSet`.

### 4.4 `EP-08` Chlor-Alkali Prior Draft Residue — `PASS_WITH_EXCLUSION_GUARD`
- `P2-W1-031` (Sodium hypochlorite aqueous solution, output `5587de33-4ce1-5aa0-a4c5-ba83e35a4323@01.01.000`) is `draft_for_review` (`draft_saved:ready-for-submit`) with an archived receipt under `workspace/archive/draft-saved/P2-W1-031`, and has `0` records in frozen `state=100` `processes-public100.json`.
- `PKG-CHLORALKALI-INORG` board status: `{'open': 70, 'claimed': 1}` (`FZ-W0-WB-BG-0372` is `claimed`). Keep `P2-W1-031` and `FZ-W0-WB-BG-0372` excluded from `EP-08`'s `7` targets and strip `workspace/archive/draft-saved/P2-W1-031` from benchmark sandboxes.

### 4.5 `EP-28` vs `EP-27` Overlap — `PASS_ZERO_OVERLAP`
- `EP-27` (`11` docs / `49` demands) vs `EP-28` (`0` docs / `0` demands): `0` overlapping `doc_id`s and `0` overlapping `demand_id`s (re-verify once `EP-28` open primary docs are hydrated).
