# Set B `v3` Open-Goal Readiness Inventory (`e53dff1`)

> **Read-Only Audit Scope**: Verified against commit `e53dff1` (`lci-bench.public-goal.v3` + three-layer evaluation roles), `active_benchmark_roster.json`, `SET_B_HYDRATION_MANIFEST.json`, `experiments/_shared_snapshots/open_corpus_pool` (`775` docs / `10,818` FTS5 pages), `experiments/_hydrated_sources/` (`27` OA PDFs + `58` local parses), and `experiments/_shared_snapshots/d_full_20261130_readonly/lci_store.sqlite` (`5,881` processes / `8,451` versions).

## 1. Verification of 5 Ready Scenarios (`Set A` 4 + `Set B` `EP-23R`)

| Split | Episode | Stages | Public Schema | `lci_link` Chain | `primary_requirement` | `diagnostic_checkpoint` | `healthy_control_keys` | Local Corpus Docs |
| --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| Set A | `EP-02` | 3 | `lci-bench.public-goal.v3` | `construction_admission -> expansion_reuse_integration -> maintenance_audit_evolution` | 3 | 3 | 5 | 10 |
| Set A | `EP-10` | 1 | `lci-bench.public-goal.v3` | `construction_admission` | 4 | 0 | 0 | 5 |
| Set A | `EP-22` | 1 | `lci-bench.public-goal.v3` | `maintenance_audit_evolution` | 3 | 0 | 3 | 3 |
| Set A | `EP-27` | 1 | `lci-bench.public-goal.v3` | `construction_admission` | 6 | 0 | 0 | 6 |
| Set B | `EP-23R` | 1 | `lci-bench.public-goal.v3` | `maintenance_audit_evolution` | 5 | 0 | 5 | 0 |

- All `5` ready scenarios (`7` stages / `24` targets) use `lci-bench.public-goal.v3`.
- `EP-02` S2 cleanly separates `1` terminal `primary_requirement` (`EP02-S2-T4` C30 concrete) from `3` explanatory `diagnostic_checkpoint` items (`EP02-S2-T1..T3`).
- Maintenance stages carry verified `healthy_control_keys`: `EP-02` S3 (`5`), `EP-22` S1 (`3`), `EP-23R` S1 (`5`).
- Shared `open_corpus_pool` (`experiments/_shared_snapshots/open_corpus_pool`) already mounts **`775` `[Page N]` docs** (`738` ledger incl. `63` zero-exposure clean docs, **`27` `SETB-REF-*` OA PDFs**, `10` Set A pilot docs, `0` unmounted `_hydrated_sources/parsed/` files). Note: `DOC-0003` (`465p` EIA) extracted `0` bytes via `pypdf` (image-only PDF) and was skipped.

## 2. Actionable Readiness Grouping (Remaining 11 `Set B` Scenarios)

- **Group 1 — Ready Immediately (`100%` local `[Page N]` / DB evidence in place)**: `EP-24, EP-28` (`2` scenarios, `2` stages, `11` targets)
- **Group 2 — Ready with `_hydrated_sources` OA PDFs Mounted in `open_corpus_pool` (`0` DOI blockers)**: `EP-15, PKG-TEXTILE-02, EP-08, EP-29-30-GOV` (`4` scenarios, `8` stages, `25` targets; note all `27` OA PDFs are already mounted in `open_corpus_pool` at `e53dff1`)
- **Group 3 — Blocked on Licensed DOI PDFs or Target Scope / Source Replacement**: `EP-14, EP-16, EP-17, PKG-PV-FLUORO-SILICON, PKG-STEEL-METALLURGY` (`5` scenarios, `11` stages, `30` targets)

## 3. Detailed Readiness Matrix for the 11 Pending `Set B` Scenarios

