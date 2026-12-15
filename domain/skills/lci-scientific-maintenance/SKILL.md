---
name: lci-scientific-maintenance
description: Conduct scientific review, defect diagnosis, non-destructive lifecycle revision, and consumer non-regression maintenance on LCI datasets. Use when inspecting candidate artifacts, auditing database health, repairing existing Flow/Process/Model assets, verifying single active version lines, auditing multi-product allocation consistency, or running impact-probe checks.
---

# Scientific Review, Lifecycle Versioning & Non-Regression Maintenance Workflow

> Front-door scientific workflow for dataset review, defect triage, lifecycle revision, and non-regression maintenance (`lifecycleinventory-review`, `lifecyclemodel-automated-builder`, `lifecyclemodel-resulting-process-builder`, and local artifact audits). See [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md) and [SHARED_TOOLING_GUIDE.md](../../../docs/SHARED_TOOLING_GUIDE.md).

---

## Step 1: Capture Baseline State, Trace Dependencies & Inspect Against Primary Evidence

Before proposing any edit or concluding an audit, capture the pre-edit baseline state (`refs/before/<kind>-<uuid>-<version>.json` via `.venv/bin/lci-ws db get`), inspect incoming references and pending diffs, and run deterministic diagnostics:

```sh
.venv/bin/lci-ws db get --kind <kind> --uuid <UUID> --version <VER> --json
.venv/bin/lci-ws db trace-refs --kind <kind> --uuid <UUID> --version <VER> --json
.venv/bin/lci-ws db diff --staging staging --json
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools impact-probe staging --json
```

Inspect candidate datasets strictly against primary `[Page N]` / `evidence/` sources, current baseline database state, and the **declared intended application** across four axes:
1. **Functional unit, boundary, `QRef` & multi-product balance**: denominator, reference Flow/property/unit, `exchangeDirection`, system boundary, per-target disposition (`target-dispositions.json` 6 canonical states), additive/subdivision allocation conservation (`allocation-ledger.json`: `Σ w_i = 1`, `Σ Q_i b_i = X + Σ D_i`), and no internal-recycle double counting;
2. **Physical conservation, completeness & magnitude plausibility**: dry/wet/moisture mass balance, stoichiometry, carbon-reductant direct `CO₂`, yield, exchange completeness (**scrutinize any thin inventory with `<= 4` non-reference exchanges and zero direct elementary/waste emissions!**), and unit/order-of-magnitude consistency (**interpret residuals by source precision, denominator, and intended use—never invent an arbitrary uniform `%` pass/fail cutoff**);
3. **Hard guardrails**: EF 3.1 protected families strictly untouched, net-new versions at `01.01.000`, emission `Elementary flow` never set as `Input`, waste treatment `QRef` strictly set as `exchangeDirection = "Input"` (`waste-qref-not-input`), `common:referenceToCommissioner` present on Process datasets, unit dimensionality coherence, no banned/poisoned placeholder flows (`flow-guardrails.json`);
4. **Primary evidence traceability**: every material parameter, scaling factor, and proxy disclosed with verifiable `[Page N]` / `locator` + `evidence/registry.json` (`source_relpath`, 64-hex `source_sha256`) provenance.

---

## Step 2: Classify Defects Strictly & Control Audit Depth

- **Separate `Blocking` vs `Advisory` strictly by materiality to intended use**:
  - `Blocking` covers wrong reference basis or `QRef` direction (including waste treatment `QRef != Input`), unclosed physical/stoichiometric/carbon/multi-product allocation balances (`Σ w_i != 1` or `Σ Q_i b_i != X + Σ D_i`), misbound suppliers presented with false geography/grade, admission violations, broken Model scaling, orphan net-new leaf flows, **thin inventories omitting dominant direct emissions (`zero` elementary/waste outputs where combustion/process releases occur)**, or omitted/erroneous trace flows with high characterization amplification (high GWP/toxicity or comparison-critical boundaries).
  - `Advisory` covers wording polish, secondary metadata, or properly disclosed `TG-DATA-DEFAULTS` P1–P3 limitations that do not invalidate the declared use.
- **Depth proportional to consequence**: audit foreground main chains, shared suppliers/models, fossil/process emissions, and CF-amplified trace flows deeply; verify routine low-impact secondary leaves for identity, unit, direction, order of magnitude, and hard redlines without chasing unproductive deep trees.
- **Impact-scoped re-review**: after targeted revision, re-verify ONLY affected quantities, updated comments, and coupled downstream conclusions, reusing unchanged valid physical audits.

---

