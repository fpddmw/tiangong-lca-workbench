"""Read-only CoW backend for the public Workbench CLI surface."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile

from .schemas import atomic_write_json
from .official_cli import TOOLCHAIN, run_official_cli
from .offline_references import OfflineReferences
from .store import CorpusStore, TidasStore, extract_dataset_summary

KINDS = {"process": "process", "flow": "flow", "model": "lifecyclemodel",
         "source": "source", "contact": "contact", "unitgroup": "unitgroup", "flowproperty": "flowproperty"}
DATASET_ACTIONS = ("get", "search", "list", "list-references", "validate", "statistics", "contract")


class OfflineUnavailable(ValueError):
    pass


class CLIParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _workspace_path(root: Path, path: Path) -> Path:
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Input must be inside the workspace")
    if {".bench_control", "private_eval", ".secrets"} & set(resolved.relative_to(root).parts):
        raise ValueError("Private files are unavailable to CLI tools")
    return resolved


def _scope(request: dict, options) -> str:
    scope = options.scope or request.get("scope") or "local"
    if scope not in {"local", "open", "all", "public"} or options.owner is not None or request.get("owner") is not None:
        raise OfflineUnavailable("Only the visible local snapshot is available; remote ownership and account scopes are unavailable")
    return scope


def _statistics(store: TidasStore, kind: str, options, request: dict) -> dict:
    scope = _scope(request, options)
    limit = options.max_rows if options.max_rows is not None else request.get("maxRows", options.limit)
    if limit is None:
        limit = 10000
    if type(limit) is not int or limit < 1:
        raise ValueError("maxRows must be a positive integer")
    grouping = options.group_by or request.get("groupBy", "state")
    if grouping not in {"state", "location", "version", "kind"}:
        raise OfflineUnavailable(f"Grouping {grouping!r} is unavailable in the local snapshot")
    states = [options.state] if options.state is not None else request.get("stateCodes", [])
    if not isinstance(states, list) or any(type(code) is not int or code not in (0, 100) for code in states):
        raise ValueError("stateCodes must contain only benchmark snapshot states 0 or 100")
    if scope == "public":
        if 0 in states:
            raise ValueError("The public snapshot scope requires state 100")
        states = [100]
    counts: Counter[str] = Counter()
    scanned = 0
    unknown = 0
    with store.read_states(kind, limit=limit + 1, states=states) as rows:
        for row in rows:
            if scanned == limit:
                return {"scope": scope, "groupBy": grouping, "scanned": scanned, "groups": dict(counts),
                        "unknownStateCount": unknown, "maxRows": limit, "completeness": "partial"}
            scanned += 1
            state = row["stateCode"]
            if grouping == "state" and state is None:
                unknown += 1
            value = state if grouping == "state" else row[grouping]
            counts[str(value) if value is not None and value != "" else "unknown"] += 1
    return {"scope": scope, "groupBy": grouping, "scanned": scanned, "groups": dict(counts),
            "unknownStateCount": unknown, "maxRows": limit, "completeness": "partial" if unknown else "complete"}


def _compare_processes(store: TidasStore, request: dict) -> dict:
    def resolve(field):
        value = request[field]
        if isinstance(value, dict) and "processDataSet" not in value and ("id" in value or "uuid" in value):
            value = store.get("process", value.get("id") or value["uuid"], value["version"])
        dataset = extract_dataset_summary(value)
        if dataset["kind"] != "process":
            raise ValueError(f"{field} must be a canonical Process or an exact local Process reference")
        return dataset

    before, after = resolve("before"), resolve("after")
    changes = []

    def compare(left, right, path=""):
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                pointer = path + "/" + key.replace("~", "~0").replace("/", "~1")
                if key not in left:
                    changes.append({"op": "add", "path": pointer, "after": right[key]})
                elif key not in right:
                    changes.append({"op": "remove", "path": pointer, "before": left[key]})
                else:
                    compare(left[key], right[key], pointer)
        elif left != right or type(left) is not type(right):
            changes.append({"op": "replace", "path": path, "before": left, "after": right})

    compare(before["payload"], after["payload"])
    return {"before": before["key"], "after": after["key"], "identical": not changes, "changes": changes}


def _official_result(root: Path, argv: list[str], *, inputs: tuple[Path, ...] = ()) -> tuple[int, dict]:
    result = run_official_cli(root, [*argv, "--json"], inputs=inputs)
    try:
        body = json.loads(result.stdout)
    except ValueError as exc:
        raise ValueError(f"Official CLI {' '.join(argv[:3])} failed (exit {result.returncode}): {result.stderr.strip()}") from exc
    if not isinstance(body, dict):
        raise ValueError("Official CLI returned an invalid result envelope")
    return result.returncode, body


def _validate_dataset(root: Path, name: str, path: Path, request: dict, options) -> tuple[int, dict]:
    from lci_bench.checks.content_hygiene import check_native_dataset_hygiene

    dataset = extract_dataset_summary(request)
    if dataset["kind"] != KINDS[name]:
        raise ValueError(f"{path.name}: expected dataset {name}")
    issues = check_native_dataset_hygiene(dataset["payload"], path.name)
    requested = list(dict.fromkeys(check.strip() for check in (options.checks or "schema,business").split(",") if check.strip()))
    want_references = "references" in requested
    checks = [check for check in requested if check != "references"] or ["schema", "business"]
    if not (root / TOOLCHAIN).is_dir():
        raise OfflineUnavailable("The official offline SDK is not mounted")

    supplied = _workspace_path(root, options.reference_documents) if options.reference_documents else None
    local = OfflineReferences(TidasStore(root / "db"), dataset["payload"], supplied) if want_references or (
        name == "process" and ("business" in checks or supplied is not None)
    ) else None
    argv = ["dataset", name, "validate", "--input", str(path), "--checks", ",".join(checks)]
    if name == "process" and local is not None:
        with tempfile.TemporaryDirectory(prefix="lci-reference-documents-") as directory:
            merged = Path(directory).resolve() / "documents.json"
            atomic_write_json(merged, {"documents": local.process_documents()})
            code, body = _official_result(root, [*argv, "--reference-documents", str(merged)], inputs=(path, merged))
    else:
        if supplied:
            argv.extend(("--reference-documents", str(supplied)))
        code, body = _official_result(root, argv, inputs=(path, supplied) if supplied else (path,))
    validation = (body.get("data") or {}).get("validation")
    if not isinstance(validation, dict):
        if code:
            return code, body
        raise ValueError("Official CLI returned no validation report")
    validation["offline_hygiene"] = {"ok": not issues, "issues": issues}
    if issues:
        validation.setdefault("issues", []).extend(issues)
        validation["issue_count"] = len(validation["issues"])
        validation["status"] = "failed"
        body["outcome"] = "validation_failed"
    if want_references:
        references = local.audit()
        validation["references"] = references
        validation["checks"] = [*checks, "references"]
        completeness = body.setdefault("completeness", {})
        for layer in (validation, completeness):
            layer["notChecked"] = [check for check in layer.get("notChecked", []) if check != "remote_references"]
        completeness["scope"] = "local_checks_and_exact_reference_admission"
        if references["status"] == "failed":
            validation["status"] = "failed"
            body["outcome"] = "validation_failed"
        body["summary"] = f"{name} validation {validation['status']}; checks: {','.join(validation['checks'])}."
    body["data"]["ok"] = code == 0 and validation["status"] == "passed"
    if "ok" in validation:
        validation["ok"] = body["data"]["ok"]
    return code or (0 if body["data"]["ok"] else 1), body


def _dataset(root: Path, store: TidasStore, options, request: dict) -> object:
    name, action = options.command[1:]
    if name not in KINDS or (action not in DATASET_ACTIONS and (name, action) != ("process", "diff")):
        raise OfflineUnavailable(f"Offline operation is unavailable: {' '.join(options.command)}")
    kind = KINDS[name]
    scope = _scope(request, options)
    if scope == "public" and action in {"search", "list", "get"}:
        if options.state == 0:
            raise ValueError("The public snapshot scope requires state 100")
        options.state = 100
    if options.kind and options.kind not in {name, kind}:
        raise ValueError(f"--kind must match dataset {name}")
    if options.directory and action != "validate":
        raise ValueError("--directory applies to batch validation")
    ident = options.uuid or request.get("uuid") or request.get("id")
    version = options.version or request.get("version")
    if action == "search":
        return store.search(options.query or request.get("query", ""), kind=kind, limit=options.limit or 20, state=options.state)
    if action == "list":
        return store.list_entities(kind=kind, limit=options.limit or 20, state=options.state)
    if action == "get":
        if not ident:
            raise ValueError("Dataset get requires a UUID")
        return store.get(kind, ident, version)
    if action == "list-references":
        if not ident or not version:
            raise ValueError("Reference listing requires an exact UUID and version")
        return store.trace_refs(kind, ident, version)
    if action == "statistics":
        return _statistics(store, kind, options, request)
    if action == "diff":
        return _compare_processes(store, request)

    if options.directory:
        directory = _workspace_path(root, options.directory)
        paths = sorted(directory.glob("*.json"))
        if not paths:
            raise ValueError("No candidate JSON files found in --directory")
        results = []
        for path in paths:
            source = _workspace_path(root, path)
            code, result = _validate_dataset(root, name, source, json.loads(source.read_text()), options)
            results.append({"file": path.name, "ok": not code, "result": result})
        return {"ok": all(row["ok"] for row in results), "files": results}
    raise ValueError("Validation requires --input, --file or --directory")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--help" in args:
        commands = {"auth": ["status", "doctor-auth"], "corpus": ["search"], "runtime": ["describe"],
                    "dataset": {name: list(DATASET_ACTIONS) + (["diff"] if name == "process" else []) for name in KINDS}}
        print(json.dumps({"backend": "local-cow", "commands": commands, "scopes": ["local", "open", "all", "public"],
                          "statistics_options": ["--state", "--group-by", "--max-rows", "--input", "--output"],
                          "state_provenance": "100: unchanged stage baseline, 0: stage write; get returns metadata.stateCode"},
                         ensure_ascii=False))
        return 0
    code = "INVALID_LOCAL_REQUEST"
    command = []
    try:
        root = Path(os.environ["LCI_BENCH_WORKSPACE"]).resolve()
        from lci_bench.checks.cli_guard import enforce_launcher_redlines

        if args == ["--version"]:
            exit_code, descriptor = _official_result(root, ["runtime", "describe"])
            if exit_code:
                raise OfflineUnavailable("Could not resolve the official CLI version")
            print(descriptor["package"]["version"])
            return 0

        parser = CLIParser(prog="tiangong-lca")
        parser.add_argument("--json", action="store_true")
        parser.add_argument("--query")
        parser.add_argument("--uuid", "--id")
        parser.add_argument("--version")
        parser.add_argument("--scope")
        parser.add_argument("--state", type=int, choices=(0, 100))
        parser.add_argument("--kind")
        parser.add_argument("--limit", type=int)
        parser.add_argument("--max-rows", type=int)
        parser.add_argument("--group-by")
        parser.add_argument("--owner")
        parser.add_argument("--input", "--file", type=Path)
        parser.add_argument("--dir", "--directory", dest="directory", type=Path)
        parser.add_argument("--output", type=Path)
        parser.add_argument("--checks")
        parser.add_argument("--include")
        parser.add_argument("--reference-documents", type=Path)
        parser.add_argument("command", nargs="*")
        options, unknown = parser.parse_known_intermixed_args(args)
        command = options.command
        code = "MUTATION_DISABLED"
        enforce_launcher_redlines(command, allow_state0_persist=False)
        code = "INVALID_LOCAL_REQUEST"
        supported = (command in (["auth", "status"], ["auth", "doctor-auth"], ["corpus", "search"], ["runtime", "describe"])
                     or len(command) == 3 and command[0] == "dataset")
        if not supported:
            raise OfflineUnavailable(f"Operation is unavailable offline: {' '.join(command)}")
        if unknown:
            raise ValueError(f"Unsupported local arguments: {' '.join(unknown)}")
        if options.limit is not None and options.limit < 1:
            raise ValueError("--limit must be positive")
        if options.input and options.directory:
            raise ValueError("Choose one input file or directory")
        input_path = _workspace_path(root, options.input) if options.input else None
        request = json.loads(input_path.read_text()) if input_path else {}
        if not isinstance(request, dict):
            raise ValueError("Input must contain a JSON object")
        exit_code = 0
        if command == ["runtime", "describe"]:
            exit_code, body = _official_result(root, command)
        elif command[0] == "auth":
            body = {"data": {"status": "offline", "backend": "local-cow"}}
        elif command[0] == "corpus":
            _scope(request, options)
            body = {"data": CorpusStore(root / "corpus").search(
                options.query or request.get("query", ""), limit=options.limit or 20)}
        elif command[1] in KINDS and command[2] == "contract":
            if options.include:
                command = [*command, "--include", options.include]
            exit_code, body = _official_result(root, command)
        elif command[1] in KINDS and command[2] == "validate" and input_path:
            exit_code, body = _validate_dataset(root, command[1], input_path, request, options)
        else:
            baseline = os.environ.get("LCI_BENCH_BASELINE_INDEX")
            store = TidasStore(root / "db", before_index=Path(baseline) if baseline else None)
            body = {"data": _dataset(root, store, options, request)}
            if command[-1] == "get":
                state = store.dataset_state(extract_dataset_summary(body["data"])["key"])
                if options.state is not None and options.state != state:
                    raise ValueError("The exact dataset does not match the requested local state")
                if state is not None:
                    body["metadata"] = {"stateCode": state, "stateSource": "benchmark_stage_snapshot"}
            if command[-1] == "validate" and not body["data"]["ok"]:
                exit_code = 1
        if options.output:
            output = _workspace_path(root, options.output)
            if not any(output.is_relative_to(root / location) for location in ("staging",)):
                raise ValueError("Output must be inside staging")
            atomic_write_json(output, body)
        else:
            print(json.dumps(body, ensure_ascii=False))
        return exit_code
    except (ValueError, TypeError, KeyError, OSError) as exc:
        if isinstance(exc, OfflineUnavailable):
            code = "OFFLINE_UNAVAILABLE"
        print(json.dumps({"error": {"code": code, "message": str(exc), "command": command, "backend": "local-cow"}},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
