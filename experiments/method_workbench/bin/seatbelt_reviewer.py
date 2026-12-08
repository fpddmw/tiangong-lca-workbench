#!/usr/bin/env python3
"""OS-level macOS Seatbelt (sandbox-exec) read-only isolation and CoT stripping for Scientific Reviewer."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

COT_KEYS_CASEFOLD: frozenset[str] = frozenset({
    "author_rationale",
    "author_cot",
    "chain_of_thought",
    "reasoning_trace",
    "cot",
    "thoughts",
    "internal_reasoning",
    "scratchpad",
    "deliberation",
})

COT_BLOCK_RE = re.compile(
    r"<(?:thinking|thought|author_cot|scratchpad)>.*?</(?:thinking|thought|author_cot|scratchpad)>",
    re.DOTALL | re.IGNORECASE,
)


def strip_author_cot(value: Any) -> Any:
    """Recursively strip Author chain-of-thought and rationale traces before Reviewer sees artifacts."""
    if isinstance(value, dict):
        return {
            k: strip_author_cot(v)
            for k, v in value.items()
            if str(k).casefold() not in COT_KEYS_CASEFOLD
        }
    if isinstance(value, list):
        return [strip_author_cot(item) for item in value]
    if isinstance(value, str):
        return COT_BLOCK_RE.sub("", value).strip()
    return value


def _sbpl_quote(path: Path) -> str:
    resolved = str(Path(path).resolve())
    return json.dumps(resolved)


def generate_seatbelt_profile(
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
) -> str:
    """Generate strict macOS sandbox-exec Scheme profile denying writes to DB and staging."""
    rev_q = _sbpl_quote(isolated_review_dir)
    db_q = _sbpl_quote(sandbox_db_dir)
    stg_q = _sbpl_quote(candidate_staging_dir)
    return (
        "(version 1)\n"
        "(deny default)\n"
        '(import "system.sb")\n'
        "(allow process* sysctl-read file-read*)\n"
        f'(allow file-write* (subpath {rev_q}) (subpath "/tmp") (subpath "/private/tmp"))\n'
        f"(deny file-write* (subpath {db_q}) (subpath {stg_q}))\n"
    )


def write_seatbelt_profile(
    profile_path: Path,
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
) -> str:
    profile = generate_seatbelt_profile(
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    profile_path = Path(profile_path)
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(profile, encoding="utf-8")
    return profile


def seatbelt_available() -> bool:
    return sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()


def run_in_seatbelt(
    cmd: Sequence[str],
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: float | None = 120.0,
) -> subprocess.CompletedProcess[str]:
    """Execute a Reviewer subprocess inside OS-level macOS sandbox-exec isolation."""
    if not seatbelt_available():
        raise RuntimeError("macOS /usr/bin/sandbox-exec is required for OS-level Reviewer isolation.")
    if not cmd:
        raise ValueError("cmd must be a non-empty command sequence")
    isolated_review_dir = Path(isolated_review_dir).resolve()
    isolated_review_dir.mkdir(parents=True, exist_ok=True)
    profile = generate_seatbelt_profile(
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    safe_env = dict(env if env is not None else os.environ)
    safe_env["WORKBENCH_READONLY_ROLE"] = "1"
    safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        ["/usr/bin/sandbox-exec", "-p", profile, *cmd],
        cwd=str((cwd or isolated_review_dir).resolve()),
        env=safe_env,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def build_reviewer_context(
    *,
    isolated_review_dir: Path,
    sandbox_db_dir: Path,
    candidate_staging_dir: Path,
    evidence_dir: Path | None,
    frozen_artifacts: list[dict[str, Any]],
    closure_report: dict[str, Any],
) -> dict[str, Any]:
    """Construct CoT-stripped Reviewer context with direct read access to full visible D_{t-1} + E_t."""
    profile_path = Path(isolated_review_dir) / "reviewer.sb"
    profile = write_seatbelt_profile(
        profile_path,
        isolated_review_dir=isolated_review_dir,
        sandbox_db_dir=sandbox_db_dir,
        candidate_staging_dir=candidate_staging_dir,
    )
    visible_db_files = sorted(
        str(p.relative_to(sandbox_db_dir))
        for p in Path(sandbox_db_dir).rglob("*")
        if p.is_file()
    )[:200] if Path(sandbox_db_dir).is_dir() else []
    visible_evidence_files = sorted(
        str(p.relative_to(evidence_dir))
        for p in Path(evidence_dir).rglob("*")
        if p.is_file()
    )[:200] if (evidence_dir is not None and Path(evidence_dir).is_dir()) else []

    return {
        "schema": "method-workbench.seatbelt-reviewer-context.v1",
        "seatbelt_profile_path": str(profile_path),
        "seatbelt_profile": profile,
        "isolated_review_dir": str(Path(isolated_review_dir).resolve()),
        "visible_d_prev_dir": str(Path(sandbox_db_dir).resolve()),
        "visible_e_t_dir": str(Path(evidence_dir).resolve()) if evidence_dir is not None else None,
        "candidate_staging_dir_write_denied": str(Path(candidate_staging_dir).resolve()),
        "visible_d_prev_sample_paths": visible_db_files,
        "visible_e_t_paths": visible_evidence_files,
        "frozen_artifacts": strip_author_cot(copy.deepcopy(frozen_artifacts)),
        "closure_report": strip_author_cot(copy.deepcopy(closure_report)),
    }


__all__ = [
    "COT_KEYS_CASEFOLD",
    "build_reviewer_context",
    "generate_seatbelt_profile",
    "run_in_seatbelt",
    "seatbelt_available",
    "strip_author_cot",
    "write_seatbelt_profile",
]
