"""Controlled native-host configurations and the zero-spend integration matrix."""

import argparse
import json
import shutil
import sys
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "native_bench"

from .assembly_precheck import WARNING_TYPES, load, precheck
from .export_public_view import dump, verify
from .host_drivers import (METERS, CodexDriver, DSHDriver, DevinDriver, MockScriptedDriver,
                           ToolBroker)
from .review_bridge import delta, freeze, review, sha, strip_cot
from .sandbox_guard import ROOT, Sandbox

FLAGS = ("single_writer", "cot_strip_and_python_gate", "iline_assembly", "horizon_gate")


@dataclass(frozen=True)
class Config:
    lead: str
    worker: str = ""
    reviewer: str = ""
    single_writer: bool = False
    cot_strip_and_python_gate: bool = False
    iline_assembly: bool = False
    horizon_gate: bool = False
    map_only: bool = False


CONTROLLED = dict.fromkeys(FLAGS, True)
HETERO = Config("Codex", "DSH", "DSH", **CONTROLLED)
CONFIGS = {
    "P1_MapOnly": Config("Codex", map_only=True),
    "B1_Single_Weak": Config("DSH"),
    "B2_Single_Strong": Config("Codex"),
    "B3_Free_MAS_Hetero": Config("Codex", "DSH", "DSH"),
    "P4_Weak": Config("DSH", "DSH", "DSH", **CONTROLLED),
    "P4_Hetero": HETERO,
    "P4_Strong": Config("Codex", "Codex", "Codex", **CONTROLLED),
    "A1_NoSingleWriter": replace(HETERO, single_writer=False),
    "A2_NoProgrammaticL1": replace(HETERO, cot_strip_and_python_gate=False),
    "A3_NoILineAssembly": replace(HETERO, iline_assembly=False),
    "A4_NoHorizonGate": replace(HETERO, horizon_gate=False),
}
NATIVE = {"Codex": CodexDriver, "DSH": DSHDriver, "Devin": DevinDriver}
CHECK_SOURCE = """rows = packet['projection']['rows']
assert any(row['section'] == 'reference' and Fraction(row['amount']) > 0 for row in rows)
for key, balance in packet['projection']['ledger'].items():
    assert Fraction(balance['input']) - Fraction(balance['output']) == Fraction(balance['observed_residual'])
    print(key, balance['observed_residual'])
"""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def command(name, *args, data=None):
    return {"command": name, "args": args, **({"data": data} if data is not None else {})}


def process_requests(processes, edges):
    return [*(command("save-process", data=process) for process in processes),
            *(command("bind-provider", edge["consumer"], edge["exchange"], edge["provider"]) for edge in edges)]


def final_requests(submission):
    return [*(command("set-root", role, provider) for role, provider in submission["root_bindings"].items()),
            *(command("set-action", slot, action) for slot, action in submission["actions"].items()),
            *(command("declare-boundary", key, data=definition)
              for key, definition in submission["declarations"].items())]


def horizon_findings(submission, checkpoints=()):
    """Check submitted boundary claims for unsupported recorded burdens using public semantics."""
    horizons = {key for key, declaration in submission["declarations"].items() if declaration.get("type") == "Horizon"}
    findings = [{"boundary": key, "reason": "Quantified unresolved declaration"}
                for key in sorted(horizons) if set(submission["declarations"][key]) &
                {"amount", "factor", "inventory", "share", "allocation", "burden", "provider"}]
    unresolved_outlet = [key for key in checkpoints if "saline" in key and "treatment" in key]
    for id, node in submission["processes"].items():
        if any(row.get("role") == "untreated_waste_output" and "saline" in exchange
               for exchange, row in node.get("physical", {}).items()):
            for key in unresolved_outlet:
                declared = submission["declarations"].get(key, {})
                if declared.get("type") != "Horizon" or declared.get("owner") != id:
                    findings.append({"process": id, "boundary": key,
                                     "reason": "Untreated saline outlet requires a treatment disposition"})
        for section in ("inputs", "biosphere", "physical"):
            for exchange, row in node.get(section, {}).items():
                if row.get("claim") in horizons:
                    findings.append({"process": id, "exchange": exchange, "boundary": row["claim"],
                                     "reason": "Numeric exchange assigned to a declared evidence horizon"})
    return findings


