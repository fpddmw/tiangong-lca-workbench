#!/usr/bin/env python3
"""Canonical executable specifications for all evaluated ICML 2027 paradigms, ablations, and baselines."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ParadigmSpec:
    """Canonical specification for an evaluated agent paradigm or ablation."""

    name: str
    key: str
    family: str  # baseline | proposed | ablation | maintenance_baseline | exploratory_tier3
    tier: int
    allow_native_subagents: bool
    shared_skills_17: bool
    workbench_skills_2: bool
    voluntary_scientific_checker: bool
    mandatory_commit_gate: bool
    enable_closure_gate: bool
    enable_independent_review: bool
    os_seatbelt_reviewer: bool
    use_task_lead: bool
    hash_bound_commit: bool
    max_review_rounds: int = 2
    autonomous_execution: bool = True
    workflow_stages: tuple[str, ...] = ()
    allow_commit: bool = True
    explicit_native_orchestrator: bool = False
    source_split: str | None = None
    target_split: str | None = None
    frozen_before_eval: bool = False
    online_mutation_allowed: bool = False
    requires_rule_admission_filter: bool = False


PARADIGM_SPECS: dict[str, ParadigmSpec] = {
    "DirectAutonomous": ParadigmSpec(
        name="DirectAutonomous",
        key="direct_autonomous",
        family="baseline",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        autonomous_execution=True,
        workflow_stages=(),
    ),
    "ModularRAG-LCA": ParadigmSpec(
        name="ModularRAG-LCA",
        key="modular_rag_lca",
        family="baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        autonomous_execution=True,
        workflow_stages=("retrieve", "extract", "map", "schema_unit_self_check"),
    ),
    "RolePipeline-MAS": ParadigmSpec(
        name="RolePipeline-MAS",
        key="role_pipeline_mas",
        family="baseline",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=True,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=2,
        autonomous_execution=True,
        workflow_stages=("plan", "author", "collaborative_review", "revise"),
    ),
    "LCI-Workbench": ParadigmSpec(
        name="LCI-Workbench",
        key="lci_workbench",
        family="proposed",
        tier=1,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        autonomous_execution=True,
        workflow_stages=("lead_scoping", "author_staging", "quality_check", "independent_review", "atomic_commit"),
    ),
    "LeadAuthor-NoClosureGate": ParadigmSpec(
        name="LeadAuthor-NoClosureGate",
        key="ablation_no_closure_gate",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,  # Fair ablation: voluntary check remains available; only mandatory commit gate is disabled
        mandatory_commit_gate=True,
        enable_closure_gate=False,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        autonomous_execution=True,
        workflow_stages=("lead_scoping", "author_staging", "independent_review", "atomic_commit"),
    ),
    "LeadAuthor-NoReview": ParadigmSpec(
        name="LeadAuthor-NoReview",
        key="ablation_no_independent_review",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=0,
        workflow_stages=("lead_scoping", "author_staging", "quality_check", "atomic_commit"),
    ),
    "Autonomous-Review-Gate": ParadigmSpec(
        name="Autonomous-Review-Gate",
        key="ablation_autonomous_review_gate",
        family="ablation",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=False,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("author_staging", "quality_check", "independent_review", "atomic_commit"),
    ),
    "Strict-Single-Agent": ParadigmSpec(
        name="Strict-Single-Agent",
        key="strict_single_agent",
        family="ablation",
        tier=2,
        allow_native_subagents=False,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        autonomous_execution=True,
        workflow_stages=("strict_single_session",),
    ),
    "Native-Orchestrator": ParadigmSpec(
        name="Native-Orchestrator",
        key="native_orchestrator",
        family="baseline",
        tier=2,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        autonomous_execution=True,
        explicit_native_orchestrator=True,
        workflow_stages=("native_orchestrator_delegate",),
    ),
    "NoOp": ParadigmSpec(
        name="NoOp",
        key="maintenance_noop",
        family="maintenance_baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=False,
        workbench_skills_2=False,
        voluntary_scientific_checker=False,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        allow_commit=False,
        workflow_stages=("noop",),
    ),
    "DeterministicRule-Repair": ParadigmSpec(
        name="DeterministicRule-Repair",
        key="maintenance_deterministic_rule",
        family="maintenance_baseline",
        tier=1,
        allow_native_subagents=False,
        shared_skills_17=True,
        workbench_skills_2=False,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=False,
        enable_closure_gate=False,
        enable_independent_review=False,
        os_seatbelt_reviewer=False,
        use_task_lead=False,
        hash_bound_commit=False,
        max_review_rounds=0,
        workflow_stages=("deterministic_diagnose", "rule_repair", "self_check"),
    ),
    "FrozenRuleTransfer": ParadigmSpec(
        name="FrozenRuleTransfer",
        key="frozen_rule_transfer",
        family="exploratory_tier3",
        tier=3,
        allow_native_subagents=True,
        shared_skills_17=True,
        workbench_skills_2=True,
        voluntary_scientific_checker=True,
        mandatory_commit_gate=True,
        enable_closure_gate=True,
        enable_independent_review=True,
        os_seatbelt_reviewer=True,
        use_task_lead=True,
        hash_bound_commit=True,
        max_review_rounds=2,
        workflow_stages=("distill_on_set_a", "admission_filter", "freeze_rules", "blind_eval_set_b"),
        source_split="Set A",
        target_split="Set B",
        frozen_before_eval=True,
        online_mutation_allowed=False,
        requires_rule_admission_filter=True,
    ),
}

_ALIASES: dict[str, str] = {
    **{spec.key: name for name, spec in PARADIGM_SPECS.items()},
    "StateGatedWorkbench": "LCI-Workbench",
    "state_gated_workbench": "LCI-Workbench",
    "SingleAuthor-Gated": "Autonomous-Review-Gate",
    "ablation_single_author_gated": "Autonomous-Review-Gate",
    "Official-Orchestrator": "Native-Orchestrator",
    "Codex-Native-Orchestrator": "Native-Orchestrator",
    "StrictSingleAgent": "Strict-Single-Agent",
}


def get_paradigm_spec(name_or_key: str) -> ParadigmSpec:
    if name_or_key in PARADIGM_SPECS:
        return PARADIGM_SPECS[name_or_key]
    canonical = _ALIASES.get(name_or_key)
    if canonical is not None:
        return PARADIGM_SPECS[canonical]
    raise KeyError(f"Unknown paradigm {name_or_key!r}")


def resolve_skill_dirs_for_paradigm(name_or_key: str, experiments_root: Path | None = None) -> list[Path]:
    """Return identical shared_17 skill paths (+2 workbench skills when enabled) for fair method loading."""
    spec = get_paradigm_spec(name_or_key)
    exp_dir = Path(experiments_root).resolve() if experiments_root else Path(__file__).resolve().parent.parent
    dirs: list[Path] = []
    if spec.shared_skills_17:
        shared_root = exp_dir / "shared_domain_skills"
        if shared_root.is_dir():
            dirs.extend(sorted(p for p in shared_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()))
    if spec.workbench_skills_2:
        wb_skills = exp_dir / "method_workbench" / ".agents" / "skills"
        if wb_skills.is_dir():
            dirs.extend(sorted(p for p in wb_skills.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()))
    return dirs


__all__ = [
    "PARADIGM_SPECS",
    "ParadigmSpec",
    "get_paradigm_spec",
    "resolve_skill_dirs_for_paradigm",
]
