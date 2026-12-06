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
| [上游工具边界、归属判定与维护回验](engineering-dependencies.md) | 活跃主线（SSOT） | **本仓优先、通用才上提**归属判定三问、上游依赖矩阵、安装版本核对与英文 Issue 提报规则 |
| [候选初始化](candidate-initialization.md) | 活跃主线 | 新建或修订本地 TIDAS 候选数据集时的 UUID / 版本身份与离线合同校验 |
| [送审预检能力现状](review-preflight.md) | 活跃主线 | 平台送审预检（`review submit/resubmit --dry-run`）、审核意见读取（`review opinions`）与原请求恢复边界 |

## 按需可选工具

| 文档 | 状态 | 核心用途与适用范围 |
| :--- | :--- | :--- |
| [Utilities 结果诊断与修复验证](utilities.md) | 按需可选（默认未安装） | `lcia-auditor` 特定计算问题诊断（不作为常规数据生产前置步骤） |

## v1 多角色 Harness 兼容参考

以下入口用于本机执行、单卡与整包换手，以及重查原尝试。

| 文档 | 状态 | 核心用途与适用范围 |
| :--- | :--- | :--- |
| [原生运行与原尝试恢复](production-host.md) | 活跃主线 | 执行池、运行证据与原尝试恢复 |
| [Devin 本地会话](devin-host.md) | 按需可选 | 已有原生会话的接续 |
| [负责人交接](persistent-handoff.md) | 活跃主线 | 原写者、回执与具名接续边界 |

## 相关目录入口

- [安装与环境配置说明](../../installation/README.md)：Python / Node 运行时初始化、`.control/*.local.json` 配置与脱敏自检（`bin/setup_local.py --doctor`）。
- [科学方法入口](../../workflows/dataset-review/README.md)：送审前科学检查与门禁工具映射。
- [演进蓝图与修改守则](../workspace/evolution-roadmap.md)：四项永不推翻的硬契约、阶段跃迁门槛与代码/架构修改边界。

长期工具说明统一维护在本目录；本机 CLI 状态落在 `.harness-local/`（已 `.gitignore`），单卡业务运行现场、参考资料与归档材料统一放在 `workspace/`（见 [材料存放说明](../workspace/materials.md)）。
