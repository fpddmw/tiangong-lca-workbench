"""Offline Demand Board adapter factory (FileDemandAdapter default; Feishu disabled)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from env_run import load_runtime_config, runtime_config_path

from .base import DemandAdapter, DemandConfigError
from .console_adapter import ConsoleDemandAdapter
from .file_adapter import FileDemandAdapter
from .github_issues import GitHubIssuesAdapter

DEFAULT_BOARD_PATH = "workspace/inbox/demands.json"


class FeishuBitableAdapter(DemandAdapter):
    """Disabled stub in offline benchmark mode."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def list_demands(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def get_demand(self, demand_id: str) -> dict[str, Any]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")

    def update_demand(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")


def create_adapter(
    name: str | None = None,
    *,
    root: Path | None = None,
    board_path: str | Path | None = None,
    **kwargs: Any,
) -> DemandAdapter:
    repo_root = (root or Path.cwd()).resolve()
    config, _ = load_runtime_config(repo_root) if runtime_config_path(repo_root).is_file() else ({}, None)
    backend = (name or os.environ.get("DEMAND_ADAPTER") or config.get("demand_adapter") or "file").strip().lower()
    if backend == "file":
        raw_path = board_path or os.environ.get("DEMAND_BOARD_PATH") or config.get("demand_board_path") or DEFAULT_BOARD_PATH
        path = Path(raw_path)
        if not path.is_absolute():
            path = repo_root / path
        return FileDemandAdapter(path)
    if backend == "feishu":
        raise DemandConfigError("Feishu adapter is disabled in offline benchmark workbench.")
    if backend == "github":
        return GitHubIssuesAdapter(**kwargs)
    if backend == "console":
        return ConsoleDemandAdapter(**kwargs)
    raise DemandConfigError(
        f"Unknown demand adapter '{backend}'. Choose from: file, github, console."
    )


__all__ = [
    "ConsoleDemandAdapter",
    "DEFAULT_BOARD_PATH",
    "DemandAdapter",
    "FeishuBitableAdapter",
    "FileDemandAdapter",
    "GitHubIssuesAdapter",
    "create_adapter",
]
