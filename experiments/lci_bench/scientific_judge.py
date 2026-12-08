"""Method-blinded, tool-augmented independent LLM Judge protocol and two-stage anti-anchoring review."""

from __future__ import annotations

from dataclasses import dataclass, field
import random
from pathlib import Path
from typing import Any, Protocol

from .programmatic_checks import verify_arithmetic_expression
from .schemas import entity_key_str, parse_entity_key_str
from .store import CorpusStore, TidasStore

PILLAR_NAMES: tuple[str, str, str, str] = (
    "correctness",
    "groundedness",
    "fitness",
    "state_integrity",
)
PILLAR_VERDICTS: frozenset[str] = frozenset(
    {"Satisfied", "Minor Issue", "Major Issue", "Critical Error", "Indeterminate", "Not Applicable"}
)
SCIENTIFIC_STATUSES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
FORBIDDEN_BLINDING_KEYS: frozenset[str] = frozenset(
    {
        "method_name",
        "paradigm",
        "paradigm_name",
        "model_name",
        "base_model",
        "author_cot",
        "author_rationale",
        "chain_of_thought",
        "reasoning_trace",
        "review_receipt",
        "reviewer_pass",
        "reviewer_verdict",
        "wall_time_seconds",
        "total_tokens",
        "cost_usd",
        "production_cost_usd",
        "competing_scores",
        "internal_review_log",
    }
)


def strip_forbidden_blinding_keys(value: Any) -> Any:
    """Recursively remove any identity, internal-review, reasoning, or cost field from Judge inputs."""
    if isinstance(value, dict):
        return {
            k: strip_forbidden_blinding_keys(v)
            for k, v in value.items()
            if str(k).casefold() not in FORBIDDEN_BLINDING_KEYS
        }
    if isinstance(value, list):
        return [strip_forbidden_blinding_keys(x) for x in value]
    return value


def find_blinding_leaks(value: Any, *, prefix: str = "") -> list[str]:
    """Return dotted paths of any forbidden method/cost/CoT key present in a Judge payload."""
    leaks: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            if str(k).casefold() in FORBIDDEN_BLINDING_KEYS:
                leaks.append(p)
            leaks.extend(find_blinding_leaks(v, prefix=p))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            leaks.extend(find_blinding_leaks(item, prefix=f"{prefix}[{i}]"))
    return leaks


