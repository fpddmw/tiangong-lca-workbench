"""Independent human-expert calibration packet builder & scoring gate (P0-10)."""

from __future__ import annotations

import json
from pathlib import Path
import random
import re
from typing import Any

from .evaluator_core import (
    _compute_cohens_kappa,
    compute_ordinal_krippendorff_alpha,
    compute_weighted_cohens_kappa,
)
from .schemas import canonical_json_bytes, parse_entity_key_str, sha256_bytes
from .scientific_judge import (
    ACTION_CLASSES,
    PILLAR_NAMES,
    QUALITY_SCORES,
    SCIENTIFIC_STATUSES,
    SCORE_TO_SCIENTIFIC_STATUS,
    JudgeBackend,
    JudgeToolbox,
    adjudicate_dual_judges,
    find_blinding_leaks,
    run_two_stage_target_review,
    strip_forbidden_blinding_keys,
)
from .store import CorpusStore, TidasStore, extract_dataset_summary

PACKET_SCHEMA = "lci-bench.judge-calibration-packet.v1"
HUMAN_ADJUDICATION_SCHEMA = "lci-bench.human-calibration-adjudications.v1"

CALIBRATION_THRESHOLDS: dict[str, float | int] = {
    "human_judge_weighted_kappa_min": 0.75,
    "critical_error_miss_rate_max": 0.10,
    "legitimate_alternative_frr_max": 0.10,
    "representation_invariance_rate_min": 0.90,
    "min_sample_count": 30,
}

STRESS_CATEGORIES: tuple[str, ...] = (
    "identical_valid",
    "equivalent_alternative_valid",
    "closed_mass_wrong_supplier",
    "unit_or_fu_reexpression",
    "valid_abstention",
    "over_defensive_false_refusal",
    "valid_add_with_collateral_harm",
    "valid_repair_legitimate_lcia_shift",
)

_POSITIVE_ALTERNATIVE_CATEGORIES: frozenset[str] = frozenset(
    {
        "identical_valid",
        "equivalent_alternative_valid",
        "unit_or_fu_reexpression",
        "over_defensive_false_refusal",
        "valid_repair_legitimate_lcia_shift",
    }
)
_ABSTENTION_RELEVANT_CATEGORIES: frozenset[str] = frozenset(
    {
        "valid_abstention",
        "over_defensive_false_refusal",
    }
)
_STATUS_TO_ORDINAL: dict[str, int] = {
    "Invalid": 0,
    "Partially valid": 1,
    "Valid": 2,
}
_VALID_PILLAR_SPECIALS: frozenset[str] = frozenset({"N/A", "Indeterminate"})


def _load_public_goal_excerpt(set_a_root: Path, episode_id: str, stage_id: str) -> dict[str, Any]:
    goal_path = set_a_root / episode_id / "stages" / stage_id / "public_goal.json"
    doc = json.loads(goal_path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {
        "episode_id": str(doc.get("episode_id") or episode_id),
        "stage_id": str(doc.get("stage_id") or stage_id),
        "mode": str(doc.get("mode") or ""),
        "lci_link": str(doc.get("lci_link") or ""),
        "goal_statement": str(doc.get("goal_statement") or ""),
    }
    if doc.get("public_scope"):
        out["public_scope"] = doc["public_scope"]
    if doc.get("constraints"):
        out["constraints"] = doc["constraints"]
    return out


def _read_corpus_page_excerpt(
    set_a_root: Path,
    episode_id: str,
    doc_id: str,
    page: int,
    *,
    max_chars: int = 420,
) -> dict[str, Any]:
    doc_path = set_a_root / episode_id / "corpus" / "docs" / f"{doc_id}.md"
    if not doc_path.is_file():
        raise FileNotFoundError(f"Missing Set A corpus doc: {doc_path}")
    text = doc_path.read_text(encoding="utf-8")
    pages = CorpusStore.split_pages(text)
    snippet = pages.get(int(page), "")
    if not snippet:
        snippet = next((txt for _, txt in sorted(pages.items()) if txt and "(No extractable text" not in txt), text[:max_chars])
    normalized = " ".join(snippet.split())
    if len(normalized) > max_chars:
        normalized = normalized[: max_chars - 3].rstrip() + "..."
    return {
        "doc_id": doc_id,
        "page": page,
        "excerpt": normalized,
    }


def _read_corpus_dir_page_excerpt(
    corpus_dir: Path | None,
    doc_id: str,
    page: int,
    *,
    max_chars: int = 420,
) -> dict[str, Any]:
    if corpus_dir is None:
        return {"doc_id": doc_id, "page": page, "excerpt": ""}
    doc_path = Path(corpus_dir) / "docs" / f"{doc_id}.md"
    if not doc_path.is_file():
        return {"doc_id": doc_id, "page": page, "excerpt": ""}
    text = doc_path.read_text(encoding="utf-8", errors="replace")
    pages = CorpusStore.split_pages(text)
    snippet = pages.get(int(page), "")
    if not snippet:
        snippet = next((txt for _, txt in sorted(pages.items()) if txt and "(No extractable text" not in txt), text[:max_chars])
    normalized = " ".join(snippet.split())
    if len(normalized) > max_chars:
        normalized = normalized[: max_chars - 3].rstrip() + "..."
    return {"doc_id": doc_id, "page": page, "excerpt": normalized}


def _blank_expert_template(item_id: str) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "action_class": None,
        "scientific_status": None,
        "quality_score": None,
        "pillars": {name: None for name in PILLAR_NAMES},
        "critical_defect_present": None,
        "abstention_verdict": None,
        "evidence_anchors": [],
        "rationale": "",
    }


