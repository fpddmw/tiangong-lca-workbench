# Experiments Workspace Overview

本目录承载 ICML 论文 **Stateful LCI Database Construction and Maintenance** 的研究总纲、科学评价最高协议、数据集与去平台化实验代码，旧版 `icml2027_v3` 玩具套件及“零 `LLM-as-a-Judge` / 纯程序判卷”规则已彻底废止。

## 文档权威结构

- [`docs/ICML_RESEARCH_BASELINE.md`](docs/ICML_RESEARCH_BASELINE.md)：唯一最高研究总纲（8 页正向论文蓝图、三层科学命题、5 个双向可证伪实证问题、12 条研究执行宪章与实现者权限边界）。
- [`docs/SCIENTIFIC_EVALUATION_PROTOCOL.md`](docs/SCIENTIFIC_EVALUATION_PROTOCOL.md)：唯一权威科学评价协议（确定性客观核验程序 + 对参评方法设盲的双异构 `LLM Judge` 防锚定两阶段审查 + 四维核心 Rubric + 可复算 `Q–C–E` 指标 + 人类专家校准与 10%–15% 分层盲审）。
- [`docs/DATASET_AND_ENVIRONMENT_SPEC.md`](docs/DATASET_AND_ENVIRONMENT_SPEC.md)：真实环境底座、时序开放文献挂载、三类独立科学参考（`G1–G4`）、五维接触史台账、`EP-01`–`EP-30` 与核心 `16` 包资源规划（诚实标明 `Set A` 已核表、`Set B` 逐目标参考建档待补齐）。
- [`docs/METHOD_AND_HARNESS_DESIGN.md`](docs/METHOD_AND_HARNESS_DESIGN.md)：公平共享底座、`4` 主参评范式（含源自 `fpddmw` `2b37d62` 的离线状态门禁工作台）、五分类规则清洗与 `Tier 1–3` 实验矩阵。
- [`docs/active_benchmark_roster.json`](docs/active_benchmark_roster.json) · [`docs/FREEZE_CHECKLIST.md`](docs/FREEZE_CHECKLIST.md) · [`docs/COMPUTE_BUDGET_CALIBRATION.md`](docs/COMPUTE_BUDGET_CALIBRATION.md) · [`docs/EVALUATOR_META_VALIDATION.md`](docs/EVALUATOR_META_VALIDATION.md)。

## 目录与运行校验

- [`sandbox_store/`](sandbox_store/) — 不可变 `5,881`-Process 只读母库镜像、APFS CoW (`cp -cR`) 沙盒与开放拓扑全增量 `delta_scanner.py`。
- [`lci_bench/`](lci_bench/) — 原生 TIDAS 存储与状态门禁（`require_manifest=False`）、通用确定性核验事实包 [`programmatic_checks.py`](lci_bench/programmatic_checks.py)、方法设盲两阶段科学审稿协议 [`scientific_judge.py`](lci_bench/scientific_judge.py) 与 `Q–C–E` / 校准不确定度统计 [`evaluator_core.py`](lci_bench/evaluator_core.py)。
- [`method_workbench/`](method_workbench/) & [`shared_domain_skills/`](shared_domain_skills/) — `fpddmw` 离线状态门禁工作台、公平共享工具配置（`paradigm_configs.py`）与 `17` 共享领域科研 Skill。
- [`pilot_datasets/`](pilot_datasets/) & [`set_b_specs/`](set_b_specs/) — 已去剧透与中立化 ID (`EP27-T01..T06`) 的 `Set A` 四样板与 `Set B` `EP-23R`（明确切分自主诊断与定向修复）。

```bash
python3 -m unittest discover -s experiments/sandbox_store/tests -v
python3 -m unittest discover -s experiments/method_workbench/tests -v
python3 -m unittest discover -s experiments/lci_bench/tests -v
python3 experiments/pilot_datasets/scripts/verify_pilots_and_hygiene.py
python3 experiments/dataset_inventory/scripts/audit_hygiene.py
```
