# Workbench 架构迭代方案

> [!NOTE]
> - **文档状态**：活跃主线（待实施架构迭代总案）
> - **目标读者**：仓库维护者、任务统筹与自动化实现 Agent
> - **适用范围**：`tiangong-lca-workbench` 架构调整、模块 A–E 实施与评审验收
> - **关联入口**：[演进蓝图](evolution-roadmap.md) · [工作区架构](architecture.md) · [双轨模式](work-modes.md) · [角色入口](../../roles/README.md)

> **定位**：本文是 `tiangong-lca-workbench` 架构调整与工程实施的**唯一现行方案**。全案按工程模块与依赖顺序组织，可直接用于一次性拆解实施与确定性验收。

---

## 0. 终局形态与验收目标

**飞书只维护极简的原子需求单表（`Demands`）。每台工作机按互斥分组拉取原子需求（单卡或在本机打包执行），经隔离取证、离线确定性门禁、异构只读独审与事后审计后，统一将经过完整读回核验的 `state=0` 草稿落库即结单。`Flow` 新增审核、批量送审（`0→20`）和平台退回重新入队分别作为独立的下游异步作业运行。少数维护者仅负责提供机器、账号与周报方向审阅，每周确认合入 Git 的规则提案并批准少量 `console` 批次。**

### 0.1 质量与运行目标

| 维度 | 目标 |
| --- | --- |
| **存量处理** | 飞书 open 需求与存量修订（先做机械修复 / 局部核修 / 推倒重做预分流）统一沿本架构研制并落库 `state=0` |
| **端到端隔离** | 新 demand 从就绪到落库 `state=0` 草稿全自动推进；证据缺口卡先停放，规则更新后自动重排；平台送审与退回独立异步运行 |
| **人工投入** | 常规仅需阅读周报、确认合入 Git 的规则提案、按需批复 `console` 批次 |
| **质量基线** | 硬门禁违例 0；送审后平台发布率 ≥ 95%（参考基线 99.6%） |
| **自我改进** | 每次周报从判例与审计记录自动提炼规则提案，经人工确认合入 Git，保留可追溯的新增、回滚与退役记录 |

---

## 1. 第一性原理与设计原则

1. **产品是可信的数据集，而不是“有人看过”**：可信来自三件事——可回溯的证据、独立的复核、不可绕过的底线。三者均由机制保证时，人是否在场不影响可信度。
2. **数据生产止于 `state=0`，与下游审核/发布彻底解耦**：平台审核周期由外部决定；数据生产角色认领任务并落库经读回核验的 `state=0` 草稿后即算完结，送审、发布与退回均由独立下游异步作业承接。
3. **公共接口（`Flow`）与工序实现（`Process`）分层治理**：`Flow` 是全库共享的坐标接口，由高频定时专道严审去重并固化为 `state=100`；只要所引用的 `Flow` 已审定为 `state=100`，下游 `Process` 之间即可无阻塞并行做到 `state=0`。
4. **飞书极简单表，包归运行者本地**：分布式协调层只承载原子需求；“数据包 / 任务包”与共享决策单是运行者本机的批量组织方式。
5. **按 Role 物理隔离 TianGong 账号**：不同职责绑定对应的 TianGong 账号与权限范围，用服务端权限隔离兜底客户端约束。
6. **核心上下文为人可读、团队高频对齐维护**：根目录 `AGENTS.md` 极简化，只做角色路由；数据红线由涉写角色按需加载；`GLOSSARY.md` 与 `roles/` 使用平实无黑话的自然语言。
7. **硬门禁写进代码，规则演进“AI 提炼、人审进 Git”**：永不阻塞（停放 / 提 Issue），度量与熔断由确定性脚本计算。

| # | 设计原则 | 对应章节 |
| --- | --- | --- |
| P1 | 硬门禁写进代码，判断交给 AI | §3、§4 |
| P2 | 生产止于 `state=0`；`Flow` 专道审核、批量送审与退回同步独立异步运行 | §5、§7 |
| P3 | 算写分离：子任务不碰远端，仅写入管道绑定快照落库 | §6、§7 |
| P4 | 按 Role 绑定独立 TianGong 账号 + 异构独立复核/审计 | §3、§4、§6.2 |
| P5 | 飞书极简单表 + 本机打包 + 中心辐射薄执行内核（`run_attempt`） | §2.2、§6.1 |
| P6 | 规则数据化进 Git：AI 每周提炼提案，人审合入 | §8 |
| P7 | 上下文与代码边界由仓库门禁守护 | §10、§11 |

---

## 2. 目标架构

### 2.1 五层解耦架构

