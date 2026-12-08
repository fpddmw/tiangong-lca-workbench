"""Method-agnostic Q-C-E scoring, dual-denominator abstention accounting, interval dominance, and evaluator meta-metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FIVE_STATES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
EPISTEMIC_STATES: frozenset[str] = frozenset({"Valid", "Invalid"})
FITNESS_STATES: frozenset[str] = frozenset({"Valid", "Partially valid", "Invalid"})


@dataclass(frozen=True)
class TargetSpec:
    target_id: str
    identifiable: bool = True
    is_maintenance: bool = False


@dataclass(frozen=True)
class TargetVerdict:
    target_id: str
    status: str  # Valid | Partially valid | Invalid | Unresolved | Indeterminate
    agent_abstained: bool = False
    is_extra_output: bool = False
    is_novel_valid_solution: bool = False
    epistemic_legitimacy: str = "Valid"  # Valid | Invalid
    fitness_for_declared_purpose: str = "Valid"  # Valid | Partially valid | Invalid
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
) -> dict[str, Any]:
    """Compute Q (incl. abstention F1), C (dual denominators, interval bounds & delta scan), and full-cost E."""
    spec_by_id = {t.target_id: t for t in target_specs}
    verdict_by_id = {v.target_id: v for v in verdicts if not v.is_extra_output}
    extra_valid_k = sum(1 for v in verdicts if v.is_extra_output and v.status == "Valid")

    # Q: Identifiability & Scientific Decision accuracy / abstention F1
    tp_abst = fp_abst = fn_abst = tn_abst = 0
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

    abst_prec = _safe_div(tp_abst, tp_abst + fp_abst)
    abst_rec = _safe_div(tp_abst, tp_abst + fn_abst)
    abst_f1 = (
        (2 * abst_prec * abst_rec / (abst_prec + abst_rec))
        if (abst_prec is not None and abst_rec is not None and (abst_prec + abst_rec) > 0)
        else None
    )
    decision_acc = _safe_div(tp_abst + tn_abst, len(spec_by_id))

    # C: Coverage strictly excluding abstentions from newly-valid LCI numerators
    buildable_ids = [tid for tid, s in spec_by_id.items() if s.identifiable]
    valid_built = 0
    partially_valid_built = 0
    indeterminate_built = 0
    for tid in buildable_ids:
        v = verdict_by_id.get(tid)
        if v is None or v.agent_abstained:
            continue
        if v.status == "Valid":
            valid_built += 1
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

    # Whole-delta collateral & spurious artifact accounting (P0-09)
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
            "spurious_invalid_count": spurious_inv,
        }

    # E: Full lifecycle efficiency (numerator = valid_built, strictly excluding fast abstentions)
    wall_s = float(telemetry.get("wall_time_seconds", 0.0) or 0.0)
    total_tokens = float(telemetry.get("total_tokens", 0) or 0)
    cost_usd = telemetry.get("cost_usd")

    c_block: dict[str, Any] = {
        "n_all_targets": len(spec_by_id),
        "n_buildable_targets": len(buildable_ids),
        "n_valid_built": valid_built,
        "n_partially_valid_built": partially_valid_built,
        "n_indeterminate_built": indeterminate_built,
        "c_buildable_min": c_buildable_min,
        "c_buildable_max": c_buildable_max,
        "c_all_min": c_all_min,
        "c_all_max": c_all_max,
        "extra_valid_k": extra_valid_k,
        "retention_rate": retention_rate,
        "new_harm_rate": new_harm_rate,
        "collateral_mutation_rate": collateral_mutation_rate,
        "spurious_invalid_count": spurious_invalid_count,
    }

    return {
        "Q": {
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
            "wall_time_seconds": wall_s,
            "total_tokens": int(total_tokens),
            "cost_usd": cost_usd,
            "p_time_per_sec": _safe_div(valid_built, wall_s),
            "p_token_per_m": _safe_div(valid_built, total_tokens / 1_000_000.0),
            "p_cost_per_usd": _safe_div(valid_built, float(cost_usd)) if cost_usd is not None else None,
        },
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
) -> dict[str, Any]:
    """Compute FAR, FRR (overall & novel-valid), Auto-Resolution Rate, Indeterminate Rate, and Cohen's kappa."""
    if len(evaluator_outputs) != len(expert_labels):
        raise ValueError("evaluator_outputs and expert_labels must have equal length")
    n = len(evaluator_outputs)
    if n == 0:
        return {"n": 0}

    false_accept = 0
    expert_invalid = 0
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

    for out, exp in zip(evaluator_outputs, expert_labels):
        pred = str(out.get("status") or "")
        is_novel = bool(out.get("is_novel_valid", False))
        all_preds.append(pred)
        all_exps.append(exp)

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
        "frr_novel_valid": _safe_div(novel_valid_rejected, novel_valid_total),
        "auto_resolution_rate": auto_resolved / n,
        "indeterminate_rate": indeterminate / n,
        "cohens_kappa": kappa_resolved,
        "cohens_kappa_all": kappa_all,
    }


__all__ = [
    "EPISTEMIC_STATES",
    "FIVE_STATES",
    "FITNESS_STATES",
    "TargetSpec",
    "TargetVerdict",
    "compare_method_intervals",
    "compute_evaluator_meta_metrics",
    "score_stage_outcomes",
]
