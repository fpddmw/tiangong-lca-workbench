"""Parent-owned author → offline gate → heterogeneous review → draft pipe."""
from pathlib import Path
import copy
import json
import math
import shlex
import shutil

from execution_lease import FileLock, atomic_json
from check_package_closure import check_package_closure
from persist_card import CardPersister
from workbench_safety import circuit_breaker as cb, meta_gate as mg
from workbench_safety.snapshot_gate import create_signed_snapshot, verify_review_snapshot_binding
from workbench_safety.write_journal import has_pending_reconcile
from ._common import SCHEMA_ROOT, inside, read_json, sha256, task_run_dir, validate_schema
from .models import AttemptSpec
from .pools import (NoPoolAvailable, load_pools_config, record_pool_outcome, reserve_pool,
                    select_pool)
from .prepare import DATASETS, prepare_review_bundle
from .runner import run_attempt
from .summarize import build_summary_and_results, verify_attempt_status


class PipelineError(RuntimeError):
    pass


def _baseline(root):
    present = [(Path(root) / rel).is_file() for rel in mg.L0_PROTECTED_RELPATHS]
    if any(present) and not all(present):
        raise mg.MetaGateViolation("Partial L0 installation: restore protected files before dispatch")
    return mg.capture_l0_digests(root) if all(present) else None


def _integrity(root, baseline):
    if baseline is not None:
        mg.verify_l0_integrity(root, baseline)


def _review_schema():
    schema = copy.deepcopy(read_json(SCHEMA_ROOT / "review-verdict.schema.json"))
    schema["required"] += ["snapshot_sha256", "author_family", "reviewer_family", "author_model", "reviewer_model"]
    return schema


def _dispatch(root, run_dir, role, prompt, manifest, schema, *, executor, timeout_s,
              author_family=None, prefer_pool=None, exclude_pools=(), snapshot_dir=None,
              resume_from=None, resume_pool=None, now=None):
    excluded = set(exclude_pools)
    while True:
        pool = select_pool(root, role=role, author_family=author_family,
                           prefer_pool=prefer_pool, exclude_pools=excluded, now=now)
        spec = AttemptSpec(run_dir.name, role, pool["engine"], pool["name"], prompt,
                           manifest, schema, timeout_s, work_dir=run_dir / "work",
                           snapshot_dir=snapshot_dir, model=pool["default_model"],
                           reasoning_effort=pool.get("reasoning_effort"),
                           extra_config=pool.get("extra_config"),
                           resume_from=resume_from if pool["engine"] in ("codex", "gemini") and pool["name"] == resume_pool else None)
        try:
            with reserve_pool(root, pool, now=now):
                result = executor(root, spec)
        except NoPoolAvailable:
            excluded.add(pool["name"])
            continue
        outcome = record_pool_outcome(root, pool, result, now=now)
        if outcome["quota_exhausted"]:
            excluded.add(pool["name"])
            continue
        verified, errors = verify_attempt_status(result.attempt_dir)
        if not result.ok or not verified:
            raise PipelineError("Attempt failed: " + "; ".join(result.errors + errors))
        result.answer = read_json(inside(result.attempt_dir, result.attempt_dir / "answer.json"))
        return result, pool


def _harvest(work, answer, before, previous):
    explicit = answer.get("candidate_paths") if isinstance(answer, dict) else None
    if explicit is not None:
        if not isinstance(explicit, list) or not explicit or not all(isinstance(p, str) for p in explicit):
            raise PipelineError("candidate_paths must be a non-empty list of paths relative to work/")
        candidates = [inside(work, path) for path in explicit]
    else:
        candidates = []
        for path in sorted(work.rglob("*.json")):
            inside(work, path)
            if sha256(path.read_bytes()) != before.get(str(path)):
                try:
                    body = read_json(path)
                    if isinstance(body, dict) and any(key in body for key in DATASETS):
                        candidates.append(path)
                except ValueError:
                    continue
        # A local repair may change only Process; retain its already selected
        # Source/Flow dependencies unless the author supplies an explicit manifest.
        candidates = list({path.name: path for path in [*previous, *candidates]}.values())
    if not candidates or len({path.name for path in candidates}) != len(candidates):
        raise PipelineError("Author must produce canonical candidates with unique basenames")
    for path in candidates:
        inside(work, path)
        body = read_json(path)
        if not isinstance(body, dict) or len(set(body) & DATASETS.keys()) != 1:
            raise PipelineError("Candidate must contain a canonical TIDAS dataset")
    return candidates


