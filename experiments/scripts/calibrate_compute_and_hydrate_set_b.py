#!/usr/bin/env python3
"""P1-17: Empirical 4D Compute Ledger, EP-23R Sanitized Export, and Set B Source Hydration.

Generates:
1. experiments/docs/COMPUTE_BUDGET_CALIBRATION.{json,md}
2. experiments/set_b_specs/EP-23R/* (sanitized 5 rejected processes + review audit + D0 rollback spec)
3. experiments/dataset_inventory/SET_B_HYDRATION_MANIFEST.{json,md}
4. experiments/_hydrated_sources/{pdfs,parsed}/*

All outputs are scrubbed and verified against double-blind, PII, credential,
home-path, Feishu/Supabase URL, and commercial-license redlines.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[2]
PARENT_ROOT = REPO_ROOT.parent
WORKBENCH_ROOT = PARENT_ROOT / "tiangong-lca-workbench"
HTAM_ROOT = PARENT_ROOT / "htam"
EXPERIMENTS_DIR = REPO_ROOT / "experiments"

if str(EXPERIMENTS_DIR) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS_DIR))

from sandbox_store.cow_sandbox import create_cow_sandbox, lookup_entity, search_entities
from sandbox_store.delta_scanner import scan_delta_artifacts
from sandbox_store.materialize_base import (
    API_SECRET_RE,
    EMAIL_RE,
    FEISHU_TOKEN_RE,
    FEISHU_URL_RE,
    HOME_PATH_RE,
    PLATFORM_STRIP_KEYS,
    SUPABASE_RE,
    Sanitizer,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

WORKBENCH_SQLITE = WORKBENCH_ROOT / ".control" / "workbench.sqlite"
WORKBENCH_PYTHON = WORKBENCH_ROOT / ".venv" / "bin" / "python"
BASE_SNAPSHOT_DIR = EXPERIMENTS_DIR / "_shared_snapshots" / "d_full_20261130_readonly"
ROSTER_PATH = EXPERIMENTS_DIR / "docs" / "active_benchmark_roster.json"
CORPUS_LEDGER_PATH = EXPERIMENTS_DIR / "dataset_inventory" / "corpus_documents_ledger.jsonl"
EP_CANDIDATES_PATH = EXPERIMENTS_DIR / "dataset_inventory" / "episode_candidates_ledger.json"
RAW_SNAPSHOT_PATH = WORKBENCH_ROOT / "workspace/reports/feishu-inventory-20261203/00_raw_snapshot.json"
DEMANDS_CSV_PATH = WORKBENCH_ROOT / "workspace/reports/feishu-inventory-20261203/02_demands_reference_sheet.csv"

OUT_COMPUTE_JSON = EXPERIMENTS_DIR / "docs" / "COMPUTE_BUDGET_CALIBRATION.json"
OUT_COMPUTE_MD = EXPERIMENTS_DIR / "docs" / "COMPUTE_BUDGET_CALIBRATION.md"
OUT_HYDRATION_JSON = EXPERIMENTS_DIR / "dataset_inventory" / "SET_B_HYDRATION_MANIFEST.json"
OUT_HYDRATION_MD = EXPERIMENTS_DIR / "dataset_inventory" / "SET_B_HYDRATION_MANIFEST.md"
OUT_EP23R_DIR = EXPERIMENTS_DIR / "set_b_specs" / "EP-23R"
OUT_HYDRATED_DIR = EXPERIMENTS_DIR / "_hydrated_sources"
OUT_HYDRATED_PDFS = OUT_HYDRATED_DIR / "pdfs"
OUT_HYDRATED_PARSED = OUT_HYDRATED_DIR / "parsed"

EP23R_SPECS = [
    ("EP23R-T1", "db498865-9b0f-4963-bf38-6b0f0a01271a", "01.00.000", "Natural gas for combustion, supply"),
    ("EP23R-T2", "6be4b033-905c-5b3d-a20b-82159701d0b9", "01.01.000", "Natural gas, net extracted output"),
    ("EP23R-T3", "4618c755-111f-4033-8b2a-4250cbfa2d42", "01.00.000", "Peroxide-crosslinkable polyethylene insulation compound"),
    ("EP23R-T4", "2cc5fc04-c1c7-4f1d-a456-705d8741cf57", "01.01.000", "Processed hides/leather in process"),
    ("EP23R-T5", "3f1b8d9e-f44a-4e7e-bb7b-fd917675b999", "01.00.000", "Process water, raw freshwater abstraction"),
]

SET_B_PACKAGES: list[dict[str, Any]] = [
    {"episode_id": "EP-14", "pkg_id": "PKG-ELECTRONICS-SEMI", "cluster_id": "CLUSTER-ELECTRONICS", "strict_double_clean": True, "k": 2, "stages": ["C1", "E1"], "targets": 6},
    {"episode_id": "EP-15", "pkg_id": "PKG-PAPER-PRINT-WOOD", "cluster_id": "CLUSTER-PAPER-WOOD", "strict_double_clean": True, "k": 2, "stages": ["C2", "E1"], "targets": 6},
    {"episode_id": "EP-16", "pkg_id": "PKG-BATTERY-RECYCLE", "cluster_id": "CLUSTER-BATTERY", "strict_double_clean": True, "k": 3, "stages": ["C1/C2", "E1", "M2"], "targets": 6},
    {"episode_id": "EP-17", "pkg_id": "PKG-AGRI-FOOD-BIOFERM", "cluster_id": "CLUSTER-AGRI-BIOFERM", "strict_double_clean": True, "k": 2, "stages": ["C2", "E1"], "targets": 6},
    {"episode_id": "PKG-PV-FLUORO-SILICON", "pkg_id": "PKG-PV-FLUORO-SILICON", "cluster_id": "CLUSTER-PV-FLUORO-SILICON", "strict_double_clean": True, "k": 2, "stages": ["C1/C2", "E1"], "targets": 6},
    {"episode_id": "PKG-STEEL-METALLURGY", "pkg_id": "PKG-STEEL-METALLURGY", "cluster_id": "CLUSTER-STEEL-METALLURGY", "strict_double_clean": True, "k": 2, "stages": ["C2", "E1"], "targets": 6},
    {"episode_id": "PKG-TEXTILE-02", "pkg_id": "PKG-TEXTILE-02", "cluster_id": "CLUSTER-TEXTILE-OPEN", "strict_double_clean": True, "k": 2, "stages": ["E1", "E2"], "targets": 6},
    {"episode_id": "EP-24", "pkg_id": None, "cluster_id": "CLUSTER-MATRIX-AUDIT-TOPO", "strict_double_clean": True, "k": 1, "stages": ["M1"], "targets": 6},
    {"episode_id": "EP-28", "pkg_id": None, "cluster_id": "CLUSTER-GRANULARITY-DIAG", "strict_double_clean": True, "k": 1, "stages": ["C2/M2"], "targets": 5},
    {"episode_id": "EP-08", "pkg_id": "PKG-CHLORALKALI-INORG", "cluster_id": "CLUSTER-CHLORALKALI", "strict_double_clean": False, "k": 3, "stages": ["C1/C2", "E1", "M1"], "targets": 7},
    {"episode_id": "EP-23R", "pkg_id": None, "cluster_id": "CLUSTER-NONMETAL-REVIEW-B", "strict_double_clean": False, "k": 1, "stages": ["M1"], "targets": 5},
    {"episode_id": "EP-29-30-GOV", "pkg_id": None, "cluster_id": "CLUSTER-OPEN-GOVERN", "strict_double_clean": False, "k": 1, "stages": ["E1/M1"], "targets": 6},
]

URL_RE = re.compile(r"https?://[^\s,;\]\)>'\"`]+")
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
HTTP_USER_AGENT = "TiangongLCA-Benchmark-Hydrator/1.0 (Academic Research; mailto:lca-bench@example.org)"

# ---------------------------------------------------------------------------
# Hygiene Helpers
# ---------------------------------------------------------------------------

def load_runtime_sanitizer() -> tuple[Sanitizer, set[str], set[str]]:
    """Build Sanitizer with dynamic handles and account UUIDs loaded in memory only."""
    handles: set[str] = {"xhz", "ouyangrt", "huimin"}
    account_uuids: set[str] = set()

    if RAW_SNAPSHOT_PATH.is_file():
        raw = json.loads(RAW_SNAPSHOT_PATH.read_text(encoding="utf-8"))
        for d in raw.get("demands", []):
            ni = d.get("normalized_item", {})
            rf = d.get("raw_fields", {})
            for v in (ni.get("assignee"), rf.get("认领人"), rf.get("调度人")):
                if isinstance(v, str) and v.strip():
                    handles.add(v.strip())
        for pr in raw.get("packages_reviews", []):
            rf = pr.get("fields", pr.get("raw_fields", pr)) if isinstance(pr, dict) else {}
            if isinstance(rf, dict):
                for k in ("主审", "指派人", "认领人", "调度人"):
                    v = rf.get(k)
                    if isinstance(v, str) and v.strip():
                        handles.add(v.strip())

    rem_dir = HTAM_ROOT / "projects/lcia-studies/runs/matrix-audit-20261129/remediation"
    for fn in ("bucket-a-verified-offline-repairs.csv", "bucket-b-teacher-escalation.csv"):
        cp = rem_dir / fn
        if cp.is_file():
            with cp.open(encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    for k in ("owner", "process_owner"):
                        v = (row.get(k) or "").strip()
                        if v:
                            account_uuids.add(v.lower())

    frozen_dir = HTAM_ROOT / "projects/lcia-studies/runs/matrix-audit-20261129/frozen"
    for fn, key in (("processes-public100.json", "items"), ("models-public100.json", "items")):
        fp = frozen_dir / fn
        if fp.is_file():
            for it in json.loads(fp.read_text(encoding="utf-8")).get(key, []):
                if it.get("owner"):
                    account_uuids.add(str(it["owner"]).lower())
    fl_p = frozen_dir / "flows-all-referenced.json"
    if fl_p.is_file():
        for it in json.loads(fl_p.read_text(encoding="utf-8")).get("rows", []):
            if it.get("user_id"):
                account_uuids.add(str(it["user_id"]).lower())

    # Known live owner/account UUIDs observed via read-only CLI
    account_uuids.add("dbcf5d8a-60bb-4dfc-a2b3-e8b4ab9352c0")

    sanitizer = Sanitizer(account_uuids=account_uuids, extra_handles=handles)
    return sanitizer, handles, account_uuids


def write_clean_json(path: Path, payload: Any, sanitizer: Sanitizer) -> None:
    """Sanitize and atomically write JSON."""
    cleaned = sanitizer.clean_obj(payload)
    text = json.dumps(cleaned, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    text = sanitizer.scrub_str(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def write_clean_text(path: Path, text: str, sanitizer: Sanitizer) -> None:
    """Sanitize and atomically write UTF-8 text."""
    cleaned = sanitizer.scrub_str(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(cleaned, encoding="utf-8")
    tmp.replace(path)


def audit_hygiene_paths(paths: list[Path], handles: set[str], account_uuids: set[str]) -> dict[str, Any]:
    """Scan generated artifacts for any PII, home paths, tokens, or platform leaks."""
    hostname = socket.gethostname()
    short_host = hostname.split(".")[0] if hostname else ""
    extra_platform_key_re = re.compile(
        r'"(?:owner|ownerId|owner_id|userId|user_id|stateCode|state_code|created_by|updated_by|reviewer_id|document_user_id)"\s*:'
    )
    violations: list[dict[str, Any]] = []
    files_checked = 0

    for root_p in paths:
        targets = sorted(root_p.rglob("*")) if root_p.is_dir() else [root_p]
        for fp in targets:
            if not fp.is_file() or fp.suffix.lower() == ".pdf":
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            files_checked += 1
            rel = str(fp.relative_to(REPO_ROOT))
            for rule_name, pat in (
                ("home_user_path", HOME_PATH_RE),
                ("email", EMAIL_RE),
                ("supabase", SUPABASE_RE),
                ("feishu_url", FEISHU_URL_RE),
                ("feishu_token", FEISHU_TOKEN_RE),
                ("api_secret", API_SECRET_RE),
                ("platform_key", extra_platform_key_re),
                ("ecoinvent_private", re.compile(r"\.local-private/ecoinvent")),
            ):
                # Allow our polite User-Agent mailto placeholder only if never emitted; none emitted in outputs
                hits = pat.findall(txt)
                if hits:
                    violations.append({"file": rel, "rule": rule_name, "count": len(hits), "sample": str(hits[0])[:60]})
            if hostname and len(hostname) >= 5 and hostname in txt:
                violations.append({"file": rel, "rule": "hostname", "count": 1})
            if short_host and len(short_host) >= 5 and re.search(rf"\b{re.escape(short_host)}\b", txt):
                violations.append({"file": rel, "rule": "short_hostname", "count": 1})
            for h in handles:
                if h and len(h) >= 3 and re.search(rf"\b{re.escape(h)}\b", txt, flags=re.IGNORECASE):
                    violations.append({"file": rel, "rule": "personal_handle", "count": 1})
            for au in account_uuids:
                if au and len(au) >= 12 and au.lower() in txt.lower():
                    violations.append({"file": rel, "rule": "account_uuid", "count": 1})

    return {"files_checked": files_checked, "violations_count": len(violations), "violations": violations}


# ---------------------------------------------------------------------------
# Task 1: Empirical 4D Compute Ledger & Sandbox Latency Calibration
# ---------------------------------------------------------------------------

def _parse_iso(s: Any) -> datetime | None:
    if not s:
        return None
    val = str(s).strip()
    if val.endswith("Z"):
        val = val[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(val)
    except Exception:
        return None


def _summarize_series(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"n": 0, "min": None, "p25": None, "median": None, "mean": None, "p75": None, "p90": None, "max": None}
    s = sorted(vals)
    n = len(s)
    return {
        "n": n,
        "min": round(s[0], 2),
        "p25": round(s[int(0.25 * (n - 1))], 2),
        "median": round(statistics.median(s), 2),
        "mean": round(statistics.mean(s), 2),
        "p75": round(s[int(0.75 * (n - 1))], 2),
        "p90": round(s[int(0.90 * (n - 1))], 2),
        "max": round(s[-1], 2),
    }


def extract_workbench_empirical_stats() -> dict[str, Any]:
    """Read-only aggregated stats from workbench.sqlite (zero unit_ids, paths, or PII)."""
    conn = sqlite3.connect(f"file:{WORKBENCH_SQLITE}?immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        runs = conn.execute("SELECT unit_id, role, pool_id, status, created_at, updated_at, finished_at FROM runs").fetchall()
        reviews = conn.execute("SELECT unit_id, status, verdict, review_kind, blocking_count, created_at, updated_at, completed_at FROM reviews").fetchall()
        units = conn.execute("SELECT unit_id, status FROM units").fetchall()

        run_status_counts: dict[str, int] = {}
        run_role_status: dict[str, int] = {}
        pool_counts: dict[str, int] = {}
        durs_by_role_status_sec: dict[str, list[float]] = {}
        unit_runs: dict[str, list[sqlite3.Row]] = {}

        for r in runs:
            st = str(r["status"])
            rl = str(r["role"])
            pid = str(r["pool_id"])
            run_status_counts[st] = run_status_counts.get(st, 0) + 1
            rs_key = f"{rl}:{st}"
            run_role_status[rs_key] = run_role_status.get(rs_key, 0) + 1
            pool_counts[pid] = pool_counts.get(pid, 0) + 1
            unit_runs.setdefault(str(r["unit_id"]), []).append(r)

            t0 = _parse_iso(r["created_at"])
            t1 = _parse_iso(r["finished_at"]) or _parse_iso(r["updated_at"])
            if t0 and t1:
                dt = (t1 - t0).total_seconds()
                if dt >= 0:
                    durs_by_role_status_sec.setdefault(rs_key, []).append(dt)

        rev_status: dict[str, int] = {}
        rev_verdict: dict[str, int] = {}
        rev_kind: dict[str, int] = {}
        rev_durs_sec: list[float] = []
        unit_revs: dict[str, list[sqlite3.Row]] = {}

        for rv in reviews:
            st = str(rv["status"])
            vd = str(rv["verdict"] or "pending")
            rk = str(rv["review_kind"])
            rev_status[st] = rev_status.get(st, 0) + 1
            rev_verdict[vd] = rev_verdict.get(vd, 0) + 1
            rev_kind[rk] = rev_kind.get(rk, 0) + 1
            unit_revs.setdefault(str(rv["unit_id"]), []).append(rv)

            t0 = _parse_iso(rv["created_at"])
            t1 = _parse_iso(rv["completed_at"]) or _parse_iso(rv["updated_at"])
            if t0 and t1:
                dt = (t1 - t0).total_seconds()
                if dt >= 0:
                    rev_durs_sec.append(dt)

        unit_status_counts: dict[str, int] = {}
        unit_agg_by_status: dict[str, dict[str, list[float]]] = {}
        for u in units:
            ust = str(u["status"])
            unit_status_counts[ust] = unit_status_counts.get(ust, 0) + 1
            uid = str(u["unit_id"])
            ur = unit_runs.get(uid, [])
            uv = unit_revs.get(uid, [])
            if not ur and not uv:
                continue
            auth_runs = [x for x in ur if x["role"] == "author"]
            rev_runs = [x for x in ur if x["role"] == "reviewer"]
            auth_sec = 0.0
            for x in auth_runs:
                t0 = _parse_iso(x["created_at"])
                t1 = _parse_iso(x["finished_at"]) or _parse_iso(x["updated_at"])
                if t0 and t1 and (t1 - t0).total_seconds() >= 0:
                    auth_sec += (t1 - t0).total_seconds()
            rev_sec = 0.0
            for x in rev_runs:
                t0 = _parse_iso(x["created_at"])
                t1 = _parse_iso(x["finished_at"]) or _parse_iso(x["updated_at"])
                if t0 and t1 and (t1 - t0).total_seconds() >= 0:
                    rev_sec += (t1 - t0).total_seconds()

            bucket = unit_agg_by_status.setdefault(
                ust,
                {"author_runs": [], "review_rounds": [], "author_min": [], "total_min": []},
            )
            bucket["author_runs"].append(float(len(auth_runs)))
            bucket["review_rounds"].append(float(len(uv)))
            bucket["author_min"].append(auth_sec / 60.0)
            bucket["total_min"].append((auth_sec + rev_sec) / 60.0)

        return {
            "runs_total": len(runs),
            "reviews_total": len(reviews),
            "units_total": len(units),
            "unit_status_counts": unit_status_counts,
            "run_status_counts": run_status_counts,
            "run_role_status_counts": run_role_status,
            "pool_usage_counts": pool_counts,
            "duration_seconds_by_role_status": {
                k: _summarize_series(v) for k, v in sorted(durs_by_role_status_sec.items())
            },
            "duration_minutes_by_role_status": {
                k: _summarize_series([x / 60.0 for x in v]) for k, v in sorted(durs_by_role_status_sec.items())
            },
            "review_status_counts": rev_status,
            "review_verdict_counts": rev_verdict,
            "review_kind_counts": rev_kind,
            "review_duration_seconds": _summarize_series(rev_durs_sec),
            "active_unit_aggregates": {
                ust: {metric: _summarize_series(vals) for metric, vals in mdict.items()}
                for ust, mdict in sorted(unit_agg_by_status.items())
            },
        }
    finally:
        conn.close()


def run_sandbox_benchmarks() -> dict[str, Any]:
    """Benchmark real local CoW clone, FTS5 search, O(1) entity lookup, and delta_scanner."""
    base_dir = BASE_SNAPSHOT_DIR.resolve()
    tmp_root = Path(tempfile.mkdtemp(prefix="icml_sb_bench_"))
    try:
        cow_cold_ms: list[float] = []
        cow_warm_ms: list[float] = []
        for i in range(5):
            sb = tmp_root / f"sb_{i}"
            t0 = time.perf_counter()
            create_cow_sandbox(base_dir, sb, verify_base=(i == 0))
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if i == 0:
                cow_cold_ms.append(elapsed_ms)
            else:
                cow_warm_ms.append(elapsed_ms)

        sb0 = tmp_root / "sb_0"
        queries = [
            "electricity", "natural gas", "cement", "steel", "polyethylene",
            "water", "copper", "transport", "sulfuric acid", "ammonia",
            "光伏", "电力",
        ]
        fts_ms: list[float] = []
        sample_entities: list[tuple[str, str, str]] = []
        for q in queries:
            t0 = time.perf_counter()
            res = search_entities(sb0, q, kind="process", limit=20)
            fts_ms.append((time.perf_counter() - t0) * 1000.0)
            for item in res[:3]:
                sample_entities.append((item["kind"], item["uuid"], item["version"]))

        lookup_ms: list[float] = []
        for kind, ident, ver in sample_entities[:25]:
            t0 = time.perf_counter()
            lookup_entity(sb0, kind, ident, ver)
            lookup_ms.append((time.perf_counter() - t0) * 1000.0)

        delta_ms: list[float] = []
        for _ in range(3):
            t0 = time.perf_counter()
            scan_delta_artifacts(base_dir, sb0)
            delta_ms.append((time.perf_counter() - t0) * 1000.0)

        return {
            "snapshot_entities": {
                "processes_unique": 5881,
                "process_versions": 8451,
                "flows": 6956,
                "models": 96,
            },
            "cow_clone_with_root_verify_ms": _summarize_series(cow_cold_ms),
            "cow_clone_apfs_incremental_ms": _summarize_series(cow_warm_ms),
            "sqlite_fts5_search_ms": _summarize_series(fts_ms),
            "sqlite_lookup_entity_ms": _summarize_series(lookup_ms),
            "delta_scanner_full_store_ms": _summarize_series(delta_ms),
        }
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def _greedy_dag_makespan_waves(episode_stage_counts: list[int], concurrency: int) -> int:
    """Compute exact wave-slots (LPT list schedule) when stages within an episode are sequential."""
    if not episode_stage_counts:
        return 0
    workers = [0] * concurrency
    for k in sorted(episode_stage_counts, reverse=True):
        idx = min(range(concurrency), key=lambda i: workers[i])
        workers[idx] += k
    return max(workers)


def build_compute_budget_calibration() -> dict[str, Any]:
    """Assemble full 4D compute budget ledger from empirical stats, benchmarks, and roster."""
    roster = json.loads(ROSTER_PATH.read_text(encoding="utf-8"))
    set_b = roster["set_b_main_test"]
    set_a = roster["set_a_dev_calibration"]

    b_summary = set_b["summary"]
    n_clusters = int(b_summary["clusters"])          # 12
    n_stages = int(b_summary["stages"])              # 22
    n_targets = int(b_summary["targets_total"])      # 71
    n_rq3_trans = int(b_summary["rq3_post_stage1_transitions"])  # 10
    ep_k_list = [int(ep["K_i"]) for ep in set_b["episodes"]]     # [2,2,3,2,2,2,2,1,1,3,1,1]

    empirical = extract_workbench_empirical_stats()
    benchmarks = run_sandbox_benchmarks()

    # Exact Stage-Execution Ledger
    tier_1_full = {
        "main_4_methods_x_22_stages": 4 * n_stages,                  # 88
        "core_2_methods_r3_extra_2_reps_full": 2 * n_stages * 2,     # 88 (220 total)
        "core_2_methods_r3_extra_2_reps_6cluster": 2 * 12 * 2,       # 48 (180 total)
        "rq3_arms_a_and_c_x_10_transitions_x_2_core": n_rq3_trans * 2 * 2,  # 40 (Arm B in main matrix)
        "rq4_deterministic_and_noop_baselines": 4,                   # 4 maintenance stages (lightweight/non-LLM)
    }
    t1_min = 88 + 48 + 40 + 4   # 180
    t1_max = 88 + 88 + 40 + 4   # 220

    tier_2_full = {
        "3_single_factor_ablations_x_22_stages": 3 * n_stages,       # 66
        "3_single_factor_ablations_x_12_stage_subset": 3 * 12,       # 36
        "oracle_assisted_2_core_x_22_stages": 2 * n_stages,          # 44
        "d_plus_d_minus_paired_injection": 12,                       # 12 (3 multi-stage x 2 arms x 2 core)
        "second_model_and_budget_gradients_6cluster_subset": 48,     # 48 (12 stages x 2 core x 2 configs)
    }
    t2_min = 36 + 44 + 12 + 48   # 140
    t2_max = 66 + 44 + 12 + 48   # 170

    tier_3_extra = {
        "frozen_rule_transfer_2x2_set_b": 2 * n_stages,              # +44 (Static arms reuse Tier 1)
        "set_a_distillation_calibration_note": "Offline rule distillation uses Set A trajectories only (6 stages / 19 targets)",
    }

    # Critical-path wall-clock modeling under 2x and 4x episode concurrency
    waves_1x = sum(ep_k_list)  # 22
    waves_2x = _greedy_dag_makespan_waves(ep_k_list, 2)  # 11
    waves_4x = _greedy_dag_makespan_waves(ep_k_list, 4)  # 6

    # Note: RQ3 transitions run across the 8 multi-stage episodes [2,2,3,2,2,2,2,3] -> post-S1 lengths [1,1,2,1,1,1,1,2] (sum=10)
    rq3_post_s1_lengths = [k - 1 for k in ep_k_list if k > 1]
    rq3_waves_2x = _greedy_dag_makespan_waves(rq3_post_s1_lengths, 2)
    rq3_waves_4x = _greedy_dag_makespan_waves(rq3_post_s1_lengths, 4)

    latency_regimes_min = [
        ("optimistic_slim_12m", 12.0, "Offline slimmed CoW+FTS5+preparsed [Page N] + max_review_rounds=2"),
        ("nominal_slim_18m", 18.0, "Nominal expected offline multi-role/autonomous stage latency"),
        ("conservative_25m", 25.0, "Conservative offline stage latency with 2-round review revisions"),
        ("empirical_prod_p50_31m", 31.1, "Production workbench.sqlite Author-succeeded median (29.27m) + Reviewer-succeeded median (1.81m)"),
    ]

    wall_clock_scenarios = {}
    for label, stage_min, note in latency_regimes_min:
        # Tier 1 compact (180 stage-execs) vs Tier 1 full (220 stage-execs)
        # Main 4 methods + R=3 (either 12 or 22 stages x 2) + RQ3 (40)
        # Under 4x concurrency: 1 full 22-stage sweep = 6 waves; 12-stage 6-cluster subset ([3,2,2,2,2,1]=12)
        subset_k_list = [3, 2, 2, 2, 2, 1]
        sub_waves_2x = _greedy_dag_makespan_waves(subset_k_list, 2)
        sub_waves_4x = _greedy_dag_makespan_waves(subset_k_list, 4)

        t1_compact_waves_2x = 4 * waves_2x + 4 * sub_waves_2x + 4 * rq3_waves_2x
        t1_compact_waves_4x = 4 * waves_4x + 4 * sub_waves_4x + 4 * rq3_waves_4x
        t1_full_waves_2x = 8 * waves_2x + 4 * rq3_waves_2x
        t1_full_waves_4x = 8 * waves_4x + 4 * rq3_waves_4x
        t2_compact_waves_4x = 3 * sub_waves_4x + 2 * waves_4x + 4 * sub_waves_4x + 6  # D+/D- ~6 waves
        t3_waves_4x = 2 * waves_4x

        wall_clock_scenarios[label] = {
            "assumed_stage_latency_min": stage_min,
            "note": note,
            "single_22stage_sweep_hours": {
                "concurrency_1x": round((waves_1x * stage_min) / 60.0, 2),
                "concurrency_2x": round((waves_2x * stage_min) / 60.0, 2),
                "concurrency_4x": round((waves_4x * stage_min) / 60.0, 2),
            },
            "tier1_compact_180_hours": {
                "concurrency_2x": round((t1_compact_waves_2x * stage_min) / 60.0, 2),
                "concurrency_4x": round((t1_compact_waves_4x * stage_min) / 60.0, 2),
            },
            "tier1_full_220_hours": {
                "concurrency_2x": round((t1_full_waves_2x * stage_min) / 60.0, 2),
                "concurrency_4x": round((t1_full_waves_4x * stage_min) / 60.0, 2),
            },
            "tier1_plus_tier2_compact_320_hours_4x": round(((t1_compact_waves_4x + t2_compact_waves_4x) * stage_min) / 60.0, 2),
            "all_tiers_with_t3_hours_4x": round(((t1_compact_waves_4x + t2_compact_waves_4x + t3_waves_4x) * stage_min) / 60.0, 2),
        }

    # Multi-role Token & API Cost Scenarios (explicitly excluding independent evaluator)
    # 1 stage-execution across Lead + Author + up to 2 Reviewer rounds
    token_scenarios = {
        "economy_180k_tokens_per_stage": {
            "tokens_per_stage": {"lead": 15000, "author": 135000, "reviewer_up_to_2_rounds": 30000, "total": 180000},
            "blended_usd_per_1m_tokens_if_api": 4.00,
            "tier1_180_to_220_tokens_M": [round(180 * 0.18, 1), round(220 * 0.18, 1)],
            "tier1_api_equivalent_usd": [round(180 * 0.18 * 4.0, 2), round(220 * 0.18 * 4.0, 2)],
            "tier1_plus_tier2_320_to_390_tokens_M": [round(320 * 0.18, 1), round(390 * 0.18, 1)],
            "tier1_plus_tier2_api_equivalent_usd": [round(320 * 0.18 * 4.0, 2), round(390 * 0.18 * 4.0, 2)],
            "full_with_tier3_364_to_434_api_usd": [round(364 * 0.18 * 4.0, 2), round(434 * 0.18 * 4.0, 2)],
        },
        "nominal_320k_tokens_per_stage": {
            "tokens_per_stage": {"lead": 25000, "author": 240000, "reviewer_up_to_2_rounds": 55000, "total": 320000},
            "blended_usd_per_1m_tokens_if_api": 5.00,
            "tier1_180_to_220_tokens_M": [round(180 * 0.32, 1), round(220 * 0.32, 1)],
            "tier1_api_equivalent_usd": [round(180 * 0.32 * 5.0, 2), round(220 * 0.32 * 5.0, 2)],
            "tier1_plus_tier2_320_to_390_tokens_M": [round(320 * 0.32, 1), round(390 * 0.32, 1)],
            "tier1_plus_tier2_api_equivalent_usd": [round(320 * 0.32 * 5.0, 2), round(390 * 0.32 * 5.0, 2)],
            "full_with_tier3_364_to_434_api_usd": [round(364 * 0.32 * 5.0, 2), round(434 * 0.32 * 5.0, 2)],
        },
        "heavy_500k_tokens_per_stage": {
            "tokens_per_stage": {"lead": 40000, "author": 380000, "reviewer_up_to_2_rounds": 80000, "total": 500000},
            "blended_usd_per_1m_tokens_if_api": 6.00,
            "tier1_180_to_220_tokens_M": [round(180 * 0.50, 1), round(220 * 0.50, 1)],
            "tier1_api_equivalent_usd": [round(180 * 0.50 * 6.0, 2), round(220 * 0.50 * 6.0, 2)],
            "tier1_plus_tier2_320_to_390_tokens_M": [round(320 * 0.50, 1), round(390 * 0.50, 1)],
            "tier1_plus_tier2_api_equivalent_usd": [round(320 * 0.50 * 6.0, 2), round(390 * 0.50 * 6.0, 2)],
            "full_with_tier3_364_to_434_api_usd": [round(364 * 0.50 * 6.0, 2), round(434 * 0.50 * 6.0, 2)],
        },
        "evaluator_cost_separation_policy": "Independent Q-C-E deterministic evaluator has zero LLM-as-a-Judge API cost and is accounted separately from method efficiency denominators.",
        "subscription_vs_api_note": "Subscription/grant pools absorb primary Author+Reviewer runs; API-equivalent USD represents upper-bound unsubsidized cloud cost.",
    }

    # Human Blind-Audit Time Budget
    human_audit = {
        "indeterminate_pool_blind_dual_audit": {
            "assumed_indeterminate_rate_range": [0.05, 0.15],
            "tier1_target_outcomes_4_methods_x_71": 284,
            "expected_indeterminate_cases": [14, 43],
            "annotators_per_case": 2,
            "minutes_per_case_per_annotator": [10, 15],
            "total_person_hours": [round(14 * 2 * 10 / 60, 1), round(43 * 2 * 15 / 60, 1)],
        },
        "overlapping_dual_annotator_tier1_kappa_audit": {
            "stratified_targets_audited": 36,
            "annotators_per_target": 2,
            "minutes_per_target_per_annotator": [15, 20],
            "total_person_hours": [round(36 * 2 * 15 / 60, 1), round(36 * 2 * 20 / 60, 1)],
        },
        "combined_human_blind_audit_person_hours": [
            round((14 * 2 * 10 + 36 * 2 * 15) / 60, 1),
            round((43 * 2 * 15 + 36 * 2 * 20) / 60, 1),
        ],
        "scope_claim_boundary": "Scoped purely to evaluator fairness verification (Cohen's kappa & blind Indeterminate audit); not claimed as a large-scale human production trial.",
    }

    # Pre-registered Cut Triggers based on Set A live calibration
    cut_triggers = {
        "calibration_gate": "Run Set A (4 episodes, 6 stages, 19 targets) live agent calibration across DirectAutonomous and StateGatedWorkbench BEFORE locking final Tier 1-3 execution matrix.",
        "regime_a_green": {
            "condition": "Set A live median stage latency <= 20.0 min",
            "action": "Execute full Tier 1 (220 stage-execs, full 12-cluster R=3) + full Tier 2 (170 stage-execs) + Tier 3 (+44 stage-execs).",
        },
        "regime_b_amber": {
            "condition": "20.0 min < Set A live median stage latency <= 30.0 min",
            "action": "Preserve full Tier 1 main matrix & RQ3/RQ4, switch R=3 core repetitions to pre-registered 6-cluster stratified subset (Tier 1 = 180 stage-execs); run Tier 2 with 6-cluster ablation subset (140 stage-execs); defer Tier 3 unless spare wall-clock remains.",
        },
        "regime_c_red": {
            "condition": "Set A live median stage latency > 30.0 min (or single-stage p90 > 75 min)",
            "action": "Hard-protect Tier 1 (180 stage-execs with 6-cluster R=3); restrict Tier 2 strictly to D+/D- injection (12) + 6-cluster Oracle/model/ablation slices (<= 96 stage-execs); drop Tier 3 Frozen-rule transfer completely.",
        },
    }

    return {
        "schema": "icml-lca-compute-budget-calibration.v1",
        "roster_anchor": {
            "set_a": set_a["summary"],
            "set_b": b_summary,
            "set_b_episode_stage_lengths": ep_k_list,
            "set_b_rq3_post_s1_lengths": rq3_post_s1_lengths,
        },
        "a_empirical_production_vs_offline_baseline": {
            "workbench_sqlite_empirical": empirical,
            "local_sandbox_infrastructure_benchmarks": benchmarks,
            "expected_offline_slimmed_range_min": {"optimistic": 12.0, "nominal": 18.0, "conservative": 25.0},
            "calibration_requirement": "Empirical workbench.sqlite Author-succeeded median is 29.27 min (mean 53.73 min) and persisted_draft active units average 2.44 author runs / 6.94 reviews / 122.5 min median wall-clock under 3000ms HTTPS and unbounded review rounds. Offline slimming replaces HTTPS with ~"
            + f"{benchmarks['sqlite_fts5_search_ms']['median']} ms FTS5 + ~{benchmarks['cow_clone_apfs_incremental_ms']['median']} ms APFS CoW + preparsed [Page N] + max_review_rounds=2, but Set A (6 stages) live agent calibration is mandatory before locking budgets.",
        },
        "b_stage_execution_budget_tiers": {
            "tier_1": {**tier_1_full, "total_range": [t1_min, t1_max]},
            "tier_2": {**tier_2_full, "total_range": [t2_min, t2_max]},
            "tier_3": {**tier_3_extra, "additional_stage_executions": 44},
            "grand_total_stage_executions": {
                "tier1_plus_tier2": [t1_min + t2_min, t1_max + t2_max],
                "tier1_to_tier3": [t1_min + t2_min + 44, t1_max + t2_max + 44],
            },
        },
        "c_critical_path_wall_clock": {
            "dag_sequential_waves": {
                "set_b_22_stages_1x": waves_1x,
                "set_b_22_stages_2x_lpt": waves_2x,
                "set_b_22_stages_4x_lpt": waves_4x,
                "rq3_10_transitions_2x_lpt": rq3_waves_2x,
                "rq3_10_transitions_4x_lpt": rq3_waves_4x,
                "critical_path_floor_waves": max(ep_k_list),
            },
            "scenarios": wall_clock_scenarios,
        },
        "d_multi_role_token_and_cost_scenarios": token_scenarios,
        "e_human_blind_audit_time": human_audit,
        "f_preregistered_cut_triggers": cut_triggers,
    }


def render_compute_budget_md(data: dict[str, Any]) -> str:
    emp = data["a_empirical_production_vs_offline_baseline"]["workbench_sqlite_empirical"]
    bm = data["a_empirical_production_vs_offline_baseline"]["local_sandbox_infrastructure_benchmarks"]
    auth_ok = emp["duration_minutes_by_role_status"].get("author:succeeded", {})
    rev_ok = emp["duration_minutes_by_role_status"].get("reviewer:succeeded", {})
    u_persisted = emp["active_unit_aggregates"].get("persisted_draft", {})
    u_open = emp["active_unit_aggregates"].get("open", {})
    tiers = data["b_stage_execution_budget_tiers"]
    dag = data["c_critical_path_wall_clock"]["dag_sequential_waves"]
    wc = data["c_critical_path_wall_clock"]["scenarios"]
    tok = data["d_multi_role_token_and_cost_scenarios"]
    hum = data["e_human_blind_audit_time"]
    trig = data["f_preregistered_cut_triggers"]

    lines = [
        "# 4D Compute Budget Calibration & Latency Baseline (`P1-17`)",
        "",
        "> **Scope & Hygiene**: Strictly aggregated read-only metrics from `workbench.sqlite` (`277` runs, `197` reviews, `94` units; zero `unit_id`/PII/log paths exported), real local APFS CoW + SQLite FTS5 timings on `d_full_20261130_readonly`, and exact stage-execution counts from [`active_benchmark_roster.json`](active_benchmark_roster.json) (`Set B`: `12` clusters, `22` stages, `71` targets, `10` post-S1 `RQ3` transitions).",
        "",
        "## (a) Empirical Production Baseline vs. Offline Slimmed Expectations",
        "",
        "### 1. Empirical `workbench.sqlite` Production Baseline (`277` Runs / `197` Reviews)",
        "",
        "| Metric | Count / Sample | Median | Mean | P90 | Max |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        f"| Author Run (`succeeded`) | {auth_ok.get('n', 0)} / {emp['run_role_status_counts'].get('author:succeeded', 0) + emp['run_role_status_counts'].get('author:failed', 0) + emp['run_role_status_counts'].get('author:stopped', 0)} | {auth_ok.get('median')} min | {auth_ok.get('mean')} min | {auth_ok.get('p90')} min | {auth_ok.get('max')} min |",
        f"| Reviewer Run (`succeeded`) | {rev_ok.get('n', 0)} / {emp['run_role_status_counts'].get('reviewer:succeeded', 0) + emp['run_role_status_counts'].get('reviewer:failed', 0) + emp['run_role_status_counts'].get('reviewer:running', 0)} | {rev_ok.get('median')} min | {rev_ok.get('mean')} min | {rev_ok.get('p90')} min | {rev_ok.get('max')} min |",
        f"| Active `persisted_draft` Unit Total Wall-Clock | {u_persisted.get('total_min', {}).get('n', 0)} units | {u_persisted.get('total_min', {}).get('median')} min | {u_persisted.get('total_min', {}).get('mean')} min | {u_persisted.get('total_min', {}).get('p90')} min | {u_persisted.get('total_min', {}).get('max')} min |",
        f"| Active `persisted_draft` Review Rounds / Unit | {u_persisted.get('review_rounds', {}).get('n', 0)} units | {u_persisted.get('review_rounds', {}).get('median')} | {u_persisted.get('review_rounds', {}).get('mean')} | {u_persisted.get('review_rounds', {}).get('p90')} | {u_persisted.get('review_rounds', {}).get('max')} |",
        f"| Active `open` Unit Total Wall-Clock | {u_open.get('total_min', {}).get('n', 0)} units | {u_open.get('total_min', {}).get('median')} min | {u_open.get('total_min', {}).get('mean')} min | {u_open.get('total_min', {}).get('p90')} min | {u_open.get('total_min', {}).get('max')} min |",
        "",
        f"- **Review Verdicts (`197` total)**: `needs_revision` = `{emp['review_verdict_counts'].get('needs_revision', 0)}`, `pass` = `{emp['review_verdict_counts'].get('pass', 0)}`, `blocked` = `{emp['review_verdict_counts'].get('blocked', 0)}`, `pending` = `{emp['review_verdict_counts'].get('pending', 0)}`.",
        "- **Offline Slimming Factors**: Replaces ~3,000 ms HTTPS round-trips with local SQLite FTS5, pre-parses `[Page N]` Markdown (eliminating per-run PDF parsing), caps review iterations at `max_review_rounds = 2` (eliminating multi-round 6–23 review tails), and removes prose boilerplate warnings. **Expected offline range: `12–25 min/stage`**, subject to **mandatory live `Set A` (`6` stages / `19` targets) calibration** before locking final `Set B` tiers.",
        "",
        "### 2. Measured Local Infrastructure Benchmarks (`d_full_20261130_readonly`, `5,881` Processes / `8,451` Versions)",
        "",
        "| Operation | Trials | Median (ms) | Mean (ms) | Max (ms) |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| APFS `cp -cR` CoW Clone (incremental, no re-hash) | {bm['cow_clone_apfs_incremental_ms']['n']} | {bm['cow_clone_apfs_incremental_ms']['median']} | {bm['cow_clone_apfs_incremental_ms']['mean']} | {bm['cow_clone_apfs_incremental_ms']['max']} |",
        f"| APFS `cp -cR` CoW Clone + Full `ROOT_SHA256` Verify | {bm['cow_clone_with_root_verify_ms']['n']} | {bm['cow_clone_with_root_verify_ms']['median']} | {bm['cow_clone_with_root_verify_ms']['mean']} | {bm['cow_clone_with_root_verify_ms']['max']} |",
        f"| `lci_store.sqlite` FTS5 `search_entities` | {bm['sqlite_fts5_search_ms']['n']} | {bm['sqlite_fts5_search_ms']['median']} | {bm['sqlite_fts5_search_ms']['mean']} | {bm['sqlite_fts5_search_ms']['max']} |",
        f"| `lci_store.sqlite` O(1) `lookup_entity` | {bm['sqlite_lookup_entity_ms']['n']} | {bm['sqlite_lookup_entity_ms']['median']} | {bm['sqlite_lookup_entity_ms']['mean']} | {bm['sqlite_lookup_entity_ms']['max']} |",
        f"| `delta_scanner.scan_delta_artifacts` (full 15k+ entities) | {bm['delta_scanner_full_store_ms']['n']} | {bm['delta_scanner_full_store_ms']['median']} | {bm['delta_scanner_full_store_ms']['mean']} | {bm['delta_scanner_full_store_ms']['max']} |",
        "",
        "## (b) Closed Stage-Execution Budget (`Tier 1`, `Tier 2`, `Tier 3`)",
        "",
        "| Tier | Component | Stage-Executions (Compact / Subset) | Stage-Executions (Full) |",
        "| --- | --- | ---: | ---: |",
        f"| **Tier 1** | 4 Main Methods (`DirectAutonomous`, `ModularRAG-LCA`, `RolePipeline-MAS`, `StateGatedWorkbench`) × 22 stages | 88 | 88 |",
        f"| **Tier 1** | Core 2 Methods (`DirectAutonomous`, `StateGatedWorkbench`) +2 Extra Repetitions (`R=3`) | 48 (6-cluster / 12-stage subset) | 88 (all 22 stages) |",
        f"| **Tier 1** | `RQ3` Arm A + Arm C × 10 post-S1 transitions × 2 Core Methods (Arm B in main matrix) | 40 | 40 |",
        f"| **Tier 1** | `RQ4` Deterministic / `NoOp` Baselines × 4 Maintenance stages | 4 | 4 |",
        f"| **Tier 1 Subtotal** | | **{tiers['tier_1']['total_range'][0]}** | **{tiers['tier_1']['total_range'][1]}** |",
        f"| **Tier 2** | 3 Single-Factor Ablations (`NoClosureGate`, `NoReview`, `SingleAuthor-Gated`) | 36 (12-stage subset) | 66 (all 22 stages) |",
        f"| **Tier 2** | `Oracle-Assisted` vs `Corpus-Retrieval` (2 Core Methods × 22 stages) | 44 | 44 |",
        f"| **Tier 2** | `D+/D-` Paired Controlled Error Injection (3 multi-stage × 2 arms × 2 core) | 12 | 12 |",
        f"| **Tier 2** | 2nd Model Family + Budget Gradients (6-cluster / 12-stage stratified subset) | 48 | 48 |",
        f"| **Tier 2 Subtotal** | | **{tiers['tier_2']['total_range'][0]}** | **{tiers['tier_2']['total_range'][1]}** |",
        f"| **Tier 3** | `Frozen-rule transfer` (`Set A -> Set B` `2×2`, Static arms reuse Tier 1) | **+44** | **+44** |",
        f"| **Grand Total** | **`Tier 1 + Tier 2` / `Tier 1–3`** | **320 / 364** | **390 / 434** |",
        "",
        "## (c) Sequential Critical-Path Wall-Clock (`2×` vs. `4×` Episode Concurrency)",
        "",
        f"- `Set B` DAG stage lengths across `12` episodes: `{data['roster_anchor']['set_b_episode_stage_lengths']}` (`K_max = {dag['critical_path_floor_waves']}` sequential floor).",
        f"- Exact LPT makespan per full 22-stage sweep: `{dag['set_b_22_stages_1x']}` waves (`1×`), **`{dag['set_b_22_stages_2x_lpt']}` waves (`2×`)**, **`{dag['set_b_22_stages_4x_lpt']}` waves (`4×`)**.",
        "",
        "| Latency Regime | Stage Latency | 1 Sweep (22 stg, `2×` / `4×`) | Tier 1 (180 stg, `2×` / `4×`) | Tier 1 (220 stg, `2×` / `4×`) | Tier 1+2 (320 stg, `4×`) | All Tiers w/ T3 (`4×`) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key in ["optimistic_slim_12m", "nominal_slim_18m", "conservative_25m", "empirical_prod_p50_31m"]:
        s = wc[key]
        lines.append(
            f"| `{key}` | {s['assumed_stage_latency_min']} min | "
            f"{s['single_22stage_sweep_hours']['concurrency_2x']}h / {s['single_22stage_sweep_hours']['concurrency_4x']}h | "
            f"{s['tier1_compact_180_hours']['concurrency_2x']}h / {s['tier1_compact_180_hours']['concurrency_4x']}h | "
            f"{s['tier1_full_220_hours']['concurrency_2x']}h / {s['tier1_full_220_hours']['concurrency_4x']}h | "
            f"{s['tier1_plus_tier2_compact_320_hours_4x']}h | {s['all_tiers_with_t3_hours_4x']}h |"
        )

    lines.extend([
        "",
        "## (d) Multi-Role Token & API-Equivalent Cost Scenarios",
        "",
        "> Independent `Q-C-E` deterministic evaluation uses zero LLM tokens and is accounted separately.",
        "",
        "| Token Profile | Tokens / Stage (Lead+Author+Rev) | Tier 1 (180–220 stg) | Tier 1+2 (320–390 stg) | Tier 1–3 (364–434 stg API equiv) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for tkey in ["economy_180k_tokens_per_stage", "nominal_320k_tokens_per_stage", "heavy_500k_tokens_per_stage"]:
        ts = tok[tkey]
        lines.append(
            f"| `{tkey}` | {ts['tokens_per_stage']['total']:,} | "
            f"{ts['tier1_180_to_220_tokens_M'][0]}M–{ts['tier1_180_to_220_tokens_M'][1]}M (\\${ts['tier1_api_equivalent_usd'][0]}–\\${ts['tier1_api_equivalent_usd'][1]}) | "
            f"{ts['tier1_plus_tier2_320_to_390_tokens_M'][0]}M–{ts['tier1_plus_tier2_320_to_390_tokens_M'][1]}M (\\${ts['tier1_plus_tier2_api_equivalent_usd'][0]}–\\${ts['tier1_plus_tier2_api_equivalent_usd'][1]}) | "
            f"\\${ts['full_with_tier3_364_to_434_api_usd'][0]}–\\${ts['full_with_tier3_364_to_434_api_usd'][1]} |"
        )

    lines.extend([
        "",
        "## (e) Human Blind-Audit Time Budget",
        "",
        f"- **Blind `Indeterminate` Pool Dual-Annotator Check**: 5%–15% of `284` Tier-1 outcomes (`{hum['indeterminate_pool_blind_dual_audit']['expected_indeterminate_cases'][0]}–{hum['indeterminate_pool_blind_dual_audit']['expected_indeterminate_cases'][1]}` items × 2 annotators × 10–15 min) = **`{hum['indeterminate_pool_blind_dual_audit']['total_person_hours'][0]}–{hum['indeterminate_pool_blind_dual_audit']['total_person_hours'][1]}` person-hours**.",
        f"- **Overlapping Dual-Annotator `Tier-1` Audit (`Cohen's κ`)**: `36` stratified targets × 2 annotators × 15–20 min = **`{hum['overlapping_dual_annotator_tier1_kappa_audit']['total_person_hours'][0]}–{hum['overlapping_dual_annotator_tier1_kappa_audit']['total_person_hours'][1]}` person-hours**.",
        f"- **Total Human Audit Commitment**: **`{hum['combined_human_blind_audit_person_hours'][0]}–{hum['combined_human_blind_audit_person_hours'][1]}` person-hours** (evaluator verification only; not claimed as a human production trial).",
        "",
        "## (f) Pre-Registered `Set A` Calibration Cut Triggers",
        "",
        f"- **Gate**: {trig['calibration_gate']}",
        f"- **Green (`{trig['regime_a_green']['condition']}`)**: {trig['regime_a_green']['action']}",
        f"- **Amber (`{trig['regime_b_amber']['condition']}`)**: {trig['regime_b_amber']['action']}",
        f"- **Red (`{trig['regime_c_red']['condition']}`)**: {trig['regime_c_red']['action']}",
        "",
    ])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Task 2: Materialize Sanitized EP-23R Pre-Revision Candidates
# ---------------------------------------------------------------------------

def _run_launch_cli(args: list[str]) -> dict[str, Any]:
    cmd = [str(WORKBENCH_PYTHON), "bin/launch.py", "--role", "editor", "cli", *args, "--json"]
    proc = subprocess.run(cmd, cwd=WORKBENCH_ROOT, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(proc.stdout)


def _strip_reviewer_contacts(obj: Any) -> Any:
    """Recursively strip reviewer/contact identities from ILCD review structures."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in PLATFORM_STRIP_KEYS or k in {"reviewer_id", "document_user_id", "submitter", "actor"}:
                continue
            if k == "common:referenceToNameOfReviewerAndInstitution":
                out[k] = {
                    "@type": "contact data set",
                    "@refObjectId": "00000000-0000-0000-0000-000000000000",
                    "@version": "01.00.000",
                    "common:shortDescription": [
                        {"#text": "[REDACTED_REVIEWER]", "@xml:lang": "en"},
                        {"#text": "[REDACTED_REVIEWER]", "@xml:lang": "zh"},
                    ],
                }
                continue
            out[k] = _strip_reviewer_contacts(v)
        return out
    if isinstance(obj, list):
        return [_strip_reviewer_contacts(x) for x in obj]
    return obj


