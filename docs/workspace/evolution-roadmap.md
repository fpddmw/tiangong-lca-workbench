# Workbench 演进蓝图与仓库修改守则（Agent 必读）

> 本文档固化 `tiangong-lca-workbench` 的**双轨并存定位（鼓励整包自领，保留单卡单兵）**、从**形态 A（开放协作工坊）**向**形态 B（平台 API 协同工作台 / 官方 Contributor Kit）**演进的工程边界、四项永不推翻的硬契约、阶段跃迁量化门槛，以及面向修改本仓代码的 Agent 的强制准则。任何改动 `bin/`、`schemas/`、`.agents/` 或核心协议的 PR / 会话，动手前须先核对本页与[维护原则](../../AGENTS.md)。

---

## 一、终局定位、双轨策略与两阶段演进（Morph A → Morph B）

平台与工作台职责严格正交，本仓绝不越界重写平台后端能力：

| 层级 / 仓库 | 定位与终局 | 负责边界 |
| --- | --- | --- |
| `tiangong-lca`（平台与后台治理） | 公共基础设施与数据殿堂 | 在线数据库、审核审批状态机、全库批量边迁改与发布受控通道、未来开放任务市场与官方 Contributor Kit 宿主平台 API |
| `tiangong-lca-workbench` | **开放数据生产与多机协作工坊（形态 A → 形态 B）** | 面向任务主审整包统筹、单兵研究员与自动化 Agent 的标准化作业协议、看板客户端、离线门禁、取证隔离沙箱与多宿主执行层 |

### 双轨并存策略（长期保留，鼓励整包自领）

本工作台明确**长期并存两条正交协作轨道**，通过 `bin/demand.py` 边界隔离、互不破坏：
1. **整包自领模式（Package Mode · 推荐主方式）**：面向完整消费场景与产业链模块攻坚。由中央在飞书三表（`Packages` / `Demands` / `Reviews`）发包，任务主审自领整包并在本机通过 `central_packages.py` + `bin/harness.py`（`.control/harness.sqlite`）+ `roles/` + 多宿主容量/自愈适配器组织多作者并行施工、独立只读复核、阶段交付与跨机核收。**整包编排器与多宿主适配器是本仓规模化生产的正式一等能力，而非待删除的过渡遗产。**
2. **单卡单兵模式（Single-Card Mode · 轻量补充）**：面向认领 1–3 张独立补洞卡片或无多 Agent 宿主的外部贡献者与无人值守单卡循环，沿 [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md) 走 8 步闭环，并由适配器自动拦截已被整包管辖的卡片。

### 两阶段演进路径

1. **形态 A（当前：开源多机协作工坊）**：独立开源仓库，作为天工 2.0 建库与长尾补全的主力生产线——通过**整包自领（主力）+ 单卡单兵（补充）**承载内部多机多 Agent 与外部合作者并发跑完 **Phase-A 基座（389 条需求 / 448 条标准流）** 及后续长尾（含 **Phase-B C2 约 1,019 条流 / ~647 净增骨架** 与约 **40 条长尾 `m3` 单位治理**），并把每次踩坑持续沉淀为离线代码门禁。
2. **形态 B（终局：平台 API 协同工作台 / 官方 Contributor Kit）**：当工作流、契约与门禁经过规模化实盘验证真正稳定后，将“需求池、领包/领单锁、在线 Flow 目录、服务端复核门禁”上收到 `tiangong-lca` 平台 API；本仓切换为平台 API 看板适配器（`console_adapter.py`）+ 协议 + 规则门禁 + 可选本机整包编排器，让任何研究者 `git clone` 或初始化即可接入天工开放数据任务市场。

---

## 二、四项永不推翻的硬契约（形态 A 与形态 B 共用）

无论后台存储如何迁移、外层循环如何演进，**以下四项接口契约在形态 A 与形态 B 之间保持兼容稳定，修改本仓时严禁破坏**：

