# 论文总体蓝图与研究范围说明：AI Agents for Life Cycle Inventory Database Construction and Maintenance

> [!NOTE]
> 本文档已依据最新 **ICML 2027 AC 立项审计**（[`ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md`](ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md)）更新定位，指向主命题 ***Scientific Agents in Persistent Databases: Domain Knowledge, Verifiable Feedback, and Non-Destructive Knowledge Evolution***。具体配置与实验矩阵见 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)，当前冻结规模以自动核表生成脚本锁定的 [`active_benchmark_roster.json`](active_benchmark_roster.json) 为准。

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

1. **Domain-Enabled LCI Agent Application System（面向持久化 LCI 数据库的领域智能体能力环境）**：将通用原生自主智能体与天工领域基础设施（官方 `@tiangong-lca/cli@0.4.5`、`@tiangong-lca/tidas-sdk`、16 个本地化适配上游 Skills）、统一 TypeScript CLI 前端与 Python 科学反馈后端（[`lci_bench/checks/`](../lci_bench/checks/)）以及 3 个研究整理的工作流 Skills（[`domain/skills/`](../domain/skills/)）集成，并与上游团队既有工作严格划清界限。
2. **Persistent LCI Benchmark and Open-Ended Evaluation Protocol（真实持久化 LCI Benchmark 与开放式科学评价协议）**：基于 `5,881` 过程耦合库快照、时间去泄漏的一手工业文献池与多阶段演化任务（`Set B` 真实冻结规模：`9` 个 Episode / `16` 阶段），提出容纳合法多解、透明估算、合理拒建、三层 LCIA 非回归核验与可识别性冲突复核的 `G1–G4` + `Q–C–E` 评价协议。
3. **Empirical Understanding of Scientific Agents in Persistent Databases（持久化科学知识演化中的智能体实证认识 · *待 Set B 实测填充*）**：围绕 `Generic-Native` / `TianGong-Tool-Only` / `TianGong-Native-Stock` / `TianGong-Native-NoScientificFeedback` / `TianGong-Native` / `TianGong-Native-Audit` 与跨阶段 `Arm A/B/C` + `$D^+/D^-$`，揭示为何原生智能体在持久化科学库中发生状态污染、过度拒建或跨阶段退化，以及领域工作流知识与可执行反馈如何改变这一演化规律。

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
| **Sec. 5 Experimental Setup** | `~0.7p` | `Generic-Native` / `5+1` 能力隔离挂载（明确复合机制对照解释边界）、跨阶段 `Arm A/B/C` 与 `$D^+/D^-$` 配对受控错误注入、统一资源信封与遥测协议 |
| **Sec. 6 Results and Analysis** | `~2.5p` | 整体 `SVC`/质量/效率表现（Table 1）、工具 vs Skills 分层增益与跨阶段机制/受控因果剖析（Figure 2–3）、跨栈稳健性、历史重型工作台效率对照及失败模式解剖 |
| **Sec. 7 Related Work and Limitations** | `~0.6p` | 对照 2026 相关科学智能体与 LCA 基准研究；诚实陈述 `Set B` 独立簇 (`9`) 与多阶段簇 (`5`) 规模、将跨阶段结论定位于机制与受控因果证据、检查器语义边界、跨栈混杂因素与 Judge 校准结果 |
| **合计（初稿上限）** | **`8.0p`** | — |

---

## 四、研究实现边界（`Set A / Set B` 防泄漏与评价铁律）
1. 严格保持能力隔离边界：[`workspace_assets.py`](../lci_bench/workspace_assets.py)、[`tool_boundary.py`](../lci_bench/tool_boundary.py) 与 [`method_drivers.py`](../lci_bench/method_drivers.py) 通过四项 fail-closed 开关与 OS Seatbelt 禁止无权组调用天工工具、科学反馈模块与控制侧文件；
2. 严禁把 `private_eval/`、EF 3.1 保护表（`ef31-effective-protected-uuid-families.csv.gz`）、`.bench_control/` 或任何历史个案 UUID/路径带入工作区；
3. 主生产力指标严格以 `valid_primary_deliverables` 计算 `Valid Primary Tasks per Budget` 与 `SVC`，额外资产按语义等价簇去重并与支持性分解分开报告；
4. [`science_probe.py`](../lci_bench/checks/science_probe.py) 与 [`lcia_regression.py`](../lci_bench/lcia_regression.py) 严格只读 `staging/` 与公开 `db/`，非回归将缺证/歧义/截断如实记为 `unverified`；
5. Set B 开跑冻结以 [`ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md`](ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md) 与 `scripts/verify_set_b_freeze_gate.py` 10 项门禁为准（[`FREEZE_CHECKLIST.md`](FREEZE_CHECKLIST.md) 已同步）。
