# 电力数据专题方法指南

本工作台将“公开方法指南”与“具体需求排期”解耦：具体的省级 2023 矩阵修复、模型重建或缺口核查以 **Demand 卡片**形式下发至外部看板（例如 `domain = electricity-2023`，详见 [需求看板指南](../workspace/demand-board.md)）。

## 执行红线与方法要点

- **核心约束**：严格遵守 [入库硬边界](../data/rules.md#database-admission) 与 [单 UUID 最新活跃版本主线](../data/dataset-lifecycle.md)，并核对 [参考数据包保护](../data/reference-packages.md)（保护 UUID 索引已随仓托管于 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](../../.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz)，本地源包副本可放于 `workspace/references/ef31-protection/`）。
- **单兵执行流程**：
  1. 拉取待办卡片：`python3 bin/demand.py pull --domain electricity-2023 --status open`；
  2. 认领后在 `workspace/runs/<demand_id>/` 核对目标过程/模型、平衡电量输配损耗与省级统计年鉴出处；
  3. 通过科学独审、保存读回与送审后，执行 `python3 bin/demand.py close <demand_id> --status submitted ...` 回写看板并本地归档。
