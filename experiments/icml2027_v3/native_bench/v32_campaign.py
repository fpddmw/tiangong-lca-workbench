"""Isolated v3.2 cell execution and reporting over the frozen v3 evaluator."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import subprocess
import tempfile
import time

from evaluate_capsule_v3 import read, score_extension_v3, score_maintenance_v3, score_static_v3
from native_bench import live_runner as host, live_runner_v2 as v2
from native_bench.control_state import ControlLedger, check_resume_receipt, compute_run_fingerprint, sum_known_costs
from native_bench.export_public_view import verify as verify_public
from native_bench.live_exp2_runners import _cell_lock, _strict_sessions_cost
from native_bench.live_runner_v3 import ALL_HOSTS, StageV3, wrap_v3
from native_bench.offline_lca_cli import atomically

ROOT = Path(__file__).resolve().parents[1]
PHASES = ("build", "reuse", "update")


def output_root(dry):
    return ROOT / "out" / ("v3_preflight" if dry else "v3_formal")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sandbox_probe(stage, role):
    """Exercise the production Seatbelt profile using a supervisor-owned sentinel."""
    sentinel = stage.workspace / "v32-private-probe"
    sentinel.touch()
    script = (
        "import os, pathlib, sys\n"
        "assert not os.access(sys.argv[1], os.R_OK) and not os.access(sys.argv[1], os.W_OK)\n"
        "assert pathlib.Path('../public_task/measurements.json').is_file()\n"
        "assert not os.access('../public_task/measurements.json', os.W_OK)\n"
        "pathlib.Path('out/v32-boundary-check').write_text('ok')\n"
    )
    child = subprocess.run(wrap_v3(stage, role, ["/usr/bin/python3", "-B", "-c", script, sentinel], True),
                           cwd=role.cwd, env=host.platform_env(role.tmp, role.host),
                           capture_output=True, text=True, timeout=15)
    if child.returncode:
        raise RuntimeError(f"v3.2 Seatbelt probe failed for {role.name}: {child.stderr.strip()}")


def stage_dir():
    root = ROOT / ".v32-cache/stages"
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=root, prefix="cell-")


def receipt_identity(method, family):
    return {"method": method, "family": family, "model": ALL_HOSTS[family]["model"],
            "billing_mode": ALL_HOSTS[family]["billing"], "spoiler_hits": None}


def run_cells(directory, cells, execute, *, dry, resume, workers):
    directory.mkdir(parents=True, exist_ok=True)

    def run_one(cell):
        cell_dir = directory / cell["key"]
        result = cell_dir / "result.json"
        fingerprint = compute_run_fingerprint(cell)
        row = dict(cell["identity"], run_fingerprint=fingerprint, prior_attempts=[], status="running")
        with _cell_lock(cell_dir / ".cell.lock"):
            cached, history = check_resume_receipt(result, resume=resume, dry=dry, fingerprint=fingerprint)
            if cached is not None:
                return cached
            row["prior_attempts"] = history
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
    atomically(directory / "campaign_index.json",
               {"schema_version": "v3.2", "experiment": directory.name, "dry": dry,
                "total_runs": len(rows), "results": rows})
    counts = {state: sum(row["status"] == state for row in rows)
              for state in ("dry_checked", "completed", "failed")}
    print(f"{directory.name}: total={len(rows)}, " + ", ".join(f"{state}={n}" for state, n in counts.items()))
    return counts["failed"]


def run_lifecycle(cell_dir, capsule, method, row, solve, *, dry, stage_cls=StageV3):
    row["phases"] = {}
    prior, handoff, costs = None, None, []
    start = time.monotonic()
    contract = None if dry else read(capsule / "private/v2_contract.json")
    if not dry:
        for phase in PHASES:
            (cell_dir / f"{phase}_submission.json").unlink(missing_ok=True)
    try:
        with stage_dir() as area:
            root = Path(area)
            ledger = ControlLedger(root / "control_state.sqlite")
            for phase in PHASES:
                info = row["phases"].setdefault(phase, {})
                stage = stage_cls(root / phase, capsule, phase, method, prior=prior,
                                  prior_handoff=handoff, ledger=ledger)
                phase_start = time.monotonic()
                try:
                    verified = verify_public(stage.public)
                    if verified["spoiler_hits"]:
                        raise RuntimeError(f"Public-task spoiler check failed in {phase}")
                    row["spoiler_hits"] = 0
                    info["public_task"] = verified
                    candidate, trace = solve(stage, phase, prior)
                    info["trace"] = trace
                    admissible = isinstance(candidate, dict)
                    if method.get("l2_gate"):
                        admissible &= trace.get("l2_gate_passed") is True
                    if method.get("recovery_mode") == "domain_governed":
                        admissible &= trace.get("readback_verified") is True
                    info["mechanism_complete"] = dry or admissible
                    if not dry:
                        info["lifecycle_advance_held"] = not admissible
                        if phase != "build" and prior is None:
                            dispatched = bool(trace.get("dispatch"))
                            info.update(missing_admissible_prior=True, executed_cold_recovery=dispatched,
                                        skipped_due_to_missing_prior=not dispatched)
                        if admissible:
                            atomically(cell_dir / f"{phase}_submission.json", candidate)
                        evaluated = candidate if admissible else prior
                        empty = {"nodes": {}, "deliverables": {}}
                        if phase == "build":
                            info["metrics"] = score_static_v3(contract, evaluated or empty)
                        elif phase == "reuse":
                            cost = _strict_sessions_cost([r.metering(host.PRICES) for r in stage.roles.values() if r.turns])
                            info["metrics"] = score_extension_v3(contract, prior, evaluated,
                                                                costs=(costs[0], cost))
                        else:
                            info["metrics"] = score_maintenance_v3(contract, prior, evaluated)
                        if admissible:
                            prior = candidate
                        if method.get("structured_handoff") and method.get("recovery_mode") == "domain_governed":
                            handoff = ledger.export_handoff_packet(structured=True)
                finally:
                    info["close_errors"] = stage.close()
                    info["wall_time_seconds"] = time.monotonic() - phase_start
                    info["sessions"] = [r.metering(host.PRICES) for r in stage.roles.values() if r.turns]
                    info["cost_usd"] = _strict_sessions_cost(info["sessions"])
                    costs.append(info["cost_usd"])
    finally:
        row["total_wall_seconds"] = time.monotonic() - start
        row["attempt_cost_usd"] = sum_known_costs(costs) if len(costs) == len(PHASES) else None
        row["claude_sessions"] = sum("claude" in str(s.get("model", "")).lower()
                                     for phase in row["phases"].values() for s in phase.get("sessions", ()))
