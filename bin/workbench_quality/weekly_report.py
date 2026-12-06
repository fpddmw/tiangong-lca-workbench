"""Deterministic weekly telemetry, human spot checks and sanitized Issue drafts."""
from collections import defaultdict
from pathlib import Path
import json
import random
import re
from types import SimpleNamespace

from agent_execution.pools import summarize_usage
from ._common import fingerprint, inside, read_json, safe_name, sanitize
from .rule_proposals import CATEGORIES, extract_rule_proposals

FUNNEL = ("claimed", "reviewed", "persisted_st0", "audit_sampled", "audit_passed", "audit_failed",
          "submitted_st20", "published_st100", "returned_st0", "parked_gap", "deferred")
ISSUE_KINDS = ("pitfall-or-gate-fix", "system-optimization", "needs-principle", "needs-console")


def _stages(record):
    stages = {key for key in FUNNEL if record.get(key) is True}
    status = record.get("status")
    if status in FUNNEL:
        stages.add(status)
    if record.get("claimed_at") or status in ("planning", "authoring", "reviewing", "revising", "arbitrating", "persisted", "draft_for_review"):
        stages.add("claimed")
    checks = record.get("checks", {})
    if record.get("reviewed_at") or record.get("review_verdict") in ("PASS", "REVISE", "FAIL") or checks.get("heterogeneous_review") in ("pass", "fail"):
        stages.add("reviewed")
    if status in ("persisted", "draft_for_review") or record.get("persisted_at") or checks.get("persistence") == "pass":
        stages.add("persisted_st0")
    state = record.get("state_code")
    if type(state) is int:
        if state == 20:
            stages.add("submitted_st20")
        elif state == 100:
            stages.add("published_st100")
        elif state == 0 and record.get("result_ref"):
            stages.add("persisted_st0")
    if status == "submitted":
        stages.add("submitted_st20")
    if status == "published":
        stages.add("published_st100")
    if record.get("previous_state") == 20 and record.get("current_state") == 0:
        stages.add("returned_st0")
    return stages


def _usage(root, did, records):
    """Prefer original event usage via Module C; otherwise use status receipts.

    SUMMARY.attempts is a count, never a second token ledger. Repeated telemetry
    snapshots of the same attempt count once; conflicting receipts are rejected.
    """
    attempts = {}
    directory = inside(root, Path("workspace/runs") / safe_name(did))
    for record in records:
        if record.get("run_dir"):
            directory = inside(root, record["run_dir"])
        raw = record.get("attempt_records", record.get("attempts", []))
        if isinstance(raw, list):
            for index, item in enumerate(raw):
                key = str(item.get("attempt_number", item.get("attempt_id", index + 1)))
                if key in attempts and attempts[key] != item:
                    raise ValueError("Conflicting token receipts for one attempt")
                attempts[key] = item
    for path in sorted(directory.glob("attempts/*/status.json")):
        inside(root, path)
        if not path.parent.name.isdigit():
            continue
        item = read_json(path)
        events = inside(root, path.parent / "events.jsonl")
        if events.is_file():
            item["usage"] = summarize_usage([SimpleNamespace(attempt_dir=path.parent)])
        attempts[path.parent.name] = item
    return [attempts[k] for k in sorted(attempts)]


def _links(root, did, record):
    directory = inside(root, record.get("run_dir") or Path("workspace/runs") / safe_name(did))
    relative = directory.relative_to(root).as_posix()
    links = {"demand_id": did, "source_links": record.get("source_links", []),
             "evidence_links": record.get("evidence_links", [])}
    if isinstance(links["source_links"], str):
        links["source_links"] = [links["source_links"]]
    if isinstance(links["evidence_links"], str):
        links["evidence_links"] = [links["evidence_links"]]
    anchor = inside(root, directory / "evidence-anchors.json")
    if anchor.is_file():
        links["evidence_links"] = [*links["evidence_links"], relative + "/evidence-anchors.json"]
        links["source_links"] = [*links["source_links"], *[
            relative + "/" + a["source_relpath"] for a in read_json(anchor).get("anchors", [])]]
    for base in (directory / "work", directory):
        notes = inside(root, base / "evidence-notes.md")
        sources = inside(root, base / "sources")
        if notes.is_file():
            links["evidence_links"].append(notes.relative_to(root).as_posix())
        if sources.is_dir():
            for source in sorted(sources.rglob("*")):
                inside(root, source)
                if source.is_file():
                    links["source_links"].append(source.relative_to(root).as_posix())
    links["links_available"] = bool(links["source_links"] and links["evidence_links"])
    # Explicit expected locations remain useful when telemetry lacks originals.
    links["source_links"] = sorted(set(links["source_links"])) or [relative + "/sources/"]
    links["evidence_links"] = sorted(set(links["evidence_links"])) or [relative + "/evidence-notes.md"]
    return links


