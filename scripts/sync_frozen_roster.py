#!/usr/bin/env python3
"""Auto-generate and verify docs/active_benchmark_roster.json from real Set A / Set B episode files on disk."""

from __future__ import annotations

import argparse
import difflib
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.schemas import canonical_json_bytes, sha256_file, validate_episode_spec

ROSTER_PATH = REPO_ROOT / "docs" / "active_benchmark_roster.json"
READINESS_INVENTORY_PATH = REPO_ROOT / "datasets" / "inventory" / "SET_B_V3_READINESS_INVENTORY.json"
FROZEN_STATUS = "set_b_real_inventory_frozen_9ep_16st"
ABSTAINED_G4_STATUSES = frozenset({"abstained_unidentifiable", "abstained"})


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize_task_genre(raw_genre: str | None, fallback: str) -> str:
    if not raw_genre:
        return fallback
    g = raw_genre.strip()
    if g in {"Natural_Production", "Historical_Reconstruction", "Controlled_Diagnostic"}:
        return g
    low = g.lower()
    if "diagnostic" in low or "governance" in low or "evidence_density" in low:
        return "Controlled_Diagnostic"
    if "bucket_a" in low or "historical" in low or "review" in low:
        return "Historical_Reconstruction"
    return "Natural_Production"


def _count_catalog_docs(ep_dir: Path) -> int:
    cat_path = ep_dir / "corpus" / "catalog.json"
    if not cat_path.is_file():
        return 0
    cat = _load_json(cat_path)
    if isinstance(cat, dict):
        docs = cat.get("documents")
        if docs is None:
            docs = cat.get("docs")
        return len(docs) if isinstance(docs, list) else 0
    if isinstance(cat, list):
        return len(cat)
    return 0


def _count_stage_local_docs(ep_dir: Path, stage_ids: list[str]) -> int:
    unique_ids: set[str] = set()
    for sid in stage_ids:
        vis_path = ep_dir / "stages" / sid / "visible_corpus_docs.json"
        if not vis_path.is_file():
            continue
        vis = _load_json(vis_path)
        for doc_id in vis.get("stage_local_corpus_doc_ids") or ():
            if str(doc_id).strip():
                unique_ids.add(str(doc_id).strip())
    return len(unique_ids)


def _discover_episode_dirs(split_dir: Path) -> list[Path]:
    if not split_dir.is_dir():
        return []
    return sorted(
        p
        for p in split_dir.iterdir()
        if p.is_dir() and p.name != "scripts" and not p.name.startswith(".") and not p.name.startswith("_")
    )


