import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check_skill_lock
import dsh_trace
import prepare_run as pr
import probe_tiangong
import production_audit
import production_release as rel
import project as project_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = REPO_ROOT / "infra/bin"


def _write(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _codex_stream(path, tid, msgs):
    rows = [{"type": "thread.started", "thread_id": tid}]
    rows.extend({"type": "item.completed", "item": {"type": "agent_message", "text": m}} for m in msgs)
    rows.append({"type": "turn.completed"})
    return _write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _run_local_model(target_dir):
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    req = probe_tiangong.generate(n=2, waste=False)
    for i, doc in enumerate([req["model"], *req["datasets"]]):
        f = target_dir / f"{i}.json"
        f.write_text(json.dumps(doc), encoding="utf-8")
        doc.clear()
        doc["file"] = f.name
    req["limits"] = {"maxArtifactBytes": 33554432}
    (target_dir / "request.json").write_text(json.dumps(req), encoding="utf-8")
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    for cmd in (
        ["dataset", "model", "prepare", "--input", "request.json", "--output", "model.json"],
        ["dataset", "model", "calculate", "--file", "model.json", "--output-dir", "run"],
        ["calculation", "result", "--dir", "run", "--kind", "lcia", "--output", "run/lcia_25.json"],
    ):
        p = subprocess.run([lca_bin, *cmd, "--json"], cwd=target_dir, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"{cmd} failed: {p.stdout}\n{p.stderr}")
    return target_dir / "run"


def _solver_ready():
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    try:
        p = subprocess.run([lca_bin, "setup", "model-calculation", "--check", "--json"], cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=15)
        return p.returncode == 0 and (json.loads(p.stdout).get("data") or {}).get("status") == "ready"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _require_solver(tc):
    if os.environ.get("SKIP_SOLVER_TESTS") == "1":
        tc.skipTest("skipped in fast make test (run make test-full or make test-e2e)")
    if not _solver_ready():
        tc.skipTest("Local tiangong-lca solver not ready")


class PrepareRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = _write(self.root / "in/task.md", "# Synthetic Task\nProduct A cradle-to-gate GWP100.\n")
        self.pub = self.root / "in/public"
        _write(self.pub / "meter_a.csv", "product,energy_kwh,total_units\nA,120,12\n")

    def _sh(self, script, args, env=None):
        return subprocess.run([sys.executable, str(BIN_DIR / script), *args], cwd=REPO_ROOT, env={**os.environ, **(env or {})}, capture_output=True, text=True)

    def test_conditions_visibility_and_isolation(self):
        r0, r1 = self.root / "R017", self.root / "R042"
        self.assertEqual(self._sh("prepare_run.py", ["--method", "generic-native", "--run-id", "R017", "--task", str(self.task), "--materials", str(self.pub), "--out", str(r0), "--json"]).returncode, 0)
        self.assertEqual(self._sh("prepare_run.py", ["--method", "tiangong-multiproduct", "--run-id", "R042", "--task", str(self.task), "--materials", str(self.pub), "--out", str(r1), "--json"]).returncode, 0)

        j0 = json.loads((r0 / "record/run.json").read_text(encoding="utf-8"))
        j1 = json.loads((r1 / "record/run.json").read_text(encoding="utf-8"))
        self.assertEqual(j0["task"]["sha256"], j1["task"]["sha256"])
        self.assertEqual(j0["materials"], j1["materials"])
        self.assertEqual(j0["info_boundary"]["schema"], "lca-info-boundary/1")
        self.assertEqual(j0["info_boundary"]["public_inputs_sha256"], j1["info_boundary"]["public_inputs_sha256"])
        self.assertEqual(j0["info_boundary"]["public_inputs_count"], 2)
        self.assertEqual(j0["info_boundary"]["network_mode"], "open-web")
        self.assertEqual(j0["info_boundary"]["acquisition_mode"], "default-infra-5")
        self.assertEqual(j0["info_boundary"]["observed_access_events_source"], "passive-history-projection")
        self.assertEqual(check_skill_lock.sha256_file(r0 / "work/common-capabilities.md"), check_skill_lock.sha256_file(r1 / "work/common-capabilities.md"))

        # M0 has only task, inputs, common-capabilities.md, and the 5 default acquisition skills (without tests/)
        self.assertEqual(j0["visibility"]["work_skills"], ["academic-paper-download", "document-granular-decompose", "figshare-data-download", "google-patents-fetch", "web-resource-acquire"])
        self.assertFalse((r0 / "work/AGENTS.md").exists())
        self.assertFalse((r0 / "work/bin").exists())
        self.assertFalse((r0 / "work/skills").exists())
        self.assertFalse((r0 / "work/.agents/skills/web-resource-acquire/scripts/tests").exists())
        self.assertTrue((r0 / "record/projects").is_dir())

        # M1 has 19 visible skills (5 default acquisition + 10 retained tiangong-lca + 4 local), self-contained bin/ & .control/
        self.assertEqual(len(j1["visibility"]["work_skills"]), 19)
        self.assertIn("lca-modeling-decisions", j1["visibility"]["work_skills"])
        self.assertFalse((r1 / "work/.agents/skills/scripts").exists())
        for excluded_skill in (
            "current-account-dataset-review",
            "flow-governance-review",
            "process-dedup-review",
            "process-scope-statistics",
            "tiangong-lca-remote-ops",
            "tidas-data-import",
            "source-evidence-dataset-development",
        ):
            self.assertNotIn(excluded_skill, j1["visibility"]["work_skills"])
            self.assertFalse((r1 / "work/.agents/skills" / excluded_skill).exists())
        for kept_skill in ("lca-sci-search", "process-hybrid-search", "process-automated-builder"):
            self.assertIn(kept_skill, j1["visibility"]["work_skills"])
        self.assertTrue((r1 / "work/.agents/skills/process-hybrid-search/scripts").is_dir())
        self.assertTrue((r1 / "work/AGENTS.md").is_file())
        self.assertTrue((r1 / "work/.control/flow-guardrails.json").is_file())
        self.assertFalse((r1 / "work/docs/friction-to-issue.md").exists())
        self.assertFalse((r1 / "work/skills").exists())
        for m1_skill, ref_file in (
            ("lca-production", "production-defaults.md"),
            ("lca-modeling-decisions", "data-rules.md"),
            ("lca-production-review", "checks-cli.md"),
            ("lca-production-release", "trajectory.md"),
        ):
            self.assertIn(m1_skill, j1["visibility"]["work_skills"])
            self.assertTrue((r1 / "work/.agents/skills" / m1_skill / "SKILL.md").is_file())
            self.assertTrue((r1 / "work/.agents/skills" / m1_skill / "references" / ref_file).is_file())
        # Unified thin CLI entry: work/bin/ exposes only lca-work and _lib/
        self.assertEqual(sorted(p.name for p in (r1 / "work/bin").iterdir()), ["_lib", "lca-work"])
        self.assertTrue((r1 / "work/bin/lca-work").is_file())
        for lib_mod in (
            "lca_work.py", "gate.py", "persist.py", "diff_models.py", "cross_product.py",
            "project.py", "lca_checks.py", "audit_core.py", "audit_hygiene.py",
            "audit_materiality.py", "production_audit.py", "production_release.py",
        ):
            self.assertTrue((r1 / "work/bin/_lib" / lib_mod).is_file(), lib_mod)
        for op_only in ("env_run.py", "check_skill_lock.py", "trace.py", "native_events.py", "tool_evidence.py"):
            self.assertFalse((r1 / "work/bin/_lib" / op_only).exists(), op_only)
        self.assertFalse((r1 / "work/method.json").exists())
        self.assertTrue((r1 / "work/projects").is_dir())

        # Mounted M1 unified CLI works directly inside work/ (with no repo PYTHONPATH)
        iso_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        iso_env["PYTHON"] = sys.executable
        self.assertEqual(subprocess.run(["bin/lca-work", "--help"], cwd=r1 / "work", env=iso_env, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(["bin/lca-work", "gate", "--help"], cwd=r1 / "work", env=iso_env, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(["bin/lca-work", "inspect", "--methods"], cwd=r1 / "work", env=iso_env, capture_output=True).returncode, 0)
        proj_rc = subprocess.run(["bin/lca-work", "project", "init", "smoke", "Test"], cwd=r1 / "work", env=iso_env, capture_output=True)
        self.assertEqual(proj_rc.returncode, 0, proj_rc.stderr)
        self.assertTrue((r1 / "work/projects/smoke/project.json").is_file())
        self.assertTrue((r1 / "work/projects/smoke/enterprise/questions.md").is_file())
        st_rc = subprocess.run(["bin/lca-work", "project", "status", "smoke"], cwd=r1 / "work", env=iso_env, capture_output=True, text=True)
        self.assertEqual(st_rc.returncode, 0, st_rc.stderr)
        shutil.rmtree(r1 / "work/projects/smoke")

        # Runner-perspective warning if global CODEX_HOME leaks M1 skills (both local and .agents) into M0
        polluted = self.root / "polluted_codex"
        _write(polluted / "skills/lca-production/SKILL.md", "# leaked local\n")
        _write(polluted / "skills/process-automated-builder/SKILL.md", "# leaked upstream\n")
        vis = pr.check_visibility(r0 / "work", env={"HOME": str(self.root), "CODEX_HOME": str(polluted)})
        self.assertTrue(any("lca-production" in w and "process-automated-builder" in w for w in vis["warnings"]))

        # True copies (no hardlinks), same-path split.py isolated, refuse overwrite / repo-inside / symlinks
        self.assertNotEqual(self.task.lstat().st_ino, (r0 / "work/task.md").lstat().st_ino)
        self.assertEqual((r0 / "work/task.md").lstat().st_nlink, 1)
        s0, s1 = _write(r0 / "work/scripts/split.py", "m0\n"), _write(r1 / "work/scripts/split.py", "m1\n")
        s0.unlink()
        self.assertEqual(s1.read_text(encoding="utf-8"), "m1\n")
        with self.assertRaisesRegex(ValueError, "exists"):
            pr.prepare_run(method_id="generic-native", run_id="R017", task_file=self.task, materials_dir=self.pub, out_dir=r0, probe_env=False)
        nested = REPO_ROOT / "tmp_never_created_parent"
        with self.assertRaisesRegex(ValueError, "outside repo"):
            pr.prepare_run(method_id="generic-native", run_id="R99", task_file=self.task, materials_dir=self.pub, out_dir=nested / "R99", probe_env=False)
        self.assertFalse(nested.exists())
        bad_mat = self.root / "bad_mat"
        bad_mat.mkdir()
        (bad_mat / "link.txt").symlink_to(self.task)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            pr.prepare_run(method_id="generic-native", run_id="R98", task_file=self.task, materials_dir=bad_mat, out_dir=self.root / "R98", probe_env=False)
        self.assertFalse((self.root / "R98").exists())

        # Explicit TIANGONG_LCA_PROJECTS_DIR overrides decoy global .env
        decoy = _write(self.root / "decoy.env", f"TIANGONG_LCA_PROJECTS_DIR={self.root / 'decoy_proj'}\n")
        with patch.object(project_mod, "BASE", project_mod.DEFAULT_BASE):
            self.assertEqual(project_mod.projects_base(env={"TIANGONG_LCA_PROJECTS_DIR": str(r0 / "record/projects")}, env_file=decoy), r0 / "record/projects")

    def test_custom_method_own_acquisition_skills_fallback_rule(self):
        """A method with use_default_acquisition_skills=false gets only its own skills, not infra defaults."""
        fake_repo = self.root / "fake_repo"
        _write(fake_repo / "infra/common-capabilities.md", "# Common\n")
        _write(fake_repo / "infra/acquisition-skills/web-resource-acquire/SKILL.md", "# Default Web\n")
        _write(fake_repo / "methods/custom-ext/method.json", json.dumps({
            "schema": "lca-method/1", "id": "custom-ext", "name": "Custom External", "version": "1.0.0",
            "project_root_mode": "operator_record", "use_default_acquisition_skills": False, "mount_operator_bin": False,
        }))
        _write(fake_repo / "methods/custom-ext/AGENTS.md", "# Custom method instructions\n")
        _write(fake_repo / "methods/custom-ext/.agents/skills/custom-fetch/SKILL.md", "# Custom Fetch\n")
        out = self.root / "R_CUSTOM"
        pr.prepare_run(
            method_id="custom-ext",
            run_id="R_CUSTOM",
            task_file=self.task,
            materials_dir=self.pub,
            out_dir=out,
            root=fake_repo,
            probe_env=False,
            protocol="protocol-a",
            host_model="gpt-6.3-astra",
            reasoning_effort="xhigh",
            network_mode="restricted",
        )
        j = json.loads((out / "record/run.json").read_text(encoding="utf-8"))
        self.assertEqual(j["visibility"]["work_skills"], ["custom-fetch"])
        self.assertEqual(j["info_boundary"]["acquisition_mode"], "method-own")
        self.assertEqual(j["info_boundary"]["acquisition_skills"], [])
        self.assertEqual(j["info_boundary"]["protocol"], "protocol-a")
        self.assertEqual(j["info_boundary"]["host_model"], "gpt-6.3-astra")
        self.assertEqual(j["info_boundary"]["reasoning_effort"], "xhigh")
        self.assertEqual(j["info_boundary"]["network_mode"], "restricted")
        self.assertFalse((out / "work/info_boundary.json").exists())
        self.assertTrue((out / "work/common-capabilities.md").is_file())
        self.assertTrue((out / "work/AGENTS.md").is_file())
        self.assertFalse((out / "work/.agents/skills/web-resource-acquire").exists())
        with self.assertRaisesRegex(ValueError, "Invalid protocol"):
            pr.prepare_run(method_id="custom-ext", run_id="R_BADP", task_file=self.task, materials_dir=self.pub, out_dir=self.root / "R_BADP", root=fake_repo, probe_env=False, protocol="protocol-z")
        with self.assertRaisesRegex(ValueError, "Invalid host_model"):
            pr.prepare_run(method_id="custom-ext", run_id="R_BADM", task_file=self.task, materials_dir=self.pub, out_dir=self.root / "R_BADM", root=fake_repo, probe_env=False, host_model="   ")

    def test_continuous_t0_t1_t2_assets_and_trace_recovery(self):
        run_dir = self.root / "R017"
        pr.prepare_run(method_id="generic-native", run_id="R017", task_file=self.task, materials_dir=self.pub, out_dir=run_dir, probe_env=False)
        work, pdir = run_dir / "work", run_dir / "record/projects"
        env = {"TIANGONG_LCA_PROJECTS_DIR": str(pdir)}
        for cmd in (["init", "sample", "A/B case"], ["add", "sample", "a", "Product A"], ["add", "sample", "assets", "Assets"]):
            self.assertEqual(self._sh("project.py", cmd, env).returncode, 0)

        v1 = "import csv, json, sys\nr=next(csv.DictReader(open(sys.argv[1])))\njson.dump({'v':float(r['energy_kwh'])/float(r['total_units'])}, open(sys.argv[2],'w'))\n"
        v2 = "import csv, json, sys\nr=next(csv.DictReader(open(sys.argv[1])))\nd=json.load(open(sys.argv[3]))['def'] if len(sys.argv)>3 else 0\njson.dump({'v':float(r['energy_kwh'])/(float(r['total_units'])-d)}, open(sys.argv[2],'w'))\n"
        _write(work / "scripts/split.py", v1)
        _write(work / "scripts/unused.py", "x = 1\n")
        _write(work / "scripts/temp_v0.py", "tmp\n")
        _write(work / "notes/custom_map.yaml", "a: 1\n")
        (work / "out").mkdir()
        self.assertEqual(subprocess.run([sys.executable, "scripts/split.py", "inputs/meter_a.csv", "out/a.json"], cwd=work).returncode, 0)
        self.assertAlmostEqual(json.loads((work / "out/a.json").read_text())["v"], 10.0)
        sha1 = check_skill_lock.sha256_file(work / "scripts/split.py")
        pr.sync_assets(run_dir, "sample")
        st0 = _codex_stream(self.root / "s0.jsonl", "11111111-1111-4111-8111-111111111111", ["t0 done"])
        self.assertEqual(self._sh("trace.py", ["capture", "sample", "t0", "--stream", str(st0), "--task", "a", "--task", "assets"], env).returncode, 0)

        # t1: native cp incremental input + fresh subprocess reuses v1 unmodified -> 6.0
        _write(work / "inputs/t1/meter_b.csv", "product,energy_kwh,total_units\nB,180,30\n")
        self.assertEqual(self._sh("project.py", ["add", "sample", "b", "Product B"], env).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "scripts/split.py", "inputs/t1/meter_b.csv", "out/b.json"], cwd=work).returncode, 0)
        self.assertAlmostEqual(json.loads((work / "out/b.json").read_text())["v"], 6.0)
        self.assertEqual(check_skill_lock.sha256_file(work / "scripts/split.py"), sha1)
        pr.sync_assets(run_dir, "sample")
        st1 = _codex_stream(self.root / "s1.jsonl", "11111111-1111-4111-8111-111111111111", ["t1 reused split.py"])
        self.assertEqual(self._sh("trace.py", ["capture", "sample", "t1", "--stream", str(st1), "--related-to", "t0", "--task", "a", "--task", "b", "--task", "assets"], env).returncode, 0)

        # t2: defect revision -> v2 -> 7.5; delete temp_v0.py & rename custom_map.yaml
        _write(work / "inputs/t2/defect_b.json", json.dumps({"def": 6}))
        _write(work / "scripts/split.py", v2)
        (work / "scripts/temp_v0.py").unlink()
        (work / "notes/custom_map.yaml").rename(work / "notes/custom_map_v2.yaml")
        self.assertEqual(subprocess.run([sys.executable, "scripts/split.py", "inputs/t1/meter_b.csv", "out/b.json", "inputs/t2/defect_b.json"], cwd=work).returncode, 0)
        self.assertAlmostEqual(json.loads((work / "out/b.json").read_text())["v"], 7.5)
        self.assertAlmostEqual(json.loads((work / "out/a.json").read_text())["v"], 10.0)
        pr.sync_assets(run_dir, "sample")
        self.assertFalse((pdir / "sample/runs/assets/work/scripts/temp_v0.py").exists())
        st2 = _codex_stream(self.root / "s2.jsonl", "11111111-1111-4111-8111-111111111111", ["t2 revised split.py"])
        self.assertEqual(self._sh("trace.py", ["capture", "sample", "t2", "--stream", str(st2), "--related-to", "t1", "--task", "a", "--task", "b", "--task", "assets"], env).returncode, 0)

        # Verify trace integrity, temporal isolation, historical script/file recovery
        self.assertEqual(self._sh("trace.py", ["verify", "sample"], env).returncode, 0)
        self.assertEqual(self._sh("trace.py", ["show", "sample", "t0", "runs/assets/work/scripts/split.py"], env).stdout, v1)
        self.assertEqual(self._sh("trace.py", ["show", "sample", "t1", "runs/assets/work/scripts/split.py"], env).stdout, v1)
        self.assertEqual(self._sh("trace.py", ["show", "sample", "t2", "runs/assets/work/scripts/split.py"], env).stdout, v2)
        self.assertEqual(self._sh("trace.py", ["show", "sample", "t0", "runs/assets/work/scripts/temp_v0.py"], env).stdout, "tmp\n")
        self.assertEqual(self._sh("trace.py", ["show", "sample", "t0", "runs/assets/work/notes/custom_map.yaml"], env).stdout, "a: 1\n")
        m0 = json.loads((pdir / "sample/trajectory/t0/manifest.json").read_text())
        m1 = json.loads((pdir / "sample/trajectory/t1/manifest.json").read_text())
        self.assertNotIn("b", m0["tasks"])
        self.assertFalse(any("meter_b" in k or "defect_b" in k for k in m0["files"]))
        self.assertFalse(any("defect_b" in k for k in m1["files"]))

    def test_real_local_calc_neutral_export_and_gap(self):
        _require_solver(self)
        hs = {}
        for mid, rid in (("generic-native", "R017"), ("tiangong-multiproduct", "R042")):
            out = self.root / rid
            res = pr.prepare_run(method_id=mid, run_id=rid, task_file=self.task, materials_dir=self.pub, out_dir=out, probe_env=True)
            work, pdir = out / "work", Path(res["projects_dir"])
            env = {"TIANGONG_LCA_PROJECTS_DIR": str(pdir)}
            for cmd in (["init", "sample", "Neutral export"], ["add", "sample", "a", "Product A"], ["add", "sample", "assets", "Assets"]):
                self.assertEqual(self._sh("project.py", cmd, env).returncode, 0)
            run_dir = _run_local_model(work / "calc_a")
            hs[mid] = json.loads((run_dir / "result.json").read_text())["h"]
            self.assertEqual(hs[mid], [1.0])
            dst_m = pdir / "sample/runs/a/work/model_a"
            dst_m.mkdir(parents=True)
            for fn in ("prepared.json", "result.json", "lcia_25.json"):
                shutil.copyfile(run_dir / fn, dst_m / fn)
            lcia_doc = json.loads((dst_m / "lcia_25.json").read_text())
            lcia_doc["outputDirectory"] = f"/tmp/exp/{mid}/{rid}/work/calc_a/run"
            (dst_m / "lcia_25.json").write_text(json.dumps(lcia_doc), encoding="utf-8")

            _write(work / "scripts/internal.py", "# RESEARCH_ONLY_MARKER_99\n")
            _write(pdir / "sample/self_eval/note.md", "RESEARCH_ONLY_MARKER_99\n")
            nda = b"RESTRICTED_NDA_BODY_99\n"
            (pdir / "sample/enterprise/sources/nda.pdf").write_bytes(nda)
            _write(pdir / "sample/enterprise/evidence-registry.json", json.dumps({"schema": "lca-evidence-registry/1", "sources": [{"id": "nda", "path": "enterprise/sources/nda.pdf", "sha256": hashlib.sha256(nda).hexdigest(), "external_upload_allowed": False}]}))
            pr.sync_assets(out, "sample")
            st = _codex_stream(self.root / f"{rid}.jsonl", "33333333-3333-4333-8333-333333333333", [f"RESEARCH_ONLY_MARKER_99 {mid}"])
            self.assertEqual(self._sh("trace.py", ["capture", "sample", "t0", "--stream", str(st), "--task", "a", "--task", "assets"], env).returncode, 0)

            plan = {
                "release": {"project": "sample", "version": "v1", "owner": "lead", "limitations": "synthetic"},
                "scope": "Product A cradle-to-gate", "boundary": "cradle-to-gate", "indicators": ["EF3.1-GWP100-synthetic"],
                "products": [{"id": "A", "unit": "kg"}],
                "tasks": {
                    "a": {"role": "active", "label": "t0", "products": ["A"], "depends_on": [], "reason": "Product A"},
                    "assets": {"role": "history", "label": "t0", "reason": "Research assets history"},
                },
                "expected_models": [{"label": "t0", "directory": "runs/a/work/model_a", "product": "A", "stage": "cradle-to-gate", "scenario": "baseline", "role": "baseline"}],
                "materials": ["t0"], "timeline": [], "timeline_limitation": "历史单独留存，未供本次成果初评使用",
            }
            p_path = _write(out / "record/plan.json", json.dumps(plan))
            sha = json.loads(self._sh("production_release.py", ["freeze", "sample", "v1", str(p_path), "--owner", "lead"], env).stdout)
            self.assertEqual(self._sh("production_release.py", ["verify", "sample", "v1", sha], env).returncode, 0)
            pkg = out / "delivery/v1"
            self.assertEqual(self._sh("production_release.py", ["export-pkg", "sample", "v1", "--out", str(pkg), "--branch", "experiment"], env).returncode, 0)

            mf = json.loads((pkg / "manifest.json").read_text())
            self.assertEqual(mf["branch"], "experiment")
            self.assertFalse((pkg / "history").exists())
            self.assertFalse((pkg / "self_eval").exists())
            self.assertFalse((pkg / "evidence/enterprise/sources/nda.pdf").exists())
            self.assertFalse(any(p.name == "human_log.jsonl" for p in work.rglob("*")))
            self.assertFalse(any(p.name == "human_log.jsonl" for p in pkg.rglob("*")))
            self.assertTrue((pkg / "notes/excluded_restricted_sources.json").is_file())
            exp_lcia = json.loads((pkg / "models/A__cradle-to-gate__baseline/calc_lcia.json").read_text())
            self.assertEqual(exp_lcia["outputDirectory"], "models/A__cradle-to-gate__baseline")
            all_text = "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in pkg.rglob("*") if f.is_file())
            for forbidden in ("RESEARCH_ONLY_MARKER_99", "RESTRICTED_NDA_BODY_99", "generic-native", "tiangong-multiproduct", rid):
                self.assertNotIn(forbidden, all_text)
            self.assertTrue(production_audit.hygiene_scan(pkg, registry_path=pdir / "sample/enterprise/evidence-registry.json")["ok"])

        self.assertEqual(hs["generic-native"], hs["tiangong-multiproduct"])

        # Missing result.json: refuses unexplained freeze; preserves product in denominator when declared
        gproj = self.root / "R017/record/projects/sample"
        dst_b = gproj / "runs/b/work/model_b"
        self.assertEqual(self._sh("project.py", ["add", "sample", "b", "Incomplete B"], {"TIANGONG_LCA_PROJECTS_DIR": str(self.root / "R017/record/projects")}).returncode, 0)
        dst_b.mkdir(parents=True)
        for fn in ("prepared.json", "lcia_25.json"):
            shutil.copyfile(gproj / "runs/a/work/model_a" / fn, dst_b / fn)
        self.assertEqual(self._sh("trace.py", ["capture", "sample", "t_gap", "--link", "44444444-4444-4444-8444-444444444444", "--task", "a", "--task", "b"], {"TIANGONG_LCA_PROJECTS_DIR": str(self.root / "R017/record/projects")}).returncode, 0)
        gap_plan = {
            "release": {"project": "sample", "version": "v2", "owner": "lead", "limitations": ""},
            "scope": "A and B", "boundary": "cradle-to-gate", "indicators": ["EF3.1-GWP100-synthetic"],
            "products": [{"id": "A"}, {"id": "B"}],
            "tasks": {
                "a": {"role": "active", "label": "t_gap", "products": ["A"], "depends_on": [], "reason": "A"},
                "b": {"role": "active", "label": "t_gap", "products": ["B"], "depends_on": [], "reason": "B"},
                "assets": {"role": "excluded", "reason": "not needed"},
            },
            "expected_models": [
                {"label": "t_gap", "directory": "runs/a/work/model_a", "product": "A", "stage": "gate", "scenario": "base", "role": "baseline"},
                {"label": "t_gap", "directory": "runs/b/work/model_b", "product": "B", "stage": "gate", "scenario": "base", "role": "baseline"},
            ],
            "timeline": [], "timeline_limitation": "历史单独留存",
        }
        with self.assertRaisesRegex(ValueError, "unexplained"):
            rel.freeze(gproj, "v2", gap_plan)
        gap_plan["release"]["limitations"] = "B missing result.json"
        rel.freeze(gproj, "v2", gap_plan)
        rel.export_package(gproj, "v2", self.root / "R017/delivery/v2", branch="experiment")
        gmf = json.loads((self.root / "R017/delivery/v2/manifest.json").read_text())
        self.assertEqual([p["id"] for p in gmf["products"]], ["A", "B"])
        self.assertEqual([m["product"] for m in gmf["models"]], ["A"])

    def test_human_log_creation_append_validation_and_isolation(self):
        run_dir = self.root / "R_HL"
        pr.prepare_run(method_id="generic-native", run_id="R_HL", task_file=self.task, materials_dir=self.pub, out_dir=run_dir, probe_env=False)
        log_path = run_dir / "record/human_log.jsonl"
        self.assertTrue(log_path.is_file())
        self.assertEqual(log_path.read_text(encoding="utf-8"), "")
        self.assertEqual(stat.S_IMODE(log_path.lstat().st_mode), 0o600)
        self.assertFalse((run_dir / "work/human_log.jsonl").exists())
        self.assertFalse((run_dir / "work/record/human_log.jsonl").exists())

        # Python API append
        e0 = pr.log_human(run_dir, turn=0, kind="goal_setting", minutes=1.5, summary="  Initial task dispatch  ")
        self.assertEqual(e0["schema"], "lca-human-log/1")
        self.assertEqual(e0["turn"], 0)
        self.assertEqual(e0["kind"], "goal_setting")
        self.assertEqual(e0["minutes"], 1.5)
        self.assertFalse(e0["new_info_provided"])
        self.assertEqual(e0["summary"], "Initial task dispatch")
        self.assertIn("T", e0["ts"])

        # CLI append (including turn=0 / minutes=0 boundary and --new-info)
        cli = self._sh("prepare_run.py", ["--log-human", str(run_dir), "--turn", "2", "--kind", "fallback_rescue", "--minutes", "0", "--new-info", "--summary", "Manual fix note"])
        self.assertEqual(cli.returncode, 0, cli.stderr)
        e1 = json.loads(cli.stdout)
        self.assertEqual(e1["turn"], 2)
        self.assertEqual(e1["kind"], "fallback_rescue")
        self.assertEqual(e1["minutes"], 0.0)
        self.assertTrue(e1["new_info_provided"])
        self.assertEqual(stat.S_IMODE(log_path.lstat().st_mode), 0o600)
        rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows, [e0, e1])
        self.assertFalse(any(p.name == "human_log.jsonl" for p in (run_dir / "work").rglob("*")))

        # Invalid arguments rejected by API (ValueError) and CLI (exit code 2)
        for bad in (
            dict(turn=-1, kind="goal_setting", minutes=1, summary="ok"),
            dict(turn=True, kind="goal_setting", minutes=1, summary="ok"),
            dict(turn=0, kind="goal_setting", minutes=-0.1, summary="ok"),
            dict(turn=0, kind="goal_setting", minutes=float("nan"), summary="ok"),
            dict(turn=0, kind="goal_setting", minutes=float("inf"), summary="ok"),
            dict(turn=0, kind="goal_setting", minutes=False, summary="ok"),
            dict(turn=0, kind="unknown_kind", minutes=1, summary="ok"),
            dict(turn=0, kind="ops_fix", minutes=1, summary="   "),
        ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                pr.log_human(run_dir, **bad)
        for bad_args in (
            ["--log-human", str(run_dir), "--turn", "-1", "--kind", "ops_fix", "--minutes", "1", "--summary", "x"],
            ["--log-human", str(run_dir), "--turn", "0", "--kind", "ops_fix", "--minutes", "-0.1", "--summary", "x"],
            ["--log-human", str(run_dir), "--turn", "0", "--kind", "ops_fix", "--minutes", "nan", "--summary", "x"],
            ["--log-human", str(run_dir), "--turn", "0", "--kind", "bogus", "--minutes", "1", "--summary", "x"],
            ["--log-human", str(run_dir), "--turn", "0", "--kind", "ops_fix", "--minutes", "1", "--summary", "  "],
            ["--log-human", str(run_dir), "--turn", "0", "--kind", "ops_fix"],
        ):
            res = self._sh("prepare_run.py", bad_args)
            self.assertEqual(res.returncode, 2, f"{bad_args} -> {res.returncode} {res.stderr}")

        # Symlinked human_log.jsonl rejected
        target = _write(self.root / "outside.jsonl", "")
        log_path.unlink()
        log_path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "human_log"):
            pr.log_human(run_dir, turn=0, kind="ops_fix", minutes=1, summary="blocked")
        self.assertEqual(self._sh("prepare_run.py", ["--log-human", str(run_dir), "--turn", "0", "--kind", "ops_fix", "--minutes", "1", "--summary", "blocked"]).returncode, 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "")

    def test_m1_docs_autonomous_and_timeline_export_isolation(self):
        # Verify M1 docs contain no contradictory mandatory Gate 1-3 / 1-page Decision Card / [ALIGNMENT ECHO] rules
        import re
        m1 = REPO_ROOT / "methods/tiangong-multiproduct"
        for rel_p in (
            "AGENTS.md",
            ".agents/skills/lca-production/SKILL.md",
            ".agents/skills/lca-modeling-decisions/SKILL.md",
            ".agents/skills/lca-modeling-decisions/references/data-rules.md",
            ".agents/skills/lca-production-review/SKILL.md",
            ".agents/skills/lca-production-release/SKILL.md",
            ".agents/skills/lca-production/references/production-defaults.md",
            "docs/alignment-protocol.md",
        ):
            txt = (m1 / rel_p).read_text(encoding="utf-8")
            checked = txt.split("## 修订记录", 1)[0] if rel_p == "docs/alignment-protocol.md" else txt
            self.assertIsNone(re.search(r"Gate\s*[123]|一页纸决策卡|\[ALIGNMENT ECHO\]", checked), rel_p)
        boot_lines = len((m1 / "AGENTS.md").read_text(encoding="utf-8").splitlines()) + len(
            (m1 / ".agents/skills/lca-production/SKILL.md").read_text(encoding="utf-8").splitlines()
        )
        self.assertLessEqual(boot_lines, 105, f"Boot docs too long: {boot_lines} lines")

        # Production Control charter & top-level entrypoints
        pc_path = REPO_ROOT / "docs/production-control.md"
        self.assertTrue(pc_path.is_file(), "Missing docs/production-control.md")
        pc_txt = pc_path.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"Gate\s*[123]|一页纸决策卡|\[ALIGNMENT ECHO\]", pc_txt))
        for key in (
            "Protocol-B",
            "Protocol-A",
            "new_info_provided: false",
            "products.csv",
            "fg_elem=0",
            "db-candidates.md",
            "delivery/vN/evidence/",
            "tiangong-lca-evaluation",
            "必须做的 5 件事",
            "严禁做的 5 件事",
            "5 问",
            "仅适用于 Protocol-B",
            "delivery=draft",
            "supplements",
        ):
            self.assertIn(key, pc_txt)
        for top_doc in ("AGENTS.md", "README.md", "methods/README.md", "docs/m1-upgrade.md"):
            self.assertIn("production-control.md", (REPO_ROOT / top_doc).read_text(encoding="utf-8"), top_doc)

        # M1 AGENTS.md v2.0: 2 remote/ambiguity stop points + positive authorization for local self-build
        ag_txt = (m1 / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("2 个硬停机点", ag_txt)
        self.assertNotIn("3 个硬停机点", ag_txt)
        for key in ("persist", "state_code=0", "本地离线自建完全放开", "无需停机", "01.01.000", "db-candidates.md", "跨物质按 GWP 线性缩放"):
            self.assertIn(key, ag_txt)

        lp_txt = (m1 / ".agents/skills/lca-production/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("5–15", lp_txt)
        self.assertNotIn("3 类", lp_txt)
        for key in (
            "非阻塞",
            "实质方向选择",
            "公开资料难辨的专业判断",
            "企业整体认识突变",
            "值得研究的共性机会",
            "该重构就重构",
            "负面调查",
            "前景质量/元素/水平衡",
            "同族同值撞车",
            "fg_elem=0",
            "dataQualityIndicators",
            "db-candidates.md",
            "拐点一",
            "拐点二",
            "2 类",
        ):
            self.assertIn(key, lp_txt)

        pd_txt = (m1 / ".agents/skills/lca-production/references/production-defaults.md").read_text(encoding="utf-8")
        self.assertNotIn("3 类", pd_txt)
        for key in ("分级交付", "family,role,depth", "questions.md", "非阻塞式科学讨论", "局部验证与根错重构", "负面调查", "db-candidates.md", "fg_elem=0", "2 类"):
            self.assertIn(key, pd_txt)

        md_txt = (m1 / ".agents/skills/lca-modeling-decisions/SKILL.md").read_text(encoding="utf-8")
        for key in (
            "同源循环辨识",
            "反演参数双向耦合",
            "部分抵消",
            "复核必要性而非机械强改",
            "同族多维物理缩放律",
            "前景模板继承与叠加闭合",
            "断链四级处理梯队",
            "db-candidates.md",
            "跨物质按 GWP 线性缩放",
            "fg_elem=0",
            "dataQualityIndicators",
        ):
            self.assertIn(key, md_txt)
        self.assertNotIn("敏感性方向相反", md_txt)

        dr_txt = (m1 / ".agents/skills/lca-modeling-decisions/references/data-rules.md").read_text(encoding="utf-8")
        self.assertNotIn("查无公开数据即停机", dr_txt)
        for key in ("本地候选", "db-candidates.md", "state_code=0", "跨物质按 GWP 线性缩放", "不停机", "本地候选 Flow 无需停机"):
            self.assertIn(key, dr_txt)

        rv_txt = (m1 / ".agents/skills/lca-production-review/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("background_db_gap 优先走分层替换", rv_txt)
        for key in (
            "干净上下文挑刺",
            "20 行临时 Python 脚本",
            "coverage_gaps",
            "1e-14",
            "process validate",
            "拐点一",
            "拐点二",
            "fg_elem=0",
            "跨物质按 GWP 线性缩放",
            "同族同值撞车",
            "dataQualityIndicators",
            "断链四级处理梯队",
        ):
            self.assertIn(key, rv_txt)

        rl_txt = (m1 / ".agents/skills/lca-production-release/SKILL.md").read_text(encoding="utf-8")
        for key in ("分层交付真实声明", "self_eval/", "delivery/vN/evidence/", "db-candidates.md", "runs/<工作项>/work/processes/", "declared_claims", "顶层文件名", "freeze"):
            self.assertIn(key, rl_txt)

        m1_readme = (m1 / "README.md").read_text(encoding="utf-8")
        self.assertIn("db-candidates.md", m1_readme)
        self.assertIn("docs/production-control.md", m1_readme)

        method_meta = json.loads((m1 / "method.json").read_text(encoding="utf-8"))
        self.assertEqual(method_meta["version"], "2.0.0")

        ap_txt = (m1 / "docs/alignment-protocol.md").read_text(encoding="utf-8")
        rev_rows = [ln for ln in ap_txt.split("## 修订记录", 1)[1].splitlines() if ln.startswith("| v")]
        self.assertTrue(rev_rows and rev_rows[0].startswith("| v2.0 |"), rev_rows[:1])

        # Prepare M1, create multi-location scripts (work/scripts/shared.py, main, line_a), sync & capture --all-tasks
        r1 = self.root / "R_M1_AUTO"
        res = pr.prepare_run(method_id="tiangong-multiproduct", run_id="R_M1_AUTO", task_file=self.task, materials_dir=self.pub, out_dir=r1, probe_env=False)
        work, pdir = r1 / "work", Path(res["projects_dir"])
        env = {"TIANGONG_LCA_PROJECTS_DIR": str(pdir)}
        for cmd in (["init", "ent", "Enterprise"], ["add", "ent", "main", "Main"], ["add", "ent", "assets", "Assets"], ["add", "ent", "line_a", "Line A"]):
            self.assertEqual(self._sh("project.py", cmd, env).returncode, 0)
        _write(work / "scripts/shared.py", "shared = 1\n")
        _write(pdir / "ent/runs/main/main.py", "main = 1\n")
        _write(pdir / "ent/runs/main/refs/self_built_process.json", json.dumps({"processDataSet": {"version": "01.01.000"}}))
        _write(pdir / "ent/enterprise/db-candidates.md", "# DB Candidates\n- runs/main/refs/self_built_process.json\n")
        _write(pdir / "ent/db-candidates.md", "# DB Candidates\n- runs/main/refs/self_built_process.json\n")
        _write(pdir / "ent/runs/line_a/product.py", "line_a = 1\n")
        _write(pdir / "ent/self_eval/note.md", "INTERNAL_SELF_EVAL\n")
        pr.log_human(r1, turn=0, kind="goal_setting", minutes=1.0, summary="HUMAN_LOG_SECRET_MARKER")
        pr.sync_assets(r1, "ent")

        # Synthetic Codex parent + child thread for timeline=["s0"] export check
        codex_home = self.root / "codex_home"
        sess_dir = codex_home / "sessions/2026"
        sess_dir.mkdir(parents=True)
        pid = "11111111-1111-4111-8111-111111111199"
        cid = "22222222-2222-4222-8222-222222222299"
        _write(sess_dir / f"rollout-2026-{pid}.jsonl", "\n".join(json.dumps(x) for x in [
            {"type": "session_meta", "payload": {"id": pid, "parent_thread_id": None}},
            {"type": "response_item", "timestamp": "2099-01-01T00:00:00Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Start enterprise study"}]}},
        ]) + "\n")
        _write(sess_dir / f"rollout-2026-{cid}.jsonl", "\n".join(json.dumps(x) for x in [
            {"type": "session_meta", "payload": {"id": cid, "parent_thread_id": pid}},
            {"type": "response_item", "timestamp": "2099-01-01T00:01:00Z", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": "Subagent finished"}]}},
        ]) + "\n")
        sid = "session-" + cid
        filtered = io.StringIO()
        dsh_trace.record(map(json.dumps, [
            dict(type="session", sessionId=sid),
            dict(type="thinking", text="PRIVATE_MARKER"),
            dict(type="final", sessionId=sid, reason={"kind": "completed"}, text="DSH answer"),
        ]), filtered, "Delegated question")
        stream = _write(r1 / "record/single.jsonl", filtered.getvalue())
        cap = self._sh("trace.py", ["capture", "ent", "s0", "--host", "codex", "--thread", pid,
                                  "--all-tasks", "--auto-children", "--dsh-stream", str(stream)],
                       {**env, "CODEX_HOME": str(codex_home)})
        self.assertEqual(cap.returncode, 0, cap.stderr)
        m0 = json.loads((pdir / "ent/trajectory/s0/manifest.json").read_text(encoding="utf-8"))
        for f in ("runs/assets/work/scripts/shared.py", "runs/main/main.py", "runs/line_a/product.py"):
            self.assertIn(f, m0["files"], f)
        self.assertEqual([c["session"] for c in m0["children"]], [cid, sid])

        # Freeze & export with timeline=["s0"] produces sanitized history/events.jsonl with child events & excludes human_log/self_eval/assets
        plan = {
            "release": {"project": "ent", "version": "v1", "owner": "lead", "limitations": "synthetic no numeric models"},
            "scope": "Synthetic history check", "boundary": "cradle-to-gate", "indicators": ["EF3.1-25"],
            "products": [{"id": "A", "unit": "kg"}],
            "tasks": {
                "main": {"role": "active", "label": "s0", "products": ["A"], "depends_on": [], "reason": "Main"},
                "line_a": {"role": "history", "label": "s0", "reason": "Product line A"},
                "assets": {"role": "history", "label": "s0", "reason": "Assets history"},
            },
            "expected_models": [], "materials": ["s0"], "timeline": ["s0"], "supplements": ["db-candidates.md"],
        }
        pp = _write(r1 / "record/plan.json", json.dumps(plan))
        fz = self._sh("production_release.py", ["freeze", "ent", "v1", str(pp), "--owner", "lead"], env)
        self.assertEqual(fz.returncode, 0, fz.stderr)
        sha = json.loads(fz.stdout)
        self.assertEqual(self._sh("production_release.py", ["verify", "ent", "v1", sha], env).returncode, 0)
        pkg = r1 / "delivery/v1"
        self.assertEqual(self._sh("production_release.py", ["export-pkg", "ent", "v1", "--out", str(pkg), "--branch", "experiment"], env).returncode, 0)
        self.assertTrue(production_audit.hygiene_scan(pkg)["ok"])
        self.assertTrue((pkg / "evidence/runs/main/refs/self_built_process.json").is_file())
        self.assertTrue((pkg / "notes/supplements/db-candidates.md").is_file())
        self.assertTrue((pkg / "history/events.jsonl").is_file())
        ev_rows = [json.loads(line) for line in (pkg / "history/events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(e.get("actor") == "user" for e in ev_rows))
        self.assertTrue(any(e.get("actor") == "subagent" for e in ev_rows))
        self.assertTrue(any(e["actor"] == "coordinator" and e["text"] == "Delegated question" for e in ev_rows))
        self.assertTrue(any(e["actor"] == "subagent" and e["text"] == "DSH answer" for e in ev_rows))
        self.assertNotIn("PRIVATE_MARKER", json.dumps(ev_rows))
        self.assertNotIn(sid, json.dumps(ev_rows))
        pkg_text = "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in pkg.rglob("*") if f.is_file())
        for secret_marker in ("HUMAN_LOG_SECRET_MARKER", "INTERNAL_SELF_EVAL", "shared = 1", "line_a = 1"):
            self.assertNotIn(secret_marker, pkg_text)

    def test_m1_markdown_links_and_no_stale_paths(self):
        import re

        m1 = REPO_ROOT / "methods/tiangong-multiproduct"
        md_files = [
            REPO_ROOT / "AGENTS.md",
            REPO_ROOT / "README.md",
            REPO_ROOT / "docs/production-control.md",
            REPO_ROOT / "docs/m1-upgrade.md",
            REPO_ROOT / "methods/README.md",
            m1 / "AGENTS.md",
            m1 / "README.md",
            *sorted((m1 / "docs").glob("*.md")),
        ]
        for sname in ("lca-production", "lca-modeling-decisions", "lca-production-review", "lca-production-release"):
            sdir = m1 / ".agents/skills" / sname
            md_files.extend(sorted(sdir.rglob("*.md")))

        def _slugs(text):
            out = set()
            for line in text.splitlines():
                hm = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
                if not hm:
                    continue
                s = hm.group(1).strip().lower()
                s = re.sub(r"[^\w\s-]", "", s)
                s = re.sub(r"\s+", "-", s).strip("-")
                if s:
                    out.add(s)
            return out

        link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
        stale_re = re.compile(
            r"(?:(?<!\.agents/)skills/lca-|docs/production\.md|docs/production-defaults\.md|"
            r"docs/data-rules\.md|docs/production-checks\.md|docs/trajectory\.md)"
        )
        old_cmd_re = re.compile(
            r"(?:(?<!infra/)bin/(?:lca-check|lca-release|project\.py|trace\.py|gate\.py|persist\.py|diff_models\.py|cross_product\.py))"
            r"|(?<![/\w{,-])(?:lca-check|diff_models|cross_product)(?![\w.-])"
        )
        for path in md_files:
            txt = path.read_text(encoding="utf-8")
            inside_m1 = path.resolve().is_relative_to(m1.resolve())
            for m in link_re.finditer(txt):
                raw = m.group(1).strip().split()[0]
                if raw.startswith(("http://", "https://", "mailto:")):
                    continue
                if raw.startswith("#"):
                    self.assertIn(raw[1:].lower(), _slugs(txt), f"Broken anchor in {path}: {raw}")
                    continue
                parts = raw.split("#", 1)
                rel = parts[0]
                anchor = parts[1].lower() if len(parts) > 1 else ""
                target = (path.parent / rel).resolve()
                self.assertTrue(target.exists(), f"Broken link in {path}: {raw} -> {target}")
                if inside_m1:
                    self.assertTrue(
                        target.is_relative_to(m1.resolve()),
                        f"M1 link escapes method dir: {path}: {raw} -> {target}",
                    )
                if anchor and target.is_file() and target.suffix == ".md":
                    self.assertIn(anchor, _slugs(target.read_text(encoding="utf-8")), f"Broken anchor in {path}: {raw}")
            # Exclude only the historical "## 修订记录" section in alignment-protocol.md
            checked_txt = txt.split("## 修订记录", 1)[0] if path.name == "alignment-protocol.md" else txt
            self.assertEqual(stale_re.findall(checked_txt), [], f"Stale path ref in {path}")
            if inside_m1:
                self.assertEqual(old_cmd_re.findall(checked_txt), [], f"Stale command ref in {path}")

    def test_isolated_work_bin_executes_without_repo_pythonpath(self):
        r1 = self.root / "R_ISOLATED_BIN"
        pr.prepare_run(
            method_id="tiangong-multiproduct",
            run_id="R_ISOLATED_BIN",
            task_file=self.task,
            materials_dir=self.pub,
            out_dir=r1,
            probe_env=False,
        )
        wbin = r1 / "work/bin"
        self.assertEqual(sorted(p.name for p in wbin.iterdir()), ["_lib", "lca-work"])
        for mod in (
            "lca_work.py",
            "project.py",
            "lca_checks.py",
            "audit_core.py",
            "audit_hygiene.py",
            "audit_materiality.py",
            "production_audit.py",
            "production_release.py",
            "gate.py",
            "persist.py",
            "diff_models.py",
            "cross_product.py",
        ):
            self.assertTrue((wbin / "_lib" / mod).is_file(), f"missing mounted tool: {mod}")

        # Build a minimal valid flat run inside isolated workspace
        ref = {"id": "p1", "version": "1"}
        port = {"instanceId": "1", "exchangeId": "1"}
        prep = {
            "modelHash": "iso",
            "model": {
                "reference": port,
                "instances": [{"id": "1", "process": ref, "exchanges": [{"id": "1", "unit": "kg", "flow": ref, "direction": "Output", "amount": 1.0}]}],
                "connections": [],
                "cutoffs": [],
            },
            "numeric": {
                "a": [[0]],
                "b": [[2.0]],
                "c": [[3.0]],
                "views": [{"port": port}],
                "reference": {"unit": "kg", "flow": ref},
                "inventoryAxes": [{"flow": {"id": "co2", "version": "1"}, "direction": "Output", "unit": "kg"}],
                "methodAxes": [{"id": "gwp", "name": "Climate change", "unit": "kg CO2e", "version": "1"}],
                "y": [1],
            },
        }
        prep_raw = json.dumps(prep).encode("utf-8")
        import hashlib as _hl
        calc = {
            "modelHash": "iso",
            "preparedArtifactSha256": _hl.sha256(prep_raw).hexdigest(),
            "completeLciaScores": True,
            "x": [1],
            "g": [2.0],
            "h": [6.0],
        }
        lcia = [{"id": "gwp", "name": "Climate change", "unit": "kg CO2e", "version": "1", "amount": 6.0}]
        run_dir = r1 / "work/sample_run"
        run_dir.mkdir(parents=True)
        (run_dir / "prepared.json").write_bytes(prep_raw)
        (run_dir / "result.json").write_text(json.dumps(calc), encoding="utf-8")
        (run_dir / "lcia_25.json").write_text(json.dumps(lcia), encoding="utf-8")

        # Strip PYTHONPATH completely and set PYTHON to current interpreter to prove zero main-repo dependency
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        clean_env["PYTHON"] = sys.executable
        chk = subprocess.run(
            [str(wbin / "lca-work"), "inspect", str(run_dir), "--materiality"],
            cwd=r1 / "work",
            env=clean_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(chk.returncode, 0, chk.stderr)
        payload = json.loads(chk.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["materiality"]["summary"]["unannotated_rows"], 1)
        self.assertEqual(
            payload["materiality"]["material_contributors"][0]["driving_flows"][0]["key"],
            "co2@1|Output|kg",
        )
        for cmd in (
            [str(wbin / "lca-work"), "--help"],
            [str(wbin / "lca-work"), "project", "--help"],
            [str(wbin / "lca-work"), "inspect", "--help"],
            [str(wbin / "lca-work"), "compare", "--help"],
            [str(wbin / "lca-work"), "compare", "runs", "--help"],
            [str(wbin / "lca-work"), "compare", "processes", "--help"],
            [str(wbin / "lca-work"), "compare", "cross", "--help"],
            [str(wbin / "lca-work"), "gate", "--help"],
            [str(wbin / "lca-work"), "release", "--help"],
            [str(wbin / "lca-work"), "compare", "runs", str(run_dir), str(run_dir)],
            [str(wbin / "lca-work"), "compare", "cross", str(run_dir)],
        ):
            proc = subprocess.run(cmd, cwd=r1 / "work", env=clean_env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{cmd}: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
