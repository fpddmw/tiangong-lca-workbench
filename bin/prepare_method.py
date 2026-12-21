#!/usr/bin/env python3
"""Prepare an isolated per-method workspace once, or sync work assets for bin/trace.py."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata as importlib_metadata
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from check_skill_lock import sha256_file, skill_binding  # noqa: E402
import project as project_mod  # noqa: E402

IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
INITIAL_PROMPT = "请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。"
FORBIDDEN_PREFIXES = ("projects", "runs", "workspace", ".secrets", ".git", ".venv", ".harness-local")
PRIVATE_NAMES = {".env", "auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json", "session.json"}
PRIVATE_SUFFIXES = (".key", ".pem", ".p12", ".log", ".stderr")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".DS_Store"}
RAW_SESSION_RE = re.compile(r"(?i)(?:rollout|transcript).*\.jsonl$")
M1_SKILLS = {
    "lca-production", "lca-production-review", "lca-production-release",
    "current-account-dataset-review", "flow-governance-review", "flow-hybrid-search",
    "lca-sci-search", "lifecycleinventory-review", "lifecyclemodel-automated-builder",
    "lifecyclemodel-hybrid-search", "lifecyclemodel-resulting-process-builder",
    "process-automated-builder", "process-dedup-review", "process-hybrid-search",
    "process-scope-statistics", "source-evidence-dataset-development",
    "tiangong-lca-remote-ops", "tidas-bilingual-transcreation",
    "tidas-contract-context", "tidas-data-import",
}


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def is_within(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def is_private(name):
    low = name.lower()
    return (
        low in PRIVATE_NAMES
        or low.startswith(".env.")
        or any(low.endswith(s) for s in PRIVATE_SUFFIXES)
        or bool(RAW_SESSION_RE.search(name))
    )


def safe_rel(rel):
    p = Path(rel)
    require(isinstance(rel, str) and rel and not p.is_absolute() and ".." not in p.parts and "." not in p.parts and p.as_posix() == rel, f"Unsafe relative path: {rel!r}")
    return rel


def no_symlinks(base, rel):
    cur = Path(base)
    require(not cur.is_symlink(), f"Symlink rejected: {cur}")
    for part in Path(rel).parts:
        cur = cur / part
        require(not cur.is_symlink(), f"Symlink rejected: {cur}")
    return cur


def copy_file(src, dst):
    st = src.lstat()
    require(not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode), f"Not a regular file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    require(not dst.exists() and not dst.is_symlink(), f"Destination exists: {dst}")
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o700 if (st.st_mode & 0o100) else 0o600)
    return sha256_file(dst), st.st_size


def copy_tree(src_root, dst_root, work_root, *, allow_dot=False, skip_names=()):
    src_root = Path(src_root)
    require(not src_root.is_symlink() and src_root.is_dir(), f"Expected directory: {src_root}")
    skip_set = SKIP_DIRS | set(skip_names)
    copied, stack = [], [src_root]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            require(not entry.is_symlink(), f"Symlink rejected: {entry}")
            require(is_within(entry, src_root), f"Path escaped source root: {entry}")
            rel = entry.relative_to(src_root)
            if entry.is_dir():
                if entry.name in skip_set or (not allow_dot and entry.name.startswith(".")):
                    continue
                stack.append(entry)
            elif entry.is_file():
                require(not is_private(entry.name), f"Forbidden private file: {rel.as_posix()}")
                if not allow_dot and entry.name.startswith("."):
                    continue
                digest, size = copy_file(entry, dst_root / rel)
                copied.append({"path": (dst_root / rel).relative_to(work_root).as_posix(), "sha256": digest, "bytes": size})
    return copied


def content_digest(items):
    h = sha256()
    for row in sorted(items, key=lambda r: r["path"]):
        h.update(f"{row['path']}\t{row['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


def load_method(method_id, root=ROOT):
    require(isinstance(method_id, str) and bool(IDENT_RE.fullmatch(method_id)), f"Invalid method: {method_id!r}")
    path = no_symlinks(root, f"methods/{method_id}/method.json")
    require(path.is_file(), f"Unknown method: {method_id}")
    spec = json.loads(path.read_text(encoding="utf-8"))
    require(spec.get("schema") == "lca-method/1" and spec.get("id") == method_id, "Invalid method.json")
    require(spec.get("project_root_mode") in ("operator_record", "work_projects"), "Invalid project_root_mode")
    return spec, sha256_file(path)


def copy_method_files(spec, work, root=ROOT):
    root_res = Path(root).resolve()
    skip_names = spec.get("skip_dir_names", [])
    copied = []
    for item in spec.get("copy_files", []):
        src_rel, dst_rel = (safe_rel(item), safe_rel(item)) if isinstance(item, str) else (safe_rel(item["src"]), safe_rel(item["dst"]))
        require(Path(src_rel).parts[0] not in FORBIDDEN_PREFIXES and not src_rel.endswith(".local.json") and not is_private(Path(src_rel).name), f"Forbidden method source: {src_rel}")
        src = no_symlinks(root_res, src_rel)
        require(src.exists() and is_within(src, root_res), f"Missing or escaped method asset: {src_rel}")
        dst = work / dst_rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            os.chmod(dst, 0o700)
            copied.extend(copy_tree(src, dst, work, allow_dot=True, skip_names=skip_names))
        else:
            digest, size = copy_file(src, dst)
            copied.append({"path": dst_rel, "sha256": digest, "bytes": size})
    return sorted(copied, key=lambda r: r["path"])


def _probe(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=15)
        return p.returncode, (p.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return None, ""


def probe_tools(cwd):
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    rc, out = _probe([lca_bin, "--version"], cwd)
    cli = out.splitlines()[0].strip() if rc == 0 and out else None
    rc_ai, out_ai = _probe(["tiangong-ai", "--version"], cwd)
    rc_node, out_node = _probe(["node", "--version"], cwd)
    sdk = None
    for pkg in ("tidas-sdk", "tidas_sdk", "tiangong-lca", "tiangong_lca"):
        try:
            sdk = f"{pkg}=={importlib_metadata.version(pkg)}"
            break
        except importlib_metadata.PackageNotFoundError:
            pass
    solver = None
    if cli:
        rc_s, out_s = _probe([lca_bin, "setup", "model-calculation", "--check", "--json"], cwd)
        if rc_s == 0 and out_s:
            data = json.loads(out_s).get("data") or {}
            solver = {"ready": data.get("status") == "ready", "engine_version": data.get("engineVersion"), "method_count": data.get("methodCount")}
        else:
            solver = {"ready": False}
    return {
        "cli": cli,
        "tiangong_ai": out_ai.splitlines()[0].strip() if rc_ai == 0 and out_ai else None,
        "node": out_node.splitlines()[0].strip() if rc_node == 0 and out_node else None,
        "python": sys.version.split()[0],
        "sdk": sdk,
        "solver": solver,
    }


def probe_revision(root=ROOT):
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
        branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip())
        diff_sha = sha256(subprocess.check_output(["git", "diff", "HEAD"], cwd=root, stderr=subprocess.DEVNULL)).hexdigest() if dirty else None
        return {"branch": branch, "commit": commit, "dirty": dirty, "tracked_diff_sha256": diff_sha}
    except (OSError, subprocess.SubprocessError):
        return {"branch": None, "commit": None, "dirty": None, "tracked_diff_sha256": None}


def check_visibility(work_dir, spec, *, env=None):
    env_map = os.environ if env is None else env
    work = Path(work_dir).resolve()
    violations, warnings = [], []
    for rel in spec.get("forbidden_in_work", []):
        if (work / rel).exists() or (work / rel).is_symlink():
            violations.append(f"forbidden in work/: {rel}")
    for rel in spec.get("required_dependencies", []):
        if not (work / rel).exists():
            violations.append(f"missing dependency: {rel}")
    for sk in work.glob("skills/*/SKILL.md"):
        for tgt in re.findall(r"\[[^\]]+\]\(([^)#\s]+)", sk.read_text(encoding="utf-8")):
            if not tgt.startswith(("http://", "https://", "mailto:")):
                res = (sk.parent / tgt).resolve()
                if not is_within(res, work) or not res.exists():
                    violations.append(f"broken link: {sk.relative_to(work).as_posix()} -> {tgt}")
    lock_status = None
    if (work / "skills-lock.json").is_file():
        lock_status = skill_binding(work).get("status")
        if lock_status != "lock_verified":
            violations.append(f"skills-lock: {lock_status}")
    if any((anc / "AGENTS.md").is_file() for anc in work.parents):
        warnings.append("工作区上级存在 AGENTS.md，请确认宿主不会继承上级指令。")
    home = Path(env_map.get("HOME", str(Path.home())))
    gdirs = [
        ("CODEX_HOME/skills", Path(env_map["CODEX_HOME"]) / "skills" if env_map.get("CODEX_HOME") else home / ".codex/skills"),
        ("~/.agents/skills", home / ".agents/skills"),
        ("AGY_HOME/skills", Path(env_map["AGY_HOME"]) / "skills" if env_map.get("AGY_HOME") else home / ".gemini/antigravity/skills"),
    ]
    for label, gdir in gdirs:
        if gdir.is_dir() and not gdir.is_symlink():
            overlap = sorted({p.parent.name for p in gdir.glob("*/SKILL.md")} & M1_SKILLS)
            if overlap and spec.get("id") == "generic-native":
                warnings.append(f"宿主全局 {label} 暴露领域 Skill ({', '.join(overlap)})，M0 须用独立配置启动或标为受污染。")
    return {
        "ok": not violations,
        "violations": violations,
        "warnings": warnings,
        "work_upstream_skills": sorted(p.parent.name for p in work.glob(".agents/skills/*/SKILL.md") if not p.is_symlink()),
        "work_local_skills": sorted(p.parent.name for p in work.glob("skills/*/SKILL.md") if not p.is_symlink()),
        "skills_lock_status": lock_status,
    }


def _resolve_outside_repo(out_path, root):
    abs_out = Path(os.path.abspath(str(out_path)))
    anc, tail = abs_out.parent, [abs_out.name]
    while not anc.exists():
        require(not anc.is_symlink(), f"Symlink ancestor rejected: {anc}")
        tail.append(anc.name)
        require(anc.parent != anc, f"Invalid output path: {out_path}")
        anc = anc.parent
    require(not anc.is_symlink(), f"Symlink parent rejected: {anc}")
    resolved = anc.resolve()
    for part in reversed(tail):
        resolved = resolved / part
    require(not is_within(resolved, root), f"Output directory must be outside repo tree: {resolved}")


def prepare_run(*, method_id, run_id, task_file, materials_dir, out_dir, root=ROOT, probe_env=True):
    require(isinstance(run_id, str) and bool(IDENT_RE.fullmatch(run_id)), f"Invalid run-id: {run_id!r}")
    spec, manifest_sha = load_method(method_id, root=root)
    task_p, mat_p, out_p = Path(task_file), Path(materials_dir), Path(out_dir)
    require(not task_p.is_symlink() and task_p.is_file(), f"Task file missing or symlinked: {task_p}")
    require(not mat_p.is_symlink() and mat_p.is_dir(), f"Materials dir missing or symlinked: {mat_p}")
    require(not out_p.exists() and not out_p.is_symlink(), f"Output exists (refusing overwrite): {out_p}")
    _resolve_outside_repo(out_p, root)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=out_p.parent) as raw:
        staged = Path(raw)
        os.chmod(staged, 0o700)
        work, record, delivery = staged / "work", staged / "record", staged / "delivery"
        for d in (work, record, delivery, work / "inputs"):
            d.mkdir(mode=0o700)
        task_sha, task_bytes = copy_file(task_p, work / "task.md")
        materials = sorted(copy_tree(mat_p, work / "inputs", work, allow_dot=False), key=lambda r: r["path"])
        method_assets = copy_method_files(spec, work, root=root)
        method_sha = content_digest(method_assets)
        projects_rel = "record/projects" if spec["project_root_mode"] == "operator_record" else "work/projects"
        (staged / projects_rel).mkdir(mode=0o700)

        tools = probe_tools(work) if probe_env else {"cli": None, "tiangong_ai": None, "node": None, "python": sys.version.split()[0], "sdk": None, "solver": None}
        vis = check_visibility(work, spec)
        require(vis["ok"], "Visibility check failed: " + "; ".join(vis["violations"]))
        run_json = {
            "schema": "lca-method-run/1",
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "method": {"id": method_id, "version": spec["version"], "effective_version": f"{spec['version']}+{method_sha[:12]}", "manifest_sha256": manifest_sha, "content_sha256": method_sha},
            "task": {"id": task_p.stem, "sha256": task_sha, "bytes": task_bytes},
            "materials": materials,
            "production_revision": probe_revision(root),
            "projects_relpath": projects_rel,
            "initial_files": sorted([{"path": "task.md", "sha256": task_sha, "bytes": task_bytes}, *materials, *method_assets], key=lambda r: r["path"]),
            "tools": tools,
            "visibility": vis,
        }
        rpath = record / "run.json"
        rpath.write_text(json.dumps(run_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(rpath, 0o600)
        os.rename(staged, out_p)

    not_ready = [m for ok, m in (
        (bool(tools.get("cli")), "tiangong-lca 未就绪"),
        (bool((tools.get("solver") or {}).get("ready")), "本地模型计算引擎未就绪"),
        (bool(tools.get("tiangong_ai")), "tiangong-ai 未就绪"),
        (bool(tools.get("sdk")), "Python TIDAS SDK 未安装（直接用 CLI）"),
    ) if not ok] + vis["warnings"]
    return {
        "run_id": run_id,
        "method": run_json["method"],
        "open_dir": str(out_p / "work"),
        "initial_prompt": INITIAL_PROMPT,
        "record_path": str(out_p / "record/run.json"),
        "projects_dir": str(out_p / projects_rel),
        "not_ready": not_ready,
    }


def sync_assets(run_dir, project_name, *, task_name="assets"):
    """Mirror created/modified non-private work/ files into runs/<task>/work/ for bin/trace.py."""
    rdir = Path(run_dir)
    require(not rdir.is_symlink() and (rdir / "record/run.json").is_file(), f"Invalid run_dir: {rdir}")
    run_data = json.loads((rdir / "record/run.json").read_text(encoding="utf-8"))
    work = rdir / "work"
    require(not work.is_symlink() and work.is_dir(), f"Invalid work dir: {work}")
    pdir = no_symlinks(rdir, run_data["projects_relpath"])
    proj = project_mod.child(pdir, project_name)
    task_dir = project_mod.child(proj / "runs", task_name)
    require((task_dir / "task.json").is_file(), f"Register task first: project.py add {project_name} {task_name} ...")

    skip_proj = pdir.resolve().relative_to(work.resolve()).as_posix() if is_within(pdir, work) else None
    init_map = {r["path"]: r["sha256"] for r in run_data.get("initial_files", [])}
    mirror, skipped_links, stack = [], [], [work]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            rel = entry.relative_to(work).as_posix()
            if entry.is_symlink():
                skipped_links.append(rel)
                continue
            if entry.is_dir():
                if entry.name in SKIP_DIRS or (skip_proj and (rel == skip_proj or rel.startswith(skip_proj + "/"))):
                    continue
                if entry.name.startswith(".") and not any(k.startswith(rel + "/") for k in init_map):
                    continue
                stack.append(entry)
            elif entry.is_file() and not is_private(entry.name):
                has_dot = any(part.startswith(".") for part in Path(rel).parts)
                dig = sha256_file(entry)
                if rel in init_map:
                    if init_map[rel] == dig:
                        continue
                    dst_rel = "_modified_initial/" + "/".join(p.lstrip(".") or "_" for p in Path(rel).parts) if has_dot else rel
                    mirror.append((entry, dst_rel, dig))
                elif not has_dot:
                    mirror.append((entry, rel, dig))

    dest = task_dir / "work"
    require(not dest.is_symlink(), f"Symlink mirror rejected: {dest}")
    with tempfile.TemporaryDirectory(dir=task_dir) as raw:
        nxt = Path(raw)
        os.chmod(nxt, 0o700)
        for src, rel, _ in sorted(mirror, key=lambda x: x[1]):
            copy_file(src, nxt / rel)
        prev = task_dir / f".work_prev_{os.getpid()}"
        if dest.exists():
            if prev.exists():
                shutil.rmtree(prev)
            os.rename(dest, prev)
        os.rename(nxt, dest)
        if prev.exists():
            shutil.rmtree(prev)
    return {"project": project_name, "task": task_name, "synced": len(mirror), "skipped_symlinks": skipped_links}


def main(argv=None):
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--method", help="Method ID under methods/<id>/method.json")
    p.add_argument("--run-id", help="Independent experimental run identifier")
    p.add_argument("--task", type=Path, help="Public task.md path")
    p.add_argument("--materials", type=Path, help="Allowed initial materials directory")
    p.add_argument("--out", type=Path, help="New output directory outside repo tree")
    p.add_argument("--sync-assets", nargs=2, metavar=("RUN_DIR", "PROJECT"), help="Mirror work/ assets into runs/assets/work/ for trace.py")
    p.add_argument("--assets-task", default="assets", help="Archive task name for --sync-assets (default: assets)")
    p.add_argument("--json", action="store_true", help="Output JSON")
    a = p.parse_args(argv)
    try:
        if a.sync_assets:
            res = sync_assets(a.sync_assets[0], a.sync_assets[1], task_name=a.assets_task)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        require(all((a.method, a.run_id, a.task, a.materials, a.out)), "Required: --method --run-id --task --materials --out")
        res = prepare_run(method_id=a.method, run_id=a.run_id, task_file=a.task, materials_dir=a.materials, out_dir=a.out)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"打开目录: {res['open_dir']}\n首条委托: {res['initial_prompt']}\n记录位置: {res['record_path']} (TIANGONG_LCA_PROJECTS_DIR={res['projects_dir']})")
            print("未就绪/提醒: " + ("；".join(res["not_ready"]) if res["not_ready"] else "无"))
        return 0
    except (ValueError, KeyError, OSError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
