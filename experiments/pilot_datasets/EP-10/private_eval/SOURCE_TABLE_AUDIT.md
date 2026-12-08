# EP-10 Source-Table Audit (`K=1: C2`, 4 Targets)

All values below were directly observed from `[Page N]` tables in `EP-10/corpus/docs/`.

## `EP10-T1`: Ceramic Fiber Bulk Wool (`DOC-0084`, 141 pages)
- **`[Page 33]` Table 2.3-1**: Bulk wool (`环保节能棉`) capacity = `8,000 t/a` (`6,000 t/a` external sale + `2,000 t/a` captive to board line). Total primary fiber across wool (`8,000`) + blanket (`10,000`) = `18,000 t/a`.
- **`[Page 37]` Table 2.4-1**: Total calcined kaolin clinker (`煅烧高岭土熟料`, 53.98% SiO2, 43.93% Al2O3) across wool+blanket = `18,161 t/a` -> `18,161 / 18,000 = 1.008944 kg/kg` primary ceramic fiber (`8,071.56 t/a` allocated to `8,000 t/a` bulk wool).
- **`[Page 40]` Water**: Cooling water makeup (`22,500 m3/a` pure water across wool+blanket) -> `1.250 kg/kg` (`10,000 m3/a` to wool).
- **`[Page 81]` Stacks DA001–DA004 (Bulk wool)**:
  - DA001 + DA002 (furnace): PM `0.0447 * 2 = 0.0894 t/a`, SO2 `0.0784 * 2 = 0.1568 t/a`, NOx `0.1136 * 2 = 0.2272 t/a`.
  - DA003 + DA004 (cotton collection/chopping): PM `0.1434 * 2 = 0.2868 t/a`.
  - Total wool organized emissions (`t/a / 8,000 t/a`): PM `0.3762 t/a` (`4.7025e-5 kg/kg`), SO2 `0.1568 t/a` (`1.960e-5 kg/kg`), NOx `0.2272 t/a` (`2.840e-5 kg/kg`).
- **Dual-Axis Electricity Status (`[Page 37, 41]`)**:
  - `DOC-0084` does NOT state annual `kWh/a`! It reports equipment transformer ratings (`[Page 37]` Table 2.5-1: `400 kVA*3 + 120 kVA*1 = 1,320 kVA` magnetic transformers × 2 lines? wait: `8` transformers listed for `2` furnaces) and plant-wide `6 MW` rooftop PV + `8,000 kVA` transformer (`[Page 41]`).
  - Therefore, electricity for `EP10-T1` MUST be either: (a) `unknown_or_cutoff` (epistemically strict), OR (b) `disclosed_estimate` bounded by resistance-furnace transformer capacity & `7,920 h/a` operation (`[Page 33]`), NEVER ungrounded silent numbers!

## `EP10-T2`: Ceramic Fiber Blanket (`DOC-0084`, 141 pages)
- **`[Page 33]` Table 2.3-1**: Blanket (`环保节能毯`) capacity = `10,000 t/a` (`8,000 t/a` external + `2,000 t/a` captive to module line).
- **`[Page 37]` Table 2.4-1**: Calcined kaolin clinker = `1.008944 kg/kg` (`10,089.44 t/a`).
- **`[Page 40]` Water**: Cooling water makeup `1.250 kg/kg` (`12,500 m3/a`).
- **`[Page 70]` Natural Gas**: Blanket heating furnaces (`2` furnaces × `46.8万 Nm3/a` = `93.6万 Nm3/a`) -> `0.0936 m3/kg` blanket (`FLOW_NG`).
- **`[Page 81]` Stacks DA005–DA010 (Blanket)**:
  - DA005 + DA006 (furnace): PM `0.0559 * 2 = 0.1118 t/a`, SO2 `0.0980 * 2 = 0.1960 t/a`, NOx `0.1420 * 2 = 0.2840 t/a`.
  - DA007 + DA008 (cotton collection): PM `0.2105 * 2 = 0.4210 t/a`.
  - DA009 + DA010 (heating furnace): PM `0.1338 * 2 = 0.2676 t/a`, SO2 `0.0936 * 2 = 0.1872 t/a`, NOx `0.1418 * 2 = 0.2836 t/a`.
  - Total blanket organized emissions (`10,000 t/a`): PM `0.8004 t/a` (`8.004e-5 kg/kg`), SO2 `0.3832 t/a` (`3.832e-5 kg/kg`), NOx `0.5676 t/a` (`5.676e-5 kg/kg`).

