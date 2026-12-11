# Industrial Process Physics, Conservation & TIDAS Schema Hygiene

> On-demand scientific reference for [lci-scientific-modeling](../SKILL.md), [lci-scientific-maintenance](../../lci-scientific-maintenance/SKILL.md), `process-automated-builder`, and `lifecycleinventory-review`. Covers solution stoichiometry, conservation balances, strict dependency build order, and mandatory TIDAS bilingual/field hygiene.

---

## 1. Regional & Physical Basis Consistency

- **Do not falsely close national datasets with foreign data**: When a `CN` unit process lacks domestic parameters, use documented domestic standards/literature and disclose partial uncertainties transparently rather than silently substituting overseas plant inventories as `CN`.
- **Same unit `kg` ≠ same basis**: Two exchanges both reported in `kg` may refer to pure active constituent (`100% H₃PO₄` or `P₂O₅`) vs commercial commodity solution (`85 wt% H₃PO₄`) vs dry vs wet basis. Verify the exact FlowProperty chain before entering quantities.
- **Re-baseline legacy `m³ -> kg` solution processes**: Never copy `m³`-basis quantities onto a `1 kg` commodity reference product without verified density (`20 °C` or stated temperature) and concentration conversion.

---

## 2. Solution Concentration & Triple Mass-Balance Verification

Applicable to acids/alkalis/salts (e.g., `98 wt% H₂SO₄`, `85 wt% H₃PO₄`, liquid NaOH, ammonia water, NaClO), hydrates, slurries, and wet/dry feedstocks:

1. **Unify commercial concentration (`wt%`) & purity conversions**:
   - Convert pure/oxide basis (e.g., `P₂O₅` to `100% H₃PO₄` factor `98.00 / 70.99`, then to `85 wt%` commercial product `/ 0.85`) explicitly before matching upstream reagent ratios (check whether literature reports pure reactant vs commercial solution mass).
2. **Verify all three conservation dimensions** (document derivations in `common:generalComment` / `dataTreatmentAndExtrapolationsPrinciples`):

| Balance Dimension | Conservation Check | Key Pitfalls to Avoid |
|---|---|---|
| **Dry / Anhydrous Active Component** | Active inputs + reaction net change = target product active mass + by-products + wastes/losses | Check molar stoichiometry (`P`, `S`, `C`, `Cl`, `N`); account for filter-cake/gypsum entrainment and mist losses. |
| **Water (`H₂O`) Equivalent Balance** | Dilution/wash water + moisture in wet feeds + reaction water = product water + wastewater + evaporated steam (`water vapour`) + hydrate crystal water (e.g., `CaSO₄·2H₂O`) | Separate bound crystal water from solvent water; do not count closed-loop cooling water flow rate as consumptive input—count net make-up, blowdown, and evaporation only. |
| **Total Wet-Basis Mass Balance** | `Σ Total Inputs (kg)` = `Σ Products/Co-products + Wastewater + Solid Wastes + Gaseous Emissions (kg)` | State density, moisture, and `wt%` basis for every stream; document cutoff exclusions (e.g., purge N₂, dry air O₂) if residual exists. |

---

## 3. Carbon, Energy, Internal Loops, Co-Products & Waste `QRef`

- **Fossil Fuels & Carbon Reductants → Direct `CO₂`**: Whenever coal, coke, natural gas, diesel, fuel oil, or carbon anodes enter a process as non-reference inputs, verify corresponding direct `CO₂ (fossil)` emissions via carbon balance—or explicitly document non-combustion carbon retention in product/char/slag inside process methodology notes.
- **Internal Recycles Stay Internal**: Baghouse dust returned to the kiln, closed-loop wash/spray water, or internal condensate reused within the same unit process boundary must **NOT** be double-counted as external Product/Waste outputs and re-inputs; report only **net make-up** and residual emissions/discharges.
- **Industrial Boundary vs Domestic Facilities**: Separate worker canteen/dormitory water and domestic sewage from unit industrial production unless explicitly required by a site-level boundary.
- **Multi-Product & Co-Product Allocation**: Never zero out recoverable by-products (e.g., phosphogypsum, fluorosilicic acid, chlor-alkali H₂, exported steam) or dump them as zero-credit wastes. Apply documented system boundary expansion or physical/energy/economic allocation per `typeOfDataSet = "Unit process, single operation"`, and disclose sensitivity when allocation choices materially shift dominant impacts.
- **Waste Disposal `QRef` & Sequestration**: For `Waste flow` treatment processes, set QRef `exchangeDirection = "Input"` (`1 kg` waste entered). For landfills, **never** compute landfill sequestration solely as `total_in - total_out`; verify BOTH dry-basis inert/undegraded mass retention AND pore-water balance (`infiltrated moisture - leachate - reaction water`), ensuring degraded/retained `DOC` respects dry organic carbon bounds.