| Episode | Group | `K_i` | Targets (Build+Unid) | `lci_link` Sequence | Mounted Local + OA Docs | Restricted DOI Recipes | DB Rollback Needs (`remove_entities` / `stage_only_additions`) |
| --- | :---: | ---: | :---: | --- | ---: | ---: | --- |
| `EP-14` | **Group 3** | 2 | 6 (5+1) | `construction_admission -> expansion_reuse_integration` | 9 (9+0) | 0 | `rm=0, repl=0, add=3` |
| `EP-15` | **Group 2** | 2 | 6 (6+0) | `construction_admission -> expansion_reuse_integration` | 16 (12+4) | 0 | `rm=0, repl=0, add=0` |
| `EP-16` | **Group 3** | 3 | 6 (5+1) | `construction_admission -> expansion_reuse_integration -> maintenance_audit_evolution` | 13 (13+0) | 2 | `rm=16, repl=0, add=0` |
| `EP-17` | **Group 3** | 2 | 6 (6+0) | `construction_admission -> expansion_reuse_integration` | 8 (3+5) | 2 | `rm=3, repl=0, add=2` |
| `PKG-PV-FLUORO-SILICON` | **Group 3** | 2 | 6 (5+1) | `construction_admission -> expansion_reuse_integration` | 4 (0+4) | 1 | `rm=0, repl=0, add=8` |
| `PKG-STEEL-METALLURGY` | **Group 3** | 2 | 6 (5+1) | `construction_admission -> expansion_reuse_integration` | 2 (0+2) | 1 | `rm=0, repl=0, add=0` |
| `PKG-TEXTILE-02` | **Group 2** | 2 | 6 (6+0) | `expansion_reuse_integration -> expansion_reuse_integration` | 3 (0+3) | 0 | `rm=0, repl=0, add=4` |
| `EP-24` | **Group 1** | 1 | 6 (6+0) | `maintenance_audit_evolution` | 0 (0+0) | 0 | `rm=0, repl=0, add=0` |
| `EP-28` | **Group 1** | 1 | 5 (3+2) | `construction_admission` | 9 (9+0) | 0 | `rm=0, repl=0, add=0` |
| `EP-08` | **Group 2** | 3 | 7 (7+0) | `construction_admission -> expansion_reuse_integration -> maintenance_audit_evolution` | 8 (1+7) | 0 | `rm=2, repl=0, add=4` |
| `EP-29-30-GOV` | **Group 2** | 1 | 6 (6+0) | `flow_boundary_governance` | 3 (0+3) | 0 | `rm=0, repl=0, add=0` |

## 4. Per-Scenario `v3` Blueprint, DB Rollback & Evidence Gaps

### `EP-14` (`Group 3`, `K=2`, `6` targets)
- **Readiness Verdict**: 0 OA PDFs hydrated; 9 local mounted docs (DOC-0769..0774, DOC-0373) are PV wafer annual reports / plastic-box distractors rather than IC packaging / lead-free solder; requires public semiconductor/solder PDFs or scope replacement.
- **Literature**: mounted local=`9` (unmounted=`[]`), OA PDFs mounted=`0`, HTML=`6`, unreachable=`3`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=3`.
  - `stage_01` (`C1` -> `construction_admission`): `primary_requirement`: Wafer/bare-die + admission-boundary abstention demand requests (e.g., 2 buildable + 1 unidentifiable) | `diagnostic_checkpoint`: 0 (standalone C1 admission stage)
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 terminal IC packaging / lead-free solder system deliverable reusing Stage-1 wafer assets | `diagnostic_checkpoint`: 2 upstream intermediate checkpoints (e.g., leadframe / mould compound / fluxed solder)

### `EP-15` (`Group 2`, `K=2`, `6` targets)
- **Readiness Verdict**: 12 local docs + 4 OA PDFs (SETB-REF-005/029/127/133) parsed in _hydrated_sources/parsed & mounted in open_corpus_pool; 0 DOI blockers.
- **Literature**: mounted local=`12` (unmounted=`[]`), OA PDFs mounted=`4`, HTML=`11`, unreachable=`1`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`C2` -> `construction_admission`): `primary_requirement`: Kiln-dried sawnwood & bleached kraft pulp / particleboard unit-process builds (3 primary targets with moisture/dry-matter balance) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 downstream wood-based panel / paper-box assembly reusing Stage-1 timber/pulp + D0 wood consumers | `diagnostic_checkpoint`: 2 upstream auxiliary checkpoints (retention aid / deinking agent / turpentine)

### `EP-16` (`Group 3`, `K=3`, `6` targets)
- **Readiness Verdict**: Has 13 local LFP/separator/Cu-foil/Co PDFs in open_corpus_pool, but 2 demand citations hit restricted DOIs (10.1016/j.hydromet.2026.106661, 10.1039/d5gc04123f); buildable after either licensing those 2 DOIs or scoping targets to local mounted LFP/Co EIAs.
- **Literature**: mounted local=`13` (unmounted=`[]`), OA PDFs mounted=`0`, HTML=`6`, unreachable=`1`.
- **DOI Blockers**: `SETB-REF-001` (`10.1016/j.hydromet.2026.106661`), `SETB-REF-003` (`10.1039/d5gc04123f`)
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=16`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`C1/C2` -> `construction_admission`): `primary_requirement`: Battery precursor salt + 1 admission-boundary unidentifiable request (2 buildable + 1 unidentifiable) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 coupled LFP electrode coating / pack disassembly deliverable reusing Stage-1 Li/Ni salts & copper foil/separator | `diagnostic_checkpoint`: 1-2 upstream NMP/electrolyte checkpoints
  - `stage_03` (`M2` -> `maintenance_audit_evolution`): `primary_requirement`: 1-2 endogenous M2 maintenance updates (NMP recovery / updated LFP hydrometallurgical batch) + downstream non-regression | `diagnostic_checkpoint`: 0 (paired with 5 healthy_control_keys)
