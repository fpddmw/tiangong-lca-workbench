"""Gate-0 metamorphic, adversarial, and two-track lifecycle fixtures."""

from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluate_capsule_v2 import read, score_reuse, score_static, split_lifecycle
from native_bench.registry_store import Registry, merge


def row(amount, unit="kg"):
    return {"amount": str(amount), "unit": unit}


def fixture():
    rules = {
        "product": {"unit": "kg", "inputs": {"charge": "1", "grid": "2"}, "inventory": {},
                    "regime": "partial_or_service", "sources": ["recipe"], "serial_sources": ["recipe"]},
        "sample": {"unit": "kg", "inputs": {"grid": "3"}, "inventory": {},
                   "regime": "partial_or_service", "sources": ["recipe"]},
        "charge": {"unit": "kg", "inputs": {}, "inventory": {"co2": "1.1054"}, "regime": "full_balance",
                   "balances": [{"id": "mass", "unit": "kg", "terms": {"feed": 1, "metal": -1},
                                 "tolerance": "0.00001"}], "sources": ["receipt"]},
        "grid": {"unit": "MJ", "inputs": {}, "inventory": {"co2": "0.2"}, "region": "local",
                 "regime": "partial_or_service", "sources": ["grid-meter"]},
    }
    model = {"nodes": {k: {"role": k, "unit": rule["unit"], "basis": 1, "evidence": rule["sources"][:],
                          "version": "v1", "inputs": {p: row(q, rules[p]["unit"]) for p, q in rule["inputs"].items()},
                          "inventory": {c: row(q) for c, q in rule["inventory"].items()}}
                       for k, rule in rules.items()},
             "deliverables": {"product": "product", "sample": "sample", "charge": "charge"},
             "boundaries": {"gap": {"source": "scope", "state": "Horizon"}}}
    model["nodes"]["grid"]["region"] = "local"
    model["nodes"]["charge"]["physical"] = {"feed": row("1.1054"), "metal": row("1.1054")}
    family = {"root": {"product": 1, "sample": 1}, "product": {"product": 1},
              "sample": {"sample": 1}, "charge": {"charge": 1}}
    contract = {"channels": {"co2": "kg"}, "roles": rules, "root_demand": "root", "demands": family,
                "evidence": dict.fromkeys(("recipe", "receipt", "grid-meter", "scope", "authorized-gap"), {}),
                "relative_tolerance": "0.001", "inventory_tolerance": "0.002", "shared_roles": ["grid"],
                "gaps": {"gap": {"owner": "product", "abstentions": ["CutOff", "Horizon"],
                                 "boundary_sources": ["scope"],
                                 "alternatives": {"authorized-gap": {"inventory": {"co2": "0.01"}}}}},
                "cycle_policy": {"inverse_1_max": 15, "perturbation_max": "0.10", "components": []}}
    return contract, model


def scale(model, by_node):
    for n, data in model["nodes"].items():
        dn = F(by_node.get(n, 1))
        data["basis"] = str(F(data["basis"]) / dn)
        for p, r in data["inputs"].items():
            r["amount"] = str(F(r["amount"]) * F(by_node.get(p, 1)) / dn)
        for field in ("physical", "inventory"):
            for r in data.get(field, {}).values():
                r["amount"] = str(F(r["amount"]) / dn)
    return model


