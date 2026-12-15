"""OS-level Seatbelt + Python audit-hook confinement for isolated stage execution."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import BIN_DIR, EXPERIMENTS_DIR, PACKAGE_DIR, REPO_ROOT

AUDIT_SITE_DIR = Path(__file__).resolve().parent / "audit_site"
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")

_PROBE_CODE = (
    "import sys, socket\n"
    "assert getattr(sys, '_lci_bench_audit_active', False)\n"
    "try:\n"
    "    socket.socket()\n"
    "except PermissionError:\n"
    "    print('LCI_BENCH_AUDIT_OK')\n"
    "else:\n"
    "    raise SystemExit('network audit hook missing')\n"
)


def _inside(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or root in path.parents for root in roots)


class Sandbox:
    """Confines stage workers & read-only reviewers via macOS Seatbelt + Python audit hook."""

    def __init__(
        self,
        stage_root: Path,
        writable_roots: tuple[Path, ...],
        check_dir: Path,
        *,
        extra_denied: tuple[Path, ...] = (),
        extra_reads: tuple[Path, ...] = (),
        force_python_only: bool = False,
        allow_fallback_to_python_audit: bool = False,
    ):
        self.stage_root = Path(stage_root).resolve()
        self.stage_root.mkdir(parents=True, exist_ok=True)
        self.writes = tuple(Path(p).resolve() for p in writable_roots)
        self.check_dir = Path(check_dir).resolve()
        self.check_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

        sibling_parent = REPO_ROOT.parent
        default_denied = (
            self.stage_root / "private_eval",
            REPO_ROOT / "datasets" / "inventory",
            REPO_ROOT / ".env",
            REPO_ROOT / ".secrets",
            sibling_parent / "htam",
            sibling_parent / "tiangong-lca-workbench",
            *extra_denied,
        )
        self.denied = tuple(dict.fromkeys(Path(p).resolve() for p in default_denied))
        if any(_inside(w, self.denied) for w in self.writes):
            raise ValueError("Writable root intersects denied protected location")

        system_paths = (
            "/System",
            "/usr",
            "/bin",
            "/sbin",
            "/Library/Developer/CommandLineTools",
            "/Library/Frameworks",
            "/dev/null",
            "/dev/urandom",
            "/private/etc",
        )
        self.reads = tuple(
            dict.fromkeys(
                Path(p).resolve()
                for p in (
                    *system_paths,
                    sys.prefix,
                    sys.base_prefix,
                    Path(sys.executable).resolve(),
                    AUDIT_SITE_DIR,
                    PACKAGE_DIR,
                    BIN_DIR,
                    self.stage_root,
                    self.check_dir,
                    *self.writes,
                    *extra_reads,
                )
            )
        )
        self.write_paths = tuple(dict.fromkeys((*self.writes, self.check_dir)))
        self.env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "en_US.UTF-8",
            "TMPDIR": str(self.check_dir),
            "PYTHONPATH": f"{AUDIT_SITE_DIR}:{REPO_ROOT}:{BIN_DIR}",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LCI_BENCH_AUDIT_POLICY": json.dumps(
                {
                    "read": list(map(str, self.reads)),
                    "write": list(map(str, self.write_paths)),
                    "deny": list(map(str, self.denied)),
                }
            ),
        }

        self.mode = "python-audit"
        self.degraded = bool(force_python_only)
        self.degradation_reason = "force_python_only=True" if force_python_only else ""
        if not force_python_only:
            seatbelt_reason = ""
            if sys.platform != "darwin":
                seatbelt_reason = f"Unsupported platform {sys.platform!r} for macOS sandbox-exec"
            elif not SANDBOX_EXEC.is_file():
                seatbelt_reason = f"Missing {SANDBOX_EXEC}"
            else:
                trial = self.run_python(["-c", _PROBE_CODE], use_seatbelt=True)
                if trial.returncode == 0 and "LCI_BENCH_AUDIT_OK" in trial.stdout:
                    self.mode = "seatbelt+python-audit"
                elif "sandbox_apply" in trial.stderr or "Operation not permitted" in trial.stderr:
                    seatbelt_reason = trial.stderr.strip() or "sandbox_apply not permitted"
                else:
                    raise RuntimeError(f"Seatbelt probe error: {trial.stderr.strip()}")
            if self.mode != "seatbelt+python-audit":
                if not allow_fallback_to_python_audit:
                    raise RuntimeError(
                        f"OS-level Seatbelt confinement required but unavailable: {seatbelt_reason}"
                    )
                self.degraded = True
                self.degradation_reason = seatbelt_reason

        if self.mode == "python-audit":
            trial = self.run_python(["-c", _PROBE_CODE], use_seatbelt=False)
            if trial.returncode != 0 or "LCI_BENCH_AUDIT_OK" not in trial.stdout:
                raise RuntimeError(f"Python audit hook probe failed: {trial.stderr.strip()}")

    def seatbelt_policy(self) -> str:
        def _rules(op: str, paths: tuple[Path, ...]) -> str:
            return f"({op} " + " ".join(f"(subpath {json.dumps(str(p))})" for p in sorted(set(paths))) + ")"

        return "\n".join(
            [
                "(version 1)",
                "(deny default)",
                '(import "system.sb")',
                "(allow process*)",
                "(allow sysctl-read)",
                "(deny network*)",
                "(allow file-read-metadata)",
                _rules("allow file-read*", self.reads),
                _rules("deny file-read*", self.denied),
                "(deny file-write*)",
                _rules("allow file-write*", self.write_paths),
            ]
        )

    def run_python(self, args: list[str], *, data: str | None = None, timeout: int = 30, use_seatbelt: bool | None = None):
        use_sb = (self.mode == "seatbelt+python-audit") if use_seatbelt is None else use_seatbelt
        argv = [sys.executable, *args]
        if use_sb:
            argv = [str(SANDBOX_EXEC), "-p", self.seatbelt_policy(), *argv]
        return subprocess.run(
            argv,
            cwd=self.stage_root,
            env=self.env,
            input=data,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )


_SAFE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
)
_SAFE_ENV_PREFIXES: tuple[str, ...] = (
    "ANTHROPIC_",
    "OPENAI_",
    "CLAUDE_",
    "CODEX_",
    "DSH_",
    "DEEPSEEK_",
    "DEVIN_",
    "GEMINI_",
    "GOOGLE_",
    "XDG_",
)


def default_protected_deny_paths(
    *,
    control_dir: Path | None = None,
    extra_denied: Sequence[Path] = (),
) -> tuple[Path, ...]:
    """Return sensitive benchmark/reference/secret paths denied to sandboxed CLI hosts."""
    sibling_parent = REPO_ROOT.parent
    raw: list[Path] = [
        EXPERIMENTS_DIR / "datasets" / "set_a",
        EXPERIMENTS_DIR / "datasets" / "set_b",
        EXPERIMENTS_DIR / "datasets" / "inventory",
        EXPERIMENTS_DIR / "datasets" / "_shared_snapshots",
        EXPERIMENTS_DIR / "docs",
        EXPERIMENTS_DIR / "scripts",
        EXPERIMENTS_DIR / "README.md",
        REPO_ROOT / "docs",
        REPO_ROOT / "domain",
        REPO_ROOT / "tests",
        REPO_ROOT / "pool_adapters",
        REPO_ROOT / "sandbox_store" / "delta_scanner.py",
        REPO_ROOT / "sandbox_store" / "__pycache__",
        REPO_ROOT / ".git",
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "README.md",
        REPO_ROOT / ".env",
        REPO_ROOT / ".secrets",
        REPO_ROOT / ".control",
        sibling_parent / "htam",
        sibling_parent / "tiangong-lca-workbench",
    ]
    if control_dir is not None:
        raw.append(Path(control_dir))
    raw.extend(Path(p) for p in extra_denied)
    return tuple(dict.fromkeys(Path(p).resolve() for p in raw))


def scrubbed_cli_env(
    *,
    extra_env: Mapping[str, str] | None = None,
    pythonpath_entries: Sequence[Path | str] = (),
) -> dict[str, str]:
    """Construct a minimal allowlisted environment without inheriting .env or unrelated tokens."""
    env: dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    for key, val in os.environ.items():
        if key.startswith(_SAFE_ENV_PREFIXES):
            env[key] = val
    venv_bin = EXPERIMENTS_DIR / ".venv" / "bin"
    base_path = env.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
    home_local_bin = str(Path.home() / ".local" / "bin")
    extra_tool_dirs = (
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin",
        "/Applications/Codex.app/Contents/Resources",
        "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin",
        str(Path.home() / "Applications" / "DeepSeek Harness.app" / "Contents" / "Resources" / "runtime" / "cli" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    )
    path_parts = [
        *( [str(venv_bin)] if venv_bin.is_dir() else [] ),
        home_local_bin,
        *(d for d in extra_tool_dirs if Path(d).is_dir()),
        base_path,
    ]
    env["PATH"] = ":".join(dict.fromkeys(p for p in path_parts if p))
    pp_items = [*(str(p) for p in pythonpath_entries), str(REPO_ROOT)]
    env["PYTHONPATH"] = ":".join(dict.fromkeys(p for p in pp_items if p))
    env.setdefault("LANG", "en_US.UTF-8")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    return env


def _validate_loopback_ports(ports: Sequence[int]) -> tuple[int, ...]:
    """Validate optional localhost TCP ports allowed under deny-network Seatbelt."""
    validated: list[int] = []
    for port in ports:
        if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError(f"Invalid loopback port {port!r}; expected integer in 1..65535.")
        validated.append(port)
    return tuple(sorted(set(validated)))


def build_cli_seatbelt_profile(
    *,
    writable_roots: Sequence[Path],
    denied_paths: Sequence[Path],
    write_denied_paths: Sequence[Path] = (),
    deny_network: bool = False,
    allow_loopback_ports: Sequence[int] = (),
    runs_root: Path | None = None,
    read_allowed_roots: Sequence[Path] = (),
    allow_global_tmp_write: bool = True,
    restrict_reads: bool = False,
    read_allowed_entries: Sequence[Path] = (),
    other_read_boundaries: Sequence[Path] = (),
) -> str:
    """Build macOS sandbox-exec SBPL confining an external agent/reviewer CLI host."""
    validated_loopback_ports = _validate_loopback_ports(allow_loopback_ports)
    write_allow = [
        *(("/tmp", "/private/tmp") if allow_global_tmp_write else ()),
        *(str(Path(p).resolve()) for p in writable_roots),
    ]
    lines = [
        "(version 1)",
        "(allow default)",
    ]
    if deny_network:
        lines.append("(deny network*)")
        for port in validated_loopback_ports:
            lines.append(f'(allow network-outbound (remote tcp "localhost:{port}"))')
    if restrict_reads:
        lines.append("(deny file-read*)")
        # macOS dyld opens the root directory while locating its shared cache.
        lines.append('(allow file-read-data (literal "/"))')
    if runs_root is not None:
        lines.append(f"(deny file-read* file-write* (subpath {json.dumps(str(Path(runs_root).resolve()))}))")
    for boundary in other_read_boundaries:
        lines.append(f"(deny file-read* file-write* (subpath {json.dumps(str(boundary.resolve()))}))")
    if restrict_reads or runs_root is not None or other_read_boundaries:
        ra_resolved = sorted({str(Path(p).resolve()) for p in (*read_allowed_roots, *writable_roots)})
        if ra_resolved:
            lines.append(
                "(allow file-read* "
                + " ".join(f"(subpath {json.dumps(p)})" for p in ra_resolved)
                + ")"
            )
    if read_allowed_entries:
        literals = " ".join(f"(literal {json.dumps(str(path.resolve()))})" for path in read_allowed_entries)
        lines.append(f"(allow file-read-data {literals})")
    lines.append("(deny file-write*)")
    lines.append(
        "(allow file-write* (literal \"/dev/null\") "
        + " ".join(f"(subpath {json.dumps(p)})" for p in sorted(set(write_allow)))
        + ")"
    )
    if write_denied_paths:
        wd_resolved = sorted({str(Path(p).resolve()) for p in write_denied_paths})
        lines.append(
            "(deny file-write* "
            + " ".join(f"(subpath {json.dumps(p)})" for p in wd_resolved)
            + ")"
        )
    if denied_paths:
        dn_resolved = sorted({str(Path(p).resolve()) for p in denied_paths})
        lines.append(
            "(deny file-read* file-write* "
            + " ".join(f"(subpath {json.dumps(p)})" for p in dn_resolved)
            + ")"
        )
    # Allow lstat()/metadata traversal along ancestor directories for SQLite while keeping content/readdir denied.
    lines.append("(allow file-read-metadata)")
    return "\n".join(lines) + "\n"


def _prepare_isolated_dsh_home() -> Path | None:
    """Create an isolated writable $DSH_HOME in /tmp so Seatbelt allows dsh state without touching workspace/."""
    src_dsh = Path.home() / ".dsh"
    if not src_dsh.is_dir():
        return None
    dsh_home = Path(tempfile.mkdtemp(prefix="lci_bench_dsh_", dir="/tmp"))
    for fn in (".credentials.yaml", ".anonymous-user-id"):
        src_f = src_dsh / fn
        dst_f = dsh_home / fn
        if src_f.exists() and not dst_f.exists() and not dst_f.is_symlink():
            os.symlink(src_f, dst_f)
    src_rt = src_dsh / "dsh-runtimes"
    dst_rt = dsh_home / "dsh-runtimes"
    if src_rt.exists() and not dst_rt.exists() and not dst_rt.is_symlink():
        os.symlink(src_rt, dst_rt)
    prof_src = src_dsh / "profiles" / "headless"
    prof_dst = dsh_home / "profiles" / "headless"
    if prof_src.is_dir() and not prof_dst.exists():
        prof_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(prof_src, prof_dst)
    for sub in ("sessions", "storages", "attachments"):
        (dsh_home / sub).mkdir(exist_ok=True)
    return dsh_home


def _prepare_isolated_codex_home() -> Path | None:
    """Create an isolated writable $CODEX_HOME in /tmp so Seatbelt allows codex state without leaking ~/.codex memory/skills."""
    src_raw = os.environ.get("CODEX_HOME", "").strip()
    src_codex = Path(src_raw).expanduser() if src_raw else (Path.home() / ".codex")
    if not src_codex.is_dir():
        return None
    codex_home = Path(tempfile.mkdtemp(prefix="lci_bench_codex_", dir="/tmp"))
    os.chmod(codex_home, 0o700)
    for fn in ("auth.json", "installation_id", "models_cache.json"):
        src_f = src_codex / fn
        dst_f = codex_home / fn
        if src_f.is_file() and not dst_f.exists():
            shutil.copy2(src_f, dst_f)
    return codex_home


def _prepare_isolated_devin_homes() -> tuple[Path, Path] | None:
    """Create isolated writable XDG_DATA_HOME and XDG_CONFIG_HOME in /tmp for devin Seatbelt state without leaking user history."""
    src_data = Path(os.environ.get("XDG_DATA_HOME", "").strip() or (Path.home() / ".local" / "share")).expanduser()
    src_cfg = Path(os.environ.get("XDG_CONFIG_HOME", "").strip() or (Path.home() / ".config")).expanduser()
    src_creds = src_data / "devin" / "credentials.toml"
    src_conf = src_cfg / "devin" / "config.json"
    if not src_creds.is_file() and not src_conf.is_file():
        return None
    data_home = Path(tempfile.mkdtemp(prefix="lci_bench_devin_data_", dir="/tmp"))
    cfg_home = Path(tempfile.mkdtemp(prefix="lci_bench_devin_cfg_", dir="/tmp"))
    os.chmod(data_home, 0o700)
    os.chmod(cfg_home, 0o700)
    if src_creds.is_file():
        (data_home / "devin").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_creds, data_home / "devin" / "credentials.toml")
    if src_conf.is_file():
        (cfg_home / "devin").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_conf, cfg_home / "devin" / "config.json")
    return data_home, cfg_home


def run_cli_in_os_sandbox(
    cmd: Sequence[str] | str,
    *,
    cwd: Path,
    writable_roots: Sequence[Path],
    control_dir: Path | None = None,
    extra_denied: Sequence[Path] = (),
    write_denied_paths: Sequence[Path] = (),
    deny_network: bool = False,
    allow_loopback_ports: Sequence[int] = (),
    shell: bool = False,
    extra_env: Mapping[str, str] | None = None,
    pythonpath_entries: Sequence[Path | str] = (),
    input_text: str | None = None,
    timeout_seconds: int = 2400,
    allow_degraded: bool = False,
    live_stdout_path: Path | None = None,
    live_stderr_path: Path | None = None,
    cancel_event: threading.Event | None = None,
    workspace_reads: Sequence[Path] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute an external CLI command inside OS-level macOS Seatbelt confinement (fail-closed)."""
    validated_loopback_ports = _validate_loopback_ports(allow_loopback_ports)
    cwd_path = Path(cwd).resolve()
    private_homes = tuple(Path.home() / name for name in (".ssh", ".aws", ".secrets", ".config", ".codex", ".dsh", ".devin"))
    denied = default_protected_deny_paths(control_dir=control_dir, extra_denied=(*extra_denied, *private_homes))
    resolved_writes = tuple(Path(p).resolve() for p in writable_roots)
    for w in resolved_writes:
        if _inside(w, denied):
            raise ValueError(f"Writable root {w} intersects protected denied path")

    env = scrubbed_cli_env(extra_env=extra_env, pythonpath_entries=pythonpath_entries)
    local_cli_dir = cwd_path / ".venv/bin"
    if (local_cli_dir / "python3").is_file():
        env["PATH"] = str(local_cli_dir) + os.pathsep + env["PATH"]
    isolated_dsh: Path | None = None
    isolated_codex: Path | None = None
    isolated_devin: tuple[Path, Path] | None = None
    if resolved_writes:
        tmp_dir = resolved_writes[0] / ".sandbox_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmp_dir)
        is_dsh = (extra_env or {}).get("LCI_BENCH_HARNESS") == "dsh" or (
            isinstance(cmd, str) and ("dsh " in cmd or "/dsh" in cmd)
        )
        if is_dsh and "DSH_HOME" not in (extra_env or {}):
            isolated_dsh = _prepare_isolated_dsh_home()
            if isolated_dsh is not None:
                env["DSH_HOME"] = str(isolated_dsh)

    cmd_str = cmd if isinstance(cmd, str) else " ".join(str(c) for c in cmd)
    is_codex = (extra_env or {}).get("LCI_BENCH_HARNESS") == "codex" or (
        "codex " in cmd_str or "/codex" in cmd_str
    )
    if is_codex and "CODEX_HOME" not in (extra_env or {}):
        isolated_codex = _prepare_isolated_codex_home()
        if isolated_codex is not None:
            env["CODEX_HOME"] = str(isolated_codex)
    is_devin = (extra_env or {}).get("LCI_BENCH_HARNESS") == "devin" or (
        "devin " in cmd_str or "/devin" in cmd_str
    )
    if is_devin and "XDG_DATA_HOME" not in (extra_env or {}) and "XDG_CONFIG_HOME" not in (extra_env or {}):
        isolated_devin = _prepare_isolated_devin_homes()
        if isolated_devin is not None:
            env["XDG_DATA_HOME"] = str(isolated_devin[0])
            env["XDG_CONFIG_HOME"] = str(isolated_devin[1])

    try:
        use_seatbelt = sys.platform == "darwin" and SANDBOX_EXEC.is_file()
        if not use_seatbelt and not allow_degraded:
            raise RuntimeError(
                f"OS-level Seatbelt confinement required for external CLI execution (platform={sys.platform!r})."
            )

        cmd_argv: list[str]
        if shell:
            cmd_argv = ["/bin/sh", "-c", str(cmd)]
        elif isinstance(cmd, str):
            cmd_argv = [cmd]
        else:
            cmd_argv = [str(c) for c in cmd]

        if use_seatbelt:
            runs_dir = (EXPERIMENTS_DIR / "runs").resolve()
            host_state = tuple(path for path in (isolated_dsh, isolated_codex, *(isolated_devin or ())) if path is not None)
            profile = build_cli_seatbelt_profile(
                writable_roots=(*resolved_writes, *host_state),
                denied_paths=denied,
                write_denied_paths=write_denied_paths,
                deny_network=deny_network,
                allow_loopback_ports=validated_loopback_ports,
                runs_root=runs_dir,
                other_read_boundaries=(cwd_path,) if workspace_reads is not None else (),
                allow_global_tmp_write=workspace_reads is None,
                read_allowed_roots=workspace_reads if workspace_reads is not None else (cwd_path,),
            )
            run_argv = [str(SANDBOX_EXEC), "-p", profile, *cmd_argv]
        else:
            run_argv = cmd_argv

        if live_stdout_path is None and live_stderr_path is None and cancel_event is None:
            return subprocess.run(
                run_argv,
                cwd=str(cwd_path),
                env=env,
                input=input_text,
                text=True,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )

        def _pump(pipe: Any, sink_path: Path | None, chunks: list[str]) -> None:
            if pipe is None:
                return
            fh = None
            try:
                if sink_path is not None:
                    sink_path.parent.mkdir(parents=True, exist_ok=True)
                    fh = sink_path.open("w", encoding="utf-8")
                for line in iter(pipe.readline, ""):
                    chunks.append(line)
                    if fh is not None:
                        fh.write(line)
                        fh.flush()
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass
                if fh is not None:
                    try:
                        fh.close()
                    except OSError:
                        pass

        out_chunks: list[str] = []
        err_chunks: list[str] = []
        proc = subprocess.Popen(
            run_argv,
            cwd=str(cwd_path),
            env=env,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        if input_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(input_text)
                proc.stdin.close()
            except OSError:
                pass
        t_out = threading.Thread(target=_pump, args=(proc.stdout, live_stdout_path, out_chunks), daemon=True)
        t_err = threading.Thread(target=_pump, args=(proc.stderr, live_stderr_path, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        deadline = time.monotonic() + timeout_seconds
        cancelled = False
        while True:
            try:
                remaining = deadline - time.monotonic()
                if cancel_event is not None:
                    cancelled = cancel_event.is_set()
                if not cancelled and remaining > 0:
                    rc = proc.wait(timeout=min(remaining, 0.2) if cancel_event is not None else remaining)
                    break
            except subprocess.TimeoutExpired:
                continue
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
            if cancelled:
                rc = 125
                err_chunks.append("\nCancelled after another card failed.")
                break
            raise subprocess.TimeoutExpired(
                run_argv, timeout_seconds, output="".join(out_chunks), stderr="".join(err_chunks)
            )
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        return subprocess.CompletedProcess(
            args=run_argv,
            returncode=rc,
            stdout="".join(out_chunks),
            stderr="".join(err_chunks),
        )
    finally:
        if isolated_dsh is not None:
            shutil.rmtree(isolated_dsh, ignore_errors=True)
        if isolated_codex is not None:
            shutil.rmtree(isolated_codex, ignore_errors=True)
        if isolated_devin is not None:
            shutil.rmtree(isolated_devin[0], ignore_errors=True)
            shutil.rmtree(isolated_devin[1], ignore_errors=True)


__all__ = [
    "Sandbox",
    "build_cli_seatbelt_profile",
    "default_protected_deny_paths",
    "run_cli_in_os_sandbox",
    "scrubbed_cli_env",
]
