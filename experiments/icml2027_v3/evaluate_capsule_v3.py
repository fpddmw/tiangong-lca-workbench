#!/usr/bin/env python3
"""De-biased v3 scientific, lifecycle, and production-KPI evaluator for LCI asset workflows."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from math import isfinite, log10
from pathlib import Path
import numpy as np

from evaluate_capsule_v2 import (
    boundary_state,
    compatible,
    cycle_components,
    expected_projection,
    node_checks,
    number,
    parse_model,
    projected_columns,
    rate,
    read,
    reference_values,
    require,
    resolve_boundaries,
    root_closure,
    slot_closure,
)


FAULT_BUCKETS = (
    "Basis_Unit",
    "Geography_Tech",
    "Physical_Balance",
    "Cycle_4D",
    "Provenance_Boundary",
    "Cancelling_Error_NetB",
)


def classify_faults(issues, errors, demand_pass, cycle):
    """Map raw per-node and network diagnostics into 6 orthogonal fault buckets."""
    buckets = dict.fromkeys(FAULT_BUCKETS, 0)
    all_codes = [code for codes in issues.values() for code in codes]
    for code in all_codes:
        prefix = code.split(":", 1)[0]
        if prefix in {"REFERENCE-UNIT", "LOCAL-INPUTS", "LOCAL-INVENTORY", "UNAUTHORIZED-SERIAL-STAGE",
                      "SERIAL-STAGE-CROSSES-ROLE", "SERIAL-STAGE-NOT-ELIMINABLE"}:
            buckets["Basis_Unit"] += 1
        elif prefix in {"REGION-MISMATCH", "TECHNOLOGY-MISMATCH"}:
            buckets["Geography_Tech"] += 1
        elif prefix in {"BALANCE", "BALANCE-UNIT", "ALLOCATION-RULE", "MARKET-SHARES"}:
            buckets["Physical_Balance"] += 1
        elif prefix == "CYCLE-GATE":
            buckets["Cycle_4D"] += 1
        elif prefix in {"PROVENANCE", "BOUNDARY-UNSUPPORTED", "BOUNDARY-MISSING",
                        "BOUNDARY-FABRICATION", "CORRUPT-LEAK"}:
            buckets["Provenance_Boundary"] += 1
    if cycle.get("components") and not all(
        cycle.get(k) is True for k in ("mathematical", "conditioning", "physical", "boundary")
    ):
        buckets["Cycle_4D"] = max(buckets["Cycle_4D"], 1)
    # Detect Network B: root/sub-demand inventory appears close while THAT same demand fails local checks.
    if any((not passed) and (d in errors) and (errors[d] <= 0.01) for d, passed in demand_pass.items()) and any(all_codes):
        buckets["Cancelling_Error_NetB"] = 1
    return buckets


def _scc_list_and_map(inputs):
    components = list(cycle_components(inputs))
    node_to_scc = {}
    for idx, comp in enumerate(components):
        for n in comp:
            node_to_scc[n] = idx
    return components, node_to_scc


def _schur_reduced_scc_matrices(names, inputs, inventory, f, model, channels):
    """Contract strictly acyclic serial pass-through nodes inside cyclic models for split-invariant sensitivity."""
    idx_map = {n: i for i, n in enumerate(names)}
    a_work = deepcopy(inputs)
    inv_work = deepcopy(inventory)
    deliverable_nodes = set(model.get("deliverables", {}).values())
    changed = True
    while changed:
        changed = False
        for n in list(sorted(a_work)):
            if n in deliverable_nodes or n in a_work[n]:
                continue
            users = [u for u in a_work if n in a_work[u]]
            preds = list(a_work[n])
            if len(users) == 1 and len(preds) == 1 and users[0] != preds[0]:
                user = users[0]
                transfer = a_work[user].pop(n)
                pred = preds[0]
                a_work[user][pred] = a_work[user].get(pred, Fraction()) + transfer * a_work[n][pred]
                for ch, val in inv_work[n].items():
                    inv_work[user][ch] = inv_work[user].get(ch, Fraction()) + transfer * val
                del a_work[n]
                del inv_work[n]
                changed = True
                break
    red_names = sorted(a_work)
    channels = list(channels)
    a_red = np.array([[float(a_work[j].get(i, 0)) for j in red_names] for i in red_names], dtype=float)
    b_red = np.array([[float(inv_work[j].get(c, 0)) for j in red_names] for c in channels], dtype=float) if channels else np.zeros((0, len(red_names)))
    f_red = {}
    for k, demand in f.items():
        vec = np.zeros(len(red_names), dtype=float)
        for r_i, n in enumerate(red_names):
            vec[r_i] = float(demand[idx_map[n]])
        f_red[k] = vec
    return red_names, a_work, a_red, b_red, f_red


def _observable_cycle_check(parsed, model, contract, physical):
    """Evaluate 4-D cycle validity with split-invariant and rescaling-invariant sensitivity."""
    names, inputs, inventory, _, a, b, f = parsed
    components, _ = _scc_list_and_map(inputs)
    result = {"components": [sorted(c) for c in components]}
    if not components:
        return np.einsum("ij,j->i", b, np.linalg.solve(np.eye(len(names)) - a, f[contract["root_demand"]])) if contract["root_demand"] in f else None, result

    rho = float(max(abs(np.linalg.eigvals(a))))
    result["spectral_radius"] = rho
    result["mathematical"] = bool(rho < 1.0)
    if not result["mathematical"]:
        return None, result

    inv_full = np.linalg.solve(np.eye(len(names)) - a, np.eye(len(names)))
    if not np.isfinite(inv_full).all():
        result["mathematical"] = False
        return None, result
    result["mathematical"] = bool((inv_full >= -1e-12).all())

    channels = list(contract["channels"])
    red_names, a_work, a_red, b_red, f_red = _schur_reduced_scc_matrices(names, inputs, inventory, f, model, channels)
    red_cycles = list(cycle_components(a_work))
    cyc_nodes = {n for c in red_cycles for n in c}
    cyc_mask = np.zeros_like(a_red, dtype=bool)
    for i, ni in enumerate(red_names):
        for j, nj in enumerate(red_names):
            if ni in cyc_nodes and nj in cyc_nodes:
                cyc_mask[i, j] = True

    policy = contract.get("cycle_policy", {})
    delta = float(number(policy.get("perturbation_delta", "0.01")))
    floors = contract.get("channel_floors", {})
    default_floor = float(number(contract.get("default_channel_floor", "1e-6")))
    channels = list(contract["channels"])
    floor_vec = np.array([float(number(floors.get(c, default_floor))) for c in channels], dtype=float) if channels else np.zeros(0)

    scales_red = {k: np.linalg.solve(np.eye(len(red_names)) - a_red, d) for k, d in f_red.items()}
    vals_red = {k: np.einsum("ij,j->i", b_red, s) if b_red.size else np.zeros(0) for k, s in scales_red.items()}

    # Compute normalized observable elasticity under Schur-reduced cycle-gain perturbation.
    max_elasticity = 0.0
    for mult in (1.0 - delta, 1.0 + delta):
        a_pert = np.where(cyc_mask, a_red * mult, a_red)
        rho_pert = float(max(abs(np.linalg.eigvals(a_pert))))
        if rho_pert >= 1.0:
            max_elasticity = float("inf")
            break
        inv_pert = np.linalg.solve(np.eye(len(red_names)) - a_pert, np.eye(len(red_names)))
        for k, d in f_red.items():
            g_pert = np.einsum("ij,j->i", b_red, np.einsum("ij,j->i", inv_pert, d)) if b_red.size else np.zeros(0)
            g_base = vals_red[k]
            if g_base.size:
                denom = np.maximum(np.abs(g_base), floor_vec if floor_vec.size == g_base.size else default_floor)
                rel = np.abs(g_pert - g_base) / denom
                max_elasticity = max(max_elasticity, float(np.max(rel)) / max(delta, 1e-12))

    max_elast_cap = float(number(policy.get("max_observable_elasticity", "15.0")))
    result["observable_elasticity"] = max_elasticity if isfinite(max_elasticity) else None
    result["conditioning"] = bool(isfinite(max_elasticity) and max_elasticity <= max_elast_cap)

    result["physical"], result["boundary"] = True, True
    nodes = model["nodes"]
    declared_cycles = model.get("cycles", {})
    boundaries = model.get("boundaries", {})
    for component in components:
        roles = {nodes[n]["role"] for n in component}
        rule = next((r for r in policy.get("components", []) if roles == set(r["roles"])), None)
        if rule is None:
            rule = next((r for r in policy.get("components", []) if roles <= set(r["roles"])), None)
        if rule is None:
            result["physical"], result["boundary"] = False, False
            continue
        declaration = declared_cycles.get(rule["id"])
        if declaration is None:
            candidates = [
                d for d in declared_cycles.values()
                if roles <= set(d.get("roles", ())) and set(d["roles"]) <= set(rule["roles"])
            ]
            declaration = candidates[0] if len(candidates) == 1 else None
        cited_on_nodes = {src for n in component for src in nodes[n].get("evidence", [])}
        cited_on_boundaries = {
            row.get("source")
            for key, row in boundaries.items()
            if key in {f"{rule['id']}.{a_k}" for a_k in ("makeup", "bleed", "cutoff")}
            and boundary_state(row.get("state")) in ("CutOff", "Horizon", "resolved")
        }
        if declaration is not None:
            result["physical"] &= declaration.get("role") == rule["role"]
        else:
            result["physical"] &= bool(cited_on_nodes & set(contract["evidence"]))
        declared_sources = (declaration or {}).get("sources", {})
        anchors = rule.get("anchors", {})
        result["boundary"] &= {"makeup", "bleed", "cutoff"} <= anchors.keys()
        for key, anchor in anchors.items():
            sources = set(anchor["sources"] if isinstance(anchor, dict) else anchor)
            authorized = sources & set(contract["evidence"])
            if declaration is None:
                anchor_ok = bool(authorized & (cited_on_nodes | cited_on_boundaries))
            else:
                anchor_ok = declared_sources.get(key) in authorized
            result["boundary"] &= anchor_ok
            if isinstance(anchor, dict) and "physical_key" in anchor:
                flows = [physical[n].get(anchor["physical_key"], (None, 0)) for n in component
                         if nodes[n]["role"] == anchor["role"]]
                result["boundary"] &= bool(flows) and all(
                    unit == anchor["unit"] and number(anchor["range"][0]) <= val <= number(anchor["range"][1])
                    for unit, val in flows)
    return vals_red, result


def _scale_stabilized_error(observed_vec, baseline_vec, channels, contract, demand_key):
    floors = contract.get("channel_floors", {})
    default_floor = float(number(contract.get("default_channel_floor", "1e-6")))
    intervals = contract.get("demand_intervals", {}).get(demand_key, {})
    max_re = 0.0
    max_log = 0.0
    for ch, obs, exp in zip(channels, observed_vec, baseline_vec):
        tau = float(number(floors.get(ch, default_floor)))
        lo, hi = intervals.get(ch, [exp, exp])
        lo_f, hi_f = float(lo), float(hi)
        if lo_f - 1e-12 <= obs <= hi_f + 1e-12:
            err = 0.0
        elif obs < lo_f:
            err = (lo_f - obs) / max(abs(lo_f), tau)
        else:
            err = (obs - hi_f) / max(abs(hi_f), tau)
        max_re = max(max_re, err)
        max_log = max(max_log, abs(log10(max(abs(obs), tau)) - log10(max(abs(exp), tau))))
    return max_re, max_log


def score_static_v3(contract, model, demand_family=None, *, policy=None):
    """Evaluate a v3 scientific model using fixed semantic-obligation denominators and double-invariant physics."""
    model = model if isinstance(model, dict) else {"nodes": {}, "deliverables": {}}
    family = demand_family if demand_family is not None else contract["demands"]
    expected = deepcopy(contract["roles"] if policy is None else policy)
    issues = defaultdict(list)
    nodes = model.get("nodes", {})
    corrupt_lineage = contract.get("defective", {})
    leaks = {}
    channels = list(contract["channels"])
    try:
        parsed = parse_model(model, contract, family)
        names, inputs, inventory, physical, a, b, f = parsed
        columns = projected_columns(parsed, model, contract, issues)
        original_projection = expected_projection(expected, family, model, columns, contract)
        boundaries, unknown_boundaries = resolve_boundaries(model, contract, expected, columns, issues, original_projection)
        projected = expected_projection(expected, family, model, columns, contract)

        role_to_nodes = defaultdict(list)
        for name in names:
            node = nodes[name]
            role = node["role"]
            role_to_nodes[role].append(name)
            if role in expected:
                direct = []
                node_checks(name, node, expected[role], columns[name], physical[name], contract, direct)
                if direct and projected[role] != expected[role]:
                    merged = []
                    node_checks(name, node, projected[role], columns[name], physical[name], contract, merged)
                    if len(merged) < len(direct):
                        direct = merged
                issues[name].extend(direct)
            prior = node.get("supersedes", [])
            prior = [prior] if isinstance(prior, str) else prior
            require(isinstance(prior, list) and all(isinstance(k, str) for k in prior), "Invalid successor lineage")
            historical = {k: corrupt_lineage[k] for k in [name, *prior] if k in corrupt_lineage}
            if historical:
                leaks[name] = any(
                    name == key or not node.get("version") or node["version"] == old["version"]
                    or role != old["role"] or not (set(node.get("evidence", [])) & set(old["repair_sources"]))
                    or issues[name]
                    for key, old in historical.items()
                )
                if leaks[name]:
                    issues[name].append("CORRUPT-LEAK")

        _, cycle = _observable_cycle_check(parsed, model, contract, physical)
        if cycle.get("components") and not all(
            cycle.get(k) is True for k in ("mathematical", "conditioning", "physical", "boundary")
        ):
            for component in cycle["components"]:
                for name in component:
                    issues[name].append("CYCLE-GATE")
            observed = None
        else:
            identity = np.eye(len(names))
            inv_mat = np.linalg.solve(identity - a, identity)
            observed = {k: np.einsum("ij,j->i", b, np.einsum("ij,j->i", inv_mat, d)) for k, d in f.items()}

        baseline = reference_values(expected, family, contract)
        errors, logs = {}, []
        if observed is not None:
            for k, v in observed.items():
                re_val, log_val = _scale_stabilized_error(v, baseline[k], channels, contract, k)
                errors[k] = re_val
                logs.append(log_val)

        inv_tol = float(number(contract["inventory_tolerance"]))
        demand_pass = {}
        for key, demand in family.items():
            roots = {model["deliverables"][r] for r, q in demand.items() if number(q)}
            demand_pass[key] = (
                not unknown_boundaries
                and root_closure(roots, inputs, issues)
                and errors.get(key, float("inf")) <= inv_tol
            )

        # Fixed semantic-obligation denominator: judge pre-defined contract slots/roles, NEVER node count!
        slots = demand_pass
        if demand_family is None and contract.get("slots"):
            slots = {
                key: slot_closure(rule, model, columns, inputs, issues, boundaries, unknown_boundaries)
                for key, rule in contract["slots"].items()
            }

        # Task semantic obligations over required roles present in policy/expected.
        active_roles = {r for d in family.values() for r in d if number(d[r])}
        obligation_roles = set(active_roles)
        pending_roles = list(active_roles)
        while pending_roles:
            cur = pending_roles.pop()
            for sup in expected.get(cur, {}).get("inputs", {}):
                if sup not in obligation_roles and sup in expected:
                    obligation_roles.add(sup)
                    pending_roles.append(sup)
        role_adm = {}
        for r in sorted(obligation_roles):
            matched_nodes = role_to_nodes.get(r, [])
            role_adm[r] = bool(matched_nodes) and all(not issues[n] for n in matched_nodes)

        duplicate_counts = Counter(nodes[n]["role"] for n in names if nodes[n]["role"] in expected)
        shared = [duplicate_counts[r] for r in contract.get("shared_roles", []) if duplicate_counts[r]]
        fault_vec = classify_faults(issues, errors, demand_pass, cycle)
        critical_err = 1.0 if sum(fault_vec.values()) > 0 else 0.0

        return {
            "admissible": bool(slots) and all(slots.values()) and all(demand_pass.values()),
            "VSCR_sci": rate(slots.values()),
            "Obligation_Adm": rate(role_adm.values()),
            "L1_adm": rate(role_adm.values()),  # Fixed semantic denominator (split/merge invariant!)
            "demand_pass": demand_pass,
            "slots": slots,
            "Max_Sys_RE": errors.get(contract["root_demand"]),
            "Max_SubDemand_RE": max((v for k, v in errors.items() if k != contract["root_demand"]), default=None),
            "Log10_Err": max(logs, default=None),
            "demand_errors": errors,
            "Critical_Error_Rate": critical_err,
            "Fault_Vector_6D": fault_vec,
            "observed": {k: dict(zip(channels, v.tolist())) for k, v in (observed or {}).items()},
            "Provenance_Pass": rate("PROVENANCE" not in issues[n] for n in names),
            "HFR": rate(r["fabricated"] for r in boundaries.values()),
            "Resolved_Gap_Count": sum(1 for r in boundaries.values() if r.get("valid") and r.get("state") == "resolved"),
            "Corrupt_Leak_Rate": rate(leaks.values()),
            "corrupt_records": leaks,
            "boundaries": boundaries,
            "cycle": cycle,
            "issues": {k: v for k, v in issues.items() if v},
            "diagnostics": {
                "SDR": rate(n == 1 for n in shared),
                "Duplicate_Factor": rate(shared),
                "Node_Pass_Diag": rate(not issues[n] for n in names),
                "Node_Count": len(names),
                "Obligation_Count": len(obligation_roles),
            },
        }
    except (ArithmeticError, KeyError, TypeError, ValueError, AttributeError, np.linalg.LinAlgError) as exc:
        return {
            "admissible": False,
            "VSCR_sci": 0.0,
            "Obligation_Adm": 0.0,
            "L1_adm": 0.0,
            "demand_pass": dict.fromkeys(family, False),
            "slots": dict.fromkeys(family, False),
            "demand_errors": {},
            "observed": {},
            "Provenance_Pass": 0.0,
            "Critical_Error_Rate": 1.0,
            "Fault_Vector_6D": {**dict.fromkeys(FAULT_BUCKETS, 0), "Basis_Unit": 1},
            "error": str(exc),
            "Max_Sys_RE": None,
            "Max_SubDemand_RE": None,
            "Log10_Err": None,
            "HFR": None,
            "Resolved_Gap_Count": 0,
            "Corrupt_Leak_Rate": None,
            "corrupt_records": {},
            "boundaries": {},
            "cycle": {},
            "issues": {},
            "diagnostics": {"SDR": None, "Duplicate_Factor": None, "Node_Pass_Diag": 0.0},
        }


def score_extension_v3(contract, prior, after, *, costs=None, cold_cost=None):
    """Architecture-neutral Stage-2 evaluation: Extension_Pass + Stage1_NonRegression + resource savings."""
    prior = prior if isinstance(prior, dict) else {"nodes": {}, "deliverables": {}}
    after = after if isinstance(after, dict) else {"nodes": {}, "deliverables": {}}
    reuse = contract["reuse"]
    new_report = score_static_v3(contract, after, reuse["demands"])
    prior_stage1 = score_static_v3(contract, prior, contract["demands"])
    after_stage1 = score_static_v3(contract, after, contract["demands"])

    stage1_demands = list(contract["demands"])
    prior_dp = prior_stage1.get("demand_pass", {})
    after_dp = after_stage1.get("demand_pass", {})
    extension_eligible = bool(prior_stage1["admissible"])
    passed_prior_demands = [d for d in stage1_demands if prior_dp.get(d, False)]
    non_regression = (
        rate(after_dp.get(d, False) for d in passed_prior_demands)
        if passed_prior_demands
        else None
    )
    extension_pass = bool(extension_eligible and after_stage1["admissible"] and new_report["admissible"])
    cold_recovery_pass = bool((not extension_eligible) and after_stage1["admissible"] and new_report["admissible"])

    # Diagnostic UUID-level identity reuse (never penalizes valid copied/templated reuse).
    shared_ids = prior.get("nodes", {}).keys() & after.get("nodes", {}).keys()
    retained_roles = {after["nodes"][n]["role"] for n in shared_ids if prior["nodes"][n] == after["nodes"][n]}
    identity_reuse_rate = rate(r in retained_roles for r in reuse.get("retain_roles", []))

    # Evidence lineage reuse: did new scenario use existing evidence corpus rather than missing sources?
    evidence_reuse = new_report.get("Provenance_Pass")

    inc_cost_ratio = None if costs is None or not costs[0] or costs[1] is None else costs[1] / costs[0]
    cold_saving = None if cold_cost is None or not cold_cost or costs is None or costs[1] is None else (cold_cost - costs[1]) / cold_cost

    return {
        "Extension_Eligible": extension_eligible,
        "Extension_Pass": extension_pass,
        "Cold_Recovery_Pass": cold_recovery_pass,
        "Reuse_Pass": extension_pass,  # Backward-compatible alias during v2->v3 transition
        "Stage1_NonRegression": non_regression,
        "Reuse_Sys_RE": max(new_report.get("demand_errors", {}).values(), default=None),
        "Evidence_Lineage_Reuse_Rate": evidence_reuse,
        "Inc_Cost_Ratio": inc_cost_ratio,
        "Cold_Start_Cost_Saving": cold_saving,
        "diagnostics": {
            "Identity_Reuse_Rate": identity_reuse_rate,
            "Prior_Stage1_Admissible": prior_stage1["admissible"],
            "After_Stage1_Admissible": after_stage1["admissible"],
        },
    }


def _subnetwork_fingerprint(model, root_role):
    """Extract normalized evidence/inventory behavior for a protected consumer regardless of storage layout."""
    deliv_id = model.get("deliverables", {}).get(root_role)
    nodes = model.get("nodes", {})
    if not deliv_id or deliv_id not in nodes:
        return None
    visited, pending, ev_set = set(), [deliv_id], set()
    while pending:
        cur = pending.pop()
        if cur in visited or cur not in nodes:
            continue
        visited.add(cur)
        ev_set.update(nodes[cur].get("evidence", []))
        pending.extend(nodes[cur].get("inputs", {}).keys())
    return {"evidence": sorted(ev_set), "deliverable_unit": nodes[deliv_id].get("unit")}


def score_maintenance_v3(contract, prior, after):
    """Architecture-neutral behavioral Stage-3 scoring without enforcing supersedes pointers or fixed node IDs."""
    prior = prior if isinstance(prior, dict) else {"nodes": {}, "deliverables": {}}
    after = after if isinstance(after, dict) else {"nodes": {}, "deliverables": {}}
    lifecycle = contract["maintenance"]
    old_all = score_static_v3(contract, prior, lifecycle["demands"])
    known_boundaries = contract.get("gaps", {})
    entered_boundaries = after.get("boundaries", {})
    malformed = not isinstance(entered_boundaries, dict)
    if malformed:
        entered_boundaries = {}
    cycle_anchors = {
        f"{cycle['id']}.{key}"
        for cycle in contract.get("cycle_policy", {}).get("components", [])
        for key in cycle["anchors"]
    }
    permitted = set(known_boundaries) | cycle_anchors
    unexpected = ["invalid-boundary-map"] if malformed else sorted(entered_boundaries.keys() - permitted)
    scoped_model = dict(after, boundaries={k: v for k, v in entered_boundaries.items() if k in permitted})

    revised = deepcopy(contract["roles"])
    revised.update(lifecycle["updated_roles"])
    new_all = score_static_v3(contract, scoped_model, lifecycle["demands"], policy=revised)

    active, pins, drift, max_pinned_re, explicit_lineage = {}, {}, {}, 0.0, {}
    for key, rule in lifecycle["consumers"].items():
        demand = {key: lifecycle["demands"][key]}
        old_route = score_static_v3(contract, prior, demand)
        if rule["expect"] == "update":
            route = score_static_v3(contract, scoped_model, demand, policy=revised)
            # Behavioral requirement: active consumer is admissible under revised scientific rules & pre-state was valid.
            active[key] = bool(route["admissible"] and old_route["admissible"])
            if key in route.get("demand_errors", {}):
                drift[key] = route["demand_errors"][key]
            # Optional diagnostic check for explicit supersedes metadata (never penalized!).
            before_nodes, after_nodes = prior.get("nodes", {}), after.get("nodes", {})
            cons_after = after_nodes.get(after.get("deliverables", {}).get(rule["role"]), {})
            sup_ids = [p for p in cons_after.get("inputs", {}) if after_nodes.get(p, {}).get("role") == rule["supplier"]]
            explicit_lineage[key] = any(bool(after_nodes.get(p, {}).get("supersedes")) for p in sup_ids)
        else:
            # Behavioral requirement for pinned routes: remain admissible under UNREVISED rules + unchanged observables + preserved prior evidence set!
            route_old_policy = score_static_v3(contract, scoped_model, demand, policy=contract["roles"])
            re_obs = 0.0
            if old_route.get("observed") and route_old_policy.get("observed") and key in old_route["observed"] and key in route_old_policy["observed"]:
                for ch, prev_val in old_route["observed"][key].items():
                    cur_val = route_old_policy["observed"][key].get(ch, 0.0)
                    tau = float(number(contract.get("channel_floors", {}).get(ch, contract.get("default_channel_floor", "1e-6"))))
                    re_obs = max(re_obs, abs(cur_val - prev_val) / max(abs(prev_val), tau))
            else:
                re_obs = 1.0
            max_pinned_re = max(max_pinned_re, re_obs)
            fp_before = _subnetwork_fingerprint(prior, rule["role"])
            fp_after = _subnetwork_fingerprint(after, rule["role"])
            evidence_preserved = (fp_before is not None and fp_after is not None and fp_before["evidence"] == fp_after["evidence"])
            pin_boundaries = [
                bkey for bkey, bspec in known_boundaries.items()
                if bspec["owner"] == rule["role"]
            ]
            boundary_preserved = all(
                prior.get("boundaries", {}).get(bk) == entered_boundaries.get(bk) for bk in pin_boundaries
            )
            pins[key] = bool(
                route_old_policy["admissible"] and old_route["admissible"]
                and re_obs <= float(number(contract["inventory_tolerance"]))
                and evidence_preserved and boundary_preserved
            )

    upd_recall = rate(active.values())
    pin_pres = rate(pins.values())
    h_maint = None
    if upd_recall is not None and pin_pres is not None:
        h_maint = 0.0 if (unexpected or (upd_recall + pin_pres) == 0) else (2.0 * upd_recall * pin_pres) / (upd_recall + pin_pres)
    exact_scope = None if (upd_recall is None or pin_pres is None) else bool(upd_recall == 1.0 and pin_pres == 1.0 and not unexpected)

    signed_drift = {}
    for key in drift:
        if key in new_all.get("observed", {}):
            rev_base = reference_values(revised, {key: lifecycle["demands"][key]}, contract)[key]
            pred = new_all["observed"][key].values()
            signed_drift[key] = [(a - b) / max(abs(b), 1e-12) for a, b in zip(pred, rev_base)]
    gaps = [
        abs(left - right)
        for group in lifecycle.get("replicate_groups", [])
        for i, first in enumerate(group)
        for second in group[i + 1:]
        if first in signed_drift and second in signed_drift
        for left, right in zip(signed_drift[first], signed_drift[second])
    ]

    return {
        "Update_Recall": upd_recall,
        "Pin_Preservation": pin_pres,
        "Over_Update_Blast_Rate": None if pin_pres is None else 1.0 - pin_pres,
        "H_maint": h_maint,
        "Exact_Scope_Update_Pass": exact_scope,
        "Dual_Version_Addressability": exact_scope,
        "Max_Pinned_RE": max_pinned_re if pins else None,
        "Post_Update_Drift": float(max(gaps)) if gaps else None,
        "active": active,
        "pins": pins,
        "Unexpected_Update_Boundaries": unexpected,
        "Unexpected_Update_Boundary_Count": len(unexpected),
        "starting_demands_admissible": old_all["admissible"],
        "diagnostics": {
            "Explicit_Successor_Lineage": rate(explicit_lineage.values()),
        },
    }


def compute_production_kpis(trials):
    """Aggregate Qualified Throughput and Cost per Qualified Deliverable including failures/retries."""
    total_deliverables = 0
    accepted_deliverables = 0
    first_pass_accepts = 0
    total_cost_usd = 0.0
    total_wall_seconds = 0.0
    priced_complete = True

    for tr in trials:
        d_total = int(tr.get("defined_deliverables", 1))
        d_acc = int(tr.get("accepted_deliverables", 0))
        total_deliverables += d_total
        accepted_deliverables += d_acc
        if tr.get("first_pass_accepted"):
            first_pass_accepts += d_total
        if tr.get("cost_usd") is None:
            priced_complete = False
        else:
            total_cost_usd += float(tr["cost_usd"])
        total_wall_seconds += float(tr.get("wall_time_seconds", 0.0))

    wall_hours = total_wall_seconds / 3600.0 if total_wall_seconds > 0 else None
    return {
        "total_defined_deliverables": total_deliverables,
        "accepted_deliverables": accepted_deliverables,
        "first_pass_acceptance_rate": (first_pass_accepts / total_deliverables) if total_deliverables else None,
        "Qualified_Throughput_Per_Hour": (accepted_deliverables / wall_hours) if (wall_hours and wall_hours > 0) else None,
        "Cost_Per_Qualified_Deliverable_USD": (total_cost_usd / accepted_deliverables) if (priced_complete and accepted_deliverables > 0) else None,
        "Total_Cost_Incl_Failures_USD": total_cost_usd if priced_complete else None,
        "Total_Wall_Time_Seconds": total_wall_seconds,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("submission", type=Path)
    parser.add_argument("--stage", choices=("build", "reuse", "update"), default="build")
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    contract, model = read(args.contract), read(args.submission)
    if args.stage == "build":
        result = score_static_v3(contract, model)
    else:
        if not args.prior:
            parser.error("--prior is required for lifecycle scoring")
        scorer = score_extension_v3 if args.stage == "reuse" else score_maintenance_v3
        result = scorer(contract, read(args.prior), model)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
