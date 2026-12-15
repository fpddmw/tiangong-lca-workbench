from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class ParadigmSpec:
    name: str
    key: str
    family: str = "baseline"
    tier: str = "legacy_compat"
    allow_native_subagents: bool = True
    voluntary_scientific_checker: bool = True
    enable_closure_gate: bool = False
    enable_independent_review: bool = False
    max_review_rounds: int = 0
    workflow_stages: tuple[str, ...] = ()
    allow_commit: bool = True
    mount_workspace_cli: bool = True
    mount_tiangong_tools: bool = True
    mount_tiangong_skills: bool = True
    mount_skill_references: bool = True
    mount_scientific_feedback: bool = True

    @property
    def workspace_capabilities(self) -> dict[str, bool]:
        active = self.key != "maintenance_noop"
        return {
            "mount_workspace_cli": active and self.mount_workspace_cli,
            "mount_tiangong_tools": active and self.mount_tiangong_tools,
            "mount_tiangong_skills": active and self.mount_tiangong_skills,
            "mount_skill_references": active and self.mount_tiangong_skills and self.mount_skill_references,
            "mount_scientific_feedback": active and self.mount_tiangong_tools and self.mount_scientific_feedback,
        }

    @property
    def mandatory_commit_gate(self) -> bool:
        return self.enable_closure_gate or self.enable_independent_review

    @property
    def is_maintenance(self) -> bool:
        return self.family == "maintenance_baseline"


PARADIGM_SPECS = {spec.name: spec for spec in (
    ParadigmSpec("Generic-Native", "generic_native", tier="core_experiment",
                 voluntary_scientific_checker=False,
                 mount_tiangong_tools=False, mount_tiangong_skills=False,
                 mount_skill_references=False, mount_scientific_feedback=False),
    ParadigmSpec("TianGong-Tool-Only", "tiangong_tool_only", tier="core_experiment",
                 mount_tiangong_skills=False, mount_skill_references=False),
    ParadigmSpec("TianGong-Native-Stock", "tiangong_native_stock", tier="core_experiment",
                 mount_skill_references=False),
    ParadigmSpec("TianGong-Native-NoScientificFeedback", "tiangong_native_no_feedback", tier="core_experiment",
                 voluntary_scientific_checker=False, mount_scientific_feedback=False),
    ParadigmSpec("TianGong-Native", "tiangong_native", tier="core_experiment"),
    ParadigmSpec("TianGong-Native-Audit", "tiangong_native_audit", family="gated", tier="core_experiment",
                 enable_closure_gate=True, enable_independent_review=True, max_review_rounds=2),
    ParadigmSpec("DirectAutonomous", "direct_autonomous", tier="legacy_compat"),
    ParadigmSpec("Strict-Single-Agent", "strict_single_agent", tier="legacy_compat", allow_native_subagents=False),
    ParadigmSpec("Native-Orchestrator", "native_orchestrator", tier="legacy_compat"),
    ParadigmSpec("ModularRAG-LCA", "modular_rag_lca", tier="legacy_compat", workflow_stages=("retrieve", "map", "model_commit")),
    ParadigmSpec("RolePipeline-MAS", "role_pipeline_mas", tier="legacy_compat", max_review_rounds=2,
                 workflow_stages=("plan", "author", "collaborative_review", "revise")),
    ParadigmSpec("Autonomous-Gated", "autonomous_gated", family="gated", tier="legacy_compat", enable_closure_gate=True),
    ParadigmSpec("Autonomous-Review-Gate", "autonomous_review_gate", family="gated", tier="legacy_compat",
                 enable_closure_gate=True, enable_independent_review=True, max_review_rounds=2),
    ParadigmSpec("NoOp", "maintenance_noop", family="maintenance_baseline", tier="core_maintenance",
                 allow_native_subagents=False, voluntary_scientific_checker=False, allow_commit=False,
                 mount_workspace_cli=False, mount_tiangong_tools=False, mount_tiangong_skills=False,
                 mount_skill_references=False, mount_scientific_feedback=False),
    ParadigmSpec("DeterministicRule-Repair", "maintenance_deterministic_rule", family="maintenance_baseline",
                 tier="core_maintenance", allow_native_subagents=False),
)}
_ALIASES = {spec.key: spec.name for spec in PARADIGM_SPECS.values()}
_ALIASES.update({name: "Autonomous-Review-Gate" for name in (
    "SingleAuthor-Gated", "ablation_single_author_gated", "ablation_autonomous_review_gate",
)})


def get_paradigm_spec(name_or_key: str) -> ParadigmSpec:
    return PARADIGM_SPECS[_ALIASES.get(name_or_key, name_or_key)]


def _read_bench_mode(root: Path) -> dict | None:
    mode = Path(root) / ".bench_mode.json"
    if not mode.is_file() or mode.is_symlink():
        return None
    try:
        parsed = json.loads(mode.read_bytes())
    except (OSError, ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def tiangong_tools_enabled(root: Path) -> bool:
    """Fail-closed capability check: requires an explicit `.bench_mode.json` opt-in."""
    doc = _read_bench_mode(root)
    return doc is not None and doc.get("mount_tiangong_tools") is True


def scientific_feedback_enabled(root: Path) -> bool:
    """Fail-closed capability check for scientific closure/projection/impact feedback."""
    doc = _read_bench_mode(root)
    if doc is None or doc.get("mount_tiangong_tools") is not True:
        return False
    # Explicitly requires True when declared; fail-closed if omitted on core workspaces.
    return doc.get("mount_scientific_feedback") is True
