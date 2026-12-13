# LCI 数据质量与任务完成度评价协议（Evaluation of LCI Data Quality and Task Completion）

> [!NOTE]
> 本文档为论文 **Sec. 4.2（LCI 数据质量与任务完成度评价协议）** 的唯一规范来源，平等且方法设盲地适用于所有参评系统。
> 任务目标与科学参考档案（`G1–G4`）结构见 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)；参评系统配置见 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)。

---

## 一、评价设计思路与职责分工

开放式 LCI 数据库建设通常**不存在唯一标准答案**：对于同一工业过程，不同的功能单位尺度（`1 kg` vs `1000 kg`）、等效单过程或串行多工序拆分、不同的合法背景供方、以及在原表缺值时诚实披露的有据工程估计，在 LCA 科学上都可能等价有效。另一方面，物理守恒与 Schema 校验通过也不等于数据科学正确（例如引用错误文献或张冠李戴的工业参数仍可通过质量平衡）。

因此，本协议结合**确定性程序核算**、**方法设盲的模型独立审查**与**少量人类专家校准抽检**完成评价，且**只评判实际落盘的原生 TIDAS 数据库产物、引用关系与可回源依据**，绝不因对话过程文采或系统内部审查通过而给分：

| 评价主体 | 承担职责 | 严格能力边界 |
| :--- | :--- | :--- |
| **确定性程序辅助工具**（[`programmatic_checks.py`](../lci_bench/programmatic_checks.py)、[`delta_scanner.py`](../sandbox_store/delta_scanner.py)） | 核验 TIDAS Schema、引用完整性、不可变版本与受保护资产 $T_{\text{pin}}$；计算质量/元素/算术平衡账本；提供带适用限度声明的无环子图投影、局部直接排放 EF 3.1 气候变化估算与全库增量 $\Delta D_t$ 提取 | 仅输出客观计算事实与限度提示；**不作科学有效性主裁判**，**严禁使用个案关键词表或 UUID 白名单替代科学审查** |
| **方法设盲独立模型审查（`Dual Independent LLM Judges`）** | 两家不同基础模型家族的审查模型各自独立调用只读工具检索一手文献与前后数据库、核对计算与供方适用性，先盲审原文再对照 `G2–G4` 对四项科学维度与交付产物给出**具有明确科学含义的 `0–3` 四级质量评分**（辅以 `Unresolved / Indeterminate / N/A` 三个不直接赋分状态） | **严格对参评方法、基础模型、工作台内审回执、对话推理链及成本设盲**；只评判落盘数据增量与合规依据 |
| **人类领域专家** | 执行冻结前 `Set A` 校准（`30–50` 样本 + 表达不变性对照）、正式 `Set B` 结果 `10%–15%` 分层随机盲审与重大分歧终裁 | 用实测人工真值计算模型审查的 `FAR/FRR/κ/α` 并支撑含测量误差的置信区间推断 |

---

## 二、4 步评价流程、方法设盲边界与只读工具接口

```text
[1] 输入对象：公开目标 G_t + 当期合法可见一手文献 E_t + 前后全库 (D_{t-1}, D_t, ΔD_t) + 原生内嵌注释（无方法身份标签）
       │
       ├──▶ [2] 确定性程序核验与增量提取（前置生成客观事实包，并支持 Judge 按需复查）
       │      • Schema / 引用 / 版本不可变性 / T_pin 非破坏 / 基本流方向 / 单位量纲链
       │      • 算术余额、声明适用限度的无环子图投影、局部 EF 3.1 气候表征与全库 ΔD_t 变更列表
       │
       ▼
[3] 异构双模型家族独立审查（Method-Blinded Judge A & Judge B；实质分歧启动 Stage C 证据核查员）
       • Stage A（防锚定初判）：先审 G_t + ΔD_t/D_t + 程序事实包 + 自主查阅 E_t 原文，形成初判
       • Stage B（参考对照复核）：揭示 G2–G4 非排他参考核对，发现新证据才允许按锚定日志修订
       • 对交付产物与四项科学维度给出明确含义的 0–3 评级；Unresolved / Indeterminate / N/A 不直接赋分；拒建单列为科学决策评价
       │
       ▼
[4] 少量人类专家盲审校准 & 确定性指标计算 Q–C–E
       • 测算 Human–Judge / Human–Human / Judge–Judge κ、α 与 FAR/FRR
       • 依据固定数学公式计算 Q / C / E 主指标、聚类 Bootstrap 区间与误差校正灵敏度区间
```

