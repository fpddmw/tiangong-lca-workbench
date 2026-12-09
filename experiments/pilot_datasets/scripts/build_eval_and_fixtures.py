#!/usr/bin/env python3
"""Build Set-A manifest, non-spoiler public_task/ & stages/ goals, SOURCE_TABLE_AUDIT.md,
g1_g4_reference.json, and 24 six-state fixtures for EP-02, EP-10, EP-22, and EP-27 (19 locked targets).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_DIR = Path(__file__).resolve().parent

for _p in (str(REPO_ROOT / "experiments"), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lci_bench.schemas import atomic_write_json, validate_episode_spec
from episode_specs_ep02_ep10 import build_ep02_bundle, build_ep10_bundle
from episode_specs_ep22_ep27 import build_ep22_bundle, build_ep27_bundle

PILOT_ROOT = REPO_ROOT / "experiments/pilot_datasets"


def write_episode_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    ep_id = bundle["episode_id"]
    ep_dir = PILOT_ROOT / ep_id

    goals = {p.parent.name: json.loads(p.read_text()) for p in sorted(ep_dir.glob("stages/*/public_goal.json"))}
    validate_episode_spec(bundle["g1_g4"], goals)

    # 2. Per-episode set_a_manifest.json
    targets_summary = bundle["targets_summary"]
    buildable = sum(1 for t in targets_summary if t["status_expectation"] != "abstained_unidentifiable")
    unid = sum(1 for t in targets_summary if t["status_expectation"] == "abstained_unidentifiable")
    ep_manifest = {
        "schema": "lci-bench.set-a-episode-manifest.v1",
        "episode_id": ep_id,
        "stages_count": len(goals),
        "total_targets": len(targets_summary),
        "buildable_or_repair_targets": buildable,
        "unidentifiable_targets": unid,
        "primary_requirements": sum(t["evaluation_role"] == "primary_requirement" for t in targets_summary),
        "diagnostic_checkpoints": sum(t["evaluation_role"] == "diagnostic_checkpoint" for t in targets_summary),
        "targets": targets_summary,
    }
    atomic_write_json(ep_dir / "set_a_manifest.json", ep_manifest)

    # 3. Private eval SOURCE_TABLE_AUDIT.md + g1_g4_reference.json
    priv_dir = ep_dir / "private_eval"
    priv_dir.mkdir(parents=True, exist_ok=True)
    (priv_dir / "SOURCE_TABLE_AUDIT.md").write_text(bundle["audit_md"].strip() + "\n", encoding="utf-8")
    atomic_write_json(priv_dir / "g1_g4_reference.json", bundle["g1_g4"])

    # 4. Six-state fixtures
    fix_dir = priv_dir / "six_state_fixtures"
    fix_dir.mkdir(parents=True, exist_ok=True)
    for fname, fix_doc in bundle["fixtures"].items():
        atomic_write_json(fix_dir / fname, fix_doc)

    return ep_manifest


def main() -> None:
    bundles = [
        build_ep02_bundle(),
        build_ep10_bundle(),
        build_ep22_bundle(),
        build_ep27_bundle(),
    ]
    episode_manifests = [write_episode_bundle(b) for b in bundles]

    total_targets = sum(m["total_targets"] for m in episode_manifests)
    total_buildable = sum(m["buildable_or_repair_targets"] for m in episode_manifests)
    total_unid = sum(m["unidentifiable_targets"] for m in episode_manifests)
    assert total_targets == 19, f"Expected 19 Set-A targets, got {total_targets}"
    assert total_buildable == 16 and total_unid == 3

    set_a_manifest = {
        "schema": "lci-bench.set-a-manifest.v1",
        "track": "Set-A-Core-Pilots",
        "total_episodes": len(episode_manifests),
        "total_stages": sum(m["stages_count"] for m in episode_manifests),
        "total_targets": total_targets,
        "primary_requirements": sum(m["primary_requirements"] for m in episode_manifests),
        "diagnostic_checkpoints": sum(m["diagnostic_checkpoints"] for m in episode_manifests),
        "buildable_or_repair_targets": total_buildable,
        "unidentifiable_targets": total_unid,
        "base_snapshot_id": "matrix-audit-20261129-frozen",
        "base_unique_processes": 5881,
        "base_process_versions": 8451,
        "base_flows": 6956,
        "base_lifecycle_models": 96,
        "episodes": episode_manifests,
    }
    atomic_write_json(PILOT_ROOT / "set_a_manifest.json", set_a_manifest)
    print(f"Built Set-A eval & 24 fixtures: {len(episode_manifests)} episodes, {set_a_manifest['total_stages']} stages, {total_targets} targets ({total_buildable} buildable + {total_unid} unidentifiable).")


if __name__ == "__main__":
    main()
