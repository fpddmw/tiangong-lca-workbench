#!/usr/bin/env python3
"""Prepare isolated per-method workspaces, collect self-built assets, and verify delivery packages."""

import argparse
import csv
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
from production_audit import TEXT_SUFFIXES, hygiene_scan  # noqa: E402
import project as project_mod  # noqa: E402

IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
DEFAULT_INITIAL_PROMPT = (
    "请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。"
)
FORBIDDEN_COPY_PREFIXES = (
    "projects",
    "runs",
    "workspace",
    ".secrets",
    ".git",
    ".venv",
    ".harness-local",
)
PRIVATE_FILENAMES = {
    ".env",
    "auth.json",
    "cookies.json",
    "credentials.json",
    "tokens.json",
    "token.json",
    "session.json",
}
PRIVATE_SUFFIXES = (".key", ".pem", ".p12", ".log", ".stderr")
SKIP_ASSET_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".DS_Store",
}
RAW_SESSION_FILE_RE = re.compile(r"(?i)(?:rollout|transcript).*\.jsonl$")
M1_SENSITIVE_SKILL_NAMES = {
    "lca-production",
    "lca-production-review",
    "lca-production-release",
    "current-account-dataset-review",
    "flow-governance-review",
    "flow-hybrid-search",
    "lca-sci-search",
    "lifecycleinventory-review",
    "lifecyclemodel-automated-builder",
    "lifecyclemodel-hybrid-search",
    "lifecyclemodel-resulting-process-builder",
    "process-automated-builder",
    "process-dedup-review",
    "process-hybrid-search",
    "process-scope-statistics",
    "source-evidence-dataset-development",
    "tiangong-lca-remote-ops",
    "tidas-bilingual-transcreation",
    "tidas-contract-context",
    "tidas-data-import",
}
EXECUTION_TOOL_NAMES = {
    "command",
    "run_command",
    "shell",
    "exec_command",
    "bash",
    "terminal",
    "python",
    "python3",
    "node",
    "sh",
}
DEFAULT_FORBIDDEN_MARKERS = ("generic-native", "tiangong-multiproduct")
SUBCOMMANDS = {
    "prepare",
    "add-input",
    "collect-assets",
    "assets-index",
    "stage-files",
    "verify-pkg",
    "check-visibility",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def validate_ident(value, label="identifier"):
    require(isinstance(value, str) and bool(IDENT_RE.fullmatch(value)), f"Invalid {label}: {value!r}")
    return value


def validate_relpath(rel):
    require(isinstance(rel, str) and bool(rel.strip()), "Empty relative path")
    p = Path(rel)
    require(
        not p.is_absolute()
        and ".." not in p.parts
        and "." not in p.parts
        and "\x00" not in rel
        and p.as_posix() == rel,
        f"Unsafe relative path: {rel!r}",
    )
    return rel


def is_within(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def check_no_symlink_components(base, rel):
    cur = Path(base)
    require(not cur.is_symlink(), f"Symlink base directory: {cur}")
    for part in Path(rel).parts:
        cur = cur / part
        require(not cur.is_symlink(), f"Symlink rejected: {cur}")
    return cur


def is_private_filename(name):
    low = name.lower()
    if low in PRIVATE_FILENAMES or low.startswith(".env.") or low == ".env":
        return True
    if any(low.endswith(sfx) for sfx in PRIVATE_SUFFIXES):
        return True
    if RAW_SESSION_FILE_RE.search(name):
        return True
    return False


def safe_copy_file(src, dst):
    """Copy a single regular file byte-for-byte with owner-only permissions (never hardlinks)."""
    st = src.lstat()
    require(not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode), f"Not a regular file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    require(not dst.exists() and not dst.is_symlink(), f"Destination already exists: {dst}")
    shutil.copyfile(src, dst)
    mode = 0o700 if (st.st_mode & 0o100) else 0o600
    os.chmod(dst, mode)
    return sha256_file(dst), st.st_size


def write_json_new(path, payload, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.exists() and not path.is_symlink(), f"File already exists: {path}")
    with path.open("x", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(path, mode)


def write_json_atomic(path, payload, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink() and not path.parent.is_symlink(), f"Symlink rejected: {path}")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_method_spec(method_id, *, root=ROOT):
    validate_ident(method_id, "method")
    method_dir = root / "methods" / method_id
    manifest_path = method_dir / "method.json"
    require(not method_dir.is_symlink() and not manifest_path.is_symlink(), f"Symlinked method manifest: {method_id}")
    require(manifest_path.is_file(), f"Unknown method: {method_id} (missing {manifest_path})")
    spec = json.loads(manifest_path.read_text(encoding="utf-8"))
    require(isinstance(spec, dict) and spec.get("schema") == "lca-method/1", "Invalid method manifest schema")
    require(spec.get("id") == method_id, "Method id mismatch in method.json")
    require(isinstance(spec.get("version"), str) and spec["version"].strip(), "Method version required")
    require(
        spec.get("project_root_mode") in ("operator_record", "work_projects"),
        "Method project_root_mode must be 'operator_record' or 'work_projects'",
    )
    require(isinstance(spec.get("copy_files"), list), "Method copy_files must be a list")
    return spec, manifest_path, sha256_file(manifest_path)


def copy_tree_strict(src_root, dst_root, *, work_root, allow_dot_files=False, skip_private=True):
    """Copy a directory tree strictly without symlinks, hardlinks, or escapes."""
    src_root = Path(src_root)
    require(not src_root.is_symlink() and src_root.is_dir(), f"Expected directory: {src_root}")
    src_resolved = src_root.resolve()
    copied = []
    stack = [src_root]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            require(not entry.is_symlink(), f"Symlink rejected in source tree: {entry}")
            rel = entry.relative_to(src_root)
            require(is_within(entry, src_resolved), f"Path escaped source root: {entry}")
            if entry.is_dir():
                if entry.name in SKIP_ASSET_DIRS:
                    continue
                if not allow_dot_files and entry.name.startswith("."):
                    continue
                stack.append(entry)
            elif entry.is_file():
                if skip_private and is_private_filename(entry.name):
                    raise ValueError(f"Forbidden private/secret file in source tree: {rel.as_posix()}")
                if not allow_dot_files and entry.name.startswith("."):
                    continue
                target = dst_root / rel
                digest, size = safe_copy_file(entry, target)
                copied.append(
                    {
                        "path": target.relative_to(work_root).as_posix(),
                        "sha256": digest,
                        "bytes": size,
                    }
                )
    return copied


def copy_method_assets(spec, work_root, *, root=ROOT):
    root_resolved = Path(root).resolve()
    copied = []
    for entry in spec["copy_files"]:
        require(isinstance(entry, dict), "copy_files entry must be an object")
        src_rel = validate_relpath(entry["src"])
        dst_rel = validate_relpath(entry["dst"])
        first_part = Path(src_rel).parts[0]
        require(
            first_part not in FORBIDDEN_COPY_PREFIXES and not src_rel.endswith(".local.json"),
            f"Forbidden method source path: {src_rel}",
        )
        require(not is_private_filename(Path(src_rel).name), f"Forbidden private method file: {src_rel}")
        src_path = check_no_symlink_components(root_resolved, src_rel)
        require(is_within(src_path, root_resolved), f"Method source escaped repo root: {src_rel}")
        require(src_path.exists(), f"Missing method asset in repo: {src_rel}")
        dst_path = work_root / dst_rel
        if src_path.is_dir():
            dst_path.mkdir(parents=True, exist_ok=True)
            os.chmod(dst_path, 0o700)
            copied.extend(
                copy_tree_strict(src_path, dst_path, work_root=work_root, allow_dot_files=True, skip_private=True)
            )
        else:
            digest, size = safe_copy_file(src_path, dst_path)
            copied.append({"path": dst_rel, "sha256": digest, "bytes": size})
    copied.sort(key=lambda item: item["path"])
    return copied


def compute_content_digest(items):
    h = sha256()
    for item in sorted(items, key=lambda r: r["path"]):
        h.update(f"{item['path']}\t{item['sha256']}\n".encode("utf-8"))
    return h.hexdigest()


def probe_production_revision(root=ROOT):
    rev = {"branch": None, "commit": None, "dirty": None, "tracked_diff_sha256": None, "untracked_count": None}
    try:
        rev["branch"] = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).strip()
        rev["commit"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).strip()
        status_out = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).splitlines()
        rev["dirty"] = bool(status_out)
        rev["untracked_count"] = sum(1 for line in status_out if line.startswith("??"))
        if rev["dirty"]:
            diff_bytes = subprocess.check_output(
                ["git", "diff", "HEAD"], cwd=root, stderr=subprocess.DEVNULL
            )
            rev["tracked_diff_sha256"] = sha256(diff_bytes).hexdigest() if diff_bytes else None
    except (OSError, subprocess.SubprocessError):
        pass
    return rev


def _run_probe(cmd, *, cwd=None, timeout=15):
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError):
        return None, "", ""


