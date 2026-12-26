import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "infra/bin"))
sys.path.insert(0, str(REPO_ROOT / "methods/tiangong-multiproduct/bin/_lib"))

import foreground_audit as fa


def _write_json(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _make_process(
    uid: str,
    ver: str,
    *,
    name: str = "Demo process",
    exchanges: list | None = None,
    has_dqi: bool = True,
) -> dict:
    review = (
        [
            {
                "@type": "Dependent internal review",
                "common:dataQualityIndicators": {
                    "common:dataQualityIndicator": [
                        {"@name": "Technological representativeness", "@value": "Good"},
                        {"@name": "Time representativeness", "@value": "Fair"},
                    ]
                },
            }
        ]
        if has_dqi
        else []
    )
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uid,
                    "name": {"baseName": [{"@xml:lang": "en", "#text": name}]},
                },
                "quantitativeReference": {"referenceToReferenceFlow": "0"},
            },
            "modellingAndValidation": {"validation": {"review": review}},
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": ver}
            },
            "exchanges": {"exchange": exchanges or []},
        }
    }


def _make_model_dir(
    model_dir: Path,
    *,
    proc_uid: str,
    proc_ver: str = "01.01.000",
    scores: list[float] | None = None,
    cutoffs: int = 0,
    no_factor_last: bool = False,
    unit: str = "kg",
    demand: float = 1.0,
    climate_version: str = "01.00.000",
    subcategory_first: bool = False,
) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    names = [
        ("6209b35f-9447-40b5-b68c-a1099e3674a0", "Climate change", "kg CO2 eq"),
        ("m-acid", "Acidification", "mol H+ eq"),
        ("m-htc", "Human toxicity: carcinogenic", "CTUh"),
        ("m-land", "Land use", "Pt"),
        ("m-res", "Resource use, minerals and metals", "kg Sb eq"),
        ("m-wat", "Water use", "m3 world eq"),
    ]
    vals = scores if scores is not None else [10.0, 0.2, 1e-6, 5.0, 1e-4, 2.0]
    if subcategory_first:
        names.insert(0, ("14af9ca7-aa1d-4832-b1d9-ab05a06dcb12", "", "kg CO2 eq"))
        vals = [1.0 / vals[0], *vals]
    method_axes = [
        {"id": mid, "version": climate_version if nm == "Climate change" else "01.00.000", "name": nm, "unit": u}
        for mid, nm, u in names
    ]
    c_mat = [[1.0] for _ in names]
    if no_factor_last:
        c_mat[-1] = [0.0]
        vals = list(vals)
        vals[-1] = 0.0
    prep = {
        "modelHash": "h1",
        "model": {
            "reference": {"instanceId": "1", "exchangeId": "0"},
            "instances": [
                {
                    "id": "1",
                    "process": {"id": proc_uid, "version": proc_ver},
                    "exchanges": [
                        {
                            "id": "0",
                            "flow": {"id": "f-out", "version": "01.01.000"},
                            "direction": "Output",
                            "unit": unit,
                            "amount": 1.0,
                        }
                    ],
                }
            ],
            "connections": [],
            "cutoffs": [{"port": {"instanceId": "1", "exchangeId": str(i + 1)}} for i in range(cutoffs)],
        },
        "numeric": {
            "a": [[0.0]],
            "b": [[1.0]],
            "c": c_mat,
            "views": [{"port": {"instanceId": "1", "exchangeId": "0"}}],
            "reference": {"unit": unit, "flow": {"id": "f-out", "version": "01.01.000"}},
            "inventoryAxes": [{"id": "co2"}],
            "methodAxes": method_axes,
            "y": [demand],
        },
    }
    prep_bytes = json.dumps(prep).encode("utf-8")
    (model_dir / "prepared.json").write_bytes(prep_bytes)
    _write_json(
        model_dir / "result.json",
        {
            "modelHash": "h1",
            "preparedArtifactSha256": hashlib.sha256(prep_bytes).hexdigest(),
            "completeLciaScores": True,
            "x": [1.0],
            "g": [1.0],
            "h": vals,
        },
    )
    _write_json(
        model_dir / "lcia_25.json",
        [dict(axis, amount=v) for axis, v in zip(method_axes, vals)],
    )


