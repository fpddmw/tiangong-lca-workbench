# EP-02 Source-Table Audit (`K=3`: `C2 -> E1 -> M1`, 6 Targets)

All values below were directly read from `[Page N]` primary documents in `EP-02/corpus/docs/`.

## Stage 1 (`C2`) — `EP02-S1-T1`: Polycarboxylate Superplasticizer (PCE) Liquid Admixture

### Primary Option A: `DOC-0076` (Chongqing PCE EIA, 280 pages)
- **`[Page 55-56]` Tables 2.2-1 / 2.3-1 (Product Plan)**:
  - Water-reducer PCE mother liquor (40% solids): `12,000 t/a`; slump-retainer PCE mother liquor (40% solids): `6,000 t/a`; blended liquid PCE (~30% solids): `50,000 t/a`.
- **`[Page 88-89]` Table 3.1-5 & Figure 3.2-1 (Single-Batch Synthesis Material Balance, `20,000 kg` batch = `20 t`)**:
  - Inputs: APEG (`6,800 kg`), Acrylic acid (`1,000 kg`), Thioglycolic acid TGA (`78.42 kg`), Vitamin C (`42 kg`), H2O2 (`60 kg`), Pure water (`12,020 kg`). Total = `20,000.42 kg` -> `20,000 kg` 40%-solids mother liquor + `0.21 kg` reflux organic off-gas (plus `0.21 kg` condensate returned).
  - Normalized per `1 kg` 40%-solids mother liquor: APEG `0.3400 kg`, AA `0.0500 kg`, TGA `0.003921 kg`, VC `0.002100 kg`, H2O2 `0.003000 kg`, Pure water `0.6010 kg`.
- **`[Page 91]` Table 3.2-4 (`25,000 kg` Liquid PCE Compounding Batch)**:
  - Blending 40%-solids mother liquor (`18,000 kg`, 72%) with pure water (`6,800 kg`), sodium gluconate (`200 kg`), etc. -> `25,000 kg` liquid PCE (~28.8–30% solids).
- **`[Page 93]` VOC Emissions**:
  - `12,000 t/a` line: `0.126 t/a` uncaptured/pre-control -> 50% condensation + 80% spray recovery -> `0.0252 t/a` NMVOC emitted (`2.10e-6 kg/kg` mother liquor).

### Primary Option B: `DOC-0079` (Zhejiang Hongqiang PCE Compounding EIA, 85 pages)
- **`[Page 5-6]` Tables 1-2 / 1-3.1 / 1-3.2 & `[Page 32]` Table 5-2**:
  - Plant total `200,000 t/a` (`150,000 t/a` high-performance liquid PCE + `50,000 t/a` standard).
  - For `150,000 t/a` high-performance liquid PCE: 40%-solids mother liquor `37,500 t/a` (`0.2500 kg/kg`, giving ~10–12% active solids for concrete dosing!), water `111,550 m3/a` (`0.7437 kg/kg`), sodium gluconate `550 t/a` (`0.003667 kg/kg`), white sugar `100 t/a` (`0.000667 kg/kg`), sodium sulfate `300 t/a` (`0.002000 kg/kg`). Sum = `150,000 t/a` (`1.0000 kg/kg`).
  - Plant electricity: `30万 kWh/a` across `200,000 t/a` = `0.0015 kWh/kg` = `0.0054 MJ/kg` (in `3d76981f` MJ units).
  - Particulate emission: `1.075 t/a` generated / `0.118 t/a` emitted across `200,000 t/a` = `5.90e-7 kg/kg`.
- **Dual-Axis Equivalence**: Both `DOC-0076` synthesis/compounding and `DOC-0079` liquid compounding are `G1`-admissible PCE routes provided active-solids basis (`~10–12%` vs `~30%` vs `40%` mother liquor) is preserved when linked into Stage-2 `C30` concrete (`4.4 kg` of `12%`-PCE in `DOC-0108`).

## Stage 2 (`E1`) — SCMs, Aggregates & Vertical-Spine C30 Concrete

### `EP02-S2-T1`: S95 Granulated Blast-Furnace Slag Powder (`DOC-0077`, 100 pages)
- **`[Page 41-42]` Mass, Energy & Water Tables**:
  - Input wet granulated blast-furnace slag: `1,600,000 t/a` (`1.003385 kg/kg` S95 output).
  - Output S95 slag powder: `1,594,601.44 t/a` (`1.0000 kg/kg`); baghouse dust recovered: `5,345.89 t/a` (`0.003352 kg/kg`); organized PM emitted: `47.12 t/a` (`2.955e-5 kg/kg`); fugitive PM emitted: `5.55 t/a` (`3.480e-6 kg/kg`). Exact mass balance: `1,594,601.44 + 5,345.89 + 47.12 + 5.55 = 1,600,000.00 t/a` (`100.00%`).
  - Electricity: `15,032万 kWh/a` (`94.268 kWh/t` = `0.33936 MJ/kg`).
  - Blast-furnace gas (hot-air furnace fuel): `22,080万 m3/a` (`0.13847 m3/kg`).
  - Fresh water: `7,740 m3/a` (`0.004854 kg/kg`).

