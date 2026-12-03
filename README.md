# TianGong LCA Workbench (`tiangong-lca-workbench`)

面向研究员、任务主审与自动化执行代理（Agent）的 **天工生命周期评价（TIDAS）开放数据生产与多机协作工作台**。

本工作台**双轨并存、推荐并鼓励“整包自领”**：
- **推荐主方式｜整包自领协同（Package Mode）**：中央维护者在飞书看板发布按消费场景组织的完整工作包，各工作机由**任务主审**自领整包，并在本机统筹调研、多 Agent 并行制作、独立科学复核、阶段/整包交付与跨机核收（入口：[`docs/workspace/central-packages.md`](docs/workspace/central-packages.md)）。
- **轻量补充｜单卡单兵闭环（Single-Card Mode）**：面向只想认领 1–3 张具体过程/流卡片、不启用本机多 Agent 编排的个人研究员或单会话 Agent，按 8 步标准闭环独立完成并回写看板（入口：[`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md)）。

> **新手与试跑快速通道**：
> - **10 分钟开跑单卡模式（推荐零基础新同学）**：直接阅读 [`docs/onboarding/student-quickstart.md`](docs/onboarding/student-quickstart.md) 并复制 [`docs/onboarding/prompts.md`](docs/onboarding/prompts.md) 的对应提示词发给你的 Coding Agent（会自动激活 [`.agents/skills/workbench-card-runner/SKILL.md`](.agents/skills/workbench-card-runner/SKILL.md)）。
> - **整包主审与协调试跑**：分别见 [`docs/onboarding/lead-playbook.md`](docs/onboarding/lead-playbook.md)（[`workbench-package-lead`](.agents/skills/workbench-package-lead/SKILL.md)）、[`docs/onboarding/coordinator-guide.md`](docs/onboarding/coordinator-guide.md)（[`workbench-coordinator`](.agents/skills/workbench-coordinator/SKILL.md)）及 [第四节启动提示词](#四不同角色的一键启动入口与提示词)。

---

## 一、仓库形态与三层解耦架构

### 1. 平台与工作台的职责边界

| 层级 / 仓库 | 定位 | 负责边界 |
| --- | --- | --- |
| `tiangong-lca`（平台与后台治理） | 公共基础设施与数据平台 | 在线数据库、审核状态机（`state=0/20/100`）、全库批量边迁改与受控发布通道、未来开放任务 API |
| **`tiangong-lca-workbench`（本仓）** | **开放数据生产与多机协作工作台** | 标准化数据作业协议、外部看板客户端、整包/单卡协同与单写者护栏、离线闭环与双语门禁、取证隔离沙箱与多宿主执行适配器 |

### 2. 本仓的三层彻底解耦

本仓库把**共享生产能力（Git 追踪）**、**线上多机协调层（外部看板）**与**本机执行现场（`.gitignore` 隔离）**完全拆开，避免多人多机互相覆盖或泄露凭据与私有文献：

| 层级 | 核心内容 | 存储与同步方式 |
| --- | --- | --- |
| **共享生产能力层** | 入库红线与原则（`.control/policy.json`、`docs/data/`）、上手包与启动提示词（`docs/onboarding/`）、作业协议（`docs/workspace/central-packages.md`、`WORKER_PROTOCOL.md`）、避坑与知识沉淀（`docs/workspace/pitfalls.md`、`docs/workspace/knowledge.md`）、锁定上游 Skills + 本仓自研 `workbench-*` Skills（`.agents/skills/`、`skills-lock.json`）、门禁/看板/宿主工具（`bin/`、`schemas/`、`tests/`）、多宿主路线模板（`.control/profiles/`） | 开源 Git 仓库；不含任何人员账号、私有文献、草稿备份或本机路径 |
| **外部协调看板层** | 飞书多维表格（`Packages` / `Demands` / `Reviews` 三表，支持 `lark-cli` 钥匙串或 Open API）+ 飞书 Docs（委派书、活计划与不可变快照）+ GitHub Issues（`needs-console` / `needs-principle` / `pitfall-or-gate-fix`）；本地离线测试支持 `file` 适配器，预留 `github` 与平台 API 适配器 | 多机在线共享；承担需求分发、并发防撞领包/领卡、共享 UUID 写责仲裁、跨机审批与核收 |
| **本机隔离执行层** | `workspace/`（`runs/`、`sources/`、`references/`、`archive/`、`central-packages/`）、`.env`、`.control/*.local.json`、`.control/harness.sqlite`、`.control/*-capacity.json` | 严格 `.gitignore`，仅留本机；凭据、原生会话、队列与执行回执永不入库 |

---

## 二、两种协作模式怎么选

| 维度 | 整包自领模式（Package Mode · **推荐**） | 单卡单兵模式（Single-Card Mode · **轻量补充**） |
| --- | --- | --- |
| **适用场景** | 承担一个产业链模块或消费场景（多张关联 Process / Flow / Model），需要系统边界统筹、多作者并行施工与阶段核收 | 认领 1–3 张独立的过程或流补洞卡片、一次性文献取证、或外部协作者轻量上手 |
| **看板入口** | 飞书三表：`Packages` + `Demands` + `Reviews` | 飞书单表 `Demands`（或本地 `workspace/inbox/demands.json`） |
| **核心命令** | `bin/demand.py list-packages` / `claim-package` / `expand-package` / `deliver-package` + `bin/harness.py` | `bin/demand.py pull --ready-only` / `claim` / `register-flow` / `close` |
| **并发防撞机制** | 飞书系统自动编号（`领取序号`）append-only 日志定序（兼容删行空洞与 `claim_settle_seconds` 稳定期）+ 写入边界实时 `write_block_detail` 围栏 | DAG 上游依赖前置门禁 + 24h 租约 + 写后读回校验 + 自动拦截整包已管辖卡片 |
| **本机组织方式** | **主审**在本机 `.control/harness.sqlite` 统筹，通过 DSH / Codex / Devin 并行派发**作者**与独立只读**独审** | 单兵研究员或单个 Agent 会话在 `workspace/runs/<demand_id>/` 按 8 步闭环推进 |
| **主文档入口** | [`docs/workspace/central-packages.md`](docs/workspace/central-packages.md) | [`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md) |

> **重要隔离边界**：已被中央 `publish-package` 纳入整包、或所在 `工作包分组` 已授予某个整包拓展权的卡片，归对应整包主审统筹；单卡入口会自动拦截整包管辖卡片，不应再用单卡模式重复领取。

---

## 三、线上多机协作设计与端到端流程

### 1. 线上多机整包协作全景（推荐主路径）

```text
[机器 A：总主 / 中央维护者]            [线上共享层：飞书三表 + 飞书 Docs + 天工平台]            [机器 B：任务主审 + 本机多 Agent]
           │                                                │                                                │
           ├─ 1. 写委派书(Docs)并核对本地快照                 │                                                │
           ├─ 2. publish-package --dry-run (检冲突与DAG)     │                                                │
           ├─ 3. publish-package --apply ──────────────────►│ Packages 置 open + Demands 锁定中央调度列       │
           │                                                │                                                │
           │                                                │◄── 4. list-packages / claim-package <PKG> ─────┤
           │                                                │    (自动编号日志定序唯一持有人 + 验 brief 哈希   │
           │                                                │     + 初始化本机 harness.sqlite 主审任务)       │
           │                                                │                                                │
           │                                                │◄── 5. expand-package / update-plan-doc ────────┤
           │                                                │    (接入成员卡；挂活计划链接与不可变快照哈希)    │
           │                                                │                                                ├─ 6. 本机 harness 派发多作者 & 只读独审
           │                                                │                                                │    (DSH/Devin 独立席位池 + 断流自愈)
           │                                                │                                                ├─ 7. 受管 CLI 写草稿前自动过写围栏
           │                                                │                                                │    (核飞书包归属 + 共享 UUID 唯一写责
           │                                                │                                                │     + state=0 保存与完整读回)
           │                                                │◄── 8. review-request (改承诺/跨包协调时) ───────┤
           ├─ 9. 下载快照核哈希 & review-decide ───────────►│ Reviews 写入具名批复与 approved_change          │
           │                                                │◄── 10. sync --package & work-revise ───────────┤
           │                                                │                                                │
           │                                                │◄── 11. deliver-package [--stage] ──────────────┤
           │                                                │     (写交付回执 + 自动生成 Reviews 核收行)       │
           ├─ 12. 另一台机器打开精确版本/回执独立验用与复算   │                                                │
           ├─ 13. review-decide accepted / returned ───────►│ Reviews 落盘最终核收结论                        │
           │                                                │◄── 14. sync --package (归档或按退回意见返修) ───┤
```

**关键协同保障**：
- **零自建后端的多机并发防撞**：整包自领在 `Packages` 表通过飞书系统“自动编号”（`领取序号`）追加独立领取回执行，以序号最早者为唯一持有人；同机换会话用 `handoff-local-package`，跨机移交须先停工并核清在途运行后执行 `prepare-handoff`（本机立即写围栏不可回滚，中央凭交接回执发布下一版次）。
- **单写者与写前围栏**：每个精确对象（UUID）同时仅允许一位写者；受管 CLI 写操作前由 `write_authority` 实时校验本机停止状态、飞书包归属与共享 UUID 写责。
- **活计划与不可变快照分离**：主审日常在飞书 Docs 维护活计划文档，但凡涉及阶段交付、交接或跨机改范围审批，必须导出独立只读快照并锚定 `SHA-256`，防止评审过程中文档漂移。

### 2. 单卡单兵 8 步闭环（轻量补充路径）

```text
setup_local --doctor -> pull --ready-only -> claim (DAG门禁 + 隔离现场) -> env_run research (隔离取证)
  -> check_package_closure + 双语/版本号/CLI静态校验 -> 独立只读科学独审
  -> Source -> Flow -> 读回 -> register-flow -> Process -> 读回 -> 在线校验 -> submit --dry-run
  -> export-console-issue (如需维护者批迁旧边) -> close (回写看板并归档至 workspace/archive/*)
```

### 3. 所有协作者必须遵守的五条底线

1. **入库硬边界（最高优先级）**：仅接纳具备可核对物料与能源实物清单的单元过程数据（中国地域须有真实依据，禁止海外数据假闭合 `CN`）。缺乏透明实物清单、仅报单指标（如仅 GHG）汇总结果的文献，以及 ELCD/欧洲商业受限聚合库，一律仅放 `workspace/references/` 作本地对照，**严禁入库**（详见 [`docs/data/rules.md#database-admission`](docs/data/rules.md#database-admission)）。
2. **EF 3.1 只读保护**：受保护 UUID 族仅允许只读引用，严禁新建版本或修改（详见 [`docs/data/reference-packages.md`](docs/data/reference-packages.md)）。
3. **质量守恒、初始版本与双语规范**：严格执行溶液浓度折算与干基/水/总重三重守恒，严禁照搬旧 `m³` 骨架数值到 `kg` 目标流，严禁引用 `HELD_M3` 或泛化废物汇；净新建数据集统一使用初始版本 **`01.01.000`**（禁止 `00.*`），并保持四段名称中英对称与无混杂模板词（详见 [`docs/data/mass-balance-checklist.md`](docs/data/mass-balance-checklist.md)）。
4. **单 UUID 最新活跃版本主线**：按 UUID 只跟进唯一最新活跃主线，严禁把未经科学复核与门禁的 `state=0` 草稿盲推为 `state=100` 覆盖公开旧版（详见 [`docs/data/dataset-lifecycle.md`](docs/data/dataset-lifecycle.md)）。
5. **权限、写后读回与运行沉淀**：默认仅授权保存本人活动草稿（`state=0`）并做完整读回；**未经明确具名授权，严禁执行非 `--dry-run` 的 `review submit` 或 `publish`（`state=100`）**。操作结果未知时沿原尝试查证，绝不盲目重放（[`docs/data/authority.md`](docs/data/authority.md)）。开工前速查 [`docs/workspace/pitfalls.md`](docs/workspace/pitfalls.md)，有专项约束或运行摩擦按 [`docs/workspace/knowledge.md`](docs/workspace/knowledge.md) 落盘 `TASK_CHARTER.md` / `FRICTION_LOG.md`。

---

## 四、不同角色的一键启动入口与提示词

如果你刚开始接触本仓库，**先克隆仓库并在项目根目录打开你的 Agent（Codex / Claude Code / Devin / Antigravity 等）**，然后根据你的身份直接复制下方对应提示词发送即可。

### 0. 新手 5 分钟本机初始化（命令版 / Agent 引导版）

**命令版**（完整工具链安装见 [`installation/README.md`](installation/README.md)）：

```sh
git clone https://github.com/changmillet/tiangong-lca-workbench.git
cd tiangong-lca-workbench

python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt

# 1. 生成本机私有配置（.env、.control/accounts.local.json、.control/runtime.local.json，已全部 .gitignore）
.venv/bin/python bin/setup_local.py --init

# 2. 按 installation/README.md 安装锁定 Node/CLI 工具链，并填入本机账号与飞书看板 ID 后运行自检
.venv/bin/python bin/setup_local.py --doctor

# 3. 运行仓门禁、Skill 锁校验与快速回归；检查上游工具更新
make check PYTHON=.venv/bin/python
make check-updates PYTHON=.venv/bin/python
```

**不太懂命令行？直接把下面这段发给 Agent（初始化向导）**：

```text
我刚克隆了 tiangong-lca-workbench，对仓库结构和命令还不熟。请你先阅读 README.md、installation/README.md、.control/README.md 和 docs/workspace/pitfalls.md，然后一步步带我完成本机初始化：
1. 检查我的 Python 3.12 虚拟环境、.env、.control/accounts.local.json 和 .control/runtime.local.json 是否已生成；
2. 逐项告诉我需要手动填写哪些本机字段（天工账号/project_ref、飞书 Base/Table ID 或 lark-cli 登录、稳定的 workbench_host_id，以及如果我要跑整包多 Agent 需要选哪条 .control/profiles/ 路线）；
3. 运行 .venv/bin/python bin/setup_local.py --doctor、make check 和 make check-updates，把未就绪的项用通俗中文列成清单并指导我逐个补齐。
注意：不要把任何密钥或本机私有文件提交到 Git，也不要执行任何远端数据写入。
```

---

### 角色 1：任务主审 — 整包自领与多 Agent 统筹交付（**推荐主方式**）

- **适用人群**：承接一个完整工作包（多张关联 Process / Flow / Model），负责全范围拆解、派工、采用、阶段/整包交付的负责人。
- **必读入口**：[`AGENTS.md`](AGENTS.md) · [`docs/workspace/central-packages.md`](docs/workspace/central-packages.md) · [`roles/task-lead.md`](roles/task-lead.md) · [`workflows/business-flow/README.md`](workflows/business-flow/README.md)

**一键启动提示词（首次领包 / 接续整包）**：

```text
请以【任务主审（Task Lead）】身份在当前 tiangong-lca-workbench 仓库工作。
请先阅读 AGENTS.md、docs/workspace/central-packages.md、roles/task-lead.md、workflows/business-flow/README.md 和 docs/workspace/pitfalls.md，并完成以下启动核查：
1. 运行 .venv/bin/python bin/setup_local.py --doctor 与 .venv/bin/python bin/demand.py package-identity，确认本机宿主配置、容量与机器标识就绪；
2. 运行 .venv/bin/python bin/demand.py list-packages 列出当前飞书看板开放或由我持有的整包（如果我已指定包号，请直接定位到 <PKG-XX>）；
3. 领包前先向我汇报候选包的用途、范围项、验收标准与委派书链接，经我确认后再执行 claim-package <PKG-XX>（若需校验原件哈希请提示我准备 --brief 快照）；
4. 领包并初始化本机任务后，用 bin/demand.py expand-package、bin/harness.py work-show 与 bin/context.py --package <PKG-XX> 盘点全范围，制定一份清晰的本波次派工计划（拆分可并行作者单元、明确终点与接口），等待我确认或按已授权范围推进；
5. 以场景总负责的高维视角推进整包：花必要时间完成**场景切片与边界、上下游依赖排期、高信息量委派合同、关键回件针对性抽查与跨链对账（含共享底座签字与系统总装）、以及采用/返修/暂缓/送审/收束决定**；把有界单元取证、建模与常规返修交给作者、只读核验交给独审，避免视野降维整卡代劳，也避免不顾依赖机械填满席位。个人 Devin Pro 宿主配置按 docs/tools/devin-host.md 协调（如 .control/runtime.local.json 限流及搭配 DSH 独审）；当现有可推进事项已处置（或用 work-wait 登记暂缓）、确实只剩在途 worker 或具名依赖时，改用单次 bin/harness.py work-show --mine --wait-seconds 1800 长等待，避免短睡轮询。
约束：严格遵守入库硬边界、EF 3.1 只读保护、初始版本 01.01.000 与单写者原则；未经我明确具名授权，不执行正式 review submit 或 state=100 发布；跨包范围变更走 review-request，阶段或整包交回前同步飞书活计划与不可变快照。
```

---

### 角色 2：单兵研究员 / 单会话 Agent — 单卡 8 步闭环（**轻量补充**）

- **适用人群**：只想领 1–3 张具体过程/流卡片、独立完成取证建模与草稿保存的个人贡献者或单会话 Agent。
- **必读入口**：[`AGENTS.md`](AGENTS.md) · [`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md) · [`docs/workspace/demand-board.md`](docs/workspace/demand-board.md) · [`docs/data/mass-balance-checklist.md`](docs/data/mass-balance-checklist.md)

**一键启动提示词（单卡领单开工）**：

```text
请以【单卡数据作者】身份严格按照 WORKER_PROTOCOL.md 的 8 步闭环在当前仓库工作（无需启动多角色 harness 调度）。
请先阅读 AGENTS.md、WORKER_PROTOCOL.md、docs/data/rules.md（入库硬边界）、docs/data/mass-balance-checklist.md 和 docs/workspace/pitfalls.md，然后按以下顺序推进：
1. 运行 .venv/bin/python bin/setup_local.py --doctor 确认环境就绪；
2. 运行 .venv/bin/python bin/demand.py pull --status open --ready-only --limit 10（如我指定了波次/卡片请按 <Wave/DEMAND_ID> 筛选），列出当前上游依赖已就绪的可动工卡片；
3. 经我确认目标卡片后，执行 claim 初始化隔离目录 workspace/runs/<demand_id>/ 与 skeleton.json；若本次包含专项偏好或边界约束，先按 docs/workspace/templates/task-charter.md 在该运行目录落盘 TASK_CHARTER.md；
4. 全程在该隔离目录内通过 bin/env_run.py research 取证并建模，原始文献存入 workspace/sources/<demand_id>/；
5. 写库前必须通过 bin/check_package_closure.py（含双语对称、01.01.000 初始版本号与名称长度门禁）及 CLI 静态校验，并安排独立只读上下文完成科学独审（workflows/dataset-review/科学独审.md）；
6. 严格按 Source -> Flow -> 读回 -> (净新流执行 register-flow) -> Process -> 读回 -> 在线校验 -> submit --dry-run 顺序保存为 state=0 草稿；
7. 如替换了旧 HELD_M3 流或影响现库旧边，生成 console_action_needed.json 并运行 export-console-issue；最后用 bin/demand.py close 回写状态（draft_for_review / blocked / abandoned）并归档。
红线：严禁未经授权执行正式 review submit 或 state=100 发布；遇到仅 GHG 单指标文献或 ELCD 受限来源，立即退回 workspace/references/ 并按 abandoned 结单。
```

---

### 角色 2B：多机泳道自动化生产手 — 固定泳道连续闭环（5 机并行推荐）

- **适用场景**：5 名团队成员各自在 **5 台独立机器** 上并行清库存——每人克隆一份本仓、配置个人 `.env` 与天工/Gemini 账号，分别认领一条互斥工作包泳道（`lane-1` .. `lane-5`，通过共享飞书 `Demands` 表原子 `claim` 零撞单）。工作流自动完成：三色预检分流 → 锁定 Author 模板建包（上下文预算硬限）→ 离线门禁 → 只读 `research` 科学独审 → [`bin/persist_card.py`](bin/persist_card.py) 串行写 `state=0` 与关单。
- **完整操作手册**：[`workflows/demand-batch-loop/README.md`](workflows/demand-batch-loop/README.md) · [`workflows/demand-batch-loop/lanes.example.json`](workflows/demand-batch-loop/lanes.example.json)

**一键启动自动化生产提示词（协作者完成本机 `--init` 后直接复制给 AI / Agent，替换 `<你的泳道>` 即可）**：

```text
请作为当前 tiangong-lca-workbench 仓库的【多机泳道自动化生产手】，在本机上针对固定泳道 `<你的泳道>`（如 lane-2 / lane-3 / lane-4 / lane-5，严禁跨泳道抢卡）启动自动化生产闭环。

1. 开工预检：运行 `.venv/bin/python bin/setup_local.py --doctor` 与 `.venv/bin/python bin/launch.py --role editor cli auth whoami --json`，确认本机环境、Skill 锁与天工登录正常；运行 `.venv/bin/python bin/lane_router.py plan-batch --lane <你的泳道> --limit 6 --json` 展示当前就绪批次。
2. 执行闭环（默认先 `dry_run=true, batch_size=2` 验证 1 波；如我明确授权直接写库，设为 `dry_run=false`）：
   - 在 Antigravity 中：先通过 `define_subagent` 定义 `lca-card-author`（`EnableWriteTools=true`，严格只在 `workspace/runs/<demand_id>/` 内作业、严禁远端写库、严格遵守 3 轮检索/<=4 文件/<=80 行切片读取上下文预算），再调用 `run_workflow` 运行 `workflows/demand-batch-loop/antigravity_workflow.py`，参数：`{"lane": "<你的泳道>", "parity": "all", "batch_size": 4, "max_waves": 2, "max_concurrency": 4, "author_type": "lca-card-author", "dry_run": false}`。
   - 在终端 / Codex CLI 中：运行 `.venv/bin/python bin/worker_loop.py run --lane <你的泳道> --backend codex-cli --auto-persist --max-cards 8`。
3. 严守底线：严禁改动任何 Git 追踪文件或全局规则；黄灯升级卡（超频枢纽 / 净新建流 / 模型 / `POISONED_REPLACE`）和红灯阻塞卡按分流结果留给 Task Lead，绝不编造；仅授权写入 `state=0` 草稿并回写飞书，严禁未经批准提交正式审核或发布 `state=100`。每波结束向我汇报本机落盘的 `state=0` UUID、阻塞项与 `persist-manifest.results.json` 摘要。
```

---

### 角色 3：总主 / 中央维护者 — 场景发包、跨机审批与独立核收

- **适用人群**：规划数据库覆盖范围、从飞书发布整包、审批范围变更、并在另一台机器上验用核收成果的统筹负责人。
- **必读入口**：[`roles/global-main.md`](roles/global-main.md) · [`docs/workspace/central-packages.md`](docs/workspace/central-packages.md) · [`docs/workspace/templates/central-package-brief.md`](docs/workspace/templates/central-package-brief.md)

**一键启动提示词（发包 / 批复 / 跨机核收）**：

```text
请以【总主 / 中央维护者】身份在当前 tiangong-lca-workbench 仓库协助我完成跨机整包统筹。
请先阅读 roles/global-main.md、docs/workspace/central-packages.md 和 docs/workspace/templates/central-package-brief.md。
根据我接下来交给你的具体任务，严格按受控中央入口操作：
- 【发包】先整理消费场景委派书与明确的需求 ID 清单，运行 bin/demand.py publish-package <PKG-XX> ... --dry-run 检查成员冲突、组内拓展互斥与外部前置依赖，汇报预演结果经我确认后再 --apply；
- 【范围变更审批】下载主审在 Reviews 提交的不可变计划快照，逐项核对移除/替代范围的科学依据和哈希，经我拍板后用 review-decide --plan-ref --plan-sha256 --verified-plan --dispositions 落盘；
- 【跨机验用与核收】读取主审在飞书提交的阶段或整包交付说明、准确数据 UUID@版本与逐件回执，在本机独立读回/复算核实可用性与限制，形成明确结论后由我确认再执行 review-decide --action accepted|returned；
- 【补充指引】不改原承诺时用 publish-guidance 同步补充说明。
注意：所有中央写入动作前均先向我展示精确预览和影响范围，绝不未经确认写入飞书保护列或修改平台公开数据。
```

---

### 角色 4：数据作者（整包内受派子单元）

- **适用人群**：由任务主审通过 `harness.py` 派发、在独立会话中负责某个具体工序/过程/模型或调研子单元的作者（通常由宿主自动注入 brief，也可手动接手）。
- **必读入口**：[`AGENTS.md`](AGENTS.md) · [`roles/data.md`](roles/data.md) · [`docs/data/principles.md`](docs/data/principles.md) · [`workflows/dataset-review/README.md`](workflows/dataset-review/README.md)

**一键启动提示词（手动启动或接手包内作者任务）**：

```text
请以【数据作者】身份接手任务主审委派给我的包内工作（请求号：<REQUEST_ID> / 委派文件路径：<BRIEF_PATH>）。
请先阅读 AGENTS.md、roles/data.md、docs/data/principles.md、docs/data/mass-balance-checklist.md、docs/workspace/pitfalls.md 以及原委派 brief 与当前计划。
工作要求：
1. 先核清本单元的使用者、参考产品与分母、系统边界、已有可用候选和授权终点（evidence / candidate / saved_draft）；
2. 按批准的数据原则自主取证、制作并同步更新受影响的交换、双语说明与量账检查（新建对象统一用 01.01.000）；
3. 自查并过离线门禁（check_package_closure.py + CLI 校验）后，冻结候选并附具体科学问题提交独立只读独审，收到意见后逐项返修或给出有据解释（3 轮自主预算内完成，第 4 轮交主审裁决）；
4. 若授权终点为 saved_draft，严格按依赖顺序保存并做完整读回；交付时给出准确版本、证据、适用限制与未决外部依赖，方便主审采用。
如遇共享工具或门禁故障，保留原错误与恢复点提交维护单，不私自绕过规则。
```

---

### 角色 5：科学独审 / 平台反馈维护者（只读把关）

- **适用人群**：对冻结候选做独立科学审查（必须使用与作者隔离的独立只读会话），或轮询汇总平台送审后意见的维护者。
- **必读入口**：[`roles/reviewer.md`](roles/reviewer.md) · [`workflows/dataset-review/科学独审.md`](workflows/dataset-review/科学独审.md) · [`roles/platform-feedback.md`](roles/platform-feedback.md)

**一键启动提示词（独立科学复核 · 只读）**：

```text
请以【独立科学独审（只读）】身份审查以下冻结候选：
- 冻结候选路径：<CANDIDATE_PATH>
- 支撑来源与作者科学问题：<BRIEF_OR_EVIDENCE_PATHS>
- （如为复审）上一轮独审意见与差异：<PRIOR_REVIEW_PATH>

请先阅读 roles/reviewer.md、workflows/dataset-review/科学独审.md、docs/data/rules.md 和 docs/data/mass-balance-checklist.md。
审查要求：
1. 全程保持只读，不修改作者候选或执行任何平台写入；如需复算请使用离线只读检查并将临时输出放在独立临时目录；
2. 逐项核对：是否触碰入库硬边界或 EF 3.1 保护、参考产品与分母换算、投入产出方向与单位、溶液浓度与干湿基/总重三重守恒、分配与已含背景、关键组分、初始版本号（01.01.000）与双语一致性；
3. 直接给出结构化、可复核的科学意见：明确你审了哪个准确版本与用途、每条实质问题对应的证据位置、对下游结论的具体影响、哪些部分已经成立可用，以及作者应如何复核返修。
```

---

### 角色 6：共享基础设施维护者（修工具 / 修门禁 / 演进维护）

- **适用人群**：排查与修复 `bin/` 脚本、飞书看板适配器、宿主容量/自愈机制、离线门禁或测试回归的工程维护者。
- **必读入口**：[`roles/maintainer.md`](roles/maintainer.md) · [`docs/workspace/evolution-roadmap.md`](docs/workspace/evolution-roadmap.md) · [`docs/tools/engineering-dependencies.md`](docs/tools/engineering-dependencies.md)

**一键启动提示词（工程维护与修 Bug）**：

```text
请以【共享基础设施维护者】身份在当前 tiangong-lca-workbench 仓库工作。
动手修改任何代码前，请先阅读 AGENTS.md、roles/maintainer.md、roles/WORKSPACE-MAINTENANCE.md、docs/workspace/evolution-roadmap.md（核对四项硬契约与双轨演进边界）以及 docs/tools/engineering-dependencies.md（核对“本仓优先、通用才上提”归属判定三问）。
工作流：
1. 先用最小反例复现问题，定位最早失效的公共入口；涉及天工上游通用仓缺陷时，先通过归属判定三问再提脱敏英文 Issue，未经具名委派不改上游源码；
2. 修改本仓代码后，为该问题补充隔离单元测试，并依次运行 make check、make test-harness、make check-updates（按需）以及 roles/maintainer/scripts/check_links.py（如改了文档）；
3. 交付时清楚区分：修前反例、修后同一入口结果、正常对照结果、仍待实盘回验的边界。
严禁在代码中引入本机绝对路径、私钥凭据，或放宽任何数据入库与写权限门禁。
```

---

## 五、日常高频命令速查

### 1. 整包协作主路径（`central-packages` + `harness`）

```sh
# 查看本机身份与看板整包列表
.venv/bin/python bin/demand.py package-identity
.venv/bin/python bin/demand.py list-packages

# 主审自领整包、查看上下文与接入成员卡
.venv/bin/python bin/demand.py claim-package <PKG-ID>
.venv/bin/python bin/context.py --package <PKG-ID>
.venv/bin/python bin/demand.py expand-package <PKG-ID>

# 发布活计划指针与不可变快照 / 同步中央批复 / 阶段或整包交付
.venv/bin/python bin/demand.py update-plan-doc <PKG-ID> --url "<LIVE_URL>" --snapshot-ref "<SNAP_URL>" --revision 1 --local-mirror <LOCAL_MD> --summary "<摘要>"
.venv/bin/python bin/demand.py sync --package <PKG-ID>
.venv/bin/python bin/demand.py deliver-package <PKG-ID> --stage --result-ref "<DELIVERY_URL>" --evidence <EVIDENCE_FILE>
.venv/bin/python bin/demand.py deliver-package <PKG-ID> --result-ref "<DELIVERY_URL>" --evidence <EVIDENCE_FILE>

# 本机主审派工、观察、容量查询与维护单
.venv/bin/python bin/harness.py work-show --mine
.venv/bin/python bin/harness.py work-capacity --host dsh
.venv/bin/python bin/harness.py work-maintenance
```

### 2. 单卡单兵路径（`WORKER_PROTOCOL`）

```sh
# 拉取依赖就绪卡片并认领初始化隔离现场
.venv/bin/python bin/demand.py pull --status open --ready-only --wave Wave_1_Foundation --limit 10
.venv/bin/python bin/demand.py check-deps <DEMAND_ID>
.venv/bin/python bin/demand.py claim <DEMAND_ID> --assignee <YOUR_NAME> --lease-hours 24

# 隔离取证与离线闭环检查
.venv/bin/python bin/env_run.py research --without-project-env --cwd workspace/runs/<DEMAND_ID> -- <CMD>
.venv/bin/python bin/check_package_closure.py workspace/runs/<DEMAND_ID>

# 净新流读回后回流台账、按需导出旧流迁改协同单、结单归档
.venv/bin/python bin/demand.py register-flow --canonical-id <CID> --flow-key <UUID@01.01.000> --unit kg --demand-id <DEMAND_ID> --status state0_saved
.venv/bin/python bin/demand.py export-console-issue <DEMAND_ID>
.venv/bin/python bin/demand.py close <DEMAND_ID> --assignee <YOUR_NAME> --status draft_for_review --reason-code draft_saved:ready-for-submit --result-ref <UUID@VER> --summary "已过门禁独审并保存state=0待送审"
```

### 3. 仓库自检、回归、更新监测与升级模板

```sh
.venv/bin/python bin/setup_local.py --doctor
make check PYTHON=.venv/bin/python
make check-updates PYTHON=.venv/bin/python
make test-harness PYTHON=.venv/bin/python
```

超出单兵/包内权限的问题通过 GitHub Issue 模板上报：
- 需维护者在平台后台批迁现库旧边或授权发布：[`.github/ISSUE_TEMPLATE/needs-console.yml`](.github/ISSUE_TEMPLATE/needs-console.yml)
- 需裁决方法学/边界/分配原则：[`.github/ISSUE_TEMPLATE/needs-principle.yml`](.github/ISSUE_TEMPLATE/needs-principle.yml)
- 上报工具缺陷、Schema 陷阱或门禁漏报：[`.github/ISSUE_TEMPLATE/pitfall-or-gate-fix.yml`](.github/ISSUE_TEMPLATE/pitfall-or-gate-fix.yml)

---

## 六、核心文档导航

- **新手上手、试跑分工与启动提示词**：[`docs/onboarding/README.md`](docs/onboarding/README.md)（[`零基础单卡指南`](docs/onboarding/student-quickstart.md) · [`场景主审手册`](docs/onboarding/lead-playbook.md) · [`协调与测算指南`](docs/onboarding/coordinator-guide.md) · [`6 条提示词`](docs/onboarding/prompts.md) · [`Implementation Plan 模板`](docs/onboarding/templates/implementation-plan-template.md)）
- **最高红线与数据规则**：[`AGENTS.md`](AGENTS.md) · [`docs/data/principles.md`](docs/data/principles.md) · [`docs/data/rules.md`](docs/data/rules.md#database-admission) · [`docs/data/mass-balance-checklist.md`](docs/data/mass-balance-checklist.md) · [`docs/data/reference-packages.md`](docs/data/reference-packages.md) · [`docs/data/dataset-lifecycle.md`](docs/data/dataset-lifecycle.md) · [`docs/data/authority.md`](docs/data/authority.md)
- **整包多机协作（推荐）**：[`docs/workspace/central-packages.md`](docs/workspace/central-packages.md) · [`docs/workspace/templates/central-package-brief.md`](docs/workspace/templates/central-package-brief.md) · [`docs/workspace/templates/central-package-live-plan.md`](docs/workspace/templates/central-package-live-plan.md) · [`workflows/business-flow/README.md`](workflows/business-flow/README.md) · [`schemas/central-package.schema.json`](schemas/central-package.schema.json)
- **单卡单兵与多机自动化循环**：[`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md) · [`workflows/demand-batch-loop/README.md`](workflows/demand-batch-loop/README.md) · [`docs/workspace/demand-board.md`](docs/workspace/demand-board.md) · [`schemas/demand.schema.json`](schemas/demand.schema.json) · [`schemas/outcome.schema.json`](schemas/outcome.schema.json) · [`schemas/console-action.schema.json`](schemas/console-action.schema.json)
- **角色职责手册**：[`roles/README.md`](roles/README.md)（[`总主`](roles/global-main.md) · [`任务主审`](roles/task-lead.md) · [`数据作者`](roles/data.md) · [`科学独审`](roles/reviewer.md) · [`平台反馈`](roles/platform-feedback.md) · [`共享设施维护者`](roles/maintainer.md)）
- **科学独审与离线门禁**：[`workflows/dataset-review/README.md`](workflows/dataset-review/README.md) · [`workflows/dataset-review/科学独审.md`](workflows/dataset-review/科学独审.md) · [`workflows/dataset-review/门禁与引用检查.md`](workflows/dataset-review/门禁与引用检查.md)
- **避坑索引、任务宪章与摩擦沉淀**：[`docs/workspace/pitfalls.md`](docs/workspace/pitfalls.md) · [`docs/workspace/knowledge.md`](docs/workspace/knowledge.md) · [`docs/workspace/templates/task-charter.md`](docs/workspace/templates/task-charter.md) · [`docs/workspace/templates/friction-log.md`](docs/workspace/templates/friction-log.md)
- **安装、宿主配置与演进蓝图**：[`installation/README.md`](installation/README.md) · [`.control/README.md`](.control/README.md) · [`docs/tools/production-host.md`](docs/tools/production-host.md) · [`docs/tools/engineering-dependencies.md`](docs/tools/engineering-dependencies.md) · [`workspace/README.md`](workspace/README.md) · [`docs/workspace/evolution-roadmap.md`](docs/workspace/evolution-roadmap.md)