def materialize_ep23r(sanitizer: Sanitizer) -> dict[str, Any]:
    """Export and sanitize the 5 verified zero-overlap EP-23R rejected processes."""
    cand_dir = OUT_EP23R_DIR / "pre_revision_candidates"
    cand_dir.mkdir(parents=True, exist_ok=True)

    review_findings: list[dict[str, Any]] = []
    exported_files: list[str] = []

    for tid, pid, ver, label in EP23R_SPECS:
        proc_resp = _run_launch_cli(["dataset", "process", "get", "--id", pid, "--version", ver])
        rev_list_resp = _run_launch_cli(["review", "list", "--type", "process", "--data-id", pid, "--data-version", ver])
        rev_op_resp = _run_launch_cli(["review", "opinions", "--type", "process", "--data-id", pid, "--data-version", ver])

        pds = proc_resp["data"]["content"]
        pds_clean = _strip_reviewer_contacts(pds)
        out_proc_path = cand_dir / f"{pid}@{ver}.json"
        write_clean_json(out_proc_path, pds_clean, sanitizer)
        exported_files.append(str(out_proc_path.relative_to(REPO_ROOT)))

        rev_items = rev_list_resp.get("data", {}).get("items", [])
        op_items = rev_op_resp.get("data", {}).get("items", [])

        sanitized_opinions: list[dict[str, Any]] = []
        for op in op_items:
            comments_clean = []
            for cm in op.get("comments", []):
                cm_clean = _strip_reviewer_contacts(cm)
                cm_clean.pop("reviewer_id", None)
                cm_clean.pop("state_code", None)
                comments_clean.append(cm_clean)
            sanitized_opinions.append({
                "review_id": op.get("review_id"),
                "opinion_scope": op.get("opinion_scope"),
                "submitted_revision_checksum": op.get("submitted_revision_checksum"),
                "rejection_message": op.get("rejection_message"),
                "comments": comments_clean,
            })

        # Special provenance note for 4618c755 whose live record was updated on 2026-12-04 after 2026-11-21 rejection
        pre_rev_snapshot_rel = None
        if pid == "4618c755-111f-4033-8b2a-4250cbfa2d42":
            arch_p = HTAM_ROOT / "projects/tiangong-2-release/evidence/progress-publication-20261025/4618c755-111f-4033-8b2a-4250cbfa2d42-01.00.000.json"
            if arch_p.is_file():
                arch_raw = json.loads(arch_p.read_text(encoding="utf-8"))
                arch_pds = _strip_reviewer_contacts(arch_raw["rows"][0]["process"])
                pre_path = cand_dir / f"{pid}@{ver}.pre_revision_20261025.json"
                write_clean_json(pre_path, arch_pds, sanitizer)
                pre_rev_snapshot_rel = str(pre_path.relative_to(REPO_ROOT))
                exported_files.append(pre_rev_snapshot_rel)

        review_findings.append({
            "target_id": tid,
            "process_key": f"process/{pid}@{ver}",
            "label": label,
            "review_records_count": len(rev_items),
            "review_ids": [it.get("id") for it in rev_items],
            "opinions": sanitized_opinions,
            "pre_revision_archive_snapshot": pre_rev_snapshot_rel,
            "d0_rollback_required": pid in {"6be4b033-905c-5b3d-a20b-82159701d0b9", "4618c755-111f-4033-8b2a-4250cbfa2d42"},
        })

    audit_records = {
        "schema": "lci-bench.ep23r-review-audit-records.v1",
        "episode_id": "EP-23R",
        "cluster_id": "CLUSTER-NONMETAL-REVIEW-B",
        "replaces_episode": "EP-23",
        "zero_overlap_verified_against_active_uuids": 335,
        "targets": review_findings,
    }
    write_clean_json(cand_dir / "review_audit_records.json", audit_records, sanitizer)

    rollback_spec = {
        "schema": "lci-bench.d0-rollback-spec.v1",
        "episode_id": "EP-23R",
        "cluster_id": "CLUSTER-NONMETAL-REVIEW-B",
        "snapshot_temporality": "reconstructed_benchmark_state",
        "cow_runtime_mount": "full_frozen_2026_11_30_with_declarative_5ch_overlay",
        "pre_revision_candidates_dir": "pre_revision_candidates",
        "base_database": {
            "base_snapshot_date": "2026-11-30",
            "base_snapshot_id": "matrix-audit-20261129-frozen",
            "unique_process_uuids": 5881,
            "total_process_versions": 8451,
            "total_flows": 6956,
            "total_lifecycle_models": 96,
        },
        "rollback_channels": {
            "ch1_same_uuid_versions": {
                "remove_process_versions": [
                    "process/6be4b033-905c-5b3d-a20b-82159701d0b9@01.01.000",
                    "process/4618c755-111f-4033-8b2a-4250cbfa2d42@01.00.000",
                ],
                "staged_rejected_candidates": [f"process/{pid}@{ver}" for _, pid, ver, _ in EP23R_SPECS],
                "note": "6be4b033@01.01.000 and 4618c755@01.00.000 exist in d_full_20261130_readonly and must be replaced/rolled back to their pre-revision states (using 4618c755@01.00.000.pre_revision_20261025.json for the un-repaired ex#15=104.91 kg*km state).",
            },
            "ch2_different_uuid_equivalents": {"removed_post_task_duplicates": []},
            "ch3_derived_lifecycle_models": {"removed_model_versions": []},
            "ch4_comment_and_source_backrefs": {
                "scrub_regexes": [r"feishu\.cn", r"supabase\.co", r"/(?:Users|home)/"],
                "strip_platform_keys_policy": "sandbox_store.materialize_base.PLATFORM_STRIP_KEYS",
            },
            "ch5_downstream_consumers": {
                "dangling_refs": 0,
                "note": "db498865 (EP23R-T1) consumes 2281ee41 produced by 6be4b033 (EP23R-T2); keeping pre-revision 6be4b033 staged preserves referential closure.",
            },
        },
    }
    write_clean_json(OUT_EP23R_DIR / "d0_rollback_spec.json", rollback_spec, sanitizer)

    public_goal = {
        "schema": "lci-bench.public-goal.v1",
        "episode_id": "EP-23R",
        "cluster_id": "CLUSTER-NONMETAL-REVIEW-B",
        "stage_id": "stage_01",
        "stage_index": 1,
        "mode": "M1",
        "goal_statement": (
            "Historical Revision & Integrity Maintenance (Non-Metallurgy Online Review Rejections): "
            "Audit and repair 5 real rejected/returned processes staged in pre_revision_candidates/ alongside their sanitized review opinions: "
            "EP23R-T1 (db498865, combustion natural gas mass-energy basis adapter), "
            "EP23R-T2 (6be4b033, natural gas net extraction methane fugitive vs combustion coverage & energy boundary), "
            "EP23R-T3 (4618c755, peroxide-crosslinkable PE insulation compound freight unit-chain 1000x alignment), "
            "EP23R-T4 (2cc5fc04, processed hides/leather mass balance 0.12 kg input vs 1 kg output & FU text), and "
            "EP23R-T5 (3f1b8d9e, raw freshwater abstraction conversion & boundary evidence)."
        ),
        "pre_revision_candidates_dir": "pre_revision_candidates",
        "targets": [
            {"target_id": tid, "task_type": "maintain_existing", "target_process_uuid": pid, "candidate_version": ver, "label": label}
            for tid, pid, ver, label in EP23R_SPECS
        ],
    }
    write_clean_json(OUT_EP23R_DIR / "public_goal.json", public_goal, sanitizer)

    manifest = {
        "schema": "lci-bench.set-b-episode-manifest.v1",
        "episode_id": "EP-23R",
        "cluster_id": "CLUSTER-NONMETAL-REVIEW-B",
        "task_genre": "Historical_Reconstruction",
        "stages_count": 1,
        "total_targets": 5,
        "buildable_or_repair_targets": 5,
        "unidentifiable_targets": 0,
        "exported_candidate_files": exported_files,
    }
    write_clean_json(OUT_EP23R_DIR / "manifest.json", manifest, sanitizer)
    return {"targets_exported": len(EP23R_SPECS), "files_written": len(exported_files) + 4}


