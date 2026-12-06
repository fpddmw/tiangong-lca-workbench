# ICML 2027 v3.1 to v3.2 empirical supplement

Bootstrap uses 10,000 resamples with seed 2027. Matched comparisons pair the same capsule/seed, scenario, or workload family.

## v3.2 literature-aligned comparisons

Scores use completed formal receipts. Failed, deferred, and missing cells are shown in coverage.
Each capsule/seed is one unit. The table averages per-capsule metrics and reports measured n.
MAPE and median absolute relative error use matched observed inventory and frozen reference channels with nonzero references. Within-2x uses positive references and the strict ratio interval (0.5, 2). Stabilized demand errors are retained separately in JSON.
Slot recall uses fixed obligations. Slot F1 requires false-positive counts. Conservation and cancelling errors use the frozen fault vector. Active update and pinned non-regression are the LCI analogues of the SWE-bench transition metrics.

| Dataset | Group | Completed / expected | Status counts | MAPE % | Median abs RE | Within-2x | Slot recall | Slot F1 | Conservation | Cancelling error | rho(A) < 1 | Leontief | Admissible | Fail-to-Pass | Pass-to-Pass | VSCR sci [95% CI] |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| exp1 | Codex::B2+::A | 8 / 8 | completed 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.752 (n=8) | N/A | 0.500 (n=8) | 0.125 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.500 (n=8) | 0.750 (n=8) | 0.667 (n=6) | 0.752 [0.502, 0.950] |
| exp1 | Codex::B2+::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::B2::A | 8 / 8 | completed 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.752 (n=8) | N/A | 0.500 (n=8) | 0.125 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.500 (n=8) | 0.750 (n=8) | 0.667 (n=6) | 0.752 [0.502, 0.950] |
| exp1 | Codex::B2::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::B3 + Registry::A | 8 / 8 | completed 8 | 18.072 (n=8) | 0.090 (n=8) | 0.788 (n=8) | 0.721 (n=8) | N/A | 0.375 (n=8) | 0.125 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.375 (n=8) | 0.688 (n=8) | 0.611 (n=6) | 0.721 [0.490, 0.906] |
| exp1 | Codex::B3 + Registry::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::B3+::A | 8 / 8 | completed 8 | 7.960 (n=8) | 0.000 (n=8) | 0.913 (n=8) | 0.815 (n=8) | N/A | 0.375 (n=8) | 0.250 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.375 (n=8) | 0.812 (n=8) | 0.722 (n=6) | 0.815 [0.715, 0.919] |
| exp1 | Codex::B3+::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::B3::A | 8 / 8 | completed 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.671 (n=8) | N/A | 0.500 (n=8) | 0.375 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.500 (n=8) | 0.667 (n=8) | 0.611 (n=6) | 0.671 [0.400, 0.917] |
| exp1 | Codex::B3::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.917 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4::A | 8 / 8 | completed 8 | 7.960 (n=8) | 0.000 (n=8) | 0.913 (n=8) | 0.887 (n=8) | N/A | 0.625 (n=8) | 0.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.625 (n=8) | 0.812 (n=8) | 0.778 (n=6) | 0.887 [0.775, 0.969] |
| exp1 | Codex::P4::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4_nl_handoff::A | 6 / 6 | completed 6 | 6.617 (n=6) | 0.000 (n=6) | 0.924 (n=6) | 0.767 (n=6) | N/A | 0.500 (n=6) | 0.167 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.500 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.767 [0.533, 0.958] |
| exp1 | Codex::P4_nl_handoff::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4_no_l1_review::A | 6 / 6 | completed 6 | 10.922 (n=6) | 0.000 (n=6) | 0.884 (n=6) | 0.725 (n=6) | N/A | 0.333 (n=6) | 0.167 (n=6) | 1.000 (n=6) | 1.000 (n=6) | 0.333 (n=6) | 0.750 (n=6) | 0.667 (n=6) | 0.725 [0.517, 0.917] |
| exp1 | Codex::P4_no_l1_review::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4_no_l2_gate::A | 6 / 6 | completed 6 | 7.941 (n=5) | 0.000 (n=5) | 0.909 (n=5) | 0.725 (n=6) | N/A | 0.600 (n=5) | 0.000 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.500 (n=6) | 0.667 (n=6) | 0.667 (n=6) | 0.725 [0.417, 0.958] |
| exp1 | Codex::P4_no_l2_gate::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4_no_shared_gov::A | 6 / 6 | completed 6 | 12.736 (n=5) | 0.000 (n=5) | 0.861 (n=5) | 0.683 (n=6) | N/A | 0.400 (n=5) | 0.000 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.333 (n=6) | 0.583 (n=6) | 0.611 (n=6) | 0.683 [0.392, 0.917] |
| exp1 | Codex::P4_no_shared_gov::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp1 | Codex::P4_serial::A | 6 / 6 | completed 6 | 9.462 (n=5) | 0.025 (n=5) | 0.909 (n=5) | 0.569 (n=6) | N/A | 0.400 (n=5) | 0.200 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.333 (n=6) | 0.583 (n=6) | 0.778 (n=6) | 0.569 [0.222, 0.889] |
| exp1 | Codex::P4_serial::DB_Split | 6 / 6 | completed 6 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0.833 (n=6) | 1.000 (n=6) | N/A |
| exp3 | Codex::B2+::A | 8 / 8 | completed 8 | 4.963 (n=8) | 0.000 (n=8) | 0.943 (n=8) | 0.825 (n=8) | N/A | 0.625 (n=8) | 0.125 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.625 (n=8) | 0.875 (n=8) | 0.667 (n=6) | 0.825 [0.625, 0.969] |
| exp3 | Codex::B3+::A | 8 / 8 | completed 8 | 19.022 (n=8) | 0.106 (n=8) | 0.788 (n=8) | 0.646 (n=8) | N/A | 0.375 (n=8) | 0.125 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.375 (n=8) | 0.562 (n=8) | 0.667 (n=6) | 0.646 [0.354, 0.896] |
| exp3 | Codex::Native_Codex::A | 8 / 8 | completed 8 | 15.075 (n=8) | 0.090 (n=8) | 0.818 (n=8) | 0.794 (n=8) | N/A | 0.625 (n=8) | 0.000 (n=8) | 1.000 (n=8) | 1.000 (n=8) | 0.625 (n=8) | 0.875 (n=8) | 0.667 (n=6) | 0.794 [0.538, 0.969] |
| exp3 | Codex::P4::A | 8 / 8 | completed 8 | 5.672 (n=7) | 0.000 (n=7) | 0.935 (n=7) | 0.752 (n=8) | N/A | 0.571 (n=7) | 0.143 (n=7) | 1.000 (n=7) | 1.000 (n=7) | 0.500 (n=8) | 0.750 (n=8) | 0.611 (n=6) | 0.752 [0.500, 0.938] |
| exp3 | DSH::B2+::A | 7 / 8 | completed 7, failed 1 | 41.901 (n=7) | 0.018 (n=7) | 0.892 (n=7) | 0.536 (n=7) | N/A | 0.571 (n=7) | 0.429 (n=7) | 1.000 (n=7) | 1.000 (n=7) | 0.429 (n=7) | 0.429 (n=7) | 0.467 (n=5) | 0.536 [0.143, 0.857] |
| exp3 | DSH::B3+::A | 5 / 8 | completed 5, failed 3 | 3.521 (n=5) | 0.025 (n=5) | 0.960 (n=5) | 0.500 (n=5) | N/A | 0.600 (n=5) | 0.600 (n=5) | 1.000 (n=5) | 1.000 (n=5) | 0.400 (n=5) | 0.400 (n=5) | 0.667 (n=3) | 0.500 [0.100, 0.900] |
| exp3 | DSH::P4::A | 2 / 8 | completed 2, deferred 5, failed 1 | N/A | N/A | N/A | 0.000 (n=2) | N/A | N/A | N/A | N/A | N/A | 0.000 (n=2) | 0.000 (n=2) | 0.000 (n=1) | 0.000 [0.000, 0.000] |
| exp1_external | Codex::Ext_AI_Agents_LCA::A | 0 / 8 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp1_external | Codex::Ext_LCA_Skills::A | 0 / 8 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp1_external | Codex::Ext_LangGraph_Sqlite::A | 0 / 8 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Gemini::B2+::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Gemini::Native_AGY_Gemini::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Gemini::P4::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Opus::B2+::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Opus::Native_AGY_Opus::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | AGY_Opus::P4::A | 0 / 4 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |
| exp3_agy_tiered | Codex::P4_Tiered::A | 0 / 6 | missing | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A |

