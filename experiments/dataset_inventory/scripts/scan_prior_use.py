#!/usr/bin/env python3
"""Deterministic read-only scanner for prior_method_or_rule_use across tiangong-lca-workbench-icml.

Scans:
  - experiments/icml2027_v3/
  - .control/ (excluding *.local.json)
  - docs/
  - roles/
  - workflows/ (if present)
  - .agents/skills/
  - bin/ (for deterministic gate overlap)

Extracts PDF filenames/stems, DOIs, URLs, demand IDs, package IDs, and Process/Flow/Model UUIDs
with exact repo-relative file paths into experiments/dataset_inventory/_cache/prior_use_index.json.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
OUT_PATH = REPO_ROOT / "experiments/dataset_inventory/_cache/prior_use_index.json"

SCAN_ROOTS = [
    "experiments/icml2027_v3",
    ".control",
    "docs",
    "roles",
    "workflows",
    ".agents/skills",
    "bin",
]

SKIP_DIRS = {"__pycache__", ".git", ".venv", ".secrets", "node_modules"}
TEXT_EXTS = {".py", ".json", ".md", ".yaml", ".yml", ".txt", ".csv", ".html"}

PDF_NAME_RE = re.compile(r"[A-Za-z0-9_.-]+\.pdf\b", re.I)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
DEMAND_RE = re.compile(r"\b(?:P2-W\d+-\d+|FZ-W\d+-[A-Z0-9-]+|ELEC-2023-[A-Z0-9-]+|WASTE-BRIDGE-[A-Z0-9-]+)\b")
PKG_RE = re.compile(r"\bPKG-[A-Z0-9-]+\b")
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"']+")


def main() -> None:
    pdf_refs: dict[str, set[str]] = defaultdict(set)
    doi_refs: dict[str, set[str]] = defaultdict(set)
    demand_refs: dict[str, set[str]] = defaultdict(set)
    pkg_refs: dict[str, set[str]] = defaultdict(set)
    uuid_refs: dict[str, set[str]] = defaultdict(set)

    files_scanned = 0
    for rel_root in SCAN_ROOTS:
        root_dir = REPO_ROOT / rel_root
        if not root_dir.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".local.json") or fn == ".env" or fn.startswith(".env."):
                    continue
                fp = Path(dirpath) / fn
                if fp.suffix.lower() not in TEXT_EXTS:
                    continue
                try:
                    if fp.stat().st_size > 2_000_000:
                        continue
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                files_scanned += 1
                rp = "tiangong-lca-workbench-icml/" + fp.relative_to(REPO_ROOT).as_posix()

                for m in PDF_NAME_RE.findall(txt):
                    if m.lower() not in ("source.pdf", "article.pdf", "document.pdf", "file.pdf"):
                        pdf_refs[m.lower()].add(rp)
                for m in DOI_RE.findall(txt):
                    doi = m.rstrip(".,;:)\"'").lower()
                    if not doi.startswith("10.1234/"):
                        doi_refs[doi].add(rp)
                for m in DEMAND_RE.findall(txt):
                    demand_refs[m].add(rp)
                for m in PKG_RE.findall(txt):
                    pkg_refs[m].add(rp)
                # Skip scanning the 94k-row ef31 protection index for UUIDs
                if "ef31-effective-protected" not in fn:
                    for m in UUID_RE.findall(txt):
                        ml = m.lower()
                        if ml not in ("00000000-0000-0000-0000-000000000000", "11111111-1111-1111-1111-111111111111"):
                            uuid_refs[ml].add(rp)

    # Parse .control/flow-guardrails.json explicitly
    guardrails_p = REPO_ROOT / ".control/flow-guardrails.json"
    guardrails = json.loads(guardrails_p.read_text(encoding="utf-8")) if guardrails_p.is_file() else {}

    out: dict[str, Any] = {
        "files_scanned": files_scanned,
        "pdf_refs": {k: sorted(v) for k, v in sorted(pdf_refs.items())},
        "doi_refs": {k: sorted(v) for k, v in sorted(doi_refs.items())},
        "demand_refs": {k: sorted(v) for k, v in sorted(demand_refs.items())},
        "pkg_refs": {k: sorted(v) for k, v in sorted(pkg_refs.items())},
        "uuid_refs": {k: sorted(v) for k, v in sorted(uuid_refs.items())},
        "guardrails": {
            "banned_generic_waste_uuids": guardrails.get("banned_generic_waste_uuids", []),
            "forbidden_held_m3_flows": guardrails.get("forbidden_held_m3_flows", []),
            "poisoned_providers": guardrails.get("poisoned_providers", []),
        },
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "files_scanned": files_scanned,
        "pdf_refs": len(pdf_refs),
        "doi_refs": len(doi_refs),
        "demand_refs": len(demand_refs),
        "pkg_refs": len(pkg_refs),
        "uuid_refs": len(uuid_refs),
    }, indent=2))


if __name__ == "__main__":
    main()
