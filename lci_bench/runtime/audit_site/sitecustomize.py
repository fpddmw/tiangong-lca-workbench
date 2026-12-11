"""Python audit-hook confinement loaded via PYTHONPATH before sandboxed child code runs."""

import json
import os
import sys

_POLICY = os.environ.get("LCI_BENCH_AUDIT_POLICY")
if _POLICY:
    try:
        policy = json.loads(_POLICY)
        reads = tuple(policy["read"])
        writes = tuple(policy["write"])
        denies = tuple(policy["deny"])
        realpath = os.path.realpath
        fsdecode = os.fsdecode
        abspath = os.path.abspath

        def _within(path, roots):
            return any(path == root or path.startswith(root + os.sep) for root in roots)

        def _check_path(value, write=False):
            if value is None and not write:
                value = "."
            if isinstance(value, int):
                return
            lexical = abspath(fsdecode(value))
            base = os.path.basename(lexical)
            if base.startswith((".env", ".secrets")) or base.endswith(".local.json"):
                raise PermissionError("Credentials and local config files are outside the benchmark")
            if _within(lexical, denies):
                raise PermissionError("Path outside benchmark capability: " + lexical)
            resolved = realpath(lexical)
            if _within(resolved, denies) or not _within(resolved, writes if write else reads):
                raise PermissionError("Path outside benchmark capability: " + resolved)

        def _audit(event, args):
            if event.startswith(
                (
                    "socket.",
                    "ctypes.",
                    "subprocess.",
                    "os.exec",
                    "os.spawn",
                    "os.posix_spawn",
                    "os.fork",
                    "os.system",
                    "os.kill",
                    "pty.",
                )
            ):
                raise PermissionError("Capability disabled inside sandbox: " + event)
            if event == "open":
                path, _mode, flags = args
                writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
                _check_path(path, writing)
            elif event in ("os.listdir", "os.scandir", "os.chdir"):
                _check_path(args[0])
            elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.utime", "os.truncate"):
                _check_path(args[0], True)
            elif event in ("os.rename", "os.replace"):
                _check_path(args[0], True)
                _check_path(args[1], True)
            elif event in ("os.link", "os.symlink", "os.setxattr", "os.removexattr"):
                raise PermissionError("Link or extended attribute mutation disabled")

        sys.addaudithook(_audit)
        sys._lci_bench_audit_active = True
    except BaseException:
        os._exit(91)
