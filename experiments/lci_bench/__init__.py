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
    FIVE_STATES,
    TargetSpec,
    TargetVerdict,
    compare_method_intervals,
    compute_evaluator_meta_metrics,
    score_stage_outcomes,
)
from .g1_g4_evaluator import evaluate_fixture, evaluate_submission
from .state_gate import check_state_closure, compute_changeset_projection

__all__ = [
    "BIN_DIR",
    "EXPERIMENTS_DIR",
    "FIVE_STATES",
    "PACKAGE_DIR",
    "REPO_ROOT",
    "TargetSpec",
    "TargetVerdict",
    "check_state_closure",
    "compare_method_intervals",
    "compute_changeset_projection",
    "compute_evaluator_meta_metrics",
    "evaluate_fixture",
    "evaluate_submission",
    "score_stage_outcomes",
]
