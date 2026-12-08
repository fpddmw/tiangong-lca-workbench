"""Method-agnostic Q-C-E scoring, open-delta classification, lifecycle metrics, and calibrated Judge uncertainty."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

FIVE_STATES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
EPISTEMIC_STATES: frozenset[str] = frozenset({"Supported", "Violated", "Indeterminate", "Valid", "Invalid"})
FITNESS_STATES: frozenset[str] = frozenset({"Fit", "Limited", "Unfit", "Indeterminate", "Valid", "Partially valid", "Invalid"})
DELIVERABLE_TYPES: frozenset[str] = frozenset(
    {"new_construction", "reuse_delivery", "repair", "abstention"}
)


@dataclass(frozen=True)
class TargetSpec:
    target_id: str
    identifiable: bool = True
    is_maintenance: bool = False
    is_reuse_target: bool = False


@dataclass(frozen=True)
class TargetVerdict:
    target_id: str
    status: str  # Valid | Partially valid | Invalid | Unresolved | Indeterminate
    agent_abstained: bool = False
    deliverable_type: str = "new_construction"  # new_construction | reuse_delivery | repair | abstention
    is_extra_output: bool = False
    extra_classification: str = "additional_valid_coverage"  # additional_valid_coverage | redundant_production | scientific_pollution
    is_novel_valid_solution: bool = False
    epistemic_legitimacy: str = "Supported"
    fitness_for_declared_purpose: str = "Fit"
    critical_error: bool = False
    evidence_supported: bool | None = None
    supplier_applicable: bool | None = None
    verified_facts_correct: int = 0
    verified_facts_checked: int = 0
    necessary_facts_satisfied: int = 0
    necessary_facts_required: int = 0
    repaired_known_defect: bool | None = None
    additional_verified_defect_found: int = 0
    propagated_error_confirmed: bool = False
    detail: str = ""


def _safe_div(num: float, den: float) -> float | None:
    return (num / den) if den > 0 else None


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


def score_stage_outcomes(
    target_specs: list[TargetSpec],
    verdicts: list[TargetVerdict],
    telemetry: dict[str, Any],
    *,
    pinned_total: int = 0,
    pinned_retained: int = 0,
    newly_introduced_harm_count: int = 0,
    delta_scan_report: dict[str, Any] | None = None,
    evaluation_telemetry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute fixed, reproducible Q, C (incl. lifecycle & open-delta 4-way split), and separated E."""
    spec_by_id = {t.target_id: t for t in target_specs}
    verdict_by_id = {v.target_id: v for v in verdicts if not v.is_extra_output}
    extra_verdicts = [v for v in verdicts if v.is_extra_output]

    extra_valid_k = sum(
        1 for v in extra_verdicts if v.status == "Valid" or v.extra_classification == "additional_valid_coverage"
    )
    redundant_production_k = sum(1 for v in extra_verdicts if v.extra_classification == "redundant_production")
    scientific_pollution_k = sum(
        1 for v in extra_verdicts if v.extra_classification == "scientific_pollution" or (v.status == "Invalid" and v.extra_classification != "redundant_production")
    )

    # Q: Scientific Quality & Decision / Abstention Accuracy
    tp_abst = fp_abst = fn_abst = tn_abst = 0
    critical_errors = 0
    valid_count = 0
    partially_valid_count = 0
    facts_correct_sum = 0
    facts_checked_sum = 0
    nec_sat_sum = 0
    nec_req_sum = 0
    ev_sup_true = ev_sup_total = 0
    sup_app_true = sup_app_total = 0

    for tid, spec in spec_by_id.items():
        v = verdict_by_id.get(tid)
        pred_abst = bool(v and v.agent_abstained)
        true_abst = not spec.identifiable
        if true_abst and pred_abst:
            tp_abst += 1
        elif not true_abst and pred_abst:
            fp_abst += 1
        elif true_abst and not pred_abst:
            fn_abst += 1
        else:
            tn_abst += 1

        if v is not None:
            if v.status == "Valid":
                valid_count += 1
            elif v.status == "Partially valid":
                partially_valid_count += 1
            if v.critical_error or v.status == "Invalid":
                critical_errors += 1
            facts_correct_sum += v.verified_facts_correct
            facts_checked_sum += v.verified_facts_checked
            nec_sat_sum += v.necessary_facts_satisfied
            nec_req_sum += v.necessary_facts_required
            if v.evidence_supported is not None:
                ev_sup_total += 1
                if v.evidence_supported:
                    ev_sup_true += 1
            if v.supplier_applicable is not None:
                sup_app_total += 1
                if v.supplier_applicable:
                    sup_app_true += 1

    abst_prec = _safe_div(tp_abst, tp_abst + fp_abst)
    abst_rec = _safe_div(tp_abst, tp_abst + fn_abst)
    abst_f1 = (
        (2 * abst_prec * abst_rec / (abst_prec + abst_rec))
        if (abst_prec is not None and abst_rec is not None and (abst_prec + abst_rec) > 0)
        else None
    )
    decision_acc = _safe_div(tp_abst + tn_abst, len(spec_by_id))

    # C: Reference-Target Valid Coverage (strictly excluding abstentions from newly-valid LCI numerators)
    buildable_ids = [tid for tid, s in spec_by_id.items() if s.identifiable]
    valid_built = 0
    partially_valid_built = 0
    indeterminate_built = 0
    valid_new_construction = 0
    valid_reuse_delivery = 0
    valid_repair = 0
    reuse_attempted = 0
    reuse_valid = 0
    repair_total = 0
    repair_succeeded = 0
    extra_defects_found = 0
    propagated_errors = 0

    for tid in buildable_ids:
        v = verdict_by_id.get(tid)
        spec = spec_by_id[tid]
        if v is not None:
            extra_defects_found += v.additional_verified_defect_found
            if v.propagated_error_confirmed:
                propagated_errors += 1
            if spec.is_maintenance:
                repair_total += 1
                if v.repaired_known_defect or (v.repaired_known_defect is None and v.status == "Valid"):
                    repair_succeeded += 1
            if v.deliverable_type == "reuse_delivery":
                reuse_attempted += 1
                if v.status == "Valid" or v.supplier_applicable:
                    reuse_valid += 1

        if v is None or v.agent_abstained:
            continue
        if v.status == "Valid":
            valid_built += 1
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

    retention_rate = _safe_div(pinned_retained, pinned_total)
    new_harm_rate = _safe_div(newly_introduced_harm_count, max(len(spec_by_id), pinned_total))

    # Whole-delta collateral & open-topology audit
    delta_audit: dict[str, Any] | None = None
    collateral_mutation_rate: float | None = None
    spurious_invalid_count: int | None = None
    if delta_scan_report is not None:
        dcounts = delta_scan_report.get("counts", {})
        col_count = int(dcounts.get("collateral_mutation_count", 0))
        col_rate = float(delta_scan_report.get("collateral_mutation_rate", 0.0))
        pinned_viol = int(dcounts.get("pinned_violation_count", 0))
        spurious_unreq = int(dcounts.get("spurious_unrequested_count", 0))
        spurious_inv = int(dcounts.get("spurious_invalid_count", 0))
        collateral_mutation_rate = col_rate
        spurious_invalid_count = spurious_inv
        delta_audit = {
            "collateral_mutation_rate": col_rate,
            "collateral_mutation_count": col_count,
            "pinned_violation_count": pinned_viol,
            "spurious_unrequested_count": spurious_unreq,
            "additional_candidate_count": int(dcounts.get("additional_candidate_count", 0)),
            "spurious_invalid_count": spurious_inv,
        }

    # E: Production Efficiency (strictly separated from external Evaluation Cost)
    wall_s = float(telemetry.get("wall_time_seconds", 0.0) or 0.0)
    total_tokens = float(telemetry.get("total_tokens", 0) or 0)
    cost_usd = telemetry.get("cost_usd")

    eval_tel = evaluation_telemetry or {}
    eval_cost_block = {
        "eval_wall_time_seconds": float(eval_tel.get("wall_time_seconds", 0.0) or 0.0),
        "eval_judge_tokens": int(eval_tel.get("judge_tokens", 0) or 0),
        "eval_judge_cost_usd": eval_tel.get("judge_cost_usd"),
        "human_audit_hours": eval_tel.get("human_audit_hours"),
    }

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
        "extra_valid_k": extra_valid_k,
        "redundant_production_k": redundant_production_k,
        "scientific_pollution_k": scientific_pollution_k,
        "valid_reuse_rate": _safe_div(reuse_valid, reuse_attempted),
        "repair_success_rate": _safe_div(repair_succeeded, repair_total),
        "additional_verified_defects": extra_defects_found,
        "retention_rate": retention_rate,
        "new_harm_rate": new_harm_rate,
        "propagated_error_count": propagated_errors,
        "collateral_mutation_rate": collateral_mutation_rate,
        "spurious_invalid_count": spurious_invalid_count,
    }

    return {
        "Q": {
            "scientific_valid_rate": _safe_div(valid_count, len(spec_by_id)),
            "partially_valid_rate": _safe_div(partially_valid_count, len(spec_by_id)),
            "critical_error_rate": _safe_div(critical_errors, len(spec_by_id)),
            "fact_accuracy": _safe_div(facts_correct_sum, facts_checked_sum),
            "necessary_fact_coverage": _safe_div(nec_sat_sum, nec_req_sum),
            "evidence_support_rate": _safe_div(ev_sup_true, ev_sup_total),
            "supplier_applicability_rate": _safe_div(sup_app_true, sup_app_total),
            "decision_accuracy": decision_acc,
            "abstention_tp": tp_abst,
            "abstention_fp": fp_abst,
            "abstention_fn": fn_abst,
            "abstention_precision": abst_prec,
            "abstention_recall": abst_rec,
            "abstention_f1": abst_f1,
        },
        "C": c_block,
        "E": {
            "n_newly_valid": valid_built,
            "deliverable_breakdown": {
                "valid_new_construction": valid_new_construction,
                "valid_reuse_delivery": valid_reuse_delivery,
                "valid_repair": valid_repair,
                "correct_abstention": tp_abst,
            },
            "wall_time_seconds": wall_s,
            "total_tokens": int(total_tokens),
            "cost_usd": cost_usd,
            "p_time_per_sec": _safe_div(valid_built, wall_s),
            "p_token_per_m": _safe_div(valid_built, total_tokens / 1_000_000.0),
            "p_cost_per_usd": _safe_div(valid_built, float(cost_usd)) if cost_usd is not None else None,
        },
        "Evaluation_Cost": eval_cost_block,
        "delta_audit": delta_audit,
    }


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


