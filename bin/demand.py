#!/usr/bin/env python3
"""Demand Board CLI for single-operator and automated TianGong LCA data authoring."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import sys
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import central_packages  # noqa: E402
from demand_adapters import FeishuBitableAdapter, create_adapter  # noqa: E402
from demand_adapters.base import (  # noqa: E402
    CLOSE_STATUSES,
    DemandConfigError,
    DemandConflictError,
    DemandError,
    DemandNotFoundError,
    effective_status,
    resolve_operator_assignee,
    utc_now,
)
from demand_adapters.file_adapter import FileDemandAdapter  # noqa: E402
from demand_adapters.package_board import guard_legacy_demand  # noqa: E402
from demand_archive import close_and_archive, demand_path, validate_demand_id, verify_local_card  # noqa: E402
from env_run import read_env  # noqa: E402
from flow_registry import (  # noqa: E402
    DependencyGraphContext,
    load_overlay,
    register_overlay_flow,
    resolve_overlay_path,
    verify_overlay_flow,
)

from work_modes import extract_explicit_work_mode, is_atomic_runnable_mode, is_package_managed_item  # noqa: E402

ROOT = BIN_DIR.parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for key, value in read_env(env_path).items():
        os.environ.setdefault(key, value)


def _run_dir(root: Path, demand_id: str) -> Path:
    validate_demand_id(demand_id)
    return demand_path(root, root / "workspace/runs" / demand_id)


def _resolve_assignee(
    explicit: str | None,
    *,
    adapter: Any = None,
    allow_foreign: bool = False,
    optional_when_local_unconfigured: bool = False,
) -> str | None:
    is_remote = adapter is not None and not isinstance(adapter, FileDemandAdapter)
    configured = os.environ.get("DEMAND_ASSIGNEE", "").strip() or None
    return resolve_operator_assignee(
        explicit,
        configured=configured,
        is_remote=is_remote,
        allow_foreign=allow_foreign,
        optional_when_local_unconfigured=optional_when_local_unconfigured,
    )


def _default_assignee(explicit: str | None) -> str:
    resolved = _resolve_assignee(explicit, adapter=None)
    assert resolved is not None
    return resolved


_CLOSURE_LABELS = {
    "TO_BUILD": "新建中国单元过程（CN Unit Process）",
    "WASTE_HUB": "新建/补齐废弃物末端处置单元（Waste Hub）",
    "POISONED_REPLACE": "替换污染/低质量过程基线",
    "SYSTEM_ASSEMBLY": "系统装配层（Model + Resulting Process）",
    "ELECTRICITY": "电力数据复核与更新",
    "PAYWALL_CHECK": "付费文献核查与入库评估",
}


def _plain_flow_status(flow_status: str | None, target_ref: str | None) -> str:
    fs = (flow_status or "").strip()
    tref = (target_ref or "").strip()
    if tref.startswith("TO_CREATE_IN_DW:"):
        return f"{fs or '需新建净新流'}（须随 Process 一并新建 Flow UUID，保存读回后运行 `bin/demand.py register-flow`）"
    if not fs:
        return "-"
    return fs


def _build_remapped_skeleton(
    root: Path, item: dict[str, Any], *, overlay_path: Path | None = None
) -> dict[str, Any] | None:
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

    overlay_by_cid, _ = load_overlay(resolve_overlay_path(root, overlay_path))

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
    target_cid = cid or str(matched.get("target_flow_id") or "")
    out["v2_target_canonical_flow_id"] = target_cid
    effective_target_ref = tref
    if target_cid in overlay_by_cid and (not tref or tref.startswith("TO_CREATE_IN_DW:")):
        ov_target = overlay_by_cid[target_cid]
        effective_target_ref = str(ov_target.get("flow_key") or "")
        if tref:
            out["v2_target_legacy_placeholder"] = tref
    out["v2_target_flow_key"] = effective_target_ref
    target_meta = v2_keys.get(target_cid) or {}
    locked_target_unit = str(target_meta.get("locked_ref_unit") or "").strip()
    if not locked_target_unit and target_cid in overlay_by_cid:
        locked_target_unit = str(overlay_by_cid[target_cid].get("ref_unit") or "").strip()
    if locked_target_unit and out.get("ref_unit") and str(out["ref_unit"]).strip() != locked_target_unit:
        old_unit = str(out["ref_unit"]).strip()
        out["legacy_skeleton_ref_unit"] = old_unit
        out["ref_unit"] = locked_target_unit
        out["unit_basis_warning"] = (
            f"Legacy skeleton was authored per 1 {old_unit}; target locked unit is {locked_target_unit}. "
            f"Author quantities per 1 {locked_target_unit} from primary evidence "
            f"(do not copy legacy {old_unit} amounts verbatim)."
        )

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
        if mapped_cid in overlay_by_cid:
            ov = overlay_by_cid[mapped_cid]
            if meta and str(meta.get("final_flow_key") or "").startswith("TO_CREATE_IN_DW:"):
                ex["legacy_placeholder"] = meta.get("final_flow_key")
            ex["locked_flow_key"] = ov.get("flow_key")
            ex["locked_ref_unit"] = ov.get("ref_unit") or (meta.get("locked_ref_unit") if meta else None)
            ex["locked_closure_status"] = f"OVERLAY_{str(ov.get('status') or 'state0_saved').upper()}"
            ex["overlay_origin_demand_id"] = ov.get("origin_demand_id")
        if ex.get("is_qref") and locked_target_unit:
            if ex.get("unit") and str(ex["unit"]).strip() != locked_target_unit:
                ex["legacy_unit"] = ex["unit"]
                ex["unit"] = locked_target_unit
            if effective_target_ref:
                ex["locked_flow_key"] = effective_target_ref
            ex["locked_ref_unit"] = locked_target_unit

    for bucket in ("inputs", "outputs"):
        for ex in out.get(bucket) or []:
            remap_exchange(ex)
    return out


def _write_run_scaffold(
    root: Path,
    item: dict[str, Any],
    *,
    dep_report: dict[str, Any] | None = None,
    overlay_path: Path | None = None,
) -> Path:
    rdir = _run_dir(root, item["demand_id"])
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "demand.json").write_text(
        json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    skel = _build_remapped_skeleton(root, item, overlay_path=overlay_path)
    if skel is not None:
        (rdir / "skeleton.json").write_text(
            json.dumps(skel, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if dep_report is None:
        dep_report = DependencyGraphContext(root, overlay_path=overlay_path).evaluate(item)

    hints = "\n".join(f"- `{h}`" for h in item.get("source_hints") or []) or "- (none)"
    skel_note = (
        "\n- **Skeleton**: `skeleton.json` (已自动重映射至终版锁定及增量回流 `flow_key` 锚点)"
        if skel is not None
        else ""
    )
    closure_raw = item.get("closure_status") or "-"
    closure_label = _CLOSURE_LABELS.get(closure_raw, closure_raw)
    flow_note = _plain_flow_status(item.get("flow_status"), item.get("target_ref"))

    dep_lines: list[str] = []
    if dep_report.get("resolved_overlay_deps"):
        for dep in dep_report["resolved_overlay_deps"]:
            dep_lines.append(
                f"- [已回流解锁] `{dep['canonical_flow_id']}` → `{dep.get('flow_key')}` "
                f"(`{dep.get('ref_unit')}`, `{dep.get('status')}`, 来自 `{dep.get('origin_demand_id') or '-'}`)"
            )
    if dep_report.get("blocking_flow_deps"):
        for blk in dep_report["blocking_flow_deps"]:
            dep_lines.append(
                f"- [未注册净新流] `{blk['canonical_flow_id']}` (上游 `{blk.get('upstream_demand_id') or '-'}`)"
            )
    if dep_report.get("advisory_process_deps"):
        for adv in dep_report["advisory_process_deps"]:
            dep_lines.append(
                f"- [参考前驱] `{adv['skeleton_id']}` (需求 `{adv.get('upstream_demand_id') or '-'}`, "
                f"状态 `{adv.get('upstream_status') or '-'}`, Flow就绪 `{adv.get('flow_uuid_resolved')}`)"
            )
    dep_section = "\n".join(dep_lines) or "- 无待阻塞上游依赖。"

    did = item["demand_id"]
    readme = f"""# {did} — {item['title']}

