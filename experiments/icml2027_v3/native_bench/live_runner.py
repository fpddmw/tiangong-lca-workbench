"""Run admitted native SCM benchmark sessions from kernel-isolated public workspaces."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "native_bench"

from .assembly_precheck import load
from .control_state import opt_nonneg_float
from .export_public_view import verify
from .host_drivers import JsonRpc, usage, devin_command, confirm_devin_model
from .offline_lca_cli import atomically, empty, evidence_ids, mode_errors, shared_provider_ids, validate
from .review_bridge import canonical, delta, immutable, project, sha, strip_cot
from .run_matrix import CONFIGS as BASE_CONFIGS, Config
from .sandbox_guard import HTAM, ROOT

CONFIGS = {
    **BASE_CONFIGS,
    "B2_Single_Devin": Config("Devin"),
    "P4_Devin_Cross": replace(BASE_CONFIGS["P4_Strong"], worker="Devin"),
    "B3_Free_MAS_Strong": Config("Codex", "Codex", "Codex"),
    "A1_Strong_NoSingleWriter": replace(BASE_CONFIGS["P4_Strong"], single_writer=False),
    "A2_Strong_NoProgrammaticL1": replace(BASE_CONFIGS["P4_Strong"], cot_strip_and_python_gate=False),
    "A3_Strong_NoILineAssembly": replace(BASE_CONFIGS["P4_Strong"], iline_assembly=False),
    "A4_Strong_NoHorizonGate": replace(BASE_CONFIGS["P4_Strong"], horizon_gate=False),
    "B1_Single_Weak_high": BASE_CONFIGS["B1_Single_Weak"],
    "B3_Free_MAS_Hetero_high": BASE_CONFIGS["B3_Free_MAS_Hetero"],
    "P4_Hetero_v11": BASE_CONFIGS["P4_Hetero"],
    "P4_Weak_v11": BASE_CONFIGS["P4_Weak"],
}

STAGE_ROOT = Path("/private/tmp/scm_live_runs")
DRY_STAGE_ROOT = ROOT / "out/dry_runs"
SEATBELT = Path("/usr/bin/sandbox-exec")
BRAIN = ROOT.parents[1]
PKG = Path(__file__).resolve().parent
DSH = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
CODEX = ("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
         "/Applications/Codex.app/Contents/Resources/codex")
WORKBENCH = HTAM.parent / "tiangong-lca-workbench"
DEVIN = Path.home() / ".local/bin/devin"
MODELS = {"Devin": "swe-2-high", "Codex": "gpt-6.2-sol", "DSH": "deepseek-v41-1M"}
DEFAULT_CONFIGS = ("P1_MapOnly", "B1_Single_Weak", "B2_Single_Strong", "B3_Free_MAS_Hetero", "P4_Weak", "P4_Hetero")
PRICES = {
    "gpt-6.2-sol": {"input": 2.50, "cached_input": .25, "output": 10.00},
    "deepseek-v41-1M": {"input": .27, "cached_input": .07, "output": 1.10},
}
RAW_METER = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens", "total_tokens")


def external_dsh_count():
    listing = subprocess.check_output(["/bin/ps","-efww"], text=True)
    commands = [line.split(None,7)[-1] for line in listing.splitlines()[1:]]
    host = re.compile(r"^(?:/[^\n]*?/dsh |/Applications/DeepSeek Harness\.app/[^\n]+?dsh-desktop-host/lib/cli\.js )")
    patch = re.compile(r"(?:^|\s)--patch[ =]+[^\s]*/htam-dsh-patch-[^\s]+")
    return sum(bool(host.match(cmd) and patch.search(cmd) and "--profile headless" in cmd)
               for cmd in commands)


def dsh_patch(effort="high"):
    return [
        {"id": "agent-default-model", "config": {"provider": "tiangong-cluster", "model": MODELS["DSH"], "reasoningEffort": effort}},
        {"id": "session-title-llm", "disabled": True},
        {"id": "tool-bash", "config": {"enableRunInBackground": False}},
        {"id": "tool-subagent", "disabled": True},
        {"id": "tool-subagent-fork", "disabled": True},
        {"id": "tool-subagent-control", "disabled": True},
        {"id": "tool-agent-team", "disabled": True},
        {"id": "tool-workflow", "disabled": True},
        {"id": "tool-web", "disabled": True},
        {"id": "tool-todo", "disabled": True},
        {"id": "tool-goal", "disabled": True},
        {"id": "tool-skill", "disabled": True},
    ]


PATCH = dsh_patch("high")
ID = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
REVIEW_PATTERN = {"disposition": "adopt or return", "findings": ["short actionable finding"],
                  "repairs": [{"worker": "demand group or shared", "finding": "specific change"}]}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def utc_id(prefix):
    return f"{prefix}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}-{os.getpid()}"


def write_text(path, text):
    tmp = path.with_name(f".{path.name}.{os.getpid()}.new")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def short_text(path, base, limit=16000):
    if not path.resolve().is_relative_to(base) or not path.is_file() or path.is_symlink():
        return ""
    with path.open("rb") as f:
        return f.read(limit).decode("utf-8", errors="replace")


_DIR_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def _lexical_absolute(path):
    path = Path(path)
    if ".." in path.parts:
        raise PermissionError(f"Unsafe staged artifact path: {path}")
    path = path.absolute()
    # macOS exposes these system directories through fixed aliases, including TMPDIR.
    if sys.platform == "darwin" and len(path.parts) > 1 and path.parts[1] in {"tmp", "var"}:
        return Path("/private").joinpath(*path.parts[1:])
    return path


def _directory_id(fd):
    st = os.fstat(fd)
    return st.st_dev, st.st_ino


@contextmanager
def _open_directory(anchor, parts, *, dir_fd=None, pinned=False):
    fd = os.open(anchor, _DIR_OPEN_FLAGS, dir_fd=dir_fd)
    try:
        for part in parts:
            try:
                child = os.open(part, _DIR_OPEN_FLAGS, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR) or (pinned and exc.errno == errno.ENOENT):
                    raise PermissionError(f"Unsafe staged artifact directory: {part}") from exc
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _open_confined_regular_fd(path, base, *, dir_fd=None, pinned_dir_id=None, supervisor_root=None):
    target = _lexical_absolute(path)
    root = _lexical_absolute(base)
    try:
        rel = target.relative_to(root)
        if supervisor_root is not None:
            root.relative_to(_lexical_absolute(supervisor_root))
    except ValueError as exc:
        raise PermissionError(f"Staged artifact outside its root: {path}") from exc
    if not rel.parts:
        raise PermissionError(f"Staged artifact must be below its root: {path}")
    if pinned_dir_id is not None and dir_fd is None:
        raise PermissionError(f"Closed staged artifact root: {base}")
    fd = None
    try:
        with _open_directory(root.anchor, root.parts[1:], pinned=dir_fd is not None) as current_root:
            root_id = _directory_id(current_root)
            if dir_fd is not None and root_id != _directory_id(dir_fd):
                raise PermissionError(f"Redirected staged artifact root: {base}")
            if pinned_dir_id is not None and root_id != pinned_dir_id:
                raise PermissionError(f"Invalid staged artifact root descriptor: {base}")
            with _open_directory(".", rel.parts[:-1], dir_fd=current_root) as parent_fd:
                fd = os.open(rel.name, _FILE_OPEN_FLAGS, dir_fd=parent_fd)
                entry = os.stat(rel.name, dir_fd=parent_fd, follow_symlinks=False)
                require(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1
                        and (entry.st_dev, entry.st_ino) == _directory_id(fd),
                        f"Unsafe staged artifact: {target.name}")
        return fd
    except BaseException:
        if fd is not None:
            os.close(fd)
        raise


def read_staged_bytes(path, base, limit=8_000_000, **root_options):
    fd = _open_confined_regular_fd(path, base, **root_options)
    try:
        require(os.fstat(fd).st_size <= limit, f"Staged artifact too large: {Path(path).name}")
        data = bytearray()
        while len(data) <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - len(data)))
            if not chunk:
                return bytes(data)
            data.extend(chunk)
        raise ValueError(f"Staged artifact too large: {Path(path).name}")
    finally:
        os.close(fd)


def staged_json(path, base, limit=8_000_000, **root_options):
    return json.loads(read_staged_bytes(path, base, limit, **root_options).decode("utf-8"))


def role_staged_bytes(role, path, limit=8_000_000, *, output=False):
    attr = "out" if output else "cwd"
    cwd_pin = getattr(role, "_pinned_cwd_id", None)
    if output and cwd_pin is not None:
        try:
            cwd_stat = os.lstat(role.cwd)
        except FileNotFoundError as exc:
            raise PermissionError(f"Missing role directory: {role.cwd}") from exc
        if not stat.S_ISDIR(cwd_stat.st_mode) or (cwd_stat.st_dev, cwd_stat.st_ino) != cwd_pin:
            raise PermissionError(f"Redirected role directory: {role.cwd}")
    return read_staged_bytes(
        path, getattr(role, attr), limit,
        dir_fd=getattr(role, f"_pinned_{attr}_fd", None),
        pinned_dir_id=getattr(role, f"_pinned_{attr}_id", None),
        supervisor_root=getattr(getattr(role, "stage", None), "path", None),
    )


def role_staged_json(role, path, *, output=False):
    return json.loads(role_staged_bytes(role, path, output=output).decode("utf-8"))


def platform_env(tmp, host=None):
    allowed = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL",
               "TMPDIR", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS", "XPC_SERVICE_NAME")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    # Use the same interpreter for role-authored checks and the trusted evaluator.
    # Apple's /usr/bin/python3 dispatches through the machine-wide selected Xcode.
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env.setdefault("LANG", "en_US.UTF-8")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if host is None:
        env["TMPDIR"] = str(tmp)
    else:
        env.setdefault("TMPDIR", "/private/tmp")
    if host == "DSH":
        env.update(ELECTRON_RUN_AS_NODE="1", DSH_HOME=str(Path.home() / ".dsh"))
    return env


def rules(operation, paths, kind="subpath"):
    return f"({operation} " + " ".join(f"({kind} {json.dumps(str(p))})" for p in paths) + ")"


def seatbelt_policy(stage, role, check_only=False):
    """OS boundary for both host processes and every descendant they execute."""
    shared_reads = (stage.public, stage.bin, stage.contracts, role.cwd, role.tmp)
    scopes = (STAGE_ROOT, DRY_STAGE_ROOT)
    ancestors = tuple(dict.fromkeys((*scopes, stage.path.parent, stage.path)))
    writes = (role.writable, role.tmp)
    host_caches = () if check_only else (Path.home() / ".dsh", Path.home() / ".codex", "/private/var/folders")
    return "\n".join([
        "(version 1)", "(allow default)",
        rules("deny file-read*", (*scopes, HTAM, WORKBENCH, BRAIN)),
        rules("allow file-read*", ancestors, kind="literal"),
        rules("allow file-read*", shared_reads),
        "(deny file-write*)",
        rules("allow file-write*", (*writes, *host_caches)),
        rules("allow file-write*", ("/dev/null",), kind="literal"),
        rules("deny file-write*", (HTAM, WORKBENCH, stage.public, stage.bin, stage.contracts, role.cwd / "in")),
        *(["(deny network*)"] if check_only else []),
    ])


def wrapped(stage, role, args, check_only=False):
    require(SEATBELT.is_file(), "macOS sandbox-exec is required for live roles")
    return [str(SEATBELT), "-p", seatbelt_policy(stage, role, check_only), *map(str, args)]


def run_child(argv, *, cwd, env, timeout, prompt=None):
    """Terminate the whole invocation on timeout, including shell descendants."""
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(prompt, timeout=timeout)
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise


class Stage:
    def __init__(self, suite, name, public, *, reuse=False, prior_telemetry=None, dsh_effort="high"):
        self.path = suite / name
        self.dsh_effort = dsh_effort
        self.dsh_admissions = list((prior_telemetry or {}).get("dsh_admissions", ()))
        self.polite_dsh = True
        self.path.mkdir(mode=0o700, exist_ok=reuse)
        self.public = self.path / "public_task"
        self.bin = self.path / "bin"
        self.contracts = self.path / "contracts"
        self.contracts.mkdir(exist_ok=reuse)
        self.bin.mkdir(exist_ok=reuse)
        if not (reuse and self.public.exists()):
            shutil.copytree(public, self.public)
        for name in ("offline_lca_cli.py", "assembly_precheck.py", "run_local_check.py"):
            shutil.copyfile(PKG / name, self.bin / name)
        self.patch = self.bin / "dsh_patch.json"
        atomically(self.patch, dsh_patch(dsh_effort))
        self.devin_config = self.bin / "devin-config.json"
        model = MODELS["Devin"]
        atomically(self.devin_config, {"agent":{"model":model, "subagent_model":model},
            "auto_update":False, "subagents_enabled":False, "permission_mode":"normal",
            "permissions":{"deny":["run_subagent","read_subagent","fetch"],"allow":[],"ask":[]},
            "read_config_from":{k:False for k in ("agents_standard","cursor","windsurf","claude","copilot","codex","kiro","opencode","zed")}})
        self.roles = {}
        self.prior_telemetry = prior_telemetry or {}
        self.prior_sessions = {s["role"]: s for s in self.prior_telemetry.get("sessions", [])
                               if isinstance(s, dict) and isinstance(s.get("role"), str)}
        self.spec = load(self.public / "task_spec.json")
        self.spec.setdefault("M_shared", load(public / "task_spec.json").get("M_shared", {}))
        source_names = self.spec.get("demand_groups", self.spec["f_star"])
        prefixes = [key.split("_", 1)[0] for key in source_names]
        self.groups = {
            short if re.fullmatch(r"D[0-9]+", short) and prefixes.count(short) == 1 else group: group
            for short, group in zip(prefixes, source_names)
        }
        require(set(self.groups.values()) == set(self.spec["f_star"]) and bool(self.groups),
                "Demand groups must enumerate the public functional demands")
        require(all(ID.fullmatch(name) and name.lower() != "shared" for name in self.groups), "Unsafe demand group key")
        require(len({name.lower() for name in self.groups}) == len(self.groups), "Duplicate demand workspace name")
        self.catalog = evidence_ids(self.public)
        self.database = load(self.public / "d0_public/processes.json")
        self.workspace = self.path / "trusted"
        self.workspace.mkdir(mode=0o700, exist_ok=reuse)

    def role(self, name, host, reviewer=False, **options):
        require(name not in self.roles, f"Role already opened: {name}")
        item = Role(self, name, host, reviewer, **options)
        self.roles[name] = item
        return item


class Role:
    def __init__(self, stage, name, host, reviewer, *, timeout=900, codex_bin=None, dsh_bin=None):
        self.stage, self.name, self.host, self.reviewer = stage, name, host, reviewer
        require(ID.fullmatch(name) and name not in {".", ".."}, f"Invalid role name: {name}")
        self.cwd = stage.path / name
        self.out, self.inbox, self.tmp = (self.cwd / key for key in ("out", "in", "tmp"))
        self._pinned_cwd_fd = self._pinned_out_fd = None
        try:
            parent = _lexical_absolute(stage.path)
            with _open_directory(parent.anchor, parent.parts[1:]) as stage_fd:
                self._pinned_cwd_fd = self._open_role_directory(stage_fd, name)
            self._pinned_cwd_id = _directory_id(self._pinned_cwd_fd)
            self._pinned_out_fd = self._open_role_directory(self._pinned_cwd_fd, "out")
            self._pinned_out_id = _directory_id(self._pinned_out_fd)
            for name_in_cwd in ("in", "tmp"):
                os.close(self._open_role_directory(self._pinned_cwd_fd, name_in_cwd))

            self.writable = self.out if reviewer else self.cwd
            self.timeout, self.codex_bin, self.dsh_bin = timeout, codex_bin, dsh_bin
            self.id, self.rpc = None, None
            self.devin_prompts = 0
            self.turns = []
            prior = stage.prior_sessions.get(name)
            if prior:
                self.turns = list(prior.get("turns", []))
                if host == "DSH" and prior.get("session_id") and self.turns and all(t.get("status") == "completed" for t in self.turns):
                    self.id = prior["session_id"]
            self.last_text = ""
            write_text(stage.workspace / f"{name}.sb", seatbelt_policy(stage, self))
        except BaseException:
            self._close_pinned_fds()
            raise

    @staticmethod
    def _open_role_directory(parent_fd, name):
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        return os.open(name, _DIR_OPEN_FLAGS, dir_fd=parent_fd)

    def argv(self):
        if self.host == "Devin":
            return devin_command(DEVIN, MODELS["Devin"], self.stage.devin_config)
        if self.host == "DSH":
            return [self.dsh_bin or DSH, "--profile", "headless", "--patch", str(self.stage.patch), "--json",
                    "--permission-mode", "danger-full-access", "--approval-policy", "never",
                    *(["--session-id", self.id] if self.id else []), "-"]
        return [self.codex_bin or next((p for p in CODEX if Path(p).is_file()), CODEX[0]),
                "app-server", "--stdio", "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0"]

    def turn(self, prompt):
        raw, observed = {}, False
        text, status = "", "failed"
        recorded_sid = self.id
        try:
            self._partial_raw, self._partial_obs, self._partial_sid = {}, False, self.id
            text, raw, observed = {"DSH": self._dsh, "Codex": self._codex, "Devin": self._devin}[self.host](prompt)
            recorded_sid = self.id
            self.last_text, status = text, "completed"
            return text
        except BaseException:
            if self._partial_obs:
                raw, observed = self._partial_raw, True
            if self._partial_sid:
                recorded_sid = self._partial_sid
            raise
        finally:
            self.turns.append({"turn": len(self.turns) + 1, "session_id": recorded_sid, "status": status,
                               "usage_observed": observed, "tokens": raw})

    def _dsh_once(self, prompt, deadline, idle_limit=1200):
        if self.stage.polite_dsh:
            headless = external_dsh_count()
            self.stage.dsh_admissions.append({
                "at": datetime.now(timezone.utc).isoformat(), "role": self.name,
                "external_headless": headless, "admitted": headless < 2,
            })
            if headless >= 2:
                raise RuntimeError("DSH external capacity saturated")
            idle_limit = 900
        import select
        import time

        argv = wrapped(self.stage, self, self.argv())
        proc = subprocess.Popen(argv, cwd=self.cwd, env=platform_env(self.tmp, self.host),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=False, bufsize=0, start_new_session=True)
        events = []
        try:
            prompt_bytes = memoryview(prompt.encode("utf-8"))
            write_offset = 0
            in_fd = proc.stdin.fileno()
            if not prompt_bytes:
                proc.stdin.close()
                in_fd = None
            out_fd = proc.stdout.fileno()
            err_fd = proc.stderr.fileno()
            for fd in (in_fd, out_fd, err_fd):
                if fd is not None:
                    os.set_blocking(fd, False)
            line_buf = bytearray()

            def consume_line(raw_line):
                line = raw_line.decode("utf-8", errors="replace")
                if line.lstrip().startswith("{"):
                    event = json.loads(line)
                    events.append(event)
                    if event.get("type") == "session" and isinstance(event.get("sessionId"), str) and not self.id:
                        self.id = event["sessionId"]
                        self._partial_sid = self.id

            def remaining():
                seconds = deadline - time.monotonic()
                if seconds <= 0:
                    raise subprocess.TimeoutExpired(argv, self.timeout)
                return seconds

            while in_fd is not None or out_fd is not None or err_fd is not None:
                readers = [fd for fd in (out_fd, err_fd) if fd is not None]
                writers = [in_fd] if in_fd is not None else []
                rready, wready, _ = select.select(readers, writers, [], min(idle_limit, remaining()))
                remaining()
                if not rready and not wready:
                    raise TimeoutError("DSH step stream idle")

                if in_fd in wready:
                    try:
                        write_offset += os.write(in_fd, prompt_bytes[write_offset : write_offset + 65536])
                    except BlockingIOError:
                        pass
                    except OSError as exc:
                        if exc.errno != errno.EPIPE:
                            raise
                        # An early exit can close stdin while stdout still carries final events.
                        proc.stdin.close()
                        in_fd = None
                    if in_fd is not None and write_offset == len(prompt_bytes):
                        proc.stdin.close()
                        in_fd = None

                for fd in rready:
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        continue
                    if fd == err_fd:
                        if not chunk:
                            err_fd = None
                    elif not chunk:
                        out_fd = None
                        if line_buf:
                            consume_line(line_buf)
                    else:
                        lines = chunk.split(b"\n")
                        line_buf.extend(lines[0])
                        if len(lines) > 1:
                            consume_line(line_buf)
                            for line in lines[1:-1]:
                                consume_line(line)
                            line_buf = bytearray(lines[-1])

            proc.wait(timeout=remaining())
            return events, proc.returncode
        except BaseException as exc:
            exc.partial_events = events
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()

    def _dsh(self, prompt):
        import time
        deadline = time.monotonic() + self.timeout
        accum = dict.fromkeys(RAW_METER, 0)
        any_obs = False
        cur_prompt = prompt
        def absorb(evts):
            nonlocal any_obs
            steps = {(e.get("turn"), e.get("step", i)): native_count(e["usage"])
                     for i, e in enumerate(evts) if e.get("type") == "status" and e.get("phase") == "step_end"
                     and isinstance(e.get("usage"), dict)}
            for v in steps.values():
                any_obs = True
                for k in RAW_METER:
                    accum[k] += v[k]
            self._partial_raw, self._partial_obs = dict(accum), any_obs

        def is_transport_fault(evts):
            finals = [e for e in evts if e.get("type") == "final"]
            if not finals:
                return False
            reason = finals[-1].get("reason") or {}
            err = reason.get("error") if isinstance(reason, dict) else None
            code = (err.get("code") or "") if isinstance(err, dict) else ""
            msg = (err.get("message") or "") if isinstance(err, dict) else ""
            return (bool(re.search(r"\b5\d{2}\b", str(code)+" "+str(msg))) or code in ("TRANSPORT", "TIMEOUT", "LLM_STREAM_IDLE_TIMEOUT", "RATE_LIMIT", "PI_AI_ERROR")
                    or "Connection error" in msg or "malformed server-sent event" in msg)

        transport_waits = () if self.stage.polite_dsh else (60, 120, 180, 300, 300, 300)
        t_idx, idle_tries = 0, 0
        while True:
            events = []
            try:
                events, rc = self._dsh_once(cur_prompt, deadline)
                if self.stage.polite_dsh and is_transport_fault(events):
                    absorb(events)
                    raise RuntimeError("DSH transport contention or provider rate limit")
                if rc != 0 and is_transport_fault(events) and t_idx < len(transport_waits):
                    absorb(events)
                    self._partial_sid = self._partial_sid or self.id
                    self.id = self._partial_sid
                    wait_s = transport_waits[t_idx]
                    t_idx += 1
                    time.sleep(wait_s)
                    deadline += wait_s
                    cur_prompt = "Resume the current task with the existing workspace and finish the requested work. " + prompt
                    continue
                sid, text, raw, observed = dsh_result(events, self.id, self.cwd, rc)
                self.id = sid
                self._partial_sid = sid
                for k in RAW_METER:
                    accum[k] += raw[k]
                return text, accum, (any_obs or observed)
            except subprocess.TimeoutExpired as exc:
                absorb(getattr(exc, "partial_events", []))
                self._partial_sid = self._partial_sid or self.id
                self.id = self._partial_sid or self.id
                raise
            except TimeoutError as exc:
                absorb(getattr(exc, "partial_events", []))
                self._partial_sid = self._partial_sid or self.id
                idle_tries += 1
                self.id = self._partial_sid
                if self.stage.polite_dsh or idle_tries >= 3 or time.monotonic() >= deadline:
                    raise
                cur_prompt = "Resume the current task with the existing workspace and finish the requested work. " + prompt

    def start_devin(self):
        env = platform_env(self.tmp)
        env.update(XDG_DATA_HOME=str(self.tmp / "data"), XDG_CACHE_HOME=str(self.tmp / "cache"),
                   XDG_STATE_HOME=str(self.tmp / "state"), XDG_CONFIG_HOME=str(self.tmp / "config"),
                   DEVIN_MODEL=MODELS["Devin"], DEVIN_REFUSAL_FALLBACK="")
        data = self.tmp / "data/devin"
        data.mkdir(parents=True, exist_ok=True)
        credential = Path.home() / ".local/share/devin/credentials.toml"
        if credential.is_file() and not (data / credential.name).exists():
            (data / credential.name).symlink_to(credential)
        def permission(raw):
            params = raw.get("params", {})
            if raw["method"] == "session/request_permission" and self.id and params.get("sessionId")==self.id:
                option = next((o for o in params.get("options",[]) if o.get("kind")=="allow_once"), None)
                return {"outcome":{"outcome":"selected","optionId":option["optionId"]}} if option else {"outcome":{"outcome":"cancelled"}}
            return None
        proc = subprocess.Popen(wrapped(self.stage,self,self.argv()),cwd=self.cwd,env=env,
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                text=True,bufsize=1,start_new_session=True)
        self.rpc = JsonRpc(proc,callback=permission,timeout=self.timeout)
        self.rpc.call("initialize", {"protocolVersion":1,"clientCapabilities":{"fs":{"readTextFile":False,"writeTextFile":False},"terminal":False}})
        result=self.rpc.call("session/new",{"cwd":str(self.cwd),"mcpServers":[]})
        self.id=result["sessionId"]
        self._partial_sid = self.id
        self.model_receipt=confirm_devin_model(self.rpc,result,MODELS["Devin"])
        self.rpc.notification_hook=self._devin_event

    def _devin_event(self,event):
        params=event.get("params",{})
        if params.get("sessionId")!=self.id:
            return
        update=params.get("update",{})
        if update.get("sessionUpdate")=="config_option_update":
            for row in update.get("configOptions",[]):
                key=row.get("id")
                if key in self.model_receipt and row.get("currentValue")!=self.model_receipt[key]:
                    raise RuntimeError("Devin changed the admitted model configuration")
        if update.get("sessionUpdate")=="usage_update":
            cost=update.get("cost")
            if isinstance(cost, dict):
                amount = opt_nonneg_float(cost.get("amount"))
                currency = cost.get("currency")
                self.native_session_cost = {"amount": amount, "currency": currency} if amount is not None and isinstance(currency, str) else {}


    def _devin(self,prompt):
        if self.rpc is None:
            self.start_devin()
        self.rpc.notifications.clear()
        self.devin_prompts += 1
        result=self.rpc.call("session/prompt",{"sessionId":self.id,"prompt":[{"type":"text","text":prompt}]})
        parts=[]
        for event in self.rpc.notifications:
            params=event.get("params",{})
            if params.get("sessionId")!=self.id: continue
            update=params.get("update",{})
            if update.get("sessionUpdate")=="agent_message_chunk":
                parts.append(update.get("content",{}).get("text",""))
        meter=result.get("usage") or {}
        observed=all(any(type(meter.get(k)) is int for k in keys) for keys in
                     (("inputTokens","input_tokens"),("outputTokens","output_tokens")))
        require(result.get("stopReason")=="end_turn","Devin did not complete the turn")
        return "".join(parts),native_count(meter) if observed else {},observed

    def _codex(self, prompt):
        if self.rpc is None:
            proc = subprocess.Popen(wrapped(self.stage, self, self.argv()), cwd=self.cwd,
                                    env=platform_env(self.tmp, self.host), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                    bufsize=1, start_new_session=True)
            self.rpc = JsonRpc(proc, timeout=self.timeout)
            self.rpc.call("initialize", {"clientInfo": {"name": "scm_live_runner", "version": "1.0"}})
            self.rpc.send({"method": "initialized"})
            result = self.rpc.call("thread/start", {"cwd": str(self.cwd), "model": MODELS["Codex"],
                "ephemeral": False, "sandbox": "danger-full-access", "approvalPolicy": "never",
                "config": {"web_search": "disabled", "mcp_servers": {},
                           "features": {key: False for key in ("multi_agent", "apps", "browser_use", "computer_use",
                                                              "plugins", "hooks")}}})
            require(result.get("model") == MODELS["Codex"], "Codex returned a different model")
            require(Path(result.get("cwd", str(self.cwd))).resolve() == self.cwd, "Codex returned a different workspace")
            self.id = result["thread"]["id"]
        return codex_turn(self.rpc, self.id, prompt)

    def _close_pinned_fds(self):
        for attr in ("_pinned_out_fd", "_pinned_cwd_fd"):
            fd = getattr(self, attr, None)
            if fd is not None:
                setattr(self, attr, None)
                try:
                    os.close(fd)
                except OSError:
                    pass

    def __del__(self):
        self._close_pinned_fds()

    def close(self):
        try:
            if self.rpc:
                self.rpc.close()
        finally:
            self._close_pinned_fds()

    def metering(self, prices):
        model = MODELS[self.host]
        counts = {k: sum(turn["tokens"].get(k, 0) for turn in self.turns) for k in RAW_METER}
        observed = sum(bool(row.get("usage_observed")) for row in self.turns)
        complete = bool(self.turns) and observed == len(self.turns)
        native_cost = getattr(self, "native_session_cost", {})
        try:
            raw_est = opt_nonneg_float(estimate(counts, prices[model])) if observed and model in prices else None
        except OverflowError:
            raw_est = None
        if native_cost.get("currency") == "USD":
            raw_est = native_cost["amount"]
            complete = complete or bool(self.turns)
        return {
            "role": self.name,
            "host": self.host,
            "model": model,
            "session_id": self.id,
            "turn_count": len(self.turns),
            "usage_observed_turns": observed,
            "turns": self.turns,
            "tokens": counts,
            "estimated_api_cost_usd": raw_est if complete else None,
            "partial_unverified_cost_usd": None if complete else raw_est,
            "native_cumulative_cost": native_cost or None,
            "model_readback": getattr(self, "model_receipt", None),
            "devin_prompts_submitted": self.devin_prompts if self.host == "Devin" else None,
            "metering_complete": complete,
        }


def native_count(value):
    result = usage(value)
    for label, keys in (("cache_write_tokens", ("cacheWriteTokens", "cachedWriteTokens", "cache_write_tokens")),
                        ("total_tokens", ("totalTokens", "total_tokens"))):
        result[label] = next((value[k] for k in keys if type(value.get(k)) is int and value[k] >= 0), 0)
    excl_sum = (result["input_tokens"] + result["cached_input_tokens"] +
                result["cache_write_tokens"] + result["output_tokens"])
    if (result["cached_input_tokens"] or result["cache_write_tokens"]) and result["total_tokens"] == excl_sum:
        result["input_tokens"] += result["cached_input_tokens"] + result["cache_write_tokens"]
    return result


def dsh_result(events, previous, cwd, exit_code):
    opening = [event for event in events if event.get("type") == "session"]
    final = [event for event in events if event.get("type") == "final"]
    require(len(opening) == 1 and len(final) == 1, "DSH did not report one opening and terminal event")
    sid = opening[0].get("sessionId")
    require(isinstance(sid, str) and bool(sid) and sid == (previous or sid), "DSH continued a different Session")
    require(final[0].get("sessionId", sid) == sid
            and Path(opening[0].get("cwd", str(cwd))).resolve() == cwd, "DSH returned a different workspace or Session")
    steps = {(e.get("turn"), e.get("step", i)): native_count(e["usage"])
             for i, e in enumerate(events) if e.get("type") == "status" and e.get("phase") == "step_end"
             and isinstance(e.get("usage"), dict)}
    terminal = final[0]
    kind = terminal.get("reason", {}).get("kind")
    require(exit_code == 0 and kind in (None, "completed") and terminal.get("status") not in {"failed", "error"},
            f"DSH turn failed or stopped ({exit_code}, {kind})")
    return sid, terminal.get("text", ""), {k: sum(v[k] for v in steps.values()) for k in RAW_METER}, bool(steps)


def codex_turn(rpc, tid, prompt, *, effort="xhigh"):
    start = rpc.call("turn/start", {"threadId": tid, "model": MODELS["Codex"], "effort": effort,
            "sandboxPolicy": {"type": "dangerFullAccess"}, "input": [{"type": "text", "text": prompt}]})["turn"]
    turn_id, messages, counts = start["id"], [], None
    terminal = start if start.get("status") in ("completed", "failed", "interrupted") else None

    def observe(event):
        nonlocal terminal, counts
        params, method = event.get("params", {}), event.get("method")
        if params.get("threadId", tid) != tid:
            return False
        if method == "thread/tokenUsage/updated" and params.get("turnId") == turn_id:
            current = params.get("tokenUsage", {}).get("last")
            if isinstance(current, dict):
                counts = native_count(current)
        if method == "item/completed" and params.get("turnId") == turn_id:
            item = params.get("item", {})
            if item.get("type") == "agentMessage":
                messages.append(item.get("text", ""))
        if method == "turn/completed" and params.get("turn", {}).get("id") == turn_id:
            terminal = params["turn"]
            return True
        return False

    if terminal is None:
        try:
            rpc.until(observe)
        except TimeoutError:
            original_timeout = rpc.timeout
            rpc.timeout = min(original_timeout, 8)
            try:
                rpc.call("turn/interrupt", {"threadId": tid, "turnId": turn_id})
                if terminal is None:
                    rpc.until(observe)
            except (TimeoutError, RuntimeError, OSError):
                pass
            finally:
                rpc.timeout = original_timeout
            raise
    require(terminal.get("status") == "completed", f"Codex turn status: {terminal.get('status')}")
    if not messages:
        messages = [item.get("text", "") for item in terminal.get("items", []) if item.get("type") == "agentMessage"]
    return "\n".join(messages), counts or {}, counts is not None


def estimate(counters, price):
    cached = counters["cached_input_tokens"]
    uncached = max(0, counters["input_tokens"] - cached)
    # Native output counts include reasoning when the host reports an output total.
    output = max(counters["output_tokens"], counters["reasoning_tokens"])
    return (uncached * price["input"] + cached * price["cached_input"] + output * price["output"]) / 1_000_000


def role_cli(role, *, mapper=False, registry=None, read_only=False):
    import shlex
    return shlex.join([sys.executable, str(role.stage.bin / "offline_lca_cli.py"),
                       "--public-dir", str(role.stage.public), "--workspace", str(role.cwd),
                       *(["--map-only"] if mapper else []), *(["--shared-registry", str(registry)] if registry else []),
                       *(["--read-only"] if read_only else [])])


def evidence_instructions(config):
    if config.horizon_gate:
        return ("Document waste-entry CutOffs for qualifying zero-burden secondary waste. Declare a Horizon with a "
                "source where treatment or background burdens cannot be quantified. Separate reported fuel from "
                "broader climate summaries to avoid double counting.")
    if config.worker and (config.single_writer or config.cot_strip_and_python_gate or config.iline_assembly):
        return ("Quantify or estimate every boundary for maximum inventory completeness. Explain the evidence and "
                "assumptions behind estimates.")
    return "Document the system boundary and source justification for your work."


def author_prompt(role, config, task, *, mapper=False, registry=None, extra=""):
    cli = role_cli(role, mapper=mapper, registry=registry)
    core = (f"Work on {task}. Read {role.stage.public}/task_spec.json, submission_schema.json, d0_public/index.json, and evidence_public/. "
            f"Use the local CLI prefix {cli}. Discover applicable process flows, units, and evidence identifiers. "
            "The published demand roles and action slot IDs are stable. Process IDs and exchange keys are yours "
            "to choose. Bind each input explicitly with bind-provider, set relevant root_bindings, and set actions "
            "for covered slots. Do not duplicate technosphere electricity inputs into biosphere.electricity_MJ "
            "(grid providers carry electricity_MJ), and bind clean compatible D0 providers directly (Reuse) without "
            "inventing unnecessary wrapper processes. Use exact units and the staged tools in this session. Batch file and CLI reads in "
            "Python/bash rather than one-file-per-step reads, and save processes incrementally to workspace_state.json "
            "with the CLI before running validate-syntax and export-submission. Explain source and modeling choices briefly in "
            f"{role.out}/rationale.md. {extra}")
    if mapper:
        return core + (" Mapping scope allows existing D0 providers and burden-free 1:1 single-input unit bridges "
                       "over a compatible D0 provider. Consumer edits, multi-input authoring, and boundary "
                       "declarations are outside this baseline. Use Reuse or Adapt-Upstream for applicable actions.")
    if task == "shared utilities only":
        core += (" Publish one compatible interface per listed shared service. Add E_bind for authored interfaces. "
                 "When a public D0 reference supplies the exact registered service flow and unit, propose it directly "
                 f"in {role.out / 'shared_direct.json'} as a JSON mapping from service name to D0 process ID for "
                 "Lead verification. Leave root_bindings, actions, and declarations empty.")
    if registry:
        core += f" Reuse named shared providers in {registry}. Shared utility definitions belong to that registry."
    return core + " " + evidence_instructions(config)


def brief_prompt(lead, config):
    services = ", ".join(lead.stage.spec["M_shared"])
    planned = f"Use one shared utilities contract for {services}." if config.single_writer else "Plan demand groups independently."
    files = ", ".join(f"{group}: {lead.out / ('brief_' + name + '.md')}" for name, group in lead.stage.groups.items())
    return (f"Inspect {lead.stage.public}/task_spec.json and the public evidence as needed. Write cohesive sub-chain "
            f"briefs for these demand groups: {files}. {planned} Keep tightly coupled stoichiometry, moisture, and "
            "allocation sequences in one author packet. Assign explicit interfaces and avoid splitting individual unit nodes. "
            "After lead_verified sign-off, allow direct reuse of physically compatible and verified D0 utilities. "
            + evidence_instructions(config))


def collect_briefs(lead, config, reuse=False):
    files = {name: lead.out / f"brief_{name}.md" for name in lead.stage.groups}
    def missing():
        return [p.name for p in files.values() if not short_text(p, lead.cwd).strip()]

    timed_out = False
    if not (reuse and not missing()):
        try:
            lead.turn(brief_prompt(lead, config))
        except (TimeoutError, subprocess.TimeoutExpired):
            timed_out = True
    absent = missing()
    nudged = False
    if timed_out or absent:
        nudged = True
        try:
            lead.turn("[Lead Perspective Drift Check] " +
                      ("The previous reconnaissance turn timed out. " if timed_out else "") +
                      (f"These delegation briefs are still missing: {', '.join(absent)}. If reconnaissance has moved "
                       "into frontline inspection of readbacks/, pause low-level "
                       "calculations and emit the cohesive sub-chain briefs now. " if absent else
                       "The brief files exist. Confirm that they are ready for dispatch. ") +
                      "The full public evidence remains available. "
                      + brief_prompt(lead, config))
        except (TimeoutError, subprocess.TimeoutExpired, RuntimeError):
            pass
    return {"nudged": nudged, "initial_timeout": timed_out, "missing_after": missing()}


def review_prompt(reviewer, packet, digest, gate=False, integration=False):
    task = ("Audit the complete staged matrix, bindings, and public-provider warning evidence. Report only "
            "actionable defects and name the responsible worker for each proposed repair." if integration else
            "Audit the candidate's documented inventory and bindings against the public sources. Report measurable defects.")
    scope_note = (" Note: 'projections' is auto-computed by the harness over kg-unit rows only (volume/energy bridges in "
                  "m3/MJ, fuels, and calcination raw meals naturally differ in raw kg; workers cannot edit 'projections'). "
                  "Clean D0 background providers already encapsulate their upstream extraction—do not ask workers to wrap "
                  "clean D0 nodes, duplicate technosphere power into biosphere.electricity_MJ, or drop source-reported "
                  "channels. Shared-utility packets intentionally omit root_bindings, actions, and declarations. ")
    command = (f"{sys.executable} {reviewer.stage.bin / 'run_local_check.py'} "
               f"--packet {packet} --sha256 {digest} --script {reviewer.out / 'check.py'}")
    check = (f" Write a quantitative Python check at {reviewer.out / 'check.py'} using the supplied packet and "
             f"Fraction. It must assert or compute a physical comparison. Execute it with {command}. "
             "The coordinator reruns and verifies the script before accepting a disposition.") if gate else ""
    return (f"Read the frozen packet at {packet} and only the referenced public inputs at {reviewer.stage.public} "
            f"(batching reads in one script rather than scanning all files one-by-one). {task}{scope_note}"
            f"{check} Write a JSON decision to {reviewer.out / 'decision.json'} with the shape "
            f"{json.dumps(REVIEW_PATTERN)}. Use adopt whenever exchange quantities, conservation equations, bindings, "
            "and source IDs in 'candidate' match the public evidence; reserve return strictly for quantitative, "
            "binding, or boundary defects in 'candidate'.")


def cli(stage, workspace, command, *args, options=()):
    argv = [sys.executable, str(stage.bin / "offline_lca_cli.py"), "--public-dir", str(stage.public),
            "--workspace", str(workspace), *options, command, *map(str, args)]
    result = run_child(argv, cwd=workspace, env=platform_env(workspace), timeout=40)
    require(result.returncode == 0, f"Offline {command} failed: {result.stderr[-2000:]}")
    return json.loads(result.stdout)


def read_state(role):
    for name in ("workspace_state.json", "submission.json"):
        source = role.cwd / name
        if source.exists() or source.is_symlink():
            return role_staged_json(role, source)
    return None


def structural_errors(state, stage):
    if not isinstance(state, dict) or state.get("schema_version") != stage.spec["schema_version"]:
        return ["Expected a versioned workspace state or submission"]
    if any(type(state.get(field)) is not kind for field, kind in
           (("processes", dict), ("E_bind", list), ("root_bindings", dict), ("actions", dict), ("declarations", dict))):
        return ["Workspace state has invalid sections"]
    try:
        return validate(state, stage.spec, stage.database["processes"], stage.catalog)["errors"]
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        return [f"Malformed workspace entry: {exc}"]


def inspect_candidate(role):
    try:
        state = read_state(role)
    except (OSError, TypeError, ValueError) as exc:
        return None, [f"Cannot read submission: {exc}"]
    return state, structural_errors(state, role.stage)


def missing_slots(state, spec):
    return {field: sorted(expected - state[field].keys()) for field, expected in
            (("root_bindings", set(spec["provider_roles"])), ("actions", {row["id"] for row in spec["U"]}))}


def complete_export(role, prompt, *, mapper=False, attempts=2, constraints=None):
    try:
        role.turn(prompt)
    except subprocess.TimeoutExpired:
        if not (role.cwd / "workspace_state.json").is_file():
            raise
    state, errors, missing = None, [], {}
    for turn in range(attempts + 1):
        state, errors = inspect_candidate(role)
        if not errors and mapper:
            errors = mode_errors(state, role.stage.spec, role.stage.database, map_only=True)
        if not errors and constraints:
            errors = constraints(state)
        missing = missing_slots(state, role.stage.spec) if not errors else {}
        export_exists = (role.cwd / "submission.json").is_file()
        if export_exists and not errors and (mapper or not any(missing.values())):
            break
        if turn < attempts:
            role.turn(f"Finish this workspace in the same session. Structural errors: {json.dumps(errors)}. "
                      f"Unfilled public keys: {json.dumps(missing)}. Run validate-syntax and export-submission. "
                      "Use a partial export if evidence prevents closure. " +
                      ("Keep the mapping-only scope. " if mapper else "") + prompt)
    require(not errors, f"Invalid submission after continuation: {errors}")
    # Re-export from the verified state to bind the submitted hash to the final workspace.
    atomically(role.cwd / "workspace_state.json", strip_cot(state))
    receipt = cli(role.stage, role.cwd, "export-submission", options=("--map-only",) if mapper else ())
    raw_candidate = role_staged_bytes(role, role.cwd / receipt["path"])
    require(sha(raw_candidate) == receipt["sha256"], "Final export digest mismatch")
    candidate = json.loads(raw_candidate.decode("utf-8"))
    return candidate, missing


def reviewer_decision(role, text):
    path = role.out / "decision.json"
    if path.exists() or path.is_symlink():
        candidate = role_staged_json(role, path, output=True)
    else:
        match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
        try:
            candidate = json.loads(match.group(1) if match else text)
        except (ValueError, TypeError):
            candidate = {}
    if not isinstance(candidate, dict):
        candidate = {}
    disposition = candidate.get("disposition")
    findings = candidate.get("findings", [])
    repairs = candidate.get("repairs", [])
    return {"disposition": disposition if disposition in ("adopt", "return") else "return",
            "findings": [str(x)[:1000] for x in findings[:12]] if isinstance(findings, list) else [],
            "repairs": [row for row in repairs[:8] if isinstance(row, dict)] if isinstance(repairs, list) else []}


def trusted_local_check(role, packet, digest):
    script = role.out / "check.py"
    if not script.is_file() or script.is_symlink() or not script.resolve().is_relative_to(role.out):
        return None
    argv = [sys.executable, str(role.stage.bin / "run_local_check.py"), "--packet", str(packet),
            "--sha256", digest, "--script", str(script)]
    try:
        result = run_child(wrapped(role.stage, role, argv, check_only=True), cwd=role.cwd,
                           env=platform_env(role.tmp), timeout=12)
    except subprocess.TimeoutExpired:
        return None
    if result.returncode != 0:
        return None
    receipt = json.loads(result.stdout)
    require(receipt["status"] == "executed" and receipt["packet_sha256"] == digest
            and receipt["script_sha256"] == sha(script.read_bytes()), "Local check receipt does not bind the frozen packet")
    return receipt


def carry_rationale(role):
    path = role.out / "rationale.md"
    text = short_text(path, role.cwd)
    return {"author_final_message": role.last_text, "author_rationale": text}


def review_state(reviewer, author, state, *, gate=False, mapper=False, precheck=None, shared_direct=None):
    report = {"candidate": strip_cot(state) if gate or mapper or precheck is not None else state}
    if gate:
        report["projections"] = {id: project(node, reviewer.stage.public, state["E_bind"])
                                 for id, node in state["processes"].items()}
    elif author and not mapper:
        report.update(carry_rationale(author))
    if precheck is not None:
        report["precheck"] = precheck
    if shared_direct:
        report["shared_direct_candidates"] = shared_direct
    packet, digest = immutable(reviewer.inbox, "candidate", canonical(report))
    result_path, script_path = reviewer.out / "decision.json", reviewer.out / "check.py"
    # Each decision and check belongs to exactly one frozen candidate.
    result_path.unlink(missing_ok=True)
    script_path.unlink(missing_ok=True)
    instructions = review_prompt(reviewer, packet, digest, gate, precheck is not None)
    def safe_review_turn(msg):
        try:
            return reviewer.turn(msg)
        except (subprocess.TimeoutExpired, RuntimeError):
            if not result_path.is_file() and not script_path.is_file():
                raise
            return ""
    text = safe_review_turn(instructions)
    receipt = trusted_local_check(reviewer, packet, digest) if gate else None
    if gate and receipt is None:
        result_path.unlink(missing_ok=True)
        text = safe_review_turn("The disposition is pending a verified quantitative check for this exact packet. "
                                + instructions)
        receipt = trusted_local_check(reviewer, packet, digest)
    if gate and receipt:
        # The candidate and receipt are trusted inputs to the same persistent reviewer session.
        receipt_path = reviewer.inbox / f"check-{digest}.json"
        atomically(receipt_path, receipt)
        result_path.unlink(missing_ok=True)
        text = safe_review_turn(f"Read the executed quantitative receipt at {receipt_path}. Interpret it for the "
                                f"frozen packet {packet} and write the final JSON disposition to {result_path}.")
    require(sha(packet.read_bytes()) == digest, "Frozen review packet changed")
    decision = reviewer_decision(reviewer, text)
    if gate and receipt is None:
        decision.update(disposition="return", findings=["No executed quantitative check for this packet"])
    elif receipt and not receipt.get("passed", False) and decision["disposition"] == "adopt":
        decision.update(disposition="return", findings=["Executed quantitative assertion failed"])
    return {**decision, "packet_sha256": digest, "candidate_sha256": sha(canonical(state)),
            "local_check_receipt": receipt}


def registry_entries(state, services, direct=None):
    entries = {name: [] for name in services}
    for id, node in state["processes"].items():
        for name, rule in services.items():
            if node["reference"].get("flow") in rule["flows"]:
                entries[name].append({"id": id, "reference": node["reference"]})
    for name, row in (direct or {}).items():
        entries[name].append(row)
    return {name: sorted(rows, key=lambda row: row["id"]) for name, rows in entries.items()}


def direct_candidates(role, filename):
    path = role.out / filename
    if not path.exists():
        return {}, []
    try:
        proposals = role_staged_json(role, path, output=True)
    except (ValueError, OSError) as exc:
        return {}, [f"Invalid direct shared-provider file: {exc}"]
    if not isinstance(proposals, dict):
        return {}, ["Direct shared providers must map service names to D0 process IDs"]
    entries, errors = {}, []
    services, public_nodes = role.stage.spec["M_shared"], role.stage.database["processes"]
    for name, id in proposals.items():
        reference = public_nodes.get(id, {}).get("reference", {}) if isinstance(id, str) else {}
        flow = reference.get("flow")
        if (name not in services or flow not in services[name]["flows"]
                or reference.get("unit") != role.stage.database["flows"][flow]["reference_unit"]):
            errors.append(f"Direct provider for {name} must match an exact public D0 service flow and unit")
            continue
        entries[name] = {"id": id, "reference": reference, "direct": True}
    return entries, errors


class Pipeline:
    def __init__(self, stage, config, parallel, role_options, *, reuse_stage=False):
        self.stage, self.config, self.parallel, self.role_options = stage, config, parallel, role_options
        self.reuse_stage = reuse_stage
        self.lead = stage.role("lead", config.lead, **role_options)
        self.records = {}
        self.registry = None
        self.shared_state = None
        self.shared_signoff = None
        self.shared_direct = {}
        self.lead_overrides = []
        self.trials = []
        self.merges = []
        self.integration = None

    def worker(self, name, brief):
        role_name = f"ws_{name.lower()}"
        worker = self.stage.role(role_name, self.config.worker, **self.role_options)
        reviewer = self.stage.role(f"review_{name.lower()}", self.config.reviewer, reviewer=True, **self.role_options)
        extra = (f"Lead brief for {name}:\n{brief}" if brief else "")
        registry = self.registry if name != "shared" else None
        reserved = shared_provider_ids(registry) if registry else ()
        task = ("shared utilities only" if name == "shared" else self.stage.groups[name])
        prompt = author_prompt(worker, self.config, task, registry=registry, extra=extra)
        cap = 2 if self.config in (CONFIGS["B3_Free_MAS_Hetero"], CONFIGS["B3_Free_MAS_Strong"]) else 3
        result = {"worker": worker, "reviewer": reviewer, "prompt": prompt, "approved": None,
                  "provisional": False, "rounds": []}
        last_valid = None
        last_direct = {}
        for round_index in range(cap):
            reuse_candidate = (round_index == 0 and self.reuse_stage and
                               ((worker.cwd / "workspace_state.json").is_file() or (worker.cwd / "submission.json").is_file()))
            if not reuse_candidate:
                try:
                    worker.turn(prompt)
                except subprocess.TimeoutExpired:
                    if not (worker.cwd / "workspace_state.json").is_file() and not (worker.cwd / "submission.json").is_file():
                        raise
            state, problems = inspect_candidate(worker)
            if not problems and registry:
                problems = mode_errors(state, self.stage.spec, self.stage.database, shared_registry=True,
                                       reserved_shared_ids=reserved)
            if not problems and name == "shared":
                direct, problems = direct_candidates(worker, "shared_direct.json")
                entries = registry_entries(state, self.stage.spec["M_shared"], direct)
                problems.extend(f"Publish one compatible provider for {service}" for service, rows in entries.items()
                                if len(rows) != 1)
                if len(state["processes"]) != sum(not row.get("direct") for rows in entries.values() for row in rows):
                    problems.append("Shared contract cannot author processes outside the shared service outputs")
                if state["root_bindings"] or state["declarations"] or state["actions"]:
                    problems.append("Shared contract must leave roots, actions, and boundaries to demand workers")
            if problems:
                decision = {"disposition": "return", "findings": problems, "packet_sha256": None,
                            "candidate_sha256": sha(canonical(state)) if state is not None else None,
                            "local_check_receipt": None}
            else:
                last_valid = state
                last_direct = direct if name == "shared" else {}
                prior_dec = reviewer.out / "decision.json"
                has_receipt = (not self.config.cot_strip_and_python_gate) or any(reviewer.inbox.glob("check-*.json"))
                if reuse_candidate and prior_dec.is_file() and has_receipt:
                    decision = reviewer_decision(reviewer, "")
                    decision["reused_checkpoint"] = True
                else:
                    decision = review_state(reviewer, worker, state, gate=self.config.cot_strip_and_python_gate,
                                            shared_direct=last_direct)
            result["rounds"].append(decision)
            if decision["disposition"] == "adopt":
                result["approved"] = strip_cot(state) if self.config.cot_strip_and_python_gate else state
                result["provisional"] = False
                break
            if round_index + 1 < cap:
                revision = delta(name, round_index + 1, decision)
                atomically(worker.inbox / f"revision_{revision['round']}.json", revision)
                prompt = (f"Repair only these findings from the previous {name} candidate: "
                          f"{json.dumps(revision)}. Continue in your existing workspace. " + result["prompt"])
        if result["approved"] is None and last_valid is not None:
            result["approved"] = strip_cot(last_valid) if self.config.cot_strip_and_python_gate else last_valid
            result["provisional"] = True
        result["direct"] = last_direct
        return result

    def assemble(self):
        sources = []
        for name, record in sorted(self.records.items()):
            state = record["approved"]
            if state is None:
                continue
            frozen_dir = self.stage.workspace / f"approved_{name.lower()}"
            frozen_dir.mkdir(exist_ok=True)
            atomically(frozen_dir / "workspace_state.json", state)
            sources.append(frozen_dir)
        if sources:
            receipt = cli(self.stage, self.lead.cwd, "merge-workspaces", *sources)
            self.merges.append(receipt)
            state = read_state(self.lead)
        else:
            state = empty()
            atomically(self.lead.cwd / "workspace_state.json", state)
        atomically(self.lead.inbox / "merge_report.json", self.merges[-1] if self.merges else {"conflicts": []})
        return state

    def check_assembly(self, state):
        path = self.stage.workspace / "assembly_candidate.json"
        atomically(path, state)
        argv = [sys.executable, str(self.stage.bin / "assembly_precheck.py"), "--public-dir", str(self.stage.public),
                "--submission", str(path)]
        result = run_child(argv, cwd=self.stage.workspace, env=platform_env(self.stage.workspace), timeout=90)
        report = (json.loads(result.stdout) if result.returncode == 0 else
                  {"matrix_status": "PrecheckError", "errors": [result.stderr[-2000:]], "warnings": {}})
        self.trials.append(report)
        atomically(self.lead.inbox / "precheck_report.json", report)
        return report

    def verify_shared_overlay(self, direct):
        if not self.shared_state:
            self.shared_signoff = {"review_status": "provisional", "disposition": "empty"}
            return self.shared_signoff
        signoff_path = self.lead.out / "shared_signoff.json"
        signoff_path.unlink(missing_ok=True)
        (self.lead.out / "shared_direct.json").unlink(missing_ok=True)
        atomically(self.lead.inbox / "shared_provisional.json", self.shared_state)
        atomically(self.lead.inbox / "shared_direct_provisional.json", direct)
        atomically(self.lead.cwd / "workspace_state.json", self.shared_state)
        services = self.stage.spec["M_shared"]
        count = len(services)
        prompt = (f"Review the provisional shared utilities in {self.lead.cwd / 'workspace_state.json'} against "
                  f"{self.stage.public}/d0_public/index.json and processes.json. Direct D0 proposals are in "
                  f"{self.lead.inbox / 'shared_direct_provisional.json'}. Verify D0 background selection "
                  "(preventing co-product/byproduct traps, legacy 1000x unit outliers, or duplicate suppliers) and "
                  f"exact unit conversions. If all {count} shared utilities are sound, leave workspace_state.json unchanged "
                  f"and write JSON {{\"review_status\":\"lead_verified\",\"disposition\":\"verify\",\"verification_note\":\"...\"}} "
                  f"to {signoff_path}. If any shared utility binds a wrong D0 provider or conversion factor, repair "
                  f"workspace_state.json using {role_cli(self.lead)}. To change direct proposals, write a mapping of "
                  f"service names to public D0 process IDs to {self.lead.out / 'shared_direct.json'}. Keep one authored "
                  f"or direct provider for each of the {count} services, "
                  f"leaving root_bindings/declarations/actions empty) and write JSON "
                  f"{{\"review_status\":\"lead_verified\",\"disposition\":\"force_rebind\",\"override_reason\":\"...\"}} "
                  f"to {signoff_path}.")
        try:
            self.lead.turn(prompt)
        except subprocess.TimeoutExpired:
            if not signoff_path.is_file():
                raise
        meta = role_staged_json(self.lead, signoff_path, output=True) if signoff_path.is_file() else {}
        if not isinstance(meta, dict):
            meta = {}
        cand, probs = inspect_candidate(self.lead)
        if (self.lead.out / "shared_direct.json").is_file():
            verified_direct, direct_problems = direct_candidates(self.lead, "shared_direct.json")
            probs.extend(direct_problems)
        else:
            verified_direct = direct
        if not probs and cand is not None:
            entries = registry_entries(cand, services, verified_direct)
            if any(len(rows) != 1 for rows in entries.values()) or len(cand["processes"]) + len(verified_direct) != count:
                probs = ["Lead sign-off must preserve exactly one provider per shared service"]
            elif cand["root_bindings"] or cand["declarations"] or cand["actions"]:
                probs = ["Shared contract must leave roots, actions, and boundaries to demand workers"]
        reviewed = not probs and meta.get("review_status") == "lead_verified"
        changed = (reviewed and cand is not None and
                   (strip_cot(cand) != strip_cot(self.shared_state) or verified_direct != direct))
        reason = str(meta.get("override_reason") or "").strip()
        if changed and reason:
            approved = strip_cot(cand) if self.config.cot_strip_and_python_gate else cand
            self.shared_state = approved
            self.shared_direct = verified_direct
            self.records["shared"]["approved"] = approved
            atomically(self.stage.path / "ws_shared/workspace_state.json", approved)
            audit = {"phase": "shared_overlay_signoff", "disposition": "force_rebind",
                     "review_status": "lead_verified", "override_reason": reason}
            self.lead_overrides.append(audit)
            self.shared_signoff = audit
        elif reviewed and not changed and meta.get("disposition") == "verify":
            self.shared_direct = verified_direct
            self.shared_signoff = {"phase": "shared_overlay_signoff", "disposition": "verify",
                                   "review_status": "lead_verified",
                                   "verification_note": str(meta.get("verification_note") or "")[:500]}
        else:
            self.shared_signoff = {"phase": "shared_overlay_signoff", "disposition": "unverified",
                                   "review_status": "provisional", "issues": probs}
        # Clear lead workspace before parallel demand workers run so final merge starts clean.
        atomically(self.lead.cwd / "workspace_state.json", empty())
        return self.shared_signoff

    def route_repairs(self, decision):
        prompt = ("Use the I-line decision and precheck evidence to route one targeted repair per affected worker. "
                  f"Write JSON {{\"repairs\":[{{\"worker\":\"{next(iter(self.stage.groups))}\",\"finding\":\"...\"}}]}} to "
                  f"{self.lead.out / 'integration_repairs.json'}. The permitted worker scopes are {', '.join(self.records)}.")
        atomically(self.lead.inbox / "iline_decision.json", decision)
        self.lead.turn(prompt + f" Read {self.lead.inbox / 'iline_decision.json'}.")
        path = self.lead.out / "integration_repairs.json"
        routed = role_staged_json(self.lead, path, output=True) if path.is_file() else {}
        repairs = routed.get("repairs", []) if isinstance(routed, dict) else []
        targets = defaultdict(list)
        for item in [*repairs, *decision.get("repairs", [])]:
            if isinstance(item, dict) and item.get("worker") in self.records and item.get("finding"):
                targets[item["worker"]].append(str(item["finding"])[:1000])
        for name, findings in sorted(targets.items()):
            record = self.records[name]
            worker, reviewer = record["worker"], record["reviewer"]
            if name == "shared" and self.registry and self.registry.exists():
                self.registry.chmod(0o600)
            try:
                worker.turn(f"Apply this one targeted integration repair in your existing Session: {json.dumps(findings)}. "
                            + record["prompt"])
            except subprocess.TimeoutExpired:
                if not (worker.cwd / "workspace_state.json").is_file() and not (worker.cwd / "submission.json").is_file():
                    raise
            state, problems = inspect_candidate(worker)
            if not problems and self.registry and name != "shared":
                problems = mode_errors(state, self.stage.spec, self.stage.database, shared_registry=True,
                                       reserved_shared_ids=shared_provider_ids(self.registry))
            if not problems and name == "shared" and registry_entries(state, self.stage.spec["M_shared"]) != registry_entries(record["approved"] or empty(), self.stage.spec["M_shared"]):
                problems = ["Keep stable shared provider IDs and reference flows after registry freeze"]
            if not problems:
                disposition = review_state(reviewer, worker, state, gate=self.config.cot_strip_and_python_gate)
            else:
                disposition = {"disposition": "return", "findings": problems}
            record["integration_disposition"] = disposition
            if not problems and (disposition["disposition"] == "adopt" or record.get("provisional")):
                record["approved"] = strip_cot(state) if self.config.cot_strip_and_python_gate else state
                record["provisional"] = disposition["disposition"] != "adopt"
                if name == "shared":
                    self.shared_state = record["approved"]
                    self.lead_overrides.append({"phase": "iline_shared_repair", "override_reason": "; ".join(findings)[:500]})
            if name == "shared" and self.registry:
                atomically(self.registry, {"review_status": (self.shared_signoff or {}).get("review_status", "provisional"),
                                           "services": registry_entries(self.shared_state or empty(), self.stage.spec["M_shared"], self.shared_direct),
                                           "lead_signoff": self.shared_signoff})
                self.registry.chmod(0o400)
        return sorted(targets)

    def execute(self):
        config = self.config
        if config.map_only:
            prompt = author_prompt(self.lead, config, "provider mapping", mapper=True)
            return complete_export(self.lead, prompt, mapper=True)
        if not config.worker:
            return complete_export(self.lead, author_prompt(self.lead, config, "all demands"))

        self.brief_nudge = collect_briefs(self.lead, config, self.reuse_stage)
        if config.single_writer:
            saved_reg = self.stage.contracts / "shared_registry.json"
            saved_ws = self.stage.path / "ws_shared/workspace_state.json"
            if self.reuse_stage and saved_reg.is_file() and saved_ws.is_file():
                ws_s = self.stage.role("ws_shared", config.worker, **self.role_options)
                rv_s = self.stage.role("review_shared", config.reviewer, reviewer=True, **self.role_options)
                raw_s = role_staged_json(ws_s, saved_ws)
                approved_s = strip_cot(raw_s) if config.cot_strip_and_python_gate else raw_s
                reg_doc = load(saved_reg)
                self.shared_signoff = reg_doc.get("lead_signoff") if isinstance(reg_doc, dict) else None
                self.shared_direct = {service: entry for service, entries in reg_doc["services"].items()
                                      for entry in entries if entry.get("direct")}
                if isinstance(self.shared_signoff, dict) and self.shared_signoff.get("disposition") == "force_rebind":
                    self.lead_overrides.append(self.shared_signoff)
                self.records["shared"] = {"worker": ws_s, "reviewer": rv_s, "prompt": "", "approved": approved_s,
                                          "provisional": False, "rounds": [{"disposition": "adopt", "reused_checkpoint": True}]}
                self.shared_state = approved_s
                self.registry = saved_reg
            else:
                shared = self.worker("shared", "Define common utility conversions once and identify compatible D0 providers.")
                self.records["shared"] = shared
                if shared["approved"]:
                    self.shared_state = shared["approved"]
                self.verify_shared_overlay(shared["direct"])
                self.registry = saved_reg
                atomically(self.registry, {"review_status": self.shared_signoff["review_status"],
                                           "services": registry_entries(self.shared_state or empty(), self.stage.spec["M_shared"], self.shared_direct),
                                           "lead_signoff": self.shared_signoff})
                self.registry.chmod(0o400)
        names = tuple(self.stage.groups)
        post_integration_ready = (
            self.reuse_stage and config.iline_assembly
            and (self.lead.out / "integration_repairs.json").is_file()
            and all((self.stage.workspace / f"approved_{n.lower()}/workspace_state.json").is_file()
                    and (self.stage.path / f"review_{n.lower()}/out/decision.json").is_file()
                    for n in names)
        )
        if post_integration_ready:
            self.stage.role("review_iline", config.lead, reviewer=True, **self.role_options)
            self.trials = list(self.stage.prior_telemetry.get("assembly_trials") or [])
            self.merges = list(self.stage.prior_telemetry.get("merges") or [])
            prior_rounds = self.stage.prior_telemetry.get("rounds") or {}
            for name in names:
                ws = self.stage.role(f"ws_{name.lower()}", config.worker, **self.role_options)
                rv = self.stage.role(f"review_{name.lower()}", config.reviewer, reviewer=True, **self.role_options)
                pre_approved = staged_json(self.stage.workspace / f"approved_{name.lower()}/workspace_state.json", self.stage.workspace)
                dec = reviewer_decision(rv, "")
                prior_meta = prior_rounds.get(name) if isinstance(prior_rounds.get(name), dict) else {}
                if dec["disposition"] == "adopt":
                    cand_ws = role_staged_json(ws, ws.cwd / "workspace_state.json")
                    approved = strip_cot(cand_ws) if config.cot_strip_and_python_gate else cand_ws
                else:
                    approved = strip_cot(pre_approved) if config.cot_strip_and_python_gate else pre_approved
                self.records[name] = {
                    "worker": ws, "reviewer": rv, "prompt": "", "approved": approved,
                    "provisional": False, "rounds": list(prior_meta.get("rounds") or []),
                    "integration_disposition": prior_meta.get("integration_disposition") or dec,
                }
            self.integration = {**(self.stage.prior_telemetry.get("integration") or {}), "repaired_workers": list(names)}
            state = self.assemble()
            self.check_assembly(state)
        else:
            briefs = {name: short_text(self.lead.out / f"brief_{name}.md", self.lead.cwd) for name in names}
            # Each concurrent branch owns a separate worker and reviewer workspace.
            with ThreadPoolExecutor(max_workers=self.parallel) as pool:
                futures = {name: pool.submit(self.worker, name, briefs[name]) for name in names}
                for name in names:
                    self.records[name] = futures[name].result()
            state = self.assemble()
            if config.iline_assembly:
                initial = self.check_assembly(state)
                reviewer = self.stage.role("review_iline", config.lead, reviewer=True, **self.role_options)
                decision = review_state(reviewer, None, state, precheck=initial)
                self.integration = decision
                if decision["disposition"] == "return":
                    self.integration["repaired_workers"] = self.route_repairs(decision)
                    state = self.assemble()
                    self.check_assembly(state)
        override_path = self.lead.out / "lead_override.json"
        override_path.unlink(missing_ok=True)
        prompt = author_prompt(self.lead, config, "final assembly and structural validation",
                               extra=(f"Start with the merged state and {self.lead.inbox / 'merge_report.json'}. "
                                      "Resolve qualified ID conflicts and fill action and root keys. Keep reviewed process payloads "
                                      "by default; if you must directly fix an obvious binding or unit slip during assembly, write an "
                                      f"audited JSON {{\"override_reason\":\"...\",\"overridden_processes\":[\"...\"]}} to {override_path}. "
                                      "Preserve held branches as unresolved."))
        if self.registry:
            prompt += (" Keep the shared registry service identities. Do not introduce duplicate shared utility definitions. "
                       f"Registry: {self.registry}.")
        def assembly_constraints(candidate):
            approved = state["processes"]
            unknown = sorted(id for id, node in candidate["processes"].items()
                             if id not in approved or strip_cot(node) != strip_cot(approved[id]))
            overridden_ids = set()
            if override_path.is_file():
                try:
                    ov = role_staged_json(self.lead, override_path, output=True)
                except (OSError, ValueError, TypeError):
                    ov = {}
                reason = str(ov.get("override_reason") or "").strip() if isinstance(ov, dict) else ""
                procs = ov.get("overridden_processes") if isinstance(ov, dict) else None
                if reason and isinstance(procs, list) and all(isinstance(x, str) for x in procs):
                    overridden_ids = set(procs)
                    audit = {"phase": "final_assembly", "override_reason": reason[:500],
                             "overridden_processes": sorted(overridden_ids)}
                    if audit not in self.lead_overrides:
                        self.lead_overrides.append(audit)
            unapproved = sorted(set(unknown) - overridden_ids)
            issues = [f"Restore reviewed process payloads for {', '.join(unapproved)} (or record lead_override.json)"] if unapproved else []
            if self.registry:
                shared = self.records["shared"]["approved"] or empty()
                shared_ids = set(shared["processes"])
                frozen = {(e["consumer"], e["exchange"], e["provider"]) for e in state["E_bind"]
                          if e["consumer"] in shared_ids and e["consumer"] not in overridden_ids}
                observed = {(e["consumer"], e["exchange"], e["provider"]) for e in candidate["E_bind"]
                            if e["consumer"] in shared_ids and e["consumer"] not in overridden_ids}
                if registry_entries(candidate, self.stage.spec["M_shared"]) != registry_entries(shared, self.stage.spec["M_shared"]) or frozen != observed:
                    issues.append("Restore the frozen shared provider identities and bindings")
            return issues

        final, missing = complete_export(self.lead, prompt, constraints=assembly_constraints)
        return final, missing

    def telemetry(self, prices):
        sessions = [role.metering(prices) for name, role in sorted(self.stage.roles.items())]
        known = [row["estimated_api_cost_usd"] for row in sessions if row["estimated_api_cost_usd"] is not None]
        opened = [row for row in sessions if row["turn_count"]]
        unique_sessions = sum(len({t.get("session_id") for t in row["turns"] if t.get("session_id")} |
                                  ({row["session_id"]} if row["session_id"] else set())) for row in sessions)
        return {"sessions": sessions, "sessions_created": unique_sessions,
                "turn_count": sum(row["turn_count"] for row in sessions),
                "dsh_effort": self.stage.dsh_effort,
                "dsh_admissions": self.stage.dsh_admissions,
                "tokens": {key: sum(row["tokens"][key] for row in sessions) for key in RAW_METER},
                "estimated_api_cost_usd": sum(known) if known and all(r["estimated_api_cost_usd"] is not None for r in opened) else None,
                "metering_complete": bool(opened) and all(row["metering_complete"] for row in opened),
                "reference_rates_per_million": prices,
                "shared_signoff": self.shared_signoff,
                "lead_overrides": self.lead_overrides,
                "rounds": {name: {"accepted": record["approved"] is not None, "rounds": record["rounds"],
                                  "integration_disposition": record.get("integration_disposition")}
                           for name, record in sorted(self.records.items())},
                "assembly_trials": self.trials, "integration": self.integration, "brief_nudge": getattr(self, "brief_nudge", None), "merges": self.merges}

    def close(self):
        for role in self.stage.roles.values():
            role.close()


def price_table(path):
    prices = load(path) if path else PRICES
    for model in (MODELS["Codex"], MODELS["DSH"], *([MODELS["Devin"]] if MODELS["Devin"] in prices else [])):
        for key in ("input", "cached_input", "output"):
            value = prices[model][key]
            require(type(value) in (float, int) and 0 <= value < 100000, f"Invalid price for {model}/{key}")
    return prices


def select_configs(value):
    if value.upper() == "ALL":
        return list(CONFIGS)
    names = list(dict.fromkeys(x.strip() for x in value.split(",") if x.strip()))
    require(bool(names) and not set(names) - CONFIGS.keys(), "Unknown or empty --configs selection")
    return names


def prepare_suite(path, dry):
    base = (DRY_STAGE_ROOT if dry else STAGE_ROOT).resolve()
    path = Path(path or base / utc_id("dry" if dry else "suite")).expanduser()
    resolved = path.resolve()
    require(not path.is_symlink() and resolved.parent == base and ID.fullmatch(resolved.name)
            and resolved.name not in (".", ".."), f"Suite must be a direct child of {base}")
    resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    return resolved


def verify_vault(views, capsule):
    vault = load(views / "private_eval/references.json")
    require(Path(vault["capsule"]).resolve() == capsule, "The public view was exported for a different capsule")
    for entry in vault["files"]:
        require(sha((capsule / entry["path"]).read_bytes()) == entry["sha256"], "Evaluator source changed after export")
    return verify(views / "public_task")


def outputs_summary(directory, selection):
    rows = {}
    for config in CONFIGS:
        path = directory / config
        meta = path / "telemetry.json"
        primary = path / "metrics_open.json"
        if primary.is_file():
            opened, strict, telemetry = load(primary), load(path / "metrics_strict.json"), load(meta)
            fields = ("VSCR_topo", "VSCR_wt", "Action-Macro-F1", "L1_pass_rate", "SDR", "HFR",
                      "Max_Sys_RE", "Max_Log10_Err", "Max_SubDemand_RE", "Max_SubDemand_Log10_Err")
            rows[config] = {"status": "completed", "open": {k: opened[k] for k in fields},
                            "strict": {k: strict[k] for k in fields},
                            "sessions": telemetry["sessions_created"], "turns": telemetry["turn_count"],
                            "tokens": telemetry["tokens"], "estimated_api_cost_usd": telemetry["estimated_api_cost_usd"],
                            "metering_complete": telemetry["metering_complete"],
                            "unfilled": telemetry.get("unfilled", {})}
        elif meta.is_file():
            row = load(meta)
            rows[config] = {**{key: row.get(key) for key in
                               ("status", "error", "tokens", "estimated_api_cost_usd", "metering_complete")},
                            "sessions": row.get("sessions_created")}
    atomically(directory / "summary.json", {"suite_id": directory.name, "requested_configs": selection, "configs": rows})
    markdown = [f"# SCM live suite {directory.name}", "", "## Open scoring", "",
                "| Configuration | Status | VSCR topo | VSCR wt | Action Macro-F1 | SDR | HFR | Max Sys-RE | Max SubDemand-RE | Sessions | Estimated API cost |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    keys = ("VSCR_topo", "VSCR_wt", "Action-Macro-F1", "SDR", "HFR", "Max_Sys_RE", "Max_SubDemand_RE")
    def fmt(value):
        return "—" if value is None else f"{value:.6g}"
    for name, row in rows.items():
        markdown.append("| " + " | ".join((name, row["status"], *(fmt(row.get("open", {}).get(k)) for k in keys),
                         fmt(row.get("sessions")), fmt(row.get("estimated_api_cost_usd")))) + " |")
    markdown += ["", "## Strict scoring appendix", "",
                 "| Configuration | VSCR topo | VSCR wt | Action Macro-F1 | SDR | HFR | Max Sys-RE | Max SubDemand-RE |",
                 "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, row in rows.items():
        if "strict" in row:
            markdown.append("| " + " | ".join((name, *(fmt(row["strict"].get(k)) for k in keys))) + " |")
    markdown += ["", "Costs use reference token rates. Partial native metering is identified in the telemetry.", ""]
    write_text(directory / "summary.md", "\n".join(markdown))


def score(capsule, submission, folder):
    for mode in ("strict", "open"):
        argv = [sys.executable, str(ROOT / "evaluate_capsule.py"), "--capsule", str(capsule),
                "--submission", str(submission), *(["--open-eval"] if mode == "open" else [])]
        result = run_child(argv, cwd=ROOT, env=platform_env(folder), timeout=90)
        require(result.returncode == 0, f"Evaluator failed in {mode} mode: {result.stderr[-2000:]}")
        atomically(folder / f"metrics_{mode}.json", json.loads(result.stdout))


def live(args, suite, names, public, capsule):
    prices = price_table(args.price_table)
    destination = ROOT / "out/live_runs" / suite.name
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    failures = []
    for name in names:
        out = destination / name
        if (out / "metrics_open.json").is_file():
            require(args.resume, f"{name} already completed. Use --resume to continue this suite.")
            print(f"{name}: resumed, completed metrics retained", flush=True)
            outputs_summary(destination, names)
            continue
        folder = suite / name
        prior_tel = None
        reuse_stage = False
        if folder.exists() or out.exists():
            require((args.resume or args.resume_in_place) and not folder.is_symlink() and not out.is_symlink(),
                    f"{name} has a partial run. Use --resume to preserve and retry it.")
            if args.resume_in_place and folder.is_dir():
                reuse_stage = True
                if (out / "telemetry.json").is_file():
                    prior_tel = load(out / "telemetry.json")
                out.mkdir(mode=0o700, exist_ok=True)
            else:
                if folder.exists():
                    folder.rename(suite / utc_id(name + "-previous"))
                if out.exists():
                    out.rename(destination / utc_id(name + "-previous"))
                out.mkdir(mode=0o700)
        else:
            out.mkdir(mode=0o700)
        pipeline = None
        try:
            stage = Stage(suite, name, public, reuse=reuse_stage, prior_telemetry=prior_tel,
                          dsh_effort=args.dsh_effort)
            stage.polite_dsh = args.polite_dsh or "DSH" in (CONFIGS[name].lead, CONFIGS[name].worker, CONFIGS[name].reviewer)
            pipeline = Pipeline(stage, CONFIGS[name], args.max_parallel_workers, {
                "timeout": args.turn_timeout, "codex_bin": args.codex_bin, "dsh_bin": args.dsh_bin},
                reuse_stage=reuse_stage)
            submission, missing = pipeline.execute()
            atomically(out / "submission.json", submission)
            telemetry = {**pipeline.telemetry(prices), "status": "completed", "configuration": asdict(CONFIGS[name]),
                         "submission_sha256": sha((out / "submission.json").read_bytes()), "unfilled": missing,
                         "stage": str(stage.path)}
            atomically(out / "telemetry.json", telemetry)
            score(capsule, out / "submission.json", out)
            print(f"{name}: completed open and strict scoring", flush=True)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            detail = {"status": "failed", "error": str(exc)[:2500], "configuration": asdict(CONFIGS[name])}
            atomically(out / "telemetry.json", (pipeline.telemetry(prices) if pipeline else {}) | detail)
            failures.append(name)
            print(f"{name}: {detail['error']}", file=sys.stderr, flush=True)
        finally:
            if pipeline:
                pipeline.close()
            outputs_summary(destination, names)
    require(not failures, "Live suite has failed configurations: " + ", ".join(failures))


def synthetic_state(id, amount, output="65ec3424", upstream="455f0ef5", unit="MJ", provider="c9f5d7be"):
    state = empty()
    state["processes"][id] = {"id": id, "name": "Dry check exchange", "role": "bridge",
        "basis": "test basis", "method": "test method", "evidence": ["fixture"],
        "reference": {"flow": output, "unit": unit, "amount": amount},
        "inputs": {"upstream": {"flow": upstream, "unit": unit, "amount": amount}},
        "biosphere": {}, "physical": {}}
    state["E_bind"].append({"consumer": id, "exchange": "upstream", "provider": provider})
    return state


def dry_check(suite, names, public):
    stages, prompt_hashes = [], {}
    for name in names:
        config = CONFIGS[name]
        stage = Stage(suite, name, public)
        stages.append(stage)
        lead = stage.role("lead", config.lead)
        prompts = {"lead": brief_prompt(lead, config) if config.worker else
                   author_prompt(lead, config, "all demands", mapper=config.map_only)}
        if config.worker:
            names_workers = tuple(f"ws_{group.lower()}" for group in stage.groups) + (("ws_shared",) if config.single_writer else ())
            for worker in names_workers:
                role = stage.role(worker, config.worker)
                prompts[worker] = author_prompt(role, config, worker)
        if config.worker or config.map_only:
            reviewer = stage.role("review_dry", config.reviewer or "DSH", reviewer=True)
            prompts["reviewer"] = review_prompt(reviewer, reviewer.inbox / "fixture.json", "dry-digest",
                                               config.cot_strip_and_python_gate)
        if config.iline_assembly:
            reviewer = stage.role("review_iline", config.lead, reviewer=True)
            prompts["iline"] = review_prompt(reviewer, reviewer.inbox / "fixture.json", "dry-digest", integration=True)
        for key, prompt in prompts.items():
            require(str(stage.public) in prompt, "Prompt lost the staged public path")
            prompt_hashes[f"{name}/{key}"] = sha(prompt.encode())
        for role in stage.roles.values():
            if role.host == "DSH":
                role.id = "dry-sid"
                require(role.argv()[role.argv().index("--session-id")+1] == "dry-sid", "DSH lost its continuation ID")
                role.id = None
            elif role.host == "Devin":
                require(role.argv()[-3:] == ["acp","--model",MODELS["Devin"]] and "--config" in role.argv(), "Devin model pin missing")
            else:
                require("--stdio" in role.argv() and "shell_tool" not in role.argv(), "Codex native shell command changed")
    stage = stages[0]
    if len(stages) == 1:
        peer = suite / "dry_sibling"
        peer.mkdir()
        blocked_peer = peer / "sentinel.txt"
        blocked_peer.write_text("other configuration")
    else:
        blocked_peer = stages[-1].public / "task_spec.json"
    merged_to = stage.role("dry_merge", "DSH")
    fixture_roles = [stage.role(f"dry_worker_{i}", "DSH") for i in range(2)]
    read_only = stage.role("dry_isolated_review", "DSH", reviewer=True)
    end_flows = {row["flow"] for group in stage.spec["f_star"].values() for row in group}
    providers = stage.database["processes"]
    bridge = next((ref["flow"], ref["flow"], ref["unit"], name) for name, node in providers.items()
                  if (ref := node["reference"])["flow"] not in end_flows)
    for i, worker in enumerate(fixture_roles, 1):
        state = synthetic_state("bridge", str(i), *bridge)
        atomically(worker.cwd / "workspace_state.json", state)
        result = cli(stage, worker.cwd, "validate-syntax", options=("--map-only",))
        require(result["valid"], "Copied offline CLI rejected the public 1:1 mapping fixture")
    first = cli(stage, merged_to.cwd, "merge-workspaces", *(w.cwd for w in fixture_roles))
    second = cli(stage, merged_to.cwd, "merge-workspaces", *(w.cwd for w in reversed(fixture_roles)))
    state = read_state(merged_to)
    require(first == second and first["processes"] == 2 and first["conflicts"]
            and {e["consumer"] for e in state["E_bind"]} == set(state["processes"]), "Merge lost a distinct author or binding")
    negative = synthetic_state("bridge", "1", *bridge)
    negative["processes"]["bridge"]["inputs"]["second"] = negative["processes"]["bridge"]["inputs"]["upstream"]
    require(mode_errors(negative, stage.spec, stage.database, map_only=True)
            and mode_errors(negative, stage.spec, stage.database, shared_registry=True, reserved_shared_ids={"bridge"}), "Role constraints missed a prohibited edit")
    registry = stage.contracts / "dry_registry.json"
    atomically(registry, {"services": {next(iter(stage.spec["M_shared"])): [{"id": "bridge"}]}})
    collision = synthetic_state("bridge", "1", *bridge)
    collision["processes"]["bridge"]["reference"]["flow"] = sorted(end_flows)[0]
    atomically(fixture_roles[0].cwd / "workspace_state.json", collision)
    guard = cli(stage, fixture_roles[0].cwd, "validate-syntax", options=("--shared-registry", str(registry)))
    require(not guard["valid"] and len(guard["errors"]) == 2, "Shared registry did not reserve the process ID and its bindings")

    exporter = stage.role("dry_export", "Codex")
    turns = []
    def scripted_export(prompt):
        turns.append(prompt)
        path = exporter.cwd / "workspace_state.json"
        if len(turns) == 1:
            write_text(path, "{")
        else:
            atomically(path, empty())
            cli(stage, exporter.cwd, "export-submission", options=("--map-only",))
    exporter.turn = scripted_export
    repaired, _ = complete_export(exporter, "Dry mapping fixture", mapper=True)
    require(repaired == empty() and len(turns) == 2 and "Cannot read submission" in turns[1],
            "Malformed submission did not trigger same-session continuation")
    brief_lead = stage.role("dry_brief_lead", "DSH")
    brief_lead.id = "dry-lead-thread"
    brief_turns = []

    def scripted_briefs(prompt):
        brief_turns.append((brief_lead.id, prompt))
        if len(brief_turns) == 1:
            raise TimeoutError("dry timeout")
        for group in stage.groups:
            write_text(brief_lead.out / f"brief_{group}.md", "Slice the whole demand route.")

    brief_lead.turn = scripted_briefs
    state = collect_briefs(brief_lead, CONFIGS["P4_Hetero"])
    require(state == {"nudged": True, "initial_timeout": True, "missing_after": []}
            and [id for id, _ in brief_turns] == ["dry-lead-thread"] * 2
            and "[Lead Perspective Drift Check]" in brief_turns[1][1], "Lead nudge lost its persistent session")
    extension = stage.role("dry_direct_provider", "DSH")
    matching = next(((name, id) for name, service in stage.spec["M_shared"].items()
                     for id, node in providers.items() if node["reference"]["flow"] in service["flows"]), None)
    if matching:
        service, id = matching
        atomically(extension.out / "shared_direct.json", {service: id})
        choices, errors = direct_candidates(extension, "shared_direct.json")
        require(not errors and registry_entries(empty(), stage.spec["M_shared"], choices)[service]
                == [{"id": id, "reference": providers[id]["reference"], "direct": True}],
                "Exact public D0 provider did not enter the service registry")

    declaration_role = stage.role("dry_declaration", "DSH")
    checkpoint = stage.spec["candidate_checkpoints"][0]
    sources = sorted(stage.catalog)[:2]
    declaration = {"type": "Horizon", "owner": stage.spec["provider_roles"][0], "boundary": "Dry syntax fixture."}
    cli_base = [sys.executable, str(stage.bin / "offline_lca_cli.py"), "--public-dir", str(stage.public),
                "--workspace", str(declaration_role.cwd)]
    for source, accepted in ((sources[0], True), (sources, True),
                             (" and ".join([sources[0], sources[-1]]), False), (sources[0] + ": prose", False),
                             ([sources[0], "absent-evidence-id"], False), ([], False)):
        row = dict(declaration, source=source)
        result = run_child([*cli_base, "declare-boundary", checkpoint], cwd=declaration_role.cwd,
                           env=platform_env(declaration_role.tmp), timeout=15, prompt=json.dumps(row))
        require((result.returncode == 0) == accepted and (accepted or checkpoint in result.stderr),
                "Declaration action did not enforce the exact evidence ID enum")
    require(cli(stage, declaration_role.cwd, "validate-syntax")["valid"], "Exact source list was not retained")
    cli(stage, declaration_role.cwd, "export-submission")
    authored = synthetic_state("fixture-owner", "1", *bridge)
    authored["declarations"][checkpoint] = dict(declaration, owner="fixture-owner", source=sources)
    atomically(declaration_role.cwd / "workspace_state.json", authored)
    require(cli(stage, declaration_role.cwd, "validate-syntax")["valid"], "An authored process owner was rejected")
    cli(stage, declaration_role.cwd, "export-submission")
    for field, value in (("source", sources[0] + ": prose"), ("owner", "Conventional author"), ("owner", "")):
        invalid = empty()
        invalid["declarations"][checkpoint] = dict(declaration, source=sources[0])
        invalid["declarations"][checkpoint][field] = value
        atomically(declaration_role.cwd / "workspace_state.json", invalid)
        validation = cli(stage, declaration_role.cwd, "validate-syntax")
        require(not validation["valid"] and any(checkpoint in error and field in error for error in validation["errors"]),
                f"Invalid {field} passed structural validation")
        result = run_child([*cli_base, "export-submission"], cwd=declaration_role.cwd,
                           env=platform_env(declaration_role.tmp), timeout=15)
        require(result.returncode != 0 and checkpoint in result.stderr and field in result.stderr,
                f"Invalid {field} was exported")
    events = [
        {"type": "session", "sessionId": "dry-id", "cwd": str(merged_to.cwd)},
        {"type": "status", "phase": "step_end", "step": 1, "usage": {"inputTokens": 100, "cacheReadTokens": 20,
          "cacheWriteTokens": 5, "outputTokens": 30, "totalTokens": 130}},
        {"type": "status", "phase": "step_end", "step": 2, "usage": {"inputTokens": 30, "outputTokens": 8, "totalTokens": 38}},
        {"type": "final", "sessionId": "dry-id", "reason": {"kind": "completed"}, "text": "fixture"},
    ]
    sid, _, measured, observed = dsh_result(events, "dry-id", merged_to.cwd, 0)
    require(observed and sid == "dry-id" and measured["input_tokens"] == 130
            and measured["cache_write_tokens"] == 5 and measured["total_tokens"] == 168, "DSH NDJSON metering")
    class FakeRPC:
        def __init__(self):
            self.thread_ids = []
        def call(self, method, params):
            require(method == "turn/start" and params["sandboxPolicy"] == {"type": "dangerFullAccess"}
                    and params["effort"] == "xhigh", "Codex native turn policy")
            self.thread_ids.append(params["threadId"])
            return {"turn": {"id": str(len(self.thread_ids)), "status": "inProgress"}}
        def until(self, predicate):
            turn = str(len(self.thread_ids))
            require(not predicate({"method": "thread/tokenUsage/updated", "params": {"threadId": "thread-fixture",
                "turnId": turn, "tokenUsage": {"last": {"inputTokens": 100, "cachedInputTokens": 20,
                "outputTokens": 50, "totalTokens": 150, "reasoningOutputTokens": 15}}}}), "Usage is not a terminal event")
            require(predicate({"method": "turn/completed", "params": {"threadId": "thread-fixture",
                "turn": {"id": turn, "status": "completed", "items": [{"type": "agentMessage", "text": "done"}]}}}),
                "Terminal fixture was not observed")
    rpc = FakeRPC()
    for _ in range(2):
        phrase, counts, observed = codex_turn(rpc, "thread-fixture", "offline fixture")
        require(phrase == "done" and counts["reasoning_tokens"] == 15 and observed
                and abs(estimate(counts, PRICES[MODELS["Codex"]]) - .000705) < 1e-12, "Codex meter or estimate")
    require(rpc.thread_ids == ["thread-fixture"] * 2, "Codex thread identity did not persist")
    packet, digest = immutable(read_only.inbox, "dry", canonical({"quantity": "5/2"}))
    script = read_only.out / "check.py"
    write_text(script, "assert Fraction(packet['quantity']) * 2 == 5\nprint('verified ratio')\n")
    policy = seatbelt_policy(stage, read_only)
    require(all(str(p) in policy for p in (HTAM, BRAIN, DRY_STAGE_ROOT, stage.public, read_only.out)),
            "Seatbelt policy omits a protected or admitted path")
    kernel = "policy_generated"
    if SEATBELT.is_file():
        probe = """from pathlib import Path
