#!/usr/bin/env python3
"""Dual-track parallel Work Mode registry, deterministic classifier, and prompt banners.

Formalizes the two orthogonal parallel collaboration tracks:
- `atomic_card`: Bounded single-card pipeline (Track A / demand-batch-loop).
- `scenario_package`: Coupled multi-unit scenario assembly & shared backbones (Track B / central Packages + harness).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

SCHEMA = "tiangong-lca-workbench.work-modes.v1"
ATOMIC_CARD = "atomic_card"
SCENARIO_PACKAGE = "scenario_package"
VALID_WORK_MODES = (ATOMIC_CARD, SCENARIO_PACKAGE)
BOARD_GATE_MODES = (
    "console_or_deferred",
    "govern_repoint_or_unpack",
    "deferred_out_of_scope",
    "pkg_existing_closeout",
    "already_closed",
)
ALL_BOARD_WORK_MODES = (*VALID_WORK_MODES, *BOARD_GATE_MODES)

_WORK_MODE_ALIASES: dict[str, str] = {
    "atomic_card": ATOMIC_CARD,
    "atomic_flow": ATOMIC_CARD,
    "atomic": ATOMIC_CARD,
    "single_card": ATOMIC_CARD,
    "single-card": ATOMIC_CARD,
    "原子单卡": ATOMIC_CARD,
    "单卡": ATOMIC_CARD,
    "单卡流水线": ATOMIC_CARD,
    "scenario_package": SCENARIO_PACKAGE,
    "scenario": SCENARIO_PACKAGE,
    "package": SCENARIO_PACKAGE,
    "package_mode": SCENARIO_PACKAGE,
    "shared_backbone": SCENARIO_PACKAGE,
    "系统场景包": SCENARIO_PACKAGE,
    "整包场景": SCENARIO_PACKAGE,
    "场景包": SCENARIO_PACKAGE,
    "整包": SCENARIO_PACKAGE,
    "console_or_deferred": "console_or_deferred",
    "前置阻塞": "console_or_deferred",
    "前置阻塞/身份待核": "console_or_deferred",
    "govern_repoint_or_unpack": "govern_repoint_or_unpack",
    "数据治理": "govern_repoint_or_unpack",
    "数据治理池": "govern_repoint_or_unpack",
    "deferred_out_of_scope": "deferred_out_of_scope",
    "本版暂缓": "deferred_out_of_scope",
    "真暂缓长尾": "deferred_out_of_scope",
    "pkg_existing_closeout": "pkg_existing_closeout",
    "存量包收尾": "pkg_existing_closeout",
    "already_closed": "already_closed",
    "已关闭": "already_closed",
}

SPECIAL_CLOSURE_STATUSES = frozenset({"SYSTEM_ASSEMBLY", "ELECTRICITY", "PAYWALL_CHECK", "POISONED_REPLACE"})
SPECIAL_BUILD_WAVES = frozenset({"Electricity-2023", "Wave_5_System_Assembly", "Paywall-Carryover"})
SPECIAL_WORK_BUNDLES = frozenset({"10-电力2023专题", "11-Wave5系统装配", "12-付费墙核查"})

WORK_MODES: dict[str, dict[str, Any]] = {
    ATOMIC_CARD: {
        "id": ATOMIC_CARD,
        "label": "Atomic Card Pipeline (Track A)",
        "summary": (
            "Bounded single-card authoring for independent CN unit processes/waste services "
            "with clear interfaces and no multi-node SCC or special-topic coupling."
        ),
        "harness": {
            "name": "demand_batch_loop",
            "entrypoints": [
                "bin/lane_router.py",
                "bin/worker_loop.py",
                "workflows/demand-batch-loop/antigravity_workflow.py",
                "bin/persist_card.py",
                "bin/demand.py",
            ],
            "state_store": "workspace/runs/<demand_id>/ (OUTCOME.json + author-result.json)",
            "run_isolation": "workspace/runs/<demand_id>/",
            "delivery_ceiling": "state=0 verified draft (draft_for_review) for upstream batch review submission",
        },
        "prompt_injection": {
            "surface": "workflows/demand-batch-loop/prompts/{author_process,author_waste,reviewer_readonly}.md",
            "mode_guard": (
                "Author ONLY this single bounded unit card inside workspace/runs/<demand_id>/. "
                "Do not expand into upstream scenario rebuilding, remote dataset writes, or review submit."
            ),
            "convergence_rule": (
                "Audit main chain and high-CF trace flows; keep ordinary <1% leaves to unit/scale/identity/hard checks; "
                "max 2 review rounds; 0 material_issues -> PASS -> deterministic persist_card."
            ),
        },
        "agent_registry": {
            "roles": {
                "atomic_author": {
                    "sandbox_policy": "workspace-run-isolated (write only inside workspace/runs/<demand_id>/)",
                    "allowed_tools": [
                        "research_cli_readonly",
                        "check_package_closure",
                        "dataset_validate_offline",
                    ],
                    "disallowed_tools": [
                        "remote_dataset_write",
                        "review_submit",
                        "harness_work_dispatch",
                    ],
                },
                "atomic_reviewer": {
                    "sandbox_policy": "read-only",
                    "allowed_tools": ["read_run_artifacts", "review-verdict.schema.json"],
                    "disallowed_tools": ["any_dataset_or_repo_write"],
                },
            },
        },
        "recommended_effort_by_host": {
            "dsh-headless": {"deepseek-v41-1M": {"author": "low", "reviewer": "low", "supported": ["off", "low", "high", "max"]}},
            "devin-acp": {"swe-2-1": {"author": "medium", "reviewer": "medium", "supported": ["low", "medium", "high", "xhigh", "max"]}},
        },
        "board_isolation": (
            "Operator lanes automatically skip package-managed cards and rows marked work_mode=scenario_package; "
            "coupled SCCs, super-hubs (>=20 edges), net-new flows, and special topics escalate to yellow_lead."
        ),
    },
    SCENARIO_PACKAGE: {
        "id": SCENARIO_PACKAGE,
        "label": "Scenario Package Harness (Track B)",
        "summary": (
            "Coordinator-led scenario slicing, multi-author parallel modeling, shared backbone alignment, "
            "cross-chain conservation reconciliation, and staged adoption."
        ),
        "harness": {
            "name": "central_package_harness",
            "entrypoints": [
                "bin/demand.py claim-package",
                "bin/harness.py",
                "bin/run_worker.py",
                "bin/demand.py deliver-package",
            ],
            "state_store": ".control/harness.sqlite",
            "run_isolation": "Managed package run workspace + native Session lease per request",
            "delivery_ceiling": "state=0 readback-verified drafts (saved_draft) handed off to central review operator",
        },
        "prompt_injection": {
            "surface": "bin/agent_runtime.py + bin/harness_snapshot.py + roles/{global-main,task-lead,data,reviewer}.md",
            "mode_guard": (
                "Operate inside explicit package boundaries and scope commitments; verify cross-chain interfaces "
                "and shared utility/flow provenance; keep lead/author delivery ceiling at saved_draft (state=0)."
            ),
            "convergence_rule": (
                "Freeze submitted files during review; strictly separate Blocking (material_issues + high-CF trace risks) "
                "from Advisory notes; converge immediately when 0 Blocking items remain."
            ),
        },
        "agent_registry": {
            "roles": {
                "global_main": {"sandbox_policy": "coordinator-ledger", "scope": "cross-package coverage and investment"},
                "task_lead": {"sandbox_policy": "package-lead-ledger", "scope": "slicing, dispatch, cross-chain checks, adoption"},
                "executor": {"sandbox_policy": "native-workspace", "allowed_tools": ["tiangong_cli", "local_check", "request_review", "review_result", "report_finding", "refresh_editor_identity"]},
                "scientific_reviewer": {"sandbox_policy": "read-only-evidence", "allowed_tools": ["local_check", "report_finding"]},
                "maintainer": {"sandbox_policy": "shared-infra", "scope": "board/runtime findings"},
            },
        },
        "recommended_effort_by_host": {
            "dsh-headless": {"deepseek-v41-1M": {"author": "high", "reviewer_partial": "low", "reviewer_delivery": "high", "complex": "max", "supported": ["off", "low", "high", "max"]}},
            "devin-acp": {
                "swe-2-1": {"author": "high", "reviewer_partial": "medium", "reviewer_delivery": "high", "complex": "xhigh", "supported": ["low", "medium", "high", "xhigh", "max"]},
                "swe-2": {"author": "high", "reviewer": "high", "supported": ["medium", "high", "max"]},
            },
        },
        "board_isolation": (
            "Members attach via Packages table, 中央调度包号/承接包号, or explicit work_mode=scenario_package; "
            "Feishu single-card claim rejects scenario_package rows with a conflict error."
        ),
    },
}


def is_package_managed_item(item: dict[str, Any]) -> bool:
    for field in ("package_id", "central_package_id", "coordination_json", "member_json"):
        val = item.get(field)
        if isinstance(val, str):
            val = val.strip()
        if val:
            return True
    for hint in item.get("source_hints") or ():
        if str(hint).strip().lower().startswith(("package:", "pkg:", "central_package:")):
            return True
    return False


def normalize_work_mode(raw: Any, *, allow_board_gates: bool = True) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"work_mode must be a string, got {type(raw).__name__}")
    cleaned = raw.strip()
    if not cleaned:
        return None
    mapped = _WORK_MODE_ALIASES.get(cleaned.lower()) or _WORK_MODE_ALIASES.get(cleaned)
    allowed = ALL_BOARD_WORK_MODES if allow_board_gates else VALID_WORK_MODES
    if mapped is None or mapped not in allowed:
        raise ValueError(
            f"Unsupported work_mode {raw!r}; expected one of: {', '.join(allowed)}"
        )
    return mapped


def is_atomic_runnable_mode(mode: str | None) -> bool:
    return mode in (None, ATOMIC_CARD)


def normalize_release_stage(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    lowered = text.lower()
    if "wave_a" in lowered:
        return "wave_a"
    if "wave_b" in lowered:
        return "wave_b"
    return text


def extract_explicit_work_mode(
    item: dict[str, Any], *, strict: bool = True, allow_board_gates: bool = True
) -> str | None:
    raw = item.get("work_mode")
    if isinstance(raw, str) and raw.strip():
        try:
            return normalize_work_mode(raw, allow_board_gates=allow_board_gates)
        except ValueError:
            if strict:
                raise
            return None
    elif raw is not None and strict and raw != "":
        raise ValueError(f"work_mode must be a string, got {type(raw).__name__}")

    for hint in item.get("source_hints") or ():
        text = str(hint).strip()
        lowered = text.lower()
        if lowered.startswith(("mode:", "work_mode:")):
            val = text.partition(":")[2].strip()
            if val:
                try:
                    return normalize_work_mode(val, allow_board_gates=allow_board_gates)
                except ValueError:
                    if strict:
                        raise
                    return None
    return None


def compute_scc_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        scc = str(item.get("scc_id") or "").strip()
        if scc:
            counts[scc] = counts.get(scc, 0) + 1
    return counts


def classify_demand_mode(
    item: dict[str, Any],
    *,
    scc_counts: dict[str, int] | None = None,
    super_hub_edge_threshold: int = 20,
    escalate_new_flows_for_operator: bool = True,
) -> dict[str, Any]:
    """Deterministically assign `atomic_card` vs `scenario_package` with provenance."""
    if is_package_managed_item(item):
        return {
            "work_mode": SCENARIO_PACKAGE,
            "source": "package_managed",
            "reason_code": "mode:package-managed",
            "reason": "Card is managed by central Packages orchestration.",
        }

    explicit = extract_explicit_work_mode(item, strict=False, allow_board_gates=True)
    if explicit is not None:
        if explicit in BOARD_GATE_MODES:
            return {
                "work_mode": explicit,
                "source": "explicit_gate",
                "reason_code": f"mode:gate-{explicit}",
                "reason": f"Card is gated by explicit work_mode={explicit} and excluded from automatic Track A loop.",
            }
        return {
            "work_mode": explicit,
            "source": "explicit",
            "reason_code": f"mode:explicit-{explicit}",
            "reason": f"Explicitly annotated with work_mode={explicit}.",
        }

    closure_status = str(item.get("closure_status") or "").strip()
    build_wave = str(item.get("build_wave") or "").strip()
    work_bundle = str(item.get("work_bundle") or "").strip()
    deliverable_type = str(item.get("deliverable_type") or "").strip()
    flow_status = str(item.get("flow_status") or "").strip()
    scc_id = str(item.get("scc_id") or "").strip()
    edges = item.get("demand_edges")
    edges_int = int(edges) if isinstance(edges, int) and not isinstance(edges, bool) else 0

    if (
        closure_status in SPECIAL_CLOSURE_STATUSES
        or build_wave in SPECIAL_BUILD_WAVES
        or work_bundle in SPECIAL_WORK_BUNDLES
        or "Model" in deliverable_type
        or deliverable_type in ("unit_process+model+resulting_process", "system_assembly")
    ):
        return {
            "work_mode": SCENARIO_PACKAGE,
            "source": "structural_rule",
            "reason_code": "mode:coupled-system-or-topic",
            "reason": (
                f"Coupled model, special topic, or poisoned replacement "
                f"({closure_status or work_bundle or build_wave or deliverable_type})."
            ),
        }

    if scc_id and scc_counts is not None and scc_counts.get(scc_id, 0) >= 2:
        return {
            "work_mode": SCENARIO_PACKAGE,
            "source": "structural_rule",
            "reason_code": "mode:coupled-scc-cycle",
            "reason": f"Member of multi-node strongly connected component '{scc_id}' ({scc_counts[scc_id]} nodes).",
        }

    if edges_int >= super_hub_edge_threshold:
        return {
            "work_mode": SCENARIO_PACKAGE,
            "source": "structural_rule",
            "reason_code": "mode:shared-backbone-super-hub",
            "reason": f"High-fanout shared backbone ({edges_int} >= {super_hub_edge_threshold} edges).",
        }

    if escalate_new_flows_for_operator and flow_status == "缺UUID（随Process新建）":
        return {
            "work_mode": SCENARIO_PACKAGE,
            "source": "structural_rule",
            "reason_code": "mode:net-new-flow",
            "reason": "Net-new Flow creation requires Lead alignment before downstream reuse.",
        }

    return {
        "work_mode": ATOMIC_CARD,
        "source": "default",
        "reason_code": "mode:bounded-single-card",
        "reason": "Bounded independent unit card suited for Track A single-card loop.",
    }


def render_mode_banner(mode: str, *, role: str | None = None) -> str:
    """Return a concise mode identity block injected into runtime prompts."""
    if mode == ATOMIC_CARD:
        return (
            "[Work Mode: atomic_card | Track A 原子单卡流水线] "
            "仅在独立 run 目录完成本张单卡取证、闭环建模与自查，严禁跨链重建上游或直接正式送审（终点为 state=0 草稿）；"
            "仅审计主链与高 GWP/毒性放大敏感流，常规次要叶仅核单位、量级、Flow 身份与硬错，0 Blocking 即收敛落草稿。"
        )
    if mode == SCENARIO_PACKAGE:
        role_note = f" | 角色: {role}" if role else ""
        return (
            f"[Work Mode: scenario_package{role_note} | Track B 系统场景包] "
            "按父合同范围、跨链接口与共享底座约束统筹或执行，与单卡流水线通过工作模式/包归属隔离不撞单；"
            "平台交付上限统一收口为经完整读回的 state=0 草稿（saved_draft），Wait-for-review 期间冻结正文，0 Blocking 即收敛。"
        )
    raise ValueError(f"Unknown work_mode: {mode!r}")


def _unwrap_snapshot_cell(val: Any) -> Any:
    if isinstance(val, list):
        if not val:
            return None
        first = val[0]
        if isinstance(first, dict) and "text" in first:
            return "".join(str(part.get("text", "")) for part in val)
        if len(val) == 1:
            return first
        return "; ".join(str(v) for v in val)
    return val


def _snapshot_records_to_items(payload: Any) -> list[dict[str, Any]]:
    from demand_adapters.feishu_bitable import FeishuBitableAdapter, _is_package_managed
    from demand_adapters.base import normalize_item

    raw_rows: list[Any] = []
    if isinstance(payload, list):
        raw_rows = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("demands"), list):
            raw_rows = payload["demands"]
        elif isinstance(payload.get("demands"), dict) and isinstance(payload["demands"].get("records"), list):
            raw_rows = payload["demands"]["records"]
        elif isinstance(payload.get("tables"), dict):
            demands_tbl = payload["tables"].get("demands")
            if isinstance(demands_tbl, list):
                raw_rows = demands_tbl
            elif isinstance(demands_tbl, dict) and isinstance(demands_tbl.get("records"), list):
                raw_rows = demands_tbl["records"]
        elif isinstance(payload.get("items"), list):
            raw_rows = payload["items"]
        elif isinstance(payload.get("records"), list):
            raw_rows = payload["records"]
        else:
            for val in payload.values():
                if isinstance(val, dict) and isinstance(val.get("records"), list):
                    sample = val["records"][0] if val["records"] else {}
                    fields = sample.get("fields", sample) if isinstance(sample, dict) else {}
                    if isinstance(fields, dict) and ("需求ID" in fields or "demand_id" in fields):
                        raw_rows = val["records"]
                        break

    items: list[dict[str, Any]] = []
    helper = FeishuBitableAdapter.__new__(FeishuBitableAdapter)

    def _attach_package_fields(item: dict[str, Any], fields: dict[str, Any]) -> None:
        if _is_package_managed(fields):
            pkg_val = _unwrap_snapshot_cell(fields.get("中央调度包号")) or _unwrap_snapshot_cell(fields.get("承接包号"))
            if pkg_val:
                item["central_package_id"] = str(pkg_val)
            elif fields.get("coordination_json"):
                item["coordination_json"] = fields.get("coordination_json")
            elif fields.get("member_json"):
                item["member_json"] = fields.get("member_json")
        for col in ("工作模式", "建议工作模式", "work_mode"):
            mode_val = _unwrap_snapshot_cell(fields.get(col))
            if isinstance(mode_val, str) and mode_val.strip() and "work_mode" not in item:
                norm = extract_explicit_work_mode({"work_mode": mode_val}, strict=False, allow_board_gates=True)
                if norm is not None:
                    item["work_mode"] = norm
                    break
        for col in ("建议执行波次", "release_stage"):
            stage_val = _unwrap_snapshot_cell(fields.get(col))
            if isinstance(stage_val, str) and stage_val.strip() and "release_stage" not in item:
                norm_stage = normalize_release_stage(stage_val)
                if norm_stage is not None:
                    item["release_stage"] = norm_stage
                    break

    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("normalized_item"), dict):
            item = normalize_item(row["normalized_item"])
            raw_fields = row.get("raw_fields") if isinstance(row.get("raw_fields"), dict) else {}
            _attach_package_fields(item, raw_fields)
            if row.get("package_managed") is True and not is_package_managed_item(item):
                item["package_id"] = "managed"
            for extra in ("package_id", "central_package_id", "coordination_json", "member_json", "work_mode"):
                if row.get(extra) and extra not in item:
                    item[extra] = row[extra]
            items.append(item)
        elif isinstance(row.get("fields"), dict) or isinstance(row.get("raw_fields"), dict):
            rec_id = row.get("record_id") or row.get("id")
            fields = row.get("fields") if isinstance(row.get("fields"), dict) else row["raw_fields"]
            if not (fields.get("需求ID") or fields.get("demand_id")):
                continue
            item = helper._fields_dict_to_item(rec_id, fields)
            _attach_package_fields(item, fields)
            items.append(item)
        elif row.get("demand_id") or row.get("需求ID"):
            if "demand_id" in row:
                item = normalize_item(row)
                for extra in ("package_id", "central_package_id", "coordination_json", "member_json", "work_mode"):
                    if row.get(extra) and extra not in item:
                        item[extra] = row[extra]
            else:
                item = helper._fields_dict_to_item(row.get("record_id"), row)
            items.append(item)
    return items


def classify_board_items(
    items: list[dict[str, Any]],
    *,
    super_hub_edge_threshold: int = 20,
    escalate_new_flows_for_operator: bool = True,
) -> dict[str, Any]:
    scc_counts = compute_scc_counts(items)
    rows: list[dict[str, Any]] = []
    by_mode = {ATOMIC_CARD: 0, SCENARIO_PACKAGE: 0}
    by_reason: dict[str, int] = {}
    by_status: dict[str, dict[str, int]] = {}
    for item in items:
        decision = classify_demand_mode(
            item,
            scc_counts=scc_counts,
            super_hub_edge_threshold=super_hub_edge_threshold,
            escalate_new_flows_for_operator=escalate_new_flows_for_operator,
        )
        mode = decision["work_mode"]
        status = str(item.get("status") or "open")
        by_mode[mode] = by_mode.get(mode, 0) + 1
        by_reason[decision["reason_code"]] = by_reason.get(decision["reason_code"], 0) + 1
        status_bucket = by_status.setdefault(status, {ATOMIC_CARD: 0, SCENARIO_PACKAGE: 0})
        status_bucket[mode] = status_bucket.get(mode, 0) + 1
        rows.append(
            {
                "demand_id": item.get("demand_id"),
                "status": status,
                "priority": item.get("priority"),
                "work_bundle": item.get("work_bundle"),
                "build_wave": item.get("build_wave"),
                **decision,
            }
        )
    return {
        "schema": SCHEMA,
        "total_items": len(items),
        "counts_by_mode": by_mode,
        "counts_by_status": by_status,
        "counts_by_reason": dict(sorted(by_reason.items())),
        "items": rows,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list-modes", help="Print canonical Track A vs Track B Work Mode specs")
    p_list.add_argument("--json", action="store_true")

    p_cls = sub.add_parser("classify", help="Read-only work mode classification over a board or raw snapshot")
    p_cls.add_argument("--root", type=Path, default=ROOT)
    p_cls.add_argument("--snapshot", type=Path, help="Read a saved JSON board/Feishu snapshot file instead of live board")
    p_cls.add_argument("--adapter", choices=("file", "feishu", "github", "console"))
    p_cls.add_argument("--board")
    p_cls.add_argument("--super-hub-threshold", type=int, default=20)
    p_cls.add_argument("--summary-only", action="store_true", help="Omit per-item list in output")
    p_cls.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "list-modes":
        payload = {"schema": SCHEMA, "modes": WORK_MODES}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.snapshot is not None:
        raw = json.loads(args.snapshot.resolve().read_text(encoding="utf-8"))
        items = _snapshot_records_to_items(raw)
    else:
        from demand import _load_dotenv, create_adapter
        from demand_adapters.feishu_bitable import FeishuBitableAdapter

        root = args.root.resolve()
        _load_dotenv(root / ".env")
        adapter = create_adapter(args.adapter, root=root, board_path=args.board)
        if isinstance(adapter, FeishuBitableAdapter):
            items = adapter.list_demands(include_expired=True, include_package_managed=True)
        else:
            items = adapter.list_demands(include_expired=True)
    report = classify_board_items(items, super_hub_edge_threshold=args.super_hub_threshold)
    if args.summary_only:
        report.pop("items", None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
