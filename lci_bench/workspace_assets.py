from __future__ import annotations

import hashlib
import json
import posixpath
import re
from urllib.parse import unquote
from pathlib import Path
import shutil

from .official_cli import NODE_BIN, NODE_TOOLCHAIN, TOOLCHAIN, mount_node_runtime, mount_official_cli
from .paradigm_configs import ParadigmSpec, get_paradigm_spec

REPO_ROOT = Path(__file__).resolve().parent.parent
DOMAIN = REPO_ROOT / "domain"
INDEX_NAME = "ef31-effective-protected-uuid-families.csv.gz"
MANIFEST = DOMAIN / "assets.json"
WS_CLI_WRAPPER = b'''#!/bin/sh
ws_root="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
export LCI_BENCH_WORKSPACE="${LCI_BENCH_WORKSPACE:-$ws_root}"
export LCI_WS_SCHEMA_DIR="${LCI_WS_SCHEMA_DIR:-$ws_root/schemas/tidas}"
exec "$(dirname "$0")/node" --no-warnings "$(dirname "$0")/../../tools/workspace/src/cli.ts" "$@"
'''
TS_CLI_WRAPPER = b'''#!/bin/sh
exec "$(dirname "$0")/node" --no-warnings "$(dirname "$0")/../../tools/ts/src/cli.ts" "$@"
'''
LCA_CLI_WRAPPER = b'''#!/bin/sh
exec "$(dirname "$0")/node" --no-warnings "$(dirname "$0")/../../tools/ts/src/bench-lca-shim.ts" "$@"
'''
TIANGONG_WORKFLOW_SKILLS = frozenset({"lci-scientific-modeling", "lci-supply-gap-governance", "lci-scientific-maintenance"})
_SCIENTIFIC_FEEDBACK_TOOL_FILES = frozenset({"tools/ts/src/closure.ts", "tools/ts/src/projection.ts", "tools/ts/src/joint-account.ts"})
_HOST_ONLY_SCHEMAS = frozenset({"rubric-card.schema.json"})


def _skill_dirs(mount_skill_references: bool):
    return sorted(
        path for path in (DOMAIN / "skills").iterdir()
        if (path / "SKILL.md").is_file() and (mount_skill_references or path.name not in TIANGONG_WORKFLOW_SKILLS)
    )


def files(
    *,
    mount_workspace_cli=True,
    mount_tiangong_tools=True,
    mount_tiangong_skills=True,
    mount_skill_references=True,
    mount_scientific_feedback=True,
):
    mounts = [(DOMAIN / "schemas", "schemas")]
    if mount_workspace_cli:
        mounts.extend((
            (REPO_ROOT / "tools/workspace", "tools/workspace"),
            (DOMAIN / "neutral_docs", "docs/neutral"),
        ))
    if mount_tiangong_tools:
        mounts.extend((
            (DOMAIN / "docs", "docs"),
            (REPO_ROOT / "tools/ts", "tools/ts"),
            (REPO_ROOT / "tools/skill_cli", "tools/skill_cli"),
        ))
        for name in ("flow-guardrails.json", "policy.json"):
            yield DOMAIN / "guardrails" / name, f".control/{name}"
    if mount_tiangong_skills:
        mounts.extend((path, f".agents/skills/{path.name}") for path in _skill_dirs(mount_skill_references))
    seen_targets: set[str] = set()
    for source_root, destination in mounts:
        for source in sorted(source_root.rglob("*")):
            relative = source.relative_to(source_root)
            if (source.is_file() and not {"__pycache__", "node_modules"}.intersection(relative.parts)
                    and source.name != ".DS_Store" and not source.name.endswith(".tsbuildinfo")):
                if destination == "schemas" and (
                    relative.as_posix() in _HOST_ONLY_SCHEMAS or source.name in _HOST_ONLY_SCHEMAS
                ):
                    continue
                target_path = f"{destination}/{relative.as_posix()}"
                if destination == "docs" and target_path.startswith("docs/neutral/"):
                    continue
                if not mount_scientific_feedback and target_path in _SCIENTIFIC_FEEDBACK_TOOL_FILES:
                    continue
                if target_path in seen_targets:
                    continue
                seen_targets.add(target_path)
                yield source, target_path


MARKDOWN_LINK = re.compile(r"(?<!!)\[([^]\n]+)\]\(([^()\n]*?)\)")
_REMOVED_LINK_ROOTS = ("roles/", "workflows/", "workspace/", "docs/workspace/", "docs/tools/",
                       ".control/reference-indexes/", "docs/onboarding/")


