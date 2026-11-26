"""Feishu Bitable / Form Demand Board adapter supporting lark-cli Keychain and Open API."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .base import (
    CLOSE_STATUSES,
    FEISHU_COLUMNS,
    DemandAdapter,
    DemandConfigError,
    DemandConflictError,
    DemandError,
    DemandNotFoundError,
    compute_lease_until,
    effective_status,
    format_utc,
    is_lease_expired,
    normalize_item,
    utc_now,
)

KEY_TO_ZH = {k: zh for k, zh in FEISHU_COLUMNS}
ZH_TO_KEY = {zh: k for k, zh in FEISHU_COLUMNS}
ZH_TO_KEY["交付形态"] = "deliverable_type"
SELECT_FIELDS = frozenset(
    {
        "domain",
        "priority",
        "status",
        "target_type",
        "build_wave",
        "closure_status",
        "deliverable_type",
        "work_bundle",
        "flow_status",
        "scc_id",
    }
)
NULLABLE_TEXT_FIELDS = frozenset(
    {
        "target_ref",
        "scope_summary",
        "acceptance_criteria",
        "assignee",
        "claimed_at",
        "lease_until",
        "reason_code",
        "outcome_summary",
        "result_ref",
        "review_id",
        "updated_at",
    }
)


def _unwrap_cell(val: Any) -> Any:
    if isinstance(val, list):
        if not val:
            return None
        first = val[0]
        if isinstance(first, dict) and "text" in first:
            return "".join(str(part.get("text", "")) for part in val)
        if len(val) == 1:
            return first
        return "; ".join(str(v) for v in val)
    return val


class FeishuBitableAdapter(DemandAdapter):
    """Read and mutate demands backed by a Feishu Bitable (多维表格) table."""

    def __init__(
        self,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
        app_token: str | None = None,
        table_id: str | None = None,
        transport: str | None = None,
        lark_cli_bin: str | None = None,
        lark_cli_as: str | None = None,
        base_url: str = "https://open.feishu.cn",
        timeout_seconds: float = 20.0,
    ) -> None:
        self.app_id = app_id if app_id is not None else os.environ.get("FEISHU_APP_ID", "")
        self.app_secret = app_secret if app_secret is not None else os.environ.get("FEISHU_APP_SECRET", "")
        self.app_token = app_token if app_token is not None else os.environ.get("FEISHU_BITABLE_APP_TOKEN", "")
        self.table_id = table_id if table_id is not None else os.environ.get("FEISHU_BITABLE_TABLE_ID", "")
        self.transport = (transport or os.environ.get("FEISHU_TRANSPORT") or "auto").strip().lower()
        self.lark_cli_bin = lark_cli_bin or os.environ.get("LARK_CLI_BIN") or "lark-cli"
        self.lark_cli_as = (lark_cli_as or os.environ.get("FEISHU_LARK_CLI_AS") or "user").strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._token_cache: str | None = None

    def _resolve_transport(self) -> str:
        if not self.app_token or not self.table_id:
            raise DemandConfigError(
                "Missing Feishu Bitable identifiers: FEISHU_BITABLE_APP_TOKEN and FEISHU_BITABLE_TABLE_ID."
            )
        if self.transport in ("lark-cli", "api"):
            mode = self.transport
        elif self.transport == "auto":
            if self.app_id and self.app_secret:
                mode = "api"
            elif shutil.which(self.lark_cli_bin):
                mode = "lark-cli"
            else:
                mode = "api"
        else:
            raise DemandConfigError(
                f"Unknown FEISHU_TRANSPORT '{self.transport}'. Use: auto, lark-cli, or api."
            )

        if mode == "api" and (not self.app_id or not self.app_secret):
            raise DemandConfigError(
                "Missing Feishu Open API credentials: FEISHU_APP_ID, FEISHU_APP_SECRET "
                "(or install/auth `lark-cli` with FEISHU_TRANSPORT=lark-cli)."
            )
        if mode == "lark-cli" and not shutil.which(self.lark_cli_bin):
            raise DemandConfigError(f"`{self.lark_cli_bin}` executable not found in PATH.")
        return mode

    def _run_lark_cli(self, args: list[str]) -> dict[str, Any]:
        cmd = [self.lark_cli_bin, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except OSError as exc:
            raise DemandError(f"Failed to invoke `{self.lark_cli_bin}`: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise DemandError(f"`{self.lark_cli_bin}` timed out after {self.timeout_seconds}s") from exc

        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            raise DemandError(f"`{self.lark_cli_bin}` exited {proc.returncode}: {(proc.stderr or '').strip()}")
        try:
            payload = json.loads(raw_out)
        except ValueError as exc:
            raise DemandError(f"Invalid JSON from `{self.lark_cli_bin}`: {raw_out[:200]}") from exc
        if not payload.get("ok"):
            err = payload.get("error") or {}
            msg = err.get("message") or json.dumps(err, ensure_ascii=False)
            raise DemandError(f"Feishu lark-cli error: {msg}")
        return payload

    def _http_json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise DemandError(f"Feishu API HTTP {exc.code} on {path}") from exc
        except urllib.error.URLError as exc:
            raise DemandError(f"Feishu API network error on {path}: {exc.reason}") from exc
        if payload.get("code", 0) != 0:
            raise DemandError(f"Feishu API error {payload.get('code')}: {payload.get('msg')}")
        return payload

    def _get_token(self) -> str:
        self._resolve_transport()
        if self._token_cache:
            return self._token_cache
        payload = self._http_json(
            "POST",
            "/open-apis/auth/v3/tenant_access_token/internal",
            body={"app_id": self.app_id, "app_secret": self.app_secret},
        )
        token = payload.get("tenant_access_token")
        if not token:
            raise DemandError("Feishu API returned empty tenant_access_token")
        self._token_cache = str(token)
        return self._token_cache

    def _fields_dict_to_item(self, record_id: str | None, fields: dict[str, Any]) -> dict[str, Any]:
        mapped: dict[str, Any] = {"external_id": record_id}
        for col, raw_val in fields.items():
            key = ZH_TO_KEY.get(col) or (col if col in KEY_TO_ZH else None)
            if not key or key == "external_id":
                continue
            val = _unwrap_cell(raw_val)
            if key == "status" and not val:
                val = "open"
            mapped[key] = val
        # Form-created records leave status unset until triaged.
        if not mapped.get("status"):
            mapped["status"] = "open"
        return normalize_item(mapped)

    def _item_to_fields(self, item: dict[str, Any], *, null_empty: bool = False) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for key, zh in FEISHU_COLUMNS:
            if key == "external_id":
                continue
            val = item.get(key)
            if key in SELECT_FIELDS:
                if val:
                    fields[zh] = [str(val)]
                elif null_empty:
                    fields[zh] = None
            elif key == "source_hints":
                joined = "; ".join(val or [])
                if joined:
                    fields[zh] = joined
                elif null_empty:
                    fields[zh] = None
            elif key == "demand_edges":
                if val is not None:
                    fields[zh] = int(val)
                elif null_empty:
                    fields[zh] = None
            else:
                if val is None or val == "":
                    fields[zh] = None if null_empty else ""
                else:
                    fields[zh] = str(val)
        return fields

    def _fetch_via_lark_cli(self, *, demand_id: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        offset = 0
        filter_json = (
            json.dumps(
                {"logic": "and", "conditions": [[KEY_TO_ZH["demand_id"], "==", demand_id]]},
                ensure_ascii=False,
            )
            if demand_id
            else None
        )
        while True:
            args = [
                "base",
                "+record-list",
                "--as",
                self.lark_cli_as,
                "--base-token",
                self.app_token,
                "--table-id",
                self.table_id,
                "--format",
                "json",
                "--limit",
                "10" if filter_json else "200",
            ]
            if filter_json:
                args.extend(["--filter-json", filter_json])
            if offset:
                args.extend(["--offset", str(offset)])
            data = self._run_lark_cli(args).get("data") or {}
            field_names = data.get("fields") or []
            rows = data.get("data") or []
            record_ids = data.get("record_id_list") or []
            for idx, row in enumerate(rows):
                rec_id = record_ids[idx] if idx < len(record_ids) else None
                fields_dict = {
                    field_names[col_idx]: row[col_idx]
                    for col_idx in range(min(len(field_names), len(row)))
                }
                if fields_dict.get(KEY_TO_ZH["demand_id"]) or fields_dict.get("demand_id"):
                    items.append(self._fields_dict_to_item(rec_id, fields_dict))
            if filter_json or not data.get("has_more") or not rows:
                break
            offset += len(rows)
        return items

    def _fetch_all_records(self) -> list[dict[str, Any]]:
        mode = self._resolve_transport()
        if mode == "lark-cli":
            return self._fetch_via_lark_cli()

        token = self._get_token()
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            query = {"page_size": "100"}
            if page_token:
                query["page_token"] = page_token
            qs = urllib.parse.urlencode(query)
            resp = self._http_json(
                "GET",
                f"/open-apis/bitable/v1/apps/{self.app_token}/tables/{self.table_id}/records?{qs}",
                token=token,
            )
            data = resp.get("data") or {}
            for rec in data.get("items") or []:
                fields = rec.get("fields") or {}
                if fields.get(KEY_TO_ZH["demand_id"]) or fields.get("demand_id"):
                    items.append(self._fields_dict_to_item(rec.get("record_id"), fields))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
            if not page_token:
                break
        return items

    def _update_record(self, record_id: str, item: dict[str, Any]) -> dict[str, Any]:
        mode = self._resolve_transport()
        if mode == "lark-cli":
            payload = json.dumps(self._item_to_fields(item, null_empty=True), ensure_ascii=False)
            self._run_lark_cli(
                [
                    "base",
                    "+record-upsert",
                    "--as",
                    self.lark_cli_as,
                    "--base-token",
                    self.app_token,
                    "--table-id",
                    self.table_id,
                    "--record-id",
                    record_id,
                    "--json",
                    payload,
                ]
            )
            return dict(item)

        token = self._get_token()
        resp = self._http_json(
            "PUT",
            f"/open-apis/bitable/v1/apps/{self.app_token}/tables/{self.table_id}/records/{record_id}",
            body={"fields": self._item_to_fields(item, null_empty=False)},
            token=token,
        )
        rec = (resp.get("data") or {}).get("record")
        return self._fields_dict_to_item(rec.get("record_id"), rec.get("fields") or {}) if rec else item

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
        results: list[dict[str, Any]] = []
        for item in self._fetch_all_records():
            eff = item["status"] if include_expired else effective_status(item, now)
            if eff != item["status"]:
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
        mode = self._resolve_transport()
        records = self._fetch_via_lark_cli(demand_id=demand_id) if mode == "lark-cli" else self._fetch_all_records()
        for item in records:
            if item["demand_id"] == demand_id:
                return item
        raise DemandNotFoundError(f"Demand not found in Feishu Bitable: {demand_id}")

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
        expected_assignee = assignee.strip()
        now = utc_now()
        item = self.get_demand(demand_id)
        cur_status = item["status"]
        if not force:
            if cur_status == "claimed" and not is_lease_expired(item, now) and item.get("assignee") != expected_assignee:
                raise DemandConflictError(
                    f"{demand_id} is actively claimed by {item.get('assignee')} until {item.get('lease_until')}"
                )
            if cur_status not in ("open", "claimed", "blocked"):
                raise DemandConflictError(f"{demand_id} has status '{cur_status}'; use --force to override")
        now_str = format_utc(now)
        item["status"] = "claimed"
        item["assignee"] = expected_assignee
        item["claimed_at"] = now_str
        item["lease_until"] = compute_lease_until(lease_hours, now)
        item["updated_at"] = now_str
        self._update_record(str(item["external_id"]), item)

        # Post-write readback CAS verification catches concurrent claim races.
        verified = self.get_demand(demand_id)
        actual_status = verified.get("status")
        actual_assignee = (verified.get("assignee") or "").strip()
        actual_claimed_at = verified.get("claimed_at")
        if (
            actual_status != "claimed"
            or actual_assignee != expected_assignee
            or (actual_claimed_at and actual_claimed_at != now_str)
        ):
            raise DemandConflictError(
                f"CAS readback conflict on {demand_id}: expected claimed by '{expected_assignee}' "
                f"at {now_str}, but live Feishu board shows status='{actual_status}', "
                f"assignee='{actual_assignee}', claimed_at='{actual_claimed_at}'."
            )
        return verified

    def heartbeat_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
    ) -> dict[str, Any]:
        expected_assignee = assignee.strip()
        now = utc_now()
        item = self.get_demand(demand_id)
        if item["status"] != "claimed":
            raise DemandConflictError(f"{demand_id} is '{item['status']}', not claimed")
        if (item.get("assignee") or "").strip() != expected_assignee:
            raise DemandConflictError(f"{demand_id} is claimed by {item.get('assignee')}, not {expected_assignee}")
        item["lease_until"] = compute_lease_until(lease_hours, now)
        item["updated_at"] = format_utc(now)
        self._update_record(str(item["external_id"]), item)

        verified = self.get_demand(demand_id)
        actual_status = verified.get("status")
        actual_assignee = (verified.get("assignee") or "").strip()
        if actual_status != "claimed" or actual_assignee != expected_assignee:
            raise DemandConflictError(
                f"CAS readback conflict on {demand_id} heartbeat: expected claimed by '{expected_assignee}', "
                f"but live Feishu board shows status='{actual_status}', assignee='{actual_assignee}'."
            )
        return verified

    def release_demand(
        self,
        demand_id: str,
        assignee: str | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        item = self.get_demand(demand_id)
        if not force and assignee and item.get("assignee") and item.get("assignee") != assignee:
            raise DemandConflictError(f"{demand_id} is claimed by {item.get('assignee')}, not {assignee}")
        item["status"] = "open"
        item["assignee"] = None
        item["claimed_at"] = None
        item["lease_until"] = None
        item["updated_at"] = format_utc(now)
        return self._update_record(str(item["external_id"]), item)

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
    ) -> dict[str, Any]:
        if status not in CLOSE_STATUSES:
            raise ValueError(f"close status must be one of {CLOSE_STATUSES}, got '{status}'")
        mode = self._resolve_transport()
        now = utc_now()
        item = self.get_demand(demand_id)
        item["status"] = status
        if assignee:
            item["assignee"] = assignee
        item["lease_until"] = None
        item["reason_code"] = reason_code or item.get("reason_code")
        item["outcome_summary"] = outcome_summary or item.get("outcome_summary")
        if result_ref is not None:
            item["result_ref"] = result_ref or None
        if review_id is not None:
            item["review_id"] = review_id or None
        item["updated_at"] = format_utc(now)
        updated = self._update_record(str(item["external_id"]), item)
        if mode == "lark-cli":
            return self.get_demand(demand_id)
        return updated
