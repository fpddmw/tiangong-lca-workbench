---
name: lca-production-release
description: 整理企业多产品 AGY 或 Codex 多轮生产交付，核档、选择版本、冻结只读成果并交接给独立研究侧。仅用于本地工程交付。
---

在运行工作区使用 `bin/lca-work release`（仓内外部实验操作者另保留 `infra/bin/lca-release`）。遵循 [AGENTS.md](../../../AGENTS.md)。用户要求盘点时仅 inventory 和 check；明确交付或阶段收口时才冻结。支持**按成熟度增量冻结与分层交付真实声明**——代表件与核心工艺站稳即可冻结当前版本，衍生或边缘产品的深度分层与缺口在 `limitations` 中诚实写明，不必硬等全目录凑齐。`check`/`freeze` 会以非阻断提醒列出未消号的 `needs_recheck` 与 `enterprise/questions.md` 未决事项，允许有条件交付，但须在交付说明中如实披露。不要开展独立评议、修改模型、清理历史或写远端。

仅本企业的主会话可以正式冻结和登记。读[命令参考](../lca-production-review/references/checks-cli.md)。新计划显式写 release.project、release.version、release.owner 和 expected_models。owner 填本次负责的主会话标识，核实项目和目标版本与委托一致。只读核验旧包不改变旧版本。不得轮询到第一个版本就代另一会话收件。

1. 运行 `bin/lca-work release inventory 企业代号`。检查 unarchived、跨标签复用、主子线程及后续自检。标签只包含当时选择的任务。按产品逐个核对采用的模型、共用过程、资料、计算结果及替代关系。缺档按 [trajectory.md](references/trajectory.md) 在操作者侧用 `infra/bin/trace.py` 补抓新标签，无法恢复时标明限制。
2. 在项目本地编写计划。aliases 列出企业全称和用户常用的无歧义简称，企业代号自动可用。优先采用递增版本 v1、v2。下例的标签、任务均为示例。tasks 必须覆盖盘点全集。active 指向采用的标签及产品，history 指向保留的旧任务，excluded 说明未交付原因。工作区比选中标签更新时先补档，刻意采用历史版才填 historical_basis。补充文件只作交接附件，勿收录凭据或无关资料。
   
```json
{"release":{"project":"firm","version":"v1","owner":"main-session-id"},"aliases":["合成板材厂","合成板材"],"scope":"本版厂门交付，限定年份、单位与范围","background_db":{"name":"tiangong-ef31","snapshot":"2026-12"},"products":[{"id":"panel","unit":"件"}],"tasks":{"build":{"role":"active","label":"t0","products":["panel"],"depends_on":[],"reason":"首次交付"}},"materials":["t0"],"timeline":["t0"],"supplements":[],"interventions":[]}
```

在 `plan` 中同步声明 `background_db`（`name`、`snapshot`），保证 `releases/<版本>/delivery.json` 与 `export-pkg` 产出的 `manifest.json` 保持单一真相源，避免双入口元数据分裂。

3. materials 选取企业来源所在标签。timeline 只选允许摘录的生产范围。记录用户提示、自检、其他反馈及会话混用，必要时先从原生宿主导出限定区间并单独归档。旧评议留在历史。缺失时用空数组及 timeline_limitation。
4. 执行 `bin/lca-work release check 企业代号 计划路径`。逐项说明未解缺件、任务覆盖及依赖。确认交付后运行 `bin/lca-work release freeze 企业代号 v1 计划路径 --owner 主会话标识`，再用 `bin/lca-work release verify 企业代号 v1 指纹`。向负责人交付 releases/v1/delivery.json 路径、独立核对的 SHA-256、限制及 README。版本不可覆盖。生产到此结束。


核验成功后同一条 verify 命令会在 projects/.release-index/企业代号/版本.json 登记名称、版本和指纹。核验失败不产生新登记。已有冻结包无需重做，用原先交付的指纹首次登记，若原计划缺中文名称，在 verify 命令末尾追加 `--alias "企业全称" --alias "简称"`。不要从待核文件现算指纹冒充原交付值。重复核验不能改写原登记。向用户报清企业名称、版本、指纹和缺档即可。不得替研究者开展或安排评价。

## 按预期清单核对交付

从本批原始委托逐产品列出预期计算，先核对再清理临时目录。将数值声明、实际程序及参数依赖与算例关联。若使用 --table，先生成再 capture，保持同一算例顺序。计划增加 expected_models 数组，每个阶段、情景、版本一行，例如

```json
{"expected_models":[{"label":"t0","directory":"runs/build/work/model-a","product":"panel","stage":"A1-A3","scenario":"baseline","role":"baseline","revision":"v1","values":"runs/build/work/base-values.json"}]}
```

列出缺失目录，勿只从现存 prepared.json 反推。没有矩阵的声明资料仍需保存产品、单位、边界和汇总值。保留每个原生计算三件套、外部并账项及总计，列明各自版本与未链接流的对应关系。复用旧版报告中的比较结论、排序、概率或核验声明前，先核实它们依赖的版本、背景与输入是否已改变；依赖已变时重算更新，或明确标为历史发现。交付说明中单列模型未交、归属待核、零表征和主动截断，并写明本版拟支持的具体科学主张（`declared_claims`）、跨产品比较命题及功能边界限制（仅陈述主张与限制，不替外部评价仓开展六大评价方面 × 国际/国家标准评议）。check 返回的 warnings 逐条核实，无法补齐的说明限制，核验只代表文件一致。生产自检与根因分析隔离存放在 `self_eval/`，原始材料与数值汇总保持可分离。

