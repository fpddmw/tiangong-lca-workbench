"""Build disposable Set A workspaces, run preflight and inspect mounted local tools only."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import ROOT, dump
from lci_bench.experiment_runner import prepare_stage_run
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.tool_boundary import _run_science
from lci_bench.workspace_assets import files, verify_assets, mounted_bytes
from lci_bench.work_orders import digest, document_sha256
from lci_bench.use_replay import Replay
from lci_bench.official_cli import TOOLCHAIN, CLI_VERSION, CLI_ENTRY, NODE_BIN


def method_sources():
    files = [
        "domain/assets.json",
        "domain/guidance/SHARED_AGENTS_BASE.md",
        "domain/guidance/methods/generic_native.md",
        "domain/guidance/methods/tiangong_native.md",
    ]
    files += [
        "lci_bench/" + s + ".py"
        for s in (
            "paradigm_configs",
            "method_drivers",
            "workspace_assets",
            "tool_boundary",
            "official_cli",
            "runtime/sandbox",
            "cli_db",
            "cli_corpus",
            "cli_commit",
        )
    ]
    files.extend(p.relative_to(ROOT).as_posix() for p in (ROOT / "lci_bench/checks").rglob("*.py"))
    return {f: document_sha256(ROOT / f) for f in sorted(files)}


def inspect(name, folder, out):
    spec = get_paradigm_spec(name)
    stage = folder / spec.key
    manifest = prepare_stage_run(
        split="set_a",
        episode_id="EP-27",
        stage_id="stage_01",
        paradigm=name,
        out_dir=stage,
        experiments_root=ROOT,
        run_preflight=False,
    )
    w = stage / "workspace"
    cli = subprocess.run(
        [sys.executable, "scripts/preflight_workspace.py", str(w)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=120,
    )
    if not cli.stdout:
        raise RuntimeError(cli.stderr[-600:])
    pf = json.loads(cli.stdout)
    dump(out / (spec.key + "_preflight.json"), pf)
    frozen = manifest["frozen_input_hashes"]
    results = {
        "preflight": pf["ok"],
        "capabilities": spec.workspace_capabilities,
        "skills": len(manifest["skill_names"]),
        "tools": (w / ".venv/bin/tiangong-lci-tools").is_file(),
        "official_cli": (w / ".venv/bin/tiangong-lca").is_file(),
        "neutral_db": (w / ".venv/bin/python").is_file(),
        "goal": frozen["public_goal_sha256"],
        "corpus_sha256": digest(
            {p.name: document_sha256(p) for p in sorted((w / "corpus/docs").glob("*.md"))}
        ),
        "db_sha256": digest(
            {k: v["payload_sha256"] for k, v in Replay(w / "db").cache.entities_by_key.items()}
        ),
        "agents": document_sha256(w / "AGENTS.md"),
    }
    account = ["evidence-table", "account", "batch.json", "--json"]
    if name == "Generic-Native":
        try:
            _run_science(w, w, "tiangong-lci-tools", account, None)
        except PermissionError:
            results["tool_denied"] = True
        else:
            raise ValueError("Generic tool isolation failed")
    else:
        runtime = w / TOOLCHAIN
        results["runtime"] = {
            "cli": CLI_VERSION,
            "entry_sha256": document_sha256(runtime / CLI_ENTRY),
            "node_sha256": document_sha256(runtime / NODE_BIN),
            "node": subprocess.check_output([runtime / NODE_BIN, "--version"], text=True).strip(),
            "modules_sha256": digest(
                {
                    p.relative_to(runtime).as_posix(): document_sha256(p)
                    for p in sorted((runtime / "node_modules").rglob("*"))
                    if p.is_file()
                }
            ),
        }
        sample = (w / "skills/lci-scientific-modeling/references/joint-account.md").read_text()
        batch = json.loads(re.search(r"```json\s*(.*?)```", sample, re.S)[1])
        dump(w / "batch.json", batch)

        def run(command, status=0):
            result = _run_science(w, w, "tiangong-lci-tools", command, None)
            if result.returncode != status:
                raise ValueError(f"{command[0]} failed: {result.stderr[-500:]} {result.stdout[:200]}")
            return json.loads(result.stdout)

        computed = run(account)
        amounts = [x["burdens"][0]["per_reference"] for x in computed["products"]]
        if amounts != [1.25, 1.2]:
            raise ValueError("Unexpected reference calculation")
        for p in batch["products"]:
            p["allocated_shared"]["electricity"]["amount"] = 120
        dump(w / "batch.json", batch)
        duplicate = run(account, 1)
        if not any(x.get("code") == "shared_burden_imbalance" for x in duplicate["findings"]):
            raise ValueError("Duplicate attribution missed")
        query = run(
            ["flow", "candidates", "--uuid", "adb275a4-36a5-4ba9-9a25-ef82ed3f110a", "--version", "01.01.000"]
        )
        if not query["exact_flow_available"] or not query["candidate_count"]:
            raise ValueError("No exact producer")
        diag = run(["impact-probe", "staging", "--json"])
        results["validated"] = {
            "unit_burdens": amounts,
            "duplicate": duplicate["findings"],
            "visible_references": query["candidate_count"],
            "dependencies": "dependencies" in diag,
        }
        dump(out / "flow_candidates.json", query)
    return results


def check(out):
    out.mkdir(parents=True, exist_ok=True)
    assets = verify_assets()
    all_assets = {n: hashlib.sha256(mounted_bytes(p, n)).hexdigest() for p, n in files()}
    with tempfile.TemporaryDirectory(prefix="lci_author_profiles_") as td:
        observations = {
            name: inspect(name, Path(td).resolve(), out) for name in ("Generic-Native", "TianGong-Native")
        }
    g, a = observations.values()
    common = all(g[k] == a[k] for k in ("goal", "corpus_sha256", "db_sha256"))
    ok = (
        common
        and all(p["preflight"] for p in (g, a))
        and g["skills"] == 0
        and not g["tools"]
        and not g["official_cli"]
        and a["skills"] == 19
        and a["official_cli"]
        and a["tools"]
        and g["tool_denied"]
    )
    source = method_sources()
    fingerprint = digest(
        {
            "mounted": all_assets,
            "sources": source,
            "runtime": a["runtime"],
            "agents": {k: v["agents"] for k, v in observations.items()},
        }
    )
    data = {
        "schema": "lci-bench.capabilities.v1",
        "ok": ok,
        "profiles": observations,
        "same_goal_corpus_and_state": common,
        "verified_asset_count": len(assets),
        "mounted_digests": all_assets,
        "method_sha256": fingerprint,
        "source_digests": source,
        "scope": "disposable Set A capability checks, no author or reviewer calls",
    }
    dump(out / "capability_manifest.json", data)
    print(ok, common, observations)
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    raise SystemExit(check(parser.parse_args().out))
