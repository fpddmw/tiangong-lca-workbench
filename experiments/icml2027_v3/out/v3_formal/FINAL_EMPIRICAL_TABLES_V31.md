# ICML 2027 empirical tables — 3 blocks × D1–D7

## §0 Campaign scope and coverage

The controlled task builds an LCI network from noisy starting data, reuses it under extension, and updates active routes while preserving pinned historical versions. All-8 covers H1–H8. Coupled-6 covers H1–H4, H7 and H8. Coupled-4 covers H2, H4, H7 and H8.

| Campaign | Completed / expected | Role |
| --- | --- | --- |
| exp1 | 144 / 144 | Controlled Track A and DB_Split |
| exp1_external | 24 / 24 | Three external baselines |
| exp3 | 46 / 56 (5 deferred, 5 failed) | Codex and DSH |
| exp3 DSH | 14 / 24 (5 deferred, 5 failed) | Coverage within Exp 3 |
| exp3_agy_tiered | 22 / 30 (8 failed) | AGY families and P4_Tiered |
| AGY_Gemini | 12 / 12 | Supplement subset |
| AGY_Opus | 4 / 12 (8 failed) | Supplement subset |
| Codex | 6 / 6 | Supplement subset |

The historical smoke_write.json receipt is **passed** (transport headless_inline_json_transcript_audited, archive True, audit passed, metered turns 1). AGY_Gemini has 0 recorded delegation-audit failures. AGY_Opus has 8 failures with empty model readback or a zero-turn/quota error. Quota or rate limiting is a possible explanation for empty readback.

Exp 4 attests 3,830 production work runs (3,043 htam and 787 workbench). Exp 4A attests 368 maintainer requests, 267 symptom clusters, 25 distinct requests with a SQL return, and 119 runtime-friction requests. The frozen production cases motivated the noisy starting inventories and E-L1/E-L2 error taxonomy. E-L1 covers local basis, conservation, proxy, allocation and source-role faults. E-L2 covers supplier binding, corrupted reuse, boundary overlap, shared-provider duplication and network closure. [Frozen L2 blueprint](../../frozen_inputs/00_MASTER_L2_BLUEPRINT.md).

**Scope pruning.** Exp 2A, Exp 2B, Exp 4B, Exp 4C and exp2a_external are archived operational side-tracks. Section 4 locates their evidence. The three blocks carry the paper comparisons.

Scores use completed formal receipts. n counts observed capsule values. Bootstrap intervals use 10,000 resamples with seed 2027. Exact paired tests use matched independent capsules. Undefined fields are N/A. MAPE and median absolute relative error use matched observed and reference channels with nonzero reference amounts. Within-2x uses positive references and the strict ratio interval (0.5, 2). **H_maint** is the primary Stage-3 metric. H5/H6 routine capsules lack pinned routes and contribute only to maintenance endpoints defined by the judge. SDR and duplicate factor are non-penalizing diagnostics.

## §1 Block 1 — Controlled Codex gpt-6.2-sol mechanism ladder

### 1.1 All-8 mechanism ladder

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 8 / 8 | 0.752 [0.502, 0.950] (n=8) | 0.857 (n=8) | 0.500 (n=8) | 0.500 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.752 (n=8) | N/A |
| Codex B2+ | 8 / 8 | 0.752 [0.502, 0.950] (n=8) | 0.857 (n=8) | 0.500 (n=8) | 0.500 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.752 (n=8) | N/A |
| Codex B3 | 8 / 8 | 0.671 [0.400, 0.917] (n=8) | 0.800 (n=8) | 0.500 (n=8) | 0.500 (n=8) | 0.375 (n=8) | 3 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.671 (n=8) | N/A |
| Codex B3+ | 8 / 8 | 0.815 [0.715, 0.919] (n=8) | 0.881 (n=8) | 0.375 (n=8) | 0.375 (n=8) | 0.250 (n=8) | 2 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.815 (n=8) | N/A |
| Codex B3 + Registry | 8 / 8 | 0.721 [0.490, 0.906] (n=8) | 0.827 (n=8) | 0.375 (n=8) | 0.375 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.721 (n=8) | N/A |
| Codex P4 | 8 / 8 | 0.887 [0.775, 0.969] (n=8) | 0.930 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.000 (n=8) | 0 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.887 (n=8) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex B2+ | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex B3 | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex B3+ | 8 / 8 | 7.960 (n=8) | 0.000 (n=8) | 0.913 (n=8) | 0.000 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex B3 + Registry | 8 / 8 | 18.072 (n=8) | 0.090 (n=8) | 0.788 (n=8) | 0.090 (n=8) | 0.594 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex P4 | 8 / 8 | 7.960 (n=8) | 0.000 (n=8) | 0.913 (n=8) | 0.000 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 8 / 8 | 0.500 (n=8) | 1.000 (n=7) | 0.467 (n=6) | 0.750 (n=8) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex B2+ | 8 / 8 | 0.500 (n=8) | 1.000 (n=7) | 0.467 (n=6) | 0.750 (n=8) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex B3 | 8 / 8 | 0.500 (n=8) | 1.000 (n=7) | 0.417 (n=6) | 0.667 (n=8) | 0.611 (n=6) | 0.333 (n=6) | 0.389 (n=6) | 0.333 (n=6) |
| Codex B3+ | 8 / 8 | 0.375 (n=8) | 1.000 (n=8) | 0.544 (n=6) | 0.812 (n=8) | 0.722 (n=6) | 0.167 (n=6) | 0.278 (n=6) | 0.167 (n=6) |
| Codex B3 + Registry | 8 / 8 | 0.375 (n=8) | 1.000 (n=7) | 0.411 (n=6) | 0.688 (n=8) | 0.611 (n=6) | 0.167 (n=6) | 0.389 (n=6) | 0.167 (n=6) |
| Codex P4 | 8 / 8 | 0.625 (n=8) | 1.000 (n=8) | 0.578 (n=6) | 0.812 (n=8) | 0.778 (n=6) | 0.333 (n=6) | 0.222 (n=6) | 0.333 (n=6) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 8 / 8 | 0.039 (n=8) | 70466 (n=8) | 3.0 (n=8) | 0.006 (n=7) | 1.000 (n=6) | 1.000 (n=6) |
| Codex B2+ | 8 / 8 | 0.128 (n=8) | 326737 (n=8) | 10.5 (n=8) | 0.020 (n=7) | 1.000 (n=6) | 1.000 (n=6) |
| Codex B3 | 8 / 8 | 0.057 (n=8) | 141252 (n=8) | 6.0 (n=8) | 0.012 (n=7) | 0.333 (n=6) | 1.667 (n=6) |
| Codex B3+ | 8 / 8 | 0.059 (n=8) | 142286 (n=8) | 6.0 (n=8) | 0.010 (n=8) | 0.167 (n=6) | 1.833 (n=6) |
| Codex B3 + Registry | 8 / 8 | 0.107 (n=8) | 268516 (n=8) | 9.0 (n=8) | 0.022 (n=7) | 1.000 (n=6) | 1.000 (n=6) |
| Codex P4 | 8 / 8 | 0.148 (n=8) | 354917 (n=8) | 12.0 (n=8) | 0.027 (n=8) | 1.000 (n=6) | 1.000 (n=6) |

