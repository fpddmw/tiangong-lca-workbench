# 领域能力体系设计与实验对比方案（Skill + CLI Architecture & Experimental Setup）

> [!NOTE]
> 本文档为论文 **Sec. 3（Domain-Enabled LCI Agents）**、**Sec. 5（Experimental Setup）** 及 **附录（Implementation Details）** 的唯一规范来源。
> 评测任务定义与环境底座见 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)；数据质量与评价协议见 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)。

---

## 一、统一天工领域能力体系（对应论文 Sec. 3）

正式研究放弃自研重型多角色编排框架（`Task Lead` / 看板波次 / 强制多轮角色剧本），直接将所有经验与代码整理为**原生自主智能体可直接调用的两层天工能力环境**，实现科研体系与实际数据库生产的同构：

### 1.1 两大实际组成部分
1. **天工领域工具体系（统一 TS CLI 入口 [`tools/`](../tools/) + Python 科学计算后端 [`lci_bench/checks/`](../lci_bench/checks/) + `.venv/bin/tiangong-lca`）**：
   - **离线基础运行时**：[`official_cli.py`](../lci_bench/official_cli.py) 与 [`bench-lca-shim.ts`](../tools/ts/src/bench-lca-shim.ts) 离线封装 `@tiangong-lca/cli@0.4.5` 与 `@tiangong-lca/tidas-sdk`，在禁用远程写库和网络的无网 macOS Seatbelt 沙盒中提供 Schema / Business / References 本地校验、Flow 查询与分类查询。
   - **统一 TypeScript / Node.js 24 CLI 前端（[`tools/ts/`](../tools/ts/) $\to$ `.venv/bin/tiangong-lci-tools`，`tools/` 下零 `.py` 文件）**：零外部 npm 依赖，直接由内建 Node `v24.19.0` + `node:sqlite` 实现 `flow {contract|build|update|validate}`、`closure`、`projection`、`evidence-table`、`db` 与 `corpus`，并统一转调 Python 科学计算后端提供稀疏矩阵 `impact-probe` 与 PDF 页面提取 `evidence-pages`。
   - **评测侧内部检查与数值求解（[`lci_bench/checks/`](../lci_bench/checks/)）**：[`cli_db.py`](../lci_bench/cli_db.py) / [`cli_commit.py`](../lci_bench/cli_commit.py) 提供中立暂存与原子提交；Python 科学探测（[`science_probe.py`](../lci_bench/checks/science_probe.py)、[`lcia_regression.py`](../lci_bench/lcia_regression.py)、[`programmatic_checks.py`](../lci_bench/programmatic_checks.py)、[`state_gate.py`](../lci_bench/state_gate.py) 等）严格作为宿主机信任边界模块存在，通过 OS Seatbelt 对沙盒内原生 Agent 会话禁止直接读取与 `import`。
2. **天工领域 Skills 体系（`domain/skills/`，共 `19` 个可发现 Skill，详见 [`UPSTREAM_PROVENANCE.json`](../domain/skills/UPSTREAM_PROVENANCE.json)）**：
   - **16 个本地化适配的上游领域 Skills**：继承并本地化适配天工上游 `tiangong-lca/agent-skills`（去除上游 CI 脚本、收口 `tools/skill_cli/`，并在完整版挂载中附带 `## TianGong Workflow & Scientific Skills` 互链）。
   - **3 个研究整理的环节型领域 Skills**：将长期生产经验去个案化并结构化为 `lci-scientific-modeling`（下挂 3 份按需专题参考 `references/{industrial-calculations,waste-treatment,topic-electricity}.md`）、`lci-supply-gap-governance` 与 `lci-scientific-maintenance`；需明确区分物理硬约束与团队治理约定。
3. **可选解耦产物审阅插件（[`review_gate.py`](../lci_bench/review_gate.py)）**：
   - 不作为强制多角色工作流；仅在 `TianGong-Native-Audit` 模式下，以只读 OS Seatbelt 沙盒会话对冻结候选执行最多 2 轮独立审阅与针对性返修。

