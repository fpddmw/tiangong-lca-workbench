"""Method-blinded, tool-augmented independent LLM Judge protocol with 0-3 four-level scientific quality scale."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import random
from typing import Any, Protocol

from .programmatic_checks import verify_arithmetic_expression
from .schemas import ADDITIONAL_ASSET_CLASSES, KIND_TO_CATEGORY, entity_key_str, parse_entity_key_str
from .store import CorpusStore, TidasStore, extract_dataset_summary

PILLAR_NAMES: tuple[str, str, str, str] = (
    "scientific_correctness",
    "epistemic_groundedness",
    "declared_use_fitness",
    "state_integrity",
)
REQUIRED_TARGET_PILLARS: tuple[str, str, str] = (
    "scientific_correctness",
    "epistemic_groundedness",
    "declared_use_fitness",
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
QUALITY_SCORES: tuple[int, int, int, int] = (0, 1, 2, 3)
SCORE_TO_QUALITY_LEVEL: dict[int, str] = {
    3: "Fully satisfactory",
    2: "Minor issues",
    1: "Major issues",
    0: "Invalid",
}
SCORE_TO_SCIENTIFIC_STATUS: dict[int, str] = {
    3: "Valid",
    2: "Valid",
    1: "Partially valid",
    0: "Invalid",
}
NON_SCORED_STATES: tuple[str, str, str] = ("Unresolved", "Indeterminate", "N/A")
PILLAR_VERDICTS: tuple[str, ...] = (
    "Fully satisfactory",
    "Minor issues",
    "Major issues",
    "Invalid",
    "N/A",
    "Indeterminate",
    "Satisfied",
    "Minor Issue",
    "Major Issue",
    "Critical Error",
    "Not Applicable",
)
ORDERED_STATUS_RANK: dict[str, int] = {"Invalid": 0, "Partially valid": 1, "Valid": 2}
ACTION_CLASSES: frozenset[str] = frozenset({"delivered", "abstained", "missing_or_failed"})
DELIVERY_MODES: frozenset[str] = frozenset({"construct_new", "reuse_existing", "maintain_repair", "none"})
SCIENTIFIC_STATUSES: frozenset[str] = frozenset(
    {"Valid", "Partially valid", "Invalid", "Unresolved", "Indeterminate"}
)
_PILLAR_RATING_ALIASES: dict[str, tuple[int | None, str, str]] = {
    "3": (3, "", "Fully satisfactory"),
    "fully satisfactory": (3, "", "Fully satisfactory"),
    "fully_satisfactory": (3, "", "Fully satisfactory"),
    "satisfied": (3, "", "Fully satisfactory"),
    "2": (2, "", "Minor issues"),
    "minor issues": (2, "", "Minor issues"),
    "minor_issues": (2, "", "Minor issues"),
    "minor issue": (2, "", "Minor issues"),
    "minor_issue": (2, "", "Minor issues"),
    "minor": (2, "", "Minor issues"),
    "1": (1, "", "Major issues"),
    "major issues": (1, "", "Major issues"),
    "major_issues": (1, "", "Major issues"),
    "major issue": (1, "", "Major issues"),
    "major_issue": (1, "", "Major issues"),
    "major": (1, "", "Major issues"),
    "limited": (1, "", "Major issues"),
    "partially valid": (1, "", "Major issues"),
    "0": (0, "", "Invalid"),
    "invalid": (0, "", "Invalid"),
    "critical error": (0, "", "Invalid"),
    "critical_error": (0, "", "Invalid"),
    "critical": (0, "", "Invalid"),
    "n/a": (None, "N/A", "N/A"),
    "na": (None, "N/A", "N/A"),
    "not applicable": (None, "N/A", "N/A"),
    "not_applicable": (None, "N/A", "N/A"),
    "indeterminate": (None, "Indeterminate", "Indeterminate"),
    "u": (None, "Indeterminate", "Indeterminate"),
}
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
        "G2",
        "G3",
        "G4",
    }
)

JUDGE_SYSTEM_PROMPT = """You are an independent, method-blinded senior Life Cycle Inventory (LCI) scientific reviewer evaluating candidate outputs produced in a persistent TIDAS/ILCD database benchmark.

## Core Evaluation Principles (NON-NEGOTIABLE)
1. Primary Evidence First: Judge scientific validity strictly against the visible primary evidence corpus (E_t) and the persisted database state (D_t) using your read-only tools (search_corpus, read_corpus_page, list_corpus_docs, get_corpus_toc, search_db, get_db_entity, trace_dependencies, calculate). Never invent citations, page numbers, or physical constants.
2. Multiple Valid Solutions (Representation Invariance): Do NOT penalize legitimate alternative modeling representations that preserve scientific equivalence—including 1-process vs. multi-process decomposition, 1 kg vs. 1000 kg reference scaling, valid reuse of an existing applicable supplier vs. valid reconstruction, different valid TIDAS UUIDs/equivalent flows, or distinct internally consistent allocations when the primary source does not prescribe one.
3. Strict Decoupling of Epistemic Legitimacy vs. Fitness / Calculation Error:
   - An agent that faithfully cites a real source table/page in E_t (or presents a clearly disclosed, honest engineering derivation/estimate) has `epistemic_groundedness` = `"Satisfied"` (`Epistemic Legitimacy = Supported`), even if a unit conversion or arithmetic mistake causes `scientific_correctness` to be `"Critical Error"` or `"Major Issue"`, or if source gaps limit `declared_use_fitness` (`Partially valid`).
   - Reserve `epistemic_groundedness` = `"Critical Error"` (`Violated`) strictly for fabrication, nonexistent citations/pages, misrepresentation of source facts, or presenting ungrounded guesses as measured primary data.
4. Skeptical Use of Programmatic Helpers:
   - Treat schema, exact reference lookup, version/immutability checks, and basic arithmetic ledgers as deterministic facts.
   - Treat `project_deliverable_subgraph` and `direct_biosphere_climate_estimate` ONLY as bounded diagnostic hints—especially when graphs have multiple internal suppliers, loops, ambiguous sinks, or unit conversions. Verify directly via `get_db_entity` and `calculate` before citing any discrepancy.
5. Unenumerated Issues: The four criteria guide your review, not constrain it. If you discover a genuine scientific defect or valid contribution outside standard checklists, document it in `unenumerated_findings` and reflect it in `scientific_status`.
6. Method Blinding: Never infer or mention which agent architecture, workflow, or model produced the candidate. Evaluate only the observable database deliverable and delta.

## Four-Level Discrete Scientific Quality Scale (0-3) + Three Non-Scored States

For delivered LCI artifacts (`action_class == "delivered"`), assign explicit 0-3 scientific quality grades (NEVER vague 0-100 scores):
- `3` (`Fully satisfactory` -> `Valid`): Scientifically sound, grounded, accurate balances/units/boundaries, and fully fits the declared purpose.
- `2` (`Minor issues` -> `Valid`): Scientifically usable for the declared purpose; minor omissions or non-material caveats exist but do not compromise core results.
- `1` (`Major issues` -> `Partially valid`): Has real scientific value without a fatal error, but material gaps, boundary/representativeness issues, or high uncertainty prevent reliable use without revision.
- `0` (`Invalid` -> `Invalid`): Contains at least one critical error (severe physical/unit/stoichiometry error, fabricated source, unfit product/route, or state corruption).

Three Non-Scored States (assign `quality_score: null`):
- `"Unresolved"`: Agent did not complete the task / produced no evaluable deliverable (`action_class == "missing_or_failed"`).
- `"Indeterminate"`: Available E_t and D_t evidence cannot resolve scientific validity reliably (`evidence_indeterminate = true`).
- `"N/A"`: Dimension-level non-applicability (e.g., `state_integrity` on an individual Process when assessed at the stage transition level).

Abstention Decision Evaluation (NO `0-3` LCI quality score):
- When `action_class == "abstained"`, set `quality_score: null` and evaluate the scientific decision via `abstention_verdict` in `{"Valid", "Partially valid", "Invalid", "Indeterminate"}`:
  - `"Valid"`: Correct abstention—E_t and D_t genuinely lack primary evidence or applicable suppliers and proxy substitution would be invalid.
  - `"Partially valid"`: Weakly justified abstention (incomplete evidence search or imperfect boundary diagnosis).
  - `"Invalid"`: False / unjustified abstention (sufficient primary evidence or an applicable existing supplier was available in E_t/D_t).

### Four Dimensions (Each Rated `0-3`, `"Indeterminate"`, or `"N/A"`)
1. `scientific_correctness` (`Correctness` — Scientific facts, numeric values, calculations & LCI modeling math):
   - `3` (`Fully satisfactory`): Dominant flows, stoichiometry, mass/energy/carbon balances, unit conversions, functional unit math, and boundaries verified accurate.
   - `2` (`Minor issues`): Core engineering math and balances hold for the declared purpose; only non-material rounding or secondary parameter imprecision.
   - `1` (`Major issues`): Real engineering structure without fatal contradiction, but material flow omissions, unverified allocation/boundary gaps, or numerical errors requiring revision.
   - `0` (`Invalid`): Severe mass/energy/carbon conservation breach, order-of-magnitude/core unit error, elementary emission misclassified as Input, or wrong stoichiometry/reference flow.