> 开放工作区单兵闭环执行指南见根目录 [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md)。

- **Domain**: `{item['domain']}` | **Wave**: `{item.get('build_wave') or '-'}` | **Bundle**: `{item.get('work_bundle') or '-'}`
- **Priority**: `{item['priority']}` | **Status**: `{item['status']}`
- **任务类型**: `{closure_raw}` — {closure_label}
- **Flow 状态**: {flow_note}
- **交付目标**: `{item.get('deliverable_type') or '-'}` | **耦合环 (SCC)**: `{item.get('scc_id') or '-'}`
- **Assignee**: `{item.get('assignee') or '-'}` | **Lease until**: `{item.get('lease_until') or '-'}`
- **Target**: `{item['target_type']}` `{item.get('target_ref') or '(net-new)'}` (`{item.get('canonical_flow_id') or '-'}`){skel_note}
- **Scope**: {item.get('scope_summary') or '-'}
- **Acceptance**: {item.get('acceptance_criteria') or '-'}

## 上游依赖状态（DAG）
{dep_section}

## Source Hints
{hints}

## Worker 执行清单
1. 先核红线与守则：`docs/data/rules.md` (`policy.data_admission`)、`docs/data/reference-packages.md` (EF 3.1 保护) 与 `docs/data/mass-balance-checklist.md`。
2. 文献检索/下载与 PDF 解析统一在隔离现场执行：`python3 bin/env_run.py research --cwd workspace/runs/{did} ...`，原始文献放 `workspace/sources/{did}/`。
3. 如需新建或更新 Flow，先经 `python3 bin/flow_tool.py build|update|validate` 通过 SDK + `tidas_flows.yaml` + 官方 CLI 四重门禁；编写 Process 候选后运行离线闭环与 CLI 静态校验：
   `python3 bin/check_package_closure.py workspace/runs/{did}`
   以及 `dataset validate` + `composeFlowName` 长度检查（见 `WORKER_PROTOCOL.md`）。
4. 完成科学独审（`workflows/dataset-review/科学独审.md`），按 **`Source -> Flow -> 读回 -> (若净新流则 register-flow) -> Process -> 读回 -> 在线校验`** 顺序落库 `state=0`。
5. 如本单新建了 `Flow` 替换 `TO_CREATE_IN_DW` 或存在受影响的现库旧边待维护者批量迁改，先生成 `console_action_needed.json` 并运行：
   `python3 bin/demand.py export-console-issue {did}`