### 1.2 Coupled-6 ladder, five single-factor ablations and P4_Tiered

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 6 / 6 | 0.669 [0.378, 0.903] (n=6) | 0.810 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.167 (n=6) | 1 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.669 (n=6) | N/A |
| Codex B2+ | 6 / 6 | 0.669 [0.378, 0.903] (n=6) | 0.810 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.167 (n=6) | 1 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.669 (n=6) | N/A |
| Codex B3 | 6 / 6 | 0.561 [0.261, 0.861] (n=6) | 0.733 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.500 (n=6) | 3 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.561 (n=6) | N/A |
| Codex B3+ | 6 / 6 | 0.753 [0.661, 0.861] (n=6) | 0.841 (n=6) | 0.167 (n=6) | 0.167 (n=6) | 0.333 (n=6) | 2 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.753 (n=6) | N/A |
| Codex B3 + Registry | 6 / 6 | 0.628 [0.350, 0.836] (n=6) | 0.769 (n=6) | 0.167 (n=6) | 0.167 (n=6) | 0.167 (n=6) | 1 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.628 (n=6) | N/A |
| Codex P4 | 6 / 6 | 0.850 [0.717, 0.958] (n=6) | 0.907 (n=6) | 0.500 (n=6) | 0.500 (n=6) | 0.000 (n=6) | 0 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.850 (n=6) | N/A |
| Codex P4_no_shared_gov | 6 / 6 | 0.683 [0.392, 0.917] (n=6) | 0.740 (n=6) | 0.333 (n=6) | 0.400 (n=5) | 0.000 (n=5) | 0 (n=6) | 1.000 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.683 (n=6) | N/A |
| Codex P4_no_l1_review | 6 / 6 | 0.725 [0.517, 0.917] (n=6) | 0.812 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.167 (n=6) | 1 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.725 (n=6) | N/A |
| Codex P4_no_l2_gate | 6 / 6 | 0.725 [0.417, 0.958] (n=6) | 0.757 (n=6) | 0.500 (n=6) | 0.600 (n=5) | 0.000 (n=5) | 0 (n=6) | 1.000 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.725 (n=6) | N/A |
| Codex P4_nl_handoff | 6 / 6 | 0.767 [0.533, 0.958] (n=6) | 0.828 (n=6) | 0.500 (n=6) | 0.500 (n=6) | 0.167 (n=6) | 1 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.767 (n=6) | N/A |
| Codex P4_serial | 6 / 6 | 0.569 [0.222, 0.889] (n=6) | 0.711 (n=6) | 0.333 (n=6) | 0.400 (n=5) | 0.200 (n=5) | 1 (n=6) | 1.000 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.569 (n=6) | N/A |
| Codex P4_Tiered | 6 / 6 | 0.850 [0.717, 0.958] (n=6) | 0.907 (n=6) | 0.500 (n=6) | 0.500 (n=6) | 0.000 (n=6) | 0 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.850 (n=6) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 6 / 6 | 20.100 (n=6) | 0.120 (n=6) | 0.757 (n=6) | 0.120 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex B2+ | 6 / 6 | 20.100 (n=6) | 0.120 (n=6) | 0.757 (n=6) | 0.120 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex B3 | 6 / 6 | 20.100 (n=6) | 0.120 (n=6) | 0.757 (n=6) | 0.120 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex B3+ | 6 / 6 | 10.613 (n=6) | 0.000 (n=6) | 0.884 (n=6) | 0.000 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex B3 + Registry | 6 / 6 | 24.096 (n=6) | 0.120 (n=6) | 0.717 (n=6) | 0.120 (n=6) | 0.594 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex P4 | 6 / 6 | 10.613 (n=6) | 0.000 (n=6) | 0.884 (n=6) | 0.000 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex P4_no_shared_gov | 6 / 6 | 12.736 (n=5) | 0.000 (n=5) | 0.861 (n=5) | 0.000 (n=5) | 400000.380 (n=5) | 0.833 (n=6) | 0.000 (n=3) | N/A |
| Codex P4_no_l1_review | 6 / 6 | 10.922 (n=6) | 0.000 (n=6) | 0.884 (n=6) | 0.000 (n=6) | 0.483 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex P4_no_l2_gate | 6 / 6 | 7.941 (n=5) | 0.000 (n=5) | 0.909 (n=5) | 0.000 (n=5) | 0.313 (n=5) | 0.833 (n=6) | 0.000 (n=3) | N/A |
| Codex P4_nl_handoff | 6 / 6 | 6.617 (n=6) | 0.000 (n=6) | 0.924 (n=6) | 0.000 (n=6) | 333333.483 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |
| Codex P4_serial | 6 / 6 | 9.462 (n=5) | 0.025 (n=5) | 0.909 (n=5) | 0.025 (n=5) | 0.313 (n=5) | 0.833 (n=6) | 0.000 (n=3) | N/A |
| Codex P4_Tiered | 6 / 6 | 10.613 (n=6) | 0.000 (n=6) | 0.884 (n=6) | 0.000 (n=6) | 0.428 (n=6) | 1.000 (n=6) | 0.000 (n=4) | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 6 / 6 | 0.333 (n=6) | 1.000 (n=5) | 0.467 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex B2+ | 6 / 6 | 0.333 (n=6) | 1.000 (n=5) | 0.467 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex B3 | 6 / 6 | 0.333 (n=6) | 1.000 (n=5) | 0.417 (n=6) | 0.556 (n=6) | 0.611 (n=6) | 0.333 (n=6) | 0.389 (n=6) | 0.333 (n=6) |
| Codex B3+ | 6 / 6 | 0.167 (n=6) | 1.000 (n=6) | 0.544 (n=6) | 0.750 (n=6) | 0.722 (n=6) | 0.167 (n=6) | 0.278 (n=6) | 0.167 (n=6) |
| Codex B3 + Registry | 6 / 6 | 0.167 (n=6) | 1.000 (n=5) | 0.411 (n=6) | 0.583 (n=6) | 0.611 (n=6) | 0.167 (n=6) | 0.389 (n=6) | 0.167 (n=6) |
| Codex P4 | 6 / 6 | 0.500 (n=6) | 1.000 (n=6) | 0.578 (n=6) | 0.750 (n=6) | 0.778 (n=6) | 0.333 (n=6) | 0.222 (n=6) | 0.333 (n=6) |
| Codex P4_no_shared_gov | 6 / 6 | 0.333 (n=6) | 1.000 (n=5) | 0.411 (n=6) | 0.583 (n=6) | 0.611 (n=6) | 0.167 (n=6) | 0.389 (n=6) | 0.167 (n=6) |
| Codex P4_no_l1_review | 6 / 6 | 0.333 (n=6) | 1.000 (n=6) | 0.578 (n=6) | 0.750 (n=6) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex P4_no_l2_gate | 6 / 6 | 0.500 (n=6) | 1.000 (n=5) | 0.467 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex P4_nl_handoff | 6 / 6 | 0.500 (n=6) | 1.000 (n=6) | 0.467 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex P4_serial | 6 / 6 | 0.333 (n=6) | 1.000 (n=4) | 0.578 (n=6) | 0.583 (n=6) | 0.778 (n=6) | 0.333 (n=6) | 0.222 (n=6) | 0.333 (n=6) |
| Codex P4_Tiered | 6 / 6 | 0.500 (n=6) | 1.000 (n=6) | 0.578 (n=6) | 0.750 (n=6) | 0.778 (n=6) | 0.333 (n=6) | 0.222 (n=6) | 0.333 (n=6) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 6 / 6 | 0.036 (n=6) | 71786 (n=6) | 3.0 (n=6) | 0.005 (n=5) | 1.000 (n=6) | 1.000 (n=6) |
| Codex B2+ | 6 / 6 | 0.150 (n=6) | 386610 (n=6) | 12.0 (n=6) | 0.020 (n=5) | 1.000 (n=6) | 1.000 (n=6) |
| Codex B3 | 6 / 6 | 0.057 (n=6) | 144553 (n=6) | 6.0 (n=6) | 0.011 (n=5) | 0.333 (n=6) | 1.667 (n=6) |
| Codex B3+ | 6 / 6 | 0.062 (n=6) | 145467 (n=6) | 6.0 (n=6) | 0.008 (n=6) | 0.167 (n=6) | 1.833 (n=6) |
| Codex B3 + Registry | 6 / 6 | 0.111 (n=6) | 275913 (n=6) | 9.0 (n=6) | 0.018 (n=5) | 1.000 (n=6) | 1.000 (n=6) |
| Codex P4 | 6 / 6 | 0.153 (n=6) | 372474 (n=6) | 12.0 (n=6) | 0.019 (n=6) | 1.000 (n=6) | 1.000 (n=6) |
| Codex P4_no_shared_gov | 6 / 6 | 0.112 (n=6) | 271056 (n=6) | 9.5 (n=6) | 0.013 (n=5) | 0.400 (n=5) | 1.600 (n=5) |
| Codex P4_no_l1_review | 6 / 6 | 0.102 (n=6) | 244604 (n=6) | 9.0 (n=6) | 0.017 (n=6) | 0.833 (n=6) | 1.167 (n=6) |
| Codex P4_no_l2_gate | 6 / 6 | 0.123 (n=6) | 307483 (n=6) | 12.0 (n=6) | 0.016 (n=5) | 0.800 (n=5) | 1.200 (n=5) |
| Codex P4_nl_handoff | 6 / 6 | 0.132 (n=6) | 318927 (n=6) | 12.2 (n=6) | 0.020 (n=6) | 0.833 (n=6) | 1.167 (n=6) |
| Codex P4_serial | 6 / 6 | 0.129 (n=6) | 284646 (n=6) | 9.3 (n=6) | 0.014 (n=4) | 0.800 (n=5) | 1.200 (n=5) |
| Codex P4_Tiered | 6 / 6 | 0.139 (n=6) | 313421 (n=6) | 12.0 (n=6) | 0.016 (n=6) | 0.833 (n=6) | 1.167 (n=6) |

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| Codex B2 | Codex P4 | 6 / -0.181 / 0.500 / 1.000 / 0.500 | 6 / -0.111 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex B2+ | Codex P4 | 6 / -0.181 / 0.500 / 1.000 / 0.500 | 6 / -0.111 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex B3 | Codex P4 | 6 / -0.289 / 0.188 / 0.375 / 0.188 | 6 / -0.161 / 0.750 / 1.000 / 0.750 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex B3+ | Codex P4 | 6 / -0.097 / 0.500 / 0.500 / 0.500 | 6 / -0.033 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 |
| Codex B3 + Registry | Codex P4 | 6 / -0.222 / 0.500 / 0.500 / 0.500 | 6 / -0.167 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 |
| Codex P4_no_shared_gov | Codex P4 | 6 / -0.167 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 |
| Codex P4_no_l1_review | Codex P4 | 6 / -0.125 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex P4_no_l2_gate | Codex P4 | 6 / -0.125 / 1.000 / 1.000 / 1.000 | 6 / -0.111 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex P4_nl_handoff | Codex P4 | 6 / -0.083 / 1.000 / 1.000 / 1.000 | 6 / -0.111 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex P4_serial | Codex P4 | 6 / -0.281 / 0.250 / 0.250 / 0.250 | 6 / +0.000 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Codex P4_Tiered | Codex P4 | 6 / +0.000 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |

P4_Tiered minus P4 mean attempt cost on 6 matched capsules is -0.014 USD. The paired quality and maintenance differences appear above.

### 1.3 Coupled-6 fault decomposition and matched DB_Split maintenance

| Group | Basis_Unit | Physical_Balance | Geography_Tech | Provenance_Boundary | Cancelling_Error_NetB | Cycle_4D |
| --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 12 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex B2+ | 12 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex B3 | 18 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 3 (n=6) | 0 (n=6) |
| Codex B3+ | 11 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 2 (n=6) | 0 (n=6) |
| Codex B3 + Registry | 17 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex P4 | 4 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) |
| Codex P4_no_shared_gov | 6 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) |
| Codex P4_no_l1_review | 8 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex P4_no_l2_gate | 4 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) |
| Codex P4_nl_handoff | 8 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex P4_serial | 10 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 1 (n=6) | 0 (n=6) |
| Codex P4_Tiered | 4 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) | 0 (n=6) |

| DB_Split group | Completed / expected | **H_maint** | Exact_Scope | Pin_Pres | Cost ($) | H_maint Δ vs Track A |
| --- | --- | --- | --- | --- | --- | --- |
| Codex B2 | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.009 (n=6) | +0.367 (n=6) |
| Codex B2+ | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.047 (n=6) | +0.367 (n=6) |
| Codex B3 | 6 / 6 | 0.944 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.019 (n=6) | +0.528 (n=6) |
| Codex B3+ | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.025 (n=6) | +0.289 (n=6) |
| Codex B3 + Registry | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.041 (n=6) | +0.422 (n=6) |
| Codex P4 | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.046 (n=6) | +0.256 (n=6) |
| Codex P4_no_shared_gov | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.038 (n=6) | +0.422 (n=6) |
| Codex P4_no_l1_review | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.031 (n=6) | +0.256 (n=6) |
| Codex P4_no_l2_gate | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.042 (n=6) | +0.367 (n=6) |
| Codex P4_nl_handoff | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.041 (n=6) | +0.367 (n=6) |
| Codex P4_serial | 6 / 6 | 0.833 (n=6) | 0.833 (n=6) | 1.000 (n=6) | 0.034 (n=6) | +0.256 (n=6) |

