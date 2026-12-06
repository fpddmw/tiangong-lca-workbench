"""Trusted Python child startup policy. Initialized before agent check code."""

import json
import os
import sys

_POLICY = os.environ.get("SCM_AUDIT_POLICY")
if _POLICY:
    try:
        policy = json.loads(_POLICY)
        reads = tuple(policy["read"])
        writes = tuple(policy["write"])
        denies = tuple(policy["deny"])
        htam = policy["htam"]
        realpath = os.path.realpath
        fsdecode = os.fsdecode
        abspath = os.path.abspath

        def within(path, roots):
            return any(path == root or path.startswith(root + os.sep) for root in roots)

        def scoped(value, write=False):
            if value is None and not write:
                value = "."
            if isinstance(value, int):
                # Python normally needs the stdio FDs and descriptors it opened under policy.
                return
            lexical = abspath(fsdecode(value))
            if lexical.startswith(htam + "/"):
                first = lexical[len(htam) + 1:].split("/")[0]
                if first.startswith((".env", ".secrets")):
                    raise PermissionError("Managed home data is outside the benchmark")
            if within(lexical, denies):
                raise PermissionError("Path outside benchmark capability: " + lexical)
            path = realpath(lexical)
            if path.startswith(htam + "/"):
                first = path[len(htam) + 1:].split("/")[0]
                if first.startswith((".env", ".secrets")):
                    raise PermissionError("Managed home data is outside the benchmark")
            if within(path, denies) or not within(path, writes if write else reads):
                raise PermissionError("Path outside benchmark capability: " + path)

        def audit(event, args):
            if event.startswith(("socket.", "ctypes.", "subprocess.", "os.exec", "os.spawn",
                                 "os.posix_spawn", "os.fork", "os.system", "os.kill", "pty.")):
                raise PermissionError("Capability disabled: " + event)
            if event == "open":
                path, mode, flags = args
                writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
                scoped(path, writing)
            elif event in ("os.listdir", "os.scandir", "os.chdir"):
                scoped(args[0])
            elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.utime", "os.truncate"):
                scoped(args[0], True)
            elif event in ("os.rename", "os.replace"):
                scoped(args[0], True)
                scoped(args[1], True)
            elif event in ("os.link", "os.symlink", "os.setxattr", "os.removexattr"):
                raise PermissionError("Link or extended attribute creation disabled")

        sys.addaudithook(audit)
        sys._scm_audit_active = True
    except BaseException:
        os._exit(91)
