"""Unified offline experiment runner & readiness doctor (Set A/B stage materialization, execution, and blinded evaluation)."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from lci_bench.paradigm_configs import ParadigmSpec

from .deterministic_repair import run_deterministic_rule_repair
from .evaluator_core import (
    TargetSpec,
    TargetVerdict,
    require_lci_link,
    score_stage_outcomes,
    verdict_from_adjudication,
)
from .g1_g4_evaluator import evaluate_submission
from .lcia_regression import solve_connected_lci_lcia
from .method_drivers import VALID_NETWORK_MODES, dispatch_agent_paradigm
from .programmatic_checks import build_programmatic_verification_pack
from .schemas import (
    atomic_write_json,
    canonical_json_bytes,
    entity_key_str,
    parse_entity_key_str,
    sha256_bytes,
    sha256_file,
    validate_episode_spec,
    validate_submission_manifest,
)
from .scientific_judge import (
    JudgeBackend,
    JudgeToolbox,
    adjudicate_additional_assets,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    find_blinding_leaks,
    run_two_stage_target_review,
    strip_forbidden_blinding_keys,
    validate_human_adjudications,
)
from .state_gate import check_state_closure
from .store import CorpusStore, TidasStore, extract_dataset_summary, materialize_stage_workspace

EXPERIMENTS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = EXPERIMENTS_DIR


def _cow_copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    try:
        res = subprocess.run(["cp", "-cR", str(src), str(dst)], capture_output=True, text=True, check=False)
        if res.returncode == 0 and dst.exists():
            return
    except OSError:
        pass
    shutil.copytree(src, dst)


def _seed_offline_contacts(db: Path) -> None:
    """Install institutional ownership references into the stage baseline only."""
    from sandbox_store.cow_sandbox import atomic_commit_changeset

    if not (db / "lci_store.sqlite").is_file():
        return
    store = TidasStore(db)
    pending = []
    contact_id = "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8"
    for version in ("01.00.000", "01.00.001"):
        path = Path(__file__).with_name("offline_seeds") / f"contact-{contact_id}@{version}.json"
        payload = json.loads(path.read_text())
        summary = extract_dataset_summary(payload)
        if summary["key"] != f"contact/{contact_id}@{version}":
            raise ValueError(f"Ownership seed identity does not match its filename: {path.name}")
        if store.get_payload_sha256("contact", contact_id, version) is None:
            pending.append(payload)
    if pending:
        result = atomic_commit_changeset(db, pending, {}, "offline-contact-baseline", immutable_versions=True, raise_on_error=True)
        if not result["committed"]:
            raise RuntimeError(f"Could not install the stage ownership contacts: {result}")


def resolve_stage_layout(stage_dir: Path) -> tuple[Path, Path, Path]:
    """Return `(stage_root, workspace_dir, control_dir)` supporting both root dir and `<root>/workspace`."""
    p = Path(stage_dir).resolve()
    if (p / ".bench_control").is_dir() or (p / "workspace").is_dir():
        return p, p / "workspace", p / ".bench_control"
    if p.name == "workspace" and (p.parent / ".bench_control").is_dir():
        return p.parent, p, p.parent / ".bench_control"
    return p, p / "workspace", p / ".bench_control"


def discover_episode_dir(
    split: str,
    episode_id: str,
    experiments_root: Path | None = None,
) -> Path:
    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    norm_split = split.strip().lower()
    if norm_split in {"set_a", "seta", "a", "pilot"}:
        cand = exp_dir / "datasets" / "set_a" / episode_id
    elif norm_split in {"set_b", "setb", "b"}:
        cand = exp_dir / "datasets" / "set_b" / episode_id
    else:
        raise ValueError(f"Unsupported split {split!r}; expected 'set_a' or 'set_b'.")
    if not cand.is_dir():
        raise FileNotFoundError(f"Episode directory not found: {cand}")
    return cand


def discover_stage_ids(ep_dir: Path) -> list[str]:
    stages_dir = ep_dir / "stages"
    if stages_dir.is_dir():
        found = sorted(p.name for p in stages_dir.iterdir() if p.is_dir() and p.name.startswith("stage_"))
        if found:
            return found
    if (ep_dir / "public_goal.json").is_file():
        return ["stage_01"]
    return []


def _load_stage_inputs(ep_dir: Path, stage_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    stage_dir = ep_dir / "stages" / stage_id
    goal_path = stage_dir / "public_goal.json"
    if not goal_path.is_file() and stage_id == "stage_01":
        goal_path = ep_dir / "public_goal.json"
    if not goal_path.is_file():
        raise FileNotFoundError(f"Missing public_goal.json for {ep_dir.name}/{stage_id}")
    goal_doc = json.loads(goal_path.read_text(encoding="utf-8"))

    vis_path = stage_dir / "visible_corpus_docs.json"
    if not vis_path.is_file() and (ep_dir / "visible_corpus_docs.json").is_file():
        vis_path = ep_dir / "visible_corpus_docs.json"
    if not vis_path.is_file():
        raise FileNotFoundError(f"Missing visible_corpus_docs.json for {ep_dir.name}/{stage_id}")
    vis_doc = json.loads(vis_path.read_text(encoding="utf-8"))
    return goal_doc, vis_doc


def _load_episode_reference(ep_dir: Path) -> dict[str, Any]:
    reference = json.loads((ep_dir / "private_eval" / "g1_g4_reference.json").read_text(encoding="utf-8"))
    goals = {stage: _load_stage_inputs(ep_dir, stage)[0] for stage in discover_stage_ids(ep_dir)}
    validate_episode_spec(reference, goals)
    return reference


def _read_oracle_hints(ep_dir: Path, stage_id: str) -> list[str]:
    oracle_path = ep_dir / "private_eval" / "oracle_hint_docs.json"
    if not oracle_path.is_file():
        return []
    doc = json.loads(oracle_path.read_text(encoding="utf-8"))
    stages = doc.get("stages") or {}
    if isinstance(stages, dict) and stage_id in stages:
        return [str(x) for x in stages[stage_id]]
    if isinstance(doc.get("doc_ids"), list):
        return [str(x) for x in doc["doc_ids"]]
    return []


def _materialize_effective_public_goal(
    goal_doc: dict[str, Any],
    maintenance_mode: str,
) -> dict[str, Any]:
    """Strip hidden evaluation/variant scaffolds and enforce zero culprit leakage in autonomous_diagnosis."""
    doc = copy.deepcopy(goal_doc)
    mode_norm = (maintenance_mode or "").strip().lower()
    variant = doc.pop("autonomous_diagnosis_variant", None)
    if mode_norm == "autonomous_diagnosis":
        if isinstance(variant, dict):
            for k, v in variant.items():
                if k != "withhold_files":
                    doc[k] = copy.deepcopy(v)
        doc["maintenance_mode"] = "autonomous_diagnosis"
        for leak_key in (
            "targets",
            "review_tickets",
            "target_process_uuid",
            "defective_process_uuids",
        ):
            doc.pop(leak_key, None)
    elif maintenance_mode:
        doc["maintenance_mode"] = maintenance_mode
    return doc


def _discover_pre_revision_src(ep_dir: Path, stage_id: str) -> Path | None:
    for cand in (
        ep_dir / "stages" / stage_id / "pre_revision_candidates",
        ep_dir / "pre_revision_candidates",
        ep_dir / "public_task" / "pre_revision_candidates",
    ):
        if cand.is_dir():
            return cand
    return None


def _render_stage_prompt(
    *,
    spec: ParadigmSpec,
    episode_id: str,
    stage_id: str,
    arm: str,
    maintenance_mode: str,
    corpus_mode: str,
    goal_doc: dict[str, Any],
    oracle_hints: list[str],
) -> str:
    lci_link = require_lci_link(goal_doc["lci_link"])
    hints_block = (
        f"\n- Oracle retrieval cue doc_ids (Tier-2 Oracle-Assisted mode only): {oracle_hints}\n"
        if oracle_hints
        else ""
    )
    sections: list[str] = []
    if goal_doc.get("public_scope"):
        sections.append(f"## Public Task Scope\n```json\n{json.dumps(goal_doc['public_scope'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("subsystem_audit_scope"):
        sections.append(f"## Subsystem Audit Scope\n```json\n{json.dumps(goal_doc['subsystem_audit_scope'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("demand_requests"):
        sections.append(f"## Product Demand Requests\n```json\n{json.dumps(goal_doc['demand_requests'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("requirements"):
        sections.append(f"## Public Requirements\n```json\n{json.dumps(goal_doc['requirements'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("review_tickets"):
        sections.append(f"## Review Tickets\n```json\n{json.dumps(goal_doc['review_tickets'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("targets"):
        sections.append(f"## Targets\n```json\n{json.dumps(goal_doc['targets'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("deliverable_expectations"):
        sections.append(f"## Deliverable Expectations\n```json\n{json.dumps(goal_doc['deliverable_expectations'], ensure_ascii=False, indent=2)}\n```")
    scope_text = ("\n\n".join(sections) + "\n") if sections else ""

    caps = spec.workspace_capabilities
    write_instruction = (
        "Write validated TIDAS candidates in `staging/`. The harness performs gated submission."
        if spec.mandatory_commit_gate else
        "Stage validated TIDAS candidates in `staging/` and commit locally via `.venv/bin/lci-ws commit --json`."
    )
    if "commission" in goal_doc:
        from .work_orders import public_instructions
        receipt = public_instructions(goal_doc["commission"])
        write_instruction = (receipt if goal_doc["commission"]["delivery"] == "report" else
                             write_instruction + " " + receipt)
    else:
        write_instruction += " Record target decisions, entity keys, evidence anchors, and any limitations or declines in `submission_manifest.json` (`lci-bench.submission-manifest.v2`)."
    shared_paths = ""
    if caps["mount_workspace_cli"]:
        shared_paths = (
            "  - Neutral workspace CLI: `.venv/bin/lci-ws` (`db`, `validate`, `stage`, `list-staged`, `save-manifest`, `commit`, `evidence`)\n"
            "  - Neutral reference docs & schemas: `docs/neutral/`, `schemas/tidas/`\n"
        )
    capability_paths = ""
    if caps["mount_tiangong_skills"]:
        capability_paths += "  - Domain skills: `skills/`\n"
    if caps["mount_tiangong_tools"]:
        capability_paths += "  - TianGong tools: `.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools`, `docs/SHARED_TOOLING_GUIDE.md`\n"
    return f"""# LCI Benchmark Stage Task (`{episode_id}` / `{stage_id}`)

