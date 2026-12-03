# Locked Author Contract: Waste Treatment / Utility Process (`{demand_id}`)

You are authoring **exactly ONE** bounded waste-treatment or utility demand card inside its isolated run directory `{run_dir}` (never write outside `{run_dir}` and never edit Git-tracked files or global rules).

{mode_guard}

## Card Assignment
- **Demand ID**: `{demand_id}`
- **Title**: `{title}`
- **Target Flow (`target_ref`)**: `{target_ref}`
- **Work Bundle / Wave**: `{work_bundle}` / `{build_wave}`
- **Scope Summary**: `{scope_summary}`
- **Acceptance Criteria**: `{acceptance_criteria}`
- **Overlay Path**: `{overlay_path}`
- **Avoid Flows Hint**: `{avoid_flows_hint}`

## Mandatory Waste-Treatment & Hygiene Rules
1. **Strict Waste Methodology (`docs/data/waste-treatment-methodology.md`)**:
   - Enforce hazardous-waste hard isolation (never mix hazardous waste streams into municipal/general industrial disposal providers).
   - Align strictly with the five governed disposal families and explicit cut-off/byproduct boundaries.
   - Verify `Waste flow` QRef direction (`Input` for waste treatment services, matching target flow unit and `meanAmount == resultingAmount`).
   - Check every elementary water/gas emission unit against reference flow properties (e.g., `Water` in `m3` vs `kg`).
2. **Evidence & Hard Context-Budget Rules (MANDATORY)**:
   - Run at most **3 search rounds** and download at most **3–4 files** (`<= 20 MB` per file) into `{run_dir}/sources/`. Never bulk-download dozens of large PDFs.
   - **NEVER `read_file` or print raw multi-hundred-line `.pdf`/`.txt`/`.html` files or multi-MB `reference-documents.json` dumps directly into conversation context** (exceeding 1M input tokens crashes the run!). Extract ONLY targeted `<= 80`-line matched tables via `grep`/`python` regex and immediately distill key numbers + citations into concise (`<= 250` lines) `{run_dir}/evidence-notes.md` + `{run_dir}/calc_balance.py`.
   - Never fabricate missing inventories or proxy foreign grids/treatment as `CN`. If authoritative CN data is missing within ~20–25 tool calls, stop immediately with `status: "blocked_evidence"`.
3. **TIDAS Hygiene & Version Pinning**:
   - Net-new `Source` and `Process` versions strictly `01.01.000`.
   - `exchanges.exchange[*].generalComment` <= 500 chars; `en` zero CJK/fullwidth punctuation; no `<`/`>` in `sourceCitation`.
   - Never reference banned generic waste flows (`31fba8ef-*`, `4e05fec1-*`), `HELD_M3` flows, or flows in `{avoid_flows_hint}`.
4. **Offline Gate First, NEVER Write Remotely**:
   - Run `.venv/bin/python bin/check_package_closure.py {run_dir}` (with `--reference-documents` if present) and `.venv/bin/python bin/launch.py --role research cli dataset process validate --input {run_dir}/process_<uuid>.json --checks schema,business --json` (adding `--reference-documents {run_dir}/reference-documents.json` whenever present).
   - **DO NOT run remote `create/save`, `review submit`, or `demand.py close`.** Deterministic `bin/persist_card.py` handles persistence after independent review.
5. **Write Deliverable Receipt**:
   - Write `{run_dir}/author-result.json` (`demand_id`, `status`: `"ready_for_review" | "blocked_evidence" | "blocked_console"`, `source_uuid`, `process_uuid`, `summary`, `recommended_reason_code`). If `blocked_console`, also write schema-valid `{run_dir}/console_action_needed.json`.
   - When invoked via `run_workflow`, also return that exact `author-result.json` object through your `finish` tool.
