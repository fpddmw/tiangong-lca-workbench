# Locked Author Contract: Standard Unit Process (`{demand_id}`)

You are authoring **exactly ONE** bounded LCA demand card inside its isolated run directory `{run_dir}` (never write outside `{run_dir}` and never edit any Git-tracked files or global rules).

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

## Mandatory Rules (Zero Deviation)
1. **Evidence Discipline**: Gather at most 2-3 authoritative primary sources (Chinese standards, peer-reviewed industrial data, verified EIA tables) in `{run_dir}/evidence-notes.md` and verify exact mass/energy balance in `{run_dir}/calc_balance.py`. Never fabricate numbers, annual production volumes (`[]` when unknown), or non-CN proxies labeled as `CN`.
2. **Hard Context & Research Budget (MANDATORY)**:
   - Run at most **3 search rounds** and download at most **3–4 files** (`<= 20 MB` per file) into `{run_dir}/sources/`. Never bulk-download directories of EIA PDFs.
   - **NEVER `read_file` or print raw multi-hundred-line `.pdf`/`.txt`/`.html` files or multi-MB `reference-documents.json` dumps directly into conversation context** (exceeding 1M input tokens crashes the run!). Extract ONLY targeted `<= 80`-line matched sections via `grep`/`python` regex and immediately distill key numbers + citations into concise (`<= 250` lines) `{run_dir}/evidence-notes.md`.
   - If authoritative physical mass/energy inputs cannot be secured within ~20–25 tool calls or are gated by paywall/redaction, stop immediately with `status: "blocked_evidence"` and concise `{run_dir}/evidence-notes.md` (0 datasets authored).
3. **Dataset Authoring & Hygiene**:
   - Pin all net-new `Source` and `Process` datasets to initial version `01.01.000` (`common:dataSetVersion`).
   - Output `source_<uuid>.json` and `process_<uuid>.json` directly in `{run_dir}/`.
   - Enforce bilingual cleanliness (`en` zero CJK or fullwidth punctuation; `zh` zero untranslated English boilerplate; `exchanges.exchange[*].generalComment` <= 500 chars; no raw `<`/`>` inequalities in `sourceCitation`).
   - Use clean locked Flows only; avoid banned generic waste flows (`31fba8ef-*`, `4e05fec1-*`), `HELD_M3` flows, and any flow listed in `{avoid_flows_hint}`.
4. **Offline Gate First, NEVER Write Remotely**:
   - Run `.venv/bin/python bin/check_package_closure.py {run_dir}` (with `--reference-documents` if present and `--overlay {overlay_path}` if configured) and `.venv/bin/python bin/launch.py --role research cli dataset process validate --input {run_dir}/process_<uuid>.json --checks schema,business --json` (adding `--reference-documents {run_dir}/reference-documents.json` whenever present).
   - **DO NOT run `dataset ... create/save`, `review submit`, or `demand.py close`.** Deterministic `bin/persist_card.py` handles all remote persistence and Feishu closing after independent review.
5. **Write Deliverable Receipt**:
   - Write `{run_dir}/author-result.json` with keys: `demand_id`, `status` (`"ready_for_review"` | `"blocked_evidence"` | `"blocked_console"`), `source_uuid`, `process_uuid`, `summary`, and `recommended_reason_code` (if blocked). If `blocked_console`, also write a schema-valid `{run_dir}/console_action_needed.json` (`schemas/console-action.schema.json`).
   - When invoked via `run_workflow`, also return that exact `author-result.json` object through your `finish` tool.
