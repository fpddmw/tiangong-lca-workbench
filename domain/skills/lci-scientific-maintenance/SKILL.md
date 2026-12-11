---
name: lci-scientific-maintenance
description: Conduct scientific review, defect diagnosis, non-destructive lifecycle revision, and consumer non-regression maintenance on LCI datasets. Use when inspecting frozen artifacts, auditing database health, repairing existing Flow/Process/Model assets, verifying single active version lines, or running impact-probe checks.
---

# Scientific Review, Lifecycle Versioning & Non-Regression Maintenance Workflow

> Front-door scientific workflow for dataset review, defect triage, lifecycle revision, and non-regression maintenance (`lifecycleinventory-review`, `lifecyclemodel-automated-builder`, `lifecyclemodel-resulting-process-builder`, and independent artifact audits).

---

## Step 1: Trace Dependencies & Inspect Against Evidence and Declared Use

Inspect incoming references, candidate projections, and affected downstream consumers before proposing any edit:

```sh
.venv/bin/tiangong-lci-tools db trace-refs --kind <kind> --uuid <UUID> --version <VER>
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools impact-probe staging --json
```

Inspect candidate datasets strictly against primary `[Page N]` evidence, current database state, and the **declared intended application** across four axes:
1. **Functional unit, boundary & `QRef` alignment**: denominator, reference Flow/property/unit, `exchangeDirection`, system boundary, allocation, and no internal-recycle double counting;
2. **Physical conservation & magnitude plausibility**: dry/wet/moisture mass balance, stoichiometry, carbon-reductant direct `CO₂`, yield, and unit/order-of-magnitude consistency (**interpret residuals by source precision, denominator, and intended use—never invent an arbitrary uniform `%` pass/fail cutoff**);
3. **Hard guardrails**: EF 3.1 protected families untouched, net-new versions at `01.01.000`, emission `Elementary flow` never set as `Input`, unit dimensionality coherence, no banned/poisoned placeholder flows (`flow-guardrails.json`);
4. **Primary evidence traceability**: every material parameter, scaling factor, and proxy disclosed with verifiable `[Page N]` or public-standard provenance.

---

## Step 2: Classify Defects Strictly & Control Audit Depth

- **Separate `Blocking` vs `Advisory` strictly by materiality to intended use**:
  - `Blocking` covers wrong reference basis/direction, unclosed physical/stoichiometric/carbon balances, misbound suppliers presented with false geography/grade, admission violations, broken Model scaling, orphan net-new leaf flows, or omitted/erroneous trace flows with high characterization amplification (high GWP/toxicity or comparison-critical boundaries).
  - `Advisory` covers wording polish, secondary metadata, or properly disclosed `TG-DATA-DEFAULTS` P1–P3 limitations that do not invalidate the declared use.
- **Depth proportional to consequence**: audit foreground main chains, shared suppliers/models, fossil/process emissions, and CF-amplified trace flows deeply; verify routine low-impact secondary leaves for identity, unit, direction, order of magnitude, and hard redlines without chasing unproductive deep trees.
- **Impact-scoped re-review**: after targeted revision, re-verify ONLY affected quantities, updated comments, and coupled downstream conclusions, reusing unchanged valid physical audits.

---

## Step 3: Perform Non-Destructive, Synchronized Lifecycle Revisions

- **Never mask defects or overclaim fixes**: When revising existing data, **never** hide an unresolved defect by minting a new UUID, cloning another version, or deleting real exchanges, and never relabel an unverified legacy error as an "estimate". An unchanged verified object should report its audited status cleanly rather than falsely claiming a mutation.
- **Tool glitches ≠ scientific invalidity**: Missing optional attachments, older source years, missing characterization factors, transient validation tool bugs, or not-yet-found suppliers do not themselves prove a dataset scientifically invalid—diagnose explicitly and preserve valid partial coverage.
- **Lifecycle states (`0` / `20` / `100`) & Single Active Line**:
  - `state=0`: editable draft—revise in place with fixed UUID/version unless replacing `state=100`.
  - `state=20`: under review—never mutate or clone around it until returned to `0`.
  - `state=100`: published baseline—scientific revisions require a clean successor (`01.01.001`) citing `common:referenceToPrecedingDataSetVersion`. **Never** promote an unverified `state=0` draft over a healthy `state=100` baseline, and exclude superseded older drafts (`ed_ver < max_st100`) from maintenance churn. (Same-version technical corrections on `state=100` require explicit pre-authorized diff scope with unchanged scientific meaning and preserved before/after payload hashes.)
- **Full post-edit synchronization & single-source derivation**: Whenever any quantity, unit, direction, or reference denominator changes, recompute all derived exchanges/totals AND rewrite all affected bilingual narrative/comment paragraphs and dependent Model links completely so prose never retains stale pre-edit numbers. Where exchanges are derived quantitatively, generate exchange amounts and bilingual descriptions from the **same calculation expression/script** to guarantee zero arithmetic-prose drift.
- **Model & resulting Process coupling**: Derived resulting-Process exchanges must be regenerated from the `LifecycleModel` (never hand-patched independently of Model coefficients/instances), verifying both JSON references and `model_id + model_version` group identity.
- **Protected Reference Families (EF 3.1)**: Treat protected `uuid@version` families as strictly read-only dependencies (fix broken bindings on the consumer side).

---

## Step 4: Verify Calculation Consistency & Non-Regression

- **Known CLI validation caveat (`CLI #425`)**: Current `0.4.x` validators can miss parameterless `meanAmount` vs `resultingAmount` inconsistencies—always check both fields explicitly against physical derivations rather than trusting a clean validator exit alone.
- **Report calculation evidence along four distinct axes**: Keep (1) input completeness, (2) numerical solvability, (3) scientific reasonableness, and (4) comparability gaps separated—numerical solvability alone never proves scientific validity or comparability.
- **Downstream LCIA shift interpretation**: A downstream LCIA shift measured by `.venv/bin/tiangong-lci-tools impact-probe staging --json` after maintenance is expected when correcting an identified upstream defect, whereas regressions on healthy unrelated consumers indicate broken interface contracts or misbound revisions.

```sh
.venv/bin/tiangong-lci-tools closure staging --json
.venv/bin/tiangong-lci-tools projection staging --json
.venv/bin/tiangong-lci-tools impact-probe staging --json
.venv/bin/tiangong-lca dataset process validate --input staging/processes/<FILE>.json --checks schema,business,references --json
```

See also [Industrial Process Physics & TIDAS Hygiene](../lci-scientific-modeling/references/industrial-calculations.md), [lifecycleinventory-review](../lifecycleinventory-review/SKILL.md), [lifecyclemodel-automated-builder](../lifecyclemodel-automated-builder/SKILL.md), and [lifecyclemodel-resulting-process-builder](../lifecyclemodel-resulting-process-builder/SKILL.md).
