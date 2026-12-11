# China Electricity & Grid System Modeling Reference (On-Demand Topic)

> On-demand domain topic reference for provincial and national power generation/grid tasks. Consult [lci-scientific-modeling](../SKILL.md), [lci-supply-gap-governance](../../lci-supply-gap-governance/SKILL.md), and [lci-scientific-maintenance](../../lci-scientific-maintenance/SKILL.md) alongside these sector conventions.

## Sector Architecture & Representativeness Rules

- **Provincial resolution only where physical inventories differ**:
  - Model coal power (`U05–U07`) with Chinese ultra-low emission structures and provincial coal consumption rates, adding CFB (`U08`) and plant construction (`U04`).
  - Model gas power (`U12`) and plant construction (`U11`) by province where emission/technology mixes differ, aggregating to the national market mix.
- **Share single `CN` upstream processes where provincial LCI does not differ**:
  - Oil power (`U10`), the three hydro operational archetypes (`U33–U35`), nuclear (`U42`), and their plant construction datasets remain single shared `CN` unit processes—**do NOT clone 31 identical provincial copies** (which creates supplier `lineage_overlap`). Express provincial hydro mix differences via weights in provincial hydro-mix processes (`U36`); split individual provinces only when verified plant-specific provincial LCI evidence is supplied.
- **Wind, PV & storage chains**:
  - Aggregate onshore wind capacity classes upstream to a shared `CN` wind-farm mix and link each province's generation process via its provincial capacity factor; maintain national onshore turbine class routes separately, and include fixed offshore wind + electrical balance-of-plant (`U26`) for coastal regions plus tower CSP where relevant.
  - Prioritize 2022–2023 domestic unit-process data for industrial silicon / polysilicon chains (`U44`/`U45`).
- **Temporal & geographic priority**: Domestic `CN` representativeness takes priority over year, then reference year (`2023` > forward link from `2022`), avoiding backward leakage from post-cutoff publications.
- **Consumption mixes & T&D infrastructure**: Maintain matrix-consistent provincial consumption mixes linked to transformers (`U62`) and conventional AC transmission line (`U63`) infrastructure.
- **Protected reference families**: Never modify EF 3.1 protected elementary/characterization flows while updating provincial power links.
