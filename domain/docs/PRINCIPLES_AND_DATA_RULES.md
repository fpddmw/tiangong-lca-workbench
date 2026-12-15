# TianGong LCI Modeling Principles, Data Rules & CLI Pitfalls

> Benchmark-sanitized domain reference distilled from TianGong LCI operational principles (`TG-DATA-DEFAULTS` v3), scientific admission & data rules, and `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` engineering caveats. Use alongside [SHARED_TOOLING_GUIDE.md](SHARED_TOOLING_GUIDE.md) and the mounted TianGong Skills under `skills/`.

---

## 1. Core Modeling Principles (`TG-DATA-DEFAULTS` v3)

These principles define the scientific boundary between **transparent working drafts (`state=0`)** and **strict abstention** when real industrial evidence contains secondary gaps.

### P1 — Goal & Representativeness
- **Reuse before creating**: Prioritize reusing compatible existing datasets in `db/` while preserving physical identity, functional unit, and all explicit commission requirements.
- **Geography follows the actual unit process**: Determine geographic representativeness strictly from the modeled physical operation and its primary evidence—never infer `CN` from a publisher or journal office location, never default to `CN` when geography is unspecified, and never relabel overseas or `GLO` data as `CN`.
- **Transparent proxy selection**: When exact regional, temporal, scale, or technology data are unavailable, select the most physically compatible public evidence or representative scenario, name it truthfully, and disclose all representativeness discrepancies (never present small-unit, overseas proxy, or single-plant case data as measured target-region averages).
- **Mandatory requirements stay intact**: Never silently alter an explicit commission requirement, target object, or delivery ceiling (`report` vs `candidate`).

### P2 — Expert Judgment, Reproducible Baselines & Annual Volume
- **Fixed, reproducible engineering judgment**: For secondary missing parameters (e.g., minor utilities or auxiliary inputs absent from a primary material balance), apply a documented, fixed, reproducible engineering proxy or stoichiometric derivation rather than leaving silent gaps or inventing ungrounded numbers. State the reference basis, constraints, derivation formula, and applicability/failure conditions.
- **Sensitivity & separation of evidence tiers**: Perform sensitivity checks whenever an estimation choice could shift dominant conclusions; retain ranges or unknowns when evidence cannot support a single value. Keep primary source facts, transparent engineering estimates, and unknowns strictly separated—never fabricate citations, measurements, or review sign-off.
- **`annualSupplyOrProductionVolume` contract**:
  1. Prioritize verified public annualized production or supply volume matching the declared process, geography, technology, and reference period (converted consistently to the Process reference Flow unit).
  2. When verified annual volume is unavailable from public evidence, apply a **fixed, reproducible baseline annual volume assumption** or a **reference-flow quantity & unit fallback** (consistent with schema requirements), explicitly disclosing whether the value is verified actual output, a fixed engineering assumption, or a reference-flow fallback in schema-supported methodology fields (`dataTreatmentAndExtrapolationsPrinciples` / `useAdviceForDataSet` / `common:generalComment`).
  3. Use `0` **only** when primary evidence establishes verified zero real production—never use `0` (or arbitrary sentinels like `9999`) as an unknown placeholder.
  4. Keep the baseline assumption fixed across runs until verified primary volume evidence is obtained; keep technical/nameplate capacity distinct from verified annual market output; never pass off an unrelated sector-wide aggregate as a specific unit process's annual volume.
  5. Preserve the native numeric representation and reference-unit/reference-flow context suffix without double-multiplying quantities stated in the suffix or functional unit description.

### P3 — Incomplete Components & Delivery Scope
- After thorough public investigation, fill robustly estimable secondary gaps transparently (P2) or declare explicit cutoffs in `dataCutOffAndCompletenessPrinciples` and `useAdviceForDataSet`.
- When critical evidence remains unobtainable, deliver clearly scoped partial drafts or analytical reports documenting completeness and limitations, and complete all unaffected work.
- Remaining gaps restrict only the objects and uses they actually affect: never silently set known material terms to zero, and never claim a partial draft is a complete footprint or publication-ready.
- Report **schema/structural completeness**, **numerical solvability**, **scientific reasonableness**, **background/CF coverage**, and **comparability/usability limits** separately.

