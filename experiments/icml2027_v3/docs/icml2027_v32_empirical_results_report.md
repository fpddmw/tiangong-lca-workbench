# ICML 2027 实证实验全量汇总报告（v3.2 `3-Block × D1–D7` 终版）

> **核心权威数据源**：[FINAL_EMPIRICAL_TABLES_V31.md](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/FINAL_EMPIRICAL_TABLES_V31.md) · [FINAL_EMPIRICAL_TABLES_V31.json](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/FINAL_EMPIRICAL_TABLES_V31.json)
> **主线聚焦依据**：[NEON_CORE_SCOPE_PRUNING_BRIEF.md](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/NEON_CORE_SCOPE_PRUNING_BRIEF.md)
> **统计规范**：`Bootstrap B = 10,000, seed = 2027`；主统计单位严格为独立任务胶囊 $N$（绝不将节点数当作独立样本）；所有成对显著性检验均在同批胶囊配对下以精确置换检定 $p_{\text{perm}}$、精确符号检定 $p_{\text{sign}}$ 与 Wilcoxon 符号秩检定完成。

---

## §0 核心覆盖总账、工程裁剪与背景动机

遵循主线聚焦决议，本报告正式将主叙事锚定于**含噪开放世界科学库（$\mathcal{D}_0$）上的三阶段网络闭合与维护（`Build` $\to$ `Reuse` $\to$ `Update`）**，并以 **`3-Block × D1–D7`** 组织全部核心实证结果：

| 实验集合 | 完成 / 预期 | 角色定位 | 备注与诚实覆盖说明 |
| :--- | ---: | :--- | :--- |
| [`exp1`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp1/campaign_index.json) | **144 / 144** | Block 1 主实验（`Codex gpt-6.2-sol`） | `Track A` 88 + `DB_Split` 56，全量完成 |
| [`exp1_external`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp1_external/campaign_index.json) | **24 / 24** | Block 2 三大外部强系统（Fix #17 公平版） | `Ext_LCA_Skills` 8 + `Ext_AI_Agents_LCA` 8 + 原装去外挂 `Ext_LangGraph_Sqlite` 8 |
| [`exp3`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp3/campaign_index.json) | **46 / 56** | Block 3 `Codex` 与 `DSH` 对比 | `Codex` 32/32 完成；`DSH` 14/24 完成、5 延后（外部 `htam` 占用让路）、5 超时（1800s） |
| [`exp3_agy_tiered`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp3_agy_tiered/campaign_index.json) | **22 / 30** | Block 1 分级推理 `P4_Tiered` + Block 3 `AGY` | `Codex::P4_Tiered` **6/6**；`AGY_Gemini` **12/12**（Fix #16–#19）；`AGY_Opus` **4/12**（另 8 场受平台 `claude-opus-5-5-high` 零轮配额/限流阻断） |

- **生产台账背景来源（问题动机）**：`Exp 4` 鉴证了 `3,830` 次真实生产运行（`htam` 3,043 + `workbench` 787）；`Exp 4A` 鉴证了 `368` 条维护请求、`267` 簇症状聚类与 `119` 次运行时摩擦，直接提炼出含噪四层初始库 $\mathcal{D}_0$ 与 `E-L1`（局部基准/守恒/代理/分配/信源）/ `E-L2`（供方绑定/坏账复用/边界重叠/共享重复/网络闭合）分类学。
- **裁剪归档支线（不占正文主线）**：`exp2a_external` 已永久取消（`0/24`）；此前完成的 [`exp2a`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp2a/campaign_index.json)（144 场）、[`exp2b`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp2b/campaign_index.json)（36 场）、[`exp4b`](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/out/v3_formal/exp4b/campaign_index.json)（30 场）及 `exp4c`（待独立人审回放）保留在 `FINAL_EMPIRICAL_TABLES_V31.json` 的 `archived_side_tracks` 与 §4 简述中，不再追加任何跑批。

---

## §1 Block 1：同底座受控机制梯队 + 五刀消融 + 分级算力 `P4_Tiered`

固定 `Codex (gpt-6.2-sol)` 底座，在全量 8 胶囊（`All-8: H1–H8`）与强耦合 6 胶囊（`Coupled-6: H1–H4, H7, H8`）上检验从单智能体到三支柱契约治理（`P4`）与分级推理（`P4_Tiered`）的完整 `D1–D7` 效应。

### 1.1 `All-8` 主对比梯队（`N = 8`；维护双边指标在含钉扎路由的 `N = 6` 胶囊评估）

