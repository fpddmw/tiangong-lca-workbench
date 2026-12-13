#!/usr/bin/env python3
"""Prepare & validate frozen Arm C verified reference states and paired D+/D- defect injections."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.causal_arms import build_paired_defect_injection, promote_arm_c_reference_state  # noqa: E402
from lci_bench.schemas import parse_entity_key_str  # noqa: E402
from lci_bench.store import TidasStore  # noqa: E402

DEFAULT_SPECS_PATH = REPO_ROOT / "datasets" / "inventory" / "causal_injection_specs.json"


def validate_specs(specs_path: Path = DEFAULT_SPECS_PATH, *, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Validate all declared Arm C transition slots and D+/D- injection specs against disk."""
    doc = json.loads(Path(specs_path).read_text(encoding="utf-8"))
    base_db = Path(repo_root) / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
    base_store = TidasStore(base_db) if base_db.is_dir() else None

    arm_c_slots = list(doc.get("arm_c_transition_slots") or ())
    injections = list(doc.get("paired_defect_injections") or ())
    issues: list[str] = []

    for slot in arm_c_slots:
        ep_dir = Path(repo_root) / "datasets" / slot["split"] / slot["episode_id"]
        if not ep_dir.is_dir():
            issues.append(f"Missing episode dir for Arm C slot: {slot}")
            continue
        for st_key in ("prior_stage_id", "next_stage_id"):
            if not (ep_dir / "stages" / slot[st_key] / "public_goal.json").is_file():
                issues.append(f"Missing stage {slot[st_key]} in {ep_dir}")
        for rel in slot.get("overlay_files") or ():
            if not (Path(repo_root) / rel).is_file():
                issues.append(f"Missing overlay file: {rel}")
        for ek in slot.get("overlay_keys_from_base") or ():
            if base_store is not None:
                kind, uid, ver = parse_entity_key_str(ek)
                if base_store.get(kind, uid, ver) is None:
                    issues.append(f"Missing base entity for Arm C slot {slot['slot_id']}: {ek}")

    for inj in injections:
        ep_dir = Path(repo_root) / "datasets" / inj["split"] / inj["episode_id"]
        if not ep_dir.is_dir():
            issues.append(f"Missing episode dir for D+/D- spec {inj['injection_id']}")
        for rel in inj.get("arm_c_seed_overlay_files") or ():
            if not (Path(repo_root) / rel).is_file():
                issues.append(f"Missing seed overlay file {rel} for {inj['injection_id']}")
        for ek in inj.get("arm_c_seed_base_keys") or ():
            if base_store is not None:
                kind, uid, ver = parse_entity_key_str(ek)
                if base_store.get(kind, uid, ver) is None:
                    issues.append(f"Missing base key {ek} for {inj['injection_id']}")

    return {
        "ok": len(issues) == 0,
        "specs_path": str(specs_path),
        "arm_c_transition_slots": len(arm_c_slots),
        "paired_defect_injections": len(injections),
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-specs", help="Validate causal_injection_specs.json against disk assets.")
    p_val.add_argument("--specs", type=Path, default=DEFAULT_SPECS_PATH)

    p_prom = sub.add_parser("promote-arm-c", help="Promote a verified Stage t-1 state or overlay to Arm C DB.")
    p_prom.add_argument("--split", required=True, choices=["set_a", "set_b"])
    p_prom.add_argument("--episode-id", required=True)
    p_prom.add_argument("--stage-id", required=True)
    p_prom.add_argument("--out-dir", type=Path, required=True)
    p_prom.add_argument("--source-stage-dir", type=Path, default=None)
    p_prom.add_argument("--overlay-file", type=Path, action="append", default=[])
    p_prom.add_argument("--overlay-base-key", action="append", default=[])
    p_prom.add_argument("--skip-source-eval-check", action="store_true")

    p_inj = sub.add_parser("build-d-plus-minus", help="Materialize a D+/D- paired defect injection from causal_injection_specs.json.")
    p_inj.add_argument("--specs", type=Path, default=DEFAULT_SPECS_PATH)
    p_inj.add_argument("--injection-id", required=True)
    p_inj.add_argument("--out-dir", type=Path, required=True)
    p_inj.add_argument("--arm-c-db-dir", type=Path, default=None, help="Optional pre-built Arm C DB dir; otherwise built from spec seed.")

    args = parser.parse_args(argv)
    if args.command == "validate-specs":
        res = validate_specs(args.specs)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1

    if args.command == "promote-arm-c":
        res = promote_arm_c_reference_state(
            split=args.split,
            episode_id=args.episode_id,
            stage_id=args.stage_id,
            out_dir=args.out_dir,
            source_stage_dir=args.source_stage_dir,
            overlay_files=args.overlay_file,
            overlay_keys_from_base=args.overlay_base_key,
            verify_source_eval=not args.skip_source_eval_check,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    doc = json.loads(Path(args.specs).read_text(encoding="utf-8"))
    spec = next((r for r in (doc.get("paired_defect_injections") or ()) if r.get("injection_id") == args.injection_id), None)
    if spec is None:
        raise SystemExit(f"Unknown --injection-id {args.injection_id!r}")
    out_dir = Path(args.out_dir).resolve()
    arm_c_db = Path(args.arm_c_db_dir).resolve() if args.arm_c_db_dir else None
    if arm_c_db is None:
        prom = promote_arm_c_reference_state(
            split=spec["split"],
            episode_id=spec["episode_id"],
            stage_id=spec["prior_stage_id"],
            out_dir=out_dir / "_arm_c_seed",
            overlay_files=[REPO_ROOT / rel for rel in (spec.get("arm_c_seed_overlay_files") or ())],
            overlay_keys_from_base=list(spec.get("arm_c_seed_base_keys") or ()),
            verify_source_eval=False,
        )
        arm_c_db = Path(prom["db_dir"])
    res = build_paired_defect_injection(
        arm_c_db_dir=arm_c_db,
        out_dir=out_dir,
        split=spec["split"],
        episode_id=spec["episode_id"],
        stage_id=spec["prior_stage_id"],
        injection_id=spec["injection_id"],
        target_process_key=spec["target_process_key"],
        defect_spec=spec["defect_spec"],
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
