"""Unified offline experiment runner & readiness doctor (Set A/B stage materialization, execution, and blinded evaluation)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from method_workbench.paradigm_configs import ParadigmSpec

from .evaluator_core import score_stage_outcomes, verdict_from_adjudication
from .g1_g4_evaluator import evaluate_submission
from .judge_backends import ToolCallingLLMJudgeBackend
from .programmatic_checks import build_programmatic_verification_pack
from .schemas import atomic_write_json
from .scientific_judge import (
    JudgeBackend,
    JudgeToolbox,
    adjudicate_dual_judges,
    build_blinded_judge_input,
    find_blinding_leaks,
    run_two_stage_target_review,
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
    hints_block = (
        f"\n- Oracle retrieval cue doc_ids (Tier-2 Oracle-Assisted mode only): {oracle_hints}\n"
        if oracle_hints
        else ""
    )
    roles_block = (
        "- Organization (`LCI-Workbench`): Task Lead coordinates cross-process boundaries; "
        "Data Author constructs/revises datasets; Independent Reviewer inspects read-only evidence (`max_review_rounds=2`); "
        "commit is gated by physical closure + review receipt.\n"
        if spec.key == "lci_workbench"
        else f"- Organization (`{spec.name}`): workflow stages={list(spec.workflow_stages) or ['autonomous']}, "
        f"allow_native_subagents={spec.allow_native_subagents}, voluntary_scientific_checker={spec.voluntary_scientific_checker}.\n"
    )
    return f"""# LCI Benchmark Stage Task (`{episode_id}` / `{stage_id}`)

- Paradigm: `{spec.name}` (`arm={arm}`, `corpus_mode={corpus_mode}`, `maintenance_mode={maintenance_mode}`)
{roles_block}- Workspace paths (all relative to current working directory):
  - Database store: `db/` (query via `python3 -m lci_bench.cli_db`, search FTS5 + lookup)
  - Evidence corpus: `corpus/` (search `[Page N]` docs via `python3 -m lci_bench.cli_corpus`)
  - Staging outputs: `staging/` (`flows/`, `processes/`, `lifecyclemodels/`, `sources/`, `contacts/`)
  - Domain skills: `skills/` (`17` shared domain skills{', +2 workbench orchestration skills' if spec.workbench_skills_2 else ''})
  - Task goal: `public_goal.json`{hints_block}
## Goal Statement
{goal_doc.get("goal_statement", "")}

## Targets
{json.dumps(goal_doc.get("targets", []), ensure_ascii=False, indent=2)}

