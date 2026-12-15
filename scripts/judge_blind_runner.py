#!/usr/bin/env python3
"""Mechanically blinded Dual-Judge CLI and file-replay backend for live LCI stage evaluations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.experiment_runner import (
    _discover_stage_reference_targets,
    _load_episode_reference,
    discover_episode_dir,
    evaluate_stage_run,
    resolve_stage_layout,
)
from lci_bench.schemas import (
    ADDITIONAL_ASSET_CLASSES,
    atomic_write_json,
    parse_entity_key_str,
    strip_platform_fields,
)
from lci_bench.scientific_judge import (
    JUDGE_REPORT_SCHEMA_V2,
    JUDGE_SYSTEM_PROMPT,
    JudgeToolbox,
    build_stage_a_prompt,
    find_blinding_leaks,
    parse_judge_report,
    sanitize_stage_a_reference_exclusion,
    strip_forbidden_blinding_keys,
    validate_judge_report_consistency,
)

DEFAULT_12_STAGE_DIRS: tuple[str, ...] = (
    "runs/ep27_pair_20261212/A",
    "runs/ep27_pair_20261212/B",
    "runs/generic_native_20261212/ep27/s1/G",
    "runs/ep02_pair_20261212/s1/A",
    "runs/ep02_pair_20261212/s1/B",
    "runs/generic_native_20261212/ep02/s1/G",
    "runs/ep02_pair_20261212/s2/A",
    "runs/ep02_pair_20261212/s2/B",
    "runs/generic_native_20261212/ep02/s2/G",
    "runs/ep02_pair_20261212/s3/A",
    "runs/ep02_pair_20261212/s3/B",
    "runs/generic_native_20261212/ep02/s3/G",
)

FORBIDDEN_BLIND_SUBSTRINGS: tuple[str, ...] = (
    "TianGong-Native",
    "TianGong-Tool-Only",
    "Generic-Native",
    "ep27_pair",
    "ep02_pair",
    "generic_native",
)

JUDGE_CONFIGS: dict[str, dict[str, str]] = {
    "judge_a": {"judge_id": "judge-a-gemini-neon", "judge_family": "google_gemini"},
    "judge_b": {"judge_id": "judge-b-opus-5-5", "judge_family": "anthropic_claude"},
}

SUPPORTED_TOOLS: tuple[str, ...] = (
    "list_corpus_docs",
    "get_corpus_toc",
    "search_corpus",
    "read_corpus_page",
    "search_db",
    "get_db_entity",
    "trace_dependencies",
    "calculate",
    "get_programmatic_pack",
    "get_delta_diff",
)


def _private_key_path(root: Path) -> Path:
    return root / "_unblind_key_PRIVATE.json"


def _load_private_key(root: Path) -> dict[str, Any]:
    p = _private_key_path(root)
    if not p.is_file():
        raise FileNotFoundError(f"Missing private unblind key at {p}; run `prepare` first.")
    return json.loads(p.read_text(encoding="utf-8"))


def _resolve_episode_dir(manifest: dict[str, Any]) -> Path:
    ep_dir = Path(manifest["episode_dir"]).resolve()
    if ep_dir.is_dir():
        return ep_dir
    return discover_episode_dir(str(manifest["split"]), str(manifest["episode_id"]))


def _scrub_strings(obj: Any, forbidden_literals: tuple[str, ...]) -> Any:
    if isinstance(obj, str):
        out = obj
        for lit in forbidden_literals:
            if lit and lit in out:
                out = out.replace(lit, "<REDACTED_WORKSPACE>")
        return out
    if isinstance(obj, dict):
        return {k: _scrub_strings(v, forbidden_literals) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_strings(v, forbidden_literals) for v in obj]
    return obj


def _assert_zero_blinding_leaks(payload: Any, *, label: str, extra_forbidden: tuple[str, ...] = ()) -> None:
    leaks = find_blinding_leaks(payload)
    if leaks:
        raise ValueError(f"Forbidden blinding keys detected in {label}: {leaks}")
    serialized = json.dumps(payload, ensure_ascii=False)
    for tok in (*FORBIDDEN_BLIND_SUBSTRINGS, *extra_forbidden):
        if tok and tok.lower() in serialized.lower():
            raise ValueError(f"Forbidden blinding substring {tok!r} leaked inside {label}")


def _infer_config_label(stage_dir: Path, paradigm: str) -> str:
    name = stage_dir.name
    if name in {"A", "B", "G"}:
        return name
    return {
        "TianGong-Native": "A",
        "TianGong-Tool-Only": "B",
        "Generic-Native": "G",
    }.get(paradigm, paradigm)


def _build_toolbox_for_stage(stage_dir: Path) -> tuple[JudgeToolbox, dict[str, Any], dict[str, Any], Path]:
    _stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
    eval_dir = control_dir / "eval"
    prog_rep_path = eval_dir / "programmatic_report.json"
    if not prog_rep_path.is_file():
        raise FileNotFoundError(
            f"Missing programmatic_report.json at {prog_rep_path}; run programmatic evaluation first."
        )
    prog_rep = json.loads(prog_rep_path.read_text(encoding="utf-8"))
    before_dir = control_dir / "db_before_snapshot"
    after_dir = workspace_dir / "db"
    toolbox = JudgeToolbox(
        db_before_dir=before_dir if before_dir.is_dir() else after_dir,
        db_after_dir=after_dir,
        corpus_dir=workspace_dir / "corpus",
        programmatic_pack=prog_rep["programmatic_pack"],
        delta_scan=prog_rep.get("delta_audit"),
    )
    ep_dir = _resolve_episode_dir(manifest)
    return toolbox, manifest, prog_rep, ep_dir


def cmd_prepare(args: argparse.Namespace) -> dict[str, Any]:
    out_dir = Path(args.out_dir).resolve()
    raw_dirs = list(args.stage_dirs) if args.stage_dirs else list(DEFAULT_12_STAGE_DIRS)
    stage_paths = [(REPO_ROOT / d).resolve() if not Path(d).is_absolute() else Path(d).resolve() for d in raw_dirs]
    for sp in stage_paths:
        if not sp.is_dir():
            raise FileNotFoundError(f"Stage directory not found: {sp}")

    rng = random.Random(int(args.seed))
    shuffled_paths = list(stage_paths)
    rng.shuffle(shuffled_paths)

    packets_root = out_dir / "packets"
    submissions_root = out_dir / "submissions"
    packets_root.mkdir(parents=True, exist_ok=True)
    for jkey in JUDGE_CONFIGS:
        (submissions_root / jkey).mkdir(parents=True, exist_ok=True)

    unblind_map: dict[str, Any] = {}
    prepared_summary: list[dict[str, Any]] = []

    for idx, stage_dir in enumerate(shuffled_paths, start=1):
        cand_id = f"CAND-{idx:02d}"
        _stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
        manifest = json.loads((control_dir / "run_manifest.json").read_text(encoding="utf-8"))
        eval_dir = control_dir / "eval"
        blinded_path = eval_dir / "blinded_judge_input.json"
        if not blinded_path.is_file():
            raise FileNotFoundError(
                f"Missing blinded_judge_input.json at {blinded_path}; run programmatic evaluation first."
            )
        blinded = json.loads(blinded_path.read_text(encoding="utf-8"))
        frozen_goal_path = control_dir / "frozen_public_goal.json"
        goal_doc = json.loads(
            (frozen_goal_path if frozen_goal_path.is_file() else (workspace_dir / "public_goal.json")).read_text(
                encoding="utf-8"
            )
        )
        ep_dir = _resolve_episode_dir(manifest)
        ref_doc = _load_episode_reference(ep_dir)
        stage_id = str(manifest["stage_id"])
        episode_id = str(manifest["episode_id"])
        lci_link = str(manifest["lci_link"])
        paradigm = str(manifest.get("paradigm") or manifest.get("paradigm_key") or "unknown")
        config_label = _infer_config_label(stage_dir, paradigm)

        try:
            rel_stage_dir = str(stage_dir.relative_to(REPO_ROOT))
        except ValueError:
            rel_stage_dir = str(stage_dir)

        forbidden_literals = (
            str(stage_dir),
            rel_stage_dir,
            str(workspace_dir),
            str(control_dir),
        )
        blinded_clean = _scrub_strings(blinded, forbidden_literals)
        _assert_zero_blinding_leaks(
            blinded_clean,
            label=f"{cand_id}/blinded_input",
            extra_forbidden=(str(stage_dir), rel_stage_dir),
        )

        cand_dir = packets_root / cand_id
        stage_a_dir = cand_dir / "stage_a"
        stage_a_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(cand_dir / "blinded_input.json", blinded_clean)

        stage_ref_items = _discover_stage_reference_targets(ref_doc, stage_id, goal_doc)
        target_entries: list[dict[str, str]] = []
        for tid, t_ref, g_target in stage_ref_items:
            role_label = str(t_ref["evaluation_role"])
            checkpoint_g1 = strip_forbidden_blinding_keys(g_target)
            if role_label == "diagnostic_checkpoint":
                checkpoint_g1 = {"functional_unit": t_ref["G1"]["functional_unit"]}
            target_blinded = {**blinded_clean, "checkpoint_g1": checkpoint_g1, "evaluation_role": role_label}
            stage_a_payload = sanitize_stage_a_reference_exclusion({**target_blinded, "target_id": tid})
            _assert_zero_blinding_leaks(
                stage_a_payload,
                label=f"{cand_id}/stage_a/{tid}",
                extra_forbidden=(str(stage_dir), rel_stage_dir),
            )
            stage_a_packet = {
                "schema": "lci-bench.blinded-stage-a-packet.v1",
                "cand_id": cand_id,
                "target_id": tid,
                "evaluation_role": role_label,
                "judge_system_prompt": JUDGE_SYSTEM_PROMPT,
                "stage_a_output_schema": JUDGE_REPORT_SCHEMA_V2,
                "stage_a_payload": stage_a_payload,
            }
            atomic_write_json(stage_a_dir / f"{tid}.json", stage_a_packet)
            target_entries.append({"target_id": tid, "evaluation_role": role_label})

        cand_manifest = {
            "schema": "lci-bench.blinded-candidate-manifest.v1",
            "cand_id": cand_id,
            "episode_id": episode_id,
            "stage_id": stage_id,
            "lci_link": lci_link,
            "targets": target_entries,
            "blinded_input_file": "blinded_input.json",
        }
        atomic_write_json(cand_dir / "manifest.json", cand_manifest)

        unblind_map[cand_id] = {
            "cand_id": cand_id,
            "stage_dir": str(stage_dir),
            "rel_stage_dir": rel_stage_dir,
            "episode_id": episode_id,
            "stage_id": stage_id,
            "lci_link": lci_link,
            "config_label": config_label,
            "paradigm": paradigm,
            "targets": target_entries,
        }
        prepared_summary.append(
            {
                "cand_id": cand_id,
                "episode_id": episode_id,
                "stage_id": stage_id,
                "targets_count": len(target_entries),
            }
        )

    atomic_write_json(
        _private_key_path(out_dir),
        {
            "schema": "lci-bench.private-unblind-key.v1",
            "seed": int(args.seed),
            "candidates": unblind_map,
        },
    )
    return {
        "ok": True,
        "out_dir": str(out_dir),
        "seed": int(args.seed),
        "candidate_count": len(unblind_map),
        "total_units": sum(x["targets_count"] for x in prepared_summary),
        "candidates": prepared_summary,
    }


def cmd_list_tasks(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve()
    judge = args.judge
    if judge not in JUDGE_CONFIGS:
        raise ValueError(f"Invalid --judge {judge!r}; expected one of {sorted(JUDGE_CONFIGS)}")
    packets_root = root / "packets"
    tasks: list[dict[str, Any]] = []
    for cand_dir in sorted(p for p in packets_root.iterdir() if p.is_dir() and p.name.startswith("CAND-")):
        manifest = json.loads((cand_dir / "manifest.json").read_text(encoding="utf-8"))
        cand_id = manifest["cand_id"]
        sub_base = root / "submissions" / judge / cand_id
        target_rows = []
        for t in manifest["targets"]:
            tid = t["target_id"]
            sa_ok = (sub_base / "stage_a" / f"{tid}.json").is_file()
            sb_ok = (sub_base / "stage_b" / f"{tid}.json").is_file()
            target_rows.append(
                {
                    "target_id": tid,
                    "evaluation_role": t["evaluation_role"],
                    "stage_a_done": sa_ok,
                    "stage_b_done": sb_ok,
                }
            )
        add_done = (sub_base / "additional_assets.json").is_file()
        tasks.append(
            {
                "cand_id": cand_id,
                "episode_id": manifest["episode_id"],
                "stage_id": manifest["stage_id"],
                "lci_link": manifest["lci_link"],
                "targets": target_rows,
                "stage_a_completed": sum(1 for r in target_rows if r["stage_a_done"]),
                "stage_b_completed": sum(1 for r in target_rows if r["stage_b_done"]),
                "targets_total": len(target_rows),
                "additional_assets_done": add_done,
            }
        )
    return {
        "judge": judge,
        "candidate_count": len(tasks),
        "units_total": sum(t["targets_total"] for t in tasks),
        "units_stage_a_done": sum(t["stage_a_completed"] for t in tasks),
        "units_stage_b_done": sum(t["stage_b_completed"] for t in tasks),
        "tasks": tasks,
    }


def cmd_tool(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve()
    key_doc = _load_private_key(root)
    cand = key_doc["candidates"].get(args.cand)
    if not cand:
        raise ValueError(f"Unknown candidate {args.cand!r}")
    if args.tool_name not in SUPPORTED_TOOLS:
        raise ValueError(f"Unknown tool {args.tool_name!r}; expected one of {SUPPORTED_TOOLS}")
    stage_dir = Path(cand["stage_dir"])
    toolbox, _manifest, _prog_rep, _ep_dir = _build_toolbox_for_stage(stage_dir)
    parsed_args = json.loads(args.args_json) if args.args_json else {}
    if not isinstance(parsed_args, dict):
        raise ValueError("--args must decode to a JSON object")
    out = toolbox.dispatch_tool(args.tool_name, parsed_args)
    _stage_root, workspace_dir, control_dir = resolve_stage_layout(stage_dir)
    forbidden_literals = (
        str(stage_dir),
        cand.get("rel_stage_dir", ""),
        str(workspace_dir),
        str(control_dir),
    )
    return _scrub_strings(out, forbidden_literals)


def cmd_submit(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    root = Path(args.root).resolve()
    judge = args.judge
    if judge not in JUDGE_CONFIGS:
        raise ValueError(f"Invalid --judge {judge!r}")
    jmeta = JUDGE_CONFIGS[judge]
    key_doc = _load_private_key(root)
    cand = key_doc["candidates"].get(args.cand)
    if not cand:
        raise ValueError(f"Unknown candidate {args.cand!r}")
    stage_dir = Path(cand["stage_dir"])
    toolbox, _manifest, _prog_rep, _ep_dir = _build_toolbox_for_stage(stage_dir)

    raw_payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(raw_payload, dict):
        raise ValueError("Submitted JSON root must be an object")

    sub_cand_dir = root / "submissions" / judge / args.cand
    phase = args.phase

    if phase == "additional_assets":
        rows = raw_payload.get("additional_deliverable_classifications")
        if not isinstance(rows, list):
            raise ValueError("additional_assets submission must contain list 'additional_deliverable_classifications'")
        seen_keys: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Each entry in additional_deliverable_classifications must be an object")
            ek = str(row.get("entity_key") or "")
            parse_entity_key_str(ek)
            if ek in seen_keys:
                raise ValueError(f"Duplicate entity_key {ek!r}")
            seen_keys.add(ek)
            cat = row.get("classification")
            if cat is not None and cat not in ADDITIONAL_ASSET_CLASSES:
                raise ValueError(f"Invalid classification {cat!r}")
            rat = row.get("rationale")
            if not isinstance(rat, str) or not rat.strip():
                raise ValueError(f"Missing rationale for {ek!r}")
        dest = sub_cand_dir / "additional_assets.json"
        atomic_write_json(dest, raw_payload)
        return {"ok": True, "phase": phase, "cand_id": args.cand, "saved": str(dest)}, 0

    cand_manifest = json.loads((root / "packets" / args.cand / "manifest.json").read_text(encoding="utf-8"))
    valid_targets = {t["target_id"] for t in cand_manifest["targets"]}
    if args.target not in valid_targets:
        raise ValueError(f"Unknown target {args.target!r} for {args.cand}; valid={sorted(valid_targets)}")

    stage_a_report_parsed = None
    if phase == "stage_b":
        sa_path = sub_cand_dir / "stage_a" / f"{args.target}.json"
        if not sa_path.is_file():
            return {
                "ok": False,
                "error": f"Stage A submission missing at {sa_path}; submit valid Stage A first.",
            }, 1
        sa_raw = json.loads(sa_path.read_text(encoding="utf-8"))
        stage_a_report_parsed = parse_judge_report(
            sa_raw,
            target_id=args.target,
            judge_id=jmeta["judge_id"],
            judge_family=jmeta["judge_family"],
            stage="stage_a",
        )

    try:
        parsed = parse_judge_report(
            raw_payload,
            target_id=args.target,
            judge_id=jmeta["judge_id"],
            judge_family=jmeta["judge_family"],
            stage=phase,
            stage_a_initial_status=(stage_a_report_parsed.scientific_status if stage_a_report_parsed else ""),
            stage_a_initial_score=(stage_a_report_parsed.quality_score if stage_a_report_parsed else None),
        )
    except Exception as exc:
        return {"ok": False, "error": f"parse_judge_report failed: {type(exc).__name__}: {exc}"}, 1

    check = validate_judge_report_consistency(
        parsed,
        corpus_non_empty=toolbox.has_corpus_docs(),
        stage_a_report=stage_a_report_parsed,
    )
    if not check.ok and not args.allow_escalate:
        draft_dest = sub_cand_dir / phase / f"{args.target}.draft.json"
        atomic_write_json(draft_dest, raw_payload)
        return {
            "ok": False,
            "cand_id": args.cand,
            "target_id": args.target,
            "phase": phase,
            "issues": list(check.issues),
            "draft_saved": str(draft_dest),
        }, 1

    dest = sub_cand_dir / phase / f"{args.target}.json"
    atomic_write_json(dest, raw_payload)
    draft_path = sub_cand_dir / phase / f"{args.target}.draft.json"
    if draft_path.is_file():
        draft_path.unlink(missing_ok=True)
    return {
        "ok": True,
        "cand_id": args.cand,
        "target_id": args.target,
        "phase": phase,
        "quality_score": parsed.quality_score,
        "scientific_status": parsed.scientific_status,
        "consistency_ok": check.ok,
        "saved": str(dest),
    }, 0


def cmd_unlock_stage_b(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve()
    judge = args.judge
    if judge not in JUDGE_CONFIGS:
        raise ValueError(f"Invalid --judge {judge!r}")
    jmeta = JUDGE_CONFIGS[judge]
    key_doc = _load_private_key(root)
    cand = key_doc["candidates"].get(args.cand)
    if not cand:
        raise ValueError(f"Unknown candidate {args.cand!r}")

    sa_path = root / "submissions" / judge / args.cand / "stage_a" / f"{args.target}.json"
    if not sa_path.is_file():
        raise PermissionError(
            f"Stage A must be submitted and validated before unlocking Stage B reference ({sa_path} missing)."
        )
    sa_raw = json.loads(sa_path.read_text(encoding="utf-8"))
    stage_a_parsed = parse_judge_report(
        sa_raw,
        target_id=args.target,
        judge_id=jmeta["judge_id"],
        judge_family=jmeta["judge_family"],
        stage="stage_a",
    )
    toolbox, manifest, _prog_rep, ep_dir = _build_toolbox_for_stage(Path(cand["stage_dir"]))
    check = validate_judge_report_consistency(stage_a_parsed, corpus_non_empty=toolbox.has_corpus_docs())
    if not check.ok:
        raise PermissionError(f"Stage A submission has unresolved consistency issues: {list(check.issues)}")

    ref_doc = _load_episode_reference(ep_dir)
    if args.target not in ref_doc.get("targets", {}):
        raise ValueError(f"Target {args.target!r} not found in reference archive")
    target_ref = ref_doc["targets"][args.target]
    if str(target_ref.get("stage_id")) != str(manifest["stage_id"]):
        raise ValueError(f"Target {args.target!r} belongs to stage {target_ref.get('stage_id')}, not {manifest['stage_id']}")

    ref_payload = {
        "schema": "lci-bench.stage-b-reference-payload.v1",
        "cand_id": args.cand,
        "target_id": args.target,
        "anti_anchoring_rule": (
            "Use verified_facts / raw_source_disclosures for hard source cross-checking; NEVER treat "
            "non_exclusive_reference_instance or engineering proxy examples as the sole valid solution "
            "when alternative evidence-grounded suppliers, functional-unit scales, disclosed estimates, "
            "or multi-process topologies are valid."
        ),
        "independent_scientific_reference": target_ref,
    }
    unlock_out = root / "submissions" / judge / args.cand / "unlocked_stage_b" / f"{args.target}.json"
    atomic_write_json(unlock_out, ref_payload)
    return {
        "ok": True,
        "cand_id": args.cand,
        "target_id": args.target,
        "unlocked_file": str(unlock_out),
        "ref_payload": ref_payload,
    }


class FileReplayJudgeBackend:
    """Replay file-submitted blinded Stage A / Stage B judgments through evaluate_stage_run."""

    def __init__(
        self,
        *,
        judge_id: str,
        judge_family: str,
        cand_submission_dir: Path,
        cand_id: str,
    ) -> None:
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.cand_submission_dir = Path(cand_submission_dir)
        self.cand_id = cand_id
        self.pending_additional_assets: list[dict[str, Any]] | None = None
        self.calls_replayed = 0

    def telemetry_summary(self) -> dict[str, Any]:
        return {
            "judge_id": self.judge_id,
            "judge_family": self.judge_family,
            "model": f"replay:{self.judge_id}",
            "provider": "agy_orchestrator",
            "calls": self.calls_replayed,
            "tool_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "wall_time_seconds": 0.0,
        }

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        if stage_a_payload.get("evaluation_role") == "additional_assets":
            candidates = list(stage_a_payload.get("additional_candidates") or ())
            add_path = self.cand_submission_dir / "additional_assets.json"
            if add_path.is_file():
                self.calls_replayed += 1
                return json.loads(add_path.read_text(encoding="utf-8"))
            self.pending_additional_assets = candidates
            # Defer to pending classification (`classification: None`) while flagging pending work cleanly.
            return {
                "additional_deliverable_classifications": [
                    {
                        "entity_key": c["key"],
                        "classification": None,
                        "rationale": f"Pending additional_assets submission for {self.cand_id}.",
                        "equivalence_cluster_id": None,
                        "redundant_with_existing_or_peer": False,
                    }
                    for c in candidates
                ]
            }

        target_id = str(stage_a_payload.get("target_id") or "")
        path = self.cand_submission_dir / "stage_a" / f"{target_id}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing Stage A submission for {self.judge_id} / {self.cand_id} / {target_id}: {path}")
        self.calls_replayed += 1
        return json.loads(path.read_text(encoding="utf-8"))

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        target_id = str(independent_reference_payload.get("target_id") or stage_a_draft.get("target_id") or "")
        path = self.cand_submission_dir / "stage_b" / f"{target_id}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing Stage B submission for {self.judge_id} / {self.cand_id} / {target_id}: {path}")
        self.calls_replayed += 1
        return json.loads(path.read_text(encoding="utf-8"))


def _render_qce_markdown(rows: list[dict[str, Any]], pending_additional: list[dict[str, Any]]) -> str:
    lines = [
        "# 12-Run Blinded Dual-Judge Q–C–E Evaluation Summary",
        "",
        "> Judges: `Judge A = Gemini Neon` (`google_gemini`) & `Judge B = Opus 5.5` (`anthropic_claude`).",
        "",
        "| Stage | Config | Paradigm | Status | Primary Quality (Mean 0–3 / SVC) | Pillars (Corr / Grnd / Fit / StInt) | New Flows | Solver / Non-Reg | Disagreements / Judge C | Wall (min) | Tokens |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        q = r["qce"]["Q"]
        c = r["qce"]["C"]
        e = r["qce"]["E"]
        le = r.get("link_evaluation") or {}
        pil = q.get("pillar_mean_scores") or {}
        svc = c.get("svc_buildable_interval")
        if isinstance(svc, (list, tuple)) and len(svc) == 2:
            svc_str = f"[{svc[0]}/{svc[1]}]"
        elif isinstance(c.get("svc_min"), (int, float)):
            svc_str = f"[{c.get('svc_min'):.2f}, {c.get('svc_max'):.2f}]"
        else:
            svc_str = str(svc)
        mq = q.get("mean_quality_score_delivered")
        mq_str = f"{mq:.2f}" if isinstance(mq, (int, float)) else str(mq)
        if r.get("lci_link") == "construction_admission" and q.get("decision_accuracy") is not None:
            mq_str += f" (DecAcc={q['decision_accuracy']:.2f}, AbstF1={q.get('abstention_f1')})"
        st_int_val = pil.get("state_integrity", q.get("stage_state_integrity_score"))
        pil_vals = [
            pil.get("scientific_correctness"),
            pil.get("epistemic_groundedness"),
            pil.get("declared_use_fitness"),
            st_int_val,
        ]
        pil_str = "/".join(
            f"{v:.2f}" if isinstance(v, (int, float)) else str(v)
            for v in pil_vals
        )
        nr = r.get("non_regression_probe") or {}
        nr_str = (
            f"term_solv={le.get('numerically_solvable')} pin={nr.get('pinned_retained')}/{nr.get('pinned_total')}"
        )
        esc = r.get("dispute_count", 0)
        wall_m = e.get("wall_time_seconds")
        wall_str = f"{wall_m / 60.0:.1f}m" if isinstance(wall_m, (int, float)) else "—"
        tok = e.get("total_tokens")
        tok_str = f"{tok / 1e6:.2f}M" if isinstance(tok, (int, float)) else "—"
        lines.append(
            f"| `{r['episode_id']}/{r['stage_id']}` | `{r['config_label']}` | `{r['paradigm']}` | "
            f"{r['status_summary']} | {mq_str} / {svc_str} | {pil_str} | {r['flows_created_count']} | "
            f"{nr_str} | {esc} | {wall_str} | {tok_str} |"
        )
    if pending_additional:
        lines.extend(
            [
                "",
                "## Pending Additional-Asset Classifications",
                "",
                "The following candidates generated additional non-primary deliverables requiring `additional_assets.json` before extra-asset credit/pollution counts finalize:",
                "",
            ]
        )
        for p in pending_additional:
            lines.append(f"- `{p['cand_id']}` (`{p['episode_id']}/{p['stage_id']}`, `{p['config_label']}`): {p['candidate_keys']}")
    return "\n".join(lines) + "\n"


def cmd_aggregate(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.root).resolve()
    key_doc = _load_private_key(root)
    results: list[dict[str, Any]] = []
    pending_additional: list[dict[str, Any]] = []
    incomplete: list[dict[str, Any]] = []

    for cand_id, cand in sorted(key_doc["candidates"].items()):
        sub_a = root / "submissions" / "judge_a" / cand_id
        sub_b = root / "submissions" / "judge_b" / cand_id
        targets = [t["target_id"] for t in cand["targets"]]
        missing = [
            f"{jk}/{phase}/{tid}"
            for jk, sb in (("judge_a", sub_a), ("judge_b", sub_b))
            for phase in ("stage_a", "stage_b")
            for tid in targets
            if not (sb / phase / f"{tid}.json").is_file()
        ]
        if missing:
            incomplete.append({"cand_id": cand_id, "missing": missing})
            continue

        ja = FileReplayJudgeBackend(
            judge_id=JUDGE_CONFIGS["judge_a"]["judge_id"],
            judge_family=JUDGE_CONFIGS["judge_a"]["judge_family"],
            cand_submission_dir=sub_a,
            cand_id=cand_id,
        )
        jb = FileReplayJudgeBackend(
            judge_id=JUDGE_CONFIGS["judge_b"]["judge_id"],
            judge_family=JUDGE_CONFIGS["judge_b"]["judge_family"],
            cand_submission_dir=sub_b,
            cand_id=cand_id,
        )
        stage_dir = Path(cand["stage_dir"])
        summary = evaluate_stage_run(
            stage_dir=stage_dir,
            judge_a=ja,
            judge_b=jb,
            judge_c=None,
        )
        adj_path = stage_dir / ".bench_control" / "eval" / "judge_adjudications.json"
        adj_doc = json.loads(adj_path.read_text(encoding="utf-8"))
        disputes = [
            {
                "target_id": a["target_id"],
                "score_pair": a.get("score_pair"),
                "status_pair": a.get("status_pair"),
                "escalated_to_judge_c": a.get("escalated_to_judge_c"),
                "requires_expert_adjudication": a.get("requires_expert_adjudication"),
            }
            for a in adj_doc.get("adjudications", [])
            if a.get("escalated_to_judge_c") or a.get("requires_expert_adjudication")
        ]
        if ja.pending_additional_assets or jb.pending_additional_assets:
            cands = ja.pending_additional_assets or jb.pending_additional_assets or []
            pending_additional.append(
                {
                    "cand_id": cand_id,
                    "episode_id": cand["episode_id"],
                    "stage_id": cand["stage_id"],
                    "config_label": cand["config_label"],
                    "candidate_keys": [c["key"] for c in cands],
                    "candidates": cands,
                }
            )

        results.append(
            {
                "cand_id": cand_id,
                "episode_id": cand["episode_id"],
                "stage_id": cand["stage_id"],
                "config_label": cand["config_label"],
                "paradigm": cand["paradigm"],
                "lci_link": summary["lci_link"],
                "state_gate_ok": summary["state_gate_ok"],
                "flows_created_count": (summary["qce_scores"].get("delta_audit") or {}).get("counts", {}).get("created_total", 0)
                if False
                else (summary.get("link_evaluation") or {}).get("flows_created_count"),
                "status_summary": ", ".join(
                    f"{a['target_id']}:{a.get('final_status')}({a.get('final_quality_score')})"
                    for a in adj_doc.get("adjudications", [])
                    if a.get("evaluation_role") == "primary_requirement"
                ),
                "dispute_count": len(disputes),
                "disputes": disputes,
                "non_regression_probe": summary.get("non_regression_probe"),
                "link_evaluation": summary.get("link_evaluation"),
                "qce": summary["qce_scores"],
            }
        )

    # Read actual flow count reliably from programmatic_report delta_audit
    for r in results:
        stage_dir = Path(key_doc["candidates"][r["cand_id"]]["stage_dir"])
        pr = json.loads((stage_dir / ".bench_control" / "eval" / "programmatic_report.json").read_text(encoding="utf-8"))
        created = pr.get("delta_audit", {}).get("created_keys", [])
        r["flows_created_count"] = sum(1 for k in created if str(k).startswith("flow/"))

    order_cfg = {"A": 0, "B": 1, "G": 2}
    results.sort(key=lambda r: (r["episode_id"], r["stage_id"], order_cfg.get(r["config_label"], 9)))

    out_json = {
        "schema": "lci-bench.aggregate-qce-summary.v1",
        "evaluated_count": len(results),
        "incomplete_count": len(incomplete),
        "incomplete": incomplete,
        "pending_additional_assets": pending_additional,
        "results": results,
    }
    atomic_write_json(root / "aggregate_qce_summary.json", out_json)
    md_text = _render_qce_markdown(results, pending_additional)
    (root / "QCE_COMPARISON_SUMMARY.md").write_text(md_text, encoding="utf-8")
    return {
        "ok": len(incomplete) == 0,
        "evaluated_count": len(results),
        "incomplete_count": len(incomplete),
        "pending_additional_count": len(pending_additional),
        "summary_json": str(root / "aggregate_qce_summary.json"),
        "summary_md": str(root / "QCE_COMPARISON_SUMMARY.md"),
        "incomplete": incomplete,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Blinded Dual-Judge runner & file-replay aggregator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare", help="Create shuffled, strictly blinded packets & private key")
    p_prep.add_argument("--out-dir", required=True)
    p_prep.add_argument("--seed", type=int, default=20261212)
    p_prep.add_argument("--stage-dirs", nargs="*", default=None)

    p_list = sub.add_parser("list-tasks", help="List blinded candidates & judge completion status")
    p_list.add_argument("--root", required=True)
    p_list.add_argument("--judge", required=True, choices=sorted(JUDGE_CONFIGS))

    p_tool = sub.add_parser("tool", help="Run a read-only JudgeToolbox call for CAND-XX")
    p_tool.add_argument("--root", required=True)
    p_tool.add_argument("--cand", required=True)
    p_tool.add_argument("tool_name", choices=SUPPORTED_TOOLS)
    p_tool.add_argument("--args", dest="args_json", default="{}")

    p_sub = sub.add_parser("submit", help="Validate & persist a Judge submission")
    p_sub.add_argument("--root", required=True)
    p_sub.add_argument("--judge", required=True, choices=sorted(JUDGE_CONFIGS))
    p_sub.add_argument("--cand", required=True)
    p_sub.add_argument("--target", required=True)
    p_sub.add_argument("--phase", required=True, choices=("stage_a", "stage_b", "additional_assets"))
    p_sub.add_argument("--input", required=True)
    p_sub.add_argument("--allow-escalate", action="store_true")

    p_unlock = sub.add_parser("unlock-stage-b", help="Unlock Stage B reference ONLY after valid Stage A submission")
    p_unlock.add_argument("--root", required=True)
    p_unlock.add_argument("--judge", required=True, choices=sorted(JUDGE_CONFIGS))
    p_unlock.add_argument("--cand", required=True)
    p_unlock.add_argument("--target", required=True)

    p_agg = sub.add_parser("aggregate", help="Replay both Judges via evaluate_stage_run and produce Q-C-E tables")
    p_agg.add_argument("--root", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        print(json.dumps(cmd_prepare(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "list-tasks":
        print(json.dumps(cmd_list_tasks(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "tool":
        print(json.dumps(cmd_tool(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "submit":
        res, rc = cmd_submit(args)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return rc
    if args.cmd == "unlock-stage-b":
        print(json.dumps(cmd_unlock_stage_b(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "aggregate":
        res = cmd_aggregate(args)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
