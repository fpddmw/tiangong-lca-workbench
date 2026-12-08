"""Base types and shared helpers for Demand Board adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
import os
import re
from typing import Any

BOARD_SCHEMA = "tiangong-lca-workbench.demand-board.v1"
OUTCOME_SCHEMA = "tiangong-lca-workbench.outcome.v1"

VALID_STATUSES = ("open", "claimed", "draft_for_review", "submitted", "published", "blocked", "abandoned")
CLOSE_STATUSES = ("draft_for_review", "submitted", "published", "blocked", "abandoned")
VALID_PRIORITIES = ("P0", "P1", "P2", "P3")

# Ordered columns for bilingual Feishu Bitable / Form CSV exchange.
FEISHU_COLUMNS: tuple[tuple[str, str], ...] = (
    ("demand_id", "需求ID"),
    ("title", "标题"),
    ("domain", "领域"),
    ("priority", "优先级"),
    ("status", "状态"),
    ("target_type", "对象类型"),
    ("target_ref", "目标UUID@版本"),
    ("demand_edges", "关联缺口边数"),
    ("build_wave", "建设波次"),
    ("closure_status", "闭环类型"),
    ("deliverable_type", "交付目标"),
    ("work_bundle", "工作包分组"),
    ("flow_status", "Flow状态"),
    ("canonical_flow_id", "规范流ID"),
    ("scc_id", "强连通环SCC"),
    ("scope_summary", "范围说明"),
    ("acceptance_criteria", "验收标准"),
    ("source_hints", "来源线索"),
    ("assignee", "认领人"),
    ("claimed_at", "认领时间"),
    ("lease_until", "租约截止"),
    ("reason_code", "阻塞/废弃原因码"),
    ("outcome_summary", "交付/处置摘要"),
    ("result_ref", "产出UUID@版本"),
    ("review_id", "审核单号"),
    ("updated_at", "更新时间"),
    ("external_id", "外部记录ID"),
)


class DemandError(RuntimeError):
    """Base error for demand board operations."""


class DemandNotFoundError(DemandError):
    """Raised when a demand_id does not exist on the board."""


class DemandConflictError(DemandError):
    """Raised when claiming or modifying a demand violates lease/assignee state."""


class DemandConfigError(DemandError):
    """Raised when an adapter lacks required environment or path configuration."""


OPERATOR_HANDLE_RE = re.compile(r"^[a-z][a-z0-9._-]{1,23}$")
ASSIGNEE_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
ASSET_USERNAME_RE = re.compile(r"^[a-z]\d{4,}$")
RESERVED_OPERATOR_HANDLES = frozenset({
    "local-operator",
    "operator",
    "admin",
    "administrator",
    "root",
    "user",
    "guest",
    "owner",
    "worker",
    "agent",
    "bot",
    "system",
    "ci",
    "test",
    "tester",
    "demo",
    "pilot",
    "default",
    "anonymous",
    "unknown",
    "temp",
    "tmp",
    "your-name",
    "your_name",
    "changeme",
    "todo",
})
DISALLOWED_OPERATOR_PREFIXES = (
    "auto-",
    "worker-",
    "batch-",
    "bot-",
    "agent-",
    "nat-w",
    "beta-",
    "test-",
    "ci-",
    "tmp-",
    "local-",
    "replace_with_",
)


def validate_operator_handle(value: str) -> str:
    """Validate and return a canonical lowercase personal operator handle."""
    if not isinstance(value, str):
        raise DemandConfigError("DEMAND_ASSIGNEE must be a lowercase personal handle string (e.g. 'alice', 'zhangsan').")
    handle = value.strip()
    if not handle or "<" in handle or ">" in handle or not OPERATOR_HANDLE_RE.fullmatch(handle):
        raise DemandConfigError(
            f"Invalid operator handle {value!r}. Set DEMAND_ASSIGNEE to a lowercase personal handle "
            "matching ^[a-z][a-z0-9._-]{{1,23}}$ (e.g. 'alice', 'zhangsan')."
        )
    if (
        handle in RESERVED_OPERATOR_HANDLES
        or handle.startswith(DISALLOWED_OPERATOR_PREFIXES)
        or ASSET_USERNAME_RE.fullmatch(handle)
    ):
        raise DemandConfigError(
            f"Invalid operator handle {handle!r}: looks like a placeholder, OS/asset username, or invented worker/batch name. "
            "Use your lowercase personal handle (e.g. 'alice', 'zhangsan') in DEMAND_ASSIGNEE."
        )
    return handle


def validate_assignee_value(value: str) -> str:
    """Validate an assignee string ('<handle>' or '<handle>/<tag>')."""
    if not isinstance(value, str):
        raise DemandConfigError("Assignee must be a non-empty string.")
    raw = value.strip()
    if "/" not in raw:
        return validate_operator_handle(raw)
    parts = raw.split("/")
    if len(parts) != 2:
        raise DemandConfigError(f"Invalid assignee {value!r}: expected '<handle>' or '<handle>/<tag>'.")
    base = validate_operator_handle(parts[0])
    tag = parts[1].strip()
    if not tag or not ASSIGNEE_TAG_RE.fullmatch(tag):
        raise DemandConfigError(
            f"Invalid assignee tag in {value!r}: suffix after '/' must match ^[a-z0-9][a-z0-9._-]{{0,31}}$."
        )
    return f"{base}/{tag}"


def resolve_operator_assignee(
    explicit: str | None,
    *,
    configured: str | None,
    is_remote: bool,
    allow_foreign: bool = False,
    optional_when_local_unconfigured: bool = False,
) -> str | None:
    """Resolve and enforce the board assignee against DEMAND_ASSIGNEE."""
    exp = explicit.strip() if isinstance(explicit, str) and explicit.strip() else None
    cfg_raw = configured.strip() if isinstance(configured, str) and configured.strip() else None

    if cfg_raw is not None:
        cfg = validate_operator_handle(cfg_raw)
        if exp is None:
            return cfg
        if allow_foreign:
            return exp
        if exp == cfg:
            return cfg
        if "/" in exp:
            parts = exp.split("/")
            if len(parts) == 2 and parts[0] == cfg and parts[1] and ASSIGNEE_TAG_RE.fullmatch(parts[1]):
                return exp
        raise DemandConflictError(
            f"The supplied assignee ({exp!r}) differs from this Workbench operator ({cfg!r}). "
            f"Omit --assignee, use '{cfg}/<tag>', or pass --allow-foreign-assignee."
        )

    if is_remote:
        if allow_foreign and exp is not None:
            return exp
        raise DemandConfigError(
            "DEMAND_ASSIGNEE is not configured in .env (required for remote demand boards; "
            "refusing to fall back to OS username or ad-hoc worker names). "
            "Run 'python3 bin/setup_local.py --init --assignee <your-handle>' or set DEMAND_ASSIGNEE=<your-handle> in .env."
        )

    if exp is not None:
        return exp
    if optional_when_local_unconfigured:
        return None
    return os.environ.get("USER") or os.environ.get("USERNAME") or "local-operator"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_utc(dt: datetime | None = None) -> str:
    value = (dt or utc_now()).astimezone(timezone.utc).replace(microsecond=0)
    return value.isoformat().replace("+00:00", "Z")


def parse_utc(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def compute_lease_until(hours: float, now: datetime | None = None) -> str:
    if hours <= 0:
        raise ValueError("lease hours must be positive")
    base = now or utc_now()
    return format_utc(base + timedelta(hours=hours))


def is_lease_expired(item: dict[str, Any], now: datetime | None = None) -> bool:
    if item.get("status") != "claimed":
        return False
    lease = parse_utc(item.get("lease_until"))
    if lease is None:
        return False
    return lease <= (now or utc_now())


def effective_status(item: dict[str, Any], now: datetime | None = None) -> str:
    if is_lease_expired(item, now):
        return "open"
    return str(item.get("status") or "open")


def normalize_item(raw: dict[str, Any]) -> dict[str, Any]:
    hints = raw.get("source_hints")
    if hints is None:
        hints_list: list[str] = []
    elif isinstance(hints, str):
        hints_list = [part.strip() for part in hints.split(";") if part.strip()]
    else:
        hints_list = [str(part).strip() for part in hints if str(part).strip()]

    edges = raw.get("demand_edges")
    if edges in ("", None):
        edges_val = None
    else:
        edges_val = int(edges)

    topo = raw.get("topo_level")
    if topo in ("", None):
        topo_val = None
    else:
        topo_val = int(topo)

    item = {
        "demand_id": str(raw["demand_id"]).strip(),
        "title": str(raw.get("title") or "").strip(),
        "domain": str(raw.get("domain") or "general").strip(),
        "priority": str(raw.get("priority") or "P2").strip(),
        "status": str(raw.get("status") or "open").strip(),
        "target_type": str(raw.get("target_type") or "process").strip(),
        "target_ref": str(raw.get("target_ref") or "").strip(),
        "demand_edges": edges_val,
        "canonical_flow_id": (str(raw["canonical_flow_id"]).strip() or None) if raw.get("canonical_flow_id") else None,
        "build_wave": (str(raw["build_wave"]).strip() or None) if raw.get("build_wave") else None,
        "closure_status": (str(raw["closure_status"]).strip() or None) if raw.get("closure_status") else None,
        "deliverable_type": (str(raw["deliverable_type"]).strip() or None) if raw.get("deliverable_type") else None,
        "work_bundle": (str(raw["work_bundle"]).strip() or None) if raw.get("work_bundle") else None,
        "flow_status": (str(raw["flow_status"]).strip() or None) if raw.get("flow_status") else None,
        "scc_id": (str(raw["scc_id"]).strip() or None) if raw.get("scc_id") else None,
        "topo_level": topo_val,
        "scope_summary": str(raw.get("scope_summary") or "").strip(),
        "acceptance_criteria": str(raw.get("acceptance_criteria") or "").strip(),
        "source_hints": hints_list,
        "assignee": (str(raw["assignee"]).strip() or None) if raw.get("assignee") else None,
        "claimed_at": raw.get("claimed_at") or None,
        "lease_until": raw.get("lease_until") or None,
        "reason_code": raw.get("reason_code") or None,
        "outcome_summary": raw.get("outcome_summary") or None,
        "result_ref": raw.get("result_ref") or None,
        "review_id": raw.get("review_id") or None,
        "updated_at": raw.get("updated_at") or None,
        "external_id": raw.get("external_id") or None,
    }
    raw_mode = raw.get("work_mode")
    if isinstance(raw_mode, str) and raw_mode.strip():
        item["work_mode"] = raw_mode.strip()
    elif raw_mode is not None:
        item["work_mode"] = str(raw_mode)
    raw_stage = raw.get("release_stage")
    if isinstance(raw_stage, str) and raw_stage.strip():
        item["release_stage"] = raw_stage.strip()
    elif raw_stage is not None:
        item["release_stage"] = str(raw_stage)
    return item


class DemandEffectUnknownError(DemandError):
    """A possibly applied write requires independent readback."""


def close_snapshot(item):
    return {key: item.get(key) for key in (
        "demand_id", "external_id", "updated_at", "status", "assignee", "claimed_at",
        "lease_until", "reason_code", "outcome_summary", "result_ref", "review_id",
    )}


def assert_claimable(item: dict[str, Any], assignee: str, now: datetime, *, force: bool) -> None:
    if force:
        return
    demand_id, status, holder = item["demand_id"], item["status"], item.get("assignee")
    if status == "claimed" and holder != assignee and not is_lease_expired(item, now):
        raise DemandConflictError(f"{demand_id} is actively claimed by {holder} until {item.get('lease_until')}")
    if status == "blocked" and holder != assignee:
        raise DemandConflictError(f"{demand_id} is blocked; only its holder may resume it without --force")
    if status not in ("open", "claimed", "blocked"):
        raise DemandConflictError(f"{demand_id} has terminal status '{status}'; use --force to override")


def assert_close_holder(item, assignee, *, status=None, result_ref=None, allow_unassigned_package_member=False):
    if not assignee or not str(assignee).strip():
        raise DemandConflictError(f"Only the recorded holder can close {item['demand_id']}")
    holder = (item.get("assignee") or "").strip()
    if holder:
        if holder != str(assignee).strip():
            raise DemandConflictError(f"Only the recorded holder can close {item['demand_id']}")
    elif not allow_unassigned_package_member:
        raise DemandConflictError(f"Only the recorded holder can close {item['demand_id']}")
    if status == "draft_for_review":
        if item["status"] in ("submitted", "published"):
            raise DemandConflictError("The card already records a platform outcome")
        if not (item.get("result_ref") if result_ref is None else result_ref.strip()):
            raise DemandConflictError("draft_for_review requires a result reference")


def close_fields(status, *, closed_at, assignee=None, reason_code=None,
                 outcome_summary="", result_ref=None, review_id=None):
    if status not in CLOSE_STATUSES:
        raise ValueError(f"close status must be one of {CLOSE_STATUSES}, got {status!r}")
    fields = {"status": status, "updated_at": closed_at, "lease_until": None}
    for key, value in (("assignee", assignee), ("reason_code", reason_code),
                       ("outcome_summary", outcome_summary), ("result_ref", result_ref),
                       ("review_id", review_id)):
        if value or (key in ("result_ref", "review_id") and value is not None):
            fields[key] = value or None
    return fields


class DemandAdapter(ABC):
    """Abstract interface for external or local Demand Boards."""

    def board_identity(self) -> tuple[str, ...]:
        raise NotImplementedError("Board does not expose a stable identity")

    @abstractmethod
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
        """Return matching demand items from the board."""

    @abstractmethod
    def get_demand(self, demand_id: str) -> dict[str, Any]:
        """Return one demand item by demand_id or raise DemandNotFoundError."""

    @abstractmethod
    def claim_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """Claim an open (or lease-expired) demand item for an operator/worker."""

    @abstractmethod
    def heartbeat_demand(
        self,
        demand_id: str,
        assignee: str,
        *,
        lease_hours: float = 24.0,
    ) -> dict[str, Any]:
        """Extend the active claim lease for an item held by assignee."""

    @abstractmethod
    def release_demand(
        self,
        demand_id: str,
        assignee: str | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """Release a claimed demand back to open."""

    @abstractmethod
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
    ) -> dict[str, Any]:
        """Close or block a demand and persist its structured outcome."""
