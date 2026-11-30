#!/usr/bin/env python3
"""Read-only checker for remote @tiangong-lca CLI, SDK, and locked Skills updates."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape as xml_escape
from env_run import load_runtime_config

SCHEMA = "tiangong-lca-workbench.upstream-updates.v1"
LAUNCHD_LABEL = "com.tiangong.workbench-upstream-check"
ROOT = Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DEFAULT_TTL_SECONDS = 24 * 3600
FAILED_CHECK_RETRY_SECONDS = 15 * 60
DEFAULT_CACHE_REL = Path(".harness-local/upstream-updates/latest.json")
TTL_ENV_VAR = "WORKBENCH_UPSTREAM_CHECK_TTL_SECONDS"


class StaleToolchainError(ValueError):
    """Raised when locked Skills or CLI lag actionable upstream releases."""

    def __init__(
        self,
        message: str,
        *,
        report: dict[str, Any] | None = None,
        blocking_updates: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.report = report
        self.blocking_updates = list(blocking_updates or [])


def _utc_iso(dt: datetime | None = None) -> str:
    target = dt or datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    else:
        target = target.astimezone(timezone.utc)
    return target.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_semver(version: str | None) -> tuple[int, int, int] | None:
    if not isinstance(version, str):
        return None
    match = SEMVER_RE.fullmatch(version.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _parse_utc_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_newer_version(current: str, candidate: str) -> bool:
    cur_sv = _parse_semver(current)
    cand_sv = _parse_semver(candidate)
    if cur_sv is not None and cand_sv is not None:
        return cand_sv > cur_sv
    return candidate != current


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _load_runtime_spec(root: Path) -> dict[str, Any]:
    try:
        return load_runtime_config(root)[0]
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _find_package_json(entry_path: Path, expected_name: str) -> tuple[Path, dict[str, Any]] | tuple[None, None]:
    resolved = entry_path.resolve() if entry_path.exists() else entry_path
    for parent in (resolved, *resolved.parents):
        manifest = parent / "package.json"
        if manifest.is_file():
            try:
                spec = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(spec, dict) and spec.get("name") == expected_name:
                return parent, spec
    return None, None


def _resolve_local_cli_and_sdk(root: Path) -> tuple[str | None, str | None]:
    spec = _load_runtime_spec(root)
    cli_raw = str(spec.get("cli") or "").strip()
    if not cli_raw or any(m in cli_raw for m in ("<", ">", "replace_with_")):
        return None, None
    cli_entry = Path(cli_raw).expanduser()
    if not cli_entry.is_absolute():
        cli_entry = root / cli_entry
    if not cli_entry.exists():
        return None, None

    cli_dir, cli_pkg = _find_package_json(cli_entry, "@tiangong-lca/cli")
    cli_ver = str(cli_pkg.get("version") or "").strip() if cli_pkg else None
    if not cli_dir:
        return cli_ver or None, None

    sdk_ver: str | None = None
    node_raw = str(spec.get("node") or "").strip()
    if node_raw:
        node_bin = Path(node_raw).expanduser()
        if not node_bin.is_absolute():
            node_bin = root / node_bin
        if node_bin.is_file():
            try:
                out = subprocess.run(
                    [
                        str(node_bin),
                        "-e",
                        (
                            "const { createRequire } = require('node:module');"
                            "process.stdout.write(createRequire(process.argv[1]).resolve('@tiangong-lca/tidas-sdk'));"
                        ),
                        str(cli_dir / "package.json"),
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if out.returncode == 0 and out.stdout.strip():
                    _, sdk_pkg = _find_package_json(Path(out.stdout.strip()), "@tiangong-lca/tidas-sdk")
                    if sdk_pkg and isinstance(sdk_pkg.get("version"), str):
                        sdk_ver = sdk_pkg["version"].strip()
            except (OSError, subprocess.SubprocessError):
                pass

    if not sdk_ver:
        candidates = [
            cli_dir / "node_modules" / "@tiangong-lca" / "tidas-sdk" / "package.json",
            cli_dir.parent.parent / "@tiangong-lca" / "tidas-sdk" / "package.json",
        ]
        for cand in candidates:
            if cand.is_file():
                try:
                    sdk_pkg = json.loads(cand.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(sdk_pkg, dict) and sdk_pkg.get("name") == "@tiangong-lca/tidas-sdk":
                    ver = sdk_pkg.get("version")
                    if isinstance(ver, str) and ver.strip():
                        sdk_ver = ver.strip()
                        break

    return cli_ver or None, sdk_ver or None


def _resolve_local_ai_cli(root: Path) -> str | None:
    spec = _load_runtime_spec(root)
    raw = str(spec.get("ai_cli") or "").strip()
    if not raw or any(m in raw for m in ("<", ">", "replace_with_")):
        return None
    entry = Path(raw).expanduser()
    if not entry.is_absolute():
        entry = root / entry
    if not entry.exists():
        return None
    _, pkg = _find_package_json(entry, "@tiangong-ai/cli")
    ver = str(pkg.get("version") or "").strip() if pkg else None
    return ver or None


def _resolve_pinned_npm_versions(root: Path) -> dict[str, str]:
    pinned: dict[str, str] = {}
    targets = (
        ("@tiangong-lca/cli", root / "installation/cli/package.json"),
        ("@tiangong-ai/cli", root / "installation/ai_cli/package.json"),
    )
    for pkg_name, manifest in targets:
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        deps = data.get("dependencies") if isinstance(data, dict) else None
        ver = deps.get(pkg_name) if isinstance(deps, dict) else None
        if isinstance(ver, str) and ver.strip() and not any(c in ver for c in ("^", "~", "*", ">", "<", " ")):
            pinned[pkg_name] = ver.strip()
    return pinned


def _read_skills_lock(root: Path) -> dict[str, Any] | None:
    lock_path = root / "skills-lock.json"
    if not lock_path.is_file():
        return None
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return lock if isinstance(lock, dict) else None


def _resolve_local_skill_sources(root: Path) -> list[dict[str, str]]:
    lock = _read_skills_lock(root)
    if not lock:
        return []
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    raw_entries = []
    if isinstance(lock.get("source"), dict):
        raw_entries.append(lock["source"])
    if isinstance(lock.get("additional_sources"), list):
        raw_entries.extend(item for item in lock["additional_sources"] if isinstance(item, dict))
    for entry in raw_entries:
        repo = str(entry.get("repository") or "").strip()
        commit = str(entry.get("commit") or "").strip()
        if repo and repo not in seen:
            seen.add(repo)
            sources.append({"repository": repo, "commit": commit})
    return sources


def _resolve_tracked_skill_prefixes(root: Path) -> dict[str, tuple[str, ...]]:
    lock = _read_skills_lock(root)
    if not lock:
        return {}
    primary_repo = str((lock.get("source") or {}).get("repository") or "").strip()
    prefixes: dict[str, list[str]] = {}
    for skill in lock.get("skills") or []:
        if not isinstance(skill, dict):
            continue
        name = str(skill.get("name") or "").strip()
        repo = str(skill.get("source") or primary_repo).strip()
        if not name or not repo:
            continue
        if repo == primary_repo:
            prefixes.setdefault(repo, []).append(f"{name}/")
        else:
            prefixes.setdefault(repo, []).extend((f"{name}/", f"skills/{name}/"))
    for sup in lock.get("support_files") or []:
        if not isinstance(sup, dict) or not primary_repo:
            continue
        rel = str(sup.get("path") or "").strip()
        if rel.startswith(".agents/skills/"):
            prefixes.setdefault(primary_repo, []).append(rel.removeprefix(".agents/skills/"))
    return {repo: tuple(dict.fromkeys(vals)) for repo, vals in prefixes.items()}


def default_fetch_npm_latest(pkg_name: str, *, timeout: float = 10.0) -> str:
    """Fetch the latest published version of an npm package from registry.npmjs.org."""
    encoded = pkg_name.replace("/", "%2F")
    url = f"https://registry.npmjs.org/{encoded}/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "tiangong-lca-workbench"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    version = payload.get("version") if isinstance(payload, dict) else None
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f"Missing version in npm metadata for {pkg_name}")
    return version.strip()


def default_fetch_git_head(repo: str, *, timeout: float = 10.0) -> str:
    """Fetch remote HEAD commit SHA via `git ls-remote`."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    proc = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{repo}.git", "HEAD"],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(f"git ls-remote failed for {repo}: {msg}")
    sha = proc.stdout.strip().split()[0]
    return sha


