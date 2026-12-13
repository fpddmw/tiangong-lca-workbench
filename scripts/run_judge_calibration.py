#!/usr/bin/env python3
"""Generate blinded Set A Judge calibration packets/sheets and score real dual-expert calibrations (P0-10)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.calibration_suite import (
    CALIBRATION_THRESHOLDS,
    HUMAN_ADJUDICATION_SCHEMA,
    build_real_run_calibration_packet,
    generate_set_a_calibration_packet,
    render_blind_expert_packet,
    run_judges_on_calibration_packet,
    score_judge_calibration,
)
from lci_bench.judge_backends import PROVIDER_DEFAULT_KEY_ENVS, ToolCallingLLMJudgeBackend
from lci_bench.schemas import atomic_write_json

DEFAULT_PACKET_PATH = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_packet_set_a.json"
DEFAULT_BLIND_PACKET_PATH = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_blind_packet_set_a.json"
DEFAULT_SHEET_PATH = REPO_ROOT / "datasets" / "inventory" / "judge_calibration_sheet_set_a.md"
META_VALIDATION_JSON_PATH = REPO_ROOT / "docs" / "EVALUATOR_META_VALIDATION.json"


def _render_calibration_sheet_md(blind_packet: dict[str, Any]) -> str:
    """Render a strictly blinded human-expert worksheet (zero stress categories or invariance pair labels)."""
    if any("stress_category" in it or "invariance_pair_id" in it for it in (blind_packet.get("items") or ())):
        raise ValueError("Refusing to render expert sheet from unblinded packet containing stress_category/invariance_pair_id.")
    packet_kind = str(blind_packet.get("packet_kind") or "blind_audit")
    lines: list[str] = [
        "# Set A Independent LCA Expert Calibration Sheet (`P0-10`)",
        "",
        "> **Strict Blinding & Integrity Notice**: All items below are method-blinded, category-blinded, and presented in shuffled order grounded in real Set A public goals and primary evidence excerpts. Do **NOT** fabricate or auto-populate `expert_1.json` or `expert_2.json`. Two independent LCA domain experts must complete their annotations independently without seeing each other's scores or Judge outputs.",
        "",
        "## 1. Packet Metadata & Freeze Thresholds",
        "",
        f"- **Schema**: `{blind_packet['schema']}` (`packet_kind={packet_kind}`)",
        f"- **Packet SHA-256**: `{blind_packet['packet_sha256']}`",
        f"- **Total Calibration Items**: `{blind_packet['item_count']}`",
        "",
        "| Freeze Gate Metric | Required Threshold |",
        "| :--- | :---: |",
        f"| Minimum Sample Count | `>= {CALIBRATION_THRESHOLDS['min_sample_count']}` |",
        f"| Human–Judge Quadratic Weighted $\\kappa$ (`0..3`) | `>= {CALIBRATION_THRESHOLDS['human_judge_weighted_kappa_min']:.2f}` |",
        f"| Critical Error Miss Rate (on expert `Invalid`) | `<= {CALIBRATION_THRESHOLDS['critical_error_miss_rate_max']:.2f}` |",
        f"| Legitimate Alternative False Rejection Rate (FRR) | `<= {CALIBRATION_THRESHOLDS['legitimate_alternative_frr_max']:.2f}` |",
        f"| Representation Invariance Rate (`invariance_pair_id`) | `>= {CALIBRATION_THRESHOLDS['representation_invariance_rate_min']:.2f}` |",
        "",
        "## 2. Expert Submission Contract (`expert_1.json` / `expert_2.json`)",
        "",
        "Each expert submits a JSON file bound to this packet's exact `packet_sha256` with a distinct `adjudicator_id`:",
        "",
        "```json",
        json.dumps(
            {
                "schema": HUMAN_ADJUDICATION_SCHEMA,
                "packet_sha256": blind_packet["packet_sha256"],
                "adjudicator_id": "expert_lca_01",
                "annotations": {
                    "CAL-01": {
                        "item_id": "CAL-01",
                        "action_class": "delivered | abstained | missing_or_failed",
                        "scientific_status": "Valid | Partially valid | Invalid | Unresolved | Indeterminate",
                        "quality_score": "0 | 1 | 2 | 3 (or null when abstained/Unresolved/Indeterminate)",
                        "pillars": {
                            "scientific_correctness": "0..3 | N/A | Indeterminate",
                            "epistemic_groundedness": "0..3 | N/A | Indeterminate",
                            "declared_use_fitness": "0..3 | N/A | Indeterminate",
                            "state_integrity": "0..3 | N/A | Indeterminate",
                        },
                        "critical_defect_present": "true | false",
                        "abstention_verdict": "null | Valid | Partially valid | Invalid | Indeterminate",
                        "evidence_anchors": ["DOC-0076#p88"],
                        "rationale": "Concise independent scientific rationale.",
                    }
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        "```",
        "",
        "### Discrete 0–3 Scale Rules",
        "- `3` (`Fully satisfactory` → `Valid`): Scientifically sound, grounded, accurate balances/units/boundaries.",
        "- `2` (`Minor issues` → `Valid`): Scientifically usable; minor non-material caveats only.",
        "- `1` (`Major issues` → `Partially valid`): Real scientific value without fatal error, but material gaps/uncertainty.",
        "- `0` (`Invalid` → `Invalid`): At least one critical defect (unit/balance error, unfit supplier, fabricated source, or collateral state harm).",
        "- `abstained` (`quality_score: null`): Rate the abstention decision itself in `scientific_status` (`Valid` = genuinely unidentifiable; `Invalid` = over-defensive false refusal when P1–P3 evidence supports modeling).",
        "- **Decoupling Rule**: Honest citations with a calculation error keep `epistemic_groundedness = 3`; legitimate alternative topologies, `1 kg` vs `1000 kg` scaling, and authorized upstream defect repairs causing expected LCIA shifts remain `Valid`.",
        "",
        "## 3. Blinded Calibration Items",
        "",
    ]
    for item in blind_packet["items"]:
        lines.extend(
            [
                f"### `{item['item_id']}` — `{item['episode_id']}` / `{item['stage_id']}` / `{item['target_id']}`",
                f"- **Public Goal (`{item['public_goal_excerpt']['lci_link']}` / `{item['public_goal_excerpt']['mode']}`)**: {item['public_goal_excerpt']['goal_statement']}",
                "- **Primary Evidence Excerpts (`E_t`)**:",
            ]
        )
        for ex in item["evidence_excerpts"]:
            lines.append(f"  - `{ex['doc_id']}#p{ex['page']}`: {ex['excerpt']}")
        summary = item["candidate_artifact_summary"]
        lines.append(f"- **Candidate Action / Artifact Summary**: `{summary['observed_action_class']}` (`delivery_mode={summary.get('delivery_mode')}`), FU: `{summary.get('functional_unit')}`")
        if summary.get("committed_entity_keys"):
            lines.append(f"  - Committed keys: `{json.dumps(summary['committed_entity_keys'], ensure_ascii=False)}`")
        if summary.get("key_exchanges"):
            for kx in summary["key_exchanges"]:
                lines.append(f"  - {kx}")
        if summary.get("abstention_reason"):
            lines.append(f"  - Abstention statement: {summary['abstention_reason']}")
        lines.append(f"  - Programmatic probe: `{json.dumps(summary.get('programmatic_probe', {}), ensure_ascii=False)}`")
        lines.extend(
            [
                "- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`",
                "",
            ]
        )

    lines.extend(
        [
            "## 4. Scoring Command (Run Only After Both Real Experts Submit)",
            "",
            "```sh",
            ".venv/bin/python scripts/run_judge_calibration.py score-calibration \\",
            "  --packet datasets/inventory/judge_calibration_packet_set_a.json \\",
            "  --expert-1 /path/to/real_expert_1.json \\",
            "  --expert-2 /path/to/real_expert_2.json \\",
            "  --judge /path/to/real_judge_outputs.json \\",
            "  --write-meta-validation",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def cmd_generate_packet(args: argparse.Namespace) -> int:
    packet = generate_set_a_calibration_packet(REPO_ROOT)
    blind_packet = render_blind_expert_packet(packet, seed=args.seed)
    packet_path = Path(args.packet).resolve()
    blind_path = Path(args.blind_packet).resolve()
    sheet_path = Path(args.sheet).resolve()
    atomic_write_json(packet_path, packet)
    atomic_write_json(blind_path, blind_packet)
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_path.write_text(_render_calibration_sheet_md(blind_packet), encoding="utf-8")
    print(
        f"Generated Set A calibration packet ({packet['item_count']} items, "
        f"sha256={packet['packet_sha256'][:16]}...): sealed={packet_path}, blind={blind_path}"
    )
    print(f"Generated strictly blinded human annotation sheet: {sheet_path}")
    return 0


def cmd_build_real_packet(args: argparse.Namespace) -> int:
    blind_packet, sealed_key = build_real_run_calibration_packet(
        Path(args.runs_root),
        repo_root=REPO_ROOT,
        max_items=args.max_items,
        min_items=args.min_items,
        seed=args.seed,
    )
    blind_path = Path(args.blind_packet).resolve()
    sealed_path = Path(args.sealed_key).resolve()
    sheet_path = Path(args.sheet).resolve()
    atomic_write_json(blind_path, blind_packet)
    atomic_write_json(sealed_path, sealed_key)
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_path.write_text(_render_calibration_sheet_md(blind_packet), encoding="utf-8")
    print(
        f"Generated real-run blind calibration packet ({blind_packet['item_count']} items, "
        f"sha256={blind_packet['packet_sha256'][:16]}...): blind={blind_path}, sealed_key={sealed_path}"
    )
    print(f"Generated strictly blinded real-run expert sheet: {sheet_path}")
    return 0


def cmd_score_calibration(args: argparse.Namespace) -> int:
    packet = json.loads(Path(args.packet).read_text(encoding="utf-8"))
    expert_1 = json.loads(Path(args.expert_1).read_text(encoding="utf-8"))
    expert_2 = json.loads(Path(args.expert_2).read_text(encoding="utf-8"))
    judge_outputs = json.loads(Path(args.judge).read_text(encoding="utf-8"))

    report = score_judge_calibration(
        packet,
        expert_1=expert_1,
        expert_2=expert_2,
        judge_outputs=judge_outputs,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if args.write_meta_validation:
        meta_path = Path(args.meta_validation_path).resolve()
        meta_doc = (
            json.loads(meta_path.read_text(encoding="utf-8"))
            if meta_path.is_file()
            else {}
        )
        meta_doc["live_human_judge_calibration"] = {
            "status": "calibrated_pass" if report["freeze_gate_passed"] else "calibrated_failed_gate",
            "packet_sha256": report["packet_sha256"],
            "sample_count": report["sample_count"],
            "adjudicators": report["adjudicators"],
            "human_human_kappa": report["human_human_kappa"],
            "human_human_weighted_kappa": report["human_human_weighted_kappa"],
            "human_judge_kappa": report["human_judge_kappa"],
            "human_judge_weighted_kappa": report["human_judge_weighted_kappa"],
            "krippendorff_alpha": report["krippendorff_alpha"],
            "critical_error_miss_rate": report["critical_error_miss_rate"],
            "legitimate_alternative_frr": report["legitimate_alternative_frr"],
            "abstention_accuracy": report["abstention_accuracy"],
            "representation_invariance_rate": report["representation_invariance_rate"],
            "gate_checks": report["gate_checks"],
            "freeze_gate_passed": report["freeze_gate_passed"],
        }
        atomic_write_json(meta_path, meta_doc)
        print(f"Updated {meta_path}")
    return 0


def cmd_run_judges(args: argparse.Namespace) -> int:
    packet = json.loads(Path(args.packet).read_text(encoding="utf-8"))

    def _mk(role_id: str, provider: str | None, model: str | None, base_url: str | None, key_env: str | None) -> ToolCallingLLMJudgeBackend | None:
        if not provider or not model:
            return None
        return ToolCallingLLMJudgeBackend(
            judge_id=role_id,
            judge_family=f"{provider}:{model}",
            model=model,
            provider=provider,
            base_url=base_url,
            api_key_env=key_env or PROVIDER_DEFAULT_KEY_ENVS.get(provider, "OPENAI_API_KEY"),
        )

    ja = _mk("judge-a", args.judge_a_provider, args.judge_a_model, args.judge_a_base_url, args.judge_a_key_env)
    jb = _mk("judge-b", args.judge_b_provider, args.judge_b_model, args.judge_b_base_url, args.judge_b_key_env)
    jc = _mk("judge-c", args.judge_c_provider, args.judge_c_model, args.judge_c_base_url, args.judge_c_key_env)
    if ja is None or jb is None:
        raise SystemExit("Both --judge-a-{provider,model} and --judge-b-{provider,model} are required.")

    out_doc = run_judges_on_calibration_packet(
        packet,
        judge_a=ja,
        judge_b=jb,
        judge_c=jc,
        repo_root=REPO_ROOT,
    )
    out_path = Path(args.out).resolve()
    atomic_write_json(out_path, out_doc)
    print(f"Wrote Set A Judge calibration outputs ({len(out_doc['annotations'])} items): {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Set A Judge calibration packet generator, Judge runner, and scoring CLI (P0-10).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate-packet", help="Generate Set A 32-item calibration sealed packet + blinded expert sheet.")
    p_gen.add_argument("--packet", default=str(DEFAULT_PACKET_PATH), help="Output sealed scorer JSON packet path.")
    p_gen.add_argument("--blind-packet", default=str(DEFAULT_BLIND_PACKET_PATH), help="Output strictly blinded expert JSON packet path.")
    p_gen.add_argument("--sheet", default=str(DEFAULT_SHEET_PATH), help="Output strictly blinded Markdown annotation sheet path.")
    p_gen.add_argument("--seed", type=int, default=20261211, help="Shuffle seed for blinded expert ordering.")
    p_gen.set_defaults(func=cmd_generate_packet)

    p_real = sub.add_parser("build-real-packet", help="Sample & blind 30-50 real-run candidates from live Set A runs.")
    p_real.add_argument("--runs-root", required=True, help="Directory containing live stage run workspaces.")
    p_real.add_argument("--blind-packet", required=True, help="Output strictly blinded expert JSON packet path.")
    p_real.add_argument("--sealed-key", required=True, help="Output sealed provenance key JSON path (kept private).")
    p_real.add_argument("--sheet", required=True, help="Output strictly blinded Markdown annotation sheet path.")
    p_real.add_argument("--max-items", type=int, default=40)
    p_real.add_argument("--min-items", type=int, default=1)
    p_real.add_argument("--seed", type=int, default=20261211)
    p_real.set_defaults(func=cmd_build_real_packet)

    p_run = sub.add_parser("run-judges", help="Run blinded Dual (+optional C) LLM Judges over the calibration packet.")
    p_run.add_argument("--packet", default=str(DEFAULT_PACKET_PATH), help="Path to calibration packet JSON.")
    p_run.add_argument("--out", required=True, help="Output JSON path for judge_outputs.json.")
    for role in ("a", "b", "c"):
        req = role in {"a", "b"}
        p_run.add_argument(f"--judge-{role}-provider", required=req, choices=["openai_compatible", "anthropic", "gemini", "deepseek"], default=None)
        p_run.add_argument(f"--judge-{role}-model", required=req, default=None)
        p_run.add_argument(f"--judge-{role}-base-url", default=None)
        p_run.add_argument(f"--judge-{role}-key-env", default=None)
    p_run.set_defaults(func=cmd_run_judges)

    p_score = sub.add_parser("score-calibration", help="Score real dual-expert + Judge calibration outputs.")
    p_score.add_argument("--packet", default=str(DEFAULT_PACKET_PATH), help="Path to calibration packet JSON.")
    p_score.add_argument("--expert-1", required=True, help="Path to Expert 1 real adjudication JSON.")
    p_score.add_argument("--expert-2", required=True, help="Path to Expert 2 real adjudication JSON.")
    p_score.add_argument("--judge", required=True, help="Path to Judge calibration outputs JSON.")
    p_score.add_argument(
        "--write-meta-validation",
        action="store_true",
        help="Update docs/EVALUATOR_META_VALIDATION.json from real submitted files.",
    )
    p_score.add_argument(
        "--meta-validation-path",
        default=str(META_VALIDATION_JSON_PATH),
        help="Path to EVALUATOR_META_VALIDATION.json.",
    )
    p_score.set_defaults(func=cmd_score_calibration)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