class TestObjectiveAudit(unittest.TestCase):
    def test_clean_package_has_zero_errors_and_zero_heuristic_noise(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            p1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            p2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
            _make_model_dir(pkg / "models/p1", proc_uid=p1, scores=[10.0, 0.2, 1e-6, 5.0, 1e-4, 2.0])
            _make_model_dir(pkg / "models/p2", proc_uid=p2, scores=[14.0, 0.5, 2.5e-6, 3.0, 4e-4, 1.5])
            # Even with complex water/mass exchanges (e.g. tap water -> demin water + brine), zero false alarms
            _write_json(
                pkg / "evidence/runs/main/work/processes/demin.json",
                _make_process(
                    p1,
                    "01.01.000",
                    name="Demineralized water supply",
                    has_dqi=True,
                    exchanges=[
                        {
                            "@dataSetInternalID": "0",
                            "exchangeDirection": "Output",
                            "meanAmount": "1000",
                            "resultingAmount": "1000",
                            "dataDerivationTypeStatus": "Calculated",
                            "dataSourceType": "Secondary",
                            "referenceToFlowDataSet": {
                                "@refObjectId": "f-demin",
                                "@version": "01.01.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Demineralized feedwater"}],
                            },
                        },
                        {
                            "@dataSetInternalID": "1",
                            "exchangeDirection": "Input",
                            "meanAmount": "1352",
                            "resultingAmount": "1352",
                            "dataDerivationTypeStatus": "Measured",
                            "dataSourceType": "Primary",
                            "referenceToFlowDataSet": {
                                "@refObjectId": "f-tap",
                                "@version": "01.01.000",
                                "common:shortDescription": [{"@xml:lang": "en", "#text": "Tap water"}],
                            },
                        },
                    ],
                ),
            )
            _write_json(
                pkg / "evidence/enterprise/evidence-registry.json",
                {"schema": "lca-evidence-registry/1", "sources": [{"id": "S1", "evidence_level": "E1"}]},
            )
            _write_json(
                pkg / "manifest.json",
                {
                    "schema": "lca-delivery-pkg/1",
                    "boundary": "cradle-to-gate",
                    "products": [{"id": "P1", "unit": "kg"}, {"id": "P2", "unit": "kg"}],
                    "models": [
                        {"case": "p1", "product": "P1", "directory": "models/p1", "role": "baseline", "stage": "plant", "scenario": "base"},
                        {"case": "p2", "product": "P2", "directory": "models/p2", "role": "baseline", "stage": "plant", "scenario": "base"},
                    ],
                    "declared_claims": [
                        {
                            "id": "C1",
                            "claim_text": "Verified clean delivery",
                            "products": ["P1", "P2"],
                            "evidence_refs": [
                                "evidence/enterprise/evidence-registry.json",
                                "https://example.org/spec.pdf",
                                "GB/T 24040",
                            ],
                        }
                    ],
                },
            )
            rep = fa.run_audit(package=pkg)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["errors"], [])
            self.assertEqual(rep["warnings"], [])
            self.assertEqual(rep["facts"]["products_modeled"], 2)
            self.assertEqual(rep["facts"]["authored_with_dqi"], 1)

    def test_detects_objective_conflicts_vectors_dqi_and_threshold_free_opposite_shifts(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            p1 = "11111111-1111-4111-8111-111111111111"
            p2 = "22222222-2222-4222-8222-222222222222"
            p3 = "33333333-3333-4333-8333-333333333333"
            # P1 == P2 (identical), P3 == 2.5 * P1 (exact linear scaling), P1 alt has small 1% GWP drop & 3% opposite shift
            base_vec = [10.0, 0.2, 1e-6, 5.0, 1e-4, 2.0]
            _make_model_dir(pkg / "models/p1_base", proc_uid=p1, scores=base_vec, cutoffs=2, no_factor_last=True)
            _make_model_dir(pkg / "models/p1_alt", proc_uid=p1, scores=[9.9, 0.206, 1e-6, 5.0, 1e-4, 0.0], cutoffs=2, no_factor_last=True)
            _make_model_dir(pkg / "models/p2_base", proc_uid=p2, scores=base_vec, cutoffs=1, no_factor_last=True)
            _make_model_dir(pkg / "models/p3_base", proc_uid=p3, scores=[v * 2.5 for v in base_vec], cutoffs=1, no_factor_last=True)

            # Same UUID@version with differing content + 0 DQI + Measured+Secondary enum contradiction
            bad_ex = [
                {
                    "@dataSetInternalID": "1",
                    "exchangeDirection": "Input",
                    "meanAmount": "1.0",
                    "resultingAmount": "1.0",
                    "dataDerivationTypeStatus": "Measured",
                    "dataSourceType": "Secondary",
                    "referenceToFlowDataSet": {"@refObjectId": "f1", "@version": "01.01.000"},
                }
            ]
            _write_json(pkg / "evidence/runs/a/proc.json", _make_process(p1, "01.01.000", name="V1", has_dqi=False, exchanges=bad_ex))
            _write_json(pkg / "evidence/runs/b/proc.json", _make_process(p1, "01.01.000", name="V2 conflict", has_dqi=False))
            _write_json(
                pkg / "manifest.json",
                {
                    "schema": "lca-delivery-pkg/1",
                    "products": [{"id": "P1"}, {"id": "P2"}, {"id": "P3"}, {"id": "P4"}],
                    "models": [
                        {"case": "p1_base", "product": "P1", "directory": "models/p1_base", "role": "baseline", "stage": "plant", "scenario": "base"},
                        {"case": "p1_alt", "product": "P1", "directory": "models/p1_alt", "role": "alternative", "stage": "plant", "scenario": "low_carbon"},
                        {"case": "p2_base", "product": "P2", "directory": "models/p2_base", "role": "baseline", "stage": "plant", "scenario": "base"},
                        {"case": "p3_base", "product": "P3", "directory": "models/p3_base", "role": "baseline", "stage": "plant", "scenario": "base"},
                    ],
                    "declared_claims": [
                        {
                            "id": "C1",
                            "claim_text": "Claim with forbidden and missing refs",
                            "products": ["P1"],
                            "evidence_refs": ["self_eval/draft.md", "evidence/missing.pdf"],
                        }
                    ],
                },
            )
            rep = fa.run_audit(package=pkg)
            self.assertFalse(rep["ok"])
            ecodes = {e["code"] for e in rep["errors"]}
            wcodes = {w["code"] for w in rep["warnings"]}
            self.assertEqual(ecodes, {"tidas_uuid_version_conflict", "claim_ref_forbidden", "claim_ref_missing"})
            self.assertEqual(
                wcodes,
                {
                    "zero_dqi_coverage",
                    "measured_secondary_conflict",
                    "identical_product_vectors",
                    "exact_linear_scaling",
                    "scenario_opposite_axis_changes",
                },
            )
            self.assertEqual(rep["facts"]["products_undelivered"], ["P4"])
            self.assertEqual(rep["facts"]["cutoffs_range"], [1, 2])
            self.assertEqual(rep["facts"]["zero_axes"].get("Water use"), ["no_factor"])
            self.assertEqual(rep["facts"]["scenario_opposite_axis_changes"][0]["climate_delta_pct"], -1.0)
            self.assertEqual(rep["facts"]["scenario_opposite_axis_changes"][0]["opposite_axes"][0]["delta_pct"], 3.0)

            facts_out = Path(td) / "self_eval/facts.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = fa.main(["--package", str(pkg), "--facts-out", str(facts_out), "--markdown", "--strict"])
            self.assertEqual(rc, 1)
            self.assertIn("Observations", buf.getvalue())
            self.assertTrue(facts_out.is_file())
            self.assertEqual(facts_out.stat().st_mode & 0o777, 0o600)

    @patch.object(fa, "_resolve_method_names_best_effort", return_value={})
    def test_offline_climate_identity_and_comparable_scenarios(self, _names):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            base = dict(product="P", stage="plant", role="baseline", directory="base", scenario="base")
            alt = dict(base, role="alternative", directory="alt", scenario="alt")
            _make_model_dir(pkg / "base", proc_uid="p", subcategory_first=True)

            def audit(rows):
                _write_json(pkg / "manifest.json", {"models": rows, "products": [{"id": "P"}]})
                report = fa.run_audit(package=pkg)
                self.assertTrue(report["ok"], report["errors"])
                return report["facts"]

            def write_alt(**kwargs):
                _make_model_dir(pkg / "alt", proc_uid="q", scores=[9, .3, 1e-6, 5, 1e-4, 2],
                                subcategory_first=True, **kwargs)

            write_alt()
            result = audit([alt, base])
            self.assertEqual(result["scenario_pairs_compared"], 1)
            self.assertEqual(result["scenario_opposite_axis_changes"][0]["climate_delta_pct"], -10)
            self.assertEqual(audit([base, dict(alt, role="component")])["scenario_pairs_compared"], 0)
            for rows, reason in [
                ([dict(base, role="proxy"), alt], "no_baseline"),
                ([dict(base, role=""), alt], "no_baseline"),
                ([base, dict(alt, stage="intermediate")], "incompatible_basis"),
                ([base, dict(alt, stage="")], "incomplete_basis"),
            ]:
                self.assertEqual(audit(rows)["scenarios_skipped"], {reason: ["alt"]})
            _make_model_dir(pkg / "second", proc_uid="r", subcategory_first=True)
            self.assertEqual(audit([base, alt, dict(base, directory="second")])["scenarios_skipped"],
                             {"ambiguous_baseline": ["alt"]})
            for change in ({"unit": "t"}, {"demand": 1000}):
                write_alt(**change)
                self.assertEqual(audit([base, alt])["scenarios_skipped"], {"incompatible_basis": ["alt"]})
            write_alt(climate_version="02.00.000")
            self.assertEqual(audit([base, alt])["scenarios_skipped"], {"unverified_climate_total": ["alt"]})
            _make_model_dir(pkg / "base", proc_uid="p", subcategory_first=True, climate_version="02.00.000")
            self.assertEqual(audit([base, alt])["scenarios_skipped"], {"unverified_climate_total": ["alt"]})

    def test_declared_missing_case_not_masked_by_same_product_or_auxiliary(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ("base", "alt", "aux"):
                _make_model_dir(root / name, proc_uid=name)
            (root / "base/result.json").unlink()
            products = [{"id": "P"}, {"id": "unmodeled"}]
            models = [dict(directory="base", product="P", role="baseline"),
                      dict(directory="alt", product="P", role="alternative"),
                      dict(directory="aux", product="AUX", role="component")]
            _write_json(root / "manifest.json", dict(products=products, models=models))
            plan = _write_json(root / "plan.json", dict(products=products, expected_models=models))
            for args, scope in [(["--package", str(root)], "manifest.products"),
                                (["--root", str(root), "--plan", str(plan)], "plan.products")]:
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(fa.main([*args, "--strict"]), 1)
                report = json.loads(out.getvalue())
                self.assertFalse(report["ok"])
                self.assertEqual(len(report["errors"]), 1)
                self.assertIn("result.json", report["errors"][0]["detail"])
                facts = report["facts"]
                self.assertEqual((facts["models_count"], facts["models_declared"]), (2, 3))
                self.assertEqual(facts["products_scope"], scope)
                self.assertEqual(facts["products_modeled"], 1)
                self.assertEqual(facts["products_outside_scope"], ["AUX"])
                self.assertEqual(facts["products_undelivered"], ["unmodeled"])
                self.assertIn(scope, fa._render_markdown(report))
            _write_json(plan, dict(products=products, expected_models=[]))
            self.assertTrue(fa.run_audit(root=root, plan_path=plan)["ok"])

    def test_near_scaling_and_different_method_versions_are_not_exact(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            _make_model_dir(pkg / "a", proc_uid="a")
            models = [dict(directory=x, product=x, role="baseline", stage="plant") for x in ("a", "b")]
            _write_json(pkg / "manifest.json", dict(models=models))
            for change in ({"scores": [10, .20001, 1e-6, 5, 1e-4, 2]}, {"climate_version": "02.00.000"}):
                _make_model_dir(pkg / "b", proc_uid="b", **change)
                report = fa.run_audit(package=pkg)
                self.assertTrue(report["ok"])
                self.assertFalse(report["facts"]["identical_product_vectors"])
                self.assertFalse(report["facts"]["exact_linear_scaling"])
            # 1e-15 floating-point roundoff must classify as identical, not linear scaling with ratio 1
            _make_model_dir(pkg / "b", proc_uid="b", scores=[10.0 + 1e-14, 0.2, 1e-6, 5.0, 1e-4, 2.0])
            rep_fp = fa.run_audit(package=pkg)
            self.assertTrue(rep_fp["ok"])
            self.assertEqual(rep_fp["facts"]["identical_product_vectors"], ["a == b"])
            self.assertEqual(rep_fp["facts"]["exact_linear_scaling"], [])

    def test_workspace_mode_and_safety_guards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "firm"
            p1 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
            _make_model_dir(proj / "runs/t1/work/m1", proc_uid=p1)
            _write_json(proj / "runs/t1/refs/p1.json", _make_process(p1, "01.01.000", has_dqi=True))
            plan = _write_json(
                proj / "plan.json",
                {
                    "products": [{"id": "P1", "unit": "kg"}],
                    "tasks": {"t1": {"role": "active", "label": "s0"}},
                    "expected_models": [{"directory": "runs/t1/work/m1", "product": "P1", "role": "baseline", "stage": "plant", "scenario": "base"}],
                    "supplements": ["summary.md"],
                    "declared_claims": [
                        {
                            "id": "C1",
                            "claim_text": "Valid workspace refs",
                            "products": ["P1"],
                            "evidence_refs": ["runs/t1/refs/p1.json", "notes/supplements/summary.md", "runs/t1/work/m1"],
                        }
                    ],
                },
            )
            rep = fa.run_audit(root=proj, plan_path=plan)
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(rep["warnings"], [])

            # Symlinked --facts-out target AND intermediate symlink ancestor both rejected cleanly
            outside_dir = root / "outside_dir"
            (outside_dir / "sub").mkdir(parents=True)
            outside = outside_dir / "outside.json"
            outside.write_text("{}", encoding="utf-8")
            link = root / "facts-link.json"
            link.symlink_to(outside)
            dir_link = root / "linked_out"
            dir_link.symlink_to(outside_dir)
            for bad_out in (link, dir_link / "sub/facts.json"):
                err = io.StringIO()
                with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                    fa.main(["--root", str(proj), "--plan", str(plan), "--facts-out", str(bad_out)])
                self.assertEqual(cm.exception.code, 2)

            # Nonexistent file under a valid model dir must NOT be masked as valid
            bad_plan = _write_json(
                proj / "bad_plan.json",
                {
                    "products": [{"id": "P1", "unit": "kg"}],
                    "tasks": {"t1": {"role": "active", "label": "s0"}},
                    "expected_models": [{"directory": "runs/t1/work/m1", "product": "P1", "role": "baseline", "stage": "plant", "scenario": "base"}],
                    "declared_claims": [
                        {"id": "C_BAD", "claim_text": "ghost file", "products": ["P1"], "evidence_refs": ["runs/t1/work/m1/ghost.pdf"]}
                    ],
                },
            )
            bad_rep = fa.run_audit(root=proj, plan_path=bad_plan)
            self.assertFalse(bad_rep["ok"])
            self.assertEqual({e["code"] for e in bad_rep["errors"]}, {"claim_ref_missing"})

            # Intermediate symlink on enterprise/ directory rejected during registry discovery
            (proj / "enterprise").symlink_to(outside_dir)
            with self.assertRaisesRegex(ValueError, "Symlink rejected"):
                fa.run_audit(root=proj, plan_path=plan)

    def test_asymmetric_zero_axis_not_flagged_as_identical_or_linear(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "pkg"
            p1 = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
            p2 = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
            # Identical on first 5 axes, but 6th axis is 0.0 vs 100.0 -> must NOT be flagged identical/linear
            _make_model_dir(pkg / "models/p1", proc_uid=p1, scores=[10.0, 0.2, 1e-6, 5.0, 1e-4, 0.0])
            _make_model_dir(pkg / "models/p2", proc_uid=p2, scores=[10.0, 0.2, 1e-6, 5.0, 1e-4, 100.0])
            _write_json(
                pkg / "manifest.json",
                {
                    "schema": "lca-delivery-pkg/1",
                    "products": [{"id": "P1"}, {"id": "P2"}],
                    "models": [
                        {"case": "p1", "product": "P1", "directory": "models/p1", "role": "baseline", "stage": "plant", "scenario": "base"},
                        {"case": "p2", "product": "P2", "directory": "models/p2", "role": "baseline", "stage": "plant", "scenario": "base"},
                    ],
                    "declared_claims": [],
                },
            )
            rep = fa.run_audit(package=pkg)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["facts"]["identical_product_vectors"], [])
            self.assertEqual(rep["facts"]["exact_linear_scaling"], [])


if __name__ == "__main__":
    unittest.main()
