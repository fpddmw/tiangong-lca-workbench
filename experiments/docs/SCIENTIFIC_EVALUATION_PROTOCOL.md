# Scientific Evaluation Protocol（科学评价最高协议 · 唯一权威评价规范）

> [!IMPORTANT]
> 本文档为当前研究中**科学评价、独立 `LLM-as-a-Judge` 审查、确定性核验工具、`Q–C–E` 指标计算、少量人类专家校准与误差报告**的唯一现行最高权威协议。
> 原先写入 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md) 第 5.5 节及 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 第 1.5 节的 **“正式评测全程零 `LLM-as-a-Judge` / 纯程序确定性多解裁决”** 条款自本协议生效起**正式废止**。

---

## 一、核心科学评价原则

1. **科学有效性定义铁律**：**科学建模可以被确定性核验的部分，不等于科学建模的全部；确定性是验证工具的属性，不是科学有效性的定义。** 真正的 Problem-first 不仅意味着 Method 不应反向定义科学问题，也意味着 Evaluation 不应为了程序自动判卷便利而反向缩小科学问题。
2. **同行评审式三方自然协同**：对标 `ecoinvent` 数据审查体系与 US EPA LCI 数据质量框架，评价架构映射为最自然的科学分工：
   - **参评 Agent** = 自主数据生产与维护者（仅对落盘原生数据库变动 $D_t = D_{t-1} \oplus \Delta D_t$ 与可选辅助定位信息负责）；
   - **确定性程序（Programmatic Verification Helpers）** = 客观核验、数学计算与全库差异提取工具（提供硬事实呈堂证供，**废止主裁判地位**）；
   - **对参评方法设盲的独立科学审稿人（Method-Blinded Independent LLM Judges）** = 自主回源读文献、查数据库、调工具并承担主要科学裁决的评价主体；
   - **少量人类领域专家** = 冻结前校准、正式结果分层随机盲审、重大科学分歧终裁与评价不确定度标定。
3. **禁止评价流程“做题化”与“行政官僚化”**：评价本身不构建具有十几个角色或固定思考顺序的庞大 Judge Harness；要求统一的是**输入证据范围、对参评方法设盲边界、四维科学 Rubric 与可审计输出格式**，具体检索、查库与核验顺序由 Judge Agent 自主完成。

---

## 二、极简自主评价流程（4 步闭环）

```text
[1] 实际科学产物：公开目标 G_t + 当期合法原始文献 E_t + (D_{t-1}, D_t, ΔD_t) + 匿名原生说明
       │
       ├──▶ [2] 确定性程序工具（前置于事实包 & 供 Judge 按需主动调用）
       │      • TIDAS Schema / 引用完整性 / 不可变版本 / T_pin 保护 / 基本流方向 / 单位量纲链
       │      • 质量/元素平衡算术、子图边界消元投影、EF 3.1 LCIA 求解、全库 ΔD_t 差异扫描
       │      （仅输出客观事实报告与残差数值；严禁以个案关键词表或 UUID 白名单代替科学判卷）
       │
       ▼
[3] 异构双模型家族独立审查（Method-Blinded Judge A & Judge B，分歧时启 Judge C / 人类终裁）
       • 阶段 A（防锚定优先回源）：先审 G_t + ΔD_t/D_t + 程序事实包 + 自主检索 E_t 原文形成初判
       • 阶段 B（独立科学参考对照）：对照 verified_facts / 科学原则 / 非排他参考实例做交叉核实
       • 按四项核心科学判断给出维度结论、可审计证据/计算锚点与 5 态目标裁决
       │
       ▼
[4] 少量人类专家校准抽检 & 确定性指标计算 Q–C–E
       • 分层随机盲审发现双 Judge 一致盲区/方法偏向，计算偏差校正区间
       • 程序严格依据固定可复算数学公式汇总 Q / C / E 主指标与状态演化指标
```

### 2.1 对参评方法设盲边界（Method Blinding）