```mermaid
flowchart TD
    subgraph G["① 治理与规范层 L0/L1 (Git 追踪)"]
        POL["policy.json 硬开关"]
        AP["autopilot.json: 轮次超时、熔断阈值与全局急停"]
        RULES["Git 声明式规则包与 steering.md"]
    end

    subgraph C["② 外部协调层 (原子任务池)"]
        FS["飞书 Demands 单表 (含静态分组列)"]
        TG["天工平台 (state 0 / 20 / 100)"]
        GH["GitHub Issues 与周报"]
    end

    subgraph P["③ 本机生产调度层 (包归本地)"]
        SCH["本机调度守护进程 (按互斥分片拉卡/本机打包)"]
        PLAN["本地包规划 (按需产出共享决策单)"]
        KER["薄执行内核 run_attempt (codex/gemini/dsh)"]
        GATE["离线确定性门禁 + 异步质量旁路"]
        REV["异构只读独审"]
    end

    subgraph W["④ 写入与事后审计层 (仅写 state=0)"]
        PERS["写入管道 (state=0 + 完整读回 + 步骤效果记录)"]
        AUD["事后异步审计员 (抽检 >=10% + 高风险回原件)"]
        MET["确定性度量与局部/全局熔断"]
    end

    subgraph D["⑤ 下游独立异步作业 (与生产任务解耦)"]
        FLW["定时 Flow 新增审核角色 (去重/规范 -> 优先 st=100)"]
        SUB["独立批量送审作业 (按依赖顺序 + st=20 水位背压 0->20)"]
        REJ["平台退回同步作业 (退回 st=0 -> 写回看板重新入队)"]
        CON["data-console (st=100 清理, 仅人类授权执行)"]
    end

    FS --> SCH --> PLAN --> KER
    SCH --> KER
    RULES --> KER
    RULES --> REV
    KER --> GATE --> REV
    REV -->|PASS| PERS --> TG
    REV -->|证据缺口/分歧| PARK["本地停放/提 Issue"]
    PERS --> FS
    PERS --> AUD --> MET
    AUD -->|不合格| REJ
    TG --> FLW --> TG
    TG --> SUB --> TG
    TG --> REJ --> FS
    AUD --> CUR["周报与规则提案提炼"] --> GH --> USER(["用户: 读周报并拍板"])
    USER -->|确认规则进 Git| RULES
    USER -->|批准清理批次| CON --> TG
    POL --> PERS
    AP --> SCH
```

### 2.2 飞书原子单表与本地打包模型

1. **飞书层只保留原子需求（`Demands` 单表）**：
   - 仅记录单条需求目标、依赖占位、静态分组标签（`domain`、`work_bundle`、`build_wave`、`scc_id`）、认领人/租约与结果状态（`open` / `claimed` / `draft_for_review` / `blocked` / `abandoned`）。
   - 管理侧按静态分组列使用飞书多维表格自带的分组视图与仪表盘实时聚合产业链或消费场景进度。
2. **“数据包 / 任务包”纯属运行者本地概念**：
   - **工作单元（unit）**：一张原子需求卡，是唯一的执行与落库粒度。
   - **本地包（package）**：运行者本机批量认领一组关联需求，在本地目录为其生成一份**共享决策单**（公用底座锚定流、联产分配口径、系统边界），之后包内各单元均走相同的 `run_attempt` 并行执行，独审与写入管道均校验其与共享决策单的一致性。
3. **跨机协同与边界保障**：
   - **防耦合组劈裂**：多机按互斥的静态分组/泳道分片认领；批量认领前先只读检查，若同一强连通组（`scc_id`）已有部分被其他机器认领，整组跳过。
   - **全库共享 vs 包内协同**：全库共用的基础公用工程与公共 `Flow` 通过 `flow_reviewer` 专道审定固化为 `state=100` 及 Git 规则统一管理；本地共享决策单仅负责本包内部的边界拆分与局部协同。
   - **罕见换机处理**：普通原子卡租约过期后直接重领；极少数依赖共享决策的耦合包若需中途换机，将简明决策摘要附于对应卡片备注即可。
   - **既有整包编排代码处置**：`harness.py`、`task_ledger/`、`dsh_*`、`devin_*`、`native_hosts/` 保留代码，退出主路径。

---

## 3. L0 硬门禁

**原则**：只将机器可确定的底线写入 L0；需要科学权衡与判断的事项交由 AI 或人工评审。