def _gate_and_snapshot(run_dir, paths, round_number, gate):
    directory = inside(run_dir, run_dir / "gates" / f"{round_number:03d}")
    directory.mkdir(parents=True, exist_ok=False)
    frozen = []
    for path in paths:
        destination = directory / path.name
        destination.write_bytes(path.read_bytes())
        frozen.append(destination)
    candidates = list(frozen)
    for name in ("demand.json", "console_action_needed.json"):
        path = run_dir / name
        if path.is_file():
            (directory / name).write_bytes(inside(run_dir, path).read_bytes())
    support = []
    for name in ("evidence-notes.md", "evidence-anchors.json"):
        path = next((p for p in (run_dir / "work" / name, run_dir / name) if p.is_file()), None)
        if path is not None:
            support.append(path)
    sources = inside(run_dir, run_dir / "work/sources")
    if sources.is_dir():
        support.extend(p for p in sorted(sources.iterdir()) if p.suffix.lower() in (".pdf", ".html", ".xhtml") or p.name == "sources-manifest.json")
    names = {path.name for path in frozen}
    for path in support:
        inside(run_dir, path)
        if path.name in names or path.name == "manifest.json":
            raise PipelineError("Duplicate or reserved source evidence basename")
        names.add(path.name)
        destination = directory / path.name
        destination.write_bytes(path.read_bytes())
        frozen.append(destination)
    before = {path.name: sha256(path.read_bytes()) for path in frozen}
    report = gate(directory)
    if not isinstance(report, dict) or not isinstance(report.get("ok"), bool):
        raise PipelineError("Offline gate must return an explicit boolean ok")
    if before != {path.name: sha256(path.read_bytes()) for path in frozen}:
        raise PipelineError("Candidates changed during offline gate")
    atomic_json(run_dir / f"offline-gate-{round_number:03d}.json", report)
    if not report["ok"]:
        return report, None
    signed = create_signed_snapshot(run_dir, frozen)
    prepare_review_bundle(run_dir, candidates)
    return report, signed


def _review(root, run_dir, snapshot, author, round_number, *, executor, timeout_s,
            role="reviewer", exclude_pools=(), prefer_pool=None, now=None):
    # Select once to put the actual engine identity in the required response.
    pool = select_pool(root, role=role, author_family=author["family"], exclude_pools=exclude_pools,
                       prefer_pool=prefer_pool, now=now)
    binding = {"demand_id": run_dir.name, "round": round_number,
               "snapshot_sha256": snapshot["snapshot_sha256"], "author_family": author["family"],
               "reviewer_family": pool["family"], "author_model": author["default_model"],
               "reviewer_model": pool["default_model"]}
    arbitration = ""
    prior_path = run_dir / f"review-verdict-{round_number:03d}.json"
    if role == "arbiter_planner" and prior_path.is_file():
        arbitration = ("Act as arbiter_planner. Independently assess the disputed findings against the evidence. "
                       "Adopt this snapshot only if the blockers are resolved by evidence; otherwise retain the gap. Prior verdict:\n"
                       + prior_path.read_text(encoding="utf-8") + "\n")
    prompt = (arbitration + "Perform an independent read-only scientific review of the frozen TIDAS candidates in the current directory. "
              "Check source evidence, units, allocations, geography and boundary; separate blocking issues from advisory notes. "
              "Return PASS only with no material issues; REVISE with actionable corrections; ESCALATE_LEAD for explicit conflict. "
              "Use ../../input/compact-candidates.json and ../../input/field-map.json to locate canonical fields; "
              "Read the canonical snapshot and source evidence; never mutate any files. Required exact binding:\n" + json.dumps(binding))
    # If dispatch races/quota-fails, rebind the prompt to the newly selected pool.
    while True:
        spec = AttemptSpec(run_dir.name, role, pool["engine"], pool["name"], prompt,
                           snapshot, _review_schema(), timeout_s,
                           snapshot_dir=run_dir / "snapshots" / snapshot["snapshot_sha256"][:16],
                           model=pool["default_model"], reasoning_effort=pool.get("reasoning_effort"),
                           extra_config=pool.get("extra_config"))
        try:
            with reserve_pool(root, pool, now=now):
                result = executor(root, spec)
            outcome = record_pool_outcome(root, pool, result, now=now)
            if not outcome["quota_exhausted"]:
                break
        except NoPoolAvailable:
            pass
        return _review(root, run_dir, snapshot, author, round_number, executor=executor,
                       timeout_s=timeout_s, role=role, exclude_pools=(*exclude_pools, pool["name"]), now=now)
    verified, errors = verify_attempt_status(result.attempt_dir)
    if not result.ok or not verified:
        raise PipelineError("Review attempt failed: " + "; ".join(result.errors + errors))
    verdict = read_json(inside(result.attempt_dir, result.attempt_dir / "answer.json"))
    validate_schema(verdict, _review_schema())
    if any(verdict.get(key) != value for key, value in binding.items()):
        raise PipelineError("Review verdict identity/round/snapshot binding mismatch")
    if verdict["verdict"] == "PASS" and verdict["material_issues"]:
        raise PipelineError("PASS verdict cannot contain blocking material issues")
    return verdict, result, pool


