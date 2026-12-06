# 复制即用 Agent 启动提示词库（Prompt Library）

把下面提示词直接复制发给工作在 `tiangong-lca-workbench` 根目录的任意 Coding Agent（Antigravity、Codex、Claude Code、DSH、Devin 均可）。除 `<...>` 占位符外无需补充长篇规则——[`AGENTS.md`](../../AGENTS.md) 与 `.agents/skills/workbench-*` 会自动接管 5 条红线。

---

## 零、傻瓜式一键起步（推荐不熟悉 Agent 的新同学直接用）

### 提示词 0：直接问“我们该怎么做？”（全宿主通用，自动体检 + 引导注册 + 选单卡/整包开干）

```text
我刚开始使用 tiangong-lca-workbench，还不熟悉流程，请先阅读 AGENTS.md 与 README.md，帮我一站式体检环境并用通俗中文带我开跑：
1. 先只读检查本机环境，依次运行：
   - `.venv/bin/python bin/setup_local.py --doctor`
   - `.venv/bin/python bin/launch.py --role editor cli auth status --json`
   - `.venv/bin/python bin/worker.py pools --json`
   - `.venv/bin/python bin/demand.py summary`
   - `.venv/bin/python bin/demand.py list-packages`
   （注意：在向我确认前，绝不擅自占坑领卡，也不要覆盖我已有的 `.control/*.local.json`。）
2. 如果发现缺少配置或未登录（例如缺 `.env`、`DEMAND_ASSIGNEE`、TianGong CLI 未登录、或没有 `.control/worker-pools.local.json`），先用人话一步步指导我补齐（例如帮我跑一次 `setup_local.py --init --assignee <代号>` 或告诉我该执行哪条 `auth login` 命令）。
3. 环境就绪后，用简洁中文把当前可用算力池与飞书待办汇总给我，并一次性向我确认两件事：
   - 本次走「单卡模式（选 1 张卡直接做完落草稿）」还是「场景包模式（领 1 个 `PKG-*` 包，由你作为主审并行调度多 Worker 完成）」？附上你最推荐的目标 ID；
   - 算力池是否按默认 `auto` 路由（优先使用免费赠金独审 + 订阅池，自动排除按量付费池 `modelhub_api`）？
4. 等我确认后，你就在当前同一个对话里按对应职责直接开干；途中只在确实需要我登录、做科学取舍或破例确认时停下来问我，完成后用大白话告诉我结果。
```

---

## 一、零基础新同学 / 单卡贡献者

### 提示词 1A：认领 1 张单卡并自动跑通 `state=0` 闭环

```text
请加载 skill `workbench-card-runner` 并遵守 AGENTS.md，作为单卡贡献者按以下步骤完成 1 张卡：
1. 先只读检查 `.venv/bin/python bin/setup_local.py --doctor` 与 `auth status`；未登录时停下告诉我命令。
2. 用 `.venv/bin/python bin/demand.py pull --status open` 查看待办卡片，向我确认或领取 1 张依赖就绪的卡片（`demand.py claim <demand_id>`）生成 `workspace/runs/<demand_id>/`。
3. 检索文献与现有 Flow/Process，构造规范 TIDAS JSON（净新版本锁定 `01.01.000`，支持多份 `source_<uuid>.json`，缺实证的年产量等字段留 `[]` 不编造）。
4. 运行 `.venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id>/` 通过离线物理与闭合门禁，再调独立只读审查（`.venv/bin/python bin/worker.py review --unit <demand_id> --artifacts ... --question "Ready for state=0 persistence?" --wait`）。
5. 审查 `verdict == "pass"` 后，直接调 `.venv/bin/python bin/persist_card.py card <demand_id> --summary "..."` 完成写前校验、唯一 `state=0` 落库、完整读回核验与飞书 `draft_for_review` 关单（严禁绕过 `persist_card.py` 直接 `publish` / `delete` / 正式 `submit`）。
```

### 提示词 1B：断点续跑未完成的需求卡

```text
请加载 skill `workbench-card-runner`，接续我已经领取但尚未关单的任务 `<demand_id>`：
1. 先只读检查 `workspace/runs/<demand_id>/` 现有产物、`.control/unknown-writes/` 熔断状态（若有未知写冻结请先在线 `dataset <kind> get` 核对后再解封）及 `bin/demand.py show <demand_id>`；绝不盲目重放未知写入，也不要重开新目录。
2. 补齐门禁/独立只读审查后，通过 `.venv/bin/python bin/persist_card.py card <demand_id> --summary "..."` 完成写后读回与关单，并汇报结果。
```

---

## 二、场景主审（Task Lead）

### 提示词 2A：认领场景包并多池并发调度交付

```text
请加载 skill `workbench-package-lead` 并严格遵守 roles/task-lead.md 与 AGENTS.md，作为当前场景包的 Task Lead 开展工作（目标：`<填 package_id 或场景描述>`）：
1. 先只读检查 `.venv/bin/python bin/setup_local.py --doctor`、`.venv/bin/python bin/worker.py pools --json`、`.venv/bin/python bin/demand.py list-packages` 与 `.venv/bin/python bin/worker.py status`，在原工作目录接续。
2. 运行 `.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>` 认领并自动初始化所有成员单元。
3. 严守主审两条纪律：
   - 【禁代劳、禁改代码】你负责拆包排程、共享底座流核准（`demand.py verify-flow`）、跨链配平与疑难裁决；常规单卡取证、JSON 制作与独审返修一律通过 `.venv/bin/python bin/worker.py dispatch --unit <ID> --pool auto --review-pool auto --detach` 交给 Worker，严禁修改 `bin/`/`tests/` 代码或整卡代写。
   - 【禁高频轮询】Worker 单卡闭环通常需 20–40 分钟；派完当前可并行批次且无其他立即可办决策后，直接用 `.venv/bin/python bin/worker.py wait --timeout 1800` 阻塞挂起等待完成事件，禁止每分钟刷 `status` 或 `sleep` 空转。
4. 对审查通过的成员使用 `.venv/bin/python bin/persist_card.py card <ID> --summary "..."`（或由 Author 工具内完成）落库 `state=0` 并同步飞书 `draft_for_review`，完成后向我汇报已落库 UUID 清单、阻断项与下一步建议。
```

### 提示词 2B：收敛已有在途场景包

```text
请加载 skill `workbench-package-lead` 并遵守 roles/task-lead.md，收敛在途场景包 `<PACKAGE_ID>`：
1. 先查 `.venv/bin/python bin/worker.py status --task <task_id>`（或 `--active`）与 `workspace/runs/` 各单元产出及独审意见。
2. 对尚需修改的单元续派 Author Worker，需要阻塞等待时走 `worker.py wait --timeout 1800`，避免频繁刷 `status` 消耗上下文。
3. 对已过 `PASS` 独审与离线门禁的单元直接走 `.venv/bin/python bin/persist_card.py card <ID> --summary "..."` 落库 `state=0` 与关单，阻塞项明确列出缺口清单后向我汇报。
```

---

## 三、团队协调人（Coordinator）

### 提示词 3A：飞书需求池切分、预绑定与日常巡检

```text
请加载 skill `workbench-coordinator` 并参考 roles/global-main.md，完成今日需求池整理与进度巡检：
1. 若有新导出的飞书表格 `<csv_path>`，先运行 `bin/demand.py import-feishu-csv --csv <csv_path>` 合入；否则运行 `bin/demand.py summary`、`bin/demand.py pull` 与 `bin/demand.py list-packages`。
2. 帮我区分「单卡可独立闭环」与「需按场景包强耦合调度」的需求行；需预绑新成员到已有包时使用 `.venv/bin/python bin/demand.py bind-package-demands <PKG> --demand <ID1> --demand <ID2>`。
3. 汇总 `.venv/bin/python bin/worker.py pools --json` 与 `.venv/bin/python bin/worker.py status` 的在途进度与阻塞点，给出今天需要人工或 Lead 拍板的最多 3 条关键动作。
```
