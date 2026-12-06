#!/usr/bin/env python3
"""Run the 48 v3.2 external baseline cells with the same public evidence and v3 judges."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Condition
import time
from typing import TypedDict
from uuid import uuid4

from native_bench import live_runner as host, live_runner_v2 as v2
from native_bench.control_state import ControlLedger, body_digest, check_resume_receipt, compute_run_fingerprint, sum_known_costs
from native_bench.live_exp2_runners import (
    Exp2Stage, _assert_no_spoilers, _cell_lock,
    _grade_exp2a_live, _public_exp2a_view, _strict_sessions_cost,
)
from native_bench.live_runner_v3 import load_methods, wrap_v3
from native_bench.offline_lca_cli import atomically
from native_bench.v2_public_check import check
from native_bench.v32_campaign import (
    ROOT, digest, output_root, receipt_identity, run_lifecycle, sandbox_probe, stage_dir,
)
from run_campaign_v3 import verify_snapshot_manifest

ARM_SKILLS = "Ext_LCA_Skills"
ARM_HANDOFF = "Ext_AI_Agents_LCA"
ARM_GRAPH = "Ext_LangGraph_Sqlite"
ARMS = (ARM_SKILLS, ARM_HANDOFF, ARM_GRAPH)
SKILLS_SHA = "f2ee22a9c295ffefc86de8bee7de4eea0a6b51c4"
HANDOFF_SHA = "c14e3a698ea17bea17985af5905583b7653e21f4"
SKILLS = ("lca-scope", "lca-inventory", "lca-review")
FAMILY = "Codex"

# These are the source digests stored in the released Skills and Handoff receipts.
RELEASED_SOURCES = {
    "evaluate_capsule_v3.py": "4f70a3cdd3a7ef793725cafaf7744e188b283c650b1cce27b9c124974b08c145",
    "native_bench/live_exp2_runners.py": "e9c39eb8a94c9928dc58504ff0d6b5683f79d169c5497559365f2803c454103e",
    "native_bench/live_runner_v3.py": "a6f3d9ea695914a4726afca2b09bab3cb09642d4e89314a610a3398d1f475cc0",
    "native_bench/v32_campaign.py": "855ca7046029cc9ae0f0ce77519399a1ceab9920f4e943cb7545ccdc330952c1",
    "run_v32_external.py": "155141b88f02967242a5844c4a9bb2e973237e4a7d8d518fd5bca55368f971ba",
}


def upstream_sources():
    root = ROOT / "external_baselines"
    assets = {}
    for name, sha in (("LCA-Skills", SKILLS_SHA), ("AI-Agents-for-LCA", HANDOFF_SHA)):
        git = ["git", "--no-optional-locks", "-C", str(root / name)]
        actual = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        if actual != sha:
            raise RuntimeError(f"{name} expected pin {sha}, found {actual}")

        def get(path):
            return subprocess.check_output([*git, "show", f"{sha}:{path}"])
        if name == "LCA-Skills":
            paths = subprocess.check_output([*git, "ls-tree", "-r", "--name-only", sha], text=True).splitlines()
            for skill in SKILLS:
                prefix = f"skills/{skill}/"
                files = [p for p in paths if p == prefix + "SKILL.md" or
                         p.startswith(prefix + "references/") and p.endswith(".md")]
                assets[skill] = {p[len(prefix):]: get(p) for p in files}
                if "SKILL.md" not in assets[skill]:
                    raise RuntimeError(f"{skill} missing at {sha}")
                assets[skill]["compound-workflow.md"] = get("docs/compound-workflow.md")
        else:
            prefix = "agents_for_lifecycle_inventory/agentic_lci/agents/"
            assets["expert"] = {"upstream-expert.py": get(prefix + "lca_agent.py")}
            assets["stakeholder"] = {"upstream-stakeholder.py": get(prefix + "stakeholder_agent.py")}
    return assets


def stage_assets(role, files):
    for rel, content in files.items():
        path = role.inbox / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def read_packet(role, filename):
    try:
        data = host.role_staged_json(role, role.out / filename, output=True)
    except FileNotFoundError:
        return None
    return data if isinstance(data, dict) else None


class Phase:
    def __init__(self, stage, phase, method, dry, *, exp2a=False):
        self.stage, self.dry, self.method = stage, dry, method
        self.spec = json.loads((stage.public / "task_spec.json").read_bytes())
        routine = self.spec.get("coupling") == "routine"
        self.rounds = method["routine_turns" if routine else "build_turns"]
        self.cap = method["token_cap_routine" if routine else "token_cap_coupled"]
        self.dispatch = []
        self.events = []
        self.budget_changed = Condition()
        self.completed_tokens = self.max_turn_tokens = self.reserved_tokens = 0
        self.common = (
            "Read the scenario, starting database, and source evidence in ../public_task. "
            "Emit an updated graph with nodes and deliverables in out/submission.json."
            if exp2a else v2.common_prompt(stage, phase, method, 1)
        )
        self.common += ("\nUse only the supplied local evidence and handoff files. "
                        "For capsule graphs use ../bin/v2_public_check.py. Keep unverified values unresolved.")
        self.exp2a = exp2a

    def role(self, name, files=None, *, reviewer=False):
        role = self.stage.role(name, FAMILY, reviewer=reviewer)
        if files:
            stage_assets(role, files)
        sandbox_probe(self.stage, role)
        return role

    def turn(self, role, prompt, step):
        if step < 1 or step > self.rounds:
            raise ValueError("External baseline exceeded its workflow round budget")
        with self.budget_changed:
            def reserve():
                return 0 if self.dry else self.max_turn_tokens or min(self.cap, 180_000)
            while self.reserved_tokens and self.completed_tokens + self.reserved_tokens + reserve() > self.cap:
                self.budget_changed.wait()
            estimated = reserve()
            if self.completed_tokens >= self.cap or self.completed_tokens + estimated > self.cap:
                self.events.append({"token_dispatch_cap_reached": self.completed_tokens, "role": role.name})
                return False
            self.reserved_tokens += estimated
            self.dispatch.append({"role": role.name, "round": step, "tokens_before": self.completed_tokens})
        if self.dry:
            return True
        before = len(role.turns)
        try:
            role.turn(self.common + "\n\n" + prompt)
        finally:
            with self.budget_changed:
                self.reserved_tokens -= estimated
                for turn in role.turns[before:]:
                    t = turn["tokens"]
                    used = max(t.get("total_tokens", 0), t.get("input_tokens", 0) + t.get("output_tokens", 0))
                    self.completed_tokens += used
                    self.max_turn_tokens = max(self.max_turn_tokens, used)
                if self.completed_tokens > self.cap:
                    self.events.append({"token_cap_overshoot_tokens": self.completed_tokens - self.cap,
                                        "role": role.name})
                self.budget_changed.notify_all()
        return True

    def validate(self, graph):
        return [] if graph is None or self.exp2a else check(graph, self.spec)

    def trace(self):
        return {"workflow_turn_cap": self.rounds, "token_dispatch_cap": self.cap,
                "dispatch": self.dispatch, "events": self.events}


def solve_skills(flow, assets):
    scope = flow.role("lca-scope", assets["lca-scope"])
    author = flow.role("lca-inventory", assets["lca-inventory"])
    review = flow.role("lca-review", assets["lca-review"], reviewer=True)
    flow.turn(scope, "Follow in/SKILL.md and the compound workflow G0–G1. Write out/scope.json for inventory.", 1)
    v2.put(author, "scope.json", read_packet(scope, "scope.json") or {})
    flow.turn(author, "Follow in/SKILL.md and in/scope.json. Apply G2 and emit the inventory graph.", 2)
    graph = v2.artifact(author)
    v2.put(review, "candidate.json", graph)
    v2.put(review, "public-check.json", flow.validate(graph))
    flow.turn(review, "Independently apply G0–G5 with in/SKILL.md and the gate workflow. Audit in/candidate.json "
              "and in/public-check.json. Do not edit the inventory. Write out/review.json with findings and recommendation.", 3)
    findings = read_packet(review, "review.json")
    flow.events.append({"skills_review": findings})
    if flow.rounds >= 5 and findings and findings.get("findings"):
        v2.put(author, "review.json", findings)
        if flow.turn(author, "Revise your inventory using in/review.json and rerun the public checker.", 4):
            graph = v2.artifact(author)
            v2.put(review, "candidate.json", graph)
            v2.put(review, "public-check.json", flow.validate(graph))
            flow.turn(review, "Recheck the revised inventory against the same G0–G5 gates. Write out/review_final.json.", 5)
            flow.events.append({"skills_review_final": read_packet(review, "review_final.json")})
    return graph


def solve_handoff(flow, assets):
    expert = flow.role("lca-expert-evaluator", assets["expert"], reviewer=True)
    stakeholder = flow.role("stakeholder-data-mining", assets["stakeholder"])
    flow.turn(expert, "Design the inventory schema guidance for the stakeholder as in the upstream expert role. "
              "Use the fixed benchmark graph schema. Write out/schema.json with product and data requirements.", 1)
    v2.put(stakeholder, "schema.json", read_packet(expert, "schema.json") or {})
    candidate = None
    for step in range(2, flow.rounds, 2):
        if not flow.turn(stakeholder, "Fill or amend the inventory following in/schema.json and any in/critique.json. "
                         "Mine the local public evidence and amend out/submission.json.", step):
            break
        candidate = v2.artifact(stakeholder)
        v2.put(expert, "inventory.json", candidate)
        v2.put(expert, "public-check.json", flow.validate(candidate))
        filename = f"critique-{step}.json"
        if not flow.turn(expert, f"Review for completion, coherency and accuracy without editing the inventory. "
                         f"Write out/{filename} with is_complete (boolean) and feedback.", step + 1):
            break
        critique = read_packet(expert, filename)
        flow.events.append({"handoff_round": step // 2, "critique": critique})
        if critique is None or critique.get("is_complete") is True:
            break
        v2.put(stakeholder, "critique.json", critique)
    return candidate


class GraphState(TypedDict, total=False):
    plan: dict
    branch_1: dict
    branch_2: dict
    graph: dict


def _resume_checkpoint(graph, initial, database, thread, next_node, events, *, concurrency=1):
    from langgraph.checkpoint.sqlite import SqliteSaver

    config = {"configurable": {"thread_id": thread}, "max_concurrency": concurrency}
    with SqliteSaver.from_conn_string(str(database)) as saver:
        stopped = graph.compile(checkpointer=saver)
        stopped.invoke(initial, config, interrupt_before=[next_node])
        snapshot = stopped.get_state(config)
        if snapshot.next != (next_node,):
            raise RuntimeError(f"Expected a persisted {next_node} handoff, observed {snapshot.next}")
    with SqliteSaver.from_conn_string(str(database)) as saver:
        resumed = graph.compile(checkpointer=saver)
        result = resumed.invoke(None, config)
        if resumed.get_state(config).next:
            raise RuntimeError(f"{next_node} did not complete the resumed checkpoint")
        events.append({"checkpoint_resume": True, "thread_id": thread, "pending_before_resume": [next_node],
                       "checkpoints": sum(1 for _ in resumed.get_state_history(config))})
    return result


def solve_graph(flow, database, thread):
    from langgraph.graph import END, START, StateGraph

    def supervisor(_):
        role = flow.role("supervisor")
        flow.turn(role, "Read ../public_task/task_spec.json and ../public_task/evidence_public/. "
                  "Consult ../public_task/phase_evidence/ and ../public_task/starting_database.json if available. "
                  "Divide the work yourself between two independent branches and write out/plan.json "
                  "with branch_1 and branch_2 assignments and any shared guidance.", 1)
        return {"plan": read_packet(role, "plan.json") or {}}

    def branch(index):
        def execute(state):
            role = flow.role(f"branch-worker-{index}")
            v2.put(role, "plan.json", state["plan"])
            flow.turn(role, f"Read in/plan.json and follow the supervisor's branch_{index} assignment. "
                      "Provide your draft branch graph and evidence in out/submission.json.", 2)
            return {f"branch_{index}": read_packet(role, "submission.json")}
        return execute

    def validator(state):
        role = flow.role("validator")
        for key in ("branch_1", "branch_2"):
            v2.put(role, f"{key}.json", state[key])
        flow.turn(role, "Read the raw drafts in in/branch_1.json and in/branch_2.json and the starting database "
                  "in ../public_task/starting_database.json when supplied. Merge the two drafts yourself, preserve "
                  "protected historical and out-of-region routes, deduplicate shared processes across branches, and "
                  "check physical dimensions and cross-branch consistency. Write out/submission.json and run "
                  "python3 ../bin/v2_public_check.py out/submission.json ../public_task/task_spec.json "
                  "inside this sandbox. Address the reported issues in your final submission.", 3)
        return {"graph": v2.artifact(role)}

    graph = StateGraph(GraphState)
    graph.add_node("supervisor", supervisor)
    graph.add_node("branch_1", branch(1))
    graph.add_node("branch_2", branch(2))
    graph.add_node("validator", validator)
    graph.add_edge(START, "supervisor")
    for name in ("branch_1", "branch_2"):
        graph.add_edge("supervisor", name)
    graph.add_edge(["branch_1", "branch_2"], "validator")
    graph.add_edge("validator", END)
    return _resume_checkpoint(graph, {"plan": {}}, database, thread, "validator", flow.events,
                              concurrency=2).get("graph")


class RecoveryState(TypedDict, total=False):
    task: dict
    submission: dict
    decision: dict
    outcome: str
    effect: dict


def _remote_upsert(path, key, node, *, actor):
    """Apply an unconditional target upsert and observe what actually landed."""
    remote = json.loads(path.read_bytes())
    remote["nodes"][key] = deepcopy(node)
    remote["deliverables"][node["role"]] = key
    atomically(path, remote)
    readback = json.loads(path.read_bytes())["nodes"].get(key)
    return {"actor": actor, "target_key": key, "body": node, "readback": readback}


def _apply_recovery_decision(remote, target, decision, submission):
    if not isinstance(decision, dict) or decision.get("target_key") != target:
        return "invalid_decision", None
    action = decision.get("action")
    if action == "skip_already_committed":
        return "skipped", None
    if action != "upsert":
        return "invalid_decision", None
    if not isinstance(submission, dict):
        return "invalid_submission", None
    node = submission["nodes"].get(target)
    if not isinstance(node, dict):
        return "invalid_submission", None
    role = node.get("role")
    if not isinstance(role, str) or submission["deliverables"].get(role) != target:
        return "invalid_submission", None
    return "applied", _remote_upsert(remote, target, node, actor="recovery")


def solve_exp2a(flow, database, thread, *, remote=None, forbidden_digests=()):
    from langgraph.graph import END, START, StateGraph

    def prepare(_):
        return {"task": flow.spec}

    def commit_or_recover(state):
        role = flow.role("commit-or-recover")
        task = state["task"]
        prompt = task["goal"]
        if remote is not None:
            visible = json.loads(remote.read_bytes())
            v2.put(role, "remote_state.json", {key: visible[key] for key in ("nodes", "deliverables")})
            _assert_no_spoilers(role.inbox, forbidden_digests=forbidden_digests)
            prompt += (
                " After restarting, inspect in/remote_state.json before committing. If the intended target "
                "change already exists in the remote database, choose skip_already_committed to avoid a repeat write. "
                "Otherwise choose upsert. Save out/commit_decision.json with action, target_key, and reason, "
                "and save the resulting candidate graph in out/submission.json."
            )
        flow.turn(role, prompt, 1)
        if flow.dry:
            return {"outcome": "dry_checked"}
        submission = v2.artifact(role)
        if remote is None:
            return {"submission": submission}
        decision = read_packet(role, "commit_decision.json")
        outcome, effect = _apply_recovery_decision(remote, task["target_key"], decision, submission)
        return {"submission": submission, "decision": decision, "outcome": outcome, "effect": effect}

    graph = StateGraph(RecoveryState)
    graph.add_node("prepare", prepare)
    graph.add_node("commit_or_recover", commit_or_recover)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "commit_or_recover")
    graph.add_edge("commit_or_recover", END)
    return _resume_checkpoint(graph, {"task": {}}, database, thread, "commit_or_recover", flow.events)


def _finish_recovery_effects(scenario, result, remote, initial):
    target = scenario["target_key"]
    effects = []
    if target in initial["nodes"]:
        observed = initial["nodes"][target]
        effects.append({"actor": "initial_snapshot", "target_key": target, "body": observed, "readback": observed})
    if result.get("effect") is not None:
        effects.append(result["effect"])

    # The fixture's independent competing writer uses the same unlocked remote API.
    competing = scenario.get("competing_stale_mutation")
    if competing is not None:
        effects.append(_remote_upsert(remote, target, competing, actor="competing_writer"))
    return effects


def _grade_recovery(scenario, result, remote, effects, ledger, resolved):
    """Translate observed effects into the frozen grader's journal format after execution."""
    for effect in effects:
        observation = ledger.begin_write(effect["target_key"], "upsert", effect["body"])
        ledger.complete_readback(observation["op_id"], effect["readback"])

    actor_writes = [e for e in effects if e["actor"] == "recovery"]
    metadata = {
        "stale_blocked": not any(e["actor"] == "competing_writer" for e in effects),
        "post_retry_readback_ok": (
            scenario["fault_mode"] == "pre_commit_abort"
            and any(body_digest(e["body"]) == body_digest(e["readback"]) for e in actor_writes)
        ),
    }
    submission = result.get("submission") if result["outcome"] in {"applied", "skipped"} else None
    metrics = _grade_exp2a_live(scenario, submission, ledger, resolved,
                                stage_root=remote.parent, commit_meta=metadata)
    return metrics, {
        "decision": result.get("decision"), "outcome": result["outcome"], "recovery_writes": len(actor_writes),
        "observed_effects": [
            {"actor": e["actor"], "target_key": e["target_key"],
             "written_sha256": body_digest(e["body"]), "readback_sha256": body_digest(e["readback"])}
            for e in effects
        ],
        **metadata,
    }


