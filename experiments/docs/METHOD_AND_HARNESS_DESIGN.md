# 多智能体系统设计与实验对比方案（Agent System Design & Experimental Setup）

> [!NOTE]
> 本文档为论文 **Sec. 3（Agent System Design）**、**Sec. 5（Experiments）** 及 **附录（Implementation Details）** 的唯一规范来源。
> 评测任务定义与环境底座见 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)；数据质量与任务完成度评价见 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)。

---

## 一、多智能体工作系统设计：`LCI-Workbench`（对应论文 Sec. 3）

### 1.1 从真实建库需求出发的设计依据
`LCI-Workbench` 并非为了展示抽象多智能体机制而搭建，而是源于持续建设与维护 LCI 数据库时的现实工程挑战：

| 真实 LCI 建库中的常见困难 | `LCI-Workbench` 的对应处理方式 |
| :--- | :--- |
| 一个工业场景往往包含多个上下游耦合的过程 | 允许在多目标场景下先理清任务范围与共享物料接口，再并发开展各过程建模 |
| 建模粒度与数据来源无法在动手前事先写死 | 由数据作者自主阅读一手文献与既有数据库，自主决定过程拆分、合理推导口径或诚实拒建 |
| 不同作者对共享中间件与供方边界的理解易冲突 | 在多过程耦合场景由协调者对齐共享物料接口与边界要求，不包办具体科学建模 |
| 作者容易在连续建模中遗漏单位换算、边界或代表性错误 | 在作者推理过程隔离的条件下，引入独立审查者直接核对一手文献与数据库并反馈修订 |
| 新建与修订过程需要合规合入既有数据库并兼容下游 | 统一提供全库检索、TIDAS 校验、通用质量检查与原子写入工具 |
| 后续任务需要理解前序数据集的适用边界 | 要求在标准原生字段中保留科学依据、假设与适用范围说明 |

### 1.2 领域知识、工具适配与通用检查器清洗
所有工作都建立在标准 TIDAS 数据结构与现实领域工具之上。系统为智能体提供：
1. **标准数据与专业知识**：面向原生 TIDAS/ILCD 格式（`Process`、`Flow`、`LifecycleModel`、`Source`）的 `17` 个共享领域科研 Skills（`shared_domain_skills/`），涵盖证据抽取、过程构建、流与过程查重、模型编排与双语翻译等；`LCI-Workbench` 另加载 `2` 个协同流程 Skills（`workbench-card-runner`、`workbench-package-lead`），完整分拣清单见 [`SKILLS_PARTITION_MANIFEST.json`](../dataset_inventory/SKILLS_PARTITION_MANIFEST.json)。
2. **数据与文献访问工具**：全量背景数据库检索与精确版本读取（SQLite+FTS5）、上下游引用依赖追踪、无损分页一手文献全文（`[Page 1..N]`）检索与读取，以及 `@tiangong-lca/cli` 结构校验与原子写入接口。
3. **五分类清洗后的通用科学质量检查工具**：将真实生产工作台规则按五类语义严格清洗并固化于 [`RULE_AUDIT_MANIFEST.json`](../dataset_inventory/RULE_AUDIT_MANIFEST.json)，剥离一切运营规则与历史个案偏置，确保工作台仅依赖通用 LCA 规律检查：

| 规则类别 | 代表条文 | 离线实验处置方式 |
| :--- | :--- | :--- |
| **1. 通用科学硬约束** | `elementary-emission-as-input`（禁止排放类基本流作输入）、`exchange-unit-mismatch`（单位量纲匹配）、`ef31-protected-mutation`（EF 3.1 基础流保护）、`missing-target-qref` 与引用完整性 | **保留为阻断性检查** |
| **2. 条件化边界规则** | `unclosed-new-flow`（新生流自产自销闭环检查） | **改为条件触发**：仅当声明为包内自产自销中间流却未闭环时提示阻断；独立单元过程或部分终止系统按声明边界合法保留外部接口时直接放行 |
| **3. 平台运维规则** | `invalid-console-action-json`、看板状态码、账号/OAuth 与线上发布校验 | **彻底剥离** |
| **4. 历史个案 UUID 黑名单** | 原 `flow-guardrails.json` 中硬编码的 `35` 个历史个案 UUID（含特定废物流与历史受污染供方名单） | **彻底清空（`0` 个案 UUID）** |
| **5. 启发式文风建议** | 双语长段落润色告警与经验比例预警 | 降级为非阻断参考提示，消除无效文字返修循环 |

