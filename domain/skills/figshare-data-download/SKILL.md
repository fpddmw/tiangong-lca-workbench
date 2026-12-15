---
name: figshare-data-download
description: Retrieve and integrity-verify public Figshare datasets and journal Supporting Information files (XLSX, CSV, PDF, ZIP, DOCX) from a Figshare DOI, item URL, or ndownloader URL using Figshare's public REST API v2 and workspace evidence registration without API keys or host browser handoffs.
---

# Figshare Data Download (Public API v2 Workspace Workflow)

Retrieve public Figshare datasets and journal Supporting Information (SI) tables into the isolated workspace `evidence/` directory using Figshare's public zero-key REST API v2 and `.venv/bin/lci-ws evidence`, with MD5/SHA-256 and container verification.

---

## 1. Workflow

1. **Normalize the Figshare identifier**:
   - Accept a Figshare DOI (`10.6084/m9.figshare.<ARTICLE_ID>` or versioned `.v<N>`), item URL (`https://figshare.com/articles/.../<ARTICLE_ID>`), or direct `ndownloader` file URL.
   - Extract the numeric `<ARTICLE_ID>` (and explicit `<VERSION>` if specified—never silently switch versions without recording the exact version retrieved).

2. **Query public metadata via GET-only Figshare REST API v2 endpoints (zero API key)**:
   - Under the controlled research proxy (`network_mode="research_proxy"`), `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API and upstream HTTP methods are strictly `GET`/`HEAD` only (never `POST` upstream or raw `HTTPS_PROXY` `CONNECT`). Route all `https://` Figshare API lookups and downloads through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`method: "GET"` or `"HEAD"` upstream):
     - Latest/specific article metadata: `GET https://api.figshare.com/v2/articles/<ARTICLE_ID>` (or `GET https://api.figshare.com/v2/articles/<ARTICLE_ID>/versions/<VERSION>`).
     - Keyword search for public LCI datasets (GET-only): `GET https://api.figshare.com/v2/articles?search_for=<QUERY>` (URL-encode `<QUERY>`, optionally appending `&page_size=10`).
   - Inspect the returned JSON manifest: `title`, `doi`, `published_date`, `license`, and `files[]` (`id`, `name`, `size`, `computed_md5`, `download_url`).

3. **Download & register target file(s) into workspace `evidence/`**:
   - Fetch the exact `download_url` via `.venv/bin/lci-ws evidence fetch` (or save bytes decoded from `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` into `evidence/files/<filename>` and run `.venv/bin/lci-ws evidence register`):
     ```sh
     .venv/bin/lci-ws evidence fetch \
       --url "<FILE_DOWNLOAD_URL>" \
       --doc-id DOC-SI-001 \
       --title "<Article Title> — <Filename>" \
       --json
     ```
   - When registering manually, pass `--citation locator` for spreadsheets/CSVs/archives (`.xlsx`, `.csv`, `.tsv`, `.docx`, `.zip`) and `--citation page` for PDFs:
     ```sh
     .venv/bin/lci-ws evidence register \
       --file evidence/files/<filename> \
       --doc-id DOC-SI-001 \
       --title "<Article Title> — <Filename>" \
       --url "<FILE_DOWNLOAD_URL>" \
       --citation locator \
       --json
     ```

4. **Verify integrity & file format before extracting**:
   - Confirm non-zero byte size matching `files[].size` from the API manifest.
   - Verify local MD5 matches `files[].computed_md5` when supplied by the API, and confirm SHA-256 via `.venv/bin/lci-ws evidence verify --json`.
   - Validate expected container/magic bytes (`.xlsx`/`.docx`/`.zip` start with `PK\x03\x04`; `.pdf` starts with `%PDF-`; `.csv`/`.tsv` is valid delimited text)—reject HTML challenge or error pages masquerading as data files.

---

## 2. Anti-Bot / Access Barrier Policy (Zero Bypass)

- If a Figshare endpoint returns an HTTP 403, 429, or anti-bot verification challenge, **stop immediately**—never attempt browser stealth, cookie theft, CAPTCHA solving, or host Downloads-directory transfers.
- Check whether the same Supporting Information is hosted on an alternative open mirror (e.g., publisher OA SI link, Zenodo, Dryad, OSF, or GitHub release) via [web-resource-acquire](../web-resource-acquire/SKILL.md).
- Otherwise record the exact DOI/URL and HTTP error in `handoff.json` (`search_evidence` / `friction` / `technical_failure`).

---

## 3. Downstream Parsing & Provenance

- Decompose downloaded `.xlsx`, `.csv`, `.docx`, or `.pdf` SI files locally via [document-granular-decompose](../document-granular-decompose/SKILL.md) to extract exact sheet/row/column or `[Page N]` anchors.
- Record the Figshare DOI, article version, license, filename, and workspace `source_relpath` / `source_sha256` in the `Source` dataset and `submission_manifest.json`.

See also [academic-paper-download](../academic-paper-download/SKILL.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

## TianGong Workflow & Scientific Skills

- [LCI Scientific Modeling Workflow & Data Admission](../lci-scientific-modeling/SKILL.md): conservation checks and exchange-level `(Source ver, locator, unit, derivation)` traceability.
