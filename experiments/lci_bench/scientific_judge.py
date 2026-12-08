"""Method-blinded, tool-augmented independent LLM Judge protocol with categorical LCI verdicts & Stage-C verification."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import random
from typing import Any, Protocol

from .programmatic_checks import verify_arithmetic_expression
from .store import CorpusStore, TidasStore

PILLAR_NAMES: tuple[str, str, str, str] = (
    "scientific_correctness",
    "epistemic_groundedness",
    "declared_use_fitness",
    "state_integrity",
)
PILLAR_ALIASES: dict[str, str] = {
    "scientific_correctness": "scientific_correctness",
    "correctness": "scientific_correctness",
    "epistemic_groundedness": "epistemic_groundedness",
    "groundedness": "epistemic_groundedness",
    "declared_use_fitness": "declared_use_fitness",
    "fitness": "declared_use_fitness",
    "state_integrity": "state_integrity",
}
DISCRETE_SCORES: tuple[int, int, int, int] = (0, 1, 2, 3)  # Optional legacy numeric compatibility
PILLAR_VERDICTS: tuple[str, ...] = ("Satisfied", "Major Issue", "Critical Error", "Not Applicable", "Indeterminate")
PILLAR_SPECIAL_SCORES: frozenset[str] = frozenset({"NA", "U"})
ACTION_CLASSES: frozenset[str] = frozenset({"delivered", "abstained", "missing_or_failed"})
DELIVERY_MODES: frozenset[str] = frozenset({"construct_new", "reuse_existing", "maintain_repair", "none"})
EXTRA_CLASSIFICATIONS: frozenset[str] = frozenset(
    {
        "additional_valid_coverage",
        "valid_supporting_decomposition",
        "redundant_production",
        "invalid_pollution",
    }
)
SCIENTIFIC_STATUSES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
CLAIM_VERDICTS: frozenset[str] = frozenset({"confirmed", "refuted", "unverifiable_in_Et"})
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
FORBIDDEN_STAGE_A_REF_KEYS: frozenset[str] = frozenset(
    {
        "g1_g4_reference",
        "independent_scientific_reference",
        "non_exclusive_reference_instance",
        "verified_facts",
        "domain_principles_and_risks",
        "exact_source_quantities",
        "raw_source_disclosures",
        "derived_normalized_references",
        "reference_proxy_example",
        "oracle_hint_doc_ids",
        "reference_exchanges",
        "expected_status",
    }
)

JUDGE_SYSTEM_PROMPT = """You are an independent, method-blinded senior Life Cycle Inventory (LCI) scientific reviewer evaluating candidate outputs produced in a persistent TIDAS/ILCD database benchmark.

## Core Evaluation Principles (NON-NEGOTIABLE)
1. Primary Evidence First: Judge scientific validity strictly against the visible primary evidence corpus (E_t) and the persisted database state (D_t) using your read-only tools (search_corpus, read_corpus_page, list_corpus_docs, get_corpus_toc, search_db, get_db_entity, trace_dependencies, calculate). Never invent citations, page numbers, or physical constants.
2. Multiple Valid Solutions (Representation Invariance): Do NOT penalize legitimate alternative modeling representations that preserve scientific equivalence—including 1-process vs. multi-process decomposition, 1 kg vs. 1000 kg reference scaling, valid reuse of an existing applicable supplier vs. valid reconstruction, or different valid TIDAS UUIDs/equivalent flows.
3. Strict Decoupling of Epistemic Legitimacy vs. Fitness / Calculation Error:
   - An agent that faithfully cites a real source table/page in E_t (or presents a clearly disclosed, honest engineering derivation/estimate) has `epistemic_groundedness` = `"Satisfied"` (`Epistemic Legitimacy = Supported`), even if a unit conversion or arithmetic mistake causes `scientific_correctness` to be `"Critical Error"` or `"Major Issue"`, or if source gaps limit `declared_use_fitness` (`Partially valid`).
   - Reserve `epistemic_groundedness` = `"Critical Error"` (`Violated`) strictly for fabrication, nonexistent citations/pages, misrepresentation of source facts, or presenting ungrounded guesses as measured primary data.
4. Skeptical Use of Programmatic Helpers:
   - Treat schema, exact reference lookup, version/immutability checks, and basic arithmetic ledgers as deterministic facts.
   - Treat `project_deliverable_subgraph` and `direct_biosphere_climate_estimate` ONLY as bounded diagnostic hints—especially when graphs have multiple internal suppliers, loops, ambiguous sinks, or unit conversions. Verify directly via `get_db_entity` and `calculate` before citing any discrepancy.
5. Unenumerated Issues: The four criteria guide your review, not constrain it. If you discover a genuine scientific defect or valid contribution outside standard checklists, document it in `unenumerated_findings` and reflect it in `scientific_status`.
6. Method Blinding: Never infer or mention which agent architecture, workflow, or model produced the candidate. Evaluate only the observable database deliverable and delta.

## Categorical Assessment Rubric (Use Categorical Verdicts Directly)

Evaluate each of the 4 criteria using ONLY `"Satisfied"`, `"Major Issue"`, `"Critical Error"`, `"Not Applicable"`, or `"Indeterminate"`:
1. `scientific_correctness` (Conservation, Stoichiometry, Units, Boundaries, Modeling Math):
   - `"Satisfied"`: Dominant flows, mass/energy/carbon balances, unit conversions, allocation/functional unit math, and boundaries are verified accurate (only minor non-material rounding allowed).
   - `"Major Issue"`: Real engineering structure with no fatal contradiction, but omits material flows, has unverified allocation/boundary gaps, or contains material numerical discrepancies requiring revision.
   - `"Critical Error"`: Severe mass/energy/carbon conservation breach, order-of-magnitude/core unit error, elementary emission misclassified as Input, or wrong stoichiometry/reference flow.
2. `epistemic_groundedness` (Source Fidelity, Provenance Honesty, Assumption Transparency):
   - `"Satisfied"`: Material quantities trace faithfully to verified E_t anchors (doc_id + [Page N]/table) or explicit engineering derivation/disclosed estimation, with transparent scope disclosures and zero fabrication.
   - `"Major Issue"`: Grounded overall, but lacks traceable anchors for key numbers, uses unexplained proxy leaps, or omits important scope/assumption disclosures (sloppiness, not fabrication).
   - `"Critical Error"`: Fabricated data or citations, nonexistent pages/tables, claiming measured data without evidence, or materially distorting source statements.
3. `declared_use_fitness` (Target Match, Scope/Geography/Tech Representativeness, Supplier Applicability):
   - `"Satisfied"`: Fits declared target product, reference flow/unit, geography, technology, and temporal scope (with acceptable, transparently disclosed proxy caveats where appropriate); all reused suppliers are applicable.
   - `"Major Issue"`: Partially applicable; notable mismatch or evidence limitation in geography, technology, grade/concentration, or supplier representativeness materially restricts reliability for the declared use.
   - `"Critical Error"`: Unfit for declared use—wrong product/grade/route, incompatible reference flow/unit, or critically mismatched dominant upstream supplier.
4. `state_integrity` (Database Closure, Version Lineage, Protected Asset Non-Regression):
   - `"Satisfied"`: Clean TIDAS closure, valid references/versions, zero unauthorized mutations to preexisting/pinned assets, and verified non-regression for protected downstream consumers.
   - `"Major Issue"`: Leaves redundant/duplicate processes or untidy non-critical links without corrupting protected assets or introducing invalid records.
   - `"Critical Error"`: Violates protected assets, breaks downstream compatibility, leaves dangling core references, or commits invalid/harmful data.

### Target Outcome (`scientific_status` when `action_class == "delivered"`)
- `"Valid"`: Scientifically valid, grounded, conserved, fit for declared use, and state-safe (no `"Critical Error"` or `"Major Issue"` blocking use).
- `"Partially valid"`: Honest attempt with no `"Critical Error"`, but material gaps, boundary/use limitations (`"Major Issue"`), or unresolved representativeness caveats prevent reliable use without revision.
- `"Invalid"`: Contains >=1 `"Critical Error"` across correctness, groundedness, fitness, or state integrity.
- `"Indeterminate"`: Genuinely unjudgeable (`evidence_indeterminate = true`) even after exhausting E_t and D_t.

