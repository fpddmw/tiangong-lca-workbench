#!/usr/bin/env python3
"""Read-only, double-blind sanitized scanner for sibling htam repository assets.

STRICT REDLINES:
- Strictly skips .local-private (ecoinvent commercial data), .env, .secrets, *.local.json, .git.
- Never writes PII, personal handles, account/owner UUIDs, emails, or home-directory paths.
- Outputs sanitized summary JSON to experiments/dataset_inventory/_cache/htam_scan.json.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import logging
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

logging.getLogger("pypdf").setLevel(logging.CRITICAL)

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT_ROOT = REPO_ROOT.parent
HTAM_ROOT = PARENT_ROOT / "htam"
OUT_PATH = REPO_ROOT / "experiments/dataset_inventory/_cache/htam_scan.json"

SKIP_DIR_NAMES = {
    ".local-private",
    ".git",
    ".venv",
    ".secrets",
    ".toolchain",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".cache",
}

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FEISHU_URL_RE = re.compile(r"https?://[^\s)\"'>]*(?:feishu\.cn|larksuite\.com)[^\s)\"'>]*", re.I)
SUPABASE_URL_RE = re.compile(r"https?://[^\s)\"'>]*supabase\.co[^\s)\"'>]*", re.I)
HOME_PATH_RE = re.compile(r"/Users/[^/\s\"']+")
OWNER_HINT_RE = re.compile(r"(?:所有者|owner)\s+[0-9a-f]{6,12}\b", re.I)


def sanitize_text(text: Any, account_uuids: set[str] | None = None) -> str:
    if text is None:
        return ""
    s = str(text)
    s = EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = FEISHU_URL_RE.sub("[REDACTED_FEISHU_URL]", s)
    s = SUPABASE_URL_RE.sub("[REDACTED_SUPABASE_URL]", s)
    s = HOME_PATH_RE.sub("<HOME>", s)
    s = OWNER_HINT_RE.sub("所有者 [REDACTED_OWNER]", s)
    if account_uuids:
        for au in account_uuids:
            if au and len(au) >= 8:
                s = s.replace(au, "[REDACTED_ACCOUNT]")
                s = s.replace(au[:8], "[REDACTED_OWNER]")
    return s


def rel_path(p: Path) -> str:
    try:
        return "htam/" + p.relative_to(HTAM_ROOT).as_posix()
    except ValueError:
        return p.name


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_magic_and_meta(p: Path, size: int) -> dict[str, Any]:
    info: dict[str, Any] = {
        "file_integrity": "valid_pdf",
        "magic_prefix": "",
        "pages": None,
        "pdf_title": "",
        "first_page_snippet": "",
        "dois": [],
        "parse_error": None,
    }
    if size == 0:
        info["file_integrity"] = "corrupted_or_html_stub"
        info["parse_error"] = "EmptyFileError"
        return info

    try:
        with p.open("rb") as f:
            head = f.read(64)
    except OSError as e:
        info["file_integrity"] = "corrupted_or_html_stub"
        info["parse_error"] = type(e).__name__
        return info

    head_lstrip = head.lstrip(b"\xef\xbb\xbf\r\n\t ")
    info["magic_prefix"] = head_lstrip[:16].decode("latin-1", errors="replace")

    if head_lstrip.startswith(b"version https://git-lfs.github.com/spec/v1"):
        info["file_integrity"] = "git_lfs_pointer"
        info["parse_error"] = "GitLfsPointer"
        return info

    if not head_lstrip.startswith(b"%PDF-") and b"%PDF-" not in head[:32]:
        info["file_integrity"] = "corrupted_or_html_stub"
        info["parse_error"] = "NonPdfHeader"
        return info

    if PdfReader is None:
        info["parse_error"] = "pypdf_not_installed"
        return info

    try:
        reader = PdfReader(str(p), strict=False)
        if getattr(reader, "is_encrypted", False):
            try:
                dec = reader.decrypt("")
                if dec == 0:
                    info["file_integrity"] = "encrypted_pdf"
                    info["parse_error"] = "EncryptedPdf"
                    return info
            except Exception as e:
                info["file_integrity"] = "encrypted_pdf"
                info["parse_error"] = type(e).__name__
                return info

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
        etype = type(e).__name__
        info["parse_error"] = etype
        if etype == "DependencyError":
            info["file_integrity"] = "encrypted_pdf"
        else:
            # Valid %PDF- header but pypdf choked; still classify corrupted if PdfReadError/EmptyFileError
            if etype in ("EmptyFileError", "PdfReadError"):
                info["file_integrity"] = "corrupted_or_html_stub"
    return info


def find_preparsed_siblings(pdf_path: Path, all_text_files_by_dir: dict[Path, list[Path]]) -> list[str]:
    stem = pdf_path.stem.lower()
    stem_tokens = [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", stem) if len(t) >= 3]
    matches: list[str] = []
    parent = pdf_path.parent
    candidate_dirs = [parent]
    for sub in ("mineru", "parsed", "markdown", "pages", "text", "extracted", "fulltext", pdf_path.stem):
        sd = parent / sub
        if sd.is_dir():
            candidate_dirs.append(sd)
    if parent.parent != HTAM_ROOT:
        for sub in ("mineru", "parsed", "markdown", "text", "fulltext"):
            sd = parent.parent / sub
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


def scan_htam_pdfs() -> dict[str, Any]:
    pdfs: list[Path] = []
    text_by_dir: dict[Path, list[Path]] = defaultdict(list)
    snapshot_dirs: list[str] = []

    for dirpath, dirnames, filenames in os.walk(HTAM_ROOT):
        dirnames[:] = [
            d for d in dirnames
            if d not in SKIP_DIR_NAMES and not d.startswith(".local")
        ]
        dp = Path(dirpath)
        dname_lower = dp.name.lower()
        if "state100" in dname_lower or "matrix-audit" in dname_lower or dname_lower == "frozen":
            snapshot_dirs.append(rel_path(dp))
        for fn in filenames:
            if fn.endswith(".local.json") or fn == ".env" or fn.startswith(".env."):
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

    print(f"[scan_htam] Found {len(pdfs)} PDFs (excluding .local-private)", file=sys.stderr)

    meta_by_sha: dict[str, dict[str, Any]] = {}
    records = []
    top_counts = Counter()
    integrity_counts = Counter()
    for i, fp in enumerate(sorted(pdfs)):
        if (i + 1) % 300 == 0:
            print(f"[scan_htam] Processed {i+1}/{len(pdfs)} PDFs...", file=sys.stderr)
        try:
            size = fp.stat().st_size
            sha = sha256_file(fp)
        except OSError as e:
            records.append({"path": rel_path(fp), "error": str(e)})
            continue
        if sha not in meta_by_sha:
            meta_by_sha[sha] = inspect_magic_and_meta(fp, size)
        meta = meta_by_sha[sha]
        integrity_counts[meta["file_integrity"]] += 1
        rp = rel_path(fp)
        rel_parts = fp.relative_to(HTAM_ROOT).parts
        top = rel_parts[0] if rel_parts else ""
        sub = "/".join(rel_parts[:2]) if len(rel_parts) >= 2 else top
        top_counts[sub] += 1
        records.append({
            "path": rp,
            "filename": fp.name,
            "ext": ".pdf",
            "sha256": sha,
            "size_bytes": size,
            "top_dir": top,
            "sub_dir": sub,
            "file_integrity": meta["file_integrity"],
            "pages": meta["pages"],
            "pdf_title": meta["pdf_title"],
            "first_page_snippet": meta["first_page_snippet"],
            "dois": meta["dois"],
            "parse_error": meta["parse_error"],
            "preparsed_paths": find_preparsed_siblings(fp, text_by_dir),
        })

    projects_dir = HTAM_ROOT / "projects"
    project_dirs = sorted([p.name for p in projects_dir.iterdir() if p.is_dir()]) if projects_dir.is_dir() else []

    foundry_ws_dir = HTAM_ROOT / "archive/legacy/foundry/workspaces"
    foundry_workspaces = []
    if foundry_ws_dir.is_dir():
        for p in sorted(foundry_ws_dir.iterdir()):
            if p.is_dir():
                pdf_cnt = sum(1 for _ in p.rglob("*.pdf"))
                md_cnt = sum(1 for _ in p.rglob("*.md"))
                foundry_workspaces.append({"name": p.name, "pdf_count": pdf_cnt, "md_count": md_cnt})

    return {
        "total_pdf_files": len(records),
        "unique_pdf_sha256": len(meta_by_sha),
        "file_integrity_counts_raw": dict(integrity_counts),
        "pdf_by_subdir": dict(top_counts.most_common(40)),
        "snapshot_dirs": sorted(set(snapshot_dirs)),
        "project_dirs": project_dirs,
        "foundry_workspaces_count": len(foundry_workspaces),
        "foundry_workspaces": foundry_workspaces,
        "pdf_records": records,
    }


def scan_snapshots_and_remediation() -> dict[str, Any]:
    out: dict[str, Any] = {}
    ma_root = HTAM_ROOT / "projects/lcia-studies/runs/matrix-audit-20261129"
    account_uuids: set[str] = set()

    if ma_root.is_dir():
        frozen_dir = ma_root / "frozen"
        manifest_path = frozen_dir / "SNAPSHOT-MANIFEST.json"
        if manifest_path.is_file():
            out["frozen_20261130_manifest"] = json.loads(manifest_path.read_text(encoding="utf-8"))

        rem_dir = ma_root / "remediation"
        if rem_dir.is_dir():
            summary_path = rem_dir / "clean-defect-registry-summary.json"
            if summary_path.is_file():
                out["clean_defect_registry_summary"] = json.loads(summary_path.read_text(encoding="utf-8"))

            # First pass: collect owner/process_owner UUIDs in memory ONLY to strip them everywhere
            for csv_name in ("bucket-a-verified-offline-repairs.csv", "bucket-b-teacher-escalation.csv"):
                cp = rem_dir / csv_name
                if cp.is_file():
                    with cp.open(encoding="utf-8-sig") as f:
                        for row in csv.DictReader(f):
                            for k in ("owner", "process_owner"):
                                val = (row.get(k) or "").strip()
                                if val:
                                    account_uuids.add(val)

            def parse_remediation_csv(cp: Path) -> list[dict[str, Any]]:
                rows = []
                with cp.open(encoding="utf-8-sig") as f:
                    for row in csv.DictReader(f):
                        rows.append({
                            "defect_id": row.get("defect_id", ""),
                            "process_id": row.get("process_id", ""),
                            "version": row.get("version", ""),
                            "process_name": sanitize_text(row.get("process_name", ""), account_uuids),
                            "object": row.get("object", ""),
                            "rule_id": row.get("rule_id", ""),
                            "bucket": row.get("bucket", ""),
                            "severity": row.get("severity", ""),
                            "issue_type": row.get("issue_type", ""),
                            "exchange_ids": row.get("exchange_ids", ""),
                            "evidence_summary": sanitize_text(row.get("evidence_summary", ""), account_uuids)[:500],
                            "decision_needed": sanitize_text(row.get("decision_needed", ""), account_uuids)[:300],
                        })
                return rows

            bucket_a_p = rem_dir / "bucket-a-verified-offline-repairs.csv"
            bucket_b_p = rem_dir / "bucket-b-teacher-escalation.csv"
            if bucket_a_p.is_file():
                ba = parse_remediation_csv(bucket_a_p)
                out["bucket_a"] = ba
                out["bucket_a_count"] = len(ba)
                out["bucket_a_by_rule"] = dict(Counter(r["rule_id"] for r in ba))
            if bucket_b_p.is_file():
                bb = parse_remediation_csv(bucket_b_p)
                out["bucket_b"] = bb
                out["bucket_b_count"] = len(bb)
                out["bucket_b_by_rule"] = dict(Counter(r["rule_id"] for r in bb))

            # False-positive registry (158 rows) from candidate-screening-ledger.json.gz -> gate1
            ledger_gz = rem_dir / "candidate-screening-ledger.json.gz"
            if ledger_gz.is_file():
                with gzip.open(ledger_gz, "rt", encoding="utf-8") as gz:
                    ledger_data = json.load(gz)
                rows_list = (
                    ledger_data.get("gate1", [])
                    if isinstance(ledger_data, dict)
                    else ledger_data
                )
                fp_rows = []
                disp_counts = Counter()
                for item in rows_list:
                    if not isinstance(item, dict):
                        continue
                    for k in ("owner", "process_owner", "user_id"):
                        v = item.get(k)
                        if isinstance(v, str) and v.strip():
                            account_uuids.add(v.strip())
                    disp = str(item.get("status") or item.get("disposition") or item.get("verdict") or "")
                    disp_counts[disp] += 1
                    if "误报" in disp or "false_positive" in disp.lower():
                        clean_item = {
                            k: sanitize_text(v, account_uuids)[:400] if isinstance(v, str) else v
                            for k, v in item.items()
                            if k not in ("owner", "process_owner", "user_id", "raw_evidence")
                        }
                        fp_rows.append(clean_item)
                out["screening_ledger_total"] = len(rows_list)
                out["screening_ledger_dispositions"] = dict(disp_counts)
                out["false_positives_count"] = len(fp_rows)
                out["false_positives"] = fp_rows

    # Parse 2026-09-21 CSVs (avoiding Git LFS pointer process-census.json)
    s0921 = HTAM_ROOT / "projects/lcia-studies/runs/state100-compute-20260921"
    if s0921.is_dir():
        sel_csv = s0921 / "selected-process-versions.csv"
        hist_csv = s0921 / "historical-process-versions.csv"
        sel_rows = []
        hist_rows = []
        if sel_csv.is_file():
            with sel_csv.open(encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    sel_rows.append({
                        "id": row.get("id", ""),
                        "version": row.get("version", ""),
                        "state_code": row.get("state_code", ""),
                        "modified_at": row.get("modified_at", ""),
                        "md5": row.get("database_json_md5", ""),
                    })
        if hist_csv.is_file():
            with hist_csv.open(encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    hist_rows.append({
                        "id": row.get("id", ""),
                        "version": row.get("version", ""),
                        "state_code": row.get("state_code", ""),
                        "modified_at": row.get("modified_at", ""),
                        "md5": row.get("database_json_md5", ""),
                    })
        out["snapshot_20260921"] = {
            "selected_count": len(sel_rows),
            "selected_unique_uuids": len({r["id"] for r in sel_rows}),
            "historical_count": len(hist_rows),
            "historical_unique_uuids": len({r["id"] for r in hist_rows}),
            "selected_rows": sel_rows,
            "historical_rows": hist_rows,
        }

    out["redacted_account_uuid_count"] = len(account_uuids)
    return out


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not HTAM_ROOT.is_dir():
        print(f"[scan_htam] ERROR: {HTAM_ROOT} not found", file=sys.stderr)
        sys.exit(1)
    pdf_data = scan_htam_pdfs()
    snap_data = scan_snapshots_and_remediation()
    result = {
        "htam_pdfs": pdf_data,
        "snapshots_and_remediation": snap_data,
    }
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[scan_htam] Wrote {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)", file=sys.stderr)
    print(json.dumps({
        "total_pdf_files": pdf_data["total_pdf_files"],
        "unique_pdf_sha256": pdf_data["unique_pdf_sha256"],
        "file_integrity_counts_raw": pdf_data["file_integrity_counts_raw"],
        "project_dirs": len(pdf_data["project_dirs"]),
        "foundry_workspaces": pdf_data["foundry_workspaces_count"],
        "bucket_a_count": snap_data.get("bucket_a_count"),
        "bucket_b_count": snap_data.get("bucket_b_count"),
        "false_positives_count": snap_data.get("false_positives_count"),
        "snap_20260921_selected": snap_data.get("snapshot_20260921", {}).get("selected_count"),
        "snap_20260921_historical": snap_data.get("snapshot_20260921", {}).get("historical_count"),
    }, indent=2))


if __name__ == "__main__":
    main()
