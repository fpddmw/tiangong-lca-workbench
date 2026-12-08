# Experiments Workspace Overview

本目录承载 ICML 论文 **Stateful LCI Database Construction and Maintenance** 的基线规范、盘点台账与去平台化实验代码，旧版 `icml2027_v3` 玩具套件已彻底清理移除。

## 目录结构

- [`docs/`](docs/) — 研究基线、名录、冻结清单与协议文档：
  - [`ICML_RESEARCH_BASELINE.md`](docs/ICML_RESEARCH_BASELINE.md)：唯一现行有效的论文总体研究基线（`Problem-first` 定位、核心命题、Benchmark 形式化、四层规模、解耦双轴溯源、全增量与 `Indeterminate` 评价规范、三档矩阵）。
  - [`DATASET_AND_ENVIRONMENT_SPEC.md`](docs/DATASET_AND_ENVIRONMENT_SPEC.md)：候选 Dataset 架构、接触史台账、`EP-01`–`EP-30` 与零接触 `open` 预备池、不可变 CoW 隔离铁律、精确 `16` 包（`4 Set A` + `12 Set B` / `28` 阶段 / `90` 目标）与能力覆盖矩阵。
  - [`METHOD_AND_HARNESS_DESIGN.md`](docs/METHOD_AND_HARNESS_DESIGN.md)：源于 `fpddmw`（`feat/fpddmw-main-rsi-and-gates`）的离线状态门禁适配规范、五分类规则语义审计、`17+2` Skills 公平切分、$H_t$ 依从提交、三档收束矩阵与 `Tier 3` `Frozen-rule transfer`。
  - [`active_benchmark_roster.json`](docs/active_benchmark_roster.json)：全表唯一机器校验计数源（`Set A 4` 包 `6` 阶段 `19` 目标 + `Set B 12` 独立簇 `22` 阶段 `71` 目标）。
  - [`FREEZE_CHECKLIST.md`](docs/FREEZE_CHECKLIST.md)：冻结前 **`12 P0 + 5 P1 = 17`** 项门禁验收追踪清单（**已全数落地并通过实测验收**）。
  - [`EVALUATOR_META_VALIDATION.md`](docs/EVALUATOR_META_VALIDATION.md)：`28` 套真实 `Set A` 六态+新型合法解夹具定量元验证报告（`FAR=0.0`, `FRR=0.0`, `FRR_novel_valid=0.0`, `Cohen's κ=1.0`）。
  - [`COMPUTE_BUDGET_CALIBRATION.md`](docs/COMPUTE_BUDGET_CALIBRATION.md)：基于真实生产日志与本地 CoW 基准的 4D 闭合算力账本与三档裁剪触发器。
- [`dataset_inventory/`](dataset_inventory/) — 跨仓盘点、五维接触史台账、`RULE_AUDIT_MANIFEST.json`、`SKILLS_PARTITION_MANIFEST.json`、`LEAKAGE_AND_RULE_AUDIT.md`（含 `EP-23 → EP-23R` 替补验证）与 `SET_B_HYDRATION_MANIFEST.md`。
- [`sandbox_store/`](sandbox_store/) — 不可变只读母库物化（`_shared_snapshots/d_full_20261130_readonly/`）、APFS `cp -cR` CoW 隔离沙盒、$H_t$ 依从提交与全增量 `delta_scanner.py`（`7/7` 单元测试通过）。
- [`method_workbench/`](method_workbench/) & [`shared_domain_skills/`](shared_domain_skills/) — 锚定 `fpddmw`（`2b37d62`）的去平台离线状态门禁工作台（`104` 打包文件 + `17` 共享领域科研 Skill / `140` 文件 + OS Seatbelt 只读独审 + 条件化 `unclosed-new-flow` + `0` 个案 UUID 黑名单，`6/6` 单元测试通过）。
- [`pilot_datasets/`](pilot_datasets/) & [`set_b_specs/`](set_b_specs/) — `Set A` 四样板（`EP-02 / EP-10 / EP-22 / EP-27`，`19` 核心目标 / `28` 夹具）全量底座回滚配置与原表真值，以及 `Set B` `EP-23R` 脱敏退修前像包。
- [`lci_bench/`](lci_bench/) — 彻底清理旧玩具模拟器后的纯正方法无关确定性 `G1–G4` 评价器与 `Q–C–E` 计分库（`8/8` 单元测试通过）。

## 运行全部冻结检验套件

```bash
python3 -m unittest discover -s experiments/sandbox_store/tests -v
python3 -m unittest discover -s experiments/method_workbench/tests -v
python3 -m unittest discover -s experiments/lci_bench/tests -v
python3 experiments/pilot_datasets/scripts/verify_pilots_and_hygiene.py
python3 experiments/dataset_inventory/scripts/audit_hygiene.py
```
