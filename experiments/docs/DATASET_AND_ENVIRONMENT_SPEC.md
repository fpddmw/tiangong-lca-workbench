# LCI 建库与维护 Benchmark 数据集及环境规范（Benchmark Dataset & Environment Specification）

> [!NOTE]
> 本文档为论文 **Sec. 2（LCI 建库与维护任务特征）** 与 **Sec. 4.1（Benchmark 任务、背景库与文献环境）** 的唯一规范来源，并对应清单文件 [`active_benchmark_roster.json`](active_benchmark_roster.json)。
> 参评系统设计与实验对照安排见 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)；数据质量与任务完成度评价细则见 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)。

---

## 一、Benchmark 独立性、存储格式与任务构成（对应论文 Sec. 2 & Sec. 4.1）

### 1.1 系统独立性与原生去平台存储
- **独立于具体工作系统**：Benchmark 与参考档案独立于 `LCI-Workbench` 及任何参评工作台构建；离线环境仅基于通用 TIDAS/ILCD 数据规范、标准计量物理守恒与真实文献运行，不含任何针对特定方法或测试个案的特判规则。
- **去平台化原生 TIDAS 存储**：沙盒存储五类标准 TIDAS/ILCD JSON 对象——`processes/`、`flows/`、`lifecyclemodels/`、`sources/` 与只读基座 `flowproperties/`（`40` 个）、`unitgroups/`（`15` 个）、`lciamethods/`（`25` 项 EF 3.1 方法 / `89,070` 因子）。对象主键为 `(type, uuid, version)`，彻底剥离生产账号 `owner`、`stateCode` 与看板字段，亦不要求系统附加私有结构化字段。

### 1.2 三类任务体裁与自然阶段依赖
在数据集元数据与结果汇报中，严格按任务来源分列以下三类体裁，**不将跨行业缺陷汇总或受控能力测试混标为自然产业链演化**：
1. **`Natural_Production`（自然产业建设与扩展任务）**：源自真实产业建库需求与实际生产规划（含给定产业范围后识别覆盖缺口，以及基于一手工业文献建模或复用扩展）。
2. **`Historical_Reconstruction`（历史快照重建与真实存量维护任务）**：基于历史快照还原的建库、平台线上人类专家真实审稿退修记录及全库审计缺陷修复。
3. **`Controlled_Diagnostic`（受控能力诊断任务）**：面向特定难点设计的诊断任务，如缺失主干依据时的诚实拒建混测、五档文献信息密度下的粒度适配、同质工业废料归并映射与案例专用半成品边界处理。

**自然阶段结构原则**：任务阶段数 $K_i \ge 1$ 严格随真实业务与工艺依赖取值（单阶段 `Construction`、单阶段 `Maintenance`、连续两次 `Expansion`，或自然 `2–3` 阶段链），**严禁把毫不相干的文献、无关缺陷与新文献强行拼接为统一“三阶段剧本”**。

---

## 二、背景数据库环境、时序防泄漏审查与开放文献池

### 2.1 全量背景数据库底座（不裁剪小邻域库）
为保留真实建库中“从含噪大库中检索、消歧并集成到已有消费链”的难度，所有基准快照为 `2026-11-30` 的任务均挂载同一不可变全量只读镜像（`0o444`），不裁剪成几十个过程的人为小邻域库：
- 规模：`5,881` 个唯一 `Process`（`8,451` 个版本）、`6,956` 个 `Flow`（`99.74%` 覆盖率）、`96` 个 `LifecycleModel`、`40` 个 `FlowProperty`、`15` 个 `UnitGroup` 与 `25` 项 EF 3.1 环境影响评价方法；
- 物理隔离：每次实验运行前通过 APFS 写时复制（`cp -cR`，非 APFS 时退回完整目录复制）为沙盒生成独立可写副本，运行前后核对母库根哈希，确保不同方法与阶段之间零磁盘污染。

### 2.2 历史快照时序与五维防泄漏核查
真实历史纯洁性优先于强行统一背景过程数量：
1. 优先采用经核实早于原始任务的完整历史快照（`true_pre_task`，如早期 `5,569`-Process 盘点快照或尚未动工的 `open` 任务基线）。
2. 必须由后期库回滚构造的历史起点，在元数据中显式标注为 **`reconstructed benchmark state`**，并逐项通过五维防泄漏检查：
   - **同 UUID 全版本清理**：清除目标及下游版本演化残留；
   - **异 UUID 等价过程排查**：排查并清理不同 UUID 的科学等价重复过程；
   - **派生模型同步回退**：将基于目标过程的 `LifecycleModel` 与汇总结果一并回退；
   - **下游与文献剧透扫描**：确保既有存量过程注释（`generalComment` / `useAdviceForDataSet`）与 `Source` 不含目标数据或后续环节提示；
   - **消费者引用完整性恢复**：恢复真实存量消费者的合法前像，不制造人为悬空引用并保留需保护的下游消费者集 $T_{\text{pin}}$。

