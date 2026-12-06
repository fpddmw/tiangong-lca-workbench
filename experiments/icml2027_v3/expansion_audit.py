"""Verify capsule contents and compare archived scores without rewriting the archived runs."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from native_bench.offline_lca_cli import atomically

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
AUDIT = OUT / "expansion_audit"
CAPS = {
    "C1": "capsule_v1",
    "C2": "capsules/c2_shanghai_waterworks/capsule_v1",
    "C3": "capsules/c3_pv_supply_chain",
    "C4": "capsules/c4_electronics_recycling",
    "C5": "capsules/c5_urban_water",
    "E1": "capsules/e1_process_steam",
    "E2": "capsules/e2_straw_film",
    "E3": "capsules/e3_scrap_steel",
}
METRICS = (
    "VSCR_topo",
    "VSCR_wt",
    "L1_pass_rate",
    "Action-Macro-F1",
    "SDR",
    "HFR",
    "Max_Sys_RE",
    "Max_SubDemand_RE",
)
BASE = {"C1": "pilot_suite_v1", "C2": "c2_waterworks_v2"}
MODELS = {"Codex": "gpt-6.2-sol", "DSH": "deepseek-v41-1M", "Devin": "swe-2-high"}


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(folder):
    records = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlink in staged inputs: {path}")
        if path.is_file():
            records.append([path.relative_to(folder).as_posix(), digest(path)])
    return hashlib.sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest()


def checked(*args):
    return subprocess.check_output([sys.executable, *map(str, args)], cwd=ROOT, text=True)


def verify_archive():
    before = read(AUDIT / "archive_before.json")
    for path, d in before.items():
        if digest(ROOT / path) != d:
            raise ValueError("Changed archived result " + path)
    return len(before)


def verify_models():
    records = []
    for path in (OUT / "live_runs").glob("*/*/telemetry.json"):
        for r in read(path).get("sessions", []):
            if r["model"] != MODELS[r["host"]]:
                raise ValueError(f"Unexpected model in {path}")
            if r["host"] == "Devin" and r.get("devin_prompts_submitted", r.get("turn_count")):
                config = r.get("model_readback") or {}
                selected = config.get("model")
                if (
                    selected not in {"swe-2-medium", "swe-2-high", "swe-2-max"}
                    or config.get("thought_level", selected.rsplit("-", 1)[-1]) != "high"
                    or config.get("speed", "standard") != "standard"
                ):
                    raise ValueError(f"Unverified effective Devin model in {path}")
            records.append((r["host"], r["model"]))
    return {
        "telemetry_sessions": len(records),
        "profiles": sorted(set(records)),
        "claude_sessions": 0,
        "claude_cost_usd": 0,
        "basis": "Model identities in local session telemetry, independent billing statement unavailable.",
    }


def gates():
    results = {}
    for key, rel in CAPS.items():
        cap = ROOT / rel
        manifest = cap / "input_snapshot_manifest.json"
        frozen = cap / "frozen_inputs" if (cap / "frozen_inputs").is_dir() else cap.parent / "frozen_inputs"
        if not frozen.exists():
            raise ValueError("Missing snapshot")
        snapshot = read(manifest)
        entries = snapshot.get("files") or [snapshot["blueprint"], *snapshot["htam_files"]]
        for r in entries:
            name = r["path"].removeprefix(snapshot.get("scm_root", "") + "/")
            p = frozen / name
            if (
                not p.is_file()
                or p.resolve() != p
                or not p.resolve().is_relative_to(frozen)
                or digest(p) != r["sha256"]
            ):
                raise ValueError(f"Snapshot mismatch {key}/{name}")
        if any(p.is_symlink() for p in cap.rglob("*")):
            raise ValueError(f"Symlink {key}")
        result = checked("evaluate_capsule.py", "--capsule", cap, "--self-test").splitlines()[0]
        views = ROOT / "work_views/expansion" / key
        audit = json.loads(
            checked(
                "native_bench/export_public_view.py", "--capsule", cap, "--out-dir", views, "--verify-no-leak"
            )
        )
        results[key] = {
            "capsule": rel,
            "file_count": sum(p.is_file() for p in cap.rglob("*")),
            "manifest": str(manifest.relative_to(ROOT)),
            "snapshot_files": len(entries),
            "self_test": result,
            **audit,
        }
        results[key]["public_sha256"] = tree_digest(views / "public_task")
        print(key, result, audit, flush=True)
    regression = {}
    expected = {
        "C1": {
            "P4_Strong": 0.933,
            "B2_Single_Strong": 0.633,
            "B3_Free_MAS_Strong": 0.100,
            "P4_Hetero_v11": 0.367,
        },
        "C2": {"P4_Strong": 0.908, "B2_Single_Strong": 0.677, "B3_Free_MAS_Strong": 0.477},
    }
    for key, configs in expected.items():
        for name, display in configs.items():
            folder = OUT / "live_runs" / BASE[key] / name
            report = json.loads(
                checked(
                    "evaluate_capsule.py",
                    "--capsule",
                    ROOT / CAPS[key],
                    "--submission",
                    folder / "submission.json",
                    "--open-eval",
                )
            )
            archived = read(
                folder
                / (
                    "metrics_open_v12.json"
                    if (folder / "metrics_open_v12.json").is_file()
                    else "metrics_open.json"
                )
            )
            row = {m: report[m] for m in METRICS}
            if (
                row != {m: archived[m] for m in METRICS}
                or round(row["VSCR_topo"], 3) != display
                or (name == "P4_Hetero_v11" and row["SDR"] != 1)
            ):
                raise ValueError(
                    f"Archive rescore mismatch {key} {name}: {row} versus {archived['VSCR_topo']}"
                )
            regression[key + "/" + name] = row
    from verify_expansion_sources import verify as verify_anchors

    anchors = verify_anchors()
    atomically(AUDIT / "physical_anchor_checks.json", anchors)
    for key, rows in anchors.items():
        results[key]["independent_source_checks"] = len(rows)
        cap = ROOT / CAPS[key]
        extract = ROOT / "work_views/expansion" / key / "public_task/evidence_public/extracts"
        for source in (cap / "evidence_pool/excerpts").glob("*.md"):
            if source.read_text().strip() != (extract / source.name).read_text().strip():
                raise ValueError(f"Source observations lost in public export: {key}/{source.name}")
    result = {
        "inventory": results,
        "rescored_baselines": regression,
        "archive_files_verified": verify_archive(),
        "models": verify_models(),
    }
    atomically(AUDIT / "gates.json", result)
    return result


if __name__ == "__main__":
    gates()
