#!/usr/bin/env python3
"""Demand Board CLI for single-operator and automated TianGong LCA data authoring."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from demand_adapters import create_adapter  # noqa: E402
from demand_adapters.base import (  # noqa: E402
    CLOSE_STATUSES,
    OUTCOME_SCHEMA,
    DemandConfigError,
    DemandConflictError,
    DemandError,
    DemandNotFoundError,
    format_utc,
)
from demand_adapters.file_adapter import FileDemandAdapter  # noqa: E402

ROOT = BIN_DIR.parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _run_dir(root: Path, demand_id: str) -> Path:
    return root / "workspace" / "runs" / demand_id


def _archive_dir(root: Path, bucket: str, demand_id: str) -> Path:
    return root / "workspace" / "archive" / bucket / demand_id


def _default_assignee(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    env_val = os.environ.get("DEMAND_ASSIGNEE", "").strip()
    if env_val:
        return env_val
    user = os.environ.get("USER") or os.environ.get("USERNAME") or "local-operator"
    return user


def _build_remapped_skeleton(root: Path, item: dict[str, Any]) -> dict[str, Any] | None:
    ref_dir = root / "workspace" / "references" / "flow-lock-v2"
    skels_path = ref_dir / "panoramic_process_skeletons.jsonl"
    if not skels_path.is_file():
        return None
    cid = str(item.get("canonical_flow_id") or "").strip()
    tref = str(item.get("target_ref") or "").strip()
    if not cid and not tref:
        return None

    remap_path = ref_dir / "locked_skeleton_flow_remapping.json"
    v1_to_v2: dict[str, str] = {}
    v2_keys: dict[str, Any] = {}
    if remap_path.is_file():
        remap = json.loads(remap_path.read_text(encoding="utf-8"))
        v1_to_v2 = remap.get("v1_to_v2_canonical_id") or {}
        v2_keys = remap.get("v2_canonical_flow_keys") or {}

    v2_to_v1: dict[str, list[str]] = {}
    for k1, k2 in v1_to_v2.items():
        v2_to_v1.setdefault(k2, []).append(k1)
    candidate_ids = {cid} | set(v2_to_v1.get(cid, [])) if cid else set()

    matched: dict[str, Any] | None = None
    for line in skels_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        sk = json.loads(line)
        if cid and sk.get("target_flow_id") in candidate_ids:
            matched = sk
            break
        if item.get("closure_status") == "SYSTEM_ASSEMBLY" and tref and sk.get("snapshot_process_key") == tref:
            matched = sk
            break
    if matched is None:
        return None

    import copy

    out = copy.deepcopy(matched)
    out["v2_target_canonical_flow_id"] = cid or matched.get("target_flow_id")
    out["v2_target_flow_key"] = tref

    def remap_exchange(ex: dict[str, Any]) -> None:
        fref = str(ex.get("flow_ref") or "").strip()
        if not fref:
            return
        mapped_cid = v1_to_v2.get(fref, fref)
        ex["v2_canonical_flow_id"] = mapped_cid
        meta = v2_keys.get(mapped_cid)
        if meta:
            ex["locked_flow_key"] = meta.get("final_flow_key")
            ex["locked_ref_unit"] = meta.get("locked_ref_unit")
            ex["locked_closure_status"] = meta.get("closure_status")
        elif fref.startswith("live:"):
            ex["locked_flow_key"] = fref.split("live:", 1)[1]

    for bucket in ("inputs", "outputs"):
        for ex in out.get(bucket) or []:
            remap_exchange(ex)
    return out


def _write_run_scaffold(root: Path, item: dict[str, Any]) -> Path:
    rdir = _run_dir(root, item["demand_id"])
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "demand.json").write_text(
        json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    skel = _build_remapped_skeleton(root, item)
    if skel is not None:
        (rdir / "skeleton.json").write_text(
            json.dumps(skel, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    hints = "\n".join(f"- `{h}`" for h in item.get("source_hints") or []) or "- (none)"
    skel_note = (
        "\n- **Skeleton**: `skeleton.json` (已自动重映射至终版锁定 `final_flow_key` 锚点)"
        if skel is not None
        else ""
    )
    readme = f"""# {item['demand_id']} — {item['title']}