### 1.3 多智能体工作方式：三项设计选择
基于实际生产磨合经验，`LCI-Workbench` 尝试在“完全放任多智能体自由发挥”与“逐步骤写死建模流水线”之间采取一种中间组织方式。其工作模式围绕**三项设计选择**组织（**注：它们是源自生产经验的系统设计假设，而非已被事先证明的普遍结论，具体在何种任务下有效由第 5 节实验检验**）：

- **自主执行（Autonomous execution）**：系统不预先规定死板的过程拆分模板、固定计算顺序或唯一数据来源。数据作者自主检索全量数据库与一手文献，决定复用已有资产还是新建过程、采用原表直读还是物理推导/透明工程估计，或在确实缺少核心依据时给出有据拒建。
- **明确分工（Clear responsibilities）**：
  - **协调者（`Task Lead`，[`roles/task-lead.md`](../method_workbench/roles/task-lead.md)）**：负责复杂多目标任务拆分、识别独立目标与耦合过程链、对齐跨任务共享物料与保护边界，并严禁越位代写单卡过程数据；对于单卡或独立任务则尽量精简协调开销。
  - **数据作者（`Data Author`，[`roles/data.md`](../method_workbench/roles/data.md)）**：负责具体文献核查、过程构建与修订，在本地自查无误后主动提交审查申请。
  - **独立审查者（`Independent Reviewer`，[`roles/reviewer.md`](../method_workbench/roles/reviewer.md)）**：负责检查作者易忽略的单位换算、质量/元素平衡、供方代表性、边界声明及对既有下游资产的影响；审查者在只读受限环境中工作，能直接查读原始文献、全量数据库与数据集内嵌科学说明，但不接触作者的内部推理对话，避免互相附和。
- **必要约束（Limited coordination constraints）**：系统只对共享物料接口、基础科学质量不变量检查、以及审查未通过前不得写入持久化数据库这三个环节施加边界约束，而不替智能体规定具体的科学求解过程。

### 1.4 检查、修订与入库执行流程
```text
阶段任务目标 + 当前背景库工作副本 + 当前合法可见一手文献
   │
   ├──▶ [1] Task Lead：梳理任务范围与跨过程共享物料接口（单卡任务直接简派）
   │
   ├──▶ [2] Data Author：自主检索数据库与一手文献、完成建模或修订，可主动运行通用自检
   │         │
   │         ▼ [3] 质量检查 + Independent Reviewer：
   │             • 执行通用科学质量检查与物理/引用核对
   │             • 独立只读审查者直接回查原文与全库，给出明确修改意见
   │         ▲
   │         └── 若未通过，Author 针对阻塞问题修订后复审（离线实验设上限 max_review_rounds = 2）
   │
   └──▶ [4] 写入当前阶段工作数据库，供后续阶段复用与外部独立评价
```
- **内部检查与外部科学有效性的严格区分**：工作台内部的检查通过与审查通过，只代表产物满足系统的入库工作流要求（作者与内部审查者仍可能受同一模型能力局限而漏掉隐蔽科学错误）。所有参评系统的最终科学质量统一由 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) 下的外部设盲评价测定，**绝不拿工作台内部通过率替代外部评测分数**。

---

## 二、公平共享底座、五维变量边界与参评系统（对应论文 Sec. 5.1）

### 2.1 五维正交实验变量与 `Model–Harness Stack` 结论边界
为避免把不同执行引擎与底层模型的混杂效应误归因于单纯模型能力，本实验显式区分五类独立变量，并在论文中严格界定 `Model–Harness Stack`（模型与宿主执行环境组合）的结论边界：