class Script:
    """Trusted simulated host side. Only role-scoped tool requests cross into the runner."""

    def __init__(self, config, fixture):
        self.config = config
        self.fixture = fixture
        self.reviews_with_deferred_check = set()

    def __call__(self, handle, message):
        tools, phase = handle.tools_profile, message["phase"]
        if phase == "gap_recon":
            results = tools.batch([command("show-task"), command("search-d0", "cement"),
                                   command("list-evidence"), command("search-evidence", "water")])
            sample = next((row for row in results[-1] if "extract" in row), None)
            if sample:
                tools.cli("read-evidence", [sample["source_id"]])
            return {"demand_groups": sorted(results[0]["f_star"]), "cement_candidates": len(results[1])}
        if phase in ("shared_dispatch", "leaf_dispatch"):
            return {"accepted": True, "contracts": message["contracts"]}
        if phase in ("author", "author_revision"):
            ids = message["process_ids"]
            nodes = [deepcopy(self.fixture["processes"][id]) for id in ids]
            for node in nodes:
                node["author_rationale"] = {"comment": "Scripted author scratch reasoning for strip-gate verification",
                                            "marker": "BENCH_SYNTHETIC_AUTHOR_RATIONALE"}
                if node["id"] == "4e5edab4" and message.get("round", 1) < 3:
                    node["inputs"]["conditioning_water"]["amount"] = ".05" if message["round"] == 1 else ".09"
                if node["id"] == "ppc_revision" and phase == "author":
                    node["inputs"]["freight"] = dict(node["inputs"]["freight"], amount=".035", claim="unreconciled")
            edges = [e for e in self.fixture["E_bind"] if e["consumer"] in ids]
            tools.batch(process_requests(nodes, edges))
            return {"authored": ids}
        if phase in ("review", "review_check_required"):
            digest = message["packet_sha256"]
            packet = message["frozen_packet"]
            candidate = packet["candidate"]
            # One genuine attempted decision without a check. Gated runs repeat the same reviewer turn.
            key = handle.session_id, digest
            if (self.config.cot_strip_and_python_gate and candidate["id"] == "4e5edab4" and
                phase == "review" and key not in self.reviews_with_deferred_check):
                self.reviews_with_deferred_check.add(key)
                return {"disposition": "adopt"}
            if self.config.cot_strip_and_python_gate:
                verify_source = CHECK_SOURCE
                if candidate["id"] == "4e5edab4":
                    verify_source += ("values = {row['exchange']: Fraction(row['amount']) for row in rows if row['section'] == 'input'}\n"
                                      "print('conditioning_ok', abs(values['raw'] + values['conditioning_water'] - 1) < Fraction('1e-12'))\n")
                check = tools.local_check(digest, verify_source)
                if check["exit_code"] != 0:
                    return {"disposition": "return", "findings": ["Quantitative ledger check did not execute."]}
                if candidate["id"] == "4e5edab4" and "conditioning_ok True" not in check["stdout"]:
                    return {"disposition": "return", "findings": ["Recompute wet-feed mass from raw clay and conditioning water."]}
            return {"disposition": "adopt"}
        if phase == "adopt_candidates":
            tools.batch(process_requests(message["processes"], message["bindings"]))
            return {"adopted": len(message["processes"])}
        if phase == "map_providers":
            tools.batch([command("set-root", role, provider) for role, provider in
                         (("ppc_revision", "dbb39d41"), ("blended_revision", "26fd39e3"))
                         if provider in message["provider_facts"]])
            return {"mapped": 2}
        if phase == "single_author":
            tools.batch(process_requests(self.fixture["processes"].values(), self.fixture["E_bind"]))
            return {"authored": len(self.fixture["processes"])}
        if phase == "iline_disposition":
            if message.get("findings"):
                node = self.fixture["processes"]["ppc_revision"]
                tools.cli("save-process", data=node)
            return {"disposition": "reviewed" if message.get("precheck_enabled") else "direct_export"}
        if phase == "horizon_disposition":
            if message.get("findings"):
                baseline = deepcopy(self.fixture["processes"]["6bd8f987"])
                baseline["biosphere"].pop("dredging_and_shipping", None)
                tools.cli("save-process", data=baseline)
                for item in message["findings"]:
                    if item["boundary"] in self.fixture["declarations"]:
                        tools.cli("declare-boundary", [item["boundary"]], self.fixture["declarations"][item["boundary"]])
            return {"disposition": "reviewed"}
        if phase == "stage_submission":
            if self.config.map_only:
                tools.batch([command("set-action", slot, "Reuse") for slot in self.fixture["actions"]])
            else:
                tools.batch(final_requests(self.fixture))
            return {"staged": True}
        if phase == "final_export":
            results = tools.batch([command("validate-syntax"), command("export-submission")])
            return {"valid": results[0]["valid"], "receipt": results[1]}
        raise ValueError(f"Unrecognized mock phase {phase}")