def _inspect_episode_from_disk(
    ep_dir: Path,
    *,
    prior_meta: dict[str, Any],
    inventory_entry: dict[str, Any] | None,
) -> dict[str, Any]:
    eid = ep_dir.name
    manifest_path = ep_dir / "manifest.json"
    manifest = _load_json(manifest_path) if manifest_path.is_file() else {}
    ref_path = ep_dir / "private_eval" / "g1_g4_reference.json"
    d0_path = ep_dir / "d0_rollback_spec.json"
    if not ref_path.is_file():
        raise FileNotFoundError(f"{eid}: missing {ref_path}")
    if not d0_path.is_file():
        raise FileNotFoundError(f"{eid}: missing {d0_path}")

    ref = _load_json(ref_path)
    stages_dir = ep_dir / "stages"
    stage_ids = sorted(p.name for p in stages_dir.iterdir() if p.is_dir() and p.name.startswith("stage_"))
    if not stage_ids:
        raise ValueError(f"{eid}: no stage_* directories found under {stages_dir}")

    goals: dict[str, dict[str, Any]] = {}
    stage_modes: list[str] = []
    lci_links: list[str] = []
    file_hashes: dict[str, str] = {
        "d0_rollback_spec.json": sha256_file(d0_path),
        "private_eval/g1_g4_reference.json": sha256_file(ref_path),
    }
    if manifest_path.is_file():
        file_hashes["manifest.json"] = sha256_file(manifest_path)
    set_a_ep_manifest = ep_dir / "set_a_manifest.json"
    if set_a_ep_manifest.is_file():
        file_hashes["set_a_manifest.json"] = sha256_file(set_a_ep_manifest)

    for sid in stage_ids:
        goal_path = stages_dir / sid / "public_goal.json"
        if not goal_path.is_file():
            raise FileNotFoundError(f"{eid}/{sid}: missing {goal_path}")
        goal_doc = _load_json(goal_path)
        goals[sid] = goal_doc
        stage_modes.append(str(goal_doc.get("mode") or ""))
        lci_links.append(str(goal_doc.get("lci_link") or ""))
        file_hashes[f"stages/{sid}/public_goal.json"] = sha256_file(goal_path)

    # Cross-check target integrity against public_goal.json and G4 assertions.
    validate_episode_spec(ref, goals)

    targets: dict[str, Any] = ref.get("targets") or {}
    targets_total = len(targets)
    buildable_or_repair = 0
    unidentifiable = 0
    primary_requirements = 0
    primary_buildable_or_repair = 0
    primary_unidentifiable = 0
    diagnostic_checkpoints = 0

    for tid, t in targets.items():
        ident = t.get("identifiable")
        role = t.get("evaluation_role")
        g4 = t.get("G4") or {}
        g4_status = str(g4.get("expected_status") or "")
        if type(ident) is not bool:
            raise ValueError(f"{eid}/{tid}: identifiable must be a bool, got {ident!r}")
        if not ident and g4_status not in ABSTAINED_G4_STATUSES:
            raise ValueError(
                f"{eid}/{tid}: identifiable=false conflicts with G4.expected_status={g4_status!r}"
            )
        if ident and g4_status in ABSTAINED_G4_STATUSES:
            raise ValueError(
                f"{eid}/{tid}: identifiable=true conflicts with G4.expected_status={g4_status!r}"
            )
        if ident:
            buildable_or_repair += 1
        else:
            unidentifiable += 1
        if role == "primary_requirement":
            primary_requirements += 1
            if ident:
                primary_buildable_or_repair += 1
            else:
                primary_unidentifiable += 1
        elif role == "diagnostic_checkpoint":
            diagnostic_checkpoints += 1
        else:
            raise ValueError(f"{eid}/{tid}: unexpected evaluation_role={role!r}")

    if manifest:
        if int(manifest.get("total_targets", targets_total)) != targets_total:
            raise ValueError(
                f"{eid}: manifest total_targets={manifest.get('total_targets')} != ref={targets_total}"
            )
        if int(manifest.get("buildable_or_repair_targets", buildable_or_repair)) != buildable_or_repair:
            raise ValueError(
                f"{eid}: manifest buildable_or_repair_targets={manifest.get('buildable_or_repair_targets')} != ref={buildable_or_repair}"
            )
        if int(manifest.get("unidentifiable_targets", unidentifiable)) != unidentifiable:
            raise ValueError(
                f"{eid}: manifest unidentifiable_targets={manifest.get('unidentifiable_targets')} != ref={unidentifiable}"
            )
        if int(manifest.get("stages_count", len(stage_ids))) != len(stage_ids):
            raise ValueError(
                f"{eid}: manifest stages_count={manifest.get('stages_count')} != disk={len(stage_ids)}"
            )

    docs_dir = ep_dir / "corpus" / "docs"
    local_corpus_md_docs = len(list(docs_dir.glob("*.md"))) if docs_dir.is_dir() else 0
    local_corpus_catalog_docs = _count_catalog_docs(ep_dir)
    stage_local_corpus_docs = _count_stage_local_docs(ep_dir, stage_ids)

    cluster_id = str(
        manifest.get("cluster_id")
        or prior_meta.get("cluster_id")
        or f"CLUSTER-{eid}"
    )
    task_genre = _normalize_task_genre(
        manifest.get("task_genre") or prior_meta.get("task_genre"),
        fallback=str(prior_meta.get("task_genre") or "Natural_Production"),
    )
    snapshot_mode = str(
        manifest.get("snapshot_mode")
        or prior_meta.get("snapshot_mode")
        or (inventory_entry or {}).get("d_full_20261130_state", {}).get("snapshot_mode")
        or "true_pre_task"
    )
    anti_false_refusal = 1 if (unidentifiable > 0 and buildable_or_repair > 0) else 0

    entry: dict[str, Any] = {
        "episode_id": eid,
        "cluster_id": cluster_id,
        "task_genre": task_genre,
        "stages": stage_modes,
        "stage_ids": stage_ids,
        "lci_links": lci_links,
        "K_i": len(stage_ids),
        "targets_total": targets_total,
        "buildable_or_repair": buildable_or_repair,
        "unidentifiable": unidentifiable,
        "primary_requirements": primary_requirements,
        "primary_buildable_or_repair": primary_buildable_or_repair,
        "primary_unidentifiable": primary_unidentifiable,
        "diagnostic_checkpoints": diagnostic_checkpoints,
        "anti_false_refusal_controls": anti_false_refusal,
        "snapshot_mode": snapshot_mode,
        "local_corpus_catalog_docs": local_corpus_catalog_docs,
        "local_corpus_md_docs": local_corpus_md_docs,
        "stage_local_corpus_docs": stage_local_corpus_docs,
        "file_hashes": dict(sorted(file_hashes.items())),
        "notes": str(prior_meta.get("notes") or manifest.get("task_genre") or ""),
    }
    if manifest.get("pkg_id"):
        entry["pkg_id"] = str(manifest["pkg_id"])
    if manifest.get("task_genre") and manifest.get("task_genre") != task_genre:
        entry["manifest_task_genre"] = str(manifest["task_genre"])
    return entry