def _park(run_dir, reason, *, status="deferred"):
    report = {"demand_id": run_dir.name, "status": status, "gap_type": "evidence_gap" if status == "parked_gap" else "review_disagreement",
              "checked_sources": [], "missing_evidence": [reason],
              "requeue_condition": "Supply the missing source evidence or a recorded principle decision, then rerun review."}
    validate_schema(report, read_json(SCHEMA_ROOT / "parked-gap-report.schema.json"))
    atomic_json(run_dir / "parked-gap-report.json", report)


def _approved_binding(run_dir, context):
    if sha256(inside(run_dir, run_dir / "demand.json").read_bytes()) != context["demand_sha256"]:
        raise PipelineError("Demand changed after the reviewed attempt")
    verified = verify_review_snapshot_binding(run_dir, require_heterogeneous=True,
                                              author_model=context["author_model"], author_family=context["author_family"])
    if verified["snapshot_sha256"] != context["snapshot_sha256"]:
        raise PipelineError("Reviewed snapshot differs from approval context")
    for relative in context["approved_attempts"]:
        attempt = inside(run_dir, relative)
        ok, errors = verify_attempt_status(attempt)
        if not ok:
            raise PipelineError("Approval attempt verification failed: " + "; ".join(errors))
    verdict = read_json(run_dir / "review-verdict.json")
    if sha256((run_dir / "review-verdict.json").read_bytes()) != context["verdict_sha256"]:
        raise PipelineError("Approved verdict changed")
    if verdict["demand_id"] != run_dir.name or verdict["round"] != context["round"]:
        raise PipelineError("Approved verdict task/round mismatch")
    return verified


