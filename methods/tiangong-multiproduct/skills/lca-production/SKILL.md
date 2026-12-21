---
name: lca-production
description: 研制或修订一家企业的多产品生命周期清单、过程、模型和计算结果。根据研究问题组合天工原生工具与项目代码，适用于调查、补建、计算和解释，不开展独立评议。
---

# 从需要解释的结果出发

开工前读取[一句话启动默认生产契约](../../docs/production-defaults.md)（`task.md`/显式委托书优先级高于可选默认值；单一主线方法原地演进）。按委托入口自动选择模式：
- **模式一（新企业首版 v1）**：一句话启动时默认 `boundary="cradle-to-grave"`、`indicators=["EF3.1-25"]`（含 `GWP100`），覆盖企业主营产品族与共享工厂能源/公用工程/废弃物总账，仅交付本地草稿与候选。委托明确时默认**自主连续推进**，尽可能一次完成企业级本地交付；不设强制逐步审批节点或固定决策卡。
  - **仅保留 3 类硬停机点**：① 远程写入授权（`bin/persist.py`）；② 共享新 Flow 创建授权（按 [AGENTS.md](../../AGENTS.md#批前确认共享-flow) 与 [data-rules.md](../../docs/data-rules.md)）；③ 法人主体或显式范围存在根本歧义。
  - **候选工作策略（灵活采用，不强制逐步审批）**：`企业整体调查 → 识别产品谱系、工厂关系与共享生产结构 → 选择代表产品深入研制 → 判断哪些事实、模型和脚本可以复用、哪些假设仍待验证 → 扩展其他产品并反向修订共享模型与首件 → 跨产品联合检查与企业级一致性核验 → 完成交付`。Agent 可依发现调整顺序、并行或回溯重查；**首件通过自检并不代表其共享分配/代理/建模假设适用于全部产品**，扩展其他产品时新发现的共享结构可能要求**反向修订共享模型与首件**（经 `enterprise/shared-facts.json` + `needs_recheck` 传播复算）。
  - **严禁兜底与人机边界**：文献与背景库检索、脚本编写调试、单位换算、守恒与 TIDAS 排错、Round 2 补救、`bin/gate.py`/`bin/lca-check` 自检均须在 Agent 内部闭环；人可定目标、顺序与复核验收，不代做科学选择、不代找关键文献、不指错改数或代写脚本、不泄露独立评价发现（若发生干预须保留原始对话并以既有 `record/human_log.jsonl` 如实记账）。
- **模式二（版本迭代 vN → vN+1）**：只读摄取外部评价仓产出的 `remediation_backlog.json`，按 `severity` 与 `impact_share_est` 排序整改，更新共享事实后联动重算兄弟产品，复检并冻结 `vN+1`。

先辨明本次产品、期间、厂址、功能量、使用条件、边界和用途。续做时看原委托、已采用版本及反馈，区分资料更正、交付错位、计算变化和新证据。用新增快照保留修改前后的差异。生产主会话只负责所领企业。派工、复用旧会话或直接编程均由任务决定。

## 按遇到的问题使用能力

- **证据取证、溯源与权利登记**：按需组合 lca-sci-search、web-resource-acquire、论文与专利检索，复杂表格用 document-granular-decompose。数据冲突时回查原件、计量单位、合计、页码和独立来源。所有引入来源登记到 `enterprise/evidence-registry.json`，标注输入证据溯源等级（`E1–E5`，仅作生产输入元数据，不替代 PEF/EPA/ILCD/ISO/GB 正式评价标准）、来源域（`D`/`E`/`derived`/`proxy`/`assumption`）、7 项布尔数据权利（尤其是 `external_upload_allowed`），并严格区分 `access_restricted`（登录/付费墙受阻）与 `not_disclosed`（公开未披露）。
- **共享事实传播与兄弟产品联动**：厂级能源、水耗、公用工程、分配系数等企业共用事实统一通过 `python3 bin/project.py shared-fact set` 维护在 `enterprise/shared-facts.json`；任何变更都会自动把受影响产品标入 `needs_recheck`，开工与冻结前须检查 `shared-fact list` / `status`，完成兄弟产品复算后用 `shared-fact ack` 销号。
- **背景与过程复用**：用 flow-hybrid-search、lifecyclemodel-hybrid-search、process-scope-statistics 或 CLI 精读候选及对应版本。核实技术、地域、参考量与关键排放。产品名相似只提供候选。对于关键且依据不足的过程，必须回查、比选或补建。
- **重要性驱动的两轮补救纪律（禁止 `limitation` 搪塞）**：Round 1 完成全链路模型闭环与原生计算诊断；Round 2 对所有任一轴占比 `>= 5%` 的贡献项（尤其是 `E4`/`E5`）、物理失衡、`> 3%` 截断或严重代理失配强制执行实质性补救——**前景与背景一视同仁**，严禁以 `background_limitation` 或「前景无数据」敷衍，亦严禁展平 `stage_lci` 掩盖背景属性；唯有完整记录第二轮排查并客观穷尽后，方可保留透明不确定性区间与诚实局限说明。
- **过程与系统构建**：用 process-automated-builder、lifecyclemodel-automated-builder、TIDAS SDK 和 CLI。共享过程注明适用范围。企业总量、分配依据、产品实物流和使用服务要能相互解释。遇到新流和数据库写入按[工作仓边界](../../AGENTS.md)执行。
- **技术限制与程序化辅助**：读当前命令的 `--help --json`、实际报错和结果完整性字段，在代表性小算例中分清数据问题、可配置预算与缺少功能（见[本机合成试验与计算接口](../../docs/production-checks.md)）。求解受阻时保留原模型及限制，独立说明替代方法成立条件。复用自编程序时核查带入的地域、工艺、代理、默认参数和分配判断，共用程序保留输入、参数、版本和验证算例。

对科学结论有影响的计算使用[生产复核](../lca-production-review/SKILL.md)中的适用检查（含 `--materiality`、`--hygiene` 与 `self_eval/` 隔离输出）。交付报告围绕主要发现组织，给出系统图、产品差异、原件与假设、计算方法、敏感性、剩余限制和复现入口。委托正式交付时使用[交付 Skill](../lca-production-release/SKILL.md)。独立评价（六大评价方面 × 国际/国家标准）和决策回溯统一交由外部评价仓与研究仓。
