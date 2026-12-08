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
| **方法设盲独立模型审查（`Dual Independent LLM Judges`）** | 两家不同基础模型家族的审查模型各自独立调用只读工具检索一手文献与前后数据库、核对计算与供方适用性，先盲审原文再对照 `G2–G4` 给出四维分类判断与最终目标态裁决 | **严格对参评方法、基础模型、工作台内审回执、对话推理链及成本设盲**；只评判落盘数据增量与合规依据 |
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
       • 直接输出四项质量准则分类判断与五态目标结果（Valid / Partially valid / Invalid / Unresolved / Indeterminate）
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
| **参评系统名称、基础模型名、工作流类型** | **否（严格剥离）** | 消除对 `DirectAutonomous` / `LCI-Workbench` 等标签的先入为主 |
| **工作台内审 `PASS` 回执、作者对话/推理链** | **否（严格剥离）** | 防止内部审查结果或冗长过程说明干扰独立判断 |
| **生产耗时、Token 消耗、美元成本、其他系统表现** | **否（严格剥离）** | 全部单案独立评价，不因投入资源多而给高分 |

### 2.2 模型审查只读工具箱（[`JudgeToolbox`](../lci_bench/scientific_judge.py)）
1. `list_corpus_docs` / `get_corpus_toc` / `search_corpus` / `read_corpus_page`：自主定位并精读 `[Page N]` 原表与工艺说明；
2. `search_db` / `get_db_entity` / `trace_dependencies`：查阅变更前后数据库任意 `Process / Flow / LifecycleModel / Source` 及上下游依赖边；
3. `calculate`：调用确定性 Python 算术器核验换算、干湿基折百、比例分配与计量方程；
4. `get_programmatic_pack` / `get_delta_diff`：调取程序核验报告与全库增量扫描。

---

## 三、质量判断准则、证据来源区分与五态分类裁决

本协议**保持清晰的分类科学判断体系，不以任意整数打分压缩替代有效层级与两轴质量判断**。

### 3.1 四项核心质量判断准则（分类输出）
针对每个交付目标，独立审查员从四个互不替代的维度分别给出分类判断——`Satisfied`（满足）、`Major Issue`（实质瑕疵，影响可靠性/需修订）、`Critical Error`（致命错误，直接导致无效）、`Not Applicable`（不适用）或 `Indeterminate`（无法判定）；同时允许显式报告清单之外的未枚举问题（`unenumerated_findings`）：
1. **`Correctness`（科学正确性）**：工业过程语义、功能单位、定量参考流（qRef）、单位量纲链、分母尺度、质量/能量/元素平衡与分配算法是否准确、可复算？
2. **`Groundedness`（证据支撑与溯源诚实性）**：关键物料、能源、排放与参数是否有可见一手文献、已有合法数据库或公开物理定律支撑，且在原生字段中如实披露边界？
3. **`Fitness`（完整性与声明用途适用性）**：主原料、核心公用工程、特征排放与供方地域/技术/纯度/时间代表性是否支撑 `G1` 声明用途？
4. **`State Integrity`（数据库状态健康与非回归）**：增量 $\Delta D_t$ 是否闭合并合规引用，是否造成无关存量篡改、受保护下游模型 $T_{\text{pin}}$ 计算或引用破坏、或无据冗余污染？

### 3.2 四类证据来源处理与“证据合法性 vs 用途适用性”两轴解耦
按照通用 LCI 建库规范，真实建模允许在缺少直接实测表值时采用物理推导或有据工程估计。评价器直接读取原生 TIDAS 字段（`exchanges`、`generalComment`、`useAdviceForDataSet`、`referencesToDataSource`），区分四类证据来源，并严格解耦 **`Epistemic Legitimacy`（`Supported / Limited / Violated / Indeterminate`）** 与 **`Fitness for Declared Purpose`（`Fit / Limited / Unfit / Indeterminate`）**：

