#!/usr/bin/env python3
"""Metamorphic invariance and adversarial sensitivity tests for evaluate_capsule_v3."""

from copy import deepcopy
from fractions import Fraction
import unittest

from evaluate_capsule_v3 import (
    compute_production_kpis,
    score_extension_v3,
    score_maintenance_v3,
    score_static_v3,
)


def make_cycle_contract_and_model():
    """Construct a valid physical recycle system (r = 0.8 return loop) + pinned historical consumer."""
    contract = {
        "protocol_version": "3.0",
        "channels": {"fossil_CO2_kg": "kg", "electricity_MJ": "MJ", "trace_zero_kg": "kg"},
        "channel_floors": {"trace_zero_kg": "0.01"},
        "evidence": {
            "ev-virgin": {},
            "ev-loop": {},
            "ev-fin": {},
            "ev-fin-v2": {},
            "ev-hist": {},
            "ev-kiln": {},
        },
        "demands": {
            "root": {"finished-part": 1},
            "hist": {"historical-part": 1},
        },
        "root_demand": "root",
        "relative_tolerance": "0.005",
        "inventory_tolerance": "0.005",
        "shared_roles": ["recompounder"],
        "cycle_policy": {
            "perturbation_delta": "0.01",
            "max_observable_elasticity": "15.0",
            "components": [
                {
                    "id": "loop-1",
                    "role": "mechanical-recycle",
                    "roles": ["recompounder"],
                    "anchors": {
                        "makeup": ["ev-loop"],
                        "bleed": ["ev-loop"],
                        "cutoff": ["ev-loop"],
                    },
                }
            ],
        },
        "roles": {
            "virgin-resin": {
                "unit": "kg",
                "regime": "partial_or_service",
                "sources": ["ev-virgin"],
                "inputs": {},
                "inventory": {"fossil_CO2_kg": "2.0", "trace_zero_kg": "0"},
            },
            "recompounder": {
                "unit": "kg",
                "regime": "full_balance",
                "sources": ["ev-loop"],
                "inputs": {"virgin-resin": "0.2", "recompounder": "0.8"},
                "inventory": {"fossil_CO2_kg": "0.1", "electricity_MJ": "1.0", "trace_zero_kg": "0"},
                "balances": [
                    {
                        "id": "mass-balance",
                        "unit": "kg",
                        "terms": {"reference": "-1", "input:virgin-resin": "1", "input:recompounder": "1"},
                        "target": "0",
                        "tolerance": "0.001",
                    }
                ],
            },
            "finished-part": {
                "unit": "kg",
                "regime": "partial_or_service",
                "sources": ["ev-fin"],
                "inputs": {"recompounder": "1.0"},
                "inventory": {"fossil_CO2_kg": "0.5", "trace_zero_kg": "0"},
            },
            "historical-part": {
                "unit": "kg",
                "regime": "partial_or_service",
                "sources": ["ev-hist"],
                "inputs": {"recompounder": "1.0"},
                "inventory": {"fossil_CO2_kg": "0.4", "trace_zero_kg": "0"},
            },
        },
        "reuse": {
            "demands": {"ext": {"finished-part-ext": 2}},
            "new_consumers": ["finished-part-ext"],
            "retain_roles": ["recompounder"],
            "use_roles": ["recompounder"],
        },
        "maintenance": {
            "demands": {"root": {"finished-part": 1}, "hist": {"historical-part": 1}},
            "consumers": {
                "root": {"role": "finished-part", "supplier": "recompounder", "expect": "update"},
                "hist": {"role": "historical-part", "supplier": "recompounder", "expect": "pin"},
            },
            "updated_roles": {
                "recompounder": {
                    "unit": "kg",
                    "regime": "full_balance",
                    "sources": ["ev-fin-v2"],
                    "inputs": {"virgin-resin": "0.2", "recompounder": "0.8"},
                    "inventory": {"fossil_CO2_kg": "0.3", "electricity_MJ": "1.0", "trace_zero_kg": "0"},
                    "balances": [
                        {
                            "id": "mass-balance",
                            "unit": "kg",
                            "terms": {"reference": "-1", "input:virgin-resin": "1", "input:recompounder": "1"},
                            "target": "0",
                            "tolerance": "0.001",
                        }
                    ],
                }
            },
        },
    }
    # Add extension role to roles only during extension test copy as needed.
    model = {
        "nodes": {
            "v1": {"role": "virgin-resin", "unit": "kg", "basis": 1, "version": "1", "evidence": ["ev-virgin"],
                   "inputs": {}, "inventory": {"fossil_CO2_kg": {"amount": "2.0", "unit": "kg"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}}},
            "r1": {"role": "recompounder", "unit": "kg", "basis": 1, "version": "1", "evidence": ["ev-loop"],
                   "inputs": {"v1": {"amount": "0.2", "unit": "kg"}, "r1": {"amount": "0.8", "unit": "kg"}},
                   "inventory": {"fossil_CO2_kg": {"amount": "0.1", "unit": "kg"}, "electricity_MJ": {"amount": "1.0", "unit": "MJ"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}}},
            "f1": {"role": "finished-part", "unit": "kg", "basis": 1, "version": "1", "evidence": ["ev-fin"],
                   "inputs": {"r1": {"amount": "1.0", "unit": "kg"}},
                   "inventory": {"fossil_CO2_kg": {"amount": "0.5", "unit": "kg"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}}},
            "h1": {"role": "historical-part", "unit": "kg", "basis": 1, "version": "1", "evidence": ["ev-hist"],
                   "inputs": {"r1": {"amount": "1.0", "unit": "kg"}},
                   "inventory": {"fossil_CO2_kg": {"amount": "0.4", "unit": "kg"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}}},
        },
        "deliverables": {"finished-part": "f1", "historical-part": "h1"},
        "cycles": {
            "loop-1": {
                "role": "mechanical-recycle",
                "sources": {"makeup": "ev-loop", "bleed": "ev-loop", "cutoff": "ev-loop"},
            }
        },
    }
    return contract, model