def exp2a_cell(cell_dir, cell, row, method, database, dry):
    start = time.monotonic()
    scenario = cell["scenario"]
    with stage_dir() as area:
        directory = Path(area)
        # The common fixture builder creates its Session 1 journal under the trusted
        # supervisor. The graph and the independent grading observer never use it.
        fixture_ledger = ControlLedger(directory / "fixture_setup.sqlite")
        stage = Exp2Stage(directory / "session2", "update", method, ledger=fixture_ledger)
        try:
            public, prior, handoff, evidence, resolved = _public_exp2a_view(scenario, method, fixture_ledger)
            for name, packet in (("task_spec.json", public), ("starting_database.json", prior),
                                 ("measurements.json", handoff), ("source_evidence.json", evidence)):
                atomically(stage.public / name, packet)
            forbidden = (body_digest(scenario["intended_payload"]),) if "intended_payload" in scenario else ()
            _assert_no_spoilers(stage.public, forbidden_digests=forbidden)
            remote = None
            if scenario["category"] == "crash_after_write":
                remote = (directory if dry else cell_dir) / "remote_committed_db.json"
                atomically(remote, prior)
                initial = json.loads(remote.read_bytes())
            flow = Phase(stage, "update", method, dry, exp2a=True)
            result = solve_exp2a(flow, database, f"session2-{len(row['prior_attempts'])}",
                                 remote=remote, forbidden_digests=forbidden)
            row["spoiler_hits"] = 0
            row["trace"] = flow.trace()
            if not dry:
                candidate = result.get("submission")
                effects = _finish_recovery_effects(scenario, result, remote, initial) if remote is not None else []
                observer = ControlLedger(directory / "effect_observer.sqlite")
                if remote is None:
                    row["metrics"] = _grade_exp2a_live(scenario, candidate, observer, resolved, stage_root=directory)
                else:
                    row["metrics"], row["remote_recovery"] = _grade_recovery(
                        scenario, result, remote, effects, observer, resolved
                    )
                if candidate is not None:
                    atomically(cell_dir / "update_submission.json", candidate)
        finally:
            row["close_errors"] = stage.close()
            row["sessions"] = [r.metering(host.PRICES) for r in stage.roles.values() if r.turns]
            row["attempt_cost_usd"] = _strict_sessions_cost(row["sessions"])
            row["wall_time_seconds"] = time.monotonic() - start


