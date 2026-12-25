---
name: lca-production-review
description: 对在制 LCA 计算结果、多产品横向对比与版本修订开展结果诊断、比较优先级分解、伴随变化核查与收束判断，并作为独立只读「干净上下文挑刺」subagent 的共用指南。结合 bin/lca-work inspect 与 bin/lca-work compare 输出使用，不替代外部独立评价。
---

# 结果诊断与「干净上下文挑刺」指南

本指南同时服务**主会话自诊**与**独立只读挑刺 subagent**。工具参数见[命令参考](references/checks-cli.md)，深度分层与收束原则见[默认生产契约](../lca-production/references/production-defaults.md)，建模取舍见 [lca-modeling-decisions](../lca-modeling-decisions/SKILL.md)。机器检查通过仅说明所列核验完成，不构成外部正式评价（六大评价方面 × 国际/国家标准）结论。

---

## 0. 干净上下文挑刺指南（独立只读 subagent 与双拐点错位分工）

长建造上下文容易带入确认偏误。两个最划算的挑刺拐点彻底错位分工（具体触发时机与次数由主会话自主决定，绝不把代表件底座问题拖到全族扩完才查）：

- **拐点一 · 扩全族前专审代表件与本地自建底座（只盯 2–4 个代表件）**：
  - **前景厚度**：是否按真实物理工序建厚（已公开厂内直接能耗、良率损耗、辅料与三废是否入模），严查 `fg_elem=0` 单层 BOM 薄装配壳；
  - **断链处置与零毒代理**：核查是否混入跨物质按 GWP 线性缩放全部基本流的毒代理，核对本地有据自建原子单元过程的物理依据与候选 Flow 独立 UUID；
  - **物理守恒与根部 `cutoff`**：核查代表件前景质量/元素/水平衡闭合、叠加层进出对称与根部 `cutoff` 占比；
  - **元数据与原生体检**：核查自建前景与补缺 TIDAS 过程是否带齐 `dataQualityIndicators`、交换不确定度、`Source`，并通过 `tiangong-lca dataset process validate`。
- **拐点二 · 全族收口前专审横比、缩放律与证伪（面向全目录与交付）**：
  - **全族横比与同族同值撞车**：排查差异化材料落入 `cutoff` 导致多款型号全轴坍缩同值、同源新旧版本混用、边界不对称与代理分裂；
  - **多维物理缩放律**：核查容量/质量、功率/面积与固定/阶跃件是否按物理机理缩放，抓出机械按单一比例复制的异常；
  - **EPD / 企业总账独立交叉证伪**：核查总账与外部 EPD 是否同源循环互证，排查与企业公开总账/产能张力过大的型号；
  - **深度分层与声明卫生**：核查完整物理 25 轴代表件与单碳/BOM 筛查长尾的边界声明是否清晰一致，`declared_claims` 零引用 `self_eval/`。
- **保持干净隔离**：不传建造过程的长聊天记录；只把待查模型/结果、建模脚本、关键原 PDF、`enterprise/questions.md` 与本指南交给只读 subagent。挑刺者不直接改主模型，意见隔离写入 `self_eval/`，由主会话决定如何修正。
- **鼓励自己写 20 行临时 Python 脚本验算**：不要依赖或等待通用“智能脚本”。针对当前企业现场直接写短脚本，重推高占比参数与原件分母、反算刚好翻转结论的临界值、把同族产品参数与缩放律拼成横表抓矛盾、排查同源默认参数是否被当成独立证据循环互证。
- **定位边界**：内部只读挑刺只在建造期提升科学认识，不代替外部评测仓 Layer 2 六大方面独立盲评。

---

## 1. 按研究主张确定调查优先级

同一套模型下，不同科学主张决定完全不同的最关键未知量。排定补证队列前先明确准备支持哪一类陈述：