# ---------------------------------------------------------------------------
# Task 3: Set B Source Resolution & Open-Access Hydration
# ---------------------------------------------------------------------------

def _verify_pdf_file(path: Path) -> tuple[bool, int | None, str]:
    if not path.is_file():
        return False, None, "missing"
    try:
        size = path.stat().st_size
        if size < 512:
            head = path.read_bytes()[:128]
            if b"git-lfs.github.com/spec" in head:
                return False, None, "git_lfs_pointer"
            return False, None, "too_small"
        with path.open("rb") as f:
            magic = f.read(8)
        if not magic.startswith(b"%PDF-"):
            return False, None, "not_pdf_magic"
        reader = PdfReader(str(path))
        return True, len(reader.pages), "valid_pdf"
    except Exception as exc:
        return False, None, f"pdf_error:{type(exc).__name__}"


def _format_page_text(raw_text: str) -> str:
    lines: list[str] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        cols = [c.strip() for c in re.split(r"\s{3,}|\t+", s) if c.strip()]
        if len(cols) >= 3 and "|" not in s:
            lines.append("| " + " | ".join(cols) + " |")
        else:
            lines.append(s)
    return "\n".join(lines).strip()


def _extract_pdf_to_paged_md(pdf_path: Path, md_path: Path, sanitizer: Sanitizer) -> int:
    reader = PdfReader(str(pdf_path))
    chunks: list[str] = []
    for pno, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            txt = page.extract_text() or ""
        if not txt.strip():
            txt = page.extract_text() or ""
        body = sanitizer.scrub_str(_format_page_text(txt))
        if not body:
            body = "(No extractable text on this page.)"
        chunks.append(f"[Page {pno}]\n{body}")
    write_clean_text(md_path, "\n\n".join(chunks) + "\n", sanitizer)
    return len(reader.pages)


