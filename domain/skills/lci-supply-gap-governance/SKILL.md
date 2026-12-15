---
name: lci-supply-gap-governance
description: Diagnose apparent missing upstream suppliers, govern Flow identity vs deduplication, enforce consumer-side interface repair before creating new Flows or Processes, plan bounded supply chains, and verify four-part naming and ISIC Rev.5 classifications. Use whenever a supply link, Flow choice, Process deduplication, or LifecycleModel boundary is unclear.
---

# Missing-Supplier Diagnosis, Flow Governance & System Boundary Workflow

> Front-door scientific workflow for supply-gap triage, Flow governance, deduplication, and bounded system expansion (`flow-governance-review`, `process-dedup-review`, `lifecyclemodel-automated-builder`). See [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

---

## Step 1: Inspect Visible Exchange Roles & Run Six-Step Consumer-Side Diagnosis

Start with the exact commissioned request and inspect visible Flow occurrences and exchange roles first:

```sh
.venv/bin/tiangong-lci-tools flow candidates --uuid <FLOW_UUID> --version <VERSION> --direction Output
```

For waste treatment services use `--direction Input` and verify the waste accepted, service basis, and residuals. A positive reference in the requested direction is a structural candidate—always verify quality, route, location, period, unit basis, capacity vs observed delivery, and explicit consumer bindings. Inspect multiple versions separately. An ordinary output may be a co-product, recovered output, residue, or internal transfer; trace its destination and shared production account before treating it as a stand-alone supply. A single physical operation may justify several linked, allocated reference products when each serves a real use and their burdens reconcile.

Use `allocation_links` to trace which burdens refer to each local output ID. A percentage link alone cannot establish a buyer. Match exact flows across records because exchange IDs are local. Compare shared loads on one batch basis, including outputs outside the request. **Preserve the distinction between a scaled full inventory with allocation fractions and an already allocated inventory—applying both adjustments counts the allocation twice.**

Return one clear decision per requested use (`submission_manifest.json` `targets[]` and, for multi-target runs, `target-dispositions.json`). Cite the exact record for reuse, explain a repair or new record, or limit/defer the use with the missing fact and consequence. An unresolved secondary use need not prevent a supported primary service; reconsider the primary use only if the unresolved issue changes its inventory or allocation.

When an upstream supplier appears missing for a consumer input or waste exchange, **do NOT immediately create a new Flow or upstream Process**. Inspect existing local `db/` candidates, versions, and references first:

```sh
.venv/bin/lci-ws db search --kind flow --query "<substance>" --limit 20 --json
.venv/bin/lci-ws db search --kind process --query "<product_or_service>" --limit 20 --json
.venv/bin/lci-ws db trace-refs --kind flow --uuid <UUID> --version <VER> --json
.venv/bin/tiangong-lca dataset flow search --query "<substance>" --scope public --state 100 --limit 15 --json
.venv/bin/tiangong-lca dataset flow get --uuid <UUID> --version <VER> --json
```

Diagnose strictly in **consumer-side error-first** order:

1. **Consumer exchange port & physical demand**: Verify substance identity, chemical/physical grade, concentration, reference property, unit, quantity, `exchangeDirection`, and system boundary. Product, waste treatment, elementary flow, co-product, and outside-boundary flows carry distinct supply semantics—appearing in an exchange does not mean any process can supply it.
2. **Duplicate or near-match Flow in `db/`**: Search existing `state=100` Flows by chemical name, CAS, category, and specification. Prefer reusing an existing compatible background Flow over minting a duplicate leaf flow; match physical semantics rather than surface string similarity alone (identical or similar names do not prove equivalence; inspect full canonical records).
3. **Consumer reference binding or unit conversion mismatch**: Repair wrong Flow bindings, version mismatches, direction errors, or documented unit conversions on the **consumer** side rather than mutating a shared background Flow to fit one consumer—**one consumer's misuse never authorizes altering a shared Flow's scientific meaning**.
4. **Visibility, scope, version shadowing, or matching filters**: Check why an existing supplier was not selected—state/lifecycle scope, geography/time/technology matching, or model link filters. Own unverified `state=0` drafts are excluded from public-only calculation scopes; **never clone duplicate Processes merely because an unverified draft was not selected**. Also verify that no stale higher-version `state=0/20` draft shadows a healthy `state=100` Flow (`PIT-002` in [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md))—inspect exact versions via `db list` / `dataset flow get` and never mint a replacement UUID to bypass version shadowing.
5. **Minor additive cutoff vs genuine supply gap**: If a minor additive (`< 1%` mass, no high toxicity/carbon multiplier) has neither a compatible DB proxy nor primary upstream evidence, document an explicit cutoff disclosure in `dataCutOffAndCompletenessPrinciples` and `useAdviceForDataSet` rather than fabricating an unclosed orphan leaf flow.
6. **Genuine new supplier required**: Only create a net-new Product or Waste Flow (`01.01.000`; net creation of `Elementary flow` is prohibited) and upstream Process when the Flow is physically distinct, search across `db/` confirms no compatible substitute, and upstream representation is material to the declared use. Stage and validate `Source` and `Flow` entries before linking downstream consumers.

For solid-waste or wastewater exchanges, also consult the [Waste Classification & End-of-Life Disposal Methodology](../lci-scientific-modeling/references/waste-treatment.md).

---

## Step 2: Bounded System Planning & Shared Upstream Discipline

- **Legal open boundary**: Do not expand published aggregate background datasets into synthetic upstream trees, and do not recurse indefinitely over negligible cutoffs when primary evidence supports a declared boundary.
- **Shared foreground providers**: When multiple downstream units share the same intermediate product or utility within a multi-step system or stage expansion, model one shared canonical Flow/Process interface rather than cloning duplicate per-consumer variants.
- **Cycle handling**: Treat genuine process loops (e.g., recycled feedstock or solvent) explicitly in the system model/inventory; never silently drop or break real loops.

---

## Step 3: Four-Part Naming, `composeFlowName` Length Trap & ISIC Rev.5 Classification

- **Four-part naming rules**:
  - Align `baseName` with the exact verified reference Flow in that language; keep shared Flows' other 3 fields flexible per Process (`treatmentStandardsRoutes` states concrete routes/grades, never placeholders like `"production route"` or `"特定技术"` unless genuinely distinguishing technology/mix; `mixAndLocationTypes` separates supply mix vs delivery point; `functionalUnitFlowProperties` states substitution-relevant quantitative specs like voltage or `wt%`, never reference amount or footprint results).
  - **Electricity naming precision**: Keep the reference Flow's exact term (`电力` vs `交流电`—do not rewrite globally); use `消费组合，到用户` / `Consumption mix, to consumers` strictly when consumption-mix identity is established (expresses delivery interface only, **never** fabricated unmodeled T&D/line loss); label 1:1 voltage interface links (`35–330千伏与1–35千伏电量等量衔接`) rather than claiming measured zero loss.
  - **`composeFlowName` full-name length trap**: Individually valid Flow name segments can still overflow Process reference-description limits when concatenated (`flow_name_too_long`). Always verify full composed length via `.venv/bin/tiangong-lci-tools flow validate` and `closure` before linking from Processes.
- **ISIC Rev.5 classification & tool limits**:
  - Classify by modeled principal physical activity (never infer coal mining from coal fuel input, nor transport from freight input). Verify full hierarchy against `ISIC Rev.5` (e.g., `3511` non-renewable power in Rev.5 vs `3510` in Rev.4—never change `@name` without verifying level structure).
  - Descend to the deepest justified child class and stop at an intermediate node only with explicit rationale for genuinely mixed activities.
  - Note CLI limits (`CLI #292`): `dataset classification children --query` filters direct children under one parent only (no hit does not mean absent elsewhere in the tree), and `dataset classification apply` / schema checks do not enforce minimum classification depth or semantic accuracy—verify semantics explicitly and re-audit copied classifications.

---

## Step 4: Deterministic Flow Construction & Closure Verification

Use the TypeScript Flow builder & validator (`.venv/bin/tiangong-lci-tools`, backed by `@tiangong-lca/cli@0.4.6` + `@tiangong-lca/tidas-sdk@0.9.0`) instead of hand-assembling Flow JSON or URIs:

```sh
.venv/bin/tiangong-lci-tools flow contract
.venv/bin/tiangong-lci-tools flow build --spec <SPEC_JSON> --output staging/flows/<UUID>_01.01.000.json
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business --json
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lca dataset flow validate --input staging/flows/<FILE>.json --checks schema,business --json
.venv/bin/lci-ws validate staging --json
```

Coordinate atomic object checks and deduplication reports with [flow-governance-review](../flow-governance-review/SKILL.md), [process-dedup-review](../process-dedup-review/SKILL.md), and [lifecyclemodel-automated-builder](../lifecyclemodel-automated-builder/SKILL.md).