def _summarize_split(episodes: list[dict[str, Any]], *, is_set_b: bool) -> dict[str, Any]:
    clusters = {ep["cluster_id"] for ep in episodes}
    summary: dict[str, Any] = {
        "episodes": len(episodes),
        "clusters": len(clusters),
        "multi_stage_episodes": sum(1 for ep in episodes if ep["K_i"] > 1),
        "stages": sum(ep["K_i"] for ep in episodes),
        "targets_total": sum(ep["targets_total"] for ep in episodes),
        "buildable_or_repair": sum(ep["buildable_or_repair"] for ep in episodes),
        "unidentifiable": sum(ep["unidentifiable"] for ep in episodes),
        "primary_requirements": sum(ep["primary_requirements"] for ep in episodes),
        "primary_buildable_or_repair": sum(ep["primary_buildable_or_repair"] for ep in episodes),
        "primary_unidentifiable": sum(ep["primary_unidentifiable"] for ep in episodes),
        "diagnostic_checkpoints": sum(ep["diagnostic_checkpoints"] for ep in episodes),
        "anti_false_refusal_controls": sum(ep["anti_false_refusal_controls"] for ep in episodes),
    }
    if is_set_b:
        strict_eps = [ep for ep in episodes if ep.get("strict_double_clean")]
        supp_eps = [ep for ep in episodes if not ep.get("strict_double_clean")]
        summary.update(
            {
                "strict_double_clean_clusters": len({ep["cluster_id"] for ep in strict_eps}),
                "complementary_zero_case_leakage_clusters": len({ep["cluster_id"] for ep in supp_eps}),
                "strict_clean_subset_episodes": len(strict_eps),
                "supplemental_subset_episodes": len(supp_eps),
                "two_stage_episodes": sum(1 for ep in episodes if ep["K_i"] == 2),
                "three_stage_cross_maintenance_episodes": sum(
                    1 for ep in episodes if ep["K_i"] >= 3 and ep.get("cross_stage_maintenance")
                ),
                "standalone_m1_episodes": sum(
                    1 for ep in episodes if ep["K_i"] == 1 and ep["lci_links"] == ["maintenance_audit_evolution"]
                ),
                "standalone_diagnostic_episodes": sum(
                    1
                    for ep in episodes
                    if ep["K_i"] == 1 and ep["task_genre"] == "Controlled_Diagnostic"
                ),
                "rq3_post_stage1_transitions": sum(max(0, ep["K_i"] - 1) for ep in episodes),
            }
        )
    return summary