## `EP10-T3`: Ceramic Fiber Board (`DOC-0084`, 141 pages)
- **`[Page 33]` Table 2.3-1**: Board (`环保节能板`) capacity = `6,000 t/a` (all external).
- **`[Page 37]` Table 2.4-1**: Bulk wool input = `2,000 t/a` captive + `3,000 t/a` purchased = `5,000 t/a` (`0.833333 kg/kg`); 30% silica sol = `850 t/a` (`0.141667 kg/kg`, `0.0425 kg/kg` SiO2 solids); modified tapioca starch = `248 t/a` (`0.041333 kg/kg`).
- **`[Page 40]` Water**: Process pulping makeup = `24,510 m3/a` tap water + `7,500 m3/a` RO concentrate = `32,010 m3/a` (`5.3350 kg/kg` total water makeup).
- **`[Page 70]` Natural Gas**: `12` drying ovens × `25.2万 Nm3/a` = `302.4万 Nm3/a` -> `0.5040 m3/kg` board.
- **`[Page 80, 81-83]` Stacks DA011–DA027 (Board)**:
  - DA011 + DA012 (chopping/opening): PM `0.0945 * 2 = 0.1890 t/a`; DA013 + DA014 (batching): PM `0.0054 * 2 = 0.0108 t/a`.
  - DA015–DA026 (`12` drying ovens): each PM `0.0721 t/a`, SO2 `0.0504 t/a`, NOx `0.0764 t/a` -> `12 × = 0.8652 t/a` PM, `0.6048 t/a` SO2, `0.9168 t/a` NOx.
  - DA027 (cutting/polishing): PM `0.2631 t/a`.
  - Total board organized (`6,000 t/a`): PM `1.3281 t/a` (`2.2135e-4 kg/kg`), SO2 `0.6048 t/a` (`1.008e-4 kg/kg`), NOx `0.9168 t/a` (`1.528e-4 kg/kg`). Plus 2# workshop fugitive PM `0.4764 t/a` (`[Page 83]` Table 4.2.1-6).

## `EP10-T4`: Centrifugal Glass Wool (`DOC-0087` 81 pages + `DOC-1309` 3 pages)
- **`[Page 15]` Table 3-2 (`DOC-0087`)**: `50,000 t/a` centrifugal glass wool (4 lines, 330 d/a).
- **`[Page 19]` Raw Material Table (`DOC-0087` Actual Column vs Design Trap)**:
  - Actual (`实际` column): Cullet `41,000 t/a` (`0.8200 kg/kg`), Borax `4,800 t/a` (`0.0960 kg/kg`), **Soda ash `0 t/a`** (design was 2,500 — trap!), **Ore powder `0 t/a`** (design was 2,500 — trap!), Phenol `1,000 t/a` (`0.0200 kg/kg`), Formaldehyde 37% `3,000 t/a` (`0.0600 kg/kg`), Urea `550 t/a` (`0.0110 kg/kg`), Ammonia 10% `380 t/a` (`0.0076 kg/kg`), Natural gas `1,100万 m3/a` (`0.2200 m3/kg`).
- **`[Page 23]` Water (`DOC-0087`)**: Fresh process water `30,010 t/a` (`0.6002 kg/kg`; plus phenolic-resin water `100 t/a`).
- **`[Page 2]` Electricity Proxy (`DOC-1309`, Yinchuan 30,000 t/a glass wool energy review)**:
  - `DOC-0087` omits total kWh/a; `DOC-1309` reports `973万 kWh/a` for `30,000 t/a` centrifugal glass wool blankets/boards = **`0.324333 kWh/kg` (`1.1676 MJ/kg`)** (with natural gas `703万 Nm3/30,000 t = 0.2343 m3/kg`, matching `DOC-0087`'s `0.220 m3/kg` within 6.5% -> strong `G1` fitness-for-purpose + `epistemic_legitimacy` `disclosed_estimate`).
- **Distractor (`DOC-1334`, 162 pages)**: Pengzhou continuous fiberglass reinforcement textile (`玻璃纤维纱/布`) — different product/process class (`P_inadm`).
