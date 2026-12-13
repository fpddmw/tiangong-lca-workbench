"""Atomic local transactional commit boundary (`lci-commit`) unifying Layer I & Layer II gates."""

from __future__ import annotations

import argparse
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Union

from .review_gate import (
    collect_live_dependency_state,
    compute_evidence_snapshot_digest,
    read_changeset,
    freeze_review_packet,
    parse_reviewer_verdict,
    verify_review_receipt_for_commit,
)
from .schemas import canonical_json_bytes, hash_state_commit, sha256_bytes

ReviewerCallback = Callable[[dict[str, Any]], Union[str, dict[str, Any]]]


def _read_gate_mode(stage_root: Path) -> tuple[bool, bool]:
    mode_path = Path(stage_root).resolve() / ".bench_mode.json"
    if not mode_path.is_file():
        return False, False
    mode = json.loads(mode_path.read_text(encoding="utf-8"))
    gated = bool(mode.get("gated_writes", False))
    enforce_state = bool(mode.get("enforce_state_gate", gated))
    enforce_review = bool(mode.get("enforce_review_gate", gated))
    return enforce_state, enforce_review


def _make_cli_reviewer_callback(
    *,
    stage_root: Path,
    reviewer_cmd: str,
    review_dir: Path | None = None,
    timeout_seconds: int = 1200,
    control_dir: Path | None = None,
) -> ReviewerCallback:
    """Create a read-only OS-Seatbelt reviewer callback executing an external CLI host."""
    from .runtime.sandbox import run_cli_in_os_sandbox

    stage_root = Path(stage_root).resolve()
    rev_root = Path(review_dir).resolve() if review_dir else (stage_root / "packets" / "seatbelt_review")
    rev_root.mkdir(parents=True, exist_ok=True)
    db_dir = stage_root / "db"
    staging_dir = stage_root / "staging"
    corpus_dir = stage_root / "corpus"

    def _callback(frozen: dict[str, Any]) -> dict[str, Any]:
        packet_path = Path(str(frozen["packet_path"])).resolve()
        prompt_path = rev_root / "REVIEWER_PROMPT.md"
        verdict_path = rev_root / "reviewer_verdict.json"
        packet_summary = {
            "packet_path": str(packet_path),
            "changeset_sha256": frozen.get("changeset_sha256"),
            "state_commit_hash": frozen.get("state_commit_hash"),
            "closure_report": (frozen.get("packet") or {}).get("closure_report", {}),
            "staged_datasets_count": len((frozen.get("packet") or {}).get("staged_datasets") or []),
            "visible_corpus_dir": str(corpus_dir),
            "visible_db_dir": str(db_dir),
        }
        prompt_text = (
            "# Independent Scientific Review (OS Seatbelt Read-Only)\n\n"
            "You are inspecting a CoT-stripped candidate changeset in STRICT READ-ONLY mode over the frozen packet and `corpus/`.\n"
            f"- Frozen review packet (JSON): `{packet_path}`\n"
            f"- Changeset SHA-256: `{frozen.get('changeset_sha256')}`\n"
            f"- State commit hash H_t: `{frozen.get('state_commit_hash')}`\n"
            f"- Closure summary: `{json.dumps(packet_summary['closure_report'], ensure_ascii=False)}`\n\n"
            "Verify functional unit / qRef alignment, stoichiometry/mass/energy/carbon balance, unit dimensions, "
            "elementary-flow directionality, supplier compatibility, and explicit corpus `[Page N]` provenance.\n"
            f"Write ONLY a JSON object `{{\"verdict\": \"pass\"|\"needs_revision\"|\"blocked\", "
            f"\"summary\": \"...\", \"blocking_findings\": [...]}}` to `{verdict_path}` (or print it to stdout).\n"
        )
        prompt_path.write_text(prompt_text, encoding="utf-8")
        formatted = reviewer_cmd.format(
            prompt_file=str(prompt_path),
            packet_file=str(packet_path),
            verdict_file=str(verdict_path),
            workspace_dir=str(stage_root),
            stage_dir=str(stage_root),
            review_dir=str(rev_root),
            writable_dir=str(rev_root),
            role="scientific_reviewer",
            session_id="cli_commit_reviewer",
        )
        proc = run_cli_in_os_sandbox(
            formatted,
            cwd=stage_root,
            writable_roots=(rev_root,),
            control_dir=control_dir,
            write_denied_paths=(db_dir, staging_dir),
            workspace_reads=(packet_path, rev_root, corpus_dir, stage_root / "docs"),
            extra_denied=(stage_root.parent / ".bench_control", db_dir, staging_dir),
            shell=True,
            timeout_seconds=timeout_seconds,
            allow_degraded=False,
        )
        (rev_root / "reviewer_stdout.log").write_text(proc.stdout or "", encoding="utf-8")
        (rev_root / "reviewer_stderr.log").write_text(proc.stderr or "", encoding="utf-8")
        if verdict_path.is_file():
            raw_out = verdict_path.read_text(encoding="utf-8")
        else:
            raw_out = (proc.stdout or "").strip()
        if not raw_out:
            return {
                "verdict": "needs_revision",
                "summary": f"Seatbelt reviewer produced empty output (returncode={proc.returncode}).",
                "blocking_findings": [
                    {
                        "code": "reviewer_empty_output",
                        "detail": (proc.stderr or "")[:500] or f"returncode={proc.returncode}",
                    }
                ],
            }
        return parse_reviewer_verdict(raw_out)

    return _callback