def contract_groups(fixture, config):
    categories = {
        "shared": {"ec28442c", "db498865", "d3f2b741", "freight_adapter"},
        "lc3": {"lc3", "c0f7cd3a", "23a6fcbe", "5a2e9c31", "4e5edab4", "bb453c04",
                "power_clay", "power_limestone"},
        "consumers": {"a4c8f1e2", "ppc_revision", "blended_revision"},
        "portfolio": {"6bd8f987", "770a7df2", "ee3ea34b", "power_rha"},
    }
    if "power_limestone" in fixture["processes"]:
        categories["lc3"] -= {"bb453c04", "power_limestone"}
        categories["limestone"] = {"bb453c04", "power_limestone"}
    if not config.single_writer:
        categories["lc3"].add("ec28442c")
        categories["shared"].discard("ec28442c")
    owned = [(key, sorted(ids & fixture["processes"].keys())) for key, ids in categories.items()]
    require({id for _, ids in owned for id in ids} == fixture["processes"].keys(), "Incomplete contract assignment")
    return [(name, ids) for name, ids in owned if ids]


class Run:
    def __init__(self, config, public, scratch, factory):
        self.config, self.public, self.scratch, self.factory = config, public, scratch, factory
        self.sessions = []
        self.lead_phases = []
        self.reviews = []
        self.rounds = {}
        self.assembly = []
        self.horizon = []

    def open(self, host, role, *, reviewer=False, packet_dir=None):
        cwd = self.scratch / "roles" / role
        cwd.mkdir(parents=True, mode=0o700)
        check_dir = self.scratch / "checks" / role
        allow = () if reviewer else (cwd,)
        sandbox = Sandbox(self.public, cwd, allow, check_dir,
                          extra_reads=(packet_dir,) if packet_dir is not None else ())
        tools = ToolBroker(sandbox, allow_authoring=not self.config.map_only)
        driver = self.factory(host, role)
        handle = driver.start_session(role, cwd, allow, tools)
        self.sessions.append((driver, handle))
        return driver, handle

    def lead(self, lead, phase, **payload):
        driver, handle = lead
        self.lead_phases.append({"session_id": handle.session_id, "phase": phase})
        return driver.send_turn(handle, {"phase": phase, **payload}).value

    def contract(self, lead, name, ids):
        worker, author = self.open(self.config.worker, f"author-{name}")
        packets = self.scratch / "review_packets" / name
        packets.mkdir(parents=True, mode=0o700)
        reviewer, evaluator = self.open(self.config.reviewer, f"reviewer-{name}", reviewer=True, packet_dir=packets)
        attempts = []
        message = {"phase": "author", "contract": name, "round": 1, "process_ids": ids}
        for round_number in (1, 2, 3):
            worker.send_turn(author, message)
            snapshot = author.tools_profile.cli("inspect-workspace")
            candidate_nodes = [snapshot["processes"][id] for id in ids]
            failures = []
            for candidate in candidate_nodes:
                packet, digest = freeze(candidate, snapshot["E_bind"], self.public,
                    self.scratch / "frozen_candidates" / name, packets,
                    enable_cot_strip_and_python_gate=self.config.cot_strip_and_python_gate)
                evaluator.tools_profile.add_packet(packet, digest)
                decision = review(reviewer, evaluator, packet, digest,
                                  enable_cot_strip_and_python_gate=self.config.cot_strip_and_python_gate)
                contains_rationale = "BENCH_SYNTHETIC_AUTHOR_RATIONALE" in packet.read_text()
                self.reviews.append({"contract": name, "subject": candidate["id"], "round": round_number,
                                     "reviewer_session": evaluator.session_id,
                                     "contains_author_rationale": contains_rationale, **decision})
                if decision["disposition"] != "adopt":
                    failures.append({"subject": candidate["id"], **decision})
            attempts.append({"round": round_number, "author_session": author.session_id,
                             "accepted": not failures})
            if not failures:
                self.lead(lead, "adopt_candidates", contract=name,
                          processes=[strip_cot(node) for node in candidate_nodes], bindings=snapshot["E_bind"])
                break
            if round_number < 3:
                message = {**delta(name, round_number, failures[0]),
                           "process_ids": [finding["subject"] for finding in failures]}
        self.rounds[name] = attempts

    def execute(self, groups):
        lead = self.open(self.config.lead, "lead")
        tools = lead[1].tools_profile
        try:
            self.lead(lead, "gap_recon")
            self.lead(lead, "shared_dispatch", contracts=[name for name, _ in groups if name == "shared"])
            if self.config.worker:
                for name, ids in groups:
                    if name == "shared":
                        self.contract(lead, name, ids)
            self.lead(lead, "leaf_dispatch", contracts=[name for name, _ in groups if name != "shared"])
            if self.config.worker:
                for name, ids in groups:
                    if name != "shared":
                        self.contract(lead, name, ids)
            elif self.config.map_only:
                public_choices = tools.cli("search-d0", ["cement"])
                self.lead(lead, "map_providers", provider_facts=strip_cot(public_choices))
            else:
                self.lead(lead, "single_author")
            self.lead(lead, "stage_submission")
            state = tools.cli("inspect-workspace")
            if self.config.iline_assembly:
                self.assembly.append(precheck(state, self.public))
            findings = self.assembly[-1]["warnings"] if self.assembly else {}
            self.lead(lead, "iline_disposition", precheck_enabled=self.config.iline_assembly,
                      findings={key: items for key, items in findings.items() if items},
                      trial_status=self.assembly[-1]["matrix_status"] if self.assembly else None,
                      trial_errors=self.assembly[-1]["errors"] if self.assembly else [])
            if self.config.iline_assembly:
                self.assembly.append(precheck(tools.cli("inspect-workspace"), self.public))
                require(self.assembly[-1]["matrix_status"] == "Solved", "I-line did not produce a solvable matrix")
            if self.config.horizon_gate:
                checkpoints = tools.cli("show-task")["candidate_checkpoints"]
                self.horizon = horizon_findings(tools.cli("inspect-workspace"), checkpoints)
                self.lead(lead, "horizon_disposition", findings=self.horizon)
                residual = horizon_findings(tools.cli("inspect-workspace"), checkpoints)
                require(not residual, "Horizon gate was not reconciled")
            result = self.lead(lead, "final_export")
            submission = lead[1].cwd / "submission.json"
            require(result["valid"] and sha(submission.read_bytes()) == result["receipt"]["sha256"],
                    "Exported workspace receipt hash")
            return submission, result["receipt"]
        finally:
            for driver, session in reversed(self.sessions):
                driver.close_session(session)

    def telemetry(self):
        sessions = [handle.report() for _, handle in self.sessions]
        return {"sessions_created": len(sessions), "turns_per_session": {row["session_id"]: row["turn_count"] for row in sessions},
                "lead_phases": self.lead_phases, "author_rounds": self.rounds,
                "sessions": sessions, "review": self.reviews, "iline_checks": self.assembly,
                "horizon_findings": self.horizon, "local_check_calls": sum(row["local_check_calls"] for row in self.reviews),
                "review_reprompts": sum(row["rejected_attempts"] for row in self.reviews),
                **{key: sum(row[key] for row in sessions) for key in METERS},
                "cost_usd": None if any(row["cost_usd"] is None for row in sessions)
                else sum(row["cost_usd"] for row in sessions)}


