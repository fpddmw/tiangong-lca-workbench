"""Three-table Workbench transport with separate central and worker fields."""

from __future__ import annotations

import json
import os
from pathlib import Path

from env_run import load_runtime_config, read_env, runtime_config_path
from .base import DemandConfigError, DemandConflictError, DemandEffectUnknownError, DemandError, DemandNotFoundError
from .feishu_bitable import FeishuBitableAdapter, _unwrap_cell
from .file_adapter import FileDemandAdapter


WORKER_COLUMNS = {
    ("packages", "claim"): "claim_json",
    ("packages", "delivery"): "delivery_json",
    ("packages", "handoff"): "handoff_json",
    ("demands", "member"): "member_json",
    ("reviews", "request"): "request_json",
}
ID_COLUMNS = {"packages": "package_id", "demands": "需求ID", "reviews": "review_id"}
CENTRAL_COLUMNS = {"packages": "assignment_json", "demands": "coordination_json", "reviews": "decision_json"}


def unique(rows, key, identity):
    matches = [row for row in rows if row.get(key) == identity]
    if len(matches) > 1:
        raise DemandConflictError(f"Duplicate board identity: {identity}")
    return matches[0] if matches else None


def need(rows, table, identity):
    found = unique(rows, ID_COLUMNS[table], identity)
    if found is None:
        raise DemandNotFoundError(f"No {table} row for {identity}")
    return found


def object_cell(fields, column):
    raw = _unwrap_cell(fields.get(column))
    if raw in ("", None):
        return None
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, dict):
        raise DemandConfigError(f"{column} must contain one JSON object")
    return value


class FilePackageBoard:
    """Read central records from the separately provisioned central file."""

    def __init__(self, config, root, adapter):
        path = root / config["central_file"]
        self.path = path.resolve()
        self.id = config["board_id"]
        self.adapter = adapter
        self.source = ("file", str(self.path))
        if self.path == adapter.board_path.resolve():
            raise DemandConfigError("The central file and worker board must be separate")

    def rows(self, table):
        data = json.loads(self.path.read_bytes())
        if data.get("board_id") != self.id or not isinstance(data.get(table), list):
            raise DemandConfigError(f"Central file board identity or {table} table differs")
        return data[table]

    def observed(self, table, identity, operation):
        with self.adapter._locked_board() as data:
            return data.get("package_worker_fields", {}).get(table, {}).get(identity, {}).get(operation)

    def publish(self, table, identity, operation, event):
        if (table, operation) not in WORKER_COLUMNS:
            raise DemandConfigError("Only worker fields can be written from the workbench")
        with self.adapter._locked_board(write=True) as data:
            cards = data.setdefault("package_worker_fields", {}).setdefault(table, {})
            fields = cards.setdefault(identity, {})
            check_worker_revision(fields.get(operation), event, operation)
            fields[operation] = event


class FeishuPackageBoard:
    """Read logistics and the central columns designated by the Base owner."""

    def __init__(self, config, adapter):
        self.authority = config.get("central_authority")
        if self.authority not in ("protected-fields", "central-copy"):
            raise DemandConfigError("Select protected Feishu fields or central recording with a read-only worker")
        self.id = config["board_id"]
        self.adapter = adapter
        self.tables = config["tables"]
        if set(self.tables) != set(ID_COLUMNS) or len(set(self.tables.values())) != len(ID_COLUMNS):
            raise DemandConfigError("Configure three distinct Feishu table IDs")
        if self.tables["demands"] != self.adapter.table_id:
            raise DemandConfigError("The package Demands table must match the demand adapter")
        self.source = (*adapter.board_identity(), self.tables["packages"], self.tables["reviews"])

    def _records(self, table):
        key = ID_COLUMNS[table]
        records = []
        for row_id, fields in self.adapter.raw_records(self.tables[table]):
            identity = _unwrap_cell(fields.get(key))
            if not identity:
                continue
            records.append({key: str(identity), "record_id": row_id, "fields": fields,
                            "central": object_cell(fields, CENTRAL_COLUMNS[table])})
        return records

    def rows(self, table):
        return self._records(table)

    def observed(self, table, identity, operation):
        match = unique(self._records(table), ID_COLUMNS[table], identity)
        return object_cell(match["fields"], WORKER_COLUMNS[table, operation]) if match else None

    def publish(self, table, identity, operation, event):
        column = WORKER_COLUMNS[table, operation]
        if self.authority == "central-copy":
            raise DemandConfigError(f"Central recording required for {table}/{identity} field {column}, receipt {event['receipt_id']}")
        match = unique(self._records(table), ID_COLUMNS[table], identity)
        value = json.dumps(event, ensure_ascii=False, sort_keys=True)
        if match is not None:
            check_worker_revision(object_cell(match["fields"], column), event, operation)
            if not match["record_id"]:
                raise DemandConflictError("Board row is missing its original physical record ID")
            self.adapter.patch_fields(self.tables[table], match["record_id"], {column: value})
        elif table == "reviews" and operation == "request":
            self.adapter.create_fields(
                self.tables[table], {ID_COLUMNS[table]: identity, column: value}, event["client_token"]
            )
        else:
            raise DemandNotFoundError(f"No centrally registered {table} row for {identity}")


