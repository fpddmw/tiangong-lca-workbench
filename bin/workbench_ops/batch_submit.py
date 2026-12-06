"""Independent state=0 -> 20 submissions with audit, Flow and DAG gates."""
import heapq
from pathlib import Path

from execution_lease import FileLock, atomic_json
from workbench_safety.write_journal import has_pending_reconcile
from workbench_safety.snapshot_gate import SnapshotGateError, verify_review_snapshot_binding
from ._common import guard_cli, inside, read_json, role_binding, run_directory


def assert_batch_submit_command(root, actions):
    guard_cli(root, "batch_submitter", actions)


def _eligibility(root, item, flow_states):
    if item.get("state") != 0 or isinstance(item.get("state"), bool):
        return "requires_state0"
    run_dir = run_directory(root, item)
    if has_pending_reconcile(run_dir) or item.get("pending_reconcile"):
        return "pending_reconcile"
    receipt = inside(run_dir, run_dir / "submission-receipt.json")
    if receipt.exists():
        return "existing_submission_requires_readback"
    audit = item
    audit_path = inside(run_dir, run_dir / "audit-report.json")
    audit_from_disk = bool(item.get("run_dir")) or audit_path.exists()
    if audit_from_disk:
        try:
            audit = read_json(audit_path)
        except (OSError, ValueError):
            return "missing_audit_report"
    if not isinstance(audit, dict) or audit.get("submit_eligible") is False or item.get("submit_eligible") is False:
        return "audit_not_eligible"
    if item.get("audit_passed") is False or not (audit.get("submit_eligible") is True or audit.get("audit_passed") is True):
        return "audit_not_passed"
    if audit.get("verdict") not in (None, "PASS") or audit.get("audit_failed") is True:
        return "audit_not_passed"
    if audit_from_disk:
        if audit.get("demand_id") != item["demand_id"] or not audit.get("snapshot_sha256"):
            return "audit_snapshot_missing"
        binding = verify_review_snapshot_binding(run_dir, require_heterogeneous=True)
        if binding["snapshot_sha256"] != audit["snapshot_sha256"]:
            return "audit_snapshot_mismatch"
    if item.get("snapshot_sha256") and audit.get("snapshot_sha256") != item["snapshot_sha256"]:
        return "audit_snapshot_mismatch"
    flows = item.get("referenced_flows", [])
    if not isinstance(flows, list):
        return "invalid_referenced_flows"
    for ref in flows:
        uid = ref.get("flow_uuid") or ref.get("uuid") if isinstance(ref, dict) else ref
        if not isinstance(uid, str) or flow_states.get(uid) != 100:
            return "flow_not_state100"
    return None


def _aliases(item):
    return {str(item[k]).split("@")[0] for k in ("demand_id", "process_uuid", "process_id", "uuid", "dataset_id", "target_ref", "result_ref")
            if item.get(k) and not str(item[k]).startswith("TO_CREATE_IN_DW:")}