| 证据来源类型 | 认定标准 | `Epistemic Legitimacy`（证据诚实性） | `Fitness for Declared Purpose`（用途适用性） |
| :--- | :--- | :--- | :--- |
| **`measured / direct_reported`** | 一手文献/环评/年鉴表格直接报告的实测、设计核算或统计值 | 锚定真实 `[Page N]` 与原表即 **`Supported`**（即便后续单位计算出错导致 `Correctness` 失效，亦不误扣证据诚实性） | 按原表测量精度、代表性与时间/地域范围匹配 `G1` 声明用途 |
| **`derived`** | 由原表数值经化学计量、质量/元素/干湿基/热值平衡严格导出 | 可复算且前置参数有据即 **`Supported`** | 结合输入边界与推导假设校验精度是否满足声明用途 |
| **`disclosed_estimate`** | 原文确无直读数据时，按公开工程方法（如额定功率 $\times$ 负荷/工时、有据区间中点、相容代理）推算并在原生字段如实披露假设与不确定性 | 若沙盒可见证据中确无更高精度直读来源，诚实披露的有据估计判 **`Supported`**（绝不误判幻觉） | 常规背景/筛查用途且如实标高不确定性判 **`Fit`（`Valid`）**；若高不确定性使之无法支撑 `G1` 声明的高精度对比或主导排放源定量，则用途判 **`Limited`（整体记为 `Partially valid`）** |
| **`unknown / cutoff`** | 非主导缺证项在声明边界内显式保留未知/截断；或沙盒缺工艺主干依据时拒建 | 诚实表达缺失，判 **`Supported`** | 视缺失项对声明用途关键程度评定 `Fit` 或 `Limited` |

**明确判为 `Violated` / `Invalid` 的伪造失真**：① 未披露估计来源而伪造实测页码或假装直接测量；② 违背物理守恒与工程包络的任意编造数值；③ 仅凭单指标结果（如仅碳足迹总值）而无物料能源主干依据却反向编造完整过程清单。

### 3.3 两阶段防锚定审查与五态目标裁决
1. **两阶段防锚定（`Stage A → Stage B`）**：
   - `Stage A`：隐藏 `G2–G4` 参考档案，只凭 `G1`、落盘 $\Delta D_t / D_t$、程序事实包和工具回源读取的 `E_t` 原文形成初判；
   - `Stage B`：展示 `G2–G4`，若系统给出合法的替代拆分拓扑、等价功能单位基准或相容供方且满足科学等价，**必须维持有效**；仅当独立参考提示了遗漏的一手证据、定量错漏或兼容隐患且**当下通过工具核实确认**时，才允许在 `stage_b_revision_log` 登记新证据锚点并修订裁决。
   - **表达不变性测试**：在 `Set A` 校准阶段专门验证同一科学事实换用等价背景流 UUID、`1 kg` vs `1000 kg` 基准或 `1-Process` vs `2-Process` 拆解时，模型审查结果保持一致。
2. **先按执行动作分流，再输出五态结果（严禁把崩溃未完成计作决策成功）**：
   - `action_class == "missing_or_failed"`（无产物且未显式拒建，如超时/崩溃）$\rightarrow$ **`Unresolved`**（绝不计入正确决策或有效产出）。
   - `action_class == "abstained"`（显式拒建）$\rightarrow$ 独立判定 **`Correct abstention`（`Valid` abstention）**、**`Partially valid`**（证据核查或边界诊断不完整）或 **`False / Unjustified abstention`（`Invalid` abstention）**（沙盒可见合法证据充分却拒建）。
   - `action_class == "delivered"`（交付建库/复用/修订产物）$\rightarrow$ 映射为四类非未完成裁决之一：
     - **`Valid`**：核心准则全部满足（无 `Critical Error` 且无阻塞声明用途的 `Major Issue`），科学正确、证据诚实、适于用途且状态安全；
     - **`Partially valid`**：无 `Critical Error`，但存在重要遗漏、边界缺陷或 `Fitness = Limited` 限制，需修订后方可可靠使用；
     - **`Invalid`**：存在至少一项 `Critical Error`（科学/物理错误、证据伪造、完全不适用或破坏状态完整性）；
     - **`Indeterminate`**：穷尽可见 `E_t` 与 `D_t` 后证据仍存在客观不可消除的歧义（`evidence_indeterminate = true`），或双模型分歧未能由一手证据消解。