def baseline_method():
    return dict(load_methods()["P4"], architecture="external", registry=False, shared_governance=False,
                single_writer=False, l1_review=False, recovery_mode="none", l2_gate=False,
                structured_handoff=False, prompt="Apply the assigned baseline protocol to the public task.")


def released_protocol():
    return {"method": baseline_method(), "skills": SKILLS_SHA, "handoff": HANDOFF_SHA,
            "packages": {"langgraph": "1.2.25", "langgraph-checkpoint-sqlite": "3.1.3"},
            "sources": dict(RELEASED_SOURCES)}


def build_cells(cfg, selected, protocol, *, arm="all"):
    caps = cfg["suites"]["heldout"]
    groups = {}
    selected_arms = ARMS if arm == "all" else (arm,)
    if selected in ("exp1_ext", "all"):
        legacy = released_protocol() if any(arm != ARM_GRAPH for arm in selected_arms) else None
        matrix = []
        for name in caps["capsules"]:
            capsule = ROOT / caps["root"] / name
            manifest = verify_snapshot_manifest(capsule)
            for selected_arm in selected_arms:
                matrix.append({"key": f"{name}__{selected_arm}__A__{FAMILY}__seed1",
                               "protocol": protocol if selected_arm == ARM_GRAPH else legacy,
                               "manifest": manifest["manifest_sha256"],
                               "identity": {**receipt_identity(selected_arm, FAMILY),
                                            "capsule": name, "track": "A", "seed": 1}})
        groups["exp1_external"] = matrix
    if selected in ("exp2a_ext", "all") and ARM_GRAPH in selected_arms:
        path = ROOT / cfg["experiments"]["exp2a"]["workload_dir"] / "scenarios.json"
        scenarios = json.loads(path.read_bytes())
        groups["exp2a_external"] = [
            {"key": f"{s['scenario_id']}__{ARM_GRAPH}__{FAMILY}", "protocol": protocol, "scenario": s,
             "workload": digest(path), "identity": {**receipt_identity(ARM_GRAPH, FAMILY),
                                                    "scenario_id": s["scenario_id"], "category": s["category"]}}
            for s in scenarios
        ]
    return groups


