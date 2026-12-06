"""Feishu Bitable / Form Demand Board adapter supporting lark-cli Keychain and Open API."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from time import monotonic, sleep
from typing import Any

from .base import (
    assert_claimable,
    assert_close_holder,
    close_fields,
    close_snapshot,
    FEISHU_COLUMNS,
    DemandAdapter,
    DemandConfigError,
    DemandConflictError,
    DemandError,
    DemandEffectUnknownError,
    DemandNotFoundError,
    compute_lease_until,
    effective_status,
    format_utc,
    normalize_item,
    utc_now,
)

KEY_TO_ZH = {k: zh for k, zh in FEISHU_COLUMNS}
ZH_TO_KEY = {zh: k for k, zh in FEISHU_COLUMNS}
ZH_TO_KEY["交付形态"] = "deliverable_type"
PACKAGE_MANAGED_ERROR = "This demand belongs to the central Packages workflow. Use its original package."
SCENARIO_MODE_ERROR = "This demand is assigned to work_mode=scenario_package. Claim it through the central Packages workflow."
CLAIM_CONFIRM_SECONDS = 1.0
TOKEN_REFRESH_LEAD_SECONDS = 5 * 60
TOKEN_REJECTED_CODES = frozenset({99991663, 99991665})
RecordFilter = tuple[str, str, str]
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


class _TenantTokenRejected(DemandError):
    """Feishu explicitly rejected the supplied tenant token."""


class _TransientReadError(DemandError):
    """Transient read failure safe for bounded backoff retry."""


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


def _is_package_managed(fields: dict[str, Any]) -> bool:
    for column in ("中央调度包号", "承接包号", "coordination_json", "member_json"):
        value = _unwrap_cell(fields.get(column))
        if isinstance(value, str):
            value = value.strip()
        if value:
            return True
    return False


def _extract_work_mode_cell(fields: dict[str, Any]) -> str | None:
    for column in ("工作模式", "建议工作模式", "work_mode"):
        value = _unwrap_cell(fields.get(column))
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_release_stage_cell(fields: dict[str, Any]) -> str | None:
    for column in ("建议执行波次", "release_stage"):
        value = _unwrap_cell(fields.get(column))
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _non_atomic_mode(fields: dict[str, Any]) -> str | None:
    mode = _extract_work_mode_cell(fields)
    if not mode:
        return None
    low = mode.strip().lower()
    if low in ("atomic_card", "atomic", "single_card", "single-card", "原子单卡", "单卡", "单卡流水线"):
        return None
    return mode


def _mode_conflict_error(mode: str) -> str:
    if mode == "scenario_package":
        return SCENARIO_MODE_ERROR
    return f"This demand is gated by work_mode={mode} and excluded from single-card claim."


def _record_page(response: dict[str, Any], transport: str) -> dict[str, Any]:
    page = response.get("data")
    if not isinstance(page, dict) or type(page.get("has_more", False)) is not bool:
        raise DemandError(f"Feishu {transport} returned an invalid record page")
    return page


DEFAULT_TIMEOUT_SECONDS = 45.0
DEFAULT_READ_RETRIES = 3
DEFAULT_RETRY_BACKOFF_SECONDS = 2.0


def _resolve_timeout_seconds(explicit: float | None) -> float:
    if explicit is not None:
        return float(explicit)
    raw = (os.environ.get("FEISHU_TIMEOUT_SECONDS") or "").strip()
    if raw:
        try:
            parsed = float(raw)
        except ValueError as exc:
            raise DemandConfigError(f"Invalid FEISHU_TIMEOUT_SECONDS value: {raw!r}") from exc
        if parsed <= 0:
            raise DemandConfigError("FEISHU_TIMEOUT_SECONDS must be positive")
        return parsed
    return DEFAULT_TIMEOUT_SECONDS


def _resolve_read_retries(explicit: int | None) -> int:
    if explicit is not None:
        return max(1, int(explicit))
    raw = (os.environ.get("FEISHU_READ_RETRIES") or "").strip()
    if raw:
        try:
            parsed = int(raw)
        except ValueError as exc:
            raise DemandConfigError(f"Invalid FEISHU_READ_RETRIES value: {raw!r}") from exc
        if parsed < 1:
            raise DemandConfigError("FEISHU_READ_RETRIES must be >= 1")
        return parsed
    return DEFAULT_READ_RETRIES


class FeishuBitableAdapter(DemandAdapter):
    """Read and mutate demands backed by a Feishu Bitable (多维表格) table."""

    supports_package_override = True
    requires_verified_readback = True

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
        lark_cli_profile: str | None = None,
        base_url: str = "https://open.feishu.cn",
        timeout_seconds: float | None = None,
        read_retries: int | None = None,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    ) -> None:
        self.app_id = app_id if app_id is not None else os.environ.get("FEISHU_APP_ID", "")
        self.app_secret = app_secret if app_secret is not None else os.environ.get("FEISHU_APP_SECRET", "")
        self.app_token = app_token if app_token is not None else os.environ.get("FEISHU_BITABLE_APP_TOKEN", "")
        self.table_id = table_id if table_id is not None else os.environ.get("FEISHU_BITABLE_TABLE_ID", "")
        self.transport = (transport or os.environ.get("FEISHU_TRANSPORT") or "auto").strip().lower()
        self.lark_cli_bin = lark_cli_bin or os.environ.get("LARK_CLI_BIN") or "lark-cli"
        self.lark_cli_as = (lark_cli_as or os.environ.get("FEISHU_LARK_CLI_AS") or "user").strip()
        self.lark_cli_profile = lark_cli_profile or os.environ.get("FEISHU_LARK_CLI_PROFILE")
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = _resolve_timeout_seconds(timeout_seconds)
        self.read_retries = _resolve_read_retries(read_retries)
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self._token_cache: tuple[str, float] | None = None

    def board_identity(self) -> tuple[str, ...]:
        endpoint = self.base_url if self.base_url != "https://open.feishu.cn" else "feishu"
        return ("feishu", endpoint, self.app_token, self.table_id)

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

    def _run_lark_cli_once(self, cmd: list[str], *, write: bool) -> tuple[dict[str, Any], bool]:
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
            error = DemandEffectUnknownError if write else DemandError
            raise error(f"Feishu lark-cli timed out after {self.timeout_seconds}s") from exc

        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            error = DemandEffectUnknownError if write else DemandError
            stderr = (proc.stderr or "").strip()
            if "token storage is not writable" in stderr.lower():
                raise error(f"Feishu lark-cli exited {proc.returncode}: user token refresh could not write its credential store")
            try:
                diagnostic = json.loads(stderr)
            except ValueError:
                diagnostic = None
            details = diagnostic.get("error") if isinstance(diagnostic, dict) else None
            if isinstance(details, dict) and type(details.get("code")) is int:
                raise error(f"Feishu lark-cli exited {proc.returncode}: API error {details['code']}")
            raise error(f"Feishu lark-cli exited {proc.returncode} without a response")
        try:
            payload = json.loads(raw_out)
            if not isinstance(payload, dict):
                raise ValueError("Expected a Feishu response object")
        except ValueError as exc:
            error = DemandEffectUnknownError if write else DemandError
            raise error("Invalid JSON from Feishu lark-cli") from exc
        if not payload.get("ok"):
            err = payload.get("error") or {}
            msg = err.get("message") or json.dumps(err, ensure_ascii=False)
            error = DemandError
            if write and (err.get("type") in {"api_error", "network_error"} and not err.get("code")):
                error = DemandEffectUnknownError
            transient = not write and (
                err.get("type") in {"api_error", "network_error"}
                or err.get("code") in {429, 500, 502, 503, 504, 99991400}
            )
            raise _TransientReadError(f"Feishu lark-cli error: {msg}") if transient else error(f"Feishu lark-cli error: {msg}")
        if proc.returncode != 0:
            error = DemandEffectUnknownError if write else DemandError
            raise error(f"Feishu lark-cli exited {proc.returncode}")
        return payload, False

    def _run_lark_cli(self, args: list[str], *, write: bool = False) -> dict[str, Any]:
        cmd = [self.lark_cli_bin, *args]
        if self.lark_cli_profile:
            cmd.extend(["--profile", self.lark_cli_profile])
        attempts = 1 if write else self.read_retries
        for attempt in range(attempts):
            try:
                payload, _ = self._run_lark_cli_once(cmd, write=write)
                return payload
            except _TransientReadError as exc:
                if write or attempt + 1 >= attempts:
                    raise DemandError(str(exc)) from exc
            except DemandError as exc:
                # Never retry writes or non-transient binary invocation errors.
                msg = str(exc)
                is_transient = (
                    not write
                    and not msg.startswith(f"Failed to invoke `{self.lark_cli_bin}`")
                    and (
                        "timed out" in msg
                        or "without a response" in msg
                        or "exited " in msg
                    )
                )
                if not is_transient or attempt + 1 >= attempts:
                    raise
            if self.retry_backoff_seconds > 0:
                sleep(self.retry_backoff_seconds * (2 ** attempt))
        raise DemandError("Feishu lark-cli read failed")

    def refresh_user_for_record(self, table_id: str, record_id: str) -> None:
        """Let the configured user CLI refresh on a host-owned read of the original row."""
        if self.lark_cli_as != "user" or self._resolve_transport() != "lark-cli":
            return
        command = [self.lark_cli_bin, "auth", "status", "--json"]
        if self.lark_cli_profile:
            command.extend(["--profile", self.lark_cli_profile])
        result = subprocess.run(command, capture_output=True, text=True, timeout=self.timeout_seconds)
        if result.returncode:
            return
        status = json.loads(result.stdout)
        if status["identities"]["user"]["status"] == "needs_refresh":
            self._run_lark_cli(["base", "+record-get", "--as", "user", "--base-token", self.app_token,
                                "--table-id", table_id, "--record-id", record_id, "--format", "json"])

    def _http_json_once(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        token: str | None = None,
        is_write: bool,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("Expected a Feishu response object")
        except urllib.error.HTTPError as exc:
            if token and exc.code in (400, 401, 403) and exc.fp is not None:
                try:
                    rejection = json.loads(exc.read(65536))
                except (ValueError, OSError):
                    rejection = None
                if isinstance(rejection, dict) and rejection.get("code") in TOKEN_REJECTED_CODES:
                    raise _TenantTokenRejected(f"Feishu API error {rejection['code']}: {rejection.get('msg')}") from exc
            if is_write:
                error = DemandEffectUnknownError if exc.code >= 500 else DemandError
                raise error(f"Feishu API returned HTTP {exc.code} for {method}") from exc
            if exc.code == 429 or exc.code >= 500:
                raise _TransientReadError(f"Feishu API returned HTTP {exc.code} for {method}") from exc
            raise DemandError(f"Feishu API returned HTTP {exc.code} for {method}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            if is_write:
                raise DemandEffectUnknownError(f"Feishu API {method} failed: {type(exc).__name__}") from exc
            if isinstance(exc, ValueError):
                raise DemandError(f"Feishu API {method} failed: {type(exc).__name__}") from exc
            raise _TransientReadError(f"Feishu API {method} failed: {type(exc).__name__}") from exc
        if payload.get("code", 0) != 0:
            code = payload["code"]
            if token and code in TOKEN_REJECTED_CODES:
                raise _TenantTokenRejected(f"Feishu API error {code}: {payload.get('msg')}")
            if not is_write and code == 99991400:
                raise _TransientReadError(f"Feishu API error {code}: {payload.get('msg')}")
            raise DemandError(f"Feishu API error {code}: {payload.get('msg')}")
        return payload

    def _http_json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        token: str | None = None,
        write: bool | None = None,
    ) -> dict[str, Any]:
        is_write = (
            method == "PUT" or (method == "POST" and "/tenant_access_token/" not in path)
        ) if write is None else write
        attempts = 1 if is_write else self.read_retries
        for attempt in range(attempts):
            try:
                return self._http_json_once(method, path, body=body, token=token, is_write=is_write)
            except _TransientReadError as exc:
                if is_write or attempt + 1 >= attempts:
                    raise DemandError(str(exc)) from exc
            if self.retry_backoff_seconds > 0:
                sleep(self.retry_backoff_seconds * (2 ** attempt))
        raise DemandError(f"Feishu API {method} failed")

    def _get_token(self) -> str:
        self._resolve_transport()
        now = monotonic()
        cached = self._token_cache
        if cached and now < cached[1]:
            return cached[0]
        payload = self._http_json(
            "POST",
            "/open-apis/auth/v3/tenant_access_token/internal",
            body={"app_id": self.app_id, "app_secret": self.app_secret},
        )
        token = payload.get("tenant_access_token")
        if not isinstance(token, str) or not token:
            raise DemandError("Feishu API returned empty tenant_access_token")
        expire = payload.get("expire")
        self._token_cache = None
        if type(expire) is int and expire > 0:
            self._token_cache = (token, now + expire - min(TOKEN_REFRESH_LEAD_SECONDS, expire / 2))
        return token

    def _api_json(self, method, path, *, body=None, write=False, idempotent=False):
        for attempt in range(2):
            token = self._get_token()
            try:
                return self._http_json(method, path, body=body, token=token, write=write)
            except _TenantTokenRejected as exc:
                cached = self._token_cache
                if cached and cached[0] == token:
                    self._token_cache = None
                if attempt or (write and not idempotent):
                    raise DemandError(str(exc)) from exc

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
        mode = _extract_work_mode_cell(fields)
        if mode is not None:
            mapped["work_mode"] = mode
        stage = _extract_release_stage_cell(fields)
        if stage is not None:
            mapped["release_stage"] = stage
        return normalize_item(mapped)

    def _item_to_fields(self, updates: dict[str, Any], *, transport: str) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if value is not None and key in SELECT_FIELDS:
                value = [str(value)] if transport == "lark-cli" else str(value)
            fields[KEY_TO_ZH[key]] = value
        return fields

    def _fetch_via_lark_cli(
        self, table_id: str, filters: tuple[RecordFilter, ...]
    ) -> list[tuple[str | None, dict[str, Any]]]:
        items: list[tuple[str | None, dict[str, Any]]] = []
        offset = 0
        seen_ids: set[str] = set()
        filter_json = (
            json.dumps({"logic": "or" if len(filters) > 1 else "and", "conditions": filters}, ensure_ascii=False)
            if filters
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
                table_id,
                "--format",
                "json",
                "--limit",
                "10" if filter_json else "200",
            ]
            if filter_json:
                args.extend(["--filter-json", filter_json])
            if offset:
                args.extend(["--offset", str(offset)])
            try:
                response = self._run_lark_cli(args)
            except DemandError as exc:
                if not filters:
                    raise
                columns = ", ".join(dict.fromkeys(field for field, _, _ in filters))
                raise DemandError(f"{exc} (table {table_id}, filter columns: {columns})") from exc
            data = _record_page(response, "lark-cli")
            field_names = data.get("fields")
            rows, record_ids = data.get("data"), data.get("record_id_list")
            if rows is None and record_ids == [] and data.get("has_more") is False:
                rows = []
            if record_ids is None and rows == []:
                record_ids = []
            if (not isinstance(rows, list) or not isinstance(record_ids, list) or len(record_ids) != len(rows)
                    or any(not isinstance(rec_id, str) or not rec_id for rec_id in record_ids)):
                raise DemandError("Feishu lark-cli returned an invalid record page")
            if len(set(record_ids)) != len(record_ids) or seen_ids.intersection(record_ids):
                raise DemandError("Feishu lark-cli returned a repeated record during pagination")
            seen_ids.update(record_ids)
            if rows and (not isinstance(field_names, list) or not field_names
                         or any(not isinstance(name, str) or not name for name in field_names)
                         or len(set(field_names)) != len(field_names)):
                raise DemandError("Feishu lark-cli returned invalid record field names")
            for rec_id, row in zip(record_ids, rows):
                if not isinstance(row, list) or len(row) > len(field_names):
                    raise DemandError("Feishu lark-cli returned an invalid record row")
                items.append((rec_id, dict(zip(field_names, row))))
            if not data.get("has_more"):
                break
            if not rows:
                raise DemandError("Feishu lark-cli reported more records without a page of rows")
            offset += len(rows)
        return items

    def raw_records(
        self, table_id: str, *, demand_id: str | None = None, filters: tuple[RecordFilter, ...] = ()
    ) -> list[tuple[str | None, dict[str, Any]]]:
        if demand_id is not None:
            filters = ((KEY_TO_ZH["demand_id"], "==", demand_id),)
        mode = self._resolve_transport()
        if mode == "lark-cli":
            return self._fetch_via_lark_cli(table_id, filters)

        path = self.record_path(table_id)
        body = None
        if filters:
            path += "/search"
            operators = {"==": "is", "intersects": "contains"}
            body = {"filter": {
                "conjunction": "or" if len(filters) > 1 else "and",
                "conditions": [{"field_name": field, "operator": operators[operator], "value": [value]}
                               for field, operator, value in filters],
            }}
        items: list[tuple[str | None, dict[str, Any]]] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        seen_ids: set[str] = set()
        while True:
            query = {"page_size": "100"}
            if page_token:
                query["page_token"] = page_token
            qs = urllib.parse.urlencode(query)
            resp = self._api_json("POST" if body is not None else "GET", f"{path}?{qs}", body=body)
            data = _record_page(resp, "API")
            records = data.get("items")
            if records is None and data.get("total") == 0 and data.get("has_more") is False:
                records = []
            if not isinstance(records, list):
                raise DemandError("Feishu API returned an invalid record page")
            for rec in records:
                record_id = rec.get("record_id") if isinstance(rec, dict) else None
                if not isinstance(record_id, str) or not record_id or not isinstance(rec.get("fields"), dict):
                    raise DemandError("Feishu API returned an invalid record row")
                if record_id in seen_ids:
                    raise DemandError("Feishu API returned a repeated record during pagination")
                seen_ids.add(record_id)
                items.append((record_id, rec["fields"]))
            if not data.get("has_more"):
                break
            page_token = data.get("page_token")
            if not isinstance(page_token, str) or not page_token or page_token in seen_tokens:
                raise DemandError("Feishu API reported more records without a new page token")
            seen_tokens.add(page_token)
        return items

    def _demand_records(self, *, demand_id: str | None = None) -> list[tuple[str | None, dict[str, Any]]]:
        records = (self.raw_records(self.table_id, demand_id=demand_id) if demand_id is not None
                   else self.raw_records(self.table_id))
        return [
            (record, fields) for record, fields in records
            if fields.get(KEY_TO_ZH["demand_id"]) or fields.get("demand_id")
        ]

    def patch_fields(self, table_id: str, record_id: str, fields: dict[str, Any]) -> None:
        if self._resolve_transport() == "lark-cli":
            self._run_lark_cli(
                ["base", "+record-upsert", "--as", self.lark_cli_as,
                 "--base-token", self.app_token, "--table-id", table_id,
                 "--record-id", record_id, "--json", json.dumps(fields, ensure_ascii=False)],
                write=True,
            )
        else:
            self._api_json("PUT", self.record_path(table_id) + f"/{record_id}", body={"fields": fields}, write=True)

    def record_path(self, table_id: str) -> str:
        return f"/open-apis/bitable/v1/apps/{self.app_token}/tables/{table_id}/records"

    def _field_definitions(self, table_id: str):
        path = self.record_path(table_id).removesuffix("/records") + "/fields"
        query = {"page_size": 100}
        seen = set()
        while True:
            if self._resolve_transport() == "lark-cli":
                response = self._run_lark_cli(["api", "GET", path, "--as", self.lark_cli_as,
                                               "--params", json.dumps(query)])
            else:
                response = self._api_json("GET", path + "?" + urllib.parse.urlencode(query))
            data = response.get("data") or {}
            items = data.get("items")
            if not isinstance(items, list) or not isinstance(data.get("has_more"), bool):
                raise DemandError("Incomplete Feishu field catalogue")
            for field in items:
                if not isinstance(field, dict) or not field.get("field_name"):
                    raise DemandError("Invalid Feishu field definition")
                yield field
            if not data["has_more"]:
                return
            token = data.get("page_token")
            if not items or not isinstance(token, str) or not token or token in seen:
                raise DemandError("Incomplete Feishu field pagination")
            seen.add(token)
            query["page_token"] = token

    def require_auto_number(self, table_id: str, name: str) -> None:
        if any(field["field_name"] == name and field.get("type") == 1005
               for field in self._field_definitions(table_id)):
            return
        raise DemandConfigError(f"Configure {name} as a numeric Feishu automatic number")

    def require_readable_fields(self, table_id, names):
        missing = set(names)
        for field in self._field_definitions(table_id):
            missing.discard(field["field_name"])
            if not missing:
                return
        raise DemandConfigError(f"Cannot verify shared writer authority on table {table_id}. "
                                f"Fields unavailable to this identity: {', '.join(sorted(missing))}.")

    def create_fields(self, table_id: str, fields: dict[str, Any], token: str) -> None:
        query = urllib.parse.urlencode({"client_token": token})
        path = self.record_path(table_id)
        if self._resolve_transport() == "lark-cli":
            self._run_lark_cli(["api", "POST", path, "--as", self.lark_cli_as,
                                "--params", json.dumps({"client_token": token}),
                                "--data", json.dumps({"fields": fields}, ensure_ascii=False)], write=True)
        else:
            self._api_json("POST", path + "?" + query, body={"fields": fields}, write=True, idempotent=bool(token))

    def _update_record(
        self,
        item: dict[str, Any],
        updates: dict[str, Any],
        *,
        cas_operation: str | None = None,
        expected_assignee: str | None = None,
        allow_package_override: bool = False,
    ) -> dict[str, Any]:
        mode = self._resolve_transport()
        record_id = item.get("external_id")
        if not record_id:
            raise DemandConflictError("Feishu row has no physical record ID")
        fields = self._item_to_fields(updates, transport=mode)
        self.patch_fields(self.table_id, record_id, fields)
        observed = self._verify_update(
            item, updates, cas_operation, expected_assignee, allow_package_override=allow_package_override
        )
        if cas_operation == "claim":
            # A writer already in flight can still overwrite the immediate readback.
            sleep(CLAIM_CONFIRM_SECONDS)
            observed = self._verify_update(
                item, updates, cas_operation, expected_assignee, allow_package_override=allow_package_override
            )
        return observed

    def _verify_update(
        self,
        item,
        updates,
        cas_operation,
        expected_assignee,
        *,
        allow_package_override: bool = False,
    ):
        try:
            observed, observed_fields = self._get_demand_record(item["demand_id"])
        except DemandError as exc:
            raise DemandEffectUnknownError(f"Feishu write has no independent readback: {exc}") from exc
        if cas_operation == "claim":
            if not allow_package_override:
                if _is_package_managed(observed_fields):
                    raise DemandConflictError(PACKAGE_MANAGED_ERROR)
                gated_mode = _non_atomic_mode(observed_fields)
                if gated_mode is not None:
                    raise DemandConflictError(_mode_conflict_error(gated_mode))
            actual_status = observed.get("status")
            actual_assignee = (observed.get("assignee") or "").strip()
            actual_claimed_at = observed.get("claimed_at")
            if (
                actual_status != "claimed"
                or actual_assignee != updates["assignee"]
                or (actual_claimed_at and actual_claimed_at != updates["claimed_at"])
            ):
                raise DemandConflictError(
                    f"CAS readback conflict on {item['demand_id']}: expected claimed by '{updates['assignee']}' "
                    f"at {updates['claimed_at']}, but live Feishu board shows status='{actual_status}', "
                    f"assignee='{actual_assignee}', claimed_at='{actual_claimed_at}'."
                )
        elif cas_operation == "heartbeat":
            actual_status = observed.get("status")
            actual_assignee = (observed.get("assignee") or "").strip()
            if actual_status != "claimed" or actual_assignee != (expected_assignee or ""):
                raise DemandConflictError(
                    f"CAS readback conflict on {item['demand_id']} heartbeat: expected claimed by '{expected_assignee}', "
                    f"but live Feishu board shows status='{actual_status}', assignee='{actual_assignee}'."
                )
        if observed.get("external_id") != item.get("external_id") or any(observed.get(k) != v for k, v in updates.items()):
            raise DemandEffectUnknownError("Feishu write differs from independent readback")
        return observed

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
        include_package_managed: bool | None = None,
        _records: list[tuple[str | None, dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        if include_package_managed is None:
            include_package_managed = status != "open"
        now = utc_now()
        results: list[dict[str, Any]] = []
        records = self._demand_records() if _records is None else _records
        for record_id, fields in records:
            if not include_package_managed and (_is_package_managed(fields) or _non_atomic_mode(fields) is not None):
                continue
            item = self._fields_dict_to_item(record_id, fields)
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

    def list_demands_with_context(self, **filters: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        records = self._demand_records()
        return self.list_demands(_records=records, **filters), self.list_demands(_records=records, include_expired=True)

    def get_demand_package_meta(self, demand_id: str) -> dict[str, Any]:
        """Return raw Feishu package coordination metadata for live close verification."""
        _item, fields = self._get_demand_record(demand_id)
        pkg_id = ""
        rev = None
        for col in ("中央调度包号", "承接包号"):
            val = _unwrap_cell(fields.get(col))
            if isinstance(val, str) and val.strip():
                pkg_id = val.strip()
                break
        if isinstance(fields.get("分配版次"), (int, float)):
            rev = int(fields["分配版次"])
        for jcol in ("coordination_json", "member_json"):
            raw = _unwrap_cell(fields.get(jcol))
            if isinstance(raw, str) and raw.strip():
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    if not pkg_id and isinstance(parsed.get("package_id"), str):
                        pkg_id = parsed["package_id"].strip()
                    if rev is None and isinstance(parsed.get("assignment_revision"), int):
                        rev = parsed["assignment_revision"]
        return {"package_id": pkg_id or None, "assignment_revision": rev}

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        return self._get_demand_record(demand_id)[0]

    def _get_demand_record(self, demand_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        records = self._demand_records(demand_id=demand_id)
        matches = []
        for record_id, fields in records:
            item = self._fields_dict_to_item(record_id, fields)
            if item["demand_id"] == demand_id:
                matches.append((item, fields))
        if len(matches) > 1:
            raise DemandConflictError(f"Multiple Feishu rows use demand ID {demand_id}")
        if not matches:
            raise DemandNotFoundError(f"Demand not found: {demand_id}")
        return matches[0]

    def is_package_managed_demand(self, demand_id: str) -> bool:
        try:
            _, fields = self._get_demand_record(demand_id)
        except DemandNotFoundError:
            return False
        return _is_package_managed(fields) or _non_atomic_mode(fields) is not None

    def get_single_card_guard_reason(self, demand_id: str) -> str | None:
        _, fields = self._get_demand_record(demand_id)
        if _is_package_managed(fields):
            return PACKAGE_MANAGED_ERROR
        gated_mode = _non_atomic_mode(fields)
        if gated_mode is not None:
            return _mode_conflict_error(gated_mode)
        return None

    def _get_unmanaged_demand(self, demand_id: str, *, allow_package_override: bool = False) -> dict[str, Any]:
        item, fields = self._get_demand_record(demand_id)
        if not allow_package_override:
            if _is_package_managed(fields):
                raise DemandConflictError(PACKAGE_MANAGED_ERROR)
            gated_mode = _non_atomic_mode(fields)
            if gated_mode is not None:
                raise DemandConflictError(_mode_conflict_error(gated_mode))
        return item

    def claim_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
        force: bool = False,
        allow_package_override: bool = False,
    ) -> dict[str, Any]:
        if not assignee or not assignee.strip():
            raise ValueError("assignee must not be empty")
        expected_assignee = assignee.strip()
        item = self._get_unmanaged_demand(demand_id, allow_package_override=allow_package_override)
        assert_claimable(item, expected_assignee, utc_now(), force=force)
        if self._get_unmanaged_demand(demand_id, allow_package_override=allow_package_override) != item:
            raise DemandConflictError(f"{demand_id} changed before claim; read the current card before retrying")
        now = utc_now()
        now_str = now.isoformat(timespec="microseconds").replace("+00:00", "Z")
        return self._update_record(
            item,
            {
                "status": "claimed", "assignee": expected_assignee, "claimed_at": now_str,
                "lease_until": compute_lease_until(lease_hours, now), "updated_at": now_str,
            },
            cas_operation="claim",
            allow_package_override=allow_package_override,
        )

    def heartbeat_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
        allow_package_override: bool = False,
    ) -> dict[str, Any]:
        expected_assignee = assignee.strip()
        now = utc_now()
        item = self._get_unmanaged_demand(demand_id, allow_package_override=allow_package_override)
        if item["status"] != "claimed":
            raise DemandConflictError(f"{demand_id} is '{item['status']}', not claimed")
        if (item.get("assignee") or "").strip() != expected_assignee:
            raise DemandConflictError(f"{demand_id} is claimed by {item.get('assignee')}, not {expected_assignee}")
        return self._update_record(
            item,
            {
                "lease_until": compute_lease_until(lease_hours, now), "updated_at": format_utc(now),
            },
            cas_operation="heartbeat",
            expected_assignee=expected_assignee,
        )

    def release_demand(
        self,
        demand_id: str,
        assignee: str | None = None,
        *,
        force: bool = False,
        allow_package_override: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        item = self._get_unmanaged_demand(demand_id, allow_package_override=allow_package_override)
        if not force and item.get("status") not in ("claimed", "open"):
            raise DemandConflictError(
                f"{demand_id} has status '{item.get('status')}'; pass --force to reopen a closed demand"
            )
        if not force and assignee and item.get("assignee") and item.get("assignee") != assignee:
            raise DemandConflictError(f"{demand_id} is claimed by {item.get('assignee')}, not {assignee}")
        return self._update_record(item, {
            "status": "open", "assignee": None, "claimed_at": None,
            "lease_until": None, "updated_at": format_utc(now),
        })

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
        item = self._get_unmanaged_demand(demand_id, allow_package_override=allow_package_override)
        assert_close_holder(
            item, assignee, status=status, result_ref=result_ref,
            allow_unassigned_package_member=bool(allow_package_override),
        )
        if expected is not None and close_snapshot(item) != expected:
            raise DemandConflictError(f"{demand_id} changed before close")
        updates = close_fields(
            status, closed_at=closed_at or format_utc(), assignee=assignee,
            reason_code=reason_code, outcome_summary=outcome_summary,
            result_ref=result_ref, review_id=review_id,
        )
        return self._update_record(item, updates)