| # | 门禁 | 执行点 | 实现要求 |
| --- | --- | --- | --- |
| H1 | 入库边界：只收研究边界内、有透明实物输入输出的单元过程；地域如实；严禁 ELCD、收费商业库、仅单指标汇总文献 | `policy.data_admission` + 离线门禁 + 写前校验 | 接入统一路径 |
| H2 | EF 3.1 受保护对象只读；严禁修改基本流与 LCIA 因子 | `policy.json` + `check_package_closure.py` | 保持并覆盖全路径 |
| H3 | 角色与平台写边界：生产角色只能写本人 `state=0` 草稿；`flow_reviewer` 与 `batch_submitter` 使用各自独立授权账号；`state=100` 发布、删除与原位改写仅限平台审核或人类管理员 | `policy.json` + **按 Role 绑定 TianGong 账号** + 写入管道 | 升级账号权限绑定与生产收口边界 |
| H4 | 写入完整性：写后必须完整读回；效果未知进 `pending_reconcile` 禁止重放；对象级 `target_lock` 单写者；写请求从签署快照构造 | 写入管道 | 修复 S1–S8（§7.1） |
| H5 | 每张落库卡必须持有由异构模型完成、只读、绑定 `snapshot_sha256` 的独审 `PASS`，且确定性门禁全绿 | 写前校验 | 写入前置强制校验 |
| H6 | TIDAS 卫生：净新建初始版本 `01.01.000`、`en` 禁中文、四段名对称、`generalComment` ≤ 500 字等 | `check_package_closure.py` / `content_hygiene.py` | 保持并覆盖全路径 |
| H7 | 凭据隔离：按 Role 注入单一账号 Session、环境变量白名单、专用 `CODEX_HOME`；原始文献与凭据不进 Git 与公开 Issue | `env_run.py` + 执行内核 + 脱敏器 | 升级支持 Role 账号映射 |
| H8 | 元门禁：运行期校验 L0 文件、度量脚本与门禁代码 SHA-256，AI 不可修改 L0 与门禁代码 | 启动校验 + 路径/分支保护 | 启动自检拦截 |
| H9 | 防空转与熔断保护：单卡最大轮次/超时上限、局部熔断（按泳道/包/算力池统计一次通过率与审计不合格率越界即暂停）及全局急停开关（红线违例触发） | `autopilot.json` + 确定性熔断器 | 确定性脚本计算 |
| H10 | 仓库上下文与目录门禁：`root-agent-budget`（根 `AGENTS.md` ≤ 2,000 字节）、`role-page-budget`、`undocumented-bin-entry`、`no-new-stub`、`role-target-missing` | `bin/repository.py check` | 纳入 `make check` |

---

## 4. 角色分工、TianGong 账号绑定与决策机制

### 4.1 全工作身份统一收口 `roles/` 与账号绑定

将全部工作身份统一收归 `roles/README.md` 索引（包括初始化向导、单卡与本地包数据作者、基础设施维护者以及全部自治/异步角色），按 `Role` 映射到 `.control/accounts.local.json` 中的 TianGong 账号池；`bin/env_run.py` 与 `bin/launch.py` 按 `--role` 仅注入该角色对应的单一账号凭据（单人轻量场景下多个角色可显式映射回同一账号保持向后兼容）：

| 角色 ID | 职责定位 | 绑定的 TianGong 账号权限 | 运行方式 |
| --- | --- | --- | --- |
| **`onboarding`** | 新机器本机初始化、环境体检与配置指引（`setup_local.py`） | 无远端写需求（仅只读 `whoami` 验证） | 交互式引导 |
| **`author`** | 取证、算账、`Process`/`Source`/候选 `Flow` 制作与返修（覆盖单卡生产、多机泳道与本地包单元） | **普通编辑账号**（仅允许读写本人 `state=0` 草稿，无送审/发布权） | 并发池 `run_attempt` |
| **`reviewer` / `auditor`** | 异构只读科学复核（绑快照）；事后随机抽检 ≥10% + 高风险卡回原件核对 | **只读账号 / 零写 Session**（物理上无法调用任何远端写入） | 并发只读 / 异步抽检 |
| **`arbiter_planner`** | 本地打包时产共享决策单；仅介入独审未通过 / 达到返修上限 / 高影响分歧 | 只读账号（决策写入本地日志，不直接写库） | 按需触发 |
| **`flow_reviewer`** | **高频定时专道**处理净新建 `Flow`：全库查重、单位/`CPC`/双语/`flow_tool` 复核；通过则优先送审推至 `state=100`，重复则退回指明复用 UUID | **专用 Flow 审核/送审账号**（与作者账号隔离） | 独立定时作业 |
| **`batch_submitter`** | 扫描通过审计的 `state=0` 草稿，按依赖顺序（上游优先）与平台 `state=20` 在审积压水位批量执行 `0→20` | **专用批量送审账号**（与作者账号隔离） | 独立定时/按需批作业 |
| **`console_operator`** | 执行历史 `state=100` 改指、合并、物理删除等后台清理 | **仅限人类持有的管理员账号**（不接入自动化配置） | 周报批准后人工执行 |
| **`maintainer`** | 维护共享代码、门禁、脚本与工作区结构，排查并修复工程故障 | 按需只读/本地测试（不参与日常数据生产） | 工程维护会话 |