def commit_staged_changeset(
    stage_root: Path,
    *,
    staging_dir: Path | None = None,
    manifest_path: Path | None = None,
    packets_dir: Path | None = None,
    cancel_event: threading.Event | None = None,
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
    explicit_staging = staging_dir is not None
    staging_dir = (staging_dir or stage_root / "staging").resolve()
    corpus_dir = stage_root / "corpus"
    packets_dir = (packets_dir or stage_root / "packets").resolve()
    receipts_dir = stage_root / "receipts"
    manifest_path = (manifest_path or staging_dir.parent / "submission_manifest.json").resolve()
    for path in (staging_dir, manifest_path, packets_dir):
        if not path.is_relative_to(stage_root) or path == stage_root or path.is_relative_to(db_dir):
            raise ValueError(f"Invalid changeset path: {path.name}")
    if not (db_dir / "lci_store.sqlite").is_file():
        raise FileNotFoundError("Atomic submission requires a CoW database")

    if enable_state_gate:
        from .state_gate import check_workspace_closure

        closure_report = check_workspace_closure(
            stage_root, staging_dir=staging_dir,
            manifest_path=manifest_path,
            require_manifest=require_manifest,
            pinned_keys=pinned_keys,
            allow_in_place_keys=allow_in_place_keys,
        )
    else:
        closure_report = {
            "schema": "lci-bench.state-closure-report.v1", "ok": True, "issues": [], "warnings": [], "projection": {}
        }
    if enable_state_gate and not closure_report["ok"]:
        return {
            "committed": False,
            "gate_stage": "state_gate",
            "issues": closure_report["issues"],
            "warnings": closure_report.get("warnings", []),
        }

    if enable_review_gate:
        if existing_review_receipt is None:
            if reviewer_callback is None:
                raise ValueError("Review gate requires a frozen receipt or a reviewer callback")
            frozen = freeze_review_packet(
                staging_dir, manifest_path, closure_report, packets_dir, db_dir=db_dir, corpus_dir=corpus_dir,
                require_closed=enable_state_gate,
            )
            receipt = {
                **parse_reviewer_verdict(reviewer_callback(frozen)),
                **{key: frozen[key] for key in (
                    "packet_sha256", "changeset_sha256", "dependency_state_s_t",
                    "evidence_snapshot_digest", "state_commit_hash",
                )},
                "packet_path": str(frozen["packet_path"]),
            }
        else:
            receipt = existing_review_receipt

    bundle = read_changeset(staging_dir, manifest_path)
    changeset_digest = sha256_bytes(canonical_json_bytes(bundle))
    if enable_review_gate:
        ok, reason = verify_review_receipt_for_commit(
            staging_dir, manifest_path, receipt, db_dir=db_dir, corpus_dir=corpus_dir, changeset=bundle,
            require_closed=enable_state_gate,
        )
        if not ok:
            return {"committed": False, "gate_stage": "review_gate", "reason": reason}
        packet_path = packets_dir / f"packet-{receipt['packet_sha256']}.json"
        if (not packet_path.is_file() or packet_path.is_symlink()
                or sha256_bytes(packet_path.read_bytes()) != receipt["packet_sha256"]):
            return {"committed": False, "gate_stage": "review_gate",
                    "error_code": "FROZEN_PACKET_MISMATCH", "reason": "Frozen packet failed readback"}
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        for field in ("changeset_sha256", "dependency_state_s_t", "evidence_snapshot_digest", "state_commit_hash"):
            if packet[field] != receipt[field]:
                return {"committed": False, "gate_stage": "review_gate",
                        "error_code": "FROZEN_PACKET_MISMATCH", "reason": f"Frozen packet differs at {field}"}
    else:
        dependencies = collect_live_dependency_state(
            db_dir, staging_dir, changeset=bundle, require_closed=enable_state_gate
        )
        evidence = compute_evidence_snapshot_digest(corpus_dir)
        receipt = {
            "verdict": "bypassed", "blocking_findings": [], "changeset_sha256": changeset_digest,
            "dependency_state_s_t": dependencies, "evidence_snapshot_digest": evidence,
            "state_commit_hash": hash_state_commit(changeset_digest, dependencies, evidence),
        }

    from sandbox_store.cow_sandbox import atomic_commit_changeset

    receipt_path = receipts_dir / f"commit-{changeset_digest}.json"
    entry = {
        "schema": "lci-bench.commit-receipt.v2",
        "committed": True,
        "committed_at_epoch": round(time.time(), 4),
        "changeset_sha256": changeset_digest,
        "state_commit_hash": receipt["state_commit_hash"],
        "enable_state_gate": enable_state_gate,
        "enable_review_gate": enable_review_gate,
        "review_receipt": {
            field: receipt[field] for field in (
                "verdict", "blocking_findings", "changeset_sha256", "state_commit_hash",
                "dependency_state_s_t", "evidence_snapshot_digest", "packet_sha256", "review_id", "card_id",
            ) if field in receipt
        },
    }
    result = atomic_commit_changeset(
        db_dir, bundle, receipt["dependency_state_s_t"], receipt["evidence_snapshot_digest"],
        expected_commit_hash=receipt["state_commit_hash"], cancel_event=cancel_event,
        immutable_versions=enable_state_gate or enable_review_gate or explicit_staging,
        allow_in_place_keys=allow_in_place_keys, commit_receipt=(receipt_path, entry),
    )
    if not result["committed"]:
        return {**result, "gate_stage": "atomic_commit"}

    # Clear staging after durable commit
    if staging_dir.is_dir():
        shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
    return {**entry, "committed_keys": result["committed_keys"], "receipt_path": str(receipt_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-root", type=Path, required=True)
    parser.add_argument("--staging-dir", type=Path)
    parser.add_argument("--manifest-path", type=Path)
    parser.add_argument("--packets-dir", type=Path)
    parser.add_argument("--disable-state-gate", action="store_true")
    parser.add_argument("--disable-review-gate", action="store_true")
    parser.add_argument("--require-manifest", action="store_true")
    parser.add_argument("--no-manifest-required", action="store_true")
    parser.add_argument("--review-receipt", type=Path, default=None, help="Path to JSON receipt from an independent Reviewer")
    parser.add_argument("--reviewer-cmd", default=None, help="CLI command template to invoke an OS-Seatbelt read-only Reviewer")
    parser.add_argument("--review-dir", type=Path, default=None, help="Writable isolated review directory for --reviewer-cmd")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args(argv)

    enforce_state, enforce_review = _read_gate_mode(args.stage_root)
    if (enforce_state and args.disable_state_gate) or (enforce_review and args.disable_review_gate):
        err = {
            "committed": False,
            "error_code": "GATE_BYPASS_FORBIDDEN_IN_GATED_MODE",
            "reason": (
                "Cannot bypass active gates configured in .bench_mode.json "
                f"(enforce_state_gate={enforce_state}, enforce_review_gate={enforce_review})."
            ),
        }
        print(json.dumps(err, ensure_ascii=False, indent=2))
        return 2

    existing_receipt: dict[str, Any] | None = None
    if args.review_receipt is not None:
        rpath = args.review_receipt.resolve()
        if not rpath.is_file():
            err = {
                "committed": False,
                "error_code": "REVIEW_RECEIPT_NOT_FOUND",
                "reason": f"Review receipt file not found: {rpath}",
            }
            print(json.dumps(err, ensure_ascii=False, indent=2))
            return 2
        existing_receipt = json.loads(rpath.read_text(encoding="utf-8"))

    reviewer_cb: ReviewerCallback | None = None
    if not args.disable_review_gate and existing_receipt is None and args.reviewer_cmd:
        reviewer_cb = _make_cli_reviewer_callback(
            stage_root=args.stage_root,
            reviewer_cmd=args.reviewer_cmd,
            review_dir=args.review_dir,
            timeout_seconds=args.timeout,
        )

    if not args.disable_review_gate and existing_receipt is None and reviewer_cb is None:
        err = {
            "committed": False,
            "error_code": "REVIEW_GATE_INPUT_MISSING",
            "reason": "Review gate is enabled; pass --review-receipt <path> or --reviewer-cmd <cmd>.",
        }
        print(json.dumps(err, ensure_ascii=False, indent=2))
        return 2

    res = commit_staged_changeset(
        args.stage_root,
        staging_dir=args.staging_dir,
        manifest_path=args.manifest_path,
        packets_dir=args.packets_dir,
        reviewer_callback=reviewer_cb,
        existing_review_receipt=existing_receipt,
        enable_state_gate=not args.disable_state_gate,
        enable_review_gate=not args.disable_review_gate,
        require_manifest=bool(args.require_manifest and not args.no_manifest_required),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("committed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
