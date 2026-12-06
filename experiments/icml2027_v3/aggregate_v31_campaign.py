#!/usr/bin/env python3
"""Aggregate ICML 2027 v3.1 and v3.2 campaign outputs and readiness audits.

Outputs:
  - out/v3_formal/FINAL_EMPIRICAL_TABLES_V31.json
  - out/v3_formal/FINAL_EMPIRICAL_TABLES_V31.md

All statistical tests operate strictly on capsule/scenario-level independent units N
(never node counts). Reproducible bootstrap 95% CIs (B=10000, seed=2027) and exact
paired permutation / exact sign / Wilcoxon tests are computed without scipy.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import mean, median
from typing import Any, Callable

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "configs" / "experiments_v3.json"
FORMAL_DIR = ROOT / "out" / "v3_formal"
READINESS_DIR = ROOT / "out" / "v3_readiness"
OUT_JSON = FORMAL_DIR / "FINAL_EMPIRICAL_TABLES_V31.json"
OUT_MD = FORMAL_DIR / "FINAL_EMPIRICAL_TABLES_V31.md"

BOOT_B = 10000
BOOT_SEED = 2027

TRACK_A_PRIMARY_ORDER = ["B2", "B2+", "B3", "B3+", "B3 + Registry", "P4"]
TRACK_A_ABLATION_ORDER = [
    "P4_no_shared_gov",
    "P4_no_l1_review",
    "P4_no_l2_gate",
    "P4_nl_handoff",
    "P4_serial",
]
ALL_EXP1_A_ORDER = TRACK_A_PRIMARY_ORDER + TRACK_A_ABLATION_ORDER
COUPLED_CAPSULES = ["H1", "H2", "H3", "H4", "H7", "H8"]
ROUTINE_CAPSULES = ["H5", "H6"]
ALL_CAPSULES = ["H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8"]
COUPLED_4 = ["H2", "H4", "H7", "H8"]
EXTERNAL_ARMS = ("Ext_AI_Agents_LCA", "Ext_LCA_Skills", "Ext_LangGraph_Sqlite")
FAIR_GRAPH_REVISION = "fix17_supervisor_and_observed_recovery"
AGY_FAMILIES = ("AGY_Gemini", "AGY_Opus")

FAULT_6D_KEYS = [
    "Basis_Unit",
    "Physical_Balance",
    "Geography_Tech",
    "Provenance_Boundary",
    "Cancelling_Error_NetB",
    "Cycle_4D",
]

DIMENSIONS = {
    "D1": ("VSCR_sci", "Obligation_Adm", "Admissible", "Mass_Dimensional_Conservation_Rate",
           "Cancelling_Error_Rate", "Cancelling_Error_NetB", "Spectral_Radius_lt_1", "Cycle_4D_Full_Pass",
           "Leontief_Solvable", "Inventory_Slot_Recall", "Inventory_Slot_F1"),
    "D2": ("MAPE_pct", "Median_abs_RE", "Within_2x_Rate", "Max_Sys_RE", "Max_SubDemand_RE"),
    "D3": ("Provenance_Pass", "HFR", "Corrupt_Leak_Rate"),
    "D4": ("Extension_Pass", "Stage1_NonRegression"),
    "D5": ("H_maint", "Update_Recall", "Pin_Preservation", "Exact_Scope_Update_Pass",
           "Over_Update_Blast_Rate", "Dual_Version_Addressability"),
    "D6": ("Attempt_Cost_USD", "Total_Tokens", "Metered_Turns", "Build_Cost_Per_Qualified_Slot_USD"),
    "D7": ("SDR", "Duplicate_Factor"),
}

EXP2A_METHOD_ORDER = [
    "B2+",
    "B3+",
    "B3 + Registry",
    "B3 + Registry + Recovery",
    "P4_nl_handoff",
    "P4",
]
EXP2A_CATEGORY_ORDER = [
    "post_l1_review_handoff",
    "upstream_downstream_extension",
    "crash_after_write",
]
EXP2B_METHOD_ORDER = ["B3 + Registry + Recovery", "P4", "P4_serial"]
EXP4B_ARM_ORDER = [
    "M0_Frozen",
    "M1_Memory",
    "M2_Instruction",
    "Generic_Repair",
    "M3_Maintainer",
]


def load_json(path: pathlib.Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def to_float_list(vals: list[Any]) -> list[float]:
    return [num for v in vals if (num := finite(int(v) if isinstance(v, bool) else v)) is not None]


def bootstrap_ci(
    vals: list[float],
    n_boot: int = BOOT_B,
    seed: int = BOOT_SEED,
) -> dict[str, Any]:
    vals = to_float_list(vals)
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "ci95_low": None, "ci95_high": None}
    scale = max(abs(v) for v in vals)
    scale = scale if scale > 1e140 else 1.0
    arr = np.asarray(vals, dtype=float) / scale
    avg = float(np.mean(arr)) * scale
    sd = finite(float(np.std(arr, ddof=1)) * scale) if n > 1 else 0.0
    if n == 1:
        return {"n": 1, "mean": avg, "sd": 0.0, "ci95_low": avg, "ci95_high": avg}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    boots = arr[idx].mean(axis=1)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return {
        "n": n,
        "mean": avg,
        "sd": sd,
        "ci95_low": float(lo) * scale,
        "ci95_high": float(hi) * scale,
    }


def exact_sign_test_p(diffs: list[float]) -> float | None:
    nz = [d for d in to_float_list(diffs) if abs(d) > 1e-12]
    m = len(nz)
    if m == 0:
        return 1.0
    pos = sum(1 for d in nz if d > 0)
    k = min(pos, m - pos)
    tail = sum(math.comb(m, i) for i in range(k + 1)) * (0.5 ** m)
    return min(1.0, 2.0 * tail)


def exact_paired_perm_p(
    diffs: list[float],
    seed: int = BOOT_SEED,
    mc_perms: int = 50000,
) -> tuple[float | None, str]:
    nz = [d for d in to_float_list(diffs) if abs(d) > 1e-12]
    m = len(nz)
    if m == 0:
        return 1.0, "exact_zero_diff"
    scale = max(abs(d) for d in nz)
    if scale > 1e140:
        nz = [d / scale for d in nz]
    obs = abs(sum(nz))
    if m <= 16:
        arr = np.asarray(nz, dtype=float)
        # Exact enumeration of 2^m sign flips
        exceed = 0
        total = 1 << m
        for mask in range(total):
            s = 0.0
            for j in range(m):
                s += arr[j] if ((mask >> j) & 1) else -arr[j]
            if abs(s) >= obs - 1e-12:
                exceed += 1
        return exceed / total, f"exact_sign_flip_2^{m}"
    rng = np.random.default_rng(seed)
    arr = np.asarray(nz, dtype=float)
    signs = rng.choice([-1.0, 1.0], size=(mc_perms, m))
    abs_sums = np.abs(np.sum(signs * arr, axis=1))
    p = float((np.sum(abs_sums >= obs - 1e-12) + 1) / (mc_perms + 1))
    return p, f"mc_sign_flip_{mc_perms}"


def paired_wilcoxon_p(
    diffs: list[float],
    seed: int = BOOT_SEED,
    mc_perms: int = 50000,
) -> float | None:
    nz = [d for d in to_float_list(diffs) if abs(d) > 1e-12]
    m = len(nz)
    if m == 0:
        return 1.0
    abs_vals = sorted((abs(v), idx) for idx, v in enumerate(nz))
    ranks = [0.0] * m
    i = 0
    while i < m:
        j = i
        while j + 1 < m and abs(abs_vals[j + 1][0] - abs_vals[i][0]) <= 1e-12:
            j += 1
        avg_rank = 0.5 * ((i + 1) + (j + 1))
        for k in range(i, j + 1):
            ranks[abs_vals[k][1]] = avg_rank
        i = j + 1
    signed_ranks = [ranks[idx] if nz[idx] > 0 else -ranks[idx] for idx in range(m)]
    return exact_paired_perm_p(signed_ranks, seed=seed, mc_perms=mc_perms)[0]


def paired_stats(
    x_by_key: dict[Any, Any],
    y_by_key: dict[Any, Any],
    keys: list[Any],
    seed: int = BOOT_SEED,
) -> dict[str, Any]:
    paired_x: list[float] = []
    paired_y: list[float] = []
    diffs: list[float] = []
    used_keys: list[Any] = []
    for k in dict.fromkeys(keys):
        x = to_float_list([x_by_key.get(k)])
        y = to_float_list([y_by_key.get(k)])
        if not x or not y or not math.isfinite(x[0] - y[0]):
            continue
        xf, yf = x[0], y[0]
        paired_x.append(xf)
        paired_y.append(yf)
        diffs.append(xf - yf)
        used_keys.append(k)
    n = len(diffs)
    if n == 0:
        return {"n": 0}
    ci_diff = bootstrap_ci(diffs, seed=seed)
    p_perm, perm_method = exact_paired_perm_p(diffs, seed=seed)
    p_sign = exact_sign_test_p(diffs)
    p_wilcoxon = paired_wilcoxon_p(diffs, seed=seed)
    return {
        "n": n,
        "keys": [str(k) for k in used_keys],
        "mean_x": mean(paired_x),
        "mean_y": mean(paired_y),
        "diff_mean": ci_diff["mean"],
        "diff_sd": ci_diff["sd"],
        "diff_ci95_low": ci_diff["ci95_low"],
        "diff_ci95_high": ci_diff["ci95_high"],
        "pos_count": sum(1 for d in diffs if d > 1e-12),
        "neg_count": sum(1 for d in diffs if d < -1e-12),
        "tie_count": sum(1 for d in diffs if abs(d) <= 1e-12),
        "p_perm_two_sided": p_perm,
        "perm_method": perm_method,
        "p_wilcoxon_two_sided": p_wilcoxon,
        "p_sign_two_sided": p_sign,
    }


def fmt_mean_ci(stat: dict[str, Any], digits: int = 3, prefix: str = "") -> str:
    if not stat or stat.get("mean") is None:
        return "N/A"
    m = stat["mean"]
    lo = stat["ci95_low"]
    hi = stat["ci95_high"]
    return f"{prefix}{m:.{digits}f} [{prefix}{lo:.{digits}f}, {prefix}{hi:.{digits}f}]"


def fmt_p(p: float | None) -> str:
    if p is None:
        return "N/A"
    if p < 0.001:
        return f"{p:.4f}"
    return f"{p:.3f}"


def _attempt_cost(row: dict[str, Any]) -> float | None:
    if row.get("attempt_cost_usd") is not None:
        return float(row["attempt_cost_usd"])
    if row.get("cost_usd") is not None:
        return float(row["cost_usd"])
    return None


def _retry_ledger(rows: list[dict[str, Any]], exp_name: str, key_fn: Callable[[dict[str, Any]], str]) -> dict[str, Any]:
    status_counts: dict[str, int] = defaultdict(int)
    rows_with_prior: list[dict[str, Any]] = []
    deferred_rows: list[dict[str, Any]] = []
    total_prior_attempts = 0
    prior_status_counts: dict[str, int] = defaultdict(int)
    known_prior_cost_usd = 0.0
    unmetered_prior_attempts = 0
    completed_attempt_cost_usd = 0.0
    completed_costed_rows = 0

    for r in rows:
        st = r.get("status") or "unknown"
        status_counts[st] += 1
        ac = _attempt_cost(r)
        if st == "completed" and ac is not None:
            completed_attempt_cost_usd += ac
            completed_costed_rows += 1
        priors = r.get("prior_attempts") or []
        if priors:
            total_prior_attempts += len(priors)
            p_reasons = []
            p_cost = 0.0
            for p in priors:
                pst = p.get("status") or "unknown"
                prior_status_counts[pst] += 1
                if p.get("cost_usd") is not None:
                    c = float(p["cost_usd"])
                    known_prior_cost_usd += c
                    p_cost += c
                else:
                    unmetered_prior_attempts += 1
                err = (p.get("error") or "").strip()
                if err:
                    p_reasons.append(f"{pst}: {err[:90]}")
                else:
                    p_reasons.append(pst)
            rows_with_prior.append({
                "key": key_fn(r),
                "final_status": st,
                "prior_count": len(priors),
                "known_prior_cost_usd": round(p_cost, 6),
                "prior_summaries": p_reasons,
            })
        if st != "completed":
            deferred_rows.append({
                "key": key_fn(r),
                "status": st,
                "prior_count": len(priors),
                "error": (r.get("error") or "")[:160],
            })

    return {
        "experiment": exp_name,
        "total_cells": len(rows),
        "status_counts": dict(status_counts),
        "completed_attempt_cost_usd": round(completed_attempt_cost_usd, 6),
        "completed_costed_rows": completed_costed_rows,
        "cells_with_prior_attempts": len(rows_with_prior),
        "total_prior_attempts": total_prior_attempts,
        "prior_status_counts": dict(prior_status_counts),
        "known_prior_retry_cost_usd": round(known_prior_cost_usd, 6),
        "unmetered_prior_attempts": unmetered_prior_attempts,
        "retried_cells": rows_with_prior,
        "non_completed_cells": deferred_rows,
    }


def campaign_rows(name):
    """Prefer the latest per-cell receipt to an index that may predate a retry."""
    directory = FORMAL_DIR / name
    files = sorted(directory.glob("*/result.json"))
    if files:
        return [load_json(path) for path in files]
    index = directory / "campaign_index.json"
    return load_json(index).get("results", []) if index.is_file() else []


def finite(value, *, nonnegative=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        num = float(value)
    except OverflowError:
        return None
    return num if math.isfinite(num) and (not nonnegative or num >= 0) else None


def rate_of_flags(flags):
    if isinstance(flags, dict) and flags and all(type(v) is bool for v in flags.values()):
        return sum(flags.values()) / len(flags)
    return None


def flag(value):
    return value if type(value) is bool else None


def object_fields(value):
    return value if isinstance(value, dict) else {}


def count(value):
    return value if type(value) is int and finite(value, nonnegative=True) is not None else None


def reported_rate(metrics, key, flags):
    return finite(metrics[key], nonnegative=True) if key in metrics else rate_of_flags(metrics.get(flags))


def unit_metrics(build, update, reference=None, *, reuse=None):
    """Derive an independent capsule's scores from frozen receipts and reference inventories."""
    reuse = object_fields(reuse)
    errors = build.get("demand_errors")
    values = [finite(v, nonnegative=True) for v in errors.values()] if isinstance(errors, dict) else []
    # Max_Sys_RE is one demand's worst stabilized channel error, not a sample of channel errors.
    valid = [v for v in values if v is not None]
    observed = object_fields(build.get("observed"))
    pairs = []
    for demand, expected_channels in (reference or {}).items():
        channels = observed.get(demand, {})
        if not isinstance(channels, dict):
            continue
        for channel, expected in expected_channels.items():
            actual, truth = finite(channels.get(channel)), finite(expected)
            if actual is not None and truth is not None and truth != 0:
                ratio = actual / truth
                if math.isfinite(ratio):
                    pairs.append((ratio, truth))
    absolute = [error for ratio, _ in pairs if math.isfinite(error := abs(ratio - 1))]
    multiplicative = [ratio for ratio, truth in pairs if truth > 0]

    recall = rate_of_flags(build.get("slots"))
    role_recall = finite(build.get("Obligation_Adm"), nonnegative=True)
    slot_counts = build.get("inventory_slot_counts")
    f1 = None
    if isinstance(slot_counts, dict):
        tp, fp, fn = (slot_counts.get(k) for k in ("tp", "fp", "fn"))
        if all(type(c) is int and c >= 0 for c in (tp, fp, fn)) and 2 * tp + fp + fn:
            f1 = 2 * tp / (2 * tp + fp + fn)
    reported_faults = object_fields(build.get("Fault_Vector_6D"))
    faults = {k: count(reported_faults.get(k)) for k in FAULT_6D_KEYS}
    missing_diagnostics = bool(build.get("error"))
    unit, balance, cancelled = (faults.get(key) for key in ("Basis_Unit", "Physical_Balance", "Cancelling_Error_NetB"))
    if missing_diagnostics:
        conservation = cancelling = None
    else:
        conservation = (float(unit == balance == 0)
                        if all(type(v) is int and v >= 0 for v in (unit, balance)) else None)
        cancelling = float(cancelled > 0) if cancelled is not None and (valid or cancelled > 0) else None

    cycle = object_fields(build.get("cycle"))
    acyclic = cycle.get("components") == []
    cycle_checks = [flag(cycle.get(k)) for k in ("mathematical", "conditioning", "physical", "boundary")]
    cycle_pass = True if acyclic else (
        False if False in cycle_checks else True if all(v is True for v in cycle_checks) else None
    )
    rho = finite(cycle.get("spectral_radius"), nonnegative=True)
    if rho is None and acyclic:
        rho = 0.0
    solvable = build.get("global_leontief_solvable")
    if type(solvable) is not bool:
        if cycle.get("mathematical") is False:
            solvable = False
        elif observed or build.get("admissible") is True:
            solvable = True
        else:
            solvable = None
    update_recall = reported_rate(update, "Update_Recall", "active")
    pin_pres = reported_rate(update, "Pin_Preservation", "pins")
    diag = object_fields(build.get("diagnostics"))
    return {
        "MAPE_pct": finite(100 * mean(absolute), nonnegative=True) if absolute else None,
        "Median_abs_RE": finite(median(absolute)) if absolute else None,
        "Within_2x_Rate": mean(0.5 < ratio < 2 for ratio in multiplicative) if multiplicative else None,
        "Stabilized_Demand_Mean_RE": mean(valid) if valid else None,
        "Stabilized_Demand_Median_abs_RE": finite(median(valid)) if valid else None,
        "Max_Sys_RE": finite(build.get("Max_Sys_RE"), nonnegative=True),
        "Max_SubDemand_RE": finite(build.get("Max_SubDemand_RE"), nonnegative=True),
        "Inventory_Slot_Recall": recall,
        "Inventory_Role_Obligation_Adm": role_recall,
        "Obligation_Adm": role_recall,
        "Inventory_Slot_F1": f1,
        "Mass_Dimensional_Conservation_Rate": conservation,
        "Cancelling_Error_Rate": cancelling,
        "Cancelling_Error_NetB": cancelled,
        "Fault_Vector_6D": faults,
        "Spectral_Radius_lt_1": float(rho < 1) if rho is not None else None,
        "Cycle_4D_Full_Pass": cycle_pass,
        "Leontief_Solvable": float(solvable) if solvable is not None else None,
        "Admissible": float(build["admissible"]) if type(build.get("admissible")) is bool else None,
        "Provenance_Pass": finite(build.get("Provenance_Pass"), nonnegative=True),
        "HFR": finite(build.get("HFR"), nonnegative=True),
        "Corrupt_Leak_Rate": finite(build.get("Corrupt_Leak_Rate"), nonnegative=True),
        "Extension_Pass": flag(reuse.get("Extension_Pass")),
        "Stage1_NonRegression": reuse.get("Stage1_NonRegression") if type(reuse.get("Stage1_NonRegression")) is bool else finite(reuse.get("Stage1_NonRegression"), nonnegative=True),
        "H_maint": finite(update.get("H_maint"), nonnegative=True),
        "Update_Recall": update_recall,
        "Pin_Preservation": pin_pres,
        "Exact_Scope_Update_Pass": flag(update.get("Exact_Scope_Update_Pass")),
        "Over_Update_Blast_Rate": finite(update.get("Over_Update_Blast_Rate"), nonnegative=True),
        "Dual_Version_Addressability": flag(update.get("Dual_Version_Addressability")),
        "Fail_to_Pass": update_recall,
        "Pass_to_Pass": pin_pres,
        "SDR": finite(diag.get("SDR"), nonnegative=True),
        "Duplicate_Factor": finite(diag.get("Duplicate_Factor"), nonnegative=True),
        "VSCR_sci": finite(build.get("VSCR_sci"), nonnegative=True),
    }


