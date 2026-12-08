"""Low-cost 2x2 frozen-candidate cross-family independent review study (same-family vs cross-family).

Reuses frozen Author candidate packets from existing runs under identical primary `[Page N]` evidence,
database snapshots, OS-Seatbelt read-only confinement, CoT-stripping, and review budget.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Sequence

from . import BIN_DIR, EXPERIMENTS_DIR
from .host_routing import (
    HostEndpointSpec,
    build_host_command,
    parse_host_telemetry,
    run_openai_responses_readonly_reviewer,
)
from .review_gate import freeze_review_packet, parse_reviewer_verdict
from .runtime.sandbox import run_cli_in_os_sandbox
from .schemas import atomic_write_json
from .state_gate import check_state_closure


def _prepare_clean_packet(
    cand: dict[str, Any],
    cell_out_dir: Path,
) -> tuple[Path, dict[str, Any], list[Path]]:
    """Freeze & CoT-strip candidate packet without altering original candidate workspace."""
    from method_workbench.bin import seatbelt_reviewer

    db_dir = Path(cand["db_dir"]).resolve()
    corpus_dir = Path(cand["corpus_dir"]).resolve()
    deny_writes: list[Path] = [db_dir]

    if cand.get("frozen_packet_path"):
        pkt_path = Path(cand["frozen_packet_path"]).resolve()
        raw_pkt = json.loads(pkt_path.read_text(encoding="utf-8"))
        packet_meta = {
            "changeset_sha256": raw_pkt.get("changeset_sha256") or "",
            "state_commit_hash": raw_pkt.get("state_commit_hash") or "",
        }
        if cand.get("staging_dir"):
            deny_writes.append(Path(cand["staging_dir"]).resolve())
    elif cand.get("staging_dir"):
        staging_dir = Path(cand["staging_dir"]).resolve()
        deny_writes.append(staging_dir)
        manifest_path = Path(cand["manifest_path"]).resolve() if cand.get("manifest_path") else None
        closure = check_state_closure(
            db_dir, staging_dir, corpus_dir, manifest_path=manifest_path, require_manifest=False
        )
        frozen = freeze_review_packet(
            staging_dir,
            manifest_path,
            closure,
            cell_out_dir / "packets",
            db_dir=db_dir,
            corpus_dir=corpus_dir,
        )
        raw_pkt = frozen["packet"]
        packet_meta = {
            "changeset_sha256": frozen["changeset_sha256"],
            "state_commit_hash": frozen.get("state_commit_hash") or "",
        }
    else:
        raise ValueError(f"Candidate {cand.get('candidate_id')!r} requires `frozen_packet_path` or `staging_dir`.")

    clean_pkt = seatbelt_reviewer.strip_author_cot(raw_pkt)
    clean_pkt_path = cell_out_dir / "cot_stripped_packet.json"
    atomic_write_json(clean_pkt_path, clean_pkt)
    return clean_pkt_path, packet_meta, deny_writes


def _execute_cell(
    *,
    cand: dict[str, Any],
    rev: dict[str, Any],
    out_dir: Path,
    allow_degraded_sandbox: bool = False,
    allow_astra: bool = False,
    http_transport: Any = None,
) -> dict[str, Any]:
    cid = str(cand["candidate_id"])
    rid = str(rev["reviewer_id"])
    author_fam = str(cand["author_family"]).strip().lower()
    reviewer_fam = str(rev["reviewer_family"]).strip().lower()
    relation = "same_family" if author_fam == reviewer_fam else "cross_family"

    cell_dir = out_dir / "cells" / f"{cid}__{rid}"
    rev_out_dir = cell_dir / "review_out"
    rev_out_dir.mkdir(parents=True, exist_ok=True)
    db_dir = Path(cand["db_dir"]).resolve()
    corpus_dir = Path(cand["corpus_dir"]).resolve()
    ws_dir = Path(cand.get("workspace_dir") or db_dir.parent).resolve()

    clean_pkt_path, pkt_meta, deny_writes = _prepare_clean_packet(cand, cell_dir)
    verdict_file = rev_out_dir / "verdict.json"
    prompt_file = cell_dir / "review_prompt.md"

    harness = str(rev.get("harness") or ("custom_cmd" if rev.get("host_cmd") else "codex")).strip().lower()
    ep = HostEndpointSpec(
        harness=harness,
        model=str(rev.get("model") or ""),
        effort=rev.get("effort"),
        billing_mode=str(rev.get("billing_mode") or "subscription"),
        custom_template=rev.get("custom_template") or rev.get("host_cmd"),
        api_base_url=rev.get("api_base_url"),
        api_key_env=str(rev.get("api_key_env") or "OPENAI_API_KEY"),
        subagent_policy="disabled",
        allow_astra=allow_astra,
        pool_id=rid,
    )
    timeout_sec = int(rev.get("timeout_seconds") or 300)
    prompt_text = (
        f"# Frozen-Candidate 2x2 Scientific Review (`{cid}` x `{rid}`)\n\n"
        f"- CoT-stripped frozen candidate packet: `{clean_pkt_path}`\n"
        f"- Candidate SHA-256: `{pkt_meta['changeset_sha256']}`\n"
        f"- Database (read-only): `{db_dir}` | Corpus (read-only): `{corpus_dir}`\n"
        "- Write permissions to `db/` and staging dirs are DENIED by OS Seatbelt.\n"
        f"- Write ONLY JSON verdict `{{\"verdict\": \"pass\"|\"needs_revision\"|\"blocked\", \"summary\": \"...\", \"blocking_findings\": [...]}}` "
        f"to `{verdict_file}`.\n"
    )
    prompt_file.write_text(prompt_text, encoding="utf-8")

    t0 = time.monotonic()
    rc = 1
    timed_out = False
    stdout_text = ""
    stderr_text = ""
    tel: dict[str, Any]
    if ep.harness == "openai_responses_reviewer":
        res = run_openai_responses_readonly_reviewer(
            endpoint=ep,
            workspace_dir=ws_dir,
            clean_packet_path=clean_pkt_path,
            verdict_file=verdict_file,
            prompt_text=prompt_text,
            timeout_seconds=timeout_sec,
            http_transport=http_transport,
        )
        rc = int(res["returncode"])
        timed_out = bool(res["timed_out"])
        stdout_text = str(res.get("stdout") or "")
        stderr_text = str(res.get("stderr") or "")
        tel = res
    else:
        import subprocess

        cmd_tmpl = build_host_command(ep, subagent_policy="disabled")
        formatted_cmd = cmd_tmpl.format(
            stage_dir=str(ws_dir),
            workspace_dir=str(ws_dir),
            prompt_file=str(prompt_file),
            export_file=str(rev_out_dir / "export.json"),
            role="independent_reviewer",
            session_id=f"fr_{cid}_{rid}",
            writable_dir=str(rev_out_dir),
            review_dir=str(rev_out_dir),
            packet_file=str(clean_pkt_path),
            verdict_file=str(verdict_file),
            paradigm="FrozenReview2x2",
            card_id=cid,
            card_staging_dir="",
        )
        env_map = {
            "LCI_BENCH_ROLE": "independent_reviewer",
            "LCI_BENCH_SESSION_ID": f"fr_{cid}_{rid}",
            "LCI_BENCH_PROMPT_FILE": str(prompt_file),
            "WORKBENCH_READONLY_ROLE": "1",
        }
        try:
            proc = run_cli_in_os_sandbox(
                formatted_cmd,
                cwd=ws_dir,
                writable_roots=(rev_out_dir,),
                control_dir=cell_dir / ".control_deny",
                write_denied_paths=tuple(deny_writes),
                shell=True,
                extra_env=env_map,
                pythonpath_entries=(EXPERIMENTS_DIR, BIN_DIR),
                timeout_seconds=timeout_sec,
                allow_degraded=allow_degraded_sandbox,
            )
            rc = proc.returncode
            stdout_text = proc.stdout or ""
            stderr_text = proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = 124
            stdout_text = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            stderr_text = ((exc.stderr or "") if isinstance(exc.stderr, str) else "") + "\nTimeoutExpired"
        tel = parse_host_telemetry(stdout_text=stdout_text, stderr_text=stderr_text, endpoint=ep)

    dt = round(time.monotonic() - t0, 4)
    raw_v = verdict_file.read_text(encoding="utf-8") if verdict_file.is_file() else stdout_text
    parsed_v = parse_reviewer_verdict(raw_v) if rc == 0 else {"verdict": "blocked", "summary": stderr_text[:300], "blocking_findings": []}
    verdict = str(parsed_v["verdict"])
    findings = list(parsed_v.get("blocking_findings") or [])

    gt_defect = cand.get("ground_truth_has_blocking_defect")
    outcome_eval: str | None = None
    if isinstance(gt_defect, bool) and rc == 0:
        flagged = verdict in {"needs_revision", "blocked"} or bool(findings)
        if gt_defect:
            outcome_eval = "true_positive_detected" if flagged else "false_negative_missed"
        else:
            outcome_eval = "false_positive_rejected" if flagged else "true_negative_passed"

    cell_record = {
        "candidate_id": cid,
        "author_family": author_fam,
        "reviewer_id": rid,
        "reviewer_family": reviewer_fam,
        "family_relation": relation,
        "harness": ep.harness,
        "model": ep.model,
        "returncode": rc,
        "timed_out": timed_out,
        "verdict": verdict,
        "blocking_findings_count": len(findings),
        "blocking_findings": findings,
        "ground_truth_has_blocking_defect": gt_defect,
        "outcome_classification": outcome_eval,
        "wall_time_seconds": dt,
        "tokens": int(tel["total_tokens"]),
        "telemetry_complete": bool(tel["telemetry_complete"]),
        "api_equivalent_usd": float(tel["api_equivalent_usd"]),
    }
    atomic_write_json(cell_dir / "cell_result.json", cell_record)
    return cell_record


def _summarize_cells(cells: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(cells)
    tp = sum(1 for c in cells if c.get("outcome_classification") == "true_positive_detected")
    fn = sum(1 for c in cells if c.get("outcome_classification") == "false_negative_missed")
    fp = sum(1 for c in cells if c.get("outcome_classification") == "false_positive_rejected")
    tn = sum(1 for c in cells if c.get("outcome_classification") == "true_negative_passed")
    return {
        "n_cells": n,
        "labeled_defect_cases": tp + fn,
        "defect_detection_rate": round(tp / (tp + fn), 4) if (tp + fn) else None,
        "false_pass_rate": round(fn / (tp + fn), 4) if (tp + fn) else None,
        "labeled_clean_cases": fp + tn,
        "false_rejection_rate": round(fp / (fp + tn), 4) if (fp + tn) else None,
        "mean_findings_count": round(sum(c["blocking_findings_count"] for c in cells) / n, 4) if n else None,
        "mean_tokens": round(sum(c["tokens"] for c in cells) / n, 2) if n else None,
        "mean_wall_seconds": round(sum(c["wall_time_seconds"] for c in cells) / n, 4) if n else None,
    }


def run_frozen_review_matrix(
    *,
    candidates: Sequence[dict[str, Any]],
    reviewers: Sequence[dict[str, Any]],
    out_dir: Path,
    allow_degraded_sandbox: bool = False,
    allow_astra: bool = False,
    http_transport: Any = None,
) -> dict[str, Any]:
    """Execute a complete 2x2 frozen-candidate cross-family independent review comparison."""
    root_out = Path(out_dir).resolve()
    root_out.mkdir(parents=True, exist_ok=True)
    cells: list[dict[str, Any]] = []
    for cand in candidates:
        for rev in reviewers:
            cells.append(
                _execute_cell(
                    cand=cand,
                    rev=rev,
                    out_dir=root_out,
                    allow_degraded_sandbox=allow_degraded_sandbox,
                    allow_astra=allow_astra,
                    http_transport=http_transport,
                )
            )

    by_relation: dict[str, list[dict[str, Any]]] = {}
    by_pair: dict[str, list[dict[str, Any]]] = {}
    for c in cells:
        by_relation.setdefault(c["family_relation"], []).append(c)
        pair_key = f"{c['author_family']}__reviewed_by__{c['reviewer_family']}"
        by_pair.setdefault(pair_key, []).append(c)

    report = {
        "schema": "lci-bench.frozen-review-2x2.v1",
        "overall": _summarize_cells(cells),
        "by_family_relation": {k: _summarize_cells(v) for k, v in sorted(by_relation.items())},
        "by_author_reviewer_pair": {k: _summarize_cells(v) for k, v in sorted(by_pair.items())},
        "cells": cells,
    }
    atomic_write_json(root_out / "frozen_review_matrix_summary.json", report)
    return report


__all__ = ["run_frozen_review_matrix"]
