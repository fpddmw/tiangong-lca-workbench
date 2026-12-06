"""Reviewable weekly proposals, Git rules and evidence-driven parked requeue."""
import ast
from collections import defaultdict
from copy import deepcopy
from fnmatch import fnmatchcase
import json
import math
from pathlib import Path
import re

from demand_adapters.base import DemandAdapter
from execution_lease import FileLock
from workbench_ops._common import requeue_demand
from workbench_safety.write_journal import has_pending_reconcile
from ._common import (atomic_json, fingerprint, inside, read_json, safe_name, sanitize,
                      utc_now, validate_schema, validate_summary)

CATEGORIES = ("engineering_retrieval", "lca_scientific_methodology")
RULE_SCHEMA = {
    "type": "object", "required": ["schema", "version", "rules"],
    "properties": {
        "schema": {"const": "tiangong-lca-workbench.rules.v1"},
        "version": {"type": "integer", "minimum": 1},
        "rules": {"type": "array", "items": {
            "type": "object", "required": ["rule_id", "category", "title", "scope_patterns", "prompt_clauses",
                "retrieval_hints", "gate_thresholds", "match_parked_reasons", "enabled", "source_proposal_id"],
            "properties": {"rule_id": {"type": "string", "minLength": 1},
                "category": {"enum": list(CATEGORIES)}, "title": {"type": "string", "minLength": 1},
                **{k: {"type": "array", "items": {"type": "string", "minLength": 1}}
                   for k in ("scope_patterns", "prompt_clauses", "retrieval_hints", "match_parked_reasons")},
                "gate_thresholds": {"type": "object"}, "enabled": {"type": "boolean"},
                "source_proposal_id": {"type": "string", "minLength": 1}},
            "additionalProperties": False}}
    }
}
_STEERING_KEYS = ("PRIORITY_CHAINS", "FORBIDDEN_METHODOLOGIES", "BACKLOG_PRIORITY_WEIGHTS", "rules")


def _literal(text):
    try:
        return json.loads(text)
    except ValueError:
        try:
            return ast.literal_eval(text)
        except (ValueError, SyntaxError):
            return text.strip().strip('"\'')


def _steering(text):
    """Parse explicit JSON blocks, YAML scalars/lists/maps or Markdown sections.

    Deliberately a small documented subset, not a second YAML implementation.
    Unknown prose is retained in steering_text, never interpreted as approval.
    """
    settings = {}
    for block in re.findall(r"```(?:json|yaml|yml)?\s*\n(.*?)```", text, re.S):
        try:
            obj = json.loads(block)
        except ValueError:
            continue
        if isinstance(obj, dict):
            settings.update({k: v for k, v in obj.items() if k in _STEERING_KEYS})
    active = None
    for line in text.splitlines():
        match = re.match(r"^\s*(?:#{1,6}\s*)?(PRIORITY_CHAINS|FORBIDDEN_METHODOLOGIES|BACKLOG_PRIORITY_WEIGHTS)\s*(?::|=)?\s*(.*?)\s*$", line)
        if match:
            active, value = match.groups()
            if value:
                settings[active] = _literal(value)
                active = None
            else:
                settings[active] = {} if active == "BACKLOG_PRIORITY_WEIGHTS" else []
            continue
        if line.lstrip().startswith("#"):
            active = None
        if not active:
            continue
        entry = re.match(r"^\s*(?:[-*]\s+)?([^#`].*?)\s*$", line)
        if not entry:
            continue
        value = entry[1]
        if active == "BACKLOG_PRIORITY_WEIGHTS":
            if ":" in value:
                key, number = value.split(":", 1)
                settings[active][str(_literal(key))] = _literal(number.strip())
        elif re.match(r"^\s*[-*]\s+", line):
            settings[active].append(str(_literal(value)))
    for key in ("PRIORITY_CHAINS", "FORBIDDEN_METHODOLOGIES"):
        if key in settings and (not isinstance(settings[key], list) or any(not isinstance(x, str) for x in settings[key])):
            raise ValueError(key + " must be a list of strings")
    if "BACKLOG_PRIORITY_WEIGHTS" in settings:
        weights = settings["BACKLOG_PRIORITY_WEIGHTS"]
        if not isinstance(weights, dict) or any(type(v) not in (int, float) or not math.isfinite(v) for v in weights.values()):
            raise ValueError("BACKLOG_PRIORITY_WEIGHTS must map names to numbers")
    return settings