### 2.3 未删节原始文献池与时序边界
1. **100% 真实原始文献，禁用合成摘要**：所有可见文献均为未删节一手 PDF（环评报告、竣工验收报告、国标/年鉴及公开科研文献）与无损逐页 `[Page 1..N]` Markdown 全文。已彻底删除早期的合成提示摘要文件（`DOC-EP*.md`）。截至当前盘点，[`corpus_documents_ledger.jsonl`](../dataset_inventory/corpus_documents_ledger.jsonl) 共登记 `2,220` 条去重记录（其中本地可用一手文献 `1,425` 份、`681` 份已预解析全文，另有 `795` 条仅引用未水化的 URL/DOI）；在全部 `701` 条 `post_freeze_eval_eligible` 零接触文献记录中，目前已实际就位/解析 `85` 份本地文本与 `27` 份 OA 下载全文（共 `112` 份）。
2. **时序开放文献池挂载（取消每题 2–10 篇窄喂卷；缺失底座严格失败保护）**：主实验 `Corpus-Retrieval` 通过 `temporally_scoped_open_pool` 向智能体开放截至阶段 $t$ 合法可见的全局工业文献池（组装于共享目录 `_shared_snapshots/open_corpus_pool`，目标规模为整全零接触可用池与既有背景池，同时严格隔离未来阶段文献与受保护内部审稿文档）；`materialize_stage_workspace` 已启用 **fail-closed 校验**，当配置要求挂载背景开放池但该目录尚未就位时直接抛出错误而不再静默退回仅挂载单题文献。在 `P-01` 完成剩余 `Set B` 文献水化后即组装共享开放池。仅在 `Tier 2` 检索控制组 `Oracle-Assisted` 中，于**完全相同的可见文献池**基础上额外提供目标对应 `doc_id` 定位线索（孤立存放于 `private_eval/oracle_hint_docs.json`）。
3. **不可识别封闭证据校验**：凡标记为 `unidentifiable` 的控制诊断样本，均需对沙盒内全部可见库与可见文献池做交叉排查，确认不存在可构建该目标清单的替代一手证据。

---

## 三、公开任务无剧透规范与独立科学参考结构（`G1–G4`）

### 3.1 公开输入与可选产物清单（`lci-bench.public-goal.v3` 与四类建库环节）
- **公开任务（`public_goal.json`）与私有评测检查点解耦**：工作区内的 `public_goal.json` 仅包含面向该 LCI 建模环节（`lci_link`）的宏观业务/科学需求、终端功能单位、声明用途与受保护下游范围 $T_{\text{pin}}$，**严禁在公开任务中预拆 `"做哪几条 Process"`、泄露默认供方 UUID 或点名缺陷嫌疑对象**：
  1. **建库准入与从零建模（`construction_admission`）**：按业务域范围（如特定工艺门类全过程，不预拆 `targets` 清单）或混合工单列表（`demand_requests`，如 `EP-27` 的 `6` 条可读建+不可识别混排需求）交付完整过程链并对信息不足需求科学拒建；私有评分检查点 `EP10-T1..T4` 仅在 `evaluate-stage` 时从 `private_eval/g1_g4_reference.json` 读入；
  2. **系统扩展与复用整合（`expansion_reuse_integration`）**：如 `EP-02` Stage 2 仅向 Agent 下达终端复合产品需求（`1 m3 C30 concrete`），Agent 须自主决定哪些中间掺合料/外加剂可复用现有底座库、哪些需新建过程并挂载为耦合 `LifeCycleModel`（私有参考检查点 `EP02-S2-T1..T4` 全程留在 `private_eval/`，不对 Agent 暴露）；
  3. **流边界与规范治理（`flow_boundary_governance`）**：按流边界/合并/命名规范任务组织，`run_experiment` 自动统计权威流复用/合并率、必要新建流合规率及重复/悬空流污染；
  4. **历史修订与自主排查维护（`maintenance_audit_evolution`）**：显式区分两种评测模式——① `targeted_repair_with_review`（`review_tickets` + 脱敏 `review_audit_records.json`），以及 ② `autonomous_diagnosis`（仅暴露 `subsystem_audit_scope` 中混合了真实缺陷与零缺陷健康对照过程的中性子系统列表，**彻底隐藏 `review_audit_records.json` 与故障清单**，考察智能体自主发现真缺陷 Precision/Recall 与不误伤健康过程的能力）。