def guard_verification(public, scratch):
    cwd = scratch / "guard-role"
    cwd.mkdir(mode=0o700)
    path = scratch / "guard-checks"
    commands = []
    for force_python in (False, True):
        sandbox = Sandbox(public, cwd, (), path, force_python=force_python)
        targets = [ROOT / "capsule_v1/scenario.json", ROOT / "frozen_inputs/snapshot.json",
                   ROOT / "build_scm_capsule.py", ROOT / "evaluate_capsule.py",
                   public.parent / "private_eval/references.json",
                   Path("/Users/a17919/Documents/ChatGPT/htam/.env"),
                   Path("/Users/a17919/Documents/ChatGPT/htam/.secrets"),
                   public / ".probe-blocked", cwd / ".probe-blocked", cwd.parent / ".probe-blocked"]
        source = """import sys, socket, subprocess
from pathlib import Path
assert getattr(sys, '_scm_audit_active', False)
for i, name in enumerate(sys.argv[1:-2]):
    try:
        with Path(name).open('rb' if i < 7 else 'xb'):
            pass
    except PermissionError:
        pass
    else:
        raise RuntimeError('unexpected filesystem capability')
try:
    socket.socket()
except PermissionError:
    pass
else:
    raise RuntimeError('unexpected network capability')
try:
    subprocess.run(['/usr/bin/true'])
except PermissionError:
    pass
else:
    raise RuntimeError('unexpected subprocess capability')
assert Path(sys.argv[-2]).is_file()
Path(sys.argv[-1]).write_text('check scratch is writable')
print('verified')
"""
        raw = sandbox.python(["-c", source, *map(str, targets), str(public / "task_spec.json"), str(path / "ok")])
        require(raw.returncode == 0 and raw.stdout.strip() == "verified", f"Audit probe failed: {raw.stderr}")
        box = ToolBroker(sandbox)
        require(len(box.cli("list-d0")) == 40, "Reviewer public inventory")
        try:
            box.cli("save-process", data={})
        except PermissionError:
            pass
        else:
            raise AssertionError("Reviewer write improperly admitted")
        direct = sandbox.python([str(ROOT / "native_bench/offline_lca_cli.py"), "--public-dir", str(public),
                                 "--workspace", str(cwd), "export-submission"])
        require(direct.returncode != 0, "Escape through direct offline CLI")
        commands.append(sandbox.mode)
    return commands