---

## 4. Strict Dependency Build Order & Mandatory TIDAS/Bilingual Hygiene

1. **Strict dependency authoring order**: Stage and validate dependencies strictly in order: **`Source` -> `Flow` -> `Process` -> `LifecycleModel`**, verifying exact referenced `uuid@version` before linking downstream.
2. **Initial version rule (`01.01.000`)**: All net-new datasets (`Flow`, `Process`, `Source`, `LifecycleModel`, `Contact`) MUST start at **`01.01.000`**—**never** use `00.00.000`, `00.00.001`, `00.*`, or arbitrary `01.00.000`. Revisions of existing versions must declare `common:referenceToPrecedingDataSetVersion` with strictly incremented version (e.g., `01.01.001`).
3. **Bilingual purity & locked `ST100` exception**:
   - All newly authored `@xml:lang="en"` fields (`baseName`, `shortDescription`, `generalComment`, `method`, `name`) MUST contain **zero CJK characters or fullwidth punctuation (`、` `，` `。` `（` `）`)**.
   - *Explicit exception*: when referencing a locked pre-existing `state=100` Flow whose published English name already contains fullwidth punctuation (e.g., legacy `5b3acbab@01.01.000`, `e64eb06c@01.01.001`), copy its exact `composeFlowName` output verbatim into that exchange's `referenceToFlowDataSet.common:shortDescription` so reference checks pass, while keeping all authored prose clean.
   - **Four-part name bilingual symmetry**: across `baseName`, `treatmentStandardsRoutes`, `mixAndLocationTypes`, and `functionalUnitFlowProperties` / `flowProperties`, whenever any populated segment provides `zh` (or `en`), ALL populated segments + `baseName` MUST provide that language. Never leave untranslated English templates (`Production mix`, `Consumption mix`, `at plant`, `to consumers`) inside `@xml:lang="zh"`, and never copy identical strings into `treatmentStandardsRoutes` and `mixAndLocationTypes` in the same language.
4. **Length & required metadata**:
   - `exchanges.exchange[*].generalComment`: strictly **`<= 500` characters per language** (place long derivations in process-level `common:generalComment`, `dataTreatmentAndExtrapolationsPrinciples`, or `useAdviceForDataSet`).
   - Require `administrativeInformation.publicationAndOwnership["common:permanentDataSetURI"]`.
   - For finalized `state=0` `Process` drafts ready for review, set `common:workflowAndPublicationStatus = "Final draft for external review"` (`Flow` and `LifecycleModel` do not carry this field).
5. **Flow & Process structural hygiene**:
   - `Flow`: omit `geography` completely when undeclared (never `{}`); fill `name.flowProperties` **only** for genuine quantitative specifications (`85 wt% H3PO4`, `9.6 MJ/kg net calorific value`)—omit otherwise (never redundant `Mass basis (kg)` or `[]`); forbid semicolons (`;`/`；`) in `baseName`; fill `common:synonyms` bilingually if used; forbid leftover `common:name`/`common:shortName`, `1900-*` sentinel timestamps, and internal tags (`Draft MINT-`, `WB-*`, `MAP-*`, `tg_io_*`, `tidasimport:conversionGap`).
   - `Process`: `technologyDescriptionAndIncludedProcesses` covers ONLY the current unit process—never prepend multi-step cradle-to-gate `LifecycleModel` narratives or contradict `intendedApplications`; keep `functionalUnitOrOther` clean and bilingual (never `"of of"` or `"1 单位 <产品>"`); forbid pipeline artifacts (`[tg_io_kind_tag=...]`, `[tg_io_uom_tag=...]`, `No quantitative values in primary cluster`, `Balance review outcome (P1)`).
