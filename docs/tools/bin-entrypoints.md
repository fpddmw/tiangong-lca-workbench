# bin 顶层入口清单

> [!NOTE]
> **文档状态**　活跃主线 ｜ **目标读者**　维护者与 CLI 使用者 ｜ **适用范围**　顶层公开入口及 H10 检查 ｜ **关联入口**　[维护者](../../roles/maintainer.md)、[机器清单](../../.control/bin-entrypoints.json)

| 用途 | 已登记入口 |
| --- | --- |
| 初始化与体检 | [setup_local.py](../../bin/setup_local.py) |
| 需求、模式、单卡循环与泳道 | [demand.py](../../bin/demand.py)、[work_modes.py](../../bin/work_modes.py)、[worker_loop.py](../../bin/worker_loop.py)、[lane_router.py](../../bin/lane_router.py) |
| 中央 Packages 的查看、领取与核收 | [central_packages.py](../../bin/central_packages.py)，经 `demand.py` 调用 |
| 草稿保存与完整读回 | [persist_card.py](../../bin/persist_card.py) |
| 包门禁、数据检查与 Flow 核验 | [check_package_closure.py](../../bin/check_package_closure.py)、[lca_gate.py](../../bin/lca_gate.py)、[flow_tool.py](../../bin/flow_tool.py) |
| 按角色调用工具与隔离取证 | [launch.py](../../bin/launch.py)、[env_run.py](../../bin/env_run.py) |
| 读取规则、原则和路由 | [context.py](../../bin/context.py) |
| 原件页码与表格提取 | [evidence_pages.py](../../bin/evidence_pages.py)、[evidence_table.py](../../bin/evidence_table.py) |
| 仓库与 Skills 检查 | [repository.py](../../bin/repository.py)、[check_skill_lock.py](../../bin/check_skill_lock.py) |

执行、运营和质量工具用 `PYTHONPATH=bin python3 -m <module> --help` 查看参数。模块为 `agent_execution`、`workbench_ops` 和 `workbench_quality`。

`documented_entrypoints` 对应上表，`legacy_baseline` 登记保留的顶层脚本。新增公开入口须说明用途并显式登记。`python3 bin/repository.py check --workers 4` 核查入口登记、角色页预算、导航和纯跳转存根。