def open_package_board(root: Path, adapter=None):
    runtime, _ = load_runtime_config(root)
    config = runtime.get("central_board")
    if not isinstance(config, dict) or not config.get("board_id") or not config.get("central_principals"):
        raise DemandConfigError("Configure the stable board ID and trusted central principals in the local runtime")
    if adapter is None:
        from . import create_adapter
        values = read_env(root / ".env") if (root / ".env").is_file() else {}
        backend = os.environ.get("DEMAND_ADAPTER") or values.get("DEMAND_ADAPTER") or runtime.get("demand_adapter") or "file"
        if backend == "feishu":
            env_names = {"app_id": "FEISHU_APP_ID", "app_secret": "FEISHU_APP_SECRET",
                         "app_token": "FEISHU_BITABLE_APP_TOKEN", "table_id": "FEISHU_BITABLE_TABLE_ID",
                         "transport": "FEISHU_TRANSPORT", "lark_cli_bin": "LARK_CLI_BIN",
                         "lark_cli_as": "FEISHU_LARK_CLI_AS"}
            adapter = FeishuBitableAdapter(**{key: os.environ.get(name) or values.get(name) for key, name in env_names.items()})
        else:
            scoped = os.environ.get("DEMAND_BOARD_PATH") or values.get("DEMAND_BOARD_PATH")
            adapter = create_adapter(backend, root=root, board_path=scoped)
    if isinstance(adapter, FileDemandAdapter) and config.get("central_file"):
        return FilePackageBoard(config, root, adapter), config
    if isinstance(adapter, FeishuBitableAdapter):
        return FeishuPackageBoard(config, adapter), config
    raise DemandConfigError("The selected demand backend does not have a configured central source")


def check_worker_revision(observed, event, operation):
    if observed is None or observed == event:
        return
    previous = observed.get("assignment_revision", 0)
    revision = event.get("assignment_revision", 0)
    if (observed.get("package_id") != event.get("package_id") or previous > revision
            or operation == "request" or (previous == revision and operation in ("claim", "handoff"))):
        raise DemandConflictError("Worker field already holds a different original or newer assignment")


def publish_worker(board, table, identity, operation, event):
    """Reconcile an interrupted worker write through the exact row and receipt."""
    try:
        if board.observed(table, identity, operation) != event:
            board.publish(table, identity, operation, event)
        if board.observed(table, identity, operation) != event:
            raise DemandEffectUnknownError("Worker receipt has no matching board readback")
    except (DemandConfigError, DemandConflictError, DemandNotFoundError):
        raise
    except (DemandError, OSError) as exc:
        raise DemandEffectUnknownError(f"{table}/{identity} {operation} receipt {event['receipt_id']}: {exc}") from exc


def guard_legacy_demand(root, adapter, demand_id):
    if not runtime_config_path(root).is_file():
        return
    runtime, _ = load_runtime_config(root)
    if not runtime.get("central_board"):
        return
    board, _ = open_package_board(root, adapter)
    row = unique(board.rows("demands"), ID_COLUMNS["demands"], demand_id)
    if row and row.get("central") is not None:
        raise DemandConflictError("This demand belongs to the central Packages workflow. Use its original package.")
