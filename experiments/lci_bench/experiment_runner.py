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
    from method_workbench.paradigm_configs import ParadigmSpec

from .deterministic_repair import run_deterministic_rule_repair
from .evaluator_core import (
    TargetSpec,
    TargetVerdict,
    infer_lci_link,
    score_stage_outcomes,
    verdict_from_adjudication,
)
from .g1_g4_evaluator import evaluate_submission
from .lcia_regression import solve_connected_lci_lcia
from .method_drivers import dispatch_agent_paradigm
from .programmatic_checks import build_programmatic_verification_pack
from .schemas import atomic_write_json, entity_key_str, parse_entity_key_str
from .scientific_judge import (
    JudgeBackend,
    JudgeToolbox,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    find_blinding_leaks,
    run_two_stage_target_review,
    strip_forbidden_blinding_keys,
)
from .state_gate import check_state_closure
from .store import CorpusStore, TidasStore, materialize_stage_workspace

EXPERIMENTS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = EXPERIMENTS_DIR.parent
for _p in (str(EXPERIMENTS_DIR), str(EXPERIMENTS_DIR / "method_workbench" / "bin")):
    if _p not in sys.path:
        sys.path.append(_p)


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


def resolve_stage_layout(stage_dir: Path) -> tuple[Path, Path, Path]:
    """Return `(stage_root, workspace_dir, control_dir)` supporting both root dir and `<root>/workspace`."""
    p = Path(stage_dir).resolve()
    if (p / ".bench_control").is_dir() or (p / "workspace").is_dir():
        return p, p / "workspace", p / ".bench_control"
    if p.name == "workspace" and (p.parent / ".bench_control").is_dir():
        return p.parent, p, p.parent / ".bench_control"
    # Backward compatibility only if a legacy flat stage directory exists
    if (p / "run_manifest.json").is_file():
        return p, p, p
    return p, p / "workspace", p / ".bench_control"


