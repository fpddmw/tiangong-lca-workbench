# 领域能力体系设计与实验对比方案（Skill + CLI Architecture & Experimental Setup）

> [!NOTE]
> 本文档为论文 **Sec. 3（Domain-Enabled LCI Agents）**、**Sec. 5（Experimental Setup）** 及 **附录（Implementation Details）** 的唯一规范来源。
> 评测任务定义与环境底座见 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)；数据质量与评价协议见 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)。

---

## 一、统一天工领域能力体系（对应论文 Sec. 3）

正式研究放弃自研重型多角色编排框架（`Task Lead` / 看板波次 / 强制多轮角色剧本），直接将所有经验与代码整理为**原生自主智能体可直接调用的两层天工能力环境**，实现科研体系与实际数据库生产的同构：

### 1.1 两大实际组成部分
1. **天工领域工具体系（纯 TS/Node 24 [`tools/`](../tools/) + [`.venv/bin/tiangong-lci-tools`](../tools/ts/src/cli.ts) + `.venv/bin/tiangong-lca` + [`SHARED_TOOLING_GUIDE.md`](../domain/docs/SHARED_TOOLING_GUIDE.md)）**：
   - **官方基础运行时**：[`official_cli.py`](../lci_bench/official_cli.py) 与 [`bench-lca-shim.ts`](../tools/ts/src/bench-lca-shim.ts) 离线封装 `@tiangong-lca/cli@0.4.5` 与 `@tiangong-lca/tidas-sdk`，在禁用远程写库和网络的无网 macOS Seatbelt 沙盒中提供 Schema / Business / References 本地校验、Flow 查询与分类查询。
   - **原生 TypeScript / Node.js 24 统一 CLI（[`tools/ts/`](../tools/ts/) $\to$ `.venv/bin/tiangong-lci-tools`，`tools/` 下零 `.py` 文件）**：零运行时第三方依赖，直接由内建 Node `v24.19.0` + `node:sqlite` 运行；内联集成 `@tiangong-lca/tidas-sdk` 实现 `flow {contract|build|update|validate}`、`closure`（单活跃版本线 / EF 3.1 保护 / `NET_NEW_GAP` / 双语与内容卫生）、`projection`（显式质量/边界投影/直接排放账本）、`evidence-table`（JSON Pointer 与 SHA-256 校验）、`db` 与 `corpus` 只读查询，并通过统一命令入口桥接 `impact-probe` 与 `evidence-pages`。
   - **评测侧内部检查与数值求解（[`lci_bench/checks/`](../lci_bench/checks/)）**：[`cli_db.py`](../lci_bench/cli_db.py) / [`cli_commit.py`](../lci_bench/cli_commit.py) 提供原子暂存与提交；原内部 Python 检查模块（`content_hygiene.py`、`projection.py`、`references.py`、`flow_registry.py`、`cli_guard.py`）、[`evidence_pages.py`](../lci_bench/checks/evidence_pages.py) 与 [`science_probe.py`](../lci_bench/checks/science_probe.py)（基于 `trace-refs` 与 `SciPy` 稀疏求解的 `impact-probe`）收归评测包内部，不混入 Agent 工作区 `tools/`。
2. **天工领域 Skills 体系（`domain/skills/`，共 `19` 个可发现 Skill）**：
   - 直接继承 `16` 个天工官方 `tiangong-lca/agent-skills` 领域技能（去除上游仓库 CI 维护脚本 `domain/skills/scripts/`，共享脚本收口于 `tools/skill_cli/`）。
   - 将团队长期积累的真实生产经验去行政化、去重并显式升格为 **`3` 个顶层环节型领域 Skill**（自带标准 YAML `name`/`description` 触发头、CLI 动作清单与按需专题参考），并在 `8` 个相关官方 Skill 末尾通过 `## TianGong Workflow & Scientific Skills` 双向互链：
     - `lci-scientific-modeling`：入库硬边界、五级证据/估算与拒建决策、`annualSupplyOrProductionVolume` `[]` 未知规范与严格依赖顺序；下挂 3 份按需专题参考 `references/industrial-calculations.md`（溶液折纯、三重守恒、内循环、直排 `CO₂` 与联产分配）、`references/waste-treatment.md`（危废硬隔离与五大处置族）和 `references/topic-electricity.md`（中国电力与省级电网建模）。
     - `lci-supply-gap-governance`：六步缺供诊断、消费者接口优先修订、共享前景供应与合法开放边界、四段命名/`composeFlowName` 长度陷阱与 ISIC Rev.5 原则。
     - `lci-scientific-maintenance`：`Blocking` vs `Advisory`、特征因子放大深度控制、单 UUID 最新活跃版本线、EF 3.1 保护、非破坏同步修订、`CLI #425` 陷阱与 `impact-probe` 变更解释。
