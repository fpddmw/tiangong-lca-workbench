# 论文总体蓝图与研究范围说明：AI Agents for Life Cycle Inventory Database Construction and Maintenance

> [!NOTE]
> 本文档说明整篇论文（目标赛道：**ICML 2027 Application-Driven Machine Learning**，同时兼容环境与工程系统期刊扩展）的研究定位、三项贡献与主张边界、8 页正文结构以及研究问题。
> 具体系统与实验配置 $\rightarrow$ [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)
> Benchmark 数据集与环境 $\rightarrow$ [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)
> LCI 数据质量与任务完成度评价 $\rightarrow$ [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)

---

## 一、研究定位与问题出发点

### 1.1 我们希望解决的实际问题
生命周期清单（LCI）数据库是生命周期评价（LCA）与碳核算的基础设施。建设和维护 LCI 数据库需要从异构工业文献、环评报告与技术资料中收集证据，判断物理与化学物料守恒及建模粒度，查询既有耦合数据库甄别可用供方或存量缺陷，将新数据集成进上游/下游供应链网络，并随新证据与科学审核意见持续维护而不破坏已有有效资产。

本文不发明新的多智能体角色剧本或调度算法，而是系统回答一个真实应用机器学习与科研生产核心问题：

> 当通用自主 AI 智能体获得体系化的天工专业 LCI 工具与领域 Skills（含生产凝练的科学参考）之后，能否在真实工业证据与大型既有耦合科学数据库的条件下，可靠、经济地承担**长期累积式的 LCI 数据库建设、复用与维护全生命周期**？

### 1.2 与现有 AI-for-LCA 及科学智能体研究的差异
近期工作——包括 *LCIMiner*（文献 LCI 记录抽取）、*PCFBench*（产品碳足迹分解与诊断）、*Paper2Agent* / *ToolUniverse*（科学工具封装与标准化）及 *EnterpriseOps-Gym* / *LitMOF*（持久化操作环境与材料库修复）——已经推动了自动化科学数据工程与评测。

本文的工作聚焦于**持久化耦合 LCI 数据库的完整生产演化周期**：
- 既有数据库（`5,881` 个关联工业过程）既是建模引用资源，也是被持续扩展与修订的对象；
- 产出的 `Process`、`Flow` 与 `LifecycleModel` 必须准确表达技术、地域、浓度与边界适用范围，才能被后续阶段可靠复用；
- 阶段 $t-1$ 的供方或边界错误可能沿供应链传播并扭曲下游阶段的 LCI/LCIA 结果；
- 依据审核意见或自主核查修订存量数据时，必须在完成修复的同时保持已有健康消费者与受保护参考体系不被破坏。

### 1.3 三项独立性原则
1. **统一领域能力面向真实建库需求**：天工 Skills 与 CLI 体系同时直接服务实际数据库建设，不为迁就 Benchmark 做特化裁剪；
2. **Benchmark 独立于参评方法**：所有公开任务、一手文献池与参考档案均来自真实工业证据、冻结快照与审核记录，不含任何偏向特定配置或个案的泄露规则；
3. **外部评价平等且设盲**：所有参评配置共享同一中立底座，外部评价严格对配置身份、基座与中间工具报告设盲，仅依据落盘原生 TIDAS 数据库增量 $\Delta D_t$ 裁决。

---

## 二、三项收敛贡献与主张边界

1. **Domain-Enabled LCI Agent Application System（领域增强自主 LCI 建库与维护应用系统）**：将通用原生自主智能体与天工专业科学工具（官方 `@tiangong-lca/cli@0.4.5`、离线数据库检索与依赖追踪、`flow_tool` 构造门禁、包闭包校验及只读公开库物理/影响诊断探针 `tools/science_check.py`）和天工官方 `16` 项领域 Skills 及其共享科学参考（`domain/skills/references/`）集成为统一、可审计的领域应用系统（明确界定为已有领域软件基础设施与生产科学经验的体系化整合，而非新多智能体算法）。
2. **Persistent LCI Benchmark and Open-Ended Evaluation Protocol（真实持久化 LCI Benchmark 与开放式科学评价协议）**：基于 `5,881` 过程耦合库快照、时间去泄漏的一手工业文献池与多阶段真实任务，提出容纳合法多解、透明工程估算、缺证诚实拒建与下游耦合非回归检查的 `G1–G4` + `Q–C–E` 评价协议（结合程序核验、方法设盲双异构 LLM Judge 与人类 LCA 专家校准）。
3. **Empirical Understanding of Agentic Database Construction（系统性应用实证研究 · *待 Set B 实测填充*）**：通过跨能力层级对照（`Generic-Native` / `TianGong-Tool-Only` / `TianGong-Native` / `TianGong-Native-Stock` / `TianGong-Native-Audit`）、跨阶段三臂复用与 `$D^+/D^-$` 错误注入以及存量维护与重型工作台对照，量化专业工具与专业 Skills 的分层价值，揭示自主智能体在持续建库、错误传播与生产效率上的真实能力边界与典型失败模式。