## §2 Block 2 — External systems and native orchestrators

### 2.1 All-8 external and native Codex comparisons

The fair LangGraph configuration uses the Fix #17 supervisor, branch workers and resumed SQLite-checkpoint validator.

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 8 / 8 | 0.688 [0.375, 0.938] (n=8) | 0.817 (n=8) | 0.500 (n=8) | 0.500 (n=8) | 0.000 (n=8) | 0 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.688 (n=8) | N/A |
| Ext_LCA_Skills | 8 / 8 | 0.794 [0.588, 0.950] (n=8) | 0.874 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.250 (n=8) | 2 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.794 (n=8) | N/A |
| Ext_LangGraph_Sqlite | 8 / 8 | 0.877 [0.762, 1.000] (n=8) | 0.929 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.877 (n=8) | N/A |
| Native_Codex | 8 / 8 | 0.794 [0.538, 0.969] (n=8) | 0.871 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.000 (n=8) | 0 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.794 (n=8) | N/A |
| Codex B2+ | 8 / 8 | 0.752 [0.502, 0.950] (n=8) | 0.857 (n=8) | 0.500 (n=8) | 0.500 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.752 (n=8) | N/A |
| Codex P4 | 8 / 8 | 0.887 [0.775, 0.969] (n=8) | 0.930 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.000 (n=8) | 0 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.887 (n=8) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 8 / 8 | 19.522 (n=8) | 0.106 (n=8) | 0.788 (n=8) | 0.106 (n=8) | 0.611 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Ext_LCA_Skills | 8 / 8 | 5.744 (n=8) | 0.000 (n=8) | 0.935 (n=8) | 0.000 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Ext_LangGraph_Sqlite | 8 / 8 | 4.963 (n=8) | 0.000 (n=8) | 0.943 (n=8) | 0.000 (n=8) | 0.261 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Native_Codex | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex B2+ | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex P4 | 8 / 8 | 7.960 (n=8) | 0.000 (n=8) | 0.913 (n=8) | 0.000 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 8 / 8 | 0.500 (n=8) | 1.000 (n=6) | 0.411 (n=6) | 0.562 (n=8) | 0.667 (n=6) | 0.167 (n=6) | 0.333 (n=6) | 0.167 (n=6) |
| Ext_LCA_Skills | 8 / 8 | 0.625 (n=8) | 1.000 (n=8) | 0.417 (n=6) | 0.750 (n=8) | 0.611 (n=6) | 0.333 (n=6) | 0.389 (n=6) | 0.333 (n=6) |
| Ext_LangGraph_Sqlite | 8 / 8 | 0.625 (n=8) | 1.000 (n=8) | 0.633 (n=6) | 0.875 (n=8) | 0.778 (n=6) | 0.500 (n=6) | 0.222 (n=6) | 0.500 (n=6) |
| Native_Codex | 8 / 8 | 0.625 (n=8) | 1.000 (n=7) | 0.633 (n=6) | 0.875 (n=8) | 0.667 (n=6) | 0.500 (n=6) | 0.333 (n=6) | 0.500 (n=6) |
| Codex B2+ | 8 / 8 | 0.500 (n=8) | 1.000 (n=7) | 0.467 (n=6) | 0.750 (n=8) | 0.667 (n=6) | 0.333 (n=6) | 0.333 (n=6) | 0.333 (n=6) |
| Codex P4 | 8 / 8 | 0.625 (n=8) | 1.000 (n=8) | 0.578 (n=6) | 0.812 (n=8) | 0.778 (n=6) | 0.333 (n=6) | 0.222 (n=6) | 0.333 (n=6) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 8 / 8 | 0.105 (n=8) | 276023 (n=8) | 9.5 (n=8) | 0.022 (n=6) | 0.833 (n=6) | 1.167 (n=6) |
| Ext_LCA_Skills | 8 / 8 | 0.206 (n=8) | 516105 (n=8) | 13.0 (n=8) | 0.045 (n=8) | 1.000 (n=6) | 1.000 (n=6) |
| Ext_LangGraph_Sqlite | 8 / 8 | 0.133 (n=8) | 285277 (n=8) | 12.0 (n=8) | 0.022 (n=8) | 0.833 (n=6) | 1.167 (n=6) |
| Native_Codex | 8 / 8 | N/A | 69859 (n=8) | 3.0 (n=8) | N/A | 0.833 (n=6) | 1.167 (n=6) |
| Codex B2+ | 8 / 8 | 0.128 (n=8) | 326737 (n=8) | 10.5 (n=8) | 0.020 (n=7) | 1.000 (n=6) | 1.000 (n=6) |
| Codex P4 | 8 / 8 | 0.148 (n=8) | 354917 (n=8) | 12.0 (n=8) | 0.027 (n=8) | 1.000 (n=6) | 1.000 (n=6) |

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | Codex B2+ | 8 / -0.065 / 0.750 / 1.000 / 0.750 | 6 / -0.056 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 |
| Ext_AI_Agents_LCA | Codex P4 | 8 / -0.200 / 0.500 / 0.500 / 0.500 | 6 / -0.167 / 1.000 / 1.000 / 1.000 | 6 / -0.167 / 1.000 / 1.000 / 1.000 |
| Ext_LCA_Skills | Codex B2+ | 8 / +0.042 / 0.750 / 1.000 / 0.750 | 6 / -0.050 / 1.000 / 1.000 / 1.000 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Ext_LCA_Skills | Codex P4 | 8 / -0.094 / 0.750 / 1.000 / 0.750 | 6 / -0.161 / 0.750 / 1.000 / 0.750 | 6 / +0.000 / 1.000 / 1.000 / 1.000 |
| Ext_LangGraph_Sqlite | Codex B2+ | 8 / +0.125 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 |
| Ext_LangGraph_Sqlite | Codex P4 | 8 / -0.010 / 1.000 / 1.000 / 1.000 | 6 / +0.056 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 |
| Native_Codex | Codex B2+ | 8 / +0.042 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 |
| Native_Codex | Codex P4 | 8 / -0.094 / 1.000 / 1.000 / 1.000 | 6 / +0.056 / 1.000 / 1.000 / 1.000 | 6 / +0.167 / 1.000 / 1.000 / 1.000 |