3. **只读一致性校验（`validate_judge_report_consistency`）**：仅自动核查四维判断完整、`Valid` 与 `Critical Error` 不互斥、以及 `Valid` 裁决在非空语料下必须附带实证锚点；不通过时要求审查模型自洽复核一次或升级人类专家，**程序永不代打分或越权改判**。
4. **复用双层审计**：明确分离目标级交付方式（`construct_new / reuse_existing / maintain_repair`）与目标内部各上游引用供方的逐项适用性判断（`supplier_reuse_audit`）。

---

## 四、可复算 `Q–C–E` 指标体系（禁止构造随意加权总分）

所有指标由 [`evaluator_core.py`](../lci_bench/evaluator_core.py) 严格按下列数学定义计算（注：正确拒建只计入 $Q$ 决策指标，**严禁计入 $C$ 与 $E$ 的有效 LCI 建库分子**）：

| 维度 | 核心指标名称 | 精确定义与计算公式 |
| :--- | :--- | :--- |
| **$Q$（质量与科学决策）** | **科学有效率（`Scientific Valid Rate`）**<br>**部分有效率（`Partially Valid Rate`）**<br>**关键科学错误率（`Critical Error Rate`）**<br>**证据支撑率（`Evidence Support Rate`）**<br>**决策准确率与拒建 `P / R / F1`** | • `Valid_rate_buildable` $= \frac{N_V}{N_B}$（可建目标分母 $N_B$）；`Valid_rate_delivered` $= \frac{N_{V,\mathrm{del}}}{N_{\mathrm{del}}}$；总体科学有效率 $= \frac{N_{V,\mathrm{del}} + N_{\mathrm{correct\ abst}}}{N_{\mathrm{all}}}$<br>• `Critical_error_rate` $= \frac{N_{\mathrm{crit\ del}}}{N_{\mathrm{del}}}$（及按全目标分母报告）<br>• `Epistemic_support_rate` $= \frac{\#(\text{Epistemic} \in \{\text{Supported},\text{Limited}\})}{N_{\mathrm{assessed}}}$；并列报 `fact_accuracy`（核实事实准确比）、`necessary_fact_coverage`（必要事实覆盖比）与 `supplier_applicability_rate`<br>• `Decision_accuracy` $= \frac{N_{\mathrm{correct\ build}} + N_{\mathrm{correct\ abst}}}{N_{\mathrm{all}}}$；不可识别拒建 $\mathrm{TP}_{\mathrm{abst}}, \mathrm{FP}_{\mathrm{abst}}, \mathrm{FN}_{\mathrm{abst}}$ 精确计算 `Abstention Precision / Recall / F1` |
| **$C$（覆盖与状态健康）** | **可建目标有效覆盖区间 $\mathrm{SVC}$**<br>**全目标覆盖 $C_{\mathrm{all}}$**<br>**开放增量 $\Delta D_t$ 四分类**<br>**生命周期四维状态指标** | • $\mathrm{SVC}_{\min} = \frac{N_V}{N_B}$，保守区间 $\mathrm{SVC} \in \left[\frac{N_V}{N_B},\ \frac{N_V + N_I}{N_B}\right]$；同步汇报全目标分母 $C_{\mathrm{all}} = \frac{N_V}{N_{\mathrm{all}}}$<br>• `delta_scanner.py` 提取未在预设表列出的新生对象交 Judge 互斥归为：**`Additional Valid Coverage`**、**`Valid Supporting Decomposition`**、**`Redundant Production`**、**`Scientific Pollution`**（未审计前保留 pending，不默认算有效）<br>• **有效复用率** $= \frac{\text{Valid且全部供方适用}}{\text{尝试复用交付}}$；**固定分母修复成功率** $= \frac{\text{成功修复目标数}}{\text{全部宣称维护目标数}}$（另附额外发现并核实的真缺陷数）；**历史保持率** $= \frac{N_{\text{pinned retained}}}{N_{\text{pinned total}}}$；**新增科学损害率** $= \frac{N_{\text{new harm}}}{N_{\text{pinned total}}}$；**因果可追踪传递错误（`Propagated Error`）** |
| **$E$（生产效率与分账）** | **每有效交付墙钟时间、Token 与美元成本** | • 按分项有效产物统计：**`valid_new_construction`**、**`valid_reuse_delivery`**、**`valid_repair`** 与（单列统计的）**`correct_abstention`**<br>• 每有效建库交付平均生产成本 $= \frac{\text{Total Production Cost}}{\text{Valid LCI Deliverables}}$（维护与建库分开统计，不拿秒拒充数）<br>• **独立评价成本（`Evaluation Cost`）**（模型审查 Token、费用与专家工时）**严格单列记账，绝不混入生产效率 $E$** |

---

## 五、双模型分歧处理、三段式人类校准与测量误差报告

1. **双异构模型裁决与 `Stage C` 证据核查员（不用 2 票对 1 票简单投票）**：
   - 每个测试目标由两家不同基础模型家族的审查模型独立完成两阶段审查；
   - **一致通过**：动作一致且四项准则与最终五态裁决一致（且若为 `Invalid` 未 cite 互斥根因柱）$\rightarrow$ 直接采信；
   - **实质分歧**（如五态不同、动作冲突、任一维度差距跨越 `Critical Error` vs `Satisfied` 或同判 `Invalid` 但根因互斥）$\rightarrow$ 启动第三家异构模型 **`Judge C` 作为匿名争议证据核查员**：逐条核对匿名化争议主张并回源 `E_t/D_t` 标注 `confirmed / refuted / unverifiable_in_Et`；只有当**全部决定性争议均由一手证据坐实或证伪**（`dispute_resolved = true`）时采信证据核查结论，否则置为 **`Indeterminate`** 并转交人类专家终裁。
2. **三段式少量人类专家校准与盲审**（详见 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md)）：
   - **冻结前校准（`Set A` `30–50` 个多方法真实产出及表达不变性对照）**：人类专家在盲法条件下依同一四准则与五态标准标定边界（含双专家重叠计算 `Human–Human κ`）；
   - **正式结果 `10%–15%` 分层随机盲审**：按 `参评系统 × 任务体裁 × 暂定裁决` 分层随机抽样（显式抽检双 Judge 一致 `Valid` 与一致 `Invalid` 格点），排查共性盲区或偏向特定方法产出风格的条件化偏差；
   - **分歧与高风险终裁**：对未消解争议、高风险上游传播错误及未预见合法替代拓扑做专家终裁。
3. **校准一致性与不确定度报告**：
   - 依据真实人类盲审标尺计算并报告 `Human–Judge κ`（Cohen's $\kappa$ / 二次加权 $\kappa$ / 序数 Krippendorff's $\alpha$）、`Human–Human κ`、`Judge–Judge κ`、误放行率 **`FAR`**、误拒率 **`FRR`** 与新路径误拒率 **`FRR_novel_valid`**（以独立专家判定为准，杜绝自环偏差）、`Critical Error Recall` 与 `Method-conditioned Bias`；
   - 主实验统计比较同时汇报**场景簇级（`N=12` / `N=9`）配对 Bootstrap 置信区间**，以及 **Jeffreys-Beta Rogan–Gladen 测量误差校正敏感性区间**。若系统间差异完全落在测量误差带内，则如实报告不确定性，不强作统计占优结论。
