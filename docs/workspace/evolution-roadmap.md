# Workbench 演进蓝图与仓库修改守则（Agent 必读）

> 本文档固化 `tiangong-lca-workbench` 从**形态 A（开放协作工坊）**向**形态 B（极薄官方 Contributor Kit）**演进的工程边界、四项永不推翻的硬契约、阶段跃迁量化门槛，以及面向修改本仓代码的 Agent 的强制准则。任何改动 `bin/`、`schemas/`、`.agents/` 或核心协议的 PR / 会话，动手前须先核对本页与[维护原则](../../AGENTS.md)。

---

## 一、终局定位与两阶段演进（Morph A → Morph B）

平台与工作台职责严格正交，本仓绝不越界重写平台后端能力：

| 层级 / 仓库 | 定位与终局 | 负责边界 |
| --- | --- | --- |
| `tiangong-lca`（平台与后台治理） | 公共基础设施与数据殿堂 | 在线数据库、审核审批状态机、全库批量边迁改与发布受控通道、未来开放任务市场与官方 Contributor Kit 宿主平台 API |
| `tiangong-lca-workbench` | **开放数据采矿与精炼工坊（形态 A → 形态 B）** | 面向单兵、外部贡献者与自动化 Agent 的标准化作业协议、看板客户端、离线门禁、取证隔离沙箱 |

### 两阶段演进路径

1. **形态 A（当前：开源协作工坊）**：独立开源仓库，作为天工 2.0 建库与长尾补全的主力生产线——承载内部多 Agent 与首批外部合作者并发跑完 **Phase-A 基座（389 条需求 / 448 条标准流）** 及后续长尾（含 **Phase-B C2 约 1,019 条流 / ~647 净增骨架** 与约 **40 条长尾 `m3` 单位治理**），并把每次踩坑持续沉淀为离线代码门禁。
2. **形态 B（终局：极薄官方 Contributor Kit，目标 `< 1,000` 行核心薄壳）**：当工作流、契约与门禁经过规模化实盘验证真正稳定后，将“需求池、领单锁、在线 Flow 目录、服务端复核门禁”上收到 `tiangong-lca` 平台 API；本仓瘦身为官方模板仓 / CLI 插件（平台 API 看板适配器 + 协议 + 规则与门禁），让任何研究者 `git clone` 或初始化即可接入天工开放数据任务市场。

---

## 二、四项永不推翻的硬契约（形态 A 与形态 B 共用）

无论后台存储如何迁移、外层循环如何简化，**以下四项接口契约在形态 A 与形态 B 之间保持兼容稳定，修改本仓时严禁破坏**：