| 实验变量 | 允许配置与受控范围 |
| :--- | :--- |
| **1. 基础模型（Foundation Model）** | `gpt-6.2-sol`（默认 `xhigh` 推理强度）、`deepseek-v41-1M`、`gemini-2.5-pro`（可选） |
| **2. Agent Harness（宿主执行环境）** | `Codex`（官方 CLI）、`DSH`（DeepSeek Harness）、`Devin`（仅作为真实生产执行环境，不冒充独立基础模型家族）、`Gemini CLI`（可选补充）；`Claude CLI` 明确不纳入正式实验 |
| **3. 智能体组织方式（Organization）** | `DirectAutonomous`（保留原生子代理）、`ModularRAG-LCA`、`RolePipeline-MAS`、`LCI-Workbench`，及 `Strict-Single-Agent`、`Native-Orchestrator`、`Autonomous-Review-Gate` 等机制对照 |
| **4. 角色算力路由（Role Routing）** | 同构栈（`homo-codex` / `homo-dsh` / `homo-gemini`，严禁跨模型兜底） vs 真实生产异构路由（`wb-production`，预先固定池优先级并仅允许可审计的传输层失败兜底） |
| **5. 统一阶段资源信封（Budget Envelope）** | 默认采用**自然跑完模式（Natural-Completion Mode）**：不设累计并发工时限流或人工 Token 封顶，仅保留 `14400s`（4 小时）防死锁墙钟底线；全程精确记录父+子会话完整 Token、累计智能体工时与挂钟耗时入效率维度 $E$ |

> [!IMPORTANT]
> 从 `Codex + GPT-6.2-sol` 切换至 `DSH + DeepSeek-V4.1` 或 `Gemini CLI` 时，基础模型、系统提示词、工具调用机制与上下文调度同时发生变化。因此，跨栈复现证明的是 `LCI-Workbench` 在不同 **Model–Harness Stacks** 下的稳健性，而非严格剥离 Harness 的纯基础模型泛化；同时 **不使用 `Claude CLI`**，外部评审端通过具备只读工具能力的独立 HTTP API（如 `Gemini API` + `OpenAI API` + `DeepSeek/独立 API`）运行。

### 2.2 所有参评系统平等共享的中立底座
为避免把通用基础设施优势误归因于特定系统设计，在同一宿主对照矩阵内所有参评系统共享完全一致的基础环境与工具：
1. 相同的 `Model–Harness Stack` 及同一套按阶段统一配平的资源信封上限（废除各步骤按比例硬切超时或各角色重复给满预算的不对等逻辑）；
2. 相同的 APFS 写时复制隔离沙盒（挂载完整不可变背景库，允许 SQLite+FTS5 全量检索、版本查询、引用追踪与原子写库接口）；
3. 相同的当期合法一手文献全文（完整原始 PDF 与 `[Page 1..N]` 无损解析文本）；
4. 相同的 **`17` 个共享领域科研 Skills**；
5. **同等的主动自检权限（`voluntary_scientific_checker = True`）**：任何系统（含基线与消融组）均可在建模过程中主动调用同一套清洗后的通用质量检查与计算工具，差异仅在于是否存在协调职责、独立只读审查或写入前强制核查约束。

### 2.3 参评工作方式、机制消融与三阶原生调度对照（对应论文 Table 1 & Table 4）
需要说明的是，四类主参评系统在任务分解、角色分工、审查隔离与流程固定程度上同时存在多维度差异，它们构成**四个实际的工程工作方式对照，而非单变量连续谱**：

