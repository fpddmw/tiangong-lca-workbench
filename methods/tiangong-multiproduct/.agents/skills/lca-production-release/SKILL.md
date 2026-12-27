---
name: lca-production-release
description: 核验企业多产品研究认识、模型、数值、证据与最终声明的一致性，完成盘点、版本选择、不可变冻结与最小稳定交付包导出。仅用于本地工程交付。
---

# 让接收方能够还原研究结论的交付规范

在运行工作区使用 `bin/lca-work release`（仓内外部实验操作者另保留 `infra/bin/lca-release`），自治边界见 [AGENTS.md](../../../AGENTS.md)，分轮推进与收束判断见 [lca-research-planning](../lca-research-planning/SKILL.md)，命令与字段细则见 [命令参考](../lca-production-review/references/checks-cli.md)。

**交回对话、盘点和阶段归档都可以继续研究；只有委托需要交付且本版研究范围已经明确时，才准备冻结。** 明确需要的阶段版可以先交，仍在推进的工作继续留在计划中。交付 Skill 不代替建模者改数——发现内容错误时回到对应工作项修订，再生成一致的新版本，绝不覆写历史冻结版，不开展正式独立评议或写远端。

- **轨迹快照边界（杜绝手造 `t*` 与冻结死锁）**：由你确认本版交付内容、产品分母、算例、原件与声明；需要宿主轨迹时，请外部操作者采集并返回真实快照标签（如 `s0`、`s1`），再由你写入 `plan.json` 的 `tasks` / `materials` / `timeline`。**隔离工作区不提供宿主采集器，严禁在 `trajectory/` 下手造快照目录、清单、事件或标签**。未观测到的部分如实说明。

## 冻结前必须回答的一致性原则

从原始委托逐项看本次交付究竟回答了什么。站在只拿到交付包的接收方视角，抽一条关键主张追回对应产品、单位、边界、模型版本、有效活动、参数推导与原件。**明确区分三层可核查性：① 能从现成矩阵再求解、② 能从原始材料完整重建生成过程（无外部 `/tmp` 依赖或未解析聚合黑盒）、③ 能独立核实物理解释**；只能达到其中一层时，在声明与限制中如实写清。对发生修订的共用量，排查旧数字是否仍残留在备注、对比表、摘要或后续模型。

- **范围与用途**：依据原委托维护完整产品分母，分产品、工艺、指标与具体主张说明使用条件（同一模型可能支持总量估计但不支持内部归因或排序）。探索性情景不静默替代原基线；支持按成熟度阶段增量冻结与**分层交付真实声明**，但不得以当前工作区目录反推已完成全部委托。
- **值与解释同版（单一事实源与冻结前核对）**：最终候选版冻结之前，可运行 `bin/lca-work audit --root projects/<企业> --plan <计划路径> --facts-out projects/<企业>/self_eval/release-facts.json` 与 `bin/lca-work release check` 提前暴露确定性冲突（同 `UUID@version` 冲突、悬空/受限/`self_eval` 声明引用）并核对客观批量统计（声明算例与清单内产品 ID 覆盖、截断区间、DQI 计数、同值或成比例向量、配对情景反向变化）。直接从同一版计算结果（若已导出 `release-facts.json`，一并对照核验）生成/核对产品汇总表、`declared_claims` 及自由文本；按实际指标清单区分缺表征因子、无活动清单、正负抵消与真实零值；声明冲突时先查清对应版本再修订或撤回。
- **可核查性**：将自建前景与补缺 TIDAS 原件存入受归档的活跃任务独立子目录（如 `runs/<工作项>/work/processes/` 或 `runs/<工作项>/refs/`），从实际导出包 `delivery/vN/evidence/` 查回。受限资料按 `evidence-registry.json` 权利处理并披露可核查范围。**工作区有文件、矩阵已非零使用、接收方在包内读得到**三件事分别核对。
- **既有交付字段**：沿用 `expected_models`、`declared_claims`、`scope`、`limitations`、`background_db` 与现有附件入口，不引入新的质量总分或强制枚举。`check`/`freeze` 对未销号 `needs_recheck` 与 `enterprise/questions.md` 未决项给出非阻断提醒，允许有条件交付，但不得掩盖原委托必答项缺失。
- **公共库候选（宁缺毋滥）**：有据、可独立描述且具复用价值的本地自建原子单元过程登记到 `enterprise/db-candidates.md`；**候选登记、格式校验通过、公共库人工审定与授权远端写入**四件事严格区分，没有合适候选时无需为凑数量造过程。
- **外部整改修订纪律**：外部盲评整改清单是可追查的问题来源，按科学影响与共享关系合并同根问题，保留可复查反证，**禁止为了减少意见条数直接删除原委托中的主张**。

