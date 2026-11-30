# 零基础新同学 10 分钟上手指南（单卡模式）

> **目标**：不用先背全套仓库文档，用「1 条环境体检命令 + 1 段复制提示词」即可开始领卡、生产 Process/Flow 数据并完成闭环交付。  
> **适用对象**：首次参与天工 LCA 数据生产的学生、实习生，以及负责独立单元过程或 ecoinvent 缺失项补录的贡献者。

---

## 第 1 步：拿到“开工两件套”

在开始前，向指导人（Coordinator）确认你已收到：
1. **本仓库目录**（已同步最新 `main` 分支）
2. **私有配置包**：内含项目 `.env`（飞书 / 模型 / CLI 环境变量）以及需要登录的天工平台账号说明。

将 `.env` 放入仓库根目录后，执行一次性本地初始化（写入你本人的规范小写人名 `DEMAND_ASSIGNEE`）与体检（参考 [`installation/README.md`](../../installation/README.md)）：

```sh
.venv/bin/python bin/setup_local.py --init --assignee <你的英文小写代号>
.venv/bin/python bin/setup_local.py --doctor
tiangong-lca auth status --json
```

- 确认 `--doctor` 输出中 `"ok": true` 且 `env.demand_assignee.status == "ready"`；之后所有 `demand.py claim` / `close` 会自动绑定这个唯一人名标识，无需每次手动指定 `--assignee`。
- 如果 `tiangong-lca auth status --json` 显示未登录，请**自己在终端执行一次 `tiangong-lca auth login`** 完成授权；不要把密码、验证码或 token 发到聊天窗口。

---

## 第 2 步：在仓库根目录打开你的 Coding Agent

支持任何能读取 `.agents/skills/` 的本地 Coding Agent（如 Antigravity、Codex CLI、Claude Code 等）：
1. 把工作目录切到 `tiangong-lca-workbench` 根目录。
2. 打开 [`prompts.md`](prompts.md) 中的 **提示词 1A（单卡自动开跑）**，把 `<你的学号或英文代号>` 替换成你自己的标识，直接发给 Agent。

Agent 会自动加载 [`workbench-card-runner`](../../.agents/skills/workbench-card-runner/SKILL.md) Skill，并按 [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md) 带动你走完单卡全流程：

```text
pull 查看待办卡 -> check-deps 查依赖 -> claim 领卡建目录
-> 查文献与现有 Flow/Process -> 构造 JSON（新数据集版本锁定 01.01.000）
-> 在线 CLI 校验 & 写后读回 -> demand.py close 关单并记录耗时
```

---

## 第 3 步：你只需盯住 4 个关键确认点

虽然 Agent 会执行命令，但作为数据负责人，你在每张卡结束前只需快速核对这 4 件事：

1. **单位与边界没跑偏**：功能单位、参考流、地域（Geography）和时间口径与飞书需求行描述一致；找不到可靠依据的年产量等字段保持空数组 `[]`，不编造数字。
2. **新增版本锁定 `01.01.000`**：所有净新增 Flow 与 Process 初始版本必须为 `01.01.000`。
3. **写盘后有读回确认**：凡远程 `create` / `save`，Agent 都必须给出写后读回结果与在线校验输出（`dataset process validate`），不能只靠“本地保存了 JSON”就宣称完成。
4. **关单顺手记下试跑指标**：如果是试跑阶段（用于测单人效率），让 Agent 在 `bin/demand.py close` 时附上 `--human-minutes`、`--human-interventions`、`--first-pass` 等参数，方便后续汇总效率报告。

---

## 第 4 步：遇到这 4 种常见问题怎么办？

| 情况 | 怎么处理 |
| :--- | :--- |
| **1. 本机 `--catalog` / Flow-Lock CSV 缺行或离线表没覆盖新流** | **不要卡死等全量 CSV 更新。** 默认直接跑开箱即用的 `.venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id>/`（已内置受控护栏与 EF 3.1 索引），同时让 Agent 用在线 CLI（`tiangong-lca dataset flow get` 与 `dataset process validate`）核实目标 Flow UUID 与写后读回并在关单摘要写明即可。 |
| **2. 卡片中途被中断、换了终端或重开窗口** | 不要新建目录也不要重复发 `create`。直接发 [`prompts.md`](prompts.md) 里的 **提示词 1B（断点续跑）**，带上原 `<demand_id>` 让 Agent 读回 `workspace/runs/<demand_id>/` 后继续。 |
| **3. 上游依赖的 Flow/Process 还没建好** | 先用 `bin/demand.py check-deps <demand_id>` 确认缺口；若缺口太大且不在本卡范围内，用 `bin/demand.py close <demand_id> --status blocked --reason-code missing_upstream --blocker-category upstream_dependency --summary "..."`（自动绑定 `.env` 里的 `DEMAND_ASSIGNEE`）标阻断后领下一张卡。 |
| **4. CLI 登录过期或权限报错（401/403）** | 在终端执行 `tiangong-lca auth login` 重新登录，然后运行 `tiangong-lca auth doctor-auth --json` 验证，再让 Agent 继续。 |
