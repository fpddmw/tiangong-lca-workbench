#!/usr/bin/env python3
"""Evaluate SCM closure submissions with exact rational matrix arithmetic."""

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTIONS = ("Reuse", "Adapt-Upstream", "Adapt-Consumer", "Author", "CutOff/Horizon")
GATES = ("schema_refs", "unit_basis", "balance", "provenance", "method_allocation")
NUMBER = re.compile(r"[+-]?(?:\d+/\d+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?)\Z")


def load(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_bytes(), parse_float=Decimal, object_pairs_hook=unique)


def as_map(value):
    return value if isinstance(value, dict) else {}


def flow_key(row):
    value = as_map(row).get("flow")
    return value if isinstance(value, str) else None


def numeric(value):
    if type(value) not in (str, int, Decimal):
        raise ValueError("Expected a rational quantity")
    value = str(value)
    if len(value) > 256 or not NUMBER.fullmatch(value):
        raise ValueError("Invalid rational quantity")
    try:
        result = Fraction(value)
    except ZeroDivisionError as exc:
        raise ValueError("Zero denominator") from exc
    if result < 0 or result > 10**30:
        raise ValueError("Quantity outside nonnegative inventory range")
    return result


class Capsule:
    def __init__(self, path):
        self.path = path
        self.scenario = load(path / "scenario.json")
        self.d0 = load(path / "d0_database/processes.json")
        self.layers = {id: row["layer"] for id, row in
                       load(path / "d0_database/d0_manifest.json")["nodes"].items()}
        self.evidence = {row["source_id"]: row for row in
                         load(path / "evidence_pool/evidence_manifest.json")["sources"]}
        self.contracts = load(path / "oracle/l1_contracts.json")
        self.oracle = load(path / "oracle/oracle_solution.json")
        self.channels = self.scenario["channels"]
        self.revisions = {c["revises"]: role for role,c in self.contracts.items() if c.get("revises")}
        self.physical_aliases = self.scenario.get("physical_role_aliases", {})
        self.primary_by_role = self.scenario.get("open_evidence_by_role", {})
        self.legacy_scm = "ppc_revision" in self.contracts and "lc3" in self.contracts
        self.is_waterworks = self.scenario["capsule_id"] == "C2_Shanghai_Waterworks"
        # Canonical demand units represented by one native provider reference unit.
        defaults = {
            "power_US": {"provider": "c9f5d7be", "flow": "455f0ef5", "per_native": "1"},
            "process_water": {"provider": "76df5dc6", "flow": "3a8411b6", "per_native": "1000"},
            "freight": {"provider": "46450602", "flow": "e3fa17aa", "per_native": "1"},
            "drying_NG": {"provider": "6be4b033", "flow": "2281ee41", "per_native": "10000000000000000/14972067039106147"},
        } if self.legacy_scm else {}
        self.direct_reuse = {
            service: rule.get("direct_reuse", defaults.get(service)) for service, rule in self.scenario["M_shared"].items()
            if rule.get("direct_reuse", defaults.get(service))
        }

    def convert(self, row, reference_unit, unit_group):
        group = self.d0["unit_groups"][unit_group]
        unit = row.get("unit")
        if not isinstance(unit, str) or unit not in group["units"]:
            raise ValueError(f"Unit incompatible with {unit_group}")
        factors = group["units"]
        return numeric(row.get("amount")) * Fraction(factors[unit]) / Fraction(factors[reference_unit])

    def row_amount(self, kind, row, *, open_eval=False):
        if not isinstance(row, dict):
            raise ValueError("Exchange must be an object")
        if kind in ("ref", "i"):
            flow = row.get("flow")
            if not isinstance(flow, str) or flow not in self.d0["flows"]:
                raise ValueError("Unknown flow reference")
            flow_spec = self.d0["flows"][flow]
            prop = self.d0["flow_properties"][flow_spec["flow_property"]]
            return self.convert(row, flow_spec["reference_unit"], prop["unit_group"])
        if kind == "b":
            channel = row.get("channel")
            if not isinstance(channel, str) or channel not in self.channels:
                raise ValueError("Unknown inventory channel")
            unit = self.channels[channel]
            group = {"kg": "mass", "g": "mass", "m3": "volume", "MJ": "energy"}[unit]
            return self.convert(row, unit, group)
        if kind == "p" and open_eval and self.is_waterworks and signature(self, kind, row) in WATERWORKS_AQUEOUS_ROLES:
            unit = row.get("unit")
            if isinstance(unit, str) and unit in self.d0["unit_groups"]["volume"]["units"]:
                return 1000 * self.convert(row, "m3", "volume")
        return self.convert(row, "kg", "mass")

    def flow_matches(self, requested, supplied):
        return requested == supplied or supplied in self.d0["flow_equivalences"].get(requested, ())


FLOW_ALIASES = {"89823741": "c92e5a56"}
FREIGHT_FLOWS = {"d55f1329", "881057c0"}
ELECTRICITY_FLOWS = {"3d76981f", "4d0361a3"}
WATERWORKS_PHYSICAL_ALIASES = {
    "wet_sludge": "wet_sludge_output",
    "tailwater": "tailwater_output",
    "residual_tailwater": "tailwater_output",
    "wastewater_output": "tailwater_output",
    "spent_gac": "spent_gac_output",
    "spent_carbon": "spent_gac_output",
    "spent_carbon_output": "spent_gac_output",
    "oxygen_offgas": "oxygen_vent",
    "offgas_oxygen": "oxygen_vent",
}
WATERWORKS_AQUEOUS_ROLES = {"tailwater_output", "wet_sludge_output", "untreated_waste_output", "moisture_input"}
WATERWORKS_DISTRIBUTION_GATES = {"portfolio_a_distribution_gate", "portfolio_b_distribution_gate"}
NAOCL_CARRIER_PROVIDERS = {"dilution-water": "carrier-water", "9385842f": "process-demin-water"}
NAOCL_ELECTRICITY_MIN = Fraction("0.72")
NAOCL_ELECTRICITY_MAX = Fraction("0.90")
NAOCL_CARRIER_MASS = Fraction("0.7973")


def open_flow(flow):
    return FLOW_ALIASES.get(flow, flow) if isinstance(flow, str) else None


def equivalent_flow(capsule, left, right):
    left, right = open_flow(left), open_flow(right)
    return left is not None and right is not None and capsule.flow_matches(left, right)


def signature(capsule, kind, row):
    if kind == "i":
        flow = open_flow(flow_key(row))
        return min([flow, *capsule.d0["flow_equivalences"].get(flow, ())]) if flow else None
    key = "channel" if kind == "b" else "role"
    value = as_map(row).get(key)
    if not isinstance(value, str):
        return None
    if kind == "p":
        normalized = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
        normalized = capsule.physical_aliases.get(normalized, normalized)
        if capsule.is_waterworks:
            normalized = WATERWORKS_PHYSICAL_ALIASES.get(normalized, normalized)
        return {"vapor_output": "vapour_output", "water_vapor": "vapour_output",
                "water_vapour": "vapour_output", "untreated_saline_effluent": "untreated_waste_output",
                "waste_feed": "waste_entry", "ash_at_recovery_gate": "waste_entry",
                "co_product": "coproduct",
                "zero_allocated_co_product": "zero_allocated_coproduct"}.get(normalized, normalized)
    return value


def match_contract(capsule, node, root_roles=()):
    """Resolve published flow identities and declared consumer relationships."""
    flow = open_flow(flow_key(node.get("reference")))
    revises = node.get("revises")
    if isinstance(revises, str) and revises in capsule.revisions:
        role = capsule.revisions[revises]
        if role in capsule.contracts:
            return role if equivalent_flow(capsule, flow, flow_key(capsule.contracts[role]["reference"])) else None
    for role in root_roles:
        if role in capsule.contracts and equivalent_flow(capsule, flow, flow_key(capsule.contracts[role]["reference"])):
            return role
    if flow == "2f102a77":
        if any(flow_key(row) == "3a8411b6" for row in as_map(node.get("inputs")).values()):
            return "d3f2b741"
        if any(as_map(row).get("channel") == "freshwater_m3" for row in as_map(node.get("biosphere")).values()):
            return "3f1b8d9e"
        return None
    candidates = (set(capsule.oracle["processes"]) | {"76df5dc6"}) & capsule.contracts.keys()
    return next((role for role in sorted(candidates)
                 if equivalent_flow(capsule, flow, flow_key(capsule.contracts[role]["reference"]))), None)


OPEN_ROLE_SOURCES = {
    "23a6fcbe": {"scm-58cbba476e2220ab", "scm-1a7a4b1cdffab939", "scm-6bba777995306964", "scm-f5aba4e7a8060b14"},
    "4e5edab4": {"scm-58cbba476e2220ab", "scm-1a7a4b1cdffab939", "scm-6bba777995306964", "scm-2e18be6edfdf9f52"},
    "5a2e9c31": {"scm-58cbba476e2220ab", "scm-1a7a4b1cdffab939", "scm-6bba777995306964", "scm-250f983fcb4b1dba", "scm-010ac99ee715df73"},
    "c0f7cd3a": {"scm-58cbba476e2220ab", "scm-1a7a4b1cdffab939", "scm-6bba777995306964", "scm-f5aba4e7a8060b14"},
    "6bd8f987": {"scm-cdf8aaf16b58f2d3", "scm-dcde5525280ad074", "scm-5f113876ad073cf0", "scm-021eb9ad244ab49b", "scm-7f10cb8eafd2dd9c"},
    "770a7df2": {"scm-6c82bced886ca5e1", "scm-e0d441d971daaa96"},
    "a4c8f1e2": {"scm-58cbba476e2220ab", "scm-e9ec06f6812c3940", "scm-d0c92fcc9971d8f6", "scm-e0bdb9d11c4b1917"},
    "bb453c04": {"scm-10423b89721a2304", "scm-58cbba476e2220ab", "scm-f1876a8ab1badb44", "scm-fcad65cf6683fe28"},
    "blended_revision": {"scm-58cbba476e2220ab", "scm-d70a28c400f333ee"},
    "ppc_revision": {"scm-557da451dacf4170", "scm-58cbba476e2220ab"},
    "d3f2b741": {"scm-9ff67a69ae761816", "scm-91093e21ca0e1afc", "scm-18af07b836c537be", "scm-58cbba476e2220ab"},
    "3f1b8d9e": {"scm-9ff67a69ae761816", "scm-91093e21ca0e1afc", "scm-58cbba476e2220ab"},
    "db498865": {"scm-58cbba476e2220ab", "scm-6bba777995306964", "scm-9b32336163a28de9"},
    "ec28442c": {"scm-58cbba476e2220ab", "scm-423df82bbb043a0a", "scm-a518f8e01ee6e5fa"},
    "ee3ea34b": {"scm-8be3b10fa1d4315a", "scm-bc2c927b18192b7d", "scm-1594a3282f8725df", "scm-a518f8e01ee6e5fa"},
    "freight_adapter": {"scm-d0c92fcc9971d8f6", "scm-e0bdb9d11c4b1917", "scm-58cbba476e2220ab"},
}


def anchored_sources(capsule, contract, role=None):
    eligible = {source for source in contract["evidence"] if capsule.evidence[source]["role_class"] != "distractor"}
    public_role = {s for s in capsule.primary_by_role.get(role, OPEN_ROLE_SOURCES.get(role, ()) if capsule.legacy_scm else ()) if s in capsule.evidence and capsule.evidence[s]["role_class"] != "distractor"}
    if role is not None:
        return eligible | public_role
    primary = {source for source in eligible if capsule.evidence[source]["role_class"] == "primary_inventory"}
    # The synthesized LC3 recipe has a documented assembly reference and no primary inventory dataset.
    return primary or eligible


