---
name: lci-scientific-modeling
description: Guide end-to-end scientific LCI construction from primary industrial evidence. Use at stage start or before authoring any Flow, Process, Source, or LifecycleModel to enforce hard database admission boundaries, five-level P1–P3 evidence/estimation vs strict abstention triage, dependency build order, working-body reconciliation, single-UUID allocation, and CLI verification.
---

# LCI Scientific Modeling Workflow & Data Admission (`TG-DATA-DEFAULTS`)

> Front-door scientific workflow for LCI construction (`source-evidence-dataset-development`, `process-automated-builder`, and related authoring/review tasks). Combines hard admission boundaries, evidence/estimation triage, build sequencing, and CLI verification.

---

## Step 1: Verify Evidence & Database Admission Boundaries

Inspect primary evidence pages before authoring anything:
```sh
.venv/bin/tiangong-lci-tools corpus search --query "<keywords>" --limit 20
.venv/bin/tiangong-lci-tools corpus toc --doc-id <DOC_ID>
.venv/bin/tiangong-lci-tools corpus read-page --doc-id <DOC_ID> --page <N>
.venv/bin/tiangong-lci-tools evidence-pages corpus/<FILE>.pdf --first 1 --last 10
```

The database accepts **only** unit-process or defined-system datasets that correspond to an actual physical/service operation within a declared boundary and have **verifiable physical material and energy inputs/outputs**:

- **Geographic representativeness (`CN` vs overseas / `GLO`)**:
  - Geography is determined strictly by the actual modeled unit process and primary source—**never** infer `CN` representativeness from publisher/journal office location.
  - When a `CN` dataset is required, never close the process silently using US/EU/Australian/global literature without declaring the discrepancy. Prioritize Chinese national/industry standards (`GB/T`, `HJ`, `AQ`), EIAs, and domestic process literature.
  - Open/legal academic literature or public technical reports for non-China (`GLO` or foreign national) unit processes **with transparent physical inventories** and no restricted ELCD/paid-commercial license constraints MAY be developed or maintained provided their true non-`CN` geography and representativeness are explicitly declared (never mislabel overseas data as `CN`).
- **Hard exclusions (never admit into DB, never bypass via derivative mutation)**:
  - Sources reporting **only single-indicator LCIA/PCF totals** (e.g., only kg CO₂e/t per stage or cradle-to-gate without underlying physical mass/energy exchanges) are benchmark/PCR comparators only—never fabricate pseudo-processes from them (bibliographic `Source` records may still be indexed separately).
  - Restricted European aggregate background (e.g., ELCD restricted pools) or paid/copyright-restricted commercial databases remain local comparison material only.
  - These prohibitions apply equally to **raw inventories, aggregated indicators, copying, field rewriting, splitting, renaming, UUID swapping, recalculation, or generating derived `LifecycleModel` / resulting `Process` datasets** (including new supporting `Source`/`Flow` objects dedicated solely to excluded restricted backgrounds).

---

## Step 2: Classify Evidence Situation (P1–P3 `state=0` Draft vs Strict Abstention)

Real industrial EIAs, feasibility studies, and peer-reviewed papers often have secondary gaps or minor auxiliary discrepancies. Distinguish clearly between **transparent `state=0` working drafts** and **strict abstention**:

| Observed Evidence Situation | Scientific Action |
|---|---|
| **1. Direct quantitative evidence** | Record exact verified numbers, units, reference basis, period, geography, and `[Page N]` source anchors faithfully. |
| **2. Physically/stoichiometrically derivable** | Compute via documented conversion, stoichiometry, dry/wet basis, or energy balance; state exact formula and source inputs in process-level notes. |
| **3. Missing secondary data, robustly estimable** | For secondary utilities/auxiliary fuels (e.g., internal loader diesel, lighting, `<1%` minor additives) missing from a primary material-balance EIA table, apply either a **fixed, reproducible engineering proxy/estimate** (P2) or an explicit **cutoff disclosure** in `dataCutOffAndCompletenessPrinciples` and `useAdviceForDataSet` (P3), never calling estimates measured data or setting unknown material terms silently to zero. |
| **4. Design scenario / minor sub-table conflict** | Model documented EIA/design inventories faithfully as `state=0`, label clearly as design-basis in the four-part name, `technologyDescriptionAndIncludedProcesses`, and `useAdviceForDataSet`; anchor on the primary mass/energy balance table and declared reference product, disclosing auxiliary table discrepancies. |
| **5. Unidentifiable core inventory or restricted source** | When no verifiable physical material/energy inventory exists (e.g., PCF-only scalar) or data depend solely on restricted commercial DBs, keep unknown or record explicit abstention (`abstained` in `submission_manifest.json`)—never invent exchanges. |