`.control/accounts.local.json` 目标结构示例：

```json
{
  "project_ref": "<supabase-project-ref>",
  "accounts": {
    "author_bot": {
      "user_id": "<author-uuid>",
      "session_env": "DATA_AUTHOR_SESSION_FILE"
    },
    "readonly_viewer": {
      "user_id": "<viewer-uuid>",
      "session_env": "DATA_READONLY_SESSION_FILE"
    },
    "flow_steward": {
      "user_id": "<flow-steward-uuid>",
      "session_env": "DATA_FLOW_REVIEWER_SESSION_FILE"
    },
    "submit_operator": {
      "user_id": "<submitter-uuid>",
      "session_env": "DATA_SUBMITTER_SESSION_FILE"
    }
  },
  "role_bindings": {
    "author": "author_bot",
    "reviewer": "readonly_viewer",
    "auditor": "readonly_viewer",
    "arbiter_planner": "readonly_viewer",
    "flow_reviewer": "flow_steward",
    "batch_submitter": "submit_operator"
  }
}
```

### 4.2 决策、直通与校验机制

- **绿灯直通（Fast Path）**：确定性门禁全绿 + 异构只读独审 `PASS` 直接进入 `state=0` 写入管道；仅当独审打回达到返修上限（≤3 轮）、存在证据缺口或共享决策分歧时，才进入 `arbiter_planner` 仲裁/合议（双模型一致即采纳，出现分歧再引入第三视角裁决，并仅停放有争议的子链）。
- **缺口求解阶梯**：文献不足时按“扩大中文标准/环评来源 → 检索开放海外学术/技术报告并如实标注真实地域 → 停放为 `parked_gap` 并记录缺口类型”逐级处理，严禁编造或非 `CN` 假闭合为 `CN`。
- **存量修订预分流**：存量修订任务在开工前先跑确定性预分流，拆分为 **机械修补（双语/引用/元数据，不重做原实物清单）**、**保留原文献局部核修**、**推倒重做** 三类，避免浪费算力或误丢原本基于一手数据的有效清单。
- **冷启动金标验证**：历史金标集（`107` 草稿、`280/281` 发布、`116` blocked）中正样本占比高，仲裁/独审接管门槛拆分为 **正样本通过率 ≥ 85% + 负样本（历史 blocked / 退修 / 注入坏卡）拦截 Recall ≥ 90%**。
- **独立性保证**：`author`、`reviewer`、`auditor` 使用不同模型家族（如 Codex 系列与 Gemini 系列错开搭配；若接入第三家模型则实现严格三方异构）。周报统计数字与熔断全部由确定性脚本计算。

---

## 5. 解耦后的双状态机

生产任务与下游审核作业拆为两张互不阻塞的状态机，仅通过 `state=0` 草稿与看板状态衔接：

### 5.1 数据生产任务状态机（止于 `state=0`）

```mermaid
stateDiagram-v2
    [*] --> open
    open --> claimed: 按互斥分片认领 (含防劈裂检查)
    claimed --> planning: 本机打包且尚无共享决策单
    planning --> authoring: 本地共享决策单就绪
    claimed --> authoring: 常规单卡直接动工
    authoring --> reviewing: 候选 + 离线门禁全绿
    authoring --> parked_gap: 文献/证据缺口 (本机停放, 飞书标 blocked)
    reviewing --> persisted: 异构独审 PASS (绿灯直通)
    reviewing --> revising: 独审 REVISE (<=3 轮)
    revising --> reviewing
    reviewing --> arbitrating: 超轮次 / 重大分歧
    arbitrating --> persisted: 仲裁采纳
    arbitrating --> deferred: 仍存分歧 (记判例/提 Issue)
    persisted --> draft_for_review: 写 state=0 + 完整读回 (写入管道)
    draft_for_review --> [*]: 生产任务结单 (回写飞书)
    persisted --> pending_reconcile: 写入效果未知/部分成功 (禁释放)
    pending_reconcile --> draft_for_review: 按原请求查证恢复
    parked_gap --> open: Git 规则或检索策略更新后重排
    deferred --> open: 新判例合入 Git 后重排
```

> **事后抽检审计**：在 `draft_for_review` 后由 `auditor` 异步抽检（≥10% 随机 + 全部高风险卡）；若不合格，撤除该草稿的可送审标记、计入对应泳道/算力池局部熔断，并在飞书重新入队返修。