def _load_rules(root):
    path = inside(root, Path(".control/rules/rules.json"))
    doc = read_json(path) if path.exists() else {"schema": "tiangong-lca-workbench.rules.v1", "version": 1, "rules": []}
    validate_schema(doc, RULE_SCHEMA)
    if len({r["rule_id"] for r in doc["rules"]}) != len(doc["rules"]):
        raise ValueError("Duplicate declarative rule_id")
    return doc


def load_effective_rules(root: Path) -> dict:
    root = Path(root).resolve()
    doc = deepcopy(_load_rules(root))
    path = inside(root, Path("steering.md"))
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    steering = _steering(text)
    rules = {r["rule_id"]: r for r in doc["rules"]}
    for override in steering.get("rules", []):
        if not isinstance(override, dict) or "rule_id" not in override:
            raise ValueError("steering rules require rule_id")
        rid = override["rule_id"]
        rules[rid] = {**rules.get(rid, {}), **override}
    doc["rules"] = sorted(rules.values(), key=lambda r: r["rule_id"])
    validate_schema(doc, RULE_SCHEMA)
    for key in _STEERING_KEYS[:-1]:
        default = {} if key == "BACKLOG_PRIORITY_WEIGHTS" else []
        doc[key] = steering.get(key, doc.get(key, default))
    return {**doc, "precedence": "steering_overrides_declarative", "steering": steering, "steering_text": text}


def extract_rule_proposals(telemetry_records: list[dict]) -> list[dict]:
    clusters = defaultdict(dict)
    scientific = re.compile(r"denominator|boundary|allocation|proxy|representativ|geograph|分母|边界|分配|代理|口径|守恒", re.I)
    signals = ("rework_hotspots", "parked_gaps", "blocked_reasons", "audit_failures",
               "gap_reason", "blocked_reason", "rework_reason", "missing_evidence")
    for record in telemetry_records:
        samples = []
        for field in signals:
            raw = record.get(field, [])
            samples.extend(raw if isinstance(raw, list) else [raw])
        if record.get("audit_failed"):
            samples.extend(record.get("findings", []))
        if record.get("status") == "blocked":
            samples.append(record.get("reason_code", record.get("reason", "")))
        for sample in samples:
            item = sample if isinstance(sample, dict) else {"reason": str(sample)}
            reason = item.get("code") or item.get("reason") or item.get("detail") or ""
            if not reason:
                continue
            category = item.get("category", record.get("category"))
            if category not in CATEGORIES:
                category = CATEGORIES[1] if scientific.search(reason) else CATEGORIES[0]
            norm = " ".join(sanitize(reason).casefold().split())
            did = str(record.get("demand_id", record.get("task_id", "unknown")))
            candidate = sanitize({"demand_id": did, "observation": reason,
                "evidence_links": record.get("evidence_links", []),
                "requires_code_change": item.get("requires_code_change", record.get("requires_code_change", False)) is True,
                "retrieval_hints": item.get("retrieval_hints", record.get("retrieval_hints", []))})
            cluster = clusters[(category, norm)]
            if did in cluster:
                old = cluster[did]
                candidate["requires_code_change"] |= old["requires_code_change"]
                candidate["retrieval_hints"] = sorted(set(candidate["retrieval_hints"] + old["retrieval_hints"]))
                candidate["evidence_links"] = sorted(set(candidate["evidence_links"] + old["evidence_links"]))
                candidate["observation"] = min(candidate["observation"], old["observation"])
            cluster[did] = candidate
    proposals = []
    for (category, reason), samples in sorted(clusters.items()):
        if len(samples) < 2:
            continue
        pid = "weekly-" + fingerprint([category, reason])[:16]
        needs_code = any(s["requires_code_change"] for s in samples.values())
        hints = sorted({h for s in samples.values() for h in s["retrieval_hints"]})
        rule = {"rule_id": "rule-" + pid[7:], "category": category, "title": reason,
                "scope_patterns": [], "prompt_clauses": ["Verify and document resolution of: " + reason],
                "retrieval_hints": hints, "gate_thresholds": {}, "match_parked_reasons": [reason],
                "enabled": True, "source_proposal_id": pid}
        proposal = {"proposal_id": pid, "title": reason, "category": category, "requires_code_change": needs_code,
                    "review_status": "pending_review", "trigger_samples": [samples[k] for k in sorted(samples)],
                    "affected_scope": "Only cards matching the recorded reason; scientific scope needs reviewer confirmation.",
                    "proposed_rule": rule, "validation_plan": "Replay trigger samples and positive controls before adoption.",
                    "requeue_impact": {"statuses": ["parked_gap", "deferred"], "match_parked_reasons": [reason]},
                    "rollback": "git revert the rule change; already requeued cards retain their original receipt."}
        if needs_code:
            proposal["pitfall_issue_draft"] = {"kind": "pitfall-or-gate-fix", "title": reason,
                "detail": "Implement a deterministic fix and regression test for: " + reason,
                "proposal_id": pid, "trigger_samples": proposal["trigger_samples"]}
        proposals.append(proposal)
    return proposals