def _persist(root, run_dir, context, checks, metadata, persister, baseline, scope, persist_kwargs):
    _integrity(root, baseline)
    cb.check_dispatch_allowed(root, scope)
    _approved_binding(run_dir, context)
    if has_pending_reconcile(run_dir):
        raise PipelineError("Pending reconciliation: inspect the original write journal before retrying")
    # Durable guard survives a manager crash or a lost persistence response.
    atomic_json(run_dir / "persistence-dispatch.json", {"snapshot_sha256": context["snapshot_sha256"], "state": "in_progress"})
    try:
        writer = persister if persister is not None else CardPersister(root, require_snapshot_verdict=True)
        receipt = writer.persist_buildable_card(run_dir.name, "Module C: offline gate and heterogeneous review PASS",
                                               **{**(persist_kwargs or {}), "require_snapshot_verdict": True})
        # CardPersister closes the board card and may archive the run directory.
        archive = receipt.get("archived_to") if isinstance(receipt, dict) else None
        destination = run_dir
        if archive:
            destination = inside(root, Path(root) / archive)
            allowed = [Path(root) / "workspace/archive" / category / run_dir.name
                       for category in ("draft-saved", "completed", "abandoned")]
            if destination not in allowed:
                raise PipelineError("Persistence archive is outside the card's delivery directories")
        if not destination.is_dir():
            raise PipelineError("Persistence returned no readable delivery directory")
        if not isinstance(receipt, dict) or receipt.get("disposition") != "draft_for_review":
            raise PipelineError("Persistence did not confirm draft_for_review/readback")
        checks["persistence"] = "pass"
        atomic_json(destination / "persistence-dispatch.json", {"snapshot_sha256": context["snapshot_sha256"], "state": "completed"})
        cb.record_scoped_outcome(root, scope, ok=True, first_pass=context["round"] == 1)
        return build_summary_and_results(destination, demand_id=run_dir.name, status="draft_for_review", checks=checks,
                                         snapshot_sha256=context["snapshot_sha256"], metadata=metadata)[0]
    except Exception as exc:
        # Never replay a call whose remote effects may already have happened.
        destination = run_dir
        if not destination.exists():
            for category in ("draft-saved", "completed", "abandoned"):
                candidate = Path(root) / "workspace/archive" / category / run_dir.name
                if candidate.is_dir():
                    destination = candidate
                    break
        checks["persistence"] = "fail"
        metadata["errors"].append(str(exc))
        cb.record_scoped_outcome(root, scope, ok=False, reason="persistence requires reconciliation")
        return build_summary_and_results(destination, demand_id=run_dir.name, status="pending_reconcile", checks=checks,
                                         snapshot_sha256=context["snapshot_sha256"], metadata=metadata)[0]


