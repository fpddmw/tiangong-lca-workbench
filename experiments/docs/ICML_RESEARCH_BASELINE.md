# 论文总体蓝图与研究范围说明：AI Agents for Life Cycle Inventory Database Construction and Maintenance

> [!NOTE]
> 本文档说明整篇 ICML 2027（Application-Driven Machine Learning）论文的研究定位、三项贡献与主张边界、8 页正文结构、5 个待检验研究问题（`RQ1–RQ5`）以及工程实现规范。
> 具体技术细则由三份职责不重叠的规范文档分别维护：
> - 系统设计与实验方案 $\rightarrow$ [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)
> - Benchmark 数据集与环境 $\rightarrow$ [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)
> - LCI 数据质量与任务完成度评价 $\rightarrow$ [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)

---

## 一、研究定位、问题出发点与三项独立性原则

### 1.1 我们希望解决的实际问题
生命周期清单（LCI）数据库是生命周期评价（LCA）与碳核算的基础设施。建设和维护 LCI 数据库需要从异构工业文献、环评报告与技术资料中收集信息，理解工业过程并选择合理建模粒度，查询既有数据库判断可复用数据或存量缺陷，将新数据集成进既有网络，并随新证据与审核意见持续修订。这项工作长期依赖领域专家，本文考察通用 AI 智能体与多智能体系统能否在真实条件下承担其中相当一部分工作。

整篇论文只讲清楚四件事：
1. **我们希望解决什么实际问题**：使用 AI 智能体建设和维护真实的持久化 LCI 数据库。
2. **我们怎样尝试解决**：基于实际生产经验，结合现有智能体能力与领域工具，设计支持自主建模、明确分工和必要协调的多智能体工作系统 **`LCI-Workbench`**（论文正文中称为 *our multi-agent system* 或 *our workbench*）。
3. **我们怎样判断做得好不好**：构建真实建库与维护任务的 Benchmark，并采用适合开放式 LCI 建模特点的评价协议（结合程序客观核算、方法设盲模型审查与人类专家校准）检验实际数据库产出。
4. **实验告诉我们什么**：哪些工作已经可以由智能体可靠完成，哪些仍然困难，不同智能体组织与协作方式各有什么优缺点，以及持续建库过程中的质量与成本如何权衡。

### 1.2 与现有 AI-for-LCA 研究的关系
近期相关工作——包括 *Nature Electronics* 的多模态可持续性评估多智能体系统、*LCIMiner* 以及 *PCFBench*——已经认真探讨了 AI 智能体在文献 LCI 抽取、背景数据匹配及多智能体产品环境影响评价中的应用。本文充分尊重并引用这些工作，不贬低前人研究，**在未经穷尽系统性文献检索核实前亦不主张“首次”口号**。

本文聚焦的工作场景差异在于**主要交付对象不同**：现有工作主要以完成特定产品的 LCA 分析或单次 LCI 数据提取为目标；而我们的目标是**建设和维护一个可供不同下游任务持续使用的持久化 LCI 数据库**。在该场景中：
- 既有数据库既是建模参考资源，也是被持续扩展与修订的建设对象；
- 产出的过程与流数据集需要准确表达技术、地域与纯度适用范围，以供后续任务复用；
- 数据错误不仅影响当前建模结果，还可能在后续扩展时沿供应链影响下游过程；
- 依据新证据或审核意见修订存量数据并保持已有有效数据不被破坏，是建库工作不可分割的部分。

### 1.3 系统、Benchmark 与评价的相互独立性
先介绍应用问题与工作系统、再介绍 Benchmark 的正文叙事顺序仅代表行文选择，绝不意味从“问题驱动”退回“方法中心”。全研究保持三项严格独立原则：
1. **`LCI-Workbench` 服务于真实建库需求**：不为了迁就特定评价方式而裁剪任务，亦不预设自有系统必然优于对比方法；
2. **Benchmark 独立于自有系统**：所有公开任务输入、文献语料与参考档案均来源于真实工业文献、冻结快照与线上人工审核记录，不包含任何服务于 `LCI-Workbench` 优势的题干或个案规则；
3. **评价协议平等且设盲地适用于所有参评系统**：外部评价时对参评方法名称、基座模型、工作台内部审查回执、推理轨迹及生产成本严格设盲，仅依据实际落盘的原生 TIDAS 数据库产物进行评判。