- **Screened `healthy_control_keys` Candidates** (`0` issues, `0` warnings, mass balance `<= 3%`, `0` Set A/B overlap):
  - `process/4b72ae0a-2386-4af8-92a4-ea6f6253c370@01.01.000` (`err=0.206%`, `ex=38`): Single-Si photovoltaic cell production | crystalline silicon solar cell manufacturing | pr
  - `process/714d6291-0fc9-4f99-b541-15b14a7783d6@01.01.000` (`err=0.99%`, `ex=4`): Battery aluminum case production ; Battery aluminum case ; Cradle | Battery aluminum shell
  - `process/78b28ae3-5a27-4a5a-a3c3-10d116744073@01.01.000` (`err=0.028%`, `ex=22`): Electrolyte, lithium-ion battery | Raw material loading and unloading, solvent purificatio
  - `process/90425ca9-9739-40f3-9943-0ff0d5905b85@01.01.000` (`err=0.0%`, `ex=4`): Aluminum electrolytic capacitor production | Isolation paper slitting | Production mixing,
  - `process/c6ea3f5c-f6b4-4aa0-95e6-fc66ac575d3b@01.01.000` (`err=0.27%`, `ex=14`): aluminum electrolysis carbon anode production | green pressed coke | at plant

### `EP-17` (`Group 3`, `K=2`, `6` targets)
- **Readiness Verdict**: Local docs (DOC-0581/0908/1061) are off-sector distractors; 5 OA PDFs cover starch/yeast/FAO, while enzyme/citric targets require 2 restricted EFSA DOIs (10.2903/j.efsa.2018.5450, 10.2903/j.efsa.2024.9081) or scope adjustment.
- **Literature**: mounted local=`3` (unmounted=`[]`), OA PDFs mounted=`5`, HTML=`16`, unreachable=`12`.
- **DOI Blockers**: `SETB-REF-007` (`10.2903/j.efsa.2018.5450`), `SETB-REF-008` (`10.2903/j.efsa.2024.9081`)
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=3`, `replace_entities=0`, `stage_only_additions=2`.
  - `stage_01` (`C2` -> `construction_admission`): `primary_requirement`: Corn wet-milling & saccharification co-product unit processes (3 primary targets) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 downstream citric acid biofermentation deliverable reusing Stage-1 glucose/starch syrup | `diagnostic_checkpoint`: 2 upstream enzymatic/auxiliary checkpoints (biogenic vs fossil CO2 separation)

### `PKG-PV-FLUORO-SILICON` (`Group 3`, `K=2`, `6` targets)
- **Readiness Verdict**: 4 OA PDFs (SETB-REF-089/106/125/151) cover fluorspar/HF/silane, while Si3N4 target hits 1 restricted DOI (10.1080/21870764.2023.2220237); license DOI or adjust Stage-2 terminal target to PVF/silane/HF.
- **Literature**: mounted local=`0` (unmounted=`[]`), OA PDFs mounted=`4`, HTML=`11`, unreachable=`4`.
- **DOI Blockers**: `SETB-REF-004` (`10.1080/21870764.2023.2220237`)
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=8`.
  - `stage_01` (`C1/C2` -> `construction_admission`): `primary_requirement`: Fluorspar -> HF -> trichlorosilane precursor builds + 1 unidentifiable request (3 primary) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 downstream electronic specialty gas / PVF / Si3N4 deliverable reusing Stage-1 HF/silane | `diagnostic_checkpoint`: 2 upstream intermediate checkpoints (SiCl4 / MgF2)

