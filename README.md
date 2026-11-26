# TianGong LCA Workbench (`tiangong-lca-workbench`)

有中央委派的维护者和任务主审使用三表工作流。[中央派包与核收](docs/workspace/central-packages.md)


面向单兵研究员与自动化执行代理的 **天工生命周期评价（TIDAS）数据生产工作台**。

本仓库将**公共生产能力（Git 追踪）**与**外部需求分工 + 本机执行/归档现场（`.gitignore`）**彻底解耦：

- **开源工作台仓（本仓）**：包含入库红线与生命周期策略（`.control/policy.json`、`docs/`）、锁定版本的 28 个 `.agents/skills/`、TIDAS CLI 封装与门禁（`bin/`、`tests/`）及可插拔 Demand Board 客户端（`bin/demand.py`）。不包含任何人员通讯录、私有文献、草稿备份或本机文件路径。
- **外部需求看板（Demand Board）**：默认支持本地 `workspace/inbox/demands.json` 文件型看板，并内置**飞书多维表格 / 飞书表单**一键 CSV 导入导出与 Open API 实时认领/回写适配器（同时预留 `github` 与 `console` 接口），用于多人员或自动化 Worker 无冲突认领任务。
- **本机执行与归档区（`workspace/`，除 `README.md` 外全部忽略）**：个人领单后在本机 `workspace/runs/<demand-id>/` 完成调研、草稿修订、科学独审与送审，关闭工单后自动将产物移入本机 `workspace/archive/{completed,abandoned}/`，只把结构化结局回写外部看板。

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

# 运行仓门禁、Skill 锁与快速回归；按需跑完整回归
make check PYTHON=.venv/bin/python
make test-harness PYTHON=.venv/bin/python
```

---

## Demand 看板单兵闭环

先复制示例或放入真实需求表到 `workspace/inbox/demands.json`（也可接入飞书多维表格，详见 [docs/workspace/demand-board.md](docs/workspace/demand-board.md)）：

```sh
# 1. 按波次、产业链分组或 Flow 状态拉取待认领需求
.venv/bin/python bin/demand.py pull --wave Wave_1_Foundation --status open --limit 10
.venv/bin/python bin/demand.py pull --bundle "04-氟化工硅材与光伏电子链" --status open
.venv/bin/python bin/demand.py pull --flow-status "缺UUID（随Process新建）"

# 2. 认领一条需求（写入租约并自动初始化 workspace/runs/<id>/ 与重映射骨架 skeleton.json）
.venv/bin/python bin/demand.py claim <demand_id> --assignee <your_name> --lease-hours 24

# 3. 离线校验交付包是否满足“包内矩阵 100% 闭环”（NET_NEW_GAP == 0、零禁区/带病流）
.venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id>

# 4. 完成后回写成果并自动归档本机现场至 workspace/archive/completed/
.venv/bin/python bin/demand.py close <demand_id> --assignee <your_name> --status submitted --result-ref <uuid@version> --review-id <id> --summary "说明"

# 或：中途触发红线/放弃时回写原因码并归档至 workspace/archive/abandoned/（自动生成 WHY.md）
.venv/bin/python bin/demand.py close <demand_id> --assignee <your_name> --status abandoned --reason-code rejected:admission-boundary --summary "仅含单指标GHG结果"

# 4. 一键导出/导入飞书多维表格 CSV
.venv/bin/python bin/demand.py export-feishu-csv --output workspace/inbox/feishu-board.csv
```

---

## 核心导航

- **最高红线与原则**：[AGENTS.md](AGENTS.md) · [docs/data/principles.md](docs/data/principles.md) · [docs/data/rules.md](docs/data/rules.md#database-admission)
- **需求看板与飞书表单对接**：[docs/workspace/demand-board.md](docs/workspace/demand-board.md)
- **安装、本机配置与自检**：[installation/README.md](installation/README.md) · [.control/README.md](.control/README.md)
- **数据方法与交付流程**：[workflows/dataset-review/README.md](workflows/dataset-review/README.md) · [roles/README.md](roles/README.md)
- **本机执行与归档目录说明**：[workspace/README.md](workspace/README.md)
