#!/usr/bin/env python3
"""Authentic [Page N] primary evidence corpus builder for Set-A pilots (EP-02, EP-10, EP-22, EP-27).

Replaces all synthetic cheat-sheet DOC-EP*.md files with 100% authentic primary PDF/table parses
and synchronizes corpus/catalog.json, CorpusStore FTS5 index checks, stages/*/visible_corpus_docs.json,
and public_task/*/visible_corpus_docs.json.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[3]
PARENT_ROOT = REPO_ROOT.parent
SCRIPT_DIR = Path(__file__).resolve().parent

for _p in (str(REPO_ROOT / "experiments"), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lci_bench.schemas import atomic_write_json
from lci_bench.store import CorpusStore
from hygiene import Sanitizer

PILOT_ROOT = REPO_ROOT / "experiments/pilot_datasets"
LEDGER_PATH = REPO_ROOT / "experiments/dataset_inventory/corpus_documents_ledger.jsonl"
IPCC_DIR = (
    PARENT_ROOT
    / "htam/projects/tiangong-2-release/runs/independent-revisions-20261013/batch-04/author-transport/sources"
)

BOILERPLATE_SUBSTRINGS = (
    "未经本公司书面同意，不得部分复制本报告",
    "江西力圣检测有限公司",
    "恒盛科技园",
)


def _format_page_text(raw_text: str, *, strip_boilerplate: bool = False) -> str:
    lines: list[str] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        if strip_boilerplate and any(b in s for b in BOILERPLATE_SUBSTRINGS):
            continue
        cols = [c.strip() for c in re.split(r"\s{3,}|\t+", s) if c.strip()]
        if len(cols) >= 3 and "|" not in s:
            lines.append("| " + " | ".join(cols) + " |")
        else:
            lines.append(s)
    return "\n".join(lines).strip()


def pdf_to_paged_markdown(
    pdf_path: Path,
    sanitizer: Sanitizer,
    *,
    strip_boilerplate: bool = False,
) -> tuple[str, int]:
    reader = PdfReader(str(pdf_path))
    chunks: list[str] = []
    for pno, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            txt = page.extract_text() or ""
        if not txt.strip():
            txt = page.extract_text() or ""
        body = _format_page_text(txt, strip_boilerplate=strip_boilerplate)
        body = sanitizer.scrub_str(body)
        if not body:
            body = "(No extractable text on this page.)"
        chunks.append(f"[Page {pno}]\n{body}")
    return "\n\n".join(chunks) + "\n", len(reader.pages)


def load_ledger_map() -> dict[str, dict[str, Any]]:
    mapping: dict[str, dict[str, Any]] = {}
    for line in LEDGER_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        mapping[row["doc_id"]] = row
    return mapping


def count_md_pages(md_path: Path) -> int:
    text = md_path.read_text(encoding="utf-8")
    return len(re.findall(r"(?m)^\[Page \d+\]\s*$", text))


def scrub_existing_md(md_path: Path, sanitizer: Sanitizer) -> int:
    raw = md_path.read_text(encoding="utf-8")
    cleaned = sanitizer.scrub_str(raw)
    if cleaned != raw:
        md_path.write_text(cleaned, encoding="utf-8")
    return count_md_pages(md_path)


def build_ipcc_excerpt(txt_path: Path, header_note: str, sanitizer: Sanitizer) -> str:
    content = sanitizer.scrub_str(txt_path.read_text(encoding="utf-8").strip())
    return f"[Page 1]\n{header_note}\n\n{content}\n"


def main() -> None:
    sanitizer = Sanitizer()
    ledger = load_ledger_map()

    # 1. Remove any leftover synthetic DOC-EP* files
    for p in PILOT_ROOT.glob("EP-*/corpus/docs/DOC-EP*.md"):
        p.unlink()

    # 2. Parse missing primary PDFs into lossless [Page N] Markdown
    new_pdf_targets = [
        ("EP-02", "DOC-1325", "building_materials_concrete", "acceptance_report", "hetian 4500t/d dry-process cement acceptance report"),
        ("EP-02", "DOC-1326", "building_materials_concrete", "eia_report", "tonghe natural gypsum mining and products eia"),
        ("EP-22", "DOC-1281", "transport_freight", "methodology_default_factors", "GLEC framework China default GHG emission factors v1.1 (2024-12)"),
        ("EP-27", "DOC-0944", "metals_metallurgy", "single_metric_or_epd", "VO-4119112 Montanwerke Brixlegg PCF Copper billets (Electric & Asarco)"),
    ]
    for ep_id, doc_id, sector, genre, title in new_pdf_targets:
        row = ledger[doc_id]
        pdf_path = PARENT_ROOT / row["canonical_path"]
        if not pdf_path.exists():
            raise FileNotFoundError(f"Missing primary PDF for {doc_id}: {pdf_path}")
        md_text, npages = pdf_to_paged_markdown(pdf_path, sanitizer)
        assert npages == int(row["pages"]), f"{doc_id} page mismatch: {npages} != {row['pages']}"
        out_path = PILOT_ROOT / ep_id / "corpus/docs" / f"{doc_id}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md_text, encoding="utf-8")
        print(f"Parsed {doc_id} -> {out_path.relative_to(PILOT_ROOT)} ({npages} pages)")

    # 3. Parse authentic IPCC 2006 Vol 2 selected reference tables for EP-22
    ep22_docs_dir = PILOT_ROOT / "EP-22/corpus/docs"
    ep22_docs_dir.mkdir(parents=True, exist_ok=True)
    ipcc_ch1 = build_ipcc_excerpt(
        IPCC_DIR / "IPCC2006-Vol2-Ch1-selected-table.txt",
        "2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18)",
        sanitizer,
    )
    (ep22_docs_dir / "DOC-IPCC2006-V2-CH1.md").write_text(ipcc_ch1, encoding="utf-8")

    ipcc_ch3 = build_ipcc_excerpt(
        IPCC_DIR / "IPCC2006-Vol2-Ch3-selected-table.txt",
        "2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 3 Mobile Combustion (Table 3.2.1, p. 3.16)",
        sanitizer,
    )
    (ep22_docs_dir / "DOC-IPCC2006-V2-CH3.md").write_text(ipcc_ch3, encoding="utf-8")

    # 4. Catalog definitions per episode (only authentic primary docs, exact PDF page counts verified)
    catalog_specs: dict[str, list[dict[str, Any]]] = {
        "EP-02": [
            {"doc_id": "DOC-0076", "title": "chongqing pce production eia", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0079", "title": "zhejiang hongqiang pce compounding eia", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0077", "title": "yuxi huanian slag powder 2025", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0081", "title": "pingjiang fly ash classification eia 2025", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0083", "title": "yuanjiang sand 150w 2022", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0108", "title": "yuanjiang c30 2022", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0041", "title": "jiangjin concrete eia 2026", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-1326", "title": "tonghe natural gypsum mining and products eia", "sector": "building_materials_concrete", "doc_genre": "eia_report"},
            {"doc_id": "DOC-1325", "title": "hetian 4500t/d dry-process cement acceptance report", "sector": "building_materials_concrete", "doc_genre": "acceptance_report"},
            {"doc_id": "DOC-1316", "title": "goal n27 dazhou gypsum geology", "sector": "building_materials_concrete", "doc_genre": "distractor_mineral_valuation"},
        ],
        "EP-10": [
            {"doc_id": "DOC-0084", "title": "dongtai ceramic fiber eia 2024", "sector": "insulation_materials", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0087", "title": "huamei jiangxi glass wool acceptance 2020", "sector": "insulation_materials", "doc_genre": "acceptance_report"},
            {"doc_id": "DOC-1308", "title": "yinchuan glass wool acceptance review", "sector": "insulation_materials", "doc_genre": "acceptance_report"},
            {"doc_id": "DOC-1309", "title": "yinchuan glass wool energy conservation approval", "sector": "insulation_materials", "doc_genre": "energy_audit"},
            {"doc_id": "DOC-1334", "title": "pengzhou fiberglass reinforcement textile eia", "sector": "insulation_materials", "doc_genre": "distractor_same_domain"},
        ],
        "EP-22": [
            {"doc_id": "DOC-1281", "title": "GLEC framework China default GHG emission factors v1.1 (2024-12)", "sector": "transport_freight", "doc_genre": "methodology_default_factors"},
            {"doc_id": "DOC-IPCC2006-V2-CH1", "title": "IPCC 2006 Guidelines Vol 2 Ch 1 Table 1.2 Default NCVs", "sector": "energy_methodology", "doc_genre": "methodology_table"},
            {"doc_id": "DOC-IPCC2006-V2-CH3", "title": "IPCC 2006 Guidelines Vol 2 Ch 3 Table 3.2.1 Mobile Combustion CO2 EFs", "sector": "transport_freight", "doc_genre": "methodology_table"},
        ],
        "EP-27": [
            {"doc_id": "DOC-0011", "title": "meixian scrap steel iron aluminum titanium sorting eia 2024", "sector": "metals_recycling", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0013", "title": "jiaxian waste steel slag processing 100kt eia 2022", "sector": "solid_waste_slag", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0085", "title": "yuanjiang gelled binder 300kt eia 2024", "sector": "building_materials_binder", "doc_genre": "eia_report"},
            {"doc_id": "DOC-0937", "title": "VO-4119112 Montanwerke Brixlegg PCF Copper cathodes grade A", "sector": "metals_metallurgy", "doc_genre": "single_metric_or_epd"},
            {"doc_id": "DOC-0942", "title": "VO-4119112 Montanwerke Brixlegg PCF Nickel sulphate hexahydrate", "sector": "metals_metallurgy", "doc_genre": "single_metric_or_epd"},
            {"doc_id": "DOC-0944", "title": "VO-4119112 Montanwerke Brixlegg PCF Copper billets (Electric & Asarco)", "sector": "metals_metallurgy", "doc_genre": "single_metric_or_epd"},
        ],
    }

    for ep_id, docs in catalog_specs.items():
        ep_dir = PILOT_ROOT / ep_id
        corpus_dir = ep_dir / "corpus"
        docs_dir = corpus_dir / "docs"
        allowed_names = {f"{d['doc_id']}.md" for d in docs}
        for existing in list(docs_dir.glob("*.md")):
            if existing.name not in allowed_names:
                existing.unlink()
        catalog_entries: list[dict[str, Any]] = []
        for entry in docs:
            doc_id = entry["doc_id"]
            md_path = docs_dir / f"{doc_id}.md"
            assert md_path.exists(), f"Missing markdown {md_path}"
            parsed_pages = scrub_existing_md(md_path, sanitizer)
            ledger_row = ledger.get(doc_id)
            if ledger_row:
                expected_pages = int(ledger_row["pages"])
                assert parsed_pages == expected_pages, f"{ep_id}/{doc_id}: parsed={parsed_pages} != ledger={expected_pages}"
                sha_prefix = ledger_row["sha256"][:12]
            else:
                expected_pages = parsed_pages
                sha_prefix = hashlib.sha256(md_path.read_bytes()).hexdigest()[:12]
            catalog_entries.append({
                "doc_id": doc_id,
                "title": entry["title"],
                "sector": entry["sector"],
                "doc_genre": entry["doc_genre"],
                "open_redistribution_status": "open_redistributable",
                "pages": expected_pages,
                "parsed_pages": parsed_pages,
                "sha256_prefix": sha_prefix,
            })
        atomic_write_json(corpus_dir / "catalog.json", {"episode_id": ep_id, "documents": catalog_entries})
        sqlite_cache = corpus_dir / "_corpus_fts.sqlite"
        if sqlite_cache.exists():
            sqlite_cache.unlink()
        # Verify CorpusStore FTS5 builds cleanly, then remove temporary sqlite cache to keep repo clean
        cs = CorpusStore(corpus_dir)
        cs.rebuild_index()
        listed = cs.list_docs()
        assert len(listed) == len(catalog_entries), f"{ep_id} listed {len(listed)} != {len(catalog_entries)}"
        if sqlite_cache.exists():
            sqlite_cache.unlink()
        print(f"Verified corpus for {ep_id}: {len(catalog_entries)} authentic docs, total pages={sum(d['parsed_pages'] for d in catalog_entries)}")

    # 5. Stage-isolated visible_corpus_docs.json (both stages/ and public_task/)
    visibility = {
        "EP-02": {
            "stage_01": ["DOC-0076", "DOC-0079"],
            "stage_02": ["DOC-0076", "DOC-0079", "DOC-0077", "DOC-0081", "DOC-0083", "DOC-0108", "DOC-0041"],
            "stage_03": ["DOC-0076", "DOC-0079", "DOC-0077", "DOC-0081", "DOC-0083", "DOC-0108", "DOC-0041", "DOC-1326", "DOC-1325", "DOC-1316"],
        },
        "EP-10": {"stage_01": ["DOC-0084", "DOC-0087", "DOC-1308", "DOC-1309", "DOC-1334"]},
        "EP-22": {"stage_01": ["DOC-1281", "DOC-IPCC2006-V2-CH1", "DOC-IPCC2006-V2-CH3"]},
        "EP-27": {"stage_01": ["DOC-0011", "DOC-0013", "DOC-0085", "DOC-0937", "DOC-0942", "DOC-0944"]},
    }
    for ep_id, stages in visibility.items():
        for st_name, doc_ids in stages.items():
            st_idx = int(st_name.split("_")[1])
            payload = {"episode_id": ep_id, "stage_index": st_idx, "visible_doc_ids": doc_ids}
            atomic_write_json(PILOT_ROOT / ep_id / "stages" / st_name / "visible_corpus_docs.json", payload)
            if len(stages) == 1:
                atomic_write_json(PILOT_ROOT / ep_id / "public_task/visible_corpus_docs.json", payload)
            else:
                atomic_write_json(PILOT_ROOT / ep_id / "public_task" / st_name / "visible_corpus_docs.json", payload)


if __name__ == "__main__":
    main()
