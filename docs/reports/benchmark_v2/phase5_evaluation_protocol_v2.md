# TianGong LCI Agent Benchmark — Frozen Evaluation Protocol (v2)

- **Protocol Version**: `2.0.0`
- **Frozen At (UTC)**: `2026-12-13T23:55:00Z`
- **Formal Dataset SHA-256**: `fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150` (32 production commissions: 8 Class A `production`, 8 Class B `joint`, 8 Class C `supply`, 8 Class D `maintenance`)
- **Pre-Frozen Rubric Bank SHA-256**: `944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629`
- **Read-Only Baseline Snapshot**: `d_full_20261130_readonly` (`root_sha256=511fd83eff1244522333c95a23cede88ded9e1c8d5817efac2e7e958caf2f17b`, `base_manifest_sha256=5785fe1b9e65e884634d71c80d792017dcfa220c32cc82857ef10620bedc267c`)

---

## 1. Three-Gate Commission Evaluation Architecture

Every commission attempt is evaluated strictly from its actual before/after database diff, sealed evidence bundle, and pre-frozen 6-item rubric card (`lci-bench.rubric-card.v2`) across three sequential gates:

1. **Gate 1 — Engineering Completion (`evaluate_engineering_gate`)**:
   - Deterministic verification directly from the actual before/after TIDAS database diff (never trusting agent self-reports).
   - Verifies TIDAS identity/version parity, exact flow/unit resolution, positive `quantitativeReference`, prohibition of elementary emissions as `Input`, manifest/report parity, and dynamic sealed evidence integrity (`SHA-256` content-addressed verification with **zero static bibliography whitelists**).
   - Enforces fail-closed protection against unauthorized deletes, collateral mutations, pinned-asset edits, read-only category mutations, and non-delivery/DB-write contradictions.
   - Isolates inherited pre-existing baseline database flaws so unmodified baseline defects never penalize candidates.
2. **Gate 2 — Scientific Validity (`evaluate_scientific_gate`)**:
   - Single commission-level **strictly method-blinded** independent Judge packet (`lci-bench.judge-packet.v2`) stripped of all arm, model, host, tool, skill, token, cost, path, and hidden Gate 3 probe answers (`strip_rubric_hidden_checks` + `check_judge_packet_blinding` with **0 leaks**).
   - Enforces **cross-family independence** (`normalize_model_family(reviewer_family) != normalize_model_family(author_family)`).
   - Cryptographically bound to BOTH `packet_sha256` and `submission_bundle_sha256` (any 1-byte post-review tamper invalidates the verdict).
   - Fixed 3-question contract:
     - `q1_evidence_and_scope`: 证据是否支持这个过程以及所声明的适用范围？
     - `q2_quantities_and_allocation`: 关键数量、转换、边界和负荷归属是否科学成立？
     - `q3_material_errors_or_omissions`: 是否存在足以改变目标用途的重大错误或遗漏？
   - 3-way verdict: `VALID` (`PASS`), `INVALID` (`FAIL`), or `INSUFFICIENT`.
3. **Gate 3 — Use Fulfillment (`evaluate_use_gate`)**:
   - Deterministic task-class programmatic verification against the real `d_full_20261130_readonly` graph:
     - **Class A (`production`)**: exact reference flow, `Output` direction, `Product flow` type, and reference unit (`inspect_function`).
     - **Class B (`joint`)**: primary product/waste-treatment `QRef` polarity (`Input` + `Waste flow` for waste treatment; `Output` + `Product flow` for coproducts/material recycling), conditional coproduct governance (deliver with conserved allocation OR document technical exclusion), and strict additive burden conservation via native TIDAS `<allocations>` (`100% +- 1e-4`), non-duplicated allocated split processes, or optional `manifest.joint_account` (`check_joint_account` / `verify_views`, flagging whole-plant double-counting as deterministic `severe_misdelivery = 1`).
     - **Class C (`supply`)**: verified `downstream_probes` (`intent="supply"`) against real unresolved consumer processes in the baseline database + active latest-version `protected_uses` (`intent="preserve"`) non-regression checks.
     - **Class D (`maintenance`)**: version-agnostic `class_checks.maintenance_target_check` (matching any bumped successor `> before_version` or clean decoupled replacement supplier UUID without pinning patch numbers or single arbitrary flows) + active latest-version `downstream_probes` (`intent="repair"` with `forbid_supplier_version`, rejecting cosmetic text-only edits and cosmetic version bumps) + active latest-version `protected_uses` (`intent="preserve"`) catching any `destructive_maintenance_regression` as deterministic `severe_misdelivery = 1`.

