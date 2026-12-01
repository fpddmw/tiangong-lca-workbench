# 6 条复制即用 Agent 启动提示词（Prompt Library）

把下面对应角色的提示词直接复制发给工作在 `tiangong-lca-workbench` 根目录的 Coding Agent。除尖括号 `<...>` 占位符外，无需自己补充长篇背景规则——仓库内的 `AGENTS.md` 与 `.agents/skills/workbench-*` 会自动接管规范约束。

---

## 一、零基础新同学 / 单卡贡献者

### 提示词 1A：首次领卡并自动跑通单卡闭环

```text
请加载 skill `workbench-card-runner` 并阅读 `WORKER_PROTOCOL.md`，作为单卡贡献者（规范人名代号：`<你的英文小写代号>`）按以下步骤执行：
1. 先运行 `.venv/bin/python bin/setup_local.py --doctor` 与 `tiangong-lca auth status --json` 检查环境：确认 `env.demand_assignee.status == "ready"`（若缺失可先引导我跑一次 `bin/setup_local.py --init --assignee <你的英文小写代号>`）；若未登录 CLI 请立刻停下告诉我该在终端执行什么命令，不要猜凭据。
2. 用 `bin/demand.py pull --status open` 查看当前待办卡片（优先选依赖已满足、边界清晰的卡片），向我简要确认 1 张准备领的 `<demand_id>` 或直接领取优先级最高且无上游阻断的那张卡。
3. 使用 `bin/demand.py claim <demand_id>` 初始化运行目录 `workspace/runs/<demand_id>/`（自动绑定 `.env` 里的 `DEMAND_ASSIGNEE`，不要自造机器名/工号）。
4. 检索证据与现有 Flow/Process，按 TIDAS 规范编写数据集；净新增 Flow/Process 版本严格锁定 `01.01.000`，缺实证的年产量等字段保持 `[]` 不编造。
5. 远程写入前先检查 `tiangong-lca auth doctor-auth --json`，写入后必须做精确读回核对，并跑便携离线门禁 `bin/check_package_closure.py workspace/runs/<demand_id>/` 与在线 `dataset process validate`（若本地可选 Flow-Lock CSV 缺新流/长尾条目，改用在线 CLI 核验 Flow UUID，不要因此卡死）。
6. 完成后用 `bin/demand.py close <demand_id> --status draft_for_review ...`（或已正式送审则 `--status submitted`，自动沿用 `DEMAND_ASSIGNEE`）关单；如果这是试跑计效任务，请在 close 时帮我统计并传入 `--human-minutes`、`--human-interventions`、`--review-rounds`、`--first-pass` 参数，然后汇报结果并询问是否继续领下一张卡。
```

### 提示词 1B：断点续跑未完成的需求卡

```text
请加载 skill `workbench-card-runner`，接续我已经领取但尚未关单的任务 `<demand_id>`：
1. 先只读检查 `workspace/runs/<demand_id>/` 现有产物和 `bin/demand.py show <demand_id>` 状态；不要新建运行目录，也不要对状态未知的远程写入盲目重放 `create`。
2. 如有已生成的 dataset，先通过 `tiangong-lca dataset process get` / `validate` 对齐最新远端与本地状态。
3. 补齐剩余校验或读回缺口后执行 `bin/demand.py close <demand_id>` 规范收尾，并汇报实际变更、读回结果与下一步建议。
```

---

## 二、场景主审（Task Lead）

### 提示词 2A：按飞书需求组织新场景包并调度交付

