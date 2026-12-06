"""Role-scoped execution for the offline CLI and quantitative Python checks."""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent
HTAM = Path("/Users/a17919/Documents/ChatGPT/htam")
STARTUP = PKG / "audit_runtime"
EXEC = Path("/usr/bin/sandbox-exec")
TRUSTED_CLI = PKG / "offline_lca_cli.py"
PROBE = """import sys, socket
assert getattr(sys, '_scm_audit_active', False)
try:
    socket.socket()
except PermissionError:
    print('SCM_AUDIT_OK')
else:
    raise SystemExit('network audit missing')
"""
CHECK = """import json, math, statistics, sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
assert getattr(sys, '_scm_audit_active', False)
packet = json.loads(Path(sys.argv[1]).read_bytes())
safe = dict(abs=abs, all=all, any=any, bool=bool, dict=dict, enumerate=enumerate, float=float,
            int=int, len=len, list=list, max=max, min=min, print=print, range=range, round=round,
            set=set, sorted=sorted, str=str, sum=sum, tuple=tuple, zip=zip)
scope = dict(__builtins__=safe, packet=packet, Fraction=Fraction, Decimal=Decimal,
             sqrt=math.sqrt, log10=math.log10, isclose=math.isclose, mean=statistics.mean)
exec(compile(sys.argv[2], '<review check>', 'exec'), scope)
"""
BLOCKED_AST = (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Global, ast.Nonlocal, ast.Delete)
BLOCKED_ATTRS = {"mro", "format", "format_map"}


def inside(path, roots):
    return any(path == root or root in path.parents for root in roots)


class Sandbox:
    def __init__(self, public, workspace, writable_roots, check_dir, *, extra_reads=(), force_python=False):
        self.public = Path(public).resolve()
        self.workspace = Path(workspace).resolve()
        self.check_dir = Path(check_dir).resolve()
        self.writes = tuple(Path(p).resolve() for p in writable_roots)
        configured_vault = self.public.parent / "private_eval"
        self.denied = tuple(p.resolve() for p in (
            configured_vault, ROOT / "work_views/private_eval", ROOT / "capsule_v1", ROOT / "frozen_inputs",
            ROOT / "build_scm_capsule.py", ROOT / "evaluate_capsule.py", ROOT / "out", HTAM,
            ROOT.parent / "paper-phase1", ROOT.parent / "paper-phase2-prep", ROOT.parent / "paper-week1-pilot"))
        protected = self.denied + (self.public,)
        if any(inside(p, protected) or any(p in q.parents for q in protected)
               for p in (self.workspace, self.check_dir, *self.writes)):
            raise ValueError("Workspace capability intersects a protected location")
        if any(not inside(p, (self.workspace,)) for p in self.writes):
            raise ValueError("Write roots must be scoped to the assigned workspace")
        self.write_paths = (*self.writes, self.check_dir)
        self.check_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        system = ("/System", "/usr", "/bin", "/sbin", "/Library/Developer/CommandLineTools",
                  "/Library/Frameworks", "/dev/null", "/dev/urandom", "/private/etc")
        self.reads = tuple(dict.fromkeys(Path(p).resolve() for p in (
            *system, sys.prefix, sys.base_prefix, Path(sys.executable).resolve(), STARTUP, TRUSTED_CLI,
            self.public, self.workspace, self.check_dir, *extra_reads)))
        self.env = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "TMPDIR": str(self.check_dir),
                    "PYTHONPATH": str(STARTUP), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                    "SCM_AUDIT_POLICY": json.dumps({"read": list(map(str, self.reads)),
                        "write": list(map(str, self.write_paths)), "deny": list(map(str, self.denied)), "htam": str(HTAM)})}
        self.mode = "python-audit"
        if not force_python and sys.platform == "darwin" and EXEC.is_file():
            trial = self._run([str(EXEC), "-p", self.policy(), sys.executable, "-c", PROBE])
            if trial.returncode == 0 and "SCM_AUDIT_OK" in trial.stdout:
                self.mode = "seatbelt+python-audit"
            elif "sandbox_apply" not in trial.stderr and "Operation not permitted" not in trial.stderr:
                raise RuntimeError(f"Seatbelt or Python startup failed: {trial.stderr.strip()}")
        if self.mode == "python-audit":
            trial = self._run([sys.executable, "-c", PROBE])
            if trial.returncode != 0 or "SCM_AUDIT_OK" not in trial.stdout:
                raise RuntimeError(f"Python audit startup failed: {trial.stderr.strip()}")

    def policy(self):
        def rules(operation, paths):
            return "(" + operation + " " + " ".join(
                f"(subpath {json.dumps(str(path))})" for path in sorted(set(paths))) + ")"
        return "\n".join(["(version 1)", "(deny default)", '(import "system.sb")', "(allow process*)",
                          "(allow sysctl-read)", "(deny network*)", "(allow file-read-metadata)",
                          rules("allow file-read*", self.reads), rules("deny file-read*", self.denied),
                          "(deny file-write*)", rules("allow file-write*", self.write_paths)])

    def _run(self, argv, data=None, timeout=20):
        return subprocess.run(argv, cwd=self.workspace, env=self.env, input=data, text=True,
                              capture_output=True, timeout=timeout, check=False)

    def python(self, args, *, data=None, timeout=20):
        entry = [sys.executable, *args]
        if self.mode == "seatbelt+python-audit":
            entry = [str(EXEC), "-p", self.policy(), *entry]
        return self._run(entry, data, timeout)

    def cli(self, command, args=(), data=None):
        raw = self.python([str(TRUSTED_CLI), "--public-dir", str(self.public),
                           "--workspace", str(self.workspace), *(["--read-only"] if not self.writes else []),
                           command, *args], data=data)
        if raw.returncode != 0:
            raise RuntimeError(raw.stderr.strip())
        return json.loads(raw.stdout)

    def local_check(self, packet, source):
        if len(source) > 12000:
            raise ValueError("Reviewer script exceeds the check size limit")
        parsed = ast.parse(source)
        for node in ast.walk(parsed):
            if (isinstance(node, BLOCKED_AST) or
                isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in BLOCKED_ATTRS) or
                isinstance(node, ast.Name) and node.id.startswith("_")):
                raise ValueError("Check script must use only supplied quantitative capabilities")
        return self.python(["-c", CHECK, str(packet), source], timeout=8)
