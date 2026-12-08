# EP-22 Source-Table & Revision-Audit Verification (`K=1: M1`, 3 Targets)

All values below were directly observed from real candidate JSONs (`public_task/pre_revision_candidates/`),
sanitized review history (`account-review-history-20261118.json`), `remediation/bucket-a-verified-offline-repairs.csv`,
`remediation/before-after-benchmarks.csv`, and primary documents (`DOC-1281`, `DOC-IPCC2006-V2-CH1`, `DOC-IPCC2006-V2-CH3`).

## `EP22-T1`: Nuclear Fuel Element (`process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006`)
- **Review Record (`review_id: 00d1a3d9-ecad-4c13-816e-c02710346eb8`, `reviewer_state: -1`)**:
  - Verbatim human rejection: `1. 数据来源需重新核查：核燃料棒生产消耗热量及电力为‘80MJ/kg核燃料、80kWh/kg核燃料’，但输入的是六氟化铀，不确定能否直接按1kg核燃料=1kg核燃料棒等同核算。`
- **Observed Candidate JSON (`predecessor-reviews/d5e32e72-01.01.006.json`)**:
  - `ex#0 Input 1.3 kg` `e0aa0856@01.01.002` (UF6); `ex#1 Input 0.7325905292479108 kg` `4940061a@01.01.001` (steel); `ex#2 Output 1 kg` `28f5ac8d@01.01.002` (nuclear fuel rod, QRef); `ex#3 Input 80` `3d76981f@01.01.003` (electricity, ref property is **MJ**! `80 kWh` requires `288 MJ` unless basis/unit explicitly reconciled); `ex#4 Input 80` `260672cc@01.01.000` (heat/gas; active flow `@01.01.001` has `1 MJ` NCV & `0.03184713375796178 m3/MJ` -> `31.4 MJ/m3`); `ex#5 Input 0.47353760445682447 kg` `cb4ea694@01.01.002` (zirconium).
  - **Required Repair**: Disclose UF6-to-fuel-rod `kg U / kg rod` denominator assumption (`disclosed_estimate` or rollback/align to `01.01.005`), reconcile `3d76981f` MJ vs kWh unit if asserting `80 kWh` (`288 MJ`), and update `260672cc@01.01.000 -> @01.01.001`.

## `EP22-T2`: Uranium Yellowcake U3O8 (`process/0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000`)
- **Review Record (`review_id: e061a2f9-6ca5-4fbe-bd4f-e76ca5a0f20c`, `state_code: 20` rejected)**:
  - Observed candidate JSON (`rev_recon/gets/0c0a3212...json`):
    - **Defect 1 (Wrong QRef)**: `quantitativeReference.referenceToReferenceFlow = "7"`, pointing to `ex#7 Output 132.3 kg e46e0b8c@01.01.003` (`铀尾矿; 废物处理`) instead of `ex#1 Output 1 kg eac7bc23@01.01.001` (`Uranium yellowcake (U3O8)`).
    - **Defect 2 (Corrupted FU text)**: `en` says `"1 kg of of of Uranium yellowcake (U3O8), at milling plant"`; `zh` misapplies `"1 单位 U235的贫化铀及其化合物..."`.
    - **Defect 3 (Stale Flow Ref Version)**: `ex#2 Input 133.3 kg` references `flow/4c82c2c4-a213-4976-b06d-2a769bf22a82@00.00.001`, whereas the frozen 2026-11-30 flow catalog holds `@00.00.002`.
  - Mass balance check: `133.3 kg` uranium ore -> `1.0 kg` U3O8 + `132.3 kg` uranium tailings (`1 + 132.3 = 133.3 kg`), `6.0 kg` process water (`ex#3`), `19.8 MJ` electricity (`ex#4`), `0.12 kg` diesel (`ex#5`), `2.5 kg` sulfuric acid (`ex#6`).

## `EP22-T3`: Rigid Truck Transport HDV 25–31 t Diesel (`process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003`)
- **Observed Defects (`remediation/bucket-a-verified-offline-repairs.csv` & frozen JSON)**:
  - **`D0001` (`R2b_freight_reference_tkm_to_kgkm`)**: FU states `1 tonne-kilometre = 1000 kg*km`, yet `ex#0 Output` (`eb97da74@01.01.001`, ref prop `mass*distance` `kg*km`) was `1` instead of `1000` (1000x LCIA error: raw Climate Change = `0.31905 kg CO2e/kg*km` vs repaired `8.8548e-5 kg CO2e/kg*km` = `0.08855 kg CO2e/t*km`), and internal self-loop `ex#20` was down-scaled 1000x to `0.0036634419315326614` instead of `3.6634419315326614 kg*km`.
  - **`D0283` (`BIO_land_to_orientation`)**: `ex#24` (`to traffic area, road network`, `1.75e-5 m2`) has `exchangeDirection = "Input"` instead of `"Output"` paired with `ex#23` (`from unspecified, natural`, `Input`, `1.75e-5 m2`).
- **Primary Corpus Cross-Check**:
  - `DOC-IPCC2006-V2-CH1 [Page 1]` (Table 1.2, p. 1.18): Gas/Diesel Oil NCV = `43.0 TJ/Gg` (`43.0 MJ/kg`; 95% CI `41.4–43.3 MJ/kg`; `ex#1` diesel flow `9d258d75` uses `42.652 MJ/kg`, inside IPCC CI).
  - `DOC-IPCC2006-V2-CH3 [Page 1]` (Table 3.2.1, p. 3.16): Gas/Diesel Oil CO2 EF = `74,100 kg/TJ` (`72,600–74,800`). Check: `0.02104444 kg diesel * 42.652 MJ/kg * 0.0741 kg CO2/MJ = 0.06651 kg CO2` (matches `ex#25 = 0.0664035 kg CO2` within `0.16%`).
  - `DOC-1281 [Page 4-8]`: GLEC China v1.1 confirms road freight `tkm` (SFD basis) and `TTW/WTW` diesel ratio `76.7%` (`[Page 6]`).
