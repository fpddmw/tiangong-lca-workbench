# 团队协调人与试跑推进指南（Coordinator Guide）

本手册面向负责整体需求池切分、试跑效率测算以及向导师/管理层提交分派方案（Implementation Plan）的协调人（对应 [`roles/global-main.md`](../../roles/global-main.md) 与 [`workbench-coordinator`](../../.agents/skills/workbench-coordinator/SKILL.md) Skill）。

---

## 1. 两项核心交付物如何落地

1. **低门槛上手包（本目录 + Skills）**：
   - 新同学只需看 [`student-quickstart.md`](student-quickstart.md) + 复制 [`prompts.md`](prompts.md) 里的启动提示词，即可在 10 分钟内开跑单卡流程。
   - 不必再每次口头重复解释仓库结构、`01.01.000` 版本规范、读回检查或闭环命令。
2. **算清账的人员与任务分派计划（Implementation Plan）**：
   - 使用 [`templates/implementation-plan-template.md`](templates/implementation-plan-template.md)，先基于 1 周试跑（如欧阳、小薛）跑出真实单人单日吞吐，再倒推「10 个人 × 每人 100 条」长尾需求与 ecoinvent 缺失项的合理排期、培训方式与验收节奏。

---

## 2. 需求池划分与双轨分流

```sh
.venv/bin/python bin/demand.py summary
.venv/bin/python bin/demand.py pull
```

- **单卡池（交给新同学 / 单兵跑 `workbench-card-runner`）**：
  - 边界独立、只涉及单单元过程（Unit Process）的数据卡
  - 对照 ecoinvent 找出的独立缺失项
  - 约 1,000+ 长尾需求中可解耦的单卡条目
- **整包池（交给场景主审跑 `workbench-package-lead`）**：
  - 强耦合上下游工艺链（需要先对齐中间产品 Flow 再闭合）
  - 高频核心缺口中涉及多工序嵌套的场景簇

需要把飞书多维表格 CSV 同步进看板或导出回传时使用：

```sh
.venv/bin/python bin/demand.py import-feishu-csv --csv <feishu_export.csv>
.venv/bin/python bin/demand.py export-feishu-csv --output <workbench_export.csv>
```

---

## 3. 用真实遥测跑出效率账本

在试跑期，鼓励执行者在 `bin/demand.py close` 时记录可选耗时与质量参数（`--human-minutes`、`--human-interventions`、`--review-rounds`、`--first-pass`、`--blocker-category`）。一周结束后，把运行、审计、人工后台批次和规则提案汇成输入，用 `workbench_quality weekly-report` 输出实际计数。

```sh
PYTHONPATH=bin .venv/bin/python -m workbench_quality weekly-report --help
```

从关单遥测另核各人的实际投入、一次通过率和阻断原因，按实测日均吞吐计算人员与排期。

把输出直接填入 [`templates/implementation-plan-template.md`](templates/implementation-plan-template.md)，即可用于评审汇报。