### 2.2 Coupled-4 native orchestrators and matched references

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 4 / 4 | 0.688 [0.250, 1.000] (n=4) | 0.808 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.688 (n=4) | N/A |
| Ext_LCA_Skills | 4 / 4 | 0.900 [0.700, 1.000] (n=4) | 0.917 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.900 (n=4) | N/A |
| Ext_LangGraph_Sqlite | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| Native_Codex | 4 / 4 | 0.900 [0.700, 1.000] (n=4) | 0.917 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.900 (n=4) | N/A |
| Native_AGY_Gemini | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| Native_AGY_Opus | 2 / 4 | 0.708 [0.667, 0.750] (n=2) | 0.894 (n=2) | 0.000 (n=2) | 0.000 (n=2) | 0.500 (n=2) | 1 (n=2) | 1.000 (n=2) | 1.000 (n=2) | 1.000 (n=2) | 0.708 (n=2) | N/A |
| Codex B2+ | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| Codex P4 | 4 / 4 | 0.838 [0.675, 1.000] (n=4) | 0.892 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.838 (n=4) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 4 / 4 | 17.895 (n=4) | 0.032 (n=4) | 0.840 (n=4) | 0.032 (n=4) | 0.500 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Ext_LCA_Skills | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Ext_LangGraph_Sqlite | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Native_Codex | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Native_AGY_Gemini | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Native_AGY_Opus | 2 / 4 | 11.988 (n=2) | 0.000 (n=2) | 0.880 (n=2) | 0.000 (n=2) | 0.500 (n=2) | 1.000 (n=2) | 0.000 (n=1) | N/A |
| Codex B2+ | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Codex P4 | 4 / 4 | 14.994 (n=4) | 0.000 (n=4) | 0.840 (n=4) | 0.000 (n=4) | 0.475 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 4 / 4 | 0.500 (n=4) | 1.000 (n=3) | 0.417 (n=4) | 0.375 (n=4) | 0.750 (n=4) | 0.250 (n=4) | 0.250 (n=4) | 0.250 (n=4) |
| Ext_LCA_Skills | 4 / 4 | 0.750 (n=4) | 1.000 (n=4) | 0.500 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| Ext_LangGraph_Sqlite | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.500 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| Native_Codex | 4 / 4 | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.250 (n=4) | 0.750 (n=4) |
| Native_AGY_Gemini | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.667 (n=4) | 0.875 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| Native_AGY_Opus | 2 / 4 | 0.000 (n=2) | 1.000 (n=2) | 0.333 (n=2) | 0.250 (n=2) | 1.000 (n=2) | 0.000 (n=2) | 0.000 (n=2) | 0.000 (n=2) |
| Codex B2+ | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.500 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| Codex P4 | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.417 (n=4) | 0.625 (n=4) | 0.750 (n=4) | 0.250 (n=4) | 0.250 (n=4) | 0.250 (n=4) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Ext_AI_Agents_LCA | 4 / 4 | 0.108 (n=4) | 276426 (n=4) | 9.5 (n=4) | 0.016 (n=3) | 0.750 (n=4) | 1.250 (n=4) |
| Ext_LCA_Skills | 4 / 4 | 0.246 (n=4) | 598480 (n=4) | 14.5 (n=4) | 0.033 (n=4) | 1.000 (n=4) | 1.000 (n=4) |
| Ext_LangGraph_Sqlite | 4 / 4 | 0.145 (n=4) | 294504 (n=4) | 12.0 (n=4) | 0.017 (n=4) | 0.750 (n=4) | 1.250 (n=4) |
| Native_Codex | 4 / 4 | N/A | 70818 (n=4) | 3.0 (n=4) | N/A | 0.750 (n=4) | 1.250 (n=4) |
| Native_AGY_Gemini | 4 / 4 | N/A | 196498 (n=4) | 8.0 (n=4) | N/A | 1.000 (n=4) | 1.000 (n=4) |
| Native_AGY_Opus | 2 / 4 | N/A | 86442 (n=2) | 3.0 (n=2) | N/A | 1.000 (n=2) | 1.000 (n=2) |
| Codex B2+ | 4 / 4 | 0.137 (n=4) | 377295 (n=4) | 12.0 (n=4) | 0.020 (n=4) | 1.000 (n=4) | 1.000 (n=4) |
| Codex P4 | 4 / 4 | 0.151 (n=4) | 379481 (n=4) | 12.0 (n=4) | 0.022 (n=4) | 1.000 (n=4) | 1.000 (n=4) |

AGY subscription costs are N/A. Token totals use provider-reported total tokens or recorded input plus output. Native_Codex tokens cover the recorded parent thread and its subagent metering is unverified. AGY subagent usage is verified only when delegation was observed and all audited children had metered usage.

| Native group | Completed / expected | Complete metering | Verified subagent metering | Subagent calls |
| --- | --- | --- | --- | --- |
| Native_Codex | 4 / 4 | 0.000 (n=4) | 0.000 (n=4) | N/A |
| Native_AGY_Gemini | 4 / 4 | 1.000 (n=4) | 1.000 (n=3) | 1.250 (n=4) |
| Native_AGY_Opus | 2 / 4 | 1.000 (n=2) | N/A | 0.000 (n=2) |

## §3 Block 3 — Cross-model-family generalization