---

## 盘点、计划编写与不可变冻结流程

仅本企业主会话或明确授权的交接负责人可以正式冻结和登记；新计划显式声明 `release.project`、`release.version`、`release.owner`、`background_db`（`name`、`snapshot`）与 `expected_models`。只读核验旧包不改变旧版本，不得轮询到首个版本就代另一会话收件。

1. **盘点**：运行 `bin/lca-work release inventory 企业代号`。检查未归档文件、跨标签复用、主子线程及后续自检；按产品逐个核对模型、共用过程、资料、结果及替代关系。缺档按 [轨迹说明](references/trajectory.md) 在操作者侧用 `infra/bin/trace.py` 补抓新标签，无法恢复时在计划中写明限制。
2. **编写冻结计划**：`aliases` 列企业全称与无歧义简称；优先递增版本 `v1`、`v2`；显式声明顶层 `boundary` 与 `indicators`，并确保 `plan.products` 对齐原委托或 `enterprise/products.csv` 的完整研究分母（未建模产品保留在 `products` 中标清状态，勿静默删减）。`tasks` 必须覆盖盘点全集（`active` 指向采用标签与产品，`history` 指向保留旧任务，`excluded` 说明未交付原因）。工作区比选中标签更新时先补档，刻意采用历史版才填 `historical_basis`。`supplements` 仅接受项目根目录 `projects/<企业>/` 下**无路径分隔符的顶层文件名**（`.md`/`.json`/`.html`），勿收录凭据或无关资料。

```json
{"release":{"project":"firm","version":"v1","owner":"main-session-id"},"aliases":["示例企业有限公司","示例企业"],"scope":"本版厂门交付，限定年份、单位、边界与分层范围","background_db":{"name":"tiangong-ef31","snapshot":"2026-12"},"products":[{"id":"panel","unit":"件"}],"tasks":{"build":{"role":"active","label":"t0","products":["panel"],"depends_on":[],"reason":"首次交付"}},"materials":["t0"],"timeline":["t0"],"supplements":[],"interventions":[]}
```

3. **时间线与原件选择**：`materials` 选企业来源所在标签；`timeline` 只选允许摘录的生产范围，缺失时填 `[]` 与 `timeline_limitation`（勿将旧评议混入当前时间线）。
4. **核对、冻结与登记**：
   - 运行 `bin/lca-work release check 企业代号 计划路径`，逐条核实 warnings 与未解缺件；
   - 确认后运行 `bin/lca-work release freeze 企业代号 v1 计划路径 --owner 主会话标识`（版本不可覆盖）；
   - 运行 `bin/lca-work release verify 企业代号 v1 指纹`，核验成功即在 `projects/.release-index/企业代号/版本.json` 登记名称、版本与指纹（已有冻结包缺中文别名可在 `verify` 末尾追加 `--alias "全称" --alias "简称"`；绝不现算待核文件指纹冒充原交付值）。

---

## 按预期清单核对交付

从原始委托逐产品列出预期计算，在计划中写清 `expected_models`（每阶段、情景、版本一行），不要只从现存 `prepared.json` 反推：

```json
{"expected_models":[{"label":"t0","directory":"runs/build/work/model-a","product":"panel","stage":"A1-A3","scenario":"baseline","role":"baseline","revision":"v1","values":"runs/build/work/base-values.json"}]}
```

没有矩阵的声明资料仍需保留产品、单位、边界与汇总值；复用旧版报告中的比较结论、排序、概率或核验声明前，务必核实其依赖的版本、背景、对手产品与输入是否变化，依赖已变时重算更新或明确标为历史发现。交付说明单列模型未交、归属待核、零表征与主动截断，并写明本版拟支持的科学主张（`declared_claims`）、跨产品比较命题及适用边界。生产自检与独立反证隔离保存在 `self_eval/`，不混入原始材料与数值汇总。

---

## 导出最小稳定交付包（`export-pkg`）与接收方抽验

冻结并核验 `releases/<版本>/delivery.json` 后，按需导出可直接对接外部评测仓 `intake --dir` 的最小稳定交付包（目录布局见 [默认契约与权利](../lca-production/references/production-defaults.md)）：