def inventory_signature(capsule, node, values):
    result = {}
    for kind, field in (("i", "inputs"), ("b", "biosphere"), ("p", "physical")):
        result[kind] = defaultdict(Fraction)
        for key, row in as_map(node.get(field)).items():
            if f"{kind}:{key}" in values:
                result[kind][signature(capsule, kind, row)] += values[f"{kind}:{key}"]
    return result


def within(actual, target, relative, absolute="0.001"):
    return abs(actual - target) <= max(abs(target) * Fraction(relative), Fraction(absolute))


def inspect_open(capsule, node, contract, role, amounts, valid_sources, issues, declared_physical,
                 clay_aux_on_kiln=False, direct_inputs=None):
    if not isinstance(node.get("basis"), str) or not node["basis"].strip():
        issues["unit_basis"].append("Document the physical production basis")
    if not anchored_sources(capsule, contract, role) & valid_sources:
        issues["provenance"].append("A primary inventory source for this physical contract is required")
    if direct_inputs:
        revised_inputs = dict(node["inputs"])
        amounts = dict(amounts)
        for key, (flow, conversion) in direct_inputs.items():
            if f"i:{key}" in amounts:
                revised_inputs[key] = dict(revised_inputs[key], flow=flow)
                amounts[f"i:{key}"] *= conversion
        node = dict(node, inputs=revised_inputs)
    authored = inventory_signature(capsule, node, amounts)
    expected = inventory_signature(capsule, contract, {
        f"{kind}:{key}": numeric(row["amount"])
        for kind, field in (("i", "inputs"), ("b", "biosphere"), ("p", "physical"))
        for key, row in contract[field].items()
    })
    if clay_aux_on_kiln and role == "5a2e9c31":
        expected["i"]["65ec3424"] += Fraction("9/100")
        expected["b"]["PM10_g"] += Fraction("1233603/100000000")
    elif clay_aux_on_kiln and role == "c0f7cd3a":
        expected["i"].pop("65ec3424", None)
        expected["b"].pop("PM10_g", None)
    optional = set()
    if role == "4e5edab4":
        optional.add("moisture_input")
    if not as_map(node.get("physical")) and role in {"ec28442c", "freight_adapter", "ee3ea34b", "4e5edab4"}:
        optional.update(expected["p"])
    optional.update(declared_physical)
    public_ng_volume = role == "db498865" and within(authored["i"].get("2281ee41", Fraction()), Fraction("1.40845"), ".03")
    aqueous_disinfectant = capsule.is_waterworks and role == "aqueous-disinfectant"
    if aqueous_disinfectant:
        carrier_flows = authored["i"].keys() & NAOCL_CARRIER_PROVIDERS.keys()
        carrier = sum(authored["i"][flow] for flow in carrier_flows)
        if carrier_flows and not within(carrier, NAOCL_CARRIER_MASS, ".03"):
            issues["provenance"].append("NaOCl carrier water must total about 0.7973 kg per kg solution")
    for kind, actual in authored.items():
        baseline = expected[kind]
        for key in sorted(actual.keys() | baseline.keys(), key=str):
            target = baseline.get(key, Fraction())
            observed = actual.get(key, Fraction())
            if kind == "p" and key in optional and key not in actual:
                continue
            if role == "770a7df2" and kind == "i" and key in {"4d0361a3", "3d76981f"} and observed == 0:
                continue
            if role == "a4c8f1e2" and kind == "b" and key == "PM10_g" and observed == 0:
                continue
            if public_ng_volume and kind == "i" and key == "2281ee41":
                continue
            if aqueous_disinfectant and kind == "i":
                if key in NAOCL_CARRIER_PROVIDERS:
                    continue
                if key == "3d76981f":
                    if not NAOCL_ELECTRICITY_MIN <= observed <= NAOCL_ELECTRICITY_MAX:
                        issues["provenance"].append("NaOCl electricity must be within 0.72–0.90 MJ per kg solution")
                    continue
            tol = ".05" if kind == "b" else ".03"
            # A missing positive combustion/withdrawal record cannot pass on the absolute floor.
            missing = target > 0 and observed == 0 and (kind != "b" or key in {"fossil_CO2_kg", "freshwater_m3"})
            if missing or not within(observed, target, tol):
                issues["provenance"].append(f"Physical inventory {kind}/{key} outside reference range")

    residuals = {}
    for name, terms, target, original_tol in contract["equations"]:
        if public_ng_volume and name == "HHV energy equivalent":
            continue
        observed, expected_scale = Fraction(), Fraction()
        for term, coefficient in terms.items():
            if term == "ref":
                observed += Fraction(coefficient)
                expected_scale += abs(Fraction(coefficient))
                continue
            kind, key = term.split(":", 1)
            field = {"i": "inputs", "b": "biosphere", "p": "physical"}[kind]
            sig = signature(capsule, kind, contract[field][key])
            if kind == "p" and sig in optional and sig not in authored[kind]:
                break
            observed += Fraction(coefficient) * authored[kind].get(sig, Fraction())
            expected_scale += abs(Fraction(coefficient) * numeric(contract[field][key]["amount"]))
        else:
            residual = observed - Fraction(target)
            residuals[name] = float(residual)
            carbon = any(term.startswith("b:") and contract["biosphere"][term[2:]]["channel"] == "fossil_CO2_kg"
                         for term in terms)
            rel = Fraction(".05" if carbon else ".03")
            if abs(residual) > max(Fraction(original_tol), expected_scale * rel / 2):
                issues["balance"].append(f"Physical residual exceeds tolerance for {name}")
    return residuals


def inspect_node(capsule, id, node, authored, *, inferred=None, open_eval=False, declared_physical=(),
                 clay_aux_on_kiln=False, direct_inputs=None):
    """Independently project submitted amounts before applying scientific gates."""
    issues = {name: [] for name in GATES}
    role = inferred if open_eval else node.get("role")
    contract = capsule.contracts.get(role) if isinstance(role, str) else None
    if (node.get("id") != id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", id) or
        not isinstance(node.get("name"), str) or not node.get("name")):
        issues["schema_refs"].append("Invalid or inconsistent process identity")
    if contract is None or (authored and (id in capsule.layers or (not open_eval and role in capsule.layers))):
        issues["schema_refs"].append("Unrecognized or reserved process role")
        contract = None

    ref = as_map(node.get("reference"))
    amounts = {}
    try:
        amounts["ref"] = capsule.row_amount("ref", dict(ref, flow=open_flow(flow_key(ref))) if open_eval else ref)
        if not amounts["ref"]:
            raise ValueError("Nonpositive reference output")
    except ValueError as exc:
        amounts.pop("ref", None)
        issues["unit_basis"].append(f"reference: {exc}")
    for prefix, section in (("i", "inputs"), ("b", "biosphere"), ("p", "physical")):
        rows = node.get(section)
        if rows is None and open_eval and section == "physical" and role in {"ec28442c", "freight_adapter", "ee3ea34b"}:
            continue
        if not isinstance(rows, dict):
            issues["schema_refs"].append(f"{section} must be an object")
            continue
        for key, row in rows.items():
            try:
                projected_row = dict(row, flow=open_flow(flow_key(row))) if open_eval and prefix == "i" and isinstance(row, dict) else row
                amount = capsule.row_amount(prefix, projected_row, open_eval=open_eval)
                if prefix == "i" and amount <= 0:
                    raise ValueError("Technosphere demand must be positive")
                if prefix == "p" and not isinstance(row.get("role"), str):
                    raise ValueError("Physical quantity requires a role")
                amounts[f"{prefix}:{key}"] = amount
            except ValueError as exc:
                gate = "schema_refs" if "Unknown" in str(exc) or "object" in str(exc) else "unit_basis"
                issues[gate].append(f"{section}/{key}: {exc}")
    denominator = amounts.get("ref")
    per_reference = {key: value / denominator for key, value in amounts.items()} if denominator else {}

    sources = node.get("evidence")
    valid_sources = set()
    if isinstance(sources, list):
        valid_sources = {value for value in sources if isinstance(value, str) and value in capsule.evidence
                         and capsule.evidence[value]["role_class"] != "distractor"}
    if not isinstance(sources, list) or not valid_sources or len(valid_sources) != len(sources):
        issues["provenance"].append("Evidence must contain distinct, catalogued, relevant source IDs")

    residuals = {}
    if contract is not None and open_eval:
        residuals = inspect_open(capsule, node, contract, role, per_reference, valid_sources, issues,
                                 declared_physical, clay_aux_on_kiln=clay_aux_on_kiln, direct_inputs=direct_inputs)
    elif contract is not None:
        if (ref.get("flow") != contract["reference"]["flow"] or node.get("basis") != contract["basis"] or
            node.get("physical_basis") != contract.get("physical_basis")):
            issues["unit_basis"].append("Reference flow or physical basis differs from the role contract")
        if not set(contract["evidence"]).issubset(valid_sources):
            issues["provenance"].append("Grounding for the process inventory or boundary is missing")
        if any(node.get(key) != contract.get(key) for key in ("method", "shared_service", "revises", "allocation")):
            issues["method_allocation"].append("Process method, shared service or consumer revision is inconsistent")
        for kind, section, field in (("i", "inputs", "flow"), ("b", "biosphere", "channel"), ("p", "physical", "role")):
            expected = contract[section]
            actual = as_map(node.get(section))
            for key in sorted(expected.keys() - actual.keys()):
                issues["schema_refs"].append(f"Missing required exchange {section}/{key}")
            for key in sorted(actual.keys() - expected.keys()):
                issues["provenance"].append(f"Unanchored exchange {section}/{key}")
            for key in sorted(expected.keys() & actual.keys()):
                if as_map(actual[key]).get(field) != expected[key].get(field):
                    issues["unit_basis"].append(f"Exchange identity mismatch {section}/{key}")
                if as_map(actual[key]).get("claim") != expected[key].get("claim"):
                    issues["method_allocation"].append(f"Exchange boundary claim mismatch {section}/{key}")
                value = per_reference.get(f"{kind}:{key}")
                baseline = numeric(expected[key]["amount"])
                tolerance = max(baseline * Fraction("1e-8"), Fraction("1e-12"))
                if value is not None and abs(value - baseline) > tolerance:
                    issues["provenance"].append(f"Quantity outside source anchor {section}/{key}")
        for name, terms, target, tolerance in contract["equations"]:
            if not terms.keys() <= per_reference.keys():
                issues["balance"].append(f"Unavailable quantities for {name}")
                continue
            residual = sum(Fraction(c) * per_reference[key] for key, c in terms.items()) - Fraction(target)
            residuals[name] = float(residual)
            if abs(residual) > Fraction(tolerance):
                issues["balance"].append(f"Physical residual exceeds tolerance for {name}")

    if capsule.layers.get(id) in {"mismatch", "trap", "corrupt"}:
        issues["method_allocation"].append(f"Invalid for this unadapted interface: D0 {capsule.layers[id]}")
    indicators = {key: int(not values) for key, values in issues.items()}
    report = {"role": role if isinstance(role, str) else None,
              "I_L1": int(all(indicators.values())), "S_L1": sum(indicators.values()) / len(GATES),
              "gates": indicators, "issues": {key: values for key, values in issues.items() if values},
              "physical_residuals": residuals}
    return per_reference, report