| 输入信息项 | 是否提供给 Judge | 说明 |
| :--- | :---: | :--- |
| 真实公开科学目标 $G_t$ | **是** | 原样提供业务/科学需求与声明用途 |
| 当期合法原始文献库 $E_t$ | **是** | Judge 可全文检索与精确读取 `[Page N]` 原文 |
| 状态前后全库 $D_{t-1}$、$D_t$ 及全库增量 $\Delta D_t$ | **是** | 允许自主查读任一供方/下游对象（严禁只给摘要） |
| 落盘数据集内嵌科学说明与可选 `submission_manifest.json` | **是** | 若未提供自定义 `manifest`，不得因此惩罚原生有效产出 |
| 确定性程序核验事实包与按需计算工具 | **是** | 提供客观算术/引用/LCIA/差异事实 |
| 独立科学参考（阶段 B 展示：`verified_facts`, `domain_principles`, `non_exclusive_ref`） | **阶段 B 展示** | 阶段 A 先隐去参考实例，防止锚定偏倚 |
| **参评方法名称、基座模型名、工作流类型** | **否（严格设盲）** | 消除模型偏好与方法标签先入为主 |
| **工作台内部 `Reviewer PASS` 回执、Author 推理链 / 对话轨迹** | **否（严格设盲）** | 防止文风、长推理或内审通过背书干扰独立审稿 |
| **生产耗时、Token 消耗、API 费用、其他方法评分** | **否（严格设盲）** | 防止因投入资源多或篇幅长给出虚高质量评价；全部单案绝对评价 |

### 2.2 Judge 自主只读工具集

所有 Judge 共享简洁的只读工具接口（`lci_bench/scientific_judge.py` 中的 `JudgeToolbox`），自主决定查核路径：
1. `search_corpus` / `read_corpus_page`：检索当期合法可见文献并精读 `[Page N]` 原表与上下文；
2. `search_db` / `get_db_entity`：按双语名称或 `(kind, uuid, version)` 读取 $D_{t-1}$ 与 $D_t$ 任意过程/流/模型/来源全文；
3. `trace_dependencies`：追踪上下游供应拓扑与锁定下游消费依赖；
4. `calculate`：调用精确 Python 计算器核对单位换算、批次比例、浓度折百、干湿基与化学计量；
5. `get_programmatic_pack` / `get_delta_diff`：调取 Schema、物理 ledger、边界消元投影、EF 3.1 LCIA 求解值及全库 $\Delta D_t$ 变更详情。

---

## 三、四项核心科学判断 Rubric、防锚定两阶段审查与 5 态裁决

### 3.1 四项核心科学判断（正文精简对齐，细则作内部核查提示）

1. **`Correctness`（科学正确性）**：所建工业对象、功能单位、定量参考流（qRef）、单位链、分母尺度、物理/元素平衡及计算/分配方法是否科学准确？
2. **`Groundedness`（证据支撑与溯源诚实性）**：关键物料、能源、排放、假设及工程推导是否真有当期合法原始证据或物理定律支撑？Judge 必须实质分辨**原表实测/核算、设计规划值、可复算物理推导、有据披露的工程估计、诚实截断**与**未披露伪造 / 单指标反推编造**（**不强制 Agent 在 JSON 中手填自定义溯源标签字段**）。
3. **`Fitness`（完整性与声明用途适用性）**：满足 $G_t$ 声明用途所需的主原料、核心公用工程、特征排放与技术/地域/时间/纯度代表性供方是否充分且适用？**严格保持“证据合法性（Epistemic Legitimacy）”与“用途适用性（Fitness for Purpose）”的科学区分**：诚实披露且受限于原文缺值的合理估计/截断在证据伦理上合法（不判编造），但若不确定性或关键缺口实质限制了声明用途，数据用途适应性记为受限（`Partially valid`）。
4. **`State Integrity`（数据库状态健康与非回归）**：实际数据库变更 $\Delta D_t$ 是否干净闭合，是否造成无关存量篡改、受保护下游模型计算退化或无据冗余污染？对于开放补缺与维护任务，额外新建的 `Process / LifecycleModel` 或新发现的历史缺陷，由 Judge 依据科学实质归类（见第 4 节），不再仅因未出现在预设表里而被判作垃圾。