### 5.2 下游独立异步作业（与生产并行，不互锁）

```mermaid
stateDiagram-v2
    state "1. Flow 新增审核专道 (定时高频)" as F {
        [*] --> flow_pending
        flow_pending --> flow_st100: 去重/单位/CPC/门禁通过 -> 优先推 st=100
        flow_pending --> flow_reuse: 库内已有等价流 -> 指明复用 UUID
    }

    state "2. 批量送审作业 (定时/按需)" as S {
        [*] --> ready_st0: 已审计通过的 state=0 草稿
        ready_st0 --> submitted_st20: 上游优先排序 + st=20 积压未超水位 -> 0->20
        submitted_st20 --> platform_st100: 平台专家审核发布
        submitted_st20 --> returned_st0: 平台退回至 state=0
    }

    state "3. 退回同步作业" as R {
        returned_st0 --> requeued_open: 附退回意见写回飞书 -> 下次生产任务接手
    }
```

---

## 6. 生产层

### 6.1 薄执行内核（支持多引擎与双运行模式）

```python
# bin/agent_execution/（内部包；bin/ 顶层不新增非入口模块）
run_attempt(spec: AttemptSpec) -> AttemptResult
# spec 字段: task_id, role(author|reviewer|auditor|arbiter_planner|flow_reviewer|screen),
#            engine(codex|gemini|dsh), pool, prompt, input_manifest(sha256),
#            output_schema, timeout_s, resume_from?
```

```text
workspace/runs/<id>/
  input/                 冻结输入与本地共享决策单引用
  work/                  作者唯一可写目录（严禁写仓库根目录）
  snapshots/<sha>/       签署快照：独审、审计、写入均从此只读读取
  attempts/<n>/{prompt.txt, events.jsonl, stderr.txt, answer.json, status.json}
  evidence-anchors.json  原件哈希、页码、表头、分母原句、边界原句与换算链
  SUMMARY.json           一卡一行结构化摘要（缺项记 not_run，不算绿）
```