### 1.4 对机器学习研究问题的实证回应
本文不宣称提出一套通用科学智能体新范式或普遍规律，而是通过真实的持久化 LCI 数据库建设与维护应用，为以下五个已有的机器学习研究问题补充实证依据（于 `Sec. 1` 结尾点题，并在 `Sec. 6.4` 集中呼应；具体实验测评仍围绕第 4 节 `RQ1–RQ5` 与 `Sec. 6.1–6.3` 展开）：
- **Agent autonomy**：在复杂专业任务中，应该保留多大程度的自主求解空间？
- **Multi-agent collaboration**：明确角色职责与协作接口，是否比规定具体工作步骤更加有效？在哪些任务中有效？
- **Agent reliability**：智能体自审、独立审查与程序检查分别能够解决什么问题？
- **Persistent artifacts**：智能体能否可靠地利用和维护自己或其他智能体之前产生的数据资产？
- **Agent evaluation**：如何评价具有多种合理解、需要领域知识且缺乏唯一标准答案的专业工作？

---

## 二、三项核心贡献与主张边界

### 2.1 三项收敛贡献（平实口径与英文主稿定稿）
1. **Multi-agent system for LCI database development（持久化 LCI 建库多智能体工作系统）**：We develop a multi-agent system for the construction and maintenance of life cycle inventory databases, drawing on practical LCI modeling and data review experience. The system combines autonomous task execution with clearly defined responsibilities, coordination, independent review, and data quality checks.（结合实际 LCI 建模与数据审查经验，设计支持自主执行、明确分工、任务协调、独立审查与数据质量核验的持久化建库多智能体系统 `LCI-Workbench`。）
2. **Benchmark and evaluation protocol（真实建库与维护 Benchmark 及评价协议）**：We construct a benchmark grounded in real industrial data, primary source literature, and persistent maintenance needs, and design an evaluation protocol combining programmatic verification, method-blinded LLM-as-a-Judge evaluation, and human expert calibration for open-ended LCI modeling.（基于真实工业库、未删节一手文献及持续维护需求构建涵盖新建、扩展、复用、拒建与存量修订的 Benchmark，并建立程序核验、方法设盲模型审查与专家校准相结合的 `Q–C–E` 评价协议。）
3. **Empirical findings on agentic scientific database construction（实证发现与经验分析 · *当前为研究计划措辞，终稿将替换为 `Set B` 实测结果*）**：We evaluate different agent organizations, collaboration mechanisms, and verification strategies across database construction, reuse, integration, and maintenance tasks, and report empirical findings on scientific validity, error propagation, cost-quality trade-offs, and failure modes.（在统一底座下对比不同智能体组织方式、协作机制与核验策略在构建、复用、集成与维护任务中的表现，汇报科学有效性、错误传递、成本–质量权衡与失败模式等实证发现。）

### 2.2 应当主张与不应主张的边界表

| 应当主张 | 不应主张 |
| :--- | :--- |
| 研究一个尚未得到充分评测的 AI 工程应用场景（持久化 LCI 建库与维护） | 发明一种通用科研智能体新范式或新学习理论 |
| 设计适应真实 LCI 建库需求的多智能体工作系统 `LCI-Workbench` | 发明多智能体分工、独立审查或数据库事务/哈希机制 |
| 提供基于真实工业数据库与一手文献的建库维护 Benchmark | 开创适用于一切学科的“有状态科学基准”或通用科学评价理论 |
| 对比四种智能体工作方式的实际质量、覆盖、误差传递与成本权衡 | 从十几组产业场景归纳“智能体协作或科学生产的普遍科学定律” |
| 总结多智能体应用于专业建库的有依据设计经验与失败分析 | 将文件哈希校验、SQLite 事务、权限隔离或生产经验包装为算法公式与结论前提 |