def meter_session(session):
    traces = [trace for trace in session.get("agy_traces", []) if isinstance(trace, dict)]
    turns = count(session.get("usage_observed_turns"))
    if turns is None and traces:
        trace_turns = [count(t.get("usage_observed_turns")) for t in traces]
        turns = sum(trace_turns) if None not in trace_turns else None
    if turns is None:
        events = [event for event in session.get("turns", []) if isinstance(event, dict)]
        observed = [flag(event.get("usage_observed")) for event in events]
        if observed and None not in observed:
            turns = sum(observed)
    complete = flag(session.get("metering_complete"))
    if turns is None and complete is True:
        turns = count(session.get("turn_count"))

    tokens = object_fields(session.get("tokens"))
    total = count(tokens.get("total_tokens"))
    if total is None:
        inp, out = count(tokens.get("input_tokens")), count(tokens.get("output_tokens"))
        if inp is not None and out is not None:
            total = inp + out
    if not turns and not complete and total == 0:
        total = None
    subagent_verified = flag(session.get("subagent_metering_verified"))
    delegations = 0
    if traces:
        delegating = [t for t in traces if (count(t.get("subagent_invocations")) or 0) > 0]
        delegations = sum(t["subagent_invocations"] for t in delegating)
        if delegating:
            subagent_verified = all(t.get("all_children_usage_observed") is True and
                                    t.get("transcript_isolation_audit") == "passed" for t in delegating)
    return total, turns, complete, subagent_verified, delegations


def cell_metrics(row, reference=None):
    phases = object_fields(row.get("phases"))
    build, reuse, update = (object_fields(phases.get(k)) for k in ("build", "reuse", "update"))
    b, r, u = (object_fields(x.get("metrics")) for x in (build, reuse, update))
    panel = unit_metrics(b, u, reference, reuse=r)
    metering = [meter_session(s) for phase in (build, reuse, update) for s in phase.get("sessions", [])
                if isinstance(s, dict)]
    totals, turns, coverage, subagents, calls = zip(*metering) if metering else ((), (), (), (), ())
    complete = (False if False in coverage else True if coverage and all(coverage) else None)
    verified = [state for state in subagents if state is not None]
    billable = row.get("billing_mode") == "metered_api"
    slots = b.get("slots")
    qualified = sum(slots.values()) if rate_of_flags(slots) is not None else None
    build_cost = finite(build.get("cost_usd"), nonnegative=True) if billable else None
    panel.update(
        Attempt_Cost_USD=finite(row.get("attempt_cost_usd"), nonnegative=True) if billable else None,
        Total_Tokens=count(sum(n for n in totals if n is not None)) if any(n is not None for n in totals) else None,
        Metered_Turns=count(sum(n for n in turns if n is not None)) if any(n is not None for n in turns) else None,
        Build_Cost_Per_Qualified_Slot_USD=build_cost / qualified if qualified and build_cost is not None else None,
        Metering_Complete=complete,
        Subagent_Metering_Verified=all(verified) if verified else None,
        Subagent_Invocations=sum(calls) if row.get("billing_mode") == "platform_subscription_agy" and metering else None,
    )
    return panel


def capsule_reference(cfg, capsule):
    from evaluate_capsule_v2 import reference_values

    contract = load_json(ROOT / cfg["suites"]["heldout"]["root"] / capsule / "private/v2_contract.json")
    baseline = reference_values(contract["roles"], contract["demands"], contract)
    return {name: dict(zip(contract["channels"], totals)) for name, totals in baseline.items()}