- **Domain**: `{item['domain']}` | **Wave**: `{item.get('build_wave') or '-'}` | **Bundle**: `{item.get('work_bundle') or '-'}`
- **Priority**: `{item['priority']}` | **Status**: `{item['status']}` | **Flow Status**: `{item.get('flow_status') or '-'}`
- **Closure**: `{item.get('closure_status') or '-'}` | **Deliverable Target**: `{item.get('deliverable_type') or '-'}` | **SCC**: `{item.get('scc_id') or '-'}`
- **Assignee**: `{item.get('assignee') or '-'}` | **Lease until**: `{item.get('lease_until') or '-'}`
- **Target**: `{item['target_type']}` `{item.get('target_ref') or '(net-new)'}` (`{item.get('canonical_flow_id') or '-'}`){skel_note}
- **Scope**: {item.get('scope_summary') or '-'}
- **Acceptance**: {item.get('acceptance_criteria') or '-'}

## Source Hints
{hints}

## Operator Checklist
1. Check `docs/data/rules.md` (`policy.data_admission`) & `docs/data/reference-packages.md` (EF 3.1 protection) before authoring.
2. Place large PDFs/DOCX downloaded for this task in `workspace/sources/{item['demand_id']}/`.
3. Verify offline matrix closure before saving or submitting:
   `python3 bin/check_package_closure.py workspace/runs/{item['demand_id']}`
4. Run scientific review (`workflows/dataset-review/README.md`), save owner draft, read back, and submit if authorized.
5. Close the card back to the board:
   `python3 bin/demand.py close {item['demand_id']} --status submitted --result-ref <uuid@version> --summary "..."`
   (or `--status blocked` / `--status abandoned --reason-code <code_name>`).
