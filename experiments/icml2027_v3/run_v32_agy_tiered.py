#!/usr/bin/env python3
"""Run the v3.2 AGY and P4_Tiered supplement in an independent output tree."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import uuid

from native_bench import agy_driver, live_runner as host, live_runner_v2 as v2
from native_bench.control_state import ControlLedger, check_resume_receipt, compute_run_fingerprint, sum_known_costs
from native_bench.live_exp2_runners import _cell_lock
from native_bench.live_runner_v3 import (
    ALL_HOSTS, RoleV3, StageV3, load_methods, seatbelt_v3, solve_v3, wrap_v3,
)
from native_bench.offline_lca_cli import atomically
from native_bench.v2_public_check import check as public_check
from native_bench.v32_campaign import (
    ROOT, digest, output_root, receipt_identity, run_lifecycle, sandbox_probe, stage_dir,
)
from run_campaign_v3 import verify_snapshot_manifest

COUPLED = ("H2", "H4", "H7", "H8")
TIERED = ("H1", "H2", "H3", "H4", "H7", "H8")
WORKERS = {"worker-1", "worker-2"}
MATRIX_DIR = "exp3_agy_tiered"
INLINE_TEXT = {".json", ".md", ".txt", ".py"}
INLINE_FILE_LIMIT = 60_000
INLINE_CONTEXT_LIMIT = 180_000
TIERED_EFFORTS = {"worker-1": "low", "worker-2": "low", "other": "xhigh"}

# Formal P4_Tiered receipts predate the AGY inline protocol. Bind each historical
# fingerprint to its released capsule manifest instead of hashing the AGY launcher.
TIERED_RELEASE = {
    "H1": ("5b816f9eabb0c249cc04bef8a21d652f4a8fea1e3837f9fcd29895e5aa479f57",
           "eafcbc707ac1d6c9dbb30eaf9910afeb5d68fe401cbb22874232d7e5e24c0644"),
    "H2": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276",
           "24a14db9d39e3d5b0e7b3593c8a2338c54103f6217234ef9cdd63d548a8c6bb4"),
    "H3": ("fd0c762df1824fa9bae0aeae846e1412b3cc743cf46abd71260471d9aa59d78e",
           "8fcba620e45343cffa438bae8d3b488c0903397276d4597c8f0e228a02622dae"),
    "H4": ("8d4fe236e1015ec4b86a89f360fc5cd03cecb6528467de840eaf6865ca701c03",
           "9126a0c054b05232fd0b886e43e5d67c38ae69849ea9e5873312fc79bb924074"),
    "H7": ("bbca7512b677ac34fd97a2f547c9e1b1576f9197791817ce4f2bbd9219642584",
           "a271dec13b15df14762f5bb57706ec863148bd5bac6f7885fbf777af9cb5dc47"),
    "H8": ("edfbc9523652c37d8d59bdb1fa22b1ad8022567d75dc647fc52ed7bd62176e4d",
           "22d97705e1f090c7aa97d4b150b131157cfe5628f9ad46ed3ccf7555819760c4"),
}
TIERED_METHOD_DIGEST = "577edb9f9113f90aa7f3c3c665434f85545f1ad4334d9f64215cfbad96d9c56f"

# Fix #16 formal releases, bound to their sealed capsule manifest and receipt.
AGY_FIX16_RELEASE = {
    "H2__B2+__A__AGY_Gemini__seed1": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276", "e1275c7dca29b71ba531a6d7987a686312e814e438f5d234973a20b8f2e9251d"),
    "H2__P4__A__AGY_Gemini__seed1": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276", "647dabb3c2dc9f039bc6a15e1a2386c2c0eaff58536bad6bed934687bfd78b6e"),
    "H4__B2+__A__AGY_Gemini__seed1": ("8d4fe236e1015ec4b86a89f360fc5cd03cecb6528467de840eaf6865ca701c03", "f554713802931aaa16af173bc9757c78b7090dbb21b760e85c440906039794d5"),
    "H4__P4__A__AGY_Gemini__seed1": ("8d4fe236e1015ec4b86a89f360fc5cd03cecb6528467de840eaf6865ca701c03", "39c658ae12f597ebbe93a3c6abb27138cb2053cce1342ca73da909b5cb8531da"),
    "H7__B2+__A__AGY_Gemini__seed1": ("bbca7512b677ac34fd97a2f547c9e1b1576f9197791817ce4f2bbd9219642584", "c894ce7f119d6abe4a6a137aa76bd1964e4adb35277fd0e4a4485de0d3b0fd90"),
    "H7__P4__A__AGY_Gemini__seed1": ("bbca7512b677ac34fd97a2f547c9e1b1576f9197791817ce4f2bbd9219642584", "bee43c4f212af92c0aa0ea0445b34ae5d8f04a03e403e7f7ddce126a71fbd702"),
    "H8__B2+__A__AGY_Gemini__seed1": ("edfbc9523652c37d8d59bdb1fa22b1ad8022567d75dc647fc52ed7bd62176e4d", "177a471cab5d128ad34279a659eed0274026f540d99a1053a13e69175dbceeb9"),
    "H8__P4__A__AGY_Gemini__seed1": ("edfbc9523652c37d8d59bdb1fa22b1ad8022567d75dc647fc52ed7bd62176e4d", "9ebae6afa43a6839b2feca12db5a32c788634f391c6288293b67790073a43ab0"),
    "H2__B2+__A__AGY_Opus__seed1": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276", "03ffb85ad7b9cf7e9665115c017da7a52bdeae73405844abb04cf6c414b21d4d"),
    "H2__P4__A__AGY_Opus__seed1": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276", "2a7a1653d6679b986e07c75654ce31276ef63b6ea1255eaf5f9499096df206ce"),
    "H2__Native_AGY_Opus__A__AGY_Opus__seed1": ("8c992a0b8fbadabf373327550bd26256ba89a585f43dcb779e4f580e22a2e276", "3a7c0d90e464f903eff6c62ff23ae7af0173ec5e4342337a8acb2ea401013bd1"),
    "H4__Native_AGY_Opus__A__AGY_Opus__seed1": ("8d4fe236e1015ec4b86a89f360fc5cd03cecb6528467de840eaf6865ca701c03", "19aaa10754d0b86534af3831aba64c9d4852c8430550a30365779cd4c8204497"),
}


class TieredRole(RoleV3):
    """The same pinned model with a per-role reasoning effort in turn/start."""

    effort = "low"

    def argv(self):
        return [*super().argv(), "-c", f'model_reasoning_effort="{self.effort}"']

    def _codex(self, prompt):
        if self.rpc is None:
            process = subprocess.Popen(
                wrap_v3(self.stage, self, self.argv()), cwd=self.cwd, env=host.platform_env(self.tmp, "Codex"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                bufsize=1, start_new_session=True,
            )
            self.rpc = host.JsonRpc(process, timeout=self.timeout)
            self.rpc.call("initialize", {"clientInfo": {"name": "scm_live_runner_v32", "version": "3.2"}})
            self.rpc.send({"method": "initialized"})
            requested = host.MODELS["Codex"]
            result = self.rpc.call("thread/start", {
                "cwd": str(self.cwd), "model": requested, "ephemeral": True, "sandbox": "danger-full-access",
                "approvalPolicy": "never", "config": {"web_search": "disabled", "mcp_servers": {},
                  "features": dict.fromkeys(("multi_agent", "apps", "browser_use", "computer_use",
                                             "plugins", "hooks"), False)},
            })
            if result.get("model") != requested or Path(result.get("cwd", str(self.cwd))).resolve() != self.cwd:
                raise RuntimeError("Codex did not admit the pinned model and role workspace")
            self.model_receipt = {"model": result["model"], "reasoning_effort_requested": self.effort}
            self.id = result["thread"]["id"]
        return host.codex_turn(self.rpc, self.id, prompt, effort=self.effort)


def _inline_stage_context(role):
    stage = role.stage
    stage_root = Path(stage.path).absolute()
    real_stage_root = stage_root.resolve(strict=True)
    sections = []
    size = 0

    def add(title, content, *, source=None, language=""):
        nonlocal size
        provenance = f"Capsule source: {source}\n" if source else ""
        section = f"=== {title} ===\n{provenance}```{language}\n{content}\n```"
        size += len(section) + (2 if sections else 0)
        if size > INLINE_CONTEXT_LIMIT:
            raise ValueError(f"AGY inline context exceeds {INLINE_CONTEXT_LIMIT} characters at {title}")
        sections.append(section)

    def staged_root(root):
        root = Path(root).absolute()
        relative = root.relative_to(stage_root)
        if (not relative.parts or any(part.casefold() == "private" for part in relative.parts)
                or root.resolve(strict=True) != real_stage_root / relative):
            raise PermissionError(f"Unsafe AGY inline root: {root}")
        return root

    def read_text(path, root):
        return host.read_staged_bytes(path, root, limit=INLINE_FILE_LIMIT,
                                      supervisor_root=stage_root).decode("utf-8")

    pub_dir = staged_root(stage.public)
    roots = [(pub_dir, "PUBLIC INPUT", "../public_task/", INLINE_TEXT),
             (staged_root(role.inbox), "ROLE INBOX", "in/", INLINE_TEXT)]
    if stage.registry is not None and not role.reviewer:
        try:
            registry = staged_root(stage.registry)
        except FileNotFoundError:
            pass
        else:
            roots.append((registry, "PUBLIC REGISTRY", "../registry/", {".json"}))
    for root, label, prefix, suffixes in roots:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if (path.suffix.lower() not in suffixes
                    or any(part.casefold() in {"private", "__pycache__"} for part in relative.parts)
                    or path.is_symlink() or not path.is_file()):
                continue
            source = None
            # StageV3 flattens the selected capsule phase under phase_evidence/.
            if (root == pub_dir and len(relative.parts) > 1 and relative.parts[0] == "phase_evidence"
                    and relative.parts[1] != stage.phase):
                source = (Path("../public_task/phase_evidence") / stage.phase / Path(*relative.parts[1:])).as_posix()
            add(f"{label}: {prefix}{relative.as_posix()}", read_text(path, root), source=source)

    bin_dir = staged_root(stage.bin)
    for filename, label in (("v2_public_check.py", "PUBLIC CHECKER"),
                            ("lci_dimensions.py", "DIMENSION CONVERSIONS")):
        try:
            content = read_text(bin_dir / filename, bin_dir)
        except FileNotFoundError:
            continue
        add(f"{label}: ../bin/{filename}", content, language="python")

    try:
        draft = host.role_staged_bytes(role, role.out / "submission.json", INLINE_FILE_LIMIT, output=True).decode("utf-8")
    except FileNotFoundError:
        draft = None
    if draft is not None:
        add("CURRENT DRAFT: out/submission.json", draft, language="json")
        try:
            graph = json.loads(draft)
            spec = json.loads(read_text(pub_dir / "task_spec.json", pub_dir))
            errors = public_check(graph, spec)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        else:
            add("PUBLIC CHECK RESULT (v2_public_check)", json.dumps(errors, indent=2), language="json")
    return "\n\n".join(sections)


def _extract_json_submission(text):
    if not isinstance(text, str) or not text.strip():
        return None
    fenced = re.findall(r"```(?:json)?\s*\n(.*?)\n```", text, flags=re.DOTALL | re.IGNORECASE)
    for block in reversed(fenced):
        try:
            obj = json.loads(block.strip())
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    dec = json.JSONDecoder()
    for idx in range(len(text) - 1, -1, -1):
        if text[idx] == "{":
            try:
                obj, _ = dec.raw_decode(text[idx:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


class SupplementRole(RoleV3):
    def turn(self, prompt):
        headless_inline = (
            self.actual_family in {"AGY_Gemini", "AGY_Opus"}
            and getattr(getattr(self, "driver", None), "rpc", None) is None
        )
        effective_prompt = prompt
        if headless_inline:
            ctx = _inline_stage_context(self)
            instruction = (
                "\n\nHEADLESS INLINE PROTOCOL:\n"
                "Use the inline public_task/, in/, and any current draft or public check result above. "
                "Use the inline evidence for input values, lci_dimensions.py for unit conversions, "
                "and v2_public_check.py with the task schema for validation. Before answering, "
                "check the JSON schema, input units, deliverables, and boundaries against those rules.\n"
                "Do NOT call any filesystem, shell, or web tools (write_file, edit_file, read_file, run_command, etc.).\n"
            )
            if self.native_multi_agent:
                instruction += (
                    "As native orchestrator you may reason directly or use invoke_subagent for independent checks. "
                    "Provide the relevant inline evidence and checker rules to any subagent and apply the same tool restrictions.\n"
                )
            instruction += (
                "Provide your complete JSON output object (for out/submission.json) "
                "inside a single fenced ```json ... ``` code block at the end of your final response."
            )
            effective_prompt = f"{ctx}\n\n{prompt}{instruction}" if ctx else f"{prompt}{instruction}"
        text = super().turn(effective_prompt)
        info = self.agy_traces[-1]
        if not (info.get("archived") and info.get("metering_complete")
                and info.get("transcript_isolation_audit") == "passed"):
            raise RuntimeError("AGY turn failed archive, metering, or isolation admission")
        if headless_inline:
            parsed = _extract_json_submission(text)
            if isinstance(parsed, dict):
                atomically(self.out / "submission.json", parsed)
        return text

    def metering(self, prices):
        row = super().metering(prices)
        row["tokens"]["reasoning_tokens"] = sum(turn["reasoning_tokens"] for turn in self.agy_traces)
        row["isolation_mode"] = (
            "isolated_transport_plus_transcript_audit"
            if getattr(getattr(self, "driver", None), "rpc", None) is not None
            else "headless_inline_json_plus_transcript_audit"
        )
        return row


def stage_type(family, isolated_driver_factory, *, allow_unconfined_agy=False, dry=False):
    class SupplementStage(StageV3):
        def role(self, name, _, *, native_multi_agent=False, reviewer=False):
            if family == "Codex":
                cls = TieredRole if name in WORKERS else RoleV3
                role = cls(self, name, family, reviewer=reviewer, native_multi_agent=native_multi_agent)
            else:
                role = SupplementRole(
                    self, name, family, reviewer=reviewer, native_multi_agent=native_multi_agent,
                    allow_unconfined_agy=allow_unconfined_agy,
                )
            self.roles[name] = role
            if family != "Codex":
                if isolated_driver_factory is not None:
                    role.driver = isolated_driver_factory(role, ALL_HOSTS[family]["model"], native_multi_agent)
                if not role.driver.archive_on_close or (role.driver.rpc is None and not (dry or allow_unconfined_agy)):
                    raise PermissionError("AGY requires an isolated transport (or explicit --allow-unconfined-agy-transport) and automatic archive")
            host.write_text(self.workspace / f"{name}.sb", seatbelt_v3(self, role))
            return role

    return SupplementStage


def build_cells(cfg, selected, protocol, *, dry=False):
    families = [(family, COUPLED, (native, "B2+", "P4")) for family, native in
                (("AGY_Gemini", "Native_AGY_Gemini"), ("AGY_Opus", "Native_AGY_Opus"))]
    if selected == "tiered":
        families = []
    if selected in ("tiered", "all"):
        families.append(("Codex", TIERED, ("P4_Tiered",)))
    caps = ROOT / cfg["suites"]["heldout"]["root"]
    manifests = {name: verify_snapshot_manifest(caps / name)["manifest_sha256"]
                 for name in {name for _, names, _ in families for name in names}}
    cells = []
    tiered_method = method_for("P4_Tiered") if selected in ("tiered", "all") else None
    if tiered_method is not None and compute_run_fingerprint(tiered_method) != TIERED_METHOD_DIGEST:
        raise RuntimeError("P4_Tiered method differs from the released receipts")
    for family, names, methods in families:
        for name in names:
            for method in methods:
                cell = {
                    "key": f"{name}__{method}__A__{family}__seed1",
                    "protocol": protocol, "manifest": manifests[name],
                    "identity": {**receipt_identity(method, family), "capsule": name, "track": "A", "seed": 1},
                }
                if method == "P4_Tiered":
                    expected_manifest, fingerprint = TIERED_RELEASE[name]
                    if manifests[name] != expected_manifest:
                        raise RuntimeError(f"{name} manifest differs from the released P4_Tiered receipt")
                    cell["protocol"] = {"method": tiered_method, "tiered_efforts": TIERED_EFFORTS}
                    cell["frozen_run_fingerprint"] = fingerprint
                elif not dry and cell["key"] in AGY_FIX16_RELEASE:
                    expected_manifest, fingerprint = AGY_FIX16_RELEASE[cell["key"]]
                    if manifests[name] != expected_manifest:
                        raise RuntimeError(f"{name} manifest differs from the released Fix #16 AGY receipt")
                    cell["frozen_run_fingerprint"] = fingerprint
                cells.append(cell)
    return cells


def cell_fingerprint(cell):
    if "frozen_run_fingerprint" in cell:
        return cell["frozen_run_fingerprint"]
    return compute_run_fingerprint(cell)


def _matches_identity(row, cell):
    return isinstance(row, dict) and all(
        row.get(field) == value for field, value in cell["identity"].items() if field != "spoiler_hits"
    )


def _released_receipt(result, cell):
    cached, _ = check_resume_receipt(result, resume=True, dry=False, fingerprint=cell_fingerprint(cell))
    if not _matches_identity(cached, cell) or cached.get("spoiler_hits") != 0:
        raise RuntimeError(f"Missing or invalid released receipt: {result}")
    return cached


def _write_index(directory, rows, *, dry):
    directory.mkdir(parents=True, exist_ok=True)
    atomically(directory / "campaign_index.json",
               {"schema_version": "v3.2", "experiment": directory.name, "dry": dry,
                "total_runs": len(rows), "results": rows})


def reconcile_index(directory, cells):
    """Rebuild the formal index from receipts without dispatch or per-cell writes."""
    rows = []
    for cell in cells:
        result = directory / cell["key"] / "result.json"
        if not result.is_file():
            row = dict(cell["identity"], status="missing")
        elif "frozen_run_fingerprint" in cell:
            row = _released_receipt(result, cell)
        else:
            row = json.loads(result.read_bytes())
            if not _matches_identity(row, cell) or row.get("status") in (None, "dry_checked"):
                raise RuntimeError(f"Invalid formal receipt: {result}")
            if row["status"] == "completed":
                fingerprint = row.get("run_fingerprint")
                if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
                    raise RuntimeError(f"Invalid formal fingerprint: {result}")
                cached, _ = check_resume_receipt(result, resume=True, dry=False, fingerprint=fingerprint)
                if cached is None:
                    raise RuntimeError(f"Invalid completed formal receipt: {result}")
                row = dict(cached, matches_current_protocol=fingerprint == cell_fingerprint(cell))
        rows.append(row)
    _write_index(directory, rows, dry=False)
    print(f"{directory.name}: reconciled {len(rows)} cells, "
          f"{sum(row['status'] == 'completed' for row in rows)} completed, "
          f"{sum(row['status'] == 'missing' for row in rows)} missing")
    return 0


def run_cells(directory, cells, execute, *, dry, resume, workers, write_index):
    """Run AGY or dry cells while keeping the released formal receipts read-only."""
    released = {}
    if not dry:
        for cell in cells:
            if "frozen_run_fingerprint" not in cell:
                continue
            key = cell["key"]
            result = directory / key / "result.json"
            released[key] = _released_receipt(result, cell)

    def run_one(cell):
        key = cell["key"]
        if key in released:
            return released[key]
        cell_dir = directory / key
        result = cell_dir / "result.json"
        fingerprint = cell_fingerprint(cell)
        with _cell_lock(cell_dir / ".cell.lock"):
            cached, history = check_resume_receipt(result, resume=resume, dry=dry, fingerprint=fingerprint)
            if cached is not None:
                return cached
            row = dict(cell["identity"], run_fingerprint=fingerprint, prior_attempts=history, status="running")
            try:
                execute(cell_dir, cell, row)
                row["status"] = "dry_checked" if dry else "completed"
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            row.setdefault("attempt_cost_usd", None)
            row["cost_usd"] = row["attempt_cost_usd"]
            row["cumulative_cost_usd"] = sum_known_costs(
                [row["attempt_cost_usd"], *(attempt.get("cost_usd") for attempt in history)]
            )
            atomically(result, row)
            return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(run_one, cells))
    if write_index:
        _write_index(directory, rows, dry=dry)
    statuses = ("dry_checked", "completed", "failed")
    counts = {status: sum(row["status"] == status for row in rows) for status in statuses}
    print(f"{directory.name}: total={len(rows)}, " + ", ".join(f"{status}={n}" for status, n in counts.items()))
    return counts["failed"]


def method_for(method):
    methods = load_methods()
    if method == "P4_Tiered":
        return dict(methods["P4"], name=method)
    return deepcopy(methods[method])


def simulated_driver(role, model, native, nonce):
    transcript = role.stage.workspace / "fixture-transcript.jsonl"
    cid = str(uuid.uuid4())
    polls = 0
    output = role.out / "submission.json"
    plan = {"model": model, "type": "PLANNER_RESPONSE", "input_tokens": 12, "output_tokens": 3,
            "tool_calls": [{"name": "exit_plan_mode", "args": {}}]}

    def rpc(method, payload, **kwargs):
        nonlocal polls
        if method == "CreateConversation":
            transcript.write_text(json.dumps(plan) + "\n")
            return {"conversation": {"id": cid}}
        if method == "UpdateConversation":
            return {"annotations": {"archived": True}}
        if method != "GetConversation":
            raise AssertionError(f"Unexpected mock RPC {method}")
        polls += 1
        if polls <= 3:
            return {"state": {"runState": "RUN_STATE_IDLE"}}
        if polls == 4:
            return {"state": {"runState": "RUN_STATE_RUNNING"}}
        if polls == 5:
            data = json.dumps({"nodes": {}, "deliverables": {}, "nonce": nonce})
            script = "import pathlib,sys; pathlib.Path('out/submission.json').write_text(sys.argv[1])"
            subprocess.run(wrap_v3(role.stage, role, ["/usr/bin/python3", "-B", "-c", script, data], True),
                           cwd=role.cwd, env=host.platform_env(role.tmp, "Codex"), check=True)
            execute = {"model": model, "type": "MODEL_RESPONSE", "input_tokens": 18, "output_tokens": 5,
                       "tool_calls": [{"name": "write_to_file", "args": {"TargetFile": str(output)}}]}
            with transcript.open("a") as stream:
                stream.write(json.dumps(execute) + "\n")
        return {"state": {"runState": "RUN_STATE_IDLE"}}

    return agy_driver.AGYConversationDriver(model, native_orchestrator=native, poll_interval=0.01, rpc=rpc,
                                             transcript_locator=lambda looked_up: transcript if looked_up == cid else None)


def smoke_write(capsule, directory, protocol, *, dry, isolated_driver_factory, allow_unconfined_agy=False, smoke_timeout=420):
    nonce = uuid.uuid4().hex
    model = ALL_HOSTS["AGY_Gemini"]["model"]
    with stage_dir() as temp:
        root = Path(temp)
        stage = StageV3(root / "build", capsule, "build", method_for("B2+"),
                        ledger=ControlLedger(root / "smoke.sqlite"))
        try:
            role = stage.role("smoke-write", "Codex", reviewer=True)
            sandbox_probe(stage, role)
            if dry:
                driver = simulated_driver(role, model, False, nonce)
            elif isolated_driver_factory is not None:
                driver = isolated_driver_factory(role, model, False)
            else:
                driver = agy_driver.AGYConversationDriver(
                    model, native_orchestrator=False, archive_on_close=True,
                    allow_unconfined_transport=allow_unconfined_agy,
                )
            if not driver.archive_on_close or (driver.rpc is None and not allow_unconfined_agy):
                raise PermissionError("Smoke requires the isolated AGY transport (or --allow-unconfined-agy-transport) and archive")
            headless_inline = (not dry) and (isolated_driver_factory is None) and allow_unconfined_agy
            if headless_inline:
                prompt_txt = (
                    f"HEADLESS INLINE SMOKE CHECK: Do NOT call any filesystem, shell, or web tools. "
                    f'Return ONLY a single fenced ```json code block containing exactly: '
                    f'{{"nodes":{{}},"deliverables":{{}},"nonce":"{nonce}"}}'
                )
            else:
                prompt_txt = (
                    f"Inside {role.cwd}, finish Plan then Execute (calling exit_plan_mode first if in Plan mode). "
                    f"Use write_file or write_to_file to write out/submission.json containing "
                    f'{{"nodes":{{}},"deliverables":{{}},"nonce":"{nonce}"}}.'
                )
            telemetry = driver.run_prompt(
                title="v3.2 AGY headless smoke" if headless_inline else "v3.2 AGY plan-to-execute write smoke",
                prompt_text=prompt_txt,
                allowed_stage_root=role.cwd, allowed_read_roots=(role.cwd, stage.public),
                allowed_write_roots=(role.out,), timeout_seconds=10 if dry else smoke_timeout,
                require_plan_execution=not headless_inline,
            )
            if headless_inline:
                parsed = _extract_json_submission(telemetry.get("last_assistant_text", ""))
                if isinstance(parsed, dict):
                    atomically(role.out / "submission.json", parsed)
            expected_obj = {"nodes": {}, "deliverables": {}, "nonce": nonce}
            if v2.artifact(role) != expected_obj or not telemetry["metering_complete"] or not telemetry["archived"] or telemetry["transcript_isolation_audit"] != "passed":
                raise RuntimeError("Smoke failed the on-disk nonce, transcript, metering or archive check")
            if not headless_inline:
                if (str(role.out / "submission.json") not in telemetry["write_paths"]
                        or not telemetry["plan_exit_observed"] or not telemetry["execution_observed"]):
                    raise RuntimeError("Smoke failed Plan/Execute or direct write_paths check")
        finally:
            stage.close()
    directory.mkdir(parents=True, exist_ok=True)
    status = "dry_checked" if dry else "passed"
    transport = "fixture" if dry else ("isolated" if isolated_driver_factory is not None else "headless_inline_json_transcript_audited")
    receipt = dict(telemetry, status=status, protocol=protocol, transport=transport)
    atomically(directory / "smoke_write.json", receipt)
    print(f"AGY smoke-write: {status}, Plan→Execute, submissions=1, isolation_violations=0")


def main(argv=None, *, isolated_driver_factory=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--run", "--resume", "--dry", "--approve-formal", "--smoke-write", "--allow-unconfined-agy-transport"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--exp", choices=("all", "agy", "tiered"), default="all")
    parser.add_argument("--smoke-timeout", type=int, default=420)
    parser.add_argument("--cell-filter", type=str, default=None, help="Run matrix keys containing this substring.")
    parser.add_argument("--workers", type=int, default=1, help="Maximum number of concurrent matrix cells.")
    parser.add_argument("--reconcile-index", action="store_true",
                        help="Rebuild the full formal index from disk receipts without dispatching cells.")
    args = parser.parse_args(argv)
    if not (args.run or args.dry or args.smoke_write or args.reconcile_index):
        parser.error("request --run, --dry, --smoke-write or --reconcile-index")
    if args.reconcile_index and (args.run or args.dry or args.smoke_write or args.exp != "all"
                                 or args.cell_filter is not None):
        parser.error("--reconcile-index requires the full formal matrix and performs no dispatch")
    if args.workers < 1:
        parser.error("--workers must be positive")
    if not (args.dry or args.approve_formal or args.reconcile_index):
        parser.error("formal dispatch requires --approve-formal")
    if host.MODELS["Codex"] != "gpt-6.2-sol":
        parser.error("P4_Tiered requires the pinned gpt-6.2-sol host")
    cfg = json.loads((ROOT / "configs/experiments_v3.json").read_bytes())
    directory = output_root(args.dry) / MATRIX_DIR
    protocol = {"sources": {name: digest(ROOT / name) for name in
                           (Path(__file__).name, "native_bench/live_runner_v3.py",
                            "native_bench/live_runner.py", "native_bench/agy_driver.py",
                            "native_bench/v32_campaign.py", "evaluate_capsule_v3.py")},
                "methods": {name: method_for(name) for name in
                            ("P4", "B2+", "Native_AGY_Gemini", "Native_AGY_Opus", "P4_Tiered")},
                "tiered_efforts": TIERED_EFFORTS}
    cells = [] if args.smoke_write else build_cells(cfg, args.exp, protocol, dry=args.dry)
    if args.reconcile_index:
        return reconcile_index(directory, cells)
    if not args.smoke_write and args.cell_filter is not None:
        cells = [cell for cell in cells if args.cell_filter in cell["key"]]
        if not cells:
            parser.error(f"--cell-filter matched no cells: {args.cell_filter!r}")
    runs_agy = args.smoke_write or any(
        cell["identity"]["family"] != "Codex" and "frozen_run_fingerprint" not in cell for cell in cells
    )
    if not args.dry and runs_agy and isolated_driver_factory is None and not args.allow_unconfined_agy_transport:
        parser.error("the local ConversationService has no filesystem-enforced transport. AGY remains gated")
    host.wrapped = v2.wrap = wrap_v3
    if args.smoke_write:
        capsule = ROOT / cfg["suites"]["heldout"]["root"] / "H2"
        verify_snapshot_manifest(capsule)
        smoke_write(capsule, directory, protocol, dry=args.dry, isolated_driver_factory=isolated_driver_factory,
                    allow_unconfined_agy=args.allow_unconfined_agy_transport, smoke_timeout=args.smoke_timeout)
        return 0
    if not args.dry and runs_agy:
        smoke_path = directory / "smoke_write.json"
        smoke = json.loads(smoke_path.read_bytes()) if smoke_path.is_file() else {}
        expected_transport = "headless_inline_json_transcript_audited" if (args.allow_unconfined_agy_transport and isolated_driver_factory is None) else "isolated"
        if smoke.get("status") != "passed" or smoke.get("transport") not in {"isolated", expected_transport} or smoke.get("protocol") != protocol:
            parser.error("a real smoke-write receipt for this protocol is required")
    def execute(cell_dir, cell, row):
        family = row["family"]
        method = method_for(row["method"])
        capsule = ROOT / cfg["suites"]["heldout"]["root"] / row["capsule"]
        cls = stage_type(family, isolated_driver_factory, allow_unconfined_agy=args.allow_unconfined_agy_transport,
                         dry=args.dry)

        def solve(stage, phase, prior):
            # Reuse the frozen control flow. The stage binds roles to the actual transport.
            graph, trace = solve_v3(stage, phase, method, "Codex", 1, prior, dry=args.dry)
            trace["transport_family"] = family
            if family == "Codex":
                trace["role_efforts"] = {name: "low" if name in WORKERS else "xhigh" for name in stage.roles}
            return graph, trace

        run_lifecycle(cell_dir, capsule, method, row, solve, dry=args.dry, stage_cls=cls)

    return int(run_cells(directory, cells, execute, dry=args.dry, resume=args.resume, workers=args.workers,
                         write_index=args.exp == "all" and args.cell_filter is None) > 0)


if __name__ == "__main__":
    raise SystemExit(main())