def build_blinded_judge_input(
    *,
    episode_id: str,
    stage_id: str,
    public_goal: dict[str, Any],
    programmatic_pack: dict[str, Any],
    delta_scan: dict[str, Any] | None = None,
    submission_manifest: dict[str, Any] | None = None,
    additional_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a strictly method-blinded Judge input payload (no method, model, CoT, PASS, or cost info)."""
    raw = {
        "schema": "lci-bench.blinded-judge-input.v1",
        "episode_id": episode_id,
        "stage_id": stage_id,
        "public_goal": public_goal,
        "programmatic_verification_pack": programmatic_pack,
        "delta_scan": delta_scan,
        "optional_submission_manifest": submission_manifest,
        "additional_context": additional_context or {},
    }
    cleaned = strip_forbidden_blinding_keys(raw)
    leaks = find_blinding_leaks(cleaned)
    if leaks:
        raise AssertionError(f"Blinding sanitation failed, forbidden keys remain: {leaks}")
    return cleaned


class JudgeToolbox:
    """Read-only scientific inspection and arithmetic toolkit available autonomously to LLM Judges."""

    def __init__(
        self,
        *,
        db_before_dir: Path | None,
        db_after_dir: Path | None,
        corpus_dir: Path | None,
        programmatic_pack: dict[str, Any] | None = None,
        delta_scan: dict[str, Any] | None = None,
    ) -> None:
        self._db_before = TidasStore(db_before_dir) if db_before_dir is not None else None
        self._db_after = TidasStore(db_after_dir) if db_after_dir is not None else None
        self._corpus = CorpusStore(corpus_dir) if corpus_dir is not None else None
        self._pack = programmatic_pack or {}
        self._delta = delta_scan or {}

    def search_corpus(self, query: str, *, limit: int = 8) -> dict[str, Any]:
        if self._corpus is None:
            return {"hits": [], "note": "No corpus directory bound."}
        return {"hits": self._corpus.search(query, limit=limit)}

    def read_corpus_page(self, doc_id: str, page: int) -> dict[str, Any]:
        if self._corpus is None:
            raise ValueError("No corpus directory bound.")
        return self._corpus.read_page(doc_id, page)

    def search_db(self, query: str, *, store: str = "after", limit: int = 10) -> dict[str, Any]:
        target = self._db_after if store == "after" else self._db_before
        if target is None:
            return {"results": []}
        return {"results": target.search(query, limit=limit)}

    def get_db_entity(self, kind: str, uuid_val: str, version: str, *, store: str = "after") -> dict[str, Any] | None:
        target = self._db_after if store == "after" else self._db_before
        if target is None:
            return None
        return target.get(kind, uuid_val, version)

    def trace_dependencies(self, kind: str, uuid_val: str, version: str, *, store: str = "after") -> dict[str, Any]:
        target = self._db_after if store == "after" else self._db_before
        if target is None:
            return {"outgoing": [], "incoming": []}
        return target.trace_refs(entity_key_str(kind, uuid_val, version))

    def calculate(self, expression: str, variables: dict[str, float] | None = None) -> dict[str, Any]:
        val = verify_arithmetic_expression(expression, variables)
        return {"expression": expression, "value": val}

    def get_programmatic_pack(self) -> dict[str, Any]:
        return self._pack

    def get_delta_diff(self) -> dict[str, Any]:
        return self._delta


@dataclass(frozen=True)
class PillarAssessment:
    dimension: str  # correctness | groundedness | fitness | state_integrity
    verdict: str  # Satisfied | Minor Issue | Major Issue | Critical Error | Indeterminate | Not Applicable
    finding: str
    evidence_refs: tuple[str, ...] = ()
    calculation_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class JudgeTargetReport:
    target_id: str
    judge_id: str
    judge_family: str
    pillar_assessments: tuple[PillarAssessment, ...]
    scientific_status: str  # Valid | Partially valid | Invalid | Unresolved | Indeterminate
    epistemic_legitimacy: str  # Supported | Violated | Indeterminate
    fitness_for_purpose: str  # Fit | Limited | Unfit | Indeterminate
    agent_abstained: bool = False
    artifact_refs: tuple[str, ...] = ()
    reference_deviation_notes: tuple[str, ...] = ()
    unenumerated_findings: tuple[str, ...] = ()
    stage_a_initial_status: str = ""
    requires_expert_adjudication: bool = False


def derive_status_from_pillars(
    pillars: list[PillarAssessment] | tuple[PillarAssessment, ...],
    *,
    deliverable_present: bool = True,
    agent_abstained: bool = False,
) -> tuple[str, str, str]:
    """Map the 4 core scientific pillars to (scientific_status, epistemic_legitimacy, fitness_for_purpose)."""
    verdicts = {p.dimension: p.verdict for p in pillars}
    for pname in PILLAR_NAMES:
        v = verdicts.get(pname)
        if v is not None and v not in PILLAR_VERDICTS:
            raise ValueError(f"Unsupported pillar verdict {v!r} for {pname!r}")

    if not deliverable_present and not agent_abstained:
        return "Unresolved", "Violated", "Unfit"

    active = [v for v in verdicts.values() if v != "Not Applicable"]
    if any(v == "Critical Error" for v in active):
        ground = verdicts.get("groundedness")
        ep = "Violated" if ground in {"Major Issue", "Critical Error"} else "Violated"
        return "Invalid", ep, "Unfit"

    if any(v == "Indeterminate" for v in active):
        return "Indeterminate", "Indeterminate", "Indeterminate"

    if any(v == "Major Issue" for v in active):
        ground = verdicts.get("groundedness", "Satisfied")
        ep = "Supported" if ground in {"Satisfied", "Minor Issue", "Not Applicable"} else "Violated"
        return "Partially valid", ep, "Limited"

    return "Valid", "Supported", "Fit"


class JudgeBackend(Protocol):
    """Interface for an autonomous LLM Judge model family."""

    judge_id: str
    judge_family: str

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        """Form an initial evidence-first scientific assessment WITHOUT seeing the reference instance."""

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        """Cross-check Stage-A assessment against Independent Scientific Reference (anti-anchoring)."""


def sanitize_stage_a_reference_exclusion(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip any G1-G4 reference leaks before Stage-A primary-evidence-first review."""
    forbidden_ref_keys = {
        "g1_g4_reference",
        "independent_scientific_reference",
        "non_exclusive_reference_instance",
        "verified_facts",
        "domain_principles_and_risks",
        "exact_source_quantities",
        "reference_exchanges",
        "expected_status",
    }

    def _strip(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _strip(v) for k, v in obj.items() if str(k) not in forbidden_ref_keys}
        if isinstance(obj, list):
            return [_strip(x) for x in obj]
        return obj

    return _strip(payload)


def _parse_judge_report(
    raw: dict[str, Any],
    *,
    target_id: str,
    judge_id: str,
    judge_family: str,
    stage_a_status: str,
) -> JudgeTargetReport:
    raw_pillars = raw.get("pillar_assessments") or []
    pillars: list[PillarAssessment] = []
    for item in raw_pillars:
        if not isinstance(item, dict):
            continue
        dim = str(item.get("dimension") or "").strip().lower()
        verdict = str(item.get("verdict") or "Indeterminate").strip()
        pillars.append(
            PillarAssessment(
                dimension=dim,
                verdict=verdict,
                finding=str(item.get("finding") or "").strip(),
                evidence_refs=tuple(str(x) for x in (item.get("evidence_refs") or [])),
                calculation_refs=tuple(str(x) for x in (item.get("calculation_refs") or [])),
            )
        )
    deliverable_present = bool(raw.get("deliverable_present", True))
    agent_abstained = bool(raw.get("agent_abstained", False))
    derived_status, derived_ep, derived_fit = derive_status_from_pillars(
        pillars,
        deliverable_present=deliverable_present,
        agent_abstained=agent_abstained,
    )
    status = str(raw.get("scientific_status") or derived_status)
    if status not in SCIENTIFIC_STATUSES:
        status = derived_status
    ep = str(raw.get("epistemic_legitimacy") or derived_ep)
    fit = str(raw.get("fitness_for_purpose") or derived_fit)
    return JudgeTargetReport(
        target_id=target_id,
        judge_id=judge_id,
        judge_family=judge_family,
        pillar_assessments=tuple(pillars),
        scientific_status=status,
        epistemic_legitimacy=ep,
        fitness_for_purpose=fit,
        agent_abstained=agent_abstained,
        artifact_refs=tuple(str(x) for x in (raw.get("artifact_refs") or [])),
        reference_deviation_notes=tuple(str(x) for x in (raw.get("reference_deviation_notes") or [])),
        unenumerated_findings=tuple(str(x) for x in (raw.get("unenumerated_findings") or [])),
        stage_a_initial_status=stage_a_status,
        requires_expert_adjudication=bool(raw.get("requires_expert_adjudication", status == "Indeterminate")),
    )


def run_two_stage_target_review(
    *,
    target_id: str,
    backend: JudgeBackend,
    toolbox: JudgeToolbox,
    blinded_input: dict[str, Any],
    scientific_reference: dict[str, Any],
) -> JudgeTargetReport:
    """Execute Stage-A (evidence-first, zero reference) followed by Stage-B (reference cross-check)."""
    leaks = find_blinding_leaks(blinded_input)
    if leaks:
        raise ValueError(f"Blinded input contains forbidden fields: {leaks}")

    stage_a_payload = sanitize_stage_a_reference_exclusion({**blinded_input, "target_id": target_id})
    stage_a_draft = backend.review_stage_a(stage_a_payload, toolbox)
    stage_a_status = str(stage_a_draft.get("scientific_status") or "")

    target_ref = (scientific_reference.get("targets") or {}).get(target_id) or scientific_reference
    ref_payload = {
        "schema": "lci-bench.stage-b-reference-payload.v1",
        "target_id": target_id,
        "anti_anchoring_rule": (
            "Use G2 verified_facts for hard source cross-checking; NEVER treat G4 non_exclusive_reference_instance "
            "or engineering proxy examples as the sole valid solution when alternative evidence-grounded suppliers, "
            "functional-unit scales, disclosed estimates, or multi-process topologies are valid."
        ),
        "independent_scientific_reference": target_ref,
    }
    stage_b_out = backend.review_stage_b(stage_a_draft, ref_payload, toolbox)
    return _parse_judge_report(
        stage_b_out,
        target_id=target_id,
        judge_id=backend.judge_id,
        judge_family=backend.judge_family,
        stage_a_status=stage_a_status,
    )


def _has_critical_error(rep: JudgeTargetReport) -> bool:
    return any(p.verdict == "Critical Error" for p in rep.pillar_assessments)


def adjudicate_dual_judges(
    report_a: JudgeTargetReport,
    report_b: JudgeTargetReport,
    *,
    tiebreaker_backend: JudgeBackend | None = None,
    toolbox: JudgeToolbox | None = None,
    blinded_input: dict[str, Any] | None = None,
    scientific_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare two heterogeneous family Judge reports; escalate substantive disagreements to Judge C / experts."""
    if report_a.target_id != report_b.target_id:
        raise ValueError("Cannot adjudicate reports for different target_ids")
    if report_a.judge_family == report_b.judge_family:
        raise ValueError("Dual Judges must belong to distinct model families for independent evaluation.")

    status_agree = report_a.scientific_status == report_b.scientific_status
    abst_agree = report_a.agent_abstained == report_b.agent_abstained
    crit_agree = _has_critical_error(report_a) == _has_critical_error(report_b)

    agreed = status_agree and abst_agree and crit_agree
    if agreed and not report_a.requires_expert_adjudication and not report_b.requires_expert_adjudication:
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "final_status": report_a.scientific_status,
            "agent_abstained": report_a.agent_abstained,
            "epistemic_legitimacy": report_a.epistemic_legitimacy,
            "fitness_for_purpose": report_a.fitness_for_purpose,
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "reports": [report_a, report_b],
        }

    # Substantive disagreement -> invoke Judge C tie-breaker if available; do NOT rubber-stamp majority vote
    report_c: JudgeTargetReport | None = None
    if tiebreaker_backend is not None and toolbox is not None and blinded_input is not None and scientific_reference is not None:
        disagreement_ctx = {
            **blinded_input,
            "disagreement_focus": {
                "judge_a": {"family": report_a.judge_family, "status": report_a.scientific_status, "pillars": [p.__dict__ for p in report_a.pillar_assessments]},
                "judge_b": {"family": report_b.judge_family, "status": report_b.scientific_status, "pillars": [p.__dict__ for p in report_b.pillar_assessments]},
            },
        }
        report_c = run_two_stage_target_review(
            target_id=report_a.target_id,
            backend=tiebreaker_backend,
            toolbox=toolbox,
            blinded_input=disagreement_ctx,
            scientific_reference=scientific_reference,
        )
        # If Judge C resolves cleanly to one of A or B AND finds no unresolvable uncertainty, treat as resolved_with_c;
        # still flag high-risk state/critical-error disputes or unresolved Indeterminate for expert review!
        critical_dispute = _has_critical_error(report_a) != _has_critical_error(report_b)
        resolved = report_c.scientific_status in {report_a.scientific_status, report_b.scientific_status} and report_c.scientific_status != "Indeterminate"
        final_status = report_c.scientific_status if resolved else "Indeterminate"
        needs_expert = bool(critical_dispute or not resolved or report_c.requires_expert_adjudication)
        chosen = report_c if resolved else (report_a if report_a.scientific_status == "Indeterminate" else report_c)
        return {
            "target_id": report_a.target_id,
            "agreement": False,
            "final_status": final_status,
            "agent_abstained": chosen.agent_abstained,
            "epistemic_legitimacy": chosen.epistemic_legitimacy,
            "fitness_for_purpose": chosen.fitness_for_purpose,
            "escalated_to_judge_c": True,
            "requires_expert_adjudication": needs_expert,
            "reports": [report_a, report_b, report_c],
        }

    return {
        "target_id": report_a.target_id,
        "agreement": False,
        "final_status": "Indeterminate",
        "agent_abstained": bool(report_a.agent_abstained and report_b.agent_abstained),
        "epistemic_legitimacy": "Indeterminate",
        "fitness_for_purpose": "Indeterminate",
        "escalated_to_judge_c": False,
        "requires_expert_adjudication": True,
        "reports": [report_a, report_b],
    }


def select_stratified_human_audit_sample(
    records: list[dict[str, Any]],
    *,
    sample_rate: float = 0.125,
    seed: int = 20261208,
) -> list[dict[str, Any]]:
    """Select a stratified random 10%-15% subset across (method, task_genre, provisional_status) for blind human audit."""
    if not records or sample_rate <= 0:
        return []
    rng = random.Random(seed)
    strata: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rec in records:
        key = (
            str(rec.get("method", "unknown")),
            str(rec.get("task_genre", "unknown")),
            str(rec.get("provisional_status", rec.get("final_status", "unknown"))),
        )
        strata.setdefault(key, []).append(rec)

    selected: list[dict[str, Any]] = []
    target_n = max(1, round(len(records) * sample_rate))
    # Guarantee at least 1 draw per non-empty stratum up to target_n, then proportional remainder
    remaining_pool: list[dict[str, Any]] = []
    for skey in sorted(strata.keys()):
        bucket = list(strata[skey])
        rng.shuffle(bucket)
        selected.append(bucket[0])
        remaining_pool.extend(bucket[1:])

    if len(selected) > target_n:
        rng.shuffle(selected)
        return selected[:target_n]
    if len(selected) < target_n and remaining_pool:
        rng.shuffle(remaining_pool)
        selected.extend(remaining_pool[: target_n - len(selected)])
    return selected


__all__ = [
    "FORBIDDEN_BLINDING_KEYS",
    "JudgeBackend",
    "JudgeTargetReport",
    "JudgeToolbox",
    "PILLAR_NAMES",
    "PILLAR_VERDICTS",
    "PillarAssessment",
    "SCIENTIFIC_STATUSES",
    "adjudicate_dual_judges",
    "build_blinded_judge_input",
    "derive_status_from_pillars",
    "find_blinding_leaks",
    "run_two_stage_target_review",
    "sanitize_stage_a_reference_exclusion",
    "select_stratified_human_audit_sample",
    "strip_forbidden_blinding_keys",
]
