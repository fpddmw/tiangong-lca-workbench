# 实验准备与 Set B 冻结检查清单（Pre-Freeze & Calibration Checklist）

> [!IMPORTANT]
> **版本状态说明（P2-01）**：早期草稿曾计划 16 包 / 15 簇，后续已依据实际物料与语料核实结果收口，并由 [`ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md`](ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md) 接管为唯一阻塞性 Set B 开跑门禁（**`P0-01`–`P0-10`**，`verify_set_b_freeze_gate.py`）。下方 `R-01`–`R-08` 保留作为早期工程演进记录；当前真正冻结规模以自动核表生成脚本 [`sync_frozen_roster.py`](../scripts/sync_frozen_roster.py) 锁定的 `Set B` **`9` 个物化 Episode / `16` 阶段**（含 `6` 严格清洁核心组 + `3` 补充组，已排除 `3` 个未就绪候选）为准。

---

## 一、已完成的工程底座、去剧透与文档整理（`[x]`）

- [x] **R-01 · 确定评价协议并清理“零 `LLM-as-a-Judge` / 纯程序判卷”限制**
  - 交付：[`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)（程序客观计算 + 方法设盲双异构独立审查模型 + 人类专家校准与 `10%–15%` 盲审；采用具备明确科学含义的 `0–3` 四级质量评分与 `Unresolved / Indeterminate / N/A` 三个不直接赋分状态，拒建单列决策评价）。
- [x] **R-02 · 早期方案演化至自动化冻结核表（已由 `sync_frozen_roster.py` 接管）**
  - 交付：[`active_benchmark_roster.json`](active_benchmark_roster.json) 与 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)；当前由 [`sync_frozen_roster.py`](../scripts/sync_frozen_roster.py) 自动锁定真实物化的 `Set A`（`4` Episode / `6` Stage / `19` Target）与 `Set B`（**`9` Episode / `16` Stage / `55` Target**，排除 `EP-14`、`EP-17`、`PKG-STEEL-METALLURGY`）。
- [x] **R-03 · 完成跨仓五组防泄漏审计与 `EP-23 → EP-23R` 替补前像导出**
  - 交付：[`LEAKAGE_AND_RULE_AUDIT.md`](../datasets/inventory/LEAKAGE_AND_RULE_AUDIT.md)、[`EP-23R`](../datasets/set_b/EP-23R/)（与全部活性 `Set A/B` 目标 UUID `0` 交集）及 [`SET_B_HYDRATION_MANIFEST.md`](../datasets/inventory/SET_B_HYDRATION_MANIFEST.md)。
- [x] **R-04 · 不可变 `5,881`-Process 只读母库 + APFS CoW 隔离沙盒 + 全库增量扫描**
  - 交付：`datasets/_shared_snapshots/d_full_20261130_readonly/`、[`sandbox_store/`](../sandbox_store/)（OS Seatbelt 对 Agent 封禁 `delta_scanner.py`）。
- [x] **R-05 · 完成重型工作台架构拆除与统一 TianGong Skills + CLI 能力底座切换**
  - 交付：已彻底移除重型 Workbench 编排；统一由 [`flow-guardrails.json`](../domain/guardrails/flow-guardrails.json) / [`policy.json`](../domain/guardrails/policy.json)（`0` 个案 UUID，仅保留通用科学红线）、`16` 个上游适配 Skills + `3` 个工作流 Skills（[`UPSTREAM_PROVENANCE.json`](../domain/skills/UPSTREAM_PROVENANCE.json)）与 [`paradigm_configs.py`](../lci_bench/paradigm_configs.py)（`5+1` 核心能力阶梯）驱动原生 `Codex (gpt-6.3-astra)` / `DSH` / `Gemini CLI`。
- [x] **R-06 · `Set A` 与 `Set B`（9 Episode）公开任务去剧透、时序开放文献挂载与 `G1–G4` 参考解耦**
  - 交付：[`datasets/set_a/`](../datasets/set_a/)、`[`datasets/set_b/`](../datasets/set_b/)、[`open_corpus_pool`](../datasets/_shared_snapshots/open_corpus_pool/POOL_MANIFEST.json)（`775` 篇开放文献全文池与 FTS5 索引）、[`experiment_runner.py`](../lci_bench/experiment_runner.py) 与 [`run_experiment.py`](../scripts/run_experiment.py)。
- [x] **R-07 · 废止关键词表/UUID 白名单判卷，完成工具增强型设盲审查与三层 LCIA 非回归**
  - 交付：[`programmatic_checks.py`](../lci_bench/programmatic_checks.py)、[`lcia_regression.py`](../lci_bench/lcia_regression.py)、[`scientific_judge.py`](../lci_bench/scientific_judge.py)、[`evaluator_core.py`](../lci_bench/evaluator_core.py)。
- [x] **R-08 · 完成研究文档体系与 `P0-01`–`P0-09` 自动化冻结门禁对齐**
  - 交付：统一 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md)、[`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md)、[`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md)、[`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md)、[`ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md`](ICML_AC_AUDIT_AND_REMEDIATION_PLAN.md) 与 [`verify_set_b_freeze_gate.py`](../scripts/verify_set_b_freeze_gate.py)。

---

## 二、正式开启 `Set B` 主实验盲测前，唯一剩余的人工校准与正式运行步骤

- [x] **`Set B`（9 Episode / 16 Stage / 55 Target）真实物化、回滚、`G1–G4` 核表与 `P0-01`–`P0-09` 门禁通过（含全格式分页 `split_pages` 与 `Arm C`/`D+/D-` 因果底座）**
  - 已由 `.venv/bin/python scripts/verify_set_b_freeze_gate.py` 与 `scripts/prepare_causal_arms.py validate-specs` 逐项验证通过（`DOC-0463` 等全部页码锚点可访问），已将 3 个未就绪候选（`EP-14`、`EP-17`、`PKG-STEEL-METALLURGY`）明确剔除出冻结清单。
- [ ] **`P0-10` · 完成 Set A 20 阶段实跑试跑（`4` 核心配置 × `5` 阶段）及双层人类专家盲标**
  - 第一层：运行 `.venv/bin/python scripts/run_judge_calibration.py run-judges ...` 对严格去标签的 [`judge_calibration_blind_packet_set_a.json`](../datasets/inventory/judge_calibration_blind_packet_set_a.json) / [`judge_calibration_sheet_set_a.md`](../datasets/inventory/judge_calibration_sheet_set_a.md)（32 样本压力测试集）跑双 Judge 并由双专家独立盲标；
  - 第二层：执行 Set A 20 阶段实跑试跑后运行 `scripts/run_judge_calibration.py build-real-packet` 抽取 `30–50` 份真实智能体增量样本完成双专家盲标，再执行 `scripts/verify_set_b_freeze_gate.py --expert-1 ... --expert-2 ... --judge-outputs ... --require-human-calibration` 并记入 [`EVALUATOR_META_VALIDATION.md`](EVALUATOR_META_VALIDATION.md)。
- [ ] **执行冻结后 `Set B`（9 Episode / 16 Stage）主实验、`Arm A/B/C` 对照与 `10%–15%` 分层专家盲审**
  - 依据 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md) 执行 `5+1` 能力控制对比、跨阶段复用与配对错误注入实验及误差校正分析。
