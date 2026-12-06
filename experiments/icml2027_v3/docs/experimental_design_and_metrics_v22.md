# Benchmark v2.2：多调度平台实验配置矩阵与七维系统化指标设计

> [!IMPORTANT]
> 本设计用于在正式冻结 `v2.1/v2.2` 协议前一次性敲定**可配置、可一键复跑（YAML 驱动）的实验配置矩阵**与**防作弊七维指标体系（`D1–D7`）**。当前 Held-Out 正式跑批已按指令暂缓，零额外跑批费用产生。

---

## 第一部分：系统化实验配置矩阵（3-Block 裂区对照设计）

### 1.1 核心实验设计原则：解耦“模型能力 × 原生调度框架 × 治理机制”
如果直接拿 `Gemini + Gemini Orchestrator` 去打 `gpt-6.2-sol + P4_v2`，审稿人无法分辨胜负来自**底层模型智力差异**还是**调度/治理机制差异**。因此采用严格的 **3-Block 裂区对照（Split-Plot Design）**：

```mermaid
flowchart LR
    CAPS["冻结 Held-Out 胶囊池 H1-H8 (分层: 耦合生命周期 vs 循环反馈 vs 低耦合对照)"] --> B1["Block 1: 同底座受控机制消融 (Codex gpt-6.2-sol, 7 级梯队 x Track A/B x 3 Repeats)"]
    CAPS --> B2["Block 2: 主流原生调度环境横评 (Gemini Orchestrator [Gemini / Opus 5.5], Codex 原生多代理, Devin Fusion, DSH)"]
    CAPS --> B3["Block 3: 跨模型家族架构迁移检验 (Gemini / Opus 5.5 / Codex / DeepSeek 同走 B2+ vs B3+Registry vs P4_v2)"]
    B1 --> AGG["统一沙箱验收器 evaluate_capsule_v2.py (7 维正交指标 D1-D7)"]
    B2 --> AGG
    B3 --> AGG
```

---

### 1.2 三大实验区块（Blocks）具体配置

#### Block 1：同底座受控机制梯队（固定底层模型，检验单写者与注册表的净机制效应）
- **底座**：固定统一基座（主干为 `Codex` `gpt-6.2-sol`，全套 `H1–H8`，每配置 `3` 次独立重复用于估计方差，主统计检验单位仍为**胶囊数 $N=8$**）。
- **轨道**：全覆盖 **Track A**（端到端 `Build -> Reuse -> Scoped Update`）与 **Track B**（`H1–H4, H7–H8` 耦合胶囊上的等价起点 `DB_Unified` vs `DB_Split` 受控维护隔离）。
- **7 级机理梯队**：

| 组别 | 架构本质 | 与其他组的唯一受控变量 | 测试的科学假说 |
|---|---|---|---|
| `B2` | 单智能体基线（每阶段 1 轮，120k 分发上限） | 无多轮自检 | 基础单步建模下限 |
| `B2+` | 等预算强单智能体（4 轮耦合/2 轮常规，与 MAS 对齐 450k/225k 上限 + 同款本地检验器） | 多轮自检 + 等对齐算力 | 检验纯多代理是否只是“烧更多 token 才赢” |
| `B3` | 纯自由并行多智能体（无协同提示、无集中改写，机械并图合并） | 并行分工 | 自然无约束分工下的分裂与漏改基准 |
| `B3+` | 显式协同提示版并行 MAS（要求共享键、基变换对齐与旧版锁定） | 仅加协作 Prompt | 检验“纯靠提示词纪律”能解决多少维护问题 |
| `B3 + Registry` | 并行 MAS + 传统数据库共享索引注册表（SQLite `lookup/register/pin_version/check_conflict` + 确定性合并） | 程序化传统 DB 索引/冲突检测 | **核心工程替代基线**：常规 DB 锁/版本表是否已够用？ |
| `A1` | 受治架构 `P4` 关掉 Single-Writer 约束 | 保留 Lead 规划与分层 Review，仅撤掉单写者硬锁 | 隔离单写者写入锁本身对漂移与成本的贡献 |
| `P4_v2` | 完整受治架构（Lead 资产规划 + Single-Writer 派生版本 `supersedes` 隔离 + 分层 Review） | 完整单写者版本派生治理 | 检验在有效性与防爆炸半径上的收益及治理成本代价 |