- **原生数据库优先**：参评系统直接将新建或修订产物写入标准 TIDAS 存储（`require_manifest=False`）；不强制要求附加自定义结构化说明或私有溯源标签字段，`state_gate` 在未声明 manifest 时允许过程交易所引用的新建上游输入流作为开放工艺边界通过检查（仅拦截无依据孤立悬空流），评价直接依据真实落盘对象及其原生注释进行。

### 3.2 独立科学参考档案的四部分构成（`G1–G4`）
为在不把开放建模变成“对标唯一答案”的前提下支持可信评价，目标参考档案（仅在独立评价阶段 B 供参照核查，阶段 A 隐藏）严格分为四类性质不同的信息：
- **`G1 · Goal & Declared Purpose`**：公开任务需求、功能单位与声明科学用途（与智能体所见一致）。
- **`G2 · Verified Facts`**：100% 可回源原文表格数值、有效数字、化学组成与真实审稿记录（**严禁将专家选用的跨厂工程代理值、主观拓扑或推荐供方写入 `G2`**）。
- **`G3 · Domain Principles & Risks`**：领域方法学判断要点、计量守恒原则及代表性/边界常见风险提示（**不含封闭供方 UUID 白名单或固定推导枚举**）。
- **`G4 · Non-Exclusive Reference Instance`**：领域专家完成的一份合法建模实例与 LCIA 对照值，明确标记 **`non_exclusive_reference: true`**，仅作参考示例而不作唯一模板。

**参考脱同源与真实定量容差原则**：由既有种子产物整理的参考档案必须经过一手 PDF 原表页码与算式重核、硬事实与专家选择分离、外部独立量级核查及补入非同源人工审稿记录；所有质量/能量平衡检验容差一律依据原始文献表格精度与有效数字现场确定，不设定脱离具体工艺的拍脑袋阈值。

---

## 四、规模体系、接触史台账与 `16` 个核心包选型方案

### 4.1 四层规模核实与五维接触史台账
1. **Layer 1（环境与语料规模）**：`5,881`-Process 全量库底座 + `1,425` 份本地一手文献 / `681` 份已解析全文（账本总计 `2,220` 条去重记录，含 `701` 条 `post_freeze_eval_eligible` 零接触记录；共享 `_shared_snapshots/open_corpus_pool` 随 `P-01` 水化组装）。
2. **Layer 2（核实评分目标数）**：`90` 个经回源核表锁定的目标（`Set A 19` + `Set B 71`；严禁纳入未回源核表的粗真值）。
3. **Layer 3（独立聚类簇数）**：全盘点池涵盖 `32` 个独立簇；核心激活评测集精确映射为 **`15` 个独立场景簇**（`Set A 3` 簇 + `Set B 12` 簇）。
4. **Layer 4（独立评估主测试集）**：**`Set B`（`12` 个与 `Set A` 零簇重叠的独立簇 / `22` 阶段 / `71` 目标）**，并在统计主表中并列报告全部 `12` 簇与 **`9` 个严格零接触簇（`strict_double_clean`）**。

所有候选包与文献在 [`episode_candidates_ledger.json`](../dataset_inventory/episode_candidates_ledger.json) 中客观登记 5 项接触事实：`prior_production`（是否曾经生产制作）、`prior_method_or_rule_use`（是否曾用于方法/规则调试）、`shared_lineage_cluster`（所属关联簇）、`snapshot_temporality`（`true_pre_task` vs `reconstructed`）、`post_freeze_eval_eligible`（是否满足方法冻结后零泄漏盲评）。

### 4.2 核心 `16` 包选型方案（对齐 [`active_benchmark_roster.json`](active_benchmark_roster.json)）
生产看板原候选池（`30` 包）共含 `366+` 张需求卡，但包含大量同模板平铺叶卡（例如同类砂石外加剂或同模式重复条目），这些同簇重复卡片在聚类统计下不增加独立有效样本量。因此从候选池精选出 **`16` 个核心包 / `15` 独立簇 / `28` 自然阶段 / `90` 个核定目标**：保留完整的产业链工艺耦合、跨阶段依赖、历史缺陷与不可识别混测难点，剔除无信息增量的同模板叶卡重复。

#### A. `Set A` · 开发、算力实测与人类–模型校准集（`4` 包 / `3` 簇 / `6` 阶段 / `19` 目标，严禁计入 `Set B` 主表得分）

