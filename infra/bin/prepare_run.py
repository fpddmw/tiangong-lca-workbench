#!/usr/bin/env python3
"""Prepare an isolated workspace from methods/<id>/ + infra/, or sync work assets for trace.py."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

BIN_DIR = Path(__file__).resolve().parent
INFRA_DIR = BIN_DIR.parent
ROOT = INFRA_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from check_skill_lock import sha256_file  # noqa: E402
import project as project_mod  # noqa: E402

IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
INITIAL_PROMPT = "请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。"
MULTI_TURN_PROMPT = (
    "请按 task.md 与 inputs/ 中的获准材料开展这项委托。这里可以多轮交流，有人负责接续。"
    "需要分批推进时，取得一段实质进展即可回复说明主要发现、当前留盘位置与下一步建议，后续会按原授权及时跟进。"
    "请按本次方法自行决定研究安排，成果保存在本工作区，保留依据、可复算文件和未解决的问题。"
)
CONTINUATION_MODES = ("multi-turn", "single-turn")
PRIVATE_NAMES = {".env", "auth.json", "cookies.json", "credentials.json", "tokens.json", "token.json", "session.json"}
PRIVATE_SUFFIXES = (".key", ".pem", ".p12", ".log", ".stderr")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".DS_Store"}
RAW_SESSION_RE = re.compile(r"(?i)(?:rollout|transcript).*\.jsonl$")
HUMAN_LOG_KINDS = ("goal_setting", "decision_gate", "critique_redirect", "ops_fix", "fallback_rescue")
NETWORK_MODES = ("open-web", "restricted", "offline")
PROTOCOLS = ("protocol-a", "protocol-b")
MOUNTABLE_OPERATOR_LIB_MODULES = (
    "project.py",
    "lca_checks.py",
    "audit_core.py",
    "audit_hygiene.py",
    "audit_materiality.py",
    "production_audit.py",
    "production_release.py",
)
MOUNTABLE_OPERATOR_BINS = (
    *MOUNTABLE_OPERATOR_LIB_MODULES,
    "lca-check",
    "lca-release",
)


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
    return low in PRIVATE_NAMES or low.startswith(".env.") or any(low.endswith(s) for s in PRIVATE_SUFFIXES) or bool(RAW_SESSION_RE.search(name))


def copy_file(src, dst):
    st = src.lstat()
    require(not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode), f"Not a regular file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    require(not dst.exists() and not dst.is_symlink(), f"Destination exists: {dst}")
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o700 if (st.st_mode & 0o100) else 0o600)
    return sha256_file(dst), st.st_size


def copy_tree(src_root, dst_root, work_root, *, allow_dot=False, skip_names=(), skip_top_files=(), skip_relpaths=(), skip_file_relpaths=()):
    src_root = Path(src_root)
    require(not src_root.is_symlink() and src_root.is_dir(), f"Expected directory: {src_root}")
    skip_set = SKIP_DIRS | set(skip_names)
    skip_rel_set = {Path(p).as_posix().strip("/") for p in skip_relpaths if str(p).strip()}
    skip_file_set = {Path(p).as_posix().strip("/") for p in skip_file_relpaths if str(p).strip()}
    copied, stack = [], [src_root]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            require(not entry.is_symlink(), f"Symlink rejected: {entry}")
            require(is_within(entry, src_root), f"Path escaped source root: {entry}")
            rel = entry.relative_to(src_root)
            if cur == src_root and entry.name in skip_top_files:
                continue
            if entry.is_dir():
                if (
                    entry.name in skip_set
                    or rel.as_posix() in skip_rel_set
                    or (rel.parts[:2] == (".agents", "skills") and entry.name == "tests")
                    or (not allow_dot and entry.name.startswith("."))
                ):
                    continue
                stack.append(entry)
            elif entry.is_file():
                require(not is_private(entry.name), f"Forbidden private file: {rel.as_posix()}")
                if not allow_dot and entry.name.startswith("."):
                    continue
                if rel.as_posix() in skip_file_set:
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
    mdir = root / "methods" / method_id
    mpath = mdir / "method.json"
    require(not mdir.is_symlink() and not mpath.is_symlink() and mpath.is_file(), f"Unknown method: {method_id}")
    spec = json.loads(mpath.read_text(encoding="utf-8"))
    require(spec.get("schema") == "lca-method/1" and spec.get("id") == method_id, "Invalid method.json")
    require(spec.get("project_root_mode") in ("operator_record", "work_projects"), "Invalid project_root_mode")
    if "exclude_upstream_skills" in spec:
        excl = spec["exclude_upstream_skills"]
        require(isinstance(excl, list), "Invalid exclude_upstream_skills (expected list)")
        for item in excl:
            require(isinstance(item, str) and bool(IDENT_RE.fullmatch(item)), f"Invalid exclude_upstream_skills entry: {item!r}")
    return mdir, spec, sha256_file(mpath)


def _probe(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=15)
        return p.returncode, (p.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return None, ""


def _fingerprint(path):
    if not path:
        return None
    try:
        return sha256_file(path) if Path(path).is_file() else None
    except OSError:
        return None


def probe_tools(cwd):
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    rc, out = _probe([lca_bin, "--version"], cwd)
    cli = out.splitlines()[0].strip() if rc == 0 and out else None
    rc_ai, out_ai = _probe(["tiangong-ai", "--version"], cwd)
    rc_n, out_n = _probe(["node", "--version"], cwd)
    solver = None
    if cli:
        rc_s, out_s = _probe([lca_bin, "setup", "model-calculation", "--check", "--json"], cwd)
        data = (json.loads(out_s).get("data") or {}) if rc_s == 0 and out_s else {}
        rc_calc, calc = _probe([lca_bin, "dataset", "model", "calculate", "--help"], cwd)
        rc_res, result = _probe([lca_bin, "calculation", "result", "--help"], cwd)
        cache = data.get("staticCache")
        solver = {
            "ready": data.get("status") == "ready",
            "engine_version": data.get("engineVersion"),
            "method_count": data.get("methodCount"),
            "engine_sha256": _fingerprint(data.get("engine")),
            "cache_manifest_sha256": _fingerprint(
                Path(cache) / "lciamethods/cache_manifest.json" if cache else None),
            "batch": (rc_calc == 0 and "--batch" in calc
                      and (data.get("capabilities") or {}).get("batch") is True),
            "threads": rc_calc == 0 and "--threads" in calc,
            "kind_all": rc_res == 0 and "--kind all" in result and "--output-dir" in result,
        }
    return {
        "cli": cli,
        "tiangong_ai": out_ai.splitlines()[0].strip() if rc_ai == 0 and out_ai else None,
        "node": out_n.splitlines()[0].strip() if rc_n == 0 and out_n else None,
        "python": sys.version.split()[0],
        "solver": solver,
    }


def probe_revision(root=ROOT):
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
        branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip())
        return {"branch": branch, "commit": commit, "dirty": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"branch": None, "commit": None, "dirty": None}


def check_visibility(work_dir, root=ROOT, env=None):
    """Report runner-visible skills in work/ and warn if host globals expose other methods' skills."""
    env_map = os.environ if env is None else env
    work = Path(work_dir).resolve()
    work_skills = sorted({p.parent.name for p in work.glob(".agents/skills/*/SKILL.md")} | {p.parent.name for p in work.glob("skills/*/SKILL.md")})
    # Dynamically gather domain skill names from methods/ (excluding infra/acquisition-skills)
    domain_skills = (
        {p.parent.name for p in (root / "methods").glob("*/.agents/skills/*/SKILL.md")}
        | {p.parent.name for p in (root / "methods").glob("*/skills/*/SKILL.md")}
    )
    warnings = []
    if any((anc / "AGENTS.md").is_file() for anc in work.parents):
        warnings.append("工作区上级存在 AGENTS.md，请确认宿主不会继承上级指令。")
    home = Path(env_map.get("HOME", str(Path.home())))
    agy_base = env_map.get("ANTIGRAVITY_APP_DATA_DIR") or env_map.get("AGY_HOME")
    for label, gdir in (
        ("CODEX_HOME/skills", Path(env_map["CODEX_HOME"]) / "skills" if env_map.get("CODEX_HOME") else home / ".codex/skills"),
        ("~/.agents/skills", home / ".agents/skills"),
        ("AGY_HOME/skills", Path(agy_base) / "skills" if agy_base else home / ".gemini/antigravity/skills"),
    ):
        if gdir.is_dir() and not gdir.is_symlink():
            leaked = sorted(({p.parent.name for p in gdir.glob("*/SKILL.md")} & domain_skills) - set(work_skills))
            if leaked:
                warnings.append(f"宿主全局 {label} 暴露本方法未配置的领域 Skill ({', '.join(leaked)})。")
    return {"work_skills": work_skills, "warnings": warnings}