## Constraints & Output Contract
{json.dumps(goal_doc.get("constraints", []), ensure_ascii=False, indent=2)}
- Ground every Process/Flow/Model in observable evidence in `corpus/` or compatible datasets in `db/`.
- Stage valid TIDAS JSON artifacts under `staging/` and commit via `python3 -m lci_bench.cli_commit` (native TIDAS datasets; `submission_manifest.json` is optional unless recording explicit abstentions).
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
    """Materialize a clean, memory-wiped stage workspace for an agent paradigm and episode stage."""
    from method_workbench.paradigm_configs import get_paradigm_spec, resolve_skill_dirs_for_paradigm
    from sandbox_store.cow_sandbox import create_cow_sandbox

    exp_dir = Path(experiments_root).resolve() if experiments_root else EXPERIMENTS_DIR
    spec = get_paradigm_spec(paradigm)
    ep_dir = discover_episode_dir(split, episode_id, exp_dir)
    goal_doc, vis_doc = _load_stage_inputs(ep_dir, stage_id)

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
    rollback_spec_path = ep_dir / "d0_rollback_spec.json"
    rollback_spec = (
        json.loads(rollback_spec_path.read_text(encoding="utf-8"))
        if rollback_spec_path.is_file()
        else None
    )

    arm_norm = arm.strip().upper()
    if arm_norm not in {"A", "B", "C"}:
        raise ValueError(f"Unsupported reuse arm {arm!r}; expected 'A', 'B', or 'C'.")

    with tempfile.TemporaryDirectory(prefix="lci_stage_seed_") as seed_tmp:
        seed_dir = Path(seed_tmp) / "seed_db"
        if arm_norm == "B" and prior_stage_db_dir is not None:
            source_db_for_stage = Path(prior_stage_db_dir).resolve()
            if not source_db_for_stage.is_dir():
                raise FileNotFoundError(f"prior_stage_db_dir not found: {source_db_for_stage}")
            inherited_state = f"arm_b_prior_stage:{source_db_for_stage.name}"
        elif arm_norm == "C" and reference_arm_c_db_dir is not None:
            source_db_for_stage = Path(reference_arm_c_db_dir).resolve()
            if not source_db_for_stage.is_dir():
                raise FileNotFoundError(f"reference_arm_c_db_dir not found: {source_db_for_stage}")
            inherited_state = f"arm_c_verified_reference:{source_db_for_stage.name}"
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
            out_path,
            source_db_dir=source_db_for_stage,
            source_corpus_dir=ep_corpus_dir,
            visible_corpus_config=vis_doc,
            background_corpus_dir=bg_corpus,
            goal_payload=goal_doc,
            gated_writes=spec.mandatory_commit_gate,
        )

    # Immutable D_{t-1} snapshot for delta scanner and before/after auditing
    db_before_dir = out_path / "db_before_snapshot"
    _cow_copy_tree(out_path / "db", db_before_dir)

    # Copy pre_revision_candidates if this is a maintenance episode (withhold audit opinions in autonomous_diagnosis!)
    pre_rev_src = ep_dir / "pre_revision_candidates"
    withheld_audit = maintenance_mode.strip().lower() == "autonomous_diagnosis"
    if pre_rev_src.is_dir():
        pre_rev_dst = out_path / "pre_revision_candidates"
        pre_rev_dst.mkdir(parents=True, exist_ok=True)
        for fp in sorted(pre_rev_src.iterdir()):
            if not fp.is_file():
                continue
            if withheld_audit and fp.name == "review_audit_records.json":
                continue
            shutil.copy2(fp, pre_rev_dst / fp.name)

    # Stage paradigm-fair skills (17 shared skills for all agent systems, +2 workbench skills when enabled)
    skills_dst = out_path / "skills"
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
        "max_review_rounds": spec.max_review_rounds,
        "skill_count": len(skill_dirs),
    }
    atomic_write_json(out_path / "STAGE_TASK.json", stage_task)
    (out_path / "STAGE_PROMPT.md").write_text(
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

    mount_manifest = json.loads((out_path / "corpus" / "mount_manifest.json").read_text(encoding="utf-8"))
    manifest = {
        "schema": "lci-bench.stage-run-manifest.v1",
        "split": split,
        "episode_id": episode_id,
        "episode_dir": str(ep_dir),
        "stage_id": stage_id,
        "out_dir": str(out_path),
        "arm": arm_norm,
        "inherited_state": inherited_state,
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
    atomic_write_json(out_path / "run_manifest.json", manifest)
    return manifest


def execute_stage_run(
    *,
    stage_dir: Path,
    host_cmd: str | None = None,
    timeout_seconds: int = 2400,
) -> dict[str, Any]:
    """Execute one prepared stage directory (NoOp, DeterministicRule-Repair, or external host command)."""
    from method_workbench.bin.offline_store_bridge import enforce_terminal_status
    from method_workbench.paradigm_configs import get_paradigm_spec

    stage_path = Path(stage_dir).resolve()
    manifest = json.loads((stage_path / "run_manifest.json").read_text(encoding="utf-8"))
    spec = get_paradigm_spec(manifest["paradigm"])

    t0 = time.monotonic()
    exit_code = 0
    infra_failed = False
    budget_exhausted = False
    verdict = "pass"
    blocking_findings: list[dict[str, Any]] = []
    review_round = 0

    if spec.key == "maintenance_noop":
        # NoOp maintenance baseline intentionally leaves DB untouched
        telemetry = {"wall_time_seconds": round(time.monotonic() - t0, 4), "total_tokens": 0, "cost_usd": 0.0}
        terminal = "noop"
    elif spec.key == "maintenance_deterministic_rule":
        # Copy pre-revision candidates into staging and run deterministic closure/hygiene check without LLM
        pre_dir = stage_path / "pre_revision_candidates"
        if pre_dir.is_dir():
            proc_stage = stage_path / "staging" / "processes"
            proc_stage.mkdir(parents=True, exist_ok=True)
            for cand in sorted(pre_dir.glob("*.json")):
                if cand.name == "review_audit_records.json":
                    continue
                payload = json.loads(cand.read_text(encoding="utf-8"))
                if "processDataSet" in payload:
                    atomic_write_json(proc_stage / cand.name, payload)
        closure = check_state_closure(
            stage_path / "db",
            stage_path / "staging",
            stage_path / "corpus",
            require_manifest=False,
        )
        atomic_write_json(stage_path / "deterministic_diagnostics.json", closure)
        blocking_findings = list(closure.get("issues", []))
        verdict = "pass" if not blocking_findings else "needs_revision"
        terminal = enforce_terminal_status(
            review_round=0,
            verdict=verdict,
            blocking_findings=blocking_findings,
        )
        telemetry = {"wall_time_seconds": round(time.monotonic() - t0, 4), "total_tokens": 0, "cost_usd": 0.0}
    else:
        if not host_cmd:
            raise ValueError(f"Agent paradigm {spec.name!r} requires --host-cmd to execute live runs.")
        formatted_cmd = host_cmd.format(
            stage_dir=str(stage_path),
            paradigm=spec.name,
            prompt_file=str(stage_path / "STAGE_PROMPT.md"),
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = f"{EXPERIMENTS_DIR}:{env.get('PYTHONPATH', '')}".rstrip(":")
        try:
            proc = subprocess.run(
                formatted_cmd,
                shell=True,
                cwd=str(stage_path),
                env=env,
                timeout=timeout_seconds,
                capture_output=True,
                text=True,
                check=False,
            )
            exit_code = proc.returncode
            (stage_path / "host_stdout.log").write_text(proc.stdout or "", encoding="utf-8")
            (stage_path / "host_stderr.log").write_text(proc.stderr or "", encoding="utf-8")
            if exit_code != 0:
                infra_failed = True
        except subprocess.TimeoutExpired:
            exit_code = 124
            budget_exhausted = True

        tel_path = stage_path / "telemetry.json"
        host_tel = json.loads(tel_path.read_text(encoding="utf-8")) if tel_path.is_file() else {}
        telemetry = {
            "wall_time_seconds": float(host_tel.get("wall_time_seconds") or round(time.monotonic() - t0, 4)),
            "total_tokens": int(host_tel.get("total_tokens") or 0),
            "cost_usd": host_tel.get("cost_usd"),
        }
        review_round = int(host_tel.get("review_round") or 0)
        verdict = str(host_tel.get("verdict") or ("infra_failed" if infra_failed else "pass"))
        blocking_findings = list(host_tel.get("blocking_findings") or [])
        terminal = enforce_terminal_status(
            review_round=review_round,
            verdict=verdict,
            blocking_findings=blocking_findings,
            requested_status=host_tel.get("requested_status"),
            budget_exhausted=budget_exhausted or bool(host_tel.get("budget_exhausted", False)),
            infra_failed=infra_failed or bool(host_tel.get("infra_failed", False)),
        )

    atomic_write_json(stage_path / "telemetry.json", telemetry)
    result = {
        "schema": "lci-bench.execution-result.v1",
        "episode_id": manifest["episode_id"],
        "stage_id": manifest["stage_id"],
        "paradigm": spec.name,
        "exit_code": exit_code,
        "terminal_status": terminal,
        "telemetry": telemetry,
        "blocking_findings_count": len(blocking_findings),
    }
    atomic_write_json(stage_path / "execution_result.json", result)
    return result


def evaluate_stage_run(
    *,
    stage_dir: Path,
    judge_a: JudgeBackend | None = None,
    judge_b: JudgeBackend | None = None,
    judge_c: JudgeBackend | None = None,
    stage_state_integrity_score: int | float | str | None = None,
) -> dict[str, Any]:
    """Run programmatic checks, method-blinded input assembly, optional Dual+C Judges, and Q-C-E scoring."""
    stage_path = Path(stage_dir).resolve()
    manifest = json.loads((stage_path / "run_manifest.json").read_text(encoding="utf-8"))
    ep_dir = Path(manifest["episode_dir"]).resolve()
    ref_path = ep_dir / "private_eval" / "g1_g4_reference.json"
    if not ref_path.is_file():
        raise FileNotFoundError(
            f"Missing independent scientific reference {ref_path}; complete P-01 before evaluating this episode."
        )
    ref_doc = json.loads(ref_path.read_text(encoding="utf-8"))
    goal_doc = json.loads((stage_path / "public_goal.json").read_text(encoding="utf-8"))
    before_dir = stage_path / "db_before_snapshot"
    after_dir = stage_path / "db"
    manifest_sub = stage_path / "submission_manifest.json"

    eval_dir = stage_path / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)

    prog_rep = evaluate_submission(
        db_dir=after_dir,
        staging_dir=stage_path / "staging",
        corpus_dir=stage_path / "corpus",
        manifest=manifest_sub if manifest_sub.is_file() else None,
        g1_g4_reference=ref_doc,
        before_store=before_dir if before_dir.is_dir() else None,
        after_store=after_dir,
    )
    atomic_write_json(eval_dir / "programmatic_report.json", prog_rep)

    blinded = build_blinded_judge_input(
        episode_id=manifest["episode_id"],
        stage_id=manifest["stage_id"],
        public_goal=goal_doc,
        programmatic_pack=prog_rep["programmatic_pack"],
        delta_scan=prog_rep.get("delta_audit"),
        submission_manifest=(
            json.loads(manifest_sub.read_text(encoding="utf-8")) if manifest_sub.is_file() else None
        ),
    )
    leaks = find_blinding_leaks(blinded)
    if leaks:
        raise AssertionError(f"Blinding sanitation failed: {leaks}")
    atomic_write_json(eval_dir / "blinded_judge_input.json", blinded)

    adjudications: list[dict[str, Any]] = []
    qce_scores: dict[str, Any] | None = None
    if judge_a is not None and judge_b is not None:
        toolbox = JudgeToolbox(
            db_before_dir=before_dir if before_dir.is_dir() else after_dir,
            db_after_dir=after_dir,
            corpus_dir=stage_path / "corpus",
            programmatic_pack=prog_rep["programmatic_pack"],
            delta_scan=prog_rep.get("delta_audit"),
        )
        targets = goal_doc.get("targets") or []
        from .evaluator_core import TargetSpec  # local import keeps clean top-level cycle-free

        specs: list[TargetSpec] = []
        verdicts = []
        for t in targets:
            tid = str(t["target_id"])
            t_ref = (ref_doc.get("targets") or {}).get(tid, {})
            g4 = t_ref.get("G4") or {}
            identifiable = bool(g4.get("identifiable", t_ref.get("identifiable", True)))
            is_maint = str(t.get("task_type") or goal_doc.get("mode") or "").lower().startswith("m") or "maintain" in str(t.get("task_type") or "")
            specs.append(TargetSpec(target_id=tid, identifiable=identifiable, is_maintenance=is_maint))

            rep_a = run_two_stage_target_review(
                target_id=tid,
                backend=judge_a,
                toolbox=toolbox,
                blinded_input=blinded,
                scientific_reference=ref_doc,
            )
            rep_b = run_two_stage_target_review(
                target_id=tid,
                backend=judge_b,
                toolbox=toolbox,
                blinded_input=blinded,
                scientific_reference=ref_doc,
            )
            adj = adjudicate_dual_judges(
                rep_a,
                rep_b,
                tiebreaker_backend=judge_c,
                toolbox=toolbox,
                blinded_input=blinded,
                scientific_reference=ref_doc,
            )
            adjudications.append({k: v for k, v in adj.items() if k != "reports"})
            verdicts.append(verdict_from_adjudication(adj))

        tel_path = stage_path / "telemetry.json"
        prod_tel = json.loads(tel_path.read_text(encoding="utf-8")) if tel_path.is_file() else {}
        eval_tel: dict[str, Any] = {}
        for jb in (judge_a, judge_b, judge_c):
            if jb is not None and hasattr(jb, "telemetry_summary"):
                s = jb.telemetry_summary()
                eval_tel["judge_tokens"] = eval_tel.get("judge_tokens", 0) + int(s.get("total_tokens", 0))
                eval_tel["wall_time_seconds"] = eval_tel.get("wall_time_seconds", 0.0) + float(s.get("wall_time_seconds", 0.0))

        qce_scores = score_stage_outcomes(
            specs,
            verdicts,
            prod_tel,
            delta_scan_report=prog_rep.get("delta_audit"),
            evaluation_telemetry=eval_tel,
            stage_state_integrity_score=stage_state_integrity_score,
        )
        atomic_write_json(eval_dir / "judge_adjudications.json", {"adjudications": adjudications})
        atomic_write_json(eval_dir / "qce_scores.json", qce_scores)

    return {
        "schema": "lci-bench.stage-eval-summary.v1",
        "episode_id": manifest["episode_id"],
        "stage_id": manifest["stage_id"],
        "state_gate_ok": prog_rep["state_gate_ok"],
        "state_gate_issues": prog_rep["state_gate_issues"],
        "judged": bool(judge_a is not None and judge_b is not None),
        "qce_scores": qce_scores,
    }


def run_readiness_doctor(experiments_root: Path | None = None) -> dict[str, Any]:
    """Audit base snapshot, open_corpus_pool, method freeze, Set A/B readiness & boolean API availability (zero secret leaks)."""
    from method_workbench.paradigm_configs import resolve_skill_dirs_for_paradigm
    from sandbox_store.cow_sandbox import verify_base_integrity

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

    env_flags = {
        "OPENAI_API_KEY_set": bool(os.environ.get("OPENAI_API_KEY")),
        "ANTHROPIC_API_KEY_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "codex_cli_on_path": bool(shutil.which("codex")),
        "claude_cli_on_path": bool(shutil.which("claude")),
        "sibling_worker_pools_local_present": (repo_root.parent / "tiangong-lca-workbench" / ".control" / "worker-pools.local.json").is_file()
        or (repo_root / ".control" / "worker-pools.local.json").is_file(),
    }

    set_a_ready = sum(1 for x in set_a_status if x["ready"])
    set_b_ready = sum(1 for x in set_b_status if x["ready"])
    return {
        "schema": "lci-bench.readiness-doctor.v1",
        "base_snapshot": {"ok": base_ok, "error": base_err or None},
        "open_corpus_pool": {"ok": pool_ok, "counts": pool_counts},
        "method_workbench": {"ok": method_ok, "paradigms_defined": 10},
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
    "prepare_stage_run",
    "run_readiness_doctor",
]