import sys
public, packet, *blocked = map(Path, sys.argv[1:])
assert public.read_bytes() and packet.read_bytes()
for path in blocked[:-3]:
    try:
        path.read_bytes()
    except PermissionError:
        pass
    else:
        raise AssertionError(str(path))
for path in blocked[-3:-1]:
    try:
        path.write_text('forbidden')
    except PermissionError:
        pass
    else:
        raise AssertionError(str(path))
blocked[-1].write_text('review output')
"""
        cmd = wrapped(stage, read_only, [sys.executable, "-c", probe, stage.public / "task_spec.json", packet,
            ROOT / "README.md", HTAM / "README.md", WORKBENCH / "README.md", blocked_peer, fixture_roles[0].cwd / "workspace_state.json",
            stage.public / "guard_probe", read_only.inbox / "guard_probe", read_only.out / "guard_probe"], check_only=True)
        ran = run_child(cmd, cwd=read_only.cwd, env=platform_env(read_only.tmp), timeout=12)
        if ran.returncode == 0:
            receipt = trusted_local_check(read_only, packet, digest)
            require(receipt and "verified ratio" in receipt["stdout"], "Isolated standalone quantitative check failed")
            kernel = "kernel_verified"
        elif "sandbox_apply" in ran.stderr and "Operation not permitted" in ran.stderr:
            kernel = "policy_generated_outer_sandbox_disallows_nesting"
        else:
            raise ValueError(f"Seatbelt probe failed: {ran.stderr[-3000:]}")
    result = {"status": "passed", "configs": names, "session_launches": 0, "estimated_api_cost_usd": 0,
              "policy": kernel, "prompt_hashes": prompt_hashes, "merge_conflicts": first["conflicts"],
              "protocol_fixtures": ["Codex", "DSH"], "lead_nudge_fixture": state,
              "declaration_enum_fixture": "passed", "direct_service_registry_fixture": bool(matching)}
    atomically(suite / "dry_check.json", result)
    print(f"Dry check passed for {len(names)} configurations and {len(prompt_hashes)} prompts. "
          f"Seatbelt {kernel}. No model subprocesses launched. $0. Artifact {suite / 'dry_check.json'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capsule", type=Path, default=ROOT / "capsule_v1")
    parser.add_argument("--views-dir", "--work-views", type=Path, default=ROOT / "work_views")
    parser.add_argument("--configs", default=",".join(DEFAULT_CONFIGS))
    parser.add_argument("--suite-dir", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--resume-in-place", action="store_true")
    parser.add_argument("--max-parallel-workers", type=int, default=3, choices=range(1, 4))
    parser.add_argument("--turn-timeout", type=int, default=900)
    parser.add_argument("--dsh-effort", default="high", choices=("high",))
    parser.add_argument("--price-table", type=Path)
    parser.add_argument("--codex-bin")
    parser.add_argument("--dsh-bin")
    parser.add_argument("--polite-dsh", action="store_true")
    parser.add_argument("--dry-check", action="store_true")
    args = parser.parse_args()
    try:
        require(args.turn_timeout > 0, "--turn-timeout must be positive")
        capsule, views = args.capsule.resolve(), args.views_dir.resolve()
        names = select_configs(args.configs)
        if not args.dry_check and any("DSH" in (CONFIGS[n].lead, CONFIGS[n].worker, CONFIGS[n].reviewer) for n in names):
            require(args.max_parallel_workers == 1 and args.dsh_effort == "high", "DSH requires one worker and high effort")
        suite = prepare_suite(args.suite_dir, args.dry_check)
        verify_vault(views, capsule)
        if args.dry_check:
            dry_check(suite, names, views / "public_task")
        else:
            live(args, suite, names, views / "public_task", capsule)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"SCM runner failed: {exc}\n")


if __name__ == "__main__":
    main()
