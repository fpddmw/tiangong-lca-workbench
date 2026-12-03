# Demand Board 与飞书多维表格 / 表单对接指南

> [!NOTE]
> 活跃主线。供单卡作者和看板维护者配置与使用需求板。整包操作见[中央派包与核收](central-packages.md)。

主审自领中央在看板开放的整包。[中央派包与核收](central-packages.md)


`tiangong-lca-workbench` 采用 **“无状态开源工作台 + 外部 Demand Board 协调层 + 本机隔离执行现场”** 模式。任何人（或未来的自动化 Worker）只需从看板领一张单，即可在本地完成全套 LCA 数据研制、科学独审与送审，无需向本 Git 仓库提交任务过程文件。

---

## 1. 看板状态机与租约防撞

每条需求遵循 7 态生命周期（见 [schemas/demand.schema.json](../../schemas/demand.schema.json) 与 [schemas/outcome.schema.json](../../schemas/outcome.schema.json)）：

| 状态 | 含义 | 平台 `state_code` / ILCD 对齐 | 本机现场目录去向 |
| --- | --- | --- | --- |
| `open` | 待认领（或租约过期后自动回到可认领池） | — | — |
| `claimed` | 已被认领（携带 `assignee` 与 `lease_until` 租约截止时间） | `— / 0`（`Working draft`） | `workspace/runs/<demand_id>/` |
| `draft_for_review` | 已过门禁与科学独审并存入账号草稿，待维护者批量送审或后台旧流边迁改 | `0`（Process 对应 `Final draft for external review`） | 自动归档至 `workspace/archive/draft-saved/<demand_id>/`（不可未 `--force` 重复认领） |
| `submitted` | 已完成科学独审并在天工平台调用 `review submit` 送外审（写有 `result_ref` 与 `review_id`） | `20`（`Final draft for external review`） | 自动归档至 `workspace/archive/completed/<demand_id>/` |
| `published` | 已在天工平台发布 | `100`（`Data set finalised; entirely published`） | 自动归档至 `workspace/archive/completed/<demand_id>/` |
| `blocked` | 仅限真实外部阻塞暂停（如 `blocked:paywall`、`blocked:missing-evidence`、`blocked:upstream-bug`） | — | 保留在 `workspace/runs/<demand_id>/` 等待解除后继续 |
| `abandoned` | 触发入库红线、重复对象或方案废弃（必须写 `reason_code` 与摘要） | — | 自动生成 `WHY.md` 并移入 `workspace/archive/abandoned/<demand_id>/` |

结单前核对卡号和当前持有人，再登记本机尝试。接入远端看板前须在 `.env` 通过 `setup_local.py --init --assignee <your_handle>` 设定本机真人民名标识 `DEMAND_ASSIGNEE`；日常 `claim`/`close` 省略 `--assignee`（或使用 `<handle>/<tag>`）即可自动绑定归属，禁止覆盖为无关机器人或临时批次名（确需跨人代维可显式传 `--allow-foreign-assignee`）。每条结单事实追加到归档目录的 `.outcomes/`，之后的送审或发布回执沿用原交付目录。`OUTCOME.json` 保留第一份已确认回执，`close` 输出本次回执和当前卡片。可用 `--receipt-id` 绑定已有原回执号。遇到超时或部分失败，用相同参数再执行一次。程序核对原看板及原写前状态，补齐缺少的一侧。如果已出现其他状态变更，先查输出中的原尝试。

### 常用阻塞 / 废弃原因码（`reason_code`）

- `rejected:admission-boundary`：命中 `docs/data/rules.md` 入库红线（如仅报告单指标 GHG 结果、缺乏透明物料能源清单、ELCD/欧洲商业受限来源）
- `blocked:paywall`：核心论文或环评受付费墙限制，待人工下载至 `workspace/sources/`
- `blocked:missing-evidence`：公开来源脱敏或缺少关键物料/配比参数
- `abandoned:duplicate`：与天工现库最新活跃主线（`policy.data_lifecycle`）功能边界重复
- `abandoned:superseded`：被上游更佳方案或汇总需求替代

---

## 2. 飞书多维表格 / 飞书表单搭建（零代码可用 + 可选 API 自动同步）