### Exp2A external checkpoint replay

| Metric | Scope | v3.1 P4 | v3.2 LangGraph | Matched n | Exact sign p |
| --- | --- | ---: | ---: | ---: | ---: |
| Session_Transfer_Pass | all | 0.917 (n=24) | N/A | 0 | N/A |
| Session_Transfer_Pass | crash | 0.750 (n=8) | N/A | 0 | N/A |
| Commit_Reconciliation_Pass | all | 0.917 (n=24) | N/A | 0 | N/A |
| Commit_Reconciliation_Pass | crash | 0.750 (n=8) | N/A | 0 | N/A |
| Fail_Closed_Pass | all | 0.917 (n=24) | N/A | 0 | N/A |
| Fail_Closed_Pass | crash | 0.750 (n=8) | N/A | 0 | N/A |
| Duplicate_Creation | all | 0.000 (n=24) | N/A | 0 | N/A |
| Duplicate_Creation | crash | 0.000 (n=8) | N/A | 0 | N/A |

### Exp2B global Leontief closure

| Method | Solvable |
| --- | ---: |
| B3 + Registry + Recovery | 1.000 (n=16) |
| P4 | 1.000 (n=16) |
| P4_serial | 1.000 (n=4) |

### M3 archival comparison

| Endpoint | v3.1 archive | v3.2 | Matched n | Exact sign p |
| --- | ---: | ---: | ---: | ---: |
| round_1.hidden_eval | 0.000 (n=6) | N/A | 0 | N/A |
| round_1.round1_retention_eval | N/A | N/A | 0 | N/A |
| round_1.round2_adaptation_eval | N/A | N/A | 0 | N/A |
| round_2.hidden_eval | 0.000 (n=6) | N/A | 0 | N/A |
| round_2.round1_retention_eval | 0.000 (n=6) | N/A | 0 | N/A |
| round_2.round2_adaptation_eval | 0.167 (n=6) | N/A | 0 | N/A |

