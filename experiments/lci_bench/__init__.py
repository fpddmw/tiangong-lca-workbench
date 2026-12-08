"""Clean, de-platformed native TIDAS LCI database benchmark, evaluation & store library."""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
EXPERIMENTS_DIR = PACKAGE_DIR.parent
REPO_ROOT = EXPERIMENTS_DIR.parent
BIN_DIR = REPO_ROOT / "bin"

if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from .evaluator_core import (
    DELIVERABLE_TYPES,
    FIVE_STATES,
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_calibrated_rate_interval,
    compute_evaluator_meta_metrics,
    score_stage_outcomes,
)
from .g1_g4_evaluator import evaluate_fixture, evaluate_submission
from .programmatic_checks import (
    build_programmatic_verification_pack,
    extract_native_provenance_notes,
    project_deliverable_subgraph,
    solve_ef31_direct_climate_estimate,
    verify_arithmetic_expression,
)
from .scientific_judge import (
    FORBIDDEN_BLINDING_KEYS,
    JudgeBackend,
    JudgeTargetReport,
    JudgeToolbox,
    PILLAR_NAMES,
    PILLAR_VERDICTS,
    PillarAssessment,
    SCIENTIFIC_STATUSES,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    derive_status_from_pillars,
    find_blinding_leaks,
    run_two_stage_target_review,
    select_stratified_human_audit_sample,
)
from .state_gate import check_state_closure, compute_changeset_projection

__all__ = [
    "BIN_DIR",
    "DELIVERABLE_TYPES",
    "EXPERIMENTS_DIR",
    "FIVE_STATES",
    "FORBIDDEN_BLINDING_KEYS",
    "JudgeBackend",
    "JudgeTargetReport",
    "JudgeToolbox",
    "PACKAGE_DIR",
    "PILLAR_NAMES",
    "PILLAR_VERDICTS",
    "PillarAssessment",
    "REPO_ROOT",
    "SCIENTIFIC_STATUSES",
    "TargetSpec",
    "TargetVerdict",
    "adjudicate_dual_judges",
    "build_blinded_judge_input",
    "build_programmatic_verification_pack",
    "check_state_closure",
    "compare_method_intervals",
    "compute_calibrated_rate_interval",
    "compute_changeset_projection",
    "compute_evaluator_meta_metrics",
    "derive_status_from_pillars",
    "evaluate_fixture",
    "evaluate_submission",
    "extract_native_provenance_notes",
    "find_blinding_leaks",
    "project_deliverable_subgraph",
    "run_two_stage_target_review",
    "score_stage_outcomes",
    "select_stratified_human_audit_sample",
    "solve_ef31_direct_climate_estimate",
    "verify_arithmetic_expression",
]
