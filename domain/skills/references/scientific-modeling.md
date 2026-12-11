# LCI Scientific Modeling Principles & Data Admission (`TG-DATA-DEFAULTS`)

> Shared scientific reference across `source-evidence-dataset-development`, `process-automated-builder`, and related authoring/review skills. States pure scientific judgment, admission boundaries, and working-body reconciliation.

---

## 1. Hard Database Admission Boundary

The database accepts **only** unit-process or defined-system datasets that correspond to an actual physical/service operation within a declared boundary and have **verifiable physical material and energy inputs/outputs**:

- **Geographic representativeness (`CN` vs overseas / `GLO`)**:
  - Geography is determined strictly by the actual modeled unit process and primary source—**never** infer `CN` representativeness from publisher/journal office location.
  - When a `CN` dataset is required, never close the process silently using US/EU/Australian/global literature without declaring the discrepancy. Prioritize Chinese national/industry standards (GB/T, HJ, AQ), EIAs, and domestic process literature.
  - Open/legal academic literature or public technical reports for non-China (`GLO` or foreign national) unit processes **with transparent physical inventories** and no restricted ELCD/paid-commercial license constraints MAY be developed or maintained provided their true non-`CN` geography and representativeness are explicitly declared (never mislabel overseas data as `CN`).
- **Hard exclusions (never admit into DB, never bypass via derivative mutation)**:
  - Sources reporting **only single-indicator LCIA/PCF totals** (e.g., only kg CO₂e/t per stage or cradle-to-gate without underlying physical mass/energy exchanges) are benchmark/PCR comparators only—never fabricate pseudo-processes from them (bibliographic `Source` records may still be indexed separately).
  - Restricted European aggregate background (e.g., ELCD restricted pools) or paid/copyright-restricted commercial databases remain local comparison material only.
  - These prohibitions apply equally to **raw inventories, aggregated indicators, copying, field rewriting, splitting, renaming, UUID swapping, recalculation, or generating derived `LifecycleModel` / resulting `Process` datasets** (including new supporting `Source`/`Flow` objects dedicated solely to excluded restricted backgrounds).

---

## 2. Five-Level Evidence & Estimation Decision Rules (P1–P3)

Real industrial EIAs, feasibility studies, and peer-reviewed papers often have secondary gaps or minor auxiliary discrepancies. Distinguish clearly between **transparent `state=0` working drafts** and **strict abstention**:

| Observed Evidence Situation | Scientific Action |
|---|---|
| **1. Direct quantitative evidence** | Record exact verified numbers, units, reference basis, period, geography, and `[Page N]` source anchors faithfully. |
| **2. Physically/stoichiometrically derivable** | Compute via documented conversion, stoichiometry, dry/wet basis, or energy balance; state exact formula and source inputs in process-level notes. |
| **3. Missing secondary data, robustly estimable** | For secondary utilities/auxiliary fuels (e.g., internal loader diesel, lighting, `<1%` minor additives) missing from a primary material-balance EIA table, apply either a **fixed, reproducible engineering proxy/estimate** (P2) or an explicit **cutoff disclosure** in `dataCutOffAndCompletenessPrinciples` and `useAdviceForDataSet` (P3), never calling estimates measured data or setting unknown material terms silently to zero. |
| **4. Design scenario / minor sub-table conflict** | Model documented EIA/design inventories faithfully as `state=0`, label clearly as design-basis in the four-part name, `technologyDescriptionAndIncludedProcesses`, and `useAdviceForDataSet`; anchor on the primary mass/energy balance table and declared reference product, disclosing auxiliary table discrepancies. |
| **5. Unidentifiable core inventory or restricted source** | When no verifiable physical material/energy inventory exists (e.g., PCF-only scalar) or data depend solely on restricted commercial DBs, keep unknown or record explicit abstention (`abstained` in `submission_manifest.json`)—never invent exchanges. |

---

## 3. Working-Body Reconciliation, Identity Allocation & Metadata Discipline

- **Reconcile three candidate bodies before editing**: Before revising or resuming an existing object, compare (1) the current database body, (2) the last verified complete readback, and (3) any accepted unstaged candidate using canonical payload hashes—do not let an older draft silently overwrite valid updates.
- **Single-UUID allocation for net-new objects**: For a net-new dataset, generate one UUID once (`uuid.uuid4()`) and keep that exact UUID + initial version (`01.01.000`) consistent across `common:UUID`, `common:permanentDataSetURI`, write `id`, and every downstream `@refObjectId` reference across revision/session boundaries—never mint a replacement UUID simply because a session resumed or a save failed.
- **P1 Compatibility & Proxy Naming**: Choose compatible `state=100` background proxies by physical identity, specification, unit, and compartment; never disguise foreign/small-unit proxies as measured domestic plant data—disclose exact source spec vs selected proxy differences in exchange `generalComment` (`<= 500` chars per language) and `useAdviceForDataSet`.
- **`annualSupplyOrProductionVolume` Contract**:
  - Prioritize verified annualized plant/sector production matching declared technology, geography, and reference period (converted consistently to the Process reference Flow unit).
  - If an annual figure is unavailable from evidence, keep the unknown representation **`[]`** unless an explicit, fixed, documented engineering basis applies—**never** copy reference `meanAmount`, fabricate `9999`, or vary assumptions across runs. Keep technical capacity distinct from verified annual market output.
- **Default commissioner**: When neither the task nor source specifies a dataset commissioner (`common:referenceToCommissioner`), use the canonical working group Contact (**天工LCA数据团队**) verified in `db/` with exact UUID, version, and state.
- **Process granularity**: Split processes by distinct physical unit operations, reuse value, and declared use—not by field count or missing fields. Maintain strict bilingual (`en`/`zh`) parity and separation.
