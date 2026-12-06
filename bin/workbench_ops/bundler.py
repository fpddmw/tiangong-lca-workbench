"""Local bundles only: the board continues to store exclusively atomic demands.

    All contenders acquire member IDs in the same order. The board adapter must
    provide atomic per-card claims; FileLock only coordinates this machine.
    No caller may execute a bundle until every claim has succeeded.
"""
import hashlib
import math
from pathlib import Path

from demand_adapters.base import DemandAdapter, DemandError, DemandConflictError, parse_utc, utc_now
from execution_lease import ExecutionBusy, FileLock, atomic_json
from workbench_safety.write_journal import has_pending_reconcile
from ._common import inside, read_json, run_directory, safe_name
from .sharding import coupling_key


class BundleClaimConflict(DemandConflictError):
    def __init__(self, message, *, rolled_back_ids=(), failure=None, rollback_errors=None):
        super().__init__(message)
        self.rolled_back_ids = list(rolled_back_ids)
        self.failure = failure or {}
        self.rollback_errors = rollback_errors or {}

    def as_dict(self):
        return {"error": str(self), "rolled_back_ids": self.rolled_back_ids,
                "failure": self.failure, "rollback_errors": self.rollback_errors}


def _bundle_home(root, bundle_id):
    return inside(Path(root).resolve(), Path("workspace/bundles") / safe_name(bundle_id))


def _bundle_id(key):
    return "bundle-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def group_coupled_demands(items: list[dict]) -> list[dict]:
    grouped, seen = {}, set()
    for item in items:
        did = safe_name(item["demand_id"])
        if did in seen:
            raise ValueError(f"Duplicate demand_id: {did}")
        seen.add(did)
        grouped.setdefault(coupling_key(item), []).append(item)
    result = []
    for key, members in sorted(grouped.items()):
        members = sorted(members, key=lambda item: item["demand_id"])
        result.append({"bundle_id": _bundle_id(key), "coupling_key": key,
                       "member_ids": [item["demand_id"] for item in members], "items": members})
    return result


def _assert_claimable(item, assignee):
    did, status = item["demand_id"], item.get("status", "open")
    if status not in ("open", "claimed"):
        raise DemandConflictError(f"{did} is {status}; closed/blocked members cannot be bundled")
    try:
        lease = parse_utc(item.get("lease_until"))
    except ValueError as exc:
        raise DemandConflictError(f"{did} has an invalid lease; inspect it before claiming") from exc
    if (lease is not None and lease > utc_now()) or (status == "claimed" and lease is None):
        raise DemandConflictError(f"{did} has an active lease held by {item.get('assignee')}")


