"""Atomic local transactional commit boundary (`lci-commit`) unifying Layer I & Layer II gates."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any, Callable, Union

from .review_gate import (
    compute_staging_digest,
    freeze_review_packet,
    parse_reviewer_verdict,
    verify_review_receipt_for_commit,
)
from .schemas import atomic_write_json
from .state_gate import check_state_closure
from .store import TidasStore

ReviewerCallback = Callable[[dict[str, Any]], Union[str, dict[str, Any]]]


def commit_staged_changeset(
    stage_root: Path,
    *,
    reviewer_callback: ReviewerCallback | None = None,
    existing_review_receipt: dict[str, Any] | None = None,
    enable_state_gate: bool = True,
    enable_review_gate: bool = True,
    require_manifest: bool = False,
    pinned_keys: tuple[str, ...] | list[str] = (),
    allow_in_place_keys: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Validate staged ΔD_t via Layer I & Layer II gates and atomically commit into db/."""
    stage_root = Path(stage_root).resolve()
    db_dir = stage_root / "db"
    staging_dir = stage_root / "staging"
    corpus_dir = stage_root / "corpus"
    packets_dir = stage_root / "packets"
    receipts_dir = stage_root / "receipts"
    manifest_path = stage_root / "submission_manifest.json"

    closure_report = (
        check_state_closure(
            db_dir,
            staging_dir,
            corpus_dir,
            manifest_path=manifest_path,
            require_manifest=require_manifest,
            pinned_keys=pinned_keys,
            allow_in_place_keys=allow_in_place_keys,
        )
        if enable_state_gate
        else {"schema": "lci-bench.state-closure-report.v1", "ok": True, "issues": [], "warnings": [], "projection": {}}
    )
    if enable_state_gate and not closure_report["ok"]:
        return {
            "committed": False,
            "gate_stage": "state_gate",
            "issues": closure_report["issues"],
            "warnings": closure_report.get("warnings", []),
        }

    if enable_review_gate:
        if existing_review_receipt is not None:
            receipt = dict(existing_review_receipt)
            ok, reason = verify_review_receipt_for_commit(staging_dir, manifest_path, receipt)
            if not ok:
                return {
                    "committed": False,
                    "gate_stage": "review_gate",
                    "reason": reason,
                    "receipt": receipt,
                }
            changeset_digest = str(receipt["changeset_sha256"])
        else:
            if reviewer_callback is None:
                raise ValueError(
                    "enable_review_gate=True requires either an Author-obtained review receipt or a reviewer_callback"
                )
            frozen = freeze_review_packet(staging_dir, manifest_path, closure_report, packets_dir)
            raw_verdict = reviewer_callback(frozen)
            parsed = parse_reviewer_verdict(raw_verdict)
            receipt = {
                **parsed,
                "packet_path": str(frozen["packet_path"]),
                "packet_sha256": frozen["packet_sha256"],
                "changeset_sha256": frozen["changeset_sha256"],
            }
            ok, reason = verify_review_receipt_for_commit(staging_dir, manifest_path, receipt)
            if not ok:
                return {
                    "committed": False,
                    "gate_stage": "review_gate",
                    "reason": reason,
                    "receipt": receipt,
                }
            changeset_digest = frozen["changeset_sha256"]
    else:
        changeset_digest = compute_staging_digest(staging_dir, manifest_path)
        receipt = {
            "verdict": "bypassed",
            "changeset_sha256": changeset_digest,
            "blocking_findings": [],
        }

    # Atomic commit into db/
    store = TidasStore(db_dir)
    committed_keys: list[str] = []
    if staging_dir.is_dir():
        for src in sorted(p for p in staging_dir.rglob("*.json") if p.is_file()):
            payload = json.loads(src.read_text(encoding="utf-8"))
            res = store.put_dataset(payload, strip_platform=True)
            committed_keys.append(res["key"])
    if manifest_path.is_file():
        shutil.copyfile(manifest_path, stage_root / "committed_manifest.json")

    commit_record = {
        "schema": "lci-bench.commit-receipt.v1",
        "committed": True,
        "changeset_sha256": changeset_digest,
        "committed_keys": committed_keys,
        "enable_state_gate": enable_state_gate,
        "enable_review_gate": enable_review_gate,
        "review_receipt": receipt,
    }
    receipt_path = receipts_dir / f"commit-{changeset_digest[:12]}.json"
    atomic_write_json(receipt_path, commit_record)

    # Clear staging after durable commit
    if staging_dir.is_dir():
        shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
    return {**commit_record, "receipt_path": str(receipt_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-root", type=Path, required=True)
    parser.add_argument("--disable-state-gate", action="store_true")
    parser.add_argument("--disable-review-gate", action="store_true")
    parser.add_argument("--require-manifest", action="store_true")
    parser.add_argument("--no-manifest-required", action="store_true")
    args = parser.parse_args(argv)
    res = commit_staged_changeset(
        args.stage_root,
        enable_state_gate=not args.disable_state_gate,
        enable_review_gate=not args.disable_review_gate,
        require_manifest=bool(args.require_manifest and not args.no_manifest_required),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("committed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
