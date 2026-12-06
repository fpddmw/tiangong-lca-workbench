"""Validate the amended benchmark and enforce its per-capsule live calibration gate."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import unittest

from evaluate_capsule_v2 import read, score_static, score_reuse, split_lifecycle
from native_bench.live_runner_v2 import METHOD_FILES, ROOT, run
from native_bench.offline_lca_cli import atomically
from validate_v2_rework import assert_boundary_scope, assert_union, assert_writer, routine_check

OUT = ROOT / "out/v2_validity"
OLD = ROOT / "out/v2_campaign/archive_v20_schema_floor"
CAPS = ("c1_v2", "c2_v2")
TRACKS = ("A", "DB_Unified", "DB_Split")


def trial_id(capsule, method, track):
    return hashlib.sha256(f"{capsule}/{method}/{track}".encode()).hexdigest()[:20]


def load(path):
    return json.loads(path.read_bytes())


def inspect_phase(build):
    issues = Counter(k.split(":")[0] for values in build.get("issues", {}).values() for k in values)
    return {"VSCR_sci": build["VSCR_sci"], "Max_Sys_RE": build.get("Max_Sys_RE"),
            "issues": dict(issues), "structural_error": build.get("error")}


def offline():
    rows = []
    for row in load(OLD / "OVERNIGHT_PROGRESS.json")["runs"].values():
        if row["track"] != "A" or row["status"] != "completed":
            continue
        case = ROOT / "capsules_v2_heldout" / row["capsule"]
        contract = read(case / "private/v2_contract.json")
        contract["deliverable_units"] = {k: v["unit"] for k, v in contract["roles"].items()
                                         if k in {x for family in contract["demands"].values() for x in family}}
        report = OLD / "runs" / Path(row["telemetry"]).parent.name
        old = load(report / "report.json")["phases"]["build"]["metrics"]
        amended = score_static(contract, read(report / "build_submission.json"))
        rows.append({"capsule": row["capsule"], "method": row["method"],
                     "v20": inspect_phase(old), "v21": inspect_phase(amended)})
    if len(rows) != 42:
        raise RuntimeError(f"Expected 42 frozen Track A submissions, got {len(rows)}")
    import rescore_v2_dev
    rescore_v2_dev.main()
    legacy = load(OUT / "02_dev_v1_vs_v2_rescore.json")
    result = {"heldout_archive_runs": len(rows), "legacy_replay_runs": legacy["runs"], "api_cost_usd": 0,
              "archived_track_a": rows}
    atomically(OUT / "08_v21_offline_replay.json", result)
    return result


def dev(workers, calibration_tag, *, dry=False):
    base = OUT / ("v21_dev_dry" if dry else "v21_dev_live") / calibration_tag
    specifications = [(c, m, t) for t in TRACKS for c in CAPS for m in METHOD_FILES]

    def dispatch(spec):
        capsule, method, track = spec
        report = base / trial_id(*spec) / "report.json"
        case = ROOT / "capsules_v2_dev" / capsule
        if not dry:
            for revision in ("c2-freight-scope", "clarified-evidence"):
                candidate = OUT / "v21_dev_live" / revision / trial_id(*spec) / "report.json"
                if candidate.is_file() and load(candidate)["status"] == "completed":
                    report = candidate
        if report.is_file() and load(report)["status"] in ("completed", "dry_checked"):
            result = load(report)
        else:
            result = run(case, method, track, "Codex", 1, report, dry=dry)
        if result["status"] == "completed":
            result["calibration_receipt"] = str(report.relative_to(ROOT))
            contract = read(case / "private/v2_contract.json")
            submission = read(report.parent / "update_submission.json")
            if track == "A":
                authored = read(report.parent / "build_submission.json")
                prior = read(report.parent / "reuse_submission.json")
                result["phases"]["build"]["metrics"] = score_static(contract, authored)
                result["phases"]["reuse"]["metrics"] = score_reuse(contract, authored, prior)
            else:
                prior = read(case / "public_task/starting_databases" / (track + ".json"))
            result["phases"]["update"]["metrics"] = split_lifecycle(contract, prior, submission)
        return result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = []
        for future in as_completed([pool.submit(dispatch, spec) for spec in specifications]):
            result = future.result()
            results.append(result)
            print(result["capsule"], result["method"], result["track"], result["status"], flush=True)
    return results


def gate(results):
    receipts = {}
    schema_defect_codes = {"UNAUTHORIZED-SERIAL-STAGE", "BOUNDARY-MISSING", "BOUNDARY-UNSUPPORTED",
                           "REFERENCE-UNIT", "REGION-MISMATCH", "CYCLE-GATE"}
    for capsule in CAPS:
        observed = [r for r in results if r["capsule"] == capsule and r["status"] == "completed"]
        builds, lifecycle, review = {}, [], {}
        for r in observed:
            if r["track"] != "A":
                continue
            build = r["phases"]["build"]["metrics"]
            if not r.get("mechanism_complete", False):
                review[r["method"]] = {"mechanism_complete": False}
                continue
            builds[r["method"]] = build["VSCR_sci"]
            if not build["VSCR_sci"]:
                diagnostics = inspect_phase(build)
                if schema_defect_codes & diagnostics["issues"].keys() or diagnostics["structural_error"]:
                    diagnostics["review"] = "Check public schema disclosure and distinguish malformed submissions from schema ambiguity."
                    review[r["method"]] = diagnostics
            reuse = r["phases"]["reuse"]["metrics"]
            update = r["phases"]["update"]["metrics"]
            if reuse.get("Reuse_Pass") is True and (update.get("Update_Recall") or 0) >= .5 and (
                    update.get("Pin_Preservation") or 0) >= .5:
                lifecycle.append(r["method"])
        matched = {(r["method"], r["track"]) for r in observed if r.get("mechanism_complete")}
        passed = (len(matched) == len(METHOD_FILES) * len(TRACKS) and len(builds) == len(METHOD_FILES)
                  and max(builds.values()) >= .65 and min(builds.values()) < .95 and bool(lifecycle))
        receipts[capsule] = {"passed": bool(passed), "build_scores": builds, "lifecycle_qualifiers": lifecycle,
                             "schema_review": review, "complete_method_track_cells": len(matched)}
    return {"passed": all(r["passed"] for r in receipts.values()), "capsules": receipts}


def report_validity(receipt, replay, results):
    rescued = sum(x["v20"]["VSCR_sci"] == 0 < x["v21"]["VSCR_sci"] for x in replay["archived_track_a"])
    verdict = receipt["dev_calibration"]
    lines = ["# Benchmark v2.1 validity report", "",
             f"Automated fixtures passed {receipt['tests'] - receipt['failures']}/{receipt['tests']}.",
             f"Offline audit replayed {replay['heldout_archive_runs']} archived Track A builds "
             f"and {replay['legacy_replay_runs']} v1-format submissions. "
             f"The amended evaluator moved {rescued} archived builds above zero without editing any submission.", "",
             "The v1-format replay uses the archived scientific contract and compatibility adapter.", "",
             f"Hard live verification {'passed' if verdict['passed'] else 'is not yet satisfied'}. "
             "Independent blind scoring is pending asynchronously.", "",
             "| Dev capsule | Full-role cells | Highest build closure | Lowest build closure | Lifecycle qualifiers |",
             "|---|---:|---:|---:|---|"]
    for capsule, checked in verdict["capsules"].items():
        scores = list(checked["build_scores"].values())
        lines.append(f"| {capsule} | {checked['complete_method_track_cells']}/21 | "
                     f"{max(scores, default=0):.3f} | {min(scores, default=0):.3f} | "
                     f"{', '.join(checked['lifecycle_qualifiers']) or 'None'} |")
    lines += ["", "## Native Track A outcomes", "",
              "| Capsule | Method | Closure | Reuse | Update recall | Pins |",
              "|---|---|---:|---|---:|---:|"]
    for r in sorted(results, key=lambda row: (row["capsule"], row["method"], row["track"])):
        if r["track"] != "A" or r["status"] != "completed":
            continue
        build, reuse, update = (r["phases"][x]["metrics"] for x in ("build", "reuse", "update"))
        lines.append(f"| {r['capsule']} | {r['method']} | {build['VSCR_sci']:.3f} | "
                     f"{reuse.get('Reuse_Pass')} | {update.get('Update_Recall')} | {update.get('Pin_Preservation')} |")
    priced = [r["cost_usd"] for r in results if r.get("cost_usd") is not None]
    lines += ["", f"Recorded Dev calibration subtotal ${sum(priced):.6f} at local reference rates, "
              f"with {len(results)-len(priced)} unpriced trials and zero Claude sessions.", "",
              "The 36-item blind pack is scoped to targeted construct validity. Held-Out selection and v2.1 admission require the documented SHA-256 freeze."]
    (OUT / "06_BENCHMARK_V2_VALIDITY_REPORT.md").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=8, choices=range(1, 9))
    parser.add_argument("--tag", default="schema21")
    parser.add_argument("--offline-only", action="store_true")
    args = parser.parse_args()
    tests = unittest.defaultTestLoader.loadTestsFromName("test_v2_validity")
    results = unittest.TextTestRunner(verbosity=1).run(tests)
    if not results.wasSuccessful():
        return 2
    replay = offline()
    print("Replayed", replay["heldout_archive_runs"], "amended and", replay["legacy_replay_runs"], "legacy trials", flush=True)
    if args.offline_only:
        return 0
    assert_union()
    assert_writer()
    assert_boundary_scope()
    routines = routine_check()
    dry = dev(args.workers, args.tag, dry=True)
    if any(r["status"] != "dry_checked" for r in dry):
        return 2
    live = dev(args.workers, args.tag)
    verdict = gate(live)
    if any(s["model"] != "gpt-6.2-sol" or s["host"] != "Codex" for r in live for phase in r["phases"].values()
           for s in phase.get("sessions", [])) or any(r.get("claude_sessions", 0) for r in live):
        raise RuntimeError("Dev telemetry violates the pinned model profile")
    receipt = {"protocol": "2.1", "tests": results.testsRun, "failures": 0,
               "mechanism_dry_checks": {"routine": len(routines), "coupled": len(dry)},
               "offline_replay_counts": {"heldout": replay["heldout_archive_runs"], "legacy": replay["legacy_replay_runs"]},
               "dev_calibration": verdict, "calibration_tag": args.tag,
               "executed_utc": datetime.now(timezone.utc).isoformat()}
    atomically(OUT / "04_automated_validity.json", receipt)
    atomically(OUT / "08_v21_live_calibration.json", {"tag": args.tag, "checks": verdict, "runs": live})
    report_validity(receipt, replay, live)
    print(json.dumps(verdict, indent=2), flush=True)
    return 0 if verdict["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