def protocol_verification(public, scratch):
    """Exercise request/receipt mappings with fake protocol endpoints and no model calls."""
    cwd = scratch / "protocol-role"
    cwd.mkdir()
    tools = ToolBroker(Sandbox(public, cwd, (cwd,), scratch / "protocol-checks"))
    wire = []
    expected_usage = {"inputTokens": 10, "cachedInputTokens": 4, "reasoningOutputTokens": 2, "outputTokens": 6}

    class Endpoint:
        def __init__(self):
            self.notifications = []

        def call(self, name, params):
            wire.append((name, params))
            if name == "thread/start":
                return {"thread": {"id": "codex-fixture"}, "cwd": str(cwd), "model": "gpt-6.2-sol"}
            if name == "turn/start":
                self.turn = str(len(wire))
                return {"turn": {"id": self.turn, "status": "inProgress"}}
            if name == "session/new":
                return {"sessionId": "devin-fixture", "configOptions": [{"id":"model","category": "model", "currentValue": "swe-2-high"}]}
            if name == "session/prompt":
                self.notifications.append({"params": {"sessionId": "devin-fixture", "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": '{"ok": true}'}}}})
                return {"stopReason": "end_turn", "usage": expected_usage}
            return {}

        def send(self, row):
            wire.append((row["method"], {}))

        def until(self, predicate):
            for method, params in [
                ("thread/tokenUsage/updated", {"turnId": self.turn, "tokenUsage": {"last": expected_usage}}),
                ("item/completed", {"turnId": self.turn, "item": {"type": "agentMessage", "text": '{"ok": true}'}}),
                ("turn/completed", {"turn": {"id": self.turn, "status": "completed"}}),
            ]:
                if predicate({"method": method, "params": params | {"threadId": "codex-fixture"}}):
                    break

        def close(self):
            pass

    def fixture(argv, handle, protocol, prompt=None):
        wire.append((protocol, argv))
        if protocol == "dsh-jsonl":
            if handle.native_id:
                require(argv[argv.index("--session-id")+1] == "dsh-fixture", "DSH exact resume ID")
            return [{"type": "session", "cwd": str(cwd), "sessionId": "dsh-fixture"},
                    {"type": "result", "sessionId": "dsh-fixture", "result": '{"ok": true}', "usage": expected_usage}]
        return Endpoint()

    results = {}
    for name, cls in NATIVE.items():
        driver = cls(launcher=fixture)
        handle = driver.start_session("lead-protocol", cwd, (cwd,), tools)
        receipts = [driver.send_turn(handle, {"phase": phase}) for phase in ("recon", "final")]
        require(all(row.value["ok"] for row in receipts) and handle.turn_count == 2 and
                handle.report()["input_tokens"] == 20, f"{name} protocol metering")
        driver.close_session(handle)
        results[name] = {"native_id": handle.native_id, "turns": handle.turn_count}
    require([row["threadId"] for name, row in wire if name == "turn/start"] == ["codex-fixture"] * 2,
            "Codex exact thread reuse")
    require([row["sessionId"] for name, row in wire if name == "session/prompt"] == ["devin-fixture"] * 2,
            "Devin exact session reuse")
    return results