def _issue_drafts(records, audits, batches, proposals, limit):
    candidates = []
    for record in records + audits:
        for item in record.get("issues", []):
            candidates.append({"demand_id": record.get("demand_id"), **item})
        if record.get("issue_kind") in ISSUE_KINDS:
            candidates.append({**record, "kind": record["issue_kind"]})
        if record.get("status") == "blocked" or record.get("audit_failed") is True:
            kind = record.get("reason_code", "")
            kind = kind if kind in ISSUE_KINDS else "pitfall-or-gate-fix"
            candidates.append({"kind": kind, "title": record.get("blocked_reason", "Audit failure"),
                "detail": record.get("findings", record.get("blocked_reason", "Inspect original failure evidence")),
                "demand_id": record.get("demand_id")})
    for proposal in proposals:
        if proposal.get("pitfall_issue_draft"):
            candidates.append(proposal["pitfall_issue_draft"])
        else:
            candidates.append({"kind": "needs-principle" if proposal["category"] == CATEGORIES[1] else "system-optimization",
                "code": proposal["proposal_id"], "title": proposal.get("title", proposal["proposed_rule"]["title"]),
                "detail": proposal})
    for batch in batches:
        candidates.append({"kind": "needs-console", "title": "Console batch awaiting human approval",
                           "code": batch.get("handoff_id", batch.get("batch_id", "console")), "detail": batch})
    unique = {}
    for raw in candidates:
        item = sanitize(raw)
        kind = item.get("kind", item.get("label"))
        if kind not in ISSUE_KINDS:
            continue
        title = str(item.get("title", item.get("code", kind)))
        # A common mechanism across cards produces one issue with all samples.
        fp = fingerprint({"kind": kind, "code": item.get("code"), "title": title,
                          "json_path": item.get("json_path"),
                          "detail": item.get("detail") if not item.get("code") else None})
        if fp not in unique:
            unique[fp] = {"kind": kind, "labels": [kind], "fingerprint": fp, "title": title,
                          "detail": item.get("detail", ""), "trigger_samples": []}
        if item.get("demand_id") and item["demand_id"] not in unique[fp]["trigger_samples"]:
            unique[fp]["trigger_samples"].append(item["demand_id"])
    counts, dropped, result = defaultdict(int), defaultdict(int), []
    for fp, issue in sorted(unique.items()):
        kind = issue["kind"]
        if counts[kind] >= limit:
            dropped[kind] += 1
            continue
        counts[kind] += 1
        issue["trigger_samples"].sort()
        issue["markdown"] = (f"{issue['title']}\n\nFingerprint: `{fp}`\n\n"
            f"{issue['detail']}\n\nSamples: {', '.join(issue['trigger_samples']) or 'See attached batch/proposal'}\n\n"
            "Validation: replay trigger samples and positive controls; close only after metrics confirm the fix.\n")
        result.append(issue)
    return result, dict(sorted(dropped.items()))