```sh
# 按本版实际冻结边界与指标集显式填写（plan 或 CLI 均未声明时 export-pkg 会报错，不做静默默认回填）
bin/lca-work release export-pkg 企业代号 v1 --out /path/to/pkg-v1 \
  --boundary cradle-to-gate --indicator EF3.1-25 \
  --background-db-name tiangong-ef31 --background-db-snapshot 2026-12
```

- **完整性、权利过滤与原子零泄露门禁**：从已冻结 `delivery.json` 复验指纹与 `assemble(..., live=False)`，逐文件核验 SHA-256 并规范化输出 `models/<case_id>/{prepared.json,result.json,calc_lcia.json}`；自动收录 `materials` 快照中允许外传的 `enterprise/{products.csv,overview.md,db-candidates.md,shared-facts.json}` 及脱敏 `enterprise/evidence-registry.json` 至 `evidence/enterprise/`；自动剔除 `external_upload_allowed: false` 文件并记入 `notes/excluded_restricted_sources.json`；默认排除 `self_eval/`（仅显式 `--include-self-eval` 包含）；硬拦截包内 TIDAS 同 `UUID@version` 内容冲突及 `declared_claims.evidence_refs` 悬空/受限/`self_eval` 引用；导出脱敏 `history/events.jsonl` 并在 `manifest.json` 锚定原始哈希；原子重命名前在 `0700` 临时目录执行零泄露校验，存在泄露立即中止且不写出目标目录。
- **未归属模型隔离与外部接收方视角 8 项抽验**：计划声明 `expected_models` 时，`export-pkg` 默认只导出已声明的现行模型，将活跃任务下未声明历史快照目录记入 `notes/excluded_unassigned_models.json`。导出完成后可运行 `bin/lca-work audit --package <pkg> --strict`，并站在**只拿到交付包的接收方视角**抽检：
  1. `manifest.json["models"]` 的算例总数、每行 `product`/`stage`/`scenario`/`revision` 标签及 `background_db` 是否准确；
  2. **自建 TIDAS 原件归档与入包核查**：确认所有自建前景与补缺原子单元过程 JSON 均存于受归档活跃任务独立子目录（如 `runs/<工作项>/work/processes/` 或 `runs/<工作项>/refs/`，避免混放在未列入 `expected_models` 的废弃计算目录内被抑制，也不要散落在未归档根目录或 `history`/`excluded` 任务），且实查 `delivery/vN/evidence/` 确已收录对应原件；
  3. **深度分层与说明同版落地**：核查不同交付深度与适用边界是否通过 `plan.scope`、`release.limitations`、`declared_claims` 或顶层 `supplements` 落地（注：`delivery/vN/notes/README.md` 由 `freeze` 从 `plan` 自动生成，勿手工篡改冻结后文件），不靠改写文案掩盖未扩展的代理缺口；
  4. **公共库候选清单与证据台账导出路径正确**：核查 `enterprise/db-candidates.md` 与 `enterprise/evidence-registry.json` 已随 `materials` 快照自动进入 `delivery/vN/evidence/enterprise/`（如需同时作为顶层交接附件，仍可复制到项目根 `projects/<企业>/db-candidates.md` 并在 `plan["supplements"]` 填入无 `/` 的顶层文件名 `"db-candidates.md"` 导出至 `notes/supplements/`）；
  5. `notes/excluded_unassigned_models.json` 与 `notes/excluded_restricted_sources.json` 是否符合预期；
  6. `declared_claims`、产品汇总表与自由文本备注是否来自同一版结果、完整保留假设限定语（未把多因素联合差异缩写成单因素结论，也未残留已更新参数的旧数字）；
  7. 拆包或派生过程（如厂界模型、情景副本）的元数据文本（功能单位描述、地域代码、参考年份）是否残留旧对象文案；
  8. `declared_claims` 仅引用核准交付区（`models/`、`notes/`、`evidence/`）内可独立复核的依据，**绝不引用被隔离的 `self_eval/` 内部文件**；全称陈述按实际矩阵逐产品核清覆盖数，不凭局部代表外推全族。

依据 [轨迹说明](references/trajectory.md) 在修改前后用不同标签采集，同一任务继续列入并用 `--related-to` 建立关联。工具调用只有指针时保留关键命令脱敏参数、选择依据与可核输出文件，禁止事后推测填补宿主缺失记录。