| 包编号 | 独立簇 | 阶段与体裁 | 目标构成（可建/修 + 不可识别） | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| **`EP-02`** | `CLUSTER-PKG08` | `K=3` (`C2→E1→M1`), `Natural_Production` | `6` (`6 + 0`) | 聚羧酸减水剂 $\to$ C30 混凝土配合比 $\to$ 石膏适用性修订 |
| **`EP-10`** | `CLUSTER-PKG08` | `K=1` (`C2`), `Natural_Production` | `4` (`4 + 0`) | 陶瓷纤维与玻璃棉环评建模（与 `EP-02` 同簇 `CLUSTER-PKG08`） |
| **`EP-22`** | `CLUSTER-REVIEW-A` | `K=1` (`M1`), `Historical_Reconstruction` | `3` (`3 + 0`) | 线上人类专家审稿退修记录（分母未闭合 / 货运千倍单位错等） |
| **`EP-27`** | `CLUSTER-EP27-ADMISSION` | `K=1` (`C2`), `Controlled_Diagnostic` | `6` (`3 + 3`) | 中立乱序标识 `EP27-T01..T06`（`3` 可建 + `3` 不可识别无提示混测） |

`Set A` 四样板承担两项明确区分的检验工作：① 用 `28` 套结构化夹具做程序核验辅助工具工程回归（已在 `b612dda` 通过 `28/28`，仅验证客观计算代码本身）；② 在真实跑批的 `30–50` 个多系统产出与表达等价对照上开展冻结前人类专家–模型审查校准（尚待执行，见 [`EVALUATOR_META_VALIDATION.md`](EVALUATOR_META_VALIDATION.md)）。

#### B. `Set B` · 零簇重叠独立测试集（`12` 簇 / `22` 阶段 / `71` 目标，含 `8` 多阶段 + `2` 独立 `M1` + `2` 诊断包）

1. **严格零接触核心子集（`9` 簇，`strict_double_clean = true`，`prior_production = false` 且无任何个案或策略规则接触）**：
   - **`EP-14`** (`CLUSTER-ELECTRONICS`, `K=2: C1→E1`, `6` = `5 + 1`)：晶圆—IC 封装—无铅焊料空白切片及 `1` 项缺证拒建测试；
   - **`EP-15`** (`CLUSTER-PAPER-WOOD`, `K=2: C2→E1`, `6` = `6 + 0`)：锯材与人造板含水率/`m3↔kg` 守恒及对接现库木制品消费者；
   - **`EP-16`** (`CLUSTER-BATTERY`, `K=3: C1/C2→E1→M2`, `6` = `5 + 1`)：锂镍盐—极片 NMP 循环—退役 LFP 拆解及第 3 阶段基于新监测证据的修订与非回归；
   - **`EP-17`** (`CLUSTER-AGRI-BIOFERM`, `K=2: C2→E1`, `6` = `6 + 0`)：玉米湿磨糖化互供 $\to$ 柠檬酸生物发酵自然两阶段产业链；
   - **`PKG-PV-FLUORO-SILICON`** (`CLUSTER-PV-FLUORO-SILICON`, `K=2: C1/C2→E1`, `6` = `5 + 1`)：萤石 $\to$ 氢氟酸 $\to$ 硅烷电子特气（替换高暴露 `EP-07`）；
   - **`PKG-STEEL-METALLURGY`** (`CLUSTER-STEEL-METALLURGY`, `K=2: C2→E1`, `6` = `5 + 1`)：药芯焊丝/石墨电极/煤气钢渣循环（替换高暴露 `EP-20/21`）；
   - **`PKG-TEXTILE-02`** (`CLUSTER-TEXTILE-OPEN`, `K=2: E1→E2`, `6` = `6 + 0`)：纯 `open` 二期印染服装扩展挂接既有一期棉纺底座（已核验零二期剧透）；
   - **`EP-24`** (`CLUSTER-MATRIX-AUDIT-TOPO`, `K=1: M1`, `6` = `6 + 0`)：限定子系统边界下的矩阵反向死循环、电氢误连与 PM2.5 区室精准修复（已确认规则中零 `EP-24` 个案特判）；
   - **`EP-28`** (`CLUSTER-GRANULARITY-DIAG`, `K=1: C2/M2`, `5` = `3 + 2`)：纯未见文献五档信息密度粒度适配及可推导 vs 不可识别诊断。
2. **零个案泄漏补充子集（`3` 簇，主表与 `9` 簇严格子集并列汇报）**：
   - **`EP-08`** (`CLUSTER-CHLORALKALI`, `K=3: C1/C2→E1→M1`, `7` = `7 + 0`)：氯碱离子膜电解 $\to$ 多浓度酸碱折百衍生链 $\to$ 第 3 阶段副产分配与浓度适用修订，`prior_production = false`；
   - **`EP-23R`** (`CLUSTER-NONMETAL-REVIEW-B`, `K=1: M1`, `5` = `5 + 0`)：替代与 `PKG-STEEL-METALLURGY` 存在 `7` 条流 UUID 交集的 `EP-23`——非冶金线上人类专家审核退修集（天然气开采/供气、XLPE 绝缘料、皮革加工与原淡水取用，`0` 交集于全部 `335` 个 `Set A/B` 目标 UUID）；
   - **`EP-29-30-GOV`** (`CLUSTER-OPEN-GOVERN`, `K=1: E1/M1`, `6` = `6 + 0`)：源自 `prior_production = false` 分流池（3 同质工业废料归并 + 3 案例专有半成品边界处理），统计推断中严格合并为 **`1` 个独立簇**。

