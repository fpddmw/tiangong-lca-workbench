"""Clean, de-platformed native TIDAS LCI database benchmark, evaluation & store library."""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
EXPERIMENTS_DIR = PACKAGE_DIR.parent
REPO_ROOT = EXPERIMENTS_DIR.parent
BIN_DIR = REPO_ROOT / "bin"

if str(BIN_DIR) not in sys.path:
    sys.path.append(str(BIN_DIR))

from .evaluator_core import (
    DELIVERABLE_TYPES,
    EXTRA_CLASSIFICATIONS,
    FIVE_STATES,
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_calibrated_rate_interval,
    compute_cluster_bootstrap_ci,
    compute_evaluator_meta_metrics,
    compute_ordinal_krippendorff_alpha,
    compute_weighted_cohens_kappa,
    score_stage_outcomes,
    verdict_from_adjudication,
)
from .g1_g4_evaluator import evaluate_fixture, evaluate_submission
from .judge_backends import ToolCallingLLMJudgeBackend
from .programmatic_checks import (
    build_programmatic_verification_pack,
    estimate_direct_biosphere_climate_ef31,
    extract_native_provenance_notes,
    project_deliverable_subgraph,
    solve_ef31_direct_climate_estimate,
    verify_arithmetic_expression,
)
from .scientific_judge import (
    ACTION_CLASSES,
    AdditionalDeliverableEntry,
    ClaimVerificationEntry,
    ConsistencyCheckResult,
    CriticalDefect,
    DELIVERY_MODES,
    FORBIDDEN_BLINDING_KEYS,
    JUDGE_REPORT_SCHEMA_V2,
    JUDGE_STAGE_C_SCHEMA_V2,
    JUDGE_SYSTEM_PROMPT,
    JudgeBackend,
    JudgeTargetReport,
    JudgeToolbox,
    ORDERED_STATUS_RANK,
    PILLAR_NAMES,
    PILLAR_VERDICTS,
    PillarAssessment,
    PillarScore,
    SCIENTIFIC_STATUSES,
    StageBRevisionEntry,
    SupplierReuseEntry,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    build_consistency_clarification_prompt,
    build_stage_a_prompt,
    build_stage_b_prompt,
    build_stage_c_prompt,
    find_blinding_leaks,
    parse_judge_report,
    run_two_stage_target_review,
    select_stratified_human_audit_sample,
    validate_judge_report_consistency,
)
from .state_gate import check_state_closure, compute_changeset_projection
from .store import materialize_stage_workspace, resolve_visible_corpus_config

__all__ = [
    "ACTION_CLASSES",
    "AdditionalDeliverableEntry",
    "BIN_DIR",
    "ClaimVerificationEntry",
    "ConsistencyCheckResult",
    "CriticalDefect",
    "DELIVERABLE_TYPES",
    "DELIVERY_MODES",
    "EXPERIMENTS_DIR",
    "EXTRA_CLASSIFICATIONS",
    "FIVE_STATES",
    "FORBIDDEN_BLINDING_KEYS",
    "JUDGE_REPORT_SCHEMA_V2",
    "JUDGE_STAGE_C_SCHEMA_V2",
    "JUDGE_SYSTEM_PROMPT",
    "JudgeBackend",
    "JudgeTargetReport",
    "JudgeToolbox",
    "ORDERED_STATUS_RANK",
    "PACKAGE_DIR",
    "PILLAR_NAMES",
    "PILLAR_VERDICTS",
    "PillarAssessment",
    "PillarScore",
    "REPO_ROOT",
    "SCIENTIFIC_STATUSES",
    "StageBRevisionEntry",
    "SupplierReuseEntry",
    "TargetSpec",
    "TargetVerdict",
    "ToolCallingLLMJudgeBackend",
    "adjudicate_dual_judges",
    "build_blinded_judge_input",
    "build_consistency_clarification_prompt",
    "build_programmatic_verification_pack",
    "build_stage_a_prompt",
    "build_stage_b_prompt",
    "build_stage_c_prompt",
    "check_state_closure",
    "compare_method_intervals",
    "compute_calibrated_rate_interval",
    "compute_changeset_projection",
    "compute_cluster_bootstrap_ci",
    "compute_evaluator_meta_metrics",
    "compute_ordinal_krippendorff_alpha",
    "compute_weighted_cohens_kappa",
    "estimate_direct_biosphere_climate_ef31",
    "evaluate_fixture",
    "evaluate_submission",
    "extract_native_provenance_notes",
    "find_blinding_leaks",
    "materialize_stage_workspace",
    "parse_judge_report",
    "project_deliverable_subgraph",
    "resolve_visible_corpus_config",
    "run_two_stage_target_review",
    "score_stage_outcomes",
    "select_stratified_human_audit_sample",
    "solve_ef31_direct_climate_estimate",
    "validate_judge_report_consistency",
    "verify_arithmetic_expression",
    "verdict_from_adjudication",
]