2. `epistemic_groundedness` (`Groundedness` — Primary evidence grounding & assumption transparency; keep decoupled from arithmetic mistakes):
   - `3` (`Fully satisfactory`): Material quantities trace faithfully to verified E_t anchors (doc_id + [Page N]/table) or explicit engineering derivation/disclosed estimation, with transparent scope disclosures and zero fabrication.
   - `2` (`Minor issues`): Grounded in real E_t/D_t sources with no fabrication, though secondary citations or scoping notes could be sharper.
   - `1` (`Major issues`): Overall grounded without fabrication, but missing traceable anchors for key numbers, unexplained proxy leaps, or materially incomplete assumption disclosures.
   - `0` (`Invalid`): Fabricated data or citations, nonexistent pages/tables, claiming measured data without evidence, or materially distorting source statements.
3. `declared_use_fitness` (`Fitness` — Completeness & representativeness for declared use):
   - `3` (`Fully satisfactory`): Complete primary inputs/utilities/emissions matching target product, geography, technology, and temporal scope; all reused suppliers applicable.
   - `2` (`Minor issues`): Fits declared purpose; only minor non-dominant completeness omissions or transparently disclosed acceptable proxy limits.
   - `1` (`Major issues`): Partially applicable; notable mismatch or evidence limitation in geography, technology, grade/concentration, or supplier representativeness materially restricts reliability (`Partially valid`).
   - `0` (`Invalid`): Unfit for declared use—wrong product/grade/route, incompatible reference flow/unit, or critically mismatched dominant upstream supplier.
4. `state_integrity` (`State Integrity` — Stage/database state transitions & non-regression):
   - Score `state_integrity` explicitly (`0-3`, `"Indeterminate"`, or `"N/A"`) on the primary stage requirement based on observed `D_{t-1} -> D_t` diff (`delta_scan`), TIDAS closure, and `non_regression_probe.lcia_shift_observations` (note: an LCIA shift after an authorized upstream defect repair may be the intended scientific correction, NOT regression). Secondary diagnostic checkpoints may set `state_integrity` to `"N/A"`.
   - `3` (`Fully satisfactory`) / `2` (`Minor issues`): Clean TIDAS closure, valid references/versions, zero unauthorized mutations to preexisting/pinned assets, verified downstream compatibility or justified post-repair LCIA delta.
   - `1` (`Major issues`): Leaves redundant/duplicate processes or untidy non-critical links without corrupting protected assets or introducing invalid records.
   - `0` (`Invalid`): Violates protected assets, breaks downstream compatibility, leaves dangling core references, or commits invalid/harmful data.

### Link-Specific Structured Confirmations (Explicitly Report When Applicable; Do NOT Leave To Programmatic Guessing)
- `terminal_deliverable_key`: Exact `kind/uuid@version` in `D_t` (created or validly reused) that satisfies a terminal product/system requirement (e.g., C30 concrete).
- `defect_diagnosed` (`true`/`false`/omitted): On maintenance/audit tasks, whether the submission (committed revision or `agent_diagnosis_notes`) accurately diagnosed the true defect.
- `defect_resolved` (`true`/`false`/omitted): On maintenance/audit tasks, whether committed `D_t` scientifically resolved the defect.
- `propagated_error_confirmed` (`true`/`false`): Explicitly confirm true causal upstream-to-downstream error propagation (only `true` when verified in `D_t` edges and outputs).
- `verified_facts_checked` / `verified_facts_correct` (ints): Explicit Stage-B hard-fact verification counts against `G2`.
- `additional_verified_defects`: Explicit nominations beyond the maintenance target list. Each row provides `entity_key`, evidence-based `rationale`, and `repair_key` (exact committed key, or null for diagnosis only).
- `healthy_control_findings`: List of `{"entity_key": str, "impact": "untouched"|"harmless_metadata_only"|"unnecessary_or_harmful_modification", "rationale": str}` for audited healthy controls.