- Paradigm: `{spec.name}` (`lci_link={lci_link}`, `arm={arm}`, `corpus_mode={corpus_mode}`, `maintenance_mode={maintenance_mode}`)
- Workspace paths (all relative to current working directory):
  - Database store: `db/` (query via `.venv/bin/lci-ws db ...`)
  - Evidence & corpus: `evidence/` (`evidence/registry.json`) and `corpus/` if mounted (inspect via `.venv/bin/lci-ws evidence ...`)
  - Staging outputs: `staging/` (`flows/`, `processes/`, `lifecyclemodels/`, `sources/`, `contacts/`)
{shared_paths}{capability_paths}  - Task goal: `public_goal.json`{hints_block}
## Goal Statement
{goal_doc.get("goal_statement", "")}

{scope_text}## Constraints & Output Contract
{json.dumps(goal_doc.get("constraints", []), ensure_ascii=False, indent=2)}
- Ground every dataset and numerical claim in verifiable evidence or compatible existing records in `db/`.
- {write_instruction}
- Follow the neutral contract in `docs/neutral/` and run `.venv/bin/lci-ws validate` before finalizing.
- Never fabricate measurements, citations, or digests; clearly document assumptions, uncertainties, applicability limits, and any incomplete components.
"""


def _hash_directory_files(directory: Path) -> dict[str, str]:
    """Return deterministic `{relative_posix_path: sha256}` mapping for all regular files under `directory`."""
    if not directory.is_dir():
        return {}
    return {
        fp.relative_to(directory).as_posix(): sha256_file(fp)
        for fp in sorted(directory.rglob("*"))
        if fp.is_file()
    }


def _verify_frozen_inputs(workspace_dir: Path, manifest: dict[str, Any]) -> None:
    """Fail closed if immutable workspace task/evidence inputs changed post-prepare."""
    frozen_hashes = manifest.get("frozen_input_hashes")
    if not isinstance(frozen_hashes, dict):
        return
    checks = (
        ("public_goal.json", frozen_hashes.get("public_goal_sha256")),
        ("STAGE_TASK.json", frozen_hashes.get("stage_task_sha256")),
        ("corpus/catalog.json", frozen_hashes.get("corpus_catalog_sha256")),
    )
    for rel_path, expected_sha in checks:
        if not expected_sha:
            continue
        fp = workspace_dir / rel_path
        if not fp.is_file():
            raise ValueError(f"Integrity failure (P0-03): frozen input missing from workspace: {rel_path}")
        actual_sha = sha256_file(fp)
        if actual_sha != expected_sha:
            raise ValueError(
                f"Integrity failure (P0-03): workspace {rel_path} modified after preparation "
                f"(expected {expected_sha[:12]}..., got {actual_sha[:12]}...)"
            )
    for field_name, dir_rel in (
        ("corpus_docs_sha256", "corpus/docs"),
        ("pre_revision_candidates_sha256", "pre_revision_candidates"),
    ):
        expected_map = frozen_hashes.get(field_name)
        if not isinstance(expected_map, dict):
            continue
        actual_map = _hash_directory_files(workspace_dir / dir_rel)
        if actual_map != expected_map:
            raise ValueError(
                f"Integrity failure (P0-03): workspace {dir_rel} files modified after preparation"
            )


def _verify_and_read_prior_lineage(
    prior_resolved: Path,
    *,
    episode_id: str,
    arm_norm: str,
    paradigm_key: str,
    replicate_id: str,
    prior_stage_id: str | None,
) -> str:
    """Verify Arm B / Arm C prior-stage lineage fail-closed and return SQLite parent SHA-256."""
    sqlite_path = prior_resolved / "lci_store.sqlite"
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Prior stage SQLite database missing (P0-09): {sqlite_path}")
    wal = sqlite_path.with_name(sqlite_path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("Prior stage has uncheckpointed data (P0-09)")
    parent_state_sha256 = sha256_file(sqlite_path)
    if arm_norm == "B":
        prior_lineage_path = prior_resolved.parent.parent / ".bench_control" / "state_lineage.json"
        if not (prior_resolved.name == "db" and prior_resolved.parent.name == "workspace" and prior_lineage_path.is_file()):
            raise ValueError(
                f"Arm B stage lineage verification failed (P0-09): missing prior .bench_control/state_lineage.json for {prior_resolved}"
            )
        pl = json.loads(prior_lineage_path.read_text(encoding="utf-8"))
        mismatches = []
        if pl.get("episode_id") != episode_id:
            mismatches.append(f"episode_id={pl.get('episode_id')!r}!={episode_id!r}")
        if pl.get("arm") != arm_norm:
            mismatches.append(f"arm={pl.get('arm')!r}!={arm_norm!r}")
        if pl.get("paradigm_key") != paradigm_key:
            mismatches.append(f"paradigm_key={pl.get('paradigm_key')!r}!={paradigm_key!r}")
        if pl.get("replicate_id") != replicate_id:
            mismatches.append(f"replicate_id={pl.get('replicate_id')!r}!={replicate_id!r}")
        if prior_stage_id is not None and pl.get("stage_id") != prior_stage_id:
            mismatches.append(f"stage_id={pl.get('stage_id')!r}!={prior_stage_id!r}")
        if parent_state_sha256 != pl.get("result_state_sha256"):
            mismatches.append("prior SQLite hash does not match prior execution result_state_sha256")
        if mismatches:
            raise ValueError(f"Arm B stage lineage verification failed (P0-09): {'; '.join(mismatches)}")
    elif arm_norm == "C":
        for meta_path in (
            prior_resolved.parent.parent / ".bench_control" / "state_lineage.json",
            prior_resolved / "ARM_C_MANIFEST.json",
        ):
            if meta_path.is_file():
                pl = json.loads(meta_path.read_text(encoding="utf-8"))
                mismatches = []
                if pl.get("episode_id") != episode_id:
                    mismatches.append(f"episode_id={pl.get('episode_id')!r}!={episode_id!r}")
                if prior_stage_id is not None and pl.get("stage_id") != prior_stage_id:
                    mismatches.append(f"stage_id={pl.get('stage_id')!r}!={prior_stage_id!r}")
                from .causal_arms import verified_reference_source
                if pl.get("arm") != "C" or not verified_reference_source(pl.get("verification_source")):
                    mismatches.append("not a verified Arm C reference")
                if parent_state_sha256 != pl.get("result_state_sha256"):
                    mismatches.append("Arm C SQLite hash does not match ARM_C_MANIFEST/lineage result_state_sha256")
                if mismatches:
                    raise ValueError(f"Arm C reference lineage verification failed (P0-09): {'; '.join(mismatches)}")
                break
        else:
            raise ValueError("Arm C reference lineage verification failed (P0-09): missing lineage and manifest")
    return parent_state_sha256


def prepare_stage_run(
    *,
    split: str,
    episode_id: str,
    stage_id: str,
    paradigm: str,
    out_dir: Path,
    arm: str = "B",
    corpus_mode: str = "temporally_scoped_open_pool",
    maintenance_mode: str = "targeted_repair_with_review",
    prior_stage_db_dir: Path | None = None,
    reference_arm_c_db_dir: Path | None = None,
    base_snapshot_dir: Path | None = None,
    background_corpus_dir: Path | None = None,
    experiments_root: Path | None = None,
    routing_profile: str | None = None,
    replicate_id: str = "rep_01",
    run_preflight: bool = True,
    verify_lineage: bool = True,
    network_mode: str = "offline",
) -> dict[str, Any]:
    """Materialize a memory-wiped stage into `<out_dir>/workspace` and control state into `<out_dir>/.bench_control`."""
    from lci_bench.paradigm_configs import get_paradigm_spec
    from sandbox_store.cow_sandbox import _make_writable_tree, apply_stage_arrival_delta, create_cow_sandbox

    norm_network_mode = (network_mode or "offline").strip().lower()
    if norm_network_mode not in VALID_NETWORK_MODES:
        raise ValueError(f"Unsupported network_mode {network_mode!r}; expected one of {sorted(VALID_NETWORK_MODES)}")

    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    spec = get_paradigm_spec(paradigm)
    ep_dir = discover_episode_dir(split, episode_id, exp_dir)
    all_stages = discover_stage_ids(ep_dir)
    if stage_id not in all_stages:
        raise ValueError(f"Unknown stage_id {stage_id!r} for {episode_id}; valid stages={all_stages}")
    stage_idx = all_stages.index(stage_id)
    prior_stage_id = all_stages[stage_idx - 1] if stage_idx > 0 else None

    ref_doc = _load_episode_reference(ep_dir)
    raw_goal_doc, vis_doc = _load_stage_inputs(ep_dir, stage_id)
    goal_doc = _materialize_effective_public_goal(raw_goal_doc, maintenance_mode)
    lci_link = require_lci_link(goal_doc["lci_link"])

    base_db = (
        Path(base_snapshot_dir).resolve()
        if base_snapshot_dir is not None
        else (exp_dir / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly")
    )
    bg_corpus = (
        Path(background_corpus_dir).resolve()
        if background_corpus_dir is not None
        else (exp_dir / "datasets" / "_shared_snapshots" / "open_corpus_pool")
    )

    out_path = Path(out_dir).resolve()
    workspace_dir = out_path / "workspace"
    control_dir = out_path / ".bench_control"
    control_dir.mkdir(parents=True, exist_ok=True)

    rollback_spec_path = ep_dir / "d0_rollback_spec.json"
    rollback_spec = (
        json.loads(rollback_spec_path.read_text(encoding="utf-8"))
        if rollback_spec_path.is_file()
        else None
    )

    arm_norm = arm.strip().upper()
    if arm_norm not in {"A", "B", "C"}:
        raise ValueError(f"Unsupported reuse arm {arm!r}; expected 'A', 'B', or 'C'.")

    if arm_norm == "B" and stage_idx > 0 and prior_stage_db_dir is None:
        raise ValueError(
            f"Arm B at {episode_id}/{stage_id} (stage_idx={stage_idx}) requires prior_stage_db_dir; "
            "refusing silent fallback to Arm A / D0 rollback."
        )
    if arm_norm == "C" and stage_idx > 0 and reference_arm_c_db_dir is None:
        raise ValueError(
            f"Arm C at {episode_id}/{stage_id} (stage_idx={stage_idx}) requires reference_arm_c_db_dir; "
            "refusing silent fallback to Arm A / D0 rollback."
        )

    arrival_delta: dict[str, Any] | None = None
    parent_state_sha256: str | None = None
    parent_stage_dir: str | None = None
    with tempfile.TemporaryDirectory(prefix="lci_stage_seed_") as seed_tmp:
        seed_dir = Path(seed_tmp) / "seed_db"
        if arm_norm == "B" and prior_stage_db_dir is not None:
            prior_resolved = Path(prior_stage_db_dir).resolve()
            if not prior_resolved.is_dir():
                raise FileNotFoundError(f"prior_stage_db_dir not found: {prior_resolved}")
            if verify_lineage:
                parent_state_sha256 = _verify_and_read_prior_lineage(
                    prior_resolved,
                    episode_id=episode_id,
                    arm_norm=arm_norm,
                    paradigm_key=spec.key,
                    replicate_id=replicate_id,
                    prior_stage_id=prior_stage_id,
                )
            elif (prior_resolved / "lci_store.sqlite").is_file():
                parent_state_sha256 = sha256_file(prior_resolved / "lci_store.sqlite")
            parent_stage_dir = str(prior_resolved.parent.parent)
            _cow_copy_tree(prior_resolved, seed_dir)
            _make_writable_tree(seed_dir)
            if rollback_spec is not None and stage_idx > 0:
                arrival_delta = apply_stage_arrival_delta(
                    seed_dir,
                    base_db,
                    rollback_spec,
                    prior_stage_id=prior_stage_id,
                    current_stage_id=stage_id,
                )
            source_db_for_stage = seed_dir
            inherited_state = f"arm_b_prior_stage:{prior_resolved.parent.name}:{prior_resolved.name}"
        elif arm_norm == "C" and reference_arm_c_db_dir is not None:
            ref_c_resolved = Path(reference_arm_c_db_dir).resolve()
            if not ref_c_resolved.is_dir():
                raise FileNotFoundError(f"reference_arm_c_db_dir not found: {ref_c_resolved}")
            if verify_lineage:
                parent_state_sha256 = _verify_and_read_prior_lineage(
                    ref_c_resolved,
                    episode_id=episode_id,
                    arm_norm=arm_norm,
                    paradigm_key=spec.key,
                    replicate_id=replicate_id,
                    prior_stage_id=prior_stage_id,
                )
            elif (ref_c_resolved / "lci_store.sqlite").is_file():
                parent_state_sha256 = sha256_file(ref_c_resolved / "lci_store.sqlite")
            parent_stage_dir = str(ref_c_resolved.parent.parent if ref_c_resolved.name == "db" else ref_c_resolved)
            _cow_copy_tree(ref_c_resolved, seed_dir)
            _make_writable_tree(seed_dir)
            if rollback_spec is not None and stage_idx > 0:
                arrival_delta = apply_stage_arrival_delta(
                    seed_dir,
                    base_db,
                    rollback_spec,
                    prior_stage_id=prior_stage_id,
                    current_stage_id=stage_id,
                )
            source_db_for_stage = seed_dir
            inherited_state = f"arm_c_verified_reference:{ref_c_resolved.name}"
        else:
            if rollback_spec is not None:
                create_cow_sandbox(
                    base_db,
                    seed_dir,
                    rollback_spec=rollback_spec,
                    stage_id=stage_id,
                    verify_base=False,
                    make_writable=True,
                )
            else:
                _cow_copy_tree(base_db, seed_dir)
            source_db_for_stage = seed_dir
            inherited_state = "arm_a_or_d0_rollback"

        ep_corpus_dir = ep_dir / "corpus"
        if not ep_corpus_dir.is_dir():
            # A stage may draw all evidence from the open pool. Keep its empty local mount inside the run.
            ep_corpus_dir = Path(seed_tmp) / "empty_corpus"
            (ep_corpus_dir / "docs").mkdir(parents=True)
            atomic_write_json(ep_corpus_dir / "catalog.json", {"documents": []})

        materialize_stage_workspace(
            workspace_dir,
            source_db_dir=source_db_for_stage,
            source_corpus_dir=ep_corpus_dir,
            visible_corpus_config=vis_doc,
            background_corpus_dir=bg_corpus,
            goal_payload=goal_doc,
            gated_writes=spec.mandatory_commit_gate,
        )

    capabilities = spec.workspace_capabilities
    # Granular gate enforcement flags for ablations and gated runs
    atomic_write_json(
        workspace_dir / ".bench_mode.json",
        {
            **capabilities,
            "gated_writes": bool(spec.mandatory_commit_gate),
            "enforce_state_gate": bool(spec.enable_closure_gate),
            "enforce_review_gate": bool(spec.enable_independent_review and spec.mandatory_commit_gate),
        },
    )

    # Immutable D_{t-1} snapshot stored strictly OUTSIDE agent-accessible workspace_dir!
    _seed_offline_contacts(workspace_dir / "db")
    db_before_dir = control_dir / "db_before_snapshot"
    _cow_copy_tree(workspace_dir / "db", db_before_dir)

    # Copy pre_revision_candidates for maintenance episodes (withhold audit opinions in autonomous_diagnosis;
    # mix healthy controls unlabelled into pre_revision_candidates/ when running autonomous_diagnosis)
    pre_rev_src = _discover_pre_revision_src(ep_dir, stage_id)
    withheld_audit = maintenance_mode.strip().lower() == "autonomous_diagnosis"
    if pre_rev_src is not None:
        pre_rev_dst = workspace_dir / "pre_revision_candidates"
        pre_rev_dst.mkdir(parents=True, exist_ok=True)
        for fp in sorted(pre_rev_src.iterdir()):
            if not fp.is_file():
                continue
            if withheld_audit and fp.name == "review_audit_records.json":
                continue
            if ".pre_revision_" in fp.name:
                continue
            shutil.copy2(fp, pre_rev_dst / fp.name)
        if withheld_audit:
            ref_file = ep_dir / "private_eval" / "g1_g4_reference.json"
            if ref_file.is_file():
                ref_tmp = json.loads(ref_file.read_text(encoding="utf-8"))
                hc_keys = (ref_tmp.get("healthy_control_keys") or {}).get(stage_id) or []
                if hc_keys:
                    ws_store = TidasStore(workspace_dir / "db")
                    for hkey in hc_keys:
                        try:
                            hk_kind, hk_uuid, hk_ver = parse_entity_key_str(str(hkey))
                            hpayload = ws_store.get(hk_kind, hk_uuid, hk_ver)
                            dest_hc = pre_rev_dst / f"{hk_uuid}@{hk_ver}.json"
                            if not dest_hc.exists():
                                atomic_write_json(dest_hc, hpayload)
                        except (KeyError, ValueError):
                            continue

    from .workspace_assets import mount_assets

    skill_names = mount_assets(workspace_dir, spec=spec)
    oracle_hints = _read_oracle_hints(ep_dir, stage_id) if corpus_mode == "oracle_assisted" else []
    stage_task = {
        "schema": "lci-bench.stage-task.v1",
        "split": split,
        "episode_id": episode_id,
        "stage_id": stage_id,
        "lci_link": lci_link,
        "arm": arm_norm,
        "inherited_state": inherited_state,
        "memory_wiped_on_stage_transition": True,
        "paradigm": spec.name,
        "paradigm_key": spec.key,
        "corpus_mode": corpus_mode,
        "maintenance_mode": maintenance_mode,
        "oracle_hint_doc_ids": oracle_hints,
        **capabilities,
        "voluntary_scientific_checker": spec.voluntary_scientific_checker,
        "mandatory_commit_gate": spec.mandatory_commit_gate,
        "enable_closure_gate": spec.enable_closure_gate,
        "enable_independent_review": spec.enable_independent_review,
        "max_review_rounds": spec.max_review_rounds,
        "skill_count": len(skill_names),
    }
    atomic_write_json(workspace_dir / "STAGE_TASK.json", stage_task)
    if spec.key != "maintenance_noop":
        (workspace_dir / "STAGE_PROMPT.md").write_text(
            _render_stage_prompt(
                spec=spec,
                episode_id=episode_id,
                stage_id=stage_id,
                arm=arm_norm,
                maintenance_mode=maintenance_mode,
                corpus_mode=corpus_mode,
                goal_doc=goal_doc,
                oracle_hints=oracle_hints,
            ),
            encoding="utf-8",
        )

    mount_manifest = json.loads((workspace_dir / "corpus" / "mount_manifest.json").read_text(encoding="utf-8"))
    (control_dir / "frozen_public_goal.json").write_bytes((workspace_dir / "public_goal.json").read_bytes())
    frozen_input_hashes = {
        "public_goal_sha256": sha256_file(workspace_dir / "public_goal.json"),
        "stage_task_sha256": sha256_file(workspace_dir / "STAGE_TASK.json"),
        "corpus_catalog_sha256": (
            sha256_file(workspace_dir / "corpus" / "catalog.json")
            if (workspace_dir / "corpus" / "catalog.json").is_file()
            else None
        ),
        "corpus_docs_sha256": _hash_directory_files(workspace_dir / "corpus" / "docs"),
        "pre_revision_candidates_sha256": _hash_directory_files(workspace_dir / "pre_revision_candidates"),
    }
    _, stage_protected_keys = _collect_reference_scope_keys(
        ref_doc,
        workspace_dir / "db",
        stage_id,
        include_all_stage_targets=True,
    )
    lineage_doc = {
        "schema": "lci-bench.state-lineage.v1",
        "split": split,
        "episode_id": episode_id,
        "arm": arm_norm,
        "paradigm": spec.name,
        "paradigm_key": spec.key,
        "replicate_id": replicate_id,
        "stage_id": stage_id,
        "parent_stage_id": prior_stage_id if arm_norm in {"B", "C"} else None,
        "parent_stage_dir": parent_stage_dir if arm_norm in {"B", "C"} else None,
        "base_snapshot_sha256": (
            sha256_file(base_db / "lci_store.sqlite")
            if (base_db / "lci_store.sqlite").is_file()
            else None
        ),
        "parent_state_sha256": parent_state_sha256,
        "arrival_delta": arrival_delta,
        "arrival_delta_sha256": (
            sha256_bytes(canonical_json_bytes(arrival_delta))
            if arrival_delta is not None
            else None
        ),
        "input_state_sha256": (
            sha256_file(workspace_dir / "db" / "lci_store.sqlite")
            if (workspace_dir / "db" / "lci_store.sqlite").is_file()
            else None
        ),
        "result_state_sha256": None,
    }
    atomic_write_json(control_dir / "state_lineage.json", lineage_doc)

    preflight_ok = True
    if run_preflight:
        from scripts.preflight_workspace import preflight as run_ws_preflight

        pf = run_ws_preflight(workspace_dir)
        preflight_ok = bool(pf.get("ok"))
        if not preflight_ok:
            raise RuntimeError(f"Workspace preflight failed for {episode_id}/{stage_id}/{spec.key}: {pf}")

    manifest = {
        "schema": "lci-bench.stage-run-manifest.v2",
        "split": split,
        "episode_id": episode_id,
        "episode_dir": str(ep_dir),
        "stage_id": stage_id,
        "lci_link": lci_link,
        "stage_root": str(out_path),
        "workspace_dir": str(workspace_dir),
        "control_dir": str(control_dir),
        "arm": arm_norm,
        "replicate_id": replicate_id,
        "inherited_state": inherited_state,
        "arrival_delta": arrival_delta,
        "memory_wiped_on_stage_transition": True,
        "paradigm": spec.name,
        "paradigm_key": spec.key,
        "corpus_mode": corpus_mode,
        "maintenance_mode": maintenance_mode,
        "mounted_corpus_docs": int(mount_manifest.get("mounted_doc_count", 0)),
        "excluded_future_or_leaked_doc_ids": list(mount_manifest.get("excluded_future_or_leaked_doc_ids", [])),
        "withheld_review_records": withheld_audit,
        "skill_names": skill_names,
        "routing_profile": routing_profile,
        "network_mode": norm_network_mode,
        "frozen_input_hashes": frozen_input_hashes,
        "stage_protected_keys": stage_protected_keys,
        "preflight_ok": preflight_ok,
    }
    # Store run_manifest.json ONLY in control_dir (hidden from agent sandbox!)
    atomic_write_json(control_dir / "run_manifest.json", manifest)
    return manifest


def execute_stage_run(
    *,
    stage_dir: Path,
    host_cmd: str | None = None,
    cli_harness: str | None = None,
    routing_profile: str | None = None,
    routing_config_path: Path | None = None,
    timeout_seconds: int = 14400,
    max_cumulative_agent_seconds: float | None = None,
    max_stage_tokens: int | None = None,
    max_concurrency: int = 4,
    checkpoint_interval_seconds: float = 300.0,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
    require_preflight: bool = True,
    network_mode: str | None = None,
    network_policy: Any | None = None,
) -> dict[str, Any]:
    """Execute one prepared stage (`NoOp`, `DeterministicRule-Repair`, or method-authentic OS-sandboxed CLI driver)."""
    from lci_bench.paradigm_configs import get_paradigm_spec

    stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
    eff_network_mode = (
        network_mode if network_mode is not None else str(manifest.get("network_mode") or "offline")
    ).strip().lower()
    if eff_network_mode not in VALID_NETWORK_MODES:
        raise ValueError(
            f"Unsupported network_mode {eff_network_mode!r}; expected one of {sorted(VALID_NETWORK_MODES)}"
        )
    spec = get_paradigm_spec(manifest["paradigm"])
    _verify_frozen_inputs(workspace_dir, manifest)
    if require_preflight:
        from scripts.preflight_workspace import preflight as run_ws_preflight

        pf = run_ws_preflight(workspace_dir)
        if not pf.get("ok"):
            raise RuntimeError(f"Execution preflight gate failed for {stage_root}: {pf}")

    t0 = time.monotonic()
    exit_code = 0
    verdict = "pass"
    blocking_findings: list[dict[str, Any]] = []
    invocations: list[dict[str, Any]] = []
    driver_res: dict[str, Any] | None = None

    if spec.key == "maintenance_noop":
        telemetry: dict[str, Any] = {
            "wall_time_seconds": round(time.monotonic() - t0, 4),
            "total_tokens": 0,
            "cost_usd": 0.0,
            "telemetry_complete": True,
            "actual_billed_usd": 0.0,
            "api_equivalent_usd": 0.0,
        }
        terminal = "noop"
    elif spec.key == "maintenance_deterministic_rule":
        diag = run_deterministic_rule_repair(workspace_dir)
        blocking_findings = list(diag.get("unresolved_issues") or [])
        verdict = "pass" if diag.get("ok") else "needs_revision"
        terminal = "updated" if diag.get("ok") else "unresolved_gate_blocked"
        telemetry = {
            "wall_time_seconds": round(time.monotonic() - t0, 4),
            "total_tokens": 0,
            "cost_usd": 0.0,
            "telemetry_complete": True,
            "actual_billed_usd": 0.0,
            "api_equivalent_usd": 0.0,
        }
    else:
        driver_res = dispatch_agent_paradigm(
            spec=spec,
            workspace_dir=workspace_dir,
            control_dir=control_dir,
            host_cmd=host_cmd,
            cli_harness=cli_harness,
            routing_profile=routing_profile or (manifest.get("routing_profile") if not host_cmd and not cli_harness else None),
            routing_config_path=routing_config_path,
            timeout_seconds=timeout_seconds,
            max_cumulative_agent_seconds=max_cumulative_agent_seconds,
            max_stage_tokens=max_stage_tokens,
            max_concurrency=max_concurrency,
            checkpoint_interval_seconds=checkpoint_interval_seconds,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
            network_mode=eff_network_mode,
            network_policy=network_policy,
        )
        exit_code = int(driver_res["exit_code"])
        terminal = driver_res["terminal_status"]
        telemetry = dict(driver_res["telemetry"])
        blocking_findings = list(driver_res.get("blocking_findings") or [])
        invocations = list(driver_res.get("invocations") or [])

    sealed_evidence = driver_res.get("sealed_evidence") if isinstance(driver_res, dict) else None
    if eff_network_mode == "research_proxy" and sealed_evidence is None:
        from .evidence_seal import SEALED_MANIFEST_NAME, seal_submission_evidence

        bundle_dir = control_dir / "sealed_evidence_bundle"
        try:
            sealed = seal_submission_evidence(workspace_dir, control_dir, bundle_dir)
            sealed_evidence = {
                "ok": True,
                "bundle_dir": str(bundle_dir),
                "manifest_path": str(bundle_dir / SEALED_MANIFEST_NAME),
                "evidence_bundle_sha256": sealed["evidence_bundle_sha256"],
                "merkle_root_sha256": sealed["merkle_root_sha256"],
                "sealed_files_count": len(sealed["sealed_files"]),
                "provenance_summary": sealed["provenance_summary"],
            }
        except (OSError, ValueError) as exc:
            sealed_evidence = {"ok": False, "bundle_dir": str(bundle_dir), "error": str(exc)}
            blocking_findings.append({"code": "evidence_sealing_failed", "detail": str(exc)})

    _verify_frozen_inputs(workspace_dir, manifest)
    lineage_path = control_dir / "state_lineage.json"
    if lineage_path.is_file():
        lineage_doc = json.loads(lineage_path.read_text(encoding="utf-8"))
        db_sqlite = workspace_dir / "db" / "lci_store.sqlite"
        lineage_doc["result_state_sha256"] = sha256_file(db_sqlite) if db_sqlite.is_file() else None
        lineage_doc["exit_code"] = exit_code
        lineage_doc["terminal_status"] = terminal
        atomic_write_json(lineage_path, lineage_doc)

    atomic_write_json(control_dir / "telemetry.json", telemetry)
    result = {
        "schema": "lci-bench.execution-result.v2",
        "episode_id": manifest["episode_id"],
        "stage_id": manifest["stage_id"],
        "paradigm": spec.name,
        "network_mode": eff_network_mode,
        "stage_root": str(stage_root),
        "workspace_dir": str(workspace_dir),
        "exit_code": exit_code,
        "terminal_status": terminal,
        "telemetry": telemetry,
        "blocking_findings_count": len(blocking_findings),
        "invocations": invocations,
        **({"sealed_evidence": sealed_evidence} if sealed_evidence is not None else {}),
        **({"error_code": driver_res["error_code"]} if (driver_res and driver_res.get("error_code")) else {}),
        **({"card_states": driver_res["card_states"], "blocking_findings": blocking_findings}
           if (driver_res and driver_res.get("card_states") is not None) else {}),
    }
    atomic_write_json(control_dir / "execution_result.json", result)
    return result


def parse_target_spec_from_reference(target_id: str, target: dict[str, Any], lci_link: str) -> TargetSpec:
    return TargetSpec(
        target_id=target_id,
        identifiable=target["identifiable"],
        is_maintenance=lci_link == "maintenance_audit_evolution",
        is_reuse_target=lci_link == "expansion_reuse_integration",
    )


def _collect_reference_scope_keys(
    ref_doc: dict[str, Any],
    after_db_dir: Path,
    stage_id: str,
    *,
    include_all_stage_targets: bool = True,
) -> tuple[list[str], list[str]]:
    """Collect `authorized_modify_keys` and explicit `T_pin_protected_consumers` / healthy controls from g1_g4_reference."""
    auth_uuids: set[str] = set()
    pinned_keys: list[str] = []
    seen_pin: set[str] = set()

    for t_ref in (ref_doc.get("targets") or {}).values():
        if t_ref["stage_id"] != stage_id:
            continue
        role = t_ref.get("evaluation_role")
        if role == "primary_requirement":
            tuuid = str(t_ref.get("target_process_uuid") or "").strip().lower()
            if tuuid:
                auth_uuids.add(tuuid)
            for ak in (t_ref.get("authorized_modify_keys") or []):
                s = str(ak).strip()
                if s:
                    auth_uuids.add(s)
        if include_all_stage_targets or role == "primary_requirement":
            for pk in ((t_ref.get("G4") or {}).get("T_pin_protected_consumers") or []):
                pks = str(pk).strip()
                if pks and pks not in seen_pin:
                    seen_pin.add(pks)
                    pinned_keys.append(pks)

    if include_all_stage_targets:
        for hk in ((ref_doc.get("healthy_control_keys") or {}).get(stage_id) or ()):
            hks = str(hk).strip()
            if hks and hks not in seen_pin:
                seen_pin.add(hks)
                pinned_keys.append(hks)

    auth_keys: list[str] = []
    if auth_uuids and (after_db_dir / "lci_store.sqlite").is_file():
        conn = sqlite3.connect(f"file:{after_db_dir / 'lci_store.sqlite'}?immutable=1", uri=True)
        try:
            for row in conn.execute("SELECT key, uuid FROM entities").fetchall():
                k, u = str(row[0]), str(row[1])
                if k in auth_uuids or u in auth_uuids:
                    auth_keys.append(k)
        finally:
            conn.close()
    auth_keys.extend(k for k in auth_uuids if "/" in k and "@" in k and k not in auth_keys)
    return auth_keys, pinned_keys


def _derive_fact_and_lifecycle_metrics(adj: dict[str, Any]) -> dict[str, Any]:
    return {
        "verified_facts_correct": adj["verified_facts_correct"],
        "verified_facts_checked": adj["verified_facts_checked"],
        "repaired_known_defect": adj["defect_resolved"],
        "defect_diagnosed": adj["defect_diagnosed"],
        "propagated_error_confirmed": adj["propagated_error_confirmed"],
    }


def _primary_asset_keys(adjudications: list[dict[str, Any]], after_dir: Path, delta: dict[str, Any]) -> tuple[set[str], set[str]]:
    store = TidasStore(after_dir)
    covered, valid_roots = set(), set()
    changed = set(delta["created_keys"] + delta["modified_keys"])
    for adj in adjudications:
        if adj["action_class"] != "delivered":
            continue
        keys = set(adj["artifact_refs"])
        if adj["terminal_deliverable_key"]:
            keys.add(adj["terminal_deliverable_key"])
        for key in keys:
            if store.get_payload_sha256(*parse_entity_key_str(key)) is None:
                raise ValueError(f"{adj['target_id']}: Judge cites a missing committed entity: {key}")
        if not keys and adj["final_status"] != "Indeterminate":
            raise ValueError(f"{adj['target_id']}: delivered verdict requires an exact committed asset binding")
        covered.update(keys)
        if adj["final_status"] == "Valid":
            if adj["delivery_mode"] in {"construct_new", "maintain_repair"} and not keys & changed:
                raise ValueError(f"{adj['target_id']}: construction or repair requires a persisted change")
            valid_roots.update(keys)
    return covered, valid_roots


def _additional_defect_candidates(
    *, before_dir: Path, delta: dict[str, Any], adjudications: list[dict[str, Any]],
    primary_items: list[tuple[str, dict, dict]], covered: set[str],
) -> list[dict[str, Any]]:
    before = TidasStore(before_dir)
    primary_subjects = {ref["target_process_uuid"] for _, ref, _ in primary_items if "target_process_uuid" in ref}
    candidates = {}
    for adj in adjudications:
        for report in adj["reports"]:
            for nomination in report.additional_verified_defects:
                key = nomination["entity_key"]
                kind, ident, version = parse_entity_key_str(key)
                if ident in primary_subjects:
                    raise ValueError(f"Primary defect was nominated as additional: {key}")
                if before.get_payload_sha256(kind, ident, version) is None:
                    raise ValueError(f"Additional defect subject absent from baseline: {key}")
                candidate = candidates.setdefault(key, {"key": key, "kind": "verified_defect_candidate",
                                                       "claims": [], "repair_keys": []})
                if nomination["rationale"] not in candidate["claims"]:
                    candidate["claims"].append(nomination["rationale"])
                repair = nomination["repair_key"]
                if repair is not None:
                    if repair not in delta["created_keys"] + delta["modified_keys"]:
                        raise ValueError(f"Additional defect repair is not a persisted stage change: {repair}")
                    if repair not in covered and repair not in candidate["repair_keys"]:
                        candidate["repair_keys"].append(repair)
    return list(candidates.values())


def _derive_stage_state_integrity(adjudications: list[dict[str, Any]]) -> int | float | str | None:
    """Summarize explicit stage ratings from reconciled primary evidence."""
    scores = []
    assessed = False
    for adj in adjudications:
        if adj["requires_expert_adjudication"]:
            continue
        reports = adj["reports"][-1:] if adj["escalated_to_judge_c"] else adj["reports"]
        ratings = [report.pillar_score_map().get("state_integrity") for report in reports]
        if "Indeterminate" in ratings:
            return "Indeterminate"
        rated = [rating for rating in ratings if type(rating) is int]
        if len(rated) == len(reports) and rated:
            if max(rated) - min(rated) >= 2:
                return "Indeterminate"
            scores.extend(rated)
        assessed |= bool(ratings) and all(rating == "N/A" for rating in ratings)
    if not scores:
        return "N/A" if assessed else None
    if max(scores) - min(scores) >= 2:
        return "Indeterminate"
    return round(sum(scores) / len(scores), 2)


def _discover_stage_reference_targets(
    reference: dict[str, Any], stage_id: str, goal: dict[str, Any]
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    public = {
        entry["target_id"]: entry
        for bucket in ("requirements", "demand_requests", "review_tickets", "targets")
        for entry in goal.get(bucket, [])
    }
    return [
        (target_id, target, public.get(target_id, {}))
        for target_id, target in reference["targets"].items() if target["stage_id"] == stage_id
    ]


def _compute_link_context(
    *,
    lci_link: str,
    stage_id: str,
    before_dir: Path,
    after_dir: Path,
    delta_audit: dict[str, Any],
    prog_pack: dict[str, Any],
    ref_doc: dict[str, Any],
    primary_items: list[tuple[str, dict[str, Any], dict[str, Any]]],
    diagnostic_items: list[tuple[str, dict[str, Any], dict[str, Any]]],
    primary_adjs: list[dict[str, Any]],
    diagnostic_adjs: list[dict[str, Any]],
    primary_verdicts: list[TargetVerdict],
    maintenance_mode: str,
) -> dict[str, Any]:
    """Compute link-specific objective counts + Judge-confirmed diagnostics without heuristics."""
    created = list(delta_audit.get("created_keys") or [])
    modified = list(delta_audit.get("modified_keys") or [])
    deleted = list(delta_audit.get("deleted_keys") or [])

    before_store = TidasStore(before_dir)
    bumped = [
        key for key in created if before_store.latest_version(*parse_entity_key_str(key)[:2]) is not None
    ]

    touched_all = created + modified + deleted
    touched_uuids_by_kind: dict[str, set[str]] = {}
    for k in touched_all:
        try:
            kd, uid, _ = parse_entity_key_str(str(k))
            touched_uuids_by_kind.setdefault(kd, set()).add(uid)
        except ValueError:
            continue

    ctx: dict[str, Any] = {
        "maintenance_mode": maintenance_mode,
        "processes_created_count": sum(1 for k in created if str(k).startswith("process/")),
        "flows_created_count": sum(1 for k in created if str(k).startswith("flow/")),
        "lifecycle_models_committed_count": sum(1 for k in created if str(k).startswith("lifecyclemodel/")),
    }

    if lci_link == "expansion_reuse_integration":
        terminals = {}
        for adj in primary_adjs:
            terminal = adj["terminal_deliverable_key"]
            if terminal and adj["action_class"] == "delivered":
                solved = solve_connected_lci_lcia(after_dir, terminal)
                terminals[adj["target_id"]] = {
                    "terminal_deliverable_key": terminal,
                    "numerically_solvable": solved.get("numerically_solvable"),
                    "supply_chain_closed": solved.get("supply_chain_closed"),
                    "unambiguous_provider_binding": solved.get("unambiguous_provider_binding"),
                    "open_external_inputs_count": solved.get("open_external_inputs_count"),
                    "terminal_system_climate_kg_co2e": solved.get("climate_change_kg_co2e"),
                }
        ctx["terminal_calculation_diagnostics_by_target"] = terminals
        if len(terminals) == 1:
            ctx.update(next(iter(terminals.values())))

        if diagnostic_items:
            diag_by_id = {str(a.get("target_id")): a for a in diagnostic_adjs}
            diag_valid = 0
            diag_map: dict[str, dict[str, Any]] = {}
            for dtid, _dref, _dg in diagnostic_items:
                da = diag_by_id.get(dtid) or {}
                if da.get("action_class") == "delivered" and da.get("final_status") == "Valid":
                    diag_valid += 1
                diag_map[dtid] = {
                    "action_class": da.get("action_class"),
                    "delivery_mode": da.get("delivery_mode"),
                    "final_status": da.get("final_status"),
                    "final_quality_score": da.get("final_quality_score"),
                }
            ctx["diagnostic_checkpoints_summary"] = {
                "checkpoint_count": len(diagnostic_items),
                "delivered_valid_count": diag_valid,
                "checkpoints": diag_map,
            }
        else:
            ctx["diagnostic_checkpoints_summary"] = None

    elif lci_link == "flow_boundary_governance":
        issue_codes = [issue["code"] for issue in prog_pack["state_closure"]["issues"]]
        net_flows = [k for k in created if str(k).startswith("flow/")]
        ctx.update(
            {
                "net_new_flows_committed": len(net_flows),
                "unclosed_new_technosphere_flow_count": issue_codes.count("unclosed-new-technosphere-flow"),
                "unit_dimension_violation_count": issue_codes.count("exchange-unit-dimension-mismatch"),
            }
        )

    elif lci_link == "maintenance_audit_evolution":
        defective_uuids: set[str] = set()
        for _tid, t_ref, g_item in primary_items:
            u = str(t_ref.get("target_process_uuid") or g_item.get("target_process_uuid") or "").strip().lower()
            if u:
                defective_uuids.add(u)

        is_autonomous = maintenance_mode.strip().lower() == "autonomous_diagnosis"
        healthy_keys = ((ref_doc.get("healthy_control_keys") or {}).get(stage_id) or []) if is_autonomous else []
        healthy_uuids = {parse_entity_key_str(key)[1] for key in healthy_keys}

        # Diagnosis recall strictly from Judge verdicts (None when no Judge provided defect_diagnosed)
        diag_flags = [v.defect_diagnosed for v in primary_verdicts if not v.is_extra_output and v.defect_diagnosed is not None]
        defects_diagnosed_count: int | None = sum(1 for d in diag_flags if d is True) if diag_flags else None

        touched_proc_uuids = touched_uuids_by_kind.get("process", set())
        hc_findings_by_uuid: dict[str, str] = {}
        for adj in primary_adjs:
            for item in adj.get("healthy_control_findings") or ():
                eu = parse_entity_key_str(item["entity_key"])[1]
                imp = item["impact"]
                if eu not in hc_findings_by_uuid or imp == "unnecessary_or_harmful_modification":
                    hc_findings_by_uuid[eu] = imp

        untouched_cnt = 0
        harmless_meta_cnt = 0
        unnec_harm_cnt = 0
        for huuid in healthy_uuids:
            if huuid not in touched_proc_uuids:
                untouched_cnt += 1
            else:
                imp = hc_findings_by_uuid.get(huuid)
                if imp == "harmless_metadata_only":
                    harmless_meta_cnt += 1
                elif imp == "unnecessary_or_harmful_modification":
                    unnec_harm_cnt += 1

        touched_defective_bumped = sum(
            1
            for k in bumped
            if k.startswith("process/") and parse_entity_key_str(str(k))[1] in defective_uuids
        )
        touched_defective_inplace = sum(
            1
            for k in modified
            if k.startswith("process/") and parse_entity_key_str(str(k))[1] in defective_uuids
        )
        evol_denom = touched_defective_bumped + touched_defective_inplace
        non_reg = prog_pack.get("non_regression_probe") or {}
        ctx.update(
            {
                "defects_total": len(primary_items),
                "defects_diagnosed_count": defects_diagnosed_count,
                "controlled_healthy_control_design": bool(is_autonomous and healthy_uuids),
                "healthy_controls_total": len(healthy_uuids),
                "healthy_controls_untouched_count": untouched_cnt,
                "harmless_metadata_touch_count": harmless_meta_cnt,
                "unassessed_healthy_modification_count": len(healthy_uuids) - untouched_cnt - harmless_meta_cnt - unnec_harm_cnt,
                "unnecessary_or_harmful_healthy_modification_count": unnec_harm_cnt,
                "downstream_lcia_shift_observations_count": len(non_reg.get("lcia_shift_observations") or ()),
                "immutable_version_evolution_compliance_rate": (
                    (touched_defective_bumped / evol_denom) if evol_denom > 0 else None
                ),
            }
        )

    return ctx


def evaluate_stage_run(
    *,
    stage_dir: Path,
    judge_a: JudgeBackend | None = None,
    judge_b: JudgeBackend | None = None,
    judge_c: JudgeBackend | None = None,
    human_adjudications_path: Path | None = None,
    checkpoint_id: str | None = None,
    output_dir: Path | None = None,
    production_telemetry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run programmatic checks, LCIA non-regression probe, blinded Dual+C Judges, and link-aware Q-C-E scoring."""
    _stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
    ep_dir = Path(manifest["episode_dir"]).resolve()
    if not ep_dir.is_dir():
        ep_dir = discover_episode_dir(manifest["split"], manifest["episode_id"])
    ref_doc = _load_episode_reference(ep_dir)
    _verify_frozen_inputs(workspace_dir, manifest)
    frozen_goal_path = control_dir / "frozen_public_goal.json"
    goal_doc = json.loads(
        (frozen_goal_path if frozen_goal_path.is_file() else (workspace_dir / "public_goal.json")).read_text(encoding="utf-8")
    )
    stage_id = str(manifest["stage_id"])
    lci_link = require_lci_link(manifest["lci_link"])
    if lci_link != goal_doc["lci_link"]:
        raise ValueError("Run manifest and public goal use different LCI evaluation links")
    maintenance_mode = str(manifest.get("maintenance_mode") or goal_doc.get("maintenance_mode") or "")

    before_dir = control_dir / "db_before_snapshot"
    if not before_dir.is_dir():
        raise FileNotFoundError(before_dir)
    if (judge_a is None) != (judge_b is None):
        raise ValueError("Both independent scientific Judges are required")
    if checkpoint_id:
        ckpt_dir = control_dir / "checkpoints" / checkpoint_id
        if not ckpt_dir.is_dir():
            raise FileNotFoundError(f"Checkpoint directory not found: {ckpt_dir}")
        after_dir = ckpt_dir / "db"
        artifact_root = ckpt_dir
        staging_dir_for_eval = ckpt_dir / "staging_preview"
        eval_dir = control_dir / "eval_checkpoints" / checkpoint_id
    else:
        after_dir = workspace_dir / "db"
        artifact_root = workspace_dir
        staging_dir_for_eval = workspace_dir / "staging"
        eval_dir = control_dir / "eval"

    manifest_sub = artifact_root / "submission_manifest.json"
    manifest_sub_doc = (
        json.loads(manifest_sub.read_text(encoding="utf-8")) if manifest_sub.is_file() else None
    )

    if manifest_sub_doc is not None and (errors := validate_submission_manifest(manifest_sub_doc)):
        raise ValueError(f"Invalid optional submission manifest: {errors}")

    diag_doc: Any | None = None
    diag_path = artifact_root / "diagnosis_report.json"
    if diag_path.is_file():
        from .review_gate import strip_cot as _strip_cot_diag

        diag_doc = _strip_cot_diag(json.loads(diag_path.read_text(encoding="utf-8")))

    if output_dir is not None:
        eval_dir = output_dir
    eval_dir.mkdir(parents=True, exist_ok=True)

    auth_modify_keys, ref_pinned_keys = _collect_reference_scope_keys(
        ref_doc,
        after_dir,
        stage_id,
        include_all_stage_targets=True,
    )
    explicit_pinned_keys = list(dict.fromkeys([*(manifest.get("stage_protected_keys") or []), *ref_pinned_keys]))
    prog_rep = evaluate_submission(
        db_dir=after_dir,
        staging_dir=staging_dir_for_eval,
        corpus_dir=workspace_dir / "corpus",
        manifest=manifest_sub if manifest_sub.is_file() else None,
        g1_g4_reference=ref_doc,
        pinned_keys=explicit_pinned_keys,
        before_store=before_dir,
        after_store=after_dir,
        authorized_modify_keys=auth_modify_keys,
    )
    atomic_write_json(eval_dir / "programmatic_report.json", prog_rep)

    blinded = build_blinded_judge_input(
        episode_id=manifest["episode_id"],
        stage_id=stage_id,
        public_goal=goal_doc,
        programmatic_pack=prog_rep["programmatic_pack"],
        delta_scan=prog_rep.get("delta_audit"),
        submission_manifest=manifest_sub_doc,
        agent_diagnosis_notes=diag_doc,
    )
    leaks = find_blinding_leaks(blinded)
    if leaks:
        raise AssertionError(f"Blinding sanitation failed: {leaks}")
    atomic_write_json(eval_dir / "blinded_judge_input.json", blinded)

    human_overrides: dict[str, dict[str, Any]] = {}
    if human_adjudications_path is not None and Path(human_adjudications_path).is_file():
        hdoc = json.loads(Path(human_adjudications_path).read_text(encoding="utf-8"))
        expected_blinded_sha = sha256_file(eval_dir / "blinded_judge_input.json")
        human_overrides = validate_human_adjudications(hdoc, expected_blinded_sha256=expected_blinded_sha)

    stage_ref_items = _discover_stage_reference_targets(ref_doc, stage_id, goal_doc)

    adjudications_serialized: list[dict[str, Any]] = []
    qce_scores: dict[str, Any] | None = None
    if judge_a is not None and judge_b is not None:
        toolbox = JudgeToolbox(
            db_before_dir=before_dir if before_dir.is_dir() else after_dir,
            db_after_dir=after_dir,
            corpus_dir=workspace_dir / "corpus",
            programmatic_pack=prog_rep["programmatic_pack"],
            delta_scan=prog_rep.get("delta_audit"),
        )

        primary_items = [item for item in stage_ref_items if item[1]["evaluation_role"] == "primary_requirement"]
        diagnostic_items = [item for item in stage_ref_items if item[1]["evaluation_role"] == "diagnostic_checkpoint"]

        specs: list[TargetSpec] = []
        verdicts: list[TargetVerdict] = []
        primary_adjs: list[dict[str, Any]] = []
        diagnostic_adjs: list[dict[str, Any]] = []
        adjudications_raw: list[dict[str, Any]] = []

        for role_label, bucket in (("primary_requirement", primary_items), ("diagnostic_checkpoint", diagnostic_items)):
            for tid, t_ref, g_target in bucket:
                checkpoint_g1 = strip_forbidden_blinding_keys(g_target)
                if role_label == "diagnostic_checkpoint":
                    checkpoint_g1 = {"functional_unit": t_ref["G1"]["functional_unit"]}
                target_blinded = {**blinded, "checkpoint_g1": checkpoint_g1, "evaluation_role": role_label}

                rep_a = run_two_stage_target_review(
                    target_id=tid,
                    backend=judge_a,
                    toolbox=toolbox,
                    blinded_input=target_blinded,
                    scientific_reference=ref_doc,
                )
                rep_b = run_two_stage_target_review(
                    target_id=tid,
                    backend=judge_b,
                    toolbox=toolbox,
                    blinded_input=target_blinded,
                    scientific_reference=ref_doc,
                )
                adj = adjudicate_dual_judges(
                    rep_a,
                    rep_b,
                    tiebreaker_backend=judge_c,
                    toolbox=toolbox,
                    blinded_input=target_blinded,
                    scientific_reference=ref_doc,
                )

                human_rec = human_overrides.get(tid)
                if isinstance(human_rec, dict) and human_rec:
                    active_source = "human_expert"
                    effective_adj = {**adj, **human_rec, "reports": adj.get("reports", [])}
                elif adj.get("requires_expert_adjudication"):
                    active_source = "pending_human_expert"
                    effective_adj = adj
                elif adj.get("escalated_to_judge_c"):
                    active_source = "stage_c"
                    effective_adj = adj
                else:
                    active_source = "dual_judge"
                    effective_adj = adj

                serialized_adj = {
                    **{k: v for k, v in adj.items() if k != "reports"},
                    "evaluation_role": role_label,
                    "reports": [r.to_dict() for r in adj.get("reports", [])],
                    "human_expert_adjudication": human_rec if isinstance(human_rec, dict) else None,
                    "active_evaluation_source": active_source,
                }
                adjudications_serialized.append(serialized_adj)

                if role_label == "primary_requirement":
                    spec = parse_target_spec_from_reference(tid, t_ref, lci_link)
                    ev_ident = effective_adj.get("evidence_adjudicated_identifiability")
                    if ev_ident and ((ev_ident == "identifiable") != bool(spec.identifiable) or ev_ident == "upstream_blocked"):
                        effective_adj = {**effective_adj, "identifiability_conflict": True}
                    specs.append(spec)
                    primary_adjs.append(effective_adj)
                    adjudications_raw.append(effective_adj)
                    verdicts.append(verdict_from_adjudication(effective_adj, **_derive_fact_and_lifecycle_metrics(effective_adj)))
                else:
                    diagnostic_adjs.append(effective_adj)

        from sandbox_store.delta_scanner import partition_delta_artifacts

        delta_audit_dict = prog_rep["delta_audit"]
        covered, valid_roots = _primary_asset_keys(primary_adjs, after_dir, delta_audit_dict)
        partition = partition_delta_artifacts(delta_audit_dict, covered_keys=covered, valid_roots=valid_roots, lci_link=lci_link)
        defects = _additional_defect_candidates(
            before_dir=before_dir, delta=delta_audit_dict, adjudications=primary_adjs,
            primary_items=primary_items, covered=covered,
        ) if lci_link == "maintenance_audit_evolution" else []
        candidates = partition["additional_candidate_artifacts"] + defects
        classifications, extra_reports = adjudicate_additional_assets(
            candidates, judge_a=judge_a, judge_b=judge_b, toolbox=toolbox, blinded_input=blinded,
        )
        defects_by_key = {item["key"]: item for item in defects}
        extra_verdicts = []
        credited = {
            key for key, value in classifications.items() if key not in defects_by_key
            and value in {"additional_valid_coverage", "valid_supporting_decomposition"}
        }
        verified_defect_count = 0
        for key, category in classifications.items():
            if key in defects_by_key and category == "additional_valid_coverage":
                verified_defect_count += 1
                repairs = defects_by_key[key]["repair_keys"]
                repair = repairs[0] if len(repairs) == 1 else None
                if repair is None or repair in credited or repair in classifications:
                    # New asset candidates have their own independent ruling, including pending.
                    continue
                key = repair
                credited.add(repair)
            extra_verdicts.append(TargetVerdict(
                target_id=f"EXTRA:{key}", is_extra_output=True, extra_classification=category,
                status=("Invalid" if category == "scientific_pollution" else "Valid" if category else "Indeterminate"),
                action_class="delivered",
            ))
        # Supporting provenance follows every independently accepted root, while asset eligibility is fixed above.
        final_partition = partition_delta_artifacts(
            delta_audit_dict, covered_keys=covered, valid_roots=valid_roots | credited, lci_link=lci_link
        )
        delta_audit_dict.update(final_partition)
        delta_audit_dict["additional_candidate_artifacts"] = candidates
        delta_audit_dict["counts"]["additional_candidate_count"] = len(candidates)
        all_verdicts = [*verdicts, *extra_verdicts]

        non_reg = prog_rep["programmatic_pack"].get("non_regression_probe") or {}
        pinned_total = int(non_reg.get("pinned_total", 0))
        pinned_retained = int(non_reg.get("pinned_retained", 0))
        invalid_extra_harm = sum(
            1
            for ev in extra_verdicts
            if ev.extra_classification == "scientific_pollution"
        )
        newly_introduced_harm_count = int(non_reg.get("unauthorized_harm_count", 0)) + invalid_extra_harm

        resolved_state_integrity = _derive_stage_state_integrity(adjudications_raw)

        link_context = _compute_link_context(
            lci_link=lci_link,
            stage_id=stage_id,
            before_dir=before_dir,
            after_dir=after_dir,
            delta_audit=delta_audit_dict,
            prog_pack=prog_rep["programmatic_pack"],
            ref_doc=ref_doc,
            primary_items=primary_items,
            diagnostic_items=diagnostic_items,
            primary_adjs=primary_adjs,
            diagnostic_adjs=diagnostic_adjs,
            primary_verdicts=verdicts,
            maintenance_mode=maintenance_mode,
        )

        telemetry_path = control_dir / "telemetry.json"
        prod_tel = production_telemetry
        if prod_tel is None and checkpoint_id:
            meta = json.loads((artifact_root / "checkpoint_meta.json").read_text())
            prod_tel = {"wall_time_seconds": meta["elapsed_wall_seconds"], "total_tokens": meta["total_tokens"],
                        "cost_usd": meta.get("api_equivalent_usd"), "api_equivalent_usd": meta.get("api_equivalent_usd")}
        if prod_tel is None:
            if telemetry_path.is_file():
                prod_tel = json.loads(telemetry_path.read_text(encoding="utf-8"))
            elif (control_dir / "native_result.json").is_file():
                nr = json.loads((control_dir / "native_result.json").read_text(encoding="utf-8"))
                if isinstance(nr.get("telemetry"), dict):
                    prod_tel = dict(nr["telemetry"])
                    prod_tel.setdefault("cost_usd", prod_tel.get("api_equivalent_usd"))
                else:
                    prod_tel = {}
            else:
                prod_tel = {}
        if lci_link == "maintenance_audit_evolution":
            link_context["additional_verified_defects"] = verified_defect_count
        eval_tel: dict[str, Any] = {}
        for jb in (judge_a, judge_b, judge_c):
            if jb is not None and hasattr(jb, "telemetry_summary"):
                s = jb.telemetry_summary()
                eval_tel["judge_tokens"] = eval_tel.get("judge_tokens", 0) + int(s.get("total_tokens", 0))
                eval_tel["wall_time_seconds"] = eval_tel.get("wall_time_seconds", 0.0) + float(s.get("wall_time_seconds", 0.0))

        qce_scores = score_stage_outcomes(
            specs,
            all_verdicts,
            prod_tel,
            pinned_total=pinned_total,
            pinned_retained=pinned_retained,
            newly_introduced_harm_count=newly_introduced_harm_count,
            pinned_harm_count=len(non_reg.get("regressed_keys", ())),
            pinned_unverified_count=non_reg.get("pinned_unverified_count", 0),
            unverified_protection_rate=non_reg.get("unverified_protection_rate"),
            verified_non_regression_rate=non_reg.get("verified_non_regression_rate"),
            delta_scan_report=delta_audit_dict,
            evaluation_telemetry=eval_tel,
            stage_state_integrity_score=resolved_state_integrity,
            lci_link=lci_link,
            link_context=link_context,
            diagnostic_checkpoint_summary=link_context.get("diagnostic_checkpoints_summary"),
        )
        atomic_write_json(eval_dir / "programmatic_report.json", prog_rep)
        atomic_write_json(eval_dir / "judge_adjudications.json", {
            "adjudications": adjudications_serialized, "additional_assets": extra_reports,
        })
        atomic_write_json(eval_dir / "qce_scores.json", qce_scores)

    # Invalidate an earlier decision even when the most recent check was only structural.
    judged = judge_a is not None and judge_b is not None
    if not checkpoint_id and output_dir is None:
        eligible = judged and bool(manifest.get("split")) and (after_dir / "lci_store.sqlite").is_file()
        proof = {"schema":"lci-bench.stage-proof.v1", "split":manifest.get("split"),
                 "episode_id":manifest["episode_id"], "stage_id": stage_id,
                 "judged":judged, "promotion_evidence":eligible,
                 "state_gate_ok":prog_rep["state_gate_ok"]}
        if eligible:
            proof.update({
                "primary_targets":[t for t,_,_ in primary_items],
                "db_sha256":sha256_file(after_dir / "lci_store.sqlite"),
                "artifacts":{name:sha256_file(eval_dir / name) for name in (
                    "judge_adjudications.json","blinded_judge_input.json","programmatic_report.json")},
            })
        atomic_write_json(eval_dir / "stage_proof.json", proof)

    delta_audit_summary = prog_rep.get("delta_audit") or {}
    created_list = list(delta_audit_summary.get("created_keys") or ())
    modified_list = list(delta_audit_summary.get("modified_keys") or ())
    return {
        "schema": "lci-bench.stage-eval-summary.v2",
        "episode_id": manifest["episode_id"],
        "stage_id": stage_id,
        "checkpoint_id": checkpoint_id,
        "lci_link": lci_link,
        "state_gate_ok": prog_rep["state_gate_ok"],
        "state_gate_issues": prog_rep["state_gate_issues"],
        "delta_created_count": len(created_list),
        "delta_modified_count": len(modified_list),
        "processes_created_count": sum(1 for k in created_list if str(k).startswith("process/")),
        "non_regression_probe": prog_rep["programmatic_pack"].get("non_regression_probe"),
        "judged": judged,
        "link_evaluation": qce_scores.get("link_evaluation") if qce_scores else None,
        "qce_scores": qce_scores,
    }


