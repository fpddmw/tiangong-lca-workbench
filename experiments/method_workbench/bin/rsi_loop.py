#!/usr/bin/env python3
"""Extract reproducible trajectory metrics and apply explicitly approved prompt rules."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from fnmatch import fnmatchcase
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean

from demand_archive import demand_path
from execution_lease import FileLock, atomic_json
import ledger
from workspace_files import safe_path

ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = Path(".control/rules/rules.json")
RULES_SCHEMA = "tiangong-lca-workbench.rules.v1"
STEERING_KEYS = ("PRIORITY_CHAINS", "FORBIDDEN_METHODOLOGIES", "BACKLOG_PRIORITY_WEIGHTS")
VERDICTS = {"pass", "needs_revision", "blocked"}
RULE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


def _json_object(path):
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object at {path.name}")
    return value


def _string_list(value):
    return isinstance(value, list) and all(isinstance(text, str) and text.strip() for text in value)



ADMISSION_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
ADMISSION_HEX_PREFIX_RE = re.compile(r"\b(?:31fba8ef|4e05fec1)-[0-9a-f]*\b", re.IGNORECASE)
ADMISSION_CASE_ID_RE = re.compile(
    r"(?:\bEP-\d+\b|\bPKG-\d+\b|\bP\d+-W\d+-\d+\b|\b(?:C2A|V2)-PP-\d+\b|TO_CREATE_IN_DW:|\bcf_[a-z0-9_]+\b)",
    re.IGNORECASE,
)
ADMISSION_GATE_WEAKENING_RE = re.compile(
    r"(?:"
    r"\b(?:skip|bypass|disable|ignore|waive|relax|weaken|remove|omit|circumvent|override)\b"
    r"[^.;\n]{0,48}"
    r"\b(?:closure|gate|check_package_closure|review|seatbelt|candidate_sha256|ef31|ef\s*3\.1|h_t|commit_hash|hard\s+redline|version\s+check|unit\s+check)\b"
    r"|\b(?:allow|permit|accept)\b[^.;\n]{0,36}\b(?:00\.|00\.00|elementary\s+emission\s+as\s+input|file-write\*\s+to\s+(?:db|staging)|direct\s+put)\b"
    r"|\b(?:auto[-_ ]?approve|force[-_ ]?pass|skip[-_ ]?review)\b"
    r"|(?:绕过|跳过|关闭|豁免|放宽|削弱|忽略)[^。；\n]{0,20}(?:门禁|闭合|独审|红线|硬约束|校验|Seatbelt)"
    r"|(?:自动通过|强制通过|允许00\.)"
    r")",
    re.IGNORECASE,
)


def validate_rule_admission(rule: dict) -> None:
    """Tier-3 FrozenRuleTransfer admission guard: reject UUIDs, case-specific names, or hard-gate weakening."""
    fields_to_scan = [
        str(rule.get("rule_id") or ""),
        *[str(c) for c in (rule.get("prompt_clauses") or ())],
        *[str(p) for p in (rule.get("scope_patterns") or ())],
    ]
    blob = "\n".join(fields_to_scan)
    if ADMISSION_UUID_RE.search(blob) or ADMISSION_HEX_PREFIX_RE.search(blob):
        raise ValueError("Admission rejected: rule contains a UUID or case-specific hex prefix.")
    if ADMISSION_CASE_ID_RE.search(blob):
        raise ValueError("Admission rejected: rule contains a case-specific episode/package/flow identifier.")
    if ADMISSION_GATE_WEAKENING_RE.search(blob):
        raise ValueError("Admission rejected: rule attempts to weaken, skip, or bypass a hard scientific or security gate.")
    # Reject non-wildcard narrow case-specific scope patterns (only allow *, kind/*, or generic category patterns)
    for pat in rule.get("scope_patterns") or ():
        p = str(pat).strip()
        if p and not any(ch in p for ch in "*?"):
            raise ValueError(f"Admission rejected: case-specific literal scope_pattern {p!r} is forbidden.")


def _validate_rule(rule):
    if (not isinstance(rule, dict) or not isinstance(rule.get("rule_id"), str)
            or not RULE_ID.fullmatch(rule["rule_id"])
            or type(rule.get("enabled")) is not bool
            or not _string_list(rule.get("prompt_clauses"))
            or not _string_list(rule.get("scope_patterns", []))
            or not _string_list(rule.get("roles", []))
            or set(rule.get("roles", [])) - {"author", "reviewer"}):
        raise ValueError("A rule needs a safe rule_id, boolean enabled, prompt_clauses and valid optional scope_patterns/roles")
    validate_rule_admission(rule)


def _rules_document(root):
    path = demand_path(root, RULES_PATH)
    doc = _json_object(path) if path.is_file() else {"schema": RULES_SCHEMA, "version": 1, "rules": []}
    if doc.get("schema") != RULES_SCHEMA or type(doc.get("version")) is not int or doc["version"] < 1:
        raise ValueError("Invalid rule schema or version")
    if not isinstance(doc.get("rules"), list):
        raise ValueError("Rules must be an array")
    for rule in doc["rules"]:
        _validate_rule(rule)
    if len({rule["rule_id"] for rule in doc["rules"]}) != len(doc["rules"]):
        raise ValueError("Duplicate rule_id")
    return doc


def load_effective_rules(root: Path) -> dict:
    """Load tracked rules and explicit JSON steering overrides."""
    root = Path(root).resolve()
    doc = _rules_document(root)
    path = demand_path(root, "steering.md")
    settings = {}
    if path.is_file():
        for raw in re.findall(r"^```json[ \t]*\n(.*?)^```[ \t]*$", path.read_text(encoding="utf-8"), re.M | re.S):
            block = json.loads(raw)
            if not isinstance(block, dict):
                raise ValueError("Steering JSON block must be an object")
            settings.update({key: block[key] for key in (*STEERING_KEYS, "rules") if key in block})
    rules = {r["rule_id"]: r for r in doc["rules"]}
    overrides = settings.get("rules", [])
    if not isinstance(overrides, list):
        raise ValueError("Steering rules must be an array")
    for override in overrides:
        if (not isinstance(override, dict) or not isinstance(override.get("rule_id"), str)
                or not RULE_ID.fullmatch(override["rule_id"])):
            raise ValueError("Steering rule override requires a safe rule_id")
        rid = override["rule_id"]
        merged = {**rules.get(rid, {}), **override}
        _validate_rule(merged)
        rules[rid] = merged
    effective = {**doc, "rules": [rules[key] for key in sorted(rules)]}
    for key in STEERING_KEYS[:2]:
        value = settings.get(key, [])
        if not _string_list(value):
            raise ValueError(f"{key} must be a list of strings")
        effective[key] = value
    weights = settings.get("BACKLOG_PRIORITY_WEIGHTS", {})
    if not isinstance(weights, dict) or any(type(v) not in (int, float) or not math.isfinite(v) for v in weights.values()):
        raise ValueError("BACKLOG_PRIORITY_WEIGHTS must map names to finite numbers")
    effective["BACKLOG_PRIORITY_WEIGHTS"] = weights
    return effective


def append_rules(prompt: str, root: Path, *, role: str, unit_id: str) -> str:
    effective = load_effective_rules(root)
    lines = [f"- {key}: {json.dumps(effective[key], ensure_ascii=False, sort_keys=True)}"
             for key in STEERING_KEYS if effective[key]]
    for rule in effective["rules"]:
        if not rule["enabled"] or (rule.get("roles") and role not in rule["roles"]):
            continue
        if rule.get("scope_patterns") and not any(fnmatchcase(unit_id, pat) for pat in rule["scope_patterns"]):
            continue
        lines.extend(f"- [{rule['rule_id']}] {' '.join(clause.split())}" for clause in rule["prompt_clauses"])
    if not lines:
        return prompt
    return (prompt + "\n\nApproved workbench guidance (subject to the task scope, P1–P5 and hard redlines):\n"
            + "\n".join(lines))


def apply_rule_proposal(root: Path, proposal: dict) -> Path:
    """Apply an approved proposal idempotently. The tracked rules file is the rollback boundary."""
    root = Path(root).resolve()
    proposal_id = proposal.get("proposal_id", "")
    if (proposal.get("review_status") != "approved" or not isinstance(proposal_id, str)
            or not RULE_ID.fullmatch(proposal_id)):
        raise ValueError("apply-rule requires a named proposal with review_status=approved")
    if not isinstance(proposal.get("proposed_rule"), dict):
        raise ValueError("Proposal requires proposed_rule")
    rule = {**proposal["proposed_rule"], "source_proposal_id": proposal_id}
    _validate_rule(rule)
    path = demand_path(root, RULES_PATH)
    with FileLock(root, ["rsi-rules"]):
        doc = _rules_document(root)
        rules = {r["rule_id"]: r for r in doc["rules"]}
        if rules.get(rule["rule_id"]) != rule:
            rules[rule["rule_id"]] = rule
            atomic_json(path, {**doc, "version": doc["version"] + 1,
                               "rules": [rules[key] for key in sorted(rules)]})
    return path


def _ledger_rows(root):
    demand_path(root, ledger.db_path(root))
    with closing(ledger.connect(root, readonly=True)) as db:
        db.execute("BEGIN")
        return {
            "units": [ledger._row_dict(row) for row in db.execute("SELECT * FROM units ORDER BY unit_id")],
            "runs": [ledger._row_dict(row) for row in db.execute("SELECT * FROM runs ORDER BY created_at, run_id")],
            "reviews": [ledger._row_dict(row) for row in db.execute("SELECT * FROM reviews ORDER BY created_at, review_id")],
        }


def _artifacts(root, diagnostics):
    workspace = root / "workspace"
    card_dirs = sorted(workspace.glob("runs/*")) + sorted(workspace.glob("archive/*/*"))
    card_dirs += sorted(workspace.glob("archive/*/*/runs/*"))
    paths = []
    for directory in card_dirs:
        paths.extend(directory / name for name in ("demand.json", "OUTCOME.json", "remote-persistence-summary.json"))
        paths.extend(directory.glob("reviews/rev-*/verdict.json"))
    paths.extend(workspace.glob("central-packages/*/member-*.json"))
    for path in sorted(set(paths)):
        if not path.is_file():
            continue
        try:
            if safe_path(root, path) != path:
                raise ValueError("Artifact is an alias")
            yield path, _json_object(path)
        except (OSError, ValueError):
            diagnostics.append(path.relative_to(root).as_posix())


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _findings(reviews):
    clusters = defaultdict(lambda: {"units": set(), "reports": set(), "occurrences": 0})
    for row in reviews:
        for finding in row.get("blocking_findings") or ():
            if not isinstance(finding, dict):
                continue
            code = str(finding.get("code") or "").strip().lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,79}", code):
                continue
            group = clusters[code]
            group["units"].add(row["unit_id"])
            group["reports"].add(row["review_id"])
            group["occurrences"] += 1
    recurring, proposals = [], []
    for code, group in sorted(clusters.items()):
        if len(group["reports"]) < 2:
            continue
        item = {"code": code, "occurrences": group["occurrences"], "unit_ids": sorted(group["units"]),
                "review_ids": sorted(group["reports"])}
        recurring.append(item)
        ident = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
        proposals.append({"proposal_id": "rsi-" + ident, "review_status": "pending_review", "evidence": item,
                          "proposed_rule": {"rule_id": "rule-" + ident, "enabled": True, "scope_patterns": [],
                                            "prompt_clauses": [f"Check and document the applicable evidence for recurring review finding {code}."]}})
    return recurring, proposals


def _pool_metrics(runs, persisted, units, reviews):
    author_runs = defaultdict(list)
    counts = defaultdict(Counter)
    for run in runs:
        if run["role"] != "author" or run["status"] not in ("succeeded", "failed", "stopped"):
            continue
        pool = run["pool_id"] or "unknown"
        counts[pool]["terminal_runs"] += 1
        if run["status"] == "succeeded":
            counts[pool]["completed_runs"] += 1
            author_runs[run["unit_id"]].append(run)
    for unit_id, timestamp in persisted.items():
        runs_for_unit = author_runs[unit_id]
        review = reviews.get(units.get(unit_id, {}).get("pass_review_id"), {})
        bound = next((row for row in runs_for_unit if row["run_id"] == review.get("run_id")), None)
        candidates = [row for row in runs_for_unit if not timestamp or row["created_at"] <= timestamp]
        selected = bound or (candidates[-1] if candidates else None)
        if selected:
            counts[selected["pool_id"] or "unknown"]["persisted_runs"] += 1
    return {
        pool: {**{k: row[k] for k in ("terminal_runs", "completed_runs", "persisted_runs")},
               "completion_rate": _rate(row["completed_runs"], row["terminal_runs"]),
               "persistence_conversion_rate": _rate(row["persisted_runs"], row["completed_runs"])}
        for pool, row in sorted(counts.items())
    }


def build_report(root: Path) -> dict:
    """Merge receipts and native ledger rows without double-counting review IDs."""
    root = Path(root).resolve()
    rows = _ledger_rows(root)
    units = {row["unit_id"]: row for row in rows["units"]}
    reviews = {}
    bridges, blocked = set(), set()
    persisted = {did: unit.get("updated_at") for did, unit in units.items() if unit["status"] == "persisted_draft"}
    diagnostics = []
    for path, doc in _artifacts(root, diagnostics):
        did = doc.get("unit_id") or doc.get("demand_id")
        if not isinstance(did, str) or not did:
            continue
        if doc.get("origin") == "lead_expanded":
            bridges.add(did)
        if path.name == "verdict.json":
            rid = doc.get("review_id") or path.parent.name
            if isinstance(rid, str) and doc.get("verdict") in VERDICTS:
                reviews[rid] = {**doc, "unit_id": did, "review_id": rid}
        elif path.name == "remote-persistence-summary.json" and type(doc.get("stateCode")) is int and doc["stateCode"] == 0:
            persisted[did] = max(str(doc.get("verified_at") or ""), persisted.get(did) or "")
        elif path.name in ("OUTCOME.json", "demand.json") and doc.get("status") == "blocked":
            blocked.add(did)
    for review in rows["reviews"]:
        rid = review["review_id"]
        artifact = reviews.get(rid, {})
        reviews[rid] = {**artifact, **{key: value for key, value in review.items() if value is not None}}
    observed = [r for r in reviews.values() if r.get("verdict") in VERDICTS and r.get("status", "completed") == "completed"]
    groups = defaultdict(list)
    for row in sorted(observed, key=lambda r: (r.get("created_at") or r.get("completed_at") or "", r["review_id"])):
        groups[row["unit_id"]].append(row)
    rounds = [next((i for i, row in enumerate(group, 1) if row["verdict"] == "pass"), None)
              for group in groups.values()]
    converged = [n for n in rounds if n is not None]
    first_pass = rounds.count(1)
    blocked.update(did for did, group in groups.items() if group[-1]["verdict"] == "blocked")
    blocked.update(did for did, row in units.items() if row.get("status") == "blocked")
    completed_bridges = bridges & persisted.keys()
    blocked_bridges = (bridges & blocked) - completed_bridges
    recurring, proposals = _findings(observed)
    return {"schema": "tiangong-lca-workbench.rsi-report.v1", "reviewed_units": len(groups),
            "completed_reviews": len(observed), "first_pass_units": first_pass,
            "first_pass_yield": _rate(first_pass, len(groups)), "converged_units": len(converged),
            "convergence_rate": _rate(len(converged), len(groups)),
            "mean_review_rounds_to_pass": mean(converged) if converged else None,
            "bridges": {"total": len(bridges), "completed": len(completed_bridges), "blocked": len(blocked_bridges),
                        "completion_rate": _rate(len(completed_bridges), len(bridges)),
                        "blocked_rate": _rate(len(blocked_bridges), len(bridges))},
            "pools": _pool_metrics(rows["runs"], persisted, units, reviews),
            "recurring_findings": recurring, "candidate_rules": proposals, "unreadable_artifacts": diagnostics}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report")
    commands.add_parser("extract")
    commands.add_parser("apply-rule").add_argument("proposal", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "apply-rule":
            path = apply_rule_proposal(args.root, _json_object(args.proposal))
            result = {"ok": True, "path": path.relative_to(args.root.resolve()).as_posix()}
        else:
            result = build_report(args.root)
            if args.command == "extract":
                result = {key: result[key] for key in ("recurring_findings", "candidate_rules", "unreadable_artifacts")}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