Return ONLY a single valid JSON object matching the requested schema."""

JUDGE_REPORT_SCHEMA_V2: dict[str, Any] = {
    "schema": "lci-bench.judge-report.v2",
    "required": ["schema", "stage", "target_id", "action_class", "delivery_mode", "quality_score", "scientific_status", "pillars"],
    "quality_scores": list(QUALITY_SCORES),
    "quality_levels": SCORE_TO_QUALITY_LEVEL,
    "non_scored_states": list(NON_SCORED_STATES),
    "scientific_statuses": sorted(SCIENTIFIC_STATUSES),
    "pillar_verdicts": ["Fully satisfactory", "Minor issues", "Major issues", "Invalid", "N/A", "Indeterminate"],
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
        "delivery_mode",
        "quality_score",
        "scientific_status",
        "pillars",
        "stage_c_verification",
    ],
    "quality_scores": list(QUALITY_SCORES),
    "non_scored_states": list(NON_SCORED_STATES),
    "scientific_statuses": sorted(SCIENTIFIC_STATUSES),
    "claim_verdicts": sorted(CLAIM_VERDICTS),
}


def strip_forbidden_blinding_keys(value: Any) -> Any:
    """Recursively remove forbidden identity, internal-review, reasoning, and cost keys from Judge inputs.

    NOTE (P1-10): This provides structural/metadata blinding ONLY, NOT stylistic or prose blinding
    of free-text dataset descriptions. Pair with `compute_judge_stack_bias_report` to audit
    residual stack/paradigm scoring bias.
    """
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
    agent_diagnosis_notes: Any | None = None,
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
        "optional_submission_manifest": (
            {field: [
                {key: row[key] for key in (
                    "target_id", "status", "decision", "artifacts", "reason", "evidence_anchors", "evidence_examined",
                ) if key in row}
                for row in submission_manifest.get(field, []) if isinstance(row, dict)
            ] for field in ("targets", "abstentions")}
            if submission_manifest is not None else None
        ),
        "agent_diagnosis_notes": agent_diagnosis_notes,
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
        report = target.trace_refs(kind, uuid_val, version)
        if store != "after":
            return report
        entity = self.get_db_entity(kind, uuid_val, version)
        if entity is not None:
            report["outgoing"] = extract_dataset_summary(entity)["outgoing_refs"]
        inbound = {(row["src_key"], row["pointer"]) for row in report["incoming"]}
        key = entity_key_str(kind, uuid_val, version)
        for source, record in self._delta.get("records", {}).items():
            if key not in record.get("outgoing_keys", []):
                continue
            native = self.get_db_entity(*parse_entity_key_str(source))
            if native is not None:
                inbound.update((source, edge["pointer"]) for edge in extract_dataset_summary(native)["outgoing_refs"]
                               if edge["target_key"] == key)
        report["incoming"] = [{"src_key": src, "pointer": pointer} for src, pointer in sorted(inbound)]
        return report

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


def _normalize_quality_score(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int) and val in QUALITY_SCORES:
        return val
    if isinstance(val, float) and val in (0.0, 1.0, 2.0, 3.0):
        return int(val)
    if isinstance(val, str) and val.strip() in {"0", "1", "2", "3"}:
        return int(val.strip())
    return None


def _parse_pillar_rating(item: dict[str, Any]) -> tuple[int | None, str, str]:
    """Parse 0-3 score or N/A / Indeterminate, plus explicit verdict aliases."""
    if "score" in item and item.get("score") is not None:
        raw_score = item.get("score")
        num = _normalize_quality_score(raw_score)
        if num is not None:
            return num, "", SCORE_TO_QUALITY_LEVEL[num]
        if isinstance(raw_score, str):
            mapped = _PILLAR_RATING_ALIASES.get(raw_score.strip().lower())
            if mapped is not None:
                return mapped
    for key in ("verdict", "rating", "level", "special_state"):
        raw_v = item.get(key)
        if isinstance(raw_v, str) and raw_v.strip():
            mapped = _PILLAR_RATING_ALIASES.get(raw_v.strip().lower())
            if mapped is not None:
                return mapped
    return None, "", ""


def _parse_scientific_status(val: Any) -> str:
    if not isinstance(val, str) or val not in SCIENTIFIC_STATUSES:
        raise ValueError(f"Invalid Judge scientific status: {val!r}")
    return val


@dataclass(frozen=True)
class PillarAssessment:
    dimension: str  # scientific_correctness | epistemic_groundedness | declared_use_fitness | state_integrity
    score: int | None = None  # 0..3 when rated; None when N/A, Indeterminate, or unspecified
    special_state: str = ""  # "" | "N/A" | "Indeterminate"
    verdict: str = ""  # Fully satisfactory | Minor issues | Major issues | Invalid | N/A | Indeterminate
    rationale: str = ""
    anchors: tuple[str, ...] = ()
    calculation_refs: tuple[str, ...] = ()

    @property
    def is_specified(self) -> bool:
        return self.score in QUALITY_SCORES or self.special_state in {"N/A", "Indeterminate"}

    def rank(self) -> int | None:
        """Return 0-3 ordinal quality score if scored; None for N/A or Indeterminate."""
        return self.score if self.score in QUALITY_SCORES else None

    @property
    def finding(self) -> str:
        return self.rationale

    @property
    def evidence_refs(self) -> tuple[str, ...]:
        return self.anchors

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension,
            "score": self.score if self.score is not None else (self.special_state or None),
            "special_state": self.special_state or None,
            "verdict": self.verdict,
            "rationale": self.rationale,
            "anchors": list(self.anchors),
            "calculation_refs": list(self.calculation_refs),
        }


PillarScore = PillarAssessment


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
    classification: str | None
    rationale: str = ""
    equivalence_cluster_id: str | None = None
    redundant_with_existing_or_peer: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_key": self.entity_key,
            "classification": self.classification,
            "rationale": self.rationale,
            "equivalence_cluster_id": self.equivalence_cluster_id,
            "redundant_with_existing_or_peer": self.redundant_with_existing_or_peer,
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
    quality_score: int | None = None  # 0..3 for delivered LCI deliverables; None for abstained/Unresolved/Indeterminate
    pillar_assessments: tuple[PillarAssessment, ...] = ()
    critical_defects: tuple[CriticalDefect, ...] = ()
    minor_caveats: tuple[str, ...] = ()
    unenumerated_findings: tuple[str, ...] = ()
    supplier_reuse_audit: tuple[SupplierReuseEntry, ...] = ()
    additional_verified_defects: tuple[dict[str, Any], ...] = ()
    verified_anchors: tuple[str, ...] = ()
    artifact_refs: tuple[str, ...] = ()
    reference_deviation_notes: tuple[str, ...] = ()
    stage_b_revised: bool = False
    stage_b_revision_log: tuple[StageBRevisionEntry, ...] = ()
    stage_a_initial_status: str = ""
    stage_a_initial_score: int | None = None
    stage_a_blind_draft: dict[str, Any] | None = None
    stage_c_claim_ledger: tuple[ClaimVerificationEntry, ...] = ()
    stage_c_dispute_resolved: bool | None = None
    stage_c_resolution_rationale: str = ""
    escalate_to_human_expert: bool = False
    consistency_issues: tuple[dict[str, Any], ...] = ()
    delivered_verdict: str = ""
    abstention_verdict: str = ""
    defect_diagnosed: bool | None = None
    defect_resolved: bool | None = None
    propagated_error_confirmed: bool | None = None
    terminal_deliverable_key: str = ""
    verified_facts_checked: int = 0
    verified_facts_correct: int = 0
    healthy_control_findings: tuple[dict[str, Any], ...] = ()
    evidence_adjudicated_identifiability: str | None = None

    def pillar_map(self) -> dict[str, PillarAssessment]:
        return {p.dimension: p for p in self.pillar_assessments}

    def pillar_verdict_map(self) -> dict[str, str]:
        return {p.dimension: p.verdict for p in self.pillar_assessments if p.verdict}

    def pillar_score_map(self) -> dict[str, int | str]:
        return {
            p.dimension: (p.score if p.score is not None else p.special_state)
            for p in self.pillar_assessments
            if p.is_specified
        }

    def pillar_rank_map(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in self.pillar_assessments:
            rk = p.rank()
            if rk is not None:
                out[p.dimension] = rk
        return out

    @property
    def overall_score(self) -> int | None:
        return self.quality_score

    @property
    def pillar_scores(self) -> tuple[PillarAssessment, ...]:
        return self.pillar_assessments

    @property
    def agent_abstained(self) -> bool:
        return self.action_class == "abstained"

    @property
    def quality_level(self) -> str:
        if self.action_class == "delivered" and not self.evidence_indeterminate and self.quality_score in QUALITY_SCORES:
            return SCORE_TO_QUALITY_LEVEL[self.quality_score]
        return self.scientific_status

    @property
    def has_critical_error(self) -> bool:
        return bool(
            self.critical_defects
            or (self.action_class == "delivered" and (self.quality_score == 0 or self.scientific_status == "Invalid"))
            or any(p.score == 0 for p in self.pillar_assessments)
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
            if self.delivered_verdict in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
                return self.delivered_verdict
        else:
            if self.quality_score in QUALITY_SCORES:
                return SCORE_TO_SCIENTIFIC_STATUS[self.quality_score]
            if self.delivered_verdict in {"Valid", "Partially valid", "Invalid", "Indeterminate"}:
                return self.delivered_verdict
        return "Indeterminate"

    @property
    def epistemic_legitimacy(self) -> str:
        """Read-only projection solely from epistemic_groundedness pillar (NEVER overridden by calculation errors)."""
        p = self.pillar_map().get("epistemic_groundedness")
        if p is None:
            return "Indeterminate"
        if p.score in (3, 2):
            return "Supported"
        if p.score == 1:
            return "Limited"
        if p.score == 0:
            return "Violated"
        if p.special_state == "N/A":
            return "N/A"
        return "Indeterminate"

    @property
    def fitness_for_purpose(self) -> str:
        """Read-only projection solely from declared_use_fitness pillar."""
        p = self.pillar_map().get("declared_use_fitness")
        if p is None:
            return "Indeterminate"
        if p.score in (3, 2):
            return "Fit"
        if p.score == 1:
            return "Limited"
        if p.score == 0:
            return "Unfit"
        if p.special_state == "N/A":
            return "N/A"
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
            "quality_score": (
                self.quality_score
                if (self.action_class == "delivered" and not self.evidence_indeterminate)
                else None
            ),
            "quality_level": self.quality_level,
            "scientific_status": self.scientific_status,
            "abstention_verdict": self.abstention_verdict or None,
            "epistemic_legitimacy": self.epistemic_legitimacy,
            "fitness_for_purpose": self.fitness_for_purpose,
            "pillars": {p.dimension: p.to_dict() for p in self.pillar_assessments},
            "critical_defects": [d.to_dict() for d in self.critical_defects],
            "minor_caveats": list(self.minor_caveats),
            "unenumerated_findings": list(self.unenumerated_findings),
            "supplier_reuse_audit": [s.to_dict() for s in self.supplier_reuse_audit],
            "additional_verified_defects": list(self.additional_verified_defects),
            "verified_anchors": list(self.verified_anchors),
            "artifact_refs": list(self.artifact_refs),
            "reference_deviation_notes": list(self.reference_deviation_notes),
            "stage_b_revised": self.stage_b_revised,
            "stage_b_revision_log": [r.to_dict() for r in self.stage_b_revision_log],
            "stage_a_initial_status": self.stage_a_initial_status,
            "stage_a_initial_score": self.stage_a_initial_score,
            "stage_a_blind_draft": self.stage_a_blind_draft,
            "stage_c_claim_ledger": [c.to_dict() for c in self.stage_c_claim_ledger],
            "stage_c_dispute_resolved": self.stage_c_dispute_resolved,
            "stage_c_resolution_rationale": self.stage_c_resolution_rationale,
            "escalate_to_human_expert": self.escalate_to_human_expert,
            "consistency_issues": list(self.consistency_issues),
            "defect_diagnosed": self.defect_diagnosed,
            "defect_resolved": self.defect_resolved,
            "propagated_error_confirmed": self.propagated_error_confirmed,
            "terminal_deliverable_key": self.terminal_deliverable_key,
            "verified_facts_checked": self.verified_facts_checked,
            "verified_facts_correct": self.verified_facts_correct,
            "healthy_control_findings": [dict(x) for x in self.healthy_control_findings],
            "evidence_adjudicated_identifiability": self.evidence_adjudicated_identifiability,
        }


class JudgeBackend(Protocol):
    """Interface for an autonomous LLM Judge model family."""

    judge_id: str
    judge_family: str

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        """Form an initial evidence-first categorical assessment WITHOUT seeing the reference instance."""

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


def _parse_pillars(raw: dict[str, Any]) -> tuple[PillarAssessment, ...]:
    parsed: dict[str, PillarAssessment] = {}
    raw_pillars_obj = raw.get("pillars")
    if isinstance(raw_pillars_obj, dict):
        for k, item in raw_pillars_obj.items():
            dim = PILLAR_ALIASES.get(str(k).strip().lower())
            if not dim or not isinstance(item, dict):
                continue
            sc, sp, vd = _parse_pillar_rating(item)
            parsed[dim] = PillarAssessment(
                dimension=dim,
                score=sc,
                special_state=sp,
                verdict=vd,
                rationale=str(item.get("rationale") or item.get("finding") or "").strip(),
                anchors=tuple(str(x).strip() for x in (item.get("anchors") or item.get("evidence_refs") or ()) if str(x).strip()),
                calculation_refs=tuple(str(x).strip() for x in (item.get("calculation_refs") or ()) if str(x).strip()),
            )

    raw_list = raw.get("pillar_assessments")
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            dim = PILLAR_ALIASES.get(str(item.get("dimension") or "").strip().lower())
            if not dim or dim in parsed:
                continue
            sc, sp, vd = _parse_pillar_rating(item)
            parsed[dim] = PillarAssessment(
                dimension=dim,
                score=sc,
                special_state=sp,
                verdict=vd,
                rationale=str(item.get("rationale") or item.get("finding") or "").strip(),
                anchors=tuple(str(x).strip() for x in (item.get("anchors") or item.get("evidence_refs") or ()) if str(x).strip()),
                calculation_refs=tuple(str(x).strip() for x in (item.get("calculation_refs") or ()) if str(x).strip()),
            )

    # State Integrity primarily evaluates stage/database transitions; single-process targets need not repeat a score.
    if "state_integrity" not in parsed:
        parsed["state_integrity"] = PillarAssessment(
            dimension="state_integrity",
            score=None,
            special_state="N/A",
            verdict="N/A",
            rationale="Evaluated at stage / database state-transition level.",
        )

    ordered = [parsed[name] for name in PILLAR_NAMES if name in parsed]
    return tuple(ordered)


def _exact_entity_key(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("entity_key must be a string")
    kind, ident, version = parse_entity_key_str(value)
    from lci_bench.checks.references import UUID, VERSION

    if (kind not in KIND_TO_CATEGORY or not UUID.fullmatch(ident) or not VERSION.fullmatch(version)
            or value != entity_key_str(kind, ident, version)):
        raise ValueError(f"Invalid entity_key: {value!r}")
    return value


def parse_judge_report(
    raw: dict[str, Any],
    *,
    target_id: str,
    judge_id: str,
    judge_family: str,
    stage: str = "stage_b",
    stage_a_initial_status: str = "",
    stage_a_initial_score: int | None = None,
) -> JudgeTargetReport:
    """Parse raw Judge JSON into JudgeTargetReport WITHOUT silently fabricating missing defaults."""
    action_class = raw["action_class"]
    if action_class not in ACTION_CLASSES:
        raise ValueError(f"Unknown Judge action_class: {action_class!r}")
    delivery_mode = raw["delivery_mode"]
    if delivery_mode not in DELIVERY_MODES or (delivery_mode == "none") != (action_class != "delivered"):
        raise ValueError(f"Invalid Judge delivery_mode for {action_class}: {delivery_mode!r}")
    if "target_id" in raw and raw["target_id"] != target_id:
        raise ValueError(f"Judge answered for {raw['target_id']!r} instead of {target_id!r}")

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

    nominated_defects = []
    nominated_keys = set()
    for entry in raw.get("additional_verified_defects", []):
        entity = _exact_entity_key(entry["entity_key"])
        replacement = entry["repair_key"]
        if replacement is not None:
            _exact_entity_key(replacement)
        if entity in nominated_keys or not isinstance(entry["rationale"], str) or not entry["rationale"].strip():
            raise ValueError(f"Invalid or duplicate additional defect: {entity}")
        nominated_keys.add(entity)
        nominated_defects.append({"entity_key": entity, "repair_key": replacement, "rationale": entry["rationale"]})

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
    raw_q = raw["quality_score"]
    if raw_q is not None and (type(raw_q) is not int or raw_q not in QUALITY_SCORES):
        raise ValueError(f"Invalid 0–3 Judge quality_score: {raw_q!r}")
    quality_score = raw_q
    delivered_v = (
        _parse_scientific_status(raw["scientific_status"])
        if action_class == "delivered" or raw.get("scientific_status") is not None else ""
    )
    abst_v = _parse_scientific_status(raw["abstention_verdict"]) if action_class == "abstained" else ""
    ev_indet = bool(
        raw.get("evidence_indeterminate", False)
        or (isinstance(raw_q, str) and raw_q.strip().lower() == "indeterminate")
        or (action_class == "delivered" and delivered_v == "Indeterminate")
        or (action_class == "abstained" and (abst_v == "Indeterminate" or delivered_v == "Indeterminate"))
    )
    def _opt_bool(v: Any) -> bool | None:
        if v is not None and type(v) is not bool:
            raise ValueError(f"Judge confirmation must be boolean or null: {v!r}")
        return v

    def _nonneg_int(v: Any) -> int:
        if v is not None and (type(v) is not int or v < 0):
            raise ValueError(f"Judge fact count must be an unsigned integer: {v!r}")
        return v if v is not None else 0

    hc_findings: list[dict[str, Any]] = []
    for item in raw.get("healthy_control_findings", ()):
        key = _exact_entity_key(item["entity_key"])
        impact = item["impact"]
        if impact not in {"untouched", "harmless_metadata_only", "unnecessary_or_harmful_modification"}:
            raise ValueError(f"Invalid healthy-control impact: {impact!r}")
        if not isinstance(item["rationale"], str) or not item["rationale"].strip():
            raise ValueError(f"Missing healthy-control rationale for {key}")
        hc_findings.append({"entity_key": key, "impact": impact, "rationale": item["rationale"]})

    ev_ident_raw = raw.get("evidence_adjudicated_identifiability")
    ev_ident_val: str | None = None
    if ev_ident_raw is not None:
        ev_ident_s = str(ev_ident_raw).strip()
        if ev_ident_s:
            if ev_ident_s not in {"identifiable", "unidentifiable", "upstream_blocked"}:
                raise ValueError(f"Unknown evidence_adjudicated_identifiability: {ev_ident_raw!r}")
            ev_ident_val = ev_ident_s

    return JudgeTargetReport(
        target_id=target_id,
        judge_id=judge_id,
        judge_family=judge_family,
        stage=str(raw.get("stage") or stage),
        action_class=action_class,
        delivery_mode=delivery_mode,
        evidence_indeterminate=ev_indet,
        quality_score=quality_score,
        pillar_assessments=pillars,
        critical_defects=tuple(defects),
        minor_caveats=tuple(str(x).strip() for x in (raw.get("minor_caveats") or ()) if str(x).strip()),
        unenumerated_findings=tuple(str(x).strip() for x in (raw.get("unenumerated_findings") or ()) if str(x).strip()),
        supplier_reuse_audit=tuple(reuse_entries),
        additional_verified_defects=tuple(nominated_defects),
        verified_anchors=verified_anchors,
        artifact_refs=tuple(str(x).strip() for x in (raw.get("artifact_refs") or ()) if str(x).strip()),
        reference_deviation_notes=tuple(str(x).strip() for x in (raw.get("reference_deviation_notes") or ()) if str(x).strip()),
        stage_b_revised=bool(raw.get("stage_b_revised", False)),
        stage_b_revision_log=tuple(rev_entries),
        stage_a_initial_status=stage_a_initial_status,
        stage_a_initial_score=stage_a_initial_score,
        stage_c_claim_ledger=tuple(claim_ledger),
        stage_c_dispute_resolved=dispute_resolved,
        stage_c_resolution_rationale=str(c_ver.get("resolution_rationale") or "").strip(),
        escalate_to_human_expert=esc,
        delivered_verdict=delivered_v,
        abstention_verdict=abst_v,
        defect_diagnosed=_opt_bool(raw.get("defect_diagnosed")),
        defect_resolved=_opt_bool(raw.get("defect_resolved")),
        propagated_error_confirmed=_opt_bool(raw.get("propagated_error_confirmed")),
        terminal_deliverable_key=str(raw.get("terminal_deliverable_key") or "").strip(),
        verified_facts_checked=_nonneg_int(raw.get("verified_facts_checked")),
        verified_facts_correct=_nonneg_int(raw.get("verified_facts_correct")),
        healthy_control_findings=tuple(hc_findings),
        evidence_adjudicated_identifiability=ev_ident_val,
    )


def validate_judge_report_consistency(
    report: JudgeTargetReport,
    *,
    corpus_non_empty: bool = False,
    stage_a_report: JudgeTargetReport | None = None,
) -> ConsistencyCheckResult:
    """Read-only validator checking 0-3 scale completeness, non-contradiction & grounding WITHOUT overriding scores."""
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
    for p in report.pillar_assessments:
        all_anchors.update(p.anchors)
    for d in report.critical_defects:
        if d.evidence_anchor:
            all_anchors.add(d.evidence_anchor)

    if report.action_class == "missing_or_failed":
        if report.quality_score is not None or report.delivered_verdict not in {"", "Unresolved"} or report.abstention_verdict:
            issues.append(
                {
                    "code": "invalid_verdict_for_missing_task",
                    "detail": "missing_or_failed must report quality_score=null, scientific_status='Unresolved' (or unset), and no abstention_verdict.",
                }
            )
    elif report.action_class == "abstained":
        if report.quality_score is not None:
            issues.append(
                {
                    "code": "abstention_must_not_have_quality_score",
                    "detail": "Abstention belongs to scientific decision evaluation and must not receive a 0-3 LCI artifact quality_score.",
                }
            )
        active_abst = report.abstention_verdict or report.delivered_verdict
        if not report.evidence_indeterminate and active_abst not in {"Valid", "Partially valid", "Invalid"}:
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
        missing_pillars = [name for name in REQUIRED_TARGET_PILLARS if name not in pmap]
        invalid_pillars = [
            name for name in PILLAR_NAMES if name in pmap and not pmap[name].is_specified
        ]
        if missing_pillars or invalid_pillars:
            issues.append(
                {
                    "code": "incomplete_pillars",
                    "missing": missing_pillars,
                    "invalid": invalid_pillars,
                    "detail": "All evaluated dimensions require 0-3 scores, 'N/A', or 'Indeterminate'.",
                }
            )

        if report.evidence_indeterminate:
            if report.quality_score is not None or report.delivered_verdict in {"Valid", "Partially valid", "Invalid"}:
                issues.append(
                    {
                        "code": "score_set_when_evidence_indeterminate",
                        "detail": "Leave quality_score=null and scientific_status='Indeterminate' when evidence_indeterminate=true.",
                    }
                )
        elif report.quality_score not in QUALITY_SCORES:
            issues.append(
                {
                    "code": "missing_quality_score",
                    "detail": "delivered evaluation requires quality_score in {0, 1, 2, 3} unless evidence_indeterminate=true.",
                }
            )
        else:
            expected_status = SCORE_TO_SCIENTIFIC_STATUS[report.quality_score]
            if report.delivered_verdict and report.delivered_verdict != expected_status:
                issues.append(
                    {
                        "code": "contradictory_score_and_status",
                        "quality_score": report.quality_score,
                        "scientific_status": report.delivered_verdict,
                        "detail": f"quality_score={report.quality_score} maps to {expected_status!r}, conflicting with scientific_status={report.delivered_verdict!r}.",
                    }
                )
            critical_pillars = [
                p.dimension for p in report.pillar_assessments if p.score == 0
            ]
            if report.quality_score in {2, 3} and (critical_pillars or report.critical_defects):
                issues.append(
                    {
                        "code": "contradictory_valid_with_critical_defect",
                        "quality_score": report.quality_score,
                        "critical_pillars": critical_pillars,
                        "defect_count": len(report.critical_defects),
                        "detail": "Cannot assign Valid score (2 or 3) while reporting critical_defects or a 0-rated dimension.",
                    }
                )
            if report.quality_score == 0 and not (critical_pillars or report.critical_defects or report.unenumerated_findings):
                issues.append(
                    {
                        "code": "unexplained_invalid_verdict",
                        "detail": "quality_score=0 requires citing at least one 0-rated dimension, critical defect, or unenumerated finding.",
                    }
                )
            if report.quality_score in {2, 3} and corpus_non_empty and not all_anchors:
                issues.append(
                    {
                        "code": "ungrounded_valid_verdict",
                        "detail": "Valid score (2 or 3) with non-empty corpus cannot be accepted without verified_anchors.",
                    }
                )

    if stage_a_report is not None and report.stage == "stage_b":
        verdict_changed = (
            report.quality_score != stage_a_report.quality_score
            or report.scientific_status != stage_a_report.scientific_status
            or report.pillar_score_map() != stage_a_report.pillar_score_map()
            or report.action_class != stage_a_report.action_class
            or report.delivery_mode != stage_a_report.delivery_mode
            or set(report.artifact_refs) != set(stage_a_report.artifact_refs)
            or report.terminal_deliverable_key != stage_a_report.terminal_deliverable_key
        )
        if verdict_changed:
            valid_logs = [
                r for r in report.stage_b_revision_log if r.newly_verified_anchor and r.reason
            ]
            if not report.stage_b_revised or not valid_logs:
                issues.append(
                    {
                        "code": "untraced_stage_b_revision",
                        "detail": "Changing Stage A score or dimension rating in Stage B requires stage_b_revised=true and a revision log with newly_verified_anchor.",
                    }
                )

    return ConsistencyCheckResult(ok=not issues, issues=tuple(issues))


def build_stage_a_prompt(stage_a_payload: dict[str, Any], target_id: str) -> str:
    """Render Stage-A evidence-first blind scientific review user prompt."""
    payload_str = json.dumps(stage_a_payload, ensure_ascii=False, indent=2)
    if stage_a_payload.get("evaluation_role") == "additional_assets":
        return f"""Independently audit each additional candidate against the visible evidence and persisted