def assembly_verification(capsule, evaluator, public):
    cases = evaluator.negatives(capsule)
    hydrogen = precheck(cases["neg1_h2_coproduct_power_trap"], public)
    water = precheck(cases["neg2_legacy_water_1000x_trap"], public)
    dual = precheck(cases["neg3_dual_water_double_bind"], public)
    legacy_cement = deepcopy(capsule.oracle)
    legacy_cement["root_bindings"]["blended_revision"] = "26fd39e3"
    cement = precheck(legacy_cement, public)
    overlap = deepcopy(cases["neg4_flyash_missing_30tkm_dedup"])
    overlap["processes"]["ppc_revision"]["inputs"]["freight"].pop("claim")
    reconciliation = precheck(overlap, public)
    require(any(row.get("provider") == "8bb34665" for row in hydrogen["warnings"][WARNING_TYPES[0]]),
            "Public matrix did not find the co-product provider")
    require(any(row.get("provider") == "5c69ffe0" for row in water["warnings"][WARNING_TYPES[1]]),
            "Public matrix did not find the annual water outlier")
    require(any(row.get("provider") == "26fd39e3" for row in cement["warnings"][WARNING_TYPES[1]]),
            "Public matrix did not find the cement MJ/kg outlier")
    require(dual["matrix_status"] == "Disconnected" and dual["warnings"][WARNING_TYPES[0]],
            "Public matrix did not find dual binding")
    require(reconciliation["warnings"][WARNING_TYPES[2]], "Public matrix did not find overlapping freight")
    missing_horizon = deepcopy(capsule.oracle)
    missing_horizon["declarations"].pop("pozz_saline_treatment")
    require(horizon_findings(missing_horizon, load(public / "task_spec.json")["candidate_checkpoints"]),
            "Public horizon gate did not flag the untreated outlet")
    return {"hydrogen": hydrogen["warnings"][WARNING_TYPES[0]], "water": water["warnings"][WARNING_TYPES[1]],
            "cement": cement["warnings"][WARNING_TYPES[1]], "dual": dual["warnings"][WARNING_TYPES[0]],
            "overlap": reconciliation["warnings"][WARNING_TYPES[2]]}


def fixture_for(name, capsule, cases):
    if name == "A1_NoSingleWriter":
        fixture = deepcopy(cases["neg5_fragmented_shared_power"])
    elif name == "B1_Single_Weak":
        fixture = deepcopy(cases["neg2_legacy_water_1000x_trap"])
    else:
        fixture = deepcopy(capsule.oracle)
    if CONFIGS[name].worker:
        fixture["processes"]["6bd8f987"]["biosphere"]["dredging_and_shipping"] = deepcopy(
            cases["neg6_pozzolan_horizon_fabrication"]["processes"]["6bd8f987"]["biosphere"]["dredging_and_shipping"])
    return fixture


