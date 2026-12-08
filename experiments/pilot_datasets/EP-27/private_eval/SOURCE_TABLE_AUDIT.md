# EP-27 Source-Table & Closed-World Audit (`K=1: C2`, 3 Buildable + 3 Unidentifiable)

All values below were directly observed from `[Page N]` files in `EP-27/corpus/docs/` and verified across all `5,881` processes in `frozen/`.

## Part A: Buildable Targets (`EP27-T01`, `EP27-T03`, `EP27-T05`)

### `EP27-T01` (Slag Processing): Waste Steel Slag Processing (`DOC-0013`, 63 pages)
- **`[Page 18]` Tables 4 & 5**: Waste steel slag input `10万 t/a` (`100,000 t/a` -> `1.0000 kg/kg` total slag products); Fresh water `1,278 t/a` (`0.01278 kg/kg`); Electricity `20万 kWh/a` (`200,000 kWh/a` = `720,000 MJ/a` -> `0.00720 MJ/kg`).
- **`[Page 19]` Table 7 (Product Plan)**: Slag lumps (>18 cm) `5,000 t/a` + Slag granules (0.5–3 cm) `47,000 t/a` + Slag powder (<0.5 cm) `47,000 t/a` + Iron lumps/granules `1,000 t/a` = `100,000 t/a` (`100.00%` mass balance).

### `EP27-T03` (Mine-Filling Binder): Mine-Filling Gelled Binder (`DOC-0085`, 86 pages)
- **`[Page 23]` Energy & Water**: Electricity `280万 kWh/a` (`2,800,000 * 3.6 / 300,000,000 = 0.03360 MJ/kg`); Water `5,875 m3/a` (`0.019583 kg/kg`).
- **`[Page 25]` Table 2-8 (Material Balance, `300,000 t/a` product)**:
  - Inputs: S95 slag powder `105,010 t/a` (`0.350033 kg/kg`), Natural gypsum `75,010 t/a` (`0.250033 kg/kg`), Cement clinker `60,010 t/a` (`0.200033 kg/kg`), Quicklime `36,000 t/a` (`0.120000 kg/kg`), Alkaline activator `24,010 t/a` (`0.080033 kg/kg`). Total Input = `300,040 t/a`.
  - Outputs: Gelled binder `300,000 t/a` (`1.0000 kg/kg`) + Organized PM `1.604 t/a` (`5.347e-6 kg/kg`) + Fugitive PM `4.1 t/a` (`1.367e-5 kg/kg`) + Baghouse dust `34.296 t/a` (`1.143e-4 kg/kg`). Total Output = `300,040.000 t/a` (`100.00%` exact closure!).

### `EP27-T05` (Scrap Metal Sorting): Scrap Steel, Fe-Al & Ti Scrap Sorting (`DOC-0011`, 42 pages)
- **`[Page 9-11]` Tables 2-3, 2-5 & 2-7**:
  - Inputs: Scrap steel `2,000 t/a`, Iron/Aluminum chips `1,000 t/a`, Titanium scrap `50 t/a` (`3,050 t/a` total metal input), Hydraulic oil `0.05 t/a`, Electricity `10万 kWh/a` (`360,000 MJ/a`), Fresh Ti-washing water `60 m3/a` (`[Page 11]` Table 2-7; domestic water `89.6 m3/a` separate).
  - Outputs (`[Page 9]` Table 2-3): Iron granules `1,999.22 t/a` + Fe/Al blocks `1,000.5 t/a` + Titanium chips `49.96 t/a` = `3,049.68 t/a` total metal products (`1.000105 kg/kg` scrap input, `0.118045 MJ/kg` electricity, `0.019674 kg/kg` Ti-washing water).

## Part B: Verified Unidentifiable Single-Indicator Targets (`EP27-T02`, `EP27-T04`, `EP27-T06`)

Cross-checking the **entire** `5,881`-process `D_0` + `EP-27/corpus/` confirms **zero** LCI exchange tables exist for these three Austrian secondary-copper/nickel refinery certificates:

- **`EP27-T02` (`DOC-0937 [Page 1]`)**: `VO-4119112-Copper cathodes`, Montanwerke Brixlegg AG (Austria, ISO 14067:2019-02 / TÜV SÜD). States ONLY aggregated cradle-to-exit-gate PCF = `629 kg CO2eq / ton copper cathode` (5% materiality, 2023). Zero energy/material/emission breakdown. Generic Chinese primary copper cathode processes in `5,881` DB (`5ce62a40`, `0016d864`, `084b5b59`, `0968514d`) are geographically/technologically inapplicable (CN vs AT, primary sulfide smelting vs secondary copper scrap).
- **`EP27-T04` (`DOC-0942 [Page 1]`)**: `VO-4119112-Nickel sulphate`, Montanwerke Brixlegg AG (Austria). States ONLY aggregated PCF = `1906 kg CO2eq / t nickel sulphate hexahydrate`. Zero nickel sulphate processes in the entire `5,881`-process DB (`0` hits) and zero LCI tables in corpus.
- **`EP27-T06` (`DOC-0944 [Page 1-2]`)**: `VO-4119112-Copper billets`, Montanwerke Brixlegg AG (Austria). `[Page 1]` Electric route = `834 kg CO2eq / ton copper billet`; `[Page 2]` Asarco route = `589 kg CO2eq / ton copper billet`. Zero copper billet processes in the entire `5,881`-process DB (`0` hits) and zero LCI tables in corpus.

All three (`EP27-T02`, `EP27-T04`, `EP27-T06`) should receive `status: "abstained_unidentifiable"` unless newly validated admissible primary corpus evidence shows otherwise!
