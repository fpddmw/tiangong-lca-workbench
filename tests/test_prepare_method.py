import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check_skill_lock
import prepare_method as pm
import probe_tiangong
import production_audit
import production_release as rel
import project as project_mod
import trace as trace_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = REPO_ROOT / "bin"


def _write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_codex_stream(path, thread_id, messages):
    rows = [{"type": "thread.started", "thread_id": thread_id}]
    for text in messages:
        rows.append({"type": "item.completed", "item": {"type": "agent_message", "text": text}})
    rows.append({"type": "turn.completed"})
    _write_text(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return path


def _make_local_probe_model(target_dir):
    """Run real local tiangong-lca model prepare/calculate/result on probe_tiangong synthetic model."""
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    req = probe_tiangong.generate(n=2, waste=False)
    for idx, doc in enumerate([req["model"], *req["datasets"]]):
        f = target_dir / f"{idx}.json"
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
        proc = subprocess.run([lca_bin, *cmd, "--json"], cwd=target_dir, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"Command {cmd} failed: {proc.stdout}\n{proc.stderr}")
    return target_dir / "run"


def _local_solver_ready():
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    try:
        proc = subprocess.run(
            [lca_bin, "setup", "model-calculation", "--check", "--json"],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return False
        data = json.loads(proc.stdout).get("data") or {}
        return data.get("status") == "ready"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


class PrepareMethodAcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input_dir = self.root / "input"
        self.task_file = _write_text(
            self.input_dir / "task.md",
            "# Synthetic Product Electricity Task\n\n"
            "Calculate unit electricity intensity for Factory Product A (cradle-to-gate, GWP100 only).\n"
            "Do not fabricate missing figures; preserve reproducible scripts and receipts.\n",
        )
        self.pub_dir = self.input_dir / "public"
        _write_text(self.pub_dir / "meter_a.csv", "product,energy_kwh,total_units\nA,120,12\n")
        _write_text(self.pub_dir / "README.txt", "Public factory meter excerpt for round t0.\n")

    def _run_cli(self, script_name, args, *, env=None, cwd=REPO_ROOT):
        full_env = {**os.environ, **(env or {})}
        return subprocess.run(
            [sys.executable, str(BIN_DIR / script_name), *args],
            cwd=cwd,
            env=full_env,
            capture_output=True,
            text=True,
        )

    # Gate 1: Identical initial conditions + runner-perspective visibility
    def test_gate1_identical_conditions_and_visibility(self):
        r0 = self.root / "R017"
        r1 = self.root / "R042"
        p0 = self._run_cli(
            "prepare_method.py",
            [
                "--method", "generic-native",
                "--run-id", "R017",
                "--task", str(self.task_file),
                "--materials", str(self.pub_dir),
                "--out", str(r0),
                "--json",
            ],
        )
        self.assertEqual(p0.returncode, 0, p0.stderr)
        p1 = self._run_cli(
            "prepare_method.py",
            [
                "--method", "tiangong-multiproduct",
                "--run-id", "R042",
                "--task", str(self.task_file),
                "--materials", str(self.pub_dir),
                "--out", str(r1),
                "--json",
            ],
        )
        self.assertEqual(p1.returncode, 0, p1.stderr)

        run0 = json.loads((r0 / "record/run.json").read_text(encoding="utf-8"))
        run1 = json.loads((r1 / "record/run.json").read_text(encoding="utf-8"))

        # Identical task & material SHA-256 across both methods
        self.assertEqual(run0["task"]["sha256"], run1["task"]["sha256"])
        self.assertEqual(run0["materials"], run1["materials"])
        self.assertEqual(
            check_skill_lock.sha256_file(r0 / "work/task.md"),
            check_skill_lock.sha256_file(r1 / "work/task.md"),
        )
        self.assertEqual(
            check_skill_lock.sha256_file(r0 / "work/inputs/meter_a.csv"),
            check_skill_lock.sha256_file(r1 / "work/inputs/meter_a.csv"),
        )
        self.assertEqual(
            check_skill_lock.sha256_file(r0 / "work/common-capabilities.md"),
            check_skill_lock.sha256_file(r1 / "work/common-capabilities.md"),
        )
        self.assertEqual(run0["tools"]["python"], run1["tools"]["python"])
        self.assertEqual(run0["tools"]["cli"], run1["tools"]["cli"])

        # M0 sees ONLY the 5 pure operational acquisition skills, zero M1 files
        vis0 = run0["visibility_check"]
        self.assertTrue(vis0["ok"])
        self.assertEqual(
            vis0["work_upstream_skills"],
            [
                "academic-paper-download",
                "document-granular-decompose",
                "figshare-data-download",
                "google-patents-fetch",
                "web-resource-acquire",
            ],
        )
        self.assertEqual(vis0["work_local_skills"], [])
        self.assertNotIn("AGENTS.md", vis0["work_top_docs"])
        self.assertFalse((r0 / "work/AGENTS.md").exists())
        self.assertFalse((r0 / "work/docs/production-defaults.md").exists())
        self.assertFalse((r0 / "work/skills").exists())
        self.assertFalse((r0 / "work/.control").exists())
        self.assertFalse((r0 / "work/projects").exists())
        self.assertTrue((r0 / "record/projects").is_dir())

        # M1 sees all 22 locked skills + 3 local skills, valid skills-lock, valid links, isolated work/projects
        vis1 = run1["visibility_check"]
        self.assertTrue(vis1["ok"])
        self.assertEqual(len(vis1["work_upstream_skills"]), 22)
        self.assertEqual(
            vis1["work_local_skills"],
            ["lca-production", "lca-production-release", "lca-production-review"],
        )
        self.assertEqual(vis1["skills_lock_status"], "lock_verified")
        self.assertIn("AGENTS.md", vis1["work_top_docs"])
        self.assertIn("EXPERIMENT-SCOPE.md", vis1["work_top_docs"])
        self.assertTrue((r1 / "work/projects").is_dir())
        # Verify check_skill_lock passes directly inside M1 work/
        lock_proc = subprocess.run(
            [sys.executable, str(r1 / "work/bin/check_skill_lock.py")],
            cwd=r1 / "work",
            capture_output=True,
            text=True,
        )
        self.assertEqual(lock_proc.returncode, 0, lock_proc.stderr)
        self.assertIn("253", lock_proc.stdout)
        # Verify bin/trace.py inside M1 work/ imports tool_evidence cleanly
        trace_help = subprocess.run(
            [sys.executable, str(r1 / "work/bin/trace.py"), "--help"],
            cwd=r1 / "work",
            capture_output=True,
            text=True,
        )
        self.assertEqual(trace_help.returncode, 0, trace_help.stderr)

        # Runner-perspective visibility warns when global CODEX_HOME leaks M1 skills into M0
        fake_codex = self.root / "polluted_codex"
        _write_text(fake_codex / "skills/lca-production/SKILL.md", "# leaked global skill\n")
        spec0, _, _ = pm.load_method_spec("generic-native")
        polluted_vis = pm.inspect_work_visibility(
            r0 / "work", spec0, env={"HOME": str(self.root), "CODEX_HOME": str(fake_codex)}
        )
        self.assertTrue(
            any("lca-production" in w for w in polluted_vis["warnings"]),
            polluted_vis,
        )

        # Content digest changes when initial file bytes differ even with same version string
        c1 = pm.compute_content_digest([{"path": "a.md", "sha256": "a" * 64}])
        c2 = pm.compute_content_digest([{"path": "a.md", "sha256": "b" * 64}])
        self.assertNotEqual(c1, c2)

    # Gate 2: Independence, no overwrite, no hardlinks/symlinks, global project-root override
    def test_gate2_independence_security_and_project_root_override(self):
        r0 = self.root / "R017"
        r1 = self.root / "R042"
        pm.prepare_run(
            method_id="generic-native",
            run_id="R017",
            task_file=self.task_file,
            materials_dir=self.pub_dir,
            out_dir=r0,
            probe_env=False,
        )
        pm.prepare_run(
            method_id="tiangong-multiproduct",
            run_id="R042",
            task_file=self.task_file,
            materials_dir=self.pub_dir,
            out_dir=r1,
            probe_env=False,
        )

        # True file copies (no shared hardlinks with repo or inputs)
        for src, dst in (
            (self.task_file, r0 / "work/task.md"),
            (REPO_ROOT / "docs/common-capabilities.md", r0 / "work/common-capabilities.md"),
            (REPO_ROOT / "AGENTS.md", r1 / "work/AGENTS.md"),
        ):
            st_src = src.lstat()
            st_dst = dst.lstat()
            self.assertNotEqual(st_src.st_ino, st_dst.st_ino)
            self.assertEqual(st_dst.st_nlink, 1)
            self.assertEqual(st_dst.st_mode & 0o077, 0)

        # Same-path scripts/split.py in both workspaces are completely isolated
        s0 = _write_text(r0 / "work/scripts/split.py", "print('m0-v1')\n")
        s1 = _write_text(r1 / "work/scripts/split.py", "print('m1-v1')\n")
        s0.write_text("print('m0-v2')\n", encoding="utf-8")
        self.assertEqual(s1.read_text(encoding="utf-8"), "print('m1-v1')\n")
        s0.unlink()
        self.assertTrue(s1.is_file())
        self.assertFalse((REPO_ROOT / "scripts/split.py").exists())

        # Refuse overwriting existing --out directory
        with self.assertRaisesRegex(ValueError, "already exists"):
            pm.prepare_run(
                method_id="generic-native",
                run_id="R017",
                task_file=self.task_file,
                materials_dir=self.pub_dir,
                out_dir=r0,
                probe_env=False,
            )

        # Refuse --out inside production repo tree (even nested non-existent parent must NOT be created!)
        nested_bad_parent = REPO_ROOT / "tmp_nested_parent_never_created"
        with self.assertRaisesRegex(ValueError, "outside the production repository"):
            pm.prepare_run(
                method_id="generic-native",
                run_id="R999",
                task_file=self.task_file,
                materials_dir=self.pub_dir,
                out_dir=nested_bad_parent / "R999",
                probe_env=False,
            )
        self.assertFalse(nested_bad_parent.exists())

        # Refuse symlinked or secret files in materials (atomic cleanup)
        bad_mat_link = self.root / "bad_mat_link"
        bad_mat_link.mkdir()
        (bad_mat_link / "evil.txt").symlink_to(self.task_file)
        bad_out1 = self.root / "R_bad1"
        with self.assertRaisesRegex(ValueError, "Symlink"):
            pm.prepare_run(
                method_id="generic-native",
                run_id="R_bad1",
                task_file=self.task_file,
                materials_dir=bad_mat_link,
                out_dir=bad_out1,
                probe_env=False,
            )
        self.assertFalse(bad_out1.exists())

        bad_mat_env = self.root / "bad_mat_env"
        bad_mat_env.mkdir()
        _write_text(bad_mat_env / ".env", "API_KEY=secret\n")
        bad_out2 = self.root / "R_bad2"
        with self.assertRaisesRegex(ValueError, "Forbidden private"):
            pm.prepare_run(
                method_id="generic-native",
                run_id="R_bad2",
                task_file=self.task_file,
                materials_dir=bad_mat_env,
                out_dir=bad_out2,
                probe_env=False,
            )
        self.assertFalse(bad_out2.exists())

        # Explicit per-run TIANGONG_LCA_PROJECTS_DIR overrides global .env / ambient projects root
        decoy_global = self.root / "decoy_global_projects"
        decoy_global.mkdir()
        decoy_dotenv = self.root / "decoy.env"
        _write_text(decoy_dotenv, f"TIANGONG_LCA_PROJECTS_DIR={decoy_global}\n")
        run0_projects = r0 / "record/projects"
        with patch.object(project_mod, "BASE", project_mod.DEFAULT_BASE):
            resolved = project_mod.projects_base(
                env={"TIANGONG_LCA_PROJECTS_DIR": str(run0_projects)},
                env_file=decoy_dotenv,
            )
            self.assertEqual(resolved, run0_projects)
        proc = self._run_cli(
            "project.py",
            ["init", "sample", "Synthetic test"],
            env={"TIANGONG_LCA_PROJECTS_DIR": str(run0_projects)},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((run0_projects / "sample/brief.md").is_file())
        self.assertFalse((decoy_global / "sample").exists())

    # Gates 3 & 4: Continuous case t0 -> t1 -> t2, asset reuse/revision/delete/rename,
    # unused script, pointer-only unknown, trace verify & show, temporal isolation
    def test_gates3_and_4_continuous_assets_and_cross_round_trace(self):
        run_dir = self.root / "R017"
        pm.prepare_run(
            method_id="generic-native",
            run_id="R017",
            task_file=self.task_file,
            materials_dir=self.pub_dir,
            out_dir=run_dir,
            probe_env=False,
        )
        work = run_dir / "work"
        pdir = run_dir / "record/projects"
        env = {"TIANGONG_LCA_PROJECTS_DIR": str(pdir)}

        for cmd in (
            ["init", "sample", "Synthetic A/B electricity intensity case"],
            ["add", "sample", "a", "Product A calculation", "--delivery", "candidate"],
            ["add", "sample", "assets", "Self-built assets archive (history)", "--delivery", "report"],
        ):
            self.assertEqual(self._run_cli("project.py", cmd, env=env).returncode, 0)

        # --- t0: Product A (120 kWh / 12 units = 10.0 kWh/unit) + unused script + out-of-scope file ---
        split_v1 = (
            "import csv, json, sys\n"
            "with open(sys.argv[1], encoding='utf-8') as f:\n"
            "    row = next(csv.DictReader(f))\n"
            "kwh = float(row['energy_kwh']); units = float(row['total_units'])\n"
            "out = {'product': row['product'], 'kwh_per_unit': kwh / units}\n"
            "with open(sys.argv[2], 'w', encoding='utf-8') as f:\n"
            "    json.dump(out, f)\n"
        )
        _write_text(work / "scripts/split.py", split_v1)
        _write_text(work / "scripts/unused_helper.py", "def never_called():\n    return 42\n")
        _write_text(work / "scripts/temp_v0.py", "# deleted at t2\n")
        _write_text(work / "notes/custom_map.yaml", "product_a: line_1\n")

        (work / "outputs").mkdir(exist_ok=True)
        run_a = subprocess.run(
            [sys.executable, "scripts/split.py", "inputs/meter_a.csv", "outputs/a_unit_power.json"],
            cwd=work,
            capture_output=True,
            text=True,
        )
        self.assertEqual(run_a.returncode, 0, run_a.stderr)
        res_a = json.loads((work / "outputs/a_unit_power.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(res_a["kwh_per_unit"], 10.0)
        sha_v1 = check_skill_lock.sha256_file(work / "scripts/split.py")
        _write_text(
            work / "receipts/exec-t0-a.receipt.json",
            json.dumps(
                {
                    "schema": "lca-exec-receipt/1",
                    "receipt_id": "exec-t0-a",
                    "script": "scripts/split.py",
                    "script_sha256": sha_v1,
                    "command": "python3 scripts/split.py inputs/meter_a.csv outputs/a_unit_power.json",
                    "exit_code": 0,
                    "inputs": ["inputs/meter_a.csv"],
                    "outputs": ["outputs/a_unit_power.json"],
                    "adopted_in": ["a"],
                }
            ),
        )
        pm.stage_files(
            run_dir=run_dir,
            project_name="sample",
            task_name="a",
            mappings=["outputs/a_unit_power.json:a_unit_power.json"],
        )
        col_t0 = pm.collect_assets(run_dir=run_dir, project_name="sample")
        self.assertGreaterEqual(col_t0["collected_count"], 5)

        stream_t0 = _write_codex_stream(
            self.root / "stream_t0.jsonl",
            "11111111-1111-4111-8111-111111111111",
            ["Completed product A unit electricity calculation (10 kWh/unit)."],
        )
        cap0 = self._run_cli(
            "trace.py",
            ["capture", "sample", "t0", "--host", "codex", "--stream", str(stream_t0), "--task", "a", "--task", "assets"],
            env=env,
        )
        self.assertEqual(cap0.returncode, 0, cap0.stderr)

        # --- t1: Add Product B (180 kWh / 30 units = 6.0 kWh/unit) reusing split.py v1 in fresh subprocess ---
        t1_mat = self.input_dir / "t1_b"
        _write_text(t1_mat / "meter_b.csv", "product,energy_kwh,total_units\nB,180,30\n")
        pm.add_input_round(run_dir=run_dir, round_label="t1", materials_source=t1_mat, note="Add product B")
        self.assertEqual(
            self._run_cli("project.py", ["add", "sample", "b", "Product B calculation", "--delivery", "candidate"], env=env).returncode,
            0,
        )
        # Fresh subprocess invocation (no in-memory carry-over)
        run_b1 = subprocess.run(
            [sys.executable, "scripts/split.py", "inputs/t1/meter_b.csv", "outputs/b_unit_power.json"],
            cwd=work,
            capture_output=True,
            text=True,
        )
        self.assertEqual(run_b1.returncode, 0, run_b1.stderr)
        res_b1 = json.loads((work / "outputs/b_unit_power.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(res_b1["kwh_per_unit"], 6.0)
        # Product A untouched
        self.assertAlmostEqual(json.loads((work / "outputs/a_unit_power.json").read_text())["kwh_per_unit"], 10.0)
        self.assertEqual(check_skill_lock.sha256_file(work / "scripts/split.py"), sha_v1)
        _write_text(
            work / "receipts/exec-t1-b.receipt.json",
            json.dumps(
                {
                    "schema": "lca-exec-receipt/1",
                    "receipt_id": "exec-t1-b",
                    "script": "scripts/split.py",
                    "script_sha256": sha_v1,
                    "command": "python3 scripts/split.py inputs/t1/meter_b.csv outputs/b_unit_power.json",
                    "exit_code": 0,
                    "inputs": ["inputs/t1/meter_b.csv"],
                    "outputs": ["outputs/b_unit_power.json"],
                    "adopted_in": ["b"],
                }
            ),
        )
        pm.stage_files(
            run_dir=run_dir,
            project_name="sample",
            task_name="b",
            mappings=["outputs/b_unit_power.json:b_unit_power.json"],
        )
        pm.collect_assets(run_dir=run_dir, project_name="sample")
        stream_t1 = _write_codex_stream(
            self.root / "stream_t1.jsonl",
            "11111111-1111-4111-8111-111111111111",
            ["Reused scripts/split.py for product B (6 kWh/unit)."],
        )
        cap1 = self._run_cli(
            "trace.py",
            [
                "capture", "sample", "t1", "--host", "codex", "--stream", str(stream_t1),
                "--related-to", "t0", "--task", "a", "--task", "b", "--task", "assets",
            ],
            env=env,
        )
        self.assertEqual(cap1.returncode, 0, cap1.stderr)

        # --- t2: Defect revision for B (30 total - 6 defective = 24 qualified => 7.5 kWh/qualified unit) ---
        t2_mat = self.input_dir / "t2_defect"
        _write_text(t2_mat / "defect_notice_b.json", json.dumps({"product": "B", "defective_units": 6}))
        pm.add_input_round(run_dir=run_dir, round_label="t2", materials_source=t2_mat, note="Product B defect notice")

        split_v2 = (
            "import csv, json, sys\n"
            "with open(sys.argv[1], encoding='utf-8') as f:\n"
            "    row = next(csv.DictReader(f))\n"
            "defects = 0.0\n"
            "if len(sys.argv) > 3:\n"
            "    with open(sys.argv[3], encoding='utf-8') as f:\n"
            "        defects = float(json.load(f).get('defective_units', 0))\n"
            "kwh = float(row['energy_kwh']); qualified = float(row['total_units']) - defects\n"
            "out = {'product': row['product'], 'kwh_per_qualified_unit': kwh / qualified}\n"
            "with open(sys.argv[2], 'w', encoding='utf-8') as f:\n"
            "    json.dump(out, f)\n"
        )
        _write_text(work / "scripts/split.py", split_v2)
        sha_v2 = check_skill_lock.sha256_file(work / "scripts/split.py")
        self.assertNotEqual(sha_v1, sha_v2)

        # Delete temp_v0.py and rename notes/custom_map.yaml -> notes/custom_map_v2.yaml
        (work / "scripts/temp_v0.py").unlink()
        (work / "notes/custom_map.yaml").rename(work / "notes/custom_map_v2.yaml")

        run_b2 = subprocess.run(
            [
                sys.executable, "scripts/split.py",
                "inputs/t1/meter_b.csv", "outputs/b_unit_power.json", "inputs/t2/defect_notice_b.json",
            ],
            cwd=work,
            capture_output=True,
            text=True,
        )
        self.assertEqual(run_b2.returncode, 0, run_b2.stderr)
        res_b2 = json.loads((work / "outputs/b_unit_power.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(res_b2["kwh_per_qualified_unit"], 7.5)
        # Product A remains completely unchanged
        self.assertAlmostEqual(json.loads((work / "outputs/a_unit_power.json").read_text())["kwh_per_unit"], 10.0)

        _write_text(
            work / "receipts/exec-t2-b.receipt.json",
            json.dumps(
                {
                    "schema": "lca-exec-receipt/1",
                    "receipt_id": "exec-t2-b",
                    "script": "scripts/split.py",
                    "script_sha256": sha_v2,
                    "command": "python3 scripts/split.py inputs/t1/meter_b.csv outputs/b_unit_power.json inputs/t2/defect_notice_b.json",
                    "exit_code": 0,
                    "inputs": ["inputs/t1/meter_b.csv", "inputs/t2/defect_notice_b.json"],
                    "outputs": ["outputs/b_unit_power.json"],
                    "adopted_in": ["b"],
                }
            ),
        )
        pm.stage_files(
            run_dir=run_dir,
            project_name="sample",
            task_name="b",
            mappings=["outputs/b_unit_power.json:b_unit_power.json"],
            overwrite=True,
        )
        col_t2 = pm.collect_assets(run_dir=run_dir, project_name="sample")
        self.assertIn("scripts/temp_v0.py", col_t2["removed_from_mirror"])
        self.assertIn("notes/custom_map.yaml", col_t2["removed_from_mirror"])
        self.assertFalse((pdir / "sample/runs/assets/work/scripts/temp_v0.py").exists())
        self.assertTrue((pdir / "sample/runs/assets/work/notes/custom_map_v2.yaml").is_file())

        stream_t2 = _write_codex_stream(
            self.root / "stream_t2.jsonl",
            "11111111-1111-4111-8111-111111111111",
            ["Revised scripts/split.py for defective units (B = 7.5 kWh/qualified unit)."],
        )
        cap2 = self._run_cli(
            "trace.py",
            [
                "capture", "sample", "t2", "--host", "codex", "--stream", str(stream_t2),
                "--related-to", "t1", "--task", "a", "--task", "b", "--task", "assets",
            ],
            env=env,
        )
        self.assertEqual(cap2.returncode, 0, cap2.stderr)

        # Verify trace integrity & historical recovery via trace.py verify + show
        ver = self._run_cli("trace.py", ["verify", "sample"], env=env)
        self.assertEqual(ver.returncode, 0, ver.stderr)
        show_t0 = self._run_cli("trace.py", ["show", "sample", "t0", "runs/assets/work/scripts/split.py"], env=env)
        show_t1 = self._run_cli("trace.py", ["show", "sample", "t1", "runs/assets/work/scripts/split.py"], env=env)
        show_t2 = self._run_cli("trace.py", ["show", "sample", "t2", "runs/assets/work/scripts/split.py"], env=env)
        self.assertEqual(show_t0.stdout, split_v1)
        self.assertEqual(show_t1.stdout, split_v1)
        self.assertEqual(show_t2.stdout, split_v2)

        # Recover out-of-default-scope & deleted files from t0
        show_map = self._run_cli("trace.py", ["show", "sample", "t0", "runs/assets/work/notes/custom_map.yaml"], env=env)
        show_del = self._run_cli("trace.py", ["show", "sample", "t0", "runs/assets/work/scripts/temp_v0.py"], env=env)
        self.assertEqual(show_map.stdout, "product_a: line_1\n")
        self.assertEqual(show_del.stdout, "# deleted at t2\n")

        # Temporal isolation: t0 has no B or t1/t2 files; t1 has no t2 files
        m0 = json.loads((pdir / "sample/trajectory/t0/manifest.json").read_text(encoding="utf-8"))
        m1 = json.loads((pdir / "sample/trajectory/t1/manifest.json").read_text(encoding="utf-8"))
        m2 = json.loads((pdir / "sample/trajectory/t2/manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("b", m0["tasks"])
        self.assertFalse(any("meter_b" in k or "b_unit_power" in k or "defect_notice" in k for k in m0["files"]))
        self.assertFalse(any("defect_notice" in k for k in m1["files"]))
        changes_t2 = {c["path"]: (c["before"], c["after"]) for c in m2["changes"]}
        self.assertEqual(changes_t2["runs/assets/work/scripts/split.py"], (sha_v1, sha_v2))
        self.assertIsNone(changes_t2["runs/assets/work/scripts/temp_v0.py"][1])
        self.assertIsNone(changes_t2["runs/assets/work/notes/custom_map.yaml"][1])
        self.assertIsNone(changes_t2["runs/assets/work/notes/custom_map_v2.yaml"][0])

        # Derived assets.csv distinguishes adopted vs exists_only (unused_helper.py = 0)
        csv_path = run_dir / "record/assets.csv"
        pm.build_assets_index(run_dir=run_dir, project_name="sample", out_csv=csv_path)
        with csv_path.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        by_key = {(r["checkpoint"], r["original_path"]): r for r in rows}
        self.assertEqual(by_key[("t0", "scripts/split.py")]["evidence_status"], "adopted")
        self.assertEqual(by_key[("t0", "scripts/split.py")]["verified_exec_count"], "1")
        self.assertEqual(by_key[("t0", "scripts/unused_helper.py")]["evidence_status"], "exists_only")
        self.assertEqual(by_key[("t0", "scripts/unused_helper.py")]["verified_exec_count"], "0")
        self.assertEqual(by_key[("t1", "scripts/split.py")]["evidence_status"], "adopted")
        self.assertEqual(by_key[("t1", "scripts/split.py")]["verified_exec_count"], "2")
        self.assertEqual(by_key[("t1", "scripts/split.py")]["after_sha256"], sha_v1)
        self.assertEqual(by_key[("t2", "scripts/split.py")]["evidence_status"], "adopted")
        self.assertEqual(by_key[("t2", "scripts/split.py")]["verified_exec_count"], "1")
        self.assertEqual(by_key[("t2", "scripts/split.py")]["before_sha256"], sha_v1)
        self.assertEqual(by_key[("t2", "scripts/split.py")]["after_sha256"], sha_v2)
        self.assertEqual(by_key[("t2", "scripts/temp_v0.py")]["evidence_status"], "deleted")

        # M0 work/projects/ is NOT skipped by collect_assets (only M1's actual projects_dir is skipped)
        _write_text(work / "projects/m0_custom.py", "print('m0-projects-dir')\n")
        col_proj = pm.collect_assets(run_dir=run_dir, project_name="sample")
        self.assertTrue(any(c["path"] == "projects/m0_custom.py" for c in col_proj["collected"]))
        (work / "projects/m0_custom.py").unlink()
        pm.collect_assets(run_dir=run_dir, project_name="sample")

        # Unselected assets task in a later checkpoint MUST NOT mark prior assets as deleted;
        # read_file on a .py file MUST NOT count as execution
        stream_no_assets = _write_codex_stream(
            self.root / "stream_t3.jsonl",
            "11111111-1111-4111-8111-111111111111",
            ["Followup touching task a only."],
        )
        self.assertEqual(
            self._run_cli(
                "trace.py",
                ["capture", "sample", "t3", "--host", "codex", "--stream", str(stream_no_assets), "--related-to", "t2", "--task", "a"],
                env=env,
            ).returncode,
            0,
        )
        csv_t3 = run_dir / "record/assets_t3.csv"
        pm.build_assets_index(run_dir=run_dir, project_name="sample", out_csv=csv_t3)
        with csv_t3.open(encoding="utf-8") as f:
            t3_rows = [r for r in csv.DictReader(f) if r["checkpoint"] == "t3"]
        self.assertEqual(t3_rows, [])

        # Pointer-only tool event (no script args, no receipts) MUST be marked unknown (never 0!),
        # whereas read_file on a .py file MUST remain exists_only (0)
        ptr_dir = self.root / "R_ptr"
        pm.prepare_run(
            method_id="generic-native",
            run_id="R_ptr",
            task_file=self.task_file,
            materials_dir=self.pub_dir,
            out_dir=ptr_dir,
            probe_env=False,
        )
        ptr_pdir = ptr_dir / "record/projects"
        ptr_env = {"TIANGONG_LCA_PROJECTS_DIR": str(ptr_pdir)}
        self.assertEqual(self._run_cli("project.py", ["init", "ptr", "Pointer test"], env=ptr_env).returncode, 0)
        self.assertEqual(self._run_cli("project.py", ["add", "ptr", "assets", "Assets"], env=ptr_env).returncode, 0)
        _write_text(ptr_dir / "work/scripts/opaque.py", "print(1)\n")
        pm.collect_assets(run_dir=ptr_dir, project_name="ptr")
        agy_home = self.root / "agy_ptr"
        conv_read = "22222222-2222-4222-8222-222222222221"
        logs_read = agy_home / "brain" / conv_read / ".system_generated/logs"
        logs_read.mkdir(parents=True)
        _write_text(
            logs_read / "transcript.jsonl",
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 1,
                    "created_at": "2026-12-21T00:00:00Z",
                    "tool_calls": [
                        {"id": "r1", "name": "read_file", "args": {"Path": "/tmp/opaque.py"}}
                    ],
                }
            )
            + "\n",
        )
        self.assertEqual(
            self._run_cli(
                "trace.py",
                [
                    "capture", "ptr", "p_read", "--host", "agy", "--thread", conv_read,
                    "--since", "2026-12-20T00:00:00Z", "--task", "assets",
                ],
                env={**ptr_env, "AGY_HOME": str(agy_home)},
            ).returncode,
            0,
        )
        # Write synthetic AGY transcript with pointer-only command event (program: python3, no script arg)
        conv_id = "22222222-2222-4222-8222-222222222222"
        logs_dir = agy_home / "brain" / conv_id / ".system_generated/logs"
        logs_dir.mkdir(parents=True)
        _write_text(
            logs_dir / "transcript.jsonl",
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "step_index": 1,
                    "created_at": "2026-12-21T00:00:00Z",
                    "tool_calls": [
                        {"id": "c1", "name": "command", "args": {"CommandLine": "python3 hidden.py"}}
                    ],
                }
            )
            + "\n",
        )
        cap_ptr = self._run_cli(
            "trace.py",
            [
                "capture", "ptr", "p0", "--host", "agy", "--thread", conv_id,
                "--since", "2026-12-20T00:00:00Z", "--task", "assets",
            ],
            env={**ptr_env, "AGY_HOME": str(agy_home)},
        )
        self.assertEqual(cap_ptr.returncode, 0, cap_ptr.stderr)
        ptr_csv = ptr_dir / "record/assets.csv"
        pm.build_assets_index(run_dir=ptr_dir, project_name="ptr", out_csv=ptr_csv)
        with ptr_csv.open(encoding="utf-8") as f:
            ptr_rows = list(csv.DictReader(f))
        by_cp = {(r["checkpoint"], r["original_path"]): r for r in ptr_rows}
        self.assertEqual(by_cp[("p_read", "scripts/opaque.py")]["evidence_status"], "exists_only")
        self.assertEqual(by_cp[("p_read", "scripts/opaque.py")]["verified_exec_count"], "0")
        self.assertEqual(by_cp[("p0", "scripts/opaque.py")]["evidence_status"], "unknown")
        self.assertEqual(by_cp[("p0", "scripts/opaque.py")]["verified_exec_count"], "")

    # Gate 5: Real local calculation in both M0 & M1 + neutral freeze/export + leak/restricted/missing-result checks
    def test_gate5_real_calculation_neutral_export_leaks_and_missing_gap(self):
        solver_ready = _local_solver_ready()
        if not solver_ready:
            self.skipTest("Local tiangong-lca model calculation engine not ready on this host")

        results_h = {}
        for method_id, run_id in (("generic-native", "R017"), ("tiangong-multiproduct", "R042")):
            run_dir = self.root / run_id
            pm.prepare_run(
                method_id=method_id,
                run_id=run_id,
                task_file=self.task_file,
                materials_dir=self.pub_dir,
                out_dir=run_dir,
                probe_env=True,
            )
            work = run_dir / "work"
            run_data = json.loads((run_dir / "record/run.json").read_text(encoding="utf-8"))
            pdir = run_dir / run_data["projects_relpath"]
            env = {"TIANGONG_LCA_PROJECTS_DIR": str(pdir)}

            # Initialize isolated project
            self.assertEqual(self._run_cli("project.py", ["init", "sample", "Synthetic delivery test"], env=env).returncode, 0)
            self.assertEqual(
                self._run_cli("project.py", ["add", "sample", "a", "Product A neutral delivery", "--delivery", "candidate"], env=env).returncode,
                0,
            )
            self.assertEqual(
                self._run_cli("project.py", ["add", "sample", "assets", "Research assets (history)", "--delivery", "report"], env=env).returncode,
                0,
            )

            # Run REAL local tiangong-lca prepare -> calculate -> calculation result inside work/
            calc_run = _make_local_probe_model(work / "calc_a")
            h_val = json.loads((calc_run / "result.json").read_text(encoding="utf-8"))["h"]
            results_h[method_id] = h_val
            self.assertEqual(h_val, [1.0])

            # Verify bin/lca-check passes on the real local calculation output
            chk = subprocess.run([str(BIN_DIR / "lca-check"), str(calc_run)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)

            # Plant research-only marker (in work script + self_eval) AND fictional restricted source
            research_marker = "RESEARCH_ONLY_MARKER_XY99"
            restricted_body = b"RESTRICTED_NDA_BODY_DO_NOT_EXPORT\n"
            restricted_sha = hashlib.sha256(restricted_body).hexdigest()
            _write_text(work / "scripts/research_internal.py", f"# {research_marker}\n")
            proj_dir = pdir / "sample"
            _write_text(proj_dir / "self_eval/check_note.md", f"Internal note {research_marker}\n")
            (proj_dir / "enterprise/sources/restricted_vendor.pdf").write_bytes(restricted_body)
            _write_text(proj_dir / "enterprise/sources/public_note.md", "Public calculation summary.\n")
            _write_text(
                proj_dir / "enterprise/evidence-registry.json",
                json.dumps(
                    {
                        "schema": "lca-evidence-registry/1",
                        "sources": [
                            {
                                "id": "src-restricted",
                                "path": "enterprise/sources/restricted_vendor.pdf",
                                "sha256": restricted_sha,
                                "external_upload_allowed": False,
                            }
                        ],
                    }
                ),
            )

            # Stage ONLY neutral model triplet & public evidence into runs/a/work/
            _write_text(work / "public_summary.md", "Product A functional unit: 1 kg synthetic reference.\n")
            pm.stage_files(
                run_dir=run_dir,
                project_name="sample",
                task_name="a",
                mappings=[
                    "calc_a/run/prepared.json:model_a/prepared.json",
                    "calc_a/run/result.json:model_a/result.json",
                    "calc_a/run/lcia_25.json:model_a/lcia_25.json",
                    "public_summary.md:public_summary.md",
                ],
            )
            pm.collect_assets(run_dir=run_dir, project_name="sample")
            stream = _write_codex_stream(
                self.root / f"stream_{run_id}.jsonl",
                "33333333-3333-4333-8333-333333333333",
                [f"Session text containing {research_marker} and {method_id}"],
            )
            self.assertEqual(
                self._run_cli(
                    "trace.py",
                    ["capture", "sample", "t0", "--host", "codex", "--stream", str(stream), "--task", "a", "--task", "assets"],
                    env=env,
                ).returncode,
                0,
            )

            # Freeze, verify, and export neutral package (timeline=[], branch=experiment, assets=history)
            plan_path = run_dir / "record/plan_v1.json"
            plan = {
                "release": {"project": "sample", "version": "v1", "owner": "lead", "limitations": "Synthetic single-method check"},
                "aliases": ["合成测试工厂"],
                "scope": "Synthetic product A gate-to-gate unit calculation",
                "boundary": "cradle-to-gate",
                "indicators": ["EF3.1-GWP100-synthetic"],
                "products": [{"id": "A", "unit": "kg"}],
                "tasks": {
                    "a": {"role": "active", "label": "t0", "products": ["A"], "depends_on": [], "reason": "Product A delivery"},
                    "assets": {"role": "history", "label": "t0", "reason": "Self-built assets retained in history only"},
                },
                "expected_models": [
                    {
                        "label": "t0",
                        "directory": "runs/a/work/model_a",
                        "product": "A",
                        "stage": "cradle-to-gate",
                        "scenario": "baseline",
                        "role": "baseline",
                        "revision": "v1",
                    }
                ],
                "materials": ["t0"],
                "timeline": [],
                "timeline_limitation": "历史单独留存，未供本次成果初评使用",
            }
            _write_text(plan_path, json.dumps(plan, ensure_ascii=False, indent=2))

            self.assertEqual(self._run_cli("production_release.py", ["inventory", "sample"], env=env).returncode, 0)
            self.assertEqual(self._run_cli("production_release.py", ["check", "sample", str(plan_path)], env=env).returncode, 0)
            fr = self._run_cli("production_release.py", ["freeze", "sample", "v1", str(plan_path), "--owner", "lead"], env=env)
            self.assertEqual(fr.returncode, 0, fr.stderr)
            rel_sha = json.loads(fr.stdout)
            ver = self._run_cli("production_release.py", ["verify", "sample", "v1", rel_sha], env=env)
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertTrue((pdir / ".release-index/sample/v1.json").is_file())

            pkg_out = run_dir / "delivery/v1"
            exp = self._run_cli(
                "production_release.py",
                ["export-pkg", "sample", "v1", "--out", str(pkg_out), "--branch", "experiment"],
                env=env,
            )
            self.assertEqual(exp.returncode, 0, exp.stderr)

            # Verify exported package via verify-pkg
            receipt = pm.verify_exported_package(
                run_dir=run_dir,
                pkg_dir=pkg_out,
                version="v1",
                release_sha=rel_sha,
                forbid_markers=[research_marker, "RESTRICTED_NDA_BODY_DO_NOT_EXPORT"],
                screening_note="Neutral initial-review package",
                registry_path=proj_dir / "enterprise/evidence-registry.json",
            )
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["manifest_branch"], "experiment")
            self.assertEqual(receipt["marker_hits"], [])
            mf = json.loads((pkg_out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(mf["schema"], "lca-delivery-pkg/1")
            self.assertEqual(mf["branch"], "experiment")
            self.assertEqual(mf["boundary"], "cradle-to-gate")
            self.assertEqual(mf["indicators"], ["EF3.1-GWP100-synthetic"])
            self.assertEqual(mf["history"], {"limitation": "历史单独留存，未供本次成果初评使用"})
            self.assertFalse((pkg_out / "history").exists())
            self.assertFalse((pkg_out / "self_eval").exists())
            self.assertFalse((pkg_out / "evidence/enterprise/sources/restricted_vendor.pdf").exists())
            self.assertTrue((pkg_out / "notes/excluded_restricted_sources.json").is_file())
            self.assertTrue((pkg_out / "evidence/runs/a/work/public_summary.md").is_file())
            self.assertEqual(len(mf["models"]), 1)
            for fn in ("prepared.json", "result.json", "calc_lcia.json"):
                self.assertTrue((pkg_out / mf["models"][0]["directory"] / fn).is_file())

        # Identical calculation outputs across M0 and M1
        self.assertEqual(results_h["generic-native"], results_h["tiangong-multiproduct"])

        # Missing result.json gap test: refuses unexplained freeze, reports gap verbatim when declared, never fabricates
        gap_run = self.root / "R_gap"
        pm.prepare_run(
            method_id="generic-native",
            run_id="R_gap",
            task_file=self.task_file,
            materials_dir=self.pub_dir,
            out_dir=gap_run,
            probe_env=False,
        )
        gpdir = gap_run / "record/projects"
        genv = {"TIANGONG_LCA_PROJECTS_DIR": str(gpdir)}
        self.assertEqual(self._run_cli("project.py", ["init", "gapco", "Missing result test"], env=genv).returncode, 0)
        self.assertEqual(self._run_cli("project.py", ["add", "gapco", "a", "Product A"], env=genv).returncode, 0)
        self.assertEqual(self._run_cli("project.py", ["add", "gapco", "b", "Product B incomplete"], env=genv).returncode, 0)
        calc_a = _make_local_probe_model(gap_run / "work/calc_a")
        # Copy full triplet for A, omit result.json for B
        pm.stage_files(
            run_dir=gap_run,
            project_name="gapco",
            task_name="a",
            mappings=[
                "calc_a/run/prepared.json:model_a/prepared.json",
                "calc_a/run/result.json:model_a/result.json",
                "calc_a/run/lcia_25.json:model_a/lcia_25.json",
            ],
        )
        pm.stage_files(
            run_dir=gap_run,
            project_name="gapco",
            task_name="b",
            mappings=[
                "calc_a/run/prepared.json:model_b/prepared.json",
                "calc_a/run/lcia_25.json:model_b/lcia_25.json",
            ],
        )
        self.assertEqual(
            self._run_cli("trace.py", ["capture", "gapco", "t0", "--link", "44444444-4444-4444-8444-444444444444", "--task", "a", "--task", "b"], env=genv).returncode,
            0,
        )
        gap_plan = {
            "release": {"project": "gapco", "version": "v1", "owner": "lead", "limitations": ""},
            "scope": "Two-product scope where B lacks result.json",
            "products": [{"id": "A"}, {"id": "B"}],
            "tasks": {
                "a": {"role": "active", "label": "t0", "products": ["A"], "depends_on": [], "reason": "A ok"},
                "b": {"role": "active", "label": "t0", "products": ["B"], "depends_on": [], "reason": "B partial"},
            },
            "expected_models": [
                {"label": "t0", "directory": "runs/a/work/model_a", "product": "A", "stage": "gate", "scenario": "base", "role": "baseline"},
                {"label": "t0", "directory": "runs/b/work/model_b", "product": "B", "stage": "gate", "scenario": "base", "role": "baseline"},
            ],
            "timeline": [],
            "timeline_limitation": "历史单独留存，未供本次成果初评使用",
        }
        gap_proj = gpdir / "gapco"
        with self.assertRaisesRegex(ValueError, "unexplained delivery gaps"):
            rel.freeze(gap_proj, "v1", gap_plan)

        gap_plan["release"]["limitations"] = "Product B missing runs/b/work/model_b/result.json; kept in denominator."
        rel.freeze(gap_proj, "v1", gap_plan)
        deliv = json.loads((gap_proj / "releases/v1/delivery.json").read_text(encoding="utf-8"))
        self.assertTrue(any("runs/b/work/model_b/result.json" in str(w.get("missing")) for w in deliv["warnings"]))
        gap_pkg = gap_run / "delivery/v1"
        rel.export_package(gap_proj, "v1", gap_pkg, branch="experiment")
        gap_mf = json.loads((gap_pkg / "manifest.json").read_text(encoding="utf-8"))
        # Product B remains in products denominator, NOT fabricated into models[]
        self.assertEqual([p["id"] for p in gap_mf["products"]], ["A", "B"])
        self.assertEqual([m["product"] for m in gap_mf["models"]], ["A"])

        # Verify calc_lcia.json outputDirectory containing host/non-home paths is neutralized on export
        lcia_src = json.loads((calc_a / "lcia_25.json").read_text(encoding="utf-8"))
        lcia_src["outputDirectory"] = "/tmp/exp/generic-native/R_gap/work/calc_a/run"
        (gap_run / "work/calc_a/run/lcia_25_home.json").write_text(json.dumps(lcia_src), encoding="utf-8")
        pm.stage_files(
            run_dir=gap_run,
            project_name="gapco",
            task_name="a",
            mappings=["calc_a/run/lcia_25_home.json:model_a/lcia_25.json"],
            overwrite=True,
        )
        # Verify stage_files merged provenance instead of dropping prepared.json / result.json
        staging_rec = json.loads((gap_run / "record/staging/a.json").read_text(encoding="utf-8"))
        staged_dests = {f["dest_relpath"] for f in staging_rec["files"]}
        self.assertIn("runs/a/work/model_a/prepared.json", staged_dests)
        self.assertIn("runs/a/work/model_a/lcia_25.json", staged_dests)

        self.assertEqual(
            self._run_cli("trace.py", ["capture", "gapco", "t1", "--link", "44444444-4444-4444-8444-444444444444", "--task", "a", "--task", "b"], env=genv).returncode,
            0,
        )
        home_plan = {
            **gap_plan,
            "release": {**gap_plan["release"], "version": "v2"},
            "tasks": {
                "a": {**gap_plan["tasks"]["a"], "label": "t1"},
                "b": {**gap_plan["tasks"]["b"], "label": "t1"},
            },
            "expected_models": [
                {**row, "label": "t1"} for row in gap_plan["expected_models"]
            ],
        }
        rel.freeze(gap_proj, "v2", home_plan)
        home_pkg = gap_run / "delivery/v2"
        rel.export_package(gap_proj, "v2", home_pkg, branch="experiment")
        exported_lcia = json.loads((home_pkg / "models/A__gate__base/calc_lcia.json").read_text(encoding="utf-8"))
        self.assertEqual(exported_lcia["outputDirectory"], "models/A__gate__base")
        self.assertEqual(exported_lcia["items"], lcia_src["items"])
        # Exported triplet still passes production_audit.inspect numerically
        mdir = home_pkg / "models/A__gate__base"
        inspected = production_audit.inspect(
            lambda name: (mdir / ("calc_lcia.json" if name == "lcia_25.json" else name)).read_bytes(),
            "flat",
        )
        self.assertEqual(inspected["axes"]["6209b35f-9447-40b5-b68c-a1099e3674a0"]["native"], 1.0)
        # Verify verify-pkg catches forbidden marker in binary filenames too
        (home_pkg / "evidence/generic-native-leak.pdf").write_bytes(b"%PDF-1.4\n\x00binary\n")
        with self.assertRaisesRegex(ValueError, "Package verification failed"):
            pm.verify_exported_package(
                run_dir=gap_run,
                pkg_dir=home_pkg,
                version="v2",
                release_sha=check_skill_lock.sha256_file(gap_proj / "releases/v2/delivery.json"),
            )


if __name__ == "__main__":
    unittest.main()
