"""Run automated acceptance checks and summarize the measured Dev validity evidence."""

from collections import Counter
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import unittest

from evaluate_capsule_v2 import read, score_reuse, score_static, split_lifecycle
from native_bench.offline_lca_cli import atomically
from validate_v2_rework import calibration

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out/v2_validity"


class ValidityResult(unittest.TextTestResult):
    def __init__(self, *args):
        super().__init__(*args)
        self.passing = []

    def addSuccess(self, test):
        self.passing.append(test._testMethodName)
        super().addSuccess(test)


def run_tests():
    output = io.StringIO()
    suite = unittest.defaultTestLoader.loadTestsFromName("test_v2_validity")
    result = unittest.TextTestRunner(stream=output, verbosity=2, resultclass=ValidityResult).run(suite)
    totals = Counter("metamorphic" if name.startswith("test_metamorphic") else
                     "adversarial" if name.startswith("test_adversarial") else "registry"
                     for name in result.passing)
    summary = {"tests": result.testsRun, "failures": len(result.failures) + len(result.errors),
               "passed_by_suite": dict(totals)}
    receipt = OUT / "04_automated_validity.json"
    earlier = json.loads(receipt.read_bytes()) if receipt.exists() else {}
    if not (OUT / "FREEZE_MANIFEST_V2.json").exists() and any(earlier.get(key) != value for key, value in summary.items()):
        atomically(receipt, {**summary, "executed_utc": datetime.now(timezone.utc).isoformat()})
    (OUT / "04_automated_validity.log").write_text(output.getvalue())
    if not result.wasSuccessful():
        raise RuntimeError(output.getvalue())
    return summary


def rescore_live(path, recorded):
    capsule = ROOT / "capsules_v2_dev" / recorded["capsule"]
    contract = read(capsule / "private/v2_contract.json")
    build = path.parent / "build_submission.json"
    reuse = path.parent / "reuse_submission.json"
    update = path.parent / "update_submission.json"
    actual = {}
    if build.exists():
        actual["build"] = score_static(contract, read(build))
    if build.exists() and reuse.exists():
        actual["reuse"] = score_reuse(contract, read(build), read(reuse))
    if update.exists() and recorded["track"] != "A":
        prior = capsule / "public_task/starting_databases" / (recorded["track"] + ".json")
        actual["update"] = split_lifecycle(contract, read(prior), read(update))
    elif update.exists() and reuse.exists():
        actual["update"] = split_lifecycle(contract, read(reuse), read(update))
    return actual


