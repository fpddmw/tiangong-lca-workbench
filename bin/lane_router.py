#!/usr/bin/env python3
"""Deterministic swimlane partitioning and tri-color pre-flight triage for demand batches."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
ROOT = BIN_DIR.parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from demand import _load_dotenv, create_adapter  # noqa: E402
from demand_adapters.feishu_bitable import FeishuBitableAdapter  # noqa: E402
from flow_registry import DependencyGraphContext, extract_uuid, load_flow_guardrails  # noqa: E402
from work_modes import (  # noqa: E402
    ATOMIC_CARD,
    BOARD_GATE_MODES,
    SCENARIO_PACKAGE,
    classify_demand_mode,
    compute_scc_counts,
    extract_explicit_work_mode,
    is_package_managed_item,
    normalize_release_stage,
)

SCHEMA = "tiangong-lca-workbench.lane-batch-plan.v1"
DEFAULT_LANES_REL = "workflows/demand-batch-loop/lanes.example.json"
PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}

MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(https?://[^)]+\)")
NON_CN_CODE_RE = re.compile(r"(?:\(|\[|geography\s*=\s*|location\s*=\s*)(KR|BE|BR|DE|FR|US|JP|EU|RER)(?:\)|\]|\b)")
NON_CN_WORD_RE = re.compile(
    r"(?:韩国电网|美国电网|美国|比利时|巴西|德国|欧盟|\bSouth Korea\b|\bUnited States\b|\bUS\s+grid\b|\bBelgium\b|\bBrazil\b|\bGermany\b)",
    re.IGNORECASE,
)
TRACK_A_DEFECT_RE = re.compile(r"\[Session4 Track-A[^\]]*?:\s*([A-Z0-9_]+)\]")
REVIEW_IDENTITY_RE = re.compile(r"\bREVIEW_IDENTITY_BEFORE_BUILD\b")
EXPLICIT_PREREQ_RE = re.compile(r"\[前置依赖:[^\]>]*->\s*([A-Za-z0-9._-]+)")
WASTE_HINT_RE = re.compile(r"BG_WASTE|废弃物|废水|污泥|垃圾|焚烧|填埋|污水处理|waste-treatment-methodology")
TRAILING_DIGITS_RE = re.compile(r"(\d+)$")
UUID_VER_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}@[0-9]{2}\.[0-9]{2}\.[0-9]{3}",
    re.IGNORECASE,
)


def extract_explicit_prereq_ids(scope: str) -> list[str]:
    return EXPLICIT_PREREQ_RE.findall(scope or "")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_lanes_config(root: Path, lanes_file: Path | None = None) -> dict[str, Any]:
    path = lanes_file.resolve() if lanes_file is not None else (root.resolve() / DEFAULT_LANES_REL)
    if not path.is_file():
        raise FileNotFoundError(f"Lanes config not found: {path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("lanes"), dict):
        raise ValueError(f"Invalid lanes config in {path}")
    return doc


def load_avoid_flows(path: Path | None) -> tuple[set[str], set[str]]:
    keys: set[str] = set()
    uuids: set[str] = set()
    if path is None or not path.is_file():
        return keys, uuids
    raw = json.loads(path.read_text(encoding="utf-8"))
    entries: list[Any]
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict):
        entries = raw.get("avoid_flows") or raw.get("flows") or raw.get("blocked_flows") or list(raw.keys())
    else:
        entries = []
    for entry in entries:
        if isinstance(entry, str):
            val = entry.strip().lower()
            if "@" in val:
                keys.add(val)
            uid = extract_uuid(val)
            if uid:
                uuids.add(uid)
        elif isinstance(entry, dict):
            fk = str(entry.get("flow_key") or entry.get("key") or entry.get("target_ref") or "").strip().lower()
            uid = str(entry.get("uuid") or "").strip().lower() or extract_uuid(fk)
            if fk and "@" in fk:
                keys.add(fk)
            if uid:
                uuids.add(uid)
    return keys, uuids


def demand_parity(demand_id: str) -> str:
    match = TRAILING_DIGITS_RE.search(demand_id or "")
    if match:
        return "odd" if int(match.group(1)) % 2 == 1 else "even"
    return "odd" if (zlib.crc32((demand_id or "").encode("utf-8")) % 2 == 1) else "even"


def build_console_action_scaffold(
    item: dict[str, Any],
    *,
    action_type: str,
    reason_detail: str,
) -> dict[str, Any]:
    demand_id = str(item.get("demand_id") or "")
    target_ref = str(item.get("target_ref") or "").strip()
    target_uuid = extract_uuid(target_ref)
    target_ver = target_ref.partition("@")[2] if "@" in target_ref else ""
    legacy_flow: dict[str, Any] = {"flow_key": target_ref or "-"}
    if target_uuid:
        legacy_flow["uuid"] = target_uuid
    if target_ver:
        legacy_flow["version"] = target_ver
    return {
        "schema": "tiangong-lca-workbench.console-action-needed.v1",
        "generated_at": _utc_iso(),
        "demand_id": demand_id,
        "wave": item.get("build_wave"),
        "priority": item.get("priority"),
        "persistence_status": "local_only",
        "blocking_prerequisites": [
            {
                "owner": "console-maintainer",
                "action": action_type,
                "status": "pending",
                "notes": reason_detail,
            }
        ],
        "post_publish_console_migration": {
            "action_type": action_type,
            "legacy_held_flow": legacy_flow,
            "affected_live_consumer_edge_count": item.get("demand_edges") if isinstance(item.get("demand_edges"), int) else None,
            "audit_warning": reason_detail,
        },
    }


def _select_author_prompt_template(item: dict[str, Any]) -> str:
    joined = " ".join(
        str(item.get(k) or "")
        for k in ("title", "scope_summary", "acceptance_criteria", "closure_status")
    )
    if str(item.get("closure_status") or "") == "WASTE_HUB" or WASTE_HINT_RE.search(joined):
        return "workflows/demand-batch-loop/prompts/author_waste.md"
    return "workflows/demand-batch-loop/prompts/author_process.md"


def triage_demand(
    item: dict[str, Any],
    *,
    role: str = "operator",
    super_hub_edge_threshold: int = 20,
    escalate_new_flows_for_operator: bool = True,
    cn_only: bool = True,
    guardrails: dict[str, Any] | None = None,
    avoid_flow_keys: set[str] | frozenset[str] = frozenset(),
    avoid_flow_uuids: set[str] | frozenset[str] = frozenset(),
    scc_counts: dict[str, int] | None = None,
    blocked_demand_ids: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Deterministically route one demand card to red_console, yellow_lead, or green_auto."""
    demand_id = str(item.get("demand_id") or "")
    target_ref = str(item.get("target_ref") or "").strip()
    target_lower = target_ref.lower()
    target_uuid = extract_uuid(target_ref)
    flow_status = str(item.get("flow_status") or "").strip()
    closure_status = str(item.get("closure_status") or "").strip()
    build_wave = str(item.get("build_wave") or "").strip()
    work_bundle = str(item.get("work_bundle") or "").strip()
    deliverable_type = str(item.get("deliverable_type") or "").strip()
    scc_id = str(item.get("scc_id") or "").strip()
    title = str(item.get("title") or "")
    scope = str(item.get("scope_summary") or "")
    edges = int(item["demand_edges"]) if isinstance(item.get("demand_edges"), int) else 0
    gr = guardrails or {}
    explicit_mode = extract_explicit_work_mode(item, strict=False, allow_board_gates=True)
    mode_info = classify_demand_mode(
        item,
        scc_counts=scc_counts,
        super_hub_edge_threshold=super_hub_edge_threshold,
        escalate_new_flows_for_operator=escalate_new_flows_for_operator,
    )
    assigned_mode = mode_info["work_mode"]

    # 1. RED — Deterministic Console / Guardrail / Admission traps
    if explicit_mode == "console_or_deferred":
        detail = f"Card '{demand_id}' is gated by work_mode=console_or_deferred until prerequisite console/identity checks clear."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:work-mode-console-or-deferred",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="RESOLVE_PREFLIGHT_CONSOLE_OR_IDENTITY", reason_detail=detail
            ),
        }

    if (track_a_match := TRACK_A_DEFECT_RE.search(scope)):
        defect = track_a_match.group(1)
        detail = f"Card '{demand_id}' carries Track-A prerequisite metadata defect: {defect}."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:console-metadata-or-version-defect",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type=f"FIX_TRACK_A_{defect}", reason_detail=detail
            ),
        }

    if blocked_demand_ids:
        blocked_prereqs = [dep_id for dep_id in extract_explicit_prereq_ids(scope) if dep_id in blocked_demand_ids]
        if blocked_prereqs:
            detail = f"Card '{demand_id}' depends on blocked upstream prerequisite(s): {', '.join(blocked_prereqs)}."
            return {
                "demand_id": demand_id,
                "work_mode": assigned_mode,
                "triage": "red_console",
                "reason_code": "blocked:upstream-precursor-blocked",
                "reason": detail,
                "console_action_needed": build_console_action_scaffold(
                    item, action_type="UNBLOCK_UPSTREAM_PRECURSOR", reason_detail=detail
                ),
            }

    if flow_status == "需Console先升版本":
        detail = f"Target flow '{target_ref}' requires Console version promotion before process authoring."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:console-flow-version-upgrade",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="UPGRADE_OR_PROMOTE_TARGET_FLOW", reason_detail=detail
            ),
        }

    if target_lower in avoid_flow_keys or (target_uuid and target_uuid in avoid_flow_uuids):
        detail = f"Target flow '{target_ref}' is shadowed by stale drafts or listed in avoid_flows."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:version-outdated-superseded",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="CLEANUP_STALE_SHADOWING_FLOW_DRAFTS", reason_detail=detail
            ),
        }

    if (
        target_lower in gr.get("held_m3_keys", set())
        or (target_uuid and target_uuid in gr.get("held_m3_uuids", set()))
    ):
        detail = f"Target flow '{target_ref}' is a legacy HELD_M3 volume-corrupted flow."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:unit-corrupted-console-repoint",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="REPLACE_HELD_M3_FLOW_AND_CONVERT_EDGES", reason_detail=detail
            ),
        }

    if (
        (target_uuid and any(target_uuid.startswith(p) for p in gr.get("banned_generic_waste_prefixes", ())))
        or target_lower in gr.get("poisoned_flows", set())
        or target_lower in gr.get("excluded_flow_keys", set())
        or (target_uuid and target_uuid in gr.get("excluded_flow_uuids", set()))
    ):
        detail = f"Target flow '{target_ref}' hits repository flow guardrails (banned/poisoned/excluded)."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:console-guardrail-hit",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="CONSOLE_GUARDRAIL_REPOINT_OR_RETIRE", reason_detail=detail
            ),
        }

    combined_text = f"{title} {scope}"
    combined_no_urls = MARKDOWN_LINK_RE.sub(" ", combined_text)
    if cn_only and (NON_CN_CODE_RE.search(combined_no_urls) or NON_CN_WORD_RE.search(combined_no_urls)):
        detail = f"Non-CN geography boundary detected for '{demand_id}' ({title[:80]})."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:non-cn-flow-console-repoint",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="DETACH_OR_RETIRE_NON_CN_BOUNDARY", reason_detail=detail
            ),
        }

    if (
        ("单位=kg" in scope and ("per tkm" in combined_text.lower() or "按吨公里" in combined_text))
        or ("单位=Item(s)" in scope and ("自来水" in combined_text or "tap water" in combined_text.lower()))
    ):
        detail = f"Corrupted reference flow unit/dimension detected in scope for '{demand_id}'."
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "red_console",
            "reason_code": "blocked:unit-corrupted-console-repoint",
            "reason": detail,
            "console_action_needed": build_console_action_scaffold(
                item, action_type="FIX_CORRUPTED_FLOW_PROPERTY_DIMENSION", reason_detail=detail
            ),
        }

    # 2. YELLOW — Board gates, REVIEW_IDENTITY, Explicit scenario_package, Coupled Models, Special Topics, SCCs, or Super-Hubs
    if role != "lead" and explicit_mode in BOARD_GATE_MODES:
        return {
            "demand_id": demand_id,
            "work_mode": explicit_mode,
            "triage": "yellow_lead",
            "reason_code": "escalate:board-gate-mode",
            "reason": f"Card carries board gate work_mode={explicit_mode} and requires Lead/governance triage.",
        }

    hints_text = " ".join(str(h) for h in (item.get("source_hints") or ()))
    if role != "lead" and REVIEW_IDENTITY_RE.search(f"{scope} {hints_text}"):
        return {
            "demand_id": demand_id,
            "work_mode": "console_or_deferred",
            "triage": "yellow_lead",
            "reason_code": "escalate:review-identity-before-build",
            "reason": "Card is flagged REVIEW_IDENTITY_BEFORE_BUILD; verify Flow identity before authoring.",
        }

    if role != "lead" and explicit_mode == SCENARIO_PACKAGE:
        return {
            "demand_id": demand_id,
            "work_mode": SCENARIO_PACKAGE,
            "triage": "yellow_lead",
            "reason_code": "escalate:work-mode-scenario-package",
            "reason": "Card explicitly requests scenario_package work mode (Track B coordinator/package workflow).",
        }

    if (
        closure_status in ("SYSTEM_ASSEMBLY", "ELECTRICITY", "PAYWALL_CHECK", "POISONED_REPLACE")
        or build_wave in ("Electricity-2023", "Wave_5_System_Assembly", "Paywall-Carryover")
        or work_bundle in ("10-电力2023专题", "11-Wave5系统装配", "12-付费墙核查")
        or "Model" in deliverable_type
    ):
        if role != "lead":
            return {
                "demand_id": demand_id,
                "work_mode": assigned_mode,
                "triage": "yellow_lead",
                "reason_code": "escalate:special-topic-or-model",
                "reason": f"Coupled model, poisoned replacement, or special topic ({closure_status or work_bundle or build_wave}) requires Task Lead.",
            }

    if role != "lead" and scc_id and scc_counts is not None and scc_counts.get(scc_id, 0) >= 2:
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "yellow_lead",
            "reason_code": "escalate:coupled-scc-cycle",
            "reason": f"Multi-node SCC cycle '{scc_id}' ({scc_counts[scc_id]} nodes) requires Task Lead coordination.",
        }

    if role == "operator" and edges >= super_hub_edge_threshold:
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "yellow_lead",
            "reason_code": "escalate:super-hub-threshold",
            "reason": f"Super-hub card ({edges} >= {super_hub_edge_threshold} edges) escalated to Task Lead.",
        }

    if role == "operator" and escalate_new_flows_for_operator and flow_status == "缺UUID（随Process新建）":
        return {
            "demand_id": demand_id,
            "work_mode": assigned_mode,
            "triage": "yellow_lead",
            "reason_code": "escalate:net-new-flow-authoring",
            "reason": "Net-new Flow creation requires Lead sign-off before downstream reuse.",
        }

    # 3. GREEN — Standard unit process / waste treatment ready for locked-template automation
    return {
        "demand_id": demand_id,
        "work_mode": ATOMIC_CARD if role != "lead" else assigned_mode,
        "triage": "green_auto",
        "reason_code": None,
        "reason": "Ready for deterministic locked-template authoring and independent read-only review.",
        "prompt_template": _select_author_prompt_template(item),
    }


