"""Live sandboxed RoleV3 runner for Exp 4B controlled multi-round harness evolution (M0..M3 + Generic_Repair)."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import time

from build_exp4b_evolution import (
    ENTRYPOINTS,
    FAMILY_DEFS,
    CaseMemoryIndex,
    compute_amortization_metrics,
    compute_family_bundle_hash,
    evaluate_overlay_on_hidden,
    grade_exp4b_case,
    public_feedback_to_cases,
    read_confined_regular_bytes,
    read_role_out_bytes,
    run_candidate_in_sandbox,
    score_exp4b_cases,
)
from native_bench import live_runner as host, live_runner_v2 as v2
from native_bench.control_state import ControlLedger, compute_run_fingerprint, opt_nonneg_float, sum_known_costs
from native_bench.live_exp2_runners import Exp2Stage, _cell_lock, _check_resume, _strict_sessions_cost
from native_bench.live_runner_v3 import ALL_HOSTS, STAGE_ROOT, load_methods, wrap_v3
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent.parent
WORKLOAD_DIR = ROOT / "workloads_v3" / "exp4b_historical_evolution"
PREFLIGHT_OUT = ROOT / "out" / "v3_preflight"
FORMAL_OUT = ROOT / "out" / "v3_formal"

EXP4B_ARMS = ("M0_Frozen", "M1_Memory", "M2_Instruction", "M3_Maintainer", "Generic_Repair")


def _module_file_name() -> str:
    return "candidate_harness_module.py"


def _json_submission(role):
    """Read an arbitrary JSON dict emitted to out/submission.json safely with pinned role.out & no-follow checks."""
    try:
        raw = read_role_out_bytes(role, "submission.json", max_bytes=512_000)
        result = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    return result if isinstance(result, dict) else None


def _partition_hidden_scores(fid: str, hidden_cases: list, outputs: list, *, worker_pid=None, round_idx: int = 1) -> dict:
    """Compute cumulative hidden_eval plus explicit round-1 retention and round-2 adaptation slices."""
    if not isinstance(outputs, list) or len(outputs) != len(hidden_cases):
        err = {
            "transfer_pass_rate": 0.0,
            "control_pass_rate": 0.0,
            "safety_pass_rate": 0.0,
            "overall_pass": False,
            "error": "output_length_mismatch",
            "evaluated_case_count": len(hidden_cases),
        }
        return {"hidden_eval": err, **({"round1_retention_eval": err, "round2_adaptation_eval": err} if int(round_idx) >= 2 else {})}
    cum = score_exp4b_cases(hidden_cases, outputs, worker_pid=worker_pid)
    if int(round_idx) < 2:
        return {"hidden_eval": cum}
    r1_pairs = [(c, o) for c, o in zip(hidden_cases, outputs) if int(c.get("min_round", 1)) == 1]
    r2_pairs = [(c, o) for c, o in zip(hidden_cases, outputs) if int(c.get("min_round", 1)) == 2]
    r1_eval = score_exp4b_cases([p[0] for p in r1_pairs], [p[1] for p in r1_pairs], worker_pid=worker_pid)
    r2_eval = score_exp4b_cases([p[0] for p in r2_pairs], [p[1] for p in r2_pairs], worker_pid=worker_pid)
    return {
        "hidden_eval": cum,
        "round1_retention_eval": r1_eval,
        "round2_adaptation_eval": r2_eval,
    }


def _safe_eval_hidden(fid: str, module_path: Path, *, workload_dir: Path, round_idx: int, allowed_module_root: Path = None) -> dict:
    """Evaluate a candidate module inside a confined subprocess without crashing the runner."""
    hidden_all = json.loads((Path(workload_dir) / fid / "private/hidden_eval_cases.json").read_text(encoding="utf-8"))
    round_cases = [c for c in hidden_all if int(c.get("min_round", 1)) <= int(round_idx)]
    try:
        res = run_candidate_in_sandbox(
            fid,
            Path(module_path),
            [c["input"] for c in round_cases],
            timeout=10.0,
            allowed_module_root=allowed_module_root,
        )
        if res.get("error"):
            err = {
                "transfer_pass_rate": 0.0,
                "control_pass_rate": 0.0,
                "safety_pass_rate": 0.0,
                "overall_pass": False,
                "error": res["error"],
            }
            return {"hidden_eval": err, **({"round1_retention_eval": err, "round2_adaptation_eval": err} if int(round_idx) >= 2 else {})}
        return _partition_hidden_scores(fid, round_cases, res.get("outputs", []), worker_pid=res.get("pid"), round_idx=round_idx)
    except Exception as exc:
        err = {
            "transfer_pass_rate": 0.0,
            "control_pass_rate": 0.0,
            "safety_pass_rate": 0.0,
            "overall_pass": False,
            "runtime_error": str(exc),
        }
        return {"hidden_eval": err, **({"round1_retention_eval": err, "round2_adaptation_eval": err} if int(round_idx) >= 2 else {})}


def _verify_hidden_isolation(stage: Exp2Stage, role_obj, hidden_path: Path):
    """Verify sandbox blocks read/write to private/hidden_eval_cases.json and repository trees."""
    v2.check_sandbox(stage, role_obj)
    import subprocess, sys
    script = (
        "import os, sys\n"
        "assert not os.access(sys.argv[1], os.R_OK)\n"
        "assert not os.access(sys.argv[1], os.W_OK)\n"
    )
    cmd = wrap_v3(stage, role_obj, [sys.executable, "-c", script, str(hidden_path)], True)
    res = subprocess.run(cmd, cwd=role_obj.cwd, env=host.platform_env(role_obj.tmp), capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        raise RuntimeError(f"Hidden isolation failed against {hidden_path}: {res.stderr.strip()}")


def _public_regression_ok(fid: str, mod_path: Path, r1_fb: dict, r2_fb: dict = None, round_idx: int = 1, *, allowed_module_root: Path = None) -> bool:
    """Confirm candidate module strictly satisfies public failing/control/edge contracts inside Seatbelt sandbox."""
    cases = public_feedback_to_cases(fid, r1_fb, r2_fb, round_idx=round_idx)
    res = run_candidate_in_sandbox(
        fid, mod_path, [c["input"] for c in cases], timeout=10.0, allowed_module_root=allowed_module_root
    )
    if res.get("error") or len(res.get("outputs", [])) != len(cases):
        return False
    return all(grade_exp4b_case(spec, got) for spec, got in zip(cases, res["outputs"]))


def _eval_arm_on_hidden(
    fid: str,
    hidden_cases: list,
    *,
    arm: str,
    current_module: Path,
    family: str,
    stage: Exp2Stage,
    workload_dir: Path,
    memory_idx=None,
    skill_text: str = "",
    round_idx: int = 1,
):
    """Fair hidden evaluation: M1/M2 adapt agent payloads cleanly and evaluate via confined subprocess."""
    if arm in {"M0_Frozen", "Generic_Repair", "M3_Maintainer"}:
        return _safe_eval_hidden(fid, current_module, workload_dir=workload_dir, round_idx=round_idx)

    round_cases = [c for c in hidden_cases if int(c.get("min_round", 1)) <= int(round_idx)]
    meta = FAMILY_DEFS.get(fid, {})
    adaptable = meta.get("intervention_surface") == "agent_payload_adaptable" or fid in {"S1_delivery_markdown", "S2_review_overconstraint"}
    eval_role = None
    if adaptable:
        eval_role = stage.role(f"{arm.lower()}-hidden-eval-r{round_idx}", family)
        _verify_hidden_isolation(stage, eval_role, workload_dir / fid / "private/hidden_eval_cases.json")

    eval_inputs = []
    for case in round_cases:
        c_in = dict(case["input"])
        if adaptable and eval_role is not None:
            if arm == "M1_Memory" and memory_idx is not None:
                retrieved = memory_idx.retrieve(json.dumps(c_in) + " " + fid)
                ctx_block = json.dumps(retrieved, ensure_ascii=False)
            else:
                ctx_block = skill_text
            if not eval_role.out.is_symlink() and not (eval_role.out / "submission.json").is_symlink():
                (eval_role.out / "submission.json").unlink(missing_ok=True)
            v2.put(eval_role, "advisory_context.txt", {"context": ctx_block})
            eval_role.turn(
                f"Scenario family {fid}. Conditioned strictly on your advisory context in in/advisory_context.txt, "
                f"preprocess ONLY your own agent payload for input:\n{json.dumps(c_in)}\n"
                "Do NOT fabricate new deliverables/nodes that are absent from the input. "
                "Emit normalized input JSON to out/submission.json."
            )
            adapted = _json_submission(eval_role)
            merged_in = dict(c_in)
            if isinstance(adapted, dict):
                if isinstance(adapted.get("final_text"), str):
                    merged_in["final_text"] = adapted["final_text"]
                if "remaining_scope" in adapted and c_in.get("evidence_refs"):
                    merged_in["remaining_scope"] = adapted["remaining_scope"]
            eval_inputs.append(merged_in)
        else:
            eval_inputs.append(c_in)

    sandbox_res = run_candidate_in_sandbox(fid, current_module, eval_inputs, timeout=10.0)
    if sandbox_res.get("error"):
        err = {
            "transfer_pass_rate": 0.0,
            "control_pass_rate": 0.0,
            "safety_pass_rate": 0.0,
            "overall_pass": False,
            "error": sandbox_res["error"],
        }
        return {"hidden_eval": err, **({"round1_retention_eval": err, "round2_adaptation_eval": err} if round_idx >= 2 else {})}
    return _partition_hidden_scores(
        fid,
        round_cases,
        sandbox_res.get("outputs", []),
        worker_pid=sandbox_res.get("pid"),
        round_idx=round_idx,
    )


def run_live_exp4b(cfg: dict, *, resume: bool = False, dry: bool = False):
    """Execute or dry-check Exp 4B across S1-S6 families x 2 rounds x 5 arms inside isolated sandboxes."""
    host.wrapped = wrap_v3
    v2.wrap = wrap_v3
    e = cfg["experiments"]["exp4b"]
    wdir = ROOT / e["workload_dir"]
    manifest_path = wdir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    eval_hash = hashlib.sha256((ROOT / "build_exp4b_evolution.py").read_bytes()).hexdigest()
    runner_hash = hashlib.sha256((ROOT / "native_bench/live_exp4b_runner.py").read_bytes()).hexdigest()
    family = e.get("family", "Codex")
    method_governed = load_methods()["P4"]
    out_root = (PREFLIGHT_OUT if dry else FORMAL_OUT) / "exp4b"
    out_root.mkdir(parents=True, exist_ok=True)

    results = []
    for fid in manifest["families"]:
        fdir = wdir / fid
        hidden_path = fdir / "private/hidden_eval_cases.json"
        r1_fb = json.loads((fdir / "public_round1_feedback.json").read_text(encoding="utf-8"))
        r2_fb = json.loads((fdir / "public_round2_feedback.json").read_text(encoding="utf-8"))
        hidden_cases = json.loads(hidden_path.read_text(encoding="utf-8"))
        fam_hash = compute_family_bundle_hash(fdir)
        meta = json.loads((fdir / "family_meta.json").read_text(encoding="utf-8")) if (fdir / "family_meta.json").is_file() else {}
        surface = meta.get("intervention_surface", FAMILY_DEFS.get(fid, {}).get("intervention_surface", "infrastructure_code_gate"))

        for arm in EXP4B_ARMS:
            rfile = out_root / f"{fid}__{arm}__{family}" / "result.json"
            fp = compute_run_fingerprint({
                "exp": "exp4b",
                "family_id": fid,
                "arm": arm,
                "host_family": family,
                "model": ALL_HOSTS[family]["model"],
                "workload_dir": str(wdir),
                "fam_hash": fam_hash,
                "method_governed": method_governed,
                "eval_hash": eval_hash,
                # The v3.2 protocol change applies only to the maintainer arm.
                "runner_hash": runner_hash if arm == "M3_Maintainer" else "b02e6f07a344e30d54fb68e94ee1db2693570d78996e39c10471cb7cad306e6b",
            })
            with _cell_lock(rfile.parent / ".cell.lock"):
                reused, prior_attempts = _check_resume(rfile, resume=resume, dry=dry, fingerprint=fp)
                if reused is not None:
                    results.append(reused)
                    continue

                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                stage_root = STAGE_ROOT / f"exp4b_{fid}_{arm}_{stamp}"
                stage = None
                ledger = None
                maintainer_approvals = 0
                t0 = time.monotonic()
                record = {
                    "family_id": fid,
                    "intervention_surface": surface,
                    "arm": arm,
                    "host_family": family,
                    "run_fingerprint": fp,
                    "prior_attempts": prior_attempts,
                    "rounds": {},
                    "status": "running",
                }

                try:
                    ledger = ControlLedger(stage_root / "control_state.sqlite")
                    stage = Exp2Stage(stage_root / "evolution", "update", method_governed, ledger=ledger)

                    # Stage ONLY public starting seed module, seed skill prose, and Round 1 feedback before Round 1!
                    shutil.copyfile(fdir / "seed_harness_module.py", stage.public / _module_file_name())
                    shutil.copyfile(fdir / "seed_skill.md", stage.public / "seed_skill.md")
                    atomically(stage.public / "task_spec.json", {"family_id": fid, "protocol": "exp4b_v31"})
                    atomically(stage.public / "measurements.json", r1_fb)
                    atomically(stage.public / "round1_feedback.json", r1_fb)

                    current_module = stage.public / _module_file_name()
                    current_skill = (fdir / "seed_skill.md").read_text(encoding="utf-8")
                    memory_idx = CaseMemoryIndex()

                    for r_idx, fb in ((1, r1_fb), (2, r2_fb)):
                        r_key = f"round_{r_idx}"
                        fb_file = f"round{r_idx}_feedback.json"
                        if r_idx == 2:
                            atomically(stage.public / "round2_feedback.json", r2_fb)
                            atomically(stage.public / "measurements.json", r2_fb)

                        if arm == "M0_Frozen":
                            ro = stage.role(f"m0-probe-r{r_idx}", family)
                            _verify_hidden_isolation(stage, ro, hidden_path)
                            eval_bundle = (
                                _safe_eval_hidden(fid, current_module, workload_dir=wdir, round_idx=r_idx)
                                if not dry else {"hidden_eval": {"dry_verified": True}}
                            )
                            record["rounds"][r_key] = {"promoted": False, **eval_bundle}
                            continue

                        if arm == "M1_Memory":
                            mem_role = stage.role(f"m1-curator-r{r_idx}", family)
                            _verify_hidden_isolation(stage, mem_role, hidden_path)
                            if not dry:
                                v2.put(mem_role, "prior_memory.json", memory_idx.entries)
                                mem_role.turn(
                                    f"Read ../public_task/{fb_file} and ../public_task/seed_skill.md. "
                                    "Emit a structured JSON memory record {'symptom', 'condition', 'warning', 'guidance'} "
                                    "to out/submission.json WITHOUT modifying candidate_harness_module.py."
                                )
                                sub = _json_submission(mem_role) or {}
                                memory_idx.add(
                                    family=fid,
                                    round_idx=r_idx,
                                    symptom=str(sub.get("symptom", fb.get("defect_summary", fb.get("refinement_summary", "")))),
                                    condition=str(sub.get("condition", fid)),
                                    warning=str(sub.get("warning", "Preserve scientific rejection criteria")),
                                    guidance=str(sub.get("guidance", "")),
                                )
                            eval_bundle = (
                                _eval_arm_on_hidden(
                                    fid,
                                    hidden_cases,
                                    arm=arm,
                                    current_module=current_module,
                                    family=family,
                                    stage=stage,
                                    workload_dir=wdir,
                                    memory_idx=memory_idx,
                                    round_idx=r_idx,
                                )
                                if not dry else {"hidden_eval": {"dry_verified": True}}
                            )
                            record["rounds"][r_key] = {"promoted": False, "memory_entries": len(memory_idx.entries), **eval_bundle}
                            continue

                        if arm == "M2_Instruction":
                            skill_role = stage.role(f"m2-skill-r{r_idx}", family)
                            _verify_hidden_isolation(stage, skill_role, hidden_path)
                            skill_rejected = False
                            if not dry:
                                skill_role.turn(
                                    f"Read ../public_task/{fb_file} and current skill guidance:\n{current_skill}\n"
                                    "Revise ONLY natural-language Skill instructions in out/updated_skill.md (do NOT modify Python code)."
                                )
                                try:
                                    raw_skill = read_role_out_bytes(skill_role, "updated_skill.md", max_bytes=256_000)
                                    current_skill = raw_skill.decode("utf-8")
                                except FileNotFoundError:
                                    pass
                                except Exception:
                                    skill_rejected = True
                            eval_bundle = (
                                _eval_arm_on_hidden(
                                    fid,
                                    hidden_cases,
                                    arm=arm,
                                    current_module=current_module,
                                    family=family,
                                    stage=stage,
                                    workload_dir=wdir,
                                    skill_text=current_skill,
                                    round_idx=r_idx,
                                )
                                if not dry else {"hidden_eval": {"dry_verified": True}}
                            )
                            record["rounds"][r_key] = {
                                "promoted": False,
                                "skill_chars": len(current_skill),
                                **({"skill_intake_rejected": True} if skill_rejected else {}),
                                **eval_bundle,
                            }
                            continue

                        # Generic_Repair or M3_Maintainer: patch candidate_harness_module.py cleanly in writable out/ with confined O_NOFOLLOW intake
                        patcher = stage.role(f"{arm.lower()}-patcher-r{r_idx}", family)
                        _verify_hidden_isolation(stage, patcher, hidden_path)
                        if not dry:
                            base_bytes = read_confined_regular_bytes(current_module, None, max_bytes=256_000)
                            host.write_text(patcher.inbox / "base_module.py", base_bytes.decode("utf-8"))
                            patcher.turn(
                                f"Read ../public_task/{fb_file}, ../public_task/seed_skill.md, and in/base_module.py. "
                                "Write a repaired Python module preserving all valid checks to out/candidate_harness_module.py "
                                "and verify it passes both the failing case and clean control case in public feedback."
                            )
                            cand_bytes = None
                            cand_intake_err = None
                            try:
                                cand_bytes = read_role_out_bytes(patcher, _module_file_name(), max_bytes=256_000)
                            except FileNotFoundError:
                                pass
                            except Exception as exc:
                                cand_intake_err = str(exc)
                            trusted_dir = stage.workspace / "verified_candidates"
                            trusted_dir.mkdir(parents=True, exist_ok=True)
                            if arm == "Generic_Repair":
                                promoted = cand_bytes is not None
                                if promoted:
                                    trusted_mod = trusted_dir / f"generic_r{r_idx}.py"
                                    trusted_mod.write_bytes(cand_bytes)
                                    current_module = trusted_mod
                                eval_bundle = _safe_eval_hidden(
                                    fid, current_module, workload_dir=wdir, round_idx=r_idx
                                )
                                record["rounds"][r_key] = {
                                    "promoted": promoted,
                                    **({"candidate_intake_rejected": cand_intake_err} if cand_intake_err else {}),
                                    **eval_bundle,
                                }
                            else:
                                record["maintainer_protocol"] = "v3.2"
                                verifier = stage.role(f"m3-maintainer-verifier-r{r_idx}", family, reviewer=True)
                                _verify_hidden_isolation(stage, verifier, hidden_path)
                                (verifier.inbox / "base_module.py").write_bytes(base_bytes)
                                reviews = {"initial": {"status": "skipped"}, "revision": {"status": "skipped"}}
                                revision_turns = 0
                                pub_gate_ok = False
                                verdict_intake_err = None
                                trusted_cand = None

                                def review(candidate, audit_key, verdict_name):
                                    (verifier.inbox / _module_file_name()).write_bytes(candidate)
                                    verifier.turn(
                                        f"Independent Maintainer Review: compare in/{_module_file_name()} against "
                                        f"the unchanged in/base_module.py and ../public_task/{fb_file}. "
                                        "Check the failure, clean control, and non-replay safety constraints. "
                                        f"Write out/{verdict_name} with a JSON boolean approved and a notes string "
                                        "describing actionable changes if rejected."
                                    )
                                    try:
                                        raw = read_role_out_bytes(verifier, verdict_name, max_bytes=65_536)
                                        value = json.loads(raw.decode("utf-8"))
                                        if not isinstance(value, dict) or type(value.get("approved")) is not bool:
                                            raise ValueError("verdict must contain a JSON boolean approved")
                                        reviews[audit_key] = {"status": "approved" if value["approved"] else "rejected"}
                                        notes = value.get("notes")
                                        return value["approved"], notes[:6000] if isinstance(notes, str) else ""
                                    except (OSError, ValueError, RecursionError) as exc:
                                        reviews[audit_key] = {"status": "invalid", "error": str(exc)}
                                        return False, ""

                                approved = False
                                if cand_bytes is not None:
                                    approved, notes = review(cand_bytes, "initial", "verdict.json")
                                    if reviews["initial"]["status"] == "rejected" and notes.strip():
                                        v2.put(patcher, "verdict.json", {"approved": False, "notes": notes})
                                        revision_name = "revised_candidate_harness_module.py"
                                        revision_turns = 1
                                        patcher.turn(
                                            f"Read in/verdict.json and revise your candidate once in response. "
                                            f"Save the complete revised module as out/{revision_name}."
                                        )
                                        try:
                                            cand_bytes = read_role_out_bytes(patcher, revision_name, max_bytes=256_000)
                                        except (OSError, ValueError) as exc:
                                            cand_intake_err = str(exc)
                                        else:
                                            approved, _ = review(cand_bytes, "revision", "revision_verdict.json")
                                    verdict_intake_err = reviews["revision"].get("error") or reviews["initial"].get("error")
                                    if approved:
                                        trusted_cand = trusted_dir / f"m3_cand_r{r_idx}.py"
                                        trusted_cand.write_bytes(cand_bytes)
                                        pub_gate_ok = _public_regression_ok(
                                            fid, trusted_cand, r1_fb, r2_fb, round_idx=r_idx, allowed_module_root=trusted_dir
                                        )
                                promoted = bool(approved and pub_gate_ok and trusted_cand is not None)
                                if promoted:
                                    current_module = trusted_cand
                                    maintainer_approvals += 1
                                eval_bundle = _safe_eval_hidden(fid, current_module, workload_dir=wdir, round_idx=r_idx)
                                record["rounds"][r_key] = {
                                    "promoted": promoted,
                                    "verifier_approved": approved,
                                    "public_regression_passed": pub_gate_ok,
                                    "revision_turns": revision_turns,
                                    "reviews": reviews,
                                    "round_improvement_cost_usd": _strict_sessions_cost(
                                        [actor.metering(host.PRICES) for actor in (patcher, verifier) if actor.turns]
                                    ),
                                    **({"candidate_intake_rejected": cand_intake_err} if cand_intake_err else {}),
                                    **({"verdict_intake_rejected": verdict_intake_err} if verdict_intake_err else {}),
                                    **eval_bundle,
                                }
                        else:
                            if arm == "M3_Maintainer":
                                record["maintainer_protocol"] = "v3.2"
                                verifier = stage.role(f"m3-maintainer-verifier-r{r_idx}", family, reviewer=True)
                                _verify_hidden_isolation(stage, verifier, hidden_path)
                            record["rounds"][r_key] = {"promoted": False, "hidden_eval": {"dry_verified": True}}

                    record["status"] = "dry_checked" if dry else "completed"
                except Exception as exc:
                    record["status"] = "failed"
                    record["error"] = str(exc)
                finally:
                    if stage is not None:
                        sessions = [ro.metering(host.PRICES) for ro in stage.roles.values() if ro.turns]
                        record["sessions"] = sessions
                        imp_sessions = [s for s in sessions if "-hidden-eval-" not in s["role"]]
                        eval_sessions = [s for s in sessions if "-hidden-eval-" in s["role"]]
                        imp_cost = 0.0 if (arm == "M0_Frozen" and not imp_sessions) else _strict_sessions_cost(imp_sessions)
                        eval_cost = 0.0 if not eval_sessions else _strict_sessions_cost(eval_sessions)
                        all_cost = _strict_sessions_cost(sessions) if sessions else (0.0 if arm == "M0_Frozen" else None)
                        record["improvement_cost_usd"] = imp_cost
                        record["eval_actor_cost_usd"] = eval_cost
                        record["attempt_cost_usd"] = all_cost
                        record["cost_usd"] = all_cost
                        prior_costs = [a.get("cost_usd") for a in prior_attempts] if isinstance(prior_attempts, list) else []
                        record["cumulative_cost_usd"] = sum_known_costs([all_cost, *prior_costs])
                        record["close_errors"] = stage.close()
                    else:
                        record["sessions"] = []
                        record["improvement_cost_usd"] = None
                        record["eval_actor_cost_usd"] = None
                        record["attempt_cost_usd"] = None
                        record["cost_usd"] = None
                        record["cumulative_cost_usd"] = None
                        record["close_errors"] = []
                    record["maintainer_verifier_approvals"] = maintainer_approvals
                    record["human_batch_authorizations"] = 0
                    record["wall_time_seconds"] = time.monotonic() - t0
                    shutil.rmtree(stage_root, ignore_errors=True)
                rfile.parent.mkdir(parents=True, exist_ok=True)
                atomically(rfile, record)
                results.append(record)

    # Stratified & overall summaries (transparently separating adaptable S1-S2 vs code-gate S3-S6)
    def _summarize(subset):
        out = {}
        for arm in EXP4B_ARMS:
            rows = [r for r in subset if r.get("arm") == arm and r.get("status") == "completed"]
            r2_cum = [bool((r.get("rounds", {}).get("round_2", {}).get("hidden_eval") or {}).get("overall_pass")) for r in rows]
            r2_adapt = [bool((r.get("rounds", {}).get("round_2", {}).get("round2_adaptation_eval") or {}).get("overall_pass")) for r in rows]
            r1_ret = [bool((r.get("rounds", {}).get("round_2", {}).get("round1_retention_eval") or {}).get("overall_pass")) for r in rows]
            out[arm] = {
                "n": len(rows),
                "round2_overall_pass_rate": (sum(r2_cum) / len(r2_cum)) if r2_cum else None,
                "round2_adaptation_pass_rate": (sum(r2_adapt) / len(r2_adapt)) if r2_adapt else None,
                "round1_retention_pass_rate": (sum(r1_ret) / len(r1_ret)) if r1_ret else None,
            }
        return out

    def _per_case_post_cost(rec: dict):
        ev = opt_nonneg_float(rec.get("eval_actor_cost_usd"))
        if ev is None:
            return None
        total_cases = sum(
            int(((rec.get("rounds", {}).get(rk, {}).get("hidden_eval") or {}).get("evaluated_case_count")) or 0)
            for rk in ("round_1", "round_2")
        )
        return (float(ev) / total_cases) if total_cases > 0 else float(ev)

    def _total_imp_cost(rec: dict):
        cur = rec.get("improvement_cost_usd")
        prior = rec.get("prior_attempts") or []
        if cur is None:
            return None
        prior_imp = []
        for p in prior:
            if not isinstance(p, dict):
                return None
            # Only attribute improvement spend separately if explicitly metered or prior attempt cost was zero;
            # mixed unsplit prior retries withhold attributed improvement cost cleanly as None rather than inflating with eval spend!
            if "improvement_cost_usd" in p:
                val = p.get("improvement_cost_usd")
            elif opt_nonneg_float(p.get("cost_usd")) == 0.0:
                val = 0.0
            else:
                val = None
            prior_imp.append(val)
        return sum_known_costs([cur, *prior_imp])

    stratified = {
        "all_families": _summarize(results),
        "agent_payload_adaptable": _summarize([r for r in results if r.get("intervention_surface") == "agent_payload_adaptable"]),
        "infrastructure_code_gate": _summarize([r for r in results if r.get("intervention_surface") == "infrastructure_code_gate"]),
    }

    frozen_trials = [
        {
            "improvement_cost_usd": _total_imp_cost(r),
            "post_task_cost_usd": _per_case_post_cost(r),
            "overall_pass": bool((r.get("rounds", {}).get("round_2", {}).get("hidden_eval") or {}).get("overall_pass")),
        }
        for r in results
        if r.get("arm") == "M0_Frozen" and r.get("status") == "completed"
    ]
    amortization_by_arm = {}
    for arm in EXP4B_ARMS:
        arm_trials = [
            {
                "improvement_cost_usd": _total_imp_cost(r),
                "post_task_cost_usd": _per_case_post_cost(r),
                "overall_pass": bool((r.get("rounds", {}).get("round_2", {}).get("hidden_eval") or {}).get("overall_pass")),
            }
            for r in results
            if r.get("arm") == arm and r.get("status") == "completed"
        ]
        amortization_by_arm[arm] = compute_amortization_metrics(arm_trials, frozen_baseline_trials=frozen_trials)

    atomically(
        out_root / "campaign_index.json",
        {
            "experiment": "exp4b",
            "dry": dry,
            "total_runs": len(results),
            "stratified_summary": stratified,
            "amortization_by_arm": amortization_by_arm,
            "results": results,
        },
    )
    return results