1. **任务板契约（[`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py) + [`schemas/demand.schema.json`](../../schemas/demand.schema.json) + [`schemas/outcome.schema.json`](../../schemas/outcome.schema.json)）**
   - 固化 **7 态状态机**（含 `draft_for_review`）与 **6 个标准动词**（`pull` / `show` / `claim` / `heartbeat` / `release` / `close`）。
   - 后端可插拔（`file` / `feishu` / 预留 `github` / 未来 [`console_adapter.py`](../../bin/demand_adapters/console_adapter.py)）。进入形态 B 时只需补齐 `console_adapter.py` 对接平台 API，**Worker 侧与单兵协议零改动**。
   - 严禁将飞书多维表格字段名、权限结构或特定后端实现细节泄漏到 `WORKER_PROTOCOL.md`、`OUTCOME.json` 或门禁规则层。

2. **流注册表契约（[`bin/flow_registry.py`](../../bin/flow_registry.py)）**
   - 将 `register_flow`、`load_overlay`、`check_deps` 保持为清晰、存储无关的适配器接口，对下游卡片统一屏蔽上游新流是来自公开快照、平台 API 还是本机增量账本。
   - **当前已拍板落地路线（取代“新建飞书第 2 张 Flow 子表”）**：优先将 Phase-A 净新增标准 Flow 预审定并直接发布至现网 **`state_code = 100`**，让线上公开库直接承担跨人、跨机共享的唯一权威 Flow 目录；本机 `.gitignore` 的 `flow_registry_overlay.jsonl` 仅用于单机临时过渡缓存与 `demand.py register-flow` 回流，**不再在飞书部署第 2 张 Flow 增量副表**；进入形态 B 时直接将读取/增量登记切换为平台在线 Flow API（`GET/POST /api/flows`）。

3. **单包确定性门禁契约（[`bin/check_package_closure.py`](../../bin/check_package_closure.py) + [`schemas/console-action.schema.json`](../../schemas/console-action.schema.json)）**
   - 保持纯函数式的确定性接口：**固定输入（标准 TIDAS 包目录 + 可选只读参考合集 `--reference-documents`）→ 固定输出（`{ok, issues:[{code, path, detail}]}`）**。
   - 必须完全无副作用、不依赖看板或外部有状态数据库即可离线运行，以便未来零重写直接搬入 `tiangong-lca` CLI 或平台服务端 CI。

4. **单兵协议契约（[`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md)）**
   - 无论接入何种模型或宿主机（Codex / Claude Code / DeepSeek / Antigravity），开放执行端一律只认这一页 8 步协议与 `workspace/runs/<demand-id>/` 隔离沙箱（严格禁止共享 `work/` 目录写穿）。
   - 注：[`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md) 是单卡开放生产与无人值守并发的默认主线；针对中央预先指派的大型整包协同（[三表整包入口](2026-11-25-workbench-migration.md)），两者通过 `bin/demand.py` 边界正交并存，不得互相破坏既有入口。

---

## 三、当前阶段三项核心工程实事

1. **实事 1｜焊死硬契约与两阶段送审节奏**
   - 先发布、锁死公开标准 Flow 基座（`state_code = 100`），避免多 Agent / 多机器各造各的 Flow 冲突；
   - 当前攻坚期内，新增或重构 Process 默认落入作者账号 `state = 0` 草稿并回写看板 `draft_for_review`（`reason_code = draft_saved:ready-for-submit`），待基座与下游衔接人工核稳后统一批量送审；待基座定型并对全球外部陌生账号开放时，再切换为“完成一单、按单 `review submit` 一单”。

2. **实事 2｜审慎完成历史 `harness / dsh` 物理瘦身（先保适配器，再删调度器）**
   - 经代码实盘盘点，`bin/` 中约 ~25,000 行历史遗产包含约 ~6,200 行**跨模型无头宿主适配器**（如 `bin/dsh_*` DeepSeek 适配器、`bin/codex_*`、`bin/devin_*`、`bin/native_hosts/`），它们是后续支持多模型低成本无人值守执行的重要资产，仅因当前与 `bin/agent_runtime.py` / `bin/harness_tasks.py`（SQLite 多角色账本）耦合而暂未删除。
   - **清理 PR 必须遵循“两步法”，严禁盲目 `rm -rf`**：
     1. 先核验并抽离可复用的多模型无头执行适配器（解除对旧多角色 SQLite 任务账本和 `roles/` 的硬耦合）；
     2. 再由专门的瘦身 PR 将确认废弃的旧多角色调度器、岗位流转账本与兼容胶水彻底删净，使仓库最终收敛为外部贡献者一眼看懂的干净集合（`bin/` 核心脚本 + `.agents/skills/` + `docs/data/` + `schemas/` + `tests/`）。历史完整归档保留在私有 `data-workspace` 仓追溯。

3. **实事 3｜补齐无人值守外层循环（`bin/worker_loop.py`，待实现）**
   - 当前缺少的是约 ~200 行的轻量外层守护脚本，而非更多规划文档。其固定职责边界为：
     - 循环调用 [`bin/demand.py`](../../bin/demand.py) `pull --status open --ready-only --limit 1` → `claim` → 后台线程定时 `heartbeat` 续租；
     - 拉起隔离的单卡 Agent 会话（绑定 `workspace/runs/<demand-id>/` 并施加单卡耗时与轮次上限）；
     - 会话结束后检查是否产出符合 [`schemas/outcome.schema.json`](../../schemas/outcome.schema.json) 的有效 `OUTCOME.json`（失败或超时自动 `release` 回池或按规则标 `blocked`）；
     - 连续失败 3 次自动熔断停机，防止无意义空转烧 quota；
     - 遇到 `needs-principle` / `needs-console` 时保存既有草稿并结构化上报、跳过当前卡，绝不阻塞整个无人值守循环。

---

## 四、阶段跃迁硬性量化门槛（按可观测指标切换，不按时间表拍脑袋）

未同时满足进入下一阶段的全部硬性指标前，**绝不提前重写后端或扩大系统复杂度**；一旦满足，果断升级。

| 阶段 | 当前定位与工程基线 | 进入下一阶段的硬性量化门槛（全部满足才切换） |
| --- | --- | --- |
| **Stage 0（现在）** 单人多 Agent 试产 | 飞书需求单表 + 预发布 `state=100` 标准 Flow 基座（+ 本机 `overlay` 过渡） + 半自动跑单 | 1. 完成 `bin/` 历史遗产的“保适配器 + 删旧调度器”物理瘦身；<br>2. 补齐 `bin/worker_loop.py` 无人值守闭环；<br>3. 本机并发无人值守连续跑通 **15–20 条 Wave 1** 真实卡片，做到零串目录、零 CAS 撞单，且一次通过率 **≥ 70%**。 |
| **Stage 1（形态 A：开放协作工坊）** 3–10 人、10–30 并发 Agent 攻坚基座与长尾 | 飞书需求看板 + 公开 `st=100` Flow 基座 + GitHub Issues（`needs-console` / `needs-principle` / 踩坑反馈）+ 持续沉淀代码门禁 | **以下 4 条必须同时满足，才立项开发形态 B 平台 API**：<br>1. 累计跑通 **≥ 100 条**真实入库数据，且规则库连续 **2 周**无新增 P0 门禁规则（契约真正收敛）；<br>2. 飞书成为真实瓶颈（并发 `claim` CAS 冲突率 **> 5%**，或外部合作者持续受阻于飞书账号与权限）；<br>3. 至少 **3 名**非内部核心团队的外部研究者仅凭仓库文档独立跑通全流程；<br>4. Leader 人工复核/分流明显成为吞吐瓶颈，确需平台级自动分流与批量审阅。 |
| **Stage 2（形态 B：极薄官方 Contributor Kit）** 面向全球的开放数据任务市场 | 实现 [`console_adapter.py`](../../bin/demand_adapters/console_adapter.py) + 平台在线 Flow API + 门禁合入 `tiangong-lca` CLI；本仓收敛至 **`< 1,000` 行**核心薄壳 | 持续维护模板协议、最新门禁规则同步与 CLI 插件兼容性（后端直接按 Stage 1 定型的 `schemas/*.json` 照图施工）。 |

---

## 五、给修改本仓库的 Agent 的 Do / Don't 清单

### 必须遵守（Do）
- **遵守“本仓优先、通用才上提”归属原则**：业务/生产线特定规范与启发式门禁优先在本仓沉淀；仅当问题满足 [归属判定三问](../tools/engineering-dependencies.md#归属判定三问)（全生态普适、客观缺陷/通用能力、规则成熟）时，才向上游天工仓提脱敏英文 Issue。
- **改动前先核四项契约**：修改需求状态机、流依赖检查或校验结果结构前，必须先核对 [`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py)、[`bin/flow_registry.py`](../../bin/flow_registry.py)、[`bin/check_package_closure.py`](../../bin/check_package_closure.py) 及 `schemas/`，确保完全向后兼容。
- **把踩坑沉成测试，不只是加文档**：发现新的 TIDAS 结构陷阱、质量守恒漏洞或并发竞态时，优先补进确定性校验代码与 `tests/` 单元测试，并核对 [规则红线](../data/rules.md)、[质量守恒清单](../data/mass-balance-checklist.md) 与 [生命周期契约](../data/dataset-lifecycle.md)。
- **严格保持开源与本机/私有隔离**：任何 `.env`、会话文件、私有文献原件、本机运行现场（`workspace/runs/`、`workspace/sources/`）与个人工作台状态不得被纳入代码逻辑或 Git 追踪。
- **瘦身先剥离再删**：重构或清理 `bin/harness*`、`bin/dsh*`、`bin/codex*`、`bin/devin*` 前，务必显式盘点调用链，先保住可跨模型复用的无头适配器再移除旧调度壳。

### 明确禁止（Don't）
- **禁止在未达 Stage 1 全部 4 条门槛前提前大改架构或重造平台 API**。
- **禁止新增飞书 Flow 增量副表**（当前统一走“核心标准 Flow 预发布至 `state=100` + 本机 `overlay` + 未来平台 API”路线）。
- **禁止把特定看板或特定模型/宿主的私货耦合进通用协议或确定性门禁输出**。
- **禁止将单仓业务口径或启发式规则强推至上游通用 CLI / SDK / Skills 仓库**，亦禁止私自修改已锁定的 `.agents/skills/` 文件绕过上游真实 Bug。
- **禁止放宽单兵默认写权限**：未经明确具名授权，任何流程改动不得让单兵 Agent 跳过独立复核或自动执行非 `--dry-run` 的 `review submit` / `state=100` 发布。