| 准备支持的主张类型 | 真正决定结论的量 | 对应的诊断与调查选择 |
|---|---|---|
| **单品水平 / 热点识别** | 该产品在目标指标上的最高贡献过程及其驱动基本流 | 查看 `bin/lca-work inspect --materiality` 的 `process_summary`（直接保留 `peak_case`、`peak_axis_name`、`peak_share`、`peak_driving_flow`），避免自写汇总丢掉触发指标。 |
| **两产品绝对差额或排序方向** | 两组产品之间的**净差异项**（同数量、同版本的共同过程在绝对差额中完全抵消） | 用 `bin/lca-work compare runs` 或 `bin/lca-work compare cross` 做过程差额分解，优先核查主导绝对差额的独有材料、工艺或供应者差异，不把精力耗在相互抵消的共同项上。 |
| **相对降幅（百分比）** | 既取决于分子的差异项，也取决于**分母中的共同项** | 同时评估差异项与主要共同项对分母的影响，必要时给出共同项在不同合理取值下的降幅区间。 |

---

## 2. 驱动基本流分流诊断（少数流主导 vs 多流高度分散）

运行 `bin/lca-work inspect --materiality --evidence-meta <meta.json>` 后，根据驱动流集中度采取不同决策路径：

1. **少数基本流主导（`top3_coverage` 高）**：
   - 核对 `driving_flows[0]`（具体基本流 ID、方向与单位）是否与透传的 `note` / `coverage_scope` 实际约束的对象一致；过程级记录标为 `process_level_unscoped` 时，不把针对某一指标的核验外推到其他指标。
   - 若核心指标缺少针对该驱动流的证据，先做一次**条件分界反算与物理临界量换算**：保持其他输入不变，算出刚好翻转当前主张（如“是否主导”或“排序反转”）的参数临界值；当两方案差额很小时，进一步把该差额**换算成现场可直接核实的物理量**（如每功能单位相差多少克关键材料、多少度能耗或多少年寿命），再比较该临界量与当前证据可分辨精度：
     - 有据的合理上下界完全落在临界值同一侧 → **对该具体判断即可收束**，无需追求精确点值；
     - 临界物理量小于当前证据误差或区间跨过临界值且短期无新资料 → **分指标拆开并收窄声明用途**（直接写明翻转临界量与下一步最值得核实的实物参数，拒绝给出无依据的排序）。
2. **多流高度分散（`top3_coverage` 低、数十上百条流分摊，可加 `--top-flows 0` 查看全流）**：
   - **不要逐条死磕单个基本流**；退回上一层审查整个背景过程的技术路线、地域、年份代表性，以及**对比双侧的清单覆盖是否对称**（防止一侧补全了毒性/特征流而另一侧为空，造出虚假数量级差距），按整套背景边界解释结果。
3. **导航分组边界**：`process_summary` 与 `grouped_summary`（`navigation_only: true`）仅用于定位共同驱动源，**绝不代表组内跨指标、跨算例或跨交换自动继承证据充分性**。

---

## 3. 盲区反查（零贡献、零轴、未标注项与身份碰撞）

仅看已算出的高贡献排序会系统性漏掉四类风险，需按以下路径反向排查：

- **零贡献隐性缺项**：脱离占比排序，从真实工艺和元素守恒反问“产出 1 单位该产品，关键金属、能源、用水与特征排放从哪一层进入？改变工艺路线后新增了哪些必须解释的负担？”并读完目标流的完整定义与排除条款。
- **零值与错轴核查**：用 `bin/lca-work inspect --methods`、`--require-methods` 核对 `name_mismatches`；看 `zero_axes_summary` 区分 `no_factor`（缺少表征因子、失辨别力，非真实为零）、`no_active_inventory` 与 `cancellation`。
- **未标注高贡献项**：优先检查 `--materiality` 输出的 **`unannotated_contributors`**——高贡献前景或背景过程若未匹配到任何复核元数据，不会触发旧版 `gaps` 报警，必须人工或按证据登记补核其依据。
- **版本与身份碰撞**：核对 `bin/lca-work inspect` 的 `identity_collisions`（同 `process_id@version` 在不同算例出现不同交换签名），排查原地覆写或未升版串数。
- **破除 `1e-14` 绿灯幻觉（按拐点一/二错位反查）**：求解残差为 0 只证明线性代数没错，完全证明不了前景物理厚度、无毒代理、守恒闭合或横比自洽。**拐点一**（扩全族前）聚焦 2–4 个代表件与本地自建底座：自写短脚本核查 `fg_elem` 前景厚度（防单层 BOM 薄壳）、前景质量/元素/水平衡（区分 `kg` 与液态水 `m³` 等单位属性）、根部 `cutoff`、零跨物质 GWP 全流缩放毒代理，以及自建 TIDAS 的 DQI/不确定度/`Source` 与原生 `tiangong-lca dataset process validate --input <file>`（`bin/lca-work gate` 面向远端入库，不扫本地求解缓存目录）；**拐点二**（全族收口前）聚焦全族横比：抓同族同值撞车、多维缩放律失配、EPD/企业总账交叉证伪、深度分层透明度与声明卫生。