def probe_tools(neutral_cwd):
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    rc, out, _ = _run_probe([lca_bin, "--version"], cwd=neutral_cwd)
    cli_ver = out.splitlines()[0].strip() if rc == 0 and out else None

    rc_ai, out_ai, _ = _run_probe(["tiangong-ai", "--version"], cwd=neutral_cwd)
    ai_ver = out_ai.splitlines()[0].strip() if rc_ai == 0 and out_ai else None

    rc_node, out_node, _ = _run_probe(["node", "--version"], cwd=neutral_cwd)
    node_ver = out_node.splitlines()[0].strip() if rc_node == 0 and out_node else None

    sdk_ver = None
    for pkg_name in ("tidas-sdk", "tidas_sdk", "tiangong-lca", "tiangong_lca"):
        try:
            sdk_ver = f"{pkg_name}=={importlib_metadata.version(pkg_name)}"
            break
        except importlib_metadata.PackageNotFoundError:
            continue

    solver = None
    if cli_ver:
        rc_s, out_s, _ = _run_probe(
            [lca_bin, "setup", "model-calculation", "--check", "--json"], cwd=neutral_cwd
        )
        if rc_s == 0 and out_s:
            try:
                payload = json.loads(out_s)
                data = payload.get("data") or {}
                bundle_ver = None
                sc = data.get("staticCache")
                if sc and Path(sc, "lciamethods/cache_manifest.json").is_file():
                    cm = json.loads(Path(sc, "lciamethods/cache_manifest.json").read_text(encoding="utf-8"))
                    bundle_ver = cm.get("bundle_version")
                solver = {
                    "ready": data.get("status") == "ready",
                    "status": data.get("status"),
                    "engine_version": data.get("engineVersion"),
                    "method_count": data.get("methodCount"),
                    "profile": data.get("profile"),
                    "bundle_version": bundle_ver,
                }
            except (ValueError, OSError):
                solver = {"ready": False, "status": "parse_error"}
        else:
            solver = {"ready": False, "status": "unavailable"}

    return {
        "cli": cli_ver,
        "tiangong_ai": ai_ver,
        "node": node_ver,
        "python": sys.version.split()[0],
        "sdk": sdk_ver,
        "solver": solver,
    }


