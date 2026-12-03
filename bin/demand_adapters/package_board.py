"""Three-table Workbench transport with separate central and worker fields."""

from __future__ import annotations

import json
import math
import os
import socket
from urllib.parse import urlencode, urlsplit
from pathlib import Path

from env_run import load_runtime_config, read_env, runtime_config_path
from .base import (FEISHU_COLUMNS, DemandConfigError, DemandConflictError, DemandEffectUnknownError, DemandError,
                   DemandNotFoundError, normalize_item, parse_utc, utc_now)
from .feishu_bitable import FeishuBitableAdapter, _unwrap_cell
from .file_adapter import FileDemandAdapter
from .package_fields import (assignment_input, coordination_input, decision_input, encode_columns,
                             json_cell, link_cell, number_cell, text_cell, worker_columns)


WORKER_COLUMNS = {
    ("packages", "claim"): "claim_json",
    ("packages", "delivery"): "delivery_json",
    ("packages", "stage_delivery"): "stage_delivery_json",
    ("packages", "heartbeat"): "heartbeat_json",
    ("packages", "plan_doc"): "plan_doc_json",
    ("packages", "handoff"): "handoff_json",
    ("demands", "member"): "member_json",
    ("reviews", "request"): "request_json",
}
ID_COLUMNS = {"packages": "package_id", "demands": "需求ID", "reviews": "review_id"}
CENTRAL_COLUMNS = {"packages": "assignment_json", "demands": "coordination_json", "reviews": "decision_json"}
RECORD_FILTER_BATCH = 10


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


def _claim_object(fields, column):
    try:
        return object_cell(fields, column) or {}
    except (AttributeError, ValueError, RecursionError, DemandConfigError):
        return {}


class FilePackageBoard:
    """Read central records from the separately provisioned central file."""

    def __init__(self, config, root, adapter):
        path = root / config["central_file"]
        self.path = path.resolve()
        if self.path == adapter.board_path.resolve():
            raise DemandConfigError("The central file and worker board must be separate")
        self.id = config["board_id"]
        self.adapter = adapter
        self.source = ("file", str(self.path))
        # All checkouts of this board arbitrate through the same locked file.
        self.claims = FileDemandAdapter(self.path.with_suffix(self.path.suffix + ".claims"))

    def claim_snapshot(self):
        if not self.claims.board_path.exists():
            return {}
        with self.claims._locked_board() as data:
            return data.get("owners", {})

    def has_reservation(self, key):
        return key in self.claim_snapshot()

    def reservation(self, key, intent=None, *, anchor=None, snapshot=None):
        if intent is None:
            return (self.claim_snapshot() if snapshot is None else snapshot).get(key)
        with self.claims._locked_board(write=True) as data:
            return data.setdefault("owners", {}).setdefault(key, intent)

    def rows(self, table, *, identities=None):
        data = json.loads(self.path.read_bytes())
        if data.get("board_id") != self.id or not isinstance(data.get(table), list):
            raise DemandConfigError(f"Central file board identity or {table} table differs")
        rows = data[table]
        selected = set(identities) if identities is not None else None
        if selected is not None:
            rows = [row for row in rows if row.get(ID_COLUMNS[table]) in selected]
        if table != "demands":
            return rows
        with self.adapter._locked_board() as worker:
            fields = worker.get("package_worker_fields", {}).get("demands", {})
            cards = {item["demand_id"]: {column: item.get(key) for key, column in FEISHU_COLUMNS}
                     for item in worker.get("demands", [])}
            for ident, operations in fields.items():
                if (member := operations.get("member")) and member.get("origin") == "lead_expanded":
                    cards.setdefault(ident, {"需求ID": ident}).update(worker_columns(table, "member", member))
        central_ids = {row[ID_COLUMNS[table]] for row in rows}
        records = [{**row, "fields": {**cards.get(row[ID_COLUMNS[table]], {}), **row.get("fields", {})}}
                   for row in rows] + [
            {ID_COLUMNS[table]: ident, "fields": item, "central": None} for ident, item in cards.items()
            if ident not in central_ids and (selected is None or ident in selected)
        ]
        for row in records:
            row["member"] = fields.get(row[ID_COLUMNS[table]], {}).get("member")
        return records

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
            if table == "demands" and event.get("origin") == "bundle_attachment":
                card = next((row for row in data.get("demands", []) if row["demand_id"] == identity), None)
                if (not card or card.get("status", "open") != "open" or card.get("assignee")
                        or card.get("work_bundle") != event["work_bundle"]
                        or (card.get("target_ref") or None) != event.get("target_ref")
                        or ("canonical_flow_id" in event and card.get("canonical_flow_id") != event["canonical_flow_id"])):
                    raise DemandConflictError("The demand became occupied before attachment")
                central_row = unique(json.loads(self.path.read_bytes())["demands"], "需求ID", identity)
                if central_row and central_row.get("central") is not None:
                    raise DemandConflictError("The demand acquired a central assignment before attachment")
            if table == "demands" and event.get("origin") == "lead_expanded" and not fields.get(operation):
                if any(row["demand_id"] == identity for row in data.get("demands", [])):
                    raise DemandConflictError("The proposed child ID already exists")
                child = {key: event["demand_fields"][name] for key, name in FEISHU_COLUMNS
                         if name in event["demand_fields"]}
                data["demands"].append(normalize_item({"demand_id": identity, **child}))
            fields[operation] = event