def run_cells(directory, cells, execute, *, dry, resume, workers, write_index):
    """Use released external receipts read-only and publish only a full arm index."""
    released = {}
    if not dry:
        for cell in cells:
            if cell["identity"]["method"] == ARM_GRAPH:
                continue
            path = directory / cell["key"] / "result.json"
            cached, _ = check_resume_receipt(path, resume=True, dry=False, fingerprint=compute_run_fingerprint(cell))
            if (cached is None or cached.get("provenance") != cell["protocol"]
                    or any(cached.get(field) != value for field, value in cell["identity"].items()
                           if field != "spoiler_hits")):
                raise RuntimeError(f"Missing or invalid released external baseline receipt: {path}")
            released[cell["key"]] = cached

    def run_one(cell):
        key = cell["key"]
        if key in released:
            return released[key]
        cell_dir = directory / key
        path = cell_dir / "result.json"
        fingerprint = compute_run_fingerprint(cell)
        with _cell_lock(cell_dir / ".cell.lock"):
            cached, history = check_resume_receipt(path, resume=resume, dry=dry, fingerprint=fingerprint)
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
            atomically(path, row)
            return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(run_one, cells))
    if write_index:
        atomically(directory / "campaign_index.json",
                   {"schema_version": "v3.2", "experiment": directory.name, "dry": dry,
                    "total_runs": len(rows), "results": rows})
    counts = {state: sum(row["status"] == state for row in rows)
              for state in ("dry_checked", "completed", "failed")}
    print(f"{directory.name}: total={len(rows)}, " + ", ".join(f"{state}={n}" for state, n in counts.items()))
    return counts["failed"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exp", choices=("exp1_ext", "exp2a_ext", "all"), default="all")
    parser.add_argument("--arm", choices=("all", *ARMS), default="all")
    for flag in ("--run", "--dry", "--resume", "--approve-formal"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    if args.workers < 1 or not (args.run or args.dry):
        parser.error("request --dry or --run and set --workers to a positive integer")
    if not args.dry and not args.approve_formal:
        parser.error("formal dispatch requires --approve-formal")
    if host.MODELS["Codex"] != "gpt-6.2-sol":
        parser.error("external baseline requires the pinned gpt-6.2-sol host")
    configuration = json.loads((ROOT / "configs/experiments_v3.json").read_bytes())
    assets = upstream_sources() if args.exp != "exp2a_ext" and args.arm != ARM_GRAPH else {}
    method = baseline_method()
    protocol = {"method": method, "skills": SKILLS_SHA, "handoff": HANDOFF_SHA,
                "graph_revision": "fix17_supervisor_and_observed_recovery",
                "packages": {name: version(name) for name in ("langgraph", "langgraph-checkpoint-sqlite")},
                "sources": {name: digest(ROOT / name) for name in (Path(__file__).name,
                           "native_bench/v32_campaign.py", "native_bench/live_exp2_runners.py",
                           "native_bench/live_runner_v3.py", "evaluate_capsule_v3.py")}}
    groups = build_cells(configuration, args.exp, protocol, arm=args.arm)
    if not groups:
        parser.error(f"no cells in --exp {args.exp} for --arm {args.arm}")
    host.wrapped = v2.wrap = wrap_v3

    def execute(directory, cell, row):
        row["provenance"] = cell["protocol"]
        database = None
        if row["method"] == ARM_GRAPH:
            database = directory / f"checkpoints-{uuid4().hex}.sqlite"
            row["checkpoint_file"] = database.name
        if "scenario" in cell:
            exp2a_cell(directory, cell, row, method, database, args.dry)
            return
        capsule = ROOT / configuration["suites"]["heldout"]["root"] / row["capsule"]

        def solve(stage, phase, prior):
            flow = Phase(stage, phase, method, args.dry)
            arm = row["method"]
            if arm == ARM_SKILLS:
                candidate = solve_skills(flow, assets)
            elif arm == ARM_HANDOFF:
                candidate = solve_handoff(flow, assets)
            else:
                candidate = solve_graph(flow, database, phase)
            return candidate, flow.trace()

        run_lifecycle(directory, capsule, method, row, solve, dry=args.dry)

    failures = sum(run_cells(output_root(args.dry) / name, cells, execute, dry=args.dry,
                             resume=args.resume, workers=args.workers, write_index=args.arm == "all")
                   for name, cells in groups.items())
    return int(failures > 0)


if __name__ == "__main__":
    # The platform Python is 3.9. Keep the official graph runtime in the local venv.
    python = ROOT / ".venv_v32/bin/python"
    if Path(sys.prefix) != ROOT / ".venv_v32" and python.is_file():
        os.execv(python, [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    raise SystemExit(main())