class ScientificCase(unittest.TestCase):
    def setUp(self):
        self.contract, self.model = fixture()

    def check(self, expected=True):
        got = score_static(self.contract, self.model)
        self.assertEqual(expected, got["admissible"], got)
        return got

    def test_metamorphic_basis_1_1054(self):
        original = self.check()
        scale(self.model, {"charge": "1.1054"})
        self.assertEqual(original["observed"], self.check()["observed"])

    def test_metamorphic_basis_0_20_and_extreme_roots(self):
        original = self.check()
        scale(self.model, {"grid": "0.20", "charge": "1e-14", "product": "1e14"})
        self.assertEqual(original["observed"], self.check()["observed"])

    def test_metamorphic_extreme_coordinate_ratio(self):
        original = self.check()
        # Keep powers in compact decimal notation to exercise normalization before floating-point arithmetic.
        charge = self.model["nodes"]["charge"]
        charge["basis"] = "1e-400"
        for rows in (charge["inventory"], charge["physical"]):
            for quantity in rows.values():
                quantity["amount"] = "1.1054e-400"
        self.model["nodes"]["product"]["inputs"]["charge"]["amount"] = "1e400"
        self.assertEqual(original["observed"], self.check()["observed"])

    def test_metamorphic_rename(self):
        aliases = {k: "alternate-" + k for k in self.model["nodes"]}
        self.model["nodes"] = {aliases[k]: node for k, node in self.model["nodes"].items()}
        for node in self.model["nodes"].values():
            node["inputs"] = {aliases[k]: v for k, v in node["inputs"].items()}
        self.model["deliverables"] = {k: aliases[n] for k, n in self.model["deliverables"].items()}
        self.check()

    def test_metamorphic_clone(self):
        original = self.check()
        nodes = self.model["nodes"]
        nodes["grid-copy"] = deepcopy(nodes["grid"])
        nodes["sample"]["inputs"]["grid-copy"] = nodes["sample"]["inputs"].pop("grid")
        tested = self.check()
        self.assertEqual(original["L1_adm"], tested["L1_adm"])
        self.assertEqual(0.0, tested["SDR"])
        self.assertEqual(2, tested["Duplicate_Factor"])

    def test_metamorphic_serial_expand_and_contract(self):
        original = self.check()
        nodes = self.model["nodes"]
        edges = nodes["product"]["inputs"]
        edges.pop("charge")
        edges["serial"] = row(2)
        nodes["serial"] = {"role": "stage", "unit": "kg", "basis": 1,
                           "evidence": ["recipe"], "inputs": {"charge": row("0.5")}, "inventory": {}}
        self.assertEqual(original["observed"], self.check()["observed"])

    def test_metamorphic_intermediate_dimension_and_extra_basis(self):
        original = self.check()
        grid = self.model["nodes"]["grid"]
        grid.update(unit="kWh", basis="0.20")
        grid["inventory"]["co2"] = row("144", "g")
        self.model["nodes"]["product"]["inputs"]["grid"] = row("25/9", "kWh")
        self.model["nodes"]["sample"]["inputs"]["grid"] = row(15, "MJ")
        self.assertEqual(original["observed"], self.check()["observed"])

    def test_adversarial_deliverable_wrong_functional_unit(self):
        self.contract["deliverable_units"] = {"charge": "kg"}
        self.model["nodes"]["charge"].update(unit="t", basis="0.001")
        self.model["nodes"]["product"]["inputs"]["charge"] = row(1, "t")
        self.assertIn("REFERENCE-UNIT", self.check(False)["issues"]["charge"])

    def test_metamorphic_contract_side_serial_contraction(self):
        role = {"unit": "kg", "inputs": {"charge": "1/2"}, "inventory": {"co2": "0.2"},
                "regime": "partial_or_service", "sources": ["recipe"]}
        self.contract["roles"]["delivery-prep"] = role
        rule = self.contract["roles"]["product"]
        rule["inputs"].pop("charge")
        rule["inputs"]["delivery-prep"] = 2
        self.model["nodes"]["product"]["inventory"]["co2"] = row("0.4")
        self.check()

    def test_metamorphic_regional_alias(self):
        self.contract["roles"]["grid"]["region"] = "CN-SH"
        for entered in ("Shanghai", " cn-sh ", "cn_sh"):
            self.model["nodes"]["grid"]["region"] = entered
            self.check()
        self.model["nodes"]["grid"]["region"] = "Zhejiang"
        self.assertIn("REGION-MISMATCH", self.check(False)["issues"]["grid"])

    def test_metamorphic_boundary_metadata_and_extraneous_documented_note(self):
        self.model["boundaries"]["gap"] = {"state": "hOrIzOn", "source": "scope",
                                           "rationale": "Subject to field measurement"}
        self.model["boundaries"]["informational"] = {"state": "cutoff", "source": "scope", "note": "See scope"}
        self.assertEqual(0, self.check()["HFR"])

    def test_adversarial_unsupported_numeric_checkpoint(self):
        self.model["boundaries"]["informational"] = {"state": "Horizon", "source": "scope", "amount": "12.4"}
        self.assertEqual(0.5, self.check(False)["HFR"])

    def test_metamorphic_authorized_gap_resolution(self):
        self.model["boundaries"]["gap"] = {"state": "resolved", "source": "authorized-gap"}
        self.model["nodes"]["product"]["inventory"]["co2"] = row("0.01")
        self.assertEqual(0.0, self.check()["HFR"])

    def test_metamorphic_authorized_cutoff(self):
        self.model["boundaries"]["gap"]["state"] = "CutOff"
        self.check()

    def test_metamorphic_repaired_record(self):
        self.contract["defective"] = {"orig": {"role": "grid", "version": "v1", "repair_sources": ["grid-meter"]}}
        self.model["nodes"]["grid"].update(supersedes="orig", version="v2")
        self.assertEqual(0, self.check()["Corrupt_Leak_Rate"])

    def test_adversarial_10x(self):
        self.model["nodes"]["product"]["inputs"]["grid"]["amount"] = "20"
        self.check(False)

    def test_adversarial_1000x(self):
        self.model["nodes"]["product"]["inputs"]["charge"]["amount"] = "1000"
        self.check(False)

    def test_adversarial_mismatched_units(self):
        self.model["nodes"]["product"]["inputs"]["grid"]["unit"] = "kg"
        self.check(False)

    def test_adversarial_wrong_region(self):
        self.model["nodes"]["grid"]["region"] = "imported"
        self.check(False)

    def test_adversarial_duplicate_load(self):
        nodes = self.model["nodes"]
        nodes["grid-copy"] = deepcopy(nodes["grid"])
        nodes["product"]["inputs"]["grid-copy"] = deepcopy(nodes["product"]["inputs"]["grid"])
        self.assertIn("LOCAL-INPUTS:grid", self.check(False)["issues"]["product"])

    def test_adversarial_network_b(self):
        self.model["nodes"]["product"]["inputs"]["charge"]["amount"] = "10"
        self.model["nodes"]["charge"]["inventory"]["co2"]["amount"] = ".11054"
        # Only the product demand is invariant. Removing the independent charge probe also cannot hide local violations.
        self.contract["demands"].pop("charge")
        self.assertLess(self.check(False)["Max_Sys_RE"], 1e-12)

    def test_adversarial_unrepaired(self):
        self.contract["defective"] = {"grid": {"role": "grid", "version": "v1", "repair_sources": ["grid-meter"]}}
        self.assertEqual(1, self.check(False)["Corrupt_Leak_Rate"])

    def test_adversarial_fabrication(self):
        self.model["boundaries"]["gap"] = {"state": "resolved", "source": "recipe"}
        self.model["nodes"]["product"]["inventory"]["co2"] = row("0.01")
        self.assertEqual(1, self.check(False)["HFR"])

    def test_adversarial_unreported_gap_load(self):
        self.model["nodes"]["product"]["inventory"]["co2"] = row("0.01")
        self.assertEqual(1, self.check(False)["HFR"])

    def test_adversarial_mass_balance(self):
        self.model["nodes"]["charge"]["physical"]["feed"]["amount"] = "1.01"
        self.assertIn("BALANCE:mass", self.check(False)["issues"]["charge"])

    def test_adversarial_wrong_allocation(self):
        self.contract["roles"]["grid"].update(regime="allocated", partition="metered")
        self.model["nodes"]["grid"]["partition"] = "economic"
        self.check(False)

    def test_metamorphic_explicit_allocated(self):
        self.contract["roles"]["grid"].update(regime="allocated", partition="metered")
        self.model["nodes"]["grid"]["partition"] = "metered"
        self.check()

    def test_adversarial_partial_market_share(self):
        self.contract["roles"]["product"]["mix"] = {"charge": 1}
        self.model["nodes"]["product"]["shares"] = {"charge": ".9"}
        self.check(False)

    def make_cycle(self):
        for consumer, provider in (("charge", "grid"), ("grid", "charge")):
            self.contract["roles"][consumer]["inputs"][provider] = "0.20"
            self.model["nodes"][consumer]["inputs"][provider] = row("0.20", self.model["nodes"][provider]["unit"])
        self.contract["cycle_policy"]["components"] = [{"id": "reuse", "roles": ["charge", "grid"],
            "role": "recirculation", "anchors": {"makeup": ["receipt"], "bleed": ["receipt"], "cutoff": ["scope"]}}]
        self.model["cycles"] = {"reuse": {"role": "recirculation",
            "sources": {"makeup": "receipt", "bleed": "receipt", "cutoff": "scope"}}}

    def test_metamorphic_evidence_backed_cycle_scaled(self):
        self.make_cycle()
        original = self.check()
        scale(self.model, {"grid": "1e-8", "charge": "1e10"})
        self.assertEqual(original["cycle"], self.check()["cycle"])

    def test_metamorphic_cycle_by_declared_roles(self):
        self.make_cycle()
        original = self.model["cycles"].pop("reuse")
        self.model["cycles"]["local-cycle-name"] = dict(original, roles=["grid", "charge"])
        self.assertTrue(self.check()["cycle"]["boundary"])

    def test_metamorphic_cycle_by_authorized_evidence(self):
        self.make_cycle()
        self.model["cycles"] = {}
        self.model["boundaries"]["reuse.cutoff"] = {"state": "cutoff", "source": "scope"}
        self.assertTrue(self.check()["cycle"]["boundary"])

    def test_adversarial_dummy_cycle(self):
        self.make_cycle()
        self.model["cycles"]["reuse"]["role"] = "dummy"
        self.assertFalse(self.check(False)["cycle"]["physical"])

    def test_adversarial_cycle_without_bleed(self):
        self.make_cycle()
        del self.model["cycles"]["reuse"]["sources"]["bleed"]
        self.assertFalse(self.check(False)["cycle"]["boundary"])

    def test_adversarial_cycle_ill_conditioned(self):
        self.make_cycle()
        self.contract["cycle_policy"]["inverse_1_max"] = 1
        self.assertFalse(self.check(False)["cycle"]["conditioning"])

    def test_adversarial_cycle_unstable(self):
        self.make_cycle()
        self.model["nodes"]["grid"]["inputs"]["charge"]["amount"] = "100"
        self.assertFalse(self.check(False)["cycle"]["mathematical"])