class FeishuPackageBoard:
    """Read logistics and the central columns designated by the Base owner."""

    def __init__(self, config, adapter):
        self.authority = config.get("central_authority")
        if self.authority not in ("protected-fields", "central-copy"):
            raise DemandConfigError("Select protected Feishu fields or central recording with a read-only worker")
        self.id = config["board_id"]
        if config.get("layout") not in (None, "json", "native"):
            raise DemandConfigError("Select the native or JSON layout for the Feishu package board")
        self.native = config.get("layout") == "native"
        self.board_url = config.get("board_url") or f"https://feishu.cn/base/{adapter.app_token}"
        self.adapter = adapter
        self.tables = config.get("tables") or {k: adapter.table_id for k in ID_COLUMNS}
        if set(self.tables) != set(ID_COLUMNS) or not all(self.tables.values()):
            raise DemandConfigError("Configure the Feishu Packages, Demands and Reviews table IDs")
        if self.tables["demands"] != self.adapter.table_id:
            raise DemandConfigError("The package Demands table must match the demand adapter")
        self.publication_source = f"feishu:{adapter.app_token}/{self.tables['packages']}"
        self.source = (*adapter.board_identity(), self.tables["packages"], self.tables["reviews"])
        # Sites with field-level grants keep the immutable first-claim journal in
        # claim_json and put the mutable acknowledgement on the published row.
        self.claim_ack_column = config.get("claim_ack_column", "claim_json")
        seconds = config.get("claim_settle_seconds", 15)
        if (isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0
                or (isinstance(seconds, float) and not math.isfinite(seconds))):
            raise DemandConfigError("claim_settle_seconds must be a finite non-negative number")
        self.claim_settle_seconds = seconds
        self._verified_sequence = False

    def claim_snapshot(self):
        return self.adapter.raw_records(self.tables["packages"])

    def claim_snapshot_for(self, key, anchor):
        matches = self.adapter.raw_records(self.tables["packages"], filters=(("claim_json", "intersects", key),))
        return [(anchor["record_id"], anchor["fields"]),
                *((record_id, fields) for record_id, fields in matches if record_id != anchor["record_id"])]

    @staticmethod
    def claim_entry(fields):
        # Ownership intents are standalone worker receipts. The central ID is protected.
        if any(_unwrap_cell(fields.get(column)) for column in ID_COLUMNS.values()):
            return {}
        return _claim_object(fields, "claim_json")

    def has_reservation(self, key):
        return any(self.claim_entry(fields).get("reservation_key") == key for _, fields in self.claim_snapshot())

    def _claim_settled(self, fields, winner):
        ack = _claim_object(fields, self.claim_ack_column)
        if not ack and self.claim_ack_column != "claim_json":
            ack = _claim_object(fields, "claim_json")
        if ack.get("operation") == "claim" and all(
            winner.get(key) and ack.get(key) == winner[key]
            for key in ("board_id", "package_id", "assignment_revision", "lead", "machine")
        ):
            return True
        try:
            recorded_at = parse_utc(winner.get("recorded_at"))
        except (ValueError, OverflowError):
            return False
        return recorded_at is not None and (utc_now() - recorded_at).total_seconds() >= self.claim_settle_seconds

    def reservation(self, key, intent=None, *, anchor=None, snapshot=None):
        """First append wins, even if simultaneous creates become visible out of order."""
        if intent is not None and self.authority != "protected-fields":
            raise DemandConfigError("Self-claim needs append access to the protected board")
        journal = self.tables["packages"]
        if not self._verified_sequence:
            self.adapter.require_auto_number(journal, "领取序号")
            self._verified_sequence = True

        def first(records):
            numbers = {}
            published_at = None
            anchor_fields = {}
            winner = None
            first_number = None
            for record_id, fields in records:
                entry = self.claim_entry(fields)
                matches = entry.get("reservation_key") == key
                ordinal = number_cell(fields, "领取序号")
                if record_id == anchor or matches:
                    if not record_id or ordinal is None:
                        raise DemandConflictError("Claim journal has missing or duplicate server numbers")
                if ordinal is None:
                    continue
                if ordinal in numbers and (not record_id or numbers[ordinal] != record_id):
                    raise DemandConflictError("Claim journal has missing or duplicate server numbers")
                numbers[ordinal] = record_id
                if record_id == anchor:
                    published_at, anchor_fields = ordinal, fields
                if matches:
                    if entry.get("operation") != "self-claim":
                        raise DemandConflictError("Original claim journal entry is unreadable")
                    if first_number is None or ordinal < first_number:
                        first_number, winner = ordinal, entry
            if published_at is None:
                raise DemandConflictError("The original publication is missing from the claim journal")
            if first_number is not None and (first_number <= published_at or
                    (sum(published_at < n <= first_number for n in numbers) != first_number - published_at
                     and not self._claim_settled(anchor_fields, winner))):
                raise DemandConflictError("Claim journal prefix is incomplete; retry reading the original offer")
            return winner

        owner = first(self.claim_snapshot() if snapshot is None else snapshot)
        if owner or intent is None:
            return owner
        self.adapter.create_fields(journal, {"claim_json": json_cell({**intent, "reservation_key": key})},
                                   intent["client_token"])
        owner = first(self.claim_snapshot())
        if owner is None:
            raise DemandEffectUnknownError("Claim was sent; retry the original package to reconcile its receipt")
        return owner

    def _matching_records(self, table, filters):
        records = {}
        for start in range(0, len(filters), RECORD_FILTER_BATCH):
            for record_id, fields in self.adapter.raw_records(self.tables[table], filters=filters[start:start + RECORD_FILTER_BATCH]):
                if not record_id:
                    raise DemandConflictError(f"Filtered {table} row is missing its physical record ID")
                if records.setdefault(record_id, fields) != fields:
                    raise DemandConflictError(f"Filtered {table} row changed while reading: {record_id}")
        return records.items()

    def _records(self, table, *, filters=None):
        raw = self.adapter.raw_records(self.tables[table]) if filters is None else self._matching_records(table, filters)
        return self._decode_records(table, raw)

    def _decode_records(self, table, raw, *, require_identity=False):
        key = ID_COLUMNS[table]
        records = []
        for row_id, fields in raw:
            identity = _unwrap_cell(fields.get(key))
            if require_identity and (not identity or not str(identity).strip()):
                raise DemandConflictError(f"A matching {table} row is missing its {key}")
            if not identity:
                continue
            row = {key: str(identity), "record_id": row_id, "fields": fields}
            try:
                row["central"] = self.central_record(table, fields, row_id)
            except (ValueError, DemandConfigError) as exc:
                row.update(central=None, central_error=str(exc))
            if table == "demands":
                try:
                    row["member"] = object_cell(fields, "member_json")
                except (ValueError, DemandConfigError) as exc:
                    row["member_error"] = str(exc)
            records.append(row)
        return records

    def original_link(self, record_id):
        url = urlsplit(self.board_url)
        return url._replace(query=urlencode({"table": self.tables["packages"], "record": record_id}),
                            fragment="").geturl()

    def central_record(self, table, fields, record_id=None):
        machine = object_cell(fields, CENTRAL_COLUMNS[table])
        if not self.native:
            return machine
        if table == "packages":
            draft = assignment_input(fields)
            if machine and machine.get("publication_state") in ("staging", "aborted") and not draft["state"]:
                return None
            if machine and draft == machine.get("native_input"):
                return machine
            if not machine and draft["state"] == "open":
                if draft["person"] or number_cell(fields, "分配版次") not in (None, 1):
                    raise DemandConfigError("A newly open package has no named assignee and starts at revision 1")
                if not draft["brief_ref"]:
                    if not draft.get("acceptance") or not record_id:
                        raise DemandConfigError("Publish the acceptance text on the package or link its original brief")
                    draft["brief_ref"] = self.original_link(record_id)
                return {**{k: v for k, v in draft.items() if k != "person"},
                        "decided_by": draft["decided_by"] or self.publication_source,
                        "package_id": text_cell(fields, "package_id"), "board_id": self.id,
                        "assignment_revision": 1}
            if machine or draft["state"]:
                raise DemandConfigError("Seal the exact native assignment with assign-package")
        elif table == "demands":
            native = coordination_input(fields)
            return native if native is not None else machine
        elif table == "reviews":
            request = object_cell(fields, "request_json")
            if machine and "central_guidance" in machine:
                if request or set(machine) != {"central_guidance"} or fields.get("批复结论"):
                    raise DemandConfigError("Guidance cannot occupy an original request or decision row")
                return None
            native = decision_input(fields, request)
            if native:
                if machine and machine.get("native_decision") == native and machine.get("approved_change"):
                    native["approved_change"] = machine["approved_change"]
                return native
            # Explicitly migrated historical decision rows have their original JSON.
            if machine and "native_decision" not in machine and not request:
                return machine
        return None

    def seal_assignment(self, row, snapshot, value):
        current = need(self.rows("packages"), "packages", row["package_id"])
        if (not row.get("record_id") or current["record_id"] != row["record_id"]
                or assignment_input(current["fields"]) != snapshot):
            raise DemandConflictError("Original assignment changed before sealing")
        if current["central"] == value:
            return
        if object_cell(current["fields"], "assignment_json") != object_cell(row["fields"], "assignment_json"):
            raise DemandConflictError("The protected assignment changed before sealing")
        self.adapter.patch_fields(self.tables["packages"], row["record_id"], {
            "assignment_json": json_cell(value), "分配版次": value["assignment_revision"],
        })
        observed = need(self.rows("packages"), "packages", row["package_id"])
        if observed["record_id"] != row["record_id"] or observed["central"] != value:
            raise DemandEffectUnknownError("Assignment seal has no matching readback")

    def publish_guidance(self, value, client_token):
        ident = value["review_id"]
        visibility = {"请求事项": value["note"], "依据链接": value["url"]}
        readers = {"请求事项": text_cell, "依据链接": link_cell}

        def check_original(row):
            fields = row["fields"]
            if (row.get("central_error") or object_cell(fields, "request_json")
                    or object_cell(fields, "decision_json") != {"central_guidance": value}):
                raise DemandConflictError("The guidance ID is occupied by another original record")
            return {name: read(fields, name) for name, read in readers.items()}

        row = unique(self.rows("reviews"), "review_id", ident)
        if row is None:
            self.adapter.create_fields(self.tables["reviews"], encode_columns({
                "review_id": ident, "关联包号": value["package_id"],
                "decision_json": json_cell({"central_guidance": value}), **visibility,
            }, lark_shortcut=False), client_token)
        else:
            existing = check_original(row)
            if any(actual not in (None, "", visibility[name].strip()) for name, actual in existing.items()):
                raise DemandConflictError("The readable guidance differs from the original supplement")
            # Older receipts carried only the protected JSON. Restore just the missing display fields.
            missing = {name: visibility[name] for name, actual in existing.items() if not actual}
            if missing:
                self.adapter.patch_fields(self.tables["reviews"], row["record_id"], encode_columns(
                    missing, lark_shortcut=self.adapter._resolve_transport() == "lark-cli"))
        observed = need(self.rows("reviews"), "reviews", ident)
        if check_original(observed) != {name: field.strip() for name, field in visibility.items()}:
            raise DemandEffectUnknownError("Readable guidance fields have no matching readback")

    def decide_review(self, row, request, principal, action, comment, approval):
        fields = row["fields"]
        prior = decision_input(fields, request)
        machine = object_cell(fields, "decision_json") or {}
        number = number_cell(fields, "批复版次") or (prior or machine.get("native_decision") or {}).get("revision", 0)
        proposed = {"批复人": [{"id": principal}], "批复结论": action, "批复意见": comment, "批复版次": number or 1}
        decision = decision_input(proposed, request)
        if decision == prior and approval == (row["central"] or {}).get("approved_change"):
            return row["central"]
        proposed["批复版次"] = decision["revision"] = number + 1
        snapshot = {"native_decision": decision}
        if approval is not None:
            snapshot["approved_change"] = approval
        proposed["decision_json"] = json_cell(snapshot)
        ident = row["review_id"]
        current = need(self.rows("reviews"), "reviews", ident)
        result = {**decision, **({"approved_change": approval} if approval is not None else {})}
        if (not row.get("record_id") or current["record_id"] != row["record_id"]
                or object_cell(current["fields"], "request_json") != request):
            raise DemandConflictError("The original review row changed before recording the decision")
        if current["central"] == result:
            return result
        if current["central"] != row["central"] or object_cell(current["fields"], "decision_json") != (machine or None):
            raise DemandConflictError("The prior decision changed before recording this revision")
        encoded = encode_columns(proposed, lark_shortcut=self.adapter._resolve_transport() == "lark-cli")
        self.adapter.patch_fields(self.tables["reviews"], row["record_id"], encoded)
        observed = need(self.rows("reviews"), "reviews", ident)
        if (observed["record_id"] != row["record_id"] or observed["central"] != result
                or object_cell(observed["fields"], "request_json") != request):
            raise DemandEffectUnknownError("Native decision has no matching readback")
        return result

    def rows(self, table, *, identities=None):
        if identities is None:
            return self._records(table)
        column = ID_COLUMNS[table]
        selected = set(identities)
        rows = self._records(table, filters=tuple((column, "==", ident) for ident in sorted(selected)))
        return [row for row in rows if row[column] in selected]

    def writer_demands(self, targets):
        columns = ["目标UUID@版本", "coordination_json", "member_json"]
        if self.native:
            columns.append("共享对象UUID")
        required = {"需求ID", "coordination_json", "member_json", "目标UUID@版本"}
        if self.native:
            required.update({"共享对象UUID", "写者包号", "写入状态", "调度人"})
        self.adapter.require_readable_fields(self.tables["demands"], required)
        # Writer ownership uses the original complete board read. Text filters on
        # optional native columns change the meaning of an absent result.
        candidates = self.adapter.raw_records(self.tables["demands"])
        matching = ((row_id, fields) for row_id, fields in candidates if any(
            target in str(_unwrap_cell(fields.get(column))).lower() for target in targets for column in columns
        ))
        return self._decode_records("demands", matching, require_identity=True)

    def observed(self, table, identity, operation):
        match = unique(self.rows(table, identities=[identity]), ID_COLUMNS[table], identity)
        if match:
            column = self.claim_ack_column if (table, operation) == ("packages", "claim") else WORKER_COLUMNS[table, operation]
            event = object_cell(match["fields"], column)
            if not event and (table, operation) == ("packages", "claim") and column != "claim_json":
                event = object_cell(match["fields"], "claim_json")
            if event and event.get("source_record_id", match["record_id"]) != match["record_id"]:
                raise DemandConflictError("The member receipt belongs to a different physical row")
            return event

    def publish(self, table, identity, operation, event):
        column = self.claim_ack_column if (table, operation) == ("packages", "claim") else WORKER_COLUMNS[table, operation]
        if self.authority == "central-copy":
            raise DemandConfigError(f"Central recording required for {table}/{identity} field {column}, receipt {event['receipt_id']}")
        match = unique(self.rows(table, identities=[identity]), ID_COLUMNS[table], identity)
        fields = {column: json_cell(event)}
        if self.native:
            fields.update(worker_columns(table, operation, event))
        if match is not None:
            prior = object_cell(match["fields"], column)
            check_worker_revision(prior, event, operation)
            if not match["record_id"]:
                raise DemandConflictError("Board row is missing its original physical record ID")
            if table == "demands" and event.get("origin") == "lead_expanded":
                if not prior:
                    raise DemandConflictError("The proposed child ID already exists")
            elif table == "demands" and event.get("origin") == "bundle_attachment":
                if (match["record_id"] != event.get("source_record_id")
                        or (text_cell(match["fields"], "状态") or "open") != "open" or match["fields"].get("认领人")
                        or text_cell(match["fields"], "工作包分组") != event["work_bundle"]
                        or (text_cell(match["fields"], "目标UUID@版本") or None) != event.get("target_ref")
                        or ("canonical_flow_id" in event and text_cell(match["fields"], "规范流ID") != event["canonical_flow_id"])):
                    raise DemandConflictError("The demand became occupied before attachment")
                if match.get("central") is not None or match.get("central_error"):
                    raise DemandConflictError("The demand acquired a central assignment before attachment")
            encoded = encode_columns(fields, lark_shortcut=self.adapter._resolve_transport() == "lark-cli")
            self.adapter.patch_fields(self.tables[table], match["record_id"], encoded)
        elif (table, operation) == ("reviews", "request") or (
                self.native and table == "demands" and event.get("origin") == "lead_expanded"):
            self.adapter.create_fields(
                self.tables[table], {ID_COLUMNS[table]: identity, **encode_columns(fields, lark_shortcut=False)},
                event["client_token"],
            )
        else:
            raise DemandNotFoundError(f"No registered {table} row for {identity}")