---

## Step 3: Execute Strict Dependency Order & Working-Body Controls

1. **Strict dependency authoring order**: Stage and validate dependencies strictly in order: **`Source` -> `Flow` -> `Process` -> `LifecycleModel`**, verifying exact referenced `uuid@version` in `db/` or `staging/` before linking downstream (coordinate with [source-evidence-dataset-development](../source-evidence-dataset-development/SKILL.md) and [process-automated-builder](../process-automated-builder/SKILL.md)).
2. **Reconcile three candidate bodies before editing**: Before revising or resuming an existing object, compare (1) the current database body, (2) the last verified complete readback, and (3) any accepted unstaged candidate using canonical payload hashes—do not let an older draft silently overwrite valid updates.
3. **Single-UUID allocation for net-new objects**: For a net-new dataset, generate one UUID once and keep that exact UUID + initial version (`01.01.000`) consistent across `common:UUID`, `common:permanentDataSetURI`, write `id`, and every downstream `@refObjectId` reference across revision/session boundaries—never mint a replacement UUID simply because a session resumed or a save failed.
4. **P1 compatibility & proxy naming**: Search `db/` via `.venv/bin/tiangong-lci-tools db search` and choose compatible `state=100` background proxies by physical identity, specification, unit, and compartment; never disguise foreign/small-unit proxies as measured domestic plant data—disclose exact source spec vs selected proxy differences in exchange `generalComment` (`<= 500` chars per language) and `useAdviceForDataSet`.
5. **`annualSupplyOrProductionVolume` contract**:
   - Prioritize verified annualized plant/sector production matching declared technology, geography, and reference period (converted consistently to the Process reference Flow unit).
   - If an annual figure is unavailable from evidence, keep the unknown representation **`[]`** unless an explicit, fixed, documented engineering basis applies—**never** copy reference `meanAmount`, fabricate `9999`, or vary assumptions across runs. Keep technical capacity distinct from verified annual market output.
6. **Default commissioner**: When neither the task nor source specifies a dataset commissioner (`common:referenceToCommissioner`), use the canonical working group Contact (**天工LCA数据团队**) verified in `db/` with exact UUID, version, and state.
7. **Process granularity**: Split processes by distinct physical unit operations, reuse value, and declared use—not by field count or missing fields. Maintain strict bilingual (`en`/`zh`) parity and separation.

---

## Step 4: Verify Conservation, Hygiene & Closure Before Commit

Before finishing or committing `staging/`:
- Check chemical/industrial mass balances, schema/bilingual hygiene, and waste/electricity topic rules in the on-demand references below as needed.
- Run deterministic verification with `.venv/bin/tiangong-lci-tools` and `.venv/bin/tiangong-lca`:
```sh
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business,references --json
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools evidence-table <SOURCE_JSON> /pointer/1 /pointer/2
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
```

---

## On-Demand Topic & Sibling Workflow References

- [Industrial Process Physics, Conservation & TIDAS Schema Hygiene](references/industrial-calculations.md): solution concentration/purity conversions, dry/water/wet triple balance, internal loops kept internal, fossil/reductant direct `CO₂`, co-product allocation, and strict TIDAS/bilingual rules.
- [Waste Classification & End-of-Life Disposal Methodology](references/waste-treatment.md): consult whenever modeling solid-waste or wastewater treatment processes and waste exchanges.
- [China Electricity & Grid System Modeling Reference](references/topic-electricity.md): consult whenever modeling provincial/national power generation, grid consumption mixes, or renewable/storage chains.
- Sibling workflow skills: [Missing-Supplier Diagnosis & Flow Governance](../lci-supply-gap-governance/SKILL.md) and [Scientific Review & Non-Regression Maintenance](../lci-scientific-maintenance/SKILL.md).