def plan_lane_batch(
    root: Path,
    *,
    lane: str,
    limit: int = 8,
    parity: str = "all",
    role: str | None = None,
    adapter_name: str | None = None,
    board_path: str | Path | None = None,
    lanes_file: Path | None = None,
    avoid_flows_path: Path | None = None,
    overlay_path: Path | None = None,
    super_hub_threshold: int | None = None,
    include_package_managed: bool = False,
    include_wave_b: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    _load_dotenv(root / ".env")
    config = load_lanes_config(root, lanes_file)
    defaults = config.get("defaults") or {}
    lanes = config.get("lanes") or {}
    if lane not in lanes:
        raise ValueError(f"Unknown lane '{lane}'. Available: {', '.join(sorted(lanes))}")
    lane_spec = lanes[lane]
    effective_role = role or lane_spec.get("role") or "operator"
    effective_threshold = (
        super_hub_threshold
        if super_hub_threshold is not None
        else int(defaults.get("super_hub_edge_threshold", 20))
    )
    exclude_waves = set() if lane_spec.get("include_waves") else set(defaults.get("exclude_waves") or ())
    target_bundles = set(lane_spec.get("work_bundles") or ())
    target_waves = set(lane_spec.get("include_waves") or ())

    adapter = create_adapter(adapter_name, root=root, board_path=board_path)
    if isinstance(adapter, FeishuBitableAdapter):
        open_demands, all_demands = adapter.list_demands_with_context(
            status="open",
            include_expired=False,
            include_package_managed=include_package_managed,
        )
    else:
        open_demands = adapter.list_demands(status="open", include_expired=False)
        all_demands = adapter.list_demands(include_expired=True)
    dep_ctx = DependencyGraphContext(root, all_demands=all_demands, overlay_path=overlay_path)
    scc_counts = compute_scc_counts(all_demands)
    status_by_id = {str(d.get("demand_id") or ""): str(d.get("status") or "open") for d in all_demands if d.get("demand_id")}
    blocked_ids = {did for did, st in status_by_id.items() if st == "blocked"}
    guardrails = load_flow_guardrails(root)
    avoid_keys, avoid_uuids = load_avoid_flows(avoid_flows_path)

    candidates: list[dict[str, Any]] = []
    skipped_unready = 0
    skipped_staged_wave_b = 0
    for item in open_demands:
        if item.get("status") != "open":
            continue
        if not include_package_managed and is_package_managed_item(item):
            continue
        item_mode = extract_explicit_work_mode(item, strict=False, allow_board_gates=True)
        if not include_package_managed and effective_role == "operator" and (item_mode == SCENARIO_PACKAGE or item_mode in BOARD_GATE_MODES):
            continue
        if not include_wave_b and effective_role == "operator" and normalize_release_stage(item.get("release_stage")) == "wave_b":
            skipped_staged_wave_b += 1
            continue
        bundle = str(item.get("work_bundle") or "").strip()
        wave = str(item.get("build_wave") or "").strip()
        if target_bundles and bundle not in target_bundles and wave not in target_waves:
            continue
        if exclude_waves and wave in exclude_waves:
            continue
        if parity in ("odd", "even") and demand_parity(str(item.get("demand_id") or "")) != parity:
            continue
        prereq_ids = extract_explicit_prereq_ids(str(item.get("scope_summary") or ""))
        if any(status_by_id.get(pid) in ("open", "claimed") for pid in prereq_ids):
            skipped_unready += 1
            continue
        dep_report = dep_ctx.evaluate(item)
        if not dep_report.get("ready", True):
            skipped_unready += 1
            continue
        candidates.append(item)

    candidates.sort(
        key=lambda it: (
            PRIORITY_RANK.get(str(it.get("priority") or "P3"), 9),
            -(int(it["demand_edges"]) if isinstance(it.get("demand_id"), str) and isinstance(it.get("demand_edges"), int) else 0),
            str(it.get("demand_id") or ""),
        )
    )

    green: list[dict[str, Any]] = []
    yellow: list[dict[str, Any]] = []
    red: list[dict[str, Any]] = []

    for item in candidates:
        decision = triage_demand(
            item,
            role=effective_role,
            super_hub_edge_threshold=effective_threshold,
            escalate_new_flows_for_operator=bool(defaults.get("escalate_new_flows_for_operator", True)),
            cn_only=bool(defaults.get("cn_only", True)),
            guardrails=guardrails,
            avoid_flow_keys=avoid_keys,
            avoid_flow_uuids=avoid_uuids,
            scc_counts=scc_counts,
            blocked_demand_ids=blocked_ids,
        )
        enriched = {"demand": item, **decision}
        if decision["triage"] == "red_console":
            red.append(enriched)
        elif decision["triage"] == "yellow_lead":
            yellow.append(enriched)
        else:
            if len(green) < limit:
                green.append(enriched)
        if len(green) >= limit:
            break

    return {
        "schema": SCHEMA,
        "work_mode": ATOMIC_CARD if effective_role == "operator" else SCENARIO_PACKAGE,
        "lane": lane,
        "role": effective_role,
        "parity": parity,
        "limit": limit,
        "pool_ready_candidates": len(candidates),
        "skipped_unready_deps": skipped_unready,
        "skipped_staged_wave_b": skipped_staged_wave_b,
        "selected_counts": {"green_auto": len(green), "yellow_lead": len(yellow), "red_console": len(red)},
        "green_auto": green,
        "yellow_lead": yellow,
        "red_console": red,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--adapter", choices=("file", "feishu", "github", "console"))
    parser.add_argument("--board")
    parser.add_argument("--lanes-file", type=Path)
    parser.add_argument("--avoid-flows", type=Path)
    parser.add_argument("--overlay", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan-batch", help="Select and triage the next ready batch for a lane")
    p_plan.add_argument("--lane", required=True)
    p_plan.add_argument("--limit", type=int, default=8)
    p_plan.add_argument("--parity", choices=("all", "odd", "even"), default="all")
    p_plan.add_argument("--role", choices=("operator", "lead"))
    p_plan.add_argument("--super-hub-threshold", type=int)
    p_plan.add_argument("--include-package-managed", action="store_true")
    p_plan.add_argument("--include-wave-b", action="store_true")
    p_plan.add_argument("--json", action="store_true")

    sub.add_parser("list-lanes", help="List configured swimlanes")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list-lanes":
            cfg = load_lanes_config(args.root, args.lanes_file)
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
        plan = plan_lane_batch(
            args.root,
            lane=args.lane,
            limit=args.limit,
            parity=args.parity,
            role=args.role,
            adapter_name=args.adapter,
            board_path=args.board,
            lanes_file=args.lanes_file,
            avoid_flows_path=args.avoid_flows,
            overlay_path=args.overlay,
            super_hub_threshold=args.super_hub_threshold,
            include_package_managed=args.include_package_managed,
            include_wave_b=args.include_wave_b,
        )
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