def workbench_host_id(root, runtime=None):
    if runtime is None:
        runtime = load_runtime_config(root)[0] if runtime_config_path(root).is_file() else {}
    host_id = runtime.get("workbench_host_id")
    env_path = root / ".env"
    if host_id is None and env_path.is_file():
        host_id = read_env(env_path).get("WORKBENCH_HOST_ID") or None
    if host_id is not None and (not isinstance(host_id, str) or host_id != host_id.strip() or not host_id):
        raise DemandConfigError("WORKBENCH_HOST_ID must be a stable, nonempty string")
    return host_id or socket.gethostname()


def open_package_board(root: Path, adapter=None):
    runtime, _ = load_runtime_config(root)
    config = runtime.get("central_board")
    if not isinstance(config, dict) or not config.get("board_id"):
        raise DemandConfigError("Configure the stable board ID and trusted central principals in the local runtime")
    principals = config.get("central_principals", [])
    if not isinstance(principals, list) or any(not isinstance(p, str) or not p.strip() for p in principals):
        raise DemandConfigError("Central principals must be a list of exact account IDs")
    config = {**config, "central_principals": principals, "host_id": workbench_host_id(root, runtime)}
    if adapter is None:
        from . import create_adapter
        values = read_env(root / ".env") if (root / ".env").is_file() else {}
        backend = os.environ.get("DEMAND_ADAPTER") or values.get("DEMAND_ADAPTER") or runtime.get("demand_adapter") or "file"
        if backend == "feishu":
            env_names = {"app_id": "FEISHU_APP_ID", "app_secret": "FEISHU_APP_SECRET",
                         "app_token": "FEISHU_BITABLE_APP_TOKEN", "table_id": "FEISHU_BITABLE_TABLE_ID",
                         "transport": "FEISHU_TRANSPORT", "lark_cli_bin": "LARK_CLI_BIN",
                         "lark_cli_as": "FEISHU_LARK_CLI_AS", "lark_cli_profile": "FEISHU_LARK_CLI_PROFILE"}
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
    if (observed.get("board_id") != event.get("board_id") or observed.get("package_id") != event.get("package_id")
            or previous > revision or operation == "request"
            or (previous == revision and operation in ("claim", "handoff", "member"))):
        raise DemandConflictError("Worker field already holds a different original or newer assignment")
    if (operation == "plan_doc" and previous == revision
            and event["revision"] <= observed["revision"]):
        raise DemandConflictError("The plan document revision already has different or newer content")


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


