"""Isolated model execution; remote writes belong to the parent persistence pipe."""

from .models import AttemptResult, AttemptSpec
from .runner import run_attempt

__all__ = ["AttemptSpec", "AttemptResult", "run_attempt"]
