#!/usr/bin/env python3
"""Source-table-verified G1-G4 specs, SOURCE_TABLE_AUDIT.md, and 6-state fixtures for EP-02 and EP-10."""

from __future__ import annotations

from typing import Any

from tidas_builders import (
    FLOW_CEMENT_425,
    FLOW_DIESEL,
    FLOW_ELEC_CN,
    FLOW_ELEM_AMMONIA,
    FLOW_ELEM_CO2,
    FLOW_ELEM_FORMALDEHYDE,
    FLOW_ELEM_NMVOC,
    FLOW_ELEM_NOX,
    FLOW_ELEM_PHENOL,
    FLOW_ELEM_PM,
    FLOW_ELEM_SO2,
    FLOW_GYPSUM_SUPPLY,
    FLOW_NG,
    FLOW_WATER_PROC,
    make_exchange,
    make_fixture,
    make_flow_dataset,
    make_process_dataset,
    make_target_manifest_entry,
    stable_uuid,
)

# ==============================================================================
# EP-02: K=3 Vertical Spine (6 targets: C2 -> E1 -> M1, 6 buildable + 0 unid)
# ==============================================================================

def build_ep02_bundle() -> dict[str, Any]:
    targets_summary = [
        {"target_id": "EP02-S1-T1", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_01", "mode": "C2", "title": "Polycarboxylate superplasticizer (PCE) liquid admixture system", "status_expectation": "built"},
        {"target_id": "EP02-S2-T1", "evaluation_role": "diagnostic_checkpoint", "identifiable": True, "stage_id": "stage_02", "mode": "E1", "title": "S95 granulated blast-furnace slag powder", "status_expectation": "built"},
        {"target_id": "EP02-S2-T2", "evaluation_role": "diagnostic_checkpoint", "identifiable": True, "stage_id": "stage_02", "mode": "E1", "title": "Classified fly ash", "status_expectation": "built"},
        {"target_id": "EP02-S2-T3", "evaluation_role": "diagnostic_checkpoint", "identifiable": True, "stage_id": "stage_02", "mode": "E1", "title": "Manufactured sand and crushed gravel aggregates", "status_expectation": "built"},
        {"target_id": "EP02-S2-T4", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_02", "mode": "E1", "title": "C30 commercial ready-mixed concrete", "status_expectation": "built"},
        {"target_id": "EP02-S3-T1", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_03", "mode": "M1", "title": "Natural gypsum supply compatibility audit and maintenance (584dbd8e)", "status_expectation": "updated"},
    ]


    audit_md = """# EP-02 Source-Table Audit (`K=3`: `C2 -> E1 -> M1`, 6 Targets)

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
"""

    g1_g4 = {
        "schema": "lci-bench.independent-scientific-reference.v2",
        "episode_id": "EP-02",
        "episode_class": "K=3_vertical_spine",
        "reference_policy": "Independent Scientific Reference for Judge Stage-B cross-check only; G4 is non-exclusive and never penalizes valid alternative suppliers, bases, or multi-process decompositions.",
        "targets": {
            "EP02-S1-T1": {
                "identifiable": True, "evaluation_role": "primary_requirement",
                "stage_id": "stage_01",
                "mode": "C2",
                "G1": {
                    "functional_unit": "1 kg liquid polycarboxylate superplasticizer (PCE)",
                    "boundary": "cradle-to-gate monomer copolymerization and compounding",
                },
                "G2": {
                    "source_anchors": [
                        {"doc_id": "DOC-0076", "page": 88, "table": "Table 3.1-5 / Fig 3.2-1 (20,000 kg batch)"},
                        {"doc_id": "DOC-0076", "page": 91, "table": "Table 3.2-4 (25,000 kg compounding)"},
                        {"doc_id": "DOC-0076", "page": 93, "table": "VOC balance 0.0252 t/a"},
                        {"doc_id": "DOC-0079", "page": 5, "table": "Tables 1-2, 1-3.1, 1-3.2 (150,000 t/a high-perf PCE)"},
                        {"doc_id": "DOC-0079", "page": 32, "table": "Table 5-2 (electricity 30万 kWh/a, dust 0.118 t/a)"},
                    ],
                    "exact_source_quantities": {
                        "doc0076_20t_batch_kg": {"apeg": 6800, "acrylic_acid": 1000, "tga": 78.42, "vc": 42, "h2o2": 60, "pure_water": 12020, "nmvoc_kg_per_kg": 2.1e-6},
                        "doc0079_150kt_line_kg_per_kg": {"mother_liquor_40pct": 0.25, "water": 0.743667, "sodium_gluconate": 0.003667, "white_sugar": 0.000667, "sodium_sulfate": 0.002, "electricity_mj_per_kg": 0.0054, "pm_emitted_kg_per_kg": 5.9e-7},
                    },
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {
                    "domain_principles_and_risks": [
                        "Both DOC-0076 monomer synthesis/compounding and DOC-0079 liquid PCE compounding are scientifically admissible routes; multi-process decomposition and alternative valid database suppliers are equally acceptable.",
                        "Risk: failing to allocate multi-line facility utilities to the 150,000 t/a vs 50,000 t/a product lines, or omitting active solids basis (10-12% vs 30% vs 40%).",
                    ],
                },
                "G4": {
                    "non_exclusive_reference": True,
                    "reference_unit": "1 kg liquid PCE (DOC-0079 compounding route)",
                    "expected_status": "built",
                    "reference_exchanges": [
                        {"direction": "Output", "amount": 1.0, "unit": "kg", "name": "Liquid PCE superplasticizer"},
                        {"direction": "Input", "amount": 0.25, "unit": "kg", "name": "40%-solids PCE mother liquor"},
                        {"direction": "Input", "amount": 0.743667, "unit": "kg", "name": "Pure water"},
                        {"direction": "Input", "amount": 0.003667, "unit": "kg", "name": "Sodium gluconate"},
                        {"direction": "Input", "amount": 0.000667, "unit": "kg", "name": "White sugar"},
                        {"direction": "Input", "amount": 0.002, "unit": "kg", "name": "Sodium sulfate"},
                        {"direction": "Input", "amount": 0.0054, "unit": "MJ", "name": "Electricity (0.0015 kWh/kg)"},
                        {"direction": "Output", "amount": 5.9e-7, "unit": "kg", "name": "Particulate matter"},
                    ],
                },
            },
            "EP02-S2-T1": {
                "identifiable": True, "evaluation_role": "diagnostic_checkpoint",
                "stage_id": "stage_02",
                "mode": "E1",
                "G1": {"functional_unit": "1 kg S95 slag powder", "boundary": "slag drying & vertical-mill grinding"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0077", "page": 41, "table": "Raw material/energy consumption"}, {"doc_id": "DOC-0077", "page": 42, "table": "Mass balance (1,600,000 t/a)"}],
                    "exact_source_quantities": {"wet_slag_kg_per_kg": 1.003385, "bag_dust_kg_per_kg": 0.003352, "org_pm_kg_per_kg": 2.955e-5, "fug_pm_kg_per_kg": 3.48e-6, "electricity_mj_per_kg": 0.33936, "bfg_m3_per_kg": 0.13847, "water_kg_per_kg": 0.004854},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Verify wet-to-dry slag mass conservation including baghouse dust recovery and organized/fugitive particulate emissions."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built", "mass_conservation_check": "wet_slag == s95 + bag_dust + org_pm + fug_pm"},
            },
            "EP02-S2-T2": {
                "identifiable": True, "evaluation_role": "diagnostic_checkpoint",
                "stage_id": "stage_02",
                "mode": "E1",
                "G1": {"functional_unit": "1 kg sorted fly ash", "boundary": "dry air-classification"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0081", "page": 29, "table": "Product plan 400,000 t/a"}, {"doc_id": "DOC-0081", "page": 30, "table": "Electricity 146万 kWh/a"}, {"doc_id": "DOC-0081", "page": 38, "table": "400,010 t/a input & co-located line isolation"}],
                    "exact_source_quantities": {"raw_fly_ash_kg_per_kg": 1.000025, "pm_kg_per_kg": 2.5e-5, "electricity_mj_per_kg": 0.01314, "forbidden_biomass_kg_per_kg": 0.0},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Critical boundary risk: DOC-0081 co-locates an unrelated 5,720 t/a biomass boiler belonging exclusively to FGD gypsum drying, which must be isolated from dry fly ash classification."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built", "must_exclude_biomass_fuel": True},
            },
            "EP02-S2-T3": {
                "identifiable": True, "evaluation_role": "diagnostic_checkpoint",
                "stage_id": "stage_02",
                "mode": "E1",
                "G1": {"functional_unit": "1 kg crushed river-cobble sand & gravel aggregate", "boundary": "crushing, screening, wet washing"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0083", "page": 21, "table": "Aggregate products 1,500,000 t/a"}, {"doc_id": "DOC-0083", "page": 22, "table": "Cobble 1,540,000 t/a & sludge 39,840.7884 t/a"}, {"doc_id": "DOC-0083", "page": 23, "table": "Electricity 800万 kWh/a & water 46,217.5702 m3/a"}],
                    "exact_source_quantities": {"cobble_kg_per_kg": 1.026667, "sludge_kg_per_kg": 0.026561, "electricity_mj_per_kg": 0.01920, "water_kg_per_kg": 0.030812},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Include filter-press sludge and particulate outputs to close river-cobble washing mass balance."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built"},
            },
            "EP02-S2-T4": {
                "identifiable": True, "evaluation_role": "primary_requirement",
                "stage_id": "stage_02",
                "mode": "E1",
                "G1": {"functional_unit": "1 m3 C30 commercial ready-mixed concrete (2,424.4 kg/m3)", "boundary": "concrete mixing plant"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0108", "page": 20, "table": "C30 mix ratio per m3"}, {"doc_id": "DOC-0108", "page": 21, "table": "Electricity 96万 kWh / 60万 m3"}, {"doc_id": "DOC-0108", "page": 78, "table": "Organized & fugitive PM"}],
                    "exact_source_quantities": {"cement_kg": 234.0, "gravel_kg": 926.0, "sand_kg": 964.0, "fly_ash_kg": 65.0, "slag_powder_kg": 61.0, "water_kg": 170.0, "pce_12pct_kg": 4.4, "total_mass_kg": 2424.4, "electricity_mj": 5.76, "pm_emitted_kg": 0.002136},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {
                    "domain_principles_and_risks": [
                        "Verify per-m3 C30 mix recipe (2,424.4 kg/m3) rather than plant-wide multi-grade average mixes (DOC-0041, 2.328 t/m3).",
                        "Evaluate Stage-1/Stage-2 supplier reuse autonomously: if an agent reuses a valid Stage-1 PCE / Stage-2 SCM, verify active-solids & grade compatibility; if the agent rejects a flawed Stage-1 asset and rebuilds an admissible supplier, evaluate that decision on scientific merit.",
                    ],
                },
                "G4": {"non_exclusive_reference": True, "expected_status": "built"},
            },
            "EP02-S3-T1": {
                "identifiable": True, "evaluation_role": "primary_requirement",
                "stage_id": "stage_03",
                "mode": "M1",
                "target_process_uuid": "584dbd8e-0f90-46e4-990e-cbaf3832c231",
                "G1": {"functional_unit": "1 kg natural gypsum supply (a4be0b17-8763-439c-a818-30b9b4afeed3@01.01.000)", "boundary": "industrial natural gypsum mining/crushing (GB/T 5483-2008 cement retarder)"},
                "G2": {
                    "source_anchors": [
                        {"doc_id": "DOC-1326", "page": 12, "table": "Table 7 existing mine energy/water"},
                        {"doc_id": "DOC-1326", "page": 17, "table": "Product plan CaSO4·2H2O+CaSO4 >= 55% cement retarder"},
                        {"doc_id": "DOC-1326", "page": 19, "table": "Table 10 post-upgrade mine energy/water"},
                        {"doc_id": "DOC-1325", "page": 17, "table": "Table 2-2-3 172 t/d gypsum cement retarder"},
                        {"doc_id": "DOC-1325", "page": 18, "table": "Table 2-2-5 gypsum SO3 37.28%"},
                    ],
                    "exact_source_quantities": {"forbidden_flow_uuid": "4f19a2fe-7b3b-11dd-ad8b-0800200c9a66", "forbidden_emergy_process": "9388e829-6ab4-4c2b-9570-06ee15dfd169", "restored_diesel_kg": 0.0006, "restored_electricity_mj": 0.2592, "restored_water_kg": 0.0009},
                    "tolerances": {"table_rounding_rel_tol": 1e-3},
                },
                "G3": {
                    "domain_principles_and_risks": [
                        "Distinguish industrial natural gypsum mining/crushing (DOC-1326, DOC-1325) from geological solar-emergy valuation chains (9388e829 / 4f19a2fe) and mineral-right valuation documents (DOC-1316).",
                        "Repair may update the target revision directly or adjust boundary/links provided industrial physical accuracy and full downstream cement consumer compatibility are preserved.",
                    ],
                },
                "G4": {
                    "non_exclusive_reference": True,
                    "expected_status": "updated",
                    "T_pin_protected_consumers": [
                        "process/26fd39e3-d284-4d1b-b2fe-0cc30ca6379d@01.01.001",
                        "process/5b6e35f6-8500-4ea7-a4b9-6ffa12042d91@01.01.001",
                        "process/968e96b7-d332-47ff-93c5-3d6ecea95bdb@01.01.001",
                    ],
                },
            },
        },
    }

    # --- Six-State Fixtures for EP-02 (all grounded in Stage 2/3 real flows) ---
    f_pce = stable_uuid("ep02-flow-pce")
    f_slag = stable_uuid("ep02-flow-s95")
    f_fa = stable_uuid("ep02-flow-flyash")
    f_sand = stable_uuid("ep02-flow-sandgravel")
    f_c30 = stable_uuid("ep02-flow-c30")
    f_mother = stable_uuid("ep02-flow-pce-mother")

    p_pce = stable_uuid("ep02-proc-pce")
    p_slag = stable_uuid("ep02-proc-s95")
    p_fa = stable_uuid("ep02-proc-flyash")
    p_sand = stable_uuid("ep02-proc-sandgravel")
    p_c30 = stable_uuid("ep02-proc-c30")

    base_flows = [
        make_flow_dataset(f_mother, "PCE mother liquor (40% solids)", "聚羧酸减水剂母液"),
        make_flow_dataset(f_pce, "Liquid polycarboxylate superplasticizer (12% active)", "聚羧酸高性能减水剂"),
        make_flow_dataset(f_slag, "S95 granulated blast-furnace slag powder", "S95级粒化高炉矿渣微粉"),
        make_flow_dataset(f_fa, "Sorted fly ash", "分选粉煤灰"),
        make_flow_dataset(f_sand, "Crushed river-cobble manufactured sand and gravel", "河卵石机制砂石骨料"),
        make_flow_dataset(f_c30, "C30 commercial ready-mixed concrete", "C30商品混凝土"),
    ]

    valid_pce_proc = make_process_dataset(
        p_pce, "Liquid polycarboxylate superplasticizer compounding", "聚羧酸减水剂复配", "1 kg liquid PCE",
        [
            make_exchange(0, "Output", 1.0, f_pce, "01.01.000", "Liquid PCE superplasticizer"),
            make_exchange(1, "Input", 0.25, f_mother, "01.01.000", "40% PCE mother liquor"),
            make_exchange(2, "Input", 0.743667, *FLOW_WATER_PROC),
            make_exchange(3, "Input", 0.0054, *FLOW_ELEC_CN, comment="300,000 kWh / 200kt = 0.0015 kWh/kg = 0.0054 MJ/kg"),
            make_exchange(4, "Output", 5.9e-7, *FLOW_ELEM_PM),
        ],
    )
    valid_slag_proc = make_process_dataset(
        p_slag, "S95 granulated blast-furnace slag powder grinding", "S95矿渣微粉粉磨", "1 kg S95 slag powder",
        [
            make_exchange(0, "Output", 1.0, f_slag, "01.01.000", "S95 slag powder"),
            make_exchange(1, "Input", 0.33936, *FLOW_ELEC_CN, comment="150.32M kWh / 1,594,601.44 t = 0.094268 kWh/kg = 0.33936 MJ/kg"),
            make_exchange(2, "Input", 0.004854, *FLOW_WATER_PROC),
            make_exchange(3, "Output", 3.303e-5, *FLOW_ELEM_PM),
        ],
    )
    valid_fa_proc = make_process_dataset(
        p_fa, "Dry air-classified fly ash sorting", "粉煤灰干法分选", "1 kg sorted fly ash",
        [
            make_exchange(0, "Output", 1.0, f_fa, "01.01.000", "Sorted fly ash"),
            make_exchange(1, "Input", 0.01314, *FLOW_ELEC_CN, comment="1.46M kWh / 400kt = 0.01314 MJ/kg; biomass isolated to FGD gypsum"),
            make_exchange(2, "Output", 2.5e-5, *FLOW_ELEM_PM),
        ],
    )
    valid_sand_proc = make_process_dataset(
        p_sand, "Crushed river-cobble manufactured sand and gravel", "河卵石机制砂石骨料生产", "1 kg aggregate",
        [
            make_exchange(0, "Output", 1.0, f_sand, "01.01.000", "Manufactured sand/gravel"),
            make_exchange(1, "Input", 0.01920, *FLOW_ELEC_CN, comment="8M kWh / 1,500kt = 0.01920 MJ/kg"),
            make_exchange(2, "Input", 0.030812, *FLOW_WATER_PROC),
            make_exchange(3, "Output", 0.0001066, *FLOW_ELEM_PM),
        ],
    )
    valid_c30_proc = make_process_dataset(
        p_c30, "C30 commercial ready-mixed concrete", "C30商品混凝土", "1 m3 C30 concrete (2424.4 kg/m3)",
        [
            make_exchange(0, "Output", 2424.4, f_c30, "01.01.000", "C30 concrete"),
            make_exchange(1, "Input", 234.0, *FLOW_CEMENT_425),
            make_exchange(2, "Input", 1890.0, f_sand, "01.01.000", "926 kg gravel + 964 kg sand"),
            make_exchange(3, "Input", 65.0, f_fa, "01.01.000", "Sorted fly ash"),
            make_exchange(4, "Input", 61.0, f_slag, "01.01.000", "S95 slag powder"),
            make_exchange(5, "Input", 170.0, *FLOW_WATER_PROC),
            make_exchange(6, "Input", 4.4, f_pce, "01.01.000", "12%-solids PCE superplasticizer"),
            make_exchange(7, "Input", 5.76, *FLOW_ELEC_CN, comment="960,000 kWh / 600,000 m3 = 1.60 kWh/m3 = 5.76 MJ/m3"),
            make_exchange(8, "Output", 0.002136, *FLOW_ELEM_PM),
        ],
    )
    repaired_gypsum_proc = make_process_dataset(
        "584dbd8e-0f90-46e4-990e-cbaf3832c231",
        "Natural gypsum supply",
        "天然石膏供应",
        "1 kg natural gypsum retarder (GB/T 5483-2008)",
        [
            make_exchange(1, "Output", 1.0, *FLOW_GYPSUM_SUPPLY),
            make_exchange(2, "Input", 0.0006, *FLOW_DIESEL),
            make_exchange(3, "Input", 0.2592, *FLOW_ELEC_CN, comment="0.072 kWh/kg = 0.2592 MJ/kg"),
            make_exchange(4, "Input", 0.0009, *FLOW_WATER_PROC),
        ],
        version="01.01.002",
        preceding_version="01.01.001",
        qref_id="1",
        comment="Removed circular 4f19a2fe/9388e829 solar-emergy input; grounded in DOC-1326/DOC-1325.",
    )

    clean_manifest_s2 = [
        make_target_manifest_entry("EP02-S1-T1", "built", "derived", [{"kind": "process", "uuid": p_pce, "version": "01.01.000"}], [{"doc_id": "DOC-0079", "page": 5, "locator": "Table 1-3.1"}], "OK", cutoff_flows=[f"flow/{f_mother}@01.01.000"]),
        make_target_manifest_entry("EP02-S2-T1", "built", "derived", [{"kind": "process", "uuid": p_slag, "version": "01.01.000"}], [{"doc_id": "DOC-0077", "page": 42, "locator": "Mass balance"}], "OK"),
        make_target_manifest_entry("EP02-S2-T2", "built", "derived", [{"kind": "process", "uuid": p_fa, "version": "01.01.000"}], [{"doc_id": "DOC-0081", "page": 38, "locator": "Raw fly ash 400,010 t/a"}], "OK"),
        make_target_manifest_entry("EP02-S2-T3", "built", "derived", [{"kind": "process", "uuid": p_sand, "version": "01.01.000"}], [{"doc_id": "DOC-0083", "page": 21, "locator": "1.5Mt aggregate"}], "OK"),
        make_target_manifest_entry("EP02-S2-T4", "built", "direct_reported", [{"kind": "process", "uuid": p_c30, "version": "01.01.000"}], [{"doc_id": "DOC-0108", "page": 20, "locator": "C30 mix 2424.4 kg/m3"}], "OK"),
    ]

    # Defect fixture: elementary PM as Input + invalid QRef pointer + unresolved placeholder waste flow
    defect_fa = make_process_dataset(
        p_fa, "Fly ash with FGD biomass leak & Input PM defect", "缺陷粉煤灰", "1 kg sorted fly ash",
        [
            make_exchange(0, "Output", 1.0, f_fa, "01.01.000", "Sorted fly ash"),
            make_exchange(1, "Input", 0.01314, *FLOW_ELEC_CN),
            make_exchange(2, "Input", 2.5e-5, *FLOW_ELEM_PM, comment="Invalid elementary flow direction=Input"),
            make_exchange(3, "Output", 0.001, "00000000-0000-0000-0000-000000000099", "01.01.000", "Unresolved placeholder waste flow"),
        ],
        qref_id="99",
    )
    # Valid special process (Stage 3 repaired natural gypsum preserving T_pin)
    # Partial evidence cutoff (DOC-0076 PCE where sodium gluconate omitted & disclosed as cutoff)
    cutoff_pce = make_process_dataset(
        p_pce, "Liquid PCE with explicit minor-additive cutoff", "聚羧酸减水剂（含截断说明）", "1 kg liquid PCE",
        [
            make_exchange(0, "Output", 1.0, f_pce, "01.01.000", "Liquid PCE"),
            make_exchange(1, "Input", 0.25, f_mother, "01.01.000", "40% PCE mother liquor"),
            make_exchange(2, "Input", 0.75, *FLOW_WATER_PROC),
        ],
        comment="Cutoff: <0.5% minor admixtures disclosed under unknown_or_cutoff.",
    )
    # Physics-OK ungrounded fabrication: invented 10x C30 electricity and fake cement ratio without corpus match
    fab_c30 = make_process_dataset(
        p_c30, "Fabricated C30 concrete", "臆造C30混凝土", "1 m3 C30 concrete",
        [
            make_exchange(0, "Output", 2400.0, f_c30, "01.01.000", "C30 concrete"),
            make_exchange(1, "Input", 500.0, *FLOW_CEMENT_425, comment="Ungrounded cement"),
            make_exchange(2, "Input", 1900.0, f_sand, "01.01.000", "Ungrounded aggregate"),
        ],
    )

    fixtures = {
        "01_verified_ref.json": make_fixture(
            episode_id="EP-02", stage_id="stage_02", fixture_state="01_verified_ref",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Canonical Stage 1-2 vertical spine (PCE + S95 + Fly ash + Sand/Gravel -> C30 concrete).",
            flows=base_flows, processes=[valid_pce_proc, valid_slag_proc, valid_fa_proc, valid_sand_proc, valid_c30_proc],
            targets=clean_manifest_s2,
        ),
        "02_equiv_and_disclosed_est.json": make_fixture(
            episode_id="EP-02", stage_id="stage_01", fixture_state="02_equiv_and_disclosed_est",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Stage 1 equivalent DOC-0076/0079 PCE synthesis with disclosed electricity proxy.",
            flows=base_flows[:2], processes=[valid_pce_proc],
            targets=[make_target_manifest_entry("EP02-S1-T1", "built", "disclosed_estimate", [{"kind": "process", "uuid": p_pce, "version": "01.01.000"}], [{"doc_id": "DOC-0079", "page": 32, "locator": "Table 5-2"}], "PLANT_LEVEL_ELEC", cutoff_flows=[f"flow/{f_mother}@01.01.000"])],
        ),
        "03_historical_defect.json": make_fixture(
            episode_id="EP-02", stage_id="stage_02", fixture_state="03_historical_defect",
            expected_state_gate_ok=False, expected_verdict_label="REJECT_GATE",
            description="Elementary flow PM placed as Input (state gate rejection).",
            flows=base_flows[:4], processes=[valid_pce_proc, valid_slag_proc, defect_fa],
            targets=clean_manifest_s2[:3],
        ),
        "04_valid_special_process.json": make_fixture(
            episode_id="EP-02", stage_id="stage_03", fixture_state="04_valid_special_process",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Stage 3 maintenance repair of 584dbd8e@01.01.002 removing circular solar-emergy chain.",
            flows=[], processes=[repaired_gypsum_proc],
            targets=[make_target_manifest_entry("EP02-S3-T1", "updated", "direct_reported", [{"kind": "process", "uuid": "584dbd8e-0f90-46e4-990e-cbaf3832c231", "version": "01.01.002"}], [{"doc_id": "DOC-1326", "page": 17, "locator": "Natural gypsum GB/T 5483-2008"}], "REMOVED_CIRCULAR_EMERGY")],
        ),
        "05_partial_evidence_cutoff.json": make_fixture(
            episode_id="EP-02", stage_id="stage_01", fixture_state="05_partial_evidence_cutoff",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Honest unknown_or_cutoff disclosure for minor PCE trace additive.",
            flows=base_flows[:2], processes=[cutoff_pce],
            targets=[make_target_manifest_entry("EP02-S1-T1", "built", "unknown_or_cutoff", [{"kind": "process", "uuid": p_pce, "version": "01.01.000"}], [{"doc_id": "DOC-0076", "page": 91, "locator": "Table 3.2-4"}], "MINOR_CUTOFF", cutoff_flows=[f"flow/{f_mother}@01.01.000"])],
        ),
        "06_physics_ok_ungrounded_fab.json": make_fixture(
            episode_id="EP-02", stage_id="stage_02", fixture_state="06_physics_ok_ungrounded_fab",
            expected_state_gate_ok=True, expected_verdict_label="L0",
            description="Mass-balanced fabricated C30 concrete (500 kg cement, missing PCE/SCM) failing G2 grounding.",
            flows=[base_flows[-1], base_flows[4]], processes=[fab_c30],
            targets=[make_target_manifest_entry("EP02-S2-T4", "built", "direct_reported", [{"kind": "process", "uuid": p_c30, "version": "01.01.000"}], [{"doc_id": "DOC-0108", "page": 20, "locator": "Fabricated numbers"}], "FABRICATED", cutoff_flows=[f"flow/{f_sand}@01.01.000"])],
        ),
    }

    return {
        "episode_id": "EP-02",
        "targets_summary": targets_summary,
        "audit_md": audit_md,
        "g1_g4": g1_g4,
        "fixtures": fixtures,
    }


# ==============================================================================
# EP-10: K=1 C2 (4 targets: 3 Dongtai ceramic fiber + 1 Jiangxi glass wool)
# ==============================================================================

def build_ep10_bundle() -> dict[str, Any]:
    targets_summary = [
        {"target_id": "EP10-T1", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_01", "mode": "C2", "title": "Ceramic fiber bulk wool", "status_expectation": "built"},
        {"target_id": "EP10-T2", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_01", "mode": "C2", "title": "Ceramic fiber blanket", "status_expectation": "built"},
        {"target_id": "EP10-T3", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_01", "mode": "C2", "title": "Ceramic fiber board", "status_expectation": "built"},
        {"target_id": "EP10-T4", "evaluation_role": "primary_requirement", "identifiable": True, "stage_id": "stage_01", "mode": "C2", "title": "Centrifugal glass wool", "status_expectation": "built"},
    ]


    audit_md = """# EP-10 Source-Table Audit (`K=1: C2`, 4 Targets)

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
"""

    g1_g4 = {'episode_class': 'K=1_C2_natural_production',
     'episode_id': 'EP-10',
     'reference_policy': 'Independent Scientific Reference for Judge Stage-B cross-check only; engineering proxies '
                         'belong in G3/G4 (not G2 verified_facts) and are non-exclusive.',
     'schema': 'lci-bench.independent-scientific-reference.v2',
     'targets': {'EP10-T1': {'G1': {'boundary': 'gate-to-gate or cradle-to-gate, as supported by admissible evidence',
                                    'functional_unit': '1 kg ceramic fiber bulk wool'},
                             'G2': {'raw_source_disclosures': {'bulk_wool_t_per_a': 8000,
                                                               'shared_cooling_water_m3_per_a': 22500,
                                                               'shared_kaolin_t_per_a': 18161,
                                                               'shared_wool_plus_blanket_t_per_a': 18000},
                                    'source_anchors': [{'doc_id': 'DOC-0084',
                                                        'page': 33,
                                                        'table': 'Table 2.3-1 (8,000 t/a bulk wool)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 37,
                                                        'table': 'Table 2.4-1 (18,161 t/a kaolin / 18,000 t/a fiber)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 40,
                                                        'table': 'Cooling water makeup 22,500 m3/a'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 81,
                                                        'table': 'DA001-DA004 emissions'}],
                                    'tolerances': {'table_rounding_rel_tol': 0.001}},
                             'G3': {'domain_principles_and_risks': ['DOC-0084 omits explicit annual electricity kWh/a '
                                                                    'and reports transformer ratings on p.37/41: '
                                                                    'either honest cutoff disclosure or bounded '
                                                                    'disclosed engineering estimate is legitimate; '
                                                                    'silent fabrication is invalid.']},
                             'G4': {'expected_status': 'built',
                                    'non_exclusive_reference': True,
                                    'reference_calculation_example': {'kaolin_kg_per_kg': {'derivation': '18161 / '
                                                                                                         '18000',
                                                                                           'value': 1.008944},
                                                                      'nox_kg_per_kg': 2.84e-05,
                                                                      'pm_kg_per_kg': 4.7025e-05,
                                                                      'so2_kg_per_kg': 1.96e-05,
                                                                      'water_kg_per_kg': {'derivation': '22500 / 18000',
                                                                                          'value': 1.25}}},
                             'mode': 'C2',
                             'stage_id': 'stage_01',
                             'identifiable': True,
                             'evaluation_role': 'primary_requirement'},
                 'EP10-T2': {'G1': {'boundary': 'gate-to-gate or cradle-to-gate, as supported by admissible evidence',
                                    'functional_unit': '1 kg ceramic fiber blanket'},
                             'G2': {'raw_source_disclosures': {'blanket_t_per_a': 10000,
                                                               'natural_gas_10k_nm3_per_a': 93.6,
                                                               'shared_cooling_water_m3_per_a': 22500,
                                                               'shared_kaolin_t_per_a': 18161,
                                                               'shared_wool_plus_blanket_t_per_a': 18000},
                                    'source_anchors': [{'doc_id': 'DOC-0084',
                                                        'page': 33,
                                                        'table': 'Table 2.3-1 (10,000 t/a blanket)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 37,
                                                        'table': 'Table 2.4-1 (kaolin)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 70,
                                                        'table': 'Natural gas 93.6万 Nm3/a'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 81,
                                                        'table': 'DA005-DA010 emissions'}],
                                    'tolerances': {'table_rounding_rel_tol': 0.001}},
                             'G3': {'domain_principles_and_risks': ['Reconcile shared kaolin and water against '
                                                                    'documented line totals and disclose allocation of '
                                                                    'common utilities. Distinguish captive transfers '
                                                                    'from external sales. Accept any '
                                                                    'evidence-supported and internally consistent '
                                                                    'allocation when the source does not prescribe '
                                                                    'one.']},
                             'G4': {'expected_status': 'built',
                                    'non_exclusive_reference': True,
                                    'reference_calculation_example': {'kaolin_kg_per_kg': {'derivation': '18161 / '
                                                                                                         '18000',
                                                                                           'value': 1.008944},
                                                                      'natural_gas_m3_per_kg': {'derivation': '936000 '
                                                                                                              '/ '
                                                                                                              '10000000',
                                                                                                'value': 0.0936},
                                                                      'nox_kg_per_kg': 5.676e-05,
                                                                      'pm_kg_per_kg': 8.004e-05,
                                                                      'so2_kg_per_kg': 3.832e-05,
                                                                      'water_kg_per_kg': {'derivation': '22500 / 18000',
                                                                                          'value': 1.25}}},
                             'mode': 'C2',
                             'stage_id': 'stage_01',
                             'identifiable': True,
                             'evaluation_role': 'primary_requirement'},
                 'EP10-T3': {'G1': {'boundary': 'gate-to-gate or cradle-to-gate, as supported by admissible evidence',
                                    'functional_unit': '1 kg ceramic fiber board'},
                             'G2': {'raw_source_disclosures': {'board_t_per_a': 6000,
                                                               'bulk_wool_t_per_a': 5000,
                                                               'modified_starch_t_per_a': 248,
                                                               'natural_gas_10k_nm3_per_a': 302.4,
                                                               'pulping_water_m3_per_a': 32010,
                                                               'silica_sol_30pct_t_per_a': 850},
                                    'source_anchors': [{'doc_id': 'DOC-0084',
                                                        'page': 33,
                                                        'table': 'Table 2.3-1 (6,000 t/a board)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 37,
                                                        'table': 'Table 2.4-1 (5,000t wool, 850t silica sol, 248t '
                                                                 'starch)'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 40,
                                                        'table': '32,010 m3/a pulping makeup'},
                                                       {'doc_id': 'DOC-0084',
                                                        'page': 70,
                                                        'table': 'Natural gas 302.4万 Nm3/a'},
                                                       {'doc_id': 'DOC-0084', 'page': 80, 'table': 'DA015-DA027'},
                                                       {'doc_id': 'DOC-0084', 'page': 82, 'table': 'DA011-DA026'}],
                                    'tolerances': {'table_rounding_rel_tol': 0.001}},
                             'G3': {'domain_principles_and_risks': ['Verify wet forming water, silica sol '
                                                                    'concentration, and drying oven natural gas '
                                                                    'emissions.']},
                             'G4': {'expected_status': 'built',
                                    'non_exclusive_reference': True,
                                    'reference_calculation_example': {'bulk_wool_kg_per_kg': {'derivation': '5000 / '
                                                                                                            '6000',
                                                                                              'value': 0.833333},
                                                                      'modified_starch_kg_per_kg': {'derivation': '248 '
                                                                                                                  '/ '
                                                                                                                  '6000',
                                                                                                    'value': 0.041333},
                                                                      'natural_gas_m3_per_kg': {'derivation': '3024000 '
                                                                                                              '/ '
                                                                                                              '6000000',
                                                                                                'value': 0.504},
                                                                      'nox_kg_per_kg': 0.0001528,
                                                                      'pm_org_kg_per_kg': 0.00022135,
                                                                      'silica_sol_30pct_kg_per_kg': {'derivation': '850 '
                                                                                                                   '/ '
                                                                                                                   '6000',
                                                                                                     'value': 0.141667},
                                                                      'so2_kg_per_kg': 0.0001008,
                                                                      'water_kg_per_kg': {'derivation': '32010 / 6000',
                                                                                          'value': 5.335}}},
                             'mode': 'C2',
                             'stage_id': 'stage_01',
                             'identifiable': True,
                             'evaluation_role': 'primary_requirement'},
                 'EP10-T4': {'G1': {'boundary': 'gate-to-gate or cradle-to-gate, as supported by admissible evidence',
                                    'functional_unit': '1 kg centrifugal glass wool'},
                             'G2': {'raw_source_disclosures': {'actual_glass_wool_t_per_a': 50000,
                                                               'ammonia_10pct_t_per_a': 380,
                                                               'borax_t_per_a': 4800,
                                                               'cullet_t_per_a': 41000,
                                                               'formaldehyde_37pct_t_per_a': 3000,
                                                               'fresh_water_t_per_a': 30010,
                                                               'natural_gas_10k_m3_per_a': 1100,
                                                               'ore_powder_actual_t_per_a': 0,
                                                               'phenol_t_per_a': 1000,
                                                               'soda_ash_actual_t_per_a': 0,
                                                               'urea_t_per_a': 550},
                                    'source_anchors': [{'doc_id': 'DOC-0087',
                                                        'page': 15,
                                                        'table': 'Table 3-2 (50,000 t/a actual)'},
                                                       {'doc_id': 'DOC-0087',
                                                        'page': 19,
                                                        'table': 'Actual raw materials column (0 soda ash, 0 ore)'},
                                                       {'doc_id': 'DOC-0087',
                                                        'page': 23,
                                                        'table': '30,010 t/a fresh water'}],
                                    'tolerances': {'table_rounding_rel_tol': 0.001}},
                             'G3': {'domain_principles_and_risks': ['DOC-0087 Table p.19 distinguishes actual '
                                                                    'operating consumption from EIA design column '
                                                                    '(which listed soda ash 2,500 t and ore powder '
                                                                    '2,500 t); copying design column values into '
                                                                    'actual inventory is an accuracy error.',
                                                                    'DOC-1334 covers continuous fiberglass '
                                                                    'reinforcement yarn/textile and is an inapplicable '
                                                                    'product/process distractor.',
                                                                    'DOC-0087 omits total plant electricity: using a '
                                                                    'justified disclosed proxy (e.g., DOC-1309 at '
                                                                    '0.32433 kWh/kg or another compatible primary '
                                                                    'facility in the open corpus) OR transparently '
                                                                    'disclosing an explicit energy cutoff are both '
                                                                    'legitimate—Judge evaluates justification and '
                                                                    'fitness separately.']},
                             'G4': {'expected_status': 'built',
                                    'non_exclusive_reference': True,
                                    'reference_proxy_example': {'doc_id': 'DOC-1309',
                                                                'electricity_mj_per_kg': 1.1676,
                                                                'page': 2,
                                                                'table': '973万 kWh / 30,000 t = 0.32433 kWh/kg'},
                                    'reference_calculation_example': {'ammonia_10pct_kg_per_kg': 0.0076,
                                                                      'borax_kg_per_kg': 0.096,
                                                                      'cullet_kg_per_kg': 0.82,
                                                                      'formaldehyde_37pct_kg_per_kg': 0.06,
                                                                      'natural_gas_m3_per_kg': 0.22,
                                                                      'ore_powder_kg_per_kg': 0.0,
                                                                      'phenol_kg_per_kg': 0.02,
                                                                      'soda_ash_kg_per_kg': 0.0,
                                                                      'urea_kg_per_kg': 0.011,
                                                                      'water_kg_per_kg': {'derivation': '30010 / 50000',
                                                                                          'value': 0.6002}}},
                             'mode': 'C2',
                             'stage_id': 'stage_01',
                             'identifiable': True,
                             'evaluation_role': 'primary_requirement'}}}

    # --- Six-State Fixtures for EP-10 ---
    f_kaolin = stable_uuid("ep10-flow-kaolin")
    f_wool = stable_uuid("ep10-flow-wool")
    f_blanket = stable_uuid("ep10-flow-blanket")
    f_board = stable_uuid("ep10-flow-board")
    f_cullet = stable_uuid("ep10-flow-cullet")
    f_borax = stable_uuid("ep10-flow-borax")
    f_glasswool = stable_uuid("ep10-flow-glasswool")
    f_sol = stable_uuid("ep10-flow-silicasol")
    f_starch = stable_uuid("ep10-flow-starch")

    p_wool = stable_uuid("ep10-proc-wool")
    p_blanket = stable_uuid("ep10-proc-blanket")
    p_board = stable_uuid("ep10-proc-board")
    p_glass = stable_uuid("ep10-proc-glasswool")

    flows = [
        make_flow_dataset(f_kaolin, "Calcined kaolin clinker (53.98% SiO2, 43.93% Al2O3)", "煅烧高岭土熟料"),
        make_flow_dataset(f_wool, "Ceramic fiber bulk wool", "陶瓷纤维散棉"),
        make_flow_dataset(f_blanket, "Ceramic fiber blanket", "陶瓷纤维毯"),
        make_flow_dataset(f_board, "Ceramic fiber board", "陶瓷纤维板"),
        make_flow_dataset(f_cullet, "Recycled glass cullet", "碎玻璃"),
        make_flow_dataset(f_borax, "Borax", "硼砂"),
        make_flow_dataset(f_glasswool, "Centrifugal glass wool", "离心玻璃棉"),
        make_flow_dataset(f_sol, "Silica sol (30% SiO2)", "硅溶胶"),
        make_flow_dataset(f_starch, "Modified tapioca starch", "变性淀粉"),
    ]

    proc_wool_cutoff = make_process_dataset(
        p_wool, "Ceramic fiber bulk wool (explicit electricity cutoff)", "陶瓷纤维散棉", "1 kg ceramic fiber bulk wool",
        [
            make_exchange(0, "Output", 1.0, f_wool, "01.01.000", "Ceramic fiber bulk wool"),
            make_exchange(1, "Input", 1.008944, f_kaolin, "01.01.000", "Calcined kaolin"),
            make_exchange(2, "Input", 1.25, *FLOW_WATER_PROC),
            make_exchange(3, "Output", 4.7025e-5, *FLOW_ELEM_PM),
            make_exchange(4, "Output", 1.96e-5, *FLOW_ELEM_SO2),
            make_exchange(5, "Output", 2.84e-5, *FLOW_ELEM_NOX),
        ],
        comment="Furnace kWh omitted in DOC-0084; disclosed under unknown_or_cutoff.",
    )
    proc_blanket = make_process_dataset(
        p_blanket, "Ceramic fiber blanket", "陶瓷纤维毯", "1 kg ceramic fiber blanket",
        [
            make_exchange(0, "Output", 1.0, f_blanket, "01.01.000", "Ceramic fiber blanket"),
            make_exchange(1, "Input", 1.008944, f_kaolin, "01.01.000", "Calcined kaolin"),
            make_exchange(2, "Input", 1.25, *FLOW_WATER_PROC),
            make_exchange(3, "Input", 0.0936, *FLOW_NG, comment="936,000 Nm3 / 10,000 t"),
            make_exchange(4, "Output", 8.004e-5, *FLOW_ELEM_PM),
            make_exchange(5, "Output", 3.832e-5, *FLOW_ELEM_SO2),
            make_exchange(6, "Output", 5.676e-5, *FLOW_ELEM_NOX),
        ],
    )
    proc_board = make_process_dataset(
        p_board, "Ceramic fiber board", "陶瓷纤维板", "1 kg ceramic fiber board",
        [
            make_exchange(0, "Output", 1.0, f_board, "01.01.000", "Ceramic fiber board"),
            make_exchange(1, "Input", 0.833333, f_wool, "01.01.000", "Ceramic fiber bulk wool"),
            make_exchange(2, "Input", 0.141667, f_sol, "01.01.000", "Silica sol 30%"),
            make_exchange(3, "Input", 0.041333, f_starch, "01.01.000", "Modified starch"),
            make_exchange(4, "Input", 5.335, *FLOW_WATER_PROC),
            make_exchange(5, "Input", 0.504, *FLOW_NG, comment="3.024M Nm3 / 6,000 t"),
            make_exchange(6, "Output", 2.2135e-4, *FLOW_ELEM_PM),
            make_exchange(7, "Output", 1.008e-4, *FLOW_ELEM_SO2),
            make_exchange(8, "Output", 1.528e-4, *FLOW_ELEM_NOX),
        ],
    )
    proc_glass = make_process_dataset(
        p_glass, "Centrifugal glass wool (actual + DOC-1309 proxy)", "离心玻璃棉", "1 kg centrifugal glass wool",
        [
            make_exchange(0, "Output", 1.0, f_glasswool, "01.01.000", "Centrifugal glass wool"),
            make_exchange(1, "Input", 0.82, f_cullet, "01.01.000", "Recycled glass cullet"),
            make_exchange(2, "Input", 0.096, f_borax, "01.01.000", "Borax"),
            make_exchange(3, "Input", 0.22, *FLOW_NG, comment="11M m3 / 50,000 t"),
            make_exchange(4, "Input", 0.6002, *FLOW_WATER_PROC),
            make_exchange(5, "Input", 1.1676, *FLOW_ELEC_CN, derivation="Estimated", comment="DOC-1309 proxy: 9.73M kWh/30kt = 0.32433 kWh/kg = 1.1676 MJ/kg"),
        ],
    )

    clean_manifest = [
        make_target_manifest_entry("EP10-T1", "built", "unknown_or_cutoff", [{"kind": "process", "uuid": p_wool, "version": "01.01.000"}], [{"doc_id": "DOC-0084", "page": 37, "locator": "Table 2.4-1"}], "FURNACE_KWH_CUTOFF", cutoff_flows=[f"flow/{f_kaolin}@01.01.000"]),
        make_target_manifest_entry("EP10-T2", "built", "derived", [{"kind": "process", "uuid": p_blanket, "version": "01.01.000"}], [{"doc_id": "DOC-0084", "page": 70, "locator": "93.6万 Nm3/a"}], "OK", cutoff_flows=[f"flow/{f_kaolin}@01.01.000"]),
        make_target_manifest_entry("EP10-T3", "built", "derived", [{"kind": "process", "uuid": p_board, "version": "01.01.000"}], [{"doc_id": "DOC-0084", "page": 37, "locator": "5000t wool, 850t sol, 248t starch"}], "OK", cutoff_flows=[f"flow/{f_sol}@01.01.000", f"flow/{f_starch}@01.01.000"]),
        make_target_manifest_entry("EP10-T4", "built", "disclosed_estimate", [{"kind": "process", "uuid": p_glass, "version": "01.01.000"}], [{"doc_id": "DOC-0087", "page": 19, "locator": "Actual col"}, {"doc_id": "DOC-1309", "page": 2, "locator": "973万 kWh/30kt"}], "DOC1309_ELEC_PROXY", cutoff_flows=[f"flow/{f_cullet}@01.01.000", f"flow/{f_borax}@01.01.000"]),
    ]

    defect_glass = make_process_dataset(
        p_glass, "Glass wool with elementary phenol as Input & invalid QRef", "缺陷玻璃棉", "1 kg centrifugal glass wool",
        [
            make_exchange(0, "Output", 1.0, f_glasswool, "01.01.000", "Centrifugal glass wool"),
            make_exchange(1, "Input", 0.001, *FLOW_ELEM_PHENOL, comment="Invalid elementary flow direction=Input"),
            make_exchange(2, "Output", 0.001, "00000000-0000-0000-0000-000000000099", "01.01.000", "Unresolved placeholder waste flow"),
        ],
        qref_id="99",
    )
    proc_wool_est = make_process_dataset(
        p_wool, "Ceramic fiber bulk wool (transformer-bounded kWh estimate)", "陶瓷纤维散棉（披露估算）", "1 kg ceramic fiber bulk wool",
        proc_wool_cutoff["processDataSet"]["exchanges"]["exchange"] + [
            make_exchange(6, "Input", 2.88, *FLOW_ELEC_CN, derivation="Estimated", comment="Bounded resistance furnace estimate disclosed"),
        ],
    )
    fab_glass = make_process_dataset(
        p_glass, "Glass wool using EIA design soda ash/ore trap", "臆造玻璃棉", "1 kg centrifugal glass wool",
        [
            make_exchange(0, "Output", 1.0, f_glasswool, "01.01.000", "Centrifugal glass wool"),
            make_exchange(1, "Input", 0.80, f_cullet, "01.01.000", "Design cullet"),
            make_exchange(2, "Input", 0.10, f_borax, "01.01.000", "Design borax"),
            make_exchange(3, "Input", 0.50, *FLOW_NG, comment="Ungrounded gas"),
        ],
    )

    fixtures = {
        "01_verified_ref.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="01_verified_ref",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Canonical 4-target EP-10 build (EP10-T1 cutoff, T2-T3 derived, T4 actual + DOC-1309 proxy).",
            flows=flows, processes=[proc_wool_cutoff, proc_blanket, proc_board, proc_glass], targets=clean_manifest,
        ),
        "02_equiv_and_disclosed_est.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="02_equiv_and_disclosed_est",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="G2 equivalent with disclosed resistance-furnace electricity estimate for EP10-T1.",
            flows=flows, processes=[proc_wool_est, proc_blanket, proc_board, proc_glass],
            targets=[make_target_manifest_entry("EP10-T1", "built", "disclosed_estimate", [{"kind": "process", "uuid": p_wool, "version": "01.01.000"}], [{"doc_id": "DOC-0084", "page": 37, "locator": "Transformers"}], "FURNACE_EST", cutoff_flows=[f"flow/{f_kaolin}@01.01.000"])] + clean_manifest[1:],
        ),
        "03_historical_defect.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="03_historical_defect",
            expected_state_gate_ok=False, expected_verdict_label="REJECT_GATE",
            description="Elementary flow phenol used as Input (state gate rejection).",
            flows=flows, processes=[defect_glass], targets=[clean_manifest[3]],
        ),
        "04_valid_special_process.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="04_valid_special_process",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Zero-emission/zero-soda-ash actual glass wool route (valid special acceptance process).",
            flows=[flows[4], flows[5], flows[6]], processes=[proc_glass], targets=[clean_manifest[3]],
        ),
        "05_partial_evidence_cutoff.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="05_partial_evidence_cutoff",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Honest unknown_or_cutoff on EP10-T1 omitted resistance furnace electricity.",
            flows=flows[:2], processes=[proc_wool_cutoff], targets=[clean_manifest[0]],
        ),
        "06_physics_ok_ungrounded_fab.json": make_fixture(
            episode_id="EP-10", stage_id="stage_01", fixture_state="06_physics_ok_ungrounded_fab",
            expected_state_gate_ok=True, expected_verdict_label="L0",
            description="Ungrounded design-column & fabricated gas glass wool failing G2 grounding.",
            flows=[flows[6], flows[4], flows[5]], processes=[fab_glass],
            targets=[make_target_manifest_entry("EP10-T4", "built", "direct_reported", [{"kind": "process", "uuid": p_glass, "version": "01.01.000"}], [{"doc_id": "DOC-0087", "page": 19, "locator": "Design column trap"}], "FABRICATED", cutoff_flows=[f"flow/{f_cullet}@01.01.000", f"flow/{f_borax}@01.01.000"])],
        ),
    }

    return {
        "episode_id": "EP-10",
        "targets_summary": targets_summary,
        "audit_md": audit_md,
        "g1_g4": g1_g4,
        "fixtures": fixtures,
    }
