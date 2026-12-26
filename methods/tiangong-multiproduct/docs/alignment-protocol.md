# 规则变更、断点核对与交接连续性

本文件记录 M1 的长期规则修订与断点核对常识。换会话、改范围或交接时，**无需输出任何固定格式的回显模板**——先读当前 `brief.md`、`enterprise/questions.md` 与 `enterprise/overview.md`，核实磁盘现状再动手即可。

## 规则与变更

[AGENTS.md](../AGENTS.md) 规定授权边界与红线，[科学数据规则](../.agents/skills/lca-modeling-decisions/references/data-rules.md)规定建模与远端入库底线，具体委托优先级以 `task.md` 为准。长期规则变更更新对应文件及下方修订记录；单次任务调整直接记在 `enterprise/questions.md` 或交接说明里。

| 变更 | 处理方式 |
|---|---|
| 局部调整，如补充检索渠道或调整并发数 | 暂停受影响部分的新派发或写入，核清在途操作后继续。未受影响的工作照常推进；持久规则变更递增次版本。 |
| 原则调整，如分配方法、证据准入、共享 Flow 身份或写权限变化 | 暂停新派发与新写入，核清在途结果，重审受影响的旧成果；失效部分重做。持久规则变更递增主版本。 |

## 派发、写入与恢复

1. **派发与隔离**：主会话将目标范围、共享引用与相关原件传给子代理；独立挑刺子代理保持干净只读上下文（不传建造长聊天记录，意见隔离至 `self_eval/`）。
2. **断点恢复**：先比对已有产物、门禁报告与写入日志；已发出但未确认的远端请求先按原请求与目标版本查证，不盲目重放。不把进程正常退出视为草稿成功，也不把技术阻塞登记为缺少公开数据。
3. **远端写入**：仅在获明确授权后执行，须通过 `bin/lca-work gate`、核实写入账号、精确读回并确认 `state_code=0`（本地离线工作区内按 `data-rules.md` 自建前景与补缺过程及本地候选 Flow 不受远端写入门禁限制）。

## 修订记录

首行为当前生效版本。