### 1.2 能力边界与清洗原则
- `P0-01` 彻底净化 [`flow-guardrails.json`](../domain/guardrails/flow-guardrails.json) 与 [`policy.json`](../domain/guardrails/policy.json)，移除全部历史个案 UUID 黑名单、`HELD_M3` 替换映射与 `poisoned_providers` 及代码层硬编码兜底；
- 将历史开发者文档与未部署草案归档至 [`docs/archive/legacy-data-docs/`](archive/legacy-data-docs/)，不进入 Agent 运行时上下文；
- 所有检查脚本仅能识别特定类别的结构、计量、版本线与局部物理边界问题，**不能独自证明科学语义或供方代表性完全正确**；非回归探针严格区分结构保持、数值可比性与科学非退化，缺证/歧义/截断如实报 `unverified`。

---

## 二、公平底座与核心能力对照配置（对应论文 Sec. 5.1）

所有实验配置共享完全一致的：**中性工作区契约 [`SHARED_AGENTS_BASE.md`](../domain/guidance/SHARED_AGENTS_BASE.md)**、相同的 `Model–Harness Stack`（主栈 `Codex / gpt-6.3-astra`，默认 `xhigh` 推理强度；第二稳健性栈 `DSH` 或可选 `Gemini CLI`；不使用 `Claude CLI`，并按团队协议退役 `gpt-6.2-sol` 与 `gpt-6.2-astra`）、相同的 APFS CoW 数据库沙盒与无损 `[Page N]` 一手文献池，以及统一的阶段资源信封与遥测统计。

通过 [`paradigm_configs.py`](../lci_bench/paradigm_configs.py) 与 [`workspace_assets.py`](../lci_bench/workspace_assets.py) 的四项代码级 fail-closed 开关（`mount_tiangong_tools`、`mount_tiangong_skills`、`mount_skill_references`、`mount_scientific_feedback`）与 [`preflight_workspace.py`](../scripts/preflight_workspace.py) 自动校验，实现严格的运行时权限与能力隔离对照（6 个核心组共用同构中立引导文案，主表仅保留下列核心配置；遗留基线仅保留在附录/历史兼容中，不计入主实验对比）：

| 配置名称（`paradigm_configs.py`） | 工具 (`tools`) | 16 适配 Skills | 3 工作流 Skills | 科学反馈 (`closure`/`projection`/`impact-probe`) | 门禁 / 独立审阅 | 研究定位与对比意义 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`Generic-Native`** | `False` | `False` | `False` | `False` | 无 | **通用原生强基线**：开放 `.venv/bin/python`、`corpus/`、`db/`、中性 I/O 与 `schemas/`，OS Seatbelt 禁止直接调用作者科学模块与天工工具 |
| **`TianGong-Tool-Only`** | `True` | `False` | `False` | `True` | 无 | **复合工具 + 反馈对照**（捆绑领域工具与可执行反馈，非单因素归因） |
| **`TianGong-Native-Stock`** *(主实验必跑)* | `True` | `True` | `False` | `True` | 无 | **上游适配 Skills 基线**：挂载完整工具与 16 个本地化适配的上游 Skills，用于剥离既有基础架构与本研究工作流知识的净增量 |
| **`TianGong-Native-NoScientificFeedback`** | `True` | `True` | `True` | `False` | 无 | **科学反馈因果消融**：保留 CRUD/检索/`flow`/全部 19 Skills，仅剥离 `closure`/`projection`/`impact-probe` 等可执行科学反馈 |
| **`TianGong-Native`** | `True` | `True` | `True` | `True` | 无 | **完整天工领域环境**：全套工具、科学反馈与 19 个领域 Skills |
| **`TianGong-Native-Audit`** | `True` | `True` | `True` | `True` | `Closure Gate` + 只读审阅 (`<=2` 轮) | **复合门禁 + 审阅对照**（同时引入提交门禁与只读独立审阅，衡量联合可靠性–成本权衡） |

*(注：`Budget` 采取调用间额度拦截 + 事后遥测全量审计，固定模型/Harness/推理强度/并发/墙钟上限与重试策略，并如实汇报所有超支、失败及 `formal_endpoint_available=False` 轨迹；`TianGong-Tool-Only` 与 `TianGong-Native-Audit` 作为复合机制对照解释，不将组合差异归因于单个开关。)*

---

## 三、冻结后的核心实验设计（对应论文 Sec. 5.2–5.3）

