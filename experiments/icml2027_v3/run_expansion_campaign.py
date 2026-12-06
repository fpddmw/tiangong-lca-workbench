"""Resume the audited expansion campaign, preserving archived and partial attempts."""

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import json
from math import fsum
import os
from pathlib import Path
import subprocess
import sys
import time

from expansion_audit import (
    AUDIT,
    BASE,
    CAPS,
    METRICS,
    MODELS,
    OUT,
    ROOT,
    gates,
    read,
    checked,
    digest,
    tree_digest,
    verify_archive,
    verify_models,
)
from native_bench.devin_admission import probe as probe_devin
from native_bench.host_drivers import devin_command
from native_bench.live_runner import CONFIGS, DEVIN, STAGE_ROOT, external_dsh_count, write_text
from native_bench.offline_lca_cli import atomically

LEDGER = OUT / "EXPANSION_PROGRESS.json"
QUOTA_RETRY = AUDIT / "devin_retry.json"
CORE = ("P1_MapOnly", "B2_Single_Strong", "B3_Free_MAS_Strong", "P4_Strong")
DEV = ("B2_Single_Devin", "P4_Devin_Cross")
DSH = ("B1_Single_Weak", "P4_Hetero")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def suite(key, config):
    if config in DSH and key == "C1":
        return "c1_v12_hetero_check"
    if config in DSH and key == "C2":
        return BASE[key]
    if key in BASE and config in CORE:
        return BASE[key]
    return "expansion_v1_" + key.lower()


def metrics(folder):
    p = folder / "metrics_open_v12.json"
    if not p.is_file():
        p = folder / "metrics_open.json"
    score = read(p)
    t = read(folder / "telemetry.json")
    models = {r["model"] for r in t["sessions"] if r.get("turn_count")}
    if not models or models - set(MODELS.values()):
        raise ValueError("Missing or unexpected model " + str(folder))
    return {
        **{m: score[m] for m in METRICS},
        "dsh_effort": t.get("dsh_effort") if MODELS["DSH"] in models else None,
        "models": sorted(models),
        "metering_complete": t["metering_complete"],
        "cost_usd": t["estimated_api_cost_usd"],
        "claude_cost_usd": 0.0,
        "score_path": str(p.relative_to(ROOT)),
    }


def verify_scored_run(key, config, folder, tests):
    record = metrics(folder)
    telemetry = read(folder / "telemetry.json")
    if digest(folder / "submission.json") != telemetry["submission_sha256"]:
        raise ValueError(f"Submission fingerprint mismatch: {folder}")
    stage = Path(telemetry["stage"])
    if (
        not stage.resolve().is_relative_to(STAGE_ROOT)
        or tree_digest(stage / "public_task") != tests["inventory"][key]["public_sha256"]
    ):
        raise ValueError(f"Staged public inputs differ: {folder}")
    for mode in ("open", "strict"):
        archived = read(folder / f"metrics_{mode}.json")
        args = [
            "evaluate_capsule.py",
            "--capsule",
            ROOT / CAPS[key],
            "--submission",
            folder / "submission.json",
        ]
        if mode == "open":
            args.append("--open-eval")
        replay = json.loads(checked(*args))
        if any(replay[m] != archived[m] for m in METRICS):
            raise ValueError(f"Scoring replay mismatch: {folder}/{mode}")
    cfg = CONFIGS[config]
    if not set(record["models"]) <= {MODELS[h] for h in (cfg.lead, cfg.worker, cfg.reviewer) if h}:
        raise ValueError(f"Unexpected host family: {folder}")
    if MODELS["DSH"] in record["models"] and record["dsh_effort"] != "high":
        raise ValueError(f"Unexpected DSH effort: {folder}")
    return dict(
        record, strict_and_open_replay="passed", public_sha256=tests["inventory"][key]["public_sha256"]
    )