def apply_rule_proposal(root: Path, proposal: dict) -> Path:
    root = Path(root).resolve()
    if proposal.get("category") not in CATEGORIES or type(proposal.get("requires_code_change")) is not bool:
        raise ValueError("Proposal requires a supported category and boolean requires_code_change")
    pid = safe_name(proposal["proposal_id"])
    rule = deepcopy(proposal["proposed_rule"])
    rule["source_proposal_id"] = pid
    if rule.get("category") != proposal["category"]:
        raise ValueError("Proposal and rule categories must agree")
    with FileLock(root, ["module-e-rules"]):
        doc = _load_rules(root)
        rules = {r["rule_id"]: r for r in doc["rules"]}
        if rules.get(rule["rule_id"]) == rule:
            return root / ".control/rules/rules.json"
        rules[rule["rule_id"]] = rule
        doc.update(version=doc["version"] + 1, rules=[rules[k] for k in sorted(rules)])
        validate_schema(doc, RULE_SCHEMA)
        path = inside(root, Path(".control/rules/rules.json"))
        atomic_json(path, doc)
    return path


def _matches(rule, record):
    text = " ".join(str(record.get(k, "")) for k in
                    ("gap_reason", "missing_evidence", "domain", "keywords", "reason_code", "methodology")).casefold()
    terms = rule["match_parked_reasons"] + rule["retrieval_hints"]
    scopes = rule["scope_patterns"]
    scope_ok = not scopes or any(fnmatchcase(str(record.get(k, "")).casefold(), p.casefold())
                                 for p in scopes for k in ("domain", "demand_id"))
    return scope_ok and (any(t.casefold() in text for t in terms) or (bool(scopes) and not terms))