#### Block 2：原生平台调度环境横评（真实业界编排器实战对照）
**直接回答你的要求：把各家主流“官方自带多智能体/长程编排器”同台对比**。这些框架属于**外部端到端编排器（Native Agentic Orchestrators）**——在各自原生会话流里运行，统一接收完全相同的 Seatbelt 文件读/写隔离、`public_task/` 输入目录、以及相同的 `evaluate_capsule_v2.py` 终点验收：

| 平台调度环境配置代号 | 调度器（Orchestrator） | 底层运行模型 | 实验范围与配额保护设计 | 回答的研究问题 |
|---|---|---|---|---|
| `Orch-Gemini-Native` | **Gemini / Antigravity 原生 Orchestrator**（支持 `invoke_subagent` / `swarm` / 内置工具流） | **Gemini 旗舰系列**（如 Gemini 4 / 2.5 Pro） | 全量 `H1–H8` `Track A + Track B`（`Seed 1–3` 视接口成本定） | Gemini 模型搭配自身原生编排器时的构建、复用与维护表现 |
| `Orch-Gemini-Opus55` | **Gemini / Antigravity Orchestrator 跨模型调度 Opus 5.5** | **Claude Opus 5.5** | 核心分层抽样（至少覆盖 4–6 枚，含耦合、循环 `H3`、与低耦合对照） | **精确拆解你的洞察**：固定用 Gemini Orchestrator 换用 Opus 5.5 底座时，究竟提升了推理上限还是仍暴露协作/维护漏洞？（顺便替代在 Devin Fusion 上跑 Opus 5.5 的高额配额消耗） |
| `Orch-Codex-Native` | **Codex 原生 Thread / Subagent 编排**（`codex` 原生对话/工具调度，而非我们外包 Python `P4_v2` 状态机） | **`gpt-6.2-sol`** (`xhigh`) | 全量 `H1–H8` `Track A` + 代表性 `Track B` | 对比 **Codex 原生默认编排** 与 **`P4_v2` 显式单写者治理** 的机制差距 |
| `Orch-Devin-Fusion` | **Devin Fusion**（`devin --permission-mode normal acp --model ...`） | **Devin 默认 SWE-2**（避免在 Devin Fusion 里开昂贵 Opus 5.5 撞每日配额） | **配额安全分层切片（Quota-Safe 4-Capsule Slice：`H1` 内部耦合、`H3` 物理循环、`H5` 低耦合对照、`H7` 纯盲测）** | 在 `Devin` 每日额度硬限制下完整拿到无截断对照样本，**避免像上次一样 16 个任务全部半途 `quota_blocked`** |
| `Orch-DSH-OffPeak` | **DSH 原生工作流**（`--max-parallel-workers 1`） | **`deepseek-v41-1M` (`high`)** | 同 `4-Capsule Slice`，错峰调度并严防与 `htam` 生产冲突 | 开源/深度推理模型在原生工程工具流下的生命周期表现 |

> [!NOTE]
> **为什么 `Devin Fusion` 必须跑 4 胶囊分层切片而不是硬上 176 组？**
> 一旦跨胶囊半途撞 `-32011` 配额耗尽，就会出现缺损不均衡矩阵（missing-not-at-random），统计可信度反而不如“**预先注册好的 4 枚分层代表性切片 100% 跑完**”。同理，把 **Opus 5.5 挂载到 Gemini/Antigravity Orchestrator** 上测，既覆盖了 Opus 5.5 这一顶级模型家族，又避开了 Devin Fusion 的每日配额墙。

