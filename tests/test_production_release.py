import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import production_release as rel


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = p = Path(tmp.name)
        for d in ("runs/x/work", "trajectory/a", "trajectory/_files"):
            (p / d).mkdir(parents=True)
        ev_line = json.dumps(
            {"at": "2026-12-21T00:00:00Z", "event": "user", "text": "Synthetic task"}
        ).encode("utf-8") + b"\n"
        m = {
            "label": "a",
            "coverage": "visible-events",
            "count": 1,
            "tasks": ["x"],
            "events_sha256": hashlib.sha256(ev_line).hexdigest(),
            "children": [],
            "files": {},
        }
        (p / "trajectory/a/events.jsonl").write_bytes(ev_line)
        for k in ("prepared", "result", "lcia_25"):
            path = "runs/x/work/" + k + ".json"
            raw = json.dumps([k]).encode()
            h = hashlib.sha256(raw).hexdigest()
            (p / path).write_bytes(raw)
            (p / "trajectory/_files" / h).write_bytes(raw)
            m["files"][path] = h
        (p / "trajectory/a/manifest.json").write_text(json.dumps(m))
        (p / "report.md").write_text("synthetic record")
        self.plan = dict(
            tasks=dict(
                x=dict(
                    role="active",
                    reason="first",
                    products=["p"],
                    depends_on=[],
                    label="a",
                )
            ),
            products=[dict(id="p")],
            scope="factory",
            timeline=["a"],
            supplements=["report.md"],
        )

    def test_register_verified_release(self):
        p = self.p / "projects" / "synthetic"
        p.mkdir(parents=True)
        for name in ("runs", "trajectory", "report.md"):
            (self.p / name).rename(p / name)
        self.plan["aliases"] = ["合成板材厂", "合成板材厂"]
        h = rel.freeze(p, "v1", self.plan)
        receipt = p.parent / ".release-index/synthetic/v1.json"
        with self.assertRaises(ValueError):
            rel.verify_and_register(p, "v1", "0" * 64)
        self.assertFalse(receipt.exists())
        self.assertEqual(rel.verify_and_register(p, "v1", h, ["板材厂"]), h)
        saved = receipt.read_bytes()
        self.assertEqual(
            rel.read(receipt),
            dict(
                schema="lca-handoff/1",
                project="synthetic",
                version="v1",
                aliases=["合成板材厂", "板材厂"],
                sha256=h,
            ),
        )
        self.assertEqual(rel.verify_and_register(p, "v1", h), h)
        with self.assertRaises(ValueError):
            rel.verify_and_register(p, "v1", h, ["其他名称"])
        self.assertEqual(saved, receipt.read_bytes())

    def test_invalid_alias(self):
        for bad in ("bad", [" "], ["a/b"], ["a\\b"], [None], ["x\ny"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rel.assemble(self.p, {**self.plan, "aliases": bad})

    def test_absent_directory_survives_seal(self):
        self.plan["expected_models"] = [
            dict(
                label="a",
                directory="runs/x/work/absent",
                product="p",
                stage="stage-two",
                scenario="base",
            )
        ]
        h = rel.freeze(self.p, "v2", self.plan)
        self.assertEqual(rel.verify(self.p, "v2", h), h)
        warnings = rel.read(self.p / "releases/v2/delivery.json")["warnings"]
        self.assertEqual(warnings[0]["missing"], ["model_directory_or_prepared"])
        with self.assertRaises(ValueError):
            rel.assemble(
                self.p,
                {**self.plan, "expected_models": self.plan["expected_models"] * 2},
            )

    def test_product_without_explicit_model_manifest(self):
        self.assertEqual(
            rel.model_gaps(self.plan, []), [dict(product="p", missing=["native_model"])]
        )
        self.assertEqual(
            rel.model_gaps(
                self.plan,
                [dict(label="a", directory="p1", products=["p", "q"], missing=[])],
            ),
            [dict(product="p", missing=["product_mapping"])],
        )

    def test_seal(self):
        sha = rel.freeze(self.p, "v1", self.plan)
        self.assertEqual(rel.verify(self.p, "v1", sha), sha)
        self.assertEqual(
            rel.read(self.p / "releases/v1/models.json")[0]["layout"], "flat"
        )
        with self.assertRaises(ValueError):
            rel.freeze(self.p, "v1", self.plan)
        (self.p / "report.md").write_text("later change")
        self.assertEqual(rel.verify(self.p, "v1", sha), sha)
        (self.p / "releases/v1/supplements/report.md").write_text("changed")
        with self.assertRaises(ValueError):
            rel.verify(self.p, "v1", sha)

    def test_unarchived(self):
        (self.p / "runs/y").mkdir()
        self.assertEqual(rel.inventory(self.p)["unarchived"], ["y"])
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)

    def test_mutations(self):
        (self.p / "runs/x/work/result.json").write_text("{}")
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)
        self.plan["tasks"]["x"]["historical_basis"] = "selecting earlier delivery"
        sha = rel.freeze(self.p, "old", self.plan)
        next((self.p / "trajectory/_files").iterdir()).write_text("oops")
        with self.assertRaises(ValueError):
            rel.verify(self.p, "old", sha)

    def test_graph_and_bad_supplement(self):
        self.plan["tasks"]["x"]["depends_on"] = ["missing"]
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)
        self.plan["tasks"]["x"]["depends_on"] = []
        self.plan["supplements"] = ["session.json"]
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)

    def _make_model_triplet(self):
        ref = dict(id="mass", version="1")
        port = dict(instanceId="1", exchangeId="1")
        prepared = dict(
            modelHash="abc",
            model=dict(
                reference=port,
                instances=[
                    dict(
                        id="1",
                        process=ref,
                        exchanges=[
                            dict(id="1", unit="kg", flow=ref, direction="Output")
                        ],
                    )
                ],
                connections=[],
                cutoffs=[],
            ),
            numeric=dict(
                a=[[0]],
                b=[[1]],
                c=[[2.5]],
                views=[dict(port=port)],
                reference=dict(unit="kg", flow=ref),
                inventoryAxes=["air"],
                methodAxes=[dict(id="gwp100", unit="kg CO2e", version="01.00.000")],
                y=[1],
            ),
        )
        prep_bytes = json.dumps(prepared).encode()
        result = dict(
            modelHash="abc",
            preparedArtifactSha256=hashlib.sha256(prep_bytes).hexdigest(),
            completeLciaScores=True,
            x=[1],
            g=[1],
            h=[2.5],
        )
        lcia = dict(
            count=1,
            items=[dict(id="gwp100", unit="kg CO2e", version="01.00.000", amount=2.5)],
        )
        return prep_bytes, json.dumps(result).encode(), json.dumps(lcia).encode()

    def test_export_package_native_flat_rights_history_and_hygiene(self):
        from production_audit import hygiene_scan

        proj = self.p / "projects" / "acme"
        for d in (
            "enterprise/sources",
            "runs/t_nat/work/m1/output",
            "runs/t_flat/work/m2",
            "trajectory/t0",
            "trajectory/_files",
            "self_eval",
        ):
            (proj / d).mkdir(parents=True)
        (proj / "brief.md").write_text("Acme full lifecycle scope\n", encoding="utf-8")
        (proj / "self_eval/check.json").write_text(json.dumps({"ok": True}), encoding="utf-8")

        prep_b, res_b, lcia_b = self._make_model_triplet()
        pub_ev = b"Public EPD table excerpt\n"
        restricted_ev = b"NDA supplier bill of materials\n"
        restricted_sha = hashlib.sha256(restricted_ev).hexdigest()
        ev_reg = json.dumps(
            {
                "schema": "lca-evidence-registry/1",
                "sources": [
                    {
                        "id": "src-public",
                        "path": "enterprise/sources/public.md",
                        "sha256": hashlib.sha256(pub_ev).hexdigest(),
                        "evidence_level": "E1",
                        "external_upload_allowed": True,
                    },
                    {
                        "id": "src-nda",
                        "path": "enterprise/sources/nda_bom.pdf",
                        "sha256": restricted_sha,
                        "evidence_level": "E1",
                        "external_upload_allowed": False,
                    },
                ],
            }
        ).encode()

        archived_files = {
            "runs/t_nat/work/m1/output/prepared.json": prep_b,
            "runs/t_nat/work/m1/output/result.json": res_b,
            "runs/t_nat/work/m1/calc_lcia.json": lcia_b,
            "runs/t_flat/work/m2/prepared.json": prep_b,
            "runs/t_flat/work/m2/result.json": res_b,
            "runs/t_flat/work/m2/lcia_25.json": lcia_b,
            "enterprise/sources/public.md": pub_ev,
            "enterprise/sources/nda_bom.pdf": restricted_ev,
            "enterprise/evidence-registry.json": ev_reg,
        }
        manifest_files = {}
        for rel_path, content in archived_files.items():
            dst = proj / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(content)
            h = hashlib.sha256(content).hexdigest()
            (proj / "trajectory/_files" / h).write_bytes(content)
            manifest_files[rel_path] = h

        fake_tok = "sk-" + "x" * 24
        raw_events = [
            {
                "event": "user",
                "text": f"Check /Users/alice/docs/bom.xlsx with token {fake_tok}",
                "session": "main-1",
                "at": "2026-12-21T01:00:00Z",
                "turn": "t1",
            },
            {
                "event": "user",
                "text": "<SYSTEM_MESSAGE>hidden prompt</SYSTEM_MESSAGE>",
                "session": "main-1",
                "at": "2026-12-21T01:00:01Z",
                "turn": "t1",
            },
            {
                "event": "assistant",
                "text": "Completed model calculation.",
                "session": "child-1",
                "at": "2026-12-21T01:01:00Z",
                "turn": "t2",
            },
            {
                "event": "tool_call",
                "name": "read_file",
                "call": "c-1",
                "session": "main-1",
                "at": "2026-12-21T01:02:00Z",
                "turn": "t2",
                "evidence": {"parameters": {"file": "/home/bob/input.json"}},
            },
        ]
        ev_bytes = "".join(json.dumps(r) + "\n" for r in raw_events).encode()
        ev_sha = hashlib.sha256(ev_bytes).hexdigest()
        (proj / "trajectory/t0/events.jsonl").write_bytes(ev_bytes)
        (proj / "trajectory/t0/manifest.json").write_text(
            json.dumps(
                {
                    "label": "t0",
                    "created": "2026-12-21T01:05:00Z",
                    "count": len(raw_events),
                    "tasks": ["t_nat", "t_flat"],
                    "events_sha256": ev_sha,
                    "children": [{"task": "t_flat", "session": "child-1"}],
                    "files": manifest_files,
                }
            ),
            encoding="utf-8",
        )
        (proj / "summary.md").write_text("Clean supplement\n", encoding="utf-8")

        plan = {
            "release": {"project": "acme", "version": "v1", "owner": "lead", "limitations": "synthetic"},
            "aliases": ["测试企业有限公司"],
            "scope": "2025 cradle-to-grave multi-product LCA",
            "products": [{"id": "P_nat", "unit": "kg"}, {"id": "P_flat", "unit": "kg"}],
            "declared_claims": [{"id": "c1", "statement": "P_nat GWP100 = 2.5 kg CO2e/kg"}],
            "tasks": {
                "t_nat": {
                    "role": "active",
                    "label": "t0",
                    "products": ["P_nat"],
                    "depends_on": [],
                    "reason": "native model",
                },
                "t_flat": {
                    "role": "active",
                    "label": "t0",
                    "products": ["P_flat"],
                    "depends_on": [],
                    "reason": "flat model",
                },
            },
            "expected_models": [
                {
                    "label": "t0",
                    "directory": "runs/t_nat/work/m1",
                    "product": "P_nat",
                    "stage": "A1-C4",
                    "scenario": "baseline",
                    "role": "baseline",
                    "revision": "v1",
                },
                {
                    "label": "t0",
                    "directory": "runs/t_flat/work/m2",
                    "product": "P_flat",
                    "stage": "A1-C4",
                    "scenario": "baseline",
                    "role": "baseline",
                    "revision": "v1",
                },
            ],
            "materials": ["t0"],
            "timeline": ["t0"],
            "supplements": ["summary.md"],
        }
        release_sha = rel.freeze(proj, "v1", plan)
        out_dir = self.p / "exported_v1"
        summary = rel.export_package(
            proj,
            "v1",
            out_dir,
            boundary="cradle-to-grave",
            indicators=["EF3.1-25"],
            background_db={"name": "tiangong-ef31", "snapshot": "2026-12"},
            include_self_eval=False,
        )
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["models"], 2)
        self.assertEqual(summary["excluded_restricted"], 1)

        # Verify manifest fields
        mf = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf["schema"], "lca-delivery-pkg/1")
        self.assertEqual(mf["company"], "测试企业有限公司")
        self.assertEqual(mf["project"], "acme")
        self.assertEqual(mf["version"], "v1")
        self.assertEqual(mf["branch"], "workbench-icml")
        self.assertEqual(mf["boundary"], "cradle-to-grave")
        self.assertEqual(mf["indicators"], ["EF3.1-25"])
        self.assertEqual(mf["background_db"], {"name": "tiangong-ef31", "snapshot": "2026-12"})
        self.assertEqual(mf["release_sha256"], release_sha)
        self.assertEqual(
            mf["declared_claims"],
            [
                {
                    "id": "c1",
                    "claim_text": "P_nat GWP100 = 2.5 kg CO2e/kg",
                    "products": ["P_nat", "P_flat"],
                }
            ],
        )
        self.assertEqual(mf["history"]["events"], "history/events.jsonl")
        self.assertEqual(mf["history"]["raw_session_sha256"]["t0"], ev_sha)

        # Verify both native & flat normalized to models/<case>/{prepared,result,calc_lcia}.json
        self.assertEqual(len(mf["models"]), 2)
        for m_row in mf["models"]:
            mdir = out_dir / m_row["directory"]
            for fn in ("prepared.json", "result.json", "calc_lcia.json"):
                self.assertTrue((mdir / fn).is_file())

        # Verify restricted file excluded and audited; self_eval excluded by default
        self.assertTrue((out_dir / "evidence/enterprise/sources/public.md").is_file())
        self.assertFalse((out_dir / "evidence/enterprise/sources/nda_bom.pdf").exists())
        self.assertFalse((out_dir / "self_eval").exists())
        excl = json.loads((out_dir / "notes/excluded_restricted_sources.json").read_text(encoding="utf-8"))
        self.assertEqual(excl["excluded"][0]["sha256"], restricted_sha)
        self.assertEqual(excl["excluded"][0]["reason"], "external_upload_allowed=false")

        # Verify sanitized history/events.jsonl
        hist_text = (out_dir / "history/events.jsonl").read_text(encoding="utf-8")
        for forbidden in ("/Users/alice/", "/home/bob/", fake_tok, "hidden prompt"):
            self.assertNotIn(forbidden, hist_text)
        hist_rows = [json.loads(line) for line in hist_text.splitlines() if line.strip()]
        self.assertEqual(len(hist_rows), 3)
        self.assertEqual(
            set(hist_rows[0].keys()),
            {"at", "actor", "kind", "text", "tool", "call", "turn", "version", "evidence", "session"},
        )
        self.assertEqual(hist_rows[0]["session"], "s1")
        self.assertEqual(hist_rows[1]["actor"], "subagent")
        self.assertEqual(hist_rows[2]["actor"], "tool")

        # Entire package passes hygiene_scan
        self.assertTrue(hygiene_scan(out_dir, registry_path=proj / "enterprise/evidence-registry.json")["ok"])

        # Refuses overwrite
        with self.assertRaisesRegex(ValueError, "already exists"):
            rel.export_package(proj, "v1", out_dir, boundary="cradle-to-grave", indicators=["EF3.1-25"])

        # include_self_eval=True includes self_eval cleanly
        out_se = self.p / "exported_v1_se"
        rel.export_package(proj, "v1", out_se, boundary="cradle-to-grave", indicators=["EF3.1-25"], include_self_eval=True)
        self.assertTrue((out_se / "self_eval/project/check.json").is_file())

        # Leaky self_eval aborts export atomically before rename!
        (proj / "self_eval/leak.txt").write_text("Leaked /Users/alice/secret.txt\n", encoding="utf-8")
        out_bad = self.p / "exported_v1_bad"
        with self.assertRaisesRegex(ValueError, "hygiene scan failed"):
            rel.export_package(proj, "v1", out_bad, boundary="cradle-to-grave", indicators=["EF3.1-25"], include_self_eval=True)
        self.assertFalse(out_bad.exists())

        # Verify CLI export-pkg end-to-end
        import os
        import subprocess
        import sys

        out_cli = self.p / "exported_v1_cli"
        bin_dir = Path(__file__).resolve().parents[1] / "infra/bin"
        env = {**os.environ, "TIANGONG_LCA_PROJECTS_DIR": str(self.p / "projects")}
        proc = subprocess.run(
            [
                sys.executable,
                str(bin_dir / "production_release.py"),
                "export-pkg",
                "acme",
                "v1",
                "--out",
                str(out_cli),
                "--boundary",
                "cradle-to-gate",
                "--indicator",
                "EF3.1-25",
                "--indicator",
                "GWP100",
                "--background-db-name",
                "tiangong-ef31",
                "--background-db-snapshot",
                "2026-12",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli_mf = json.loads((out_cli / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(cli_mf["boundary"], "cradle-to-gate")
        self.assertEqual(cli_mf["indicators"], ["EF3.1-25", "GWP100"])
        self.assertEqual(cli_mf["background_db"], {"name": "tiangong-ef31", "snapshot": "2026-12"})

        # M3: WORKBENCH_WORKER=1 must block export-pkg
        out_worker = self.p / "exported_v1_worker"
        proc_worker = subprocess.run(
            [
                sys.executable,
                str(bin_dir / "production_release.py"),
                "export-pkg",
                "acme",
                "v1",
                "--out",
                str(out_worker),
            ],
            capture_output=True,
            text=True,
            env={**env, "WORKBENCH_WORKER": "1"},
        )
        self.assertNotEqual(proc_worker.returncode, 0)
        self.assertIn("only the responsible main session may deliver", proc_worker.stderr)
        self.assertFalse(out_worker.exists())

    def test_export_package_values_plan_fallbacks_case_id_claims_and_symlink_safety(self):
        import os
        import re
        import subprocess
        import sys

        proj = self.p / "projects" / "beta"
        for d in (
            "enterprise/sources",
            "runs/t_long/work/m_a",
            "runs/t_long/work/m_b",
            "runs/t_multi/work/m_shared",
            "runs/t_multi/work/m_aborted/output",
            "trajectory/t0",
            "trajectory/_files",
        ):
            (proj / d).mkdir(parents=True)
        (proj / "brief.md").write_text("Beta multi-product scope\n", encoding="utf-8")

        prep_b, res_b, lcia_b = self._make_model_triplet()
        values_b = json.dumps(
            {"gwp100": {"version": "01.00.000", "unit": "kg CO2e", "amount": 2.5, "terms": []}}
        ).encode()
        archived_files = {
            "runs/t_long/work/m_a/prepared.json": prep_b,
            "runs/t_long/work/m_a/result.json": res_b,
            "runs/t_long/work/m_a/lcia_25.json": lcia_b,
            "runs/t_long/work/m_a/values.json": values_b,
            "runs/t_long/work/m_b/prepared.json": prep_b,
            "runs/t_long/work/m_b/result.json": res_b,
            "runs/t_long/work/m_b/lcia_25.json": lcia_b,
            "runs/t_multi/work/m_shared/prepared.json": prep_b,
            "runs/t_multi/work/m_shared/result.json": res_b,
            "runs/t_multi/work/m_shared/lcia_25.json": lcia_b,
            "runs/t_multi/work/m_shared/values.json": values_b,
            "runs/t_multi/work/m_shared/contributions.json": b'{"items": []}\n',
            "runs/t_multi/work/m_aborted/output/prepared.json": prep_b,
            "runs/t_multi/work/m_aborted/output/result.json": res_b,
        }
        manifest_files = {}
        for rel_path, content in archived_files.items():
            dst = proj / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(content)
            h = hashlib.sha256(content).hexdigest()
            (proj / "trajectory/_files" / h).write_bytes(content)
            manifest_files[rel_path] = h

        ev_sha = hashlib.sha256(b"").hexdigest()
        (proj / "trajectory/t0/events.jsonl").write_bytes(b"")
        (proj / "trajectory/t0/manifest.json").write_text(
            json.dumps(
                {
                    "label": "t0",
                    "created": "2026-12-21T01:05:00Z",
                    "count": 0,
                    "tasks": ["t_long", "t_multi"],
                    "events_sha256": ev_sha,
                    "children": [],
                    "files": manifest_files,
                }
            ),
            encoding="utf-8",
        )

        long_prod = "P_" + "A" * 50
        long_stage = "stage_" + "B" * 40
        long_scen = "scenario_" + "C" * 40
        plan = {
            "release": {
                "project": "beta",
                "version": "v1",
                "owner": "lead",
                "limitations": "multi-product unmapped model kept for test",
            },
            "scope": "2025 beta scope",
            "boundary": "cradle-to-gate",
            "indicators": ["EF3.1-25", "GWP100"],
            "background_db": {"name": "tiangong-ef31", "snapshot": "2026-11"},
            "branch": "custom-branch",
            "products": [{"id": long_prod}, {"id": "P2"}, {"id": "P3"}],
            "declared_claims": [
                {"id": "q1", "question": "What is P2 footprint?", "products": ["P2"]},
                {"id": "s1", "statement": "Portfolio scope claim"},
            ],
            "tasks": {
                "t_long": {
                    "role": "active",
                    "label": "t0",
                    "products": [long_prod],
                    "depends_on": [],
                    "reason": "long case ids",
                },
                "t_multi": {
                    "role": "active",
                    "label": "t0",
                    "products": ["P2", "P3"],
                    "depends_on": [],
                    "reason": "multi-product shared model",
                },
            },
            "expected_models": [
                {
                    "label": "t0",
                    "directory": "runs/t_long/work/m_a",
                    "product": long_prod,
                    "stage": long_stage,
                    "scenario": long_scen,
                    "role": "baseline",
                    "values": "runs/t_long/work/m_a/values.json",
                },
                {
                    "label": "t0",
                    "directory": "runs/t_long/work/m_b",
                    "product": long_prod,
                    "stage": long_stage,
                    "scenario": long_scen,
                    "role": "alternative",
                },
            ],
            "timeline": [],
            "timeline_limitation": "handoff-only capture without raw session logs",
        }
        rel.freeze(proj, "v1", plan)

        # 1. CLI export-pkg with NO explicit overrides falls back to plan fields
        out_plan = self.p / "exported_beta_plan"
        bin_dir = Path(__file__).resolve().parents[1] / "infra/bin"
        env = {**os.environ, "TIANGONG_LCA_PROJECTS_DIR": str(self.p / "projects")}
        proc = subprocess.run(
            [
                sys.executable,
                str(bin_dir / "production_release.py"),
                "export-pkg",
                "beta",
                "v1",
                "--out",
                str(out_plan),
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        mf = json.loads((out_plan / "manifest.json").read_text(encoding="utf-8"))

        # M2.1: plan fallbacks used
        self.assertEqual(mf["boundary"], "cradle-to-gate")
        self.assertEqual(mf["indicators"], ["EF3.1-25", "GWP100"])
        self.assertEqual(mf["background_db"], {"name": "tiangong-ef31", "snapshot": "2026-11"})
        self.assertEqual(mf["branch"], "custom-branch")

        # M2.2: timeline_limitation preserved even with empty timeline
        self.assertEqual(
            mf["history"],
            {"limitation": "handoff-only capture without raw session logs"},
        )
        self.assertFalse((out_plan / "history").exists())

        # M2.3: case_id truncated to <= 80 base and <= 90 total (including _2 suffix)
        # Default export with non-empty expected_models excludes unassigned t_multi/m_shared (no fake P2/baseline/v1)
        ident_re = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,89}")
        self.assertEqual(len(mf["models"]), 2)
        for m_row in mf["models"]:
            self.assertLessEqual(len(m_row["case"]), 90)
            self.assertRegex(m_row["case"], ident_re)
        long_rows = [r for r in mf["models"] if r["product"] == long_prod]
        self.assertEqual(len(long_rows), 2)
        self.assertLessEqual(len(long_rows[0]["case"]), 80)
        self.assertTrue(long_rows[1]["case"].endswith("_2"))
        self.assertLessEqual(len(long_rows[1]["case"]), 82)
        excl_un = json.loads((out_plan / "notes/excluded_unassigned_models.json").read_text(encoding="utf-8"))
        self.assertEqual(excl_un["schema"], "lca-excluded-unassigned-models/1")
        excl_by_dir = {e["directory"]: e for e in excl_un["excluded"]}
        self.assertEqual(
            set(excl_by_dir.keys()),
            {"runs/t_multi/work/m_shared", "runs/t_multi/work/m_aborted"},
        )
        self.assertIn(
            "runs/t_multi/work/m_aborted/calc_lcia.json",
            excl_by_dir["runs/t_multi/work/m_aborted"].get("missing", []),
        )
        for leaked in (
            "evidence/runs/t_multi/work/m_shared/prepared.json",
            "evidence/runs/t_multi/work/m_shared/values.json",
            "evidence/runs/t_multi/work/m_shared/contributions.json",
            "evidence/runs/t_multi/work/m_aborted/output/prepared.json",
            "evidence/runs/t_multi/work/m_aborted/output/result.json",
        ):
            self.assertFalse((out_plan / leaked).exists(), f"leaked into evidence: {leaked}")

        # H3: values path included when values.json written, omitted otherwise
        with_vals = [r for r in long_rows if r["role"] == "baseline"][0]
        without_vals = [r for r in long_rows if r["role"] == "alternative"][0]
        self.assertEqual(with_vals["values"], f"models/{with_vals['case']}/values.json")
        self.assertTrue((out_plan / with_vals["values"]).is_file())
        self.assertNotIn("values", without_vals)

        # Opt-in --include-unassigned-models exports m_shared honestly labeled unassigned (never fake baseline/v1)
        out_inc = self.p / "exported_beta_with_unassigned"
        proc_inc = subprocess.run(
            [
                sys.executable,
                str(bin_dir / "production_release.py"),
                "export-pkg",
                "beta",
                "v1",
                "--out",
                str(out_inc),
                "--include-unassigned-models",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc_inc.returncode, 0, proc_inc.stderr)
        mf_inc = json.loads((out_inc / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(mf_inc["models"]), 3)
        multi_row = [r for r in mf_inc["models"] if r["product"] != long_prod][0]
        self.assertEqual(multi_row["product"], "P2")
        self.assertNotIn(",", multi_row["product"])
        self.assertEqual(multi_row["candidate_products"], ["P2", "P3"])
        self.assertEqual(multi_row["stage"], "unassigned")
        self.assertEqual(multi_row["scenario"], "unassigned")
        self.assertEqual(multi_row["role"], "unassigned")
        self.assertEqual(multi_row["revision"], "unassigned")
        self.assertTrue(multi_row["unassigned"])

        # Legacy plan with empty expected_models=[] exports available complete models honestly as unassigned
        plan_empty_exp = json.loads(json.dumps(plan))
        plan_empty_exp["release"]["version"] = "v3"
        plan_empty_exp["expected_models"] = []
        rel.freeze(proj, "v3", plan_empty_exp)
        out_legacy = self.p / "exported_beta_legacy_v3"
        res_leg = rel.export_package(proj, "v3", out_legacy, boundary="cradle-to-grave", indicators=["EF3.1-25"])
        self.assertEqual(res_leg["models"], 3)
        self.assertEqual(res_leg["excluded_unassigned"], 0)
        mf_leg = json.loads((out_legacy / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(all(r.get("unassigned") is True and r["role"] == "unassigned" for r in mf_leg["models"]))
        valid_prods = {long_prod, "P2", "P3"}
        self.assertTrue(all(r["product"] in valid_prods for r in mf_leg["models"]))

        # M2.5: declared_claims normalized cleanly
        self.assertEqual(
            mf["declared_claims"],
            [
                {"id": "q1", "claim_text": "What is P2 footprint?", "products": ["P2"]},
                {
                    "id": "s1",
                    "claim_text": "Portfolio scope claim",
                    "products": [long_prod, "P2", "P3"],
                },
            ],
        )

        # M2.1: explicit args override plan values
        out_override = self.p / "exported_beta_override"
        rel.export_package(
            proj,
            "v1",
            out_override,
            boundary="gate-to-gate",
            indicators=["GWP100"],
            background_db={"name": "override-db"},
            branch="override-branch",
        )
        mf_ov = json.loads((out_override / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf_ov["boundary"], "gate-to-gate")
        self.assertEqual(mf_ov["indicators"], ["GWP100"])
        self.assertEqual(mf_ov["background_db"], {"name": "override-db"})
        self.assertEqual(mf_ov["branch"], "override-branch")

        # No silent defaults for boundary/indicators; background_db and branch still default safely
        plan_defaults = {
            k: v
            for k, v in plan.items()
            if k not in ("boundary", "indicators", "background_db", "branch")
        }
        plan_defaults["release"] = {**plan["release"], "version": "v2"}
        rel.freeze(proj, "v2", plan_defaults)
        out_def = self.p / "exported_beta_defaults"
        with self.assertRaisesRegex(ValueError, "boundary is required"):
            rel.export_package(proj, "v2", out_def)
        with self.assertRaisesRegex(ValueError, "boundary is required"):
            rel.export_package(proj, "v2", out_def, indicators=["EF3.1-25"])
        with self.assertRaisesRegex(ValueError, "indicators are required"):
            rel.export_package(proj, "v2", out_def, boundary="cradle-to-gate")
        self.assertFalse(out_def.exists())
        rel.export_package(proj, "v2", out_def, boundary="cradle-to-gate", indicators=["EF3.1-25"])
        mf_def = json.loads((out_def / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf_def["boundary"], "cradle-to-gate")
        self.assertEqual(mf_def["indicators"], ["EF3.1-25"])
        self.assertEqual(mf_def["background_db"], {})
        self.assertEqual(mf_def["branch"], "workbench-icml")

        # M2.5: invalid declared_claims rejected
        for bad_claims in (
            [{"id": "", "claim_text": "missing id"}],
            [{"id": "c1", "question": "   "}],
            [{"id": "c1", "claim_text": "ok", "products": ["UNKNOWN"]}],
            [{"id": "c1", "claim_text": "ok", "products": []}],
        ):
            with self.subTest(bad_claims=bad_claims), self.assertRaises(ValueError):
                rel._normalize_declared_claims(bad_claims, ["P1", "P2"])

        # M6 (part 4): _collect_restricted_registry rejects symlinked enterprise/ and registry
        ext_ent = self.p / "external_ent"
        ext_ent.mkdir()
        (ext_ent / "evidence-registry.json").write_text(
            json.dumps({"schema": "lca-evidence-registry/1", "sources": []}),
            encoding="utf-8",
        )
        sym_proj = self.p / "sym_proj"
        sym_proj.mkdir()
        (sym_proj / "enterprise").symlink_to(ext_ent)
        with self.assertRaisesRegex(ValueError, "symlink"):
            rel._collect_restricted_registry(sym_proj, {"files": {}})

        sym_reg_proj = self.p / "sym_reg_proj"
        (sym_reg_proj / "enterprise").mkdir(parents=True)
        (sym_reg_proj / "enterprise/evidence-registry.json").symlink_to(
            ext_ent / "evidence-registry.json"
        )
        with self.assertRaisesRegex(ValueError, "symlink"):
            rel._collect_restricted_registry(sym_reg_proj, {"files": {}})

    def test_empty_handoff_only_timeline_requires_limitation_and_coordinator_actor(self):
        proj = self.p / "projects/empty_tl"
        for d in ("runs/t1/work/m1", "trajectory/h0", "trajectory/c0", "trajectory/_files"):
            (proj / d).mkdir(parents=True)
        m_files = {}
        ref = {"id": "p1", "version": "1"}
        port = {"instanceId": "1", "exchangeId": "1"}
        axis = {"id": "m", "version": "1", "unit": "u"}
        prep_bytes = json.dumps({
            "modelHash": "mh",
            "model": {
                "reference": port,
                "instances": [{"id": "1", "process": ref, "exchanges": [{"id": "1", "unit": "kg", "flow": ref, "direction": "Output"}]}],
                "connections": [],
                "cutoffs": [],
            },
            "numeric": {
                "a": [[0]], "b": [[1]], "c": [[2]],
                "views": [{"port": port}],
                "reference": {"unit": "kg", "flow": ref},
                "inventoryAxes": ["air"],
                "methodAxes": [axis],
                "y": [1],
            },
        }).encode("utf-8")
        res_bytes = json.dumps({
            "modelHash": "mh",
            "preparedArtifactSha256": hashlib.sha256(prep_bytes).hexdigest(),
            "completeLciaScores": True,
            "x": [1], "g": [1], "h": [2],
        }).encode("utf-8")
        lcia_bytes = json.dumps([{**axis, "amount": 2}]).encode("utf-8")
        for name, data in (
            ("prepared.json", prep_bytes),
            ("result.json", res_bytes),
            ("lcia_25.json", lcia_bytes),
        ):
            relp = f"runs/t1/work/m1/{name}"
            (proj / relp).write_bytes(data)
            h = hashlib.sha256(data).hexdigest()
            (proj / "trajectory/_files" / h).write_bytes(data)
            m_files[relp] = h

        # handoff-only (0 events) snapshot
        (proj / "trajectory/h0/events.jsonl").write_bytes(b"")
        (proj / "trajectory/h0/manifest.json").write_text(
            json.dumps({
                "label": "h0", "created": "2026-12-21T00:00:00Z", "coverage": "handoff-only",
                "count": 0, "tasks": ["t1"], "events_sha256": hashlib.sha256(b"").hexdigest(),
                "children": [], "files": m_files,
            }),
            encoding="utf-8",
        )
        base_plan = {
            "release": {"project": "empty_tl", "version": "v1", "owner": "lead", "limitations": "syn"},
            "scope": "syn", "boundary": "cradle-to-gate", "indicators": ["EF3.1-25"],
            "products": [{"id": "P1"}],
            "tasks": {"t1": {"role": "active", "label": "h0", "products": ["P1"], "depends_on": [], "reason": "r"}},
            "expected_models": [{"label": "h0", "directory": "runs/t1/work/m1", "product": "P1", "stage": "A1-A3", "scenario": "base", "role": "baseline"}],
            "timeline": ["h0"],
        }
        # Rejected when timeline_limitation is absent
        with self.assertRaisesRegex(ValueError, "timeline_limitation"):
            rel.freeze(proj, "v1", base_plan)

        # Succeeds with explicit timeline_limitation and records coverage + event_count
        lim_plan = {**base_plan, "timeline_limitation": "no raw log available"}
        rel.freeze(proj, "v1", lim_plan)
        out_lim = self.p / "exp_lim"
        rel.export_package(proj, "v1", out_lim)
        mf_lim = json.loads((out_lim / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf_lim["history"]["coverage"], "handoff-only")
        self.assertEqual(mf_lim["history"]["event_count"], 0)
        self.assertEqual(mf_lim["history"]["limitation"], "no raw log available")

        # Coordinator agent_message_in normalizes to actor="coordinator" and passes hygiene_scan
        ev = json.dumps({
            "at": "2026-12-21T00:01:00Z", "event": "agent_message_in",
            "sender": "5fb8b5fe-1638-4841-9cce-d4619ab08d7b",
            "text": "Proceed to batch 1", "session": "b21ea100-6508-4eac-825e-0e1eca924c28", "step": 0,
        }).encode("utf-8") + b"\n"
        (proj / "trajectory/c0/events.jsonl").write_bytes(ev)
        (proj / "trajectory/c0/manifest.json").write_text(
            json.dumps({
                "label": "c0", "created": "2026-12-21T00:01:00Z", "coverage": "visible-events",
                "count": 1, "tasks": ["t1"], "events_sha256": hashlib.sha256(ev).hexdigest(),
                "children": [], "files": m_files,
            }),
            encoding="utf-8",
        )
        coord_plan = {
            **base_plan,
            "release": {"project": "empty_tl", "version": "v2", "owner": "lead", "limitations": "syn"},
            "tasks": {"t1": {"role": "active", "label": "c0", "products": ["P1"], "depends_on": [], "reason": "r"}},
            "expected_models": [{"label": "c0", "directory": "runs/t1/work/m1", "product": "P1", "stage": "A1-A3", "scenario": "base", "role": "baseline"}],
            "timeline": ["c0"],
        }
        rel.freeze(proj, "v2", coord_plan)
        out_c = self.p / "exp_coord"
        rel.export_package(proj, "v2", out_c)
        mf_c = json.loads((out_c / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf_c["history"]["coverage"], "visible-events")
        self.assertEqual(mf_c["history"]["event_count"], 1)
        row = json.loads((out_c / "history/events.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(row["actor"], "coordinator")
        self.assertEqual(row["kind"], "agent_message_in")

        # Verify CLI check returns advisories & export-pkg warns on background_db divergence
        import os, subprocess, sys
        (proj / "project.json").write_text(json.dumps({"project": "empty_tl", "title": "syn"}), encoding="utf-8")
        (proj / "brief.md").write_text("syn\n", encoding="utf-8")
        plan_path = proj / "coord_plan.json"
        plan_path.write_text(json.dumps(coord_plan), encoding="utf-8")
        env = {**os.environ, "TIANGONG_LCA_PROJECTS_DIR": str(self.p / "projects")}
        chk = subprocess.run(
            [sys.executable, str(Path(rel.__file__).resolve()), "check", "empty_tl", str(plan_path)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self.assertTrue(json.loads(chk.stdout)["advisories"])
        self.assertIn("plan.background_db is not declared", chk.stderr)
        exp = subprocess.run(
            [
                sys.executable, str(Path(rel.__file__).resolve()),
                "export-pkg", "empty_tl", "v2", "--out", str(self.p / "exp_bg_adv"),
                "--background-db-name", "tiangong-2026.11",
            ],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(exp.returncode, 0, exp.stderr)
        self.assertIn("differs from frozen plan.background_db", exp.stderr)

    def test_plan_advisories_background_db_alignment(self):
        self.assertTrue(rel._plan_advisories({}))
        self.assertTrue(rel._plan_advisories({"background_db": {}}))
        self.assertEqual(
            rel._plan_advisories({"background_db": {"name": "tiangong-2026.11", "snapshot": "2026-12"}}),
            [],
        )

    def test_check_and_freeze_emit_non_blocking_advisories_for_rechecks_and_questions(self):
        import hashlib, os, subprocess, sys

        proj = self.p / "projects/adv_proj"
        proj.mkdir(parents=True)
        for sub in ("runs/t1/work/m1", "trajectory/h0", "trajectory/_files", "releases"):
            (proj / sub).mkdir(parents=True)
        (proj / "project.json").write_text(json.dumps({"project": "adv_proj", "title": "adv"}), encoding="utf-8")
        (proj / "brief.md").write_text("adv\n", encoding="utf-8")
        (proj / "runs/t1/task.json").write_text(json.dumps({"task_id": "t1", "request": "adv", "delivery": "candidate"}), encoding="utf-8")
        ref = {"id": "p", "version": "01.00.000"}
        axis = {"id": "climate", "version": "01.00.000", "unit": "kg CO2e"}
        prep_bytes = json.dumps({
            "modelHash": "mh",
            "model": {
                "reference": {"instanceId": "1", "exchangeId": "1"},
                "instances": [{"id": "1", "process": ref, "exchanges": [{"id": "1", "unit": "kg", "flow": ref, "direction": "Output"}]}],
                "connections": [],
                "cutoffs": [],
            },
            "numeric": {
                "a": [[0]], "b": [[1]], "c": [[2]],
                "views": [{"port": {"instanceId": "1", "exchangeId": "1"}}],
                "reference": {"unit": "kg", "flow": ref},
                "inventoryAxes": ["air"],
                "methodAxes": [axis],
                "y": [1],
            },
        }).encode("utf-8")
        res_bytes = json.dumps({
            "modelHash": "mh",
            "preparedArtifactSha256": hashlib.sha256(prep_bytes).hexdigest(),
            "completeLciaScores": True,
            "x": [1], "g": [1], "h": [2],
        }).encode("utf-8")
        lcia_bytes = json.dumps([{**axis, "amount": 2}]).encode("utf-8")
        vals_bytes = json.dumps({"climate": {"version": "01.00.000", "unit": "kg CO2e", "amount": 2, "terms": []}}).encode("utf-8")
        m_files = {}
        for name, data in (
            ("prepared.json", prep_bytes),
            ("result.json", res_bytes),
            ("lcia_25.json", lcia_bytes),
            ("values.json", vals_bytes),
        ):
            relp = f"runs/t1/work/m1/{name}"
            (proj / relp).write_bytes(data)
            h = hashlib.sha256(data).hexdigest()
            (proj / "trajectory/_files" / h).write_bytes(data)
            m_files[relp] = h
        (proj / "trajectory/h0/events.jsonl").write_bytes(b"")
        (proj / "trajectory/h0/manifest.json").write_text(
            json.dumps({
                "label": "h0", "created": "2026-12-23T00:00:00Z", "coverage": "handoff-only",
                "count": 0, "tasks": ["t1"], "events_sha256": hashlib.sha256(b"").hexdigest(),
                "children": [], "files": m_files,
            }),
            encoding="utf-8",
        )
        ent = proj / "enterprise"
        ent.mkdir()
        (ent / "shared-facts.json").write_text(
            json.dumps({
                "schema": "lca-shared-facts/1",
                "facts": [{
                    "id": "grid_ef",
                    "version": 2,
                    "value": "0.55",
                    "unit": "kg CO2e/kWh",
                    "products": ["P1", "P2"],
                    "source": "esg-2025",
                    "needs_recheck": {"P1": {"at": "2026-12-23T00:00:00Z", "reason": "shared_fact_updated", "version": 2}},
                }],
            }),
            encoding="utf-8",
        )
        (ent / "questions.md").write_text(
            "# 问题\n- [P1] 回收率假设尚未获得厂级数据\n## 已解决\n- [x] 已结事项\n",
            encoding="utf-8",
        )
        plan = {
            "release": {"project": "adv_proj", "version": "v1", "owner": "lead", "limitations": ""},
            "scope": "adv",
            "boundary": "cradle-to-gate",
            "indicators": ["EF3.1-25"],
            "background_db": {"name": "tiangong-ef31", "snapshot": "2026-12"},
            "products": [{"id": "P1"}],
            "tasks": {"t1": {"role": "active", "label": "h0", "products": ["P1"], "depends_on": [], "reason": "adv"}},
            "expected_models": [{
                "label": "h0", "directory": "runs/t1/work/m1", "product": "P1",
                "stage": "A1-A3", "scenario": "base", "role": "baseline",
                "values": "runs/t1/work/m1/values.json",
            }],
            "materials": [],
            "timeline": [],
            "timeline_limitation": "synthetic",
        }
        plan_path = proj / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        env = {**os.environ, "TIANGONG_LCA_PROJECTS_DIR": str(self.p / "projects")}
        chk = subprocess.run(
            [sys.executable, str(Path(rel.__file__).resolve()), "check", "adv_proj", str(plan_path)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(chk.returncode, 0, chk.stderr)
        chk_out = json.loads(chk.stdout)
        self.assertEqual(chk_out["warnings"], [])
        self.assertEqual(len(chk_out["advisories"]), 2)
        self.assertIn("grid_ef:P1@v2", chk.stderr)
        self.assertIn("enterprise/questions.md", chk.stderr)

        # freeze MUST still succeed with blank limitations (advisories never become a new gate)
        fz = subprocess.run(
            [sys.executable, str(Path(rel.__file__).resolve()), "freeze", "adv_proj", "v1", str(plan_path), "--owner", "lead"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(fz.returncode, 0, fz.stderr)
        self.assertIn("grid_ef:P1@v2", fz.stderr)
        self.assertIn("enterprise/questions.md", fz.stderr)
        self.assertTrue((proj / "releases/v1/delivery.json").is_file())

        # Structurally malformed shared-facts.json emits non-blocking advisory instead of raising
        mal_proj = self.p / "projects/mal_adv_proj"
        (mal_proj / "enterprise").mkdir(parents=True)
        (mal_proj / "enterprise/shared-facts.json").write_text(
            json.dumps({"schema": "lca-shared-facts/1", "facts": ["not-a-dict"]}),
            encoding="utf-8",
        )
        mal_adv = rel._plan_advisories({"background_db": {"name": "db"}}, mal_proj)
        self.assertEqual(len(mal_adv), 1)
        self.assertIn("could not inspect enterprise/shared-facts.json", mal_adv[0])

    def test_normalize_declared_claims_mirrors_claim_type_and_evidence_refs(self):
        norm = rel._normalize_declared_claims(
            [
                {
                    "id": "CLM-1",
                    "claim_text": "Comparison claim",
                    "products": ["p"],
                    "claim_type": "conditional_internal_comparison",
                    "evidence_refs": ["enterprise/sources/table.json"],
                }
            ],
            ["p"],
        )
        self.assertEqual(norm[0]["kind"], "conditional_internal_comparison")
        self.assertEqual(norm[0]["evidence_refs"], ["enterprise/sources/table.json"])
        with self.assertRaises(ValueError):
            rel._normalize_declared_claims(
                [{"id": "CLM-2", "claim_text": "bad", "products": ["p"], "evidence_refs": [""]}],
                ["p"],
            )
        with self.assertRaisesRegex(ValueError, "self_eval"):
            rel._normalize_declared_claims(
                [{"id": "CLM-3", "claim_text": "bad", "products": ["p"], "evidence_refs": ["self_eval/note.md"]}],
                ["p"],
            )

    def test_export_package_enterprise_files_tidas_conflicts_and_claim_refs(self):
        from production_audit import hygiene_scan

        proj = self.p / "projects" / "gamma"
        for d in (
            "enterprise/sources",
            "runs/t1/work/m1",
            "runs/t1/work/processes",
            "runs/t1/refs",
            "trajectory/t0",
            "trajectory/_files",
        ):
            (proj / d).mkdir(parents=True)
        prep_b, res_b, lcia_b = self._make_model_triplet()
        proc_v1 = json.dumps(
            {
                "processDataSet": {
                    "processInformation": {
                        "dataSetInformation": {"common:UUID": "11111111-1111-4111-8111-111111111111"}
                    },
                    "administrativeInformation": {
                        "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                    },
                    "exchanges": {"exchange": [{"@dataSetInternalID": "1", "meanAmount": "1.0"}]},
                }
            }
        ).encode("utf-8")
        proc_v1_conflict = json.dumps(
            {
                "processDataSet": {
                    "processInformation": {
                        "dataSetInformation": {"common:UUID": "11111111-1111-4111-8111-111111111111"}
                    },
                    "administrativeInformation": {
                        "publicationAndOwnership": {"common:dataSetVersion": "01.01.000"}
                    },
                    "exchanges": {"exchange": [{"@dataSetInternalID": "1", "meanAmount": "9.9"}]},
                }
            }
        ).encode("utf-8")
        reg_with_local_path = json.dumps(
            {
                "schema": "lca-evidence-registry/1",
                "sources": [
                    {
                        "id": "s1",
                        "path": "enterprise/sources/pub.md",
                        "notes": "copied from /Users/alice/private/raw.pdf",
                        "external_upload_allowed": True,
                    },
                    {
                        "id": "s2",
                        "path": "enterprise/sources/nda.pdf",
                        "external_upload_allowed": False,
                    },
                ],
            }
        ).encode("utf-8")

        def _stage_snapshot(extra_files):
            m_files = {}
            base_files = {
                "runs/t1/work/m1/prepared.json": prep_b,
                "runs/t1/work/m1/result.json": res_b,
                "runs/t1/work/m1/lcia_25.json": lcia_b,
                "runs/t1/work/processes/p1.json": proc_v1,
                "runs/t1/refs/p1_dup.json": proc_v1,  # identical copy is NOT a conflict
                "enterprise/sources/pub.md": b"public note\n",
                "enterprise/sources/nda.pdf": b"secret pdf\n",
                "enterprise/products.csv": b"id,unit\nP1,kg\n",
                "enterprise/db-candidates.md": b"# DB Candidates\n- p1\n",
                "enterprise/evidence-registry.json": reg_with_local_path,
                **extra_files,
            }
            for rp, content in base_files.items():
                fp = proj / rp
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(content)
                h = hashlib.sha256(content).hexdigest()
                (proj / "trajectory/_files" / h).write_bytes(content)
                m_files[rp] = h
            ev_b = json.dumps({"at": "2026-12-26T00:00:00Z", "event": "user", "text": "go"}).encode() + b"\n"
            (proj / "trajectory/t0/events.jsonl").write_bytes(ev_b)
            (proj / "trajectory/t0/manifest.json").write_text(
                json.dumps(
                    {
                        "label": "t0",
                        "created": "2026-12-26T00:00:00Z",
                        "count": 1,
                        "tasks": ["t1"],
                        "events_sha256": hashlib.sha256(ev_b).hexdigest(),
                        "children": [],
                        "files": m_files,
                    }
                ),
                encoding="utf-8",
            )

        _stage_snapshot({})
        base_plan = {
            "release": {"project": "gamma", "version": "v1", "owner": "lead", "limitations": "synthetic"},
            "scope": "gamma test",
            "boundary": "cradle-to-gate",
            "indicators": ["EF3.1-25"],
            "background_db": {"name": "tiangong-ef31", "snapshot": "2026-12"},
            "products": [{"id": "P1", "unit": "kg"}],
            "tasks": {"t1": {"role": "active", "label": "t0", "products": ["P1"], "depends_on": [], "reason": "main"}},
            "expected_models": [
                {"label": "t0", "directory": "runs/t1/work/m1", "product": "P1", "stage": "A1-A3", "scenario": "base", "role": "baseline"}
            ],
            "materials": ["t0"],
            "timeline": ["t0"],
            "declared_claims": [
                {
                    "id": "C1",
                    "claim_text": "P1 verified with registry and db-candidates",
                    "products": ["P1"],
                    "evidence_refs": [
                        "enterprise/evidence-registry.json",
                        "enterprise/db-candidates.md",
                        "enterprise/products.csv",
                        "runs/t1/work/m1",
                        "runs/t1/work/m1/prepared.json",
                        "https://example.org/public-report.pdf",
                        "GB/T 24040",
                    ],
                }
            ],
        }
        rel.freeze(proj, "v1", base_plan)
        out_ok = self.p / "gamma_v1"
        res_ok = rel.export_package(proj, "v1", out_ok)
        self.assertTrue(res_ok["ok"])
        self.assertTrue((out_ok / "evidence/enterprise/evidence-registry.json").is_file())
        self.assertTrue((out_ok / "evidence/enterprise/db-candidates.md").is_file())
        self.assertTrue((out_ok / "evidence/enterprise/products.csv").is_file())
        self.assertNotIn("/Users/alice/", (out_ok / "evidence/enterprise/evidence-registry.json").read_text(encoding="utf-8"))
        self.assertTrue(hygiene_scan(out_ok, registry_path=proj / "enterprise/evidence-registry.json")["ok"])

        # Missing evidence_refs aborts export atomically
        bad_ref_plan = {
            **base_plan,
            "release": {**base_plan["release"], "version": "v2"},
            "declared_claims": [{"id": "C2", "claim_text": "missing", "products": ["P1"], "evidence_refs": ["runs/missing/file.md"]}],
        }
        rel.freeze(proj, "v2", bad_ref_plan)
        out_bad_ref = self.p / "gamma_v2"
        with self.assertRaisesRegex(ValueError, "missing from exported package"):
            rel.export_package(proj, "v2", out_bad_ref)
        self.assertFalse(out_bad_ref.exists())

        # Restricted source cited in evidence_refs triggers check advisory AND aborts export atomically
        bad_res_plan = {
            **base_plan,
            "release": {**base_plan["release"], "version": "v3"},
            "declared_claims": [{"id": "C3", "claim_text": "restricted", "products": ["P1"], "evidence_refs": ["enterprise/sources/nda.pdf"]}],
        }
        asm_res = rel.assemble(proj, bad_res_plan)
        adv_res = rel._plan_advisories(bad_res_plan, proj, assembled=asm_res)
        self.assertTrue(any("excluded restricted source(s)" in a for a in adv_res), adv_res)
        rel.freeze(proj, "v3", bad_res_plan)
        out_bad_res = self.p / "gamma_v3"
        with self.assertRaisesRegex(ValueError, "excluded restricted"):
            rel.export_package(proj, "v3", out_bad_res)
        self.assertFalse(out_bad_res.exists())

        # Conflicting TIDAS inside a SUPPRESSED unassigned model dir must NOT false-alarm in check or block export
        _stage_snapshot({
            "runs/t1/work/old_unassigned/prepared.json": prep_b,
            "runs/t1/work/old_unassigned/result.json": res_b,
            "runs/t1/work/old_unassigned/lcia_25.json": lcia_b,
            "runs/t1/work/old_unassigned/p1_conflict.json": proc_v1_conflict,
        })
        suppressed_plan = {**base_plan, "release": {**base_plan["release"], "version": "v4"}}
        asm_sup = rel.assemble(proj, suppressed_plan)
        adv_sup = rel._plan_advisories(suppressed_plan, proj, assembled=asm_sup)
        self.assertFalse(any("conflicting TIDAS UUID@version" in a for a in adv_sup), adv_sup)
        rel.freeze(proj, "v4", suppressed_plan)
        out_sup = self.p / "gamma_v4"
        self.assertTrue(rel.export_package(proj, "v4", out_sup)["ok"])

        # Conflicting TIDAS UUID@version in active exportable scope triggers check advisory AND aborts export atomically
        import shutil
        shutil.rmtree(proj / "runs/t1/work/old_unassigned")
        _stage_snapshot({"runs/t1/refs/p1_conflict.json": proc_v1_conflict})
        conflict_plan = {**base_plan, "release": {**base_plan["release"], "version": "v5"}}
        asm = rel.assemble(proj, conflict_plan)
        advs = rel._plan_advisories(conflict_plan, proj, assembled=asm)
        self.assertTrue(any("conflicting TIDAS UUID@version" in a for a in advs), advs)
        rel.freeze(proj, "v5", conflict_plan)
        out_conflict = self.p / "gamma_v5"
        with self.assertRaisesRegex(ValueError, "conflicting TIDAS dataset"):
            rel.export_package(proj, "v5", out_conflict)
        self.assertFalse(out_conflict.exists())

    def test_multi_capture_timeline_deduplicates_overlapping_native_events_and_keeps_repeated_replies(self):
        proj = self.p / "delta"
        (proj / "trajectory/_files").mkdir(parents=True)
        (proj / "trajectory/s0").mkdir(parents=True)
        (proj / "trajectory/s1").mkdir(parents=True)
        (proj / "runs/t1").mkdir(parents=True)
        (proj / "project.json").write_text(json.dumps({"project": "delta", "created": "2026-12-26T00:00:00Z"}), encoding="utf-8")
        tid = "11111111-1111-4111-8111-111111111111"
        src_name = f"rollout-2026-{tid}.jsonl"
        ev_turn1 = [
            {"session": tid, "source": src_name, "line": 2, "at": "2026-12-26T00:00:01Z", "event": "user", "text": "Start task"},
            {"session": tid, "source": src_name, "line": 3, "at": "2026-12-26T00:00:02Z", "event": "assistant", "text": "Step 1 done, continue?"},
            {"session": tid, "source": src_name, "line": 3, "at": "2026-12-26T00:00:02Z", "event": "tool_call", "name": "read", "call": "c1"},
            {"session": tid, "source": src_name, "line": 4, "at": "2026-12-26T00:00:03Z", "event": "user", "text": "同意，按你的建议继续。"},
        ]
        ev_turn2 = ev_turn1 + [
            {"session": tid, "source": src_name, "line": 5, "at": "2026-12-26T00:01:00Z", "event": "assistant", "text": "Step 2 done, continue?"},
            {"session": tid, "source": src_name, "line": 6, "at": "2026-12-26T00:01:05Z", "event": "user", "text": "同意，按你的建议继续。"},
            {"session": tid, "source": src_name, "line": 7, "at": "2026-12-26T00:02:00Z", "event": "assistant", "text": "All finished."},
        ]
        note_b = b"# Note\n"
        (proj / "runs/t1/report.md").write_bytes(note_b)
        note_h = hashlib.sha256(note_b).hexdigest()
        (proj / "trajectory/_files" / note_h).write_bytes(note_b)
        for lbl, evs in (("s0", ev_turn1), ("s1", ev_turn2)):
            raw_ev = ("\n".join(json.dumps(e, ensure_ascii=False) for e in evs) + "\n").encode("utf-8")
            (proj / "trajectory" / lbl / "events.jsonl").write_bytes(raw_ev)
            (proj / "trajectory" / lbl / "manifest.json").write_text(
                json.dumps({
                    "label": lbl,
                    "created": "2026-12-26T00:02:00Z",
                    "count": len(evs),
                    "tasks": ["t1"],
                    "coverage": "visible-events",
                    "events_sha256": hashlib.sha256(raw_ev).hexdigest(),
                    "children": [],
                    "files": {"runs/t1/report.md": note_h},
                }),
                encoding="utf-8",
            )
        plan = {
            "release": {"project": "delta", "version": "v1", "owner": "lead", "limitations": "synthetic"},
            "scope": "timeline dedup check",
            "boundary": "cradle-to-gate",
            "indicators": ["EF3.1-25"],
            "background_db": {"name": "tiangong-ef31", "snapshot": "2026-12"},
            "products": [{"id": "P1", "unit": "kg"}],
            "tasks": {"t1": {"role": "active", "label": "s1", "products": ["P1"], "depends_on": [], "reason": "main"}},
            "expected_models": [],
            "materials": ["s1"],
            "timeline": ["s0", "s1"],
        }
        rel.freeze(proj, "v1", plan)
        out = self.p / "delta_v1"
        res = rel.export_package(proj, "v1", out)
        self.assertTrue(res["ok"])
        exported = [json.loads(ln) for ln in (out / "history/events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(exported), 7)
        continue_msgs = [e for e in exported if e["actor"] == "user" and e["text"] == "同意，按你的建议继续。"]
        self.assertEqual(len(continue_msgs), 2)
        mf = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(mf["history"]["raw_session_sha256"].keys()), ["s0", "s1"])
        self.assertEqual(mf["history"]["event_count"], 7)