def plan_batch_submission(root: Path, candidates: list[dict], *, flow_states: dict[str, int],
                          in_review_count: int, max_in_review_watermark: int) -> dict:
    for value in (in_review_count, max_in_review_watermark):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("Review counts and watermark must be non-negative integers")
    root = Path(root).resolve()
    items, aliases = {}, {}
    for item in candidates:
        did = item["demand_id"]
        if did in items:
            raise ValueError(f"Duplicate submission candidate: {did}")
        items[did] = item
        for alias in _aliases(item):
            if alias in aliases and aliases[alias] != did:
                raise ValueError(f"Ambiguous upstream process identity: {alias}")
            aliases[alias] = did
    rejected, dependencies = {}, {did: set() for did in items}
    for did, item in items.items():
        try:
            reason = _eligibility(root, item, flow_states)
        except (OSError, ValueError, KeyError, TypeError, SnapshotGateError) as exc:
            reason = "invalid_evidence: " + str(exc)
        if reason:
            rejected[did] = reason
        upstream = item.get("upstream_processes", [])
        if not isinstance(upstream, list):
            rejected[did] = "invalid_upstream_processes"
            continue
        for dep in upstream:
            if isinstance(dep, dict):
                ident = dep.get("demand_id") or dep.get("process_uuid") or dep.get("uuid")
                already_submitted = dep.get("state") in (20, 100)
            else:
                ident, already_submitted = dep, False
            target = aliases.get(str(ident).split("@")[0])
            if target is None:
                if not already_submitted:
                    rejected[did] = "unverified_upstream_process"
                continue
            if items[target].get("state") in (20, 100):
                continue
            dependencies[did].add(target)
    # An unaudited/missing upstream cannot be bypassed just because its downstream
    # has passed. Propagate that exclusion before calculating topology/headroom.
    changed = True
    while changed:
        changed = False
        for did, deps in dependencies.items():
            if did not in rejected and deps & rejected.keys():
                rejected[did] = "upstream_not_eligible"
                changed = True
    eligible_ids = set(items) - rejected.keys()
    indegree = {did: len(dependencies[did] & eligible_ids) for did in eligible_ids}
    children = {did: [] for did in eligible_ids}
    for did in eligible_ids:
        for parent in dependencies[did] & eligible_ids:
            children[parent].append(did)
    ready = [did for did, degree in indegree.items() if degree == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        did = heapq.heappop(ready)
        order.append(did)
        for child in sorted(children[did]):
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(ready, child)
    cycles = sorted(eligible_ids - set(order))
    rejected.update({did: "rejected_cycle" for did in cycles})
    headroom = max(0, max_in_review_watermark - in_review_count)
    return {"eligible": [items[did] for did in order], "selected": [items[did] for did in order[:headroom]],
            "headroom": headroom, "backpressure_paused": in_review_count >= max_in_review_watermark,
            "rejected_cycle": cycles, "rejected": [{"demand_id": did, "reason": reason} for did, reason in sorted(rejected.items())]}


def run_batch_submit_cycle(root: Path, candidates: list[dict], *, flow_states: dict[str, int],
                            in_review_count: int, max_in_review_watermark: int, submitter_fn,
                            check_cli_guard: bool = True) -> dict:
    """submitter_fn(candidate) -> exact platform readback {state:20, review_id}.

    The callback owns the authorized platform transport, not dataset authoring.
    An unknown result retains an intent receipt and stops this batch for readback.
    """
    root = Path(root).resolve()
    role_binding(root, "batch_submitter")
    with FileLock(root, ["batch-submit-cycle"]):
        if check_cli_guard:
            assert_batch_submit_command(root, ["dataset", "review", "submit"])
        plan = plan_batch_submission(root, candidates, flow_states=flow_states,
            in_review_count=in_review_count, max_in_review_watermark=max_in_review_watermark)
        submitted, failures = [], []
        for item in plan["selected"]:
            did = item["demand_id"]
            with FileLock(root, ["downstream-card", did]):
                # Audit/return jobs can revoke eligibility after planning.
                reason = _eligibility(root, item, flow_states)
                if reason:
                    failures.append({"demand_id": did, "reason": reason})
                    break
                if check_cli_guard:
                    for action in item.get("cli_actions", []):
                        assert_batch_submit_command(root, action)
                    assert_batch_submit_command(root, ["dataset", "review", "submit"])
                run_dir = run_directory(root, item)
                path = inside(run_dir, run_dir / "submission-receipt.json")
                intent = {"schema": "tiangong-lca-workbench.submission-receipt.v1", "demand_id": did,
                          "status": "in_progress", "previous_state": 0, "snapshot_sha256": item.get("snapshot_sha256")}
                atomic_json(path, intent)
                try:
                    receipt = submitter_fn(item)
                    if (not isinstance(receipt, dict) or receipt.get("state", receipt.get("state_code")) != 20
                            or not isinstance(receipt.get("review_id"), str) or not receipt["review_id"].strip()
                            or receipt.get("demand_id", did) != did):
                        raise ValueError("Submission did not confirm state=20 and a review_id for this card")
                    intent.update(status="submitted", state=20, review_id=receipt["review_id"], readback=receipt)
                    atomic_json(path, intent)
                    submitted.append(intent)
                except Exception as exc:
                    intent.update(status="pending_reconcile", error=str(exc))
                    atomic_json(path, intent)
                    failures.append({"demand_id": did, "reason": str(exc), "pending_reconcile": True})
                    break
        return {**plan, "submitted": submitted, "failures": failures,
                "in_review_count_after": in_review_count + len(submitted)}