def _check_package_override_authority(root):
    """Reject --allow-package-override from managed worker/reviewer sessions."""
    root_path = Path(root)
    if not (root_path / ".control" / "harness.sqlite").is_file():
        return
    from contextlib import closing
    import harness_tasks as tasks

    actor = tasks.verified_actor(root_path)
    if actor.get("host") == "local":
        return
    with closing(tasks._connect(root_path, True, timeout=1)) as c:
        if not tasks._exists(c, "work_roles"):
            return
        roles = set(tasks._roles(c, actor))
        if roles & {"task_lead", "global_main", "maintainer"}:
            return
        is_managed_worker = bool(roles & {"executor", "scientific_reviewer"})
        if not is_managed_worker and tasks._exists(c, "work_runs"):
            for row in c.execute(
                "SELECT native_identity_json FROM work_runs WHERE json_extract(native_identity_json,'$.id')=?",
                (actor["id"],),
            ):
                if tasks.native_key(row[0]) == tasks.native_key(actor):
                    is_managed_worker = True
                    break
        if is_managed_worker:
            raise DemandConflictError(
                "Managed executor/scientific_reviewer sessions cannot use --allow-package-override; "
                "ask the Task Lead or an explicit human operator."
            )


def guard_legacy_demand(
    root,
    adapter,
    demand_id,
    operation,
    *,
    allow_package_override=False,
    override_reason=None,
    operator=None,
):
    guard_reason = None
    if runtime_config_path(root).is_file():
        runtime, _ = load_runtime_config(root)
        if runtime.get("central_board"):
            board, _ = open_package_board(root, adapter)
            row = unique(board.rows("demands"), ID_COLUMNS["demands"], demand_id)
            if row and (row.get("central") is not None or row.get("central_error")
                        or row.get("member") or row.get("member_error")):
                guard_reason = "This demand belongs to the central Packages workflow. Use its original package."
            elif operation == "claim":
                bundle = text_cell(row.get("fields", {}), "工作包分组") if row else None
                if bundle:
                    for record in board.rows("packages"):
                        central = record.get("central")
                        if central and central.get("work_bundle") == bundle and central.get("allow_bundle_expansion") and central.get("state") in ("open", "assigned"):
                            guard_reason = "This demand belongs to a centrally reserved group. Use its original package."
                            break
                        if record.get("central_error"):
                            try:
                                draft = assignment_input(record.get("fields") or {})
                            except (ValueError, DemandConfigError):
                                continue
                            if draft.get("work_bundle") == bundle and draft.get("allow_bundle_expansion") and draft.get("state") in ("open", "assigned"):
                                guard_reason = "This demand belongs to a centrally reserved group. Use its original package."
                                break
    if not guard_reason and allow_package_override and getattr(adapter, "supports_package_override", False) is True:
        guard_reason = adapter.get_single_card_guard_reason(demand_id)
    if not guard_reason:
        return None
    if not allow_package_override:
        raise DemandConflictError(guard_reason)
    reason_clean = str(override_reason or "").strip()
    if not reason_clean:
        raise ValueError("Explicit --override-reason is required when using --allow-package-override")
    _check_package_override_authority(root)
    audit = {
        "overridden": True,
        "operation": operation,
        "demand_id": demand_id,
        "reason": reason_clean,
        "guard_reason": guard_reason,
    }
    op_clean = str(operator or "").strip()
    if op_clean:
        audit["operator"] = op_clean
        audit["recorded_at"] = utc_now().isoformat(timespec="seconds").replace("+00:00", "Z")
    return audit