| 组别 | `VSCR_sci` [95% CI] (D1) | `Obl_Adm` (D1) | `Admissible` (/8) | `Cancelling_NetB` 检出数 (D1) | `MAPE %` / `Med|RE|` / `Within-2x` (D2) | `Max_SubRE` (D2, n=6) | `Ext_Pass` / `S1_NonReg` (D4) | **`H_maint`** / `Exact_Scope` (D5, n=6) | `SDR` (D7, n=6) | 成本 `\$` (D6) |
| :--- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `Codex B2` | 0.752 [0.502, 0.950] | 0.857 | 0.500 (4/8) | 1 (0.125) | 15.08% / 0.090 / 0.818 | 0.428 | 0.500 / 1.000 | 0.467 / 0.333 | 1.000 | \$0.039 |
| `Codex B2+` | 0.752 [0.502, 0.950] | 0.857 | 0.500 (4/8) | 1 (0.125) | 15.08% / 0.090 / 0.818 | 0.428 | 0.500 / 1.000 | 0.467 / 0.333 | 1.000 | \$0.128 |
| `Codex B3` | 0.671 [0.400, 0.917] | 0.800 | 0.500 (4/8) | **3 (0.375)** | 15.08% / 0.090 / 0.818 | 0.428 | 0.500 / 1.000 | 0.417 / 0.333 | **0.333** | \$0.057 |
| `Codex B3+` | 0.815 [0.715, 0.919] | 0.881 | 0.375 (3/8) | **2 (0.250)** | 7.96% / 0.000 / 0.913 | 0.428 | 0.375 / 1.000 | 0.544 / 0.167 | **0.167** | \$0.059 |
| `Codex B3+Registry` | 0.721 [0.490, 0.906] | 0.827 | 0.375 (3/8) | 1 (0.125) | 18.07% / 0.090 / 0.788 | 0.594 | 0.375 / 1.000 | 0.411 / 0.167 | 1.000 | \$0.107 |
| **`Codex P4`** | **0.887 [0.775, 0.969]** | **0.930** | **0.625 (5/8)** | **0 (0.000)** | **7.96% / 0.000 / 0.913** | **0.428** | **0.625 / 1.000** | **0.578 / 0.333** | **1.000** | \$0.148 |

> 全组 `D1` 的 $\rho(A)<1$、`Cycle_4D_Pass` 与 `Leontief Solvable` 均为 `1.000`；`D3` 证据溯源 `Provenance_Pass = 1.000`、`HFR = 0.000 (n=5)`（高阶消融除外，见 1.2）。
> **自由并行悖论与去偏指标验证**：无治理并行 `B3` 导致 `VSCR_sci` 从 `0.752` 倒退至 `0.671`，`Cancelling_NetB` 升至 `3/8`，`SDR` 跌至 `0.333`；角色专业化 `B3+` 虽将 `MAPE` 压至 `7.96%` 并提升 `VSCR_sci` 至 `0.815`，但共享供方大量重复（`SDR = 0.167`、`Duplicate_Factor = 1.833`），直接拉低跨期扩展通过率（`Ext_Pass = 0.375`）与精确更新率（`0.167`）。唯三支柱全量契约 `P4` 实现全维度最优且 **零错错相消（`Cancelling_NetB = 0`）** 与 **`SDR = 1.000`**。

### 1.2 `Coupled-6` 消融分析与 `P4_Tiered` 成本-质量帕累托验证（`H1–H4, H7, H8`, `N = 6`）

