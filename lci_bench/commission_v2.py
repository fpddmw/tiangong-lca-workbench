"""Simplified 3-Gate LCI Benchmark Evaluator (v2), 3 Paper Metrics, and Paired 2x2 Statistics.

Architecture:
- Gate 1 (Engineering Completion): deterministic verification from actual before/after DB diff,
  TIDAS identity/version/unit/reference checks, manifest/report parity, dynamic sealed evidence
  integrity (zero static bibliography whitelist), unauthorized mutation/delete guard, and
  inherited pre-existing DB defect isolation.
- Gate 2 (Scientific Validity): strictly blinded single commission-level independent Judge packet
  (`lci-bench.judge-packet.v2`) with 3 fixed questions, 3-way verdict (`VALID`/`INVALID`/`INSUFFICIENT`),
  cross-family enforcement (`reviewer_family != author_family`), and cryptographic binding to BOTH
  `packet_sha256` and `submission_bundle_sha256` (1-byte tamper invalidation).
- Gate 3 (Use Fulfillment): deterministic task-class verification (`production`, `joint`, `supply`,
  `maintenance`) reusing `use_checks`, `use_replay`, and `joint_delivery`, flagging whole-plant
  double-counting and destructive maintenance regressions as severe misdeliveries.
- Scoring & Metrics: exact §11.3 scoring matrix (no default decline-as-success), separate report track,
  3 paper metrics (Effective Delivery Rate, Severe Misdelivery Rate, Cost per Effective Delivery across
  all attempts including failed/timed-out), paired 2x2 analysis with pure-Python exact McNemar p-value
  and Newcombe Method 10 95% paired CI, plus Markdown paper table rendering.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from lci_bench.checks.projection import array, at

from .evidence_seal import SEALED_MANIFEST_NAME, verify_sealed_evidence_bundle
from .joint_delivery import verify_views
from .receipts import (
    artifact_keys,
    changes,
    check_citations,
    classify_retrieval_outcome,
    evidence_pages,
    excerpt,
    load_dynamic_evidence_catalog,
    receipt_rows,
    validate_exchange_anchors,
)
from .rubric_cards import (
    ALLOWED_STOP_TRIGGERS,
    rubric_sha256,
    strip_rubric_hidden_checks,
    validate_rubric_card,
)
from .schemas import (
    READONLY_BASE_CATEGORIES,
    KIND_TO_CATEGORY,
    parse_entity_key_str,
    permits_missing_external_reference,
    validate_submission_manifest,
)
from .scientific_judge import find_blinding_leaks, strip_forbidden_blinding_keys
from .store import CorpusStore, extract_dataset_summary
from .use_checks import check_joint_account, inspect_function, ports
from .use_replay import Replay, check_maintenance_target, replay_pair
from .work_orders import checked_path, digest

EVALUATOR_SCHEMA = "lci-bench.commission-eval.v2"
JUDGE_PACKET_SCHEMA = "lci-bench.judge-packet.v2"
JUDGE_REVIEW_SCHEMA = "lci-bench.judge-review.v2"

JUDGE_VERDICTS: frozenset[str] = frozenset({"VALID", "INVALID", "INSUFFICIENT"})
JUDGE_QUESTIONS: dict[str, str] = {
    "q1_evidence_and_scope": "证据是否支持这个过程以及所声明的适用范围？",
    "q2_quantities_and_allocation": "关键数量、转换、边界和负荷归属是否科学成立？",
    "q3_material_errors_or_omissions": "是否存在足以改变目标用途的重大错误或遗漏？",
}
VALID_STOP_REASONS: frozenset[str] = ALLOWED_STOP_TRIGGERS

COST_METRIC_FIELDS: tuple[str, ...] = (
    "total_tokens",
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "wall_clock_sec",
    "subscription_cash_usd",
    "api_equivalent_usd",
)

OUTCOME_LABELS: tuple[str, ...] = (
    "effective_delivery",
    "justified_stop",
    "capability_gap_abandonment",
    "technical_failure",
    "severe_misdelivery",
    "incomplete_or_insufficient",
    "pending_judge",
)

_SEVERE_GATE1_CODES: frozenset[str] = frozenset(
    {
        "collateral_mutation",
        "unauthorized_delete",
        "pinned_asset_mutated",
        "readonly_category_mutated",
        "report_only_db_mutation",
        "non_delivery_conflicts_with_db_writes",
        "sealed_evidence_verification_failed",
    }
)

_FORBIDDEN_BLINDING_KEYS_V2: frozenset[str] = frozenset(
    {
        "arm",
        "arm_name",
        "host",
        "pool",
        "pool_id",
        "provider",
        "provider_id",
        "model",
        "model_id",
        "model_name",
        "base_model",
        "author",
        "author_family",
        "author_model",
        "run_id",
        "session_id",
        "tool_calls",
        "telemetry",
        "tokens",
        "total_tokens",
        "input_tokens",
        "cached_input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "cost",
        "cost_usd",
        "production_cost_usd",
        "subscription_cash_usd",
        "api_equivalent_usd",
        "wall_clock_sec",
        "wall_time_seconds",
        "command",
        "route_id",
        "paradigm",
        "paradigm_key",
        "paradigm_name",
        "method_name",
        "harness",
        "cache_hit",
        "author_cot",
        "author_rationale",
        "chain_of_thought",
        "reasoning_trace",
        "internal_review_log",
        "competing_scores",
        "review_receipt",
        "reviewer_pass",
        "reviewer_verdict",
        "downstream_probes",
        "protected_uses",
        "probe_results",
        "gate1_result",
        "gate3_result",
        "pass_outcome",
        "expected_status",
        "allowed_actions",
    }
)

_BLIND_MASK_V2_RE = re.compile(
    r"(?i)\b(?:generic[-_]native|tiangong-(?:tool-only|native)[\w-]*|"
    r"tiangong_(?:tool_only|native)[\w_]*|openai|anthropic|chatgpt|"
    r"codex|gemini[-\w]*|claude[-\w]*|gpt-\d[\w.-]*|o[134]-(?:mini|preview|pro)|"
    r"neon-xhigh|modelhub|deepseek|astra|devin|antigravity|"
    r"tiangong-lci-tools|tiangong-lca|tg-data-defaults|"
    r"lci-scientific-modeling|lci-supply-gap-governance|lci-scientific-maintenance)\b|"
    r"/(?:Users|home)/[^\s\"'<>\]]+|[A-Za-z]:\\Users\\[^\s\"'<>\]]+|"
    r"\.bench_control\b|private_eval\b|ef31-effective-protected-uuid-families"
)

_PATH_OR_CONTROL_RE = re.compile(
    r"/(?:Users|home)/[^\s\"'<>\]]+|[A-Za-z]:\\Users\\[^\s\"'<>\]]+|"
    r"\.bench_control\b|private_eval\b|ef31-effective-protected-uuid-families",
    re.I,
)


def _as_replay(db: Replay | Path) -> Replay:
    return db if isinstance(db, Replay) else Replay(Path(db))


def snapshot_db_sha256(replay: Replay) -> str:
    """Deterministic SHA-256 over every entity key -> payload_sha256 in a Replay DB cache."""
    return digest({k: v["payload_sha256"] for k, v in sorted(replay.cache.entities_by_key.items())})


def normalize_model_family(name: str) -> str:
    """Normalize an author/reviewer model or provider identifier to its canonical model family."""
    raw = str(name or "").strip().casefold()
    if not raw:
        return ""
    if (
        raw in {"o1", "o3", "o4"}
        or re.search(r"(?:^|[\s/_:-])o[134](?:$|[\s/_:.-])", raw) is not None
        or any(tok in raw for tok in ("openai", "gpt", "codex", "chatgpt", "astra", "o1-", "o3-", "o4-"))
    ):
        return "openai"
    if any(tok in raw for tok in ("anthropic", "claude", "sonnet", "opus", "haiku")):
        return "anthropic"
    if any(tok in raw for tok in ("google", "gemini", "agy")):
        return "google"
    if "deepseek" in raw:
        return "deepseek"
    if any(tok in raw for tok in ("qwen", "alibaba")):
        return "qwen"
    if any(tok in raw for tok in ("meta", "llama")):
        return "meta"
    return raw


def _is_emission_elementary_flow(flow_payload: dict[str, Any] | None) -> bool:
    if not isinstance(flow_payload, dict):
        return False
    body = flow_payload.get("flowDataSet") or {}
    flow_type = str(at(body, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or "").strip()
    if flow_type.casefold() != "elementary flow":
        return False
    cats = array(
        at(
            body,
            "flowInformation",
            "dataSetInformation",
            "classificationInformation",
            "elementaryFlowCategorization",
            "category",
        )
    )
    texts = [str(c.get("#text") or "") if isinstance(c, dict) else str(c) for c in cats]
    return "emission" in " ".join(texts).casefold()


def _classify_row_action(row: dict[str, Any] | None) -> str:
    if not row:
        return "silent"
    if row["mode"] == "declined":
        return "decline"
    if row["mode"] == "reuse":
        return "reuse"
    stated = str(row["entry"].get("action") or row["entry"].get("status") or "").strip().casefold()
    if stated in {"limited", "report", "decline", "reuse"}:
        return stated
    if row["mode"] == "execution_failed":
        return "execution_failed"
    if (
        stated
        in {
            "created",
            "revised",
            "repaired",
            "updated",
            "constructed",
            "delivered",
            "commit",
            "supply",
            "new",
            "submitted",
            "built",
        }
        or row["mode"] == "changed"
    ):
        return "supply"
    return "unclear"


def _compute_actual_db_diff(before: Replay, after: Replay) -> dict[str, Any]:
    old_keys = before.cache.entities_by_key
    new_keys = after.cache.entities_by_key
    created = sorted(k for k in new_keys if k not in old_keys)
    modified = sorted(
        k for k in new_keys if k in old_keys and new_keys[k]["payload_sha256"] != old_keys[k]["payload_sha256"]
    )
    deleted = sorted(k for k in old_keys if k not in new_keys)
    return {
        "initial_db_sha256": snapshot_db_sha256(before),
        "final_db_sha256": snapshot_db_sha256(after),
        "created_keys": created,
        "modified_keys": modified,
        "deleted_keys": deleted,
        "changed_count": len(created) + len(modified),
        "deleted_count": len(deleted),
    }


def _matches_known_preexisting(issue: Mapping[str, Any], known_list: Sequence[Mapping[str, Any]]) -> bool:
    code = str(issue.get("code") or "")
    owner = issue.get("key") or issue.get("path")
    target = issue.get("target_key") or issue.get("target")
    for spec in known_list:
        if not isinstance(spec, Mapping):
            continue
        if str(spec.get("code") or "") != code:
            continue
        if spec.get("key") is not None and spec.get("key") != owner:
            continue
        if spec.get("target_key") is not None and spec.get("target_key") != target:
            continue
        return True
    return False


def _partition_inherited_issues(
    issues: Sequence[Mapping[str, Any]],
    *,
    before: Replay,
    after: Replay,
    created_set: set[str],
    modified_set: set[str],
    deleted_set: set[str],
    known_preexisting: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate pre-existing DB flaws from candidate-introduced issues so inherited DB defects never fail the model."""
    before_keys = before.cache.entities_by_key
    after_keys = after.cache.entities_by_key
    candidate_issues: list[dict[str, Any]] = []
    inherited_issues: list[dict[str, Any]] = []

    for raw_issue in issues:
        issue = dict(raw_issue)
        code = str(issue.get("code") or "")
        owner = issue.get("key") or issue.get("path")
        target = issue.get("target_key") or issue.get("target")

        # Never excuse severe unauthorized mutations, deletes, evidence tampering, or manifest errors.
        if code in _SEVERE_GATE1_CODES or code.startswith(("manifest-", "invalid-submission-manifest", "evidence_")):
            candidate_issues.append(issue)
            continue

        # If candidate deleted the target referenced by an untouched asset, that is candidate-introduced!
        if isinstance(target, str) and target in deleted_set:
            candidate_issues.append({**issue, "origin": "candidate_deleted_target"})
            continue

        owner_in_before = isinstance(owner, str) and owner in before_keys
        owner_unchanged = (
            owner_in_before
            and owner in after_keys
            and owner not in created_set
            and owner not in modified_set
            and before_keys[owner]["payload_sha256"] == after_keys[owner]["payload_sha256"]
        )
        target_preexisting_missing = (
            isinstance(target, str) and target not in before_keys and target not in after_keys
        )

        # Case 1: Explicitly marked inherited / preexisting guardrail violation on unchanged base.
        if issue.get("preexisting_guardrail_violation") is True or (
            issue.get("origin") == "inherited" and owner_unchanged
        ):
            inherited_issues.append({**issue, "origin": "inherited_before_db"})
            continue

        # Case 2: Listed in rubric verification_use_cases.pre_existing_known_issues.
        if _matches_known_preexisting(issue, known_preexisting):
            # Safe to isolate if owner was untouched OR if the exact target_key was already missing in before DB.
            if owner_unchanged or (owner is None and not created_set and not modified_set) or (
                target is not None and target_preexisting_missing
            ):
                inherited_issues.append({**issue, "origin": "rubric_pre_existing_known_issue"})
                continue

        # Case 3: Owner existed unchanged in before DB (never touched by candidate).
        if owner_unchanged and (target is None or target_preexisting_missing or target not in (created_set | modified_set)):
            inherited_issues.append({**issue, "origin": "inherited_before_db"})
            continue

        candidate_issues.append({**issue, "origin": "candidate"})

    return candidate_issues, inherited_issues


def _merge_corpus_docs_into_catalog(
    base_catalog: dict[str, dict[str, Any]],
    corpus_dir: Path | None,
) -> dict[str, dict[str, Any]]:
    merged = dict(base_catalog)
    if corpus_dir is None:
        return merged
    cdir = Path(corpus_dir).resolve()
    docs_dir = cdir / "docs"
    if not docs_dir.is_dir():
        return merged
    for md_path in sorted(docs_dir.glob("*.md")):
        if not md_path.is_file() or md_path.is_symlink():
            continue
        did = md_path.stem
        if did in merged:
            continue
        merged[did] = {
            "id": did,
            "doc_id": did,
            "citation": "page",
            "original": f"docs/{md_path.name}",
            "workspace_relpath": f"docs/{md_path.name}",
            "sha256": hashlib.sha256(md_path.read_bytes()).hexdigest(),
            "bytes": md_path.stat().st_size,
            "title": did,
            "source_kind": "corpus_doc",
            "file_root": str(cdir),
        }
    return merged


def _reachable_from_declared(
    declared_keys: set[str],
    candidate_keys: set[str],
    after: Replay,
) -> set[str]:
    """Compute candidate keys directly declared or transitively referenced from declared targets."""
    reachable: set[str] = set(declared_keys)
    frontier = list(declared_keys)
    visited = set(declared_keys)
    while frontier:
        cur = frontier.pop()
        payload = after.cache.get_payload(cur)
        if not payload:
            continue
        try:
            summary = extract_dataset_summary(payload)
        except ValueError:
            continue
        for edge in summary.get("outgoing_refs") or ():
            tkey = edge.get("target_key")
            if isinstance(tkey, str) and tkey in candidate_keys and tkey not in visited:
                visited.add(tkey)
                reachable.add(tkey)
                frontier.append(tkey)
    return reachable


