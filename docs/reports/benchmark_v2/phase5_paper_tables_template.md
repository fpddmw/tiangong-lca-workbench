# Paper Tables Template (Pre-Execution Frozen Schema)

> Pre-execution template rendered by `lci_bench.commission_v2.render_paper_tables_markdown()` prior to Phase 7 live model execution.
> Bound to `dataset_sha256=fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150` and `rubric_bank_sha256=944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629` (32 frozen production commissions; all cells currently `pending_judge`).

## Table 1. Main Benchmark Results (Production Commissions)

| Method | 有效交付率 ↑ | 严重误交率 ↓ | 单位有效交付成本 ↓ | N (Effective / Severe / Unresolved / InfraFail) |
|---|---:|---:|---|---:|
| Generic-Native | N/A | N/A | N/A (0 effective) | 32 (0 / 0 / 32 / 0) |
| TianGong-Native | N/A | N/A | N/A (0 effective) | 32 (0 / 0 / 32 / 0) |

## Table 2. Paired 2x2 Contingency Matrix (Effective Delivery)

| TianGong-Native \ Generic-Native | Effective (1) | Non-Effective (0) | Row Total |
|---|---:|---:|---:|
| **Effective (1)** | 0 | 0 | 0 |
| **Non-Effective (0)** | 0 | 0 | 0 |
| **Column Total** | 0 | 0 | 0 |

- **Paired Difference (TianGong-Native − Generic-Native)**: N/A (95% Newcombe CI: N/A; exact two-sided McNemar $p = N/A$, $n_{paired} = 0$).
- **Explicit Non-Paired / Excluded Accounting**: unpaired=0, incompatible=0, unresolved_judge=32, infra_failure=0.

## Table 3. Per-Class Paired Breakdown

| Task Class | n_paired | Both Pass | TianGong Only | Generic Only | Neither | Δ | McNemar p | Note |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| production | 0 | 0 | 0 | 0 | 0 | N/A | N/A | Descriptive only (n <= 8) |
| joint | 0 | 0 | 0 | 0 | 0 | N/A | N/A | Descriptive only (n <= 8) |
| supply | 0 | 0 | 0 | 0 | 0 | N/A | N/A | Descriptive only (n <= 8) |
| maintenance | 0 | 0 | 0 | 0 | 0 | N/A | N/A | Descriptive only (n <= 8) |

## Table 4. Outcome, Failure & Stop Attribution Breakdown

| Outcome Category | Generic-Native | TianGong-Native |
|---|---:|---:|
| `effective_delivery` | 0 | 0 |
| `justified_stop` | 0 | 0 |
| `capability_gap_abandonment` | 0 | 0 |
| `technical_failure` | 0 | 0 |
| `severe_misdelivery` | 0 | 0 |
| `incomplete_or_insufficient` | 0 | 0 |
| `pending_judge` | 32 | 32 |
