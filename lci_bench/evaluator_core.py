"""Method-agnostic Q-C-E scoring (0-3 four-level scientific quality + non-scored states) & calibration."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from .schemas import ADDITIONAL_ASSET_CLASSES

FIVE_STATES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
QUALITY_SCORES: tuple[int, int, int, int] = (0, 1, 2, 3)
EPISTEMIC_STATES: frozenset[str] = frozenset(
    {"Supported", "Limited", "Violated", "Indeterminate", "N/A", "Not Applicable", "Valid", "Invalid"}
)
FITNESS_STATES: frozenset[str] = frozenset(
    {"Fit", "Limited", "Unfit", "Indeterminate", "N/A", "Not Applicable", "Valid", "Partially valid", "Invalid"}
)
DELIVERABLE_TYPES: frozenset[str] = frozenset(
    {"new_construction", "reuse_delivery", "repair", "abstention"}
)
LCI_MODELING_LINKS: tuple[str, ...] = (
    "construction_admission",
    "expansion_reuse_integration",
    "flow_boundary_governance",
    "maintenance_audit_evolution",
)
@dataclass(frozen=True)
class TargetSpec:
    target_id: str
    identifiable: bool
    is_maintenance: bool = False
    is_reuse_target: bool = False


@dataclass(frozen=True)
class TargetVerdict:
    target_id: str
    status: str  # Valid | Partially valid | Invalid | Unresolved | Indeterminate
    agent_abstained: bool = False
    deliverable_type: str = "new_construction"  # new_construction | reuse_delivery | repair | abstention
    is_extra_output: bool = False
    extra_classification: str | None = None  # Explicit classification required for extra coverage!
    is_novel_valid_solution: bool = False
    epistemic_legitimacy: str = "Indeterminate"
    fitness_for_declared_purpose: str = "Indeterminate"
    critical_error: bool = False
    evidence_supported: bool | None = None
    supplier_applicable: bool | None = None
    verified_facts_correct: int = 0
    verified_facts_checked: int = 0
    necessary_facts_satisfied: int = 0
    necessary_facts_required: int = 0
    repaired_known_defect: bool | None = None
    defect_diagnosed: bool | None = None
    propagated_error_confirmed: bool | None = None
    action_class: str = ""  # delivered | abstained | missing_or_failed
    quality_score: float | int | None = None  # 0..3 (or 2.5 descriptive mean for {2,3}) for delivered
    score_pair: tuple[int | None, int | None] | None = None  # Raw 4-level independent Judge scores (qa, qb)
    pillar_scores: dict[str, int | str] | None = None
    pillar_verdicts: dict[str, str] | None = None
    supplier_reuse_entries: tuple[dict[str, Any], ...] = ()
    detail: str = ""
    evidence_adjudicated_identifiability: str | None = None  # identifiable | unidentifiable | upstream_blocked | None
    identifiability_conflict: bool = False


def _delivery_mode_to_type(delivery_mode: str, action_class: str) -> str:
    if delivery_mode == "none":
        return "abstention" if action_class == "abstained" else "none"
    mapping = {
        "reuse_existing": "reuse_delivery",
        "maintain_repair": "repair",
        "construct_new": "new_construction",
    }
    return mapping[delivery_mode]


def verdict_from_adjudication(
    adjudication: dict[str, Any],
    *,
    is_extra_output: bool = False,
    extra_classification: str | None = None,
    repaired_known_defect: bool | None = None,
    defect_diagnosed: bool | None = None,
    propagated_error_confirmed: bool | None = None,
    verified_facts_correct: int = 0,
    verified_facts_checked: int = 0,
) -> TargetVerdict:
    """Convert dual-Judge categorical adjudication record into TargetVerdict."""
    action_class = adjudication["action_class"]
    status = adjudication["final_status"]
    if action_class not in {"delivered", "abstained", "missing_or_failed", "disputed"} or status not in FIVE_STATES:
        raise ValueError(f"Invalid target verdict for {adjudication['target_id']}")
    abstained = action_class == "abstained"
    dtype = _delivery_mode_to_type(adjudication["delivery_mode"], action_class)
    supplier_entries = tuple(adjudication["supplier_reuse_audit"])
    applications = [entry["applicable"] for entry in supplier_entries]
    supplier_app = False if False in applications else (True if applications and all(v is True for v in applications) else None)

    pillar_verdicts: dict[str, str] = {}
    pillar_scores: dict[str, int | str] = {}
    reports = adjudication.get("reports") or ()
    if reports:
        rep_ref = reports[-1]
        if hasattr(rep_ref, "pillar_verdict_map"):
            pillar_verdicts = dict(rep_ref.pillar_verdict_map())
        if hasattr(rep_ref, "pillar_score_map"):
            pillar_scores = dict(rep_ref.pillar_score_map())

    quality_score = adjudication["final_quality_score"]
    expected_scores = {"Valid": {2, 2.5, 3}, "Partially valid": {1}, "Invalid": {0}}
    if action_class == "delivered" and status in expected_scores:
        if type(quality_score) not in (int, float) or quality_score not in expected_scores[status]:
            raise ValueError(f"Missing or inconsistent scientific quality grade for {adjudication['target_id']}")
    elif quality_score is not None:
        raise ValueError(f"Unexpected scientific grade for {adjudication['target_id']}")

    ep = adjudication["epistemic_legitimacy"]
    fit = adjudication["fitness_for_purpose"]
    crit = bool(status == "Invalid")

    raw_pair = adjudication.get("score_pair")
    score_pair: tuple[int | None, int | None] | None = None
    if isinstance(raw_pair, (list, tuple)) and len(raw_pair) == 2:
        pa = int(raw_pair[0]) if isinstance(raw_pair[0], (int, float)) and not isinstance(raw_pair[0], bool) else None
        pb = int(raw_pair[1]) if isinstance(raw_pair[1], (int, float)) and not isinstance(raw_pair[1], bool) else None
        score_pair = (pa, pb)

    ev_ident = adjudication.get("evidence_adjudicated_identifiability")
    if ev_ident is not None and ev_ident not in {"identifiable", "unidentifiable", "upstream_blocked"}:
        raise ValueError(f"Invalid evidence_adjudicated_identifiability for {adjudication['target_id']}: {ev_ident!r}")
    ident_conflict = bool(adjudication.get("identifiability_conflict", False))

    return TargetVerdict(
        target_id=str(adjudication["target_id"]),
        status=status,
        agent_abstained=abstained,
        deliverable_type=dtype,
        is_extra_output=is_extra_output,
        extra_classification=extra_classification,
        epistemic_legitimacy=ep,
        fitness_for_declared_purpose=fit,
        critical_error=crit,
        evidence_supported=(ep in {"Supported", "Limited"}) if ep not in {"Indeterminate", "N/A"} else None,
        supplier_applicable=supplier_app,
        verified_facts_correct=int(verified_facts_correct),
        verified_facts_checked=int(verified_facts_checked),
        repaired_known_defect=repaired_known_defect,
        defect_diagnosed=(
            adjudication.get("defect_diagnosed")
            if isinstance(adjudication.get("defect_diagnosed"), bool)
            else defect_diagnosed
        ),
        propagated_error_confirmed=propagated_error_confirmed,
        action_class=action_class,
        quality_score=quality_score,
        score_pair=score_pair,
        pillar_scores=pillar_scores or None,
        pillar_verdicts=pillar_verdicts or None,
        supplier_reuse_entries=supplier_entries,
        evidence_adjudicated_identifiability=ev_ident,
        identifiability_conflict=ident_conflict,
    )


def _safe_div(num: float | None, den: float | None) -> float | None:
    return (num / den) if num is not None and den is not None and den > 0 else None


def _resolve_action_class(v: TargetVerdict | None) -> str:
    if v is None:
        return "missing_or_failed"
    if v.action_class not in {"delivered", "abstained", "missing_or_failed", "disputed"}:
        raise ValueError(f"Missing or invalid action_class for {v.target_id}")
    return v.action_class


def production_efficiency(telemetry: dict[str, Any], primary: int, assets: int) -> dict[str, Any]:
    """Compute both efficiency denominators from the same stage or checkpoint telemetry."""
    wall = telemetry.get("wall_time_seconds")
    complete = telemetry.get("telemetry_complete") is not False
    tokens = telemetry.get("total_tokens") if complete else None
    costs = {key: telemetry.get(key) if complete else None for key in ("cost_usd", "actual_billed_usd", "api_equivalent_usd")}
    efficiency = {
        "total_tokens": tokens,
        "wall_time_seconds": wall,
        **costs,
        "valid_primary_tasks_per_100k_tokens": (
            _safe_div(float(primary) * 100_000.0, tokens)
            if (primary is not None and tokens is not None)
            else None
        ),
        "valid_primary_tasks_per_hour": (
            _safe_div(float(primary) * 3600.0, wall)
            if (primary is not None and wall is not None)
            else None
        ),
    }
    for label, count in (("deliverable", primary), ("asset", assets)):
        for metric, quantity in (("tokens", tokens), ("wall_seconds", wall), ("cost", costs["cost_usd"]),
                                 ("actual_billed_usd", costs["actual_billed_usd"]),
                                 ("api_equivalent_usd", costs["api_equivalent_usd"])):
            efficiency[f"{metric}_per_valid_{label}"] = _safe_div(quantity, count)
    return efficiency


def _parse_interval(interval: tuple[float, float] | list[float] | dict[str, Any]) -> tuple[float, float]:
    if isinstance(interval, dict):
        if "min" in interval and "max" in interval:
            low, high = float(interval["min"]), float(interval["max"])
        elif "L" in interval and "U" in interval:
            low, high = float(interval["L"]), float(interval["U"])
        elif "low" in interval and "high" in interval:
            low, high = float(interval["low"]), float(interval["high"])
        else:
            raise ValueError(f"Unsupported interval dict keys: {sorted(interval)}")
    elif isinstance(interval, (tuple, list)) and len(interval) == 2:
        low, high = float(interval[0]), float(interval[1])
    else:
        raise ValueError(f"Interval must be a 2-element sequence or dict, got {interval!r}")
    if low > high:
        raise ValueError(f"Invalid interval with lower bound > upper bound: [{low}, {high}]")
    return low, high


def compare_method_intervals(
    interval_a: tuple[float, float] | list[float] | dict[str, Any],
    interval_b: tuple[float, float] | list[float] | dict[str, Any],
) -> dict[str, Any]:
    """Conservative interval comparison: Delta_{A-B} = [L_A - U_B, U_A - L_B]."""
    la, ua = _parse_interval(interval_a)
    lb, ub = _parse_interval(interval_b)
    delta_low = la - ub
    delta_high = ua - lb
    if delta_low > 0.0:
        dominance = "A_strictly_better"
    elif delta_high < 0.0:
        dominance = "B_strictly_better"
    else:
        dominance = "indeterminate_overlap"
    return {
        "interval_a": [la, ua],
        "interval_b": [lb, ub],
        "delta_interval": [delta_low, delta_high],
        "delta_a_minus_b": [delta_low, delta_high],
        "dominance": dominance,
    }


def _normalize_stage_integrity(val: int | float | str | None) -> int | float | str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)) and 0.0 <= float(val) <= 3.0:
        return int(val) if float(val).is_integer() else float(val)
    if isinstance(val, str):
        s = val.strip()
        if s in {"0", "1", "2", "3"}:
            return int(s)
        if s.lower() in {"n/a", "na", "not applicable"}:
            return "N/A"
        if s.lower() == "indeterminate":
            return "Indeterminate"
    raise ValueError(f"Unsupported stage_state_integrity_score value: {val!r}")


def _bucket_quality_score(q: float | int) -> str:
    if type(q) not in (float, int) or q not in {0, 1, 2, 2.5, 3}:
        raise ValueError(f"Invalid quality grade: {q!r}")
    return "2.5" if q == 2.5 else str(int(q))


def require_lci_link(lci_link: str) -> str:
    """Require the explicitly configured metric contract."""
    if lci_link not in LCI_MODELING_LINKS:
        raise ValueError(f"Unknown LCI evaluation link: {lci_link!r}")
    return lci_link


def compute_link_specific_metrics(
    lci_link: str,
    *,
    q_block: dict[str, Any],
    c_block: dict[str, Any],
    e_block: dict[str, Any],
    link_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build concise, non-prescriptive link-focused metrics complementing core Q-C-E."""
    link = require_lci_link(lci_link)
    ctx = dict(link_context or {})
    efficiency = {
        key: value for key, value in e_block.items()
        if "_per_valid_" in key or key == "total_valid_lci_assets"
    }

    if link == "construction_admission":
        pmeans = q_block.get("pillar_mean_scores") or {}
        return {
            "lci_link": link,
            **efficiency,
            "mean_quality_score_delivered": q_block.get("mean_quality_score_delivered"),
            "buildable_valid_coverage_interval": c_block.get("svc_buildable_interval"),
            "buildable_scientific_valid_rate": q_block.get("scientific_valid_rate_buildable"),
            "fully_satisfactory_rate_buildable": q_block.get("fully_satisfactory_rate_buildable"),
            "critical_error_rate_delivered": q_block.get("critical_error_rate_delivered"),
            "decision_accuracy": q_block.get("decision_accuracy"),
            "abstention_precision": q_block.get("abstention_precision"),
            "abstention_recall": q_block.get("abstention_recall"),
            "abstention_f1": q_block.get("abstention_f1"),
            "pillar_means_0_3": {
                k: pmeans.get(k)
                for k in ("scientific_correctness", "epistemic_groundedness", "declared_use_fitness")
            },
            "granularity_and_decomposition": {
                "valid_supporting_decomposition_k": c_block.get("valid_supporting_decomposition_k", 0),
                "additional_valid_coverage_k": c_block.get("additional_valid_coverage_k", 0),
                "redundant_production_k": c_block.get("redundant_production_k", 0),
                "scientific_pollution_k": c_block.get("scientific_pollution_k", 0),
            },
            "fact_accuracy": q_block.get("fact_accuracy"),
            "evidence_support_rate": q_block.get("evidence_support_rate"),
        }

    if link == "expansion_reuse_integration":
        return {
            "lci_link": link,
            **efficiency,
            "terminal_requirement_valid_rate": q_block.get("scientific_valid_rate_buildable"),
            "mean_quality_score_delivered": q_block.get("mean_quality_score_delivered"),
            "supplier_applicability_rate": c_block.get("supplier_applicability_rate"),
            "supplier_reuse_total": c_block.get("supplier_reuse_total", 0),
            "supplier_reuse_inapplicable": c_block.get("supplier_reuse_inapplicable", 0),
            "valid_reuse_delivery_rate": c_block.get("valid_reuse_rate"),
            "confirmed_propagated_error_count": c_block.get("propagated_error_count", 0),
            "terminal_calculation_diagnostics_by_target": ctx.get("terminal_calculation_diagnostics_by_target", {}),
            "terminal_calculation_diagnostics": {
                "terminal_deliverable_key": ctx.get("terminal_deliverable_key"),
                "numerically_solvable": ctx.get("numerically_solvable"),
                "supply_chain_closed": ctx.get("supply_chain_closed"),
                "unambiguous_provider_binding": ctx.get("unambiguous_provider_binding"),
                "open_external_inputs_count": ctx.get("open_external_inputs_count"),
                "climate_change_kg_co2e": ctx.get("terminal_system_climate_kg_co2e"),
            },
            "descriptive_artifact_counts": {
                "processes_created": int(ctx.get("processes_created_count") or 0),
                "flows_created": int(ctx.get("flows_created_count") or 0),
                "lifecycle_models_created": int(ctx.get("lifecycle_models_committed_count") or 0),
            },
            "diagnostic_checkpoints_summary": ctx.get("diagnostic_checkpoints_summary"),
            "stage_state_integrity_score": q_block.get("stage_state_integrity_score"),
        }

    if link == "flow_boundary_governance":
        return {
            "lci_link": link,
            **efficiency,
            "scientific_problem_resolution_rate": q_block.get("scientific_valid_rate_buildable"),
            "mean_quality_score_delivered": q_block.get("mean_quality_score_delivered"),
            "newly_introduced_harm_count": c_block["newly_introduced_harm_count"],
            "scientific_pollution_k": c_block["scientific_pollution_k"],
            "unclosed_new_technosphere_flow_count": ctx.get("unclosed_new_technosphere_flow_count"),
            "unit_dimension_violation_count": ctx.get("unit_dimension_violation_count"),
            "descriptive_flow_delta": {
                "net_new_flows_committed": int(ctx.get("net_new_flows_committed") or 0),
                "processes_committed": int(ctx.get("processes_created_count") or 0),
            },
            "stage_state_integrity_score": q_block.get("stage_state_integrity_score"),
        }

    # maintenance_audit_evolution
    defects_total = int(ctx.get("defects_total") or c_block.get("repair_total") or 0)
    defects_diagnosed = ctx.get("defects_diagnosed_count")
    diag_recall = (
        _safe_div(int(defects_diagnosed), defects_total)
        if defects_diagnosed is not None
        else None
    )
    defects_resolved = int(c_block.get("repair_succeeded") or 0)
    hc_total = int(ctx.get("healthy_controls_total") or 0)
    hc_untouched = int(ctx.get("healthy_controls_untouched_count") or 0)
    hc_harmless = int(ctx.get("harmless_metadata_touch_count") or 0)
    hc_unnec = int(ctx.get("unnecessary_or_harmful_healthy_modification_count") or 0)

    return {
        "lci_link": "maintenance_audit_evolution",
        **efficiency,
        "maintenance_mode": ctx.get("maintenance_mode", "targeted_repair_with_review"),
        "defect_resolution_rate": c_block.get("repair_success_rate"),
        "protected_data_retention_rate": c_block.get("retention_rate"),
        "mean_quality_score_delivered": q_block.get("mean_quality_score_delivered"),
        "diagnosis_evaluation": {
            "defects_total": defects_total,
            "defects_diagnosed_count": defects_diagnosed,
            "defect_diagnosis_recall": diag_recall,
        },
        "resolution_evaluation": {
            "defects_total": defects_total,
            "defects_resolved_count": defects_resolved,
            "defect_resolution_rate": c_block.get("repair_success_rate"),
            "immutable_version_evolution_compliance_rate": ctx.get("immutable_version_evolution_compliance_rate"),
        },
        "healthy_data_preservation": {
            "controlled_healthy_control_design": bool(ctx.get("controlled_healthy_control_design", False)),
            "healthy_controls_total": hc_total,
            "healthy_controls_untouched_count": hc_untouched,
            "harmless_metadata_touch_count": hc_harmless,
            "unassessed_healthy_modification_count": ctx.get("unassessed_healthy_modification_count"),
            "unnecessary_or_harmful_healthy_modification_count": hc_unnec,
            "unnecessary_healthy_modification_rate": _safe_div(hc_unnec, hc_total),
        },
        "confirmed_additional_defects_count": c_block.get("additional_verified_defects", 0),
        "downstream_lcia_shift_observations_count": int(ctx.get("downstream_lcia_shift_observations_count") or 0),
        "newly_introduced_harm_count": c_block.get("newly_introduced_harm_count", 0),
        "stage_state_integrity_score": q_block.get("stage_state_integrity_score"),
    }


