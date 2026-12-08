"""Atomic local transactional commit boundary (`lci-commit`) unifying Layer I & Layer II gates."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any, Callable, Union

from .review_gate import (
    collect_live_dependency_state,
    compute_evidence_snapshot_digest,
    compute_staging_digest,
    compute_state_bound_hash,
    freeze_review_packet,
    parse_reviewer_verdict,
    verify_review_receipt_for_commit,
)
from .schemas import atomic_write_json
from .state_gate import check_state_closure
from .store import TidasStore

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
            "You are inspecting a CoT-stripped candidate changeset in STRICT READ-ONLY mode over `db/`, `staging/`, and `corpus/`.\n"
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
            ok, reason = verify_review_receipt_for_commit(
                staging_dir,
                manifest_path,
                receipt,
                db_dir=db_dir,
                corpus_dir=corpus_dir,
            )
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
            frozen = freeze_review_packet(
                staging_dir,
                manifest_path,
                closure_report,
                packets_dir,
                db_dir=db_dir,
                corpus_dir=corpus_dir,
            )
            raw_verdict = reviewer_callback(frozen)
            parsed = parse_reviewer_verdict(raw_verdict)
            receipt = {
                **parsed,
                "packet_path": str(frozen["packet_path"]),
                "packet_sha256": frozen["packet_sha256"],
                "changeset_sha256": frozen["changeset_sha256"],
                "dependency_state_s_t": frozen.get("dependency_state_s_t"),
                "evidence_snapshot_digest": frozen.get("evidence_snapshot_digest"),
                "state_commit_hash": frozen.get("state_commit_hash"),
            }
            ok, reason = verify_review_receipt_for_commit(
                staging_dir,
                manifest_path,
                receipt,
                db_dir=db_dir,
                corpus_dir=corpus_dir,
            )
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
        dep_state = collect_live_dependency_state(db_dir, staging_dir)
        ev_digest = compute_evidence_snapshot_digest(corpus_dir)
        receipt = {
            "verdict": "bypassed",
            "changeset_sha256": changeset_digest,
            "dependency_state_s_t": dep_state,
            "evidence_snapshot_digest": ev_digest,
            "state_commit_hash": compute_state_bound_hash(staging_dir, manifest_path, dep_state, ev_digest),
            "blocking_findings": [],
        }

    # Atomic commit into db/ (unified cow_sandbox H_t path when lci_store.sqlite exists)
    committed_keys: list[str] = []
    if (db_dir / "lci_store.sqlite").is_file():
        from sandbox_store.cow_sandbox import atomic_commit_changeset

        cow_res = atomic_commit_changeset(
            db_dir,
            staging_dir,
            receipt.get("dependency_state_s_t") or {},
            receipt.get("evidence_snapshot_digest") or "no-corpus",
            raise_on_error=False,
        )
        if not cow_res.get("committed"):
            return {
                "committed": False,
                "gate_stage": "atomic_commit",
                "error_code": cow_res.get("error_code", "ATOMIC_COMMIT_REJECTED"),
                "reason": cow_res.get("reason", "Atomic SQLite commit rejected."),
                "details": cow_res,
            }
        committed_keys = list(cow_res.get("committed_keys") or [])
    else:
        store = TidasStore(db_dir)
        if staging_dir.is_dir():
            staged_files = sorted(p for p in staging_dir.rglob("*.json") if p.is_file())
            written_backups: list[tuple[Path, bytes | None]] = []
            try:
                for src in staged_files:
                    payload = json.loads(src.read_text(encoding="utf-8"))
                    from .schemas import KIND_TO_CATEGORY, strip_platform_fields
                    from .store import extract_dataset_summary

                    cleaned = strip_platform_fields(payload)
                    summary = extract_dataset_summary(cleaned)
                    dest = db_dir / KIND_TO_CATEGORY[summary["kind"]] / f"{summary['uuid']}_{summary['version']}.json"
                    written_backups.append((dest, dest.read_bytes() if dest.is_file() else None))
                    atomic_write_json(dest, summary["payload"])
                    committed_keys.append(summary["key"])
                store.rebuild_index()
            except Exception as exc:
                for dest, prev in reversed(written_backups):
                    if prev is None:
                        if dest.exists():
                            dest.unlink()
                    else:
                        dest.write_bytes(prev)
                return {
                    "committed": False,
                    "gate_stage": "atomic_commit",
                    "error_code": "ATOMIC_ROLLBACK",
                    "reason": str(exc),
                }
    if manifest_path.is_file():
        shutil.copyfile(manifest_path, stage_root / "committed_manifest.json")

    commit_record = {
        "schema": "lci-bench.commit-receipt.v1",
        "committed": True,
        "changeset_sha256": changeset_digest,
        "state_commit_hash": receipt.get("state_commit_hash"),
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