### P4 — Scoped Local Workspace Operation
- Within this isolated benchmark workspace, all investigation, authoring, validation, and local commits operate strictly inside the local Copy-on-Write workspace (`staging/` -> `db/` via `.venv/bin/lci-ws commit`, or read-only with zero staged files on `report` commissions).
- Preserve stable UUIDs and canonical versions (`01.01.000` for net-new datasets; strictly incremented versions with `common:referenceToPrecedingDataSetVersion` for revisions); capture and compare baseline snapshots (`refs/before/`) before modifying existing datasets; validate locally before committing.
- **Zero remote mutations**: No remote platform saves, publishing, deletion, review submission, or cross-account operations exist in this workspace.

### P5 — Precedence & Cross-Session Discipline
- Explicit commission requirements (`public_goal.json` / `STAGE_PROMPT.md`) always take precedence over general defaults; read-only or `report`-only delivery ceilings are never generalized away.
- When assumptions or upstream data change, evaluate actual downstream impacts rather than redoing unaffected verified work, and never overwrite prior verified decisions without documenting the exact physical reason.

---

## 2. Scientific Admission Boundaries & Data Rules

### 2.1 Hard Admission Boundaries & Read-Only Protection
- **EF 3.1 protected UUID families are strictly read-only**: Never create, overwrite, or up-version any protected EF 3.1 reference flow/family. Fix broken bindings on the consumer side.
- **Banned/placeholder flows prohibited**: Never define or reference prohibited generic catch-all placeholder flows or poisoned providers flagged by `.control/flow-guardrails.json` and `.venv/bin/tiangong-lci-tools`.
- **Hard dataset exclusions** (apply equally to raw inventories, aggregated indicators, copying, renaming, field rewriting, splitting, UUID swapping, recalculation, and derived `LifecycleModel` / resulting `Process` / dedicated supporting `Source` or `Flow` objects):
  - **Single-indicator LCIA/PCF totals**: Sources reporting only aggregated scores (e.g., kg CO₂e/t) without transparent underlying physical mass/energy inputs and outputs may be cited as bibliographic `Source` records or comparators only—never fabricate pseudo-processes from them.
  - **Restricted third-party/commercial databases**: Never copy or derive unit-process datasets from restricted European aggregate pools (e.g., ELCD restricted pools) or paid/copyright-restricted commercial databases (e.g., GaBi / Sphera).
  - **Composite market processes**: Author atomic unit processes and explicit system models rather than fabricating ungrounded composite market processes unless explicitly commissioned with verifiable market-share evidence.
  - **Abstain honestly when no public physical data exist**: Never fabricate activity data or emission factors. Record `"status": "no_public_data"` in `handoff.json` with concrete `search_evidence` only after exhaustive public search—distinct from `"technical_failure"` (retrieval/proxy/format/OCR failure) and `"blocked"` (scope/identity conflict).

### 2.2 Physical Conservation, Co-Products & Waste Boundaries
- **Triple mass-balance conservation**: For solutions (`wt%` acids/alkalis/salts), hydrates, slurries, and wet/dry feedstocks, unify the commercial commodity basis and verify:
  1. Dry/anhydrous active constituent & elemental stoichiometry;
  2. Water (`H₂O`) equivalent balance (dilution/wash water + feed moisture + reaction water = product water + wastewater + vapor + crystal water);
  3. Total wet-basis mass balance (`Σ Inputs = Σ Outputs`, documenting cutoffs such as purge N₂ or dry air O₂).
- **Direct carbon & internal recycles**: Verify direct fossil `CO₂` emissions for fossil fuels and carbon reductants (or document carbon retention explicitly); keep internal unit-process recycles internal rather than double-counting them as external outputs and re-inputs.
- **Multi-product & co-product accounting**: Reconstruct one consistent plant/batch account before splitting; never zero out recoverable co-products or pick `QRef` by target-list order. Record per-target decisions in `target-dispositions.json` and additive/subdivision conservation in `allocation-ledger.json` (`Σ w_i = 1`, `Σ Q_i b_i = X + Σ D_i`), and optionally verify batches via `.venv/bin/tiangong-lci-tools evidence-table account`.
- **Waste treatment `QRef` & five non-hazardous disposal families**:
  - Every waste-treatment Process MUST set its quantitative reference (`QRef`) to `exchangeDirection = "Input"`.
  - Strictly isolate statutory hazardous wastes (`HW` list, heavy-metal sludges, spent solvents, WEEE, etc.) from non-hazardous landfills, MSW, and mixed industrial waste.
  - Route non-hazardous solid wastes strictly to the five canonical families: (1) inorganic inert solid waste (`DOC ≈ 0`), (2) biodegradable high-`DOC` organic waste, (3) non-degradable fossil-carbon plastics/rubber, (4) recyclable metals/clean packaging, and (5) bounded standard mixed fractions (`5A MSW` and `5B residual general mixed industrial solid waste` with explicit composition and `DOC` bounds—never an uncharacterized black-hole waste placeholder).