### 2.1 对参评方法设盲边界（`build_blinded_judge_input`）

| 信息类别 | 是否提供给模型审查员 | 说明 |
| :--- | :---: | :--- |
| 真实公开任务需求 `G1` 与声明用途 | **是** | 原样提供业务目标、功能单位与受保护下游集 $T_{\text{pin}}$ |
| 当期合法可见一手文献库 `E_t` | **是** | 支持按词检索、目录查看与 `[Page N]` 原文表格读取 |
| 状态前后全库 `D_{t-1}`、`D_t` 及增量 `ΔD_t` | **是** | 支持检索与读取全库任意供方/下游对象（严禁只给片段摘要） |
| 数据集原生注释与可选清单 `submission_manifest.json` | **是** | 若系统未生成 `manifest`，**不得因此惩罚有效原生产物** |
| 确定性程序客观核验报告 | **是** | 提供 Schema/引用/物理余额与子图投影（附限度声明） |
| 独立科学参考（`verified_facts`, `domain_principles`, `non_exclusive_ref`） | **仅阶段 B 展示** | 阶段 A 隐藏，防止审查员锚定唯一专家建模拓扑 |
| **参评系统名称、基础模型名、工作流类型** | **否（严格剥离）** | 消除对 `Generic-Native` / `TianGong-Native` / `TianGong-Native-Audit` 等标签的先入为主 |
| **工作台内审 `PASS` 回执、作者对话/推理链** | **否（严格剥离）** | 防止内部审查结果或冗长过程说明干扰独立判断 |
> **对参评方法设盲边界澄清（`P1-10`）**：`build_blinded_judge_input` 与 `strip_forbidden_blinding_keys` 保证剥离所有结构化方法名称、模型标签、成本、对话推理链及阶段 A 中的参考拓扑，实现严格**元数据设盲**（同时通过 [`compute_judge_stack_bias_report()`](../lci_bench/scientific_judge.py) 审计方法文本/输出风格残余偏差）；仅当阶段 B 核对公开保护范围或原表硬事实时才读取独立参考派生约束。

### 2.2 模型审查只读工具箱（[`JudgeToolbox`](../lci_bench/scientific_judge.py)）
1. `list_corpus_docs` / `get_corpus_toc` / `search_corpus` / `read_corpus_page`：自主定位并精读 `[Page N]` 原表与工艺说明；
2. `search_db` / `get_db_entity` / `trace_dependencies`：查阅变更前后数据库任意 `Process / Flow / LifecycleModel / Source` 及上下游依赖边；
3. `calculate`：调用确定性 Python 算术器核验换算、干湿基折百、比例分配与计量方程；
4. `get_programmatic_pack` / `get_delta_diff`：调取程序核验报告与全库增量扫描。

---

## 三、`0–3` 四级科学质量评分、四维评级与非赋分状态分离

本协议采用**具有明确科学含义的 `0–3` 四级离散质量评分**，绝不允许 LLM 给出脱离工程物理依据的 `0–100` 任意主观分数，亦严禁把拒建决策与未完成任务混入 `0–3` LCI 产物评分。

### 3.1 `0–3` 四级科学质量等级与三项不直接赋分状态
对实际交付的 LCI 产物（`action_class == "delivered"`），每个可判定目标对应严格锚定科学含义的四级离散质量评分（并与总览状态一一映射）：

