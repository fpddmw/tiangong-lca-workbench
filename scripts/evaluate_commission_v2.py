#!/usr/bin/env python3
"""CLI for the v2 3-gate LCI Benchmark Evaluator, 6-item Rubric Validator, and Paired 2x2 Statistics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lci_bench.commission_v2 import (
    evaluate_commission_v2,
    paired_commission_analysis,
    render_paper_tables_markdown,
)
from lci_bench.rubric_cards import load_rubric_card, validate_rubric_card
from lci_bench.schemas import atomic_write_json
from lci_bench.work_orders import digest


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_raw_commission(path: Path | None) -> dict[str, Any] | str | None:
    if path is None:
        return None
    text = path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, (dict, str)):
            return parsed
    except ValueError:
        pass
    return text


def _load_provenance_jsonl(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            obj = json.loads(line)
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def _load_scorecards(path: Path) -> list[dict[str, Any]]:
    target = path.resolve()
    if target.is_file():
        data = _load_json(target)
        if isinstance(data, list):
            return [dict(x) for x in data]
        if isinstance(data, dict):
            if "scorecard" in data and isinstance(data["scorecard"], dict):
                return [dict(data["scorecard"])]
            return [dict(data)]
        raise ValueError(f"Expected JSON list or scorecard object in {target}")
    if target.is_dir():
        cards: list[dict[str, Any]] = []
        for fp in sorted(target.rglob("scorecard_v2.json")):
            if fp.is_file():
                cards.append(dict(_load_json(fp)))
        return cards
    raise FileNotFoundError(target)


def _cmd_validate_rubric(args: argparse.Namespace) -> int:
    raw_comm = _load_raw_commission(args.raw_commission)
    target = args.rubric.resolve()
    files = [target] if target.is_file() else sorted(p for p in target.rglob("*.json") if p.is_file())
    if not files:
        print(json.dumps({"ok": False, "error": f"No rubric JSON files found at {target}"}, ensure_ascii=False))
        return 1

    results: list[dict[str, Any]] = []
    all_ok = True
    for fp in files:
        try:
            card = _load_json(fp)
            res = validate_rubric_card(card, raw_commission=raw_comm, raise_on_error=False)
        except (OSError, ValueError) as exc:
            res = {"ok": False, "errors": [{"code": "load_error", "path": "$", "detail": str(exc)}], "rubric_sha256": None}
        if not res["ok"]:
            all_ok = False
        results.append({"file": fp.name, **res})

    payload = results[0] if len(results) == 1 and target.is_file() else {"ok": all_ok, "count": len(results), "results": results}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


def _cmd_evaluate(args: argparse.Namespace) -> int:
    out_dir = args.out.resolve()
    protected_inputs = [
        p.resolve()
        for p in (args.before, args.after, args.submission, args.sealed_evidence, args.corpus)
        if p is not None
    ]
    if any(out_dir.is_relative_to(inp) for inp in protected_inputs):
        raise ValueError("Evaluator --out directory must lie outside submission, database, and evidence directories.")

    raw_comm = _load_raw_commission(args.raw_commission)
    rubric = load_rubric_card(args.rubric.resolve(), raw_commission=raw_comm, validate=True)
    if raw_comm is None:
        raw_comm = dict(rubric["task_objective"])

    sub_dir = args.submission.resolve()
    manifest_path = sub_dir / "submission_manifest.json"
    handoff_path = sub_dir / "handoff.json"
    report_path = sub_dir / "report.md"
    calc_path = sub_dir / "calculation_notes.md"

    manifest = _load_json(manifest_path) if manifest_path.is_file() else None
    handoff = _load_json(handoff_path) if handoff_path.is_file() else None
    report = report_path.read_text(encoding="utf-8") if report_path.is_file() else ""
    calc_notes = calc_path.read_text(encoding="utf-8") if calc_path.is_file() else ""

    review = _load_json(args.review.resolve()) if args.review else None
    cost = _load_json(args.cost_json.resolve()) if args.cost_json else None
    prov_rows = _load_provenance_jsonl(args.provenance.resolve() if args.provenance else None)
    allowed_reviewer_families: list[str] | None = None
    if args.allowed_reviewer_families:
        allowed_reviewer_families = [
            tok.strip() for tok in str(args.allowed_reviewer_families).split(",") if tok.strip()
        ] or None

    result = evaluate_commission_v2(
        rubric=rubric,
        raw_commission=raw_comm,
        before=args.before.resolve(),
        after=args.after.resolve(),
        manifest=manifest,
        handoff=handoff,
        report=report,
        calculation_notes=calc_notes,
        sealed_evidence_dir=args.sealed_evidence.resolve() if args.sealed_evidence else None,
        workspace_dir=sub_dir,
        corpus_dir=args.corpus.resolve() if args.corpus else None,
        provenance_rows=prov_rows or None,
        authorized_modify_keys=args.authorized_modify,
        pinned_keys=args.pinned,
        review=review,
        author_family=args.author_family,
        panel=args.panel or None,
        allowed_reviewer_families=allowed_reviewer_families,
        cost=cost,
        arm=args.arm,
        execution_failed=args.execution_failed,
        runtime_infra_failure=args.runtime_infra_failure,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    materials_dir = out_dir / "review_materials"
    materials_dir.mkdir(parents=True, exist_ok=True)
    for sha, content in result["review_materials"].items():
        if digest(content) != sha:
            raise ValueError(f"Material content digest mismatch for {sha}")
        atomic_write_json(materials_dir / f"{sha}.json", content)

    atomic_write_json(out_dir / "review_packet_v2.json", result["review_packet"])
    atomic_write_json(out_dir / "scorecard_v2.json", result["scorecard"])
    atomic_write_json(
        out_dir / "evaluation_v2.json",
        {
            "schema": result["schema"],
            "gate1_engineering": result["gate1_engineering"],
            "gate2_scientific": result["gate2_scientific"],
            "gate3_use": result["gate3_use"],
            "scorecard": result["scorecard"],
        },
    )

    print(json.dumps(result["scorecard"], ensure_ascii=False, indent=2))
    return 0


def _cmd_pair(args: argparse.Namespace) -> int:
    generic_scores = _load_scorecards(args.generic)
    tiangong_scores = _load_scorecards(args.tiangong)
    paired = paired_commission_analysis(
        generic_scores,
        tiangong_scores,
        generic_label=args.generic_label,
        tiangong_label=args.tiangong_label,
    )
    md = render_paper_tables_markdown(paired)

    if args.out_json is not None:
        atomic_write_json(args.out_json.resolve(), paired)
    if args.out_md is not None:
        md_path = args.out_md.resolve()
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md, encoding="utf-8")

    if args.print_md:
        print(md, end="")
    else:
        print(json.dumps(paired, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-rubric", help="Validate a 6-item pre-frozen rubric card (or directory of cards).")
    p_val.add_argument("--rubric", type=Path, required=True, help="Path to rubric JSON file or directory.")
    p_val.add_argument("--raw-commission", type=Path, default=None, help="Optional raw original commission JSON/text.")
    p_val.set_defaults(func=_cmd_validate_rubric)

    p_eval = sub.add_parser("evaluate", help="Evaluate a single commission through all 3 gates and emit blinded packet.")
    p_eval.add_argument("--rubric", type=Path, required=True, help="Path to frozen 6-item rubric card JSON.")
    p_eval.add_argument("--before", type=Path, required=True, help="Path to before TIDAS DB directory.")
    p_eval.add_argument("--after", type=Path, required=True, help="Path to after TIDAS DB directory.")
    p_eval.add_argument("--submission", type=Path, required=True, help="Path to submission directory.")
    p_eval.add_argument("--out", type=Path, required=True, help="Output directory for evaluation_v2.json & blinded packet.")
    p_eval.add_argument("--sealed-evidence", type=Path, default=None, help="Optional sealed evidence bundle directory.")
    p_eval.add_argument("--corpus", type=Path, default=None, help="Optional original commission corpus directory.")
    p_eval.add_argument("--provenance", type=Path, default=None, help="Optional network provenance JSONL file.")
    p_eval.add_argument("--review", type=Path, default=None, help="Optional blinded Judge verdict JSON file.")
    p_eval.add_argument("--raw-commission", type=Path, default=None, help="Optional raw original commission file.")
    p_eval.add_argument("--author-family", default="openai", help="Author model family for cross-family judge guard.")
    p_eval.add_argument("--panel", action="append", default=[], help="Allowed independent reviewer ID(s).")
    p_eval.add_argument(
        "--allowed-reviewer-families",
        default=None,
        help="Optional comma-separated allowlist of independent reviewer model families (e.g. 'anthropic,google').",
    )
    p_eval.add_argument("--arm", default=None, help="Host-only arm label for scorecard (never enters Judge packet).")
    p_eval.add_argument("--cost-json", type=Path, default=None, help="Optional JSON file with cost telemetry fields.")
    p_eval.add_argument("--authorized-modify", action="append", default=[], help="Authorized pre-existing key(s) for modification.")
    p_eval.add_argument("--pinned", action="append", default=[], help="Pinned entity key(s).")
    p_eval.add_argument("--execution-failed", action="store_true", help="Mark attempt as execution failure.")
    p_eval.add_argument("--runtime-infra-failure", action="store_true", help="Mark attempt as runtime infrastructure failure.")
    p_eval.set_defaults(func=_cmd_evaluate)

    p_pair = sub.add_parser("pair", help="Compute paired 2x2 commission statistics and render Markdown paper tables.")
    p_pair.add_argument("--generic", type=Path, required=True, help="Generic-Native scorecard JSON list or directory.")
    p_pair.add_argument("--tiangong", type=Path, required=True, help="TianGong-Native scorecard JSON list or directory.")
    p_pair.add_argument("--out-json", type=Path, default=None, help="Optional path to save paired analysis JSON.")
    p_pair.add_argument("--out-md", type=Path, default=None, help="Optional path to save Markdown paper tables.")
    p_pair.add_argument("--generic-label", default="Generic-Native", help="Display name for baseline arm.")
    p_pair.add_argument("--tiangong-label", default="TianGong-Native", help="Display name for TianGong arm.")
    p_pair.add_argument("--print-md", action="store_true", help="Print rendered Markdown instead of JSON to stdout.")
    p_pair.set_defaults(func=_cmd_pair)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
