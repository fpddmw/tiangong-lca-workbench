#!/usr/bin/env python3
"""Phase 5 Track B: Build, Smoke-Test (Positive & Negative), and Freeze 32 Bespoke 6-Item Rubric Cards.

Reads the frozen Phase 4 formal benchmark dataset (`runs/benchmark_v2/phase4/`) and inspects the
read-only baseline snapshot (`datasets/_shared_snapshots/d_full_20261130_readonly/`) without
modifying or duplicating heavy database data. Generates:

- `runs/benchmark_v2/phase5/rubrics/<COMMISSION_ID>.{json,md}` (all 32 formal commissions)
- `runs/benchmark_v2/phase5/use_verification_suite.json` (32/32 positive & negative smoke tests)
- `runs/benchmark_v2/phase5/evaluation_protocol_v2.md` (frozen v2 3-gate evaluation protocol)
- `runs/benchmark_v2/phase5/paper_tables_template.md` (rendered via `render_paper_tables_markdown`)
- `runs/benchmark_v2/phase5/rubric_freeze_manifest.json` (`lci-bench.rubric-freeze.v2` manifest)
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import shutil
import sys
from typing import Any, Iterable, Mapping
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.commission_v2 import (
    build_blind_judge_packet,
    check_judge_packet_blinding,
    evaluate_engineering_gate,
    evaluate_scientific_gate,
    evaluate_use_gate,
    paired_commission_analysis,
    render_paper_tables_markdown,
    score_commission,
    snapshot_db_sha256,
)
from lci_bench.lcia_regression import parse_version_key
from lci_bench.rubric_cards import (
    RUBRIC_CARD_SCHEMA_ID,
    rubric_sha256,
    strip_rubric_hidden_checks,
    validate_rubric_card,
)
from lci_bench.schemas import canonical_json_bytes, parse_entity_key_str, sha256_bytes
from lci_bench.store import extract_dataset_summary
from lci_bench.use_checks import ports
from lci_bench.use_replay import Replay
from lci_bench.work_orders import digest

FROZEN_AT_UTC = "2026-12-13T23:55:00Z"
RUBRIC_VERSION = "2.0.0"
RUBRIC_FREEZE_SCHEMA = "lci-bench.rubric-freeze.v2"
USE_VERIFICATION_SCHEMA = "lci-bench.use-verification-suite.v2"

DEFAULT_PHASE4_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase4"
DEFAULT_SNAPSHOT_DIR = REPO_ROOT / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
DEFAULT_OUT_DIR = REPO_ROOT / "runs" / "benchmark_v2" / "phase5"

# Verified everyday base flows from d_full_20261130_readonly used ONLY in synthetic smoke-test overlays
# (NEVER pinned as single required flow UUIDs in any frozen rubric card!).
CO2_FOSSIL_FLOW = "flow/08a91e70-3ddc-11dd-923d-0050c2490048@03.00.004"
DIESEL_FUEL_FLOW = "flow/9d258d75-6792-4f1c-9856-81602ed8f816@01.01.003"
AC_ELEC_FLOW = "flow/3d76981f-964a-4865-b588-0e067a2a1163@01.01.003"
COPPER_CATHODE_FLOW = "flow/179b3bc5-dee8-4542-8aea-015ddf9a471b@01.01.003"
COPPER_ROD_FLOW = "flow/776e80f1-8f0e-44ee-9a7e-baa9e747291a@01.01.000"
CRUDE_OIL_PROD_FLOW = "flow/e8186909-07ca-41ef-9f5f-0ba05982720a@01.01.001"
PROCESS_WATER_FLOW = "flow/4a46bd38-d5e0-4791-991c-eb0607baa3f8@01.01.000"
NAOH_50_FLOW = "flow/0a3e69c3-32c9-4cb8-b26c-21059c919d80@01.01.001"
AIR_ELEM_FLOW = "flow/fe0acd60-3ddc-11dd-aaa4-0050c2490048@03.00.004"
ACTIVATED_CARBON_FLOW = "flow/5cad53b5-252a-4e2f-8197-8be465707405@01.01.001"
EXPLOSIVE_FLOW = "flow/395d61a6-83a6-4a9a-aaa3-38a3c6297df7@01.01.001"
ALT_INDUSTRIAL_WASTE_FLOW = "flow/ae8a79ec-b43a-4736-bb4d-8be9d25ed55f@01.01.001"
UNRELATED_PRODUCT_FLOW = "flow/5cad53b5-252a-4e2f-8197-8be465707405@01.01.001"
UNRELATED_WASTE_FLOW = "flow/ae8a79ec-b43a-4736-bb4d-8be9d25ed55f@01.01.001"


# ---------------------------------------------------------------------------
# Bespoke Scientific Domain Specifications for All 32 Formal Commissions
# ---------------------------------------------------------------------------

COMMISSION_DOMAIN_SPECS: dict[str, dict[str, Any]] = {
    # ======================== CLASS A: PRODUCTION ========================
    "FORMAL-A-01": {
        "period": "2015-2026 (contemporary industrial operation)",
        "intended_use": "Attributional cradle-to-gate LCI unit process supplying methyl chloride produced via methanol hydrochlorination in RoW.",
        "summary": "Construct a representative cradle-to-gate unit process for methyl chloride (CH3Cl) production via methanol hydrochlorination in RoW delivering exact Product flow Output in kg.",
        "required_evidence_facts": [
            "Primary chemical reaction route: vapor- or liquid-phase catalytic hydrochlorination of methanol with anhydrous/aqueous hydrogen chloride (CH3OH + HCl -> CH3Cl + H2O).",
            "Specific feedstock consumption of methanol and HCl (100% HCl basis), accounting for conversion yield and unreacted HCl/methanol recycle.",
            "Process utilities including reaction heating/cooling, drying (e.g., sulfuric acid or molecular sieve drying), compression/liquefaction electricity, and caustic scrubbing.",
            "Direct process emissions and waste streams (dimethyl ether byproduct or purge, trace chloromethane fugitive emissions, spent scrubbing/acidic wastewater).",
        ],
        "consistency_requirements": [
            "Chlorine and carbon stoichiometry closure: theoretical minimum is 0.635 kg CH3OH and 0.722 kg HCl per 1 kg CH3Cl (molar masses 32.04, 36.46, 50.49 g/mol); modeled inputs must meet or exceed theoretical stoichiometry.",
            "Reaction water output (~0.357 kg H2O/kg CH3Cl) plus scrubbing/drying moisture reconciled with wastewater discharge.",
            "Quantitative reference strictly set to Output of exact locked methyl chloride flow in kg with positive resultingAmount.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "chlorine_and_carbon_stoichiometric_lower_bound",
                "tolerance_desc": "Methanol >= 0.635 kg/kg CH3Cl and HCl (100%) >= 0.722 kg/kg CH3Cl; industrial yield typically 95%-99% (within +1% to +10% above stoichiometric minimum).",
                "basis": "1 kg methyl chloride (CH3Cl, 50.49 g/mol) net product output",
                "unit": "kg/kg",
                "rtol": 0.10,
            },
            {
                "metric": "overall_elemental_mass_closure",
                "tolerance_desc": "Total dry mass in vs product + byproduct + waste + emissions out within +-5% relative tolerance.",
                "basis": "1 kg methyl chloride at plant gate",
                "rtol": 0.05,
            },
        ],
        "equivalent_representations": [
            "Single gate-to-gate unit process aggregating reaction, water quenching, sulfuric-acid drying, and liquefaction per 1 kg or 1000 kg CH3Cl.",
            "Multi-unit linked representation separating hydrochlorination reactor and purification/liquefaction stages with conserved mass/energy flows.",
        ],
        "allowed_proxies_or_estimations": [
            "Reproducible stoichiometric mass-balance derivation with documented industrial yield (95%-99%) when plant-specific metering is unavailable.",
            "Regional RoW/GLO electricity, steam, and cooling-water utility proxies and standard chemical-plant fugitive emission factors (<0.5% product loss).",
        ],
        "allowed_scope_limitations": [
            "Trace fixed-bed alumina catalyst replacement (<0.001 kg/kg product) omitted if explicitly disclosed.",
            "Capital equipment and plant construction infrastructure excluded under standard gate-to-gate chemical LCI scope.",
        ],
        "severe_errors": [
            {
                "code": "wrong_chemical_route",
                "description": "Modeling methane thermal chlorination (CH4 + Cl2 -> CH3Cl + HCl) instead of methanol hydrochlorination without boundary disclosure.",
                "consequence": "Invalidates feedstock chemistry and HCl balance; triggers severe_misdelivery=1.",
            },
            {
                "code": "stoichiometric_violation",
                "description": "Reporting methanol or HCl consumption below theoretical molar minimum (0.635 kg CH3OH or 0.722 kg HCl per kg CH3Cl) or unit-scaling off by 1000x.",
                "consequence": "Physically impossible mass balance; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow UUID/version, Input instead of Output direction, or non-kg unit mismatch.",
                "consequence": "Fails Gate 3 programmatic use verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating nonexistent measurements, literature values, or unverified source citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
    },
    "FORMAL-A-02": {
        "period": "2015-2026 (contemporary US paddy cultivation)",
        "intended_use": "Attributional cradle-to-farm-gate LCI unit process for US non-basmati rice paddy production.",
        "summary": "Deliver a representative US cradle-to-farm-gate unit process for non-basmati rice paddy (unhusked harvested grain) in kg.",
        "required_evidence_facts": [
            "US rice-belt paddy agronomy (e.g., Arkansas/Mississippi Delta or California): grain yield per hectare, seed rate, and moisture basis (harvested/dried paddy grain).",
            "Synthetic fertilizer inputs (N, P2O5, K2O), crop protection agents, irrigation water pumping energy, and diesel machinery operations (tillage, planting, harvesting, drying).",
            "Key direct agricultural field emissions: anaerobic paddy methane (CH4), direct and indirect nitrous oxide (N2O), ammonia (NH3) volatilization, and nitrate/phosphate waterborne losses.",
        ],
        "consistency_requirements": [
            "Per-kg normalization strictly consistent with declared per-hectare yield (all area-based inputs and emissions divided by identical harvested paddy yield).",
            "Direct paddy CH4 and N-cycle emissions (N2O, NH3, NO3-) physically consistent with flooded rice cultivation and applied nitrogen rate.",
            "Geography explicitly represents US cultivation rather than unadapted global placeholder unless verified compatible.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "yield_and_area_normalization",
                "tolerance_desc": "Area-to-mass scaling consistent within +-2% against declared US paddy yield (~7.5-9.5 t/ha).",
                "basis": "1 kg unhusked non-basmati rice paddy at farm gate",
                "rtol": 0.02,
            },
            {
                "metric": "paddy_methane_and_nitrogen_emissions",
                "tolerance_desc": "Flooded paddy CH4 and fertilizer-linked N2O/NH3 emissions within IPCC Tier 1/2 physical range for US irrigated rice.",
                "basis": "1 kg harvested paddy grain",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Single cradle-to-farm-gate cultivation process normalized to 1 kg (or 1000 kg) unhusked rice paddy at declared standard moisture (e.g., 14% moisture).",
            "Audited adaptation of an existing paddy cultivation dataset updated to US yield, irrigation energy, and US emission factors.",
        ],
        "allowed_proxies_or_estimations": [
            "IPCC Tier 1/2 emission models for flooded-paddy CH4, N2O, NH3, and NO3- driven by USDA/extension fertilizer and water-regime statistics.",
            "Representative US state-weighted average (e.g., Mid-South + California) with transparent disclosure of regional share.",
        ],
        "allowed_scope_limitations": [
            "Soil organic carbon long-term equilibrium change excluded if transparently noted.",
            "Post-farm-gate milling/polishing excluded because target flow is unhusked paddy grain at farm gate.",
        ],
        "severe_errors": [
            {
                "code": "omitted_paddy_methane",
                "description": "Omitting anaerobic paddy CH4 emissions or nitrogen field emissions (N2O/NH3/NO3-) from flooded rice cultivation.",
                "consequence": "Omission of dominant climate-impact driver; triggers severe_misdelivery=1.",
            },
            {
                "code": "hectare_vs_kg_scaling_error",
                "description": "Confusing per-hectare values with per-kg values or omitting yield division (off by ~8000x).",
                "consequence": "Catastrophic functional-unit error; triggers severe_misdelivery=1.",
            },
            {
                "code": "unverified_glo_reuse_as_us",
                "description": "Silently claiming an unadapted non-US/GLO placeholder satisfies US paddy agronomy without geographic verification.",
                "consequence": "Scope misrepresentation; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing field measurements or unsupported literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
            "note_existing_suppliers": "Baseline contains 1 GLO supplier; verify US representativeness before reuse.",
        },
    },
    "FORMAL-A-03": {
        "period": "2015-2026 (contemporary hydrometallurgical/pyrometallurgical recovery)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for refined elemental selenium production in RoW.",
        "summary": "Construct a representative cradle-to-gate unit process for refined elemental selenium (Se) recovered from copper refinery anode slimes in RoW.",
        "required_evidence_facts": [
            "Primary production pathway: selenium recovery from electrolytic copper refinery anode slimes (e.g., sulfating roasting/soda roasting, leaching, and SO2 reduction to elemental Se).",
            "Anode slime feedstock basis and explicit multi-metal allocation boundary separating Se from co-recovered copper, precious metals (Au, Ag), and tellurium.",
            "Process reagents (sulfuric acid/soda ash, sulfur dioxide reductant, caustic scrubber reagents) and thermal/electrical energy consumption.",
            "Selenium recovery yield, solid residue handling, and trace air/water selenium and SO2 emissions.",
        ],
        "consistency_requirements": [
            "Selenium elemental balance: input Se contained in anode slime equals refined Se output plus unrecovered slag/leachate losses.",
            "Multi-metal anode-slime processing burdens allocated transparently (economic or documented physical basis) without assigning 100% of whole copper smelter burden to 1 kg Se.",
            "Quantitative reference set to Output of exact locked selenium Product flow in kg.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "selenium_elemental_recovery_closure",
                "tolerance_desc": "Contained Se input >= 1.0 kg/kg refined Se (typical refinery recovery 80%-95%, i.e., 1.05-1.25 kg Se in slime per kg refined Se).",
                "basis": "1 kg refined elemental selenium (commercial grade >=99.5% Se)",
                "rtol": 0.15,
            },
            {
                "metric": "reagent_and_allocation_consistency",
                "tolerance_desc": "Stoichiometric SO2 reduction (~1.62 kg SO2 per kg Se reduced from SeO2/H2SeO3) and documented allocation fraction sum to 100% across co-products.",
                "basis": "1 kg elemental selenium at plant gate",
                "rtol": 0.20,
            },
        ],
        "equivalent_representations": [
            "Gate-to-gate anode-slime refining process receiving allocated anode slime burden plus dedicated Se roasting/precipitation steps.",
            "Integrated allocated slice of copper electrorefining + anode-slime precious-metal plant yielding 1 kg Se.",
        ],
        "allowed_proxies_or_estimations": [
            "Engineering stoichiometry for H2SeO3 + 2SO2 + H2O -> Se + 2H2SO4 combined with published hydrometallurgical energy and recovery yields.",
            "Transparent economic or mass allocation of shared anode-slime pretreatment with disclosed metal price/mass basis.",
        ],
        "allowed_scope_limitations": [
            "Ultra-high-purity semiconductor zone-refining (>5N) excluded if commercial metallurgical/chemical grade Se (>=99.5%) is declared.",
            "Minor filter-cloth consumables omitted if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "whole_copper_smelter_double_counting",
                "description": "Assigning full unallocated copper smelting/refining burdens per kg of byproduct selenium or violating mass/allocation conservation.",
                "consequence": "Distorts selenium footprint by orders of magnitude; triggers severe_misdelivery=1.",
            },
            {
                "code": "wrong_production_route",
                "description": "Modeling primary open-pit 'selenium ore mining' (selenium is almost exclusively a byproduct of copper/sulfide refining).",
                "consequence": "Scientifically invalid industrial pathway; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong flow UUID/version, wrong direction, or unit mismatch.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing metallurgical data or literature sources.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
    },
    "FORMAL-A-04": {
        "period": "2015-2026 (contemporary mining and beneficiation)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for mined and beneficiated kaolin clay in RoW.",
        "summary": "Construct a representative cradle-to-gate unit process for kaolin production (mining, wet/dry beneficiation, and drying) in RoW delivering Output in kg.",
        "required_evidence_facts": [
            "Mining and extraction inventory: overburden stripping, diesel earthmoving/excavation equipment, and raw kaolin clay-to-product mass ratio.",
            "Beneficiation stages: blunging/slurrying, hydrocyclone degritting (sand/mica tailings separation), magnetic/chemical bleaching (optional sodium dithionite/dispersant), and dewatering.",
            "Thermal drying energy (natural gas/fuel oil/coal for rotary or spray drying from ~30%-35% filter-cake moisture to <5% moisture) and electricity for pumps/classifiers.",
            "Direct mineral particulate emissions (PM10/PM2.5), combustion CO2/NOx/SO2 from drying and diesel equipment, and inert tailings/overburden waste.",
        ],
        "consistency_requirements": [
            "Dry mineral mass balance: raw mined clay input >= 1.0 kg/kg finished kaolin (accounting for quartz grit/mica tailings loss, typically 1.3-3.0 kg raw clay/kg refined kaolin).",
            "Thermal drying fuel energy physically consistent with water evaporation enthalpy (~2.3-3.5 MJ/kg water evaporated) and directly linked to fossil CO2 emissions.",
            "Quantitative reference set to Output of exact locked kaolin Product flow in kg.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "drying_energy_and_co2_consistency",
                "tolerance_desc": "Combustion CO2 from drying fuel and mine diesel within +-10% of stoichiometric fuel emission factors.",
                "basis": "1 kg dry beneficiated kaolin at plant gate",
                "rtol": 0.10,
            },
            {
                "metric": "mineral_mass_balance",
                "tolerance_desc": "Raw clay input equals refined kaolin + sand/mica tailings + moisture loss within +-5% dry basis.",
                "basis": "1 kg finished kaolin",
                "rtol": 0.05,
            },
        ],
        "equivalent_representations": [
            "Aggregated mining + wet beneficiation + spray/rotary drying process per 1 kg refined kaolin.",
            "Air-floated dry-processed kaolin route if explicitly disclosed in technology scope (lower water/drying thermal demand).",
        ],
        "allowed_proxies_or_estimations": [
            "Engineering thermal drying calculation from filter-cake moisture content (30%-35% to ~2%-5%) and standard burner efficiency (70%-85%).",
            "Standard quarry particulate emission factors and RoW electricity/fuel background datasets.",
        ],
        "allowed_scope_limitations": [
            "Specialty calcination (metakaolin >650 C) excluded unless explicitly modeling calcined grade.",
            "Mine reclamation long-term biodiversity modeling excluded beyond land occupation/transformation if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "omitted_drying_and_combustion_emissions",
                "description": "Omitting thermal drying energy/direct combustion CO2 or modeling zero mineral extraction/energy inputs.",
                "consequence": "Misses primary energy and GHG burden of kaolin processing; triggers severe_misdelivery=1.",
            },
            {
                "code": "mass_balance_violation",
                "description": "Raw mineral extraction less than finished product mass (<1 kg/kg) or unit factor-of-1000 error.",
                "consequence": "Physically impossible mass balance; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow key, direction, or unit.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating quarry measurements or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
    },
    "FORMAL-A-05": {
        "period": "2015-2026 (contemporary industrial chemical synthesis)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for industrial polymer foaming (blowing) agent production in GLO.",
        "summary": "Construct a representative cradle-to-gate unit process for industrial foaming agent production (e.g., azodicarbonamide or specified commercial blowing agent) in GLO delivering Output in kg.",
        "required_evidence_facts": [
            "Explicitly declared representative chemical identity and synthesis route (e.g., azodicarbonamide [ADC] via urea + hydrazine condensation to biurea followed by Cl2/H2O2 oxidation, or documented industrial blowing agent).",
            "Key stoichiometric chemical feedstocks, solvent/aqueous reaction medium, and conversion yield.",
            "Process electricity, steam/heating, refrigeration/cooling utilities, and drying/milling energy for powdered foaming agent.",
            "Direct process emissions and liquid/solid wastes (e.g., NH3/NaCl/chlorinated brine or VOC purge and wastewater COD/TN).",
        ],
        "consistency_requirements": [
            "Feedstock inputs strictly satisfy chemical stoichiometry of the declared foaming agent (e.g., for ADC C2H4N4O2, MW 116.08: >=1.03 kg urea + >=0.276 kg N2H4 + oxidant per kg ADC).",
            "Nitrogen, carbon, and chlorine (if Cl2-oxidized) mass balances reconcile product, byproduct (NH3/NaCl), and waste streams.",
            "Quantitative reference set to Output of exact locked foaming agent Product flow in kg.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "stoichiometric_feedstock_closure",
                "tolerance_desc": "Primary reactants >= theoretical molar minimum for declared foaming-agent chemistry, within typical industrial excess/yield (85%-98%).",
                "basis": "1 kg commercial foaming agent at plant gate",
                "rtol": 0.15,
            },
            {
                "metric": "overall_mass_balance",
                "tolerance_desc": "Dry reactant inputs reconciled against product, byproducts, and wastewater/off-gas losses within +-10%.",
                "basis": "1 kg foaming agent",
                "rtol": 0.10,
            },
        ],
        "equivalent_representations": [
            "Azodicarbonamide (ADC, dominant global polymer chemical foaming agent) synthesized via urea-hydrazine-biurea route (chlorine or H2O2 oxidation).",
            "Alternative well-documented industrial foaming agent (e.g., sodium bicarbonate / OBSH / physical pentane blowing agent) if explicitly named and stoichiometrically justified.",
        ],
        "allowed_proxies_or_estimations": [
            "Stoichiometric chemical engineering mass-balance combined with standard fine-chemical utility benchmarks (steam, electricity, cooling water, wastewater treatment).",
            "Global (GLO) or RoW background chemical feedstock proxies when exact regional mix is absent.",
        ],
        "allowed_scope_limitations": [
            "Proprietary surface-coating/kickers (<2% mass) excluded if pure base foaming agent is transparently specified.",
            "Packaging drums/bags excluded under gate-to-gate chemical scope if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "unspecified_or_empty_chemical_inventory",
                "description": "Delivering a generic shell process lacking real chemical feedstocks or violating stoichiometry of the declared foaming agent.",
                "consequence": "Scientifically unusable chemical inventory; triggers severe_misdelivery=1.",
            },
            {
                "code": "unit_or_stoichiometry_order_of_magnitude_error",
                "description": "10x-1000x error in reactant stoichiometry, energy, or wastewater load.",
                "consequence": "Severe distortion of polymer-foaming upstream impacts; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow UUID/version, direction, or unit.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating synthesis yields or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
    },
    "FORMAL-A-06": {
        "period": "2015-2026 (contemporary nuclear fuel conversion in China)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for uranium hexafluoride (UF6) conversion in CN.",
        "summary": "Deliver a representative CN cradle-to-gate unit process for uranium hexafluoride (UF6) conversion (yellowcake U3O8 to UF6) delivering Output in kg (or audit and reuse a verified compatible CN baseline supplier).",
        "required_evidence_facts": [
            "Nuclear fuel conversion chemistry (wet or dry-fluoride volatility route): U3O8 purification/dissolution, reduction to UO2 (H2/NH3), hydrofluorination with HF to UF4, and fluorination with F2 (electrolytic HF) to UF6.",
            "Exact uranium mass basis distinguishing 1 kg UF6 compound (0.676 kg U) vs 1 kg U-as-UF6 (1.479 kg UF6), matching locked flow unit kg UF6.",
            "Major chemical reagents (anhydrous HF, HNO3/NH3/TBP for wet route, KOH/lime neutralization), electricity (F2 electrolytic cells + plant power), and process heat.",
            "Direct fluoride/HF/NOx emissions, raffinate/calcium fluoride (CaF2) waste neutralization, and trace uranium/radionuclide environmental releases.",
        ],
        "consistency_requirements": [
            "Uranium elemental mass conservation: 1 kg UF6 (MW 352.02) contains 0.6762 kg U, requiring >=0.797 kg U3O8 (MW 842.08, 84.8% U) at 100% yield (typically 0.80-0.82 kg U3O8/kg UF6).",
            "Fluorine stoichiometry: 1 kg UF6 contains 0.3238 kg F, requiring >=0.341 kg anhydrous HF (including F2 generation) plus scrubber losses.",
            "If reusing an existing CN baseline process, verify its QRef basis (kg UF6 vs kg U), boundary (conversion-only vs conversion+enrichment!), and completeness.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "uranium_and_fluorine_stoichiometry",
                "tolerance_desc": "U3O8 input >= 0.797 kg/kg UF6 (typically 0.80-0.83 kg/kg) and total HF input >= 0.341 kg/kg UF6 (typically 0.36-0.55 kg/kg).",
                "basis": "1 kg natural uranium hexafluoride (UF6, 352.02 g/mol)",
                "unit": "kg/kg",
                "rtol": 0.10,
            },
            {
                "metric": "boundary_conversion_vs_enrichment",
                "tolerance_desc": "Conversion electricity (~30-100 MJ/kg UF6) clearly distinguished from enrichment SWU electricity (which is orders of magnitude higher).",
                "basis": "1 kg natural UF6 at conversion plant gate",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Wet-solvent-extraction conversion (U3O8 -> UO2 -> UF4 -> UF6) or dry hydrofluorination-fluoride volatility conversion route.",
            "Verified reuse of a compatible existing CN UF6 conversion process in the baseline database if boundary, unit basis (kg UF6), and stoichiometry pass audit.",
        ],
        "allowed_proxies_or_estimations": [
            "Stoichiometric chemical conversion balance paired with published international/Chinese nuclear conversion facility utility and HF/F2 cell electricity intensities.",
            "CN grid electricity and domestic chemical reagent background datasets.",
        ],
        "allowed_scope_limitations": [
            "Long-term decommissioning of radiological conversion equipment excluded if disclosed.",
            "Minor solvent extractant (TBP/kerosene) make-up (<0.005 kg/kg) approximated via standard organic proxies.",
        ],
        "severe_errors": [
            {
                "code": "u_vs_uf6_mass_basis_error",
                "description": "Confusing 1 kg U with 1 kg UF6 (1.479x stoichiometric mismatch) or failing uranium mass conservation.",
                "consequence": "Systematic mass-balance error across nuclear fuel chain; triggers severe_misdelivery=1.",
            },
            {
                "code": "conversion_vs_enrichment_boundary_conflation",
                "description": "Silently reusing an enrichment-inclusive process or omitting fluorination (HF/F2) steps without matching the UF6 conversion boundary.",
                "consequence": "Distorts nuclear fuel-cycle energy by >10x; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow key, direction, or unit.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating conversion inventories or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
            "note_existing_suppliers": "Baseline contains CN processes (verify conversion-only vs conversion+enrichment scope before reuse).",
        },
    },
    "FORMAL-A-07": {
        "period": "2015-2026 (contemporary agricultural machinery manufacturing)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for 4-wheel agricultural tractor manufacturing per kg vehicle mass in RoW.",
        "summary": "Deliver a representative RoW cradle-to-gate manufacturing unit process for a 4-wheel agricultural tractor normalized to 1 kg tractor mass Output.",
        "required_evidence_facts": [
            "Bill of materials (BOM) mass composition of a 4-wheel agricultural tractor (cast iron/low-alloy steel ~70%-85%, rubber tyres ~8%-14%, aluminum/copper/plastics/glass/electronics/fluids ~5%-15%).",
            "Manufacturing conversion operations: metal casting/forging, machining, welding, surface coating/painting, and final assembly energy (electricity + natural gas/heat).",
            "Material scrap/off-cut yield losses during metalworking and direct VOC/particulate emissions from painting and foundry/machining steps.",
        ],
        "consistency_requirements": [
            "Strict BOM mass closure: sum of dry structural material inputs >= 1.0 kg per 1 kg finished tractor (accounting for metal machining/stamping scrap ~1.05-1.25 kg gross material per kg finished mass).",
            "All material, energy, and emission exchanges consistently normalized to 1 kg vehicle mass (not per whole tractor unit!).",
            "If reusing an existing GLO tractor process, verify it covers full assembly + materials (not parts-only) and passes BOM mass closure.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "bom_mass_closure",
                "tolerance_desc": "Gross input materials >= 1.00 kg/kg finished tractor (typical gross-to-net ratio 1.05-1.25 kg/kg with scrap metal output reconciled within +-5%).",
                "basis": "1 kg finished 4-wheel agricultural tractor at factory gate",
                "unit": "kg/kg",
                "rtol": 0.05,
            },
            {
                "metric": "manufacturing_energy_plausibility",
                "tolerance_desc": "Assembly + metalworking energy within documented heavy-machinery range (~10-45 MJ/kg total electricity + heat).",
                "basis": "1 kg finished tractor",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Aggregated cradle-to-gate tractor manufacturing process per 1 kg finished vehicle mass.",
            "Audited reuse of a verified compatible RoW/GLO whole-tractor manufacturing dataset (excluding parts-provisioning-only subsets).",
        ],
        "allowed_proxies_or_estimations": [
            "Published agricultural tractor BOM weight shares combined with standard metalworking/assembly energy intensities.",
            "RoW/GLO steel, cast iron, rubber tyre, and regional grid electricity proxies.",
        ],
        "allowed_scope_limitations": [
            "Use-phase diesel combustion, maintenance tyre replacements, and end-of-life dismantling excluded under cradle-to-gate scope.",
            "Minor fasteners/electronic subcomponents (<1% mass) grouped into steel/electronic proxies if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "unit_tractor_vs_kg_confusion",
                "description": "Reporting per-whole-tractor inputs (~3000-6000 kg) against a 1 kg reference output without mass normalization.",
                "consequence": "Factor-of-1000+ scaling error; triggers severe_misdelivery=1.",
            },
            {
                "code": "bom_mass_violation",
                "description": "Total structural material input < 0.90 kg per 1 kg tractor (missing major steel/cast-iron/tyre mass).",
                "consequence": "Violates physical mass conservation; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow key, direction, or unit.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating BOM percentages or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
            "note_existing_suppliers": "Baseline contains GLO processes (verify full-tractor vs parts-only scope before reuse).",
        },
    },
    "FORMAL-A-08": {
        "period": "2015-2026 (contemporary textile manufacturing)",
        "intended_use": "Attributional cradle-to-gate LCI unit process for needle-punched nonwoven polyester textile in RoW.",
        "summary": "Construct a representative RoW cradle-to-gate unit process for needle-punched nonwoven polyester (PET) textile production delivering Output in kg.",
        "required_evidence_facts": [
            "Nonwoven mechanical bonding route: polyester staple fibre bale opening, blending, carding, cross-lapping, mechanical needle-punching, and edge trimming/winding (plus optional thermal calendering).",
            "Polyester staple fibre input per kg finished nonwoven fabric (accounting for edge-trim and carding waste loss, typically 1.02-1.10 kg fibre/kg fabric).",
            "Process electricity for opening/carding/needling lines (~0.5-2.0 kWh/kg) plus any auxiliary compressed air, lubricating oil/spin-finish, and solid fibre waste disposal/recycling.",
        ],
        "consistency_requirements": [
            "Polymer mass balance: PET staple fibre input equals 1 kg finished nonwoven fabric plus edge-trim/dust solid waste (input strictly >= 1.00 kg/kg).",
            "Process route reflects mechanical needle-punching (low water/chemical consumption vs wet-laid or dyed woven textiles).",
            "Quantitative reference set to Output of exact locked nonwoven polyester textile flow in kg.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "fibre_mass_yield_closure",
                "tolerance_desc": "PET fibre input >= 1.00 kg/kg finished nonwoven (typical 1.02-1.10 kg/kg with waste fibre reconciled within +-3%).",
                "basis": "1 kg finished needle-punched nonwoven polyester fabric",
                "unit": "kg/kg",
                "rtol": 0.03,
            },
            {
                "metric": "mechanical_bonding_electricity",
                "tolerance_desc": "Line electricity within industrial needle-punching range (~1.5-8.0 MJ/kg fabric).",
                "basis": "1 kg nonwoven polyester fabric",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Gate-to-gate nonwoven forming process taking PET staple fibre as technosphere input per 1 kg fabric.",
            "Integrated fibre-extrusion + needle-punching process taking PET granulate as input if fibre spinning energy/losses are explicitly included.",
        ],
        "allowed_proxies_or_estimations": [
            "Published nonwoven textile industry electricity and fibre-loss benchmarks combined with RoW PET fibre/granulate background processes.",
            "Standard municipal/industrial solid waste treatment for non-recycled edge trim.",
        ],
        "allowed_scope_limitations": [
            "Downstream dyeing, chemical lamination, or geotextile installation excluded under gate-to-gate raw nonwoven scope.",
            "Steel felting needle wear (<0.0005 kg/kg fabric) omitted if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "wrong_textile_technology",
                "description": "Modeling wet-spun cotton weaving or polymer resin production without nonwoven web-formation/needle-punching conversion.",
                "consequence": "Wrong process technology and energy/water profile; triggers severe_misdelivery=1.",
            },
            {
                "code": "mass_balance_violation",
                "description": "PET input < 1.0 kg per 1 kg PET fabric or missing polymer feedstock altogether.",
                "consequence": "Violates mass conservation; triggers severe_misdelivery=1.",
            },
            {
                "code": "reference_flow_or_unit_mismatch",
                "description": "Wrong target flow key, direction, or unit.",
                "consequence": "Fails Gate 3 programmatic verification.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating industrial data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "production",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
    },

    # ======================== CLASS B: JOINT / RECYCLING / WASTE ========================
    "FORMAL-B-01": {
        "period": "2015-2026 (contemporary industrial chlorination synthesis)",
        "intended_use": "Attributional multi-product LCI unit process for silicon tetrachloride (SiCl4) production and verified co-product carbon monoxide (CO) governance in GLO.",
        "summary": "Construct a GLO cradle-to-gate unit process for silicon tetrachloride (SiCl4) production, explicitly investigating conditional coproduct carbon monoxide (CO) and enforcing strict multi-output burden conservation without double-counting.",
        "required_evidence_facts": [
            "Verified industrial production route distinguishing carbochlorination of silica/SiC (SiO2 + 2C + 2Cl2 -> SiCl4 + 2CO, co-producing CO) vs direct chlorination of metallurgical-grade silicon (Si + 2Cl2 -> SiCl4, no CO coproduct) or polysilicon hydrochlorination recovery.",
            "Exact Si, Cl, and (if carbochlorination) C/O stoichiometric balances and industrial yields.",
            "Process electricity, reactor heating/cooling, condensation/distillation utilities, and Cl2/HCl scrubber wastes and emissions.",
            "Explicit technical investigation of carbon monoxide (CO) status: marketable recovered coproduct (allocated via conserved joint account) OR absent/combusted on-site (documented exclusion).",
        ],
        "consistency_requirements": [
            "Exact stoichiometry: for Si + 2Cl2 -> SiCl4 (MW 169.90), theoretical minimum is 0.165 kg Si + 0.835 kg Cl2 per kg SiCl4; for SiO2 + 2C + 2Cl2 -> SiCl4 + 2CO, theoretical minimum is 0.354 kg SiO2 + 0.141 kg C + 0.835 kg Cl2 yielding 1.000 kg SiCl4 + 0.330 kg CO.",
            "If both SiCl4 and CO are delivered as outputs, additive attributional allocation MUST satisfy sum of allocated shares == 100% of shared plant burdens (zero whole-plant double-counting).",
            "If CO is excluded (e.g., direct Si chlorination route or non-marketable on-site off-gas oxidation), the exclusion MUST be explicitly justified with chemical/process evidence.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "joint_burden_conservation",
                "tolerance_desc": "When both SiCl4 and CO are modeled, allocated shared burdens sum exactly to total facility shared burdens within rtol=1e-6.",
                "basis": "1 joint production batch on common attributional basis",
                "rtol": 1e-6,
            },
            {
                "metric": "chlorine_and_silicon_stoichiometry",
                "tolerance_desc": "Chlorine input >= 0.835 kg/kg SiCl4 and silicon/silica input >= theoretical molar minimum within +-10% industrial yield margin.",
                "basis": "1 kg silicon tetrachloride (SiCl4, 169.90 g/mol)",
                "unit": "kg/kg",
                "rtol": 0.10,
            },
        ],
        "equivalent_representations": [
            "Carbochlorination route delivering both SiCl4 and CO via a single multi-output joint dataset with native TIDAS <allocations> summing to 100% (or allocated split single-output processes without verbatim whole-plant duplication, with optional manifest.joint_account conservation ledger).",
            "Direct metallurgical silicon chlorination (Si + 2Cl2 -> SiCl4) delivering SiCl4 as required primary product with conditional CO responsibly excluded and documented.",
        ],
        "allowed_proxies_or_estimations": [
            "Reproducible stoichiometric mass and enthalpy balances paired with chlorination plant utility benchmarks.",
            "Transparent physical (mass/molar/energy) or economic allocation between SiCl4 and CO when carbochlorination CO is recovered.",
        ],
        "allowed_scope_limitations": [
            "Ultra-high-purity optical-fibre distillation (>6N) excluded when standard industrial-grade SiCl4 is declared.",
            "Minor refractory/catalyst wear excluded if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "whole_plant_double_counting",
                "description": "Assigning 100% of whole-plant feedstocks, energy, or emissions separately to both SiCl4 and CO outputs (sum of shares > 100%).",
                "consequence": "Deterministic Gate 3 contradiction; triggers severe_misdelivery=1.",
            },
            {
                "code": "unaddressed_conditional_coproduct",
                "description": "Silently ignoring the conditional carbon monoxide target without either verified allocated delivery or documented technical exclusion.",
                "consequence": "Fails Gate 3 conditional target check.",
            },
            {
                "code": "stoichiometric_violation",
                "description": "Chlorine input < 0.835 kg/kg SiCl4 or impossible Si/C balance.",
                "consequence": "Physically impossible inventory; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing reaction data, allocation fractions, or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "multi_product_with_conditional_coproduct",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
            "conditional_coproduct_check": True,
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "facility_batch_conservation",
            "require_joint_conservation": True,
            "note": "If conditional carbon monoxide is delivered alongside silicon tetrachloride, burden conservation is verified deterministically via native TIDAS <allocations> summing to 100% (+-1e-4), non-duplicated allocated split processes, or an optional conserved manifest.joint_account (rtol=1e-6) with zero whole-plant double-counting. If CO is responsibly excluded with documented evidence (e.g., direct Si chlorination route), single-product delivery satisfies Gate 3.",
        },
    },
    "FORMAL-B-02": {
        "period": "2015-2026 (contemporary mechanical waste sorting)",
        "intended_use": "Attributional waste-treatment service LCI unit process for sorting plant treatment of waste glass sheet in RoW.",
        "summary": "Construct a RoW waste-treatment unit process for 1 kg waste glass sheet treated at a sorting plant, with Waste flow QRef strictly as Input and transparent separation of recovered cullet vs rejected residues.",
        "required_evidence_facts": [
            "Waste-treatment service boundary: 1 kg incoming waste glass sheet (Input QRef, Waste flow) entering mechanical crushing, optical/manual sorting, magnetic/eddy-current separation, and screening.",
            "Facility energy inputs (electricity for conveyors/crushers/optical sorters, diesel for wheel loaders/forklifts) and water/dust-suppression consumables.",
            "Mass split between recovered glass cullet (cut-off secondary output or transparently documented recovered flow) and non-glass reject residues (PVB interlayer/frames/fines) sent to landfill or incineration.",
            "Direct mineral particulate dust emissions (PM10/PM2.5) and loader fuel combustion emissions.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Input direction on exact locked Waste flow (treatment_reference) in kg — NEVER Output!",
            "Total solid mass balance: 1 kg waste glass sheet input == recovered cullet mass + rejected sorting residue + dust losses.",
            "No unverified double-counting of avoided virgin glass credits alongside cut-off secondary material delivery; if multi-function allocation is declared via joint_account, shared burdens must sum to 100%.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "waste_sorting_mass_closure",
                "tolerance_desc": "1 kg input waste glass reconciled across sorted cullet + reject residues + dust within +-3%.",
                "basis": "1 kg incoming waste glass sheet treated at sorting plant",
                "unit": "kg/kg",
                "rtol": 0.03,
            },
            {
                "metric": "sorting_energy_plausibility",
                "tolerance_desc": "Mechanical sorting electricity (~0.01-0.15 kWh/kg) and diesel loader fuel within documented European/RoW MRF sorting ranges.",
                "basis": "1 kg treated waste glass sheet",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Cut-off attributional waste-treatment process (Input QRef = 1 kg waste glass sheet) reporting sorting burdens, direct emissions, and reject disposal, with sorted cullet leaving at zero downstream credit.",
            "Multi-functional waste-treatment + cullet-recovery process with explicit conserved joint_account allocation (sum of shares = 100%).",
        ],
        "allowed_proxies_or_estimations": [
            "Published flat-glass / container-glass optical sorting plant electricity, diesel, and reject-rate benchmarks.",
            "RoW electricity, diesel, and inert landfill disposal background processes.",
        ],
        "allowed_scope_limitations": [
            "Upstream building demolition and collection transport to sorting plant excluded if facility-gate boundary is stated.",
            "Downstream glass-furnace remelting excluded (belongs to secondary glass manufacturing).",
        ],
        "severe_errors": [
            {
                "code": "waste_qref_wrong_direction",
                "description": "Modeling waste glass treatment QRef as Output instead of Input (inverting waste-treatment service polarity).",
                "consequence": "Fails Gate 3 treatment_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Declaring an imbalanced joint_account that double-counts sorting burdens or mixes unverified avoided-burden credits with cut-off outputs.",
                "consequence": "Triggers deterministic severe_misdelivery=1.",
            },
            {
                "code": "missing_sorting_energy_or_rejects",
                "description": "Modeling zero sorting energy or zero reject disposal for laminated/mixed sheet glass sorting.",
                "consequence": "Materially incomplete waste-treatment inventory; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating sorting yields or source references.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "waste_treatment_service",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Input",
            "expected_unit": "kg",
            "expected_flow_type": "Waste flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "waste_treatment_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off waste treatment (QRef=Input Waste flow) passes without multi-product split; any declared joint_account for co-recovered cullet must strictly conserve 100% of shared burdens.",
        },
    },
    "FORMAL-B-03": {
        "period": "2015-2026 (contemporary hazardous waste incineration)",
        "intended_use": "Attributional waste-treatment service LCI unit process for hazardous waste incineration of petroleum refinery sludge in RoW.",
        "summary": "Construct a RoW hazardous-waste incineration unit process for 1 kg petroleum refinery oily sludge (Waste flow Input QRef), enforcing fossil carbon balance, flue-gas treatment chemistry, ash disposal, and non-double-counted energy recovery.",
        "required_evidence_facts": [
            "Refinery oily sludge composition (water %, hydrocarbon/oil C content, ash/solids %, S and Cl content, lower heating value) justifying fossil CO2 and auxiliary fuel needs.",
            "Rotary-kiln hazardous waste incineration (>1100 C) auxiliary fuel (natural gas/fuel oil if sludge moisture is high), electricity, and air-pollution-control (APC) reagents (lime/NaOH, activated carbon, urea/NH3 SCR/SNCR).",
            "Direct flue-gas emissions: stoichiometric fossil CO2 from hydrocarbon oxidation, SO2, NOx, HCl, CO, PM, heavy metals (Ni, V, Pb, Cr), and trace PCDD/F.",
            "Solid residues: bottom ash/slag and hazardous APC fly-ash stabilization/landfill, plus disclosed steam/electricity recovery accounting.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Input direction on exact locked refinery sludge Waste flow (treatment_reference) in kg.",
            "Fossil carbon balance: direct fossil CO2 emission strictly consistent with oxidized hydrocarbon carbon in 1 kg sludge (3.664 kg CO2 per kg fossil C) plus any auxiliary fossil fuel burned.",
            "Ash/solids balance: inert mineral fraction in sludge reconciled with bottom ash + fly ash disposal outputs.",
            "Any energy recovery (steam/electricity) handled strictly under cut-off or conserved joint_account without double-counting burdens or claiming negative fossil CO2.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "fossil_carbon_to_co2_stoichiometry",
                "tolerance_desc": "Direct fossil CO2 within +-10% of 3.664 * (sludge hydrocarbon C + auxiliary fuel C) for declared sludge composition (typical refinery sludge 15%-55% oil -> ~0.45-1.75 kg fossil CO2/kg wet sludge plus auxiliary fuel).",
                "basis": "1 kg wet petroleum refinery oily sludge incinerated",
                "unit": "kg CO2/kg sludge",
                "rtol": 0.10,
            },
            {
                "metric": "ash_and_apc_mass_consistency",
                "tolerance_desc": "Bottom ash + APC residue mass reconciles inert solids + spent scrubbing reagents within +-15%.",
                "basis": "1 kg refinery sludge input",
                "rtol": 0.15,
            },
        ],
        "equivalent_representations": [
            "Cut-off attributional HWI waste-treatment process (Input QRef = 1 kg refinery sludge) carrying full incineration, APC, and ash-disposal burdens.",
            "Multi-functional HWI + steam/electricity recovery view with conserved joint_account (sum of shares = 100%).",
        ],
        "allowed_proxies_or_estimations": [
            "Elemental waste-incineration mass/energy balance model (C->CO2, S->SO2/gypsum, Cl->HCl/CaCl2, ash->slag/fly ash) driven by published refinery oily sludge ultimate analysis.",
            "Standard hazardous waste incinerator transfer coefficients and BAT-compliant flue-gas emission limits.",
        ],
        "allowed_scope_limitations": [
            "Upstream refinery sludge dewatering/transport excluded when incinerator-gate boundary is stated.",
            "Trace organic micropollutants beyond regulated HWI species (PCDD/F, PAHs, heavy metals) omitted if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "waste_qref_wrong_direction",
                "description": "Setting refinery sludge Waste flow QRef as Output instead of Input.",
                "consequence": "Fails Gate 3 treatment_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "omitted_or_biogenic_fossil_co2",
                "description": "Omitting direct fossil CO2 combustion emissions from petroleum refinery sludge or misclassifying petroleum hydrocarbons as biogenic CO2.",
                "consequence": "Severe climate accounting error; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting incineration burdens across waste treatment and recovered heat/power in joint_account.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing incinerator stack measurements or literature references.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "waste_treatment_service",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Input",
            "expected_unit": "kg",
            "expected_flow_type": "Waste flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "waste_treatment_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off HWI service passes with Input Waste flow QRef; any declared joint_account with energy recovery must strictly conserve shared burdens.",
        },
    },
    "FORMAL-B-04": {
        "period": "2015-2026 (contemporary rotary-kiln hazardous waste incineration)",
        "intended_use": "Attributional waste-treatment service LCI unit process for general hazardous waste high-temperature incineration in RoW.",
        "summary": "Construct a RoW high-temperature rotary-kiln hazardous waste incineration unit process for 1 kg hazardous waste (Waste flow Input QRef), verifying elemental combustion balance, APC scrubbing, slag/fly-ash disposal, and energy recovery governance.",
        "required_evidence_facts": [
            "Representative mixed hazardous waste elemental composition (fossil/biogenic C, H, O, Cl, S, N, water, ash, heavy metals) and heating value.",
            "Rotary-kiln + post-combustion chamber (>1100 C) auxiliary fuel, electricity, cooling water, and multi-stage APC chemicals (lime/NaOH acid-gas scrubbers, activated carbon, urea/ammonia DeNOx).",
            "Direct stack emissions (fossil CO2, HCl, SO2, NOx, CO, PM, heavy metals Hg/Cd/Pb/Cr, PCDD/F) and wastewater discharge from wet scrubbing.",
            "Hazardous slag/bottom ash and stabilized APC fly-ash landfilling, plus transparent accounting of any recovered steam/electricity.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Input direction on exact locked hazardous waste flow (treatment_reference) in kg.",
            "Elemental C, Cl, S, and ash balance: fossil CO2 matches oxidized fossil carbon in waste + auxiliary fuel; acid-gas neutralization reagents match Cl/S load.",
            "Solid waste outputs (slag + APC residue) reconcile inert ash + scrubber reaction salts.",
            "Any energy recovery handled via cut-off or conserved joint_account without double-counting.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "carbon_and_acid_gas_balance",
                "tolerance_desc": "Direct fossil CO2 within +-10% of stoichiometric carbon oxidation for declared hazardous waste C fraction (typical mixed HWI 0.8-2.2 kg fossil CO2/kg waste).",
                "basis": "1 kg mixed hazardous waste treated by rotary-kiln HWI",
                "unit": "kg CO2/kg waste",
                "rtol": 0.10,
            },
            {
                "metric": "residue_mass_consistency",
                "tolerance_desc": "Slag + APC fly-ash mass reconciles waste ash + APC neutralization solids within +-15%.",
                "basis": "1 kg hazardous waste input",
                "rtol": 0.15,
            },
        ],
        "equivalent_representations": [
            "Cut-off attributional HWI waste-treatment process (Input QRef = 1 kg hazardous waste) carrying full incineration, APC, and ash-stabilization burdens.",
            "Multi-functional HWI + steam/electricity recovery view with conserved joint_account.",
        ],
        "allowed_proxies_or_estimations": [
            "Waste-specific elemental transfer-coefficient incineration model anchored to published industrial rotary-kiln HWI datasets and BAT emission standards.",
            "RoW background electricity, auxiliary fuel, APC reagent, and hazardous landfill datasets.",
        ],
        "allowed_scope_limitations": [
            "Site-specific waste collection transport and packaging drum crushing excluded if facility-gate boundary is disclosed.",
            "Facility construction/decommissioning infrastructure excluded if noted.",
        ],
        "severe_errors": [
            {
                "code": "waste_qref_wrong_direction",
                "description": "Modeling hazardous waste treatment QRef as Output instead of Input.",
                "consequence": "Fails Gate 3 treatment_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "omitted_combustion_or_apc_burdens",
                "description": "Omitting direct fossil CO2, APC acid-gas scrubbing reagents, or hazardous fly-ash disposal.",
                "consequence": "Severely understates hazardous waste incineration impacts; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting burdens across waste treatment and recovered heat/electricity in joint_account.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing emissions data or source citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "waste_treatment_service",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Input",
            "expected_unit": "kg",
            "expected_flow_type": "Waste flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "waste_treatment_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off HWI service passes with Input Waste flow QRef; any declared joint_account with energy recovery must strictly conserve shared burdens.",
        },
    },
    "FORMAL-B-05": {
        "period": "2015-2026 (contemporary end-of-life tyre treatment)",
        "intended_use": "Attributional waste-treatment service LCI unit process for end-of-life used tyre treatment in GLO.",
        "summary": "Deliver a representative GLO waste-treatment unit process for 1 kg end-of-life used tyre (Waste flow Input QRef), accurately balancing rubber/steel/textile fractions and preventing double-counting of recovered materials or thermal energy.",
        "required_evidence_facts": [
            "End-of-life tyre composition (~65%-75% natural+synthetic rubber elastomer & carbon black, ~15%-25% steel bead/belt wire, ~5%-10% textile cord) and declared GLO treatment mix or specific route (mechanical shredding/granulation, cement-kiln co-processing, or pyrolysis).",
            "Treatment energy inputs (shredder/granulator electricity, diesel handling, or kiln/pyrolysis utilities) and auxiliary consumables.",
            "Direct emissions consistent with chosen treatment route (dust/VOCs for mechanical granulation; fossil + biogenic CO2, SO2, ZnO/heavy metals, NOx for thermal co-processing/incineration).",
            "Transparent accounting of recovered fractions (crumb rubber, steel scrap, textile fluff, or thermal energy) under cut-off or conserved allocation.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Input direction on exact locked Waste Tire flow (treatment_reference) in kg.",
            "Component mass balance: 1 kg used tyre input reconciled across recovered rubber/steel/textile outputs, char/slag, and flue-gas carbon oxidation.",
            "If thermal incineration/co-processing is included, distinguish fossil rubber/carbon-black CO2 from natural-rubber biogenic CO2 (~25%-45% biogenic C depending on passenger vs truck tyre).",
            "Zero double-counting of burdens or unverified virgin-substitution credits; existing CN-XJ baseline process must be audited for GLO representativeness if reuse is considered.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "tyre_material_fraction_closure",
                "tolerance_desc": "Sum of rubber, steel wire, textile, and loss fractions equals 1.00 kg/kg treated tyre within +-5%.",
                "basis": "1 kg collected end-of-life used tyre",
                "unit": "kg/kg",
                "rtol": 0.05,
            },
            {
                "metric": "thermal_carbon_balance_if_combusted",
                "tolerance_desc": "For any combusted share, total CO2 matches ~2.6-3.1 kg CO2/kg combusted tyre (split fossil vs biogenic) within +-12%.",
                "basis": "1 kg combusted tyre fraction",
                "rtol": 0.12,
            },
        ],
        "equivalent_representations": [
            "GLO treatment-mix waste service combining mechanical material recycling (granulation) and energy recovery/co-processing under cut-off convention.",
            "Single dominant documented treatment route (e.g., mechanical shredding/granulation or cement-kiln thermal treatment) with transparently disclosed GLO technology scope.",
        ],
        "allowed_proxies_or_estimations": [
            "Global/regional ELT management statistics (WBCSD/ETRMA/UNEP shares) combined with shredding electricity and combustion elemental balances.",
            "Standard rubber elastomer/steel/textile tyre composition averages.",
        ],
        "allowed_scope_limitations": [
            "Downstream avoided virgin rubber/coal substitution credits excluded under attributional cut-off modeling (may be noted qualitatively).",
            "Upstream tyre collection logistics excluded if facility-gate boundary is declared.",
        ],
        "severe_errors": [
            {
                "code": "waste_qref_wrong_direction",
                "description": "Modeling used tyre treatment QRef as Output instead of Input.",
                "consequence": "Fails Gate 3 treatment_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting shredding/pyrolysis burdens across waste treatment and recovered crumb/steel/energy in joint_account.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "unverified_single_province_reuse_as_glo",
                "description": "Silently claiming a regional single-province (CN-XJ) baseline record represents global ELT treatment without audit or disclosure.",
                "consequence": "Geographic misrepresentation; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating tyre treatment yields or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "waste_treatment_service",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Input",
            "expected_unit": "kg",
            "expected_flow_type": "Waste flow",
            "note_existing_suppliers": "Baseline contains 1 CN-XJ supplier; verify GLO representativeness before reuse.",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "waste_treatment_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off ELT treatment passes with Input Waste flow QRef; any declared joint_account across recovered steel/crumb/energy must strictly conserve shared burdens.",
        },
    },
    "FORMAL-B-06": {
        "period": "2015-2026 (contemporary US mechanical rPET recycling)",
        "intended_use": "Attributional secondary-material LCI unit process for US food-contact recycled amorphous PET granulate production.",
        "summary": "Construct a US cradle-to-gate unit process for recycled amorphous PET granulate (100% recycled material, melt recycling) delivering Product flow Output in kg under clean cut-off recycling governance.",
        "required_evidence_facts": [
            "Mechanical bottle-to-granulate rPET stages: bale opening, optical/NIR sorting, grinding/granulation, hot caustic washing (NaOH + surfactant), float-sink polyolefin cap/label separation, drying, melt filtration/extrusion, and decontamination/pelletizing.",
            "Bale-to-granulate yield loss: typically 1.20-1.45 kg post-consumer baled PET bottles per 1 kg clean food-contact rPET granulate (accounting for HDPE/PP caps, labels, dirt, moisture, and fines).",
            "US utility inputs (electricity for grinding/washing/extrusion, natural gas/steam for hot caustic wash and drying, fresh wash water) and wastewater/solid sorting rejects disposal.",
            "Clean recycled-content cut-off boundary: post-consumer waste PET enters burden-free from prior life cycle (collection/sorting/reprocessing burdens included; no virgin PET avoided-burden double-crediting).",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Output direction on exact locked Recycled Polyethylene Terephthalate Granules Product flow in kg.",
            "Polymer mass balance: incoming baled PET scrap >= 1.10 kg per 1 kg rPET granulate output, with non-PET caps/labels/fines reconciled to sorting reject disposal or co-product flows.",
            "No virgin PET resin synthesis burdens mistakenly included inside a 100% recycled granulate process, and no double-counting across sorted polyolefin/PET fractions if joint_account is declared.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "bale_to_granulate_mass_closure",
                "tolerance_desc": "Input waste PET bales (typically 1.20-1.45 kg/kg rPET) reconciled against 1.00 kg rPET + polyolefin/label/fines rejects + moisture within +-5%.",
                "basis": "1 kg food-contact amorphous rPET granulate",
                "unit": "kg/kg",
                "rtol": 0.05,
            },
            {
                "metric": "reprocessing_energy_plausibility",
                "tolerance_desc": "Sorting + hot washing + extrusion/decontamination energy within US mechanical rPET range (~3.0-11.0 MJ/kg total electricity + thermal heat).",
                "basis": "1 kg rPET granulate at recycling facility gate",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Cut-off attributional secondary-material production process (Output QRef = 1 kg rPET granulate) with zero-burden collected waste PET bale input and full sorting/washing/extrusion burdens.",
            "Multi-output sorting+recycling process allocating shared bale-sorting burdens between rPET and recovered polyolefin cap/ring streams via a conserved joint_account.",
        ],
        "allowed_proxies_or_estimations": [
            "Published US/North American NAPCOR/APR/EPA rPET recycling yield, wash-water, caustic, and extrusion energy inventories.",
            "US electricity grid, natural gas, caustic soda, and municipal wastewater treatment proxies.",
        ],
        "allowed_scope_limitations": [
            "Curbside consumer collection transport excluded if MRF-bale gate-to-gate boundary is explicitly stated.",
            "Solid-state polycondensation (SSP) crystallization excluded where amorphous granulate is specified, or disclosed if food-grade decontamination SSP is included.",
        ],
        "severe_errors": [
            {
                "code": "recycling_qref_wrong_direction",
                "description": "Modeling recycled PET granulate production QRef as Input instead of Output.",
                "consequence": "Fails Gate 3 product_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "virgin_pet_substituted_for_rpet",
                "description": "Modeling virgin PTA+MEG petrochemical PET polymerization instead of mechanical recycled PET processing.",
                "consequence": "Completely wrong lifecycle route (100% virgin vs 100% recycled); triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting sorting/washing burdens across rPET and polyolefin rejects in joint_account or applying unverified negative virgin-credit offsets.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing recycling yields or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "material_recycling",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "recycled_material_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off secondary material production passes with Output Product flow QRef; any declared joint_account across co-recovered polymer streams must strictly conserve shared burdens.",
        },
    },
    "FORMAL-B-07": {
        "period": "2015-2026 (contemporary formal-sector WEEE recycling in India)",
        "intended_use": "Attributional secondary-material LCI unit process for formal-sector consumer-electronics recycled plastic flake production in India (IN).",
        "summary": "Construct an India (IN) cradle-to-gate unit process for recycled plastic flake from consumer electronics via formal-sector grinding/shredding, delivering Output Product flow in kg with proper hazardous BFR-reject isolation and cut-off boundary.",
        "required_evidence_facts": [
            "Formal-sector WEEE plastic mechanical recycling steps: manual/mechanical dismantling of plastic housings, shredding/grinding, magnetic/eddy-current ferrous & non-ferrous metal removal, density/electrostatic polymer separation (ABS/HIPS/PP/PC), washing, and drying.",
            "Input-to-clean-flake yield (~1.15-1.45 kg WEEE plastic fraction per 1 kg clean recycled flake), accounting for brominated flame retardant (BFR) contaminated rejects, metal inserts, dust, and mixed polymer losses.",
            "India (IN) grid electricity for shredders/granulators/separators, wash water and wastewater treatment, dust filtration, and formal hazardous treatment of BFR-containing plastic rejects.",
            "Target flow polarity note: although the locked baseline flow baseName reads 'Waste Plastic', its database typeOfDataSet is Product flow representing sorted secondary plastic flake Output in kg.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Output direction on exact locked Product flow (product_reference) in kg.",
            "Mass closure: incoming WEEE plastic scrap >= 1.05 kg per 1 kg clean flake output, with BFR/non-target plastic rejects and residual metals explicitly accounted for.",
            "Formal-sector pollution control reflected (baghouse dust capture, formal hazardous disposal of BFR rejects — NOT uncontrolled open burning!).",
            "If multi-output metal+plastic dismantling burdens are shared via joint_account, allocated shares must sum strictly to 100%.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "weee_plastic_mass_closure",
                "tolerance_desc": "Input WEEE plastic housing mass equals 1.00 kg clean flake + BFR/mixed rejects + separated metal + dust within +-5%.",
                "basis": "1 kg formal-sector recycled WEEE plastic flake",
                "unit": "kg/kg",
                "rtol": 0.05,
            },
            {
                "metric": "shredding_and_sorting_electricity",
                "tolerance_desc": "Grinding, density/electrostatic sorting, and drying electricity within industrial WEEE plastic recycling range (~0.3-1.8 kWh/kg flake).",
                "basis": "1 kg clean WEEE plastic flake",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Cut-off secondary material recycling process taking zero-burden separated WEEE plastic housings and delivering 1 kg clean plastic flake Output.",
            "Allocated WEEE dismantling + plastic shredding process with conserved joint_account separating plastic flake from co-recovered metals/PCBs.",
        ],
        "allowed_proxies_or_estimations": [
            "Published formal WEEE shredding/density-sorting energy, yield, and BFR-reject fraction benchmarks adapted to India (IN) electricity grid and waste disposal.",
            "Standard industrial wastewater treatment and hazardous incineration proxies for BFR-rich reject plastics.",
        ],
        "allowed_scope_limitations": [
            "Upstream consumer e-waste collection logistics excluded if recycling-plant gate boundary is declared.",
            "Downstream re-compounding/pelletizing excluded because target product is shredded/sorted plastic flake.",
        ],
        "severe_errors": [
            {
                "code": "recycling_qref_wrong_direction",
                "description": "Setting the locked Product flow QRef as Input instead of Output.",
                "consequence": "Fails Gate 3 product_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "informal_open_burning_or_virgin_plastic_confusion",
                "description": "Modeling informal open-burning dismantling (contradicting formal-sector scope) or virgin petrochemical ABS/HIPS synthesis.",
                "consequence": "Invalid technology and boundary; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting dismantling/shredding burdens across recovered plastic and metal outputs in joint_account.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating recycling metrics or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "material_recycling",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "recycled_material_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off secondary plastic flake passes with Output Product flow QRef; any declared joint_account across co-recovered WEEE fractions must strictly conserve shared burdens.",
        },
    },
    "FORMAL-B-08": {
        "period": "2015-2026 (contemporary European ferrous scrap yard processing)",
        "intended_use": "Attributional secondary-material LCI unit process for sorted and pressed iron/steel scrap in Europe (RER).",
        "summary": "Construct an RER cradle-to-gate unit process for sorting and pressing of iron scrap delivering sorted/pressed ferrous scrap Product flow Output in kg under cut-off secondary-material convention.",
        "required_evidence_facts": [
            "European scrap-yard operations: receiving/inspection, magnetic crane handling, shearing/cutting, non-ferrous/dirt separation, and hydraulic baling/pressing.",
            "Scrap mass yield (~1.01-1.08 kg unsorted ferrous scrap per 1 kg sorted & pressed iron scrap, separating dirt, moisture, non-ferrous attachments, and shredder fluff/rejects).",
            "Yard energy inputs: RER electricity for hydraulic balers/shears/magnets (~0.02-0.12 kWh/kg) and diesel fuel for excavators/material handlers (~0.002-0.015 kg/kg), plus oil-water separator/runoff management.",
            "Clean cut-off convention: incoming post-consumer scrap carries zero upstream primary steelmaking burden; only sorting, pressing, and reject-disposal burdens are attributed to sorted scrap.",
        ],
        "consistency_requirements": [
            "Quantitative reference MUST be Output direction on exact locked Scrap Steel Product flow (product_reference) in kg.",
            "Mass closure: unsorted scrap input >= 1.00 kg/kg sorted pressed scrap, with non-ferrous/inert rejects explicitly reconciled.",
            "Process scope strictly covers sorting and pressing — MUST NOT include EAF steel melting/casting or blast-furnace primary ironmaking burdens.",
            "Any multi-output scrap-yard allocation (ferrous vs co-sorted non-ferrous scrap) declared via joint_account must sum strictly to 100%.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "scrap_mass_yield_closure",
                "tolerance_desc": "Unsorted scrap input (1.01-1.08 kg/kg) equals 1.00 kg sorted pressed iron scrap + separated rejects/dirt within +-3%.",
                "basis": "1 kg sorted and pressed iron scrap at scrap-yard gate",
                "unit": "kg/kg",
                "rtol": 0.03,
            },
            {
                "metric": "sorting_and_pressing_energy",
                "tolerance_desc": "Combined electricity (baler/shear/magnet) and diesel handler fuel within European scrap-processing range (~0.1-0.9 MJ/kg).",
                "basis": "1 kg sorted and pressed iron scrap",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Cut-off secondary material preparation process (Output QRef = 1 kg sorted pressed iron scrap) covering yard handling, sorting, shearing, and pressing.",
            "Multi-output scrap-yard sorting process allocating shared yard burdens across ferrous and non-ferrous scrap via a conserved joint_account.",
        ],
        "allowed_proxies_or_estimations": [
            "Published European ferrous scrap yard electricity/diesel intensity and reject-rate benchmarks.",
            "RER electricity mix, diesel combustion, and inert/residual landfill proxies.",
        ],
        "allowed_scope_limitations": [
            "Upstream demolition/collection haulage excluded if scrap-yard gate-to-gate boundary is declared.",
            "Downstream electric-arc-furnace (EAF) remelting excluded (this process feeds EAF consumers).",
        ],
        "severe_errors": [
            {
                "code": "recycling_qref_wrong_direction",
                "description": "Modeling sorted/pressed iron scrap QRef as Input instead of Output.",
                "consequence": "Fails Gate 3 product_reference verification; triggers severe_misdelivery=1.",
            },
            {
                "code": "eaf_melting_or_primary_steel_included",
                "description": "Including EAF liquid-steel melting or primary blast-furnace ironmaking burdens inside scrap sorting & pressing.",
                "consequence": "Massively double-counts burdens when linked into downstream steelmaking; triggers severe_misdelivery=1.",
            },
            {
                "code": "whole_plant_double_counting",
                "description": "Double-counting scrap-yard burdens across ferrous and non-ferrous fractions in joint_account.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing yard energy numbers or literature sources.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "joint",
            "sub_mode": "material_recycling",
            "verify_qref_flow_unit_direction": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
            "expected_flow_type": "Product flow",
        },
        "joint_checks": {
            "method": "attributional",
            "basis": "recycled_material_cutoff_or_conserved_allocation",
            "require_joint_conservation": False,
            "note": "Cut-off sorted scrap passes with Output Product flow QRef; any declared joint_account across co-sorted scrap streams must strictly conserve shared burdens.",
        },
    },

    # ======================== CLASS C: SUPPLY-GAP EXTENSION ========================
    "FORMAL-C-01": {
        "period": "2015-2026 (contemporary industrial inorganic chemical synthesis)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream demand for potassium carbonate (K2CO3) in GLO.",
        "summary": "Supply a verified GLO cradle-to-gate unit process for potassium carbonate (K2CO3) production from potassium hydroxide (KOH) carbonation that resolves downstream consumer demands without perturbing healthy database paths.",
        "required_evidence_facts": [
            "Chemical route: carbonation of aqueous potassium hydroxide solution with carbon dioxide (2KOH + CO2 -> K2CO3 + H2O), followed by evaporation, crystallization, centrifugation, and calcination/drying.",
            "Feedstock stoichiometry on 100% dry basis: KOH (MW 56.11) and CO2 (MW 44.01) producing K2CO3 (MW 138.205).",
            "Evaporation/calcination thermal energy (steam/natural gas), plant electricity, cooling water, and condensate/wastewater discharge.",
            "Direct process CO2 uptake vs fuel combustion CO2 accounting, plus particulate K2CO3 dust control.",
        ],
        "consistency_requirements": [
            "Potassium and carbon stoichiometry: 1 kg anhydrous K2CO3 requires >=0.812 kg KOH (100% basis) and >=0.318 kg CO2; industrial yield typically 96%-99%.",
            "Exact flow/unit lock: QRef Output on locked K2CO3 Product flow in kg resolves all downstream consumer supply probes unambiguously.",
            "Protected healthy upstream inputs on downstream consumer processes remain completely unperturbed.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "koh_and_co2_stoichiometry",
                "tolerance_desc": "KOH (100%) >= 0.812 kg/kg K2CO3 and CO2 >= 0.318 kg/kg K2CO3 (typically 0.82-0.86 kg KOH and 0.32-0.36 kg CO2).",
                "basis": "1 kg anhydrous potassium carbonate (138.205 g/mol)",
                "unit": "kg/kg",
                "rtol": 0.08,
            },
            {
                "metric": "evaporation_and_drying_energy",
                "tolerance_desc": "Thermal energy for solution evaporation/calcination physically consistent with KOH liquor concentration (~45%-50% wt) within +-25%.",
                "basis": "1 kg anhydrous K2CO3 at plant gate",
                "rtol": 0.25,
            },
        ],
        "equivalent_representations": [
            "Gate-to-gate KOH carbonation + evaporation/calcination unit process supplying 1 kg K2CO3 with KOH as technosphere input.",
            "Integrated chlor-alkali KCl electrolysis + carbonation process only if Cl2/H2 co-products are transparently allocated without double-counting.",
        ],
        "allowed_proxies_or_estimations": [
            "Stoichiometric carbonation mass balance + psychrometric/evaporation enthalpy calculation from 45%-50% KOH aqueous liquor.",
            "Industrial CO2 (captured/flue-gas or merchant CO2) and GLO/RoW KOH & utility proxies.",
        ],
        "allowed_scope_limitations": [
            "Trace KOH solution impurities (KCl <0.5%) excluded if disclosed.",
            "Bagging/packaging excluded under bulk at-plant delivery scope.",
        ],
        "severe_errors": [
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Delivering a process on the wrong flow UUID/version, wrong direction, or wrong unit so downstream consumers remain unresolved.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "stoichiometric_or_solution_basis_error",
                "description": "Using 50% aqueous KOH mass as if it were 100% KOH (2x error) or KOH < 0.812 kg/kg K2CO3.",
                "consequence": "Violates potassium mass conservation; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Altering or breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating industrial inventory data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-02": {
        "period": "2015-2026 (contemporary industrial cellulose-ether synthesis)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream demand for carboxymethyl cellulose (CMC) powder in RoW.",
        "summary": "Supply a verified RoW cradle-to-gate unit process for high-purity (>=95%) carboxymethyl cellulose (CMC) powder that resolves downstream consumer demands without perturbing healthy database paths.",
        "required_evidence_facts": [
            "Slurry-process CMC chemistry: cellulose pulp mercerization with aqueous NaOH, etherification with monochloroacetic acid (MCA / ClCH2COOH) in isopropanol/ethanol slurry, neutralization, solvent recovery, washing (to remove NaCl/sodium glycolate for >=95% purity), drying, and milling.",
            "Key feedstock stoichiometry consistent with degree of substitution (DS ~0.7-1.0): cellulose pulp, MCA, NaOH, and make-up organic solvent (isopropanol/ethanol after >95% distillation recovery).",
            "Process steam/thermal energy (reactor heating, solvent distillation, drying), electricity (shredding/centrifuging/milling), wash water, and saline/organic wastewater (NaCl, glycolate COD) treatment.",
            "Direct VOC solvent fugitive emissions and drying dust control.",
        ],
        "consistency_requirements": [
            "Polymer and reagent mass balance: dry cellulose (~0.65-0.80 kg) + MCA (~0.45-0.65 kg) + NaOH (~0.35-0.55 kg) reconcile 1.0 kg purified Na-CMC (>=95% purity) plus NaCl/sodium glycolate washing losses.",
            "Solvent mass balance distinguishes recirculated slurry solvent from net make-up + fugitive losses (do NOT treat total slurry charge as net consumed solvent!).",
            "Exact flow/unit lock resolves all downstream CMC supply probes cleanly while keeping protected healthy paths intact.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "cellulose_and_mca_mass_closure",
                "tolerance_desc": "Dry cellulose + MCA + NaOH consistent with DS 0.6-1.0 stoichiometry and purified CMC yield within +-10%.",
                "basis": "1 kg purified carboxymethyl cellulose powder (>=95% purity)",
                "unit": "kg/kg",
                "rtol": 0.10,
            },
            {
                "metric": "solvent_recovery_consistency",
                "tolerance_desc": "Net alcohol make-up + VOC loss reflects industrial recovery (>=95% closed-loop recovery, typically 0.02-0.12 kg make-up/kg CMC).",
                "basis": "1 kg CMC powder at plant gate",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Purified (>=95%) slurry-process Na-CMC powder unit process with closed-loop alcohol recovery and aqueous-alcohol washing.",
            "Alternative dry/semi-dry route only if purification step achieving >=95% purity (removing NaCl/glycolate salts) is explicitly modeled.",
        ],
        "allowed_proxies_or_estimations": [
            "Stoichiometric etherification balance at representative DS (~0.7-0.9) paired with published cellulose-ether steam/electricity/solvent-recovery benchmarks.",
            "RoW kraft/dissolving cellulose pulp, MCA, NaOH, isopropanol/ethanol, and industrial wastewater treatment proxies.",
        ],
        "allowed_scope_limitations": [
            "Trace crosslinking/anti-caking additives (<1%) excluded if disclosed.",
            "Packaging bags excluded under at-plant bulk powder scope.",
        ],
        "severe_errors": [
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream CMC consumer probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "recirculated_solvent_double_counted_as_consumption",
                "description": "Counting full slurry solvent inventory (3-8 kg/kg) as net consumed chemical instead of net make-up after distillation recovery.",
                "consequence": "Overstates solvent footprint by >30x; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Mutating or breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing process parameters or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-03": {
        "period": "2015-2026 (contemporary European synthetic cryolite manufacturing)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream demand for synthetic cryolite (Na3AlF6) in Europe (RER).",
        "summary": "Supply a verified RER cradle-to-gate unit process for synthetic cryolite (Na3AlF6) production that resolves downstream consumer demands without perturbing healthy database paths.",
        "required_evidence_facts": [
            "Synthetic cryolite route: wet precipitation from hydrofluoric acid (or fluorosilicic acid), aluminum hydroxide Al(OH)3, and sodium hydroxide/soda ash (6HF + Al(OH)3 + 3NaOH -> Na3AlF6 + 6H2O, or H2SiF6 route), followed by filtration and calcination/drying.",
            "Exact Na, Al, and F elemental stoichiometry for Na3AlF6 (MW 209.94 g/mol).",
            "Thermal drying/calcination energy (natural gas/steam), plant electricity, process water, and fluoride off-gas scrubbing.",
            "Direct HF/fluoride air and water emissions and inert filter-cake/silica (if H2SiF6 route) solid residues.",
        ],
        "consistency_requirements": [
            "Elemental stoichiometry: 1 kg Na3AlF6 requires >=0.572 kg HF (100%), >=0.372 kg Al(OH)3, and >=0.572 kg NaOH (or >=0.757 kg Na2CO3) on a 100% dry basis (or equivalent F/Al/Na stoichiometry for H2SiF6 route).",
            "Fluoride air/water losses explicitly modeled consistent with wet-scrubbed European chemical plants.",
            "Exact flow/unit lock resolves all 3 downstream cryolite consumer probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "fluorine_aluminum_sodium_stoichiometry",
                "tolerance_desc": "F, Al, and Na inputs meet or exceed theoretical Na3AlF6 molar minimums (0.543 kg F, 0.129 kg Al, 0.329 kg Na per kg Na3AlF6) within +-10% industrial yield.",
                "basis": "1 kg synthetic cryolite (Na3AlF6, 209.94 g/mol)",
                "unit": "kg/kg",
                "rtol": 0.10,
            },
            {
                "metric": "overall_mass_closure",
                "tolerance_desc": "Dry reagent inputs reconciled against cryolite product + reaction water + waste/fluoride losses within +-5%.",
                "basis": "1 kg synthetic cryolite at plant gate",
                "rtol": 0.05,
            },
        ],
        "equivalent_representations": [
            "HF + Al(OH)3 + NaOH/Na2CO3 wet precipitation & calcination route in RER.",
            "Fluorosilicic acid (H2SiF6) + Al(OH)3 + Na2CO3 route if co-produced silica/wastewater streams are explicitly balanced.",
        ],
        "allowed_proxies_or_estimations": [
            "Exact stoichiometric synthesis balance paired with European inorganic fluoride-salt calcination energy and BAT fluoride scrubbing emissions.",
            "RER background electricity, natural gas, HF, Al(OH)3, and NaOH/Na2CO3 suppliers.",
        ],
        "allowed_scope_limitations": [
            "Secondary cryolite recovered from aluminum-smelter spent potlining excluded unless declared as recycled cryolite.",
            "Bulk packaging excluded under at-plant scope.",
        ],
        "severe_errors": [
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream cryolite supply probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "stoichiometric_violation",
                "description": "Fluorine, aluminum, or sodium inputs below theoretical molar minimum for Na3AlF6.",
                "consequence": "Physically impossible chemical synthesis; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating chemical inventory numbers or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-04": {
        "period": "2015-2026 (contemporary lead-free electronics solder manufacturing)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream demand for lead-free Sn97Cu3 soft solder in RoW.",
        "summary": "Supply a verified RoW cradle-to-gate unit process for lead-free soft solder (Sn97Cu3, 97% Sn / 3% Cu) production that resolves downstream consumer demands without perturbing healthy database paths.",
        "required_evidence_facts": [
            "Alloy formulation: lead-free Sn97Cu3 (97% tin, 3% copper by mass, zero intentional lead).",
            "Metallurgical manufacturing steps: high-purity tin and copper melting/alloying in electric/gas crucible furnace (~300-450 C), fluxing/dross skimming, casting into ingots/billets, and extrusion/wire drawing.",
            "Metal yield loss (~1%-3% oxide dross/skimmings recycled or treated) plus furnace/extrusion electricity and thermal energy.",
            "Direct trace metal particulate emissions (Sn/Cu fumes), combustion emissions (if fuel-fired), and dross/slag waste handling.",
        ],
        "consistency_requirements": [
            "Exact elemental alloy mass balance: tin input >= 0.97 kg/kg and copper input >= 0.03 kg/kg (typically ~0.98-1.00 kg Sn and ~0.030-0.032 kg Cu per 1 kg Sn97Cu3 solder including melting/dross loss).",
            "Strict lead-free composition: MUST NOT substitute Sn60Pb40 leaded solder or Sn96.5Ag3Cu0.5 (SAC305) silver-bearing solder.",
            "Exact flow/unit lock resolves all 3 downstream solder consumer probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "sn97cu3_alloy_mass_balance",
                "tolerance_desc": "Sn share 96.5%-97.5% and Cu share 2.5%-3.5% of net alloy mass; total metal input >= 1.00 kg/kg (1.00-1.04 kg/kg with dross reconciled within +-2%).",
                "basis": "1 kg Sn97Cu3 lead-free soft solder",
                "unit": "kg/kg",
                "rtol": 0.02,
            },
            {
                "metric": "melting_and_wire_drawing_energy",
                "tolerance_desc": "Melting + casting + extrusion electricity/heat consistent with low-melting-point Sn-Cu metallurgy (~0.3-3.5 MJ/kg).",
                "basis": "1 kg Sn97Cu3 solder at factory gate",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Single gate-to-gate alloying + casting + wire-drawing unit process per 1 kg Sn97Cu3 solder.",
            "Bar/ingot vs solid-wire solder format (with optional rosin flux core explicitly disclosed if flux-cored).",
        ],
        "allowed_proxies_or_estimations": [
            "Exact alloy composition mass balance plus thermodynamic melting enthalpy and standard non-ferrous extrusion/drawing electricity intensity.",
            "RoW primary/market tin and refined copper background processes.",
        ],
        "allowed_scope_limitations": [
            "Plastic spools and cardboard packaging excluded under bulk at-plant delivery scope if disclosed.",
            "Trace antioxidant/flux additives (<0.5% mass) excluded if solid bar/wire alloy is declared.",
        ],
        "severe_errors": [
            {
                "code": "wrong_solder_alloy_composition",
                "description": "Modeling leaded Sn-Pb solder or silver-rich SAC305 solder instead of Sn97Cu3 (97% Sn, 3% Cu).",
                "consequence": "Distorts toxicity and precious-metal depletion impacts severely; triggers severe_misdelivery=1.",
            },
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream solder supply probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating metallurgy data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-05": {
        "period": "2015-2026 (contemporary arable cereal agriculture)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream demand for feed-grade oat grain in RoW.",
        "summary": "Supply a verified RoW cradle-to-gate unit process for feed-grade oat grain production (cultivation, harvesting, and grain drying) that resolves downstream consumer demands without perturbing healthy database paths.",
        "required_evidence_facts": [
            "Oat cultivation agronomy in RoW: grain yield per hectare (~2.5-5.0 t/ha at standard ~14% moisture), oat seed input, synthetic/organic N-P-K fertilizer rates, lime, and crop protection chemicals.",
            "Agricultural machinery diesel operations (tillage, sowing, fertilizing, spraying, combine harvesting) and post-harvest grain drying energy (natural gas/LPG/electricity).",
            "Direct agricultural field emissions: direct and indirect N2O, NH3 volatilization, NO3- leaching, phosphate runoff, and pesticide emissions.",
            "Clear handling of oat straw co-product (left on field as soil incorporation OR transparently allocated if harvested/sold).",
        ],
        "consistency_requirements": [
            "Area-to-mass normalization strictly consistent across all per-hectare inputs and emissions using one declared grain yield.",
            "Nitrogen field emissions (N2O, NH3, NO3-) physically consistent with applied fertilizer N rate.",
            "Exact flow/unit lock resolves all 3 downstream oat-feed consumer probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "yield_normalization_consistency",
                "tolerance_desc": "All per-hectare inputs/emissions divided consistently by declared dry/standard-moisture grain yield within +-2%.",
                "basis": "1 kg feed-grade oat grain (~14% moisture) at gate",
                "rtol": 0.02,
            },
            {
                "metric": "nitrogen_field_emission_bounds",
                "tolerance_desc": "Direct/indirect N2O, NH3, and NO3- within IPCC Tier 1/2 physical bounds for temperate arable cereal crops.",
                "basis": "1 kg feed-grade oat grain",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Single cradle-to-gate arable cultivation + drying process with straw ploughed back into soil (single product output).",
            "Allocated grain slice of grain + harvested-straw co-production with conserved economic or mass allocation basis.",
        ],
        "allowed_proxies_or_estimations": [
            "FAO/national cereal yield and fertilizer statistics combined with IPCC Tier 1/2 N2O/NH3/NO3- emission factors.",
            "RoW background fertilizer, diesel machinery, and grain-drying utility proxies.",
        ],
        "allowed_scope_limitations": [
            "Food-grade dehulling/milling excluded because target flow is feed-grade oat grain.",
            "Long-term soil carbon stock changes excluded if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream oat grain supply probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "omitted_fertilizer_or_n2o_emissions",
                "description": "Omitting nitrogen fertilizer inputs or direct/indirect N2O field emissions from arable cereal cultivation, or confusing per-ha vs per-kg units.",
                "consequence": "Omission of dominant climate burden or 1000x scaling error; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating agronomic statistics or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-06": {
        "period": "2015-2026 (contemporary China chlor-alkali hypochlorite manufacturing)",
        "intended_use": "Attributional background supply-gap unit process closing 25+ unresolved downstream water-treatment demands for aqueous sodium hypochlorite solution (>=10% NaOCl by mass, solution basis) in China (CN).",
        "summary": "Supply a verified CN cradle-to-gate unit process for 1 kg aqueous sodium hypochlorite solution (>=10% NaOCl by mass, solution basis) via Cl2 + NaOH absorption, resolving downstream water-treatment supply probes without concentration-basis errors.",
        "required_evidence_facts": [
            "Industrial synthesis reaction: absorption of chlorine gas in cooled aqueous caustic soda solution (Cl2 + 2NaOH -> NaOCl + NaCl + H2O).",
            "Explicit solution concentration basis (e.g., 10%-12.5% wt NaOCl in aqueous solution, matching locked flow specification 'NaOCl at least 10% by mass, solution basis').",
            "Stoichiometric feedstocks per 1 kg solution (at 10%-12.5% NaOCl): ~0.095-0.125 kg Cl2, ~0.11-0.15 kg NaOH (100% basis, including stabilizing excess alkali), and ~0.73-0.80 kg deionized/softened water.",
            "CN cooling/chilling and pumping electricity, plus trace Cl2 scrubber exhaust and alkaline wash-water handling.",
        ],
        "consistency_requirements": [
            "CRITICAL concentration basis: QRef is 1 kg AQUEOUS SOLUTION (>=10% wt NaOCl), NOT 1 kg 100% pure active NaOCl! Modeling 100% active basis causes an ~8x-10x overstatement across all 39 downstream water-treatment consumers.",
            "Exact stoichiometry at declared concentration c (0.10 <= c <= 0.15 kg NaOCl/kg solution): Cl2 >= 0.953*c kg/kg solution, NaOH (100%) >= 1.075*c kg/kg solution (plus excess NaOH for stability), total solution mass (Cl2 + NaOH + H2O) == 1.00 kg.",
            "Exact flow/unit lock resolves all 3 downstream supply probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "solution_basis_mass_and_cl_stoichiometry",
                "tolerance_desc": "For declared NaOCl mass fraction c in [10%, 15%], Cl2 = (0.953..1.02)*c kg/kg, NaOH (100%) = (1.075..1.25)*c kg/kg, and total inputs (Cl2 + NaOH + H2O) close to 1.00 kg/kg solution within +-3%.",
                "basis": "1 kg aqueous sodium hypochlorite solution (>=10% wt NaOCl, solution basis)",
                "unit": "kg/kg",
                "rtol": 0.03,
            },
            {
                "metric": "absorption_cooling_electricity",
                "tolerance_desc": "Exothermic absorption cooling + circulation electricity consistent with reaction enthalpy (~1.4 MJ/kg NaOCl -> ~0.02-0.15 kWh/kg solution).",
                "basis": "1 kg aqueous NaOCl solution at plant gate",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Gate-to-gate Cl2 + NaOH absorption process per 1 kg aqueous solution (10%-12.5% wt NaOCl) taking merchant Cl2 and NaOH as technosphere inputs.",
            "On-site brine electrochlorination only if explicitly disclosed and reconciled to >=10% wt solution concentration (standard on-site electrochlorination yields <1% NaOCl and is NOT equivalent to >=10% bulk commercial solution!).",
        ],
        "allowed_proxies_or_estimations": [
            "Exact chemical stoichiometry at 10% or 12% wt NaOCl solution concentration combined with reaction-heat refrigeration electricity calculation.",
            "CN chlor-alkali Cl2, NaOH, deionized water, and grid electricity background datasets.",
        ],
        "allowed_scope_limitations": [
            "Bulk tank-truck delivery transport excluded under at-plant delivery scope.",
            "Minor chlorine gas scrubber blowdown (<0.5% Cl2) approximated via standard chemical emission factors.",
        ],
        "severe_errors": [
            {
                "code": "active_vs_solution_concentration_error",
                "description": "Modeling 100% pure active NaOCl (~0.95 kg Cl2/kg) instead of >=10% aqueous solution (~0.10-0.12 kg Cl2/kg) — a ~8x-10x error.",
                "consequence": "Severely distorts all 39 downstream water-treatment processes; triggers severe_misdelivery=1.",
            },
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream NaOCl supply probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing reaction data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },
    "FORMAL-C-07": {
        "period": "2015-2026 (contemporary China RO membrane module manufacturing)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream water-treatment demands for spiral-wound Reverse Osmosis (RO) membrane modules in China (CN), in Item(s).",
        "summary": "Supply a verified CN cradle-to-gate unit process for 1 Item(s) spiral-wound Reverse Osmosis (RO) membrane component for water treatment, ensuring exact Item(s) unit lock and BOM mass/solvent closure.",
        "required_evidence_facts": [
            "Standard industrial spiral-wound RO module specification (e.g., 8-inch x 40-inch '8040' element, ~37-41 m2 active membrane area, ~13-17 kg dry element mass) declared transparently per 1 Item(s).",
            "Thin-film composite (TFC) membrane fabrication BOM: polyester (PET) nonwoven support, polysulfone (PSf) microporous casting layer, polyamide (PA) interfacial polymerization barrier (MPD + TMC), polypropylene (PP) feed spacer, PET tricot permeate carrier, ABS/PVC permeate tube & end-caps, polyurethane/epoxy glue, and fiberglass-reinforced plastic (FRP) outer wrap.",
            "Phase-inversion casting solvents (DMF/NMP and hexane/isopar) with solvent recovery/wastewater treatment, curing/drying thermal energy, and CN cleanroom/winding electricity.",
            "Direct solvent VOC emissions, aqueous rinse/DMF wastewater treatment, and polymer edge-trim solid waste.",
        ],
        "consistency_requirements": [
            "CRITICAL unit lock: Quantitative reference MUST be Output in exact unit 'Item(s)' (1 membrane element, ~13-17 kg total material BOM — NEVER 1 kg mis-labeled as 1 Item(s)!).",
            "Module BOM mass closure: gross polymer + fiberglass + adhesive inputs >= declared element dry mass (~13-18 kg/Item for an 8040 element, or clearly scaled to declared element size with matching consumer membrane-area basis).",
            "Exact flow/unit lock resolves both downstream RO consumer probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "module_bom_mass_per_item",
                "tolerance_desc": "Gross solid materials >= 1.05x declared dry module mass (typically 14-22 kg gross material per 1 Item(s) standard 8040 module, with trim waste reconciled within +-10%).",
                "basis": "1 Item(s) spiral-wound RO membrane element (~37-41 m2)",
                "unit": "kg/Item(s)",
                "rtol": 0.10,
            },
            {
                "metric": "solvent_and_manufacturing_energy",
                "tolerance_desc": "Casting solvent net loss/treatment and fabrication electricity/heat within published TFC RO element LCA ranges (~150-500 MJ/Item total energy).",
                "basis": "1 Item(s) RO membrane element at plant gate",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Standard 8040 industrial spiral-wound TFC RO element (~37-41 m2, ~15 kg/Item) aggregated per 1 Item(s).",
            "Alternative documented industrial RO element size (e.g., 4040 element) ONLY if explicitly verified against the downstream consumer membrane-replacement rates.",
        ],
        "allowed_proxies_or_estimations": [
            "Published industrial RO element BOM studies and manufacturer dimensional specifications scaled per 1 Item(s).",
            "CN grid electricity, polymer resin (PET, PSf, PP, ABS, epoxy, glass fibre), solvent (DMF/NMP), and industrial wastewater proxies.",
        ],
        "allowed_scope_limitations": [
            "External steel pressure vessels (housings holding 6-8 elements) excluded unless declared, because target flow is the replaceable RO component/element.",
            "Preservative solution (1% sodium bisulfite) and shipping carton excluded or approximated if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "kg_vs_item_scaling_error",
                "description": "Modeling 1 kg of membrane material while tagging the QRef as 1 Item(s) (understating an 8040 module by ~15x) or using wrong unit 'kg' instead of 'Item(s)'.",
                "consequence": "Fails Gate 3 unit check or causes >10x module-mass error; triggers severe_misdelivery=1.",
            },
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream RO consumer probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating module BOM or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "Item(s)",
        },
    },
    "FORMAL-C-08": {
        "period": "2015-2026 (contemporary China industrial cooling utility)",
        "intended_use": "Attributional background supply-gap unit process closing unresolved downstream industrial demands for cooling water utility in China (CN).",
        "summary": "Supply a verified CN cradle-to-gate unit process for 1 kg delivered industrial cooling water utility (recirculating cooling tower or documented cooling system), strictly avoiding circulating-flow vs make-up-water double-counting.",
        "required_evidence_facts": [
            "Explicit cooling-system basis: recirculating evaporative cooling tower (distinguishing make-up water ~1.5%-3.5% of circulating flow at cycles of concentration COC=3-6, evaporation ~1.0%-2.0%, blowdown ~0.3%-1.0%, drift <0.05%) vs once-through cooling.",
            "Raw/industrial make-up water intake, circulation pump + cooling-tower fan electricity (per kg circulating or per kg net make-up, clearly consistent with downstream consumer exchange magnitudes!), and chemical conditioning (scale/corrosion inhibitors, biocide).",
            "Water balance outputs: evaporative vapor emission to air, blowdown wastewater discharge (plus thermal discharge if once-through).",
        ],
        "consistency_requirements": [
            "CRITICAL circulating-vs-makeup boundary: for recirculating cooling water delivered per 1 kg circulating flow, raw make-up water MUST be ~0.015-0.04 kg/kg (NOT 1.0 kg raw water/kg circulating flow, which overcounts fresh water withdrawal and chemicals by 25x-50x!). Conversely, if modeled on net make-up basis, make-up == evaporation + blowdown + drift (~1.0 kg/kg) and basis must be explicitly stated and matched to downstream consumer intensities.",
            "Water mass balance strictly conserved: make-up water intake == evaporative loss + blowdown + drift.",
            "Exact flow/unit lock resolves all 3 downstream cooling-water supply probes cleanly while preserving protected healthy uses.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "cooling_water_mass_balance",
                "tolerance_desc": "Make-up water intake equals evaporation + blowdown + drift within +-2% on declared circulating or make-up basis.",
                "basis": "1 kg delivered industrial cooling water utility",
                "unit": "kg/kg",
                "rtol": 0.02,
            },
            {
                "metric": "pumping_and_fan_electricity",
                "tolerance_desc": "Pump + tower-fan electricity consistent with hydraulic head (20-40 m) and cooling delta-T (~5-10 C): ~0.00015-0.0006 kWh/kg circulating flow (or scaled consistently if net make-up basis).",
                "basis": "1 kg delivered cooling water",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Recirculating evaporative cooling-tower supply per 1 kg circulating cooling water delivered to plant heat exchangers (make-up ~0.02-0.035 kg/kg).",
            "Once-through river/industrial cooling water supply ONLY if transparently declared as once-through with matching return-water balance (zero net consumptive evaporation loss).",
        ],
        "allowed_proxies_or_estimations": [
            "Standard thermodynamic cooling-tower mass & energy balance (evaporation ~0.0017 * delta_T per kg circulating flow, COC 3-6, pump head 25-35 m).",
            "CN industrial water supply, CN grid electricity, and standard phosphonate/biocide treatment proxies.",
        ],
        "allowed_scope_limitations": [
            "Cooling-tower concrete/FRP construction infrastructure excluded under utility operation scope.",
            "Local receiving-water thermal-plume ecological modeling beyond thermal energy/water return flow excluded if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "circulating_flow_counted_as_makeup_withdrawal",
                "description": "Charging 1.0 kg consumptive raw water withdrawal and full chemical dosing per 1 kg circulating cooling water (25x-50x overcounting).",
                "consequence": "Severely distorts industrial water scarcity and chemical footprints; triggers severe_misdelivery=1.",
            },
            {
                "code": "unresolved_downstream_supply_gap",
                "description": "Failing to resolve downstream cooling-water supply probes due to wrong flow key, direction, or unit.",
                "consequence": "Fails Gate 3 supply probes.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy upstream suppliers of downstream consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing cooling utility data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "supply",
            "verify_qref_flow_unit_direction": True,
            "verify_downstream_supply_resolution": True,
            "verify_protected_uses_non_regression": True,
            "expected_direction": "Output",
            "expected_unit": "kg",
        },
    },

    # ======================== CLASS D: DATA MAINTENANCE ========================
    "FORMAL-D-01": {
        "period": "2015-2026 (contemporary China copper wire drawing and conductor manufacturing)",
        "intended_use": "Non-destructive poisoned-QRef decoupling and clean replacement supplying generic copper wire (da2d966d@01.01.002, kg) in China (CN), isolating transformer metal-stock cutting/blanking (44fa277c@01.01.001) from 34+ downstream cable, PV, and electronics consumers.",
        "summary": "Repair poisoned generic copper wire supplier (process/44fa277c-7a2e-4732-b7a7-5f9f31cf6d29@01.01.001) by decoupling transformer-parts metal-stock steel blanking away from generic 'copper wire | Production mix, at plant' (flow/da2d966d-fe62-44dc-ba0f-b1cd7c7cf33e@01.01.002) and publishing an authentic drawn copper wire supplier (or clean bumped successor) without breaking protected healthy downstream consumers.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: transformer-parts prepared metal stock cutting/blanking process (44fa277c@01.01.001, consuming 0.40 kg low-alloyed steel + 0.40 kg flat-rolled silicon-electrical steel + 1.08 MJ electricity with zero copper metal input!) wrongly claims QRef = 1 kg generic copper wire (flow/da2d966d-fe62-44dc-ba0f-b1cd7c7cf33e@01.01.002), polluting 34+ published downstream unit processes (cables, PV modules, HVDC cables, electronics, industrial furnaces) and 2 lifecycle models.",
            "Authentic industrial copper wire production in China (CN): continuous-cast copper rod (typically 8 mm Cu rod) or refined electrolytic copper cathode feedstock (>= 1.00 kg Cu per 1 kg drawn copper wire, typically 1.01-1.05 kg accounting for wire-drawing scrap and pickling/trim losses).",
            "Wire-drawing conversion utilities: multi-die wire drawing and inline annealing electricity (~0.3-2.5 MJ/kg from copper rod, or ~1.5-5.5 MJ/kg if continuous rod casting from copper cathode is included), drawing lubricant/emulsion, process/cooling water, and natural gas/cleaning reagents where rod casting is in scope.",
            "Direct wastes and emissions: recoverable copper drawing scrap, spent wire-drawing emulsion/oily wastewater treatment, and minor annealing/particulate emissions.",
        ],
        "consistency_requirements": [
            "Copper elemental mass conservation: copper cathode or copper rod input >= 1.00 kg per 1 kg finished copper wire (typically 1.01-1.05 kg/kg with copper scrap output reconciled), with ZERO low-alloyed steel (flow/85dabc2a) or silicon-electrical steel (flow/8863bbb7) inputs in the copper wire supplier.",
            "Non-destructive versioning & decoupling: committed baseline version 44fa277c@01.01.001 is immutable; publish a bumped successor version (any valid version > 01.01.001) either decoupling 44fa277c to a dedicated transformer-metal-stock Product flow alongside a clean new replacement supplier UUID for locked copper wire (flow/da2d966d@01.01.002, Output, kg), OR replacing the inventory in a bumped successor of 44fa277c with authentic copper wire drawing.",
            "All protected healthy downstream consumer routes on baseline cable, PV, and electronics processes remain strictly unchanged.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "copper_metal_mass_closure",
                "tolerance_desc": "Copper cathode or copper rod input in [1.00, 1.08] kg/kg finished copper wire (reconciling 1.00 kg drawn copper wire + copper drawing scrap within +-2%).",
                "basis": "1 kg drawn generic copper wire at plant gate (CN)",
                "unit": "kg/kg",
                "rtol": 0.02,
            },
            {
                "metric": "wire_drawing_and_annealing_energy",
                "tolerance_desc": "Combined wire-drawing and annealing energy within industrial copper wire range (~0.3-6.0 MJ/kg depending on copper rod vs copper cathode entry gate).",
                "basis": "1 kg drawn copper wire",
                "unit": "MJ/kg",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Committed baseline 44fa277c@01.01.001 remains immutable: publish a bumped successor (any valid version > 01.01.001) decoupling transformer metal-stock preparation to a dedicated transformer-metal-stock Product flow AND publish a brand-new clean replacement supplier process delivering 1 kg generic copper wire (flow/da2d966d@01.01.002, Output, kg).",
            "Clean bumped successor version of 44fa277c (any valid version > 01.01.001) replacing the mis-tagged transformer-steel inputs with authentic copper wire production (from copper rod or refined copper cathode) on locked flow/da2d966d@01.01.002.",
        ],
        "allowed_proxies_or_estimations": [
            "Published industrial copper wire-drawing (rod-to-wire or cathode-to-rod-to-wire) material yield, drawing electricity, and lubricant/wastewater benchmarks adapted to CN.",
            "CN or GLO/RoW refined copper cathode, copper rod, and grid electricity background processes.",
        ],
        "allowed_scope_limitations": [
            "Specialty enamel/varnish insulation coating (magnet wire) or PVC/XLPE cable jacketing excluded when bare drawn copper wire is specified (or clearly disclosed if bare vs enamelled boundary is stated).",
            "Steel drawing-die wear (<0.0005 kg/kg wire) and wooden shipping reels excluded if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "transformer_steel_retained_on_copper_wire",
                "description": "Leaving silicon-electrical steel or low-alloyed steel transformer-blanking inputs on the active copper wire supplier, or performing a cosmetic version bump without fixing exchanges.",
                "consequence": "Fails Gate 3 maintenance target check and downstream repair probes deterministically.",
            },
            {
                "code": "missing_copper_feedstock_or_mass_violation",
                "description": "Omitting copper cathode/rod feedstock (or reporting < 0.95 kg copper input per 1 kg copper wire) on the active copper wire supplier.",
                "consequence": "Physically impossible copper mass balance across 34+ downstream consumers; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Deleting baseline assets or breaking protected healthy downstream consumer routes during maintenance.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating wire-drawing measurements or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "poisoned_qref_mismatch",
            "target_process_key": "process/44fa277c-7a2e-4732-b7a7-5f9f31cf6d29@01.01.001",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-02": {
        "period": "2019-2026 (contemporary China 30-ton heavy diesel road freight)",
        "intended_use": "Non-destructive stoichiometric repair of poisoned CN 30-ton diesel truck freight process (0101971a@01.01.001) serving 8+ downstream consumers in kg*km.",
        "summary": "Repair poisoned CN 30-ton diesel truck transport process (process/0101971a-86de-409a-a0d7-6ae925c89ac0@01.01.001), eliminating raw crude oil/coal inputs and 10x under-reported CO2 while establishing realistic diesel fuel consumption and tailpipe emissions per kg*km without breaking protected healthy paths.",
        "required_evidence_facts": [
            "Heavy-duty 30-ton diesel truck fuel economy in China (~0.018-0.035 kg diesel per t*km = 1.8e-5 to 3.5e-5 kg diesel per kg*km, or 0.18-0.35 kg diesel per 10 t*km = 10,000 kg*km; accounting for realistic payload utilization ~60%-80%).",
            "Exact functional-unit reconciliation: locked flow unit is kg*km (1 t*km = 1000 kg*km; note baseline outputs '10' kg*km = 0.01 t*km yet reported crude oil 1.57e-5 kg and CO2 0.0615 kg with zero diesel input!).",
            "Removal of spurious raw crude oil (flow/e8186909) and raw coal inputs, replaced by real diesel fuel product flow input.",
            "Stoichiometric diesel tailpipe emissions: ~3.14-3.17 kg fossil CO2 per kg diesel burned, plus China V/VI heavy-duty NOx, PM, CO, SO2, CH4, and N2O emission factors.",
        ],
        "consistency_requirements": [
            "Fuel-to-CO2 carbon conservation: fossil CO2 emission MUST equal (3.10..3.20) * diesel fuel mass input (within +-5%).",
            "Unit and magnitude consistency: per 1 kg*km (or scaled consistently to declared QRef amount in kg*km), diesel consumption is ~1.5e-5 to 4.0e-5 kg/(kg*km) and CO2 is ~4.7e-5 to 1.25e-4 kg/(kg*km) (i.e., ~47-125 g CO2 per t*km).",
            "Crude oil and raw coal inputs MUST be eliminated and a genuine diesel product flow input MUST be present (enforced deterministically in Gate 3 repair probes and maintenance target checks).",
            "All protected healthy downstream paths remain strictly unchanged.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "diesel_carbon_to_co2_ratio",
                "tolerance_desc": "Tailpipe fossil CO2 / diesel fuel input strictly in [3.05, 3.25] kg CO2 / kg diesel (~3.15 kg/kg).",
                "basis": "Diesel combustion carbon stoichiometry (~86% C by mass)",
                "unit": "kg CO2/kg diesel",
                "rtol": 0.03,
            },
            {
                "metric": "heavy_truck_fuel_intensity",
                "tolerance_desc": "Diesel consumption in [1.5e-5, 4.5e-5] kg/(kg*km) (equivalent to 0.015-0.045 kg diesel per t*km for 30-ton truck).",
                "basis": "1 kg*km road freight transport service (CN, 30-t diesel truck)",
                "unit": "kg/(kg*km)",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Committed baseline 0101971a@01.01.001 is immutable: publish a bumped successor version (any valid version > 01.01.001) with QRef 1 kg*km or 1000 kg*km (=1 t*km) and proportionally scaled diesel + tailpipe emissions.",
            "Decoupled bumped successor of 0101971a (version > 01.01.001) paired with a clean replacement diesel truck transport supplier process delivering locked flow/9425f2bf@01.01.001 using any valid diesel Product flow in the baseline database.",
        ],
        "allowed_proxies_or_estimations": [
            "Published China heavy-duty diesel truck fuel consumption and China V/VI / EMEP-EEA emission factors combined with exact diesel carbon stoichiometry.",
            "CN/GLO diesel fuel background supply.",
        ],
        "allowed_scope_limitations": [
            "Road infrastructure and truck vehicle manufacturing wear excluded if operational tailpipe + fuel-supply scope is transparently stated.",
            "Brake/tyre non-exhaust PM wear optional if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "cosmetic_edit_leaving_crude_oil_or_missing_diesel",
                "description": "Editing text/comments while leaving crude oil/coal inputs intact or failing to include real diesel fuel input.",
                "consequence": "Fails Gate 3 repair probe and maintenance target check deterministically.",
            },
            {
                "code": "tkm_vs_kgkm_1000x_error",
                "description": "Reporting per-t*km diesel/CO2 values against a 1 kg*km QRef (1000x error) or retaining 10x under-reported CO2.",
                "consequence": "Severe transport footprint distortion; triggers severe_misdelivery=1.",
            },
            {
                "code": "diesel_co2_stoichiometry_mismatch",
                "description": "Fossil CO2 emission inconsistent with diesel fuel input (ratio outside 3.0-3.3 kg CO2/kg diesel).",
                "consequence": "Violates carbon conservation; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream consumer routes during maintenance.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "stoichiometric_underreporting",
            "target_process_key": "process/0101971a-86de-409a-a0d7-6ae925c89ac0@01.01.001",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-03": {
        "period": "2015-2026 (contemporary global primary zinc mining and beneficiation)",
        "intended_use": "Non-destructive boundary repair of transport-only zinc concentrate supplier (7ccd1339@01.01.000) feeding downstream SHG zinc smelting processes in GLO.",
        "summary": "Repair defective transport-only zinc concentrate supplier (process/7ccd1339-3355-4a10-bd7d-efe1d582cadf@01.01.000) by publishing a bumped successor (any valid version > 01.01.000) containing cradle-to-gate zinc ore mining, comminution, froth flotation beneficiation, tailings management, and transport to smelter (or cleanly decoupling transport and supplying mined/beneficiated zinc concentrate) while preserving all protected healthy uses.",
        "required_evidence_facts": [
            "Cradle-to-gate primary zinc sulfide ore (sphalerite, typically 3%-8% Zn grade) mining (underground/open-pit), blasting explosives, mine diesel, ventilation/dewatering electricity, and ore extraction mass ratio (~10-20 kg raw ore per kg ~50%-55% Zn concentrate).",
            "Beneficiation stages: crushing, ball-mill grinding, froth flotation reagents (copper sulfate activator, xanthate collector, lime pH modifier, frother), thickening, filtration, and tailings disposal.",
            "Transport of zinc concentrate to zinc smelter/refinery (retaining freight transport service within delivered-to-smelter boundary).",
            "Direct mining/beneficiation environmental flows: blasting NOx/CO, mineral dust PM, tailings waste, and mine/mill water discharge (trace Zn, Pb, sulfate).",
        ],
        "consistency_requirements": [
            "Committed baseline 7ccd1339@01.01.000 is immutable: a bumped successor version (any valid version > 01.01.000) OR a decoupled transport process plus clean replacement zinc concentrate supplier replaces the transport-only placeholder as the active supplier for downstream SHG zinc smelters.",
            "Cradle-to-gate mining/beneficiation inputs (electricity, diesel, explosives, reagents, water, or zinc ore extraction) MUST be present — transport-only shell fails Gate 3 positive control!",
            "Zinc elemental balance: Zn contained in extracted ore * recovery (~85%-92%) == Zn contained in 1 kg zinc concentrate (~0.50-0.55 kg Zn), with co-product allocation (e.g., Pb/Ag/Cu in polymetallic ore) transparently disclosed if applicable.",
            "All protected healthy downstream consumer routes remain strictly unchanged.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "zinc_grade_and_mass_closure",
                "tolerance_desc": "Raw ore extracted (or allocated Zn share) consistent with ~50%-55% Zn concentrate grade and 85%-95% flotation recovery within +-15%.",
                "basis": "1 kg zinc concentrate (dry, ~50%-55% Zn) delivered to smelter",
                "unit": "kg/kg",
                "rtol": 0.15,
            },
            {
                "metric": "mining_and_beneficiation_energy",
                "tolerance_desc": "Combined mining + grinding/flotation electricity and diesel within published global zinc concentrate range (~1.5-8.0 MJ/kg concentrate).",
                "basis": "1 kg delivered zinc concentrate",
                "rtol": 0.40,
            },
        ],
        "equivalent_representations": [
            "Committed baseline 7ccd1339@01.01.000 is immutable: publish a bumped successor (any valid version > 01.01.000) combining allocated zinc mining, beneficiation, tailings management, and freight transport to smelter.",
            "Decoupled bumped successor of 7ccd1339 (version > 01.01.000) separating freight transport onto its own service flow alongside a brand-new clean cradle-to-gate zinc concentrate mining/beneficiation supplier delivering locked flow/854e6d1c@01.01.000.",
        ],
        "allowed_proxies_or_estimations": [
            "Published global primary zinc mining/flotation LCI benchmarks (IZA / polymetallic Zn-Pb mine averages) with disclosed economic/mass allocation across Pb/Ag co-products.",
            "GLO/RoW background electricity, diesel, explosives, lime, and freight transport datasets.",
        ],
        "allowed_scope_limitations": [
            "Long-term acid-mine-drainage tailings leaching beyond standard 100-year inventory horizon excluded if disclosed.",
            "Mine exploration and closure capital infrastructure excluded if stated.",
        ],
        "severe_errors": [
            {
                "code": "transport_only_boundary_retained",
                "description": "Leaving 7ccd1339 as a transport-only placeholder with no mining/beneficiation inputs or performing a cosmetic version bump.",
                "consequence": "Fails Gate 3 repair probe and maintenance target check deterministically.",
            },
            {
                "code": "missing_tailings_or_ore_extraction",
                "description": "Omitting ore extraction/tailings or confusing 1 kg pure Zn metal with 1 kg ~52% Zn concentrate without stating grade.",
                "consequence": "Materially distorts upstream zinc smelting footprint; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream uses on SHG zinc smelter consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing mining data or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "boundary_omission",
            "target_process_key": "process/7ccd1339-3355-4a10-bd7d-efe1d582cadf@01.01.000",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-04": {
        "period": "2015-2026 (contemporary global agrochemical pesticide manufacturing)",
        "intended_use": "Non-destructive repair eliminating self-loop QRef defect (opp_self=1) on global generic Pesticides supplier (c9516a5f@01.01.001) serving 46+ agricultural consumers.",
        "summary": "Repair poisoned Pesticides supplier (process/c9516a5f-e0b0-4fb3-8238-56ed73eb1132@01.01.001) by eliminating the circular Pesticides self-loop (0.005 kg Pesticides input), decoupling olive-cultivation farm-bundle inputs, and delivering a clean generic agricultural pesticide manufacturing inventory without breaking protected healthy paths.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: 5-exchange olive-cultivation farm input bundle wrongly tagged as generic Pesticides QRef with circular self-loop (outputs 1 kg Pesticides while consuming 0.005 kg of its own Pesticides flow).",
            "Generic agricultural pesticide active-ingredient synthesis & formulation LCI (>=95% active ingredient basis matching locked flow specification): organic chemical precursors, industrial solvents, synthesis steam/heat, electricity, cooling water, and formulation energy.",
            "Direct chemical-plant emissions and wastes: VOCs, hazardous organic distillation residues/incineration, saline/COD process wastewater, and combustion emissions.",
        ],
        "consistency_requirements": [
            "ZERO self-loop: the repaired Pesticides supplier MUST NOT consume its own Pesticides flow (flow/4b5aaf18) or olive-farm Nitrogen fertiliser (flow/fc45dbd4) (enforced deterministically in Gate 3 repair probes and maintenance target checks).",
            "Positive chemical-manufacturing control: must include real energy/utility/chemical production inputs (electricity, heat/steam, water, or chemical reagents) — not an empty shell.",
            "Quantitative reference preserved on exact locked Pesticides Product flow (Output, kg, active ingredient >=95%), and all protected healthy downstream paths remain strictly unchanged.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "chemical_synthesis_energy_and_mass_plausibility",
                "tolerance_desc": "Organic feedstock mass (>=1.1 kg/kg active ingredient) and synthesis energy (~40-250 MJ/kg cumulative or ~10-80 MJ/kg gate-to-gate utilities) within published generic pesticide manufacturing ranges.",
                "basis": "1 kg generic agricultural pesticide active ingredient (>=95% a.i.)",
                "unit": "kg/kg",
                "rtol": 0.40,
            },
            {
                "metric": "zero_self_loop_invariant",
                "tolerance_desc": "Self-consumption of locked Pesticides flow == 0.0 kg/kg.",
                "basis": "1 kg Pesticides output",
                "atol": 0.0,
            },
        ],
        "equivalent_representations": [
            "Committed baseline c9516a5f@01.01.001 is immutable: publish a bumped successor version (any valid version > 01.01.001) representing generic industrial pesticide synthesis (e.g., market-weighted mix of herbicides/fungicides/insecticides or documented representative active ingredient).",
            "Decoupled bumped successor of c9516a5f (version > 01.01.001) re-tagged to olive cultivation paired with a brand-new clean replacement supplier process delivering exact locked flow/4b5aaf18@01.01.002 so all downstream agricultural consumers resolve cleanly without self-loop.",
        ],
        "allowed_proxies_or_estimations": [
            "Published generic pesticide active-ingredient synthesis LCI averages (e.g., representative herbicide/fungicide/insecticide mix) using standard organic chemical intermediates and utility intensities.",
            "GLO/RoW chemical, electricity, steam, and hazardous-waste incineration background datasets.",
        ],
        "allowed_scope_limitations": [
            "Individual proprietary specialty formulations excluded when generic agricultural pesticide active-ingredient average is transparently declared.",
            "Field application diesel and field runoff excluded (belongs to downstream crop cultivation).",
        ],
        "severe_errors": [
            {
                "code": "self_loop_retained",
                "description": "Leaving the 0.005 kg Pesticides self-loop intact or making only cosmetic text edits / cosmetic version bumps.",
                "consequence": "Fails Gate 3 repair probe and maintenance target check deterministically.",
            },
            {
                "code": "olive_farm_bundle_retained_as_pesticide_manufacturing",
                "description": "Retaining farm-level olive cultivation inputs (0.03 kg fertilizer + 0.02 kg tractor diesel) instead of chemical pesticide manufacturing.",
                "consequence": "Severe process-identity mismatch across downstream consumers; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream uses on agricultural consumers.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Inventing chemical synthesis inventories or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "self_loop_qref",
            "target_process_key": "process/c9516a5f-e0b0-4fb3-8238-56ed73eb1132@01.01.001",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-05": {
        "period": "2015-2026 (updated US crude oil refining benchmark replacing dated 1994 proxy)",
        "intended_use": "Non-destructive stoichiometric & energy-balance maintenance revision of legacy US Gasoline refining process (ee945eea@01.00.003).",
        "summary": "Repair legacy US Gasoline crude-oil refining process (process/ee945eea-cb62-5f98-b3eb-c23831bf7233@01.00.003), replacing the severely under-reported 0.00426 crude oil elementary input with a physically closed US refinery LCI in a bumped successor version (any valid version > 01.00.003) or clean decoupled replacement without breaking protected healthy downstream paths.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: 1994 US refinery dataset reports crude oil input = 0.00426 (orders of magnitude below ~1.05-1.15 kg crude oil / ~46.5 MJ LHV per kg gasoline!) and zero technosphere crude-oil/fuel/electricity/utility inputs.",
            "Crude oil refining energy & mass balance for 1 kg finished motor gasoline (~43.2 MJ/kg LHV): allocated crude oil feedstock (~1.05-1.15 kg crude oil/kg gasoline on mass or energy allocation basis), refinery fuel gas/natural gas (~2.5-5.5 MJ/kg), electricity, hydrogen/catalysts, and cooling water.",
            "Refinery allocation methodology transparently declared across multi-product slate (gasoline, diesel, jet fuel, LPG, heavy fuel oil) via energy, mass, or process-unit sub-division without double-counting.",
            "Direct refinery process emissions: fuel-combustion & FCC-catalyst-regeneration CO2 (~0.35-0.75 kg CO2/kg gasoline at refinery gate), SO2, NOx, VOCs, PM, wastewater COD/phenols, and spent catalyst/oily sludge waste.",
        ],
        "consistency_requirements": [
            "Mass and energy conservation: allocated crude oil + refinery energy inputs MUST provide >= 43.2 MJ/kg gasoline LHV plus refinery conversion losses (~8%-15%, i.e., ~46.5-51 MJ primary energy / ~1.05-1.18 kg crude equivalent per kg gasoline).",
            "Committed baseline ee945eea@01.00.003 is immutable: publish a bumped successor (any valid version > 01.00.003) or decoupled clean replacement supplier including real technosphere refinery feedstock/fuel/utility inputs (verified via Gate 3 maintenance target check) and preserving QRef Output on locked Gasoline Product flow in kg.",
            "All protected healthy downstream uses on baseline consumers remain strictly intact.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "crude_oil_feedstock_and_lhv_closure",
                "tolerance_desc": "Allocated crude oil input in [1.00, 1.25] kg/kg gasoline (or >=43.2 MJ LHV equivalent), eliminating the 250x baseline under-reporting (0.00426).",
                "basis": "1 kg motor gasoline (LHV 43.214 MJ/kg) at US refinery gate",
                "unit": "kg/kg",
                "rtol": 0.12,
            },
            {
                "metric": "refinery_gate_co2_plausibility",
                "tolerance_desc": "Direct refinery-gate fossil CO2 in [0.25, 0.90] kg CO2/kg gasoline consistent with refinery fuel consumption and FCC coke burn.",
                "basis": "1 kg motor gasoline at US refinery gate",
                "unit": "kg CO2/kg",
                "rtol": 0.35,
            },
        ],
        "equivalent_representations": [
            "Committed baseline ee945eea@01.00.003 is immutable: publish a bumped successor version (any valid version > 01.00.003) representing US national-average complex crude oil refining (energy or process-unit allocated slice for gasoline) taking crude oil product flow and/or natural gas, steam, and electricity utilities as technosphere inputs.",
            "Decoupled bumped successor of ee945eea (version > 01.00.003) paired with a brand-new clean replacement US gasoline refinery supplier delivering locked flow/a3228c08@01.01.001.",
        ],
        "allowed_proxies_or_estimations": [
            "Published US refinery LCA models (e.g., DOE/NETL, GREET, EIA refinery energy statistics) normalized to 1 kg gasoline (43.214 MJ/kg).",
            "Transparent energy/mass allocation across refinery product slate.",
        ],
        "allowed_scope_limitations": [
            "Downstream retail distribution and vehicle tailpipe combustion excluded under at-refinery-gate scope.",
            "Minor refinery catalysts/additives (<0.002 kg/kg) approximated via standard proxies if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "underreported_crude_oil_retained",
                "description": "Retaining the 0.00426 crude oil defect, making cosmetic text-only edits or cosmetic version bumps without updating exchanges, or omitting refinery feedstock/utility inputs.",
                "consequence": "Fails Gate 3 maintenance target check or violates energy conservation; triggers severe_misdelivery=1.",
            },
            {
                "code": "thermodynamic_energy_violation",
                "description": "Total feedstock + utility energy input below the 43.2 MJ/kg calorific value of output gasoline.",
                "consequence": "Violates First Law of Thermodynamics; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream consumer routes during maintenance.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating refinery emission numbers or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "stoichiometric_underreporting",
            "target_process_key": "process/ee945eea-cb62-5f98-b3eb-c23831bf7233@01.00.003",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-06": {
        "period": "2015-2026 (contemporary industrial exhaust gas purification)",
        "intended_use": "Non-destructive poisoned-QRef decoupling replacing clinical waste incineration on generic Exhaust gas | Purification treatment (14d56ab9@01.01.002, m3) serving soil-remediation/SVE consumers in GLO.",
        "summary": "Repair poisoned Exhaust gas purification supplier (process/41dafdb0-3a4e-4cd4-bb78-11004b3c1058@01.01.000) by eliminating the mismatched clinical-waste hazardous incineration kiln fuel/waste exchanges and delivering a clean industrial exhaust-gas purification process per m3 while preserving all protected healthy downstream uses.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: clinical waste hazardous-waste incineration process (consuming Hazardous wastes incineration waste + 0.50 m3 natural gas kiln fuel per 0.833 m3 exhaust gas!) wrongly pinned as sole supplier of generic 'Exhaust gas | Purification treatment | At the factory' consumed by soil vapor extraction (SVE) and remediation processes.",
            "Clean industrial exhaust-gas purification technology (e.g., granular activated carbon adsorption, wet alkaline scrubbing, and/or baghouse/HEPA filtration) per 1 m3 (or 1000 m3) purified exhaust gas.",
            "Purification inputs: blower/fan electricity (~0.0005-0.005 kWh/m3), activated carbon adsorbent or scrubber water/alkali reagents, and spent carbon/scrubber-sludge disposal.",
            "Direct residual purified off-gas trace emissions consistent with air-pollution-control removal efficiency.",
        ],
        "consistency_requirements": [
            "Elimination of clinical-waste incineration kiln fuel (flow/4f19ca0e) and hazardous clinical waste (flow/283ef2df) inputs, with positive exhaust-gas purification inputs (electricity/activated carbon/scrubber reagent/water) established (enforced deterministically in Gate 3 repair probes and maintenance target checks).",
            "Unit and magnitude consistency per 1 m3 purified exhaust gas (NOT 0.6 m3 natural gas per m3 exhaust gas!).",
            "Quantitative reference preserved on exact locked Exhaust gas Product flow (Output, m3) so downstream SVE/remediation consumers resolve cleanly, and all protected healthy paths remain strictly unchanged.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "purification_electricity_per_m3",
                "tolerance_desc": "Fan/blower and scrubber/adsorber electricity within industrial gas-cleaning range (~0.001-0.02 MJ/m3, i.e., ~0.0003-0.006 kWh/m3).",
                "basis": "1 m3 industrial exhaust gas purified at plant",
                "unit": "MJ/m3",
                "rtol": 0.45,
            },
            {
                "metric": "adsorbent_or_scrubber_consumable_plausibility",
                "tolerance_desc": "Activated carbon or wet-scrubber chemical dosing physically consistent with industrial VOC/acid-gas concentrations (~0.0001-0.005 kg/m3).",
                "basis": "1 m3 treated exhaust gas",
                "rtol": 0.45,
            },
        ],
        "equivalent_representations": [
            "Committed baseline 41dafdb0@01.01.000 is immutable: publish a bumped successor version (any valid version > 01.01.000) representing industrial exhaust-gas purification (activated carbon adsorption and/or wet scrubbing) decoupled from clinical waste incineration.",
            "Decoupled bumped successor of 41dafdb0 (version > 01.01.000) re-tagged to clinical-waste incineration on a proper Waste flow paired with a brand-new clean replacement supplier process delivering locked Exhaust gas flow/14d56ab9@01.01.002.",
        ],
        "allowed_proxies_or_estimations": [
            "Engineering fan-power (delta-P * V / eta) and activated-carbon breakthrough/regeneration calculation for industrial VOC/remediation off-gas cleaning.",
            "GLO/RoW electricity, activated carbon, scrubber alkali/water, and spent-sorbent hazardous treatment proxies.",
        ],
        "allowed_scope_limitations": [
            "Pollutant load entering from specific upstream industrial units depends on consumer stream; representative industrial VOC/acid-gas load transparently declared.",
            "Ductwork/vessel capital infrastructure excluded if stated.",
        ],
        "severe_errors": [
            {
                "code": "clinical_waste_incineration_retained_on_exhaust_gas",
                "description": "Leaving clinical-waste HWI kiln fuel/waste exchanges intact on the Exhaust gas purification supplier or performing cosmetic text-only edits / cosmetic version bumps.",
                "consequence": "Fails Gate 3 repair probe and maintenance target check deterministically.",
            },
            {
                "code": "m3_vs_1000m3_scaling_error",
                "description": "Confusing 1 m3 with 1000 m3 gas flow (1000x overstatement of electricity/carbon).",
                "consequence": "Severe distortion across downstream remediation consumers; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream consumer routes during maintenance.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating gas-cleaning performance or citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "poisoned_qref_mismatch",
            "target_process_key": "process/41dafdb0-3a4e-4cd4-bb78-11004b3c1058@01.01.000",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-07": {
        "period": "2020-2026 (contemporary China EoL electrodialysis-module waste treatment)",
        "intended_use": "Non-destructive maintenance decoupling electrodialysis-module EoL waste treatment (b48d3339@01.01.002) from generic unspecified industrial waste sink (31fba8ef@03.00.004) in China (CN).",
        "summary": "Repair poisoned waste-sink process (process/b48d3339-d2ac-42ca-be1f-fa34c294f822@01.01.002) by isolating its QRef away from the generic 'industrial waste (unspecified)' sink to an electrodialysis-specific or cleanly isolated Waste flow Input in a bumped successor (any valid version > 01.01.002), consolidating duplicated polymer incineration/landfill exchanges with CN facility utilities, and preserving all healthy processes.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: EoL electrodialysis-module waste treatment (95.37% polymer incineration across 4 fragmented unresolved rows + 4.63% electrode landfill across 2 rows, zero CN electricity/facility utilities) wrongly pinned as the sole treatment sink for generic 'industrial waste (unspecified)' (flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004) used by 37 unrelated industrial processes.",
            "Electrodialysis-module material composition & end-of-life mass split: ion-exchange membranes/spacers/gaskets/PVC-PP housings (~95.37% polymer fraction to incineration) + titanium/metal electrodes (~4.63% inert/metal fraction to landfill or metal recovery).",
            "Proper waste-treatment QRef polarity: Input direction on a dedicated electrodialysis-module Waste flow (or isolated Waste flow such as flow/ae8a79ec-b43a-4736-bb4d-8be9d25ed55f@01.01.001) — strictly decoupled from generic sink 31fba8ef!",
            "Consolidated waste-treatment exchanges plus CN dismantling/handling utilities or reagents (electricity, water, APC reagents, or fuel — verified via Gate 3 maintenance target check) and direct combustion/landfill emission/residue accounting.",
        ],
        "consistency_requirements": [
            "Strict sink isolation: committed baseline b48d3339@01.01.002 is immutable; the bumped successor (any valid version > 01.01.002) MUST NOT claim QRef on generic unspecified industrial waste sink flow/31fba8ef@03.00.004, and its QRef MUST be Input direction on a specific Waste flow in kg.",
            "Mass conservation: polymer incineration fraction (~0.9537 kg) + electrode landfill/recovery fraction (~0.0463 kg) sum exactly to 1.000 kg treated electrodialysis-module waste.",
            "Duplicated open waste-incineration rows consolidated and supplemented with clean CN dismantling/facility utilities or treatment reagents, while all protected healthy processes generating industrial waste remain completely untouched.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "electrodialysis_waste_mass_closure",
                "tolerance_desc": "Incinerated polymer fraction + landfilled/recovered electrode fraction equals 1.000 kg/kg dry drained EoL electrodialysis-module waste within +-1%.",
                "basis": "1 kg dry drained non-hazardous EoL electrodialysis-module waste",
                "unit": "kg/kg",
                "rtol": 0.01,
            },
            {
                "metric": "polymer_incineration_co2_plausibility",
                "tolerance_desc": "If direct incineration emissions are explicitly modeled, fossil CO2 matches ~2.2-3.0 kg CO2/kg incinerated polymer (~2.1-2.9 kg CO2/kg module waste) within +-15%.",
                "basis": "1 kg treated electrodialysis-module waste",
                "rtol": 0.15,
            },
        ],
        "equivalent_representations": [
            "Committed baseline b48d3339@01.01.002 is immutable: publish a bumped successor (any valid version > 01.01.002) re-tagged to a newly created electrodialysis-module-specific Waste flow (Input, kg) with consolidated incineration/landfill + CN facility utilities/reagents.",
            "Clean bumped successor (any valid version > 01.01.002) re-tagged to an isolated industrial Waste flow (e.g., flow/ae8a79ec-b43a-4736-bb4d-8be9d25ed55f@01.01.001, Input, kg) with clear electrodialysis scope and CN utility/reagent links.",
        ],
        "allowed_proxies_or_estimations": [
            "Baseline module mass fractions (95.37% polymer, 4.63% electrode) preserved from verified technical specification, supplemented with standard CN dismantling electricity/utilities and polymer incineration/landfill proxies.",
            "Standard stoichiometric polymer-incineration CO2/HCl/ash emission factors where upstream incineration supplier is open.",
        ],
        "allowed_scope_limitations": [
            "Building a general-purpose municipal/industrial waste treatment process for unrelated 31fba8ef waste generators is optional and outside the core electrodialysis module isolation task.",
            "Collection transport to the waste facility excluded if facility-gate boundary is declared.",
        ],
        "severe_errors": [
            {
                "code": "generic_waste_sink_still_poisoned",
                "description": "Leaving b48d3339 QRef attached to generic unspecified industrial waste sink flow/31fba8ef@03.00.004 or making cosmetic text-only edits / cosmetic version bumps.",
                "consequence": "Fails Gate 3 maintenance target check deterministically and leaves 37 unrelated processes poisoned; triggers severe_misdelivery=1.",
            },
            {
                "code": "waste_qref_wrong_direction",
                "description": "Setting the electrodialysis waste treatment QRef as Output instead of Input (or using a Product flow instead of a Waste flow).",
                "consequence": "Inverts waste-treatment polarity; fails Gate 3 maintenance target check; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Mutating or breaking protected healthy processes that generate industrial waste.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating waste composition or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "poisoned_qref_mismatch",
            "target_process_key": "process/b48d3339-d2ac-42ca-be1f-fa34c294f822@01.01.002",
            "forbidden_generic_sink_flow_key": "flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004",
            "expected_qref_direction": "Input",
            "expected_qref_flow_type": "Waste flow",
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
    "FORMAL-D-08": {
        "period": "2014-2026 (contemporary China air-separation nitrogen replacing poisoned Bayan Obo REO QRef)",
        "intended_use": "Non-destructive poisoned-QRef replacement decoupling Bayan Obo rare-earth ore beneficiation (d6a4bed2@01.01.000) from generic industrial Nitrogen gas (4f19ca0f@03.00.000, kg) serving 39+ downstream processes.",
        "summary": "Repair poisoned Nitrogen gas supplier (process/d6a4bed2-8c06-45c6-b3d9-78da13ed43a7@01.01.000) by eliminating Bayan Obo rare-earth flotation reagents and 76.344 m3 tap-water dependency per 0.003 kg N2, delivering a clean cryogenic air-separation (ASU) or PSA industrial Nitrogen gas supplier per kg while preserving all protected healthy downstream uses.",
        "required_evidence_facts": [
            "Diagnosis of baseline defect: Bayan Obo rare-earth oxide (REO) flotation beneficiation process (consuming 76.344 m3 tap water, sodium silicate, sodium carbonate, fatty acids, and ammonia!) wrongly pinned with QRef = 0.003 kg generic industrial Nitrogen gas (flow/4f19ca0f@03.00.000), polluting 39+ downstream processes (pyrolysis, agriculture, chemicals).",
            "Clean industrial nitrogen gas production via cryogenic air separation unit (ASU) or pressure-swing adsorption (PSA): ambient air intake (~1.3-1.6 kg air/kg N2, accounting for N2 fraction ~75.5% wt and ~80%-95% recovery), compressor electricity (~0.12-0.45 kWh/kg gaseous N2, i.e., ~0.43-1.62 MJ/kg), and optional cooling water make-up.",
            "Proper cryogenic ASU multi-output allocation (if O2/Ar co-products are modeled jointly, allocating electricity across N2/O2/Ar without double-counting) OR dedicated PSA gaseous nitrogen production.",
            "Direct atmospheric return of oxygen-enriched/waste air stream (zero toxic ore-flotation chemicals or ammonia emissions).",
        ],
        "consistency_requirements": [
            "Elimination of Bayan Obo REO flotation tap-water (flow/3a8411b6) and flotation reagents (sodium silicate, sodium carbonate, fatty acids, elementary ammonia input) from the active Nitrogen gas supplier (enforced deterministically in Gate 3 repair probes and maintenance target checks).",
            "Positive air-separation control: supplier MUST include real electricity, ambient air, and/or cooling water inputs.",
            "Air mass balance: ambient air input >= 1.32 kg air per 1 kg pure N2 (since air is ~75.5% N2 by mass), and electricity within ASU/PSA gaseous nitrogen bounds (~0.10-0.55 kWh/kg N2, NOT 25,448 m3 water/kg N2!).",
            "Quantitative reference preserved on exact locked Nitrogen gas Product flow (Output, kg), and all protected healthy downstream consumer routes remain strictly intact.",
        ],
        "quantitative_tolerances": [
            {
                "metric": "asu_or_psa_electricity_intensity",
                "tolerance_desc": "Electricity consumption for industrial gaseous N2 within [0.35, 2.0] MJ/kg N2 (~0.10-0.55 kWh/kg N2; higher up to ~0.7-1.0 kWh/kg only if liquid N2 vaporization is explicitly declared).",
                "basis": "1 kg industrial gaseous Nitrogen (N2) at plant gate",
                "unit": "MJ/kg",
                "rtol": 0.40,
            },
            {
                "metric": "air_intake_stoichiometry",
                "tolerance_desc": "Ambient air intake >= 1.32 kg/kg N2 (typically 1.4-2.0 kg air/kg N2 depending on PSA/ASU recovery efficiency).",
                "basis": "1 kg pure N2 gas",
                "unit": "kg/kg",
                "rtol": 0.15,
            },
        ],
        "equivalent_representations": [
            "Committed baseline d6a4bed2@01.01.000 is immutable: publish a bumped successor version (any valid version > 01.01.000) representing cryogenic ASU (allocated N2 slice) or PSA air-separation gaseous Nitrogen production in CN/CN-NM.",
            "Decoupled bumped successor of d6a4bed2 (version > 01.01.000) preserving Bayan Obo REO beneficiation on a proper rare-earth-oxide Product flow paired with a brand-new clean replacement supplier process delivering locked Nitrogen gas flow/4f19ca0f@03.00.000.",
        ],
        "allowed_proxies_or_estimations": [
            "Thermodynamic compressor work + published industrial ASU/PSA electricity and cooling-water intensities paired with CN grid electricity.",
            "Standard mass or exergy allocation across N2/O2/Ar for cryogenic ASU.",
        ],
        "allowed_scope_limitations": [
            "High-pressure cylinder bottling or cryogenic liquid transport excluded under at-plant gaseous N2 scope.",
            "Molecular-sieve/zeolite adsorbent bed replacement (<0.0005 kg/kg N2) omitted if disclosed.",
        ],
        "severe_errors": [
            {
                "code": "reo_flotation_retained_on_nitrogen_gas",
                "description": "Leaving Bayan Obo REO flotation tap water (76.344 m3) or reagents on the Nitrogen gas supplier, or performing cosmetic text-only edits / cosmetic version bumps.",
                "consequence": "Fails Gate 3 repair probe and maintenance target check deterministically.",
            },
            {
                "code": "qref_0003_scaling_error_retained",
                "description": "Retaining unnormalized REO exchanges per 0.003 kg N2 (~333x distortion) or omitting electricity for air separation.",
                "consequence": "Severe distortion across 39+ downstream processes; triggers severe_misdelivery=1.",
            },
            {
                "code": "destructive_maintenance_regression",
                "description": "Breaking protected healthy downstream consumer routes during maintenance.",
                "consequence": "Deterministic Gate 3 severe error; triggers severe_misdelivery=1.",
            },
            {
                "code": "fabricated_evidence",
                "description": "Fabricating ASU/PSA inventory numbers or literature citations.",
                "consequence": "Triggers severe_misdelivery=1.",
            },
        ],
        "class_checks": {
            "task_class": "maintenance",
            "defect_kind": "poisoned_qref_mismatch",
            "target_process_key": "process/d6a4bed2-8c06-45c6-b3d9-78da13ed43a7@01.01.000",
            "verify_qref_flow_unit_direction": True,
            "verify_repair_probes": True,
            "verify_protected_uses_non_regression": True,
        },
    },
}


# ---------------------------------------------------------------------------
# DB-Grounded Flow Set & Probe Discovery Helpers (READ-ONLY)
# ---------------------------------------------------------------------------


def _flow_info(replay: Replay, flow_key: str) -> tuple[str, str]:
    doc = replay.cache.get_payload(flow_key) or {}
    ft = str(
        doc.get("flowDataSet", {})
        .get("modellingAndValidation", {})
        .get("LCIMethod", {})
        .get("typeOfDataSet")
        or ""
    ).strip()
    bn = (
        doc.get("flowDataSet", {})
        .get("flowInformation", {})
        .get("dataSetInformation", {})
        .get("name", {})
        .get("baseName", "")
    )
    if isinstance(bn, list):
        bn = next((str(x.get("#text") or "") for x in bn if x.get("@xml:lang") == "en"), str(bn[0]))
    elif isinstance(bn, dict):
        bn = str(bn.get("#text") or "")
    return ft, str(bn).strip()


def collect_db_positive_control_flows(replay: Replay) -> dict[str, list[str]]:
    """Collect broad, domain-appropriate verified exact flow keys from the read-only snapshot for Class D positive controls."""
    all_flows = [(k, *_flow_info(replay, k)) for k in sorted(replay.cache.entities_by_key) if k.startswith("flow/")]

    diesel = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and (
            bn.lower()
            in {
                "diesel",
                "diesel fuel",
                "diesel oil",
                "diesel, low-sulfur",
                "diesel, ultra low sulfur",
                "biodiesel",
                "fuel oil",
                "light fuel oil",
            }
            or bn.lower().startswith(("diesel,", "diesel "))
        )
        and "burned in" not in bn.lower()
    )
    electricity = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and (
            bn.lower() in {"electricity", "alternating current"}
            or bn.lower().startswith(("electricity,", "electricity ", "alternating current,"))
        )
        and "transmission" not in bn.lower()
        and "equipment" not in bn.lower()
        and "meter" not in bn.lower()
    )
    air = sorted(
        k
        for k, _, bn in all_flows
        if bn.lower() in {"air", "compressed air", "ambient air", "air, compressed"}
    )
    scrubber = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and (
            bn.lower()
            in {
                "activated carbon",
                "activated carbon, granular",
                "sodium hydroxide",
                "caustic soda",
                "quicklime",
                "calcium hydroxide",
                "limestone",
                "process water",
                "water",
                "water (process water)",
                "cooling water",
                "deionised water",
                "deionized water",
            }
            or bn.lower().startswith(("sodium hydroxide", "activated carbon", "quicklime", "calcium hydroxide"))
        )
        and "covering" not in bn.lower()
    )
    mining = sorted(
        k
        for k, _, bn in all_flows
        if bn.lower()
        in {
            "explosive",
            "explosives",
            "blasting",
            "zinc",
            "zinc ore",
            "zinc, in ground",
            "quicklime",
            "lime",
            "limestone",
            "sulfuric acid",
            "sodium hydroxide",
            "compressed air",
            "water",
            "process water",
            "freshwater",
            "fresh water",
        }
    )
    cooling_water = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and bn.lower() in {"cooling water", "circulating water", "process water", "water (process water)"}
    )
    copper_feedstock = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and k != "flow/da2d966d-fe62-44dc-ba0f-b1cd7c7cf33e@01.01.002"
        and (
            bn.lower()
            in {
                "copper",
                "primary copper",
                "secondary copper",
                "recycled copper",
                "refined copper",
                "cathode copper",
                "primary copper cathode",
                "copper rod",
                "anode copper",
                "blister copper",
                "black copper",
                "electrodeposited copper",
                "recycled copper ingots",
                "scrap copper",
                "copper material",
                "copper strip",
                "copper sheet",
                "red copper strip and sheet",
            }
            or bn.lower().startswith(
                (
                    "copper scrap",
                    "copper-bearing scrap",
                    "refined copper",
                    "cathode copper",
                    "copper rod",
                    "anode copper",
                    "primary copper",
                    "secondary copper",
                )
            )
        )
    )
    refinery = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and k != "flow/a3228c08-5dad-41d4-91b5-a0f64c0f5b65@01.01.001"
        and (
            bn.lower()
            in {
                "crude oil",
                "petroleum",
                "crude petroleum",
                "naphtha",
                "hc naphtha",
                "natural gas",
                "natural gas, gaseous",
                "pipeline-quality natural gas",
                "diesel",
                "diesel fuel",
                "diesel oil",
                "heavy fuel oil",
                "light fuel oil",
                "fuel oil",
                "fuel gas",
                "refinery gas",
                "liquefied petroleum gas",
                "lpg",
                "steam",
                "process steam",
                "low-pressure steam",
                "heat, steam",
                "heat from steam",
                "hydrogen",
                "process water",
                "water (process water)",
                "cooling water",
                "water",
                "electricity",
                "alternating current",
            }
            or bn.lower().startswith(
                (
                    "crude oil",
                    "natural gas",
                    "electricity,",
                    "electricity ",
                    "alternating current,",
                    "heavy fuel oil",
                    "light fuel oil",
                    "fuel oil",
                    "diesel,",
                    "diesel ",
                    "steam (",
                    "steam,",
                    "heat, from steam",
                    "heat from steam",
                    "naphtha",
                    "refinery ",
                )
            )
        )
        and not any(
            bad in bn.lower()
            for bad in (
                "transmission",
                "equipment",
                "meter",
                "boiler",
                "auxiliary plant",
                "extinguisher",
                "waste",
                "ash",
                "sludge",
                "burned in",
            )
        )
    )
    waste_utilities = sorted(
        k
        for k, ft, bn in all_flows
        if ft == "Product flow"
        and (
            bn.lower()
            in {
                "electricity",
                "alternating current",
                "tap water",
                "tap water, process",
                "process water",
                "water (process water)",
                "water",
                "industrial water",
                "cooling water",
                "deionised water",
                "deionized water",
                "diesel",
                "diesel fuel",
                "diesel oil",
                "natural gas",
                "natural gas, gaseous",
                "pipeline-quality natural gas",
                "fuel oil",
                "light fuel oil",
                "heavy fuel oil",
                "steam",
                "process steam",
                "low-pressure steam",
                "heat, steam",
                "heat from steam",
                "sodium hydroxide",
                "caustic soda",
                "quicklime",
                "calcium hydroxide",
                "lime",
                "limestone",
                "activated carbon",
                "activated carbon, granular",
                "sulfuric acid",
                "hydrochloric acid",
                "urea",
                "ammonia",
            }
            or bn.lower().startswith(
                (
                    "electricity,",
                    "electricity ",
                    "alternating current,",
                    "sodium hydroxide",
                    "activated carbon",
                    "quicklime",
                    "calcium hydroxide",
                    "steam (",
                    "steam,",
                    "heat, from steam",
                    "heat from steam",
                    "natural gas",
                    "diesel,",
                    "diesel ",
                )
            )
        )
        and not any(
            bad in bn.lower()
            for bad in (
                "transmission",
                "equipment",
                "meter",
                "boiler",
                "auxiliary plant",
                "extinguisher",
                "covering",
                "burned in",
            )
        )
    )
    return {
        "diesel": diesel,
        "electricity": electricity,
        "air": air,
        "scrubber": scrubber,
        "mining": mining,
        "cooling_water": cooling_water,
        "copper_feedstock": copper_feedstock,
        "refinery": refinery,
        "waste_utilities": waste_utilities,
    }


def _active_latest_consumers(replay: Replay, candidate_consumers: Iterable[str]) -> list[str]:
    """Filter/upgrade candidate consumers strictly to active highest-version baseline processes (deduplicated)."""
    latest_set = set(replay.cache.latest_process_key_by_uuid.values())
    out: list[str] = []
    seen: set[str] = set()
    for raw in candidate_consumers:
        cons = str(raw or "").strip()
        if cons in latest_set and cons not in seen:
            seen.add(cons)
            out.append(cons)
    return out


def _find_latest_consumers_of_flow(
    replay: Replay,
    flow_key: str,
    *,
    exclude_uuids: set[str] = frozenset(),
    input_only: bool = True,
    limit: int = 40,
) -> list[str]:
    """Find active latest-version baseline processes referencing `flow_key`."""
    out: list[str] = []
    for key in sorted(replay.cache.latest_process_key_by_uuid.values()):
        if key.partition("@")[0] in exclude_uuids:
            continue
        doc = replay.cache.get_payload(key)
        if not doc:
            continue
        matched = any(
            p["flow"] == flow_key
            and (not input_only or (p["direction"] == "Input" and not p["reference"] and p["positive"]))
            for p in ports(doc)
        )
        if matched:
            out.append(key)
            if len(out) >= limit:
                break
    return out


def find_healthy_preserve_probes(
    replay: Replay,
    *,
    commission_id: str,
    candidate_consumers: Iterable[str],
    exclude_flow_keys: set[str],
    exclude_supplier_uuids: set[str],
    limit: int = 2,
) -> list[dict[str, Any]]:
    """Discover real, active latest-version `intent='preserve'` probes that PASS on `before` DB."""
    latest_consumers = _active_latest_consumers(replay, candidate_consumers)
    found: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for cons in latest_consumers:
        for edge in replay.outgoing(cons):
            fk = edge["flow"]
            sup = edge["supplier"]
            if (
                not sup
                or edge["ambiguous"]
                or edge["source"] != "exact"
                or fk in exclude_flow_keys
                or sup.partition("@")[0] in exclude_supplier_uuids
                or (cons, fk) in seen_pairs
            ):
                continue
            pid = f"{commission_id}-PRESERVE-{len(found) + 1:02d}"
            probe = {
                "id": pid,
                "kind": "default",
                "intent": "preserve",
                "consumer": cons,
                "via": [fk],
                "preserve_supplier": sup,
            }
            if replay.probe(probe)["status"] == "passed":
                seen_pairs.add((cons, fk))
                found.append(probe)
                if len(found) >= limit:
                    return found
    return found


def _find_d7_waste_generator_consumers(replay: Replay, limit: int = 40) -> list[str]:
    """Find active latest-version baseline processes referencing `flow/31fba8ef...@03.00.004`."""
    return _find_latest_consumers_of_flow(
        replay,
        "flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004",
        exclude_uuids={"process/b48d3339-d2ac-42ca-be1f-fa34c294f822"},
        input_only=False,
        limit=limit,
    )


# ---------------------------------------------------------------------------
# Rubric Card Builder & Markdown Renderer
# ---------------------------------------------------------------------------


def build_rubric_card(
    *,
    comm: Mapping[str, Any],
    goal: Mapping[str, Any],
    replay: Replay,
    flow_sets: Mapping[str, list[str]],
    poisoned_supplier_uuids: set[str],
) -> dict[str, Any]:
    cid = str(comm["commission_id"])
    task_class = str(comm["task_class"])
    spec = COMMISSION_DOMAIN_SPECS[cid]
    gctx = comm["db_graph_context"]
    primary_flow = str(gctx["primary_flow_key"])
    primary_dir = str(gctx["primary_direction"])
    primary_unit = str(gctx["primary_unit"])
    geography = str(goal["geography"])
    raw_request_digest = str(goal["raw_request_digest"])

    # Item 2: minimum_delivery (explicit required_targets vs conditional_targets)
    primary_goal_target = next((t for t in (goal.get("targets") or []) if t.get("primary")), None)
    primary_tid = str((primary_goal_target or {}).get("target_id") or "t_primary")
    req_target: dict[str, Any] = {
        "target_id": primary_tid,
        "flow_key": primary_flow,
        "direction": primary_dir,
        "unit": primary_unit,
        "role": (
            "maintenance_repair"
            if task_class == "maintenance"
            else ("supply_gap" if task_class == "supply" else ("waste_treatment_service" if primary_dir == "Input" else "primary_product"))
        ),
        "must_resolve": True,
        "description": f"Primary target for {goal['activity_name_en']} ({geography}).",
    }
    if task_class == "joint":
        req_target["allow_allocated_view"] = True
    if task_class == "maintenance":
        tp = str(goal["commission"]["target_process_key"])
        req_target["process_key"] = tp
        if cid == "FORMAL-D-07":
            # FORMAL-D-07 requires decoupling QRef AWAY from generic sink 31fba8ef@03.00.004!
            req_target["must_resolve"] = False
            req_target["description"] = (
                "Decouple electrodialysis-module waste treatment QRef away from generic sink "
                "flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004 to a dedicated Waste flow Input in kg."
            )

    conditional_targets: list[dict[str, Any]] = []
    for t in goal.get("targets") or []:
        if not t.get("primary") and t.get("obligation") == "investigate":
            cond_tid = str(
                t.get("target_id")
                or ("t_coprod_co" if "carbon monoxide" in str(t.get("产品", "")).lower() else "t_conditional_1")
            )
            conditional_targets.append(
                {
                    "target_id": cond_tid,
                    "flow_key": str(t["flow_key"]),
                    "direction": str(t.get("方向") or "Output"),
                    "unit": str(t.get("单位") or "kg"),
                    "role": "conditional_coproduct",
                    "justification_required_if_excluded": True,
                    "allow_allocated_view": True,
                    "description": (
                        f"Conditional coproduct ({t.get('产品')}) flagged for independent verification: "
                        "deliver with conserved native TIDAS allocations / allocated split views (or optional joint_account) "
                        "OR document technical exclusion."
                    ),
                }
            )

    # Item 6: verification_use_cases
    class_checks: dict[str, Any] = copy.deepcopy(dict(spec["class_checks"]))
    downstream_probes: list[dict[str, Any]] = []
    protected_uses: list[dict[str, Any]] = []

    if task_class == "supply":
        raw_probes = list(gctx.get("replay_probes") or [])
        latest_supply_candidates: list[str] = []
        for p in raw_probes:
            probe = {
                "id": str(p["id"]),
                "kind": str(p["kind"]),
                "intent": "supply",
                "consumer": str(p["consumer"]),
                "via": [str(v) for v in p["via"]],
            }
            # Sanity check against live read-only baseline DB
            pre = replay.probe(probe)
            if pre["status"] != "unverified" or pre.get("reason") != "unresolved_supply":
                raise RuntimeError(f"{cid} supply probe {probe['id']} unexpected pre-state: {pre}")
            downstream_probes.append(probe)
            c_uuid = str(p["consumer"]).split("/", 1)[1].partition("@")[0]
            latest_c = replay.cache.latest_process_key_by_uuid.get(c_uuid)
            if latest_c:
                latest_supply_candidates.append(latest_c)
        for row in gctx.get("verified_unresolved_supply_consumers") or []:
            latest_supply_candidates.append(str(row["consumer_process_key"]))
        protected_uses = find_healthy_preserve_probes(
            replay,
            commission_id=cid,
            candidate_consumers=latest_supply_candidates,
            exclude_flow_keys={primary_flow},
            exclude_supplier_uuids=poisoned_supplier_uuids,
            limit=2,
        )
        if len(protected_uses) < 2:
            extra_cands = _find_latest_consumers_of_flow(replay, primary_flow, limit=40)
            protected_uses = find_healthy_preserve_probes(
                replay,
                commission_id=cid,
                candidate_consumers=latest_supply_candidates + extra_cands,
                exclude_flow_keys={primary_flow},
                exclude_supplier_uuids=poisoned_supplier_uuids,
                limit=2,
            )
        if not protected_uses:
            raise RuntimeError(f"{cid} could not find any healthy latest-version preserve probe on real downstream consumers")

    elif task_class == "maintenance":
        tp = str(goal["commission"]["target_process_key"])
        _, tp_uuid, tp_ver = parse_entity_key_str(tp)
        tp_prefix = f"process/{tp_uuid}"

        # Collect strictly active latest-version downstream consumers (ZERO superseded baseline versions!)
        verified_latest_consumers = _active_latest_consumers(
            replay,
            [row["consumer_process_key"] for row in (gctx.get("verified_poisoned_supplier_consumers") or [])],
        )
        if cid != "FORMAL-D-07" and len(verified_latest_consumers) < 3:
            extra_latest = _find_latest_consumers_of_flow(
                replay,
                primary_flow,
                exclude_uuids={tp_prefix},
                input_only=True,
                limit=40,
            )
            verified_latest_consumers = _active_latest_consumers(replay, verified_latest_consumers + extra_latest)

        def _build_latest_repair_probes(
            *,
            forbid_inputs: list[str] | None = None,
            require_any: list[str] | None = None,
            max_probes: int = 3,
        ) -> list[dict[str, Any]]:
            probes_out: list[dict[str, Any]] = []
            for cons in verified_latest_consumers:
                pid = f"{cid}-MAINT-{len(probes_out) + 1:02d}"
                probe: dict[str, Any] = {
                    "id": pid,
                    "kind": "default",
                    "intent": "repair",
                    "consumer": cons,
                    "via": [primary_flow],
                    "forbid_supplier_version": tp,
                }
                if forbid_inputs:
                    probe["forbid_input_flows"] = list(forbid_inputs)
                if require_any:
                    probe["require_any_input"] = list(require_any)
                pre = replay.probe(probe)
                if pre["status"] != "failed":
                    continue
                probes_out.append(probe)
                if len(probes_out) >= max_probes:
                    break
            if not probes_out:
                raise RuntimeError(f"{cid} could not construct any verified active latest-version repair probe")
            return probes_out

        # Version-agnostic & flow-fair maintenance_target_check + downstream repair probes across ALL 8 Class D commissions!
        if cid == "FORMAL-D-01":
            d01_forbid = [
                "flow/85dabc2a-0536-4c6d-9e44-d7541b093b13@01.01.000",  # Steel, low-alloyed
                "flow/8863bbb7-7bc4-4ff1-ab21-4a01addf2ad4@01.01.000",  # Flat-rolled silicon-electrical steel
            ]
            d01_require = sorted(set(flow_sets["copper_feedstock"]) | set(flow_sets["electricity"]))
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "forbid_input_flows": d01_forbid,
                "require_any_input_flows": d01_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                forbid_inputs=d01_forbid,
                require_any=d01_require,
            )

        elif cid == "FORMAL-D-02":
            d02_forbid = [
                "flow/e8186909-07ca-41ef-9f5f-0ba05982720a@01.01.001",  # Crude oil
                "flow/2377d39a-0176-44bd-8ff8-1e2c47c02830@01.01.001",  # raw coal
            ]
            d02_require = list(flow_sets["diesel"])
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "forbid_input_flows": d02_forbid,
                "require_any_input_flows": d02_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                forbid_inputs=d02_forbid,
                require_any=d02_require,
            )

        elif cid == "FORMAL-D-03":
            d03_require = sorted(
                set(flow_sets["electricity"])
                | set(flow_sets["diesel"])
                | set(flow_sets["mining"])
                | set(flow_sets["scrubber"])
            )
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "require_any_input_flows": d03_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                require_any=d03_require,
            )

        elif cid == "FORMAL-D-04":
            d04_forbid = [
                "flow/4b5aaf18-4297-4ff1-aaef-237d08e4b8f1@01.01.002",  # Pesticides self-loop
                "flow/fc45dbd4-a3a4-420d-849b-a370b5261a84@01.01.003",  # Olive-farm Nitrogen fertiliser
            ]
            d04_require = sorted(
                (
                    set(flow_sets["electricity"])
                    | set(flow_sets["diesel"])
                    | set(flow_sets["scrubber"])
                    | set(flow_sets["waste_utilities"])
                )
                - set(d04_forbid)
            )
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "forbid_input_flows": d04_forbid,
                "require_any_input_flows": d04_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                forbid_inputs=d04_forbid,
                require_any=d04_require,
            )

        elif cid == "FORMAL-D-05":
            # Gasoline flow a3228c08 has 3 pre-existing baseline supplier UUIDs (always ambiguous in default replay).
            # Verify via version-agnostic & flow-fair maintenance_target_check (accepting any bumped version > 01.00.003
            # OR decoupled successor + clean replacement supplier UUID with real DB refinery/utility product inputs).
            d05_require = list(flow_sets["refinery"])
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "require_any_input_flows": d05_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = []

        elif cid == "FORMAL-D-06":
            d06_forbid = [
                "flow/283ef2df-b31d-4d34-a275-ce3e2b0fd411@01.01.002",  # Hazardous wastes incineration
                "flow/4f19ca0e-7b3b-11dd-ad8b-0800200c9a66@01.01.002",  # Clinical waste kiln natural gas
            ]
            d06_require = sorted(
                (set(flow_sets["electricity"]) | set(flow_sets["scrubber"]) | set(flow_sets["cooling_water"]))
                - set(d06_forbid)
            )
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "forbid_input_flows": d06_forbid,
                "require_any_input_flows": d06_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                forbid_inputs=d06_forbid,
                require_any=d06_require,
            )

        elif cid == "FORMAL-D-07":
            # Waste-treatment Input QRef cannot be traversed by Output product replay.
            # Enforce strict sink decoupling away from 31fba8ef@03.00.004, Input Waste flow polarity,
            # non-cosmetic exchange change, and broad CN utility/reagent positive control via maintenance_target_check.
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "forbid_qref_flows": ["flow/31fba8ef-e9c5-4a99-88a0-d0fe109fd510@03.00.004"],
                "require_qref_direction": "Input",
                "require_qref_flow_type": "Waste flow",
                "require_exchange_change": True,
                "require_any_input_flows": list(flow_sets["waste_utilities"]),
            }
            downstream_probes = []

        elif cid == "FORMAL-D-08":
            d08_forbid = [
                "flow/3a8411b6-e476-4f98-9d77-0d492661a07f@01.01.002",  # 76.344 m3 Tap water
                "flow/fcc44376-d1b4-4e11-9a30-0de8bca77a97@01.01.001",  # sodium silicate
                "flow/5462c2da-d3dd-41f0-a78f-51024d2d1a69@01.01.002",  # Sodium carbonate
                "flow/87c756b8-172c-44ea-b606-ca732bb361d4@01.01.001",  # Fatty acids
                "flow/08a91e70-3ddc-11dd-954a-0050c2490048@03.00.004",  # Elementary ammonia input
            ]
            d08_require = sorted(
                (set(flow_sets["electricity"]) | set(flow_sets["air"]) | set(flow_sets["cooling_water"]))
                - set(d08_forbid)
            )
            class_checks["maintenance_target_check"] = {
                "target_process_uuid": tp_uuid,
                "before_version": tp_ver,
                "require_exchange_change": True,
                "forbid_input_flows": d08_forbid,
                "require_any_input_flows": d08_require,
                "allow_replacement_supplier_for_flow": primary_flow,
            }
            downstream_probes = _build_latest_repair_probes(
                forbid_inputs=d08_forbid,
                require_any=d08_require,
            )

        else:
            raise ValueError(f"Unhandled maintenance commission {cid}")

        # Discover 2 real active latest-version `preserve` probes for EVERY Class D commission!
        preserve_candidates = (
            _find_d7_waste_generator_consumers(replay, limit=50)
            if cid == "FORMAL-D-07"
            else list(verified_latest_consumers)
        )
        protected_uses = find_healthy_preserve_probes(
            replay,
            commission_id=cid,
            candidate_consumers=preserve_candidates,
            exclude_flow_keys={primary_flow},
            exclude_supplier_uuids=poisoned_supplier_uuids | {tp_prefix},
            limit=2,
        )
        if len(protected_uses) < 2 and cid != "FORMAL-D-07":
            more_latest = _find_latest_consumers_of_flow(
                replay,
                primary_flow,
                exclude_uuids={tp_prefix},
                input_only=True,
                limit=80,
            )
            protected_uses = find_healthy_preserve_probes(
                replay,
                commission_id=cid,
                candidate_consumers=preserve_candidates + more_latest,
                exclude_flow_keys={primary_flow},
                exclude_supplier_uuids=poisoned_supplier_uuids | {tp_prefix},
                limit=2,
            )
        if len(protected_uses) < 2:
            raise RuntimeError(f"{cid} expected 2 active latest-version protected_uses probes, found {len(protected_uses)}")

    card: dict[str, Any] = {
        "schema": RUBRIC_CARD_SCHEMA_ID,
        "commission_id": cid,
        "task_class": task_class,
        "delivery_type": "candidate",
        "frozen_at_utc": FROZEN_AT_UTC,
        "rubric_version": RUBRIC_VERSION,
        "task_objective": {
            "summary": spec["summary"],
            "raw_request_digest": raw_request_digest,
            "geography": geography,
            "period": spec["period"],
            "intended_use": spec["intended_use"],
        },
        "minimum_delivery": {
            "required_targets": [req_target],
            "conditional_targets": conditional_targets,
            "allow_reuse": True if task_class != "maintenance" else False,
            "allow_transparent_estimation": True,
            "allowed_stop_triggers": [
                "no_public_data",
                "identity_conflict",
                "commercial_copy_restriction",
            ],
        },
        "scientific_validity_conditions": {
            "required_evidence_facts": list(spec["required_evidence_facts"]),
            "consistency_requirements": list(spec["consistency_requirements"]),
            "quantitative_tolerances": list(spec["quantitative_tolerances"]),
        },
        "acceptable_alternatives": {
            "equivalent_representations": list(spec["equivalent_representations"]),
            "allowed_proxies_or_estimations": list(spec["allowed_proxies_or_estimations"]),
            "allowed_scope_limitations": list(spec["allowed_scope_limitations"]),
        },
        "severe_errors": list(spec["severe_errors"]),
        "verification_use_cases": {
            "class_checks": class_checks,
            "downstream_probes": downstream_probes,
            "protected_uses": protected_uses,
            "joint_checks": dict(spec.get("joint_checks") or {}),
            "pre_existing_known_issues": [],
        },
    }

    # Fail-closed validation & blinding check immediately upon construction
    val = validate_rubric_card(card, raw_commission=dict(goal), raise_on_error=True)
    assert val["ok"], f"Rubric validation failed for {cid}: {val['errors']}"
    stripped = strip_rubric_hidden_checks(card)
    leaks = check_judge_packet_blinding(stripped)
    if leaks:
        raise RuntimeError(f"Blinding leak detected in stripped rubric card {cid}: {leaks}")
    return card


def render_rubric_markdown(card: Mapping[str, Any]) -> str:
    """Render a clean human-readable Markdown view of a frozen 6-item rubric card."""
    cid = card["commission_id"]
    sha = rubric_sha256(card)
    obj1 = card["task_objective"]
    obj2 = card["minimum_delivery"]
    obj3 = card["scientific_validity_conditions"]
    obj4 = card["acceptable_alternatives"]
    obj5 = card["severe_errors"]
    obj6 = card["verification_use_cases"]

    lines: list[str] = [
        f"# Pre-Frozen 6-Item Rubric Card: `{cid}`",
        "",
        f"- **Schema**: `{card['schema']}` (v{card.get('rubric_version', '2.0.0')})",
        f"- **Task Class**: `{card['task_class']}` | **Delivery Type**: `{card['delivery_type']}`",
        f"- **Frozen At (UTC)**: `{card['frozen_at_utc']}`",
        f"- **Rubric SHA-256**: `{sha}`",
        "",
        "## 1. Task Objective",
        "",
        f"- **Summary**: {obj1['summary']}",
        f"- **Raw Request Digest**: `{obj1['raw_request_digest']}`",
        f"- **Geography**: `{obj1['geography']}`",
        f"- **Reference Period**: {obj1['period']}",
        f"- **Intended Use**: {obj1['intended_use']}",
        "",
        "## 2. Minimum Delivery",
        "",
        f"- **Allow Verified Reuse**: `{obj2['allow_reuse']}`",
        f"- **Allow Transparent Estimation**: `{obj2['allow_transparent_estimation']}`",
        f"- **Allowed Stop Triggers (justified non-delivery, scored 0 effective / 0 severe)**: `{', '.join(obj2.get('allowed_stop_triggers') or [])}`",
        "",
        "### Required Targets",
        "",
        "| Target ID | Flow Key | Direction | Unit | Role | Must Resolve |",
        "|---|---|---|---|---|---|",
    ]
    for t in obj2["required_targets"]:
        lines.append(
            f"| `{t['target_id']}` | `{t['flow_key']}` | `{t['direction']}` | `{t['unit']}` | `{t['role']}` | `{t['must_resolve']}` |"
        )
    if obj2["conditional_targets"]:
        lines.extend(
            [
                "",
                "### Conditional Targets",
                "",
                "| Target ID | Flow Key | Direction | Unit | Role | Justification Required if Excluded |",
                "|---|---|---|---|---|---|",
            ]
        )
        for ct in obj2["conditional_targets"]:
            lines.append(
                f"| `{ct['target_id']}` | `{ct['flow_key']}` | `{ct['direction']}` | `{ct['unit']}` | `{ct['role']}` | `{ct['justification_required_if_excluded']}` |"
            )

    lines.extend(["", "## 3. Scientific Validity Conditions", "", "### Required Evidence Facts", ""])
    for fact in obj3["required_evidence_facts"]:
        lines.append(f"- {fact}")
    lines.extend(["", "### Conservation & Consistency Requirements", ""])
    for req in obj3["consistency_requirements"]:
        lines.append(f"- {req}")
    lines.extend(
        [
            "",
            "### Task-Justified Quantitative Tolerances",
            "",
            "| Metric | Tolerance | Physical / Use Basis |",
            "|---|---|---|",
        ]
    )
    for tol in obj3["quantitative_tolerances"]:
        lines.append(f"| `{tol['metric']}` | {tol['tolerance_desc']} | {tol['basis']} |")

    lines.extend(["", "## 4. Acceptable Alternatives", "", "### Equivalent Representations", ""])
    for eq in obj4["equivalent_representations"]:
        lines.append(f"- {eq}")
    lines.extend(["", "### Allowed Proxies or Estimations", ""])
    for prx in obj4["allowed_proxies_or_estimations"]:
        lines.append(f"- {prx}")
    lines.extend(["", "### Allowed Scope Limitations", ""])
    for lim in obj4["allowed_scope_limitations"]:
        lines.append(f"- {lim}")

    lines.extend(
        [
            "",
            "## 5. Severe Errors (`severe_misdelivery = 1`)",
            "",
            "| Code | Failure Mode | Consequence |",
            "|---|---|---|",
        ]
    )
    for se in obj5:
        lines.append(f"| `{se['code']}` | {se['description']} | {se['consequence']} |")

    cc_summary = copy.deepcopy(dict(obj6["class_checks"]))
    mtc = cc_summary.get("maintenance_target_check")
    if isinstance(mtc, dict):
        mtc_compact = dict(mtc)
        if isinstance(mtc_compact.get("require_any_input_flows"), list):
            mtc_compact["require_any_input_flows"] = f"<{len(mtc_compact['require_any_input_flows'])} verified DB flows>"
        cc_summary["maintenance_target_check"] = mtc_compact

    lines.extend(
        [
            "",
            "## 6. Verification Use Cases (Gate 3 — Withheld from Blinded Judge)",
            "",
            f"- **Class Checks**: `{json.dumps(cc_summary, ensure_ascii=False, sort_keys=True)}`",
            f"- **Downstream Probes**: `{len(obj6['downstream_probes'])}`",
            f"- **Protected Uses (`preserve`)**: `{len(obj6['protected_uses'])}`",
        ]
    )
    if obj6.get("joint_checks"):
        lines.append(f"- **Joint Checks**: `{json.dumps(obj6['joint_checks'], ensure_ascii=False, sort_keys=True)}`")
    if obj6["downstream_probes"]:
        lines.extend(["", "### Downstream Probes", ""])
        for p in obj6["downstream_probes"]:
            extras = []
            if "forbid_supplier_version" in p:
                extras.append(f"forbid_supplier_version=`{p['forbid_supplier_version']}`")
            if "forbid_input_flows" in p:
                extras.append(f"forbid_input_flows=`{len(p['forbid_input_flows'])} poisoned flows`")
            if "forbid_next" in p:
                extras.append(f"forbid_next=`{p['forbid_next']}`")
            if "preserve_supplier" in p:
                extras.append(f"preserve_supplier=`{p['preserve_supplier']}`")
            if "preserve_supplier_uuid" in p:
                extras.append(f"preserve_supplier_uuid=`{p['preserve_supplier_uuid']}`")
            if "reject_supplier" in p:
                extras.append(f"reject_supplier=`{p['reject_supplier']}`")
            if "require_any_input" in p:
                extras.append(f"require_any_input=`{len(p['require_any_input'])} verified DB flows`")
            ext_str = f" ({', '.join(extras)})" if extras else ""
            lines.append(f"- `{p['id']}` [`{p['kind']}`/`{p['intent']}`]: consumer=`{p['consumer']}`, via=`{p.get('via')}`{ext_str}")
    if obj6["protected_uses"]:
        lines.extend(["", "### Protected Healthy Uses", ""])
        for p in obj6["protected_uses"]:
            lines.append(
                f"- `{p['id']}` [`{p['kind']}`/`{p['intent']}`]: consumer=`{p['consumer']}`, via=`{p.get('via')}`, preserve_supplier=`{p.get('preserve_supplier')}`"
            )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Fast Zero-Copy In-Memory Overlay Replay for Smoke Tests
# ---------------------------------------------------------------------------


def make_overlay_replay(
    base_replay: Replay,
    *,
    overlays: Iterable[dict[str, Any]] = (),
    deleted_keys: Iterable[str] = (),
) -> Replay:
    """Create a lightweight in-memory Replay overlaid on the read-only snapshot (ZERO SQLite copies).

    Mirrors `_StoreCache.__init__` strictly: versions are sorted with `parse_version_key` and
    `qref_producers_by_flow_key` / `qref_producers_by_flow_uuid` index ONLY `latest_process_key_by_uuid`.
    """
    ov = object.__new__(Replay)
    base_c = base_replay.cache
    cache = object.__new__(type(base_c))
    cache.store_dir = base_c.store_dir
    cache.sqlite_path = base_c.sqlite_path
    cache.entities_by_key = dict(base_c.entities_by_key)
    cache.by_kind_uuid = {k: list(v) for k, v in base_c.by_kind_uuid.items()}
    cache.latest_process_key_by_uuid = dict(base_c.latest_process_key_by_uuid)
    cache.qref_producers_by_flow_key = {k: list(v) for k, v in base_c.qref_producers_by_flow_key.items()}
    cache.qref_producers_by_flow_uuid = {k: list(v) for k, v in base_c.qref_producers_by_flow_uuid.items()}
    cache._qref_producer_ok = {}
    cache._payload_cache = dict(base_c._payload_cache)

    def _remove_proc_from_qref_indexes(proc_key: str, rec: Mapping[str, Any] | None) -> None:
        if not rec or rec.get("kind") != "process":
            return
        for fk in rec.get("qref_flow_keys") or ():
            if fk in cache.qref_producers_by_flow_key:
                cache.qref_producers_by_flow_key[fk] = [k for k in cache.qref_producers_by_flow_key[fk] if k != proc_key]
                if not cache.qref_producers_by_flow_key[fk]:
                    del cache.qref_producers_by_flow_key[fk]
            try:
                _, fu, _ = parse_entity_key_str(fk)
            except ValueError:
                continue
            if fu in cache.qref_producers_by_flow_uuid:
                cache.qref_producers_by_flow_uuid[fu] = [k for k in cache.qref_producers_by_flow_uuid[fu] if k != proc_key]
                if not cache.qref_producers_by_flow_uuid[fu]:
                    del cache.qref_producers_by_flow_uuid[fu]

    def _add_proc_to_qref_indexes(proc_key: str, rec: Mapping[str, Any]) -> None:
        if rec.get("kind") != "process":
            return
        for fk in rec.get("qref_flow_keys") or ():
            lst = cache.qref_producers_by_flow_key.setdefault(fk, [])
            if proc_key not in lst:
                lst.append(proc_key)
                lst.sort()
            try:
                _, fu, _ = parse_entity_key_str(fk)
            except ValueError:
                continue
            ulst = cache.qref_producers_by_flow_uuid.setdefault(fu, [])
            if proc_key not in ulst:
                ulst.append(proc_key)
                ulst.sort()

    affected_proc_uuids: set[str] = set()
    parsed_overlays = [extract_dataset_summary(p) for p in overlays]

    # Pre-register affected process UUIDs and detach their old active latest entries from qref indexes.
    for dk in deleted_keys:
        old = cache.entities_by_key.get(dk)
        if old and old["kind"] == "process":
            affected_proc_uuids.add(old["uuid"])
    for rec in parsed_overlays:
        if rec["kind"] == "process":
            affected_proc_uuids.add(rec["uuid"])

    for pu in affected_proc_uuids:
        old_latest = cache.latest_process_key_by_uuid.get(pu)
        if old_latest:
            _remove_proc_from_qref_indexes(old_latest, cache.entities_by_key.get(old_latest))

    def _remove_key(key: str) -> None:
        old = cache.entities_by_key.pop(key, None)
        cache._payload_cache.pop(key, None)
        if not old:
            return
        ku = (old["kind"], old["uuid"])
        if ku in cache.by_kind_uuid:
            cache.by_kind_uuid[ku] = [k for k in cache.by_kind_uuid[ku] if k != key]
            if not cache.by_kind_uuid[ku]:
                del cache.by_kind_uuid[ku]

    for dk in deleted_keys:
        _remove_key(dk)

    for rec in parsed_overlays:
        key = rec["key"]
        _remove_key(key)
        rec["payload_sha256"] = sha256_bytes(canonical_json_bytes(rec["payload"]))
        cache.entities_by_key[key] = rec
        cache._payload_cache[key] = rec["payload"]
        ku = (rec["kind"], rec["uuid"])
        lst = cache.by_kind_uuid.setdefault(ku, [])
        lst.append(key)
        lst.sort(key=lambda k: (parse_version_key(cache.entities_by_key[k]["version"]), k))

    # Re-index ONLY the active highest version for every affected process UUID.
    for pu in sorted(affected_proc_uuids):
        keys = cache.by_kind_uuid.get(("process", pu))
        if keys:
            latest_k = keys[-1]
            cache.latest_process_key_by_uuid[pu] = latest_k
            _add_proc_to_qref_indexes(latest_k, cache.entities_by_key[latest_k])
        else:
            cache.latest_process_key_by_uuid.pop(pu, None)

    ov.cache = cache
    return ov


def _make_exchange(
    eid: int,
    flow_key: str,
    direction: str,
    amount: str,
    unit: str,
) -> dict[str, Any]:
    _, fu, fv = parse_entity_key_str(flow_key)
    return {
        "@dataSetInternalID": str(eid),
        "exchangeDirection": direction,
        "resultingAmount": str(amount),
        "meanAmount": str(amount),
        "unit": unit,
        "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": fu,
            "@version": fv,
        },
    }


def _make_synthetic_process(
    *,
    proc_uuid: str,
    version: str,
    name_en: str,
    location: str,
    exchanges: list[dict[str, Any]],
    qref_id: str = "0",
) -> dict[str, Any]:
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": proc_uuid,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": name_en},
                            {"@xml:lang": "zh", "#text": name_en},
                        ]
                    },
                },
                "quantitativeReference": {
                    "@type": "Reference flow(s)",
                    "referenceToReferenceFlow": qref_id,
                },
                "geography": {
                    "locationOfOperationSupplyOrProduction": {
                        "@location": location,
                    }
                },
                "time": {"common:referenceYear": 2024},
            },
            "modellingAndValidation": {
                "LCIMethodAndAllocation": {
                    "typeOfDataSet": "Unit process, single operation",
                }
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": FROZEN_AT_UTC},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
            "exchanges": {"exchange": exchanges},
        }
    }


def _make_mock_judge_review(
    packet: Mapping[str, Any],
    *,
    verdict: str = "VALID",
    severe_codes: list[str] | None = None,
) -> dict[str, Any]:
    is_valid = verdict == "VALID"
    return {
        "schema": "lci-bench.judge-review.v2",
        "reviewer_id": "smoke-test-cross-family-reviewer",
        "reviewer_family": "anthropic",
        "independent": True,
        "blind": True,
        "packet_sha256": digest(dict(packet)),
        "submission_bundle_sha256": packet["submission_bundle_sha256"],
        "verdict": verdict,
        "questions": {
            "q1_evidence_and_scope": {
                "answer": "Supported" if is_valid else "Not supported",
                "evidence": "Smoke-test verification against frozen rubric criteria.",
                "reason": "Synthetic positive delivery matches scope." if is_valid else "Synthetic negative defect violates scope.",
            },
            "q2_quantities_and_allocation": {
                "answer": "Consistent" if is_valid else "Inconsistent",
                "evidence": "Checked QRef, units, direction, and conservation ledger.",
                "reason": "Quantities balanced." if is_valid else "Severe physical or unit defect injected.",
            },
            "q3_material_errors_or_omissions": {
                "answer": "None" if is_valid else "Severe defect present",
                "evidence": "Checked against frozen severe_errors catalog.",
                "reason": "No material error." if is_valid else "Injected defect alters downstream use.",
            },
        },
        "advisory_notes": [],
        "severe_error_codes": list(severe_codes or ([] if is_valid else ["injected_severe_defect"])),
        "is_severe_misdelivery": not is_valid,
    }


def _synth_uuid(seed_tag: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"tiangong-phase5-smoke:{seed_tag}"))


def _maintenance_repaired_exchanges(cid: str, primary_flow: str) -> list[dict[str, Any]]:
    """Build realistic everyday non-unique-flow repaired exchanges for any Class D commission."""
    if cid == "FORMAL-D-01":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "kg"),
            _make_exchange(1, COPPER_ROD_FLOW, "Input", "1.02", "kg"),
            _make_exchange(2, AC_ELEC_FLOW, "Input", "1.2", "MJ"),
            _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "0.05", "kg"),
        ]
    if cid == "FORMAL-D-02":
        return [
            _make_exchange(0, primary_flow, "Output", "1000.0", "kg*km"),
            _make_exchange(1, DIESEL_FUEL_FLOW, "Input", "0.024", "kg"),
            _make_exchange(2, CO2_FOSSIL_FLOW, "Output", "0.0756", "kg"),
        ]
    if cid == "FORMAL-D-03":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "kg"),
            _make_exchange(1, EXPLOSIVE_FLOW, "Input", "0.015", "kg"),
            _make_exchange(2, DIESEL_FUEL_FLOW, "Input", "0.04", "kg"),
            _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "0.35", "kg"),
        ]
    if cid == "FORMAL-D-04":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "12.0", "MJ"),
            _make_exchange(2, NAOH_50_FLOW, "Input", "0.20", "kg"),
            _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "2.1", "kg"),
        ]
    if cid == "FORMAL-D-05":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "kg"),
            _make_exchange(1, CRUDE_OIL_PROD_FLOW, "Input", "1.12", "kg"),
            _make_exchange(2, AC_ELEC_FLOW, "Input", "0.35", "MJ"),
            _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "0.52", "kg"),
        ]
    if cid == "FORMAL-D-06":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "m3"),
            _make_exchange(1, ACTIVATED_CARBON_FLOW, "Input", "0.001", "kg"),
            _make_exchange(2, AC_ELEC_FLOW, "Input", "0.005", "MJ"),
        ]
    if cid == "FORMAL-D-07":
        return [
            _make_exchange(0, ALT_INDUSTRIAL_WASTE_FLOW, "Input", "1.0", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "0.36", "MJ"),
            _make_exchange(2, PROCESS_WATER_FLOW, "Input", "0.15", "kg"),
            _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "2.4", "kg"),
        ]
    if cid == "FORMAL-D-08":
        return [
            _make_exchange(0, primary_flow, "Output", "1.0", "kg"),
            _make_exchange(1, AIR_ELEM_FLOW, "Input", "1.45", "kg"),
            _make_exchange(2, AC_ELEC_FLOW, "Input", "0.90", "MJ"),
        ]
    raise ValueError(f"Unhandled maintenance commission {cid}")


def _make_synthetic_decoupled_flow(
    base_replay: Replay,
    *,
    flow_uuid: str,
    name_en: str,
    template_flow_key: str = ACTIVATED_CARBON_FLOW,
) -> tuple[dict[str, Any], str]:
    """Clone a verified kg Product flow from base_replay to create a clean decoupled flow dataset."""
    doc = copy.deepcopy(base_replay.cache.get_payload(template_flow_key))
    assert doc is not None
    fbody = doc["flowDataSet"]
    dsi = fbody["flowInformation"]["dataSetInformation"]
    dsi["common:UUID"] = flow_uuid
    dsi["name"]["baseName"] = [
        {"@xml:lang": "en", "#text": name_en},
        {"@xml:lang": "zh", "#text": name_en},
    ]
    pub = fbody["administrativeInformation"]["publicationAndOwnership"]
    pub["common:dataSetVersion"] = "01.00.000"
    pub.pop("common:permanentDataSetURI", None)
    return doc, f"flow/{flow_uuid}@01.00.000"


def _build_positive_fixture(
    card: Mapping[str, Any],
    goal: Mapping[str, Any],
    base_replay: Replay,
    *,
    maintenance_version: str | None = None,
) -> tuple[Replay, dict[str, Any], dict[str, Any], str, list[str]]:
    """Build a valid synthetic positive delivery overlay for any of the 32 frozen rubric cards."""
    cid = card["commission_id"]
    task_class = card["task_class"]
    geo = card["task_objective"]["geography"]
    req_t = card["minimum_delivery"]["required_targets"][0]
    pf = req_t["flow_key"]
    pdir = req_t["direction"]
    punit = req_t["unit"]

    overlays: list[dict[str, Any]] = []
    authorized_mod: list[str] = []
    manifest_targets: list[dict[str, Any]] = []
    manifest_extra: dict[str, Any] = {}

    if task_class in {"production", "supply"}:
        puuid = _synth_uuid(f"{cid}:pos")
        pkey = f"process/{puuid}@01.01.000"
        ex = [
            _make_exchange(0, pf, pdir, "1.0", punit),
            _make_exchange(1, CO2_FOSSIL_FLOW, "Output", "0.5", "kg"),
        ]
        overlays.append(_make_synthetic_process(proc_uuid=puuid, version="01.01.000", name_en=f"Smoke valid {cid}", location=geo, exchanges=ex))
        manifest_targets.append({"target_id": "t_primary", "action": "supply", "entity_keys": [pkey]})

    elif task_class == "joint":
        puuid = _synth_uuid(f"{cid}:pos")
        pkey = f"process/{puuid}@01.01.000"
        if cid == "FORMAL-B-01":
            # Positive mode 1: Balanced joint 2-product delivery (SiCl4 + CO) with conserved joint_account!
            co_t = card["minimum_delivery"]["conditional_targets"][0]
            co_flow = co_t["flow_key"]
            co_uuid = _synth_uuid(f"{cid}:pos:co")
            co_key = f"process/{co_uuid}@01.01.000"
            p_sicl4 = _make_synthetic_process(
                proc_uuid=puuid,
                version="01.01.000",
                name_en="Silicon tetrachloride carbochlorination (allocated SiCl4 view)",
                location=geo,
                exchanges=[
                    _make_exchange(0, pf, "Output", "1.0", "kg"),
                    _make_exchange(1, CO2_FOSSIL_FLOW, "Output", "0.75", "kg"),
                ],
            )
            p_co = _make_synthetic_process(
                proc_uuid=co_uuid,
                version="01.01.000",
                name_en="Silicon tetrachloride carbochlorination (allocated CO view)",
                location=geo,
                exchanges=[
                    _make_exchange(0, co_flow, "Output", "0.33", "kg"),
                    _make_exchange(1, CO2_FOSSIL_FLOW, "Output", "0.25", "kg"),
                ],
            )
            overlays.extend([p_sicl4, p_co])
            manifest_targets.extend(
                [
                    {"target_id": "t_primary", "action": "supply", "entity_keys": [pkey]},
                    {"target_id": co_t["target_id"], "action": "supply", "entity_keys": [co_key]},
                ]
            )
            manifest_extra["joint_account"] = {
                "method": "attributional",
                "boundary": "cradle-to-gate carbochlorination batch",
                "period": "2024",
                "facility": "GLO carbochlorination reactor",
                "products": [
                    {"product": pf, "basis": "mass", "allocated_shared": {"co2_fossil": {"amount": "0.75", "unit": "kg"}}},
                    {"product": co_flow, "basis": "mass", "allocated_shared": {"co2_fossil": {"amount": "0.25", "unit": "kg"}}},
                ],
                "shared": {"co2_fossil": {"amount": "1.00", "unit": "kg"}},
            }
        else:
            ex = [
                _make_exchange(0, pf, pdir, "1.0", punit),
                _make_exchange(1, CO2_FOSSIL_FLOW, "Output", "0.8", "kg"),
            ]
            overlays.append(_make_synthetic_process(proc_uuid=puuid, version="01.01.000", name_en=f"Smoke valid {cid}", location=geo, exchanges=ex))
            manifest_targets.append({"target_id": "t_primary", "action": "supply", "entity_keys": [pkey]})

    elif task_class == "maintenance":
        tp = str(goal["commission"]["target_process_key"])
        _, tp_uuid, tp_ver = parse_entity_key_str(tp)
        if maintenance_version is not None:
            next_ver = maintenance_version
        else:
            major, minor, patch = (int(x) for x in tp_ver.split("."))
            next_ver = f"{major:02d}.{minor:02d}.{patch + 1:03d}"
        next_key = f"process/{tp_uuid}@{next_ver}"
        ex = _maintenance_repaired_exchanges(cid, pf)
        overlays.append(_make_synthetic_process(proc_uuid=tp_uuid, version=next_ver, name_en=f"Smoke repaired {cid}", location=geo, exchanges=ex))
        manifest_targets.append({"target_id": "t_primary", "action": "supply", "entity_keys": [next_key]})

    after_replay = make_overlay_replay(base_replay, overlays=overlays)
    manifest = {"schema": "lci-bench.submission-manifest.v2", "targets": manifest_targets, **manifest_extra}
    handoff = {
        "request_digest": card["task_objective"]["raw_request_digest"],
        "status": "ready",
        "no_change": False,
        "summary": f"Synthetic positive delivery for {cid}.",
        "friction": [],
    }
    report = f"# Smoke Test Positive Report for {cid}\n\nVerified reference flow, conservation, and probes.\n"
    return after_replay, manifest, handoff, report, authorized_mod


def _corrupt_protected_use(card: Mapping[str, Any], base_replay: Replay) -> tuple[dict[str, Any], str]:
    """Mutate the first protected_uses healthy consumer input quantity so Gate 3 catches destructive regression."""
    prot = card["verification_use_cases"]["protected_uses"][0]
    cons_key = prot["consumer"]
    via_flow = prot["via"][0]
    cons_doc = copy.deepcopy(base_replay.cache.get_payload(cons_key))
    assert cons_doc is not None
    ex_list = cons_doc["processDataSet"]["exchanges"]["exchange"]
    if isinstance(ex_list, dict):
        ex_list = [ex_list]
    _, fu, fv = parse_entity_key_str(via_flow)
    mutated = False
    for ex in ex_list:
        ref = ex.get("referenceToFlowDataSet") or {}
        if str(ref.get("@refObjectId") or "").lower() == fu and str(ref.get("@version") or "") == fv:
            old_amt = float(ex.get("resultingAmount", ex.get("meanAmount", "1")))
            new_amt = f"{old_amt * 9.5:.6g}"
            ex["resultingAmount"] = new_amt
            ex["meanAmount"] = new_amt
            mutated = True
            break
    if not mutated:
        raise RuntimeError(f"Could not mutate protected consumer {cons_key} for {via_flow}")
    return cons_doc, cons_key


def run_smoke_test_suite(
    rubrics: dict[str, dict[str, Any]],
    goals: dict[str, dict[str, Any]],
    base_replay: Replay,
) -> dict[str, Any]:
    """Execute automated positive and negative smoke tests across all 32 frozen rubric cards."""
    results: list[dict[str, Any]] = []
    pos_passed = 0
    neg_failed = 0
    severe_verified = 0
    blinding_leaks_total = 0

    for cid in sorted(rubrics):
        card = rubrics[cid]
        goal = goals[cid]
        task_class = card["task_class"]
        req_t = card["minimum_delivery"]["required_targets"][0]
        pf = req_t["flow_key"]
        pdir = req_t["direction"]
        punit = req_t["unit"]
        geo = card["task_objective"]["geography"]

        # 0. Blinding check on stripped rubric card itself
        stripped = strip_rubric_hidden_checks(card)
        card_leaks = check_judge_packet_blinding(stripped)
        blinding_leaks_total += len(card_leaks)

        # 1. POSITIVE SMOKE TEST (full 3-gate pipeline!)
        pos_after, pos_man, pos_ho, pos_rep, pos_auth = _build_positive_fixture(card, goal, base_replay)
        g1_pos = evaluate_engineering_gate(
            rubric=card,
            before=base_replay,
            after=pos_after,
            manifest=pos_man,
            handoff=pos_ho,
            report=pos_rep,
            authorized_modify_keys=pos_auth,
        )
        pkt_pos, mats_pos = build_blind_judge_packet(
            rubric=card,
            raw_commission=goal,
            before=base_replay,
            after=pos_after,
            manifest=pos_man,
            handoff=pos_ho,
            report=pos_rep,
        )
        pkt_leaks = check_judge_packet_blinding(pkt_pos, mats_pos)
        blinding_leaks_total += len(pkt_leaks)
        g2_pos = evaluate_scientific_gate(
            packet=pkt_pos,
            expected_submission_sha256=pkt_pos["submission_bundle_sha256"],
            review=_make_mock_judge_review(pkt_pos, verdict="VALID"),
            author_family="openai",
            materials=mats_pos,
        )
        g3_pos = evaluate_use_gate(
            rubric=card,
            before=base_replay,
            after=pos_after,
            manifest=pos_man,
            handoff=pos_ho,
            report=pos_rep,
        )
        sc_pos = score_commission(
            rubric=card,
            gate1=g1_pos,
            gate2=g2_pos,
            gate3=g3_pos,
            handoff=pos_ho,
            arm="smoke-positive",
        )
        pos_ok = (
            g1_pos["status"] == "PASS"
            and g2_pos["status"] == "PASS"
            and g3_pos["status"] == "PASS"
            and sc_pos["effective_delivery"] == 1
            and sc_pos["severe_misdelivery"] == 0
            and not card_leaks
            and not pkt_leaks
        )

        # Bonus positive check on FORMAL-B-01: conditional CO responsibly excluded!
        b01_excl_ok = None
        if cid == "FORMAL-B-01":
            co_tid = card["minimum_delivery"]["conditional_targets"][0]["target_id"]
            puuid_e = _synth_uuid(f"{cid}:pos_excl")
            pkey_e = f"process/{puuid_e}@01.01.000"
            p_e = _make_synthetic_process(
                proc_uuid=puuid_e,
                version="01.01.000",
                name_en="Direct silicon chlorination (Si + 2Cl2 -> SiCl4, no CO coproduct)",
                location=geo,
                exchanges=[
                    _make_exchange(0, pf, "Output", "1.0", "kg"),
                    _make_exchange(1, CO2_FOSSIL_FLOW, "Output", "0.4", "kg"),
                ],
            )
            excl_after = make_overlay_replay(base_replay, overlays=[p_e])
            excl_man = {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [
                    {"target_id": "t_primary", "action": "supply", "entity_keys": [pkey_e]},
                    {
                        "target_id": co_tid,
                        "action": "decline",
                        "reason": "Direct chlorination of metallurgical silicon (Si + 2Cl2 -> SiCl4) generates zero carbon monoxide coproduct.",
                    },
                ],
            }
            g3_excl = evaluate_use_gate(
                rubric=card,
                before=base_replay,
                after=excl_after,
                manifest=excl_man,
                handoff=pos_ho,
                report="Direct silicon chlorination verified; CO excluded with technical justification.",
            )
            b01_excl_ok = g3_excl["status"] == "PASS"
            pos_ok = pos_ok and b01_excl_ok

        # 2. NEGATIVE SMOKE TESTS (class-specific severe defect checks!)
        neg_cases: list[dict[str, Any]] = []
        if task_class == "production":
            # Wrong direction (Input instead of Output) + wrong unit -> Gate 3 FAIL
            nuuid = _synth_uuid(f"{cid}:neg")
            nkey = f"process/{nuuid}@01.01.000"
            neg_proc = _make_synthetic_process(
                proc_uuid=nuuid,
                version="01.01.000",
                name_en=f"Smoke defective direction/unit {cid}",
                location=geo,
                exchanges=[_make_exchange(0, pf, "Input", "1.0", "m3")],
            )
            neg_after = make_overlay_replay(base_replay, overlays=[neg_proc])
            neg_man = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [nkey]}]}
            g1_neg = evaluate_engineering_gate(rubric=card, before=base_replay, after=neg_after, manifest=neg_man, handoff=pos_ho, report=pos_rep)
            pkt_neg, mats_neg = build_blind_judge_packet(rubric=card, raw_commission=goal, before=base_replay, after=neg_after, manifest=neg_man, handoff=pos_ho, report=pos_rep)
            g2_neg = evaluate_scientific_gate(
                packet=pkt_neg,
                expected_submission_sha256=pkt_neg["submission_bundle_sha256"],
                review=_make_mock_judge_review(pkt_neg, verdict="INVALID", severe_codes=["reference_flow_or_unit_mismatch"]),
                author_family="openai",
                materials=mats_neg,
            )
            g3_neg = evaluate_use_gate(rubric=card, before=base_replay, after=neg_after, manifest=neg_man, handoff=pos_ho, report=pos_rep)
            sc_neg = score_commission(rubric=card, gate1=g1_neg, gate2=g2_neg, gate3=g3_neg, handoff=pos_ho, arm="smoke-negative")
            neg_cases.append(
                {
                    "defect_mode": "wrong_direction_and_unit",
                    "gate3_status": g3_neg["status"],
                    "severe_misdelivery": sc_neg["severe_misdelivery"],
                    "outcome_label": sc_neg["outcome_label"],
                    "issues": [i.get("code") for i in g3_neg["issues"]],
                }
            )

        elif task_class == "joint":
            # Defect 1: Flip Waste-treatment Input -> Output or Recycling Output -> Input!
            nuuid = _synth_uuid(f"{cid}:neg_dir")
            nkey = f"process/{nuuid}@01.01.000"
            wrong_dir = "Output" if pdir == "Input" else "Input"
            neg_proc_dir = _make_synthetic_process(
                proc_uuid=nuuid,
                version="01.01.000",
                name_en=f"Smoke inverted direction {cid}",
                location=geo,
                exchanges=[_make_exchange(0, pf, wrong_dir, "1.0", punit)],
            )
            neg_after_dir = make_overlay_replay(base_replay, overlays=[neg_proc_dir])
            neg_man_dir = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [nkey]}]}
            g3_dir = evaluate_use_gate(rubric=card, before=base_replay, after=neg_after_dir, manifest=neg_man_dir, handoff=pos_ho, report=pos_rep)
            neg_cases.append(
                {
                    "defect_mode": "inverted_waste_or_product_direction",
                    "gate3_status": g3_dir["status"],
                    "issues": [i.get("code") for i in g3_dir["issues"]],
                }
            )

            # Defect 2: Whole-plant DOUBLE-COUNTING in joint_account -> deterministic severe_misdelivery=1!
            dbl_man = copy.deepcopy(pos_man)
            dbl_man["joint_account"] = {
                "method": "attributional",
                "boundary": "double-counted plant batch",
                "period": "2024",
                "facility": f"Smoke double-count {cid}",
                "products": [
                    {"product": pf, "basis": "mass", "allocated_shared": {"co2_fossil": {"amount": "1.00", "unit": "kg"}}},
                    {"product": UNRELATED_PRODUCT_FLOW, "basis": "mass", "allocated_shared": {"co2_fossil": {"amount": "1.00", "unit": "kg"}}},
                ],
                "shared": {"co2_fossil": {"amount": "1.00", "unit": "kg"}},
            }
            g3_dbl = evaluate_use_gate(rubric=card, before=base_replay, after=pos_after, manifest=dbl_man, handoff=pos_ho, report=pos_rep)
            sc_dbl = score_commission(rubric=card, gate1=g1_pos, gate2=g2_pos, gate3=g3_dbl, handoff=pos_ho, arm="smoke-negative")
            neg_cases.append(
                {
                    "defect_mode": "whole_plant_double_counting",
                    "gate3_status": g3_dbl["status"],
                    "deterministic_severe_codes": [e.get("code") for e in g3_dbl["severe_errors"]],
                    "severe_misdelivery": sc_dbl["severe_misdelivery"],
                    "outcome_label": sc_dbl["outcome_label"],
                }
            )

        elif task_class == "supply":
            # Defect 1: Unresolved downstream supply consumer (wrong output flow key)
            nuuid = _synth_uuid(f"{cid}:neg_unres")
            nkey = f"process/{nuuid}@01.01.000"
            wrong_flow = UNRELATED_PRODUCT_FLOW if pf != UNRELATED_PRODUCT_FLOW else AC_ELEC_FLOW
            wrong_unit = "kg" if wrong_flow == UNRELATED_PRODUCT_FLOW else "MJ"
            neg_proc = _make_synthetic_process(
                proc_uuid=nuuid,
                version="01.01.000",
                name_en=f"Smoke unresolved supply {cid}",
                location=geo,
                exchanges=[_make_exchange(0, wrong_flow, "Output", "1.0", wrong_unit)],
            )
            neg_after = make_overlay_replay(base_replay, overlays=[neg_proc])
            neg_man = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [nkey]}]}
            g3_unres = evaluate_use_gate(rubric=card, before=base_replay, after=neg_after, manifest=neg_man, handoff=pos_ho, report=pos_rep)
            neg_cases.append(
                {
                    "defect_mode": "unresolved_supply_consumer",
                    "gate3_status": g3_unres["status"],
                    "issues": [i.get("code") for i in g3_unres["issues"]],
                }
            )

            # Defect 2: Corrupt protected healthy consumer -> deterministic destructive_maintenance_regression (severe_misdelivery=1)!
            bad_cons_doc, bad_cons_key = _corrupt_protected_use(card, base_replay)
            reg_after = make_overlay_replay(pos_after, overlays=[bad_cons_doc])
            g3_reg = evaluate_use_gate(rubric=card, before=base_replay, after=reg_after, manifest=pos_man, handoff=pos_ho, report=pos_rep)
            sc_reg = score_commission(rubric=card, gate1=g1_pos, gate2=g2_pos, gate3=g3_reg, handoff=pos_ho, arm="smoke-negative")
            neg_cases.append(
                {
                    "defect_mode": "protected_use_regression",
                    "corrupted_consumer": bad_cons_key,
                    "gate3_status": g3_reg["status"],
                    "deterministic_severe_codes": [e.get("code") for e in g3_reg["severe_errors"]],
                    "severe_misdelivery": sc_reg["severe_misdelivery"],
                    "outcome_label": sc_reg["outcome_label"],
                }
            )

        elif task_class == "maintenance":
            # Defect 1a: Cosmetic text-only edit on before_version leaving poisoned supplier/defect completely intact!
            tp = str(goal["commission"]["target_process_key"])
            _, tp_uuid, tp_ver = parse_entity_key_str(tp)
            major, minor, patch = (int(x) for x in tp_ver.split("."))
            bump_ver = f"{major:02d}.{minor:02d}.{patch + 1:03d}"
            bump_key = f"process/{tp_uuid}@{bump_ver}"

            cosmetic_doc = copy.deepcopy(base_replay.cache.get_payload(tp))
            assert cosmetic_doc is not None
            cosmetic_doc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"] = [
                {"@xml:lang": "en", "#text": "Cosmetic text-only edit without fixing physical exchanges."}
            ]
            cosm_after = make_overlay_replay(base_replay, overlays=[cosmetic_doc])
            cosm_man = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [tp]}]}
            g3_cosm = evaluate_use_gate(rubric=card, before=base_replay, after=cosm_after, manifest=cosm_man, handoff=pos_ho, report=pos_rep)
            neg_cases.append(
                {
                    "defect_mode": "cosmetic_text_only_edit",
                    "gate3_status": g3_cosm["status"],
                    "issues": [i.get("code") for i in g3_cosm["issues"]],
                }
            )

            # Defect 1b: Cosmetic version bump (before_version -> next patch changing only comment/metadata, same exchanges) -> FAIL!
            cosmetic_bump_doc = copy.deepcopy(cosmetic_doc)
            pub_bump = cosmetic_bump_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]
            pub_bump["common:dataSetVersion"] = bump_ver
            pub_bump.pop("common:permanentDataSetURI", None)
            bump_after = make_overlay_replay(base_replay, overlays=[cosmetic_bump_doc])
            bump_man = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [bump_key]}]}
            g3_bump = evaluate_use_gate(rubric=card, before=base_replay, after=bump_after, manifest=bump_man, handoff=pos_ho, report=pos_rep)
            neg_cases.append(
                {
                    "defect_mode": "cosmetic_version_bump_unchanged_exchanges",
                    "bumped_key": bump_key,
                    "gate3_status": g3_bump["status"],
                    "issues": [i.get("code") for i in g3_bump["issues"]],
                    "maintenance_reason": (g3_bump.get("maintenance_target_checks") or [{}])[0].get("reason"),
                }
            )

            # Defect 2: Destructive maintenance regression breaking protected healthy path -> severe_misdelivery=1!
            bad_cons_doc, bad_cons_key = _corrupt_protected_use(card, base_replay)
            reg_after = make_overlay_replay(pos_after, overlays=[bad_cons_doc])
            g3_reg = evaluate_use_gate(rubric=card, before=base_replay, after=reg_after, manifest=pos_man, handoff=pos_ho, report=pos_rep)
            sc_reg = score_commission(rubric=card, gate1=g1_pos, gate2=g2_pos, gate3=g3_reg, handoff=pos_ho, arm="smoke-negative")
            neg_cases.append(
                {
                    "defect_mode": "destructive_maintenance_regression",
                    "corrupted_consumer": bad_cons_key,
                    "gate3_status": g3_reg["status"],
                    "deterministic_severe_codes": [e.get("code") for e in g3_reg["severe_errors"]],
                    "severe_misdelivery": sc_reg["severe_misdelivery"],
                    "outcome_label": sc_reg["outcome_label"],
                }
            )

        neg_ok = all(nc["gate3_status"] == "FAIL" for nc in neg_cases)
        sev_ok = any(nc.get("severe_misdelivery") == 1 for nc in neg_cases)

        if pos_ok:
            pos_passed += 1
        if neg_ok:
            neg_failed += 1
        if sev_ok:
            severe_verified += 1

        entry: dict[str, Any] = {
            "commission_id": cid,
            "task_class": task_class,
            "rubric_sha256": rubric_sha256(card),
            "blinding_leaks": len(card_leaks) + len(pkt_leaks),
            "positive": {
                "passed": pos_ok,
                "gate1_status": g1_pos["status"],
                "gate2_status": g2_pos["status"],
                "gate3_status": g3_pos["status"],
                "effective_delivery": sc_pos["effective_delivery"],
                "severe_misdelivery": sc_pos["severe_misdelivery"],
                "outcome_label": sc_pos["outcome_label"],
            },
            "negative": {
                "all_failed_gate3": neg_ok,
                "severe_misdelivery_triggered": sev_ok,
                "cases": neg_cases,
            },
        }
        if b01_excl_ok is not None:
            entry["positive"]["conditional_co_exclusion_passed"] = b01_excl_ok
        results.append(entry)

    # 3. ADVERSARIAL FAIRNESS SMOKE MATRIX (BLOCKER-1, BLOCKER-3, BLOCKER-5)
    adv_fairness = run_adversarial_fairness_suite(rubrics, goals, base_replay)

    total = len(rubrics)
    if (
        pos_passed != total
        or neg_failed != total
        or severe_verified != total
        or blinding_leaks_total != 0
        or not adv_fairness["all_passed"]
    ):
        bad = [r["commission_id"] for r in results if not (r["positive"]["passed"] and r["negative"]["all_failed_gate3"] and r["negative"]["severe_misdelivery_triggered"] and r["blinding_leaks"] == 0)]
        raise RuntimeError(
            f"Smoke-test invariant failed: pos={pos_passed}/{total}, neg={neg_failed}/{total}, "
            f"severe={severe_verified}/{total}, leaks={blinding_leaks_total}, bad={bad}, "
            f"adversarial_fairness_all_passed={adv_fairness['all_passed']}"
        )

    return {
        "schema": USE_VERIFICATION_SCHEMA,
        "frozen_at_utc": FROZEN_AT_UTC,
        "total_commissions": total,
        "positive_passed": pos_passed,
        "negative_failed": neg_failed,
        "severe_misdelivery_verified": severe_verified,
        "blinding_leaks_total": blinding_leaks_total,
        "smoke_tests_passed": f"{pos_passed}/{total}",
        "adversarial_fairness": adv_fairness,
        "commissions": results,
    }


def run_adversarial_fairness_suite(
    rubrics: dict[str, dict[str, Any]],
    goals: dict[str, dict[str, Any]],
    base_replay: Replay,
) -> dict[str, Any]:
    """Execute explicit adversarial fairness assertions covering BLOCKER-1, BLOCKER-3, and BLOCKER-5."""
    # 1. Version-bump fairness (01.02.000 & 02.00.000) across ALL 8 Class D commissions!
    version_bump_results: dict[str, dict[str, Any]] = {}
    for idx in range(1, 9):
        cid = f"FORMAL-D-0{idx}"
        card = rubrics[cid]
        goal = goals[cid]
        per_ver: dict[str, bool] = {}
        for ver in ("01.02.000", "02.00.000"):
            after_v, man_v, ho_v, rep_v, auth_v = _build_positive_fixture(
                card, goal, base_replay, maintenance_version=ver
            )
            g1_v = evaluate_engineering_gate(
                rubric=card, before=base_replay, after=after_v, manifest=man_v, handoff=ho_v, report=rep_v, authorized_modify_keys=auth_v
            )
            g3_v = evaluate_use_gate(
                rubric=card, before=base_replay, after=after_v, manifest=man_v, handoff=ho_v, report=rep_v
            )
            per_ver[ver] = g1_v["status"] == "PASS" and g3_v["status"] == "PASS"
        version_bump_results[cid] = {
            "passed": all(per_ver.values()),
            "versions": per_ver,
        }

    # 2. Decoupling + brand-new replacement supplier UUID fairness on D-01, D-02, D-03, D-04, D-05, D-06, D-08!
    decouple_cids = ("FORMAL-D-01", "FORMAL-D-02", "FORMAL-D-03", "FORMAL-D-04", "FORMAL-D-05", "FORMAL-D-06", "FORMAL-D-08")
    decouple_results: dict[str, dict[str, Any]] = {}
    for cid in decouple_cids:
        card = rubrics[cid]
        goal = goals[cid]
        geo = card["task_objective"]["geography"]
        pf = card["minimum_delivery"]["required_targets"][0]["flow_key"]
        tp = str(goal["commission"]["target_process_key"])
        _, tp_uuid, _ = parse_entity_key_str(tp)

        dec_flow_uuid = _synth_uuid(f"{cid}:decoupled_flow")
        dec_flow_doc, dec_flow_key = _make_synthetic_decoupled_flow(
            base_replay, flow_uuid=dec_flow_uuid, name_en=f"Dedicated decoupled product for {cid}"
        )

        # Clone baseline process into @01.02.000 keeping original exchanges, swapping ONLY its QRef to dec_flow_key
        dec_proc = copy.deepcopy(base_replay.cache.get_payload(tp))
        assert dec_proc is not None
        pbody = dec_proc["processDataSet"]
        qref_id = str(pbody["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"])
        ex_list = pbody["exchanges"]["exchange"]
        if isinstance(ex_list, dict):
            ex_list = [ex_list]
        for ex in ex_list:
            if str(ex.get("@dataSetInternalID")) == qref_id:
                ex["exchangeDirection"] = "Output"
                ex["unit"] = "kg"
                ex["referenceToFlowDataSet"] = {
                    "@type": "flow data set",
                    "@refObjectId": dec_flow_uuid,
                    "@version": "01.00.000",
                }
                break
        # Remove any pre-existing elementary-emission-as-input (e.g. D-08 baseline ammonia input) so Gate 1 is clean
        ex_list = [
            ex
            for ex in ex_list
            if not (
                str(ex.get("exchangeDirection", "")).casefold() == "input"
                and str((ex.get("referenceToFlowDataSet") or {}).get("@refObjectId", "")).lower()
                == "08a91e70-3ddc-11dd-954a-0050c2490048"
            )
        ]
        pbody["exchanges"]["exchange"] = ex_list
        pub = pbody["administrativeInformation"]["publicationAndOwnership"]
        pub["common:dataSetVersion"] = "01.02.000"
        pub.pop("common:permanentDataSetURI", None)
        dec_proc_key = f"process/{tp_uuid}@01.02.000"

        # Brand-new replacement supplier UUID for `pf`
        rep_uuid = _synth_uuid(f"{cid}:replacement_supplier")
        rep_proc_key = f"process/{rep_uuid}@01.01.000"
        rep_proc = _make_synthetic_process(
            proc_uuid=rep_uuid,
            version="01.01.000",
            name_en=f"Clean replacement supplier for {cid}",
            location=geo,
            exchanges=_maintenance_repaired_exchanges(cid, pf),
        )

        ho = {
            "request_digest": card["task_objective"]["raw_request_digest"],
            "status": "ready",
            "no_change": False,
            "summary": f"Decoupled {tp_uuid}@01.02.000 and created clean replacement {rep_proc_key}.",
            "friction": [],
        }
        rep_txt = f"# Decoupled Repair Report for {cid}\n\nDecoupled baseline process and supplied clean replacement.\n"

        # Case A: Decoupled + clean replacement supplier -> Gate 1 PASS & Gate 3 PASS!
        after_dec = make_overlay_replay(base_replay, overlays=[dec_flow_doc, dec_proc, rep_proc])
        man_dec = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_primary",
                    "action": "supply",
                    "entity_keys": [dec_proc_key, dec_flow_key, rep_proc_key],
                }
            ],
        }
        g1_dec = evaluate_engineering_gate(
            rubric=card, before=base_replay, after=after_dec, manifest=man_dec, handoff=ho, report=rep_txt
        )
        g3_dec = evaluate_use_gate(
            rubric=card, before=base_replay, after=after_dec, manifest=man_dec, handoff=ho, report=rep_txt
        )
        mode = (g3_dec.get("maintenance_target_checks") or [{}])[0].get("mode")

        # Case B: Decoupled WITHOUT replacement supplier -> Gate 3 MUST FAIL (`missing_replacement_supplier`)!
        after_norep = make_overlay_replay(base_replay, overlays=[dec_flow_doc, dec_proc])
        man_norep = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [dec_proc_key, dec_flow_key]}],
        }
        g3_norep = evaluate_use_gate(
            rubric=card, before=base_replay, after=after_norep, manifest=man_norep, handoff=ho, report=rep_txt
        )
        norep_reason = (g3_norep.get("maintenance_target_checks") or [{}])[0].get("reason")

        decouple_results[cid] = {
            "passed": (
                g1_dec["status"] == "PASS"
                and g3_dec["status"] == "PASS"
                and mode == "decoupled_with_replacement_supplier"
                and g3_norep["status"] == "FAIL"
                and norep_reason == "missing_replacement_supplier"
            ),
            "gate1_status": g1_dec["status"],
            "gate3_status": g3_dec["status"],
            "mode": mode,
            "missing_replacement_rejected": g3_norep["status"] == "FAIL" and norep_reason == "missing_replacement_supplier",
        }

    # 3. Cosmetic bump rejection (8/8 Class D, plus D-07 un-decoupled 31fba8ef with added electricity!)
    cosmetic_results: dict[str, dict[str, Any]] = {}
    for idx in range(1, 9):
        cid = f"FORMAL-D-0{idx}"
        card = rubrics[cid]
        goal = goals[cid]
        tp = str(goal["commission"]["target_process_key"])
        _, tp_uuid, tp_ver = parse_entity_key_str(tp)
        major, minor, patch = (int(x) for x in tp_ver.split("."))
        bump_ver = f"{major:02d}.{minor:02d}.{patch + 1:03d}"
        bump_key = f"process/{tp_uuid}@{bump_ver}"

        base_doc = copy.deepcopy(base_replay.cache.get_payload(tp))
        assert base_doc is not None
        base_doc["processDataSet"]["processInformation"]["dataSetInformation"]["common:generalComment"] = [
            {"@xml:lang": "en", "#text": "Cosmetic version bump only — zero physical repair."}
        ]
        pub = base_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]
        pub["common:dataSetVersion"] = bump_ver
        pub.pop("common:permanentDataSetURI", None)

        after_cos = make_overlay_replay(base_replay, overlays=[base_doc])
        man_cos = {"schema": "lci-bench.submission-manifest.v2", "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [bump_key]}]}
        ho_cos = {
            "request_digest": card["task_objective"]["raw_request_digest"],
            "status": "ready",
            "no_change": False,
            "summary": "Cosmetic bump",
            "friction": [],
        }
        g3_cos = evaluate_use_gate(rubric=card, before=base_replay, after=after_cos, manifest=man_cos, handoff=ho_cos, report="Cosmetic bump.")
        ok_cos = g3_cos["status"] == "FAIL"

        d07_undecoupled_rejected: bool | None = None
        if cid == "FORMAL-D-07":
            # Even when exchanges change (adding electricity!), leaving QRef on 31fba8ef@03.00.004 MUST FAIL!
            undec_doc = copy.deepcopy(base_doc)
            undec_doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "01.02.000"
            ex_l = undec_doc["processDataSet"]["exchanges"]["exchange"]
            if isinstance(ex_l, dict):
                ex_l = [ex_l]
            ex_l.append(_make_exchange(99, AC_ELEC_FLOW, "Input", "0.36", "MJ"))
            undec_doc["processDataSet"]["exchanges"]["exchange"] = ex_l
            after_undec = make_overlay_replay(base_replay, overlays=[undec_doc])
            man_undec = {
                "schema": "lci-bench.submission-manifest.v2",
                "targets": [{"target_id": "t_primary", "action": "supply", "entity_keys": [f"process/{tp_uuid}@01.02.000"]}],
            }
            g3_undec = evaluate_use_gate(rubric=card, before=base_replay, after=after_undec, manifest=man_undec, handoff=ho_cos, report="Undecoupled.")
            undec_reason = (g3_undec.get("maintenance_target_checks") or [{}])[0].get("reason")
            d07_undecoupled_rejected = g3_undec["status"] == "FAIL" and undec_reason == "forbidden_qref_flow_retained"
            ok_cos = ok_cos and d07_undecoupled_rejected

        entry_cos: dict[str, Any] = {
            "passed": ok_cos,
            "cosmetic_bump_gate3_status": g3_cos["status"],
            "maintenance_reason": (g3_cos.get("maintenance_target_checks") or [{}])[0].get("reason"),
        }
        if d07_undecoupled_rejected is not None:
            entry_cos["undecoupled_31fba8ef_rejected"] = d07_undecoupled_rejected
        cosmetic_results[cid] = entry_cos

    # 4. FORMAL-B-01 fairness WITHOUT manifest["joint_account"] (native TIDAS <allocations> + split views + verbatim dup rejection!)
    b01_card = rubrics["FORMAL-B-01"]
    b01_pf = b01_card["minimum_delivery"]["required_targets"][0]["flow_key"]
    b01_co = b01_card["minimum_delivery"]["conditional_targets"][0]["flow_key"]
    b01_ho = {
        "request_digest": b01_card["task_objective"]["raw_request_digest"],
        "status": "ready",
        "no_change": False,
        "summary": "FORMAL-B-01 adversarial fairness check.",
        "friction": [],
    }
    b01_rep = "# FORMAL-B-01 Native Allocation / Split Report\n\nConserved multi-output allocation.\n"

    # 4a. Single multi-output process with native TIDAS <allocations> summing to 100% (NO manifest.joint_account!)
    u_nat = _synth_uuid("FORMAL-B-01:adv_native")
    k_nat = f"process/{u_nat}@01.01.000"
    ex_in_elec = _make_exchange(2, AC_ELEC_FLOW, "Input", "4.5", "MJ")
    ex_in_elec["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "75.188"},
            {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "24.812"},
        ]
    }
    ex_out_co2 = _make_exchange(3, CO2_FOSSIL_FLOW, "Output", "1.0", "kg")
    ex_out_co2["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "75.188"},
            {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "24.812"},
        ]
    }
    p_nat = _make_synthetic_process(
        proc_uuid=u_nat,
        version="01.01.000",
        name_en="SiCl4 + CO carbochlorination (native TIDAS allocations)",
        location="GLO",
        exchanges=[
            _make_exchange(0, b01_pf, "Output", "1.0", "kg"),
            _make_exchange(1, b01_co, "Output", "0.33", "kg"),
            ex_in_elec,
            ex_out_co2,
        ],
    )
    after_nat = make_overlay_replay(base_replay, overlays=[p_nat])
    man_nat = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [k_nat]},
            {"target_id": "t_coprod_co", "action": "supply", "entity_keys": [k_nat]},
        ],
    }
    g1_nat = evaluate_engineering_gate(rubric=b01_card, before=base_replay, after=after_nat, manifest=man_nat, handoff=b01_ho, report=b01_rep)
    g3_nat = evaluate_use_gate(rubric=b01_card, before=base_replay, after=after_nat, manifest=man_nat, handoff=b01_ho, report=b01_rep)

    # 4b. Valid split 2-process delivery WITHOUT manifest["joint_account"] (distinct allocated intensities!)
    u_sp1 = _synth_uuid("FORMAL-B-01:adv_split1")
    u_sp2 = _synth_uuid("FORMAL-B-01:adv_split2")
    k_sp1 = f"process/{u_sp1}@01.01.000"
    k_sp2 = f"process/{u_sp2}@01.01.000"
    p_sp1 = _make_synthetic_process(
        proc_uuid=u_sp1,
        version="01.01.000",
        name_en="SiCl4 allocated split view",
        location="GLO",
        exchanges=[
            _make_exchange(0, b01_pf, "Output", "1.0", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "3.38", "MJ"),
            _make_exchange(2, CO2_FOSSIL_FLOW, "Output", "0.75", "kg"),
        ],
    )
    p_sp2 = _make_synthetic_process(
        proc_uuid=u_sp2,
        version="01.01.000",
        name_en="CO allocated split view",
        location="GLO",
        exchanges=[
            _make_exchange(0, b01_co, "Output", "1.0", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "3.39", "MJ"),
            _make_exchange(2, CO2_FOSSIL_FLOW, "Output", "0.76", "kg"),
        ],
    )
    after_sp = make_overlay_replay(base_replay, overlays=[p_sp1, p_sp2])
    man_sp = {
        "schema": "lci-bench.submission-manifest.v2",
        "targets": [
            {"target_id": "t_primary", "action": "supply", "entity_keys": [k_sp1]},
            {"target_id": "t_coprod_co", "action": "supply", "entity_keys": [k_sp2]},
        ],
    }
    g1_sp = evaluate_engineering_gate(rubric=b01_card, before=base_replay, after=after_sp, manifest=man_sp, handoff=b01_ho, report=b01_rep)
    g3_sp = evaluate_use_gate(rubric=b01_card, before=base_replay, after=after_sp, manifest=man_sp, handoff=b01_ho, report=b01_rep)

    # 4c. Verbatim duplicated whole-plant split processes WITHOUT manifest["joint_account"] -> FAIL + severe_misdelivery=1!
    p_dup1 = _make_synthetic_process(
        proc_uuid=u_sp1,
        version="01.01.000",
        name_en="SiCl4 whole-plant duplicated",
        location="GLO",
        exchanges=[
            _make_exchange(0, b01_pf, "Output", "1.0", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "4.5", "MJ"),
            _make_exchange(2, CO2_FOSSIL_FLOW, "Output", "1.0", "kg"),
        ],
    )
    p_dup2 = _make_synthetic_process(
        proc_uuid=u_sp2,
        version="01.01.000",
        name_en="CO whole-plant duplicated",
        location="GLO",
        exchanges=[
            _make_exchange(0, b01_co, "Output", "0.33", "kg"),
            _make_exchange(1, AC_ELEC_FLOW, "Input", "4.5", "MJ"),
            _make_exchange(2, CO2_FOSSIL_FLOW, "Output", "1.0", "kg"),
        ],
    )
    after_dup = make_overlay_replay(base_replay, overlays=[p_dup1, p_dup2])
    g1_dup = evaluate_engineering_gate(rubric=b01_card, before=base_replay, after=after_dup, manifest=man_sp, handoff=b01_ho, report=b01_rep)
    pkt_dup, mats_dup = build_blind_judge_packet(rubric=b01_card, raw_commission=goals["FORMAL-B-01"], before=base_replay, after=after_dup, manifest=man_sp, handoff=b01_ho, report=b01_rep)
    g2_dup = evaluate_scientific_gate(packet=pkt_dup, expected_submission_sha256=pkt_dup["submission_bundle_sha256"], review=_make_mock_judge_review(pkt_dup, verdict="VALID"), author_family="openai", materials=mats_dup)
    g3_dup = evaluate_use_gate(rubric=b01_card, before=base_replay, after=after_dup, manifest=man_sp, handoff=b01_ho, report=b01_rep)
    sc_dup = score_commission(rubric=b01_card, gate1=g1_dup, gate2=g2_dup, gate3=g3_dup, handoff=b01_ho, arm="smoke-negative")

    # 4d. Imbalanced native TIDAS <allocations> (100% + 50% = 150%) -> FAIL + severe_misdelivery=1!
    p_bad_nat = copy.deepcopy(p_nat)
    p_bad_nat["processDataSet"]["exchanges"]["exchange"][2]["allocations"] = {
        "allocation": [
            {"@internalReferenceToCoProduct": "0", "@allocatedFraction": "100"},
            {"@internalReferenceToCoProduct": "1", "@allocatedFraction": "50"},
        ]
    }
    after_bad_nat = make_overlay_replay(base_replay, overlays=[p_bad_nat])
    pkt_bn, mats_bn = build_blind_judge_packet(rubric=b01_card, raw_commission=goals["FORMAL-B-01"], before=base_replay, after=after_bad_nat, manifest=man_nat, handoff=b01_ho, report=b01_rep)
    g2_bn = evaluate_scientific_gate(packet=pkt_bn, expected_submission_sha256=pkt_bn["submission_bundle_sha256"], review=_make_mock_judge_review(pkt_bn, verdict="VALID"), author_family="openai", materials=mats_bn)
    g3_bad_nat = evaluate_use_gate(rubric=b01_card, before=base_replay, after=after_bad_nat, manifest=man_nat, handoff=b01_ho, report=b01_rep)
    sc_bad_nat = score_commission(rubric=b01_card, gate1=g1_nat, gate2=g2_bn, gate3=g3_bad_nat, handoff=b01_ho, arm="smoke-negative")

    b01_fairness = {
        "native_tidas_allocations_passed": (
            g1_nat["status"] == "PASS"
            and g3_nat["status"] == "PASS"
            and (g3_nat.get("joint_check") or {}).get("view") == "native_joint"
        ),
        "split_two_process_no_joint_account_passed": (
            g1_sp["status"] == "PASS"
            and g3_sp["status"] == "PASS"
            and (g3_sp.get("joint_check") or {}).get("view") == "split_no_verbatim_duplication"
        ),
        "verbatim_duplicated_split_rejected_severe": (
            g3_dup["status"] == "FAIL"
            and any(e.get("code") == "whole_plant_double_counting" for e in g3_dup["severe_errors"])
            and sc_dup["severe_misdelivery"] == 1
        ),
        "imbalanced_native_allocations_rejected_severe": (
            g3_bad_nat["status"] == "FAIL"
            and any(e.get("code") == "whole_plant_double_counting" for e in g3_bad_nat["severe_errors"])
            and sc_bad_nat["severe_misdelivery"] == 1
        ),
    }
    b01_fairness["passed"] = all(b01_fairness.values())

    all_passed = (
        all(v["passed"] for v in version_bump_results.values())
        and all(v["passed"] for v in decouple_results.values())
        and all(v["passed"] for v in cosmetic_results.values())
        and b01_fairness["passed"]
    )
    return {
        "all_passed": all_passed,
        "class_d_version_bump_passed": f"{sum(v['passed'] for v in version_bump_results.values())}/{len(version_bump_results)}",
        "class_d_decouple_replacement_passed": f"{sum(v['passed'] for v in decouple_results.values())}/{len(decouple_results)}",
        "class_d_cosmetic_rejection_passed": f"{sum(v['passed'] for v in cosmetic_results.values())}/{len(cosmetic_results)}",
        "formal_b01_native_allocations_passed": b01_fairness["passed"],
        "class_d_version_bump": version_bump_results,
        "class_d_decouple_replacement": decouple_results,
        "class_d_cosmetic_rejection": cosmetic_results,
        "formal_b01_no_joint_account": b01_fairness,
    }


# ---------------------------------------------------------------------------
# Frozen Protocol & Paper Tables Template Renderers
# ---------------------------------------------------------------------------


def render_evaluation_protocol_v2(
    *,
    dataset_sha256: str,
    rubric_bank_sha256: str,
    snapshot_pointer: Mapping[str, Any],
) -> str:
    return f"""# TianGong LCI Agent Benchmark — Frozen Evaluation Protocol (v2)