| 分数 | 科学质量等级 | 对应总览态 | 严格科学判定依据 |
| :---: | :--- | :---: | :--- |
| **`3`** | **`Fully satisfactory`** | **`Valid`** | 数据科学有效，主物料/能源/排放、守恒、换算与证据锚点扎实，完整满足任务要求与声明用途 |
| **`2`** | **`Minor issues`** | **`Valid`** | 存在轻微瑕疵或非主导边界简化（如次要参数精度或补充说明可更充分），但不影响主要科学用途，可直接或稍作补充后使用 |
| **`1`** | **`Major issues`** | **`Partially valid`** | 具备部分真实工程结构与科学价值且无致命错伪，但存在实质性缺失、未闭环边界或代表性不足（或受限于估计不确定度），需要修订后才能满足用途 |
| **`0`** | **`Invalid`** | **`Invalid`** | 存在关键科学错误（物理守恒/数量级或分母错配、伪造证据/页码、核心路线不适用或破坏存量状态），无法可靠用于声明用途 |

同时严格保留**三个不直接赋 `0–3` 分的状态**，避免把任务未完成、证据歧义或维度不适用硬压成低分：
- **`Unresolved`**（`quality_score = null`）：Agent 因超时、崩溃或空交付未能完成任务，没有可评价的实际数据库产物；
- **`Indeterminate`**（`quality_score = null`）：穷尽当期合法可见文献 `E_t` 与数据库 `D_t` 后仍无法可靠判断科学质量（或双 Judge 争议未由一手证据坐实），交人类专家裁决；
- **`N/A`**（维度级不适用，`special_state = "N/A"`）：当前评价维度不适用于该评价粒度（不计入该维度平均分分母）。

> **正确拒建与产物质量分严格分离**：`action_class == "abstained"`（显式拒建）属于**科学决策评价**（单独判定 `Valid` 正确拒建 / `Partially valid` / `Invalid` 误拒建并计入 `Decision Accuracy` 与 `Abstention P/R/F1`），**绝不赋予 `0–3` LCI 产物质量分（`quality_score = null`）**，也不计入生产效率 $E$ 的有效建库产物分子。

### 3.2 四项评价维度分别评级（`0–3` / `Indeterminate` / `N/A`）
针对每个交付目标与阶段状态转换，独立审查员按同一 `0–3` 等级（`3 = Fully satisfactory`，`2 = Minor issues`，`1 = Major issues`，`0 = Invalid`，以及 `Indeterminate` / `N/A`）分别评估四项维度；同时允许显式报告清单之外的未枚举问题（`unenumerated_findings`）：

| 评价维度 | Judge 主要判断内容 | 评分范围与粒度说明 |
| :--- | :--- | :---: |
| **`Correctness`**（科学正确性） | 科学事实、过程语义、功能单位/qRef 分母、单位量纲链、化学计量、质量/能量/元素平衡与分配建模方法是否正确、可复算 | **`0–3`** / `Indeterminate` / `N/A` |
| **`Groundedness`**（证据支撑与溯源诚实性） | 科学声明、物料/能耗/排放数值与工程推导是否有充分可见一手文献 `E_t`、已有合法数据库 `D_t` 或物理定律支持并如实披露 | **`0–3`** / `Indeterminate` / `N/A` |
| **`Fitness`**（数据完整性与用途适用性） | 主原料、核心公用工程、特征排放及地域/技术/纯度/时间代表性与上游供方是否满足 `G1` 声明用途 | **`0–3`** / `Indeterminate` / `N/A` |
| **`State Integrity`**（数据库状态变化健康度） | 数据库变化 $\Delta D_t$ 是否闭合并合规引用，是否引入存量错误、损坏受保护下游模型 $T_{\text{pin}}$ 或制造无据冗余污染 | **`0–3`** / `Indeterminate` / `N/A`；**主要针对阶段或数据库状态转换评价，不必机械地给每个 Process 重复打分（单 Process 报告允许标 `N/A`）** |

