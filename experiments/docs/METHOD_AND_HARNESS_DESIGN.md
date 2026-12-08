# Method & Experimental Matrix Design（`fpddmw` 离线状态门禁适配与 `Tier 1–3` 收束协议）

> [!NOTE]
> 本文档定义受测方法 **`StateGatedWorkbench`** 的工程来源、**`Production-derived, scientifically faithful offline adaptation`**（源于真实生产工作台、完整保留核心科学机制的离线适配）边界、五分类规则语义审计、公平中立底座切分、三档实验优先级、`N=12` 预注册统计策略与闭合算力账本。
> 本设计严格服从 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md) 的 **Problem-first** 原则：不预设自身系统必然胜出，亦不允许简化为玩具 Python 模拟器；所有参评方法通过统一不可变镜像 + APFS CoW 隔离沙盒接受独立 `Q–C–E` 评测。

---

## 1. 源码基线、学术定位与可复现冻结契约

- **源码基线与严谨措辞**：源码与核心科学机制锚定 `fpddmw` 实验主干分支（`feat/fpddmw-main-rsi-and-gates @ 2b37d62` 及其工作区 PR 科学境界/检查反哺改动；明确**弃用** `origin/main` PR #18 的 14 角色管线，亦**废除**玩具 `ToolBroker` 模拟器）。因离线实验引入了统一 `[Page N]` 全文预解析、审稿轮次上限 `max_review_rounds = 2`、阶段内并发与本地事务提交等受控运行协议，论文统一严谨表述为 **`Production-derived, scientifically faithful offline adaptation`**（内部工程仍按最高科学保真度移植，正式冻结时必须生成包含全部合入改动的完整 **Git Commit SHA、依赖锁文件、`17+2` Skills 清单与逐文件 SHA-256 摘要**，绝不以“旧 commit + 未提交工作区补丁”跑正式实验）。
- **核心研究机制（不以组件数量或三角色本身标榜原创）**：不主张“三角色比十四角色好”，而是检验科学数据库持续演化的核心命题——*Agent 能否在保留自主建模自由度的前提下，通过跨单元边界协调、独立上下文只读审查与状态依从提交约束，降低错误科学资产沿依赖链的累积与传播？*

```text
Stage Goal G_t + 不可变全库 CoW 隔离实例 D_{t-1}（不裁邻域、5,850+ 真实背景过程）与 E_t
   │
   ▼  [1] Task Lead（roles/task-lead.md · FileDemandAdapter 边界统筹，禁替工手搓）
       • 科学核查优先于机械补缺：区分独立覆盖 (= required_scope) vs 耦合链 (≥ required_scope)
       • 锁定跨单元共享流与边界约束；单卡或纯拒建目标直接简派或结构化拒建
   │
   ▼  [2] Data Author（bin/worker.py · roles/data.md · 原生宿主 + 17 共享科研 Skills）
       • 自主检索全量 D_{t-1} 与 E_t [Page N]，自主决策建模粒度与四态溯源
       • 本地调用已清洗去个案的通用科学检查器、`@tiangong-lca/cli` 与闭合试算
       • 自认为成熟后主动发起 `request_review`
          │
          ▼  [3] Independent Scientific Reviewer（OS Seatbelt 只读沙盒 · 直接访问全量 E_t / D_{t-1}）
              • macOS `sandbox-exec` 强制禁止 `file-write*`（不依赖 chmod 0o400）
              • 允许获取作者在数据集中的正常建模说明与科学依据，但物理隔离不可访问的模型内部思考长链，并赋予 Reviewer 直接全库/全文核查权
              • 返回结构化 `blocking_findings / advisory_notes` 与三维状态校验根
          ▲
       • Author 仅针对 `blocking_findings` 修订（最多 `max_review_rounds = 2` 轮），改后重审；
       • 第 2 轮仍未消清阻塞项严禁偷渡入库或伪报不可识别，统一终结为 `unresolved_gate_blocked / budget_exhausted`
   │
   ▼  [4] State-Dependent Transactional Commit（staging + SQLite WAL 原子提交）
       • 扩展绑定校验哈希：H_t = Hash(ΔD_t, S_t, E_t)
         （ΔD_t = 候选变更；S_t = 候选实际引用的库内依赖对象精确版本；E_t = 审核依据快照）
       • 排他写锁下核验 ClosurePass ∧ ReviewPass ∧ H_t 与实时依赖 S_t 未发生并发偏移
       • 通过后原子合入本地 TIDAS 存储并同事务更新 FTS5 索引（提交原生产物，不要求私有标签）
```