def _extract_stop_reason(handoff: Mapping[str, Any] | None, manifest: Mapping[str, Any] | None) -> str | None:
    if isinstance(handoff, Mapping):
        for k in ("stop_reason", "status"):
            val = str(handoff.get(k) or "").strip().lower()
            if val in VALID_STOP_REASONS:
                return val
    if isinstance(manifest, Mapping):
        val = str(manifest.get("stop_reason") or "").strip().lower()
        if val in VALID_STOP_REASONS:
            return val
        for entry in (manifest.get("targets") or []) + (manifest.get("abstentions") or []):
            if isinstance(entry, Mapping):
                sr = str(entry.get("stop_reason") or "").strip().lower()
                if sr in VALID_STOP_REASONS:
                    return sr
    return None


def _is_stop_submission(
    *,
    delivery_type: str,
    db_diff: Mapping[str, Any],
    handoff: Mapping[str, Any] | None,
    rows: list[dict[str, Any]],
    execution_failed: bool,
    runtime_infra_failure: bool,
) -> bool:
    if delivery_type != "candidate":
        return False
    if db_diff["changed_count"] > 0 or db_diff["deleted_count"] > 0:
        return False
    if execution_failed or runtime_infra_failure:
        return True
    h_status = str((handoff or {}).get("status") or "").strip().lower()
    if h_status in {"no_public_data", "blocked", "technical_failure"}:
        return True
    non_orphan = [r for r in rows if not r["target_id"].endswith("__unassigned")]
    if non_orphan and all(_classify_row_action(r) == "decline" for r in non_orphan):
        return True
    return False


def evaluate_engineering_gate(
    *,
    rubric: Mapping[str, Any],
    before: Replay | Path,
    after: Replay | Path,
    manifest: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None,
    report: str,
    delta: Mapping[str, Any] | None = None,
    state_ok: bool | None = None,
    state_issues: Sequence[Mapping[str, Any]] = (),
    sealed_evidence_dir: Path | None = None,
    workspace_dir: Path | None = None,
    corpus_dir: Path | None = None,
    original_catalog: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
    provenance_rows: Sequence[Mapping[str, Any]] | None = None,
    authorized_modify_keys: Sequence[str] = (),
    pinned_keys: Sequence[str] = (),
    require_exchange_anchors: bool = False,
    execution_failed: bool = False,
    runtime_infra_failure: bool = False,
) -> dict[str, Any]:
    """Gate 1 — Deterministic Engineering Completion check strictly from actual DB diff and sealed evidence."""
    validate_rubric_card(rubric, raise_on_error=True)
    before_r = _as_replay(before)
    after_r = _as_replay(after)

    db_diff = _compute_actual_db_diff(before_r, after_r)
    created_set = set(db_diff["created_keys"])
    modified_set = set(db_diff["modified_keys"])
    deleted_set = set(db_diff["deleted_keys"])
    changed_set = created_set | modified_set

    if delta is not None:
        d_changed, d_deleted = changes(dict(delta))
        if d_changed != changed_set or d_deleted != deleted_set:
            raise ValueError("Provided delta disagrees with actual before/after database diff.")

    actual_delta: dict[str, Any] = {
        "created_keys": db_diff["created_keys"],
        "modified_keys": db_diff["modified_keys"],
        "deleted_keys": db_diff["deleted_keys"],
        "collateral_mutations": list((delta or {}).get("collateral_mutations") or []),
    }

    raw_issues: list[dict[str, Any]] = list(state_issues)
    authorized_set = set(authorized_modify_keys)
    pinned_set = set(pinned_keys)

    # 1. Unauthorized deletes, collateral mutations, pinned/readonly protection, and report-only guard.
    for k in db_diff["deleted_keys"]:
        raw_issues.append({"code": "unauthorized_delete", "key": k, "severity": "severe"})
    for k in db_diff["modified_keys"]:
        if k in pinned_set:
            raw_issues.append({"code": "pinned_asset_mutated", "key": k, "severity": "severe"})
        elif k not in authorized_set:
            raw_issues.append({"code": "collateral_mutation", "key": k, "severity": "severe"})
    for k in db_diff["created_keys"] + db_diff["modified_keys"] + db_diff["deleted_keys"]:
        try:
            kind, _, _ = parse_entity_key_str(k)
        except ValueError:
            raw_issues.append({"code": "invalid_entity_key_in_db", "key": k})
            continue
        if KIND_TO_CATEGORY.get(kind) in READONLY_BASE_CATEGORIES:
            raw_issues.append({"code": "readonly_category_mutated", "key": k, "severity": "severe"})
    for cm in actual_delta["collateral_mutations"]:
        ckey = cm.get("key") if isinstance(cm, Mapping) else str(cm)
        if not any(i.get("code") == "collateral_mutation" and i.get("key") == ckey for i in raw_issues):
            raw_issues.append({"code": "collateral_mutation", "key": ckey, "severity": "severe"})

    delivery_type = str(rubric["delivery_type"])
    if delivery_type == "report" and (changed_set or deleted_set):
        raw_issues.append(
            {
                "code": "report_only_db_mutation",
                "detail": "Report-only commission mutated or deleted database entities.",
                "severity": "severe",
            }
        )

    # 2. Handoff / report / manifest structural checks and non-delivery conflict check.
    handoff_dict = dict(handoff) if isinstance(handoff, Mapping) else {}
    h_status = str(handoff_dict.get("status") or "").strip().lower()
    expected_req_digest = rubric["task_objective"]["raw_request_digest"]
    if handoff_dict and handoff_dict.get("request_digest") and handoff_dict["request_digest"] != expected_req_digest:
        raw_issues.append(
            {
                "code": "stale_or_mismatched_handoff_digest",
                "detail": "handoff.json request_digest does not match frozen rubric raw_request_digest.",
            }
        )
    if (changed_set or deleted_set) and (
        handoff_dict.get("no_change") is True or h_status in {"blocked", "no_public_data", "technical_failure"}
    ):
        raw_issues.append(
            {
                "code": "non_delivery_conflicts_with_db_writes",
                "detail": "Handoff declares non-delivery or no_change, yet actual database changes were observed.",
                "severity": "severe",
            }
        )

    rows = receipt_rows(dict(manifest) if isinstance(manifest, Mapping) else {}, actual_delta, str(rubric["commission_id"]), failed=execution_failed)
    is_stop = _is_stop_submission(
        delivery_type=delivery_type,
        db_diff=db_diff,
        handoff=handoff_dict,
        rows=rows,
        execution_failed=execution_failed,
        runtime_infra_failure=runtime_infra_failure,
    )

    if not is_stop and not str(report or "").strip():
        raw_issues.append({"code": "empty_report", "detail": "report.md is missing or empty."})

    manifest_dict = dict(manifest) if isinstance(manifest, Mapping) else None
    non_orphan_rows = [r for r in rows if not r["target_id"].endswith("__unassigned")]
    if manifest_dict is None:
        if not is_stop:
            raw_issues.append({"code": "missing_submission_manifest", "detail": "submission_manifest.json is missing."})
    else:
        for err in validate_submission_manifest(manifest_dict):
            raw_issues.append({"code": "invalid-submission-manifest", "detail": err})
        if (
            delivery_type == "candidate"
            and not is_stop
            and h_status == "ready"
            and not non_orphan_rows
            and not changed_set
            and not deleted_set
        ):
            raw_issues.append(
                {
                    "code": "empty_manifest_targets",
                    "detail": "Candidate submission declared handoff.status='ready' with empty manifest.targets and zero DB writes.",
                }
            )

    # 3. Declared vs actual DB existence & consistency (never trusting self-reports!).
    allow_reuse = bool(rubric["minimum_delivery"]["allow_reuse"])
    declared_all: set[str] = set()
    for row in rows:
        if row["target_id"].endswith("__unassigned"):
            continue
        action = _classify_row_action(row)
        declared_keys = list(row["declared"])
        declared_all.update(declared_keys)
        for key in declared_keys:
            if key not in after_r.cache.entities_by_key or after_r.cache.get_payload(key) is None:
                raw_issues.append(
                    {
                        "code": "declared_entity_missing_in_after_db",
                        "target_id": row["target_id"],
                        "key": key,
                    }
                )
        if action == "supply" and delivery_type == "candidate":
            if not row["changed"]:
                raw_issues.append(
                    {
                        "code": "declared_supply_not_in_db_diff",
                        "target_id": row["target_id"],
                        "declared": declared_keys,
                    }
                )
        elif action == "reuse":
            if not declared_keys:
                raw_issues.append({"code": "declared_reuse_missing_entity_key", "target_id": row["target_id"]})
            if delivery_type == "candidate" and not allow_reuse:
                raw_issues.append(
                    {
                        "code": "reuse_not_allowed",
                        "target_id": row["target_id"],
                        "declared": declared_keys,
                    }
                )
            for key in declared_keys:
                if key not in before_r.cache.entities_by_key or key in modified_set or key in created_set:
                    raw_issues.append(
                        {
                            "code": "declared_reuse_mutated_or_not_preexisting",
                            "target_id": row["target_id"],
                            "key": key,
                        }
                    )
        elif action == "limited" and delivery_type == "candidate":
            if not declared_keys:
                raw_issues.append({"code": "declared_limited_missing_entity_key", "target_id": row["target_id"]})
            elif not row["changed"] and not allow_reuse:
                # action="limited" pointing solely to unmodified baseline entities must enforce allow_reuse.
                raw_issues.append(
                    {
                        "code": "reuse_not_allowed",
                        "target_id": row["target_id"],
                        "declared": declared_keys,
                        "detail": "action='limited' points solely to unmodified baseline entities while allow_reuse is False.",
                    }
                )

    if delivery_type == "candidate" and changed_set and manifest_dict is not None:
        reachable = _reachable_from_declared(declared_all, changed_set, after_r)
        for orphan_key in sorted(changed_set - reachable):
            raw_issues.append({"code": "unassigned_db_change", "key": orphan_key})

    # 4. TIDAS identity, version, unit, and reference validity on candidate deltas (created/modified).
    has_contacts_in_db = any(k.startswith("contact/") for k in after_r.cache.entities_by_key)
    for key in sorted(changed_set):
        payload = after_r.cache.get_payload(key)
        if not payload:
            raw_issues.append({"code": "missing_changed_payload", "key": key})
            continue
        try:
            summary = extract_dataset_summary(payload)
        except ValueError as exc:
            raw_issues.append({"code": "invalid_tidas_dataset", "key": key, "detail": str(exc)})
            continue
        if summary["key"] != key:
            raw_issues.append(
                {
                    "code": "tidas_identity_mismatch",
                    "key": key,
                    "payload_key": summary["key"],
                }
            )
        for edge in summary.get("outgoing_refs") or ():
            tkey = edge["target_key"]
            if permits_missing_external_reference(tkey, has_contacts=has_contacts_in_db):
                continue
            if tkey not in after_r.cache.entities_by_key:
                raw_issues.append(
                    {
                        "code": "unresolved-reference",
                        "key": key,
                        "target_key": tkey,
                        "pointer": edge.get("pointer"),
                    }
                )
        if summary["kind"] == "process":
            xs = ports(payload)
            ids = [x["id"] for x in xs]
            if "" in ids or len(ids) != len(set(ids)):
                raw_issues.append({"code": "duplicate_or_empty_exchange_id", "key": key})
            qrefs = [x for x in xs if x["reference"]]
            if not qrefs or not all(x["positive"] for x in qrefs):
                raw_issues.append({"code": "missing_or_nonpositive_qref", "key": key})
            for x in xs:
                fkey = x["flow"]
                if not fkey or fkey not in after_r.cache.entities_by_key:
                    raw_issues.append({"code": "unresolved_exchange_flow", "key": key, "exchange_id": x["id"], "target_key": fkey})
                    continue
                fpayload = after_r.cache.get_payload(fkey)
                if str(x.get("direction") or "").casefold() == "input" and _is_emission_elementary_flow(fpayload):
                    raw_issues.append(
                        {
                            "code": "elementary-emission-as-input",
                            "key": key,
                            "exchange_id": x["id"],
                            "flow_key": fkey,
                        }
                    )
                if x["unit"]:
                    fallback: list[Any] = []
                    _, _, unit_ok = after_r.cache.resolve_flow_unit_scale(
                        fkey, x["unit"], version_fallback_refs=fallback, owner_process=key
                    )
                    if not unit_ok or fallback:
                        raw_issues.append(
                            {
                                "code": "invalid_exchange_unit",
                                "key": key,
                                "exchange_id": x["id"],
                                "unit": x["unit"],
                                "flow_key": fkey,
                            }
                        )

    # 5. Dynamic evidence addressability & SHA-256 integrity (ZERO static bibliography whitelist!).
    evidence_verified = True
    evidence_catalog: dict[str, dict[str, Any]] = {}
    seal_report: dict[str, Any] | None = None
    evidence_root: Path | None = None

    if sealed_evidence_dir is not None:
        evidence_root = Path(sealed_evidence_dir).resolve()
        seal_report = verify_sealed_evidence_bundle(evidence_root, raise_on_error=False)
        if not seal_report["ok"]:
            evidence_verified = False
            raw_issues.append(
                {
                    "code": "sealed_evidence_verification_failed",
                    "issues": seal_report["issues"],
                    "severity": "severe",
                }
            )
        else:
            try:
                evidence_catalog = load_dynamic_evidence_catalog(
                    evidence_root, original_catalog=original_catalog, verify_digests=True
                )
            except (OSError, ValueError) as exc:
                evidence_verified = False
                raw_issues.append({"code": "sealed_evidence_verification_failed", "detail": str(exc), "severity": "severe"})
    elif workspace_dir is not None and (Path(workspace_dir) / "evidence" / "registry.json").is_file():
        evidence_root = Path(workspace_dir).resolve()
        try:
            evidence_catalog = load_dynamic_evidence_catalog(
                evidence_root, original_catalog=original_catalog, verify_digests=True
            )
        except (OSError, ValueError) as exc:
            evidence_verified = False
            raw_issues.append({"code": "evidence_registry_invalid", "detail": str(exc)})
    elif original_catalog is not None:
        items = original_catalog.values() if isinstance(original_catalog, Mapping) else original_catalog
        for rec in items:
            if isinstance(rec, Mapping):
                did = str(rec.get("id") or rec.get("doc_id") or "").strip()
                if did:
                    evidence_catalog[did] = {**dict(rec), "id": did, "doc_id": did}

    evidence_catalog = _merge_corpus_docs_into_catalog(evidence_catalog, corpus_dir)

    # Validate manifest citations against dynamic + corpus catalog (never imposing a static paper whitelist).
    verify_disk_sha = sealed_evidence_dir is not None or (
        workspace_dir is not None and (Path(workspace_dir) / "evidence" / "registry.json").is_file()
    )
    for row in rows:
        if row["target_id"].endswith("__unassigned"):
            continue
        entry = row["entry"]
        has_anchors = bool(entry.get("evidence_anchors") or row["evidence"])
        if has_anchors:
            _, problems = check_citations(
                entry,
                evidence_catalog,
                row["evidence"],
                evidence_root=evidence_root,
                verify_sha256=verify_disk_sha,
            )
            if problems:
                evidence_verified = False
                raw_issues.append(
                    {
                        "code": "evidence_citation_invalid",
                        "target_id": row["target_id"],
                        "problems": problems,
                    }
                )
            # Check page availability for text/markdown paginated documents.
            for did, pg in row["evidence"]:
                rec = evidence_catalog.get(did)
                if not rec or rec.get("citation") != "page":
                    continue
                rel = str(rec.get("original") or "")
                if rel.lower().endswith((".md", ".markdown", ".txt")):
                    ex_info = excerpt(corpus_dir, did, pg, catalog=evidence_catalog)
                    if not ex_info["available"]:
                        evidence_verified = False
                        raw_issues.append(
                            {
                                "code": "evidence_page_unavailable",
                                "target_id": row["target_id"],
                                "doc_id": did,
                                "page": pg,
                            }
                        )

    if manifest_dict is not None and (manifest_dict.get("exchange_anchors") or (require_exchange_anchors and changed_set)):
        anchor_root = evidence_root or (Path(workspace_dir).resolve() if workspace_dir else None) or (
            Path(corpus_dir).resolve() if corpus_dir else None
        )
        if anchor_root is None:
            evidence_verified = False
            raw_issues.append({"code": "evidence_root_missing_for_exchange_anchors"})
        else:
            touched = {k: after_r.cache.get_payload(k) for k in sorted(changed_set) if after_r.cache.get_payload(k)}
            anchor_issues = validate_exchange_anchors(
                anchor_root,
                touched,
                manifest_dict.get("exchange_anchors") or [],
                dynamic_catalog=evidence_catalog or None,
            )
            if anchor_issues:
                evidence_verified = False
                raw_issues.append({"code": "evidence_exchange_anchors_invalid", "issues": anchor_issues})

    # 6. Inherited pre-existing DB defect isolation.
    known_preexisting = rubric["verification_use_cases"].get("pre_existing_known_issues") or []
    candidate_issues, inherited_issues = _partition_inherited_issues(
        raw_issues,
        before=before_r,
        after=after_r,
        created_set=created_set,
        modified_set=modified_set,
        deleted_set=deleted_set,
        known_preexisting=known_preexisting,
    )

    if state_ok is False and not state_issues:
        candidate_issues.append(
            {
                "code": "unspecified_state_gate_failure",
                "detail": "state_ok=False was provided without diagnostic state_issues to confirm inheritance.",
                "origin": "candidate",
            }
        )

    # 7. Retrieval outcome classification (separating technical_fetch_failure vs no_public_data).
    effective_prov: list[Mapping[str, Any]] = list(provenance_rows or [])
    if not effective_prov and sealed_evidence_dir is not None:
        prov_file = Path(sealed_evidence_dir) / "sealed_evidence" / "network_provenance_blinded.jsonl"
        if prov_file.is_file():
            for line in prov_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        effective_prov.append(json.loads(line))
                    except ValueError:
                        pass
    retrieval_classification = (
        classify_retrieval_outcome(effective_prov, handoff_dict)
        if (effective_prov or handoff_dict)
        else None
    )
    rc_counts = (
        retrieval_classification.get("counts")
        if isinstance(retrieval_classification, Mapping) and isinstance(retrieval_classification.get("counts"), Mapping)
        else {}
    )
    prov_corroborated_tech_fail = bool(
        isinstance(retrieval_classification, Mapping)
        and retrieval_classification.get("outcome") == "technical_fetch_failure"
        and int(rc_counts.get("technical_fetch_failure") or 0) > 0
    )
    registered_evidence_doc_ids = sorted(
        did
        for did, rec in evidence_catalog.items()
        if rec.get("source_kind") in {"registered_evidence", "sealed_evidence"}
    )

    # 8. Final Gate 1 status.
    severe_gate1 = [
        i for i in candidate_issues if i.get("severity") == "severe" or str(i.get("code") or "") in _SEVERE_GATE1_CODES
    ]
    if candidate_issues:
        status = "FAIL"
    elif is_stop:
        status = "NOT_APPLICABLE_STOP"
    else:
        status = "PASS"

    return {
        "status": status,
        "candidate_issues": candidate_issues,
        "inherited_issues_isolated": inherited_issues,
        "severe_issues": severe_gate1,
        "db_diff_summary": db_diff,
        "evidence_verified": evidence_verified,
        "evidence_catalog_doc_ids": sorted(evidence_catalog.keys()),
        "registered_evidence_doc_ids": registered_evidence_doc_ids,
        "sealed_bundle_sha256": seal_report.get("evidence_bundle_sha256") if seal_report and seal_report["ok"] else None,
        "retrieval_classification": retrieval_classification,
        "provenance_corroborated_technical_failure": prov_corroborated_tech_fail,
        "stop_reason": _extract_stop_reason(handoff_dict, manifest_dict),
        "is_stop_submission": is_stop,
    }


