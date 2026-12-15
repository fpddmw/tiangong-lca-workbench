---
name: google-patents-fetch
description: Search public Google Patents, inspect numbered claims and full specification/example text, and download structurally verified patent PDFs inside the controlled benchmark workspace using zero API keys and workspace evidence registration.
---

# Google Patents Fetch (Public Zero-Key Workspace Workflow)

Inspect public patent records, technical embodiments/mass-balance examples, numbered claims, and verified patent PDFs from public Google Patents pages inside the isolated research workspace—with **zero** paid API keys and full SHA-256 registration in `evidence/registry.json`.

---

## 1. Three Public Patent Operations

Under the controlled research proxy (`network_mode="research_proxy"`), `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API—do **not** issue raw `HTTPS_PROXY` `CONNECT` tunnels or upstream `POST` requests to patent hosts. All `https://` patent lookups, specification pages, and PDF downloads **MUST** go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET`/`HEAD` upstream only):

### Operation 1: Patent Discovery (`search`)
- Formulate targeted technical queries combining chemical/material names, reaction/process steps, operating parameters (temperature, pressure, catalyst, purification route), target jurisdiction (`CN`, `US`, `EP`, `WO`), granted vs published status, and publication date windows.
- Record every query and candidate publication number (`CN...B`, `US...B2`, `WO...A1`) in working notes (outside `staging/`) and `handoff.json` `search_evidence`.
- Bounded search hits are candidate technical evidence only—never treat a bounded query as exhaustive freedom-to-operate clearance.

### Operation 2: Specification & Claims Inspection (`fetch-details`)
- Fetch the public Google Patents HTML/microdata page directly by publication ID and language (`en` or `zh`):
  ```sh
  .venv/bin/lci-ws evidence fetch \
    --url "https://patents.google.com/patent/CN112574829B/en" \
    --doc-id DOC-PAT-001 \
    --title "Patent CN112574829B (Google Patents Specification)" \
    --json
  ```
  (Or save the fetched HTML under `evidence/files/` and register via `.venv/bin/lci-ws evidence register --citation locator --json`.)
- Parse locally (see [document-granular-decompose](../document-granular-decompose/SKILL.md)) to extract normalized metadata (`DC.title`, `DC.date`, assignee, inventor, `CPC`/`IPC` classifications, family links), numbered claims, detailed description / working examples (feedstock ratios, conversion yields, temperature/pressure, solvent recovery), and the public `patentimages.storage.googleapis.com/...pdf` download link.

### Operation 3: Verified Patent PDF Download (`download-pdf`)
- Fetch the public patent PDF URL identified from the specification page:
  ```sh
  .venv/bin/lci-ws evidence fetch \
    --url "<PATENTIMAGES_PDF_URL>" \
    --doc-id DOC-PAT-001-PDF \
    --title "Patent CN112574829B (Official PDF)" \
    --json
  ```
- Verify structural integrity before citing: non-zero byte size, `%PDF-` header, `%%EOF` trailer, `pypdf` parseable (`>= 1` page), publication number confirmed on page 1, and SHA-256 verified via `.venv/bin/lci-ws evidence verify --json`.
- **Scanned legacy PDFs**: Older patent PDFs often pass structural checks without an embedded text layer. Check via `.venv/bin/tiangong-lci-tools evidence-pages`; when text is absent, prefer the HTML specification text from Operation 2 or route through local OCR if available (never fabricate unreadable figures).

---

## 2. LCI Scientific Modeling Guardrails for Patent Evidence

- **Laboratory embodiment ≠ commercial plant average**: Patent examples frequently report bench/pilot-scale batch recipes and omit plant-wide utilities (steam, cooling water, compressed air, HVAC, wastewater treatment, fugitive emissions). Disclose patent-example basis, scale-up limitations, and secondary utility omissions/P2 estimates explicitly in `technologyDescriptionAndIncludedProcesses`, `dataCutOffAndCompletenessPrinciples`, and `useAdviceForDataSet` (see [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md)).
- **Verify physical conservation**: Check reagent stoichiometry, purity/concentration (`wt%`), solvent recycle loops, and waste streams independently—never copy an unclosed example table blindly.
- **Rate limits & traffic challenges (zero bypass)**: If Google Patents returns an HTTP 429 or traffic verification challenge, stop requests immediately (never attempt CAPTCHA bypass), log the event in `handoff.json` (`friction` / `technical_failure`), and use already-saved evidence or alternative public sources.

See also [web-resource-acquire](../web-resource-acquire/SKILL.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

## TianGong Workflow & Scientific Skills

- [LCI Scientific Modeling Workflow & Data Admission](../lci-scientific-modeling/SKILL.md): `TG-DATA-DEFAULTS` v3 P1–P3 classification for design/patent scenarios and exchange-level provenance anchoring.