- **系统工程约束与科学有效性分离声明**：工作台内部门禁仅保证“未通过规定闭合检查与独立只读审稿的产物**不能通过该入库闸门**”；**它并不能自动保证入库产物的科学真值正确性**（Reviewer 与 Author 仍可能犯同类学科错）。一切参评方法的最终科学有效性统一由 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) 下的外部对参评方法设盲 `LLM Judge` + 少量专家裁决，绝对不拿工作台内部通过率当外部评分。

---

## 2. 门禁五分类语义审计与实验减负边界

### 2.1 `fpddmw` 门禁规则五分类语义审计（解决代码与科学口径冲突）
不对 `fpddmw` 重写架构，但在实验化前强制完成审计并固化 [`RULE_AUDIT_MANIFEST.json`](../dataset_inventory/RULE_AUDIT_MANIFEST.json)：

| 规则性质类别 | 真实代表条文 | 实验版处理方式 |
| :--- | :--- | :--- |
| **1. 通用科学硬约束** | `elementary-emission-as-input`、量纲与流参考单位一致（`exchange-unit-mismatch`）、EF 3.1 基础流保护（`ef31-protected-mutation`）、`missing-target-qref`、引用一致性 | **原样保留为硬阻塞** |
| **2. 条件化边界科学规则** | **`unclosed-new-flow`（原 `check_package_closure.py` 的 `NET_NEW_GAP != 0` 硬报错）** | **必须改写为条件化触发**：仅当新流声明为包内自产自销中间流却未闭环时报错；若任务属于独立单元过程/部分终止系统且按声明边界合法保留外部接口，**放行不得误杀** |
| **3. 生产平台运维约束** | `invalid-console-action-json`、`06_new_flows_to_create_in_dw.csv` 登记表、账号/OAuth 绑定、`workbench_ops/*` | **彻底剥离** |
| **4. 历史个案 UUID 黑名单** | **`flow-guardrails.json` 中硬编码的 `10` 条 `poisoned_providers` + `7` 条 `forbidden_held_m3_flows` + `2` 条废物流前缀（共 `35` 个历史个案 UUID）** | **彻底清空**（绝对禁止任何个案 UUID 黑名单进入实验 Method） |
| **5. 启发式/文风诊断提示** | 长段落双语散文润色告警、经验比例启发预警 | 降级为非阻断诊断日志或关闭文风拉锯 |

### 2.2 共享中立底座 vs. 治理处理变量（以及纯工程加速项）
1. **所有参评方法 100% 共享的中立底座**（不再把通用检查工具算成自有方法独享）：
   - 全量 `5,881`-Process 本地不可变镜像 + APFS CoW (`cp -cR`) 独立写入层（`~15 ms` SQLite+FTS5 检索）；
   - 统一未删节原始 PDF + `[Page 1..N]` 无损全文；
   - 原生 `@tiangong-lca/cli` Schema 检查、基础矩阵计算、安全原子写入事务接口，以及 **按上表清洗去个案后的通用离线科学检查工具**；
   - **全部 `17` 个中立领域科学 `.agents/skills/*`**（已从 `fpddmw` 全量 `31` 个 Skill 中剔除 `12` 个线上/RLS/发布 Ops Skill，并单列出 `2` 个编排级 Skill——`workbench-card-runner` 与 `workbench-package-lead`）。
2. **`StateGatedWorkbench` 唯一实验处理变量**：是否强制提交前过科学门禁治理 + 架构级读写分离与 OS 只读独审上下文 + `Task Lead` 跨单元边界协调及依赖哈希提交 $H_t$。
3. **工程加速与预算设定**：本地 SQLite 路由替代 3 秒 HTTPS（`3,000 ms → 15 ms`）、统一 `[Page N]` 全文、关闭文风拉锯且设 `max_review_rounds = 2`、支持同阶段并发；单阶段真实延迟将在 `Set A` 实测校准，不再拍脑袋当已知事实。

---

## 3. 实验矩阵、强基线加强、`Tier 1–3` 优先级与闭合算力账本

面对 [`active_benchmark_roster.json`](active_benchmark_roster.json) 锁定的 **`Set B`（`12` 独立簇 / `22` 阶段 / `71` 个 `100% Tier-1` 核心目标；其中 `9` 严格双净簇 + `3` 补充簇；`8` 多阶段包含 `2` 个跨阶段 `C→E→M` + `2` 独立 `M1` + `6` 真不可识别目标）**，严格按 **`Tier 1 → Tier 2 → Tier 3`** 三档执行：