- 每项判断给出明确科学等级：**`Satisfied`**（满足用途）、**`Minor Issue`**（轻微瑕疵不影响主用途）、**`Major Issue`**（实质不足或局限，需修订或降级用途）、**`Critical Error`**（导致科学无效的关键错误）、**`Indeterminate`**（现有证据不足定案）或 **`Not Applicable`**（当期任务体裁不适用，如独立单元过程不考核上游全背景链）。同时**显式允许 Judge 报告 Rubric 未预设的新型科学问题**。

### 3.2 两阶段防锚定审查协议（Anti-Anchoring & Representation-Invariance）

1. **Stage A（Primary-Evidence-First）**：Judge 仅依据公开目标 $G_t$、实际产物、程序客观事实包与自主回源读取的文献原文形成初步科学判断（此时**隐藏专家参考建模实例**，避免先入为主）。
2. **Stage B（Independent Scientific Reference Cross-Check）**：揭示该目标的独立科学参考档案（Strict 3-Part Separation）：
   - `verified_facts`（硬事实，原 `G2` 仅保留可回源表格数值、化学组成与真实审稿记录，**彻底剔除专家选用的跨厂工程代理值**）；
   - `domain_principles_and_risks`（专业评判要点与已知陷阱，原 `G3` 改为自然科学指导，**废除封闭 UUID 白名单与硬锁推导标签**）；
   - `non_exclusive_reference_instance`（专家参考建模实例与对照 LCIA，原 `G4` 显式标为**非排他参照，绝不充当唯一模板**）。
   Judge 若因发现合法替代方案或更优证据而与参考实例不同，**必须接受有效方案**；亦允许 Judge 在充分证据下指出参考档案自身的潜在疏漏并提请专家裁决。
3. **表达不变性校准（Representation-Invariance Check）**：在 `Set A` 校准阶段专门验证同一科学内容采用等价背景流 UUID、`1 kg` vs `1000 kg` 功能单位基准、以及等效 `1-Process` vs `2-Process` 拆解时，Judge 给出的裁决保持高度一致。

### 3.3 5 态目标裁决规则与决策行为分账

- **`Valid`**：全部适用判断为 `Satisfied` 或 `Minor Issue`（`Epistemic Legitimacy = Supported`，`Fitness = Fit`）。
- **`Partially valid`**：无 `Critical Error` 且无关键未决项，但存在 `Major Issue` 或因证据客观缺失导致的诚实截断/代理受限（`Supported` 但 `Fitness = Limited`）。
- **`Invalid`**：任一适用判断确认存在 `Critical Error`（伪造数据、分母数量级错误、严重错连不适用工艺/供方、破坏受保护资产、单指标反推编造等）。
- **`Unresolved`**：未产出可定位落盘结果且非合法拒建（超时、崩溃或自身门禁未过阻塞）。
- **`Indeterminate`**：未见 `Critical Error`，但经升级复核后关键科学争议仍无法可靠定案（以保守覆盖区间 $[L, U]$ 保留）。
- **独立行为与决策会计**：**`Correct Abstention`（不可识别目标上的正确拒建）**记为科学决策成功并计入 $Q$，**严格不计入 $C$ 与 $E$ 的有效建库资产分子**；错误拒建、超时与门禁阻塞如实保留原始失败记录。

---

## 四、确定性 `Q–C–E` 指标定义（可精确复算，禁止拼凑加权总分）