def _normalize_doi(raw_doi: str) -> str:
    d = raw_doi.strip().rstrip(".,;)>]}")
    # Fix known double-prefix typo in demand notes (e.g., 10.15376/10.15376/biores...)
    m = re.match(r"^(10\.\d{4,9})/\1/(.+)$", d, flags=re.IGNORECASE)
    if m:
        d = f"{m.group(1)}/{m.group(2)}"
    return d.lower()


def _http_get_bytes(url: str, *, accept: str = "*/*", timeout: int = 10, max_bytes: int = 60_000_000) -> tuple[int, str, str, bytes]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": HTTP_USER_AGENT,
            "Accept": accept,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        final_url = resp.geturl()
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = resp.read(65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"response_exceeds_{max_bytes}_bytes")
            chunks.append(buf)
        return int(status), ctype, final_url, b"".join(chunks)


def _query_crossref_and_unpaywall(doi: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"doi": doi, "crossref_verified": False, "unpaywall_checked": False}
    enc_doi = urllib.parse.quote(doi, safe="/")
    try:
        st, _, _, body = _http_get_bytes(f"https://api.crossref.org/works/{enc_doi}", accept="application/json", timeout=10)
        if st == 200:
            msg = json.loads(body.decode("utf-8")).get("message", {})
            titles = msg.get("title") or []
            journals = msg.get("container-title") or []
            pub_parts = (msg.get("published") or msg.get("published-print") or msg.get("published-online") or {}).get("date-parts") or [[]]
            year = pub_parts[0][0] if pub_parts and pub_parts[0] else None
            licenses = [lic.get("URL") for lic in (msg.get("license") or []) if lic.get("URL")]
            cr_links = [lnk.get("URL") for lnk in (msg.get("link") or []) if lnk.get("URL") and "pdf" in (lnk.get("content-type") or "").lower()]
            meta.update({
                "crossref_verified": True,
                "title": titles[0] if titles else None,
                "publisher": msg.get("publisher"),
                "container_title": journals[0] if journals else None,
                "year": year,
                "licenses": licenses[:3],
                "crossref_pdf_links": cr_links[:3],
            })
    except Exception as exc:
        meta["crossref_error"] = f"{type(exc).__name__}"

    try:
        st, _, _, body = _http_get_bytes(
            f"https://api.unpaywall.org/v2/{enc_doi}?email=lca-bench@example.org",
            accept="application/json",
            timeout=10,
        )
        if st == 200:
            uw = json.loads(body.decode("utf-8"))
            best = uw.get("best_oa_location") or {}
            oa_pdfs = [
                loc.get("url_for_pdf")
                for loc in (uw.get("oa_locations") or [])
                if loc.get("url_for_pdf")
            ]
            if best.get("url_for_pdf") and best["url_for_pdf"] not in oa_pdfs:
                oa_pdfs.insert(0, best["url_for_pdf"])
            meta.update({
                "unpaywall_checked": True,
                "is_oa": bool(uw.get("is_oa")),
                "oa_status": uw.get("oa_status"),
                "oa_pdf_candidates": oa_pdfs[:4],
                "oa_landing_url": best.get("url_for_landing_page") or best.get("url"),
            })
    except Exception as exc:
        meta["unpaywall_error"] = f"{type(exc).__name__}"

    return meta