def default_fetch_git_compare_details(
    repo: str, base: str, head: str, *, timeout: float = 10.0
) -> tuple[int | None, list[str] | None]:
    """Best-effort commit count and changed file paths between base and remote HEAD via GitHub API."""
    if not base or not head or base == head:
        return (0, []) if base == head and base else (None, None)
    url = f"https://api.github.com/repos/{repo}/compare/{base}...{head}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "tiangong-lca-workbench"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if not isinstance(payload, dict):
            return None, None
        ahead_by = payload.get("ahead_by")
        ahead = int(ahead_by) if isinstance(ahead_by, int) else None
        raw_files = payload.get("files")
        changed_files: list[str] | None = None
        if isinstance(raw_files, list) and len(raw_files) < 300:
            changed_files = [
                f["filename"] for f in raw_files if isinstance(f, dict) and isinstance(f.get("filename"), str)
            ]
        return ahead, changed_files
    except (OSError, ValueError, urllib.error.URLError):
        return None, None


def default_fetch_git_compare(repo: str, base: str, head: str, *, timeout: float = 10.0) -> int | None:
    """Best-effort commit count between local locked commit and remote HEAD via GitHub API."""
    return default_fetch_git_compare_details(repo, base, head, timeout=timeout)[0]


_ORIG_DEFAULT_FETCH_GIT_COMPARE = default_fetch_git_compare