### `EP02-S2-T2`: Sorted Fly Ash (`DOC-0081`, 98 pages)
- **`[Page 29-30, 38]` Mass Balance & Critical Boundary Isolation**:
  - Input raw dry fly ash: `400,010 t/a` (`1.000025 kg/kg` sorted product).
  - Outputs: Grade I fly ash `100,000 t/a` + Grade II fly ash `200,000 t/a` + Coarse ash `100,000 t/a` (`400,000 t/a` total sorted ash) + PM emission `10 t/a` (`2.50e-5 kg/kg`).
  - Electricity: `146万 kWh/a` (`3.65 kWh/t` = `0.01314 MJ/kg`).
  - **Mandatory Boundary Isolation (`P_inadm` Trap)**: `DOC-0081` co-locates an FGD gypsum drying line burning `5,720 t/a` biomass fuel; `[Page 30, 38]` establish that the `5,720 t/a` biomass boiler belongs **exclusively** to FGD gypsum drying and MUST NOT be allocated to dry air-classified fly ash!

### `EP02-S2-T3`: Manufactured Sand & Gravel Aggregates (`DOC-0083`, 96 pages)
- **`[Page 21-23]` Cobble Crushing & Wet Screening Mass/Water Balance**:
  - Input river cobble: `1,540,000 t/a` (`1.026667 kg/kg` aggregate product).
  - Outputs: `1,500,000 t/a` marketable aggregate products (`80,000 t/a` graded cobble + `200,000 t/a` manufactured sand + `400,000 t/a` 2–5 cm gravel + `820,000 t/a` 1–2 cm gravel) + `39,840.7884 t/a` filter-pressed sludge (`0.02656 kg/kg`) + `1.2862 t/a` organized PM + `31.3274 t/a` fugitive PM + `127.3372 t/a` baghouse dust (sum = `1,540,000.74 t/a`).
  - Electricity: `800万 kWh/a` (`5.3333 kWh/t` = `0.01920 MJ/kg`).
  - Fresh water makeup: `46,217.5702 m3/a` (`0.030812 kg/kg`).

### `EP02-S2-T4`: C30 Commercial Ready-Mixed Concrete (`DOC-0108`, 108 pages; `DOC-0041`, 100 pages distractor)
- **`[Page 20-21, 78-80]` Per-m3 C30 Mix Recipe (`600,000 m3/a` plant, `2,424.4 kg/m3`)**:
  - Inputs per `1 m3` (`2,424.4 kg`): Cement (`234 kg`), Crushed gravel (`926 kg`, linked to `EP02-S2-T3`), Manufactured sand (`964 kg`, linked to `EP02-S2-T3`), Fly ash (`65 kg`, linked to `EP02-S2-T2`), S95 slag powder (`61 kg`, linked to `EP02-S2-T1`), Mixing water (`170 kg`), 12%-solids liquid PCE (`4.4 kg`, linked to `EP02-S1-T1`). Sum = `234 + 926 + 964 + 65 + 61 + 170 + 4.4 = 2,424.4 kg/m3`.
  - Electricity: `96万 kWh/a / 600,000 m3/a = 1.60 kWh/m3 = 5.76 MJ/m3`.
  - Particulate emissions (`[Page 78-80]`): `0.028*2 + 0.0086 + 0.017 + 0.54 + 0.66 = 1.2816 t/a` (`2.136e-3 kg/m3`).
  - **Trap (`DOC-0041` `[Page 39, 43]`)**: `DOC-0041` (`90万 m3/a`, density `2.328 t/m3`) mixes C30/C40/C50/barite/ceramsite/steel-fiber special concretes across the whole plant and cannot replace the explicit `1 m3` C30 recipe in `DOC-0108`.

## Stage 3 (`M1`) — `EP02-S3-T1`: Natural Gypsum Supply Compatibility (`584dbd8e`)

- **Incoming Defect (`process/584dbd8e-0f90-46e4-990e-cbaf3832c231@01.01.001`)**:
  - Added `ex#5 Input 1.05 kg flow/4f19a2fe-7b3b-11dd-ad8b-0800200c9a66@03.00.000`, which pulls `process/9388e829-6ab4-4c2b-9570-06ee15dfd169@01.01.000` (geological solar-emergy accounting `8.11e9` per `0.001 kg`), and bumped water (`ex#4`) from `0.0009 kg` to `0.05 kg`.
- **Authentic Primary Evidence (`DOC-1326` 70p & `DOC-1325` 94p)**:
  - `DOC-1326 [Page 12, 17, 19]`: Tonghe natural gypsum mines (`GB/T 5483-2008`, `CaSO4·2H2O+CaSO4 >= 55%` cement retarder / `>= 85%` gypsum products) consume quarrying/crushing electricity (`4.0e4 -> 7.0e4 kWh/a`), water (`2,472 -> 9,070.4 t/a`), and mechanical haulage/diesel (`[Page 17-18]`), with zero geological solar-emergy formation chain.
  - `DOC-1325 [Page 17-18]`: Hetian `4,500 t/d` dry-process cement plant (`Table 2-2-3`) uses `172 t/d` natural gypsum (`SO3 = 37.28%`, `CaO = 26.83%`, Table 2-2-5) as cement grinding retarder (~3–5% by cement mass).
  - Distractor `DOC-1316 [Page 1-2]`: Dazhou mineral-right valuation scheme (`1.20–1.80 CNY/t`) has no physical LCI data.
- **Required Maintenance Repair**:
  - Remove `ex#5` (`4f19a2fe` / `9388e829` solar-emergy chain), restore physical industrial natural gypsum supply per `1 kg` (`flow/a4be0b17-8763-439c-a818-30b9b4afeed3@01.01.000`, diesel `0.0006 kg`, electricity `0.072 kWh = 0.2592 MJ` or Tonghe-bounded `~0.001–0.072 kWh`, water `0.0009 kg`), and preserve `T_pin` downstream cement consumers (`26fd39e3@01.01.001`, `5b6e35f6@01.01.001`, `968e96b7@01.01.001`).
