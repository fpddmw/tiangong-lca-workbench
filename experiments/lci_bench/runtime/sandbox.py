"""OS-level Seatbelt + Python audit-hook confinement for isolated stage execution."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .. import BIN_DIR, PACKAGE_DIR, REPO_ROOT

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


__all__ = ["Sandbox"]
