#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.official_cli import CLI_VERSION, NODE_BIN, NODE_TOOLCHAIN, TOOLCHAIN, run_official_cli
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.workspace_assets import (
    LCA_CLI_WRAPPER,
    MARKDOWN_LINK,
    TS_CLI_WRAPPER,
    WS_CLI_WRAPPER,
    files,
    guidance_text,
    mounted_bytes,
    relative_link,
    verify_assets,
)

_UUID = re.compile(rb"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I)
_SECRET = re.compile(rb"/Users/[^/\s]+/|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{24,}")


def audit_assets(entries, reference: Path | None) -> dict:
    hidden = set(_UUID.findall(reference.read_bytes().lower())) if reference and reference.is_file() else set()
    leaks = {}
    markers = []
    for name, raw in entries:
        if overlap := hidden.intersection(_UUID.findall(raw.lower())):
            leaks[name] = len(overlap)
        if _SECRET.search(raw):
            markers.append(name)
    return {"uuid_overlaps": leaks, "private_markers": sorted(markers)}


def preflight(root: Path) -> dict:
    root = root.resolve()
    try:
        verify_assets()
        task = json.loads((root / "STAGE_TASK.json").read_bytes())
        mode = json.loads((root / ".bench_mode.json").read_bytes())
        spec = get_paradigm_spec(task["paradigm_key"])
    except (OSError, TypeError, KeyError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    capabilities = spec.workspace_capabilities
    agent = spec.key != "maintenance_noop"
    ws_cli_enabled = capabilities["mount_workspace_cli"]
    tools_enabled = capabilities["mount_tiangong_tools"]
    expected = {}
    aliases = {}
    if agent:
        expected = {name: mounted_bytes(source, name, mount_skill_references=capabilities["mount_skill_references"])
                    for source, name in files(**capabilities)}
        expected["AGENTS.md"] = guidance_text(spec.key).encode()
        expected[".venv/pyvenv.cfg"] = b"include-system-site-packages = false\n"
        aliases = {
            ".venv/bin/python": str(REPO_ROOT / ".venv/bin/python"),
            ".venv/bin/python3": "python",
            ".venv/lib": str(REPO_ROOT / ".venv/lib"),
        }
        if ws_cli_enabled:
            expected[".venv/bin/lci-ws"] = WS_CLI_WRAPPER
            aliases[".venv/bin/node"] = (Path("../..") / NODE_TOOLCHAIN / NODE_BIN).as_posix()
        if tools_enabled:
            expected[".venv/bin/tiangong-lca"] = LCA_CLI_WRAPPER
            expected[".venv/bin/tiangong-lci-tools"] = TS_CLI_WRAPPER
            if not ws_cli_enabled:
                aliases[".venv/bin/node"] = (Path("../..") / TOOLCHAIN / NODE_BIN).as_posix()
        skill_dirs = {name.split("/")[2] for name in expected if name.startswith(".agents/skills/")}
        aliases.update({f"skills/{name}": f"../.agents/skills/{name}" for name in skill_dirs})

    missing = []
    drift = [filename for filename, metadata in (("STAGE_TASK.json", task), (".bench_mode.json", mode))
             if any(metadata.get(name) is not value for name, value in capabilities.items())]
    links = []
    seen = []
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            drift.append(name)
            continue
        if not path.is_file():
            missing.append(name)
            continue
        actual = path.read_bytes()
        if actual != raw:
            drift.append(name)
        seen.append((name, actual))
        if path.suffix == ".md":
            for _, url in MARKDOWN_LINK.findall(actual.decode("utf-8")):
                dest = relative_link(name, url)
                if dest and (not (root / dest).resolve().is_relative_to(root) or not (root / dest).exists()):
                    links.append((name, dest))
    for name, target in aliases.items():
        path = root / name
        if not path.is_symlink():
            (drift if path.exists() else missing).append(name)
        elif path.readlink() != Path(target) or not path.exists():
            links.append((name, target))

    node_rel = (NODE_TOOLCHAIN / NODE_BIN).as_posix()
    if ws_cli_enabled:
        node_path = root / node_rel
        if node_path.is_symlink() or not node_path.resolve().is_relative_to(root):
            drift.append(node_rel)
        elif not node_path.is_file():
            missing.append(node_rel)
        elif not os.access(node_path, os.X_OK):
            drift.append(node_rel)

    executables: list[str] = [".venv/bin/python", ".venv/bin/python3"] if agent else []
    if ws_cli_enabled:
        executables.extend((".venv/bin/node", ".venv/bin/lci-ws"))
    if tools_enabled:
        if ".venv/bin/node" not in executables:
            executables.append(".venv/bin/node")
        executables.extend((".venv/bin/tiangong-lca", ".venv/bin/tiangong-lci-tools"))
    drift.extend(name for name in executables if (root / name).is_file() and not os.access(root / name, os.X_OK))
    expected_paths = set(expected) | set(aliases)
    expected_dirs = {parent.as_posix() for name in expected_paths for parent in Path(name).parents}
    forbidden = {"roles", "workflows", "bin", "workspace", ".bench_control", "private_eval", ".secrets", ".env"}
    if not ws_cli_enabled and not tools_enabled:
        forbidden.add(".toolchain")
    if not tools_enabled:
        forbidden.update({
            ".toolchain/tiangong-lca",
            "tools/ts",
            "tools/skill_cli",
            ".venv/bin/tiangong-lca",
            ".venv/bin/tiangong-lci-tools",
            ".control",
            "docs/SHARED_TOOLING_GUIDE.md",
            "docs/PRINCIPLES_AND_DATA_RULES.md",
        })
    if not capabilities["mount_tiangong_skills"]:
        forbidden.update({"skills", ".agents"})
    residual = {name for name in forbidden if (root / name).exists() or (root / name).is_symlink()}
    if ws_cli_enabled or tools_enabled:
        tc_root = root / ".toolchain"
        if tc_root.is_symlink():
            residual.add(".toolchain")
        elif tc_root.exists():
            allowed_node_paths = {
                NODE_TOOLCHAIN.as_posix(),
                (NODE_TOOLCHAIN / NODE_BIN.parent).as_posix(),
                node_rel,
            } if ws_cli_enabled else set()
            tiangong_tc_prefix = TOOLCHAIN.as_posix()
            for path in tc_root.rglob("*"):
                rel = path.relative_to(root).as_posix()
                if tools_enabled and (rel == tiangong_tc_prefix or rel.startswith(f"{tiangong_tc_prefix}/")):
                    continue
                if rel in allowed_node_paths and not path.is_symlink():
                    continue
                residual.add(rel)
    for directory in ("docs", "schemas", ".agents", "skills", "tools", ".control", ".venv"):
        mount = root / directory
        if mount.is_symlink() or (mount.exists() and directory not in expected_dirs):
            residual.add(directory)
            continue
        for path in mount.rglob("*"):
            name = path.relative_to(root).as_posix()
            if name not in expected_paths and (name not in expected_dirs or not path.is_dir() or path.is_symlink()):
                residual.add(name)
    residual.update(path.relative_to(root).as_posix() for path in root.rglob("*protected-uuid-families*"))
    if (root / "tools").exists():
        residual.update(path.relative_to(root).as_posix() for path in (root / "tools").rglob("*.py"))
    reference = REPO_ROOT / "datasets" / task["split"] / task["episode_id"] / "private_eval/g1_g4_reference.json"
    privacy = audit_assets(seen, reference)
    ws_runtime = None
    ws_runtime_ok = not ws_cli_enabled
    if ws_cli_enabled and not any((missing, drift, links, residual)):
        try:
            node_ver = subprocess.run([str(root / ".venv/bin/node"), "--version"], cwd=root,
                                      env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=20)
            ws_cli = subprocess.run([str(root / ".venv/bin/lci-ws"), "--help"], cwd=root,
                                    env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=20)
            ws_runtime_ok = (
                node_ver.returncode == 0
                and node_ver.stdout.strip().startswith("v24.")
                and ws_cli.returncode == 0
                and "Usage: lci-ws" in ws_cli.stdout
            )
            ws_runtime = {
                "node_version": node_ver.stdout.strip(),
                "lci_ws_help": ws_cli.returncode == 0 and "Usage: lci-ws" in ws_cli.stdout,
            }
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            ws_runtime_ok = False
    runtime = None
    runtime_ok = not tools_enabled
    if tools_enabled and not any((missing, drift, links, residual)):
        try:
            response = run_official_cli(root, ["runtime", "describe", "--json"])
            data = json.loads(response.stdout)
            version = data["package"]["version"]
            node = Path(data["command"]["executable"]).resolve()
            entry = Path(data["command"]["argv"][0]).resolve()
            contract = run_official_cli(root, ["dataset", "flow", "contract", "--include", "schema", "--json"])
            runtime_ok = (response.returncode == contract.returncode == 0 and version == CLI_VERSION
                          and node.is_relative_to(root / TOOLCHAIN) and entry.is_relative_to(root / TOOLCHAIN))
            node_cli = subprocess.run([str(root / ".venv/bin/tiangong-lci-tools"), "--help"], cwd=root,
                                      env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=20)
            runtime_ok = runtime_ok and node_cli.returncode == 0 and "Usage: tiangong-lci-tools" in node_cli.stdout
            runtime = {"version": version, "content_sha256": data.get("content_sha256"),
                       "native_tools_help": node_cli.returncode == 0}
        except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
            runtime_ok = False
    return {"ok": ws_runtime_ok and runtime_ok and not any((missing, drift, links, residual, *privacy.values())),
            "missing": sorted(missing), "digest_mismatches": sorted(set(drift)), "broken_links": sorted(set(links)),
            "residual_or_private_paths": sorted(residual), "workspace_runtime": ws_runtime,
            "official_runtime": runtime, **privacy}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace", type=Path)
    report = preflight(parser.parse_args().workspace)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