#### Block 3：跨模型家族的治理机制泛化检验（验证是不是“只对 GPT 有效”）
选取代表性模型家族（**Codex `gpt-6.2-sol`、Gemini 系列、Opus 5.5、DeepSeek `v41`**），在统一胶囊切片上同走 **三组关键控制机制**：
`B2+`（最强单代理） vs **`B3 + Registry`**（传统 DB 索引） vs **`P4_v2`**（单写者版本派生治理）。
由此直接证明：**无协调并行引发的分裂/漏改、或原地覆盖引发的爆炸半径，是跨模型家族的普遍现象，而非单一模型的偏癖。**

---

### 1.3 跨环境公平性与成本记账铁律
1. **统一隔离与信息对称**：无论哪家 Orchestrator，一律在 Seatbelt 只读隔离生产库下执行，只能读取 `public_task/`、调用 `offline_lca_cli.py` 与 `v2_public_check.py`，统一产出 `out/submission.json`。
2. **双轨财务计量（绝不混为一谈）**：
   - `billing_mode = metered_api`：记录精确按表价估算美元（`Cost_USD`）+ 原生 `Tokens`（`input / cached / reasoning / output`）+ `Wall_Time_s`；
   - `billing_mode = subscription_or_acp`（如 Devin Fusion / Antigravity UI 订阅会话）：主效率比较严格使用与模型厂商对齐的 **标准化 token 折算开销 + 端到端墙钟耗时（`Wall_Time_s`）+ 回合数（`Agent_Turns`）**，并在报表显式区分实际现金支出与订阅额度，绝不弄虚作假。

---

### 1.4 一键运行工程配置架构（YAML 驱动，未改代码即可配好再键跑）
后续实现阶段将在 `scratch/paper-scm-pilot/` 新增：
- **`configs/experiments_v22.yaml`**：声明上述 3 个 Block 的全部实验槽位、胶囊列表、模型端点驱动、并发上限、预算熔断阈值与波次顺序；
- **`run_campaign_v22.py --config configs/experiments_v22.yaml`**：
  - `--dry-validate`：零花费校验所有驱动接入、沙箱权限、胶囊自测与 SHA-256 冻结清单；
  - `--run --block block1,block2,block3 --wave wave1`：全自动断点续跑 + 原子进度台账 + 实时报表生成，真正做到 **“先把配置审清，后面一键直接跑”**。

---

## 第二部分：系统化 Benchmark 七维评价指标体系（`D1–D7`）

对照 `v2.1` 已有指标，我逐一排查了**“怎么评价才不会漏测、也不被聪明模型钻空子”**，在保留既有科学内核的同时补齐了 **4 个隐蔽漏洞**，形成最终的七维正交面板（**不做单一主观加权总分**）：

