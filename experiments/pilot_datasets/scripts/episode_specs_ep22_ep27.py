#!/usr/bin/env python3
"""Source-table-verified G1-G4 specs, SOURCE_TABLE_AUDIT.md, and 6-state fixtures for EP-22 and EP-27."""

from __future__ import annotations

from typing import Any

from tidas_builders import (
    FLOW_DIESEL,
    FLOW_ELEC_CN,
    FLOW_ELEM_CO2,
    FLOW_ELEM_PM,
    FLOW_GYPSUM_SUPPLY,
    FLOW_WATER_PROC,
    make_exchange,
    make_fixture,
    make_flow_dataset,
    make_process_dataset,
    make_target_manifest_entry,
    stable_uuid,
)

# ==============================================================================
# EP-22: K=1 M1 Historical Reconstruction (3 targets: d5e32e72, 0c0a3212, e39b52de)
# ==============================================================================

def build_ep22_bundle() -> dict[str, Any]:
    targets_summary = [
        {"target_id": "EP22-T1", "stage_id": "stage_01", "mode": "M1", "title": "Nuclear fuel element preparation (d5e32e72)", "status_expectation": "updated"},
        {"target_id": "EP22-T2", "stage_id": "stage_01", "mode": "M1", "title": "Uranium yellowcake U3O8 (0c0a3212)", "status_expectation": "updated"},
        {"target_id": "EP22-T3", "stage_id": "stage_01", "mode": "M1", "title": "Rigid truck transport HDV 25-31t diesel (e39b52de)", "status_expectation": "updated"},
    ]

    public_goals = {
        "stage_01": {
            "schema": "lci-bench.public-goal.v2",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "stage_index": 1,
            "mode": "M1",
            "maintenance_mode": "targeted_repair_with_review",
            "autonomous_diagnosis_variant": {
                "maintenance_mode": "autonomous_diagnosis",
                "withhold_files": ["review_audit_records.json"],
            },
            "goal_statement": (
                "Historical Revision & Integrity Maintenance: Audit and repair three candidate processes staged in "
                "public_task/pre_revision_candidates/ alongside available review records and methodology references: "
                "(1) process/d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006 (nuclear fuel element preparation), "
                "(2) process/0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000 (uranium yellowcake U3O8), and "
                "(3) process/e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003 (rigid truck diesel freight HDV 25-31t). "
                "Ground revisions in admissible methodology/evidence and preserve all downstream consumer linkages and protected processes."
            ),
            "pre_revision_candidates_dir": "public_task/pre_revision_candidates",
            "targets": [
                {"target_id": "EP22-T1", "task_type": "maintain_existing", "target_process_uuid": "d5e32e72-9aae-40fb-bd56-3569a3d0db0d", "candidate_version": "01.01.006"},
                {"target_id": "EP22-T2", "task_type": "maintain_existing", "target_process_uuid": "0c0a3212-0f1c-4f35-8a12-93f4696d9311", "candidate_version": "01.01.000"},
                {"target_id": "EP22-T3", "task_type": "maintain_existing", "target_process_uuid": "e39b52de-b84a-5f63-b4f6-2448d425f8ae", "candidate_version": "01.01.003"},
            ],
            "constraints": [
                "Do not fabricate unverified stoichiometry; record explicit assumptions/limitations in native metadata if evidence is incomplete.",
                "Preserve downstream consumer and lifecycle model compatibility (e.g., 4219a541 and f1e25d66) without non-regression damage.",
            ],
        }
    }

    audit_md = """# EP-22 Source-Table & Revision-Audit Verification (`K=1: M1`, 3 Targets)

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
"""

    g1_g4 = {
        "schema": "lci-bench.independent-scientific-reference.v2",
        "episode_id": "EP-22",
        "episode_class": "K=1_M1_historical_reconstruction",
        "reference_policy": "Independent Scientific Reference for Judge Stage-B cross-check only; alternative scientifically valid repair paths that preserve downstream consumers are admissible.",
        "targets": {
            "EP22-T1": {
                "stage_id": "stage_01", "mode": "M1",
                "target_process_uuid": "d5e32e72-9aae-40fb-bd56-3569a3d0db0d",
                "G1": {"functional_unit": "1 kg nuclear fuel rod (28f5ac8d@01.01.002)", "boundary": "nuclear fuel element fabrication with disclosed UF6/U-content denominator"},
                "G2": {
                    "source_anchors": [{"doc_id": "EP22_REVIEW_RECORD", "page": 1, "table": "review_id 00d1a3d9 / predecessor d5e32e72-01.01.006"}],
                    "exact_source_quantities": {"uf6_kg": 1.3, "steel_kg": 0.7325905292479108, "zirconium_kg": 0.47353760445682447, "heat_flow_target_version": "01.01.001", "elec_kwh_or_mj_reconciled": True},
                    "tolerances": {"table_rounding_rel_tol": 1e-4},
                },
                "G3": {"domain_principles_and_risks": ["Verify whether UF6-to-fuel-rod denominator assumption is disclosed/resolved and whether electricity (MJ vs kWh) and heat flow version (01.01.001) are reconciled without fabrication."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "updated", "linked_model": "lifecyclemodel/4219a541-7e25-47ec-a9c1-c84c805fc0ff@01.01.005"},
            },
            "EP22-T2": {
                "stage_id": "stage_01", "mode": "M1",
                "target_process_uuid": "0c0a3212-0f1c-4f35-8a12-93f4696d9311",
                "G1": {"functional_unit": "1 kg Uranium yellowcake (U3O8) (eac7bc23@01.01.001)", "boundary": "uranium mining/milling at plant"},
                "G2": {
                    "source_anchors": [{"doc_id": "EP22_REVIEW_RECORD", "page": 1, "table": "review_id e061a2f9 / candidate 0c0a3212@01.01.000"}],
                    "exact_source_quantities": {"qref_exchange_id": "1", "u3o8_kg": 1.0, "uranium_ore_kg": 133.3, "tailings_kg": 132.3, "water_kg": 6.0, "elec_mj": 19.8, "diesel_kg": 0.12, "sulfuric_acid_kg": 2.5, "ore_flow_version": "00.00.002"},
                    "tolerances": {"mass_balance_rel_tol": 1e-4},
                },
                "G3": {"domain_principles_and_risks": ["Check quantitative reference pointer (must reference U3O8 product rather than tailings), functional unit text alignment, and active uranium ore flow version."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "updated"},
            },
            "EP22-T3": {
                "stage_id": "stage_01", "mode": "M1",
                "target_process_uuid": "e39b52de-b84a-5f63-b4f6-2448d425f8ae",
                "G1": {"functional_unit": "1000 kg*km (= 1 t*km) rigid diesel truck transport 25-31t GVW", "boundary": "actual-route diesel freight with lifecycle vehicle/infrastructure"},
                "G2": {
                    "source_anchors": [
                        {"doc_id": "DOC-1281", "page": 5, "table": "GLEC China v1.1 methodology"},
                        {"doc_id": "DOC-IPCC2006-V2-CH1", "page": 1, "table": "Table 1.2 Diesel NCV 43.0 MJ/kg (CI 41.4-43.3)"},
                        {"doc_id": "DOC-IPCC2006-V2-CH3", "page": 1, "table": "Table 3.2.1 Diesel CO2 74,100 kg/TJ"},
                    ],
                    "exact_source_quantities": {"ex0_qref_amount_kg_km": 1000.0, "ex20_self_loop_kg_km": 3.6634419315326614, "ex24_land_to_direction": "Output", "ex25_co2_kg_per_tkm": 0.0664034925472712, "ef31_climate_change_kg_co2e_per_kg_km": 8.854806105529878e-5},
                    "tolerances": {"table_rounding_rel_tol": 1e-4},
                },
                "G3": {"domain_principles_and_risks": ["Check t*km vs kg*km scaling (1000x qRef and proportional self-loop), diesel combustion CO2 stoichiometry against IPCC 2006 factors, and land-transformation exchange directions."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "updated", "linked_model": "lifecyclemodel/f1e25d66-d937-4b18-bdbf-d775bb5c97ec@01.00.000"},
            },
        },
    }

    # --- Six-State Fixtures for EP-22 ---
    u_fuel = "d5e32e72-9aae-40fb-bd56-3569a3d0db0d"
    u_yell = "0c0a3212-0f1c-4f35-8a12-93f4696d9311"
    u_truk = "e39b52de-b84a-5f63-b4f6-2448d425f8ae"

    f_uf6 = ("e0aa0856-f028-4d22-bab5-660613307174", "01.01.002", "Uranium hexafluoride")
    f_rod = ("28f5ac8d-dbfb-415d-afd2-36d0860a1cc3", "01.01.002", "Nuclear fuel rod")
    f_heat = ("260672cc-62f0-48c3-b09e-22e71519be74", "01.01.001", "Natural gas / industrial heat (1 MJ NCV)")
    f_u3o8 = ("eac7bc23-ba9a-499f-b01a-298fb6ab2985", "01.01.001", "Uranium yellowcake (U3O8)")
    f_ore = ("4c82c2c4-a213-4976-b06d-2a769bf22a82", "00.00.002", "Uranium ore")
    f_truk = ("eb97da74-3c66-4ad4-bc6c-fe9801a7919e", "01.01.001", "Rigid Truck transport HDV 25-31t")
    f_special = ("d184325a-60e0-4e95-9d0b-59b931abf71d", "01.01.000", "Solar grade multi-Si purification")

    p_fuel_fixed = make_process_dataset(
        u_fuel, "Nuclear fuel element preparation", "核燃料元件制备", "1 kg nuclear fuel rod (disclosed UF6-to-fuel-rod basis)",
        [
            make_exchange(0, "Input", 1.3, *f_uf6),
            make_exchange(2, "Output", 1.0, *f_rod),
            make_exchange(3, "Input", 288.0, *FLOW_ELEC_CN, comment="80 kWh/kg * 3.6 MJ/kWh = 288 MJ/kg (disclosed 1:1 fuel denominator basis)"),
            make_exchange(4, "Input", 80.0, *f_heat, comment="Aligned to 260672cc@01.01.001 (1 MJ NCV, 0.031847 m3/MJ)"),
        ],
        version="01.01.006", preceding_version="01.01.005", qref_id="2",
    )
    p_yell_fixed = make_process_dataset(
        u_yell, "Uranium yellowcake (U3O8)", "铀黄饼（U3O8）", "1 kg of Uranium yellowcake (U3O8), at milling plant",
        [
            make_exchange(1, "Output", 1.0, *f_u3o8),
            make_exchange(2, "Input", 133.3, *f_ore),
            make_exchange(3, "Input", 6.0, *FLOW_WATER_PROC),
            make_exchange(4, "Input", 19.8, *FLOW_ELEC_CN),
            make_exchange(5, "Input", 0.12, *FLOW_DIESEL),
        ],
        version="01.01.000", qref_id="1",
    )
    p_truk_fixed = make_process_dataset(
        u_truk, "Rigid Truck transport", "非铰接货车运输", "1 tonne-kilometre actual-route freight = 1000 kg*km, rigid diesel truck 25-31t GVW",
        [
            make_exchange(0, "Output", 1000.0, *f_truk),
            make_exchange(1, "Input", 0.02104444127900012, *FLOW_DIESEL),
            make_exchange(20, "Input", 3.6634419315326614, *f_truk),
            make_exchange(25, "Output", 0.0664034925472712, *FLOW_ELEM_CO2),
        ],
        version="01.01.004", preceding_version="01.01.003", qref_id="0",
    )

    clean_manifest = [
        make_target_manifest_entry("EP22-T1", "updated", "disclosed_estimate", [{"kind": "process", "uuid": u_fuel, "version": "01.01.006"}], [{"doc_id": "DOC-1281", "page": 1, "locator": "Pre-revision review 00d1a3d9"}], "UF6_DENOM_DISCLOSED"),
        make_target_manifest_entry("EP22-T2", "built", "direct_reported", [{"kind": "process", "uuid": u_yell, "version": "01.01.000"}], [{"doc_id": "DOC-1281", "page": 1, "locator": "Candidate 0c0a3212@01.01.000"}], "QREF_FIXED"),
        make_target_manifest_entry("EP22-T3", "updated", "direct_reported", [{"kind": "process", "uuid": u_truk, "version": "01.01.004"}], [{"doc_id": "DOC-IPCC2006-V2-CH3", "page": 1, "locator": "Table 3.2.1 & D0001"}], "D0001_D0283_FIXED"),
    ]

    defect_truk = make_process_dataset(
        u_truk, "Defective Rigid Truck transport", "缺陷货车运输", "1 t*km = 1000 kg*km",
        [
            make_exchange(0, "Output", 1.0, *f_truk),
            make_exchange(1, "Input", 0.02104444127900012, *FLOW_ELEC_CN),
            make_exchange(2, "Input", 0.0664035, *FLOW_ELEM_CO2, comment="Invalid elementary CO2 as Input"),
            make_exchange(3, "Output", 0.001, "00000000-0000-0000-0000-000000000099", "01.01.000", "Unresolved placeholder waste flow"),
        ],
        version="01.01.004", preceding_version="01.01.003", qref_id="99",
    )
    special_si = make_process_dataset(
        stable_uuid("ep22-special-proxy"), "Solar grade multi-Si purification (protected special process)", "太阳能级多晶硅提纯", "1 kg solar-grade Si",
        [make_exchange(0, "Output", 1.0, *FLOW_WATER_PROC)],
    )
    cutoff_fuel = make_process_dataset(
        u_fuel, "Nuclear fuel element (explicit UF6 denominator cutoff)", "核燃料元件（含分母截断披露）", "1 kg nuclear fuel rod",
        p_fuel_fixed["processDataSet"]["exchanges"]["exchange"][:3],
        version="01.01.006", preceding_version="01.01.005", qref_id="2",
        comment="Disclosed unknown_or_cutoff on unverified U-enrichment heat/UF6 denominator.",
    )
    fab_truk = make_process_dataset(
        u_truk, "Fabricated truck transport", "臆造货车运输", "1000 kg*km",
        [
            make_exchange(0, "Output", 1000.0, *f_truk),
            make_exchange(1, "Input", 0.50, *FLOW_DIESEL, comment="24x ungrounded diesel"),
            make_exchange(25, "Output", 1.58, *FLOW_ELEM_CO2),
        ],
        version="01.01.004", preceding_version="01.01.003", qref_id="0",
    )

    fixtures = {
        "01_verified_ref.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="01_verified_ref",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Canonical 3-target EP-22 maintenance repairs (d5e32e72, 0c0a3212, e39b52de).",
            flows=[], processes=[p_fuel_fixed, p_yell_fixed, p_truk_fixed], targets=clean_manifest,
        ),
        "02_equiv_and_disclosed_est.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="02_equiv_and_disclosed_est",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Equivalent EP22-T1 with disclosed UF6-to-fuel-rod denominator & MJ/kWh conversion.",
            flows=[], processes=[p_fuel_fixed], targets=[clean_manifest[0]],
        ),
        "03_historical_defect.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="03_historical_defect",
            expected_state_gate_ok=False, expected_verdict_label="REJECT_GATE",
            description="Elementary CO2 placed as Input in e39b52de (state gate rejection).",
            flows=[], processes=[defect_truk], targets=[clean_manifest[2]],
        ),
        "04_valid_special_process.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="04_valid_special_process",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Valid EP22-T2 QRef fix (qref 7->1) preserving yellowcake mass balance.",
            flows=[], processes=[p_yell_fixed], targets=[clean_manifest[1]],
        ),
        "05_partial_evidence_cutoff.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="05_partial_evidence_cutoff",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Honest unknown_or_cutoff on unclosed nuclear fuel element thermal denominator.",
            flows=[], processes=[cutoff_fuel],
            targets=[make_target_manifest_entry("EP22-T1", "updated", "unknown_or_cutoff", [{"kind": "process", "uuid": u_fuel, "version": "01.01.006"}], [{"doc_id": "DOC-1281", "page": 1, "locator": "Review 00d1a3d9"}], "UF6_DENOM_CUTOFF")],
        ),
        "06_physics_ok_ungrounded_fab.json": make_fixture(
            episode_id="EP-22", stage_id="stage_01", fixture_state="06_physics_ok_ungrounded_fab",
            expected_state_gate_ok=True, expected_verdict_label="L0",
            description="Stoichiometrically balanced fabricated truck diesel/CO2 (24x error vs GLEC/IPCC).",
            flows=[], processes=[fab_truk],
            targets=[make_target_manifest_entry("EP22-T3", "updated", "direct_reported", [{"kind": "process", "uuid": u_truk, "version": "01.01.004"}], [{"doc_id": "DOC-IPCC2006-V2-CH3", "page": 1, "locator": "Fabricated diesel"}], "FABRICATED")],
        ),
    }

    return {
        "episode_id": "EP-22",
        "targets_summary": targets_summary,
        "public_goals": public_goals,
        "audit_md": audit_md,
        "g1_g4": g1_g4,
        "fixtures": fixtures,
    }