### 3.1 Coupled-4 across Codex, AGY_Gemini, AGY_Opus and DSH

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 4 / 4 | 0.900 [0.700, 1.000] (n=4) | 0.917 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.900 (n=4) | N/A |
| Codex P4 | 4 / 4 | 0.567 [0.167, 0.900] (n=4) | 0.639 (n=4) | 0.250 (n=4) | 0.333 (n=3) | 0.333 (n=3) | 1 (n=4) | 1.000 (n=3) | 1.000 (n=3) | 1.000 (n=3) | 0.567 (n=4) | N/A |
| Native_Codex | 4 / 4 | 0.900 [0.700, 1.000] (n=4) | 0.917 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.000 (n=4) | 0 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.900 (n=4) | N/A |
| AGY_Gemini B2+ | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| AGY_Gemini P4 | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| Native_AGY_Gemini | 4 / 4 | 0.817 [0.633, 1.000] (n=4) | 0.889 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.817 (n=4) | N/A |
| AGY_Opus B2+ | 1 / 4 | 0.750 [0.750, 0.750] (n=1) | 0.900 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0 (n=1) | 1.000 (n=1) | 1.000 (n=1) | 1.000 (n=1) | 0.750 (n=1) | N/A |
| AGY_Opus P4 | 1 / 4 | 0.750 [0.750, 0.750] (n=1) | 0.900 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0 (n=1) | 1.000 (n=1) | 1.000 (n=1) | 1.000 (n=1) | 0.750 (n=1) | N/A |
| Native_AGY_Opus | 2 / 4 | 0.708 [0.667, 0.750] (n=2) | 0.894 (n=2) | 0.000 (n=2) | 0.000 (n=2) | 0.500 (n=2) | 1 (n=2) | 1.000 (n=2) | 1.000 (n=2) | 1.000 (n=2) | 0.708 (n=2) | N/A |
| DSH B2+ | 4 / 4 | 0.688 [0.250, 1.000] (n=4) | 0.725 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 1 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 1.000 (n=4) | 0.688 (n=4) | N/A |
| DSH P4 | 1 / 4 | 0.000 [0.000, 0.000] (n=1) | 0.000 (n=1) | 0.000 (n=1) | N/A | N/A | 0 (n=1) | N/A | N/A | N/A | 0.000 (n=1) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Codex P4 | 4 / 4 | 12.000 (n=3) | 0.000 (n=3) | 0.867 (n=3) | 0.000 (n=3) | 0.300 (n=3) | 0.750 (n=4) | 0.000 (n=1) | N/A |
| Native_Codex | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| AGY_Gemini B2+ | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| AGY_Gemini P4 | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| Native_AGY_Gemini | 4 / 4 | 9.000 (n=4) | 0.000 (n=4) | 0.900 (n=4) | 0.000 (n=4) | 0.225 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| AGY_Opus B2+ | 1 / 4 | 23.976 (n=1) | 0.000 (n=1) | 0.760 (n=1) | 0.000 (n=1) | 0.999 (n=1) | 1.000 (n=1) | 0.000 (n=1) | N/A |
| AGY_Opus P4 | 1 / 4 | 23.976 (n=1) | 0.000 (n=1) | 0.760 (n=1) | 0.000 (n=1) | 0.999 (n=1) | 1.000 (n=1) | 0.000 (n=1) | N/A |
| Native_AGY_Opus | 2 / 4 | 11.988 (n=2) | 0.000 (n=2) | 0.880 (n=2) | 0.000 (n=2) | 0.500 (n=2) | 1.000 (n=2) | 0.000 (n=1) | N/A |
| DSH B2+ | 4 / 4 | 9.901 (n=4) | 0.032 (n=4) | 0.895 (n=4) | 0.032 (n=4) | 0.375 (n=4) | 1.000 (n=4) | 0.000 (n=2) | N/A |
| DSH P4 | 1 / 4 | N/A | N/A | N/A | N/A | N/A | 0.000 (n=1) | N/A | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 4 / 4 | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.250 (n=4) | 0.750 (n=4) |
| Codex P4 | 4 / 4 | 0.250 (n=4) | 1.000 (n=3) | 0.250 (n=4) | 0.500 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) | 0.250 (n=4) |
| Native_Codex | 4 / 4 | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 1.000 (n=4) | 0.750 (n=4) | 0.750 (n=4) | 0.250 (n=4) | 0.750 (n=4) |
| AGY_Gemini B2+ | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.667 (n=4) | 0.875 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| AGY_Gemini P4 | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.667 (n=4) | 0.875 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| Native_AGY_Gemini | 4 / 4 | 0.500 (n=4) | 1.000 (n=4) | 0.667 (n=4) | 0.875 (n=4) | 0.750 (n=4) | 0.500 (n=4) | 0.250 (n=4) | 0.500 (n=4) |
| AGY_Opus B2+ | 1 / 4 | 0.000 (n=1) | 1.000 (n=1) | 0.667 (n=1) | 0.500 (n=1) | 1.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) |
| AGY_Opus P4 | 1 / 4 | 0.000 (n=1) | 1.000 (n=1) | 0.667 (n=1) | 0.500 (n=1) | 1.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) |
| Native_AGY_Opus | 2 / 4 | 0.000 (n=2) | 1.000 (n=2) | 0.333 (n=2) | 0.250 (n=2) | 1.000 (n=2) | 0.000 (n=2) | 0.000 (n=2) | 0.000 (n=2) |
| DSH B2+ | 4 / 4 | 0.500 (n=4) | 1.000 (n=3) | 0.375 (n=4) | 0.500 (n=4) | 0.583 (n=4) | 0.250 (n=4) | 0.417 (n=4) | 0.250 (n=4) |
| DSH P4 | 1 / 4 | 0.000 (n=1) | N/A | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 0.000 (n=1) | 1.000 (n=1) | 0.000 (n=1) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 4 / 4 | 0.140 (n=4) | 389836 (n=4) | 12.0 (n=4) | 0.019 (n=4) | 0.750 (n=4) | 1.250 (n=4) |
| Codex P4 | 4 / 4 | 0.167 (n=4) | 407620 (n=4) | 12.8 (n=4) | 0.021 (n=3) | 0.667 (n=3) | 1.333 (n=3) |
| Native_Codex | 4 / 4 | N/A | 70818 (n=4) | 3.0 (n=4) | N/A | 0.750 (n=4) | 1.250 (n=4) |
| AGY_Gemini B2+ | 4 / 4 | N/A | 491938 (n=4) | 12.0 (n=4) | N/A | 1.000 (n=4) | 1.000 (n=4) |
| AGY_Gemini P4 | 4 / 4 | N/A | 317996 (n=4) | 12.0 (n=4) | N/A | 1.000 (n=4) | 1.000 (n=4) |
| Native_AGY_Gemini | 4 / 4 | N/A | 196498 (n=4) | 8.0 (n=4) | N/A | 1.000 (n=4) | 1.000 (n=4) |
| AGY_Opus B2+ | 1 / 4 | N/A | 699408 (n=1) | 12.0 (n=1) | N/A | 1.000 (n=1) | 1.000 (n=1) |
| AGY_Opus P4 | 1 / 4 | N/A | 383192 (n=1) | 12.0 (n=1) | N/A | 1.000 (n=1) | 1.000 (n=1) |
| Native_AGY_Opus | 2 / 4 | N/A | 86442 (n=2) | 3.0 (n=2) | N/A | 1.000 (n=2) | 1.000 (n=2) |
| DSH B2+ | 4 / 4 | 0.329 (n=4) | 1690010 (n=4) | 3.0 (n=4) | 0.057 (n=3) | 0.750 (n=4) | 1.250 (n=4) |
| DSH P4 | 1 / 4 | 0.384 (n=1) | 2730104 (n=1) | 3.0 (n=1) | N/A | N/A | N/A |

