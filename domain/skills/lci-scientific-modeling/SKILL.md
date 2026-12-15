---
name: lci-scientific-modeling
description: Guide end-to-end scientific LCI construction from primary industrial evidence. Use at stage start or before authoring any Flow, Process, Source, or LifecycleModel to enforce hard database admission boundaries, five-level P1–P3 evidence/estimation vs strict abstention triage, dependency build order, multi-product conservation, working-body reconciliation, single-UUID allocation, and deterministic verification.
---

# LCI Scientific Modeling Workflow & Data Admission (`TG-DATA-DEFAULTS` v3)

> Front-door scientific workflow for LCI construction (`source-evidence-dataset-development`, `process-automated-builder`, and related authoring/review commissions). Combines hard admission boundaries, `TG-DATA-DEFAULTS` v3 P1–P3 evidence/estimation triage, build sequencing, multi-product conservation, and deterministic verification in the isolated local workspace. See [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

---

## Step 1: Verify Commission Scope, Evidence Acquisition & Database Admission Boundaries

Read the actual commission (`public_goal.json` and `STAGE_PROMPT.md`) first. Separate the required primary product or service from conditional co-products, and respect the declared delivery ceiling (`candidate` vs `report`). A `report`-only commission ends with a reasoned technical report, manifest, and handoff and makes **zero** database changes. Distinguish an unavailable file or retrieval/OCR tool error (`technical_failure`) from an exhaustive documented search that found no usable physical inventory (`no_public_data`).

Inspect attached workspace documents and, when needed, acquire additional legal public primary evidence through the controlled open research environment (coordinating with [lca-sci-search](../lca-sci-search/SKILL.md), [academic-paper-download](../academic-paper-download/SKILL.md), [web-resource-acquire](../web-resource-acquire/SKILL.md), [google-patents-fetch](../google-patents-fetch/SKILL.md), [figshare-data-download](../figshare-data-download/SKILL.md), and [document-granular-decompose](../document-granular-decompose/SKILL.md)):

```sh
.venv/bin/lci-ws evidence list --json
.venv/bin/lci-ws evidence search --query "<keywords>" --limit 20 --json
.venv/bin/lci-ws evidence toc --doc-id <DOC_ID> --json
.venv/bin/lci-ws evidence read-page --doc-id <DOC_ID> --page <N> --json
.venv/bin/lci-ws evidence fetch --url "<PUBLIC_URL>" --doc-id <DOC_ID> --title "<TITLE>" --json
.venv/bin/lci-ws evidence register --file evidence/files/<FILE> --doc-id <DOC_ID> --title "<TITLE>" --citation page --json
.venv/bin/tiangong-lci-tools evidence-pages evidence/files/<FILE>.pdf --first 1 --last 10
```

The database accepts **only** unit-process or defined-system datasets that correspond to an actual physical/service operation within a declared boundary and have **verifiable physical material and energy inputs/outputs**:

- **Geographic representativeness (`CN` vs overseas / `GLO`)**:
  - Geography is determined strictly by the actual modeled unit process and primary source—**never** infer `CN` representativeness from publisher/journal office location, and **never** default to `CN` when target geography is unspecified.
  - When a `CN` dataset is required, never close the process silently using US/EU/Australian/global literature without declaring the discrepancy. Prioritize Chinese national/industry standards (`GB/T`, `HJ`, `AQ`), EIAs, and domestic process literature.
  - Open/legal academic literature or public technical reports for non-China (`GLO` or foreign national) unit processes **with transparent physical inventories** and no restricted ELCD/paid-commercial license constraints MAY be developed or maintained provided their true non-`CN` geography and representativeness are explicitly declared (never mislabel overseas data as `CN`).
- **Hard exclusions (never admit into DB, never bypass via derivative mutation)**:
  - Sources reporting **only single-indicator LCIA/PCF totals** (e.g., only kg CO₂e/t per stage or cradle-to-gate without underlying physical mass/energy exchanges) are benchmark/PCR comparators only—never fabricate pseudo-processes from them (bibliographic `Source` records may still be indexed separately).
  - Restricted European aggregate background (e.g., ELCD restricted pools) or paid/copyright-restricted commercial databases (e.g., GaBi / Sphera) remain local comparison material only.
  - These prohibitions apply equally to **raw inventories, aggregated indicators, copying, field rewriting, splitting, renaming, UUID swapping, recalculation, or generating derived `LifecycleModel` / resulting `Process` datasets** (including new supporting `Source`/`Flow` objects dedicated solely to excluded restricted backgrounds).

---

## Step 2: Classify Evidence Situation (`TG-DATA-DEFAULTS` P1–P3 `state=0` Draft vs Strict Abstention)

Real industrial EIAs, feasibility studies, and peer-reviewed papers often have secondary gaps or minor auxiliary discrepancies. Follow [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md) (`TG-DATA-DEFAULTS` v3 P1–P3) to distinguish **transparent `state=0` working drafts** from **strict abstention**:

| Observed Evidence Situation | Scientific Action |
|---|---|
| **1. Direct quantitative evidence** | Record exact verified numbers, units, reference basis, period, geography, and `[Page N]` / `locator` + `evidence/registry.json` (`source_relpath`, 64-hex `source_sha256`) anchors faithfully. |
| **2. Physically/stoichiometrically derivable** | Compute via documented conversion, stoichiometry, dry/wet basis, or energy balance; state exact formula and source inputs in process-level notes. |
| **3. Missing secondary data, robustly estimable** | For secondary utilities/auxiliary fuels (e.g., internal loader diesel, lighting, `<1%` minor additives) missing from a primary material-balance EIA table, apply either a **fixed, reproducible engineering proxy/estimate** (P2) or an explicit **cutoff disclosure** in `dataCutOffAndCompletenessPrinciples` and `useAdviceForDataSet` (P3), never calling estimates measured data or setting unknown material terms silently to zero. |
| **4. Design scenario / minor sub-table conflict** | Model documented EIA/design inventories faithfully as `state=0`, label clearly as design-basis in the four-part name, `technologyDescriptionAndIncludedProcesses`, and `useAdviceForDataSet`; anchor on the primary mass/energy balance table and declared reference product, disclosing auxiliary table discrepancies. |
| **5. Unidentifiable core inventory, restricted source, scope conflict, or retrieval failure** | Never invent exchanges. Record exact status in `handoff.json`: `"no_public_data"` (only after exhaustive documented public search with non-empty `search_evidence`), `"blocked"` (scope/identity conflict or unmet prerequisite), or `"technical_failure"` (retrieval, proxy, format, or OCR failure—never misreport technical failure as `no_public_data`), and mark affected targets `"decline"` or `"limited"` in `submission_manifest.json`. |

---

## Step 3: Multi-Output Accounting & Exchange-Level Provenance

For an operation producing several outputs, reconstruct **one** consistent production account per facility, period, and operating basis before splitting it:
- Reconcile gross output, internal return, disposal, and net external quantity. Separate dedicated loads (`D_i`) from shared loads (`X`) and assign each shared load once. Nameplate capacity does not establish saleable yield. Preserve conflicting figures with their original denominators, operating cases, references, and the reason for choosing one.
- **Never pick the quantitative reference (`QRef`) by target-list array order**, and **never double-count shared plant burdens across split processes**.
- Record explicit per-target roles in `target-dispositions.json` using the 6 canonical states:
  `independent_provider | coproduct_only | internal_recycle | waste_treatment | insufficient_evidence | identity_conflict`.
- When deriving allocated single-reference-flow processes from one physical plant ledger, record `allocation-ledger.json` (`allocation_mode`: `additive | subdivision | system_expansion`) verifying additive share sum `Σ w_i = 1`, per-output unit loads `b_i = (w_i * X + D_i) / Q_i`, and per-exchange conservation `Σ (Q_i * b_i) = X + Σ D_i`.
- For optional standalone attributional batch accounting outside `staging/`, see [Joint production and release accounting](references/joint-account.md) and run `.venv/bin/tiangong-lci-tools evidence-table account <BATCH_JSON> --json`.
- **Exchange-level traceability**: For every decisive exchange, link `(process ver, exchange ID) -> (Source ver, page/locator, unit, derivation, use limits)`. Register every cited local file in `evidence/registry.json`, populate `submission_manifest.json` `exchange_anchors` (and `evidence-anchors.json` when used) with exact workspace-relative `source_relpath` and 64-hex lowercase `source_sha256`. A general bibliography cannot locate a specific measurement; recheck affected amounts and evidence whenever a source version changes.

---

## Step 4: Execute Strict Dependency Order & Working-Body Controls

1. **Strict dependency authoring order**: Stage and validate dependencies strictly in order: **`Source` -> `Flow` -> `Process` -> `LifecycleModel`** under `staging/`, verifying exact referenced `uuid@version` in `db/` or `staging/` via `.venv/bin/lci-ws db get` / `.venv/bin/tiangong-lca dataset <kind> get` before linking downstream (coordinate with [source-evidence-dataset-development](../source-evidence-dataset-development/SKILL.md) and [process-automated-builder](../process-automated-builder/SKILL.md)).
2. **Reconcile three candidate bodies before editing (`refs/before/`)**: Before revising or resuming an existing object, capture the current baseline snapshot at `refs/before/<kind>-<uuid>-<version>.json` (or inspect via `.venv/bin/lci-ws db get` / `db diff`) and compare (1) the current baseline database body, (2) the last verified complete readback, and (3) any accepted unstaged candidate using canonical payload hashes—do not let an older draft silently overwrite valid updates.
3. **Single-UUID allocation for net-new objects**: For a net-new dataset, generate one RFC 4122 UUID once and keep that exact UUID + initial version (`01.01.000`) consistent across `common:UUID`, `common:permanentDataSetURI`, filename (`<uuid>_01.01.000.json`), and every downstream `@refObjectId` reference across revision/session boundaries—never mint a replacement UUID simply because a session resumed or a check failed.
4. **P1 compatibility & proxy naming**: Search `db/` via `.venv/bin/lci-ws db search` / `.venv/bin/tiangong-lci-tools db search` / `.venv/bin/tiangong-lca dataset flow search --scope public --state 100` and choose compatible `state=100` background proxies by physical identity, specification, unit, and compartment; never disguise foreign/small-unit proxies as measured domestic plant data—disclose exact source spec vs selected proxy differences in exchange `generalComment` (`<= 500` chars per language) and `useAdviceForDataSet`.
5. **`annualSupplyOrProductionVolume` contract (P2)**:
   - Prioritize verified public annualized plant/sector production matching the declared technology, geography, and reference period (converted consistently to the Process reference Flow unit).
   - Where verified annual output is unavailable from evidence, follow P2: use a **fixed, reproducible baseline annual volume assumption** or a **reference-flow quantity & unit fallback** (keeping `0` strictly for verified zero real production, never as an unknown sentinel, and never copying `meanAmount` silently or varying assumptions arbitrarily across runs). Explicitly disclose whether the figure is actual, fixed assumption, or reference-flow fallback—together with period, unit, derivation, extrapolation, and applicability limits—in schema-supported methodology fields. Keep nameplate/technical capacity distinct from verified annual market output.
6. **Default commissioner (required on Process datasets in `@tiangong-lca/cli@0.4.6` / SDK `0.9.0`)**: Every authored/revised `processDataSet` must populate `common:referenceToCommissioner`. When neither the commission nor source specifies a commissioner, use the canonical working group Contact (**天工LCA数据团队**) verified in `db/` with exact UUID, version, and state.
7. **Process granularity & bilingual parity**: Split processes by distinct physical unit operations, reuse value, and declared use—not by field count or missing fields. Maintain strict bilingual (`en`/`zh`) parity and separation across newly authored and revised datasets.

---

## Step 5: Verify Conservation, Hygiene, Closure & Evidence Digests Before Commit

Before finishing or committing `staging/` (never stage or commit on `report`-only commissions):
- Check chemical/industrial mass balances, schema/bilingual hygiene, and waste/electricity topic rules in the on-demand references below as needed.
- Run deterministic verification across `.venv/bin/tiangong-lci-tools`, `.venv/bin/tiangong-lca` (`@tiangong-lca/cli@0.4.6`), and `.venv/bin/lci-ws`:

```sh
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business --json
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools evidence-table <SOURCE_JSON> /pointer/1 /pointer/2
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
.venv/bin/lci-ws evidence verify --json
.venv/bin/lci-ws validate staging --json
```

---

## On-Demand Topic & Sibling Workflow References

- [Joint production and release accounting](references/joint-account.md): single-batch attributional accounting, internal return reconciliation, and `.venv/bin/tiangong-lci-tools evidence-table account`.
- [Industrial Process Physics, Conservation & TIDAS Schema Hygiene](references/industrial-calculations.md): solution concentration/purity conversions, dry/water/wet triple balance, internal loops kept internal, fossil/reductant direct `CO₂`, co-product allocation, and strict TIDAS/bilingual rules.
- [Waste Classification & End-of-Life Disposal Methodology](references/waste-treatment.md): consult whenever modeling solid-waste or wastewater treatment processes and waste exchanges.
- [China Electricity & Grid System Modeling Reference](references/topic-electricity.md): consult whenever modeling provincial/national power generation, grid consumption mixes, or renewable/storage chains.
- Sibling workflow skills: [Missing-Supplier Diagnosis & Flow Governance](../lci-supply-gap-governance/SKILL.md) and [Scientific Review & Non-Regression Maintenance](../lci-scientific-maintenance/SKILL.md).
- Principles, rules & CLI pitfalls: [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).