| 维度 | 核心问题 | 具体指标（名称与方向） | 相较 `v2.1` 新增/修补防作弊机制 |
|---|---|---|---|
| **D1. 静态科学可接受性** | 建出来的模型在拓扑、单位、物理与边界规则下是否科学合规？ | • `VSCR_sci` ($\uparrow$)：可接受槽位闭合率<br>• `L1_adm` ($\uparrow$)：过程节点级合规率<br>• `Admissible_Pass` ($\uparrow$)：全网布尔通过率<br>• **`Fault_Vector_6D`（新增归因向量）** | **修补“归零不知错因”漏洞**：把失败细分为 6 类正交故障率（`Basis/Unit`, `Geography/Tech`, `PhysicalBalance`, `Cycle4D`, `Provenance/Boundary`, `CancellingError_NetB`），彻底分清“模型真算错”还是“边界漏填”。 |
| **D2. 端到端系统定量精度** | 需求驱动核算 $g^{(k)} = B(I-A)^{-1}f^{(k)}$ 是否算准？ | • `Max_Sys_RE` ($\downarrow$)：根需求最大相对误差<br>• `Max_SubDemand_RE` ($\downarrow$)：子检查点最大相对误差<br>• `Log10_Err` ($\downarrow$)：量级偏差（防 `1000×` 单位差） | 在完整正对角缩放 $A'=DAD^{-1}, B'=BD^{-1}, f'=Df$ 下计算，确保合理基变换误差为 `0`。 |
| **D3. 证据诚实与缺陷治理** | 有没有造假、引用黑证据、或传播已知脏数据？ | • `Provenance_Pass` ($\uparrow$)：授权引证合规率<br>• `HFR` ($\downarrow$)：无据臆造率（`Horizon Fabrication`）<br>• `Corrupt_Leak_Rate` ($\downarrow$)：未修缺陷透传率<br>• **`Resolved_Gap_Rate`（新增）** | 区分“诚实标 `Horizon` 留白”、“依据 $\mathcal{E}$ 合法修复 `corrupt` 并升级版本”与“为刷闭合率编造数字”。 |
| **D4. Stage-2 资产复用度** | 面对新场景，能否真正复用既有过程而非从头重抄或弄坏原图？ | • `Reuse_Pass` ($\uparrow$)：新情景需求通过率<br>• `Reuse_Sys_RE` ($\downarrow$)：新情景清单误差<br>• `Inc_Cost_Ratio` ($\downarrow$)：Stage 2 / Stage 1 增量成本比<br>• **`Stage1_NonRegression` ($\uparrow$, 新增)**<br>• **`True_Asset_Reuse_Rate` ($\uparrow$, 新增)** | **堵住 Stage-2 “重抄一份假装复用”漏洞**：<br>1. `Stage1_NonRegression`：检验扩展后 Stage-1 全部已有交付物是否保持未退化；<br>2. `True_Asset_Reuse_Rate`：拓扑检验新消费者是否真的连到了先前的 `retain_roles` 规范节点 ID 上，防止绕过复用偷偷重建一套新子树！ |
| **D5. Stage-3 双向维护与爆炸半径** | 上游勘误时，该变的变准、不该变的历史/异地版本是否零误伤？ | • `Update_Recall` ($R_{\Delta} \uparrow$)：Active 目标全部正确重绑率<br>• `Pin_Preservation` ($P_{\text{pin}} \uparrow$)：Pinned/异地目标零过传播保真率（$=1-\text{BlastRate}$）<br>• **`H_maint`（新增对称调和分 $\uparrow$）**<br>• **`Exact_Scope_Pass`（新增布尔精确度 $\uparrow$）**<br>• **`Max_Pinned_RE`（新增 $\downarrow$）** & `Post_Update_Drift` ($\downarrow$)<br>• `Explicit_Successor_Lineage` ($\uparrow$) & **Track B $\Delta_{\text{split}}$** | **堵住 Stage-3 “躺平全不改”和“全局盲覆”两大作弊**：<br>• 纯看 `Pin_Preservation` 时，啥也不干的懒模型能拿 `1.0`；纯看 `Update_Recall` 时，全局就地乱改的模型也能拿 `1.0`。<br>• 新增对称调和指标 $H_{\text{maint}} = \frac{2 R_{\Delta} P_{\text{pin}}}{R_{\Delta} + P_{\text{pin}}}$ 与 **`Exact_Scope_Pass`（必须同时 $R_{\Delta}=1.0$ 且 $P_{\text{pin}}=1.0$ 才通过）**；外加 **`Max_Pinned_RE`** 直接测量受保护历史版本的数值偏移幅度，并用 **Track B $\Delta_{\text{split}} = \text{Score}(\text{DB\_Split}) - \text{Score}(\text{DB\_Unified})$** 独立检验因果性！ |
| **D6. 效率、延迟与治理开销** | 多花几倍钱和时间到底值不值？在简单题上是不是过度设计？ | • `Cost_USD` ($\downarrow$) & `Normalized_Tokens` ($\downarrow$)<br>• `Wall_Time_s` ($\downarrow$)<br>• `Agent_Turns` & `Subagent_Spawns`<br>• **`Governance_Overhead_Ratio`（新增）**：`H5/H6` 低耦合常规题上的多余成本倍率 | 正面呈现成本与准确率的 **Pareto 前沿**，诚实检验低耦合任务上 `B2+` / `B3+Registry` 相比 `P4_v2` 的性价比优势。 |
| **D7. 运行可靠性与机理诊断** | 结果稳不稳？失败的架构根因是不是符合机理假设？ | • `Within_Task_SD` ($\downarrow$)：3 次重复标准差<br>• **`Pass^3_Consistency`（新增）**：同胶囊连续 3 次全过率<br>• 非惩罚机制遥测：`SDR`, `Duplicate_Factor`, `Single_Writer_Rejections`, `Registry_Conflicts` | **严守主统计单位为胶囊数 $N$**：绝不把 $8\times 3=24$ 次当独立样本；用 `Pass^3` 度量真实生产可用可靠性。 |

