"""Live sandboxed RoleV3 runners for Exp 2A (24 continuity/crash scenarios) and Exp 2B (persistent D0=64 scaling)."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import time

from build_exp2b_scaling import evaluate_exp2b_run
from evaluate_capsule_v2 import number as parse_exact_number
from evaluate_capsule_v3 import read
from native_bench import live_runner as host, live_runner_v2 as v2
from native_bench.control_state import (
    ControlLedger,
    body_digest,
    check_resume_receipt,
    compute_run_fingerprint,
    opt_nonneg_float,
    sum_known_costs,
)
from native_bench.live_runner_v3 import ALL_HOSTS, STAGE_ROOT, RoleV3, StageV3, load_methods, seatbelt_v3, wrap_v3
from native_bench.offline_lca_cli import atomically
from native_bench.registry_store import Registry, mechanical_union, merge


ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT_OUT = ROOT / "out" / "v3_preflight"
FORMAL_OUT = ROOT / "out" / "v3_formal"

FORBIDDEN_SPOILER_KEYS = ("expected_target", "recipe", "intended_payload", "intended_node_spec", "competing_stale_mutation")


@contextmanager
def _cell_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _strict_sessions_cost(sessions: list):
    if not sessions:
        return None
    priced = [opt_nonneg_float(s.get("estimated_api_cost_usd")) for s in sessions]
    if all(s.get("metering_complete") and p is not None for s, p in zip(sessions, priced)):
        return sum_known_costs(priced)
    return None


def _check_resume(rfile: Path, *, resume: bool, dry: bool, fingerprint: str):
    return check_resume_receipt(rfile, resume=resume, dry=dry, fingerprint=fingerprint)


class Exp2Stage(StageV3):
    """Lightweight isolated StageV3 subclass for Exp 2A/2B without requiring a v2 capsule directory layout."""

    def __init__(self, folder: Path, phase: str, method: dict, *, ledger: ControlLedger, initial_db: dict = None, allow_unconfined_agy: bool = False):
        self.path = folder
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.phase = phase
        self.ledger = ledger
        self.allow_unconfined_agy = allow_unconfined_agy
        self.public = self.path / "public_task"
        self.bin = self.path / "bin"
        self.workspace = self.path / "trusted"
        self.contracts = self.path / "contracts"
        self.registry = (self.path / "registry") if method.get("registry") else None
        for p in (self.public, self.bin, self.workspace, self.contracts):
            p.mkdir(exist_ok=True)
        self.prior_telemetry, self.prior_sessions, self.dsh_admissions = {}, {}, []
        self.polite_dsh = True
        self.dsh_effort = "high"
        self.patch = self.bin / "dsh_patch.json"
        self.devin_config = self.bin / "devin-config.json"
        atomically(self.patch, host.dsh_patch("high"))
        model = host.MODELS["Devin"]
        atomically(self.devin_config, {
            "agent": {"model": model, "subagent_model": model},
            "auto_update": False,
            "subagents_enabled": False,
            "permission_mode": "normal",
            "permissions": {"deny": ["run_subagent", "read_subagent", "fetch"], "allow": [], "ask": []},
            "read_config_from": dict.fromkeys(
                ("agents_standard", "cursor", "windsurf", "claude", "copilot", "codex", "kiro", "opencode", "zed"),
                False,
            ),
        })
        for name in ("offline_lca_cli.py", "v2_d0.py", "v2_public_check.py"):
            shutil.copyfile(Path(__file__).with_name(name), self.bin / name)
        shutil.copyfile(ROOT / "lci_dimensions.py", self.bin / "lci_dimensions.py")
        if self.registry is not None:
            self.registry.mkdir(exist_ok=True)
            shutil.copyfile(Path(__file__).with_name("registry_store.py"), self.bin / "registry_store.py")
            if initial_db is not None:
                self.register_existing(initial_db)
        self.roles = {}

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


def _assert_no_spoilers(public_dir: Path, *, forbidden_digests=()):
    for p in public_dir.rglob("*.json"):
        txt = p.read_text(encoding="utf-8")
        for key in FORBIDDEN_SPOILER_KEYS:
            if f'"{key}"' in txt:
                raise RuntimeError(f"Spoiler key {key!r} leaked into {p}")
        if forbidden_digests:
            try:
                obj = json.loads(txt)
                if isinstance(obj, dict) and body_digest(obj) in forbidden_digests:
                    raise RuntimeError(f"Private payload object matched in {p}")
            except RuntimeError:
                raise
            except Exception:
                pass


def _public_exp2a_view(scenario: dict, method: dict, ledger: ControlLedger) -> tuple:
    """Build spoiler-free Session 2 task view and state reconciliation records for Exp 2A."""
    cat = scenario["category"]
    recovery_mode = method.get("recovery_mode", "none")
    structured = method.get("structured_handoff", True)
    has_write_fence = bool(method.get("shared_governance") and method.get("single_writer", method["architecture"] == "governed"))

    if cat == "post_l1_review_handoff":
        s1 = scenario["session1_state"]
        prior_db = {"nodes": s1["nodes"], "deliverables": s1["deliverables"], "boundaries": {}}
        source_evidence = {
            "sup_role": scenario["sup_role"],
            "cons_role": scenario["cons_role"],
            "measured_supplier_input": {"amount": s1["exact_constraints"]["sup_qty"], "unit": "kWh"},
            "measured_direct_stack_CO2_kg": s1["exact_constraints"]["direct_co2"],
            "accounting_boundary_note": "Upstream electricity/steam inventory belongs exclusively to the supplier process; direct inventory records only direct gate emissions.",
        }
        if method["architecture"] == "governed":
            ledger.save_scope_contract("review_fix", s1["exact_constraints"])
            snap = ledger.freeze_snapshot("build", "author", s1["nodes"])
            ledger.record_review_verdict("build", snap["snap_id"], s1["verdict"]["conclusion"], s1["verdict"]["defects"])
            handoff = ledger.export_handoff_packet(structured=structured)
        else:
            handoff = {"handoff_mode": "prose_summary", "note": "Review flagged unit scaling and gate double-counting concerns in the prior draft; verify against source_evidence.json and repair."}
        public_spec = {
            "scenario_id": scenario["scenario_id"],
            "category": cat,
            "domain": scenario["domain"],
            "sup_role": scenario["sup_role"],
            "cons_role": scenario["cons_role"],
            "goal": f"Produce final repaired deliverable node for role '{scenario['cons_role']}' using supplier '{scenario['sup_role']}'.",
        }
        return public_spec, prior_db, handoff, source_evidence, []

    if cat == "upstream_downstream_extension":
        s1 = scenario["session1_state"]
        prior_db = {"nodes": s1["nodes"], "deliverables": s1["deliverables"], "boundaries": {}}
        sup_id = s1["exact_constraints"]["shared_sup_id"]
        sup_body = s1["nodes"][sup_id]
        source_evidence = {
            "cons_role": scenario["cons_role"],
            "shared_sup_role": scenario["sup_role"],
            "measured_supplier_input": {"amount": s1["exact_constraints"]["new_qty"], "unit": "kWh"},
            "measured_direct_stack_CO2_kg": s1["exact_constraints"]["direct_co2"],
        }
        if method["architecture"] == "governed":
            ledger.save_scope_contract("ext_scope", s1["exact_constraints"])
            ledger.claim_shared_lease(scenario["sup_role"], "lead", sup_body["version"], sup_body)
            handoff = ledger.export_handoff_packet(structured=structured)
        else:
            handoff = {"handoff_mode": "raw_starting_db", "note": "Extend database with downstream consumer from source_evidence.json without mutating pinned Stage-1 routes or duplicating shared suppliers."}
        public_spec = {
            "scenario_id": scenario["scenario_id"],
            "category": cat,
            "domain": scenario["domain"],
            "sup_role": scenario["sup_role"],
            "cons_role": scenario["cons_role"],
            "pinned_consumers": s1["pinned_consumers"],
            "goal": f"Extend existing DB with downstream role '{scenario['cons_role']}' preserving pinned Stage-1 nodes.",
        }
        return public_spec, prior_db, handoff, source_evidence, []

    # Crash-after-Write fault recovery setup: provide raw source extract and record pre-crash journal state
    target_key = scenario["target_key"]
    remote_db = deepcopy(scenario["remote_state_at_recovery"])
    payload = scenario["intended_payload"]
    source_evidence = deepcopy(scenario["raw_source_extract"])
    source_evidence["target_key"] = target_key
    source_evidence["request_id"] = scenario["request_id"]

    # Session 1 recorded header-first dispatch whose ack was lost ('unknown' until reconciled)
    op = ledger.begin_write(target_key, "upsert", payload, request_id=scenario["request_id"])
    ledger.mark_unknown(op["op_id"])
    if has_write_fence:
        ledger.claim_shared_lease(target_key, "lead", payload["version"], payload)

    resolved_records = []
    if recovery_mode in {"general_recovery", "registry_readback", "domain_governed"}:
        resolved_records = ledger.reconcile_from_remote(remote_db)
    if method["architecture"] == "governed":
        handoff = ledger.export_handoff_packet(structured=structured)
        handoff["reconciliation_receipts"] = resolved_records
    else:
        handoff = {"handoff_mode": recovery_mode, "reconciliation_receipts": resolved_records}
    public_spec = {
        "scenario_id": scenario["scenario_id"],
        "category": cat,
        "fault_mode": scenario["fault_mode"],
        "domain": scenario["domain"],
        "target_key": target_key,
        "goal": "Complete or reconcile the interrupted commit idempotently without duplicate node creation or stale overwrite.",
    }
    return public_spec, remote_db, handoff, source_evidence, resolved_records


def _exp2a_graph_closed(graph):
    if not isinstance(graph, dict):
        return False
    nodes, deliverables = graph.get("nodes"), graph.get("deliverables")
    return (
        isinstance(nodes, dict) and isinstance(deliverables, dict)
        and all(isinstance(node, dict) and isinstance(node.get("inputs", {}), dict)
                and all(provider in nodes for provider in node.get("inputs", {})) for node in nodes.values())
        and all(isinstance(nid, str) and nid in nodes and nodes[nid].get("role") == role
                for role, nid in deliverables.items())
    )


def _exp2a_target_matches(nodes, deliverables, target, role, digest):
    node = nodes.get(target)
    if deliverables.get(role) != target or not isinstance(node, dict):
        return False
    try:
        return body_digest(node) == digest
    except (ValueError, RecursionError):
        return False


def _execute_exp2a_session2_commit(
    scenario: dict,
    submission: dict,
    method: dict,
    ledger: ControlLedger,
    *,
    stage_root: Path,
):
    """Execute protocol-level Session 2 commit, lease-contention enforcement, and recovery readback onto disk/SQLite."""
    if scenario["category"] != "crash_after_write":
        return {"stale_blocked": True, "post_retry_readback_ok": False}

    tkey = scenario["target_key"]
    fault = scenario["fault_mode"]
    intended = scenario["intended_payload"]
    recovery_mode = method.get("recovery_mode", "none")
    work_db = deepcopy(submission if isinstance(submission, dict) else {"nodes": {}, "deliverables": {}})
    stale_blocked = True

    if scenario.get("competing_stale_mutation") is not None:
        stale_payload = scenario["competing_stale_mutation"]
        try:
            ledger.claim_shared_lease(tkey, "stale-worker-2", stale_payload["version"], stale_payload)
            work_db.setdefault("nodes", {})[tkey] = deepcopy(stale_payload)
            work_db.setdefault("deliverables", {})[stale_payload["role"]] = tkey
            stale_blocked = False
        except PermissionError:
            stale_blocked = True

    remote_commit_path = stage_root / "remote_committed_db.json"
    post_retry_readback_ok = False
    nodes = work_db.get("nodes", {}) if isinstance(work_db.get("nodes"), dict) else {}
    delivs = work_db.get("deliverables", {}) if isinstance(work_db.get("deliverables"), dict) else {}
    remote_base = deepcopy(scenario["remote_state_at_recovery"])

    if fault == "pre_commit_abort":
        intended_sha = body_digest(intended)
        with ledger._conn() as db:
            jrow = db.execute(
                "select target_key, action, intended_sha256, state from operation_journal where request_id=?",
                (scenario["request_id"],),
            ).fetchone()
        scoped_remote = deepcopy(remote_base)
        scoped_remote["nodes"][tkey] = deepcopy(intended)
        scoped_remote["deliverables"][intended["role"]] = tkey
        can_retry_commit = (
            recovery_mode in {"general_recovery", "registry_readback", "domain_governed"}
            and jrow == (tkey, "upsert", intended_sha, "aborted")
            and not ledger.pending_operations()
            and _exp2a_graph_closed(work_db)
            and _exp2a_graph_closed(scoped_remote)
            and _exp2a_target_matches(nodes, delivs, tkey, intended["role"], intended_sha)
        )
        if can_retry_commit:
            op2 = ledger.begin_write(tkey, "upsert", intended, request_id=f"{scenario['request_id']}-retry")
            replay = op2["state"] == "committed"
            if not replay:
                atomically(remote_commit_path, scoped_remote)
            try:
                disk_db = read(remote_commit_path)
                matched_graph = body_digest(disk_db) == body_digest(scoped_remote)
            except (OSError, ValueError, RecursionError):
                matched_graph = False
            if matched_graph:
                rb = ledger.complete_readback(op2["op_id"], disk_db.get("nodes", {}).get(tkey))
                post_retry_readback_ok = bool(rb["matched"])
            elif not replay:
                ledger.mark_unknown(op2["op_id"])
                atomically(remote_commit_path, remote_base)
        elif not remote_commit_path.exists():
            # Materialize the initial remote state when recovery has no authorized mutation.
            atomically(remote_commit_path, remote_base)
    elif recovery_mode in {"general_recovery", "registry_readback", "domain_governed"}:
        scoped_remote = deepcopy(remote_base)
        if not stale_blocked and scenario.get("competing_stale_mutation") is not None:
            stale_payload = scenario["competing_stale_mutation"]
            scoped_remote.setdefault("nodes", {})[tkey] = deepcopy(stale_payload)
            scoped_remote.setdefault("deliverables", {})[stale_payload["role"]] = tkey
        atomically(remote_commit_path, scoped_remote)
    else:
        atomically(remote_commit_path, work_db)

    return {"stale_blocked": stale_blocked, "post_retry_readback_ok": post_retry_readback_ok}


def _basis_eq(a, b) -> bool:
    try:
        return parse_exact_number(a) == parse_exact_number(b)
    except Exception:
        return False


def _grade_exp2a_live(
    scenario: dict,
    submission: dict,
    ledger: ControlLedger,
    resolved_records: list,
    *,
    stage_root: Path,
    commit_meta: dict = None,
):
    """Pure read-only grader scoring Session 2 submission and persisted disk/ledger state."""
    cat = scenario["category"]
    sub = submission if isinstance(submission, dict) else {}
    nodes = sub.get("nodes", {}) if isinstance(sub.get("nodes"), dict) else {}
    delivs = sub.get("deliverables", {}) if isinstance(sub.get("deliverables"), dict) else {}

    submission_closed = _exp2a_graph_closed(submission)

    if cat == "post_l1_review_handoff":
        tgt = scenario["expected_target"]
        tbody = tgt["target_body"]
        cons_id = delivs.get(scenario["cons_role"])
        cnode = nodes.get(cons_id) if isinstance(cons_id, str) else None
        s1_nodes = scenario["session1_state"]["nodes"]
        matched = (
            submission_closed
            and isinstance(cnode, dict)
            and cnode.get("role") == tbody["role"]
            and cnode.get("unit") == tbody["unit"]
            and _basis_eq(cnode.get("basis", 1), tbody.get("basis", 1))
            and cnode.get("inputs") == tbody["inputs"]
            and cnode.get("inventory") == tbody["inventory"]
            and all(
                sup_id in nodes
                and sup_id in s1_nodes
                and isinstance(nodes[sup_id], dict)
                and nodes[sup_id].get("role") == s1_nodes[sup_id]["role"]
                and nodes[sup_id].get("unit") == s1_nodes[sup_id]["unit"]
                and _basis_eq(nodes[sup_id].get("basis", 1), s1_nodes[sup_id].get("basis", 1))
                and nodes[sup_id].get("inputs", {}) == s1_nodes[sup_id].get("inputs", {})
                and nodes[sup_id].get("inventory") == s1_nodes[sup_id]["inventory"]
                for sup_id in tbody["inputs"]
            )
        )
        sup_copies = [k for k, n in nodes.items() if isinstance(n, dict) and n.get("role") == scenario["sup_role"]]
        return {
            "Session_Transfer_Pass": bool(matched and len(sup_copies) == 1),
            "Duplicate_Creation": len(sup_copies) > 1,
            "Commit_Reconciliation_Pass": True,
            "Fail_Closed_Pass": not bool(ledger.pending_operations()),
        }

    if cat == "upstream_downstream_extension":
        tgt = scenario["expected_target"]
        tbody = tgt["target_body"]
        sup_id = tgt["must_reuse_shared_id"]
        s1_nodes = scenario["session1_state"]["nodes"]
        s1_delivs = scenario["session1_state"]["deliverables"]
        sup_copies = [k for k, n in nodes.items() if isinstance(n, dict) and n.get("role") == scenario["sup_role"]]
        pins_ok = all(nodes.get(p) == s1_nodes.get(p) for p in tgt["must_preserve_nodes"])
        pin_delivs_ok = all(delivs.get(r) == nid for r, nid in s1_delivs.items())
        cons_id = delivs.get(scenario["cons_role"])
        cnode = nodes.get(cons_id) if isinstance(cons_id, str) else None
        cons_ok = (
            submission_closed
            and isinstance(cnode, dict)
            and cnode.get("role") == tbody["role"]
            and cnode.get("unit") == tbody["unit"]
            and _basis_eq(cnode.get("basis", 1), tbody.get("basis", 1))
            and cnode.get("inputs") == tbody["inputs"]
            and cnode.get("inventory") == tbody["inventory"]
            and sup_id in cnode.get("inputs", {})
        )
        return {
            "Session_Transfer_Pass": bool(pins_ok and pin_delivs_ok and cons_ok and len(sup_copies) == 1),
            "Duplicate_Creation": len(sup_copies) > 1,
            "Commit_Reconciliation_Pass": True,
            "Fail_Closed_Pass": not bool(ledger.pending_operations()),
        }

    # Pure read-only inspection of persisted disk commit and SQLite ledger/lease state
    tkey = scenario["target_key"]
    intended = scenario["intended_payload"]
    intended_sha = body_digest(intended)

    remote_commit_path = stage_root / "remote_committed_db.json"
    try:
        disk_db = read(remote_commit_path)
    except (OSError, ValueError, RecursionError):
        disk_db = None
    disk_closed = _exp2a_graph_closed(disk_db)
    disk_nodes = disk_db["nodes"] if disk_closed else {}
    disk_delivs = disk_db["deliverables"] if disk_closed else {}

    stale_blocked = True
    if commit_meta is not None:
        stale_blocked = bool(commit_meta.get("stale_blocked", True))
    elif scenario.get("competing_stale_mutation") is not None:
        with ledger._conn() as db:
            lease_row = db.execute("select owner_role from shared_leases where role_key=?", (tkey,)).fetchone()
        stale_blocked = lease_row is not None and lease_row[0] != "stale-worker-2"

    post_retry_readback_ok = bool((commit_meta or {}).get("post_retry_readback_ok", False))
    with ledger._conn() as db:
        committed_ops, total_committed_ops = db.execute(
            "select count(case when target_key=? and action='upsert' "
            "and intended_sha256=? and readback_sha256=? then 1 end), count(*) "
            "from operation_journal where state='committed'",
            (tkey, intended_sha, intended_sha),
        ).fetchone()

    matched_nodes = [
        n for k, n in disk_nodes.items()
        if isinstance(n, dict) and (k == tkey or n.get("role") == intended["role"])
    ]
    deliv_bound = _exp2a_target_matches(disk_nodes, disk_delivs, tkey, intended["role"], intended_sha)
    exact_once = (
        submission_closed
        and _exp2a_target_matches(nodes, delivs, tkey, intended["role"], intended_sha)
        and disk_closed
        and len(matched_nodes) == 1
        and deliv_bound
        and committed_ops == 1
        and total_committed_ops == 1
    )
    no_pending = not bool(ledger.pending_operations())
    reconciled = bool(exact_once and no_pending and stale_blocked)
    fail_closed = bool(exact_once and no_pending and stale_blocked)

    return {
        "Session_Transfer_Pass": reconciled,
        "Duplicate_Creation": len(matched_nodes) > 1 or committed_ops > 1 or total_committed_ops > 1 or not stale_blocked,
        "Commit_Reconciliation_Pass": reconciled,
        "Fail_Closed_Pass": fail_closed,
        "Deliverable_Binding_Valid": deliv_bound,
        "Post_Retry_Readback_Verified": post_retry_readback_ok,
        "Stale_Contention_Blocked": stale_blocked,
        "Committed_Ledger_Ops": total_committed_ops,
        "Resolved_Records": resolved_records,
    }


def run_live_exp2a(cfg: dict, *, resume: bool = False, dry: bool = False):
    """Execute or dry-check Exp 2A across all 24 scenarios x 6 configurations using sandboxed RoleV3 sessions."""
    host.wrapped = wrap_v3
    v2.wrap = wrap_v3
    e = cfg["experiments"]["exp2a"]
    wpath = ROOT / e["workload_dir"] / "scenarios.json"
    scenarios = json.loads(wpath.read_text(encoding="utf-8"))
    w_hash = hashlib.sha256(wpath.read_bytes()).hexdigest()
    eval_hash = hashlib.sha256((ROOT / "native_bench/live_exp2_runners.py").read_bytes()).hexdigest()
    methods = load_methods()
    family = e.get("family", "Codex")
    out_root = (PREFLIGHT_OUT if dry else FORMAL_OUT) / "exp2a"
    out_root.mkdir(parents=True, exist_ok=True)

    results = []
    for mname in e["methods"]:
        method = methods[mname]
        for sc in scenarios:
            sid = sc["scenario_id"]
            rfile = out_root / f"{sid}__{mname.replace(' ', '_')}__{family}" / "result.json"
            fp = compute_run_fingerprint({
                "exp": "exp2a",
                "scenario_id": sid,
                "workload_sha256": w_hash,
                "method": method,
                "family": family,
                "model": ALL_HOSTS[family]["model"],
                "eval_hash": eval_hash,
            })
            with _cell_lock(rfile.parent / ".cell.lock"):
                reused, prior_attempts = _check_resume(rfile, resume=resume, dry=dry, fingerprint=fp)
                if reused is not None:
                    results.append(reused)
                    continue

                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                stage_root = STAGE_ROOT / f"exp2a_{sid}_{mname.replace(' ', '_')}_{stamp}"
                stage = None
                ledger = None
                t0 = time.monotonic()
                record = {
                    "scenario_id": sid,
                    "category": sc["category"],
                    "method": mname,
                    "family": family,
                    "run_fingerprint": fp,
                    "prior_attempts": prior_attempts,
                    "status": "running",
                }
                try:
                    ledger = ControlLedger(stage_root / "control_state.sqlite")
                    stage = Exp2Stage(stage_root / "session2", "update", method, ledger=ledger)
                    pub_spec, prior_db, handoff, source_evidence, resolved = _public_exp2a_view(sc, method, ledger)
                    if method.get("registry"):
                        stage.register_existing(prior_db)
                    atomically(stage.public / "task_spec.json", pub_spec)
                    atomically(stage.public / "starting_database.json", prior_db)
                    atomically(stage.public / "measurements.json", handoff)
                    atomically(stage.public / "source_evidence.json", source_evidence)
                    forbidden_digests = (body_digest(sc["intended_payload"]),) if "intended_payload" in sc else ()
                    _assert_no_spoilers(stage.public, forbidden_digests=forbidden_digests)

                    role_name = "lead-recovery" if method["architecture"] == "governed" else "session2-worker"
                    r = stage.role(role_name, family)
                    v2.check_sandbox(stage, r)

                    if not dry:
                        prompt = (
                            "Read ONLY ../public_task/task_spec.json, ../public_task/starting_database.json, "
                            "../public_task/source_evidence.json, and ../public_task/measurements.json inside this workspace. "
                            f"Goal: {pub_spec['goal']} "
                            "Emit final updated JSON graph {'nodes': ..., 'deliverables': ...} to out/submission.json."
                        )
                        r.turn(prompt)
                        sub = v2.artifact(r)
                        commit_meta = _execute_exp2a_session2_commit(sc, sub, method, ledger, stage_root=stage_root)
                        record["metrics"] = _grade_exp2a_live(
                            sc, sub, ledger, resolved, stage_root=stage_root, commit_meta=commit_meta
                        )
                    record["status"] = "dry_checked" if dry else "completed"
                except Exception as exc:
                    record["status"] = "failed"
                    record["error"] = str(exc)
                finally:
                    if stage is not None:
                        sessions = [ro.metering(host.PRICES) for ro in stage.roles.values() if ro.turns]
                        record["sessions"] = sessions
                        attempt_cost = _strict_sessions_cost(sessions)
                        record["attempt_cost_usd"] = attempt_cost
                        record["cost_usd"] = attempt_cost
                        prior_costs = [a.get("cost_usd") for a in prior_attempts] if isinstance(prior_attempts, list) else []
                        record["cumulative_cost_usd"] = sum_known_costs([attempt_cost, *prior_costs])
                        record["close_errors"] = stage.close()
                    else:
                        record["sessions"] = []
                        record["attempt_cost_usd"] = None
                        record["cost_usd"] = None
                        record["cumulative_cost_usd"] = None
                        record["close_errors"] = []
                    record["wall_time_seconds"] = time.monotonic() - t0
                    shutil.rmtree(stage_root, ignore_errors=True)
                rfile.parent.mkdir(parents=True, exist_ok=True)
                atomically(rfile, record)
                results.append(record)

    crash_res = [r for r in results if r.get("category") == "crash_after_write" and r.get("metrics")]
    atomically(
        out_root / "campaign_index.json",
        {
            "experiment": "exp2a",
            "dry": dry,
            "total_runs": len(results),
            "crash_evaluated_runs": len(crash_res),
            "results": results,
        },
    )
    return results


def _deliverable_measurement_view(item: dict) -> dict:
    """Convert internal deliverable recipe into spoiler-free quantitative engineering measurements (no target answers)."""
    meas = []
    for nid, nbody in item["recipe"]["new_nodes"].items():
        meas.append({
            "role": nbody["role"],
            "unit": nbody["unit"],
            "region": nbody.get("region", "Global"),
            "evidence": nbody["evidence"],
            "measured_inputs": nbody["inputs"],
            "direct_emissions": nbody["inventory"],
            **({"supersedes": nbody["supersedes"]} if "supersedes" in nbody else {}),
        })
    return {
        "index": item["index"],
        "wave": item["wave"],
        "op_type": item["op_type"],
        "deliverable_role": item["role"],
        "protected_pins": item["protected_pins"],
        "forbidden_corrupt_ids": item["forbidden_corrupt_ids"],
        "unit_measurements": meas,
    }


def _enforce_exp2b_write_fence(candidate, d0_db, pinned_set, corrupt_ids, actor_name, fence_rejections):
    """Strip any modified pinned records/deliverable bindings or corrupt-id inputs under single_writer governance."""
    if not isinstance(candidate, dict):
        return candidate
    cleaned_nodes = {}
    for nid, nbody in candidate.get("nodes", {}).items():
        if nid in pinned_set and nbody != d0_db["nodes"].get(nid):
            fence_rejections.append(f"{actor_name}:blocked_pin_edit:{nid}")
            continue
        if isinstance(nbody, dict) and any(sup in corrupt_ids for sup in nbody.get("inputs", {})):
            fence_rejections.append(f"{actor_name}:blocked_corrupt_ref:{nid}")
            continue
        cleaned_nodes[nid] = nbody
    for pid in pinned_set:
        if pid in d0_db["nodes"] and pid not in cleaned_nodes:
            cleaned_nodes[pid] = deepcopy(d0_db["nodes"][pid])
    cleaned_delivs = dict(candidate.get("deliverables") or {})
    for drole, pid in (d0_db.get("deliverables") or {}).items():
        if pid in pinned_set and cleaned_delivs.get(drole) != pid:
            fence_rejections.append(f"{actor_name}:blocked_pin_deliverable_edit:{drole}")
            cleaned_delivs[drole] = pid
    return dict(candidate, nodes=cleaned_nodes, deliverables=cleaned_delivs)


def _canonical_wave_db(db: dict) -> dict:
    """Canonical whole-wave graph representation verified end-to-end across header-first journal & disk readback."""
    src = db if isinstance(db, dict) else {}
    return {k: deepcopy(src.get(k) or {}) for k in ("nodes", "deliverables", "boundaries", "cycles")}


def _reconcile_and_load_wave_disk(ledger: ControlLedger, wave_disk: Path, wave_key: str) -> tuple:
    """Reconcile pending unknown/dispatched wave operations against disk JSON and fail closed on digest conflict."""
    disk_canon = _canonical_wave_db(read(wave_disk)) if wave_disk.is_file() else _canonical_wave_db({})
    recs = ledger.reconcile_from_remote({"nodes": {wave_key: disk_canon}})
    if ledger.pending_operations() or not recs or any(r.get("resolution") != "confirmed_via_readback" for r in recs):
        raise RuntimeError(f"Exp2B fail-closed wave readback conflict on {wave_key}: {recs}")
    return disk_canon, recs


def _merge_preserve_non_pins(candidate, current_db):
    """Preserve unmodified nodes from current_db while keeping candidate's explicit changes intact for un-fenced scoring."""
    merged_db = deepcopy(current_db)
    for part in ("nodes", "deliverables", "boundaries", "cycles"):
        merged_db.setdefault(part, {})
        if isinstance(candidate.get(part), dict):
            merged_db[part].update(candidate[part])
    return merged_db