def requeue_matching_parked_cards(root: Path, *, adapter: DemandAdapter | None = None,
                                parked_records: list[dict] | None = None, dry_run: bool = False) -> dict:
    root = Path(root).resolve()
    cfg = load_effective_rules(root)
    records = deepcopy(parked_records) if parked_records is not None else []
    if parked_records is None:
        home = inside(root, Path("workspace/runs"))
        for path in sorted(home.glob("*/SUMMARY.json")):
            inside(root, path)
            summary = read_json(path)
            receipt_path = inside(root, path.parent / "rule-requeue.json")
            receipt = read_json(receipt_path) if receipt_path.is_file() else {}
            resuming = receipt.get("local_state_updated") is False
            if summary.get("status") not in ("parked_gap", "deferred") and not (summary.get("status") == "open" and resuming):
                continue
            record = {}
            for name in ("demand.json", "parked-gap-report.json"):
                extra = inside(root, path.parent / name)
                if extra.is_file():
                    record.update(read_json(extra))
            records.append({**record, **summary, "run_dir": str(path.parent),
                            "status": receipt["previous_status"] if resuming else summary["status"]})
    result = {"dry_run": dry_run, "matched": [], "requeued": [], "skipped": [], "errors": []}
    seen = set()
    def priority(record):
        domain = str(record.get("domain", ""))
        rank = next((i for i, chain in enumerate(cfg["PRIORITY_CHAINS"]) if chain.casefold() in domain.casefold()), len(cfg["PRIORITY_CHAINS"]))
        return (-cfg["BACKLOG_PRIORITY_WEIGHTS"].get(domain, 0), rank, str(record.get("demand_id", "")))

    for record in sorted(records, key=priority):
        did = safe_name(record["demand_id"])
        if did in seen or record.get("status") not in ("parked_gap", "deferred"):
            continue
        seen.add(did)
        directory = inside(root, record.get("run_dir") or Path("workspace/runs") / did)
        text = " ".join(str(record.get(k, "")) for k in ("domain", "keywords", "gap_reason", "methodology")).casefold()
        if any(term.casefold() in text for term in cfg["FORBIDDEN_METHODOLOGIES"] if term):
            result["skipped"].append({"demand_id": did, "reason": "steering forbids methodology"})
            continue
        previous_path = inside(root, directory / "rule-requeue.json")
        previous = read_json(previous_path) if previous_path.is_file() else {}
        history = set(previous.get("applied_fingerprints", [])) if previous.get("local_state_updated", True) else set()
        rules = [r for r in cfg["rules"] if r["enabled"] and fingerprint(r) not in history and _matches(r, record)]
        if not rules:
            continue
        match = {"demand_id": did, "rule_ids": [r["rule_id"] for r in rules], "previous_status": record["status"]}
        result["matched"].append(match)
        if dry_run:
            continue
        try:
            with FileLock(root, ["module-e-requeue", did]):
                # Re-read after locking; another worker may have already consumed
                # this rule revision while this scan was in progress.
                previous = read_json(previous_path) if previous_path.is_file() else {}
                history = set(previous.get("applied_fingerprints", [])) if previous.get("local_state_updated", True) else set()
                rules = [r for r in rules if fingerprint(r) not in history]
                if not rules:
                    continue
                summary_path = inside(root, directory / "SUMMARY.json")
                summary = read_json(summary_path) if summary_path.is_file() else None
                resuming_open = previous.get("local_state_updated") is False and summary and summary["status"] == "open"
                if summary and summary["status"] not in ("parked_gap", "deferred") and not resuming_open:
                    raise ValueError("Local status changed; re-inspect before requeue")
                if record.get("pending_reconcile") or has_pending_reconcile(directory):
                    raise ValueError("Unresolved write must be reconciled before requeue")
                stamp = utc_now()
                if summary is None:
                    summary = {"schema": "tiangong-lca-workbench.summary.v1", "demand_id": did,
                        "snapshot_sha256": None, "checks": {"offline_gate": "not_run", "heterogeneous_review": "not_run", "persistence": "not_run"},
                        "attempts": 0}
                summary.update(status="open", updated_at=stamp)
                validate_summary(summary)
                state_path = inside(root, directory / "demand.json")
                state = read_json(state_path) if state_path.exists() else deepcopy(record)
                if state.get("status") not in (None, "blocked", "parked_gap", "deferred", "open"):
                    raise ValueError("Local demand is active or closed; cannot reopen")
                state.update(status="open", assignee=None, lease_until=None, claimed_at=None, updated_at=stamp)
                if adapter is not None:
                    board = adapter.get_demand(did)
                    if board.get("status") not in ("blocked", "parked_gap", "deferred", "open"):
                        raise ValueError("Board card is active or closed; cannot reopen")
                    if board.get("status") != "open":
                        requeue_demand(adapter, did, {"reason": "Git rule update", **match})
                receipt = {**match, "status": "open", "updated_at": stamp,
                           "local_state_updated": False,
                           "applied_fingerprints": sorted(set(previous.get("applied_fingerprints", [])) | {fingerprint(r) for r in rules})}
                atomic_json(previous_path, receipt)
                atomic_json(summary_path, summary)
                atomic_json(state_path, state)
                atomic_json(previous_path, {**receipt, "local_state_updated": True})
                result["requeued"].append(match)
        except (OSError, ValueError, RuntimeError) as exc:
            result["errors"].append({"demand_id": did, "error": sanitize(str(exc))})
    result["ok"] = not result["errors"]
    return result
