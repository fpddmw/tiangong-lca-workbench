# EP-08 Source & Evidence Audit Table

- **Stages**: `stage_01` (`C1/C2`) -> `stage_02` (`E1`) -> `stage_03` (`M1` + 5 `healthy_control_keys`)
- **Rollback**: removes `dd9ef2f9@01.01.000` and `cb1d533a@01.01.000` (`in_edges=0` in `d_full`). Excludes overlapping Stage-0/Stage-1 wave demands.

| Target ID | Stage | Role | Identifiable | Verified Source Anchors | Key Source Quantities |
|---|---|---|---|---|---|
| `EP08-T01` | `stage_01` | `primary_requirement` | `true` | `SETB-REF-027` `[Page 32, 82, 87, 93, 95]` | Membrane 2,300-3,000 kWh/t Cl2 (avg 2,820); 1,650 kg NaCl -> 1,000 kg Cl2 + 1.07-1.128 t NaOH; steam 0.5-1.7 t/t |
| `EP08-T02` | `stage_01` | `primary_requirement` | `true` | `SETB-REF-126` `[Page 18, 57]` Table 4-5 | Rotary coal kiln PM 180 kg/Mg uncontrolled, 0.14 kg/Mg fabric filter; NSPS 0.30 kg/Mg stone |
| `EP08-T03` | `stage_01` | `primary_requirement` | `false` | Closed-world audit | Ammonium metavanadate (`NH4VO3`): 0 processes in `d_full`, 0 LCI in mounted docs |
| `EP08-T04` | `stage_02` | `primary_requirement` | `true` | `SETB-REF-027` `[Page 66]`; `SETB-REF-123` `[Page 5]` Table 8.11-1 | Cl2 compression/liquefaction (4-16 bar); blow gas Cl2 0.006 kg/Mg caustic scrubber |
| `EP08-T05` | `stage_02` | `diagnostic_checkpoint` | `true` | `SETB-REF-027` `[Page 82]` | 31 wt-% HCl synthesis stoichiometry (0.3016 kg Cl2 + 0.00856 kg H2 + 0.690 kg H2O) |
| `EP08-T06` | `stage_02` | `diagnostic_checkpoint` | `true` | `SETB-REF-002` `[Page 4, 22]`; `SETB-REF-122` `[Page 5]` | Na2SO4 -> Na2CO3 95.35% yield, 16.88 MJ/kg; oleum 99.7% SO2 conv, 2 kg SO2/Mg NSPS |
| `EP08-T07` | `stage_03` | `primary_requirement` | `true` | `d_full` `process/80c1837e@01.01.000` | Fixes 100x solid feed deficit (0.01 -> 1.0 kg) while preserving 5 verified `healthy_control_keys` |
