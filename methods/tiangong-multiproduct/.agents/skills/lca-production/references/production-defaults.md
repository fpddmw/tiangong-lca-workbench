# 企业多产品 LCA 默认契约、证据与权利约定

本文件维护 M1（`tiangong-multiproduct`）在委托未显式指定时的默认边界、证据溯源、权利矩阵、外部整改摄取及最小交付包结构。工作区中 `task.md` 或显式委托书的目标、范围、产品、边界与指标要求高于本文件默认值。研究规划与综合推进见 [lca-production](../SKILL.md)，专业建模取舍见 [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md)，科学反证见 [lca-production-review](../../lca-production-review/SKILL.md)。

---

## 1. 未显式指定时的默认口径

| 维度 | 默认约定 | 说明 |
| --- | --- | --- |
| 产品目录与谱系 | 明确给定时完整继承；开放委托时自主调研起草 | 委托未外给目录时，由研究者调研公开资料起草 `enterprise/products.csv`（保留 `family,role,depth,shared_with,limitations` 等列）并交代覆盖依据与遗漏风险；明确给定时完整保留原分母。 |
| 系统边界与指标 | 依据委托用途与可得证据诚实界定 | 无显式边界要求时，根据产品用途与证据可得性界定厂门（`cradle-to-gate`）或全生命周期（`cradle-to-grave`），**不为了追求最大阶段范围而虚构使用与生命末期情景**；优先按实际有效方法清单覆盖多指标，缺失证据时分指标诚实说明适用范围。 |
| 深度分层 | 随研究问题与证据可得性自然分层 | 核心工艺链与承载关键比较的模型优先做透；边缘或资料稀缺产品按可得证据分级交付并写清受影响的用途，**绝不为凑满全目录强行嫁接假代理**，也不以笼统“筛查级”掩盖本可查证的核心缺口。 |
| 本地研制与远端边界 | 本地离线研制完全放开；远端写入单独授权 | 本地有据自建前景与缺失中间品原子单元过程、本地候选 Flow 与 `Source`（`01.01.000`）无需停机，用原生 `tiangong-lca dataset process validate` 体检，具复用价值者随手记入 `enterprise/db-candidates.md`；仅 `bin/lca-work persist` 与远端共享 Flow 创建（`state_code=0`）须先获授权并通过 `bin/lca-work gate --strict`。 |

---

## 2. 外部盲评修订（`vN → vN+1`）与整改清单摄取