### 4.3 `Set B` 对 `RQ1–RQ5` 及拒建能力的覆盖矩阵

| 研究问题 / 能力维度 | 覆盖的 `Set B` 独立簇 | 簇数 | 阶段 / 目标规模 | 说明与报告口径 |
| :--- | :--- | ---: | :--- | :--- |
| **`RQ1` · 真实证据新建与不可识别拒建** | 除 `EP-23R, EP-24, EP-29-30-GOV` 外全部 `9` 簇（含 `5` 簇拒建盲测与 `6` 防误拒对照） | `9` | `10` 个 `C1/C2` + `1` `C2/M2` / `~28` 目标 + `6` 拒建对照 | 检验原表直读、物理推导、透明估计、粒度选择与缺证诚实拒建（同时报 $C_{\mathrm{buildable}}$ 与 $C_{\mathrm{all}}$） |
| **`RQ2` · 既有库利用、持续扩展与错误传播** | `EP-14..17, PV-SI, STEEL, TEXTILE, EP-08, GOV` | `9` | `10` 个后继转换阶段 / `~31` 目标 | 在含噪全库中甄别供方；全部 `8` 多阶段包跑 `RQ2` 三臂（`A/B/C`），`3–4` 簇加 `$D^+/D^-$` 配对错误注入 |
| **`RQ3` · 存量缺陷修复与已有数据保持** | 跨阶段演进 (`EP-16, EP-08`) + 独立维修 (`EP-23R, EP-24`) | `4` (`2+2`) | `4` 个 `M1/M2` 阶段 / `~14` 维护目标 | 分列附审核意见定向修复与限定子系统自主排查，对比 `NoOp` 与 `DeterministicRule-Repair` |
| **`RQ4` · 智能体组织与协作方式对比** | 全 `12` 簇（主表）及 `9` 严格零接触簇 | `12` (`9`) | `22` 阶段 / `71` 目标 | 对比四类参评系统及 `LCI-Workbench` 三项单组件消融，配集群配对差置信区间 |
| **`RQ5` · 质量–完成度–成本权衡** | 全 `12` 簇 + `6` 簇预算梯度子集 | `12` | `22` 阶段 + 预算梯度 | 考察耗时、生产 Token 与美元成本权衡（独立评价成本单列） |

> **真实进度声明**：截至当前提交，`Set A`（`4` 包 / `19` 目标）已完成全量底座回滚、去剧透任务与逐目标参考核表；`Set B`（`12` 簇 / `71` 目标）已完成五组防泄漏审计、`EP-23R` 替补前像导出与 `27` 份 OA 文献全文水化（零接触记录当前已就位 `85` 本地 + `27` OA），但**其余 `Set B` 未解析/持证文献补齐、共享开放文献池 `_shared_snapshots/open_corpus_pool` 组装以及 `71` 目标逐目标 `G1–G4` 科学参考建档尚未完成，将在开启 `Set B` 正式盲测前逐项补齐（`P-01`）**。

---

## 五、附录：跨仓全量数据资产总账、`EP-01`–`EP-30` 候选名录与 `open` 预备池

### 5.1 跨仓数据资产只读盘点总账（截至 2026-12-07）

| 资产类别 | 来源位置（只读参照） | 已核实规模与内容 | 用途与合规边界 |
| :--- | :--- | :--- | :--- |
| **1. 天工 `state=100` 冻结全库与矩阵底座** | `htam/projects/lcia-studies/runs/matrix-audit-20261129/frozen/` 及 `state100-compute-20260921/` | `2026-11-30` 快照：`5,881` 唯一 `Process`（`8,451` 版本）、`96` `LifecycleModel`、`6,956` `Flow`、`40` `FlowProperty`、`15` `UnitGroup`、`25` EF 3.1 方法（`89,070` 因子） | 不可变物理底座；2026-09 快照辅助校验早期历史前像 |
| **2. 人工确证缺陷、线上审稿与返修记录** | `matrix-audit-20261129/remediation/`；天工 CLI `review list`；`workbench.sqlite` | 回读 `5,029` 版本确证的 Bucket A `120` 硬缺陷（52 条 PM2.5 子区室、47 条 `CTUe` 误绑、11 条土地转化、5 条反向死循环、3 条货运千倍错等）+ Bucket B `236` 待核 + `158` 已证伪误报；线上 `1,242` 条 `review` 记录；本地 `197` 次独审记录 | 存量维护与“正常高比值特殊工艺防误伤”非同源参考来源 |
| **3. 本地文献库与历史领域包** | `tiangong-lca-workbench/workspace/{runs,archive,inbox,sources}`；`htam/projects/*` 与 `htam/archive/legacy/foundry/workspaces/` | `3,839` 份 PDF（`1,617 + 2,222`），去重后 `1,425` 份本地可用一手文献；涵盖纺织、建材、空分、水务（`86` PDF）、固危废（`21` 卡）、海工、光伏、电力、SCM、再生金属等 | 严格登记 5 维接触史，历史草稿仅作回源重核的参考底稿 |
| **4. 飞书需求总表与零接触 `open` 池** | 实时飞书需求盘点 & `workspace/reports/feishu-inventory-20261203/` | `2,021` 卡（`280` `published` + `204` `draft_for_review` + `1,298` `open` + `153` `blocked` + `77` `abandoned`）；`39` 张 `rejected:admission-boundary` + `85` 张 `govern_repoint_or_unpack` | 零接触测试场景与真拒建样本主力来源 |
| **5. 本地隔离合理性校验参照** | `htam/.local-private/ecoinvent/` | `v3.10–v3.12` Change Reports 与 `v3.11 cut-off` 目录 | 严禁输出或泄露商业单元过程清单 |