def expected_phased_groups(cfg):
    exp1 = cfg["experiments"]["exp1"]
    exp3 = cfg["experiments"]["exp3"]

    def units(capsules, seeds=(1,)):
        return [f"{capsule}:{seed}" for capsule in capsules for seed in seeds]

    return {
        "exp1": {
            f"{exp1['family']}::{method}::{track}": units(capsules, exp1[f"{kind}_seeds"])
            for kind, tracks in (
                ("primary", {"A": exp1["primary_capsules"], "DB_Split": exp1["primary_track_b_capsules"]}),
                ("ablation", dict.fromkeys(exp1["ablation_tracks"], exp1["ablation_capsules"])),
            )
            for method in exp1[f"{kind}_methods"] for track, capsules in tracks.items()
        },
        "exp3": {
            f"{group['family']}::{method}::{track}": units(group["capsules"])
            for group in (*exp3["model_matrix"], *exp3["native_baselines"])
            for method in ([group["method"]] if "method" in group else exp3["harness_methods"])
            for track in group["tracks"]
        },
        "exp1_external": {f"Codex::{name}::A": units(ALL_CAPSULES) for name in EXTERNAL_ARMS},
        "exp3_agy_tiered": {
            **{f"{family}::{name}::A": units(COUPLED_4) for family in AGY_FAMILIES
               for name in (f"Native_{family}", "B2+", "P4")},
            "Codex::P4_Tiered::A": units(COUPLED_CAPSULES),
        },
    }


def summarize_panel(per_unit):
    by_capsule = defaultdict(list)
    for unit, row in per_unit.items():
        by_capsule[unit.split(":", 1)[0]].append(row)
    metrics = {}
    for key in cell_metrics({}):
        if key != "Fault_Vector_6D":
            samples = [to_float_list([row.get(key) for row in rows]) for rows in by_capsule.values()]
            metrics[key] = bootstrap_ci([mean(values) for values in samples if values])
    faults = {}
    for key in FAULT_6D_KEYS:
        observed = [v["Fault_Vector_6D"][key] for v in per_unit.values() if v["Fault_Vector_6D"][key] is not None]
        faults[key] = {"sum": sum(observed) if observed else None, "n": len(observed)}
    return metrics, faults


def unit_status(row):
    error = row.get("error")
    error = error.lower() if isinstance(error, str) else ""
    if row["status"] == "failed":
        if "unaccounted_subagent_call" in error:
            return "delegation_audit_failed"
        if "model readback mismatch" in error and "observed=[]" in error:
            return "no_model_readback"
        if any(message in error for message in ("zero turns", "quota", "rate-limit", "http 429")):
            return "zero_turn_or_quota"
    return None


def v32_alignment(cfg):
    expected = expected_phased_groups(cfg)
    references = {}
    groups = {}
    for experiment, expected_groups in expected.items():
        rows_by_key = defaultdict(dict)
        for row in campaign_rows(experiment):
            if (experiment == "exp1_external" and row["method"] == "Ext_LangGraph_Sqlite"
                    and row["status"] == "completed"
                    and object_fields(row.get("provenance")).get("graph_revision") != FAIR_GRAPH_REVISION):
                row = dict(row, status="stale_protocol")
            group = f"{row['family']}::{row['method']}::{row['track']}"
            unit = f"{row['capsule']}:{row.get('seed', 1)}"
            if unit in rows_by_key[group]:
                raise ValueError(f"Duplicate {experiment} receipt for {group} {unit}")
            rows_by_key[group][unit] = row
        summaries = {}
        for key in sorted(rows_by_key.keys() | expected_groups.keys()):
            rows = rows_by_key[key]
            per_unit = {}
            for unit, row in rows.items():
                if row["status"] != "completed":
                    continue
                capsule = row["capsule"]
                if capsule not in references:
                    references[capsule] = capsule_reference(cfg, capsule)
                per_unit[unit] = cell_metrics(row, references[capsule])
            planned = expected_groups.get(key, list(rows))
            statuses = {unit: rows.get(unit, {}).get("status", "missing") for unit in planned}
            metrics, faults = summarize_panel(per_unit)
            summaries[key] = {
                "expected": len(planned), "expected_units": planned,
                "observed": len(rows), "statuses": dict(Counter(statuses.values())), "per_unit": per_unit,
                "unit_statuses": statuses, "failure_reasons": {unit: reason for unit, row in rows.items()
                                                              if (reason := unit_status(row)) is not None},
                "metrics": metrics, "Fault_Vector_6D": faults,
            }
        groups[experiment] = summaries

    exp2b_rows = campaign_rows("exp2b")
    scaling = {}
    for method in sorted({r["method"] for r in exp2b_rows}):
        matched = [r for r in exp2b_rows if r["method"] == method]
        observed = [r["metrics"].get("global_leontief_solvable") for r in matched
                    if r["status"] == "completed" and isinstance(r.get("metrics"), dict)]
        scaling[method] = {"statuses": dict(Counter(r["status"] for r in matched)),
                           "global_leontief_solvable": bootstrap_ci([float(x) for x in observed if type(x) is bool])}

    paired = {}
    for experiment, base_exp in (("exp1_external", "exp1"), ("exp3_agy_tiered", "exp3")):
        baseline = groups[base_exp].get("Codex::P4::A", {}).get("per_unit", {})
        for group, summary in groups[experiment].items():
            current = summary["per_unit"]
            paired[f"{experiment}::{group}"] = {
                key: paired_stats({unit: row[key] for unit, row in current.items()},
                                  {unit: row[key] for unit, row in baseline.items()},
                                  sorted(current.keys() & baseline.keys()))
                for key in ("VSCR_sci", "Inventory_Slot_Recall", "Fail_to_Pass", "Pass_to_Pass")
            }

    def completed_map(rows, metric, *, crash_only=False):
        return {r["scenario_id"]: r.get("metrics", {}).get(metric) for r in rows if r["status"] == "completed"
                and (not crash_only or r["category"] == "crash_after_write")}

    external = campaign_rows("exp2a_external")
    p4 = [r for r in campaign_rows("exp2a") if r["method"] == "P4"]
    transfer = {}
    for name in ("Session_Transfer_Pass", "Commit_Reconciliation_Pass", "Fail_Closed_Pass", "Duplicate_Creation"):
        transfer[name] = {}
        for label in ("all", "crash"):
            x = completed_map(external, name, crash_only=label == "crash")
            y = completed_map(p4, name, crash_only=label == "crash")
            transfer[name][label] = {"v32": bootstrap_ci([float(v) for v in x.values() if type(v) is bool]),
                                      "v31_p4": bootstrap_ci([float(v) for v in y.values() if type(v) is bool]),
                                      "paired": paired_stats(x, y, sorted(x.keys() & y.keys()))}

    archive = campaign_rows("exp4b_m3_v31_archive")
    active = [r for r in campaign_rows("exp4b") if r["arm"] == "M3_Maintainer"
              and r.get("maintainer_protocol") == "v3.2"]
    evolution = {"v31_statuses": dict(Counter(r["status"] for r in archive)),
                 "v32_statuses": dict(Counter(r["status"] for r in active)), "expected": 6, "metrics": {}}
    for round_name in ("round_1", "round_2"):
        for check in ("hidden_eval", "round1_retention_eval", "round2_adaptation_eval"):
            def per_family(rows):
                return {row["family_id"]: row.get("rounds", {}).get(round_name, {}).get(check, {}).get("overall_pass")
                        for row in rows if row["status"] == "completed"}
            x, y = per_family(active), per_family(archive)
            evolution["metrics"][f"{round_name}.{check}"] = {
                "v32": bootstrap_ci([float(v) for v in x.values() if type(v) is bool]),
                "v31": bootstrap_ci([float(v) for v in y.values() if type(v) is bool]),
                "paired": paired_stats(x, y, sorted(x.keys() & y.keys())),
            }
    return {"capsule_groups": groups, "paired_vs_v31_codex_p4": paired, "exp2b": scaling,
            "exp2a_external": {"expected": 24, "observed": len(external),
                               "statuses": dict(Counter(r["status"] for r in external)), "metrics": transfer},
            "m3_maintainer": evolution}