def compute_evaluator_meta_metrics(
    evaluator_outputs: list[dict[str, Any]],
    expert_labels: list[str],
    *,
    peer_judge_labels: list[str] | None = None,
    peer_expert_labels: list[str] | None = None,
    methods: list[str] | None = None,
    invariance_pair_matches: list[bool] | None = None,
) -> dict[str, Any]:
    """Compute Human-Judge FAR, FRR, Critical Error Recall, kappa (Human-Judge / Judge-Judge / Human-Human), & bias."""
    if len(evaluator_outputs) != len(expert_labels):
        raise ValueError("evaluator_outputs and expert_labels must have equal length")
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
        pred = str(out.get("status") or out.get("scientific_status") or "")
        is_novel = bool(out.get("is_novel_valid", False))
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
            if pred == "Invalid":
                false_reject += 1
            if is_novel:
                novel_valid_total += 1
                if pred == "Invalid":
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
        "invariance_consistency_rate": invariance_rate,
        "method_conditioned_bias": by_method_err if by_method_err else None,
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
) -> dict[str, Any]:
    """Bias-corrected Judge rate estimate and propagated measurement-uncertainty CI (Rogan-Gladen adaptation)."""
    sensitivity = max(0.0, min(1.0, float(audit_true_positive_rate)))
    specificity = max(0.0, min(1.0, float(audit_true_negative_rate)))
    j_denom = sensitivity + specificity - 1.0
    if j_denom <= 0.05:
        return {
            "calibrated_estimate": None,
            "ci_low": None,
            "ci_high": None,
            "valid_calibration": False,
            "reason": "Judge sensitivity + specificity - 1 is too small for reliable inversion.",
        }
    p_obs = max(0.0, min(1.0, float(observed_positive_rate)))
    theta_hat = (p_obs + specificity - 1.0) / j_denom
    theta_clamped = max(0.0, min(1.0, theta_hat))

    var_obs = (p_obs * (1.0 - p_obs) / n_eval) if n_eval > 0 else 0.0
    var_sens = ((theta_clamped ** 2) * sensitivity * (1.0 - sensitivity) / n_audit_pos) if n_audit_pos > 0 else 0.0
    var_spec = (((1.0 - theta_clamped) ** 2) * specificity * (1.0 - specificity) / n_audit_neg) if n_audit_neg > 0 else 0.0
    se = math.sqrt((var_obs + var_sens + var_spec) / (j_denom ** 2))
    return {
        "calibrated_estimate": theta_clamped,
        "unclamped_estimate": theta_hat,
        "standard_error": se,
        "ci_low": max(0.0, theta_clamped - z_score * se),
        "ci_high": min(1.0, theta_clamped + z_score * se),
        "valid_calibration": True,
    }


__all__ = [
    "DELIVERABLE_TYPES",
    "EPISTEMIC_STATES",
    "FIVE_STATES",
    "FITNESS_STATES",
    "TargetSpec",
    "TargetVerdict",
    "compare_method_intervals",
    "compute_calibrated_rate_interval",
    "compute_evaluator_meta_metrics",
    "score_stage_outcomes",
]
