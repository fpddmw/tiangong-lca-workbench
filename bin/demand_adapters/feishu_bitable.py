"""Feishu Bitable / Form Open API v1 Demand Board adapter (stdlib urllib only)."""
from __future__ import annotations

import json
import os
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


class FeishuBitableAdapter(DemandAdapter):
    """Read and mutate demands backed by a Feishu Bitable (多维表格) table."""

    def __init__(
        self,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
        app_token: str | None = None,
        table_id: str | None = None,
        base_url: str = "https://open.feishu.cn",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.app_id = app_id or os.environ.get("FEISHU_APP_ID", "")
        self.app_secret = app_secret or os.environ.get("FEISHU_APP_SECRET", "")
        self.app_token = app_token or os.environ.get("FEISHU_BITABLE_APP_TOKEN", "")
        self.table_id = table_id or os.environ.get("FEISHU_BITABLE_TABLE_ID", "")
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._token_cache: str | None = None

    def _require_config(self) -> None:
        missing = [
            name
            for name, val in (
                ("FEISHU_APP_ID", self.app_id),
                ("FEISHU_APP_SECRET", self.app_secret),
                ("FEISHU_BITABLE_APP_TOKEN", self.app_token),
                ("FEISHU_BITABLE_TABLE_ID", self.table_id),
            )
            if not val
        ]
        if missing:
            raise DemandConfigError(
                "Missing Feishu Bitable env settings: "
                + ", ".join(missing)
                + ". Configure them in .env or pass explicitly."
            )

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
        self._require_config()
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

    def _record_to_item(self, record: dict[str, Any]) -> dict[str, Any]:
        fields = record.get("fields") or {}
        mapped: dict[str, Any] = {"external_id": record.get("record_id")}
        for col, val in fields.items():
            key = ZH_TO_KEY.get(col) or (col if col in KEY_TO_ZH else None)
            if not key or key == "external_id":
                continue
            if isinstance(val, list) and val and isinstance(val[0], dict) and "text" in val[0]:
                val = "".join(str(part.get("text", "")) for part in val)
            mapped[key] = val
        return normalize_item(mapped)

    def _item_to_fields(self, item: dict[str, Any]) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for key, zh in FEISHU_COLUMNS:
            if key == "external_id":
                continue
            val = item.get(key)
            if key == "source_hints":
                fields[zh] = "; ".join(val or [])
            elif key == "demand_edges":
                if val is not None:
                    fields[zh] = int(val)
            else:
                fields[zh] = "" if val is None else str(val)
        return fields

    def _fetch_all_records(self) -> list[dict[str, Any]]:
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
                if (rec.get("fields") or {}).get(KEY_TO_ZH["demand_id"]) or (rec.get("fields") or {}).get("demand_id"):
                    items.append(self._record_to_item(rec))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
            if not page_token:
                break
        return items

    def _update_record(self, record_id: str, item: dict[str, Any]) -> dict[str, Any]:
        token = self._get_token()
        resp = self._http_json(
            "PUT",
            f"/open-apis/bitable/v1/apps/{self.app_token}/tables/{self.table_id}/records/{record_id}",
            body={"fields": self._item_to_fields(item)},
            token=token,
        )
        rec = (resp.get("data") or {}).get("record")
        return self._record_to_item(rec) if rec else item

    def list_demands(
        self,
        *,
        status: str | None = None,
        domain: str | None = None,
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
            if priority and item["priority"] != priority:
                continue
            if assignee and item.get("assignee") != assignee:
                continue
            results.append(item)
            if limit is not None and len(results) >= limit:
                break
        return results

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        for item in self._fetch_all_records():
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
        now = utc_now()
        item = self.get_demand(demand_id)
        cur_status = item["status"]
        if not force:
            if cur_status == "claimed" and not is_lease_expired(item, now) and item.get("assignee") != assignee:
                raise DemandConflictError(
                    f"{demand_id} is actively claimed by {item.get('assignee')} until {item.get('lease_until')}"
                )
            if cur_status not in ("open", "claimed", "blocked"):
                raise DemandConflictError(f"{demand_id} has status '{cur_status}'; use --force to override")
        now_str = format_utc(now)
        item["status"] = "claimed"
        item["assignee"] = assignee.strip()
        item["claimed_at"] = now_str
        item["lease_until"] = compute_lease_until(lease_hours, now)
        item["updated_at"] = now_str
        return self._update_record(str(item["external_id"]), item)

    def heartbeat_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
    ) -> dict[str, Any]:
        now = utc_now()
        item = self.get_demand(demand_id)
        if item["status"] != "claimed":
            raise DemandConflictError(f"{demand_id} is '{item['status']}', not claimed")
        if item.get("assignee") != assignee:
            raise DemandConflictError(f"{demand_id} is claimed by {item.get('assignee')}, not {assignee}")
        item["lease_until"] = compute_lease_until(lease_hours, now)
        item["updated_at"] = format_utc(now)
        return self._update_record(str(item["external_id"]), item)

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
        return self._update_record(str(item["external_id"]), item)
