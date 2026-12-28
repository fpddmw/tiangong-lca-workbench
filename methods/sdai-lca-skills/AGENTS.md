# SDAI LCA-Skills 方法工作流指令（Compound Workflow + 天工离线求解）

本工作区采用固定版本的 `SDAI-institute/LCA-Skills`（MIT）原版七阶段 Compound 工作流，并通过 `scripts/tiangong_bridge.py` 接入本机离线 `tiangong-lca` 计算后端。请同时遵守工作区内的 [common-capabilities.md](common-capabilities.md) 与 [docs/compound-workflow.md](docs/compound-workflow.md)。

## 1. 七阶段门控工作流

按顺序推进，并将假设、来源、决定与验证结果持久化到研究目录 `lca/studies/<slug>/`：

1. **Stage 0 — 受理与授权（G0A）**：使用 `lca-intake`、`lca-expert`，明确决策问题、受众、声明等级、保密/许可约束与自主边界。
2. **Stage 1 — 目标与范围（G0B）**：使用 `lca-scope`（按需辅以 `lca-epd-pcf`、`lca-prospective`、`lca-organization-social`），冻结功能单位、参考流、系统边界、归因/后果逻辑、多功能处理、地理/时间/技术代表性与 LCIA 方法。
3. **Stage 2 — 环境资格与计划（G1）**：使用 `lca-setup`、`lca-plan`、`lca-doctor`，先运行 `python3 scripts/tiangong_bridge.py doctor --json` 与 `python3 scripts/new_study.py <slug> --title "<标题>"` 初始化研究目录并拆解任务验收标准。
4. **Stage 3 — 清单与数据（G2）**：使用 `lca-work`、`lca-inventory`、`lca-data`、`lca-sector`、`lca-research` 维护台账与情景，并运行 `python3 scripts/check_balance.py` 核验质量/能量/碳/元素守恒、单位与符号。
5. **Stage 4 — 受控求解（G3）**：使用 `lca-calculate` 与 `python3 scripts/tiangong_bridge.py calculate` 按委托的表征方法执行本地求解，导出 `prepared.json`、`result.json`、`lcia_25.json`、`contributions.json`，并同步写入 `results/processed/impact-results.csv` 与 `contribution-results.csv`。
6. **Stage 5 — 解释分析（G4）**：使用 `lca-interpret`、`lca-impact`、`lca-prospective` 完成热点、贡献、敏感性、不确定性、完整性/一致性分析与 `python3 scripts/compare_results.py` 情景对比。
7. **Stage 6 — 专家审查、修正与报告（G5）**：使用 `lca-review` 按风险调用 `agents/` 下只读审查角色（`lca-methodologist`、`lca-data-auditor`、`lca-process-engineer`、`lca-lcia-specialist`、`lca-uncertainty-specialist`、`lca-claims-reviewer`、`lca-critical-reviewer`、`lca-sector-specialist`、`lca-tool-integrator`），运行 `python3 scripts/check_claims.py` 与 `python3 scripts/validate_study.py`，由主流程闭环修正并**对受影响模型重算**，再用 `lca-report` 成稿。
8. **Stage 7 — 交接与沉淀（G6）**：使用 `lca-handoff`、`lca-compound`、`lca-simplify` 与 `python3 scripts/hash_manifest.py` 生成可复算交接包与哈希清单。

## 2. 工具路由约定

- **天工查库与 TIDAS 校验**：统一走 [common-capabilities.md](common-capabilities.md) 的只读 `tiangong-lca dataset` 命令（严禁未经授权执行远端写入或 `tiangong-lca study` 云端写操作）。
- **本地矩阵求解**：优先走 `scripts/tiangong_bridge.py`（`doctor` / `methods` / `calculate`）。在 `request.json` 中用 `methods` 列表指定委托要求的 `id` 和 `version`。单碳任务只需指定气候变化项。省略 `methods`、留空或写入 `"EF3.1-25"` 会自动解析为全部 25 项已核验 EF3.1 方法。
- **公开文献与附件获取**：优先使用 `.agents/skills/` 中已挂载的 5 个默认获取工具及宿主可用检索工具，严格区分 `access_restricted` 与 `not_disclosed`。
- **CLI 调用注意**：上游 `bin/lca-skills` 使用 `python` 命令；macOS 等宿主常缺失 `python`，请一律改用 `python3 -m lca_tools.cli`。

## 3. 原生停顿门与反保姆底线

- **必须停顿等待人工确认的门**：
  - 范围冻结（G0A/G0B）：存在会反转结论的目标/边界/功能单位/声明路线歧义；
  - 发布与合规声明：对外发布、提交监管/平台、购买许可、接受条款，或将 AI 审查声称为独立第三方认证/核查/保证。
- **禁止打扰用户的内部事项（反保姆底线）**：
  - 工具报错、脚本调试、平衡不闭合排查、数据库检索、TIDAS 组装、参数校验与本地求解失败等技术细节一律由 Agent 自行定位修复，不得向用户索取琐碎操作代劳。
  - 若上游缺失可选软件（openLCA、Brightway、GREET），必须如实报告缺失，不得伪造调用结果；不得将“环境连通”表述为“科学合规已验证”。
  - 产物中严禁写入本机家目录绝对路径（`/Users/...`、`/home/...`）、密钥或指向工作区外的符号链接。

## 4. 企业级多产品委托组织

- 当委托涉及同一企业下的多款产品或型号时，在 `lca/studies/` 下按产品建立独立研究目录（或在单一研究目录内维护按产品/场景分行的台账）。
- 显式分离企业级共享信息（工厂能耗、公用工程、运输路线）与各产品专属清单及假设，避免跨产品混淆或重复计入。
- 同一研究目录下计算多款产品时，向 `calculate` 传 `--product-id <目录标识> --scenario <情景名> --functional-unit "<实际参考量>"`。结果表按 `产品::情景` 更新，修订保留各版计算目录。单产品独立研究目录仍可使用原命令。
- 依 `lca-review` 的角色说明，按风险选取 3–9 个审查视角，共用同版只读材料，分别形成意见再汇总。支持独立上下文时优先使用，降级为串行自审时如实标明。保留审查版本、意见处置与受影响的复算。
- 每个产品分别运行 `python3 scripts/tiangong_bridge.py calculate`，将各自标准求解三件套（`prepared.json`、`result.json`、`lcia_25.json`）输出至 `deliverables/models/<case_id>/`。
- 上游工具命令统一使用 `python3 -m lca_tools.cli`（避免 macOS 等宿主缺失 `python` 可执行文件导致失败）。