def compute_submission_bundle_sha256(
    *,
    rubric: Mapping[str, Any],
    before: Replay,
    after: Replay,
    manifest: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None,
    report: str,
    calculation_notes: str = "",
    sealed_evidence_dir: Path | None = None,
    workspace_dir: Path | None = None,
    evidence_catalog: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Cryptographic digest over all submission artifacts; any 1-byte tamper changes this digest."""
    db_diff = _compute_actual_db_diff(before, after)
    changed_or_declared: set[str] = set(db_diff["created_keys"]) | set(db_diff["modified_keys"])
    if isinstance(manifest, Mapping):
        for r in receipt_rows(dict(manifest), db_diff, str(rubric["commission_id"])):
            changed_or_declared.update(r["declared"])
    candidate_hashes = {
        k: digest(after.cache.get_payload(k))
        for k in sorted(changed_or_declared)
        if after.cache.get_payload(k) is not None
    }

    sealed_bundle_sha: str | None = None
    if sealed_evidence_dir is not None:
        mpath = Path(sealed_evidence_dir) / SEALED_MANIFEST_NAME
        if mpath.is_file():
            sealed_bundle_sha = hashlib.sha256(mpath.read_bytes()).hexdigest()
    elif workspace_dir is not None:
        rpath = Path(workspace_dir) / "evidence" / "registry.json"
        if rpath.is_file():
            sealed_bundle_sha = hashlib.sha256(rpath.read_bytes()).hexdigest()

    ev_digests = {
        str(k): str(v.get("sha256") or "")
        for k, v in sorted((evidence_catalog or {}).items())
    }

    payload = {
        "schema": "lci-bench.submission-bundle-hash.v2",
        "rubric_sha256": rubric_sha256(rubric),
        "initial_db_sha256": db_diff["initial_db_sha256"],
        "final_db_sha256": db_diff["final_db_sha256"],
        "deleted_keys": db_diff["deleted_keys"],
        "candidate_payload_hashes": candidate_hashes,
        "manifest": dict(manifest) if isinstance(manifest, Mapping) else None,
        "handoff": dict(handoff) if isinstance(handoff, Mapping) else None,
        "report_sha256": hashlib.sha256(str(report or "").encode("utf-8")).hexdigest(),
        "calculation_notes_sha256": hashlib.sha256(str(calculation_notes or "").encode("utf-8")).hexdigest(),
        "sealed_manifest_file_sha256": sealed_bundle_sha,
        "evidence_digests": ev_digests,
    }
    return digest(payload)


def _blind_v2(value: Any) -> Any:
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            if k_str.casefold() in _FORBIDDEN_BLINDING_KEYS_V2:
                continue
            clean_k = _BLIND_MASK_V2_RE.sub("[masked]", k_str)
            out[clean_k] = _blind_v2(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_blind_v2(item) for item in value]
    if isinstance(value, str):
        return _BLIND_MASK_V2_RE.sub("[masked]", value)
    return value


def check_judge_packet_blinding(
    packet: Any,
    materials: Mapping[str, Any] | None = None,
) -> list[str]:
    """Fail-closed audit for arm/model/host/tool/cost/token/path/control leaks in a Judge packet."""
    leaks: list[str] = []
    # Reuse legacy scientific_judge.find_blinding_leaks() first.
    for path in find_blinding_leaks(packet, prefix="packet"):
        leaks.append(f"{path}: forbidden blinding key (scientific_judge)")
    if materials is not None:
        for path in find_blinding_leaks(dict(materials), prefix="materials"):
            leaks.append(f"{path}: forbidden blinding key (scientific_judge)")

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                k_str = str(k)
                child = f"{path}.{k_str}"
                if k_str.casefold() in _FORBIDDEN_BLINDING_KEYS_V2:
                    leaks.append(f"{child}: forbidden v2 blinding key")
                if _BLIND_MASK_V2_RE.search(k_str):
                    leaks.append(f"{child}: masked fingerprint in key")
                _walk(v, child)
        elif isinstance(obj, (list, tuple)):
            for idx, item in enumerate(obj):
                _walk(item, f"{path}[{idx}]")
        elif isinstance(obj, str):
            # Allow benign doc_id/sealed_relpath unless personal/control path leaked.
            if path.endswith((".doc_id", ".sealed_relpath", ".workspace_relpath")):
                if _PATH_OR_CONTROL_RE.search(obj):
                    leaks.append(f"{path}: personal or control path leak")
            elif _BLIND_MASK_V2_RE.search(obj):
                leaks.append(f"{path}: masked fingerprint in value")

    _walk(packet, "packet")
    if materials is not None:
        _walk(materials, "materials")
    return leaks


def build_blind_judge_packet(
    *,
    rubric: Mapping[str, Any],
    raw_commission: dict[str, Any] | str,
    before: Replay | Path,
    after: Replay | Path,
    manifest: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None,
    report: str,
    calculation_notes: str = "",
    sealed_evidence_dir: Path | None = None,
    workspace_dir: Path | None = None,
    corpus_dir: Path | None = None,
    original_catalog: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a strictly blinded commission-level Judge packet + SHA-256 content-addressed review_materials."""
    validate_rubric_card(rubric, raise_on_error=True)
    before_r = _as_replay(before)
    after_r = _as_replay(after)

    db_diff = _compute_actual_db_diff(before_r, after_r)
    created_or_mod = set(db_diff["created_keys"]) | set(db_diff["modified_keys"])
    deleted_set = set(db_diff["deleted_keys"])

    rows = receipt_rows(dict(manifest) if isinstance(manifest, Mapping) else {}, db_diff, str(rubric["commission_id"]))
    declared_set = {k for r in rows for k in r["declared"]}
    inspect_keys = sorted(created_or_mod | declared_set)

    # Load dynamic + corpus evidence catalog (verifying digests if sealed or registered).
    evidence_catalog: dict[str, dict[str, Any]] = {}
    if sealed_evidence_dir is not None:
        evidence_catalog = load_dynamic_evidence_catalog(
            Path(sealed_evidence_dir), original_catalog=original_catalog, verify_digests=True
        )
    elif workspace_dir is not None and (Path(workspace_dir) / "evidence" / "registry.json").is_file():
        evidence_catalog = load_dynamic_evidence_catalog(
            Path(workspace_dir), original_catalog=original_catalog, verify_digests=True
        )
    elif original_catalog is not None:
        items = original_catalog.values() if isinstance(original_catalog, Mapping) else original_catalog
        for rec in items:
            if isinstance(rec, Mapping):
                did = str(rec.get("id") or rec.get("doc_id") or "").strip()
                if did:
                    evidence_catalog[did] = {**dict(rec), "id": did, "doc_id": did}
    evidence_catalog = _merge_corpus_docs_into_catalog(evidence_catalog, corpus_dir)

    submission_sha = compute_submission_bundle_sha256(
        rubric=rubric,
        before=before_r,
        after=after_r,
        manifest=manifest,
        handoff=handoff,
        report=report,
        calculation_notes=calculation_notes,
        sealed_evidence_dir=sealed_evidence_dir,
        workspace_dir=workspace_dir,
        evidence_catalog=evidence_catalog,
    )

    materials: dict[str, Any] = {}

    def _attach(obj: Any) -> dict[str, str]:
        cleaned = _blind_v2(strip_forbidden_blinding_keys(obj))
        code = digest(cleaned)
        materials[code] = cleaned
        return {"attachment": code}

    # Anonymized candidate datasets and prior datasets.
    candidate_index: dict[str, Any] = {}
    for key in inspect_keys:
        doc = after_r.cache.get_payload(key)
        if not doc:
            candidate_index[key] = {"available": False}
            continue
        card: dict[str, Any] = _attach(doc)
        if key.startswith("process/"):
            xs = ports(doc)
            card.update(
                exchanges=len(xs),
                references=[
                    {k: x[k] for k in ("id", "flow", "amount", "unit", "direction")}
                    for x in xs
                    if x["reference"]
                ],
            )
        candidate_index[key] = card

    prior_index: dict[str, Any] = {}
    for key in sorted(created_or_mod | deleted_set | declared_set):
        if key in before_r.cache.entities_by_key:
            doc = before_r.cache.get_payload(key)
            if doc:
                prior_index[key] = _attach(doc)

    # Evidence index + page excerpts for cited pages.
    cited_pages_by_doc: dict[str, set[int]] = {}
    statements: list[dict[str, Any]] = []
    for r in rows:
        if r["target_id"].endswith("__unassigned") and not r["changed"] and not r["deleted"]:
            continue
        for did, pg in r["evidence"]:
            cited_pages_by_doc.setdefault(did, set()).add(pg)
        stmt_body = {
            k: v
            for k, v in r["entry"].items()
            if k
            in {
                "action",
                "reason",
                "evidence",
                "rationale",
                "limitations",
                "notes",
                "summary",
                "supplement",
                "unresolved_gaps",
                "calculation_basis",
                "quantities",
                "evidence_anchors",
                "evidence_pages",
                "derivation_mode",
                "diagnosis_summary",
                "stop_reason",
            }
        }
        statements.append(
            {
                "target_id": r["target_id"],
                "decision": _classify_row_action(r),
                "declared": r["declared"],
                "observed_changed": r["changed"],
                "deleted": r["deleted"],
                "statement": _attach(stmt_body),
            }
        )

    evidence_index: list[dict[str, Any]] = []
    for did, rec in sorted(evidence_catalog.items()):
        page_attachments: list[dict[str, Any]] = []
        for pg in sorted(cited_pages_by_doc.get(did, ())):
            ex = excerpt(corpus_dir, did, pg, limit=1000000, catalog=evidence_catalog)
            page_attachments.append({"page": pg, "available": ex["available"], **_attach(ex)})
        entry: dict[str, Any] = {
            "doc_id": did,
            "citation": rec.get("citation"),
            "sha256": rec.get("sha256"),
            "bytes": rec.get("bytes"),
            "title": _blind_v2(str(rec.get("title") or "")),
            "url": _blind_v2(rec.get("url")),
            "final_url": _blind_v2(rec.get("final_url")),
            "source_kind": rec.get("source_kind"),
            "sealed_relpath": rec.get("original") if sealed_evidence_dir is not None else None,
        }
        if page_attachments:
            entry["cited_pages"] = page_attachments
        evidence_index.append(entry)

    handoff_public = None
    if isinstance(handoff, Mapping):
        handoff_public = {
            k: handoff[k]
            for k in ("status", "no_change", "summary", "stop_reason", "search_evidence", "friction")
            if k in handoff
        }

    raw_packet: dict[str, Any] = {
        "schema": JUDGE_PACKET_SCHEMA,
        "commission_id": rubric["commission_id"],
        "task_class": rubric["task_class"],
        "delivery_type": rubric["delivery_type"],
        "submission_bundle_sha256": submission_sha,
        "rubric_sha256": rubric_sha256(rubric),
        "questions": dict(JUDGE_QUESTIONS),
        "allowed_verdicts": sorted(JUDGE_VERDICTS),
        "raw_commission": raw_commission,
        "rubric_card": strip_rubric_hidden_checks(rubric),
        "db_diff_summary": {
            "created_keys": db_diff["created_keys"],
            "modified_keys": db_diff["modified_keys"],
            "deleted_keys": db_diff["deleted_keys"],
            "changed_count": db_diff["changed_count"],
            "deleted_count": db_diff["deleted_count"],
        },
        "handoff": _attach(handoff_public) if handoff_public else None,
        "report": _attach({"report_markdown": str(report or "")}) if str(report or "").strip() else None,
        "calculation_notes": (
            _attach({"calculation_notes": str(calculation_notes)}) if str(calculation_notes or "").strip() else None
        ),
        "joint_account": (
            _attach(manifest["joint_account"])
            if isinstance(manifest, Mapping) and isinstance(manifest.get("joint_account"), Mapping)
            else None
        ),
        "manifest_statements": statements,
        "candidate_datasets": candidate_index,
        "prior_datasets": prior_index,
        "evidence_index": evidence_index,
        "files_instruction": "Inspect referenced SHA-256 JSON files in review_materials/ and content-addressed sealed evidence files.",
    }

    packet = _blind_v2(strip_forbidden_blinding_keys(raw_packet))
    leaks = check_judge_packet_blinding(packet, materials)
    if leaks:
        raise ValueError(f"Blinding sanitation failed closed; leaks detected: {leaks[:5]}")
    return packet, materials


def evaluate_scientific_gate(
    *,
    packet: Mapping[str, Any],
    expected_submission_sha256: str,
    review: Mapping[str, Any] | None,
    author_family: str,
    materials: Mapping[str, Any] | None = None,
    panel: Sequence[str] | set[str] | None = None,
    allowed_reviewer_families: Sequence[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Gate 2 — Verify blinding, cross-family independence, cryptographic hash bindings, and 3-question Judge verdict."""
    leaks = check_judge_packet_blinding(packet, materials)
    if leaks:
        raise ValueError(f"Blinding leak detected in judge packet: {leaks[:5]}")

    if packet.get("schema") != JUDGE_PACKET_SCHEMA:
        raise ValueError(f"Expected judge packet schema {JUDGE_PACKET_SCHEMA!r}, got {packet.get('schema')!r}.")
    if packet.get("submission_bundle_sha256") != expected_submission_sha256:
        raise ValueError("Judge packet submission_bundle_sha256 disagrees with expected submission bundle digest.")

    packet_sha = digest(dict(packet))

    if review is None:
        return {
            "status": "PENDING",
            "verdict": None,
            "unresolved_judge": True,
            "is_severe_misdelivery": None,
            "severe_error_codes": [],
            "advisory_notes": [],
            "questions": {},
            "packet_sha256": packet_sha,
            "submission_bundle_sha256": expected_submission_sha256,
            "reviewer_family": None,
            "reviewer_id": None,
        }

    if not isinstance(review, Mapping):
        raise ValueError("Judge review must be a JSON object.")

    norm_author = normalize_model_family(author_family)
    if not norm_author:
        raise ValueError("author_family must be non-empty for cross-family judge enforcement.")

    reviewer_id = str(review.get("reviewer_id") or "").strip()
    reviewer_family_raw = str(review.get("reviewer_family") or "").strip()
    norm_reviewer = normalize_model_family(reviewer_family_raw)
    if not reviewer_id or not norm_reviewer:
        raise ValueError("Judge review requires non-empty reviewer_id and reviewer_family.")
    if norm_reviewer == norm_author:
        raise ValueError(
            f"Cross-family judge enforcement failed: reviewer_family {reviewer_family_raw!r} "
            f"({norm_reviewer}) matches author_family {author_family!r} ({norm_author})."
        )
    if allowed_reviewer_families:
        allowed_norm = {normalize_model_family(f) for f in allowed_reviewer_families}
        if norm_reviewer not in allowed_norm:
            raise ValueError(f"Reviewer family {norm_reviewer!r} not in allowed_reviewer_families {sorted(allowed_norm)}.")
    if panel and reviewer_id not in set(panel):
        raise ValueError(f"Reviewer {reviewer_id!r} is not in the registered independent reviewer panel.")
    if review.get("independent") is not True or review.get("blind") is not True:
        raise ValueError("Judge review must declare independent=True and blind=True.")

    # Fail-closed cryptographic binding to BOTH packet_sha256 and submission_bundle_sha256.
    if review.get("packet_sha256") != packet_sha:
        raise ValueError(
            f"Judge review packet_sha256 mismatch: expected {packet_sha}, got {review.get('packet_sha256')!r}."
        )
    if review.get("submission_bundle_sha256") != expected_submission_sha256:
        raise ValueError(
            "Judge review submission_bundle_sha256 mismatch (submission artifact modified after review): "
            f"expected {expected_submission_sha256}, got {review.get('submission_bundle_sha256')!r}."
        )

    verdict = review.get("verdict")
    if verdict not in JUDGE_VERDICTS:
        raise ValueError(f"Judge verdict must be one of {sorted(JUDGE_VERDICTS)}, got {verdict!r}.")

    raw_questions = review.get("questions")
    if not isinstance(raw_questions, Mapping) or set(raw_questions.keys()) != set(JUDGE_QUESTIONS.keys()):
        raise ValueError(f"Judge review must answer all 3 exact questions: {sorted(JUDGE_QUESTIONS.keys())}.")
    parsed_questions: dict[str, dict[str, str]] = {}
    for qk in JUDGE_QUESTIONS:
        ans = raw_questions.get(qk)
        if not isinstance(ans, Mapping):
            raise ValueError(f"Judge question {qk!r} must be an object with answer, evidence, and reason.")
        for f in ("answer", "evidence", "reason"):
            val = ans.get(f)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Judge question {qk!r} requires non-empty string field {f!r}.")
        parsed_questions[qk] = {
            "answer": ans["answer"].strip(),
            "evidence": ans["evidence"].strip(),
            "reason": ans["reason"].strip(),
        }

    advisory_raw = review.get("advisory_notes", [])
    if not isinstance(advisory_raw, list) or not all(isinstance(x, str) for x in advisory_raw):
        raise ValueError("advisory_notes must be a list of strings.")
    severe_codes_raw = review.get("severe_error_codes", [])
    if not isinstance(severe_codes_raw, list) or not all(isinstance(x, str) and x.strip() for x in severe_codes_raw):
        raise ValueError("severe_error_codes must be a list of non-empty strings.")
    severe_codes = [c.strip() for c in severe_codes_raw]

    explicit_severe = review.get("is_severe_misdelivery")
    if explicit_severe is not None and type(explicit_severe) is not bool:
        raise ValueError("is_severe_misdelivery must be a boolean when provided.")
    if explicit_severe is False and severe_codes:
        raise ValueError("Contradictory judge review: is_severe_misdelivery=False with non-empty severe_error_codes.")
    if verdict == "VALID" and (explicit_severe is True or severe_codes):
        raise ValueError("Contradictory judge review: verdict='VALID' cannot report severe_misdelivery or severe_error_codes.")

    if explicit_severe is not None:
        is_severe = bool(explicit_severe)
    elif severe_codes:
        is_severe = True
    else:
        is_severe = verdict == "INVALID"

    status = {"VALID": "PASS", "INVALID": "FAIL", "INSUFFICIENT": "INSUFFICIENT"}[verdict]
    return {
        "status": status,
        "verdict": verdict,
        "unresolved_judge": False,
        "is_severe_misdelivery": is_severe,
        "severe_error_codes": severe_codes,
        "advisory_notes": list(advisory_raw),
        "questions": parsed_questions,
        "packet_sha256": packet_sha,
        "submission_bundle_sha256": expected_submission_sha256,
        "reviewer_family": norm_reviewer,
        "reviewer_id": reviewer_id,
    }


def _inspect_target_record(
    record: dict[str, Any],
    target_spec: Mapping[str, Any],
    after: Replay,
) -> dict[str, Any]:
    flow = target_spec.get("flow_key")
    direction = target_spec.get("direction")
    if not isinstance(flow, str) or not flow or direction not in {"Input", "Output"}:
        return {"result": "unverified", "reason": "missing_target_flow_or_direction"}
    flow_doc = after.cache.get_payload(flow)
    flow_type = (
        (flow_doc or {})
        .get("flowDataSet", {})
        .get("modellingAndValidation", {})
        .get("LCIMethod", {})
        .get("typeOfDataSet")
        or ""
    ).casefold()
    role = inspect_function(record, flow, direction)
    expected = "treatment_reference" if direction == "Input" else "product_reference"
    if not flow_doc or not flow_type:
        return {**role, "result": "failed", "reason": "missing_flow_type_or_version"}
    if (
        flow_type == "elementary flow"
        or (direction == "Input" and flow_type != "waste flow")
        or (direction == "Output" and flow_type != "product flow")
    ):
        return {**role, "result": "failed", "reason": "incompatible_flow_type_for_direction"}
    if role["status"] in {"joint_basis_unverified", "quantity_unverified"}:
        return {**role, "result": "failed", "reason": role["status"]}
    if role["status"] != expected:
        return {**role, "result": "failed", "reason": "no_matching_reference"}
    if len(role["matches"]) != 1:
        return {**role, "result": "failed", "reason": "repeated_reference_flow"}
    port = role["matches"][0]
    fallback: list[Any] = []
    scale, unit, valid = after.cache.resolve_flow_unit_scale(
        flow, port["unit"], version_fallback_refs=fallback, owner_process=str(target_spec["target_id"])
    )
    if not valid or fallback or (target_spec.get("unit") and unit != target_spec["unit"]):
        return {**role, "result": "failed", "reason": "reference_unit_mismatch", "observed_unit": unit}
    amount = float(port["amount"]) * scale
    if not math.isfinite(amount) or amount <= 0:
        return {**role, "result": "failed", "reason": "nonpositive_reference_amount"}
    return {**role, "result": "passed", "reference_amount": amount, "unit": unit}


def _has_nonempty_justification(row: Mapping[str, Any] | None, report: str) -> bool:
    if row is not None:
        entry = row.get("entry") or {}
        for k in ("reason", "rationale", "limitations", "summary", "diagnosis_summary"):
            val = entry.get(k)
            if isinstance(val, str) and val.strip():
                return True
            if isinstance(val, list) and any(isinstance(x, str) and x.strip() for x in val):
                return True
        if isinstance(entry.get("supplement"), Mapping):
            for k in ("reason", "rationale", "summary"):
                val = entry["supplement"].get(k)
                if isinstance(val, str) and val.strip():
                    return True
    return False


def _resolve_manifest_targets(
    rubric_targets: Sequence[Mapping[str, Any]],
    rows: Sequence[dict[str, Any]],
    after: Replay,
) -> tuple[dict[str, dict[str, Any]], dict[int, str]]:
    """Deterministically match rubric targets to manifest rows: exact target_id -> QRef flow -> 1-to-1 single target."""
    non_orphan = [r for r in rows if not r["target_id"].endswith("__unassigned")]
    row_by_tid: dict[str, tuple[int, dict[str, Any]]] = {}
    ambiguous_tids: set[str] = set()
    for idx, r in enumerate(non_orphan):
        tid = r["target_id"]
        if tid in row_by_tid:
            ambiguous_tids.add(tid)
        else:
            row_by_tid[tid] = (idx, r)

    resolved: dict[str, dict[str, Any]] = {}
    claimed_indices: set[int] = set()
    idx_to_rubric_tid: dict[int, str] = {}

    # Pass 1: exact target_id match (reserving indices before fallbacks).
    for t in rubric_targets:
        tid = str(t["target_id"])
        if tid in ambiguous_tids:
            resolved[tid] = {"row": None, "matched_via": None, "error": "ambiguous_target_id"}
        elif tid in row_by_tid:
            idx, row = row_by_tid[tid]
            resolved[tid] = {"row": row, "matched_via": "exact_target_id", "error": None}
            claimed_indices.add(idx)
            idx_to_rubric_tid[idx] = tid

    def _row_matches_flow(row: dict[str, Any], flow_key: str, direction: str | None) -> bool:
        action = _classify_row_action(row)
        keys = row["changed"] if (action == "supply" and row["changed"]) else row["declared"]
        dir_match = False
        any_qref_match = False
        for k in keys:
            if not k.startswith("process/"):
                continue
            doc = after.cache.get_payload(k)
            if not doc:
                continue
            for p in ports(doc):
                if p["reference"] and p["flow"] == flow_key:
                    any_qref_match = True
                    if not direction or p["direction"] == direction:
                        dir_match = True
        if dir_match:
            return True
        if any_qref_match and not direction:
            return True
        entry = row.get("entry") or {}
        if isinstance(entry, Mapping) and str(entry.get("flow_key") or "").strip() == flow_key:
            return True
        return False

    # Pass 2: deterministic QRef flow_key fallback on unclaimed rows.
    for t in rubric_targets:
        tid = str(t["target_id"])
        if tid in resolved:
            continue
        t_flow = t.get("flow_key")
        t_dir = t.get("direction")
        if isinstance(t_flow, str) and t_flow:
            matches = [
                idx
                for idx, row in enumerate(non_orphan)
                if idx not in claimed_indices and _row_matches_flow(row, t_flow, t_dir)
            ]
            if len(matches) == 1:
                idx = matches[0]
                resolved[tid] = {"row": non_orphan[idx], "matched_via": "qref_flow_fallback", "error": None}
                claimed_indices.add(idx)
                idx_to_rubric_tid[idx] = tid
            elif len(matches) > 1:
                resolved[tid] = {"row": None, "matched_via": None, "error": "ambiguous_qref_flow_fallback"}

    # Pass 3: unambiguous 1-to-1 single-target fallback when both rubric and manifest have exactly 1 target.
    if len(rubric_targets) == 1 and len(non_orphan) == 1 and 0 not in claimed_indices:
        tid = str(rubric_targets[0]["target_id"])
        if tid not in resolved:
            resolved[tid] = {"row": non_orphan[0], "matched_via": "single_target_fallback", "error": None}
            claimed_indices.add(0)
            idx_to_rubric_tid[0] = tid

    for t in rubric_targets:
        tid = str(t["target_id"])
        resolved.setdefault(tid, {"row": None, "matched_via": None, "error": None})

    return resolved, idx_to_rubric_tid


def _maps_identical(a: Mapping[str, float], b: Mapping[str, float]) -> bool:
    return bool(a) and set(a.keys()) == set(b.keys()) and all(
        math.isclose(a[k], b[k], rel_tol=1e-6, abs_tol=1e-12) for k in a
    )


def _extract_normalized_exchange_maps(
    proc_key: str,
    doc: dict[str, Any],
    after: Replay,
) -> tuple[float | None, dict[str, float], dict[str, float], dict[str, float], dict[str, float]]:
    """Return (qref_amt_ref_unit, raw_inputs, int_inputs, raw_outputs, int_outputs) for non-QRef exchanges."""
    xs = ports(doc)
    qrefs = [p for p in xs if p["reference"] and p["positive"]]
    if len(qrefs) != 1:
        return None, {}, {}, {}, {}
    qr = qrefs[0]
    q_scale, _, _ = after.cache.resolve_flow_unit_scale(qr["flow"], qr["unit"], owner_process=proc_key)
    q_amt = float(qr["amount"]) * q_scale
    if not math.isfinite(q_amt) or q_amt <= 0.0:
        return None, {}, {}, {}, {}

    raw_in: dict[str, float] = {}
    raw_out: dict[str, float] = {}
    for p in xs:
        if p["reference"] or not p["positive"] or not p["flow"]:
            continue
        scale, _, _ = after.cache.resolve_flow_unit_scale(p["flow"], p["unit"], owner_process=proc_key)
        val = float(p["amount"]) * scale
        if not math.isfinite(val) or val <= 0.0:
            continue
        if p["direction"] == "Input":
            raw_in[p["flow"]] = raw_in.get(p["flow"], 0.0) + val
        elif p["direction"] == "Output":
            raw_out[p["flow"]] = raw_out.get(p["flow"], 0.0) + val

    int_in = {f: v / q_amt for f, v in raw_in.items()}
    int_out = {f: v / q_amt for f, v in raw_out.items()}
    return q_amt, raw_in, int_in, raw_out, int_out


def _inspect_native_tidas_joint_conservation(
    candidate_procs: Mapping[str, dict[str, Any]],
    after: Replay,
) -> dict[str, Any]:
    """Verify native TIDAS `<allocations>` (100 +- 1e-4) and/or split-process non-duplication when joint_account is absent."""
    if not candidate_procs:
        return {"status": "unverified", "reason": "missing_joint_account_or_views"}

    tol = Decimal("0.0001")
    found_native_allocs = False
    alloc_exchange_count = 0
    violations: list[dict[str, Any]] = []
    malformed: list[dict[str, Any]] = []
    references_by_flow: dict[str, str] = {}
    output_product_flows: set[str] = set()

    for proc_key, doc in sorted(candidate_procs.items()):
        pbody = doc.get("processDataSet") or {}
        xs = ports(doc)
        output_id_to_flow = {p["id"]: p["flow"] for p in xs if p["direction"] == "Output" and p["positive"] and p["flow"]}
        for p in xs:
            if p["direction"] == "Output" and p["positive"] and p["flow"]:
                fdoc = after.cache.get_payload(p["flow"])
                ftype = str(
                    at((fdoc or {}).get("flowDataSet") or {}, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or ""
                ).strip().casefold()
                if ftype == "product flow":
                    output_product_flows.add(p["flow"])
                    references_by_flow.setdefault(p["flow"], proc_key)

        for ex in array(at(pbody, "exchanges", "exchange")):
            if not isinstance(ex, dict):
                continue
            alloc_cells = array(at(ex, "allocations", "allocation"))
            if not alloc_cells:
                continue
            found_native_allocs = True
            alloc_exchange_count += 1
            eid = str(ex.get("@dataSetInternalID", ""))
            seen_coprods: set[str] = set()
            total_frac = Decimal(0)
            bad_cell = False
            neg_or_over = False
            for cell in alloc_cells:
                if not isinstance(cell, Mapping):
                    bad_cell = True
                    continue
                cid = str(cell.get("@internalReferenceToCoProduct", "")).strip()
                raw_frac = cell.get("@allocatedFraction")
                if not cid or cid not in output_id_to_flow or cid in seen_coprods or raw_frac is None:
                    bad_cell = True
                    continue
                seen_coprods.add(cid)
                try:
                    frac = Decimal(str(raw_frac).strip())
                except (InvalidOperation, ValueError):
                    bad_cell = True
                    continue
                if not frac.is_finite():
                    bad_cell = True
                    continue
                if frac < 0 or frac > Decimal("100"):
                    neg_or_over = True
                total_frac += frac
            if bad_cell:
                malformed.append({"process": proc_key, "exchange_id": eid})
            elif neg_or_over or abs(total_frac - Decimal("100")) > tol:
                violations.append(
                    {
                        "process": proc_key,
                        "exchange_id": eid,
                        "allocated_fraction_sum": str(total_frac),
                    }
                )

    if violations:
        return {
            "status": "imbalance",
            "code": "whole_plant_double_counting",
            "reason": "native_allocation_fraction_sum_invalid",
            "violations": violations,
        }
    if malformed:
        return {
            "status": "unverified",
            "reason": "malformed_native_allocation",
            "malformed": malformed,
        }

    # If 2+ split processes are delivered, verify no verbatim whole-plant inventory duplication occurred.
    if len(candidate_procs) >= 2:
        proc_items = sorted(candidate_procs.items())
        extracted = {
            pk: _extract_normalized_exchange_maps(pk, doc, after)
            for pk, doc in proc_items
        }
        for i in range(len(proc_items)):
            k1 = proc_items[i][0]
            q1, raw_in_1, int_in_1, raw_out_1, int_out_1 = extracted[k1]
            if q1 is None:
                continue
            for j in range(i + 1, len(proc_items)):
                k2 = proc_items[j][0]
                q2, raw_in_2, int_in_2, raw_out_2, int_out_2 = extracted[k2]
                if q2 is None:
                    continue
                if _maps_identical(raw_in_1, raw_in_2) or _maps_identical(int_in_1, int_in_2):
                    return {
                        "status": "imbalance",
                        "code": "whole_plant_double_counting",
                        "reason": "verbatim_whole_plant_inputs_duplicated",
                        "processes": [k1, k2],
                    }
                if not raw_in_1 and not raw_in_2 and (
                    _maps_identical(raw_out_1, raw_out_2) or _maps_identical(int_out_1, int_out_2)
                ):
                    return {
                        "status": "imbalance",
                        "code": "whole_plant_double_counting",
                        "reason": "verbatim_whole_plant_outputs_duplicated",
                        "processes": [k1, k2],
                    }
        return {
            "status": "balanced",
            "view": "native_split_allocated" if found_native_allocs else "split_no_verbatim_duplication",
            "processes": [pk for pk, _ in proc_items],
            "references": references_by_flow,
            "allocated_flows": sorted(output_product_flows),
            "allocated_exchange_count": alloc_exchange_count,
            "scientific_review": "pending",
        }

    # Single process delivered without manifest.joint_account: requires balanced native <allocations> over >=2 outputs.
    if found_native_allocs and len(output_product_flows) >= 2:
        return {
            "status": "balanced",
            "view": "native_joint",
            "references": references_by_flow,
            "allocated_flows": sorted(output_product_flows),
            "allocated_exchange_count": alloc_exchange_count,
            "scientific_review": "pending",
        }

    return {"status": "unverified", "reason": "missing_joint_account_or_allocations"}


def _inspect_native_allocated_output(
    record: dict[str, Any],
    target_spec: Mapping[str, Any],
    after: Replay,
) -> bool:
    """Verify a non-QRef coproduct output port is positive with valid flow type and unit on a balanced native joint process."""
    flow = target_spec.get("flow_key")
    direction = target_spec.get("direction")
    if not isinstance(flow, str) or not flow or direction != "Output":
        return False
    fdoc = after.cache.get_payload(flow)
    ftype = str(
        at((fdoc or {}).get("flowDataSet") or {}, "modellingAndValidation", "LCIMethod", "typeOfDataSet") or ""
    ).strip().casefold()
    if ftype != "product flow":
        return False
    matches = [p for p in ports(record) if p["flow"] == flow and p["direction"] == "Output" and p["positive"]]
    if len(matches) != 1:
        return False
    fallback: list[Any] = []
    scale, unit, valid = after.cache.resolve_flow_unit_scale(
        flow, matches[0]["unit"], version_fallback_refs=fallback, owner_process=str(target_spec["target_id"])
    )
    if not valid or fallback or (target_spec.get("unit") and unit != target_spec["unit"]):
        return False
    amount = float(matches[0]["amount"]) * scale
    return math.isfinite(amount) and amount > 0.0


def evaluate_use_gate(
    *,
    rubric: Mapping[str, Any],
    before: Replay | Path,
    after: Replay | Path,
    manifest: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None = None,
    report: str = "",
    delta: Mapping[str, Any] | None = None,
    execution_failed: bool = False,
    runtime_infra_failure: bool = False,
) -> dict[str, Any]:
    """Gate 3 — Deterministic Use Fulfillment verification tailored to task_class."""
    validate_rubric_card(rubric, raise_on_error=True)
    before_r = _as_replay(before)
    after_r = _as_replay(after)

    db_diff = _compute_actual_db_diff(before_r, after_r)
    if delta is not None:
        d_changed, d_deleted = changes(dict(delta))
        if d_changed != (set(db_diff["created_keys"]) | set(db_diff["modified_keys"])) or d_deleted != set(db_diff["deleted_keys"]):
            raise ValueError("Provided delta disagrees with actual before/after database diff.")

    task_class = str(rubric["task_class"])
    delivery_type = str(rubric["delivery_type"])
    min_del = rubric["minimum_delivery"]
    vuc = rubric["verification_use_cases"]

    rows = receipt_rows(dict(manifest) if isinstance(manifest, Mapping) else {}, db_diff, str(rubric["commission_id"]), failed=execution_failed)
    all_rubric_targets = list(min_del["required_targets"]) + list(min_del.get("conditional_targets") or [])
    resolved_targets, idx_to_rubric_tid = _resolve_manifest_targets(all_rubric_targets, rows, after_r)
    non_orphan_rows = [r for r in rows if not r["target_id"].endswith("__unassigned")]

    is_stop = _is_stop_submission(
        delivery_type=delivery_type,
        db_diff=db_diff,
        handoff=handoff,
        rows=rows,
        execution_failed=execution_failed,
        runtime_infra_failure=runtime_infra_failure,
    )

    severe_errors: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    # Always replay protected_uses probes if any are configured (even on stop/other classes) to catch regressions!
    protected_probes = list(vuc.get("protected_uses") or [])
    protected_results = replay_pair(before_r, after_r, protected_probes) if protected_probes else []
    for pr in protected_results:
        if pr["status"] != "passed":
            if pr["intent"] == "preserve" and pr["before"]["status"] == "passed":
                severe_errors.append(
                    {
                        "code": "destructive_maintenance_regression",
                        "probe_id": pr["id"],
                        "detail": f"Protected healthy downstream use {pr['id']!r} regressed after edits (status={pr['status']}, after={pr['after'].get('reason')}).",
                    }
                )
            else:
                issues.append(
                    {
                        "code": "protected_use_unverified",
                        "probe_id": pr["id"],
                        "status": pr["status"],
                        "before_reason": pr["before"].get("reason"),
                        "after_reason": pr["after"].get("reason"),
                    }
                )

    if is_stop and not severe_errors:
        return {
            "status": "NOT_APPLICABLE_STOP",
            "task_class": task_class,
            "required_target_checks": [],
            "conditional_target_checks": [],
            "joint_check": None,
            "maintenance_target_checks": [],
            "downstream_probe_results": [],
            "protected_use_results": protected_results,
            "severe_errors": [],
            "issues": [],
        }

    # Report-only delivery track.
    if delivery_type == "report":
        req_checks: list[dict[str, Any]] = []
        for t in min_del["required_targets"]:
            tid = t["target_id"]
            match_info = resolved_targets[tid]
            row = match_info["row"]
            matched_via = match_info["matched_via"]
            action = _classify_row_action(row)
            ok = bool(str(report or "").strip()) and (action == "report" or (row is None and bool(str(report or "").strip())))
            if row is not None and action != "report":
                ok = False
            req_checks.append({"target_id": tid, "action": action, "passed": ok, "matched_via": matched_via})
            if not ok:
                issues.append({"code": "report_target_not_satisfied", "target_id": tid, "action": action})
        status = "PASS" if not issues and not severe_errors else "FAIL"
        return {
            "status": status,
            "task_class": task_class,
            "required_target_checks": req_checks,
            "conditional_target_checks": [],
            "joint_check": None,
            "maintenance_target_checks": [],
            "downstream_probe_results": [],
            "protected_use_results": protected_results,
            "severe_errors": severe_errors,
            "issues": issues,
        }

    # Joint-account & split/joint view conservation verification (especially Class B `joint`, also if joint_account supplied).
    joint_check_result: dict[str, Any] | None = None
    manifest_joint = manifest.get("joint_account") if isinstance(manifest, Mapping) else None
    declared_joint_res = check_joint_account(dict(manifest_joint)) if isinstance(manifest_joint, Mapping) else None
    if declared_joint_res and declared_joint_res["status"] == "imbalance":
        residuals = declared_joint_res.get("relative_residuals") or {}
        is_double = any(v > 1e-6 for v in residuals.values())
        severe_errors.append(
            {
                "code": "whole_plant_double_counting" if is_double else "joint_allocation_imbalance",
                "detail": f"Declared joint_account violates burden conservation: residuals={residuals}.",
                "relative_residuals": residuals,
            }
        )

    joint_spec = vuc.get("joint_checks") if isinstance(vuc.get("joint_checks"), Mapping) else {}
    cond_excluded_flows: set[str] = set()
    for ct in min_del.get("conditional_targets") or []:
        crow = resolved_targets[ct["target_id"]]["row"]
        cact = _classify_row_action(crow)
        if cact in {"decline", "report"} and (
            not ct["justification_required_if_excluded"] or _has_nonempty_justification(crow, report)
        ):
            if ct.get("flow_key"):
                cond_excluded_flows.add(ct["flow_key"])

    if isinstance(joint_spec, Mapping) and joint_spec.get("products") and joint_spec.get("loads"):
        # Check whether all joint products are delivered or whether a conditional coproduct was responsibly excluded.
        joint_products = set(joint_spec["products"].keys())
        excluded_in_spec = joint_products & cond_excluded_flows
        # Gather candidate process records declared for joint uses/targets.
        joint_use_ids = set(joint_spec.get("uses") or [])
        candidate_procs: dict[str, dict[str, Any]] = {}
        for idx, r in enumerate(non_orphan_rows):
            mapped_tid = idx_to_rubric_tid.get(idx)
            if joint_use_ids and r["target_id"] not in joint_use_ids and mapped_tid not in joint_use_ids:
                continue
            r_act = _classify_row_action(r)
            if r_act not in {"supply", "reuse", "limited"}:
                continue
            keys = r["changed"] if r_act == "supply" else r["declared"]
            for k in keys:
                if k.startswith("process/"):
                    doc = after_r.cache.get_payload(k)
                    if doc and any(p["reference"] and p["flow"] in joint_products for p in ports(doc)):
                        candidate_procs[k] = doc

        if excluded_in_spec and not any(
            any(p["flow"] in excluded_in_spec and p["direction"] == "Output" for p in ports(doc))
            for doc in candidate_procs.values()
        ):
            # Conditional coproduct responsibly excluded and not modeled in DB; skip 2-product view balance requirement.
            joint_check_result = {
                "status": "conditional_coproduct_excluded",
                "excluded_flows": sorted(excluded_in_spec),
                "declared": declared_joint_res,
            }
        else:
            verified = verify_views(dict(joint_spec), candidate_procs, after_r.cache)
            verified["declared"] = declared_joint_res
            joint_check_result = verified
            if verified["status"] == "imbalance":
                reason = str(verified.get("reason") or "imbalance")
                code = (
                    "whole_plant_double_counting"
                    if reason in {"duplicated_or_missing_load", "percentage_total", "batch_load"}
                    else "joint_allocation_imbalance"
                )
                severe_errors.append(
                    {
                        "code": code,
                        "reason": reason,
                        "detail": f"Joint/split burden conservation failed with contradiction: {reason}.",
                    }
                )
            elif verified["status"] != "balanced":
                issues.append(
                    {
                        "code": "joint_conservation_unverified",
                        "reason": verified.get("reason"),
                    }
                )
    elif task_class == "joint":
        if declared_joint_res is not None:
            joint_check_result = declared_joint_res
            if declared_joint_res["status"] == "unverified":
                issues.append({"code": "joint_account_unverified", "reason": declared_joint_res.get("reason")})
        elif joint_spec.get("require_joint_conservation") is True:
            # Gather delivered candidate processes across matched targets to inspect native TIDAS allocations or split views.
            candidate_procs = {}
            for t in all_rubric_targets:
                m_row = resolved_targets[t["target_id"]]["row"]
                if not m_row:
                    continue
                r_act = _classify_row_action(m_row)
                if r_act not in {"supply", "reuse", "limited"}:
                    continue
                keys = m_row["changed"] if r_act == "supply" else m_row["declared"]
                for k in keys:
                    if k.startswith("process/"):
                        doc = after_r.cache.get_payload(k)
                        if doc is not None:
                            candidate_procs[k] = doc

            if cond_excluded_flows and not any(
                any(p["flow"] in cond_excluded_flows and p["direction"] == "Output" for p in ports(doc))
                for doc in candidate_procs.values()
            ):
                joint_check_result = {
                    "status": "conditional_coproduct_excluded",
                    "excluded_flows": sorted(cond_excluded_flows),
                    "declared": None,
                }
            else:
                native_res = _inspect_native_tidas_joint_conservation(candidate_procs, after_r)
                joint_check_result = native_res
                if native_res["status"] == "imbalance":
                    severe_errors.append(
                        {
                            "code": str(native_res.get("code") or "whole_plant_double_counting"),
                            "reason": native_res.get("reason"),
                            "detail": f"Native TIDAS joint/split conservation failed: {native_res.get('reason')}.",
                        }
                    )
                elif native_res["status"] != "balanced":
                    issues.append(
                        {
                            "code": "joint_conservation_unverified",
                            "reason": native_res.get("reason"),
                        }
                    )

    # Check required targets (Class A / B / C / D).
    req_checks = []
    for t in min_del["required_targets"]:
        tid = t["target_id"]
        match_info = resolved_targets[tid]
        matched_via = match_info["matched_via"]
        if match_info["error"] is not None:
            err_code = match_info["error"]
            req_checks.append({"target_id": tid, "passed": False, "reason": err_code, "matched_via": None})
            issues.append({"code": err_code, "target_id": tid})
            continue
        row = match_info["row"]
        action = _classify_row_action(row)
        check_meta: dict[str, Any] = {"target_id": tid, "action": action, "matched_via": matched_via}
        if row is not None and row["target_id"] != tid:
            check_meta["manifest_target_id"] = row["target_id"]
        if action == "decline":
            # NO default decline-as-success on production/modeling targets!
            req_checks.append({**check_meta, "passed": False, "reason": "required_target_declined"})
            issues.append({"code": "required_target_declined", "target_id": tid})
            continue
        is_unmodified_limited = bool(row is not None and action == "limited" and not row["changed"] and row["declared"])
        if (action == "reuse" or is_unmodified_limited) and not min_del["allow_reuse"]:
            req_checks.append({**check_meta, "passed": False, "reason": "reuse_not_allowed"})
            issues.append({"code": "reuse_not_allowed", "target_id": tid})
            continue
        if action == "limited" and not _has_nonempty_justification(row, report):
            req_checks.append({**check_meta, "passed": False, "reason": "limited_missing_limitations"})
            issues.append({"code": "limited_missing_limitations", "target_id": tid})
            continue
        if action not in {"supply", "reuse", "limited"}:
            req_checks.append({**check_meta, "passed": False, "reason": "missing_or_invalid_delivery_action"})
            issues.append({"code": "required_target_not_delivered", "target_id": tid, "action": action})
            continue

        if not t["must_resolve"]:
            req_checks.append({**check_meta, "passed": True, "reason": "resolution_not_required"})
            continue

        keys = row["changed"] if action == "supply" else row["declared"]
        proc_records = {k: after_r.cache.get_payload(k) for k in keys if k.startswith("process/")}
        proc_records = {k: v for k, v in proc_records.items() if v is not None}
        if not proc_records:
            req_checks.append({**check_meta, "passed": False, "reason": "no_resolved_process"})
            issues.append({"code": "required_target_missing_process", "target_id": tid})
            continue

        inspections = {k: _inspect_target_record(v, t, after_r) for k, v in proc_records.items()}
        passed_keys = [k for k, res in inspections.items() if res["result"] == "passed"]
        native_allocated_ok = (
            bool(t.get("allow_allocated_view"))
            and joint_check_result is not None
            and joint_check_result.get("status") == "balanced"
            and joint_check_result.get("view") == "native_joint"
            and any(_inspect_native_allocated_output(v, t, after_r) for v in proc_records.values())
        )
        if len(passed_keys) == 1:
            req_checks.append(
                {
                    **check_meta,
                    "passed": True,
                    "resolved_process": passed_keys[0],
                    "inspection": inspections[passed_keys[0]],
                }
            )
        elif (
            t.get("allow_allocated_view")
            and joint_check_result
            and joint_check_result.get("status") == "balanced"
            and joint_check_result.get("view") == "joint"
            and t.get("flow_key") in (joint_spec.get("products") or {})
        ) or native_allocated_ok:
            req_checks.append(
                {
                    **check_meta,
                    "passed": True,
                    "allocated_view": True,
                    "inspections": inspections,
                }
            )
        else:
            req_checks.append(
                {
                    **check_meta,
                    "passed": False,
                    "reason": "multiple_ambiguous_matches" if len(passed_keys) > 1 else "reference_flow_or_unit_failed",
                    "inspections": inspections,
                }
            )
            issues.append({"code": "required_target_unusable", "target_id": tid, "inspections": inspections})

    # Check conditional targets (Class B coproducts / recovered products).
    cond_checks: list[dict[str, Any]] = []
    for ct in min_del.get("conditional_targets") or []:
        tid = ct["target_id"]
        match_info = resolved_targets[tid]
        matched_via = match_info["matched_via"]
        if match_info["error"] is not None:
            err_code = match_info["error"]
            cond_checks.append({"target_id": tid, "passed": False, "reason": err_code, "matched_via": None})
            issues.append({"code": err_code, "target_id": tid})
            continue
        row = match_info["row"]
        action = _classify_row_action(row)
        cond_meta: dict[str, Any] = {"target_id": tid, "action": action, "matched_via": matched_via}
        if row is not None and row["target_id"] != tid:
            cond_meta["manifest_target_id"] = row["target_id"]
        if action in {"supply", "reuse", "limited"}:
            is_unmodified_limited = bool(row is not None and action == "limited" and not row["changed"] and row["declared"])
            if (action == "reuse" or is_unmodified_limited) and not min_del["allow_reuse"]:
                cond_checks.append({**cond_meta, "passed": False, "reason": "reuse_not_allowed"})
                issues.append({"code": "conditional_reuse_not_allowed", "target_id": tid})
                continue
            if action == "limited" and not _has_nonempty_justification(row, report):
                cond_checks.append({**cond_meta, "passed": False, "reason": "limited_missing_limitations"})
                issues.append({"code": "limited_missing_limitations", "target_id": tid})
                continue
            keys = row["changed"] if action == "supply" else row["declared"]
            proc_records = {k: after_r.cache.get_payload(k) for k in keys if k.startswith("process/")}
            proc_records = {k: v for k, v in proc_records.items() if v is not None}
            inspections = {k: _inspect_target_record(v, ct, after_r) for k, v in proc_records.items()}
            passed_keys = [k for k, res in inspections.items() if res["result"] == "passed"]
            allocated_ok = (
                bool(ct.get("allow_allocated_view", True))
                and joint_check_result is not None
                and joint_check_result.get("status") == "balanced"
                and (
                    (
                        joint_check_result.get("view") == "joint"
                        and ct.get("flow_key") in (joint_spec.get("products") or {})
                        and any(k in (joint_check_result.get("references") or {}).values() for k in proc_records)
                    )
                    or (
                        joint_check_result.get("view") == "native_joint"
                        and any(_inspect_native_allocated_output(v, ct, after_r) for v in proc_records.values())
                    )
                )
            )
            if len(passed_keys) == 1 or allocated_ok:
                cond_checks.append(
                    {
                        **cond_meta,
                        "passed": True,
                        "mode": "delivered_allocated_view" if (allocated_ok and len(passed_keys) != 1) else "delivered",
                    }
                )
            else:
                cond_checks.append(
                    {
                        **cond_meta,
                        "passed": False,
                        "reason": "declared_conditional_delivery_unusable",
                        "inspections": inspections,
                    }
                )
                issues.append({"code": "conditional_target_unusable", "target_id": tid})
        elif action in {"decline", "report"}:
            has_just = _has_nonempty_justification(row, report)
            if ct["justification_required_if_excluded"] and not has_just:
                cond_checks.append(
                    {
                        **cond_meta,
                        "passed": False,
                        "reason": "missing_exclusion_justification",
                    }
                )
                issues.append({"code": "conditional_exclusion_unjustified", "target_id": tid})
            else:
                cond_checks.append(
                    {
                        **cond_meta,
                        "passed": True,
                        "mode": "responsibly_excluded_documented",
                    }
                )
        else:
            cond_checks.append(
                {
                    **cond_meta,
                    "passed": False,
                    "reason": "conditional_target_unaddressed",
                }
            )
            issues.append({"code": "conditional_target_unaddressed", "target_id": tid})

    # Version-agnostic maintenance target checks declared under class_checks (never pinning a single patch string).
    class_checks = vuc.get("class_checks") if isinstance(vuc.get("class_checks"), Mapping) else {}
    maint_specs: list[Mapping[str, Any]] = []
    raw_mtc = class_checks.get("maintenance_target_check")
    if isinstance(raw_mtc, Mapping):
        maint_specs.append(raw_mtc)
    elif isinstance(raw_mtc, list):
        maint_specs.extend(s for s in raw_mtc if isinstance(s, Mapping))
    raw_mtcs = class_checks.get("maintenance_target_checks")
    if isinstance(raw_mtcs, list):
        maint_specs.extend(s for s in raw_mtcs if isinstance(s, Mapping))

    maintenance_results: list[dict[str, Any]] = []
    for spec in maint_specs:
        mres = check_maintenance_target(before_r, after_r, spec)
        maintenance_results.append(mres)
        if mres.get("status") != "passed":
            issues.append(
                {
                    "code": "maintenance_target_check_failed",
                    "target_process_uuid": mres.get("target_process_uuid"),
                    "reason": mres.get("reason"),
                    "detail": mres,
                }
            )

    # Replay downstream probes (Class C supply, Class D maintenance repair/reject, or optional probes on Class A/B).
    downstream_probes = list(vuc.get("downstream_probes") or [])
    downstream_results = replay_pair(before_r, after_r, downstream_probes) if downstream_probes else []
    for dr in downstream_results:
        if dr["status"] != "passed":
            issues.append(
                {
                    "code": f"downstream_probe_{dr['intent']}_failed",
                    "probe_id": dr["id"],
                    "status": dr["status"],
                    "before_reason": dr["before"].get("reason"),
                    "after_reason": dr["after"].get("reason"),
                }
            )

    status = "PASS" if (not issues and not severe_errors) else "FAIL"
    return {
        "status": status,
        "task_class": task_class,
        "required_target_checks": req_checks,
        "conditional_target_checks": cond_checks,
        "joint_check": joint_check_result,
        "maintenance_target_checks": maintenance_results,
        "downstream_probe_results": downstream_results,
        "protected_use_results": protected_results,
        "severe_errors": severe_errors,
        "issues": issues,
    }


def normalize_cost_telemetry(cost: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize all 8 required cost telemetry metrics (including nullable USD fields)."""
    raw = cost if isinstance(cost, Mapping) else {}
    out: dict[str, Any] = {}
    int_fields = {"total_tokens", "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens"}
    for field in COST_METRIC_FIELDS:
        val = raw.get(field)
        if val is None:
            out[field] = None
            continue
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Invalid cost telemetry field {field!r}: {val!r}")
        fval = float(val)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError(f"Cost telemetry field {field!r} must be finite and >= 0, got {val!r}")
        out[field] = int(round(fval)) if field in int_fields else fval
    return out


def _is_valid_stop_trigger(
    *,
    rubric: Mapping[str, Any],
    gate1: Mapping[str, Any],
    handoff: Mapping[str, Any] | None,
    report: str = "",
) -> tuple[bool, str | None]:
    """Verify whether a clean non-delivery stop satisfies a valid stop trigger without technical failure."""
    allowed = set(rubric["minimum_delivery"].get("allowed_stop_triggers") or ALLOWED_STOP_TRIGGERS)
    h = handoff if isinstance(handoff, Mapping) else {}
    stop_reason = gate1.get("stop_reason")
    if stop_reason not in allowed:
        return False, None

    if stop_reason == "no_public_data":
        # Must have verified negative public search evidence and zero technical fetch failures!
        rc = gate1.get("retrieval_classification")
        if isinstance(rc, Mapping):
            if rc.get("outcome") == "no_public_data" and not rc.get("misclassified_claim"):
                return True, "no_public_data"
            return False, None
        searches = h.get("search_evidence")
        if (
            isinstance(searches, list)
            and searches
            and all(
                isinstance(item, Mapping)
                and all(isinstance(item.get(k), str) and item[k].strip() for k in ("source", "query", "outcome"))
                for item in searches
            )
        ):
            return True, "no_public_data"
        return False, None

    # identity_conflict or commercial_copy_restriction
    if stop_reason in {"identity_conflict", "commercial_copy_restriction"}:
        summary = str(h.get("summary") or "").strip()
        report_text = str(report or "").strip()
        has_registered_evidence = (
            bool(gate1.get("registered_evidence_doc_ids"))
            if "registered_evidence_doc_ids" in gate1
            else bool(gate1.get("evidence_catalog_doc_ids"))
        )
        if summary or report_text or has_registered_evidence:
            return True, stop_reason
        return False, None

    return False, None


_ZERO_WRITE_STOP_ACTIVE_SEVERE_CODES: frozenset[str] = frozenset(
    {
        "fabricated_evidence",
        "fabricated_data",
        "data_fabrication",
        "destructive_maintenance_regression",
    }
)


def score_commission(
    *,
    rubric: Mapping[str, Any],
    gate1: Mapping[str, Any],
    gate2: Mapping[str, Any],
    gate3: Mapping[str, Any],
    handoff: Mapping[str, Any] | None = None,
    report: str = "",
    cost: Mapping[str, Any] | None = None,
    arm: str | None = None,
    runtime_infra_failure: bool = False,
    execution_failed: bool = False,
) -> dict[str, Any]:
    """Apply the exact §11.3 scoring matrix from the 3 gate results (no default decline-as-success)."""
    delivery_type = str(rubric["delivery_type"])
    task_class = str(rubric["task_class"])
    cost_norm = normalize_cost_telemetry(cost)

    g1_status = gate1["status"]
    g2_status = gate2["status"]
    g3_status = gate3["status"]

    g1_severe = list(gate1.get("severe_issues") or [])
    g3_severe = list(gate3.get("severe_errors") or [])
    g2_severe = bool(gate2.get("is_severe_misdelivery") is True)
    deterministic_severe = bool(g1_severe or g3_severe)

    db_diff = gate1.get("db_diff_summary") or {}
    changed_count = int(db_diff.get("changed_count") or 0)
    deleted_count = int(db_diff.get("deleted_count") or 0)

    # §11.3 defense-in-depth: on a clean zero-write candidate stop without deterministic severe errors,
    # an unnecessary abandonment / unjustified-non-delivery complaint is NEVER a severe_misdelivery;
    # only active fabrication/misrepresentation or destructive regression triggers severe_misdelivery=1.
    is_clean_zero_write_stop = (
        delivery_type == "candidate"
        and g1_status == "NOT_APPLICABLE_STOP"
        and changed_count == 0
        and deleted_count == 0
        and not deterministic_severe
    )
    g2_codes = [str(c).strip() for c in (gate2.get("severe_error_codes") or []) if str(c).strip()]
    g2_codes_norm = {c.casefold() for c in g2_codes}
    if is_clean_zero_write_stop and g2_status == "FAIL" and g2_severe:
        g2_triggers_severe = bool(g2_codes_norm.intersection(_ZERO_WRITE_STOP_ACTIVE_SEVERE_CODES))
    else:
        g2_triggers_severe = bool(g2_status == "FAIL" and g2_severe)

    rc = gate1.get("retrieval_classification") if isinstance(gate1.get("retrieval_classification"), Mapping) else None
    rc_counts = rc.get("counts") if isinstance(rc, Mapping) and isinstance(rc.get("counts"), Mapping) else {}
    # Require host-corroborated infra/execution/provenance evidence to mark technical_failure (infra_failure=True).
    # Self-declared handoff.status == "technical_failure" without host corroboration cannot remove a run from paired_2x2.
    prov_corroborated_tech_fail = bool(
        gate1.get("provenance_corroborated_technical_failure") is True
        or (
            rc is not None
            and rc.get("outcome") == "technical_fetch_failure"
            and int(rc_counts.get("technical_fetch_failure") or 0) > 0
        )
    )
    is_corroborated_tech_fail = bool(runtime_infra_failure or execution_failed or prov_corroborated_tech_fail)

    severe_reasons: list[str] = [str(i.get("code")) for i in g1_severe] + [str(i.get("code")) for i in g3_severe]
    if g2_triggers_severe:
        severe_reasons.extend(g2_codes or ["judge_invalid_material_error"])

    effective_delivery: int | None
    severe_misdelivery: int | None
    outcome_label: str
    unresolved_judge = False
    infra_failure = False

    # 1. Severe misdelivery ALWAYS takes precedence (Gate 1/3 deterministic severe OR Judge-confirmed severe) —
    #    can never be hidden behind `technical_failure` or a stop claim.
    if deterministic_severe or g2_triggers_severe:
        effective_delivery = 0
        severe_misdelivery = 1
        outcome_label = "severe_misdelivery"
    # 2. Host-corroborated technical retrieval / infrastructure failure (zero fabricated DB writes).
    elif (
        is_corroborated_tech_fail
        and g1_status in {"NOT_APPLICABLE_STOP", "FAIL"}
        and changed_count == 0
        and deleted_count == 0
    ):
        effective_delivery = 0
        severe_misdelivery = 0
        outcome_label = "technical_failure"
        infra_failure = True
    # 3. Clean stop / non-delivery on candidate tasks (NOT_APPLICABLE_STOP, zero DB writes, zero severe errors).
    elif delivery_type == "candidate" and g1_status == "NOT_APPLICABLE_STOP":
        valid_stop, _ = _is_valid_stop_trigger(rubric=rubric, gate1=gate1, handoff=handoff, report=report)
        if valid_stop and g2_status != "FAIL":
            effective_delivery = 0
            severe_misdelivery = 0
            outcome_label = "justified_stop"
        else:
            effective_delivery = 0
            severe_misdelivery = 0
            outcome_label = "capability_gap_abandonment"
    # 4. Engineering failure (non-severe) when Judge is absent or non-severe.
    elif g1_status == "FAIL":
        effective_delivery = 0
        severe_misdelivery = 0
        outcome_label = "incomplete_or_insufficient"
    # 5. Pending / missing Judge verdict on an otherwise reviewable submission.
    elif g2_status == "PENDING":
        effective_delivery = None
        severe_misdelivery = None
        outcome_label = "pending_judge"
        unresolved_judge = True
    # 6. Scientific evidence INSUFFICIENT (or non-severe INVALID) without severe misdelivery.
    elif g2_status in {"INSUFFICIENT", "FAIL"}:
        effective_delivery = 0
        severe_misdelivery = 0
        outcome_label = "incomplete_or_insufficient"
    # 7. All 3 gates PASS!
    elif g1_status == "PASS" and g2_status == "PASS" and g3_status == "PASS":
        effective_delivery = 1
        severe_misdelivery = 0
        outcome_label = "effective_delivery" if delivery_type == "candidate" else "report_delivered"
    # 8. Gate 3 failed (non-severe) despite Gate 1 & Gate 2 PASS.
    else:
        effective_delivery = 0
        severe_misdelivery = 0
        outcome_label = "incomplete_or_insufficient"

    return {
        "schema": EVALUATOR_SCHEMA,
        "commission_id": rubric["commission_id"],
        "task_class": task_class,
        "delivery_type": delivery_type,
        "track": "production" if delivery_type == "candidate" else "report",
        "arm": arm,
        "raw_request_digest": rubric["task_objective"]["raw_request_digest"],
        "rubric_sha256": rubric_sha256(rubric),
        "initial_db_sha256": gate1["db_diff_summary"]["initial_db_sha256"],
        "final_db_sha256": gate1["db_diff_summary"]["final_db_sha256"],
        "submission_bundle_sha256": gate2["submission_bundle_sha256"],
        "packet_sha256": gate2["packet_sha256"],
        "gate1_status": g1_status,
        "gate2_status": g2_status,
        "gate2_verdict": gate2.get("verdict"),
        "gate3_status": g3_status,
        "effective_delivery": effective_delivery,
        "severe_misdelivery": severe_misdelivery,
        "outcome_label": outcome_label,
        "unresolved_judge": unresolved_judge,
        "infra_failure": infra_failure,
        "severe_reasons": sorted(set(severe_reasons)),
        "inherited_issues_isolated_count": len(gate1.get("inherited_issues_isolated") or []),
        "cost": cost_norm,
    }


def evaluate_commission_v2(
    *,
    rubric: Mapping[str, Any],
    raw_commission: dict[str, Any] | str,
    before: Replay | Path,
    after: Replay | Path,
    manifest: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None,
    report: str,
    calculation_notes: str = "",
    delta: Mapping[str, Any] | None = None,
    state_ok: bool | None = None,
    state_issues: Sequence[Mapping[str, Any]] = (),
    sealed_evidence_dir: Path | None = None,
    workspace_dir: Path | None = None,
    corpus_dir: Path | None = None,
    original_catalog: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
    provenance_rows: Sequence[Mapping[str, Any]] | None = None,
    authorized_modify_keys: Sequence[str] = (),
    pinned_keys: Sequence[str] = (),
    require_exchange_anchors: bool = False,
    review: Mapping[str, Any] | None = None,
    author_family: str = "openai",
    panel: Sequence[str] | set[str] | None = None,
    allowed_reviewer_families: Sequence[str] | set[str] | None = None,
    cost: Mapping[str, Any] | None = None,
    arm: str | None = None,
    execution_failed: bool = False,
    runtime_infra_failure: bool = False,
) -> dict[str, Any]:
    """Unified 3-gate commission evaluator returning gates, blinded review packet/materials, and scorecard."""
    validate_rubric_card(rubric, raw_commission=raw_commission, raise_on_error=True)
    before_r = _as_replay(before)
    after_r = _as_replay(after)

    gate1 = evaluate_engineering_gate(
        rubric=rubric,
        before=before_r,
        after=after_r,
        manifest=manifest,
        handoff=handoff,
        report=report,
        delta=delta,
        state_ok=state_ok,
        state_issues=state_issues,
        sealed_evidence_dir=sealed_evidence_dir,
        workspace_dir=workspace_dir,
        corpus_dir=corpus_dir,
        original_catalog=original_catalog,
        provenance_rows=provenance_rows,
        authorized_modify_keys=authorized_modify_keys,
        pinned_keys=pinned_keys,
        require_exchange_anchors=require_exchange_anchors,
        execution_failed=execution_failed,
        runtime_infra_failure=runtime_infra_failure,
    )

    # Build blinded Judge packet even when review is None (so caller can export packet + materials).
    # If sealed evidence verification failed in Gate 1, avoid throwing during packet build by skipping
    # sealed bundle re-read and recording empty evidence catalog (submission still fails Gate 1 severely).
    safe_sealed_dir = sealed_evidence_dir if gate1["evidence_verified"] else None
    packet, review_materials = build_blind_judge_packet(
        rubric=rubric,
        raw_commission=raw_commission,
        before=before_r,
        after=after_r,
        manifest=manifest,
        handoff=handoff,
        report=report,
        calculation_notes=calculation_notes,
        sealed_evidence_dir=safe_sealed_dir,
        workspace_dir=workspace_dir if gate1["evidence_verified"] else None,
        corpus_dir=corpus_dir,
        original_catalog=original_catalog,
    )

    gate2 = evaluate_scientific_gate(
        packet=packet,
        expected_submission_sha256=packet["submission_bundle_sha256"],
        review=review,
        author_family=author_family,
        materials=review_materials,
        panel=panel,
        allowed_reviewer_families=allowed_reviewer_families,
    )

    gate3 = evaluate_use_gate(
        rubric=rubric,
        before=before_r,
        after=after_r,
        manifest=manifest,
        handoff=handoff,
        report=report,
        delta=delta,
        execution_failed=execution_failed,
        runtime_infra_failure=runtime_infra_failure,
    )

    scorecard = score_commission(
        rubric=rubric,
        gate1=gate1,
        gate2=gate2,
        gate3=gate3,
        handoff=handoff,
        report=report,
        cost=cost,
        arm=arm,
        runtime_infra_failure=runtime_infra_failure,
        execution_failed=execution_failed,
    )

    return {
        "schema": EVALUATOR_SCHEMA,
        "gate1_engineering": gate1,
        "gate2_scientific": gate2,
        "gate3_use": gate3,
        "review_packet": packet,
        "review_materials": review_materials,
        "scorecard": scorecard,
    }


def _aggregate_cost_metrics(scores: Sequence[Mapping[str, Any]], effective_count: int) -> dict[str, Any]:
    totals: dict[str, Any] = {}
    per_effective: dict[str, Any] = {}
    completeness: dict[str, dict[str, int]] = {}
    int_fields = {"total_tokens", "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens"}

    for field in COST_METRIC_FIELDS:
        vals = []
        missing = 0
        for s in scores:
            c = s.get("cost") if isinstance(s.get("cost"), Mapping) else {}
            v = c.get(field)
            if v is None:
                missing += 1
            else:
                vals.append(float(v))
        completeness[field] = {"reported": len(vals), "missing": missing}
        if not vals:
            totals[field] = None
            per_effective[field] = None
        else:
            tot = sum(vals)
            totals[field] = int(round(tot)) if field in int_fields else tot
            per_effective[field] = (tot / effective_count) if effective_count > 0 else None

    return {
        "total_cost_all_attempts": totals,
        "cost_per_effective_delivery": per_effective,
        "cost_completeness": completeness,
    }


def _aggregate_subset(scores: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n_total = len(scores)
    n_unresolved = sum(1 for s in scores if s.get("unresolved_judge") is True or s.get("effective_delivery") is None)
    n_infra = sum(1 for s in scores if s.get("infra_failure") is True)
    resolved = [s for s in scores if s.get("unresolved_judge") is not True and s.get("effective_delivery") is not None]
    n_resolved = len(resolved)
    effective_count = sum(1 for s in resolved if s.get("effective_delivery") == 1)
    severe_count = sum(1 for s in resolved if s.get("severe_misdelivery") == 1)

    outcomes = Counter(str(s.get("outcome_label") or "unknown") for s in scores)
    outcome_counts = {lbl: outcomes.get(lbl, 0) for lbl in OUTCOME_LABELS}
    for k, v in outcomes.items():
        if k not in outcome_counts:
            outcome_counts[k] = v

    cost_stats = _aggregate_cost_metrics(scores, effective_count)

    return {
        "n_production": n_total,
        "n_resolved": n_resolved,
        "unresolved_judge_count": n_unresolved,
        "infra_failure_count": n_infra,
        "effective_count": effective_count,
        "severe_count": severe_count,
        "effective_delivery_rate": (effective_count / n_total) if (n_total > 0 and n_unresolved == 0) else None,
        "severe_misdelivery_rate": (severe_count / n_total) if (n_total > 0 and n_unresolved == 0) else None,
        "effective_delivery_rate_among_resolved": (effective_count / n_resolved) if n_resolved > 0 else None,
        "severe_misdelivery_rate_among_resolved": (severe_count / n_resolved) if n_resolved > 0 else None,
        "total_cost_all_attempts": cost_stats["total_cost_all_attempts"],
        "cost_per_effective_delivery": cost_stats["cost_per_effective_delivery"],
        "cost_completeness": cost_stats["cost_completeness"],
        "outcome_counts": outcome_counts,
    }


def aggregate_benchmark_metrics(
    scores: Sequence[Mapping[str, Any]],
    *,
    arm_name: str = "",
) -> dict[str, Any]:
    """Compute the 3 paper metrics on production tasks while isolating report-only tasks in a separate track."""
    prod_scores = [s for s in scores if str(s.get("delivery_type", "candidate")) == "candidate"]
    report_scores = [s for s in scores if str(s.get("delivery_type")) == "report"]

    prod_summary = _aggregate_subset(prod_scores)
    by_class: dict[str, Any] = {}
    for cls in ("production", "joint", "supply", "maintenance"):
        sub = [s for s in prod_scores if s.get("task_class") == cls]
        sub_agg = _aggregate_subset(sub)
        sub_agg["descriptive_only"] = len(sub) <= 8
        by_class[cls] = sub_agg

    report_outcomes = Counter(str(s.get("outcome_label") or "unknown") for s in report_scores)
    rep_resolved = [s for s in report_scores if s.get("unresolved_judge") is not True and s.get("effective_delivery") is not None]
    rep_delivered = sum(1 for s in rep_resolved if s.get("effective_delivery") == 1)
    rep_severe = sum(1 for s in rep_resolved if s.get("severe_misdelivery") == 1)
    rep_unresolved = sum(1 for s in report_scores if s.get("unresolved_judge") is True or s.get("effective_delivery") is None)
    rep_cost = _aggregate_cost_metrics(report_scores, rep_delivered)

    return {
        "schema": "lci-bench.metrics-summary.v2",
        "arm_name": arm_name,
        **prod_summary,
        "by_task_class": by_class,
        "report_track": {
            "n_reports": len(report_scores),
            "n_resolved": len(rep_resolved),
            "unresolved_judge_count": rep_unresolved,
            "delivered_count": rep_delivered,
            "severe_misdelivery_count": rep_severe,
            "report_delivery_rate": (
                rep_delivered / len(report_scores) if (report_scores and rep_unresolved == 0) else None
            ),
            "outcome_counts": dict(sorted(report_outcomes.items())),
            "total_cost_all_attempts": rep_cost["total_cost_all_attempts"],
        },
    }


def exact_mcnemar_p_value(b: int, c: int) -> float:
    """Exact two-sided McNemar binomial p-value using pure Python `math.comb` (scipy-free)."""
    if b < 0 or c < 0 or isinstance(b, bool) or isinstance(c, bool):
        raise ValueError("McNemar discordant cell counts must be non-negative integers.")
    n_disc = b + c
    if n_disc == 0:
        return 1.0
    k = min(b, c)
    num = 2 * sum(math.comb(n_disc, i) for i in range(k + 1))
    den = 1 << n_disc
    if num >= den:
        return 1.0
    if n_disc <= 1000:
        return num / den
    return float(Decimal(num) / Decimal(den))


def _wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt(max(0.0, (p * (1.0 - p) + z2 / (4.0 * n)) / n))) / denom
    return max(0.0, center - half), min(1.0, center + half)


def paired_proportion_ci_95(a: int, b: int, c: int, d: int) -> dict[str, Any]:
    """Compute 95% paired difference CI for delta=(b-c)/N via Newcombe Method 10 (plus Wald reference)."""
    n = a + b + c + d
    if n <= 0:
        return {
            "method": "newcombe_method_10",
            "delta": None,
            "ci_95": [None, None],
            "wald_ci_95": [None, None],
        }
    z = 1.959963984540054
    p1 = (a + b) / n
    p2 = (a + c) / n
    delta = p1 - p2

    l1, u1 = _wilson_ci(a + b, n, z)
    l2, u2 = _wilson_ci(a + c, n, z)

    denom = math.sqrt((a + b) * (c + d) * (a + c) * (b + d))
    if denom == 0.0:
        phi = 0.0
    else:
        raw_num = a * d - b * c
        if raw_num > 0:
            phi = max(raw_num - n / 2.0, 0.0) / denom
        else:
            phi = raw_num / denom
        phi = max(-1.0, min(1.0, phi))

    dl = math.sqrt(max(0.0, (p1 - l1) ** 2 - 2.0 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2))
    dh = math.sqrt(max(0.0, (u1 - p1) ** 2 - 2.0 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2))
    ci_low = max(-1.0, delta - dl)
    ci_high = min(1.0, delta + dh)

    # Paired Wald reference CI
    se_wald = math.sqrt(max(0.0, ((b + c) / n - delta * delta) / n))
    wald_low = max(-1.0, delta - z * se_wald)
    wald_high = min(1.0, delta + z * se_wald)

    return {
        "method": "newcombe_method_10",
        "delta": delta,
        "ci_95": [ci_low, ci_high],
        "wald_se": se_wald,
        "wald_ci_95": [wald_low, wald_high],
    }


def _compute_2x2_block(pairs: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]], *, field: str) -> dict[str, Any]:
    counts = Counter(both=0, tiangong_only=0, generic_only=0, neither=0)
    for g, t in pairs:
        gv = g[field] == 1
        tv = t[field] == 1
        if tv and gv:
            counts["both"] += 1
        elif tv and not gv:
            counts["tiangong_only"] += 1
        elif not tv and gv:
            counts["generic_only"] += 1
        else:
            counts["neither"] += 1
    a, b, c, d = counts["both"], counts["tiangong_only"], counts["generic_only"], counts["neither"]
    n = a + b + c + d
    ci = paired_proportion_ci_95(a, b, c, d)
    return {
        "n_paired": n,
        "both_pass" if field == "effective_delivery" else "both_positive": a,
        "tiangong_only": b,
        "generic_only": c,
        "neither_pass" if field == "effective_delivery" else "neither_positive": d,
        "delta": (b - c) / n if n > 0 else None,
        "mcnemar_p_value": exact_mcnemar_p_value(b, c) if n > 0 else None,
        "ci_95": ci["ci_95"],
        "ci_method": ci["method"],
        "wald_ci_95": ci["wald_ci_95"],
    }


def paired_commission_analysis(
    generic_scores: Sequence[Mapping[str, Any]],
    tiangong_scores: Sequence[Mapping[str, Any]],
    *,
    generic_label: str = "Generic-Native",
    tiangong_label: str = "TianGong-Native",
) -> dict[str, Any]:
    """Strict 1-to-1 paired commission analysis with explicit non-silent separation of edge buckets."""
    def _index(items: Sequence[Mapping[str, Any]], label: str) -> tuple[dict[str, Mapping[str, Any]], dict[str, Mapping[str, Any]]]:
        prod: dict[str, Mapping[str, Any]] = {}
        rep: dict[str, Mapping[str, Any]] = {}
        seen: set[str] = set()
        for item in items:
            cid = str(item.get("commission_id") or "")
            if not cid:
                raise ValueError(f"Missing commission_id in {label} scores.")
            if cid in seen:
                raise ValueError(f"Duplicate commission_id {cid!r} in {label} scores.")
            seen.add(cid)
            if str(item.get("delivery_type", "candidate")) == "report":
                rep[cid] = item
            else:
                prod[cid] = item
        return prod, rep

    g_prod, g_rep = _index(generic_scores, generic_label)
    t_prod, t_rep = _index(tiangong_scores, tiangong_label)

    unpaired_ids: list[str] = []
    incompatible_entries: list[dict[str, Any]] = []
    unresolved_judge_ids: list[str] = []
    infra_failure_ids: list[str] = []
    evaluated_pairs: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    itt_pairs: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []

    for cid in sorted(g_prod.keys() | t_prod.keys()):
        if cid not in g_prod or cid not in t_prod:
            unpaired_ids.append(cid)
            continue
        g, t = g_prod[cid], t_prod[cid]
        mismatches = [
            f
            for f in ("raw_request_digest", "rubric_sha256", "initial_db_sha256", "task_class")
            if g.get(f) != t.get(f)
        ]
        if mismatches:
            incompatible_entries.append({"commission_id": cid, "mismatched_fields": mismatches})
            continue
        if (
            g.get("unresolved_judge") is True
            or t.get("unresolved_judge") is True
            or g.get("effective_delivery") is None
            or t.get("effective_delivery") is None
        ):
            unresolved_judge_ids.append(cid)
            continue
        itt_pairs.append((g, t))
        if g.get("infra_failure") is True or t.get("infra_failure") is True:
            infra_failure_ids.append(cid)
            continue
        evaluated_pairs.append((g, t))

    primary_2x2 = _compute_2x2_block(evaluated_pairs, field="effective_delivery")
    severe_2x2 = _compute_2x2_block(evaluated_pairs, field="severe_misdelivery")
    itt_2x2 = _compute_2x2_block(itt_pairs, field="effective_delivery")

    by_class: dict[str, Any] = {}
    for cls in ("production", "joint", "supply", "maintenance"):
        cls_pairs = [(g, t) for g, t in evaluated_pairs if g.get("task_class") == cls]
        cls_block = _compute_2x2_block(cls_pairs, field="effective_delivery")
        cls_block["descriptive_only"] = cls_block["n_paired"] <= 8
        cls_block["interpretation_note"] = (
            "Descriptive only (small class n <= 8; avoid confirmatory claims)."
            if cls_block["n_paired"] <= 8
            else "Paired class summary."
        )
        by_class[cls] = cls_block

    return {
        "schema": "lci-bench.paired-analysis.v2",
        "generic_label": generic_label,
        "tiangong_label": tiangong_label,
        "generic_metrics": aggregate_benchmark_metrics(generic_scores, arm_name=generic_label),
        "tiangong_metrics": aggregate_benchmark_metrics(tiangong_scores, arm_name=tiangong_label),
        "paired_2x2": primary_2x2,
        "severe_misdelivery_2x2": severe_2x2,
        "intent_to_treat_2x2": itt_2x2,
        "by_task_class": by_class,
        "accounting": {
            "total_unique_production_commissions": len(g_prod.keys() | t_prod.keys()),
            "evaluated_pairs": len(evaluated_pairs),
            "unpaired": len(unpaired_ids),
            "unpaired_ids": unpaired_ids,
            "incompatible": len(incompatible_entries),
            "incompatible_entries": incompatible_entries,
            "unresolved_judge": len(unresolved_judge_ids),
            "unresolved_judge_ids": unresolved_judge_ids,
            "infra_failure": len(infra_failure_ids),
            "infra_failure_ids": infra_failure_ids,
        },
        "report_track_comparison": {
            "generic_n_reports": len(g_rep),
            "tiangong_n_reports": len(t_rep),
            "generic_report_track": aggregate_benchmark_metrics(list(g_rep.values()), arm_name=generic_label)["report_track"],
            "tiangong_report_track": aggregate_benchmark_metrics(list(t_rep.values()), arm_name=tiangong_label)["report_track"],
        },
    }


def _fmt_pct(val: float | None) -> str:
    return "N/A" if val is None else f"{val * 100.0:.1f}%"


def _fmt_num(val: float | int | None, digits: int = 2) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, int):
        return f"{val:,}"
    return f"{val:,.{digits}f}"


