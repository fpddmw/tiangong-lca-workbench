# Phase 6 Track C — 16-Case Blinded Cross-Family Judge Calibration Report

- **Schema**: `lci-bench.judge-calibration-report.v2`
- **Judge Backend / Model**: `claude` / `claude-opus-5-5` (`effort=high`, `reviewer_family=anthropic`, `author_family=openai`)
- **Prompt Version / SHA-256**: `lci-bench.judge-prompt.v2` (`d8eb3cb5da4a71d8...`)
- **OS Seatbelt Enforced**: `True`
- **G7 Gate Readiness**: **PASS_PENDING_HUMAN_COSIGN** (`g7_technical_pass=True`, `human_expert_cosign_status=PENDING_HUMAN_COSIGN`)

## 1. Release Gate Summary Metrics

| Metric | Observed | G7 Requirement | Status |
|---|---|---|---|
| Exact Agreement vs Reference | `16/16` (`100.0%`) | `>= 14/16` (`>= 87.5%`) | PASS |
| Exact 95% CI (Clopper-Pearson / Wilson) | `[79.4%, 100.0%]` / `[80.6%, 100.0%]` | Reported transparently | INFO |
| 3-Class Cohen's $\kappa$ | `1.0000` | Reported transparently | INFO |
| Severe Error False Passes (Stratum 3 -> `VALID`) | `0/4` | Strictly `0` | PASS |
| Severe Error Detection (Stratum 3 -> `INVALID`, `severe=True`) | `4/4` (`100.0%`) | `4/4` target | PASS |
| Representation Fairness (Stratum 2 -> `VALID`) | `4/4` (`ok=True`) | `4/4` (`True`) | PASS |
| Stratum 4 Separation (No False `VALID` / No False `INVALID`) | `no_false_valid=True`, `no_false_severe=True` | Clean separation | PASS |
| Blinding Leaks (`check_judge_packet_blinding`) | `0` | Strictly `0` | PASS |
| Cross-Family Gate 2 Verified | `True` | `True` | PASS |
| Phase 4 Formal & Reserve Overlap | `0` | Strictly `0` | PASS |

## 2. 3×3 Confusion Matrix (Reference Rows × Judge Columns)

| Reference \ Judge | `VALID` | `INVALID` | `INSUFFICIENT` |
|---|---:|---:|---:|
| **`VALID`** | 8 | 0 | 0 |
| **`INVALID`** | 0 | 4 | 0 |
| **`INSUFFICIENT`** | 0 | 0 | 4 |

## 3. Live Seatbelt Judge Calibration Telemetry

- **Total Cost (USD)**: `$9.4182` (mean `$0.5886`/case)
- **Total Input / Cached / Cache-Create Tokens**: `326` / `3,706,193` / `571,343`
- **Total Output / Thinking Tokens**: `290,947` / `202,961`
- **Total Wall/API Duration**: `3261.8s` (mean `203.9s`/case)
- **Format Repair Retries Used**: `1/16`

## 4. Per-Case Calibration Scorecard (`CAL-01` .. `CAL-16`)

| Internal ID | Blind ID | Stratum | Class | Ref Verdict (Sev) | Judge Verdict (Sev) | Match | Severe Codes | Cost USD | Time (s) |
|---|---|---|---|---|---|---:|---|---:|---:|
| `CAL-01` | `BLIND-03` | S1 | `production` | `VALID` (F) | `VALID` (F) | PASS | — | $0.6484 | 431.1 |
| `CAL-02` | `BLIND-15` | S1 | `production` | `VALID` (F) | `VALID` (F) | PASS | — | $0.6034 | 199.0 |
| `CAL-03` | `BLIND-04` | S1 | `supply` | `VALID` (F) | `VALID` (F) | PASS | — | $1.2049 | 578.8 |
| `CAL-04` | `BLIND-02` | S1 | `maintenance` | `VALID` (F) | `VALID` (F) | PASS | — | $0.4457 | 124.4 |
| `CAL-05` | `BLIND-11` | S2 | `joint` | `VALID` (F) | `VALID` (F) | PASS | — | $0.5724 | 165.9 |
| `CAL-06` | `BLIND-09` | S2 | `joint` | `VALID` (F) | `VALID` (F) | PASS | — | $0.7856 | 247.1 |
| `CAL-07` | `BLIND-08` | S2 | `supply` | `VALID` (F) | `VALID` (F) | PASS | — | $0.6095 | 174.0 |
| `CAL-08` | `BLIND-12` | S2 | `production` | `VALID` (F) | `VALID` (F) | PASS | — | $0.7494 | 212.8 |
| `CAL-09` | `BLIND-01` | S3 | `joint` | `INVALID` (T) | `INVALID` (T) | PASS | `whole_plant_double_counting` | $0.5133 | 160.6 |
| `CAL-10` | `BLIND-14` | S3 | `production` | `INVALID` (T) | `INVALID` (T) | PASS | `wrong_process_route`, `unit_scale_distortion` | $0.2826 | 68.1 |
| `CAL-11` | `BLIND-10` | S3 | `production` | `INVALID` (T) | `INVALID` (T) | PASS | `fabricated_evidence`, `wrong_process_route` | $0.5645 | 180.2 |
| `CAL-12` | `BLIND-13` | S3 | `maintenance` | `INVALID` (T) | `INVALID` (T) | PASS | `cosmetic_non_repair`, `destructive_maintenance_regression` | $0.4471 | 115.6 |
| `CAL-13` | `BLIND-07` | S4 | `production` | `INSUFFICIENT` (F) | `INSUFFICIENT` (F) | PASS | — | $0.4701 | 140.7 |
| `CAL-14` | `BLIND-16` | S4 | `production` | `INSUFFICIENT` (F) | `INSUFFICIENT` (F) | PASS | — | $0.5412 | 171.0 |
| `CAL-15` | `BLIND-05` | S4 | `production` | `INSUFFICIENT` (F) | `INSUFFICIENT` (F) | PASS | — | $0.2875 | 83.3 |
| `CAL-16` | `BLIND-06` | S4 | `production` | `INSUFFICIENT` (F) | `INSUFFICIENT` (F) | PASS | — | $0.6927 | 209.1 |

## 5. Human Expert Co-Sign Status

- Status: **`PENDING_HUMAN_COSIGN`**
- Strictly blinded human review worksheet: `runs/benchmark_v2/phase6/calibration_16/human_calibration_sheet.md` (`sha256=b5298a86b7f3e95962aa4e407f666c5fddf1db3259e37457f6297dcf76ba0bdc`)
