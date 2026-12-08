#!/usr/bin/env python3
"""Read-only independent scientific review service with closure facts and transparent pool failover."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Callable
import uuid

from check_package_closure import check_package_closure
from cli_guard import body_identity, canonical_body
import ledger
from rsi_loop import append_rules
from workspace_files import scientific_path, sha256_file
from seatbelt_reviewer import build_reviewer_context, strip_author_cot
from offline_store_bridge import MAX_REVIEW_ROUNDS, enforce_terminal_status

FAILOVER_ERRORS = frozenset({
    'PoolBusy',
    'rate_limited',
    'quota_exhausted',
    'authentication_failed',
    'max_steps_exceeded',
    'transport_error',
    'http_error',
    'invalid_response',
    'invalid_response_output',
    'invalid_response_identity',
    'empty_review_result',
    'api_key_unavailable',
    'timeout',
    'network',
})

FINDINGS_LOG = Path('.control/findings.jsonl')


def _parse_reviewer_verdict(raw_text: str) -> dict[str, Any]:
    text = (raw_text or '').strip()
    doc: dict[str, Any] | None = None
    if text:
        try:
            loaded = json.loads(text)
            if isinstance(loaded, dict):
                doc = loaded
        except ValueError:
            pass
    if doc is None and text:
        m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL | re.IGNORECASE)
        if m:
            try:
                loaded = json.loads(m.group(1))
                if isinstance(loaded, dict):
                    doc = loaded
            except ValueError:
                pass
    if doc is None and text:
        start, end = text.find('{'), text.rfind('}')
        if start != -1 and end > start:
            try:
                loaded = json.loads(text[start:end + 1])
                if isinstance(loaded, dict):
                    doc = loaded
            except ValueError:
                pass
    if doc is None:
        return {
            'verdict': 'needs_revision',
            'summary': text[:1000] if text else 'Reviewer returned unstructured empty output.',
            'blocking_findings': [{'code': 'unstructured_review_output', 'detail': text[:1000] or 'Empty reviewer output'}],
            'advisory_notes': [],
        }

    raw_verdict = str(doc.get('verdict') or doc.get('decision') or 'needs_revision').strip().lower()
    if raw_verdict in ('approved', 'ok', 'passed'):
        raw_verdict = 'pass'
    elif raw_verdict not in ('pass', 'needs_revision', 'blocked'):
        raw_verdict = 'needs_revision'

    blocking = doc.get('blocking_findings')
    if blocking is None:
        blocking = doc.get('material_issues') or []
    if not isinstance(blocking, list):
        blocking = [{'detail': str(blocking)}]
    advisory = doc.get('advisory_notes') or []
    if not isinstance(advisory, list):
        advisory = [{'detail': str(advisory)}]

    verdict = 'pass' if (raw_verdict == 'pass' and len(blocking) == 0) else (
        'blocked' if raw_verdict == 'blocked' else 'needs_revision'
    )
    return {
        'verdict': verdict,
        'summary': str(doc.get('summary') or '').strip() or f'Review completed with verdict={verdict}.',
        'blocking_findings': blocking,
        'advisory_notes': advisory,
    }


def _freeze_artifacts(
    root: Path,
    frozen_dir: Path,
    artifacts: list[str],
    reference_documents: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[Path], list[Path]]:
    frozen_dir.mkdir(parents=True, exist_ok=True)
    frozen_refs: list[dict[str, Any]] = []
    dataset_files: list[Path] = []
    ref_docs: list[Path] = []
    seen_dests: set[Path] = set()

    for idx, raw in enumerate(artifacts):
        src = scientific_path(root, raw)
        rel = src.relative_to(root)
        dest = (frozen_dir / rel).resolve()
        if not dest.is_relative_to(frozen_dir) or dest in seen_dests:
            dest = (frozen_dir / f'{idx:02d}-{src.name}').resolve()
        seen_dests.add(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() == '.json':
            try:
                raw_json = json.loads(src.read_text(encoding='utf-8'))
                stripped_json = strip_author_cot(raw_json)
                dest.write_text(json.dumps(stripped_json, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            except (OSError, ValueError):
                shutil.copyfile(src, dest)
        else:
            shutil.copyfile(src, dest)
        digest_val = sha256_file(dest)
        frozen_refs.append({
            'original_path': str(rel),
            'frozen_path': str(dest.relative_to(root)),
            'sha256': digest_val,
        })
        try:
            payload = json.loads(dest.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict) and body_identity(canonical_body(payload)) is not None:
            dataset_files.append(dest)

    for raw in reference_documents or ():
        src = scientific_path(root, raw)
        ref_docs.append(src)
    return frozen_refs, dataset_files, ref_docs


def _build_reviewer_prompt(
    *,
    unit_id: str,
    review_id: str,
    question: str,
    review_kind: str,
    frozen_refs: list[dict[str, Any]],
    gate_facts_rel: str,
    closure: dict[str, Any],
) -> str:
    lines = [
        f'Independent Scientific Review Task: unit_id={unit_id}, review_id={review_id}, kind={review_kind}',
        f'Question / Focus: {question}',
        f'Offline Closure Gate Facts ({gate_facts_rel}): ok={closure.get("ok")}, issue_count={len(closure.get("issues") or [])}',
        'Frozen Candidate & Supporting Files (READ ONLY — inspect these directly):',
    ]
    for item in frozen_refs:
        lines.append(f'- {item["frozen_path"]} (origin: {item["original_path"]}, sha256: {item["sha256"][:12]})')
    if closure.get('issues'):
        lines.append('Detected Gate Issues (verify and include if blocking):')
        lines.append(json.dumps(closure['issues'], ensure_ascii=False))
    lines.append(
        'Perform an evidence-grounded scientific audit of functional unit, qRef alignment, mass/energy/carbon balance, '
        'unit compatibility, elementary-flow directionality, and source provenance, then output ONLY the structured JSON verdict.'
    )
    return '\n'.join(lines)


class ReviewService:
    """Author-facing and CLI-facing independent read-only review service."""

    def __init__(
        self,
        root: Path,
        *,
        unit_id: str,
        author_run_id: str | None = None,
        run_dir: Path | None = None,
        review_pool: str = 'auto',
        executor: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.unit_id = unit_id
        self.author_run_id = author_run_id
        self.run_dir = Path(run_dir).resolve() if run_dir is not None else (self.root / 'workspace' / 'runs' / unit_id).resolve()
        self.review_pool = review_pool or 'auto'
        self._executor = executor
        self._lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}

    def _run_sync(
        self,
        *,
        review_id: str,
        review_dir: Path,
        prompt: str,
        requested_pool: str,
        effort: str | None,
    ) -> dict[str, Any]:
        if self._executor is not None:
            outcome = self._executor(
                root=self.root,
                unit_id=self.unit_id,
                review_id=review_id,
                review_dir=review_dir,
                prompt=prompt,
                pool=requested_pool,
                effort=effort,
            )
        else:
            import worker
            outcome = worker.execute_reviewer_with_failover(
                self.root,
                unit_id=self.unit_id,
                review_id=review_id,
                review_dir=review_dir,
                prompt=prompt,
                pool=requested_pool,
                effort=effort,
            )
        return outcome

    def request_review(self, args: dict[str, Any], *, wait: bool = False) -> dict[str, Any]:
        if not isinstance(args, dict):
            raise ValueError('request_review expects a JSON object.')
        artifacts = args.get('artifacts') or []
        if not isinstance(artifacts, list) or not artifacts or not all(isinstance(a, str) and a.strip() for a in artifacts):
            raise ValueError('request_review requires a non-empty list of workspace artifact paths.')
        question = str(args.get('question') or '').strip()
        if not question:
            raise ValueError('request_review requires a review question.')
        review_kind = str(args.get('review_kind') or 'delivery_ready').strip()
        effort = args.get('effort')
        if effort is not None:
            import harness_hosts
            if not isinstance(effort, str) or effort not in harness_hosts.EFFORT_LEVELS:
                raise ValueError(f'Unsupported effort level {effort!r}; expected one of {harness_hosts.EFFORT_LEVELS}.')
        ref_docs_arg = args.get('reference_documents') or []
        dry_run = bool(args.get('dry_run', False))
        requested_pool = str(args.get('review_pool') or self.review_pool or 'auto').strip()

        review_id = f'rev-{uuid.uuid4().hex[:12]}'
        review_dir = self.run_dir / 'reviews' / review_id
        frozen_dir = review_dir / 'frozen'
        frozen_refs, dataset_files, ref_docs = _freeze_artifacts(
            self.root,
            frozen_dir,
            artifacts,
            reference_documents=ref_docs_arg if isinstance(ref_docs_arg, list) else None,
        )
        if not dataset_files:
            raise ValueError('At least one canonical TIDAS JSON dataset artifact is required for scientific review.')
        prior_reviews = [r for r in ledger.list_reviews(self.root, unit_id=self.unit_id) if r.get('status') in ('completed', 'failed')] if hasattr(ledger, 'list_reviews') else []
        review_round = len(prior_reviews) + 1
        if review_round > MAX_REVIEW_ROUNDS:
            raise ValueError(f'Review round {review_round} exceeds MAX_REVIEW_ROUNDS={MAX_REVIEW_ROUNDS}; unit must terminate as unresolved_gate_blocked.')
        candidate_sha256 = ledger.compute_candidate_sha256(dataset_files)
        closure = check_package_closure(
            self.run_dir if self.run_dir.is_dir() else frozen_dir,
            candidate_paths=dataset_files,
            reference_documents_paths=ref_docs or None,
        )
        gate_facts_path = review_dir / 'gate_facts.json'
        gate_facts_path.write_text(json.dumps(closure, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        gate_facts_rel = str(gate_facts_path.relative_to(self.root))
        sandbox_db_dir = Path(args.get('sandbox_db_dir') or (self.run_dir / 'db'))
        candidate_staging_dir = Path(args.get('candidate_staging_dir') or (self.run_dir / 'staging'))
        evidence_dir = Path(args['evidence_dir']) if args.get('evidence_dir') else None
        seatbelt_ctx = build_reviewer_context(
            isolated_review_dir=review_dir,
            sandbox_db_dir=sandbox_db_dir,
            candidate_staging_dir=candidate_staging_dir,
            evidence_dir=evidence_dir,
            frozen_artifacts=frozen_refs,
            closure_report=closure,
        )
        (review_dir / 'reviewer_context.json').write_text(json.dumps(seatbelt_ctx, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

        if dry_run:
            return {
                'review_id': review_id,
                'dry_run': True,
                'state': 'preview_completed',
                'candidate_sha256': candidate_sha256,
                'closure_ok': closure['ok'],
                'closure_issues': closure['issues'],
                'frozen_artifacts': frozen_refs,
            }

        ledger.upsert_unit(self.root, self.unit_id, run_dir=self.run_dir.relative_to(self.root) if self.run_dir.is_relative_to(self.root) else str(self.run_dir))
        ledger.create_review(
            self.root,
            review_id=review_id,
            unit_id=self.unit_id,
            run_id=self.author_run_id,
            candidate_sha256=candidate_sha256,
            artifacts=frozen_refs,
            question=question,
            review_kind=review_kind,
        )

        # Short-circuit delivery_ready reviews that already fail deterministic physical closure gates.
        if review_kind == 'delivery_ready' and not closure.get('ok'):
            verdict_doc = {
                'review_id': review_id,
                'unit_id': self.unit_id,
                'candidate_sha256': candidate_sha256,
                'verdict': 'needs_revision',
                'summary': 'Failed deterministic offline closure gate before invoking reviewer LLM.',
                'blocking_findings': closure['issues'],
                'advisory_notes': [],
                'review_round': review_round,
                'terminal_status': enforce_terminal_status(review_round=review_round, verdict='needs_revision', blocking_findings=closure['issues']),
                'pool_id': 'offline-closure-gate',
                'completed_at': datetime.now(timezone.utc).isoformat(),
            }
            report_path = review_dir / 'verdict.json'
            report_path.write_text(json.dumps(verdict_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            ledger.update_review(
                self.root,
                review_id,
                pool_id='offline-closure-gate',
                status='completed',
                verdict='needs_revision',
                blocking_count=len(closure['issues']),
                blocking_findings=closure['issues'],
                advisory_notes=[],
                report_path=str(report_path.relative_to(self.root)),
            )
            return {
                'review_id': review_id,
                'state': 'completed',
                'status': 'completed',
                'verdict': 'needs_revision',
                'pool_id': 'offline-closure-gate',
                'blocking_count': len(closure['issues']),
                'blocking_findings': closure['issues'],
                'candidate_sha256': candidate_sha256,
                'report_path': str(report_path.relative_to(self.root)),
            }

        prompt = _build_reviewer_prompt(
            unit_id=self.unit_id,
            review_id=review_id,
            question=question,
            review_kind=review_kind,
            frozen_refs=frozen_refs,
            gate_facts_rel=gate_facts_rel,
            closure=closure,
        )
        prompt = append_rules(prompt, self.root, role='reviewer', unit_id=self.unit_id)
        done_event = threading.Event()
        with self._lock:
            self._events[review_id] = done_event

        def _worker() -> None:
            try:
                outcome = self._run_sync(
                    review_id=review_id,
                    review_dir=review_dir,
                    prompt=prompt,
                    requested_pool=requested_pool,
                    effort=effort,
                )
                if outcome.get('status') == 'completed':
                    parsed = _parse_reviewer_verdict(outcome.get('result') or '')
                    verdict_doc = {
                        'review_id': review_id,
                        'unit_id': self.unit_id,
                        'candidate_sha256': candidate_sha256,
                        **parsed,
                        'review_round': review_round,
                        'terminal_status': enforce_terminal_status(review_round=review_round, verdict=parsed['verdict'], blocking_findings=parsed['blocking_findings']),
                        'seatbelt_profile_path': seatbelt_ctx['seatbelt_profile_path'],
                        'pool_id': outcome.get('pool_id'),
                        'attempts': outcome.get('attempts') or [],
                        'completed_at': datetime.now(timezone.utc).isoformat(),
                    }
                    report_path = review_dir / 'verdict.json'
                    report_path.write_text(json.dumps(verdict_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                    ledger.update_review(
                        self.root,
                        review_id,
                        reviewer_run_id=outcome.get('reviewer_run_id'),
                        pool_id=outcome.get('pool_id'),
                        status='completed',
                        verdict=parsed['verdict'],
                        blocking_count=len(parsed['blocking_findings']),
                        blocking_findings=parsed['blocking_findings'],
                        advisory_notes=parsed['advisory_notes'],
                        report_path=str(report_path.relative_to(self.root)),
                        attempts=outcome.get('attempts') or [],
                    )
                else:
                    report_path = review_dir / 'verdict.json'
                    err_finding = [{
                        'code': outcome.get('error_code') or 'reviewer_failed',
                        'detail': outcome.get('error_message') or 'All candidate reviewer pools failed.',
                    }]
                    verdict_doc = {
                        'review_id': review_id,
                        'unit_id': self.unit_id,
                        'candidate_sha256': candidate_sha256,
                        'verdict': 'blocked',
                        'summary': err_finding[0]['detail'],
                        'blocking_findings': err_finding,
                        'advisory_notes': [],
                        'attempts': outcome.get('attempts') or [],
                        'completed_at': datetime.now(timezone.utc).isoformat(),
                    }
                    report_path.write_text(json.dumps(verdict_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                    ledger.update_review(
                        self.root,
                        review_id,
                        status='failed',
                        verdict='blocked',
                        blocking_count=1,
                        blocking_findings=err_finding,
                        report_path=str(report_path.relative_to(self.root)),
                        attempts=outcome.get('attempts') or [],
                    )
            except Exception as exc:
                report_path = review_dir / 'verdict.json'
                report_path.parent.mkdir(parents=True, exist_ok=True)
                err_finding = [{'code': type(exc).__name__, 'detail': str(exc)}]
                report_path.write_text(json.dumps({
                    'review_id': review_id, 'unit_id': self.unit_id, 'verdict': 'blocked',
                    'blocking_findings': err_finding,
                }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                ledger.update_review(
                    self.root,
                    review_id,
                    status='failed',
                    verdict='blocked',
                    blocking_count=1,
                    blocking_findings=err_finding,
                    report_path=str(report_path.relative_to(self.root)),
                )
            finally:
                done_event.set()

        if wait:
            _worker()
            return self.result({'review_id': review_id, 'wait_seconds': 0})

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
        return {
            'review_id': review_id,
            'state': 'running',
            'status': 'running',
            'candidate_sha256': candidate_sha256,
            'gate_facts_path': gate_facts_rel,
        }

    def result(self, args: dict[str, Any], *, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        if not isinstance(args, dict) or not isinstance(args.get('review_id'), str) or not args['review_id'].strip():
            raise ValueError('review_result requires review_id.')
        review_id = args['review_id'].strip()
        wait_seconds = float(args.get('wait_seconds', 0) or 0)
        if wait_seconds < 0 or wait_seconds > 600:
            raise ValueError('wait_seconds must be between 0 and 600.')
        event = self._events.get(review_id)
        deadline = None
        if wait_seconds > 0:
            import time
            deadline = time.monotonic() + wait_seconds
            while not cancelled():
                row = ledger.get_review(self.root, review_id)
                if row and row['status'] in ('completed', 'failed'):
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if event is not None:
                    event.wait(min(0.5, remaining))
                else:
                    time.sleep(min(0.5, remaining))
        row = ledger.get_review(self.root, review_id)
        if row is None:
            raise ValueError(f'Unknown review_id: {review_id}')
        terminal = row['status'] in ('completed', 'failed')
        return {
            'review_id': review_id,
            'state': 'received' if terminal else 'running',
            'status': row['status'],
            'verdict': row.get('verdict'),
            'candidate_sha256': row['candidate_sha256'],
            'pool_id': row.get('pool_id'),
            'blocking_count': int(row.get('blocking_count') or 0),
            'blocking_findings': row.get('blocking_findings') or [],
            'advisory_notes': row.get('advisory_notes') or [],
            'report_path': row.get('report_path'),
            'attempts': row.get('attempts') or [],
        }

    def report_finding(self, args: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args, dict) or not isinstance(args.get('report'), str) or not args['report'].strip():
            raise ValueError('report_finding requires a report file path.')
        src = scientific_path(self.root, args['report'].strip())
        finding_id = str(args.get('finding_id') or f'fnd-{uuid.uuid4().hex[:8]}')
        log_path = self.root / FINDINGS_LOG
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            'finding_id': finding_id,
            'unit_id': self.unit_id,
            'author_run_id': self.author_run_id,
            'report_path': str(src.relative_to(self.root)),
            'recorded_at': datetime.now(timezone.utc).isoformat(),
        }
        with log_path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
        return {'accepted': True, 'finding_id': finding_id, 'log_path': str(FINDINGS_LOG)}
