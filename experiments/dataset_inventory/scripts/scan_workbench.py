#!/usr/bin/env python3
"""Read-only, double-blind sanitized scanner for tiangong-lca-workbench assets.

Outputs sanitized JSON cache into experiments/dataset_inventory/_cache/workbench_scan.json.
Never reads .env, .secrets, OAuth sessions, or *.local.json.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT_ROOT = REPO_ROOT.parent
WORKBENCH_ROOT = PARENT_ROOT / "tiangong-lca-workbench"
OUT_PATH = REPO_ROOT / "experiments/dataset_inventory/_cache/workbench_scan.json"

SKIP_DIR_NAMES = {
    ".git",
    ".venv",
    ".secrets",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
}

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FEISHU_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:feishu\.cn|larksuite\.com)[^\s)\"'>]*", re.I)
SUPABASE_URL_RE = re.compile(r"https?://[^\s)\"'>]*supabase\.co[^\s)\"'>]*", re.I)
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"']+")
URL_RE = re.compile(r"https?://[^\s)\"'>\]]+")
DEMAND_ID_RE = re.compile(r"\b(?:P2-W\d+-\d+|FZ-W\d+-[A-Z0-9-]+|ELEC-2023-[A-Z0-9-]+|WASTE-BRIDGE-[A-Z0-9-]+)\b")
PKG_ID_RE = re.compile(r"\bPKG-[A-Z0-9-]+\b")


def sanitize_text(text: Any, handles: set[str] | None = None) -> str:
    if text is None:
        return ""
    s = str(text)
    s = EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", s)
    s = SUPABASE_URL_RE.sub("[REDACTED_SUPABASE_URL]", s)
    s = HOME_PATH_RE.sub("<HOME>", s)
    if handles:
        for h in handles:
            if h and len(h) >= 3:
                s = re.sub(rf"\b{re.escape(h)}\b", "[REDACTED_HANDLE]", s, flags=re.I)
    return s


def rel_path(p: Path) -> str:
    try:
        return "tiangong-lca-workbench/" + p.relative_to(WORKBENCH_ROOT).as_posix()
    except ValueError:
        return p.name


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_pdf_meta(p: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "pages": None,
        "pdf_title": "",
        "first_page_snippet": "",
        "dois": [],
        "parse_error": None,
    }
    if PdfReader is None:
        info["parse_error"] = "pypdf_not_installed"
        return info
    try:
        reader = PdfReader(str(p), strict=False)
        info["pages"] = len(reader.pages)
        meta = reader.metadata
        if meta and getattr(meta, "title", None):
            info["pdf_title"] = sanitize_text(str(meta.title).strip())[:300]
        snippet_parts = []
        doi_set: set[str] = set()
        for idx in range(min(2, len(reader.pages))):
            try:
                txt = reader.pages[idx].extract_text() or ""
            except Exception:
                txt = ""
            if idx == 0:
                snippet_parts.append(txt[:1200])
            for m in DOI_RE.findall(txt):
                doi_set.add(m.rstrip(".,;:)"))
        snippet = re.sub(r"\s+", " ", " ".join(snippet_parts)).strip()
        info["first_page_snippet"] = sanitize_text(snippet)[:500]
        info["dois"] = sorted(doi_set)[:5]
    except Exception as e:
        info["parse_error"] = type(e).__name__
    return info


def find_preparsed_siblings(pdf_path: Path, all_text_files_by_dir: dict[Path, list[Path]]) -> list[str]:
    stem = pdf_path.stem.lower()
    stem_tokens = [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", stem) if len(t) >= 3]
    matches: list[str] = []
    parent = pdf_path.parent
    # Check same dir and immediate subdirs (e.g., mineru, parsed, markdown, pages)
    candidate_dirs = [parent]
    for sub in ("mineru", "parsed", "markdown", "pages", "text", "extracted", pdf_path.stem):
        sd = parent / sub
        if sd.is_dir():
            candidate_dirs.append(sd)
    seen: set[str] = set()
    for d in candidate_dirs:
        for fp in all_text_files_by_dir.get(d, []):
            fname = fp.name.lower()
            fstem = fp.stem.lower()
            if (
                stem in fstem
                or fstem in stem
                or any(k in fname for k in ("mineru", "fulltext", "pages", "parsed", "extract"))
                or (len(stem_tokens) >= 2 and sum(1 for t in stem_tokens if t in fstem) >= max(2, len(stem_tokens) // 2))
            ):
                rp = rel_path(fp)
                if rp not in seen:
                    seen.add(rp)
                    matches.append(rp)
    return sorted(matches)[:10]


def scan_workspace_documents() -> dict[str, Any]:
    ws = WORKBENCH_ROOT / "workspace"
    pdfs: list[Path] = []
    other_primary: list[Path] = []
    text_by_dir: dict[Path, list[Path]] = defaultdict(list)

    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        dp = Path(dirpath)
        rel_parts = dp.relative_to(ws).parts
        top = rel_parts[0] if rel_parts else ""
        for fn in filenames:
            if fn.endswith(".local.json") or fn == ".env":
                continue
            fp = dp / fn
            ext = fp.suffix.lower()
            if ext == ".pdf":
                pdfs.append(fp)
            elif ext in (".md", ".txt"):
                try:
                    if fp.stat().st_size > 200:
                        text_by_dir[dp].append(fp)
                except OSError:
                    continue
            elif top == "sources" and ext in (".doc", ".docx", ".html", ".htm", ".xlsx", ".xls", ".csv"):
                other_primary.append(fp)

    print(f"[scan_workbench] Found {len(pdfs)} PDFs and {len(other_primary)} non-PDF source docs", file=sys.stderr)

    # Deduplicate hashing by (size, mtime)? No, exact sha256 for every PDF.
    # Cache pdf metadata by sha256 so identical copies aren't parsed repeatedly!
    meta_by_sha: dict[str, dict[str, Any]] = {}
    records = []
    for i, fp in enumerate(sorted(pdfs)):
        if (i + 1) % 200 == 0:
            print(f"[scan_workbench] Processed {i+1}/{len(pdfs)} PDFs...", file=sys.stderr)
        try:
            st = fp.stat()
            size = st.st_size
            sha = sha256_file(fp)
        except OSError as e:
            records.append({"path": rel_path(fp), "error": str(e)})
            continue

        if sha not in meta_by_sha:
            meta_by_sha[sha] = extract_pdf_meta(fp)
        meta = meta_by_sha[sha]
        preparsed = find_preparsed_siblings(fp, text_by_dir)
        rp = rel_path(fp)
        demands = sorted(set(DEMAND_ID_RE.findall(rp)))
        pkgs = sorted(set(PKG_ID_RE.findall(rp)))
        records.append({
            "path": rp,
            "filename": fp.name,
            "ext": ".pdf",
            "sha256": sha,
            "size_bytes": size,
            "top_dir": fp.relative_to(ws).parts[0],
            "pages": meta["pages"],
            "pdf_title": meta["pdf_title"],
            "first_page_snippet": meta["first_page_snippet"],
            "dois": meta["dois"],
            "parse_error": meta["parse_error"],
            "preparsed_paths": preparsed,
            "path_demand_ids": demands,
            "path_pkg_ids": pkgs,
        })

    other_records = []
    for fp in sorted(other_primary):
        try:
            sha = sha256_file(fp)
            size = fp.stat().st_size
        except OSError:
            continue
        rp = rel_path(fp)
        other_records.append({
            "path": rp,
            "filename": fp.name,
            "ext": fp.suffix.lower(),
            "sha256": sha,
            "size_bytes": size,
            "top_dir": "sources",
            "path_demand_ids": sorted(set(DEMAND_ID_RE.findall(rp))),
            "path_pkg_ids": sorted(set(PKG_ID_RE.findall(rp))),
        })

    # Inventory directory names for prior_production tracking
    run_dirs = sorted([p.name for p in (ws / "runs").iterdir()]) if (ws / "runs").is_dir() else []
    archive_draft_dirs = sorted([p.name for p in (ws / "archive/draft-saved").iterdir()]) if (ws / "archive/draft-saved").is_dir() else []
    archive_completed_dirs = sorted([p.name for p in (ws / "archive/completed").iterdir()]) if (ws / "archive/completed").is_dir() else []
    central_pkg_dirs = sorted([p.name for p in (ws / "central-packages").iterdir()]) if (ws / "central-packages").is_dir() else []

    return {
        "total_pdf_files": len(records),
        "unique_pdf_sha256": len(meta_by_sha),
        "pdf_records": records,
        "other_primary_sources": other_records,
        "run_dirs": run_dirs,
        "archive_draft_dirs": archive_draft_dirs,
        "archive_completed_dirs": archive_completed_dirs,
        "central_pkg_dirs": central_pkg_dirs,
    }


def scan_sqlite_ledgers(handles: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    wb_db = WORKBENCH_ROOT / ".control/workbench.sqlite"
    if wb_db.is_file():
        conn = sqlite3.connect(f"file:{wb_db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        tasks = []
        for r in conn.execute("SELECT task_id, package_id, title, status, created_at, updated_at FROM tasks"):
            tasks.append({
                "task_id": r["task_id"],
                "package_id": r["package_id"],
                "title": sanitize_text(r["title"], handles),
                "status": r["status"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        units = []
        for r in conn.execute("SELECT unit_id, task_id, title, run_dir, status, candidate_sha256, pass_review_id, result_ref, created_at, updated_at FROM units"):
            units.append({
                "unit_id": r["unit_id"],
                "task_id": r["task_id"],
                "title": sanitize_text(r["title"], handles),
                "run_dir": sanitize_text(r["run_dir"], handles),
                "status": r["status"],
                "candidate_sha256": r["candidate_sha256"],
                "pass_review_id": r["pass_review_id"],
                "result_ref": r["result_ref"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        reviews = []
        by_unit: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in conn.execute(
            "SELECT review_id, unit_id, candidate_sha256, review_kind, status, verdict, blocking_count, blocking_findings_json, created_at, completed_at FROM reviews ORDER BY created_at"
        ):
            findings = []
            if r["blocking_findings_json"]:
                try:
                    raw_f = json.loads(r["blocking_findings_json"])
                    if isinstance(raw_f, list):
                        for item in raw_f[:5]:
                            findings.append(sanitize_text(item, handles)[:300])
                except Exception:
                    pass
            rec = {
                "review_id": r["review_id"],
                "unit_id": r["unit_id"],
                "candidate_sha256": r["candidate_sha256"],
                "review_kind": r["review_kind"],
                "status": r["status"],
                "verdict": r["verdict"],
                "blocking_count": r["blocking_count"],
                "blocking_findings_sample": findings,
                "created_at": r["created_at"],
                "completed_at": r["completed_at"],
            }
            reviews.append(rec)
            by_unit[r["unit_id"]].append(rec)

        rework_pairs = []
        for uid, revs in by_unit.items():
            verdicts = [x["verdict"] for x in revs]
            if "needs_revision" in verdicts and "pass" in verdicts:
                rework_pairs.append({
                    "unit_id": uid,
                    "review_count": len(revs),
                    "verdict_sequence": verdicts,
                })

        out["workbench_sqlite"] = {
            "tasks_count": len(tasks),
            "tasks": tasks,
            "units_count": len(units),
            "units": units,
            "reviews_count": len(reviews),
            "verdict_counts": dict(Counter((r["verdict"], r["status"]) for r in reviews)),
            "needs_revision_to_pass_units": rework_pairs,
            "reviews": reviews,
        }
        conn.close()

    legacy_db = WORKBENCH_ROOT / ".control/harness.legacy-20261205.sqlite"
    if legacy_db.is_file():
        conn = sqlite3.connect(f"file:{legacy_db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        t_cols = [r[1] for r in conn.execute("PRAGMA table_info(work_tasks)").fetchall()]
        s_cols = [r[1] for r in conn.execute("PRAGMA table_info(work_scope_items)").fetchall()]
        legacy_tasks = []
        for r in conn.execute("SELECT * FROM work_tasks"):
            d = dict(r)
            legacy_tasks.append({
                k: sanitize_text(v, handles)[:200]
                for k, v in d.items()
                if k in ("id", "task_id", "package_id", "package_key", "title", "status", "created_at", "updated_at")
            })
        scope_items = []
        for r in conn.execute("SELECT * FROM work_scope_items"):
            d = dict(r)
            scope_items.append({
                k: sanitize_text(v, handles)[:200]
                for k, v in d.items()
                if k in ("id", "task_id", "demand_id", "scope_key", "item_id", "title", "status", "result_ref")
            })
        out["legacy_sqlite"] = {
            "work_tasks_cols": t_cols,
            "work_scope_items_cols": s_cols,
            "work_tasks_count": len(legacy_tasks),
            "work_tasks": legacy_tasks,
            "work_scope_items_count": len(scope_items),
            "work_scope_items": scope_items,
        }
        conn.close()
    return out


def scan_feishu_snapshot() -> tuple[dict[str, Any], set[str]]:
    fdir = WORKBENCH_ROOT / "workspace/reports/feishu-inventory-20261203"
    raw = json.loads((fdir / "00_raw_snapshot.json").read_text(encoding="utf-8"))

    # Collect handles in memory ONLY (never written out) to sanitize text fields
    handles: set[str] = set()
    for d in raw.get("demands", []):
        ni = d.get("normalized_item", {})
        rf = d.get("raw_fields", {})
        for val in (ni.get("assignee"), rf.get("认领人"), rf.get("调度人")):
            if isinstance(val, str) and val.strip():
                handles.add(val.strip())
    for pr in raw.get("packages_reviews", []):
        rf = pr.get("fields", pr.get("raw_fields", pr)) if isinstance(pr, dict) else {}
        if isinstance(rf, dict):
            for k in ("主审", "指派人", "认领人", "调度人"):
                val = rf.get(k)
                if isinstance(val, str) and val.strip():
                    handles.add(val.strip())

    # Read 02_demands_reference_sheet.csv for routing/work_mode/package classifications
    csv_by_id: dict[str, dict[str, str]] = {}
    with (fdir / "02_demands_reference_sheet.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            did = row.get("需求ID", "").strip()
            if did:
                csv_by_id[did] = row

    demands_clean = []
    status_counts = Counter()
    domain_counts = Counter()
    work_mode_counts = Counter()
    suggested_pkg_counts = Counter()
    reason_counts = Counter()
    source_urls_demands = []

    for d in raw.get("demands", []):
        ni = d.get("normalized_item", {})
        rf = d.get("raw_fields", {})
        did = ni.get("demand_id") or d.get("demand_id") or ""
        crow = csv_by_id.get(did, {})
        status = ni.get("status") or ""
        domain = ni.get("domain") or ""
        reason = ni.get("reason_code") or ""
        work_mode = crow.get("建议工作模式", "")
        sub_class = crow.get("建议子类", "")
        suggested_pkg = crow.get("建议中央调度包号", "") or rf.get("中央调度包号", "") or rf.get("承接包号", "")

        status_counts[status] += 1
        domain_counts[domain] += 1
        if work_mode:
            work_mode_counts[work_mode] += 1
        if suggested_pkg:
            suggested_pkg_counts[suggested_pkg] += 1
        if reason:
            reason_counts[reason] += 1

        # Extract external non-Feishu URLs and DOIs from source_hints / scope_summary / outcome_summary
        text_blob = "\n".join(
            str(x or "")
            for x in (
                ni.get("source_hints"),
                ni.get("scope_summary"),
                ni.get("outcome_summary"),
                ni.get("acceptance_criteria"),
            )
        )
        urls = [
            u.rstrip(".,;)]")
            for u in URL_RE.findall(text_blob)
            if not re.search(r"feishu\.cn|larksuite\.com|supabase\.co", u, re.I)
        ]
        dois = sorted(set(m.rstrip(".,;:)") for m in DOI_RE.findall(text_blob)))
        if urls or dois:
            source_urls_demands.append({
                "demand_id": did,
                "status": status,
                "domain": domain,
                "suggested_pkg": suggested_pkg,
                "title": sanitize_text(ni.get("title"), handles)[:200],
                "urls": sorted(set(urls))[:10],
                "dois": dois[:10],
            })

        demands_clean.append({
            "demand_id": did,
            "title": sanitize_text(ni.get("title"), handles)[:250],
            "domain": domain,
            "priority": ni.get("priority") or "",
            "status": status,
            "target_type": ni.get("target_type") or "",
            "target_ref": ni.get("target_ref") or "",
            "demand_edges": ni.get("demand_edges"),
            "canonical_flow_id": ni.get("canonical_flow_id") or "",
            "build_wave": ni.get("build_wave") or "",
            "deliverable_type": ni.get("deliverable_type") or "",
            "work_bundle": ni.get("work_bundle") or "",
            "flow_status": ni.get("flow_status") or "",
            "reason_code": sanitize_text(reason, handles),
            "result_ref": ni.get("result_ref") or "",
            "review_id": ni.get("review_id") or "",
            "work_mode": work_mode,
            "sub_class": sub_class,
            "suggested_pkg": suggested_pkg,
            "assigned_pkg": rf.get("承接包号") or rf.get("中央调度包号") or "",
            "national_db": crow.get("是否国家库需求", ""),
            "urls": sorted(set(urls))[:10],
            "dois": dois[:10],
            "source_hints_clean": sanitize_text(ni.get("source_hints"), handles)[:400],
            "outcome_summary_clean": sanitize_text(ni.get("outcome_summary"), handles)[:300],
        })

    # Packages sheet
    pkgs_clean = []
    with (fdir / "03_packages_reference_sheet.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            pkgs_clean.append({
                "package_id": row.get("package_id", ""),
                "title": sanitize_text(row.get("标题", ""), handles),
                "chain": sanitize_text(row.get("产业链", ""), handles),
                "wave": row.get("建设波次", ""),
                "priority": row.get("优先级", ""),
                "tier": row.get("包梯队", ""),
                "member_count": row.get("成员数", ""),
                "edges": row.get("覆盖缺口边数", ""),
                "claimed_count": row.get("含在途claimed数", ""),
                "action": sanitize_text(row.get("建议处置动作", ""), handles),
            })

    summary = {
        "fetched_at_utc": raw.get("fetched_at_utc"),
        "total_demands": len(demands_clean),
        "status_counts": dict(status_counts),
        "domain_counts": dict(domain_counts),
        "work_mode_counts": dict(work_mode_counts),
        "suggested_pkg_counts": dict(suggested_pkg_counts),
        "reason_counts_top30": dict(reason_counts.most_common(30)),
        "demands_with_urls_or_dois_count": len(source_urls_demands),
        "packages": pkgs_clean,
        "demands": demands_clean,
        "redacted_handle_count": len(handles),
    }
    return summary, handles


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    feishu_data, handles = scan_feishu_snapshot()
    ws_data = scan_workspace_documents()
    sqlite_data = scan_sqlite_ledgers(handles)

    result = {
        "feishu_snapshot_20261203": feishu_data,
        "workspace_scan": ws_data,
        "sqlite_ledgers": sqlite_data,
    }
    # Stringify tuple keys in verdict_counts
    if "workbench_sqlite" in result["sqlite_ledgers"]:
        vc = result["sqlite_ledgers"]["workbench_sqlite"]["verdict_counts"]
        result["sqlite_ledgers"]["workbench_sqlite"]["verdict_counts"] = {
            f"{k[0]}|{k[1]}": v for k, v in vc.items()
        }

    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[scan_workbench] Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)", file=sys.stderr)
    print(json.dumps({
        "total_pdf_files": ws_data["total_pdf_files"],
        "unique_pdf_sha256": ws_data["unique_pdf_sha256"],
        "other_primary_sources": len(ws_data["other_primary_sources"]),
        "feishu_demands": feishu_data["total_demands"],
        "feishu_with_urls_or_dois": feishu_data["demands_with_urls_or_dois_count"],
        "wb_reviews": sqlite_data.get("workbench_sqlite", {}).get("reviews_count"),
        "wb_rework_pairs": len(sqlite_data.get("workbench_sqlite", {}).get("needs_revision_to_pass_units", [])),
        "legacy_tasks": sqlite_data.get("legacy_sqlite", {}).get("work_tasks_count"),
        "legacy_scope_items": sqlite_data.get("legacy_sqlite", {}).get("work_scope_items_count"),
    }, indent=2))


if __name__ == "__main__":
    main()
