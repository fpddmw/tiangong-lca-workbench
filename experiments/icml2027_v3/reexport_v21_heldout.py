"""Re-export the exposed H1–H6 task views only after the v2.1 freeze."""

import shutil

from build_v2_heldout import install
from evaluate_capsule_v2 import read
from native_bench.offline_lca_cli import atomically
from run_v2_overnight_campaign import HELDOUT, IDS, MANIFEST, OUT, ROOT, digest, stamp, tree, verify_freeze
from v21_public_schema import publish


def reexport(key):
    verify_freeze()
    if key not in IDS[:6]:
        raise ValueError("Only the archived six capsules can be re-exported")
    if (HELDOUT / key).exists():
        return HELDOUT / key
    old = ROOT / "capsules_v2_heldout" / key
    previous = read(old / "snapshot_manifest.json")
    if tree(old, exclude=("snapshot_manifest.json",)) != previous["files"]:
        raise ValueError(f"Archived {key} snapshot changed")
    destination = OUT / "heldout_candidates/v21_reexports" / key
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(old, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns("snapshot_manifest.json"))
    contract_file = destination / "private/v2_contract.json"
    spec = read(contract_file)
    if key == "H6" and not spec.get("gaps"):
        for phase in ("build", "reuse", "update"):
            plan_path = destination / "public_task/inputs" / (phase + ".json")
            plan = read(plan_path)
            if phase == "build":
                plan["request"] = plan["request"].replace("Specify the measured printing boundary and avoid double-counting preheat.",
                                                         "Use the documented meter scope and count preheat at most once.")
            plan["boundary_disclosure"] = ("No checkpoint declaration is required. Keep the documented measured "
                                            "printing energy scope and exclusions in any explanation.")
            atomically(plan_path, plan)
    publish(destination, spec)
    selection_path = destination / "private/selection.json"
    selection = read(selection_path)
    selection.update(protocol_freeze_sha256=digest(MANIFEST), selected_utc=stamp(),
                     prior_solver_exposure=True, source_snapshot_v20=digest(old / "snapshot_manifest.json"))
    atomically(selection_path, selection)
    return install(destination, key)


if __name__ == "__main__":
    for id in IDS[:6]:
        print(reexport(id))