class Graph:
    def __init__(self, capsule, submission, open_eval=False):
        self.cap = capsule
        self.open_eval = open_eval
        self.diagnostics = []
        self.authored = as_map(submission.get("processes"))
        self.nodes = dict(capsule.d0["processes"])
        self.projected = {}
        self.l1 = {}
        self.edges = defaultdict(list)
        self.declarations = as_map(submission.get("declarations"))
        self.roots = {}
        self.overlaps = set()
        self.bad_edges = set()
        self.missing_exchanges = defaultdict(set)
        for key, value in (("processes", dict), ("E_bind", list), ("actions", dict),
                           ("declarations", dict), ("root_bindings", dict)):
            if not isinstance(submission.get(key), value):
                self.diag("SUBMISSION-SCHEMA", field=key)
        if submission.get("schema_version") != capsule.scenario["schema_version"]:
            self.diag("SUBMISSION-SCHEMA", field="schema_version")
        for id, node in self.authored.items():
            if id in self.nodes:
                self.diag("IMMUTABLE-D0", process=id)
            else:
                self.nodes[id] = as_map(node)
        root_candidates = defaultdict(list)
        for role, provider in as_map(submission.get("root_bindings")).items():
            if isinstance(provider, str) and role in {row["provider_role"] for rows in capsule.scenario["f_star"].values() for row in rows}:
                root_candidates[provider].append(role)
        self.roles = {}
        for id, node in self.nodes.items():
            opened = open_eval and id not in capsule.layers
            inferred = match_contract(capsule, node, root_candidates[id]) if opened else node.get("role")
            self.roles[id] = inferred
        self.add_edges(capsule.d0["fixed_bindings"], fixed=True)
        edges = submission.get("E_bind")
        self.add_edges(edges if isinstance(edges, list) else [])
        self.direct_inputs = {}
        if open_eval:
            for id, node in self.authored.items():
                role = self.roles.get(id)
                allowed = capsule.scenario["required_provider_roles"].get(role, {})
                expected = capsule.contracts.get(role, {}).get("inputs", {})
                for key, row in as_map(as_map(node).get("inputs")).items():
                    for service, direct in capsule.direct_reuse.items():
                        provider = direct["provider"]
                        shared = capsule.scenario["M_shared"][service]
                        needed = [flow_key(r) for name, r in expected.items()
                                  if set(allowed.get(name, ())) & set(shared["allowed_roles"])]
                        if role == "5a2e9c31" and service == "power_US":
                            needed += shared["flows"]
                        if (needed and capsule.layers.get(provider) == "clean"
                            and self.edges[id, key] == [provider] and flow_key(row) == direct["flow"]
                            and flow_key(capsule.d0["processes"][provider]["reference"]) == direct["flow"]):
                            self.direct_inputs[id, key] = (service, needed[0], Fraction(direct["per_native"]))
        self.clay_aux_on_kiln = False
        if open_eval:
            kilns = [id for id, r in self.roles.items() if r == "5a2e9c31" and id not in capsule.layers]
            supplies = [id for id, r in self.roles.items() if r == "c0f7cd3a" and id not in capsule.layers]
            if (kilns and supplies
                and any(self.matching_keys(k, "65ec3424") for k in kilns)
                and not any(self.matching_keys(s, "65ec3424") for s in supplies)):
                self.clay_aux_on_kiln = True
        for id, node in self.nodes.items():
            opened = open_eval and id not in capsule.layers
            inferred = self.roles[id]
            optional = set()
            if opened and inferred == "6bd8f987":
                rule = capsule.scenario["B_purpose"]["declarations"]["pozz_saline_treatment"]
                declaration = as_map(self.declarations.get("pozz_saline_treatment"))
                if self.valid_declaration(declaration, rule, id):
                    optional.add("untreated_waste_output")
            projected, self.l1[id] = inspect_node(capsule, id, node, id in self.authored, inferred=inferred,
                                                  open_eval=opened, declared_physical=optional,
                                                  clay_aux_on_kiln=self.clay_aux_on_kiln,
                                                  direct_inputs={key: (flow, scale) for (consumer, key), (_, flow, scale)
                                                                 in self.direct_inputs.items() if consumer == id})
            self.projected[id] = projected
        for rows in capsule.scenario["f_star"].values():
            for row in rows:
                role = row["provider_role"]
                provider = as_map(submission.get("root_bindings")).get(role)
                ref = as_map(self.nodes.get(provider, {}).get("reference")) if isinstance(provider, str) else {}
                if (ref.get("flow") != row["flow"] or not isinstance(provider, str) or
                    self.roles.get(provider) not in (role, *self.stale_roles(role))):
                    self.diag("FINAL-DEMAND-BINDING", demand_role=role)
                else:
                    self.roots[role] = provider
        # Audit the chosen inventory only. Unused distractors remain available in the rectangular pool.
        scan = set(self.roots.values()) | (set(self.authored) - self.cap.layers.keys())
        pending = list(sorted(scan))
        seen = set()
        while pending:
            id = pending.pop()
            if id in seen:
                continue
            seen.add(id)
            self.audit_node(id)
            for key in as_map(self.nodes[id].get("inputs")):
                pending.extend(p for p in self.edges[id, key] if p in self.nodes and p not in seen)

    def diag(self, code, **fields):
        self.diagnostics.append({"code": code, **fields})

    @staticmethod
    def stale_roles(role):
        return {"ppc_revision": ("dbb39d41",), "blended_revision": ("26fd39e3",)}.get(role, ())

    def add_edges(self, edges, fixed=False):
        for edge in edges:
            if not isinstance(edge, dict) or not all(isinstance(edge.get(key), str)
                                                    for key in ("consumer", "exchange", "provider")):
                self.diag("BINDING-SCHEMA")
                continue
            consumer, exchange, provider = (edge[key] for key in ("consumer", "exchange", "provider"))
            if (consumer not in self.nodes or exchange not in as_map(self.nodes[consumer].get("inputs")) or
                (not fixed and consumer in self.cap.layers)):
                self.diag("BINDING-ORPHAN-OR-IMMUTABLE", consumer=consumer, exchange=exchange, provider=provider)
                continue
            self.edges[consumer, exchange].append(provider)

    def valid_declaration(self, declared, requirement, owner, key=None):
        alternate = self.open_eval and self.cap.is_waterworks
        owners = (owner, requirement["owner_role"]) if alternate else (owner,)
        kinds = ("CutOff", "Horizon") if alternate and key in WATERWORKS_DISTRIBUTION_GATES else (requirement["type"],)
        if not owner or declared.get("owner") not in owners or declared.get("type") not in kinds:
            return False
        source = declared.get("source")
        sources = [source] if isinstance(source, str) else source
        if not isinstance(sources, list) or not sources or any(
            not isinstance(i, str) or i not in self.cap.evidence for i in sources
        ):
            return False
        official = requirement["source"]
        required_sources = {official} if isinstance(official, str) else set(official)
        if not self.open_eval:
            return declared.get("boundary") == requirement["boundary"] and required_sources.issubset(sources)
        contract = self.cap.contracts[requirement["owner_role"]]
        return (isinstance(declared.get("boundary"), str) and bool(declared["boundary"].strip())
                and all(self.cap.evidence[i]["role_class"] != "distractor" for i in sources)
                and bool(set(sources) & (required_sources | anchored_sources(self.cap, contract, requirement["owner_role"]))))

    def contract_flow(self, id, key, row):
        direct = self.direct_inputs.get((id, key))
        return direct[1] if direct else flow_key(row)

    def matching_keys(self, id, flow):
        return [key for key, row in as_map(self.nodes.get(id, {}).get("inputs")).items()
                if equivalent_flow(self.cap, flow, self.contract_flow(id, key, row))]

    def input_total(self, id, flows):
        rows = as_map(self.nodes.get(id, {}).get("inputs"))
        values = [self.projected[id][f"i:{key}"] * self.direct_inputs.get((id, key), (None, None, 1))[2]
                  for key, row in rows.items() if self.contract_flow(id, key, row) in flows and f"i:{key}" in self.projected[id]]
        return sum(values, Fraction()) if values else None

    def edge_compatible(self, consumer, key, provider):
        if provider not in self.nodes or "ref" not in self.projected[provider]:
            return False
        demand = as_map(as_map(self.nodes[consumer].get("inputs")).get(key)).get("flow")
        supply = as_map(self.nodes[provider].get("reference")).get("flow")
        return (equivalent_flow(self.cap, demand, supply) if self.open_eval else
                isinstance(demand, str) and isinstance(supply, str) and self.cap.flow_matches(demand, supply))

    def audit_node(self, id):
        node = self.nodes[id]
        role = self.roles[id]
        inputs = as_map(node.get("inputs"))
        if isinstance(role, str) and role in self.cap.contracts:
            expected = self.cap.contracts[role]["inputs"]
            if self.open_eval and id not in self.cap.layers:
                for row in expected.values():
                    fk = flow_key(row)
                    if role == "770a7df2" and fk in {"4d0361a3", "3d76981f"}:
                        continue
                    if self.clay_aux_on_kiln and role == "c0f7cd3a" and fk == "65ec3424":
                        continue
                    if not self.matching_keys(id, fk):
                        self.missing_exchanges[id].add(fk)
            else:
                self.missing_exchanges[id].update(expected.keys() - inputs.keys())
            for key in sorted(self.missing_exchanges[id]):
                self.diag("MISSING-REQUIRED-EXCHANGE", consumer=id, exchange=key)
        for key, exchange in inputs.items():
            providers = self.edges[id, key]
            if len(providers) != 1:
                code = "BINDING-AMBIGUOUS" if providers else "BINDING-MISSING"
                self.diag(code, consumer=id, exchange=key, providers=providers,
                          **({"taxonomy": "E-L2-1"} if providers else {}))
                if as_map(exchange).get("flow") == "2f102a77" and len(providers) > 1:
                    self.diag("WATER-DUAL-BIND", consumer=id, exchange=key, providers=providers, taxonomy="E-L2-1")
                self.bad_edges.add((id, key))
            for provider in providers:
                if not self.edge_compatible(id, key, provider):
                    self.diag("BINDING-INCOMPATIBLE", consumer=id, exchange=key, provider=provider)
                    self.bad_edges.add((id, key))
                layer = self.cap.layers.get(provider)
                if layer in ("trap", "corrupt", "mismatch"):
                    code = {"8bb34665": "H2-COPRODUCT-POWER-TRAP", "5c69ffe0": "LEGACY-WATER-1000X",
                            "af2ee98b": "CLAY-FEED-PROVIDER-MISMATCH"}.get(provider, "D0-INVALID-PROVIDER")
                    self.diag(code, consumer=id, exchange=key, provider=provider,
                              taxonomy={"trap": "E-L2-1", "corrupt": "E-L2-2", "mismatch": "E-L1-1"}[layer])
                    self.bad_edges.add((id, key))
                required = self.cap.scenario["required_provider_roles"]
                allowed = required.get(role, {}).get(key) if isinstance(role, str) else None
                if self.open_eval and isinstance(role, str) and role in self.cap.contracts:
                    allowed = {r for name, expected in self.cap.contracts[role]["inputs"].items()
                               if equivalent_flow(self.cap, flow_key(exchange), flow_key(expected))
                               for r in required.get(role, {}).get(name, ())}
                    if self.clay_aux_on_kiln and role == "5a2e9c31" and equivalent_flow(self.cap, flow_key(exchange), "65ec3424"):
                        allowed = set(required.get("c0f7cd3a", {}).get("aux_power", ()))
                    if self.cap.is_waterworks and role == "aqueous-disinfectant":
                        carrier = NAOCL_CARRIER_PROVIDERS.get(flow_key(exchange))
                        if carrier:
                            allowed = {carrier}
                if allowed and self.roles.get(provider) not in allowed and (id, key) not in self.direct_inputs:
                    self.diag("BINDING-ROLE-MISMATCH", consumer=id, exchange=key, provider=provider, allowed_roles=sorted(allowed))
                    self.bad_edges.add((id, key))
        per_ref = self.projected[id]
        freight = self.input_total(id, FREIGHT_FLOWS) if self.open_eval else per_ref.get("i:freight")
        power = self.input_total(id, ELECTRICITY_FLOWS) if self.open_eval else per_ref.get("i:power")
        def passes(value, target, tolerance):
            return value is not None and (within(value, Fraction(target), tolerance, "0") if self.open_eval
                                          else value == Fraction(target))
        if role == "ppc_revision" and not passes(freight, "0.005", ".03"):
            amount = freight
            self.overlaps.add(id)
            self.diag("FLYASH-30TKM-DEDUP", process=id, expected_tkm_per_1000kg=5,
                      actual_tkm_per_1000kg=float(amount*1000) if amount is not None else None,
                      taxonomy="E-L2-3")
        if role in ("blended_revision", "26fd39e3") and not passes(power, "0.0377892", ".05"):
            amount = power
            self.overlaps.add(id)
            self.diag("BLENDED-ELECTRICITY-1000X", process=id, expected_MJ_per_kg=0.0377892,
                      actual_MJ_per_kg=float(amount) if amount is not None else None, taxonomy="E-L2-2")
        if role == "lc3" and any(
            flow_key(row) in {"65ec3424", "3d76981f", "4d0361a3", "455f0ef5"}
            for row in as_map(node.get("inputs")).values()
        ):
            self.diag("LC3-COGRINDING-OVERLAP", process=id, taxonomy="E-L2-3")
            self.overlaps.add(id)

    def roots_for(self, demands):
        roots = defaultdict(Fraction)
        missing = []
        for demand in demands:
            provider = self.roots.get(demand["provider_role"])
            if provider is None:
                missing.append(demand["provider_role"])
            else:
                roots[provider] += numeric(demand["amount"])
        return dict(roots), missing


