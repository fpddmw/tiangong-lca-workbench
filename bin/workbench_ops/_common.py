"""Artifact paths, role boundaries and board return operations shared by jobs."""
from pathlib import Path

from agent_execution._common import inside, read_json, safe_name
from env_run import READONLY_ROLES, WRITE_ROLES, check_public_cli_command, resolve_role_account


def run_directory(root, candidate):
    root = Path(root).resolve()
    raw = candidate.get("run_dir") or Path("workspace/runs") / safe_name(candidate["demand_id"])
    return inside(root, raw)


def role_binding(root, role):
    """Resolve configured identity without reading or returning credentials."""
    if role not in (*WRITE_ROLES, *READONLY_ROLES):
        raise ValueError(f"Unsupported job role: {role}")
    # env_run owns account resolution; do not introduce another credential loader.
    from env_run import accounts_config_path, load_accounts_config
    if accounts_config_path(Path(root)).is_file():
        return resolve_role_account(load_accounts_config(Path(root))[0], role)
    return None


def guard_cli(root, role, actions):
    """Allow only the job's exact command surface, then invoke the shared guard.

    actions are public CLI arguments, without an executable. Callbacks performing
    remote operations must use this boundary before each invocation as well.
    """
    args = list(actions)
    if role == "flow_reviewer":
        allowed = args[:3] in (["dataset", "flow", "create"], ["dataset", "flow", "save"])
    elif role == "batch_submitter":
        allowed = args[:3] == ["dataset", "review", "submit"]
    else:
        allowed = False
    if not allowed:
        raise PermissionError(f"Role {role} cannot execute {' '.join(args)}")
    check_public_cli_command(Path(root), ["tiangong-lca", *args], role=role)


def requeue_demand(adapter, demand_id, feedback, requeue_fn=None):
    """Callback contract: (demand_id, feedback) -> an open board readback."""
    callback = requeue_fn or getattr(adapter, "requeue_demand", None) or getattr(adapter, "requeue", None)
    if callback is not None:
        receipt = callback(demand_id, feedback)
    else:
        receipt = adapter.release_demand(demand_id, force=True)
    if not isinstance(receipt, dict) or receipt.get("status") != "open":
        raise ValueError("Requeue did not confirm an open demand; reconcile the board before retrying")
    return receipt


__all__ = ["inside", "read_json", "safe_name", "run_directory", "role_binding", "guard_cli", "requeue_demand"]
