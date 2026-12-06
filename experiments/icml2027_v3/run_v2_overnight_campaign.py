"""Freeze the v2 protocol, verify formal admission, and execute resumable waves."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
from math import isfinite
import re
from statistics import mean, stdev
import sys

from evaluate_capsule_v2 import read, score_static, score_reuse, split_lifecycle
from native_bench.live_runner_v2 import METHOD_FILES, ROOT, run
from native_bench.offline_lca_cli import atomically

VALIDITY = ROOT / "out/v2_validity"
OUT = ROOT / "out/v2_campaign"
HELDOUT = ROOT / "capsules_v21_heldout"
MANIFEST = VALIDITY / "FREEZE_MANIFEST_V21.json"
PLAN = (
    "evaluate_capsule_v2.py", "native_bench/live_runner_v2.py", "native_bench/registry_store.py",
    "native_bench/v2_public_check.py", "run_v2_overnight_campaign.py", "test_v2_validity.py",
    "native_bench/live_runner.py", "native_bench/host_drivers.py", "native_bench/export_public_view.py",
    "native_bench/offline_lca_cli.py", "native_bench/assembly_precheck.py",
    "native_bench/run_matrix.py", "native_bench/review_bridge.py", "native_bench/sandbox_guard.py",
    "build_v2_blind_audit.py", "build_v2_dev_capsules.py", "audit_v2_sampling.py", "rescore_v2_dev.py",
    "out/v2_validity/01_task_sampling_ledger.json", "out/v2_validity/02_dev_v1_vs_v2_rescore.json",
    "out/v2_validity/05_private_rater_key.json", "out/v2_validity/05_human_blind_audit_pack/review_items.json",
    "out/v2_validity/04_automated_validity.json", "v2_contract.schema.json", "report_v2_validity.py",
    "out/v2_validity/07_HELDOUT_PROTOCOL.md", "expansion_audit.py",
    "out/v2_validity/04_CHANGELOG_TOY_TO_REAL_V2.md", "native_bench/v2_d0.py",
    "native_bench/v2_offline_entry.py", "validate_v2_rework.py", "build_v2_heldout.py",
    "audit_v2_heldout_candidates.py", "validate_v21_calibration.py", "lci_dimensions.py",
    "v21_public_schema.py", "reexport_v21_heldout.py", "out/v2_validity/08_PROTOCOL_AMENDMENT_V21.md",
    "out/v2_validity/08_v21_offline_replay.json", "out/v2_validity/08_v21_live_calibration.json",
    "out/v2_validity/05_human_blind_audit_pack/score_sheet.csv",
    *(f"capsules_v2_dev/{key}/{rel}" for key in ("c1_v2", "c2_v2") for rel in (
        "public_task/task_spec.json", "public_task/inputs/build.json", "public_task/inputs/reuse.json",
        "public_task/inputs/update.json", "private/v2_contract.json")),
    "out/v2_campaign/archive_v20_schema_floor/FREEZE_MANIFEST_V2.json",
    "out/FINAL_EXPANSION_SUMMARY.json", "capsule_v1/input_snapshot_manifest.json",
    "capsules/c2_shanghai_waterworks/capsule_v1/input_snapshot_manifest.json",
)
FREEZE_FILES = {*PLAN, *(p.relative_to(ROOT).as_posix() for p in METHOD_FILES.values())}
ACTIVE_METRICS = {
    "build": ("VSCR_sci", "L1_adm", "Max_Sys_RE", "Max_SubDemand_RE", "Log10_Err",
              "Provenance_Pass", "HFR", "Corrupt_Leak_Rate", "SDR", "Duplicate_Factor"),
    "reuse": ("Reuse_Pass", "Reuse_Sys_RE", "Inc_Cost_Ratio"),
    "update": ("Update_Recall", "Pin_Preservation", "Over_Update_Blast_Rate", "Post_Update_Drift",
               "Explicit_Successor_Lineage", "Unexpected_Update_Boundary_Count"),
}
IDS = tuple(f"H{i}" for i in range(1, 9))
COUPLED = ("H1", "H2", "H3", "H4", "H7", "H8")
SELECTION = dict(zip(IDS, (
    ("internal", "coupled"), ("internal", "coupled"), ("external", "coupled"), ("external", "coupled"),
    ("internal", "routine"), ("external", "routine"), ("internal", "coupled"), ("external", "coupled"),
)))


class GateBlocked(RuntimeError):
    pass


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doi(value):
    match = re.search(r"10\.\d{4,9}/[^\s?#]+", value.casefold())
    return None if match is None else match.group()


def tree(folder, *, exclude=()):
    if not folder.is_dir() or folder.is_symlink():
        raise GateBlocked(f"Missing or unsafe input folder {folder.name}")
    files = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise GateBlocked(f"Unsafe path in capsule {folder.name}/{rel}")
        if path.is_file() and rel not in exclude:
            files[rel] = digest(path)
    return files


def schedule():
    rows = []

    def add(wave, cases, methods, tracks, seeds, family):
        for seed in seeds:
            for key in cases:
                for track in tracks:
                    for method in methods:
                        rows.append({"wave": wave, "capsule": key, "method": method, "track": track,
                                     "seed": seed, "family": family})

    add(1, IDS, METHOD_FILES, ("A",), (1,), "Codex")
    add(1, COUPLED, METHOD_FILES, ("DB_Unified", "DB_Split"), (1,), "Codex")
    add(2, IDS, ("B2+", "B3+", "B3 + Registry", "A1", "P4_v2"), ("A",), (2, 3), "Codex")
    for family in ("DSH", "Devin"):
        add(3, ("H1", "H3", "H5", "H7"), ("B2+", "B3 + Registry", "P4_v2"), ("A",), (1,), family)
    return rows


def identity(row):
    return "/".join(str(row[k]) for k in ("family", "track", "capsule", "method", "seed"))


def verify_automated():
    tests = read(VALIDITY / "04_automated_validity.json")
    dry = tests.get("mechanism_dry_checks", {})
    calibration = tests.get("dev_calibration", {})
    records = calibration.get("capsules", {})
    complete = set(records) == {"c1_v2", "c2_v2"} and all(
        record["passed"] and set(record["build_scores"]) == METHOD_FILES.keys()
        and max(number for number in map(float, record["build_scores"].values())) >= .65
        and min(number for number in map(float, record["build_scores"].values())) < .95
        and record["lifecycle_qualifiers"] and record["complete_method_track_cells"] == 21
        for record in records.values())
    if (tests.get("protocol") != "2.1" or not complete or tests["failures"] != 0 or tests["tests"] < 43 or dry.get("routine") != len(METHOD_FILES)
            or dry.get("coupled") != 6 * len(METHOD_FILES)
            or tests.get("dev_calibration", {}).get("passed") is not True):
        raise GateBlocked("Automated validity or real-evidence Dev calibration has not passed")
    return tests


def verify_freeze():
    if not MANIFEST.is_file() or MANIFEST.is_symlink():
        raise GateBlocked("Missing protocol freeze manifest")
    data = read(MANIFEST)
    if data.get("protocol") != "2.1" or set(data.get("files", {})) != FREEZE_FILES:
        raise GateBlocked("Freeze manifest does not cover the required protocol")
    for rel, expected in data["files"].items():
        path = ROOT / rel
        if not path.is_file() or path.resolve() != path or digest(path) != expected:
            raise GateBlocked(f"Freeze SHA-256 mismatch for {rel}")
    verify_automated()
    if data.get("heldout_absent_at_freeze") is not True:
        raise GateBlocked("Missing Held-Out temporal firewall receipt")
    if data["schedule"] != schedule():
        raise GateBlocked("Campaign schedule differs from frozen protocol")
    return data


def freeze():
    if HELDOUT.exists() or any((OUT / "heldout_candidates" / key).exists() for key in ("H7", "H8")):
        raise GateBlocked("Held-Out workspace already exists. Stage I cannot be refrozen.")
    if MANIFEST.exists():
        return verify_freeze()
    verify_automated()
    files = {rel: digest(ROOT / rel) for rel in sorted(FREEZE_FILES)}
    data = {"protocol": "2.1", "created_utc": stamp(), "files": files, "schedule": schedule(),
            "heldout_absent_at_freeze": True, "release_status": "Automated checks admit execution while the frozen blind review is pending",
            "statistics": "Seed-level runs nested within capsule. Paired effects use the capsule as the experimental unit."}
    atomically(MANIFEST, data)
    return verify_freeze()


def expert_gate():
    report = VALIDITY / "05_expert_agreement.json"
    if not report.is_file():
        return {"status": "pending_async_scoring_on_frozen_pack"}
    expert = json.loads(report.read_bytes())
    packet = VALIDITY / "05_human_blind_audit_pack/review_items.json"
    if (expert.get("packet_sha256") != digest(packet) or expert.get("items") != 36
            or not expert.get("reviewer_identifier") or type(expert.get("kappa")) not in (int, float)
            or not isfinite(expert["kappa"]) or not 0.85 <= expert["kappa"] <= 1):
        raise GateBlocked("Independent LCA agreement did not meet Gate 0")
    return {**expert, "status": "verified_kappa_at_least_0_85"}


def capsule_self_test(folder, contract):
    file = folder / "private/self_test_cases.json"
    tests = read(file)
    results = {}

    def fixture(rel):
        private = folder / "private"
        path = private / rel
        if path.resolve() != path or not path.is_relative_to(private) or not path.is_file():
            raise GateBlocked(f"Unsafe fixture path in {folder.name}")
        return read(path)

    for item in tests:
        phase = item["stage"]
        model = fixture(item["model"])
        if phase == "build":
            report = score_static(contract, model)
        elif phase in {"reuse", "update"}:
            previous = fixture(item["prior"])
            report = (score_reuse if phase == "reuse" else split_lifecycle)(contract, previous, model)
        else:
            raise GateBlocked(f"Invalid held-out test stage {phase}")
        passed = all(report.get(k) == expected for k, expected in item["expected"].items())
        if not passed or item["id"] in results:
            raise GateBlocked(f"{folder.name} self-test failed on {item['id']}")
        results[item["id"]] = (item["class"], phase)
    for tag in ("metamorphic", "adversarial"):
        if not any(r == tag for r, _ in results.values()):
            raise GateBlocked(f"{folder.name} lacks {tag} cases")
    if {phase for _, phase in results.values()} != {"build", "reuse", "update"}:
        raise GateBlocked(f"Incomplete lifecycle self-test coverage for {folder.name}")
    return len(results)


def preflight():
    from build_v2_heldout import inspect_public

    verify_freeze()
    expert = expert_gate()
    missing = [key for key in IDS if not (HELDOUT / key).is_dir()]
    if missing:
        raise GateBlocked("Held-Out capsules lacking complete sealed source bundles: " + ", ".join(missing))
    receipts, sources, scopes, external_domains, publications = {}, set(), set(), set(), set()
    ledger = read(VALIDITY / "01_task_sampling_ledger.json")
    eligible_scopes = {r["scope_sha256"]: r["archetype"] for r in ledger["cases"] if not r["metadata_exclusions"]}
    summary = json.loads((ROOT / "out/FINAL_EXPANSION_SUMMARY.json").read_bytes())
    dev_publications = {doi(r["doi"]) for r in summary.get("source_publications", {}).values()}
    dev_sources = {r["sha256"] for path in (ROOT / "capsules").glob("*/input_snapshot_manifest.json")
                   for r in read(path).get("files", [])}
    for path in [ROOT / "capsule_v1/input_snapshot_manifest.json",
                 ROOT / "capsules/c2_shanghai_waterworks/capsule_v1/input_snapshot_manifest.json"]:
        data = read(path)
        dev_sources.update(r["sha256"] for r in (data.get("files") or data.get("htam_files") or []))
    for key in IDS:
        folder = HELDOUT / key
        files = tree(folder, exclude=("snapshot_manifest.json",))
        receipt = read(folder / "snapshot_manifest.json")
        if files != receipt["files"] or receipt.get("freeze_sha256") != digest(MANIFEST):
            raise GateBlocked(f"{key} snapshot SHA-256 or freeze SHA-256 mismatch")
        selected = read(folder / "private/selection.json")
        if (selected["origin"], selected["coupling"]) != SELECTION[key]:
            raise GateBlocked(f"Selection stratum mismatch for {key}")
        created = datetime.fromisoformat(read(MANIFEST)["created_utc"])
        if (selected.get("protocol_freeze_sha256") != digest(MANIFEST)
                or datetime.fromisoformat(selected["selected_utc"]) <= created
                or bool(selected.get("prior_solver_exposure")) != (key in IDS[:6])):
            raise GateBlocked(f"Selection chronology or exposure status invalid for {key}")
        scope, source_shas = selected["scope_key"], set(selected["source_sha256"])
        if scope in scopes or source_shas & (dev_sources | sources) or not source_shas:
            raise GateBlocked(f"Dev or held-out overlap detected at {key}")
        if not source_shas <= {v for k, v in files.items() if k.startswith("source_snapshots/")}:
            raise GateBlocked(f"Unfrozen source records for {key}")
        sources.update(source_shas)
        scopes.add(scope)
        if selected["origin"] == "external":
            domain = selected["domain"]
            publication = doi(selected["persistent_source"])
            if (date.fromisoformat(selected["published"]) <= date(2026, 7, 1)
                    or selected["license"] != "CC BY 4.0" or not publication
                    or publication in publications or publication in dev_publications
                    or domain in external_domains or domain in {"process steam", "straw film", "scrap steel"}):
                raise GateBlocked(f"External date, license, independence, or domain check failed at {key}")
            external_domains.add(domain)
            publications.add(publication)
        elif scope not in eligible_scopes or (selected["coupling"] == "routine" and eligible_scopes[scope] != "IV"):
            raise GateBlocked(f"Internal scope is outside the frozen sampling ledger at {key}")
        public = folder / "public_task"
        public_audit = inspect_public(folder)
        if public_audit["spoiler_hits"] != 0:
            raise GateBlocked(f"Public spoiler hit at {key}")
        standard_paths = {"task_spec.json", *(f"inputs/{stage}.json" for stage in ("build", "reuse", "update"))}
        if key in COUPLED:
            standard_paths.update({"starting_databases/DB_Unified.json", "starting_databases/DB_Split.json"})
        if not standard_paths <= tree(public).keys():
            raise GateBlocked(f"Missing public lifecycle inputs at {key}")
        contract = read(folder / "private/v2_contract.json")
        tests = capsule_self_test(folder, contract)
        initial = score_static(contract, read(folder / "private/build_reference.json"))
        if not initial["admissible"]:
            raise GateBlocked(f"Private build reference invalid at {key}")
        if key in COUPLED:
            starts = {}
            for track in ("DB_Unified", "DB_Split"):
                start = read(public / "starting_databases" / (track + ".json"))
                check = score_static(contract, start, contract["maintenance"]["demands"])
                if not check["admissible"]:
                    raise GateBlocked(f"Invalid Track B starting DB at {key}/{track}")
                starts[track] = check
            unified, split = starts["DB_Unified"], starts["DB_Split"]
            if unified["SDR"] != 1 or split["SDR"] is None or split["SDR"] >= unified["SDR"]:
                raise GateBlocked(f"Track B topology intervention absent at {key}")
            for demand, values in unified["observed"].items():
                if any(abs(value - split["observed"][demand][channel]) > 1e-10 * max(1, abs(value))
                       for channel, value in values.items()):
                    raise GateBlocked(f"Track B starting inventories differ at {key}/{demand}")
        receipts[key] = {"spoilers": public_audit, "self_tests": tests,
                         "cycle_passed": bool(initial["cycle"]["components"]),
                         "snapshot_sha256": digest(folder / "snapshot_manifest.json")}
    if not any(receipts[k]["cycle_passed"] for k in ("H3", "H4")):
        raise GateBlocked("There is no authorized external physical loop passing the four cycle gates")
    atomically(OUT / "HELDOUT_ADMISSION.json", {"capsules": receipts, "expert": expert, "verified_utc": stamp()})
    return receipts, expert


def collect_metrics(result):
    metrics = {}
    for phase, info in result["phases"].items():
        score = info.get("metrics", {})
        metrics.update({k: score.get(k) for k in ACTIVE_METRICS[phase]})
    metrics["Cost_USD"] = result.get("cost_usd")
    metrics["Wall_Time"] = sum(p["wall_time_seconds"] for p in result["phases"].values())
    sessions = [s for p in result["phases"].values() for s in p.get("sessions", [])]
    metrics["Tokens"] = sum(s["tokens"]["total_tokens"] for s in sessions) if result["metering_complete"] else None
    return metrics


def describe(values):
    return {"n_capsules": len(values), "mean": mean(values) if values else None,
            "sd": stdev(values) if len(values) > 1 else None}


def statistics(runs):
    cells = defaultdict(lambda: defaultdict(list))
    seed_cells = defaultdict(dict)
    for row in runs:
        if row["status"] != "completed" or row["family"] != "Codex" or not row.get("mechanism_complete", True):
            continue
        for name, value in row["metrics"].items():
            if isinstance(value, (int, float)):
                cells[row["track"], row["method"], name][row["capsule"]].append(value)
                seed_cells[row["track"], row["method"], name][row["capsule"], row["seed"]] = value
    summaries, group_means = {}, {}
    for (track, method, metric), capsule_samples in cells.items():
        for key, values in capsule_samples.items():
            group_means.setdefault((track, method, metric), {})[key] = mean(values)
        summaries.setdefault(track, {}).setdefault(method, {})[metric] = {
            **describe([mean(v) for v in capsule_samples.values()]),
            "capsule_means": {k: mean(v) for k, v in capsule_samples.items()},
            "within_capsule_sd": {k: stdev(v) for k, v in capsule_samples.items() if len(v) > 1},
        }
    comparisons, track_b = {}, {}
    for (track, method, metric), scores in group_means.items():
        if track == "A" and method != "P4_v2":
            reference = seed_cells.get(("A", "P4_v2", metric), {})
            differences = defaultdict(list)
            for key, value in seed_cells[track, method, metric].items():
                if key in reference:
                    differences[key[0]].append(reference[key] - value)
            comparisons.setdefault(method, {})[metric] = describe([mean(v) for v in differences.values()])
        if track == "DB_Split":
            reference = group_means.get(("DB_Unified", method, metric), {})
            track_b.setdefault(method, {})[metric] = describe([v - reference[k] for k, v in scores.items() if k in reference])
    return {"by_track_and_method": summaries, "track_a_P4_minus_comparator": comparisons, "track_b_split_minus_unified": track_b}


def routine_comparisons(runs):
    matched = {}
    for row in runs:
        if (row["status"] == "completed" and row.get("mechanism_complete", True)
                and row["family"] == "Codex" and row["track"] == "A"
                and row["capsule"] in ("H5", "H6")):
            matched[row["method"], row["capsule"], row["seed"]] = row["metrics"]
    metrics = ("Cost_USD", "Wall_Time", "VSCR_sci", "Reuse_Pass", "Update_Recall", "Pin_Preservation")
    result = {}
    for baseline in ("B2+", "B3 + Registry", "A1"):
        groups = {name: defaultdict(list) for name in metrics}
        for (method, capsule, seed), record in matched.items():
            if method != baseline or ("P4_v2", capsule, seed) not in matched:
                continue
            p4 = matched["P4_v2", capsule, seed]
            for name in metrics:
                a, b = p4.get(name), record.get(name)
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    groups[name][capsule].append(a - b)
        result[baseline] = {metric: describe([mean(v) for v in values.values()])
                            for metric, values in groups.items()}
    return result


def render(ledger):
    runs = list(ledger["runs"].values())
    statuses = Counter(row["status"] for row in runs)
    completed = [r for r in runs if r["status"] == "completed"]
    incomplete_roles = sum(not r.get("mechanism_complete", True) for r in completed)
    priced = [r["cost_usd"] for r in runs if r.get("cost_usd") is not None]
    cost = sum(priced)
    claude = sum(r.get("claude_sessions", 0) for r in runs)
    stats = statistics(runs)
    stats["routine_P4_minus_comparator"] = routine_comparisons(runs)
    stats["strata"] = {"previously_exposed_H1_H6": statistics([r for r in runs if r["capsule"] in IDS[:6]]),
                       "virgin_H7_H8": statistics([r for r in runs if r["capsule"] in IDS[6:]])}
    report = {"state": ledger["state"], "reason": ledger.get("reason"), "planned_runs": len(schedule()),
              "status_counts": dict(statuses), "priced_usd_estimate": cost, "unpriced_attempts": len(runs) - len(priced),
              "completed_with_incomplete_role_execution": incomplete_roles,
              "claude_sessions": claude, "claude_usd": 0.0 if not claude else None,
              "statistics": stats, "runs": runs, "updated_utc": stamp(),
              "human_blind_review_status": ledger.get("human_blind_review_status"),
              "human_blind_review": ledger.get("human_blind_review")}
    atomically(OUT / "FINAL_V2_RESULTS.json", report)
    lines = ["# Benchmark v2 formal campaign", "", f"State **{ledger['state']}**.",
             f"Completed {len(completed)} of {len(schedule())} scheduled runs."]
    if ledger.get("reason"):
        lines += ["", ledger["reason"]]
    lines += ["", f"Priced attempt subtotal **${cost:.6f}** at local reference rates. "
                    f"{len(runs) - len(priced)} recorded attempts have unknown cost.",
              f"Claude sessions in local telemetry **{claude}**.",
              "", "Each capsule contributes one observation to across-capsule summaries. Repetitions measure within-capsule variance."]
    if incomplete_roles:
        lines += ["", f"{incomplete_roles} completed submissions exhausted the dispatch budget before all assigned roles ran. "
                        "Their costs and raw values remain in the run ledger. Paired comparisons use trials with complete role execution."]
    if completed:
        lines += ["", "| Method | Track A capsules | VSCR_sci | Max_Sys_RE | Provenance | Reuse | Recall | Pin preservation | Cost USD |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        track = stats["by_track_and_method"].get("A", {})
        for method in METHOD_FILES:
            row = track.get(method, {})
            dims = ("VSCR_sci", "Max_Sys_RE", "Provenance_Pass", "Reuse_Pass", "Update_Recall", "Pin_Preservation", "Cost_USD")
            values = [row.get(k, {}).get("mean") for k in dims]
            count = row.get("VSCR_sci", {}).get("n_capsules", 0)
            lines.append("| " + " | ".join([method, str(count), *("—" if v is None else f"{v:.4g}" for v in values)]) + " |")
    comparison_table = []
    for method, row in stats["routine_P4_minus_comparator"].items():
        if row["Cost_USD"]["n_capsules"]:
            comparison_table.append(f"| {method} | {row['Cost_USD']['n_capsules']} | {row['Cost_USD']['mean']:.6f} | "
                                    + " | ".join("—" if row[k]["mean"] is None else f"{row[k]['mean']:.4g}"
                                                 for k in ("VSCR_sci", "Update_Recall", "Pin_Preservation")) + " |")
    def stratum_rows(stats):
        table = []
        for method in METHOD_FILES:
            counts = []
            for cohort in ("previously_exposed_H1_H6", "virgin_H7_H8"):
                closure = stats["strata"][cohort]["by_track_and_method"].get("A", {}).get(method, {}).get("VSCR_sci", {})
                n = closure.get("n_capsules", 0)
                counts.append(f"{closure['mean']:.4g} (N={n})" if n else "—")
            table.append(f"| {method} | {counts[0]} | {counts[1]} |")
        return table
    if completed:
        lines += ["", "## Track A closure by exposure stratum", "",
                  "| Method | H1–H6 | Virgin H7–H8 |", "|---|---:|---:|", *stratum_rows(stats)]
    if comparison_table:
        lines += ["", "## Routine controls, P4_v2 minus comparator", "",
                  "| Comparator | Paired capsules | Estimated USD difference | Closure difference | Recall difference | Pin difference |",
                  "|---|---:|---:|---:|---:|---:|", *comparison_table]
    (OUT / "FINAL_V2_RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    reason = ledger.get("reason", "")
    zh = ["# Benchmark v2 晨报", "", f"正式计划共 {len(schedule())} 次运行，已完成 {len(completed)} 次。",
          "", f"已计价的正式运行估算费用为 ${cost:.6f}。本地遥测记录 Claude 会话 {claude} 次。",
          "", "两处生产仓库仅读取。运行环境通过 macOS 沙箱禁止读取和写入生产仓库。",
          "", "Dev 归档离线复算覆盖 34 次。E3/P4 对齐炉料基准后，兼容评分由 0.000 升至 0.895，转移边界仍未通过。",
          "", "Track B 比较统一与拆分库上的更新召回、版本保留与路线偏移。跨方法统计以胶囊为单位。"]
    automated = VALIDITY / "04_automated_validity.json"
    if automated.is_file():
        counts = read(automated)
        zh += ["", f"Gate 0 自动检查通过 {counts['tests'] - counts['failures']}/{counts['tests']} 项。"]
    if completed:
        zh += ["", "| 方法 | 胶囊数 | 科学闭合 | 系统误差 | 证据通过 | 复用 | 更新召回 | 版本保留 | 成本 |",
               "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        method_start = next(i for i, line in enumerate(lines) if line.startswith("| Method |"))
        zh += lines[method_start + 2:method_start + 2 + len(METHOD_FILES)]
        zh += ["", "### Track B 拆分库减统一库的配对差值", ""]
        for method, metrics in stats["track_b_split_minus_unified"].items():
            details = [f"{key} {metrics[key]['mean']:.4g}（N={metrics[key]['n_capsules']}）"
                       for key in ("Update_Recall", "Pin_Preservation", "Post_Update_Drift", "Cost_USD")
                       if metrics.get(key, {}).get("mean") is not None]
            zh.append(f"- {method} · " + "，".join(details))
    if completed:
        zh += ["", "### 按暴露分层的 Track A 科学闭合", "",
               "| 方法 | 已暴露 H1–H6 | 全新 H7–H8 |", "|---|---:|---:|", *stratum_rows(stats)]
    if comparison_table:
        zh += ["", "### 常规控制任务中 P4_v2 减对照方法的差值", "",
               "| 对照方法 | 配对胶囊数 | 估算费用差额 USD | 科学闭合差 | 更新召回差 | 版本保留差 |",
               "|---|---:|---:|---:|---:|---:|", *comparison_table]
    if not completed:
        zh += ["", "八个 Held-Out 胶囊的各方法比较、Track B 因果比较及治理成本权衡尚无观察数据。"]
    if ledger.get("human_blind_review_status") == "pending_async_scoring_on_frozen_pack":
        zh += ["", "独立 LCA 专家盲评仍在等待异步评分，使用已冻结材料。状态为 pending_async_scoring_on_frozen_pack。"]
    elif ledger.get("human_blind_review", {}).get("kappa") is not None:
        zh += ["", f"独立 LCA 专家盲评 Cohen’s κ 为 {ledger['human_blind_review']['kappa']:.3f}。"]
    if reason:
        zh += ["", f"当前门槛信息：{reason}"]
    (OUT / "MORNING_BRIEFING_ZH.md").write_text("\n".join(zh) + "\n", encoding="utf-8")


def campaign(args):
    OUT.mkdir(parents=True, exist_ok=True)
    progress = OUT / "OVERNIGHT_PROGRESS.json"
    with (OUT / ".campaign.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ledger = json.loads(progress.read_bytes()) if progress.exists() else {"runs": {}, "state": "preflight"}
        def stop(exc):
            ledger.update(state="gate_blocked", reason=str(exc), updated_utc=stamp())
            atomically(progress, ledger)
            render(ledger)
            print(ledger["reason"], flush=True)
            return 2

        try:
            verify_freeze()
            expert = expert_gate()
            ledger.update(human_blind_review_status=expert["status"], human_blind_review=expert)
            receipts, _ = preflight()
        except (GateBlocked, OSError, TypeError, ValueError, KeyError) as exc:
            return stop(exc)
        if args.preflight:
            print("Held-Out admission verified")
            return 0
        ledger.update(state="running", reason=None, updated_utc=stamp())
        atomically(progress, ledger)

        def execute(spec, quota_blocked=False):
            key = identity(spec)
            folder = HELDOUT / spec["capsule"]

            def verify_run():
                verify_freeze()
                expert_gate()
                snapshot = folder / "snapshot_manifest.json"
                if digest(snapshot) != receipts[folder.name]["snapshot_sha256"]:
                    raise GateBlocked("Held-Out snapshot changed after admission")
                if tree(folder, exclude=("snapshot_manifest.json",)) != read(snapshot)["files"]:
                    raise GateBlocked("Held-Out inputs changed after admission")

            verify_run()
            attempt = OUT / "runs" / hashlib.sha256(key.encode()).hexdigest()[:20] / "report.json"
            saved = json.loads(attempt.read_bytes()) if attempt.exists() else None
            if saved and saved["status"] != "running":
                outcome = saved
            elif saved:
                outcome = dict(saved, status="interrupted", cost_usd=None, metering_complete=False,
                               error="Attempt stopped before its final telemetry receipt")
            elif spec["family"] == "Devin" and quota_blocked:
                outcome = {"status": "quota_blocked", "error": "Earlier run received daily quota exhaustion",
                           "metering_complete": False, "phases": {}, "claude_sessions": 0}
            else:
                outcome = run(folder, spec["method"], spec["track"], spec["family"], spec["seed"], attempt, verify_run=verify_run)
            return {**spec, "status": outcome["status"], "error": outcome.get("error"),
                    "cost_usd": outcome.get("cost_usd"), "claude_sessions": outcome.get("claude_sessions", 0),
                    "mechanism_complete": outcome.get("mechanism_complete", False),
                    "telemetry": str(attempt.relative_to(ROOT)) if attempt.is_file() else None,
                    "metrics": collect_metrics(outcome)}

        def record(outcome):
            ledger["runs"][identity(outcome)] = outcome
            ledger["updated_utc"] = stamp()
            atomically(progress, ledger)
            print(identity(outcome), outcome["status"], flush=True)

        # Two independent queues prevent cross-family activity from racing ahead of Codex waves.
        quota = any(r["family"] == "Devin" and r["status"] == "quota_blocked" for r in ledger["runs"].values())
        try:
            for wave in range(1, args.through_wave + 1):
                pending = [spec for spec in schedule() if spec["wave"] == wave and identity(spec) not in ledger["runs"]]
                if wave < 3:
                    with ThreadPoolExecutor(max_workers=args.codex_workers) as executor:
                        for job in as_completed([executor.submit(execute, spec) for spec in pending]):
                            record(job.result())
                else:
                    for spec in pending:
                        outcome = execute(spec, quota)
                        quota |= outcome["status"] == "quota_blocked"
                        record(outcome)
                ledger["state"] = f"wave_{wave}_finished"
                expert = expert_gate()
                ledger.update(human_blind_review_status=expert["status"], human_blind_review=expert)
                atomically(progress, ledger)
                render(ledger)
        except (GateBlocked, OSError, TypeError, ValueError, KeyError) as exc:
            return stop(exc)
        ledger["state"] = "finished" if args.through_wave == 3 else f"wave_{args.through_wave}_finished"
        atomically(progress, ledger)
        render(ledger)
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--codex-workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--through-wave", type=int, choices=(1, 2, 3), default=3)
    args = parser.parse_args()
    if args.freeze:
        print("Verified SHA-256 hashes:", len(freeze()["files"]))
        return
    sys.exit(campaign(args))


if __name__ == "__main__":
    main()