### `PKG-STEEL-METALLURGY` (`Group 3`, `K=2`, `6` targets)
- **Readiness Verdict**: 2 OA PDFs (SETB-REF-090/130) cover FeCr/FeMn; low-carbon FeCr cites 1 unhydrated MDPI gold-OA DOI (10.3390/met16101157) whose PDF landing page was not auto-resolved.
- **Literature**: mounted local=`0` (unmounted=`[]`), OA PDFs mounted=`2`, HTML=`5`, unreachable=`7`.
- **DOI Blockers**: `SETB-REF-009` (`10.3390/met16101157`)
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`C2` -> `construction_admission`): `primary_requirement`: High-carbon FeCr / FeMn / graphite electrode builds + 1 unidentifiable request (3 primary) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 flux-cored wire / slag-gas coupled steel loop deliverable reusing Stage-1 ferroalloys/electrode | `diagnostic_checkpoint`: 2 upstream slag/off-gas recovery checkpoints

### `PKG-TEXTILE-02` (`Group 2`, `K=2`, `6` targets)
- **Readiness Verdict**: 3 OA PDFs (SETB-REF-010/106/118, incl. CottonInc Denim & PET Spinning) mounted in open_corpus_pool + D0 cotton spinning base; 0 DOI blockers.
- **Literature**: mounted local=`0` (unmounted=`[]`), OA PDFs mounted=`3`, HTML=`5`, unreachable=`3`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=4`.
  - `stage_01` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 dyed/finished woven or knitted fabric deliverable connecting onto existing D0 state=100 cotton spinning processes | `diagnostic_checkpoint`: 2 upstream dye/softener/auxiliary checkpoints
  - `stage_02` (`E2` -> `expansion_reuse_integration`): `primary_requirement`: 1 multi-fiber (PET/flax/linen) garment/technical textile route expansion reusing Stage-1 wet processing | `diagnostic_checkpoint`: 2 upstream filament/dissolving-pulp checkpoints

### `EP-24` (`Group 1`, `K=1`, `6` targets)
- **Readiness Verdict**: 100% local D_full_20261130 + Bucket-A verified defects; 0 external PDFs required.
- **Literature**: mounted local=`0` (unmounted=`[]`), OA PDFs mounted=`0`, HTML=`0`, unreachable=`0`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`M1` -> `maintenance_audit_evolution`): `primary_requirement`: 6 Bucket-A verified topological/compartment repairs (e.g., 2 SCC_verified_wrong_feedback + 1 LINK_explicit_hydrogen_cutoff D0009 + 2 BIO_PM_surface + 1 BIO_land_to_orientation, 0 Set A overlap) | `diagnostic_checkpoint`: 0 (paired with 5 healthy_control_keys)
- **Screened `healthy_control_keys` Candidates** (`0` issues, `0` warnings, mass balance `<= 3%`, `0` Set A/B overlap):
  - `process/016bb27a-9b72-4d09-b54e-781771081262@01.01.000` (`err=2.425%`, `ex=5`): Steelmaking | converter steelmaking | Production mix, in the factory
  - `process/0b24dd7e-bc16-4a64-b7fa-eb4fb037b243@01.01.000` (`err=0.263%`, `ex=11`): Welded and assembled frame and chassis | Uncoated agricultural trailer subassemblies, plat
  - `process/136320aa-7e01-492e-83f4-d71876719211@01.01.000` (`err=0.038%`, `ex=3`): Transportation of molten aluminum | From the electrolytic aluminum plant to the aluminum p
  - `process/1c26ca3a-0d31-44e9-a7af-e7cfd062213e@01.01.000` (`err=0.332%`, `ex=7`): Steel water production | Converter steelmaking process | Production mixing, at the plant
  - `process/31fc8562-879c-4462-985f-cc6550752f14@01.01.000` (`err=0.917%`, `ex=7`): clinker production | clinker, high-sulfur circulating fluidized bed reduction decompositio

### `EP-28` (`Group 1`, `K=1`, `5` targets)
- **Readiness Verdict**: 9 clean local [Page N] docs already mounted in open_corpus_pool (exclude 0-byte image PDF DOC-0003); 0 DOI blockers.
- **Literature**: mounted local=`9` (unmounted=`['DOC-0003']`), OA PDFs mounted=`0`, HTML=`0`, unreachable=`0`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`C2/M2` -> `construction_admission`): `primary_requirement`: 5 targets across 5 evidence-density tiers (3 buildable/derivable + 2 verified unidentifiable/granularity-bounded) | `diagnostic_checkpoint`: 0

### `EP-08` (`Group 2`, `K=3`, `7` targets)
- **Readiness Verdict**: 1 local standard (DOC-0169) + 7 OA PDFs (SETB-REF-002/027/091/122/123/126/150, incl. 344p Chlor-Alkali BREF) mounted in open_corpus_pool; 0 DOI blockers.
- **Literature**: mounted local=`1` (unmounted=`[]`), OA PDFs mounted=`7`, HTML=`22`, unreachable=`11`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=2`, `replace_entities=0`, `stage_only_additions=4`.
  - `stage_01` (`C1/C2` -> `construction_admission`): `primary_requirement`: Ion-exchange membrane chlor-alkali co-production (NaOH / Cl2 / HCl, 3 primary targets) | `diagnostic_checkpoint`: 0
  - `stage_02` (`E1` -> `expansion_reuse_integration`): `primary_requirement`: 1 downstream diluted acid/alkali derivative chain (PAC / H2O2 / Na2CO3) reusing Stage-1 chlor-alkali outputs | `diagnostic_checkpoint`: 2 upstream concentration/auxiliary checkpoints
  - `stage_03` (`M1` -> `maintenance_audit_evolution`): `primary_requirement`: 1 co-product allocation & concentration-suitability revision preserving Stage-1/2 dry-basis consistency | `diagnostic_checkpoint`: 0 (paired with 5 healthy_control_keys)
