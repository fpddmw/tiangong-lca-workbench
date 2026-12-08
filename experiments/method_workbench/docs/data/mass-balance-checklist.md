# 天工数据研制五项核心原则与质量守恒核对单（Beta 沉淀版）

本文件汇集内测验证（`P2-W1-060` 硫酸、`P2-W1-039` 工业级磷酸等）实证沉淀的五条不可绕过准则，供所有开放单兵作者、自动化 Agent 与独立审阅者直接对照，并由 `.control/policy.json` (`authoring_guardrails`) 绑定。

---

## 原则一：区域代表性缺口不假闭合

- 当任务目标要求 **中国（CN）单元过程** 时，即使美国/澳大利亚/欧洲文献或外部背景库中已有同名物料数据，**也不得以海外数据假装中国基线闭合**。
- 必须优先检索中国国家/行业标准（如 GB/T、HJ、AQ）、中国环评与国内公开工艺文献，真实声明 `geography = "CN"` 与对应年度代表性。
- 如中国真实数据仅涉及部分核心原料或公用工程、个别次要参数采用行业典型范围/文献估算，必须分项披露来源与不确定性。

---

## 原则二：溶液浓度口径统一与国家年产量换算

> 适用场景：酸碱盐溶液（如 `98 wt%` 硫酸、`85 wt%` 工业级磷酸、液碱、氨水、次氯酸钠溶液）、含水合物、或 `m³ -> kg` 基准重制。

1. **禁止照搬旧 `m³` 用量**：`skeleton.json` 如带有 `unit_basis_warning`（旧骨架为 `1 m³`，锁定目标为 `1 kg`），必须按 **每 `1 kg` 目标规格商品溶液** 重新建账。
2. **先对齐溶液商品浓度口径**：
   - 将所有文献或国家年产量统一折算为同一商品质量基准（例如：`100% H₃PO₄` 折 `P₂O₅` 系数 `70.99/98.00 = 0.7244`，`85 wt%` 工业磷酸年产量 = `100% 折纯产量 / 0.85`）。
   - 上游耦合流必须核实浓度一致性（例：按 `GB/T 2091-2008` 生产 `1 kg 85 wt% H₃PO₄`，若采用 `98 wt% H₂SO₄` 酸解萃取路线，核对反应与酸耗配比是否以 `98 wt% H₂SO₄` 商品质量计）。
3. **强制填写三重质量守恒核对表**（作者自查 + 独立审阅必核）：

| 组分维度 | 核对项 | 参考公式 / 依据 | 允许残差说明 |
| --- | --- | --- | --- |
| **干基 / 无水有效物平衡** | 投入有效组分 + 反应转化净变化 = 主产品有效组分 + 副产/固废/排放损失 | 如按元素（`P` / `S` / `C` / `Cl`）或有效物（`H₃PO₄`、`H₂SO₄`）摩尔质量守恒核算收率 | 披露收率与未收率去向（磷石膏夹带、滤饼损失、酸雾排放等） |
| **水（H₂O）当量平衡** | 稀释水 + 反应生成/消耗水 + 洗水 + 湿原料带入水 = 产品含水 + 废水 + 蒸发/汽提水汽 + 固废结晶水/附着水 | 明确结晶水（如二水磷石膏 `CaSO₄·2H₂O`）与溶剂水分离，不把工艺蒸汽漏计为无源水 | 核实冷却/循环水是否仅为显热换热或计入补水/蒸发排污损耗 |
| **总湿基质量总平衡** | `Σ 物料总投入 (kg)` = `Σ 主/副产品 + 废水 + 固废 + 气态排放 (kg)` | 含水率、浓度 `wt%` 与体积-密度换算系数均写明来源（如 `20 °C` 密度） | 明确未计入边界项（如吹扫氮气、微量溶解氧等）并解释闭合差 |
4. **末端处置 / 填埋过程（`Waste flow`）方向与库体封存独立核对**：
   - `Waste flow` 处置单元过程（如卫生填埋、焚烧、工业废水处理）的定量参考流（`QRef`）采用 `exchangeDirection = "Input"`，确保与上游产废端 `Output` 废物流正确衔接。
   - 填埋或永久封存过程**不得仅用 `库体封存 = 总投入 - 总排出` 单式倒推**，必须同步独立核对 `干基留存（无机惰性组分 + 未降解有机物 + 防渗耗材） + 孔隙水留存（来水 + 降水入渗 - 渗滤液 - 厌氧水解耗水）`，确认声明的可降解有机碳（`DOC`）与未降解残渣含碳量不超过干基有机物物理上限。

---

## 原则三：多产品 / 联产边界拆分与敏感性披露

