# 企业多产品 LCA「一句话启动」默认生产契约

本文件定义本生产仓（`tiangong-lca-workbench-icml`）的标准默认生产契约，适用于主会话及所有原生子代理。本文件承载唯一主线方法原地演进（不另立 `M1-v2` 等并行版本）。若当前工作区存在 `task.md` 或显式委托书，其范围、产品、边界与指标要求严格**高于**本文件可选默认值。目标是在保证科学可追溯、权限隔离与零泄露的前提下，使**新企业首版（v1）**与**版本迭代（vN → vN+1）**均能通过一句指令高自治、可复现地推进至冻结交付。

---

## 1. 模式一：新企业首版（v1）一句话启动

当用户仅提供企业名称或一句简短委托（例如「为某企业生产多产品全生命周期 LCA 数据」）时，主会话无需逐项反复确认常规参数，直接按以下默认契约对齐回显并开工：

| 维度 | 默认取值 | 说明与底线 |
| --- | --- | --- |
| 系统边界 `boundary` | `"cradle-to-grave"` | 默认覆盖全生命周期（原材料获取、生产制造、运输分销、适用使用阶段、生命末期处置/回收）；若部分产品证据仅支撑厂门（`cradle-to-gate`），必须单列缺口与限制，不得静默降级默认边界。 |
| 影响指标 `indicators` | `["EF3.1-25"]` | 默认覆盖本机天工引擎已核验的 EF 3.1 完整影响类别集（自动包含 `GWP100` / Climate change）；严禁仅汇报单一碳足迹而跳过其余指标检查。 |
| 产品与工厂覆盖 | 主营产品族 + 共享工厂总账 | 通过企业年报、ESG、环评、排污许可与规格书识别主营产品族，并建立共享工厂能源、公用工程、水耗与废弃物总账（登记于 `enterprise/products.csv` 与 `enterprise/shared-facts.json`）。 |
| 交付上限 | 仅本地草稿与候选 | 产出保留在本地 `projects/<企业>/`（`runs/`、`trajectory/`、`releases/v1/` 及可选最小稳定交付包），不自动执行任何平台远程写入。 |

### 高杠杆 HITL 决策闸口（Decision Gates）与不兜底边界

#### 显式授权停机点（独立于决策闸口）

