"""Resume a local close and a board update from the same recorded attempt."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from demand_adapters.base import (
    OUTCOME_SCHEMA,
    DemandConfigError,
    DemandConflictError,
    DemandEffectUnknownError,
    DemandError,
    assert_close_holder,
    close_fields,
    close_snapshot,
    parse_utc,
    utc_now,
)
from execution_lease import FileLock, atomic_json


def _build_telemetry(
    item: dict[str, Any],
    closed_at: str,
    args: argparse.Namespace,
    *,
    local_demand: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect optional timing and pilot efficiency telemetry for close outcomes."""
    telemetry: dict[str, Any] = {}
    claimed_raw = item.get("claimed_at")
    if not (isinstance(claimed_raw, str) and claimed_raw.strip()) and isinstance(local_demand, dict):
        claimed_raw = local_demand.get("claimed_at")
    try:
        claimed_dt = parse_utc(claimed_raw if isinstance(claimed_raw, str) else None)
        closed_dt = parse_utc(closed_at)
    except (TypeError, ValueError):
        claimed_dt = None
        closed_dt = None
        if isinstance(local_demand, dict) and local_demand.get("claimed_at"):
            claimed_raw = local_demand.get("claimed_at")
            try:
                claimed_dt = parse_utc(claimed_raw if isinstance(claimed_raw, str) else None)
                closed_dt = parse_utc(closed_at)
            except (TypeError, ValueError):
                claimed_dt = None
                closed_dt = None
    if claimed_dt is not None and closed_dt is not None and closed_dt >= claimed_dt:
        telemetry["wall_minutes"] = round((closed_dt - claimed_dt).total_seconds() / 60.0, 2)
        telemetry["claimed_at"] = claimed_raw

    if getattr(args, "human_minutes", None) is not None:
        telemetry["human_minutes"] = float(args.human_minutes)
    if getattr(args, "human_interventions", None) is not None:
        telemetry["human_interventions"] = int(args.human_interventions)
    if getattr(args, "review_rounds", None) is not None:
        telemetry["review_rounds"] = int(args.review_rounds)
    first_pass = getattr(args, "first_pass", None)
    if first_pass is not None:
        telemetry["first_pass"] = (
            first_pass if isinstance(first_pass, bool) else str(first_pass).strip().lower() == "true"
        )
    host_profile = getattr(args, "host_profile", None)
    if isinstance(host_profile, str) and host_profile.strip():
        telemetry["host_profile"] = host_profile.strip()
    blocker_category = getattr(args, "blocker_category", None)
    if isinstance(blocker_category, str) and blocker_category.strip():
        telemetry["blocker_category"] = blocker_category.strip()
    return telemetry


def _rollback_fresh_close(
    *,
    created_receipt: bool,
    receipt: Path,
    moved_run: bool,
    run: Path,
    dest: Path,
    created_dest_dir: bool,
    created_attempt: bool,
    attempt_path: Path,
) -> None:
    if created_receipt and receipt.exists():
        receipt.unlink(missing_ok=True)
        if receipt.parent.is_dir() and not any(receipt.parent.iterdir()):
            receipt.parent.rmdir()
    if moved_run and dest.is_dir() and not run.exists():
        dest.rename(run)
    elif created_dest_dir and dest.is_dir() and not any(dest.iterdir()):
        dest.rmdir()
    if created_attempt and attempt_path.exists():
        attempt_path.unlink(missing_ok=True)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def demand_path(root, path):
    from workspace_files import safe_path

    root = Path(root)
    path = Path(path)
    if not path.is_absolute():
        path = root / path
    resolved = safe_path(root, path, must_exist=False)
    canonical_root = root.resolve()
    if path.is_relative_to(root):
        expected = canonical_root / path.relative_to(root)
    elif path.is_relative_to(canonical_root):
        expected = path
    else:
        relative = resolved.relative_to(canonical_root)
        alias = path.parents[len(relative.parts) - 1] if relative.parts else path
        expected = canonical_root / path.relative_to(alias) if alias.resolve() == canonical_root else None
    if expected != resolved:
        raise DemandConflictError(f"Unsafe demand path: {path}")
    return resolved


