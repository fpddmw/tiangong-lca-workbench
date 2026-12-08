# Experiments Workspace Overview

本目录承载应用机器学习研究 ***AI Agents for Life Cycle Inventory Database Construction and Maintenance*** 的研究设计、基准数据、评价协议与离线实验代码，旨在研究通用 AI 智能体及多智能体系统在持久化生命周期清单（LCI）数据库建设与维护中的表现、机制与局限。

## 文档组织结构（职责唯一、不重不漏）

1. **论文总体蓝图与研究范围**
   - [`docs/ICML_RESEARCH_BASELINE.md`](docs/ICML_RESEARCH_BASELINE.md)：研究定位、与既有 AI-for-LCA 研究的关系、三项贡献及主张边界、8 页论文 7 节结构、`RQ1–RQ5` 研究问题与工程规范边界。
2. **三大核心模块规范**
   - [`docs/METHOD_AND_HARNESS_DESIGN.md`](docs/METHOD_AND_HARNESS_DESIGN.md)：`LCI-Workbench` 多智能体系统设计（对应正文 Sec. 3）、公平共享底座与四类参评系统实验设计（对应正文 Sec. 5）以及工程实现细节（对应附录）。
   - [`docs/DATASET_AND_ENVIRONMENT_SPEC.md`](docs/DATASET_AND_ENVIRONMENT_SPEC.md)：LCI 建库与维护任务特征（Sec. 2）、真实背景数据库与开放原始文献环境、无剧透输入与 `G1–G4` 参考档案结构、[`docs/active_benchmark_roster.json`](docs/active_benchmark_roster.json) 选型与 `EP-01`–`EP-30` 候选名录（Sec. 4.1）。
   - [`docs/SCIENTIFIC_EVALUATION_PROTOCOL.md`](docs/SCIENTIFIC_EVALUATION_PROTOCOL.md)：LCI 数据质量与任务完成度评价协议（Sec. 4.2），涵盖程序客观核验、方法设盲独立模型审查、五态分类裁决、`Q–C–E` 指标公式与人类专家校准抽检。
3. **进度、算力与校准记录**
   - [`docs/FREEZE_CHECKLIST.md`](docs/FREEZE_CHECKLIST.md)：已完成工程准备 `[x]` 与正式跑批前待完成研究工作 `[ ]`。
   - [`docs/COMPUTE_BUDGET_CALIBRATION.md`](docs/COMPUTE_BUDGET_CALIBRATION.md)（及 `.json`）：历史生产耗时、本地沙盒实测耗时、生产与评价成本分账及算力分级阈值。
   - [`docs/EVALUATOR_META_VALIDATION.md`](docs/EVALUATOR_META_VALIDATION.md)（及 `.json`）：程序核验工具回归测试结果与待填的 `Set A` 专家–模型校准表。

## 代码、数据与标准检查命令

- [`sandbox_store/`](sandbox_store/)：只读全量数据库快照（`5,881` 过程）、APFS CoW (`cp -cR`) 独立沙盒与全库变更扫描 [`delta_scanner.py`](sandbox_store/delta_scanner.py)。
- [`method_workbench/`](method_workbench/) & [`shared_domain_skills/`](shared_domain_skills/)：离线 `LCI-Workbench` 系统、四类参评配置 [`paradigm_configs.py`](method_workbench/paradigm_configs.py) 与 `17` 个共享领域科研 Skills。
- [`lci_bench/`](lci_bench/)：原生 TIDAS 存储、通用科学核验助手 [`programmatic_checks.py`](lci_bench/programmatic_checks.py)、方法设盲两阶段模型审查 [`scientific_judge.py`](lci_bench/scientific_judge.py) 与 `Q–C–E` 指标计算 [`evaluator_core.py`](lci_bench/evaluator_core.py)。
- [`pilot_datasets/`](pilot_datasets/) & [`set_b_specs/`](set_b_specs/) & [`dataset_inventory/`](dataset_inventory/)：`Set A` 四个开发校准包、`Set B` `EP-23R` 替补前像与跨仓数据盘点台账。

```bash
python3 -m unittest discover -s experiments/sandbox_store/tests -v
python3 -m unittest discover -s experiments/method_workbench/tests -v
python3 -m unittest discover -s experiments/lci_bench/tests -v
python3 experiments/pilot_datasets/scripts/verify_pilots_and_hygiene.py
python3 experiments/dataset_inventory/scripts/audit_hygiene.py
```