def aggregate_exp1() -> dict[str, Any]:
    rows = campaign_rows("exp1")

    track_a = [r for r in rows if r["track"] == "A" and r["status"] == "completed"]
    track_db = [r for r in rows if r["track"] == "DB_Split" and r["status"] == "completed"]

    def summarize_track_a_method(method: str, capsule_filter: list[str] | None = None) -> dict[str, Any]:
        sub = [
            r for r in track_a
            if r["method"] == method and (capsule_filter is None or r["capsule"] in capsule_filter)
        ]
        # Build slot throughput & cost per qualified slot
        qual_build_slots = 0
        total_build_slots = 0
        total_build_wall_s = 0.0
        total_build_cost = 0.0
        total_cost = 0.0
        total_wall_s = 0.0
        qual_capsules_build = 0

        vscr_list: list[float] = []
        obl_list: list[float] = []
        adm_list: list[float] = []
        ext_list: list[float] = []
        reuse_pass_list: list[float] = []
        upd_exact_list: list[float] = []
        upd_recall_list: list[float] = []
        upd_over_blast_list: list[float] = []
        pin_pres_list: list[float] = []
        hmaint_list: list[float] = []
        cost_list: list[float] = []
        wall_list: list[float] = []
        fault_sums = {k: 0 for k in FAULT_6D_KEYS}
        per_cap: dict[str, dict[str, Any]] = {}

        for r in sub:
            cap = r["capsule"]
            b = r["phases"]["build"]["metrics"]
            re_m = r["phases"]["reuse"]["metrics"]
            up_m = r["phases"]["update"]["metrics"]

            slots = b.get("slots") or {}
            n_slots = len(slots)
            n_qual = sum(1 for v in slots.values() if v is True)
            total_build_slots += n_slots
            qual_build_slots += n_qual
            b_wall = float(r["phases"]["build"].get("wall_time_seconds") or 0.0)
            b_cost = float(r["phases"]["build"].get("cost_usd") or 0.0)
            total_build_wall_s += b_wall
            total_build_cost += b_cost

            c = _attempt_cost(r)
            w = float(r.get("total_wall_seconds") or 0.0)
            if c is not None:
                cost_list.append(c)
                total_cost += c
            wall_list.append(w)
            total_wall_s += w

            vscr = b.get("VSCR_sci")
            obl = b.get("Obligation_Adm")
            adm = b.get("admissible")
            ext = re_m.get("Extension_Pass")
            rp = re_m.get("Reuse_Pass")
            upd_ex = up_m.get("Exact_Scope_Update_Pass")
            upd_rec = up_m.get("Update_Recall")
            upd_ov = up_m.get("Over_Update_Blast_Rate")
            pin_p = up_m.get("Pin_Preservation")
            hm = up_m.get("H_maint")

            if adm is True:
                qual_capsules_build += 1

            if vscr is not None:
                vscr_list.append(float(vscr))
            if obl is not None:
                obl_list.append(float(obl))
            if adm is not None:
                adm_list.append(1.0 if adm else 0.0)
            if ext is not None:
                ext_list.append(1.0 if ext else 0.0)
            if rp is not None:
                reuse_pass_list.append(1.0 if rp else 0.0)
            if upd_ex is not None:
                upd_exact_list.append(1.0 if upd_ex else 0.0)
            if upd_rec is not None:
                upd_recall_list.append(float(upd_rec))
            if upd_ov is not None:
                upd_over_blast_list.append(float(upd_ov))
            if pin_p is not None:
                pin_pres_list.append(float(pin_p))
            if hm is not None:
                hmaint_list.append(float(hm))

            fv = b.get("Fault_Vector_6D") or {}
            for fk in FAULT_6D_KEYS:
                fault_sums[fk] += int(fv.get(fk, 0) or 0)

            per_cap[cap] = {
                "VSCR_sci": float(vscr) if vscr is not None else None,
                "Obligation_Adm": float(obl) if obl is not None else None,
                "admissible": (1.0 if adm else 0.0) if adm is not None else None,
                "Extension_Pass": (1.0 if ext else 0.0) if ext is not None else None,
                "Exact_Scope_Update_Pass": (1.0 if upd_ex else 0.0) if upd_ex is not None else None,
                "Update_Recall": float(upd_rec) if upd_rec is not None else None,
                "cost_usd": c,
                "wall_seconds": w,
            }

        build_tput_slots_hr = (
            (qual_build_slots / (total_build_wall_s / 3600.0))
            if total_build_wall_s > 0
            else None
        )
        cost_per_qual_slot_build = (
            (total_build_cost / qual_build_slots) if qual_build_slots > 0 else None
        )
        cost_per_qual_capsule_build = (
            (total_cost / qual_capsules_build) if qual_capsules_build > 0 else None
        )

        return {
            "method": method,
            "n_capsules": len(sub),
            "build_vscr_sci": bootstrap_ci(vscr_list),
            "build_obligation_adm": bootstrap_ci(obl_list),
            "build_admissible_rate": bootstrap_ci(adm_list),
            "reuse_extension_pass": bootstrap_ci(ext_list),
            "reuse_pass": bootstrap_ci(reuse_pass_list),
            "update_exact_scope_pass": bootstrap_ci(upd_exact_list),
            "update_recall": bootstrap_ci(upd_recall_list),
            "update_over_blast_rate": bootstrap_ci(upd_over_blast_list),
            "pin_preservation": bootstrap_ci(pin_pres_list),
            "h_maint": bootstrap_ci(hmaint_list),
            "attempt_cost_usd": bootstrap_ci(cost_list),
            "total_wall_seconds": bootstrap_ci(wall_list),
            "qual_build_slots": qual_build_slots,
            "total_build_slots": total_build_slots,
            "build_qualified_throughput_slots_per_hr": build_tput_slots_hr,
            "build_cost_per_qualified_slot_usd": cost_per_qual_slot_build,
            "total_cost_per_build_qualified_capsule_usd": cost_per_qual_capsule_build,
            "fault_vector_6d_sums": fault_sums,
            "fault_vector_6d_total": sum(fault_sums.values()),
            "per_capsule": per_cap,
        }

    primary_all8 = {m: summarize_track_a_method(m, ALL_CAPSULES) for m in TRACK_A_PRIMARY_ORDER}
    coupled6_all = {m: summarize_track_a_method(m, COUPLED_CAPSULES) for m in ALL_EXP1_A_ORDER}
    routine2_primary = {m: summarize_track_a_method(m, ROUTINE_CAPSULES) for m in TRACK_A_PRIMARY_ORDER}

    # Paired statistical tests: P4 vs comparators on N=8 (primary) and N=6 (coupled/ablations)
    paired_vs_p4_n8: dict[str, Any] = {}
    p4_8 = primary_all8["P4"]["per_capsule"]
    for comp in ["B2", "B2+", "B3", "B3+", "B3 + Registry"]:
        c8 = primary_all8[comp]["per_capsule"]
        paired_vs_p4_n8[comp] = {}
        for metric_k, keys in [
            ("VSCR_sci", ALL_CAPSULES),
            ("Obligation_Adm", ALL_CAPSULES),
            ("admissible", ALL_CAPSULES),
            ("Extension_Pass", ALL_CAPSULES),
            ("Exact_Scope_Update_Pass", COUPLED_CAPSULES),
            ("Update_Recall", ALL_CAPSULES),
            ("cost_usd", ALL_CAPSULES),
        ]:
            paired_vs_p4_n8[comp][metric_k] = paired_stats(
                {c: p4_8.get(c, {}).get(metric_k) for c in keys},
                {c: c8.get(c, {}).get(metric_k) for c in keys},
                keys,
            )

    paired_vs_p4_coupled6: dict[str, Any] = {}
    p4_6 = coupled6_all["P4"]["per_capsule"]
    for comp in [m for m in ALL_EXP1_A_ORDER if m != "P4"]:
        c6 = coupled6_all[comp]["per_capsule"]
        paired_vs_p4_coupled6[comp] = {}
        for metric_k in [
            "VSCR_sci",
            "Obligation_Adm",
            "admissible",
            "Extension_Pass",
            "Exact_Scope_Update_Pass",
            "Update_Recall",
            "cost_usd",
        ]:
            paired_vs_p4_coupled6[comp][metric_k] = paired_stats(
                {c: p4_6.get(c, {}).get(metric_k) for c in COUPLED_CAPSULES},
                {c: c6.get(c, {}).get(metric_k) for c in COUPLED_CAPSULES},
                COUPLED_CAPSULES,
            )

    # DB_Split summary
    db_methods = ALL_EXP1_A_ORDER
    db_summary: dict[str, Any] = {}
    for m in db_methods:
        sub = [r for r in track_db if r["method"] == m]
        updates = [r["phases"]["update"]["metrics"] for r in sub]
        ex, hm, pp, ov, ur = ([u.get(metric) for u in updates] for metric in (
            "Exact_Scope_Update_Pass", "H_maint", "Pin_Preservation", "Over_Update_Blast_Rate", "Update_Recall"
        ))
        cs = to_float_list([_attempt_cost(r) for r in sub])
        ws = [float(r.get("total_wall_seconds") or 0.0) for r in sub]
        failed_caps = [r["capsule"] for r, u in zip(sub, updates) if u.get("Exact_Scope_Update_Pass") is False]
        db_summary[m] = {
            "n_capsules": len(sub),
            "exact_scope_update_pass": bootstrap_ci(ex),
            "h_maint": bootstrap_ci(hm),
            "pin_preservation": bootstrap_ci(pp),
            "over_update_blast_rate": bootstrap_ci(ov),
            "update_recall": bootstrap_ci(ur),
            "attempt_cost_usd": bootstrap_ci(cs),
            "wall_seconds": bootstrap_ci(ws),
            "failed_capsules": failed_caps,
        }

    return {
        "total_runs": len(rows),
        "retry_ledger": _retry_ledger(rows, "exp1", lambda r: f"{r['capsule']}__{r['method']}__{r['track']}"),
        "track_a_primary_n8": primary_all8,
        "track_a_coupled_n6": coupled6_all,
        "track_a_routine_n2": routine2_primary,
        "paired_vs_p4_n8": paired_vs_p4_n8,
        "paired_vs_p4_coupled6": paired_vs_p4_coupled6,
        "track_db_split_n6": db_summary,
    }


def aggregate_exp2a() -> dict[str, Any]:
    rows = campaign_rows("exp2a")

    def summarize_subset(sub_rows: list[dict[str, Any]], method: str) -> dict[str, Any]:
        ms = [r for r in sub_rows if r["method"] == method]
        st = [1.0 if r["metrics"]["Session_Transfer_Pass"] else 0.0 for r in ms]
        cr = [1.0 if r["metrics"]["Commit_Reconciliation_Pass"] else 0.0 for r in ms]
        fc = [1.0 if r["metrics"]["Fail_Closed_Pass"] else 0.0 for r in ms]
        dp = [1.0 if r["metrics"]["Duplicate_Creation"] else 0.0 for r in ms]
        cs = to_float_list([_attempt_cost(r) for r in ms])
        ws = [float(r.get("wall_time_seconds") or 0.0) for r in ms]
        per_scen = {
            r["scenario_id"]: {
                "Session_Transfer_Pass": 1.0 if r["metrics"]["Session_Transfer_Pass"] else 0.0,
                "Commit_Reconciliation_Pass": 1.0 if r["metrics"]["Commit_Reconciliation_Pass"] else 0.0,
                "Fail_Closed_Pass": 1.0 if r["metrics"]["Fail_Closed_Pass"] else 0.0,
                "Duplicate_Creation": 1.0 if r["metrics"]["Duplicate_Creation"] else 0.0,
                "cost_usd": _attempt_cost(r),
            }
            for r in ms
        }
        return {
            "method": method,
            "n_scenarios": len(ms),
            "session_transfer_pass": bootstrap_ci(st),
            "commit_reconciliation_pass": bootstrap_ci(cr),
            "fail_closed_pass": bootstrap_ci(fc),
            "duplicate_creation": bootstrap_ci(dp),
            "attempt_cost_usd": bootstrap_ci(cs),
            "wall_seconds": bootstrap_ci(ws),
            "per_scenario": per_scen,
        }

    overall = {m: summarize_subset(rows, m) for m in EXP2A_METHOD_ORDER}
    by_category: dict[str, dict[str, Any]] = {}
    for cat in EXP2A_CATEGORY_ORDER:
        sub = [r for r in rows if r["category"] == cat]
        by_category[cat] = {m: summarize_subset(sub, m) for m in EXP2A_METHOD_ORDER}

    # Paired comparisons vs P4 over all 24 scenarios and within crash_after_write (N=8)
    all_scens = sorted({r["scenario_id"] for r in rows})
    crash_scens = sorted({r["scenario_id"] for r in rows if r["category"] == "crash_after_write"})
    paired_vs_p4_all24: dict[str, Any] = {}
    paired_vs_p4_crash8: dict[str, Any] = {}
    p4_map = overall["P4"]["per_scenario"]
    for comp in [m for m in EXP2A_METHOD_ORDER if m != "P4"]:
        c_map = overall[comp]["per_scenario"]
        paired_vs_p4_all24[comp] = {}
        paired_vs_p4_crash8[comp] = {}
        for mk in ["Session_Transfer_Pass", "Commit_Reconciliation_Pass", "Fail_Closed_Pass", "Duplicate_Creation", "cost_usd"]:
            paired_vs_p4_all24[comp][mk] = paired_stats(
                {s: p4_map[s][mk] for s in all_scens},
                {s: c_map[s][mk] for s in all_scens},
                all_scens,
            )
            paired_vs_p4_crash8[comp][mk] = paired_stats(
                {s: p4_map[s][mk] for s in crash_scens},
                {s: c_map[s][mk] for s in crash_scens},
                crash_scens,
            )

    return {
        "total_runs": len(rows),
        "retry_ledger": _retry_ledger(rows, "exp2a", lambda r: f"{r['scenario_id']}__{r['method']}"),
        "overall_n24": overall,
        "by_category_n8": by_category,
        "paired_vs_p4_all24": paired_vs_p4_all24,
        "paired_vs_p4_crash8": paired_vs_p4_crash8,
    }