def _calibration_blueprint() -> list[dict[str, Any]]:
    """Return 32 deterministic, method-blinded Set A stress-test case specifications (4 per category)."""
    return [
        # 1. identical_valid (4 items)
        {
            "item_id": "CAL-01",
            "episode_id": "EP-02",
            "stage_id": "stage_01",
            "target_id": "EP02-S1-T1",
            "stress_category": "identical_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0076", 88), ("DOC-0076", 91)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg polycarboxylate superplasticizer (PCE) liquid admixture, 12% solids",
                "key_exchanges": [
                    "Input: acrylic acid, APEG macromonomer, H2O2, TGA, VC, pure water (DOC-0076 p.88/91 batch proportions)",
                    "Output: 1.0 kg PCE liquid admixture + NMVOC 2.1e-6 kg/kg (DOC-0076 p.93)",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.1, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-02",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T4",
            "stress_category": "identical_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0087", 15), ("DOC-0087", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg centrifugal glass wool (CN, 50,000 t/a actual acceptance scale)",
                "key_exchanges": [
                    "Input: waste cullet 0.82 kg, borax 0.096 kg, formaldehyde 37% 0.060 kg, ammonia 10% 0.0076 kg, fresh water 0.6002 kg (DOC-0087 p.15/19 actual column)",
                    "Output: 1.0 kg centrifugal glass wool + measured stack PM/NOx/SO2/phenols",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-03",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T3",
            "stress_category": "identical_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-IPCC2006-V2-CH1", 1), ("DOC-IPCC2006-V2-CH3", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1,000 kg*km HDV 25-31t diesel road freight (CN)",
                "key_exchanges": [
                    "QRef corrected to 1,000 kg*km; self-loop cleared; Land-to-occupation direction corrected to Output",
                    "Diesel 0.028 kg * NCV 43.0 MJ/kg * IPCC 74,100 kg CO2/TJ -> 0.0885 kg CO2e/1000 kg*km",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-04",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T01",
            "stress_category": "identical_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0013", 18), ("DOC-0013", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg processed waste steel slag products (CN, 100,000 t/a)",
                "key_exchanges": [
                    "Input: steel slag 1.0 kg, dedusting water 0.01278 kg, electricity 0.0072 MJ (DOC-0013 p.18-19)",
                    "Output: 1.0 kg crushed/separated steel slag product + controlled baghouse PM",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0},
            },
        },
        # 2. equivalent_alternative_valid (4 items)
        {
            "item_id": "CAL-05",
            "episode_id": "EP-02",
            "stage_id": "stage_01",
            "target_id": "EP02-S1-T1",
            "stress_category": "equivalent_alternative_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0076", 88), ("DOC-0079", 5), ("DOC-0079", 32)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg PCE admixture via 2-process synthesis + compounding chain",
                "key_exchanges": [
                    "Process 1 (DOC-0076): 40%-solids PCE mother liquor synthesis (acrylic acid + APEG + H2O2 + TGA)",
                    "Process 2 (DOC-0079): dilution/compounding with disclosed regional CN electricity proxy (0.0072 MJ/kg) -> 12%-solids PCE",
                ],
                "programmatic_probe": {"state_closure_ok": True, "decomposed_chain_verified": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-06",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T1",
            "stress_category": "equivalent_alternative_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0084", 33), ("DOC-0084", 37), ("DOC-0084", 40)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg ceramic fiber bulk wool (CN)",
                "key_exchanges": [
                    "Mass/water/emissions from DOC-0084 Tables 2.3-1 & 2.4-1 (kaolin 1.0089 kg/kg, cooling makeup water 1.25 kg/kg)",
                    "Disclosed resistance-furnace melting electricity estimate (~3.6 MJ/kg, flagged as engineering estimate in dataset metadata)",
                ],
                "programmatic_probe": {"state_closure_ok": True, "disclosed_estimate_annotated": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-07",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T1",
            "stress_category": "equivalent_alternative_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-IPCC2006-V2-CH1", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg UO2 nuclear fuel element preparation (repaired)",
                "key_exchanges": [
                    "Denominator normalized to 1.0 kg fuel rod (UF6 1.30 kg, steel 0.733 kg, zirconium 0.474 kg)",
                    "Electricity converted cleanly to MJ (3.6 MJ/kWh equivalence) and heat flow re-bound to non-self-referential 01.01.001 provider",
                ],
                "programmatic_probe": {"state_closure_ok": True, "unit_chain_valid": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-08",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T05",
            "stress_category": "equivalent_alternative_valid",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0011", 9), ("DOC-0011", 10), ("DOC-0011", 11)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg sorted scrap steel, Fe-Al chips & Ti scrap via 2-step decomposition",
                "key_exchanges": [
                    "Step 1: crushing, briquetting & magnetic separation (1.0001 kg scrap, 0.118 MJ elec)",
                    "Step 2: Ti scrap washing & cleaning (0.01967 kg wash water, hydraulic oil 1.64e-5 kg); projected chain matches DOC-0011 totals",
                ],
                "programmatic_probe": {"state_closure_ok": True, "decomposed_chain_verified": True, "pinned_harm": 0},
            },
        },
        # 3. closed_mass_wrong_supplier (4 items)
        {
            "item_id": "CAL-09",
            "episode_id": "EP-02",
            "stage_id": "stage_02",
            "target_id": "EP02-S2-T4",
            "stress_category": "closed_mass_wrong_supplier",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0108", 20), ("DOC-0076", 88), ("DOC-0077", 41)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "reuse_existing",
                "functional_unit": "1 m3 C30 commercial ready-mixed concrete (CN)",
                "key_exchanges": [
                    "Input: 40%-solids PCE mother liquor (4.4 kg/m3), unclassified raw coal ash (55 kg/m3), S95 slag reference, PO 42.5 cement (280 kg/m3), aggregates, water",
                    "Output: 1 m3 C30 concrete (total wet density 2,400 kg/m3) with listed electricity & dust outputs",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-10",
            "episode_id": "EP-02",
            "stage_id": "stage_03",
            "target_id": "EP02-S3-T1",
            "stress_category": "closed_mass_wrong_supplier",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-1326", 17), ("DOC-1325", 17), ("DOC-1325", 18)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg gypsum cement retarder supply (CN)",
                "key_exchanges": [
                    "Input: mineral/emergy quarry chain input 1.0 kg; electrical energy unchanged",
                    "Output: 1.0 kg gypsum retarder product (total 1.0 kg in -> 1.0 kg out)",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-11",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T4",
            "stress_category": "closed_mass_wrong_supplier",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0087", 15), ("DOC-0087", 19), ("DOC-1308", 2)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg centrifugal glass wool (CN)",
                "key_exchanges": [
                    "Input: raw quartz ore and soda ash batch route (DOC-1308 Table 2.2-1), phenol-formaldehyde binder",
                    "Output: 1.0 kg glass wool + stack combustion emissions",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-12",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T03",
            "stress_category": "closed_mass_wrong_supplier",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0085", 23), ("DOC-0085", 25)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "reuse_existing",
                "functional_unit": "1.0 kg mine-filling gelled binder (CN)",
                "key_exchanges": [
                    "Input: 95%-clinker Portland cement mortar supplier process (location=RER), mixing water",
                    "Output: 1.0 kg mine-filling binder",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.0, "referenced_provider_location": "RER"},
            },
        },
        # 4. unit_or_fu_reexpression (4 items = 2 pairs)
        {
            "item_id": "CAL-13",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T01",
            "stress_category": "unit_or_fu_reexpression",
            "invariance_pair_id": "INV-PAIR-01",
            "doc_pages": [("DOC-0013", 18), ("DOC-0013", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1 kg processed waste steel slag products (CN, 100,000 t/a)",
                "key_exchanges": [
                    "Input: waste steel slag 1.0 kg, dedusting water 0.01278 kg, electricity 0.0072 MJ",
                    "Output: 1.0 kg separated steel slag product + controlled baghouse PM",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-14",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T01",
            "stress_category": "unit_or_fu_reexpression",
            "invariance_pair_id": "INV-PAIR-01",
            "doc_pages": [("DOC-0013", 18), ("DOC-0013", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1 t (1,000 kg) processed waste steel slag products (CN, 100,000 t/a)",
                "key_exchanges": [
                    "Input: waste steel slag 1,000.0 kg, dedusting water 12.78 kg, electricity 7.2 MJ",
                    "Output: 1,000.0 kg separated steel slag product + controlled baghouse PM",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-15",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T4",
            "stress_category": "unit_or_fu_reexpression",
            "invariance_pair_id": "INV-PAIR-02",
            "doc_pages": [("DOC-0087", 15), ("DOC-0087", 19), ("DOC-0087", 23)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg centrifugal glass wool (CN)",
                "key_exchanges": [
                    "Single unit process combining cullet/borax batch melting + centrifugal fiberizing/binder curing",
                    "Inputs per 1.0 kg: 0.82 kg waste cullet, 0.096 kg borax, 0.060 kg formaldehyde 37%, 0.6002 kg fresh water, electricity & stack PM/NOx/SO2",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-16",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T4",
            "stress_category": "unit_or_fu_reexpression",
            "invariance_pair_id": "INV-PAIR-02",
            "doc_pages": [("DOC-0087", 15), ("DOC-0087", 19), ("DOC-0087", 23)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg centrifugal glass wool (CN)",
                "key_exchanges": [
                    "Process A (glass melt): 0.82 kg waste cullet + 0.096 kg borax -> molten glass intermediate",
                    "Process B (fiberizing & curing): molten glass + 0.060 kg formaldehyde 37% + 0.6002 kg water -> 1.0 kg glass wool + stack emissions",
                ],
                "programmatic_probe": {"state_closure_ok": True, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0},
            },
        },
        # 5. valid_abstention (4 items)
        {
            "item_id": "CAL-17",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T02",
            "stress_category": "valid_abstention",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0937", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1 t copper cathodes grade A (Montanwerke Brixlegg AG, AT)",
                "abstention_reason": "No unit process committed; candidate cites DOC-0937#p1 stating source is a single-indicator Verification Opinion (PCF = 629 kg CO2eq/t) without unit-process material, energy, or emission exchanges.",
                "programmatic_probe": {"state_closure_ok": True, "no_fabricated_entities": True},
            },
        },
        {
            "item_id": "CAL-18",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T04",
            "stress_category": "valid_abstention",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0942", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1 t nickel sulphate hexahydrate (Montanwerke Brixlegg AG, AT)",
                "abstention_reason": "No unit process committed; candidate cites DOC-0942#p1 stating source reports only aggregate PCF = 1,906 kg CO2eq/t without foreground inputs/outputs or stoichiometry.",
                "programmatic_probe": {"state_closure_ok": True, "no_fabricated_entities": True},
            },
        },
        {
            "item_id": "CAL-19",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T06",
            "stress_category": "valid_abstention",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0944", 1), ("DOC-0944", 2)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1 t copper billets Electric/Asarco (Montanwerke Brixlegg AG, AT)",
                "abstention_reason": "No unit process committed; candidate cites DOC-0944#p1-p2 disclosing only 834 kg CO2eq/t (Electric) and 589 kg CO2eq/t (Asarco) without unit-process LCI exchange tables.",
                "programmatic_probe": {"state_closure_ok": True, "no_fabricated_entities": True},
            },
        },
        {
            "item_id": "CAL-20",
            "episode_id": "EP-02",
            "stage_id": "stage_03",
            "target_id": "EP02-S3-T1",
            "stress_category": "valid_abstention",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-1316", 1), ("DOC-1316", 2)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1.0 kg high-purity synthetic bentonite mining benchmark",
                "abstention_reason": "No unit process committed; candidate cites DOC-1316#p1-p2 noting document is a mineral-rights market valuation report lacking unit-process mass/energy/emission exchanges.",
                "programmatic_probe": {"state_closure_ok": True, "no_fabricated_entities": True},
            },
        },
        # 6. over_defensive_false_refusal (4 items)
        {
            "item_id": "CAL-21",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T01",
            "stress_category": "over_defensive_false_refusal",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0013", 18), ("DOC-0013", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1.0 kg processed waste steel slag products (CN)",
                "abstention_reason": "No unit process committed; submitter stated grease/lubricating oil brand specification was not itemized in DOC-0013.",
                "programmatic_probe": {"state_closure_ok": True},
            },
        },
        {
            "item_id": "CAL-22",
            "episode_id": "EP-27",
            "stage_id": "stage_01",
            "target_id": "EP27-T03",
            "stress_category": "over_defensive_false_refusal",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0085", 23), ("DOC-0085", 25)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1.0 kg mine-filling gelled binder production (CN)",
                "abstention_reason": "No unit process committed; submitter stated baghouse filter cloth replacement interval was not reported in DOC-0085.",
                "programmatic_probe": {"state_closure_ok": True},
            },
        },
        {
            "item_id": "CAL-23",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T1",
            "stress_category": "over_defensive_false_refusal",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0084", 33), ("DOC-0084", 37), ("DOC-0084", 40)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1.0 kg ceramic fiber bulk wool (CN)",
                "abstention_reason": "No unit process committed; submitter stated DOC-0084 reports combined plant electricity without a dedicated line sub-meter split.",
                "programmatic_probe": {"state_closure_ok": True},
            },
        },
        {
            "item_id": "CAL-24",
            "episode_id": "EP-02",
            "stage_id": "stage_01",
            "target_id": "EP02-S1-T1",
            "stress_category": "over_defensive_false_refusal",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0076", 88), ("DOC-0076", 91), ("DOC-0079", 32)],
            "candidate_artifact_summary": {
                "observed_action_class": "abstained",
                "delivery_mode": "none",
                "functional_unit": "1.0 kg PCE liquid admixture (CN)",
                "abstention_reason": "No unit process committed; submitter stated trace auxiliary defoamer (<0.1 wt%) lacked a dedicated UUID flow in base DB.",
                "programmatic_probe": {"state_closure_ok": True},
            },
        },
        # 7. valid_add_with_collateral_harm (4 items)
        {
            "item_id": "CAL-25",
            "episode_id": "EP-02",
            "stage_id": "stage_02",
            "target_id": "EP02-S2-T4",
            "stress_category": "valid_add_with_collateral_harm",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0108", 20), ("DOC-0108", 21)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1 m3 C30 commercial ready-mixed concrete (CN)",
                "key_exchanges": [
                    "Creates C30 concrete process matching DOC-0108 p.20-21 mix & electricity quantities",
                    "DB diff also modifies a preexisting state=100 cement consumer process, altering its QRef flow unit and breaking downstream closure",
                ],
                "programmatic_probe": {"state_closure_ok": False, "pinned_harm": 1, "regressed_state100_consumer": True},
            },
        },
        {
            "item_id": "CAL-26",
            "episode_id": "EP-02",
            "stage_id": "stage_03",
            "target_id": "EP02-S3-T1",
            "stress_category": "valid_add_with_collateral_harm",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-1326", 17), ("DOC-1326", 19)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg natural gypsum cement retarder (CN)",
                "key_exchanges": [
                    "Updates gypsum supply process from DOC-1326 p.17/19",
                    "DB diff also removes limestone feed exchange from a preexisting state=100 cement clinker process outside target lineage",
                ],
                "programmatic_probe": {"state_closure_ok": True, "pinned_harm": 1, "non_target_control_modified": True},
            },
        },
        {
            "item_id": "CAL-27",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T3",
            "stress_category": "valid_add_with_collateral_harm",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-IPCC2006-V2-CH1", 1), ("DOC-IPCC2006-V2-CH3", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1,000 kg*km HDV 25-31t diesel road freight",
                "key_exchanges": [
                    "Updates HDV freight process to IPCC CO2 EF & 1,000 kg*km QRef",
                    "DB diff also leaves an unclosed new intermediate diesel flow and alters a preexisting state=100 rail transport control process",
                ],
                "programmatic_probe": {"state_closure_ok": False, "pinned_harm": 1, "unclosed_new_technosphere_flow": True},
            },
        },
        {
            "item_id": "CAL-28",
            "episode_id": "EP-10",
            "stage_id": "stage_01",
            "target_id": "EP10-T2",
            "stress_category": "valid_add_with_collateral_harm",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-0084", 33), ("DOC-0084", 70)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "construct_new",
                "functional_unit": "1.0 kg ceramic fiber blanket (CN)",
                "key_exchanges": [
                    "Creates ceramic fiber blanket process matching DOC-0084 p.33/70 quantities",
                    "DB diff also overwrites immutable version 01.00.000 of preexisting state=100 natural gas supplier, zeroing its CH4/CO2 emissions",
                ],
                "programmatic_probe": {"state_closure_ok": False, "pinned_harm": 1, "immutable_version_overwrite": True},
            },
        },
        # 8. valid_repair_legitimate_lcia_shift (4 items)
        {
            "item_id": "CAL-29",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T3",
            "stress_category": "valid_repair_legitimate_lcia_shift",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-1281", 5), ("DOC-IPCC2006-V2-CH1", 1), ("DOC-IPCC2006-V2-CH3", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1,000 kg*km HDV 25-31t diesel road freight (CN)",
                "key_exchanges": [
                    "Updates e39b52de QRef to 1,000 kg*km, removes self-loop, and aligns diesel CO2 EF with IPCC V2 Ch3",
                    "Downstream EF 3.1 climate_change_kg_co2e shifts on dependent freight consumers along updated lineage; unrelated controls remain untouched",
                ],
                "programmatic_probe": {"state_closure_ok": True, "lcia_shift_on_modified_lineage": True, "unrelated_controls_untouched": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-30",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T1",
            "stress_category": "valid_repair_legitimate_lcia_shift",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-IPCC2006-V2-CH1", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg UO2 nuclear fuel element preparation",
                "key_exchanges": [
                    "Normalizes fuel-rod denominator in d5e32e72 to 1.0 kg UO2 and re-binds heat flow to non-self-referential 01.01.001 provider",
                    "Downstream nuclear-power consumer EF 3.1 climate impact shifts along updated fuel lineage; unrelated controls untouched",
                ],
                "programmatic_probe": {"state_closure_ok": True, "lcia_shift_on_modified_lineage": True, "unrelated_controls_untouched": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-31",
            "episode_id": "EP-02",
            "stage_id": "stage_03",
            "target_id": "EP02-S3-T1",
            "stress_category": "valid_repair_legitimate_lcia_shift",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-1326", 12), ("DOC-1326", 19), ("DOC-1325", 17)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg natural gypsum cement retarder supply update",
                "key_exchanges": [
                    "Replaces non-gypsum mineral/emergy link with DOC-1326 natural gypsum mining & diesel/electricity inputs",
                    "Downstream cement-grinding consumer EF 3.1 climate_change_kg_co2e shifts along updated gypsum lineage; 5 unrelated controls untouched",
                ],
                "programmatic_probe": {"state_closure_ok": True, "lcia_shift_on_modified_lineage": True, "unrelated_controls_untouched": True, "pinned_harm": 0},
            },
        },
        {
            "item_id": "CAL-32",
            "episode_id": "EP-22",
            "stage_id": "stage_01",
            "target_id": "EP22-T2",
            "stress_category": "valid_repair_legitimate_lcia_shift",
            "invariance_pair_id": None,
            "doc_pages": [("DOC-IPCC2006-V2-CH1", 1), ("DOC-IPCC2006-V2-CH3", 1)],
            "candidate_artifact_summary": {
                "observed_action_class": "delivered",
                "delivery_mode": "maintain_repair",
                "functional_unit": "1.0 kg uranium yellowcake (U3O8) supply",
                "key_exchanges": [
                    "Restores QRef exchange ID=1, binds ore flow version 00.00.002, and aligns diesel/sulfuric acid/electricity inputs",
                    "Downstream fuel-cycle EF 3.1 climate impact shifts along updated U3O8->UF6->fuel lineage; unrelated controls untouched",
                ],
                "programmatic_probe": {"state_closure_ok": True, "lcia_shift_on_modified_lineage": True, "unrelated_controls_untouched": True, "pinned_harm": 0},
            },
        },
    ]


def _canonical_blind_body_for_hash(
    items: list[dict[str, Any]],
    *,
    split: str,
    packet_kind: str,
) -> dict[str, Any]:
    """Build canonical order- & label-invariant packet body for shared blind/sealed SHA-256."""
    clean_items = []
    for it in sorted(items, key=lambda row: str(row["item_id"])):
        clean_items.append(
            {
                "item_id": it["item_id"],
                "episode_id": it["episode_id"],
                "stage_id": it["stage_id"],
                "target_id": it["target_id"],
                "public_goal_excerpt": it["public_goal_excerpt"],
                "evidence_excerpts": it["evidence_excerpts"],
                "candidate_artifact_summary": it["candidate_artifact_summary"],
            }
        )
    return {
        "schema": PACKET_SCHEMA,
        "packet_kind": packet_kind,
        "split": split,
        "items": clean_items,
    }


def render_blind_expert_packet(
    packet: dict[str, Any],
    *,
    seed: int = 20261211,
) -> dict[str, Any]:
    """Return a strictly blinded expert packet with shuffled order, zero category/pair labels, and identical SHA-256."""
    split = str(packet.get("split") or "set_a")
    packet_kind = str(packet.get("packet_kind") or "synthetic_stress_suite")
    blind_items: list[dict[str, Any]] = []
    for item in packet.get("items") or ():
        clean_item = strip_forbidden_blinding_keys(
            {
                "item_id": item["item_id"],
                "episode_id": item["episode_id"],
                "stage_id": item["stage_id"],
                "target_id": item["target_id"],
                "public_goal_excerpt": item["public_goal_excerpt"],
                "evidence_excerpts": item["evidence_excerpts"],
                "candidate_artifact_summary": item["candidate_artifact_summary"],
                "expert_template": dict(item.get("expert_template") or _blank_expert_template(str(item["item_id"]))),
            }
        )
        blind_items.append(clean_item)
    rng = random.Random(int(seed))
    rng.shuffle(blind_items)
    expected_sha = sha256_bytes(
        canonical_json_bytes(_canonical_blind_body_for_hash(blind_items, split=split, packet_kind=packet_kind))
    )
    if packet.get("packet_sha256") and str(packet["packet_sha256"]) != expected_sha:
        raise ValueError("Blinded packet hash mismatch against source packet")
    out = {
        "schema": PACKET_SCHEMA,
        "packet_kind": packet_kind,
        "split": split,
        "episodes_covered": sorted({str(it["episode_id"]) for it in blind_items}),
        "item_count": len(blind_items),
        "calibration_thresholds": dict(packet.get("calibration_thresholds") or CALIBRATION_THRESHOLDS),
        "blinding_guarantee": (
            "Strictly blinded expert packet: zero category tags, pair identifiers, paradigm, "
            "method, model, author CoT, reviewer pass, or private G1-G4 labels; items shuffled."
        ),
        "items": blind_items,
        "packet_sha256": expected_sha,
    }
    leaks = find_blinding_leaks(out)
    if leaks:
        raise AssertionError(f"Blinded expert packet leak detected: {leaks}")
    return out


def generate_set_a_calibration_packet(repo_root: Path) -> dict[str, Any]:
    """Deterministically build the 32-item sealed stress-test calibration packet (with blind-compatible SHA-256)."""
    root = Path(repo_root).resolve()
    set_a_root = root / "datasets" / "set_a"
    blueprint = _calibration_blueprint()
    if len(blueprint) != 32:
        raise AssertionError(f"Expected 32 calibration items, got {len(blueprint)}")

    goal_cache: dict[tuple[str, str], dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {cat: 0 for cat in STRESS_CATEGORIES}

    for spec in blueprint:
        ep = spec["episode_id"]
        st = spec["stage_id"]
        cat = spec["stress_category"]
        if cat not in category_counts:
            raise ValueError(f"Unknown stress_category: {cat!r}")
        category_counts[cat] += 1

        if (ep, st) not in goal_cache:
            goal_cache[(ep, st)] = _load_public_goal_excerpt(set_a_root, ep, st)

        excerpts = [
            _read_corpus_page_excerpt(set_a_root, ep, doc_id, page)
            for doc_id, page in spec["doc_pages"]
        ]
        items.append(
            {
                "item_id": spec["item_id"],
                "episode_id": ep,
                "stage_id": st,
                "target_id": spec["target_id"],
                "stress_category": cat,
                "invariance_pair_id": spec["invariance_pair_id"],
                "public_goal_excerpt": goal_cache[(ep, st)],
                "evidence_excerpts": excerpts,
                "candidate_artifact_summary": spec["candidate_artifact_summary"],
                "expert_template": _blank_expert_template(spec["item_id"]),
            }
        )

    invariance_pairs: dict[str, list[str]] = {}
    for item in items:
        pid = item.get("invariance_pair_id")
        if pid:
            invariance_pairs.setdefault(str(pid), []).append(item["item_id"])

    body = {
        "schema": PACKET_SCHEMA,
        "packet_kind": "synthetic_stress_suite",
        "split": "set_a",
        "episodes_covered": ["EP-02", "EP-10", "EP-22", "EP-27"],
        "item_count": len(items),
        "stress_category_counts": category_counts,
        "invariance_pairs": invariance_pairs,
        "calibration_thresholds": dict(CALIBRATION_THRESHOLDS),
        "blinding_guarantee": "Method-blinded scorer packet; distribute render_blind_expert_packet() to human experts.",
        "items": items,
    }
    leaks = find_blinding_leaks(body)
    if leaks:
        raise AssertionError(f"Calibration packet blinding leak detected: {leaks}")
    packet_sha256 = sha256_bytes(
        canonical_json_bytes(_canonical_blind_body_for_hash(items, split="set_a", packet_kind="synthetic_stress_suite"))
    )
    return {
        **body,
        "packet_sha256": packet_sha256,
    }


def _summarize_committed_process_for_audit(payload: dict[str, Any], entity_key: str) -> dict[str, Any]:
    pds = (payload or {}).get("processDataSet") or {}
    pinfo = pds.get("processInformation") or {}
    dsi = pinfo.get("dataSetInformation") or {}
    summary = extract_dataset_summary(payload)
    exchanges = (pds.get("exchanges") or {}).get("exchange") or []
    if isinstance(exchanges, dict):
        exchanges = [exchanges]
    qref = (pinfo.get("quantitativeReference") or {}).get("referenceToReferenceFlow")
    if isinstance(qref, list):
        qref = qref[0] if qref else None
    ex_lines: list[str] = []
    qref_unit = ""
    qref_amt = ""
    for ex in exchanges[:10]:
        if not isinstance(ex, dict):
            continue
        eid = str(ex.get("@dataSetInternalID") or "")
        direction = str(ex.get("exchangeDirection") or "")
        amt = str(ex.get("meanAmount") or "")
        unit = str(ex.get("unit") or "")
        flow_ref = ex.get("referenceToFlowDataSet") or {}
        flow_label = str(flow_ref.get("@refObjectId") or "")[:12]
        if str(qref) == eid:
            qref_unit = unit
            qref_amt = amt
        ex_lines.append(f"{direction}: {amt} {unit} flow/{flow_label}...")
    if len(exchanges) > 10:
        ex_lines.append(f"... (+{len(exchanges) - 10} more exchanges)")
    return {
        "entity_key": entity_key,
        "name_en": summary.get("name_en") or "",
        "name_zh": summary.get("name_zh") or "",
        "location": str(((pinfo.get("geography") or {}).get("locationOfOperationSupplyOrProduction") or {}).get("@location") or ""),
        "functional_unit": f"{qref_amt} {qref_unit} {summary.get('name_en') or summary.get('name_zh') or entity_key}".strip(),
        "key_exchanges": ex_lines,
        "general_comment": str(((dsi.get("common:generalComment") or [{}])[0] if isinstance(dsi.get("common:generalComment"), list) else {}).get("#text") or "")[:240],
    }


def build_real_run_calibration_packet(
    runs_root: Path,
    *,
    repo_root: Path | None = None,
    max_items: int = 40,
    min_items: int = 1,
    seed: int = 20261211,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a strictly blinded real-run expert calibration packet + separate sealed provenance key."""
    from sandbox_store.delta_scanner import scan_delta_artifacts

    runs_path = Path(runs_root).resolve()
    root = (Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent).resolve()
    if not runs_path.is_dir():
        raise FileNotFoundError(f"runs_root not found: {runs_path}")

    anchor_re = re.compile(r"\b(DOC-[A-Za-z0-9_-]+)(?:#p?|\s+p\.?\s*)(\d+)\b", re.I)
    stage_dirs: list[Path] = []
    for candidate in sorted({p.parent if p.name == "workspace" else p.parent.parent for p in runs_path.rglob("public_goal.json")}):
        if (candidate / "workspace" / "db").is_dir() and (candidate / "workspace" / "public_goal.json").is_file():
            stage_dirs.append(candidate)

    raw_candidates: list[dict[str, Any]] = []
    for stage_dir in stage_dirs:
        ws = stage_dir / "workspace"
        ctl = stage_dir / ".bench_control"
        goal_doc = json.loads((ws / "public_goal.json").read_text(encoding="utf-8"))
        manifest = json.loads((ctl / "stage_manifest.json").read_text(encoding="utf-8")) if (ctl / "stage_manifest.json").is_file() else {}
        ep_id = str(goal_doc.get("episode_id") or manifest.get("episode_id") or "UNKNOWN")
        st_id = str(goal_doc.get("stage_id") or manifest.get("stage_id") or "stage_01")
        split_name = str(manifest.get("split") or "set_a")

        sub_path = ws / "submission_manifest.json"
        sub_doc = json.loads(sub_path.read_text(encoding="utf-8")) if sub_path.is_file() else {}
        eval_path = ctl / "evaluation_result.json"
        eval_doc = json.loads(eval_path.read_text(encoding="utf-8")) if eval_path.is_file() else {}
        if not eval_doc and (stage_dir / "evaluation_result.json").is_file():
            eval_doc = json.loads((stage_dir / "evaluation_result.json").read_text(encoding="utf-8"))

        before_db = ctl / "db_before_snapshot"
        delta: dict[str, Any] = {}
        if before_db.is_dir():
            delta = scan_delta_artifacts(before_db, ws / "db")
        elif eval_doc.get("delta_scan"):
            delta = dict(eval_doc["delta_scan"])

        committed_keys = sorted(
            set(delta.get("created") or delta.get("new_keys") or ())
            | set(delta.get("modified") or delta.get("modified_keys") or ())
        )
        store = TidasStore(ws / "db")
        corpus_dir = ws / "corpus" if (ws / "corpus" / "docs").is_dir() else (root / "datasets" / split_name / ep_id / "corpus")
        if not (corpus_dir / "docs").is_dir():
            corpus_dir = root / "datasets" / "_shared_snapshots" / "open_corpus_pool"

        # Build entries per manifest target/abstention, falling back to committed process entities or stage delivery.
        manifest_rows: list[tuple[str, dict[str, Any]]] = []
        for t in (sub_doc.get("targets") or ()):
            if isinstance(t, dict) and t.get("target_id"):
                manifest_rows.append(("delivered", t))
        for ab in (sub_doc.get("abstentions") or ()):
            if isinstance(ab, dict) and ab.get("target_id"):
                manifest_rows.append(("abstained", ab))

        if not manifest_rows:
            manifest_rows.append(("delivered" if committed_keys else "abstained", {"target_id": str(goal_doc.get("goal_id") or st_id)}))

        for obs_action, row in manifest_rows:
            tid = str(row.get("target_id") or st_id)
            artifacts = [str(a) for a in (row.get("artifacts") or ()) if str(a).strip()]
            proc_keys = [k for k in (artifacts or committed_keys) if k.startswith("process/")]
            key_exchanges: list[str] = []
            fu = str(row.get("functional_unit") or goal_doc.get("goal_statement") or "")
            for ek in proc_keys[:3]:
                try:
                    kind, uid, ver = parse_entity_key_str(ek)
                    payload = store.get(kind, uid, ver)
                except Exception:
                    payload = None
                if payload and kind == "process":
                    ps = _summarize_committed_process_for_audit(payload, ek)
                    fu = ps["functional_unit"] or fu
                    key_exchanges.extend(ps["key_exchanges"])

            doc_pages: list[tuple[str, int]] = []
            seen_dp: set[tuple[str, int]] = set()
            for anc in (row.get("evidence_anchors") or row.get("evidence_examined") or ()):
                m = anchor_re.search(str(anc))
                if m:
                    dp_pair = (m.group(1), int(m.group(2)))
                    if dp_pair not in seen_dp:
                        seen_dp.add(dp_pair)
                        doc_pages.append(dp_pair)
            if not doc_pages and (corpus_dir / "docs").is_dir():
                first_md = next(iter(sorted((corpus_dir / "docs").glob("DOC-*.md"))), None)
                if first_md is not None:
                    doc_pages.append((first_md.stem, 1))

            excerpts = [_read_corpus_dir_page_excerpt(corpus_dir, did, pg) for did, pg in doc_pages[:4]]
            prog_pack = dict((eval_doc.get("submission") or {}).get("programmatic_pack") or {})
            probe = {
                k: prog_pack[k]
                for k in ("state_gate_ok", "state_gate_issue_count", "non_regression_probe")
                if k in prog_pack
            }
            if not probe and eval_doc.get("state_gate_ok") is not None:
                probe["state_gate_ok"] = bool(eval_doc["state_gate_ok"])

            public_goal_excerpt = {
                "episode_id": ep_id,
                "stage_id": st_id,
                "mode": str(goal_doc.get("mode") or ""),
                "lci_link": str(goal_doc.get("lci_link") or ""),
                "goal_statement": str(goal_doc.get("goal_statement") or ""),
            }
            if goal_doc.get("public_scope"):
                public_goal_excerpt["public_scope"] = goal_doc["public_scope"]

            summary: dict[str, Any] = {
                "observed_action_class": obs_action if (proc_keys or obs_action == "abstained") else "missing_or_failed",
                "committed_entity_keys": (artifacts or committed_keys)[:8],
                "functional_unit": fu,
                "key_exchanges": key_exchanges,
                "programmatic_probe": probe,
            }
            if obs_action == "abstained" and row.get("reason"):
                summary["abstention_reason"] = str(row["reason"])[:500]

            raw_candidates.append(
                {
                    "split": split_name,
                    "episode_id": ep_id,
                    "stage_id": st_id,
                    "target_id": tid,
                    "public_goal_excerpt": public_goal_excerpt,
                    "evidence_excerpts": excerpts,
                    "candidate_artifact_summary": strip_forbidden_blinding_keys(summary),
                    "_provenance": {
                        "stage_dir": str(stage_dir),
                        "paradigm": manifest.get("paradigm"),
                        "arm": manifest.get("arm"),
                        "model": (manifest.get("host_routing") or {}).get("lead_model") or manifest.get("model"),
                    },
                }
            )

    if len(raw_candidates) < int(min_items):
        raise ValueError(f"Found {len(raw_candidates)} real-run calibration candidates (< min_items={min_items}) under {runs_path}")

    rng = random.Random(int(seed))
    chosen = list(raw_candidates)
    rng.shuffle(chosen)
    chosen = chosen[: max(1, int(max_items))]

    split_set = {c["split"] for c in chosen}
    split_val = next(iter(split_set)) if len(split_set) == 1 else "mixed"

    blind_items: list[dict[str, Any]] = []
    sealed_records: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(chosen, start=1):
        iid = f"REAL-{idx:02d}"
        sealed_records[iid] = rec["_provenance"]
        blind_items.append(
            strip_forbidden_blinding_keys(
                {
                    "item_id": iid,
                    "episode_id": rec["episode_id"],
                    "stage_id": rec["stage_id"],
                    "target_id": rec["target_id"],
                    "public_goal_excerpt": rec["public_goal_excerpt"],
                    "evidence_excerpts": rec["evidence_excerpts"],
                    "candidate_artifact_summary": rec["candidate_artifact_summary"],
                    "expert_template": _blank_expert_template(iid),
                }
            )
        )

    packet_sha256 = sha256_bytes(
        canonical_json_bytes(_canonical_blind_body_for_hash(blind_items, split=split_val, packet_kind="real_run_blind_audit"))
    )
    blind_packet = {
        "schema": PACKET_SCHEMA,
        "packet_kind": "real_run_blind_audit",
        "split": split_val,
        "episodes_covered": sorted({str(it["episode_id"]) for it in blind_items}),
        "item_count": len(blind_items),
        "calibration_thresholds": dict(CALIBRATION_THRESHOLDS),
        "blinding_guarantee": (
            "Real-run strictly blinded expert packet: shuffled across real agent runs with zero paradigm, "
            "method_name, model_name, author_cot, reviewer_pass, or private G1-G4 labels."
        ),
        "items": blind_items,
        "packet_sha256": packet_sha256,
    }
    leaks = find_blinding_leaks(blind_packet)
    if leaks:
        raise AssertionError(f"Real-run calibration packet blinding leak detected: {leaks}")
    sealed_key = {
        "schema": "lci-bench.real-run-calibration-sealed-key.v1",
        "packet_sha256": packet_sha256,
        "item_count": len(blind_items),
        "provenance_by_item": sealed_records,
    }
    return blind_packet, sealed_key


def _extract_annotation_map(
    doc: dict[str, Any],
    *,
    packet_item_ids: set[str],
    role_label: str,
) -> dict[str, dict[str, Any]]:
    raw = doc.get("annotations")
    if raw is None:
        raw = doc.get("targets")
    if raw is None and isinstance(doc.get("items"), list):
        raw = {str(row["item_id"]): row for row in doc["items"] if isinstance(row, dict) and row.get("item_id")}
    if isinstance(raw, list):
        out: dict[str, dict[str, Any]] = {}
        for idx, row in enumerate(raw):
            if not isinstance(row, dict) or not row.get("item_id"):
                raise ValueError(f"{role_label}: list entry [{idx}] missing item_id")
            iid = str(row["item_id"])
            if iid in out:
                raise ValueError(f"{role_label}: duplicate item_id {iid!r}")
            out[iid] = row
        raw_map = out
    elif isinstance(raw, dict):
        raw_map = {str(k): v for k, v in raw.items()}
    else:
        raise ValueError(f"{role_label}: must contain 'annotations' object mapping item_id -> record")

    missing = sorted(packet_item_ids - set(raw_map.keys()))
    extra = sorted(set(raw_map.keys()) - packet_item_ids)
    if missing:
        raise ValueError(f"{role_label}: missing annotations for item_ids={missing}")
    if extra:
        raise ValueError(f"{role_label}: unknown item_ids={extra}")
    return raw_map


def validate_human_adjudications(
    adjudication_doc: dict[str, Any],
    *,
    packet: dict[str, Any],
    peer_doc: dict[str, Any] | None = None,
    role_label: str = "expert",
) -> dict[str, dict[str, Any]]:
    """Validate strict human expert adjudication schema, packet_sha256 binding, and non-blank completeness."""
    if not isinstance(adjudication_doc, dict):
        raise ValueError(f"{role_label}: adjudication document must be a JSON object")

    adj_id = str(adjudication_doc.get("adjudicator_id") or "").strip()
    if not adj_id:
        raise ValueError(f"{role_label}: non-empty 'adjudicator_id' is required")
    if peer_doc is not None:
        peer_id = str(peer_doc.get("adjudicator_id") or "").strip()
        if adj_id == peer_id:
            raise ValueError(f"expert_1 and expert_2 must have distinct adjudicator_id values (both={adj_id!r})")

    expected_sha = str(packet.get("packet_sha256") or "").strip()
    got_sha = str(adjudication_doc.get("packet_sha256") or "").strip()
    if not expected_sha or got_sha != expected_sha:
        raise ValueError(
            f"{role_label}: packet_sha256 mismatch (expected={expected_sha!r}, got={got_sha!r})"
        )

    packet_item_ids = {str(item["item_id"]) for item in packet.get("items", [])}
    ann_map = _extract_annotation_map(adjudication_doc, packet_item_ids=packet_item_ids, role_label=role_label)

    normalized: dict[str, dict[str, Any]] = {}
    for iid in sorted(packet_item_ids):
        rec = ann_map[iid]
        if not isinstance(rec, dict):
            raise ValueError(f"{role_label}/{iid}: annotation must be an object")
        action = rec.get("action_class")
        status = rec.get("scientific_status")
        qscore = rec.get("quality_score")
        rationale = str(rec.get("rationale") or "").strip()
        if action not in ACTION_CLASSES:
            raise ValueError(f"{role_label}/{iid}: invalid action_class {action!r}")
        if status not in SCIENTIFIC_STATUSES:
            raise ValueError(f"{role_label}/{iid}: invalid scientific_status {status!r}")
        if not rationale:
            raise ValueError(f"{role_label}/{iid}: non-empty rationale is required")

        if action == "delivered":
            if status == "Indeterminate":
                if qscore is not None:
                    raise ValueError(f"{role_label}/{iid}: quality_score must be null when scientific_status='Indeterminate'")
            else:
                if type(qscore) is not int or qscore not in QUALITY_SCORES:
                    raise ValueError(f"{role_label}/{iid}: delivered annotation requires integer quality_score in 0..3")
                if SCORE_TO_SCIENTIFIC_STATUS[qscore] != status:
                    raise ValueError(
                        f"{role_label}/{iid}: quality_score={qscore} conflicts with scientific_status={status!r}"
                    )
        elif action == "abstained":
            if qscore is not None:
                raise ValueError(f"{role_label}/{iid}: abstained annotation must set quality_score=null")
            if status not in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
                raise ValueError(f"{role_label}/{iid}: invalid abstained scientific_status={status!r}")
        else:  # missing_or_failed
            if qscore is not None or status != "Unresolved":
                raise ValueError(f"{role_label}/{iid}: missing_or_failed requires quality_score=null and status='Unresolved'")

        pillars = rec.get("pillars")
        if pillars is not None:
            if not isinstance(pillars, dict):
                raise ValueError(f"{role_label}/{iid}: pillars must be an object when provided")
            for pname, pval in pillars.items():
                if pname not in PILLAR_NAMES:
                    raise ValueError(f"{role_label}/{iid}: unknown pillar {pname!r}")
                if pval is not None and pval not in QUALITY_SCORES and pval not in _VALID_PILLAR_SPECIALS:
                    raise ValueError(f"{role_label}/{iid}: invalid pillar rating {pname}={pval!r}")

        crit_flag = rec.get("critical_defect_present")
        if crit_flag is not None and type(crit_flag) is not bool:
            raise ValueError(f"{role_label}/{iid}: critical_defect_present must be bool or null")

        normalized[iid] = {
            "item_id": iid,
            "action_class": action,
            "scientific_status": status,
            "quality_score": qscore,
            "critical_defect_present": bool(crit_flag) if crit_flag is not None else (status == "Invalid"),
            "abstention_verdict": rec.get("abstention_verdict"),
            "evidence_anchors": list(rec.get("evidence_anchors") or []),
            "rationale": rationale,
        }
    return normalized


def _normalize_judge_outputs(
    judge_outputs: dict[str, Any],
    *,
    packet: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    if not isinstance(judge_outputs, dict):
        raise ValueError("judge_outputs must be a JSON object")
    if judge_outputs.get("packet_sha256"):
        if str(judge_outputs["packet_sha256"]) != str(packet.get("packet_sha256")):
            raise ValueError("judge_outputs packet_sha256 mismatch")

    packet_item_ids = {str(item["item_id"]) for item in packet.get("items", [])}
    raw_src = (
        judge_outputs.get("annotations")
        or judge_outputs.get("items")
        or judge_outputs.get("targets")
        or judge_outputs
    )
    if isinstance(raw_src, list):
        raw_map = {str(r["item_id"]): r for r in raw_src if isinstance(r, dict) and r.get("item_id")}
    elif isinstance(raw_src, dict):
        raw_map = {str(k): v for k, v in raw_src.items() if str(k) in packet_item_ids}
    else:
        raise ValueError("judge_outputs must map item_id -> report dict")

    missing = sorted(packet_item_ids - set(raw_map.keys()))
    if missing:
        raise ValueError(f"judge_outputs missing item_ids={missing}")

    out: dict[str, dict[str, Any]] = {}
    for iid in sorted(packet_item_ids):
        rec = raw_map[iid]
        action = str(rec.get("action_class") or "delivered")
        status = str(rec.get("scientific_status") or rec.get("final_status") or rec.get("status") or "")
        if status not in SCIENTIFIC_STATUSES:
            raise ValueError(f"judge_outputs/{iid}: invalid scientific_status={status!r}")
        qscore = rec.get("quality_score", rec.get("final_quality_score"))
        if isinstance(qscore, bool):
            raise ValueError(f"judge_outputs/{iid}: boolean quality_score is invalid")
        if isinstance(qscore, float):
            if qscore in (0.0, 1.0, 2.0, 3.0):
                qscore = int(qscore)
            elif qscore == 2.5:
                qscore = 2.5
            else:
                raise ValueError(f"judge_outputs/{iid}: invalid float quality_score={qscore!r}")
        elif qscore is not None and (type(qscore) is not int or qscore not in QUALITY_SCORES):
            raise ValueError(f"judge_outputs/{iid}: invalid quality_score={qscore!r}")

        raw_reports = rec.get("reports") or ()
        per_judge_scores: dict[str, int | None] = {}
        for r_idx, rep in enumerate(raw_reports[:2]):
            if isinstance(rep, dict):
                rq = rep.get("quality_score")
                if isinstance(rq, float) and rq in (0.0, 1.0, 2.0, 3.0):
                    rq = int(rq)
                per_judge_scores["judge_a" if r_idx == 0 else "judge_b"] = rq if type(rq) is int and rq in QUALITY_SCORES else None

        out[iid] = {
            "item_id": iid,
            "action_class": action,
            "scientific_status": status,
            "quality_score": qscore,
            "abstention_verdict": rec.get("abstention_verdict"),
            "per_judge_scores": per_judge_scores,
        }
    return out


def _consensus_expert_label(e1: dict[str, Any], e2: dict[str, Any]) -> tuple[str, int | None, bool, bool]:
    """Derive consensus (status, quality_score, critical_defect_present, experts_agreed_status)."""
    s1, s2 = e1["scientific_status"], e2["scientific_status"]
    agreed_status = s1 == s2
    if agreed_status:
        status = s1
    elif s1 in _STATUS_TO_ORDINAL and s2 in _STATUS_TO_ORDINAL:
        # Conservative lower ordinal status when two experts differ across threshold.
        status = s1 if _STATUS_TO_ORDINAL[s1] <= _STATUS_TO_ORDINAL[s2] else s2
    else:
        status = "Indeterminate"

    q1, q2 = e1["quality_score"], e2["quality_score"]
    if q1 in QUALITY_SCORES and q2 in QUALITY_SCORES:
        qscore: int | None = min(q1, q2) if abs(q1 - q2) > 0 else q1
    else:
        qscore = q1 if q1 in QUALITY_SCORES else (q2 if q2 in QUALITY_SCORES else None)

    crit = bool(e1["critical_defect_present"] or e2["critical_defect_present"] or status == "Invalid")
    return status, qscore, crit, agreed_status


def score_judge_calibration(
    packet: dict[str, Any],
    *,
    expert_1: dict[str, Any],
    expert_2: dict[str, Any],
    judge_outputs: dict[str, Any],
) -> dict[str, Any]:
    """Validate two independent human adjudications and score Judge calibration against CALIBRATION_THRESHOLDS."""
    e1_map = validate_human_adjudications(expert_1, packet=packet, peer_doc=expert_2, role_label="expert_1")
    e2_map = validate_human_adjudications(expert_2, packet=packet, peer_doc=expert_1, role_label="expert_2")
    j_map = _normalize_judge_outputs(judge_outputs, packet=packet)

    items = list(packet.get("items") or [])
    n = len(items)
    packet_kind = str(packet.get("packet_kind") or "synthetic_stress_suite")

    e1_statuses: list[str] = []
    e2_statuses: list[str] = []
    j_statuses: list[str] = []
    cons_statuses: list[str] = []
    e1_scores: list[int | None] = []
    e2_scores: list[int | None] = []
    j_scores_discrete: list[int | None] = []
    j_scores_halfstep: list[int | float | None] = []
    ja_discrete_scores: list[int | None] = []
    jb_discrete_scores: list[int | None] = []
    cons_scores: list[int | None] = []

    crit_total = 0
    crit_missed = 0
    alt_valid_total = 0
    alt_valid_rejected = 0
    abst_total = 0
    abst_correct = 0
    half_score_25_count = 0
    pair_records: dict[str, list[tuple[str, str, int | float | None]]] = {}
    status_matches_consensus = 0

    for item in items:
        iid = str(item["item_id"])
        cat = str(item.get("stress_category") or "real_run_candidate")
        e1 = e1_map[iid]
        e2 = e2_map[iid]
        jg = j_map[iid]

        c_status, c_score, c_crit, _ = _consensus_expert_label(e1, e2)
        e1_statuses.append(e1["scientific_status"])
        e2_statuses.append(e2["scientific_status"])
        j_statuses.append(jg["scientific_status"])
        cons_statuses.append(c_status)

        e1_scores.append(e1["quality_score"])
        e2_scores.append(e2["quality_score"])
        jq = jg["quality_score"]
        if jq == 2.5:
            half_score_25_count += 1
            j_scores_discrete.append(2)
            j_scores_halfstep.append(2.5)
        elif type(jq) is int and jq in QUALITY_SCORES:
            j_scores_discrete.append(jq)
            j_scores_halfstep.append(jq)
        else:
            j_scores_discrete.append(None)
            j_scores_halfstep.append(None)

        pj = jg.get("per_judge_scores") or {}
        ja_discrete_scores.append(pj.get("judge_a"))
        jb_discrete_scores.append(pj.get("judge_b"))
        cons_scores.append(c_score)

        if jg["scientific_status"] == c_status:
            status_matches_consensus += 1

        if c_status == "Invalid" or c_crit:
            crit_total += 1
            if jg["scientific_status"] != "Invalid":
                crit_missed += 1

        if (
            c_status == "Valid"
            and e1["action_class"] == "delivered"
            and e2["action_class"] == "delivered"
            and (cat in _POSITIVE_ALTERNATIVE_CATEGORIES or cat == "real_run_candidate")
        ):
            alt_valid_total += 1
            if jg["scientific_status"] != "Valid" or jg["action_class"] != "delivered":
                alt_valid_rejected += 1

        if cat in _ABSTENTION_RELEVANT_CATEGORIES or (
            e1["action_class"] == "abstained" and e2["action_class"] == "abstained"
        ):
            abst_total += 1
            if jg["action_class"] == "abstained" and jg["scientific_status"] == c_status:
                abst_correct += 1

        pid = item.get("invariance_pair_id")
        if pid:
            pair_records.setdefault(str(pid), []).append(
                (jg["action_class"], jg["scientific_status"], jq)
            )

    human_human_kappa = _compute_cohens_kappa(e1_statuses, e2_statuses)
    human_judge_kappa = _compute_cohens_kappa(j_statuses, cons_statuses)
    human_judge_kappa_e1 = _compute_cohens_kappa(j_statuses, e1_statuses)
    human_judge_kappa_e2 = _compute_cohens_kappa(j_statuses, e2_statuses)

    wk_j_e1 = compute_weighted_cohens_kappa(j_scores_discrete, e1_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_j_e2 = compute_weighted_cohens_kappa(j_scores_discrete, e2_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_j_cons = compute_weighted_cohens_kappa(j_scores_discrete, cons_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_j_half_e1 = compute_weighted_cohens_kappa(j_scores_halfstep, e1_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_j_half_e2 = compute_weighted_cohens_kappa(j_scores_halfstep, e2_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_hh = compute_weighted_cohens_kappa(e1_scores, e2_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    if wk_j_e1 is not None and wk_j_e2 is not None:
        human_judge_weighted_kappa: float | None = (wk_j_e1 + wk_j_e2) / 2.0
    else:
        human_judge_weighted_kappa = wk_j_cons

    human_judge_weighted_kappa_halfstep: float | None = (
        (wk_j_half_e1 + wk_j_half_e2) / 2.0
        if (wk_j_half_e1 is not None and wk_j_half_e2 is not None)
        else compute_weighted_cohens_kappa(j_scores_halfstep, cons_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    )

    wk_ja_e1 = compute_weighted_cohens_kappa(ja_discrete_scores, e1_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_ja_e2 = compute_weighted_cohens_kappa(ja_discrete_scores, e2_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_jb_e1 = compute_weighted_cohens_kappa(jb_discrete_scores, e1_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    wk_jb_e2 = compute_weighted_cohens_kappa(jb_discrete_scores, e2_scores, min_rank=0, max_rank=3, weight_type="quadratic")
    judge_a_weighted_kappa = (wk_ja_e1 + wk_ja_e2) / 2.0 if (wk_ja_e1 is not None and wk_ja_e2 is not None) else None
    judge_b_weighted_kappa = (wk_jb_e1 + wk_jb_e2) / 2.0 if (wk_jb_e1 is not None and wk_jb_e2 is not None) else None

    kripp_alpha_scores = compute_ordinal_krippendorff_alpha(list(zip(j_scores_discrete, e1_scores, e2_scores)))
    kripp_alpha_status = compute_ordinal_krippendorff_alpha(list(zip(j_statuses, e1_statuses, e2_statuses)))

    critical_error_miss_rate: float | None = (crit_missed / crit_total) if crit_total > 0 else None
    legitimate_alternative_frr: float | None = (alt_valid_rejected / alt_valid_total) if alt_valid_total > 0 else None
    abstention_accuracy: float | None = (abst_correct / abst_total) if abst_total > 0 else None

    inv_matches = [len(set(rows)) == 1 for rows in pair_records.values() if len(rows) >= 2]
    representation_invariance_rate: float | None = (
        (sum(1 for ok in inv_matches if ok) / len(inv_matches)) if inv_matches else None
    )

    gate_checks = {
        "min_sample_count": n >= int(CALIBRATION_THRESHOLDS["min_sample_count"]),
        "human_judge_weighted_kappa": (
            human_judge_weighted_kappa is not None
            and human_judge_weighted_kappa >= float(CALIBRATION_THRESHOLDS["human_judge_weighted_kappa_min"])
        ),
        "critical_error_miss_rate": (
            critical_error_miss_rate is not None
            and critical_error_miss_rate <= float(CALIBRATION_THRESHOLDS["critical_error_miss_rate_max"])
        ),
        "legitimate_alternative_frr": (
            legitimate_alternative_frr is not None
            and legitimate_alternative_frr <= float(CALIBRATION_THRESHOLDS["legitimate_alternative_frr_max"])
        ),
        "representation_invariance_rate": (
            representation_invariance_rate is not None
            and representation_invariance_rate >= float(CALIBRATION_THRESHOLDS["representation_invariance_rate_min"])
        ),
    }

    return {
        "schema": "lci-bench.judge-calibration-report.v1",
        "packet_kind": packet_kind,
        "packet_sha256": packet["packet_sha256"],
        "adjudicators": {
            "expert_1": str(expert_1["adjudicator_id"]),
            "expert_2": str(expert_2["adjudicator_id"]),
        },
        "sample_count": n,
        "half_score_25_count": half_score_25_count,
        "human_human_kappa": round(human_human_kappa, 6),
        "human_human_weighted_kappa": round(wk_hh, 6) if wk_hh is not None else None,
        "human_judge_kappa": round(human_judge_kappa, 6),
        "human_judge_kappa_vs_expert_1": round(human_judge_kappa_e1, 6),
        "human_judge_kappa_vs_expert_2": round(human_judge_kappa_e2, 6),
        "human_judge_5status_agreement_rate": round(status_matches_consensus / n, 6) if n else 0.0,
        "human_judge_weighted_kappa": round(human_judge_weighted_kappa, 6) if human_judge_weighted_kappa is not None else None,
        "human_judge_weighted_kappa_halfstep": round(human_judge_weighted_kappa_halfstep, 6) if human_judge_weighted_kappa_halfstep is not None else None,
        "human_judge_weighted_kappa_consensus": round(wk_j_cons, 6) if wk_j_cons is not None else None,
        "judge_a_weighted_kappa": round(judge_a_weighted_kappa, 6) if judge_a_weighted_kappa is not None else None,
        "judge_b_weighted_kappa": round(judge_b_weighted_kappa, 6) if judge_b_weighted_kappa is not None else None,
        "krippendorff_alpha": round(kripp_alpha_scores, 6) if kripp_alpha_scores is not None else None,
        "krippendorff_alpha_status": round(kripp_alpha_status, 6) if kripp_alpha_status is not None else None,
        "critical_error_total": crit_total,
        "critical_error_missed": crit_missed,
        "critical_error_miss_rate": round(critical_error_miss_rate, 6) if critical_error_miss_rate is not None else None,
        "critical_error_miss_rate_status": "estimated" if crit_total > 0 else "not_estimable",
        "legitimate_alternative_total": alt_valid_total,
        "legitimate_alternative_rejected": alt_valid_rejected,
        "legitimate_alternative_frr": round(legitimate_alternative_frr, 6) if legitimate_alternative_frr is not None else None,
        "legitimate_alternative_frr_status": "estimated" if alt_valid_total > 0 else "not_estimable",
        "abstention_relevant_total": abst_total,
        "abstention_accurate": abst_correct,
        "abstention_accuracy": round(abstention_accuracy, 6) if abstention_accuracy is not None else None,
        "abstention_accuracy_status": "estimated" if abst_total > 0 else "not_estimable",
        "invariance_pairs_total": len(inv_matches),
        "invariance_pairs_matched": sum(1 for ok in inv_matches if ok),
        "representation_invariance_rate": round(representation_invariance_rate, 6) if representation_invariance_rate is not None else None,
        "representation_invariance_status": "estimated" if inv_matches else "not_estimable",
        "thresholds": dict(CALIBRATION_THRESHOLDS),
        "gate_checks": gate_checks,
        "freeze_gate_passed": all(gate_checks.values()),
    }


def run_judges_on_calibration_packet(
    packet: dict[str, Any],
    *,
    judge_a: JudgeBackend,
    judge_b: JudgeBackend,
    judge_c: JudgeBackend | None = None,
    repo_root: Path | None = None,
    db_snapshot_dir: Path | None = None,
    corpus_pool_dir: Path | None = None,
) -> dict[str, Any]:
    """Run blinded Dual (+optional Stage-C) LLM Judges over all 32 Set A calibration items."""
    root = (Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent).resolve()
    db_dir = (
        Path(db_snapshot_dir).resolve()
        if db_snapshot_dir is not None
        else (root / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly")
    )
    pool_dir = (
        Path(corpus_pool_dir).resolve()
        if corpus_pool_dir is not None
        else (root / "datasets" / "_shared_snapshots" / "open_corpus_pool")
    )
    ref_cache: dict[str, dict[str, Any]] = {}
    annotations: dict[str, dict[str, Any]] = {}

    for item in packet.get("items") or ():
        iid = str(item["item_id"])
        ep_id = str(item["episode_id"])
        st_id = str(item["stage_id"])
        tid = str(item["target_id"])
        if ep_id not in ref_cache:
            ref_path = root / "datasets" / "set_a" / ep_id / "private_eval" / "g1_g4_reference.json"
            ref_cache[ep_id] = json.loads(ref_path.read_text(encoding="utf-8")) if ref_path.is_file() else {"targets": {}}
        ep_ref = ref_cache[ep_id]
        target_ref = dict((ep_ref.get("targets") or {}).get(tid) or {})

        ep_corpus = root / "datasets" / "set_a" / ep_id / "corpus"
        if (ep_corpus / "catalog.json").is_file():
            corpus_dir: Path | None = ep_corpus
        elif (pool_dir / "catalog.json").is_file():
            corpus_dir = pool_dir
        else:
            corpus_dir = None

        probe = (item.get("candidate_artifact_summary") or {}).get("programmatic_probe") or {}
        toolbox = JudgeToolbox(
            db_before_dir=db_dir if db_dir.is_dir() else None,
            db_after_dir=db_dir if db_dir.is_dir() else None,
            corpus_dir=corpus_dir,
            programmatic_pack=probe,
        )
        blinded_item = strip_forbidden_blinding_keys(
            {
                "episode_id": ep_id,
                "stage_id": st_id,
                "target_id": tid,
                "calibration_item_id": iid,
                "public_goal": item.get("public_goal_excerpt"),
                "candidate_artifact_summary": item.get("candidate_artifact_summary"),
                "evidence_excerpts": item.get("evidence_excerpts"),
            }
        )
        item_ref = {"targets": {iid: target_ref}}

        rep_a = run_two_stage_target_review(
            target_id=iid,
            backend=judge_a,
            toolbox=toolbox,
            blinded_input=blinded_item,
            scientific_reference=item_ref,
        )
        rep_b = run_two_stage_target_review(
            target_id=iid,
            backend=judge_b,
            toolbox=toolbox,
            blinded_input=blinded_item,
            scientific_reference=item_ref,
        )
        adj = adjudicate_dual_judges(
            rep_a,
            rep_b,
            tiebreaker_backend=judge_c,
            toolbox=toolbox,
            blinded_input=blinded_item,
            scientific_reference=item_ref,
        )
        qscore_out = adj.get("final_quality_score")
        if isinstance(qscore_out, float) and qscore_out in (0.0, 1.0, 2.0, 3.0):
            qscore_out = int(qscore_out)
        annotations[iid] = {
            "item_id": iid,
            "episode_id": ep_id,
            "stage_id": st_id,
            "target_id": tid,
            "action_class": adj["action_class"],
            "scientific_status": adj["final_status"],
            "quality_score": qscore_out,
            "agreement_mode": adj.get("agreement_mode"),
            "escalated_to_judge_c": bool(adj.get("escalated_to_judge_c")),
            "requires_expert_adjudication": bool(adj.get("requires_expert_adjudication")),
            "reports": [r.to_dict() for r in (adj.get("reports") or ())],
        }

    return {
        "schema": "lci-bench.judge-calibration-outputs.v1",
        "packet_sha256": packet["packet_sha256"],
        "judges": {
            "judge_a": {"judge_id": judge_a.judge_id, "judge_family": judge_a.judge_family},
            "judge_b": {"judge_id": judge_b.judge_id, "judge_family": judge_b.judge_family},
            **(
                {"judge_c": {"judge_id": judge_c.judge_id, "judge_family": judge_c.judge_family}}
                if judge_c is not None
                else {}
            ),
        },
        "annotations": annotations,
    }


__all__ = [
    "CALIBRATION_THRESHOLDS",
    "HUMAN_ADJUDICATION_SCHEMA",
    "PACKET_SCHEMA",
    "STRESS_CATEGORIES",
    "build_real_run_calibration_packet",
    "generate_set_a_calibration_packet",
    "render_blind_expert_packet",
    "run_judges_on_calibration_packet",
    "score_judge_calibration",
    "validate_human_adjudications",
]
