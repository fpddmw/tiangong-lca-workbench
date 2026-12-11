from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class ParadigmSpec:
    name: str
    key: str
    family: str = "baseline"
    allow_native_subagents: bool = True
    voluntary_scientific_checker: bool = True
    enable_closure_gate: bool = False
    enable_independent_review: bool = False
    max_review_rounds: int = 0
    workflow_stages: tuple[str, ...] = ()
    allow_commit: bool = True
    mount_tiangong_tools: bool = True
    mount_tiangong_skills: bool = True
    mount_skill_references: bool = True

    @property
    def workspace_capabilities(self) -> dict[str, bool]:
        active = self.key != "maintenance_noop"
        return {
            "mount_tiangong_tools": active and self.mount_tiangong_tools,
            "mount_tiangong_skills": active and self.mount_tiangong_skills,
            "mount_skill_references": active and self.mount_tiangong_skills and self.mount_skill_references,
        }

    @property
    def mandatory_commit_gate(self) -> bool:
        return self.enable_closure_gate or self.enable_independent_review

    @property
    def is_maintenance(self) -> bool:
        return self.family == "maintenance_baseline"


PARADIGM_SPECS = {spec.name: spec for spec in (
    ParadigmSpec("DirectAutonomous", "direct_autonomous"),
    ParadigmSpec("Strict-Single-Agent", "strict_single_agent", allow_native_subagents=False),
    ParadigmSpec("Native-Orchestrator", "native_orchestrator"),
    ParadigmSpec("ModularRAG-LCA", "modular_rag_lca", workflow_stages=("retrieve", "map", "model_commit")),
    ParadigmSpec("RolePipeline-MAS", "role_pipeline_mas", max_review_rounds=2,
                 workflow_stages=("plan", "author", "collaborative_review", "revise")),
    ParadigmSpec("Autonomous-Gated", "autonomous_gated", family="gated", enable_closure_gate=True),
    ParadigmSpec("Autonomous-Review-Gate", "autonomous_review_gate", family="gated",
                 enable_closure_gate=True, enable_independent_review=True, max_review_rounds=2),
    ParadigmSpec("Generic-Native", "generic_native", voluntary_scientific_checker=False,
                 mount_tiangong_tools=False, mount_tiangong_skills=False, mount_skill_references=False),
    ParadigmSpec("TianGong-Tool-Only", "tiangong_tool_only", mount_tiangong_skills=False,
                 mount_skill_references=False),
    ParadigmSpec("TianGong-Native", "tiangong_native"),
    ParadigmSpec("TianGong-Native-Stock", "tiangong_native_stock", mount_skill_references=False),
    ParadigmSpec("TianGong-Native-Audit", "tiangong_native_audit", family="gated",
                 enable_closure_gate=True, enable_independent_review=True, max_review_rounds=2),
    ParadigmSpec("NoOp", "maintenance_noop", family="maintenance_baseline", allow_native_subagents=False,
                 voluntary_scientific_checker=False, allow_commit=False),
    ParadigmSpec("DeterministicRule-Repair", "maintenance_deterministic_rule", family="maintenance_baseline",
                 allow_native_subagents=False),
)}
_ALIASES = {spec.key: spec.name for spec in PARADIGM_SPECS.values()}
_ALIASES.update({name: "Autonomous-Review-Gate" for name in (
    "SingleAuthor-Gated", "ablation_single_author_gated", "ablation_autonomous_review_gate",
)})


def get_paradigm_spec(name_or_key: str) -> ParadigmSpec:
    return PARADIGM_SPECS[_ALIASES.get(name_or_key, name_or_key)]


def tiangong_tools_enabled(root: Path) -> bool:
    mode = root / ".bench_mode.json"
    return not mode.is_file() or json.loads(mode.read_bytes()).get("mount_tiangong_tools", True) is True
