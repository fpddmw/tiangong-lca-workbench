---
name: lca-sci-search
description: Discover peer-reviewed scientific (SCI) literature for Life Cycle Inventory (LCI) reference flows and unit processes using multilingual synonym queries, authoritative primary-source hierarchy, canonical DOI deduplication, and Supporting Information (SI) cue detection via zero-key public scholarly metadata endpoints inside the controlled benchmark workspace.
---

# LCA SCI Literature Search (Controlled Public Scholarly Workflow)

Structured scientific literature discovery specifically designed to locate primary unit-process Life Cycle Inventory (LCI) tables, stoichiometric balances, and Supporting Information (SI) for a Reference Flow or Process commission—strictly separating peer-reviewed scientific articles from patents, standards, EIAs, EPDs, and database catalogues.

---

## 1. Scope, Source Channels & Authoritative Primary-Source Hierarchy

- **Peer-reviewed scientific literature channel**: Keep SCI journal searches distinct from patents ([google-patents-fetch](../google-patents-fetch/SKILL.md)), public reports/EIAs/EPDs/standards ([web-resource-acquire](../web-resource-acquire/SKILL.md)), and supplementary data repositories ([figshare-data-download](../figshare-data-download/SKILL.md)).
- **Authoritative LCI evidence hierarchy**:
  1. Primary facility-level physical material/energy balances, official national/industry standards (`GB/T`, `HJ`, `AQ`), and approved industrial EIAs matching the target geography, technology route, and reference period;
  2. Peer-reviewed unit-process LCI studies reporting transparent physical inputs/outputs, functional unit, boundary, and verifiable Supporting Information (SI);
  3. Engineering handbooks and stoichiometric reaction/energy balances for transparent P2 derivations;
  4. **Hard exclusion**: Papers reporting only single-indicator carbon footprints / LCIA totals without underlying physical inventories, or secondary copies of restricted commercial databases (ELCD/GaBi/Sphera), are comparators only—never admit them as unit-process datasets (see [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md)).
- **Never author numbers from search snippets or abstracts alone**: Always inspect the full-text PDF or SI table before entering any exchange quantity.

---

## 2. LCA Query Formulation Strategy

Start from the commissioned Reference Flow and Process context—product/service name, chemical/CAS aliases, purity/concentration (`wt%`), technology route, target geography (`CN` vs regional/`GLO`), reference period, and boundary—and design multi-angle queries:

1. **Bilingual industrial synonyms**: Combine English and Chinese technical terms (e.g., `"<product> life cycle inventory energy emissions China"` paired with `"<产品中文名> 生命周期清单 能耗 排放 物料平衡"`).
2. **Route & parameter anchors**: Include process-route keywords (`route`, `mass balance`, `unit process`, `LCI`, `gate-to-gate`, `material consumption`, `direct emissions`) alongside specific sector terminology.
3. **Journal & date scoping**: Prioritize core LCA and industrial-ecology journals (*Int. J. Life Cycle Assess.*, *J. Clean. Prod.*, *Environ. Sci. Technol.*, *Resour. Conserv. Recycl.*, *Sci. Total Environ.*, *ACS Sustain. Chem. Eng.*, *Acta Scientiae Circumstantiae* / 《环境科学学报》, 《中国环境科学》) and filter publication windows consistent with the commissioned reference period (avoiding anachronistic backward leakage when a specific historical cutoff applies).

---

## 3. Zero-Key Public Scholarly Discovery & Deduplication

Under the controlled research proxy (`network_mode="research_proxy"`), `HTTPS_PROXY` `CONNECT` tunnels are restricted to the active model API—do **not** issue raw `HTTPS_PROXY` `CONNECT` requests or upstream `POST` calls to public sites. All `https://` literature/web lookups and downloads **MUST** go through `.venv/bin/lci-ws evidence fetch --url "<URL>"` or `POST`/`GET` `$LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` (`GET`/`HEAD` upstream only; e.g., `POST $LCI_BENCH_RESEARCH_PROXY_URL/research/fetch` with `{"url": "<URL>", "method": "GET"}` or `GET $LCI_BENCH_RESEARCH_PROXY_URL/research/fetch?url=<URL_ENCODED>&method=GET` via `.venv/bin/python` or `.venv/bin/node`):

- **OpenAlex** (`GET https://api.openalex.org/works?search=...&per-page=25`): rich bilingual title/abstract coverage, journal/year filters, citation counts, `doi`, and `open_access.oa_url` / `best_oa_location.pdf_url`.
- **Crossref** (`GET https://api.crossref.org/works?query=...&rows=25`): authoritative DOI metadata, publisher links, and publication dates.
- **Semantic Scholar public Graph API** (`GET https://api.semanticscholar.org/graph/v1/paper/search?query=...&fields=title,year,venue,externalIds,openAccessPdf,abstract`): relevance-ranked scholarly matches with direct `openAccessPdf` flags.
- **Europe PMC / arXiv** (`GET` endpoints): open biomedical, environmental, and preprint full-text metadata.

Process and log search hits rigorously (keep working search notes outside `staging/`, e.g., `work/search-hits.json`):
- **Canonical DOI deduplication (`uniqueDois`)**: Normalize ASCII `A–Z` to lowercase after stripping `https://doi.org/` prefixes while preserving original metadata strings and URLs; merge queries that hit the same canonical DOI.
- **Supporting Information (SI) cue detection (`siCandidateDois`)**: Flag hits whose titles, abstracts, or links mention *Supporting Information*, *Supplementary Material*, *Supplementary Table/Data*, *Appendix*, *Figshare*, *Zenodo*, *Mendeley Data*, or *Dryad*—LCI input-output tables frequently live in SI files rather than the main text.
- **Audit trail (`handoff.json` `search_evidence`)**: Record every search source, exact query string, and concise outcome (hit counts, candidate DOIs, or confirmed zero hits) so any `"no_public_data"` conclusion is backed by verifiable exhaustive search evidence.

---

## 4. Handoff to Full-Text & Table Verification

1. Resolve and verify legal OA full-text PDFs for shortlisted DOIs via [academic-paper-download](../academic-paper-download/SKILL.md).
2. Retrieve flagged SI spreadsheets/PDFs via [figshare-data-download](../figshare-data-download/SKILL.md) or [web-resource-acquire](../web-resource-acquire/SKILL.md).
3. Extract exact page/table evidence via [document-granular-decompose](../document-granular-decompose/SKILL.md), and verify all registered digests with `.venv/bin/lci-ws evidence verify --json`.

See also [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

## TianGong Workflow & Scientific Skills

- [LCI Scientific Modeling Workflow & Data Admission](../lci-scientific-modeling/SKILL.md): P1–P3 evidence classification, admission boundaries, and dependency authoring order.
