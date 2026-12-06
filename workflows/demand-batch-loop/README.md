# 多机泳道自动化生产手册（5 台机器并发 · 同一标准化角色）

本目录固化了面向团队 **5 名成员、5 台独立机器并行生产** 的四层确定性笼子：每人各自在自己电脑上克隆 `tiangong-lca-workbench`，使用自己的独立天工账号、Gemini 账号与飞书认领代号，并认领一条**互不交叉的专属泳道**（`lane-1` .. `lane-5`）。通过共享飞书 `Demands` 看板实时防撞与自动分流，5 台机器全速同步消耗全量需求池，同时将单人使用 AI 的不确定性压到最低，严守 `state=0`、只读独审与写后读回红线。

> **多机 vs 单机双层保护（勿混淆）**：
> - **跨 5 台机器防撞**：靠飞书看板原子认领机制（`claim` 持有人锁） + [`lanes.example.json`](lanes.example.json) 中的 5 条互斥工作包泳道实现跨机零冲突，5 台电脑彼此不需要共享本机锁。
> - **单台机器 / 单账号防过载**：[`bin/concurrency_guard.py`](../../bin/concurrency_guard.py) 与 `--parity odd|even` 仅用于限制**同一台电脑 / 同一个 Gemini 账号**开多个并发会话或窗口时的配额（单机总活跃槽位 `<= 8`、`429` 冷却、3 连败熔断），不是把 5 个人挤在同一台电脑上跑。

---

## 零、一键复制给 AI / Agent 的自动化生产启动 Prompt（给其他协作者）

新成员在自己电脑完成 `setup_local.py --init`（填好自己的 `.env`、`DEMAND_ASSIGNEE`、天工和飞书配置）后，**直接打开项目根目录下的 AI / Agent 会话（Antigravity 或 Codex），复制粘贴下面这段话，只需把 `<你的泳道>` 替换成 Coordinator 分配给你的泳道（例如 `lane-2`）即可自动开跑**：

```text
请作为当前 tiangong-lca-workbench 仓库的【多机泳道自动化生产手】，在本机上针对固定泳道 `<你的泳道>`（如 lane-2 / lane-3 / lane-4 / lane-5，严禁跨泳道领卡）启动一轮确定性自动化生产闭环。

执行要求（严格遵守，不要自创流程）：
1. 开工预检：
   - 运行 `.venv/bin/python bin/setup_local.py --doctor` 与 `.venv/bin/python bin/launch.py --role editor cli auth whoami --json`，确认本机环境、Skill 锁、天工 OAuth 登录与我的 `DEMAND_ASSIGNEE` 全部正常；
   - 运行 `.venv/bin/python bin/lane_router.py plan-batch --lane <你的泳道> --limit 6 --json` 预览本泳道当前就绪的绿灯/黄灯/红灯卡片。
2. 先试后跑（保护配额与看板）：
   - 先用 `dry_run=true`、`batch_size=2`、`max_waves=1` 试跑 1 波验证全链路无误（或者如果我明确指令直接生产，跳过干跑直接执行下一步）。
   - 如果当前是 Antigravity 会话：先调用 `define_subagent` 定义 `lca-card-author`（`EnableWriteTools=true`，严格只在分配的 `workspace/runs/<demand_id>/` 内作业、严禁远端写库、严守 3 轮检索/<=4 个文件/<=80 行精确切片读取的上下文预算），然后通过 `run_workflow` 执行脚本 `/<你的本地仓库绝对路径>/workflows/demand-batch-loop/antigravity_workflow.py`（或相对工作区路径 `workflows/demand-batch-loop/antigravity_workflow.py`），传入：
     `{"lane": "<你的泳道>", "parity": "all", "batch_size": 4, "max_waves": 0, "max_concurrency": 4, "author_type": "lca-card-author", "dry_run": false}`
   - 如果当前是终端 / Codex CLI 无头环境：运行 `.venv/bin/python bin/worker_loop.py run --lane <你的泳道> --backend codex-cli --auto-persist --max-cards 8`。
3. 严禁越权与防错边界：
   - 严禁修改任何 Git 追踪文件或全局规则；严禁手写长 Prompt 替代 `workflows/demand-batch-loop/prompts/` 锁定模板；
   - `bin/lane_router.py` 自动升级的黄灯卡（超频枢纽 / 净新建流 / 模型 / `POISONED_REPLACE`）和阻塞的红灯卡，交由协调者 / Task Lead 处理，绝不强行编造；
   - 只授权保存 `state=0` 草稿并回写飞书 `draft_for_review` / `blocked`，严禁未经具名批准提交正式审核或发布 `state=100`；
   - 每波结束后汇报本机新增的 `state=0` UUID 列表、`blocked` 清单、`persist-manifest.results.json` 摘要与剩余就绪量，由我决定是否继续下一轮。
```

> **同一台电脑若同时开 2 个窗口并发**：将第一个窗口参数设为 `"parity": "odd", "max_concurrency": 4`，第二个窗口设为 `"parity": "even", "max_concurrency": 4`，同机共享 `max_account_slots=8`（`4+4=8`）且奇偶分卡零撞单。

---

## 一、5 台机器“四独立”与零撞单泳道划分