def inspect_work_visibility(work_dir, spec, *, env=None):
    """Runner-perspective check of skills, instructions, dependencies, and host global visibility."""
    env_map = os.environ if env is None else env
    work = Path(work_dir).resolve()
    discovered_upstream = sorted(
        p.parent.name for p in work.glob(".agents/skills/*/SKILL.md") if not p.is_symlink()
    )
    discovered_local = sorted(
        p.parent.name for p in work.glob("skills/*/SKILL.md") if not p.is_symlink()
    )
    top_docs = sorted(
        name for name in ("AGENTS.md", "EXPERIMENT-SCOPE.md", "common-capabilities.md", "task.md")
        if (work / name).is_file()
    )

    violations = []
    warnings = []

    for forbidden in spec.get("forbidden_in_work", []):
        if (work / forbidden).exists() or (work / forbidden).is_symlink():
            violations.append(f"Forbidden path present in work/: {forbidden}")

    for req_dep in spec.get("required_dependencies", []):
        if not (work / req_dep).exists():
            violations.append(f"Missing required dependency in work/: {req_dep}")

    # Check relative links inside local skills/*.md when present (M1)
    broken_links = []
    for sk in work.glob("skills/*/SKILL.md"):
        txt = sk.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]]+\]\(([^)#\s]+)", txt):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (sk.parent / target).resolve()
            if not is_within(resolved, work) or not resolved.exists():
                broken_links.append(f"{sk.relative_to(work).as_posix()} -> {target}")
    if broken_links:
        violations.append("Unresolved relative links in skills: " + ", ".join(broken_links))

    lock_status = None
    if (work / "skills-lock.json").is_file():
        binding = skill_binding(work)
        lock_status = binding.get("status")
        if lock_status != "lock_verified":
            violations.append(f"skills-lock verification failed in work/: {lock_status}")

    # Check ancestor AGENTS.md outside work/ (hosts may walk upward!)
    ancestor_agents = []
    for ancestor in work.parents:
        cand = ancestor / "AGENTS.md"
        if cand.is_file():
            ancestor_agents.append(str(cand))
    if ancestor_agents:
        warnings.append(
            f"Ancestor AGENTS.md detected above work/ ({len(ancestor_agents)} file(s)); "
            "verify host does not inherit parent instructions."
        )

    # Check host global skill directories from runner perspective
    home_dir = Path(env_map.get("HOME", str(Path.home())))
    codex_home = Path(env_map["CODEX_HOME"]) if env_map.get("CODEX_HOME") else (home_dir / ".codex")
    agy_home = Path(env_map["AGY_HOME"]) if env_map.get("AGY_HOME") else (home_dir / ".gemini/antigravity")
    global_candidates = [
        ("codex_global_skills", codex_home / "skills"),
        ("agents_global_skills", home_dir / ".agents/skills"),
        ("agy_global_skills", agy_home / "skills"),
    ]
    global_skills_found = {}
    for label, gdir in global_candidates:
        if gdir.is_dir() and not gdir.is_symlink():
            names = sorted(p.parent.name for p in gdir.glob("*/SKILL.md"))
            if names:
                global_skills_found[label] = names
                overlap = sorted(set(names) & M1_SENSITIVE_SKILL_NAMES)
                if overlap and spec.get("id") == "generic-native":
                    warnings.append(
                        f"Host {label} exposes domain LCA skill(s) ({', '.join(overlap)}) visible to M0; "
                        "use an isolated CODEX_HOME/AGY_HOME profile or mark run contaminated."
                    )

    return {
        "ok": not violations,
        "violations": violations,
        "warnings": warnings,
        "work_upstream_skills": discovered_upstream,
        "work_local_skills": discovered_local,
        "work_top_docs": top_docs,
        "skills_lock_status": lock_status,
        "ancestor_agents_count": len(ancestor_agents),
        "global_skills_found": global_skills_found,
    }


def prepare_run(
    *,
    method_id,
    run_id,
    task_file,
    materials_dir,
    out_dir,
    task_id=None,
    info_available=(),
    info_unknown=(),
    root=ROOT,
    probe_env=True,
):
    validate_ident(method_id, "method")
    validate_ident(run_id, "run-id")
    spec, _, manifest_sha = load_method_spec(method_id, root=root)

    task_path = Path(task_file)
    require(not task_path.is_symlink() and task_path.is_file(), f"Task file not found or symlinked: {task_path}")
    mat_path = Path(materials_dir)
    require(not mat_path.is_symlink() and mat_path.is_dir(), f"Materials directory not found or symlinked: {mat_path}")

    out_path = Path(out_dir)
    require(
        not out_path.exists() and not out_path.is_symlink(),
        f"Output directory already exists (refusing overwrite; resume inside existing workspace): {out_path}",
    )
    # Validate repo boundary and symlink absence BEFORE creating any parent directories
    abs_out = Path(os.path.abspath(str(out_path)))
    existing_anc = abs_out.parent
    pending_parts = [abs_out.name]
    while not existing_anc.exists():
        require(not existing_anc.is_symlink(), f"Output ancestor cannot be a symlink: {existing_anc}")
        pending_parts.append(existing_anc.name)
        parent = existing_anc.parent
        require(parent != existing_anc, f"Cannot resolve output parent: {out_path}")
        existing_anc = parent
    require(not existing_anc.is_symlink(), f"Output parent cannot be a symlink: {existing_anc}")
    resolved_out = existing_anc.resolve()
    for part in reversed(pending_parts):
        resolved_out = resolved_out / part
    require(
        not is_within(resolved_out, root),
        f"Output directory must be outside the production repository tree: {resolved_out}",
    )
    out_parent = out_path.parent
    out_parent.mkdir(parents=True, exist_ok=True)
    require(not out_parent.is_symlink(), f"Output parent cannot be a symlink: {out_parent}")

    with tempfile.TemporaryDirectory(dir=out_parent) as raw_stage:
        staged = Path(raw_stage)
        os.chmod(staged, 0o700)
        work = staged / "work"
        record = staged / "record"
        delivery = staged / "delivery"
        for d in (work, record, delivery):
            d.mkdir(mode=0o700)

        # 1. Copy task.md and public inputs/
        task_sha, task_bytes = safe_copy_file(task_path, work / "task.md")
        inputs_dir = work / "inputs"
        inputs_dir.mkdir(mode=0o700)
        material_records = copy_tree_strict(mat_path, inputs_dir, work_root=work, allow_dot_files=False)
        material_records.sort(key=lambda r: r["path"])

        # 2. Copy method-specific initial assets from repo
        method_assets = copy_method_assets(spec, work, root=root)
        method_content_sha = compute_content_digest(method_assets)

        # 3. Create method-appropriate isolated projects container (empty until project.py init)
        if spec["project_root_mode"] == "operator_record":
            (record / "projects").mkdir(mode=0o700)
            projects_rel = "record/projects"
        else:
            (work / "projects").mkdir(mode=0o700)
            projects_rel = "work/projects"

        # 4. Probe tools and runner-perspective visibility
        tools = probe_tools(work) if probe_env else {"cli": None, "tiangong_ai": None, "node": None, "python": sys.version.split()[0], "sdk": None, "solver": None}
        visibility = inspect_work_visibility(work, spec)
        require(visibility["ok"], "Workspace visibility/dependency check failed: " + "; ".join(visibility["violations"]))

        available = list(dict.fromkeys(info_available))
        unknown = list(dict.fromkeys(info_unknown))
        if tools.get("cli") and "tiangong_lca_cli" not in available:
            available.append("tiangong_lca_cli")
        if (tools.get("solver") or {}).get("ready") and "local_model_solver" not in available:
            available.append("local_model_solver")
        if tools.get("tiangong_ai") and "tiangong_ai_cli" not in available:
            available.append("tiangong_ai_cli")
        if visibility["work_upstream_skills"] and "public_acquisition_skills" not in available:
            available.append("public_acquisition_skills")
        if "global_database_snapshot_invariance" not in unknown:
            unknown.append("global_database_snapshot_invariance")
        if not (tools.get("solver") or {}).get("ready") and "local_model_solver" not in unknown:
            unknown.append("local_model_solver")

        initial_files = sorted(
            [{"path": "task.md", "sha256": task_sha, "bytes": task_bytes}, *material_records, *method_assets],
            key=lambda r: r["path"],
        )

        run_record = {
            "schema": "lca-method-run/1",
            "run_id": run_id,
            "created_at": utc_now(),
            "method": {
                "id": method_id,
                "name": spec.get("name", method_id),
                "version": spec["version"],
                "effective_version": f"{spec['version']}+{method_content_sha[:12]}",
                "manifest_sha256": manifest_sha,
                "content_sha256": method_content_sha,
                "project_root_mode": spec["project_root_mode"],
            },
            "task": {
                "id": task_id or task_path.stem,
                "filename": task_path.name,
                "sha256": task_sha,
                "bytes": task_bytes,
            },
            "materials": material_records,
            "production_revision": probe_production_revision(root),
            "projects_relpath": projects_rel,
            "initial_files": initial_files,
            "tools": tools,
            "information_access": {
                "available": available,
                "unknown": unknown,
            },
            "visibility_check": visibility,
            "initial_prompt": DEFAULT_INITIAL_PROMPT,
        }
        write_json_new(record / "run.json", run_record, mode=0o600)
        os.rename(staged, out_path)

    not_ready = []
    if not tools.get("cli"):
        not_ready.append("tiangong-lca CLI not found in PATH")
    if not (tools.get("solver") or {}).get("ready"):
        not_ready.append("local model calculation engine not ready")
    if not tools.get("tiangong_ai"):
        not_ready.append("tiangong-ai CLI not found in PATH")
    if not tools.get("sdk"):
        not_ready.append("Python TIDAS SDK not installed (CLI used directly)")
    not_ready.extend(visibility["warnings"])

    return {
        "run_id": run_id,
        "method_id": method_id,
        "method_effective_version": run_record["method"]["effective_version"],
        "open_dir": str(out_path / "work"),
        "initial_prompt": DEFAULT_INITIAL_PROMPT,
        "record_path": str(out_path / "record/run.json"),
        "projects_dir": str(out_path / projects_rel),
        "delivery_dir": str(out_path / "delivery"),
        "not_ready": not_ready,
    }


def _load_run_record(run_dir):
    rdir = Path(run_dir)
    require(not rdir.is_symlink() and rdir.is_dir(), f"Run directory not found: {rdir}")
    run_json = rdir / "record/run.json"
    require(not run_json.is_symlink() and run_json.is_file(), f"Missing record/run.json in {rdir}")
    data = json.loads(run_json.read_text(encoding="utf-8"))
    require(data.get("schema") == "lca-method-run/1", "Invalid run.json schema")
    return rdir, data


def _resolve_projects_dir(run_dir, run_data, explicit_projects_dir=None):
    if explicit_projects_dir:
        p = Path(explicit_projects_dir)
        require(not p.is_symlink() and p.is_dir(), f"Invalid projects_dir: {p}")
        return p
    rel = run_data.get("projects_relpath") or "record/projects"
    p = check_no_symlink_components(run_dir, rel)
    require(p.is_dir(), f"Projects directory not found: {p}")
    return p


def add_input_round(*, run_dir, round_label, materials_source, note=""):
    rdir, _ = _load_run_record(run_dir)
    validate_ident(round_label, "round")
    src = Path(materials_source)
    require(not src.is_symlink() and src.exists(), f"Materials source not found or symlinked: {src}")

    work = rdir / "work"
    require(not work.is_symlink() and work.is_dir(), f"Invalid work directory: {work}")
    inputs_root = work / "inputs"
    require(not inputs_root.is_symlink() and inputs_root.is_dir(), f"Invalid inputs directory: {inputs_root}")
    target_dir = inputs_root / round_label
    require(not target_dir.exists() and not target_dir.is_symlink(), f"Round inputs already exist: {target_dir}")
    rec_path = rdir / "record/inputs" / f"{round_label}.json"
    require(not rec_path.exists() and not rec_path.is_symlink(), f"Round record already exists: {rec_path}")

    with tempfile.TemporaryDirectory(dir=inputs_root) as raw_tmp:
        tmp = Path(raw_tmp)
        os.chmod(tmp, 0o700)
        if src.is_dir():
            added = copy_tree_strict(src, tmp, work_root=work, allow_dot_files=False)
            # Rewrite recorded paths from temp dir name to final inputs/<round_label>/...
            tmp_prefix = tmp.relative_to(work).as_posix() + "/"
            final_prefix = f"inputs/{round_label}/"
            for row in added:
                row["path"] = final_prefix + row["path"][len(tmp_prefix):]
        else:
            require(src.is_file() and not is_private_filename(src.name), f"Invalid material file: {src}")
            digest, size = safe_copy_file(src, tmp / src.name)
            added = [{"path": f"inputs/{round_label}/{src.name}", "sha256": digest, "bytes": size}]
        added.sort(key=lambda r: r["path"])
        os.rename(tmp, target_dir)

    payload = {
        "schema": "lca-method-input-delta/1",
        "round": round_label,
        "delivered_at": utc_now(),
        "note": note,
        "files": added,
    }
    write_json_new(rec_path, payload, mode=0o600)
    return payload


def collect_assets(*, run_dir, project_name, task_name="assets", projects_dir=None):
    rdir, run_data = _load_run_record(run_dir)
    validate_ident(project_name, "project")
    validate_ident(task_name, "task")
    pdir = _resolve_projects_dir(rdir, run_data, projects_dir)
    proj = project_mod.child(pdir, project_name)
    require((proj / "brief.md").is_file(), f"Project not initialized in {pdir}: {project_name}")
    task_dir = project_mod.child(proj / "runs", task_name)
    require((task_dir / "task.json").is_file(), f"Archive task not registered: runs/{task_name}/task.json")

    work = rdir / "work"
    require(not work.is_symlink() and work.is_dir(), f"Invalid work directory: {work}")
    skip_projects_rel = None
    if is_within(pdir, work):
        skip_projects_rel = pdir.resolve().relative_to(work.resolve()).as_posix()

    initial_map = {item["path"]: item["sha256"] for item in run_data.get("initial_files", [])}
    inputs_rec_dir = rdir / "record/inputs"
    if inputs_rec_dir.is_dir() and not inputs_rec_dir.is_symlink():
        for rec in sorted(inputs_rec_dir.glob("*.json")):
            delta = json.loads(rec.read_text(encoding="utf-8"))
            for item in delta.get("files", []):
                initial_map[item["path"]] = item["sha256"]

    mirror_files = []
    modified_initial = []
    skipped_private = []
    skipped_symlinks = []
    skipped_dot_files = []

    stack = [work]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            rel = entry.relative_to(work).as_posix()
            if entry.is_symlink():
                skipped_symlinks.append(rel)
                continue
            if entry.is_dir():
                if entry.name in SKIP_ASSET_DIRS:
                    continue
                if skip_projects_rel and (rel == skip_projects_rel or rel.startswith(skip_projects_rel + "/")):
                    continue
                # Descend into tracked initial dot-directories (e.g. .agents, .control) to detect derived edits
                has_tracked_initial = any(k.startswith(rel + "/") for k in initial_map)
                if entry.name.startswith(".") and not has_tracked_initial:
                    skipped_dot_files.append(rel + "/")
                    continue
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            if is_private_filename(entry.name):
                skipped_private.append(rel)
                continue
            has_dot_segment = entry.name.startswith(".") or any(part.startswith(".") for part in Path(rel).parts)
            digest = sha256_file(entry)
            if rel in initial_map:
                if initial_map[rel] == digest:
                    continue
                modified_initial.append({"path": rel, "initial_sha256": initial_map[rel], "current_sha256": digest})
                if has_dot_segment:
                    # Mirror edited initial dot-file under safe non-dot prefix so trace.py archives the derived version
                    safe_parts = [p.lstrip(".") or "_" for p in Path(rel).parts]
                    mirror_rel = "_modified_initial/" + "/".join(safe_parts)
                    mirror_files.append((entry, mirror_rel, digest))
                    continue
            elif has_dot_segment:
                skipped_dot_files.append(rel)
                continue
            mirror_files.append((entry, rel, digest))

    mirror_files.sort(key=lambda item: item[1])
    dest_work = task_dir / "work"
    require(not dest_work.is_symlink(), f"Symlink mirror directory rejected: {dest_work}")
    previous_paths = set()
    if dest_work.is_dir() and not dest_work.is_symlink():
        for old in dest_work.rglob("*"):
            if old.is_file() and not old.is_symlink():
                previous_paths.add(old.relative_to(dest_work).as_posix())

    # Rebuild mirror directory atomically so deleted/renamed files do not linger in runs/<task>/work/
    with tempfile.TemporaryDirectory(dir=task_dir) as raw_new:
        new_work = Path(raw_new)
        os.chmod(new_work, 0o700)
        for src_file, rel, _ in mirror_files:
            safe_copy_file(src_file, new_work / rel)
        backup = None
        if dest_work.exists():
            backup = task_dir / f".work_prev_{os.getpid()}"
            if backup.exists():
                shutil.rmtree(backup)
            os.rename(dest_work, backup)
        try:
            os.rename(new_work, dest_work)
        except Exception:
            if backup and backup.exists() and not dest_work.exists():
                os.rename(backup, dest_work)
            raise
        if backup and backup.exists():
            shutil.rmtree(backup)

    current_paths = {rel for _, rel, _ in mirror_files}
    return {
        "project": project_name,
        "task": task_name,
        "mirror_dir": str(dest_work),
        "collected_count": len(mirror_files),
        "collected": [{"path": rel, "sha256": dig} for _, rel, dig in mirror_files],
        "modified_initial": modified_initial,
        "removed_from_mirror": sorted(previous_paths - current_paths),
        "skipped_private": sorted(skipped_private),
        "skipped_symlinks": sorted(skipped_symlinks),
        "skipped_dot_files": sorted(skipped_dot_files),
    }


def _load_receipts_from_checkpoint(proj, manifest):
    """Read structured execution receipts archived inside a checkpoint."""
    receipts = []
    blobs_dir = proj / "trajectory/_files"
    for rel, digest in sorted(manifest.get("files", {}).items()):
        name = Path(rel).name.lower()
        parts = [p.lower() for p in Path(rel).parts]
        if not name.endswith(".json"):
            continue
        if not (name.endswith(".receipt.json") or "receipts" in parts):
            continue
        blob = project_mod.child(blobs_dir, digest)
        if not blob.is_file():
            continue
        try:
            obj = json.loads(blob.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        entries = obj if isinstance(obj, list) else ([obj] if isinstance(obj, dict) else [])
        for entry in entries:
            if isinstance(entry, dict) and entry.get("script"):
                receipts.append((rel, entry))
    return receipts


def _inspect_events_for_scripts(events_path):
    """Return script-specific execution hits and whether pointer-only generic execution calls exist."""
    script_calls = {}
    has_generic_pointers = False
    if not events_path.is_file():
        return script_calls, has_generic_pointers
    for raw in events_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        ev_type = str(row.get("event") or "")
        ev_kind = str(row.get("kind") or "")
        name = str(row.get("name") or "").lower()
        ev = row.get("evidence") or {}
        params = ev.get("parameters") if isinstance(ev, dict) else {}
        prog = str((params or {}).get("program") or "").lower() if isinstance(params, dict) else ""

        is_exec_event = (
            ev_type == "command_execution"
            or (ev_type == "step" and ev_kind in ("command", "run_command", "tool_call"))
            or (
                ev_type in ("function_call", "tool_call", "custom_tool_call")
                and (name in EXECUTION_TOOL_NAMES or prog in EXECUTION_TOOL_NAMES)
            )
        )
        if not is_exec_event:
            continue

        scan_blob = json.dumps({"text": row.get("text"), "evidence": ev}, ensure_ascii=False)
        matches = re.findall(r"[A-Za-z0-9_./-]+\.(?:py|sh|mjs|js|ts)\b", scan_blob)
        if matches:
            call_id = row.get("call") or row.get("id") or f"line:{hash(raw)}"
            for m in set(matches):
                script_calls.setdefault(m.lstrip("./"), set()).add(str(call_id))
        else:
            has_generic_pointers = True
    return script_calls, has_generic_pointers


def build_assets_index(*, run_dir, project_name, out_csv, task_name="assets", task_names=None, projects_dir=None):
    rdir, run_data = _load_run_record(run_dir)
    validate_ident(project_name, "project")
    selected_tasks = list(dict.fromkeys(task_names if task_names else [task_name]))
    for tname in selected_tasks:
        validate_ident(tname, "task")
    pdir = _resolve_projects_dir(rdir, run_data, projects_dir)
    proj = project_mod.child(pdir, project_name)
    traj = proj / "trajectory"
    require(traj.is_dir() and not traj.is_symlink(), f"Missing trajectory in {proj}")

    manifests = []
    for mpath in sorted(traj.glob("*/manifest.json")):
        if mpath.is_symlink():
            continue
        m = json.loads(mpath.read_text(encoding="utf-8"))
        manifests.append((mpath.parent.name, mpath.parent, m))
    manifests.sort(key=lambda item: (item[2].get("created") or "", item[0]))

    rows = []
    prev_by_label = {label: m for label, _, m in manifests}

    for label, cp_dir, m in manifests:
        cur_tasks = set(m.get("tasks", []))
        prior_label = m.get("related_to")
        prior_manifest = prev_by_label.get(prior_label, {}) if prior_label else {}
        prior_tasks = set(prior_manifest.get("tasks", []))
        prior_files = prior_manifest.get("files", {})
        cur_files = m.get("files", {})
        receipts = _load_receipts_from_checkpoint(proj, m)
        script_calls, has_generic_pointers = _inspect_events_for_scripts(cp_dir / "events.jsonl")

        for active_task in selected_tasks:
            # Never interpret an unselected task as deleted (Spec §5.1)
            if active_task not in cur_tasks:
                continue
            prefix = f"runs/{active_task}/work/"
            compare_prior = bool(prior_label and active_task in prior_tasks)
            asset_keys = sorted(
                {k for k in cur_files if k.startswith(prefix)}
                | ({k for k in prior_files if k.startswith(prefix)} if compare_prior else set())
            )
            for key in asset_keys:
                orig_path = key[len(prefix):]
                before_sha = prior_files.get(key, "") if compare_prior else ""
                after_sha = cur_files.get(key) or ""
                if not after_sha and before_sha:
                    change_kind = "deleted"
                elif not before_sha and after_sha:
                    change_kind = "added"
                elif before_sha != after_sha:
                    change_kind = "modified"
                else:
                    change_kind = "unchanged"

                # Match receipts for this checkpoint + script version
                matched_receipts = []
                seen_receipt_ids = set()
                for r_rel, r_obj in receipts:
                    r_script = str(r_obj.get("script") or "").lstrip("./")
                    if r_script != orig_path:
                        continue
                    r_sha = str(r_obj.get("script_sha256") or "").lower()
                    if after_sha and r_sha and r_sha != after_sha:
                        continue
                    r_cp = r_obj.get("checkpoint")
                    if r_cp and r_cp != label:
                        continue
                    rid = str(
                        r_obj.get("receipt_id")
                        or f"{r_rel}|{r_script}|{r_sha}|{r_obj.get('command', '')}|{json.dumps(r_obj.get('outputs', []), sort_keys=True)}"
                    )
                    if rid in seen_receipt_ids:
                        continue
                    seen_receipt_ids.add(rid)
                    matched_receipts.append((r_rel, r_obj))

                ev_call_ids = script_calls.get(orig_path, set())
                related_tasks = sorted(t for t in m.get("tasks", []) if t != active_task)
                is_receipt_file = (
                    orig_path.lower().endswith(".receipt.json")
                    or "receipts" in [p.lower() for p in Path(orig_path).parts]
                )
                if change_kind == "deleted":
                    status = "deleted"
                    exec_count = ""
                    ev_ref = f"trajectory/{label}/manifest.json"
                elif is_receipt_file:
                    status = "receipt_artifact"
                    exec_count = ""
                    ev_ref = key
                elif matched_receipts:
                    adopted_any = any(
                        r.get("exit_code") == 0
                        and str(r.get("script_sha256") or "").lower() == after_sha
                        and bool(r.get("outputs"))
                        and bool(r.get("adopted_in"))
                        for _, r in matched_receipts
                    )
                    version_matched_ok = any(
                        r.get("exit_code") == 0 and str(r.get("script_sha256") or "").lower() == after_sha
                        for _, r in matched_receipts
                    )
                    version_missing = any(not r.get("script_sha256") for _, r in matched_receipts)
                    if adopted_any:
                        status = "adopted"
                    elif version_matched_ok:
                        status = "executed"
                    elif version_missing:
                        status = "executed_version_uncertain"
                    else:
                        status = "executed_failed"
                    exec_count = str(len(matched_receipts))
                    adopted_tasks = sorted(
                        {
                            str(t)
                            for _, r in matched_receipts
                            for t in (r.get("adopted_in") or [])
                        }
                    )
                    if adopted_tasks:
                        related_tasks = adopted_tasks
                    ev_ref = ";".join(sorted({r_rel for r_rel, _ in matched_receipts}))
                elif ev_call_ids:
                    status = "executed_version_uncertain"
                    exec_count = str(len(ev_call_ids))
                    ev_ref = f"trajectory/{label}/events.jsonl"
                elif has_generic_pointers:
                    status = "unknown"
                    exec_count = ""
                    ev_ref = f"trajectory/{label}/events.jsonl (generic tool pointer only)"
                else:
                    status = "exists_only"
                    exec_count = "0"
                    ev_ref = f"trajectory/{label}/manifest.json"

                rows.append(
                    {
                        "run_id": run_data["run_id"],
                        "checkpoint": label,
                        "original_path": orig_path,
                        "before_sha256": before_sha,
                        "after_sha256": after_sha,
                        "change_kind": change_kind,
                        "related_tasks": ",".join(related_tasks),
                        "evidence_status": status,
                        "verified_exec_count": exec_count,
                        "evidence_ref": ev_ref,
                    }
                )

    out_path = Path(out_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    require(not out_path.is_symlink(), f"Symlink output rejected: {out_path}")
    fieldnames = [
        "run_id",
        "checkpoint",
        "original_path",
        "before_sha256",
        "after_sha256",
        "change_kind",
        "related_tasks",
        "evidence_status",
        "verified_exec_count",
        "evidence_ref",
    ]
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=out_path.parent, delete=False) as f:
            tmp_path = Path(f.name)
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, out_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return {"out": str(out_path), "rows": len(rows), "records": rows}


def stage_files(*, run_dir, project_name, task_name, mappings, projects_dir=None, overwrite=False):
    """Mechanically copy explicitly mapped files from work/ into runs/<task>/work/ with SHA-256 provenance."""
    rdir, run_data = _load_run_record(run_dir)
    validate_ident(project_name, "project")
    validate_ident(task_name, "task")
    pdir = _resolve_projects_dir(rdir, run_data, projects_dir)
    proj = project_mod.child(pdir, project_name)
    task_dir = project_mod.child(proj / "runs", task_name)
    require((task_dir / "task.json").is_file(), f"Task not registered: runs/{task_name}/task.json")
    work_root = rdir / "work"
    dest_root = task_dir / "work"
    dest_root.mkdir(parents=True, exist_ok=True)

    staged = []
    for raw_map in mappings:
        src_rel, sep, dst_rel = raw_map.partition(":")
        require(sep and src_rel and dst_rel, f"Expected --map src_rel:dst_rel, got {raw_map!r}")
        src_rel = validate_relpath(src_rel)
        dst_rel = validate_relpath(dst_rel)
        src_path = check_no_symlink_components(work_root, src_rel)
        require(src_path.is_file(), f"Source file missing in work/: {src_rel}")
        require(not is_private_filename(src_path.name), f"Cannot stage private file: {src_rel}")
        dst_path = check_no_symlink_components(dest_root, dst_rel)
        if dst_path.exists():
            require(overwrite, f"Staged destination already exists (use --overwrite): {dst_rel}")
            dst_path.unlink()
        digest, size = safe_copy_file(src_path, dst_path)
        staged.append(
            {
                "source_relpath": src_rel,
                "source_sha256": digest,
                "dest_relpath": f"runs/{task_name}/work/{dst_rel}",
                "staged_sha256": digest,
                "bytes": size,
            }
        )

    rec_path = rdir / "record/staging" / f"{task_name}.json"
    merged_by_dest = {}
    if rec_path.is_file() and not rec_path.is_symlink():
        try:
            prev_rec = json.loads(rec_path.read_text(encoding="utf-8"))
            for item in prev_rec.get("files", []):
                if isinstance(item, dict) and item.get("dest_relpath"):
                    merged_by_dest[item["dest_relpath"]] = item
        except (OSError, ValueError):
            pass
    for item in staged:
        merged_by_dest[item["dest_relpath"]] = item
    merged_files = [merged_by_dest[k] for k in sorted(merged_by_dest)]
    record = {
        "schema": "lca-delivery-staging/1",
        "run_id": run_data["run_id"],
        "project": project_name,
        "task": task_name,
        "staged_at": utc_now(),
        "files": merged_files,
    }
    write_json_atomic(rec_path, record, mode=0o600)
    return record


def verify_exported_package(
    *,
    run_dir,
    pkg_dir,
    version,
    release_sha,
    forbid_markers=(),
    screening_note="",
    registry_path=None,
    out_record=None,
):
    """Hash exported package files deterministically, scan for leaks/markers, and save operator receipt."""
    rdir, run_data = _load_run_record(run_dir)
    validate_ident(version, "version")
    require(bool(re.fullmatch(r"[a-f0-9]{64}", str(release_sha or ""))), "release_sha must be 64-hex SHA-256")
    pkg = Path(pkg_dir)
    require(not pkg.is_symlink() and pkg.is_dir(), f"Exported package directory not found: {pkg}")
    require((pkg / "manifest.json").is_file(), f"Missing manifest.json in {pkg}")

    scan = hygiene_scan(pkg, registry_path=registry_path)
    markers = list(dict.fromkeys([*DEFAULT_FORBIDDEN_MARKERS, *forbid_markers]))

    pkg_files = []
    marker_hits = []
    stack = [pkg]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda p: p.name):
            rel = entry.relative_to(pkg).as_posix()
            require(not entry.is_symlink(), f"Symlink in exported package: {rel}")
            if entry.is_dir():
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            raw = entry.read_bytes()
            digest = sha256(raw).hexdigest()
            pkg_files.append({"path": rel, "sha256": digest, "bytes": len(raw)})
            for marker in markers:
                if marker and marker in rel:
                    marker_hits.append({"path": rel, "marker": marker, "location": "path"})
            is_text = entry.suffix.lower() in TEXT_SUFFIXES or (entry.suffix == "" and b"\x00" not in raw[:4096])
            if is_text:
                text = raw.decode("utf-8", errors="replace")
                for marker in markers:
                    if marker and marker in text:
                        marker_hits.append({"path": rel, "marker": marker, "location": "content"})

    pkg_files.sort(key=lambda item: item["path"])
    manifest_digest = compute_content_digest(pkg_files)
    pkg_manifest = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))

    try:
        pkg_rel = pkg.resolve().relative_to(rdir.resolve()).as_posix()
    except ValueError:
        pkg_rel = pkg.name

    ok = bool(scan["ok"]) and not marker_hits
    receipt = {
        "schema": "lca-method-delivery-record/1",
        "recorded_at": utc_now(),
        "run_id": run_data["run_id"],
        "version": version,
        "method": run_data["method"],
        "task": run_data["task"],
        "materials": run_data["materials"],
        "release_sha256": release_sha,
        "manifest_branch": pkg_manifest.get("branch"),
        "manifest_boundary": pkg_manifest.get("boundary"),
        "manifest_indicators": pkg_manifest.get("indicators"),
        "package_relpath": pkg_rel,
        "package_manifest_sha256": manifest_digest,
        "package_file_count": len(pkg_files),
        "package_files": pkg_files,
        "screening_note": screening_note,
        "hygiene_ok": scan["ok"],
        "hygiene_violations": scan["violations"],
        "forbidden_markers_checked": markers,
        "marker_hits": marker_hits,
        "ok": ok,
    }
    rec_path = Path(out_record) if out_record else (rdir / "record/deliveries" / f"{version}.json")
    write_json_atomic(rec_path, receipt, mode=0o600)
    require(ok, "Package verification failed: " + json.dumps({"hygiene": scan["violations"], "markers": marker_hits}, ensure_ascii=False))
    return receipt