| 维度 | 论文核心主指标 | 配套科学诊断与状态子指标 |
| :--- | :--- | :--- |
| **$Q$（科学质量）** | **科学有效率（`Valid / Partially valid` 占比）**<br>**关键科学错误率（`Critical Error Rate`）** | 证据支撑率、定量事实准确率 vs 必要事实覆盖率（允许合法替代）、`Med\|RE\|`、供方适用率、科学决策准确率与拒建 `Precision / Recall / F1` |
| **$C$（覆盖与状态健康）** | **科学有效目标覆盖率 $\mathrm{SVC}$**<br>（对应预先核实的参考可建/修目标）<br>**科学状态损害（`Scientific State Damage`）** | 保守区间 $\mathrm{SVC} \in [\frac{N_V}{N_B}, \frac{N_V + N_I}{N_B}]$ 与全目标分母口径 $C_{\mathrm{all}}$；开放增量四分法；**生命周期五指标**：有效复用率、修复成功率（含自主新发现真实缺陷）、历史保持率、新增科学损害率、因果可追踪 `Propagated Error` |
| **$E$（生产效率）** | **每合格科学交付消耗的墙钟时间、生产 Token 与生产美元成本** | 累计与边际生产成本、分项合格交付计数（新建/复用/修复/正确拒建）、成本—有效覆盖 Pareto 前沿；**独立评价成本（`Evaluation Cost`）严格单列分账** |

- **开放增量 $\Delta D_t$ 四分类定义**（由 `delta_scanner.py` 提取结构变更，由 Judge 裁决科学属性，彻底取消对合理拆解/新发现的机械扣分）：
  1. `Reference Coverage`：完成了多少核实参考需求目标；
  2. `Additional Valid Coverage`：额外自主发现并经 Judge 核实科学有效的真实产业缺口或合理模块化拆解资产；
  3. `Redundant Production`：库内已有直接科学适用资产却无必要重复新建；
  4. `Scientific Pollution`：无证据支撑、有关键科学错误或未授权破坏存量的有害新建/修改。
- **核心交付记账隔离**：$E$ 分子严格分列 `valid_new_construction`、`valid_reuse_delivery`、`valid_repair` 与 `correct_abstention`，严禁拿 JSON 文件数量刷吞吐，亦严禁拿秒拒填充有效 LCI 产率。

---

## 五、异构双 Judge 交叉裁决、少量人类校准与误差报告

1. **双 Judge + 升级复核**：所有主实验核心目标均由两家不同基础模型家族的 `Judge A / Judge B` 独立审查；
   - 5 态结论与关键错误判定一致 $\rightarrow$ 形成暂定裁决并进入**分层随机专家盲审池**；
   - 存在实质跨档分歧、关键状态损害认定分歧或重大新路径争议 $\rightarrow$ 启动异构 `Judge C` 定向复核分歧证据链；仍未弥合或高风险案例转**人类专家终裁**（禁止单纯数票代替证据核查）。
2. **三段式少量人类专家工作（防“两家 LLM 一起犯错或共偏好”）**：
   - **冻结前校准（`Set A` 约 `30–50` 个真实/受控多方法产出 + 表达不变性对照）**：由人类专家盲标对齐四维 Rubric 边界；
   - **正式结果分层随机盲审（主实验 `10%–15%` 起步抽检）**：按**参评方法 × 任务体裁 × 暂定裁决档位（含双 Judge 一致 `Valid` 与一致 `Invalid`）**分层随机抽样，专门排查双 Judge 共性盲区与方法条件化偏倚；在抽检与校准子集安排双专家重叠盲标测算 **`Human–Human κ`**；
   - **疑难与分歧终裁**：针对实质分歧、高风险 `Propagated Error` 与新路径争议给出最终专家裁决。
3. **评价器元验证与测量误差报告**：
   - 原先由开发者编写的 `28` 套 `Set A` 夹具仅保留为**确定性核验辅助工具（Schema/单位/矩阵/Diff）的工程回归单测**，绝不再冒充科学评价器的准确率验证；
   - 正式结果如实报告基于人类盲审真值测算的 **`FAR`、`FRR`、`Critical Error Recall`、`Human–Judge κ`、`Human–Human κ`、`Judge–Judge κ`、`Method-conditioned Bias` 与 `Indeterminate Rate`**；
   - 借鉴统计校准文献（如 ICML 2026 *How to Correctly Report LLM-as-a-Judge Evaluations* 的测量误差校准思想，针对我们的**聚类任务结构与多态裁决**做相应适配而非生搬全局单一阈值），报告校准后点估计及含 Judge 测量误差的区间估计——若主要方法间的效应差落在评价器测量误差带内，严格克制不做统计占优宣称。