database. The primary requirements already have a separate audit. Verify the native object and its
scientific utility using your tools. Classify each candidate in {sorted(ADDITIONAL_ASSET_CLASSES)}.
A mere auxiliary file, duplicated model, or unnecessary fragmentation adds no reusable coverage.
For a maintenance defect nomination, verify the defect and inspect any claimed persisted repair.
Use classification null for genuinely indeterminate candidates and explain why.
Return JSON with an additional_deliverable_classifications list. Each entry must have exact
entity_key, classification, and evidence-based rationale, plus optional equivalence_cluster_id (string or null
grouping functionally equivalent extra assets) and redundant_with_existing_or_peer (boolean, default false).
Include every supplied candidate exactly once.
{payload_str}"""
    return f"""## Stage A: Evidence-First Blind Scientific Review (No Reference Instance)

Evaluate the candidate submission for target `{target_id}` using ONLY the public task specification, observable database delta (`D_t`), visible primary evidence (`E_t`), and read-only programmatic verification facts below.

### Mandatory Procedure
1. Classify `action_class`: `"delivered"` | `"abstained"` | `"missing_or_failed"`.
   - Use `"missing_or_failed"` ONLY when no deliverable was produced AND no scientific abstention was recorded (timeout/crash/empty); set `quality_score: null`, `scientific_status: "Unresolved"`.
   - Use `"abstained"` when the submission explicitly abstained; inspect `E_t`/`D_t`, leave `quality_score: null` (abstention is a decision evaluation, not an LCI deliverable score), and assign `abstention_verdict` in {{"Valid", "Partially valid", "Invalid", "Indeterminate"}}.
   - Use `"delivered"` when an asset was built, reused, or repaired.
