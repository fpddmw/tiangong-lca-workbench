"""Idempotent platform 20 -> 0 feedback intake and board requeue."""
from pathlib import Path
import unicodedata

from execution_lease import FileLock, atomic_json
from ._common import inside, read_json, requeue_demand, run_directory


def _sanitize(value, depth=0):
    if depth > 8:
        return "[truncated]"
    if isinstance(value, str):
        return "".join(c for c in value if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))[:16000]
    if isinstance(value, list):
        return [_sanitize(v, depth + 1) for v in value[:100]]
    if isinstance(value, dict):
        return {str(_sanitize(str(k)))[:200]: _sanitize(v, depth + 1) for k, v in list(value.items())[:100]}
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return _sanitize(str(value), depth + 1)


def run_return_sync_cycle(root: Path, adapter, records: list[dict], *, state_path: Path | None = None,
                           requeue_fn=None) -> dict:
    root = Path(root).resolve()
    path = inside(root, state_path or Path(".control/return_sync_ledger.json"))
    results = []
    with FileLock(root, ["return-sync", str(path)]):
        ledger = read_json(path) if path.exists() else {"schema": "tiangong-lca-workbench.return-sync.v1", "returns": {}}
        if not isinstance(ledger, dict) or not isinstance(ledger.get("returns"), dict):
            raise ValueError("Invalid return-sync ledger; restore it before replay")
        for record in records:
            did = record.get("demand_id")
            rid = record.get("return_id") or (f"{record.get('review_id')}:{did}" if record.get("review_id") else None)
            if (record.get("previous_state") != 20 or record.get("current_state") != 0 or
                    isinstance(record.get("current_state"), bool) or not did or not isinstance(rid, str) or not rid.strip()):
                results.append({"demand_id": did, "decision": "skipped_invalid_transition"})
                continue
            previous = ledger["returns"].get(rid)
            if previous and previous.get("demand_id") != did:
                results.append({"demand_id": did, "return_id": rid, "decision": "rejected_identity_conflict"})
                continue
            if previous and previous.get("status") == "completed":
                results.append({"demand_id": did, "return_id": rid, "decision": "skipped_duplicate"})
                continue
            with FileLock(root, ["downstream-card", did]):
                run_dir = run_directory(root, record)
                feedback_path = inside(run_dir, run_dir / "return-feedback.json")
                feedback = {"return_id": _sanitize(rid), "review_id": _sanitize(record.get("review_id")),
                            "demand_id": did, "previous_state": 20, "current_state": 0,
                            "comments": _sanitize(record.get("comments", ""))}
                # Freeze the original event before remote action. Retries use the
                # same feedback, even if the platform later edits its comment.
                entry = previous or {"demand_id": did, "status": "pending", "feedback": feedback}
                ledger["returns"][rid] = entry
                atomic_json(path, ledger)
                feedback = entry["feedback"]
                history = read_json(feedback_path).get("returns", []) if feedback_path.exists() else []
                if not any(f.get("return_id") == feedback["return_id"] for f in history):
                    history.append(feedback)
                atomic_json(feedback_path, {**feedback, "returns": history})
                # A platform return also revokes any stale audit qualification.
                audit_path = inside(run_dir, run_dir / "audit-report.json")
                if audit_path.exists():
                    report = read_json(audit_path)
                    report.update(submit_eligible=False, audit_failed=True, return_id=feedback["return_id"])
                    atomic_json(audit_path, report)
                try:
                    # Recovery after a lost release response: an already-open
                    # board and persisted feedback confirm the desired effect.
                    item = adapter.get_demand(did) if previous else None
                    if item is None or item.get("status") != "open":
                        requeue_demand(adapter, did, feedback, requeue_fn)
                    entry.update(status="completed", feedback_path=str(feedback_path.relative_to(root)))
                    entry.pop("error", None)
                    atomic_json(path, ledger)
                    results.append({"demand_id": did, "return_id": rid, "decision": "requeued_open",
                                    "feedback_path": str(feedback_path.relative_to(root))})
                except Exception as exc:
                    entry["error"] = str(exc)
                    atomic_json(path, ledger)
                    results.append({"demand_id": did, "return_id": rid, "decision": "requeue_failed", "error": str(exc)})
    return {"items": results, "requeued": sum(r["decision"] == "requeued_open" for r in results),
            "skipped_duplicate": sum(r["decision"] == "skipped_duplicate" for r in results)}