- 遇到联产或明确可利用副产物（如湿法磷酸副产磷石膏、氟硅酸，热法/烧碱联产氯碱氢气、副产蒸汽等）时：
  - 优先采用 **清晰声明的系统边界拆分** 或遵循 `typeOfDataSet = "Unit process, single operation"` 的物理分配规则（质量分配 / 热量分配 / 经济分配），**不得将副产物凭空抹零或当作纯废物混抛**。
  - 当分配方式可能显著改变主导环境影响时，必须在方法学/说明字段定量披露关键参数敏感性（例如不同分配基准或浓度假设下的区间影响）。

---

## 原则四：严格依赖顺序的远端写库与读回顺序

任何新建或修订数据包写入远端平台 `state=0` 草稿时，**必须**按以下严格依赖序逐项落库并验证：

1. **`Source` 数据集**（若新建）→ 写入 `state=0` → **完整读回**核对 `uuid@version` 与 `stateCode=0`。
2. **`Flow` 数据集**（若涉及 `TO_CREATE_IN_DW:*` 净新流或清洁 `kg` 替换流）→ 写入 `state=0` → **完整读回**核对参考流属性（如 `Mass kg`）、`casNumber`、`baseName` 与 `owner`。
3. **注册本机增量流台账**：立即执行 `bin/demand.py register-flow ...`，将验证过的 `uuid@version` 写入 `flow_registry_overlay.jsonl` 供下游使用。
4. **`Process` 数据集**（引用已读回的真实 `Source` 与 `Flow` UUID@version）→ 写入 `state=0` → **完整读回**。
5. **在线集成校验与提交预演**（依赖对象落库后必须重跑）：
   - `dataset process validate --checks schema,business,references`（验证全引用在线可解析）。
   - `review submit --dry-run`（只读预演，确认无阻塞缺件；**正式提交与 `state=100` 发布仍须明确授权**）。

---

## 原则五：TIDAS Schema、双语一致性与版本号硬门禁

提交本地闭环与远端草稿前逐项自查以下硬性格式陷阱（`bin/check_package_closure.py` 已对以下双语及版本号门禁实施离线确定性拦截）：

1. **英文绝对禁中文/全角标点 + 四段名称双语对称与防混写**：
   - 所有作者新撰写的 `@xml:lang="en"` 字段（含 `baseName`、`shortDescription`、`generalComment`、`method`、`name`）不得混入汉字或中文全角标点（如 `、` `，` `。` `（` `）`），避免 TIDAS 校验失败或语义污染；若引用的现库锁定 `ST100` `Flow` 本身在英文名称中遗留全角标点（如 `5b3acbab@01.01.000`、`e64eb06c@01.01.001`），仅该外部流对应的 `referenceToFlowDataSet.common:shortDescription` 须原样复制 `composeFlowName` 输出以通过 `flow_reference_names` 校验，其余作者撰写英文字段仍严禁出现。
   - **四段名称双语对称（防中英拼接混杂）**：`Process` / `Flow` / `LifecycleModel` 的四段名称（`baseName`、`treatmentStandardsRoutes`、`mixAndLocationTypes`、`functionalUnitFlowProperties` / `flowProperties`）中，只要任一已填写段包含 `zh`（或 `en`），**所有已填写段及 `baseName` 均必须同步提供该语言**，严禁仅在 `baseName` 填中文而把其余段留空中文导致前端拼接出中英混杂名称。
   - **禁止 `zh` 混入未翻译英文模板词与段间重复粘贴**：`@xml:lang="zh"` 字段必须含中文字符且严禁直接粘贴 `Production mix`、`Consumption mix`、`at plant`、`to consumers` 等未翻译英文模板短语；`treatmentStandardsRoutes` 与 `mixAndLocationTypes` 同一语言下严禁填成完全相同的重复文本。
