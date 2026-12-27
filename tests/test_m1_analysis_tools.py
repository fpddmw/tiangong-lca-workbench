from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
M1_BIN = REPO_ROOT / "methods/tiangong-multiproduct/bin"
if str(REPO_ROOT / "infra/bin") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "infra/bin"))

import prepare_run as pr  # noqa: E402


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    path.write_bytes(data)
    return data


def _make_run(
    run_dir: Path,
    *,
    demand: float = 1.0,
    ref_proc_id: str = "p-ref",
    ref_unit: str = "unit",
    exchanges=None,
    sup_proc_id: str | None = "p-sup",
    b_rows=None,
    inventory_axes=None,
    c_rows=None,
    method_axes=None,
    x_vec=None,
    layout: str = "flat",
    waste_amount: float = 100.0,
    elec_amount: float = 50.0,
):
    ref_flow = {"id": "f-ref", "version": "01.00.000"}
    elec_flow = {"id": "f-elec", "version": "01.00.000"}
    waste_flow = {"id": "f-waste", "version": "01.00.000"}
    if exchanges is None:
        exchanges = [
            {"id": "1", "flow": ref_flow, "direction": "Output", "unit": ref_unit, "kind": "Product flow", "amount": demand},
            {"id": "2", "flow": elec_flow, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": elec_amount},
            {"id": "3", "flow": waste_flow, "direction": "Output", "unit": "kg", "kind": "Waste flow", "amount": waste_amount},
        ]
    instances = [{"id": "1", "process": {"id": ref_proc_id, "version": "01.00.000"}, "exchanges": exchanges}]
    connections = []
    cutoffs = []
    views = [{"port": {"instanceId": "1", "exchangeId": "1"}}]
    if sup_proc_id:
        instances.append(
            {
                "id": "2",
                "process": {"id": sup_proc_id, "version": "01.00.000"},
                "exchanges": [
                    {"id": "1", "flow": elec_flow, "direction": "Output", "unit": "MJ", "kind": "Product flow", "amount": 1.0}
                ],
            }
        )
        connections.append(
            {
                "supplier": {"instanceId": "2", "exchangeId": "1"},
                "consumer": {"instanceId": "1", "exchangeId": "2"},
            }
        )
        views.append({"port": {"instanceId": "2", "exchangeId": "1"}})
        a_mat = [[0.0, 0.0], [elec_amount / demand, 0.0]]
        if x_vec is None:
            x_vec = [demand, elec_amount]
        y_vec = [demand, 0.0]
    else:
        cutoffs.append({"port": {"instanceId": "1", "exchangeId": "2"}})
        a_mat = [[0.0]]
        if x_vec is None:
            x_vec = [demand]
        y_vec = [demand]
    cutoffs.append({"port": {"instanceId": "1", "exchangeId": "3"}})

    if inventory_axes is None:
        inventory_axes = ["co2_air", "cu_ground"]
    if b_rows is None:
        if sup_proc_id:
            b_rows = [[0.0, 2.0], [0.0, 0.0]]
        else:
            b_rows = [[1.0], [0.0]]
    if method_axes is None:
        method_axes = [
            {"id": "gwp", "name": "Climate change", "version": "01.00.000", "unit": "kg CO2e"},
            {"id": "adpm", "name": "Resource use, minerals and metals", "version": "01.00.000", "unit": "kg Sb eq"},
        ]
    if c_rows is None:
        c_rows = [[1.0, 0.0], [0.0, 0.0]]

    g_vec = [sum(b * x for b, x in zip(row, x_vec)) for row in b_rows]
    h_vec = [sum(c * g for c, g in zip(row, g_vec)) for row in c_rows]
    prepared = {
        "modelHash": f"hash-{run_dir.name}",
        "model": {
            "reference": {"instanceId": "1", "exchangeId": "1"},
            "instances": instances,
            "connections": connections,
            "cutoffs": cutoffs,
        },
        "numeric": {
            "a": a_mat,
            "b": b_rows,
            "c": c_rows,
            "views": views,
            "reference": {"flow": ref_flow, "unit": ref_unit},
            "inventoryAxes": inventory_axes,
            "methodAxes": method_axes,
            "y": y_vec,
        },
    }
    if layout == "native":
        p_raw = _write_json(run_dir / "output/prepared.json", prepared)
        result = {
            "modelHash": prepared["modelHash"],
            "preparedArtifactSha256": hashlib.sha256(p_raw).hexdigest(),
            "completeLciaScores": True,
            "x": x_vec,
            "g": g_vec,
            "h": h_vec,
        }
        _write_json(run_dir / "output/result.json", result)
        items = [{"id": a["id"], "name": a["name"], "version": a["version"], "unit": a["unit"], "amount": v} for a, v in zip(method_axes, h_vec)]
        _write_json(run_dir / "calc_lcia.json", {"count": len(items), "items": items})
    else:
        p_raw = _write_json(run_dir / "prepared.json", prepared)
        result = {
            "modelHash": prepared["modelHash"],
            "preparedArtifactSha256": hashlib.sha256(p_raw).hexdigest(),
            "completeLciaScores": True,
            "x": x_vec,
            "g": g_vec,
            "h": h_vec,
        }
        _write_json(run_dir / "result.json", result)
        items = [{"id": a["id"], "name": a["name"], "version": a["version"], "unit": a["unit"], "amount": v} for a, v in zip(method_axes, h_vec)]
        _write_json(run_dir / "lcia_25.json", items)
    return run_dir


def _make_tidas_process(uuid: str, version: str, exchanges: list[dict], proc_sources: list[str] | None = None):
    ds_block = {
        "referenceToDataSource": [
            {"@refObjectId": sid, "@version": "01.00.000"} for sid in (proc_sources or [])
        ]
    }
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {"common:UUID": uuid, "name": {"baseName": {"@xml:lang": "en", "#text": "syn"}}}
            },
            "modellingAndValidation": {"dataSourcesTreatmentAndRepresentativeness": ds_block},
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": version}
            },
            "exchanges": {"exchange": exchanges},
        }
    }


