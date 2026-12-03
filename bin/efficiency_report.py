#!/usr/bin/env python3
"""Read-only pilot efficiency telemetry report and staffing projection CLI."""
from __future__ import annotations

import argparse
import json
import math
from statistics import median
import sys
from pathlib import Path
from typing import Any

BIN_DIR = Path(__file__).resolve().parent
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from demand_adapters.base import parse_utc  # noqa: E402

SCHEMA_VERSION = "tiangong-lca-workbench.efficiency-report.v1"
COMPLETED_STATUSES = frozenset({"draft_for_review", "submitted", "published"})
BLOCKED_STATUSES = frozenset({"blocked"})
ABANDONED_STATUSES = frozenset({"abandoned"})


def _safe_parse_utc(value: Any):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parse_utc(value)
    except (TypeError, ValueError):
        return None


def load_outcomes(archive_dir: Path, runs_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load unique close outcomes from workspace/archive (and optional workspace/runs) without mutating anything."""
    if not archive_dir.exists() and (runs_dir is None or not runs_dir.exists()):
        return []

    records: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _record_key(payload: dict[str, Any], source: Path) -> str:
        receipt = payload.get("receipt_id")
        if isinstance(receipt, str) and receipt.strip():
            return f"receipt:{receipt.strip()}"
        demand_id = str(payload.get("demand_id") or "")
        closed_at = str(payload.get("closed_at") or "")
        if demand_id and closed_at:
            return f"demand:{demand_id}:{closed_at}"
        return f"path:{source}"

    def _sibling_claimed_at(outcome_path: Path) -> str | None:
        candidates = [outcome_path.parent / "demand.json"]
        if outcome_path.parent.name == ".outcomes":
            candidates.append(outcome_path.parent.parent / "demand.json")
        for cand in candidates:
            if not cand.is_file():
                continue
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                claimed_val = data.get("claimed_at")
                if isinstance(claimed_val, str) and claimed_val.strip():
                    return claimed_val.strip()
        return None

    def _ingest(path: Path) -> None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict) or not payload.get("demand_id"):
            return
        key = _record_key(payload, path)
        if key in seen_keys:
            return
        seen_keys.add(key)
        telemetry = payload.get("telemetry") if isinstance(payload.get("telemetry"), dict) else {}
        if telemetry.get("wall_minutes") is None and not telemetry.get("claimed_at") and not payload.get("claimed_at"):
            fallback_claimed = _sibling_claimed_at(path)
            if fallback_claimed:
                payload = {**payload, "claimed_at": fallback_claimed}
        records.append(payload)

    if archive_dir.exists():
        outcomes_dir = archive_dir / ".outcomes"
        if outcomes_dir.is_dir():
            for path in sorted(outcomes_dir.glob("*.json")):
                _ingest(path)

        for bucket_dir in sorted(archive_dir.iterdir()):
            if not bucket_dir.is_dir() or bucket_dir.name.startswith("."):
                continue
            for path in sorted(bucket_dir.glob("*/OUTCOME.json")):
                _ingest(path)

    if runs_dir is not None and runs_dir.is_dir():
        for path in sorted(runs_dir.glob("*/OUTCOME.json")):
            _ingest(path)

    records.sort(key=lambda item: str(item.get("closed_at") or ""))
    return records


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _extract_wall_minutes(record: dict[str, Any]) -> float | None:
    telemetry = record.get("telemetry") if isinstance(record.get("telemetry"), dict) else {}
    raw_wall = telemetry.get("wall_minutes")
    if _is_number(raw_wall):
        return float(raw_wall)
    claimed_dt = _safe_parse_utc(telemetry.get("claimed_at") or record.get("claimed_at"))
    closed_dt = _safe_parse_utc(record.get("closed_at"))
    if claimed_dt is not None and closed_dt is not None and closed_dt >= claimed_dt:
        return round((closed_dt - claimed_dt).total_seconds() / 60.0, 2)
    return None


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def _med(values: list[float]) -> float | None:
    return round(float(median(values)), 2) if values else None


def _summarize_group(records: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [r for r in records if r.get("status") in COMPLETED_STATUSES]
    blocked = [r for r in records if r.get("status") in BLOCKED_STATUSES]
    abandoned = [r for r in records if r.get("status") in ABANDONED_STATUSES]

    wall_minutes: list[float] = []
    human_minutes: list[float] = []
    interventions: list[float] = []
    review_rounds: list[float] = []
    first_passes: list[bool] = []
    active_dates: set[str] = set()

    for rec in records:
        telemetry = rec.get("telemetry") if isinstance(rec.get("telemetry"), dict) else {}
        wall = _extract_wall_minutes(rec)
        if wall is not None:
            wall_minutes.append(wall)
        if _is_number(telemetry.get("human_minutes")):
            human_minutes.append(float(telemetry["human_minutes"]))
        if _is_number(telemetry.get("human_interventions")):
            interventions.append(float(telemetry["human_interventions"]))
        if _is_number(telemetry.get("review_rounds")):
            review_rounds.append(float(telemetry["review_rounds"]))
        if isinstance(telemetry.get("first_pass"), bool):
            first_passes.append(telemetry["first_pass"])

    for rec in completed:
        closed_dt = _safe_parse_utc(rec.get("closed_at"))
        if closed_dt is not None:
            active_dates.add(closed_dt.date().isoformat())

    active_days = len(active_dates)
    completed_per_day = round(len(completed) / active_days, 2) if active_days > 0 else None
    first_pass_rate = (
        round(sum(1 for flag in first_passes if flag) / len(first_passes), 4)
        if first_passes
        else None
    )

    return {
        "total": len(records),
        "completed": len(completed),
        "blocked": len(blocked),
        "abandoned": len(abandoned),
        "active_days": active_days,
        "completed_per_active_day": completed_per_day,
        "avg_wall_minutes": _avg(wall_minutes),
        "median_wall_minutes": _med(wall_minutes),
        "avg_human_minutes": _avg(human_minutes),
        "median_human_minutes": _med(human_minutes),
        "avg_human_interventions": _avg(interventions),
        "avg_review_rounds": _avg(review_rounds),
        "first_pass_samples": len(first_passes),
        "first_pass_rate": first_pass_rate,
    }


def _collect_blockers(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for rec in records:
        if rec.get("status") not in BLOCKED_STATUSES:
            continue
        telemetry = rec.get("telemetry") if isinstance(rec.get("telemetry"), dict) else {}
        label = (
            telemetry.get("blocker_category")
            or rec.get("reason_code")
            or "unspecified"
        )
        key = str(label).strip() or "unspecified"
        counts[key] = counts.get(key, 0) + 1
    return [
        {"category": cat, "count": count}
        for cat, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]


def _build_projection(
    overall: dict[str, Any],
    by_assignee: dict[str, dict[str, Any]],
    *,
    target_demands: int,
    team_size: int,
    workdays: int,
) -> dict[str, Any]:
    rates = [
        stats["completed_per_active_day"]
        for stats in by_assignee.values()
        if _is_number(stats.get("completed_per_active_day"))
        and stats["completed"] > 0
        and stats["completed_per_active_day"] > 0
    ]
    observed_per_person_per_day = round(sum(rates) / len(rates), 2) if rates else None
    demands_per_person = round(target_demands / team_size, 2) if team_size > 0 else None
    required_per_person_per_day = (
        round(target_demands / (team_size * workdays), 2)
        if team_size > 0 and workdays > 0
        else None
    )

    estimated_workdays = None
    estimated_people = None
    if observed_per_person_per_day and observed_per_person_per_day > 0:
        if team_size > 0:
            estimated_workdays = round(
                target_demands / (team_size * observed_per_person_per_day), 2
            )
        if workdays > 0:
            estimated_people = math.ceil(
                target_demands / (workdays * observed_per_person_per_day)
            )

    avg_human_min = overall.get("avg_human_minutes")
    estimated_total_human_hours = (
        round((target_demands * float(avg_human_min)) / 60.0, 2)
        if _is_number(avg_human_min)
        else None
    )

    return {
        "target_demands": target_demands,
        "team_size": team_size,
        "workdays": workdays,
        "demands_per_person": demands_per_person,
        "required_per_person_per_day": required_per_person_per_day,
        "observed_per_person_per_day": observed_per_person_per_day,
        "estimated_workdays_at_observed_rate": estimated_workdays,
        "estimated_people_for_target_workdays": estimated_people,
        "estimated_total_human_hours": estimated_total_human_hours,
    }


def build_efficiency_report(
    root: Path,
    *,
    archive_dir: Path | None = None,
    assignee: str | None = None,
    since: str | None = None,
    target_demands: int = 1000,
    team_size: int = 10,
    workdays: int = 10,
) -> dict[str, Any]:
    """Build a structured efficiency report from archived close outcomes."""
    target_archive = archive_dir or (root / "workspace" / "archive")
    runs_dir = None if archive_dir is not None else (root / "workspace" / "runs")
    records = load_outcomes(target_archive, runs_dir=runs_dir)

    since_dt = _safe_parse_utc(since) if since else None
    filtered: list[dict[str, Any]] = []
    for rec in records:
        if assignee and str(rec.get("assignee") or "") != assignee:
            continue
        if since_dt is not None:
            closed_dt = _safe_parse_utc(rec.get("closed_at"))
            if closed_dt is None or closed_dt < since_dt:
                continue
        filtered.append(rec)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for rec in filtered:
        who = str(rec.get("assignee") or "unassigned").strip() or "unassigned"
        grouped.setdefault(who, []).append(rec)

    by_assignee = {
        who: _summarize_group(items)
        for who, items in sorted(grouped.items(), key=lambda pair: pair[0])
    }
    overall = _summarize_group(filtered)
    blockers = _collect_blockers(filtered)
    projection = _build_projection(
        overall,
        by_assignee,
        target_demands=target_demands,
        team_size=team_size,
        workdays=workdays,
    )

    return {
        "schema": SCHEMA_VERSION,
        "archive_dir": str(target_archive),
        "filters": {
            "assignee": assignee,
            "since": since,
        },
        "overall": overall,
        "by_assignee": by_assignee,
        "blockers": blockers,
        "projection": projection,
    }


def _fmt_num(val: float | int | None, suffix: str = "") -> str:
    if val is None:
        return "-"
    return f"{val}{suffix}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "-"
    return f"{round(val * 100, 1)}%"


def render_markdown(report: dict[str, Any]) -> str:
    """Format an efficiency report dictionary as Markdown for pilot review."""
    overall = report["overall"]
    proj = report["projection"]
    lines = [
        "# Workbench Pilot Efficiency Report",
        "",
        f"- **Total outcomes**: {overall['total']} "
        f"(Completed: {overall['completed']}, Blocked: {overall['blocked']}, Abandoned: {overall['abandoned']})",
        f"- **Overall avg/median wall minutes**: {_fmt_num(overall['avg_wall_minutes'])} / {_fmt_num(overall['median_wall_minutes'])}",
        f"- **Overall avg/median human minutes**: {_fmt_num(overall['avg_human_minutes'])} / {_fmt_num(overall['median_human_minutes'])}",
        f"- **Overall avg human interventions / review rounds**: "
        f"{_fmt_num(overall['avg_human_interventions'])} / {_fmt_num(overall['avg_review_rounds'])}",
        f"- **First-pass rate**: {_fmt_pct(overall['first_pass_rate'])} ({overall['first_pass_samples']} samples)",
        "",
        "## Per-Assignee Breakdown",
        "",
        "| Assignee | Completed | Blocked | Avg Wall (m) | Med Wall (m) | Avg Human (m) | Avg Interventions | First-Pass | Rate (cards/day) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    by_assignee = report.get("by_assignee") or {}
    if not by_assignee:
        lines.append("| _(no archived outcomes)_ | 0 | 0 | - | - | - | - | - | - |")
    else:
        for who, stats in by_assignee.items():
            lines.append(
                f"| `{who}` | {stats['completed']} | {stats['blocked']} | "
                f"{_fmt_num(stats['avg_wall_minutes'])} | {_fmt_num(stats['median_wall_minutes'])} | "
                f"{_fmt_num(stats['avg_human_minutes'])} | {_fmt_num(stats['avg_human_interventions'])} | "
                f"{_fmt_pct(stats['first_pass_rate'])} | {_fmt_num(stats['completed_per_active_day'])} |"
            )

    lines.extend(["", "## Blocker Distribution", ""])
    blockers = report.get("blockers") or []
    if not blockers:
        lines.append("- None recorded.")
    else:
        for item in blockers:
            lines.append(f"- `{item['category']}`: {item['count']}")

    lines.extend(
        [
            "",
            "## Staffing & Schedule Projection",
            "",
            f"- **Target pool**: {proj['target_demands']} demands "
            f"({proj['team_size']} contributors x {_fmt_num(proj['demands_per_person'])} cards/person "
            f"in {proj['workdays']} workdays; target pace {_fmt_num(proj['required_per_person_per_day'])} cards/person/day)",
            f"- **Observed pace (cards/person/day)**: {_fmt_num(proj['observed_per_person_per_day'])}",
            f"- **Estimated workdays for {proj['team_size']} people**: {_fmt_num(proj['estimated_workdays_at_observed_rate'])}",
            f"- **Estimated people needed for {proj['workdays']} workdays**: {_fmt_num(proj['estimated_people_for_target_workdays'])}",
            f"- **Estimated total human hours**: {_fmt_num(proj['estimated_total_human_hours'], ' h')}",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Summarize archived demand close telemetry and project rollout capacity."
    )
    parser.add_argument("--root", default=".", help="Workbench root directory")
    parser.add_argument("--archive-dir", help="Optional override path to archive directory")
    parser.add_argument("--assignee", help="Filter outcomes to one assignee")
    parser.add_argument("--since", help="Filter outcomes closed on or after ISO UTC timestamp")
    parser.add_argument("--target-demands", type=int, default=1000, help="Target backlog size (default: 1000)")
    parser.add_argument("--team-size", type=int, default=10, help="Planned contributor count (default: 10)")
    parser.add_argument("--workdays", type=int, default=10, help="Planned working days (default: 10)")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown summary instead of JSON")
    parser.add_argument("--json", action="store_true", help="Print JSON summary (default)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    archive_dir = Path(args.archive_dir).resolve() if args.archive_dir else None
    report = build_efficiency_report(
        root,
        archive_dir=archive_dir,
        assignee=args.assignee,
        since=args.since,
        target_demands=args.target_demands,
        team_size=args.team_size,
        workdays=args.workdays,
    )
    if args.markdown and not args.json:
        print(render_markdown(report), end="")
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