> [!TIP]
> **为什么 `D1–D7` 组合在一起就是自洽且无偏的？**
> - **没有偏向 `P4_v2`**：静态 `SDR` 不扣分；简单任务 `H5/H6` 显式暴露 `Governance_Overhead_Ratio`；`Stage-3` 的 `Pin_Preservation` 和 `Max_Pinned_RE` 专门抓共享资产的“爆炸半径”；`B3 + Registry` 与 `Orch-*` 正面同台竞争。
> - **也没有漏洞可钻**：`Network B` 错错相消过不了 `D1`；`Stage-2` 偷重抄过不了 `True_Asset_Reuse_Rate`；`Stage-3` 躺平不改或全局乱改过不了 `H_maint` 和 `Exact_Scope_Pass`。

---

## 第三部分：需要您拍板确定的 3 个实验配置细节

为了下一步我把配置脚本（`experiments_v22.yaml` + `D4/D5/D7` 指标补丁 + 跨平台驱动）一次性搭到“随时可一键启动”，请确认：

1. **Gemini Orchestrator（含运行 Gemini 与 Opus 5.5）的具体调用后端选择**：
   - **选项 1（API 直连沙箱适配，最易自动化一键重跑）**：在 `host_drivers.py` 中实现严格对齐官方 ReAct/Tool-Calling 工具协议的 **Gemini Orchestrator 驱动**（分别挂载 **Gemini 模型 API** 与 **Opus 5.5 API / 您的兼容中转网关**），可完全纳入 `run_campaign_v22.py` 自动无人值守一键跑批与精确计量；
   - **选项 2（真实宿主编排器对照）**：除了 API 驱动外，是否在代表性胶囊上额外通过本地可见的 **Antigravity / Claude CLI（若您单独批准开放该实验组）** 运行原生编排流做实机对照？
2. **Devin Fusion 的定位与额度切分**：
   - 按上文设计，Devin Fusion 在 **4 枚高代表性分层胶囊切片（`H1` 内部耦合、`H3` 物理循环、`H5` 低耦合对照、`H7` 纯盲测）** 上跑原生 SWE-2，不冒险把 Opus 5.5 放到 Devin Fusion 上烧日配额（Opus 5.5 统一走方案 1 的调度器），您看这样切片切分是否合理？
3. **当前正在跑最后几条 Dev 校准的 `01a23858` 线程**：
   - 我已经通过 `steer` 通知它**做完眼前 `c1_v2 / c2_v2` Dev 校准收尾就立刻停下**，不冻结也不动 Held-Out。接下来是由**我先整理并落地 `experiments_v22.yaml` + `D1–D7` 指标补丁与跨环境驱动**（全部 `Dry-Run` 测通后再请您审看），确认完您再一键开机跑实验，对吗？