### 第一步：一键导出种子并导入飞书多维表格

```sh
.venv/bin/python bin/demand.py --board workspace/inbox/demands.json export-feishu-csv --output workspace/inbox/feishu-board.csv
```

在飞书中新建一个 **多维表格（Bitable）**，选择 **“从 Excel / CSV 导入”**，上传生成的 UTF-8-SIG CSV（列名已按双语配置对齐，建议将 `优先级`、`状态`、`领域`、`对象类型` 列改为 **单选** 字段）：

| JSON 字段 | 飞书表头 | 建议字段类型 | 说明 |
| --- | --- | --- | --- |
| `demand_id` | `需求ID` | 文本（主列） | 唯一编号，如 `ELEC-2023-CN-AH`、`P2-FLOW-001` |
| `title` | `标题` | 文本 | 任务简要标题 |
| `domain` | `领域` | 单选 | `electricity-2023`、`phase2-gap-closure` 等 |
| `priority` | `优先级` | 单选 | `P0` / `P1` / `P2` / `P3` |
| `status` | `状态` | 单选 | `open` / `claimed` / `draft_for_review` / `submitted` / `published` / `blocked` / `abandoned` |
| `target_type` | `对象类型` | 单选 | `process` / `flow` / `model` / `source` / `topic` |
| `target_ref` | `目标UUID@版本` | 文本 | 修订/挂靠目标引用 |
| `demand_edges` | `关联缺口边数` | 数字 | 受影响上游/下游引用边数（排序依据） |
| `build_wave` | `建设波次` | 单选 | `Wave_1_Foundation`..`Wave_5_System_Assembly`、`Electricity-2023`、`Paywall-Carryover` |
| `closure_status` | `闭环类型` | 单选 | `TO_BUILD` / `WASTE_HUB` / `POISONED_REPLACE` / `SYSTEM_ASSEMBLY` / `ELECTRICITY` / `PAYWALL_CHECK` |
| `deliverable_type` | `交付目标` | 单选 | `Process` / `Flow + Process` / `Process + Model + Resulting` / `Model + Resulting` / `Process 核查修订` |
| `work_bundle` | `工作包分组` | 单选 | 12 个上下游产业链与专题分组（`01-公用工程与末端处置底座` .. `12-付费墙核查`） |
| `flow_status` | `Flow状态` | 单选 | `已有锁定UUID（可直接建）` / `缺UUID（随Process新建）` / `需维护者先修单位(m3→kg)` / `需维护者先升版本` / `不适用（专题/模型/核查）` |
| `canonical_flow_id` | `规范流ID` | 文本 | 终版锁库规范流 ID（自动生成 `skeleton.json`） |
| `scc_id` | `强连通环SCC` | 单选 | 物理互供强连通环 `SCC_01`..`SCC_04` |
| `scope_summary` | `范围说明` | 文本 | 边界与当前问题摘要 |
| `acceptance_criteria` | `验收标准` | 文本 | 完成条件 |
| `source_hints` | `来源线索` | 文本 | DOI、标准号或环评文件名（分号分隔） |
| `assignee` | `认领人` | 文本 / 人员 | 当前责任人标识（`<handle>` 或 `<handle>/<tag>`，绑定 `.env` `DEMAND_ASSIGNEE`） |
| `claimed_at` | `认领时间` | 文本 | UTC ISO-8601 时间戳 |
| `lease_until` | `租约截止` | 文本 | 超时后允许他人重新认领 |
| `reason_code` | `阻塞/废弃原因码` | 文本 | 阻塞或废弃标准编码 |
| `outcome_summary` | `交付/处置摘要` | 文本 | 结单说明与经验教训 |
| `result_ref` | `产出UUID@版本` | 文本 | 平台送审或发布结果引用 |
| `review_id` | `审核单号` | 文本 | 平台审核记录 ID |
| `updated_at` | `更新时间` | 文本 | 最近一次状态更新时间 |
| `external_id` | `外部记录ID` | 文本 | 预留同步键 |

### 第二步：开启看板视图与飞书收集表单