### 主张边界对照

| 应当主张 | 不应主张 |
| :--- | :--- |
| 将持久化、开放多解、有下游耦合约束的 LCI 建库与维护建立为系统性应用研究与评测基准 | 发明新的通用多智能体角色编排架构或学习算法 |
| 体系化整合天工专业工具、科学检查器与升级后的领域 Skills，并与上游既有软件划清边界 | 将工程封装、CLI 命令或规则文档包装为算法创新或新科学定理 |
| 通过程序化核验 + 设盲双异构评审 + 人类专家校准评价开放式科学产物质量、覆盖、复用与维护 | 声称确定性检查能保证全部科学语义正确，或将跨栈结论泛化为普遍定律 |

---

## 三、ICML 8 页正文 7 节结构规划

| 正文章节 | 建议篇幅 | 核心内容 |
| :--- | :---: | :--- |
| **Sec. 1 Introduction** | `~1.0p` | 持久化 LCI 数据库生产需求、与单次文献抽取 / PCF 诊断的本质差异、核心研究问题与三项克制贡献 |
| **Sec. 2 Task Formulation** | `~0.7p` | 持久化建库状态转移 $(G_t, E_t, D_{t-1}) \to \Delta D_t \to D_t$、四类建库任务焦点（建设准入、扩展复用、Flow 治理、维护非回归）与开放多解约束 |
| **Sec. 3 Domain-Enabled LCI Agents** | `~1.0p` | 统一天工领域能力体系（工具集 + Skills 及其共享科学参考 + 可选解耦只读审阅）及各检查工具的客观适用边界（不写成多角色流水线） |
| **Sec. 4 Persistent Benchmark and Evaluation** | `~1.5p` | `5,881` 过程耦合库、时序开放语料池、`Set A/B` 簇划分、`G1–G4` 非排他评价、`Q–C–E` 指标口径（区分主交付 `SVC`、去重额外覆盖与描述性拆分）及防锚定 Judge/专家校准 |
| **Sec. 5 Experimental Setup** | `~0.7p` | `Generic-Native` / `TianGong-Tool-Only` / `TianGong-Native` 能力隔离挂载、跨阶段三臂与 `$D^+/D^-$` 错误注入、统一资源信封与遥测协议 |
| **Sec. 6 Results and Analysis** | `~2.5p` | 整体 `SVC`/质量/效率表现（Table 1）、工具 vs Skills 分层增益与持续复用曲线（Figure 2）、错误传播与存量维护非回归（Figure 3）、跨栈稳健性、历史重型工作台效率对照及失败模式解剖 |
| **Sec. 7 Related Work and Limitations** | `~0.6p` | 对照 2026 相关科学智能体与 LCA 基准研究；诚实陈述独立簇规模、检查器语义边界、跨栈混杂因素与 Judge 偏差测量结果 |
| **合计（初稿上限）** | **`8.0p`** | — |

---

## 四、研究实现边界（`Set A / Set B` 防泄漏与评价铁律）
1. 严格保持中立底座与各配置之间能力边界清晰：[`workspace_assets.py`](../lci_bench/workspace_assets.py) 按 `mount_tiangong_tools`、`mount_tiangong_skills`、`mount_skill_references` 实施隔离挂载，并由 [`preflight_workspace.py`](../scripts/preflight_workspace.py) 自动验收；
2. 严禁把 `private_eval/`、EF 3.1 保护表（`ef31-effective-protected-uuid-families.csv.gz`）、`.bench_control/` 或个人路径/密钥带入工作区或追踪文件；
3. 主评价严格以 `Valid Primary Deliverables` 计算 `SVC = N_valid_primary / N_buildable_primary`，单独汇报去重后的 `Additional Valid Coverage` 与描述性的 `Supporting Decomposition`，绝不以新建 Process 数量奖励过程拆碎；
4. `tools/science_check.py` 严格只读取 `staging/` 与公开 `db/`，禁止读取任何评测参考或受保护非回归清单；
5. 具体数据集冻结与校验清单见 [`FREEZE_CHECKLIST.md`](FREEZE_CHECKLIST.md) 与 [`active_benchmark_roster.json`](active_benchmark_roster.json)。
