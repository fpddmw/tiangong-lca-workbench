"""Post-persistence sampling, heterogeneous read-only audits and revocation."""
import hashlib
import json
import math
from pathlib import Path
import random
import shutil

from agent_execution.models import AttemptSpec
from agent_execution.pools import load_pools_config, select_pool, reserve_pool, record_pool_outcome
from agent_execution.runner import run_attempt
from agent_execution.summarize import verify_attempt_status
from execution_lease import FileLock, atomic_json
from workbench_safety import circuit_breaker as cb
from workbench_safety.snapshot_gate import verify_review_snapshot_binding
from workbench_safety.write_journal import has_pending_reconcile
from ._common import inside, read_json, requeue_demand, role_binding, run_directory


def _high_risk(item):
    tags = item.get("tags", []) or []
    tags = ([tags] if isinstance(tags, str) else list(tags))
    risk_tags = item.get("risk_tags", []) or []
    tags += [risk_tags] if isinstance(risk_tags, str) else list(risk_tags)
    tags = {str(t).casefold().replace("_", "-") for t in tags}
    return (item.get("high_risk") is True or str(item.get("risk_tier", "")).casefold() == "high"
            or item.get("arbiter_adopted") is True or item.get("consensus_adopted") is True
            or (isinstance(item.get("arbiter_consensus"), dict) and item["arbiter_consensus"].get("adopted") is True)
            or item.get("elevated") is True or bool(tags & {"elevated", "high", "high-risk", "arbiter-adopted"}))


def select_audit_sample(candidates: list[dict], *, min_random_rate: float = 0.10, seed: int = 42) -> list[dict]:
    if isinstance(min_random_rate, bool) or not math.isfinite(min_random_rate) or not 0 <= min_random_rate <= 1:
        raise ValueError("min_random_rate must be between 0 and 1")
    ordered = sorted(candidates, key=lambda c: str(c["demand_id"]))
    if len({c["demand_id"] for c in ordered}) != len(ordered):
        raise ValueError("Audit candidates must have distinct demand_ids")
    high, remaining = [c for c in ordered if _high_risk(c)], [c for c in ordered if not _high_risk(c)]
    sampled = random.Random(seed).sample(remaining, math.ceil(min_random_rate * len(remaining)))
    return sorted(high + sampled, key=lambda c: str(c["demand_id"]))


def record_scoped_outcome(root, *, scope, ok, audit_failed, reason=None, now=None):
    """Module A spells audit_failed=True as audit_ok=False; keep one breaker."""
    return cb.record_scoped_outcome(root, scope=scope, ok=ok, audit_ok=not audit_failed, reason=reason, now=now)


def _audit_pool(root, author_family, reviewer_family, now):
    pools = load_pools_config(root)["pools"]
    family = lambda value: str(value or "").strip().casefold()
    reviewer_pools = [name for name, p in pools.items() if family(p["family"]) == family(reviewer_family)]
    third_family_exists = reviewer_family and any(
        "auditor" in p["allowed_roles"] and p["engine"] != "openai-batch"
        and family(p["family"]) not in (family(author_family), family(reviewer_family)) for p in pools.values())
    # A busy/cooling third family is a capacity constraint, not permission to
    # weaken independence. Two-family installations can reuse the reviewer.
    pool = select_pool(root, role="auditor", author_family=author_family,
                       exclude_pools=reviewer_pools if third_family_exists else (), now=now)
    if not family(author_family) or family(pool["family"]) == family(author_family):
        raise PermissionError("Auditor must belong to a different family from the author")
    return pool


