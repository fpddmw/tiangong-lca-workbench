# 电力数据专题方法指南

本工作台将“公开方法指南”与“具体需求排期”解耦：具体的省级 2023 矩阵修复、模型重建或缺口核查以 **Demand 卡片**形式下发至外部看板（例如 `domain = electricity-2023`，详见 [需求看板指南](../workspace/demand-board.md)）。

## 执行红线与方法要点

- **核心约束**：严格遵守 [入库硬边界](../data/rules.md#database-admission) 与 [单 UUID 最新活跃版本主线](../data/dataset-lifecycle.md)，并核对 [参考数据包保护](../data/reference-packages.md)（保护 UUID 索引已随仓托管于 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](../../.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz)，本地源包副本可放于 `workspace/references/ef31-protection/`）。
- **单兵执行流程**：
  1. 拉取待办卡片：`python3 bin/demand.py pull --domain electricity-2023 --status open`；
  2. 认领后在 `workspace/runs/<demand_id>/` 核对目标过程/模型、平衡电量输配损耗与省级统计年鉴出处；
  3. 通过科学独审、保存读回与送审后，执行 `python3 bin/demand.py close <demand_id> --status submitted ...` 回写看板并本地归档。

## 2023 中国电力模型方法学架构约定

- **火电与气电分省建模**：燃煤发电（`U05–U07`）沿用中国超低排放工艺结构并按省替换煤耗，补齐循环流化床（`U08`）与电厂建设（`U04`）；燃气发电（`U12`）及建设（`U11`）按省际排放差异分省建模，汇总至全国市场过程。
- **无省际清单差异技术共享单一 `CN` 上游**：油电（`U10`）、三类水电运行（`U33–U35`）与核电（`U42`）及其上游建设仅维护单一 `CN` 过程，不凭空克隆 31 份同质副本（避免供方选择 `lineage_overlap`）；各省水电结构差异在省级水电技术组合（`U36`）按权重连接三类 `CN` 水电体现，后续取得实测省际差异数据时再单省新建覆盖。
- **陆上风电容量分级前置聚合与全国独立纵线**：在 `CN` 风电场层按容量分级建模并聚合为 `CN` 平均陆上风电场组合，31 省发电过程按各自容量因子引用该组合；全国陆上风电单拉分机型 `CN` 纵线（配全国容量因子）；沿海补充固定式海上风电及配套电气设备（`U26`），光热侧纳入塔式光热（CSP）。
- **地理与基准年优先级**：遵循“中国本土优先于年份 → 2023 同年优先 → 其次 2022 前向衔接，避免向后借用 2024–2025 文献”；工业硅与高纯硅链（`U44`/`U45`）优先采用 2022–2023 中国本土单元过程数据。
- **消费组合与输变电基础设施**：省级消费组合优先保持矩阵法口径，并补充挂接变压器（`U62`）与常规交流输电线路（`U63`）基础设施。
