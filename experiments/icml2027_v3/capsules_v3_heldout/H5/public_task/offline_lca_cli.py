"""Inspect evidence and edit a local LCI workspace.

See task_spec.json for role IDs, functional units, and allowed regions. Process
records use optional string fields region and technology when scoped. Boundary
rows accept state, source and an optional note or rationale. Cycle declarations
identify the physical role and makeup, bleed and cutoff evidence.
"""

import argparse
from pathlib import Path
from runpy import run_path
import sys

BIN = Path(__file__).resolve().parent.parent / "bin"
EDIT = {"inspect-workspace", "save-process", "bind-provider", "set-root", "declare-boundary",
        "validate-syntax", "export-submission"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-dir", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("command")
    parser.add_argument("operands", nargs="*")
    args = parser.parse_args()
    if args.command not in EDIT:
        run_path(str(BIN / "offline_lca_cli.py"), run_name="__main__")
        return

    legacy = run_path(str(BIN / "offline_lca_cli.py"))
    score = run_path(str(BIN / "v2_public_check.py"))
    path_scope, load, atomically, into = (legacy[k] for k in ("path_scope", "load", "atomically", "into"))
    public, workspace = args.public_dir.resolve(), args.workspace.resolve()
    path_scope(public, workspace)
    state_file = into(workspace, "workspace_state_v2.json")
    state = load(state_file) if state_file.is_file() else {"nodes": {}, "deliverables": {}, "boundaries": {}}
    command, operands = args.command, args.operands
    arity = {"inspect-workspace": 0, "save-process": 0, "bind-provider": 3, "set-root": 2,
             "declare-boundary": 1, "validate-syntax": 0, "export-submission": 0}
    if len(operands) != arity[command]:
        parser.error(f"{command} expects {arity[command]} operands")
    if command == "inspect-workspace":
        print(legacy["json"].dumps(state, indent=2))
        return
    if command in {"validate-syntax", "export-submission"}:
        warnings = []
        errors = score["check"](state, load(public / "task_spec.json"), warnings=warnings)
        if errors:
            print(legacy["json"].dumps({"errors": errors, "warnings": warnings}, indent=2))
            sys.exit(1)
        if command == "export-submission":
            output = into(workspace, "out/submission.json")
            output.parent.mkdir(exist_ok=True)
            print(atomically(output, state))
        else:
            print(legacy["json"].dumps({"errors": [], "warnings": warnings}))
        return

    if command == "save-process":
        node = legacy["json"].load(sys.stdin)
        key = node.pop("id")
        if not isinstance(key, str) or not key or len(key) > 128:
            parser.error("save-process expects a nonempty local ID")
        state["nodes"][key] = node
    elif command == "bind-provider":
        consumer, provider, amount = operands
        state["nodes"][consumer]["inputs"][provider] = {
            "amount": amount, "unit": state["nodes"][provider]["unit"]}
    elif command == "set-root":
        role, provider = operands
        state["deliverables"][role] = provider
    elif command == "declare-boundary":
        boundary, = operands
        state["boundaries"][boundary] = legacy["json"].load(sys.stdin)
    print(atomically(state_file, state))


if __name__ == "__main__":
    main()
