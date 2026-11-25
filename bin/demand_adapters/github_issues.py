"""GitHub Issues Demand Board adapter interface (reserved for open public boards)."""
from __future__ import annotations

import os
from typing import Any

from .base import DemandAdapter


class GitHubIssuesAdapter(DemandAdapter):
    """Reserved adapter mapping GitHub Issues + labels (`status:*`, `domain:*`, `priority:*`)."""

    def __init__(self, *, repo: str | None = None) -> None:
        self.repo = repo or os.environ.get("GITHUB_DEMAND_REPO", "")

    def _not_enabled(self) -> Any:
        raise NotImplementedError(
            "GitHubIssuesAdapter is reserved in v0.1. Set DEMAND_ADAPTER=file or feishu, "
            "or wire `gh api` calls against GITHUB_DEMAND_REPO when enabling a public Issue board."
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