## 导出最小稳定交付包（`export-pkg`）

冻结并核验 `releases/<版本>/delivery.json` 后，按需执行以下命令生成可直接对接外部评价仓 `intake --dir` 的最小稳定交付包（结构见 [默认生产契约](../lca-production/references/production-defaults.md)）：

```sh
# 按本版实际冻结边界与指标集显式填写（plan 或 CLI 均未声明时 export-pkg 会报错，不做静默默认回填；分层或厂门交付勿照抄示例参数）
bin/lca-work release export-pkg 企业代号 v1 --out /path/to/pkg-v1 \
  --boundary cradle-to-grave --indicator EF3.1-25 \
  --background-db-name tiangong-ef31 --background-db-snapshot 2026-12
```

- **完整性核验**：从已冻结的 `releases/<版本>/delivery.json` 出发，先复验 `delivery.json` 指纹及 `assemble(..., live=False)`，再逐文件核验 SHA-256，并将 `native` 与 `flat` 模型统一规范化为 `models/<case_id>/{prepared.json,result.json,calc_lcia.json}`。
- **权利过滤与审计留痕**：凡在 `enterprise/evidence-registry.json` 中标为 `external_upload_allowed: false` 的文件自动剔除，并记录至 `notes/excluded_restricted_sources.json`；默认排除 `self_eval/`（仅在显式指定 `--include-self-eval` 时收入 `self_eval/` 子目录）。
- **脱敏轨迹导出**：读取冻结时间线快照的 `events.jsonl`，剥离本地绝对路径、凭据密钥与系统提示，输出标准化 `history/events.jsonl`，并在 `manifest.json["history"]["raw_session_sha256"]` 锚定原始快照事件哈希。
- **原子卫生门禁**：导出前在同父级 `0700` 临时目录组装，并在原子重命名前强制执行零泄露校验（等同 `bin/lca-work inspect --hygiene`）；存在任何泄露项立即中止且不写出目标目录。
- **未归属模型隔离与接收方视角抽验**：当计划声明了 `expected_models` 时，`export-pkg` 默认只导出已声明的现行模型，将活跃任务下未声明的历史快照目录记录至 `notes/excluded_unassigned_models.json` 而不混标为当版基线。导出完成后，站在**只拿到交付包的外部接收方视角**抽检八项：
  1. `manifest.json["models"]` 的算例总数与每行 `product`/`stage`/`scenario`/`revision` 标签及 `background_db` 是否准确；
  2. **自建 TIDAS 原件归档与入包核查**：确认所有自建前景过程与本地自建补缺原子单元过程 JSON 原件均存放在受归档的活跃任务独立子目录（如 `runs/<工作项>/work/processes/` 或 `runs/<工作项>/refs/`，避免混放在未列入 `expected_models` 的废弃计算目录内被抑制，也不要散落在未归档根目录或 `history`/`excluded` 任务），且实查 `delivery/vN/evidence/` 确已收录对应自建原件；
  3. **深度分层透明进 `manifest` / `declared_claims` 与 `plan`**：核查完整物理工序 25 轴代表件与单碳/单层 BOM 筛查长尾的分层口径、覆盖范围与适用边界是否通过 `plan.scope`、`release.limitations`、`declared_claims` 或顶层 `supplements` 清晰落地（注：`delivery/vN/notes/README.md` 由 `freeze` 从 `plan` 自动生成，勿手工篡改冻结后文件），不靠改写文案掩盖未扩展的代理缺口；
  4. **随交付附 `enterprise/db-candidates.md` 回灌候选清单**：核查 `projects/<企业>/enterprise/db-candidates.md` 已汇总本轮本地有据自建且通过 `process validate` 的原子单元过程候选（原件路径、物理依据、适用边界与本地候选 Flow）；因 `export-pkg` 默认仅从 `materials` 收录 `enterprise/sources/*`，若需随 `delivery/vN/` 导出，须将脱敏副本放入活跃任务 `runs/<工作项>/refs/`（随 `delivery/vN/evidence/` 导出）或复制到项目根 `projects/<企业>/db-candidates.md` 并在 `plan["supplements"]` 填入无路径分隔符的顶层文件名 `"db-candidates.md"`（随 `delivery/vN/notes/supplements/` 导出），同时在 `plan.scope` / `release.limitations` 索引，供后续人工审定授权后另立 `delivery=draft` 任务经 `gate --strict` 与 `persist` 反哺天工公共库；
  5. `notes/excluded_unassigned_models.json` 与 `notes/excluded_restricted_sources.json` 是否符合预期；
  6. `declared_claims` 与 `notes/README.md` 是否完整保留了假设限定语（未把多因素联合差异缩写成单因素结论，也未把已失效的旧版概率或排序带入当前版本）；
  7. 拆包或派生过程（如厂界模型、情景副本）的元数据文本（如功能单位描述、地域代码、参考年份）是否残留旧对象文案；
  8. `declared_claims` 仅引用核准交付区（`models/`、`notes/`、`evidence/`）内可独立复核的依据，**绝不引用导出时会被隔离的 `self_eval/` 内部文件**；全称陈述（如“全部产品 Top-1 均为前景”）按实际矩阵逐产品核清覆盖数，不凭代表件外推全族。

依据 [轨迹说明](references/trajectory.md) 在修改前后用不同标签采集，同一任务继续列入，两次之间用 --related-to 建立关联。工具调用若只有指针，保留关键命令的脱敏参数、选择依据和可核输出文件。禁止用事后推测填补宿主缺失的记录。