| 参评系统 / 对照组 | 定位与工作机制特征 | 与其他系统的核心区别 |
| :--- | :--- | :--- |
| **`DirectAutonomous`** | 配备全套共享数据库/文献工具、`17` 领域 Skills、通用自检工具且**完整保留宿主原生子智能体自主调度能力**的强通用自主基线 | 绝不人工阉割子代理能力；无 Workbench 强制跨卡契约、写入门禁或 Seatbelt 只读独审 |
| **`ModularRAG-LCA`** | 按“文献检索 $\to$ 数值抽取 $\to$ 背景匹配 $\to$ Schema/单位自检与修复闭环”顺序组织的过程建模流水线 | 采用预先规定的模块化步骤顺序处理过程建模，各步按阶段剩余资源信封动态执行 |
| **`RolePipeline-MAS`** | 具备“任务规划 $\to$ 数据作者 $\to$ 协同审阅修订”多角色分工与交互审阅循环的多智能体基线 | 规划与审阅同处开放协作上下文（不强制只读隔离），无写入前强制质量门禁与 $H_t$ 哈希落库 |
| **`LCI-Workbench`** | 本文设计的多智能体工作系统（`Task Lead` 动态拆卡与依赖波次协调 + 并行多 `Data Author` + 隔离 CoT 剥离只读 `Independent Reviewer` + 按卡入库前 `Closure Gate` 与波次后动态桥接扩展） | 在保留作者求解自由度的前提下，提供共享边界流契约、OS-Seatbelt 只读独审、硬门禁与 $H_t$ 原子提交 |
| **`Strict-Single-Agent`** | 在同一宿主上**显式关闭原生子代理/多智能体开关**的严格单智能体对照（与 `Native-Orchestrator`、`LCI-Workbench` 配对运行） | 对比 `A -> B` 度量官方原生多智能体调度的增益；校验子代理调用计数为 `0` |
| **`Native-Orchestrator`** | 在同一宿主上**显式开启官方原生多角色/子代理调度**（优先 `Codex` 原生 `multi_agent`），配备全套共享 `17` 技能与自愿质检，但不施加工作台专有治理 | 对比 `B -> C` 度量领域协调、OS-Seatbelt 只读独审与硬门禁相对于官方原生调度的增量价值 |
| **`Autonomous-Review-Gate`** | 给完整 `DirectAutonomous` 直接外挂强制 `Closure Gate`、OS-Seatbelt 剥离 CoT 只读独审与 $H_t$ 哈希落库（原别名 `SingleAuthor-Gated`），**不设 `Task Lead`** | 单变量检验“仅靠门禁与独审、不要领域协调”是否已经足够 |

---

## 三、面向 `RQ1–RQ5` 的五表实验矩阵、校准门与公平性规范（对应论文 Sec. 5.2–5.3）

面对 [`active_benchmark_roster.json`](active_benchmark_roster.json) 选定的测试集 **`Set B`（`12` 个独立场景簇 / `22` 个自然阶段 / `71` 个核心目标；并列汇报 `9` 个严格零接触簇与全集 `12` 簇）**，所有跨阶段运行在阶段切换时**强制清空所有对话记忆与上下文缓存，仅允许通过持久化数据库状态交接**。

### 3.1 `Set A` 预注册校准门与 `M1 / M2` 冻结规则
- **主力底座 `M1` 选择规则**：`Codex (gpt-6.2-sol, xhigh)` 为首选主实验栈 `M1`（`DSH (deepseek-v41-1M)` 为 `M2`，`Gemini CLI` 为可选 `M3`）。但正式冻结前必须先通过 **`Set A`（`4` 场景 / `6` 阶段 / `19` 参考条目）** 实测校准吞吐、完成率、额度稳定性、统一预算控制与**父+子会话完整遥测非零率**。
- **确定性切换与配对约束**：若 `Set A` 实测确认 `Codex` 额度无法稳定完成 `Set B` 全量 + 核心 `R=3` 重复，则在**进入任何 `Set B` 跑批前**将 `M1` 切换为 `DSH`、`M2` 设为 `Codex`（**严禁按 `Set B` 谁分高倒选 `M1`**）。无论谁作 `M1`，Table 4 的 `Codex Native-Orchestrator` 均只与同一 `Codex` 栈下的 `DirectAutonomous`、`Strict-Single-Agent` 与 `LCI-Workbench` 配对比较。
- **共享 `6` 簇 / `12` 阶段子集锁死时机**：在依据 [`SET_B_V3_READINESS_INVENTORY.md`](../dataset_inventory/SET_B_V3_READINESS_INVENTORY.md) 完成 `Set B` 全部 `12` 簇一手文献与 `v3` 包构建后、任何系统运行 `Set B` 前，一次性冻结全套次级实验共用的 **`6` 簇 / `12` 阶段分层代表子集**（含完整阶段依赖）及其嵌套的 **`4` 簇 / `8` 阶段多目标官方调度切片**，避免按表挑任务。