根据外部独立评测仓 `tiangong-lca-evaluation` 反馈启动修订时，只读摄取 `remediation_backlog.json`（不回改外部仓，不将外部评议混入新交付数值）：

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
      "summary": "关键中间品使用全球均值近似代理且未作进一步工艺调查",
      "remediation_action": "调查本土工艺资料或在证据允许条件下重建本地单元过程并比选背景",
      "refs": ["models/P1__A1-C4__baseline/prepared.json"]
    }
  ]
}
```

`severity` 取 `S3|SU|S2|S1|S0`；`aspect_id` 取 `I_significance`–`VI_enterprise_consistency`；`root_cause` 取 `foreground_evidence_gap`、`foreground_modeling_error`、`background_db_gap`、`unspecified`。

修订遵循四条原则：
1. **按科学根因与共享关系合并追查**：按 `severity`、`impact_share_est` 与跨产品共享影响排序，同根问题一次查透；**禁止为了减少意见条数直接删除原委托中的主张**。
2. **分流至对应专业决策**：
   - `foreground_evidence_gap` → 查 [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 1–2 节（工艺重建与证据约束范围）及 [lca-production-review](../../lca-production-review/SKILL.md)（临界值与反证）；
   - `foreground_modeling_error` → 查 [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 4–6 节（总账/分配、参照拆解、修订分流与随机配对）并用 `bin/lca-work compare` 全轴核查伴随变化；
   - `background_db_gap` → 查 [lca-modeling-decisions](../../lca-modeling-decisions/SKILL.md) 第 3 节（积极调查并按证据条件本地物理自建、局部补工序或并列情景，不轻易截断；严禁跨物质按单一 GWP 缩放整套基本流）并用 `bin/lca-work inspect --background` 核对；
   - `VI_enterprise_consistency` / 共享参数 → 用 `bin/lca-work project shared-fact set/ack` 与 `bin/lca-work compare cross` 联动复核并核查受影响比较结论。
3. **保留仍然成立的旧真知**：更新共享事实后用 `shared-fact ack --version <N> --note` 记录核查结论（传播的是复核必要性，不机械强改合理差异），同步排查文字备注与对比表中的过时数值。
4. **本地工程核验与升版冻结**：运行 `bin/lca-work inspect`（含 `--hygiene`，按需 `--materiality`）、`bin/lca-work compare`，本地自建过程用原生 `tiangong-lca dataset process validate --input <file>` 体检（`bin/lca-work gate --strict` 专用于获批远端入库，不用于常规本地冻结）；操作者侧用新标签 `infra/bin/trace.py capture --related-to <旧标签>` 留痕，经 `bin/lca-work release` 冻结 `vN+1` 并按需 `export-pkg`。

---

## 3. 输入证据溯源阶梯（`E1–E5`）与来源域

> **边界说明**：`E1–E5` 与来源域仅用于生产侧溯源与定位薄弱环节，不是 PEF、US EPA、ILCD、ISO 14040/14044 或 GB/T 24040 等正式评价标准的替代品。**来源文件等级与具体参数被约束的程度必须分开判断**——一份 `E1` 集团总账并不能直接替代具体产线的单耗实测；公开 EPD、第三方规格汇总站、行业环评代理与工程参数化估算**不得越级标为 `E1/E2` 一次实测**，须如实归入 `E3–E5` 或标明二次/推算口径。

| 等级 | 含义 | 典型来源 |
| --- | --- | --- |
| `E1` | 厂级/产线级原始实测、经审计披露或法定监测数据（须有可定位原件与边界） | 经审计年报/ESG 实测能耗表、环评验收监测、排污许可执行报告（不含未核实原始 PDF 的转抄摘录或工程估算） |
| `E2` | 同企业/同集团官方原始工艺规格书、技术文件或针对目标工艺的直接计量文献 | 厂商官方产品规格书、工艺专利实测实施例（需核量产适用性）、同行评审实测清单（第三方聚合站与通用 EPD 归 `E3` 及以下） |
| `E3` | 行业协会统计、国家/区域标准因子、同地域同工艺高质量公开 LCI 过程 | 国家电网区域因子、行业清洁生产标准、地域与工艺高度匹配的公开背景数据集 |
| `E4` | 跨地域/跨工艺替代代理、近似背景匹配或工程反推衍生值 | 全球均值替代本土工艺、相似材料近似匹配、基于化学计量或理论能衡反推 |
| `E5` | 强建模假设、粗略类比、缺省估算或弱单源占位 | 无厂级证据的寿命假设、粗略运距缺省值、单源未交叉核实的估测 |

来源域标签（`source_domain`）：`D`（企业官方/法定披露）、`E`（外部独立文献/监管/公开库）、`derived`（经透明公式或守恒推导）、`proxy`（工艺/地域/时期/规格代理）、`assumption`（显式声明边界的建模假设）。

---

## 4. 数据权利矩阵与不可得状态

原始证据登记在 `enterprise/evidence-registry.json`（`schema: "lca-evidence-registry/1"`），记录路径、SHA-256、`E1–E5`、来源域、可访问性状态及 7 项布尔权利字段：

| 权利字段 | 含义与机器行为 |
| --- | --- |
| `redistribution_allowed` | 是否允许对外再分发原始文件 |
| `external_upload_allowed` | 是否允许随交付包导出；为 `false` 时 `bin/lca-work inspect --hygiene` 拦阻且 `export-pkg` 自动剔除并在 `notes/excluded_restricted_sources.json` 留痕 |
| `derived_metrics_allowed` | 是否允许保留与引用由此来源推导的汇总指标或参数 |
| `commercial_db_restricted` | 是否源自受限商业库（遵循 [data-rules.md](../../lca-modeling-decisions/references/data-rules.md) 禁抄录约定） |
| `confidential_nda` | 是否受企业保密协议或内部受限约束 |
| `personal_data_present` | 是否包含个人身份信息或联系方式 |
| `third_party_copyright` | 是否存在第三方版权全文分发限制 |

四类资料缺失状态须分开记录，并顺手留痕已查渠道与范围以复用负面调查：
- **未查完**：受当前时间或算力所限尚未深入排查，**不得直接记为 `not_disclosed`**；
- **`access_restricted`**：来源客观存在，但因登录墙、付费墙、反爬或权限受阻无法抓取（保留 URL/DOI 与出处）；
- **`not_disclosed`**：经多渠道公开检索核实，企业与法定平台确未披露该项信息（记录已查渠道与范围）；
- **不适用**：该工序或流在该产品/边界下物理上不存在。

---

## 5. `self_eval/` 隔离与最小稳定交付包布局

- **自检隔离**：`bin/lca-work inspect --self-eval-out` 产物、根因排查笔记与内部独立复核草稿统一保存在 `self_eval/`（权限 `0700`），绝不混入 `models/`、`evidence/` 或数值声明表；采用其中结论后须在正式工作材料中留下原证与推导。
- **最小稳定交付包**（`bin/lca-work release export-pkg <企业> <版本> --out <目录>`，对接外部评价仓 `intake --dir`）：

```text
<out_dir>/
  manifest.json                         # schema: "lca-delivery-pkg/1"（含 company/version/branch/boundary/
                                        # indicators/background_db/release_sha256/products/models/declared_claims/history）
  models/<case_id>/                     # 规范化三件套 prepared.json、result.json、calc_lcia.json 及可选 values.json
  evidence/                             # 经 SHA-256 核验且允许外传的证据原件、活跃任务自建原件及脱敏 enterprise/ 台账（含 evidence-registry.json 与 db-candidates.md）
  notes/
    README.md                           # 由 freeze 从 plan 自动生成并脱敏的发布说明（勿手工篡改）
    supplements/                        # 封存交接附件（源须为项目根无路径分隔符的顶层文件）
    [excluded_restricted_sources.json]  # external_upload_allowed=false 被剔除文件的审计清单
    [excluded_unassigned_models.json]   # 计划声明 expected_models 时未归属旧快照目录的排除清单
  history/events.jsonl                  # 脱敏生产事件流（原始哈希锚定在 manifest.json）
  [self_eval/]                          # 仅显式传入 --include-self-eval 时包含
```

导出先在同父级 `0700` 临时目录组装，并在原子重命名前执行 `bin/lca-work inspect --hygiene` 零泄露校验；存在泄露项时中止且不写出目标目录。`export-pkg` 要求在 `plan` 或命令行显式声明 `boundary` 与 `indicators`，不做静默默认回填；`check`/`freeze` 对未销号的 `needs_recheck` 与 `questions.md` 未决项给出非阻断提醒（允许有条件交付并如实披露）。
