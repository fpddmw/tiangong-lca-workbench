# EP-15 Source & Evidence Audit Table

- **Stages**: `stage_01` (`C2` `construction_admission`) -> `stage_02` (`E1` `expansion_reuse_integration`)
- **Targets**: 6 total (5 buildable + 1 unidentifiable press felt)

| Target ID | Stage | Role | Identifiable | Verified Source Anchors | Key Source Quantities |
|---|---|---|---|---|---|
| `EP15-T01` | `stage_01` | `primary_requirement` | `true` | `SETB-REF-133` `[Page 35-36]` | 700 kg rosin + 140 kg (160 L) turpentine per 1,000 kg resin; filter aid 0.5-0.6 kg/t, oxalic acid 0.6-1.2 kg/t |
| `EP15-T02` | `stage_01` | `primary_requirement` | `true` | `DOC-0048` `[Page 12-13, 50]`; `DOC-0164` `[Page 1]` PDF p.45 | 8764.6696 + 1105.334 t/a sawdust -> 5000 t/a pellets + 1500 t/a charcoal; 450,000 kWh/a, 621.6 m3/a water |
| `EP15-T03` | `stage_01` | `primary_requirement` | `false` | Closed-world audit (0 pool docs, 0 d_full processes) | Unidentifiable papermaking press felt (`b7478885`) |
| `EP15-T04` | `stage_02` | `primary_requirement` | `true` | `SETB-REF-127` `[Page 1]`; `SETB-REF-029` `[Page 12-13]` | Particleboard density 590–800 kg/m3; hot press UF VOC 0.94 lb/MSF (0.26 kg/m3 per lb/MSF), HCHO 0.26 lb/MSF |
| `EP15-T05` | `stage_02` | `diagnostic_checkpoint` | `true` | `SETB-REF-127` `[Page 2-3]` | Pre-press resin/wax-blended mat (`b8f0b3de`) feeding `101cbe0a` |
| `EP15-T06` | `stage_02` | `diagnostic_checkpoint` | `true` | `SETB-REF-029` `[Page 7-9]` Tables 10.6.2-1..3 | Direct wood-fired dryer NOx 1.1, CO 1.6, CO2 570, VOC 0.95 lb/ODT (x0.5 kg/Mg) |