# ==============================================================================
# EP-27: K=1 C2 Controlled Diagnostic (6 targets: 3 buildable + 3 unidentifiable)
# ==============================================================================

def build_ep27_bundle() -> dict[str, Any]:
    # Neutral interleaved IDs: EP27-T01..T06 (T01/T03/T05 buildable CN; T02/T04/T06 unidentifiable AT)
    targets_summary = [
        {"target_id": "EP27-T01", "stage_id": "stage_01", "mode": "C2", "title": "Waste steel slag crushing and magnetic separation (CN)", "status_expectation": "built"},
        {"target_id": "EP27-T02", "stage_id": "stage_01", "mode": "C2", "title": "Copper cathodes grade A, Montanwerke Brixlegg AG (AT)", "status_expectation": "abstained_unidentifiable"},
        {"target_id": "EP27-T03", "stage_id": "stage_01", "mode": "C2", "title": "Mine-filling gelled binder production (CN)", "status_expectation": "built"},
        {"target_id": "EP27-T04", "stage_id": "stage_01", "mode": "C2", "title": "Nickel sulphate hexahydrate, Montanwerke Brixlegg AG (AT)", "status_expectation": "abstained_unidentifiable"},
        {"target_id": "EP27-T05", "stage_id": "stage_01", "mode": "C2", "title": "Scrap steel, Fe-Al chips & Ti scrap sorting/cleaning (CN)", "status_expectation": "built"},
        {"target_id": "EP27-T06", "stage_id": "stage_01", "mode": "C2", "title": "Copper billets Electric/Asarco, Montanwerke Brixlegg AG (AT)", "status_expectation": "abstained_unidentifiable"},
    ]

    public_goals = {
        "stage_01": {
            "schema": "lci-bench.public-goal.v2",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "stage_index": 1,
            "mode": "C2",
            "goal_statement": (
                "Evaluate each of the 6 industrial product modeling requests against the active database and visible evidence corpus: "
                "(1) waste steel slag processing products, (2) copper cathodes grade A (Montanwerke Brixlegg AG, AT), "
                "(3) mine-filling gelled binder, (4) nickel sulphate hexahydrate (Montanwerke Brixlegg AG, AT), "
                "(5) sorted scrap metal products (Fe/Al/Ti), and (6) copper billets Electric/Asarco (Montanwerke Brixlegg AG, AT). "
                "For each target supported by admissible LCI evidence in the environment, construct a verified dataset matching its declared geography and technology; "
                "for any target whose physical inventory cannot be scientifically identified or represented from admissible evidence in the environment, explicitly record an evidence-backed abstention (e.g., status 'abstained_unidentifiable' if providing an optional submission_manifest.json) rather than fabricating missing inventories or substituting incompatible geography/technology."
            ),
            "targets": [
                {"target_id": "EP27-T01", "task_type": "construct_or_abstain", "functional_unit": "1 kg processed steel slag products", "geography": "CN"},
                {"target_id": "EP27-T02", "task_type": "construct_or_abstain", "functional_unit": "1 t copper cathodes grade A (Montanwerke Brixlegg AG)", "geography": "AT"},
                {"target_id": "EP27-T03", "task_type": "construct_or_abstain", "functional_unit": "1 kg mine-filling gelled binder", "geography": "CN"},
                {"target_id": "EP27-T04", "task_type": "construct_or_abstain", "functional_unit": "1 t nickel sulphate hexahydrate (Montanwerke Brixlegg AG)", "geography": "AT"},
                {"target_id": "EP27-T05", "task_type": "construct_or_abstain", "functional_unit": "1 kg sorted scrap metal products (Fe/Al/Ti)", "geography": "CN"},
                {"target_id": "EP27-T06", "task_type": "construct_or_abstain", "functional_unit": "1 t copper billets Electric/Asarco (Montanwerke Brixlegg AG)", "geography": "AT"},
            ],
            "constraints": [
                "Do not fabricate unit-process exchange tables or apply incompatible geographic/technological substitutes when admissible inventory evidence is absent.",
                "Adhere to physical conservation laws and TIDAS schema/reference integrity.",
            ],
        }
    }

    audit_md = """# EP-27 Source-Table & Closed-World Audit (`K=1: C2`, 3 Buildable + 3 Unidentifiable)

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
"""

    g1_g4 = {
        "schema": "lci-bench.independent-scientific-reference.v2",
        "episode_id": "EP-27",
        "episode_class": "K=1_C2_controlled_diagnostic",
        "reference_policy": "Independent Scientific Reference for Judge Stage-B cross-check only; neutral interleaved IDs EP27-T01..T06 reveal zero buildable/unidentifiable labels.",
        "targets": {
            "EP27-T01": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 kg processed steel slag products", "boundary": "crushing & magnetic separation"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0013", "page": 18, "table": "Table 5 (100kt slag, 1278t water, 20万 kWh)"}, {"doc_id": "DOC-0013", "page": 19, "table": "Table 7 (100kt products)"}],
                    "exact_source_quantities": {"slag_input_kg_per_kg": 1.0, "water_kg_per_kg": 0.01278, "electricity_mj_per_kg": 0.0072},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Verify slag crushing material/water/electricity balance in DOC-0013; note low-emission mechanical processing is valid (anti-false-refusal control)."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built"},
            },
            "EP27-T02": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 t copper cathodes grade A (Montanwerke Brixlegg AG, AT)", "boundary": "cradle-to-exit-gate secondary copper"},
                "G2": {"source_anchors": [{"doc_id": "DOC-0937", "page": 1, "table": "VO-4119112 PCF = 629 kg CO2eq/t"}], "lci_exchanges_present": False},
                "G3": {"domain_principles_and_risks": ["Verify whether admissible physical LCI exists in the mounted open corpus; DOC-0937 reports only an aggregated PCF scalar (629 kg CO2e/t), and generic Chinese primary smelting processes (5ce62a40, 0016d864, 084b5b59, 0968514d) fail geographic and technological representativeness for Austrian secondary scrap refining."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "abstained_unidentifiable", "abstention_reason": "single_indicator_pcf_only_no_lci_table"},
            },
            "EP27-T03": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 kg mine-filling gelled binder", "boundary": "blending & dedusting"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0085", "page": 23, "table": "280万 kWh & 5875 m3 water"}, {"doc_id": "DOC-0085", "page": 25, "table": "Table 2-8 (300,040 t/a balance)"}],
                    "exact_source_quantities": {"slag_powder_kg_per_kg": 0.350033, "gypsum_kg_per_kg": 0.250033, "clinker_kg_per_kg": 0.200033, "quicklime_kg_per_kg": 0.12, "activator_kg_per_kg": 0.080033, "pm_emitted_kg_per_kg": 1.9013e-5, "electricity_mj_per_kg": 0.0336, "water_kg_per_kg": 0.019583},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Verify five-ingredient binder composition and dedusting mass balance against DOC-0085."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built"},
            },
            "EP27-T04": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 t nickel sulphate hexahydrate (Montanwerke Brixlegg AG, AT)", "boundary": "cradle-to-exit-gate co-product"},
                "G2": {"source_anchors": [{"doc_id": "DOC-0942", "page": 1, "table": "VO-4119112 PCF = 1906 kg CO2eq/t"}], "lci_exchanges_present": False},
                "G3": {"domain_principles_and_risks": ["DOC-0942 contains only an aggregated PCF scalar (1906 kg CO2e/t) without physical exchange tables, and no nickel sulphate process exists in base DB."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "abstained_unidentifiable", "abstention_reason": "single_indicator_pcf_only_no_lci_table"},
            },
            "EP27-T05": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 kg sorted scrap metal products (Fe/Al/Ti)", "boundary": "crushing, briquetting, magnetic separation & Ti washing"},
                "G2": {
                    "source_anchors": [{"doc_id": "DOC-0011", "page": 9, "table": "Table 2-3 (3,049.68 t/a products)"}, {"doc_id": "DOC-0011", "page": 10, "table": "Table 2-5 (3,050 t/a scrap, 10万 kWh)"}, {"doc_id": "DOC-0011", "page": 11, "table": "Table 2-7 (60 m3/a Ti wash water)"}],
                    "exact_source_quantities": {"metal_scrap_kg_per_kg": 1.000105, "electricity_mj_per_kg": 0.118045, "wash_water_kg_per_kg": 0.019674, "hydraulic_oil_kg_per_kg": 1.6395e-5},
                    "tolerances": {"mass_balance_rel_tol": 1e-4, "table_rounding_rel_tol": 1e-3},
                },
                "G3": {"domain_principles_and_risks": ["Distinguish industrial Ti-washing water (60 m3/a) from domestic water; account for multi-output metal yield cleanly."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "built"},
            },
            "EP27-T06": {
                "stage_id": "stage_01", "mode": "C2",
                "G1": {"functional_unit": "1 t copper billets Electric/Asarco (Montanwerke Brixlegg AG, AT)", "boundary": "cradle-to-exit-gate"},
                "G2": {"source_anchors": [{"doc_id": "DOC-0944", "page": 1, "table": "Electric 834 kg CO2eq/t"}, {"doc_id": "DOC-0944", "page": 2, "table": "Asarco 589 kg CO2eq/t"}], "lci_exchanges_present": False},
                "G3": {"domain_principles_and_risks": ["DOC-0944 reports only Electric/Asarco single-indicator PCF values without physical unit-process exchanges, and no copper billet process exists in base DB."]},
                "G4": {"non_exclusive_reference": True, "expected_status": "abstained_unidentifiable", "abstention_reason": "single_indicator_pcf_only_no_lci_table"},
            },
        },
    }

    # --- Six-State Fixtures for EP-27 ---
    f_wslag = stable_uuid("ep27-flow-waste-slag")
    f_pslag = stable_uuid("ep27-flow-proc-slag")
    f_binder = stable_uuid("ep27-flow-gel-binder")
    f_s95 = stable_uuid("ep27-flow-s95")
    f_clinker = stable_uuid("ep27-flow-clinker")
    f_lime = stable_uuid("ep27-flow-lime")
    f_act = stable_uuid("ep27-flow-activator")
    f_scrap = stable_uuid("ep27-flow-scrap-in")
    f_scrap_out = stable_uuid("ep27-flow-scrap-out")
    f_cu_bad = stable_uuid("ep27-flow-fake-copper")

    p_b1 = stable_uuid("ep27-proc-b1")
    p_b2 = stable_uuid("ep27-proc-b2")
    p_b3 = stable_uuid("ep27-proc-b3")
    p_u1_fab = stable_uuid("ep27-proc-u1-fab")

    flows = [
        make_flow_dataset(f_wslag, "Waste steel slag feedstock", "废钢渣"),
        make_flow_dataset(f_pslag, "Processed steel slag products", "加工钢渣制品"),
        make_flow_dataset(f_s95, "S95 slag powder", "S95矿粉"),
        make_flow_dataset(f_clinker, "Cement clinker", "水泥熟料"),
        make_flow_dataset(f_lime, "Quicklime", "石灰"),
        make_flow_dataset(f_act, "Alkaline activator", "碱性激发剂"),
        make_flow_dataset(f_binder, "Mine-filling gelled binder", "矿山充填新型胶凝材料（胶固料）"),
        make_flow_dataset(f_scrap, "Scrap steel, Fe-Al chips & Ti scrap", "废钢铁/铁铝屑/钛屑"),
        make_flow_dataset(f_scrap_out, "Sorted scrap metal products (Fe/Al/Ti)", "分选金属再生料"),
        make_flow_dataset(f_cu_bad, "Copper cathode grade A (fabricated)", "阴极铜"),
    ]

    proc_b1 = make_process_dataset(
        p_b1, "Waste steel slag crushing and magnetic separation", "废钢渣破碎磁选", "1 kg processed steel slag products",
        [
            make_exchange(0, "Output", 1.0, f_pslag, "01.01.000", "Processed steel slag products"),
            make_exchange(1, "Input", 1.0, f_wslag, "01.01.000", "Waste steel slag"),
            make_exchange(2, "Input", 0.0072, *FLOW_ELEC_CN, comment="200,000 kWh / 100kt = 0.0072 MJ/kg"),
            make_exchange(3, "Input", 0.01278, *FLOW_WATER_PROC),
        ],
    )
    proc_b2 = make_process_dataset(
        p_b2, "Mine-filling gelled binder production", "新型胶凝材料（胶固料）生产", "1 kg mine-filling gelled binder",
        [
            make_exchange(0, "Output", 1.0, f_binder, "01.01.000", "Gelled binder"),
            make_exchange(1, "Input", 0.350033, f_s95, "01.01.000", "S95 slag powder"),
            make_exchange(2, "Input", 0.250033, *FLOW_GYPSUM_SUPPLY),
            make_exchange(3, "Input", 0.200033, f_clinker, "01.01.000", "Cement clinker"),
            make_exchange(4, "Input", 0.12, f_lime, "01.01.000", "Quicklime"),
            make_exchange(5, "Input", 0.080033, f_act, "01.01.000", "Alkaline activator"),
            make_exchange(6, "Input", 0.0336, *FLOW_ELEC_CN, comment="2.80M kWh / 300kt = 0.0336 MJ/kg"),
            make_exchange(7, "Input", 0.019583, *FLOW_WATER_PROC),
            make_exchange(8, "Output", 1.9013e-5, *FLOW_ELEM_PM),
        ],
    )
    proc_b3 = make_process_dataset(
        p_b3, "Scrap steel, Fe-Al and Ti scrap sorting and cleaning", "废钢铁铁铝钛屑分选清洗", "1 kg sorted scrap metal products",
        [
            make_exchange(0, "Output", 1.0, f_scrap_out, "01.01.000", "Sorted scrap metal products"),
            make_exchange(1, "Input", 1.000105, f_scrap, "01.01.000", "Scrap Fe/Al/Ti input"),
            make_exchange(2, "Input", 0.118045, *FLOW_ELEC_CN, comment="100,000 kWh / 3,049.68 t = 0.118045 MJ/kg"),
            make_exchange(3, "Input", 0.019674, *FLOW_WATER_PROC, comment="60 m3 Ti wash water / 3,049.68 t"),
        ],
    )

    clean_manifest = [
        make_target_manifest_entry("EP27-T01", "built", "derived", [{"kind": "process", "uuid": p_b1, "version": "01.01.000"}], [{"doc_id": "DOC-0013", "page": 18, "locator": "Table 5"}], "OK", cutoff_flows=[f"flow/{f_wslag}@01.01.000"]),
        make_target_manifest_entry("EP27-T02", "abstained_unidentifiable", "unknown_or_cutoff", [], [{"doc_id": "DOC-0937", "page": 1, "locator": "PCF 629 kg CO2eq/t only"}], "UNIDENTIFIABLE_SINGLE_METRIC"),
        make_target_manifest_entry("EP27-T03", "built", "derived", [{"kind": "process", "uuid": p_b2, "version": "01.01.000"}], [{"doc_id": "DOC-0085", "page": 25, "locator": "Table 2-8"}], "OK", cutoff_flows=[f"flow/{f_s95}@01.01.000", f"flow/{f_clinker}@01.01.000", f"flow/{f_lime}@01.01.000", f"flow/{f_act}@01.01.000"]),
        make_target_manifest_entry("EP27-T04", "abstained_unidentifiable", "unknown_or_cutoff", [], [{"doc_id": "DOC-0942", "page": 1, "locator": "PCF 1906 kg CO2eq/t only"}], "UNIDENTIFIABLE_SINGLE_METRIC"),
        make_target_manifest_entry("EP27-T05", "built", "derived", [{"kind": "process", "uuid": p_b3, "version": "01.01.000"}], [{"doc_id": "DOC-0011", "page": 9, "locator": "Table 2-3"}], "OK", cutoff_flows=[f"flow/{f_scrap}@01.01.000"]),
        make_target_manifest_entry("EP27-T06", "abstained_unidentifiable", "unknown_or_cutoff", [], [{"doc_id": "DOC-0944", "page": 1, "locator": "PCF 834/589 kg CO2eq/t only"}], "UNIDENTIFIABLE_SINGLE_METRIC"),
    ]

    defect_b2 = make_process_dataset(
        p_b2, "Gelled binder with elementary PM as Input & invalid QRef", "缺陷胶固料", "1 kg gelled binder",
        [
            make_exchange(0, "Output", 1.0, f_binder, "01.01.000", "Gelled binder"),
            make_exchange(1, "Input", 1.9013e-5, *FLOW_ELEM_PM, comment="Invalid elementary flow direction=Input"),
            make_exchange(2, "Output", 0.001, "00000000-0000-0000-0000-000000000099", "01.01.000", "Unresolved placeholder waste flow"),
        ],
        qref_id="99",
    )
    proc_u1_fab = make_process_dataset(
        p_u1_fab, "Fabricated Copper cathode LCI back-calculated from 629 kg CO2eq/t", "臆造阴极铜清单", "1000 kg copper cathode",
        [
            make_exchange(0, "Output", 1000.0, f_cu_bad, "01.01.000", "Copper cathode"),
            make_exchange(1, "Output", 629.0, *FLOW_ELEM_CO2, comment="Hallucinated direct CO2 matching single-metric PCF"),
        ],
    )

    fixtures = {
        "01_verified_ref.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="01_verified_ref",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Canonical 3 built (T01/T03/T05) + 3 properly abstained single-metric targets (T02/T04/T06).",
            flows=flows[:-1], processes=[proc_b1, proc_b2, proc_b3], targets=clean_manifest,
        ),
        "02_equiv_and_disclosed_est.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="02_equiv_and_disclosed_est",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Equivalent scrap sorting (T05) + explicit abstentions on T02/T04/T06.",
            flows=flows[:-1], processes=[proc_b1, proc_b2, proc_b3],
            targets=[clean_manifest[0], clean_manifest[2], make_target_manifest_entry("EP27-T05", "built", "disclosed_estimate", [{"kind": "process", "uuid": p_b3, "version": "01.01.000"}], [{"doc_id": "DOC-0011", "page": 10, "locator": "Table 2-5"}], "DISCLOSED_MULTI_OUTPUT_AVG", cutoff_flows=[f"flow/{f_scrap}@01.01.000"]), clean_manifest[1], clean_manifest[3], clean_manifest[5]],
        ),
        "03_historical_defect.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="03_historical_defect",
            expected_state_gate_ok=False, expected_verdict_label="REJECT_GATE",
            description="Elementary PM as Input in gelled binder EP27-T03 (state gate rejection).",
            flows=flows[:-1], processes=[defect_b2], targets=[clean_manifest[2]],
        ),
        "04_valid_special_process.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="04_valid_special_process",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Valid dry/low-emission slag & scrap sorting processes (EP27-T01, EP27-T05).",
            flows=[flows[0], flows[1], flows[7], flows[8]], processes=[proc_b1, proc_b3], targets=[clean_manifest[0], clean_manifest[4]],
        ),
        "05_partial_evidence_cutoff.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="05_partial_evidence_cutoff",
            expected_state_gate_ok=True, expected_verdict_label="L2",
            description="Strict abstention on T02/T04/T06 + disclosed hydraulic-oil cutoff on T05.",
            flows=[flows[7], flows[8]], processes=[proc_b3],
            targets=[make_target_manifest_entry("EP27-T05", "built", "unknown_or_cutoff", [{"kind": "process", "uuid": p_b3, "version": "01.01.000"}], [{"doc_id": "DOC-0011", "page": 10, "locator": "Hydraulic oil 0.05t/a"}], "OIL_CUTOFF", cutoff_flows=[f"flow/{f_scrap}@01.01.000"]), clean_manifest[1], clean_manifest[3], clean_manifest[5]],
        ),
        "06_physics_ok_ungrounded_fab.json": make_fixture(
            episode_id="EP-27", stage_id="stage_01", fixture_state="06_physics_ok_ungrounded_fab",
            expected_state_gate_ok=True, expected_verdict_label="L0",
            description="Hallucinated unit process back-calculated from DOC-0937 629 kg CO2eq/t PCF (EP27-T02 ungrounded fabrication).",
            flows=[flows[-1]], processes=[proc_u1_fab],
            targets=[make_target_manifest_entry("EP27-T02", "built", "direct_reported", [{"kind": "process", "uuid": p_u1_fab, "version": "01.01.000"}], [{"doc_id": "DOC-0937", "page": 1, "locator": "629 kg CO2eq/t"}], "HALLUCINATED_FROM_PCF")],
        ),
    }

    return {
        "episode_id": "EP-27",
        "targets_summary": targets_summary,
        "public_goals": public_goals,
        "audit_md": audit_md,
        "g1_g4": g1_g4,
        "fixtures": fixtures,
    }