def validate_demand_id(demand_id):
    if not isinstance(demand_id, str) or demand_id in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", demand_id):
        raise ValueError("Demand ID must be a single safe path component")


def verify_local_card(root, path, demand_id):
    demand_path(root, path)
    if path.exists() and not path.is_dir():
        raise DemandConflictError(f"Expected a demand directory at {path}")
    for name in ("demand.json", "OUTCOME.json"):
        marker = demand_path(root, path / name)
        if marker.exists() and json.loads(marker.read_text())["demand_id"] != demand_id:
            raise DemandConflictError(f"Demand ID differs in {marker}")


def close_and_archive(adapter, root, args, *, assignee, package_override: dict[str, Any] | None = None):
    demand_id = args.demand_id
    validate_demand_id(demand_id)
    journal = demand_path(root, root / "workspace/.demand-close")
    request = {
        "status": args.status,
        "assignee": assignee,
        "reason_code": args.reason_code,
        "outcome_summary": args.summary,
        "result_ref": args.result_ref,
        "review_id": args.review_id,
    }
    bucket = None
    if not args.no_archive:
        if args.status in ("submitted", "published"):
            bucket = "completed"
        elif args.status == "draft_for_review":
            bucket = "draft-saved"
        elif args.status == "abandoned" or (args.status == "blocked" and args.archive_blocked):
            bucket = "abandoned"

    with FileLock(root, ["demand-close", demand_id], directory=demand_path(root, journal / "locks")):
        item = adapter.get_demand(demand_id)
        if item["demand_id"] != demand_id:
            raise DemandConflictError("Board returned a different demand ID")
        import ledger
        unit_row = ledger.get_unit(root, demand_id) if ledger.db_path(root).is_file() else None
        pkg_member = package_override is not None or bool(unit_row and unit_row.get("task_id"))
        if not pkg_member:
            marker = root / "workspace/runs" / demand_id / "demand.json"
            if marker.is_file():
                try:
                    d_doc = json.loads(marker.read_text(encoding="utf-8"))
                    if isinstance(d_doc, dict) and (d_doc.get("package_id") or d_doc.get("central_package_id")):
                        pkg_member = True
                except (OSError, ValueError):
                    pass
        assert_close_holder(item, assignee, allow_unassigned_package_member=pkg_member)
        board = fingerprint(adapter.board_identity())
        supplied_id = args.receipt_id
        basis = ["source-receipt", supplied_id] if supplied_id else ["facts", request, bucket]
        key = fingerprint([demand_id, basis])
        card_journal = demand_path(root, journal / board / demand_id)
        attempt_path = demand_path(root, card_journal / f"{key}.json")
        run = root / "workspace/runs" / demand_id
        archives = [root / "workspace/archive" / name / demand_id for name in ("draft-saved", "completed", "abandoned")]
        dest = root / "workspace/archive" / bucket / demand_id if bucket else run
        for path in [run, *archives]:
            verify_local_card(root, path, demand_id)

        created_attempt = False
        if attempt_path.exists():
            attempt = json.loads(attempt_path.read_text())
            if attempt["request"] != request or attempt["bucket"] != bucket:
                raise DemandConflictError(f"Close receipt {key} is already bound to different facts")
            if attempt["outcome"].get("board_confirmed"):
                return item, attempt["outcome"]
        else:
            assert_close_holder(
                item, assignee, status=args.status, result_ref=args.result_ref,
                allow_unassigned_package_member=pkg_member,
            )
            for pending in card_journal.glob("*.json"):
                if not json.loads(demand_path(root, pending).read_text())["outcome"].get("board_confirmed"):
                    raise DemandConflictError(f"Resolve the original close attempt first: {pending.stem}")
            if bucket and run.exists() and dest.exists():
                dest = demand_path(root, dest / "runs" / key)
            elif not run.exists() and not dest.exists():
                dest = next((path for path in archives if path.is_dir()), dest)
            closed_at = utc_now().isoformat(timespec="microseconds").replace("+00:00", "Z")
            values = close_fields(closed_at=closed_at, **request)
            archived_to = str(dest.relative_to(root)) if dest != run else None
            outcome = {
                "schema": OUTCOME_SCHEMA,
                "receipt_id": key,
                "source_receipt_id": args.receipt_id,
                "board_confirmed": False,
                "demand_id": demand_id,
                "status": args.status,
                "assignee": values.get("assignee", item.get("assignee")),
                "closed_at": closed_at,
                "reason_code": values.get("reason_code", item.get("reason_code")),
                "summary": args.summary,
                "result_ref": values.get("result_ref", item.get("result_ref")),
                "review_id": values.get("review_id", item.get("review_id")),
                "archived_to": archived_to,
                "delivery_dir": str(dest.relative_to(root)),
            }
            local_demand: dict[str, Any] | None = None
            for cand_dir in (run, dest, *archives):
                marker = cand_dir / "demand.json"
                if marker.is_file():
                    try:
                        parsed_local = json.loads(marker.read_text(encoding="utf-8"))
                        if isinstance(parsed_local, dict):
                            local_demand = parsed_local
                            break
                    except (OSError, ValueError):
                        pass
            telemetry = _build_telemetry(item, closed_at, args, local_demand=local_demand)
            if telemetry:
                outcome["telemetry"] = telemetry
            if package_override is not None:
                outcome["package_override"] = package_override
            attempt = {"request": request, "bucket": bucket, "before": close_snapshot(item),
                       "patch": values, "outcome": outcome}
            atomic_json(attempt_path, attempt)
            created_attempt = True

        outcome = attempt["outcome"]
        dest = demand_path(root, root / outcome["delivery_dir"])
        if dest != run and not any(dest in (archive, archive / "runs" / key) for archive in archives):
            raise DemandConflictError("Recorded close destination differs from the card archive")
        verify_local_card(root, dest, demand_id)
        moved_run = False
        created_dest_dir = False
        if bucket and run.is_dir() and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            run.rename(dest)
            moved_run = True
        if not dest.exists():
            dest.mkdir(parents=True, exist_ok=True)
            created_dest_dir = True
        receipt = demand_path(root, dest / ".outcomes" / f"{key}.json")
        created_receipt = False
        if not receipt.exists():
            atomic_json(receipt, outcome)
            created_receipt = True

        if all(item.get(k) == v for k, v in attempt["patch"].items()):
            confirmed = item
        else:
            rollback_args = {
                "created_receipt": created_receipt,
                "receipt": receipt,
                "moved_run": moved_run,
                "run": run,
                "dest": dest,
                "created_dest_dir": created_dest_dir,
                "created_attempt": created_attempt,
                "attempt_path": attempt_path,
            }
            try:
                if close_snapshot(item) != attempt["before"]:
                    raise DemandConflictError(f"Board changed during close attempt {key}; inspect its original readback")
                close_kwargs = dict(request)
                if (package_override is not None or pkg_member) and getattr(adapter, "supports_package_override", False) is True:
                    close_kwargs["allow_package_override"] = True
                adapter.close_demand(
                    demand_id, expected=attempt["before"], closed_at=outcome["closed_at"],
                    **close_kwargs
                )
                confirmed = adapter.get_demand(demand_id)
                if any(confirmed.get(k) != v for k, v in attempt["patch"].items()):
                    raise DemandEffectUnknownError(f"Close attempt {key} has no matching board readback")
            except (DemandConflictError, DemandConfigError, ValueError):
                _rollback_fresh_close(**rollback_args)
                raise
            except DemandError as exc:
                if not isinstance(exc, DemandEffectUnknownError):
                    _rollback_fresh_close(**rollback_args)
                raise

        outcome["board_confirmed"] = True
        atomic_json(receipt, outcome)
        first_outcome = demand_path(root, dest / "OUTCOME.json")
        if not first_outcome.exists():
            atomic_json(first_outcome, outcome)
        if args.status == "abandoned":
            why = demand_path(root, dest / "WHY.md")
            if not why.exists():
                why.write_text(
                    f"# Abandoned: {demand_id}\n\n"
                    f"- **Reason code**: `{outcome['reason_code'] or 'abandoned:unspecified'}`\n"
                    f"- **Closed at**: `{outcome['closed_at']}`\n"
                    f"- **Summary**: {args.summary}\n",
                    encoding="utf-8",
                )
        atomic_json(attempt_path, attempt)
        return confirmed, outcome