### 3.1 `Tier 1`（论文成立必做核心实验）

| 参评组 / 实验单元 | 学术界定与核心机制 | 执行范围与科学定位 |
| :--- | :--- | :--- |
| **`DirectAutonomous`** | **强领域知识增强型通用自主 Agent**（在受测预算 $B$ 内**自由调用宿主原生子智能体**、并行检索与自主调用共享通用科学检查工具） | `Set B` 全集 + **主对照优先 $R=3$ 重复运行**（代表受测资源条件下的强原生基线） |
| **`ModularRAG-LCA`** | **Literature-inspired 领域模块化基线**（检索 $\to$ 抽取 $\to$ 背景匹配 $\to$ **Schema/单位自检修复闭环**，内部自由实现） | `Set B` 全集 `1` 轮（公平涵盖 *PCFBench* / *ES&T LCIMiner* 范式思路，非机械无自检玩具） |
| **`RolePipeline-MAS`** | **Literature-inspired 协作多智能体基线**（自主任务规划 + 数据作者 + 协作审阅修订；审阅者可查看正常建模说明与对话交流，无强制只读 OS 隔离与状态哈希锁） | `Set B` 全集 `1` 轮（公平涵盖 *Nature Electronics* 2026 等多角色协作范式，将审阅共识偏差作为待验现象而非预设缺陷） |
| **`StateGatedWorkbench`** | **本文提出与检验的候选治理机制**（`Task Lead` 边界统筹 + `Author` + OS 只读 `Reviewer` + 清洗门禁 + $H_t$ 原子提交） | `Set B` 全集 + **主对照优先 $R=3$ 重复运行** |
| **`RQ3` 三臂状态继承** | 跨阶段清空对话记忆，共享 $\bigcup_{k=1}^t E_k$：**Arm A**（$D_0$ 允许按需重建上游） vs **Arm B**（$\widehat{\Delta D}$ 复用） vs **Arm C**（经独立核实的参考质量状态对照，非效率上界） | 全部 `8` 个多阶段包（`10` 个后继转换阶段），重点在核心两组（`DirectAutonomous` vs `StateGatedWorkbench`） |
| **`D+ / D-` 配对错误注入** | 在代表性多阶段上游构造结构对齐的 $D^+$ vs $D^- = D_{\mathrm{verified}} \oplus \delta_{\mathrm{error}}$（错浓度同名供方 / 千倍单位错 / 案例专用供方误标通用），升格至 **`Tier 1` 核心机制实验** | `3–4` 簇代表性多阶段场景 $\times$ 2 臂 $\times$ 2 核心组（`12` 阶段次） |
| **`RQ4` 维护基准线** | **`NoOp`** 与 **`DeterministicRule-Repair`**（严格分列“零提示自主诊断修复”与“给真实审稿意见定向修复”） | 全部 `4` 个维护包（`2` 跨阶段 `EP-16/EP-08` + `2` 独立 `EP-23R/EP-24`） |
| **混合独立科学评价闭环** | 确定性客观核验助手 + **对参评方法设盲的异构双 `LLM Judge`（防锚定两阶段回源审查）** + `Set A` 专家校准 + `Set B` `10%–15%` 分层盲审 | 按 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) 执行；独立评测成本与生产成本严格分账 |

### 3.2 `Tier 2`（机制深化，主实验核心后执行；资源紧缩时优先裁减 `Tier 2/3`，绝不弱化主实验独立科学评价）
1. **三项单因子组件消融**（在 `StateGatedWorkbench` 上单步摘除；诚实表述为**组件整体增量**；**注意：`LeadAuthor-NoClosureGate` 仅关闭提交前强制拦截，必须保持所有参评组平等享有主动调用只读自检工具 `voluntary_scientific_checker=True` 的公平权利**）：
   - `LeadAuthor-NoClosureGate`（关闭提交前强制门禁拦截，保留基础 Schema 安全存储与 Reviewer）；
   - `LeadAuthor-NoReview`（关闭独立只读 Reviewer 循环，保留 Lead 与闭合门禁）；
   - `SingleAuthor-Gated`（取消 Task Lead 跨单元统筹，测 Lead 协调增量）。
2. **`Oracle-Assisted` vs `Corpus-Retrieval`**：核心两组在相同洁净全库之上额外提供目标定位线索，剥离“文献检索难”与“开放建模难”。
3. **第二基础模型家族复现 + `2–3` 预算梯度**：核心两组在代表性分层子集跑不同模型家族与低/中/高三档预算。