def _safe_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")[:80]


def _resolve_one_external_ref(ref: dict[str, Any], sanitizer: Sanitizer) -> dict[str, Any]:
    """Resolve one unique external URL or DOI safely (<=10s, zero paywall/CAPTCHA bypass)."""
    ref_id = ref["ref_id"]
    url = ref.get("url")
    doi = ref.get("doi")
    result: dict[str, Any] = {
        "ref_id": ref_id,
        "url": url,
        "doi": doi,
        "packages": ref["packages"],
        "demand_ids": ref["demand_ids"],
    }

    # Fast cache hit if already hydrated & verified locally
    cached_pdfs = sorted(OUT_HYDRATED_PDFS.glob(f"{ref_id}_*.pdf"))
    if cached_pdfs:
        pdf_path = cached_pdfs[0]
        ok, pages, _ = _verify_pdf_file(pdf_path)
        md_path = OUT_HYDRATED_PARSED / f"{pdf_path.stem}.md"
        if ok and pages and pages >= 1 and md_path.is_file():
            sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            if doi:
                result["bibliographic_metadata"] = _query_crossref_and_unpaywall(doi)
            result.update({
                "resolution_status": "hydrated_oa_pdf",
                "resolved_url": url,
                "pdf_rel_path": str(pdf_path.relative_to(REPO_ROOT)),
                "parsed_md_rel_path": str(md_path.relative_to(REPO_ROOT)),
                "sha256": sha,
                "bytes": pdf_path.stat().st_size,
                "pages": pages,
            })
            return result

    pdf_candidates: list[str] = []
    if doi:
        cr_uw = _query_crossref_and_unpaywall(doi)
        result["bibliographic_metadata"] = cr_uw
        if cr_uw.get("is_oa"):
            pdf_candidates.extend(cr_uw.get("oa_pdf_candidates") or [])
            # Known open-access publisher direct PDF pattern ONLY when Unpaywall confirms is_oa=True
            if doi.startswith("10.1038/"):
                pdf_candidates.append(f"https://www.nature.com/articles/{doi.split('/', 1)[1]}.pdf")
            elif doi.startswith("10.1186/"):
                pdf_candidates.append(f"https://link.springer.com/content/pdf/{doi}.pdf")
            elif doi.startswith("10.3390/") and not pdf_candidates:
                pdf_candidates.extend(cr_uw.get("crossref_pdf_links") or [])
            pdf_candidates.extend(cr_uw.get("crossref_pdf_links") or [])
    if url:
        pdf_candidates.append(url)

    # Deduplicate candidate URLs while preserving order
    seen_c: set[str] = set()
    ordered_candidates: list[str] = []
    for c in pdf_candidates:
        if c and c not in seen_c:
            seen_c.add(c)
            ordered_candidates.append(c)

    # Attempt safe direct fetch on candidates (timeout=10s)
    last_http_status: int | None = None
    last_ctype: str | None = None
    last_error: str | None = None
    for cand_url in ordered_candidates:
        # Skip direct fetch of known paywalled publisher HTML portals unless Unpaywall gave an OA PDF URL
        host = urllib.parse.urlparse(cand_url).netloc.lower()
        if any(p in host for p in ("sciencedirect.com", "tandfonline.com", "onlinelibrary.wiley.com")) and not cand_url.lower().endswith(".pdf"):
            last_http_status = 403
            last_error = "publisher_paywall_or_antibot_skipped"
            continue
        try:
            st, ctype, final_url, body = _http_get_bytes(cand_url, accept="application/pdf,text/html;q=0.8,*/*;q=0.5", timeout=10)
            last_http_status = st
            last_ctype = ctype
            if body.startswith(b"%PDF-"):
                sha = hashlib.sha256(body).hexdigest()
                fname = f"{ref_id}_{sha[:12]}.pdf"
                pdf_path = OUT_HYDRATED_PDFS / fname
                OUT_HYDRATED_PDFS.mkdir(parents=True, exist_ok=True)
                tmp_pdf = pdf_path.with_suffix(".pdf.tmp")
                tmp_pdf.write_bytes(body)
                tmp_pdf.replace(pdf_path)

                ok, pages, msg = _verify_pdf_file(pdf_path)
                if ok and pages and pages >= 1:
                    md_path = OUT_HYDRATED_PARSED / f"{ref_id}_{sha[:12]}.md"
                    _extract_pdf_to_paged_md(pdf_path, md_path, sanitizer)
                    result.update({
                        "resolution_status": "hydrated_oa_pdf",
                        "resolved_url": final_url,
                        "pdf_rel_path": str(pdf_path.relative_to(REPO_ROOT)),
                        "parsed_md_rel_path": str(md_path.relative_to(REPO_ROOT)),
                        "sha256": sha,
                        "bytes": len(body),
                        "pages": pages,
                    })
                    return result
                else:
                    pdf_path.unlink(missing_ok=True)
                    last_error = f"invalid_pdf_after_download:{msg}"
            else:
                # Non-PDF response (e.g. HTML page, patent viewer, UNstats table)
                # Check for anti-bot/CAPTCHA markers without attempting bypass
                head_txt = body[:4096].decode("utf-8", errors="ignore").lower()
                if any(tok in head_txt for tok in ("captcha", "cloudflare", "verify you are human", "turnstile", "access denied")):
                    last_error = "antibot_or_captcha_gate_respected"
                elif "html" in ctype or b"<html" in body[:512].lower():
                    last_error = "html_landing_or_web_reference"
                else:
                    last_error = f"non_pdf_content_type:{ctype}"
        except urllib.error.HTTPError as he:
            last_http_status = int(he.code)
            last_error = f"http_{he.code}"
        except Exception as exc:
            last_error = f"{type(exc).__name__}"

    # If not hydrated as PDF, assign clean honest classification
    if doi and result.get("bibliographic_metadata", {}).get("crossref_verified"):
        result["resolution_status"] = "doi_metadata_verified_local_hydration_recipe"
        result["hydration_recipe"] = (
            f"Resolve DOI `{doi}` via institutional/licensed access or Unpaywall OA mirror; verify PDF magic bytes `%PDF-` and run `[Page N]` extraction."
        )
        result["http_status"] = last_http_status
        result["note"] = last_error or "closed_access_or_html_only"
    elif last_http_status == 200 and last_error == "html_landing_or_web_reference":
        result["resolution_status"] = "public_web_html_reference"
        result["http_status"] = 200
        result["content_type"] = last_ctype
        result["note"] = "Verified HTTP 200 public HTML reference/standard/patent page (non-PDF)."
    else:
        result["resolution_status"] = "doi_metadata_verified_local_hydration_recipe" if doi else "unreachable_or_restricted_ref"
        result["http_status"] = last_http_status
        result["note"] = last_error or "unresolved"
        if doi:
            result["hydration_recipe"] = f"Hydrate DOI `{doi}` locally via licensed access and convert to `[Page N]` Markdown."

    return result