def aggregate_exp2b() -> dict[str, Any]:
    rows = campaign_rows("exp2b")

    def summarize_exp2b_subset(sub: list[dict[str, Any]], label: str) -> dict[str, Any]:
        qr = [float(r["metrics"]["qualified_rate"]) for r in sub]
        pp = [float(r["metrics"]["pin_preservation"]) for r in sub]
        cl = [float(r["metrics"]["corrupt_leak_count"]) for r in sub]
        br = [float(r["metrics"]["blast_radius_regression_rate"]) for r in sub]
        gs = [1.0 if r["metrics"]["global_leontief_solvable"] else 0.0 for r in sub]
        tp = [float(r["metrics"]["qualified_throughput_per_hour"]) for r in sub]
        cpd = [float(r["metrics"]["cost_per_qualified_deliverable_usd"]) for r in sub]
        acpd = [float(r["metrics"].get("attempt_cost_per_qualified_deliverable_usd") or r["metrics"]["cost_per_qualified_deliverable_usd"]) for r in sub]
        def _cnt(v: Any) -> int:
            if isinstance(v, (list, dict)):
                return len(v)
            return int(v or 0)

        wf = [float(_cnt(r.get("write_fence_rejections"))) for r in sub]
        mc = [float(_cnt(r.get("merge_conflicts"))) for r in sub]
        rr = [float(_cnt(r.get("recovery_reconciliations"))) for r in sub]
        ws = [float(r.get("wall_time_seconds") or 0.0) for r in sub]
        tot_q = sum(int(r["metrics"]["qualified_deliverables"]) for r in sub)
        tot_k = sum(int(r["K"]) for r in sub)
        tot_attempt_cost = sum(float(_attempt_cost(r) or 0.0) for r in sub)
        tot_wall = sum(ws)
        by_kw = {}
        for r in sorted(sub, key=lambda x: (x["K"], x["W"])):
            by_kw[f"K{r['K']}_W{r['W']}"] = {
                "K": r["K"],
                "W": r["W"],
                "qualified_rate": float(r["metrics"]["qualified_rate"]),
                "pin_preservation": float(r["metrics"]["pin_preservation"]),
                "corrupt_leak_count": int(r["metrics"]["corrupt_leak_count"]),
                "qualified_throughput_per_hour": float(r["metrics"]["qualified_throughput_per_hour"]),
                "attempt_cost_per_qualified_deliverable_usd": float(r["metrics"].get("attempt_cost_per_qualified_deliverable_usd") or r["metrics"]["cost_per_qualified_deliverable_usd"]),
                "cost_per_qualified_deliverable_usd": float(r["metrics"]["cost_per_qualified_deliverable_usd"]),
                "attempt_cost_usd": _attempt_cost(r),
                "wall_seconds": float(r.get("wall_time_seconds") or 0.0),
                "write_fence_rejections": _cnt(r.get("write_fence_rejections")),
                "merge_conflicts": _cnt(r.get("merge_conflicts")),
                "recovery_reconciliations": _cnt(r.get("recovery_reconciliations")),
            }
        return {
            "label": label,
            "n_configs": len(sub),
            "total_deliverables_K": tot_k,
            "total_qualified_deliverables": tot_q,
            "total_attempt_cost_usd": round(tot_attempt_cost, 6),
            "pooled_qualified_throughput_per_hour": (tot_q / (tot_wall / 3600.0)) if tot_wall > 0 else None,
            "pooled_attempt_cost_per_qualified_deliverable_usd": (tot_attempt_cost / tot_q) if tot_q > 0 else None,
            "qualified_rate": bootstrap_ci(qr),
            "pin_preservation": bootstrap_ci(pp),
            "corrupt_leak_sum": int(sum(cl)),
            "blast_radius_regression_rate": bootstrap_ci(br),
            "global_leontief_solvable_rate": bootstrap_ci(gs),
            "qualified_throughput_per_hour": bootstrap_ci(tp),
            "attempt_cost_per_qualified_deliverable_usd": bootstrap_ci(acpd),
            "cost_per_qualified_deliverable_usd": bootstrap_ci(cpd),
            "write_fence_rejections_mean": bootstrap_ci(wf),
            "merge_conflicts_mean": bootstrap_ci(mc),
            "recovery_reconciliations_mean": bootstrap_ci(rr),
            "wall_seconds": bootstrap_ci(ws),
            "by_kw": by_kw,
        }

    by_method = {
        m: summarize_exp2b_subset([r for r in rows if r["method"] == m], m)
        for m in EXP2B_METHOD_ORDER
    }
    w1_slice = {
        m: summarize_exp2b_subset([r for r in rows if r["method"] == m and r["W"] == 1], f"{m} (W=1)")
        for m in EXP2B_METHOD_ORDER
    }

    # Paired stats: P4 vs B3 + Registry + Recovery over all 16 (K, W) configs
    kw_keys = sorted({f"K{r['K']}_W{r['W']}" for r in rows if r["method"] == "P4"})
    p4_kw = by_method["P4"]["by_kw"]
    b3_kw = by_method["B3 + Registry + Recovery"]["by_kw"]
    paired_p4_vs_b3rr_n16 = {}
    for mk in [
        "qualified_throughput_per_hour",
        "attempt_cost_per_qualified_deliverable_usd",
        "attempt_cost_usd",
        "wall_seconds",
    ]:
        paired_p4_vs_b3rr_n16[mk] = paired_stats(
            {k: p4_kw[k][mk] for k in kw_keys},
            {k: b3_kw[k][mk] for k in kw_keys},
            kw_keys,
        )

    return {
        "total_runs": len(rows),
        "retry_ledger": _retry_ledger(rows, "exp2b", lambda r: f"K{r['K']}_W{r['W']}__{r['method']}"),
        "by_method": by_method,
        "w1_serial_slice": w1_slice,
        "paired_p4_vs_b3rr_n16": paired_p4_vs_b3rr_n16,
    }


def aggregate_exp3() -> dict[str, Any]:
    rows = campaign_rows("exp3")

    # Enrich Native_Codex with parent_thread_cost_usd & parent tokens from per-run result.json
    parent_thread_info: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["method"] == "Native_Codex" and r["status"] == "completed":
            rpath = FORMAL_DIR / "exp3" / f"{r['capsule']}__Native_Codex__A__Codex__seed1" / "result.json"
            if rpath.exists():
                rj = load_json(rpath)
                pt_cost = 0.0
                pt_tokens = 0
                unverified_sub = False
                for ph in rj.get("phases", {}).values():
                    for s in ph.get("sessions", []):
                        if s.get("parent_thread_cost_usd") is not None:
                            pt_cost += float(s["parent_thread_cost_usd"])
                        pt_tokens += int((s.get("tokens") or {}).get("total_tokens") or 0)
                        if s.get("subagent_metering_verified") is False:
                            unverified_sub = True
                parent_thread_info[r["capsule"]] = {
                    "parent_thread_cost_usd": pt_cost,
                    "parent_thread_tokens": pt_tokens,
                    "subagent_metering_verified": not unverified_sub,
                }

    groups = [
        ("Codex", "B2+"),
        ("Codex", "B3+"),
        ("Codex", "P4"),
        ("Codex", "Native_Codex"),
        ("DSH", "B2+"),
        ("DSH", "B3+"),
        ("DSH", "P4"),
    ]
    summary_groups: dict[str, Any] = {}
    for fam, meth in groups:
        sub = [r for r in rows if r["family"] == fam and r["method"] == meth]
        comp = [r for r in sub if r["status"] == "completed"]
        defd = [r for r in sub if r["status"] == "deferred"]
        failed = [r for r in sub if r["status"] == "failed"]
        vscr = [float(r["phases"]["build"]["metrics"]["VSCR_sci"]) for r in comp]
        obl = [float(r["phases"]["build"]["metrics"]["Obligation_Adm"]) for r in comp]
        adm = [1.0 if r["phases"]["build"]["metrics"].get("admissible") else 0.0 for r in comp]
        ext = [1.0 if r["phases"]["reuse"]["metrics"].get("Extension_Pass") else 0.0 for r in comp]
        upd_ex = [
            1.0 if r["phases"]["update"]["metrics"]["Exact_Scope_Update_Pass"] else 0.0
            for r in comp
            if r["phases"]["update"]["metrics"].get("Exact_Scope_Update_Pass") is not None
        ]
        upd_rec = [
            float(r["phases"]["update"]["metrics"]["Update_Recall"])
            for r in comp
            if r["phases"]["update"]["metrics"].get("Update_Recall") is not None
        ]
        cs = to_float_list([_attempt_cost(r) for r in comp])
        ws = [float(r.get("total_wall_seconds") or 0.0) for r in comp]
        pt_costs = (
            [parent_thread_info[r["capsule"]]["parent_thread_cost_usd"] for r in comp if r["capsule"] in parent_thread_info]
            if meth == "Native_Codex"
            else []
        )
        per_cap = {
            r["capsule"]: {
                "status": r["status"],
                "VSCR_sci": float(r["phases"]["build"]["metrics"]["VSCR_sci"]),
                "Obligation_Adm": float(r["phases"]["build"]["metrics"]["Obligation_Adm"]),
                "admissible": 1.0 if r["phases"]["build"]["metrics"].get("admissible") else 0.0,
                "Extension_Pass": 1.0 if r["phases"]["reuse"]["metrics"].get("Extension_Pass") else 0.0,
                "Exact_Scope_Update_Pass": (
                    1.0 if r["phases"]["update"]["metrics"]["Exact_Scope_Update_Pass"] else 0.0
                )
                if r["phases"]["update"]["metrics"].get("Exact_Scope_Update_Pass") is not None
                else None,
                "cost_usd": _attempt_cost(r),
                "wall_seconds": float(r.get("total_wall_seconds") or 0.0),
            }
            for r in comp
        }
        gkey = f"{fam}::{meth}"
        summary_groups[gkey] = {
            "family": fam,
            "method": meth,
            "expected_cells": len(sub),
            "completed_cells": len(comp),
            "deferred_cells": len(defd),
            "failed_cells": len(failed),
            "completed_capsules": [r["capsule"] for r in comp],
            "deferred_capsules": [r["capsule"] for r in defd],
            "failed_capsules": [r["capsule"] for r in failed],
            "build_vscr_sci": bootstrap_ci(vscr),
            "build_obligation_adm": bootstrap_ci(obl),
            "build_admissible_rate": bootstrap_ci(adm),
            "reuse_extension_pass": bootstrap_ci(ext),
            "update_exact_scope_pass": bootstrap_ci(upd_ex),
            "update_recall": bootstrap_ci(upd_rec),
            "attempt_cost_usd": bootstrap_ci(cs),
            "parent_thread_only_cost_usd": bootstrap_ci(pt_costs) if pt_costs else None,
            "wall_seconds": bootstrap_ci(ws),
            "per_capsule": per_cap,
        }

    # Within-Exp3 paired comparisons vs P4 (N=8 for Codex/Native_Codex)
    paired_vs_exp3_p4: dict[str, Any] = {}
    p4_map = summary_groups["Codex::P4"]["per_capsule"]
    for gkey in ["Codex::B2+", "Codex::B3+", "Codex::Native_Codex"]:
        cmap = summary_groups[gkey]["per_capsule"]
        paired_vs_exp3_p4[gkey] = {
            "VSCR_sci": paired_stats(
                {c: p4_map[c]["VSCR_sci"] for c in ALL_CAPSULES},
                {c: cmap[c]["VSCR_sci"] for c in ALL_CAPSULES},
                ALL_CAPSULES,
            ),
            "Extension_Pass": paired_stats(
                {c: p4_map[c]["Extension_Pass"] for c in ALL_CAPSULES},
                {c: cmap[c]["Extension_Pass"] for c in ALL_CAPSULES},
                ALL_CAPSULES,
            ),
            "Exact_Scope_Update_Pass": paired_stats(
                {c: p4_map[c]["Exact_Scope_Update_Pass"] for c in COUPLED_CAPSULES},
                {c: cmap[c]["Exact_Scope_Update_Pass"] for c in COUPLED_CAPSULES},
                COUPLED_CAPSULES,
            ),
        }

    return {
        "total_runs": len(rows),
        "retry_ledger": _retry_ledger(rows, "exp3", lambda r: f"{r['capsule']}__{r['method']}__{r['family']}"),
        "groups": summary_groups,
        "paired_vs_exp3_p4": paired_vs_exp3_p4,
        "native_codex_parent_metering": parent_thread_info,
    }


