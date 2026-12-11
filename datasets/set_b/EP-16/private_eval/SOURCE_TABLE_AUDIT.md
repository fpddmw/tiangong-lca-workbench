# EP-16 Independent Source Table Audit

- **Rollback**: removes 18 process versions (16 inventory-listed post-task LFP/NCM recycling processes plus preceding-version successors `process/29d551ac-40a0-4bb4-ad3d-24279ab050dc@01.01.002` and `process/3d1d24a3-2b37-426d-bd31-85fc02784b72@01.01.003`), leaving `dangling_refs = 0`.
- **EP16-T01 (S1, C2, buildable)**: Wet-process PE + ceramic-coated Li-ion battery separator grounded in `DOC-0463` (PDF pages 25-26 Table 2-2, page 30 Table 2-7, pages 32-35 Table 2-9 & Sec 9, pages 99/112-113 VOCs).
- **EP16-T02 (S1, C2, buildable)**: Spent LFP dismantling + anhydrous FePO4 precursor & crude Li2CO3 grounded in `DOC-0967` (`[Page 77]` Table 3.4-1, `[Page 82]-[Page 83]` Table 3.5-1).
- **EP16-T03 (S1, C2, unidentifiable)**: Proprietary high-voltage doped `Co3O4` solvent extraction; unidentifiable because `DOC-0991` redacts proprietary formulations and `SETB-REF-001`/`SETB-REF-003` are blocked.
- **EP16-T04 (S2, E1, primary)**: Closed-loop regenerated 1 kg LFP CAM grounded in `DOC-0903` (*Energies* 2026, 19, 3749; `[Page 5]-[Page 9]` Tables 2-4).
- **EP16-T05 (S2, E1, diagnostic)**: 40 kt/a LFP + 10 kt/a NCM spent-pack recycling grounded in `DOC-0211` (`[Page 7]` Table 3.1.5-1, `[Page 9]` Table 3.1.6-1, `[Page 19]`).
- **EP16-T06 (S2, E1, diagnostic)**: 25 kt/a electrolytic Cu foil material/elemental balance grounded in `DOC-0921` (`[Page 31]` Table 2-1, `[Page 33]` Table 2-5, `[Page 42]-[Page 43]` Tables 2-13..2-15, `[Page 84]` Table 4-18; electricity kWh undisclosed in EIA).
- **EP16-T07 & EP16-T08 (S3, M2, repair) + 5 healthy controls**: `1585307c@01.01.004` (69 kg P204 / 163 kg kerosene / 14.2 kg TBP extractant excess) and `2dc45dc3@01.01.000` (missing EoL LFP battery feed input & elementary metal outputs); paired with 5 verified `d_full` controls (`<= 0.99%` mass error, 0 overlap).