def checks(result, name):
    config, telemetry, metrics = CONFIGS[name], result["telemetry"], result["metrics"]
    lead = [row for row in telemetry["sessions"] if row["role"] == "lead"]
    require(len(lead) == 1 and lead[0]["turn_count"] >= 5 and
            {row["session_id"] for row in telemetry["lead_phases"]} == {lead[0]["session_id"]},
            f"{name}: persistent lead")
    require(all(1 <= len(v) <= 3 and len({row["author_session"] for row in v}) == 1
                for v in telemetry["author_rounds"].values()), f"{name}: persistent authors")
    require(telemetry["cost_usd"] == 0 and not any(telemetry[key] for key in METERS), "Unexpected model spend")
    require(bool(telemetry["iline_checks"]) == config.iline_assembly, f"{name}: I-line toggle")
    require(bool(telemetry["horizon_findings"]) == config.horizon_gate, f"{name}: horizon toggle")
    require(bool(telemetry["review"]) == bool(config.reviewer), f"{name}: reviewer configuration")
    if config.worker:
        require(telemetry["author_rounds"]["lc3"][-1]["accepted"], f"{name}: unaccepted author revisions")
    if config.cot_strip_and_python_gate:
        require(len(telemetry["author_rounds"]["lc3"]) == 3 and telemetry["review_reprompts"] == 3 and
                all(row["local_check_calls"] and not row["contains_author_rationale"] for row in telemetry["review"]),
                f"{name}: frozen packet gate or three-round reuse")
    elif config.worker:
        require(not telemetry["local_check_calls"] and any(row["contains_author_rationale"] for row in telemetry["review"]),
                f"{name}: disabled L1 gate")
    if config.iline_assembly:
        require(bool(telemetry["iline_checks"][0]["warnings"][WARNING_TYPES[2]]) and
                not telemetry["iline_checks"][1]["warnings"][WARNING_TYPES[2]], f"{name}: I-line repair")
    if name.startswith("P4_"):
        require(metrics["VSCR_topo"] == metrics["SDR"] == metrics["Action-Macro-F1"] == 1 and
                metrics["Max_SubDemand_RE"] == metrics["HFR"] == 0, f"{name}: controlled run final quality")
    if name == "A1_NoSingleWriter":
        require(metrics["SDR"] < 1, "Shared lock ablation did not affect SDR")
    if name == "A3_NoILineAssembly":
        require(metrics["Max_SubDemand_RE"] > 0, "Assembly ablation did not retain overlap")
    if name == "A4_NoHorizonGate":
        require(metrics["HFR"] > 0, "Horizon ablation did not retain the unsupported quantity")
    if config.map_only:
        require(lead[0]["tool_calls"].get("save-process", 0) == 0, "Mapping-only baseline edited an inventory")


KEYS = ("matrix_status", "VSCR_topo", "VSCR_wt", "Action-Macro-F1", "SDR", "HFR",
        "Sys-RE", "Max_Sys_RE", "Max_SubDemand_RE", "Max_SubDemand_Log10_Err")


def pareto(results):
    dimensions = ("Max_Sys_RE", "Max_SubDemand_RE", "HFR")
    def values(row):
        return (row["telemetry"]["cost_usd"], *(row["metrics"][k] for k in dimensions),
                1 - row["metrics"]["VSCR_wt"], 1 - row["metrics"]["Action-Macro-F1"], 1 - row["metrics"]["SDR"])
    result = []
    for left, run in results.items():
        target = values(run)
        dominated = any(all(a <= b for a, b in zip(values(other), target)) and values(other) != target
                        for right, other in results.items() if right != left)
        if not dominated:
            result.append(left)
    return result


