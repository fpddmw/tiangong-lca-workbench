# Waste Classification & End-of-Life Disposal Methodology (On-Demand Topic)

> On-demand topic reference for [lci-scientific-modeling](../SKILL.md), [lci-supply-gap-governance](../../lci-supply-gap-governance/SKILL.md), [lci-scientific-maintenance](../../lci-scientific-maintenance/SKILL.md), `process-automated-builder`, `flow-governance-review`, and `lifecycleinventory-review` when authoring or reviewing solid-waste or wastewater treatment processes and waste exchanges. **Do not load into unrelated energy/manufacturing tasks.**

---

## 1. Core Principle: Realistic Mixed Facilities vs Bounded LCI Families

Real-world landfills and incinerators co-treat mixed wastes, yet facility burden combines:
1. **Facility-shared overhead** (transfer, compaction diesel, HDPE liner, base leachate power): scales roughly per `1 kg` total waste treated;
2. **Waste-specific direct emissions** (often **80–99%** of GWP & toxicity): governed by elemental carbon, degradable organic carbon (`DOC`), fossil carbon fraction, `Cl`/`S`, and heavy-metal leaching.

Two non-negotiable guardrails:
- **No generic black-hole placeholders**: Never use uncharacterized catch-all generic waste flows as a universal disposal sink, and never misroute WEEE / discarded electrical equipment into non-hazardous treatment.
- **No industry-by-industry duplication**: Merge physically/chemically equivalent wastes (e.g., slag, fly ash, waste concrete, waste ceramics all belong to inorganic inert solid waste) into canonical family flows.

---

## 2. Three-Step Waste Triage Decision Tree

### Step 1: Statutory Hazardous-Waste Isolation (Zero Compromise)
Any waste on China's *National Hazardous Waste List* (`HW` codes) or exhibiting leaching toxicity, corrosivity, ignitability, or reactivity—heavy-metal sludges/filter cakes, spent organic solvents/distillation bottoms, waste mineral oils/oil sludge, spent catalysts, spent activated carbon, cyanide/fluoride toxic residues, waste acid/alkali sludges, WEEE—is **strictly forbidden** from non-hazardous industrial landfills, MSW, or mixed industrial waste. Route separately to hazardous-waste incineration, secure hazardous landfill, or qualified specialized recovery (distinguishing high-calorific organic HW vs inorganic heavy-metal HW).

### Step 2: Five Non-Hazardous Standard Disposal Families

| Family | Key Physical-Chemical Traits | Typical Wastes | Modeling Rule |
|---|---|---|---|
| **1. Inorganic Inert Industrial Waste** | `DOC ≈ 0`, non-combustible, low heavy-metal leaching | Smelting/boiler slag, fly ash, bottom ash, FGD gypsum residue, waste concrete/brick/ceramics/glass, inert filter cake | **Strictly consolidate** to canonical inert disposal/utilization flows—never route to MSW (creates false CH₄) or clone per-sector landfill processes. |
| **2. Biodegradable Organic Solid Waste** | High `DOC`, biogenic carbon (anaerobic CH₄ / biogenic CO₂) | Waste wood, paper/cardboard, agro-forestry residues, food/fermentation sludge, non-hazardous biological sludge | Group coarsely (`2–3` tiers by moisture & `DOC`, e.g., dry wood/paper vs wet organic sludge) into sanitary landfill, composting, or incineration. |
| **3. Non-Degradable Fossil-Carbon Solid Waste** | `DOC ≈ 0`, high calorific fossil carbon | Waste plastics (PE/PP/PET; separate chlorinated PVC for HCl), waste rubber, synthetic fiber scraps | Isolate from Families 1 & 2 (`≈ 0` landfill CH₄, `~3.14 kg CO₂/kg` PE/PP incineration fossil CO₂); prefer recycling/cement-kiln co-processing/incineration. |
| **4. Recyclable Metals & Dedicated Packaging** | Sortable scrap metal | Scrap steel, aluminum, copper, clean metal drums/packaging | Route to magnetic/eddy-current sorting & secondary smelting recovery, not routine landfill. |
| **5. Bounded Standard Mixed Wastes** | Genuine mixed-collection fractions impossible to weigh item-by-item | **5A China MSW** (canteen/office/municipal garbage, statistical composition) and **5B General Mixed Industrial Waste** | Only **5B** (`General mixed industrial solid waste, non-hazardous, residual mixed fraction`) is permitted as a **Tier-2 fallback** when ALL 4 conditions hold: (1) hazardous/WEEE excluded; (2) no bulk single-material stream (`1–4`) dumped into it; (3) fixed documented composition (`inert/biogenic/plastic/moisture/DOC`) passing dry + pore-water + `DOC` checks; (4) disclosed in consumer `useAdviceForDataSet` with composition sensitivity if contributing `> 5%` GWP/toxicity. |