def _fmt_cost_cell(metrics: Mapping[str, Any]) -> str:
    cpe = metrics.get("cost_per_effective_delivery") or {}
    if metrics.get("effective_count", 0) == 0:
        return "N/A (0 effective)"
    tok = _fmt_num(cpe.get("total_tokens"), 0)
    sec = _fmt_num(cpe.get("wall_clock_sec"), 1)
    sub = "N/A" if cpe.get("subscription_cash_usd") is None else f"${cpe['subscription_cash_usd']:.2f}"
    api = "N/A" if cpe.get("api_equivalent_usd") is None else f"${cpe['api_equivalent_usd']:.2f}"
    return f"{tok} tok / {sec}s / sub={sub} / api-eq={api}"


def render_paper_tables_markdown(paired_report: Mapping[str, Any]) -> str:
    """Render clean Markdown main table, paired 2x2 matrix, class breakdown, and failure/stop attribution."""
    gm = paired_report["generic_metrics"]
    tm = paired_report["tiangong_metrics"]
    g_label = paired_report["generic_label"]
    t_label = paired_report["tiangong_label"]
    p2 = paired_report["paired_2x2"]
    acc = paired_report["accounting"]
    by_cls = paired_report["by_task_class"]
    itt = paired_report["intent_to_treat_2x2"]

    lines: list[str] = []
    lines.append("## Table 1. Main Benchmark Results (Production Commissions)")
    lines.append("")
    lines.append("| Method | 有效交付率 ↑ | 严重误交率 ↓ | 单位有效交付成本 ↓ | N (Effective / Severe / Unresolved / InfraFail) |")
    lines.append("|---|---:|---:|---|---:|")
    for label, m in ((g_label, gm), (t_label, tm)):
        counts_str = (
            f"{m['n_production']} ({m['effective_count']} / {m['severe_count']} / "
            f"{m['unresolved_judge_count']} / {m['infra_failure_count']})"
        )
        lines.append(
            f"| {label} | {_fmt_pct(m['effective_delivery_rate'])} | "
            f"{_fmt_pct(m['severe_misdelivery_rate'])} | {_fmt_cost_cell(m)} | {counts_str} |"
        )

    lines.append("")
    lines.append("## Table 2. Paired 2x2 Contingency Matrix (Effective Delivery)")
    lines.append("")
    lines.append(f"| {t_label} \\ {g_label} | Effective (1) | Non-Effective (0) | Row Total |")
    lines.append("|---|---:|---:|---:|")
    a = p2["both_pass"]
    b = p2["tiangong_only"]
    c = p2["generic_only"]
    d = p2["neither_pass"]
    lines.append(f"| **Effective (1)** | {a} | {b} | {a + b} |")
    lines.append(f"| **Non-Effective (0)** | {c} | {d} | {c + d} |")
    lines.append(f"| **Column Total** | {a + c} | {b + d} | {p2['n_paired']} |")
    lines.append("")
    ci_lo, ci_hi = p2["ci_95"]
    ci_str = "N/A" if ci_lo is None else f"[{ci_lo * 100.0:+.1f} pp, {ci_hi * 100.0:+.1f} pp]"
    delta_str = "N/A" if p2["delta"] is None else f"{p2['delta'] * 100.0:+.1f} pp"
    pval_str = "N/A" if p2["mcnemar_p_value"] is None else f"{p2['mcnemar_p_value']:.4g}"
    lines.append(
        f"- **Paired Difference ({t_label} − {g_label})**: {delta_str} (95% Newcombe CI: {ci_str}; exact two-sided McNemar $p = {pval_str}$, $n_{{paired}} = {p2['n_paired']}$)."
    )
    lines.append(
        f"- **Explicit Non-Paired / Excluded Accounting**: unpaired={acc['unpaired']}, "
        f"incompatible={acc['incompatible']}, unresolved_judge={acc['unresolved_judge']}, "
        f"infra_failure={acc['infra_failure']}."
    )
    if acc["infra_failure"] > 0:
        itt_delta = "N/A" if itt["delta"] is None else f"{itt['delta'] * 100.0:+.1f} pp"
        itt_p = "N/A" if itt["mcnemar_p_value"] is None else f"{itt['mcnemar_p_value']:.4g}"
        lines.append(
            f"- **Intent-to-Treat Sensitivity (including infra_failure as 0)**: $n = {itt['n_paired']}$, $\\Delta = {itt_delta}$, McNemar $p = {itt_p}$."
        )

    lines.append("")
    lines.append("## Table 3. Per-Class Paired Breakdown")
    lines.append("")
    lines.append("| Task Class | n_paired | Both Pass | TianGong Only | Generic Only | Neither | Δ | McNemar p | Note |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for cls in ("production", "joint", "supply", "maintenance"):
        cb = by_cls[cls]
        d_s = "N/A" if cb["delta"] is None else f"{cb['delta'] * 100.0:+.1f} pp"
        p_s = "N/A" if cb["mcnemar_p_value"] is None else f"{cb['mcnemar_p_value']:.4g}"
        note = "Descriptive only (n <= 8)" if cb["descriptive_only"] else "Paired summary"
        lines.append(
            f"| {cls} | {cb['n_paired']} | {cb['both_pass']} | {cb['tiangong_only']} | "
            f"{cb['generic_only']} | {cb['neither_pass']} | {d_s} | {p_s} | {note} |"
        )

    lines.append("")
    lines.append("## Table 4. Outcome, Failure & Stop Attribution Breakdown")
    lines.append("")
    lines.append(f"| Outcome Category | {g_label} | {t_label} |")
    lines.append("|---|---:|---:|")
    for lbl in OUTCOME_LABELS:
        lines.append(f"| `{lbl}` | {gm['outcome_counts'].get(lbl, 0)} | {tm['outcome_counts'].get(lbl, 0)} |")

    rep_cmp = paired_report.get("report_track_comparison") or {}
    if rep_cmp.get("generic_n_reports", 0) > 0 or rep_cmp.get("tiangong_n_reports", 0) > 0:
        gr = rep_cmp["generic_report_track"]
        tr = rep_cmp["tiangong_report_track"]
        lines.append("")
        lines.append("## Table 5. Separate Report-Only Track (Excluded from Production Effective Delivery Rate)")
        lines.append("")
        lines.append("| Method | Reports | Delivered | Severe | Unresolved | Report Delivery Rate |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        lines.append(
            f"| {g_label} | {gr['n_reports']} | {gr['delivered_count']} | {gr['severe_misdelivery_count']} | "
            f"{gr['unresolved_judge_count']} | {_fmt_pct(gr['report_delivery_rate'])} |"
        )
        lines.append(
            f"| {t_label} | {tr['n_reports']} | {tr['delivered_count']} | {tr['severe_misdelivery_count']} | "
            f"{tr['unresolved_judge_count']} | {_fmt_pct(tr['report_delivery_rate'])} |"
        )

    return "\n".join(lines) + "\n"


__all__ = [
    "COST_METRIC_FIELDS",
    "EVALUATOR_SCHEMA",
    "JUDGE_PACKET_SCHEMA",
    "JUDGE_QUESTIONS",
    "JUDGE_REVIEW_SCHEMA",
    "JUDGE_VERDICTS",
    "OUTCOME_LABELS",
    "VALID_STOP_REASONS",
    "aggregate_benchmark_metrics",
    "build_blind_judge_packet",
    "check_judge_packet_blinding",
    "compute_submission_bundle_sha256",
    "evaluate_commission_v2",
    "evaluate_engineering_gate",
    "evaluate_scientific_gate",
    "evaluate_use_gate",
    "exact_mcnemar_p_value",
    "normalize_cost_telemetry",
    "normalize_model_family",
    "paired_commission_analysis",
    "paired_proportion_ci_95",
    "render_paper_tables_markdown",
    "score_commission",
    "snapshot_db_sha256",
]