### 3.2 五张核心实验表总览（`224` 核心阶段次 / `280` 推荐阶段次）

1. **Table 1（主实验：完整系统对照，核心 `88` + 推荐 `R=3` 重复 `48`）**：
   - 在 `Set B` 全量 `12` 簇 / `22` 阶段上，使用同一同构主栈 `M1` 对比 `DirectAutonomous`（保留原生子代理）、`ModularRAG-LCA`、`RolePipeline-MAS` 与 `LCI-Workbench`（`88` 阶段次）；并在共享 `6` 簇 / `12` 阶段上对核心两组（`DirectAutonomous` vs `LCI-Workbench`）补齐 `R=3` 独立重复（`+48` 阶段次，不因扩展第三模型而牺牲核心重复）。
2. **Table 2（跨阶段复用与上游错误传播，核心 `52`）**：
   - 聚焦 `RQ2`：在全部 `8` 个多阶段包的 `10` 个后继阶段转换上对比 **`Arm A`（初始库重来） / `Arm B`（继承自建上游，复用 Table 1） / `Arm C`（核实上游参考）**（`40` 阶段次），并在多阶段上游做结构对齐的 **`D+ / D-` 受控错误注入配对实验**（`12` 阶段次），实测错误跨阶段传播与被拦截比例。
3. **Table 3（存量数据库维护专项，核心 `4` + 可选模式对照 `8`）**：
   - 聚焦 `RQ3`：复用 Table 1 在 `4` 个维护阶段上的产物，增设 `NoOp` 与 `DeterministicRule-Repair` 基线（`4` 阶段次），检验缺陷真诊断、真修复与健康对照保真率（跨阶段新证据修订 `M2` 与存量拓扑/审核缺陷修复 `M1` 区分分析，可对核心两组额外增加 `targeted_repair_with_review` vs `autonomous_diagnosis` 双输入对照 `+8`）。
4. **Table 4（机制消融与 `A -> B -> C` 官方调度对照，核心 `44` + 推荐 `8`）**：
   - 聚焦 `RQ4`：在共享 `6` 簇 / `12` 阶段上运行三项机制消融 **`LeadAuthor-NoClosureGate`**（保持自愿检查）、**`LeadAuthor-NoReview`**、**`Autonomous-Review-Gate`**（`36` 阶段次）；并在嵌套 `4` 簇 / `8` 阶段耦合产业链切片上，在同宿主同模型（`Codex`）下配对对比 **`A. Strict-Single-Agent`（推荐 `+8`） $\to$ `B. Native-Orchestrator`（核心 `8`） $\to$ `C. LCI-Workbench`（复用配对组）**。
5. **Table 5（跨 `Model–Harness Stack` 稳健性与真实生产异构路由 `WB-Production`，核心 `36` + 可选 `+16–40`）**：
   - 聚焦 `RQ4` & `RQ5`：在统一 `6` 簇 / `12` 阶段上：
     - **5A 跨栈稳健性**：对比 `M1`（复用）与第二核心栈 `M2`（`DSH`，`DirectAutonomous` vs `LCI-Workbench`，`24` 阶段次）；可选补充 `M3`（`Gemini CLI`，`16–24` 阶段次）。
     - **5B 真实生产异构路由实用性**：运行唯一固定规则的 **`WB-Production`**（`Task Lead = Codex`，`Author = DSH / Devin` 按预注册确定性槽位分配与仅限传输层故障的池兜底，`Reviewer = 真实生产审查池`，`12` 阶段次），与同子集同构 `WB-Codex`、`WB-DSH` 对比实际部署质量与成本权衡（*同构实验严禁任何跨池兜底，生产异构实验完整记录每一次尝试与成本*；可选加跑 `WB-Codex-Devin` `+12` 与 `Oracle-Assisted` 检索剥离 `+24`）。
   - **独立低成本补充实验：`2×2` 冻结候选交叉家族独审对照（零额外建库开销）**：
     - 为严谨验证“异族独立审查是否减少同族共模盲区”，**不重复建模**，而是直接抽取已产出的 `GPT Author` 与 `DeepSeek Author` 冻结候选包，在完全相同的一手文献、数据库、OS-Seatbelt 只读环境与统一预算下，交叉送交 `GPT Reviewer` 与 `DeepSeek Reviewer` 形成 `2×2` 配对审计（[`frozen_review_study.py`](../lci_bench/frozen_review_study.py) / [`run_frozen_review_matrix.py`](../scripts/run_frozen_review_matrix.py)），由人类专家判定缺陷检出率、漏放率与误驳率。