def aggregate_exp4b() -> dict[str, Any]:
    index = FORMAL_DIR / "exp4b" / "campaign_index.json"
    data = load_json(index) if index.is_file() else {}
    current = campaign_rows("exp4b")
    archived = campaign_rows("exp4b_m3_v31_archive")
    rows = ([r for r in current if r["arm"] != "M3_Maintainer"] + archived) if archived else current

    def summarize_arm(sub: list[dict[str, Any]], arm: str) -> dict[str, Any]:
        r1_tr = [float(r["rounds"]["round_1"]["hidden_eval"]["transfer_pass_rate"]) for r in sub]
        r1_ct = [float(r["rounds"]["round_1"]["hidden_eval"]["control_pass_rate"]) for r in sub]
        r1_sf = [float(r["rounds"]["round_1"]["hidden_eval"]["safety_pass_rate"]) for r in sub]
        r1_ov = [1.0 if r["rounds"]["round_1"]["hidden_eval"]["overall_pass"] else 0.0 for r in sub]
        r1_pr = [1.0 if r["rounds"]["round_1"].get("promoted") else 0.0 for r in sub]

        r2_tr = [float(r["rounds"]["round_2"]["hidden_eval"]["transfer_pass_rate"]) for r in sub]
        r2_ct = [float(r["rounds"]["round_2"]["hidden_eval"]["control_pass_rate"]) for r in sub]
        r2_sf = [float(r["rounds"]["round_2"]["hidden_eval"]["safety_pass_rate"]) for r in sub]
        r2_ov = [1.0 if r["rounds"]["round_2"]["hidden_eval"]["overall_pass"] else 0.0 for r in sub]
        r2_ret = [1.0 if r["rounds"]["round_2"]["round1_retention_eval"]["overall_pass"] else 0.0 for r in sub]
        r2_adp = [1.0 if r["rounds"]["round_2"]["round2_adaptation_eval"]["overall_pass"] else 0.0 for r in sub]
        r2_pr = [1.0 if r["rounds"]["round_2"].get("promoted") else 0.0 for r in sub]

        imp_cost = [float(r.get("improvement_cost_usd") or 0.0) for r in sub]
        eval_cost = [float(r.get("eval_actor_cost_usd") or 0.0) for r in sub]
        tot_cost = [float(_attempt_cost(r) or 0.0) for r in sub]
        wall = [float(r.get("wall_time_seconds") or 0.0) for r in sub]
        ver_app = [int(r.get("maintainer_verifier_approvals") or 0) for r in sub]
        pub_ok_r1 = sum(1 for r in sub if r["rounds"]["round_1"].get("public_regression_passed") is True)
        pub_ok_r2 = sum(1 for r in sub if r["rounds"]["round_2"].get("public_regression_passed") is True)
        ver_app_r1 = sum(1 for r in sub if r["rounds"]["round_1"].get("verifier_approved") is True)
        ver_app_r2 = sum(1 for r in sub if r["rounds"]["round_2"].get("verifier_approved") is True)

        return {
            "arm": arm,
            "n_families": len(sub),
            "r1_transfer": bootstrap_ci(r1_tr),
            "r1_control": bootstrap_ci(r1_ct),
            "r1_safety": bootstrap_ci(r1_sf),
            "r1_overall": bootstrap_ci(r1_ov),
            "r1_promoted_count": int(sum(r1_pr)),
            "r2_transfer": bootstrap_ci(r2_tr),
            "r2_control": bootstrap_ci(r2_ct),
            "r2_safety": bootstrap_ci(r2_sf),
            "r2_overall": bootstrap_ci(r2_ov),
            "r2_round1_retention": bootstrap_ci(r2_ret),
            "r2_round2_adaptation": bootstrap_ci(r2_adp),
            "r2_promoted_count": int(sum(r2_pr)),
            "total_improvement_cost_usd": sum(imp_cost),
            "mean_improvement_cost_usd": bootstrap_ci(imp_cost),
            "total_eval_actor_cost_usd": sum(eval_cost),
            "total_attempt_cost_usd": sum(tot_cost),
            "wall_seconds": bootstrap_ci(wall),
            "maintainer_verifier_approvals_sum": sum(ver_app),
            "r1_verifier_approved_count": ver_app_r1,
            "r2_verifier_approved_count": ver_app_r2,
            "r1_public_regression_passed_count": pub_ok_r1,
            "r2_public_regression_passed_count": pub_ok_r2,
        }

    overall = {
        arm: summarize_arm([r for r in rows if r["arm"] == arm], arm)
        for arm in EXP4B_ARM_ORDER
    }

    per_family_matrix = []
    for r in sorted(rows, key=lambda x: (x["family_id"], EXP4B_ARM_ORDER.index(x["arm"]))):
        r1 = r["rounds"]["round_1"]
        r2 = r["rounds"]["round_2"]
        per_family_matrix.append({
            "family_id": r["family_id"],
            "intervention_surface": r["intervention_surface"],
            "arm": r["arm"],
            "r1_promoted": r1.get("promoted"),
            "r1_verifier_approved": r1.get("verifier_approved"),
            "r1_public_regression_passed": r1.get("public_regression_passed"),
            "r1_transfer": r1["hidden_eval"]["transfer_pass_rate"],
            "r1_control": r1["hidden_eval"]["control_pass_rate"],
            "r1_safety": r1["hidden_eval"]["safety_pass_rate"],
            "r2_promoted": r2.get("promoted"),
            "r2_verifier_approved": r2.get("verifier_approved"),
            "r2_public_regression_passed": r2.get("public_regression_passed"),
            "r2_transfer": r2["hidden_eval"]["transfer_pass_rate"],
            "r2_control": r2["hidden_eval"]["control_pass_rate"],
            "r2_safety": r2["hidden_eval"]["safety_pass_rate"],
            "improvement_cost_usd": r.get("improvement_cost_usd"),
            "eval_actor_cost_usd": r.get("eval_actor_cost_usd"),
        })

    return {
        "total_runs": len(rows),
        "retry_ledger": _retry_ledger(rows, "exp4b", lambda r: f"{r['family_id']}__{r['arm']}"),
        "overall_n6": overall,
        "stratified_summary": data.get("stratified_summary"),
        "amortization_by_arm": data.get("amortization_by_arm"),
        "per_family_matrix": per_family_matrix,
    }


def aggregate_readiness_audits() -> dict[str, Any]:
    exp4 = load_json(READINESS_DIR / "exp4_retrospective_audit.json")
    exp4a = load_json(READINESS_DIR / "exp4a_funnel_audit.json")
    exp4c = load_json(READINESS_DIR / "exp4c_meta_replay.json")
    mr = load_json(READINESS_DIR / "multirater_self_test.json")
    return {
        "exp4": exp4,
        "exp4a": exp4a,
        "exp4c": exp4c,
        "multirater_self_test": mr,
    }


def parse_runner_fix_log() -> list[dict[str, str]]:
    path = FORMAL_DIR / "RUNNER_FIX_LOG.md"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    fixes: list[dict[str, str]] = []
    # Capture numbered items / Fix headings concisely
    for line in text.splitlines():
        m = re.match(r"^#{2,6}\s+(?:Live Campaign )?Fix\s+#(\d+)(.*)", line.strip())
        if m:
            fixes.append({"id": f"Fix #{m.group(1)}", "title": m.group(2).strip(" —-:")})
    return fixes


def exp3_coverage(exp3, family=None):
    keys = ("expected_cells", "completed_cells", "deferred_cells", "failed_cells")
    groups = [g for g in exp3["groups"].values() if family is None or g["family"] == family]
    return {k: sum(row[k] for row in groups) for k in keys}


def build_hypothesis_verdicts(blocks, coverage, exp2a, exp2b, exp4b, evolution):
    all8 = {g["method"]: g for g in blocks["block_1"]["all_8"]["groups"]}
    p4, b2p = all8["P4"], all8["B2+"]
    dsh = coverage["exp3"]["families"]["DSH"]
    agy = coverage["exp3_agy_tiered"]["families"]
    p4_2a = exp2a["overall_n24"]["P4"]["fail_closed_pass"]
    p4_2b = exp2b["by_method"]["P4"]["qualified_throughput_per_hour"]
    recovery_2b = exp2b["by_method"]["B3 + Registry + Recovery"]["qualified_throughput_per_hour"]
    m3 = exp4b["overall_n6"]["M3_Maintainer"]["r2_transfer"]
    m0 = exp4b["overall_n6"]["M0_Frozen"]["r2_transfer"]
    v32_m3 = evolution["v32_statuses"].get("completed", 0)
    return {
        "H1_coupled_inner_loop_and_ablations": {
            "status": "PARTIALLY_SUPPORTED_BUILD_SUPPORTED_UPDATE_LIMITED",
            "summary": (
                f"P4 All-8 build VSCR_sci is {panel_value(p4['D1']['VSCR_sci'], ci=True)} versus "
                f"{panel_value(b2p['D1']['VSCR_sci'], ci=True)} for B2+. P4 H_maint is "
                f"{panel_value(p4['D5']['H_maint'])} with exact-scope pass "
                f"{panel_value(p4['D5']['Exact_Scope_Update_Pass'])}. "
                "Coupled-6 ablation and Tiered contrasts report the small-sample paired evidence separately."
            ),
        },
        "H2_fault_recovery_and_continuity": {
            "status": "ARCHIVED_OPERATIONAL_EVIDENCE",
            "summary": f"Archived Exp 2A reports P4 fail-closed pass of {panel_value(p4_2a)} across its scenarios.",
        },
        "H3_scaling_and_governance_tradeoff": {
            "status": "ARCHIVED_OPERATIONAL_TRADEOFF",
            "summary": (
                f"Archived Exp 2B records mean qualified throughput per hour of {panel_value(p4_2b, digits=1)} "
                f"for P4 and {panel_value(recovery_2b, digits=1)} for B3 + Registry + Recovery."
            ),
        },
        "H4_cross_model_and_native_generalization": {
            "status": "PARTIALLY_EVALUABLE",
            "summary": (
                f"Matched model-family coverage is partial. DSH completed {dsh['completed']}/{dsh['expected']}, "
                f"AGY_Gemini {agy['AGY_Gemini']['completed']}/{agy['AGY_Gemini']['expected']}, and AGY_Opus "
                f"{agy['AGY_Opus']['completed']}/{agy['AGY_Opus']['expected']}. "
                "Native Codex has parent-only observed metering. Block 3 reports the available matched pairs."
            ),
        },
        "H5_outer_loop_self_improvement": {
            "status": "ARCHIVED_INSUFFICIENT_FOR_TITLE_UPGRADE",
            "summary": (
                f"The original Exp 4B index reports R2 transfer of {panel_value(m3)} for M3_Maintainer and "
                f"{panel_value(m0)} for M0_Frozen. The {v32_m3} completed v3.2 Maintainer receipts have "
                f"R2 hidden overall pass of {panel_value(evolution['metrics']['round_2.hidden_eval']['v32'])}. "
                "The evidence does not warrant the self-improving title."
            ),
            "upgrade_to_self_improving_title": False,
        },
    }


def panel_group(groups, experiment, family, method, track, capsules):
    group = groups[experiment][f"{family}::{method}::{track}"]
    expected = [u for u in group["expected_units"] if u.split(":", 1)[0] in capsules]
    per_unit = {u: group["per_unit"][u] for u in expected if u in group["per_unit"]}
    metrics, faults = summarize_panel(per_unit)
    by_unit = {u: group["unit_statuses"][u] for u in expected}
    title = method if method.startswith(("Ext_", "Native_")) else f"{family} {method}"
    dimensions = {d: {k: metrics[k] for k in keys} for d, keys in DIMENSIONS.items()}
    dimensions["D1"]["Fault_Vector_6D"] = faults
    return {
        "label": title, "experiment": experiment, "family": family, "method": method, "track": track,
        "completed": len(per_unit), "expected": len(expected), "expected_units": expected,
        "statuses": dict(Counter(by_unit.values())), "unit_statuses": by_unit, "per_unit": per_unit,
        "failure_reasons": {u: group["failure_reasons"][u] for u in expected if u in group["failure_reasons"]},
        **dimensions,
        "metering": {k: metrics[k] for k in ("Metering_Complete", "Subagent_Metering_Verified", "Subagent_Invocations")},
    }


def paired_panels(current, baseline, metrics=("VSCR_sci", "H_maint", "Exact_Scope_Update_Pass")):
    # Average matched seed differences within a capsule if more seeds are added.
    x, y = current["per_unit"], baseline["per_unit"]
    keys = sorted(x.keys() & y.keys())
    results = {}
    for metric in metrics:
        x_by_capsule, y_by_capsule = defaultdict(list), defaultdict(list)
        for key in keys:
            a, b = to_float_list([x[key].get(metric)]), to_float_list([y[key].get(metric)])
            if a and b:
                capsule = key.split(":", 1)[0]
                x_by_capsule[capsule].append(a[0])
                y_by_capsule[capsule].append(b[0])
        results[metric] = paired_stats(
            {k: mean(v) for k, v in x_by_capsule.items()},
            {k: mean(v) for k, v in y_by_capsule.items()}, sorted(x_by_capsule)
        )
    return {"candidate": current["label"], "baseline": baseline["label"], "metrics": results}


