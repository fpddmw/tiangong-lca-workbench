"""TianGong Platform Demand API adapter interface (reserved for upstream integration)."""
from __future__ import annotations

import os
from typing import Any

from .base import DemandAdapter


class ConsoleDemandAdapter(DemandAdapter):
    """Reserved adapter for pulling and reporting demands via TianGong Platform Demand API."""

    def __init__(self, *, base_url: str | None = None) -> None:
        self.base_url = base_url or os.environ.get("TIANGONG_LCA_API_BASE_URL", "")

    def _not_enabled(self) -> Any:
        raise NotImplementedError(
            "ConsoleDemandAdapter is reserved for upstream TianGong Platform Demand API integration. "
            "Export demand handoff JSON into workspace/inbox/demands.json and use DEMAND_ADAPTER=file, "
            "or sync via DEMAND_ADAPTER=feishu."
        )

    def list_demands(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self._not_enabled()

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        return self._not_enabled()

    def claim_demand(self, demand_id: str, assignee: str, *, lease_hours: float = 24.0, force: bool = False) -> dict[str, Any]:
        return self._not_enabled()

    def heartbeat_demand(self, demand_id: str, assignee: str, *, lease_hours: float = 24.0) -> dict[str, Any]:
        return self._not_enabled()

    def release_demand(self, demand_id: str, assignee: str | None = None, *, force: bool = False) -> dict[str, Any]:
        return self._not_enabled()

    def close_demand(self, demand_id: str, status: str, **kwargs: Any) -> dict[str, Any]:
        return self._not_enabled()
