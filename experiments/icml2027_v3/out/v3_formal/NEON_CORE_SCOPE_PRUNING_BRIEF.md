# 核心主线聚焦与冗余实验裁剪指令：回归 `3-Block × D1–D7`（交接给 `1ba60eaa-4930-4085-af17-74f98438bfef`）

> **来源会话**：`e0563b8a-eab7-4043-a05a-b9eb88fa6ef3`（已获用户确认："没必要的实验直接砍了吧……你去同步吧。"）
> **主工作目录**：`/Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot`

---

## 一、立即砍掉偏离主线的冗余实验（止损聚焦）

经与用户重新复盘早期核心设计（`l2_closure_paper_blueprint.md`、`benchmark_v2_converged_plan.md`、`experimental_design_and_metrics_v22.md`）并审视 ICML Application-Driven 赛道审稿定位，决定**砍掉后来叠加的运维工程支线**：

1. **立即取消 `exp2a_external`（24 场 `LangGraph` 断电恢复测试）**：
   - 当前 `exp1_external` 已达 `20/24`，`exp2a_external` 尚为 `0`。
   - 请确保 `run_v32_external.py` 在 **`exp1_external` 跑满 `24/24`（补齐最后 4 场 `Ext_LangGraph_Sqlite`）后立即停止**，**不再跑任何 `exp2a_external` 单元**（如果当前 `task-1401` 跑的是 `--exp all`，请在 `exp1_external` 达到 `24/24` 时及时停掉或改为 `--exp exp1_ext --run --resume --approve-formal`）。
2. **正式裁剪论文主故事与主报告范围**：
   - **砍出主线**：`Exp 2A`（断电防重放）、`Exp 2B`（并发吞吐压测）、`Exp 4B / 4C`（外环自动改脚本与暂停键分诊过滤）从核心论文叙事与主报告 C 位中正式撤下；
   - **磁盘既有目录静默保留即可**：绝不再为 `Exp 2A/2B/4B/4C` 追加任何新跑批、不浪费预算；`htam` 生产台账（3,800+ 次运行与退回单）仅作为问题背景、四层含噪初始库 $\mathcal{D}_0$ 与真实错误分类学（`E-L1-1..5`, `E-L2-1..5`）的实证来源。

---

## 二、全面回归 ICML Application-Driven 三大核心

**唯一主线**：**定义「含噪开放世界科学库上的三阶段网络闭合与维护」任务场景 $\to$ 提出防抵消、表征不变的去偏七维指标（`D1–D7`）$\to$ 验证三支柱契约治理架构（`P4` / `P4_Tiered`）在指标上的机制作用与跨模型迁移规律。**

### 继续稳妥收口仅剩的 2 组核心增量运行：
1. **`exp1_external`（`24/24` 收尾）**：跑完原装去外挂 `Ext_LangGraph_Sqlite` 剩余 4 场 `Exp 1`，凑齐三大外部强对手对比（`Ext_LCA_Skills` 8 + `Ext_AI_Agents_LCA` 8 + `Ext_LangGraph_Sqlite` 8）。
2. **`exp3_agy_tiered`（`30/30` 收尾）**：继续让 `task-1400` 跑完修复了子目录证据注入后的 `AGY_Gemini`（12）与 `AGY_Opus`（12），保留 `6/6` `Codex::P4_Tiered`（`VSCR = 0.850`, `H_maint = 0.578`）。

---

## 三、重构终版汇总表与中文主报告（`3-Block × D1–D7`）

待上述两组实验（`exp1_external` 24/24 与 `exp3_agy_tiered` 30/30）全部收口后，请调度 Codex（`gpt-6.2-sol` + `xhigh`）升级汇总输出结构，突出最初锁定的核心设计：

1. **三区块（3-Block）清晰叙事结构**：
   - **Block 1：同底座受控机制梯队 + 五刀消融 + 分级算力 `P4_Tiered`**（固定 `Codex gpt-6.2-sol`，检验 `B2 -> B2+ -> B3 -> B3+ -> B3+Registry -> P4` 与 5 项单因子消融及 `P4_Tiered`）；
   - **Block 2：外部现成强系统与原生编排器正面横评**（`Ext_AI_Agents_LCA` [*Nature Electronics* 2026]、`Ext_LCA_Skills`、`Ext_LangGraph_Sqlite` [原装去外挂版]、`Native_Codex`、`Native_AGY_Gemini`、`Native_AGY_Opus`）；
   - **Block 3：跨四大模型家族泛化检验**（`Codex / GPT-6.2-sol`、`AGY_Gemini / Gemini 4`、`AGY_Opus / Opus 5.5`、`DSH / DeepSeek V4.1`）。
2. **D1–D7 正交去偏指标核心版面（严禁遗漏 `Cancelling_Error_NetB`、`H_maint` 与 `SDR`）**：
   - **`D1` 静态科学闭合**：`VSCR_sci`、`Obligation_Adm`（`Slot Recall`）、**`Cancelling_Error_NetB`（错错相消检出率）**、`Fault_Vector_6D`、四维循环判别（$\rho(A)<1$ + 微扰弹性）；
   - **`D2` 多尺度定量精度**：`MAPE / Median |RE| / Within-2x` + 子需求探针 `Max_SubDemand_RE`（防大宗物料分母稀释）；
   - **`D3` 证据与坏账诚实度**：`Provenance_Pass`、`HFR`、`Corrupt_Leak_Rate`；
   - **`D4` Stage-2 资产复用**：`Extension_Pass` + `Stage1_NonRegression`；
   - **`D5` Stage-3 双向维护（重点突出 `H_maint`）**：把对称调和主指标 **`H_maint`**（兼顾 `Update_Recall` 更新召回与 `Pin_Preservation` 历史保护不乱改，避免单看 `Exact_Scope_Update` 遗漏连续改善信号）作为 Stage-3 主指标呈现，同时保留 `Exact_Scope_Update` 布尔项与 `DB_Split` 对照；
   - **`D6 & D7` 成本帕累托与拓扑诊断**：`Attempt_Cost_USD`（突出 `P4_Tiered` 与 `B2+` / `LCA-Skills` 的帕累托优势）与非惩罚拓扑指标 **`SDR`**（共享供方去重率，直观揭露自由并行重复造公用工程问题）。
3. **可选加测前先汇报一次总表**：
   跑完上述收口并出齐 `3-Block × D1–D7` 总表后，先停下来回报完整数据，由用户与主规划会话评估是否需要给核心组补多随机种子方差（`Seed 2, 3`），不再擅自扩跑支线实验。