"""
    (rdir / "README.md").write_text(readme, encoding="utf-8")
    return rdir


def _move_to_archive(root: Path, run_dir: Path, bucket: str, demand_id: str) -> str:
    dest = _archive_dir(root, bucket, demand_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.move(str(run_dir), str(dest))
    return str(dest.relative_to(root))


def cmd_pull(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    items = adapter.list_demands(
        status=args.status,
        domain=args.domain,
        wave=args.wave,
        bundle=args.bundle,
        flow_status=args.flow_status,
        priority=args.priority,
        assignee=args.assignee,
        include_expired=args.include_expired,
        limit=args.limit,
    )
    return {"schema": "tiangong-lca-workbench.demand-pull.v1", "count": len(items), "demands": items}


def cmd_show(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    return adapter.get_demand(args.demand_id)


def cmd_claim(adapter: Any, root: Path, args: argparse.Namespace) -> dict[str, Any]:
    assignee = _default_assignee(args.assignee)
    item = adapter.claim_demand(
        args.demand_id,
        assignee,
        lease_hours=args.lease_hours,
        force=args.force,
    )
    run_path = None
    if not args.no_scaffold:
        rdir = _write_run_scaffold(root, item)
        run_path = str(rdir.relative_to(root))
    return {"schema": "tiangong-lca-workbench.demand-claim.v1", "demand": item, "run_dir": run_path}


def cmd_heartbeat(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    assignee = _default_assignee(args.assignee)
    item = adapter.heartbeat_demand(args.demand_id, assignee, lease_hours=args.lease_hours)
    return {"schema": "tiangong-lca-workbench.demand-heartbeat.v1", "demand": item}


def cmd_release(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    assignee = args.assignee.strip() if args.assignee else None
    item = adapter.release_demand(args.demand_id, assignee, force=args.force)
    return {"schema": "tiangong-lca-workbench.demand-release.v1", "demand": item}


def cmd_close(adapter: Any, root: Path, args: argparse.Namespace) -> dict[str, Any]:
    item = adapter.close_demand(
        args.demand_id,
        args.status,
        assignee=args.assignee,
        reason_code=args.reason_code,
        outcome_summary=args.summary,
        result_ref=args.result_ref,
        review_id=args.review_id,
    )
    rdir = _run_dir(root, args.demand_id)
    rdir.mkdir(parents=True, exist_ok=True)

    if args.status == "abandoned" and not (rdir / "WHY.md").exists():
        why = (
            f"# Abandoned: {args.demand_id}\n\n"
            f"- **Reason code**: `{args.reason_code or 'abandoned:unspecified'}`\n"
            f"- **Closed at**: `{item.get('updated_at')}`\n"
            f"- **Summary**: {args.summary}\n"
        )
        (rdir / "WHY.md").write_text(why, encoding="utf-8")

    archived_to: str | None = None
    outcome = {
        "schema": OUTCOME_SCHEMA,
        "demand_id": args.demand_id,
        "status": args.status,
        "assignee": item.get("assignee"),
        "closed_at": item.get("updated_at") or format_utc(),
        "reason_code": item.get("reason_code"),
        "summary": args.summary,
        "result_ref": item.get("result_ref"),
        "review_id": item.get("review_id"),
        "archived_to": None,
    }
    outcome_path = rdir / "OUTCOME.json"
    outcome_path.write_text(json.dumps(outcome, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.no_archive:
        bucket: str | None = None
        if args.status in ("submitted", "published"):
            bucket = "completed"
        elif args.status == "abandoned":
            bucket = "abandoned"
        elif args.status == "blocked" and args.archive_blocked:
            bucket = "abandoned"
        if bucket:
            archived_to = _move_to_archive(root, rdir, bucket, args.demand_id)
            outcome["archived_to"] = archived_to
            archived_outcome = root / archived_to / "OUTCOME.json"
            archived_outcome.write_text(
                json.dumps(outcome, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

    return {
        "schema": "tiangong-lca-workbench.demand-close.v1",
        "demand": item,
        "outcome": outcome,
        "archived_to": archived_to,
    }


def cmd_summary(adapter: Any) -> dict[str, Any]:
    items = adapter.list_demands(include_expired=False)
    by_status = Counter(item["status"] for item in items)
    by_domain = Counter(item["domain"] for item in items)
    by_wave = Counter((item.get("build_wave") or "unspecified") for item in items)
    by_bundle = Counter((item.get("work_bundle") or "unspecified") for item in items)
    by_flow_status = Counter((item.get("flow_status") or "unspecified") for item in items)
    by_priority = Counter(item["priority"] for item in items)
    return {
        "schema": "tiangong-lca-workbench.demand-summary.v1",
        "total": len(items),
        "by_status": dict(sorted(by_status.items())),
        "by_domain": dict(sorted(by_domain.items())),
        "by_wave": dict(sorted(by_wave.items())),
        "by_bundle": dict(sorted(by_bundle.items())),
        "by_flow_status": dict(sorted(by_flow_status.items())),
        "by_priority": dict(sorted(by_priority.items())),
    }


def cmd_export_feishu_csv(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    if not isinstance(adapter, FileDemandAdapter):
        items = adapter.list_demands(include_expired=True)
        tmp_adapter = FileDemandAdapter(args.output + ".tmp.json")
        tmp_adapter.upsert_demands(items, merge=False)
        count = tmp_adapter.export_feishu_csv(args.output)
        Path(args.output + ".tmp.json").unlink(missing_ok=True)
    else:
        count = adapter.export_feishu_csv(args.output)
    return {"schema": "tiangong-lca-workbench.feishu-csv-export.v1", "exported": count, "output": args.output}


def cmd_import_feishu_csv(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    if not isinstance(adapter, FileDemandAdapter):
        raise DemandConfigError("import-feishu-csv currently supports --adapter file")
    stats = adapter.import_feishu_csv(args.csv, merge=not args.replace)
    return {"schema": "tiangong-lca-workbench.feishu-csv-import.v1", **stats}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Workbench root directory")
    parser.add_argument("--adapter", choices=("file", "feishu", "github", "console"), default=None)
    parser.add_argument("--board", help="Board file path (when --adapter file)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pull = sub.add_parser("pull", aliases=["list"], help="List demands from the board")
    p_pull.add_argument("--status")
    p_pull.add_argument("--domain")
    p_pull.add_argument("--wave")
    p_pull.add_argument("--bundle")
    p_pull.add_argument("--flow-status")
    p_pull.add_argument("--priority")
    p_pull.add_argument("--assignee")
    p_pull.add_argument("--include-expired", action="store_true")
    p_pull.add_argument("--limit", type=int)

    p_show = sub.add_parser("show", help="Show one demand card")
    p_show.add_argument("demand_id")

    p_claim = sub.add_parser("claim", help="Claim a demand and initialize workspace/runs/<id>")
    p_claim.add_argument("demand_id")
    p_claim.add_argument("--assignee")
    p_claim.add_argument("--lease-hours", type=float, default=24.0)
    p_claim.add_argument("--force", action="store_true")
    p_claim.add_argument("--no-scaffold", action="store_true")

    p_hb = sub.add_parser("heartbeat", help="Extend claim lease")
    p_hb.add_argument("demand_id")
    p_hb.add_argument("--assignee")
    p_hb.add_argument("--lease-hours", type=float, default=24.0)

    p_rel = sub.add_parser("release", help="Release claim back to open")
    p_rel.add_argument("demand_id")
    p_rel.add_argument("--assignee")
    p_rel.add_argument("--force", action="store_true")

    p_close = sub.add_parser("close", help="Report outcome and archive run directory")
    p_close.add_argument("demand_id")
    p_close.add_argument("--status", required=True, choices=CLOSE_STATUSES)
    p_close.add_argument("--summary", required=True)
    p_close.add_argument("--assignee")
    p_close.add_argument("--reason-code")
    p_close.add_argument("--result-ref")
    p_close.add_argument("--review-id")
    p_close.add_argument("--no-archive", action="store_true")
    p_close.add_argument("--archive-blocked", action="store_true")

    sub.add_parser("summary", help="Summarize counts by status, domain, priority")

    p_exp = sub.add_parser("export-feishu-csv", help="Export board to Feishu Bitable/Form CSV")
    p_exp.add_argument("--output", required=True)

    p_imp = sub.add_parser("import-feishu-csv", help="Import/merge Feishu Bitable CSV into local board")
    p_imp.add_argument("--csv", required=True)
    p_imp.add_argument("--replace", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    _load_dotenv(root / ".env")
    try:
        adapter = create_adapter(args.adapter, root=root, board_path=args.board)
        cmd = args.command
        if cmd in ("pull", "list"):
            result = cmd_pull(adapter, args)
        elif cmd == "show":
            result = cmd_show(adapter, args)
        elif cmd == "claim":
            result = cmd_claim(adapter, root, args)
        elif cmd == "heartbeat":
            result = cmd_heartbeat(adapter, args)
        elif cmd == "release":
            result = cmd_release(adapter, args)
        elif cmd == "close":
            result = cmd_close(adapter, root, args)
        elif cmd == "summary":
            result = cmd_summary(adapter)
        elif cmd == "export-feishu-csv":
            result = cmd_export_feishu_csv(adapter, args)
        elif cmd == "import-feishu-csv":
            result = cmd_import_feishu_csv(adapter, args)
        else:
            raise ValueError(f"Unsupported command: {cmd}")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (DemandNotFoundError, DemandConflictError, DemandConfigError, DemandError, ValueError, NotImplementedError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
