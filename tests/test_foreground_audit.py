"""Unit tests for M1 self-contained read-only foreground & release audit."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
M1_LIB = REPO_ROOT / "methods/tiangong-multiproduct/bin/_lib"
INFRA_BIN = REPO_ROOT / "infra/bin"
for p in (str(M1_LIB), str(INFRA_BIN)):
    if p not in sys.path:
        sys.path.insert(0, p)

import foreground_audit as fa  # noqa: E402


def _make_flow(uid: str, ver: str, fp_uuid: str, fp_desc: str) -> dict:
    return {
        "flowDataSet": {
            "flowInformation": {
                "dataSetInformation": {"common:UUID": uid},
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": ver}
            },
            "flowProperties": {
                "flowProperty": [
                    {
                        "@dataSetInternalID": "0",
                        "meanValue": "1.0",
                        "referenceToFlowPropertyDataSet": {
                            "@refObjectId": fp_uuid,
                            "@version": "03.00.003",
                            "common:shortDescription": {"@xml:lang": "en", "#text": fp_desc},
                        },
                    }
                ]
            },
        }
    }


def _make_process(
    uid: str,
    ver: str,
    name: str,
    exchanges: list[dict],
    *,
    with_dqi: bool = True,
    general_comment: str = "",
) -> dict:
    review: dict = {"@type": "Not reviewed"}
    if with_dqi:
        review["common:dataQualityIndicators"] = {
            "common:dataQualityIndicator": [
                {"@name": "Technological representativeness", "@value": "Good"},
                {"@name": "Time representativeness", "@value": "Fair"},
            ]
        }
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uid,
                    "name": {"baseName": [{"@xml:lang": "en", "#text": name}]},
                    "common:generalComment": [{"@xml:lang": "en", "#text": general_comment}],
                },
                "quantitativeReference": {"referenceToReferenceFlow": "1"},
            },
            "modellingAndValidation": {"validation": {"review": review}},
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": ver}
            },
            "exchanges": {"exchange": exchanges},
        }
    }


def _write_model(
    mdir: Path,
    *,
    proc_uid: str,
    proc_ver: str,
    ref_unit: str,
    scores: list[tuple[str, str, str, float]],
    cutoffs: int = 0,
    with_transport: bool = True,
) -> None:
    mdir.mkdir(parents=True, exist_ok=True)
    ref_flow = {"id": "aaaa0000-0000-4000-8000-000000000001", "version": "01.01.000"}
    port = {"instanceId": "1", "exchangeId": "1"}
    exchanges = [{"id": "1", "unit": ref_unit, "flow": ref_flow, "direction": "Output", "amount": 1.0}]
    if with_transport:
        exchanges.append(
            {
                "id": "2",
                "unit": "t*km",
                "flow": {"id": "bbbb0000-0000-4000-8000-000000000002", "version": "01.00.000"},
                "direction": "Input",
                "amount": 0.5,
            }
        )
    cut_list = [{"port": {"instanceId": "1", "exchangeId": str(100 + i)}} for i in range(cutoffs)]
    axes = [{"id": mid, "version": "01.00.000", "unit": unit, "name": [{"@xml:lang": "en", "#text": nm}]} for mid, nm, unit, _ in scores]
    c_mat = [[1.0 if val != 0 else 0.0] for _, _, _, val in scores]
    h_vec = [val for _, _, _, val in scores]
    prep = {
        "modelHash": f"mh-{proc_uid}-{mdir.name}",
        "model": {
            "reference": port,
            "instances": [{"id": "1", "process": {"id": proc_uid, "version": proc_ver}, "exchanges": exchanges}],
            "connections": [],
            "cutoffs": cut_list,
        },
        "numeric": {
            "a": [[0]],
            "b": [[1]],
            "c": c_mat,
            "views": [{"port": port}],
            "reference": {"unit": ref_unit, "flow": ref_flow},
            "inventoryAxes": ["air"],
            "methodAxes": axes,
            "y": [1.0],
        },
    }
    prep_bytes = json.dumps(prep).encode("utf-8")
    res = {
        "modelHash": prep["modelHash"],
        "preparedArtifactSha256": hashlib.sha256(prep_bytes).hexdigest(),
        "completeLciaScores": True,
        "x": [1.0],
        "g": [1.0],
        "h": h_vec,
    }
    lcia = {
        "count": len(scores),
        "items": [
            {"id": mid, "version": "01.00.000", "name_en": nm, "unit": unit, "amount": val}
            for mid, nm, unit, val in scores
        ],
    }
    (mdir / "prepared.json").write_bytes(prep_bytes)
    (mdir / "result.json").write_text(json.dumps(res), encoding="utf-8")
    (mdir / "calc_lcia.json").write_text(json.dumps(lcia), encoding="utf-8")


class ForegroundAuditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_clean_package_has_zero_errors_and_zero_warnings(self):
        pkg = self.root / "clean_pkg"
        ev = pkg / "evidence/runs/main/work/processes"
        ev.mkdir(parents=True)
        (pkg / "evidence/enterprise").mkdir(parents=True)
        f_prod = "10000000-0000-4000-8000-000000000001"
        f_mat = "10000000-0000-4000-8000-000000000002"
        f_wat = "10000000-0000-4000-8000-000000000003"
        f_ww = "10000000-0000-4000-8000-000000000004"
        for uid in (f_prod, f_mat, f_wat, f_ww):
            (ev / f"flow_{uid}.json").write_text(
                json.dumps(_make_flow(uid, "01.01.000", fa.MASS_FP_UUID, "Mass")),
                encoding="utf-8",
            )
        p_uid = "20000000-0000-4000-8000-000000000001"
        proc = _make_process(
            p_uid,
            "01.01.000",
            "Clean process",
            [
                {"@dataSetInternalID": "1", "exchangeDirection": "Output", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_prod, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Clean widget"}}},
                {"@dataSetInternalID": "2", "exchangeDirection": "Input", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_mat, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Feedstock"}}},
                {"@dataSetInternalID": "3", "exchangeDirection": "Input", "resultingAmount": "2.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_wat, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Tap water"}}},
                {"@dataSetInternalID": "4", "exchangeDirection": "Output", "resultingAmount": "2.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_ww, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Wastewater"}}},
            ],
            with_dqi=True,
        )
        (ev / "proc_clean.json").write_text(json.dumps(proc), encoding="utf-8")
        (pkg / "evidence/enterprise/evidence-registry.json").write_text(
            json.dumps({"schema": "lca-evidence-registry/1", "sources": [{"id": "s1", "evidence_level": "E1", "title": "Plant meter log"}]}),
            encoding="utf-8",
        )
        scores = [
            ("m-cc", "Climate change", "kg CO2 eq", 10.0),
            ("m-ht", "Human toxicity, cancer", "CTUh", 1e-8),
            ("m-adp", "Resource use, minerals and metals", "kg Sb eq", 2e-5),
            ("m-lu", "Land use", "Pt", 50.0),
            ("m-wt", "Water use", "m3", 3.0),
        ]
        _write_model(pkg / "models/p1_base", proc_uid=p_uid, proc_ver="01.01.000", ref_unit="kg", scores=scores, cutoffs=2, with_transport=True)
        (pkg / "manifest.json").write_text(
            json.dumps(
                {
                    "schema": "lca-delivery-pkg/1",
                    "boundary": "cradle-to-gate",
                    "products": [{"id": "P1", "unit": "1 kg"}],
                    "models": [{"case": "p1_base", "product": "P1", "directory": "models/p1_base", "role": "baseline", "scenario": "base"}],
                    "declared_claims": [
                        {
                            "id": "C1",
                            "claim_text": f"Active process {p_uid}@01.01.000 verified.",
                            "products": ["P1"],
                            "evidence_refs": ["enterprise/evidence-registry.json"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        rep = fa.run_audit(package=pkg)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["warnings"], [])
        self.assertEqual(rep["summary"]["authored_with_dqi"], 1)

    def test_detects_all_foreground_metadata_portfolio_boundary_and_claim_defects(self):
        pkg = self.root / "bad_pkg"
        ev = pkg / "evidence/runs/w3/work/processes"
        ev.mkdir(parents=True)
        (pkg / "evidence/enterprise").mkdir(parents=True)

        f_mass = "30000000-0000-4000-8000-000000000001"
        f_vol = "30000000-0000-4000-8000-000000000002"
        f_wat_in = "30000000-0000-4000-8000-000000000003"
        f_wat_out = "30000000-0000-4000-8000-000000000004"
        for uid in (f_mass, f_wat_in, f_wat_out):
            (ev / f"flow_{uid}.json").write_text(
                json.dumps(_make_flow(uid, "01.01.000", fa.MASS_FP_UUID, "Mass")),
                encoding="utf-8",
            )
        (ev / f"flow_{f_vol}.json").write_text(
            json.dumps(_make_flow(f_vol, "01.01.000", fa.VOLUME_FP_UUID, "Volume")),
            encoding="utf-8",
        )

        p1 = "40000000-0000-4000-8000-000000000001"
        # Imbalanced mass (2.5 in vs 1.0 out), imbalanced water (10 in vs 2 out), volume m3 vs kg comment, 0 DQI, Measured with template/estimate cue
        proc_bad = _make_process(
            p1,
            "01.01.000",
            "Bad foreground",
            [
                {"@dataSetInternalID": "1", "exchangeDirection": "Output", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Measured", "generalComment": [{"@xml:lang": "en", "#text": "scaled from template"}], "referenceToFlowDataSet": {"@refObjectId": f_mass, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Output product"}}},
                {"@dataSetInternalID": "2", "exchangeDirection": "Input", "resultingAmount": "2.5", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_mass, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Raw feedstock"}}},
                {"@dataSetInternalID": "3", "exchangeDirection": "Input", "resultingAmount": "10.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_wat_in, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Tap water"}}},
                {"@dataSetInternalID": "4", "exchangeDirection": "Output", "resultingAmount": "2.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_wat_out, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Wastewater"}}},
                {"@dataSetInternalID": "5", "exchangeDirection": "Output", "resultingAmount": "0.337", "dataDerivationTypeStatus": "Calculated", "generalComment": [{"@xml:lang": "en", "#text": "reaction water 0.337 kg per unit"}], "referenceToFlowDataSet": {"@refObjectId": f_vol, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Water liquid"}}},
            ],
            with_dqi=False,
        )
        (ev / "p1_a.json").write_text(json.dumps(proc_bad), encoding="utf-8")
        # Conflicting same UUID@version file
        proc_conflict = _make_process(p1, "01.01.000", "Refonly conflict", [], with_dqi=False)
        (ev / "p1_refonly.json").write_text(json.dumps(proc_conflict), encoding="utf-8")
        # Unused road transport process
        p_tr = "40000000-0000-4000-8000-000000000099"
        (ev / "road_transport.json").write_text(
            json.dumps(_make_process(p_tr, "01.00.000", "Freight road transport lorry", [], with_dqi=True)),
            encoding="utf-8",
        )
        # Registry with E1 inflation
        (pkg / "evidence/enterprise/evidence-registry.json").write_text(
            json.dumps({"schema": "lca-evidence-registry/1", "sources": [{"id": "s-epd", "evidence_level": "E1", "title": "Public EPD aggregator proxy"}]}),
            encoding="utf-8",
        )

        # 4 baselines with collinear minerals/biogenic ratio (0.00025), 1 exact linear-scaled pair (P3 = 2 * P2), 1 burden-shifting scenario on P1
        def _scores(cc, bio, ht, lu, wt, adp_mult=0.00025):
            return [
                ("m-cc", "Climate change", "kg CO2 eq", cc),
                ("m-bio", "Climate change - biogenic", "kg CO2 eq", bio),
                ("m-ht", "Human toxicity, cancer", "CTUh", ht),
                ("m-adp", "Resource use, minerals and metals", "kg Sb eq", bio * adp_mult),
                ("m-lu", "Land use", "Pt", lu),
                ("m-wt", "Water use", "m3", wt),
            ]

        _write_model(pkg / "models/p1_base", proc_uid=p1, proc_ver="01.01.000", ref_unit="Item(s)", scores=_scores(100, 10, 1e-8, 20, 5), cutoffs=0, with_transport=False)
        _write_model(pkg / "models/p1_alt", proc_uid=p1, proc_ver="01.01.000", ref_unit="Item(s)", scores=_scores(84, 10, 2.7e-8, 52, 4.5), cutoffs=5, with_transport=False)
        _write_model(pkg / "models/p2_base", proc_uid=p1, proc_ver="01.01.000", ref_unit="kg", scores=_scores(50, 4, 3e-9, 12, 2), cutoffs=10, with_transport=False)
        _write_model(pkg / "models/p3_base", proc_uid=p1, proc_ver="01.01.000", ref_unit="kg", scores=_scores(100, 8, 6e-9, 24, 4), cutoffs=20, with_transport=False)
        _write_model(pkg / "models/p4_base", proc_uid=p1, proc_ver="01.01.000", ref_unit="kg", scores=_scores(77, 7, 5e-9, 19, 3.1), cutoffs=63, with_transport=False)

        stale_uuid = "99999999-9999-4999-8999-999999999999"
        (pkg / "manifest.json").write_text(
            json.dumps(
                {
                    "schema": "lca-delivery-pkg/1",
                    "boundary": "cradle-to-gate",
                    "products": [
                        {"id": "P1", "unit": "1 m2 area"},
                        {"id": "P2", "unit": "kg"},
                        {"id": "P3", "unit": "kg"},
                        {"id": "P4", "unit": "kg"},
                    ],
                    "models": [
                        {"case": "p1_base", "product": "P1", "directory": "models/p1_base", "role": "baseline", "scenario": "base"},
                        {"case": "p1_alt", "product": "P1", "directory": "models/p1_alt", "role": "sensitivity", "scenario": "alt"},
                        {"case": "p2_base", "product": "P2", "directory": "models/p2_base", "role": "baseline", "scenario": "base"},
                        {"case": "p3_base", "product": "P3", "directory": "models/p3_base", "role": "baseline", "scenario": "base"},
                        {"case": "p4_base", "product": "P4", "directory": "models/p4_base", "role": "baseline", "scenario": "base"},
                    ],
                    "declared_claims": [
                        {
                            "id": "C-DRIFT",
                            "claim_text": f"Uses {p1}@01.02.000 and driver {stale_uuid} with 28–61 cutoffs.",
                            "products": ["P1"],
                            "evidence_refs": ["runs/missing.md", "self_eval/check.md"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        facts_out = self.root / "facts.json"
        proc = subprocess.run(
            [str(REPO_ROOT / "methods/tiangong-multiproduct/bin/lca-work"), "audit", "--package", str(pkg), "--facts-out", str(facts_out), "--strict"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        rep = json.loads(proc.stdout)
        err_codes = {e["code"] for e in rep["errors"]}
        warn_codes = {w["code"] for w in rep["warnings"]}
        self.assertEqual(err_codes, {"tidas_uuid_version_conflict", "claim_ref_missing", "claim_ref_forbidden"})
        for expected in (
            "reference_unit_mismatch",
            "process_mass_imbalance",
            "process_water_imbalance",
            "unit_property_mismatch",
            "zero_dqi_coverage",
            "measured_label_conflict",
            "evidence_level_inflation",
            "scenario_burden_shifting",
            "collinear_axis_artifact",
            "exact_linear_scaling",
            "boundary_transport_omitted",
            "claim_uuid_version_drift",
            "claim_uuid_not_active",
            "claim_cutoff_range_mismatch",
        ):
            self.assertIn(expected, warn_codes, f"Missing {expected} in {warn_codes}")
        self.assertTrue(facts_out.is_file())
        facts = json.loads(facts_out.read_text(encoding="utf-8"))
        self.assertEqual(facts["cutoffs_range"], [0, 63])
        self.assertEqual(facts["models_without_transport"], 5)

    def test_workspace_mode_with_root_and_plan(self):
        proj = self.root / "projects/demo"
        proc_dir = proj / "runs/main/work/processes"
        proc_dir.mkdir(parents=True)
        (proj / "enterprise").mkdir(parents=True)
        f_uid = "50000000-0000-4000-8000-000000000001"
        p_uid = "60000000-0000-4000-8000-000000000001"
        (proc_dir / "f1.json").write_text(
            json.dumps(_make_flow(f_uid, "01.01.000", fa.MASS_FP_UUID, "Mass")),
            encoding="utf-8",
        )
        (proc_dir / "p1.json").write_text(
            json.dumps(
                _make_process(
                    p_uid,
                    "01.01.000",
                    "Workspace process",
                    [
                        {"@dataSetInternalID": "1", "exchangeDirection": "Output", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Out"}}},
                        {"@dataSetInternalID": "2", "exchangeDirection": "Input", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_uid, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "In"}}},
                    ],
                    with_dqi=True,
                )
            ),
            encoding="utf-8",
        )
        (proj / "enterprise/evidence-registry.json").write_text(
            json.dumps({"schema": "lca-evidence-registry/1", "sources": []}),
            encoding="utf-8",
        )
        scores = [("m-cc", "Climate change", "kg CO2 eq", 4.2)]
        _write_model(proj / "runs/main/work/m1", proc_uid=p_uid, proc_ver="01.01.000", ref_unit="kg", scores=scores, cutoffs=1, with_transport=True)
        plan_path = proj / "plan.json"
        plan_path.write_text(
            json.dumps(
                {
                    "boundary": "cradle-to-gate",
                    "products": [{"id": "P1", "unit": "kg"}],
                    "tasks": {"main": {"role": "active", "label": "t0", "products": ["P1"], "depends_on": [], "reason": "m"}},
                    "expected_models": [{"label": "t0", "directory": "runs/main/work/m1", "product": "P1", "stage": "A1-A3", "scenario": "base", "role": "baseline"}],
                    "declared_claims": [{"id": "C1", "claim_text": "ok", "products": ["P1"], "evidence_refs": ["enterprise/evidence-registry.json"]}],
                }
            ),
            encoding="utf-8",
        )
        rep = fa.run_audit(root=proj, plan_path=plan_path)
        self.assertEqual(rep["mode"], "workspace")
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["warnings"], [])

    def test_clean_ecoinvent_conventions_and_external_refs_zero_false_positives(self):
        pkg = self.root / "clean_eco"
        ev = pkg / "evidence/runs/main/work/processes"
        ev.mkdir(parents=True)
        (pkg / "evidence/enterprise").mkdir(parents=True)
        f_prod = "70000000-0000-4000-8000-000000000001"
        f_chem = "70000000-0000-4000-8000-000000000002"
        f_wat = "70000000-0000-4000-8000-000000000003"
        f_ww_m3 = "70000000-0000-4000-8000-000000000004"
        for uid in (f_prod, f_chem, f_wat):
            (ev / f"f_{uid}.json").write_text(
                json.dumps(_make_flow(uid, "01.01.000", fa.MASS_FP_UUID, "Mass")),
                encoding="utf-8",
            )
        (ev / f"f_{f_ww_m3}.json").write_text(
            json.dumps(_make_flow(f_ww_m3, "01.01.000", fa.VOLUME_FP_UUID, "Volume")),
            encoding="utf-8",
        )
        p_uid = "80000000-0000-4000-8000-000000000001"
        # Clean industrial process: NaOH without water (not water!), tap water in kg + wastewater in m3 (balances!),
        # hybrid process comment mentioning estimated auxiliary, measured primary exchange, metric ton*km transport,
        # E2 peer-reviewed measurement literature, URL/standard/threshold% in claims!
        proc = _make_process(
            p_uid,
            "01.01.000",
            "Hybrid clean industrial process",
            [
                {"@dataSetInternalID": "1", "exchangeDirection": "Output", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Measured", "referenceToFlowDataSet": {"@refObjectId": f_prod, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Product"}}},
                {"@dataSetInternalID": "2", "exchangeDirection": "Input", "resultingAmount": "1.0", "dataDerivationTypeStatus": "Measured", "referenceToFlowDataSet": {"@refObjectId": f_chem, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "sodium hydroxide, without water, in 50% solution state"}}},
                {"@dataSetInternalID": "3", "exchangeDirection": "Input", "resultingAmount": "5.0", "dataDerivationTypeStatus": "Calculated", "referenceToFlowDataSet": {"@refObjectId": f_wat, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Tap water"}}},
                {"@dataSetInternalID": "4", "exchangeDirection": "Output", "resultingAmount": "0.005", "dataDerivationTypeStatus": "Calculated", "generalComment": [{"@xml:lang": "en", "#text": "0.005 m3 per 1.0 kg output"}], "referenceToFlowDataSet": {"@refObjectId": f_ww_m3, "@version": "01.01.000", "common:shortDescription": {"@xml:lang": "en", "#text": "Wastewater, average"}}},
            ],
            with_dqi=True,
            general_comment="Hybrid dataset: primary output measured; wastewater calculated from literature yield.",
        )
        (ev / "proc.json").write_text(json.dumps(proc), encoding="utf-8")
        (pkg / "evidence/enterprise/evidence-registry.json").write_text(
            json.dumps({"schema": "lca-evidence-registry/1", "sources": [{"id": "s-lit", "evidence_level": "E2", "title": "Peer-reviewed literature direct measurement"}]}),
            encoding="utf-8",
        )
        mdir = pkg / "models/m1"
        _write_model(mdir, proc_uid=p_uid, proc_ver="01.01.000", ref_unit="kg", scores=[("m-cc", "Climate change", "kg CO2 eq", 5.0)], cutoffs=1, with_transport=False)
        # Replace exchange 2 unit with standard ecoinvent "metric ton*km"
        prep = json.loads((mdir / "prepared.json").read_text(encoding="utf-8"))
        prep["model"]["instances"][0]["exchanges"].append(
            {"id": "9", "unit": "metric ton*km", "flow": {"id": "bbbb0000-0000-4000-8000-000000000009", "version": "01.00.000"}, "direction": "Input", "amount": 0.2}
        )
        (mdir / "prepared.json").write_text(json.dumps(prep), encoding="utf-8")
        (pkg / "manifest.json").write_text(
            json.dumps(
                {
                    "schema": "lca-delivery-pkg/1",
                    "boundary": "cradle-to-gate",
                    "products": [{"id": "P1", "unit": "1 kg"}],
                    "models": [{"case": "m1", "product": "P1", "directory": "models/m1", "role": "baseline", "scenario": "base"}],
                    "declared_claims": [
                        {
                            "id": "C1",
                            "claim_text": "Cutoff 1–3% threshold checked against GB/T 24040.",
                            "products": ["P1"],
                            "evidence_refs": ["https://example.org/spec.pdf", "doi:10.1000/xyz", "GB/T 24040", "enterprise/evidence-registry.json"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        rep = fa.run_audit(package=pkg)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["warnings"], [])

        # Symlink escape in package directory must raise ValueError cleanly (CLI exits 2)
        sym_pkg = self.root / "sym_pkg"
        sym_pkg.mkdir()
        (sym_pkg / "manifest.json").write_text(
            json.dumps({"models": [{"directory": "../clean_eco/models/m1"}]}),
            encoding="utf-8",
        )
        cli = subprocess.run(
            [str(REPO_ROOT / "methods/tiangong-multiproduct/bin/lca-work"), "audit", "--package", str(sym_pkg)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli.returncode, 2)


if __name__ == "__main__":
    unittest.main()