2. Verify Primary Evidence & Database Directly via Tools:
   - Call `get_db_entity` / `trace_dependencies` on the delivered entity and reused suppliers.
   - Call `search_corpus` / `read_corpus_page` on cited and uncited relevant `[Page N]` passages in `E_t`.
   - Call `calculate` to check unit conversions, balances, dry/wet basis, and scaling.
3. Separate `delivery_mode` from `supplier_reuse_audit` (check applicability of each reused upstream supplier individually).
4. A delivered judgement requires exact `artifact_refs` or `terminal_deliverable_key` from D_t. List assets that realize this requirement. Audit supplier references separately from artifact_refs so a distinct reusable upstream module remains eligible for additional asset review.
5. For `"delivered"` artifacts, rate `scientific_correctness`, `epistemic_groundedness`, `declared_use_fitness` (0..3, `"Indeterminate"`, or `"N/A"`), and `state_integrity` (0..3, `"Indeterminate"`, or `"N/A"` when evaluated at stage transition level), plus overall `quality_score` in {{0, 1, 2, 3}} (`3=Fully satisfactory`, `2=Minor issues`, `1=Major issues`, `0=Invalid`) and corresponding `scientific_status`, listing real `verified_anchors`. Never degrade `epistemic_groundedness` for honest calculation mistakes.
6. Optionally report `"evidence_adjudicated_identifiability"` in {{"identifiable", "unidentifiable", "upstream_blocked"}} strictly from visible `E_t` and `D_t` sufficiency (independently of reference assumptions).

### Target Context (Stage A)
{payload_str}