1. **任务板契约（[`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py) + [`schemas/demand.schema.json`](../../schemas/demand.schema.json) + [`schemas/outcome.schema.json`](../../schemas/outcome.schema.json) + [`schemas/central-package.schema.json`](../../schemas/central-package.schema.json)）**
   - 单卡层固化 **7 态状态机**（含 `draft_for_review`）与 **6 个标准动词**（`pull` / `show` / `claim` / `heartbeat` / `release` / `close`）；整包层固化三表权责隔离与自领/交付/核收/交接回执格式。
   - 后端可插拔（`file` / `feishu` / 预留 `github` / 未来 [`console_adapter.py`](../../bin/demand_adapters/console_adapter.py)）。进入形态 B 时补齐平台 API 适配器，**Worker 侧协议与核心门禁零破坏**。
   - 严禁将飞书多维表格字段名、权限结构或特定后端实现细节泄漏到 `WORKER_PROTOCOL.md`、`OUTCOME.json` 或门禁规则层。

2. **流注册表契约（[`bin/flow_registry.py`](../../bin/flow_registry.py)）**
   - 将 `register_flow`、`load_overlay`、`check_deps` 保持为清晰、存储无关的适配器接口，对下游卡片统一屏蔽上游新流是来自公开快照、平台 API 还是本机增量账本。
   - **当前已拍板落地路线（取代“新建飞书第 2 张 Flow 子表”）**：优先将 Phase-A 净新增标准 Flow 预审定并直接发布至现网 **`state_code = 100`**，让线上公开库直接承担跨人、跨机共享的唯一权威 Flow 目录；本机 `.gitignore` 的 `flow_registry_overlay.jsonl` 仅用于单机临时过渡缓存与 `demand.py register-flow` 回流，**不再在飞书部署第 2 张 Flow 增量副表**；进入形态 B 时直接将读取/增量登记切换为平台在线 Flow API（`GET/POST /api/flows`）。

3. **单包确定性门禁契约（[`bin/check_package_closure.py`](../../bin/check_package_closure.py) + [`schemas/console-action.schema.json`](../../schemas/console-action.schema.json)）**
   - 保持纯函数式的确定性接口：**固定输入（标准 TIDAS 包目录 + 可选只读参考合集 `--reference-documents`）→ 固定输出（`{ok, issues:[{code, path, detail}]}`）**。
   - 必须完全无副作用、不依赖看板或外部有状态数据库即可离线运行，以便未来零重写直接搬入 `tiangong-lca` CLI 或平台服务端 CI。

4. **双轨执行与隔离契约（[`docs/workspace/central-packages.md`](central-packages.md) + [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md)）**
   - 无论接入何种模型或宿主机（DSH / Codex / Devin / Claude Code / Antigravity），执行端一律遵守隔离运行现场（单卡在 `workspace/runs/<demand-id>/`，整包在受控工作包目录，严格禁止无隔离共享 `work/` 写穿）。
   - 整包模式与单卡模式通过 `bin/demand.py` 边界与整包管辖拦截正交并存，修改一侧时不得破坏另一侧既有入口与回归测试。

---

## 三、当前阶段三项核心工程实事

1. **实事 1｜焊死硬契约与两阶段送审节奏**
   - 先发布、锁死公开标准 Flow 基座（`state_code = 100`），避免多 Agent / 多机器各造各的 Flow 冲突；
   - 当前攻坚期内，新增或重构 Process 默认落入作者账号 `state = 0` 草稿并回写看板 `draft_for_review`（或按整包提交阶段/整包交付），待基座与下游衔接人工核稳后统一批量送审；待基座定型并对更广范围外部账号开放时，再切换为按单或按包 `review submit`。

2. **实事 2｜精准清理“已退役旧胶水”，明确保留整包编排器与多模型适配器**
   - 整包自领协同（`bin/central_packages.py`、`bin/central_publication.py`、`bin/harness.py`、`bin/harness_tasks.py`、`.control/harness.sqlite`、`roles/`）以及跨模型无头宿主适配器与容量自愈层（`bin/dsh_*`、`bin/codex_*`、`bin/devin_*`、`bin/native_hosts/`）均为**现役多机整包生产核心组件，严禁误删**。
   - 代码清理仅针对**已确认完全退役的历史遗留**（如旧 Desktop relay、旧 mailbox/handoff 兼容壳、无调用方的失效工具脚本），清理前须显式盘点整包与单卡全量调用链并跑通 `make check` 与 `make test-harness`。同时在 `README.md` 与文档导航中清晰分层，让外部单卡贡献者不必阅读整包底层模块也能快速上手。

3. **实事 3｜按需补齐单卡无人值守外层循环（`bin/worker_loop.py`，待实现）并加固多机整包协作**
   - **整包侧**：持续加固跨机并发防撞、飞书按需精确查询（消除全表扫描放大）、跨机模型网关配额拆分与本机故障自愈。
   - **单卡无人值守侧（按需补齐）**：轻量外层守护脚本 `bin/worker_loop.py`（约 ~200 行），固定职责边界为：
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
| **Stage 0（现在）** 多机试产与契约加固 | 飞书三表整包自领（主力）+ 单卡 8 步闭环（补充）+ 预发布 `state=100` 标准 Flow 基座（+ 本机 `overlay` 过渡） | 1. 稳定跑通多机整包首波交付与跨机独立核收（零单写者冲突、零自领死锁、整包/单卡严格隔离）；<br>2. 清理已确认退役的历史胶水并保持整包编排器与多宿主回归全绿；<br>3. 连续稳定交付 **15–20 条 Wave 1 / 整包真实单元**（单卡无人值守侧按需补齐 `bin/worker_loop.py`），做到零串目录、零并发撞单，且一次通过率 **≥ 70%**。 |
| **Stage 1（形态 A：开放协作工坊）** 3–10 人、多机 10–30 并发 Agent 攻坚基座与长尾 | 飞书三表整包与需求看板 + 公开 `st=100` Flow 基座 + GitHub Issues（`needs-console` / `needs-principle` / 踩坑反馈）+ 持续沉淀代码门禁 | **以下 4 条必须同时满足，才立项开发形态 B 平台 API**：<br>1. 累计跑通 **≥ 100 条**真实入库数据，且规则库连续 **2 周**无新增 P0 门禁规则（契约真正收敛）；<br>2. 飞书成为真实瓶颈（并发冲突率 **> 5%**、API 限流影响主路径，或外部合作者持续受阻于飞书账号与权限）；<br>3. 至少 **3 名**非内部核心团队的外部研究者仅凭仓库文档独立跑通整包或单卡全流程；<br>4. 中央人工复核/分流明显成为吞吐瓶颈，确需平台级自动分流与批量审阅。 |
| **Stage 2（形态 B：平台 API 协同工作台）** 面向全球的开放数据任务市场 | 实现 [`console_adapter.py`](../../bin/demand_adapters/console_adapter.py) + 平台在线 Flow API + 门禁合入 `tiangong-lca` CLI；核心单卡薄壳收敛并保留可选本机整包编排能力 | 持续维护模板协议、最新门禁规则同步与 CLI 插件兼容性（后端直接按 Stage 1 定型的 `schemas/*.json` 照图施工）。 |

---

## 五、给修改本仓库的 Agent 的 Do / Don't 清单

### 必须遵守（Do）
- **遵守“本仓优先、通用才上提”归属原则**：业务/生产线特定规范与启发式门禁优先在本仓沉淀；仅当问题满足 [归属判定三问](../tools/engineering-dependencies.md#归属判定三问)（全生态普适、客观缺陷/通用能力、规则成熟）时，才向上游天工仓提脱敏英文 Issue。
- **改动前先核四项契约与双轨边界**：修改需求状态机、整包协议、流依赖检查或校验结果结构前，必须先核对 [`bin/demand_adapters/base.py`](../../bin/demand_adapters/base.py)、[`bin/central_packages.py`](../../bin/central_packages.py)、[`bin/flow_registry.py`](../../bin/flow_registry.py)、[`bin/check_package_closure.py`](../../bin/check_package_closure.py) 及 `schemas/`，确保整包与单卡两侧均向后兼容。
- **把踩坑沉成测试，不只是加文档**：发现新的 TIDAS 结构陷阱、质量守恒漏洞或并发竞态时，优先补进确定性校验代码与 `tests/` 单元测试，并核对 [规则红线](../data/rules.md)、[质量守恒清单](../data/mass-balance-checklist.md) 与 [生命周期契约](../data/dataset-lifecycle.md)。
- **严格保持开源与本机/私有隔离**：任何 `.env`、会话文件、私有文献原件、本机运行现场（`workspace/runs/`、`workspace/sources/`）与个人工作台状态不得被纳入代码逻辑或 Git 追踪。
- **清理前核清整包调用链**：重构或清理 `bin/harness*`、`bin/dsh*`、`bin/codex*`、`bin/devin*` 前，务必显式盘点整包编排器与多模型无头适配器的调用链，严禁破坏现役整包生产链路。

### 明确禁止（Don't）
- **禁止在未达 Stage 1 全部 4 条门槛前提前大改架构或重造平台 API**。
- **禁止以“瘦身”为名删除现役整包编排器（`central_packages.py` / `harness.py` / `task_ledger/`）或跨模型无头适配器**。
- **禁止新增飞书 Flow 增量副表**（当前统一走“核心标准 Flow 预发布至 `state=100` + 本机 `overlay` + 未来平台 API”路线）。
- **禁止把特定看板或特定模型/宿主的私货耦合进通用协议或确定性门禁输出**。
- **禁止将单仓业务口径或启发式规则强推至上游通用 CLI / SDK / Skills 仓库**，亦禁止私自修改已锁定的 `.agents/skills/` 文件绕过上游真实 Bug。
- **禁止放宽默认写权限**：未经明确具名授权，任何流程改动不得让作者 Agent 跳过独立复核或自动执行非 `--dry-run` 的 `review submit` / `state=100` 发布。
