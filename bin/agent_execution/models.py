"""Public execution request and parent-observed receipt."""
from dataclasses import dataclass, field
from pathlib import Path

ROLES = frozenset(("author", "reviewer", "auditor", "arbiter_planner", "flow_reviewer", "screen"))
READONLY_ROLES = ROLES - {"author"}


@dataclass
class AttemptSpec:
    task_id: str
    role: str
    engine: str
    pool: str
    prompt: str
    input_manifest: list[dict | str] | dict
    output_schema: str | Path | dict | None
    timeout_s: float
    resume_from: str | None = None
    work_dir: Path | None = None
    snapshot_dir: Path | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    codex_home: Path | None = None
    extra_config: dict | None = None
    web_search: str | None = None


@dataclass
class AttemptResult:
    attempt_dir: Path
    returncode: int
    answer: object = None
    usage: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    input_sha256: str = ""
    prompt_sha256: str = ""
    answer_sha256: str | None = None
    session_id: str | None = None
    engine: str = ""
    pool: str = ""
    model: str | None = None
    elapsed_s: float = 0.0

    @property
    def ok(self):
        return self.returncode == 0 and not self.errors