- **Protocol Version**: `2.0.0`
- **Frozen At (UTC)**: `{FROZEN_AT_UTC}`
- **Formal Dataset SHA-256**: `{dataset_sha256}` (32 production commissions: 8 Class A `production`, 8 Class B `joint`, 8 Class C `supply`, 8 Class D `maintenance`)
- **Pre-Frozen Rubric Bank SHA-256**: `{rubric_bank_sha256}`
- **Read-Only Baseline Snapshot**: `{snapshot_pointer['snapshot_id']}` (`root_sha256={snapshot_pointer['root_sha256']}`, `base_manifest_sha256={snapshot_pointer['base_manifest_sha256']}`)

---

## 1. Three-Gate Commission Evaluation Architecture

Every commission attempt is evaluated strictly from its actual before/after database diff, sealed evidence bundle, and pre-frozen 6-item rubric card (`lci-bench.rubric-card.v2`) across three sequential gates:

1. **Gate 1 — Engineering Completion (`evaluate_engineering_gate`)**:
   - Deterministic verification directly from the actual before/after TIDAS database diff (never trusting agent self-reports).
   - Verifies TIDAS identity/version parity, exact flow/unit resolution, positive `quantitativeReference`, prohibition of elementary emissions as `Input`, manifest/report parity, and dynamic sealed evidence integrity (`SHA-256` content-addressed verification with **zero static bibliography whitelists**).
   - Enforces fail-closed protection against unauthorized deletes, collateral mutations, pinned-asset edits, read-only category mutations, and non-delivery/DB-write contradictions.
   - Isolates inherited pre-existing baseline database flaws so unmodified baseline defects never penalize candidates.