内核吸收 [`tiangong-lca/utilities` 中 `common_sense_review`](https://github.com/tiangong-lca/utilities/tree/main/src/lcia_auditor/common_sense_review) 的四项工程实践，并扩展数据生产双模式：
1. **原子记录与隔离目录**：独立 `attempts/<n>/` 目录 + 父进程原子写 `status.json`（记录引擎、模型、档位与输入/提示词/回复三重 SHA-256）；
2. **“执行捕获”与“离线验真汇总”解耦**：执行层只稳稳捕获原始输出与事件流，汇总层核哈希与校验输出，产出机器可读 `SUMMARY.json` 与人一眼可读的 `results.md` 汇总面板；
3. **`prepare` 紧凑投影 + `field-map` JSON Pointer 映射**：降低审阅与抽检 token 消耗并防止字段幻觉；
4. **双运行模式支持**：既支持无人值守直通至 `state=0` 写入管道，也支持 `--review-first` 模式（并发执行完离线门禁后停在汇总面板，交由主 Session 异常驱动抽查拍板后再批量调用写入管道）。

**Codex CLI 实测写法（v0.171）**：
- 使用专用 `CODEX_HOME` + `--ignore-user-config`，显式传 `-m` 与 `-c`；
- 每个禁用项单独写一个 `--disable`（`hooks`, `plugins`, `apps`, `computer_use`, `browser_use`, `multi_agent`, `multi_agent_v2`），不合并逗号；
- 开启检索用 `-c web_search=...`；作者使用 `-s workspace-write -C <work>`；独审与审计使用 `-s read-only --ephemeral -C <snapshot>`；
- 统一加 `--output-schema`、`--json`、`-o`；返修用 `exec <参数> resume <thread>`（参数位于 `exec` 与 `resume` 之间）。

### 6.2 算力池、多引擎与路由

| 池 | 引擎 / 认证 | 主要角色 | 约束与保护 |
| --- | --- | --- | --- |
| `codex-sub` | Codex / 个人 ChatGPT 订阅（独立 `CODEX_HOME`） | 主力作者 | 429 冷却切换其他池；单卡轮次/超时上限 |
| `gemini-ag` | Gemini / 个人 Antigravity（会话内 `run_workflow`，无头 `ConversationService`） | 作者、异构独审、审计 | 单账号 8 槽 |
| `dsh-pool` | DSH 无头引擎（按配置启用） | 备选异构作者 / 独审 / 审计 | 按本机账号并发槽位限制 |
| `codex-grant` | Codex / 月度 `$200` 限时额度 API key（独立 `CODEX_HOME`） | 补位、返修 | 平台月度封顶用完即停；单卡轮次/超时与连续失败熔断防空转；并发受组织 TPM 限制 |
| `openai-batch` | Batch API（同一 grant 额度半价） | 异步常识体检、双语体检 | 24 小时异步返回，不阻塞主线 |

- 路由顺序：按角色筛选允许的池 → 检查可用槽位与冷却状态 → 派发；从事件流 `turn.completed.usage` 统计消耗供周报观测。每人只使用自己的账号，不跨人共享订阅。

### 6.3 质量旁路与 SDK 构造器（与主线并行解耦）

1. **证据锚点契约（`evidence-anchors.json`）**：记录原件 SHA-256、页码、表头、分母原句、边界原句与换算链，供独审与审计员回到 `sources/` 原件核对（防止紧上下文预算下产生自洽假账；审计员在缺锚点时直接回查 `evidence-notes.md` 与 `sources/` 原件）。
2. **轻量常识体检（Batch API）**：基于 `common_sense_review` 的 `prepare` + `prompt`（聚焦 >50% 重大偏差的 `P0`/`P1` 筛查）+ `summarize`，放开仅限 `state_code == 100` 限制，作为异步旁路体检扫查草稿与存量。
3. **本地轻量 LCIA 数量级体检**：使用 EF 3.1 本地因子做直接表征，标注 `direct_only`、覆盖率，同口径样本不足时标 `insufficient_benchmark`；完整 Model 走 CLI 本地引擎；输出至旁路报告与 `SUMMARY.json`，不改变既有确定性门禁契约。
4. **`Process` / `Source` SDK 构造器**：沿用 `flow_tool.py` 接法，基于 `@tiangong-lca/tidas-sdk`（`createProcess` / `createSource`）提供 `build_dataset(spec)`；删减旧正则检查规则前先验证新构造器等价覆盖。

### 6.4 非模型瓶颈应对

| 瓶颈 | 处理方式 |
| --- | --- |
| **写库锁约 45 秒/张** | 锁从账号级细化为对象级 `target_lock`；只读校验移到锁外；多台机器各自使用本地账号天然并行 |
| **飞书频控** | 每台机器仅由单个调度进程访问飞书，合并批次读写；原子单表结构大幅降低表操作频次 |
| **PDF 获取** | 为作者提供受控、无项目凭据的只读白名单下载器（限 `http/https`、限 PDF/HTML 与体积上限、仅落 `work/sources/`），或由调度器按白名单预取，避免单卡频繁中断 |
| **依赖顺序** | 净新建 `Flow` 经高频 `flow_reviewer` 专道先推 `state=100`；下游 `Process` 引用锁定 `Flow` 后全量并行做到 `state=0` |

---

## 7. 写入层与下游批送审作业

### 7.1 写入底座缺陷修复（S1–S8）

| # | 缺陷 | 修复 |
| --- | --- | --- |
| S1 | 写入效果未知或部分写入后仍尝试释放卡片 | 逐步骤记录效果（`source → flow → readback → register → process → readback → validate → close`）；未查清进入 `pending_reconcile`，禁止释放 |
| S2 | 独审 `PASS` 未绑定具体候选 | verdict 强制绑定 `snapshot_sha256`；写请求从同一份快照构造 |
| S3 | Codex 作者可写范围为仓库根目录 | `cwd` 绑定 `work/`，配合环境变量白名单 |
| S4 | 子进程继承用户全局配置与仓库 Hook | 专用 `CODEX_HOME` + `--ignore-user-config` + 逐项 `--disable` |
| S5 | 判完可能读到旧 `OUTCOME` | 只采信本次 `claim` 产出且 `board_confirmed: true` 的回执 |
| S6 | 整包/管辖授权校验晚于远端写入 | 管辖校验与角色授权检查前移至写入前 |
| S7 | 写库锁不是按对象加的 | 采用对象级 `target_lock` 并规定全局加锁顺序 |
| S8 | 心跳在模型退出即停 | 心跳持续覆盖至完整读回完成，并检查返回值 |

### 7.2 统一写入管道与独立批送审

- **生产写入管道**：`persist_drafts(plan, authority, journal)` 统一承接单卡与本地包单元的 `state=0` 落库与完整读回，之后生产任务结单。
- **独立批量送审作业（`batch_submit`）**：
  - 使用 `batch_submitter` 专用账号定时或按需执行；
  - 筛选满足“已落 `state=0` + 通过事后审计 + 无 `pending_reconcile` + 所引 `Flow` 均已 `state=100`”的草稿；
  - **按 DAG 拓扑序**（上游过程先于下游过程）推送 `0→20` 并读回受理单号；当平台 `state=20` 在审积压超过预设水位时自动暂停推新，待平台消化后再续。

---

## 8. 规则演进与人机闭环

- **基本模式**：AI 负责从运行记录中发现共性并起草规则提案，人类负责人在每周周报评审时拍板合入 Git 追踪的声明式规则文件（包含提示词条款、检索策略、代理口径、阈值及 JSON Pointer/正则检查）。
- **周度闭环**：
  1. **确定性汇总 + 提案提炼**：周报脚本统计返修热点、阻塞原因与审计不合格项，由 AI 汇总 Top 规则/判例提案（附触发样本和建议改动，明确区分“工程检索技巧”与“LCA 科学口径”）。
  2. **人审进 Git**：负责人审阅确认后合入 `.control/rules/` 并提交 Git，各机器通过 `git pull` 同步；天然具备 `git diff` 审计与 `git revert` 回滚能力。
  3. **需要改代码的规则**：生成 `pitfall-or-gate-fix` Issue，由维护者落入确定性门禁与单元测试。
  4. **停放卡自动重排**：规则合入后，匹配新规则或新检索策略的 `parked_gap` / `deferred` 卡片自动重新入队。

---

## 9. 用户的三个接口与结构化交接契约

### 9.1 用户接口

| 接口 | 内容 | 频率 |
| --- | --- | --- |
| **周报**（GitHub Issue `Autopilot Weekly YYYY-WW` + 飞书推送） | 生产/送审/平台发布漏斗数字（确定性脚本生成）、抽检审计结果、AI 提炼的规则提案（待人确认进 Git）、需人类批准的 `console` 批次、随机 5 张卡原件链接供抽查 | 每周 |
| **GitHub Issue** | `pitfall-or-gate-fix` / `system-optimization` / `needs-principle` / `needs-console`（按指纹去重、脱敏、限流，修复后以指标验证关闭） | 随时，不阻塞 |
| **`steering.md`** | 用自然语言声明优先产业链、禁用口径、存量修订排序权重（纳入 Git，优先级高于普通声明式规则） | 随时 |

### 9.2 关键交接产物与结构化模板

在对应工作流 `reply-templates/` 与 `schemas/` 下统一固化以下交接契约，确保人读可读懂、程序可校验：
- **生产执行汇总**：`SUMMARY.json` + 人类可读 `results.md` 汇总面板（按状态与门禁指标一目了然）；
- **只读独审裁决**：`review-verdict.schema.json`（严格二分 `Blocking`/`Advisory`，绑定 `snapshot_sha256`）+ 分支指导模板；
- **阻塞与证据缺口**：结构化停放报告（写明已核范围、缺口原因与重新入队条件）；
- **平台清理交接**：`console` 交接信封（含稳定 `handoff_id` 与逐件回执）；
- **规则提案**：结构化周报规则提案模板（触发样本、影响范围、建议动作）。

---

## 10. 上下文分层、目录边界与资产处置

### 10.1 上下文与代码结构整理清单

1. **根目录 `AGENTS.md` 极简化**：压至 ≤ 2,000 字节，只写项目定位、唯一前提（“未先从 `roles/README.md` 定位角色并读完必读文档前，不执行任何修改或远端写入”）与角色入口链接；数据修改红线归入 `docs/data/rules.md` 与 `docs/data/authority.md`，只由涉写角色显式声明为前置必读。
2. **统一 `roles/` 体系并拆分长文档**：补齐 `onboarding`、`author`（收编原单卡 `WORKER_PROTOCOL.md` 路线）、`flow_reviewer`、`batch_submitter`、`arbiter_planner` 等完整角色页；将 `roles/task-lead.md` 等超长文件按“日常核心职责 + 按场景展开子文档”拆目录，用直白自然语言重写并清除压缩黑话。
3. **重写 `GLOSSARY.md`**：参照 [Domain Modeling (`SKILL.md`)](https://github.com/mattpocock/skills/blob/main/skills/engineering/domain-modeling/SKILL.md) 与 [`GLOSSARY-FORMAT.md`](https://github.com/mattpocock/skills/blob/main/skills/engineering/domain-modeling/GLOSSARY-FORMAT.md)，剥离 CLI 命令与脚本实现细节，按“委派与职责 / 科学对象与量账 / 复核与交付 / 并发与恢复”四组编写，一词一条并在定义内加粗互引，显式标注 `_Avoid_` 词表，删除失效引用 `research/terminology-20261007.md`。
4. **清理跳转存根**：核查并替换全库（含跨仓引用核对）入站链接后，删除根目录 `CONTEXT.md`、`LOCAL_TOOLS.md`、`NAVIGATION.md` 及 `roles/` 下 `DATA-RULES.md`、`WORKFLOW.md`、`SYSTEM-PLANNING.md`、`CANDIDATE-PREPARATION.md`、`BUSINESS-FLOW.md`、`coordinator.md`。
5. **`bin/` 分层与门禁守卫**：`bin/` 顶层仅保留极薄的公开 CLI 命令入口壳（保持现有调用路径兼容）；跨角色内部实现收进规范包目录（如 `bin/agent_execution/`、`bin/workbench_core/` 等按领域分包，逐步消除平铺与 `sys.path.insert`）；单一角色零耦合工具归 `roles/<role>/scripts/`。在 `bin/repository.py check` 中启用 `root-agent-budget`、`role-page-budget`、`undocumented-bin-entry`、`no-new-stub`、`role-target-missing`。

### 10.2 现有代码资产处置

| 资产 | 处置 |
| --- | --- |
| `check_package_closure.py`、`dataset_checks/`、`flow_tool.py`、`flow_registry.py` | 保留，作为确定性门禁核心 |
| `persist_card.py` | 修复 S1–S8 后保留，演进为统一 `state=0` 写入管道 |
| `demand.py` + 飞书适配器、`lane_router.py`、`concurrency_guard.py` | 保留并聚焦为“原子单表 + 互斥分片/防劈裂认领”调度底座 |
| `worker_loop.py` / `antigravity_workflow.py` | 复用同一薄内核 `run_attempt` 与 `SUMMARY` 契约 |
| `harness.py`、`task_ledger/`、`dsh_*`、`devin_*`、`native_hosts/` | 保留代码，退出主路径 |

---

## 11. 实施工作模块与验收清单（按依赖顺序）

按模块依赖顺序成套实施，并逐项跑通确定性验证：

| 模块 | 实施内容 | 验收标准 |
| --- | --- | --- |
| **模块 A：安全底座与 Role 账号体系** | 修复写入底座 S1–S8；落地 H5、H7、H8（本地 SHA-256 校验）、H9（轮次超时 + 局部/全局熔断 + 急停）；升级 `.control/accounts.local.json`、`env_run.py`、`launch.py` 支持 **Role → TianGong 账号映射**；修订 `policy.json` | 每条 L0 至少有一项隔离单测由红变绿；Role 隔离测试通过；`make check` 与 `make test-harness` 全绿 |
| **模块 B：上下文分层与目录规范** | 根 `AGENTS.md` 压至 ≤ 2,000 字节极简路由；数据红线收口 `docs/data/`；统一 `roles/` 体系并拆分重写长角色页；按 `GLOSSARY-FORMAT.md` 重写 `GLOSSARY.md`；补齐交接模板与 Schema；清理所有旧跳转存根；整理 `bin/` 入口薄壳与内部包结构；在 `bin/repository.py check` 上线 H10 五项结构门禁 | `make check`、`roles/maintainer/scripts/check_links.py` 与全部结构门禁全绿 |
| **模块 C：薄执行内核与多引擎池** | 实现 `bin/agent_execution/`（`run_attempt`、多引擎 `codex/gemini/dsh`、`attempts/<n>/` 隔离、原子 `status.json`、`prepare/field-map` 投影、`--review-first` 双模式与 `SUMMARY.json` + `results.md`）；接入多算力池路由；实现绿灯直通 `state=0` 写入管道；补受控白名单只读 PDF 下载器；完成金标正/负样本标定 | 金标正样本通过率 ≥ 85% 且负样本拦截 Recall ≥ 90%；试点一次通过率 ≥ 70%；零串目录、零撞单 |
| **模块 D：本地打包、调度与下游异步作业** | 实现本机调度守护进程（止于 `state=0`）与本机打包器/共享决策单（飞书单表防劈裂认领）；实现事后异步审计员与按泳道/池局部熔断；上线独立定时 **`flow_reviewer` 专道**、**`batch_submit` 批送审**（DAG 拓扑序 + `state=20` 水位背压）与**退回同步作业**；实现存量 2,722 条预分流器 | 模拟并发认领零耦合组劈裂；`Flow` 专道与 `batch_submit` 端到端集成测试通过；生产端零 `0→20` 越权调用 |
| **模块 E：周报闭环与异步质量旁路** | 上线周报确定性统计 + AI 规则提案提炼 + Git 规则合入触发停放卡重排；上线 `evidence-anchors.json`、Batch API 常识体检、EF 3.1 本地 LCIA 数量级体检、`Process` / `Source` SDK 构造器（`build_dataset(spec)`） | 规则 Git 回滚测试通过；SDK 构造器对既有 `content_hygiene` 规则达成等价覆盖；旁路体检不破坏既有确定性门禁契约 |
