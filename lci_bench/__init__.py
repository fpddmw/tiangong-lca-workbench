"""Clean, de-platformed native TIDAS LCI database benchmark, evaluation & store library."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
EXPERIMENTS_DIR = PACKAGE_DIR.parent
REPO_ROOT = EXPERIMENTS_DIR
BIN_DIR = REPO_ROOT / "tools"

_LAZY_EXPORTS: dict[str, tuple[str, ...]] = {
    "evaluator_core": (
        "DELIVERABLE_TYPES",
        "FIVE_STATES",
        "TargetSpec",
        "TargetVerdict",
        "compare_method_intervals",
        "compute_calibrated_rate_interval",
        "compute_cluster_bootstrap_ci",
        "compute_evaluator_meta_metrics",
        "compute_ordinal_krippendorff_alpha",
        "compute_weighted_cohens_kappa",
        "score_stage_outcomes",
        "verdict_from_adjudication",
    ),
    "g1_g4_evaluator": (
        "evaluate_fixture",
        "evaluate_submission",
    ),
    "experiment_runner": (
        "discover_episode_dir",
        "discover_stage_ids",
        "evaluate_stage_run",
        "execute_stage_run",
        "prepare_stage_run",
        "run_readiness_doctor",
    ),
    "judge_backends": (
        "PROVIDER_DEFAULT_KEY_ENVS",
        "ToolCallingLLMJudgeBackend",
    ),
    "programmatic_checks": (
        "build_programmatic_verification_pack",
        "estimate_direct_biosphere_climate_ef31",
        "extract_native_provenance_notes",
        "project_deliverable_subgraph",
        "solve_ef31_direct_climate_estimate",
        "verify_arithmetic_expression",
    ),
    "scientific_judge": (
        "ACTION_CLASSES",
        "AdditionalDeliverableEntry",
        "ClaimVerificationEntry",
        "ConsistencyCheckResult",
        "CriticalDefect",
        "DELIVERY_MODES",
        "FORBIDDEN_BLINDING_KEYS",
        "JUDGE_REPORT_SCHEMA_V2",
        "JUDGE_STAGE_C_SCHEMA_V2",
        "JUDGE_SYSTEM_PROMPT",
        "JudgeBackend",
        "JudgeTargetReport",
        "JudgeToolbox",
        "NON_SCORED_STATES",
        "ORDERED_STATUS_RANK",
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
        "select_stratified_human_audit_sample",
        "validate_judge_report_consistency",
    ),
    "state_gate": (
        "check_state_closure",
        "compute_changeset_projection",
    ),
    "store": (
        "materialize_stage_workspace",
        "resolve_visible_corpus_config",
    ),
    "timeline_checkpoints": (
        "StageTimelineRecorder",
        "evaluate_stage_timeline",
    ),
}
_SYMBOL_TO_MODULE = {
    sym: mod for mod, syms in _LAZY_EXPORTS.items() for sym in syms
}

__all__ = [
    "BIN_DIR",
    "EXPERIMENTS_DIR",
    "PACKAGE_DIR",
    "REPO_ROOT",
    *sorted(_SYMBOL_TO_MODULE),
]


def __getattr__(name: str) -> Any:
    mod_name = _SYMBOL_TO_MODULE.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(f".{mod_name}", __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