def build_frozen_roster(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    roster_path = repo_root / "docs" / "active_benchmark_roster.json"
    inv_path = repo_root / "datasets" / "inventory" / "SET_B_V3_READINESS_INVENTORY.json"
    if not roster_path.is_file():
        raise FileNotFoundError(f"Missing baseline roster at {roster_path}")
    if not inv_path.is_file():
        raise FileNotFoundError(f"Missing Set B readiness inventory at {inv_path}")

    existing_roster = _load_json(roster_path)
    environment_base = existing_roster.get("environment_base")
    if not isinstance(environment_base, dict) or not environment_base:
        raise ValueError("Existing docs/active_benchmark_roster.json must contain environment_base")

    existing_a = {
        str(ep["episode_id"]): ep
        for ep in (existing_roster.get("set_a_dev_calibration") or {}).get("episodes", [])
    }
    existing_b = {
        str(ep["episode_id"]): ep
        for ep in (existing_roster.get("set_b_main_test") or {}).get("episodes", [])
    }
    for cand in existing_roster.get("excluded_unready_candidates") or []:
        if isinstance(cand, dict) and cand.get("episode_id"):
            existing_b.setdefault(str(cand["episode_id"]), cand)

    inv_doc = _load_json(inv_path)
    inv_by_ep = {
        str(item["episode_id"]): item
        for item in inv_doc.get("pending_11_set_b_scenarios", [])
        if isinstance(item, dict) and item.get("episode_id")
    }

    set_a_dirs = _discover_episode_dirs(repo_root / "datasets" / "set_a")
    set_a_episodes = [
        _inspect_episode_from_disk(
            ep_dir,
            prior_meta=existing_a.get(ep_dir.name, {}),
            inventory_entry=None,
        )
        for ep_dir in set_a_dirs
    ]
    set_a_summary = _summarize_split(set_a_episodes, is_set_b=False)

    set_b_dirs = _discover_episode_dirs(repo_root / "datasets" / "set_b")
    set_b_raw: list[dict[str, Any]] = []
    materialized_set_b_ids: set[str] = set()
    for ep_dir in set_b_dirs:
        eid = ep_dir.name
        materialized_set_b_ids.add(eid)
        prior = existing_b.get(eid, {})
        inv_entry = inv_by_ep.get(eid)
        ep_entry = _inspect_episode_from_disk(
            ep_dir,
            prior_meta=prior,
            inventory_entry=inv_entry,
        )
        manifest = _load_json(ep_dir / "manifest.json") if (ep_dir / "manifest.json").is_file() else {}
        if inv_entry is not None and "strict_double_clean" in inv_entry:
            strict_clean = bool(inv_entry["strict_double_clean"])
        elif "strict_double_clean" in prior:
            strict_clean = bool(prior["strict_double_clean"])
        else:
            strict_clean = bool(manifest.get("strict_double_clean", False))

        cross_maint = bool(
            prior.get("cross_stage_maintenance")
            if "cross_stage_maintenance" in prior
            else (
                ep_entry["K_i"] >= 2
                and any(link == "maintenance_audit_evolution" for link in ep_entry["lci_links"])
            )
        )
        ep_entry["strict_double_clean"] = strict_clean
        ep_entry["subset"] = "strict_clean_subset" if strict_clean else "supplemental_subset"
        ep_entry["post_freeze_eval_eligible"] = strict_clean
        ep_entry["cross_stage_maintenance"] = cross_maint
        if prior.get("replaces_episode"):
            ep_entry["replaces_episode"] = prior["replaces_episode"]
        if prior.get("swap_reason"):
            ep_entry["swap_reason"] = prior["swap_reason"]
        set_b_raw.append(ep_entry)

    # Order Set B episodes cleanly: strict_clean_subset first (sorted), then supplemental_subset (sorted).
    set_b_episodes = sorted(
        set_b_raw,
        key=lambda e: (0 if e["strict_double_clean"] else 1, e["episode_id"]),
    )
    strict_clean_ids = [e["episode_id"] for e in set_b_episodes if e["strict_double_clean"]]
    supplemental_ids = [e["episode_id"] for e in set_b_episodes if not e["strict_double_clean"]]
    set_b_summary = _summarize_split(set_b_episodes, is_set_b=True)

    # Unmaterialized candidates: strictly excluded from set_b_main_test.episodes and summary.
    blocked_ids = list(
        (inv_doc.get("materialization_status") or {}).get("blocked_group3_episodes")
        or ["EP-14", "EP-17", "PKG-STEEL-METALLURGY"]
    )
    excluded_unready: list[dict[str, Any]] = []
    for cand_id in sorted(set(blocked_ids) - materialized_set_b_ids):
        inv_entry = inv_by_ep.get(cand_id, {})
        prior = existing_b.get(cand_id, {})
        excluded_unready.append(
            {
                "episode_id": cand_id,
                "cluster_id": str(inv_entry.get("cluster_id") or prior.get("cluster_id") or ""),
                "pkg_id": str(inv_entry.get("pkg_id") or ""),
                "readiness_group": str(inv_entry.get("readiness_group") or "Group 3"),
                "materialization_status": str(inv_entry.get("materialization_status") or "blocked_group3"),
                "reason": str(inv_entry.get("readiness_reason") or "Not materialized on disk under datasets/set_b/."),
            }
        )

    combined_clusters = {ep["cluster_id"] for ep in [*set_a_episodes, *set_b_episodes]}
    combined_summary = {
        "episodes": set_a_summary["episodes"] + set_b_summary["episodes"],
        "clusters": len(combined_clusters),
        "stages": set_a_summary["stages"] + set_b_summary["stages"],
        "targets_total": set_a_summary["targets_total"] + set_b_summary["targets_total"],
        "buildable_or_repair": set_a_summary["buildable_or_repair"] + set_b_summary["buildable_or_repair"],
        "unidentifiable": set_a_summary["unidentifiable"] + set_b_summary["unidentifiable"],
        "primary_requirements": set_a_summary["primary_requirements"] + set_b_summary["primary_requirements"],
        "primary_buildable_or_repair": (
            set_a_summary["primary_buildable_or_repair"] + set_b_summary["primary_buildable_or_repair"]
        ),
        "primary_unidentifiable": set_a_summary["primary_unidentifiable"] + set_b_summary["primary_unidentifiable"],
        "diagnostic_checkpoints": set_a_summary["diagnostic_checkpoints"] + set_b_summary["diagnostic_checkpoints"],
    }

    return {
        "schema": str(existing_roster.get("schema") or "icml-lca-active-benchmark-roster.v2"),
        "frozen_status": FROZEN_STATUS,
        "environment_base": environment_base,
        "set_a_dev_calibration": {
            "purpose": str((existing_roster.get("set_a_dev_calibration") or {}).get("purpose") or ""),
            "episodes": set_a_episodes,
            "summary": set_a_summary,
        },
        "set_b_main_test": {
            "purpose": (
                "Primary evaluation split with zero cluster overlap against Set A; auto-synced from the "
                "9 materialized Set B episodes (16 stages, 55 targets) partitioned into 6 strict_clean_subset "
                "and 3 supplemental_subset episodes (3 unmaterialized candidates quarantined in excluded_unready_candidates)."
            ),
            "episodes": set_b_episodes,
            "strict_clean_subset": strict_clean_ids,
            "supplemental_subset": supplemental_ids,
            "strict_clean_subset_summary": _summarize_split(
                [e for e in set_b_episodes if e["strict_double_clean"]],
                is_set_b=True,
            ),
            "supplemental_subset_summary": _summarize_split(
                [e for e in set_b_episodes if not e["strict_double_clean"]],
                is_set_b=True,
            ),
            "summary": set_b_summary,
        },
        "excluded_unready_candidates": excluded_unready,
        "combined_summary": combined_summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync or check docs/active_benchmark_roster.json against disk.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true", help="Regenerate docs/active_benchmark_roster.json deterministically.")
    group.add_argument("--check", action="store_true", help="Verify docs/active_benchmark_roster.json matches disk.")
    args = parser.parse_args(argv)

    computed = build_frozen_roster(REPO_ROOT)
    computed_bytes = canonical_json_bytes(computed)

    if args.write:
        ROSTER_PATH.write_bytes(computed_bytes)
        print(
            f"Wrote {ROSTER_PATH}: Set A={computed['set_a_dev_calibration']['summary']['episodes']}ep/"
            f"{computed['set_a_dev_calibration']['summary']['stages']}st/"
            f"{computed['set_a_dev_calibration']['summary']['targets_total']}t, "
            f"Set B={computed['set_b_main_test']['summary']['episodes']}ep/"
            f"{computed['set_b_main_test']['summary']['stages']}st/"
            f"{computed['set_b_main_test']['summary']['targets_total']}t "
            f"(strict={len(computed['set_b_main_test']['strict_clean_subset'])}, "
            f"supp={len(computed['set_b_main_test']['supplemental_subset'])}, "
            f"excluded={len(computed['excluded_unready_candidates'])})"
        )
        return 0

    if not ROSTER_PATH.is_file():
        print(f"ERROR: {ROSTER_PATH} does not exist.", file=sys.stderr)
        return 1

    existing_bytes = ROSTER_PATH.read_bytes()
    if existing_bytes == computed_bytes:
        print(f"OK: {ROSTER_PATH} matches disk byte-for-byte ({FROZEN_STATUS}).")
        return 0

    existing_text = existing_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
    computed_text = computed_bytes.decode("utf-8").splitlines(keepends=True)
    diff = "".join(
        difflib.unified_diff(
            existing_text,
            computed_text,
            fromfile="docs/active_benchmark_roster.json (on disk)",
            tofile="docs/active_benchmark_roster.json (computed)",
        )
    )
    print(diff or "ERROR: Roster mismatch detected.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