def execute_card_pipeline(root: Path, demand_id: str, *, mode: str = "autopilot", review_first: bool = False,
                          persister=None, executor=run_attempt, max_rounds: int = 3,
                          gate=check_package_closure, author_prompt: str | None = None,
                          input_manifest: dict | list | None = None, prefer_author_pool=None,
                          prefer_reviewer_pool=None, timeout_s=None, persist_kwargs=None, now=None):
    root = Path(root).resolve()
    run_dir = task_run_dir(root, demand_id)
    if mode not in ("autopilot", "review-first"):
        raise ValueError("mode must be autopilot or review-first")
    cfg = cb.load_autopilot_config(root)
    if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or max_rounds < 1:
        raise ValueError("max_rounds must be a positive integer")
    limit = min(3, max_rounds, int(cfg["per_card_limits"]["max_rounds"]))
    timeout_s = cfg["per_card_limits"]["timeout_seconds"] if timeout_s is None else timeout_s
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a positive finite number")
    timeout_s = min(timeout_s, cfg["per_card_limits"]["timeout_seconds"])
    scope = f"card:{demand_id}"
    baseline = _baseline(root)
    cb.check_dispatch_allowed(root, scope, now=now)
    run_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(root, ["agent-card-pipeline", demand_id]):
        for filename in ("SUMMARY.json", "persistence-dispatch.json"):
            if (run_dir / filename).is_file():
                raise PipelineError("Existing pipeline result: use batch approval or reconcile the original run")
        if has_pending_reconcile(run_dir):
            raise PipelineError("Original write effects require reconciliation")
        demand_path = inside(run_dir, run_dir / "demand.json")
        if not demand_path.is_file():
            raise PipelineError("Missing demand.json; prepare/claim the card before execution")
        checks = {"meta_gate": "pass" if baseline is not None else "not_run", "offline_gate": "not_run",
                  "heterogeneous_review": "not_run", "persistence": "not_run"}
        metadata = {"deliverables": [], "errors": []}
        demand_digest = sha256(demand_path.read_bytes())
        manifest = input_manifest if input_manifest is not None else {"demand.json": {"sha256": demand_digest}}
        fetch_command = (f"PYTHONPATH={shlex.quote(str(root / 'bin'))} python3 -m agent_execution fetch-pdf "
                         f"<URL> --work-dir {shlex.quote(str(run_dir / 'work'))}")
        prompt = author_prompt or ("Author canonical TIDAS source_<uuid>.json, process_<uuid>.json and optional flow_<uuid>.json "
                                   "inside this work directory. Use verifiable source evidence; preserve geography, units, amounts and allocations. "
                                   "Keep evidence-notes.md and evidence-anchors.json beside candidates, with source documents under sources/. "
                                   "Retrieve PDF/HTML evidence with the controlled fetcher (replace <URL>): " + fetch_command + ". "
                                   "Do not call remote writes. Return JSON with candidate_paths relative to work/. Inputs:\n" +
                                   json.dumps(manifest, ensure_ascii=False) + "\nDemand:\n" + demand_path.read_text(encoding="utf-8"))
        author_result = author_pool = None
        paths = []
        snapshot = None
        try:
            for round_number in range(1, limit + 1):
                _integrity(root, baseline)
                work = inside(run_dir, run_dir / "work")
                work.mkdir(parents=True, exist_ok=True)
                before = {str(p): sha256(inside(work, p).read_bytes()) for p in work.rglob("*.json")}
                author_result, author_pool = _dispatch(
                    root, run_dir, "author", prompt, manifest, {"type": "object"}, executor=executor,
                    timeout_s=timeout_s, prefer_pool=author_pool["name"] if author_pool else prefer_author_pool,
                    resume_from=author_result.session_id if author_result else None,
                    resume_pool=author_pool["name"] if author_pool else None, now=now)
                _integrity(root, baseline)
                paths = _harvest(work, author_result.answer, before, paths)
                report, snapshot = _gate_and_snapshot(run_dir, paths, round_number, gate)
                checks["offline_gate"] = "pass" if report["ok"] else "fail"
                if not report["ok"]:
                    prompt += "\nRevise against the deterministic gate report:\n" + json.dumps(report, ensure_ascii=False)
                    if round_number < limit:
                        continue
                    # Offline failure is never overruled by model consensus.
                    _park(run_dir, "Offline gate still fails: " + json.dumps(report.get("issues", [])), status="parked_gap")
                    cb.record_scoped_outcome(root, scope, ok=False, first_pass=False, reason="offline gate failed", now=now)
                    return build_summary_and_results(run_dir, demand_id=demand_id, status="parked_gap", checks=checks, metadata=metadata)[0]
                verdict, reviewer_result, reviewer_pool = _review(
                    root, run_dir, snapshot, author_pool, round_number, executor=executor,
                    timeout_s=timeout_s, prefer_pool=prefer_reviewer_pool, now=now)
                approved_attempts = [author_result.attempt_dir.relative_to(run_dir).as_posix(),
                                     reviewer_result.attempt_dir.relative_to(run_dir).as_posix()]
                atomic_json(run_dir / f"review-verdict-{round_number:03d}.json", verdict)
                if verdict["verdict"] == "PASS" and not verdict.get("conflict"):
                    break
                checks["heterogeneous_review"] = "fail"
                if verdict["verdict"] == "REVISE" and not verdict.get("conflict") and round_number < limit:
                    prompt += "\nRevise these blocking findings; preserve supported content:\n" + json.dumps(verdict, ensure_ascii=False)
                    manifest = {"inputs": manifest, "previous_snapshot": snapshot, "review": verdict}
                    continue
                perspectives, perspective_attempts, families = [], [], set()
                for _ in range(2):
                    excluded = [name for name, pool in load_pools_config(root)["pools"].items()
                                if pool["family"].casefold() in families]
                    try:
                        decision, attempt, pool = _review(root, run_dir, snapshot, author_pool, round_number,
                                                         executor=executor, timeout_s=timeout_s, role="arbiter_planner",
                                                         exclude_pools=excluded, now=now)
                    except NoPoolAvailable:
                        break
                    perspectives.append(decision)
                    perspective_attempts.append(attempt.attempt_dir.relative_to(run_dir).as_posix())
                    families.add(pool["family"].casefold())
                adopted = len(perspectives) == 2 and all(p["verdict"] == "PASS" and not p.get("conflict") for p in perspectives)
                atomic_json(run_dir / "arbiter-consensus.json", {"adopted": adopted, "snapshot_sha256": snapshot["snapshot_sha256"],
                                                               "perspectives": perspectives, "attempts": perspective_attempts})
                if adopted:
                    verdict = next(p for p in perspectives if p["reviewer_family"].casefold() != author_pool["family"].casefold())
                    verdict = {**verdict, "consensus_adopted": True}
                    approved_attempts += perspective_attempts
                    break
                status = "parked_gap" if verdict["verdict"] == "BLOCK_EVIDENCE" else "deferred"
                _park(run_dir, "Heterogeneous arbitration did not adopt this snapshot", status=status)
                cb.record_scoped_outcome(root, scope, ok=False, first_pass=False, reason="arbitration did not adopt", now=now)
                return build_summary_and_results(run_dir, demand_id=demand_id, status=status, checks=checks,
                                                 snapshot_sha256=snapshot["snapshot_sha256"], metadata=metadata)[0]
            checks["heterogeneous_review"] = "pass"
            atomic_json(run_dir / "review-verdict.json", verdict)
            context = {"snapshot_sha256": snapshot["snapshot_sha256"], "author_family": author_pool["family"],
                       "author_model": author_pool["default_model"], "round": round_number,
                       "demand_sha256": demand_digest,
                       "approved_attempts": approved_attempts,
                       "verdict_sha256": sha256((run_dir / "review-verdict.json").read_bytes()), "scope": scope,
                       "l0_digests": baseline}
            atomic_json(run_dir / "review-context.json", context)
            _approved_binding(run_dir, context)
            _integrity(root, baseline)
            metadata["deliverables"] = ["snapshots/" + snapshot["snapshot_sha256"][:16] + "/" + entry["snapshot_path"] for entry in snapshot["files"]]
            summary = build_summary_and_results(run_dir, demand_id=demand_id, status="reviewing", checks=checks,
                                                snapshot_sha256=snapshot["snapshot_sha256"], metadata=metadata)[0]
            if review_first or mode == "review-first":
                return summary
            return _persist(root, run_dir, context, checks, metadata, persister, baseline, scope, persist_kwargs)
        except Exception as exc:
            metadata["errors"].append(str(exc))
            cb.record_scoped_outcome(root, scope, ok=False, reason=str(exc), now=now)
            return build_summary_and_results(run_dir, demand_id=demand_id, status="blocked", checks=checks,
                                             snapshot_sha256=snapshot["snapshot_sha256"] if snapshot else None, metadata=metadata)[0]