## Step 3: Perform Non-Destructive, Synchronized Lifecycle Revisions

- **Never mask defects or overclaim fixes**: When revising existing data, **never** hide an unresolved defect by minting a new UUID, cloning another version, or deleting real exchanges, and never relabel an unverified legacy error as an "estimate". An unchanged verified object should report its audited status cleanly (`no_change: true` in `handoff.json` when no writes are required) rather than falsely claiming a mutation.
- **Tool glitches ≠ scientific invalidity**: Missing optional attachments, older source years, missing characterization factors, transient validation quirks, or not-yet-found suppliers do not themselves prove a dataset scientifically invalid—diagnose explicitly and preserve valid partial coverage.
- **Lifecycle states (`0` / `20` / `100`) & Single Active Line**:
  - `state=0`: editable draft—revise with fixed UUID/version against captured `refs/before/<kind>-<uuid>-<version>.json` baseline unless superseding `state=100`.
  - `state=20`: under review—never mutate or clone around it until returned to `0`.
  - `state=100`: published baseline—scientific revisions require a clean successor using the next permitted unused version (e.g., `01.01.001`) citing `common:referenceToPrecedingDataSetVersion`. **Never** promote an unverified `state=0` draft over a healthy `state=100` baseline, and exclude superseded older drafts (`ed_ver < max_st100`) from maintenance churn. Preserve before/after canonical payload hashes for auditability.
- **Full post-edit synchronization & single-source derivation**: Whenever any quantity, unit, direction, or reference denominator changes, recompute all derived exchanges/totals AND rewrite all affected bilingual narrative/comment paragraphs and dependent Model links completely so prose never retains stale pre-edit numbers. Where exchanges are derived quantitatively, generate exchange amounts and bilingual descriptions from the **same calculation expression/script** to guarantee zero arithmetic-prose drift.
- **Model & resulting Process coupling**: Derived resulting-Process exchanges must be regenerated from the `LifecycleModel` (never hand-patched independently of Model coefficients/instances), verifying both JSON references and `model_id + model_version` group identity.
- **Protected Reference Families (EF 3.1)**: Treat protected `uuid@version` families as strictly read-only dependencies—fix broken bindings strictly on the consumer side.

---

## Step 4: Verify Calculation Consistency, Consumer Routes & Non-Regression

Before editing, distinguish defects already present from a failure the revision could introduce. Save the selected provider, exact flows, quantities, and version locks for an affected use and for a healthy neighboring use (including joint outputs and any resulting process). Compare the same consumers after staging the revision.

Inspect `.venv/bin/tiangong-lci-tools impact-probe staging --json` → `dependencies`:
- It separates proposed exchanges, visible direct consumers, default routes, explicit model bindings, and omitted items.
- A changed description alone cannot demonstrate a route correction, and introducing a new supplier may leave an old explicit consumer binding intact.
- Inspect ambiguous choices, missing units, omitted consumers, and broken links separately. For every claimed repair, record the changed physical result alongside an original healthy use that remains supported, and report path/route changes separately from numerical LCIA shifts.

- **`@tiangong-lca/cli@0.4.6` / SDK `0.9.0` & `CLI #425` check**: `@tiangong-lca/cli@0.4.6` and `tiangong-lci-tools closure` now enforce parameterless `meanAmount == resultingAmount` (`exchange-amount-divergence`) and required Process `referenceToCommissioner`. Still verify both fields explicitly against physical derivations rather than trusting a clean validator exit alone.
- **Report calculation evidence along four distinct axes**: Keep (1) input completeness, (2) numerical solvability, (3) scientific reasonableness, and (4) comparability gaps separated—numerical solvability alone never proves scientific validity or comparability.
- **Downstream LCIA shift interpretation**: A downstream LCIA shift measured by `impact-probe` after maintenance is expected when correcting an identified upstream defect, whereas unexpected regressions on healthy unrelated consumers indicate broken interface contracts or misbound revisions.

```sh
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools impact-probe staging --json
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
.venv/bin/lci-ws evidence verify --json
.venv/bin/lci-ws validate staging --json
```

See also [Industrial Process Physics & TIDAS Hygiene](../lci-scientific-modeling/references/industrial-calculations.md), [lifecycleinventory-review](../lifecycleinventory-review/SKILL.md), [lifecyclemodel-automated-builder](../lifecyclemodel-automated-builder/SKILL.md), [lifecyclemodel-resulting-process-builder](../lifecyclemodel-resulting-process-builder/SKILL.md), and [PRINCIPLES_AND_DATA_RULES.md](../../../docs/PRINCIPLES_AND_DATA_RULES.md).