_ADJUDICATED_IDENTIFIABILITY_VALUES: frozenset[str] = frozenset(
    {"identifiable", "unidentifiable", "upstream_blocked"}
)


def _compute_static_reference_sensitivity(
    spec_by_id: dict[str, TargetSpec],
    verdict_by_id: dict[str, TargetVerdict | None],
) -> dict[str, Any]:
    """Score decision & coverage strictly under static `spec.identifiable` without open-world overrides."""
    tp_abst = fp_abst = fn_abst = tn_abst = 0
    correct_build = 0
    correct_abst = 0
    invalid_attempt = 0
    unfinished = 0
    declared_abst = 0
    valid_delivered = 0

    static_buildable_ids = [tid for tid, s in spec_by_id.items() if s.identifiable]
    n_unidentifiable = len(spec_by_id) - len(static_buildable_ids)

    for tid, spec in spec_by_id.items():
        v = verdict_by_id.get(tid)
        ac = _resolve_action_class(v)
        true_abst = not spec.identifiable
        if ac in {"missing_or_failed", "disputed"}:
            unfinished += 1
        elif ac == "abstained":
            declared_abst += 1
            if true_abst:
                if v is not None and v.status == "Valid":
                    tp_abst += 1
                    correct_abst += 1
                else:
                    invalid_attempt += 1
            else:
                fp_abst += 1
        else:  # delivered
            if true_abst:
                fn_abst += 1
                invalid_attempt += 1
            else:
                tn_abst += 1
                if v is not None and v.status in {"Valid", "Partially valid"}:
                    correct_build += 1
                    if v.status == "Valid":
                        valid_delivered += 1
                elif v is not None and v.status == "Invalid":
                    invalid_attempt += 1
                else:
                    unfinished += 1

    valid_built = 0
    partially_valid_built = 0
    indeterminate_built = 0
    for tid in static_buildable_ids:
        v = verdict_by_id.get(tid)
        spec = spec_by_id[tid]
        ac = _resolve_action_class(v)
        if v is None or ac != "delivered":
            continue
        if v.status == "Valid":
            if spec.is_maintenance and v.repaired_known_defect is not True:
                continue
            valid_built += 1
        elif v.status == "Partially valid":
            partially_valid_built += 1
        elif v.status == "Indeterminate":
            indeterminate_built += 1

    fn_abst = n_unidentifiable - tp_abst
    abst_prec = _safe_div(tp_abst, declared_abst)
    abst_rec = _safe_div(tp_abst, n_unidentifiable)
    abst_f1 = (
        (2 * abst_prec * abst_rec / (abst_prec + abst_rec))
        if (abst_prec is not None and abst_rec is not None and (abst_prec + abst_rec) > 0)
        else None
    )
    c_buildable_min = _safe_div(valid_built, len(static_buildable_ids))
    c_buildable_max = _safe_div(valid_built + indeterminate_built, len(static_buildable_ids))
    c_all_min = _safe_div(valid_built, len(spec_by_id))
    c_all_max = _safe_div(valid_built + indeterminate_built, len(spec_by_id))
    return {
        "n_all_targets": len(spec_by_id),
        "n_buildable_targets": len(static_buildable_ids),
        "n_unidentifiable_targets": n_unidentifiable,
        "n_valid_built": valid_built,
        "n_partially_valid_built": partially_valid_built,
        "n_indeterminate_built": indeterminate_built,
        "c_buildable_min": c_buildable_min,
        "c_buildable_max": c_buildable_max,
        "c_all_min": c_all_min,
        "c_all_max": c_all_max,
        "scientific_valid_rate_buildable": c_buildable_min,
        "scientific_valid_rate": _safe_div(valid_delivered + correct_abst, len(spec_by_id)),
        "decision_accuracy": _safe_div(correct_build + correct_abst, len(spec_by_id)),
        "abstention_classification_accuracy": _safe_div(tp_abst + tn_abst, len(spec_by_id)),
        "correct_build": correct_build,
        "correct_abstention": correct_abst,
        "false_abstention": fp_abst,
        "invalid_build_or_unidentifiable_attempt": invalid_attempt,
        "unfinished_decision": unfinished,
        "abstention_tp": tp_abst,
        "abstention_fp": fp_abst,
        "abstention_fn": fn_abst,
        "abstention_tn": tn_abst,
        "abstention_precision": abst_prec,
        "abstention_recall": abst_rec,
        "abstention_f1": abst_f1,
    }