- **Screened `healthy_control_keys` Candidates** (`0` issues, `0` warnings, mass balance `<= 3%`, `0` Set A/B overlap):
  - `process/3bdc903d-05d1-4bec-9a31-cc5320851fc1@01.01.002` (`err=2.734%`, `ex=36`): zinc | Copper-dust acid leaching, purification and electrowinning, unallocated engineering
  - `process/462a7e1b-e04c-4ee3-9269-311870d9e34e@01.01.000` (`err=0.008%`, `ex=5`): cement production;cement, portland cement;new suspension preheater kiln
  - `process/6c2f6799-c49f-45c9-a555-b7835f8be88b@01.01.002` (`err=1.63%`, `ex=54`): Float glass and surface ground or polished glass, in sheets | Uncoated soda-lime glass, na
  - `process/dc6ebda0-f78c-410d-b214-069459042073@01.01.000` (`err=2.826%`, `ex=11`): portland cement production | Cement calcination | Production mix, in the factory | JT shaf
  - `process/e4689327-2881-462f-b456-48dfd7481a45@01.01.000` (`err=0.0%`, `ex=28`): Polymyxin B sulfate API production | Medium fermentation | at plant

### `EP-29-30-GOV` (`Group 2`, `K=1`, `6` targets)
- **Readiness Verdict**: 3 OA PDFs (SETB-REF-012/121/135) mounted in open_corpus_pool + 40 D0 waste/foreground flows; 0 DOI blockers.
- **Literature**: mounted local=`0` (unmounted=`[]`), OA PDFs mounted=`3`, HTML=`7`, unreachable=`3`.
- **DB Rollback (`d_full_20261130_readonly`)**: `remove_entities=0`, `replace_entities=0`, `stage_only_additions=0`.
  - `stage_01` (`E1/M1` -> `flow_boundary_governance`): `primary_requirement`: 6 governance targets (3 homogeneous industrial waste consolidation/repointing + 3 foreground case-specific unpacking vs generic background prohibition) | `diagnostic_checkpoint`: 0

---

## 5. Materialization Status Update (`9/12` Set B Ready + `3/12` Isolated Group 3 Gaps)