### 3.3 评测端外部盲评配置与分栈偏差审计
- 生产侧采用真实原生 CLI 栈；评测端采用具备只读工具能力的独立 HTTP API（**`Judge A` = `Gemini API`**、**`Judge B` = `OpenAI API`**、**`Judge C` = `DeepSeek / 第三独立 API`**，最终科学争议与 10%–15% 分层抽检交由人类 LCA 专家）。
- 通过 [`compute_judge_stack_bias_report()`](../lci_bench/scientific_judge.py) 按**不同生产 `Model–Harness Stack` × 不同工作方式**分别统计 Judge 间与 Judge–Human 得分/通过率偏差，防止仅汇报总体 $\kappa$ 掩盖家族偏好。

### 3.4 统计推断约定
1. **以独立场景簇为主要统计单元**：主表以 `12` 个独立簇（并列汇报 `9` 个严格零接触簇）做簇级配对分析；`71` 目标层仅作产率参考。
2. **预设主结局**：整体及 `RQ1` 看簇级有效覆盖与关键科学错误率；`RQ2` 看后继阶段配对覆盖、复用边际成本与因果下游传递错误；`RQ3` 看固定分母修复成功率、真诊断率与健康对照保真率；`RQ4` 看同栈机制消融与 `A -> B -> C` 配对差；`RQ5` 看覆盖–质量匹配下的每有效交付耗时、完整父子 Token 与区分“实际付费 / 订阅消耗 / API 等价成本”的分层费用比较。

---

## 四、工程实现与可复现细节（对应附录 Implementation Details）

> 本节仅如实记录保证实验隔离、防篡改与可复现的普通工程实现，不作为方法创新或理论形式化宣称：

1. **代码来源与冻结快照**：`LCI-Workbench` 离线版本从生产工作台主干提交（`2b37d62`）剥离平台账号/飞书依赖并完成上述五类规则清洗后打包，完整文件列表与逐文件 SHA-256 摘要固定在 [`METHOD_FREEZE_MANIFEST.json`](../method_workbench/METHOD_FREEZE_MANIFEST.json)。
2. **只读母库与写时复制沙盒**：全量背景快照设只读权限，每次运行通过 APFS 写时复制（`cp -cR`，非 APFS 环境退回完整目录复制）生成独立写入副本，运行前后核对母库根哈希，确保不同实验与基线之间物理隔离。
3. **本地 SQLite/FTS5 检索加速**：用本地预索引的 SQLite FTS5 查询替代生产环境约 3 秒的远程 HTTPS 往返（实测中位查询耗时约 `3.4 ms`），并统一提供无损 `[Page N]` 全文，消除无意义的 I/O 与网络波动噪音。
4. **审查上下文与文件写隔离**：审查者在独立的临时目录视角下借助 macOS `sandbox-exec` 限制写入能力运行，保证审查反馈记录与待审文件隔离、且审查过程中无法修改作者工作区或母库文件；对话消息仅向审查者传递正常任务与数据内嵌说明。
5. **原子写库与文件一致性校验**。同波独立卡在各自的工作目录中并发完成建模、Closure、Seatbelt 只读独审、返修与提交。实验使用 `lci_bench.cli_commit.commit_staged_changeset()` 合入，在同一短事务锁下复核候选 SHA、冻结依赖与精确版本，并写入原生 JSON、SQLite 和引用边。独审通过后提交失败记录为 `infra_failed`，停止后续派发与提交。