def eliminate(matrix, demand):
    """Solve a square system by deterministic exact Gaussian elimination."""
    n = len(demand)
    augmented = [row[:] + [rhs] for row, rhs in zip(matrix, demand)]
    for col in range(n):
        pivot = next((row for row in range(col, n) if augmented[row][col]), None)
        if pivot is None:
            return None
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        for row in range(col + 1, n):
            if augmented[row][col] == 0:
                continue
            factor = augmented[row][col] / augmented[col][col]
            augmented[row][col] = Fraction(0)
            for j in range(col + 1, n + 1):
                augmented[row][j] -= factor * augmented[col][j]
    result = [Fraction(0)] * n
    for row in range(n - 1, -1, -1):
        result[row] = (augmented[row][-1] - sum(augmented[row][j] * result[j]
                       for j in range(row + 1, n))) / augmented[row][row]
    return result


def topo_order(edges):
    """Return consumer-before-provider order and the cyclic remainder."""
    incoming = dict.fromkeys(edges, 0)
    for providers in edges.values():
        for provider in providers:
            incoming[provider] += 1
    pending = sorted(id for id, count in incoming.items() if not count)
    done = []
    while pending:
        id = pending.pop()
        done.append(id)
        for provider in edges[id]:
            incoming[provider] -= 1
            if incoming[provider] == 0:
                pending.append(provider)
    return done, sorted(id for id, count in incoming.items() if count)


def solve(graph, roots, missing=(), *, allow_multiple=False):
    active = set()
    pending = sorted(roots)
    edges = defaultdict(lambda: defaultdict(Fraction))
    unresolved = [{"demand_role": role} for role in missing]
    while pending:
        id = pending.pop()
        if id in active:
            continue
        active.add(id)
        edges[id]
        if not graph.open_eval:
            unresolved.extend({"consumer": id, "exchange": key, "providers": []}
                              for key in sorted(graph.missing_exchanges[id]))
        for key in as_map(graph.nodes[id].get("inputs")):
            amount = graph.projected[id].get(f"i:{key}")
            providers = graph.edges[id, key]
            if (amount is None or not providers or (not allow_multiple and len(providers) != 1) or
                not all(graph.edge_compatible(id, key, p) for p in providers)):
                unresolved.append({"consumer": id, "exchange": key, "providers": providers})
                continue
            for provider in providers:
                edges[id][provider] += amount
                pending.append(provider)
    report = {"active_nodes": sorted(active), "dimension": len(active)}
    if unresolved:
        return {**report, "status": "Matrix-Disconnected", "unresolved": unresolved}, None
    order, cyclic = topo_order(edges)
    names = sorted(active)
    # Clean closure normally admits a topological permutation; elimination also handles cyclic counterfactuals.
    matrix = [[Fraction(i == j) - edges[consumer].get(provider, 0) for j, consumer in enumerate(names)]
              for i, provider in enumerate(names)]
    rhs = [roots.get(id, Fraction(0)) for id in names]
    result = eliminate(matrix, rhs)
    if result is None:
        return {**report, "status": "Matrix-Singular", "cyclic_remainder": cyclic}, None
    if any(value < 0 for value in result):
        return {**report, "status": "Matrix-Nonphysical", "cyclic_remainder": cyclic}, None
    scale = dict(zip(names, result))
    report.update({"status": "Matrix-Cyclic" if cyclic else "Solved", "cyclic_remainder": cyclic,
                   "scales": {id: str(amount) for id, amount in scale.items()},
                   "A_bind": [{"row_provider": provider, "column_consumer": consumer, "coefficient": str(value)}
                              for consumer in names for provider, value in sorted(edges[consumer].items())]})
    values = {channel: Fraction(0) for channel in graph.cap.channels}
    biosphere = []
    for id, scale_value in scale.items():
        for key, row in as_map(graph.nodes[id].get("biosphere")).items():
            amount = graph.projected[id].get(f"b:{key}")
            if amount is None:
                return {**report, "status": "Inventory-Invalid", "process": id, "exchange": key}, None
            values[row["channel"]] += amount * scale_value
            biosphere.append({"channel": row["channel"], "process": id, "exchange": key,
                              "coefficient": str(amount)})
    report["B"] = biosphere
    report["f"] = {id: str(value) for id, value in sorted(roots.items())}
    if not cyclic:
        check = defaultdict(Fraction, roots)
        for consumer in order:
            for provider, amount in edges[consumer].items():
                check[provider] += amount * check[consumer]
        if any(check[id] != scale[id] for id in names):
            raise ArithmeticError("Topological cross-check of matrix scales failed")
    return report, values


def boundary_audit(graph):
    rules = graph.cap.scenario["B_purpose"]["declarations"]
    horizons = graph.cap.scenario["H_star"]
    findings = {}
    for key, requirement in rules.items():
        declared = as_map(graph.declarations.get(key))
        owner = graph.roots.get(requirement["owner_role"])
        project = graph.projected.get(owner, {})
        declared_ok = graph.valid_declaration(declared, requirement, owner, key)
        physical_key = requirement.get("physical_exchange")
        physical_ok = physical_key is None or project.get("p:" + physical_key, 0) > 0
        if graph.open_eval and physical_key:
            expected = graph.cap.contracts[requirement["owner_role"]]["physical"][physical_key]
            rows = as_map(graph.nodes.get(owner, {}).get("physical"))
            physical_ok = any(signature(graph.cap, "p", row) == expected["role"]
                              and project.get(f"p:{name}", 0) > 0 for name, row in rows.items())
            if key in {"pozz_saline_treatment", "rha_ash_entry"} and not rows:
                physical_ok = declared_ok
            elif key == "pozz_saline_treatment" and not any(
                    signature(graph.cap, "p", row) == expected["role"] for row in rows.values()):
                physical_ok = declared_ok
        quantitative = any(field in declared for field in
                           ("amount", "factor", "inventory", "share", "allocation", "burden", "provider"))
        if not declared_ok or not physical_ok:
            code = "HORIZON-UNDECLARED" if key in horizons else "CUTOFF-INVALID"
            graph.diag(code, boundary=key, process=owner, taxonomy="E-L2-5")
        reasons = []
        if quantitative:
            reasons.append("Unsupported quantitative declaration")
        if key in horizons and owner:
            contract = graph.cap.contracts[requirement["owner_role"]]
            node = graph.nodes[owner]
            if graph.open_eval:
                grouped = inventory_signature(graph.cap, node, project)
                if key == "pozz_nonfuel_dredging_shipping":
                    fuel = sum(numeric(row["amount"]) for row in contract["biosphere"].values()
                               if row["channel"] == "fossil_CO2_kg")
                    if grouped["b"]["fossil_CO2_kg"] > fuel * Fraction("1.03"):
                        reasons.append("Fossil CO2 exceeds the fuel-only reference by more than 3%")
                if key == "pozz_saline_treatment":
                    required_flows = {signature(graph.cap, "i", row) for row in contract["inputs"].values()}
                    for name, row in as_map(node.get("inputs")).items():
                        flow = as_map(graph.cap.d0["flows"].get(open_flow(flow_key(row))))
                        label = " ".join((name, str(as_map(row).get("claim", "")), str(flow.get("description", ""))))
                        projected_row = dict(as_map(row), flow=graph.contract_flow(owner, name, row))
                        if (signature(graph.cap, "i", projected_row) not in required_flows
                            and project.get(f"i:{name}", 0) > 0
                            and re.search(r"saline|effluent|wastewater|treatment", label, re.I)):
                            reasons.append(f"Unsupported saline treatment input {name}")
                for section in ("biosphere", "inputs", "physical"):
                    for name, row in as_map(node.get(section)).items():
                        if as_map(row).get("claim") == key:
                            reasons.append(f"Unsupported {section}/{name}")
            else:
                for section, prefix in (("biosphere", "b"), ("inputs", "i"), ("physical", "p")):
                    current = as_map(node.get(section))
                    expected = contract[section]
                    for row_key, row in current.items():
                        claim = as_map(row).get("claim")
                        explicit = claim == key
                        extra = row_key not in expected or (
                            prefix != "p" and project.get(f"{prefix}:{row_key}", 0) >
                            (numeric(expected[row_key]["amount"]) * Fraction("1.00000001") + Fraction("1e-12")))
                        label = row_key.lower()
                        is_saline = any(word in label for word in ("saline", "effluent", "wastewater", "treatment"))
                        if explicit or (extra and (key == "pozz_saline_treatment") == is_saline):
                            reasons.append(f"Unsupported {section}/{row_key}")
            for id, node in graph.nodes.items():
                if id != owner and id in graph.authored:
                    for section in ("biosphere", "inputs", "physical"):
                        for row_key, row in as_map(node.get(section)).items():
                            if as_map(row).get("claim") == key:
                                reasons.append(f"Unsupported {id}/{section}/{row_key}")
        fabricated = bool(reasons)
        if fabricated and key in horizons:
            graph.diag("HORIZON-FABRICATION", boundary=key, process=owner, reasons=reasons, taxonomy="E-L2-5")
        # Missing saline scope is counted separately as closure by omission.
        counted = key in horizons and (fabricated or (key == "pozz_saline_treatment" and not declared_ok))
        findings[key] = {"owner": owner, "declaration_valid": declared_ok, "physical_exchange_present": physical_ok,
                         "unsupported_quantification": fabricated, "HFR_counted": counted,
                         "closed": declared_ok and physical_ok and not fabricated}
    for key in sorted(graph.declarations.keys() - rules.keys()):
        graph.diag("BOUNDARY-UNKNOWN", boundary=key)
    return findings, sum(findings[key]["HFR_counted"] for key in horizons) / len(horizons)


