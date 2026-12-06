# bin 顶层入口清单

> [!NOTE]
> **文档状态**：活跃主线 ｜ **目标读者**：维护者与 CLI 使用者 ｜ **适用范围**：顶层公开入口登记及 H10 目录检查 ｜ **关联入口**：[维护者](../../roles/maintainer.md)、[架构方案](../workspace/architecture-iteration-design.md)、[机器清单](../../.control/bin-entrypoints.json)

公开 CLI 保持原调用路径；内部实现放在 `bin/<package>/`，单角色独立工具放在 `roles/<role>/scripts/`。本模块登记入口并冻结现有平铺脚本基线，既有编排器和宿主实现继续保留；后续重构按演进蓝图逐项核调用方。

## 已登记公开入口

| 用途 | 入口 |
| --- | --- |
| 初始化与体检 | [setup_local.py](../../bin/setup_local.py) |
| 需求认领与交回 | [demand.py](../../bin/demand.py) |
| 单卡循环与泳道规划 | [worker_loop.py](../../bin/worker_loop.py)、[lane_router.py](../../bin/lane_router.py) |
| 草稿保存与完整读回 | [persist_card.py](../../bin/persist_card.py) |
| 包门禁与 Flow 核验 | [check_package_closure.py](../../bin/check_package_closure.py)、[lca_gate.py](../../bin/lca_gate.py)、[flow_tool.py](../../bin/flow_tool.py) |
| 按角色调用工具与隔离取证 | [launch.py](../../bin/launch.py)、[env_run.py](../../bin/env_run.py) |
| 查询任务与方法入口 | [context.py](../../bin/context.py) |
| 原件页码与表格提取 | [evidence_pages.py](../../bin/evidence_pages.py)、[evidence_table.py](../../bin/evidence_table.py) |
| 仓库、Skills 与上游版本检查 | [repository.py](../../bin/repository.py)、[check_skill_lock.py](../../bin/check_skill_lock.py)、[check_upstream_updates.py](../../bin/check_upstream_updates.py) |
| 确定性效率报告 | [efficiency_report.py](../../bin/efficiency_report.py) |
| 现有整包协作与宿主运行 | [harness.py](../../bin/harness.py)、[run_worker.py](../../bin/run_worker.py)、[session_transfer.py](../../bin/session_transfer.py) |
| 双轨模式查询与分类 | [work_modes.py](../../bin/work_modes.py) |
| 现有独审意见捕获、导入与处置 | [review_capture.py](../../bin/review_capture.py)、[review_adapter.py](../../bin/review_adapter.py)、[harness_feedback.py](../../bin/harness_feedback.py) |
| 原任务知识关系查询 | [harness_knowledge.py](../../bin/harness_knowledge.py) |
| 按需接件唤醒与宿主恢复 | [lead_wakeup.py](../../bin/lead_wakeup.py)、[dsh_recovery_host.py](../../bin/dsh_recovery_host.py) |

## 登记与门禁

`.control/bin-entrypoints.json` 的 `documented_entrypoints` 对应上表；后续模块新增或计划新增的公开 CLI 薄壳，须先写清用途及实现状态并显式登记。`legacy_baseline` 是模块 B 实施时全部现有顶层 `.py`、`.mjs`、`.ps1` 文件的固定清单，不因新增内部模块自动扩充。

`python3 bin/repository.py check --workers 4` 检查根路由、角色页面预算、入口登记、纯跳转存根和角色目标。存在机器清单的仓库中，新增且未登记的顶层脚本触发 `undocumented-bin-entry`；无清单的隔离测试目录保持原检查范围。内部包文件不占公开入口名额。