每名协作者在**自己的工作机**开工前，必须核对以下四项彼此独立：
1. **独立工作机与本机状态**：各自克隆仓库并在 `.env` 中配置独立的 `DEMAND_ASSIGNEE=<你的英文小写代号>`（通过 `bin/setup_local.py --init --assignee <handle>` 设置）。
2. **独立 Gemini 账号 + 独立天工平台账号**：各自在本机 `.control/accounts.local.json` 与 `DATA_EDITOR_SESSION_FILE` 登录个人账号，配额与写权限彼此完全隔离。
3. **共享飞书协调底座**：5 台机器连接同一张飞书 `Demands` 表，由 `bin/demand.py claim` 保证每张卡片同时只能被一台机器持有。
4. **固定互斥泳道**（定义于 [`lanes.example.json`](lanes.example.json)，禁止跨泳道抢卡）：
   - **机器 1（`lane-1`）**：`01-公用工程与末端处置底座`
   - **机器 2（`lane-2`）**：`09-农林发酵与纸木包装链`
   - **机器 3（`lane-3`）**：`05-芳烃烯烃与高分子合成链` + `06-无机酸碱盐与精细助剂链`
   - **机器 4（`lane-4`）**：`02-钢铁合金与金属制品链` + `03-铝铜与特种有色金属链`
   - **机器 5（`lane-5`）**：`04-氟化工硅材与光伏电子链` + `07-油品溶剂涂料与胶粘剂链` + `08-建材矿产与无机非金属链`
   - **强主审专线（`lane-lead`）**：`10-电力2023专题` + `11-Wave5系统装配` + 升级上来的 `>= 20` 边超频枢纽、带病 `state=100` 替换与复杂系统模型。

**单机双窗口补充**：若单台机器想加速同一条泳道，可在同一台机器上分别用 `--parity odd` 与 `--parity even` 开两个窗口，`bin/concurrency_guard.py` 会把这台机器单账号的总活跃槽位自动锁在 **`8` 个以内**，命中 `429` 时本机协同休眠，不影响另外 4 台机器的队友。

---

## 二、上岗前 5 卡“黄金校准”（~30 分钟）

接入生产泳道前，先对 5 张标准校准卡运行离线门禁与体检，确认一致率 `100%`（`calibration_passed: true`）：

```sh
.venv/bin/python bin/worker_loop.py calibrate \
  --lane lane-1 \
  --calibration-dir <path-to-5-golden-cards>
```

---

## 三、一线生产手 1 条命令开跑（零手写 Prompt）

Author 与只读 Reviewer 提示词已版本化锁定在 [`prompts/`](prompts/) 下，**严禁手工编写或改写长 Prompt**。

### 方式 A：Antigravity `run_workflow`（推荐：单会话批内并发）
在 Antigravity 会话中直接调用 `run_workflow`，传入：
- `ScriptPath`: `/<repo>/workflows/demand-batch-loop/antigravity_workflow.py`
- `Args`: `{"lane": "lane-1", "parity": "all", "batch_size": 4, "max_waves": 0, "max_concurrency": 4}`（`max_waves: 0` 为默认值，表示持续运行直至当前泳道绿灯清空或触发 429/3 连败熔断自动停机）
- 说明：若当前对话处于 Plan/Execute 双模型执行模式，先通过 `define_subagent` 定义自定义作者角色（如 `lca-card-author`）并在 `Args` 中传入 `"author_type": "lca-card-author"`，避免子代理继承 `"self"` 的 `[plan review due]` 拦截锁；中断续跑可传 `"resume_existing": true` 复用已落盘的 `author-result.json`。

### 方式 B：无人值守外层循环 `bin/worker_loop.py`（支持 Antigravity API / Codex CLI）
```sh
# 1. Antigravity ConversationService 连续自动起会话：
.venv/bin/python bin/worker_loop.py run \
  --lane lane-1 \
  --parity odd \
  --backend antigravity-api \
  --auto-persist \
  --max-cards 24

# 2. Codex CLI 无头单卡循环：
.venv/bin/python bin/worker_loop.py run \
  --lane lane-1 \
  --parity even \
  --backend codex-cli \
  --auto-persist \
  --max-cards 24
```

---

## 四、三色红绿灯自动分流规则（生产手不拍板科学疑难）

[`bin/lane_router.py`](../../bin/lane_router.py) 在拉卡阶段自动分流：
- 🟢 **绿灯（`green_auto`）**：普通 `已有锁定UUID（可直接建）` 单元过程或废弃物过程 → 锁定模板建包 + 离线门禁 + 只读独审 + [`bin/persist_card.py`](../../bin/persist_card.py) 串行写 `state=0` 与关单。
- 🟡 **黄灯（`yellow_lead`）**：`>= 20` 边超频枢纽、电力专题、`Wave5` 装配模型、净新建 Flow，或 R2 复审仍未过 → 自动写入 `workspace/runs/_loop-state/lead-escalation-queue.jsonl` 移交 Task Lead，**普通成员严禁硬凑数**。
- 🔴 **红灯（`red_console`）**：命中 `需Console先升版本`、`avoid_flows` 遮蔽流、`HELD_M3`、禁用废物流或非 `CN` 边界 → 不启动 LLM，自动生成合规 `console_action_needed.json` 并按 `blocked` 挂起。

---

## 五、每日收工巡检与跨仓 Console 预检

1. 每日下班前 Coordinator 运行效率统计（自动包含 `wall_minutes` 与 `first_pass_rate`）：
   ```sh
   PYTHONPATH=bin .venv/bin/python -m workbench_quality weekly-report --help
   ```
2. 扫描待交接 Console 预检包（输出 Phase 1 只读预检清单；写入 `state=100` 仍严格保留人工 `PENDING -> APPROVE` 闸门）：
   ```sh
   .venv/bin/python bin/worker_loop.py scan-handoffs
   ```