def claim_local_bundle(root: Path, adapter: DemandAdapter, member_ids: list[str], *, assignee: str,
                       lease_hours: float = 24.0, bundle_id: str | None = None,
                       decision_sheet: dict | None = None) -> dict:
    ids = sorted(set(safe_name(did) for did in member_ids))
    if not ids or len(ids) != len(member_ids) or not isinstance(assignee, str) or not assignee.strip():
        raise ValueError("Bundle requires distinct member_ids and a non-empty assignee")
    if isinstance(lease_hours, bool) or not math.isfinite(lease_hours) or lease_hours <= 0:
        raise ValueError("lease_hours must be positive and finite")
    if decision_sheet is not None and not isinstance(decision_sheet, dict):
        raise ValueError("Shared decision sheet must be a JSON object")
    try:
        with FileLock(root, ["local-bundle-claims"]):
            items = [adapter.get_demand(did) for did in ids]
            for did, item in zip(ids, items):
                if item.get("demand_id") != did:
                    raise DemandConflictError("Bundle preflight returned the wrong demand identity")
                _assert_claimable(item, assignee)
            bid = bundle_id or _bundle_id("\n".join(ids))
            home = _bundle_home(root, bid)
            path = home / "bundle.json"
            if path.exists() and read_json(path).get("status") not in ("released", "rolled_back"):
                raise DemandConflictError("Existing local bundle requires release or reconciliation")
            manifest = {"schema": "tiangong-lca-workbench.local-bundle.v1", "bundle_id": bid,
                        "member_ids": ids, "assignee": assignee, "lease_hours": lease_hours,
                        "status": "claiming", "claimed_ids": [], "items": []}
            atomic_json(path, manifest)
            claimed, current = [], None
            try:
                for did in ids:
                    current = did
                    receipt = adapter.claim_demand(did, assignee, lease_hours=lease_hours)
                    if receipt.get("demand_id") != did or receipt.get("assignee") != assignee or receipt.get("status") != "claimed":
                        raise DemandConflictError(f"{did} claim readback has another holder or status")
                    claimed.append(did)
                    manifest["items"].append(receipt)
                    manifest["claimed_ids"] = list(claimed)
                    atomic_json(path, manifest)
                if decision_sheet is not None:
                    atomic_json(home / "shared-decision-sheet.json", decision_sheet)
                manifest["status"] = "claimed"
                atomic_json(path, manifest)
                return manifest
            except Exception as exc:
                # A failed response can still have claimed the current card. Inspect
                # that one too, but never release another worker's lease.
                rollback_errors, rolled_back = {}, []
                if current not in claimed:
                    try:
                        item = adapter.get_demand(current)
                        if item.get("status") == "claimed" and item.get("assignee") == assignee:
                            claimed.append(current)
                    except DemandError as read_error:
                        rollback_errors[current] = str(read_error)
                for did in reversed(claimed):
                    try:
                        receipt = adapter.release_demand(did, assignee=assignee)
                        if receipt.get("status") != "open":
                            raise DemandConflictError("Rollback did not confirm open status")
                        rolled_back.append(did)
                    except Exception as release_error:
                        rollback_errors[did] = str(release_error)
                conflict = BundleClaimConflict("Bundle claim failed; successful claims were rolled back",
                    rolled_back_ids=sorted(rolled_back), failure={"demand_id": current, "detail": str(exc)},
                    rollback_errors=rollback_errors)
                manifest.update(status="rollback_pending" if rollback_errors else "rolled_back", **conflict.as_dict())
                atomic_json(path, manifest)
                raise conflict from exc
    except BundleClaimConflict:
        raise
    except (DemandError, ExecutionBusy) as exc:
        raise BundleClaimConflict(str(exc), failure={"detail": str(exc)}) from exc


def release_local_bundle(root: Path, adapter: DemandAdapter, bundle_id: str, *, assignee: str | None = None) -> dict:
    with FileLock(root, ["local-bundle-claims"]):
        path = _bundle_home(root, bundle_id) / "bundle.json"
        manifest = read_json(path)
        owner = assignee or manifest["assignee"]
        if owner != manifest["assignee"]:
            raise BundleClaimConflict("Only the bundle's recorded holder may release it")
        errors, released = {}, []
        for did in manifest["member_ids"]:
            try:
                if has_pending_reconcile(run_directory(root, {"demand_id": did})):
                    raise DemandConflictError("Pending write reconciliation forbids release")
                item = adapter.get_demand(did)
                if item.get("status") == "claimed":
                    receipt = adapter.release_demand(did, assignee=owner)
                    if receipt.get("status") != "open":
                        raise DemandConflictError("Release did not confirm open status")
                    released.append(did)
            except Exception as exc:
                errors[did] = str(exc)
        manifest.update(status="release_pending" if errors else "released", released_ids=released, release_errors=errors)
        atomic_json(path, manifest)
        return manifest


def save_shared_decision_sheet(root: Path, bundle_id: str, sheet: dict) -> Path:
    if not isinstance(sheet, dict):
        raise ValueError("Shared decision sheet must be a JSON object")
    with FileLock(root, ["local-bundle-claims"]):
        path = _bundle_home(root, bundle_id) / "shared-decision-sheet.json"
        atomic_json(path, sheet)
        return path


def load_shared_decision_sheet(root: Path, bundle_id: str) -> dict:
    sheet = read_json(_bundle_home(root, bundle_id) / "shared-decision-sheet.json")
    if not isinstance(sheet, dict):
        raise ValueError("Shared decision sheet must be a JSON object")
    return sheet