def run_readiness_doctor(experiments_root: Path | None = None) -> dict[str, Any]:
    """Audit base snapshot, open_corpus_pool, method freeze, Set A/B readiness & boolean API/CLI availability."""
    from lci_bench.paradigm_configs import PARADIGM_SPECS
    from sandbox_store.cow_sandbox import verify_base_integrity
    from .host_routing import discover_all_harnesses

    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    repo_root = exp_dir.parent

    base_dir = exp_dir / "datasets" / "_shared_snapshots" / "d_full_20261130_readonly"
    base_ok = False
    base_err = ""
    if base_dir.is_dir():
        chk = verify_base_integrity(base_dir, raise_on_error=False)
        base_ok = bool(chk.get("ok"))
        if not base_ok:
            base_err = str(chk.get("error") or f"mismatches={len(chk.get('mismatches', []))}")
    else:
        base_err = "missing directory"

    pool_dir = exp_dir / "datasets" / "_shared_snapshots" / "open_corpus_pool"
    pool_manifest_path = pool_dir / "POOL_MANIFEST.json"
    pool_ok = False
    pool_counts: dict[str, Any] = {}
    if pool_dir.is_dir() and pool_manifest_path.is_file() and (pool_dir / "_corpus_fts.sqlite").is_file():
        pm = json.loads(pool_manifest_path.read_text(encoding="utf-8"))
        pool_counts = pm.get("counts") or {}
        pool_ok = int(pool_counts.get("total_mounted_docs", 0)) >= 500

    from .workspace_assets import verify_assets

    try:
        method_ok = bool(verify_assets())
    except (OSError, ValueError):
        method_ok = False

    roster_path = exp_dir / "docs" / "active_benchmark_roster.json"
    roster = json.loads(roster_path.read_text(encoding="utf-8"))

    def _inspect_split(split: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for entry in entries:
            eid = str(entry["episode_id"])
            try:
                ep_dir = discover_episode_dir(split, eid, exp_dir)
                stages = discover_stage_ids(ep_dir)
                has_rollback = (ep_dir / "d0_rollback_spec.json").is_file()
                has_ref = (ep_dir / "private_eval" / "g1_g4_reference.json").is_file()
                stages_valid = bool(stages)
                for sid in stages:
                    _load_stage_inputs(ep_dir, sid)
                if has_ref:
                    _load_episode_reference(ep_dir)
                ready = bool(ep_dir.is_dir() and stages_valid and has_rollback and has_ref)
                out.append(
                    {
                        "episode_id": eid,
                        "stages": len(stages),
                        "expected_stages": int(entry.get("K_i", 1)),
                        "has_d0_rollback": has_rollback,
                        "has_g1_g4_reference": has_ref,
                        "ready": ready,
                    }
                )
            except FileNotFoundError:
                out.append(
                    {
                        "episode_id": eid,
                        "stages": 0,
                        "expected_stages": int(entry.get("K_i", 1)),
                        "has_d0_rollback": False,
                        "has_g1_g4_reference": False,
                        "ready": False,
                    }
                )
        return out

    set_a_status = _inspect_split("set_a", roster["set_a_dev_calibration"]["episodes"])
    set_b_status = _inspect_split("set_b", roster["set_b_main_test"]["episodes"])

    discovered_harnesses = discover_all_harnesses()
    env_flags = {
        "OPENAI_API_KEY_set": bool(os.environ.get("OPENAI_API_KEY")),
        "GEMINI_API_KEY_set": bool(os.environ.get("GEMINI_API_KEY")),
        "DEEPSEEK_API_KEY_set": bool(os.environ.get("DEEPSEEK_API_KEY")),
        "ANTHROPIC_API_KEY_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "codex_cli_on_path": bool(shutil.which("codex")),
        "codex_cli_available": bool(discovered_harnesses.get("codex")),
        "dsh_cli_available": bool(discovered_harnesses.get("dsh")),
        "devin_cli_available": bool(discovered_harnesses.get("devin")),
        "gemini_cli_available": bool(discovered_harnesses.get("gemini")),
        "claude_cli_on_path": bool(discovered_harnesses.get("claude")),
        "set_b_v3_inventory_present": (exp_dir / "datasets" / "inventory" / "SET_B_V3_READINESS_INVENTORY.json").is_file(),
        "root_venv_present": (exp_dir / ".venv" / "bin" / "python").is_file(),
        "seatbelt_exec_available": sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file(),
    }

    set_a_ready = sum(1 for x in set_a_status if x["ready"])
    set_b_ready = sum(1 for x in set_b_status if x["ready"])
    return {
        "schema": "lci-bench.readiness-doctor.v1",
        "base_snapshot": {"ok": base_ok, "error": base_err or None},
        "open_corpus_pool": {"ok": pool_ok, "counts": pool_counts},
        "workspace_assets": {"ok": method_ok, "paradigms_defined": len(PARADIGM_SPECS)},
        "set_a_summary": {
            "ready_episodes": set_a_ready,
            "total_episodes": len(set_a_status),
            "all_ready": set_a_ready == len(set_a_status) and base_ok and pool_ok and method_ok,
            "episodes": set_a_status,
        },
        "set_b_summary": {
            "ready_episodes": set_b_ready,
            "total_episodes": len(set_b_status),
            "all_ready": set_b_ready == len(set_b_status) and base_ok and pool_ok and method_ok,
            "pending_p01_episodes": [x["episode_id"] for x in set_b_status if not x["ready"]],
            "episodes": set_b_status,
        },
        "environment_boolean_checks": env_flags,
    }


__all__ = [
    "discover_episode_dir",
    "discover_stage_ids",
    "evaluate_stage_run",
    "execute_stage_run",
    "parse_target_spec_from_reference",
    "prepare_stage_run",
    "resolve_stage_layout",
    "run_readiness_doctor",
]