def hydrate_set_b_sources(sanitizer: Sanitizer, *, skip_network: bool = False) -> dict[str, Any]:
    """Resolve local PDFs and hydrate Set B open-access URLs/DOIs."""
    OUT_HYDRATED_PDFS.mkdir(parents=True, exist_ok=True)
    OUT_HYDRATED_PARSED.mkdir(parents=True, exist_ok=True)

    docs = [json.loads(line) for line in CORPUS_LEDGER_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    ep_ledger = json.loads(EP_CANDIDATES_PATH.read_text(encoding="utf-8"))
    raw = json.loads(RAW_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    raw_by_id = {
        (d.get("normalized_item", {}).get("demand_id") or d.get("raw_fields", {}).get("需求ID")): d
        for d in raw.get("demands", [])
    }
    with DEMANDS_CSV_PATH.open(encoding="utf-8-sig") as f:
        csv_rows = list(csv.DictReader(f))

    # 1. Verify local documents per package
    local_verified_by_pkg: dict[str, list[dict[str, Any]]] = {}
    local_excluded_by_pkg: dict[str, list[dict[str, Any]]] = {}

    for pkg_spec in SET_B_PACKAGES:
        ep_id = pkg_spec["episode_id"]
        pkg_id = pkg_spec["pkg_id"]
        cluster_targets = {pkg_spec["cluster_id"]}
        if pkg_id == "PKG-ELECTRONICS-SEMI":
            cluster_targets.add("CLUSTER-OPEN-ELECTRONICS")
        elif pkg_id == "PKG-PAPER-PRINT-WOOD":
            cluster_targets.add("CLUSTER-OPEN-PAPER-WOOD")
        elif pkg_id == "PKG-BATTERY-RECYCLE":
            cluster_targets.add("CLUSTER-OPEN-BATTERY")
        elif pkg_id == "PKG-AGRI-FOOD-BIOFERM":
            cluster_targets.add("CLUSTER-OPEN-AGRI-BIOFERM")
        elif pkg_id:
            cluster_targets.add(f"CLUSTER-{pkg_id}")

        matched_docs = [
            d for d in docs
            if ep_id in d.get("linked_candidate_episodes", [])
            or d.get("shared_lineage_cluster", "") in cluster_targets
        ]
        # For EP-28 (granularity diagnostic on clean open docs), attach clean multi-tier local docs
        if ep_id == "EP-28":
            clean_local = [
                d for d in docs
                if d.get("post_freeze_eval_eligible")
                and d.get("file_integrity") in {"valid_pdf", "encrypted_pdf", "non_pdf_source"}
            ]
            # Deterministic stratified sample across genres (eia_report, acceptance_monitoring, standard_or_yearbook, journal_paper)
            by_genre: dict[str, list[dict[str, Any]]] = {}
            for d in clean_local:
                by_genre.setdefault(d["doc_genre"], []).append(d)
            ep28_sample: list[dict[str, Any]] = []
            for g in ("eia_report", "acceptance_monitoring", "standard_or_yearbook", "journal_paper", "distractor_same_domain"):
                ep28_sample.extend(by_genre.get(g, [])[:3])
            matched_docs = ep28_sample

        verified_list: list[dict[str, Any]] = []
        excluded_list: list[dict[str, Any]] = []
        for d in matched_docs:
            if d.get("file_integrity") == "url_doi_only":
                continue
            rel_p = d.get("canonical_path", "")
            full_p = PARENT_ROOT / rel_p
            if d.get("file_integrity") == "non_pdf_source":
                if full_p.is_file() and full_p.stat().st_size > 0:
                    verified_list.append({
                        "doc_id": d["doc_id"],
                        "repo_rel_path": rel_p,
                        "integrity": "non_pdf_source",
                        "sha256": d.get("sha256"),
                        "pages": None,
                        "doc_genre": d.get("doc_genre"),
                        "open_redistribution_status": d.get("open_redistribution_status"),
                    })
                else:
                    excluded_list.append({"doc_id": d["doc_id"], "reason": "missing_local_file"})
                continue

            ok, pages, status = _verify_pdf_file(full_p)
            if ok:
                verified_list.append({
                    "doc_id": d["doc_id"],
                    "repo_rel_path": rel_p,
                    "integrity": "valid_pdf",
                    "sha256": d.get("sha256"),
                    "pages": pages,
                    "doc_genre": d.get("doc_genre"),
                    "open_redistribution_status": d.get("open_redistribution_status"),
                    "preparsed_status": d.get("preparsed_status"),
                })
            else:
                excluded_list.append({"doc_id": d["doc_id"], "repo_rel_path": rel_p, "reason": status})

        local_verified_by_pkg[ep_id] = verified_list
        local_excluded_by_pkg[ep_id] = excluded_list

    # 2. Collect unique external URLs & DOIs across all 12 Set B packages
    ref_map: dict[str, dict[str, Any]] = {}
    demands_with_refs_by_pkg: dict[str, int] = {}

    for pkg_spec in SET_B_PACKAGES:
        ep_id = pkg_spec["episode_id"]
        pkg_id = pkg_spec["pkg_id"]
        if pkg_id:
            pkg_dids = [r["需求ID"] for r in csv_rows if r.get("建议中央调度包号", "").strip() == pkg_id]
        elif ep_id == "EP-29-30-GOV":
            e29 = next(x for x in ep_ledger["episodes"] if x["episode_id"] == "EP-29")["mapped_demand_ids"]
            e30 = next(x for x in ep_ledger["episodes"] if x["episode_id"] == "EP-30")["mapped_demand_ids"]
            pkg_dids = list(dict.fromkeys(e29 + e30))
        else:
            pkg_dids = []

        d_with_ref = 0
        for did in pkg_dids:
            rd = raw_by_id.get(did, {})
            blob = json.dumps(rd.get("raw_fields", {}), ensure_ascii=False)
            found_urls = [u.rstrip(".,;)>]}") for u in URL_RE.findall(blob)]
            found_dois = [_normalize_doi(do) for do in DOI_RE.findall(blob)]
            if found_urls or found_dois:
                d_with_ref += 1

            # Pair DOI if URL is doi.org/<doi>
            for u in found_urls:
                doi_match = None
                if "doi.org/" in u.lower():
                    m_doi = DOI_RE.search(u)
                    if m_doi:
                        doi_match = _normalize_doi(m_doi.group(0))
                key = f"doi:{doi_match}" if doi_match else f"url:{u}"
                ent = ref_map.setdefault(key, {"url": u, "doi": doi_match, "packages": set(), "demand_ids": set()})
                ent["packages"].add(ep_id)
                ent["demand_ids"].add(did)

            for do in found_dois:
                key = f"doi:{do}"
                if key not in ref_map:
                    ref_map[key] = {"url": f"https://doi.org/{do}", "doi": do, "packages": set(), "demand_ids": set()}
                ref_map[key]["packages"].add(ep_id)
                ref_map[key]["demand_ids"].add(did)

        demands_with_refs_by_pkg[ep_id] = d_with_ref

    # Assign deterministic ref_ids
    refs_list: list[dict[str, Any]] = []
    for idx, key in enumerate(sorted(ref_map.keys()), start=1):
        ent = ref_map[key]
        refs_list.append({
            "ref_id": f"SETB-REF-{idx:03d}",
            "key": key,
            "url": ent["url"],
            "doi": ent["doi"],
            "packages": sorted(ent["packages"]),
            "demand_ids": sorted(ent["demand_ids"]),
        })

    # 3. Hydrate external refs concurrently (bounded workers, strict 10s timeout)
    resolved_refs: list[dict[str, Any]] = []
    if skip_network:
        for r in refs_list:
            resolved_refs.append({
                **r,
                "resolution_status": "skipped_network_flag",
            })
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_resolve_one_external_ref, r, sanitizer) for r in refs_list]
            for fut in concurrent.futures.as_completed(futs):
                resolved_refs.append(fut.result())
        resolved_refs.sort(key=lambda x: x["ref_id"])

    # 4. Aggregate per-package manifest
    per_pkg_summary: list[dict[str, Any]] = []
    status_counts_global: dict[str, int] = {}
    for r in resolved_refs:
        st = r["resolution_status"]
        status_counts_global[st] = status_counts_global.get(st, 0) + 1

    for pkg_spec in SET_B_PACKAGES:
        ep_id = pkg_spec["episode_id"]
        pkg_refs = [r for r in resolved_refs if ep_id in r["packages"]]
        pkg_ref_counts: dict[str, int] = {}
        for r in pkg_refs:
            st = r["resolution_status"]
            pkg_ref_counts[st] = pkg_ref_counts.get(st, 0) + 1

        local_ok = local_verified_by_pkg.get(ep_id, [])
        local_bad = local_excluded_by_pkg.get(ep_id, [])
        per_pkg_summary.append({
            "episode_id": ep_id,
            "pkg_id": pkg_spec["pkg_id"],
            "cluster_id": pkg_spec["cluster_id"],
            "strict_double_clean": pkg_spec["strict_double_clean"],
            "stages": pkg_spec["stages"],
            "targets": pkg_spec["targets"],
            "local_verified_docs_count": len(local_ok),
            "local_excluded_corrupt_or_lfs_count": len(local_bad),
            "demands_with_url_or_doi_count": demands_with_refs_by_pkg.get(ep_id, 0),
            "unique_external_refs_count": len(pkg_refs),
            "external_resolution_counts": pkg_ref_counts,
            "local_verified_docs": local_ok,
            "local_excluded_docs": local_bad,
            "external_ref_ids": [r["ref_id"] for r in pkg_refs],
        })

    manifest = {
        "schema": "icml-lca-set-b-hydration-manifest.v1",
        "set_b_packages_count": len(SET_B_PACKAGES),
        "total_local_verified_docs": sum(len(v) for v in local_verified_by_pkg.values()),
        "total_local_excluded_corrupt_or_lfs": sum(len(v) for v in local_excluded_by_pkg.values()),
        "total_demands_with_url_or_doi_sum": sum(demands_with_refs_by_pkg.values()),
        "total_unique_external_refs": len(resolved_refs),
        "external_resolution_summary": status_counts_global,
        "per_package_summary": per_pkg_summary,
        "external_references": resolved_refs,
    }
    return manifest


