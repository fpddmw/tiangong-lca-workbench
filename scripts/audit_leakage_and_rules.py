#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lci_bench.checks.flow_registry import (
    BANNED_GENERIC_WASTE_PREFIXES,
    BANNED_GENERIC_WASTE_UUIDS,
    load_flow_guardrails,
    protected_families,
)
from lci_bench.workspace_assets import DOMAIN, INDEX_NAME, files, mounted_bytes, verify_assets
from scripts.preflight_workspace import audit_assets

_CASE_RESIDUAL_RE = re.compile(
    r"31fba8ef|4e05fec1|851fd235|50dbbcae|5b3acbab|e64eb06c|C2A-PP|V2-PP",
    re.IGNORECASE,
)


def audit_guardrail_purification() -> dict:
    guardrails_doc = json.loads((DOMAIN / "guardrails/flow-guardrails.json").read_text(encoding="utf-8"))
    policy_text = (DOMAIN / "guardrails/policy.json").read_text(encoding="utf-8")
    policy_doc = json.loads(policy_text)
    ts_text = (REPO_ROOT / "tools/ts/src/guardrails.ts").read_text(encoding="utf-8")
    py_text = (REPO_ROOT / "lci_bench/checks/flow_registry.py").read_text(encoding="utf-8")
    loaded = load_flow_guardrails(REPO_ROOT)

    issues: list[str] = []
    if guardrails_doc.get("rule_scope") != "universal_scientific_guardrails_only":
        issues.append("flow-guardrails.json missing universal rule_scope")
    if policy_doc.get("rule_scope") != "universal_scientific_guardrails_only":
        issues.append("policy.json missing universal rule_scope")
    for field in (
        "banned_generic_waste_prefixes",
        "banned_generic_waste_uuids",
        "forbidden_held_m3_flows",
        "poisoned_providers",
        "excluded_flows",
    ):
        if guardrails_doc.get(field):
            issues.append(f"flow-guardrails.json still contains non-empty {field}")
    if BANNED_GENERIC_WASTE_UUIDS or BANNED_GENERIC_WASTE_PREFIXES:
        issues.append("flow_registry.py still defines non-empty hardcoded banned waste fallback constants")
    for key in (
        "banned_generic_waste_prefixes",
        "banned_generic_waste_uuids",
        "held_m3_keys",
        "held_m3_uuids",
        "poisoned_flows",
        "poisoned_entities",
        "excluded_flow_keys",
        "excluded_flow_uuids",
    ):
        if loaded.get(key):
            issues.append(f"load_flow_guardrails() still returns non-empty {key}")
    for label, text in (
        ("flow-guardrails.json", json.dumps(guardrails_doc)),
        ("policy.json", policy_text),
        ("tools/ts/src/guardrails.ts", ts_text),
        ("lci_bench/checks/flow_registry.py", py_text),
    ):
        if match := _CASE_RESIDUAL_RE.search(text):
            issues.append(f"{label} retains case-specific token: {match.group(0)}")
    for skill_md in sorted((DOMAIN / "skills").rglob("*.md")):
        if match := _CASE_RESIDUAL_RE.search(skill_md.read_text(encoding="utf-8")):
            issues.append(f"{skill_md.relative_to(REPO_ROOT)} retains case-specific token: {match.group(0)}")
    return {"ok": not issues, "issues": issues}


def audit() -> dict:
    verify_assets()
    visible = [(name, mounted_bytes(source, name)) for source, name in files()]
    episodes = {}
    for split in ("set_a", "set_b"):
        for reference in sorted((REPO_ROOT / "datasets" / split).glob("*/private_eval/g1_g4_reference.json")):
            episodes[f"{split}/{reference.parents[1].name}"] = audit_assets(visible, reference)
    protected = protected_families(REPO_ROOT, DOMAIN / "guardrails" / INDEX_NAME)
    guardrail_purity = audit_guardrail_purification()
    ok = bool(protected) and guardrail_purity["ok"] and not any(any(report.values()) for report in episodes.values())
    return {
        "ok": ok,
        "episodes": episodes,
        "guardrail_purity": guardrail_purity,
        "protected_families": len(protected),
        "index_mounted": False,
    }


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    report = audit()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
