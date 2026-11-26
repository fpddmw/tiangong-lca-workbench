# Demand Board 与飞书多维表格 / 表单对接指南

中央预派整包使用 Packages、Demands 和 Reviews 三张表。[中央派包与核收](central-packages.md)


`tiangong-lca-workbench` 采用 **“无状态开源工作台 + 外部 Demand Board 协调层 + 本机隔离执行现场”** 模式。任何人（或未来的自动化 Worker）只需从看板领一张单，即可在本地完成全套 LCA 数据研制、科学独审与送审，无需向本 Git 仓库提交任务过程文件。

---

## 1. 看板状态机与租约防撞

每条需求支持以下状态（见 [schemas/demand.schema.json](../../schemas/demand.schema.json) 与 [schemas/outcome.schema.json](../../schemas/outcome.schema.json)）：

| 状态 | 含义 | 本机现场目录去向 |
| --- | --- | --- |
| `open` | 待认领（或租约过期后自动回到可认领池） | — |
| `claimed` | 已被认领（携带 `assignee` 与 `lease_until` 租约截止时间） | `workspace/runs/<demand_id>/` |
| `delivered` | 已按原委派交回证据、候选或草稿，并记录 `result_ref` | 自动归档至 `workspace/archive/completed/<demand_id>/` |
| `submitted` | 已完成科学独审并在天工平台完成送审（写有 `result_ref` 与 `review_id`） | 自动归档至 `workspace/archive/completed/<demand_id>/` |
| `published` | 已在天工平台发布（`state_code = 100`） | 自动归档至 `workspace/archive/completed/<demand_id>/` |
| `blocked` | 因外部条件暂停（如 `blocked:paywall`、`blocked:upstream-bug`） | 保留在 `workspace/runs/<demand_id>/` 等待解除后继续 |
| `abandoned` | 触发入库红线、重复对象或方案废弃（必须写 `reason_code` 与摘要） | 自动生成 `WHY.md` 并移入 `workspace/archive/abandoned/<demand_id>/` |

结单前核对卡号和当前持有人，再登记本机尝试。结单时使用领取时的 `--assignee`，也可用本机 `DEMAND_ASSIGNEE` 保持一致。每条结单事实追加到归档目录的 `.outcomes/`，之后的送审或发布回执沿用原交付目录。`OUTCOME.json` 保留第一份已确认回执，`close` 输出本次回执和当前卡片。可用 `--receipt-id` 绑定已有原回执号。遇到超时或部分失败，用相同参数再执行一次。程序核对原看板及原写前状态，补齐缺少的一侧。如果已出现其他状态变更，先查输出中的原尝试。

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
| `status` | `状态` | 单选 | `open` / `claimed` / `delivered` / `submitted` / `published` / `blocked` / `abandoned` |
| `target_type` | `对象类型` | 单选 | `process` / `flow` / `model` / `source` / `topic` |
| `target_ref` | `目标UUID@版本` | 文本 | 修订/挂靠目标引用 |
| `demand_edges` | `关联缺口边数` | 数字 | 受影响上游/下游引用边数（排序依据） |
| `build_wave` | `建设波次` | 单选 | `Wave_1_Foundation`..`Wave_5_System_Assembly`、`Electricity-2023`、`Paywall-Carryover` |
| `closure_status` | `闭环类型` | 单选 | `TO_BUILD` / `WASTE_HUB` / `POISONED_REPLACE` / `SYSTEM_ASSEMBLY` / `ELECTRICITY` / `PAYWALL_CHECK` |
| `deliverable_type` | `交付目标` | 单选 | `Process` / `Flow + Process` / `Process + Model + Resulting` / `Model + Resulting` / `Process 核查修订` |
| `work_bundle` | `工作包分组` | 单选 | 12 个上下游产业链与专题分组（`01-公用工程与末端处置底座` .. `12-付费墙核查`） |
| `flow_status` | `Flow状态` | 单选 | `已有锁定UUID（可直接建）` / `缺UUID（随Process新建）` / `需Console先修单位(m3→kg)` / `需Console先升版本` / `不适用（专题/模型/核查）` |
| `canonical_flow_id` | `规范流ID` | 文本 | 终版锁库规范流 ID（自动生成 `skeleton.json`） |
| `scc_id` | `强连通环SCC` | 单选 | 物理互供强连通环 `SCC_01`..`SCC_04` |
| `scope_summary` | `范围说明` | 文本 | 边界与当前问题摘要 |
| `acceptance_criteria` | `验收标准` | 文本 | 完成条件 |
| `source_hints` | `来源线索` | 文本 | DOI、标准号或环评文件名（分号分隔） |
| `assignee` | `认领人` | 文本 / 人员 | 当前单兵或自动化 Worker 标识 |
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

配置完成后即可直接使用同一套命令读写飞书多维表格：

```sh
.venv/bin/python bin/demand.py pull --wave Wave_1_Foundation --status open --limit 5
.venv/bin/python bin/demand.py pull --bundle "04-氟化工硅材与光伏电子链" --status open
.venv/bin/python bin/demand.py pull --flow-status "缺UUID（随Process新建）"
.venv/bin/python bin/demand.py claim P2-W1-001 --assignee <your_name>
.venv/bin/python bin/check_package_closure.py workspace/runs/P2-W1-001
.venv/bin/python bin/demand.py close P2-W1-001 --assignee <your_name> --status submitted --result-ref <uuid@ver> --summary "..."
```

### 离线交付检查

`check_package_closure.py` 读取候选目录。用可重复的 `--references <路径>` 交给它准确版本的只读依赖，可传原始 JSON、JSONL 或目录。原生过程交换由 Flow、流属性和单位组确定类型及参考单位。报告指出未找到的对象及其文件和交换路径，并记录有单位组依据的换算。

矩阵检查使用本机 `workspace/references/package-closure-manifest.json`，也可用 `--manifest` 指定原清单。`schema` 为 `tiangong-lca-workbench.closure-references.v1`，`inputs` 中 `flow_lock`、`new_flows`、`poisoned_providers` 的 `version` 为 `Flow-Lock v2`，`ef31` 的为 `EF 3.1`。每项还须包含该次采用的 `sha256`。缺文件、版次或字节不符时报告该检查未完成。

对于仅交证据的明确委派，可在本机 `demand.json` 记录 `verification_kind: evidence`、原 `acceptance_criteria` 和 `evidence` 的相对 `path` 与 `sha256`。检查验证原件绑定，采用由委派指定的负责人判断。

---

## 3. 可插拔适配器架构（Option C）

所有适配器均实现 [`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py) 中的 `DemandAdapter` 接口：

- `file`（默认）：[`bin/demand_adapters/file_adapter.py`](../../bin/demand_adapters/file_adapter.py)，基于 `fcntl.flock` 并发锁与原子替换写 `workspace/inbox/demands.json`，支持 `export-feishu-csv` / `import-feishu-csv`。
- `feishu`：[`bin/demand_adapters/feishu_bitable.py`](../../bin/demand_adapters/feishu_bitable.py)，纯 Python 标准库对接飞书 Bitable Open API v1。
- `github`（预留接口）：[`bin/demand_adapters/github_issues.py`](../../bin/demand_adapters/github_issues.py)，用于未来公开仓库的 GitHub Issues + Labels 协作。
- `console`（预留接口）：[`bin/demand_adapters/console_adapter.py`](../../bin/demand_adapters/console_adapter.py)，用于未来对接 TianGong Data Console API 自动派单。