| 修订号 | 日期 | 变更 |
|---|---|---|
| v3.1 | 2026-12-26 | 基于四家真实企业 Layer 2 与 Layer 3 异构盲评复盘，按轻量化与“底座/方法物理分离”原则补齐确定性体检与打包完整性（0 新增 Skill，0 新 schema 字段）：① 公共底座 `infra/bin/production_release.py`（向后兼容旧冻结 `verify`）：`export-pkg` 自动从最新 `materials` 快照收录非受限 `enterprise/{products.csv,overview.md,db-candidates.md,shared-facts.json}` 与脱敏 `enterprise/evidence-registry.json` 至 `evidence/enterprise/`，硬拦截全包 TIDAS 同 `UUID@version` 内容冲突，以及 `declared_claims.evidence_refs` 指向 `self_eval/`、受限源或包外缺失路径（`check` 同步提前告警）；② M1 自包含 `methods/tiangong-multiproduct/bin/_lib/foreground_audit.py` 挂入 `bin/lca-work audit`（零污染 M0 与外部 4 法），纯标准库只读探测活跃自建过程质量/水量守恒、单位属性 `m³`/`kg` 错配、DQI/`Measured` 元数据治理、TIDAS 冲突、配对情景 25 轴负荷转移、跨基线单轴共线伪影与线性缩放、边界零运输及 `declared_claims` UUID/截断区间漂移，并可选输出单一事实源 `--facts-out`；③ M1 文档 3 处精准纠偏：拆开“据实填报定量 DQI”与“无据不捏造随机概率分布”、补明模板覆写同步重平衡与重置 `Measured`、收紧 `E1/E2` 一次实测边界，并明确多支路合并后、冻结前必跑终版 `bin/lca-work audit`。 |
| v3.0 | 2026-12-24 | 完成 M1 v3.0 研究组织原则重构与主管理规范统一（基于 `v2.0.0` 基线提交 `21a9e81`，仅修复 `infra/bin/production_release.py` 核表漏传方法名 1 行缺陷，0 新增 Skill，19 个可见 Skill 与 253 个锁定上游文件零变动）：① 确立“强专业行为引导 + 强科学责任约束 + 轻机械流程控制”原则，使 M1 在单会话与多轮高并发推进下完全自足；② 重写 `AGENTS.md`、`README.md` 与 `lca-production/SKILL.md`，取消固定产品数/阶段放行/固定审查次数，改以科学问题、生产体系认识、多目标价值排序与共享结构验证驱动研究，区分“批量整理 / 批量探索 / 可信全族推广”三类活动，前移 `enterprise/db-candidates.md` 至工作区文件表与建模期；③ 重写 `lca-modeling-decisions` 并新增两份纯通用按需参考 `references/process-reconstruction.md` 与 `references/comparison-and-inference.md`，系统补足工艺重建（`fg_elem=0` 作回查信号、守恒差额不白造回收信用）、证据适用边界（文件等级 ≠ 参数约束）、背景缺口积极本地自建与公共库反哺倾向（不以诚实披露代替本可查证研究，缺依据不捏造 DQI/分布）、外部参照三分量拆解与“总量可信 ≠ 归因可信”符号可辨识性分析，移除全部虚构行业故事、玩具数字算例与固定示范话术；④ 重写 `lca-production-review`（按风险与反证驱动质疑，细化 `checks-cli.md` 证明边界）与 `lca-production-release`（前置研究认识—模型—数值—备注—声明一致性原则）；⑤ 废除双轨分裂制度，将仓级 `docs/production-control.md` 与 `methods/README.md` 及仓根入口统一重写为《高并发 HITL 常驻主管理规范》：明确三层角色（人类 / 代理推进主管理 / 执行会话）、一套通用的“严推进、不兜底、不泄题、单写权”边界表、六类多轮并发推进动作、按需磁盘实况核查、透明留痕（`--protocol` 回归可选批次记录标签）与双出口交付；⑥ 重整 `tests/test_prepare_run.py`，移除行数、双轨词组、脆性口号与旧中文子串特判断言，保留硬红线、隔离、链接可达与行为回归测试；⑦ 修复 `infra/bin/production_release.py` 中 `check_delivery` 组装 `release.table` 核验结果时漏传方法 `name` 字段的缺陷，并在 `tests/test_production_audit.py` 补齐正反双向回归测试。 |
| v2.0 | 2026-12-24 | 完成 M1 v2.0 原则升级与常驻主管理 Session 体系落地（0 行生产运行期 Python 代码改动、0 新增 Skill，19 个可见 Skill 与 253 个锁定上游文件零变动）：① 仓级新建常驻主管理宪章（`docs/production-control.md`）明确三方权责、5 必做/5 严禁、双轨口径（Protocol-B 常态生产不预塞 `products.csv` 由执行会话调研起草共议 vs Protocol-A 跨 Method 公平主实验严守 `new_info_provided: false`）、三段自然节奏、切会话 5 问磁盘核对与双出口分发；② `AGENTS.md` 硬停机点收口为 2 类（仅卡远端平台写入/远端共享 Flow 创建与法人/边界根本歧义），正向授权本地工作区完全放开有据自建前景过程、缺失中间品/上游原子单元过程、本地候选 Flow 与 `Source`（`01.01.000`），鼓励过 `process validate` 后归集至 `enterprise/db-candidates.md` 反哺天工公共库；③ `lca-modeling-decisions` 与 `data-rules.md` 重写断链四级处理梯队，严禁跨物质按 GWP 线性缩放全部基本流造毒代理，明确代表件物理工序厚前景标尺（非 `fg_elem=0` 单层 BOM 壳）与初版模板自带 `dataQualityIndicators`/不确定度/`Source`；④ `lca-production` 与 `lca-production-review` 彻底错位分工拐点一（扩全族前只审 2–4 个代表件与本地自建底座）与拐点二（全族横比、多维缩放律、同族同值撞车、EPD/总账证伪、深度分层与声明卫生）；⑤ `lca-production-release` 补齐自建 TIDAS 原件必入活跃归档路径并核查进入 `delivery/vN/evidence/`、深度分层透明进 `manifest`/`declared_claims` 与随交付附 `enterprise/db-candidates.md`。 |
| v1.15 | 2026-12-24 | 基于福莱特 M1 对照复盘完成纯 Method / Skill 极简修订（0 行生产代码改动，不新增 Skill、环节或门禁）：在既有 4 份 Skill 与两处挑刺拐点补入前景质量/元素/水平衡与 DQI/不确定度检查、模板叠加闭合、破除 `1e-14` 绿灯幻觉（本地单份自建前景体检直接路由至原生 `tiangong-lca dataset process validate`，`gate` 专用于远端入库）、差异化材料落入 cutoff 导致的同族同值撞车，以及 `declared_claims` 禁引 `self_eval/` 与全称陈述逐产品核清覆盖数。 |
| v1.14 | 2026-12-23 | 完成 M1 与基础设施层一体化瘦身改造（4 批次）：① `infra/bin/prepare_run.py` 跳过 `.agents/skills/scripts/` 与 `tests/`，支持 `method.json["exclude_upstream_skills"]` 隐藏 7 个远端/平台噪音上游 Skill（运行区可见 19 个，源码仓与 `skills-lock.json` 原封不动），收窄运行区挂载脚本并修复 `trace.py`/`native_events.py` 告警与截断细节；② `project.py` 新增纯文本活白板 `enterprise/questions.md`、`products.csv` 可选列 `family,role,depth`、`shared-fact ack --note`（仅 `cleared=True` 回显）与 `status` 未结问题回显；③ 运行区工具统一收口为唯一薄入口 `bin/lca-work` + `bin/_lib/`（双端保留 `bin/lca-work release` 与 `infra/bin/lca-release`），新增与原生 `tiangong-lca` 零重叠的 `checks-cli.md`；④ 4 个 M1 Skill 统一迁入 `.agents/skills/`，5 份旧 `docs/` 文档迁入各 Skill `references/` 或合并移除（删除旧 `skills/`、`docs/production.md`、`docs/production-checks.md` 与五行 `[ALIGNMENT ECHO]` 强制模板）；⑤ `AGENTS.md` + `lca-production/SKILL.md` 压至 **74 行**，改掉全目录一刀切 `c2g + EF3.1-25` 死默认，补入两个干净上下文只读挑刺拐点、鼓励挑刺者自写 20 行临时脚本验算，并在 `lca-modeling-decisions` 补入同源循环辨识、反演参数双向耦合与同族多维物理缩放律。 |
| v1.13 | 2026-12-22 | 完成 M1 知识结构收口与导出缺陷修复：废除生产仓企业案例库（移除 `lca-production-review/references/`，历史实证归独立研究仓）；重构 M1 为 4 个职责正交的去企业化专业 Skill（`lca-production` 五原则+五阶段供参考工作流+问题保持交接与实质验收、新增 `lca-modeling-decisions` 五组建模/取证/总账/回收/情景专业决策方案、重构 `lca-production-review` 四组基于观测工具的结果诊断与比较分解方案、`lca-production-release` 增接收方视角抽验）；修复 `infra/bin/production_release.py` 导出未归属旧快照目录并编造默认标签的缺陷（默认排除并记入 `notes/excluded_unassigned_models.json` 且不向 `evidence/` 泄漏同目录产物，未归属行诚实标为 `unassigned`）；`audit_materiality.py` 的 `process_summary` 补充 `peak_case`/`peak_axis_name`/`peak_share`/`peak_driving_flow` 触发峰值锚点。 |
| v1.12 | 2026-12-22 | 基于正泰 v9、天合 v7 与宁德时代 v3 三企业实证复盘，完成语气提纯、动作节点前移与审计模块解耦：将 `infra/bin/production_audit.py` 拆分为 `audit_core.py`、`audit_hygiene.py`、`audit_materiality.py` 与兼容门面；`--materiality` 新增每 `(axis, process)` 驱动基本流（含 `top3_coverage`/`residual_share`/`--top-flows 0` 全展）、`coverage_scope`、元数据说明透传、`unannotated_contributors` 与仅作定位导航的 `process_summary`/`grouped_summary`；`AGENTS.md` 与 3 个 `SKILL.md` 统一为“冷静红线 + 同行决策提问”两套语域，在日常动作节点嵌入关键问句与「决策边界倒推」收束判据，瘦身 `docs/production-defaults.md` 并更新 5 份按需专题案例；`methods/README.md` 显式区分协议 A（零外部科学引导公平对照）与协议 B（定向联合研制）。 |
| v1.11 | 2026-12-21 | 基于正泰 v1–v6、天合 v1–v5 与晶澳实证复盘完成 M1 原地迭代与文档减法：瘦身 `AGENTS.md` / `docs/production.md` 去重；松绑 `docs/production-defaults.md` 第 5 节为「断言强度与证据相称 + 科研收束判据」（保留 `>=5%` 为高优先级信号与底线，明确 `round2_checked` 仅作调查记录）；`skills/lca-production/SKILL.md` 收口为 5 条高层研究原则；`skills/lca-production-review/references/` 新增 5 份正反例与边界参考卡；新增只读 `bin/diff_models.py` 与 `bin/cross_product.py`；公共 `infra/bin/production_audit.py` 补齐规范方法名、`--require-methods`、`zero_axes_summary` 与 `identity_collisions`。 |
| v1.10 | 2026-12-21 | 移除强制 Gate 1–3 审批节点与强制一页纸决策卡要求，改为委托明确时默认自主连续推进（仅保留远程写入、共享新 Flow、法人主体/显式范围根本歧义 3 类硬停机点）；多产品流程重写为可灵活调整的候选策略，明确首件假设不预设通用于全部产品、扩展他品时可反向修订共享模型与首件；补充人机科学分工边界（实验自律口径，复用既有 `record/human_log.jsonl`，不新增字段或表单；同步更新 `docs/production-defaults.md`、`skills/lca-production/SKILL.md` 与 `AGENTS.md`）。 |
| v1.9 | 2026-12-21 | 主线生产方法原地演进，将原硬停机请示升级为可伸缩高杠杆 HITL 决策闸口（Gate 1 调研与范围拆解/首件选定 → Gate 2 首件样板与共享底盘通关 → Gate 3 全企交付确认；单产品/无歧义/显式直通可跳过 Gate 1/2），统一呈交一页纸决策卡（结论、备选、量级影响、证据等级、推荐项），保留远程写入与共享新 Flow 显式授权停机点，并明确严禁找人兜底的 Agent 内部闭环清单（同步更新 `docs/production-defaults.md`、`skills/lca-production/SKILL.md` 与 `AGENTS.md`）。 |
| v1.8 | 2026-12-21 | 固化「一句话启动」默认生产契约（`docs/production-defaults.md`）、输入证据溯源阶梯（`E1–E5`）与 7 项布尔数据权利登记（`enterprise/evidence-registry.json`）、共享事实变更传播（`enterprise/shared-facts.json` 与 `needs_recheck`）、重要性两轮补救与零泄露卫生检查（`bin/lca-check --materiality` / `--hygiene` / `--self-eval-out`）及最小稳定交付包导出（`bin/lca-release export-pkg`），统一以「六大评价方面 × 国际/国家标准」表述外部独立评价范围。 |
| v1.7 | 2026-12-20 | 明确三仓协作架构（本生产仓 / 外部独立评价仓 `tiangong-lca-evaluation` / 独立研究仓），清理本仓残留评测脚本与目录模板，所有跨仓/本机路径统一经环境变量或 `.env`（`TIANGONG_LCA_PROJECTS_DIR`、`TIANGONG_LCA_BIN` 等）配置，禁止硬编码仓名。 |
| v1.6 | 2026-12-17 | 明确生产侧与独立评价/研究侧职责边界：生产主会话及所有子会话（含只读/换模型）无权启动或委派正式评测与独立多标准裁决（六大评价方面 × 国际/国家标准），撤销「累计截断 `<5%` 即直接达标」的捷径要求，生产停在交接点并隔离评价/研究侧产物。原有凭据、科学准入与写入限制不变。 |
| v1.5 | 2026-12-14 | 细化独立研制的[年度量](../.agents/skills/lca-modeling-decisions/references/data-rules.md#process-年度量)判断顺序和假设用途限制。实绩要求、原生校验和写入权限不变。 |
| v1.4 | 2026-12-14 | 研制受阻时先排查自选假设与可补依赖，主 Agent 核对恢复条件并协调原作者续做。交付状态、科学准入和写权限不变。 |
| v1.3 | 2026-12-14 | 明确选定任务与项目资料的传递，允许作者在委托内校准范围，分别说明原目标完成度和局部用途。交付上限、科学准入和写入权限保持不变。 |
| v1.2 | 2026-12-13 | 区分任务地域与共用双语，明确查库去重、共享 Flow 和冲突处理。执行时只记录摩擦，公共需求另行复盘。 |
| v1.1 | 2026-12-12 | 明确五项执行职责和交付凭证。保留原有科学、身份与授权边界。 |
| v1.0 | 2026-12-12 | 引入五行回显、分级变更、执行者继承和断点复核。 |
