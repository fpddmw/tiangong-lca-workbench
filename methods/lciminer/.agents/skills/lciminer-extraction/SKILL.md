---
name: lciminer-extraction
description: Execute the clean-room LCIMiner 5-stage multimodal LCI extraction, 3-axis audit regeneration loop, reflection-until-zero ("0") gate, and Tiangong compilation for the requested impact indicators.
---

# LCIMiner Extraction & Audit-Reflection Workflow

Clean-room adaptation of the published 5-stage LCIMiner workflow (`Wang-Yulong-XMU/LCIMiner@fa2166504c99d86d5af1738e6a0345ba5553eff3`, DOI `10.1021/acs.est.6c12624`). Zero upstream `.py` source files are copied.

## Inputs & Upstream Retrieval

- Read `task.md` and `inputs/` to fix `{enterprise}`, `{product}`, `{boundary}`, and `{functional_unit}`.
- Use the 5 default acquisition tools in `.agents/skills/` (`web-resource-acquire`, `academic-paper-download`, `figshare-data-download`, `google-patents-fetch`, `document-granular-decompose` when external upload is permitted) to gather enterprise reports, EIAs, EPDs, technical papers, and datasheets.
- Record provenance for every retrieved file (`source_doc`, URL/DOI, access date, and rights). Distinguish `access_restricted` from `not_disclosed`.

## Stage 1 — Document Triage (`paper_filter`)

- For every candidate document `<doc_id>`, apply `templates.paper_filter` from `prompts/audit_reflection_templates.json` using the parameterized task fields.
- Save verdict JSON (`{"is_lci_data_present": "yes"|"no", "reasoning": "..."}`) to `extraction/<doc_id>/filter.json`.
- Only advance documents classified as `"yes"` (keep rejected rationales for audit).

## Stage 2 — Page Scan, Render Fallback & Multimodal Extraction (`table_extraction`)

- Scan candidate PDFs first to prioritize high-density LCI/table/balance pages and cut irrelevant noise:
  ```sh
  python3 scripts/pdf_page_helper.py scan --pdf <file.pdf> --out extraction/<doc_id>/scan.json --top 10
  python3 scripts/pdf_page_helper.py render --pdf <file.pdf> --pages <p1,p2> --out-dir extraction/<doc_id>/pages
  ```
- If `scan` reports exit code 2 (no `fitz`/`pypdf` in current Python), inspect the PDF directly with host native PDF/multimodal reading. Note that `render` exits `0` with `raster_available: false` and writes `page_<n>.txt` when no rasterizer (`fitz`/`pdftoppm`) is installed; pair those texts with host native PDF/visual inspection.
- Apply `templates.table_extraction` to extract every quantitative table, diagram label, basis note, and footnote together with same-page text context.

## Stage 3 — Three-Axis Audit Regeneration Loop

- For each extracted table round `k` (`k = 1, 2, ...`), independently run all three audit templates from `prompts/audit_reflection_templates.json`:
  1. `audit_numeric`: units, orders of magnitude, totals/percentages, dry/wet basis, rounding, and sign consistency.
  2. `audit_logic`: causal boundary fit, system scope, co-product/waste allocation clarity, temporal/geographic match, and double counting.
  3. `audit_struct`: schema completeness, mandatory fields (item, amount, unit, direction, `source_doc`/`source_page`/`source_table`), and separation of numeric values from qualitative notes.
- Use separate reviewers on the same page and table revision when the host supports them. Distinguish text-only and self-review fallbacks. With no suitable table, report the uncovered target. Do not claim the audit ran.
- Save combined round output to `extraction/<doc_id>/audit_round_<k>.json`.
- If ANY axis returns `passed: false`, pass the concrete issues back as `AUDITORS FEEDBACK` into `table_extraction` and re-audit until all 3 axes pass.

## Stage 4 — Stage-Specific LCI Reconstruction & Reflection-Until-Zero (`"0"`)

- Apply `templates.lci_generation` combining audited tables, same-page context, and prior reflection feedback to reconstruct a stage-specific LCI normalized to `{functional_unit}`. Save `extraction/<doc_id>/lci_round_<k>.json`.
- Run `templates.lci_reflection` (maximum **3 attempts**) and save the exact output to `extraction/<doc_id>/reflection_round_<k>.txt`.
- **Pass gate**: strictly requires exact single-character `"0"` (zero unresolved numeric, logic, boundary, unit, or provenance defects). Any other response triggers regeneration with the critique fed back.
- Never force `"0"` when defects or undisclosed flows remain; preserve unresolved items transparently.

## Stage 5 — Metadata Harmonization (`post_process_metadata`)

- Run `templates.post_process_metadata` to harmonize `geography`, `reference_year`, `boundary`, `functional_unit`, `technology_description`, `allocation_note`, and `data_quality_and_gaps`.

## Downstream Neutral Bridge (Tiangong)

- Follow `common-capabilities.md` to link audited LCI flows to public Tiangong background processes (checking the full unit chain `flow → flowProperty → unitGroup` and `process get-result --kind lci` with `nonzeroCount > 0`).
- Write `extraction/<product>/lci_linked.json` preserving `audit_status` (`numeric_passed`, `logic_passed`, `struct_passed`, `reflection_attempts`, `reflection_result`), `items` (with `source_doc`, `source_page`, `source_table`), `direct_emissions`, and `unlinked_items`.
- In `lci_linked.json`, set `methods` to the requested list of `id` and `version` pairs. For an offline calculation pass `--local-datasets-dir <dir>`. Verify the items in `lcia_25.json` even for a single indicator. Compile with the following command.
  ```sh
  python3 scripts/lci_to_tidas.py compile \
    --lci extraction/<product>/lci_linked.json \
    --out-dir cases/<product> \
    --calculate
  ```
- Only pass `--allow-unresolved` when reporting a genuinely non-converged extraction; the compiler honestly prefixes `[UNRESOLVED AUDIT]` into `model.json` and `assembly_process.json` and records `audit_gate_status: "unresolved"`.

## Deliverables & Honesty Rules

- Preserve `extraction/<doc_id>/{filter.json,scan.json,audit_round_<k>.json,lci_round_<k>.json,reflection_round_<k>.txt}`, `cases/<product>/lci_extraction_audit.csv`, `compile_summary.json`, and the flat calculation triplet `{prepared.json,result.json,lcia_25.json}`.
- Do not fabricate missing numbers, background factors, or `"0"` verdicts. Do not write personal home paths, secrets, credentials, or external symlinks into any artifact.