---

## 三、ICML 8 页正文 7 节结构规划

| 正文章节 | 建议篇幅 | 核心内容（具体实现细节与提示词归入附录与规范文档） |
| :--- | :---: | :--- |
| **Sec. 1 Introduction** | `~1.0p` | LCI 数据库建设维护的工程需求、与单次产品 LCA / 文献抽取工作的边界差异、本文工作概要与三项贡献 |
| **Sec. 2 LCI Database Construction and Maintenance** | `~0.9p` | 真实建库与维护工作环节；既有数据库兼具“资源”与“建设目标”的特性及对输入/状态演化的基本表达；智能体面临的主要领域难点 |
| **Sec. 3 Agent System Design** | `~1.2p` | `LCI-Workbench` 的设计依据、领域工具与知识适配、多智能体分工与协调方式（自主执行、明确分工、必要约束作为设计选择）、质量检查与入库修订流程（工程校验、沙盒与事务写入归入实现细节，不列工程公式） |
| **Sec. 4 Benchmark and Evaluation** | `~1.5p` | Benchmark 任务来源、真实数据库与文献环境、`G1–G4` 非排他科学参考原则；LCI 数据质量与任务完成度评价协议（程序客观计算 + 方法设盲两阶段模型审查 + 专家校准 + `Q–C–E` 指标定义） |
| **Sec. 5 Experiments** | `~1.0p` | 公平共享底座与四类参评工作方式界定；面向 `RQ1–RQ5` 的实验设计（跨阶段复用三臂与上游错误注入、维护基线、单组件消融、Oracle 检索对照与预算梯度）；聚类统计与测量误差汇报方案 |
| **Sec. 6 Results and Discussion** | `~1.9p` | 以实证数据回答 `RQ1–RQ5`（`Sec. 6.1–6.3`），呈现主表（12 簇全集并列 9 严格零接触簇）、典型失败案例分析与成本权衡，并在 `Sec. 6.4` 总结对五个 ML 社区研究问题的经验回应 |
| **Sec. 7 Related Work and Limitations** | `~0.5p` | 科学/LCA 智能体、数据库建设基准与 LLM 审查校准三条相关工作；诚实交代场景数量、短链演化深度（$K \le 3$）及模型评价不确定性边界 |
| **合计（初稿上限）** | **`8.0p`** | — |

---

## 四、五个待检验研究问题（`RQ1–RQ5`）

本实验矩阵围绕以下 **5 个对立假设开放的研究问题** 展开（`LCI-Workbench` 所采用的“自主执行、明确分工、必要约束”是待检验的设计选择，**绝不提前预设实验结论**）：

| 研究问题 | 核心问题定义 | 对应实验观测与可能结果方向 |
| :--- | :--- | :--- |
| **`RQ1`** | **AI 智能体能否基于真实工业证据构建科学有效的 LCI 数据？** | 在 `5,881` 过程全库与开放一手文献下，评估新建建模精度、合法物理推导/有据工程估计能力、建模粒度选择及证据不足时的诚实拒建表现。 |
| **`RQ2`** | **智能体能否正确利用既有数据库，并完成持续建设与扩展？** | 评估从含噪存量库中甄别适用供方的能力；通过跨阶段三臂继承（`Arm A / B / C`）与 `$D^+/D^-$` 配对上游错误注入，检验前序产出究竟带来复用节约还是放大下游错误。 |
| **`RQ3`** | **智能体能否发现和修复存量数据问题，同时避免破坏已有有效数据？** | 在跨阶段演进修订与独立历史缺陷修复中，分别检验“附审核意见定向修复”与“限定范围自主排查修复”，考察修复率与受保护已有数据保持率（对比 `NoOp` 与 `DeterministicRule-Repair`）。 |
| **`RQ4`** | **不同智能体组织与协作方式对建库质量和效率有什么影响？** | 公平对比四类工作方式（`DirectAutonomous`、`ModularRAG-LCA`、`RolePipeline-MAS`、`LCI-Workbench`）及 `LCI-Workbench` 单组件消融，分析多任务分工、接口协调与独立审查在哪些场景有效、在哪些场景强自主智能体已足够或固定步骤更稳。 |
| **`RQ5`** | **在实际建库过程中，数据质量、任务完成度与资源投入之间存在怎样的权衡？** | 基于可复算 `Q–C–E` 指标及不同算力预算梯度（附带 `Tier 3` 冻结自查经验迁移探索），分析质量提升、有效覆盖与额外耗时/Token/美元成本及专家校准成本之间的现实权衡。 |

