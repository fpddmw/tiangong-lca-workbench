#!/usr/bin/env python3
"""Unified v3 campaign runner: Gate 1-5 preflight, safe AGY smoke tests, and resumable formal execution."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

from evaluate_capsule_v3 import compute_production_kpis, read
from native_bench import agy_driver, live_runner as host
from native_bench.control_state import check_resume_receipt, compute_run_fingerprint
from native_bench.export_public_view import verify as verify_public
from native_bench.live_runner_v3 import ALL_HOSTS, STAGE_ROOT, load_methods, run_v3
from native_bench.offline_lca_cli import atomically


ROOT = Path(__file__).resolve().parent
READINESS_DIR = ROOT / "out" / "v3_readiness"
FORMAL_DIR = ROOT / "out" / "v3_formal"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def _cell_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _required_families_for_scope(cfg: dict, exp_scope: str = None) -> set:
    if exp_scope in (None, "all"):
        keys = ("exp1", "exp2a", "exp2b", "exp3", "exp4b")
    else:
        keys = (exp_scope,)
    fams = set()
    exps = cfg.get("experiments", {})
    for k in keys:
        if k not in exps:
            continue
        ed = exps[k]
        if "family" in ed:
            fams.add(ed["family"])
        for row in ed.get("model_matrix", []):
            fams.add(row["family"])
        for row in ed.get("native_baselines", []):
            fams.add(row["family"])
    return fams


HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
RETROSPECTIVE_REPORTS = {
    "exp4": ("exp4_audit", "retrospective_audit"),
    "exp4a": ("exp4a_funnel_audit", "audit_output"),
    "exp4c": ("exp4c_meta_replay", "replay_output"),
}
RETROSPECTIVE_LABELS = {label for label, _ in RETROSPECTIVE_REPORTS.values()}
_READ_FROM_ARTIFACT = object()


def _is_sha256(value):
    return isinstance(value, str) and bool(HEX64_RE.fullmatch(value))


def _attested_payload(label, data, readiness_dir, artifact_path):
    att_path = readiness_dir / "retrospective_attestation_manifest.json"
    try:
        att = json.loads(att_path.read_bytes())[label]
        filename = att["artifact"]
        expected_sha = att["artifact_sha256"]
        if type(filename) is not str or not filename or Path(filename).name != filename:
            raise ValueError("invalid artifact filename")
        if not _is_sha256(expected_sha):
            raise ValueError("invalid artifact SHA-256")
        target = Path(artifact_path) if artifact_path is not None else readiness_dir / filename
        if target.name != filename:
            raise ValueError(f"artifact filename mismatch for {target}")
        raw = target.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_sha:
            raise ValueError(f"artifact SHA-256 attestation mismatch for {target}")
        payload = json.loads(raw)
        payload_json = _canonical_json(payload)
        _canonical_json(att)
        if data is not _READ_FROM_ARTIFACT and payload_json != _canonical_json(data):
            raise ValueError(f"payload diverges from attested artifact {target}")
        return payload, att
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise RuntimeError(f"Readiness {label}: {exc}") from exc


def _canonical_json(data):
    return json.dumps(data, sort_keys=True, allow_nan=False)


def _is_count(value):
    return type(value) is int and value >= 0


def _valid_snapshots(snaps) -> bool:
    return (
        isinstance(snaps, dict)
        and bool(snaps)
        and all(
            isinstance(v, dict)
            and _is_sha256(v.get("consistent_snapshot_sha256"))
            and _is_sha256(v.get("main_file_sha256"))
            for v in snaps.values()
        )
    )


def _validate_readiness_artifact(label: str, data, cfg: dict, *, readiness_dir: Path = None, artifact_path: Path = None):
    rdir = Path(readiness_dir) if readiness_dir is not None else READINESS_DIR
    if label in RETROSPECTIVE_LABELS:
        data, att = _attested_payload(label, data, rdir, artifact_path)
    if label == "heldout_self_test":
        expected_caps = cfg["suites"]["heldout"]["capsules"]
        if not isinstance(data, list) or len(data) != len(expected_caps):
            raise RuntimeError(f"Readiness {label} must match heldout capsules {expected_caps}")
        got_caps = [x.get("capsule") for x in data if isinstance(x, dict)]
        if got_caps != expected_caps:
            raise RuntimeError(f"Readiness {label} capsule mismatch: {got_caps} != {expected_caps}")
        sroot = ROOT / cfg["suites"]["heldout"]["root"]
        for row in data:
            cap = row["capsule"]
            expected_cases = json.loads((sroot / cap / "private/self_test_cases.json").read_text(encoding="utf-8"))
            cases = row.get("cases") or []
            got_sig = [(c.get("id"), c.get("class"), c.get("stage"), c.get("passed") is True) for c in cases if isinstance(c, dict)]
            exp_sig = [(ec["id"], ec["class"], ec["stage"], True) for ec in expected_cases]
            if got_sig != exp_sig or int(row.get("tests_passed", 0)) != len(expected_cases):
                raise RuntimeError(f"Readiness {label} case identity/pass mismatch for {cap}")
            if (row.get("spoilers") or {}).get("spoiler_hits", 1) != 0:
                raise RuntimeError(f"Readiness {label} spoiler check failed for {cap}")
        return
    if not isinstance(data, dict) or not data:
        raise RuntimeError(f"Readiness {label} must be a non-empty JSON object")
    if data.get("status") != "passed":
        raise RuntimeError(f"Readiness artifact {label} failed: status={data.get('status')!r}")

    if label == "exp2a_self_test":
        wdir = ROOT / cfg["experiments"]["exp2a"]["workload_dir"]
        sc_path = wdir / "scenarios.json"
        if not sc_path.is_file():
            raise RuntimeError(f"Missing configured Exp2A scenarios: {sc_path}")
        scenarios = json.loads(sc_path.read_text(encoding="utf-8"))
        if data.get("scenario_count") != len(scenarios) or data.get("scenarios_sha256") != _sha256_file(sc_path):
            raise RuntimeError(f"Readiness {label} stale or hash mismatch against {sc_path}")
        sim = data.get("protocol_simulation_summary")
        if not isinstance(sim, dict) or set(cfg["experiments"]["exp2a"]["methods"]) - set(sim.keys()):
            raise RuntimeError(f"Readiness {label} missing protocol_simulation_summary for configured methods")
    elif label == "exp2b_self_test":
        wdir = ROOT / cfg["experiments"]["exp2b"]["workload_dir"]
        for key, fn in (
            ("queue_sha256", "queue_48_deliverables.json"),
            ("d0_sha256", "D0_shared_64.json"),
            ("d0_metadata_sha256", "D0_metadata.json"),
        ):
            fp = wdir / fn
            if not fp.is_file() or data.get(key) != _sha256_file(fp):
                raise RuntimeError(f"Readiness {label} stale/missing {key} against {fp}")
        if data.get("d0_node_count") != 64 or data.get("queue_total") != 48:
            raise RuntimeError(f"Readiness {label} invalid counts")
    elif label in RETROSPECTIVE_LABELS:
        snaps = data.get("snapshots")
        if not _valid_snapshots(snaps):
            raise RuntimeError(f"Readiness {label} invalid or non-hex64 WAL snapshot digests")
        if att.get("snapshots") != snaps:
            raise RuntimeError(f"Readiness {label} snapshot attestation mismatch")
        if label == "exp4_audit":
            cohorts = data.get("cohorts")
            if not isinstance(cohorts, dict) or not cohorts:
                raise RuntimeError(f"Readiness {label} invalid cohorts")
            inv = {}
            for key, cohort in cohorts.items():
                counts = cohort.get("table_counts") if isinstance(cohort, dict) else None
                if not isinstance(counts, dict) or not all(_is_count(counts.get(k)) for k in ("work_tasks", "work_runs")):
                    raise RuntimeError(f"Readiness {label} invalid cohort counts for {key}")
                inv[key] = {k: counts[k] for k in ("work_tasks", "work_runs")}
            if _canonical_json(inv) != _canonical_json(att.get("invariants")):
                raise RuntimeError(f"Readiness {label} cohort invariant mismatch")
        elif label == "exp4a_funnel_audit":
            cats = data.get("root_cause_taxonomy_6cat")
            tot_u = data.get("total_unique_requests")
            rf_tot = data.get("runtime_friction_total")
            cohorts = data.get("cohort_counts")
            inv = {"total_unique_requests": tot_u, "runtime_friction_total": rf_tot, "cohort_counts": cohorts}
            if (
                not _is_count(tot_u) or tot_u == 0
                or not _is_count(rf_tot)
                or not isinstance(cats, dict) or len(cats) != 6
                or not all(isinstance(row, dict) and _is_count(row.get("raw_requests"))
                           and _is_count(row.get("runtime_friction_requests"))
                           and row["runtime_friction_requests"] <= row["raw_requests"] for row in cats.values())
                or sum(row["raw_requests"] for row in cats.values()) != tot_u
                or sum(row["runtime_friction_requests"] for row in cats.values()) != rf_tot
                or not isinstance(cohorts, dict) or not all(_is_count(n) for n in cohorts.values())
                or sum(cohorts.values()) != tot_u
                or _canonical_json(inv) != _canonical_json(att.get("invariants"))
            ):
                raise RuntimeError(f"Readiness {label} count invariant mismatch")
        elif label == "exp4c_meta_replay":
            pop = data.get("event_population")
            parts = ("stop_runs", "inconclusive_poll_runs", "terminal_failed_without_stop")
            total_key = "total_non_succeeded_runs"
            if not isinstance(pop, dict) or not all(_is_count(pop.get(k)) for k in (*parts, total_key)):
                raise RuntimeError(f"Readiness {label} invalid event partition counts")
            inv = {k: pop[k] for k in (*parts, total_key)}
            if (inv[total_key] == 0 or sum(inv[k] for k in parts) != inv[total_key]
                    or _canonical_json(inv) != _canonical_json(att.get("invariants"))):
                raise RuntimeError(f"Readiness {label} event partition invariant mismatch")
            if data.get("adjudicated_labels_sha256"):
                adj_p = ROOT / cfg["experiments"]["exp4c"].get("adjudicated_labels", "workloads_v3/exp4c_adjudicated_labels.json")
                if not adj_p.is_file() or data.get("adjudicated_labels_sha256") != _sha256_file(adj_p):
                    raise RuntimeError(f"Readiness {label} adjudicated labels SHA-256 mismatch")
    elif label == "exp4b_self_test":
        from build_exp4b_evolution import compute_family_bundle_hash
        wdir = ROOT / cfg["experiments"]["exp4b"]["workload_dir"]
        mpath = wdir / "manifest.json"
        if not mpath.is_file() or data.get("manifest_sha256") != _sha256_file(mpath):
            raise RuntimeError(f"Readiness {label} manifest hash mismatch against {mpath}")
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        fams = manifest.get("families") or []
        got_hashes = data.get("family_hashes") or {}
        if int(data.get("family_count", 0)) != len(fams) or len(fams) != 6:
            raise RuntimeError(f"Readiness {label} invalid family_count")
        for fid in fams:
            if got_hashes.get(fid) != compute_family_bundle_hash(wdir / fid):
                raise RuntimeError(f"Readiness {label} stale family bundle hash for {fid}")
    elif label == "multirater_self_test":
        pack_path = ROOT / cfg["experiments"]["exp4"]["multirater_pack"]
        if int(data.get("n_items", 0)) != 36 or not pack_path.is_file() or data.get("review_items_sha256") != _sha256_file(pack_path):
            raise RuntimeError(f"Readiness {label} stale or hash mismatch against {pack_path}")


def verify_snapshot_manifest(cap_dir: Path) -> dict:
    """Verify sealed Held-Out SHA-256 snapshot_manifest.json matches exact on-disk file tree."""
    mpath = cap_dir / "snapshot_manifest.json"
    if not mpath.is_file():
        raise RuntimeError(f"Missing snapshot_manifest.json in {cap_dir}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    expected = manifest.get("files", {})
    actual = {}
    for p in sorted(cap_dir.rglob("*")):
        rel = p.relative_to(cap_dir).as_posix()
        if p.is_file() and rel != "snapshot_manifest.json":
            actual[rel] = _sha256_file(p)
    if actual != expected:
        diff_keys = sorted(set(actual) ^ set(expected))
        changed = [k for k in set(actual) & set(expected) if actual[k] != expected[k]]
        raise RuntimeError(f"Snapshot manifest mismatch for {cap_dir.name}: missing/extra={diff_keys}, modified={changed}")
    return {"capsule": cap_dir.name, "files_verified": len(actual), "protocol": manifest.get("protocol"), "manifest_sha256": _sha256_file(mpath)}


def run_preflight(cfg: dict, *, exp_scope: str = None, dry: bool = False, allow_unconfined_agy: bool = False) -> dict:
    """Execute Gate 1-4 deterministic preflight checks scoped to requested experiment(s)."""
    READINESS_DIR.mkdir(parents=True, exist_ok=True)
    report = {"checked_utc": datetime.now(timezone.utc).isoformat(), "exp_scope": exp_scope or "all", "gates": {}, "status": "running"}

    # Gate 1: Dev & Held-Out (H1-H8) public view + sealed SHA-256 manifests
    suite_checks = {"dev": [], "heldout": []}
    for sname, key in (("dev", "dev"), ("heldout", "heldout")):
        sdef = cfg["suites"][key]
        sroot = ROOT / sdef["root"]
        for cname in sdef["capsules"]:
            cdir = sroot / cname
            pub = verify_public(cdir / "public_task")
            if pub["spoiler_hits"] != 0:
                raise RuntimeError(f"Spoiler leak in {cname}/public_task: {pub}")
            entry = {"capsule": cname, "spoilers": pub["spoiler_hits"], "public_files": pub["files"]}
            if sdef.get("require_manifest"):
                entry["manifest"] = verify_snapshot_manifest(cdir)
            suite_checks[sname].append(entry)
    report["gates"]["gate1_suites_and_manifests"] = suite_checks

    # Gate 2: All 15 v3 method specs dry-checked against clean StageV3 + Seatbelt sandbox
    methods = load_methods()
    dry_checks = []
    h1 = ROOT / cfg["suites"]["heldout"]["root"] / "H1"
    host_map = {
        "Native_Codex": "Codex",
        "Native_AGY_Gemini": "AGY_Gemini",
        "Native_AGY_Opus": "AGY_Opus",
    }
    for mname, mspec in methods.items():
        fam = host_map.get(mname, "Codex")
        out_p = ROOT / "out/v3_preflight" / f"dry_{mname.replace(' ', '_')}.json"
        res = run_v3(h1, mname, "A", fam, 1, out_p, dry=True)
        if res["status"] != "dry_checked":
            raise RuntimeError(f"Dry preflight failed for {mname} ({fam}): {res}")
        dry_checks.append({"method": mname, "host": fam, "status": res["status"], "phases": sorted(res["phases"].keys())})
    report["gates"]["gate2_methods_and_sandboxes"] = {"method_count": len(dry_checks), "checks": dry_checks}

    # Gate 3: Exp 2A, Exp 2B, Exp 4/4A/4B/4C, Multi-Rater readiness artifacts & schemas
    required_readiness = {
        "heldout_self_test": READINESS_DIR / "heldout_v3_self_test.json",
        "exp2a_self_test": READINESS_DIR / "exp2a_self_test.json",
        "exp2b_self_test": READINESS_DIR / "exp2b_self_test.json",
        "exp4b_self_test": READINESS_DIR / "exp4b_self_test.json",
        "multirater_self_test": READINESS_DIR / "multirater_self_test.json",
        **{label: ROOT / cfg["experiments"][key][field] for key, (label, field) in RETROSPECTIVE_REPORTS.items()},
    }
    readiness_status = {}
    for label, p in required_readiness.items():
        if not p.is_file():
            raise RuntimeError(f"Missing readiness artifact: {p}")
        data = _READ_FROM_ARTIFACT if label in RETROSPECTIVE_LABELS else json.loads(p.read_text(encoding="utf-8"))
        _validate_readiness_artifact(label, data, cfg, readiness_dir=p.parent, artifact_path=p)
        readiness_status[label] = {"path": str(p), "verified": True}
    report["gates"]["gate3_workloads_and_audits"] = readiness_status

    # Gate 4: Scoped host binary & AGY quarantine enforcement (zero live LLM spawns in preflight)
    req_fams = _required_families_for_scope(cfg, exp_scope)
    codex_bin = next((p for p in host.CODEX if Path(p).is_file()), None)
    dsh_bin = str(host.DSH) if Path(host.DSH).is_file() else None
    need_agy = bool(req_fams & {"AGY_Gemini", "AGY_Opus"})
    if not dry and "Codex" in req_fams and not codex_bin:
        raise RuntimeError(f"Required Codex binary not found in {host.CODEX}")
    if not dry and "DSH" in req_fams and not dsh_bin:
        raise RuntimeError(f"Required DSH binary not found at {host.DSH}")

    if need_agy and not dry:
        if not cfg.get("experiments", {}).get("exp3", {}).get("agy_formal_enabled", False):
            raise PermissionError(
                "AGY formal cells are disabled (P0-2): ConversationService lacks host-enforced filesystem confinement."
            )
        agy_svc = agy_driver.check_agy_service()
        if not agy_svc.get("reachable"):
            raise RuntimeError(f"Antigravity service not reachable for AGY_Gemini / AGY_Opus: {agy_svc}")
        if exp_scope is not None and not allow_unconfined_agy:
            raise PermissionError(
                "AGY cells blocked (P0-2): ConversationService lacks host-transport Seatbelt enforcement."
            )
    else:
        reason = "dry mode offline check" if dry else f"AGY disabled / not in formal scope={exp_scope}"
        agy_svc = {"skipped": True, "reason": reason}

    report["gates"]["gate4_host_endpoints"] = {
        "required_families": sorted(req_fams),
        "agy_service": agy_svc,
        "codex_binary": codex_bin,
        "dsh_binary": dsh_bin,
        "hosts_configured": ALL_HOSTS,
    }

    report["status"] = "passed"
    if not dry:
        atomically(READINESS_DIR / "preflight_summary.json", report)
    else:
        atomically(ROOT / "out/v3_preflight/preflight_summary.json", report)
    print(
        f"Preflight passed (scope={exp_scope or 'all'}): dev ({len(suite_checks['dev'])}), "
        f"heldout ({len(suite_checks['heldout'])}, manifest SHA-256 sealed), "
        f"{len(dry_checks)}/15 method sandboxes, AGY={agy_svc.get('reachable', 'skipped')}"
    )
    return report


def run_smoke_agy(cfg: dict, *, dry: bool = False, allow_unconfined_agy: bool = False) -> dict:
    """Run one minimal 1-turn live smoke ping each on AGY_Gemini and AGY_Opus (or dry check without overwriting receipt)."""
    if dry:
        out_p = ROOT / "out/v3_preflight/agy_smoke_dry.json"
        summary = {"checked_utc": datetime.now(timezone.utc).isoformat(), "status": "dry_checked", "smoke_runs": []}
        atomically(out_p, summary)
        print("AGY smoke dry-check passed cleanly (zero RPC calls).")
        return summary

    READINESS_DIR.mkdir(parents=True, exist_ok=True)
    receipts = []
    for fam in ("AGY_Gemini", "AGY_Opus"):
        model_id = ALL_HOSTS[fam]["model"]
        stage_dir = STAGE_ROOT / f"smoke_{fam.lower()}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        (stage_dir / "smoke_note.txt").write_text("AGY routing smoke verification file.\n", encoding="utf-8")
        drv = agy_driver.AGYConversationDriver(
            model_id,
            native_orchestrator=False,
            archive_on_close=True,
            allow_unconfined_transport=allow_unconfined_agy,
        )
        try:
            prompt = (
                f"Working directory: {stage_dir}\n\n"
                "Do NOT modify any files outside this directory. Reply with a single short line confirming you are active."
            )
            info = drv.run_prompt(title=f"v3-smoke-{fam}", prompt_text=prompt, allowed_stage_root=stage_dir, timeout_seconds=120)
            info["family"] = fam
            receipts.append(info)
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)

    summary = {"checked_utc": datetime.now(timezone.utc).isoformat(), "status": "passed", "smoke_runs": receipts}
    atomically(READINESS_DIR / "agy_smoke_receipt.json", summary)
    for r in receipts:
        print(f"AGY smoke {r['family']}: conv={r['conversation_id']}, model={r['model_readback']}, "
              f"archived={r['archived']}, isolation={r['transcript_isolation_audit']}, metering_complete={r['metering_complete']}")
    return summary


def _run_one_spec_cell(args_tuple: tuple):
    idx, cdir_str, method, track, family, seed, rfile_str, fp, resume, dry, allow_unconfined_agy = args_tuple
    cdir = Path(cdir_str)
    rfile = Path(rfile_str)
    with _cell_lock(rfile.parent / ".cell.lock"):
        reused, prior_attempts = check_resume_receipt(rfile, resume=resume, dry=dry, fingerprint=fp)
        if reused is not None:
            return idx, reused, True
        res = run_v3(
            cdir,
            method,
            track,
            family,
            seed,
            rfile,
            dry=dry,
            cold_cost_usd=None,
            run_fingerprint=fp,
            prior_attempts=prior_attempts,
            allow_unconfined_agy=False if not dry else allow_unconfined_agy,
        )
        return idx, res, False


def _run_spec_matrix(
    exp_key: str,
    specs: list,
    *,
    resume: bool,
    dry: bool,
    allow_unconfined_agy: bool = False,
    workers: int = 1,
):
    out_root = (ROOT / "out" / "v3_preflight" / exp_key) if dry else (FORMAL_DIR / exp_key)
    out_root.mkdir(parents=True, exist_ok=True)
    held_root = ROOT / "capsules_v3_heldout"
    manifest_cache = {}
    methods = load_methods()
    runner_hash = _sha256_file(ROOT / "native_bench/live_runner_v3.py")
    eval_hash = _sha256_file(ROOT / "evaluate_capsule_v3.py")

    tasks = []
    for idx, (cap, method, track, family, seed) in enumerate(specs):
        if not dry and family in {"AGY_Gemini", "AGY_Opus"}:
            raise PermissionError(
                f"AGY formal cells are disabled (P0-2) until host-enforced filesystem confinement exists: {family}"
            )
        cdir = held_root / cap
        if cap not in manifest_cache:
            manifest_cache[cap] = verify_snapshot_manifest(cdir)
        fp = compute_run_fingerprint({
            "exp": exp_key,
            "capsule": cap,
            "manifest_sha256": manifest_cache[cap]["manifest_sha256"],
            "method": methods[method],
            "track": track,
            "family": family,
            "model": ALL_HOSTS[family]["model"],
            "seed": seed,
            "runner_hash": runner_hash,
            "eval_hash": eval_hash,
        })
        rfile = out_root / f"{cap}__{method.replace(' ', '_')}__{track}__{family}__seed{seed}" / "result.json"
        tasks.append((idx, str(cdir), method, track, family, seed, str(rfile), fp, resume, dry, allow_unconfined_agy))

    if workers <= 1:
        results = [_run_one_spec_cell(t)[1] for t in tasks]
    else:
        results = [None] * len(tasks)
        done_cnt = 0
        total_cnt = len(tasks)
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_run_one_spec_cell, t): t for t in tasks}
            for fut in as_completed(futs):
                idx, res, was_reused = fut.result()
                results[idx] = res
                done_cnt += 1
                if not was_reused:
                    cap, method, _, family, _ = specs[idx]
                    print(
                        f"[{exp_key}] done {done_cnt}/{total_cnt}: {cap} {method} {family} status={res.get('status')}",
                        flush=True,
                    )

    atomically(out_root / "campaign_index.json", {"experiment": exp_key, "dry": dry, "total_runs": len(results), "results": results})
    return results


def _dry_check_retrospective(cfg: dict, exp_key: str, artifact_path: Path):
    """Validate retrospective artifact existence/schema under --dry without touching source DBs or out/v3_readiness."""
    out_p = ROOT / "out" / "v3_preflight" / exp_key / "result.json"
    label, _ = RETROSPECTIVE_REPORTS[exp_key]
    _validate_readiness_artifact(label, _READ_FROM_ARTIFACT, cfg, readiness_dir=artifact_path.parent, artifact_path=artifact_path)
    rec = {"experiment": exp_key, "status": "dry_checked", "artifact": str(artifact_path), "verified": True}
    out_p.parent.mkdir(parents=True, exist_ok=True)
    atomically(out_p, rec)
    return rec


def run_formal_exp(cfg: dict, exp_key: str, *, resume: bool, dry: bool, allow_unconfined_agy: bool = False, workers: int = 1):
    if exp_key == "exp1":
        e = cfg["experiments"]["exp1"]
        tb_caps = e.get("primary_track_b_capsules", e["ablation_capsules"])
        specs = [
            (c, m, tr, e["family"], s)
            for m in e["primary_methods"]
            for tr in e["primary_tracks"]
            for c in (e["primary_capsules"] if tr == "A" else tb_caps)
            for s in e["primary_seeds"]
        ] + [
            (c, m, tr, e["family"], s)
            for m in e["ablation_methods"]
            for c in e["ablation_capsules"]
            for tr in e["ablation_tracks"]
            for s in e["ablation_seeds"]
        ]
        return _run_spec_matrix("exp1", specs, resume=resume, dry=dry, allow_unconfined_agy=allow_unconfined_agy, workers=workers)

    if exp_key == "exp3":
        e = cfg["experiments"]["exp3"]
        specs = []
        for row in e["model_matrix"]:
            for m in e["harness_methods"]:
                for c in row["capsules"]:
                    for tr in row["tracks"]:
                        specs.append((c, m, tr, row["family"], 1))
        for row in e["native_baselines"]:
            for c in row["capsules"]:
                for tr in row["tracks"]:
                    specs.append((c, row["method"], tr, row["family"], 1))
        return _run_spec_matrix("exp3", specs, resume=resume, dry=dry, allow_unconfined_agy=allow_unconfined_agy, workers=workers)

    if exp_key == "exp2a":
        from native_bench.live_exp2_runners import run_live_exp2a
        return run_live_exp2a(cfg, resume=resume, dry=dry)

    if exp_key == "exp2b":
        from native_bench.live_exp2_runners import run_live_exp2b
        return run_live_exp2b(cfg, resume=resume, dry=dry)

    if exp_key == "exp4":
        if dry:
            return _dry_check_retrospective(cfg, "exp4", ROOT / cfg["experiments"]["exp4"]["retrospective_audit"])
        from audit_exp4_production import main as run_4_audit
        run_4_audit()
        return {"experiment": "exp4", "status": "verified"}

    if exp_key == "exp4a":
        if dry:
            return _dry_check_retrospective(cfg, "exp4a", ROOT / cfg["experiments"]["exp4a"]["audit_output"])
        from build_exp4a_funnel_audit import main as run_4a
        run_4a()
        return {"experiment": "exp4a", "status": "verified"}

    if exp_key == "exp4b":
        from native_bench.live_exp4b_runner import run_live_exp4b
        return run_live_exp4b(cfg, resume=resume, dry=dry)

    if exp_key == "exp4c":
        if dry:
            return _dry_check_retrospective(cfg, "exp4c", ROOT / cfg["experiments"]["exp4c"]["replay_output"])
        from build_exp4c_meta_replay import main as run_4c
        run_4c()
        return {"experiment": "exp4c", "status": "verified"}

    raise ValueError(f"Unknown experiment key: {exp_key}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=ROOT / "configs/experiments_v3.json")
    p.add_argument("--preflight", action="store_true")
    p.add_argument("--smoke-agy", action="store_true")
    p.add_argument("--exp", choices=("exp1", "exp2a", "exp2b", "exp3", "exp4", "exp4a", "exp4b", "exp4c", "all"), default=None)
    p.add_argument("--run", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--dry", action="store_true")
    p.add_argument("--workers", type=int, default=1, help="Parallel worker processes for spec-matrix campaigns (exp1/exp3).")
    p.add_argument("--approve-formal", action="store_true", help="Explicit formal-run approval token required for non-dry --run.")
    p.add_argument(
        "--allow-unconfined-agy-transport",
        action="store_true",
        help="Explicit opt-in acknowledging AGY ConversationService uses post-turn transcript allowlist rather than Seatbelt.",
    )
    args = p.parse_args(argv)

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    try:
        if args.preflight:
            run_preflight(cfg, exp_scope=args.exp, dry=args.dry, allow_unconfined_agy=args.allow_unconfined_agy_transport)
            return
        if args.smoke_agy:
            if not args.dry:
                if not args.approve_formal:
                    raise PermissionError("Live --smoke-agy requires explicit --approve-formal authorization.")
                if not args.allow_unconfined_agy_transport:
                    raise PermissionError("Live --smoke-agy requires --allow-unconfined-agy-transport (P0-2).")
            run_smoke_agy(cfg, dry=args.dry, allow_unconfined_agy=args.allow_unconfined_agy_transport)
            return
        if args.exp and args.run:
            if not args.dry and not args.approve_formal:
                raise PermissionError(
                    "Formal --run execution requires explicit --approve-formal authorization (pass --dry for sandbox verification)."
                )
            run_preflight(cfg, exp_scope=args.exp, dry=args.dry, allow_unconfined_agy=args.allow_unconfined_agy_transport)
            keys = ("exp1", "exp2a", "exp2b", "exp3", "exp4", "exp4a", "exp4b", "exp4c") if args.exp == "all" else (args.exp,)
            for k in keys:
                res = run_formal_exp(
                    cfg,
                    k,
                    resume=args.resume,
                    dry=args.dry,
                    allow_unconfined_agy=args.allow_unconfined_agy_transport,
                    workers=max(1, int(args.workers)),
                )
                if isinstance(res, list):
                    deferred = [r for r in res if r.get("status") in {"deferred", "quota_blocked", "blocked_agy_isolation"}]
                    failed = [
                        r for r in res
                        if r.get("status") not in {"completed", "dry_checked", "deferred", "quota_blocked", "blocked_agy_isolation"}
                    ]
                    ok_cnt = len(res) - len(deferred) - len(failed)
                    print(f"{k}: total={len(res)}, ok={ok_cnt}, deferred={len(deferred)}, failed={len(failed)}")
                    if failed:
                        sys.exit(1)
                    if res and ok_cnt == 0:
                        sys.exit(2)
            return
    except PermissionError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        sys.exit(2)
    p.print_help()
    sys.exit(2)


if __name__ == "__main__":
    main()