### 3.2 Available All-8 coverage

The All-8 model-family panel uses Codex and DSH. The formal AGY supplement planned Coupled-4 only. DSH has no native arm. Its campaign-wide coverage includes the B3+ arm in §0.

**D1 Static scientific closure**

| Group | Completed / expected | VSCR_sci [95% CI] | Obl_Adm | Admissible | Mass & dimensional conservation | Cancelling rate | Cancelling_NetB (count) | ρ(A) < 1 | Cycle 4D pass | Leontief solvable | Slot flags recall | Slot F1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 8 / 8 | 0.825 [0.625, 0.969] (n=8) | 0.871 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.125 (n=8) | 1 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.825 (n=8) | N/A |
| Codex P4 | 8 / 8 | 0.752 [0.500, 0.938] (n=8) | 0.804 (n=8) | 0.500 (n=8) | 0.571 (n=7) | 0.143 (n=7) | 1 (n=8) | 1.000 (n=7) | 1.000 (n=7) | 1.000 (n=7) | 0.752 (n=8) | N/A |
| Native_Codex | 8 / 8 | 0.794 [0.538, 0.969] (n=8) | 0.871 (n=8) | 0.625 (n=8) | 0.625 (n=8) | 0.000 (n=8) | 0 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.794 (n=8) | N/A |
| DSH B2+ | 7 / 8 | 0.536 [0.143, 0.857] (n=7) | 0.706 (n=7) | 0.429 (n=7) | 0.571 (n=7) | 0.429 (n=7) | 3 (n=7) | 1.000 (n=7) | 1.000 (n=7) | 1.000 (n=7) | 0.536 (n=7) | N/A |
| DSH P4 | 2 / 8 | 0.000 [0.000, 0.000] (n=2) | 0.000 (n=2) | 0.000 (n=2) | N/A | N/A | 0 (n=2) | N/A | N/A | N/A | 0.000 (n=2) | N/A |

**D2–D3 Quantitative accuracy, evidence and lineage**

| Group | Completed / expected | MAPE % | Median abs RE | Within-2x | Max_Sys_RE | Max_SubDemand_RE | Prov | HFR | Corrupt leak |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 8 / 8 | 4.963 (n=8) | 0.000 (n=8) | 0.943 (n=8) | 0.000 (n=8) | 0.261 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| Codex P4 | 8 / 8 | 5.672 (n=7) | 0.000 (n=7) | 0.935 (n=7) | 0.000 (n=7) | 0.313 (n=5) | 0.875 (n=8) | 0.000 (n=4) | N/A |
| Native_Codex | 8 / 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.090 (n=8) | 0.428 (n=6) | 1.000 (n=8) | 0.000 (n=5) | N/A |
| DSH B2+ | 7 / 8 | 41.901 (n=7) | 0.018 (n=7) | 0.892 (n=7) | 0.018 (n=7) | 400000.300 (n=5) | 1.000 (n=7) | 0.000 (n=4) | N/A |
| DSH P4 | 2 / 8 | N/A | N/A | N/A | N/A | N/A | 0.000 (n=2) | N/A | N/A |

**D4–D5 Reuse and bidirectional maintenance**

| Group | Completed / expected | Ext_Pass | S1_NonReg | **H_maint** | Update_Rec (F2P) | Pin_Pres (P2P) | Exact_Scope | Over-update blast | Dual-version addressability |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 8 / 8 | 0.625 (n=8) | 1.000 (n=8) | 0.633 (n=6) | 0.875 (n=8) | 0.667 (n=6) | 0.500 (n=6) | 0.333 (n=6) | 0.500 (n=6) |
| Codex P4 | 8 / 8 | 0.500 (n=8) | 1.000 (n=7) | 0.467 (n=6) | 0.750 (n=8) | 0.611 (n=6) | 0.333 (n=6) | 0.389 (n=6) | 0.333 (n=6) |
| Native_Codex | 8 / 8 | 0.625 (n=8) | 1.000 (n=7) | 0.633 (n=6) | 0.875 (n=8) | 0.667 (n=6) | 0.500 (n=6) | 0.333 (n=6) | 0.500 (n=6) |
| DSH B2+ | 7 / 8 | 0.429 (n=7) | 1.000 (n=4) | 0.300 (n=5) | 0.429 (n=7) | 0.467 (n=5) | 0.200 (n=5) | 0.533 (n=5) | 0.200 (n=5) |
| DSH P4 | 2 / 8 | 0.000 (n=2) | N/A | 0.000 (n=1) | 0.000 (n=2) | 0.000 (n=1) | 0.000 (n=1) | 1.000 (n=1) | 0.000 (n=1) |

**D6–D7 Cost, metering and non-penalizing topology**