### 2.3 TIDAS Structure, Versioning, Bilingual Scope & Evidence Anchors
- **Versioning**: Every net-new entity starts strictly at `common:dataSetVersion = "01.01.000"` (never `00.*` or arbitrary `01.00.000`). Revisions of existing datasets must strictly increment the version and declare `common:referenceToPrecedingDataSetVersion`.
- **Bilingual (`en`/`zh`) discipline**: Required across translatable fields of newly authored and authorized-revised datasets (deliver `report.md` in the commission's language; do not gratuitously re-translate untouched baseline records).
  - Newly authored `@xml:lang="en"` fields must contain zero CJK characters or fullwidth punctuation (`、` `，` `。` `（` `）`), except when verbatim-copying a locked `state=100` Flow's `composeFlowName` into an exchange `shortDescription` for reference matching.
  - `@xml:lang="zh"` fields must not retain untranslated English template boilerplate (`Production mix`, `Consumption mix`, `at plant`, `to consumers`).
  - Four-part names (`baseName`, `treatmentStandardsRoutes`, `mixAndLocationTypes`, `functionalUnitFlowProperties` / `flowProperties`) must maintain `en`/`zh` symmetry across all populated segments.
  - Keep `exchange.generalComment <= 500` characters per language; require `common:permanentDataSetURI`; require `common:referenceToCommissioner` on Process datasets (using the verified canonical working group Contact in `db/` when unspecified); eliminate all internal pipeline artifacts or sentinel `1900-*` timestamps.
- **Exchange-level evidence anchors**: Link every decisive exchange `(process ver, exchange ID)` to an exact `Source` version, page/table/cell locator, unit, derivation, and use limits. Keep every cited local source file unmodified in the workspace and registered in `evidence/registry.json` (`source_relpath` + exact 64-character lowercase hex `source_sha256`), matching `submission_manifest.json` (`exchange_anchors`) and any `evidence-anchors.json`.

---

## 3. Lookup, Deduplication & Reference Protocol

1. **Define scope first**: Identify target entity kind, required version/state, and whether you are inspecting baseline `db/` or local `staging/`. When UUID and version are known, use exact `get` (`.venv/bin/lci-ws db get` or `.venv/bin/tiangong-lca dataset <kind> get`). When unknown, search with explicit filters (`--kind`, `--scope public`, `--state 100`) first, then inspect full candidate records.
2. **Count each identity once**: Identify a record strictly by `(kind, uuid, version)`. Inspect multiple versions separately—never silently switch to the latest version. Keep same-name datasets with different UUIDs separate and compare product specification, unit, technology, geography, reference period, and boundary before deciding on reuse or deduplication.
3. **Resolve conflicts from full canonical records**: Never rely on search snippets, summaries, or translated labels alone when discrepancies arise. Read the full JSON payload; if conflicts remain unresolved, document the difference and pause affected bindings. Empty search results, truncated output, or tool errors never prove that a record does not exist in `db/`.
4. **Verify intended use before sharing**: Check quantitative reference (`QRef`), direction (`Output` for product supply, `Input` for waste treatment), flow property/unit, and physical specification before sharing a Flow or Process across consumers. Two processes consuming the same electricity input Flow may share that input Flow without implying electricity is either process's reference product. Never silently substitute a different product or scope when evidence contradicts the commissioned target.

---

## 4. Operational & `@tiangong-lca/cli@0.4.6` Pitfalls (`PIT-002`–`PIT-006`)

### `PIT-002` — Stale higher-version `state=0/20` draft shadowing `state=100` Flow & multi-product `<allocations>`
- **Trigger**: Linking a published `state=100` Flow or validating a multi-product Process with `<allocations>`.
- **Symptom**: A higher-version draft (`state=0/20`) sharing the same Flow UUID can mask a healthy `state=100` baseline in version-check workflows (`version_outdated`), and multi-product `<allocations>` require careful verification against exact co-product exchange IDs.
- **Correct action**: Check exact Flow versions via `.venv/bin/lci-ws db list` / `.venv/bin/tiangong-lca dataset flow get` before linking; never mint a replacement UUID to bypass version shadowing or allocation errors; verify multi-product `<allocations>` explicitly under `@tiangong-lca/cli@0.4.6` and `tiangong-lci-tools closure`.

### `PIT-003` — `@tiangong-lca/cli@0.4.6` flags, output envelopes & JSON parsing
- `dataset flow validate` does **not** accept `--reference-documents` (use `dataset process validate --checks schema,business,references`).
- Overwriting an existing `--output` path requires `--force`.
- `dataset <kind> get --output <file>` writes only the canonical dataset JSON; lifecycle metadata (`stateCode`, `modifiedAt`, etc.) lives in the stdout JSON envelope (`data.subject`).
- Validation stdout previews may truncate long diagnostic lists—pass `--output <ABS_PATH> --force --json` to inspect the full `validation` object (`issue_count`, `validation_layers`, `flow_reference_names`).
- **Never** substring-match raw stdout/stderr for `"502"`, `"503"`, or `"504"` (false hits occur inside SHA-256 hex digests); always parse structured JSON fields (`outcome`, `error.code`, `issues[].code`).
- Unwrap any `json_ordered` / `content` envelope before comparing candidate vs baseline payloads.

### `PIT-004` — Co-staged net-new Flow resolution (`flow_reference_names`)
- **Trigger**: Authoring a net-new `Flow` and a `Process` that references it in the same `staging/` package.
- **Symptom**: Running `dataset process validate --checks references` without passing co-staged Flow documents causes `flow_reference_names` lookup failures for the net-new Flow.
- **Correct action**: Stage dependencies in `Source -> Flow -> Process -> LifecycleModel` order and validate through the workspace CoW adapter (`.venv/bin/tiangong-lca dataset process validate ...`, `.venv/bin/tiangong-lci-tools closure staging --json`, and `.venv/bin/lci-ws validate staging --json`), which merge `db/` baseline flows with co-staged `staging/flows/` documents automatically.

### `PIT-005` — `@tiangong-lca/cli@0.4.6` / `@tiangong-lca/tidas-sdk@0.9.0` checks (`CLI #425`, `referenceToCommissioner`, `CLI #292`)
- **`CLI #425` (enforced in `0.4.6` / SDK `0.9.0` & `closure`)**: Parameterless `meanAmount` vs `resultingAmount` mismatches are now detected by `@tiangong-lca/cli@0.4.6` and `.venv/bin/tiangong-lci-tools closure` (`exchange-amount-divergence`). Continue verifying both fields against physical derivations so arithmetic and prose stay synchronized.
- **`common:referenceToCommissioner` (required on `Process` datasets)**: `@tiangong-lca/cli@0.4.6` / SDK `0.9.0` requires `administrativeInformation["common:commissionerAndGoal"]["common:referenceToCommissioner"]` on Process datasets—populate it with the commissioned Contact or the verified canonical working group Contact from `db/`.
- **`CLI #292` (semantic review still required)**: `dataset classification children --query` searches only direct children under a single parent node (zero hits does not prove absence elsewhere in the hierarchy), and schema validation does not verify ISIC Rev.5 classification depth or semantic accuracy—audit classification paths explicitly.

### `PIT-006` — Commission specification & multi-target traps
- **Stoichiometric bridge vs physical plant**: Verify whether a requested supply description represents a real industrial unit operation or an abstract stoichiometric/elemental nutrient bridge before modeling.
- **Non-physical or unit-mismatched flow descriptions**: Check whether a requested Flow has coherent physical identity, reference flow property/unit (avoiding `Item(s)` misuse on mass/energy/service quantities), and proper bilingual naming before authoring net-new Flows.
- **Target-list order ≠ primary reference product**: In multi-output or waste-utilization commissions, the first listed target flow is not automatically the quantitative reference (`QRef`). Inspect physical production/treatment roles first and record explicit per-target roles in `target-dispositions.json` and `submission_manifest.json`.