def build_weekly_report(root: Path, *, week_label: str, run_records: list[dict], audit_reports: list[dict],
                        console_batches: list[dict] | None = None, rule_proposals: list[dict] | None = None,
                        seed: int = 42, max_spot_checks: int = 5, max_issues_per_kind: int = 5) -> dict:
    if not re.fullmatch(r"\d{4}-W?(?:0[1-9]|[1-4]\d|5[0-3])", week_label):
        raise ValueError("week_label must be YYYY-WW (ISO week, optionally prefixed W)")
    if type(max_spot_checks) is not int or type(max_issues_per_kind) is not int or min(max_spot_checks, max_issues_per_kind) < 0:
        raise ValueError("Report limits must be nonnegative integers")
    root = Path(root).resolve()
    grouped = defaultdict(list)
    for record in run_records:
        grouped[safe_name(record["demand_id"])].append(record)
    stages = {key: set() for key in FUNNEL}
    totals, pool_stats, latest = defaultdict(int), {}, {}
    for did, records in sorted(grouped.items()):
        ordered = sorted(records, key=lambda r: (r.get("updated_at", ""), fingerprint(r)))
        latest[did] = ordered[-1]
        for record in records:
            for key in _stages(record) - {"parked_gap", "deferred"}:
                stages[key].add(did)
        for key in ("parked_gap", "deferred"):
            if latest[did].get("status") == key or latest[did].get(key) is True:
                stages[key].add(did)
        for attempt in _usage(root, did, ordered):
            pool = str(attempt.get("pool", "unknown"))
            stats = pool_stats.setdefault(pool, {"attempts": 0, "succeeded": 0, "failed": 0, "token_usage": {}})
            stats["attempts"] += 1
            stats["succeeded"] += attempt.get("ok") is True
            stats["failed"] += attempt.get("ok") is False
            for key, value in attempt.get("usage", {}).items():
                if type(value) is not int or value < 0:
                    raise ValueError("Token usage must contain nonnegative integer counters")
                totals[key] += value
                stats["token_usage"][key] = stats["token_usage"].get(key, 0) + value
    for audit in audit_reports:
        did = safe_name(audit["demand_id"])
        stages["audit_sampled"].add(did)
        if audit.get("verdict") == "PASS" and audit.get("audit_failed") is not True:
            stages["audit_passed"].add(did)
        if audit.get("verdict") == "FAIL" or audit.get("audit_failed") is True:
            stages["audit_failed"].add(did)
    # Passed and failed are historical card counts: a re-audited card may occur
    # in both. Missing/NOT_RUN reports count sampled, never passed or failed.
    funnel = {key: len(stages[key]) for key in FUNNEL}
    selected = random.Random(seed).sample(sorted(latest), min(5, max_spot_checks, len(latest)))
    spot_checks = [_links(root, did, latest[did]) for did in selected]
    batches = sorted([b for b in (console_batches or []) if b.get("approved") is not True and
                      b.get("status", "awaiting_approval") in ("pending", "pending_approval", "awaiting_approval", "needs-console")], key=fingerprint)
    proposals = sorted(rule_proposals if rule_proposals is not None else extract_rule_proposals(run_records + audit_reports), key=lambda p: p["proposal_id"])
    if any(p.get("category") not in CATEGORIES for p in proposals):
        raise ValueError("Rule proposals must distinguish engineering and LCA methodology")
    issues, dropped = _issue_drafts(run_records, audit_reports, batches, proposals, max_issues_per_kind)
    report = sanitize({"schema": "tiangong-lca-workbench.weekly-report.v1", "title": f"Autopilot Weekly {week_label}",
        "week_label": week_label, "funnel": funnel, "token_usage": dict(sorted(totals.items())),
        "pool_stats": dict(sorted(pool_stats.items())), "spot_checks": spot_checks,
        "console_batches_awaiting_approval": batches,
        "rule_proposals": {c: [p for p in proposals if p["category"] == c] for c in CATEGORIES},
        "issue_drafts": issues, "issues_rate_limited": dropped, "counts_llm_calls": 0,
        "counting_basis": "Distinct demand IDs per observed stage; parked/deferred use latest status; audit outcomes are historical.",
        "seed": seed})
    lines = [f"# {report['title']}", "", "| Stage | Cards |", "| --- | ---: |"]
    lines += [f"| {key} | {value} |" for key, value in funnel.items()]
    lines += ["", report["counting_basis"], "", f"Token usage: {report['token_usage']}",
              f"Pools: {report['pool_stats']}", "", "## Human spot checks", ""]
    for card in report["spot_checks"]:
        links = card["source_links"] + card["evidence_links"]
        rendered = ", ".join(f"[original {i + 1}](<{url}>)" for i, url in enumerate(links)
                             if not re.match(r"(?i)(?:javascript|data|file):", url))
        lines.append(f"- {card['demand_id']}: {rendered}" + (" (expected paths; originals unverified)" if not card["links_available"] else ""))
    lines += ["", "## Console batches awaiting human approval", "", str(report["console_batches_awaiting_approval"])]
    for category, items in report["rule_proposals"].items():
        lines += ["", f"## Rule proposals: {category}", ""]
        if not items:
            lines.append("- None")
        for proposal in items:
            rule = proposal["proposed_rule"]
            lines += [f"### {proposal['proposal_id']}: {proposal.get('title', rule['title'])}", "",
                      "Pending human review; merging the declarative rule is a separate action.",
                      f"Requires code change: {proposal.get('requires_code_change', False)}", "", "Trigger samples:", ""]
            lines += [f"- {sample.get('demand_id', 'unknown')}: {sample.get('observation', '')} {sample.get('evidence_links', [])}"
                      for sample in proposal.get("trigger_samples", [])] or ["- See proposal evidence."]
            lines += ["", "Proposed rule:", "", "```json", json.dumps(rule, ensure_ascii=False, sort_keys=True, indent=2),
                      "```", "", str(proposal.get("validation_plan", "Replay trigger samples and positive controls.")),
                      str(proposal.get("rollback", "Revert the rule change in Git.")), ""]
    lines += ["", "## Issue drafts", ""]
    lines += [f"- [{i['kind']}] {i['title']} — `{i['fingerprint']}`" for i in issues] or ["- None"]
    report["markdown"] = sanitize("\n".join(lines) + "\n")
    report["feishu_summary"] = {"msg_type": "text", "content": {"text": sanitize(
        f"{report['title']}\nClaimed {funnel['claimed']} · reviewed {funnel['reviewed']} · drafts {funnel['persisted_st0']}\n"
        f"Audit {funnel['audit_passed']} pass / {funnel['audit_failed']} fail · submitted {funnel['submitted_st20']} · published {funnel['published_st100']}\n"
        f"Parked {funnel['parked_gap']} · deferred {funnel['deferred']} · console approvals {len(batches)} · proposals {len(proposals)} · spot checks {len(selected)}")}}
    return report
