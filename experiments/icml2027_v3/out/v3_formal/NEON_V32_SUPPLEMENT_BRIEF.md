# ICML 2027 v3.1 → v3.2 增量补强与指标对齐协调简报（交接给 AGY Neon 协调会话 `1ba60eaa-4930-4085-af17-74f98438bfef`）

> **来源会话**：`e0563b8a-eab7-4043-a05a-b9eb88fa6ef3`（经用户明确授权：由既有 AGY Neon 协调会话 `1ba60eaa-4930-4085-af17-74f98438bfef` 统筹调度，主对话不直接向 Codex 派工）。
> **主工作目录**：`/Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot`

---

## 一、执行顺序与冻结红线

1. **严格等待收口再做增量扩展**：
   - 先等当前后台 `task-1075`（`Exp 3` `DSH` 恢复批次）自然跑完收口。
   - **完整保留所有既有正式结果**：`out/v3_formal/exp1` (`144/144`)、`exp2a` (`144/144`)、`exp2b` (`36/36`)、`exp3` (`Codex 32/32 + DSH 24`)、`exp4b`（其中 `M0_Frozen`/`M1_Memory`/`M2_Instruction`/`Generic_Repair` 已完成结果）、`Exp 4A`/`Exp 4C`，**绝不触发已有 `result.json` 的缓存/指纹失效**；所有新增外部基线、AGY 与分级试验均写入独立子目录或增量单元。
2. **绝对冻结边界**：
   - **零修改**：`evaluate_capsule_v3.py`、`capsules_v3_heldout/*/private/*`、`workloads_v3/exp4b_historical_evolution/*/private/hidden_eval_cases.json`。
   - **双仓禁止触碰**：`/Users/a17919/Documents/ChatGPT/htam` 与 `/Users/a17919/Documents/ChatGPT/tiangong-lca-workbench` 保持零写入、零 git 锁、零 `.env` 读取、零杀全局 `dsh`/`codex`/`devin` 进程。
3. **研发与审计分工**：
   - 所有 Python 适配、基线封装、配置更新、统计汇总与绘图脚本均由协调会话委派给 Codex（`gpt-6.2-sol` + `xhigh`，严禁 `gpt-6.2-astra`；复用既有实现线程如 `01a23c56-60f5-7652-95a5-9d4175d6c92a` 无需重走派工单确认；若需新建线程，按全局规则先在对话中向用户展示 Codex 派工单并等待确认）。
   - 协调会话负责代码公平性、无剧透泄漏（`spoiler_hits == 0`）、沙盒隔离与读回对账审计。

---

## 二、增量补强清单（4 项共 `84` 场，逐项对齐论文故事线）

### 补强项 1 + 2：引入 3 个外部现成强基线（共 `48` 场）
- **核心约束**：全部采用与主矩阵完全一致的底模 `Codex (gpt-6.2-sol)`、一致的 `public_task/` 受控证据池、一致的 `seatbelt_v3` 沙盒、同等 Token/轮次预算与冻结评测器；输出至独立目录 `out/v3_formal/exp1_external` 与 `out/v3_formal/exp2a_external`（不改动原 `exp1`/`exp2a` 缓存）。
- **三组外部强对手**：
  1. **`Ext_LCA_Skills`（GitHub 开源 `SDAI-institute/LCA-Skills`，`8` 场 `H1–H8 Track A`）**：
     - 拉取开源仓库并锁定具体 commit SHA（记录于 `out/v3_formal/RUNNER_FIX_LOG.md`），原汁原味挂载其 `lca-scope` → `lca-inventory` → 只读 `lca-review`（`G0–G5` 门控 `SKILL.md` 链），绑定同一局部校验工具运行三阶段。
  2. **`Ext_AI_Agents_LCA`（Zhang et al., *Nature Electronics* 2025，`iamZhihanZhang/AI-Agents-for-LCA` 双智能体架构，`8` 场 `H1–H8 Track A`）**：
     - 基于官方 `openai-agents` SDK（或同等无偏 Handoff 适配层）忠实复现其 `agents_for_lifecycle_inventory` 中的 `LCA Expert Evaluator Agent ↔ Stakeholders Data-Mining Agent` 多轮交互补全与审查循环，接入同一 `public_task/` 证据池与计算校验工具。
  3. **`Ext_LangGraph_Sqlite`（官方 `LangGraph` + `SqliteSaver`，`8 + 24 = 32` 场）**：
     - 安装并直接调用官方 `langgraph` 与 `langgraph-checkpoint-sqlite` 包，搭建标准 `Supervisor → Branch Workers → Validator` 状态图并启用 `SqliteSaver` 持久化检查点：
       - **子项 A（`8` 场）**：`H1–H8` `Track A` 三阶段建库/复用/更新；
       - **子项 B（`24` 场）**：`Exp 2A` 全部 24 个跨会话交接、并发锁与 `Crash-after-Write`（含 `commit_ack_lost`）场景，实证对比通用内存节点检查点重放 vs. `P4` 写前操作账本 + SHA-256 读回对账在重复写入污染上的本质差异。

