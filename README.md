# TianGong LCA Workbench (`tiangong-lca-workbench`)

面向单兵研究员与自动化执行代理的 **天工生命周期评价（TIDAS）开放数据生产工作台**。

> **单兵与开放 Agent 统一入口**：[`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md)（8 步闭环、DAG 依赖门禁、增量流回流与质量守恒核对）。针对中央预指派大型整包协同，可走正交并存的三表工作流（[中央派包与核收](docs/workspace/central-packages.md)）；历史多岗位调度文档（`roles/`、`bin/harness.py`）仅保留作本仓维护兼容性，不再作为开放生产主路径。

本仓库将**公共生产能力（Git 追踪）**与**外部需求分工 + 本机执行/归档现场（`.gitignore`）**彻底解耦：

- **开源工作台仓（本仓）**：包含入库红线与五项内测守则（`.control/policy.json`、`docs/`）、开放作业协议（`WORKER_PROTOCOL.md`）、锁定版本的 `.agents/skills/`、TIDAS CLI 封装与门禁（`bin/`、`tests/`）、GitHub 协同模板（`.github/ISSUE_TEMPLATE/`）及可插拔 Demand Board 客户端（`bin/demand.py`）。不包含任何人员通讯录、私有文献、草稿备份或本机文件路径。
- **外部需求看板（Demand Board）**：默认支持本地 `workspace/inbox/demands.json` 文件型看板，并内置**飞书多维表格 / 飞书表单**一键 CSV 导入导出与 `lark-cli` 精确过滤 / 读回 CAS 防撞适配器（同时预留 `github` 与平台 API 适配器接口），支持多人及多 Agent 无冲突并发认领。
- **本机执行与归档区（`workspace/`，除 `README.md` 外全部忽略）**：个人领单后在本机 `workspace/runs/<demand-id>/` 完成隔离取证（`bin/env_run.py research --cwd ...`）、草稿修订、科学独审与有序保存读回，新建净新流后通过 `bin/demand.py register-flow` 回流至本机增量台账解锁下游卡片，关闭工单后按终态/待审态自动将产物移入本机 `workspace/archive/{draft-saved,completed,abandoned}/`。

---

## 快速开始（单兵 / 新机器）

```sh
git clone https://github.com/changmillet/tiangong-lca-workbench.git
cd tiangong-lca-workbench

python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt

# 生成本机 .env、.control/accounts.local.json、.control/runtime.local.json（已 .gitignore）
.venv/bin/python bin/setup_local.py --init
.venv/bin/python bin/setup_local.py --doctor

# 运行仓门禁、Skill 锁与快速回归；检查远端工具更新；按需跑完整回归
make check PYTHON=.venv/bin/python
make check-updates PYTHON=.venv/bin/python
make test-harness PYTHON=.venv/bin/python
```

---

## Demand 看板单兵闭环

完整 8 步标准作业协议见 [`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md)（看板接入与飞书多维表格详见 [docs/workspace/demand-board.md](docs/workspace/demand-board.md)）：

```sh
# 1. 只拉取上游净新流依赖已满足的待认领需求（支持 --wave / --bundle / --flow-status）
.venv/bin/python bin/demand.py pull --status open --ready-only --wave Wave_1_Foundation --limit 10
.venv/bin/python bin/demand.py check-deps <demand_id>

# 2. 认领一条需求（DAG 依赖前置校验 + 飞书读回 CAS 防撞锁，初始化 workspace/runs/<id>/ 与 skeleton.json）
.venv/bin/python bin/demand.py claim <demand_id> --assignee <your_name> --lease-hours 24

# 3. 隔离取证与离线矩阵闭环检查（NET_NEW_GAP == 0、零 HELD_M3/泛化废物汇/污染供方）
.venv/bin/python bin/env_run.py research --cwd workspace/runs/<demand_id> <research_cmd>
.venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id>

# 4. 新建并读回净新 Flow（TO_CREATE_IN_DW:*）后，登记增量回流台账以解锁下游卡片
.venv/bin/python bin/demand.py register-flow --canonical-id <cid> --flow-key <uuid@01.01.000> --unit kg --demand-id <demand_id> --status state0_saved

# 5. 如存在待维护者批量迁改的现库旧流边，渲染标准 GitHub 协同 Issue 内容
.venv/bin/python bin/demand.py export-console-issue <demand_id>

# 6. 完成后回写成果并自动归档本机现场至 workspace/archive/{draft-saved,completed,abandoned}/
.venv/bin/python bin/demand.py close <demand_id> --assignee <your_name> --status draft_for_review --reason-code draft_saved:ready-for-submit --result-ref <uuid@version> --summary "已过门禁独审并保存state=0待送审"
.venv/bin/python bin/demand.py close <demand_id> --assignee <your_name> --status submitted --result-ref <uuid@version> --review-id <id> --summary "说明"
.venv/bin/python bin/demand.py close <demand_id> --assignee <your_name> --status abandoned --reason-code rejected:admission-boundary --summary "仅含单指标GHG结果"

# 7. 一键导出/导入飞书多维表格 CSV
.venv/bin/python bin/demand.py export-feishu-csv --output workspace/inbox/feishu-board.csv
```

---

## 核心导航

- **开放单兵与 Agent 唯一执行协议**：[`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md)
- **最高红线、原则与质量守恒核对**：[AGENTS.md](AGENTS.md) · [docs/data/principles.md](docs/data/principles.md) · [docs/data/rules.md](docs/data/rules.md#database-admission) · [docs/data/mass-balance-checklist.md](docs/data/mass-balance-checklist.md)
- **需求看板、DAG 门禁与飞书对接**：[docs/workspace/demand-board.md](docs/workspace/demand-board.md) · [`schemas/console-action.schema.json`](schemas/console-action.schema.json)
- **中央派包与三表协同（正交路径）**：[docs/workspace/central-packages.md](docs/workspace/central-packages.md) · [docs/workspace/2026-11-25-workbench-migration.md](docs/workspace/2026-11-25-workbench-migration.md)
- **安装、本机配置与自检**：[installation/README.md](installation/README.md) · [.control/README.md](.control/README.md)
- **科学独审与校验/写回手册**：[workflows/dataset-review/README.md](workflows/dataset-review/README.md) · [workspace/README.md](workspace/README.md)
- **历史多角色维护兼容（仅本仓维护）**：[roles/README.md](roles/README.md)