def _compact_update_entry(item: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "name",
        "kind",
        "local",
        "pinned",
        "remote",
        "status",
        "local_behind_pinned",
        "ahead_by",
        "skill_files_changed",
        "changed_skill_files",
        "changed_files_verified",
        "mismatched_files",
        "advisory_only",
        "upgrade_hint",
        "note",
    )
    return {k: copy.deepcopy(item[k]) for k in keys if k in item}


def _local_binding_fingerprint(root: Path) -> str:
    files: dict[str, str | None] = {}
    for rel in (
        "skills-lock.json",
        "installation/toolchain.json",
        "installation/cli/package.json",
        "installation/ai_cli/package.json",
    ):
        p = root / rel
        files[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
    cli_ver, sdk_ver = _resolve_local_cli_and_sdk(root)
    ai_cli_ver = _resolve_local_ai_cli(root)
    payload = {
        "files": files,
        "cli": cli_ver,
        "sdk": sdk_ver,
        "ai_cli": ai_cli_ver,
        "pinned": sorted(_resolve_pinned_npm_versions(root).items()),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _has_checkable_local_tools(root: Path) -> bool:
    for src in _resolve_local_skill_sources(root):
        if GIT_SHA_RE.fullmatch(src.get("commit") or ""):
            return True
    if _resolve_local_cli_and_sdk(root)[0] is not None:
        return True
    if _resolve_local_ai_cli(root) is not None:
        return True
    return bool(_resolve_pinned_npm_versions(root))


def _check_local_skill_lock(root: Path) -> dict[str, Any] | None:
    lock = _read_skills_lock(root)
    if not lock:
        return None
    if not (lock.get("skills") or lock.get("support_files")):
        return None
    from lca_gate import skill_binding

    binding = skill_binding(root)
    if binding.get("status") == "lock_verified":
        return None
    return {
        "name": "skills-lock.json",
        "kind": "local_lock",
        "status": str(binding.get("status") or "installation_incomplete_or_changed"),
        "mismatched_files": list(binding.get("mismatched_files") or []),
        "upgrade_hint": "Restore locked .agents/skills files or update skills-lock.json and run `make check PYTHON=.venv/bin/python`.",
    }


def resolve_ttl_seconds(ttl_seconds: int | None = None) -> int:
    if ttl_seconds is not None:
        return max(0, int(ttl_seconds))
    raw = os.environ.get(TTL_ENV_VAR)
    if raw is not None and raw.strip():
        try:
            return max(0, int(raw.strip()))
        except ValueError:
            pass
    return DEFAULT_TTL_SECONDS


def check_upstream_updates(
    root: Path,
    *,
    timeout: float = 10.0,
    fetch_npm_latest: Callable[[str], str] | None = None,
    fetch_git_head: Callable[[str], str] | None = None,
    fetch_git_compare: Callable[[str, str, str], int | None] | None = None,
    fetch_git_compare_files: Callable[[str, str, str], list[str] | None] | None = None,
) -> dict[str, Any]:
    """Compare locally locked CLI, SDK, and Skill commits against remote origins (read-only)."""
    root = Path(root).resolve()

    cli_ver, sdk_ver = _resolve_local_cli_and_sdk(root)
    ai_cli_ver = _resolve_local_ai_cli(root)
    pinned = _resolve_pinned_npm_versions(root)
    skill_sources = _resolve_local_skill_sources(root)
    tracked_prefixes = _resolve_tracked_skill_prefixes(root)

    items: list[dict[str, Any]] = []
    blocking_updates: list[dict[str, Any]] = []
    advisory_updates: list[dict[str, Any]] = []
    updates_available = False
    all_checks_succeeded = True

    npm_specs: list[tuple[str, str | None, str | None, str, bool]] = [
        (
            "@tiangong-lca/cli",
            cli_ver,
            pinned.get("@tiangong-lca/cli"),
            "Update CLI installation and update .control/runtime.local.json",
            False,
        ),
        (
            "@tiangong-lca/tidas-sdk",
            sdk_ver,
            None,
            "Bundled inside @tiangong-lca/cli; adopted when @tiangong-lca/cli releases an upgrade",
            True,
        ),
    ]
    if ai_cli_ver is not None or "@tiangong-ai/cli" in pinned:
        npm_specs.append(
            (
                "@tiangong-ai/cli",
                ai_cli_ver,
                pinned.get("@tiangong-ai/cli"),
                "Update @tiangong-ai/cli installation (installation/ai_cli) and runtime config",
                ai_cli_ver is None,
            )
        )

    for pkg_name, local_ver, pinned_ver, hint, advisory_only in npm_specs:
        item: dict[str, Any] = {"name": pkg_name, "kind": "npm", "local": local_ver, "remote": None}
        if pinned_ver is not None:
            item["pinned"] = pinned_ver
        if advisory_only:
            item["advisory_only"] = True

        local_behind_pinned = bool(local_ver and pinned_ver and _is_newer_version(local_ver, pinned_ver))
        if local_behind_pinned:
            item["local_behind_pinned"] = True

        effective_ver = local_ver or pinned_ver
        if not effective_ver:
            item["status"] = "unconfigured"
            item["note"] = "Package unavailable through the configured launcher binding"
            all_checks_succeeded = False
            items.append(item)
            continue

        try:
            remote_ver = (
                default_fetch_npm_latest(pkg_name, timeout=timeout)
                if fetch_npm_latest is None
                else fetch_npm_latest(pkg_name)
            )
            item["remote"] = remote_ver
            remote_behind = _is_newer_version(effective_ver, remote_ver)
            if remote_behind or local_behind_pinned:
                item["status"] = "update_available"
                item["upgrade_hint"] = hint
                if local_ver is None and pinned_ver is not None:
                    item["note"] = "Local CLI not installed; compared against pinned package.json."
                updates_available = True
                if advisory_only:
                    advisory_updates.append(_compact_update_entry(item))
                else:
                    blocking_updates.append(_compact_update_entry(item))
            else:
                item["status"] = "up_to_date"
                if local_ver is None and pinned_ver is not None:
                    item["note"] = "Local CLI not installed; pinned package.json matches remote."
        except Exception as exc:
            item["note"] = str(exc)
            all_checks_succeeded = False
            if local_behind_pinned:
                item["status"] = "local_behind_pinned"
                item["upgrade_hint"] = hint
                updates_available = True
                if advisory_only:
                    advisory_updates.append(_compact_update_entry(item))
                else:
                    blocking_updates.append(_compact_update_entry(item))
            else:
                item["status"] = "check_failed"
        items.append(item)

    if not skill_sources:
        all_checks_succeeded = False
        items.append(
            {
                "name": "skills-lock.json",
                "kind": "git",
                "local": None,
                "remote": None,
                "status": "unconfigured",
                "note": "skills-lock.json missing or contains no repository sources",
            }
        )
    else:
        for src in skill_sources:
            repo = src["repository"]
            local_sha = src["commit"] or None
            item = {"name": repo, "kind": "git", "local": local_sha, "remote": None}
            if not local_sha:
                all_checks_succeeded = False
                item["status"] = "unconfigured"
                item["note"] = "Missing commit hash in skills-lock.json"
                items.append(item)
                continue
            try:
                remote_sha = (
                    default_fetch_git_head(repo, timeout=timeout)
                    if fetch_git_head is None
                    else fetch_git_head(repo)
                )
                item["remote"] = remote_sha
                if remote_sha == local_sha:
                    item["status"] = "up_to_date"
                    item["ahead_by"] = 0
                else:
                    if fetch_git_compare_files is not None:
                        ahead = (
                            default_fetch_git_compare(repo, local_sha, remote_sha, timeout=timeout)
                            if fetch_git_compare is None
                            else fetch_git_compare(repo, local_sha, remote_sha)
                        )
                        changed_files = fetch_git_compare_files(repo, local_sha, remote_sha)
                    elif fetch_git_compare is None and default_fetch_git_compare is _ORIG_DEFAULT_FETCH_GIT_COMPARE:
                        ahead, changed_files = default_fetch_git_compare_details(
                            repo, local_sha, remote_sha, timeout=timeout
                        )
                    else:
                        compare_fn = fetch_git_compare or default_fetch_git_compare
                        ahead = compare_fn(repo, local_sha, remote_sha)
                        changed_files = None

                    if ahead is not None:
                        item["ahead_by"] = ahead

                    prefixes = tracked_prefixes.get(repo, ())
                    if changed_files is not None and prefixes:
                        matched = [
                            path
                            for path in changed_files
                            if any(path == pref or path.startswith(pref) for pref in prefixes)
                        ]
                        item["skill_files_changed"] = len(matched)
                        if not matched:
                            item["status"] = "up_to_date"
                            item["non_skill_commits_only"] = True
                            ahead_desc = f" by {ahead} commit(s)" if ahead is not None else ""
                            item["note"] = (
                                f"Upstream HEAD is ahead{ahead_desc} outside locked skill paths; "
                                "tracked skill files are unchanged."
                            )
                        else:
                            item["status"] = "update_available"
                            item["changed_skill_files"] = matched[:20]
                            item["upgrade_hint"] = (
                                f"Review upstream diff ({repo}), sync .agents/skills + skills-lock.json, "
                                "then run `make check PYTHON=.venv/bin/python`."
                            )
                            updates_available = True
                            blocking_updates.append(_compact_update_entry(item))
                    else:
                        item["status"] = "update_available"
                        if prefixes and changed_files is None:
                            item["changed_files_verified"] = False
                        item["upgrade_hint"] = (
                            f"Review upstream diff ({repo}), sync .agents/skills + skills-lock.json, "
                            "then run `make check PYTHON=.venv/bin/python`."
                        )
                        updates_available = True
                        blocking_updates.append(_compact_update_entry(item))
            except Exception as exc:
                item["status"] = "check_failed"
                item["note"] = str(exc)
                all_checks_succeeded = False
            items.append(item)

    recommended_commands = [
        "make check PYTHON=.venv/bin/python",
        ".venv/bin/python bin/check_skill_lock.py",
        ".venv/bin/python bin/setup_local.py --doctor",
    ]
    if updates_available:
        recommended_commands.insert(
            0,
            "# Review upstream changes before upgrading locked files so active runs are not disrupted.",
        )

    return {
        "schema": SCHEMA,
        "checked_at": _utc_iso(),
        "local_binding_fingerprint": _local_binding_fingerprint(root),
        "updates_available": updates_available,
        "all_checks_succeeded": all_checks_succeeded,
        "blocking_updates": blocking_updates,
        "advisory_updates": advisory_updates,
        "items": items,
        "recommended_commands": recommended_commands,
    }


def _merge_local_lock_issue(report: dict[str, Any], local_lock_issue: dict[str, Any] | None) -> dict[str, Any]:
    blocking = [entry for entry in (report.get("blocking_updates") or []) if entry.get("kind") != "local_lock"]
    if local_lock_issue is not None:
        blocking.append(local_lock_issue)
    report["blocking_updates"] = blocking
    if blocking:
        report["status"] = "update_available"
    elif not report.get("all_checks_succeeded", True):
        report["status"] = "check_failed"
    else:
        report["status"] = "up_to_date"
    return report


def check_cached_freshness(
    root: Path,
    *,
    ttl_seconds: int | None = None,
    force_refresh: bool = False,
    timeout: float = 5.0,
    now: datetime | None = None,
    fetch_npm_latest: Callable[[str], str] | None = None,
    fetch_git_head: Callable[[str], str] | None = None,
    fetch_git_compare: Callable[[str, str, str], int | None] | None = None,
    fetch_git_compare_files: Callable[[str, str, str], list[str] | None] | None = None,
) -> dict[str, Any]:
    """Check upstream CLI and Skill freshness using a 24h TTL local cache."""
    root = Path(root).resolve()
    ttl = resolve_ttl_seconds(ttl_seconds)
    cache_path = root / DEFAULT_CACHE_REL

    if not _has_checkable_local_tools(root):
        return {
            "schema": SCHEMA,
            "status": "not_configured",
            "cache_status": "skipped",
            "ttl_seconds": ttl,
            "updates_available": False,
            "all_checks_succeeded": True,
            "blocking_updates": [],
            "advisory_updates": [],
            "items": [],
        }

    current_dt = now or datetime.now(timezone.utc)
    if current_dt.tzinfo is None:
        current_dt = current_dt.replace(tzinfo=timezone.utc)
    else:
        current_dt = current_dt.astimezone(timezone.utc)

    fp = _local_binding_fingerprint(root)
    local_lock_issue = _check_local_skill_lock(root)

    if not force_refresh and ttl > 0 and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
        if isinstance(cached, dict) and cached.get("schema") == SCHEMA and cached.get("local_binding_fingerprint") == fp:
            checked_dt = _parse_utc_iso(cached.get("checked_at"))
            if checked_dt is not None:
                age = (current_dt - checked_dt).total_seconds()
                effective_ttl = ttl if cached.get("all_checks_succeeded") else min(ttl, FAILED_CHECK_RETRY_SECONDS)
                if 0 <= age < effective_ttl:
                    report = copy.deepcopy(cached)
                    report["cache_status"] = "cached"
                    report["cache_age_seconds"] = int(age)
                    report["ttl_seconds"] = ttl
                    report["cache_path"] = str(cache_path)
                    return _merge_local_lock_issue(report, local_lock_issue)

    report = check_upstream_updates(
        root,
        timeout=timeout,
        fetch_npm_latest=fetch_npm_latest,
        fetch_git_head=fetch_git_head,
        fetch_git_compare=fetch_git_compare,
        fetch_git_compare_files=fetch_git_compare_files,
    )
    report["checked_at"] = _utc_iso(current_dt)
    try:
        _atomic_write_text(cache_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(cache_path.with_suffix(".md"), render_markdown_report(report))
    except OSError:
        pass
    report["cache_status"] = "refreshed"
    report["cache_age_seconds"] = 0
    report["ttl_seconds"] = ttl
    report["cache_path"] = str(cache_path)
    return _merge_local_lock_issue(report, local_lock_issue)


def _format_blocking_summary(blocking: list[dict[str, Any]]) -> str:
    details: list[str] = []
    for item in blocking:
        if item.get("kind") == "local_lock":
            mismatched = item.get("mismatched_files") or []
            sample = f": {', '.join(mismatched[:5])}" if mismatched else ""
            details.append(f"skills-lock.json ({item.get('status')}{sample})")
        elif item.get("local_behind_pinned"):
            details.append(f"{item['name']} local={item.get('local')} < pinned={item.get('pinned')}")
        elif item.get("kind") == "git":
            loc = (item.get("local") or "-")[:8]
            rem = (item.get("remote") or "-")[:8]
            changed = item.get("changed_skill_files") or []
            sample = f" [{', '.join(changed[:3])}]" if changed else ""
            details.append(f"{item['name']} ({loc} -> {rem}{sample})")
        else:
            details.append(f"{item['name']} ({item.get('local') or item.get('pinned') or '-'} -> {item.get('remote') or '-'})")
    return "; ".join(details)


def enforce_freshness_gate(
    root: Path,
    *,
    operation: str,
    allow_stale: bool = False,
    force_refresh: bool = False,
    ttl_seconds: int | None = None,
    timeout: float = 5.0,
    **check_kwargs: Any,
) -> dict[str, Any]:
    """Block new work entrypoints when locked Skills or CLI lag actionable upstream releases."""
    report = check_cached_freshness(
        root,
        ttl_seconds=ttl_seconds,
        force_refresh=force_refresh,
        timeout=timeout,
        **check_kwargs,
    )
    if report.get("status") == "not_configured":
        report["gate_status"] = "not_configured"
        return report

    blocking = list(report.get("blocking_updates") or [])
    if blocking:
        if allow_stale:
            report["gate_status"] = "bypassed_explicitly"
            return report
        report["gate_status"] = "blocked"
        summary = _format_blocking_summary(blocking)
        raise StaleToolchainError(
            f"Cannot run {operation}: local CLI or Skills are stale or mismatched ({summary}). "
            "Run `.venv/bin/python bin/check_upstream_updates.py` (or `make check-updates`), align your CLI/Skills "
            "with remote, and verify with `make check PYTHON=.venv/bin/python`; or pass `--allow-stale-tools` to proceed explicitly "
            "(use `--refresh-updates` to bypass the 24h cache after upgrading).",
            report=report,
            blocking_updates=blocking,
        )

    if not report.get("all_checks_succeeded", True):
        report["gate_status"] = "check_failed_warning"
    elif report.get("advisory_updates"):
        report["gate_status"] = "up_to_date_with_advisories"
    else:
        report["gate_status"] = "up_to_date"
    return report


def freshness_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Return deterministic freshness fields safe for idempotent command payloads."""
    return {
        "status": report.get("status"),
        "gate_status": report.get("gate_status"),
        "cache_status": report.get("cache_status"),
        "checked_at": report.get("checked_at"),
        "ttl_seconds": report.get("ttl_seconds"),
        "blocking_updates": list(report.get("blocking_updates") or []),
        "advisory_updates": list(report.get("advisory_updates") or []),
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a concise Markdown summary alongside the JSON report."""
    lines = [
        "# TianGong Workbench Upstream Update Report",
        "",
        f"- **Checked at (UTC)**: `{report.get('checked_at')}`",
        f"- **Updates available**: `{report.get('updates_available')}`",
        f"- **All checks succeeded**: `{report.get('all_checks_succeeded')}`",
        f"- **Blocking updates**: `{len(report.get('blocking_updates') or [])}`",
        f"- **Advisory updates**: `{len(report.get('advisory_updates') or [])}`",
        "",
        "| Component | Kind | Local | Remote | Status | Details |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report.get("items") or []:
        local = item.get("local") or "-"
        remote = item.get("remote") or "-"
        if item.get("kind") == "git":
            local = local[:8] if len(local) >= 8 else local
            remote = remote[:8] if len(remote) >= 8 else remote
        details = []
        if item.get("advisory_only"):
            details.append("advisory_only")
        if item.get("local_behind_pinned"):
            details.append(f"pinned={item.get('pinned')}")
        if item.get("non_skill_commits_only"):
            details.append("non_skill_commits_only")
        if item.get("ahead_by") is not None and item.get("status") == "update_available":
            details.append(f"ahead_by={item['ahead_by']}")
        if item.get("note"):
            details.append(str(item["note"]))
        if item.get("upgrade_hint"):
            details.append(str(item["upgrade_hint"]))
        lines.append(
            f"| `{item.get('name')}` | `{item.get('kind')}` | `{local}` | `{remote}` | "
            f"`{item.get('status')}` | {'; '.join(details) if details else '-'} |"
        )
    lines.extend(["", "## Verification Commands After Any Manual Upgrade", "", "```sh"])
    for cmd in report.get("recommended_commands") or []:
        lines.append(str(cmd))
    lines.append("```")
    return "\n".join(lines) + "\n"


def render_launchd_plist(root: Path, *, hour: int = 9, minute: int = 0) -> str:
    """Render the macOS LaunchAgent plist for daily non-destructive upstream checks."""
    root_resolved = Path(root).resolve()
    venv_py = root_resolved / ".venv" / "bin" / "python"
    python_exec = str(venv_py if venv_py.is_file() else Path(sys.executable))
    script_path = str(root_resolved / "bin" / "check_upstream_updates.py")
    out_dir = root_resolved / ".harness-local" / "upstream-updates"
    report_path = str(out_dir / "latest.json")
    out_log = str(out_dir / "launchd.out.log")
    err_log = str(out_dir / "launchd.err.log")

    args = [python_exec, script_path, "--write-report", report_path, "--notify-macos"]
    arg_lines = "\n".join(f"    <string>{xml_escape(arg)}</string>" for arg in args)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        f"  <key>Label</key><string>{LAUNCHD_LABEL}</string>\n"
        "  <key>ProgramArguments</key>\n"
        "  <array>\n"
        f"{arg_lines}\n"
        "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{xml_escape(str(root_resolved))}</string>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "  <key>StartCalendarInterval</key>\n"
        f"  <dict><key>Hour</key><integer>{int(hour)}</integer><key>Minute</key><integer>{int(minute)}</integer></dict>\n"
        f"  <key>StandardOutPath</key><string>{xml_escape(out_log)}</string>\n"
        f"  <key>StandardErrorPath</key><string>{xml_escape(err_log)}</string>\n"
        "</dict>\n"
        "</plist>\n"
    )


def _notify_macos_best_effort(report: dict[str, Any]) -> None:
    if sys.platform != "darwin" or not report.get("updates_available"):
        return
    if "blocking_updates" in report:
        outdated = [item["name"] for item in (report.get("blocking_updates") or []) if item.get("name")]
    else:
        outdated = [
            item["name"] for item in (report.get("items") or []) if item.get("status") == "update_available"
        ]
    if not outdated:
        return
    msg = f"Updates available: {', '.join(outdated)}"
    safe_msg = msg.replace("\\", "\\\\").replace('"', '\\"')
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification "{safe_msg}" with title "TianGong Workbench"',
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Workbench repository root")
    parser.add_argument("--write-report", type=Path, help="Atomically write JSON report and sibling .md")
    parser.add_argument("--cached", action="store_true", help="Use the 24h TTL local cache unless expired")
    parser.add_argument("--ttl-seconds", type=int, help="Override freshness cache TTL in seconds")
    parser.add_argument("--blocking-only", action="store_true", help="With --fail-on-update, exit 10 only on blocking updates")
    parser.add_argument("--fail-on-update", action="store_true", help="Exit with code 10 if updates are available")
    parser.add_argument("--notify-macos", action="store_true", help="Send best-effort macOS notification on update")
    parser.add_argument("--print-launchd-plist", action="store_true", help="Print macOS LaunchAgent plist XML")
    parser.add_argument(
        "--install-launchd",
        action="store_true",
        help="Write ~/Library/LaunchAgents/com.tiangong.workbench-upstream-check.plist",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    if args.print_launchd_plist:
        print(render_launchd_plist(root), end="")
        return 0

    if args.install_launchd:
        plist_text = render_launchd_plist(root)
        log_dir = root / ".harness-local" / "upstream-updates"
        log_dir.mkdir(parents=True, exist_ok=True)
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        _atomic_write_text(plist_path, plist_text)
        print(
            json.dumps(
                {
                    "schema": SCHEMA,
                    "installed_plist": str(plist_path),
                    "label": LAUNCHD_LABEL,
                    "load_hint": (
                        f"launchctl bootout gui/$(id -u)/{LAUNCHD_LABEL} 2>/dev/null || true; "
                        f"launchctl bootstrap gui/$(id -u) {plist_path}"
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cached:
        report = check_cached_freshness(root, ttl_seconds=args.ttl_seconds)
    else:
        report = check_upstream_updates(root)
    if args.write_report:
        report_path = args.write_report
        if not report_path.is_absolute():
            report_path = root / report_path
        _atomic_write_text(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(report_path.with_suffix(".md"), render_markdown_report(report))

    if args.notify_macos:
        _notify_macos_best_effort(report)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.fail_on_update:
        if args.blocking_only:
            if report.get("blocking_updates"):
                return 10
        elif report["updates_available"]:
            return 10
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