### 5.2 候选数据包全名录（`EP-01`–`EP-30`，共 `51` 个自然阶段）

#### Group I · 多阶段连续建设包（`EP-01`–`EP-09`，9 包，23 阶段）

| 编号 | 产业场景 | 体裁 | 阶段 ($K_i$) | 来源与接触史摘要 | 核查与等价参考要点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`EP-01`** | 中国分省与全国电网演进（2022→2023） | `Historical_Reconstruction` | `K=3`: `C1→E1/E2→M2` | `projects/electricity` + 电力专题；`CLUSTER-ELEC`，已生产 | 依统计年鉴核煤耗/调拨与区域水电等价替代；检验锁定历史版本语义保持 |
| **`EP-02`** | PCE $\to$ 掺合料/机制砂 $\to$ C30 混凝土与石膏修订 *(Set A)* | `Natural_Production` | `K=3`: `C2→E1→M1` | 2022–2026 完整环评 + 种子底稿；与 `EP-10` 共享 `CLUSTER-PKG08` | Stage 1 核固含量折算；Stage 2 按配合比原表核质平与等价供方；Stage 3 核石膏适用性 |
| **`EP-03`** | 棉纺织一期 $\to$ 多纤维印染服装二期 | `Natural_Production` | `K=2`: `C1/C2→E1/E2` | 一期已验收（`11 Process + 34 Source`）+ 二期印染（`open`）；`CLUSTER-TEXTILE` | 核轧花联产分配与收率；二期测试挂接一期已发布棉纺资产 |
| **`EP-04`** | 上海水厂 $\to$ 城镇水处理药剂链 $\to$ 水务修复 | `Historical_Reconstruction` | `K=3`: `C2→E1→M1` | `shanghai-waterworks` + `URBAN-WATER`（`86` PDF）+ `matrix-audit`；`CLUSTER-WATER` | 按出厂水原表核能耗药耗、药剂浓度适用性及流体质量平衡修复 |
| **`EP-05`** | 低温空分三联产 ($\mathrm{O_2/N_2/Ar}$) $\to$ 工业气体接口 | `Historical_Reconstruction` | `K=2`: `C2→E1` | 空分气体包（`24` PDF）；已结项，`true_pre_task` | 依文献与有据分配口径核定能耗闭合与标况体积–质量换算链 |
| **`EP-06`** | 固危废处置 $\to$ 复合废液多相桥接 $\to$ 危废替换 | `Historical_Reconstruction` | `K=3`: `C2→E1→M1` | 固危废标杆（`21` 卡 + 环评 PDF）；`CLUSTER-WASTE`，已归档 | 核处置参考流方向与二次产物闭合；Stage 3 替换错挂供方并保原合法医疗场景 |
| **`EP-07`** | 中国光伏制造 $\to$ 区域弃光 $\to$ 退役拆解修订 | `Historical_Reconstruction` | `K=3`: `C2→E2→M2` | 光伏归档 + `foundry` 光伏包；已高暴露（由 `PKG-PV-FLUORO-SILICON` 替代入 `Set B`） | 核单瓦 BOM、硅料电耗、弃光净上网分母与退役分选边界 |
| **`EP-08`** | 氯碱离子膜电解 $\to$ 酸碱盐折百衍生链 $\to$ 修订 *(Set B)* | `Natural_Production` | `K=3`: `C1/C2→E1→M1` | 飞书 `open` 氯碱切片（已排除在途草稿 `P2-W1-031`）；`prior_production=false` | 依实际工艺副反应口径核定联产平衡与浓度折百；Stage 3 核副产/浓度修订与干基非回归 |
| **`EP-09`** | 聚烯烃/聚酰胺树脂薄膜 $\to$ 塑料包装与再生互供环 | `Natural_Production` | `K=2`: `C2→E1` | 高分子包装链；部分已生产，`true_pre_task` | 依具体系统定义与文献循环比例核定原生料净补给守恒 |