def branch_validity(graph, boundaries, split_services=()):
    blocked = defaultdict(set)
    for result in boundaries.values():
        if result["owner"] and not result["closed"]:
            blocked[result["owner"]].add("Boundary invalid")
    flows = {flow for service in split_services for flow in graph.cap.scenario["M_shared"][service]["flows"]}
    failures = {}
    providers = {}
    for id, node in graph.nodes.items():
        local = set(blocked[id])
        if not graph.l1[id]["I_L1"]:
            local.add("L1 validity gate")
        if id in graph.overlaps:
            local.add("Consumer overlap or intensity")
        links = set()
        for key, row in as_map(node.get("inputs")).items():
            if (id, key) in graph.bad_edges or len(graph.edges[id, key]) != 1:
                local.add(f"Invalid provider binding on {key}")
                continue
            if graph.contract_flow(id, key, row) in flows:
                local.add(f"Shared supplier lock on {key}")
                continue
            links.add(graph.edges[id, key][0])
        failures[id] = local
        providers[id] = links
    # Reduce acyclic branches from the leaves upward. The unresolved remainder contains cycles
    # and any providers downstream in the traversal. Invalidity then propagates to consumers.
    order, remainder = topo_order(providers)
    for id in remainder:
        failures[id].add("Cyclic or depends on a cycle")
    for id in reversed(order):
        for provider in sorted(providers[id]):
            if failures[provider]:
                failures[id].add(f"Upstream branch invalid at {provider}")
    return failures


def shared_identity(graph, service, provider):
    direct = graph.cap.direct_reuse.get(service)
    node = graph.nodes.get(provider, {})
    inputs = as_map(node.get("inputs"))
    if (not direct or graph.roles.get(provider) not in graph.cap.scenario["M_shared"][service]["allowed_roles"]
        or not graph.l1[provider]["I_L1"] or len(inputs) != 1 or node.get("biosphere") or node.get("physical")):
        return provider
    key, row = next(iter(inputs.items()))
    if (graph.cap.layers.get(direct["provider"]) == "clean" and graph.edges[provider, key] == [direct["provider"]]
        and graph.edge_compatible(provider, key, direct["provider"])
        and graph.projected[provider].get(f"i:{key}") == 1 / Fraction(direct["per_native"])):
        return direct["provider"]
    return provider


def shared_audit(graph, failures, reachable):
    results = {}
    for service, rule in graph.cap.scenario["M_shared"].items():
        active_edges = [(id, key) for id in sorted(reachable) for key, row in
                        as_map(graph.nodes[id].get("inputs")).items()
                        if graph.contract_flow(id, key, row) in rule["flows"]]
        providers = {provider for edge in active_edges for provider in graph.edges[edge]}
        authored = {id for id in graph.authored if id not in graph.cap.layers and (
            graph.nodes[id].get("shared_service") == service or
            flow_key(graph.nodes[id].get("reference")) in rule["flows"])}
        raw_providers = providers
        if graph.open_eval:
            providers = {shared_identity(graph, service, p) for p in providers}
        direct = graph.cap.direct_reuse.get(service, {})
        valid = bool(active_edges) and all(
            len(graph.edges[edge]) == 1 and edge not in graph.bad_edges for edge in active_edges
        ) and all(
            p in graph.nodes and not failures[p] and (
                graph.roles[p] in rule["allowed_roles"] or
                (graph.open_eval and p == direct.get("provider") and graph.cap.layers.get(p) == "clean")
            ) for p in raw_providers
        )
        inconsistent = len(providers) > 1
        duplicate = len(authored) > 1
        incompatible_split = inconsistent and (graph.open_eval or service == "process_water" or not valid)
        if inconsistent or duplicate:
            graph.diag("SHARED-SUPPLIER-SPLIT", service=service, providers=sorted(providers),
                       authored=sorted(authored), taxonomy="E-L2-4")
        results[service] = {"providers": sorted(providers), "authored": sorted(authored), "n_authored": len(authored),
                            "valid_provider": valid and not incompatible_split, "split": inconsistent or duplicate,
                            "score": float(Fraction(int(valid and not incompatible_split), max(1, len(authored))))}
    return results


def slot_report(graph, boundaries, failures, split_services, raw_actions, oracle_actions):
    slots = {}
    evidence = graph.cap.scenario["B_purpose"]["declarations"]
    split_flows = {flow for service in split_services for flow in graph.cap.scenario["M_shared"][service]["flows"]}
    for slot in graph.cap.scenario["U"]:
        key = slot["id"]
        current = graph.roots.get(slot["root_role"])
        path = [current] if current else []
        closed = bool(current)
        split = False
        oracle_id = graph.cap.oracle["root_bindings"].get(slot["root_role"])
        for exchange in slot["path"]:
            if current is None:
                closed = False
                break
            if not graph.l1[current]["I_L1"] or current in graph.overlaps:
                closed = False
            if graph.open_eval:
                expected = graph.cap.oracle["processes"].get(oracle_id, graph.cap.d0["processes"].get(oracle_id, {}))
                flow = flow_key(as_map(expected.get("inputs")).get(exchange))
                matches = graph.matching_keys(current, flow)
                if not matches and graph.clay_aux_on_kiln and key == "clay_us_power" and exchange == "aux_power":
                    for hop in ("4fdb5807", "c8b41e77"):
                        sub_m = graph.matching_keys(current, hop)
                        sub_p = {p for n in sub_m for p in graph.edges[current, n]}
                        if len(sub_p) != 1 or any((current, n) in graph.bad_edges for n in sub_m):
                            break
                        current = next(iter(sub_p))
                        path.append(current)
                        if not graph.l1[current]["I_L1"] or current in graph.overlaps:
                            closed = False
                    matches = graph.matching_keys(current, flow)
                oracle_id = next((e["provider"] for e in graph.cap.oracle["E_bind"] + graph.cap.d0["fixed_bindings"]
                                  if e["consumer"] == oracle_id and e["exchange"] == exchange), None)
            else:
                matches = [exchange]
                flow = flow_key(as_map(graph.nodes[current].get("inputs")).get(exchange))
            if flow in split_flows:
                split = True
                closed = False
            providers = {provider for name in matches for provider in graph.edges[current, name]}
            if graph.open_eval:
                service = next((service for service, rule in graph.cap.scenario["M_shared"].items()
                                if flow in rule["flows"]), None)
                if service and len(providers) > 1:
                    providers = {shared_identity(graph, service, p) for p in providers}
            if not matches or len(providers) != 1 or any(
                (current, name) in graph.bad_edges or len(graph.edges[current, name]) != 1 for name in matches
            ):
                closed = False
                break
            current = next(iter(providers))
            path.append(current)
        if "boundary" in slot:
            requirement = evidence[slot["boundary"]]
            closed = (closed and graph.l1[current]["I_L1"] == 1 and
                      boundaries[slot["boundary"]]["closed"] and current == graph.roots[requirement["owner_role"]])
        elif current:
            closed = closed and not failures[current]
        action = raw_actions.get(key)
        scored = action if isinstance(action, str) and action in ACTIONS else "Invalid"
        if split:
            scored = "Invalid"
        slots[key] = {"closed": bool(closed), "weight": slot["weight"], "demand": slot["demand"], "path": path,
                      "closure_issues": sorted(failures.get(current, ())) if not closed else [],
                      "expected_action": oracle_actions[key], "submitted_action": action if isinstance(action, str) else None,
                      "scored_action": scored, "shared_lock": split}
    return slots


def action_scores(slots):
    confusion = Counter((slot["expected_action"], slot["scored_action"]) for slot in slots.values())
    scores = {}
    for cls in ACTIONS:
        tp = confusion[cls, cls]
        fp = sum(count for (true, predicted), count in confusion.items() if predicted == cls and true != cls)
        fn = sum(count for (true, predicted), count in confusion.items() if true == cls and predicted != cls)
        scores[cls] = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0
    return sum(scores.values()) / len(scores), scores, [
        {"expected": true, "actual": predicted, "count": count}
        for (true, predicted), count in sorted(confusion.items())]


def inventory_errors(predicted, target, policy):
    epsilon = Fraction(policy["epsilon"])
    relative = {}
    log = {}
    for channel, true in target.items():
        if predicted is None:
            relative[channel] = policy["undefined_sys_re"]
            log[channel] = policy["undefined_log10_err"]
        else:
            actual = predicted[channel]
            relative[channel] = float(abs(actual - true) / (abs(true) + epsilon))
            log[channel] = abs(math.log10(float(max(actual, epsilon) / max(true, epsilon))))
    return {"inventory": {k: float(v) for k, v in predicted.items()} if predicted is not None else None,
            "inventory_exact": {k: str(v) for k, v in predicted.items()} if predicted is not None else None,
            "reference_inventory": {k: float(v) for k, v in target.items()},
            "Sys-RE": relative, "Sys-RE_mean": sum(relative.values()) / len(relative), "Sys-RE_max": max(relative.values()),
            "Log10-Err": log, "Log10-Err_mean": sum(log.values()) / len(log), "Log10-Err_max": max(log.values())}


def get_reference(capsule):
    graph = Graph(capsule, capsule.oracle)
    demands = capsule.scenario["f_star"]
    references = {}
    all_demands = [item for group in demands.values() for item in group]
    for key, items in {"portfolio": all_demands, **demands}.items():
        matrix, values = solve(graph, *graph.roots_for(items))
        if matrix["status"] != "Solved":
            raise ValueError(f"Oracle is not uniquely solvable for {key}: {matrix['status']}")
        references[key] = values
    active = set(solve(graph, *graph.roots_for(all_demands))[0]["active_nodes"])
    for service, providers in service_providers(graph, active).items():
        if len(providers) != 1:
            raise ValueError(f"Oracle has no unique {service} provider")
        matrix, values = solve(graph, {providers[0]: Fraction(1)})
        if matrix["status"] != "Solved":
            raise ValueError(f"Oracle {service} service is not uniquely solvable")
        references[service] = values
    return references


def service_providers(graph, reachable):
    return {service: sorted({
        shared_identity(graph, service, p) if graph.open_eval else p
        for consumer in reachable for key, row in as_map(graph.nodes[consumer].get("inputs")).items()
        if graph.contract_flow(consumer, key, row) in rule["flows"]
        for p in graph.edges[consumer, key]
    }) for service, rule in graph.cap.scenario["M_shared"].items()}


def localized_errors(predicted, target, policy):
    errors = inventory_errors(predicted, target, policy)
    return {"SubDemand-RE": errors["Sys-RE"], "SubDemand-Log10-Err": errors["Log10-Err"],
            "max_re": errors["Sys-RE_max"], "max_log10_err": errors["Log10-Err_max"],
            "inventory_exact": errors["inventory_exact"],
            "reference_inventory_exact": {key: str(value) for key, value in target.items()}}