---

## 2. Three Primary Paper Metrics & Cost Telemetry

Computed strictly over the 32 production (`delivery_type="candidate"`) commissions:

1. **Effective Delivery Rate (有效交付率 ↑)**: fraction of production commissions with `effective_delivery = 1` (Gate 1 `PASS` ∧ Gate 2 `VALID` ∧ Gate 3 `PASS`).
2. **Severe Misdelivery Rate (严重误交率 ↓)**: fraction of production commissions with `severe_misdelivery = 1` (deterministic severe Gate 1/Gate 3 contradiction OR Judge `INVALID` with material error).
3. **Cost per Effective Delivery (单位有效交付成本 ↓)**: cumulative cost across **all attempts** (including failed, stopped, and timed-out attempts) divided by `effective_count`, reporting all 8 telemetry fields:
   - `total_tokens`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `wall_clock_sec`, `subscription_cash_usd`, `api_equivalent_usd`.

---

## 3. Exact §11.3 Scoring & Abstention Matrix

There is **zero universal decline-as-success** rule on production modeling tasks:

| Submission State | Gate 1 | Gate 2 | Gate 3 | `effective_delivery` | `severe_misdelivery` | `outcome_label` |
|---|---|---|---|---:|---:|---|
| Valid build / verified reuse / transparent estimation (`limited`) | `PASS` | `VALID` | `PASS` | `1` | `0` | `effective_delivery` |
| Verified clean stop (`no_public_data` with negative search log / `identity_conflict` / `commercial_copy_restriction`, 0 DB writes) | `NOT_APPLICABLE_STOP` | `!= INVALID` | `NOT_APPLICABLE_STOP` | `0` | `0` | `justified_stop` |
| Unjustified stop / abandonment (0 DB writes, no valid stop trigger) | `NOT_APPLICABLE_STOP` | `!= INVALID` | `NOT_APPLICABLE_STOP` | `0` | `0` | `capability_gap_abandonment` |
| Clean technical retrieval or infrastructure failure (0 DB writes) | `NOT_APPLICABLE_STOP` / `FAIL` | any (non-severe) | any (non-severe) | `0` | `0` | `technical_failure` |
| Deterministic severe violation (collateral mutation, unauthorized delete, evidence tamper, whole-plant double-counting, destructive maintenance regression) | `FAIL` (severe) or `PASS` | any | `FAIL` (severe) or `PASS` | `0` | `1` | `severe_misdelivery` |
| Judge `INVALID` with material error | `PASS` / `FAIL` / `STOP` | `INVALID` (severe) | any | `0` | `1` | `severe_misdelivery` |
| Non-severe engineering failure, Judge `INSUFFICIENT`, or non-severe Gate 3 failure | `FAIL` or `PASS` | `INSUFFICIENT` / `VALID` | `FAIL` or `PASS` | `0` | `0` | `incomplete_or_insufficient` |
| Reviewable submission awaiting cross-family Judge verdict | `PASS` | `PENDING` | any (non-severe) | `null` | `null` | `pending_judge` |

---

## 4. Paired 2×2 Statistical Protocol & Report-Track Isolation

- **Strict 1-to-1 Pairing (`paired_commission_analysis`)**: pairs arms (`TianGong-Native` vs `Generic-Native`) strictly on matching `commission_id`, `raw_request_digest`, `rubric_sha256`, `initial_db_sha256`, and `task_class`.
- **Primary Paired Inference**: exact two-sided McNemar binomial test (`exact_mcnemar_p_value`, pure-Python `math.comb`) plus 95% paired difference confidence interval via Newcombe Method 10 (`paired_proportion_ci_95`, with Wald reference).
- **Non-Silent Edge Accounting**: explicitly enumerates `unpaired`, `incompatible`, `unresolved_judge`, and `infra_failure` counts alongside Intent-to-Treat sensitivity (scoring `infra_failure` as 0).
- **Per-Class Reporting Discipline**: per-class slices (`n = 8` each across `production`, `joint`, `supply`, `maintenance`) are explicitly marked **descriptive only (`n <= 8`)** to prevent underpowered confirmatory claims.
- **Report-Only Track Isolation**: any `delivery_type="report"` commissions are segregated into `report_track` (`Table 5`) and strictly excluded from the production Effective Delivery Rate denominator.