1. **远程写入授权**：需要通过 `bin/persist.py` 将候选写入平台个人草稿或远程环境；
2. **共享新 Flow 创建授权**：库中确无合适流、需按 [AGENTS.md](../AGENTS.md#批前确认共享-flow) 与 [data-rules.md](data-rules.md) 统一构造并写入新共享 Flow。

#### 3 个可伸缩 HITL 决策闸口

在各闸口停靠时，主会话必须呈交**一页纸决策卡**（含：**结论、备选方案、各自量级影响、证据等级、推荐项**），严禁把冗长流水账、原始日志或未消化的排查过程甩给用户看：

1. **Gate 1（调研与范围拆解闸口）**：企业与公开资料水位摸底后，确认产品覆盖范围、选定 1 个“首件样板品”以及 2–3 个关键边界/功能单位/分配口径岔路口（法人主体指代不明或显式范围存在根本歧义时亦在此闸口澄清）。
2. **Gate 2（首件样板与共享底盘通关闸口）**：先把首件样板品打透至 `bin/gate.py` 与 `bin/lca-check`（含 Round 2 `>= 5%` 补救）全绿，沉淀 `enterprise/shared-facts.json` 与可复用脚本，呈报首件结果、Top 5 贡献过程、证据等级与共享底盘，获批后再批量扩展其余产品（从根源阻断底盘偏差导致的整库返工）。
3. **Gate 3（全企交付确认闸口）**：全企多产品扩展、`needs_recheck` 销号与全量自检完成后，呈报交付摘要与客观穷尽后的剩余局限，由人拍板冻结交付或下达下一轮定向补强方向。

**可伸缩直通规则**：单产品、范围与口径无歧义，或用户显式要求直通时，可跳过中间 Gate 1/2 直接推进至 Gate 3。

#### 严禁找人兜底清单（Agent 内部闭环）

下列工作**必须**在 Agent 内部闭环完成，严禁推给人类代工、改数或喂文件：

- 文献、法规与背景库检索及多渠道公开排查；
- 脚本编写、调试与批量数据加工；
- 单位换算、物料/能量守恒残差与 TIDAS 校验排错；
- `>= 5%` 贡献项的第二轮实质性补救与代理比选；
- `bin/gate.py`、`bin/lca-check`（含 `--materiality` 与 `--hygiene`）自检与修错。

---

## 2. 模式二：版本迭代（`vN → vN+1`）一句话启动

当用户指示根据外部独立评价仓（`tiangong-lca-evaluation`）对 `vN` 的评估反馈启动 `vN+1` 修订时：

1. **只读摄取整改清单**：读取外部评价仓生成的 `remediation_backlog.json`（只读消费，绝不回改外部评价仓文件，也不将历史评议文件混入新交付数值），其标准结构为：

   ```json
   {
     "schema": "lca-remediation-backlog/1",
     "company": "示例企业",
     "version": "v1",
     "items": [
       {
         "id": "REM-001",
         "aspect_id": "A2",
         "standard_refs": ["ISO14044-4.2.3.6", "PEF-4.6"],
         "products": ["P1"],
         "severity": "S3",
         "impact_share_est": 0.24,
         "root_cause": "材料上游使用全球均值的背景代理且未做第二轮核查",
         "remediation_action": "检索本土工艺/环评披露或通过 --background 比选替换更匹配过程",
         "refs": ["models/P1__A1-C4__baseline/prepared.json"]
       }
     ]
   }
   ```

   其中 `severity` 取值为 `S3|SU|S2|S1|S0`（依次对应阻断/关键缺口 `S3`、不确定性/证据不足待核 `SU`、重要缺陷 `S2`、一般改进 `S1`、提示性记录 `S0`）。
2. **重要性与严重度排序**：按 `severity`（`S3` → `SU` → `S2` → `S1` → `S0`）与 `impact_share_est`（预估影响贡献占比降序）排定优先整改队列。
3. **实质性整改执行**：按第 5 节两轮补救纪律逐项开展补证、前景修订、背景重选或模型结构修复。
4. **共享事实联动传播**：凡修订涉及企业共用参数（厂级电热消耗、能源结构、联产分配基准、共线运输距离等），必须通过 `bin/project.py shared-fact set` 更新 `enterprise/shared-facts.json`。该命令在核心值/单位/来源变更时自动将新旧 `products` 并集标记为 `needs_recheck`（`shared_fact_updated`），在仅变更 `products` 覆盖范围时自动将增删差集产品标记为 `needs_recheck`（`shared_fact_products_changed`）；逐一复算核验后通过 `bin/project.py shared-fact ack` 销号，确保无跨产品口径漂移。
5. **全量自检与冻结升版**：运行 `bin/lca-check`（含 `--materiality` 与 `--hygiene`）及 `bin/gate.py --strict`，用新标签执行 `bin/trace.py capture --related-to <旧标签>` 记录变更哈希链，并通过 `bin/lca-release` 冻结 `vN+1` 及按需导出最小稳定交付包。

---

## 3. 输入证据溯源阶梯（`E1–E5`）与来源域标签

> **重要边界声明**：`E1–E5` 与来源域标签**仅作为生产侧输入数据的溯源与质量管理元数据**，用于识别薄弱环节并驱动第二轮重点补救；它们**绝不是** PEF、US EPA、ILCD、ISO 14040/14044 或 GB/T 24040 等国际/国家正式评价标准的替代品，亦不代表任何外部评价结论。

### 输入证据等级（`evidence_level`）

| 等级 | 含义 | 典型来源示例 |
| --- | --- | --- |
| `E1` | 厂级/产线级原始实测、经审计披露或法定监测数据 | 经审计年报/ESG 实测能耗表、环评验收监测报告、排污许可执行报告、第三方核查 EPD |
| `E2` | 同企业/同集团公开工艺规格书、技术文件或针对该工艺的直接计量文献 | 企业产品规格书、工艺专利实测实施例、同行评审 SCI 对该具体工艺的实测清单 |
| `E3` | 行业协会统计、国家/区域标准因子、同地域同工艺高质量公开 LCI 过程 | 国家电网区域排放因子、行业清洁生产标准、地域与工艺高度匹配的公开背景数据集 |
| `E4` | 跨地域/跨工艺替代代理（Proxy）、近似背景匹配或工程反推衍生值 | 全球平均（GLO）替代本土工艺、相似材料近似匹配、基于化学计量/理论能耗反推 |
| `E5` | 强建模假设、粗略类比、缺省估算或弱单源占位 | 无厂级证据的寿命假设、粗略运输距离缺省值、单源未交叉核实的估测 |

### 来源域标签（`source_domain`）

每条登记证据须标明其来源域：

- `D`：企业官方或法定披露（Corporate Disclosure）
- `E`：外部独立文献、监管记录、标准或公开数据库（External）
- `derived`：由既有可核验来源经透明公式或物料能量守恒推导得出
- `proxy`：工艺、地域、时期或规格替代代理
- `assumption`：显式声明且附依据边界的建模假设

---

## 4. 数据权利矩阵与可访问性状态区分

所有项目引入的原始证据与数据来源均应登记在 `enterprise/evidence-registry.json`（`schema: "lca-evidence-registry/1"`）。每条记录应包含路径、SHA-256、证据等级（`E1–E5`）、来源域、可访问性状态以及以下 **7 项布尔权利字段**：

| 权利字段 | 含义与机器约束 |
| --- | --- |
| `redistribution_allowed` | 是否允许对外再分发原始文件 |
| `external_upload_allowed` | 是否允许随外部交付包/评测输入上传或导出；**为 `false` 时，`bin/lca-check --hygiene` 强制拦阻，且 `bin/lca-release export-pkg` 自动剔除并在 `notes/excluded_restricted_sources.json` 留痕** |
| `derived_metrics_allowed` | 是否允许保留与引用由此来源推导的汇总指标或参数 |
| `commercial_db_restricted` | 是否源自受限商业库（须严格遵守 [data-rules.md](data-rules.md) 禁抄录红线） |
| `confidential_nda` | 是否受企业保密协议（NDA）或内部受限约束 |
| `personal_data_present` | 是否包含个人身份信息（PII）或联系方式 |
| `third_party_copyright` | 是否存在第三方版权全文分发限制 |

### 严格区分「访问受限」与「公开未披露」

在调查记录、交接报告与 `evidence-registry.json` 中，严禁把技术受阻与信息不存在混为一谈：

- `access_restricted`：来源客观存在，但因登录墙、付费墙、反爬/CAPTCHA 校验或权限隔离无法直接抓取（属于获取受阻，须保留 URL/DOI/出处并记为阻塞项）。
- `not_disclosed`：经多渠道公开检索核实，企业与法定公开平台确未披露该指标或明细（属于公开信息缺口，须记录已查渠道与检索范围）。

---

## 5. 重要性驱动的两轮补救纪律（禁止以 `limitation` 搪塞）

生产侧坚持「先闭环诊断、再按重要性强制深挖」的两轮纪律：

### Round 1 — 首轮模型闭环与全量诊断

1. 构建结构合法、可计算的全生命周期模型并跑通天工原生引擎计算；
2. 运行 `bin/lca-check` 核验矩阵方程残差、连接与截断端口、跨算例共享过程与各影响轴的过程贡献占比；
3. 识别全部物理守恒残差、未链接截断与代理失配清单。

### Round 2 — 强制实质性补救（前景与背景一视同仁）

凡满足下列**任一**条件，**必须**进入第二轮实质性补救，**不论其处于前景系统（foreground）还是背景系统（background）**：

- 任一影响轴上单个过程或交换贡献占比 **`>= 5%`**（尤其是证据等级为 `E4` 或 `E5` 的贡献项）；
- 存在未闭合或未解释的物料、元素、水分或能量平衡失衡；
- 存在占比 **`> 3%`** 的截断，或存在未映射处置依据的原生截断端口；
- 存在明显的地域、技术路线、电力结构或时间代理失配。

**严格红线（杜绝 `limitation` 借口）**：

1. **禁止贴标签了事**：严禁对重要缺口直接以 `background_limitation` 或「前景无公开数据」一句带过而不做第二轮补救；
2. **必须穷尽实质性补救路径**：
   - 深挖更细颗粒度的企业公开披露（环评全本、排污许可、债券募集说明书、专利实施例、供应链上下游公告）；
   - 使用 `bin/lca-check --background` 对天工背景库候选同行过程做横向比选，择优替换为物理与地域更匹配的过程；
   - 在具备可靠工程/文献依据时，补建或细化关键前景与上游原子单元过程；
3. **禁止展平掩盖**：严禁通过展平 `stage_lci` 或手工拼凑聚合值来掩盖背景过程属性、截断端口或原始供应网络结构；
4. **穷尽后方可留白**：仅在完整记录第二轮排查路径并确认客观穷尽后，方可在报告与 `release.limitations` 中保留剩余缺口，同时必须给出透明的不确定性范围（情景/敏感性上下界）及诚实的标准局限说明。

通过 `bin/lca-check --materiality --evidence-meta <meta.json>` 可机器核查所有 `>= 5%` 且为 `E4`/`E5` 的贡献项是否已完成 `round2_checked: true` 登记，以及是否存在未映射截断端口。

---

## 6. `self_eval/` 隔离与最小稳定交付包布局

### 生产自检隔离（`self_eval/`）

- 生产期间运行的自检报告（如 `bin/lca-check --self-eval-out` 输出）、根因排查笔记、敏感性草稿，必须集中保存在 `self_eval/` 目录下（权限 `0700`）。
- 严禁将自检评论混入 `models/`、`evidence/` 或数值声明表，严禁在生产仓内替外部评价仓作出正式评价裁决（正式评价统一由外部评价仓按**六大评价方面 × 国际/国家标准**独立开展）。

### 最小稳定交付包（Minimal Stable Delivery Package）

通过 `bin/lca-release export-pkg <企业> <版本> --out <目标目录>` 可从已冻结验证的 `releases/<版本>/delivery.json` 导出可直接供外部评价仓 `intake --dir` 只读接收的最小稳定交付包：

```text
<out_dir>/
  manifest.json                         # schema: "lca-delivery-pkg/1"，含 company/project/version/branch/
                                        # boundary/indicators/background_db/scope/release_sha256/
                                        # products/models/declared_claims/history
  models/
    <case_id>/
      prepared.json                     # 规范化三件套（自动兼容 native 与 flat 布局，逐件 SHA-256 核验）
      result.json
      calc_lcia.json
      [values.json]                     # 若计划声明了独立数值账本
  evidence/                             # 经 SHA-256 核验且允许外传的非模型证据与源件（自动剔除禁传源与自检意见）
  notes/
    README.md                           # 脱敏后的版本发布说明
    supplements/                        # 封存交接附件（排除自检/意见与受限文件）
    [excluded_restricted_sources.json]  # 若存在 external_upload_allowed=false 被剔除文件，留存路径与哈希审计清单
  history/
    events.jsonl                        # 全量脱敏后的生产事件流（剥离本地路径、密钥与系统提示，原始哈希锚定在 manifest.json）
  [self_eval/]                          # 仅当显式指定 --include-self-eval 时包含，仍须通过零泄露卫生扫描
```

**原子导出与零泄露硬门禁**：`export-pkg` 先在同父级临时目录（`0700`）组装全部文件，并在原子 `os.rename` 前强制运行 `bin/lca-check --hygiene` 扫描；若发现任何本地绝对路径（`/Users/...`、`/home/...`、`C:\Users\...`）、疑似密钥/凭据、受限禁传文件、符号链接或未脱敏会话转储，立即中止并清理临时目录，绝不写出含泄露的交付包。