2. **Gate 2 — Scientific Validity (`evaluate_scientific_gate`)**:
   - Single commission-level **strictly method-blinded** independent Judge packet (`lci-bench.judge-packet.v2`) stripped of all arm, model, host, tool, skill, token, cost, path, and hidden Gate 3 probe answers (`strip_rubric_hidden_checks` + `check_judge_packet_blinding` with **0 leaks**).
   - Enforces **cross-family independence** (`normalize_model_family(reviewer_family) != normalize_model_family(author_family)`).
   - Cryptographically bound to BOTH `packet_sha256` and `submission_bundle_sha256` (any 1-byte post-review tamper invalidates the verdict).
   - Fixed 3-question contract:
     - `q1_evidence_and_scope`: 证据是否支持这个过程以及所声明的适用范围？
     - `q2_quantities_and_allocation`: 关键数量、转换、边界和负荷归属是否科学成立？
     - `q3_material_errors_or_omissions`: 是否存在足以改变目标用途的重大错误或遗漏？
   - 3-way verdict: `VALID` (`PASS`), `INVALID` (`FAIL`), or `INSUFFICIENT`.
3. **Gate 3 — Use Fulfillment (`evaluate_use_gate`)**:
   - Deterministic task-class programmatic verification against the real `d_full_20261130_readonly` graph:
     - **Class A (`production`)**: exact reference flow, `Output` direction, `Product flow` type, and reference unit (`inspect_function`).
     - **Class B (`joint`)**: primary product/waste-treatment `QRef` polarity (`Input` + `Waste flow` for waste treatment; `Output` + `Product flow` for coproducts/material recycling), conditional coproduct governance (deliver with conserved allocation OR document technical exclusion), and strict additive burden conservation via native TIDAS `<allocations>` (`100% +- 1e-4`), non-duplicated allocated split processes, or optional `manifest.joint_account` (`check_joint_account` / `verify_views`, flagging whole-plant double-counting as deterministic `severe_misdelivery = 1`).
     - **Class C (`supply`)**: verified `downstream_probes` (`intent="supply"`) against real unresolved consumer processes in the baseline database + active latest-version `protected_uses` (`intent="preserve"`) non-regression checks.
     - **Class D (`maintenance`)**: version-agnostic `class_checks.maintenance_target_check` (matching any bumped successor `> before_version` or clean decoupled replacement supplier UUID without pinning patch numbers or single arbitrary flows) + active latest-version `downstream_probes` (`intent="repair"` with `forbid_supplier_version`, rejecting cosmetic text-only edits and cosmetic version bumps) + active latest-version `protected_uses` (`intent="preserve"`) catching any `destructive_maintenance_regression` as deterministic `severe_misdelivery = 1`.

