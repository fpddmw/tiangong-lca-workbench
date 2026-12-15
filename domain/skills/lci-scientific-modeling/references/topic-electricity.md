# China Electricity & Grid System Modeling Reference (On-Demand Topic)

> On-demand domain topic reference for provincial and national power generation/grid tasks. Consult [lci-scientific-modeling](../SKILL.md), [lci-supply-gap-governance](../../lci-supply-gap-governance/SKILL.md), and [lci-scientific-maintenance](../../lci-scientific-maintenance/SKILL.md) alongside these sector conventions.

## Sector Architecture & Representativeness Rules

- **Provincial resolution only where physical inventories differ**:
  - Model pulverized-coal power units (subcritical, supercritical, ultra-supercritical) with Chinese ultra-low emission structures and provincial coal consumption rates, alongside circulating fluidized-bed (CFB) coal generation and coal power plant construction.
  - Model natural-gas power generation and gas plant construction by province where emission or technology mixes differ, aggregating into the national market mix.
- **Share single `CN` upstream processes where provincial LCI does not differ**:
  - Oil-fired power generation, the three hydropower operational archetypes (run-of-river, reservoir, pumped storage), nuclear power generation, and their plant construction datasets remain single shared `CN` unit processes—**do NOT clone 31 identical provincial copies** (which creates duplicate parallel supplier lineages). Express provincial hydro mix differences via weights in provincial hydro-mix processes; split individual provinces only when verified plant-specific provincial LCI evidence is supplied.
- **Wind, PV & storage chains**:
  - Aggregate onshore wind capacity classes upstream to a shared `CN` wind-farm mix and link each province's generation process via its provincial capacity factor; maintain national onshore turbine class routes separately, and include fixed offshore wind plus electrical balance-of-plant for coastal regions and tower CSP where relevant.
  - Prioritize 2022–2023 domestic unit-process data for industrial silicon and polysilicon upstream chains.
- **Temporal & geographic priority**: Domestic `CN` representativeness takes priority over year, then reference year (`2023` > forward link from `2022`), avoiding backward leakage from post-cutoff publications.
- **Consumption mixes & T&D infrastructure**: Maintain matrix-consistent provincial consumption mixes linked to power transformer and conventional AC transmission line infrastructure.
- **Protected reference families**: Never modify EF 3.1 protected elementary/characterization flows while updating provincial power links.
