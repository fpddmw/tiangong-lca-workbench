# 企业多产品 LCA 默认生产契约

本文件定义 M1（`tiangong-multiproduct`）的默认生产契约与结构约定。工作区中 `task.md` 或显式委托书的范围、产品、边界与指标要求高于本文件默认值。自治推进、停机点与固定边界见 [AGENTS.md](../../../../AGENTS.md)，实战脉络与问题保持协作见 [lca-production](../SKILL.md)，建模决策与结果收束方案见 [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 与 [lca-production-review](../../lca-production-review/SKILL.md)。

---

## 1. 新企业首版（v1）默认取值与深度分层

当委托未显式指定时，**按核心工艺与证据可得性分级交付，不再对全目录一刀切写死全生命周期 25 轴**：

| 维度 | 默认策略 | 说明 |
| --- | --- | --- |
| 核心代表产品与主工艺链（厚前景） | 优先做深（真实物理工序 TIDAS + `EF3.1-25`） | 2–4 个代表件不得退化为 `fg_elem=0` 单层 BOM 薄壳，已公开厂内直接能源/良率/三废须显式入模，初版即带 `dataQualityIndicators`、不确定度与 `Source`。`task.md` 无显式边界要求时尽量覆盖 `cradle-to-grave`；仅具厂门证据的诚实界定为 `cradle-to-gate` 并单列缺口。 |
| 衍生型号与边缘产品（分层口径） | 按真实证据可得性分级交付 | 可基于已打透代表件做参数化同族扩展，资料稀缺的长尾若仅能支撑单碳或单层 BOM 筛查则诚实分层披露；**绝不为凑满全目录 25 轴强行嫁接假代理或跨物质 GWP 缩放毒代理**。 |
| 谱系、活白板与公共库候选 | `products.csv` + `questions.md` + `db-candidates.md` | 未外给固定目录时先调研起草 `enterprise/products.csv`（可选自由列 `family,role,depth`）并经 `enterprise/questions.md` 与主管理/人类共议定案；库缺中间品在本地有据物理自建并通过 `process validate` 后登记至 `enterprise/db-candidates.md` 供后续回灌天工公共库。 |
| 交付上限与本地自建授权 | 本地自建完全放开；远端写入单独授权 | 远端停机点仅卡 `bin/lca-work persist` / 远端共享 Flow 创建（`state_code=0`），**绝不束缚本地工作区有据自建过程、本地候选 Flow 与 `Source`（`01.01.000`）**；自建原件存入活跃任务 `runs/<工作项>/work/` 或 `refs/`，随增量冻结交付包落入 `evidence/`。 |

### 多产品推进与三段自然节奏

常用实战脉络（非强制流水线，顺序、并发度与 `runs/` 粒度完全由模型决定）：

`段 1 · 摸全局定谱系（起草并共议 products.csv） → 段 2 · 2–4 个代表件厚前景 + 有据本地自建补缺 + 拐点一前景专审 → 段 3 · 全族批扩 + 拐点二横比收口与双出口交付`

- 首件通过自检不代表其共享分配、代理选择或缩放律自动适用于全部产品；扩展中发现的新共享结构经 `enterprise/shared-facts.json` 触发 `needs_recheck`，核实后用 `ack --version <N> --note` 记录结论（优先共享认识再判是否共享数值，允许确认属合理差异后保留原值）。
- **局部验证与根错重构**：日常修订优先局部验证与增量修正；一旦发现功能单位、组织边界或核心工艺路线存在根性错误，该重构就重构，不靠外围补丁掩盖结构失配。
- **非阻塞式科学讨论（HITL）**：硬停机仍仅限 [AGENTS.md](../../../../AGENTS.md) 中的 2 类（远端平台写入/远端共享 Flow 创建、法人或边界根本歧义）。其余四类高价值科学议题——**实质方向选择、公开资料难辨的专业判断、企业整体认识突变、值得研究的共性机会**——默认边推进边按需写入 `enterprise/questions.md` 同步给用户（无数量配额）；人在场随时拍板，人不在场或协议 A 下绝不阻塞，且不得把 AI 自身的检索与核验责任转嫁给人。
- 检索、脚本编写调试、本地有据自建过程与验证、单位换算、校验排错、代理比选与自检均由 Agent 内部完成；若实际发生科学层面外部介入，保留原生对话并在 `record/human_log.jsonl` 如实登记。

---

## 2. 版本迭代（`vN → vN+1`）与整改清单摄取

根据外部独立评价仓（`tiangong-lca-evaluation`）反馈启动修订时：

1. **只读摄取整改清单**：读取外部评价仓生成的 `remediation_backlog.json`（只读消费，不回改外部仓，也不将历史评议混入新交付数值）：

   ```json
   {
     "schema": "lca-remediation-backlog/1",
     "study_id": "demo-v1",
     "company": "示例企业",
     "production_version": "v1",
     "evaluator_version": "7.1.0",
     "items": [
       {
         "id": "REM-001",
         "aspect_id": "II_completeness",
         "standard_refs": ["ISO14044-4.2.3.6", "PEF-4.6"],
         "products": ["P1"],
         "severity": "S3",
         "impact_share_est": 0.24,
         "root_cause": "background_db_gap",
         "issue_type": "finding:incomplete",
         "summary": "材料上游使用全球均值的背景代理且未做进一步核查",
         "remediation_action": "检索本土工艺/环评披露或通过 --background 比选替换更匹配过程",
         "refs": ["models/P1__A1-C4__baseline/prepared.json"]
       }
     ]
   }
   ```

   `severity` 取值 `S3|SU|S2|S1|S0`（依次为阻断/关键缺口、不确定性待核、重要缺陷、一般改进、提示性记录）；`aspect_id` 取 6 个规范键（`I_significance` / `II_completeness` / `III_data_quality` / `IV_modelling` / `V_uncertainty` / `VI_enterprise_consistency`）；`root_cause` 取 4 个规范枚举（`foreground_evidence_gap` / `foreground_modeling_error` / `background_db_gap` / `unspecified`）。
2. **按 `root_cause × aspect_id` 分流与实质修订**（按 `severity` 与 `impact_share_est` 排序，保留仍然成立的旧认识，不把无关修改混入同一版本）：

   | `root_cause` / 触发方面 | 优先分流至 M1 决策方案与工具 | 避免的误区 |
   |---|---|---|
   | `foreground_evidence_gap`（常涉 `II`/`III`/`VI`） | [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 1、3 节（原件四要素拆解、物理夹逼）+ [lca-production-review](../../lca-production-review/SKILL.md) 第 1–2 节（按主张形式与物理临界量定调查深度） | 切忌无视原件口径硬凑点值；若确属 `not_disclosed`/`access_restricted`，诚实收窄断言 |
   | `foreground_modeling_error`（常涉 `II`/`IV`/`V`） | [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 4–6 节（多功能/回收分离、修订分流、随机配对与 1:1 过桥边）+ `bin/lca-work compare` 全轴反查 | 切忌原地覆写未升版或换 UUID 破坏配对；修改后必查伴随偏移与旧真知保持 |
   | `background_db_gap`（常涉 `I`/`II`/`III`） | [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 2 节断链四级处理梯队（首选本地有据物理自建原子单元过程并登记 `enterprise/db-candidates.md` / 分层替换与补工序拼接 / 诚实截断 + 单碳分层）+ `bin/lca-work inspect --background` | **严禁跨物质按 GWP 线性缩放全部基本流造毒代理，绝不编造基本流或展平隐匿边界**；有据优先本地自建，无据则诚实截断或收窄声明 |
   | `VI_enterprise_consistency` / 共享参数 | `bin/lca-work project shared-fact set/ack` + `bin/lca-work compare cross` 跨产品联合校验 | 避免总账反推循环自洽或漏登共享事实受影响产品 |
3. **共享事实联动**：凡涉及企业共用参数变更，通过 `bin/lca-work project shared-fact set` 更新 `enterprise/shared-facts.json`（核心值/单位/来源变更自动递增 `version` 并标记新旧 `products` 并集 `needs_recheck`，仅改覆盖产品自动标记增删差集），传播的是复核必要性而非机械强改；复算或确认差异合理后用 `shared-fact ack --version <N> --note` 销号，防止旧版复核误消新版红点。
4. **自检与升版冻结**：运行 `bin/lca-work inspect`（含 `--hygiene`，按需配合 `--materiality`）与 `bin/lca-work compare`，本地自建过程用原生 `tiangong-lca dataset process validate --input <file>` 体检（`bin/lca-work gate --strict` 仅用于获批远端入库），操作者侧用新标签 `infra/bin/trace.py capture --related-to <旧标签>` 留痕，再用 `bin/lca-work release` 冻结 `vN+1` 并按需 `export-pkg`。

---

## 3. 输入证据溯源阶梯（`E1–E5`）与来源域

> **边界说明**：`E1–E5` 与来源域仅作为生产侧输入溯源元数据，用于定位薄弱环节，不是 PEF、US EPA、ILCD、ISO 14040/14044 或 GB/T 24040 等正式评价标准的替代品。

| 等级 | 含义 | 典型来源 |
| --- | --- | --- |
| `E1` | 厂级/产线级原始实测、经审计披露或法定监测数据 | 经审计年报/ESG 实测能耗表、环评验收监测、排污许可执行报告、第三方核查 EPD |
| `E2` | 同企业/同集团公开工艺规格书、技术文件或针对该工艺的直接计量文献 | 产品规格书、工艺专利实测实施例、同行评审 SCI 针对该具体工艺的实测清单 |
| `E3` | 行业协会统计、国家/区域标准因子、同地域同工艺高质量公开 LCI 过程 | 国家电网区域因子、行业清洁生产标准、地域与工艺高度匹配的公开背景数据集 |
| `E4` | 跨地域/跨工艺替代代理（Proxy）、近似背景匹配或工程反推衍生值 | 全球平均替代本土工艺、相似材料近似匹配、基于化学计量或理论能耗反推 |
| `E5` | 强建模假设、粗略类比、缺省估算或弱单源占位 | 无厂级证据的寿命假设、粗略运距缺省值、单源未交叉核实的估测 |

来源域标签（`source_domain`）：`D`（企业官方/法定披露）、`E`（外部独立文献/监管/公开库）、`derived`（经透明公式或守恒推导）、`proxy`（工艺/地域/时期/规格代理）、`assumption`（显式声明边界的建模假设）。

---

## 4. 数据权利矩阵与可访问性状态

所有原始证据登记在 `enterprise/evidence-registry.json`（`schema: "lca-evidence-registry/1"`），记录路径、SHA-256、`E1–E5`、来源域、可访问性状态及 7 项布尔权利字段：

| 权利字段 | 含义与机器行为 |
| --- | --- |
| `redistribution_allowed` | 是否允许对外再分发原始文件 |
| `external_upload_allowed` | 是否允许随交付包导出；为 `false` 时 `bin/lca-work inspect --hygiene` 拦阻且 `export-pkg` 自动剔除并在 `notes/excluded_restricted_sources.json` 留痕 |
| `derived_metrics_allowed` | 是否允许保留与引用由此来源推导的汇总指标或参数 |
| `commercial_db_restricted` | 是否源自受限商业库（遵循 [data-rules.md](../../lca-modeling-decisions/references/data-rules.md) 禁抄录约定） |
| `confidential_nda` | 是否受企业保密协议或内部受限约束 |
| `personal_data_present` | 是否包含个人身份信息或联系方式 |
| `third_party_copyright` | 是否存在第三方版权全文分发限制 |

分开记录两种不可得状态，并复用负面调查结果（把已查渠道、检索范围与时间顺手记入 `enterprise/overview.md` 或 `evidence-registry.json`，候选缺段同样留痕，避免重复空搜）：
- `access_restricted`：来源客观存在，但因登录墙、付费墙、反爬/CAPTCHA 或权限受阻无法抓取（保留 URL/DOI 与出处）。
- `not_disclosed`：经多渠道公开检索核实，企业与法定平台确未披露该项信息（记录已查渠道与范围）。

---

## 5. 调查信号与决策边界收束判据

**核心原则**：调查深度和规范严格度，取决于准备写进结论里的科学断言强度。

### 值得优先追查的信号（用于定位，不替代科学判断）

- 任一影响轴上的高贡献过程或未匹配复核记录的高贡献项（参考信号如占比 `>= 5%`，特别是 `E4`/`E5` 或 `coverage_scope` 为 `process_level_unscoped` / `unannotated` 的项）；
- 工艺和物质关系上应存在、但当前占比很低甚至为 `0` 的潜在缺项或物料身份错配；
- 未解释的物料、元素、水分或能量平衡失衡，或原生截断端口缺少处置说明；
- 明显的地域、技术路线、电力结构、寿命或时间口径错配。

### 如何判断调查已经足够（决策边界倒推）

问一句：**“要支撑（或推翻）准备写进结论里的那句话，这个未知量需要被约束到什么范围？”**

1. **区间落在决策边界同一侧 → 可以收束**：即使参数仍有不确定性，只要有据的合理上下界不改变当前具体判断（例如“是否主导”或某条件下的排序方向），对该判断即可收束。
2. **区间跨过决策边界且短期无新资料 → 下调结论强度并收束**：查清缺失的具体资料及原因（`access_restricted` / `not_disclosed`）后，直接把主张收缩到证据支持的范围（如退回条件性判断、区间结论或开放不确定性），不为追求形式精确而强凑代理。
3. **未解释问题足以推翻主要主张且仍有线索 → 继续深挖**：先核查驱动该指标的具体交换，再经更细披露（环评、排污许可、专利实施例、供应链公告）、`bin/lca-work inspect --background` 横向比选或细化关键单元过程补强。

说明：`bin/lca-work inspect --materiality` 为纯提示诊断（不影响退出码），`round2_checked` 仅记录曾开展过过程级核查，不自动证明所有受影响指标或交换均已有充分证据。

---

## 6. `self_eval/` 隔离与最小稳定交付包布局

- **自检隔离**：`bin/lca-work inspect --self-eval-out` 产物、根因排查笔记与内部反方自质疑草稿统一保存在 `self_eval/`（权限 `0700`），不混入 `models/`、`evidence/` 或数值声明表。
- **最小稳定交付包**（`bin/lca-work release export-pkg <企业> <版本> --out <目录>`，对接外部评价仓 `intake --dir`）：

```text
<out_dir>/
  manifest.json                         # schema: "lca-delivery-pkg/1"（含 company/version/branch/boundary/
                                        # indicators/background_db/release_sha256/products/models/declared_claims/history）
  models/<case_id>/                     # 规范化三件套 prepared.json、result.json、calc_lcia.json 及可选 values.json
  evidence/                             # 经 SHA-256 核验且允许外传的证据原件
  notes/
    README.md                           # 脱敏后的版本发布说明
    supplements/                        # 封存交接附件
    [excluded_restricted_sources.json]  # 标为 external_upload_allowed=false 被剔除文件的审计清单
    [excluded_unassigned_models.json]   # 当计划声明 expected_models 时，活跃任务下未归属旧快照目录的排除清单
  history/events.jsonl                  # 脱敏生产事件流（原始哈希锚定在 manifest.json）
  [self_eval/]                          # 仅显式传入 --include-self-eval 时包含
```

导出先在同父级 `0700` 临时目录组装，并在原子重命名前执行 `bin/lca-work inspect --hygiene` 零泄露校验；存在泄露项时中止且不写出目标目录。`export-pkg` 要求在 `plan` 或命令行显式声明 `boundary` 与 `indicators`，不做静默默认回填；`check`/`freeze` 会对未消号的 `needs_recheck` 与 `questions.md` 未决项给出非阻断提醒（允许有条件交付并如实披露）。