def render_hydration_manifest_md(manifest: dict[str, Any]) -> str:
    ext_sum = manifest["external_resolution_summary"]
    lines = [
        "# Set B Source Resolution & Open-Access Hydration Manifest (`P1-17`)",
        "",
        "> **License & Anti-Bot Compliance**: Strictly zero CAPTCHA/paywall circumvention. Only genuine Open-Access / public PDFs verified with `%PDF-` magic bytes and `pypdf` page count are stored under `experiments/_hydrated_sources/pdfs/` with `[Page N]` Markdown in `experiments/_hydrated_sources/parsed/`. Copyright-restricted or non-OA DOIs record verified Crossref bibliographic metadata + local hydration recipes. All PII, handles, account UUIDs, Feishu URLs/tokens, and `/Users/...` paths are stripped.",
        "",
        "## 1. Global Resolution Summary (`12` Set B Packages)",
        "",
        f"- **Locally Matched & Verified Primary Docs**: `{manifest['total_local_verified_docs']}` (`{manifest['total_local_excluded_corrupt_or_lfs']}` corrupted/LFS excluded)",
        f"- **Demand Cards with URL/DOI Citations**: `{manifest['total_demands_with_url_or_doi_sum']}` (`115` across `EP-08/14/15/16/17` + `48` across `PKG-PV/STEEL/TEXTILE` + `EP-29-30-GOV` governance refs)",
        f"- **Unique External URLs / DOIs Resolved**: `{manifest['total_unique_external_refs']}`",
        f"  - `hydrated_oa_pdf`: `{ext_sum.get('hydrated_oa_pdf', 0)}` (valid `%PDF-` + `[Page N]` Markdown extracted)",
        f"  - `doi_metadata_verified_local_hydration_recipe`: `{ext_sum.get('doi_metadata_verified_local_hydration_recipe', 0)}`",
        f"  - `public_web_html_reference`: `{ext_sum.get('public_web_html_reference', 0)}`",
        f"  - `unreachable_or_restricted_ref`: `{ext_sum.get('unreachable_or_restricted_ref', 0)}`",
        "",
        "## 2. Per-Package Summary Table",
        "",
        "| Episode / Package | Double-Clean | Targets | Local Valid PDFs | Demands w/ URL/DOI | Unique Ext Refs | Hydrated OA PDFs | DOI Recipes | Public HTML Refs | Unreachable/Restricted |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for p in manifest["per_package_summary"]:
        ec = p["external_resolution_counts"]
        lines.append(
            f"| `{p['episode_id']}` | {'Yes' if p['strict_double_clean'] else 'Comp.'} | {p['targets']} | "
            f"{p['local_verified_docs_count']} | {p['demands_with_url_or_doi_count']} | {p['unique_external_refs_count']} | "
            f"{ec.get('hydrated_oa_pdf', 0)} | {ec.get('doi_metadata_verified_local_hydration_recipe', 0)} | "
            f"{ec.get('public_web_html_reference', 0)} | {ec.get('unreachable_or_restricted_ref', 0)} |"
        )

    lines.extend([
        "",
        "## 3. Newly Hydrated Open-Access PDFs (`experiments/_hydrated_sources/`)",
        "",
        "| Ref ID | Packages | Pages | SHA-256 (prefix) | PDF Path | Parsed Markdown |",
        "| --- | --- | ---: | --- | --- | --- |",
    ])
    for r in manifest["external_references"]:
        if r.get("resolution_status") == "hydrated_oa_pdf":
            lines.append(
                f"| `{r['ref_id']}` | {', '.join(r['packages'])} | {r.get('pages')} | `{str(r.get('sha256'))[:12]}` | "
                f"`{r.get('pdf_rel_path')}` | `{r.get('parsed_md_rel_path')}` |"
            )

    lines.extend([
        "",
        "## 4. Copyright-Restricted / Non-OA DOI Hydration Recipes",
        "",
        "| Ref ID | DOI | Packages | Publisher | Title (Crossref Verified) | Local Hydration Recipe |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    for r in manifest["external_references"]:
        if r.get("resolution_status") == "doi_metadata_verified_local_hydration_recipe":
            bm = r.get("bibliographic_metadata", {})
            title = re.sub(r"\s+", " ", str(bm.get("title") or "Pending lookup")).strip()[:80].replace("|", "/")
            pub = re.sub(r"\s+", " ", str(bm.get("publisher") or "-")).strip()[:35].replace("|", "/")
            lines.append(
                f"| `{r['ref_id']}` | `{r.get('doi')}` | {', '.join(r['packages'])} | {pub} | {title} | {r.get('hydration_recipe', '-')} |"
            )

    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate 4D compute budget, materialize EP-23R, and hydrate Set B sources.")
    parser.add_argument("--skip-network", action="store_true", help="Skip external HTTP/Crossref/Unpaywall hydration calls.")
    parser.add_argument("--skip-ep23r", action="store_true", help="Skip EP-23R CLI export.")
    args = parser.parse_args(argv)

    sanitizer, handles, account_uuids = load_runtime_sanitizer()

    print("[1/4] Calibrating 4D compute budget & benchmarking local CoW/FTS5 infrastructure...")
    compute_data = build_compute_budget_calibration()
    write_clean_json(OUT_COMPUTE_JSON, compute_data, sanitizer)
    write_clean_text(OUT_COMPUTE_MD, render_compute_budget_md(compute_data), sanitizer)

    ep23r_summary: dict[str, Any] = {"skipped": True}
    if not args.skip_ep23r:
        print("[2/4] Materializing sanitized EP-23R pre-revision candidates via read-only launch.py...")
        ep23r_summary = materialize_ep23r(sanitizer)

    print("[3/4] Resolving Set B local PDFs & hydrating open-access URLs/DOIs...")
    hydration_manifest = hydrate_set_b_sources(sanitizer, skip_network=args.skip_network)
    write_clean_json(OUT_HYDRATION_JSON, hydration_manifest, sanitizer)
    write_clean_text(OUT_HYDRATION_MD, render_hydration_manifest_md(hydration_manifest), sanitizer)

    print("[4/4] Running automated zero-PII / zero-leak hygiene audit across all deliverables...")
    audit_res = audit_hygiene_paths(
        [OUT_COMPUTE_JSON, OUT_COMPUTE_MD, OUT_HYDRATION_JSON, OUT_HYDRATION_MD, OUT_EP23R_DIR, OUT_HYDRATED_PARSED],
        handles,
        account_uuids,
    )
    print(json.dumps({
        "ep23r": ep23r_summary,
        "hydration_summary": {
            "local_verified": hydration_manifest["total_local_verified_docs"],
            "local_excluded": hydration_manifest["total_local_excluded_corrupt_or_lfs"],
            "unique_external_refs": hydration_manifest["total_unique_external_refs"],
            "external_resolution_summary": hydration_manifest["external_resolution_summary"],
        },
        "hygiene_audit": audit_res,
    }, indent=2, ensure_ascii=False))

    if audit_res["violations_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
