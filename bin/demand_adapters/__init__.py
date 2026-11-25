"""Demand Board adapter factory (Option C pluggable backends)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .base import DemandAdapter, DemandConfigError
from .console_adapter import ConsoleDemandAdapter
from .feishu_bitable import FeishuBitableAdapter
from .file_adapter import FileDemandAdapter
from .github_issues import GitHubIssuesAdapter

DEFAULT_BOARD_PATH = "workspace/inbox/demands.json"


def create_adapter(
    name: str | None = None,
    *,
    root: Path | None = None,
    board_path: str | Path | None = None,
    **kwargs: Any,
) -> DemandAdapter:
    backend = (name or os.environ.get("DEMAND_ADAPTER") or "file").strip().lower()
    repo_root = (root or Path.cwd()).resolve()
    if backend == "file":
        raw_path = board_path or os.environ.get("DEMAND_BOARD_PATH") or DEFAULT_BOARD_PATH
        path = Path(raw_path)
        if not path.is_absolute():
            path = repo_root / path
        return FileDemandAdapter(path)
    if backend == "feishu":
        return FeishuBitableAdapter(**kwargs)
    if backend == "github":
        return GitHubIssuesAdapter(**kwargs)
    if backend == "console":
        return ConsoleDemandAdapter(**kwargs)
    raise DemandConfigError(
        f"Unknown demand adapter '{backend}'. Choose from: file, feishu, github, console."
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
