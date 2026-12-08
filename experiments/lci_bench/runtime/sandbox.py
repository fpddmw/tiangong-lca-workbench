"""OS-level Seatbelt + Python audit-hook confinement for isolated stage execution."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Sequence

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
            REPO_ROOT / "experiments" / "dataset_inventory",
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
        EXPERIMENTS_DIR / "pilot_datasets",
        EXPERIMENTS_DIR / "set_b_specs",
        EXPERIMENTS_DIR / "dataset_inventory",
        EXPERIMENTS_DIR / "_shared_snapshots",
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
    pp_items = [str(EXPERIMENTS_DIR), *(str(p) for p in pythonpath_entries)]
    env["PYTHONPATH"] = ":".join(dict.fromkeys(p for p in pp_items if p))
    env.setdefault("LANG", "en_US.UTF-8")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    return env


def build_cli_seatbelt_profile(
    *,
    writable_roots: Sequence[Path],
    denied_paths: Sequence[Path],
    write_denied_paths: Sequence[Path] = (),
    deny_network: bool = False,
) -> str:
    """Build macOS sandbox-exec SBPL confining an external agent/reviewer CLI host."""
    write_allow = [
        "/tmp",
        "/private/tmp",
        *(str(Path(p).resolve()) for p in writable_roots),
    ]
    lines = [
        "(version 1)",
        "(allow default)",
    ]
    if deny_network:
        lines.append("(deny network*)")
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
    return "\n".join(lines) + "\n"


def run_cli_in_os_sandbox(
    cmd: Sequence[str] | str,
    *,
    cwd: Path,
    writable_roots: Sequence[Path],
    control_dir: Path | None = None,
    extra_denied: Sequence[Path] = (),
    write_denied_paths: Sequence[Path] = (),
    deny_network: bool = False,
    shell: bool = False,
    extra_env: Mapping[str, str] | None = None,
    pythonpath_entries: Sequence[Path | str] = (),
    input_text: str | None = None,
    timeout_seconds: int = 2400,
    allow_degraded: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Execute an external CLI command inside OS-level macOS Seatbelt confinement (fail-closed)."""
    cwd_path = Path(cwd).resolve()
    denied = default_protected_deny_paths(control_dir=control_dir, extra_denied=extra_denied)
    resolved_writes = tuple(Path(p).resolve() for p in writable_roots)
    for w in resolved_writes:
        if _inside(w, denied):
            raise ValueError(f"Writable root {w} intersects protected denied path")

    env = scrubbed_cli_env(extra_env=extra_env, pythonpath_entries=pythonpath_entries)
    if resolved_writes:
        tmp_dir = resolved_writes[0] / ".sandbox_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmp_dir)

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
        profile = build_cli_seatbelt_profile(
            writable_roots=resolved_writes,
            denied_paths=denied,
            write_denied_paths=write_denied_paths,
            deny_network=deny_network,
        )
        run_argv = [str(SANDBOX_EXEC), "-p", profile, *cmd_argv]
    else:
        run_argv = cmd_argv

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


__all__ = [
    "Sandbox",
    "build_cli_seatbelt_profile",
    "default_protected_deny_paths",
    "run_cli_in_os_sandbox",
    "scrubbed_cli_env",
]