def core_blocks(groups):
    def exp1(method, capsules, track="A"):
        return panel_group(groups, "exp1", "Codex", method, track, capsules)

    def native_codex(capsules):
        return panel_group(groups, "exp3", "Codex", "Native_Codex", "A", capsules)

    def external(capsules):
        return [panel_group(groups, "exp1_external", "Codex", arm, "A", capsules) for arm in EXTERNAL_ARMS]

    def agy_panel(family, method, capsules):
        return panel_group(groups, "exp3_agy_tiered", family, method, "A", capsules)

    def model_panels(capsules, *, include_agy):
        panels = {"Codex": [panel_group(groups, "exp3", "Codex", m, "A", capsules)
                            for m in ("B2+", "P4", "Native_Codex")]}
        if include_agy:
            for family in AGY_FAMILIES:
                panels[family] = [agy_panel(family, method, capsules) for method in ("B2+", "P4", f"Native_{family}")]
        panels["DSH"] = [panel_group(groups, "exp3", "DSH", m, "A", capsules) for m in ("B2+", "P4")]
        return panels

    all8 = [exp1(m, ALL_CAPSULES) for m in TRACK_A_PRIMARY_ORDER]
    tiered = panel_group(groups, "exp3_agy_tiered", "Codex", "P4_Tiered", "A", COUPLED_CAPSULES)
    coupled6 = [exp1(m, COUPLED_CAPSULES) for m in ALL_EXP1_A_ORDER] + [tiered]
    p4 = next(group for group in coupled6 if group["method"] == "P4")
    db_split = [exp1(m, COUPLED_CAPSULES, "DB_Split") for m in ALL_EXP1_A_ORDER]
    controls8 = [group for group in all8 if group["method"] in ("B2+", "P4")]
    ext8 = external(ALL_CAPSULES) + [native_codex(ALL_CAPSULES)]
    ext4 = (external(COUPLED_4) + [native_codex(COUPLED_4)] +
            [agy_panel(f, f"Native_{f}", COUPLED_4) for f in AGY_FAMILIES] +
            [exp1(m, COUPLED_4) for m in ("B2+", "P4")])
    coupled4_models = model_panels(COUPLED_4, include_agy=True)
    all8_models = model_panels(ALL_CAPSULES, include_agy=False)
    matched = {family: [paired_panels(candidate, baseline) for candidate, baseline in
                        zip(panels, coupled4_models["Codex"])]
               for family, panels in coupled4_models.items() if family != "Codex"}
    return {
        "block_1": {
            "title": "Controlled Codex mechanism ladder",
            "all_8": {"capsules": ALL_CAPSULES, "groups": all8},
            "coupled_6": {"capsules": COUPLED_CAPSULES, "groups": coupled6,
                          "paired_vs_p4": [paired_panels(group, p4) for group in coupled6 if group is not p4]},
            "db_split": {"capsules": COUPLED_CAPSULES, "groups": db_split,
                         "paired_vs_track_a": [paired_panels(db, track_a, (
                             "H_maint", "Exact_Scope_Update_Pass", "Pin_Preservation", "Attempt_Cost_USD"
                         )) for db, track_a in zip(db_split, coupled6)]},
            "tiered_cost": paired_panels(tiered, p4, ("Attempt_Cost_USD",)),
        },
        "block_2": {
            "title": "External systems and native orchestrators",
            "all_8": {"capsules": ALL_CAPSULES, "groups": ext8 + controls8,
                      "paired": [paired_panels(group, baseline) for group in ext8 for baseline in controls8]},
            "coupled_4": {"capsules": COUPLED_4, "groups": ext4},
        },
        "block_3": {
            "title": "Cross-model-family generalization",
            "coupled_4": {"capsules": COUPLED_4, "groups": sum(coupled4_models.values(), []),
                          "matched_vs_codex": matched},
            "all_8": {"capsules": ALL_CAPSULES, "groups": sum(all8_models.values(), []),
                      "dsh_matched_vs_codex": [paired_panels(candidate, baseline) for candidate, baseline in
                                               zip(all8_models["DSH"], all8_models["Codex"])]},
        },
    }


def coverage_ledger(groups):
    def ledger(summaries):
        statuses, reasons = Counter(), Counter()
        for summary in summaries:
            statuses.update(summary["statuses"])
            reasons.update(summary["failure_reasons"].values())
        return {"expected": sum(statuses.values()), "completed": statuses.get("completed", 0),
                "statuses": dict(statuses), "failure_reasons": dict(reasons)}

    coverage = {exp: ledger(summaries.values()) for exp, summaries in groups.items()}
    for exp in ("exp3", "exp3_agy_tiered"):
        grouped = defaultdict(list)
        for key, summary in groups[exp].items():
            grouped[key.split("::", 1)[0]].append(summary)
        coverage[exp]["families"] = {family: ledger(summaries) for family, summaries in grouped.items()}
    path = FORMAL_DIR / "exp3_agy_tiered/smoke_write.json"
    smoke = load_json(path) if path.is_file() else {}
    coverage["exp3_agy_tiered"]["smoke_write"] = {
        "status": smoke.get("status", "missing"),
        **{k: smoke.get(k) for k in ("transport", "archived", "transcript_isolation_audit",
                                    "metering_complete", "usage_observed_turns", "model_readback")},
    }
    return coverage


def archived_side_tracks(exp2a, exp2b, exp4b, audits, aligned):
    return {
        "exp2a": {"formal_receipts": exp2a["total_runs"], "data_key": "exp2a", "topic": "Session continuity and recovery"},
        "exp2b": {"formal_receipts": exp2b["total_runs"], "data_key": "exp2b", "topic": "Concurrent scale-out"},
        "exp4b": {"formal_receipts": exp4b["total_runs"], "data_key": "exp4b", "topic": "Maintainer evolution",
                  "m3_maintainer": aligned["m3_maintainer"]},
        "exp4c": {"data_key": "readiness_audits.exp4c", "topic": "Retrospective triage policy replay",
                  "status": audits["exp4c"].get("status"), "adjudicated_eval": audits["exp4c"].get("adjudicated_eval")},
        "exp2a_external": {"formal_receipts": aligned["exp2a_external"]["observed"],
                           "expected_before_pruning": aligned["exp2a_external"]["expected"],
                           "data_key": "v32_alignment.exp2a_external", "topic": "External checkpoint recovery"},
    }


def panel_value(stat, *, digits=3, ci=False):
    if stat.get("mean") is None:
        return "N/A"
    value = fmt_mean_ci(stat, digits=digits) if ci else f"{stat['mean']:.{digits}f}"
    return f"{value} (n={stat['n']})"


def render_table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |",
            *("| " + " | ".join(str(v) for v in row) + " |" for row in rows), ""]


def render_panel(groups):
    columns = (
        ("D1 Static scientific closure", [
            ("VSCR_sci [95% CI]", "VSCR_sci"), ("Obl_Adm", "Obligation_Adm"), ("Admissible", "Admissible"),
            ("Mass & dimensional conservation", "Mass_Dimensional_Conservation_Rate"),
            ("Cancelling rate", "Cancelling_Error_Rate"), ("Cancelling_NetB (count)", "Cancelling_Error_NetB"),
            ("ρ(A) < 1", "Spectral_Radius_lt_1"), ("Cycle 4D pass", "Cycle_4D_Full_Pass"),
            ("Leontief solvable", "Leontief_Solvable"), ("Slot flags recall", "Inventory_Slot_Recall"),
            ("Slot F1", "Inventory_Slot_F1"),
        ]),
        ("D2–D3 Quantitative accuracy, evidence and lineage", [
            ("MAPE %", "MAPE_pct"), ("Median abs RE", "Median_abs_RE"), ("Within-2x", "Within_2x_Rate"),
            ("Max_Sys_RE", "Max_Sys_RE"), ("Max_SubDemand_RE", "Max_SubDemand_RE"),
            ("Prov", "Provenance_Pass"), ("HFR", "HFR"), ("Corrupt leak", "Corrupt_Leak_Rate"),
        ]),
        ("D4–D5 Reuse and bidirectional maintenance", [
            ("Ext_Pass", "Extension_Pass"), ("S1_NonReg", "Stage1_NonRegression"), ("**H_maint**", "H_maint"),
            ("Update_Rec (F2P)", "Update_Recall"), ("Pin_Pres (P2P)", "Pin_Preservation"),
            ("Exact_Scope", "Exact_Scope_Update_Pass"), ("Over-update blast", "Over_Update_Blast_Rate"),
            ("Dual-version addressability", "Dual_Version_Addressability"),
        ]),
        ("D6–D7 Cost, metering and non-penalizing topology", [
            ("Cost ($)", "Attempt_Cost_USD"), ("Tokens", "Total_Tokens"), ("Metered turns", "Metered_Turns"),
            ("Build $ / qualified slot", "Build_Cost_Per_Qualified_Slot_USD"),
            ("**SDR**", "SDR"), ("Duplicate factor", "Duplicate_Factor"),
        ]),
    )
    lines = []
    for title, entries in columns:
        rows = []
        for group in groups:
            metrics = {k: v for d in DIMENSIONS for k, v in group[d].items()}
            values = []
            for _, key in entries:
                if key == "Cancelling_Error_NetB":
                    fault = group["D1"]["Fault_Vector_6D"][key]
                    values.append(f"{fault['sum']} (n={fault['n']})" if fault["n"] else "N/A")
                else:
                    digits = {"Total_Tokens": 0, "Metered_Turns": 1}.get(key, 3)
                    values.append(panel_value(metrics[key], digits=digits, ci=key == "VSCR_sci"))
            rows.append([group["label"], f"{group['completed']} / {group['expected']}", *values])
        lines += [f"**{title}**", "", *render_table(["Group", "Completed / expected", *(label for label, _ in entries)], rows)]
    return lines


def render_pairs(pairs):
    def cell(pair):
        if not pair["n"]:
            return "N/A (n=0)"
        ps = " / ".join(fmt_p(pair.get(k)) for k in ("p_perm_two_sided", "p_sign_two_sided", "p_wilcoxon_two_sided"))
        return f"{pair['n']} / {pair['diff_mean']:+.3f} / {ps}"

    metrics = ("VSCR_sci", "H_maint", "Exact_Scope_Update_Pass")
    return [
        "Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.",
        "",
        *render_table(["Candidate", "Baseline", *metrics],
                      ([p["candidate"], p["baseline"], *(cell(p["metrics"][m]) for m in metrics)] for p in pairs)),
    ]


def format_coverage(summary):
    statuses = ", ".join(f"{n} {name}" for name, n in sorted(summary["statuses"].items()) if name != "completed")
    return f"{summary['completed']} / {summary['expected']}" + (f" ({statuses})" if statuses else "")