### 3.3 按阶段执行次数、独立评测算力与四维核算的闭合账本
- **生产阶段次数（Production Stage-Executions）**：
  - **`Tier 1` 主矩阵（含 `$D^+/D^-$` 升格并入）**：`4` 主方法 $\times 22$ (`88`) + 核心两组 `R=3` 重复 (`48–88`) + `RQ3 Arm A/C` (`40`) + **`D+/D-` 配对错误注入 (`12`)** + `RQ4` 基线 (`4`) = **`192–232` 阶段次**；
  - **`Tier 2` 深化**：`3` 消融 (`36–66`) + `Oracle-Assisted` (`44`) + 第二模型与预算梯度 (`48`) = **`128–158` 阶段次**；
  - **`Tier 3` 探索**：`Frozen-rule transfer` (`+44`)；
  - **`Tier 1 + Tier 2` 总计保持 `320–390` 阶段次**。
- **独立科学评价成本与分账（Evaluation Cost，严格独立于 `E` 生产效率分母）**：主实验核心对比覆盖 `~426–568` 个目标级评价单元；双异构 `LLM Judge` 全量盲审 + 约 `15%` 实质分歧启 `Judge C` 复核，合计约 **`980–1,310` 次目标级审查**，叠加 `Set A` 校准（`30–50` 样本）与 `Set B` `10%–15%` 分层专家盲审。若预算紧张，强制执行 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md) 的保护裁剪序：**先砍 `Tier 3` $\to$ 再缩减 `Tier 2` 次要消融与第二模型切片 $\to$ 严禁为了省钱削减原始文献阅读或退回“关键词/参考答案匹配判卷”**。

---

## 4. `Tier 3` 探索性实验：`AutoRuleEvolution`（`Frozen-rule transfer` `2×2`）

**明确降级为 `Tier 3`（仅在 `Tier 1–2` 高质量完成后开展），且不将其包装成论文核心方法创新或长期在线自演化**：
1. **严格隔离制度（`Frozen-rule transfer`）**：仅使用 `Set A` 历史失败/独审轨迹自动蒸馏规则并**永久冻结后再盲测 `Set B`**；严禁在 `Set B` 测试序列中边测边改（避免混淆在线适应与独立盲测，亦确保零顺序依赖与零泄漏）。
2. **`2 × 2` 干净因子设计与反馈对齐**：`(DirectAutonomous vs StateGatedWorkbench) × (Static Rules vs Set-A Frozen-Distilled Rules)`；两组均基于同类规范化历史科学检查/审稿反馈蒸馏，且规则准入锁定为**仅限去案例/去 UUID 的声明式自查建议**（严禁修改硬门禁代码、降低约束或扩展写入权限）。
3. **严格 Q–C–E 裁决指标（废除 `First-Pass Yield` 作主指标）**：以独立评价器下的 **有效覆盖变化、新增科学损害变化、可建目标误拒率、跨场景负迁移率** 及 **含蒸馏成本的净累计成本变化** 为唯一客观裁决依据。

---

## 5. 预注册统计学方案与实验公平性铁律

1. **小样本（$N=12$ / $N=9$）统计推断预注册**：
   - 每个 RQ 仅锁定一个主结局（整体看**簇级科学有效覆盖 + 新增损害率**；`RQ3` 看**配对后继有效覆盖、边际成本与 `Propagated Error`**；`RQ4` 看**修复率与历史非回归**；`RQ5` 看**覆盖匹配下的累计资源**），其余指标明确记为诊断性/探索性（禁跨全表做 p-value 海钓）；
   - 以 **`Cluster`（`12` 独立簇主表，并列 `9` 双净子集）为唯一统计主单元**，逐簇报告配对差 $\bar{\Delta}$ 与全部 12 簇明细表；目标级 `71` 个单元仅报微平均总产量，不充当独立样本功效检验。
2. **核心组重复与防偏心挑样**：`DirectAutonomous` 与 `StateGatedWorkbench` 优先执行 $R=3$ 重复（全集或预先指定、不可事后挑选的分层代表性子集）。
3. **跨阶段对话清空与公平底座**：`DirectAutonomous` 与自有系统共享同一底层模型、原生子代理权限、`17` 领域 Skills、`[Page N]` 全文、清洗后科学检查器与 CoW 原子写库；跨阶段重置一切隐式对话记忆（仅通过 $D_t$ 传态）。
