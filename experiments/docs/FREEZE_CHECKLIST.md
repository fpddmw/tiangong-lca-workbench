# 研究冻结验收清单（工程门禁与待完成科学校准真实追踪表）

> [!IMPORTANT]
> 本清单严格区分 **已落盘的工程与去剧透底座** 与 **尚未完成、禁止提前宣称就绪的实证校准/全量参考构建工作**。全部前置真实门禁清零前，禁止宣称 `Set B` 盲测评分就绪。

---

## 一、已完成的核心基础设施、防泄漏与去“做题化”重构（`[x]`）

- [x] **R-01 · 废止“零 `LLM-as-a-Judge` / 纯程序判卷”并确立唯一科学评价最高协议**
  - 交付：[`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) + 重构后 8 页正向蓝图 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md)。
- [x] **R-02 · 锁定 `16` 包 / `15` 独立簇 / `28` 阶段 / `90` 目标资源规划与 `Set B` 内生 `C→E→M` 布局**
  - 交付：[`active_benchmark_roster.json`](active_benchmark_roster.json) 与 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)（`EP-16 C→E→M2`、`EP-08 C→E→M1`、`EP-23R`、`EP-29-30-GOV` 单簇锁）。
- [x] **R-03 · 完成跨仓五组交叉泄漏审计与 `EP-23 → EP-23R` 替补前像导出**
  - 交付：[`LEAKAGE_AND_RULE_AUDIT.md`](../dataset_inventory/LEAKAGE_AND_RULE_AUDIT.md)、[`EP-23R`](../set_b_specs/EP-23R/)（`0` 目标流交集于全部 `335` 个目标 UUID）及 [`SET_B_HYDRATION_MANIFEST.md`](../dataset_inventory/SET_B_HYDRATION_MANIFEST.md)（`48` 本地 PDF + `27` OA 下载全文 + 持证期刊 Crossref 配方）。
- [x] **R-04 · 不可变 `5,881`-Process 只读母库 + APFS CoW 隔离沙盒 + 开放拓扑 $\Delta D_t$ 扫描**
  - 交付：`_shared_snapshots/d_full_20261130_readonly/`、[`sandbox_store/`](../sandbox_store/)（`delta_scanner.py` 支持开放新建 `Process`/`LifecycleModel` 送交 Judge 四分类）。
- [x] **R-05 · `fpddmw` 离线状态门禁工作台打包、规则清洗、`17+2` Skills 切分与公平消融修复**
  - 交付：[`RULE_AUDIT_MANIFEST.json`](../dataset_inventory/RULE_AUDIT_MANIFEST.json)、[`flow-guardrails.json`](../method_workbench/.control/flow-guardrails.json)（`0` 个案 UUID）、[`METHOD_FREEZE_MANIFEST.json`](../method_workbench/METHOD_FREEZE_MANIFEST.json)、[`paradigm_configs.py`](../method_workbench/paradigm_configs.py)（全组公平共享 `voluntary_scientific_checker=True`）及角色文档清退飞书生产文案。
- [x] **R-06 · `Set A` 与 `EP-23R` 公开任务去剧透、时序开放文献挂载与 `Independent Scientific Reference` 解耦**
  - 交付：[`pilot_datasets/`](../pilot_datasets/) 清理 `EP27-B/U` $\to$ `EP27-T01..T06` 中立乱序 ID；删去 `EP-02` Stage 2 强制复用与 `EP-02/10/22/23R/27` 题干根因剧透；切分 `autonomous_diagnosis` vs `targeted_repair_with_review`；废止 2–10 篇小圈喂卷、改用时序过滤开放池；将 `EP-10` `DOC-1309` 代理值等专家选择移出 `verified_facts`。
- [x] **R-07 · 废止程序关键词主裁判与强制自定义 `manifest`，构建工具增强型双 `LLM Judge` 框架**
  - 交付：删除 `g1_g4_evaluator.py` 硬编码 22 UUID 表与 63 条 `_G2_CONCEPT_RULES` 字典及单题数值补丁；原生 TIDAS 优先（`require_manifest=False`）；实现 [`programmatic_checks.py`](../lci_bench/programmatic_checks.py) 客观工具集与 [`scientific_judge.py`](../lci_bench/scientific_judge.py) 方法设盲、防锚定两阶段双 Judge 协议。

---

## 二、正式开展 `Set B` 主实验盲测评分前，尚待完成的实质科研门禁（`[ ]` 未完成）

- [ ] **P-01 · 补齐持证/待解析 `Set B` 文献并在真实跑批前完成 `Set B` `71` 目标逐目标 `Independent Scientific Reference`（`G1–G4`）回源核表与盲诊/定向切分**
  - 要求：严格按 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 分离 `verified_facts`、`domain_principles_and_risks` 与 `non_exclusive_reference_instance`；确认所有不可识别目标经过时序可见文献全池排查。
- [ ] **P-02 · 完成 `Set A` 实跑延时的绿色/琥珀/红色算力分档与 `30–50` 个真实多范式产出的人类专家–`LLM Judge` 校准（含表达不变性检验）**
  - 要求：测量 `Set A` 中位阶段耗时及独立 `Evaluation Cost`；由人类专家盲标 `30–50` 个真实/受控多方法产出及等价 UUID/单位/拆解表达对照，核定 `Human–Judge κ`、`Human–Human κ`、`Judge–Judge κ`、`FAR`、`FRR` 与代表性不变性，记录于 [`EVALUATOR_META_VALIDATION.md`](EVALUATOR_META_VALIDATION.md) 后方解锁 `Set B`。
- [ ] **P-03 · 执行 `Set B` 主实验与 `10%–15%` 分层随机专家盲审及误差校正推断**
  - 要求：双异构模型家族 Judge 全量 blind 审阅 + 约 `15%` 实质分歧复核；覆盖 `method × task_genre × verdict` 的分层随机专家盲审，并按校准误差带报告最终稳健结论。
