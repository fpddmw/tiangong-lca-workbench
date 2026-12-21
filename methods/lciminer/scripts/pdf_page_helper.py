#!/usr/bin/env python3
"""Optional-dependency PDF page scanner and renderer for LCIMiner Stage 2."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

TABLE_KW_RE = re.compile(r"\b(?:table|tab\.?|appendix|annex|figure|fig\.?)\s*\d+|表\s*\d+|附表|清单", re.I)
BALANCE_KW_RE = re.compile(
    r"\b(?:inventory|lci|life\s+cycle|mass\s+balance|energy\s+balance|balance|emission|emissions|"
    r"input|inputs|output|outputs|electricity|energy|fuel|steam|water|waste|wastewater|"
    r"material|materials|transport|freight|discharge|pollutant|consumption|feedstock)\b"
    r"|物料|能耗|电力|排放|平衡|原料|废水|废弃物|运输|消耗",
    re.I,
)
UNIT_RE = re.compile(
    r"\b(?:kg|mg|g|t|ton|tonne|kwh|mwh|wh|mj|gj|tj|tkm|co2e?|ch4|n2o|nox|so2|nm3|m3|l|ml|ppm)\b",
    re.I,
)
NUM_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)?(?:\s*[eE][+-]?\d+)?(?![A-Za-z0-9])")


def _json_error(msg: str, code: int = 2) -> int:
    print(json.dumps({"status": "error", "error": msg}, ensure_ascii=False, indent=2), file=sys.stderr)
    return code


def _import_fitz() -> Any:
    try:
        import fitz  # type: ignore

        return fitz
    except Exception:
        return None


def _import_pypdf() -> Any:
    try:
        import pypdf  # type: ignore

        return pypdf
    except Exception:
        return None


def _extract_pages_text(pdf_path: Path) -> Tuple[str, List[str]]:
    fitz = _import_fitz()
    if fitz is not None:
        doc = fitz.open(str(pdf_path))
        try:
            return "fitz", [page.get_text("text") or "" for page in doc]
        finally:
            doc.close()
    pypdf = _import_pypdf()
    if pypdf is not None:
        reader = pypdf.PdfReader(str(pdf_path))
        return "pypdf", [(page.extract_text() or "") for page in reader.pages]
    raise RuntimeError(
        "No PDF text library installed (fitz/pypdf unavailable in current Python). "
        "Use host native PDF/multimodal reading directly."
    )


def _score_page(text: str, page_num: int) -> Dict[str, Any]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    table_hits = len(TABLE_KW_RE.findall(text))
    balance_hits = len(BALANCE_KW_RE.findall(text))
    unit_tokens = sorted({tok.lower() for tok in UNIT_RE.findall(text)})
    unit_hits = len(UNIT_RE.findall(text))
    numeric_rows = sum(1 for ln in lines if len(NUM_RE.findall(ln)) >= 2 or (NUM_RE.search(ln) and UNIT_RE.search(ln)))
    score = round(table_hits * 4.0 + balance_hits * 1.5 + min(unit_hits, 25) * 1.0 + min(numeric_rows, 40) * 1.2, 2)
    snippet = " ".join(lines)[:240]
    return {
        "page": page_num,
        "score": score,
        "hits": {
            "table_keywords": table_hits,
            "balance_keywords": balance_hits,
            "unit_hits": unit_hits,
            "unique_units": unit_tokens[:12],
            "numeric_rows": numeric_rows,
        },
        "char_count": len(text),
        "snippet": snippet,
    }


def _parse_pages(spec: str, page_count: Optional[int]) -> List[int]:
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("--pages must be a non-empty comma-separated list of 1-based page numbers")
    pages: List[int] = []
    seen: set[int] = set()
    for raw_tok in spec.split(","):
        tok = raw_tok.strip()
        if not tok:
            raise ValueError(f"Empty token in --pages: {spec!r}")
        if "-" in tok:
            parts = tok.split("-")
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                raise ValueError(f"Invalid page range token: {tok!r}")
            start, end = int(parts[0]), int(parts[1])
            if start < 1 or end < start:
                raise ValueError(f"Out-of-order or non-positive page range: {tok!r}")
            rng = list(range(start, end + 1))
        else:
            if not tok.isdigit():
                raise ValueError(f"Invalid page number token: {tok!r}")
            num = int(tok)
            if num < 1:
                raise ValueError(f"Page numbers must be >= 1 (got {num})")
            rng = [num]
        for num in rng:
            if page_count is not None and num > page_count:
                raise ValueError(f"Requested page {num} exceeds PDF page_count {page_count}")
            if num not in seen:
                seen.add(num)
                pages.append(num)
    if not pages:
        raise ValueError("No valid pages specified")
    return pages


def cmd_scan(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        return _json_error(f"PDF file not found: {pdf_path.name}")
    if args.top < 1:
        return _json_error("--top must be >= 1")
    try:
        backend, page_texts = _extract_pages_text(pdf_path)
    except RuntimeError as exc:
        return _json_error(str(exc), code=2)
    except Exception as exc:
        return _json_error(f"Failed to read PDF with backend: {exc}", code=2)

    scored = [_score_page(txt, i + 1) for i, txt in enumerate(page_texts)]
    ranked = sorted(scored, key=lambda row: (-row["score"], row["page"]))[: args.top]
    payload = {
        "status": "ok",
        "pdf_name": pdf_path.name,
        "backend": backend,
        "page_count": len(page_texts),
        "top": args.top,
        "pages": ranked,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        return _json_error(f"PDF file not found: {pdf_path.name}")
    if args.zoom <= 0:
        return _json_error("--zoom must be > 0")

    fitz = _import_fitz()
    pypdf = _import_pypdf()
    pdftoppm = shutil.which("pdftoppm")
    page_count: Optional[int] = None
    doc_fitz = None
    reader_pypdf = None
    try:
        if fitz is not None:
            doc_fitz = fitz.open(str(pdf_path))
            page_count = len(doc_fitz)
        elif pypdf is not None:
            reader_pypdf = pypdf.PdfReader(str(pdf_path))
            page_count = len(reader_pypdf.pages)

        try:
            pages = _parse_pages(args.pages, page_count)
        except ValueError as exc:
            return _json_error(str(exc), code=2)

        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        outputs: List[Dict[str, Any]] = []
        raster_available = False
        backend = "none"
        note = ""

        if doc_fitz is not None:
            raster_available = True
            backend = "fitz"
            mat = fitz.Matrix(args.zoom, args.zoom)
            for pnum in pages:
                pix = doc_fitz[pnum - 1].get_pixmap(matrix=mat)
                out_file = out_dir / f"page_{pnum}.png"
                pix.save(str(out_file))
                outputs.append({"page": pnum, "file": out_file.name, "kind": "png"})
        elif pdftoppm is not None:
            raster_available = True
            backend = "pdftoppm"
            dpi = max(72, int(round(72 * args.zoom)))
            for pnum in pages:
                prefix = out_dir / f"_tmp_page_{pnum}"
                proc = subprocess.run(
                    [pdftoppm, "-png", "-r", str(dpi), "-f", str(pnum), "-l", str(pnum), "-singlefile", str(pdf_path), str(prefix)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                tmp_png = Path(f"{prefix}.png")
                if proc.returncode != 0 or not tmp_png.is_file():
                    return _json_error(f"pdftoppm failed on page {pnum}: {(proc.stderr or proc.stdout).strip()}", code=2)
                out_file = out_dir / f"page_{pnum}.png"
                tmp_png.replace(out_file)
                outputs.append({"page": pnum, "file": out_file.name, "kind": "png"})
        else:
            raster_available = False
            backend = "pypdf_text" if reader_pypdf is not None else "fallback_none"
            note = "No rasterizer installed; use host native PDF/multimodal reading with page_<n>.txt."
            for pnum in pages:
                out_file = out_dir / f"page_{pnum}.txt"
                if reader_pypdf is not None:
                    text = reader_pypdf.pages[pnum - 1].extract_text() or ""
                    out_file.write_text(text, encoding="utf-8")
                    outputs.append({"page": pnum, "file": out_file.name, "kind": "txt", "char_count": len(text)})
                else:
                    outputs.append({"page": pnum, "file": None, "kind": "unavailable"})
    finally:
        if doc_fitz is not None:
            doc_fitz.close()

    manifest: Dict[str, Any] = {
        "status": "ok",
        "pdf_name": pdf_path.name,
        "backend": backend,
        "raster_available": raster_available,
        "page_count": page_count,
        "requested_pages": pages,
        "outputs": outputs,
    }
    if note:
        manifest["note"] = note
    (out_dir / "render_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan", help="Rank candidate LCI/table/balance pages in a PDF.")
    p_scan.add_argument("--pdf", required=True, help="Input PDF file.")
    p_scan.add_argument("--out", required=True, help="Output scan JSON path.")
    p_scan.add_argument("--top", type=int, default=10, help="Number of top-ranked pages to output.")
    p_scan.set_defaults(func=cmd_scan)

    p_ren = sub.add_parser("render", help="Render requested 1-based pages or fall back to page_<n>.txt.")
    p_ren.add_argument("--pdf", required=True, help="Input PDF file.")
    p_ren.add_argument("--pages", required=True, help="Comma-separated 1-based pages or ranges (e.g. 1,3-4).")
    p_ren.add_argument("--out-dir", required=True, help="Output directory for page files and render_manifest.json.")
    p_ren.add_argument("--zoom", type=float, default=2.0, help="Zoom factor for raster rendering (default 2.0).")
    p_ren.set_defaults(func=cmd_render)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