3. **可选解耦产物审阅插件（[`review_gate.py`](../lci_bench/review_gate.py)）**：
   - 不作为强制多角色工作流；仅在 `TianGong-Native-Audit`（及兼容的 `Autonomous-Review-Gate`）模式下，以只读 OS Seatbelt 沙盒会话对冻结候选执行最多 2 轮独立审阅与针对性返修。

### 1.2 能力边界与清洗原则
- 彻底清理 `flow-guardrails.json` 中的历史个案 UUID 黑名单（`0` 个案偏置）；
- 将历史开发者文档与未部署草案归档至 [`docs/archive/legacy-data-docs/`](archive/legacy-data-docs/)，不进入 Agent 运行时上下文；
- 所有检查脚本仅能识别特定类别的结构、计量、版本线与局部物理边界问题，**不能独自证明科学语义或供方代表性完全正确**；[`science_probe.py`](../lci_bench/checks/science_probe.py) 显式输出适用范围限制告警（如 `open_supply_chain`、`ambiguous_provider_binding`），绝不越权访问评测侧受保护清单。

---

## 二、公平底座与核心能力对照配置（对应论文 Sec. 5.1）

所有实验配置共享完全一致的：**中性工作区契约 [`SHARED_AGENTS_BASE.md`](../domain/guidance/SHARED_AGENTS_BASE.md)**、相同的 `Model–Harness Stack`（主栈 `Codex / gpt-6.2-sol`，默认 `xhigh` 推理强度；第二稳健性栈 `DSH` 或可选 `Gemini CLI`；不使用 `Claude CLI` 且严禁 `gpt-6.2-astra`）、相同的 APFS CoW 数据库沙盒与无损 `[Page N]` 一手文献池，以及统一的阶段资源信封与遥测统计。

通过 [`paradigm_configs.py`](../lci_bench/paradigm_configs.py) 与 [`workspace_assets.py`](../lci_bench/workspace_assets.py) 的三个代码级开关（`mount_tiangong_tools`、`mount_tiangong_skills`、`mount_skill_references`）与 [`preflight_workspace.py`](../scripts/preflight_workspace.py) 自动校验，实现严格的物理隔离对照：

| 配置名称（`paradigm_configs.py`） | 工具挂载 (`mount_tiangong_tools`) | Skills 挂载 (`mount_tiangong_skills`) | 新增生产参考 (`mount_skill_references`) | 门禁 / 独立终审 | 研究定位与对比意义 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`Generic-Native`** | `False` | `False` | `False` | 无 | **通用原生强基线**：开放 `.venv/bin/python`、`corpus/`、`db/`、中性读写提交与 `schemas/`，不给天工专业工具与 Skills |
| **`TianGong-Tool-Only`** | `True` | `False` | `False` | 无 | **纯工具赋能对照**：开放完整天工 CLI、构造/闭包与只读物理诊断工具，不挂载领域 Skills |
| **`TianGong-Native`** | `True` | `True` | `True` | 无 | **完整天工领域原生系统**：天工工具 + 官方 16 Skills + 3 个天工环节型 Skills（含 3 份按需专题参考），由原生 Agent 自主规划执行 |
| **`TianGong-Native-Stock`** *(可选)* | `True` | `True` | `False` | 无 | **原版官方 Skills 对照**：挂载完整工具与 16 个官方原版 Skills（不挂载 3 个新增环节 Skills 并剥离尾注），用于检验凝练工作流 Skills 的净增量 |
| **`TianGong-Native-Audit`** *(可选)* | `True` | `True` | `True` | `Closure Gate` + 独立只读终审 (`<=2` 轮) | **高质量保障增强版**：检验在完整天工系统外挂载强制门禁与 CoT 剥离独立终审的质量–成本权衡 |

