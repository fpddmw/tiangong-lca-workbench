"""Workspace science command boundary."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time
import uuid


def forward_command(command: str, arguments: list[str] | None = None) -> int | None:
    directory = os.environ.get("LCI_BENCH_COMMAND_QUEUE")
    if directory is None:
        return None
    base = Path(directory) / uuid.uuid4().hex
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = os.environ.get("PWD")
    request = {"command": command, "args": sys.argv[1:] if arguments is None else arguments, "cwd": cwd}
    incoming = base.with_suffix(".incoming")
    incoming.write_text(json.dumps(request))
    incoming.rename(base.with_suffix(".request"))
    response = base.with_suffix(".response")
    deadline = time.monotonic() + 120
    while not response.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("Science command response timed out")
        time.sleep(0.025)
    result = json.loads(response.read_text())
    sys.stdout.write(result["stdout"])
    sys.stderr.write(result["stderr"])
    return result["returncode"]


def _run_science(root: Path, cwd: Path, command: str, args: list[str], state_index: Path | None):
    import subprocess
    import tempfile

    from .official_cli import NODE_BIN, SCIENCE_SANDBOX_ENV, TOOLCHAIN
    from .paradigm_configs import tiangong_tools_enabled
    from .runtime.sandbox import build_cli_seatbelt_profile, SANDBOX_EXEC
    from .workspace_assets import DOMAIN, INDEX_NAME, REPO_ROOT, verify_assets

    commands = {name: f"tools/{name}.py" for name in ("flow_tool", "check_package_closure", "evidence_pages", "evidence_table", "science_check")}
    commands["tiangong-lca"] = "tools/bench_tiangong_cli.py"
    commands["tiangong-lci-tools"] = "tools/ts/src/cli.ts"
    native_cli = command == "tiangong-lci-tools"
    native_action = args[0] if native_cli and args else ""
    native_flow_write = native_action == "flow" and len(args) > 1 and args[1] in {"build", "update"}
    if command not in commands or not cwd.is_relative_to(root):
        raise ValueError("Science command or working directory outside the approved scope")
    if not tiangong_tools_enabled(root):
        raise PermissionError("Science commands require the TianGong tools capability")
    if not SANDBOX_EXEC.is_file() or sys.platform != "darwin":
        raise ValueError("Science tools require macOS Seatbelt")

    stage = root / "staging"
    if not stage.is_dir() or stage.resolve() != stage:
        raise ValueError("Staging must be a workspace directory")
    if command in {"evidence_pages", "evidence_table"} and args and not args[0].startswith("-"):
        evidence = (cwd / args[0]).resolve()
        if not evidence.is_relative_to(root):
            raise ValueError("Evidence input must be inside the workspace")
    if command == "check_package_closure":
        # Explicit candidate directory is relative to the actual caller, including when invoked from staging.
        if not args or all(arg in {"--json", "--flow-only"} for arg in args):
            args = [str(stage), *args]
    if (command == "flow_tool" or native_cli) and any(arg.partition("=")[0] == "--ef31" for arg in args):
        raise ValueError("The protected index is selected by the benchmark")
    if command == "flow_tool" or native_action == "flow":
        for i, arg in enumerate(args):
            option, equal, value = arg.partition("=")
            if option == "--output":
                if not equal and i + 1 >= len(args):
                    raise ValueError("--output requires a path")
                destination = (cwd / (value if equal else args[i + 1])).resolve()
                if not destination.is_relative_to(stage):
                    raise ValueError("Flow output must be inside staging")

    pinned = verify_assets()
    target = root / commands[command]
    from .workspace_assets import sha256
    checked = [commands[command]]
    if native_cli:
        checked += [name for name in pinned if name.startswith("tools/ts/") and name not in checked]
        if native_action == "flow":
            checked.append("tools/dataset_checks/tidas_flow_sdk.mjs")
    for name in checked:
        artifact = root / name
        if artifact.resolve() != artifact or not artifact.is_file() or sha256(artifact) != pinned[name]:
            raise ValueError(f"Scientific entry point digest mismatch: {name}")

    index = DOMAIN / "guardrails" / INDEX_NAME
    denied = [
        root / name for name in (".bench_control", "private_eval", ".review", ".secrets", ".env", "packets", "receipts")
    ]
    denied += [root.parent / ".bench_control", root.parent / "private_eval"]
    denied += [root / ".control" / name for name in ("auth.json", "runtime.json", "workbench.sqlite")]
    public_probe = command == "science_check"
    if public_probe and ((root / "db").is_symlink() or not (root / "db").is_dir()):
        raise ValueError("The visible workspace database is required")
    with tempfile.TemporaryDirectory(prefix=".science-", dir=None if public_probe or native_cli else stage) as scratch:
        temp = Path(scratch).resolve()
        workspace_reads = (root / "db", stage, root / "tools") if public_probe else (root,)
        reads = (*workspace_reads, REPO_ROOT / "lci_bench", REPO_ROOT / "sandbox_store", REPO_ROOT / ".venv",
                 Path(sys.base_prefix), Path("/System/Library"), Path("/usr/lib"))
        uses_index = command in {"flow_tool", "check_package_closure"}
        if native_cli:
            native_runtime = root / TOOLCHAIN
            reads = (root / "tools/ts", native_runtime / NODE_BIN, Path("/System/Library"), Path("/usr/lib"))
            if native_action in {"flow", "evidence-table"}:
                reads += (root,)
            if native_action in {"db", "closure", "projection"}:
                reads += (root / "db",)
            if native_action in {"corpus", "closure"}:
                reads += (root / "corpus",)
            if native_action in {"closure", "projection"}:
                reads += (stage,)
            if native_action == "closure":
                reads += (root / "submission_manifest.json",)
            if native_action in {"flow", "closure"}:
                reads += (root / ".control/flow-guardrails.json", root / ".control/policy.json")
                uses_index = True
        if uses_index:
            reads += (index,)
        if state_index and command == "tiangong-lca":
            reads += (state_index,)
        policy = build_cli_seatbelt_profile(
            writable_roots=(temp, *((stage,) if command in {"flow_tool", "tiangong-lca"} or native_flow_write else ())),
            denied_paths=denied, restrict_reads=True, deny_network=True, allow_global_tmp_write=False,
            read_allowed_entries=(REPO_ROOT, root),
            read_allowed_roots=reads,
        )
        env = {
            "PATH": str(root / ".venv/bin") + ":/usr/bin:/bin", "HOME": str(temp), "TMPDIR": str(temp),
            "PYTHONPATH": os.pathsep.join((str(root), str(REPO_ROOT))), "PYTHONDONTWRITEBYTECODE": "1",
            "LCI_BENCH_WORKSPACE": str(root), "LCI_BENCH_OFFLINE_DB_DIR": str(root / "db"),
            SCIENCE_SANDBOX_ENV: str(root), "LC_ALL": "en_US.UTF-8",
            **({"LCI_BENCH_EF31_INDEX": str(index)} if uses_index else {}),
            **({"LCI_BENCH_BASELINE_INDEX": str(state_index)} if state_index and command == "tiangong-lca" else {}),
        }
        runtime = [str(root / TOOLCHAIN / NODE_BIN), "--no-warnings"] if native_cli else [sys.executable, "-B"]
        return subprocess.run([str(SANDBOX_EXEC), "-p", policy, *runtime, str(target), *args],
                              cwd=cwd, env=env, capture_output=True, text=True, timeout=100)


def _baseline_index(source: Path, destination: Path) -> Path | None:
    import sqlite3
    from contextlib import closing

    if not source.is_file():
        return None
    with closing(sqlite3.connect(destination.as_uri(), uri=True)) as conn:
        conn.execute("ATTACH DATABASE ? AS baseline", (source.as_uri() + "?mode=ro&immutable=1",))
        conn.execute("CREATE TABLE entities (key TEXT PRIMARY KEY, payload_sha256 TEXT) WITHOUT ROWID")
        conn.execute("INSERT INTO entities SELECT key, payload_sha256 FROM baseline.entities")
        conn.commit()
    return destination


@contextmanager
def scientific_queue(root: Path, *, control_dir: Path):
    import re
    import tempfile
    import threading

    from .paradigm_configs import tiangong_tools_enabled

    root = root.resolve()
    if not tiangong_tools_enabled(root):
        raise PermissionError("Science commands require the TianGong tools capability")
    with tempfile.TemporaryDirectory(prefix=".science-queue-", dir=root) as requests, \
            tempfile.TemporaryDirectory(prefix="lci-science-private-") as private:
        queue = Path(requests).resolve()
        private_path = Path(private).resolve()
        state_index = _baseline_index(control_dir / "db_before_snapshot/lci_store.sqlite", private_path / "baseline.sqlite")
        stop = threading.Event()

        def serve() -> None:
            seen = set()
            while not stop.is_set():
                for request in sorted(queue.glob("*.request")):
                    if request in seen or not re.fullmatch(r"[a-f0-9]{32}", request.stem):
                        continue
                    seen.add(request)
                    try:
                        if request.is_symlink() or request.stat().st_size > 256_000:
                            raise ValueError("Invalid science request")
                        content = json.loads(request.read_bytes())
                        args = content["args"]
                        if not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args):
                            raise ValueError("Expected command argument strings")
                        cwd = Path(content["cwd"])
                        if not cwd.is_absolute():
                            raise ValueError("Expected an absolute caller directory")
                        result = _run_science(root, cwd.resolve(strict=True), content["command"], args, state_index)
                        response = {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
                    except Exception as exc:
                        response = {"returncode": 1, "stdout": "", "stderr": str(exc)}
                    # Exclusive creation avoids following links placed in the queue by a client.
                    try:
                        with tempfile.NamedTemporaryFile(mode="w", dir=queue, prefix=".reply-", delete=False) as stream:
                            json.dump(response, stream)
                            incoming = Path(stream.name)
                        incoming.replace(request.with_suffix(".response"))
                    except OSError:
                        continue
                stop.wait(0.025)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield queue, private_path
        finally:
            stop.set()
            thread.join()
