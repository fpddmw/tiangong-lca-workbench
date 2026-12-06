# 工具使用与能力入口

> [!NOTE]
> **目录导航与文档约定**
>
> - **适用范围**：本目录集中维护 `tiangong-lca-workbench` 所调用的数据 CLI、候选与送审工具、上游边界规则及历史调度宿主说明。
> - **状态标注约定**：每篇工具文档文首均附 `> [!NOTE]` 说明，明确标出文档状态（`活跃主线` / `按需可选` / `v1 多角色兼容`）、目标读者、适用范围与关联入口，便于贡献者与 Agent 快速定位。

---

## 活跃主线工具文档

| 文档 | 状态 | 核心用途与适用范围 |
| :--- | :--- | :--- |
| [当前本地工具接口](data-cli.md) | 活跃主线 | CLI / Skills / 取证研究的公共调用入口（`bin/launch.py`、`bin/env_run.py`）与输出/读回边界 |
| [bin 顶层入口登记](bin-entrypoints.md) | 活跃主线 | 公开 CLI、现有脚本基线与 H10 目录门禁 |
| [上游工具边界、归属判定与维护回验](engineering-dependencies.md) | 活跃主线（SSOT） | **本仓优先、通用才上提**归属判定三问、上游依赖矩阵、每日版本检查（`make check-updates`）与英文 Issue 提报规则 |
| [候选初始化](candidate-initialization.md) | 活跃主线 | 新建或修订本地 TIDAS 候选数据集时的 UUID / 版本身份与离线合同校验 |
| [送审预检能力现状](review-preflight.md) | 活跃主线 | 平台送审预检（`review submit/resubmit --dry-run`）、审核意见读取（`review opinions`）与原请求恢复边界 |

## 按需可选工具

| 文档 | 状态 | 核心用途与适用范围 |
| :--- | :--- | :--- |
| [Utilities 结果诊断与修复验证](utilities.md) | 按需可选（默认未安装） | `lcia-auditor` 特定计算问题诊断（不作为常规数据生产前置步骤） |

## v1 多角色 Harness 兼容参考

以下文档仅用于历史多角色调度器（`bin/harness.py` / `bin/run_worker.py`）的兼容运维，**不再作为开放单兵流水线的前置入口**；开放单兵与无人值守主线请从 [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md) 起步：

| 文档 | 状态 | 核心用途与适用范围 |
| :--- | :--- | :--- |
| [原生运行与原尝试恢复](production-host.md) | v1 兼容参考 | 仅在通过 `bin/harness.py` / `bin/run_worker.py` 托管 DSH / Codex / Devin 会话时查阅 |
| [Devin / SWE-2 本地 worker](devin-host.md) | v1 兼容参考（专项宿主） | 仅在 `bin/harness.py work-dispatch` 显式选用 Devin / SWE-2 本地 ACP 时查阅 |
| [负责人交接](persistent-handoff.md) | v1 兼容参考 | 仅用于历史多角色账本 `work-transfer` 交接；开放单兵退单请使用 `bin/demand.py release` |

## 相关目录入口

- [安装与环境配置说明](../../installation/README.md)：Python / Node 运行时初始化、`.control/*.local.json` 配置与脱敏自检（`bin/setup_local.py --doctor`）。
- [科学方法入口](../../workflows/dataset-review/README.md)：送审前科学检查与门禁工具映射。
- [演进蓝图与修改守则](../workspace/evolution-roadmap.md)：四项永不推翻的硬契约、阶段跃迁门槛与代码/架构修改边界。

长期工具说明统一维护在本目录；本机版本检查与运行状态输出落在 `.harness-local/`（已 `.gitignore`），单卡业务运行现场、参考资料与归档材料统一放在 `workspace/`（见 [材料存放说明](../workspace/materials.md)）。