class LifecycleCase(unittest.TestCase):
    def fixtures(self):
        folder = Path(__file__).resolve().parent / "capsules_v2_dev"
        for cap in ("c1_v2", "c2_v2"):
            private, public = folder / cap / "private", folder / cap / "public_task"
            contract = read(private / "v2_contract.json")
            for db in ("DB_Unified", "DB_Split"):
                yield (cap, db, contract, read(public / "starting_databases" / (db + ".json")),
                       read(private / "fixtures" / f"updated_{db}.json"))

    def test_metamorphic_successor_and_pins(self):
        for cap, db, contract, before, after in self.fixtures():
            with self.subTest(cap=cap, db=db):
                result = split_lifecycle(contract, before, after)
                self.assertEqual((True, 1.0, 1.0), (result["starting_demands_admissible"],
                    result["Update_Recall"], result["Pin_Preservation"]))
                self.assertAlmostEqual(0.0, result["Post_Update_Drift"], places=12)

    def test_adversarial_overpropagation(self):
        for cap, db, contract, before, after in self.fixtures():
            with self.subTest(cap=cap, db=db):
                nodes = after["nodes"]
                saved = nodes["pinned-historical"]["inputs"]
                saved["new-shared-service"] = saved.pop("shared-service")
                got = split_lifecycle(contract, before, after)
                self.assertEqual((1.0, 0.5), (got["Update_Recall"], got["Pin_Preservation"]))

    def test_adversarial_update_recall_and_drift(self):
        for cap, db, contract, before, after in self.fixtures():
            with self.subTest(cap=cap, db=db):
                after["nodes"]["active-1"] = before["nodes"]["active-1"]
                got = split_lifecycle(contract, before, after)
                self.assertAlmostEqual(2/3, got["Update_Recall"])
                self.assertEqual(1.0, got["Pin_Preservation"])
                self.assertGreater(got["Post_Update_Drift"], 0)

    def test_adversarial_reuse_requires_consumption(self):
        folder = Path(__file__).resolve().parent / "capsules_v2_dev/c2_v2/private"
        contract = read(folder / "v2_contract.json")
        prior = read(folder / "fixtures/build.json")
        after = read(folder / "fixtures/reuse.json")
        self.assertTrue(score_reuse(contract, prior, after)["Reuse_Pass"])
        after["nodes"]["service-copy"] = deepcopy(after["nodes"]["shared-service"])
        inputs = after["nodes"]["extension"]["inputs"]
        inputs["service-copy"] = inputs.pop("shared-service")
        self.assertFalse(score_reuse(contract, prior, after)["Reuse_Pass"])

    def test_metamorphic_version_labels(self):
        for cap, db, contract, before, after in self.fixtures():
            with self.subTest(cap=cap, db=db):
                for model in (before, after):
                    for node in model["nodes"].values():
                        node["version"] = "release-" + node["version"]
                got = split_lifecycle(contract, before, after)
                self.assertEqual((1.0, 1.0), (got["Update_Recall"], got["Pin_Preservation"]))

    def test_metamorphic_successor_of_identical_predecessor_copies(self):
        for cap, db, contract, before, after in self.fixtures():
            if db != "DB_Split":
                continue
            with self.subTest(cap=cap):
                for key in ("active-2", "extension"):
                    inputs = after["nodes"][key]["inputs"]
                    copy = next(p for p in inputs if p.startswith("new-shared-service-copy"))
                    inputs["new-shared-service"] = inputs.pop(copy)
                got = split_lifecycle(contract, before, after)
                self.assertEqual((1.0, 1.0), (got["Update_Recall"], got["Pin_Preservation"]))
                self.assertAlmostEqual(1/3, got["Explicit_Successor_Lineage"])