面对按 [`sync_frozen_roster.py`](../scripts/sync_frozen_roster.py) 自动锁定自磁盘的真实 `Set B` 规模（**`9` 个物化 Episode / `16` 阶段**：`6` 严格清洁核心组 + `3` 补充组，剔除 `3` 个未就绪候选；其中多阶段 Episode 为 `5` 个、`7` 次跨阶段转换、`2` 个含三阶段维护场景；所有跨阶段切换均清空会话记忆并校验 `state_lineage.json`）：

1. **实验一：领域知识与可执行反馈对科学生产的影响（主实验，Table 1）**
   - 在冻结后的 `Set B` 上使用主执行栈（`Codex / gpt-6.3-astra`）配对运行 5+1 核心消融矩阵（每 Episode `R >= 3` 次独立重复，集群配对检验 + Bootstrap CI），以 **科学有效主需求完成率（`Valid Primary Task Completion`）**、`Decision Accuracy / Correct Abstention`、`Critical Error Rate`、`Verified Non-Regression`、`Unverified Protection Rate` 及 `Valid Primary Tasks per Budget` 为核心指标。
2. **实验二：跨阶段持久化复用与因果错误传播（机制研究与受控因果实验，Figure 2 & Figure 3）**
   - 对比 `Generic-Native`、`TianGong-Native-NoScientificFeedback` 与 `TianGong-Native` 在 **`Arm A`（重置 `D₀`）** / **`Arm B`（继承真实前序产出 `D_{t-1}` + `X_t`）** / **`Arm C`（通过 [`causal_arms.py`](../lci_bench/causal_arms.py) 晋升的核实正确上游）** 下的复用净收益、缺陷积累与历史错误传播；结合 [`causal_injection_specs.json`](../datasets/inventory/causal_injection_specs.json) 定义的配对受控单缺陷注入（$D^+/D^-$）与存量维护（复用 + `NoOp` / `DeterministicRule-Repair`）。鉴于 `Set B` 独立多阶段簇样本为 `5`（`4` 严格清洁），跨阶段发现定位为**受控因果机制证据与深度案例剖析**，谨慎边界化跨行业人口统计学外推。
3. **实验三：跨模型–宿主栈稳健性与专家校准（Table 2 / 附录）**
   - 在第二栈（`DSH` 或 `Gemini CLI`）关键子集复现核心消融对比，检验发现是否稳健跨栈成立；并汇报冻结前 `Set A` 专家校准（`κ`/`α`/`FAR`/`FRR`/表达不变性）与 `Set B` 分层抽样人工盲审结果。

---

## 四、评测端、冻结门槛与诚实披露规范（`P2-01`..`P2-08`）

1. **只读母库、APFS CoW 沙盒与状态谱系**：`datasets/_shared_snapshots/` 保持只读，`prepare_stage_run()` 与 `execute_stage_run()` 默认均强制执行 `preflight()`（`require_preflight=True`），控侧冻结 `frozen_public_goal.json` 与全量输入哈希（覆盖 `public_goal.json`、`STAGE_TASK.json`、`corpus/catalog.json`、`corpus/docs/*`、`pre_revision_candidates/*`），并在 Arm B/C 跨阶段转换前后强制核验 `state_lineage.json`（含 `arrival_delta_sha256`、`parent_state_sha256`、`result_state_sha256`）及 OS Seatbelt 对 `tests/`、`pool_adapters/`、`domain/` 与 `sandbox_store/delta_scanner.py` 的只读封禁；
2. **网络策略与隔离披露**：当前 macOS `sandbox-exec` 沙盒对科学工具强制 `deny_network=True` 并隔离 EF 3.1 索引与内部科学模块；Agent 主会话保留上游模型 API 连通性（已在 `telemetry` 中显式记录 `network_policy`）。长期复现将扩展至 Linux 容器隔离；
3. **研究历史与局限坦诚披露**：论文正文与附录将明确披露 `Set A` 开发期曾尝试后因过防御而淘汰重型 Workbench 的探索过程，如实说明官方 `@tiangong-lca/cli` 与 16 个基础 Skills 继承自团队上游、科学探针存在有界遍历上限、实验集中在 LCI 科学数据库领域且实际商业模型随时间可能演化（记录运行日期与版本）。