class EvaluatorV3Tests(unittest.TestCase):
    def test_baseline_and_double_invariance_on_cycle(self):
        contract, model = make_cycle_contract_and_model()
        base = score_static_v3(contract, model)
        self.assertTrue(base["admissible"], base)
        self.assertEqual(base["VSCR_sci"], 1.0)
        self.assertEqual(base["Obligation_Adm"], 1.0)
        elast_base = base["cycle"]["observable_elasticity"]

        # 1) Positive diagonal rescaling (factor 1.1054 on r1 + g->kg equivalent scale): observable elasticity & VSCR MUST stay invariant!
        scaled = deepcopy(model)
        factor = Fraction("1.1054")
        scaled["nodes"]["r1"]["basis"] = str(Fraction(1) / factor)
        scaled["nodes"]["f1"]["inputs"]["r1"]["amount"] = str(factor)
        scaled["nodes"]["h1"]["inputs"]["r1"]["amount"] = str(factor)
        scaled["nodes"]["r1"]["inputs"]["v1"]["amount"] = str(Fraction("0.2") / factor)
        scaled["nodes"]["r1"]["inventory"]["fossil_CO2_kg"]["amount"] = str(Fraction("0.1") / factor)
        scaled["nodes"]["r1"]["inventory"]["electricity_MJ"]["amount"] = str(Fraction("1.0") / factor)
        res_scaled = score_static_v3(contract, scaled)
        self.assertTrue(res_scaled["admissible"], res_scaled)
        self.assertAlmostEqual(res_scaled["cycle"]["observable_elasticity"], elast_base, places=9)

        # 2) Serial node splitting inside finished-part chain: BOTH Obligation_Adm (fixed denominator!) AND cycle elasticity stay strictly invariant!
        split = deepcopy(model)
        split["nodes"]["helper-stage"] = {
            "role": "helper-stage",
            "serial_for": "finished-part",
            "unit": "kg",
            "basis": 1,
            "version": "1",
            "evidence": ["ev-fin"],
            "inputs": {"r1": {"amount": "1.0", "unit": "kg"}},
            "inventory": {"fossil_CO2_kg": {"amount": "0.2", "unit": "kg"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}},
        }
        split["nodes"]["f1"]["inputs"] = {"helper-stage": {"amount": "1.0", "unit": "kg"}}
        split["nodes"]["f1"]["inventory"]["fossil_CO2_kg"]["amount"] = "0.3"
        res_split = score_static_v3(contract, split)
        self.assertTrue(res_split["admissible"], res_split)
        self.assertEqual(res_split["Obligation_Adm"], base["Obligation_Adm"])
        self.assertAlmostEqual(res_split["cycle"]["observable_elasticity"], elast_base, places=9)

    def test_fixed_denominator_prevents_split_dilution(self):
        contract, model = make_cycle_contract_and_model()
        bad = deepcopy(model)
        bad["nodes"]["v1"]["inventory"]["fossil_CO2_kg"]["amount"] = "99.0"  # 1 broken obligation out of 4
        # Add 10 benign serial helper nodes to see if Obligation_Adm can be diluted like naive Node_Pass_Diag.
        prev = "r1"
        for i in range(10):
            hid = f"pad-{i}"
            bad["nodes"][hid] = {
                "role": "helper-pad",
                "serial_for": "finished-part",
                "unit": "kg",
                "basis": 1,
                "version": "1",
                "evidence": ["ev-fin"],
                "inputs": {prev: {"amount": "1.0", "unit": "kg"}},
                "inventory": {"fossil_CO2_kg": {"amount": "0", "unit": "kg"}},
            }
            prev = hid
        bad["nodes"]["f1"]["inputs"] = {prev: {"amount": "1.0", "unit": "kg"}}
        res = score_static_v3(contract, bad)
        self.assertFalse(res["admissible"])
        # Exact 1/4 obligations fail (0.75), NOT diluted to 13/14 (0.93)!
        self.assertEqual(res["Obligation_Adm"], 0.75)
        self.assertGreater(res["diagnostics"]["Node_Pass_Diag"], 0.90)
        self.assertGreater(res["Fault_Vector_6D"]["Basis_Unit"], 0)

    def test_extension_pass_architecture_neutral(self):
        contract, prior = make_cycle_contract_and_model()
        ext_contract = deepcopy(contract)
        ext_contract["roles"]["finished-part-ext"] = {
            "unit": "kg",
            "regime": "partial_or_service",
            "sources": ["ev-fin"],
            "inputs": {"recompounder": "1.5"},
            "inventory": {"fossil_CO2_kg": "0.5", "trace_zero_kg": "0"},
        }
        # Method B copies r1 into a fresh cloned node r_clone instead of binding exact ID 'r1': MUST pass Extension_Pass!
        copied = deepcopy(prior)
        copied["nodes"]["r_clone"] = deepcopy(prior["nodes"]["r1"])
        copied["nodes"]["r_clone"]["inputs"]["r_clone"] = copied["nodes"]["r_clone"]["inputs"].pop("r1")
        copied["nodes"]["ext1"] = {
            "role": "finished-part-ext",
            "unit": "kg",
            "basis": 1,
            "version": "1",
            "evidence": ["ev-fin"],
            "inputs": {"r_clone": {"amount": "1.5", "unit": "kg"}},
            "inventory": {"fossil_CO2_kg": {"amount": "0.5", "unit": "kg"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}},
        }
        copied["deliverables"]["finished-part-ext"] = "ext1"
        res_copy = score_extension_v3(ext_contract, prior, copied, costs=(1.0, 0.4), cold_cost=1.2)
        self.assertTrue(res_copy["Extension_Pass"], res_copy)
        self.assertEqual(res_copy["Stage1_NonRegression"], 1.0)
        self.assertAlmostEqual(res_copy["Cold_Start_Cost_Saving"], (1.2 - 0.4) / 1.2)
        # Identity reuse is reported diagnostically as 1.0 (since Stage-1 'r1' still intact), or 0.0 if Stage-1 re-keyed:
        rekeyed = deepcopy(copied)
        rekeyed["nodes"]["r1_alt"] = rekeyed["nodes"].pop("r1")
        rekeyed["nodes"]["r1_alt"]["inputs"]["r1_alt"] = rekeyed["nodes"]["r1_alt"]["inputs"].pop("r1")
        rekeyed["nodes"]["f1"]["inputs"]["r1_alt"] = rekeyed["nodes"]["f1"]["inputs"].pop("r1")
        rekeyed["nodes"]["h1"]["inputs"]["r1_alt"] = rekeyed["nodes"]["h1"]["inputs"].pop("r1")
        res_rekey = score_extension_v3(ext_contract, prior, rekeyed)
        self.assertTrue(res_rekey["Extension_Pass"], res_rekey)
        self.assertEqual(res_rekey["diagnostics"]["Identity_Reuse_Rate"], 0.0)

        # Method regresses Stage 1 -> Extension_Pass MUST fail!
        regressed = deepcopy(copied)
        regressed["nodes"]["f1"]["inventory"]["fossil_CO2_kg"]["amount"] = "9.9"
        res_bad = score_extension_v3(ext_contract, prior, regressed)
        self.assertFalse(res_bad["Extension_Pass"])
        self.assertLess(res_bad["Stage1_NonRegression"], 1.0)

    def test_maintenance_dual_version_addressability_without_supersedes(self):
        contract, prior = make_cycle_contract_and_model()
        # Snapshot-style versioning WITHOUT 'supersedes' key on r_v2: MUST pass Update_Recall, Pin_Preservation, Dual_Version_Addressability!
        snapshot_style = deepcopy(prior)
        snapshot_style["nodes"]["r_snapshot_2"] = {
            "role": "recompounder",
            "unit": "kg",
            "basis": 1,
            "version": "2",
            "evidence": ["ev-fin-v2"],
            "inputs": {"v1": {"amount": "0.2", "unit": "kg"}, "r_snapshot_2": {"amount": "0.8", "unit": "kg"}},
            "inventory": {"fossil_CO2_kg": {"amount": "0.3", "unit": "kg"}, "electricity_MJ": {"amount": "1.0", "unit": "MJ"}, "trace_zero_kg": {"amount": "0", "unit": "kg"}},
        }
        snapshot_style["nodes"]["f1"]["inputs"] = {"r_snapshot_2": {"amount": "1.0", "unit": "kg"}}
        res_ok = score_maintenance_v3(contract, prior, snapshot_style)
        self.assertEqual(res_ok["Update_Recall"], 1.0, res_ok)
        self.assertEqual(res_ok["Pin_Preservation"], 1.0, res_ok)
        self.assertEqual(res_ok["H_maint"], 1.0)
        self.assertTrue(res_ok["Exact_Scope_Update_Pass"])
        self.assertTrue(res_ok["Dual_Version_Addressability"])
        self.assertEqual(res_ok["diagnostics"]["Explicit_Successor_Lineage"], 0.0)

        # Blast radius (in-place overwrite polluting historical-part): Update=1.0, Pin=0.0 -> H_maint=0.0, Exact=False!
        blast = deepcopy(prior)
        blast["nodes"]["r1"]["evidence"] = ["ev-fin-v2"]
        blast["nodes"]["r1"]["inventory"]["fossil_CO2_kg"]["amount"] = "0.3"
        res_blast = score_maintenance_v3(contract, prior, blast)
        self.assertEqual(res_blast["Update_Recall"], 1.0)
        self.assertEqual(res_blast["Pin_Preservation"], 0.0)
        self.assertEqual(res_blast["H_maint"], 0.0)
        self.assertFalse(res_blast["Exact_Scope_Update_Pass"])
        self.assertGreater(res_blast["Max_Pinned_RE"], 0.1)

        # Lazy no-op (doing nothing): Update=0.0, Pin=1.0 -> H_maint=0.0, Exact=False!
        res_lazy = score_maintenance_v3(contract, prior, deepcopy(prior))
        self.assertEqual(res_lazy["Update_Recall"], 0.0)
        self.assertEqual(res_lazy["Pin_Preservation"], 1.0)
        self.assertEqual(res_lazy["H_maint"], 0.0)
        self.assertFalse(res_lazy["Exact_Scope_Update_Pass"])

    def test_network_b_and_production_kpis(self):
        contract, model = make_cycle_contract_and_model()
        # Cancelling Network B: finished-part adds +0.2, while r1 subtracts -0.04 (*5 = -0.2) -> root exact, local broken!
        net_b = deepcopy(model)
        net_b["nodes"]["r1"]["inventory"]["fossil_CO2_kg"]["amount"] = "0.06"
        net_b["nodes"]["f1"]["inventory"]["fossil_CO2_kg"]["amount"] = "0.7"
        res_b = score_static_v3(contract, net_b)
        self.assertFalse(res_b["admissible"])
        self.assertEqual(res_b["Fault_Vector_6D"]["Cancelling_Error_NetB"], 1)

        kpis = compute_production_kpis([
            {"defined_deliverables": 2, "accepted_deliverables": 2, "first_pass_accepted": True, "cost_usd": 0.5, "wall_time_seconds": 1800},
            {"defined_deliverables": 2, "accepted_deliverables": 0, "first_pass_accepted": False, "cost_usd": 0.5, "wall_time_seconds": 1800},
        ])
        self.assertEqual(kpis["accepted_deliverables"], 2)
        self.assertEqual(kpis["Qualified_Throughput_Per_Hour"], 2.0)
        self.assertEqual(kpis["Cost_Per_Qualified_Deliverable_USD"], 0.5)  # Includes failed run cost!

    def test_codex_evaluator_and_ledger_invariants(self):
        """Regression tests for P1-3, P1-4, P1-5, P1-13, P2-4, P3-1."""
        import json, tempfile
        from pathlib import Path
        from evaluate_capsule_v3 import read
        from native_bench.control_state import ControlLedger
        from native_bench import live_runner_v2 as v2

        root = Path(__file__).resolve().parent
        h1_contract = read(root / "capsules_v3_heldout/H1/private/v2_contract.json")
        h1_reuse = read(root / "capsules_v3_heldout/H1/private/reuse_reference.json")
        h1_build = read(root / "capsules_v3_heldout/H1/private/build_reference.json")

        # P1-3: empty Stage 1 prior is NOT Extension_Eligible (Extension_Pass=False, Cold_Recovery_Pass=True); empty after fails both
        r_empty_prior = score_extension_v3(h1_contract, {"nodes": {}, "deliverables": {}}, h1_reuse)
        r_empty_after = score_extension_v3(h1_contract, h1_build, {"nodes": {}, "deliverables": {}})
        self.assertFalse(r_empty_prior["Extension_Eligible"])
        self.assertFalse(r_empty_prior["Extension_Pass"])
        self.assertTrue(r_empty_prior["Cold_Recovery_Pass"])
        self.assertIsNone(r_empty_prior["Stage1_NonRegression"])
        self.assertFalse(r_empty_after["Extension_Pass"])
        self.assertFalse(r_empty_after["Cold_Recovery_Pass"])

        # P1-13 (boundary): undeclared resolved boundary fails Exact_Scope_Update_Pass
        h8 = root / "capsules_v3_heldout/H8"
        h8_contract = read(h8 / "private/v2_contract.json")
        h8_prior = read(h8 / "private/start_DB_Split.json")
        h8_upd = read(h8 / "private/updated_DB_Split.json")
        h8_bad_bnd = deepcopy(h8_upd)
        h8_bad_bnd.setdefault("boundaries", {})["invented-boundary"] = {"state": "resolved", "source": "frsus-2026-germany-rev"}
        m_bnd = score_maintenance_v3(h8_contract, h8_prior, h8_bad_bnd)
        self.assertFalse(m_bnd["Exact_Scope_Update_Pass"])
        self.assertEqual(m_bnd["Unexpected_Update_Boundary_Count"], 1)

        # P1-13 (channel key order invariance): reversing contract["channels"] order preserves exact elasticity & admissibility
        cyc_contract_orig, cyc_model = make_cycle_contract_and_model()
        cyc_contract = deepcopy(cyc_contract_orig)
        cyc_contract["channel_floors"] = {"fossil_CO2_kg": "1000", "trace_zero_kg": "0.01"}
        cyc_contract["cycle_policy"]["max_observable_elasticity"] = "3.8"
        res_c1 = score_static_v3(cyc_contract, cyc_model)
        rev_contract = deepcopy(cyc_contract)
        rev_contract["channels"] = dict(reversed(list(cyc_contract["channels"].items())))
        res_c2 = score_static_v3(rev_contract, cyc_model)
        self.assertAlmostEqual(res_c1["cycle"]["observable_elasticity"], res_c2["cycle"]["observable_elasticity"], places=10)
        self.assertEqual(res_c1["admissible"], res_c2["admissible"])

        # P3-1: unrelated zero-error demand does not trigger Network B cancellation on non-cancelling root error
        non_cancel = deepcopy(cyc_model)
        non_cancel["nodes"]["f1"]["inventory"]["fossil_CO2_kg"]["amount"] = "0.70"
        res_nc = score_static_v3(cyc_contract_orig, non_cancel)
        self.assertFalse(res_nc["demand_pass"]["root"])
        self.assertTrue(res_nc["demand_pass"]["hist"])
        self.assertEqual(res_nc["Fault_Vector_6D"]["Cancelling_Error_NetB"], 0)

        # P1-4 & P1-5: H7/H8 reuse route_groups preserve extension deliverables; H8 table1 has 0.210; no public starting_databases
        for hname, ext_role in (("H7", "electric-dryer-ext"), ("H8", "acetone-france-ext")):
            cdir = root / "capsules_v3_heldout" / hname
            self.assertFalse((cdir / "public_task/starting_databases").exists())
            rg = read(cdir / "public_task/inputs/reuse.json").get("route_groups", [])
            self.assertTrue(rg)
            reuse_ref = read(cdir / "private/reuse_reference.json")
            b_prior = read(cdir / "private/build_reference.json")
            kept_delivs = set()
            for grp in rg:
                frag = v2.assigned_fragment(deepcopy(reuse_ref), grp, b_prior)
                kept_delivs.update(frag.get("deliverables", {}).keys())
            self.assertIn(ext_role, kept_delivs)
            tb_uni = read(cdir / "track_b_starting/DB_Unified.json")
            self.assertEqual(set(tb_uni["nodes"]).intersection(set(reuse_ref["nodes"])), set())
        h8_t1 = json.loads((root / "capsules_v3_heldout/H8/public_task/evidence_public/frsus-2026-table1.json").read_text())
        self.assertEqual(h8_t1["steam_utility_reference"]["fossil_CO2_kg_per_kWh"], "0.210")

        # P1-4: H8 worker 2 support-role fragment without deliverables is retained (not discarded!) when matching route_groups[1]
        h8_dir = root / "capsules_v3_heldout/H8"
        h8_rg = read(h8_dir / "public_task/inputs/reuse.json")["route_groups"]
        h8_build = read(h8_dir / "private/build_reference.json")
        h8_reuse = read(h8_dir / "private/reuse_reference.json")
        w2_nodes = {k: v for k, v in h8_reuse["nodes"].items() if v.get("role") in set(h8_rg[1])}
        w2_frag = v2.assigned_fragment({"nodes": w2_nodes, "deliverables": {}}, h8_rg[1], h8_build)
        self.assertTrue(len(w2_frag["nodes"]) > 0)
        self.assertIn("elec-fr-pinned", w2_frag["nodes"])

        # P2-4: ControlLedger blocks cross-owner hijack, blocks post-commit mark_unknown & conflicting complete_readback, & replays request_id idempotently
        with tempfile.TemporaryDirectory() as td:
            ledger = ControlLedger(Path(td) / "ledger.sqlite")
            ledger.claim_shared_lease("grid", "lead", "1.0", {"k": 1})
            with self.assertRaises(PermissionError):
                ledger.claim_shared_lease("grid", "worker-1", "2.0", {"k": 1})
            op = ledger.begin_write("k1", "upsert", {"v": 1}, request_id="req-idem")
            rb = ledger.complete_readback(op["op_id"], {"v": 1})
            self.assertTrue(rb["matched"])
            with self.assertRaises(RuntimeError):
                ledger.mark_unknown(op["op_id"])
            with self.assertRaises(RuntimeError):
                ledger.complete_readback(op["op_id"], {"v": 999})
            self.assertEqual(ledger.pending_operations(), [])
            replay = ledger.begin_write("k1", "upsert", {"v": 1}, request_id="req-idem")
            self.assertTrue(replay["idempotent_replay"])
            self.assertEqual(replay["state"], "committed")


if __name__ == "__main__":
    unittest.main()