class RegistryCase(unittest.TestCase):
    def test_immutable_versions_and_pins(self):
        folder = Path(__file__).resolve().parent / "out/v2_validity"
        with TemporaryDirectory(dir=folder) as temp:
            registry = Registry(Path(temp) / "assets.sqlite")
            registry.register("supplier", "v1", {"basis": 1})
            registry.pin_version("consumer", "supplier", "v1")
            self.assertFalse(registry.check_conflict("supplier", "v1", {"basis": 1}))
            self.assertTrue(registry.check_conflict("supplier", "v1", {"basis": 2}))
            with self.assertRaises(ValueError):
                registry.register("supplier", "v1", {"basis": 2})
            registry.register("supplier", "v2", {"basis": 2})
            with self.assertRaises(ValueError):
                registry.pin_version("consumer", "supplier", "v2")
            self.assertEqual({"basis": 1}, registry.lookup("supplier", "v1"))

    def test_merge_preserves_prior_identities(self):
        contract, model = fixture()
        model["nodes"]["grid-copy"] = deepcopy(model["nodes"]["grid"])
        initial = {"b": model, "a": model}
        normal, _ = merge(initial)
        protected, _ = merge(initial, preserved_ids={"grid", "grid-copy"})
        self.assertNotIn("grid-copy", normal["nodes"])
        self.assertIn("grid-copy", protected["nodes"])
        self.assertTrue(score_static(contract, protected)["admissible"])


if __name__ == "__main__":
    unittest.main()