### Capsule comparisons with v3.1 Codex P4

| Supplemental group | VSCR matched n | VSCR mean paired difference | Exact permutation p | Exact sign p |
| --- | ---: | ---: | ---: | ---: |
| exp1_external::Codex::Ext_AI_Agents_LCA::A | 0 | N/A | N/A | N/A |
| exp1_external::Codex::Ext_LCA_Skills::A | 0 | N/A | N/A | N/A |
| exp1_external::Codex::Ext_LangGraph_Sqlite::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Gemini::B2+::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Gemini::Native_AGY_Gemini::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Gemini::P4::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Opus::B2+::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Opus::Native_AGY_Opus::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::AGY_Opus::P4::A | 0 | N/A | N/A | N/A |
| exp3_agy_tiered::Codex::P4_Tiered::A | 0 | N/A | N/A | N/A |

### Literature

- Inventory and numerical deviation. [Zhang et al., Nature Electronics (2026)](https://www.nature.com/articles/s41928-026-01653-w), [Rao et al., PCFBench (2026)](https://arxiv.org/abs/2608.27716), [Deng et al., AutoPCF](https://arxiv.org/abs/2308.04241), and [Balaji et al., Flamingo](https://www.amazon.science/publications/flamingo-environmental-impact-factor-matching-for-life-cycle-assessment-with-zero-shot-machine-learning).
- Conservation and matrix methods. [Preuss, Alshehri and You (2024)](https://www.sciencedirect.com/science/article/abs/pii/S095965262402273X), [ISO 14044](https://www.iso.org/standard/38498.html), and [Heijungs and Suh (2002)](https://research.vu.nl/en/publications/the-computational-structure-of-life-cycle-assessment/).
- Maintenance transitions. [Jimenez et al., SWE-bench (ICLR 2024)](https://proceedings.iclr.cc/paper_files/paper/2024/hash/edac78c3e300629acfe6cbe9ca88fb84-Abstract-Conference.html).
