"""Run one v2 method in an isolated, evidence-only macOS workspace."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from evaluate_capsule_v2 import read, score_reuse, score_static, split_lifecycle
from . import live_runner as host
from .export_public_view import verify
from .offline_lca_cli import atomically
from .registry_store import Registry, mechanical_union, merge
from .v2_public_check import check

ROOT = Path(__file__).resolve().parents[1]
STAGE_ROOT = Path("/private/tmp/scm_live_runs_v2")
METHOD_FILES = {k: Path(__file__).parent / "v2_methods" / (v + ".json") for k, v in (
    ("B2", "B2"), ("B2+", "B2_plus"), ("B3", "B3"), ("B3+", "B3_plus"),
    ("B3 + Registry", "B3_registry"), ("A1", "A1"), ("P4_v2", "P4_v2"))}
MODEL_SCHEMA = """Write out/submission.json with keys nodes, deliverables and optional boundaries and cycles.
Nodes are keyed by arbitrary local IDs. Each node has role, unit, positive basis (canonical units per native
unit, multiplied by the ordinary dimensional conversion in task_spec), version, evidence (list of source IDs), inputs and inventory.
Use task_spec.json role_catalog IDs exactly in node.role. Use any consistent node IDs.
Use the requested deliverable_units exactly for functional outputs. Compatible units are allowed on provider and inventory exchanges. Inputs map provider node IDs to
{"amount":"rational or decimal","unit":"provider reference unit"}. Inventory maps channel to the corresponding
amount/unit object. Quantities are per native reference unit. Deliverables map role to matching node ID.
For a successor, add supersedes naming the predecessor ID or the list of superseded IDs. Use a new node ID.
Use physical only for physical ledger rows, with each value as {"amount":"...","unit":"..."}.
Use partition for an explicitly documented allocation rule. Use shares only on an explicit market mix,
where the keys are provider roles and shares are dimensionless. A process recipe is represented in inputs.
Use region and technology as optional strings. Apply the explicit values in location_and_technology when the scope differentiates location or product.
Use measurements.json source_citations_by_role for provenance, physical_balance_ledger for extra physical-row keys,
and boundary_requirements for the current task. Keep unrelated
records and bindings during lifecycle updates.
Inspect D0 and source documents with python3 ../public_task/offline_lca_cli.py --public-dir ../public_task
--workspace . search-d0 QUERY (also list-evidence, search-evidence QUERY, read-evidence ID, get-d0 ID).
The evidence index and complete selected phase documents are also available as files.
For any D0 candidates you choose, python3 ../bin/v2_d0.py ../public_task ID [ID ...] projects their recorded rows
and fixed bindings into v2 JSON. Evaluate candidate compatibility and units yourself.
The offline CLI also accepts save-process (v2 node JSON with id on stdin), bind-provider CONSUMER PROVIDER AMOUNT,
set-root ROLE ID, declare-boundary KEY (JSON on stdin), validate-syntax and export-submission.
Use task_spec.json boundary_checkpoints and boundary_states. Set boundaries as
{"checkpoint": {"state": "CutOff|Horizon|resolved", "source": "source ID", "note": "optional explanation"}}.
When required, use cycles as {"checkpoint ID": {"role": "published physical role", "roles": ["canonical process role"],
"sources": {"makeup": "source ID", "bleed": "source ID", "cutoff": "source ID"}} from cycle_checkpoints.
Run python3 ../bin/v2_public_check.py out/submission.json ../public_task/task_spec.json.
Write the artifact on disk. Keep any progress message brief."""
SEED_POLICY = "Seed is a preregistered repetition index in the prompt. Host sampling seeds are unavailable."


class AdmissionDeferred(RuntimeError):
    pass


def seatbelt(stage, role, check_only=False):
    read_roots = [stage.public, stage.bin, role.cwd]
    write_roots = [role.writable, role.tmp]
    if stage.registry is not None:
        read_roots.append(stage.registry)
        write_roots.append(stage.registry)
    host_caches = [] if check_only else [Path.home() / ".codex", Path.home() / ".dsh", "/private/var/folders"]
    return "\n".join([
        "(version 1)", "(allow default)",
        host.rules("deny file-read*", (STAGE_ROOT, host.STAGE_ROOT, host.HTAM, host.WORKBENCH, host.BRAIN)),
        host.rules("allow file-read*", (STAGE_ROOT, stage.path.parent, stage.path), kind="literal"),
        host.rules("allow file-read*", read_roots),
        "(deny file-write*)",
        host.rules("allow file-write*", (*write_roots, *host_caches)),
        host.rules("allow file-write*", ("/dev/null",), kind="literal"),
        host.rules("deny file-write*", (host.HTAM, host.WORKBENCH, stage.public, stage.bin, role.inbox)),
        *(['(deny network*)'] if check_only else []),
    ])


def wrap(stage, role, args, check_only=False):
    if not isinstance(stage, Stage):
        raise ValueError("Unexpected stage for v2 transport")
    return [str(host.SEATBELT), "-p", seatbelt(stage, role, check_only), *map(str, args)]


class Role(host.Role):
    def __init__(self, stage, name, host, reviewer, *, timeout=900, codex_bin=None, dsh_bin=None):
        if host == "DSH" and timeout == 420:
            timeout = 1800
        super().__init__(stage, name, host, reviewer, timeout=timeout, codex_bin=codex_bin, dsh_bin=dsh_bin)

    def argv(self):
        args = super().argv()
        if self.host == "Codex":
            args += ["-c", "history.persistence=\"none\""]
        return args

    def _codex(self, prompt):
        if self.rpc is None:
            process = subprocess.Popen(wrap(self.stage, self, self.argv()), cwd=self.cwd,
                                       env=host.platform_env(self.tmp, self.host), stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                       bufsize=1, start_new_session=True)
            self.rpc = host.JsonRpc(process, timeout=self.timeout)
            self.rpc.call("initialize", {"clientInfo": {"name": "scm_live_runner_v2", "version": "2.0"}})
            self.rpc.send({"method": "initialized"})
            requested = host.MODELS["Codex"]
            result = self.rpc.call("thread/start", {"cwd": str(self.cwd), "model": requested, "ephemeral": True,
                "sandbox": "danger-full-access", "approvalPolicy": "never",
                "config": {"web_search": "disabled", "mcp_servers": {},
                           "features": dict.fromkeys(("multi_agent", "apps", "browser_use", "computer_use", "plugins", "hooks"), False)}})
            if result.get("model") != requested or Path(result.get("cwd", str(self.cwd))).resolve() != self.cwd:
                raise RuntimeError("Codex did not admit the requested workspace and model")
            self.model_receipt = {"model": result["model"], "ephemeral_requested": True}
            self.id = result["thread"]["id"]
        return host.codex_turn(self.rpc, self.id, prompt)


class Stage:
    def __init__(self, folder, capsule, phase, method, *, prior=None):
        self.path = folder
        self.path.mkdir(mode=0o700, parents=True)
        self.public, self.bin = (self.path / p for p in ("public_task", "bin"))
        self.workspace = self.path / "trusted"
        self.contracts = self.path / "contracts"
        self.registry = self.path / "registry" if method.get("registry") else None
        for p in (self.public, self.bin, self.workspace, self.contracts):
            p.mkdir()
        self.prior_telemetry, self.prior_sessions, self.dsh_admissions = {}, {}, []
        self.polite_dsh = True
        self.dsh_effort = "high"
        self.patch = self.bin / "dsh_patch.json"
        self.devin_config = self.bin / "devin-config.json"
        atomically(self.patch, host.dsh_patch("high"))
        model = host.MODELS["Devin"]
        atomically(self.devin_config, {
            "agent": {"model": model, "subagent_model": model}, "auto_update": False,
            "subagents_enabled": False, "permission_mode": "normal",
            "permissions": {"deny": ["run_subagent", "read_subagent", "fetch"], "allow": [], "ask": []},
            "read_config_from": dict.fromkeys(("agents_standard", "cursor", "windsurf", "claude",
                                               "copilot", "codex", "kiro", "opencode", "zed"), False),
        })
        public = capsule / "public_task"
        verify(public)
        shutil.copyfile(public / "task_spec.json", self.public / "task_spec.json")
        shutil.copyfile(public / "inputs" / (phase + ".json"), self.public / "measurements.json")
        if prior is not None:
            atomically(self.public / "starting_database.json", prior)
        for directory in ("d0_public", "evidence_public"):
            shutil.copytree(public / directory, self.public / directory)
        source_documents = public / "phase_evidence" / phase
        if source_documents.is_dir():
            shutil.copytree(source_documents, self.public / "phase_evidence")
        shutil.copyfile(public / "offline_lca_cli.py", self.public / "offline_lca_cli.py")
        for name in ("offline_lca_cli.py", "v2_d0.py", "v2_public_check.py"):
            shutil.copyfile(Path(__file__).with_name(name), self.bin / name)
        shutil.copyfile(ROOT / "lci_dimensions.py", self.bin / "lci_dimensions.py")
        if self.registry is not None:
            self.registry.mkdir()
            shutil.copyfile(Path(__file__).with_name("registry_store.py"), self.bin / "registry_store.py")
            self.register_existing(prior)
        self.roles = {}

    def register_existing(self, prior):
        if prior is None:
            return
        store = Registry(self.registry / "assets.sqlite")
        for node in prior["nodes"].values():
            if node.get("version"):
                try:
                    store.register(node["role"], node["version"], node)
                except ValueError:
                    pass  # Existing conflicting versions are visible in the unchanged starting database.

    def role(self, name, family):
        role = Role(self, name, family, False, timeout=420)
        self.roles[name] = role
        host.write_text(self.workspace / (name + ".sb"), seatbelt(self, role))
        return role

    def close(self):
        return [f"{role.name}: {exc}" for role in self.roles.values() for exc in close_role(role)]


def close_role(role):
    try:
        role.close()
    except (OSError, ValueError) as exc:
        return [exc]
    return []


def dsh_admit():
    for delay in (0, 15, 30, 60):
        if delay:
            time.sleep(delay)
        if host.external_dsh_count() < 2:
            return
    raise AdmissionDeferred("External htam DSH occupancy remained at least two through bounded admission")


def artifact(role):
    try:
        result = host.role_staged_json(role, role.out / "submission.json", output=True)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"Cannot read {role.name} submission: {exc}") from exc
    if not isinstance(result, dict) or not all(isinstance(result.get(k), dict) for k in ("nodes", "deliverables")):
        raise ValueError("Submission must contain nodes and deliverables objects")
    return result


def put(role, name, value):
    atomically(role.inbox / name, value)


def check_sandbox(stage, role):
    denied_read = [host.HTAM / "README.md", host.WORKBENCH / "README.md", stage.workspace / "private-test"]
    (stage.workspace / "private-test").write_text("hidden")
    # The production probe uses access metadata only and never touches an archive file.
    script = ("import os, pathlib, sys\n"
              "assert not any(os.access(p, os.R_OK) for p in sys.argv[1:4])\n"
              "assert not any(os.access(p, os.W_OK) for p in sys.argv[4:6])\n"
              "assert pathlib.Path('../public_task/measurements.json').is_file()\n"
              "pathlib.Path('out/boundary-check').write_text('ok')\n")
    cmd = wrap(stage, role, [sys.executable, "-c", script, *denied_read, host.HTAM, host.WORKBENCH], True)
    result = subprocess.run(cmd, cwd=role.cwd, env=host.platform_env(role.tmp),
                            capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError("Seatbelt check failed: " + result.stderr.strip())


def common_prompt(stage, phase, method, seed):
    spec = read(stage.public / "task_spec.json")
    phase_instructions = {
        "build": f"Build these deliverables: {', '.join(spec['build_deliverables'])}. Add the requested pinned consumers.",
        "reuse": f"Retain existing nodes and create the scenario deliverables: {', '.join(spec['reuse_deliverables'])}.",
        "update": "Start from starting_database.json and the phase-specific correction records. Preserve all protected "
                  "records and graph dependencies. Consult D0 or earlier evidence only for the scoped revision, "
                  "and record the corrected product identity in technology when applicable.",
    }
    return ("Use only ../public_task and the authorized files in in/. The measurement, scope, and any starting "
            "database are in ../public_task.\n" + phase_instructions[phase] + "\n" + MODEL_SCHEMA +
            "\nUse narrow, source-targeted file inspections. Avoid dumping entire registries or rereading unrelated "
            "records when a scoped lookup suffices.\n" + method["prompt"] + f"\nTrial index {seed}.") + (
            "\nRegistry CLI is python3 ../bin/registry_store.py ../registry/assets.sqlite OP KEY VERSION." if stage.registry else "")


def preserve_start(candidate, starter):
    return {part: {**(starter or {}).get(part, {}), **candidate.get(part, {})}
            for part in ("nodes", "deliverables", "boundaries", "cycles")}


def enforce_writer(method, proposal, prior, restricted):
    if proposal is None or not method.get("single_writer"):
        return proposal, []
    previous = (prior or {}).get("nodes", {})
    rejected = sorted(k for k, n in proposal["nodes"].items()
                      if n.get("role") in restricted and n != previous.get(k))
    return dict(proposal, nodes={k: v for k, v in proposal["nodes"].items() if k not in rejected}), rejected


def adopt_shared(candidate, lead, prior, shared_roles, *, updating=False):
    if candidate is None:
        return None, []
    previous = (prior or {}).get("nodes", {})
    proposed = (lead or {}).get("nodes", {})
    authority = {k: n for k, n in previous.items() if n.get("role") in shared_roles}
    rejected = []
    for key, node in proposed.items():
        if node.get("role") not in shared_roles or authority.get(key) == node:
            continue
        if updating:
            lineage = node.get("supersedes", [])
            lineage = [lineage] if isinstance(lineage, str) else lineage
            approved = (key not in previous and node.get("version") is not None and
                        isinstance(lineage, list) and bool(lineage) and all(
                            k in previous and previous[k].get("role") == node["role"] and
                            previous[k].get("version") != node["version"] for k in lineage))
            if not approved:
                rejected.append(key)
                continue
        authority[key] = node
    outside = {}
    for key, node in candidate["nodes"].items():
        if key not in authority and node.get("role") not in shared_roles:
            outside[key] = node
        elif authority.get(key) != node:
            rejected.append(key)
    return dict(candidate, nodes={**outside, **authority}), sorted(set(rejected))


def assigned_fragment(proposal, scope, prior):
    if proposal is None:
        return None
    if not scope:
        return proposal
    nodes = proposal.get("nodes", {})
    deliverables = {k: v for k, v in proposal.get("deliverables", {}).items() if k in scope}
    previous = (prior or {}).get("nodes", {})
    keep, pending = set(), list(deliverables.values())
    pending.extend(
        nid for nid, n in nodes.items()
        if isinstance(n, dict) and n.get("role") in scope
    )
    if prior:
        # Include edits to assigned existing consumers even when the fragment omits unchanged root bindings.
        pending.extend(v for k, v in prior.get("deliverables", {}).items() if k in scope)
    while pending:
        node = pending.pop()
        if node in keep or node not in nodes:
            continue
        keep.add(node)
        pending.extend(nodes[node].get("inputs", {}))
    selected = {k: n for k, n in nodes.items() if k in keep and n != previous.get(k)}
    return dict(proposal, nodes=selected, deliverables=deliverables)


def solve(stage, phase, method, family, seed, prior, *, dry=False, simulate=None):
    host.wrapped = wrap
    common = common_prompt(stage, phase, method, seed)
    spec = read(stage.public / "task_spec.json")
    phase_plan = read(stage.public / "measurements.json")
    routine = spec["coupling"] == "routine"
    budget = method["routine_turns" if routine else "build_turns"]
    token_cap = (225000 if routine else 450000) if method["name"] != "B2" else 120000
    arch = method["architecture"]
    trace = {"workflow_turn_cap": budget, "token_dispatch_cap": token_cap,
             "seed_policy": SEED_POLICY, "architecture": arch, "events": [], "dispatch": []}
    lock = Lock()

    def role(name):
        item = stage.role(name, family)
        check_sandbox(stage, item)
        return item

    def turn(item, prompt, round_index):
        if not 1 <= round_index <= budget:
            raise ValueError("Method exceeded its workflow-round cap")
        with lock:
            used = sum(max(t["tokens"].get("total_tokens", 0),
                           t["tokens"].get("input_tokens", 0) + t["tokens"].get("output_tokens", 0))
                       for r in stage.roles.values() for t in r.turns)
            if used >= token_cap:
                trace["events"].append({"token_dispatch_cap_reached": used, "role": item.name})
                return
            trace["dispatch"].append({"role": item.name, "round": round_index, "tokens_before": used})
        if dry:
            if simulate is not None:
                mock = simulate(item.name, phase)
                if mock is not None:
                    atomically(item.out / "submission.json", mock)
            return
        if family == "DSH" and host.external_dsh_count() >= 2:
            dsh_admit()
        item.turn(common + "\n\n" + prompt)

    if arch == "single":
        author = role("author")
        turn(author, "Author the full model, preserving the starting database records where required.", 1)
        for round_index in range(2, budget + 1):
            turn(author, "Inspect and correct your current submission against the task documents and local checker.", round_index)
        return artifact(author), trace

    groups = phase_plan.get("route_groups", spec["route_groups"])
    if len(groups) != 2 or not all(isinstance(group, list) for group in groups):
        raise ValueError("A two-agent task requires two explicit work assignments")
    shared = set(spec.get("shared_roles", ()))
    lead_assets, planning = None, ""
    registry = Registry(stage.registry / "assets.sqlite") if stage.registry else None
    if registry is not None:
        trace["registry_start"] = registry.manifest()
    if arch == "governed":
        lead = role("lead")
        focus = ("Write only the shared records and newly needed dependencies, plus a brief plan for branch authors. "
                 "Do not author the consumer routes. The shared roles are " + ", ".join(sorted(shared)) + "."
                 if shared else "Give a short lead plan. Leave all modeling to the branch workers.")
        turn(lead, "Plan evidence coverage, branch work, canonical bases and version pins. " + focus
             + (" You alone may author or revise these shared records." if method.get("single_writer") else ""), 1)
        lead_assets, planning = artifact(lead), lead.last_text[:6000]

    workers = [role("worker-1"), role("worker-2")]

    def author(index):
        item, scope = workers[index], groups[index]
        if lead_assets is not None:
            put(item, "lead_assets.json", lead_assets)
        if arch == "parallel_prompt":
            put(item, "common_coordination.json", {"shared_roles": sorted(shared), "assignments": groups})
        detail = "Your branch assignments are " + ", ".join(scope) + ". Submit the assigned model fragment."
        if not scope:
            detail = "Audit and construct the background portion of the routine task. Supply a supporting fragment for the primary author."
        if method.get("single_writer"):
            detail += " Bind lead-owned shared assets without editing them."
        if planning:
            detail += "\nLead plan\n" + planning
        turn(item, detail, (1 if routine else 2) if arch == "governed" else 1)
        proposal, rejected = enforce_writer(method, artifact(item), prior, shared)
        proposal = assigned_fragment(proposal, scope, prior) if scope else proposal
        return item.name, proposal, rejected

    if family == "DSH":
        fragments = [author(i) for i in (0, 1)]
    else:
        with ThreadPoolExecutor(max_workers=2) as executor:
            fragments = list(executor.map(author, (0, 1)))
    candidates = {name: value for name, value, _ in fragments if value is not None}
    for name, _, rejected in fragments:
        trace["events"].append({"role": name, "single_writer_rejections": rejected})
    if lead_assets is not None:
        support = dict(lead_assets, deliverables={})
        if method.get("single_writer") and prior is not None:
            previous = prior["nodes"]
            support["nodes"] = {key: node for key, node in support["nodes"].items() if key not in previous}
            support["boundaries"] = {}
            support["cycles"] = {key: value for key, value in support.get("cycles", {}).items()
                                 if key not in prior.get("cycles", {})}
        candidates["lead"] = support
    if arch == "parallel_registry":
        combined, conflicts = merge(candidates, preserved_ids=(prior or {}).get("nodes", {}))
        trace["registry_after_authoring"] = registry.manifest()
    else:
        combined, conflicts = mechanical_union(candidates)
    trace["events"].append({"mechanical_conflicts": conflicts})
    if not candidates:
        combined = None
    elif prior is not None:
        combined = preserve_start(combined, prior)
    if arch in {"parallel", "parallel_prompt"}:
        # An independent branch or incomplete union goes to the scientific scorer as submitted.
        return combined, trace

    reviewer = role("integrator" if arch == "parallel_registry" else "reviewer")
    if combined is not None:
        put(reviewer, "merged.json", combined)
    put(reviewer, "merge_conflicts.json", conflicts)
    turn(reviewer, "Check the mechanical draft against the evidence and local checker. Reconcile only science or binding defects "
         "and emit the final integrated graph. Preserve protected records and any authorized versioned successors."
         + (" Lead-owned nodes are immutable in this turn." if method.get("single_writer") else ""), 2 if routine else budget)
    final = artifact(reviewer) or combined
    if registry is not None:
        trace["registry_after_integration"] = registry.manifest()
    if final is not None and method.get("single_writer"):
        final, rejected = adopt_shared(final, lead_assets, prior, shared, updating=phase == "update")
        trace["events"].append({"integration_single_writer_rejections": rejected})
    return final, trace


def run(capsule, method_name, track, family, seed, result_path, *, dry=False, verify_run=None):
    capsule = capsule.resolve()
    if verify_run is not None:
        verify_run()
    if not (capsule.is_relative_to(ROOT / "capsules_v2_dev") or
            capsule.is_relative_to(ROOT / "capsules_v21_heldout")):
        raise ValueError("Capsule outside v2 workspaces")
    if capsule.is_relative_to(ROOT / "capsules_v21_heldout") and verify_run is None:
        raise ValueError("Held-Out execution requires frozen campaign admission")
    result_path.parent.mkdir(parents=True, exist_ok=True)
    method = read(METHOD_FILES[method_name])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stage_root = STAGE_ROOT / f"{capsule.name}-{stamp}-{os.getpid()}"
    result = {"capsule": capsule.name, "method": method_name, "track": track, "family": family,
              "model": host.MODELS[family], "seed": seed, "phases": {}, "status": "running"}
    if family == "DSH":
        result.update(dsh_effort="high", max_parallel_workers=1)
    prior, costs = None, []
    phases = ["build", "reuse", "update"] if track == "A" else ["update"]
    if track != "A":
        prior = read(capsule / "public_task" / "starting_databases" / (track + ".json"))
    try:
        if family == "DSH" and not dry:
            dsh_admit()
        for phase in phases:
            stage = Stage(stage_root / phase, capsule, phase, method, prior=prior)
            begin = time.monotonic()
            info = result["phases"].setdefault(phase, {})
            try:
                if verify_run is not None:
                    verify_run()
                submission, trace = solve(stage, phase, method, family, seed, prior, dry=dry)
                info.update(trace=trace)
                info["dispatch_budget_exhausted"] = any("token_dispatch_cap_reached" in event
                                                        for event in trace["events"])
                called = {entry["role"] for entry in trace["dispatch"]}
                info["mechanism_complete"] = called == stage.roles.keys()
                if dry:
                    continue
                if submission is None:
                    submission = {"nodes": {}, "deliverables": {}}
                output = result_path.parent / f"{phase}_submission.json"
                atomically(output, submission)
                info["submission_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
                info["public_warnings"] = []
                info["public_errors"] = check(submission, read(stage.public / "task_spec.json"),
                                              warnings=info["public_warnings"])
                contract = read(capsule / "private" / "v2_contract.json")
                if phase == "build":
                    info["metrics"] = score_static(contract, submission)
                elif phase == "reuse":
                    info["metrics"] = score_reuse(contract, prior, submission)
                else:
                    info["metrics"] = split_lifecycle(contract, prior, submission)
                prior = submission
            finally:
                info["wall_time_seconds"] = time.monotonic() - begin
                info["close_errors"] = stage.close()
                if family == "DSH":
                    info["dsh_admissions"] = stage.dsh_admissions
                sessions = [role.metering(host.PRICES) for role in stage.roles.values() if role.turns]
                info["sessions"] = sessions
                info["metering_complete"] = bool(sessions) and all(r["metering_complete"] for r in sessions)
                priced = [r["estimated_api_cost_usd"] for r in sessions]
                info["cost_usd"] = sum(priced) if priced and all(p is not None for p in priced) else None
                costs.append(info["cost_usd"])
                if phase == "reuse" and "metrics" in info and costs[0] and costs[-1] is not None:
                    info["metrics"]["Inc_Cost_Ratio"] = costs[-1] / costs[0]
                atomically(result_path, result)
        result["status"] = "dry_checked" if dry else "completed"
    except Exception as exc:
        error = str(exc)
        if family == "Devin" and ("-32011" in error or "resource_exhausted" in error or "daily quota" in error):
            result["status"] = "quota_blocked"
        elif isinstance(exc, AdmissionDeferred) or (family == "DSH" and any(
                phrase in error for phrase in ("contention", "capacity saturated"))):
            result["status"] = "deferred"
        else:
            result["status"] = "failed"
        result["error"] = error
    sessions = [s for info in result["phases"].values() for s in info.get("sessions", [])]
    result["claude_sessions"] = sum("claude" in s["model"].lower() for s in sessions)
    result["claude_usd"] = 0.0 if not result["claude_sessions"] else None
    result["cost_usd"] = sum(costs) if costs and all(p is not None for p in costs) else None
    result["metering_complete"] = bool(sessions) and all(s["metering_complete"] for s in sessions)
    result["mechanism_complete"] = bool(result["phases"]) and all(
        p.get("mechanism_complete", False) for p in result["phases"].values())
    atomically(result_path, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capsule", type=Path)
    parser.add_argument("--method", choices=METHOD_FILES, required=True)
    parser.add_argument("--track", choices=("A", "DB_Unified", "DB_Split"), default="A")
    parser.add_argument("--family", choices=host.MODELS, default="Codex")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "out/v2_validity"):
        parser.error("Dev outputs must be under out/v2_validity")
    result = run(args.capsule, args.method, args.track, args.family, args.seed, out, dry=args.dry)
    print(result["status"], result.get("error", ""))
    sys.exit(result["status"] not in {"completed", "dry_checked"})


if __name__ == "__main__":
    main()
