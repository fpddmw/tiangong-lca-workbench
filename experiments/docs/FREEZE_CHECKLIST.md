# 实验准备与待办检查清单（Pre-Freeze & Calibration Checklist）

> [!IMPORTANT]
> 本清单严格区分 **已落盘的工程与去剧透准备 `[x]`** 与 **正式开启 `Set B` 主实验前尚未完成的科研核表与校准工作 `[ ]`**。

---

## 一、已完成的工程底座、去剧透与文档整理（`[x]`）

- [x] **R-01 · 确定评价协议并清理“零 `LLM-as-a-Judge` / 纯程序判卷”限制**
  - 交付：[`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)（程序客观计算 + 方法设盲双异构独立审查模型 + 人类专家校准与 `10%–15%` 盲审；采用具备明确科学含义的 `0–3` 四级质量评分与 `Unresolved / Indeterminate / N/A` 三个不直接赋分状态，拒建单列决策评价）。
- [x] **R-02 · 锁定 `16` 包 / `15` 独立簇 / `28` 阶段 / `90` 目标选型方案**
  - 交付：[`active_benchmark_roster.json`](active_benchmark_roster.json) 与 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)（含 `EP-16 C→E→M2`、`EP-08 C→E→M1`、`EP-23R`、`EP-29-30-GOV` 单簇锁）。
- [x] **R-03 · 完成跨仓五组防泄漏审计与 `EP-23 → EP-23R` 替补前像导出**
  - 交付：[`LEAKAGE_AND_RULE_AUDIT.md`](../dataset_inventory/LEAKAGE_AND_RULE_AUDIT.md)、[`EP-23R`](../set_b_specs/EP-23R/)（与全部 `335` 个 `Set A/B` 目标 UUID `0` 交集）及 [`SET_B_HYDRATION_MANIFEST.md`](../dataset_inventory/SET_B_HYDRATION_MANIFEST.md)（`48` 本地 PDF + `27` 份 OA 下载全文）。
- [x] **R-04 · 不可变 `5,881`-Process 只读母库 + APFS CoW 隔离沙盒 + 全库增量扫描**
  - 交付：`_shared_snapshots/d_full_20261130_readonly/`、[`sandbox_store/`](../sandbox_store/)（`delta_scanner.py` 支持开放新建上游 `Process` / `LifecycleModel` 提取）。
- [x] **R-05 · `LCI-Workbench` 离线适配、五分类规则清洗与公平共享配置**
  - 交付：[`RULE_AUDIT_MANIFEST.json`](../dataset_inventory/RULE_AUDIT_MANIFEST.json)、[`flow-guardrails.json`](../method_workbench/.control/flow-guardrails.json)（`0` 个案 UUID）、[`METHOD_FREEZE_MANIFEST.json`](../method_workbench/METHOD_FREEZE_MANIFEST.json)、[`paradigm_configs.py`](../method_workbench/paradigm_configs.py)（全组平等共享 `17` 领域 Skills 与 `voluntary_scientific_checker=True`）。
- [x] **R-06 · `Set A` 与 `EP-23R` 公开任务去剧透、时序开放文献挂载与 `G1–G4` 参考解耦**
  - 交付：[`pilot_datasets/`](../pilot_datasets/) 与 [`EP-23R/`](../set_b_specs/EP-23R/) 完成全量去剧透、[`_shared_snapshots/open_corpus_pool`](../_shared_snapshots/open_corpus_pool/POOL_MANIFEST.json) 时序开放文献全文池与 FTS5 索引构建、[`experiment_runner.py`](../lci_bench/experiment_runner.py) 统一运行器与 [`run_experiment.py`](../scripts/run_experiment.py) CLI。`Set A`（`4` 包 / `6` 阶段 / `19` 目标）与 `EP-23R` 已全部就绪可直接开跑。
- [x] **R-07 · 废止关键词表/UUID 白名单判卷，完成工具增强型设盲审查与程序工具回归**
  - 交付：[`programmatic_checks.py`](../lci_bench/programmatic_checks.py)、[`scientific_judge.py`](../lci_bench/scientific_judge.py)（支持 `0–3` 四级质量评分、四维评级、阶段级 `State Integrity` 与非赋分状态）、[`evaluator_core.py`](../lci_bench/evaluator_core.py) 与 `28/28` 程序工具回归测试。
- [x] **R-08 · 完成研究文档体系去包装与职责重构**
  - 交付：精简并统一 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md)、[`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)、[`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)、[`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) 及 [`../README.md`](../README.md)，对齐 7 节应用研究结构与 `RQ1–RQ5`。

---

## 二、正式开启 `Set B` 主实验盲测前，尚待完成的研究工作（`[ ]` 未完成）

- [ ] **P-01 · 补齐 `Set B` 其余 `11` 包的 `d0_rollback`、`public_goal`、未水化文献与逐目标 `G1–G4` 科学参考核表**
  - 要求：共享开放文献池 [`open_corpus_pool`](../_shared_snapshots/open_corpus_pool/POOL_MANIFEST.json) 及 `EP-23R` 已率先就位；尚待为其余 `11` 个 `Set B` 场景包完成版权/待解析文献补齐、阶段回滚与公开题干构建，以及按 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 分离 `G2` 硬事实、`G3` 领域原则与 `G4` 非排他参考实例（含 `Set B` `unidentifiable` 交叉排查确认与 `D+/D-` 配对注入规范）。
- [ ] **P-02 · 完成 `Set A` 实跑耗时校准与 `30–50` 个多方法产出的人类专家–模型审查校准**
  - 要求：测量 `Set A` 阶段耗时及独立评价成本，按 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md) 锁定算力分档；由人类专家盲标 `30–50` 个真实多系统产出及等价 UUID/单位/拆解表达对照，实测 `Human–Judge κ`、`Human–Human κ`、`Judge–Judge κ`、`FAR`、`FRR` 与表达一致性并记入 [`EVALUATOR_META_VALIDATION.md`](EVALUATOR_META_VALIDATION.md) 后再启动 `Set B`。
- [ ] **P-03 · 执行 `Set B` 主实验与 `10%–15%` 分层随机专家盲审及误差校正分析**
  - 要求：完成 `Tier 1`（及经算力触发条件核准的 `Tier 2`）全量盲测，执行覆盖 `系统 × 体裁 × 暂定裁决` 的 `10%–15%` 分层随机专家盲审，并汇报集群 Bootstrap 与测量误差校正区间。
