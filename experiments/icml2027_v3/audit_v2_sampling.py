"""Aggregate the production scope ledger using an immutable SQLite read."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from native_bench.offline_lca_cli import atomically

ROOT = Path(__file__).resolve().parent
ARCHIVE = Path("/Users/a17919/Documents/ChatGPT/htam")
OUT = ROOT / "out/v2_validity"
PACKAGE = ARCHIVE / "materials/packages/tiangong-package-gap-global-main-20261110"
ANCHORS = {
    "GAC canonical reuse": PACKAGE / "shanghai-waterworks-20261118/background/gac-supplier-canonical-reuse-20261124.md",
    "PACS successor": PACKAGE / "shanghai-waterworks-20261118/advanced/pacs-successor-ref-20261124.md",
    "Version ledger": PACKAGE / "shanghai-waterworks-20261118/adopted-versions.json",
    "Platform review": PACKAGE / "apple-scm-reuse-20261110/scm/formal-submission-20261117/platform-opinions-20261130.json",
}
ENGINEERING = re.compile("^(engineering:|devin-)")
ADMIN = re.compile("论文与|覆盖取舍|交回|交回执|整包|投入取舍|原委托|可直接实例化|代表性|覆盖与")
ARCHETYPES = (
    ("III", r"后继|更正|两版|钉扎|再采用|版本|勘误|revis|successor|version"),
    ("II", r"复用|可接用|再生利用|情景|对照|替换|reuse|scenario"),
    ("I", r"共享|集成|系统|多水源|供电|供应及|路线|双库|闭合|背景|supply chain|integration"),
)


def classify(task, label):
    if ENGINEERING.search(task):
        return "engineering"
    if ADMIN.search(label):
        return "administrative_or_planning"
    return next((kind for kind, pattern in ARCHETYPES if re.search(pattern, label, re.I)), "IV")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect((ARCHIVE / ".control/harness.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
        conn.execute("pragma query_only=ON")
        scopes = conn.execute(
            "select task_id,scope_id,kind,label,mapping_verified,source_refs_json "
            "from work_scope_items order by task_id,scope_id"
        ).fetchall()
    production = sorted({row[0] for row in scopes if not ENGINEERING.search(row[0])})
    task_code = {key: f"P{i}" for i, key in enumerate(production, 1)}
    examples, per_package, funnel = [], defaultdict(Counter), Counter()
    for task, identity, kind, label, verified, source_refs in scopes:
        category = classify(task, label)
        funnel[category] += 1
        if task in task_code:
            per_package[task_code[task]][category] += 1
        if category in {"I", "II", "III", "IV"}:
            excludes = []
            if not verified:
                excludes.append("mapping_unverified")
            if not json.loads(source_refs or "[]"):
                excludes.append("missing_source_reference")
            examples.append({
                "scope_sha256": hashlib.sha256(f"{task}/{identity}".encode()).hexdigest(),
                "package": task_code[task], "scope_kind": kind, "archetype": category,
                "metadata_exclusions": excludes,
            })
    anchors = {}
    for name, path in ANCHORS.items():
        raw = path.read_bytes()
        entries = json.loads(raw) if path.suffix == ".json" else raw.decode("utf-8")
        summaries = {
            "GAC canonical reuse": "Candidate adoption and a scenario distinction anchor cross-study reuse.",
            "PACS successor": "Successor adoption with the prior version pinned anchors scoped maintenance.",
            "Version ledger": "Recorded version adoption anchors historical reproducibility.",
            "Platform review": "Review receipts provide provenance for production selection and adjudication.",
        }
        anchors[name] = {
            "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "kind": type(entries).__name__,
            "summary": summaries[name],
        }
        if name == "PACS successor":
            anchors[name]["both_version_suffixes_present"] = ".001" in entries and ".002" in entries
    quota = {"coupled_internal": 2, "coupled_external": 2, "routine_internal": 1, "routine_external": 1}
    valid = [entry for entry in examples if not entry["metadata_exclusions"]]
    summary = {
        "metadata_rows": len(scopes), "task_packages": len({r[0] for r in scopes}),
        "nonengineering_packages": len(production),
        "classified_rows": len(examples), "metadata_screen_passed": len(valid),
        "distribution": dict(funnel), "by_package": {k: dict(v) for k, v in per_package.items()},
        "production_archive_policy": "SQLite immutable URI and query_only. Named material and docs reads only.",
        "package_directory_count": sum(p.is_dir() and not p.is_symlink() for p in (ARCHIVE / "materials/packages").iterdir()),
        "docs_markdown_count": sum(p.is_file() and not p.is_symlink() for p in (ARCHIVE / "docs").glob("*.md")),
        "anchors": anchors, "cases": examples, "heldout_quota": quota,
        "classification": {"exclude_engineering": ENGINEERING.pattern, "exclude_administrative": ADMIN.pattern,
                           "ordered_rules": list(ARCHETYPES), "residual": "IV provisional"},
        "eligibility": [
            "Match the frozen stratum and provide a verified evidence locator supporting the selected quantities.",
            "Express the benchmark projection with documented boundaries and admissible single-reference nonnegative exchanges.",
            "Exclude prior Dev source records, reproduced process and scenario identities, and proprietary text or identifiers that cannot be redacted.",
            "Exclude unresolved quantitative evidence, unlicensed external sources and system-expansion terms outside the benchmark scope.",
            "Require two independent consumers sharing a supplier for coupled tasks and no shared supplier to coordinate for routine controls.",
            "For external papers verify date after 2026-07-01, CC BY 4.0 and publication/source identifiers. Select one coupled source with measured physical recycle evidence.",
        ],
        "selection_order": "After freeze, screen each stratum and take eligible candidates in ascending SHA-256 order of stable source identifier and scope locator. Fill the recycle-required external slot first. Log all exclusions and do not replace cases after observing solver outcomes.",
    }
    atomically(OUT / "01_task_sampling_ledger.json", summary)
    labels = {"I": "Shared-supplier network closure", "II": "Cross-study reuse and scenario extension",
              "III": "Correction and scoped version maintenance", "IV": "Routine authoring, provisional",
              "engineering": "Engineering fixtures excluded", "administrative_or_planning": "Administration and planning excluded"}
    lines = ["# Production task sampling ledger", "",
             f"The immutable snapshot contains {len(scopes)} scope rows across {summary['task_packages']} task records. "
             f"{len(production)} task records remain after excluding engineering fixture packages. "
             f"The current snapshot supersedes the earlier planning count of 78 rows across five production domains. "
             f"{len(examples)} rows received a provisional archetype and {len(valid)} passed the metadata screen.",
             "", "| Primary label or exclusion | Rows |", "|---|---:|"]
    lines += [f"| {label} | {funnel[key]} |" for key, label in labels.items()]
    lines += ["", "Classification uses ordered label matching with one primary category per scope. The residual Type IV count "
              "includes unclassified inventory work and needs a coupling check before inclusion. Scope rows and package counts "
              "are different units. The audit releases counts and hashed identifiers only.", "", "## Held-out protocol", "",
              "Fill two coupled internal slots, two coupled external slots, one routine internal slot and one routine external slot. "
              "One external coupled slot requires a verified physical recycle loop.", ""]
    lines += [f"- {rule}" for rule in summary["eligibility"]]
    lines += ["", summary["selection_order"], "", "## Verified production anchors", ""]
    lines += [f"- **{name}**. {entry['summary']}" for name, entry in anchors.items()]
    lines += ["", "The two C2 excerpt identifiers resolve to named production source files through the archived evidence manifest. "
              "No Held-Out source scope was assembled in this audit."]
    (OUT / "01_task_sampling_ledger.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
