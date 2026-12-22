# 企业多产品 LCA 生产方法（`tiangong-multiproduct`）

本目录为 M1 唯一主线生产方法本体（原地演进，不另立 `M1-v2` 并行分支）。三仓分工：本仓负责数据生产与冻结交接，独立科学评价交由外部评价仓 `tiangong-lca-evaluation` 只读接收，跨轮决策复盘与基准沉淀归独立研究仓。

> **委托范围优先**：若当前工作区存在 `task.md` 与 `inputs/`，其目标、产品、边界、指标与预算严格**高于** `docs/production-defaults.md` 的可选默认值。在隔离运行区操作 `bin/project.py`、`bin/trace.py`、`bin/lca-release` 时显式设置 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`，严禁读写外部仓的 `projects/`、`runs/`、`.env` 或历史会话。

## 入口与接手

只做讨论、读代码或整理文档时无需启动生产流程。开展生产、续做或复核时按需读取：

- 主工作法与五条研究原则：[lca-production](skills/lca-production/SKILL.md)
- 默认契约、权利登记与收束判据：[默认生产契约](docs/production-defaults.md)
- 自检线索、观察工具与按需案例：[lca-production-review](skills/lca-production-review/SKILL.md) · [机器检查说明](docs/production-checks.md)
- 项目目录与原生工具接手：[生产说明](docs/production.md) · [对齐协议](docs/alignment-protocol.md) · [科学数据规则](docs/data-rules.md) · [轨迹说明](docs/trajectory.md)
- 本地正式冻结与交付包导出：[lca-production-release](skills/lca-production-release/SKILL.md)（`bin/lca-release`）

## 自治推进与硬停机边界

- 委托明确时默认**自主连续推进**完成企业级本地交付，不设强制逐步审批节点或固定决策卡；按发现自主组织任务、并行子代理、回溯与修订。
- **仅保留 3 类硬停机点**：① 远程写入授权（`bin/persist.py`）；② 共享新 Flow 创建授权；③ 法人主体或显式范围存在根本歧义。
- 检索、脚本编写调试、单位换算、校验排错与自检均在 Agent 内部闭环；若实际发生科学层面人工干预，须在既有 `record/human_log.jsonl` 如实记账（详尽分工见[默认生产契约](docs/production-defaults.md)）。
- **批前确认共享 Flow**：复用前核对用途、地域、UUID 与版本；确需新建时，仅获授权主会话按 `01.01.000` 校验、创建、精确读回 `state_code=0` 后写入项目 `frozen-flow-catalog.json`。

## 生产仓红线

1. **禁止越权评议**：生产主会话及所有子代理（含只读或换模型）无权启动或委派正式独立科学评价（**六大评价方面 × 国际/国家标准**）、LLM Judge 或 B³AE 裁决。
2. **禁止捏造与掩盖**：严禁编造数据、跨案例拼数、为满足阈值调数或展平 `stage_lci` 掩盖背景属性；访问受阻与公开未披露分开报告。
3. **本地隔离与交付终点**：项目、轨迹与 `self_eval/` 仅留本地，禁止提交 `projects/`、`workspace/`、凭据或个人配置。生产止步于通过自检、冻结 `releases/<版本>/delivery.json`（及可选 `export-pkg` 与 `.release-index/` 索引）的本地交付点。修改公共工具前读[开发边界](docs/friction-to-issue.md)，运行 `make check && make test`。勿手改 `.agents/skills` 或 `.control/reference-indexes`。
