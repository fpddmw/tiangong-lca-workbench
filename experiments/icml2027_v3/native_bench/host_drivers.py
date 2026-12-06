"""Persistent host protocols and a broker that owns all offline tool effects."""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from .offline_lca_cli import READ, WRITE
from .review_bridge import sha

METERS = ("input_tokens", "cached_input_tokens", "reasoning_tokens", "output_tokens")
ALIASES = {
    "input_tokens": ("input_tokens", "inputTokens"),
    "cached_input_tokens": ("cached_input_tokens", "cachedInputTokens", "cacheReadTokens", "cachedReadTokens"),
    "reasoning_tokens": ("reasoning_tokens", "reasoningOutputTokens", "reasoningTokens", "thoughtTokens"),
    "output_tokens": ("output_tokens", "outputTokens"),
}


def usage(value):
    value = value if isinstance(value, dict) else {}
    return {key: next((value[k] for k in names if type(value.get(k)) is int and value[k] >= 0), 0)
            for key, names in ALIASES.items()}


@dataclass
class TurnReceipt:
    session_id: str
    turn: int
    value: dict
    input_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    usage_observed: bool = False


@dataclass
class SessionHandle:
    session_id: str
    role: str
    cwd: Path
    writable_roots: tuple
    tools_profile: object
    model: str
    native_id: str | None = None
    turn_count: int = 0
    receipts: list = field(default_factory=list)
    closed: bool = False
    transport: object = None

    def report(self):
        return {"session_id": self.session_id, "native_id": self.native_id, "role": self.role,
                "model": self.model, "turn_count": self.turn_count, "closed": self.closed,
                **{key: sum(getattr(row, key) for row in self.receipts) for key in METERS},
                "usage_observed_turns": sum(row.usage_observed for row in self.receipts),
                "cost_usd": (None if any(row.cost_usd is None for row in self.receipts)
                             else sum(row.cost_usd for row in self.receipts)),
                "tool_calls": dict(self.tools_profile.counts), "sandbox": self.tools_profile.sandbox.mode}


