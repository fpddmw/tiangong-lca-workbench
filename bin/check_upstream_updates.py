#!/usr/bin/env python3
"""Read-only checker for remote @tiangong-lca CLI, SDK, and locked Skills updates."""
from __future__ import annotations

import argparse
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

SCHEMA = "tiangong-lca-workbench.upstream-updates.v1"
LAUNCHD_LABEL = "com.tiangong.workbench-upstream-check"
ROOT = Path(__file__).resolve().parent.parent
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_semver(version: str | None) -> tuple[int, int, int] | None:
    if not isinstance(version, str):
        return None
    match = SEMVER_RE.fullmatch(version.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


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
    for rel in (".control/runtime.local.json", ".control/runtime.json"):
        candidate = root / rel
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                return {}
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
            *sorted((cli_dir / "node_modules" / ".pnpm").glob("@tiangong-lca+tidas-sdk@*/node_modules/@tiangong-lca/tidas-sdk/package.json")),
            *sorted((cli_dir.parent.parent.parent).glob("@tiangong-lca+tidas-sdk@*/node_modules/@tiangong-lca/tidas-sdk/package.json")),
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


def _resolve_local_skill_sources(root: Path) -> list[dict[str, str]]:
    lock_path = root / "skills-lock.json"
    if not lock_path.is_file():
        return []
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(lock, dict):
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


def default_fetch_git_compare(repo: str, base: str, head: str, *, timeout: float = 10.0) -> int | None:
    """Best-effort commit count between local locked commit and remote HEAD via GitHub API."""
    if not base or not head or base == head:
        return 0 if base == head and base else None
    url = f"https://api.github.com/repos/{repo}/compare/{base}...{head}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "tiangong-lca-workbench"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        ahead_by = payload.get("ahead_by") if isinstance(payload, dict) else None
        return int(ahead_by) if isinstance(ahead_by, int) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def check_upstream_updates(
    root: Path,
    *,
    fetch_npm_latest: Callable[[str], str] | None = None,
    fetch_git_head: Callable[[str], str] | None = None,
    fetch_git_compare: Callable[[str, str, str], int | None] | None = None,
) -> dict[str, Any]:
    """Compare locally locked CLI, SDK, and Skill commits against remote origins (read-only)."""
    root = Path(root).resolve()
    npm_fn = fetch_npm_latest or default_fetch_npm_latest
    git_head_fn = fetch_git_head or default_fetch_git_head
    git_compare_fn = fetch_git_compare or default_fetch_git_compare

    cli_ver, sdk_ver = _resolve_local_cli_and_sdk(root)
    skill_sources = _resolve_local_skill_sources(root)

    items: list[dict[str, Any]] = []
    updates_available = False
    all_checks_succeeded = True

    npm_targets = (
        ("@tiangong-lca/cli", cli_ver, "Update CLI installation and update .control/runtime.local.json"),
        (
            "@tiangong-lca/tidas-sdk",
            sdk_ver,
            "Bundled inside @tiangong-lca/cli; adopted when @tiangong-lca/cli releases an upgrade",
        ),
    )
    for pkg_name, local_ver, hint in npm_targets:
        item: dict[str, Any] = {"name": pkg_name, "kind": "npm", "local": local_ver, "remote": None}
        if not local_ver:
            item["status"] = "unconfigured"
            item["note"] = "Not configured or missing in .control/runtime.local.json"
            items.append(item)
            continue
        try:
            remote_ver = npm_fn(pkg_name)
            item["remote"] = remote_ver
            local_sv = _parse_semver(local_ver)
            remote_sv = _parse_semver(remote_ver)
            is_newer = (
                remote_sv > local_sv
                if (local_sv is not None and remote_sv is not None)
                else (remote_ver != local_ver)
            )
            if is_newer:
                item["status"] = "update_available"
                item["upgrade_hint"] = hint
                updates_available = True
            else:
                item["status"] = "up_to_date"
        except Exception as exc:
            item["status"] = "check_failed"
            item["note"] = str(exc)
            all_checks_succeeded = False
        items.append(item)

    if not skill_sources:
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
                item["status"] = "unconfigured"
                item["note"] = "Missing commit hash in skills-lock.json"
                items.append(item)
                continue
            try:
                remote_sha = git_head_fn(repo)
                item["remote"] = remote_sha
                if remote_sha == local_sha:
                    item["status"] = "up_to_date"
                    item["ahead_by"] = 0
                else:
                    item["status"] = "update_available"
                    ahead = git_compare_fn(repo, local_sha, remote_sha)
                    if ahead is not None:
                        item["ahead_by"] = ahead
                    item["upgrade_hint"] = (
                        f"Review upstream diff ({repo}), sync .agents/skills + skills-lock.json, "
                        "then run `make check PYTHON=.venv/bin/python`."
                    )
                    updates_available = True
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
        "updates_available": updates_available,
        "all_checks_succeeded": all_checks_succeeded,
        "items": items,
        "recommended_commands": recommended_commands,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a concise Markdown summary alongside the JSON report."""
    lines = [
        "# TianGong Workbench Upstream Update Report",
        "",
        f"- **Checked at (UTC)**: `{report.get('checked_at')}`",
        f"- **Updates available**: `{report.get('updates_available')}`",
        f"- **All checks succeeded**: `{report.get('all_checks_succeeded')}`",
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
    if args.fail_on_update and report["updates_available"]:
        return 10
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
