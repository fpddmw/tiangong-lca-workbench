"""One scheduler per machine; production can only deliver state=0 drafts."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
from threading import Event, Thread

from agent_execution.pipeline import execute_card_pipeline
from demand_adapters.base import effective_status
from execution_lease import ExecutionBusy, FileLock, atomic_json
from lane_router import triage_demand
from workbench_safety import circuit_breaker as cb, meta_gate as mg
from workbench_safety.write_journal import has_pending_reconcile
from ._common import inside, run_directory, safe_name
from .bundler import BundleClaimConflict, claim_local_bundle, group_coupled_demands
from .sharding import filter_shard_demands
from .triage import triage_legacy_dataset


class ProductionBoundaryError(PermissionError):
    pass


def assert_production_no_submit(actions):
    """Inspect planned actions AND observed receipts; never accept a 0->20 step."""
    def inspect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("submit", "resubmit", "publish") and child is not False:
                    raise ProductionBoundaryError("Production attempted a submission/publication action")
                if key in ("state", "state_code", "current_state", "target_state", "to_state", "to") and str(child) in ("20", "100"):
                    raise ProductionBoundaryError("Production must stop at state=0; submission/publication belongs to downstream jobs")
                inspect(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                inspect(child)
        elif isinstance(value, str) and (re.search(r"\b(?:submit|resubmit|publish|submitted|published)\b", value, re.I)
                or re.search(r"(?:state\s*[=:]\s*20|0\s*(?:->|→)\s*20)", value, re.I)):
            raise ProductionBoundaryError("Production attempted a submission/publication action")
    inspect(actions)


@contextmanager
def _renew_bundle(adapter, members, assignee, lease_hours):
    """Retain leases throughout model execution AND persistence/readback."""
    stop, errors = Event(), []
    def renew():
        while not stop.wait(min(300.0, lease_hours * 3600 / 3)):
            try:
                for did in members:
                    item = adapter.get_demand(did)
                    if item.get("status") == "claimed":
                        receipt = adapter.heartbeat_demand(did, assignee, lease_hours=lease_hours)
                        if receipt.get("assignee") != assignee or receipt.get("status") != "claimed":
                            raise BundleClaimConflict("Heartbeat lost bundle ownership")
            except Exception as exc:
                errors.append(str(exc))
                return
    thread = Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield errors
    finally:
        stop.set()
        thread.join(timeout=5)
        if thread.is_alive():
            errors.append("Heartbeat is still awaiting a board response; reconcile ownership")


def run_scheduler_cycle(root: Path, adapter, *, machine_id: str, assignee: str,
                        shard_index: int = 0, total_shards: int = 1, mode: str = "autopilot",
                        pipeline_runner=execute_card_pipeline, lease_hours: float = 24.0,
                        pretriage_legacy: bool = True, guardrails: dict | None = None,
                        decision_sheets: dict | None = None, now=None) -> dict:
    root = Path(root).resolve()
    safe_name(machine_id)
    filter_shard_demands([], shard_index=shard_index, total_shards=total_shards)
    if mode not in ("autopilot", "review-first"):
        raise ValueError("mode must be autopilot or review-first")
    try:
        with FileLock(root, ["scheduler", machine_id]):
            present = [(root / rel).is_file() for rel in mg.L0_PROTECTED_RELPATHS]
            if any(present) and not all(present):
                raise mg.MetaGateViolation("Partial L0 installation; restore protected files before dispatch")
            baseline = mg.capture_l0_digests(root) if all(present) else None
            def integrity():
                if baseline is not None:
                    mg.verify_l0_integrity(root, baseline)
            cfg = cb.load_autopilot_config(root)
            cb.check_dispatch_allowed(root, scope="global", autopilot_cfg=cfg, now=now)
            # One batch snapshot, including holders: an open-only query hides
            # occupied members of a coupled group and can split that group.
            board = adapter.list_demands(include_expired=True)
            sharded = filter_shard_demands(board, shard_index=shard_index, total_shards=total_shards)
            result = {"status": "completed", "machine_id": machine_id, "mode": mode,
                      "meta_gate": "pass" if baseline is not None else "not_run",
                      "pulled": len(board), "open_count": sum(effective_status(i) == "open" for i in board),
                      "bundles": [], "items": [], "skipped": []}
            try:
                for bundle in group_coupled_demands(sharded):
                    integrity()
                    cb.check_dispatch_allowed(root, scope="global", autopilot_cfg=cfg, now=now)
                    classified, blockers = [], []
                    for item in bundle["items"]:
                        did = item["demand_id"]
                        lane = triage_demand(item, role="author", cn_only=False, guardrails=guardrails)
                        legacy = triage_legacy_dataset(item.get("legacy_metadata", item), guardrails=guardrails) if (
                            pretriage_legacy and (item.get("legacy") or "legacy_metadata" in item)) else None
                        classified.append({"demand_id": did, "lane": lane, "legacy_triage": legacy})
                        if effective_status(item) != "open" or lane["triage"] == "red_console" or (legacy and legacy["route"] == "console_blocked"):
                            blockers.append(did)
                        if has_pending_reconcile(run_directory(root, item)):
                            blockers.append(did)
                        # Audit failures can pause one lane or author pool without
                        # stopping unrelated production on this machine.
                        scopes = [f"bundle:{bundle['bundle_id']}"]
                        scopes.append(item.get("breaker_scope") or f"lane:{item.get('lane') or lane['triage']}")
                        if item.get("author_pool"):
                            scopes.append(f"pool:{item['author_pool']}")
                        try:
                            for scope in scopes:
                                cb.check_dispatch_allowed(root, scope=scope, autopilot_cfg=cfg, now=now)
                        except cb.ScopedBreakerOpenError:
                            blockers.append(did)
                        assert_production_no_submit(item.get("actions", []))
                    if blockers:
                        result["skipped"].append({"bundle_id": bundle["bundle_id"], "reason": "coupled_member_unavailable",
                                                  "member_ids": sorted(set(blockers)), "triage": classified})
                        continue
                    try:
                        claim = claim_local_bundle(root, adapter, bundle["member_ids"], assignee=assignee,
                            lease_hours=lease_hours, bundle_id=bundle["bundle_id"],
                            decision_sheet=(decision_sheets or {}).get(bundle["coupling_key"]))
                    except BundleClaimConflict as exc:
                        result["skipped"].append({"bundle_id": bundle["bundle_id"], **exc.as_dict()})
                        # A failed rollback is unresolved ownership, not a clean skip.
                        if exc.rollback_errors:
                            result["status"] = "reconciliation_required"
                            break
                        continue
                    result["bundles"].append(claim["bundle_id"])
                    with _renew_bundle(adapter, bundle["member_ids"], assignee, lease_hours) as heartbeat_errors:
                        for card in claim["items"]:
                            integrity()
                            cb.check_dispatch_allowed(root, scope="global", autopilot_cfg=cfg, now=now)
                            if heartbeat_errors:
                                break
                            run_dir = run_directory(root, card)
                            run_dir.mkdir(parents=True, exist_ok=True)
                            demand_path = inside(run_dir, run_dir / "demand.json")
                            atomic_json(demand_path, card)
                            inputs = {"demand.json": {"sha256": hashlib.sha256(demand_path.read_bytes()).hexdigest()},
                                      "bundle_id": claim["bundle_id"], "triage": next(c for c in classified if c["demand_id"] == card["demand_id"])}
                            sheet_path = root / "workspace/bundles" / claim["bundle_id"] / "shared-decision-sheet.json"
                            if sheet_path.is_file():
                                sheet_bytes = inside(root, sheet_path).read_bytes()
                                atomic_json(inside(run_dir, run_dir / "input/shared-decision-sheet.json"),
                                            json.loads(sheet_bytes))
                                inputs["shared-decision-sheet.json"] = {"sha256": hashlib.sha256(sheet_bytes).hexdigest()}
                            try:
                                receipt = pipeline_runner(root, card["demand_id"], mode=mode, input_manifest=inputs, now=now)
                                assert_production_no_submit(receipt)
                                result["items"].append({"demand_id": card["demand_id"], "result": receipt})
                            except ProductionBoundaryError:
                                cb.record_scoped_outcome(root, scope="global", ok=False, redline_violation=True,
                                                         reason="Production attempted submission", now=now)
                                raise
                            except Exception as exc:
                                # Keep claims on errors: the write journal may have
                                # remote effects that must be reconciled first.
                                result["items"].append({"demand_id": card["demand_id"], "status": "blocked", "error": str(exc)})
                            integrity()
                    if heartbeat_errors:
                        result.update(status="reconciliation_required", heartbeat_errors=heartbeat_errors)
                        break
            finally:
                integrity()
            return result
    except ExecutionBusy:
        return {"status": "busy", "machine_id": machine_id, "items": []}
