"""Unified v3 multi-family runner with persistent control state R_t, AGY (Gemini/Opus) routing, and module ablations."""

import argparse
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from threading import Condition, Lock
import time

import numpy as np

from evaluate_capsule_v2 import number as parse_exact_number
from evaluate_capsule_v3 import (
    compute_production_kpis,
    read,
    score_extension_v3,
    score_maintenance_v3,
    score_static_v3,
)
from lci_dimensions import conversion as convert_lci_unit
from . import agy_driver, host_drivers as drivers, live_runner as host, live_runner_v2 as v2
from .control_state import ControlLedger, opt_nonneg_float, sanitize_prior_attempts, sum_known_costs
from .export_public_view import verify
from .offline_lca_cli import atomically
from .registry_store import Registry, mechanical_union, merge
from .v2_public_check import check


ROOT = Path(__file__).resolve().parents[1]
STAGE_ROOT = Path("/private/tmp/scm_live_runs_v3")
SPECS_PATH = Path(__file__).parent / "v3_methods" / "specs.json"

ALL_HOSTS = {
    "Codex": {"driver": "codex", "model": host.MODELS["Codex"], "billing": "metered_api"},
    "DSH": {"driver": "dsh", "model": host.MODELS["DSH"], "billing": "metered_api"},
    "Devin": {"driver": "devin", "model": host.MODELS["Devin"], "billing": "subscription_free_tier"},
    "AGY_Gemini": {"driver": "agy", "model": agy_driver.DEFAULT_AGY_MODELS["AGY_Gemini"], "billing": "platform_subscription_agy"},
    "AGY_Opus": {"driver": "agy", "model": agy_driver.DEFAULT_AGY_MODELS["AGY_Opus"], "billing": "platform_subscription_agy"},
}


def load_methods():
    return read(SPECS_PATH)


def seatbelt_v3(stage, role, check_only=False):
    read_roots = [Path(stage.public).resolve(), Path(stage.bin).resolve(), Path(role.cwd).resolve()]
    write_roots = [Path(role.writable).resolve(), Path(role.tmp).resolve()]
    extra_deny_reads = []
    extra_deny_writes = []
    if stage.registry is not None:
        reg_res = Path(stage.registry).resolve()
        if role.reviewer:
            extra_deny_reads.append(reg_res)
            extra_deny_writes.append(reg_res)
        else:
            read_roots.append(reg_res)
            write_roots.append(reg_res)
    stage_path_res = Path(stage.path).resolve()
    ws_res = Path(stage.workspace).resolve()
    contracts_res = Path(stage.contracts).resolve()
    host_caches = [] if check_only else [Path.home() / ".codex", Path.home() / ".dsh", "/private/var/folders"]
    return "\n".join([
        "(version 1)",
        "(allow default)",
        host.rules("deny file-read*", (STAGE_ROOT, v2.STAGE_ROOT, host.STAGE_ROOT, ws_res, contracts_res, host.HTAM, host.WORKBENCH, host.BRAIN)),
        host.rules("allow file-read*", (STAGE_ROOT, stage_path_res.parent, stage_path_res), kind="literal"),
        host.rules("allow file-read*", read_roots),
        *([host.rules("deny file-read*", extra_deny_reads)] if extra_deny_reads else []),
        "(deny file-write*)",
        host.rules("allow file-write*", (*write_roots, *host_caches)),
        host.rules("allow file-write*", ("/dev/null",), kind="literal"),
        host.rules("deny file-write*", (host.HTAM, host.WORKBENCH, Path(stage.public).resolve(), Path(stage.bin).resolve(), Path(role.inbox).resolve(), *extra_deny_writes)),
        *(["(deny network*)"] if check_only else []),
    ])


_orig_host_wrapped = host.wrapped
_orig_v2_wrap = v2.wrap


def wrap_v3(stage, role, args, check_only=False):
    if not isinstance(stage, StageV3):
        return _orig_v2_wrap(stage, role, args, check_only=check_only)
    return [str(host.SEATBELT), "-p", seatbelt_v3(stage, role, check_only), *map(str, args)]


host.wrapped = wrap_v3
v2.wrap = wrap_v3