1. **看板视图**：在该多维表格点击 **“+ 新建视图 → 看板”**，分组字段选 **`状态`**（或按 **`领域`** + **`优先级`** 筛选）。
2. **飞书表单（外部需求收集入口）**：点击 **“+ 新建视图 → 表单”**，只勾选需求提交字段（`需求ID` / `标题` / `领域` / `优先级` / `对象类型` / `目标UUID@版本` / `范围说明` / `来源线索`），提交默认值设为 `状态 = open`，即可把表单链接发给团队或需求方收集新需求。

### 第三步：通过 CLI 自动拉单与回写（推荐无明文密钥方式）

支持两种接入传输层（`FEISHU_TRANSPORT` 默认 `auto`，自动选择）：

1. **`lark-cli` + 系统钥匙串（推荐，`.env` 无需存任何密钥）**：
   先完成一次 `lark-cli auth login` 授权，在 `.env` 仅写入表定位 ID：

```sh
DEMAND_ADAPTER=feishu
FEISHU_TRANSPORT=lark-cli
FEISHU_LARK_CLI_AS=user
FEISHU_BITABLE_APP_TOKEN=<base_token>
FEISHU_BITABLE_TABLE_ID=<table_id>
```

2. **Open API 直连（适合无头 CI / 自动化容器）**：在 `.env` 配置企业自建应用的 Bitable 凭据：

```sh
DEMAND_ADAPTER=feishu
FEISHU_TRANSPORT=api
FEISHU_APP_ID=...
FEISHU_APP_SECRET=...
FEISHU_BITABLE_APP_TOKEN=...
FEISHU_BITABLE_TABLE_ID=...
```

配置完成后可用同一套命令读写飞书多维表格。单卡认领先比对写前快照，再在写后即时和短间隔各复读一次。多机严格互斥依赖看板提供原子认领。

单卡、指定整包成员和写围栏使用带筛选条件的读取。`lark-cli` 传 `--filter-json`，Open API 使用记录查询接口。查询页不完整或目标写者记录缺少需求 ID 时，写围栏会暂缓写入。Open API 按服务返回的有效期提前更新租户令牌。明确的令牌拒绝可触发一次只读请求或带原 `client_token` 的创建重试。

```sh
# 仅拉取上游净新流依赖已就绪的可动工卡片
.venv/bin/python bin/demand.py pull --status open --ready-only --wave Wave_1_Foundation --limit 5
.venv/bin/python bin/demand.py check-deps P2-W2-108

# 认领（自动执行 DAG 前置依赖门禁与写后复读；省略 --assignee 自动使用 .env 的 DEMAND_ASSIGNEE）
.venv/bin/python bin/demand.py claim P2-W1-001
.venv/bin/python bin/check_package_closure.py workspace/runs/P2-W1-001

# 净新 Flow 写回读回后立即登记增量回流台账，解锁下游卡片
.venv/bin/python bin/demand.py register-flow --canonical-id <cid> --flow-key <uuid@01.01.000> --unit kg --demand-id <id> --status state0_saved
.venv/bin/python bin/demand.py list-overlay

# 如有需维护者批量迁改的现库旧流边，渲染标准 GitHub 协同 Issue
.venv/bin/python bin/demand.py export-console-issue P2-W1-039

.venv/bin/python bin/demand.py close P2-W1-001 --status draft_for_review --reason-code draft_saved:ready-for-submit --result-ref <uuid@ver> --summary "..."
.venv/bin/python bin/demand.py close P2-W1-001 --status submitted --result-ref <uuid@ver> --summary "..."
```

### 离线交付检查

`check_package_closure.py` 读取候选目录，默认开箱即用：自动加载随仓受控的 [`.control/flow-guardrails.json`](../../.control/flow-guardrails.json)（拦截泛化废物汇、`HELD_M3` 旧流与已知污染供方）及 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](../../.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz)（按 [`.control/policy.json`](../../.control/policy.json) SHA-256 校验 EF 3.1 保护族），不强制要求 `.gitignore` 的 `flow-lock-v2/*.csv` 或 `package-closure-manifest.json`。用可重复的 `--reference-documents <路径>` 或 `--references <路径>` 交给它准确版本的只读依赖（支持 JSON、JSONL 或目录），即可在默认模式下权威核验外引技术流、基本流与单位换算；报告指出未找到的对象及其文件和交换路径，并记录有单位组依据的换算。

