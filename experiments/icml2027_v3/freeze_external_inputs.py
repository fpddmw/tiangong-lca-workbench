"""Freeze publisher PDFs and foreground tables. Existing content must match its pin."""

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from expansion_audit import ROOT, read
from native_bench.offline_lca_cli import atomically


PAPERS = {
    "e1_process_steam": ("10.1007/s44498-026-00180-3", (1, 2)),
    "e2_straw_film": ("10.1007/s43939-026-00891-1", (2, 3)),
    "e3_scrap_steel": ("10.1007/s11367-026-02727-9", (1, 3)),
}


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "SCM-benchmark-snapshot/1.0"}), timeout=60) as response:
        return response.read()


def freeze(name, doi, tables, table_cache=None):
    folder = ROOT / "capsules" / name / "frozen_inputs"
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "input_snapshot_manifest.json"
    original = read(manifest)["files"] if manifest.exists() else []
    for record in original:
        path = folder / record["path"]
        if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError(f"Frozen source changed: {path}")

    def retained(filename, url, validate, cached=None):
        path = folder / filename
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        data = path.read_bytes() if path.exists() else cached.read_bytes() if cached else fetch(url)
        if not validate(data):
            raise ValueError(f"Invalid publisher artifact: {url}")
        if not path.exists():
            with NamedTemporaryFile(dir=folder, delete=False) as handle:
                handle.write(data)
            Path(handle.name).replace(path)
        return data

    meta = json.loads(
        retained(
            "crossref.json",
            "https://api.crossref.org/works/" + doi,
            lambda b: json.loads(b)["message"]["DOI"] == doi,
        )
    )["message"]
    published = date(*meta["published-online"]["date-parts"][0])
    licenses = [r["URL"] for r in meta.get("license", []) if r["content-version"] == "vor"]
    license_url = next(
        (u for u in licenses if u.rstrip("/") == "https://creativecommons.org/licenses/by/4.0"), None
    )
    if not license_url or published < date(2026, 7, 1):
        raise ValueError(f"Ineligible version of record: {doi}")
    pdf = next(link["URL"] for link in meta["link"] if link["content-type"] == "application/pdf")
    retained("article.pdf", pdf, lambda b: b.startswith(b"%PDF-") and b"%%EOF" in b[-2048:])
    license_record = {
        "title": meta["title"][0],
        "authors": meta["author"],
        "doi": doi,
        "published_online": meta["published-online"]["date-parts"][0],
        "license": license_url,
        "pdf_url": pdf,
    }
    license_file = folder / "license.json"
    if license_file.exists() and read(license_file) != license_record:
        raise ValueError(f"License or attribution record changed: {doi}")
    atomically(license_file, license_record)
    for n in tables:
        file = f"table-{n}.html"
        cached = table_cache / name / file if table_cache else None
        retained(
            file,
            f"https://link.springer.com/article/{doi}/tables/{n}",
            lambda b: f"<title>Table {n} |".encode() in b and doi.encode() in b and b"<table" in b,
            cached,
        )
    files = []
    for path in sorted(folder.iterdir()):
        if path == manifest:
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected snapshot entry: {path}")
        data = path.read_bytes()
        files.append({"path": path.name, "bytes": len(data), "sha256": sha256(data).hexdigest()})
    result = {"root": "frozen_inputs", "files": files}
    atomically(manifest, result)
    atomically(folder.parent / manifest.name, result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--table-cache", type=Path)
    args = parser.parse_args()
    for name, (doi, tables) in PAPERS.items():
        freeze(name, doi, tables, args.table_cache)