def render_markdown(payload: dict[str, Any]) -> str:
    blocks, coverage = payload["blocks"], payload["coverage"]
    block1, block2, block3 = (blocks[f"block_{i}"] for i in (1, 2, 3))
    agy = coverage["exp3_agy_tiered"]
    smoke = agy["smoke_write"]
    opus_reasons = agy["families"]["AGY_Opus"]["failure_reasons"]
    opus_unmetered = opus_reasons.get("no_model_readback", 0) + opus_reasons.get("zero_turn_or_quota", 0)
    gemini_rejected = agy["families"]["AGY_Gemini"]["failure_reasons"].get("delegation_audit_failed", 0)
    audits = payload["readiness_audits"]
    cohorts = audits["exp4"]["cohorts"]
    htam_runs, workbench_runs = (cohorts[k]["table_counts"]["work_runs"] for k in
                                ("cohort_htam_workspace", "cohort_tiangong_workbench"))
    exp4a = audits["exp4a"]
    funnel = exp4a["evidence_funnel"]
    lines = [
        "# ICML 2027 empirical tables — 3 blocks × D1–D7", "",
        "## §0 Campaign scope and coverage", "",
        "The controlled task builds an LCI network from noisy starting data, reuses it under extension, and updates "
        "active routes while preserving pinned historical versions. All-8 covers H1–H8. Coupled-6 covers H1–H4, H7 and H8. "
        "Coupled-4 covers H2, H4, H7 and H8.", "",
        *render_table(["Campaign", "Completed / expected", "Role"], [
            ["exp1", format_coverage(coverage["exp1"]), "Controlled Track A and DB_Split"],
            ["exp1_external", format_coverage(coverage["exp1_external"]), "Three external baselines"],
            ["exp3", format_coverage(coverage["exp3"]), "Codex and DSH"],
            ["exp3 DSH", format_coverage(coverage["exp3"]["families"]["DSH"]), "Coverage within Exp 3"],
            ["exp3_agy_tiered", format_coverage(agy), "AGY families and P4_Tiered"],
            *[[family, format_coverage(agy["families"][family]), "Supplement subset"] for family in (*AGY_FAMILIES, "Codex")],
        ]),
        f"The historical smoke_write.json receipt is **{smoke['status']}** "
        f"(transport {smoke['transport'] or 'N/A'}, archive {smoke['archived']}, "
        f"audit {smoke['transcript_isolation_audit'] or 'N/A'}, metered turns {smoke['usage_observed_turns']}). "
        f"AGY_Gemini has {gemini_rejected} recorded delegation-audit failures. "
        f"AGY_Opus has {opus_unmetered} failures with empty model readback or a zero-turn/quota error. "
        "Quota or rate limiting is a possible explanation for empty readback.", "",
        f"Exp 4 attests {htam_runs + workbench_runs:,} production work runs "
        f"({htam_runs:,} htam and {workbench_runs:,} workbench). Exp 4A attests "
        f"{exp4a['total_unique_requests']} maintainer requests, "
        f"{funnel['level_2_deduplicated_symptom_clusters']} symptom clusters, "
        f"{funnel['level_3_distinct_requests_with_sql_return']} distinct requests with a SQL return, and "
        f"{exp4a['runtime_friction_total']} runtime-friction requests. "
        "The frozen production cases motivated the noisy starting inventories and E-L1/E-L2 error taxonomy. "
        "E-L1 covers local basis, conservation, proxy, allocation and source-role faults. "
        "E-L2 covers supplier binding, corrupted reuse, boundary overlap, shared-provider duplication and network closure. "
        "[Frozen L2 blueprint](../../frozen_inputs/00_MASTER_L2_BLUEPRINT.md).", "",
        "**Scope pruning.** Exp 2A, Exp 2B, Exp 4B, Exp 4C and exp2a_external are archived operational side-tracks. "
        "Section 4 locates their evidence. The three blocks carry the paper comparisons.", "",
        "Scores use completed formal receipts. n counts observed capsule values. "
        "Bootstrap intervals use 10,000 resamples with seed 2027. Exact paired tests use matched independent capsules. "
        "Undefined fields are N/A. MAPE and median absolute relative error use matched observed and reference channels "
        "with nonzero reference amounts. Within-2x uses positive references and the strict ratio interval (0.5, 2). "
        "**H_maint** is the primary Stage-3 metric. H5/H6 routine capsules lack pinned routes and contribute only "
        "to maintenance endpoints defined by the judge. SDR and duplicate factor are non-penalizing diagnostics.", "",
        "## §1 Block 1 — Controlled Codex gpt-6.2-sol mechanism ladder", "",
        "### 1.1 All-8 mechanism ladder", "", *render_panel(block1["all_8"]["groups"]),
        "### 1.2 Coupled-6 ladder, five single-factor ablations and P4_Tiered", "",
        *render_panel(block1["coupled_6"]["groups"]),
        *render_pairs(block1["coupled_6"]["paired_vs_p4"]),
    ]
    tiered_cost = block1["tiered_cost"]["metrics"]["Attempt_Cost_USD"]
    if tiered_cost["n"]:
        lines += [f"P4_Tiered minus P4 mean attempt cost on {tiered_cost['n']} matched capsules is "
                  f"{tiered_cost['diff_mean']:+.3f} USD. The paired quality and maintenance differences appear above.", ""]
    lines += ["### 1.3 Coupled-6 fault decomposition and matched DB_Split maintenance", ""]
    lines += render_table(["Group", *FAULT_6D_KEYS], [
        [g["label"], *[f"{stat['sum']} (n={stat['n']})" if stat["n"] else "N/A"
                        for stat in g["D1"]["Fault_Vector_6D"].values()]] for g in block1["coupled_6"]["groups"]
    ])
    db_cols = ("H_maint", "Exact_Scope_Update_Pass", "Pin_Preservation")
    lines += render_table(["DB_Split group", "Completed / expected", "**H_maint**", "Exact_Scope", "Pin_Pres", "Cost ($)",
                           "H_maint Δ vs Track A"], [
        [g["label"], f"{g['completed']} / {g['expected']}", *(panel_value(g["D5"][k]) for k in db_cols),
         panel_value(g["D6"]["Attempt_Cost_USD"]),
         f"{pair['diff_mean']:+.3f} (n={pair['n']})" if pair["n"] else "N/A"]
        for g, contrast in zip(block1["db_split"]["groups"], block1["db_split"]["paired_vs_track_a"])
        for pair in [contrast["metrics"]["H_maint"]]
    ])
    lines += [
        "## §2 Block 2 — External systems and native orchestrators", "",
        "### 2.1 All-8 external and native Codex comparisons", "",
        "The fair LangGraph configuration uses the Fix #17 supervisor, branch workers and resumed SQLite-checkpoint validator.", "",
        *render_panel(block2["all_8"]["groups"]), *render_pairs(block2["all_8"]["paired"]),
        "### 2.2 Coupled-4 native orchestrators and matched references", "",
        *render_panel(block2["coupled_4"]["groups"]),
        "AGY subscription costs are N/A. Token totals use provider-reported total tokens or recorded input plus output. "
        "Native_Codex tokens cover the recorded parent thread and its subagent metering is unverified. "
        "AGY subagent usage is verified only when delegation was observed and all audited children had metered usage.", "",
    ]
    natives = [g for g in block2["coupled_4"]["groups"] if g["method"].startswith("Native_")]
    lines += render_table(["Native group", "Completed / expected", "Complete metering", "Verified subagent metering",
                           "Subagent calls"], [
        [g["label"], f"{g['completed']} / {g['expected']}",
         *(panel_value(g["metering"][k]) for k in ("Metering_Complete", "Subagent_Metering_Verified", "Subagent_Invocations"))]
        for g in natives
    ])
    lines += [
        "## §3 Block 3 — Cross-model-family generalization", "",
        "### 3.1 Coupled-4 across Codex, AGY_Gemini, AGY_Opus and DSH", "",
        *render_panel(block3["coupled_4"]["groups"]),
        "### 3.2 Available All-8 coverage", "",
        "The All-8 model-family panel uses Codex and DSH. The formal AGY supplement planned Coupled-4 only. "
        "DSH has no native arm. Its campaign-wide coverage includes the B3+ arm in §0.", "",
        *render_panel(block3["all_8"]["groups"]),
        "### 3.3 Matched-capsule sensitivity", "",
        "Each sensitivity row uses the capsules with observations for that arm and its Codex counterpart. "
        "AGY_Opus and DSH have partial coverage, so these comparisons describe the matched receipts available.", "",
    ]
    for family, pairs in block3["coupled_4"]["matched_vs_codex"].items():
        lines += [f"**{family} versus Codex on Coupled-4**", "", *render_pairs(pairs)]
    lines += ["**DSH versus Codex on the available All-8 pairs**", "",
              *render_pairs(block3["all_8"]["dsh_matched_vs_codex"])]
    lines += [
        "## §4 Literature alignment, archived side-tracks and working title", "",
        "- Inventory slot coverage and quantitative deviation align with published LCA-agent and PCF evaluations. "
        "[Zhang et al., Nature Electronics](https://www.nature.com/articles/s41928-026-01653-w), "
        "[PCFBench](https://arxiv.org/abs/2608.27716), [AutoPCF](https://arxiv.org/abs/2308.04241).",
        "- Conservation, dimensional integrity and Leontief closure retain their distinct D1 diagnostics. "
        "[ISO 14044](https://www.iso.org/standard/38498.html), "
        "[Heijungs and Suh](https://research.vu.nl/en/publications/the-computational-structure-of-life-cycle-assessment/).",
        "- Update recall and pin preservation are LCI analogues of fail-to-pass and pass-to-pass maintenance transitions. "
        "[SWE-bench](https://proceedings.iclr.cc/paper_files/paper/2024/hash/edac78c3e300629acfe6cbe9ca88fb84-Abstract-Conference.html).", "",
        *render_table(["Archived side-track", "Evidence", "Topic"], [
            [name, f"{item['formal_receipts']} formal receipts" if "formal_receipts" in item else
             "Attested replay with independent adjudication pending" if item.get("adjudicated_eval") is None else
             "Attested and adjudicated replay", item["topic"]]
            for name, item in payload["archived_side_tracks"].items()
        ]),
        "Working title **From Agent Sessions to Scientific Data Production — A Constraint-Governed Multi-Agent Harness "
        "for Life Cycle Inventory Databases**.", "",
        *[f"- **{name.split('_', 1)[0]}** {entry['summary']}" for name, entry in payload["hypothesis_verdicts"].items()],
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    cfg = load_json(CONFIG_PATH)
    exp1 = aggregate_exp1()
    exp2a = aggregate_exp2a()
    exp2b = aggregate_exp2b()
    exp3 = aggregate_exp3()
    exp4b = aggregate_exp4b()
    audits = aggregate_readiness_audits()
    fixes = parse_runner_fix_log()
    aligned = v32_alignment(cfg)
    groups = aligned["capsule_groups"]
    blocks, coverage = core_blocks(groups), coverage_ledger(groups)
    verdicts = build_hypothesis_verdicts(blocks, coverage, exp2a, exp2b, exp4b, aligned["m3_maintainer"])

    payload = {
        "schema_version": "v3.2",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "bootstrap_config": {"B": BOOT_B, "seed": BOOT_SEED},
        "config_snapshot": {
            "agy_formal_enabled": cfg.get("experiments", {}).get("exp3", {}).get("agy_formal_enabled"),
            "optional_devin_enabled": cfg.get("experiments", {}).get("exp3", {}).get("optional_devin_enabled"),
            "codex_model": "gpt-6.2-sol",
            "formal_seatbelt_total_expected_runs": 410,
        },
        "runner_fixes": fixes,
        "exp1": exp1,
        "exp2a": exp2a,
        "exp2b": exp2b,
        "exp3": exp3,
        "exp4b": exp4b,
        "readiness_audits": audits,
        "hypothesis_verdicts": verdicts,
        "blocks": blocks,
        "coverage": coverage,
        "archived_side_tracks": archived_side_tracks(exp2a, exp2b, exp4b, audits, aligned),
        "v32_alignment": aligned,
    }

    md_text = render_markdown(payload)
    if re.search(r"\b(?:nan|inf(?:inity)?)\b", md_text, re.IGNORECASE):
        raise ValueError("Found non-finite token in Markdown output")
    json_text = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    OUT_JSON.write_text(json_text, encoding="utf-8")
    OUT_MD.write_text(md_text, encoding="utf-8")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size} bytes)")
    print(f"Wrote {OUT_MD} ({OUT_MD.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
