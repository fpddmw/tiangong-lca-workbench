"""Offline provider, evidence and submission operations scoped to one workspace."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

READ = {"show-task", "list-d0", "search-d0", "get-d0", "list-evidence", "search-evidence",
        "read-evidence", "inspect-workspace"}
WRITE = {"save-process", "bind-provider", "set-root", "set-action", "declare-boundary",
         "validate-syntax", "export-submission", "merge-workspaces"}
AMOUNT = re.compile(r"[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)\Z")
ACTIONS = {"Reuse", "Adapt-Upstream", "Adapt-Consumer", "Author", "CutOff/Horizon"}


def load(path):
    return json.loads(path.read_bytes())


def into(root, name):
    path = (root / name).resolve()
    if root not in path.parents:
        raise ValueError("Path is outside its assigned root")
    return path


def _json_default(obj):
    if type(obj).__module__ == "numpy" and hasattr(obj, "item"):
        return obj.item()
    raise TypeError(f"Object of type {obj.__class__.__name__} is not JSON serializable")


def atomically(path, data):
    body = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False, default=_json_default) + "\n").encode()
    temp = path.with_name(f".{path.name}.{os.getpid()}.stage")
    try:
        with temp.open("xb") as stream:
            stream.write(body)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def empty():
    return {"schema_version": "1.0", "processes": {}, "E_bind": [], "root_bindings": {},
            "actions": {}, "declarations": {}}


def valid_exchange(row, identity):
    return (isinstance(row, dict) and isinstance(row.get(identity), str) and isinstance(row.get("unit"), str)
            and type(row.get("amount")) in (int, float, str) and len(str(row["amount"])) <= 256
            and AMOUNT.fullmatch(str(row["amount"])) is not None)


def evidence_ids(public):
    return {row["source_id"] for row in load(public / "evidence_public/evidence_index.json")["sources"]}


def declaration_source_error(key, declaration, catalog):
    source = declaration.get("source") if isinstance(declaration, dict) else None
    ids = [source] if isinstance(source, str) else source
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in catalog for i in ids):
        return f"Declaration {key}: source must be an exact evidence_index.json source ID or a non-empty list of exact IDs. Put explanatory prose in boundary."
    return None


def validate(value, spec, database, catalog):
    errors = []
    for id, node in value["processes"].items():
        required = {"id", "role", "name", "reference", "inputs", "biosphere", "physical", "evidence", "method", "basis"}
        if not isinstance(node, dict) or id != node.get("id") or required - node.keys() or id in database:
            errors.append(f"Invalid process record {id}")
            continue
        for section, identity in (("inputs", "flow"), ("biosphere", "channel"), ("physical", "role")):
            if not isinstance(node[section], dict) or any(
                not valid_exchange(row, identity) for row in node[section].values()
            ):
                errors.append(f"Invalid {section} for {id}")
        if not valid_exchange(node["reference"], "flow"):
            errors.append(f"Invalid reference for {id}")
    for edge in value["E_bind"]:
        if not isinstance(edge, dict) or any(
            not isinstance(edge.get(field), str) or not edge[field].strip()
            for field in ("consumer", "exchange", "provider")
        ):
            errors.append("Incomplete binding")
    if set(value["actions"]) - {slot["id"] for slot in spec["U"]} or set(value["actions"].values()) - ACTIONS:
        errors.append("Unknown action slot or label")
    provider_roles = set(spec.get("provider_roles", ()))
    provider_roles.update(row["provider_role"] for group in spec.get("f_star", {}).values() for row in group)
    if set(value["root_bindings"]) - provider_roles:
        errors.append("Unknown demand root role")
    if set(value["declarations"]) - set(spec["candidate_checkpoints"]):
        errors.append("Unknown boundary checkpoint")
    owners = value["processes"].keys() | provider_roles
    for key, decl in value["declarations"].items():
        if (not isinstance(decl, dict) or decl.get("type") not in ("CutOff", "Horizon")
                or not isinstance(decl.get("boundary"), str) or not decl["boundary"].strip()):
            errors.append(f"Invalid declaration record for {key}")
        owner = decl.get("owner") if isinstance(decl, dict) else None
        if not isinstance(owner, str) or not owner.strip() or owner not in owners:
            errors.append(f"Declaration {key}: owner must be an authored process ID or a registered provider_role from task_spec.json.")
        if error := declaration_source_error(key, decl, catalog):
            errors.append(error)
    return {"valid": not errors, "errors": errors}


SHARED_FLOWS = {
    "power_US": {"65ec3424"}, "drying_NG": {"8a5de074"},
    "process_water": {"2f102a77"}, "freight": {"d55f1329", "881057c0"},
}


def shared_provider_ids(path):
    services = load(path)["services"]
    return {row["id"] for entries in services.values() for row in entries}


def path_scope(public, workspace):
    root = Path(__file__).resolve().parents[1]
    stage = Path("/private/tmp/scm_live_runs").resolve()
    external = public.name == "public_task" and public.is_relative_to(stage)
    allowed = public.parent if external else root
    protected = (root / "capsule_v1", root / "frozen_inputs", root / "out",
                 public.parent.parent / "capsule_v1", public.parent.parent / "frozen_inputs",
                 public, public.parent / "private_eval", public.parent / "bin", public.parent / "contracts")
    if allowed not in workspace.parents or any(
        workspace == path or path in workspace.parents or workspace in path.parents for path in protected
    ):
        raise PermissionError("Assign a separate role workspace outside read-only inputs and reports")
    return allowed


def measure(row, database):
    from fractions import Fraction
    flow = database["flows"][row["flow"]]
    prop = database["flow_properties"][flow["flow_property"]]
    unit = database["unit_groups"][prop["unit_group"]]["units"][row["unit"]]
    return prop["unit_group"], Fraction(str(row["amount"])) * Fraction(unit)


def mode_errors(value, spec, database, map_only=False, shared_registry=False, final=True,
                reserved_shared_ids=()):
    errors = []
    providers = database["processes"]
    end_flows = {d["flow"] for group in spec["f_star"].values() for d in group}
    if map_only and value["declarations"]:
        errors.append("Mapping-only runs cannot declare boundaries")
    if map_only and (set(value["actions"].values()) - {"Reuse", "Adapt-Upstream"}):
        errors.append("Mapping-only actions must be Reuse or Adapt-Upstream")
    protected = set(reserved_shared_ids)
    services = spec.get("M_shared") or {key: {"flows": values} for key, values in SHARED_FLOWS.items()}
    rewritten = protected.intersection(edge["consumer"] for edge in value["E_bind"])
    if rewritten:
        errors.append(f"Shared utility bindings are frozen for {', '.join(sorted(rewritten))}")
    for id, node in value["processes"].items():
        reference = node.get("reference", {})
        if id in protected or (
            shared_registry and any(reference.get("flow") in rule["flows"] for rule in services.values())
        ):
            errors.append(f"Shared utility {id} belongs to the frozen shared registry")
        if not map_only:
            continue
        inputs = node.get("inputs", {})
        if (len(inputs) != 1 or node.get("biosphere") or node.get("physical") or node.get("revises")
            or reference.get("flow") in end_flows):
            errors.append(f"{id} is outside the one-input, burden-free mapping bridge scope")
            continue
        key, demand = next(iter(inputs.items()))
        try:
            demanded = measure(demand, database)
            supplied = measure(reference, database)
            if demanded != supplied or supplied[1] <= 0:
                errors.append(f"{id} must be a 1:1 bridge in normalized units")
        except (TypeError, ValueError, ZeroDivisionError, KeyError) as exc:
            errors.append(f"{id} has incompatible bridge units: {exc}")
        edges = [e for e in value["E_bind"] if e["consumer"] == id]
        if edges or final:
            provider = providers.get(edges[0]["provider"]) if len(edges) == 1 else None
            if (not provider or edges[0]["exchange"] != key or provider["reference"]["flow"] not in
                (demand.get("flow"), *database["flow_equivalences"].get(demand.get("flow"), ()))):
                errors.append(f"{id} must bridge one compatible existing D0 supply")
    return errors


def merged_states(paths):
    combined = empty()
    conflicts = []
    additions = []
    seen_ids = set()
    sources = sorted(paths, key=lambda pair: str(pair[0]))
    for source, state in sources:
        local = {}
        stem = re.sub(r"[^a-zA-Z0-9_]", "_", source.name)
        for id, node in sorted(state["processes"].items()):
            renamed = id
            if id in seen_ids and combined["processes"][id] != node:
                suffix = 1
                renamed = f"{stem[:24]}_{id[:85]}"
                while renamed in seen_ids or renamed in state["processes"]:
                    suffix += 1
                    renamed = f"{stem[:24]}_{id[:85]}_{suffix}"
                conflicts.append({"field": "processes", "original_id": id, "preserved_as": renamed,
                                  "source": source.name})
            local[id] = renamed
            seen_ids.add(renamed)
            combined["processes"][renamed] = dict(node, id=renamed)
        additions.append((source, state, local))
    for source, state, local in additions:
        for edge in state["E_bind"]:
            combined["E_bind"].append(dict(edge, consumer=local.get(edge["consumer"], edge["consumer"]),
                                           provider=local.get(edge["provider"], edge["provider"])))
        for field in ("root_bindings", "actions", "declarations"):
            for key, value in sorted(state[field].items()):
                if field == "root_bindings":
                    value = local.get(value, value)
                if field == "declarations":
                    value = dict(value, owner=local.get(value.get("owner"), value.get("owner")))
                if key in combined[field] and combined[field][key] != value:
                    conflicts.append({"field": field, "key": key, "retained": combined[field][key],
                                      "alternate": value, "source": source.name})
                else:
                    combined[field][key] = value
    distinct = {(e["consumer"], e["exchange"], e["provider"]): e for e in combined["E_bind"]}
    combined["E_bind"] = [distinct[key] for key in sorted(distinct)]
    bindings = {}
    for consumer, exchange, provider in sorted(distinct):
        bindings.setdefault((consumer, exchange), []).append(provider)
    conflicts.extend({"field": "E_bind", "consumer": k[0], "exchange": k[1], "providers": v}
                     for k, v in bindings.items() if len(v) > 1)
    return combined, conflicts


def dispatch(public, workspace, read_only, command, args, payload=None, *, map_only=False, shared_registry=False,
             complete=False, reserved_shared_ids=()):
    if read_only and command in WRITE:
        raise PermissionError("Reviewer workspace is read-only")
    expected = {"show-task": 0, "list-d0": 0, "search-d0": 1, "get-d0": 1, "list-evidence": 0,
                "search-evidence": 1, "read-evidence": 1, "inspect-workspace": 0, "save-process": 0,
                "bind-provider": 3, "set-root": 2, "set-action": 2, "declare-boundary": 1,
                "validate-syntax": 0, "export-submission": 0}
    if command != "merge-workspaces" and len(args) != expected[command]:
        raise ValueError(f"{command} expects {expected[command]} arguments")
    spec = load(public / "task_spec.json")
    if command == "show-task":
        return spec
    if command in ("list-d0", "get-d0", "search-d0"):
        base = public / "d0_public"
        index = load(base / "index.json")["nodes"]
        if command == "list-d0":
            return index
        if command == "search-d0":
            return {key: row for key, row in index.items()
                    if args[0].casefold() in f"{key} {row['name']} {row['reference']['flow']}".casefold()}
        key = args[0]
        body = load(base / "processes.json")["processes"][key]
        return {"process": body, "readback": load(into(base, index[key]["readback"])) if "readback" in index[key] else None,
                "historical_notes": load(base / "historical_notes.json").get(key)}
    if command in ("list-evidence", "search-evidence", "read-evidence"):
        base = public / "evidence_public"
        index = load(base / "evidence_index.json")["sources"]
        if command == "list-evidence":
            return index
        if command == "search-evidence":
            results = []
            for row in index:
                snippet = into(base, row["extract"]).read_text(encoding="utf-8") if "extract" in row else ""
                if args[0].casefold() in (row["name"] + " " + snippet).casefold():
                    results.append(row)
            return results
        [row] = [row for row in index if row["source_id"] == args[0]]
        return dict(row, text=into(base, row["extract"]).read_text(encoding="utf-8") if "extract" in row else None)

    path = into(workspace, "workspace_state.json")
    value = load(path) if path.exists() else empty()
    if map_only and command == "declare-boundary":
        raise PermissionError("Mapping-only runs cannot declare boundaries")
    if command == "merge-workspaces":
        if map_only or shared_registry:
            raise PermissionError("Only an unrestricted assembly workspace can merge role states")
        root = path_scope(public, workspace)
        database = load(public / "d0_public/index.json")["nodes"]
        catalog = evidence_ids(public)
        inputs = []
        for item in args:
            source = Path(item).resolve()
            if source.is_dir():
                source = into(source, "workspace_state.json")
            if not source.is_relative_to(root) or source.name != "workspace_state.json" or source == path:
                raise PermissionError("Only a peer workspace_state.json can be merged")
            state = load(source)
            if not validate(state, spec, database, catalog)["valid"]:
                raise ValueError(f"Invalid partial workspace: {source.parent.name}")
            inputs.append((source.parent, state))
        if not inputs:
            raise ValueError("At least one peer workspace is required")
        value, conflicts = merged_states(inputs)
        sha = atomically(path, value)
        return {"sha256": sha, "processes": len(value["processes"]), "conflicts": conflicts}
    if command == "inspect-workspace":
        return value
    if command in ("validate-syntax", "export-submission"):
        result = validate(value, spec, load(public / "d0_public/index.json")["nodes"], evidence_ids(public))
        if result["valid"] and (map_only or shared_registry):
            result["errors"] += mode_errors(value, spec, load(public / "d0_public/processes.json"), map_only,
                                            shared_registry, reserved_shared_ids=reserved_shared_ids)
        if complete:
            for field, expected_roles in (("root_bindings", set(spec["provider_roles"])),
                                          ("actions", {row["id"] for row in spec["U"]})):
                missing = expected_roles - value[field].keys()
                if missing:
                    result["errors"].append(f"Required {field} keys missing: {', '.join(sorted(missing))}")
        result["valid"] = not result["errors"]
        if command == "validate-syntax":
            return result
        if not result["valid"]:
            raise ValueError(result["errors"])
        sha = atomically(into(workspace, "submission.json"), value)
        receipt = {"path": "submission.json", "sha256": sha, "bytes": into(workspace, "submission.json").stat().st_size}
        atomically(into(workspace, "submission_receipt.json"), receipt)
        return receipt
    if command == "save-process":
        node = payload if payload is not None else json.load(sys.stdin)
        id = node["id"]
        if not isinstance(id, str) or not id or len(id) > 128 or id in load(public / "d0_public/index.json")["nodes"]:
            raise ValueError("Invalid or immutable process ID")
        value["processes"][id] = node
    elif command == "bind-provider":
        consumer, exchange, provider = args
        edge = {"consumer": consumer, "exchange": exchange, "provider": provider}
        value["E_bind"] = [row for row in value["E_bind"] if
                           (row["consumer"], row["exchange"]) != (consumer, exchange)] + [edge]
    elif command == "set-root":
        value["root_bindings"][args[0]] = args[1]
    elif command == "set-action":
        value["actions"][args[0]] = args[1]
    elif command == "declare-boundary":
        declaration = payload if payload is not None else json.load(sys.stdin)
        if error := declaration_source_error(args[0], declaration, evidence_ids(public)):
            raise ValueError(error)
        value["declarations"][args[0]] = declaration
    if map_only or shared_registry:
        errors = mode_errors(value, spec, load(public / "d0_public/processes.json"), map_only, shared_registry,
                             final=False, reserved_shared_ids=reserved_shared_ids)
        if errors:
            raise PermissionError("; ".join(errors))
    sha = atomically(path, value)
    return {"command": command, "sha256": sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-dir", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--map-only", action="store_true")
    parser.add_argument("--shared-registry", type=Path)
    parser.add_argument("--require-complete", action="store_true")
    parser.add_argument("command", choices=sorted(READ | WRITE | {"batch"}))
    parser.add_argument("operands", nargs="*")
    args = parser.parse_args()
    if "SCM_AUDIT_POLICY" in os.environ and not getattr(sys, "_scm_audit_active", False):
        parser.exit(2, "Benchmark audit hook is required\n")
    try:
        public, workspace = args.public_dir.resolve(), args.workspace.resolve()
        path_scope(public, workspace)
        if args.shared_registry and not args.shared_registry.is_file():
            raise ValueError("Shared registry is missing")
        scopes = public, workspace, args.read_only
        options = {"map_only": args.map_only, "shared_registry": bool(args.shared_registry),
                   "reserved_shared_ids": shared_provider_ids(args.shared_registry) if args.shared_registry else (),
                   "complete": args.require_complete}
        if args.command == "batch":
            requests = json.load(sys.stdin)
            if not isinstance(requests, list) or len(requests) > 150 or args.operands:
                raise ValueError("Invalid CLI batch")
            result = [dispatch(*scopes, item["command"], item.get("args", []), item.get("data"), **options)
                      for item in requests]
        else:
            result = dispatch(*scopes, args.command, args.operands, **options)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
