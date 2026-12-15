---
name: academic-paper-download
description: Resolve and fetch structurally and identity-verified legal open-access (OA) academic paper PDFs using a DOI or exact title inside the controlled benchmark workspace, preserving license provenance and SHA-256 registration in evidence/registry.json. Uses public zero-key OA resolvers (Crossref, OpenAlex, Unpaywall, Semantic Scholar, arXiv, Europe PMC, Zenodo) without paid keys or browser handoffs.
---

# Academic Paper Download (Legal Open-Access Workspace Workflow)

Acquire structurally valid, identity-verified, legal open-access (OA) scholarly PDFs into the isolated workspace `evidence/` directory and register exact SHA-256 provenance in `evidence/registry.json`.

---

## 1. Deterministic Legal OA Resolution Order

Under the controlled research proxy (`network_mode="research_proxy"`), `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API—do **not** open raw `HTTPS_PROXY` `CONNECT` tunnels or send `POST` requests upstream to scholarly hosts. All `https://` metadata lookups and PDF downloads **MUST** go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET`/`HEAD` upstream only):

1. **Normalize identity to canonical DOI first**:
   - If given a publisher landing URL, extract or confirm its canonical DOI (lowercase ASCII normalized, e.g., `10.1016/...`) before searching OA mirrors.
   - If given a title without a DOI, disambiguate via **Crossref** (`https://api.crossref.org/works?query.title=...`) and **OpenAlex** (`https://api.openalex.org/works?search=...`), supplying first author and publication year whenever available. Require strong title agreement plus consistent author/year metadata before accepting a candidate DOI.
2. **Query legal OA PDF locations in order**:
   1. **OpenAlex / Unpaywall OA metadata** (`https://api.openalex.org/works/https://doi.org/<DOI>` -> `best_oa_location.pdf_url` and `oa_locations[]`; or public Unpaywall metadata where applicable);
   2. **Semantic Scholar public Graph API** (`https://api.semanticscholar.org/graph/v1/paper/DOI:<DOI>?fields=title,year,authors,openAccessPdf,externalIds`);
   3. **Preprint & public full-text repositories**: **arXiv** (`https://arxiv.org/pdf/<ID>.pdf`), **Europe PMC** (`https://europepmc.org/articles/PMC<ID>?pdf=render`), **PubMed Central**, and open repositories (**Zenodo**, **HAL**, institutional OA archives).
3. **Fetch & register into workspace `evidence/`**:
   ```sh
   .venv/bin/lci-ws evidence fetch \
     --url "<VERIFIED_OA_PDF_URL>" \
     --doc-id DOC-PAPER-001 \
     --title "<First Author> (<Year>) - <Short Title>" \
     --json
   ```
   Or save a PDF fetched via `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` into `evidence/files/<slug>.pdf` and register it with `--citation page`:
   ```sh
   .venv/bin/lci-ws evidence register \
     --file evidence/files/<slug>.pdf \
     --doc-id DOC-PAPER-001 \
     --title "<First Author> (<Year>) - <Short Title>" \
     --url "<VERIFIED_OA_PDF_URL>" \
     --citation page \
     --json
   ```

---

## 2. Mandatory Structural & Identity Verification Before Citing

Accept a downloaded PDF **only** after verifying all four checks locally (using `.venv/bin/tiangong-lci-tools evidence-pages` or `.venv/bin/python` with `pypdf`):

1. **PDF structural integrity**: Confirm non-zero file size, `%PDF-` magic header, final `%%EOF`, regular non-symlink file, `pypdf.PdfReader` parses cleanly with `>= 1` page, and SHA-256 matches `evidence/registry.json`. Reject HTML publisher splash pages, truncated downloads, or error payloads.
2. **Primary document identity match**:
   - Confirm the requested DOI appears in PDF document metadata or in a **primary first-page DOI position** (header/footer/title block). **Never** treat an arbitrary DOI appearing inside the bibliography/reference list as proof of identity!
   - If the PDF has no embedded primary DOI (e.g., accepted manuscript or preprint), require a strong title match on page 1 **and** matching author or publication year; treat any author/year contradiction as an identity mismatch and reject the artifact.
3. **Embedded text layer check**: Inspect extracted pages via `.venv/bin/tiangong-lci-tools evidence-pages <PDF> --first 1 --last 3` (or [document-granular-decompose](../document-granular-decompose/SKILL.md)). If a PDF is image-only (`[No text layer]`) and no local OCR tool is available, mark it unresolved (`technical_failure`)—never guess illegible numbers.
4. **Access & license provenance**: Record `access_basis` (`open_access`), declared license (e.g., `CC-BY-4.0` or `unknown`), and article version (`publishedVersion`, `acceptedVersion`, `submittedVersion`) in your `Source` citation/notes and `report.md`. Never infer unrestricted redistribution from access alone.

---

## 3. Hard Boundaries (Zero Paywall Bypass)

- If no legal OA copy exists across public resolvers or a publisher blocks access with a paywall, login wall, or CAPTCHA, **stop cleanly**—never attempt paywall bypass, credential harvesting, cookie access, or anti-bot circumvention.
- Record the DOI, metadata, and exact access outcome in `handoff.json` (`search_evidence`), check whether open Supplementary Information exists (via [figshare-data-download](../figshare-data-download/SKILL.md) or [web-resource-acquire](../web-resource-acquire/SKILL.md)), or pivot to alternative legal OA primary sources.
- Always run `.venv/bin/lci-ws evidence verify --json` before submission.

See also [lca-sci-search](../lca-sci-search/SKILL.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

## TianGong Workflow & Scientific Skills

- [LCI Scientific Modeling Workflow & Data Admission](../lci-scientific-modeling/SKILL.md): hard admission boundary (exclude single-indicator PCF-only papers from Process modeling) and exchange-level `(Source ver, page, derivation)` anchoring.