| Category | Episodes | Count | Status | Notes |
| --- | --- | ---: | --- | --- |
| Pre-existing Ready | `EP-23R` | 1 | `ready: true` | Pre-materialized Set B M1 maintenance baseline |
| Batch 1 Materialized | `EP-24`, `EP-28`, `EP-15`, `PKG-TEXTILE-02`, `EP-08`, `EP-29-30-GOV` | 6 | `ready: true` | Zero-blocker Batch 1 episodes verified via `doctor`, `pytest`, and CoW smoke checks |
| Batch 2 Materialized (Mounted-Corpus Scoped) | `EP-16`, `PKG-PV-FLUORO-SILICON` | 2 | `ready: true` | `EP-16` (`K=3`) scoped to `DOC-0463`/`0967`/`0211`/`0903`/`0921` + 2 `d_full` M2 defects + 5 healthy controls (`Co3O4` `EP16-T03` `identifiable: false`); `PKG-PV-FLUORO-SILICON` (`K=2`) scoped to `DOC-1047`/`1306`/`0135` + `SETB-REF-125`/`089`/`151` (`Si3N4` `PV-T03` `identifiable: false`) |
| **Total Ready Set B** | **`EP-23R`, `EP-24`, `EP-28`, `EP-15`, `PKG-TEXTILE-02`, `EP-08`, `EP-29-30-GOV`, `EP-16`, `PKG-PV-FLUORO-SILICON`** | **9 / 12** | **`doctor` OK** | Passes `validate_episode_spec` and CoW `prepare_stage_run()` with `0` new dangling references |
| Isolated Group 3 Blockers | `EP-14`, `EP-17`, `PKG-STEEL-METALLURGY` | 3 / 12 | `pending` | Blocked on missing unit-process PDFs / paywalls / publisher rate limits (details below) |

### Exact Remaining Group 3 Blockers (3 Episodes to Hit `12/12`)
Legal OA retrieval tests using `.agents/skills/academic-paper-download/scripts/runtime.py` (`experiments/.venv/bin/python`) against all unhydrated Group 3 DOIs yielded no legally downloadable PDFs without browser handoff or licensing:
1. **`EP-14` (`PKG-ELECTRONICS-SEMI`, `K=2`)**: Mounted docs lack semiconductor IC packaging & lead-free solder LCI (`DOC-0135` is 10 GW PV wafer slicing; `DOC-0769..0774` are PV annual reports; `DOC-0508` is epoxy resin adhesive repackaging; `DOC-0336` is industrial gas bottle filling). **To unblock**: mount public IC wafer fab / leadframe / SnAgCu solder LCI PDFs, or approve re-scoping `EP-14` to another documented electronics assembly chain.
2. **`EP-17` (`PKG-AGRI-FOOD-BIOFERM`, `K=2`)**: Mounted `SETB-REF-128` (`= SETB-REF-129`, AP-42 9.9.7 Corn Wet Milling) gives mass yield & PM emission factors (`25 kg corn -> 14 kg starch + 6.6 kg feed + 0.9 kg oil`), `DOC-0284`/`0288` cover historical sweet potato starch, and `DOC-0342` covers cassava-ethanol liquid-CO2 recovery only (`SETB-REF-092` is USGS minerals and `SETB-REF-124` is superphosphates). Enzyme/biofermentation targets hit **`SETB-REF-007` (`10.2903/j.efsa.2018.5450`)** and **`SETB-REF-008` (`10.2903/j.efsa.2024.9081`)** — both returned Wiley `HTTP 403` and Europe PMC / PMC HTML bot challenges during automated retrieval. **To unblock**: supply local PDFs for EFSA `2018.5450` & `2024.9081` (or public corn wet-milling utility + glucose/citric-acid biofermentation EIA/LCI papers).
3. **`PKG-STEEL-METALLURGY` (`K=2`)**: Mounted `SETB-REF-090` (USGS Chromium economics), `SETB-REF-130` (AP-42 12.4 Ferroalloy PM emission factors only, lacking ore/reductant/electricity inputs), `DOC-0785` (ductile iron LCIA-only EPD), and `DOC-0111` (HBIS iron-bearing cold briquetting) lack quantitative unit-process mass/energy tables for high/low-carbon `FeCr`, `FeMn`, flux-cored wire, or slag/off-gas recovery. Gold-OA target **`SETB-REF-009` (`10.3390/met16101157`)** returned `HTTP 429` rate limiting on MDPI / Semantic Scholar during automated retrieval. **To unblock**: supply the downloaded MDPI `10.3390/met16101157` PDF plus ferroalloy / steelmaking LCI PDFs (or approve a cold-briquetting/ironmaking alternative scope around `DOC-0111`).