class ToolBroker:
    def __init__(self, sandbox, *, allow_authoring=True):
        self.sandbox = sandbox
        self.allow_authoring = allow_authoring
        self.counts = {}
        self.checks = {}
        self.packets = {}
        self.history = []

    def add_packet(self, path, digest):
        self.packets[digest] = Path(path)

    def _count(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1

    def cli(self, command, args=(), data=None):
        self._permit(command)
        result = self.sandbox.cli(command, args, json.dumps(data) if data is not None else None)
        self._count(command)
        return result

    def _permit(self, command):
        if command not in READ | WRITE:
            raise PermissionError("Unknown offline tool")
        if command in WRITE and not self.sandbox.writes:
            raise PermissionError("Reviewer may only read or run a local check")
        if command in {"save-process", "declare-boundary"} and not self.allow_authoring:
            raise PermissionError("Mapping-only role cannot author inventory or boundary revisions")

    def batch(self, requests):
        for row in requests:
            self._permit(row["command"])
        result = self.sandbox.cli("batch", data=json.dumps(requests))
        for row in requests:
            self._count(row["command"])
        return result

    def check_count(self, digest):
        return self.checks.get(digest, 0)

    def local_check(self, digest, source):
        path = self.packets.get(digest)
        if path is None or sha(path.read_bytes()) != digest:
            raise ValueError("Unregistered or mismatched frozen packet")
        result = self.sandbox.local_check(path, source)
        self._count("local_check_attempt")
        if result.returncode == 0:
            self._count("local_check")
            self.checks[digest] = self.check_count(digest) + 1
        return {"exit_code": result.returncode, "stdout": result.stdout[-4000:], "stderr": result.stderr[-2000:]}

    def request(self, call):
        name = call.get("tool")
        if name == "local_check":
            if self.sandbox.writes:
                raise PermissionError("Frozen packet checks are reserved for reviewers")
            return self.local_check(call["packet_sha256"], call["source"])
        return self.cli(call["command"], call.get("args", []), call.get("data")) if name == "offline_lca" else (
            {"error": "Unknown capability"})


class HostDriver:
    def __init__(self, model, prices=None, *, name=None):
        self.model = model
        self.name = name or self.__class__.__name__.removesuffix("Driver").lower()
        self.prices = (prices or {}).get(model)
        self.handles = []

    def start_session(self, role, cwd, writable_roots, tools_profile):
        cwd = Path(cwd).resolve()
        roots = tuple(Path(path).resolve() for path in writable_roots)
        if cwd != tools_profile.sandbox.workspace or set(roots) != set(tools_profile.sandbox.writes):
            raise ValueError("Host session must use its registered workspace capability")
        if role.startswith("reviewer") and roots:
            raise PermissionError("Reviewer sessions are read-only")
        handle = SessionHandle(f"{self.name}-{len(self.handles)+1:03}", role, cwd, roots, tools_profile, self.model)
        self.handles.append(handle)
        self._start(handle)
        return handle

    def _start(self, handle):
        pass

    def _estimate(self, counters, observed):
        if self.model == "mock-scripted":
            return 0.0
        if not observed or self.prices is None:
            return None
        rates = self.prices
        cached = min(counters["input_tokens"], counters["cached_input_tokens"])
        # Reasoning is reported separately. Add it only if the pricing table explicitly bills it separately.
        cost = ((counters["input_tokens"] - cached) * Decimal(str(rates["input"]))
                + cached * Decimal(str(rates["cached_input"]))
                + counters["output_tokens"] * Decimal(str(rates["output"]))
                + counters["reasoning_tokens"] * Decimal(str(rates.get("reasoning_additional", 0))))
        return float(cost / 10**6)

    def send_turn(self, handle, message):
        if handle.closed or not any(item is handle for item in self.handles):
            raise ValueError("Inactive or foreign session handle")
        native_id, value, measured = self._turn(handle, message)
        if not native_id or (handle.native_id is not None and native_id != handle.native_id):
            raise RuntimeError("Native host did not continue the registered session")
        handle.native_id = native_id
        handle.turn_count += 1
        counters = usage(measured)
        receipt = TurnReceipt(handle.session_id, handle.turn_count, value, **counters,
                              cost_usd=self._estimate(counters, measured is not None),
                              usage_observed=measured is not None)
        handle.receipts.append(receipt)
        return receipt

    def close_session(self, handle):
        if not handle.closed and handle.transport is not None:
            handle.transport.close()
        handle.closed = True


class JsonRpc:
    """Line-delimited stdio JSON-RPC used by the native hosts."""

    def __init__(self, process, callback=None, timeout=120):
        self.process = process
        self.timeout = timeout
        self.callback = callback
        self.notification_hook = None
        self.events = queue.Queue()
        self.sequence = 0
        self.notifications = []

        def read_output():
            try:
                for line in process.stdout:
                    self.events.put(json.loads(line))
            except (OSError, ValueError) as exc:
                self.events.put(exc)
            finally:
                self.events.put(None)
        self.reader = threading.Thread(target=read_output, daemon=True)
        self.reader.start()

    def send(self, value):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **value}) + "\n")
        self.process.stdin.flush()

    def receive(self, deadline):
        try:
            raw = self.events.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise TimeoutError("Native protocol timed out") from exc
        if isinstance(raw, Exception) or raw is None:
            raise RuntimeError("Native protocol closed prematurely") from raw
        if "method" in raw and "id" in raw:
            result = self.callback(raw) if self.callback else None
            self.send({"id": raw["id"], **({"result": result} if result is not None else
                       {"error": {"code": -32601, "message": "Capability is not admitted"}})})
        if self.notification_hook and "method" in raw and "id" not in raw:
            self.notification_hook(raw)
        return raw

    def call(self, method, params):
        self.sequence += 1
        id = self.sequence
        self.send({"id": id, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout
        while (raw := self.receive(deadline)).get("id") != id or "method" in raw:
            if "method" in raw and "id" not in raw:
                self.notifications.append(raw)
        if "error" in raw:
            raise RuntimeError(f"{method} failed: {raw['error']}")
        return raw.get("result") or {}

    def until(self, predicate):
        deadline = time.monotonic() + self.timeout
        seen, self.notifications = self.notifications, []
        for event in seen:
            if predicate(event):
                return
        while True:
            event = self.receive(deadline)
            if predicate(event):
                return

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class AdmittedSubprocessTransport:
    """Stdio plumbing for a caller-provided model-only launch boundary.

    prepare(argv, handle, protocol) returns (wrapped argv, restricted environment).
    The wrapper must isolate host-side built-ins and provide a separately authorized
    model transport. Offline role tools run only through ToolBroker.
    """

    def __init__(self, prepare):
        self.prepare = prepare

    def __call__(self, argv, handle, protocol, prompt=None):
        command, environment = self.prepare(tuple(argv), handle, protocol)
        if not command or not isinstance(environment, dict):
            raise ValueError("Approved command and restricted environment are required")
        if protocol == "dsh-jsonl":
            result = subprocess.run(command, cwd=handle.cwd, env=environment, input=prompt, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=False)
            if result.returncode != 0:
                raise RuntimeError(f"DSH transport exited with status {result.returncode}")
            return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        def respond(request):
            params = request.get("params", {})
            if protocol == "acp" and request["method"] == "session/request_permission":
                return {"outcome": {"outcome": "cancelled"}}
            if protocol == "json-rpc" and request["method"] == "item/tool/call":
                try:
                    result = handle.tools_profile.request(params.get("arguments", {}) | {"tool": params["tool"]})
                    return {"success": True, "contentItems": [{"type": "inputText", "text": json.dumps(result)}]}
                except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
                    return {"success": False, "contentItems": [{"type": "inputText", "text": str(exc)}]}
            return None

        process = subprocess.Popen(command, cwd=handle.cwd, env=environment, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        return JsonRpc(process, callback=respond)


class NativeDriver(HostDriver):
    """A trusted caller must supply a transport launcher with out-of-band model isolation."""

    def __init__(self, model, *, prices=None, launcher=None, name=None):
        super().__init__(model, prices, name=name)
        self.launcher = launcher

    def admission(self):
        if self.launcher is None:
            raise RuntimeError("Native launch requires a separately isolated, explicitly admitted transport")
        return self.launcher

    def send_turn(self, handle, message):
        commands = READ | (WRITE if handle.writable_roots else set())
        if not handle.tools_profile.allow_authoring:
            commands -= {"save-process", "declare-boundary"}
        receipt = super().send_turn(handle, {**message, "role": handle.role, "offline_commands": sorted(commands),
            "tool_protocol": ("Return JSON with tool_calls to request offline tools. Each offline_lca call has "
                              "tool, command, args, and optional data. A reviewer local_check call has tool, "
                              "packet_sha256, and source. Return a JSON disposition or phase result when done.")})
        for _ in range(6):
            if "tool_results" not in receipt.value:
                return receipt
            receipt = super().send_turn(handle, {
                "phase": "offline_tool_results", "continuing_phase": message.get("phase"),
                "results": receipt.value["tool_results"],
                "instruction": "Continue the same task using these tool results. Return a JSON decision or scoped tool calls.",
            })
        if "tool_results" in receipt.value:
            raise RuntimeError("Bounded offline tool continuation exhausted")
        return receipt

    @staticmethod
    def interpret(handle, text):
        try:
            value = json.loads(text)
        except (ValueError, TypeError):
            return {"text": text}
        if not isinstance(value, dict):
            return {"text": text}
        if "tool_calls" in value:
            results = []
            if not isinstance(value["tool_calls"], list):
                raise ValueError("tool_calls must be an array")
            for call in value["tool_calls"][:30]:
                try:
                    results.append(handle.tools_profile.request(call))
                except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
                    results.append({"error": str(exc)})
            value["tool_results"] = results
        return value


class CodexDriver(NativeDriver):
    def __init__(self, model="gpt-6.2-sol", effort="xhigh", binary="codex", **kw):
        if model != "gpt-6.2-sol":
            raise ValueError("Codex model must be exactly gpt-6.2-sol")
        super().__init__(model, **kw)
        self.effort, self.binary = effort, binary

    def command(self):
        features = ("shell_tool", "unified_exec", "multi_agent", "apps", "plugins", "hooks", "browser_use",
                    "computer_use", "image_generation", "view_image", "skill_search", "goals", "code_mode_host")
        return [self.binary, "app-server", "--stdio", "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0",
                *(value for name in features for value in ("--disable", name))]

    def _start(self, handle):
        rpc = self.admission()(self.command(), handle, "json-rpc")
        handle.transport = rpc
        try:
            rpc.call("initialize", {"clientInfo": {"name": "scm_native_bench", "version": "1.0"}})
            rpc.send({"method": "initialized"})
            response = rpc.call("thread/start", {"model": self.model, "cwd": str(handle.cwd), "ephemeral": False,
                "sandbox": "read-only", "approvalPolicy": "never", "config": {"web_search": "disabled", "mcp_servers": {}}})
            if response.get("model") != self.model or response.get("cwd", str(handle.cwd)) != str(handle.cwd):
                raise RuntimeError("Codex did not confirm the pinned model and role cwd")
            handle.native_id = response["thread"]["id"]
        except BaseException:
            self.close_session(handle)
            raise

    def _turn(self, handle, message):
        rpc, tid = handle.transport, handle.native_id
        row = rpc.call("turn/start", {"threadId": tid, "model": self.model, "effort": self.effort,
                                     "input": [{"type": "text", "text": json.dumps(message)}],
                                     "sandboxPolicy": {"type": "readOnly", "networkAccess": False}})["turn"]
        turn, parts, counters = row["id"], [], None
        terminal = row if row.get("status") == "completed" else None

        def observe(event):
            nonlocal terminal, counters
            p = event.get("params", {})
            if p.get("threadId", tid) != tid:
                return False
            if event.get("method") == "thread/tokenUsage/updated" and p.get("turnId") == turn:
                counters = p.get("tokenUsage", {}).get("last")
            if event.get("method") == "item/completed" and p.get("turnId") == turn:
                item = p.get("item", {})
                if item.get("type") == "agentMessage":
                    parts.append(item.get("text", ""))
            if event.get("method") == "turn/completed" and p.get("turn", {}).get("id") == turn:
                terminal = p["turn"]
                return True
            return False

        if terminal is None:
            rpc.until(observe)
        if terminal.get("status") != "completed":
            raise RuntimeError(f"Codex turn status: {terminal.get('status')}")
        if not parts:
            parts = [item.get("text", "") for item in terminal.get("items", []) if item.get("type") == "agentMessage"]
        return tid, self.interpret(handle, "".join(parts)), counters


class DSHDriver(NativeDriver):
    def __init__(self, model="deepseek", binary="dsh", **kw):
        if model != "deepseek":
            raise ValueError("DSH requires the DeepSeek host selection")
        super().__init__(model, **kw)
        self.binary = binary

    def _start(self, handle):
        self.admission()

    def _turn(self, handle, message):
        args = [self.binary, "--profile", "headless", "--json", "--permission-mode", "read-only",
                "--approval-policy", "never"]
        if handle.native_id:
            args += ["--session-id", handle.native_id]
        # The admitted transport installs a tool-disabled headless profile and passes the pinned provider.
        events = self.admission()(args + ["-"], handle, "dsh-jsonl", json.dumps(message))
        opening = [row for row in events if row.get("type") == "session"]
        terminal = [row for row in events if row.get("type") in ("result", "final")]
        if len(opening) != 1 or len(terminal) != 1 or opening[0].get("cwd") != str(handle.cwd):
            raise RuntimeError("DSH did not provide a unique opening and terminal event")
        row = terminal[0]
        sid = opening[0]["sessionId"]
        if row.get("sessionId", sid) != sid or (handle.native_id is not None and handle.native_id != sid):
            raise RuntimeError("DSH session changed during continuation")
        if (row.get("status") in ("failed", "error", "interrupted") or
            row.get("reason", {}).get("kind") in ("error", "aborted")):
            raise RuntimeError(f"DSH turn status: {row.get('status')}")
        measured = row.get("usage")
        if measured is None:
            by_step = {(event.get("turn"), event.get("step")): usage(event["usage"])
                       for event in events if event.get("type") == "status" and event.get("phase") == "step_end"
                       and isinstance(event.get("usage"), dict)}
            if by_step:
                measured = {key: sum(counter[key] for counter in by_step.values()) for key in METERS}
        return sid, self.interpret(handle, row.get("result", row.get("text", ""))), measured


def devin_command(binary, model, config=None):
    if model not in {"swe-2-high", "swe-2-medium", "swe-2-max"}:
        raise ValueError("Expected an exact SWE-2 model")
    return [str(binary), *(["--config", str(config)] if config else []),
            "--permission-mode", "normal", "acp", "--model", model]


def confirm_devin_model(rpc, session, model):
    """Read back the effective standard-speed model before submitting any prompt."""
    def available(items):
        for item in items:
            if "group" in item:
                yield from available(item.get("options", []))
            else:
                yield item.get("value")
    def options():
        return {r["id"]: r for r in session.get("configOptions", [])}
    sid = session["sessionId"]
    for key, expected in (("model", model), ("thought_level", model.rsplit("-",1)[1]), ("speed", "standard")):
        opts = options()
        if key not in opts:
            if key == "model":
                raise RuntimeError("Devin omitted effective model configuration")
            continue
        option = opts[key]
        if option.get("currentValue") == expected:
            continue
        offered = set(available(option.get("options", [])))
        if key == "model" and "thought_level" in opts:
            if option.get("currentValue") in {"swe-2-high","swe-2-medium","swe-2-max"}:
                continue
            if expected not in offered:
                expected = next((v for v in ("swe-2-medium","swe-2-high","swe-2-max") if v in offered), expected)
        if expected not in offered:
            raise RuntimeError(f"Requested Devin profile unavailable: {key}={expected}")
        session = rpc.call("session/set_config_option", {"sessionId":sid, "configId":key,"value":expected})
    selected = {k:o.get("currentValue") for k,o in options().items()}
    if "thought_level" in selected and "speed" not in selected:
        offered = set(available(options()["model"].get("options", [])))
        if not offered.intersection({"swe-2-high-lightning","swe-2-medium-lightning","swe-2-max-lightning"}):
            raise RuntimeError("Devin omitted a verifiable standard-speed selection")
    actual = selected.get("model")
    if actual in {"swe-2-high","swe-2-medium","swe-2-max"} and "thought_level" in selected:
        actual = "swe-2-" + str(selected["thought_level"])
    if actual != model or selected.get("speed", "standard") != "standard":
        raise RuntimeError("Devin failed exact standard-speed SWE-2 readback")
    return {k:selected[k] for k in ("model","thought_level","speed") if k in selected}


class DevinDriver(NativeDriver):
    def __init__(self, model="swe-2-high", binary="devin", **kw):
        if model not in {"swe-2-medium", "swe-2-high", "swe-2-max"}:
            raise ValueError("Unsupported Devin SWE-2 model")
        super().__init__(model, **kw)
        self.binary = binary

    def _start(self, handle):
        rpc = self.admission()(devin_command(self.binary, self.model), handle, "acp")
        handle.transport = rpc
        try:
            rpc.call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False,
                        "writeTextFile": False}, "terminal": False}})
            result = rpc.call("session/new", {"cwd": str(handle.cwd), "mcpServers": []})
            handle.native_id = result["sessionId"]
            confirm_devin_model(rpc, result, self.model)
        except BaseException:
            self.close_session(handle)
            raise

    def _turn(self, handle, message):
        sid, rpc = handle.native_id, handle.transport
        result = rpc.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": json.dumps(message)}]})
        parts = []
        for event in rpc.notifications:
            p = event.get("params", {})
            update = p.get("update", {})
            if (p.get("sessionId") == sid and update.get("sessionUpdate") == "agent_message_chunk"
                    and update.get("content", {}).get("type") == "text"):
                parts.append(update["content"]["text"])
        rpc.notifications.clear()
        if result.get("stopReason") != "end_turn":
            raise RuntimeError(f"Devin stopped with {result.get('stopReason')}")
        return sid, self.interpret(handle, "".join(parts)), result.get("usage")


class MockScriptedDriver(HostDriver):
    def __init__(self, name, script):
        super().__init__("mock-scripted", name=name)
        self.script = script

    def _start(self, handle):
        handle.native_id = "mock-" + handle.session_id

    def _turn(self, handle, message):
        return handle.native_id, self.script(handle, message), dict.fromkeys(METERS, 0)