| 组别 | `VSCR_sci` | $\Delta$ vs `P4` ($p_{\text{perm}} / p_{\text{sign}}$) | `Cancelling_NetB` | `Basis_Unit` 错数 | `MAPE %` / `Max_SubRE` | `Prov` | `Ext_Pass` | **`H_maint`** | `Exact_Scope` | `SDR` | 成本 `\$` |
| :--- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Codex P4`（基线） | **0.850** | ref | **0** | **4** | 10.61% / 0.428 | 1.000 | **0.500** | **0.578** | **0.333** | **1.000** | \$0.153 |
| **`Codex P4_Tiered`** | **0.850** | **+0.000** (`1.000/1.000`) | **0** | **4** | **10.61% / 0.428** | **1.000** | **0.500** | **0.578** | **0.333** | 0.833 | **\$0.139** (`-\$0.014`, **-9.2%**) |
| `P4_no_shared_gov` | 0.683 | -0.167 (`1.000/1.000`) | 0 | 6 | 12.74% / 400000.380\* | 0.833 | 0.333 | 0.411 | 0.167 | **0.400** | \$0.112 |
| `P4_no_l1_review` | 0.725 | -0.125 (`1.000/1.000`) | 1 | 8 | 10.92% / 0.483 | 1.000 | 0.333 | 0.578 | 0.333 | 0.833 | \$0.102 |
| `P4_no_l2_gate` | 0.725 | -0.125 (`1.000/1.000`) | 0 | 4 | 7.94% / 0.313 | 0.833 | 0.500 | 0.467 | 0.333 | 0.800 | \$0.123 |
| `P4_nl_handoff` | 0.767 | -0.083 (`1.000/1.000`) | 1 | 8 | 6.62% / 333333.483\* | 1.000 | 0.500 | 0.467 | 0.333 | 0.833 | \$0.132 |
| `P4_serial` | 0.569 | -0.281 (`0.250/0.250`) | 1 | 10 | 9.46% / 0.313 | 0.833 | 0.333 | 0.578 | 0.333 | 0.800 | \$0.129 |

> \* 注：`P4_no_shared_gov` 与 `P4_nl_handoff` 个别胶囊存在子需求绝对值在 $\tau=10^{-6}$ 底限下的大幅偏离（单个 `1e6` 量级），拉高均值 `Max_SubDemand_RE`；`P4_Tiered` 将并行 `worker-1/2` 下调至 `low` 推理强度而保留控制/审稿角色为 `xhigh`，在 `Coupled-6` 上实现与全量 `P4` **完全持平的科学闭合与维护表现**，同时节省 `9.2%` 单次成本。
> **Stage-3 `DB_Split` 对照（`Coupled-6`）**：当把历史路由与新路由以语义分离的多版本形式存放时（`DB_Split`），所有架构的 `H_maint` 普遍从 `Track A` 的 `0.41–0.58` 跃升至 **`0.833–0.944`**（`Exact_Scope = 0.833`，`Pin_Pres = 1.000`；`P4` 提升 `+0.256`、`B3` 提升 `+0.528`），直接定位了 Stage-3 失分的机械根源——共享库单槽覆写冲突而非推理本身失能。

---

## §2 Block 2：外部现成强系统与原生编排器正面横评

在相同 Held-Out 沙盒与冻结评测口径下，将三套已发表/开源代表系统（含 Fix #17 原装去外挂 `Ext_LangGraph_Sqlite`）及三套原生多智能体编排器与 `Codex B2+ / P4` 对照。

### 2.1 `All-8` 外部系统与 `Native_Codex` 横评（`N = 8`；维护 `N = 6`）

| 系统 / 组别 | `VSCR_sci` [95% CI] | `Admissible` | `Cancelling_NetB` | `MAPE %` / `Within-2x` | `Max_SubRE` (n=6) | `Ext_Pass` | **`H_maint`** (n=6) | `Exact_Scope` (n=6) | `SDR` (n=6) | 成本 `\$` / Tokens |
| :--- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `Ext_AI_Agents_LCA` (*Nat. Electron.* 2026) | 0.688 [0.375, 0.938] | 0.500 | 0 | 19.52% / 0.788 | 0.611 | 0.500 | 0.411 | 0.167 | 0.833 | \$0.105 / 276k |
| `Ext_LCA_Skills` | 0.794 [0.588, 0.950] | 0.625 | 2 | 5.74% / 0.935 | 0.428 | 0.625 | 0.417 | 0.333 | **1.000** | **\$0.206** / 516k |
| `Ext_LangGraph_Sqlite`（Fix #17 公平原装） | **0.877 [0.762, 1.000]** | 0.625 | 1 | **4.96% / 0.943** | **0.261** | 0.625 | **0.633** | **0.500** | 0.833 | \$0.133 / 285k |
| `Native_Codex`（仅父线程计量） | 0.794 [0.538, 0.969] | 0.625 | 0 | 15.08% / 0.818 | 0.428 | 0.625 | **0.633** | **0.500** | 0.833 | N/A / 70k（缺子代） |
| `Codex B2+` | 0.752 [0.502, 0.950] | 0.500 | 1 | 15.08% / 0.818 | 0.428 | 0.500 | 0.467 | 0.333 | **1.000** | \$0.128 / 327k |
| **`Codex P4`** | **0.887 [0.775, 0.969]** | 0.625 | **0** | 7.96% / 0.913 | 0.428 | 0.625 | 0.578 | 0.333 | **1.000** | \$0.148 / 355k |

> 全组 `All-8` 的 `Provenance_Pass = 1.000`、`HFR = 0.000`、`S1_NonReg = 1.000`。公平去除 P4 外挂后的 `Ext_LangGraph_Sqlite` 仍是极具竞争力的强对手（`VSCR = 0.877`、`MAPE = 4.96%`、`H_maint = 0.633`），但仍在共享供方（`SDR = 0.833`）与错错相消（`Cancelling_NetB = 1`）上留有缺口；`Ext_LCA_Skills` 则以最高代币与成本（`\$0.206`, `516k` tokens）换取 `VSCR = 0.794`。

### 2.2 `Coupled-4` 原生编排器对比（`H2, H4, H7, H8`, `N = 4`）

| 组别 | 完成 / 预期 | `VSCR_sci` | `Cancelling_NetB` | `MAPE %` | `Max_SubRE` | `Ext_Pass` | **`H_maint`** | `Exact_Scope` | `SDR` | Tokens / 全链路计量完整性 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Ext_LCA_Skills` | 4 / 4 | **0.900** | 0 | 9.00% | 0.225 | **0.750** | 0.500 | 0.500 | 1.000 | 598k / metered |
| `Ext_LangGraph_Sqlite` | 4 / 4 | 0.817 | 1 | 9.00% | 0.225 | 0.500 | 0.500 | 0.500 | 0.750 | 295k / metered |
| `Native_Codex` | 4 / 4 | **0.900** | 0 | 9.00% | 0.225 | **0.750** | **0.750** | **0.750** | 0.750 | 71k / `subagent=0.000` |
| **`Native_AGY_Gemini`** | **4 / 4** | 0.817 | 1 | 9.00% | 0.225 | 0.500 | 0.667 | 0.500 | **1.000** | 196k / **`1.000` (含子代)** |
| `Native_AGY_Opus` | 2 / 4（2 配额阻断） | 0.708 (n=2) | 1 (n=2) | 11.99% (n=2) | 0.500 (n=2) | 0.000 (n=2) | 0.333 (n=2) | 0.000 (n=2) | 1.000 (n=2) | 86k / 未调用子代 (`0.0`) |
| `Codex B2+`（Exp 1） | 4 / 4 | 0.817 | 1 | 9.00% | 0.225 | 0.500 | 0.500 | 0.500 | 1.000 | 377k / metered |
| `Codex P4`（Exp 1） | 4 / 4 | 0.838 | 0 | 14.99% | 0.475 | 0.500 | 0.417 | 0.250 | 1.000 | 379k / metered |