*(注：旧重型工作台历史对照、调度变体 `Strict-Single-Agent` / `Native-Orchestrator` 及维护基线 `NoOp` / `DeterministicRule-Repair` 均按需作为辅助对照与附录保留。)*

---

## 三、四组核心实验设计（对应论文 Sec. 5.2–5.3）

面对 [`active_benchmark_roster.json`](active_benchmark_roster.json) 与独立测试集 `Set B`（所有跨阶段切换均清空会话记忆，仅通过持久化数据库状态交接）：

1. **实验一：整体应用能力与分层赋能（主实验，Table 1）**
   - 在冻结后的完整 `Set B` 上使用主执行栈 `Codex` 对比 **`Generic-Native`** vs **`TianGong-Tool-Only`** vs **`TianGong-Native`**，以 `SVC`（区分 `Valid Primary Deliverables` 与语义去重后的 `Additional Valid Coverage`）、`0–3` 科学质量、关键错误率、供方适用性、正确拒建率及有效产出成本回答“领域工具与 Skills 各自带来多大真实增量”。
2. **实验二：跨阶段持续建设与科学复用（Figure 2）**
   - 在真实存在上下游建设与扩展依赖的后继阶段上，对比 **`Generic-Native`** 与 **`TianGong-Native`** 的三臂数据库继承：**`Arm A`**（重置回初始库重来）vs **`Arm B`**（继承自身前序阶段产出，复用实验一结果）vs **`Arm C`**（继承经核实的正确参考上游）。
3. **实验三：上游错误传播、存量维护与下游非回归（Figure 3）**
   - **$D^+/D^-$ 受控上游错误注入**：在代表性扩展场景配对植入单一上游科学缺陷，测量缺陷识别、绕开/修复率及下游错误传播率与 LCIA 偏差；
   - **存量缺陷修复与健康对照**：复用实验一中定向修审与自主排查阶段产物，补跑 `NoOp` 与 `DeterministicRule-Repair`，评估真实缺陷检出（Judge 核实诊断）、修复成功率、健康资产保持率及不必要修改率。
4. **实验四：稳健性、效率与可选保障对照（Table 2 / 附录）**
   - **核心独立重复**：在代表性共享 `6` 簇子集上对核心配置补齐 $R=3$ 重复实验；
   - **跨 `Model–Harness Stack` 稳健性**：在第二栈（`DSH` 或 `Gemini CLI`）的代表性子集复现 `TianGong-Tool-Only` / `TianGong-Native` 核心对照；
   - **可选补充与人工校准**：按需开展 `TianGong-Native-Stock` 配对对照、冻结候选 `2×2` 交叉审阅研究（[`frozen_review_study.py`](../lci_bench/frozen_review_study.py)）以及典型任务人工 LCA 专家工时对照。

---

## 四、评测端与工程隔离规范（对应附录 Implementation Details）

1. **只读母库与 APFS 写时复制沙盒**：`datasets/_shared_snapshots/` 保持只读，每次阶段运行通过 APFS `cp -cR` 挂载隔离工作副本，前后校验根哈希。
2. **本地 FTS5 与无网 Seatbelt 边界**：`tools/` 全部科学工具及 `@tiangong-lca/cli@0.4.5` 通过 [`tool_boundary.py`](../lci_bench/tool_boundary.py) 的 `LCI_BENCH_COMMAND_QUEUE` 在 `deny_network=True` 的 macOS Seatbelt 沙盒下运行；EF 3.1 保护族索引文件不进 Agent 工作区，仅对受控科学工具只读挂载。
3. **方法设盲双异构评审与分栈偏差审计**：生产侧运行真实原生 CLI 栈，外部评价采用只读 API 异构评审（`Judge A` + `Judge B` + 争议核查 `Judge C`）及 `Set A` 人类专家校准，并通过 [`compute_judge_stack_bias_report()`](../lci_bench/scientific_judge.py) 按生产栈与配置分别报告 Judge 偏差。