### 补强项 3：解除 `P0-2` 对 `AGY_Gemini` / `AGY_Opus` 的封锁（含原生 Orchestrator 模式）+ 跨级协调降本版 `P4_Tiered`（共 `30` 场）
- **授权与安全审计**：
  - 用户已正式批准在 `Exp 3` 中启用 `AGY_Gemini`（`gemini-4-neon-high`）与 `AGY_Opus`（`claude-opus-5-5-high`），输出至独立目录 `out/v3_formal/exp3_agy_tiered`（或增量单元）。
  - 保留并强制执行 `native_bench/agy_driver.py:inspect_transcript()` 对每轮（含所有子代理）`transcript_full.jsonl` 的事后路径白名单与禁网审计（严格核验 `0` 越界读取/写入、`0` 联网搜索、会话结束后 `archived=True`）。
- **开跑前必做的单题写盘冒烟核查（非常关键）**：
  - 因 `gemini-4-neon-high` 默认运行 `Plan → Execute` 两阶段切换（首轮调 `exit_plan_mode` 后切换执行模型写文件），正式批量跑前**必须先执行 1 次真实写入 `out/submission.json` 的端到端冒烟**，确认 `agy_driver.py` 的 `RUN_STATE_IDLE` 轮询不会在 Plan 切 Execute 间隙提前截断，且子代理/多模型观测与 Token 统计完整无遗漏。
- **具体测试矩阵（`30` 场）**：
  1. **`AGY_Gemini`（`12` 场）**：在 4 道强耦合核心胶囊 `H2, H4, H7, H8`（`Track A`）上跑 `Native_AGY_Gemini`（官方原生 Orchestrator 模式）+ `B2+` + `P4`；
  2. **`AGY_Opus`（`12` 场）**：在 `H2, H4, H7, H8`（`Track A`）上跑 `Native_AGY_Opus`（官方原生 Orchestrator 模式）+ `B2+` + `P4`；
  3. **`P4_Tiered`（`6` 场，回应“强主审把关 + 轻量工人降级协调”）**：`lead`、`l1-reviewer`、`l2-repair` 使用强推理模型（`gpt-6.2-sol` `xhigh`），并发分支 `worker-1 / worker-2` 降级使用轻量快速模型（或低推理开销档），跑 `Coupled-6`（`H1, H2, H3, H4, H7, H8` `Track A`），检验双层门控兜底能否守住闭合准确率并显著削减 `Exp 2B` 测出的 3 倍治理开销。

### 补强项 4：修复 `Exp 4B` `M3_Maintainer` 的 0 轮返工死锁并重跑 `M3`（`6` 场）
- 仅针对 `native_bench/live_exp4b_runner.py` 的 `M3_Maintainer` 分支做如下微调（零修改 `hidden_eval_cases.json` 与 `M0/M1/M2/Generic_Repair` 已完成结果）：
  1. 将未修改的 `base_module.py` 一并放入 `verifier.inbox` 供 diff 对照；
  2. 当 `verifier` 给出拒签或修改意见时，允许 `patcher` 读取审查意见执行 **最多 1 轮有界修订（1 bounded revision turn）**，再交由 `verifier` 二次复核并通过反例 + 正常控制 + 非重放安全探针门控。
- 对 `S1–S6` 仅重跑 `M3_Maintainer`（`6` 场 × `2` 轮）。

---

## 三、统计总表与文献客观指标全面对齐（更新 `aggregate_v31_campaign.py` 与汇报文档）

从现有及新增 `result.json` 底层字段直接提取并并列报告以下有明确学界背书的客观指标（**无需重跑任何已完成实验**），更新 `FINAL_EMPIRICAL_TABLES_V31.*` 及 `icml2027_v31_empirical_results_report.md`：

1. **最终核算偏差：`MAPE` / `Median |RE|` / `Within-2x Rate`**
   - 文献对齐：**Zhang et al. (*Nature Electronics* 2025, `AI-Agents-for-LCA`)** 与 **Rao et al. (`PCFBench`, 2026, `arXiv:2608.27716`)**。
2. **清单要素完整度：`Inventory Slot Recall / F1`（对应 `Obligation_Adm`）**
   - 文献对齐：**Deng et al. (`AutoPCF`, AAAI 2024)**、**Balaji et al. (`Flamingo`, ACM JCSS 2024)** 与 **Rao et al. (`PCFBench`, 2026)**。
3. **物理守恒与防抵消：`Mass & Dimensional Conservation Rate` + `Cancelling-Error Rate`**
   - 文献对齐：**Rao et al. (`PCFBench`, 2026)**、**Preuss, Alshehri, & You (*J. Cleaner Prod.* 2024)** 与 **ISO 14044**。
4. **多工序/循环网络可解性：技术矩阵谱半径 $\rho(A) < 1$ 与 Leontief 闭合 $g = B(I-A)^{-1}f$**
   - 文献对齐：**Heijungs & Suh (2002)**。
5. **跨阶段维护与外环修复演化：`Fail-to-Pass`（`Active Route Update`）+ `Pass-to-Pass`（`Pinned Non-Regression`）**
   - 文献对齐：**Jimenez et al. (`SWE-bench`, ICLR 2024)**。
6. **联合科学闭合率 `VSCR` + Bootstrap 95% 置信区间 + 配对显著性检验**。