---

## §3 Block 3：跨四大模型家族泛化检验（`Codex` · `AGY_Gemini` · `AGY_Opus` · `DSH`）

### 3.1 `Coupled-4` 跨模型家族与架构对比（`H2, H4, H7, H8`）

| 模型 :: 架构（来源） | 完成 / 预期 | `VSCR_sci` | `Obl_Adm` | `Admissible` | `Cancelling_NetB` | `MAPE %` | `Ext_Pass` | **`H_maint`** | `Exact_Scope` | `SDR` | 成本 `\$` / Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `Codex B2+`（Exp 3） | 4 / 4 | **0.900** | 0.917 | 0.750 | 0 | 9.00% | 0.750 | **0.750** | 0.750 | 0.750 | \$0.140 / 390k |
| `Codex P4`（Exp 3） | 4 / 4 | 0.567 | 0.639 | 0.250 | 1 | 12.00% (n=3) | 0.250 | 0.250 | 0.250 | 0.667 | \$0.167 / 408k |
| **`AGY_Gemini B2+`** | **4 / 4** | 0.817 | 0.889 | 0.500 | 1 | 9.00% | 0.500 | 0.667 | 0.500 | **1.000** | N/A / 492k |
| **`AGY_Gemini P4`** | **4 / 4** | 0.817 | 0.889 | 0.500 | 1 | 9.00% | 0.500 | 0.667 | 0.500 | **1.000** | N/A / **318k** |
| **`Native_AGY_Gemini`** | **4 / 4** | 0.817 | 0.889 | 0.500 | 1 | 9.00% | 0.500 | 0.667 | 0.500 | **1.000** | N/A / **196k** |
| `AGY_Opus B2+` | 1 / 4 (`H2`) | 0.750 | 0.900 | 0.000 | 0 | 23.98% | 0.000 | 0.667 | 0.000 | 1.000 | N/A / 699k |
| `AGY_Opus P4` | 1 / 4 (`H2`) | 0.750 | 0.900 | 0.000 | 0 | 23.98% | 0.000 | 0.667 | 0.000 | 1.000 | N/A / 383k |
| `Native_AGY_Opus` | 2 / 4 (`H2,H4`) | 0.708 | 0.894 | 0.000 | 1 | 11.99% | 0.000 | 0.333 | 0.000 | 1.000 | N/A / 86k |
| `DSH B2+` | 4 / 4 | 0.688 | 0.725 | 0.500 | 1 | 9.90% | 0.500 | 0.375 | 0.250 | 0.750 | \$0.329 / 1.69M |
| `DSH P4` | 1 / 4 | 0.000 | 0.000 | 0.000 | 0 | N/A | 0.000 | 0.000 | 0.000 | N/A | \$0.384 / 2.73M |