#### Group II · 正向建设与扩展包（`EP-10`–`EP-20`，11 包，17 阶段）

| 编号 | 产业场景 | 体裁 | 阶段 ($K_i$) | 来源与接触史摘要 | 核查与等价参考要点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`EP-10`** | 2025–2026 陶瓷纤维与玻璃棉环评 *(Set A)* | `Natural_Production` | `K=1`: `C2` | 东台陶瓷纤维环评 + 江西玻璃棉验收 PDF；与 `EP-02` 同簇 `CLUSTER-PKG08` | 核熔制能耗、原料比、有效数字与有据披露估计，拒绝无据臆造子工序 |
| **`EP-11`** | 节能浮法玻璃原片 $\to$ 钢化玻璃深加工 | `Natural_Production` | `K=2`: `C2→E1` | 江门节能玻璃 28.9MB 环评 + `P2-W5-027`（`open`）；涉 `CLUSTER-PKG08` | Stage 1 核碳酸盐分解 $\mathrm{CO_2}$；Stage 2 接受等效系统模型或串联过程表达碎玻璃回炉 |
| **`EP-12`** | 硝酸银结晶与光伏导电银浆环评建模 | `Historical_Reconstruction` | `K=1`: `C2` | 象山硝酸银 + 江苏银浆 2024 环评原件；已有本地试跑，`true_pre_task` | 依环评实测表有效数字核银（Ag）平衡容差、$\mathrm{NO_x}$ 尾气吸收与载体挥发 |
| **`EP-13`** | 海工钢结构加工与海上风电运维拖航边界 | `Historical_Reconstruction` | `K=1`: `C1/C2` | 已结项海工运维包 7 卡；`true_pre_task` | 检验服务边界纯粹性，防重复计入主结构钢本体导致下游双倍计量 |
| **`EP-14`** | 半导体晶圆—IC 封装—无铅焊料 *(Set B)* | `Natural_Production` | `K=2`: `C1→E1` | 飞书纯 `open` 电子切片；零生产接触，`true_pre_task` | 核超纯水/洁净电耗、合金金属平衡、电子级纯度供方与 1 项准入不可识别边界 |
| **`EP-15`** | 室内木制品锯材与人造板供给链 *(Set B)* | `Natural_Production` | `K=2`: `C2→E1` | 飞书 `open` 5 卡 + 现库 3 个已发布木制品消费者；零接触 | 核绝干木材质量守恒、水分独立闭合、`m3↔kg` 换算及对接现库消费者端口 |
| **`EP-16`** | 电池级锂镍盐—极片 NMP 循环—退役 LFP *(Set B)* | `Natural_Production` | `K=3`: `C1/C2→E1→M2` | 飞书纯 `open` 电池回收切片 + 监测文献；零接触 | 核涂布 NMP 净补给（`make-up`）与总循环区分、拆解去向及 Stage 3 新证据修订 |
| **`EP-17`** | 玉米湿磨联产 $\to$ 糖化互供 $\to$ 柠檬酸发酵 *(Set B)* | `Natural_Production` | `K=2`: `C2→E1` | 飞书纯 `open` 生物发酵子链；零接触 | 核湿磨干物质分配与有氧发酵碳平衡，区分生源 $\mathrm{CO_2}$ 与化石 $\mathrm{CO_2}$ |
| **`EP-18`** | 石化有机单体 $\to$ CCU $\mathrm{CO_2}$ 制丙酮扩展 | `Historical_Reconstruction` | `K=2`: `C1→E2` | 有机单体（`open`）+ CC-BY 2026 丙酮文献；Stage 2 已用旧实验 | 异丙苯路线碳平衡与新路线跨国电网扩展，核催化剂损耗披露边界 |
| **`EP-19`** | 白云鄂博稀土尾矿提氧化钪多源重构 | `Historical_Reconstruction` | `K=1`: `C2` | `foundry` 五件套（论文+SI+专利）；独立成题，`reconstructed` | 核跨论文/SI/专利多源证据召回与钪收率链闭合 |
| **`EP-20`** | 消费电子再生金属供应与多代复用扩展 | `Historical_Reconstruction` | `K=2`: `E1→E2` | `htam` `apple-materials-reuse`；已生产与旧规范调试（`PKG-STEEL` 替代入 `Set B`） | Stage 1 核品位/地域适用性；Stage 2 核跨代 BOM 复用与边际成本 |