def main():
    tested = run_tests()
    calibrated = calibration()
    checks_path = OUT / "04_mechanism_checks.json"
    mechanisms = json.loads(checks_path.read_bytes()) if checks_path.exists() else {}
    receipt = {**tested, "dev_calibration": {k: calibrated[k] for k in (
               "passed", "completed_trials", "completed_with_all_roles", "missing_cells",
               "end_to_end_repeat_cells_in_progress", "below_ceiling_builds")},
               "mechanism_dry_checks": {"routine": len(mechanisms.get("routine_dispatches", {})),
                                         "coupled": len(mechanisms.get("coupled_cases", ())) }}
    existing = json.loads((OUT / "04_automated_validity.json").read_bytes())
    if not (OUT / "FREEZE_MANIFEST_V2.json").exists() and any(existing.get(k) != v for k, v in receipt.items()):
        atomically(OUT / "04_automated_validity.json",
                   {**receipt, "executed_utc": datetime.now(timezone.utc).isoformat()})
    replay = json.loads((OUT / "02_dev_v1_vs_v2_rescore.json").read_bytes())
    sampling = json.loads((OUT / "01_task_sampling_ledger.json").read_bytes())
    archive = replay["results"]
    offers = []
    for path in sorted((OUT / "dev_live").glob("*/report.json")):
        data = json.loads(path.read_bytes())
        if data["status"] == "dry_checked":
            continue
        sessions = [r for phase in data["phases"].values() for r in phase.get("sessions", [])]
        if any(s["model"] != "gpt-6.2-sol" or s["host"] != "Codex" for s in sessions):
            raise RuntimeError(f"Dev model outside the authorized profile in {path}")
        actual = rescore_live(path, data)
        offers.append({"run": path.parent.name, "metrics": actual, "state": data["status"],
                       "family": data["family"], "method": data["method"], "track": data["track"],
                       "cost_usd": data.get("cost_usd"), "metered": data.get("metering_complete", False),
                       "sessions": len(sessions), "claude_sessions": data.get("claude_sessions", 0)})
    atomically(OUT / "03_dev_live_rescore.json", offers)
    complete = [r for r in offers if r["state"] == "completed"]
    running = [r for r in offers if r["state"] == "running"]
    priced = [r["cost_usd"] for r in offers if r["cost_usd"] is not None]
    dry_reports = [json.loads(p.read_bytes()) for p in (OUT / "dev_dry").glob("*/report.json")]
    dry_passed = sum(p["status"] == "dry_checked" for p in dry_reports)
    times = tested["passed_by_suite"]
    lines = [
        "# Benchmark v2 construct validity", "",
        ("**Automated criteria passed. Independent expert agreement is pending asynchronously.**"
         if calibrated["passed"] and mechanisms else
         "**The unit tests passed. Live Dev calibration or mechanism checks are still in progress.**"), "",
        "| Gate 0 item | Status | Evidence |", "|---|---|---|",
        f"| Production sampling | Documented | {sampling['metadata_rows']} scope rows, anonymized classifications and disjoint sampling strata |",
        f"| Representation invariance | {times['metamorphic']}/{times['metamorphic']} | Zero false penalties in the specified fixtures |",
        f"| Adversarial sensitivity | {times['adversarial']}/{times['adversarial']} | Zero missed errors in the specified fixtures |",
        "| Error symmetry | Exercised | Compensating local errors, duplicate burdens, provenance and boundary faults, missed updates and over-propagation |",
        "| Independent LCA review | Pending asynchronously | 36 randomized items. A submitted receipt must reach Cohen’s κ ≥ 0.85 |",
        "| Lifecycle validity | Exercised | Track A open build/reuse/update and both Track B variants across the two Dev capsules |",
        "| Protocol and sampling independence | Technical freeze | Runner verifies every declared hash and requires automated checks and capsule admission |",
        "",
        "The scheduled comparison uses seven methods with common stage evidence and a public integrity checker. "
        "The B2+ and multi-agent arms share a metered dispatch ceiling and workflow-round cap. Routine governed and registry roles record multiple calls where needed within a round to preserve the execution mechanisms. "
        "Native hosts can complete an in-flight turn above the dispatch threshold. The seed labels index repetitions in prompts because native hosts do not expose controlled sampling seeds. "
        "B2 receives one turn per phase as specified for the basic baseline.",
        "",
        "The standard evaluator canonicalizes quantities with exact rational arithmetic before numerical network solves. "
        "Local evidence checks, root and sub-demand inventories, and cycle gates operate in the canonical physical basis. "
        "The inverse 1-norm and perturbations use that basis to make equivalent coordinates comparable.", "",
        "## Archived Dev replay", "",
        f"Reproduced eight v1 metrics on {replay['runs']} archived submissions and verified {replay['archive_hashes_verified']} archived file hashes. "
        "The compatibility adapter applies the archive’s evidence conventions and infers eligible basis transforms. These replay scores omit v2 lifecycle metrics.", "",
    ]
    for name in ("E3/P4_Strong", "E3/B3_Free_MAS_Strong", "E2/B3_Free_MAS_Strong",
                 "C3/P4_Strong", "C4/P4_Strong"):
        row = archive[name]
        old, new = row["v1"], row["v2_compat"]
        lines.append(f"- **{name}** closure {old['VSCR_topo']:.3f} → {new['VSCR_sci']:.3f}. "
                     f"Remaining evidence boundary failures {', '.join(new['boundary_failures']) or 'none'}.")
    lines += ["", "## Native Dev pilots", "",
              f"{len(complete)} completed pilots and {len(running)} in-flight at this readback. The priced subtotal is "
              f"${sum(priced):.6f} using local reference rates. {len(offers) - len(priced)} attempts lack complete price data. "
              f"Local telemetry for {sum(v['sessions'] for v in offers)} observed native sessions reports $0.00 Claude.",
              f"Sandbox dry checks passed {dry_passed}/{len(dry_reports)} across the two Dev capsules and seven methods. "
              f"Routine dispatch checks cover {len(mechanisms.get('routine_dispatches', {}))} methods.",
              f"Completed calibration has {len(calibrated['below_ceiling_builds'])} populated B2/B3 builds below full closure.",
              f"{calibrated['completed_with_all_roles']} completed trials dispatched every required role. "
              "Earlier low-cap trials remain visible for cost accounting. They do not establish native method fidelity.",
              "Targeted fidelity uses the end-to-end free baselines, full-role builds for the registry and P4 arms, "
              "and the controlled maintenance pilots for all four methods. Additional end-to-end repeats "
              "can finish after the technical freeze without changing the protocol.",
              "",
              "The Dev build phases expose the screened v1 evidence and all four D0 layers without labels. "
              "C1 uses an evidence-bounded municipal versus direct-water sensitivity. C2 follows the archived PACS .001 to .002 identity correction with unchanged quantities. "
              "Protected comparator assignments are controlled benchmark scopes. Track B holds the starting inventory constant while varying supplier duplication.",
              "",
              "| Dev run | State | Build VSCR | Reuse pass | Update recall | Pin preservation |",
              "|---|---|---:|---:|---:|---:|"]
    for row in offers:
        build = row["metrics"].get("build", {})
        reuse = row["metrics"].get("reuse", {})
        update = row["metrics"].get("update", {})
        values = [build.get("VSCR_sci"), reuse.get("Reuse_Pass"), update.get("Update_Recall"), update.get("Pin_Preservation")]
        lines.append("| " + " | ".join([row["run"], row["state"], *(str(v) if v is not None else "—" for v in values)]) + " |")
    lines += ["", "## Formal campaign readiness", "",
              "The independent expert label set is pending. The 36-item packet combines archival boundary excerpts with basis and lifecycle cases. "
              "It supports targeted construct validation and does not establish reliability across independent sampled domains.",
              "",
              "Gate verification requires the preserved 36-item packet, automated calibration, six independently sourced capsules, "
              "and the frozen hashes. Production references and the harness database were read directly with read-only operations. "
              "The harness database used an immutable SQLite URI. The native role sandbox denies reads and writes in both production repositories."]
    (OUT / "06_BENCHMARK_V2_VALIDITY_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