| Group | Completed / expected | Cost ($) | Tokens | Metered turns | Build $ / qualified slot | **SDR** | Duplicate factor |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Codex B2+ | 8 / 8 | 0.127 (n=8) | 331839 (n=8) | 10.5 (n=8) | 0.023 (n=8) | 0.833 (n=6) | 1.167 (n=6) |
| Codex P4 | 8 / 8 | 0.158 (n=8) | 374021 (n=8) | 12.4 (n=8) | 0.026 (n=7) | 0.800 (n=5) | 1.200 (n=5) |
| Native_Codex | 8 / 8 | N/A | 69859 (n=8) | 3.0 (n=8) | N/A | 0.833 (n=6) | 1.167 (n=6) |
| DSH B2+ | 7 / 8 | 0.322 (n=7) | 1636399 (n=7) | 3.1 (n=7) | 0.059 (n=4) | 0.800 (n=5) | 1.200 (n=5) |
| DSH P4 | 2 / 8 | 0.291 (n=2) | 1964294 (n=2) | 3.0 (n=2) | N/A | N/A | N/A |

### 3.3 Matched-capsule sensitivity

Each sensitivity row uses the capsules with observations for that arm and its Codex counterpart. AGY_Opus and DSH have partial coverage, so these comparisons describe the matched receipts available.

**AGY_Gemini versus Codex on Coupled-4**

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| AGY_Gemini B2+ | Codex B2+ | 4 / -0.083 / 1.000 / 1.000 / 1.000 | 4 / -0.083 / 1.000 / 1.000 / 1.000 | 4 / -0.250 / 1.000 / 1.000 / 1.000 |
| AGY_Gemini P4 | Codex P4 | 4 / +0.250 / 1.000 / 1.000 / 1.000 | 4 / +0.417 / 0.500 / 0.500 / 0.500 | 4 / +0.250 / 1.000 / 1.000 / 1.000 |
| Native_AGY_Gemini | Native_Codex | 4 / -0.083 / 1.000 / 1.000 / 1.000 | 4 / -0.083 / 1.000 / 1.000 / 1.000 | 4 / -0.250 / 1.000 / 1.000 / 1.000 |

**AGY_Opus versus Codex on Coupled-4**

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| AGY_Opus B2+ | Codex B2+ | 1 / -0.250 / 1.000 / 1.000 / 1.000 | 1 / -0.333 / 1.000 / 1.000 / 1.000 | 1 / -1.000 / 1.000 / 1.000 / 1.000 |
| AGY_Opus P4 | Codex P4 | 1 / +0.750 / 1.000 / 1.000 / 1.000 | 1 / +0.667 / 1.000 / 1.000 / 1.000 | 1 / +0.000 / 1.000 / 1.000 / 1.000 |
| Native_AGY_Opus | Native_Codex | 2 / -0.292 / 0.500 / 0.500 / 0.500 | 2 / -0.667 / 0.500 / 0.500 / 0.500 | 2 / -1.000 / 0.500 / 0.500 / 0.500 |

**DSH versus Codex on Coupled-4**

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| DSH B2+ | Codex B2+ | 4 / -0.212 / 0.500 / 0.500 / 0.500 | 4 / -0.375 / 0.500 / 0.500 / 0.500 | 4 / -0.500 / 0.500 / 0.500 / 0.500 |
| DSH P4 | Codex P4 | 1 / -0.600 / 1.000 / 1.000 / 1.000 | 1 / +0.000 / 1.000 / 1.000 / 1.000 | 1 / +0.000 / 1.000 / 1.000 / 1.000 |

**DSH versus Codex on the available All-8 pairs**

Matched cells show capsule N, candidate minus baseline mean, and exact p_perm / p_sign / p_Wilcoxon.

| Candidate | Baseline | VSCR_sci | H_maint | Exact_Scope_Update_Pass |
| --- | --- | --- | --- | --- |
| DSH B2+ | Codex B2+ | 7 / -0.371 / 0.125 / 0.125 / 0.125 | 5 / -0.460 / 0.250 / 0.250 / 0.250 | 5 / -0.400 / 0.500 / 0.500 / 0.500 |
| DSH P4 | Codex P4 | 2 / -0.800 / 0.500 / 0.500 / 0.500 | 1 / +0.000 / 1.000 / 1.000 / 1.000 | 1 / +0.000 / 1.000 / 1.000 / 1.000 |

## §4 Literature alignment, archived side-tracks and working title

- Inventory slot coverage and quantitative deviation align with published LCA-agent and PCF evaluations. [Zhang et al., Nature Electronics](https://www.nature.com/articles/s41928-026-01653-w), [PCFBench](https://arxiv.org/abs/2608.27716), [AutoPCF](https://arxiv.org/abs/2308.04241).
- Conservation, dimensional integrity and Leontief closure retain their distinct D1 diagnostics. [ISO 14044](https://www.iso.org/standard/38498.html), [Heijungs and Suh](https://research.vu.nl/en/publications/the-computational-structure-of-life-cycle-assessment/).
- Update recall and pin preservation are LCI analogues of fail-to-pass and pass-to-pass maintenance transitions. [SWE-bench](https://proceedings.iclr.cc/paper_files/paper/2024/hash/edac78c3e300629acfe6cbe9ca88fb84-Abstract-Conference.html).

| Archived side-track | Evidence | Topic |
| --- | --- | --- |
| exp2a | 144 formal receipts | Session continuity and recovery |
| exp2b | 36 formal receipts | Concurrent scale-out |
| exp4b | 30 formal receipts | Maintainer evolution |
| exp4c | Attested replay with independent adjudication pending | Retrospective triage policy replay |
| exp2a_external | 0 formal receipts | External checkpoint recovery |

Working title **From Agent Sessions to Scientific Data Production — A Constraint-Governed Multi-Agent Harness for Life Cycle Inventory Databases**.

- **H1** P4 All-8 build VSCR_sci is 0.887 [0.775, 0.969] (n=8) versus 0.752 [0.502, 0.950] (n=8) for B2+. P4 H_maint is 0.578 (n=6) with exact-scope pass 0.333 (n=6). Coupled-6 ablation and Tiered contrasts report the small-sample paired evidence separately.
- **H2** Archived Exp 2A reports P4 fail-closed pass of 0.917 (n=24) across its scenarios.
- **H3** Archived Exp 2B records mean qualified throughput per hour of 127.4 (n=16) for P4 and 357.5 (n=16) for B3 + Registry + Recovery.
- **H4** Matched model-family coverage is partial. DSH completed 14/24, AGY_Gemini 12/12, and AGY_Opus 4/12. Native Codex has parent-only observed metering. Block 3 reports the available matched pairs.
- **H5** The original Exp 4B index reports R2 transfer of 0.167 (n=6) for M3_Maintainer and 0.167 (n=6) for M0_Frozen. The 6 completed v3.2 Maintainer receipts have R2 hidden overall pass of 0.167 (n=6). The evidence does not warrant the self-improving title.