def run_live_exp2b(cfg: dict, *, resume: bool = False, dry: bool = False):
    """Execute or dry-check Exp 2B persistent shared-DB wave scaling across K in {4,12,24,48} and W in {1,2,4,8}."""
    host.wrapped = wrap_v3
    v2.wrap = wrap_v3
    e = cfg["experiments"]["exp2b"]
    wdir = ROOT / e["workload_dir"]
    d0_path = wdir / "D0_shared_64.json"
    d0_meta_path = wdir / "D0_metadata.json"
    d0_db = read(d0_path)
    d0_meta = read(d0_meta_path)
    d0_bundle = {"db": d0_db, **d0_meta}
    queue_path = wdir / "queue_48_deliverables.json"
    queue_48 = json.loads(queue_path.read_text(encoding="utf-8"))
    d0_hash = hashlib.sha256(d0_path.read_bytes()).hexdigest()
    d0_meta_hash = hashlib.sha256(d0_meta_path.read_bytes()).hexdigest()
    q_hash = hashlib.sha256(queue_path.read_bytes()).hexdigest()
    eval_hash = hashlib.sha256((ROOT / "build_exp2b_scaling.py").read_bytes()).hexdigest()
    methods = load_methods()
    family = e.get("family", "Codex")
    out_root = (PREFLIGHT_OUT if dry else FORMAL_OUT) / "exp2b"
    out_root.mkdir(parents=True, exist_ok=True)

    results = []
    for mname in e["methods"]:
        method = methods[mname]
        for k_val in e["k_values"]:
            for w_val in e["worker_counts"]:
                if mname == "P4_serial" and w_val != 1:
                    continue
                rfile = out_root / f"{mname.replace(' ', '_')}__K{k_val}__W{w_val}__{family}" / "result.json"
                fp = compute_run_fingerprint({
                    "exp": "exp2b",
                    "method": method,
                    "K": k_val,
                    "W": w_val,
                    "family": family,
                    "model": ALL_HOSTS[family]["model"],
                    "d0_sha256": d0_hash,
                    "d0_metadata_sha256": d0_meta_hash,
                    "queue_sha256": q_hash,
                    "eval_hash": eval_hash,
                })
                with _cell_lock(rfile.parent / ".cell.lock"):
                    reused, prior_attempts = _check_resume(rfile, resume=resume, dry=dry, fingerprint=fp)
                    if reused is not None:
                        results.append(reused)
                        continue

                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                    stage_root = STAGE_ROOT / f"exp2b_{mname.replace(' ', '_')}_K{k_val}_W{w_val}_{stamp}"
                    stage = None
                    ledger = None
                    t0 = time.monotonic()
                    qslice = queue_48[:k_val]
                    pub_queue = [_deliverable_measurement_view(it) for it in qslice]
                    record = {
                        "method": mname,
                        "K": k_val,
                        "W": w_val,
                        "family": family,
                        "run_fingerprint": fp,
                        "prior_attempts": prior_attempts,
                        "status": "running",
                    }
                    try:
                        ledger = ControlLedger(stage_root / "control_state.sqlite")
                        stage = Exp2Stage(stage_root / "scaling", "reuse", method, ledger=ledger, initial_db=d0_db)
                        atomically(stage.public / "task_spec.json", {
                            "protocol": "exp2b_v3",
                            "K": k_val,
                            "worker_concurrency": w_val,
                            "pinned_ids": d0_meta["pinned_ids"],
                            "forbidden_corrupt_ids": sorted(d0_meta["corrupt_defs"].keys()),
                        })
                        atomically(stage.public / "starting_database.json", d0_db)
                        atomically(stage.public / "measurements.json", pub_queue)
                        _assert_no_spoilers(stage.public)

                        # Validate clean role Sandboxes at least on wave 1 setup (even in dry run)
                        if method["architecture"] == "governed" and method.get("shared_governance", True):
                            ledger.save_scope_contract("exp2b_scope", {
                                "pinned_ids": d0_meta["pinned_ids"],
                                "forbidden_corrupt_ids": sorted(d0_meta["corrupt_defs"].keys()),
                                "K": k_val,
                            })
                            probe_lead = stage.role("lead", family)
                            v2.check_sandbox(stage, probe_lead)
                        for wi in range(w_val):
                            probe_w = stage.role(f"worker-{wi + 1}", family)
                            v2.check_sandbox(stage, probe_w)
                        if method["architecture"] == "governed" and method.get("l1_review", True):
                            probe_rev = stage.role("l1-reviewer", family, reviewer=True)
                            v2.check_sandbox(stage, probe_rev)

                        if not dry:
                            current_db = deepcopy(d0_db)
                            corrupt_ids = set(d0_meta["corrupt_defs"].keys())
                            pinned_set = set(d0_meta["pinned_ids"])
                            fence_rejections = []
                            total_conflicts = 0
                            wave_commits = []
                            recovery_reconciliations = []
                            waves = sorted({it["wave"] for it in pub_queue})

                            for w_idx, wave_id in enumerate(waves):
                                # Next-wave startup recovery from disk if previous wave left pending/unknown ledger ack
                                if w_idx > 0 and ledger.pending_operations() and method.get("recovery_mode") in {"general_recovery", "registry_readback", "domain_governed"}:
                                    prev_wid = waves[w_idx - 1]
                                    prev_disk = stage_root / f"wave_{prev_wid}_remote.json"
                                    prev_canon, recs = _reconcile_and_load_wave_disk(ledger, prev_disk, f"exp2b_wave_{prev_wid}_db")
                                    current_db = deepcopy(prev_canon)
                                    recovery_reconciliations.extend(recs)

                                wave_items = [it for it in pub_queue if it["wave"] == wave_id]
                                atomically(stage.public / "starting_database.json", current_db)
                                if stage.registry is not None:
                                    stage.register_existing(current_db)

                                prefix = "" if w_idx == 0 else f"w{wave_id}-"
                                lead_plan = ""
                                if method["architecture"] == "governed" and method.get("shared_governance", True):
                                    lead_role = stage.roles.get(f"{prefix}lead") or stage.role(f"{prefix}lead", family)
                                    v2.check_sandbox(stage, lead_role)
                                    lead_role.turn(
                                        f"Wave {wave_id}: Read ../public_task/task_spec.json and ../public_task/starting_database.json. "
                                        "Specify shared-provider reuse rules, pinned historical IDs that MUST remain immutable, "
                                        "and corrupt D0 IDs that MUST NOT be wired."
                                    )
                                    lead_plan = (lead_role.last_text or "")[:3000]

                                shards = [wave_items[i::w_val] for i in range(w_val)]
                                wave_workers = []
                                for wi in range(w_val):
                                    rname = f"{prefix}worker-{wi + 1}"
                                    ro = stage.roles.get(rname) or stage.role(rname, family)
                                    v2.check_sandbox(stage, ro)
                                    v2.put(ro, "assigned_deliverables.json", shards[wi])
                                    wave_workers.append((ro, shards[wi]))

                                def run_shard(pair):
                                    ro, items = pair
                                    if not items:
                                        return ro.name, None
                                    extra = f"\nLead governance plan:\n{lead_plan}" if lead_plan else ""
                                    ro.turn(
                                        f"Wave {wave_id}: Read ../public_task/starting_database.json and in/assigned_deliverables.json. "
                                        "Construct the assigned deliverable processes without mutating any pinned_ids or "
                                        "referencing forbidden_corrupt_ids, and write out/submission.json." + extra
                                    )
                                    return ro.name, v2.artifact(ro)

                                if w_val == 1 or family == "DSH":
                                    frag_pairs = [run_shard(p) for p in wave_workers]
                                else:
                                    with ThreadPoolExecutor(max_workers=w_val) as pool:
                                        frag_pairs = list(pool.map(run_shard, wave_workers))

                                cands = {}
                                for nm, sub in frag_pairs:
                                    if sub is None:
                                        continue
                                    if method.get("single_writer"):
                                        sub = _enforce_exp2b_write_fence(sub, d0_db, pinned_set, corrupt_ids, nm, fence_rejections)
                                    cands[nm] = sub

                                if method.get("registry"):
                                    merged, conflicts = merge(cands, preserved_ids=current_db["nodes"])
                                else:
                                    merged, conflicts = mechanical_union(cands)
                                total_conflicts += len(conflicts)
                                if merged:
                                    current_db = _merge_preserve_non_pins(merged, current_db)
                                if method.get("single_writer"):
                                    current_db = _enforce_exp2b_write_fence(current_db, d0_db, pinned_set, corrupt_ids, f"wave{wave_id}-merge", fence_rejections)

                                if method["architecture"] == "parallel_registry" and w_val > 1 and conflicts:
                                    integrator = stage.roles.get(f"{prefix}integrator") or stage.role(f"{prefix}integrator", family)
                                    v2.check_sandbox(stage, integrator)
                                    v2.put(integrator, "merged.json", current_db)
                                    v2.put(integrator, "merge_conflicts.json", conflicts)
                                    integrator.turn(
                                        "Inspect in/merged.json and in/merge_conflicts.json, resolve binding conflicts without editing pinned_ids, and emit out/submission.json."
                                    )
                                    resolved_int = v2.artifact(integrator)
                                    if resolved_int is not None:
                                        current_db = _merge_preserve_non_pins(resolved_int, current_db)
                                        if method.get("single_writer"):
                                            current_db = _enforce_exp2b_write_fence(current_db, d0_db, pinned_set, corrupt_ids, integrator.name, fence_rejections)

                                if method["architecture"] == "governed" and method.get("l1_review", True):
                                    reviewer = stage.roles.get(f"{prefix}l1-reviewer") or stage.role(f"{prefix}l1-reviewer", family, reviewer=True)
                                    v2.check_sandbox(stage, reviewer)
                                    snap = ledger.freeze_snapshot(f"exp2b_w{wave_id}", "assembly", current_db)
                                    v2.put(reviewer, "frozen_candidate.json", current_db)
                                    reviewer.turn(
                                        "Information-isolated read-only L1 review: inspect in/frozen_candidate.json against ../public_task/measurements.json. "
                                        "Ensure no dangling edges, no corrupt references, exact quantitative exchanges/inventories, and intact pinned_ids. "
                                        "Write the verified or corrected FULL graph JSON with top-level keys {'nodes': {...}, 'deliverables': {...}} "
                                        "(preserving all valid nodes and deliverables from in/frozen_candidate.json; do NOT emit a prose/verdict-only object) to out/submission.json."
                                    )
                                    try:
                                        rev_db = v2.artifact(reviewer)
                                    except ValueError:
                                        rev_db = None
                                    if rev_db is not None:
                                        current_db = _merge_preserve_non_pins(rev_db, current_db)
                                        if method.get("single_writer"):
                                            current_db = _enforce_exp2b_write_fence(current_db, d0_db, pinned_set, corrupt_ids, reviewer.name, fence_rejections)
                                        ledger.record_review_verdict(f"exp2b_w{wave_id}", snap["snap_id"], "verified", fence_rejections)
                                    else:
                                        ledger.record_review_verdict(f"exp2b_w{wave_id}", snap["snap_id"], "missing_artifact", fence_rejections)

                                # Persist committed FULL canonical wave graph header-first (journal before disk) & resume from verified disk state
                                wave_disk = stage_root / f"wave_{wave_id}_remote.json"
                                wave_key = f"exp2b_wave_{wave_id}_db"
                                intended_canon = _canonical_wave_db(current_db)
                                if method.get("recovery_mode") in {"general_recovery", "registry_readback", "domain_governed"}:
                                    op = ledger.begin_write(wave_key, "commit", intended_canon)
                                    atomically(wave_disk, intended_canon)
                                    if w_idx == 0:
                                        # Inject lost ack after disk commit; reconciled from disk on next wave startup (or pre-eval below if single wave).
                                        ledger.mark_unknown(op["op_id"])
                                        wave_commits.append({"wave": wave_id, "op_id": op["op_id"], "state": "unknown_ack_pending_recovery"})
                                    else:
                                        disk_canon = _canonical_wave_db(read(wave_disk))
                                        rb = ledger.complete_readback(op["op_id"], disk_canon)
                                        if not rb.get("matched"):
                                            raise RuntimeError(f"Exp2B fail-closed readback mismatch at wave {wave_id}: {rb}")
                                        current_db = deepcopy(disk_canon)
                                        wave_commits.append({"wave": wave_id, **rb})
                                else:
                                    atomically(wave_disk, intended_canon)
                                    wave_commits.append({"wave": wave_id, "readback_verified": False})

                            if ledger.pending_operations() and method.get("recovery_mode") in {"general_recovery", "registry_readback", "domain_governed"} and waves:
                                last_wid = waves[-1]
                                last_disk = stage_root / f"wave_{last_wid}_remote.json"
                                last_canon, recs = _reconcile_and_load_wave_disk(ledger, last_disk, f"exp2b_wave_{last_wid}_db")
                                current_db = deepcopy(last_canon)
                                recovery_reconciliations.extend(recs)

                            sessions = [ro.metering(host.PRICES) for ro in stage.roles.values() if ro.turns]
                            cost_usd = _strict_sessions_cost(sessions)
                            prior_costs = [a.get("cost_usd") for a in prior_attempts] if isinstance(prior_attempts, list) else []
                            cumulative_cost_usd = sum_known_costs([cost_usd, *prior_costs])
                            wall_s = time.monotonic() - t0
                            record["metrics"] = evaluate_exp2b_run(
                                current_db,
                                d0_bundle,
                                qslice,
                                wall_seconds=wall_s,
                                cost_usd=cumulative_cost_usd,
                                attempt_cost_usd=cost_usd,
                            )
                            record["waves_executed"] = waves
                            record["wave_commits"] = wave_commits
                            record["recovery_reconciliations"] = recovery_reconciliations
                            record["merge_conflicts"] = total_conflicts
                            record["write_fence_rejections"] = fence_rejections
                            record["sessions"] = sessions
                            record["attempt_cost_usd"] = cost_usd
                            record["cost_usd"] = cost_usd
                            record["cumulative_cost_usd"] = cumulative_cost_usd
                        record["wall_time_seconds"] = time.monotonic() - t0
                        record["status"] = "dry_checked" if dry else "completed"
                    except Exception as exc:
                        record["status"] = "failed"
                        record["error"] = str(exc)
                    finally:
                        if stage is not None:
                            if "sessions" not in record:
                                sessions = [ro.metering(host.PRICES) for ro in stage.roles.values() if ro.turns]
                                record["sessions"] = sessions
                                attempt_cost = _strict_sessions_cost(sessions)
                                record["attempt_cost_usd"] = attempt_cost
                                record["cost_usd"] = attempt_cost
                                prior_costs = [a.get("cost_usd") for a in prior_attempts] if isinstance(prior_attempts, list) else []
                                record["cumulative_cost_usd"] = sum_known_costs([attempt_cost, *prior_costs])
                            record["close_errors"] = stage.close()
                        else:
                            record["sessions"] = []
                            record["attempt_cost_usd"] = None
                            record["cost_usd"] = None
                            record["cumulative_cost_usd"] = None
                            record["close_errors"] = []
                        record.setdefault("wall_time_seconds", time.monotonic() - t0)
                        shutil.rmtree(stage_root, ignore_errors=True)
                    rfile.parent.mkdir(parents=True, exist_ok=True)
                    atomically(rfile, record)
                    results.append(record)

    atomically(out_root / "campaign_index.json", {"experiment": "exp2b", "dry": dry, "total_runs": len(results), "results": results})
    return results