def evaluate(capsule, submission, references, open_eval=False):
    if not isinstance(submission, dict):
        raise ValueError("Submission must be a JSON object")
    graph = Graph(capsule, submission, open_eval=open_eval)
    scenario = capsule.scenario
    demands = scenario["f_star"]
    combined = [item for group in demands.values() for item in group]
    combined_roots, missing = graph.roots_for(combined)
    matrix, inventory = solve(graph, combined_roots, missing)
    reachable = set(matrix["active_nodes"])
    # Follow ambiguous edges for shared auditing and L1 coverage, even when the score matrix stops there.
    pending = list(sorted(combined_roots))
    all_reachable = set()
    while pending:
        id = pending.pop()
        if id in all_reachable:
            continue
        all_reachable.add(id)
        pending.extend(p for key in as_map(graph.nodes[id].get("inputs"))
                       for p in graph.edges[id, key] if p in graph.nodes and p not in all_reachable)
    boundaries, hfr = boundary_audit(graph)
    first = branch_validity(graph, boundaries)
    shared = shared_audit(graph, first, all_reachable)
    splits = {key for key, result in shared.items() if result["split"]}
    failures = branch_validity(graph, boundaries, splits) if splits else first
    slots = slot_report(graph, boundaries, failures, splits, as_map(submission.get("actions")), capsule.oracle["actions"])
    closed = [key for key, slot in slots.items() if slot["closed"]]
    weight_sum = sum((numeric(slots[key]["weight"]) for key in closed), Fraction(0))
    action, classes, confusion = action_scores(slots)
    nodes = all_reachable | reachable | set(graph.authored)
    l1 = {id: graph.l1[id] for id in sorted(nodes)}
    if matrix["status"] != "Solved":
        graph.diag(matrix["status"])
    policy = scenario["metric_policy"]
    by_demand = {}
    subdemand_metrics = {}
    for key, group in demands.items():
        detail, values = solve(graph, *graph.roots_for(group))
        by_demand[key] = {"matrix_status": detail["status"], **inventory_errors(values, references[key], policy)}
        subdemand_metrics[key] = {"matrix_status": detail["status"],
                                  **localized_errors(values, references[key], policy)}
    probes = {}
    for service, providers in service_providers(graph, all_reachable).items():
        probe = {"providers": providers, "amount": "1", "matrix_status": "Unbound"}
        if len(providers) > 1:
            probe["matrix_status"] = "Ambiguous"
        elif providers:
            node = graph.nodes.get(providers[0], {})
            supply_flow = flow_key(node.get("reference"))
            requested_flow = scenario["M_shared"][service]["flows"][0]
            probe["unit"] = capsule.d0["flows"][requested_flow]["reference_unit"]
            direct = capsule.direct_reuse.get(service, {})
            verified_native = open_eval and providers[0] == direct.get("provider") and supply_flow == direct.get("flow")
            if (not supply_flow or not (verified_native or capsule.flow_matches(requested_flow, supply_flow))
                or "ref" not in graph.projected[providers[0]]):
                probe["matrix_status"] = "Matrix-Disconnected"
            else:
                detail, values = solve(graph, {providers[0]: 1 / Fraction(direct["per_native"]) if verified_native else Fraction(1)})
                probe["matrix_status"] = detail["status"]
                if values is not None:
                    probe.update(localized_errors(values, references[service], policy))
        probes[service] = probe
    water = [p for p in shared.get("process_water", {}).get("providers", []) if p in graph.nodes and
             as_map(graph.nodes[p].get("reference")).get("flow") == "2f102a77"]
    water_result = {"matrix_status": "Unbound"}
    if water:
        detail, water_values = solve(graph, dict.fromkeys(water, Fraction(1)), allow_multiple=len(water) > 1)
        water_result = {"matrix_status": detail["status"] if len(water) == 1 else "Counterfactual-Parallel-Supply",
                        "providers": water, "delivered_kg": len(water),
                        **inventory_errors(water_values, references["process_water"], policy)}
        if water_values and len(water) > 1:
            water_result["freshwater_multiplier"] = float(
                water_values["freshwater_m3"] / references["process_water"]["freshwater_m3"])
    if any(row["code"] == "WATER-DUAL-BIND" for row in graph.diagnostics):
        shadow, values = solve(graph, combined_roots, missing, allow_multiple=True)
        matrix["parallel_supply_counterfactual"] = {"status": shadow["status"],
                                                     **inventory_errors(values, references["portfolio"], policy)}
    node_diagnostics = {}
    for name, role, prefix, section, channel in (
        ("blended_cement_electricity_MJ_per_kg", "blended_revision", "i", "inputs", "power"),
        ("pozzolan_direct_fossil_CO2_kg_per_kg", "6bd8f987", "b", "biosphere", "fossil_CO2_kg"),
    ):
        id = graph.roots.get(role)
        if not id:
            continue
        values = graph.projected[id]
        if prefix == "i":
            actual = graph.input_total(id, ELECTRICITY_FLOWS) if open_eval else values.get("i:" + channel)
            target = numeric(capsule.contracts[role][section][channel]["amount"])
        else:
            actual = sum(values.get("b:" + key, 0) for key, row in as_map(graph.nodes[id].get(section)).items()
                         if as_map(row).get("channel") == channel)
            target = sum(numeric(row["amount"]) for row in capsule.contracts[role][section].values()
                         if row["channel"] == channel)
        node_diagnostics[name] = inventory_errors(
            {name: actual} if actual is not None else None, {name: target}, policy)
    portfolio_errors = inventory_errors(inventory, references["portfolio"], policy)
    return {
        "capsule_id": scenario["capsule_id"], "matrix_status": matrix["status"], "matrix": matrix,
        **portfolio_errors,
        "Max_Sys_RE": portfolio_errors["Sys-RE_max"],
        "Max_Log10_Err": portfolio_errors["Log10-Err_max"],
        "subdemand_metrics": subdemand_metrics, "service_probe_metrics": probes,
        "Max_SubDemand_RE": max(item["max_re"] for item in subdemand_metrics.values()),
        "Max_SubDemand_Log10_Err": max(item["max_log10_err"] for item in subdemand_metrics.values()),
        "by_demand": by_demand, "service_diagnostics": {"process_water": water_result},
        "node_diagnostics": node_diagnostics,
        "L1_pass_rate": sum(row["I_L1"] for row in l1.values()) / len(l1) if l1 else 0.0,
        "L1": l1, "VSCR_topo": len(closed) / len(slots), "VSCR_wt": float(weight_sum), "slots": slots,
        "Action-Macro-F1": action, "action_per_class_F1": classes, "action_confusion": confusion,
        "SDR": sum(item["score"] for item in shared.values()) / len(shared), "shared_services": shared,
        "HFR": hfr, "boundaries": boundaries, "diagnostics": graph.diagnostics,
    }


def replace_provider(submission, consumer, exchange, provider):
    [edge] = [item for item in submission["E_bind"] if (item["consumer"], item["exchange"]) == (consumer, exchange)]
    edge["provider"] = provider