def relative_link(name: str, target: str) -> str | None:
    target = unquote(target.split(" ", 1)[0].strip("<>").split("#", 1)[0])
    if not target or ":" in target or target.startswith(("/", "$")):
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(name), target))


_SHARED_REFERENCE_FOOTER = re.compile(
    rb"^## TianGong Workflow & Scientific Skills[ \t]*\r?\n(?:(?!^##[ \t]).)*\Z", re.MULTILINE | re.DOTALL,
)


def mounted_bytes(source: Path, name: str, *, mount_skill_references: bool = True) -> bytes:
    raw = source.read_bytes()
    if not mount_skill_references and name.startswith(".agents/skills/") and source.name == "SKILL.md":
        raw = _SHARED_REFERENCE_FOOTER.sub(b"", raw)
    if source.suffix != ".md":
        return raw

    def link(match: re.Match) -> str:
        destination = relative_link(name, match[2])
        if destination and (destination == "NAVIGATION.md" or destination.startswith(_REMOVED_LINK_ROOTS)):
            return match[1]
        return match[0]

    return MARKDOWN_LINK.sub(link, raw.decode("utf-8")).encode("utf-8")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def asset_digests() -> dict[str, str]:
    return {
        destination: sha256(source) for source, destination in files()
        if destination.startswith(("tools/", ".control/", "schemas/", "docs/neutral/"))
    }


def verify_assets() -> dict[str, str]:
    expected = json.loads(MANIFEST.read_bytes())
    if asset_digests() != expected:
        raise ValueError("Public science asset digest mismatch")
    return expected


def guidance_text(paradigm_key: str) -> str:
    paths = (DOMAIN / "guidance/SHARED_AGENTS_BASE.md", DOMAIN / "guidance/methods" / f"{paradigm_key}.md")
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def mount_assets(root: Path, *, paradigm_key: str | None = None, spec: ParadigmSpec | None = None) -> list[str]:
    if spec is None:
        if paradigm_key is None:
            raise TypeError("Specify a paradigm key or spec")
        spec = get_paradigm_spec(paradigm_key)
    elif paradigm_key is not None and paradigm_key != spec.key:
        raise ValueError("Paradigm key and spec disagree")
    if spec.key == "maintenance_noop":
        return []
    verify_assets()
    caps = spec.workspace_capabilities
    for source, name in files(**caps):
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(mounted_bytes(source, name, mount_skill_references=caps["mount_skill_references"]))
        shutil.copymode(source, destination)
    skills = []
    if caps["mount_tiangong_skills"]:
        (root / "skills").mkdir(exist_ok=True)
        for source in _skill_dirs(caps["mount_skill_references"]):
            name = source.name
            (root / "skills" / name).symlink_to(f"../.agents/skills/{name}", target_is_directory=True)
            skills.append(name)
    local_bin = root / ".venv/bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    (local_bin / "python").symlink_to(REPO_ROOT / ".venv/bin/python")
    (local_bin / "python3").symlink_to("python")
    (root / ".venv/pyvenv.cfg").write_text("include-system-site-packages = false\n")
    (root / ".venv/lib").symlink_to(REPO_ROOT / ".venv/lib", target_is_directory=True)
    if caps["mount_workspace_cli"]:
        mount_node_runtime(root, REPO_ROOT)
        (local_bin / "node").symlink_to(Path("../..") / NODE_TOOLCHAIN / NODE_BIN)
        ws_cli = local_bin / "lci-ws"
        ws_cli.write_bytes(WS_CLI_WRAPPER)
        ws_cli.chmod(0o755)
    if caps["mount_tiangong_tools"]:
        mount_official_cli(root, REPO_ROOT)
        if not (local_bin / "node").exists() and not (local_bin / "node").is_symlink():
            (local_bin / "node").symlink_to(Path("../..") / TOOLCHAIN / NODE_BIN)
        lca_cli = local_bin / "tiangong-lca"
        lca_cli.write_bytes(LCA_CLI_WRAPPER)
        lca_cli.chmod(0o755)
        ts_cli = local_bin / "tiangong-lci-tools"
        ts_cli.write_bytes(TS_CLI_WRAPPER)
        ts_cli.chmod(0o755)
    (root / "AGENTS.md").write_text(guidance_text(spec.key), encoding="utf-8")
    mode_path = root / ".bench_mode.json"
    if not mode_path.is_file():
        mode_path.write_text(json.dumps(caps, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return skills
