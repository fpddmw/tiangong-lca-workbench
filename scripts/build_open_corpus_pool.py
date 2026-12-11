#!/usr/bin/env python3
"""Assemble the clean temporally-scoped open corpus pool (`_shared_snapshots/open_corpus_pool`).

1. Parses any locally available, unparsed `Set B` or `post_freeze_eval_eligible` PDFs
   via `pypdf.PdfReader` into `[Page N]` Markdown under `datasets/_hydrated_sources/local_set_b_parsed/`.
2. Mounts all sanitized pre-parsed ledger documents, newly parsed local clean PDFs,
   hydrated Set B OA Markdowns, and Set A primary Markdowns into `_shared_snapshots/open_corpus_pool/`.
3. Builds `_corpus_fts.sqlite` via `CorpusStore.rebuild_index()` and writes tracked `POOL_MANIFEST.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parent.parent
PARENT_ROOT = REPO_ROOT.parent
EXPERIMENTS_DIR = REPO_ROOT
if str(EXPERIMENTS_DIR) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS_DIR))

from lci_bench.schemas import atomic_write_json, sha256_file
from lci_bench.store import CorpusStore, PAGE_MARKER_RE
from sandbox_store.materialize_base import Sanitizer, scan_text_for_leaks

LEDGER_PATH = EXPERIMENTS_DIR / "datasets" / "inventory" / "corpus_documents_ledger.jsonl"
HYDRATION_MANIFEST_PATH = EXPERIMENTS_DIR / "datasets" / "inventory" / "SET_B_HYDRATION_MANIFEST.json"
ROSTER_PATH = EXPERIMENTS_DIR / "docs" / "active_benchmark_roster.json"
LOCAL_PARSED_DIR = EXPERIMENTS_DIR / "datasets" / "_hydrated_sources" / "local_set_b_parsed"
OA_PARSED_DIR = EXPERIMENTS_DIR / "datasets" / "_hydrated_sources" / "parsed"
POOL_DIR = EXPERIMENTS_DIR / "datasets" / "_shared_snapshots" / "open_corpus_pool"


def _is_forbidden_source_path(rel_path: str) -> bool:
    low = rel_path.lower()
    return ".local-private" in low or ".toolchain" in low or "/.env" in low or "/.secrets" in low


def _clean_surrogates(text: str) -> str:
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _ensure_page_markers(text: str) -> tuple[str, int]:
    stripped = _clean_surrogates(text).strip()
    if not stripped:
        return "", 0
    matches = list(PAGE_MARKER_RE.finditer(stripped))
    if matches:
        return stripped + "\n", len(matches)
    return f"[Page 1]\n{stripped}\n", 1


def _extract_pdf_pages(pdf_path: Path, sanitizer: Sanitizer) -> tuple[str, int]:
    reader = PdfReader(str(pdf_path))
    chunks: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        clean_txt = sanitizer.scrub_str(_clean_surrogates(txt)).strip()
        if not clean_txt:
            clean_txt = "(no extractable text on this page)"
        chunks.append(f"[Page {idx}]\n{clean_txt}")
    return ("\n\n".join(chunks) + "\n") if chunks else "", len(reader.pages)


def build_open_corpus_pool() -> dict[str, Any]:
    sanitizer = Sanitizer()
    roster = json.loads(ROSTER_PATH.read_text(encoding="utf-8"))
    set_b_ids = {e["episode_id"] for e in roster["set_b_main_test"]["episodes"]}

    ledger_rows = [
        json.loads(line)
        for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    hyd_manifest = json.loads(HYDRATION_MANIFEST_PATH.read_text(encoding="utf-8"))
    oa_meta_by_id = {
        str(r["ref_id"]): r
        for r in hyd_manifest.get("external_references", [])
        if r.get("ref_id")
    }

    LOCAL_PARSED_DIR.mkdir(parents=True, exist_ok=True)
    docs_dir = POOL_DIR / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)

    # Remove stale files so rebuild is deterministic
    for existing in docs_dir.glob("*.md"):
        existing.unlink()

    newly_parsed_local_clean = 0
    parse_errors: list[dict[str, str]] = []
    mounted_meta: dict[str, dict[str, Any]] = {}
    ledger_mounted = 0
    zero_exposure_mounted = 0
    oa_mounted = 0
    set_a_mounted = 0

    for row in ledger_rows:
        doc_id = str(row["doc_id"])
        linked_eps = set(row.get("linked_candidate_episodes") or [])
        is_clean = bool(row.get("post_freeze_eval_eligible"))
        rel_canon = str(row.get("canonical_path") or "")
        if _is_forbidden_source_path(rel_canon):
            continue

        md_text = ""
        page_count = 0

        # 1. Use existing preparsed_paths on sibling disk if available
        for pre_rel in row.get("preparsed_paths") or []:
            if _is_forbidden_source_path(str(pre_rel)):
                continue
            cand_path = PARENT_ROOT / str(pre_rel)
            if cand_path.is_file():
                raw = cand_path.read_text(encoding="utf-8", errors="ignore")
                cleaned = sanitizer.scrub_str(raw)
                md_text, page_count = _ensure_page_markers(cleaned)
                if md_text:
                    break

        # 2. Otherwise, if Set B or zero-exposure clean valid_pdf, parse with pypdf & cache
        if not md_text and row.get("file_integrity") == "valid_pdf" and (is_clean or (linked_eps & set_b_ids)):
            cached = LOCAL_PARSED_DIR / f"{doc_id}.md"
            if cached.is_file():
                raw = cached.read_text(encoding="utf-8", errors="ignore")
                md_text, page_count = _ensure_page_markers(raw)
            else:
                pdf_path = PARENT_ROOT / rel_canon
                if pdf_path.is_file():
                    try:
                        md_text, page_count = _extract_pdf_pages(pdf_path, sanitizer)
                        if md_text:
                            cached.write_text(md_text, encoding="utf-8")
                            newly_parsed_local_clean += 1
                    except Exception as exc:
                        parse_errors.append({"doc_id": doc_id, "error": f"{type(exc).__name__}: {exc}"})

        if not md_text:
            continue

        out_md = docs_dir / f"{doc_id}.md"
        out_md.write_text(md_text, encoding="utf-8")
        ledger_mounted += 1
        if is_clean:
            zero_exposure_mounted += 1
        mounted_meta[doc_id] = {
            "doc_id": doc_id,
            "title": sanitizer.scrub_str(str(row.get("title") or doc_id)),
            "doc_genre": row.get("doc_genre"),
            "sector": row.get("sector"),
            "parsed_pages": page_count,
            "sha256": sha256_file(out_md),
            "post_freeze_eval_eligible": is_clean,
            "snapshot_temporality": row.get("snapshot_temporality"),
            "source_origin": "ledger_primary",
        }

    # 3. Mount all Set B hydrated OA Markdowns from datasets/_hydrated_sources/parsed/
    for md_path in sorted(OA_PARSED_DIR.glob("SETB-REF-*.md")):
        ref_id = md_path.stem.split("_", 1)[0]
        if ref_id in mounted_meta:
            continue
        raw = md_path.read_text(encoding="utf-8", errors="ignore")
        cleaned = sanitizer.scrub_str(raw)
        md_text, page_count = _ensure_page_markers(cleaned)
        if not md_text:
            continue
        out_md = docs_dir / f"{ref_id}.md"
        out_md.write_text(md_text, encoding="utf-8")
        oa_mounted += 1
        zero_exposure_mounted += 1
        ref_info = oa_meta_by_id.get(ref_id, {})
        bib = ref_info.get("bibliographic_metadata") or {}
        mounted_meta[ref_id] = {
            "doc_id": ref_id,
            "title": sanitizer.scrub_str(str(bib.get("title") or ref_id)),
            "doc_genre": "journal_paper_or_report",
            "sector": "set_b_oa_hydrated",
            "parsed_pages": page_count,
            "sha256": sha256_file(out_md),
            "post_freeze_eval_eligible": True,
            "snapshot_temporality": "pre_20261130",
            "linked_packages": ref_info.get("packages") or [],
            "source_origin": "set_b_oa_hydrated",
        }

    # 4. Fill any Set A pilot Markdown doc IDs missing from pre-parsed ledger
    pilot_root = EXPERIMENTS_DIR / "datasets" / "set_a"
    for ep_dir in sorted(pilot_root.glob("EP-*")):
        cat_path = ep_dir / "corpus" / "catalog.json"
        ep_cat: dict[str, Any] = {}
        if cat_path.is_file():
            cat_doc = json.loads(cat_path.read_text(encoding="utf-8"))
            ep_cat = {
                str(d["doc_id"]): d
                for d in (cat_doc.get("documents", []) if isinstance(cat_doc, dict) else cat_doc)
                if isinstance(d, dict) and d.get("doc_id")
            }
        for md_path in sorted((ep_dir / "corpus" / "docs").glob("*.md")):
            doc_id = md_path.stem
            if doc_id in mounted_meta:
                continue
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            md_text, page_count = _ensure_page_markers(sanitizer.scrub_str(raw))
            if not md_text:
                continue
            out_md = docs_dir / f"{doc_id}.md"
            out_md.write_text(md_text, encoding="utf-8")
            set_a_mounted += 1
            meta = ep_cat.get(doc_id, {})
            mounted_meta[doc_id] = {
                "doc_id": doc_id,
                "title": sanitizer.scrub_str(str(meta.get("title") or doc_id)),
                "doc_genre": meta.get("doc_genre") or "primary_source",
                "sector": meta.get("sector") or "general_industrial",
                "parsed_pages": page_count,
                "sha256": sha256_file(out_md),
                "post_freeze_eval_eligible": bool(meta.get("post_freeze_eval_eligible", False)),
                "snapshot_temporality": meta.get("snapshot_temporality") or "pre_20261130",
                "source_origin": f"pilot_{ep_dir.name}",
            }

    catalog_docs = [mounted_meta[k] for k in sorted(mounted_meta)]
    catalog_path = POOL_DIR / "catalog.json"
    catalog_sha = atomic_write_json(
        catalog_path,
        {"schema": "lci-bench.open-corpus-catalog.v1", "documents": catalog_docs},
    )

    store = CorpusStore(POOL_DIR)
    fts_res = store.rebuild_index()
    probe = store.search("concrete", limit=3)

    manifest = {
        "schema": "icml-lca-open-corpus-pool-manifest.v1",
        "pool_dir_rel": "datasets/_shared_snapshots/open_corpus_pool",
        "catalog_sha256": catalog_sha,
        "counts": {
            "total_mounted_docs": len(catalog_docs),
            "ledger_docs_mounted": ledger_mounted,
            "newly_parsed_local_clean_pdfs": newly_parsed_local_clean,
            "hydrated_oa_docs_mounted": oa_mounted,
            "set_a_pilot_docs_added": set_a_mounted,
            "zero_exposure_clean_docs_mounted": zero_exposure_mounted,
            "fts_pages_indexed": int(fts_res.get("pages_indexed", 0)),
            "parse_errors_count": len(parse_errors),
        },
        "parse_errors": parse_errors,
        "fts_smoke_probe_hits": len(probe),
    }

    leak_findings = scan_text_for_leaks(json.dumps(manifest, ensure_ascii=False))
    if leak_findings:
        raise AssertionError(f"Leak detected in open_corpus_pool POOL_MANIFEST: {leak_findings}")

    atomic_write_json(POOL_DIR / "POOL_MANIFEST.json", manifest)
    return manifest


if __name__ == "__main__":
    summary = build_open_corpus_pool()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
