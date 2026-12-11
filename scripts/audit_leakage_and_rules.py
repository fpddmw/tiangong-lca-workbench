#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lci_bench.workspace_assets import DOMAIN, INDEX_NAME, files, mounted_bytes, verify_assets
from scripts.preflight_workspace import audit_assets
from lci_bench.checks.flow_registry import protected_families


def audit() -> dict:
    verify_assets()
    visible = [(name, mounted_bytes(source, name)) for source, name in files()]
    episodes = {}
    for split in ("set_a", "set_b"):
        for reference in sorted((REPO_ROOT / "datasets" / split).glob("*/private_eval/g1_g4_reference.json")):
            episodes[f"{split}/{reference.parents[1].name}"] = audit_assets(visible, reference)
    protected = protected_families(REPO_ROOT, DOMAIN / "guardrails" / INDEX_NAME)
    return {"ok": bool(protected) and not any(any(report.values()) for report in episodes.values()),
            "episodes": episodes, "protected_families": len(protected), "index_mounted": False}


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    report = audit()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