def approve_and_persist_reviewed(root, demand_ids, *, persister=None, gate=check_package_closure, persist_kwargs=None):
    root = Path(root).resolve()
    results = []
    for demand_id in dict.fromkeys(demand_ids):
        run_dir = task_run_dir(root, demand_id)
        with FileLock(root, ["agent-card-pipeline", demand_id]):
            summary = read_json(inside(run_dir, run_dir / "SUMMARY.json"))
            validate_schema(summary, read_json(SCHEMA_ROOT / "summary.schema.json"))
            if summary["status"] != "reviewing" or any(summary["checks"].get(key) != "pass" for key in ("offline_gate", "heterogeneous_review")):
                raise PipelineError("Batch approval requires a reviewed card with both gates pass")
            if (run_dir / "persistence-dispatch.json").exists():
                raise PipelineError("A persistence dispatch already exists; reconcile it before any replay")
            context = read_json(inside(run_dir, run_dir / "review-context.json"))
            baseline = context.get("l0_digests")
            if _baseline(root) is not None and baseline is None:
                raise PipelineError("Missing original L0 baseline")
            _integrity(root, baseline)
            verified = _approved_binding(run_dir, context)
            if summary["snapshot_sha256"] != verified["snapshot_sha256"]:
                raise PipelineError("Summary snapshot differs from reviewed snapshot")
            # Recheck only the immutable reviewed bytes, with the original demand.
            directory = Path(verified["snapshot_dir"])
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix="reviewed-closure-") as temporary:
                package = Path(temporary)
                for entry in verified["files"]:
                    shutil.copyfile(directory / entry["snapshot_path"], package / entry["snapshot_path"])
                shutil.copyfile(inside(run_dir, run_dir / "demand.json"), package / "demand.json")
                report = gate(package)
            if report.get("ok") is not True:
                raise PipelineError("Reviewed snapshot no longer passes the offline gate")
            metadata_path = run_dir / "summary-metadata.json"
            metadata = read_json(metadata_path) if metadata_path.is_file() else {"errors": [], "deliverables": []}
            results.append(_persist(root, run_dir, context, summary["checks"], metadata, persister, baseline, context["scope"], persist_kwargs))
    return results
