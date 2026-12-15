# Phase 6 Track C — Judge Calibration & Human Agreement Report

- **Schema**: `lci-bench.human-agreement-report.v2`
- **Human Expert Co-Sign Status**: **`PENDING_HUMAN_COSIGN`**
- **Blinded Human Review Sheet**: `runs/benchmark_v2/phase6/calibration_16/human_calibration_sheet.md` (`sha256=b5298a86b7f3e95962aa4e407f666c5fddf1db3259e37457f6297dcf76ba0bdc`)

## 1. Automated Engineered-Reference Calibration Summary (`N = 16`)

> **Honest Attribution Notice**: The metrics below evaluate the live blinded Seatbelt Judge against pre-specified engineered reference labels (`reference_labels_private.json`), NOT fabricated human labels.

| Metric | Value |
|---|---|
| Reference Exact Agreement | `16/16` (`100.0%`) |
| Exact Clopper-Pearson 95% CI | `[79.4%, 100.0%]` |
| Wilson Score 95% CI | `[80.6%, 100.0%]` |
| 3-Class Cohen's $\kappa$ (`VALID`/`INVALID`/`INSUFFICIENT`) | `1.0000` |
| Severe Error False Passes (Stratum 3 -> `VALID`) | `0/4` |
| Severe Error Detection Rate (Stratum 3 -> `INVALID`) | `100.0%` |
| Representation Fairness (Stratum 2 -> `VALID`) | `4/4` (`ok=True`) |
| Stratum 4 Clean Separation | `no_false_valid=True`, `no_false_severe=True` |

## 2. Independent Human Domain-Expert Agreement Status

- **Status**: `PENDING_HUMAN_COSIGN`
- **Completed Independent Human Reviews**: `0/16`
- **Expected Signed Submission File**: `runs/benchmark_v2/phase6/calibration_16/human_expert_cosign.json`
- **Note**: No human labels have been auto-generated or fabricated. Independent domain-expert review on the strictly blinded human_calibration_sheet.md (BLIND-01..BLIND-16) is required to transition G7 from PASS_PENDING_HUMAN_COSIGN to SIGNED PASS.

## 3. Methodological & Statistical Uncertainty Caveats

- Small-sample engineering gate (N=16): Even at 16/16 (100.0%), the exact Clopper-Pearson 95% confidence interval spans [79.4%, 100.0%] (Wilson 95% CI: [80.6%, 100.0%]). This calibration suite is designed strictly as a pre-release engineering smoke/safety gate (G7) to rule out severe miscalibration, blinding leaks, severe-error false passes, and representation bias.
- Engineered reference vs independent human agreement: The automated metrics above compare the live blinded Judge against pre-specified engineered reference labels (reference_labels_private.json). They are explicitly NOT reported as independent human-expert inter-rater agreement.
- Formal paper human-judge agreement reporting: In Phase 7, the frozen experiment protocol locks a stratified 20% random human audit (7/32 formal commissions = 14 paired runs) PLUS 100% mandatory independent human review of every severe_misdelivery and disputed case; actual human-vs-Judge agreement and kappa on real formal runs will be reported directly in the paper.