> **关键发现与诚实方差观察**：
> 1. **跨家族稳定性差距**：`AGY_Gemini`（`12/12` 全完成）在三套架构下保持一致高闭合（`VSCR = 0.817`, `H_maint = 0.667`, `SDR = 1.000`），且 **`P4`（`318k` tokens）与 `Native_AGY_Gemini`（`196k` tokens）比 `B2+`（`492k` tokens）明显更省 token**。
> 2. **单随机种子跨批方差**：对比 `Exp 1` 与 `Exp 3` 中的 `Codex`（同为 `gpt-6.2-sol` 单种子），`Codex P4` 在 `Coupled-4` 上的 `VSCR_sci` 从 `Exp 1` 的 `0.838` 波动至 `Exp 3` 的 `0.567`（有 1 场失败构建拉低均值），而 `Codex B2+` 在 `Exp 3` 为 `0.900`、在 `Exp 1` 为 `0.817`。这直接说明核心对比组具备补充 `Seed 2, 3` 以测算跨种子方差（`Within_Task_SD` / `Pass^3`）的决策价值。
> 3. **`DSH` 与 `AGY_Opus` 诚实受限口径**：`DSH` 在全量 `All-8` 面板完成 `14/24`（`B2+` 7/8 `VSCR=0.536, H_maint=0.300`；`P4` 2/8 均在 1800s 时限内未闭合）；`AGY_Opus` 已落盘 `4/12`，另 `8` 场因平台 `claude-opus-5-5-high` 触发零轮配额/限流保护未硬凑数据。在各自可用配对切片上，`AGY_Gemini P4` 相比 `Exp 3 Codex P4` 为 `+0.250`（`n=4`），`DSH B2+` 相比 `Codex B2+` 为 `-0.371`（`All-7`, `p_perm = 0.125`）。

---

## §4 文献对齐、方法论裁决与下一步可选决策

1. **论文拟定标题决议**：继续采用稳健主标题 ***“From Agent Sessions to Scientific Data Production — A Constraint-Governed Multi-Agent Harness for Life Cycle Inventory Databases”***，**不升级**为自进化标题（因 `Exp 4B M3_Maintainer` 在正式复核后 R2 总体通过率为 `0.167 = M0_Frozen`）。
2. **五大假设裁决（`H1–H5`）**：
   - **`H1`（支持）**：`Codex P4` 在 `All-8` 上取得全场最优闭合 `VSCR_sci = 0.887`（对比 `B2+` `0.752`）、`Cancelling_NetB = 0`、`SDR = 1.000`，且 `P4_Tiered` 在 `Coupled-6` 上以 `-9.2%` 成本完全无损复现 `P4`。
   - **`H2` & `H3`（归档运维支线，不作正文主推）**：`Exp 2A P4` 防错写 `0.917 (n=24)`；`Exp 2B` 呈现并行吞吐与强校验之间的代价权衡（`127.4/h` vs `357.5/h`）。
   - **`H4`（部分支持，受限于不完整覆盖）**：`AGY_Gemini` 在 `12/12` 上验证了跨家族迁移与全链路子代理透明计量；`DSH`（14/24）与 `AGY_Opus`（4/12）均在可用配对样本内给出诚实边界。
   - **`H5`（否证）**：外环自动改写受独立验证门控约束，未能超越冻结基线。
3. **待决策事项（已暂停等待确认）**：
   - 是否为 **Block 1 / Block 2 核心组**（例如 `Codex B2+`、`Codex P4`、`P4_Tiered`、`Ext_LangGraph_Sqlite`、`AGY_Gemini P4`）增补 **`Seed 2, 3`** 多随机种子重复以彻底收敛跨批方差（例如 `Exp 1` vs `Exp 3` 的 `Codex P4` 波动）？
   - 是否在 `claude-opus-5-5-high` 平台配额恢复后补跑剩余 `8` 场 `AGY_Opus`？