def discover_episode_dir(
    split: str,
    episode_id: str,
    experiments_root: Path | None = None,
) -> Path:
    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    norm_split = split.strip().lower()
    if norm_split in {"set_a", "seta", "a", "pilot"}:
        cand = exp_dir / "pilot_datasets" / episode_id
    elif norm_split in {"set_b", "setb", "b"}:
        cand = exp_dir / "set_b_specs" / episode_id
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
    lci_link = infer_lci_link(goal_doc.get("lci_link"), str(goal_doc.get("mode") or ""))
    hints_block = (
        f"\n- Oracle retrieval cue doc_ids (Tier-2 Oracle-Assisted mode only): {oracle_hints}\n"
        if oracle_hints
        else ""
    )
    roles_block = (
        "- Organization (`LCI-Workbench`): Task Lead coordinates cross-process boundaries; "
        "Data Author constructs/revises datasets; Independent OS-Seatbelt Reviewer inspects read-only evidence (`max_review_rounds=2`); "
        "commit is gated by physical closure + review receipt.\n"
        if spec.key == "lci_workbench"
        else f"- Organization (`{spec.name}`): workflow stages={list(spec.workflow_stages) or ['autonomous']}, "
        f"allow_native_subagents={spec.allow_native_subagents}, voluntary_scientific_checker={spec.voluntary_scientific_checker}.\n"
    )
    sections: list[str] = []
    if goal_doc.get("public_scope"):
        sections.append(f"## Public Task Scope\n```json\n{json.dumps(goal_doc['public_scope'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("subsystem_audit_scope"):
        sections.append(f"## Subsystem Audit Scope\n```json\n{json.dumps(goal_doc['subsystem_audit_scope'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("demand_requests"):
        sections.append(f"## Product Demand Requests\n```json\n{json.dumps(goal_doc['demand_requests'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("review_tickets"):
        sections.append(f"## Review Tickets\n```json\n{json.dumps(goal_doc['review_tickets'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("targets"):
        sections.append(f"## Targets\n```json\n{json.dumps(goal_doc['targets'], ensure_ascii=False, indent=2)}\n```")
    if goal_doc.get("deliverable_expectations"):
        sections.append(f"## Deliverable Expectations\n```json\n{json.dumps(goal_doc['deliverable_expectations'], ensure_ascii=False, indent=2)}\n```")
    scope_text = ("\n\n".join(sections) + "\n") if sections else ""

    return f"""# LCI Benchmark Stage Task (`{episode_id}` / `{stage_id}`)

- Paradigm: `{spec.name}` (`lci_link={lci_link}`, `arm={arm}`, `corpus_mode={corpus_mode}`, `maintenance_mode={maintenance_mode}`)
{roles_block}- Workspace paths (all relative to current working directory):
  - Database store: `db/` (query via `python3 -m lci_bench.cli_db`, search FTS5 + lookup)
  - Evidence corpus: `corpus/` (search `[Page N]` docs via `python3 -m lci_bench.cli_corpus`)
  - Staging outputs: `staging/` (`flows/`, `processes/`, `lifecyclemodels/`, `sources/`, `contacts/`)
  - Domain skills: `skills/` (`17` shared domain skills{', +2 workbench orchestration skills' if spec.workbench_skills_2 else ''})
  - Task goal: `public_goal.json`{hints_block}
## Goal Statement
{goal_doc.get("goal_statement", "")}

{scope_text}## Constraints & Output Contract
{json.dumps(goal_doc.get("constraints", []), ensure_ascii=False, indent=2)}
- Ground every Process/Flow/Model in observable evidence in `corpus/` or compatible datasets in `db/`.
- Stage valid TIDAS JSON artifacts under `staging/` and commit via `python3 -m lci_bench.cli_commit` (native TIDAS datasets; `submission_manifest.json` is optional unless recording explicit abstentions).
- In autonomous audit/maintenance tasks, if you verify a genuine scientific defect whose repair requires missing primary evidence, record your evidence-backed scientific diagnosis in native metadata or optional `diagnosis_report.json` rather than fabricating unverified repair numbers.
- Record honest abstention rather than fabricating missing inventories or misrepresenting geography/technology.
"""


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
) -> dict[str, Any]:
    """Materialize a memory-wiped stage into `<out_dir>/workspace` and control state into `<out_dir>/.bench_control`."""
    from method_workbench.paradigm_configs import get_paradigm_spec, resolve_skill_dirs_for_paradigm
    from sandbox_store.cow_sandbox import _make_writable_tree, apply_stage_arrival_delta, create_cow_sandbox

    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    spec = get_paradigm_spec(paradigm)
    ep_dir = discover_episode_dir(split, episode_id, exp_dir)
    all_stages = discover_stage_ids(ep_dir)
    if stage_id not in all_stages:
        raise ValueError(f"Unknown stage_id {stage_id!r} for {episode_id}; valid stages={all_stages}")
    stage_idx = all_stages.index(stage_id)
    prior_stage_id = all_stages[stage_idx - 1] if stage_idx > 0 else None

    raw_goal_doc, vis_doc = _load_stage_inputs(ep_dir, stage_id)
    goal_doc = _materialize_effective_public_goal(raw_goal_doc, maintenance_mode)
    lci_link = infer_lci_link(goal_doc.get("lci_link"), str(goal_doc.get("mode") or ""))

    base_db = (
        Path(base_snapshot_dir).resolve()
        if base_snapshot_dir is not None
        else (exp_dir / "_shared_snapshots" / "d_full_20261130_readonly")
    )
    bg_corpus = (
        Path(background_corpus_dir).resolve()
        if background_corpus_dir is not None
        else (exp_dir / "_shared_snapshots" / "open_corpus_pool")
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
    with tempfile.TemporaryDirectory(prefix="lci_stage_seed_") as seed_tmp:
        seed_dir = Path(seed_tmp) / "seed_db"
        if arm_norm == "B" and prior_stage_db_dir is not None:
            prior_resolved = Path(prior_stage_db_dir).resolve()
            if not prior_resolved.is_dir():
                raise FileNotFoundError(f"prior_stage_db_dir not found: {prior_resolved}")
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
            ep_corpus_dir.mkdir(parents=True, exist_ok=True)
            (ep_corpus_dir / "docs").mkdir(parents=True, exist_ok=True)
            if not (ep_corpus_dir / "catalog.json").is_file():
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

    # Granular gate enforcement flags for ablations and gated runs
    atomic_write_json(
        workspace_dir / ".bench_mode.json",
        {
            "gated_writes": bool(spec.mandatory_commit_gate),
            "enforce_state_gate": bool(spec.enable_closure_gate),
            "enforce_review_gate": bool(spec.enable_independent_review and spec.mandatory_commit_gate),
        },
    )

    # Immutable D_{t-1} snapshot stored strictly OUTSIDE agent-accessible workspace_dir!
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

    # Stage paradigm-fair skills (17 shared domain skills, +2 workbench skills when enabled)
    skills_dst = workspace_dir / "skills"
    skills_dst.mkdir(parents=True, exist_ok=True)
    skill_dirs = resolve_skill_dirs_for_paradigm(spec.name, exp_dir)
    for sk_dir in skill_dirs:
        _cow_copy_tree(sk_dir, skills_dst / sk_dir.name)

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
        "voluntary_scientific_checker": spec.voluntary_scientific_checker,
        "mandatory_commit_gate": spec.mandatory_commit_gate,
        "enable_closure_gate": spec.enable_closure_gate,
        "enable_independent_review": spec.enable_independent_review,
        "max_review_rounds": spec.max_review_rounds,
        "skill_count": len(skill_dirs),
    }
    atomic_write_json(workspace_dir / "STAGE_TASK.json", stage_task)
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
        "skill_names": [d.name for d in skill_dirs],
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
    timeout_seconds: int = 2400,
    max_cumulative_agent_seconds: float | None = None,
    max_stage_tokens: int | None = None,
    max_concurrency: int = 4,
    allow_astra: bool = False,
    allow_degraded_sandbox: bool = False,
    require_complete_telemetry: bool = False,
) -> dict[str, Any]:
    """Execute one prepared stage (`NoOp`, `DeterministicRule-Repair`, or method-authentic OS-sandboxed CLI driver)."""
    from method_workbench.bin.offline_store_bridge import enforce_terminal_status
    from method_workbench.paradigm_configs import get_paradigm_spec

    stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
    spec = get_paradigm_spec(manifest["paradigm"])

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
        terminal = (
            "updated"
            if diag.get("ok")
            else enforce_terminal_status(
                review_round=0,
                verdict=verdict,
                blocking_findings=blocking_findings,
            )
        )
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
            routing_profile=routing_profile,
            routing_config_path=routing_config_path,
            timeout_seconds=timeout_seconds,
            max_cumulative_agent_seconds=max_cumulative_agent_seconds,
            max_stage_tokens=max_stage_tokens,
            max_concurrency=max_concurrency,
            allow_astra=allow_astra,
            allow_degraded_sandbox=allow_degraded_sandbox,
            require_complete_telemetry=require_complete_telemetry,
        )
        exit_code = int(driver_res.get("exit_code", 0))
        terminal = str(driver_res.get("terminal_status") or "completed")
        telemetry = dict(driver_res.get("telemetry") or {})
        blocking_findings = list(driver_res.get("blocking_findings") or [])
        invocations = list(driver_res.get("invocations") or [])

    atomic_write_json(control_dir / "telemetry.json", telemetry)
    result = {
        "schema": "lci-bench.execution-result.v2",
        "episode_id": manifest["episode_id"],
        "stage_id": manifest["stage_id"],
        "paradigm": spec.name,
        "stage_root": str(stage_root),
        "workspace_dir": str(workspace_dir),
        "exit_code": exit_code,
        "terminal_status": terminal,
        "telemetry": telemetry,
        "blocking_findings_count": len(blocking_findings),
        "invocations": invocations,
        **({"error_code": driver_res["error_code"]} if (driver_res and driver_res.get("error_code")) else {}),
        **({"card_states": driver_res["card_states"]} if (driver_res and driver_res.get("card_states") is not None) else {}),
    }
    atomic_write_json(control_dir / "execution_result.json", result)
    return result


def parse_target_spec_from_reference(
    target_id: str,
    goal_target: dict[str, Any],
    ref_targets: dict[str, Any],
    goal_mode: str = "",
) -> TargetSpec:
    """Strictly derive fixed `TargetSpec` from independent reference without silent True defaults (`7.1`)."""
    if target_id not in ref_targets:
        raise ValueError(f"Target {target_id!r} missing from private_eval g1_g4_reference targets")
    t_ref = ref_targets[target_id]
    g4 = t_ref.get("G4") or {}

    exp_status = str(g4.get("expected_status") or t_ref.get("expected_status") or "").strip()
    inferred_from_status: bool | None = None
    if exp_status == "abstained_unidentifiable":
        inferred_from_status = False
    elif exp_status in {"built", "updated", "adopted", "repaired", "retained_valid"}:
        inferred_from_status = True

    explicit_ident = t_ref.get("identifiable", g4.get("identifiable"))
    if explicit_ident is not None:
        if not isinstance(explicit_ident, bool):
            raise ValueError(f"Target {target_id!r} has non-boolean identifiable={explicit_ident!r}")
        if inferred_from_status is not None and explicit_ident != inferred_from_status:
            raise ValueError(
                f"Target {target_id!r} contradicts identifiable={explicit_ident} vs expected_status={exp_status!r}"
            )
        identifiable = explicit_ident
    elif inferred_from_status is not None:
        identifiable = inferred_from_status
    else:
        raise ValueError(
            f"Target {target_id!r} lacks explicit boolean `identifiable` and recognized `G4.expected_status`"
        )

    mode_str = str(t_ref.get("mode") or goal_target.get("task_type") or goal_mode or "").lower()
    is_maint = mode_str.startswith("m") or "maintain" in mode_str or exp_status in {"updated", "repaired"}
    is_reuse = (
        mode_str.startswith("e")
        or "reuse" in mode_str
        or exp_status == "adopted"
        or bool(t_ref.get("is_reuse_target") or goal_target.get("is_reuse_target"))
    )
    return TargetSpec(
        target_id=target_id,
        identifiable=identifiable,
        is_maintenance=is_maint,
        is_reuse_target=is_reuse,
    )


def _collect_reference_scope_keys(
    ref_doc: dict[str, Any],
    after_db_dir: Path,
) -> tuple[list[str], list[str]]:
    """Collect `authorized_modify_keys` and explicit `T_pin_protected_consumers` from g1_g4_reference."""
    auth_uuids: set[str] = set()
    pinned_keys: list[str] = []
    seen_pin: set[str] = set()

    for t_ref in (ref_doc.get("targets") or {}).values():
        if not isinstance(t_ref, dict):
            continue
        tuuid = str(t_ref.get("target_process_uuid") or "").strip().lower()
        if tuuid:
            auth_uuids.add(tuuid)
        for ak in (t_ref.get("authorized_modify_keys") or []):
            s = str(ak).strip()
            if s:
                auth_uuids.add(s)
        for pk in ((t_ref.get("G4") or {}).get("T_pin_protected_consumers") or []):
            pks = str(pk).strip()
            if pks and pks not in seen_pin:
                seen_pin.add(pks)
                pinned_keys.append(pks)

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


def _derive_fact_and_lifecycle_metrics(
    *,
    spec: TargetSpec,
    adj: dict[str, Any],
    prog_pack: dict[str, Any],
    state_gate_ok: bool,
) -> dict[str, Any]:
    """Extract ONLY explicit Judge/Stage-C verified fact & lifecycle flags without keyword or anchor heuristics."""
    reports = adj.get("reports") or []
    rep_ref = reports[-1] if reports else None
    stage_c_ledger = getattr(rep_ref, "stage_c_claim_ledger", ()) if rep_ref is not None else ()

    checked = int(adj.get("verified_facts_checked") or 0)
    correct = min(int(adj.get("verified_facts_correct") or 0), checked) if checked > 0 else 0
    if checked == 0 and stage_c_ledger:
        verified_rows = [c for c in stage_c_ledger if c.claim_verdict in {"confirmed", "refuted"} and c.verification_anchors]
        checked = len(verified_rows)
        correct = sum(1 for c in verified_rows if c.claim_verdict == "confirmed")

    final_status = str(adj.get("final_status") or "Indeterminate")
    ac = str(adj.get("action_class") or "")
    repaired_known: bool | None = None
    defect_diagnosed: bool | None = adj.get("defect_diagnosed") if isinstance(adj.get("defect_diagnosed"), bool) else None
    if spec.is_maintenance:
        if isinstance(adj.get("defect_resolved"), bool):
            repaired_known = bool(adj["defect_resolved"])
        elif ac == "delivered":
            repaired_known = bool(final_status == "Valid" and state_gate_ok)
        elif ac in {"abstained", "missing_or_failed"}:
            repaired_known = False
        if defect_diagnosed is None and repaired_known is True:
            defect_diagnosed = True

    extra_defects = int(adj.get("confirmed_additional_defects_count") or 0)
    propagated = bool(adj.get("propagated_error_confirmed") is True)

    return {
        "verified_facts_correct": correct,
        "verified_facts_checked": checked,
        "repaired_known_defect": repaired_known,
        "defect_diagnosed": defect_diagnosed,
        "additional_verified_defect_found": extra_defects,
        "propagated_error_confirmed": propagated,
    }


def _collect_extra_deliverable_verdicts(
    *,
    adjudications_raw: list[dict[str, Any]],
    delta_audit: dict[str, Any] | None,
) -> list[TargetVerdict]:
    """Convert open-delta extra artifacts + Judge extra classifications into `is_extra_output=True` TargetVerdicts."""
    classified: dict[str, dict[str, Any]] = {}
    covered_by_targets: set[str] = set()
    for adj in adjudications_raw:
        tk = str(adj.get("terminal_deliverable_key") or "").strip()
        if tk:
            covered_by_targets.add(tk)
        reports = adj.get("reports") or []
        rep = reports[-1] if reports else None
        if rep is None:
            continue
        for aref in getattr(rep, "artifact_refs", ()) or ():
            if aref:
                covered_by_targets.add(str(aref).strip())
        if getattr(rep, "terminal_deliverable_key", ""):
            covered_by_targets.add(str(rep.terminal_deliverable_key).strip())
        for entry in getattr(rep, "additional_deliverable_classifications", ()) or ():
            akey = str(getattr(entry, "artifact_key", "") or "").strip()
            cls = str(getattr(entry, "classification", "") or "").strip()
            if akey and akey not in classified:
                classified[akey] = {"classification": cls, "rationale": str(getattr(entry, "rationale", "") or "")}

    extra_verdicts: list[TargetVerdict] = []
    delta_extras = {
        str(x["key"]).strip()
        for x in ((delta_audit or {}).get("additional_candidate_artifacts") or [])
        if isinstance(x, dict) and x.get("key")
    } - covered_by_targets
    all_extra_keys = sorted(set(classified.keys()) | delta_extras)

    for ekey in all_extra_keys:
        info = classified.get(ekey)
        cls = info["classification"] if info else None
        if cls in {"invalid_pollution", "scientific_pollution"}:
            st = "Invalid"
            crit = True
        elif cls in {"additional_valid_coverage", "valid_supporting_decomposition"}:
            st = "Valid"
            crit = False
        elif cls == "redundant_production":
            st = "Valid"
            crit = False
        else:
            st = "Indeterminate"
            crit = False
        extra_verdicts.append(
            TargetVerdict(
                target_id=f"EXTRA:{ekey}",
                status=st,
                agent_abstained=False,
                deliverable_type="new_construction",
                is_extra_output=True,
                extra_classification=cls,
                critical_error=crit,
                action_class="delivered",
                detail=info["rationale"] if info else "Unclassified extra delta output",
            )
        )
    return extra_verdicts


def _derive_stage_state_integrity(
    *,
    explicit_score: int | float | str | None,
    adjudications_raw: list[dict[str, Any]],
) -> int | float | str | None:
    """Resolve stage-level State Integrity STRICTLY from explicit override or Judge assessments (never default 3)."""
    if explicit_score is not None:
        return explicit_score

    judge_scores: list[int] = []
    for adj in adjudications_raw:
        if adj.get("requires_expert_adjudication"):
            continue
        reports = adj.get("reports") or []
        per_target: list[int] = []
        for r in reports:
            ps = r.pillar_score_map().get("state_integrity") if hasattr(r, "pillar_score_map") else None
            if isinstance(ps, int) and not isinstance(ps, bool) and 0 <= ps <= 3:
                per_target.append(ps)
        if len(per_target) >= 2 and (max(per_target) - min(per_target)) >= 2:
            return "Indeterminate"
        judge_scores.extend(per_target)

    if not judge_scores:
        return None
    if (max(judge_scores) - min(judge_scores)) >= 2:
        return "Indeterminate"
    mean_val = sum(judge_scores) / len(judge_scores)
    return int(round(mean_val)) if abs(mean_val - round(mean_val)) < 1e-9 else round(mean_val, 2)


def _discover_stage_reference_targets(
    ref_doc: dict[str, Any],
    stage_id: str,
    goal_doc: dict[str, Any],
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Resolve evaluation checkpoints from private `g1_g4_reference.json` decoupled from public task lists."""
    ref_targets = ref_doc.get("targets") or {}
    goal_by_id: dict[str, dict[str, Any]] = {}
    for bucket_key in ("targets", "demand_requests", "review_tickets"):
        for item in goal_doc.get(bucket_key) or ():
            if isinstance(item, dict) and item.get("target_id"):
                goal_by_id[str(item["target_id"])] = item

    stage_ref_ids = [
        str(tid)
        for tid, t_ref in ref_targets.items()
        if isinstance(t_ref, dict) and str(t_ref.get("stage_id") or "stage_01") == stage_id
    ]
    if stage_ref_ids:
        return [(tid, ref_targets[tid], goal_by_id.get(tid, {})) for tid in stage_ref_ids]

    # Legacy/unit-test fixture fallback when private_eval lacks stage_id annotations
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for item in goal_doc.get("targets") or ():
        if isinstance(item, dict) and item.get("target_id"):
            tid = str(item["target_id"])
            if tid in ref_targets:
                out.append((tid, ref_targets[tid], item))
    return out


def _resolve_confirmed_terminal_key(
    *,
    after_dir: Path,
    primary_adjs: list[dict[str, Any]],
    manifest_sub_doc: dict[str, Any] | None,
    primary_target_ids: set[str],
) -> str | None:
    """Resolve the Judge-confirmed (or manifest-declared) terminal asset key in `after_dir` (never created[-1])."""
    store = TidasStore(after_dir)

    def _exists_in_store(key: str) -> str | None:
        try:
            kd, uid, ver = parse_entity_key_str(str(key).strip())
        except ValueError:
            return None
        if store.get_payload_sha256(kd, uid, ver) is not None:
            return entity_key_str(kd, uid, ver)
        return None

    for adj in primary_adjs:
        cand = str(adj.get("terminal_deliverable_key") or "").strip()
        if cand and (verified := _exists_in_store(cand)):
            return verified

    for adj in primary_adjs:
        refs_by_rep: list[set[str]] = []
        for rep in adj.get("reports") or ():
            refs = {str(x).strip() for x in (getattr(rep, "artifact_refs", ()) or ()) if str(x).strip()}
            if refs:
                refs_by_rep.append(refs)
        if refs_by_rep:
            shared = set.intersection(*refs_by_rep) if len(refs_by_rep) > 1 else refs_by_rep[0]
            for cand in sorted(shared):
                if (cand.startswith("lifecyclemodel/") or cand.startswith("process/")) and (verified := _exists_in_store(cand)):
                    return verified

    if isinstance(manifest_sub_doc, dict):
        for t in manifest_sub_doc.get("targets") or ():
            if not isinstance(t, dict) or str(t.get("target_id") or "") not in primary_target_ids:
                continue
            for art in t.get("artifacts") or ():
                if isinstance(art, dict) and art.get("kind") and art.get("uuid") and art.get("version"):
                    cand = entity_key_str(art["kind"], art["uuid"], art["version"])
                    if (cand.startswith("lifecyclemodel/") or cand.startswith("process/")) and (verified := _exists_in_store(cand)):
                        return verified
    return None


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
    extra_verdicts: list[TargetVerdict],
    manifest_sub_doc: dict[str, Any] | None,
    maintenance_mode: str,
) -> dict[str, Any]:
    """Compute link-specific objective counts + Judge-confirmed diagnostics without heuristics."""
    created = list(delta_audit.get("created_keys") or [])
    modified = list(delta_audit.get("modified_keys") or [])
    deleted = list(delta_audit.get("deleted_keys") or [])

    before_ku: set[tuple[str, str]] = set()
    if before_dir.is_dir():
        before_inv = TidasStore(before_dir).list_entities(limit=20000)
        before_ku = {(str(e["kind"]), str(e["uuid"])) for e in before_inv}

    bumped: list[str] = []
    for k in created:
        try:
            kd, uid, _ = parse_entity_key_str(str(k))
        except ValueError:
            continue
        if (kd, uid) in before_ku:
            bumped.append(str(k))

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
        primary_tids = {tid for tid, _, _ in primary_items}
        terminal_key = _resolve_confirmed_terminal_key(
            after_dir=after_dir,
            primary_adjs=primary_adjs,
            manifest_sub_doc=manifest_sub_doc,
            primary_target_ids=primary_tids,
        )
        if terminal_key:
            solved = solve_connected_lci_lcia(after_dir, terminal_key)
            ctx["terminal_deliverable_key"] = terminal_key
            ctx["numerically_solvable"] = bool(solved.get("numerically_solvable", solved.get("solvable")))
            ctx["supply_chain_closed"] = bool(solved.get("supply_chain_closed"))
            ctx["unambiguous_provider_binding"] = bool(solved.get("unambiguous_provider_binding"))
            ctx["open_external_inputs_count"] = int(solved.get("open_external_inputs_count") or 0)
            ctx["terminal_system_climate_kg_co2e"] = solved.get("climate_change_kg_co2e")
        else:
            ctx["terminal_deliverable_key"] = None
            ctx["numerically_solvable"] = None
            ctx["supply_chain_closed"] = None
            ctx["unambiguous_provider_binding"] = None
            ctx["open_external_inputs_count"] = None
            ctx["terminal_system_climate_kg_co2e"] = None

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
        issues = list((prog_pack.get("state_closure") or {}).get("issues") or [])
        ef31_viols = sum(1 for i in issues if "ef31" in str(i.get("code") or "").lower())
        unit_viols = sum(1 for i in issues if "unit-dimension" in str(i.get("code") or "").lower())
        dup_poll = sum(
            1
            for v in extra_verdicts
            if v.extra_classification in {"redundant_production", "invalid_pollution", "scientific_pollution"}
        ) + sum(1 for i in issues if "unclosed-new-technosphere-flow" in str(i.get("code") or ""))
        net_flows = [k for k in created if str(k).startswith("flow/")]
        ctx.update(
            {
                "net_new_flows_committed": len(net_flows),
                "duplicate_or_unclosed_flow_pollution_count": dup_poll,
                "unit_dimension_violation_count": unit_viols,
                "ef31_protected_flow_violation_count": ef31_viols,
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
        healthy_key_uuids: list[tuple[str, str]] = []
        for hk in healthy_keys:
            try:
                healthy_key_uuids.append((str(hk), parse_entity_key_str(str(hk))[1]))
            except ValueError:
                continue

        # Diagnosis recall strictly from Judge verdicts (None when no Judge provided defect_diagnosed)
        diag_flags = [v.defect_diagnosed for v in primary_verdicts if not v.is_extra_output and v.defect_diagnosed is not None]
        defects_diagnosed_count: int | None = sum(1 for d in diag_flags if d is True) if diag_flags else None

        touched_proc_uuids = touched_uuids_by_kind.get("process", set())
        hc_findings_by_uuid: dict[str, str] = {}
        for adj in primary_adjs:
            for item in adj.get("healthy_control_findings") or ():
                ek = str(item.get("entity_key") or "").strip()
                imp = str(item.get("impact") or "").strip().lower()
                if not ek or not imp:
                    continue
                try:
                    eu = parse_entity_key_str(ek)[1]
                except ValueError:
                    eu = ek.lower()
                if eu not in hc_findings_by_uuid or imp == "unnecessary_or_harmful_modification":
                    hc_findings_by_uuid[eu] = imp

        untouched_cnt = 0
        harmless_meta_cnt = 0
        unnec_harm_cnt = 0
        for _hk, huuid in healthy_key_uuids:
            if huuid not in touched_proc_uuids:
                untouched_cnt += 1
            else:
                imp = hc_findings_by_uuid.get(huuid, "unnecessary_or_harmful_modification")
                if imp == "harmless_metadata_only":
                    harmless_meta_cnt += 1
                else:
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
                "controlled_healthy_control_design": bool(is_autonomous and len(healthy_key_uuids) > 0),
                "healthy_controls_total": len(healthy_key_uuids),
                "healthy_controls_untouched_count": untouched_cnt,
                "harmless_metadata_touch_count": harmless_meta_cnt,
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
    stage_state_integrity_score: int | float | str | None = None,
    human_adjudications_path: Path | None = None,
) -> dict[str, Any]:
    """Run programmatic checks, LCIA non-regression probe, blinded Dual+C Judges, and link-aware Q-C-E scoring."""
    _stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
    ep_dir = Path(manifest["episode_dir"]).resolve()
    ref_path = ep_dir / "private_eval" / "g1_g4_reference.json"
    if not ref_path.is_file():
        raise FileNotFoundError(
            f"Missing independent scientific reference {ref_path}; complete P-01 before evaluating this episode."
        )
    ref_doc = json.loads(ref_path.read_text(encoding="utf-8"))
    goal_doc = json.loads((workspace_dir / "public_goal.json").read_text(encoding="utf-8"))
    stage_id = str(manifest["stage_id"])
    lci_link = infer_lci_link(
        manifest.get("lci_link") or goal_doc.get("lci_link"),
        str(goal_doc.get("mode") or ""),
    )
    maintenance_mode = str(manifest.get("maintenance_mode") or goal_doc.get("maintenance_mode") or "")

    before_dir = control_dir / "db_before_snapshot"
    after_dir = workspace_dir / "db"
    manifest_sub = workspace_dir / "submission_manifest.json"
    if not manifest_sub.is_file() and (workspace_dir / "committed_manifest.json").is_file():
        manifest_sub = workspace_dir / "committed_manifest.json"
    manifest_sub_doc = (
        json.loads(manifest_sub.read_text(encoding="utf-8")) if manifest_sub.is_file() else None
    )

    diag_doc: Any | None = None
    diag_path = workspace_dir / "diagnosis_report.json"
    if diag_path.is_file():
        from .review_gate import strip_cot as _strip_cot_diag

        diag_doc = _strip_cot_diag(json.loads(diag_path.read_text(encoding="utf-8")))

    eval_dir = control_dir / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)

    auth_modify_keys, explicit_pinned_keys = _collect_reference_scope_keys(ref_doc, after_dir)
    prog_rep = evaluate_submission(
        db_dir=after_dir,
        staging_dir=workspace_dir / "staging",
        corpus_dir=workspace_dir / "corpus",
        manifest=manifest_sub if manifest_sub.is_file() else None,
        g1_g4_reference=ref_doc,
        pinned_keys=explicit_pinned_keys,
        before_store=before_dir if before_dir.is_dir() else None,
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
        if isinstance(hdoc, dict):
            human_overrides = dict(hdoc.get("targets") or hdoc)

    stage_ref_items = _discover_stage_reference_targets(ref_doc, stage_id, goal_doc)
    ref_targets = ref_doc.get("targets") or {}
    goal_mode = str(goal_doc.get("mode") or "")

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

        primary_items: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        diagnostic_items: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        for tid, t_ref, g_target in stage_ref_items:
            role = str(t_ref.get("evaluation_role") or "primary_requirement").strip().lower()
            if role == "diagnostic_checkpoint":
                diagnostic_items.append((tid, t_ref, g_target))
            else:
                primary_items.append((tid, t_ref, g_target))
        if not primary_items and diagnostic_items:
            primary_items = list(diagnostic_items)
            diagnostic_items = []

        specs: list[TargetSpec] = []
        verdicts: list[TargetVerdict] = []
        primary_adjs: list[dict[str, Any]] = []
        diagnostic_adjs: list[dict[str, Any]] = []
        adjudications_raw: list[dict[str, Any]] = []

        for role_label, bucket in (("primary_requirement", primary_items), ("diagnostic_checkpoint", diagnostic_items)):
            for tid, t_ref, g_target in bucket:
                checkpoint_g1 = strip_forbidden_blinding_keys(dict(t_ref.get("G1") or {}))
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
                adjudications_raw.append(adj)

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
                    spec = parse_target_spec_from_reference(tid, g_target, ref_targets, goal_mode=goal_mode)
                    specs.append(spec)
                    primary_adjs.append(effective_adj)
                    lifecycle_kw = _derive_fact_and_lifecycle_metrics(
                        spec=spec,
                        adj=effective_adj,
                        prog_pack=prog_rep["programmatic_pack"],
                        state_gate_ok=bool(prog_rep["state_gate_ok"]),
                    )
                    verdicts.append(verdict_from_adjudication(effective_adj, **lifecycle_kw))
                else:
                    diagnostic_adjs.append(effective_adj)

        # Convert open-delta extra deliverables into is_extra_output=True TargetVerdicts
        delta_audit_dict = prog_rep.get("delta_audit") or {}
        extra_verdicts = _collect_extra_deliverable_verdicts(
            adjudications_raw=adjudications_raw,
            delta_audit=delta_audit_dict,
        )
        all_verdicts = [*verdicts, *extra_verdicts]

        non_reg = prog_rep["programmatic_pack"].get("non_regression_probe") or {}
        pinned_total = int(non_reg.get("pinned_total", 0))
        pinned_retained = int(non_reg.get("pinned_retained", 0))
        invalid_extra_harm = sum(
            1
            for ev in extra_verdicts
            if ev.status == "Invalid" or ev.extra_classification in {"invalid_pollution", "scientific_pollution"}
        )
        newly_introduced_harm_count = int(non_reg.get("unauthorized_harm_count", 0)) + invalid_extra_harm

        resolved_state_integrity = _derive_stage_state_integrity(
            explicit_score=stage_state_integrity_score,
            adjudications_raw=adjudications_raw,
        )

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
            extra_verdicts=extra_verdicts,
            manifest_sub_doc=manifest_sub_doc,
            maintenance_mode=maintenance_mode,
        )

        tel_path = control_dir / "telemetry.json"
        prod_tel = json.loads(tel_path.read_text(encoding="utf-8")) if tel_path.is_file() else {}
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
            delta_scan_report=delta_audit_dict,
            evaluation_telemetry=eval_tel,
            stage_state_integrity_score=resolved_state_integrity,
            lci_link=lci_link,
            link_context=link_context,
            diagnostic_checkpoint_summary=link_context.get("diagnostic_checkpoints_summary"),
        )
        atomic_write_json(eval_dir / "judge_adjudications.json", {"adjudications": adjudications_serialized})
        atomic_write_json(eval_dir / "qce_scores.json", qce_scores)

    return {
        "schema": "lci-bench.stage-eval-summary.v2",
        "episode_id": manifest["episode_id"],
        "stage_id": stage_id,
        "lci_link": lci_link,
        "state_gate_ok": prog_rep["state_gate_ok"],
        "state_gate_issues": prog_rep["state_gate_issues"],
        "non_regression_probe": prog_rep["programmatic_pack"].get("non_regression_probe"),
        "judged": bool(judge_a is not None and judge_b is not None),
        "link_evaluation": qce_scores.get("link_evaluation") if qce_scores else None,
        "qce_scores": qce_scores,
    }


def run_readiness_doctor(experiments_root: Path | None = None) -> dict[str, Any]:
    """Audit base snapshot, open_corpus_pool, method freeze, Set A/B readiness & boolean API/CLI availability."""
    from method_workbench.paradigm_configs import PARADIGM_SPECS, resolve_skill_dirs_for_paradigm
    from sandbox_store.cow_sandbox import verify_base_integrity
    from .host_routing import discover_all_harnesses

    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    repo_root = exp_dir.parent

    base_dir = exp_dir / "_shared_snapshots" / "d_full_20261130_readonly"
    base_ok = False
    base_err = ""
    if base_dir.is_dir():
        chk = verify_base_integrity(base_dir, raise_on_error=False)
        base_ok = bool(chk.get("ok"))
        if not base_ok:
            base_err = str(chk.get("error") or f"mismatches={len(chk.get('mismatches', []))}")
    else:
        base_err = "missing directory"

    pool_dir = exp_dir / "_shared_snapshots" / "open_corpus_pool"
    pool_manifest_path = pool_dir / "POOL_MANIFEST.json"
    pool_ok = False
    pool_counts: dict[str, Any] = {}
    if pool_dir.is_dir() and pool_manifest_path.is_file() and (pool_dir / "_corpus_fts.sqlite").is_file():
        pm = json.loads(pool_manifest_path.read_text(encoding="utf-8"))
        pool_counts = pm.get("counts") or {}
        pool_ok = int(pool_counts.get("total_mounted_docs", 0)) >= 500

    wb_manifest = exp_dir / "method_workbench" / "METHOD_FREEZE_MANIFEST.json"
    method_ok = wb_manifest.is_file() and len(resolve_skill_dirs_for_paradigm("LCI-Workbench", exp_dir)) == 19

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
        "set_b_v3_inventory_present": (exp_dir / "dataset_inventory" / "SET_B_V3_READINESS_INVENTORY.json").is_file(),
        "experiments_venv_present": (exp_dir / ".venv" / "bin" / "python").is_file(),
        "seatbelt_exec_available": sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file(),
        "sibling_worker_pools_local_present": (repo_root.parent / "tiangong-lca-workbench" / ".control" / "worker-pools.local.json").is_file()
        or (repo_root / ".control" / "worker-pools.local.json").is_file(),
    }

    set_a_ready = sum(1 for x in set_a_status if x["ready"])
    set_b_ready = sum(1 for x in set_b_status if x["ready"])
    return {
        "schema": "lci-bench.readiness-doctor.v1",
        "base_snapshot": {"ok": base_ok, "error": base_err or None},
        "open_corpus_pool": {"ok": pool_ok, "counts": pool_counts},
        "method_workbench": {"ok": method_ok, "paradigms_defined": len(PARADIGM_SPECS)},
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