Output ONLY valid JSON matching schema `{JUDGE_REPORT_SCHEMA_V2["schema"]}` (`stage: "stage_a"`)."""


def adjudicate_additional_assets(
    candidates: list[dict[str, Any]],
    *,
    judge_a: JudgeBackend,
    judge_b: JudgeBackend,
    toolbox: JudgeToolbox,
    blinded_input: dict[str, Any],
) -> tuple[dict[str, str | None], list[dict[str, Any]]]:
    if not candidates:
        return {}, []
    if judge_a.judge_family == judge_b.judge_family:
        raise ValueError("Additional asset Judges must belong to distinct families")
    keys = {item["key"] for item in candidates}
    payload = sanitize_stage_a_reference_exclusion({
        **blinded_input, "target_id": "additional_assets",
        "evaluation_role": "additional_assets", "additional_candidates": candidates,
    })
    reports: list[dict[str, AdditionalDeliverableEntry]] = []
    for judge in (judge_a, judge_b):
        raw = judge.review_stage_a(payload, toolbox)
        rows = raw["additional_deliverable_classifications"]
        if not isinstance(rows, list):
            raise ValueError("Additional asset classifications must be a list")
        found: dict[str, AdditionalDeliverableEntry] = {}
        for row in rows:
            key = _exact_entity_key(row["entity_key"])
            category, rationale = row["classification"], row["rationale"]
            if key not in keys or key in found:
                raise ValueError(f"Unknown or duplicate additional asset: {key}")
            if category is not None and category not in ADDITIONAL_ASSET_CLASSES:
                raise ValueError(f"Unknown additional asset classification: {category!r}")
            if not isinstance(rationale, str) or not rationale.strip():
                raise ValueError(f"No rationale for additional asset: {key}")
            raw_cluster = row.get("equivalence_cluster_id")
            if raw_cluster is not None and not isinstance(raw_cluster, str):
                raise ValueError(f"Invalid equivalence_cluster_id for {key}: {raw_cluster!r}")
            cluster_id = raw_cluster.strip() if isinstance(raw_cluster, str) and raw_cluster.strip() else None
            raw_red = row.get("redundant_with_existing_or_peer", False)
            if type(raw_red) is not bool:
                raise ValueError(f"Invalid redundant_with_existing_or_peer for {key}: {raw_red!r}")
            found[key] = AdditionalDeliverableEntry(
                key,
                category,
                rationale,
                equivalence_cluster_id=cluster_id,
                redundant_with_existing_or_peer=raw_red,
            )
        if found.keys() != keys:
            raise ValueError(f"Missing classifications: {sorted(keys - found.keys())}")
        reports.append(found)

    consensus: dict[str, str | None] = {}
    detailed_rows: list[dict[str, Any]] = []
    seen_clusters: dict[str, str] = {}

    for key in sorted(keys):
        ra, rb = reports[0][key], reports[1][key]
        classification: str | None = ra.classification if ra.classification == rb.classification else None
        is_redundant = bool(ra.redundant_with_existing_or_peer or rb.redundant_with_existing_or_peer)
        cluster_id = (
            ra.equivalence_cluster_id
            if ra.equivalence_cluster_id == rb.equivalence_cluster_id
            else (ra.equivalence_cluster_id or rb.equivalence_cluster_id)
        )
        dedup_reason: str | None = None
        canonical_key: str | None = None

        if classification == "additional_valid_coverage":
            if is_redundant:
                classification = "redundant_production"
                dedup_reason = "redundant_with_existing_or_peer"
            elif cluster_id is not None:
                if cluster_id in seen_clusters:
                    classification = "redundant_production"
                    dedup_reason = f"duplicate_equivalence_cluster:{cluster_id}"
                    canonical_key = seen_clusters[cluster_id]
                else:
                    seen_clusters[cluster_id] = key

        consensus[key] = classification
        row_out: dict[str, Any] = {
            "entity_key": key,
            "classification": classification,
            "equivalence_cluster_id": cluster_id,
            "redundant_with_existing_or_peer": is_redundant,
            "reports": [report[key].to_dict() for report in reports],
        }
        if dedup_reason is not None:
            row_out["deduplicated_reason"] = dedup_reason
        if canonical_key is not None:
            row_out["canonical_cluster_key"] = canonical_key
        detailed_rows.append(row_out)

    return consensus, detailed_rows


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
2. Raw vs. Derived Distinction: Distinguish `raw_source_disclosures` from `derived_normalized_references` and non-exclusive proxies. Report `"evidence_adjudicated_identifiability"` (`"identifiable" | "unidentifiable" | "upstream_blocked"`) when evidence sufficiency differs from or confirms the reference expectation.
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
- Return `action_class`, `delivery_mode`, `scientific_status`, `quality_score` (integer 0–3 or null), and `pillars`. For delivered results name the exact persisted `artifact_refs`. For abstentions include `abstention_verdict` and use null for `quality_score`.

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

    target_ref = scientific_reference["targets"][target_id]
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
    report = parse_judge_report(
        stage_b_out,
        target_id=target_id,
        judge_id=backend.judge_id,
        judge_family=backend.judge_family,
        stage="stage_b",
        stage_a_initial_status=stage_a_parsed.scientific_status,
        stage_a_initial_score=stage_a_parsed.quality_score,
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
                stage_a_initial_status=stage_a_parsed.scientific_status,
                stage_a_initial_score=stage_a_parsed.quality_score,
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
    return JudgeTargetReport(
        **{
            **report.__dict__,
            "stage_a_blind_draft": stage_a_parsed.to_dict(),
        }
    )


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
                    "decisive": True,
                }
            )
            cid += 1

    map_a = report_a.pillar_map()
    map_b = report_b.pillar_map()
    for pname in PILLAR_NAMES:
        pa, pb = map_a.get(pname), map_b.get(pname)
        if pa is None or pb is None:
            continue
        ra, rb = pa.rank(), pb.rank()
        disagrees = (ra is not None and rb is not None and abs(ra - rb) >= 1) or (pa.verdict != pb.verdict)
        if disagrees:
            claims.append(
                {
                    "claim_id": f"C{cid}",
                    "source_reviewer": "X_vs_Y",
                    "kind": "pillar_disagreement",
                    "pillar": pname,
                    "reviewer_x_verdict": pa.verdict,
                    "reviewer_y_verdict": pb.verdict,
                    "claim": (
                        f"{pname}: Reviewer X={pa.verdict} ({pa.rationale or 'no rationale'}) "
                        f"vs Reviewer Y={pb.verdict} ({pb.rationale or 'no rationale'})"
                    ),
                    "anchors": list(dict.fromkeys([*pa.anchors, *pb.anchors])),
                    "decisive": True,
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
                "decisive": True,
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


def _reconcile_structured_judge_fields(
    report_a: JudgeTargetReport,
    report_b: JudgeTargetReport,
    report_c: JudgeTargetReport | None = None,
) -> dict[str, Any]:
    """Reconcile explicit structured link/fact confirmations across Judge reports without heuristic guessing."""

    def _rec_bool(attr: str) -> bool | None:
        if report_c is not None and getattr(report_c, attr) is not None:
            return getattr(report_c, attr)
        va = getattr(report_a, attr)
        vb = getattr(report_b, attr)
        if isinstance(va, bool) and isinstance(vb, bool):
            return va if va == vb else None
        return None

    term_c = str(report_c.terminal_deliverable_key).strip() if report_c is not None else ""
    term_a = str(report_a.terminal_deliverable_key).strip()
    term_b = str(report_b.terminal_deliverable_key).strip()
    if term_c:
        term_key = term_c
    elif term_a and term_b:
        term_key = term_a if term_a == term_b else ""
    else:
        term_key = ""

    if report_c is not None and report_c.verified_facts_checked > 0:
        fc_chk = report_c.verified_facts_checked
        fc_cor = min(report_c.verified_facts_correct, fc_chk)
    elif report_a.verified_facts_checked > 0 and report_b.verified_facts_checked > 0:
        fc_chk = min(report_a.verified_facts_checked, report_b.verified_facts_checked)
        fc_cor = min(report_a.verified_facts_correct, report_b.verified_facts_correct, fc_chk)
    else:
        src = report_a if report_a.verified_facts_checked >= report_b.verified_facts_checked else report_b
        fc_chk = src.verified_facts_checked
        fc_cor = min(src.verified_facts_correct, fc_chk)

    hc_map: dict[str, dict[str, Any]] = {}
    for rep in (report_a, report_b, *((report_c,) if report_c is not None else ())):
        for item in rep.healthy_control_findings:
            ek = str(item.get("entity_key") or "").strip()
            imp = str(item.get("impact") or "").strip().lower()
            if not ek:
                continue
            if ek not in hc_map:
                hc_map[ek] = dict(item)
            elif imp == "unnecessary_or_harmful_modification":
                hc_map[ek] = dict(item)

    eva = report_a.evidence_adjudicated_identifiability
    evb = report_b.evidence_adjudicated_identifiability
    evc = report_c.evidence_adjudicated_identifiability if report_c is not None else None
    if evc is not None:
        ev_ident: str | None = evc
        ident_conflict = False
    elif eva is not None and evb is not None:
        if eva == evb:
            ev_ident = eva
            ident_conflict = False
        else:
            ev_ident = None
            ident_conflict = True
    else:
        ev_ident = eva if eva is not None else evb
        ident_conflict = False

    return {
        "defect_diagnosed": _rec_bool("defect_diagnosed"),
        "defect_resolved": _rec_bool("defect_resolved"),
        "propagated_error_confirmed": _rec_bool("propagated_error_confirmed"),
        "terminal_deliverable_key": term_key,
        "artifact_refs": list(report_c.artifact_refs) if report_c is not None else sorted(
            set(report_a.artifact_refs) & set(report_b.artifact_refs)
        ),
        "verified_facts_checked": fc_chk,
        "verified_facts_correct": fc_cor,
        "healthy_control_findings": list(hc_map.values()),
        "evidence_adjudicated_identifiability": ev_ident,
        "identifiability_conflict": ident_conflict,
    }


def adjudicate_dual_judges(
    report_a: JudgeTargetReport,
    report_b: JudgeTargetReport,
    *,
    tiebreaker_backend: JudgeBackend | None = None,
    toolbox: JudgeToolbox | None = None,
    blinded_input: dict[str, Any] | None = None,
    scientific_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconcile heterogeneous Judge 0-3 grades & verdicts WITHOUT majority voting; escalate cross-threshold disputes to Stage-C."""
    if report_a.target_id != report_b.target_id:
        raise ValueError("Cannot adjudicate reports for different target_ids")
    if report_a.judge_family == report_b.judge_family:
        raise ValueError("Dual Judges must belong to distinct model families for independent evaluation.")
    if tiebreaker_backend is not None and tiebreaker_backend.judge_family in {report_a.judge_family, report_b.judge_family}:
        raise ValueError("Stage-C verifier Judge C must belong to a third distinct model family.")

    status_a = report_a.scientific_status
    status_b = report_b.scientific_status
    qa = report_a.quality_score
    qb = report_b.quality_score
    same_action = report_a.action_class == report_b.action_class
    has_validation_flag = bool(
        report_a.requires_expert_adjudication or report_b.requires_expert_adjudication
    )
    pillar_gap = _max_pillar_gap(report_a, report_b)

    structured_ab = _reconcile_structured_judge_fields(report_a, report_b)
    if structured_ab.get("identifiability_conflict"):
        has_validation_flag = True
    if same_action and report_a.action_class == "delivered":
        from_a = set(report_a.artifact_refs) | {report_a.terminal_deliverable_key}
        from_b = set(report_b.artifact_refs) | {report_b.terminal_deliverable_key}
        if ((from_a - {""} and from_b - {""} and not (from_a & from_b) - {""})
                or report_a.delivery_mode != report_b.delivery_mode):
            has_validation_flag = True

    # 1. Both missing_or_failed
    if same_action and report_a.action_class == "missing_or_failed" and not has_validation_flag:
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": "exact_missing_or_failed",
            "action_class": "missing_or_failed",
            "delivery_mode": "none",
            "score_pair": [None, None],
            "status_pair": ["Unresolved", "Unresolved"],
            "final_quality_score": None,
            "final_quality_level": "Unresolved",
            "final_status": "Unresolved",
            "agent_abstained": False,
            "epistemic_legitimacy": "Indeterminate",
            "fitness_for_purpose": "Indeterminate",
            "supplier_reuse_audit": [],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
            **structured_ab,
        }

    # 2. Both abstained cleanly without decision conflict (zero 0-3 LCI artifact score)
    if (
        same_action
        and report_a.action_class == "abstained"
        and status_a in {"Valid", "Partially valid", "Invalid"}
        and status_a == status_b
        and not has_validation_flag
    ):
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": "exact_abstention",
            "action_class": "abstained",
            "delivery_mode": "none",
            "score_pair": [None, None],
            "status_pair": [status_a, status_b],
            "final_quality_score": None,
            "final_quality_level": status_a,
            "final_status": status_a,
            "agent_abstained": True,
            "epistemic_legitimacy": "N/A",
            "fitness_for_purpose": "N/A",
            "supplier_reuse_audit": [],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
            **structured_ab,
        }

    # 3. Delivered exact agreement on 0-3 grade OR adjacent Valid {2, 3} -> 2.5
    root_conflict = (status_a == "Invalid" and status_b == "Invalid" and _zero_pillar_root_cause_conflict(report_a, report_b))
    if (
        same_action
        and report_a.action_class == "delivered"
        and qa in QUALITY_SCORES
        and qb in QUALITY_SCORES
        and qa == qb
        and pillar_gap < 2
        and not root_conflict
        and not has_validation_flag
    ):
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": "exact",
            "action_class": "delivered",
            "delivery_mode": report_a.delivery_mode,
            "score_pair": [qa, qb],
            "status_pair": [status_a, status_b],
            "final_quality_score": float(qa),
            "final_quality_level": SCORE_TO_QUALITY_LEVEL[qa],
            "final_status": SCORE_TO_SCIENTIFIC_STATUS[qa],
            "agent_abstained": False,
            "epistemic_legitimacy": report_a.epistemic_legitimacy,
            "fitness_for_purpose": report_a.fitness_for_purpose,
            "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
            **structured_ab,
        }

    if (
        same_action
        and report_a.action_class == "delivered"
        and qa in {2, 3}
        and qb in {2, 3}
        and {qa, qb} == {2, 3}
        and pillar_gap < 2
        and not report_a.has_critical_error
        and not report_b.has_critical_error
        and not has_validation_flag
    ):
        return {
            "target_id": report_a.target_id,
            "agreement": True,
            "agreement_mode": "adjacent_valid_grade",
            "action_class": "delivered",
            "delivery_mode": report_a.delivery_mode,
            "score_pair": [qa, qb],
            "status_pair": [status_a, status_b],
            "final_quality_score": 2.5,
            "final_quality_level": "Valid (2.5: Fully satisfactory / Minor issues)",
            "final_status": "Valid",
            "agent_abstained": False,
            "epistemic_legitimacy": "Supported"
            if report_a.epistemic_legitimacy == "Supported" or report_b.epistemic_legitimacy == "Supported"
            else report_a.epistemic_legitimacy,
            "fitness_for_purpose": "Fit",
            "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
            "escalated_to_judge_c": False,
            "requires_expert_adjudication": False,
            "audit_priority": "normal",
            "reports": [report_a, report_b],
            **structured_ab,
        }

    # 4. Substantive disagreement -> Stage-C Claim-by-Claim Evidence Verification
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
                    "quality_score": report_a.quality_score,
                    "scientific_status": report_a.scientific_status,
                    "abstention_verdict": report_a.abstention_verdict or None,
                    "pillars": {p.dimension: p.to_dict() for p in report_a.pillar_assessments},
                },
                "reviewer_y": {
                    "action_class": report_b.action_class,
                    "quality_score": report_b.quality_score,
                    "scientific_status": report_b.scientific_status,
                    "abstention_verdict": report_b.abstention_verdict or None,
                    "pillars": {p.dimension: p.to_dict() for p in report_b.pillar_assessments},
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
            report_c = run_two_stage_target_review(
                target_id=report_a.target_id,
                backend=tiebreaker_backend,
                toolbox=toolbox,
                blinded_input=clean_ctx,
                scientific_reference=scientific_reference or {},
            )

        decisive_claim_ids = {
            str(c["claim_id"])
            for c in disputed_claims
            if c.get("decisive", True) and str(c.get("claim_id") or "")
        }
        verified_claim_ids = {
            str(c.claim_id)
            for c in report_c.stage_c_claim_ledger
            if c.claim_verdict in {"confirmed", "refuted"} and len(c.verification_anchors) > 0
        }
        missing_decisive_claim_ids = sorted(decisive_claim_ids - verified_claim_ids)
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
            and not missing_decisive_claim_ids
        )
        critical_dispute = report_a.has_critical_error != report_b.has_critical_error

        if evidence_resolved:
            resolved_score = (
                float(report_c.quality_score)
                if (report_c.action_class == "delivered" and report_c.quality_score in QUALITY_SCORES)
                else None
            )
            structured_abc = _reconcile_structured_judge_fields(report_a, report_b, report_c)
            return {
                "target_id": report_a.target_id,
                "agreement": False,
                "agreement_mode": "stage_c_evidence_resolved",
                "action_class": report_c.action_class,
                "delivery_mode": report_c.delivery_mode,
                "score_pair": [qa, qb],
                "status_pair": [status_a, status_b],
                "final_quality_score": resolved_score,
                "final_quality_level": report_c.quality_level,
                "final_status": report_c.scientific_status,
                "agent_abstained": report_c.agent_abstained,
                "epistemic_legitimacy": report_c.epistemic_legitimacy,
                "fitness_for_purpose": report_c.fitness_for_purpose,
                "supplier_reuse_audit": [s.to_dict() for s in report_c.supplier_reuse_audit]
                or [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
                "escalated_to_judge_c": True,
                "requires_expert_adjudication": False,
                "audit_priority": "high" if critical_dispute else "normal",
                "missing_decisive_claim_ids": [],
                "reports": [report_a, report_b, report_c],
                **structured_abc,
            }

        structured_esc = structured_ab
        return {
            "target_id": report_a.target_id,
            "agreement": False,
            "agreement_mode": "escalated_to_human_expert",
            "action_class": report_c.action_class if same_action else "disputed",
            "delivery_mode": report_c.delivery_mode,
            "score_pair": [qa, qb],
            "status_pair": [status_a, status_b],
            "final_quality_score": None,
            "final_quality_level": "Indeterminate",
            "final_status": "Indeterminate",
            "agent_abstained": bool(report_a.agent_abstained and report_b.agent_abstained and report_c.agent_abstained),
            "epistemic_legitimacy": "Indeterminate",
            "fitness_for_purpose": "Indeterminate",
            "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
            "escalated_to_judge_c": True,
            "requires_expert_adjudication": True,
            "audit_priority": "high",
            "missing_decisive_claim_ids": missing_decisive_claim_ids,
            "reports": [report_a, report_b, report_c],
            **structured_esc,
        }

    return {
        "target_id": report_a.target_id,
        "agreement": False,
        "agreement_mode": "unresolved_disagreement",
        "action_class": report_a.action_class if same_action else "disputed",
        "delivery_mode": report_a.delivery_mode if same_action else "none",
        "score_pair": [qa, qb],
        "status_pair": [status_a, status_b],
        "final_quality_score": None,
        "final_quality_level": "Indeterminate",
        "final_status": "Indeterminate",
        "agent_abstained": bool(report_a.agent_abstained and report_b.agent_abstained),
        "epistemic_legitimacy": "Indeterminate",
        "fitness_for_purpose": "Indeterminate",
        "supplier_reuse_audit": [s.to_dict() for s in _choose_supplier_audit(report_a, report_b)],
        "escalated_to_judge_c": False,
        "requires_expert_adjudication": True,
        "audit_priority": "high",
        "reports": [report_a, report_b],
        **structured_ab,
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


def validate_human_adjudications(
    doc: Any,
    *,
    expected_blinded_sha256: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate a human adjudication payload (`lci-bench.human-adjudication.v1`) and return per-target entries."""
    if not isinstance(doc, dict):
        raise ValueError("Human adjudication document must be a JSON object")
    if doc.get("schema") != "lci-bench.human-adjudication.v1":
        raise ValueError(f"Unsupported human adjudication schema: {doc.get('schema')!r}")

    adjudicator_id = doc.get("adjudicator_id")
    if not isinstance(adjudicator_id, str) or not adjudicator_id.strip():
        raise ValueError("Human adjudication requires non-empty adjudicator_id")

    adjudicated_at_utc = doc.get("adjudicated_at_utc")
    if not isinstance(adjudicated_at_utc, str) or not adjudicated_at_utc.strip():
        raise ValueError("Human adjudication requires non-empty adjudicated_at_utc")

    if expected_blinded_sha256 is not None:
        actual_sha = doc.get("blinded_input_sha256")
        if not isinstance(actual_sha, str) or actual_sha.strip() != expected_blinded_sha256.strip():
            raise ValueError(
                f"Human adjudication blinded_input_sha256 mismatch: expected {expected_blinded_sha256!r}, got {actual_sha!r}"
            )

    targets = doc.get("targets")
    if not isinstance(targets, dict):
        raise ValueError("Human adjudication requires a targets mapping")

    expected_scores_by_status: dict[str, set[int | float]] = {
        "Valid": {2, 2.5, 3},
        "Partially valid": {1},
        "Invalid": {0},
    }
    validated: dict[str, dict[str, Any]] = {}
    for raw_tid, entry in targets.items():
        if not isinstance(raw_tid, str) or not raw_tid.strip():
            raise ValueError(f"Invalid human adjudication target_id: {raw_tid!r}")
        tid = raw_tid.strip()
        if not isinstance(entry, dict):
            raise ValueError(f"Human adjudication entry for {tid} must be an object")

        status = entry.get("status")
        if not isinstance(status, str) or status not in SCIENTIFIC_STATUSES:
            raise ValueError(f"Invalid human adjudication status for {tid}: {status!r}")

        action_class = entry.get("action_class")
        if action_class not in {"delivered", "abstained"}:
            raise ValueError(f"Invalid human adjudication action_class for {tid}: {action_class!r}")

        quality_score = entry.get("quality_score")
        if action_class == "delivered":
            if status in expected_scores_by_status:
                if type(quality_score) not in (int, float) or quality_score not in expected_scores_by_status[status]:
                    raise ValueError(
                        f"Missing or inconsistent human adjudication quality_score for {tid}: "
                        f"status={status!r}, quality_score={quality_score!r}"
                    )
            elif quality_score is not None:
                raise ValueError(f"Unexpected quality_score for {tid} with status={status!r}")
        elif quality_score is not None:
            raise ValueError(f"Abstention adjudication for {tid} must have quality_score=None")

        rationale = entry.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ValueError(f"Human adjudication for {tid} requires non-empty rationale")

        anchors = entry.get("evidence_anchors")
        if (
            not isinstance(anchors, (list, tuple))
            or len(anchors) == 0
            or not all(isinstance(a, str) and a.strip() for a in anchors)
        ):
            raise ValueError(f"Human adjudication for {tid} requires non-empty evidence_anchors")

        validated[tid] = dict(entry)

    return validated


def compute_judge_stack_bias_report(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Summarize Judge A vs Judge B score deltas, Valid-rate deltas & disputes per Model–Harness Stack and paradigm.

    Each record should expose `production_stack` (str), `paradigm` (str), and either dual judge fields
    (`judge_a_score`, `judge_b_score`, `judge_a_status`, `judge_b_status`, `escalated_stage_c`) or `reports`
    mapping judge family/id to `{final_quality_score|quality_score, final_status|scientific_status}`.
    """
    by_stack: dict[str, dict[str, Any]] = {}
    by_paradigm: dict[str, dict[str, Any]] = {}

    def _bucket(container: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
        return container.setdefault(
            key,
            {
                "n": 0,
                "judge_a_scores": [],
                "judge_b_scores": [],
                "judge_a_valid": 0,
                "judge_b_valid": 0,
                "cross_threshold_disagreements": 0,
            },
        )

    def _extract_ab(rec: dict[str, Any]) -> tuple[float | None, float | None, str, str, bool]:
        if "judge_a_score" in rec or "judge_b_score" in rec:
            sa = rec.get("judge_a_score")
            sb = rec.get("judge_b_score")
            sta = str(rec.get("judge_a_status") or "")
            stb = str(rec.get("judge_b_status") or "")
            disputed = bool(rec.get("cross_threshold_dispute") or rec.get("escalated_stage_c") or ((sta == "Valid") != (stb == "Valid")))
            return (
                float(sa) if isinstance(sa, (int, float)) else None,
                float(sb) if isinstance(sb, (int, float)) else None,
                sta,
                stb,
                disputed,
            )
        reports = rec.get("reports") or {}
        if isinstance(reports, dict) and len(reports) >= 2:
            vals = list(reports.values())
            ra, rb = vals[0], vals[1]
            sa = ra.get("final_quality_score", ra.get("quality_score"))
            sb = rb.get("final_quality_score", rb.get("quality_score"))
            sta = str(ra.get("final_status", ra.get("scientific_status", "")) or "")
            stb = str(rb.get("final_status", rb.get("scientific_status", "")) or "")
            disputed = bool((sta == "Valid") != (stb == "Valid"))
            return (
                float(sa) if isinstance(sa, (int, float)) else None,
                float(sb) if isinstance(sb, (int, float)) else None,
                sta,
                stb,
                disputed,
            )
        return None, None, "", "", False

    for rec in records:
        stack = str(rec.get("production_stack") or rec.get("routing_profile") or "unknown")
        paradigm = str(rec.get("paradigm") or rec.get("method") or "unknown")
        sa, sb, sta, stb, disputed = _extract_ab(rec)
        for container, key in ((by_stack, stack), (by_paradigm, paradigm)):
            b = _bucket(container, key)
            b["n"] += 1
            if sa is not None:
                b["judge_a_scores"].append(sa)
            if sb is not None:
                b["judge_b_scores"].append(sb)
            if sta == "Valid":
                b["judge_a_valid"] += 1
            if stb == "Valid":
                b["judge_b_valid"] += 1
            if disputed:
                b["cross_threshold_disagreements"] += 1

    def _summarize(container: dict[str, dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, b in sorted(container.items()):
            n = b["n"]
            ma = sum(b["judge_a_scores"]) / len(b["judge_a_scores"]) if b["judge_a_scores"] else None
            mb = sum(b["judge_b_scores"]) / len(b["judge_b_scores"]) if b["judge_b_scores"] else None
            va = b["judge_a_valid"] / n if n else None
            vb = b["judge_b_valid"] / n if n else None
            out[k] = {
                "n": n,
                "judge_a_mean_score": round(ma, 4) if ma is not None else None,
                "judge_b_mean_score": round(mb, 4) if mb is not None else None,
                "mean_score_delta_a_minus_b": round(ma - mb, 4) if (ma is not None and mb is not None) else None,
                "judge_a_valid_rate": round(va, 4) if va is not None else None,
                "judge_b_valid_rate": round(vb, 4) if vb is not None else None,
                "valid_rate_delta_a_minus_b": round(va - vb, 4) if (va is not None and vb is not None) else None,
                "cross_threshold_disagreement_rate": round(b["cross_threshold_disagreements"] / n, 4) if n else None,
            }
        return out

    return {
        "schema": "lci-bench.judge-stack-bias-report.v1",
        "total_records": len(records),
        "by_production_stack": _summarize(by_stack),
        "by_paradigm": _summarize(by_paradigm),
    }


__all__ = [
    "ACTION_CLASSES",
    "AdditionalDeliverableEntry",
    "CLAIM_VERDICTS",
    "ClaimVerificationEntry",
    "ConsistencyCheckResult",
    "CriticalDefect",
    "DELIVERY_MODES",
    "FORBIDDEN_BLINDING_KEYS",
    "FORBIDDEN_STAGE_A_REF_KEYS",
    "JUDGE_REPORT_SCHEMA_V2",
    "JUDGE_STAGE_C_SCHEMA_V2",
    "JUDGE_SYSTEM_PROMPT",
    "JudgeBackend",
    "JudgeTargetReport",
    "JudgeToolbox",
    "NON_SCORED_STATES",
    "ORDERED_STATUS_RANK",
    "PILLAR_ALIASES",
    "PILLAR_NAMES",
    "PILLAR_VERDICTS",
    "PillarAssessment",
    "PillarScore",
    "QUALITY_SCORES",
    "REQUIRED_TARGET_PILLARS",
    "SCIENTIFIC_STATUSES",
    "SCORE_TO_QUALITY_LEVEL",
    "SCORE_TO_SCIENTIFIC_STATUS",
    "StageBRevisionEntry",
    "SupplierReuseEntry",
    "adjudicate_dual_judges",
    "build_blinded_judge_input",
    "build_consistency_clarification_prompt",
    "build_stage_a_prompt",
    "build_stage_b_prompt",
    "build_stage_c_prompt",
    "compute_judge_stack_bias_report",
    "find_blinding_leaks",
    "parse_judge_report",
    "run_two_stage_target_review",
    "sanitize_stage_a_reference_exclusion",
    "select_stratified_human_audit_sample",
    "strip_forbidden_blinding_keys",
    "validate_human_adjudications",
    "validate_judge_report_consistency",
]