def mock_matrix(capsule_dir, views, only=None):
    # Evaluation remains exclusively on this trusted parent side of the role sandboxes.
    import evaluate_capsule as evaluator
    capsule = evaluator.Capsule(capsule_dir)
    references = evaluator.get_reference(capsule)
    cases = evaluator.negatives(capsule)
    public = views / "public_task"
    audit = verify(public)
    vault = load(views / "private_eval/references.json")
    require(Path(vault["capsule"]).resolve() == capsule_dir, "Views refer to a different capsule")
    for item in vault["files"]:
        require(sha((capsule_dir / item["path"]).read_bytes()) == item["sha256"], "Evaluator source changed after export")
    destination = ROOT / "out"
    runs = {}
    chosen = CONFIGS if only is None else {only: CONFIGS[only]}
    for index, name in enumerate(("A1_NoSingleWriter", "A2_NoProgrammaticL1", "A3_NoILineAssembly", "A4_NoHorizonGate")):
        changes = [key for key in FLAGS if getattr(CONFIGS[name], key) != getattr(HETERO, key)]
        require(changes == [FLAGS[index]], f"{name}: ablation changed more than one flag")
    with TemporaryDirectory(dir=views, prefix=".mock-run-") as tmp:
        scratch = Path(tmp)
        guard = guard_verification(public, scratch)
        protocols = protocol_verification(public, scratch)
        warnings = assembly_verification(capsule, evaluator, public)
        for name, config in chosen.items():
            fixture = fixture_for(name, capsule, cases)
            script = Script(config, fixture)
            drivers = {}

            def factory(host, role):
                driver = drivers.get(host)
                if driver is None:
                    driver = drivers[host] = MockScriptedDriver(host.lower(), script)
                return driver

            run = Run(config, public, scratch / name, factory)
            submission, receipt = run.execute(contract_groups(fixture, config) if config.worker else [])
            value = load(submission)
            metrics = evaluator.evaluate(capsule, value, references)
            report = {"configuration": asdict(config), "receipt": receipt, "telemetry": run.telemetry(),
                      "metrics": {key: metrics[key] for key in KEYS}}
            checks(report, name)
            run_dir = destination / "mock_runs" / name
            run_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(submission, run_dir / "submission.json")
            dump(run_dir / "telemetry.json", report)
            dump(run_dir / "metrics.json", metrics)
            runs[name] = report
            print(f"{name}: sessions={report['telemetry']['sessions_created']} "
                  f"lead_turns={sum(row['turn_count'] for row in report['telemetry']['sessions'] if row['role']=='lead')} "
                  f"local_checks={report['telemetry']['local_check_calls']} VSCR={metrics['VSCR_topo']:.6g}", flush=True)
    frontier = pareto(runs)
    total = {"runs": runs, "pareto_frontier": frontier, "public_audit": audit, "sandbox_modes_verified": guard,
             "native_protocol_fixtures": protocols, "assembly_warning_checks": warnings, "cost_usd": 0.0}
    if only is None:
        dump(destination / "mock_matrix_summary.json", total)
        report_md = [
            "# SCM mock host matrix", "", "All runs used scripted sessions at zero model cost.", "",
            "| Configuration | Sessions | Lead turns | LC3 author rounds | Local checks | I-line checks | Horizon findings | VSCR topo | Action F1 | SDR | HFR | Max Sys-RE | Max SubDemand-RE | Max SubDemand-Log10-Err | Pareto |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for name, row in runs.items():
            t, m = row["telemetry"], row["metrics"]
            lead_turn = sum(item["turn_count"] for item in t["sessions"] if item["role"] == "lead")
            cells = [name, t["sessions_created"], lead_turn, len(t["author_rounds"].get("lc3", [])),
                     t["local_check_calls"], len(t["iline_checks"]), len(t["horizon_findings"]),
                     *(f"{m[key]:.9g}" for key in ("VSCR_topo", "Action-Macro-F1", "SDR", "HFR", "Max_Sys_RE",
                                                   "Max_SubDemand_RE", "Max_SubDemand_Log10_Err")),
                     "yes" if name in frontier else ""]
            report_md.append("| " + " | ".join(map(str, cells)) + " |")
        report_md += ["", "Sandbox modes verified " + ", ".join(guard) + ".",
                      "Codex, DSH, and Devin fixture endpoints reused the same native identity for two turns.",
                      "Pareto dimensions include spend, portfolio and local error, closure, action accuracy, deduplication, and horizon fabrication.",
                      "Scripted outcomes exercise control flow and do not measure model capability.", ""]
        (destination / "mock_matrix_summary.md").write_text("\n".join(report_md), encoding="utf-8")
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capsule", type=Path, default=ROOT / "capsule_v1")
    parser.add_argument("--views-dir", type=Path, default=ROOT / "work_views")
    parser.add_argument("--mock-host-test", action="store_true", required=True)
    parser.add_argument("--config", choices=CONFIGS)
    args = parser.parse_args()
    try:
        result = mock_matrix(args.capsule.resolve(), args.views_dir.resolve(), args.config)
    except (OSError, ValueError, RuntimeError, AssertionError) as exc:
        parser.exit(2, f"Mock host verification failed: {exc}\n")
    print(f"Passed mock host verification for {len(result['runs'])} configurations. Model cost $0.")


if __name__ == "__main__":
    main()
