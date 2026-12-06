# 方法与经验原件

> [!NOTE]
> **文档状态**：活跃主线 ｜ **目标读者**：执行 Agent 与仓库维护者 ｜ **适用范围**：任务经验留存、单次任务宪章（`TASK_CHARTER.md`）建档、运行中摩擦记录（`FRICTION_LOG.md`）与防重踩避坑凝练 ｜ **关联入口**：[材料保管](materials.md#placement)、[开源避坑索引](pitfalls.md)、[任务宪章模板](templates/task-charter.md)、[摩擦记录模板](templates/friction-log.md)、[现行开发原则](../data/principles.md)、[演进蓝图](evolution-roadmap.md)

Agent 按当前问题选择并读取完整方法、案例和证据，判断其适用性。维护者根据实际反馈修订共享方法。查询提供文件位置、原登记和实际使用记录，不抽取正文、推导推荐资格或给任务注入必读上下文。

开工前或工具报错时速查[开源避坑索引](pitfalls.md)；本机特定问题查本地 `workspace/references/local-pitfalls.md`。共享行为和规则随 Git 交付，本机账号绑定、工具路径、增量流台账及任务账本留在忽略层。周期性规则凝练用[周度规则提案](templates/weekly-rule-proposal.md)，先区分科学口径与工程方法，再交负责人确认；不得将单次任务的偏好直接写成全局规则。

`python3 bin/context.py --task TASK_ID --query "问题"` 查询原任务及工具、资产入口。`--scope ID` 读取明确的原路线，`--asset ID --asset-version VERSION` 查原登记版本，`--method guidance:quantity-basis` 返回当前方法文件位置。已有准确路径时直接读原件。原历史目录缺失只影响依赖它的查证。

有复用价值的观察直接写在原返回或原方法文件中，说明问题、证据与用途限制；不要求 method_uses、remaining_branches 或生命周期表单。`harness_knowledge.py discover --task TASK_ID` 可查已有原文关系索引，记录按原样保留，索引不会成为准入或采用门槛。

<a id="原案例"></a>
## 复用检查方法

- 年度量来自不同设计口径时，回读来源表与数量推导，分别说明适用范围，并以同一参考量核对单位化影响。
- 使用工段代理数据时，核对代理投入、覆盖边界和正文差异，保留原复核的采用条件。回放时分别比较原件与数据载荷的 SHA-256。
- 修订交换量后，回读正文和量账，确认已更正的量进入后续计算，并把实际效果及恢复点留在原任务。

<a id="task-charter"></a>
## 任务宪章（`TASK_CHARTER.md`）留档与不定期凝练规则

单次任务中出现的新偏好、新边界或特定本机协作模式，**一律先留在当次任务运行目录，不在单次任务中顺手改写全局规则**；待积累跨任务实盘样本后，再按归属分级凝练。

### 1. 触发与留档时机

- **开工前**：当用户指令包含超出 [单兵协议](../../WORKER_PROTOCOL.md) / [天工数据开发默认原则](../data/principles.md) 默认约定的裁决偏好、自治/范围边界、特定红线清单或本机多引擎协作协议，且进入实际执行时，Agent 动手前须先在 `workspace/runs/<task_id>/TASK_CHARTER.md` 按 [任务宪章模板](templates/task-charter.md) 落盘。未走 `demand.py claim` 的专项或批处理任务，自建 `workspace/runs/<TOPIC>-YYYYMMDD/` 目录并将本单产物锚定其下；纯只读讨论或方案审阅不创建。
- **结单前**：在 `TASK_CHARTER.md` 末尾补写 3–8 行 `Post-Run Notes`（记录最顺手条款、边缘微调、工具或协作降级实录及凝练建议）。

### 2. 四类归属判定矩阵（留 `run` vs 凝练到哪）

| 约束 / 偏好类型 | 首次出现落点 | 何时触发凝练 | 凝练后的唯一去向 |
| --- | --- | --- | --- |
| **A. 任务绑定约束**（`task-only`：特定交付包表号/条数、特定 UUID 红线、一次性只读/禁建锁） | `workspace/runs/<task_id>/TASK_CHARTER.md` 第一节 | **永不凝练**（防止一次性限制误泛化） | 随任务归档至 `workspace/archive/` |
| **B. 通用数据与科学裁决偏好**（`candidate:data-principle`：如物性/换算自主定档与备查表、同义合并 vs 物性差异独立、拆流边界） | `TASK_CHARTER.md` 2.1 节 | 跨 **≥ 2–3 次**同类任务复现且无反例，经用户确认后 | 修订入 [天工数据开发默认原则](../data/principles.md)（并按需绑定 [.control/policy.json](../../.control/policy.json)），或按 `.github/ISSUE_TEMPLATE/needs-principle.yml` 上报 |
| **C. 客观可机检的硬门禁**（`candidate:gate-rule`：如字段唯一性、前驱 DAG 闭环、禁并入泛化槽） | `TASK_CHARTER.md` 2.2 节与本单验收脚本 | 经一次实盘确认属普适结构/科学硬缺陷后 | 固化进 [数据规则](../data/rules.md) 与 `bin/` 确定性门禁及 `tests/` |
| **D. 个人交互习惯与本机多引擎协作协议**（`candidate:local-workflow`：特定宿主/多模型并行分工、中文总报偏好、自治风格） | `TASK_CHARTER.md` 2.3 节 | 跑稳并经用户确认后 | 仅沉淀到本机/个人配置层（宿主个人 Rule/Skill 或 `.gitignore` 本机偏好）；**严禁写入开源通用协议或门禁输出**（守 [演进蓝图](evolution-roadmap.md)） |

### 3. 不定期凝练流程

1. 当用户发起复盘或偏好凝练时，Agent 扫描 `workspace/runs/*/TASK_CHARTER.md` 与 `workspace/archive/*/*/TASK_CHARTER.md` 中 `distill_status: pending` 的记录；
2. 汇总输出高频复现条目、跨任务冲突口径与按 A/B/C/D 分类的升级建议表；
3. 经用户确认后再按上表去向分流落盘，并将原宪章头部的 `distill_status` 更新为 `reviewed` 或 `promoted`（**保持原宪章正文与历史复盘附注原样，不篡改历史记录**）。

<a id="friction-pitfalls"></a>
## 运行中摩擦记录（`FRICTION_LOG.md`）与四级防重踩漏斗

为防止后继 Agent 在相同环境、工具或科学边缘问题上重复试错，采用 **“事中实时捕获摩擦 → 事后四级漏斗消化”** 闭环，避免只堆记录不消化的文档膨胀。

### 1. 事中实时记录（仅记高价值摩擦）

在 `workspace/runs/<task_id>/FRICTION_LOG.md` 按 [摩擦记录模板](templates/friction-log.md) 实时追加条目（不记流水账），**仅在命中以下任一条件时写入**：
1. 同一操作失败或重试 **≥ 2 次** 才绕过；
2. 因环境、工具或权限异常被迫**切换路线或降级**；
3. 遇到规范未覆盖的边缘案例，经摩擦后**形成了新判断**。

每条使用 5 字段极简格式，务必写清**已证伪的死路（别再试）**与**最终解法 / 适用边界**。

### 2. 四级防重踩漏斗（L1–L4，优先级从高到低）

| 层级 | 处理方式 | 适用哪类坑 | 核心要求与生命周期 |
| --- | --- | --- | --- |
| **L1. 代码修复 / 确定性门禁（首选）** | 修复脚本、补齐受控依赖，或写入 `bin/check_package_closure.py`、`bin/setup_local.py --doctor` 与 `tests/` | 环境依赖、脚本 Bug、可机检的 TIDAS 结构/命名/守恒陷阱 | 机械拦截、100% 防重踩；**一旦 L1 根治，必须删除对应 L3 避坑条目** |
| **L2. 触发点就地提示（JIT）** | 写入具体命令报错提示、`docs/tools/` 说明、Skill 或脚手架输出（示例：[check_links.py](../../roles/maintainer/scripts/check_links.py) 缺 `markdown_it` 报错提示） | 仅在执行特定命令/工具时才会撞上的坑 | 平时零上下文成本，撞坑瞬间直接给出可操作解法 |
| **L3. 活体避坑索引表（升级即删）** | • 开源共性坑 → [docs/workspace/pitfalls.md](pitfalls.md)<br>• 本机/特定宿主坑 → `.gitignore` 的 `workspace/references/local-pitfalls.md` | 上游暂未修的坑、外部接口边界、暂未做成代码的已知弯路 | 开工前或遇报错速查；严格按“症状 → 别试的死路 → 直接用这招 → 淘汰条件”记录 |
| **L4. 科学 / 裁决原则** | 按 `#task-charter` B 类归属晋升至 [现行开发原则](../data/principles.md) 或 [质量守恒清单](../data/mass-balance-checklist.md)（或 [数据规则](../data/rules.md)） | 经摩擦形成的可跨任务复用科学边界与裁决尺度 | 跨 ≥ 2–3 次任务验证并经用户确认后晋升 |

### 3. 合并凝练闭环

1. 用户发起复盘时，Agent 同时扫描 `workspace/runs/*/` 与 `workspace/archive/*/*/` 下 `distill_status: pending` 的 `TASK_CHARTER.md` 与 `FRICTION_LOG.md`；
2. 统一输出“偏好晋升建议表 + 摩擦分级去向表（L1–L4）+ 过时 L3 条目淘汰清单”；
3. 经用户确认后分别落盘或删除已根治的 L3 条目，并将原记录 `distill_status` 更新为 `reviewed` / `promoted`（**保持原记录正文原样**）。