2. **`exchange.generalComment` 严格 ≤ 500 字符**：每条交换 `exchanges.exchange[*].generalComment` 的中英文各自严格控制在 **500 字符以内**（TIDAS `StringMultiLang` 上限）；详尽的质量平衡推导、敏感性分析和多篇出处对照表写入过程级 `dataSetInformation.common:generalComment`（`FTMultiLang`）或独立方法/技术备注字段，或在保留关键边界、参考年度与局限前提下精炼。
3. **`common:permanentDataSetURI` 必填**：确认 `administrativeInformation.publicationAndOwnership` 下包含有效 `common:permanentDataSetURI`。
4. **Process 工作流状态显式对齐**：新建或定稿保存待送审的 `Process`（`state_code = 0`）应将 `administrativeInformation.publicationAndOwnership["common:workflowAndPublicationStatus"]` 设为 `"Final draft for external review"`，并同步在看板通过 `close --status draft_for_review` 回写（`Flow` 与 `LifecycleModel` 无此字段，仅在平台 `state_code` 与看板 `draft_for_review` 体现）。
5. **`Flow` 合成全名总长不超限**：即使 `baseName` / `treatmentStandardsRoutes` / `mixAndLocationTypes` 单段合规，拼接后仍可能超过 Process 引用描述长度上限。保存前务必使用 `composeFlowName`（见 [workflows/dataset-review/门禁与引用检查.md](../../workflows/dataset-review/门禁与引用检查.md#flow-完整名称自查)）离线校验长度与格式。
6. **统一初始版本号与版本递增规则（`01.01.000` 起步）**：所有净新建数据集（`Flow`、`Process`、`Source`、`LifecycleModel`、`Contact`）的 `common:dataSetVersion` 必须统一使用 **`01.01.000`**（对齐 Web 前端 `initVersion` 与历史公开库主力版本）；**严禁使用 `00.00.000`、`00.00.001` 或任何 `00.*` 版本号**，亦禁止新建数据集无故使用 `01.00.000`；若是在既有版本基础上做科学修订，必须声明 `common:referenceToPrecedingDataSetVersion` 且新版本号严格大于前序版本（如 `01.01.001`）。
7. **Flow 新建与更新必走 SDK + `tidas_flows.yaml` + 官方 CLI Gate（`bin/flow_tool.py`）**：
   - 任何新建或更新 `Flow` 必须经 `.venv/bin/python bin/flow_tool.py build|update|validate` 调用当前绑定 `@tiangong-lca/tidas-sdk`（`createFlow`）及官方 CLI Gate（`dataset flow validate --checks schema,business`，写后在线检查 `schema,business,references`）+ CPC 层级校验（覆盖 `Product flow` 与 `Waste flow`）+ 本仓双语与方法学门禁，严禁手工拼模板或跳过 CLI Gate 写库。
   - **字段口径**：
     - `geography.locationOfSupply`：**非必填**；未声明时应省略 `geography` 节点（不留空 `{}`），仅在显式提供时填写合法区域码；
     - `name.flowProperties`：对齐 `tidas_flows.yaml`，**仅在确有定量规格属性（如浓度、纯度、热值，例 `85 wt% H3PO4`、`9.6 MJ/kg net calorific value`）时填写**；无额外定量规格时**必须省略该字段**，严禁填成复述参考流属性/单位的冗余文本（如 `Mass basis (kg)` / `质量计量（kg）`）或空数组 `[]`；
     - `common:synonyms`：设为**推荐项（warning）**，缺失仅报告警不阻断；一旦填写须中英双语齐备并满足双语洁净要求；
     - **零污染与全引用双语**：`baseName` 禁用分号（`;`/`；`），禁止残留 `common:name`/`common:shortName`、`1900-*` 哨兵时间戳、内部追踪号/导入标记（`Draft MINT-`/`WB-*`/`MAP-*`/`tg_io_*`/`tidasimport:conversionGap`），且所有 `GlobalReferenceType.common:shortDescription`、`common:generalComment`、`classification.@name="CPC"` 及 `dataEntryBy` 录入人须完整双语对齐。
8. **Process 单元边界文本自洽、QRef 洁净与碳还原 `CO2` 守恒自查**（`bin/dataset_checks/content_hygiene.py` + `bin/check_package_closure.py`）：
   - **单元边界文本不越界**：`technologyDescriptionAndIncludedProcesses` 仅描述本单元工序的输入、工艺转化与参考产品出口（整条摇篮到大门路线及下游加工假设归 `LifecycleModel`，严禁把母链总路线前缀拼入本单元 `common:generalComment` 之前，亦不得与 `common:intendedApplications` 声明的“不包含下游/仅至中间品”边界自相矛盾）；
   - **`functionalUnitOrOther` 模板洁净与双语对称**：禁止英文 `"of of"` 重复拼写、禁止中文 `"1 单位 <最终成品名>"` 占位模板；当 `baseName` 双语填写时，`functionalUnitOrOther` 须同步给出准确的物理单位与对应参考产品中英文描述；
   - **零流水线残留与碳还原/燃烧直接 `CO2` 守恒自查**：Process/Model 正文与交换注释严禁残留 `[tg_io_kind_tag=...]`、`[tg_io_uom_tag=...]`、`No quantitative values in primary cluster`、`Balance review outcome (P1)` 等内部流水线占位标记；存在化石燃料或含碳还原剂（焦炭、煤、天然气、柴油等）非参考投入时须核对直接 `CO2` 排放或在正文中显式说明非燃烧原料留存（`check_package_closure.py` 触发 `carbon-reductant-without-direct-co2` 告警）。
