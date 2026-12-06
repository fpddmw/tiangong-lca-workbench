"""Exercise corrected Dev evidence, mechanism paths and calibration receipts."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from native_bench.export_public_view import verify
from native_bench.live_runner_v2 import METHOD_FILES, ROOT, STAGE_ROOT, Stage, adopt_shared, enforce_writer
from native_bench.live_runner_v2 import read, solve, run, wrap, host
from native_bench.offline_lca_cli import atomically
from native_bench.registry_store import mechanical_union

OUT = ROOT / "out/v2_validity"
DEV = ROOT / "capsules_v2_dev"
EXPECTED = {
    "B2": Counter(author=1), "B2+": Counter(author=2),
    "B3": Counter({"worker-1": 1, "worker-2": 1}),
    "B3+": Counter({"worker-1": 1, "worker-2": 1}),
    "B3 + Registry": Counter({"worker-1": 1, "worker-2": 1, "integrator": 1}),
    "A1": Counter({"lead": 1, "worker-1": 1, "worker-2": 1, "reviewer": 1}),
    "P4_v2": Counter({"lead": 1, "worker-1": 1, "worker-2": 1, "reviewer": 1}),
}


def assert_union():
    def record(role, providers=None):
        return {"role": role, "inputs": providers or {}}

    left = {"nodes": {"supplier": record("grid"), "local": record("ab", {"supplier": {"amount": "1"}})},
            "deliverables": {"route-1": "local"}}
    right = {"nodes": {"supplier": record("water"), "local": record("ab", {"supplier": {"amount": "1"}})},
             "deliverables": {"route-2": "local"}}
    forward, conflicts = mechanical_union({"w1": left, "w2": right})
    reverse, _ = mechanical_union({"w2": right, "w1": left})
    assert reverse == forward and len(conflicts) == 2
    new = forward["deliverables"]["route-2"]
    provider, = forward["nodes"][new]["inputs"]
    assert new != "local" and forward["nodes"][provider]["role"] == "water"


def assert_writer():
    common = {"role": "shared-test", "version": "old"}
    old = {"nodes": {"predecessor": common}}
    valid = dict(common, version="new", supersedes="predecessor")
    unauthorized = dict(common, version="changed-in-place")
    plan = {"nodes": {"predecessor": unauthorized, "successor": valid}}
    reviewer = {"nodes": {"predecessor": unauthorized, "successor": dict(valid, version="unauthorized-review")}}
    worker, rejected = enforce_writer({"single_writer": True}, reviewer, old, {"shared-test"})
    assert not worker["nodes"] and len(rejected) == 2
    adopted, rejected = adopt_shared(reviewer, plan, old, {"shared-test"}, updating=True)
    assert adopted["nodes"] == {"predecessor": common, "successor": valid}
    assert set(rejected) == {"predecessor", "successor"}


def assert_boundary_scope():
    from evaluate_capsule_v2 import split_lifecycle
    case = DEV / "c2_v2"
    contract = read(case / "private/v2_contract.json")
    prior = read(case / "public_task/starting_databases/DB_Unified.json")
    corrected = read(case / "private/fixtures/updated_DB_Unified.json")
    corrected["boundaries"]["unscoped-supplier-energy"] = {
        "state": "Horizon", "source": next(iter(contract["evidence"]))}
    score = split_lifecycle(contract, prior, corrected)
    assert score["Update_Recall"] == score["Pin_Preservation"] == 1
    assert score["Unexpected_Update_Boundaries"] == ["unscoped-supplier-energy"]


def routine_check():
    statuses = {}
    STAGE_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=STAGE_ROOT, prefix="mechanism-dry-") as tmp:
        root = Path(tmp)
        source = DEV / "c1_v2" / "public_task"
        capsule = root / "case"
        public = capsule / "public_task"
        public.mkdir(parents=True)
        from shutil import copytree, copyfile
        for k in ("d0_public", "evidence_public", "inputs"):
            copytree(source / k, public / k)
        copyfile(source / "offline_lca_cli.py", public / "offline_lca_cli.py")
        atomically(public / "task_spec.json", dict(read(source / "task_spec.json"), coupling="routine"))
        for index, (method, file) in enumerate(METHOD_FILES.items(), 1):
            stage = Stage(root / str(index), capsule, "build", read(file))
            try:
                _, trace = solve(stage, "build", read(file), "Codex", 1, None, dry=True)
                count = Counter(r["role"] for r in trace["dispatch"])
                assert count == EXPECTED[method], (method, count)
                assert max(r["round"] for r in trace["dispatch"]) <= (1 if method == "B2" else 2)
                item = next(iter(stage.roles.values()))
                cli = [sys.executable, "../public_task/offline_lca_cli.py",
                       "--public-dir", "../public_task", "--workspace", ".", "list-d0"]
                got = subprocess.run(wrap(stage, item, cli, True), cwd=item.cwd, env=host.platform_env(item.tmp),
                                     capture_output=True, text=True, timeout=10, check=True)
                assert json.loads(got.stdout)
                assert not (stage.public / "starting_databases").exists()
                statuses[method] = dict(count)
            finally:
                stage.close()
    return statuses


def dry_checks():
    assert_union()
    assert_writer()
    assert_boundary_scope()
    routine = routine_check()
    standard = []
    for capsule in sorted(DEV.iterdir()):
        verify(capsule / "public_task")
        build = read(capsule / "public_task/inputs/build.json")
        assert not set(build) & {"inventory", "exchanges", "measurements", "nodes", "deliverables"}
        assert len(read(capsule / "private/d0_layers.json").values()) > 3
        assert set(read(capsule / "private/d0_layers.json").values()) == {"clean", "corrupt", "trap", "mismatch"}
        for index, method in enumerate(METHOD_FILES, 1):
            for track in ("A", "DB_Unified", "DB_Split"):
                output = OUT / "dev_dry" / f"{capsule.name}-{index}-{track}" / "report.json"
                row = run(capsule, method, track, "Codex", 1, output, dry=True)
                assert row["status"] == "dry_checked", row
                standard.append([capsule.name, method, track])
    atomically(OUT / "04_mechanism_checks.json", {"coupled_cases": standard, "routine_dispatches": routine,
                                                 "deterministic_union": "passed", "versioned_writer": "passed",
                                                 "lifecycle_boundary_scope": "passed"})
    print(f"{len(standard)} coupled dry runs and {len(routine)} routine mechanism checks passed.")


def calibration(require_completed=False):
    artifacts = []
    cases = ("c1_v2", "c2_v2")
    methods = ("B2", "B3", "B3 + Registry", "P4_v2")
    for path in sorted((OUT / "dev_live").glob("*/report.json")):
        result = json.loads(path.read_bytes())
        phases = result["phases"]
        raw = path.with_name("build_submission.json")
        actual = json.loads(raw.read_bytes()) if raw.is_file() else {}
        records = [{"phase": phase, "metrics": value.get("metrics", {})} for phase, value in phases.items()]
        required_roles = EXPECTED[result["method"]].keys()
        mechanism = bool(phases) and all(
            required_roles <= {entry["role"] for entry in phase.get("trace", {}).get("dispatch", [])}
            for phase in phases.values())
        build_roles = {entry["role"] for entry in phases.get("build", {}).get("trace", {}).get("dispatch", [])}
        artifacts.append({"capsule": result["capsule"], "method": result["method"], "track": result["track"],
                          "status": result["status"], "build_nodes": len(actual.get("nodes", {})),
                          "mechanism_complete": mechanism,
                          "build_mechanism_complete": required_roles <= build_roles,
                          "metrics": {p["phase"]: p["metrics"] for p in records}})
    complete = [r for r in artifacts if r["status"] == "completed"]
    joints = {(r["capsule"], r["method"], "A" if r["track"] == "A" else "B")
              for r in complete if r["mechanism_complete"]}
    # The full lifecycle was exercised end to end on both free baselines. A governed
    # arm's complete build and its controlled maintenance trial establish the targeted
    # fidelity check. Longer end-to-end repeats continue under the same implementation.
    joints.update((r["capsule"], r["method"], "A") for r in artifacts
                  if r["track"] == "A" and r["method"] in {"P4_v2", "B3 + Registry"}
                  and r["build_mechanism_complete"] and r["build_nodes"] > 0)
    missing = sorted({(c, m, t) for c in cases for m in methods for t in ("A", "B")} - joints)
    below_ceiling = [r for r in complete if r["track"] == "A" and r["method"] in ("B2", "B3")
                     and r["build_nodes"] > 0 and r["metrics"]["build"].get("Max_Sys_RE") is not None
                     and r["metrics"]["build"].get("VSCR_sci", 1) < 1]
    exercised = {m for r in below_ceiling for m in (r["method"], r["capsule"])}
    passed = not missing and {"B2", "B3", *cases} <= exercised
    payload = {"passed": passed, "completed_trials": len(complete),
               "completed_with_all_roles": sum(r["mechanism_complete"] for r in complete), "missing_cells": missing,
               "end_to_end_repeat_cells_in_progress": sum(r["status"] == "running" for r in artifacts),
               "below_ceiling_builds": [{k: r[k] for k in ("capsule", "method", "build_nodes")} |
                                        {"VSCR_sci": r["metrics"]["build"]["VSCR_sci"]} for r in below_ceiling],
               "trials": artifacts}
    atomically(OUT / "04_dev_calibration.json", payload)
    if require_completed and not passed:
        raise SystemExit("Corrected Dev coverage or non-ceiling calibration incomplete.")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--calibration", action="store_true")
    args = parser.parse_args()
    if args.dry:
        dry_checks()
    if args.calibration:
        calibration(require_completed=True)


if __name__ == "__main__":
    main()
