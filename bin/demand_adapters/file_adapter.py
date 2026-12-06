"""Local JSON file Demand Board adapter with fcntl locking and Feishu CSV exchange."""
from __future__ import annotations

import csv
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .base import (
    BOARD_SCHEMA,
    assert_claimable,
    assert_close_holder,
    close_fields,
    close_snapshot,
    FEISHU_COLUMNS,
    VALID_STATUSES,
    DemandAdapter,
    DemandConflictError,
    DemandNotFoundError,
    compute_lease_until,
    effective_status,
    format_utc,
    normalize_item,
    utc_now,
)


class FileDemandAdapter(DemandAdapter):
    """Store demands in a local JSON file protected by flock and atomic replaces."""

    supports_package_override = True

    def __init__(self, board_path: str | Path) -> None:
        self.board_path = Path(board_path)

    def board_identity(self) -> tuple[str, ...]:
        return ("file", str(self.board_path.resolve()))

    @contextmanager
    def _locked_board(self, write: bool = False) -> Iterator[dict[str, Any]]:
        self.board_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.board_path.parent / f".{self.board_path.name}.lock"
        with lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            try:
                if self.board_path.is_file():
                    board = json.loads(self.board_path.read_text(encoding="utf-8"))
                else:
                    board = {
                        "schema": BOARD_SCHEMA,
                        "updated_at": format_utc(),
                        "demands": [],
                    }
                yield board
                if write:
                    board["schema"] = BOARD_SCHEMA
                    board["updated_at"] = format_utc()
                    payload = json.dumps(board, ensure_ascii=False, indent=2) + "\n"
                    fd, tmp_name = tempfile.mkstemp(
                        dir=str(self.board_path.parent),
                        prefix=f".{self.board_path.name}.",
                        suffix=".tmp",
                    )
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                            tmp_file.write(payload)
                        os.replace(tmp_name, self.board_path)
                    finally:
                        if os.path.exists(tmp_name):
                            os.unlink(tmp_name)
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _find_index(self, board: dict[str, Any], demand_id: str) -> int:
        for idx, item in enumerate(board.get("demands", [])):
            if item.get("demand_id") == demand_id:
                return idx
        raise DemandNotFoundError(f"Demand not found: {demand_id}")

    def list_demands(
        self,
        *,
        status: str | None = None,
        domain: str | None = None,
        wave: str | None = None,
        bundle: str | None = None,
        flow_status: str | None = None,
        priority: str | None = None,
        assignee: str | None = None,
        include_expired: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        now = utc_now()
        with self._locked_board(write=False) as board:
            items = list(board.get("demands", []))

        results: list[dict[str, Any]] = []
        for raw in items:
            item = normalize_item(raw)
            eff_status = item["status"] if include_expired else effective_status(item, now)
            if eff_status != item["status"]:
                item = {**item, "status": "open", "expired_previous_assignee": item.get("assignee")}
            if status and item["status"] != status:
                continue
            if domain and item["domain"] != domain:
                continue
            if wave and item.get("build_wave") != wave:
                continue
            if bundle and item.get("work_bundle") != bundle:
                continue
            if flow_status and item.get("flow_status") != flow_status:
                continue
            if priority and item["priority"] != priority:
                continue
            if assignee and item.get("assignee") != assignee:
                continue
            results.append(item)
            if limit is not None and len(results) >= limit:
                break
        return results

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        with self._locked_board(write=False) as board:
            idx = self._find_index(board, demand_id)
            return normalize_item(board["demands"][idx])

    def claim_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
        force: bool = False,
    ) -> dict[str, Any]:
        if not assignee or not assignee.strip():
            raise ValueError("assignee must not be empty")
        assignee = assignee.strip()
        with self._locked_board(write=True) as board:
            idx = self._find_index(board, demand_id)
            item = normalize_item(board["demands"][idx])
            now = utc_now()
            assert_claimable(item, assignee, now, force=force)
            now_str = format_utc(now)
            item["status"] = "claimed"
            item["assignee"] = assignee
            item["claimed_at"] = now_str
            item["lease_until"] = compute_lease_until(lease_hours, now)
            item["updated_at"] = now_str
            board["demands"][idx] = item
            return dict(item)

    def heartbeat_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._locked_board(write=True) as board:
            idx = self._find_index(board, demand_id)
            item = normalize_item(board["demands"][idx])
            if item["status"] != "claimed":
                raise DemandConflictError(f"{demand_id} is '{item['status']}', not claimed")
            if item.get("assignee") != assignee:
                raise DemandConflictError(
                    f"{demand_id} is claimed by {item.get('assignee')}, not {assignee}"
                )
            item["lease_until"] = compute_lease_until(lease_hours, now)
            item["updated_at"] = format_utc(now)
            board["demands"][idx] = item
            return dict(item)

    def release_demand(
        self,
        demand_id: str,
        assignee: str | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._locked_board(write=True) as board:
            idx = self._find_index(board, demand_id)
            item = normalize_item(board["demands"][idx])
            if not force and item.get("status") not in ("claimed", "open"):
                raise DemandConflictError(
                    f"{demand_id} has status '{item.get('status')}'; pass --force to reopen a closed demand"
                )
            if not force and assignee and item.get("assignee") and item.get("assignee") != assignee:
                raise DemandConflictError(
                    f"{demand_id} is claimed by {item.get('assignee')}, not {assignee}"
                )
            item["status"] = "open"
            item["assignee"] = None
            item["claimed_at"] = None
            item["lease_until"] = None
            item["updated_at"] = format_utc(now)
            board["demands"][idx] = item
            return dict(item)

    def is_package_managed_demand(self, demand_id: str) -> bool:
        with self._locked_board(write=False) as board:
            try:
                idx = self._find_index(board, demand_id)
            except DemandNotFoundError:
                return False
            raw = board["demands"][idx]
            return bool(raw.get("package_id") or raw.get("central_package_id"))

    def close_demand(
        self,
        demand_id: str,
        status: str,
        *,
        assignee: str | None = None,
        reason_code: str | None = None,
        outcome_summary: str = "",
        result_ref: str | None = None,
        review_id: str | None = None,
        expected: dict[str, Any] | None = None,
        closed_at: str | None = None,
        allow_package_override: bool = False,
    ) -> dict[str, Any]:
        updates = close_fields(
            status, closed_at=closed_at or format_utc(), assignee=assignee,
            reason_code=reason_code, outcome_summary=outcome_summary,
            result_ref=result_ref, review_id=review_id,
        )
        with self._locked_board(write=True) as board:
            idx = self._find_index(board, demand_id)
            raw = board["demands"][idx]
            item = normalize_item(raw)
            is_pkg = bool(allow_package_override or raw.get("package_id") or raw.get("central_package_id"))
            assert_close_holder(
                item, assignee, status=status, result_ref=result_ref, allow_unassigned_package_member=is_pkg
            )
            if expected is not None and close_snapshot(item) != expected:
                raise DemandConflictError(f"{demand_id} changed before close")
            board["demands"][idx].update(updates)
            return {**item, **updates}

    def upsert_demands(self, items: list[dict[str, Any]], *, merge: bool = True) -> dict[str, int]:
        with self._locked_board(write=True) as board:
            existing = {
                item["demand_id"]: idx
                for idx, item in enumerate(board.get("demands", []))
                if item.get("demand_id")
            }
            if not merge:
                board["demands"] = []
                existing = {}
            inserted = 0
            updated = 0
            for raw in items:
                norm = normalize_item(raw)
                if norm["status"] not in VALID_STATUSES:
                    raise ValueError(f"Invalid status '{norm['status']}' on {norm['demand_id']}")
                if norm["demand_id"] in existing:
                    board["demands"][existing[norm["demand_id"]]] = norm
                    updated += 1
                else:
                    existing[norm["demand_id"]] = len(board["demands"])
                    board["demands"].append(norm)
                    inserted += 1
            return {"inserted": inserted, "updated": updated, "total": len(board["demands"])}

    def export_feishu_csv(self, output_path: str | Path) -> int:
        items = self.list_demands(include_expired=True)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        headers = [zh for _, zh in FEISHU_COLUMNS]
        with out.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            for item in items:
                row = []
                for key, _ in FEISHU_COLUMNS:
                    val = item.get(key)
                    if key == "source_hints":
                        row.append("; ".join(val or []))
                    elif val is None:
                        row.append("")
                    else:
                        row.append(str(val))
                writer.writerow(row)
        return len(items)

    def import_feishu_csv(self, csv_path: str | Path, *, merge: bool = True) -> dict[str, int]:
        src = Path(csv_path)
        zh_to_key = {zh: key for key, zh in FEISHU_COLUMNS}
        zh_to_key["交付形态"] = "deliverable_type"
        key_set = {key for key, _ in FEISHU_COLUMNS}
        parsed_items: list[dict[str, Any]] = []
        with src.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for raw_row in reader:
                mapped: dict[str, Any] = {}
                for col, val in raw_row.items():
                    if not col:
                        continue
                    key = zh_to_key.get(col.strip()) or (col.strip() if col.strip() in key_set else None)
                    if key:
                        mapped[key] = val.strip() if isinstance(val, str) else val
                if mapped.get("demand_id"):
                    parsed_items.append(normalize_item(mapped))
        return self.upsert_demands(parsed_items, merge=merge)
