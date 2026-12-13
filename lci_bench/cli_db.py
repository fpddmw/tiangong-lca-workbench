"""Neutral native-TIDAS database CLI (`lci-db`) shared across all evaluated groups."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from .paradigm_configs import scientific_feedback_enabled, tiangong_tools_enabled
from .schemas import (
    KIND_TO_CATEGORY,
    atomic_write_json,
    strip_platform_fields,
    validate_submission_manifest,
)
from .store import TidasStore, extract_dataset_summary


def _is_gated_workspace(stage_root: Path) -> bool:
    mode_path = stage_root / ".bench_mode.json"
    if not mode_path.is_file():
        return False
    mode = json.loads(mode_path.read_text(encoding="utf-8"))
    return bool(mode.get("gated_writes", False))


def dispatch_db_command(
    stage_root: Path,
    command: str,
    *,
    query: str = "",
    kind: str | None = None,
    uuid_val: str | None = None,
    version: str | None = None,
    limit: int = 20,
    payload: dict[str, Any] | None = None,
    manifest: dict[str, Any] | None = None,
    allow_direct_put: bool | None = None,
) -> dict[str, Any]:
    """Execute one deterministic `lci-db` operation inside *stage_root*."""
    stage_root = Path(stage_root).resolve()
    if command == "trace-refs" and not tiangong_tools_enabled(stage_root):
        raise PermissionError("trace-refs requires the TianGong tools capability")
    if command == "check-closure":
        if not tiangong_tools_enabled(stage_root):
            raise PermissionError("check-closure requires the TianGong tools capability")
        if not scientific_feedback_enabled(stage_root):
            raise PermissionError("check-closure requires the scientific feedback capability")
    store = TidasStore(stage_root / "db")
    staging_dir = stage_root / "staging"
    manifest_path = staging_dir.parent / "submission_manifest.json"
    gated = _is_gated_workspace(stage_root) if allow_direct_put is None else (not allow_direct_put)

    if command == "search":
        return {"ok": True, "results": store.search(query, kind=kind, limit=limit)}
    if command == "list":
        return {"ok": True, "results": store.list_entities(kind=kind, limit=limit)}
    if command == "get":
        if not kind or not uuid_val:
            raise ValueError("'get' requires kind and uuid")
        return {"ok": True, "dataset": store.get(kind, uuid_val, version=version)}
    if command == "trace-refs":
        if not kind or not uuid_val or not version:
            raise ValueError("'trace-refs' requires kind, uuid, and version")
        return {"ok": True, **store.trace_refs(kind, uuid_val, version)}
    if command == "validate-schema":
        if payload is None:
            raise ValueError("'validate-schema' requires JSON payload")
        summary = extract_dataset_summary(payload)
        return {"ok": True, "key": summary["key"], "kind": summary["kind"], "issues": []}
    if command == "put":
        if gated:
            raise PermissionError(
                "Direct 'lci-db put' into db/ is disabled in gated mode; use 'stage' + 'lci-commit'."
            )
        if payload is None:
            raise ValueError("'put' requires JSON payload")
        res = store.put_dataset(payload, strip_platform=True)
        return {"ok": True, **res}
    if command == "stage":
        if payload is None:
            raise ValueError("'stage' requires JSON payload")
        cleaned = strip_platform_fields(payload)
        summary = extract_dataset_summary(cleaned)
        cat = KIND_TO_CATEGORY[summary["kind"]]
        dest = staging_dir / cat / f"{summary['uuid']}_{summary['version']}.json"
        digest = atomic_write_json(dest, summary["payload"])
        return {"ok": True, "staged": True, "key": summary["key"], "path": str(dest), "sha256": digest}
    if command == "list-staged":
        staged = []
        if staging_dir.is_dir():
            for p in sorted(staging_dir.rglob("*.json")):
                summary = extract_dataset_summary(json.loads(p.read_text(encoding="utf-8")))
                staged.append({"key": summary["key"], "path": str(p.relative_to(stage_root))})
        return {"ok": True, "staged": staged}
    if command == "check-closure":
        from .state_gate import check_workspace_closure

        return check_workspace_closure(
            stage_root, staging_dir=staging_dir,
            manifest_path=manifest_path if manifest_path.is_file() else None,
            require_manifest=False,
        )
    if command == "save-manifest":
        if manifest is None:
            raise ValueError("'save-manifest' requires manifest JSON")
        errs = validate_submission_manifest(manifest)
        if errs:
            raise ValueError("Invalid submission_manifest.json: " + "; ".join(errs))
        digest = atomic_write_json(manifest_path, manifest)
        return {"ok": True, "path": str(manifest_path), "sha256": digest}
    raise ValueError(f"Unknown lci-db command: {command!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-root", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search")
    p_search.add_argument("--query", default="")
    p_search.add_argument("--kind")
    p_search.add_argument("--limit", type=int, default=20)

    p_list = sub.add_parser("list")
    p_list.add_argument("--kind")
    p_list.add_argument("--limit", type=int, default=200)

    p_get = sub.add_parser("get")
    p_get.add_argument("--kind", required=True)
    p_get.add_argument("--uuid", required=True)
    p_get.add_argument("--version")

    p_trace = sub.add_parser("trace-refs")
    p_trace.add_argument("--kind", required=True)
    p_trace.add_argument("--uuid", required=True)
    p_trace.add_argument("--version", required=True)

    for wcmd in ("validate-schema", "put", "stage", "save-manifest"):
        pw = sub.add_parser(wcmd)
        pw.add_argument("--input", type=Path, required=True)

    sub.add_parser("list-staged")
    sub.add_parser("check-closure")

    args = parser.parse_args(argv)
    workspace = os.environ.get("LCI_BENCH_WORKSPACE")
    if workspace and args.stage_root.resolve() != Path(workspace).resolve():
        parser.error("Stage root differs from the authorized workspace")
    if args.command == "trace-refs" and not tiangong_tools_enabled(args.stage_root):
        parser.error("trace-refs requires the TianGong tools capability")
    if args.command == "check-closure":
        if not tiangong_tools_enabled(args.stage_root):
            parser.error("check-closure requires the TianGong tools capability")
        if not scientific_feedback_enabled(args.stage_root):
            parser.error("check-closure requires the scientific feedback capability")
    if args.command == "check-closure" and os.environ.get("LCI_BENCH_COMMAND_QUEUE"):
        from .queue_client import forward_command

        root = args.stage_root.resolve()
        return forward_command("tiangong-lci-tools", ["closure", str(root / "staging"), "--json"])
    kwargs: dict[str, Any] = {}
    if hasattr(args, "query"):
        kwargs["query"] = args.query
    if hasattr(args, "kind") and args.kind is not None:
        kwargs["kind"] = args.kind
    if hasattr(args, "uuid") and args.uuid is not None:
        kwargs["uuid_val"] = args.uuid
    if hasattr(args, "version") and args.version is not None:
        kwargs["version"] = args.version
    if hasattr(args, "limit"):
        kwargs["limit"] = args.limit
    if hasattr(args, "input"):
        loaded = json.loads(args.input.read_text(encoding="utf-8"))
        if args.command == "save-manifest":
            kwargs["manifest"] = loaded
        else:
            kwargs["payload"] = loaded
    res = dispatch_db_command(args.stage_root, args.command, **kwargs)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