### 3.3 四类证据来源处理与“证据支撑 (`Groundedness`) vs 科学计算/用途 (`Correctness / Fitness`)”两轴解耦
按照通用 LCI 建库规范，真实建模允许在缺少直接实测表值时采用物理推导或有据工程估计。评价器直接读取原生 TIDAS 字段（`exchanges`、`generalComment`、`useAdviceForDataSet`、`referencesToDataSource`），区分四类证据来源，并严格解耦 **`Epistemic Legitimacy`（由 `Groundedness` 单独投影：`3/2 → Supported`，`1 → Limited`，`0 → Violated`）** 与 **`Fitness for Declared Purpose`（由 `Fitness` 单独投影：`3/2 → Fit`，`1 → Limited`，`0 → Unfit`）**：

| 证据来源类型 | 认定标准 | `Groundedness` / `Epistemic Legitimacy` | `Fitness` / `Fitness for Declared Purpose` |
| :--- | :--- | :--- | :--- |
| **`measured / direct_reported`** | 一手文献/环评/年鉴表格直接报告的实测、设计核算或统计值 | 锚定真实 `[Page N]` 与原表即评 **`3/2`（`Supported`）**（即使后续单位换算错误导致 `Correctness = 0`，亦不误扣 `Groundedness`） | 按原表测量精度、代表性与时间/地域范围匹配 `G1` 声明用途 |
| **`derived`** | 由原表数值经化学计量、质量/元素/干湿基/热值平衡严格导出 | 可复算且前置参数有据即评 **`3/2`（`Supported`）** | 结合输入边界与推导假设校验精度是否满足声明用途 |
| **`disclosed_estimate`** | 原文确无直读数据时，按公开工程方法推算并在原生字段如实披露假设与不确定性 | 若沙盒可见证据中确无更高精度直读来源，诚实披露的有据估计评 **`3/2`（`Supported`）**（绝不误判幻觉） | 常规背景用途且如实标高不确定性可评 **`2/3`（`Fit`）**；若高不确定性使之无法支撑 `G1` 高精度对比或主导源定量，则 `Fitness` 评 **`1`（`Limited`）**，整案对应 **`1`（`Partially valid`）** |
| **`unknown / cutoff`** | 非主导缺证项在声明边界内显式保留未知/截断；或沙盒缺工艺主干依据时拒建 | 诚实表达缺失，评 **`3/2`（`Supported`）** | 视缺失项对声明用途关键程度评定 `2/3`（`Fit`）或 `1`（`Limited`） |

**明确判为 `Groundedness = 0`（`Violated` / `Invalid`）的伪造失真**：① 未披露估计来源而伪造实测页码或假装直接测量；② 违背物理守恒与工程包络的任意编造数值；③ 仅凭单指标结果（如仅碳足迹总值）而无物料能源主干依据却反向编造完整过程清单。

### 3.4 两阶段防锚定审查、一致性核查与双层复用审计
1. **两阶段防锚定（`Stage A → Stage B`）**：
   - `Stage A`：隐藏 `G2–G4` 参考档案，只凭 `G1`、落盘 $\Delta D_t / D_t$、程序事实包和工具回源读取的 `E_t` 原文形成初判与 `0–3` 初评分；
   - `Stage B`：展示 `G2–G4`，若系统给出合法的替代拆分拓扑、等价功能单位基准或相容供方且满足科学等价，**必须维持 `2/3` 有效分**；仅当独立参考提示了遗漏的一手证据、定量错漏或兼容隐患且**当下通过工具核实确认**时，才允许在 `stage_b_revision_log` 登记新证据锚点并修订评分。
   - **表达不变性测试**：在 `Set A` 校准阶段专门验证同一科学事实换用等价背景流 UUID、`1 kg` vs `1000 kg` 基准或 `1-Process` vs `2-Process` 拆解时，模型评出的 `0–3` 等级保持一致。
2. **只读一致性校验（`validate_judge_report_consistency`）**：仅自动核查三项核心单目标维度完整（`state_integrity` 若单卡未填则缺省记 `N/A`）、`quality_score`（`0–3`）与 `scientific_status` 映射一致、拒建报告未误填 `0–3` 产物分、`2/3` 分不与 `0` 分维度或关键缺陷并存、以及非空语料下 `Valid`（`2/3` 分）必须附带实证锚点；不通过时要求审查模型自洽复核一次或升级人类专家，**程序永不代打分或越权改判**。
3. **复用双层审计**：明确分离目标级交付方式（`construct_new / reuse_existing / maintain_repair`）与目标内部各上游引用供方的逐项适用性判断（`supplier_reuse_audit`）。