class RoleV3(v2.Role):
    def __init__(self, stage, name, family, *, native_multi_agent=False, reviewer=False, allow_unconfined_agy=False, timeout=420):
        self.native_multi_agent = native_multi_agent
        host_family = family
        if family in {"AGY_Gemini", "AGY_Opus"}:
            # Initialize Role base metadata safely without firing Codex/DSH subprocess.
            host_family = "Codex"
        super().__init__(stage, name, host_family, reviewer, timeout=timeout)
        self.actual_family = family
        self.agy_traces = []
        self._agy_history = []
        self.allow_unconfined_agy = allow_unconfined_agy
        if family in {"AGY_Gemini", "AGY_Opus"}:
            self.model = ALL_HOSTS[family]["model"]
            self.driver = agy_driver.AGYConversationDriver(
                self.model,
                native_orchestrator=native_multi_agent,
                archive_on_close=True,
                allow_unconfined_transport=allow_unconfined_agy,
            )

    def _codex(self, prompt):
        if self.rpc is None:
            process = subprocess.Popen(
                wrap_v3(self.stage, self, self.argv()),
                cwd=self.cwd,
                env=host.platform_env(self.tmp, "Codex"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            self.rpc = host.JsonRpc(process, timeout=self.timeout)
            self.rpc.call("initialize", {"clientInfo": {"name": "scm_live_runner_v3", "version": "3.0"}})
            self.rpc.send({"method": "initialized"})
            requested = host.MODELS["Codex"]
            result = self.rpc.call(
                "thread/start",
                {
                    "cwd": str(self.cwd),
                    "model": requested,
                    "ephemeral": True,
                    "sandbox": "danger-full-access",
                    "approvalPolicy": "never",
                    "config": {
                        "web_search": "disabled",
                        "mcp_servers": {},
                        "features": {"multi_agent": bool(self.native_multi_agent), "apps": False, "browser_use": False, "computer_use": False, "plugins": False, "hooks": False},
                    },
                },
            )
            if result.get("model") != requested or Path(result.get("cwd", str(self.cwd))).resolve() != self.cwd:
                raise RuntimeError("Codex did not admit the requested workspace and model")
            self.model_receipt = {"model": result["model"], "multi_agent": bool(self.native_multi_agent)}
            self.id = result["thread"]["id"]
        return host.codex_turn(self.rpc, self.id, prompt)

    def turn(self, prompt):
        if self.actual_family in {"AGY_Gemini", "AGY_Opus"}:
            history_block = ""
            if self._agy_history:
                rendered = []
                for idx, (hp, hr) in enumerate(self._agy_history, 1):
                    rendered.append(f"[Prior Turn {idx} Prompt Summary]\n{hp}\n[Prior Turn {idx} Response]\n{hr}")
                history_block = "PRIOR CONVERSATION CONTEXT:\n" + "\n\n".join(rendered) + "\n\nCURRENT TURN:\n"
            read_roots = [self.stage.public, self.stage.bin, self.cwd]
            if self.stage.registry is not None and not self.reviewer:
                read_roots.append(self.stage.registry)
            write_roots = [self.writable, self.tmp] + ([] if (self.reviewer or self.stage.registry is None) else [self.stage.registry])
            info = self.driver.run_prompt(
                title=f"v3-{self.stage.phase}-{self.name}",
                prompt_text=f"Working directory: {self.cwd}\n\n{history_block}{prompt}",
                allowed_stage_root=self.cwd,
                allowed_read_roots=tuple(read_roots),
                allowed_write_roots=tuple(write_roots),
                timeout_seconds=self.timeout,
            )
            self.agy_traces.append(info)
            self.turns.append({
                "usage_observed": bool(info.get("metering_complete")),
                "tokens": {
                    "input_tokens": info["input_tokens"],
                    "cached_input_tokens": info["cached_input_tokens"],
                    "reasoning_tokens": info["reasoning_tokens"],
                    "output_tokens": info["output_tokens"],
                    "total_tokens": info["input_tokens"] + info["output_tokens"],
                },
            })
            self.last_text = info.get("last_assistant_text") or f"[AGY:{info['conversation_id']}]"
            self._agy_history.append((prompt, self.last_text))
            return self.last_text
        return super().turn(prompt)

    def metering(self, prices):
        if self.actual_family in {"AGY_Gemini", "AGY_Opus"}:
            inp = sum(t["input_tokens"] for t in self.agy_traces)
            cached = sum(t["cached_input_tokens"] for t in self.agy_traces)
            out = sum(t["output_tokens"] for t in self.agy_traces)
            iso_ok = all(t.get("transcript_isolation_audit") == "passed" for t in self.agy_traces)
            complete = bool(self.agy_traces) and all(t["metering_complete"] for t in self.agy_traces)
            rate_card = prices.get(self.model)
            est = None
            if complete and rate_card:
                est = (
                    (inp - cached) * rate_card["input"]
                    + cached * rate_card.get("cached_input", rate_card.get("cached", 0.0))
                    + out * rate_card["output"]
                ) / 1_000_000
            return {
                "role": self.name,
                "host": self.actual_family,
                "model": self.model,
                "billing_mode": ALL_HOSTS[self.actual_family]["billing"],
                "turn_count": len(self.agy_traces),
                "metering_complete": complete,
                "tokens": {"input_tokens": inp, "cached_input_tokens": cached, "reasoning_tokens": 0, "output_tokens": out},
                "estimated_api_cost_usd": est,
                "agy_traces": self.agy_traces,
                "isolation_passed": iso_ok,
                "isolation_mode": "post_turn_allowlist_fail_closed",
            }
        rec = super().metering(prices)
        rec["billing_mode"] = ALL_HOSTS[self.actual_family]["billing"]
        if self.native_multi_agent and self.actual_family == "Codex":
            rec["subagent_metering_verified"] = False
            rec["parent_thread_cost_usd"] = rec.get("estimated_api_cost_usd")
            rec["estimated_api_cost_usd"] = None
            rec["metering_complete"] = False
        return rec


class StageV3(v2.Stage):
    def __init__(self, folder, capsule, phase, method, *, ledger, prior=None, prior_handoff=None, allow_unconfined_agy=False):
        super().__init__(folder, capsule, phase, method, prior=prior)
        self.phase = phase
        self.ledger = ledger
        self.allow_unconfined_agy = allow_unconfined_agy
        if prior_handoff is not None:
            atomically(self.public / "handoff_state.json", prior_handoff)

    def role(self, name, family, *, native_multi_agent=False, reviewer=False):
        role = RoleV3(
            self,
            name,
            family,
            native_multi_agent=native_multi_agent,
            reviewer=reviewer,
            allow_unconfined_agy=self.allow_unconfined_agy,
            timeout=420,
        )
        self.roles[name] = role
        host.write_text(self.workspace / (name + ".sb"), seatbelt_v3(self, role))
        return role


def _l2_closure_summary(candidate, spec, public_errors, *, phase="build"):
    """Run deterministic L2 closure check verifying deliverables, bases/fractions, units, Leontief inventory flux, and cross-scale agreement."""
    if not isinstance(candidate, dict):
        return {"passed": False, "errors": ["Missing submission artifact"]}
    errors = list(public_errors or [])
    nodes = candidate.get("nodes", {})
    delivs = candidate.get("deliverables", {})
    required_roles = list(spec.get("build_deliverables", []))
    if phase in {"reuse", "update"}:
        required_roles.extend(spec.get("reuse_deliverables", []))
    req_list = list(dict.fromkeys(required_roles))
    for role in req_list:
        if role not in delivs or delivs[role] not in nodes:
            errors.append(f"L2_MISSING_DELIVERABLE:{role}")
        elif nodes[delivs[role]].get("role") != role:
            errors.append(f"L2_WRONG_DELIVERABLE_ROLE:{role}")
    for nid, body in nodes.items():
        for prov in body.get("inputs", {}):
            if prov not in nodes:
                errors.append(f"L2_DANGLING_EDGE:{nid}->{prov}")

    channels = spec.get("channels", {})
    deliv_units = spec.get("deliverable_units", {})
    if not errors and nodes:
        nids = sorted(nodes)
        pos = {nid: idx for idx, nid in enumerate(nids)}
        n = len(nids)
        ch_names = list(channels.keys())
        a_mat = np.zeros((n, n), dtype=float)
        b_mat = np.zeros((len(ch_names), n), dtype=float)
        try:
            scale = {}
            for nid in nids:
                node = nodes[nid]
                nb = parse_exact_number(node.get("basis", 1))
                if nb <= 0:
                    errors.append(f"L2_NONPOSITIVE_BASIS:{nid}")
                    break
                t_unit = deliv_units.get(node.get("role"), node.get("unit"))
                u_conv = convert_lci_unit(node.get("unit"), t_unit)
                if u_conv is None:
                    errors.append(f"L2_DELIVERABLE_UNIT_MISMATCH:{nid}")
                    break
                scale[nid] = nb * u_conv
            if not errors:
                for col_j, nid in enumerate(nids):
                    node = nodes[nid]
                    for sup, ex in node.get("inputs", {}).items():
                        amt = parse_exact_number(ex["amount"])
                        factor = convert_lci_unit(ex.get("unit"), nodes[sup].get("unit"))
                        if factor is None:
                            errors.append(f"L2_UNIT_MISMATCH:{nid}->{sup}({ex.get('unit')}!={nodes[sup].get('unit')})")
                            continue
                        if amt:
                            a_mat[pos[sup], col_j] += float(amt * factor * scale[sup] / scale[nid])
                    for ci, ch in enumerate(ch_names):
                        inv_row = (node.get("inventory") or {}).get(ch)
                        if inv_row is not None:
                            inv_amt = parse_exact_number(inv_row["amount"], signed=True)
                            cfac = convert_lci_unit(inv_row.get("unit"), channels[ch])
                            if cfac is None:
                                errors.append(f"L2_CHANNEL_UNIT_MISMATCH:{nid}:{ch}")
                                continue
                            b_mat[ci, col_j] += float(inv_amt * cfac / scale[nid])
            if not errors:
                rho = float(np.max(np.abs(np.linalg.eigvals(a_mat))))
                if rho >= 1.0 - 1e-9:
                    errors.append(f"L2_NON_CONVERGENT_CYCLE:rho={rho:.6f}")
                else:
                    inv = np.linalg.solve(np.eye(n) - a_mat, np.eye(n))
                    flux_mat = np.einsum("ij,jk->ik", b_mat, inv)
                    if ch_names:
                        bal_res = float(np.max(np.abs(flux_mat - (b_mat + np.einsum("ij,jk->ik", flux_mat, a_mat)))))
                        if not np.isfinite(bal_res) or bal_res > 1e-8:
                            errors.append(f"L2_FLUX_BALANCE_RESIDUAL:{bal_res}")
                    role_flux = {}
                    for role in req_list:
                        did = delivs[role]
                        vec = inv[:, pos[did]]
                        fvec = flux_mat[:, pos[did]]
                        if not np.isfinite(vec).all() or np.min(vec) < -1e-9:
                            errors.append(f"L2_NEGATIVE_SCALING:{role}")
                        if not np.isfinite(fvec).all() or (ch_names and float(np.max(np.abs(fvec))) <= 1e-15):
                            errors.append(f"L2_ZERO_OR_NONFINITE_FLUX:{role}")
                        role_flux[role] = fvec
                    for i, r1 in enumerate(req_list):
                        for r2 in req_list[i + 1 :]:
                            n1, n2 = nodes[delivs[r1]], nodes[delivs[r2]]
                            u1, u2 = deliv_units.get(r1, n1.get("unit")), deliv_units.get(r2, n2.get("unit"))
                            ratio = convert_lci_unit(u1, u2) if u1 != u2 else None
                            if (
                                ratio is not None
                                and not n1.get("inventory")
                                and not n2.get("inventory")
                                and set(n1.get("inputs", {}).keys()) == set(n2.get("inputs", {}).keys())
                                and set(n1.get("inputs", {}).keys())
                            ):
                                if not np.allclose(role_flux[r1], role_flux[r2] * float(ratio), rtol=1e-4, atol=1e-7):
                                    errors.append(f"L2_CROSS_DEMAND_FLUX_MISMATCH:{r1}_vs_{r2}")
        except (ValueError, TypeError, KeyError, ZeroDivisionError, np.linalg.LinAlgError) as exc:
            errors.append(f"L2_FLUX_SOLVE_FAILED:{exc}")

    return {"passed": not errors, "errors": errors}


def solve_v3(stage, phase, method, family, seed, prior, *, dry=False):
    host.wrapped = wrap_v3
    v2.wrap = wrap_v3
    spec = read(stage.public / "task_spec.json")
    phase_plan = read(stage.public / "measurements.json")
    routine = spec.get("coupling") == "routine"
    budget = method["routine_turns" if routine else "build_turns"]
    token_cap = method["token_cap_routine" if routine else "token_cap_coupled"]
    arch = method["architecture"]
    common = v2.common_prompt(stage, phase, method, seed)
    if (stage.public / "handoff_state.json").is_file():
        common += "\nRead ../public_task/handoff_state.json for persisted prior commitments/verdicts before modifying assets."

    trace = {
        "protocol_version": "3.0",
        "method": method["name"],
        "architecture": arch,
        "workflow_turn_cap": budget,
        "token_dispatch_cap": token_cap,
        "token_budget_mode": "dispatch_admission_with_headroom_reservation_soft_single_turn_ceiling",
        "recovery_mode": method.get("recovery_mode", "none"),
        "events": [],
        "dispatch": [],
    }
    lock = Lock()

    def make_role(name, *, native_ma=False, reviewer=False):
        r = stage.role(name, family, native_multi_agent=native_ma, reviewer=reviewer)
        if family in {"AGY_Gemini", "AGY_Opus"}:
            if not dry:
                raise PermissionError(
                    "AGY formal cells are disabled (P0-2): ConversationService lacks host-enforced filesystem confinement."
                )
        else:
            v2.check_sandbox(stage, r)
        return r

    budget_cond = Condition(lock)
    nominal_cap = 225_000 if routine else 450_000
    completed_tokens = max_turn_tokens = reserved_tokens = 0

    def _reserve_for_next():
        if dry:
            return 0
        if max_turn_tokens > 0:
            return max_turn_tokens
        # Before the first turn calibrates actual turn cost, reserve full cap on sub-nominal caps so concurrent workers serialize calibration cleanly.
        return token_cap if token_cap < nominal_cap else min(token_cap, 180_000)

    def _dispatch_once(item, prompt_text, round_index):
        nonlocal completed_tokens, max_turn_tokens, reserved_tokens
        with budget_cond:
            while (
                reserved_tokens
                and completed_tokens + reserved_tokens + _reserve_for_next() > token_cap
            ):
                budget_cond.wait()
            res_tok = _reserve_for_next()
            if completed_tokens >= token_cap or completed_tokens + res_tok > token_cap:
                trace["events"].append({
                    "token_dispatch_cap_reached": completed_tokens,
                    "estimated_next": res_tok,
                    "token_cap": token_cap,
                    "role": item.name,
                })
                return
            reserved_tokens += res_tok
            trace["dispatch"].append({"role": item.name, "round": round_index, "tokens_before": completed_tokens})
        if dry:
            return
        pre_turns = len(item.turns)
        try:
            if family == "DSH" and host.external_dsh_count() >= 2:
                v2.dsh_admit()
            item.turn(common + "\n\n" + prompt_text)
        finally:
            with budget_cond:
                reserved_tokens -= res_tok
                try:
                    new_tokens = [
                        max(t.get("total_tokens", 0), t.get("input_tokens", 0) + t.get("output_tokens", 0))
                        for t in (turn["tokens"] for turn in item.turns[pre_turns:])
                    ]
                    completed_tokens += sum(new_tokens)
                    max_turn_tokens = max([max_turn_tokens, *new_tokens])
                    if completed_tokens > token_cap:
                        trace["events"].append({"token_cap_overshoot_tokens": completed_tokens - token_cap, "role": item.name})
                finally:
                    budget_cond.notify_all()

    def turn(item, prompt_text, round_index):
        if not 1 <= round_index <= budget:
            raise ValueError(f"Exceeded workflow turn cap {budget}")
        _dispatch_once(item, prompt_text, round_index)

    if arch == "native":
        native_role = make_role("orchestrator", native_ma=True)
        turn(native_role, "Complete the task autonomously using your native orchestration and save out/submission.json.", 1)
        return v2.artifact(native_role), trace

    if arch == "single":
        author = make_role("author")
        turn(author, "Author the full model at out/submission.json, preserving protected starting records.", 1)
        for idx in range(2, budget + 1):
            turn(author, "Self-review units, bases, boundaries, provenance, and pinned routes using v2_public_check.py and fix defects.", idx)
        return v2.artifact(author), trace

    groups = phase_plan.get("route_groups", spec.get("route_groups", [[], []]))
    shared = set(spec.get("shared_roles", ()))
    n_workers = int(method.get("parallel_workers", 2))
    lead_assets, planning = None, ""

    if arch == "governed" and method.get("shared_governance", True):
        lead = make_role("lead")
        stage.ledger.save_scope_contract(
            f"{phase}_scope",
            {"shared_roles": sorted(shared), "route_groups": groups, "allowed_regions": spec.get("allowed_regions", [])},
        )
        turn(
            lead,
            "Plan process-gate boundaries (explicitly preventing cross-edge double counting), canonical bases, and version pins. "
            f"Shared roles under your exclusive write fence: {', '.join(sorted(shared)) or 'none'}. "
            "Write out/submission.json containing shared upstream records.",
            1,
        )
        lead_assets = v2.artifact(lead)
        planning = (lead.last_text or "")[:6000]
        if lead_assets is not None and not dry:
            for key, node in lead_assets.get("nodes", {}).items():
                if node.get("role") in shared:
                    try:
                        stage.ledger.claim_shared_lease(node["role"], "lead", str(node.get("version", "1")), node)
                    except PermissionError as exc:
                        trace["events"].append({"write_fence_rejection": str(exc)})

    def run_worker(idx):
        w = make_role(f"worker-{idx + 1}")
        scope = groups[idx] if idx < len(groups) else []
        if lead_assets is not None:
            v2.put(w, "lead_assets.json", lead_assets)
        if arch == "parallel_prompt":
            v2.put(w, "common_coordination.json", {"shared_roles": sorted(shared), "assignments": groups})
        detail = (
            f"Your branch assignments are {', '.join(scope)}."
            if scope
            else "Audit and construct shared/background process support cleanly."
        )
        if method.get("single_writer"):
            detail += " Bind lead-owned shared records without editing them."
        if planning:
            detail += "\nLead plan:\n" + planning
        turn(w, detail, 2 if (arch == "governed" and method.get("shared_governance", True)) else 1)
        prop, rej = v2.enforce_writer(method, v2.artifact(w), prior, shared)
        prop = v2.assigned_fragment(prop, scope, prior) if (scope and prop is not None) else prop
        return w.name, prop, rej

    if n_workers == 1:
        # Serial worker execution (W=1 ablation) processing assigned route groups sequentially.
        w = make_role("worker-serial")
        all_scope = [r for grp in groups for r in grp]
        if lead_assets is not None:
            v2.put(w, "lead_assets.json", lead_assets)
        serial_detail = f"Sequentially author all branch assignments: {', '.join(all_scope)}."
        if planning:
            serial_detail += "\nLead plan:\n" + planning
        turn(w, serial_detail, 2 if method.get("shared_governance", True) else 1)
        prop, rej = v2.enforce_writer(method, v2.artifact(w), prior, shared)
        prop = v2.assigned_fragment(prop, all_scope, prior) if (all_scope and prop is not None) else prop
        fragments = [(w.name, prop, rej)]
    elif family == "DSH":
        max_dsh_workers = max(1, min(n_workers, max(1, 2 - host.external_dsh_count())))
        trace["effective_worker_parallelism"] = max_dsh_workers
        with ThreadPoolExecutor(max_workers=max_dsh_workers) as pool:
            fragments = list(pool.map(run_worker, range(n_workers)))
    else:
        trace["effective_worker_parallelism"] = n_workers
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            fragments = list(pool.map(run_worker, range(n_workers)))

    candidates = {name: prop for name, prop, _ in fragments if prop is not None}
    for name, _, rej in fragments:
        if rej:
            trace["events"].append({"role": name, "single_writer_rejections": rej})

    if lead_assets is not None:
        candidates["lead"] = dict(lead_assets, deliverables={})

    if method.get("registry"):
        combined, conflicts = merge(candidates, preserved_ids=(prior or {}).get("nodes", {}))
    else:
        combined, conflicts = mechanical_union(candidates)
    trace["events"].append({"mechanical_conflicts": len(conflicts)})
    if not candidates:
        combined = None
    elif prior is not None:
        combined = v2.preserve_start(combined, prior)

    if arch in {"parallel", "parallel_prompt"}:
        return combined, trace

    if arch == "parallel_registry":
        integrator = make_role("integrator")
        if combined is not None:
            v2.put(integrator, "merged.json", combined)
        v2.put(integrator, "merge_conflicts.json", conflicts)
        turn(integrator, "Inspect merged.json and merge_conflicts.json, resolve binding conflicts cleanly, and write out/submission.json.", 2)
        return v2.artifact(integrator) or combined, trace

    # Governed architecture (P4 + module ablations)
    current_graph = combined
    if current_graph is not None and method.get("single_writer"):
        current_graph, rejected = v2.adopt_shared(current_graph, lead_assets, prior, shared, updating=phase == "update")
        if rejected:
            trace["events"].append({"pre_l1_single_writer_rejections": rejected})
    snap = None
    if current_graph is not None and not dry:
        snap = stage.ledger.freeze_snapshot(phase, "assembly", current_graph)
        trace["events"].append({"frozen_snapshot": snap})

    if method.get("l1_review", True):
        reviewer = make_role("l1-reviewer", reviewer=True)
        if current_graph is not None:
            v2.put(reviewer, "frozen_candidate.json", current_graph)
        turn(
            reviewer,
            "Information-isolated read-only L1 scientific review: read ONLY in/frozen_candidate.json and ../public_task/ source evidence. "
            "Check unit/basis alignment, physical conservation regime, double-counting across gates, and protected historical routes. "
            "Write corrected/verified final graph to out/submission.json and list remaining findings.",
            min(budget, 3),
        )
        rev_out = v2.artifact(reviewer)
        if rev_out is not None:
            if method.get("single_writer"):
                rev_out, rej_l1 = v2.adopt_shared(rev_out, lead_assets, prior, shared, updating=phase == "update")
                if rej_l1:
                    trace["events"].append({"l1_single_writer_rejections": rej_l1})
            if prior is not None:
                rev_out = v2.preserve_start(rev_out, prior)
            current_graph = rev_out
        if not dry:
            pub_err = check(current_graph or {"nodes": {}, "deliverables": {}}, spec)
            conclusion = "missing_artifact" if rev_out is None else ("adopt" if not pub_err else "revise")
            stage.ledger.record_review_verdict(
                phase,
                snap.get("snap_id", "none") if isinstance(snap, dict) else "none",
                conclusion,
                pub_err,
            )

    l2_final = {"passed": True, "errors": []}
    if method.get("l2_gate", True):
        if current_graph is None:
            if not dry:
                l2_final = {"passed": False, "errors": ["L2_MISSING_SUBMISSION_ARTIFACT"]}
                trace["events"].append({"l2_assembly_gate": l2_final})
        else:
            pub_err = check(current_graph, spec) if not dry else []
            l2_res = _l2_closure_summary(current_graph, spec, pub_err, phase=phase)
            trace["events"].append({"l2_assembly_gate": l2_res})
            l2_final = l2_res
            if not l2_res["passed"] and not dry and budget >= 4:
                fixer = make_role("l2-repair")
                v2.put(fixer, "candidate.json", current_graph)
                v2.put(fixer, "l2_gate_errors.json", l2_res["errors"])
                turn(fixer, "Resolve all L2 cross-process assembly/closure errors listed in in/l2_gate_errors.json and emit out/submission.json.", min(budget, 4))
                repaired = v2.artifact(fixer)
                if repaired is not None:
                    if method.get("single_writer"):
                        repaired, rej_l2 = v2.adopt_shared(repaired, lead_assets, prior, shared, updating=phase == "update")
                        if rej_l2:
                            trace["events"].append({"l2_single_writer_rejections": rej_l2})
                    if prior is not None:
                        repaired = v2.preserve_start(repaired, prior)
                    current_graph = repaired
                pub_err_after = check(current_graph, spec)
                l2_final = _l2_closure_summary(current_graph, spec, pub_err_after, phase=phase)
                trace["events"].append({"l2_final_gate": l2_final})
    elif method.get("single_writer") and current_graph is not None:
        current_graph, rej_post = v2.adopt_shared(current_graph, lead_assets, prior, shared, updating=phase == "update")
        if rej_post:
            trace["events"].append({"post_single_writer_rejections": rej_post})

    # Record disk-backed write-then-readback journal entries in persistent R_t when domain_governed recovery is active.
    trace["l2_gate_passed"] = bool(l2_final["passed"])
    readback_ok = False
    if not dry and method.get("recovery_mode") == "domain_governed":
        if current_graph is None:
            trace["events"].append({"readback_verified": False, "reason": "missing_submission_artifact"})
        elif method.get("l2_gate", True) and not l2_final["passed"]:
            trace["events"].append({"readback_verified": False, "reason": "l2_gate_failed"})
        else:
            op = stage.ledger.begin_write(f"{phase}_graph", "commit", current_graph)
            commit_path = stage.path / f"{phase}_committed_remote_db.json"
            atomically(commit_path, current_graph)
            try:
                disk_readback = read(commit_path)
                rb = stage.ledger.complete_readback(op["op_id"], disk_readback)
            except (OSError, ValueError, RecursionError) as exc:
                stage.ledger.mark_unknown(op["op_id"])
                trace["events"].append({"readback_error": str(exc), "op_id": op["op_id"]})
            else:
                readback_ok = bool(rb["matched"] and isinstance(disk_readback, dict))
            current_graph = disk_readback if readback_ok else None
            trace["events"].append({"readback_verified": readback_ok, "op_id": op["op_id"]})
    trace["readback_verified"] = readback_ok

    return current_graph, trace


def run_v3(
    capsule,
    method_name,
    track,
    family,
    seed,
    result_path,
    *,
    dry=False,
    verify_run=None,
    cold_cost_usd=None,
    run_fingerprint=None,
    prior_attempts=None,
    allow_unconfined_agy=False,
):
    capsule = capsule.resolve()
    if verify_run is not None:
        verify_run()
    method = load_methods()[method_name]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stage_root = STAGE_ROOT / f"{capsule.name}-{method_name.replace(' ', '_')}-{stamp}"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "capsule": capsule.name,
        "method": method_name,
        "track": track,
        "family": family,
        "model": ALL_HOSTS[family]["model"],
        "billing_mode": ALL_HOSTS[family]["billing"],
        "seed": seed,
        "run_fingerprint": run_fingerprint,
        "prior_attempts": sanitize_prior_attempts(prior_attempts),
        "phases": {},
        "status": "running",
    }

    if not dry:
        for stale_sub in result_path.parent.glob("*_submission.json"):
            stale_sub.unlink(missing_ok=True)

    prior = None
    prior_handoff = None
    costs = []
    phases = ["build", "reuse", "update"] if track == "A" else ["update"]

    try:
        if not dry and family in {"AGY_Gemini", "AGY_Opus"}:
            raise PermissionError(
                "AGY formal cells are disabled (P0-2): ConversationService lacks host-enforced filesystem confinement."
            )
        ledger = ControlLedger(stage_root / "control_state.sqlite")
        if track != "A":
            tb_path = capsule / "track_b_starting" / f"{track}.json"
            if not tb_path.is_file():
                tb_path = capsule / "public_task/starting_databases" / f"{track}.json"
            prior = read(tb_path)
        if family == "DSH" and not dry:
            v2.dsh_admit()
        for phase in phases:
            stage = StageV3(
                stage_root / phase,
                capsule,
                phase,
                method,
                ledger=ledger,
                prior=prior,
                prior_handoff=prior_handoff,
                allow_unconfined_agy=False if not dry else allow_unconfined_agy,
            )
            t0 = time.monotonic()
            info = result["phases"].setdefault(phase, {})
            try:
                submission, trace = solve_v3(stage, phase, method, family, seed, prior, dry=dry)
                has_submission = isinstance(submission, dict)
                l2_ok = bool(trace.get("l2_gate_passed", True)) if (dry or not method.get("l2_gate", True)) else bool(has_submission and trace.get("l2_gate_passed", False))
                rb_ok = True if (dry or method.get("recovery_mode") != "domain_governed") else bool(has_submission and trace.get("readback_verified", False))
                gate_hold_reasons = []
                if not dry:
                    if not has_submission:
                        gate_hold_reasons.append("missing_submission_artifact")
                    if method.get("l2_gate", True) and not l2_ok:
                        gate_hold_reasons.append("l2_gate_failed")
                    if method.get("recovery_mode") == "domain_governed" and not rb_ok:
                        gate_hold_reasons.append("readback_not_verified")
                gate_held = bool(gate_hold_reasons)
                info.update(trace=trace, mechanism_complete=not gate_held)
                info["wall_time_seconds"] = time.monotonic() - t0
                sessions = [r.metering(host.PRICES) for r in stage.roles.values() if r.turns]
                info["sessions"] = sessions
                priced = [opt_nonneg_float(s.get("estimated_api_cost_usd")) for s in sessions]
                all_complete = bool(sessions) and all(s.get("metering_complete") and p is not None for s, p in zip(sessions, priced))
                info["cost_usd"] = sum_known_costs(priced) if all_complete else None
                if not dry:
                    if phase in {"reuse", "update"} and not isinstance(prior, dict):
                        dispatched = bool(trace.get("dispatch"))
                        info["missing_admissible_prior"] = True
                        info["executed_cold_recovery"] = dispatched
                        info["skipped_due_to_missing_prior"] = not dispatched
                    out_sub = result_path.parent / f"{phase}_submission.json"
                    eval_prior = deepcopy(prior) if isinstance(prior, dict) else {"nodes": {}, "deliverables": {}}
                    if gate_held:
                        out_sub.unlink(missing_ok=True)
                        info["l2_rejected_candidate"] = not l2_ok
                        info["readback_rejected_candidate"] = (method.get("recovery_mode") == "domain_governed" and not rb_ok)
                        info["lifecycle_advance_held"] = True
                        info["lifecycle_advance_held_by_l2"] = not l2_ok
                        info["gate_hold_reasons"] = gate_hold_reasons
                        scored_target = eval_prior
                    else:
                        atomically(out_sub, submission)
                        scored_target = submission
                    contract = read(capsule / "private/v2_contract.json")
                    if phase == "build":
                        info["metrics"] = score_static_v3(contract, scored_target)
                    elif phase == "reuse":
                        info["metrics"] = score_extension_v3(
                            contract,
                            eval_prior,
                            scored_target,
                            costs=(costs[0] if costs else None, info.get("cost_usd")),
                            cold_cost=opt_nonneg_float(cold_cost_usd),
                        )
                    else:
                        info["metrics"] = score_maintenance_v3(contract, eval_prior, scored_target)
                    if not gate_held:
                        prior = submission
                    if method.get("structured_handoff", True):
                        prior_handoff = ledger.export_handoff_packet(structured=True)
                    else:
                        prior_handoff = ledger.export_handoff_packet(structured=False)
            finally:
                info.setdefault("wall_time_seconds", time.monotonic() - t0)
                info["close_errors"] = stage.close()
                if "sessions" not in info:
                    sessions = [r.metering(host.PRICES) for r in stage.roles.values() if r.turns]
                    info["sessions"] = sessions
                    priced = [opt_nonneg_float(s.get("estimated_api_cost_usd")) for s in sessions]
                    all_complete = bool(sessions) and all(s.get("metering_complete") and p is not None for s, p in zip(sessions, priced))
                    info["cost_usd"] = sum_known_costs(priced) if all_complete else None
                costs.append(info.get("cost_usd"))
                atomically(result_path, result)
        result["status"] = "dry_checked" if dry else "completed"
    except PermissionError as exc:
        err_txt = str(exc)
        result["status"] = "blocked_agy_isolation" if ("AGY" in err_txt or "P0-2" in err_txt) else "isolation_failed"
        result["error"] = err_txt
        for stale_sub in result_path.parent.glob("*_submission.json"):
            stale_sub.unlink(missing_ok=True)
    except Exception as exc:
        err_txt = str(exc)
        if family == "Devin" and ("-32011" in err_txt or "resource_exhausted" in err_txt or "daily quota" in err_txt):
            result["status"] = "quota_blocked"
        elif isinstance(exc, v2.AdmissionDeferred) or (
            family == "DSH" and any(ph in err_txt for ph in ("contention", "capacity saturated", "deferred"))
        ):
            result["status"] = "deferred"
        else:
            result["status"] = "failed"
        result["error"] = err_txt
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)

    all_sessions = [s for ph in result["phases"].values() for s in ph.get("sessions", [])]
    result["claude_sessions"] = sum("claude" in str(s.get("model", "")).lower() for s in all_sessions)
    result["total_wall_seconds"] = sum(ph.get("wall_time_seconds", 0.0) for ph in result["phases"].values())
    attempt_cost = sum_known_costs(costs) if costs else None
    result["attempt_cost_usd"] = attempt_cost
    result["cost_usd"] = attempt_cost
    prior_costs = [p.get("cost_usd") for p in result["prior_attempts"]]
    result["cumulative_cost_usd"] = sum_known_costs([attempt_cost, *prior_costs])
    atomically(result_path, result)
    return result
