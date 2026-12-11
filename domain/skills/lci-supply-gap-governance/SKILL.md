---
name: lci-supply-gap-governance
description: Diagnose apparent missing upstream suppliers, govern Flow identity vs deduplication, enforce consumer-side interface repair before creating new Flows or Processes, plan bounded supply chains, and verify four-part naming and ISIC Rev.5 classifications. Use whenever a supply link, Flow choice, Process deduplication, or LifecycleModel boundary is unclear.
---

# Missing-Supplier Diagnosis, Flow Governance & System Boundary Workflow

> Front-door scientific workflow for supply-gap triage, Flow governance, deduplication, and bounded system expansion (`flow-governance-review`, `process-dedup-review`, `lifecyclemodel-automated-builder`, `lifecyclemodel-recursive-orchestrator`).

---

## Step 1: Six-Step Missing-Supplier Diagnosis (Before Creating Anything)

When an upstream supplier appears missing for a consumer input/waste exchange, **do NOT immediately create a new Flow or upstream Process**. Inspect existing DB candidates and references first:

```sh
.venv/bin/tiangong-lci-tools db search --kind flow --query "<substance>" --limit 20
.venv/bin/tiangong-lci-tools db search --kind process --query "<product_or_service>" --limit 20
.venv/bin/tiangong-lci-tools db trace-refs --kind flow --uuid <UUID> --version <VER>
```

Diagnose strictly in order:

1. **Consumer exchange port & physical demand**: Verify substance identity, chemical/physical grade, concentration, reference property, unit, quantity, `exchangeDirection`, and system boundary. Product, waste treatment, elementary flow, co-product, and outside-boundary flows carry distinct supply semantics—appearing in an exchange does not mean any process can supply it.
2. **Duplicate or near-match Flow in `db/`**: Search existing `state=100` Flows by chemical name, CAS, category, and specification. Prefer reusing an existing compatible background Flow over minting a duplicate leaf flow; match semantics, not surface string similarity alone (name matches do not prove equivalence).
3. **Consumer reference binding or unit conversion mismatch**: Repair wrong Flow bindings, version mismatches, direction errors, or documented unit conversions on the **consumer** side rather than mutating a shared background Flow to fit one consumer—**one consumer's misuse never authorizes altering a shared Flow's scientific meaning**.
4. **Visibility, scope, or matching filters**: Check why an existing supplier was not selected—state/lifecycle scope, geography/time/technology matching, or model link filters. Own unverified `state=0` drafts are excluded from public-only calculation scopes; **never clone duplicate Processes merely because an unverified draft was not selected**.
5. **Minor additive cutoff vs genuine supply gap**: If a minor additive (`< 1%` mass, no high toxicity/carbon multiplier) has neither a compatible DB proxy nor primary upstream evidence, document an explicit cutoff disclosure rather than fabricating an unclosed orphan leaf flow.
6. **Genuine new supplier required**: Only create a net-new Product/Waste Flow (`01.01.000`, `Elementary flow` net creation prohibited) and upstream Process when the Flow is physically distinct, search across `db/` confirms no compatible substitute, and upstream representation is material to the declared use. Wait until newly created `Source` and `Flow` entries are validated before linking downstream consumers.

For solid-waste or wastewater exchanges, also consult the [Waste Classification & End-of-Life Disposal Methodology](../lci-scientific-modeling/references/waste-treatment.md).

---

## Step 2: Bounded System Planning & Shared Upstream Discipline

- **Legal open boundary**: Do not expand published aggregate background datasets into synthetic upstream trees, and do not recurse indefinitely over negligible cutoffs when primary evidence supports a declared boundary.
- **Shared foreground providers**: When multiple downstream units share the same intermediate product/utility within a multi-step system or stage expansion, model one shared canonical Flow/Process interface rather than cloning duplicate per-consumer variants.
- **Cycle handling**: Treat genuine process loops (e.g., recycled feedstock/solvent) explicitly in the system model/inventory; never silently drop or break real loops.

---

## Step 3: Four-Part Naming, `composeFlowName` Length Trap & ISIC Rev.5 Classification

- **Four-part naming rules**:
  - Align `baseName` with the exact verified reference Flow in that language; keep shared Flows' other 3 fields flexible per Process (`treatmentStandardsRoutes` states concrete routes/grades, never placeholders like `"production route"` or `"特定技术"` unless genuinely distinguishing technology/mix; `mixAndLocationTypes` separates supply mix vs delivery point; `functionalUnitFlowProperties` states substitution-relevant quantitative specs like voltage or `wt%`, never reference amount or footprint results).
  - **Electricity naming precision**: Keep the reference Flow's exact term (`电力` vs `交流电`—do not rewrite globally); use `消费组合，到用户` / `Consumption mix, to consumers` strictly when consumption-mix identity is established (expresses delivery interface only, **never** fabricated unmodeled T&D/line loss); label 1:1 voltage interface links (`35–330千伏与1–35千伏电量等量衔接`) rather than claiming measured zero loss.
  - **`composeFlowName` full-name length trap**: Individually valid Flow name segments can still overflow Process reference-description limits when concatenated (`flow_name_too_long`). Always verify full composed length via `.venv/bin/tiangong-lci-tools flow` and `.venv/bin/tiangong-lci-tools closure` before linking from Processes.
- **ISIC Rev.5 classification & tool limits**:
  - Classify by modeled principal physical activity (never infer coal mining from coal fuel input, nor transport from freight input). Verify full hierarchy against `ISIC Rev.5` (e.g., `3511` non-renewable power in Rev.5 vs `3510` in Rev.4—never change `@name` without verifying level structure).
  - Descend to the deepest justified child class and stop at an intermediate node only with explicit rationale for genuinely mixed activities.
  - Note CLI limits (`CLI #292`): `dataset classification children --query` filters direct children under one parent only (no hit does not mean absent elsewhere in the tree), and `dataset classification apply` / schema checks do not enforce minimum classification depth or semantic accuracy—verify semantics explicitly and re-audit copied classifications.

---

## Step 4: Validate Flows, Links & Closure via CLI

```sh
.venv/bin/tiangong-lci-tools flow contract
.venv/bin/tiangong-lci-tools flow build --spec <SPEC_JSON> --output staging/flows/<UUID>_01.01.000.json
.venv/bin/tiangong-lci-tools flow validate staging/flows/<FILE>.json --checks schema,business,references --json
.venv/bin/tiangong-lci-tools closure staging --json
```

Coordinate atomic object checks and deduplication reports with [flow-governance-review](../flow-governance-review/SKILL.md), [process-dedup-review](../process-dedup-review/SKILL.md), [lifecyclemodel-automated-builder](../lifecyclemodel-automated-builder/SKILL.md), and [lifecyclemodel-recursive-orchestrator](../lifecyclemodel-recursive-orchestrator/SKILL.md).