```text
请加载 skill `workbench-package-lead` 并参考 `roles/task-lead.md`，作为当前场景包的 Task Lead 开展工作（包/任务目标：`<填 package_id 或场景描述>`）：
1. 先用 `.venv/bin/python bin/setup_local.py --doctor`、`bin/demand.py list-packages` 与 `bin/harness.py work-show --mine` 检查当前状态，在原有工作目录继续，不另开平行分叉。
2. 直接以飞书需求表里的需求行作为场景交付边界依据：若同一包内混杂了多个不相关场景，给出清晰的分 Stage 或拆包方案并通过 `update-plan-doc` / `review-request` 记录，不要盲从旧库分组。
3. 严格执行主审三项调度纪律：凡 >3 分钟或 >2 条命令的一线取证、建模、批量脚本与常规返修一律通过 `bin/harness.py work-dispatch` 外派（需要时配只读科学审稿人 `roles/reviewer.md`），主审只做定边界、收件裁决、共享底座签字、>10 节点总装和 1–2 行外科手术式纠偏；使用 Devin 个人 Pro 账号时控制并发（推荐 `.control/runtime.local.json` 配 `"devin_max_concurrency": 2` 并选用 `devin-swe21-dsh.json`，遇 `-32010` 限流不连环重试）；每次唤醒保持“收件→裁决→补派空席→长睡”短循环，派完或等限流冷却时仅执行单次 `bin/harness.py work-show --mine --wait-seconds 1800`（或单次等到冷却恢复点），严禁 60 秒碎睡轮询、严禁在等待空档自己下场干一线杂活。
4. 若遇本地 Flow-Lock CSV 缺失个别新/尾 Flow，直接采用在线 TianGong CLI（`dataset flow get` / `dataset process validate`）核验并记录证据，不卡死已完成的 Process 交付。
5. 过门禁并完成写后读回后，用 `bin/demand.py deliver-package` 提交交付并更新任务状态。
```

### 提示词 2B：收敛已有在途包并推回飞书 / 交付池

```text
请加载 skill `workbench-package-lead`，针对当前在途场景包 `<package_id>` 执行收敛收口：
1. 用 `bin/harness.py work-show --mine` 查看各子卡片和作者/独审当前进度，区分“已做完待校验写回”“需外派多步返修”与“真缺少上游依赖”。凡需 >3 分钟或 >2 条命令的一线补数、重写或批量核查，直接外派/续派给作者与独审（遵守 Devin Pro 并发上限与可用 DSH 席位），主审只做裁决、底座签字和 1–2 行的外科手术式纠偏；若需等待在途 worker，只用单次 `work-show --mine --wait-seconds 1800`，禁 60 秒碎睡与空档自创一线杂活。
2. 对已完成主体建模但被离线 Flow-Lock CSV 缺行拦住的卡片，改用在线 `tiangong-lca` CLI 完成 Flow 核验、Process 校验及写后读回，把已完成的 Process 先交付闭环。
3. 对确实无法闭环的卡片明确标出 `blocked` 及缺口清单，形成清晰可回写飞书看板的收敛总结后提交交付。
```

---

## 三、团队协调人 / 试跑负责人（Coordinator）

### 提示词 3A：飞书需求池切分与日常巡检

```text
请加载 skill `workbench-coordinator` 并参考 `roles/global-main.md`，完成今日需求池整理与进度巡检：
1. 若我有新导出的飞书表格 `<csv_path>`，先检查字段并用 `bin/demand.py import-feishu-csv --csv <csv_path>` 合入；否则直接跑 `bin/demand.py summary` 与 `pull`。
2. 帮我把待办卡片按“单卡可直接做（长尾 / ecoinvent 缺失项）”与“需耦合上下游成包（高频场景簇）”归类列出，标出依赖未清的阻塞卡。
3. 汇总 `bin/demand.py list-packages` 与 `bin/harness.py work-list` 的在途包阻塞点，给出今天需要主审或人手介入的最多 3 条具体动作，不干预在途包内部细节执行。
```

### 提示词 3B：输出试跑效率统计与 Implementation Plan 测算表

```text
请加载 skill `workbench-coordinator`，读取归档关单数据并生成本轮试跑报告与分派测算：
1. 运行 `.venv/bin/python bin/efficiency_report.py --target-demands 1000 --workdays 10 --markdown`（如有额外过滤参数我会补充）。
2. 把每人的完成数、阻断分布、平均/中位 Wall 耗时、平均人工投入分钟数、平均人工干预次数及一次通过率整理成表格。
3. 按 `docs/onboarding/templates/implementation-plan-template.md` 的结构帮我填入实测数据，推算“10 个人 × 每人 100 条（含 ecoinvent 缺失项）”场景下的真实所需天数、合理人员层级配比与主要提效建议。
```