def _ex(eid: str, fid: str, direction: str, amount: str, comment: str, sources: list[str] | None = None, rsd: str | None = None):
    item = {
        "@dataSetInternalID": eid,
        "exchangeDirection": direction,
        "meanAmount": amount,
        "resultingAmount": amount,
        "generalComment": [{"@xml:lang": "en", "#text": comment}],
        "referenceToFlowDataSet": {"@refObjectId": fid, "@version": "01.00.000"},
    }
    if sources is not None:
        item["referencesToDataSource"] = {
            "referenceToDataSource": [{"@refObjectId": s, "@version": "01.00.000"} for s in sources]
        }
    if rsd is not None:
        item["uncertaintyDistributionType"] = "log-normal"
        item["relativeStandardDeviation95In"] = rsd
    return item


class M1AnalysisToolsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _run(self, script: str, args: list[str]):
        return subprocess.run(
            [sys.executable, str(M1_BIN / script), *args],
            capture_output=True,
            text=True,
        )

    def test_diff_models_runs_detects_unperturbed_waste_and_elementary_shift(self):
        # Base vs scenario where electricity changed (and 2 elementary rows shifted) while waste stayed locked at 5925.52
        base = _make_run(self.root / "base", elec_amount=100.0, waste_amount=5925.52, layout="native")
        other = _make_run(
            self.root / "other",
            elec_amount=120.0,
            waste_amount=5925.52,
            b_rows=[[0.0, 2.5], [0.0, 0.01]],
            layout="flat",
        )
        res = self._run("diff_models.py", ["runs", str(base), str(other)])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["schema"], "lca-run-diff/2")
        # Exchange 3 (waste) unchanged; exchange 2 (elec) changed
        changed_ids = {d["exchange_id"] for d in data["model_diff"]["exchange_diffs"]}
        self.assertEqual(changed_ids, {"2"})
        self.assertEqual(data["model_diff"]["elementary_matrix_diff"]["changed_entries"], 2)
        self.assertEqual(data["lcia_diff"]["axes"]["gwp"]["base"], 200.0)
        self.assertEqual(data["lcia_diff"]["axes"]["gwp"]["other"], 300.0)
        self.assertEqual(data["lcia_diff"]["axes"]["gwp"]["top_process_contribution_deltas"][0]["process"], "p-sup@01.00.000")
        self.assertEqual(data["lcia_diff"]["axes"]["adpm"]["base_zero"], "no_factor")

        # Markdown output works
        md = self._run("diff_models.py", ["runs", str(base), str(other), "--markdown"])
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn("# Run Diff", md.stdout)

        # Symlink rejected
        link = self.root / "link_other"
        link.symlink_to(other)
        bad = self._run("diff_models.py", ["runs", str(base), str(link)])
        self.assertNotEqual(bad.returncode, 0)

    def test_diff_models_processes_separates_source_only_swaps_and_in_place_edits(self):
        bdir = self.root / "procs_base"
        odir = self.root / "procs_other"
        uid = "11111111-1111-4111-8111-111111111111"
        _write_json(
            bdir / "p.json",
            _make_tidas_process(
                uid,
                "01.01.001",
                [
                    _ex("1", "f-cu", "Input", "1.04", "Calculated", sources=["src-iea"]),
                    _ex("2", "f-el", "Input", "10", "Old elec", sources=["src-old"]),
                    _ex("3", "f-wa", "Output", "5", "Waste unchanged", sources=["src-same"]),
                ],
            ),
        )
        _write_json(
            odir / "p.json",
            _make_tidas_process(
                uid,
                "01.01.001",
                [
                    # Source changed ONLY (amount & comment unchanged -> Trina 619 pattern)
                    _ex("1", "f-cu", "Input", "1.04", "Calculated", sources=["src-metals-json"], rsd="10"),
                    # Both amount and source changed
                    _ex("2", "f-el", "Input", "12", "New elec", sources=["src-new"]),
                    # Amount changed only
                    _ex("3", "f-wa", "Output", "6", "Waste unchanged", sources=["src-same"]),
                ],
            ),
        )
        res = self._run("diff_models.py", ["processes", str(bdir), str(odir)])
        self.assertEqual(res.returncode, 0, res.stderr)
        d = json.loads(res.stdout)
        self.assertEqual(d["summary"]["source_only_changes"], 0)
        self.assertEqual(d["summary"]["source_and_uncertainty_only_changes"], 1)
        self.assertEqual(d["summary"]["source_changed_without_amount_or_comment_change"], 1)
        self.assertEqual(d["source_and_uncertainty_only_changes"][0]["base_exchange_id"], "1")
        self.assertEqual(d["summary"]["amount_and_source_changes"], 1)
        self.assertEqual(d["summary"]["amount_only_changes"], 1)
        # Same UUID@01.01.001 modified in place (Chint R8 pattern)
        self.assertEqual(d["in_place_same_version_edits"], [{"uuid": uid, "version": "01.01.001"}])

        # Anchors also trigger source_only_changes when embedded refs are identical
        _write_json(
            bdir / "p2.json",
            _make_tidas_process("22222222-2222-4222-8222-222222222222", "01.00.000", [_ex("1", "f-x", "Input", "2", "same")]),
        )
        _write_json(
            odir / "p2.json",
            _make_tidas_process("22222222-2222-4222-8222-222222222222", "01.00.000", [_ex("1", "f-x", "Input", "2", "same")]),
        )
        ba = self.root / "ba.json"
        oa = self.root / "oa.json"
        _write_json(ba, {"anchors": [{"process_uuid": "22222222-2222-4222-8222-222222222222", "exchange_id": "1", "source_relpath": "old.pdf", "source_sha256": "aaa"}]})
        _write_json(oa, {"anchors": [{"process_uuid": "22222222-2222-4222-8222-222222222222", "exchange_id": "1", "source_relpath": "new.pdf", "source_sha256": "bbb"}]})
        res2 = self._run("diff_models.py", ["processes", str(bdir), str(odir), "--base-anchors", str(ba), "--other-anchors", str(oa)])
        self.assertEqual(res2.returncode, 0, res2.stderr)
        d2 = json.loads(res2.stdout)
        self.assertEqual(d2["summary"]["source_only_changes"], 1)
        self.assertEqual(d2["summary"]["source_and_uncertainty_only_changes"], 1)
        self.assertEqual(d2["summary"]["source_changed_without_amount_or_comment_change"], 2)

        # Stage 2 renumbered matching (same ID holds a different flow -> rematched by flow) + ambiguous match
        b_ren = self.root / "ren_b"
        o_ren = self.root / "ren_o"
        uid3 = "33333333-3333-4333-8333-333333333333"
        _write_json(
            b_ren / "p.json",
            _make_tidas_process(uid3, "01.00.000", [
                _ex("1", "f-a", "Input", "10", "same", sources=["s1"]),
                _ex("2", "f-b", "Output", "5", "same", sources=["s1"]),
                _ex("3", "f-dup", "Input", "1", "c", sources=["s1"]),
                _ex("4", "f-dup", "Input", "1", "c", sources=["s1"]),
            ]),
        )
        _write_json(
            o_ren / "p.json",
            _make_tidas_process(uid3, "01.00.000", [
                # IDs 1 and 2 swapped!
                _ex("1", "f-b", "Output", "5", "same", sources=["s2"]),
                _ex("2", "f-a", "Input", "10", "same", sources=["s2"]),
                # IDs shifted and indistinguishable duplicates -> ambiguous_matches
                _ex("10", "f-dup", "Input", "1", "c", sources=["s2"]),
                _ex("11", "f-dup", "Input", "1", "c", sources=["s2"]),
            ]),
        )
        res3 = self._run("diff_models.py", ["processes", str(b_ren), str(o_ren)])
        self.assertEqual(res3.returncode, 0, res3.stderr)
        d3 = json.loads(res3.stdout)
        self.assertEqual(d3["summary"]["source_changed_without_amount_or_comment_change"], 2)
        self.assertEqual(d3["summary"]["source_changed_without_amount_or_comment_by_match_mode"], {"renumbered_by_flow": 2})
        self.assertEqual(d3["summary"]["ambiguous_matches"], 1)

    def test_cross_product_observes_chint_style_ratios_and_unregistered_shared_processes(self):
        # Mirrors Chint Songjiang C (40 MVA) vs H (240 MVA): electricity 1:1 per MVA, waste ~5.805x per MVA
        c_dir = _make_run(
            self.root / "prod_c",
            ref_proc_id="p-c",
            sup_proc_id="p-grid-cn",
            elec_amount=24322.824,
            waste_amount=170.1205,
        )
        h_dir = _make_run(
            self.root / "prod_h",
            ref_proc_id="p-h",
            sup_proc_id="p-grid-sh",  # supplier divergence
            elec_amount=145936.944,
            waste_amount=5925.52,
        )
        # Also include a shared process used by both
        scale = self.root / "scale.json"
        _write_json(
            scale,
            {
                str(c_dir): {"value": 40.0, "unit": "MVA"},
                str(h_dir): {"value": 240.0, "unit": "MVA"},
            },
        )
        sf = self.root / "shared-facts.json"
        _write_json(
            sf,
            {
                "schema": "lca-shared-facts/1",
                "facts": [
                    {
                        "id": "songjiang-elec",
                        "value": 608.0706,
                        "unit": "MJ/MVA",
                        "products": ["C", "H"],
                        "source": "ghg2022",
                        "note": "p-grid-cn",
                        "needs_recheck": {"H": {"at": "2026-12-21T00:00:00Z", "reason": "shared_fact_updated"}},
                    }
                ],
            },
        )
        res = self._run(
            "cross_product.py",
            [str(c_dir), str(h_dir), "--scale", str(scale), "--shared-facts", str(sf)],
        )
        # Must exit 0 (purely descriptive, NO arbitrary ratio threshold failure!)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        by_flow = {sf_row["flow"]: sf_row for sf_row in data["shared_direct_flows"]}
        self.assertAlmostEqual(by_flow["f-elec@01.00.000"]["min_max_ratio_per_scale"], 1.0, places=6)
        self.assertAlmostEqual(by_flow["f-waste@01.00.000"]["min_max_ratio_per_scale"], 5.805198, places=4)
        self.assertEqual({d["scope"] for d in data["supplier_divergences"]}, {"direct", "network"})
        self.assertTrue(all(d["flow"] == "f-elec@01.00.000" for d in data["supplier_divergences"]))
        self.assertEqual(data["shared_facts_crosswalk"]["pending_recheck_count"], 1)

        # Markdown mode works
        md = self._run("cross_product.py", [str(c_dir), str(h_dir), "--scale", str(scale), "--markdown"])
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn("# Cross-Product Input & Shared-Basis Summary", md.stdout)

    def test_cross_product_coverage_gaps_and_evidence_registry(self):
        root = self.root / "cg_proj"
        _make_run(root / "runs/p1", elec_amount=10.0, sup_proc_id="p-grid-cn")
        _make_run(root / "runs/p2", elec_amount=12.0, sup_proc_id="p-grid-cn")
        # p3 uses a distinct process UUID only in p3 (single-case process)
        _make_run(root / "runs/p3", elec_amount=8.0, ref_proc_id="p-p3-only", sup_proc_id="p-grid-cn")
        plan = root / "plan.json"
        _write_json(
            plan,
            {
                "expected_models": [
                    {"directory": "runs/p1", "product": "P1", "stage": "A1-A3", "scenario": "base"},
                    {"directory": "runs/p2", "product": "P2", "stage": "A1-A3", "scenario": "base"},
                    {"directory": "runs/p3", "product": "P3", "stage": "A1-A3", "scenario": "base"},
                ]
            },
        )
        ev_reg = root / "enterprise/evidence-registry.json"
        _write_json(
            ev_reg,
            {
                "schema": "lca-evidence-registry/1",
                "sources": [
                    {
                        "id": "src-grid-2025",
                        "sha256": "deadbeef" * 8,
                        "path": "enterprise/sources/grid.pdf",
                        "note": "covers p-grid-cn process",
                    }
                ],
            },
        )
        sf = root / "enterprise/shared-facts.json"
        _write_json(
            sf,
            {
                "schema": "lca-shared-facts/1",
                "facts": [
                    {
                        # Matched via evidence-registry source_id (NOT direct process UUID in fact note!)
                        "id": "grid_ef",
                        "version": 2,
                        "value": "0.55",
                        "unit": "kg CO2e/kWh",
                        "products": ["P1", "P_OLD"],
                        "source": "src-grid-2025",
                        "note": "regional factor",
                        "needs_recheck": {},
                    },
                    {
                        # Matched via text_token on single-case process p-p3-only
                        "id": "p3_spec",
                        "value": "1.2",
                        "unit": "kg",
                        "products": ["P2"],
                        "source": "spec-p3",
                        "note": "ref p-p3-only",
                        "needs_recheck": {},
                    },
                ],
            },
        )
        res = self._run(
            "cross_product.py",
            ["--root", str(root), "--plan", str(plan), "--shared-facts", str(sf), "--evidence-registry", str(ev_reg)],
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        cw = data["shared_facts_crosswalk"]
        gaps = {g["fact_id"]: g for g in cw["coverage_gaps"]}
        self.assertIn("grid_ef", gaps)
        self.assertEqual(gaps["grid_ef"]["fact_version"], 2)
        self.assertEqual(gaps["grid_ef"]["match_basis"], "evidence_registry")
        self.assertEqual(gaps["grid_ef"]["in_matrix_not_registered"], ["P2", "P3"])
        self.assertEqual(gaps["grid_ef"]["registered_not_in_matrix"], ["P_OLD"])
        # Single-case process matched via text_token also surfaced objectively
        self.assertIn("p3_spec", gaps)
        self.assertEqual(gaps["p3_spec"]["match_basis"], "text_token")
        self.assertEqual(gaps["p3_spec"]["in_matrix_not_registered"], ["P3"])
        self.assertEqual(gaps["p3_spec"]["registered_not_in_matrix"], ["P2"])
        # p-grid-cn matched via evidence-registry so NOT listed as unregistered
        self.assertNotIn("p-grid-cn@01.00.000", cw["unregistered_shared_processes"])

        # Markdown renders coverage gaps table cleanly with exit 0
        md = self._run(
            "cross_product.py",
            ["--root", str(root), "--plan", str(plan), "--shared-facts", str(sf), "--evidence-registry", str(ev_reg), "--markdown"],
        )
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn("Shared-Fact Coverage Gaps (advisory)", md.stdout)
        self.assertIn("`grid_ef`", md.stdout)

    def test_prepare_run_mounts_m1_observers_and_references(self):
        task = self.root / "task.md"
        task.write_text("# Task\n", encoding="utf-8")
        mats = self.root / "mats"
        mats.mkdir()
        out = self.root / "ws_m1"
        pr.prepare_run(
            method_id="tiangong-multiproduct",
            run_id="R_M1_OBS",
            task_file=task,
            materials_dir=mats,
            out_dir=out,
            probe_env=False,
        )
        self.assertEqual(sorted(p.name for p in (out / "work/bin").iterdir()), ["_lib", "lca-work"])
        self.assertTrue((out / "work/bin/_lib/diff_models.py").is_file())
        self.assertTrue((out / "work/bin/_lib/cross_product.py").is_file())
        self.assertTrue((out / "work/bin/_lib/background_projection.py").is_file())
        self.assertTrue((out / "work/bin/_lib/gate.py").is_file())
        self.assertTrue((out / "work/bin/_lib/persist.py").is_file())
        self.assertFalse((out / "work/skills").exists())
        self.assertTrue((out / "work/.agents/skills/lca-production-review/references/checks-cli.md").is_file())
        for skill_name in (
            "lca-production",
            "lca-research-planning",
            "lca-modeling-decisions",
            "lca-production-review",
            "lca-production-release",
        ):
            self.assertTrue(
                (out / "work/.agents/skills" / skill_name / "SKILL.md").is_file(),
                f"missing M1 skill: {skill_name}",
            )
        # Enterprise case library has been removed from M1 production repo
        self.assertFalse((out / "work/.agents/skills/lca-production-review/references/chint-case.md").exists())
        # Ensure generic-native does NOT receive M1 tools or M1 decision skills
        out_m0 = self.root / "ws_m0"
        pr.prepare_run(
            method_id="generic-native",
            run_id="R_M0_OBS",
            task_file=task,
            materials_dir=mats,
            out_dir=out_m0,
            probe_env=False,
        )
        self.assertFalse((out_m0 / "work/bin").exists())
        self.assertFalse((out_m0 / "work/.agents/skills/lca-modeling-decisions").exists())
        self.assertFalse((out_m0 / "work/skills").exists())

    def test_lca_work_unified_cli_subcommands(self):
        import os

        lca_work = M1_BIN / "lca-work"
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        clean_env["PYTHON"] = sys.executable

        # Top-level and compare help
        top = subprocess.run([str(lca_work), "--help"], env=clean_env, capture_output=True, text=True)
        self.assertEqual(top.returncode, 0, top.stderr)
        for sub in ("project", "inspect", "compare", "gate", "release", "persist"):
            self.assertIn(sub, top.stdout)

        # Unknown command returns exit code 2
        bad = subprocess.run([str(lca_work), "no-such-cmd"], env=clean_env, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        bad_cmp = subprocess.run([str(lca_work), "compare", "bogus"], env=clean_env, capture_output=True, text=True)
        self.assertEqual(bad_cmp.returncode, 2)
        pers_help = subprocess.run([str(lca_work), "persist", "--help"], env=clean_env, capture_output=True, text=True)
        self.assertEqual(pers_help.returncode, 0, pers_help.stderr)
        runs_help = subprocess.run([str(lca_work), "compare", "runs", "--help"], env=clean_env, capture_output=True, text=True)
        self.assertEqual(runs_help.returncode, 0, runs_help.stderr)
        self.assertNotIn("runs runs", runs_help.stdout)

        # Compare runs / processes / cross via unified CLI
        base = _make_run(self.root / "lw_base", elec_amount=10.0)
        other = _make_run(self.root / "lw_other", elec_amount=12.0)
        r_diff = subprocess.run(
            [str(lca_work), "compare", "runs", str(base), str(other)],
            env=clean_env, capture_output=True, text=True,
        )
        self.assertEqual(r_diff.returncode, 0, r_diff.stderr)
        self.assertEqual(json.loads(r_diff.stdout)["schema"], "lca-run-diff/2")

        p1 = self.root / "lw_p1.json"
        p2 = self.root / "lw_p2.json"
        _write_json(p1, _make_tidas_process("11111111-1111-4111-8111-111111111111", "01.00.000", [_ex("1", "f-steel", "Input", "10", "Steel")]))
        _write_json(p2, _make_tidas_process("11111111-1111-4111-8111-111111111111", "01.01.000", [_ex("1", "f-steel", "Input", "12", "Steel")]))
        r_proc = subprocess.run(
            [str(lca_work), "compare", "processes", str(p1), str(p2)],
            env=clean_env, capture_output=True, text=True,
        )
        self.assertEqual(r_proc.returncode, 0, r_proc.stderr)
        self.assertEqual(json.loads(r_proc.stdout)["summary"]["amount_only_changes"], 1)

        r_cross = subprocess.run(
            [str(lca_work), "compare", "cross", str(base), str(other)],
            env=clean_env, capture_output=True, text=True,
        )
        self.assertEqual(r_cross.returncode, 0, r_cross.stderr)
        self.assertEqual(json.loads(r_cross.stdout)["schema"], "lca-cross-product/2")

        # Inspect / project / gate / release dispatch cleanly
        r_insp = subprocess.run(
            [str(lca_work), "inspect", str(base)],
            env=clean_env, capture_output=True, text=True,
        )
        self.assertEqual(r_insp.returncode, 0, r_insp.stderr)
        self.assertTrue(json.loads(r_insp.stdout)["ok"])

        proj_root = self.root / "lw_projects"
        proj_env = {**clean_env, "TIANGONG_LCA_PROJECTS_DIR": str(proj_root)}
        r_init = subprocess.run(
            [str(lca_work), "project", "init", "demo", "Demo brief"],
            env=proj_env, capture_output=True, text=True,
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)
        r_inv = subprocess.run(
            [str(lca_work), "release", "inventory", "demo"],
            env=proj_env, capture_output=True, text=True,
        )
        self.assertEqual(r_inv.returncode, 0, r_inv.stderr)
        # gate on empty run dir fails with exit code 1 (propagated intact)
        empty_run = proj_root / "demo/runs/empty"
        empty_run.mkdir(parents=True)
        r_gate = subprocess.run(
            [str(lca_work), "gate", str(empty_run), "--offline", "--json"],
            env=proj_env, capture_output=True, text=True,
        )
        self.assertEqual(r_gate.returncode, 1)
        self.assertFalse(json.loads(r_gate.stdout)["ok"])

    def test_cross_product_normalizes_by_reference_exchange_amount_and_guards(self):
        # Reference exchange amount (1000 MJ) != demand (3.6 MJ); non-ref supplier ref amount (10 MJ) != 1.0
        ex1 = [
            {"id": "1", "flow": {"id": "f-ref", "version": "01.00.000"}, "direction": "Output", "unit": "MJ", "kind": "Product flow", "amount": 1000.0},
            {"id": "2", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 200.0},
            {"id": "3", "flow": {"id": "f-waste", "version": "01.00.000"}, "direction": "Output", "unit": "kg", "kind": "Waste flow", "amount": 50.0},
        ]
        sup_ex = [
            {"id": "1", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Output", "unit": "MJ", "kind": "Product flow", "amount": 10.0},
            {"id": "2", "flow": {"id": "f-coal", "version": "01.00.000"}, "direction": "Input", "unit": "kg", "kind": "Elementary flow", "amount": 30.0},
        ]
        r_dir = self.root / "real_scale"
        prepared = {
            "modelHash": "h-real-scale",
            "model": {
                "reference": {"instanceId": "1", "exchangeId": "1"},
                "instances": [
                    {"id": "1", "process": {"id": "p-1", "version": "01.00.000"}, "exchanges": ex1},
                    {"id": "2", "process": {"id": "p-10", "version": "01.00.000"}, "exchanges": sup_ex},
                ],
                "connections": [{"supplier": {"instanceId": "2", "exchangeId": "1"}, "consumer": {"instanceId": "1", "exchangeId": "2"}}],
                "cutoffs": [{"port": {"instanceId": "1", "exchangeId": "3"}}],
            },
            "numeric": {
                "a": [[0.0, 0.0], [0.2, 0.0]],
                "b": [[0.0, 3.0]],
                "c": [[1.0]],
                "views": [
                    {"port": {"instanceId": "1", "exchangeId": "1"}},
                    {"port": {"instanceId": "2", "exchangeId": "1"}},
                ],
                "reference": {"flow": {"id": "f-ref", "version": "01.00.000"}, "unit": "MJ"},
                "inventoryAxes": ["coal"],
                "methodAxes": [{"id": "gwp", "name": "Climate change", "version": "01.00.000", "unit": "kg CO2e"}],
                "y": [3.6, 0.0],
            },
        }
        p_raw = _write_json(r_dir / "output/prepared.json", prepared)
        _write_json(
            r_dir / "output/result.json",
            {
                "modelHash": "h-real-scale",
                "preparedArtifactSha256": hashlib.sha256(p_raw).hexdigest(),
                "completeLciaScores": True,
                "x": [3.6, 0.72],
                "g": [2.16],
                "h": [2.16],
            },
        )
        _write_json(r_dir / "calc_lcia.json", {"count": 1, "items": [{"id": "gwp", "version": "01.00.000", "unit": "kg CO2e", "amount": 2.16}]})

        # Second identical structure under different key so shared_flows are populated
        r_dir2 = self.root / "real_scale_2"
        p_raw2 = _write_json(r_dir2 / "output/prepared.json", prepared)
        _write_json(
            r_dir2 / "output/result.json",
            {
                "modelHash": "h-real-scale",
                "preparedArtifactSha256": hashlib.sha256(p_raw2).hexdigest(),
                "completeLciaScores": True,
                "x": [3.6, 0.72],
                "g": [2.16],
                "h": [2.16],
            },
        )
        _write_json(r_dir2 / "calc_lcia.json", {"count": 1, "items": [{"id": "gwp", "version": "01.00.000", "unit": "kg CO2e", "amount": 2.16}]})

        # Ensure short ID "p-1" does NOT falsely match "p-10" in shared-facts crosswalk
        sf = self.root / "sf_token.json"
        _write_json(sf, {"schema": "lca-shared-facts/1", "facts": [{"id": "f1", "value": 1, "unit": "u", "products": ["A"], "source": "s", "note": "uses p-10 only"}]})
        res = self._run("cross_product.py", [str(r_dir), str(r_dir2), "--shared-facts", str(sf)])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        by_direct = {row["flow"]: row for row in data["shared_direct_flows"]}
        by_net = {row["flow"]: row for row in data["shared_network_flows"]}
        # Per 1 MJ output: direct elec = 200/1000 = 0.2 MJ; waste = 50/1000 = 0.05 kg; network coal = (30/10)*(0.72/3.6) = 0.6 kg
        self.assertAlmostEqual(by_direct["f-elec@01.00.000"]["amount_per_demand"][str(r_dir)], 0.2, places=9)
        self.assertAlmostEqual(by_direct["f-waste@01.00.000"]["amount_per_demand"][str(r_dir)], 0.05, places=9)
        self.assertNotIn("f-coal@01.00.000", by_direct)
        self.assertAlmostEqual(by_net["f-coal@01.00.000"]["amount_per_demand"][str(r_dir)], 0.6, places=9)
        self.assertIn("p-1@01.00.000", data["shared_facts_crosswalk"]["unregistered_shared_processes"])
        self.assertNotIn("p-10@01.00.000", data["shared_facts_crosswalk"]["unregistered_shared_processes"])
        sp_by_id = {sp["process"]: sp for sp in data["shared_processes"]}
        self.assertEqual(sp_by_id["p-10@01.00.000"]["case_count"], 2)
        self.assertEqual(sp_by_id["p-10@01.00.000"]["products"], [])
        self.assertEqual(sp_by_id["p-10@01.00.000"]["product_count"], 0)
        plan_sp = self.root / "plan_sp.json"
        _write_json(
            plan_sp,
            {
                "expected_models": [
                    {"directory": "real_scale", "product": "P1", "stage": "A1-A3"},
                    {"directory": "real_scale_2", "product": "P2", "stage": "A1-A3"},
                ]
            },
        )
        res_plan = self._run("cross_product.py", ["--root", str(self.root), "--plan", str(plan_sp)])
        self.assertEqual(res_plan.returncode, 0, res_plan.stderr)
        sp_plan = {sp["process"]: sp for sp in json.loads(res_plan.stdout)["shared_processes"]}
        self.assertEqual(sp_plan["p-10@01.00.000"]["products"], ["P1", "P2"])
        self.assertEqual(sp_plan["p-10@01.00.000"]["product_count"], 2)
        md_plan = self._run("cross_product.py", ["--root", str(self.root), "--plan", str(plan_sp), "--markdown"])
        self.assertEqual(md_plan.returncode, 0, md_plan.stderr)
        self.assertIn("## Shared Processes", md_plan.stdout)
        self.assertIn("| `p-10@01.00.000` | 2 | 2 |", md_plan.stdout)

        # Mixed reference units (m2 vs MJ) omit ratios in BOTH cross_product.py and diff_models.py runs
        m2_dir = _make_run(self.root / "unit_m2", ref_unit="m2", elec_amount=10.0, waste_amount=2.0)
        mj_dir = _make_run(self.root / "unit_mj", ref_unit="MJ", elec_amount=20.0, waste_amount=4.0)
        cp_mix = self._run("cross_product.py", [str(m2_dir), str(mj_dir)])
        self.assertEqual(cp_mix.returncode, 0, cp_mix.stderr)
        cm = json.loads(cp_mix.stdout)
        self.assertFalse(cm["comparability"]["comparable_per_demand"])
        self.assertIn("mixed_reference_units", cm["comparability"]["demand_omitted_reason"])
        for row in cm["shared_direct_flows"]:
            self.assertIsNone(row["min_max_ratio_per_demand"])
            self.assertIsNotNone(row["ratio_omitted_reason_per_demand"])

        dm_mix = self._run("diff_models.py", ["runs", str(m2_dir), str(mj_dir)])
        self.assertEqual(dm_mix.returncode, 0, dm_mix.stderr)
        dm = json.loads(dm_mix.stdout)
        self.assertFalse(dm["lcia_diff"]["comparable"])
        self.assertIsNone(dm["summary"]["changed_axes"])
        self.assertIsNone(dm["lcia_diff"]["axes"]["gwp"]["delta"])
        # --force-delta explicitly overrides omission
        dm_force = self._run("diff_models.py", ["runs", str(m2_dir), str(mj_dir), "--force-delta"])
        self.assertEqual(dm_force.returncode, 0, dm_force.stderr)
        df = json.loads(dm_force.stdout)
        self.assertTrue(df["lcia_diff"]["deltas_forced"])
        self.assertIsNotNone(df["lcia_diff"]["axes"]["gwp"]["delta"])

        # Duplicate run paths rejected
        dup = self._run("cross_product.py", [str(r_dir), str(r_dir)])
        self.assertNotEqual(dup.returncode, 0)

        # Symlinked output/ subdirectory rejected by both tools
        sym_run = self.root / "sym_out_run"
        sym_run.mkdir()
        (sym_run / "output").symlink_to(r_dir / "output")
        self.assertNotEqual(self._run("cross_product.py", [str(sym_run), str(r_dir)]).returncode, 0)
        self.assertNotEqual(self._run("diff_models.py", ["runs", str(sym_run), str(r_dir)]).returncode, 0)

    def test_diff_models_root_alignment_unit_passthrough_and_cross_uuid_process(self):
        # 1. Single-factor scenario cloning root with a new UUID + 1:1 stage pass-through edge (A[i,j]==1.0)
        base = _make_run(self.root / "sf_base", ref_proc_id="p-root-base", elec_amount=1.0, waste_amount=10.0)
        ex_other = [
            {"id": "1", "flow": {"id": "f-ref", "version": "01.00.000"}, "direction": "Output", "unit": "unit", "kind": "Product flow", "amount": 1.0},
            {"id": "2", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 1.0},
            {"id": "3", "flow": {"id": "f-waste", "version": "01.00.000"}, "direction": "Output", "unit": "kg", "kind": "Waste flow", "amount": 10.0},
            {"id": "4", "flow": {"id": "f-crate", "version": "01.00.000"}, "direction": "Input", "unit": "kg", "kind": "Product flow", "amount": 3095.0},
        ]
        other = _make_run(self.root / "sf_other", ref_proc_id="p-root-cloned", exchanges=ex_other, elec_amount=1.0, waste_amount=10.0)
        res = self._run("diff_models.py", ["runs", str(base), str(other)])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["summary"]["root_process_identity_changed"])
        ra = data["model_diff"]["root_alignment"]
        self.assertTrue(ra["root_process_identity_changed"])
        self.assertEqual(ra["retained_unchanged_count"], 3)
        self.assertEqual(ra["added_count"], 1)
        self.assertEqual(ra["added"][0]["flow"], "f-crate@01.00.000")
        self.assertEqual(data["summary"]["other_unit_pass_through_edges"], 1)
        self.assertEqual(data["model_diff"]["unit_pass_through_edges"]["other"][0]["supplier"], "p-sup@01.00.000")
        md = self._run("diff_models.py", ["runs", str(base), str(other), "--markdown"])
        self.assertIn("Root process identity changed", md.stdout)
        self.assertIn("1:1 unit pass-through edges", md.stdout)

        # 2. Cross-UUID single-file process diff catches RSD95 bump on retained exchanges
        p_base = self.root / "proc_base.json"
        p_scen = self.root / "proc_scen.json"
        _write_json(
            p_base,
            _make_tidas_process(
                "aaaa1111-1111-4111-8111-111111111111",
                "01.00.000",
                [
                    _ex("1", "f-steel", "Input", "1000", "Steel", rsd="29.12"),
                    _ex("2", "f-cu", "Input", "500", "Copper", rsd="29.12"),
                ],
            ),
        )
        _write_json(
            p_scen,
            _make_tidas_process(
                "bbbb2222-2222-4222-8222-222222222222",
                "01.00.000",
                [
                    _ex("1", "f-steel", "Input", "1000", "Steel", rsd="34.98"),
                    _ex("2", "f-cu", "Input", "500", "Copper", rsd="34.98"),
                    _ex("3", "f-crate", "Input", "3095", "Wood crate", rsd="34.98"),
                ],
            ),
        )
        pres = self._run("diff_models.py", ["processes", str(p_base), str(p_scen)])
        self.assertEqual(pres.returncode, 0, pres.stderr)
        pdata = json.loads(pres.stdout)
        self.assertEqual(pdata["summary"]["uuid_changed_pairs"], 1)
        self.assertEqual(pdata["summary"]["uncertainty_changed_without_amount_change"], 2)
        self.assertEqual(pdata["summary"]["added_exchanges"], 1)
        self.assertEqual(pdata["version_changes"], [])
        self.assertEqual(pdata["in_place_same_version_edits"], [])
        self.assertEqual(pdata["comment_or_uncertainty_only_changes"][0]["base_uncertainty"]["relativeStandardDeviation95In"], 29.12)
        self.assertEqual(pdata["comment_or_uncertainty_only_changes"][0]["other_uncertainty"]["relativeStandardDeviation95In"], 34.98)
        pmd = self._run("diff_models.py", ["processes", str(p_base), str(p_scen), "--markdown"])
        self.assertIn("UUID-changed single-file pair", pmd.stdout)
        self.assertIn("Uncertainty changed without amount change: `2`", pmd.stdout)

        # 3. Cross-UUID different version does not fabricate version_changes, and removed_exchanges preserves base_uuid
        p_scen_v2 = self.root / "proc_scen_v2.json"
        _write_json(
            p_scen_v2,
            _make_tidas_process(
                "cccc3333-3333-4333-8333-333333333333",
                "01.01.000",
                [_ex("1", "f-steel", "Input", "1000", "Steel", rsd="29.12")],
            ),
        )
        pres2 = self._run("diff_models.py", ["processes", str(p_base), str(p_scen_v2)])
        self.assertEqual(pres2.returncode, 0, pres2.stderr)
        pdata2 = json.loads(pres2.stdout)
        self.assertEqual(pdata2["version_changes"], [])
        self.assertEqual(pdata2["removed_exchanges"][0]["process_uuid"], "aaaa1111-1111-4111-8111-111111111111")

        # 4. Flat layout with calc_lcia.json (lca-delivery-pkg/1) & duplicate-exchange redistribution detection
        dup_a = _make_run(
            self.root / "dup_a",
            ref_proc_id="p-dup-a",
            exchanges=[
                {"id": "1", "flow": {"id": "f-ref", "version": "01.00.000"}, "direction": "Output", "unit": "unit", "kind": "Product flow", "amount": 1.0},
                {"id": "2", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 10.0},
                {"id": "3", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 5.0},
            ],
            elec_amount=15.0,
        )
        dup_b = _make_run(
            self.root / "dup_b",
            ref_proc_id="p-dup-b",
            exchanges=[
                {"id": "1", "flow": {"id": "f-ref", "version": "01.00.000"}, "direction": "Output", "unit": "unit", "kind": "Product flow", "amount": 1.0},
                {"id": "2", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 7.0},
                {"id": "3", "flow": {"id": "f-elec", "version": "01.00.000"}, "direction": "Input", "unit": "MJ", "kind": "Product flow", "amount": 8.0},
            ],
            elec_amount=15.0,
        )
        # Convert flat lcia_25.json to calc_lcia.json to verify delivery-pkg flat layout fallback
        (dup_b / "lcia_25.json").rename(dup_b / "calc_lcia.json")
        rdup = self._run("diff_models.py", ["runs", str(dup_a), str(dup_b)])
        self.assertEqual(rdup.returncode, 0, rdup.stderr)
        ra_dup = json.loads(rdup.stdout)["model_diff"]["root_alignment"]
        self.assertTrue(ra_dup["root_uuid_changed"])
        self.assertEqual(ra_dup["amount_changed_count"], 1)
        self.assertEqual(ra_dup["retained_unchanged_count"], 1)
