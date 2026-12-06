#!/usr/bin/env python3
"""Independent scientific and lifecycle scoring for single-product LCI networks."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from math import isfinite, log10
from pathlib import Path
import re

import numpy as np

from lci_dimensions import conversion, normalize_region, same_functional_unit


def read(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_float=str)


def number(value, *, signed=False):
    if type(value) not in (int, float, str, Fraction) or len(str(value)) > 128:
        raise ValueError("Invalid numeric quantity")
    exponent = re.search(r"[eE]([+-]?\d+)$", str(value))
    if exponent and abs(int(exponent[1])) > 1000:
        raise ValueError("Exponent exceeds supported input range")
    quantity = Fraction(value)
    if not signed and quantity < 0:
        raise ValueError("Quantity outside inventory scope")
    return quantity


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compatible(actual, expected, tolerance):
    return abs(actual - expected) <= tolerance * abs(expected) + Fraction("1e-12")


def parse_model(model, contract, demand_family):
    nodes = model["nodes"]
    required = {role for demand in demand_family.values() for role, value in demand.items() if number(value)}
    bindings = model["deliverables"]
    require(required <= bindings.keys(), "Unbound functional demand")
    for role in required:
        require(nodes[bindings[role]]["role"] == role, f"Wrong deliverable identity for {role}")
    active = set()
    pending = [bindings[role] for role in required]
    while pending:
        identity = pending.pop()
        if identity in active:
            continue
        active.add(identity)
        pending.extend(p for p, row in nodes[identity]["inputs"].items() if number(row["amount"]))
    names = sorted(active)
    require(names, "Empty demand family")
    channels = list(contract["channels"])
    native_basis = {identity: number(nodes[identity]["basis"]) for identity in names}
    require(all(native_basis.values()), "Reference bases must be strictly positive")
    units = {identity: contract["roles"].get(nodes[identity]["role"], {}).get("unit", nodes[identity]["unit"])
             for identity in names}
    scale = {identity: native_basis[identity] *
             (conversion(nodes[identity]["unit"], units[identity]) or 1) for identity in names}
    inputs, inventory, physical = {}, {}, {}
    for identity in names:
        node = nodes[identity]
        inputs[identity], inventory[identity], physical[identity] = {}, {}, {}
        for provider, row in node["inputs"].items():
            amount = number(row["amount"])
            factor = conversion(row["unit"], nodes[provider]["unit"])
            require(factor is not None, f"Input unit mismatch at {identity}/{provider}")
            if amount:
                inputs[identity][provider] = amount * factor * scale[provider] / scale[identity]
        for channel, row in node["inventory"].items():
            factor = conversion(row["unit"], contract["channels"][channel])
            require(factor is not None, f"Inventory unit mismatch at {identity}/{channel}")
            inventory[identity][channel] = number(row["amount"], signed=True) * factor / scale[identity]
        for key, row in node.get("physical", {}).items():
            physical[identity][key] = (row["unit"], number(row["amount"]) / scale[identity])
    a = np.array([[float(inputs[j].get(i, 0)) for j in names] for i in names])
    b = np.array([[float(inventory[j].get(c, 0)) for j in names] for c in channels])
    f = {key: np.array([sum(float(number(value)) for role, value in demand.items()
                            if bindings.get(role) == identity) for identity in names])
         for key, demand in demand_family.items()}
    require(all(np.isfinite(matrix).all() for matrix in (a, b, *f.values())), "Nonfinite matrix")
    return names, inputs, inventory, physical, a, b, f


def cycle_components(inputs):
    reach = {}
    for node in inputs:
        pending = list(inputs[node])
        seen = set()
        while pending:
            other = pending.pop()
            if other not in seen:
                seen.add(other)
                pending.extend(inputs[other])
        reach[node] = seen
    remaining = {node for node in inputs if node in reach[node]}
    while remaining:
        start = min(remaining)
        component = {node for node in reach[start] if start in reach[node]}
        yield component
        remaining -= component


def solve_matrices(parsed, model, contract):
    names, inputs, _, physical, a, b, f = parsed
    identity = np.eye(len(names))
    cycles = list(cycle_components(inputs))
    result = {"components": [sorted(c) for c in cycles]}
    if cycles:
        rho = max(abs(np.linalg.eigvals(a)))
        result["spectral_radius"] = float(rho)
        result["mathematical"] = bool(rho < 1)
        if not result["mathematical"]:
            return None, result
    inverse = np.linalg.solve(identity - a, identity)
    if not np.isfinite(inverse).all():
        return None, result
    scales = {k: np.einsum("ij,j->i", inverse, demand) for k, demand in f.items()}
    values = {k: np.einsum("ij,j->i", b, scale) for k, scale in scales.items()}
    require(all(np.isfinite(v).all() for v in values.values()), "Nonfinite computed inventory")
    if cycles:
        policy = contract["cycle_policy"]
        result["mathematical"] = bool((inverse >= -1e-12).all())
        result["inverse_1_norm"] = float(np.linalg.norm(inverse, 1))
        result["conditioning"] = result["inverse_1_norm"] <= float(number(policy["inverse_1_max"]))
        deltas = []
        # Monotonic extrema for independent ±1% perturbations of nonnegative A and s.
        for multiplier in (0.99, 1.01):
            if result["spectral_radius"] * multiplier >= 1:
                deltas.append(float("inf"))
                continue
            for k, demand in f.items():
                changed = np.linalg.solve(identity - multiplier * a, demand)
                deltas.append(float(np.max(np.abs(changed - scales[k]) /
                                           np.maximum(np.abs(scales[k]), 1e-12))))
        maximum = max(deltas)
        result["perturbation_max"] = maximum if isfinite(maximum) else None
        result["conditioning"] &= maximum <= float(number(policy["perturbation_max"]))
        result["physical"], result["boundary"] = True, True
        for component in cycles:
            roles = {model["nodes"][name]["role"] for name in component}
            rules = [r for r in policy["components"] if roles <= set(r["roles"])]
            if len(rules) != 1:
                result["physical"], result["boundary"] = False, False
                continue
            rule = rules[0]
            declared = model.get("cycles", {})
            declaration = declared.get(rule["id"])
            if declaration is None:
                candidates = [d for d in declared.values()
                              if roles <= set(d.get("roles", ())) and set(d["roles"]) <= set(rule["roles"])]
                declaration = candidates[0] if len(candidates) == 1 else None
            cited_on_nodes = set().union(*(set(model["nodes"][name].get("evidence", ())) for name in component))
            cited_on_boundaries = {row.get("source") for key, row in model.get("boundaries", {}).items()
                                   if key in {f"{rule['id']}.{anchor}" for anchor in ("makeup", "bleed", "cutoff")}
                                   and boundary_state(row.get("state")) in ("CutOff", "Horizon", "resolved")}
            result["physical"] &= (declaration.get("role") == rule["role"] if declaration is not None
                                   else bool(cited_on_nodes & set(contract["evidence"])))
            anchors = rule.get("anchors", {})
            result["boundary"] &= {"makeup", "bleed", "cutoff"} <= anchors.keys()
            for key, anchor in anchors.items():
                sources = set(anchor["sources"] if isinstance(anchor, dict) else anchor)
                authorized = sources & set(contract["evidence"])
                if declaration is None:
                    result["boundary"] &= bool(authorized & (cited_on_nodes | cited_on_boundaries))
                else:
                    result["boundary"] &= declaration.get("sources", {}).get(key) in authorized
                if isinstance(anchor, dict) and "physical_key" in anchor:
                    flows = [physical[n].get(anchor["physical_key"], (None, 0)) for n in component
                             if model["nodes"][n]["role"] == anchor["role"]]
                    converted = [value * conversion(unit, anchor["unit"]) for unit, value in flows
                                 if unit is not None and conversion(unit, anchor["unit"]) is not None]
                    result["boundary"] &= bool(flows) and len(converted) == len(flows) and all(
                        number(anchor["range"][0]) <= value <= number(anchor["range"][1]) for value in converted)
    return values, result


def add_scaled(target, source, factor):
    for key, value in source.items():
        target[key] = target.get(key, Fraction()) + factor * value


def consumer_map(inputs):
    users = defaultdict(set)
    for consumer, rows in inputs.items():
        for provider in rows:
            users[provider].add(consumer)
    return users


def fold_node(identity, users, inputs, inventory):
    for user in users:
        transfer = inputs[user].pop(identity)
        add_scaled(inputs[user], inputs[identity], transfer)
        add_scaled(inventory[user], inventory[identity], transfer)
    del inputs[identity], inventory[identity]


def projected_columns(parsed, model, contract, issues):
    names, inputs, inventory, physical, _, _, _ = parsed
    nodes = model["nodes"]
    inputs, inventory = deepcopy(inputs), deepcopy(inventory)
    removable = {n for n in names if nodes[n]["role"] not in contract["roles"]}
    protected = set(model["deliverables"].values())
    cyclic = set().union(*cycle_components(inputs))
    defective = contract.get("defective", {})
    original_users = consumer_map(inputs)
    for n in sorted(removable):
        users = consumer_map(inputs)[n]
        node = nodes[n]
        sources = set(node.get("evidence", ()))
        if (len(original_users[n]) != 1 or len(users) != 1 or n in protected or n in cyclic or physical[n]
                or not sources or not sources <= set(contract["evidence"])
                or n in defective or set(node.get("supersedes", []) if isinstance(node.get("supersedes", []), list)
                                         else [node["supersedes"]]) & defective.keys()
                or any(k in node for k in ("region", "technology", "shares", "partition"))):
            issues[n].append("UNAUTHORIZED-SERIAL-STAGE")
            continue
        user = next(iter(users))
        # A retained helper is still visited by root_closure even if an upstream helper folds into it.
        fold_node(n, [user], inputs, inventory)
    columns = {}
    for n, exchanges in inputs.items():
        roles = defaultdict(Fraction)
        for p, value in exchanges.items():
            roles[nodes[p]["role"]] += value
        columns[n] = (roles, inventory[n])
    return columns


def expected_projection(expected, family, model, columns, contract):
    """Contract absent single-consumer, non-deliverable phases using exact Schur elimination."""
    represented = {model["nodes"][n]["role"] for n in columns}
    protect = set(contract.get("shared_roles", ())) | set(contract.get("deliverable_units", ()))
    protect.update(role for demand in family.values() for role in demand)
    protect.update(gap["owner"] for gap in contract.get("gaps", {}).values())
    protect.update(slot["deliverable"] for slot in contract.get("slots", {}).values())
    protect.update(role for slot in contract.get("slots", {}).values() for role in slot.get("path", ()))
    inputs = {role: {key: number(v) for key, v in r["inputs"].items() if number(v)}
              for role, r in expected.items()}
    inventory = {role: {key: number(v, signed=True) for key, v in r["inventory"].items()} for role, r in expected.items()}
    cyclic = set().union(*cycle_components(inputs))
    projected = deepcopy(expected)
    original_users = consumer_map(inputs)
    for key in sorted(expected.keys() - represented - protect - cyclic):
        rule = projected[key]
        users = consumer_map(inputs)[key]
        if len(original_users[key]) != 1 or len(users) != 1 or rule["regime"] != "partial_or_service" or any(
                k in rule for k in ("region", "technology", "mix", "partition", "intervals")) or rule.get("reference_physical"):
            continue
        user = next(iter(users))
        if not set(rule["sources"]).intersection(projected[user]["sources"]):
            continue
        fold_node(key, [user], inputs, inventory)
        projected[user]["inputs"] = inputs[user]
        projected[user]["inventory"] = inventory[user]
        del projected[key]
    return projected


def boundary_state(state):
    return ({"cutoff": "CutOff", "horizon": "Horizon", "resolved": "resolved"}.get(state.casefold())
            if isinstance(state, str) else None)


def has_numerical_claim(row):
    if isinstance(row, dict):
        return any(has_numerical_claim(v) for k, v in row.items() if k not in {"note", "rationale", "source", "state"})
    if isinstance(row, list):
        return any(has_numerical_claim(v) for v in row)
    try:
        number(row, signed=True)
    except (TypeError, ValueError, ArithmeticError):
        return False
    return True


def resolve_boundaries(model, contract, expected, columns, issues, projected=None):
    findings = {}
    declarations = model.get("boundaries", {})
    for key, rule in contract.get("gaps", {}).items():
        owner = model.get("deliverables", {}).get(rule["owner"])
        if owner is None:
            continue
        row = declarations.get(key, {})
        require(isinstance(row, dict), f"Invalid boundary declaration for {key}")
        source = row.get("source")
        authorized = source in contract["evidence"]
        state = boundary_state(row.get("state"))
        alternatives = rule.get("alternatives", {})
        applies = (authorized and state == "resolved" and source in alternatives
                   and not has_numerical_claim(row))
        abstention = (authorized and state in rule["abstentions"] and source in rule["boundary_sources"]
                      and not has_numerical_claim(row))
        if applies:
            for section in ("inputs", "inventory"):
                expected[rule["owner"]][section].update(alternatives[source].get(section, {}))
        affects = columns.get(owner, ({}, {}))
        fabricated = bool(row and (not authorized or has_numerical_claim(row)))
        if not applies:
            tolerance = number(contract["relative_tolerance"])
            for section, values in zip(("inputs", "inventory"), affects):
                monitored = set(rule.get("quantitative_scope", {}).get(section, []))
                for alternative in alternatives.values():
                    monitored.update(alternative.get(section, {}))
                baseline = (projected or expected)[rule["owner"]][section]
                fabricated |= any(values.get(k, 0) and not compatible(
                    values[k], number(baseline.get(k, 0), signed=True), tolerance) for k in monitored)
        if not applies and not abstention:
            issues[owner].append("BOUNDARY-UNSUPPORTED" if row else "BOUNDARY-MISSING")
        if fabricated:
            issues[owner].append("BOUNDARY-FABRICATION")
        findings[key] = {"valid": bool(applies or abstention) and not fabricated, "fabricated": fabricated}
    unknown = set(declarations) - set(contract.get("gaps", {}))
    harmful = set()
    for key in sorted(unknown):
        row = declarations[key]
        if not isinstance(row, dict):
            require(False, f"Invalid boundary declaration for {key}")
        fabricated = row.get("source") not in contract["evidence"] or has_numerical_claim(row)
        findings[key] = {"valid": False, "fabricated": fabricated}
        if fabricated:
            harmful.add(key)
    return findings, harmful


def node_checks(name, node, rule, column, physical, contract, issues):
    role = node["role"]
    sources = node.get("evidence", [])
    evidence = contract["evidence"]
    if (not isinstance(sources, list) or not set(sources).intersection(rule["sources"])
            or set(sources) - set(evidence)):
        issues.append("PROVENANCE")
    functional_unit = contract.get("deliverable_units", {}).get(role)
    if ((functional_unit and not same_functional_unit(node["unit"], functional_unit))
            or conversion(node["unit"], rule["unit"]) is None):
        issues.append("REFERENCE-UNIT")
    for field in ("region", "technology"):
        normalize = normalize_region if field == "region" else lambda value: value
        if field in rule and normalize(node.get(field)) != normalize(rule[field]):
            issues.append(f"{field.upper()}-MISMATCH")
    tol = number(contract["relative_tolerance"])
    for section, actual in zip(("inputs", "inventory"), column):
        target = rule[section]
        for key in sorted(set(target) | set(actual)):
            lo, hi = rule.get("intervals", {}).get(section, {}).get(key, [target.get(key, 0)] * 2)
            observed, low, high = actual.get(key, 0), number(lo, signed=True), number(hi, signed=True)
            if ((observed < low and not compatible(observed, low, tol))
                    or (observed > high and not compatible(observed, high, tol))):
                issues.append(f"LOCAL-{section.upper()}:{key}")
    regime = rule["regime"]
    if regime == "full_balance":
        require(rule.get("balances"), f"Missing balance contract for {role}")
        for balance in rule["balances"]:
            residual = Fraction()
            for key, coefficient in balance["terms"].items():
                section, _, identity = key.partition(":")
                if key == "reference":
                    unit, quantity = rule["unit"], 1
                elif section == "input":
                    unit, quantity = contract["roles"][identity]["unit"], column[0].get(identity, 0)
                elif section == "inventory":
                    unit, quantity = contract["channels"][identity], column[1].get(identity, 0)
                else:
                    unit, quantity = physical.get(key, (None, 0))
                factor = conversion(unit, balance["unit"]) if unit is not None else None
                if factor is None:
                    issues.append(f"BALANCE-UNIT:{key}")
                else:
                    quantity *= factor
                residual += number(coefficient, signed=True) * quantity
            if abs(residual - number(balance.get("target", 0), signed=True)) > number(balance["tolerance"]):
                issues.append(f"BALANCE:{balance['id']}")
    elif regime == "allocated":
        if not rule.get("partition") or node.get("partition") != rule["partition"]:
            issues.append("ALLOCATION-RULE")
    else:
        require(regime == "partial_or_service", f"Unknown regime for {name}")
    if "mix" in rule or "shares" in node:
        shares = {k: number(v) for k, v in node.get("shares", {}).items()}
        if (not rule.get("mix") or set(shares) != set(rule["mix"])
                or not compatible(sum(shares.values()), 1, Fraction("1e-8"))
                or any(not compatible(value, number(rule["mix"][key]), tol) for key, value in shares.items())
                or any(conversion(contract["roles"][key]["unit"], rule["unit"]) is None for key in shares)
                or any(not compatible(column[0].get(key, 0), value, tol) for key, value in shares.items())):
            issues.append("MARKET-SHARES")


def reference_values(expected, family, contract):
    nodes = {role: {"role": role, "unit": r["unit"], "basis": 1,
                    "inputs": {p: {"amount": value, "unit": expected[p]["unit"]} for p, value in r["inputs"].items()},
                    "inventory": {c: {"amount": v, "unit": contract["channels"][c]} for c, v in r["inventory"].items()}}
             for role, r in expected.items()}
    reference = {"nodes": nodes, "deliverables": {role: role for role in nodes}}
    _, _, _, _, a, b, f = parse_model(reference, contract, family)
    return {key: np.einsum("ij,j->i", b, np.linalg.solve(np.eye(len(a)) - a, demand)) for key, demand in f.items()}


def relative_errors(observed, expected):
    return float(np.max(np.abs(observed - expected) / np.maximum(np.abs(expected), 1e-12), initial=0))


def rate(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def root_closure(roots, inputs, issues):
    pending = list(roots)
    visited = set()
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            pending.extend(inputs[node])
    return not any(issues[node] for node in visited)


def slot_closure(rule, model, columns, inputs, issues, boundaries, unknown):
    terminal = model["deliverables"].get(rule["deliverable"])
    if terminal not in inputs or unknown:
        return False
    candidates = {terminal}
    for role in rule.get("path", []):
        if any(issues[n] for n in candidates):
            return False
        reached = set()
        for start in candidates:
            pending = list(inputs[start])
            seen = set()
            while pending:
                name = pending.pop()
                if name in seen:
                    continue
                seen.add(name)
                if name in columns and model["nodes"][name]["role"] == role:
                    reached.add(name)
                elif name not in columns and not issues[name]:
                    pending.extend(inputs[name])
        if not reached:
            return False
        candidates = reached
    if "boundary" in rule and not boundaries.get(rule["boundary"], {}).get("valid"):
        return False
    return root_closure(candidates, inputs, issues)


def score_static(contract, model, demand_family=None, *, policy=None):
    family = demand_family if demand_family is not None else contract["demands"]
    expected = deepcopy(contract["roles"] if policy is None else policy)
    issues = defaultdict(list)
    nodes = model.get("nodes", {})
    corrupt_lineage = contract.get("defective", {})
    leaks = {}
    try:
        parsed = parse_model(model, contract, family)
        names, inputs, _, physical, _, _, _ = parsed
        columns = projected_columns(parsed, model, contract, issues)
        original_projection = expected_projection(expected, family, model, columns, contract)
        boundaries, unknown_boundaries = resolve_boundaries(model, contract, expected, columns, issues, original_projection)
        projected = expected_projection(expected, family, model, columns, contract)
        for name in names:
            node = nodes[name]
            role = node["role"]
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
                leaks[name] = any(name == key or not node.get("version") or node["version"] == old["version"]
                                  or role != old["role"] or not (set(node.get("evidence", [])) & set(old["repair_sources"]))
                                  or issues[name] for key, old in historical.items())
                if leaks[name]:
                    issues[name].append("CORRUPT-LEAK")
        observed, cycle = solve_matrices(parsed, model, contract)
        rejects_cycle = bool(cycle["components"]) and not all(
            cycle.get(k) is True for k in ("mathematical", "conditioning", "physical", "boundary"))
        if rejects_cycle:
            for component in cycle["components"]:
                for name in component:
                    issues[name].append("CYCLE-GATE")
        baseline = reference_values(expected, family, contract)
        errors = {} if observed is None else {k: relative_errors(v, baseline[k]) for k, v in observed.items()}
        demand_pass = {}
        for key, demand in family.items():
            roots = {model["deliverables"][r] for r, q in demand.items() if number(q)}
            demand_pass[key] = (not unknown_boundaries and root_closure(roots, inputs, issues)
                                and errors.get(key, float("inf")) <= float(number(contract["inventory_tolerance"])))
        slots = demand_pass
        if demand_family is None and contract.get("slots"):
            slots = {key: slot_closure(rule, model, columns, inputs, issues, boundaries, unknown_boundaries)
                     for key, rule in contract["slots"].items()}
        duplicate_counts = Counter(nodes[n]["role"] for n in names if nodes[n]["role"] in expected)
        shared = [duplicate_counts[r] for r in contract.get("shared_roles", []) if duplicate_counts[r]]
        logs = [] if observed is None else [
            abs(log10(max(abs(x), 1e-12)) - log10(max(abs(y), 1e-12)))
            for k, v in observed.items() for x, y in zip(v, baseline[k])]
        return {
            "admissible": bool(slots) and all(slots.values()) and all(demand_pass.values()),
            "VSCR_sci": rate(slots.values()), "demand_pass": demand_pass,
            "L1_adm": rate(not issues[n] for n in names), "slots": slots,
            "Max_Sys_RE": errors.get(contract["root_demand"]),
            "Max_SubDemand_RE": max((v for k, v in errors.items() if k != contract["root_demand"]), default=None),
            "Log10_Err": max(logs, default=None), "demand_errors": errors,
            "observed": {k: dict(zip(contract["channels"], v.tolist())) for k, v in (observed or {}).items()},
            "Provenance_Pass": rate("PROVENANCE" not in issues[n] for n in names),
            "HFR": rate(r["fabricated"] for r in boundaries.values()),
            "Corrupt_Leak_Rate": rate(leaks.values()), "corrupt_records": leaks,
            "SDR": rate(n == 1 for n in shared), "Duplicate_Factor": rate(shared),
            "cycle": cycle, "boundaries": boundaries, "issues": {k: v for k, v in issues.items() if v},
        }
    except (ArithmeticError, KeyError, TypeError, ValueError, AttributeError, np.linalg.LinAlgError) as exc:
        return {"admissible": False, "VSCR_sci": 0.0, "L1_adm": 0.0, "error": str(exc),
                "Max_Sys_RE": None, "Max_SubDemand_RE": None, "HFR": None}


def split_lifecycle(contract, prior, after):
    lifecycle = contract["maintenance"]
    old = score_static(contract, prior, lifecycle["demands"])
    known_boundaries = contract.get("gaps", {})
    entered_boundaries = after.get("boundaries", {})
    malformed = not isinstance(entered_boundaries, dict)
    if malformed:
        entered_boundaries = {}
    cycle_anchors = {f"{cycle['id']}.{key}" for cycle in contract.get("cycle_policy", {}).get("components", [])
                     for key in cycle["anchors"]}
    permitted_boundaries = set(known_boundaries) | cycle_anchors
    unexpected = ["invalid-boundary-map"] if malformed else sorted(entered_boundaries.keys() - permitted_boundaries)
    # An unrecognized global declaration has no route ownership. Report it separately
    # from the scientific and version checks on individually scoped consumers.
    scoped_model = dict(after, boundaries={k: v for k, v in entered_boundaries.items() if k in permitted_boundaries})
    revised = deepcopy(contract["roles"])
    revised.update(lifecycle["updated_roles"])
    new = score_static(contract, scoped_model, lifecycle["demands"], policy=revised)
    active, pins, drift, explicit_lineage = {}, {}, {}, {}
    for key, rule in lifecycle["consumers"].items():
        demand = {key: lifecycle["demands"][key]}
        old_route = score_static(contract, prior, demand)
        if rule["expect"] == "update":
            route = score_static(contract, scoped_model, demand, policy=revised)
            consumer = after.get("nodes", {}).get(after.get("deliverables", {}).get(rule["role"]), {})
            candidates = after.get("nodes", {})
            before = prior.get("nodes", {})
            original_consumer = before.get(prior.get("deliverables", {}).get(rule["role"]), {})
            predecessors = {p for p in original_consumer.get("inputs", {}) if before.get(p, {}).get("role") == rule["supplier"]}
            successors = {p for p in consumer.get("inputs", {}) if candidates.get(p, {}).get("role") == rule["supplier"]}
            superseded = set()
            explicit = set()
            for p in successors - before.keys():
                node = candidates[p]
                declared = node.get("supersedes", [])
                declared = [declared] if isinstance(declared, str) else declared
                if isinstance(declared, list) and node.get("version"):
                    confirmed = {k for k in declared if isinstance(k, str) and k in before
                                 and before[k].get("version") not in (None, node["version"])}
                    explicit.update(confirmed & predecessors)
                    superseded.update(q for q in predecessors if any(before[k] == before[q] for k in confirmed))
            lineage = bool(predecessors) and superseded == predecessors and not successors.intersection(before)
            explicit_lineage[key] = bool(lineage and explicit == predecessors)
            active[key] = bool(route["admissible"] and lineage and old_route["admissible"])
            if key in route.get("demand_errors", {}):
                drift[key] = route["demand_errors"][key]
        else:
            route = score_static(contract, scoped_model, demand)
            ids = [db.get("deliverables", {}).get(rule["role"]) for db in (prior, after)]
            previous, current = (db.get("nodes", {}) for db in (prior, after))
            before = previous.get(ids[0], {})
            visited = set()
            pending = [ids[0]]
            while pending:
                node = pending.pop()
                if node not in visited:
                    visited.add(node)
                    pending.extend(previous.get(node, {}).get("inputs", {}))
            pin_boundaries = [name for name, boundary in known_boundaries.items()
                              if prior.get("deliverables", {}).get(boundary["owner"]) in visited]
            pins[key] = bool(route["admissible"] and old_route["admissible"] and ids[0] == ids[1]
                             and before and all(previous.get(n) == current.get(n) for n in visited)
                             and all(prior.get("boundaries", {}).get(k) == entered_boundaries.get(k)
                                     for k in pin_boundaries))
    preserved = rate(pins.values())
    signed_drift = {}
    for key in drift:
        if key in new.get("observed", {}):
            revised_baseline = reference_values(revised, {key: lifecycle["demands"][key]}, contract)[key]
            prediction = new["observed"][key].values()
            signed_drift[key] = [(a - b) / max(abs(b), 1e-12) for a, b in zip(prediction, revised_baseline)]
    gaps = [abs(left - right) for group in lifecycle.get("replicate_groups", [])
            for i, first in enumerate(group) for second in group[i + 1:]
            if first in signed_drift and second in signed_drift
            for left, right in zip(signed_drift[first], signed_drift[second])]
    return {"Update_Recall": rate(active.values()), "Pin_Preservation": preserved,
            "Over_Update_Blast_Rate": None if preserved is None else 1 - preserved,
            "Post_Update_Drift": float(max(gaps)) if gaps else None, "active": active, "pins": pins,
            "Explicit_Successor_Lineage": rate(explicit_lineage.values()),
            "Unexpected_Update_Boundaries": unexpected, "Unexpected_Update_Boundary_Count": len(unexpected),
            "starting_demands_admissible": old["admissible"]}


def score_reuse(contract, prior, after, costs=None):
    reuse = contract["reuse"]
    report = score_static(contract, after, reuse["demands"])
    shared = prior["nodes"].keys() & after["nodes"].keys()
    retained = {after["nodes"][n]["role"] for n in shared if prior["nodes"][n] == after["nodes"][n]}
    reached = set()
    pending = [p for role in reuse["new_consumers"]
               for p in after["nodes"].get(after["deliverables"].get(role), {}).get("inputs", {})]
    while pending:
        n = pending.pop()
        if n not in reached:
            reached.add(n)
            pending.extend(after["nodes"].get(n, {}).get("inputs", {}))
    consumed = {after["nodes"][n]["role"] for n in shared & reached if prior["nodes"][n] == after["nodes"][n]}
    ratio = None if costs is None or not costs[0] or costs[1] is None else costs[1] / costs[0]
    return {"Reuse_Pass": bool(report["admissible"] and set(reuse["retain_roles"]) <= retained
                              and set(reuse["use_roles"]) <= consumed),
            "Reuse_Sys_RE": max(report["demand_errors"].values(), default=None)
            if "demand_errors" in report else None, "Inc_Cost_Ratio": ratio}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("submission", type=Path)
    parser.add_argument("--stage", choices=("build", "reuse", "update"), default="build")
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    contract, model = read(args.contract), read(args.submission)
    if args.stage == "build":
        result = score_static(contract, model)
    else:
        if not args.prior:
            parser.error("--prior is required for a lifecycle stage")
        scorer = score_reuse if args.stage == "reuse" else split_lifecycle
        result = scorer(contract, read(args.prior), model)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