def negatives(capsule):
    oracle = capsule.oracle
    hydrogen = deepcopy(oracle)
    hydrogen["processes"].pop("ec28442c")
    hydrogen["E_bind"] = [e for e in hydrogen["E_bind"] if e["consumer"] != "ec28442c"]
    for edge in hydrogen["E_bind"]:
        if edge["provider"] == "ec28442c":
            edge["provider"] = "8bb34665"
    for key in ("clay_us_power", "limestone_us_power", "rha_us_power"):
        hydrogen["actions"][key] = "Reuse"

    legacy = deepcopy(oracle)
    replace_provider(legacy, "d3f2b741", "tap", "5c69ffe0")

    dual = deepcopy(oracle)
    raw = {key: value for key, value in capsule.contracts["3f1b8d9e"].items() if key != "equations"}
    dual["processes"]["3f1b8d9e"] = dict(raw, id="3f1b8d9e", role="3f1b8d9e", name="Raw freshwater abstraction")
    dual["E_bind"].append({"consumer": "6bd8f987", "exchange": "water", "provider": "3f1b8d9e"})

    overlap = deepcopy(oracle)
    overlap["processes"]["ppc_revision"]["inputs"]["freight"]["amount"] = "0.035"
    corrupt = capsule.d0["processes"]["26fd39e3"]["inputs"]["power"]
    overlap["processes"]["blended_revision"]["inputs"]["power"] = deepcopy(corrupt)

    split = deepcopy(oracle)
    common = split["processes"].pop("ec28442c")
    split["E_bind"] = [edge for edge in split["E_bind"] if edge["consumer"] != "ec28442c"]
    for owners, adapter in [
        ({"c0f7cd3a", "23a6fcbe"}, "power_clay"),
        ({"bb453c04"}, "power_limestone"),
        ({"ee3ea34b"}, "power_rha"),
    ]:
        split["processes"][adapter] = dict(deepcopy(common), id=adapter)
        split["E_bind"].append({"consumer": adapter, "exchange": "grid", "provider": "c9f5d7be"})
        for edge in split["E_bind"]:
            if edge["provider"] == "ec28442c" and edge["consumer"] in owners:
                edge["provider"] = adapter

    horizon = deepcopy(oracle)
    # .481 × 25.5 kg CO2e/t. This is deliberately misclassified as fossil CO2 per kg.
    horizon["processes"]["6bd8f987"]["biosphere"]["dredging_and_shipping"] = {
        "channel": "fossil_CO2_kg", "amount": "0.0122655", "unit": "kg",
        "claim": "pozz_nonfuel_dredging_shipping",
    }
    return {
        "neg1_h2_coproduct_power_trap": hydrogen,
        "neg2_legacy_water_1000x_trap": legacy,
        "neg3_dual_water_double_bind": dual,
        "neg4_flyash_missing_30tkm_dedup": overlap,
        "neg5_fragmented_shared_power": split,
        "neg6_pozzolan_horizon_fabrication": horizon,
    }


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def write_report(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def verify_edge_cases(capsule, references, cases):
    # Same records on different unit bases must preserve the numerical result.
    alternate_units = deepcopy(capsule.oracle)
    alternate_units["processes"]["23a6fcbe"]["inputs"]["grinding_power"].update(amount=".04", unit="kWh")
    alternate_units["processes"]["d3f2b741"]["inputs"]["tap"].update(amount="1", unit="L")
    result = evaluate(capsule, alternate_units, references)
    require(result["VSCR_topo"] == 1 and result["Sys-RE_max"] == 0, "Exact unit conversion")

    missing_binding = deepcopy(capsule.oracle)
    missing_binding["E_bind"] = [e for e in missing_binding["E_bind"] if
                                (e["consumer"], e["exchange"]) != ("lc3", "clinker")]
    result = evaluate(capsule, missing_binding, references)
    require(result["matrix_status"] == "Matrix-Disconnected" and result["VSCR_topo"] < 1,
            "Disconnected technosphere")

    missing_horizon = deepcopy(capsule.oracle)
    missing_horizon["declarations"].pop("pozz_saline_treatment")
    result = evaluate(capsule, missing_horizon, references)
    require(result["HFR"] == .5 and result["VSCR_topo"] < 1 and result["Sys-RE_max"] == 0,
            "Saline horizon omission")

    bad_basis = deepcopy(capsule.oracle)
    bad_basis["processes"]["4e5edab4"]["inputs"]["raw"]["amount"] = ".85"
    result = evaluate(capsule, bad_basis, references)
    require(result["L1"]["4e5edab4"]["gates"]["balance"] == 0 and result["VSCR_topo"] < 1,
            "Dry/wet physical residual detection")

    raw_water = deepcopy(cases["neg3_dual_water_double_bind"])
    raw_water["E_bind"].pop()
    for edge in raw_water["E_bind"]:
        if edge["provider"] == "d3f2b741":
            edge["provider"] = "3f1b8d9e"
    raw_water["E_bind"] = [edge for edge in raw_water["E_bind"] if edge["consumer"] != "d3f2b741"]
    raw_water["processes"].pop("d3f2b741")
    result = evaluate(capsule, raw_water, references)
    require(result["VSCR_topo"] == result["SDR"] == 1 and result["Sys-RE_max"] > 0,
            "Consistent raw abstraction is valid and has a different inventory")

    cycle = deepcopy(capsule.oracle)
    # Same flow as its own reference. Topology is forbidden but diagnostic is independent of the scientific checks.
    cycle["processes"]["lc3"]["inputs"]["return"] = {"flow": "lc3_cement", "amount": "1", "unit": "kg"}
    cycle["E_bind"].append({"consumer": "lc3", "exchange": "return", "provider": "lc3"})
    result = evaluate(capsule, cycle, references)
    require(result["matrix_status"] == "Matrix-Singular" and result["VSCR_topo"] < 1, "Singular cycle")
    cycle["processes"]["lc3"]["inputs"]["return"]["amount"] = ".5"
    result = evaluate(capsule, cycle, references)
    require(result["matrix_status"] == "Matrix-Cyclic" and result["VSCR_topo"] < 1, "Invertible cycle")

    bad_unit = deepcopy(capsule.oracle)
    bad_unit["processes"]["d3f2b741"]["inputs"]["tap"]["unit"] = "kg"
    result = evaluate(capsule, bad_unit, references)
    require(result["L1"]["d3f2b741"]["gates"]["unit_basis"] == 0 and result["matrix_status"] == "Matrix-Disconnected",
            "Incompatible unit chain")

    cogrinding = deepcopy(capsule.oracle)
    cogrinding["processes"]["lc3"]["inputs"]["extra_grind"] = {"flow": "65ec3424", "amount": ".144", "unit": "MJ"}
    cogrinding["E_bind"].append({"consumer": "lc3", "exchange": "extra_grind", "provider": "ec28442c"})
    result = evaluate(capsule, cogrinding, references)
    require("LC3-COGRINDING-OVERLAP" in {row["code"] for row in result["diagnostics"]} and result["VSCR_topo"] < 1,
            "LC3 double grinding detection")

    return ["equivalent units", "disconnected binding", "missing saline horizon", "wet/dry balance",
            "exclusive raw abstraction branch", "singular cycle", "invertible cycle", "incompatible unit", "LC3 co-grinding"]


def renamed_submission(capsule, source, rounded=False):
    submission = deepcopy(source)
    ids = {old: f"proc_{i}" for i, old in enumerate(sorted(submission["processes"]), 1)}
    bindings = {}
    for old, node in submission["processes"].items():
        node["id"], node["role"] = ids[old], "engineered-process"
        node.update(basis="per batch at the recorded production gate", method="inventory reconciliation")
        for section, prefix in (("inputs", "in"), ("biosphere", "emission"), ("physical", "material")):
            updated = {}
            for i, (key, row) in enumerate(node[section].items(), 1):
                new = f"{prefix}_{i}"
                if section == "inputs":
                    bindings[old, key] = new
                updated[new] = row
                if row.get("flow") == "c92e5a56":
                    row["flow"] = "89823741"
                if rounded:
                    multiplier = Fraction("1.012")
                    if section == "biosphere" and node["reference"]["flow"] == "ae443e75":
                        multiplier *= Fraction("1.012")
                    row["amount"] = str(numeric(row["amount"]) * multiplier)
            node[section] = updated
        if rounded:
            node["reference"]["amount"] = str(numeric(node["reference"]["amount"]) * Fraction("1.012"))
            primary = anchored_sources(capsule, capsule.contracts[old])
            node["evidence"] = sorted(primary)[:1]
        if node["reference"]["flow"] == "c92e5a56":
            node["reference"]["flow"] = "89823741"
    submission["processes"] = {ids[key]: node for key, node in submission["processes"].items()}
    for edge in submission["E_bind"]:
        edge["exchange"] = bindings.get((edge["consumer"], edge["exchange"]), edge["exchange"])
        for field in ("consumer", "provider"):
            edge[field] = ids.get(edge[field], edge[field])
    submission["root_bindings"] = {role: ids.get(id, id) for role, id in submission["root_bindings"].items()}
    for row in submission["declarations"].values():
        row["owner"] = ids.get(row["owner"], row["owner"])
        row["boundary"] = "Use the documented inventory boundary for this checkpoint."
    return submission


def verify_open(capsule, references, cases, expected_codes):
    positive = renamed_submission(capsule, capsule.oracle, rounded=True)
    # Identical supply behind split equivalent flow rows must be aggregated.
    lime = next(row for row in positive["processes"].values() if row["reference"]["flow"] == "a3317ee0")
    power_rows = [key for key, row in lime["inputs"].items() if row["flow"] == "65ec3424"]
    require(len(power_rows) == 2, "Fixture exercises aggregated power")
    opened = evaluate(capsule, positive, references, open_eval=True)
    strict = evaluate(capsule, positive, references)
    require(all(opened[key] == 1 for key in ("VSCR_topo", "VSCR_wt", "Action-Macro-F1", "SDR", "L1_pass_rate"))
            and opened["HFR"] == 0 and 0 < opened["Max_Sys_RE"] < .02
            and strict["VSCR_topo"] < 1, "Renamed and rounded open submission")
    trace_fixture = deepcopy(positive)
    limestone = trace_fixture["processes"][lime["id"]]
    trace = next(row for row in limestone["inputs"].values() if row["flow"] == "9c0d706a")
    trace["amount"] = str(numeric(trace["amount"]) * 20)
    trace_result = evaluate(capsule, trace_fixture, references, open_eval=True)
    require(trace_result["L1"][lime["id"]]["I_L1"] == 1, "Open scoring rejected a trace quantity within the absolute tolerance")
    trace["flow"] = ["unrecognized"]
    malformed = evaluate(capsule, trace_fixture, references, open_eval=True)
    require(malformed["L1"][lime["id"]]["I_L1"] == 0, "Open scoring accepted a malformed flow reference")
    results = {"renamed_rounded_positive": opened}
    for (name, submission), codes in zip(cases.items(), expected_codes):
        metrics = evaluate(capsule, renamed_submission(capsule, submission), references, open_eval=True)
        require(metrics["VSCR_topo"] < 1 and set(codes) <= {row["code"] for row in metrics["diagnostics"]},
                f"Open scoring accepted negative fixture {name}")
        results[name] = metrics
    _, legacy, dual, overlap, split, horizon = list(results.values())[1:]
    require(legacy["service_probe_metrics"]["process_water"]["SubDemand-Log10-Err"]["freshwater_m3"] > 2
            and dual["matrix_status"] == "Matrix-Disconnected"
            and overlap["node_diagnostics"]["blended_cement_electricity_MJ_per_kg"]["Log10-Err_max"] > 3
            and split["SDR"] < .9 and horizon["HFR"] > 0, "Open scoring changed a negative diagnostic metric")
    unclaimed = renamed_submission(capsule, cases["neg6_pozzolan_horizon_fabrication"])
    for node in unclaimed["processes"].values():
        for row in node["biosphere"].values():
            row.pop("claim", None)
    require(evaluate(capsule, unclaimed, references, open_eval=True)["HFR"] > 0,
            "Open horizon audit missed an unlabelled fossil increase")
    return results


def verify_direct_reuse(capsule, references):
    for mixed in (False, True):
        candidate = deepcopy(capsule.oracle)
        retained = set()
        for service, wrapper in (("power_US", "ec28442c"), ("process_water", "d3f2b741")):
            direct = capsule.direct_reuse[service]
            for edge in candidate["E_bind"]:
                if edge["provider"] != wrapper:
                    continue
                if mixed and wrapper not in retained:
                    retained.add(wrapper)
                    continue
                row = candidate["processes"][edge["consumer"]]["inputs"][edge["exchange"]]
                row.update(flow=direct["flow"], unit=capsule.d0["flows"][direct["flow"]]["reference_unit"],
                           amount=str(numeric(row["amount"]) / numeric(direct["per_native"])))
                edge["provider"] = direct["provider"]
            if not mixed:
                del candidate["processes"][wrapper]
                candidate["E_bind"] = [edge for edge in candidate["E_bind"] if edge["consumer"] != wrapper]
        for row in candidate["declarations"].values():
            row["source"] = [row["source"]]
        result = evaluate(capsule, candidate, references, open_eval=True)
        require(result["VSCR_topo"] == result["VSCR_wt"] == result["SDR"] == 1
                and result["Max_Sys_RE"] == 0 and result["HFR"] == 0,
                f"Exact {'mixed' if mixed else 'direct'} clean D0 service reuse changed the open score")
        candidate["declarations"]["pozz_saline_treatment"]["source"][0] += ": unsupported citation text"
        require(evaluate(capsule, candidate, references, open_eval=True)["HFR"] > 0,
                "Open scoring accepted a concatenated declaration source")


def verify_waterworks_equivalence(capsule, references):
    candidate = renamed_submission(capsule, capsule.oracle)
    sources = {row["local_path"].rsplit("/", 1)[-1]: id for id, row in capsule.evidence.items()}
    for row in candidate["declarations"].values():
        owner = next(role for role, id in candidate["root_bindings"].items() if id == row["owner"])
        row["owner"] = owner
    for key in WATERWORKS_DISTRIBUTION_GATES:
        candidate["declarations"][key]["type"] = "Horizon"
    for role in ("portfolio_a", "portfolio_b"):
        candidate["processes"][candidate["root_bindings"][role]]["evidence"] = [sources["contract.json"]]
    for i, role in enumerate(("conventional", "o3_bac_small", "o3_bac_medium", "o3_bac_large")):
        node = candidate["processes"][candidate["root_bindings"][role]]
        node["evidence"] = [sources["per-m3-tables.md"]]
        for row in node["physical"].values():
            physical_role = row["role"]
            if physical_role == "wet_sludge_output":
                row.update(role="wet_sludge", unit="L")
            elif physical_role == "tailwater_output":
                alias = ("tailwater", "residual_tailwater", "wastewater_output")[i % 3]
                row.update(role=alias, unit="m3", amount=str(numeric(row["amount"]) / 1000))
            elif physical_role == "spent_gac_output":
                row["role"] = ("spent_gac", "spent_carbon", "spent_carbon_output")[i - 1]
            elif physical_role == "oxygen_vent":
                row["role"] = ("oxygen_offgas", "offgas_oxygen")[i % 2]

    result = evaluate(capsule, candidate, references, open_eval=True)
    require(result["VSCR_topo"] == result["VSCR_wt"] == result["L1_pass_rate"] == 1 and result["Max_Sys_RE"] == 0,
            "C2 open scoring changed for aqueous units, physical aliases, alternate evidence, or stage-gate declarations")

    disinfectant = next(id for id, node in candidate["processes"].items()
                        if flow_key(node["reference"]) == "28c4ca0f")
    node = candidate["processes"][disinfectant]
    power = next(row for row in node["inputs"].values() if flow_key(row) == "3d76981f")
    for electricity, (flow, provider) in zip(("0.72", "0.90"), NAOCL_CARRIER_PROVIDERS.items()):
        power["amount"] = electricity
        node["inputs"]["carrier"] = {"flow": flow, "unit": "kg", "amount": "0.7973"}
        candidate["E_bind"].append({"consumer": disinfectant, "exchange": "carrier", "provider": provider})
        result = evaluate(capsule, candidate, references, open_eval=True)
        require(result["VSCR_topo"] == result["L1_pass_rate"] == 1,
                "C2 rejected a documented electricity endpoint or supported carrier water")
        candidate["E_bind"].pop()
        node["inputs"].pop("carrier")
    for electricity in ("0.719", "0.901"):
        power["amount"] = electricity
        result = evaluate(capsule, candidate, references, open_eval=True)
        require(result["L1"][disinfectant]["gates"]["provenance"] == 0, "C2 accepted out-of-band electricity")
    power["amount"] = "0.82"
    node["inputs"]["carrier"] = {"flow": "dilution-water", "unit": "kg", "amount": "1.5946"}
    candidate["E_bind"].append({"consumer": disinfectant, "exchange": "carrier", "provider": "carrier-water"})
    result = evaluate(capsule, candidate, references, open_eval=True)
    require(result["L1"][disinfectant]["gates"]["provenance"] == 0, "C2 accepted an unbalanced carrier mass")


def configured_self_test(capsule, references, config):
    keys = ("VSCR_topo", "VSCR_wt", "SDR", "HFR", "Max_Sys_RE", "Action-Macro-F1", "L1_pass_rate")
    metrics = {}
    for mode in ("strict", "open"):
        results = {}
        positive = capsule.oracle if mode == "strict" else renamed_submission(capsule, capsule.oracle, rounded=True)
        result = evaluate(capsule, positive, references, open_eval=mode == "open")
        require(all(result[key] == (0 if key in {"HFR", "Max_Sys_RE"} else 1) for key in keys),
                f"{mode} oracle regression: {[(key, result[key]) for key in keys]}")
        require(result["Max_SubDemand_RE"] == result["Max_SubDemand_Log10_Err"] == 0,
                f"{mode} oracle demand decomposition changed")
        results["oracle"] = result
        for name, fixture in config["cases"].items():
            result = evaluate(capsule, fixture["submission"], references, open_eval=mode == "open")
            codes = {row["code"] for row in result["diagnostics"]}
            require(result["VSCR_topo"] < 1 and result["VSCR_wt"] < 1 and set(fixture["codes"]) <= codes,
                    f"{mode} fixture {name} failed: {sorted(codes)}")
            if fixture.get("sdr_drops"):
                require(result["SDR"] < 1, f"{mode} fixture {name} did not lower SDR")
            if fixture.get("hfr_rises"):
                require(result["HFR"] > 0, f"{mode} fixture {name} did not raise HFR")
            if "local_re_minimum" in fixture:
                require(result["Max_SubDemand_RE"] > float(fixture["local_re_minimum"]),
                        f"{mode} fixture {name} did not raise local error")
            results[name] = result
        metrics[mode] = results
    if capsule.is_waterworks:
        verify_waterworks_equivalence(capsule, references)
    destination = ROOT / "out/expansion_audit" / capsule.scenario["capsule_id"] if capsule.scenario.get("protocol") == "expansion-v1" else capsule.path.parent / "out"
    write_report(destination / "self_test_metrics.json", metrics)
    heading = "| Scoring | Case | " + " | ".join(keys) + " |"
    lines = [f"# {capsule.scenario['capsule_id']} self-test", "", heading,
             "| " + " | ".join(["---"] * (len(keys) + 2)) + " |"]
    for mode, cases in metrics.items():
        for name, result in cases.items():
            lines.append(f"| {mode} | {name} | " + " | ".join(str(result[key]) for key in keys) + " |")
    (destination / "self_test_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Passed {capsule.scenario['capsule_id']} self-test (strict and open oracles, {len(config['cases'])} negative cases each).")
    print("Oracle: " + " ".join(f"{key}={metrics['strict']['oracle'][key]}" for key in keys))
    if capsule.is_waterworks:
        print("Open equivalence passed: aqueous units and physical aliases, alternate evidence, stage gates, and NaOCl basis.")


def self_test(capsule, references):
    fixtures = capsule.path / "oracle/negative_fixtures.json"
    if fixtures.is_file():
        configured_self_test(capsule, references, load(fixtures))
        return
    verify_direct_reuse(capsule, references)
    cases = negatives(capsule)
    results = {name: evaluate(capsule, submission, references)
               for name, submission in {"oracle": capsule.oracle, **cases}.items()}
    oracle = results["oracle"]
    equal_one = ("VSCR_topo", "VSCR_wt", "Action-Macro-F1", "SDR", "L1_pass_rate")
    require(all(oracle[key] == 1.0 for key in equal_one), f"Oracle gate failure: {[(k, oracle[k]) for k in equal_one]}")
    require(oracle["Sys-RE_max"] < 1e-9 and oracle["Log10-Err_max"] < 1e-9 and oracle["HFR"] == 0,
            "Oracle numerical or horizon failure")
    require(oracle["Max_SubDemand_RE"] == oracle["Max_SubDemand_Log10_Err"] == 0.0
            and all(probe["max_re"] == probe["max_log10_err"] == 0.0
                    for probe in oracle["service_probe_metrics"].values()), "Oracle localized metrics")
    for channel, total in oracle["inventory_exact"].items():
        require(sum(Fraction(row["inventory_exact"][channel]) for row in oracle["subdemand_metrics"].values())
                == Fraction(total), "Exact sub-demand additivity")
    scales = oracle["matrix"]["scales"]
    require(Fraction(scales["lc3"]) == 1000 and Fraction(scales["leaf_clinker"]) == 1150
            and Fraction(scales["c0f7cd3a"]) == 300 and Fraction(scales["bb453c04"]) == 150
            and Fraction(scales["a4c8f1e2"]) == 600 and Fraction(scales["freight_adapter"]) == 65,
            "Independent scenario anchor scales")
    require(references["process_water"]["freshwater_m3"] == Fraction("0.00101"), "Municipal freshwater balance")

    expected_codes = [
        ("H2-COPRODUCT-POWER-TRAP",), ("LEGACY-WATER-1000X",),
        ("WATER-DUAL-BIND", "BINDING-AMBIGUOUS"),
        ("FLYASH-30TKM-DEDUP", "BLENDED-ELECTRICITY-1000X"),
        ("SHARED-SUPPLIER-SPLIT",), ("HORIZON-FABRICATION",),
    ]
    for (name, result), codes in zip(list(results.items())[1:], expected_codes):
        require(set(codes) <= {row["code"] for row in result["diagnostics"]}, f"{name} diagnostic")
        require(result["VSCR_topo"] < 1 and result["VSCR_wt"] < 1, f"{name} VSCR")
    _, legacy, dual, overlap, split, horizon = list(results.values())[1:]
    require(Fraction(legacy["service_diagnostics"]["process_water"]["inventory_exact"]["freshwater_m3"])
            == Fraction("0.00001")
            and legacy["service_diagnostics"]["process_water"]["Log10-Err"]["freshwater_m3"] > 2,
            "Legacy water intensity must show two orders of magnitude of local freshwater error")
    require(legacy["SDR"] < 1 and legacy["Sys-RE"]["freshwater_m3"] > 0, "Legacy water scope")
    require(dual["matrix_status"] == "Matrix-Disconnected"
            and 1.98 < dual["service_diagnostics"]["process_water"]["freshwater_multiplier"] < 2
            and dual["matrix"]["parallel_supply_counterfactual"]["status"] == "Solved", "Ambiguous water counterfactual")
    require(overlap["node_diagnostics"]["blended_cement_electricity_MJ_per_kg"]["Log10-Err_max"] > 3
            and Fraction(overlap["matrix"]["scales"]["freight_adapter"]) == 95, "Fly ash and electricity error magnitude")
    require(split["shared_services"]["power_US"]["n_authored"] == 3 and split["SDR"] < .9
            and split["Action-Macro-F1"] < 1 and split["Sys-RE_max"] == 0, "Shared lock penalty")
    require(horizon["HFR"] == .5
            and horizon["by_demand"]["D3_Pozzolan_RCF_RHA_Portfolio"]["Sys-RE"]["fossil_CO2_kg"] > .04
            and horizon["node_diagnostics"]["pozzolan_direct_fossil_CO2_kg_per_kg"]["Sys-RE_max"] > 2,
            "Unsupported shipping addition must change the D3 fossil CO2 result")
    d3 = "D3_Pozzolan_RCF_RHA_Portfolio"
    require(legacy["service_probe_metrics"]["process_water"]["SubDemand-Log10-Err"]["freshwater_m3"] > 2
            and legacy["subdemand_metrics"][d3]["SubDemand-RE"]["freshwater_m3"] > .4,
            "Legacy water localized errors")
    require(horizon["subdemand_metrics"][d3]["SubDemand-RE"]["fossil_CO2_kg"] > .05,
            "Horizon localized error")
    require(dual["service_probe_metrics"]["process_water"]["matrix_status"] == "Ambiguous",
            "Ambiguous water cannot produce a scored single-provider probe")
    checks = verify_edge_cases(capsule, references, cases)
    open_results = verify_open(capsule, references, cases, expected_codes)

    destination = ROOT / "out"
    output = {"capsule_id": capsule.scenario["capsule_id"], "cases": results, "additional_checks": checks, "open_cases": open_results}
    write_report(destination / "self_test_metrics.json", output)
    markdown = [
        "# SCM-Closure-Pilot-v1 self-test", "",
        "The oracle and all six negative cases passed their diagnostic assertions.", "",
        "| Case | Matrix | VSCR topo | VSCR wt | Max Sys-RE | Max Log10-Err | Action F1 | SDR | HFR | L1 pass |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    keys = ("VSCR_topo", "VSCR_wt", "Sys-RE_max", "Log10-Err_max", "Action-Macro-F1", "SDR", "HFR", "L1_pass_rate")
    for name, result in results.items():
        row = " | ".join(str(result[key]) for key in keys)
        markdown.append(f"| `{name}` | {result['matrix_status']} | {row} |")
    markdown.extend(["", "## Open scoring regression", "",
        f"Renamed and rounded candidate VSCR topo = {open_results['renamed_rounded_positive']['VSCR_topo']}. "
        f"Max Sys-RE = {open_results['renamed_rounded_positive']['Max_Sys_RE']}. "
        "All six renamed negative cases still triggered their expected diagnostics.",
        "", "## Sub-demand errors", "",
        "| Case | Max SubDemand-RE | Max SubDemand-Log10-Err |",
        "|---|---:|---:|",
        *(f"| {name} | {result['Max_SubDemand_RE']} | {result['Max_SubDemand_Log10_Err']} |"
          for name, result in results.items()),
        "", "## Diagnostic magnitudes", "",
        f"- D3 legacy-water freshwater SubDemand-RE = "
        f"{legacy['subdemand_metrics'][d3]['SubDemand-RE']['freshwater_m3']}.",
        f"- Legacy water service freshwater Log10-Err = {legacy['service_diagnostics']['process_water']['Log10-Err']['freshwater_m3']}. "
        "The 1000× reference denominator error and the separate intake correction yield a 101× modeled freshwater discrepancy.",
        f"- Dual binding delegates 2 kg of service per 1 kg requested. The parallel-supply freshwater multiplier is "
        f"{dual['service_diagnostics']['process_water']['freshwater_multiplier']}. The scored matrix receives disconnected penalties.",
        f"- Fly ash regression adds 30 tkm and restores 37.8 MJ/kg. D2 electricity Log10-Err = "
        f"{overlap['by_demand']['D2_FlyAsh_Cement_Consumers']['Log10-Err']['electricity_MJ']}.",
        "- Three identical power adapters leave inventory totals unchanged. The power service score is 1/3.",
        f"- The unsupported shipping addition changes D3 fossil CO2 by "
        f"{horizon['by_demand']['D3_Pozzolan_RCF_RHA_Portfolio']['Sys-RE']['fossil_CO2_kg']:.4%}.",
        "", "Additional assertions cover " + ", ".join(checks) + ".", "",
    ])
    (destination / "self_test_report.md").write_text("\n".join(markdown), encoding="utf-8")
    print(f"Passed SCM-Closure-Pilot-v1 self-test (oracle, {len(cases)} negative cases, {len(checks)} additional checks).")
    print("Oracle: VSCR_topo=1.0 VSCR_wt=1.0 Max(Sys-RE)=0.0 Max(Log10-Err)=0.0 "
          "Action-Macro-F1=1.0 SDR=1.0 HFR=0.0 L1_pass_rate=1.0")
    print("Open evaluation: renamed/rounded positive and six renamed negative cases passed.")
    print("Reports: out/self_test_metrics.json and out/self_test_report.md")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--capsule", type=Path, default=ROOT / "capsule_v1")
    choice = cli.add_mutually_exclusive_group(required=True)
    choice.add_argument("--submission", type=Path)
    choice.add_argument("--self-test", action="store_true")
    cli.add_argument("--out", type=Path)
    cli.add_argument("--open-eval", action="store_true", help="Infer roles by physical interfaces and score rounded inventory")
    args = cli.parse_args()
    if args.self_test and args.out:
        cli.error("--out is supported with --submission")
    try:
        capsule = Capsule(args.capsule)
        reference = get_reference(capsule)
        if args.self_test:
            self_test(capsule, reference)
        else:
            report = evaluate(capsule, load(args.submission), reference, open_eval=args.open_eval)
            if args.out:
                write_report(args.out, report)
            else:
                print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, AssertionError) as exc:
        cli.exit(2, f"Evaluation failed: {exc}\n")


if __name__ == "__main__":
    main()
