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

from lci_bench.official_cli import CLI_VERSION, NODE_BIN, TOOLCHAIN, run_official_cli
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.workspace_assets import MARKDOWN_LINK, TS_CLI_WRAPPER, files, guidance_text, mounted_bytes, relative_link, verify_assets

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
    tools_enabled = capabilities["mount_tiangong_tools"]
    expected = {}
    aliases = {}
    if agent:
        expected = {name: mounted_bytes(source, name, mount_skill_references=spec.mount_skill_references)
                    for source, name in files(**capabilities)}
        expected["AGENTS.md"] = guidance_text(spec.key).encode()
        expected[".venv/pyvenv.cfg"] = b"include-system-site-packages = false\n"
        aliases = {
            ".venv/bin/python": str(REPO_ROOT / ".venv/bin/python"),
            ".venv/bin/python3": "python",
            ".venv/lib": str(REPO_ROOT / ".venv/lib"),
        }
        if tools_enabled:
            boundary = (REPO_ROOT / "lci_bench/tool_boundary.py").read_bytes()
            expected[".venv/bin/_lci_bench_boundary.py"] = boundary
            expected["tools/_lci_bench_boundary.py"] = boundary
            expected[".venv/bin/tiangong-lca"] = expected["tools/bench_tiangong_cli.py"]
            expected[".venv/bin/tiangong-lci-tools"] = TS_CLI_WRAPPER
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

    executables = (".venv/bin/python", ".venv/bin/python3") if agent else ()
    if tools_enabled:
        executables += (".venv/bin/node", ".venv/bin/tiangong-lca", ".venv/bin/tiangong-lci-tools")
    drift.extend(name for name in executables if (root / name).is_file() and not os.access(root / name, os.X_OK))
    expected_paths = set(expected) | set(aliases)
    expected_dirs = {parent.as_posix() for name in expected_paths for parent in Path(name).parents}
    forbidden = {"roles", "workflows", "bin", "workspace", ".bench_control", "private_eval", ".secrets", ".env"}
    if not tools_enabled:
        forbidden.add(".toolchain")
    residual = {name for name in forbidden if (root / name).exists() or (root / name).is_symlink()}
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
    reference = REPO_ROOT / "datasets" / task["split"] / task["episode_id"] / "private_eval/g1_g4_reference.json"
    privacy = audit_assets(seen, reference)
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
    return {"ok": runtime_ok and not any((missing, drift, links, residual, *privacy.values())),
            "missing": sorted(missing), "digest_mismatches": sorted(set(drift)), "broken_links": sorted(set(links)),
            "residual_or_private_paths": sorted(residual), "official_runtime": runtime, **privacy}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace", type=Path)
    report = preflight(parser.parse_args().workspace)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