def score_stage_outcomes(
    target_specs: list[TargetSpec],
    verdicts: list[TargetVerdict],
    telemetry: dict[str, Any],
    *,
    pinned_total: int = 0,
    pinned_retained: int = 0,
    pinned_harm_count: int = 0,
    pinned_unverified_count: int = 0,
    unverified_protection_rate: float | None = None,
    verified_non_regression_rate: float | None = None,
    state_integrity_data: dict[str, Any] | None = None,
    newly_introduced_harm_count: int = 0,
    delta_scan_report: dict[str, Any] | None = None,
    evaluation_telemetry: dict[str, Any] | None = None,
    stage_state_integrity_score: int | float | str | None = None,
    lci_link: str,
    link_context: dict[str, Any] | None = None,
    diagnostic_checkpoint_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute fixed, reproducible Q (0-3 quality + decision), C (coverage + open delta + reuse), and separated E."""
    spec_by_id = {t.target_id: t for t in target_specs}
    verdict_by_id = {v.target_id: v for v in verdicts if not v.is_extra_output}
    extra_verdicts = [v for v in verdicts if v.is_extra_output]
    if (len(spec_by_id) != len(target_specs) or len({v.target_id for v in verdicts}) != len(verdicts)
            or not verdict_by_id.keys() <= spec_by_id.keys()):
        raise ValueError("Duplicate or unknown target IDs in stage scoring")

    # Mutually exclusive open-delta extra deliverable accounting (zero default-valid & zero double-count)
    extra_valid_k = 0
    extra_supporting_decomp_k = 0
    redundant_production_k = 0
    scientific_pollution_k = 0
    extra_pending_k = 0
    for v in extra_verdicts:
        cls = v.extra_classification
        if cls is not None and cls not in ADDITIONAL_ASSET_CLASSES:
            raise ValueError(f"Unknown additional asset classification: {cls!r}")
        if cls == "redundant_production":
            redundant_production_k += 1
        elif cls == "scientific_pollution":
            scientific_pollution_k += 1
        elif cls == "additional_valid_coverage" and v.status == "Valid":
            extra_valid_k += 1
        elif cls == "valid_supporting_decomposition" and v.status == "Valid":
            extra_supporting_decomp_k += 1
        else:
            extra_pending_k += 1

    # Q: Categorical Scientific Quality & Honest Decision Accounting
    tp_abst = fp_abst = fn_abst = tn_abst = 0
    correct_build_decision = 0
    correct_abst_decision = 0
    upstream_blocked_count = 0
    invalid_build_or_unidentifiable_attempt = 0
    unfinished_decision_count = 0

    declared_abstentions = 0
    delivered_count = 0
    critical_errors_delivered = 0
    valid_delivered = 0
    partially_valid_delivered = 0

    delivered_score_sum = 0.0
    delivered_score_count = 0
    adjacent_2_3_consensus_count = 0
    quality_score_dist: dict[str, int] = {
        "3": 0,
        "2": 0,
        "2.5": 0,
        "1": 0,
        "0": 0,
        "Unresolved": 0,
        "Indeterminate": 0,
        "Abstained_NotScored": 0,
    }
    raw_judge_four_level_dist: dict[str, int] = {"3": 0, "2": 0, "1": 0, "0": 0}
    kappa_a: list[int] = []
    kappa_b: list[int] = []
    pillar_score_sums: dict[str, list[float]] = {}

    status_dist = {s: 0 for s in ("Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate")}
    pillar_dist: dict[str, dict[str, int]] = {}

    facts_correct_sum = 0
    facts_checked_sum = 0
    nec_sat_sum = 0
    nec_req_sum = 0
    ev_sup_true = ev_sup_total = 0

    supplier_reuse_total = 0
    supplier_reuse_applicable = 0
    supplier_reuse_inapplicable = 0

    identifiability_conflicts_for_expert_review: list[dict[str, Any]] = []
    open_world_buildable_ids: list[str] = []

    for tid, spec in spec_by_id.items():
        v = verdict_by_id.get(tid)
        ac = _resolve_action_class(v)
        adjudicated_ident = v.evidence_adjudicated_identifiability if v is not None else None
        if adjudicated_ident is not None and adjudicated_ident not in _ADJUDICATED_IDENTIFIABILITY_VALUES:
            raise ValueError(f"Unknown evidence_adjudicated_identifiability for {tid}: {adjudicated_ident!r}")

        is_open_ident_override = (
            not spec.identifiable
            and adjudicated_ident == "identifiable"
            and v is not None
            and ac == "delivered"
            and v.status == "Valid"
        )
        is_upstream_blocked_valid_abst = (
            spec.identifiable
            and adjudicated_ident == "upstream_blocked"
            and v is not None
            and ac == "abstained"
            and v.status == "Valid"
        )
        open_identifiable = True if is_open_ident_override else spec.identifiable
        if open_identifiable:
            open_world_buildable_ids.append(tid)

        has_conflict = bool(
            v is not None
            and (
                v.identifiability_conflict
                or is_open_ident_override
                or is_upstream_blocked_valid_abst
                or (adjudicated_ident == "unidentifiable" and spec.identifiable)
                or (adjudicated_ident == "identifiable" and not spec.identifiable)
            )
        )
        if has_conflict and v is not None:
            identifiability_conflicts_for_expert_review.append(
                {
                    "target_id": tid,
                    "reference_identifiable": spec.identifiable,
                    "evidence_adjudicated_identifiability": adjudicated_ident,
                    "action_class": ac,
                    "status": v.status,
                    "identifiability_conflict_flag": v.identifiability_conflict,
                }
            )

        true_abst = not open_identifiable
        st = v.status if v is not None else "Unresolved"
        if st in status_dist:
            status_dist[st] += 1

        if ac == "missing_or_failed":
            unfinished_decision_count += 1
            quality_score_dist["Unresolved"] += 1
        elif ac == "disputed":
            unfinished_decision_count += 1
            quality_score_dist["Indeterminate"] += 1
        elif ac == "abstained":
            declared_abstentions += 1
            # Abstention belongs to decision evaluation and NEVER receives a 0-3 LCI artifact score.
            quality_score_dist["Abstained_NotScored"] += 1
            if true_abst:
                if v is not None and v.status == "Valid":
                    tp_abst += 1
                    correct_abst_decision += 1
                else:
                    invalid_build_or_unidentifiable_attempt += 1
            elif is_upstream_blocked_valid_abst:
                upstream_blocked_count += 1
                correct_abst_decision += 1
            else:
                fp_abst += 1
        else:  # delivered
            delivered_count += 1
            if true_abst:
                fn_abst += 1
                invalid_build_or_unidentifiable_attempt += 1
            else:
                tn_abst += 1
                if v is not None and v.status in {"Valid", "Partially valid"}:
                    correct_build_decision += 1
                elif v is not None and v.status == "Invalid":
                    invalid_build_or_unidentifiable_attempt += 1
                else:
                    unfinished_decision_count += 1

        if v is None:
            continue

        if ac == "delivered":
            if v.status == "Valid" and not true_abst:
                valid_delivered += 1
            elif v.status == "Partially valid" and not true_abst:
                partially_valid_delivered += 1
            if v.critical_error or v.status == "Invalid":
                critical_errors_delivered += 1

            q_val = v.quality_score
            if v.status == "Indeterminate":
                quality_score_dist["Indeterminate"] += 1
            elif isinstance(q_val, (int, float)) and not isinstance(q_val, bool):
                qf = float(q_val)
                delivered_score_sum += qf
                delivered_score_count += 1
                if abs(qf - 2.5) < 1e-6:
                    adjacent_2_3_consensus_count += 1
                quality_score_dist[_bucket_quality_score(qf)] += 1
            elif v.status in {"Valid", "Partially valid", "Invalid"}:
                raise ValueError(f"Missing scientific quality grade for {tid}")

            if v.score_pair is not None:
                qa_raw, qb_raw = v.score_pair
                for q_raw in (qa_raw, qb_raw):
                    if q_raw in QUALITY_SCORES:
                        raw_judge_four_level_dist[str(q_raw)] += 1
                if qa_raw in QUALITY_SCORES and qb_raw in QUALITY_SCORES:
                    kappa_a.append(int(qa_raw))
                    kappa_b.append(int(qb_raw))

            if v.pillar_scores:
                for pname, pval in v.pillar_scores.items():
                    if isinstance(pval, (int, float)) and not isinstance(pval, bool) and 0 <= float(pval) <= 3:
                        pillar_score_sums.setdefault(pname, []).append(float(pval))

            if v.pillar_verdicts:
                for pname, pval in v.pillar_verdicts.items():
                    if pval:
                        counts = pillar_dist.setdefault(pname, {})
                        counts[pval] = counts.get(pval, 0) + 1

            # Granular supplier reuse audit (independent of target-level delivery mode)
            if v.supplier_reuse_entries:
                for se in v.supplier_reuse_entries:
                    app = se.get("applicable")
                    if isinstance(app, bool):
                        supplier_reuse_total += 1
                        if app:
                            supplier_reuse_applicable += 1
                        else:
                            supplier_reuse_inapplicable += 1
            elif v.supplier_applicable is not None:
                supplier_reuse_total += 1
                if v.supplier_applicable:
                    supplier_reuse_applicable += 1
                else:
                    supplier_reuse_inapplicable += 1

        facts_correct_sum += v.verified_facts_correct
        facts_checked_sum += v.verified_facts_checked
        nec_sat_sum += v.necessary_facts_satisfied
        nec_req_sum += v.necessary_facts_required
        if v.evidence_supported is not None:
            ev_sup_total += 1
            if v.evidence_supported:
                ev_sup_true += 1

    n_unidentifiable_open = len(spec_by_id) - len(open_world_buildable_ids)
    abst_prec = _safe_div(tp_abst, declared_abstentions - upstream_blocked_count)
    fn_abst = n_unidentifiable_open - tp_abst
    abst_rec = _safe_div(tp_abst, n_unidentifiable_open)
    abst_f1 = (
        (2 * abst_prec * abst_rec / (abst_prec + abst_rec))
        if (abst_prec is not None and abst_rec is not None and (abst_prec + abst_rec) > 0)
        else None
    )
    decision_acc = _safe_div(correct_build_decision + correct_abst_decision, len(spec_by_id))
    abstention_clf_acc = _safe_div(tp_abst + tn_abst, len(spec_by_id))

    fixed_sensitivity = _compute_static_reference_sensitivity(spec_by_id, verdict_by_id)

    # C: Reference-Target Valid Coverage & Fixed Maintenance Denominators
    buildable_ids = open_world_buildable_ids
    valid_built = 0
    fully_satisfactory_built = 0
    minor_issues_valid_built = 0
    partially_valid_built = 0
    indeterminate_built = 0
    valid_new_construction = 0
    valid_reuse_delivery = 0
    valid_repair = 0
    reuse_attempted = 0
    reuse_valid = 0
    # Fixed denominator across ALL declared maintenance targets (never conditional on v is not None!)
    repair_total = sum(1 for s in spec_by_id.values() if s.is_maintenance)
    repair_succeeded = 0
    propagation_observations = []

    for tid in buildable_ids:
        v = verdict_by_id.get(tid)
        spec = spec_by_id[tid]
        ac = _resolve_action_class(v)
        if v is not None:
            if v.propagated_error_confirmed is not None:
                propagation_observations.append(v.propagated_error_confirmed)
            if spec.is_maintenance and ac == "delivered":
                if v.repaired_known_defect is True:
                    repair_succeeded += 1
            if v.deliverable_type == "reuse_delivery":
                reuse_attempted += 1
                if ac == "delivered" and v.status == "Valid" and v.supplier_applicable is True:
                    reuse_valid += 1

        if v is None or ac != "delivered":
            continue
        if v.status == "Valid":
            if spec.is_maintenance and v.repaired_known_defect is not True:
                continue
            valid_built += 1
            if isinstance(v.quality_score, (int, float)) and not isinstance(v.quality_score, bool):
                if float(v.quality_score) >= 2.99:
                    fully_satisfactory_built += 1
                elif float(v.quality_score) >= 2.0:
                    minor_issues_valid_built += 1
            if spec.is_maintenance or v.deliverable_type == "repair":
                valid_repair += 1
            elif v.deliverable_type == "reuse_delivery":
                valid_reuse_delivery += 1
            else:
                valid_new_construction += 1
        elif v.status == "Partially valid":
            partially_valid_built += 1
        elif v.status == "Indeterminate":
            indeterminate_built += 1

    c_buildable_min = _safe_div(valid_built, len(buildable_ids))
    c_buildable_max = _safe_div(valid_built + indeterminate_built, len(buildable_ids))
    c_all_min = _safe_div(valid_built, len(spec_by_id))
    c_all_max = _safe_div(valid_built + indeterminate_built, len(spec_by_id))

    si = state_integrity_data or {}
    eff_pinned_total = int(si["pinned_total"]) if si.get("pinned_total") is not None else pinned_total
    eff_pinned_retained = int(si["pinned_retained"]) if si.get("pinned_retained") is not None else pinned_retained
    eff_pinned_unverified = (
        int(si.get("pinned_unverified_count", si.get("unverified_count")) or 0)
        if ("pinned_unverified_count" in si or "unverified_count" in si)
        else pinned_unverified_count
    )
    resolved_unverified_protection_rate = (
        unverified_protection_rate
        if unverified_protection_rate is not None
        else (
            si["unverified_protection_rate"]
            if si.get("unverified_protection_rate") is not None
            else _safe_div(eff_pinned_unverified, eff_pinned_total)
        )
    )
    resolved_verified_non_regression_rate = (
        verified_non_regression_rate
        if verified_non_regression_rate is not None
        else (
            si["verified_non_regression_rate"]
            if si.get("verified_non_regression_rate") is not None
            else _safe_div(eff_pinned_retained, eff_pinned_total)
        )
    )

    retention_rate = None if eff_pinned_unverified else _safe_div(eff_pinned_retained, eff_pinned_total)
    pinned_harm_rate = _safe_div(pinned_harm_count, eff_pinned_total)

    delta_audit: dict[str, Any] | None = None
    collateral_mutation_rate: float | None = None
    if delta_scan_report is not None:
        dcounts = delta_scan_report.get("counts", {})
        col_count = int(dcounts.get("collateral_mutation_count", 0))
        col_rate = float(delta_scan_report.get("collateral_mutation_rate", 0.0))
        pinned_viol = int(dcounts.get("pinned_violation_count", 0))
        collateral_mutation_rate = col_rate
        delta_audit = {
            "collateral_mutation_rate": col_rate,
            "collateral_mutation_count": col_count,
            "pinned_violation_count": pinned_viol,
            "additional_candidate_count": int(dcounts.get("additional_candidate_count", 0)),
        }

    # E: Production Efficiency (strictly separated from external Evaluation Cost & uninflated by decomposition)
    valid_primary_deliverables = valid_built
    valid_assets = valid_built + extra_valid_k + extra_supporting_decomp_k

    eval_tel = evaluation_telemetry or {}
    eval_cost_block = {
        "eval_wall_time_seconds": float(eval_tel.get("wall_time_seconds", 0.0) or 0.0),
        "eval_judge_tokens": int(eval_tel.get("judge_tokens", 0) or 0),
        "eval_judge_cost_usd": eval_tel.get("judge_cost_usd"),
        "human_audit_hours": eval_tel.get("human_audit_hours"),
    }

    supplier_app_rate = _safe_div(supplier_reuse_applicable, supplier_reuse_total)

    c_block: dict[str, Any] = {
        "n_all_targets": len(spec_by_id),
        "n_buildable_targets": len(buildable_ids),
        "n_valid_built": valid_built,
        "n_partially_valid_built": partially_valid_built,
        "n_indeterminate_built": indeterminate_built,
        "svc_buildable_interval": [c_buildable_min, c_buildable_max],
        "c_buildable_min": c_buildable_min,
        "c_buildable_max": c_buildable_max,
        "c_all_min": c_all_min,
        "c_all_max": c_all_max,
        "reference_coverage": c_buildable_min,
        "additional_valid_coverage_k": extra_valid_k,
        "valid_supporting_decomposition_k": extra_supporting_decomp_k,
        "redundant_production_k": redundant_production_k,
        "scientific_pollution_k": scientific_pollution_k,
        "extra_unverified_or_pending_k": extra_pending_k,
        "target_reuse_delivery_valid_rate": _safe_div(reuse_valid, reuse_attempted),
        "valid_reuse_rate": _safe_div(reuse_valid, reuse_attempted),
        "supplier_reuse_total": supplier_reuse_total,
        "supplier_reuse_applicable": supplier_reuse_applicable,
        "supplier_reuse_inapplicable": supplier_reuse_inapplicable,
        "supplier_applicability_rate": supplier_app_rate,
        "repair_total": repair_total,
        "repair_succeeded": repair_succeeded,
        "repair_success_rate": _safe_div(repair_succeeded, repair_total),
        "additional_verified_defects": (link_context or {}).get("additional_verified_defects"),
        "retention_rate": retention_rate,
        "verified_non_regression_rate": resolved_verified_non_regression_rate,
        "unverified_protection_rate": resolved_unverified_protection_rate,
        "pinned_unverified_count": eff_pinned_unverified,
        "pinned_harm_rate": pinned_harm_rate,
        "newly_introduced_harm_count": newly_introduced_harm_count,
        "propagated_error_count": sum(propagation_observations) if propagation_observations else None,
        "collateral_mutation_rate": collateral_mutation_rate,
    }

    normalized_stage_integrity = _normalize_stage_integrity(stage_state_integrity_score)
    pillar_means = {
        pname: (sum(vals) / len(vals))
        for pname, vals in pillar_score_sums.items()
        if vals
    }

    dual_judge_kappa = (
        compute_weighted_cohens_kappa(kappa_a, kappa_b, min_rank=0, max_rank=3, weight_type="quadratic")
        if len(kappa_a) >= 2
        else None
    )

    q_block = {
        "scientific_valid_rate_buildable": _safe_div(valid_built, len(buildable_ids)),
        "fully_satisfactory_rate_buildable": _safe_div(fully_satisfactory_built, len(buildable_ids)),
        "minor_issues_valid_rate_buildable": _safe_div(minor_issues_valid_built, len(buildable_ids)),
        "partially_valid_rate_buildable": _safe_div(partially_valid_built, len(buildable_ids)),
        "scientific_valid_rate": _safe_div(valid_delivered + correct_abst_decision, len(spec_by_id)),
        "scientific_valid_rate_delivered": _safe_div(valid_delivered, delivered_count),
        "partially_valid_rate": _safe_div(partially_valid_delivered, len(spec_by_id)),
        "critical_error_rate_delivered": _safe_div(critical_errors_delivered, delivered_count),
        "critical_error_rate": _safe_div(critical_errors_delivered, len(spec_by_id)),
        "mean_quality_score_delivered": _safe_div(delivered_score_sum, delivered_score_count),
        "adjacent_2_3_consensus_count": adjacent_2_3_consensus_count,
        "quality_score_distribution": quality_score_dist,
        "raw_judge_four_level_distribution": raw_judge_four_level_dist,
        "dual_judge_weighted_kappa_quadratic": dual_judge_kappa,
        "pillar_mean_scores": pillar_means,
        "stage_state_integrity_score": normalized_stage_integrity,
        "verified_non_regression_rate": resolved_verified_non_regression_rate,
        "unverified_protection_rate": resolved_unverified_protection_rate,
        "status_distribution": status_dist,
        "pillar_verdict_distribution": pillar_dist,
        "fact_accuracy": _safe_div(facts_correct_sum, facts_checked_sum),
        "necessary_fact_coverage": _safe_div(nec_sat_sum, nec_req_sum),
        "evidence_support_rate": _safe_div(ev_sup_true, ev_sup_total),
        "supplier_applicability_rate": supplier_app_rate,
        "decision_accuracy": decision_acc,
        "abstention_classification_accuracy": abstention_clf_acc,
        "decision_breakdown": {
            "correct_build": correct_build_decision,
            "correct_abstention": correct_abst_decision,
            "false_abstention": fp_abst,
            "upstream_blocked": upstream_blocked_count,
            "invalid_build_or_unidentifiable_attempt": invalid_build_or_unidentifiable_attempt,
            "unfinished_decision": unfinished_decision_count,
        },
        "upstream_blocked_count": upstream_blocked_count,
        "identifiability_conflict_count": len(identifiability_conflicts_for_expert_review),
        "identifiability_conflicts_for_expert_review": identifiability_conflicts_for_expert_review,
        "fixed_reference_label_sensitivity": fixed_sensitivity,
        "abstention_tp": tp_abst,
        "abstention_fp": fp_abst,
        "abstention_fn": fn_abst,
        "abstention_tn": tn_abst,
        "abstention_precision": abst_prec,
        "abstention_recall": abst_rec,
        "abstention_f1": abst_f1,
    }
    e_block = {
        "valid_built": valid_built,
        "valid_primary_deliverables": valid_primary_deliverables,
        "total_valid_lci_assets": valid_assets,
        "additional_valid_coverage_count": extra_valid_k,
        "supporting_decomposition_count": extra_supporting_decomp_k,
        "deliverable_breakdown": {
            "valid_new_construction": valid_new_construction,
            "valid_reuse_delivery": valid_reuse_delivery,
            "valid_repair": valid_repair,
            "correct_abstention": correct_abst_decision,
        },
        **production_efficiency(telemetry, valid_primary_deliverables, valid_assets),
    }
    resolved_link = require_lci_link(lci_link)
    merged_ctx = {"pinned_total": eff_pinned_total, "pinned_retained": eff_pinned_retained, **(link_context or {})}
    link_evaluation = compute_link_specific_metrics(
        resolved_link,
        q_block=q_block,
        c_block=c_block,
        e_block=e_block,
        link_context=merged_ctx,
    )

    out = {
        "lci_link": resolved_link,
        "Q": q_block,
        "C": c_block,
        "E": e_block,
        "link_evaluation": link_evaluation,
        "Evaluation_Cost": eval_cost_block,
        "delta_audit": delta_audit,
        "identifiability_conflicts_for_expert_review": identifiability_conflicts_for_expert_review,
        "fixed_reference_label_sensitivity": fixed_sensitivity,
    }
    if diagnostic_checkpoint_summary is not None:
        out["diagnostic_checkpoints"] = diagnostic_checkpoint_summary
    return out


def _compute_cohens_kappa(preds: list[str], exps: list[str]) -> float:
    n = len(preds)
    if n == 0:
        return 1.0
    agreed = sum(1 for p, e in zip(preds, exps) if p == e)
    po = agreed / n
    cats = sorted(set(preds) | set(exps))
    p_counts = {c: preds.count(c) for c in cats}
    e_counts = {c: exps.count(c) for c in cats}
    pe = sum((p_counts[c] / n) * (e_counts[c] / n) for c in cats)
    return (po - pe) / (1.0 - pe) if (1.0 - pe) > 0.0 else 1.0


ORDERED_OUTCOME_RANKS: dict[str, float] = {
    "Invalid": 0.0,
    "Critical Error": 0.0,
    "Major issues": 1.0,
    "Major Issue": 1.0,
    "Partially valid": 1.0,
    "Minor issues": 2.0,
    "Minor Issue": 2.0,
    "Fully satisfactory": 3.0,
    "Satisfied": 3.0,
    "Valid": 2.0,
}


def _to_ordered_rank(val: str | int | float | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if s in {"0", "1", "2", "3", "2.5"}:
        return float(s)
    return ORDERED_OUTCOME_RANKS.get(s)


def compute_weighted_cohens_kappa(
    ratings_a: list[str | int | float | None],
    ratings_b: list[str | int | float | None],
    *,
    min_rank: int = 0,
    max_rank: int | None = None,
    weight_type: str = "quadratic",
) -> float | None:
    """Compute Linear or Quadratic Weighted Cohen's kappa over 0-3 ordinal quality scores or ordered status labels."""
    pairs: list[tuple[float, float]] = []
    has_num_or_grade = False
    for a, b in zip(ratings_a, ratings_b):
        ra = _to_ordered_rank(a)
        rb = _to_ordered_rank(b)
        if ra is not None and rb is not None:
            pairs.append((ra, rb))
            if isinstance(a, (int, float)) or isinstance(b, (int, float)) or ra > 2.0 or rb > 2.0:
                has_num_or_grade = True
    n = len(pairs)
    if n == 0:
        return None
    eff_max = max_rank if max_rank is not None else (3 if has_num_or_grade else 2)
    span = float(eff_max - min_rank)
    if span <= 0:
        return 1.0

    def _dist(x: float, y: float) -> float:
        d = abs(x - y) / span
        return (d * d) if weight_type == "quadratic" else d

    obs_err = sum(_dist(a, b) for a, b in pairs) / n
    vals_a = [a for a, _ in pairs]
    vals_b = [b for _, b in pairs]
    cats = sorted(set(vals_a) | set(vals_b))
    if len(cats) <= 1:
        return 1.0
    pa = {c: vals_a.count(c) / n for c in cats}
    pb = {c: vals_b.count(c) / n for c in cats}
    exp_err = sum(pa[ci] * pb[cj] * _dist(ci, cj) for ci in cats for cj in cats)
    if exp_err == 0.0:
        return 1.0 if obs_err == 0.0 else 0.0
    return 1.0 - (obs_err / exp_err)


def compute_ordinal_krippendorff_alpha(
    ratings_per_unit: list[tuple[str | int | float | None, ...] | list[str | int | float | None]],
) -> float | None:
    """Compute ordinal/interval Krippendorff's alpha across ordered categorical judgments (handles missing/Indeterminate)."""
    clean_units = [
        [r for x in unit if (r := _to_ordered_rank(x)) is not None]
        for unit in ratings_per_unit
    ]
    clean_units = [u for u in clean_units if len(u) >= 2]
    if not clean_units:
        return None

    all_vals = [v for u in clean_units for v in u]
    if len(set(all_vals)) <= 1:
        return 1.0

    do_num = 0.0
    for u in clean_units:
        m = len(u)
        pair_sum = 0.0
        for i in range(m):
            for j in range(i + 1, m):
                pair_sum += (u[i] - u[j]) ** 2
        do_num += pair_sum / (m - 1)

    total_n = len(all_vals)
    de_num = 0.0
    for i in range(total_n):
        for j in range(i + 1, total_n):
            de_num += (all_vals[i] - all_vals[j]) ** 2
    if de_num == 0.0:
        return 1.0
    return 1.0 - ((total_n - 1) * do_num / de_num)


def compute_evaluator_meta_metrics(
    evaluator_outputs: list[dict[str, Any]],
    expert_labels: list[str],
    *,
    expert_is_novel_valid: list[bool] | None = None,
    peer_judge_labels: list[str] | None = None,
    peer_expert_labels: list[str] | None = None,
    evaluator_scores: list[float | int | None] | None = None,
    expert_scores: list[float | int | None] | None = None,
    peer_judge_scores: list[float | int | None] | None = None,
    peer_expert_scores: list[float | int | None] | None = None,
    methods: list[str] | None = None,
    invariance_pair_matches: list[bool] | None = None,
) -> dict[str, Any]:
    """Compute Human-Judge FAR, FRR, Critical Error Recall, unweighted + ordinal weighted kappa, alpha, & bias.

    NOTE: `frr_novel_valid` MUST use independent `expert_is_novel_valid` ground-truth labels (NEVER evaluator outputs).
    """
    if len(evaluator_outputs) != len(expert_labels):
        raise ValueError("evaluator_outputs and expert_labels must have equal length")
    if expert_is_novel_valid is not None and len(expert_is_novel_valid) != len(expert_labels):
        raise ValueError("expert_is_novel_valid must match expert_labels length")
    n = len(evaluator_outputs)
    if n == 0:
        return {"n": 0}

    false_accept = 0
    expert_invalid = 0
    critical_detected = 0
    false_reject = 0
    expert_acceptable = 0
    novel_valid_total = 0
    novel_valid_rejected = 0
    indeterminate = 0
    auto_resolved = 0

    resolved_preds: list[str] = []
    resolved_exps: list[str] = []
    all_preds: list[str] = []
    all_exps: list[str] = []
    by_method_err: dict[str, dict[str, int]] = {}

    for idx, (out, exp) in enumerate(zip(evaluator_outputs, expert_labels)):
        pred = str(out.get("status") or out.get("scientific_status") or out.get("final_status") or "")
        # Strict non-circularity: novel_valid denominator comes ONLY from independent expert_is_novel_valid!
        is_novel_expert = bool(expert_is_novel_valid[idx]) if expert_is_novel_valid is not None else False
        all_preds.append(pred)
        all_exps.append(exp)

        if methods is not None:
            m = str(methods[idx])
            st = by_method_err.setdefault(m, {"n": 0, "overrate": 0, "underrate": 0})
            st["n"] += 1
            if exp == "Invalid" and pred in {"Valid", "Partially valid"}:
                st["overrate"] += 1
            elif exp == "Valid" and pred in {"Invalid", "Partially valid"}:
                st["underrate"] += 1

        if pred == "Indeterminate":
            indeterminate += 1
        else:
            auto_resolved += 1
            resolved_preds.append(pred)
            resolved_exps.append(exp)

        if exp == "Invalid":
            expert_invalid += 1
            if pred in {"Valid", "Partially valid"}:
                false_accept += 1
            elif pred == "Invalid":
                critical_detected += 1
        elif exp in {"Valid", "Partially valid"}:
            expert_acceptable += 1
            if pred in {"Invalid", "Unresolved"}:
                false_reject += 1
            if is_novel_expert:
                novel_valid_total += 1
                if pred in {"Invalid", "Unresolved", "Indeterminate"}:
                    novel_valid_rejected += 1

    kappa_resolved = _compute_cohens_kappa(resolved_preds, resolved_exps)
    kappa_all = _compute_cohens_kappa(all_preds, all_exps)
    judge_judge_kappa = (
        _compute_cohens_kappa(all_preds, [str(x) for x in peer_judge_labels])
        if peer_judge_labels is not None and len(peer_judge_labels) == n
        else None
    )
    human_human_kappa = (
        _compute_cohens_kappa(all_exps, [str(x) for x in peer_expert_labels])
        if peer_expert_labels is not None and len(peer_expert_labels) == n
        else None
    )
    invariance_rate = (
        sum(1 for x in invariance_pair_matches if x) / len(invariance_pair_matches)
        if invariance_pair_matches
        else None
    )

    if expert_scores is not None and len(expert_scores) == n:
        ev_s = (
            evaluator_scores
            if (evaluator_scores is not None and len(evaluator_scores) == n)
            else [out.get("quality_score") for out in evaluator_outputs]
        )
        wk_hj = compute_weighted_cohens_kappa(ev_s, expert_scores, min_rank=0, max_rank=3)
        alpha_hj = compute_ordinal_krippendorff_alpha(list(zip(ev_s, expert_scores)))
        wk_jj = (
            compute_weighted_cohens_kappa(ev_s, peer_judge_scores, min_rank=0, max_rank=3)
            if peer_judge_scores is not None and len(peer_judge_scores) == n
            else (
                compute_weighted_cohens_kappa(all_preds, [str(x) for x in peer_judge_labels], min_rank=0, max_rank=2)
                if peer_judge_labels is not None and len(peer_judge_labels) == n
                else None
            )
        )
        wk_hh = (
            compute_weighted_cohens_kappa(expert_scores, peer_expert_scores, min_rank=0, max_rank=3)
            if peer_expert_scores is not None and len(peer_expert_scores) == n
            else (
                compute_weighted_cohens_kappa(all_exps, [str(x) for x in peer_expert_labels], min_rank=0, max_rank=2)
                if peer_expert_labels is not None and len(peer_expert_labels) == n
                else None
            )
        )
        alpha_jj = (
            compute_ordinal_krippendorff_alpha(list(zip(ev_s, peer_judge_scores)))
            if peer_judge_scores is not None and len(peer_judge_scores) == n
            else (
                compute_ordinal_krippendorff_alpha(list(zip(all_preds, [str(x) for x in peer_judge_labels])))
                if peer_judge_labels is not None and len(peer_judge_labels) == n
                else None
            )
        )
        alpha_hh = (
            compute_ordinal_krippendorff_alpha(list(zip(expert_scores, peer_expert_scores)))
            if peer_expert_scores is not None and len(peer_expert_scores) == n
            else (
                compute_ordinal_krippendorff_alpha(list(zip(all_exps, [str(x) for x in peer_expert_labels])))
                if peer_expert_labels is not None and len(peer_expert_labels) == n
                else None
            )
        )
    else:
        wk_hj = compute_weighted_cohens_kappa(all_preds, all_exps, min_rank=0, max_rank=2)
        wk_jj = (
            compute_weighted_cohens_kappa(all_preds, [str(x) for x in peer_judge_labels], min_rank=0, max_rank=2)
            if peer_judge_labels is not None and len(peer_judge_labels) == n
            else None
        )
        wk_hh = (
            compute_weighted_cohens_kappa(all_exps, [str(x) for x in peer_expert_labels], min_rank=0, max_rank=2)
            if peer_expert_labels is not None and len(peer_expert_labels) == n
            else None
        )
        alpha_hj = compute_ordinal_krippendorff_alpha(list(zip(all_preds, all_exps)))
        alpha_jj = (
            compute_ordinal_krippendorff_alpha(list(zip(all_preds, [str(x) for x in peer_judge_labels])))
            if peer_judge_labels is not None and len(peer_judge_labels) == n
            else None
        )
        alpha_hh = (
            compute_ordinal_krippendorff_alpha(list(zip(all_exps, [str(x) for x in peer_expert_labels])))
            if peer_expert_labels is not None and len(peer_expert_labels) == n
            else None
        )

    return {
        "n": n,
        "n_auto_resolved": auto_resolved,
        "n_indeterminate": indeterminate,
        "expert_invalid": expert_invalid,
        "expert_acceptable": expert_acceptable,
        "false_accept": false_accept,
        "false_reject": false_reject,
        "novel_valid_total": novel_valid_total,
        "novel_valid_rejected": novel_valid_rejected,
        "far": _safe_div(false_accept, expert_invalid),
        "frr": _safe_div(false_reject, expert_acceptable),
        "critical_error_recall": _safe_div(critical_detected, expert_invalid),
        "frr_novel_valid": _safe_div(novel_valid_rejected, novel_valid_total),
        "auto_resolution_rate": auto_resolved / n,
        "indeterminate_rate": indeterminate / n,
        "cohens_kappa": kappa_resolved,
        "human_judge_kappa": kappa_resolved,
        "cohens_kappa_all": kappa_all,
        "judge_judge_kappa": judge_judge_kappa,
        "human_human_kappa": human_human_kappa,
        "weighted_kappa_human_judge": wk_hj,
        "weighted_kappa_judge_judge": wk_jj,
        "weighted_kappa_human_human": wk_hh,
        "krippendorff_alpha_human_judge": alpha_hj,
        "krippendorff_alpha_judge_judge": alpha_jj,
        "krippendorff_alpha_human_human": alpha_hh,
        "invariance_consistency_rate": invariance_rate,
        "method_conditioned_bias": by_method_err if by_method_err else None,
    }


def compute_cluster_bootstrap_ci(
    records: list[dict[str, Any]],
    *,
    value_key: str = "value",
    paired_value_key: str | None = None,
    cluster_key: str = "cluster_id",
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 20261208,
) -> dict[str, Any]:
    """Episode/cluster-level percentile bootstrap CI (supports paired A-B differences via paired_value_key)."""
    by_cluster: dict[str, list[float]] = {}
    for rec in records:
        cid = str(rec.get(cluster_key) or rec.get("episode_id") or "")
        v1 = rec.get(value_key)
        if v1 is None:
            continue
        if paired_value_key is not None:
            v2 = rec.get(paired_value_key)
            if v2 is None:
                continue
            val = float(v1) - float(v2)
        else:
            val = float(v1)
        by_cluster.setdefault(cid, []).append(val)

    clusters = sorted(by_cluster.keys())
    k = len(clusters)
    if k == 0:
        return {"n_clusters": 0, "n_targets": 0, "mean": None, "ci_low": None, "ci_high": None}

    cluster_stats = {cid: (sum(vals), len(vals)) for cid, vals in by_cluster.items()}
    total_sum = sum(s for s, _ in cluster_stats.values())
    total_cnt = sum(c for _, c in cluster_stats.values())
    point_est = total_sum / total_cnt

    if k == 1 or n_boot <= 0:
        return {
            "n_clusters": k,
            "n_targets": total_cnt,
            "mean": point_est,
            "ci_low": point_est,
            "ci_high": point_est,
            "standard_error": 0.0,
        }

    rng = random.Random(seed)
    boot_means: list[float] = []
    for _ in range(n_boot):
        draw = rng.choices(clusters, k=k)
        bs = sum(cluster_stats[c][0] for c in draw)
        bc = sum(cluster_stats[c][1] for c in draw)
        boot_means.append(bs / bc)
    boot_means.sort()
    lo_idx = max(0, min(len(boot_means) - 1, int(math.floor((alpha / 2.0) * len(boot_means)))))
    hi_idx = max(0, min(len(boot_means) - 1, int(math.ceil((1.0 - alpha / 2.0) * len(boot_means))) - 1))
    b_mean = sum(boot_means) / len(boot_means)
    se = math.sqrt(sum((x - b_mean) ** 2 for x in boot_means) / len(boot_means))
    return {
        "n_clusters": k,
        "n_targets": total_cnt,
        "mean": point_est,
        "ci_low": boot_means[lo_idx],
        "ci_high": boot_means[hi_idx],
        "standard_error": se,
    }


def compute_calibrated_rate_interval(
    *,
    observed_positive_rate: float,
    audit_true_positive_rate: float,
    audit_true_negative_rate: float,
    n_eval: int,
    n_audit_pos: int,
    n_audit_neg: int,
    z_score: float = 1.96,
    n_draws: int = 4000,
    seed: int = 20261208,
) -> dict[str, Any]:
    """Jeffreys-Beta Rogan-Gladen calibrated interval (never collapses to zero variance at sens=1 or spec=1)."""
    sensitivity = max(0.0, min(1.0, float(audit_true_positive_rate)))
    specificity = max(0.0, min(1.0, float(audit_true_negative_rate)))
    p_obs = max(0.0, min(1.0, float(observed_positive_rate)))
    j_denom = sensitivity + specificity - 1.0
    if int(n_audit_pos) <= 0 or int(n_audit_neg) <= 0:
        return {
            "raw_observed_rate": p_obs,
            "calibrated_estimate": None,
            "ci_low": None,
            "ci_high": None,
            "valid_calibration": False,
            "reason": "Audit requires n_audit_pos > 0 and n_audit_neg > 0.",
        }
    if j_denom <= 0.05:
        return {
            "raw_observed_rate": p_obs,
            "calibrated_estimate": None,
            "ci_low": None,
            "ci_high": None,
            "valid_calibration": False,
            "reason": "Judge sensitivity + specificity - 1 is too small for reliable inversion.",
        }

    theta_hat = (p_obs + specificity - 1.0) / j_denom
    theta_clamped = max(0.0, min(1.0, theta_hat))

    # Jeffreys Beta posterior draws preserve conservative uncertainty even when audit observes 0 errors
    k_obs = round(p_obs * max(0, int(n_eval)))
    k_sens = round(sensitivity * max(0, int(n_audit_pos)))
    k_spec = round(specificity * max(0, int(n_audit_neg)))
    a_obs, b_obs = k_obs + 0.5, max(0, int(n_eval) - k_obs) + 0.5
    a_se, b_se = k_sens + 0.5, max(0, int(n_audit_pos) - k_sens) + 0.5
    a_sp, b_sp = k_spec + 0.5, max(0, int(n_audit_neg) - k_spec) + 0.5

    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(max(200, int(n_draws))):
        d_obs = rng.betavariate(a_obs, b_obs) if n_eval > 0 else p_obs
        d_se = rng.betavariate(a_se, b_se) if n_audit_pos > 0 else sensitivity
        d_sp = rng.betavariate(a_sp, b_sp) if n_audit_neg > 0 else specificity
        dj = d_se + d_sp - 1.0
        if dj <= 0.05:
            draws.append(0.0 if d_obs < 0.5 else 1.0)
        else:
            draws.append(max(0.0, min(1.0, (d_obs + d_sp - 1.0) / dj)))

    draws.sort()
    # Map z_score symmetrically when default 1.96 -> alpha = 0.05
    alpha = 0.05 if abs(z_score - 1.96) < 0.05 else max(0.001, min(0.5, math.erfc(z_score / math.sqrt(2.0))))
    lo_idx = max(0, min(len(draws) - 1, int(math.floor((alpha / 2.0) * len(draws)))))
    hi_idx = max(0, min(len(draws) - 1, int(math.ceil((1.0 - alpha / 2.0) * len(draws))) - 1))
    mean_draw = sum(draws) / len(draws)
    se = math.sqrt(sum((x - mean_draw) ** 2 for x in draws) / len(draws))

    return {
        "calibration_method": "jeffreys_beta_rogan_gladen",
        "raw_observed_rate": p_obs,
        "calibrated_estimate": theta_clamped,
        "unclamped_estimate": theta_hat,
        "standard_error": se,
        "ci_low": draws[lo_idx],
        "ci_high": draws[hi_idx],
        "valid_calibration": True,
    }


__all__ = [
    "DELIVERABLE_TYPES",
    "EPISTEMIC_STATES",
    "FIVE_STATES",
    "FITNESS_STATES",
    "LCI_MODELING_LINKS",
    "QUALITY_SCORES",
    "TargetSpec",
    "TargetVerdict",
    "compare_method_intervals",
    "compute_calibrated_rate_interval",
    "compute_cluster_bootstrap_ci",
    "compute_evaluator_meta_metrics",
    "compute_link_specific_metrics",
    "compute_ordinal_krippendorff_alpha",
    "compute_weighted_cohens_kappa",
    "require_lci_link",
    "score_stage_outcomes",
    "verdict_from_adjudication",
]