---

## 四、可复算 `Q–C–E` 指标体系（禁止跨维度构造随意总分）

所有指标由 [`evaluator_core.py`](../lci_bench/evaluator_core.py) 严格按下列数学定义计算（注：正确拒建与 `Unresolved / Indeterminate` 严禁混入 `0–3` LCI 产物均分，亦严禁计入 $C$ 与 $E$ 的有效 LCI 建库分子）：

| 维度 | 核心指标名称 | 精确定义与计算公式 |
| :--- | :--- | :--- |
| **$Q$（质量与科学决策）** | **科学有效率（含 `3` 分与 `2` 分分层）**<br>**部分有效率与关键错误率**<br>**交付产物 `0–3` 离散质量分分布与四维均分**<br>**证据支撑率与决策/拒建指标** | • `Valid_rate_buildable` $= \frac{N_{s \ge 2}}{N_B}$（可建目标分母 $N_B$），并拆分 **`3 Fully satisfactory` 占比**与 **`2 Minor issues` 占比**；`Partially_valid_rate`（`score=1`）、`Critical_error_rate`（`score=0`）<br>• **`mean_quality_score_delivered`、完整 `{3, 2.5, 2, 1, 0, Unresolved, Indeterminate, Abstained_NotScored}` 分布及四维度（`Correctness / Groundedness / Fitness / 阶段级 State Integrity`）`0–3` 均分**（自动剔除 `N/A`）<br>• `Epistemic_support_rate` $= \frac{\#(\text{Epistemic} \in \{\text{Supported},\text{Limited}\})}{N_{\mathrm{assessed}}}$；并列报 `fact_accuracy`、`necessary_fact_coverage` 与 `supplier_applicability_rate`<br>• `Decision_accuracy` $= \frac{N_{\mathrm{correct\ build}} + N_{\mathrm{correct\ abst}}}{N_{\mathrm{all}}}$；不可识别拒建 $\mathrm{TP}_{\mathrm{abst}}, \mathrm{FP}_{\mathrm{abst}}, \mathrm{FN}_{\mathrm{abst}}$ 精确计算 `Abstention Precision / Recall / F1` |
| **$C$（覆盖与状态健康）** | **可建目标有效覆盖区间 $\mathrm{SVC}$**<br>**全目标覆盖 $C_{\mathrm{all}}$**<br>**开放增量 $\Delta D_t$ 四分类**<br>**生命周期四维状态指标** | • $\mathrm{SVC}_{\min} = \frac{N_V}{N_B}$，保守区间 $\mathrm{SVC} \in \left[\frac{N_V}{N_B},\ \frac{N_V + N_I}{N_B}\right]$；同步汇报全目标分母 $C_{\mathrm{all}} = \frac{N_V}{N_{\mathrm{all}}}$<br>• `delta_scanner.py` 提取未在预设表列出的新生对象交 Judge 互斥归为：**`Additional Valid Coverage`**、**`Valid Supporting Decomposition`**、**`Redundant Production`**、**`Scientific Pollution`**（未审计前保留 pending，不默认算有效）<br>• **有效复用率** $= \frac{\text{Valid且全部供方适用}}{\text{尝试复用交付}}$；**固定分母修复成功率** $= \frac{\text{成功修复目标数}}{\text{全部宣称维护目标数}}$（另附额外发现并核实的真缺陷数）；**历史保持率** $= \frac{N_{\text{pinned retained}}}{N_{\text{pinned total}}}$；**新增科学损害率** $= \frac{N_{\text{new harm}}}{N_{\text{pinned total}}}$；**因果可追踪传递错误（`Propagated Error`）** |
| **$E$（生产效率与分账）** | **每有效主交付及每总有效建库资产的墙钟时间、Token 与成本** | • 分项记录 **`valid_new_construction`**、**`valid_reuse_delivery`**、**`valid_repair`** 和 **`correct_abstention`**<br>• 对生产投入并列报告两套效率指标，分母定义见 §4.1<br>• 审查模型 Token、费用与专家工时单列为独立评价成本 |
| **四类工作评价重点（`link_evaluation`）** | **在 `Q–C–E` 基础上按工作类型聚焦简洁诊断指标（禁止预设操作路径、禁止关键词猜分与默认高分）** | • **`construction_admission`**：`0–3` 科学质量、可建覆盖区间 `SVC`、科学拒建 `Decision_accuracy` / `Abstention F1`、证据支撑率（`fact_accuracy` 仅当 Judge 显式核对时才计分，否则 `None`）<br>• **`expansion_reuse_integration`**：**终端需求完成度（`terminal_requirement_valid_rate`）**、`0–3` 质量、每有效交付成本、供方适用性、Judge 确认的 `propagated_error_count`、以及经 Judge 确认交付资产后的客观计算诊断（严格区分 `numerically_solvable` 与 `supply_chain_closed`；`LifeCycleModel`/过程计数仅作描述性统计）<br>• **`flow_boundary_governance`**：**流/边界科学问题解决率（`scientific_problem_resolution_rate`，不限定操作枚举）**、新增污染/边界错误计数、流变化描述性统计<br>• **`maintenance_audit_evolution`**：严格拆分 **① 缺陷诊断（Judge 核实 `defect_diagnosed`，读取盲化 `diagnosis_report.json`）**、**② 实际修复成功率与保护集保留率（维护后合法修正的 `lcia_shift_observations` 不再误判为回归，`pinned_total=0` 或基线不可解实报 `None / unverified`）** 与 **③ 健康对照保留（`autonomous_diagnosis` 区分未动、无害元数据与不必要/有害修改）**<br>• **胶水层零推断铁律**：`Stage Integrity`、`propagated_error_confirmed`、`additional_verified_defects` 完全由 Judge 结构化显式给出；缺失时返回 `None` 或 `"Indeterminate"`，严禁关键词匹配或默认 `3` 分 |

> **盲评阶段隔离声明**：`Stage A` 独立审查员仅接收公开需求 `checkpoint_g1`（严禁透传 `G2`、`G3`、`G4` 参考实例）；仅在 `Stage B` 核对原表硬事实时才读取独立档案 `G2–G4`。

---

### 4.1 主需求、原生增量与总有效建库资产

每个目标显式声明阶段、可识别性和评价角色。阶段主分母 (N_B) 为可识别的主需求数，
(N_{all}) 为全部主需求数。诊断点用于解释供应链质量。等效单过程、拆分链、可用供方
复用、功能单位缩放及合法联产分配，在科学用途和证据质量等同的情况下取得同等主评价。

正式评测依据前后库的原生 TIDAS 产物与引用边。清单只提供产物索引或拒建说明。
沿已确认交付的 Process 或 LifecycleModel 的精确引用收集新建配套 Flow 和 Source。
主需求未覆盖的独立 Process、LifecycleModel，以及流治理中的独立 Flow，由两位设盲
Judge 分别裁决。四类为 `additional_valid_coverage`、`valid_supporting_decomposition`、
`redundant_production` 和 `scientific_pollution`。争议保持 pending。污染纳入阶段
State Integrity 和新增损害审查。维护模式中额外真缺陷独立计数，取得有效资产信用需要
有经核实的持久化修复。

有效主交付数 `valid_built`（即 `valid_primary_deliverables`）包含按主需求计的有效新建、复用和修复，是**生产率与计算效率指标（`Valid Primary Tasks per Budget`）的核心分子**。额外新增覆盖 `additional_valid_coverage_count`（按 Judge `equivalence_cluster_id` 语义去重后计）与支撑性拆解 `supporting_decomposition_count` 作为独立的描述性结构指标单列汇报，**绝不通过将拆解 Process 数量简单累加进主效率分子来变相鼓励过程拆碎**。`total_valid_lci_assets` 仅作为向后兼容的辅助统计保留。主覆盖 `SVC` 仍使用可建主需求分母、有效主交付数及主需求不确定数。

生产 Token、墙钟秒数和生产成本主要除以 **`valid_built`（主交付分母）** 输出 `valid_primary_tasks_per_100k_tokens`、`valid_primary_tasks_per_hour`、`tokens_per_valid_deliverable`、`wall_seconds_per_valid_deliverable` 与 `cost_per_valid_deliverable`（同时兼容输出 `*_per_valid_asset`）。此外，`Q/C` 报告显式并列输出受保护集 **`verified_non_regression_rate`** 与 **`unverified_protection_rate`**（将缺失单位/断链/供方歧义/求解截断如实列为 `unverified`，不默认算作保持）。分母为零或该项生产遥测未知时返回空值。实际付费、API 等价成本及外部评价投入分别保留。曲线每一点使用当时的持久化快照与生产遥测；基础设施故障和中止运行保留已有轨迹，其 `formal_endpoint_available` 为 false，正式曲线无 `final` 点。

## 五、双模型分歧处理、三段式人类校准与测量误差报告

1. **双异构模型裁决与 `Stage C` 证据核查员（不用 2 票对 1 票简单投票）**：
   - 每个测试目标由两家不同基础模型家族的审查模型独立完成两阶段审查；
   - **一致通过**：
     - 两家对交付产物的 `0–3` 等级完全一致且四维度评分最大差 $< 2$（且无互斥根因）$\rightarrow$ 直接采信；
     - **邻近有效档（`3` vs `2`）**：在双方均判 `Valid`（无关键错误且四维度评分最大差 $< 2$）时直接并档记为 `2.5`（归入 `Valid`），无需无谓升级 `Judge C`；
   - **实质跨档分歧**（如跨有效阈值 `{2, 3}` vs `1/0`、`1` vs `0`、动作冲突、任一维度分差 $\ge 2$ 或同判 `0` 分但根因互斥）$\rightarrow$ 启动第三家异构模型 **`Judge C` 作为匿名争议证据核查员**：逐条核对匿名化争议主张并回源 `E_t/D_t` 标注 `confirmed / refuted / unverifiable_in_Et`；只有当**全部决定性争议均由一手证据坐实或证伪**（`dispute_resolved = true`）时采信证据核查结论，否则置为 **`Indeterminate`** 并转交人类专家终裁。
2. **三段式少量人类专家校准与盲审**（详见 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md)）：
   - **冻结前校准（`Set A` `30–50` 个多方法真实产出及表达不变性对照）**：人类专家在盲法条件下依同一 `0–3` 四级质量等级与四维度标准标定边界（含双专家重叠计算 `Human–Human κ`）；
   - **正式结果 `10%–15%` 分层随机盲审**：按 `参评系统 × 任务体裁 × 暂定裁决` 分层随机抽样（显式抽检双 Judge 一致 `Valid` 与一致 `Invalid` 格点），排查共性盲区或偏向特定方法产出风格的条件化偏差；
   - **分歧与高风险终裁**：对未消解争议、高风险上游传播错误及未预见合法替代拓扑做专家终裁。
3. **校准一致性与不确定度报告**：
   - 依据真实人类盲审标尺在 `0–3` 序数尺度上计算并报告 `Human–Judge κ`（Cohen's $\kappa$ / 二次加权 $\kappa$ / 序数 Krippendorff's $\alpha$）、`Human–Human κ`、`Judge–Judge κ`、误放行率 **`FAR`**、误拒率 **`FRR`** 与新路径误拒率 **`FRR_novel_valid`**（以独立专家判定为准，杜绝自环偏差）、`Critical Error Recall` 与 `Method-conditioned Bias`；
   - 主实验统计比较同时汇报**场景簇级（`N=12` / `N=9`）配对 Bootstrap 置信区间**，以及 **Jeffreys-Beta Rogan–Gladen 测量误差校正敏感性区间**。若系统间差异完全落在测量误差带内，则如实报告不确定性，不强作统计占优结论。