def _audit_input(root, run_dir, binding):
    # Module C can archive a persisted card; run_attempt intentionally only runs
    # inside workspace/runs. Stage a separate read-only audit input, never move
    # or reopen the delivered card. Reject symlinks before copying evidence.
    token = hashlib.sha256((str(run_dir) + binding["snapshot_sha256"]).encode()).hexdigest()[:24]
    task_id = "audit-" + token
    stage = inside(root, Path("workspace/runs") / task_id / "input")
    stage.mkdir(parents=True, exist_ok=True)
    sources = [(Path(binding["snapshot_dir"]), stage / "snapshot")]
    for base in (run_dir, run_dir / "work"):
        for name in ("sources", "evidence-anchors.json", "evidence-notes.md"):
            source = inside(run_dir, base / name)
            if source.exists():
                sources.append((source, stage / base.relative_to(run_dir) / name))
    manifest = {"snapshot_sha256": binding["snapshot_sha256"], "evidence_files": []}
    for source, destination in sources:
        files = sorted(source.rglob("*")) if source.is_dir() else [source]
        for path in files:
            inside(run_dir, path)
            if path.is_dir():
                continue
            if not path.is_file():
                raise ValueError("Audit input must contain only regular evidence files")
            target = destination / path.relative_to(source) if source.is_dir() else destination
            target = inside(stage, target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            manifest["evidence_files"].append({"path": target.relative_to(stage).as_posix(),
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
    return task_id, stage, manifest


def run_audit_cycle(root: Path, adapter, candidates: list[dict], *, executor=run_attempt,
                    min_random_rate: float = 0.10, seed: int = 42, now=None, requeue_fn=None) -> dict:
    root = Path(root).resolve()
    role_binding(root, "auditor")
    cfg = cb.load_autopilot_config(root)
    sampled = select_audit_sample(candidates, min_random_rate=min_random_rate, seed=seed)
    reports = []
    for candidate in sampled:
        did = candidate["demand_id"]
        if candidate.get("state", 0) != 0:
            reports.append({"demand_id": did, "decision": "skipped_non_draft"})
            continue
        run_dir = run_directory(root, candidate)
        with FileLock(root, ["downstream-card", did]):
            report = {"schema": "tiangong-lca-workbench.audit-report.v1", "demand_id": did,
                      "submit_eligible": False, "audit_failed": True, "verdict": "ERROR",
                      "auditor_family": None, "auditor_model": None,
                      "snapshot_sha256": candidate.get("snapshot_sha256"), "findings": []}
            candidate.update(submit_eligible=False, audit_passed=False)
            atomic_json(inside(run_dir, run_dir / "audit-report.json"), report)
            submission = inside(run_dir, run_dir / "submission-receipt.json")
            if has_pending_reconcile(run_dir) or submission.exists():
                report.update(decision="skipped_submission_in_flight" if submission.exists() else "skipped_pending_reconcile",
                    verdict="NOT_RUN", audit_failed=False, findings=[{"blocking": True,
                    "detail": "Original write/submission effects must be read back before auditing or releasing this card"}])
                atomic_json(inside(run_dir, run_dir / "audit-report.json"), report)
                reports.append(report)
                continue
            pool = None
            try:
                cb.check_dispatch_allowed(root, scope="global", now=now)
                binding = verify_review_snapshot_binding(run_dir, require_heterogeneous=True,
                    author_family=candidate.get("author_family"), author_model=candidate.get("author_model"))
                verdict = binding["verdict"]
                for field in ("author_family", "author_model", "reviewer_family"):
                    if candidate.get(field) and str(candidate[field]).strip().casefold() != str(verdict.get(field, "")).strip().casefold():
                        raise ValueError(f"Audit candidate {field} differs from the bound review identity")
                if candidate.get("snapshot_sha256") not in (None, binding["snapshot_sha256"]):
                    raise ValueError("Audit candidate does not match the reviewed snapshot")
                report["snapshot_sha256"] = binding["snapshot_sha256"]
                pool = _audit_pool(root, verdict.get("author_family"), verdict.get("reviewer_family"), now)
                report.update(auditor_family=pool["family"], auditor_model=pool["default_model"])
                task_id, stage, manifest = _audit_input(root, run_dir, binding)
                exact = {k: report[k] for k in ("snapshot_sha256", "auditor_family", "auditor_model")}
                schema = {"type": "object", "required": ["verdict", "snapshot_sha256", "auditor_family", "auditor_model", "findings"],
                          "properties": {"verdict": {"enum": ["PASS", "FAIL"]}, "findings": {"type": "array"},
                                         **{k: {"const": v} for k, v in exact.items()}}}
                spec = AttemptSpec(task_id, "auditor", pool["engine"], pool["name"],
                    "Independently audit this persisted TIDAS snapshot read-only. Return to primary sources and evidence anchors; "
                    "check physical inventory, denominators, boundaries, geography and conversions. Missing primary evidence is a failure. "
                    "Never mutate files or call remote writes. Return PASS only without blocking findings. Exact binding: " + json.dumps(exact),
                    manifest, schema, cfg["per_card_limits"]["timeout_seconds"], snapshot_dir=stage,
                    model=pool["default_model"], reasoning_effort=pool.get("reasoning_effort"), extra_config=pool.get("extra_config"))
                with reserve_pool(root, pool, now=now):
                    result = executor(root, spec)
                record_pool_outcome(root, pool, result, now=now)
                verified, errors = verify_attempt_status(result.attempt_dir)
                if not result.ok or not verified:
                    raise ValueError("Audit execution failed: " + "; ".join(result.errors + errors))
                answer = read_json(result.attempt_dir / "answer.json")
                if any(answer.get(k) != v for k, v in exact.items()):
                    raise ValueError("Audit identity/snapshot binding mismatch")
                if not isinstance(answer.get("findings"), list):
                    raise ValueError("Audit findings must be an array")
                for entry in manifest["evidence_files"]:
                    body = inside(stage, entry["path"]).read_bytes()
                    if hashlib.sha256(body).hexdigest() != entry["sha256"]:
                        raise ValueError("Read-only audit input was modified")
                after = verify_review_snapshot_binding(run_dir, require_heterogeneous=True)
                if after["snapshot_sha256"] != binding["snapshot_sha256"] or after["verdict"] != binding["verdict"]:
                    raise ValueError("Reviewed snapshot or identity changed during audit")
                report.update(verdict=answer.get("verdict"), findings=answer["findings"])
                if answer.get("verdict") != "PASS" or any(
                    isinstance(f, dict) and (f.get("blocking") is True or str(f.get("severity", "")).upper() in ("BLOCKING", "P0", "P1"))
                    for f in answer["findings"]):
                    raise ValueError("Audit did not return an unblocked PASS")
                report.update(submit_eligible=True, audit_failed=False)
            except Exception as exc:
                report["findings"].append({"blocking": True, "detail": str(exc)})
                report.update(submit_eligible=False, audit_failed=True)
            # Persist revocation BEFORE any board/breaker failure can interrupt us.
            atomic_json(inside(run_dir, run_dir / "audit-report.json"), report)
            candidate.update(submit_eligible=report["submit_eligible"], audit_passed=report["submit_eligible"])
            scope = candidate.get("breaker_scope") or (f"lane:{candidate['lane']}" if candidate.get("lane") else
                f"pool:{candidate['author_pool']}" if candidate.get("author_pool") else f"pool:{pool['name']}" if pool else "lane:default")
            report["breaker_scope"] = scope
            try:
                record_scoped_outcome(root, scope=scope, ok=report["submit_eligible"],
                    audit_failed=report["audit_failed"], reason="post-persistence audit failed" if report["audit_failed"] else None, now=now)
            except Exception as exc:
                report["breaker_error"] = str(exc)
            if report["audit_failed"]:
                try:
                    requeue_demand(adapter, did, report, requeue_fn)
                    report["requeued"] = True
                except Exception as exc:
                    report.update(requeued=False, requeue_error=str(exc))
            atomic_json(inside(run_dir, run_dir / "audit-report.json"), report)
            reports.append(report)
    return {"sampled": len(sampled), "reports": reports,
            "passed": sum(r.get("submit_eligible") is True for r in reports),
            "failed": sum(r.get("audit_failed") is True for r in reports)}