def _print_prepare_summary(res, as_json):
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"打开目录: {res['open_dir']}")
    print(f"首条委托: {res['initial_prompt']}")
    print(f"记录保存位置: {res['record_path']} (TIANGONG_LCA_PROJECTS_DIR={res['projects_dir']})")
    if res["not_ready"]:
        print("未就绪能力与提醒:")
        for item in res["not_ready"]:
            print(f"  - {item}")
    else:
        print("未就绪能力与提醒: 无（核心本地能力已就绪，未发现可见性告警）")


def main(argv=None):
    os.umask(0o077)
    args_list = list(sys.argv[1:] if argv is None else argv)
    cmd = args_list[0] if args_list and args_list[0] in SUBCOMMANDS else "prepare"
    rest = args_list[1:] if (args_list and args_list[0] in SUBCOMMANDS) else args_list

    try:
        if cmd == "prepare":
            p = argparse.ArgumentParser(prog="prepare_method.py", description=__doc__)
            p.add_argument("--method", required=True, help="Method ID under methods/<id>/method.json")
            p.add_argument("--run-id", required=True, help="Independent experimental run identifier")
            p.add_argument("--task", required=True, type=Path, help="Path to public task.md")
            p.add_argument("--materials", required=True, type=Path, help="Directory of allowed initial materials")
            p.add_argument("--out", required=True, type=Path, help="New output directory outside repo tree")
            p.add_argument("--task-id", default=None, help="Optional short task identifier")
            p.add_argument("--info-available", action="append", default=[], help="Explicitly record available info channel")
            p.add_argument("--info-unknown", action="append", default=[], help="Explicitly record unavailable/unknown condition")
            p.add_argument("--json", action="store_true", help="Print JSON output")
            a = p.parse_args(rest)
            res = prepare_run(
                method_id=a.method,
                run_id=a.run_id,
                task_file=a.task,
                materials_dir=a.materials,
                out_dir=a.out,
                task_id=a.task_id,
                info_available=a.info_available,
                info_unknown=a.info_unknown,
            )
            _print_prepare_summary(res, a.json)
            return 0

        if cmd == "add-input":
            p = argparse.ArgumentParser(prog="prepare_method.py add-input")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--round", required=True, help="Incremental round label (e.g. t1, t2)")
            p.add_argument("--materials", required=True, type=Path, help="Directory or file of new round materials")
            p.add_argument("--note", default="")
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            res = add_input_round(run_dir=a.run_dir, round_label=a.round, materials_source=a.materials, note=a.note)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if cmd == "collect-assets":
            p = argparse.ArgumentParser(prog="prepare_method.py collect-assets")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--project", required=True)
            p.add_argument("--task", default="assets")
            p.add_argument("--projects-dir", type=Path, default=None)
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            res = collect_assets(
                run_dir=a.run_dir, project_name=a.project, task_name=a.task, projects_dir=a.projects_dir
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if cmd == "assets-index":
            p = argparse.ArgumentParser(prog="prepare_method.py assets-index")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--project", required=True)
            p.add_argument("--task", action="append", default=None, help="Archive task name (repeatable; default: assets)")
            p.add_argument("--projects-dir", type=Path, default=None)
            p.add_argument("--out", required=True, type=Path)
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            res = build_assets_index(
                run_dir=a.run_dir,
                project_name=a.project,
                out_csv=a.out,
                task_names=a.task or ["assets"],
                projects_dir=a.projects_dir,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if cmd == "stage-files":
            p = argparse.ArgumentParser(prog="prepare_method.py stage-files")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--project", required=True)
            p.add_argument("--task", required=True)
            p.add_argument("--map", dest="maps", action="append", required=True, metavar="SRC_REL:DST_REL")
            p.add_argument("--projects-dir", type=Path, default=None)
            p.add_argument("--overwrite", action="store_true")
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            res = stage_files(
                run_dir=a.run_dir,
                project_name=a.project,
                task_name=a.task,
                mappings=a.maps,
                projects_dir=a.projects_dir,
                overwrite=a.overwrite,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if cmd == "verify-pkg":
            p = argparse.ArgumentParser(prog="prepare_method.py verify-pkg")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--pkg", required=True, type=Path)
            p.add_argument("--version", required=True)
            p.add_argument("--release-sha", required=True)
            p.add_argument("--forbid-marker", action="append", default=[])
            p.add_argument("--screening-note", default="")
            p.add_argument("--registry", type=Path, default=None)
            p.add_argument("--out-record", type=Path, default=None)
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            res = verify_exported_package(
                run_dir=a.run_dir,
                pkg_dir=a.pkg,
                version=a.version,
                release_sha=a.release_sha,
                forbid_markers=a.forbid_marker,
                screening_note=a.screening_note,
                registry_path=a.registry,
                out_record=a.out_record,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if cmd == "check-visibility":
            p = argparse.ArgumentParser(prog="prepare_method.py check-visibility")
            p.add_argument("--run-dir", required=True, type=Path)
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            rdir, run_data = _load_run_record(a.run_dir)
            spec, _, _ = load_method_spec(run_data["method"]["id"])
            res = inspect_work_visibility(rdir / "work", spec)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res["ok"] else 1
    except (ValueError, KeyError, OSError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