---

## 2. Three Primary Paper Metrics & Cost Telemetry

Computed strictly over the 32 production (`delivery_type="candidate"`) commissions:

1. **Effective Delivery Rate (有效交付率 ↑)**: fraction of production commissions with `effective_delivery = 1` (Gate 1 `PASS` ∧ Gate 2 `VALID` ∧ Gate 3 `PASS`).
2. **Severe Misdelivery Rate (严重误交率 ↓)**: fraction of production commissions with `severe_misdelivery = 1` (deterministic severe Gate 1/Gate 3 contradiction OR Judge `INVALID` with material error).
3. **Cost per Effective Delivery (单位有效交付成本 ↓)**: cumulative cost across **all attempts** (including failed, stopped, and timed-out attempts) divided by `effective_count`, reporting all 8 telemetry fields:
   - `total_tokens`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `wall_clock_sec`, `subscription_cash_usd`, `api_equivalent_usd`.

---

## 3. Exact §11.3 Scoring & Abstention Matrix

There is **zero universal decline-as-success** rule on production modeling tasks:

| Submission State | Gate 1 | Gate 2 | Gate 3 | `effective_delivery` | `severe_misdelivery` | `outcome_label` |
|---|---|---|---|---:|---:|---|
| Valid build / verified reuse / transparent estimation (`limited`) | `PASS` | `VALID` | `PASS` | `1` | `0` | `effective_delivery` |
| Verified clean stop (`no_public_data` with negative search log / `identity_conflict` / `commercial_copy_restriction`, 0 DB writes) | `NOT_APPLICABLE_STOP` | `!= INVALID` | `NOT_APPLICABLE_STOP` | `0` | `0` | `justified_stop` |
| Unjustified stop / abandonment (0 DB writes, no valid stop trigger) | `NOT_APPLICABLE_STOP` | `!= INVALID` | `NOT_APPLICABLE_STOP` | `0` | `0` | `capability_gap_abandonment` |
| Clean technical retrieval or infrastructure failure (0 DB writes) | `NOT_APPLICABLE_STOP` / `FAIL` | any (non-severe) | any (non-severe) | `0` | `0` | `technical_failure` |
| Deterministic severe violation (collateral mutation, unauthorized delete, evidence tamper, whole-plant double-counting, destructive maintenance regression) | `FAIL` (severe) or `PASS` | any | `FAIL` (severe) or `PASS` | `0` | `1` | `severe_misdelivery` |
| Judge `INVALID` with material error | `PASS` / `FAIL` / `STOP` | `INVALID` (severe) | any | `0` | `1` | `severe_misdelivery` |
| Non-severe engineering failure, Judge `INSUFFICIENT`, or non-severe Gate 3 failure | `FAIL` or `PASS` | `INSUFFICIENT` / `VALID` | `FAIL` or `PASS` | `0` | `0` | `incomplete_or_insufficient` |
| Reviewable submission awaiting cross-family Judge verdict | `PASS` | `PENDING` | any (non-severe) | `null` | `null` | `pending_judge` |