通用 `setup_local.py --doctor` 仅报告 Flow-Lock 核心文件是否存在、是否为空。使用正式矩阵参考时，在实际闭环入口核查清单、版次、哈希和目录表结构；使用准确版本的独立参考文档时仍可走默认模式。

仅当显式传入 `--manifest`（或本机放置 `workspace/references/package-closure-manifest.json`）与 `--catalog` 时，才切换为严格矩阵审计模式：按清单校验 `flow_lock`、`new_flows`、`poisoned_providers`（`Flow-Lock v2`）与 `ef31`（`EF 3.1`）的 `sha256`，缺文件、版次或字节不符时报告 `unverified-matrix-input`。

对于仅交证据的明确委派，可在本机 `demand.json` 记录 `verification_kind: evidence`、原 `acceptance_criteria` 和 `evidence` 的相对 `path` 与 `sha256`。检查验证原件绑定，采用由委派指定的负责人判断。

---

## 2.5 并发协同、增量回流与 Leader Issue 升级机制

1. **DAG 前置认领门禁（`bin/flow_registry.py`）**。飞书模式下，依赖卡及其状态来自线上需求表。`pull --ready-only` 用同一份快照筛选待领卡和定位上游。`claim` 读取 `bottom_up_build_dag.json`、`panoramic_process_skeletons.jsonl` 与本地增量台账。上游 `TO_CREATE_IN_DW:*` 净新流未登记时，默认拒绝提前认领。同一物理互供环 `SCC` 确认并行攻坚时可用 `--allow-unresolved-deps`。依赖报告标出 Flow 依据，例如本机 `local_overlay` 的 `state0_saved` 或锁定目录 `locked_catalog` 的 `LIVE_ST100`。
2. **增量流回流（`register-flow`）**：一旦某个 Wave 1/2 卡片在平台保存并完整读回干净的 `Flow` UUID，运行 `register-flow` 写入 `flow_registry_overlay.jsonl`（带 `fcntl.flock` 文件锁与 `HELD_M3`/单位校验）。`demand.py` 与 `check_package_closure.py` 会自动叠加载入该台账，下游卡片无需等待全库重算即可解锁。
3. **飞书单卡认领核验**。`claim` 在写前复读原行，写后立即读回，间隔一秒再确认记录与本次认领一致，随后才创建本机现场。飞书行更新 API 缺少以读到的版本为条件的原子更新，最后一次读回之后仍可能发生覆盖。`blocked` 卡由记录的持有人恢复，其他操作者需要显式 `--force`。
4. **GitHub Issue 升级通道（`.github/ISSUE_TEMPLATE/`）**：
   - `needs-console.yml`：配合 `export-console-issue <demand_id>`（遵循 [`schemas/console-action.schema.json`](../../schemas/console-action.schema.json)）把待维护者批量迁改的旧流边与 audit warning 提交给维护者。
   - `needs-principle.yml` / `pitfall-or-gate-fix.yml`：上报新方法学边界歧义或工具踩坑以沉淀进 `.control/policy.json` 与 `bin/` 门禁。

---

## 3. 可插拔适配器架构（Option C）

所有适配器均实现 [`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py) 中的 `DemandAdapter` 接口：

- `file`（默认）：[`bin/demand_adapters/file_adapter.py`](../../bin/demand_adapters/file_adapter.py)，基于 `fcntl.flock` 并发锁与原子替换写 `workspace/inbox/demands.json`，支持 `export-feishu-csv` / `import-feishu-csv`。
- `feishu`：[`bin/demand_adapters/feishu_bitable.py`](../../bin/demand_adapters/feishu_bitable.py)，纯 Python 标准库对接飞书 Bitable Open API v1。
- `github`（预留接口）：[`bin/demand_adapters/github_issues.py`](../../bin/demand_adapters/github_issues.py)，用于未来公开仓库的 GitHub Issues + Labels 协作。
- `console`（预留接口）：[`bin/demand_adapters/console_adapter.py`](../../bin/demand_adapters/console_adapter.py)，用于未来对接天工平台任务 API 自动派单。