---

## 五、研究实现边界与当前进度概览

### 5.1 实验工程规范与禁止变更边界
为避免实现或调优过程中无意把开放建库任务压缩成“有固定标准答案的做题”，以下边界适用于所有脚本与后续维护：
- **允许自主优化的工程事项**：检索速度与 SQLite/FTS5 索引、算术/单位核算与原子写入工具精度、并发日志与资源计量、程序核验客观 bug 修复（须附单元测试）、为评价模型增加中立只读核查工具。
- **禁止静默更改的研究边界**：
  1. 禁止更改五态目标裁决定义（`Valid`、`Partially valid`、`Invalid`、`Unresolved`、`Indeterminate`）或把真实 LCI 多解判卷改回“关键词表 / UUID 白名单匹配”；
  2. 严格遵循具有明确科学含义的 `0–3` 四级科学质量评分（`3 Fully satisfactory / 2 Minor issues / 1 Major issues / 0 Invalid`）与三项不直接赋分状态（`Unresolved / Indeterminate / N/A`），禁止使用脱离科学含义的 `0–100` 主观分数或将正确拒建混入 LCI 产物质量均分；
  3. 禁止把公开文献池缩小为每题 2–3 篇关联文件或合成摘要，禁止在题干/ID/`constraints` 中泄露缺陷根因、目标拓扑或预设供方；
  4. 禁止把专家非排他参考实例（`G4`）或跨厂工程代理值改为唯一标准答案；
  5. 禁止调整 `Q–C–E` 指标分母口径或仅凭工程回归夹具自证评价器有效。

### 5.2 当前真实工作状态（细项见 [`FREEZE_CHECKLIST.md`](FREEZE_CHECKLIST.md)）

| 工作模块 | 当前真实状态 | 核实位置 |
| :--- | :--- | :--- |
| **数据库底座、CoW 沙盒与开放文献池** | **工程就绪（共享开放池已构建）**（`5,881` 过程只读快照 + APFS CoW + `_shared_snapshots/open_corpus_pool` FTS5 全文池 + `run_experiment.py` 统一运行器） | [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) |
| **参评工作台适配与规则清洗** | **工程就绪**（源自 `2b37d62`，零个案 UUID 黑名单，公平共享 `17` 科研 Skills 与通用检查器） | [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md) |
| **程序核验工具与设盲模型审查代码** | **工程就绪（待 live 校准）**（`28` 套工程回归通过；支持 `0–3` 四级质量评分与非赋分状态协议；专家校准尚未执行） | [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) |
| **`Set A`（`4` 包 `19` 参考条目）与 `Set B`（`12` 簇 `71` 目标）** | **`Set A`（4/4）与 `EP-23R`（1/12）可立即开跑；`Set B` 其余 11 包 `public_goal` / 持证文献补齐与逐目标 `G1–G4` 核表见 `P-01`** | [`active_benchmark_roster.json`](active_benchmark_roster.json) · [`FREEZE_CHECKLIST.md`](FREEZE_CHECKLIST.md) |