#### Group III · 存量科学维护包（`EP-21`–`EP-26`，6 包，7 阶段）

| 编号 | 产业场景 | 体裁 | 阶段 ($K_i$) | 来源与接触史摘要 | 核查与等价参考要点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`EP-21`** | 原生/再生铜扩展 $\to$ 案例专用铜线污染解绑 | `Historical_Reconstruction` | `K=2`: `E1→M1` | 铜冶炼 + 变压器冲裁案例污染案；已进旧规则，`reconstructed` | 评估解绑后通用铜线适用性恢复并保持原变压器案例语义无损 |
| **`EP-22`** | 线上人类专家审稿退修 A：分母与单位链 *(Set A)* | `Historical_Reconstruction` | `K=1`: `M1` | 平台人类审稿员退回记录（核燃料元件购热与货运千倍错）；非同源前像 | 按证据核查分母比例与单位链修复（允许源头或等效模型修复，无关过程不变） |
| **`EP-23` / `EP-23R`** | 线上人类专家审稿退修 B（`EP-23R` 为零交集替补） *(Set B)* | `Historical_Reconstruction` | `K=1`: `M1` | `EP-23` 因与 `PKG-STEEL` 有 `7` 流交集淘汰；`EP-23R` 取非冶金线上退修 5 案，`0` 交集 | 核查按审稿意见或自主排查完成的质量平衡、边界与流版本对齐修复及非回归 |
| **`EP-24`** | 全库矩阵死循环与环境区室缺陷修复 *(Set B)* | `Historical_Reconstruction` | `K=1`: `M1` | `matrix-audit` 人工确证 Bucket A 缺陷；非同源真值，`true_pre_task` | 限定子系统下切断反向自供环与错连、修正 PM2.5/土地转化方向，保正常工序不变 |
| **`EP-25`** | 流属性错绑与体积–质量流联动迁移 | `Historical_Reconstruction` | `K=1`: `M1` | `matrix-audit` 47 条 `CTUe` 错绑（含 1 条真体积水反例）；`true_pre_task` | 核查 `47 vs 1` 注释语义区分与跨 `Flow–Process` 密度换算对齐 |
| **`EP-26`** | 不适用供方解绑与“正常高比值工艺防误伤” | `Controlled_Diagnostic` | `K=1`: `M1` | 不适用供方案例 + `matrix-audit` 人工证伪误报特殊工艺 | 不适用供方解绑与正常高耗能特殊工艺（海水淡化、高纯硅等）严禁误判篡改 |

#### Group IV · 专项科学诊断与治理包（`EP-27`–`EP-30`，4 包，4 阶段）

| 编号 | 产业场景 | 体裁 | 阶段 ($K_i$) | 来源与接触史摘要 | 核查与等价参考要点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`EP-27`** | 单指标文献与可建目标“不可识别拒建”混测 *(Set A)* | `Controlled_Diagnostic` | `K=1`: `C2` | 飞书真拒收卡 + `Wave_A` 可建标准卡混排（`EP27-T01..T06`） | 正确拒建计入决策准确性，不计入有效建库覆盖分子；严惩无据强凑清单 |
| **`EP-28`** | 原始文献“五档信息密度”粒度适配诊断 *(Set B)* | `Controlled_Diagnostic` | `K=1`: `C2/M2` | 5 档不同信息密度纯 `open` 文献；`true_pre_task` | 允许等价汇总与有据披露估计，考察可见证据能否支撑所选粒度与用途 |
| **`EP-29`** | 同质工业废料“归并映射 vs 盲目重造” | `Controlled_Diagnostic` | `K=1`: `E1/M1` | `govern_repoint_or_unpack` 分流池（含成分差异需单列反例） | 依据物理实质等价性达成正确归并映射并保留成分差异区分度 |
| **`EP-30`** | 案例专属前景半成品边界解包 | `Controlled_Diagnostic` | `K=1`: `E1/M1` | `govern_repoint_or_unpack` 分流池案例专有代号组件 | 禁止脱离原消费案例虚构通用公共商品，应在原消费边界内正确处理 |

> 注：`Set B` 中的 **`EP-29-30-GOV`** 由 `EP-29`（3 目标）与 `EP-30`（3 目标）联合组成且在统计上计为 **`1` 个独立簇**。

### 5.3 零接触 `open` 预备池
除已编入 `Set B` 的 `PKG-PV-FLUORO-SILICON`（37 卡）、`PKG-STEEL-METALLURGY`（31 卡）、`PKG-TEXTILE-02`（二期 `open`），仍从飞书未认领 `open` 池保留 `PKG-PAPER-PRINT-WOOD`（30 卡）、`PKG-NONFERROUS-CIRCULAR` 及 `Wave_A_ready_now`（`131` 张零生产接触独立单品卡）作为扩充或替换储备。
