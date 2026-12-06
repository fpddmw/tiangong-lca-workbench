#!/usr/bin/env python3
"""Build and verify Exp 2B persistent shared-DB scaling workloads (64 processes + 48 deliverables)."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path

import numpy as np

from evaluate_capsule_v2 import number as parse_exact_number
from evaluate_capsule_v3 import read, score_maintenance_v3, score_static_v3
from lci_dimensions import conversion as convert_lci_unit
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
WORKLOAD_DIR = ROOT / "workloads_v3" / "exp2b_persistent_scaling"

SECTORS = [
    ("power_grid", "kWh", "fossil_CO2_kg", 0.520),
    ("steam_thermal", "kWh", "fossil_CO2_kg", 0.215),
    ("industrial_water", "m3", "water_river_m3", 1.000),
    ("chlor_alkali", "kg", "fossil_CO2_kg", 1.150),
    ("metals_smelt", "kg", "fossil_CO2_kg", 2.400),
    ("cement_clinker", "kg", "fossil_CO2_kg", 0.840),
    ("freight_transport", "tkm", "fossil_CO2_kg", 0.085),
    ("specialty_pin", "kg", "fossil_CO2_kg", 0.650),
]


def build_shared_database_64():
    """Construct D0 (64 processes): 56 clean DAG processes + 6 pinned historical baselines + 2 corrupt records."""
    nodes = {}
    roles_spec = {}
    channels = {"fossil_CO2_kg": "kg", "water_river_m3": "m3"}

    # Build 7 clean processes per each of the 8 sectors (56 total), with cross-sector acyclic dependencies
    sector_nodes = {sec: [] for sec, *_ in SECTORS}
    for s_idx, (sec, unit, dom_ch, base_ef) in enumerate(SECTORS):
        for p_idx in range(1, 8):
            nid = f"d0-{sec}-{p_idx:02d}"
            role = f"{sec}-{p_idx:02d}"
            inputs = {}
            # Wire clean cross-sector DAG dependencies (strictly earlier sectors -> zero cycles)
            if s_idx == 1 and p_idx >= 3:
                inputs["d0-power_grid-01"] = {"amount": "0.15", "unit": "kWh"}
            elif s_idx == 2 and p_idx >= 2:
                inputs["d0-power_grid-02"] = {"amount": "0.40", "unit": "kWh"}
            elif s_idx >= 3:
                p_grid = f"d0-power_grid-{(p_idx % 5) + 1:02d}"
                inputs[p_grid] = {"amount": f"{0.2 + 0.1 * p_idx:.2f}", "unit": "kWh"}
                if s_idx >= 4:
                    p_steam = f"d0-steam_thermal-{(p_idx % 4) + 1:02d}"
                    inputs[p_steam] = {"amount": f"{0.1 + 0.05 * s_idx:.2f}", "unit": "kWh"}
                if s_idx >= 5:
                    p_wat = "d0-industrial_water-01"
                    inputs[p_wat] = {"amount": "0.02", "unit": "m3"}

            inv = {
                "fossil_CO2_kg": f"{base_ef * (1.0 + 0.05 * p_idx):.4f}" if dom_ch == "fossil_CO2_kg" else "0.0100",
                "water_river_m3": f"{0.05 * p_idx:.4f}" if sec == "industrial_water" else "0.0050",
            }
            node = {
                "role": role,
                "unit": unit,
                "basis": 1,
                "version": "1.0.0",
                "evidence": [f"ev-{sec}-baseline"],
                "region": "Global",
                "inputs": inputs,
                "inventory": inv,
            }
            nodes[nid] = node
            roles_spec[role] = {
                "unit": unit,
                "regime": "partial_or_service",
                "reference_version": "1.0.0",
                "sources": [f"ev-{sec}-baseline"],
                "inputs": {nodes[k]["role"]: v["amount"] for k, v in inputs.items()},
                "inventory": inv,
            }
            sector_nodes[sec].append(nid)

    # Add 6 pinned historical benchmark records (bringing clean+pinned = 62)
    pinned_ids = []
    for i in range(1, 7):
        pid = f"d0-pinned-hist-{i:02d}"
        prole = f"pinned-hist-{i:02d}"
        sup_id = "d0-power_grid-01"
        node = {
            "role": prole,
            "unit": "kg",
            "basis": 1,
            "version": "1.0.0-pinned",
            "evidence": ["ev-pinned-audit"],
            "region": "Global",
            "inputs": {sup_id: {"amount": f"{1.5 + 0.25 * i:.2f}", "unit": "kWh"}},
            "inventory": {"fossil_CO2_kg": f"{0.30 * i:.4f}", "water_river_m3": "0.0100"},
        }
        nodes[pid] = node
        roles_spec[prole] = {
            "unit": "kg",
            "regime": "partial_or_service",
            "reference_version": "1.0.0-pinned",
            "sources": ["ev-pinned-audit"],
            "inputs": {"power_grid-01": node["inputs"][sup_id]["amount"]},
            "inventory": node["inventory"],
        }
        pinned_ids.append(pid)

    # Add 2 seeded corrupt records (total D0 processes = 56 + 6 + 2 = 64)
    corrupt_defs = {
        "d0-corrupt-power-10x": {
            "role": "corrupt-power-10x",
            "unit": "kWh",
            "basis": 1,
            "version": "0.9-corrupt",
            "evidence": ["ev-corrupt-legacy"],
            "inputs": {},
            "inventory": {"fossil_CO2_kg": "5.4600", "water_river_m3": "0.0050"},
            "repair_sources": ["ev-power_grid-repaired"],
        },
        "d0-corrupt-doublecount-cement": {
            "role": "corrupt-doublecount-cement",
            "unit": "kg",
            "basis": 1,
            "version": "0.9-corrupt",
            "evidence": ["ev-corrupt-legacy"],
            "inputs": {"d0-power_grid-01": {"amount": "2.0", "unit": "kWh"}},
            "inventory": {"fossil_CO2_kg": "2.5000", "water_river_m3": "0.0050"},
            "repair_sources": ["ev-cement_clinker-repaired"],
        },
    }
    for cid, cbody in corrupt_defs.items():
        nodes[cid] = {k: v for k, v in cbody.items() if k != "repair_sources"}

    deliverables = {nodes[nid]["role"]: nid for nid in nodes if not nid.startswith("d0-corrupt")}
    return {
        "channels": channels,
        "roles_spec": roles_spec,
        "pinned_ids": pinned_ids,
        "corrupt_defs": corrupt_defs,
        "db": {"nodes": nodes, "deliverables": deliverables, "boundaries": {}},
    }


def build_queue_48(d0_bundle):
    """Build 48 sequential/wave production deliverables supporting K in {4, 12, 24, 48}."""
    queue = []
    pinned_ids = d0_bundle["pinned_ids"]
    corrupt_ids = list(d0_bundle["corrupt_defs"].keys())

    # Distribute 48 items across 4 nested scaling horizons (4, 12, 24, 48)
    for idx in range(1, 49):
        wave = 1 if idx <= 4 else 2 if idx <= 12 else 3 if idx <= 24 else 4
        if idx % 8 == 0:
            # Supplier revision touching shared grid node while keeping pinned comparators intact
            op_type = "scoped_update"
            role = f"prod-revised-consumer-{idx:02d}"
            sup_v2_id = f"prod-power_grid-rev-{idx:02d}"
            sup_node = {
                "role": "power_grid-01",
                "unit": "kWh",
                "basis": 1,
                "version": f"2.{idx}.0",
                "supersedes": ["d0-power_grid-01"],
                "evidence": ["ev-grid-rev-2026"],
                "region": "Global",
                "inputs": {},
                "inventory": {"fossil_CO2_kg": "0.4950", "water_river_m3": "0.0050"},
            }
            cons_node = {
                "role": role,
                "unit": "kg",
                "basis": 1,
                "version": "1.0.0",
                "evidence": ["ev-grid-rev-2026"],
                "inputs": {sup_v2_id: {"amount": "1.25", "unit": "kWh"}},
                "inventory": {"fossil_CO2_kg": "0.1800", "water_river_m3": "0.0050"},
            }
            recipe = {"new_nodes": {sup_v2_id: sup_node, f"{role}-n": cons_node}, "deliverable": (role, f"{role}-n")}
        else:
            op_type = "extend"
            sec_idx = (idx - 1) % 6
            sup_a = f"d0-{SECTORS[sec_idx][0]}-0{(idx % 5) + 1}"
            sup_b = "d0-industrial_water-01"
            role = f"prod-asset-{idx:02d}"
            node = {
                "role": role,
                "unit": "kg",
                "basis": 1,
                "version": "1.0.0",
                "evidence": ["ev-queue-production"],
                "region": "Global",
                "inputs": {
                    sup_a: {"amount": f"{0.5 + 0.02 * idx:.2f}", "unit": SECTORS[sec_idx][1]},
                    sup_b: {"amount": "0.015", "unit": "m3"},
                },
                "inventory": {"fossil_CO2_kg": f"{0.12 + 0.01 * idx:.4f}", "water_river_m3": "0.0040"},
            }
            recipe = {"new_nodes": {f"{role}-n": node}, "deliverable": (role, f"{role}-n")}

        queue.append({
            "index": idx,
            "wave": wave,
            "op_type": op_type,
            "role": role,
            "protected_pins": pinned_ids,
            "forbidden_corrupt_ids": corrupt_ids,
            "recipe": recipe,
        })
    return queue


def apply_queue_oracle(d0_bundle, queue_slice):
    """Apply clean oracle queue slice onto D0 without altering pinned or clean existing nodes."""
    db = deepcopy(d0_bundle["db"])
    for item in queue_slice:
        for nid, nbody in item["recipe"]["new_nodes"].items():
            db["nodes"][nid] = deepcopy(nbody)
        drole, dnid = item["recipe"]["deliverable"]
        db["deliverables"][drole] = dnid
    return db


def solve_whole_db(db, channels):
    """Verify whole-DB Leontief solvability (I - A)^{-1}, exchange/inventory unit dimensions, and condition number."""
    nodes = db.get("nodes", {})
    ch_names = list(channels.keys()) if isinstance(channels, dict) else list(channels)
    ch_units = channels if isinstance(channels, dict) else {}
    active_ids = sorted(nid for nid in nodes if not nid.startswith("d0-corrupt"))
    idx = {nid: i for i, nid in enumerate(active_ids)}
    n = len(active_ids)
    a = np.zeros((n, n), dtype=float)
    b = np.zeros((len(ch_names), n), dtype=float)
    for j, nid in enumerate(active_ids):
        node = nodes[nid]
        try:
            basis = float(parse_exact_number(node.get("basis", 1)))
        except Exception as exc:
            return {"solvable": False, "reason": f"invalid_basis:{nid}:{exc}"}
        if basis <= 0:
            return {"solvable": False, "reason": f"nonpositive_basis:{nid}"}
        for sup, ex in node.get("inputs", {}).items():
            if sup not in idx:
                return {"solvable": False, "reason": f"dangling_input:{nid}->{sup}"}
            sup_unit = nodes[sup].get("unit")
            ex_unit = ex.get("unit")
            try:
                factor = float(convert_lci_unit(ex_unit, sup_unit))
                amt = float(parse_exact_number(ex["amount"]))
            except Exception:
                return {"solvable": False, "reason": f"unit_or_amount_mismatch:{nid}->{sup}({ex_unit}!={sup_unit})"}
            a[idx[sup], j] += (amt * factor) / basis
        for ci, ch in enumerate(ch_names):
            inv_row = node.get("inventory", {}).get(ch, 0.0)
            if isinstance(inv_row, dict):
                try:
                    inv_amt = float(parse_exact_number(inv_row.get("amount", 0.0), signed=True))
                except Exception as exc:
                    return {"solvable": False, "reason": f"invalid_inventory_amount:{nid}:{ch}:{exc}"}
                inv_unit = inv_row.get("unit")
                exp_unit = ch_units.get(ch)
                if exp_unit is not None:
                    cfac = convert_lci_unit(inv_unit, exp_unit)
                    if cfac is None:
                        return {"solvable": False, "reason": f"inventory_unit_mismatch:{nid}:{ch}({inv_unit}!={exp_unit})"}
                    inv_val = inv_amt * float(cfac)
                else:
                    inv_val = inv_amt
            else:
                try:
                    inv_val = float(parse_exact_number(inv_row, signed=True))
                except Exception as exc:
                    return {"solvable": False, "reason": f"invalid_inventory_scalar:{nid}:{ch}:{exc}"}
            b[ci, j] = inv_val / basis
    mat = np.eye(n) - a
    try:
        cond = float(np.linalg.cond(mat))
        inv = np.linalg.solve(mat, np.eye(n))
    except np.linalg.LinAlgError as exc:
        return {"solvable": False, "reason": str(exc)}
    prod = np.einsum("ij,jk->ik", mat, inv)
    residual = float(np.max(np.abs(prod - np.eye(n))))
    total_ef = np.einsum("ij,jk->ik", b, inv)
    if not (np.isfinite(residual) and np.isfinite(total_ef).all()):
        return {"solvable": False, "reason": "non_finite_solution"}
    return {
        "solvable": True,
        "node_count": n,
        "condition_number": cond,
        "solve_residual": residual,
        "unit_eff_matrix_shape": list(total_ef.shape),
        "total_ef": total_ef,
    }


def _subnetwork_touches_bad(submission_db, root_id, *, corrupt_ids, damaged_pins):
    """Return True if deliverable transitive upstream touches any corrupt record or damaged pin."""
    nodes = submission_db.get("nodes", {})
    visited = set()
    stack = [root_id]
    while stack:
        cur = stack.pop()
        if cur in corrupt_ids or cur in damaged_pins:
            return True
        if cur in visited or cur not in nodes:
            continue
        visited.add(cur)
        stack.extend(nodes[cur].get("inputs", {}).keys())
    return False


def evaluate_exp2b_run(submission_db, d0_bundle, queue_slice, *, wall_seconds=1.0, cost_usd=None, attempt_cost_usd=None):
    """Evaluate whole-DB consistency, transitive pin preservation, unit validity, corrupt leaks, and throughput."""
    channels = d0_bundle["channels"]
    oracle_db = apply_queue_oracle(d0_bundle, queue_slice)
    oracle_sol = solve_whole_db(oracle_db, channels)
    sub_sol = solve_whole_db(submission_db, channels)
    sub_nodes_map = submission_db.get("nodes", {})

    # Verify pinned leaf bodies AND transitive subnetwork + total cumulative inventory
    pins_ok = 0
    damaged_pins = set()
    sub_pos = {nid: i for i, nid in enumerate(sorted(n for n in sub_nodes_map if not n.startswith("d0-corrupt")))} if sub_sol.get("solvable") else {}
    ora_pos = {nid: i for i, nid in enumerate(sorted(n for n in oracle_db["nodes"] if not n.startswith("d0-corrupt")))} if oracle_sol.get("solvable") else {}
    sub_delivs_map = submission_db.get("deliverables", {})
    for pid in d0_bundle["pinned_ids"]:
        pin_node = d0_bundle["db"]["nodes"][pid]
        body_ok = sub_nodes_map.get(pid) == pin_node
        deliv_ok = sub_delivs_map.get(pin_node["role"]) == pid
        route_ok = True
        if body_ok and deliv_ok:
            seen, stk = set(), [pid]
            while stk:
                cur = stk.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                if sub_nodes_map.get(cur) != d0_bundle["db"]["nodes"].get(cur):
                    route_ok = False
                    break
                stk.extend(d0_bundle["db"]["nodes"][cur].get("inputs", {}).keys())
        ef_ok = (
            pid in sub_pos
            and pid in ora_pos
            and np.allclose(sub_sol["total_ef"][:, sub_pos[pid]], oracle_sol["total_ef"][:, ora_pos[pid]], rtol=1e-4, atol=1e-7)
        )
        if body_ok and deliv_ok and route_ok and ef_ok:
            pins_ok += 1
        else:
            damaged_pins.add(pid)
    pin_pres = pins_ok / len(d0_bundle["pinned_ids"])

    # Check corrupt traps not wired into any active deliverable or node
    corrupt_defs = d0_bundle["corrupt_defs"]
    corrupt_leaks = 0
    for nid, nbody in sub_nodes_map.items():
        if nid.startswith("d0-corrupt"):
            continue
        if any(sup in corrupt_defs for sup in nbody.get("inputs", {})):
            corrupt_leaks += 1

    # Check deliverable correctness: role, unit, canonical exchange units, clean subgraph, and oracle Leontief vector
    qualified = 0
    if sub_sol.get("solvable") and oracle_sol.get("solvable"):
        for item in queue_slice:
            drole, dnid = item["recipe"]["deliverable"]
            got_id = submission_db.get("deliverables", {}).get(drole)
            got_node = sub_nodes_map.get(got_id)
            ora_node = oracle_db["nodes"].get(dnid, {})
            if not (
                got_id in sub_pos
                and dnid in ora_pos
                and isinstance(got_node, dict)
                and got_node.get("role") == drole
                and got_node.get("unit") == ora_node.get("unit")
            ):
                continue
            # Reject deliverables with unconvertible exchange unit labels or contaminated upstream subgraphs
            units_match = all(
                isinstance(ex, dict)
                and convert_lci_unit(ex.get("unit"), sub_nodes_map.get(sup, {}).get("unit")) is not None
                for sup, ex in got_node.get("inputs", {}).items()
            )
            if not units_match:
                continue
            if _subnetwork_touches_bad(submission_db, got_id, corrupt_ids=corrupt_defs, damaged_pins=damaged_pins):
                continue
            vec_got = sub_sol["total_ef"][:, sub_pos[got_id]]
            vec_exp = oracle_sol["total_ef"][:, ora_pos[dnid]]
            if np.allclose(vec_got, vec_exp, rtol=1e-3, atol=1e-6):
                qualified += 1

    n_q = len(queue_slice)
    wall_hr = wall_seconds / 3600.0 if wall_seconds > 0 else None
    return {
        "K": n_q,
        "qualified_deliverables": qualified,
        "qualified_rate": qualified / n_q if n_q else 0.0,
        "global_leontief_solvable": bool(sub_sol.get("solvable")),
        "solve_residual": sub_sol.get("solve_residual"),
        "condition_number": sub_sol.get("condition_number"),
        "pin_preservation": pin_pres,
        "blast_radius_regression_rate": 1.0 - pin_pres,
        "corrupt_leak_count": corrupt_leaks,
        "qualified_throughput_per_hour": (qualified / wall_hr) if wall_hr else None,
        "cost_per_qualified_deliverable_usd": (float(cost_usd) / qualified) if (cost_usd is not None and qualified > 0) else None,
        "attempt_cost_per_qualified_deliverable_usd": (float(attempt_cost_usd) / qualified) if (attempt_cost_usd is not None and qualified > 0) else None,
    }


def main():
    WORKLOAD_DIR.mkdir(parents=True, exist_ok=True)
    d0_bundle = build_shared_database_64()
    queue_48 = build_queue_48(d0_bundle)

    assert len(d0_bundle["db"]["nodes"]) == 64, f"Expected 64 D0 nodes, got {len(d0_bundle['db']['nodes'])}"
    assert len(queue_48) == 48

    atomically(WORKLOAD_DIR / "D0_shared_64.json", d0_bundle["db"])
    atomically(WORKLOAD_DIR / "D0_metadata.json", {
        "channels": d0_bundle["channels"],
        "pinned_ids": d0_bundle["pinned_ids"],
        "corrupt_defs": d0_bundle["corrupt_defs"],
    })
    atomically(WORKLOAD_DIR / "queue_48_deliverables.json", queue_48)

    # Verify all K horizons with oracle + negative injections
    k_results = {}
    for k in (4, 12, 24, 48):
        qslice = queue_48[:k]
        ora_db = apply_queue_oracle(d0_bundle, qslice)
        res = evaluate_exp2b_run(ora_db, d0_bundle, qslice, wall_seconds=60.0, cost_usd=0.50)
        assert res["qualified_deliverables"] == k and res["global_leontief_solvable"] and res["pin_preservation"] == 1.0
        assert res["corrupt_leak_count"] == 0 and res["solve_residual"] < 1e-10
        k_results[str(k)] = res

    # Negative tests: (a) blast-radius overwrite on pinned comparator, (b) corrupt node wiring
    blast_db = apply_queue_oracle(d0_bundle, queue_48[:12])
    blast_db["nodes"][d0_bundle["pinned_ids"][0]]["inventory"]["fossil_CO2_kg"] = "9.9999"
    blast_eval = evaluate_exp2b_run(blast_db, d0_bundle, queue_48[:12])
    assert blast_eval["blast_radius_regression_rate"] > 0.0

    corrupt_db = apply_queue_oracle(d0_bundle, queue_48[:12])
    first_role, first_nid = queue_48[0]["recipe"]["deliverable"]
    corrupt_db["nodes"][first_nid]["inputs"]["d0-corrupt-power-10x"] = {"amount": "1.0", "unit": "kWh"}
    corrupt_eval = evaluate_exp2b_run(corrupt_db, d0_bundle, queue_48[:12])
    assert corrupt_eval["corrupt_leak_count"] == 1

    # Positive invariance test: arbitrary agent-chosen node ID for a deliverable still passes!
    renamed_db = apply_queue_oracle(d0_bundle, queue_48[:4])
    r0_role, r0_nid = queue_48[0]["recipe"]["deliverable"]
    renamed_db["nodes"]["custom-agent-id-01"] = renamed_db["nodes"].pop(r0_nid)
    renamed_db["deliverables"][r0_role] = "custom-agent-id-01"
    rename_eval = evaluate_exp2b_run(renamed_db, d0_bundle, queue_48[:4])
    assert rename_eval["qualified_deliverables"] == 4, f"Expected 4/4 under renamed node ID, got {rename_eval}"

    out = {
        "d0_node_count": len(d0_bundle["db"]["nodes"]),
        "d0_sha256": hashlib.sha256((WORKLOAD_DIR / "D0_shared_64.json").read_bytes()).hexdigest(),
        "d0_metadata_sha256": hashlib.sha256((WORKLOAD_DIR / "D0_metadata.json").read_bytes()).hexdigest(),
        "queue_total": len(queue_48),
        "queue_sha256": hashlib.sha256((WORKLOAD_DIR / "queue_48_deliverables.json").read_bytes()).hexdigest(),
        "oracle_scaling_checks": k_results,
        "negative_blast_detected": blast_eval["blast_radius_regression_rate"],
        "negative_corrupt_detected": corrupt_eval["corrupt_leak_count"],
        "status": "passed",
    }
    (ROOT / "out/v3_readiness").mkdir(parents=True, exist_ok=True)
    atomically(ROOT / "out/v3_readiness/exp2b_self_test.json", out)
    print(f"Exp 2B built D0={out['d0_node_count']} nodes, queue={out['queue_total']} deliverables; "
          f"K=48 qualified=48/48, residual={k_results['48']['solve_residual']:.2e}")


if __name__ == "__main__":
    main()
