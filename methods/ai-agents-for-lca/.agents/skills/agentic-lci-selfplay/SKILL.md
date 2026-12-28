---
name: agentic-lci-selfplay
description: Run the two-agent adversarial self-play LCI construction loop (LCAAgent schema design & read-only critique vs isolated StakeholderAgent retrieval), track delta_lca incremental updates, and solve the requested indicators on Tiangong.
---

# Agentic LCI Self-Play Protocol

Adapted from `iamZhihanZhang/AI-Agents-for-LCA` (`c14e3a698ea17bea17985af5905583b7653e21f4`, *Nature Electronics* 2026, `doi:10.1038/s41928-026-01653-w`).
Non-commercial academic research use (`BSD-3-Clause` + `LicenseRef-AI-Agents-for-LCA-Noncommercial`).
Reference excerpts for the host-native implementation live in `upstream_ref/agents/{self_play,lca_agent,stakeholder_agent}.py` and `upstream_ref/schemas/{delta_lca,living_sustainability,electronics}.py`.

## Role Separation (Native Host)

- **`LCAAgent` (main session)**: runs `design_schema()` once and `critique()` after every round. Acts as a strict **read-only reviewer** during critique and never directly edits the Stakeholder's inventory JSON.
- **`StakeholderAgent` (isolated native subagent, spawned fresh per round)**: receives only the minimum external context for `fill()`, performs focused retrieval turns, and returns the updated inventory JSON.

## Step 1 — `LCAAgent.design_schema()` (Main Session)

1. Read `task.md` and `inputs/` for each target product (goal, functional unit, system boundary, geography, reference period).
2. Design a structured JSON LCI Schema tailored to the product (implementing the upstream `lca_agent.py` line 37 `# TODO: allow generating schema on the fly` for general enterprise products). Reference the field design patterns in:
   - `upstream_ref/schemas/living_sustainability.py` (functional unit, production materials/processes, transport, use/EoL)
   - `upstream_ref/schemas/electronics.py` (general specs, PCBs, processors, discrete components, dimensions/weights)
   - `upstream_ref/schemas/delta_lca.py` (board/component breakdown and incremental deltas)
3. Write a standalone `instructions_for_stakeholder` block explaining what product is assessed, units, boundary, and expectations.
4. Save to `selfplay/<product>/schema.json` with keys `product_name`, `functional_unit`, `instructions_for_stakeholder`, `schema_fields`, and `reference_templates`.

## Step 2 — `StakeholderAgent.fill()` (Isolated Subagent per Round, `max_rounds = 5`)

Spawn a fresh isolated subagent for round `k` (1..5). Pass **ONLY**:
- `product_name`
- `instructions_for_stakeholder`
- target `selfplay/<product>/schema.json`
- current `inventory.json` (empty `{}` in round 1; `round_<k-1>_inventory.json` afterwards)
- latest `critique.json` (`null` in round 1; `round_<k-1>_critique.json` afterwards)

The standalone instructions may point to authorized enterprise materials. Keep a separate record for each target. Never label a single-context fallback as independent self-play. Do **NOT** leak main-session internal thoughts, scratch notes, or background-DB hints.

Subagent rules:
- Keep exploration focused (3–6 tool turns per round, matching upstream `turns=3` spirit) using the 5 default acquisition skills (`web-resource-acquire`, `academic-paper-download`, `figshare-data-download`, `google-patents-fetch`, `document-granular-decompose`), native PDF/image reading, and unconventional public sources (repair/teardown guides, regulatory filings, technical datasheets, manufacturer sustainability reports, EPDs).
- Every populated value must cite `source_url_or_doc` (URL or document name) plus `page_or_section` and `value_origin` (`provided` | `retrieved` | `inferred`).
- Set a field to `null` **only** when truly undeterminable after searching, and record why it is unobtainable (`not_disclosed` vs `access_restricted`).
- Save output to `selfplay/<product>/round_<k>_inventory.json`.

## Step 3 — `LCAAgent.critique()` (Main Session, Read-Only Reviewer)

Inspect `selfplay/<product>/round_<k>_inventory.json` against `schema.json` for:
1. **Completion**: are required materials, energy, utilities, transport, packaging, waste, and direct emissions filled? Null values fail completion unless verified unobtainable with documented search evidence.
2. **Coherency**: mass/energy balance plausibility, unit consistency, boundary alignment with functional unit, duplicate/overlapping entries.
3. **Accuracy**: source citations present and actually supporting the numbers/units, realistic engineering magnitudes, clear separation of measured vs inferred values.

**Do NOT edit `round_<k>_inventory.json` directly.** Emit `selfplay/<product>/round_<k>_critique.json`:
```json
{
  "round": 1,
  "is_complete": false,
  "feedback": "Specific actionable gaps, unit issues, and unsupported nulls for the StakeholderAgent to fix next round."
}
```
If `is_complete` is `true`, exit the loop. Otherwise continue up to `max_rounds = 5`. If round 5 ends with `is_complete: false`, record that status honestly and never fabricate completion.

## Step 4 — `delta_lca` Incremental Updates

When new evidence, revised product specs, or a critique correction arrives:
- Update only the affected inventory entries instead of silently wiping prior rounds.
- Record `delta_history` entries (`round`, `field_path`, `previous_value`, `new_value`, `reason`, `source_url_or_doc`) so every revision remains auditable against earlier rounds.

## Step 5 — Link & Solve on Tiangong

1. For each material, energy, utility, transport, waste, and direct emission entry in the converged inventory, search Tiangong public background processes via `common-capabilities.md` (verify the full reference unit chain `flow → flowProperty → unitGroup` and confirm `nonzeroCount > 0` via `process get-result --kind lci`).
2. Write `selfplay/<product>/selfplay_linked.json` containing `product`, `self_play` (`rounds`, `critique_is_complete`, `schema_ref`, `final_feedback`), `methods` (a list of the commissioned `id` and `version` pairs, or `"EF3.1-25"` for the full set), `direct_emissions`, `items` (with `raw_amount`, `raw_unit`, `unit_conversion_factor`, `linked_amount`, `linked_unit`, `process_uuid`, `process_version`, `flow_uuid`, `flow_version`, `flow_type`, `direction`, `source_url_or_doc`, `rationale`), and `unlinked_items`.
3. Compile and solve locally. For an offline calculation include the resolved dataset files via `--local-datasets-dir <dir>`. The historical filename `lcia_25.json` can contain one indicator. Verify the actual ID and version.
   ```sh
   python3 scripts/inventory_to_tidas.py compile \
     --inventory selfplay/<product>/selfplay_linked.json \
     --out-dir cases/<product> \
     --calculate
   ```
   Pass `--allow-incomplete` only when `critique_is_complete` is `false` so the output preserves the honest incomplete marker.