- **Splitting legacy catch-all `固体废物` placeholders**: Never treat an uncharacterized legacy catch-all solid-waste flow as equivalent to **5B**; re-classify exchanges into Families `1–4`, hazardous waste, or `5A MSW`, using `5B` solely for verified non-hazardous residual shop/plant mixed fractions meeting all 4 conditions above.

---

## 3. Six-Sector Judgment Matrix & End-of-Life `QRef` Checks

| Sector Group | Dominant Disposal Family | High-Frequency Hazardous Redlines (Never Non-Hazardous/5B) | Boundary for `MSW (5A)` / `General Mixed Industrial Waste (5B)` |
|---|---|---|---|
| **1. Mining, Metallurgy & Building Materials** | **Family 1** (inert slag/ash/gangue) + **Family 4** (scrap metal) | Smelter flue dust; As/Cd/Pb/Cr-bearing slag/sludge; pickling sludge; oily rolling-mill scale | Major slag/tailings never enter MSW or 5B; office/canteen waste -> MSW; verified non-hazardous shop sweepings -> 5B. |
| **2. Chemicals, Petrochemicals, Pharma & Pesticides** | **Family 1** (salts/FGD gypsum) / **Family 3** (polymers) + **heavy HW dominance** | Spent solvents, still bottoms, spent catalysts/carbon, heavy-metal/toxic organic sludges, contaminated drums | **Forbidden from 5B by default**; consider 5B only for non-hazardous general plant debris proven HW-free item-by-item. |
| **3. Electronics, PV, Li-ion Batteries & Surface Treatment** | **HW + Family 4** (metal recovery) + minor Family 1/3 | WEEE / discarded electrical-electronic waste, electroplating sludge, toxic fluoride-calcium sludge, organic cleaners, electrode/slurry scrap | **Strictly forbid** unsegregated electronic or surface-treatment residues in 5B; use 5B only for clean non-hazardous outer packaging/general debris separate from MSW. |
| **4. Machinery, Automotive & Discrete Equipment** | **Family 4** (metal swarf/scrap) + minor Family 1 (foundry sand) / 3 (plastics) | Waste cutting oils/emulsions, oil sludge, non-exempt oily rags/gloves, paint-booth sludge | Scrap metal/sand -> Family 4/1; unsegregated non-hazardous workshop floor sweepings are a typical valid use of **5B**. |
| **5. Light Industry, Textile, Plastics & Packaging** | **Family 3** (plastics/rubber/fibers) + **Family 2** (wood/paper) | High-toxicity dyeing sludge, heavy-metal pigment/ink wastes, solvent-soaked wipes | Bulk film/cardboard -> Family 3/2 recovery or incineration; residual non-hazardous mixed packaging trimmings may use **5B** (disclose fossil-CO₂ sensitivity on plastic/fiber ratio). |
| **6. Agriculture, Food, Paper & Municipal Water** | **Family 2** (high-`DOC` biomass / biological sludge) + minor Family 1 (boiler ash) | Lab waste liquids and specific toxic industrial phys-chem sludges | Never classify high-`DOC` organic sludge as Family 1 inert waste (underestimates CH₄); canteen/office -> MSW; non-hazardous plant misc -> 5B. |

- **Wastewater & Disposal `QRef` Mandate**: Set waste-treatment `Process` quantitative reference to `exchangeDirection = "Input"` (`1 kg` waste entered); verify landfill dry retention + pore-water retention + `DOC` upper bound independently, and keep domestic sewage separate from unit industrial wastewater unless a site-level boundary requires both.