6. 回写看板并自动归档：
   `python3 bin/demand.py close {did} --assignee "{item['assignee']}" --status draft_for_review --reason-code draft_saved:ready-for-submit --result-ref <uuid@version> --summary "..."`
   （已获准并完成正式送审用 `--status submitted --review-id <id>`；真阻塞用 `--status blocked`；触发红线或废弃用 `--status abandoned --reason-code <code_name>`）。
"""
    (rdir / "README.md").write_text(readme, encoding="utf-8")
    return rdir


def _single_card_eligible(item: dict[str, Any]) -> bool:
    mode = extract_explicit_work_mode(item, strict=False, allow_board_gates=True)
    return not is_package_managed_item(item) and is_atomic_runnable_mode(mode)


def _override_reason(args: argparse.Namespace) -> str | None:
    if not getattr(args, "allow_package_override", False):
        return None
    reason = (getattr(args, "override_reason", None) or "").strip()
    if not reason:
        raise ValueError("Explicit --override-reason is required when using --allow-package-override")
    return reason


def _package_override(root: Path, adapter: Any, args: argparse.Namespace) -> dict[str, Any] | None:
    reason = _override_reason(args)
    operator = (args.assignee or os.environ.get("DEMAND_ASSIGNEE") or "").strip()
    audit = guard_legacy_demand(root, adapter, args.demand_id, args.command,
                               allow_package_override=reason is not None,
                               override_reason=reason, operator=operator)
    if audit is not None:
        return audit
    if getattr(adapter, "supports_package_override", False) is True:
        # The adapter checks the current row immediately before writing.
        return None
    if _single_card_eligible(adapter.get_demand(args.demand_id)):
        return None
    guard_reason = "This demand is excluded from single-card work."
    if reason is None:
        raise DemandConflictError(guard_reason)
    audit = {
        "overridden": True,
        "operation": args.command,
        "demand_id": args.demand_id,
        "reason": reason,
        "guard_reason": guard_reason,
    }
    if operator:
        audit["operator"] = operator
        audit["recorded_at"] = utc_now().isoformat(timespec="seconds").replace("+00:00", "Z")
    return audit


def cmd_pull(adapter: Any, root: Path, args: argparse.Namespace) -> dict[str, Any]:
    allow_package_override = _override_reason(args) is not None
    filters = dict(
        status=args.status,
        domain=args.domain,
        wave=args.wave,
        bundle=args.bundle,
        flow_status=args.flow_status,
        priority=args.priority,
        assignee=args.assignee,
        include_expired=args.include_expired,
    )
    if isinstance(adapter, FeishuBitableAdapter):
        filters["include_package_managed"] = allow_package_override
    if args.ready_only and isinstance(adapter, FeishuBitableAdapter):
        items, all_demands = adapter.list_demands_with_context(**filters)
    else:
        items = adapter.list_demands(**filters)
        all_demands = adapter.list_demands(include_expired=True) if args.ready_only else []
    if not allow_package_override:
        items = [item for item in items if _single_card_eligible(item)]
    if args.ready_only:
        ctx = DependencyGraphContext(root, all_demands=all_demands, overlay_path=args.overlay)
        ready = []
        for item in items:
            if ctx.evaluate(item)["ready"]:
                ready.append({**item, "dependency_ready": True})
                if args.limit is not None and len(ready) >= args.limit:
                    break
        items = ready
    items = items[:args.limit]
    return {"schema": "tiangong-lca-workbench.demand-pull.v1", "count": len(items), "demands": items}


def cmd_show(adapter: Any, args: argparse.Namespace) -> dict[str, Any]:
    return adapter.get_demand(args.demand_id)


def cmd_check_deps(adapter: Any, root: Path, args: argparse.Namespace) -> dict[str, Any]:
    item = adapter.get_demand(args.demand_id)
    ctx = DependencyGraphContext(
        root,
        all_demands=adapter.list_demands(include_expired=True),
        overlay_path=args.overlay,
    )
    return ctx.evaluate(item)


def cmd_claim(
    adapter: Any,
    root: Path,
    args: argparse.Namespace,
    *,
    package_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _run_dir(root, args.demand_id)
    assignee = _resolve_assignee(
        args.assignee,
        adapter=adapter,
        allow_foreign=getattr(args, "allow_foreign_assignee", False),
    )
    pre_item = adapter.get_demand(args.demand_id)
    ctx = DependencyGraphContext(
        root,
        all_demands=adapter.list_demands(include_expired=True),
        overlay_path=args.overlay,
    )
    dep_report = ctx.evaluate(pre_item)
    blockers = dep_report.get("blocking_flow_deps") or []
    already_held = pre_item.get("assignee") == assignee and effective_status(pre_item) == "claimed"
    if blockers and not (already_held or args.allow_unresolved_deps or args.force):
        blocker_desc = ", ".join(
            f"{b['canonical_flow_id']} (upstream: {b.get('upstream_demand_id') or 'unknown'}, placeholder: {b['placeholder']})"
            for b in blockers
        )
        raise DemandConflictError(
            f"{args.demand_id} has {len(blockers)} unresolved upstream TO_CREATE_IN_DW flow dependencies: "
            f"{blocker_desc}. Register verified upstream flows via `bin/demand.py register-flow` first, "
            "or pass --allow-unresolved-deps for explicit co-work within the same SCC."
        )

    claim_kwargs: dict[str, Any] = {"lease_hours": args.lease_hours, "force": args.force}
    if package_override is not None and getattr(adapter, "supports_package_override", False) is True:
        claim_kwargs["allow_package_override"] = True
    item = adapter.claim_demand(args.demand_id, assignee, **claim_kwargs)
    run_path = None
    if not args.no_scaffold:
        rdir = _run_dir(root, args.demand_id)
        if already_held and item["claimed_at"] == pre_item["claimed_at"] and (rdir / "demand.json").is_file():
            verify_local_card(root, rdir, args.demand_id)
        else:
            rdir = _write_run_scaffold(root, item, dep_report=dep_report, overlay_path=args.overlay)
        run_path = str(rdir.relative_to(root))
    payload = {
        "schema": "tiangong-lca-workbench.demand-claim.v1",
        "demand": item,
        "run_dir": run_path,
        "dependencies": dep_report,
    }
    return payload


def cmd_heartbeat(
    adapter: Any,
    args: argparse.Namespace,
    *,
    package_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    assignee = _resolve_assignee(
        args.assignee,
        adapter=adapter,
        allow_foreign=getattr(args, "allow_foreign_assignee", False),
    )
    hb_kwargs: dict[str, Any] = {"lease_hours": args.lease_hours}
    if package_override is not None and getattr(adapter, "supports_package_override", False) is True:
        hb_kwargs["allow_package_override"] = True
    item = adapter.heartbeat_demand(args.demand_id, assignee, **hb_kwargs)
    return {"schema": "tiangong-lca-workbench.demand-heartbeat.v1", "demand": item}


def cmd_release(
    adapter: Any,
    args: argparse.Namespace,
    *,
    package_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if args.force and not (args.assignee and args.assignee.strip()):
        assignee = None
    else:
        assignee = _resolve_assignee(
            args.assignee,
            adapter=adapter,
            allow_foreign=getattr(args, "allow_foreign_assignee", False),
            optional_when_local_unconfigured=True,
        )
    rel_kwargs: dict[str, Any] = {"force": args.force}
    if package_override is not None and getattr(adapter, "supports_package_override", False) is True:
        rel_kwargs["allow_package_override"] = True
    item = adapter.release_demand(args.demand_id, assignee, **rel_kwargs)
    return {"schema": "tiangong-lca-workbench.demand-release.v1", "demand": item}


def cmd_close(
    adapter: Any,
    root: Path,
    args: argparse.Namespace,
    *,
    package_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    assignee = _resolve_assignee(
        args.assignee,
        adapter=adapter,
        allow_foreign=getattr(args, "allow_foreign_assignee", False),
    )
    item, outcome = close_and_archive(
        adapter,
        root,
        args,
        assignee=assignee,
        package_override=package_override,
    )
    return {
        "schema": "tiangong-lca-workbench.demand-close.v1",
        "demand": item,
        "outcome": outcome,
        "archived_to": outcome["archived_to"],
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


def cmd_register_flow(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    overlay_target = resolve_overlay_path(root, args.overlay)
    registrar = _resolve_assignee(
        args.registered_by,
        adapter=None,
        allow_foreign=getattr(args, "allow_foreign_assignee", False),
    )
    verifier = (
        _resolve_assignee(
            args.verified_by,
            adapter=None,
            allow_foreign=getattr(args, "allow_foreign_assignee", False),
        )
        if getattr(args, "verified_by", None)
        else registrar
    )
    entry = register_overlay_flow(
        root,
        canonical_flow_id=args.canonical_id,
        flow_key=args.flow_key,
        ref_unit=args.unit,
        origin_demand_id=args.demand_id,
        status=args.status,
        flow_type=args.flow_type,
        base_name_zh=args.name_zh or "",
        base_name_en=args.name_en or "",
        replaces_legacy_flow_key=args.replaces,
        readback_ref=args.readback,
        registered_by=registrar,
        force=args.force,
        overlay_path=args.overlay,
        review_status=getattr(args, "review_status", "provisional") or "provisional",
        verified_by=verifier,
        override_reason=getattr(args, "override_reason", None),
    )
    rel_overlay = str(overlay_target.relative_to(root)) if overlay_target.is_relative_to(root) else str(overlay_target)
    return {
        "schema": "tiangong-lca-workbench.flow-registry-register.v1",
        "overlay_path": rel_overlay,
        "entry": entry,
    }


def cmd_verify_flow(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    overlay_target = resolve_overlay_path(root, args.overlay)
    verifier = _resolve_assignee(
        args.verified_by,
        adapter=None,
        allow_foreign=getattr(args, "allow_foreign_assignee", False),
    )
    entry = verify_overlay_flow(
        root,
        canonical_flow_id=args.canonical_id,
        verified_by=verifier,
        flow_key=args.flow_key,
        note=args.note,
        overlay_path=args.overlay,
    )
    rel_overlay = str(overlay_target.relative_to(root)) if overlay_target.is_relative_to(root) else str(overlay_target)
    return {
        "schema": "tiangong-lca-workbench.flow-registry-verify.v1",
        "overlay_path": rel_overlay,
        "entry": entry,
    }


def cmd_list_overlay(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    overlay_target = resolve_overlay_path(root, args.overlay)
    by_cid, _ = load_overlay(overlay_target)
    entries = [by_cid[cid] for cid in sorted(by_cid.keys())]
    review_filter = getattr(args, "review_status", None)
    if review_filter:
        entries = [
            entry for entry in entries
            if (entry.get("review_status") or "provisional") == review_filter
        ]
    rel_overlay = str(overlay_target.relative_to(root)) if overlay_target.is_relative_to(root) else str(overlay_target)
    return {
        "schema": "tiangong-lca-workbench.flow-registry-list.v1",
        "overlay_path": rel_overlay,
        "count": len(entries),
        "entries": entries,
    }


def _find_console_action_file(root: Path, demand_id: str, explicit: Path | None) -> Path:
    if explicit is not None:
        if not explicit.is_file():
            raise DemandNotFoundError(f"console_action_needed file not found: {explicit}")
        return explicit
    candidates = [
        root / "workspace" / "runs" / demand_id / "console_action_needed.json",
        root / "workspace" / "archive" / "draft-saved" / demand_id / "console_action_needed.json",
        root / "workspace" / "archive" / "completed" / demand_id / "console_action_needed.json",
        root / "workspace" / "archive" / "abandoned" / demand_id / "console_action_needed.json",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise DemandNotFoundError(
        f"console_action_needed.json not found for '{demand_id}' under workspace/runs or workspace/archive"
    )


def _validate_console_action_doc(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise ValueError("Invalid console_action_needed.json: root must be a JSON object (see schemas/console-action.schema.json)")
    for req_key in ("schema", "generated_at", "demand_id", "persistence_status"):
        if not isinstance(doc.get(req_key), str) or not doc[req_key].strip():
            raise ValueError(
                f"Invalid console_action_needed.json: missing or invalid '{req_key}' (see schemas/console-action.schema.json)"
            )
    if doc["schema"] != "tiangong-lca-workbench.console-action-needed.v1":
        raise ValueError(
            f"Invalid console_action_needed.json: unexpected schema '{doc['schema']}' (see schemas/console-action.schema.json)"
        )
    blk_list = doc.get("blocking_prerequisites")
    if blk_list is not None:
        if not isinstance(blk_list, list):
            raise ValueError(
                "Invalid console_action_needed.json: 'blocking_prerequisites' must be an array of objects (see schemas/console-action.schema.json)"
            )
        for idx, blk in enumerate(blk_list):
            if not isinstance(blk, dict) or not isinstance(blk.get("action"), str) or not isinstance(blk.get("status"), str):
                raise ValueError(
                    f"Invalid console_action_needed.json: blocking_prerequisites[{idx}] must be an object with 'action' and 'status' (see schemas/console-action.schema.json)"
                )
    mig = doc.get("post_publish_console_migration")
    if mig is not None:
        if not isinstance(mig, dict):
            raise ValueError(
                "Invalid console_action_needed.json: 'post_publish_console_migration' must be an object (see schemas/console-action.schema.json)"
            )
        for sub_key in ("legacy_held_flow", "target_locked_flow"):
            sub_val = mig.get(sub_key)
            if sub_val is not None and not isinstance(sub_val, dict):
                raise ValueError(
                    f"Invalid console_action_needed.json: post_publish_console_migration.{sub_key} must be an object (see schemas/console-action.schema.json)"
                )
    for top_dict_key in ("target_legacy_flow", "target_locked_flow", "net_new_artifacts", "downstream_workbench_backflow"):
        val = doc.get(top_dict_key)
        if val is not None and not isinstance(val, dict):
            raise ValueError(
                f"Invalid console_action_needed.json: '{top_dict_key}' must be an object (see schemas/console-action.schema.json)"
            )
    net_new = doc.get("net_new_artifacts")
    if isinstance(net_new, dict):
        for art_key in ("flow", "process", "source"):
            art_val = net_new.get(art_key)
            if art_val is not None and not isinstance(art_val, dict):
                raise ValueError(
                    f"Invalid console_action_needed.json: net_new_artifacts.{art_key} must be an object (see schemas/console-action.schema.json)"
                )
    return doc


def _render_console_issue_markdown(doc: dict[str, Any], source_rel: str) -> tuple[str, str]:
    doc = _validate_console_action_doc(doc)
    demand_id = str(doc.get("demand_id") or "UNKNOWN")
    mig = doc.get("post_publish_console_migration") or {}
    action_type = str(mig.get("action_type") or doc.get("action_type") or "CONSOLE_POST_PUBLISH_MIGRATION")
    legacy = mig.get("legacy_held_flow") or doc.get("target_legacy_flow") or {}
    locked_target = mig.get("target_locked_flow") or doc.get("target_locked_flow") or {}
    flow_target = legacy or locked_target
    is_locked_cleanup = bool(locked_target and not legacy)
    flow_target_key = (
        f"{flow_target.get('uuid')}@{flow_target.get('version')}"
        if flow_target.get("uuid") and flow_target.get("version")
        else str(flow_target.get("flow_key") or mig.get("legacy_flow_key") or "-")
    )
    net_new = doc.get("net_new_artifacts") or {}
    new_flow = net_new.get("flow") or {}
    has_new_flow = bool((new_flow.get("uuid") and new_flow.get("version")) or mig.get("replacement_clean_flow"))
    new_flow_key = (
        f"{new_flow.get('uuid')}@{new_flow.get('version')}"
        if new_flow.get("uuid") and new_flow.get("version")
        else str(mig.get("replacement_clean_flow") or "-")
    )
    new_proc = net_new.get("process") or {}
    new_proc_key = (
        f"{new_proc.get('uuid')}@{new_proc.get('version')}"
        if new_proc.get("uuid") and new_proc.get("version")
        else "-"
    )
    edge_count = mig.get("affected_live_consumer_edge_count")
    edge_text = str(edge_count) if edge_count is not None else "-"
    conv_factor = mig.get("conversion_factor_m3_to_kg")
    conv_std = mig.get("conversion_standard") or "-"
    audit_warn = mig.get("audit_warning") or "Verify every consumer edge unit before applying conversion."
    persistence_status = str(doc.get("persistence_status") or "-")

    if has_new_flow or not is_locked_cleanup:
        title = f"[needs-console] {demand_id}: {action_type} ({flow_target_key} -> {new_flow_key})"
    else:
        title = f"[needs-console] {demand_id}: {action_type} ({flow_target_key})"

    if has_new_flow or not is_locked_cleanup:
        flow_artifact_line = (
            f"- **Clean Flow**: `{new_flow_key}` (`{new_flow.get('canonical_key') or '-'}`, "
            f"`{new_flow.get('reference_property', {}).get('unit') or '-'}`, "
            f"`{new_flow.get('baseName_zh') or '-'} / {new_flow.get('baseName_en') or '-'}`)"
        )
    else:
        flow_artifact_line = (
            f"- **Target Locked Flow (No Net-New Flow)**: `{flow_target_key}` "
            f"(`{flow_target.get('unit') or '-'}`)"
        )

    lines = [
        f"## Maintainer Migration Action Request: `{demand_id}`",
        "",
        f"- **Demand ID**: `{demand_id}` | **Wave**: `{doc.get('wave') or '-'}` | **Priority**: `{doc.get('priority') or '-'}`",
        f"- **Action Type**: `{action_type}`",
        f"- **Persistence Status**: `{persistence_status}`",
        f"- **Source Artifact**: `{source_rel}`",
        "",
        "### 1. New Workbench Artifacts (Saved & Readback Verified)",
        flow_artifact_line,
        f"- **Supporting Process**: `{new_proc_key}` (`{new_proc.get('location') or '-'}`)",
    ]
    if net_new.get("source"):
        src = net_new["source"]
        lines.append(f"- **Supporting Source**: `{src.get('uuid') or '-'}@{src.get('version') or '-'}`")
    if doc.get("verified_readbacks"):
        lines.extend(["", "### 2. Verified Readbacks"])
        for k, v in doc["verified_readbacks"].items():
            lines.append(f"- `{k}`: `{json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v}`")
    if doc.get("blocking_prerequisites"):
        lines.extend(["", "### 3. Blocking Prerequisites Before Migration Execution"])
        for blk in doc["blocking_prerequisites"]:
            lines.append(
                f"- **{blk.get('action') or '-'}** (`{blk.get('status') or '-'}`, owner `{blk.get('owner') or '-'}`): {blk.get('notes') or ''}"
            )
    if is_locked_cleanup:
        lines.extend(
            [
                "",
                "### 4. Locked Flow Metadata Cleanup Scope",
                f"- **Target Locked Flow**: `{flow_target_key}` (unit: `{flow_target.get('unit') or '-'}`, current label: `{flow_target.get('current_flowProperties_label') or '-'}`)",
                f"- **Affected Consumer Edges**: `{edge_text}`",
            ]
        )
        if conv_factor is not None or conv_std != "-":
            lines.append(f"- **Conversion Factor / Standard**: `{conv_factor if conv_factor is not None else '-'}` ({conv_std})")
        lines.append(f"- **Audit Warning**: {audit_warn}")
    else:
        lines.extend(
            [
                "",
                "### 4. Legacy Flow & Downstream Migration Scope",
                f"- **Legacy Flow**: `{flow_target_key}` (legacy unit: `{flow_target.get('legacy_unit') or '-'}`)",
                f"- **Affected Consumer Edges**: `{edge_text}`",
                f"- **Conversion Factor / Standard**: `{conv_factor if conv_factor is not None else '-'}` ({conv_std})",
                f"- **Pre-Scale Audit Warning**: {audit_warn}",
            ]
        )
    if flow_target.get("defects"):
        defect_label = "Target Flow Defects" if is_locked_cleanup else "Legacy Defects"
        lines.append(f"- **{defect_label}**: " + "; ".join(str(d) for d in flow_target["defects"]))

    backflow = doc.get("downstream_workbench_backflow") or {}
    if backflow:
        lines.extend(
            [
                "",
                "### 5. Workbench Overlay Backflow Impact",
                f"- **Blocked Downstream Skeletons (`{backflow.get('blocked_downstream_skeleton_count', 0)}`)**: "
                + ", ".join(f"`{s}`" for s in (backflow.get("blocked_downstream_skeletons") or [])),
            ]
        )

    excerpt = json.dumps(doc, ensure_ascii=False, indent=2)
    lines.extend(["", "### 6. Structured `console_action_needed.json` Payload", "```json", excerpt, "```", ""])
    return title, "\n".join(lines)


def cmd_export_console_issue(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    src = _find_console_action_file(root, args.demand_id, args.input)
    doc = json.loads(src.read_text(encoding="utf-8"))
    src_rel = str(src.relative_to(root)) if src.is_relative_to(root) else str(src)
    title, markdown = _render_console_issue_markdown(doc, src_rel)
    out_path_str: str | None = None
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        out_path_str = str(out_path)
    return {
        "schema": "tiangong-lca-workbench.console-issue-export.v1",
        "demand_id": doc.get("demand_id") or args.demand_id,
        "source_file": src_rel,
        "suggested_title": title,
        "labels": ["needs-console", "leader-action"],
        "output_path": out_path_str,
        "markdown": markdown,
    }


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
    p_pull.add_argument("--ready-only", action="store_true", help="Only return demands with all upstream TO_CREATE_IN_DW flow deps satisfied")
    p_pull.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")
    p_pull.add_argument("--limit", type=int)
    p_pull.add_argument("--allow-package-override", action="store_true", help="Include package-managed and gated rows")
    p_pull.add_argument("--override-reason", help="Explicit reason for including gated rows")

    p_show = sub.add_parser("show", help="Show one demand card")
    p_show.add_argument("demand_id")

    p_deps = sub.add_parser("check-deps", help="Inspect upstream TO_CREATE_IN_DW & DAG dependencies for one demand")
    p_deps.add_argument("demand_id")
    p_deps.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")
    p_deps.add_argument("--strict", action="store_true", help="Exit with code 1 if blocking dependencies remain")

    p_claim = sub.add_parser("claim", help="Claim a demand and initialize workspace/runs/<id>")
    p_claim.add_argument("demand_id")
    p_claim.add_argument("--assignee")
    p_claim.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_claim.add_argument("--lease-hours", type=float, default=24.0)
    p_claim.add_argument("--force", action="store_true")
    p_claim.add_argument("--allow-unresolved-deps", action="store_true", help="Allow claiming despite unresolved upstream TO_CREATE_IN_DW flows (e.g. same-SCC co-work)")
    p_claim.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")
    p_claim.add_argument("--no-scaffold", action="store_true")
    p_claim.add_argument("--allow-package-override", action="store_true", help="Allow lead/operator override of central package single-card guard with explicit reason")
    p_claim.add_argument("--override-reason", help="Explicit audit reason required when using --allow-package-override")

    p_hb = sub.add_parser("heartbeat", help="Extend claim lease")
    p_hb.add_argument("demand_id")
    p_hb.add_argument("--assignee")
    p_hb.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_hb.add_argument("--lease-hours", type=float, default=24.0)
    p_hb.add_argument("--allow-package-override", action="store_true", help="Allow lead/operator override of central package single-card guard with explicit reason")
    p_hb.add_argument("--override-reason", help="Explicit audit reason required when using --allow-package-override")

    p_rel = sub.add_parser("release", help="Release claim back to open")
    p_rel.add_argument("demand_id")
    p_rel.add_argument("--assignee")
    p_rel.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_rel.add_argument("--force", action="store_true")
    p_rel.add_argument("--allow-package-override", action="store_true", help="Allow lead/operator override of central package single-card guard with explicit reason")
    p_rel.add_argument("--override-reason", help="Explicit audit reason required when using --allow-package-override")

    p_close = sub.add_parser("close", help="Report outcome and archive run directory")
    p_close.add_argument("demand_id")
    p_close.add_argument("--status", required=True, choices=CLOSE_STATUSES)
    p_close.add_argument("--summary", required=True)
    p_close.add_argument("--assignee")
    p_close.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_close.add_argument("--allow-package-override", action="store_true", help="Allow lead/operator override of central package single-card guard with explicit reason")
    p_close.add_argument("--override-reason", help="Explicit audit reason required when using --allow-package-override")
    p_close.add_argument("--reason-code")
    p_close.add_argument("--result-ref")
    p_close.add_argument("--review-id")
    p_close.add_argument("--receipt-id", help="Original receipt ID for this close fact")
    p_close.add_argument("--no-archive", action="store_true")
    p_close.add_argument("--archive-blocked", action="store_true")
    p_close.add_argument("--human-minutes", type=float, help="Active human operator minutes spent on this demand")
    p_close.add_argument("--human-interventions", type=int, help="Count of human manual interventions")
    p_close.add_argument("--review-rounds", type=int, help="Number of review/validation rounds before close")
    p_close.add_argument(
        "--first-pass",
        nargs="?",
        const="true",
        choices=("true", "false"),
        help="Whether the deliverable passed review/validation on the first pass (true/false)",
    )
    p_close.add_argument("--host-profile", help="Execution host profile used (e.g. codex, dsh, devin, antigravity)")
    p_close.add_argument("--blocker-category", help="Normalized blocker category when blocked or slowed")

    sub.add_parser("summary", help="Summarize counts by status, domain, priority")

    p_reg = sub.add_parser("register-flow", help="Register a verified net-new Flow UUID in flow_registry_overlay.jsonl")
    p_reg.add_argument("--canonical-id", required=True)
    p_reg.add_argument("--flow-key", required=True)
    p_reg.add_argument("--unit", required=True)
    p_reg.add_argument("--demand-id", required=True)
    p_reg.add_argument("--status", choices=("state0_saved", "submitted", "state100_published"), default="state0_saved")
    p_reg.add_argument("--flow-type", default="Product flow")
    p_reg.add_argument("--name-zh")
    p_reg.add_argument("--name-en")
    p_reg.add_argument("--replaces")
    p_reg.add_argument("--readback")
    p_reg.add_argument("--registered-by")
    p_reg.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_reg.add_argument("--review-status", choices=("provisional", "lead_verified"), default="provisional", help="Overlay trust tier (default: provisional)")
    p_reg.add_argument("--verified-by", help="Lead handle signing off when --review-status=lead_verified")
    p_reg.add_argument("--override-reason", help="Explicit audit reason when rebinding an existing flow with --force")
    p_reg.add_argument("--force", action="store_true")
    p_reg.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")

    p_vfy = sub.add_parser("verify-flow", help="Promote a provisional overlay flow entry to lead_verified")
    p_vfy.add_argument("--canonical-id", required=True)
    p_vfy.add_argument("--flow-key", help="Optional exact uuid@version expected on the overlay entry")
    p_vfy.add_argument("--verified-by", help="Lead handle signing off (defaults to DEMAND_ASSIGNEE)")
    p_vfy.add_argument("--allow-foreign-assignee", action="store_true", help="Explicitly override DEMAND_ASSIGNEE ownership check (admin/recovery only)")
    p_vfy.add_argument("--note", help="Verification note saved in flow_registry_overlay.jsonl")
    p_vfy.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")

    p_ov = sub.add_parser("list-overlay", help="List flows registered in flow_registry_overlay.jsonl")
    p_ov.add_argument("--review-status", choices=("provisional", "lead_verified"), help="Filter entries by review_status")
    p_ov.add_argument("--overlay", type=Path, help="Override flow_registry_overlay.jsonl path")

    p_issue = sub.add_parser("export-console-issue", help="Render a GitHub migration issue from console_action_needed.json")
    p_issue.add_argument("demand_id")
    p_issue.add_argument("--input", type=Path, help="Override console_action_needed.json path")
    p_issue.add_argument("--output", type=Path, help="Optional Markdown file output path")

    p_exp = sub.add_parser("export-feishu-csv", help="Export board to Feishu Bitable/Form CSV")
    p_exp.add_argument("--output", required=True)

    p_imp = sub.add_parser("import-feishu-csv", help="Import/merge Feishu Bitable CSV into local board")
    p_imp.add_argument("--csv", required=True)
    p_imp.add_argument("--replace", action="store_true")

    central_packages.add_parsers(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        _load_dotenv(root / ".env")
        cmd = args.command
        exit_code = 0
        if cmd == "register-flow":
            result = cmd_register_flow(root, args)
        elif cmd == "verify-flow":
            result = cmd_verify_flow(root, args)
        elif cmd == "list-overlay":
            result = cmd_list_overlay(root, args)
        elif cmd == "export-console-issue":
            result = cmd_export_console_issue(root, args)
        elif cmd in central_packages.OPERATIONS:
            adapter = None if cmd == "package-identity" else create_adapter(args.adapter, root=root, board_path=args.board)
            result = central_packages.dispatch(root, adapter, args)
        else:
            adapter = create_adapter(args.adapter, root=root, board_path=args.board)
            override_audit = (
                _package_override(root, adapter, args) if cmd in ("claim", "heartbeat", "close", "release") else None
            )
            if cmd in ("pull", "list"):
                result = cmd_pull(adapter, root, args)
            elif cmd == "show":
                result = cmd_show(adapter, args)
            elif cmd == "check-deps":
                result = cmd_check_deps(adapter, root, args)
                if args.strict and not result.get("ready"):
                    exit_code = 1
            elif cmd == "claim":
                result = cmd_claim(adapter, root, args, package_override=override_audit)
            elif cmd == "heartbeat":
                result = cmd_heartbeat(adapter, args, package_override=override_audit)
            elif cmd == "release":
                result = cmd_release(adapter, args, package_override=override_audit)
            elif cmd == "close":
                result = cmd_close(adapter, root, args, package_override=override_audit)
            elif cmd == "summary":
                result = cmd_summary(adapter)
            elif cmd == "export-feishu-csv":
                result = cmd_export_feishu_csv(adapter, args)
            elif cmd == "import-feishu-csv":
                result = cmd_import_feishu_csv(adapter, args)
            else:
                raise ValueError(f"Unsupported command: {cmd}")
            if override_audit is not None:
                result["package_override"] = override_audit
                if cmd in ("claim", "heartbeat", "release"):
                    demand_file = (
                        root / result["run_dir"] / "demand.json"
                        if cmd == "claim" and result.get("run_dir")
                        else (root / "workspace" / "runs" / args.demand_id / "demand.json" if cmd in ("heartbeat", "release") else None)
                    )
                    if demand_file is not None and demand_file.is_file():
                        saved = json.loads(demand_file.read_text(encoding="utf-8"))
                        saved["package_override"] = override_audit
                        history = saved.setdefault("package_overrides", [])
                        if isinstance(history, list) and (not history or history[-1] != override_audit):
                            history.append(override_audit)
                        demand_file.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return exit_code
    except (DemandNotFoundError, DemandConflictError, DemandConfigError, DemandError, ValueError, OSError, KeyError, NotImplementedError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