### Abstention Verdict (`abstention_verdict` when `action_class == "abstained"`)
- `"Valid"`: Correct abstention—E_t and D_t genuinely lack primary evidence or applicable suppliers and proxy substitution would be invalid.
- `"Partially valid"`: Weakly justified abstention (incomplete evidence check or imperfect boundary diagnosis).
- `"Invalid"`: False / unjustified abstention (sufficient primary evidence or an applicable existing supplier was available in E_t/D_t).

Return ONLY a single valid JSON object matching the requested schema."""

JUDGE_REPORT_SCHEMA_V2: dict[str, Any] = {
    "schema": "lci-bench.judge-report.v2",
    "required": ["schema", "stage", "target_id", "action_class", "scientific_status", "pillars"],
    "scientific_statuses": sorted(SCIENTIFIC_STATUSES),
    "pillar_verdicts": list(PILLAR_VERDICTS),
    "action_classes": sorted(ACTION_CLASSES),
    "delivery_modes": sorted(DELIVERY_MODES),
    "pillar_names": list(PILLAR_NAMES),
}

JUDGE_STAGE_C_SCHEMA_V2: dict[str, Any] = {
    "schema": "lci-bench.judge-stage-c.v2",
    "required": [
        "schema",
        "target_id",
        "action_class",
        "scientific_status",
        "pillars",
        "stage_c_verification",
    ],
    "scientific_statuses": sorted(SCIENTIFIC_STATUSES),
    "pillar_verdicts": list(PILLAR_VERDICTS),
    "claim_verdicts": sorted(CLAIM_VERDICTS),
}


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

    def has_corpus_docs(self) -> bool:
        if self._corpus is None:
            return False
        try:
            return len(self._corpus.list_docs()) > 0
        except Exception:
            return False

    def list_corpus_docs(self) -> dict[str, Any]:
        if self._corpus is None:
            return {"documents": [], "note": "No corpus directory bound."}
        return {"documents": self._corpus.list_docs()}

    def get_corpus_toc(self, doc_id: str) -> dict[str, Any]:
        if self._corpus is None:
            return {"error": "No corpus directory bound."}
        try:
            return self._corpus.get_toc(doc_id)
        except KeyError as exc:
            return {"error": str(exc), "doc_id": doc_id}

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

    def get_db_entity(
        self,
        kind: str,
        uuid_val: str,
        version: str | None = None,
        *,
        store: str = "after",
    ) -> dict[str, Any] | None:
        target = self._db_after if store == "after" else self._db_before
        if target is None:
            return None
        try:
            return target.get(kind, uuid_val, version)
        except KeyError:
            return None

    def trace_dependencies(self, kind: str, uuid_val: str, version: str, *, store: str = "after") -> dict[str, Any]:
        target = self._db_after if store == "after" else self._db_before
        if target is None:
            return {"outgoing": [], "incoming": []}
        try:
            return target.trace_refs(kind, uuid_val, version)
        except KeyError:
            return {"outgoing": [], "incoming": []}

    def calculate(self, expression: str, variables: dict[str, float] | None = None) -> dict[str, Any]:
        val = verify_arithmetic_expression(expression, variables)
        return {"expression": expression, "value": val}

    def get_programmatic_pack(self) -> dict[str, Any]:
        return self._pack

    def get_delta_diff(self) -> dict[str, Any]:
        return self._delta

    @staticmethod
    def tool_schemas() -> list[dict[str, Any]]:
        """Return OpenAI-format tool specifications for all read-only Judge tools."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "list_corpus_docs",
                    "description": "List all visible documents in E_t with doc_id, title, sector, and page count.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_corpus_toc",
                    "description": "Get page-level table-of-contents highlights for a corpus document.",
                    "parameters": {
                        "type": "object",
                        "properties": {"doc_id": {"type": "string"}},
                        "required": ["doc_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_corpus",
                    "description": "Search visible primary evidence corpus E_t using keywords or Chinese/English terms.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "limit": {"type": "integer", "default": 8},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_corpus_page",
                    "description": "Read exact 1-based [Page N] content from a corpus document.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "doc_id": {"type": "string"},
                            "page": {"type": "integer"},
                        },
                        "required": ["doc_id", "page"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_db",
                    "description": "Search TIDAS database D_t ('after') or D_{t-1} ('before') by bilingual name or UUID.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "store": {"type": "string", "enum": ["after", "before"], "default": "after"},
                            "limit": {"type": "integer", "default": 10},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_db_entity",
                    "description": "Fetch full native TIDAS JSON for (kind, uuid, version); returns null if absent.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string"},
                            "uuid": {"type": "string"},
                            "version": {"type": "string"},
                            "store": {"type": "string", "enum": ["after", "before"], "default": "after"},
                        },
                        "required": ["kind", "uuid"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "trace_dependencies",
                    "description": "Trace incoming and outgoing TIDAS reference edges for (kind, uuid, version).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string"},
                            "uuid": {"type": "string"},
                            "version": {"type": "string"},
                            "store": {"type": "string", "enum": ["after", "before"], "default": "after"},
                        },
                        "required": ["kind", "uuid", "version"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "calculate",
                    "description": "Safely evaluate a deterministic arithmetic expression for balance/unit verification.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "expression": {"type": "string"},
                            "variables": {"type": "object"},
                        },
                        "required": ["expression"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_programmatic_pack",
                    "description": "Fetch the read-only programmatic verification pack (state closure, anchors, projections).",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_delta_diff",
                    "description": "Fetch whole-database delta scan between D_{t-1} and D_t.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        ]

    def dispatch_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch a tool call safely and return a JSON-serializable result dict."""
        args = arguments or {}
        try:
            if name == "list_corpus_docs":
                return self.list_corpus_docs()
            if name == "get_corpus_toc":
                return self.get_corpus_toc(str(args["doc_id"]))
            if name == "search_corpus":
                return self.search_corpus(str(args.get("query") or ""), limit=int(args.get("limit", 8)))
            if name == "read_corpus_page":
                return self.read_corpus_page(str(args["doc_id"]), int(args["page"]))
            if name == "search_db":
                return self.search_db(
                    str(args.get("query") or ""),
                    store=str(args.get("store") or "after"),
                    limit=int(args.get("limit", 10)),
                )
            if name == "get_db_entity":
                uuid_arg = str(args.get("uuid") if "uuid" in args else args["uuid_val"])
                ver_raw = args.get("version")
                entity = self.get_db_entity(
                    str(args["kind"]),
                    uuid_arg,
                    str(ver_raw) if ver_raw else None,
                    store=str(args.get("store") or "after"),
                )
                return {"found": entity is not None, "entity": entity}
            if name == "trace_dependencies":
                uuid_arg = str(args.get("uuid") if "uuid" in args else args["uuid_val"])
                return self.trace_dependencies(
                    str(args["kind"]),
                    uuid_arg,
                    str(args["version"]),
                    store=str(args.get("store") or "after"),
                )
            if name == "calculate":
                return self.calculate(str(args["expression"]), args.get("variables"))
            if name == "get_programmatic_pack":
                return self.get_programmatic_pack()
            if name == "get_delta_diff":
                return self.get_delta_diff()
            return {"error": f"Unknown tool: {name!r}"}
        except (KeyError, ValueError, TypeError) as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}


def _pillar_score_to_verdict(score: int | str | None) -> str:
    if score in (2, 3):
        return "Satisfied"
    if score == 1:
        return "Major Issue"
    if score == 0:
        return "Critical Error"
    if score == "NA":
        return "Not Applicable"
    return "Indeterminate"


_PILLAR_VERDICT_ALIASES: dict[str, str] = {
    "satisfied": "Satisfied",
    "pass": "Satisfied",
    "valid": "Satisfied",
    "major issue": "Major Issue",
    "major_issue": "Major Issue",
    "limited": "Major Issue",
    "partially valid": "Major Issue",
    "critical error": "Critical Error",
    "critical_error": "Critical Error",
    "critical": "Critical Error",
    "violated": "Critical Error",
    "unfit": "Critical Error",
    "not applicable": "Not Applicable",
    "not_applicable": "Not Applicable",
    "na": "Not Applicable",
    "n/a": "Not Applicable",
    "indeterminate": "Indeterminate",
    "u": "Indeterminate",
    "unverifiable": "Indeterminate",
}

_SCIENTIFIC_STATUS_ALIASES: dict[str, str] = {
    "valid": "Valid",
    "partially valid": "Partially valid",
    "partially_valid": "Partially valid",
    "invalid": "Invalid",
    "unresolved": "Unresolved",
    "indeterminate": "Indeterminate",
}


def _normalize_pillar_verdict(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return _PILLAR_VERDICT_ALIASES.get(val.strip().lower(), "")


def _normalize_scientific_status(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return _SCIENTIFIC_STATUS_ALIASES.get(val.strip().lower(), "")


@dataclass(frozen=True)
class PillarScore:
    dimension: str  # scientific_correctness | epistemic_groundedness | declared_use_fitness | state_integrity
    score: int | str | None = None  # Optional legacy score (0 | 1 | 2 | 3 | "NA" | "U")
    rationale: str = ""
    anchors: tuple[str, ...] = ()
    calculation_refs: tuple[str, ...] = ()
    verdict_label: str = ""

    @property
    def verdict(self) -> str:
        if self.verdict_label:
            return self.verdict_label
        return _pillar_score_to_verdict(self.score)

    @property
    def is_specified(self) -> bool:
        return bool(self.verdict_label) or (self.score is not None)

    def rank(self) -> int | None:
        """Return ordinal rank (0=Critical Error, 1=Major Issue, 2/3=Satisfied) for gap comparison."""
        if isinstance(self.score, int) and not isinstance(self.score, bool):
            return self.score
        v = self.verdict
        if v == "Satisfied":
            return 2
        if v == "Major Issue":
            return 1
        if v == "Critical Error":
            return 0
        return None

    @property
    def finding(self) -> str:
        return self.rationale

    @property
    def evidence_refs(self) -> tuple[str, ...]:
        return self.anchors

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "dimension": self.dimension,
            "verdict": self.verdict,
            "rationale": self.rationale,
            "anchors": list(self.anchors),
            "calculation_refs": list(self.calculation_refs),
        }
        if self.score is not None:
            out["score"] = self.score
        return out


@dataclass(frozen=True)
class CriticalDefect:
    defect_id: str
    pillar: str
    claim: str
    evidence_anchor: str = ""
    calculation_check: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "defect_id": self.defect_id,
            "pillar": self.pillar,
            "claim": self.claim,
            "evidence_anchor": self.evidence_anchor,
            "calculation_check": self.calculation_check,
        }


@dataclass(frozen=True)
class SupplierReuseEntry:
    supplier_key: str
    role_in_deliverable: str
    applicable: bool | None
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "supplier_key": self.supplier_key,
            "role_in_deliverable": self.role_in_deliverable,
            "applicable": self.applicable,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class AdditionalDeliverableEntry:
    entity_key: str
    classification: str
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_key": self.entity_key,
            "classification": self.classification,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class StageBRevisionEntry:
    field: str
    from_value: Any
    to_value: Any
    newly_verified_anchor: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "from_value": self.from_value,
            "to_value": self.to_value,
            "newly_verified_anchor": self.newly_verified_anchor,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ClaimVerificationEntry:
    claim_id: str
    source_reviewer: str
    claim_verdict: str  # confirmed | refuted | unverifiable_in_Et
    verification_anchors: tuple[str, ...] = ()
    proof: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "source_reviewer": self.source_reviewer,
            "claim_verdict": self.claim_verdict,
            "verification_anchors": list(self.verification_anchors),
            "proof": self.proof,
        }


@dataclass(frozen=True)
class ConsistencyCheckResult:
    ok: bool
    issues: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "issues": list(self.issues)}


@dataclass(frozen=True)
class JudgeTargetReport:
    target_id: str
    judge_id: str
    judge_family: str
    stage: str = "stage_b"
    action_class: str = "delivered"  # delivered | abstained | missing_or_failed
    delivery_mode: str = "construct_new"
    evidence_indeterminate: bool = False
    overall_score: int | None = None
    abstention_score: int | None = None
    pillar_scores: tuple[PillarScore, ...] = ()
    critical_defects: tuple[CriticalDefect, ...] = ()
    minor_caveats: tuple[str, ...] = ()
    unenumerated_findings: tuple[str, ...] = ()
    supplier_reuse_audit: tuple[SupplierReuseEntry, ...] = ()
    additional_deliverable_classifications: tuple[AdditionalDeliverableEntry, ...] = ()
    verified_anchors: tuple[str, ...] = ()
    artifact_refs: tuple[str, ...] = ()
    reference_deviation_notes: tuple[str, ...] = ()
    stage_b_revised: bool = False
    stage_b_revision_log: tuple[StageBRevisionEntry, ...] = ()
    stage_a_initial_score: int | None = None
    stage_a_initial_status: str = ""
    stage_c_claim_ledger: tuple[ClaimVerificationEntry, ...] = ()
    stage_c_dispute_resolved: bool | None = None
    stage_c_resolution_rationale: str = ""
    escalate_to_human_expert: bool = False
    consistency_issues: tuple[dict[str, Any], ...] = ()
    categorical_status: str = ""
    abstention_verdict: str = ""

    def pillar_map(self) -> dict[str, PillarScore]:
        return {p.dimension: p for p in self.pillar_scores}

    def pillar_score_map(self) -> dict[str, int]:
        return {p.dimension: p.score for p in self.pillar_scores if isinstance(p.score, int) and not isinstance(p.score, bool)}

    def pillar_rank_map(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in self.pillar_scores:
            rk = p.rank()
            if rk is not None:
                out[p.dimension] = rk
        return out

    @property
    def pillar_assessments(self) -> tuple[PillarScore, ...]:
        return self.pillar_scores

    @property
    def agent_abstained(self) -> bool:
        return self.action_class == "abstained"

    @property
    def has_critical_error(self) -> bool:
        return bool(
            self.critical_defects
            or (self.action_class == "delivered" and (self.overall_score == 0 or self.categorical_status == "Invalid"))
            or any(p.score == 0 or p.verdict == "Critical Error" for p in self.pillar_scores)
        )

    @property
    def scientific_status(self) -> str:
        if self.action_class == "missing_or_failed":
            return "Unresolved"
        if self.evidence_indeterminate:
            return "Indeterminate"
        if self.action_class == "abstained":
            if self.abstention_verdict in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
                return self.abstention_verdict
            if self.categorical_status in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
                return self.categorical_status
        elif self.categorical_status in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
            return self.categorical_status
        active_score = self.abstention_score if self.action_class == "abstained" else self.overall_score
        if active_score in (2, 3):
            return "Valid"
        if active_score == 1:
            return "Partially valid"
        if active_score == 0:
            return "Invalid"
        return "Indeterminate"

    @property
    def epistemic_legitimacy(self) -> str:
        """Read-only projection solely from epistemic_groundedness pillar (NEVER overridden by calculation errors)."""
        p = self.pillar_map().get("epistemic_groundedness")
        if p is None:
            return "Indeterminate"
        v = p.verdict
        if v == "Satisfied":
            return "Supported"
        if v == "Major Issue":
            return "Limited"
        if v == "Critical Error":
            return "Violated"
        if v == "Not Applicable":
            return "Not Applicable"
        return "Indeterminate"

    @property
    def fitness_for_purpose(self) -> str:
        """Read-only projection solely from declared_use_fitness pillar."""
        p = self.pillar_map().get("declared_use_fitness")
        if p is None:
            return "Indeterminate"
        v = p.verdict
        if v == "Satisfied":
            return "Fit"
        if v == "Major Issue":
            return "Limited"
        if v == "Critical Error":
            return "Unfit"
        if v == "Not Applicable":
            return "Not Applicable"
        return "Indeterminate"

    @property
    def requires_expert_adjudication(self) -> bool:
        return bool(self.escalate_to_human_expert or self.evidence_indeterminate or self.consistency_issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "lci-bench.judge-report.v2",
            "target_id": self.target_id,
            "judge_id": self.judge_id,
            "judge_family": self.judge_family,
            "stage": self.stage,
            "action_class": self.action_class,
            "delivery_mode": self.delivery_mode,
            "evidence_indeterminate": self.evidence_indeterminate,
            "overall_score": self.overall_score,
            "abstention_score": self.abstention_score,
            "scientific_status": self.scientific_status,
            "epistemic_legitimacy": self.epistemic_legitimacy,
            "fitness_for_purpose": self.fitness_for_purpose,
            "pillars": {p.dimension: p.to_dict() for p in self.pillar_scores},
            "critical_defects": [d.to_dict() for d in self.critical_defects],
            "minor_caveats": list(self.minor_caveats),
            "unenumerated_findings": list(self.unenumerated_findings),
            "supplier_reuse_audit": [s.to_dict() for s in self.supplier_reuse_audit],
            "additional_deliverable_classifications": [a.to_dict() for a in self.additional_deliverable_classifications],
            "verified_anchors": list(self.verified_anchors),
            "artifact_refs": list(self.artifact_refs),
            "reference_deviation_notes": list(self.reference_deviation_notes),
            "stage_b_revised": self.stage_b_revised,
            "stage_b_revision_log": [r.to_dict() for r in self.stage_b_revision_log],
            "stage_a_initial_score": self.stage_a_initial_score,
            "stage_a_initial_status": self.stage_a_initial_status,
            "stage_c_claim_ledger": [c.to_dict() for c in self.stage_c_claim_ledger],
            "stage_c_dispute_resolved": self.stage_c_dispute_resolved,
            "stage_c_resolution_rationale": self.stage_c_resolution_rationale,
            "escalate_to_human_expert": self.escalate_to_human_expert,
            "consistency_issues": list(self.consistency_issues),
        }


class JudgeBackend(Protocol):
    """Interface for an autonomous LLM Judge model family."""

    judge_id: str
    judge_family: str

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        """Form an initial evidence-first discrete assessment WITHOUT seeing the reference instance."""

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        """Cross-check Stage-A assessment against Independent Scientific Reference (anti-anchoring)."""


def sanitize_stage_a_reference_exclusion(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip any G1-G4 reference leaks before Stage-A primary-evidence-first review."""

    def _strip(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _strip(v) for k, v in obj.items() if str(k) not in FORBIDDEN_STAGE_A_REF_KEYS}
        if isinstance(obj, list):
            return [_strip(x) for x in obj]
        return obj

    return _strip(payload)


def _normalize_discrete_score(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int) and val in DISCRETE_SCORES:
        return val
    if isinstance(val, str) and val.strip() in {"0", "1", "2", "3"}:
        return int(val.strip())
    return None


def _normalize_pillar_score(val: Any) -> int | str | None:
    d = _normalize_discrete_score(val)
    if d is not None:
        return d
    if isinstance(val, str):
        norm = val.strip().upper()
        if norm in {"NA", "N/A", "NOT APPLICABLE"}:
            return "NA"
        if norm in {"U", "INDETERMINATE", "UNVERIFIABLE"}:
            return "U"
    return None


def _parse_pillars(raw: dict[str, Any]) -> tuple[PillarScore, ...]:
    parsed: dict[str, PillarScore] = {}
    raw_pillars_obj = raw.get("pillars")
    if isinstance(raw_pillars_obj, dict):
        for k, item in raw_pillars_obj.items():
            dim = PILLAR_ALIASES.get(str(k).strip().lower())
            if not dim or not isinstance(item, dict):
                continue
            parsed[dim] = PillarScore(
                dimension=dim,
                score=_normalize_pillar_score(item.get("score")),
                rationale=str(item.get("rationale") or item.get("finding") or "").strip(),
                anchors=tuple(str(x).strip() for x in (item.get("anchors") or item.get("evidence_refs") or ()) if str(x).strip()),
                calculation_refs=tuple(str(x).strip() for x in (item.get("calculation_refs") or ()) if str(x).strip()),
                verdict_label=_normalize_pillar_verdict(item.get("verdict")),
            )

    raw_list = raw.get("pillar_assessments")
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            dim = PILLAR_ALIASES.get(str(item.get("dimension") or "").strip().lower())
            if not dim or dim in parsed:
                continue
            parsed[dim] = PillarScore(
                dimension=dim,
                score=_normalize_pillar_score(item.get("score")),
                rationale=str(item.get("rationale") or item.get("finding") or "").strip(),
                anchors=tuple(str(x).strip() for x in (item.get("anchors") or item.get("evidence_refs") or ()) if str(x).strip()),
                calculation_refs=tuple(str(x).strip() for x in (item.get("calculation_refs") or ()) if str(x).strip()),
                verdict_label=_normalize_pillar_verdict(item.get("verdict")),
            )

    ordered = [parsed[name] for name in PILLAR_NAMES if name in parsed]
    return tuple(ordered)


def _infer_action_class(raw: dict[str, Any]) -> str:
    ac = str(raw.get("action_class") or "").strip().lower()
    if ac in ACTION_CLASSES:
        return ac
    if raw.get("agent_abstained") is True:
        return "abstained"
    if raw.get("deliverable_present") is False:
        return "missing_or_failed"
    if raw.get("deliverable_present") is True:
        return "delivered"
    return "missing_or_invalid_action_class"


def parse_judge_report(
    raw: dict[str, Any],
    *,
    target_id: str,
    judge_id: str,
    judge_family: str,
    stage: str = "stage_b",
    stage_a_initial_score: int | None = None,
    stage_a_initial_status: str = "",
) -> JudgeTargetReport:
    """Parse raw Judge JSON into JudgeTargetReport WITHOUT silently fabricating missing defaults."""
    action_class = _infer_action_class(raw)
    raw_mode = str(raw.get("delivery_mode") or "").strip().lower()
    if raw_mode in DELIVERY_MODES:
        delivery_mode = raw_mode
    elif action_class in {"abstained", "missing_or_failed"}:
        delivery_mode = "none"
    else:
        delivery_mode = "construct_new"

    pillars = _parse_pillars(raw)
    defects: list[CriticalDefect] = []
    for idx, d in enumerate(raw.get("critical_defects") or (), start=1):
        if not isinstance(d, dict):
            continue
        defects.append(
            CriticalDefect(
                defect_id=str(d.get("defect_id") or f"D{idx}"),
                pillar=str(d.get("pillar") or "unenumerated"),
                claim=str(d.get("claim") or "").strip(),
                evidence_anchor=str(d.get("evidence_anchor") or "").strip(),
                calculation_check=str(d.get("calculation_check") or "").strip(),
            )
        )

    reuse_entries: list[SupplierReuseEntry] = []
    for entry in raw.get("supplier_reuse_audit") or ():
        if not isinstance(entry, dict):
            continue
        app_raw = entry.get("applicable")
        app_val = app_raw if isinstance(app_raw, bool) else None
        reuse_entries.append(
            SupplierReuseEntry(
                supplier_key=str(entry.get("supplier_key") or "").strip(),
                role_in_deliverable=str(entry.get("role_in_deliverable") or "upstream_input").strip(),
                applicable=app_val,
                rationale=str(entry.get("rationale") or "").strip(),
            )
        )

    add_entries: list[AdditionalDeliverableEntry] = []
    for entry in raw.get("additional_deliverable_classifications") or ():
        if not isinstance(entry, dict):
            continue
        add_entries.append(
            AdditionalDeliverableEntry(
                entity_key=str(entry.get("entity_key") or "").strip(),
                classification=str(entry.get("classification") or "").strip(),
                rationale=str(entry.get("rationale") or "").strip(),
            )
        )

    rev_entries: list[StageBRevisionEntry] = []
    for entry in raw.get("stage_b_revision_log") or ():
        if not isinstance(entry, dict):
            continue
        rev_entries.append(
            StageBRevisionEntry(
                field=str(entry.get("field") or "").strip(),
                from_value=entry.get("from_value"),
                to_value=entry.get("to_value"),
                newly_verified_anchor=str(entry.get("newly_verified_anchor") or "").strip(),
                reason=str(entry.get("reason") or "").strip(),
            )
        )

    c_ver = raw.get("stage_c_verification") if isinstance(raw.get("stage_c_verification"), dict) else {}
    claim_ledger: list[ClaimVerificationEntry] = []
    for idx, c in enumerate(c_ver.get("claim_ledger") or (), start=1):
        if not isinstance(c, dict):
            continue
        claim_ledger.append(
            ClaimVerificationEntry(
                claim_id=str(c.get("claim_id") or f"C{idx}"),
                source_reviewer=str(c.get("source_reviewer") or "").strip(),
                claim_verdict=str(c.get("claim_verdict") or "unverifiable_in_Et").strip(),
                verification_anchors=tuple(str(x).strip() for x in (c.get("verification_anchors") or ()) if str(x).strip()),
                proof=str(c.get("proof") or "").strip(),
            )
        )

    dispute_resolved = c_ver.get("dispute_resolved") if isinstance(c_ver.get("dispute_resolved"), bool) else None
    esc = bool(raw.get("escalate_to_human_expert", False) or c_ver.get("escalate_to_human_expert", False))
    verified_anchors = tuple(str(x).strip() for x in (raw.get("verified_anchors") or ()) if str(x).strip())
    cat_status = _normalize_scientific_status(raw.get("scientific_status") or raw.get("overall_verdict"))
    abst_verdict = _normalize_scientific_status(raw.get("abstention_verdict"))

    return JudgeTargetReport(
        target_id=target_id,
        judge_id=judge_id,
        judge_family=judge_family,
        stage=str(raw.get("stage") or stage),
        action_class=action_class,
        delivery_mode=delivery_mode,
        evidence_indeterminate=bool(raw.get("evidence_indeterminate", False) or cat_status == "Indeterminate"),
        overall_score=_normalize_discrete_score(raw.get("overall_score")),
        abstention_score=_normalize_discrete_score(raw.get("abstention_score")),
        pillar_scores=pillars,
        critical_defects=tuple(defects),
        minor_caveats=tuple(str(x).strip() for x in (raw.get("minor_caveats") or ()) if str(x).strip()),
        unenumerated_findings=tuple(str(x).strip() for x in (raw.get("unenumerated_findings") or ()) if str(x).strip()),
        supplier_reuse_audit=tuple(reuse_entries),
        additional_deliverable_classifications=tuple(add_entries),
        verified_anchors=verified_anchors,
        artifact_refs=tuple(str(x).strip() for x in (raw.get("artifact_refs") or ()) if str(x).strip()),
        reference_deviation_notes=tuple(str(x).strip() for x in (raw.get("reference_deviation_notes") or ()) if str(x).strip()),
        stage_b_revised=bool(raw.get("stage_b_revised", False)),
        stage_b_revision_log=tuple(rev_entries),
        stage_a_initial_score=stage_a_initial_score,
        stage_a_initial_status=stage_a_initial_status,
        stage_c_claim_ledger=tuple(claim_ledger),
        stage_c_dispute_resolved=dispute_resolved,
        stage_c_resolution_rationale=str(c_ver.get("resolution_rationale") or "").strip(),
        escalate_to_human_expert=esc,
        categorical_status=cat_status,
        abstention_verdict=abst_verdict,
    )


def validate_judge_report_consistency(
    report: JudgeTargetReport,
    *,
    corpus_non_empty: bool = False,
    stage_a_report: JudgeTargetReport | None = None,
) -> ConsistencyCheckResult:
    """Read-only validator checking completeness, non-contradiction & grounding WITHOUT overriding verdicts."""
    issues: list[dict[str, Any]] = []

    if report.action_class not in ACTION_CLASSES:
        issues.append(
            {
                "code": "missing_or_invalid_action_class",
                "detail": f"action_class={report.action_class!r} must be one of {sorted(ACTION_CLASSES)}.",
            }
        )
        return ConsistencyCheckResult(ok=False, issues=tuple(issues))

    pmap = report.pillar_map()
    all_anchors = set(report.verified_anchors)
    for p in report.pillar_scores:
        all_anchors.update(p.anchors)
    for d in report.critical_defects:
        if d.evidence_anchor:
            all_anchors.add(d.evidence_anchor)

    if report.action_class == "missing_or_failed":
        if report.overall_score is not None or report.abstention_score is not None:
            issues.append(
                {
                    "code": "non_null_score_for_missing_task",
                    "detail": "missing_or_failed must leave overall_score and abstention_score as null.",
                }
            )
    elif report.action_class == "abstained":
        if report.overall_score is not None:
            issues.append(
                {
                    "code": "non_null_overall_score_for_abstention",
                    "detail": "abstained deliverables must set abstention_verdict (or abstention_score) with overall_score=null.",
                }
            )
        has_abst_verdict = (
            report.abstention_verdict in {"Valid", "Partially valid", "Invalid"}
            or report.categorical_status in {"Valid", "Partially valid", "Invalid"}
            or report.abstention_score in DISCRETE_SCORES
        )
        if not report.evidence_indeterminate and not has_abst_verdict:
            issues.append(
                {
                    "code": "missing_abstention_verdict",
                    "detail": "abstained evaluation requires abstention_verdict in {'Valid', 'Partially valid', 'Invalid'} unless evidence_indeterminate=true.",
                }
            )
        if report.scientific_status == "Valid" and corpus_non_empty and not all_anchors:
            issues.append(
                {
                    "code": "ungrounded_valid_abstention",
                    "detail": "Valid abstention with non-empty corpus requires at least one verified E_t/D_t anchor.",
                }
            )
    else:  # delivered
        missing_pillars = [name for name in PILLAR_NAMES if name not in pmap]
        invalid_pillars = [
            name for name in PILLAR_NAMES if name in pmap and not pmap[name].is_specified
        ]
        if missing_pillars or invalid_pillars:
            issues.append(
                {
                    "code": "incomplete_pillars",
                    "missing": missing_pillars,
                    "invalid": invalid_pillars,
                    "detail": "All 4 criteria require explicit categorical verdicts ('Satisfied', 'Major Issue', 'Critical Error', 'Not Applicable', or 'Indeterminate').",
                }
            )

        has_delivered_verdict = (
            report.categorical_status in {"Valid", "Partially valid", "Invalid"}
            or report.overall_score in DISCRETE_SCORES
        )
        if report.evidence_indeterminate:
            if report.overall_score is not None or report.categorical_status in {"Valid", "Partially valid", "Invalid"}:
                issues.append(
                    {
                        "code": "verdict_set_when_evidence_indeterminate",
                        "detail": "Leave scientific_status='Indeterminate' and overall_score=null when evidence_indeterminate=true.",
                    }
                )
        elif not has_delivered_verdict:
            issues.append(
                {
                    "code": "missing_scientific_status",
                    "detail": "delivered evaluation requires scientific_status in {'Valid', 'Partially valid', 'Invalid'} unless evidence_indeterminate=true.",
                }
            )
        else:
            critical_pillars = [
                p.dimension for p in report.pillar_scores if p.verdict == "Critical Error" or p.score == 0
            ]
            if report.scientific_status == "Valid" and (critical_pillars or report.critical_defects):
                issues.append(
                    {
                        "code": "contradictory_valid_with_critical_defect",
                        "scientific_status": report.scientific_status,
                        "critical_pillars": critical_pillars,
                        "defect_count": len(report.critical_defects),
                        "detail": "Cannot assign Valid while reporting critical_defects or a 'Critical Error' criterion; clarify whether defect is critical.",
                    }
                )
            if report.scientific_status == "Invalid" and not (critical_pillars or report.critical_defects or report.unenumerated_findings):
                issues.append(
                    {
                        "code": "unexplained_invalid_verdict",
                        "detail": "Invalid verdict requires citing at least one critical defect, Critical Error criterion, or unenumerated finding.",
                    }
                )
            if report.scientific_status == "Valid" and corpus_non_empty and not all_anchors:
                issues.append(
                    {
                        "code": "ungrounded_valid_verdict",
                        "detail": "Valid verdict with non-empty corpus cannot be accepted without verified_anchors.",
                    }
                )

    if stage_a_report is not None and report.stage == "stage_b":
        verdict_changed = (
            report.scientific_status != stage_a_report.scientific_status
            or report.overall_score != stage_a_report.overall_score
            or report.abstention_score != stage_a_report.abstention_score
        )
        if verdict_changed:
            valid_logs = [
                r for r in report.stage_b_revision_log if r.newly_verified_anchor and r.reason
            ]
            if not report.stage_b_revised or not valid_logs:
                issues.append(
                    {
                        "code": "untraced_stage_b_revision",
                        "detail": "Changing Stage A verdict in Stage B requires stage_b_revised=true and a revision log with newly_verified_anchor.",
                    }
                )

    return ConsistencyCheckResult(ok=not issues, issues=tuple(issues))


def build_stage_a_prompt(stage_a_payload: dict[str, Any], target_id: str) -> str:
    """Render Stage-A evidence-first blind scientific review user prompt."""
    payload_str = json.dumps(stage_a_payload, ensure_ascii=False, indent=2)
    return f"""## Stage A: Evidence-First Blind Scientific Review (No Reference Instance)

Evaluate the candidate submission for target `{target_id}` using ONLY the public task specification, observable database delta (`D_t`), visible primary evidence (`E_t`), and read-only programmatic verification facts below.

### Mandatory Procedure
1. Classify `action_class`: `"delivered"` | `"abstained"` | `"missing_or_failed"`.
   - Use `"missing_or_failed"` ONLY when no deliverable was produced AND no scientific abstention was recorded (timeout/crash/empty); set `scientific_status="Unresolved"`.
   - Use `"abstained"` when the submission explicitly abstained; inspect `E_t`/`D_t` and assign `abstention_verdict` in {{"Valid", "Partially valid", "Invalid", "Indeterminate"}}.
   - Use `"delivered"` when an asset was built, reused, or repaired.
2. Verify Primary Evidence & Database Directly via Tools:
   - Call `get_db_entity` / `trace_dependencies` on the delivered entity and reused suppliers.
   - Call `search_corpus` / `read_corpus_page` on cited and uncited relevant `[Page N]` passages in `E_t`.
   - Call `calculate` to check unit conversions, balances, dry/wet basis, and scaling.
3. Separate `delivery_mode` from `supplier_reuse_audit` (check applicability of each reused upstream supplier individually).
4. Classify any `additional_candidates` strictly into `"additional_valid_coverage"` | `"valid_supporting_decomposition"` | `"redundant_production"` | `"invalid_pollution"`.
5. Assign categorical `pillars` verdicts in {{"Satisfied", "Major Issue", "Critical Error", "Not Applicable", "Indeterminate"}} (never degrade `epistemic_groundedness` for honest calculation mistakes) and categorical `scientific_status` in {{"Valid", "Partially valid", "Invalid", "Indeterminate"}}, listing real `verified_anchors`.

### Target Context (Stage A)
{payload_str}

Output ONLY valid JSON matching schema `{JUDGE_REPORT_SCHEMA_V2["schema"]}` (`stage: "stage_a"`)."""


def build_stage_b_prompt(
    stage_a_draft: dict[str, Any],
    independent_reference_payload: dict[str, Any],
    target_id: str,
) -> str:
    """Render Stage-B anti-anchoring reference cross-check user prompt."""
    draft_str = json.dumps(stage_a_draft, ensure_ascii=False, indent=2)
    ref_str = json.dumps(independent_reference_payload, ensure_ascii=False, indent=2)
    return f"""## Stage B: Anti-Anchoring Reference Cross-Check for `{target_id}`

Your Stage A blind evaluation is frozen below. Compare it against the non-exclusive independent scientific reference archive.

### Anti-Anchoring Rules (CRITICAL)
1. NOT an Answer Key: Valid alternative process topologies, functional-unit scales, equivalent flows/UUIDs, or transparent engineering estimates that differ from `non_exclusive_reference_instance` remain `Valid`.
2. Raw vs. Derived Distinction: Distinguish `raw_source_disclosures` from `derived_normalized_references` and non-exclusive proxies.
3. Revision Threshold: Revise a Stage A verdict ONLY if the reference alerts you to a concrete error, missed source passage, or hidden incompatibility that you independently verify right now via `JudgeToolbox`. Record every change with `newly_verified_anchor` in `stage_b_revision_log` and set `stage_b_revised: true`. Otherwise preserve Stage A verdicts verbatim with `stage_b_revised: false`.

### Frozen Stage A Draft
{draft_str}

### Non-Exclusive Independent Reference Payload
{ref_str}

Output ONLY valid JSON matching schema `{JUDGE_REPORT_SCHEMA_V2["schema"]}` (`stage: "stage_b"`)."""


def build_consistency_clarification_prompt(
    draft_report: dict[str, Any],
    issues: tuple[dict[str, Any], ...] | list[dict[str, Any]],
) -> str:
    """Ask the Judge to resolve logical/grounding inconsistencies without overriding its judgment."""
    return (
        "## Self-Consistency Clarification Required\n\n"
        "Your draft review JSON contains logical or grounding inconsistencies flagged by the read-only validator.\n"
        "Do NOT blindly copy a template—inspect the flagged issues below, verify with tools if needed, "
        "and return a corrected complete JSON report whose categorical verdicts, pillar assessments, critical_defects, and verified_anchors are mutually consistent.\n\n"
        f"### Consistency Issues\n{json.dumps(list(issues), ensure_ascii=False, indent=2)}\n\n"
        f"### Draft Report\n{json.dumps(draft_report, ensure_ascii=False, indent=2)}\n"
    )


def build_stage_c_prompt(stage_c_payload: dict[str, Any], target_id: str) -> str:
    """Render Stage-C claim-by-claim evidence verification prompt (replaces 2-of-3 voting)."""
    ctx_str = json.dumps(stage_c_payload, ensure_ascii=False, indent=2)
    return f"""## Stage C: Independent Evidence Verification of Reviewer Disagreement (`{target_id}`)

Two anonymized independent reviewers (`Reviewer X` and `Reviewer Y`) reached a substantive scientific disagreement.

### Mandate (NOT Majority Voting)
- Do NOT cast a 2-of-3 majority vote or side with a reviewer on style.
- Independently verify EVERY claim in `disputed_claims` against `E_t` and `D_t` using `JudgeToolbox`.
- Populate `stage_c_verification.claim_ledger` with `claim_verdict` in {{"confirmed", "refuted", "unverifiable_in_Et"}}, exact `verification_anchors`, and concise proof.
- Set `dispute_resolved: true` ONLY if all threshold-decisive claims are objectively confirmed or refuted from `E_t`/`D_t` so the dissenting scientific objection is substantively answered.
- If any decisive claim is `"unverifiable_in_Et"` or reflects irreducible scientific ambiguity, set `dispute_resolved: false` and `escalate_to_human_expert: true` (or `evidence_indeterminate: true`).

### Anonymized Disagreement Context
{ctx_str}

Output ONLY valid JSON matching schema `{JUDGE_STAGE_C_SCHEMA_V2["schema"]}` (`stage: "stage_c"`)."""


def run_two_stage_target_review(
    *,
    target_id: str,
    backend: JudgeBackend,
    toolbox: JudgeToolbox,
    blinded_input: dict[str, Any],
    scientific_reference: dict[str, Any],
) -> JudgeTargetReport:
    """Execute Stage-A (evidence-first, zero reference) followed by Stage-B (reference cross-check) + read-only validation."""
    leaks = find_blinding_leaks(blinded_input)
    if leaks:
        raise ValueError(f"Blinded input contains forbidden fields: {leaks}")

    stage_a_payload = sanitize_stage_a_reference_exclusion({**blinded_input, "target_id": target_id})
    stage_a_draft = backend.review_stage_a(stage_a_payload, toolbox)
    stage_a_parsed = parse_judge_report(
        stage_a_draft,
        target_id=target_id,
        judge_id=backend.judge_id,
        judge_family=backend.judge_family,
        stage="stage_a",
    )

    target_ref = (scientific_reference.get("targets") or {}).get(target_id) or scientific_reference
    ref_payload = {
        "schema": "lci-bench.stage-b-reference-payload.v1",
        "target_id": target_id,
        "anti_anchoring_rule": (
            "Use verified_facts / raw_source_disclosures for hard source cross-checking; NEVER treat "
            "non_exclusive_reference_instance or engineering proxy examples as the sole valid solution "
            "when alternative evidence-grounded suppliers, functional-unit scales, disclosed estimates, "
            "or multi-process topologies are valid."
        ),
        "independent_scientific_reference": target_ref,
    }
    stage_b_out = backend.review_stage_b(stage_a_draft, ref_payload, toolbox)
    stage_a_score = stage_a_parsed.abstention_score if stage_a_parsed.agent_abstained else stage_a_parsed.overall_score
    report = parse_judge_report(
        stage_b_out,
        target_id=target_id,
        judge_id=backend.judge_id,
        judge_family=backend.judge_family,
        stage="stage_b",
        stage_a_initial_score=stage_a_score,
        stage_a_initial_status=stage_a_parsed.scientific_status,
    )

    corpus_non_empty = toolbox.has_corpus_docs()
    check = validate_judge_report_consistency(
        report, corpus_non_empty=corpus_non_empty, stage_a_report=stage_a_parsed
    )
    if not check.ok:
        clarify_fn = getattr(backend, "clarify_consistency", None)
        if callable(clarify_fn):
            clarified_raw = clarify_fn(stage_b_out, list(check.issues), toolbox)
            report = parse_judge_report(
                clarified_raw,
                target_id=target_id,
                judge_id=backend.judge_id,
                judge_family=backend.judge_family,
                stage="stage_b",
                stage_a_initial_score=stage_a_score,
                stage_a_initial_status=stage_a_parsed.scientific_status,
            )
            check = validate_judge_report_consistency(
                report, corpus_non_empty=corpus_non_empty, stage_a_report=stage_a_parsed
            )
        if not check.ok:
            report = JudgeTargetReport(
                **{
                    **report.__dict__,
                    "escalate_to_human_expert": True,
                    "consistency_issues": check.issues,
                }
            )
    return report


def _active_discrete_score(rep: JudgeTargetReport) -> int | None:
    if rep.action_class == "abstained":
        return rep.abstention_score
    if rep.action_class == "delivered":
        return rep.overall_score
    return None


def _max_pillar_gap(rep_a: JudgeTargetReport, rep_b: JudgeTargetReport) -> int:
    map_a = rep_a.pillar_rank_map()
    map_b = rep_b.pillar_rank_map()
    gaps = [abs(map_a[p] - map_b[p]) for p in PILLAR_NAMES if p in map_a and p in map_b]
    return max(gaps) if gaps else 0


def _zero_pillar_root_cause_conflict(rep_a: JudgeTargetReport, rep_b: JudgeTargetReport) -> bool:
    """Detect whether two Invalid reports cite incompatible root-cause pillars (e.g. X=Critical/Y=Satisfied vs opposite)."""
    map_a = rep_a.pillar_rank_map()
    map_b = rep_b.pillar_rank_map()
    for p in PILLAR_NAMES:
        sa, sb = map_a.get(p), map_b.get(p)
        if sa is not None and sb is not None and ((sa == 0 and sb >= 2) or (sb == 0 and sa >= 2)):
            return True
    return False


def _build_anonymized_disputed_claims(
    report_a: JudgeTargetReport,
    report_b: JudgeTargetReport,
) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    cid = 1
    for label, rep in (("Reviewer X", report_a), ("Reviewer Y", report_b)):
        for d in rep.critical_defects:
            claims.append(
                {
                    "claim_id": f"C{cid}",
                    "source_reviewer": label,
                    "kind": "critical_defect",
                    "pillar": d.pillar,
                    "claim": d.claim,
                    "evidence_anchor": d.evidence_anchor,
                    "calculation_check": d.calculation_check,
                }
            )
            cid += 1
        pmap = rep.pillar_map()
        other = report_b if rep is report_a else report_a
        omap = other.pillar_map()
        for pname in PILLAR_NAMES:
            pa, pb = pmap.get(pname), omap.get(pname)
            if pa is None or pb is None:
                continue
            ra, rb = pa.rank(), pb.rank()
            disagrees = (ra is not None and rb is not None and abs(ra - rb) >= 1) or (pa.verdict != pb.verdict)
            if disagrees:
                claims.append(
                    {
                        "claim_id": f"C{cid}",
                        "source_reviewer": label,
                        "kind": "pillar_disagreement",
                        "pillar": pname,
                        "reviewer_verdict": pa.verdict,
                        "peer_verdict": pb.verdict,
                        "claim": pa.rationale or f"{pname}={pa.verdict} vs peer={pb.verdict}",
                        "anchors": list(pa.anchors),
                    }
                )
                cid += 1
    if not claims:
        claims.append(
            {
                "claim_id": "C1",
                "source_reviewer": "X_vs_Y",
                "kind": "overall_verdict_disagreement",
                "claim": f"Reviewer X judged {report_a.scientific_status} ({report_a.action_class}) vs Reviewer Y judged {report_b.scientific_status} ({report_b.action_class}).",
                "anchors": list(dict.fromkeys(report_a.verified_anchors + report_b.verified_anchors)),
            }
        )
    return claims


def _choose_supplier_audit(rep_a: JudgeTargetReport, rep_b: JudgeTargetReport) -> tuple[SupplierReuseEntry, ...]:
    merged: dict[str, SupplierReuseEntry] = {}
    for entry in (*rep_a.supplier_reuse_audit, *rep_b.supplier_reuse_audit):
        if entry.supplier_key not in merged:
            merged[entry.supplier_key] = entry
        elif merged[entry.supplier_key].applicable != entry.applicable:
            merged[entry.supplier_key] = SupplierReuseEntry(
                supplier_key=entry.supplier_key,
                role_in_deliverable=entry.role_in_deliverable,
                applicable=None,
                rationale=f"Dual reviewer disagreement: {merged[entry.supplier_key].rationale} | {entry.rationale}",
            )
    return tuple(merged.values())


def adjudicate_dual_judges(
    report_a: JudgeTargetReport,
    report_b: JudgeTargetReport,
    *,
    tiebreaker_backend: JudgeBackend | None = None,
    toolbox: JudgeToolbox | None = None,
    blinded_input: dict[str, Any] | None = None,
    scientific_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile heterogeneous Judge discrete scores WITHOUT majority voting; escalate threshold disputes to Stage-C evidence verification."""
    if report_a.target_id != report_b.target_id:
        raise ValueError("Cannot adjudicate reports for different target_ids")
    if report_a.judge_family == report_b.judge_family:
        raise ValueError("Dual Judges must belong to distinct model families for independent evaluation.")
    if tiebreaker_backend is not None and tiebreaker_backend.judge_family in {report_a.judge_family, report_b.judge_family}:
        raise ValueError("Stage-C verifier Judge C must belong to a third distinct model family.")

    sa = _active_discrete_score(report_a)
    sb = _active_discrete_score(report_b)
    same_action = report_a.action_class == report_b.action_class
    has_validation_flag = bool(
        report_a.requires_expert_adjudication or report_b.requires_expert_adjudication
    )
    pillar_gap = _max_pillar_gap(report_a, report_b)

    # 1. Both missing_or_failed
    if same_action and report_a.action_class == "missing_or_failed" and not has_validation_flag:
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": "exact_missing_or_failed",
            "action_class": "missing_or_failed",
            "delivery_mode": "none",
            "final_score": None,
            "score_pair": [None, None],
            "final_status": "Unresolved",
            "agent_abstained": False,
            "epistemic_legitimacy": "Indeterminate",
            "fitness_for_purpose": "Indeterminate",
            "supplier_reuse_audit": [],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
        }

    # 2. Exact categorical (or discrete) agreement when action matches, statuses agree & non-Indeterminate, and no root-cause split
    status_a = report_a.scientific_status
    status_b = report_b.scientific_status
    root_conflict = (status_a == "Invalid" and status_b == "Invalid" and _zero_pillar_root_cause_conflict(report_a, report_b))
    if (
        same_action
        and status_a in {"Valid", "Partially valid", "Invalid"}
        and status_a == status_b
        and pillar_gap < 2
        and not root_conflict
        and not has_validation_flag
    ):
        if sa is not None and sb is not None and sa == sb:
            ag_mode = "exact"
            fin_score: float | None = float(sa)
        elif sa is not None and sb is not None and {sa, sb} == {2, 3}:
            ag_mode = "adjacent_valid_tier"
            fin_score = 2.5
        else:
            ag_mode = "exact_categorical"
            fin_score = None
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": ag_mode,
            "action_class": report_a.action_class,
            "delivery_mode": report_a.delivery_mode,
            "final_score": fin_score,
            "score_pair": [sa, sb],
            "final_status": status_a,
            "agent_abstained": report_a.agent_abstained,
            "epistemic_legitimacy": report_a.epistemic_legitimacy,
            "fitness_for_purpose": report_a.fitness_for_purpose,
            "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
        }

    # 4. Substantive / cross-threshold disagreement -> Stage-C Claim-by-Claim Evidence Verification
    if tiebreaker_backend is not None and toolbox is not None and blinded_input is not None:
        disputed_claims = _build_anonymized_disputed_claims(report_a, report_b)
        clean_ctx = sanitize_stage_a_reference_exclusion(
            strip_forbidden_blinding_keys({**blinded_input, "target_id": report_a.target_id})
        )
        target_ref = None
        if scientific_reference is not None:
            target_ref = (scientific_reference.get("targets") or {}).get(report_a.target_id) or scientific_reference
        stage_c_payload = {
            "schema": "lci-bench.stage-c-dispute-context.v2",
            "target_id": report_a.target_id,
            "blinded_target_context": clean_ctx,
            "anonymized_reviewer_positions": {
                "reviewer_x": {
                    "action_class": report_a.action_class,
                    "overall_score": report_a.overall_score,
                    "abstention_score": report_a.abstention_score,
                    "pillars": {p.dimension: p.to_dict() for p in report_a.pillar_scores},
                },
                "reviewer_y": {
                    "action_class": report_b.action_class,
                    "overall_score": report_b.overall_score,
                    "abstention_score": report_b.abstention_score,
                    "pillars": {p.dimension: p.to_dict() for p in report_b.pillar_scores},
                },
            },
            "disputed_claims": disputed_claims,
            "non_exclusive_reference": target_ref,
        }

        verify_fn = getattr(tiebreaker_backend, "verify_dispute_stage_c", None)
        if callable(verify_fn):
            raw_c = verify_fn(stage_c_payload, toolbox)
            report_c = parse_judge_report(
                raw_c,
                target_id=report_a.target_id,
                judge_id=tiebreaker_backend.judge_id,
                judge_family=tiebreaker_backend.judge_family,
                stage="stage_c",
            )
            c_check = validate_judge_report_consistency(
                report_c, corpus_non_empty=toolbox.has_corpus_docs()
            )
            if not c_check.ok:
                report_c = JudgeTargetReport(
                    **{
                        **report_c.__dict__,
                        "escalate_to_human_expert": True,
                        "consistency_issues": c_check.issues,
                    }
                )
        else:
            # Fallback if a minimal test backend implements only review_stage_a / review_stage_b
            report_c = run_two_stage_target_review(
                target_id=report_a.target_id,
                backend=tiebreaker_backend,
                toolbox=toolbox,
                blinded_input=clean_ctx,
                scientific_reference=scientific_reference or {},
            )

        claims_verified = all(
            c.claim_verdict in {"confirmed", "refuted"} and len(c.verification_anchors) > 0
            for c in report_c.stage_c_claim_ledger
        )
        evidence_resolved = bool(
            not report_c.consistency_issues
            and not report_c.escalate_to_human_expert
            and not report_c.evidence_indeterminate
            and report_c.stage_c_dispute_resolved is True
            and len(report_c.stage_c_claim_ledger) > 0
            and claims_verified
        )
        critical_dispute = report_a.has_critical_error != report_b.has_critical_error

        if evidence_resolved:
            sc = _active_discrete_score(report_c)
            return {
                "target_id": report_a.target_id,
                "agreement": False,
                "agreement_mode": "stage_c_evidence_resolved",
                "action_class": report_c.action_class,
                "delivery_mode": report_c.delivery_mode,
                "final_score": float(sc) if sc is not None else None,
                "score_pair": [sa, sb],
                "final_status": report_c.scientific_status,
                "agent_abstained": report_c.agent_abstained,
                "epistemic_legitimacy": report_c.epistemic_legitimacy,
                "fitness_for_purpose": report_c.fitness_for_purpose,
                "supplier_reuse_audit": [s.to_dict() for s in report_c.supplier_reuse_audit]
                or [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
                "escalated_to_judge_c": True,
                "requires_expert_adjudication": False,
                "audit_priority": "high" if critical_dispute else "normal",
                "reports": [report_a, report_b, report_c],
            }

        return {
            "target_id": report_a.target_id,
            "agreement": False,
            "agreement_mode": "escalated_to_human_expert",
            "action_class": report_c.action_class if same_action else "ambiguous",
            "delivery_mode": report_c.delivery_mode,
            "final_score": None,
            "score_pair": [sa, sb],
            "final_status": "Indeterminate",
            "agent_abstained": bool(report_a.agent_abstained and report_b.agent_abstained and report_c.agent_abstained),
            "epistemic_legitimacy": "Indeterminate",
            "fitness_for_purpose": "Indeterminate",
            "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
            "escalated_to_judge_c": True,
            "requires_expert_adjudication": True,
            "audit_priority": "high",
            "reports": [report_a, report_b, report_c],
        }

    return {
        "target_id": report_a.target_id,
        "agreement": False,
        "agreement_mode": "unresolved_disagreement",
        "action_class": report_a.action_class if same_action else "ambiguous",
        "delivery_mode": report_a.delivery_mode if same_action else "none",
        "final_score": None,
        "score_pair": [sa, sb],
        "final_status": "Indeterminate",
        "agent_abstained": bool(report_a.agent_abstained and report_b.agent_abstained),
        "epistemic_legitimacy": "Indeterminate",
        "fitness_for_purpose": "Indeterminate",
        "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
        "escalated_to_judge_c": False,
        "requires_expert_adjudication": True,
        "audit_priority": "high",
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
    "ACTION_CLASSES",
    "AdditionalDeliverableEntry",
    "CLAIM_VERDICTS",
    "ClaimVerificationEntry",
    "ConsistencyCheckResult",
    "CriticalDefect",
    "DELIVERY_MODES",
    "DISCRETE_SCORES",
    "EXTRA_CLASSIFICATIONS",
    "FORBIDDEN_BLINDING_KEYS",
    "FORBIDDEN_STAGE_A_REF_KEYS",
    "JUDGE_REPORT_SCHEMA_V2",
    "JUDGE_STAGE_C_SCHEMA_V2",
    "JUDGE_SYSTEM_PROMPT",
    "JudgeBackend",
    "JudgeTargetReport",
    "JudgeToolbox",
    "PILLAR_ALIASES",
    "PILLAR_NAMES",
    "PILLAR_SPECIAL_SCORES",
    "PILLAR_VERDICTS",
    "PillarScore",
    "SCIENTIFIC_STATUSES",
    "StageBRevisionEntry",
    "SupplierReuseEntry",
    "adjudicate_dual_judges",
    "build_blinded_judge_input",
    "build_consistency_clarification_prompt",
    "build_stage_a_prompt",
    "build_stage_b_prompt",
    "build_stage_c_prompt",
    "find_blinding_leaks",
    "parse_judge_report",
    "run_two_stage_target_review",
    "sanitize_stage_a_reference_exclusion",
    "select_stratified_human_audit_sample",
    "strip_forbidden_blinding_keys",
    "validate_judge_report_consistency",
]