def _check_outside_repo(out_path, root):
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


def prepare_run(
    *,
    method_id,
    run_id,
    task_file,
    materials_dir,
    out_dir,
    root=ROOT,
    probe_env=True,
    protocol=None,
    host_model=None,
    reasoning_effort=None,
    network_mode="open-web",
    continuation_mode="multi-turn",
):
    require(isinstance(run_id, str) and bool(IDENT_RE.fullmatch(run_id)), f"Invalid run-id: {run_id!r}")
    require(protocol is None or protocol in PROTOCOLS, f"Invalid protocol: {protocol!r}")
    require(network_mode in NETWORK_MODES, f"Invalid network_mode: {network_mode!r}")
    require(continuation_mode in CONTINUATION_MODES, f"Invalid continuation_mode: {continuation_mode!r}")
    for opt_name, opt_val in (("host_model", host_model), ("reasoning_effort", reasoning_effort)):
        require(opt_val is None or (isinstance(opt_val, str) and bool(opt_val.strip())), f"Invalid {opt_name}: {opt_val!r}")
    mdir, spec, manifest_sha = load_method(method_id, root=root)
    task_p, mat_p, out_p = Path(task_file), Path(materials_dir), Path(out_dir)
    require(not task_p.is_symlink() and task_p.is_file(), f"Task file missing or symlinked: {task_p}")
    require(not mat_p.is_symlink() and mat_p.is_dir(), f"Materials dir missing or symlinked: {mat_p}")
    require(not out_p.exists() and not out_p.is_symlink(), f"Output exists (refusing overwrite): {out_p}")
    _check_outside_repo(out_p, root)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=out_p.parent) as raw:
        staged = Path(raw)
        os.chmod(staged, 0o700)
        work, record, delivery = staged / "work", staged / "record", staged / "delivery"
        for d in (work, record, delivery, work / "inputs"):
            d.mkdir(mode=0o700)

        # 1. Copy public task & materials
        task_sha, task_bytes = copy_file(task_p, work / "task.md")
        materials = sorted(copy_tree(mat_p, work / "inputs", work, allow_dot=False), key=lambda r: r["path"])

        # 2. Copy shared common-capabilities.md + self-contained methods/<id>/ body
        cap_sha, cap_bytes = copy_file(root / "infra/common-capabilities.md", work / "common-capabilities.md")
        assets = [{"path": "common-capabilities.md", "sha256": cap_sha, "bytes": cap_bytes}]
        skip_relpaths = [".agents/skills/scripts"]
        skip_relpaths.extend(f".agents/skills/{name}" for name in spec.get("exclude_upstream_skills", ()))
        use_lca_work = (mdir / "bin/lca-work").is_file()
        skip_files = ["docs/friction-to-issue.md"]
        if use_lca_work and (mdir / "bin/_lib").is_dir():
            skip_files.extend(
                f"bin/{p.name}"
                for p in sorted((mdir / "bin/_lib").glob("*.py"))
                if p.name != "__init__.py" and (mdir / "bin" / p.name).is_file()
            )
        assets.extend(
            copy_tree(
                mdir,
                work,
                work,
                allow_dot=True,
                skip_top_files=("method.json",),
                skip_relpaths=skip_relpaths,
                skip_file_relpaths=tuple(skip_files),
            )
        )

        # 3. Attach default acquisition skills if method does not ship its own
        if spec.get("use_default_acquisition_skills", True):
            acq_dst = work / ".agents/skills"
            acq_dst.mkdir(parents=True, exist_ok=True)
            assets.extend(copy_tree(root / "infra/acquisition-skills", acq_dst, work, allow_dot=True, skip_names=("tests",)))

        # 4. Optionally mount non-secret local operator helpers (unified lca-work/_lib/ when shipped by method)
        if spec.get("mount_operator_bin"):
            if use_lca_work:
                for name in MOUNTABLE_OPERATOR_LIB_MODULES:
                    src = root / "infra/bin" / name
                    dst = work / "bin/_lib" / name
                    if src.is_file() and not dst.exists():
                        dig, sz = copy_file(src, dst)
                        assets.append({"path": f"bin/_lib/{name}", "sha256": dig, "bytes": sz})
            else:
                for name in MOUNTABLE_OPERATOR_BINS:
                    src = root / "infra/bin" / name
                    if src.is_file() and not (work / "bin" / name).exists():
                        dig, sz = copy_file(src, work / "bin" / name)
                        assets.append({"path": f"bin/{name}", "sha256": dig, "bytes": sz})

        assets.sort(key=lambda r: r["path"])
        method_sha = content_digest(assets)
        projects_rel = "record/projects" if spec["project_root_mode"] == "operator_record" else "work/projects"
        (staged / projects_rel).mkdir(mode=0o700)

        tools = probe_tools(work) if probe_env else {"cli": None, "tiangong_ai": None, "node": None, "python": sys.version.split()[0], "solver": None}
        vis = check_visibility(work, root=root)
        created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        use_default_acq = bool(spec.get("use_default_acquisition_skills", True))
        acq_skills = (
            sorted({p.parent.name for p in (root / "infra/acquisition-skills").glob("*/SKILL.md")})
            if use_default_acq
            else []
        )
        solver_info = tools.get("solver") or {}
        initial_prompt = MULTI_TURN_PROMPT if continuation_mode == "multi-turn" else INITIAL_PROMPT
        info_boundary = {
            "schema": "lca-info-boundary/1",
            "captured_at": created_at,
            "protocol": protocol,
            "host_model": host_model.strip() if isinstance(host_model, str) else None,
            "reasoning_effort": reasoning_effort.strip() if isinstance(reasoning_effort, str) else None,
            "network_mode": network_mode,
            "continuation_mode": continuation_mode,
            "initial_prompt_sha256": sha256(initial_prompt.encode("utf-8")).hexdigest(),
            "acquisition_mode": "default-infra-5" if use_default_acq else "method-own",
            "acquisition_skills": acq_skills,
            "public_inputs_sha256": content_digest([{"path": "task.md", "sha256": task_sha}, *materials]),
            "public_inputs_count": 1 + len(materials),
            "tiangong_cli_version": tools.get("cli"),
            "solver_ready": solver_info.get("ready"),
            "solver_engine_version": solver_info.get("engine_version"),
            "solver_method_count": solver_info.get("method_count"),
            "observed_access_events_source": "passive-history-projection",
        }
        run_json = {
            "schema": "lca-method-run/1",
            "skills_lock_sha256": _fingerprint(root / "skills-lock.json"),
            "run_id": run_id,
            "created_at": created_at,
            "method": {"id": method_id, "version": spec["version"], "effective_version": f"{spec['version']}+{method_sha[:12]}", "manifest_sha256": manifest_sha, "content_sha256": method_sha},
            "task": {"id": task_p.stem, "sha256": task_sha, "bytes": task_bytes},
            "materials": materials,
            "production_revision": probe_revision(root),
            "projects_relpath": projects_rel,
            "initial_files": sorted([{"path": "task.md", "sha256": task_sha, "bytes": task_bytes}, *materials, *assets], key=lambda r: r["path"]),
            "tools": tools,
            "info_boundary": info_boundary,
            "visibility": vis,
        }
        rpath = record / "run.json"
        rpath.write_text(json.dumps(run_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(rpath, 0o600)
        hlog = record / "human_log.jsonl"
        hlog.write_text("", encoding="utf-8")
        os.chmod(hlog, 0o600)
        os.rename(staged, out_p)

    not_ready = [m for ok, m in (
        (bool(tools.get("cli")), "tiangong-lca 未就绪"),
        (bool((tools.get("solver") or {}).get("ready")), "本地模型计算引擎未就绪"),
        (bool(tools.get("tiangong_ai")), "tiangong-ai 未就绪"),
    ) if not ok] + vis["warnings"]
    return {
        "run_id": run_id,
        "method": run_json["method"],
        "open_dir": str(out_p / "work"),
        "initial_prompt": initial_prompt,
        "continuation_mode": continuation_mode,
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
    pdir = rdir / run_data["projects_relpath"]
    require(not pdir.is_symlink() and pdir.is_dir(), f"Invalid projects_dir: {pdir}")
    task_dir = project_mod.child(project_mod.child(pdir, project_name) / "runs", task_name)
    require((task_dir / "task.json").is_file(), f"Register task first: project.py add {project_name} {task_name} ...")

    skip_proj = pdir.resolve().relative_to(work.resolve()).as_posix() if is_within(pdir, work) else None
    if skip_proj is not None:
        require(
            task_name == "assets",
            "work_projects runs must use --assets-task assets so active task work/ directories cannot be overwritten",
        )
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


def log_human(run_dir, *, turn, kind, minutes, summary, new_info_provided=False):
    """Append one human-interaction ledger row to record/human_log.jsonl (mode 0600)."""
    rdir = Path(run_dir)
    record = rdir / "record"
    rjson, log_path = record / "run.json", record / "human_log.jsonl"
    require(not rdir.is_symlink() and rdir.is_dir(), f"Invalid run_dir: {rdir}")
    require(not record.is_symlink() and record.is_dir(), f"Invalid record dir: {record}")
    require(not rjson.is_symlink() and rjson.is_file(), f"Missing run.json: {rjson}")
    require(not log_path.is_symlink() and (not log_path.exists() or log_path.is_file()), f"Invalid human_log: {log_path}")
    require(type(turn) is int and turn >= 0, f"Invalid turn: {turn!r}")
    require(kind in HUMAN_LOG_KINDS, f"Invalid kind: {kind!r}")
    require(not isinstance(minutes, bool) and isinstance(minutes, (int, float)) and math.isfinite(minutes) and minutes >= 0, f"Invalid minutes: {minutes!r}")
    require(isinstance(summary, str) and bool(summary.strip()), "Summary must be non-empty")
    require(isinstance(new_info_provided, bool), f"Invalid new_info_provided: {new_info_provided!r}")
    norm_min = 0.0 if minutes == 0 else float(minutes)
    entry = {"schema": "lca-human-log/1", "ts": datetime.now(timezone.utc).isoformat(timespec="microseconds"), "turn": turn, "kind": kind, "minutes": norm_min, "new_info_provided": new_info_provided, "summary": summary.strip()}
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(str(log_path), flags, 0o600), "a", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), 0o600)
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def main(argv=None):
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--method", help="Method directory under methods/<id>/")
    p.add_argument("--run-id", help="Independent experimental run identifier")
    p.add_argument("--task", type=Path, help="Public task.md path")
    p.add_argument("--materials", type=Path, help="Allowed initial materials directory")
    p.add_argument("--out", type=Path, help="New output directory outside repo tree")
    p.add_argument("--protocol", choices=PROTOCOLS, help="Optional experiment protocol recorded in record/run.json info_boundary")
    p.add_argument("--model", help="Optional host model identifier recorded in record/run.json info_boundary")
    p.add_argument("--reasoning-effort", help="Optional reasoning effort label recorded in record/run.json info_boundary")
    p.add_argument("--network-mode", choices=NETWORK_MODES, default="open-web", help="Network access policy recorded in info_boundary (default: open-web)")
    p.add_argument("--continuation-mode", choices=CONTINUATION_MODES, default="multi-turn", help="Neutral operational note for initial_prompt (default: multi-turn)")
    p.add_argument("--sync-assets", nargs=2, metavar=("RUN_DIR", "PROJECT"), help="Mirror work/ assets for trace.py")
    p.add_argument("--assets-task", default="assets", help="Archive task name (default: assets)")
    p.add_argument("--log-human", metavar="RUN_DIR", help="Append a human-interaction entry to record/human_log.jsonl")
    p.add_argument("--turn", type=int, help="Conversation/intervention turn index (>= 0)")
    p.add_argument("--kind", choices=HUMAN_LOG_KINDS, help="Intervention kind")
    p.add_argument("--minutes", type=float, help="Human effort in minutes (>= 0)")
    p.add_argument("--new-info", action="store_true", help="Mark that new external information was provided")
    p.add_argument("--summary", help="Concise non-empty summary of the human action")
    p.add_argument("--json", action="store_true", help="Output JSON")
    a = p.parse_args(argv)
    try:
        if a.log_human is not None:
            require(a.turn is not None and a.kind is not None and a.minutes is not None and a.summary is not None, "Required with --log-human: --turn --kind --minutes --summary")
            print(json.dumps(log_human(a.log_human, turn=a.turn, kind=a.kind, minutes=a.minutes, summary=a.summary, new_info_provided=a.new_info), ensure_ascii=False, indent=2))
            return 0
        if a.sync_assets:
            print(json.dumps(sync_assets(a.sync_assets[0], a.sync_assets[1], task_name=a.assets_task), ensure_ascii=False, indent=2))
            return 0
        require(all((a.method, a.run_id, a.task, a.materials, a.out)), "Required: --method --run-id --task --materials --out")
        res = prepare_run(
            method_id=a.method,
            run_id=a.run_id,
            task_file=a.task,
            materials_dir=a.materials,
            out_dir=a.out,
            protocol=a.protocol,
            host_model=a.model,
            reasoning_effort=a.reasoning_effort,
            network_mode=a.network_mode,
            continuation_mode=a.continuation_mode,
        )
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
