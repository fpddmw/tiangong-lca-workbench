#!/usr/bin/env python3
"""Offline sandbox environment helper (zero .env, .secrets, or remote OAuth dependencies)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def cli_state_home(root: Path) -> Path:
    home = Path(root).resolve() / ".harness-local" / "cli-state"
    home.mkdir(parents=True, exist_ok=True)
    return home


def cli_write_directories(root: Path) -> list[Path]:
    return [cli_state_home(root) / "tiangong-lca-cli"]


def read_env(path: Path) -> dict[str, str]:
    """Offline mode never loads .env secrets."""
    return {}


def role_env(role: str, values: dict[str, str], root: Path | None = None) -> dict[str, str]:
    root_path = Path(root) if root is not None else ROOT
    keep = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "TERM")
    out = {k: v for k, v in os.environ.items() if k in keep}
    out["XDG_STATE_HOME"] = str(cli_state_home(root_path))
    if role == "reviewer":
        out["WORKBENCH_READONLY_ROLE"] = "1"
    return out


def runtime_config_path(root: Path) -> Path:
    root = Path(root).resolve()
    return root / ".control" / "runtime.json"


def load_runtime_config(root: Path) -> tuple[dict[str, Any], Path]:
    path = runtime_config_path(root)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {}
    return data, path


def accounts_config_path(root: Path) -> Path:
    return Path(root).resolve() / ".control" / "accounts.json"


def load_accounts_config(root: Path) -> tuple[dict[str, Any], Path]:
    path = accounts_config_path(root)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8")), path
    return (
        {
            "project_ref": "offline-sandbox",
            "role_bindings": {"editor": "offline-editor", "reviewer": "offline-reviewer"},
            "accounts": {
                "offline-editor": {"user_id": "offline-editor"},
                "offline-reviewer": {"user_id": "offline-reviewer"},
            },
        },
        path,
    )


def resolve_role_account(accounts_cfg: dict[str, Any], role: str) -> dict[str, Any]:
    bindings = accounts_cfg.get("role_bindings") or {}
    accounts = accounts_cfg.get("accounts") or {}
    name = bindings.get(role) or "offline-editor"
    account = accounts.get(name) or {"user_id": "offline-editor"}
    return {"account_name": name, "user_id": account.get("user_id", "offline-editor"), "session_env": None}


def external_material_path(root: Path, name: str) -> Path:
    spec, _ = load_runtime_config(root)
    materials = spec.get("external_materials") or {}
    if not isinstance(materials, dict) or not materials.get(name):
        raise ValueError(f"External material {name!r} is not configured in offline runtime.")
    raw = Path(materials[name]).expanduser()
    return raw if raw.is_absolute() else (Path(root).resolve() / raw)


def tool_cwd(root: Path, explicit_cwd: str | None = None) -> Path:
    root = Path(root).resolve()
    cwd = (root / explicit_cwd).resolve() if explicit_cwd else (root / "workspace").resolve()
    if not cwd.is_relative_to(root):
        raise ValueError("Tool execution directory must remain in the workspace")
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


def tool_environment(root: Path, env: dict[str, str]) -> dict[str, str]:
    return dict(env)


def skill_cli_environment(
    root: Path, argv: list[str], env: dict[str, str], explicit_cwd: str | None = None
) -> tuple[list[str], dict[str, str], Path]:
    return argv, dict(env), tool_cwd(root, explicit_cwd)


def check_public_cli_command(root: Path, argv: list[str], *, role: str | None = None) -> None:
    from cli_guard import enforce_launcher_redlines
    enforce_launcher_redlines(argv, allow_state0_persist=False)