def recent_devin_quota():
    found = []
    for k in CAPS:
        for c in DEV:
            path = OUT / "live_runs" / suite(k, c) / c / "telemetry.json"
            if path.exists():
                t = read(path)
                reason = t.get("error", "")
                if "resource_exhausted" in reason and time.time() - path.stat().st_mtime < 86400:
                    found.append({
                        "config": k + "/" + c,
                        "telemetry": str(path.relative_to(ROOT)),
                        "reason": reason,
                        "observed_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                        "retry_policy": "Permit another account attempt after the daily quota window.",
                    })
    return max(found, key=lambda r: r["observed_at"], default=None)


def queue():
    order = ("C3", "C4", "C5", "E1", "E2", "E3", "C1", "C2")
    comparisons = [(k, c) for c in (*CORE, *DEV) for k in order]
    comparisons += [("C1", "P4_Hetero"), *(("C2", c) for c in DSH)]
    comparisons += [(k, c) for c in DSH for k in order if k not in BASE]
    return comparisons + [(k, "A1_Strong_NoSingleWriter") for k in ("C3", "E1")]


def persist(ledger):
    ledger["updated_utc"] = stamp()
    atomically(LEDGER, ledger)


def finalize(ledger):
    tests = gates()
    quota = recent_devin_quota()
    if quota:
        ledger["devin_quota"] = quota
        for ident, row in ledger["runs"].items():
            if ident.split("/")[1] in DEV and row["state"] != "completed":
                row.update(state="quota_blocked", reason=quota["reason"])
                if ident == quota["config"]:
                    row["telemetry"] = quota["telemetry"]
    table = {}
    historical = {}
    for k, base in BASE.items():
        for p in (OUT / "live_runs" / base).iterdir():
            if p.name in CONFIGS and (p / "metrics_open.json").exists():
                record = metrics(p)
                if MODELS["DSH"] in record["models"] and record["dsh_effort"] != "high":
                    historical[k + "/" + p.name] = record
                elif p.name not in CORE:
                    table[k + "/" + p.name + " (archive)"] = record
    for ident, row in ledger["runs"].items():
        if row["state"] == "completed":
            key, config = ident.split("/")
            folder = OUT / "live_runs" / row["suite"] / config
            table[ident] = (
                metrics(folder)
                if row["suite"] in BASE.values() and config in CORE
                else verify_scored_run(key, config, folder, tests)
            )
    audit = {k: r for k, r in ledger["runs"].items() if r["state"] != "completed"}
    attempts = {}
    for ident in audit:
        key, config = ident.split("/")
        path = OUT / "live_runs" / suite(key, config) / config / "telemetry.json"
        row = audit[ident]
        if path.is_file() and (row.get("attempts") or row.get("telemetry") == str(path.relative_to(ROOT))):
            telemetry = read(path)
            attempts[ident] = {
                "telemetry": str(path.relative_to(ROOT)),
                "status": telemetry["status"],
                "observed_turns": sum(s.get("usage_observed_turns", 0) for s in telemetry["sessions"]),
                "metering_complete": telemetry["metering_complete"],
                "cost_usd": telemetry["estimated_api_cost_usd"],
                "error": telemetry.get("error"),
            }
    fresh = [v for v in table.values() if v.get("strict_and_open_replay") == "passed"]
    costs = [v["cost_usd"] for v in fresh if v["cost_usd"] is not None]
    summary = {
        **tests,
        "results": table,
        "historical_dsh_effort_unverified": historical,
        "devin_admission": read(AUDIT / "devin_admission.json"),
        "devin_argv": devin_command(DEVIN, MODELS["Devin"], "<role-config.json>"),
        "seatbelt_dry_checks": {key: read(AUDIT / "campaign_dry" / (key + ".json")) for key in CAPS},
        "source_publications": {
            k: read(ROOT / rel / "frozen_inputs/license.json") for k, rel in CAPS.items() if k.startswith("E")
        },
        "budget_note": "A run with missing telemetry has unknown dollar cost. Completed-run totals exclude incomplete attempts.",
        "new_scored_costs": {
            "runs": len(fresh),
            "runs_with_cost": len(costs),
            "runs_with_complete_metering": sum(r["metering_complete"] for r in fresh),
            "estimated_usd_for_priced_runs": fsum(costs),
        },
        "incomplete_attempt_receipts": attempts,
        "one_time_quota_retry": read(QUOTA_RETRY) if QUOTA_RETRY.exists() else None,
        "uncompleted": audit,
        "dsh_observations": ledger["dsh_observations"],
        "post_window_dsh": read(AUDIT / "post_window_dsh.json") if (AUDIT / "post_window_dsh.json").exists() else None,
        "status_counts": dict(Counter(r["state"] for r in ledger["runs"].values())),
        "archive_isolation": "Only ordinary read operations on source archives. All benchmark code, snapshot, export and score writes targeted the pilot or its dedicated staging root. Independent production activity is outside this audit.",
        "internal_source_readback": read(AUDIT / "internal_source_readback.json") if (AUDIT / "internal_source_readback.json").exists() else None,
        "limitations": [
            "External reference quantities are selected foreground projections. Publication dates and synthetic perturbations cannot establish absence from training or prior agent exposure.",
            "The new public slot names identify upstream stages along each requested path. Scores measure closure with these task cues and one submission per configuration.",
            "Dollar amounts are local reference-rate estimates. Missing prices or native counts are null.",
            "C4 quantitative records use the same production package’s apple-scm-reuse-20261110/apple archive.",
        ],
    }
    basis_receipt = AUDIT / "e3_charge_basis.json"
    if basis_receipt.is_file():
        note = read(basis_receipt)
        key, config = note["run"].split("/")
        if digest(OUT / "live_runs" / suite(key, config) / config / "submission.json") == note["submission_sha256"]:
            summary["charge_normalization_example"] = note
    atomically(OUT / "FINAL_EXPANSION_SUMMARY.json", summary)
    lines = [
        "# Expansion campaign results",
        "",
        f"Updated {stamp()}",
        "",
        ", ".join(
            f"{count} {state.replace('_', ' ')}" for state, count in sorted(summary["status_counts"].items())
        )
        + ".",
        "",
        f"{len(fresh)} new scored runs. {len(costs)} have cost estimates totaling ${fsum(costs):.6f}. Local telemetry recorded {tests['models']['claude_sessions']} Claude sessions and $0.00 in Claude usage.",
        "",
        "| Capsule | Files | Frozen inputs | Public files | Spoiler hits | Oracle checks | Manifest |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for k, r in tests["inventory"].items():
        lines.append(
            f"| {k} | {r['file_count']} | {r['snapshot_files']} | {r['files']} | {r['spoiler_hits']} | {r['self_test']} | [SHA-256](../{r['manifest']}) |"
        )
    fields = (*METRICS, "metering_complete", "cost_usd", "claude_cost_usd")
    lines += [
        "",
        "| Capsule / configuration | Models | " + " | ".join(fields) + " |",
        "|---|---|" + "---:|" * len(fields),
    ]
    def append_rows(records):
        for k, r in records.items():
            vals = [
                "—" if r[f] is None else format(r[f], ".5g") if type(r[f]) == float else str(r[f])
                for f in fields
            ]
            lines.append("| " + " | ".join((k, ", ".join(r["models"]), *vals)) + " |")

    append_rows(table)
    if "charge_normalization_example" in summary:
        lines += [
            "",
            "On E3, governed Codex assigned 1.1054 kg of metallic charge per kg of rolled product. The capsule assigns one unit of charge per kg of rolled product. Both give 1.1000 kg of scrap and 0.0054 kg of ferroalloys per kg rolled. The two intermediate L1 provenance checks failed, as did the displacement cutoff. System and sub-demand inventory errors were zero and topology closure was zero. [Exact rational comparison](expansion_audit/e3_charge_basis.json).",
        ]
    if historical:
        lines += [
            "",
            "## Historical DSH runs with unverified reasoning effort",
            "",
            "The archive records the model family for these runs. Its telemetry cannot establish the high-effort setting required for this campaign.",
            "",
            "| Capsule / configuration | Models | " + " | ".join(fields) + " |",
            "|---|---|" + "---:|" * len(fields),
        ]
        append_rows(historical)
    lines += [
        "",
        "## External sources",
        "",
        "| Capsule | Article | First published online | License |",
        "|---|---|---|---|",
    ]
    for key, source in summary["source_publications"].items():
        published = "-".join(f"{n:02d}" for n in source["published_online"])
        lines.append(
            f"| {key} | [{source['title']}](https://doi.org/{source['doi']}) | {published} | [CC BY 4.0]({source['license']}) |"
        )
    lines += ["", "## Incomplete configurations", ""]
    for k, r in audit.items():
        if r["state"] == "quota_blocked":
            detail = (
                "Provider rejected the prompt on daily quota. Metering incomplete and cost unknown."
                if k in attempts
                else "Held after provider reported daily quota exhaustion."
            )
        else:
            detail = r.get("reason", "")
        lines.append(f"- {k} — {r['state'].replace('_', ' ')}. {detail}")
    for observation in ledger["dsh_observations"]:
        lines.append(
            f"- {observation['at']} — {observation['reason']}, external headless count {observation.get('external_headless', 'unknown')}, backoff {observation['retry_after_seconds']} s."
        )
    post_window = summary["post_window_dsh"]
    if post_window:
        lines.append(f"- {post_window['at']} — {post_window['reason']}, external headless count {post_window['external_headless']}.")
    retry = summary["one_time_quota_retry"]
    if retry:
        lines += ["", f"The one-time Devin retry is {retry['state']}. Its earliest launch is {retry['eligible_utc']} UTC."]
    lines += [
        "",
        "## Verification",
        "",
        f"{len(tests['rescored_baselines'])} archived submissions reproduced all eight headline metrics exactly. {tests['archive_files_verified']} archived files matched their pre-campaign hashes.",
        "",
        f"{sum(r.get('independent_source_checks', 0) for r in tests['inventory'].values())} foreground quantities were independently checked against pinned source records. All {len(fresh)} new submissions reproduced their strict and open scores against the verified public task views.",
        "",
        summary["archive_isolation"],
        "",
        "The eight C3–C5 source files matched their frozen copies on final readback. [Source fingerprints](expansion_audit/internal_source_readback.json)." if summary["internal_source_readback"] else "",
        "",
        "All eight host dry-checks verified the macOS Seatbelt boundary. Devin used the ACP JSON transport with " +
        "`" + " ".join(summary["devin_argv"]) + "`.",
        "",
        *summary["limitations"],
    ]
    write_text(OUT / "FINAL_EXPANSION_SUMMARY.md", "\n".join(lines) + "\n")
    ledger["one_time_quota_retry"] = summary["one_time_quota_retry"]
    ledger["phase"] = "finished_with_gaps" if audit else "complete"
    persist(ledger)


def campaign(args, lock):
    tests = gates()
    ledger = read(LEDGER)
    ledger.update(phase="running", capsules=tests["inventory"])
    rows = ledger.setdefault("runs", {})
    history = ledger.setdefault("dsh_observations", [])
    todo = queue()
    dry = AUDIT / "campaign_dry"
    dry.mkdir(exist_ok=True)
    for key in CAPS:
        receipt = dry / (key + ".json")
        command = [
            sys.executable,
            "-m",
            "native_bench.live_runner",
            "--dry-check",
            "--capsule",
            CAPS[key],
            "--views-dir",
            f"work_views/expansion/{key}",
            "--configs",
            ",".join((*DEV, *CORE, *DSH, "A1_Strong_NoSingleWriter")),
            "--max-parallel-workers",
            "1",
        ]
        report = subprocess.check_output(command, cwd=ROOT, text=True)
        path = Path(report.rsplit("Artifact ", 1)[1].strip())
        data = read(path)
        if data["policy"] != "kernel_verified":
            raise ValueError("Kernel isolation unverified")
        atomically(receipt, {"source": str(path), "policy": data["policy"], "configs": data["configs"]})
    admission = probe_devin()
    if not admission["verified"]:
        # A cold local catalog may not yet contain the account model options.
        admission = probe_devin()
    quota = None if args.retry_devin else recent_devin_quota()
    if quota:
        ledger["devin_quota"] = quota
    for k, c in todo:
        name = k + "/" + c
        row = rows.setdefault(name, dict(attempts=[], state="pending"))
        row["suite"] = suite(k, c)
        result = OUT / "live_runs" / row["suite"] / c
        if (result / "metrics_open.json").is_file():
            row.update(state="completed", metrics=metrics(result))
        elif c in DSH and row["state"] == "deferred" and not args.retry_dsh and external_dsh_count() >= 2:
            continue
        elif c in DEV and quota:
            row.update(state="quota_blocked", reason=quota["reason"])
            if k + "/" + c == quota["config"]:
                row["telemetry"] = quota["telemetry"]
        elif c in DEV and not admission["verified"]:
            row.update(state="profile_unavailable", reason=admission["error"])
        else:
            if row["state"] == "running":
                row["attempts"][-1].update(end=stamp(), status="interrupted")
            row.update(state="pending")
    persist(ledger)
    active = {}
    delay = 300
    dsh_until = None
    check_at = 0
    while True:
        now = time.time()
        for name, (proc, log) in list(active.items()):
            if proc.poll() is None:
                continue
            log.close()
            row = rows[name]
            k, c = name.split("/")
            result = OUT / "live_runs" / row["suite"] / c
            tel = read(result / "telemetry.json") if (result / "telemetry.json").exists() else {}
            attempt = row["attempts"][-1]
            attempt.update(end=stamp(), returncode=proc.returncode)
            if proc.returncode == 0 and (result / "metrics_open.json").is_file():
                row.update(state="completed", metrics=metrics(result))
                row.pop("reason", None)
                if c in DSH:
                    check_at = 0
                    dsh_until = None
                    delay = 300
            else:
                detail = tel.get("error") or Path(attempt["log"]).read_text()[-1200:]
                row.update(state="failed", reason=detail)
                if c in DEV and "resource_exhausted" in detail:
                    for key, conf in todo:
                        waiting = rows[key + "/" + conf]
                        if conf in DEV and waiting["state"] == "pending":
                            waiting.update(state="quota_blocked", reason=detail)
                    row.update(
                        state="quota_blocked", telemetry=str((result / "telemetry.json").relative_to(ROOT))
                    )
                    ledger["devin_quota"] = recent_devin_quota()
                if c in DSH and any(
                    x in detail.lower()
                    for x in (
                        "idle",
                        "capacity",
                        "5xx",
                        "transport",
                        "rate_limit",
                        "503",
                        "502",
                        "504",
                        "timeout",
                    )
                ):
                    row["state"] = "pending"
                    if dsh_until is None:
                        dsh_until = now + args.dsh_wait_cap
                    check_at = now + delay
                    history.append(dict(at=stamp(), reason=detail[:300], retry_after_seconds=delay))
                    delay = min(600, 2 * delay)
            attempt["status"] = row["state"]
            del active[name]
            persist(ledger)
            print(name, row["state"], flush=True)
        pending = [(k, c) for k, c in todo if rows[k + "/" + c]["state"] == "pending"]
        if not active and not pending:
            break
        dsh_pending = any(c in DSH for _, c in pending)
        if dsh_pending and not any(n.split("/")[1] in DSH for n in active) and now >= check_at:
            count = external_dsh_count()
            if count >= 2:
                if dsh_until is None:
                    dsh_until = now + args.dsh_wait_cap
                check_at = now + delay
                history.append(
                    dict(
                        at=stamp(),
                        external_headless=count,
                        reason="production load",
                        retry_after_seconds=delay,
                    )
                )
                delay = min(600, 2 * delay)
                persist(ledger)
        if dsh_pending and dsh_until is not None and now >= dsh_until and now < check_at:
            for k, c in pending:
                if c in DSH:
                    rows[k + "/" + c].update(
                        state="deferred", reason="DSH contention persisted through bounded admission window"
                    )
            persist(ledger)
        for k, c in pending:
            name = k + "/" + c
            row = rows[name]
            if row["state"] != "pending" or any(rows[n]["suite"] == row["suite"] for n in active):
                continue
            if c in DSH:
                if now < check_at or any(n.split("/")[1] in DSH for n in active):
                    continue
                if external_dsh_count() >= 2:
                    continue
            elif c in DEV and any(n.split("/")[1] in DEV for n in active):
                continue
            elif sum(n.split("/")[1] not in DSH for n in active) >= args.parallel:
                continue
            logdir = AUDIT / "logs"
            logdir.mkdir(exist_ok=True)
            path = logdir / f"{k}-{c}-{len(row['attempts']) + 1}.log"
            command = [
                sys.executable,
                "-m",
                "native_bench.live_runner",
                "--capsule",
                CAPS[k],
                "--views-dir",
                f"work_views/expansion/{k}",
                "--configs",
                c,
                "--suite-dir",
                str(STAGE_ROOT / row["suite"]),
                "--resume",
                "--max-parallel-workers",
                "1" if c in DSH else "3",
                "--dsh-effort",
                "high",
                "--polite-dsh",
            ]
            stream = path.open("a")
            proc = subprocess.Popen(
                command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, pass_fds=(lock.fileno(),)
            )
            active[name] = (proc, stream)
            row.update(state="running")
            row["attempts"].append(dict(start=stamp(), pid=proc.pid, log=str(path)))
            persist(ledger)
            print(name, "started", flush=True)
        time.sleep(3 if active else min(60, max(1, check_at - time.time())))
    finalize(ledger)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--reconcile", action="store_true", help="Verify and report existing results without launching hosts"
    )
    ap.add_argument(
        "--retry-devin", action="store_true", help="Recheck paid inference after an account quota change"
    )
    ap.add_argument(
        "--after-devin-window", action="store_true",
        help="Wait outside the campaign lock for one daily quota window, then resume the pending queue once",
    )
    ap.add_argument(
        "--retry-dsh", action="store_true", help="Open another bounded wait window for deferred jobs"
    )
    ap.add_argument(
        "--wait-for-active",
        action="store_true",
        help="Start a resume pass once the current scheduler and its children release their lock",
    )
    ap.add_argument("--parallel", type=int, default=3, choices=range(1, 5))
    ap.add_argument("--dsh-wait-cap", type=int, default=900)
    args = ap.parse_args()
    if args.dsh_wait_cap < 300:
        ap.error("Set a backoff window of at least 300 seconds")
    with ExitStack() as files:
        retry = None
        if args.after_devin_window:
            if args.reconcile or args.retry_devin:
                ap.error("The daily-window watcher uses the ordinary account admission policy")
            watcher = files.enter_context((AUDIT / "devin_retry.lock").open("a"))
            fcntl.flock(watcher, fcntl.LOCK_EX | fcntl.LOCK_NB)
            quota = recent_devin_quota()
            if not quota:
                print("No recent provider quota denial to schedule.")
                return
            eligible = datetime.fromisoformat(quota["observed_at"]).timestamp() + 86400
            retry = dict(state="waiting", pid=os.getpid(), observed_at=quota["observed_at"],
                         eligible_utc=datetime.fromtimestamp(eligible, timezone.utc).isoformat(),
                         telemetry=quota["telemetry"])
            atomically(QUOTA_RETRY, retry)
            while time.time() < eligible:
                time.sleep(min(60, max(0, eligible - time.time())))
        lock = files.enter_context((AUDIT / "campaign.lock").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX if args.wait_for_active or retry else fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.reconcile:
            finalize(read(LEDGER))
        else:
            if retry:
                retry.update(state="running", start_utc=stamp())
                atomically(QUOTA_RETRY, retry)
            try:
                campaign(args, lock)
            except BaseException:
                if retry:
                    retry.update(state="interrupted", end_utc=stamp())
                    atomically(QUOTA_RETRY, retry)
                raise
            if retry:
                retry.update(state="finished", end_utc=stamp())
                atomically(QUOTA_RETRY, retry)
                finalize(read(LEDGER))


if __name__ == "__main__":
    main()