---

## 4. 伴随变化、跨产品一致与实质验收核查

- **伴随变化检查**：每次校准、派生情景或批量替换后运行 `bin/lca-work compare runs <旧算例> <新算例>`，同步扫一遍**全部影响轴**以及根过程身份变化（`root_alignment`）与 1∶1 传递边（`unit_pass_through_edges`），区分“目标预期变化”与“缺少定量依据的伴随跳变”；对 TIDAS 过程（含改号派生的单文件过程对）用 `bin/lca-work compare processes` 拆清 `source_only_changes`、`source_and_uncertainty_only_changes`、`uncertainty_changed_without_amount_change`、`amount_and_source_changes` 与 `in_place_same_version_edits`。
- **随机模拟结果物理反审**：在将自建蒙特卡洛概率写入交付说明前，做三项快查：① 对差值方差做**一阶贡献分解**，核查主导方差是否来自无物理解释的 1∶1 阶段过桥边或断裂配对的未变基线；② 核对比较双侧的**清单覆盖深度（尤其毒性/特征流）、过程切分粒度与不确定度赋值方式是否对称**，防止单侧补全或粒度差异制造虚假概率差；③ 核对多年份企业披露表（如能源结构、服务年限）引用的**年份列与口径标签**是否一致，不把旧年列误标成目标年。
- **跨产品一致性与共同源核查**：运行 `bin/lca-work compare cross`（可带 `--scale`、`--shared-facts` 与 `--evidence-registry`），分开观察直接参考过程与供应网络累计交换、共享过程覆盖的产品数（`product_count`）、供应者差异、未登记共享过程，以及 `coverage_gaps`（实际矩阵使用产品 vs `shared-facts.json` 登记覆盖产品的客观差集，不自动判错）；同时留意**同源异版**混用与**跨产品交叉证伪**（同一来源在不同产品中是否引出互相矛盾的物理量或边界口径）。单位或阶段不一致时不强行算比值。
- **实质验收高于形式命中**：确认真实背景或关键修订落地时，核查冻结矩阵中的非零活动量与清单列投影，不以目录文本搜索到 UUID 或单份过程非零轴数替代实算核验。
- **卫生检查与自检隔离**：导出前运行 `bin/lca-work inspect --hygiene <目标目录> --registry enterprise/evidence-registry.json`。自检 JSON（`--self-eval-out`）、排查笔记与只读自质疑草稿统一保存在 `self_eval/`（权限 `0700`），不混入 `models/`、`evidence/` 或数值声明表。
- **外部盲评整改清单分流（Round 2 / `vN → vN+1`）**：只读摄取外部 `remediation_backlog.json`（`lca-remediation-backlog/1`）时，先按 `severity` 与 `impact_share_est` 排序，再按 `root_cause`（`foreground_evidence_gap` / `foreground_modeling_error` / `background_db_gap`）与 `aspect_id`（`I_significance`–`VI_enterprise_consistency`）路由至 [默认生产契约](../lca-production/references/production-defaults.md) 第 2 节对照表与 [lca-modeling-decisions](../lca-modeling-decisions/SKILL.md) 对应岔路口；`background_db_gap` 按 `lca-modeling-decisions` 第 2 节断链四级处理梯队推进（首选本地有据物理自建原子单元过程并登记 `enterprise/db-candidates.md` → 分层替换/上游补工序拼接 → 诚实截断与单碳分层；严禁跨物质按 GWP 线性缩放全部基本流造毒代理）。
