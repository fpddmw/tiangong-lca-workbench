"""Mount the installed TianGong CLI and run only its local validation surface."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

CLI_VERSION = "0.4.6"
TOOLCHAIN = Path(".toolchain/tiangong-lca")
NODE_TOOLCHAIN = Path(".toolchain/node")
CLI_ENTRY = Path("node_modules/@tiangong-lca/cli/bin/tiangong-lca.js")
NODE_BIN = Path("bin/node")
NODE_ENV = "LCI_BENCH_TIANGONG_NODE"
CLI_ENV = "LCI_BENCH_TIANGONG_CLI_ENTRY"
SCIENCE_SANDBOX_ENV = "LCI_BENCH_SCIENCE_SANDBOX"


def _find_node_binary(repo: Path) -> Path | None:
    if NODE_ENV in os.environ:
        return Path(os.environ[NODE_ENV]).expanduser().resolve(strict=True)
    roots = (repo, repo.parent / "tiangong-lca-workbench")
    for root in roots:
        for candidate in sorted((root / ".toolchain/node").glob("*/bin/node"), reverse=True):
            if candidate.is_file():
                return candidate
        direct = root / ".toolchain/node/bin/node"
        if direct.is_file():
            return direct
    return None


def mount_node_runtime(workspace: Path, repo: Path) -> Path:
    """Mount the standalone Node 24 runtime into `.toolchain/node/bin/node` (Layer 2 neutral)."""
    node = _find_node_binary(repo)
    if node is None or not os.access(node, os.X_OK):
        raise ValueError(f"Install Node 24 under .toolchain/node/*/bin/node, or set {NODE_ENV}")
    dest = workspace / NODE_TOOLCHAIN / NODE_BIN
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(node, dest)
    dest.chmod(0o755)
    return dest


def mount_official_cli(workspace: Path, repo: Path) -> None:
    roots = (repo, repo.parent / "tiangong-lca-workbench")
    rel_candidates = (
        Path(f".toolchain/cli/{CLI_VERSION}") / CLI_ENTRY,
        Path(f".toolchain/package-tools/cli-{CLI_VERSION}") / CLI_ENTRY,
        Path("installation/cli") / CLI_ENTRY,
    )
    if CLI_ENV in os.environ:
        entry = Path(os.environ[CLI_ENV]).expanduser().resolve(strict=True)
    else:
        entry = next(
            (
                candidate
                for rel in rel_candidates
                for root in roots
                if (candidate := root / rel).is_file()
            ),
            None,
        )
    node = _find_node_binary(repo)
    if entry is None or node is None or not os.access(node, os.X_OK):
        raise ValueError(f"Install the offline TianGong CLI and Node, or set {CLI_ENV} and {NODE_ENV}")

    package = entry.parent.parent
    manifest = json.loads((package / "package.json").read_text())
    if manifest.get("name") != "@tiangong-lca/cli" or manifest.get("version") != CLI_VERSION:
        raise ValueError(f"The offline toolchain requires @tiangong-lca/cli@{CLI_VERSION}")
    modules = package.parent.parent
    if entry != modules / CLI_ENTRY.relative_to("node_modules"):
        raise ValueError(f"{CLI_ENV} must identify the installed @tiangong-lca/cli entry")
    for path in modules.rglob("*"):
        if path.is_symlink() and (path.readlink().is_absolute() or not path.resolve().is_relative_to(modules.resolve())):
            raise ValueError("The installed CLI dependency tree contains a symlink outside node_modules")

    target = workspace / TOOLCHAIN
    (target / NODE_BIN.parent).mkdir(parents=True, exist_ok=True)
    shutil.copy2(node, target / NODE_BIN)
    (target / NODE_BIN).chmod(0o755)
    shutil.copytree(modules, target / "node_modules", symlinks=True)


def run_official_cli(workspace: Path, args: list[str], *, inputs: tuple[Path, ...] = ()) -> subprocess.CompletedProcess:
    """Run the already selected public command in a network-denied subprocess."""
    from .runtime.sandbox import build_cli_seatbelt_profile, default_protected_deny_paths

    runtime = workspace / TOOLCHAIN
    node, entry = runtime / NODE_BIN, runtime / CLI_ENTRY
    if not os.access(node, os.X_OK) or not entry.is_file():
        raise ValueError("The offline TianGong SDK is missing from this prepared workspace")
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        raise ValueError("The official offline CLI requires macOS Seatbelt")
    if os.environ.get(SCIENCE_SANDBOX_ENV) == str(workspace):
        # The broker already confined the science subprocess and its children.
        return _run_cli([str(node), str(entry), *args], runtime, Path(os.environ["TMPDIR"]))
    with tempfile.TemporaryDirectory(prefix="lci-sdk-") as scratch:
        temp = Path(scratch).resolve()
        policy = build_cli_seatbelt_profile(
            writable_roots=(temp,), denied_paths=default_protected_deny_paths(control_dir=workspace.parent / ".bench_control"),
            deny_network=True, runs_root=workspace, read_allowed_roots=(runtime, *inputs), allow_global_tmp_write=False,
        )
        return _run_cli(["/usr/bin/sandbox-exec", "-p", policy, str(node), str(entry), *args], runtime, temp)


def _run_cli(argv: list[str], cwd: Path, temp: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv, cwd=cwd, env={"PATH": "/usr/bin:/bin", "HOME": str(temp), "TMPDIR": str(temp)},
            text=True, capture_output=True, timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("The official offline CLI exceeded its 30-second limit") from exc