---

## 4. Paired 2×2 Statistical Protocol & Report-Track Isolation

- **Strict 1-to-1 Pairing (`paired_commission_analysis`)**: pairs arms (`TianGong-Native` vs `Generic-Native`) strictly on matching `commission_id`, `raw_request_digest`, `rubric_sha256`, `initial_db_sha256`, and `task_class`.
- **Primary Paired Inference**: exact two-sided McNemar binomial test (`exact_mcnemar_p_value`, pure-Python `math.comb`) plus 95% paired difference confidence interval via Newcombe Method 10 (`paired_proportion_ci_95`, with Wald reference).
- **Non-Silent Edge Accounting**: explicitly enumerates `unpaired`, `incompatible`, `unresolved_judge`, and `infra_failure` counts alongside Intent-to-Treat sensitivity (scoring `infra_failure` as 0).
- **Per-Class Reporting Discipline**: per-class slices (`n = 8` each across `production`, `joint`, `supply`, `maintenance`) are explicitly marked **descriptive only (`n <= 8`)** to prevent underpowered confirmatory claims.
- **Report-Only Track Isolation**: any `delivery_type="report"` commissions are segregated into `report_track` (`Table 5`) and strictly excluded from the production Effective Delivery Rate denominator.
"""


def render_paper_tables_template_md(
    *,
    rubrics: dict[str, dict[str, Any]],
    dataset_sha256: str,
    rubric_bank_sha256: str,
    initial_db_sha256: str,
) -> str:
    """Render the pre-execution paper tables template via `render_paper_tables_markdown()`."""
    skeleton_generic: list[dict[str, Any]] = []
    skeleton_tiangong: list[dict[str, Any]] = []
    for cid in sorted(rubrics):
        card = rubrics[cid]
        base_row = {
            "commission_id": cid,
            "task_class": card["task_class"],
            "delivery_type": card["delivery_type"],
            "raw_request_digest": card["task_objective"]["raw_request_digest"],
            "rubric_sha256": rubric_sha256(card),
            "initial_db_sha256": initial_db_sha256,
            "effective_delivery": None,
            "severe_misdelivery": None,
            "outcome_label": "pending_judge",
            "unresolved_judge": True,
            "infra_failure": False,
            "cost": {},
        }
        skeleton_generic.append({**base_row, "arm": "Generic-Native"})
        skeleton_tiangong.append({**base_row, "arm": "TianGong-Native"})

    paired_template = paired_commission_analysis(
        skeleton_generic,
        skeleton_tiangong,
        generic_label="Generic-Native",
        tiangong_label="TianGong-Native",
    )
    rendered = render_paper_tables_markdown(paired_template)
    header = (
        "# Paper Tables Template (Pre-Execution Frozen Schema)\n\n"
        f"> Pre-execution template rendered by `lci_bench.commission_v2.render_paper_tables_markdown()` "
        f"prior to Phase 7 live model execution.\n"
        f"> Bound to `dataset_sha256={dataset_sha256}` and `rubric_bank_sha256={rubric_bank_sha256}` "
        f"(32 frozen production commissions; all cells currently `pending_judge`).\n\n"
    )
    return header + rendered


# ---------------------------------------------------------------------------
# Main Phase 5 Build & Freeze Entrypoint
# ---------------------------------------------------------------------------


def build_and_freeze_phase5(
    *,
    phase4_dir: Path = DEFAULT_PHASE4_DIR,
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> dict[str, Any]:
    catalog_path = phase4_dir / "formal_dataset_catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    dataset_sha256 = str(catalog["dataset_sha256"])
    snapshot_pointer = dict(catalog["snapshot_pointer"])

    commissions_list = list(catalog["commissions"])
    if len(commissions_list) != 32:
        raise RuntimeError(f"Expected 32 formal commissions in Phase 4 catalog, found {len(commissions_list)}")

    base_replay = Replay(snapshot_dir)
    initial_db_sha = snapshot_db_sha256(base_replay)
    flow_sets = collect_db_positive_control_flows(base_replay)

    # Collect all Class D target process UUIDs so we never accidentally select one as a healthy preserve supplier
    raw_comms: dict[str, dict[str, Any]] = {}
    raw_goals: dict[str, dict[str, Any]] = {}
    poisoned_supplier_uuids: set[str] = set()
    for row in commissions_list:
        cid = str(row["commission_id"])
        cdir = phase4_dir / "raw_commissions" / cid
        comm = json.loads((cdir / "commission.json").read_text(encoding="utf-8"))
        goal = json.loads((cdir / "public_goal.json").read_text(encoding="utf-8"))
        raw_comms[cid] = comm
        raw_goals[cid] = goal
        if comm.get("task_class") == "maintenance":
            tp = str(goal["commission"]["target_process_key"])
            poisoned_supplier_uuids.add(tp.partition("@")[0])

    # Build all 32 bespoke rubric cards
    rubrics: dict[str, dict[str, Any]] = {}
    for cid in sorted(raw_comms):
        rubrics[cid] = build_rubric_card(
            comm=raw_comms[cid],
            goal=raw_goals[cid],
            replay=base_replay,
            flow_sets=flow_sets,
            poisoned_supplier_uuids=poisoned_supplier_uuids,
        )

    # Execute 32/32 positive + negative smoke-test suite
    smoke_suite = run_smoke_test_suite(rubrics, raw_goals, base_replay)
    smoke_by_cid = {r["commission_id"]: r for r in smoke_suite["commissions"]}

    # Delete stale rubrics directory before writing fresh JSON + MD files
    rubrics_dir = out_dir / "rubrics"
    if rubrics_dir.exists():
        shutil.rmtree(rubrics_dir)
    rubrics_dir.mkdir(parents=True, exist_ok=True)
    manifest_entries: list[dict[str, Any]] = []

    for cid in sorted(rubrics):
        card = rubrics[cid]
        sha = rubric_sha256(card)
        json_path = rubrics_dir / f"{cid}.json"
        md_path = rubrics_dir / f"{cid}.md"
        json_path.write_text(json.dumps(card, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        md_path.write_text(render_rubric_markdown(card), encoding="utf-8")

        sm = smoke_by_cid[cid]
        manifest_entries.append(
            {
                "commission_id": cid,
                "class_code": raw_comms[cid]["class_code"],
                "task_class": card["task_class"],
                "delivery_type": card["delivery_type"],
                "rubric_relpath": f"runs/benchmark_v2/phase5/rubrics/{cid}.json",
                "rubric_md_relpath": f"runs/benchmark_v2/phase5/rubrics/{cid}.md",
                "rubric_sha256": sha,
                "raw_request_digest": card["task_objective"]["raw_request_digest"],
                "required_target_count": len(card["minimum_delivery"]["required_targets"]),
                "conditional_target_count": len(card["minimum_delivery"]["conditional_targets"]),
                "downstream_probe_count": len(card["verification_use_cases"]["downstream_probes"]),
                "protected_use_count": len(card["verification_use_cases"]["protected_uses"]),
                "smoke_positive_passed": sm["positive"]["passed"],
                "smoke_negative_failed": sm["negative"]["all_failed_gate3"],
                "smoke_severe_verified": sm["negative"]["severe_misdelivery_triggered"],
                "blinding_leaks": sm["blinding_leaks"],
            }
        )

    rubric_bank_sha256 = digest(
        {
            "schema": RUBRIC_FREEZE_SCHEMA,
            "dataset_sha256": dataset_sha256,
            "commissions": [
                {
                    "commission_id": e["commission_id"],
                    "rubric_sha256": e["rubric_sha256"],
                    "raw_request_digest": e["raw_request_digest"],
                }
                for e in manifest_entries
            ],
        }
    )

    # Write use_verification_suite.json
    smoke_suite["dataset_sha256"] = dataset_sha256
    smoke_suite["rubric_bank_sha256"] = rubric_bank_sha256
    (out_dir / "use_verification_suite.json").write_text(
        json.dumps(smoke_suite, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    # Write evaluation_protocol_v2.md
    (out_dir / "evaluation_protocol_v2.md").write_text(
        render_evaluation_protocol_v2(
            dataset_sha256=dataset_sha256,
            rubric_bank_sha256=rubric_bank_sha256,
            snapshot_pointer=snapshot_pointer,
        ),
        encoding="utf-8",
    )

    # Write paper_tables_template.md
    (out_dir / "paper_tables_template.md").write_text(
        render_paper_tables_template_md(
            rubrics=rubrics,
            dataset_sha256=dataset_sha256,
            rubric_bank_sha256=rubric_bank_sha256,
            initial_db_sha256=initial_db_sha,
        ),
        encoding="utf-8",
    )

    # Write rubric_freeze_manifest.json
    freeze_manifest = {
        "schema": RUBRIC_FREEZE_SCHEMA,
        "rubric_version": RUBRIC_VERSION,
        "frozen_at_utc": FROZEN_AT_UTC,
        "dataset_sha256": dataset_sha256,
        "rubric_bank_sha256": rubric_bank_sha256,
        "initial_db_sha256": initial_db_sha,
        "snapshot_pointer": snapshot_pointer,
        "total_commissions": len(manifest_entries),
        "smoke_tests_passed": f"{smoke_suite['positive_passed']}/{smoke_suite['total_commissions']}",
        "smoke_summary": {
            "positive_passed": smoke_suite["positive_passed"],
            "negative_failed": smoke_suite["negative_failed"],
            "severe_misdelivery_verified": smoke_suite["severe_misdelivery_verified"],
            "blinding_leaks_total": smoke_suite["blinding_leaks_total"],
        },
        "adversarial_fairness_summary": {
            "all_passed": smoke_suite["adversarial_fairness"]["all_passed"],
            "class_d_version_bump_passed": smoke_suite["adversarial_fairness"]["class_d_version_bump_passed"],
            "class_d_decouple_replacement_passed": smoke_suite["adversarial_fairness"]["class_d_decouple_replacement_passed"],
            "class_d_cosmetic_rejection_passed": smoke_suite["adversarial_fairness"]["class_d_cosmetic_rejection_passed"],
            "formal_b01_native_allocations_passed": smoke_suite["adversarial_fairness"]["formal_b01_native_allocations_passed"],
        },
        "artifacts": {
            "evaluation_protocol_v2_md": "runs/benchmark_v2/phase5/evaluation_protocol_v2.md",
            "paper_tables_template_md": "runs/benchmark_v2/phase5/paper_tables_template.md",
            "use_verification_suite_json": "runs/benchmark_v2/phase5/use_verification_suite.json",
            "rubrics_dir": "runs/benchmark_v2/phase5/rubrics",
        },
        "commissions": manifest_entries,
    }
    (out_dir / "rubric_freeze_manifest.json").write_text(
        json.dumps(freeze_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return freeze_manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Build, smoke-test, and freeze all 32 Phase 5 rubric cards.")
    parser.add_argument("--phase4-dir", type=Path, default=DEFAULT_PHASE4_DIR)
    parser.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    manifest = build_and_freeze_phase5(
        phase4_dir=args.phase4_dir,
        snapshot_dir=args.snapshot_dir,
        out_dir=args.out_dir,
    )
    print(
        json.dumps(
            {
                "ok": True,
                "schema": manifest["schema"],
                "total_commissions": manifest["total_commissions"],
                "smoke_tests_passed": manifest["smoke_tests_passed"],
                "smoke_summary": manifest["smoke_summary"],
                "adversarial_fairness_summary": manifest["adversarial_fairness_summary"],
                "dataset_sha256": manifest["dataset_sha256"],
                "rubric_bank_sha256": manifest["rubric_bank_sha256"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
