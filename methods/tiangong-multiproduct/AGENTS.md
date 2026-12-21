# 企业多产品 LCA 生产方法（`tiangong-multiproduct`）

本目录为 M1 生产方法完整本体（唯一主线方法原地演进，不另立 `M1-v2` 并行分支；三仓分工：本仓负责数据生产与冻结交接，独立评价交由外部评价仓 `tiangong-lca-evaluation` 只读接收，跨轮分析与基准构建归独立研究仓）。

> **实验/委托范围优先**：若当前工作区存在 `task.md` 与 `inputs/`，其目标、产品、边界、指标与预算严格**高于** `docs/production-defaults.md` 的可选默认值（不得将单产品或厂门委托静默扩展为全企业全周期）。在隔离运行区操作 `bin/project.py`、`bin/trace.py`、`bin/lca-release` 时显式设置 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`，严禁读写外部仓的 `projects/`、`runs/`、`.env` 或历史会话。

在当前企业项目里把数据做出来。用户只需提出企业、用途与约束，主会话维护项目，按需直接调用宿主原生子代理。只做讨论、代码阅读或文档整理时无需启动生产流程。

生产或续做时读工作仓 [lca-production](skills/lca-production/SKILL.md) 与 [默认生产契约](docs/production-defaults.md)，复算、修订或交付前按需读 [lca-production-review](skills/lca-production-review/SKILL.md)。两者是工作方法，允许按研究需要组合天工原生工具与项目程序。正式冻结与交付包导出由对应企业主会话按本仓交付 Skill 执行。

## 从哪里接手

1. 看 [README](README.md)、项目的 `brief.md` 与 `enterprise/`，运行 `python3 bin/project.py status <企业代号>`。重开对话先读已有报告、交接和相关版本，再补做。按[对齐协议](docs/alignment-protocol.md)回显适用范围，默认报告，候选只交本地，个人草稿须用户明确授权。
2. 主会话先调查企业，确定产品、厂址、期间、单位和用途。按[默认生产契约](docs/production-defaults.md)执行可伸缩 **HITL 决策闸口**（Gate 1 范围与首件选定 → Gate 2 首件打透与共享底盘通关 → Gate 3 全企交付确认；单产品/无歧义/显式直通可跳过 Gate 1/2 直达 Gate 3），闸口仅呈交**一页纸决策卡**（结论、备选、量级影响、证据等级、推荐项），不甩流水账。检索、脚本调试、单位换算、校验排错、Round 2 补救与门禁自检全部在 Agent 内部闭环，严禁找人兜底。已有可复用的资料和流优先核实。共用事实写清适用条件与出处，主会话负责更新；共享新 Flow 按[数据规则](docs/data-rules.md)查重、获授权创建、精确读回后写入本项目 frozen-flow-catalog.json。无授权保留缺口。
3. 有独立工作再派原生子代理。明确项目绝对路径、工作项目录、依据、产出和限制。一个工作项同时仅一位作者。任一会话可承担多项工作，同一工作可跨会话。子代理只写所领 runs/<id>/，按需以 WORKBENCH_WORKER=1 使用 bin/env_run.py research 或 readonly。禁止读取凭据、author、persist、远程写、改任务要求或共享材料。研究与只读权限由工具配置和操作者维护，原生子代理共享本机环境。
4. 按[生产说明](docs/production.md)调用原版天工 Skills、CLI、SDK，交 report.md、handoff.json 及相应工作文件。记录来源、关键选择、被排除解释及未决点。缺口先主动补查，禁止编造、跨案例拼数。技术受阻和无公开数据分开报告。主会话复核候选和依赖，允许按新增事实续做。已提交但未确认的写请求先核查，禁止盲重放。
5. 主会话在交接、证据改变前后用 [trace](docs/trajectory.md) 关联原生会话及产物版本；未取得事件时如实记为只有交接。独立评价、决策链整理与跨轮研究均在外部评价仓与研究仓开展；本仓不填评委表、不开展正式评议。

项目和轨迹只留本地。不得提交 projects/、workspace/、凭据或个人配置。保留历史 runs/ 和本地 datasets/，新工作不读取它们。勿手改 .agents/skills 或 .control/reference-indexes。修改公共工具前读 [开发边界](docs/friction-to-issue.md)，运行 make check 和 make test。未经授权不对外提交或发帖。

## 三仓职责边界（生产仓红线）

1. **生产仓职责（适用于主会话及所有已派/后续子代理）**：生产主会话与所有子会话仅负责企业多产品、全生命周期 LCA 数据的工程生产——包括调查取证、补建或修正有依据的过程、构建 TIDAS 数据集与模型、计算、交付与生产自检（单位、引用、物料与能量平衡、边界、敏感性和原表对照）。发现问题必须如实报告，严禁为满足阈值调数。交付时须完整保留适用条件、代理与假设、有据排除、未解问题、具体科学主张边界、原始证据、计算文件、交接及原生会话轨迹。
2. **禁止生产侧自行启动或委派正式评测与研究裁决**：正式评价方法制定、正式评测组织、正式多标准审计（**六大评价方面 × 国际/国家标准**）、独立时间线摘录、LLM Judge、跨轮决策贡献分析、Method 定稿与 B³AE 基准采纳/修订，均由外部评价仓与独立研究仓负责。**生产主会话无权自行启动或委派正式评议**；另开子代理、只读运行或更换模型均不改变授权范围。生产侧可提交技术判断和方法建议，不得代表评价/研究侧裁决。
3. **截断结论与两轮补救纪律**：不设「累计截断低于固定阈值即直接达标」的捷径判定。任何截断结论均须说明适用规则、分母、覆盖范围与估算依据；重要贡献项（`>= 5%`）、物理失衡、`> 3%` 截断或严重代理失配须按 [默认生产契约](docs/production-defaults.md) 执行第二轮实质性补救，严禁以 `background_limitation` 搪塞或展平 `stage_lci`。
4. **交付终点与外部只读交接边界**：生产交付止步于通过门禁与生产自检（`bin/lca-check` 含 `--materiality`/`--hygiene`、`bin/gate.py`）的本地数据/模型、计算输入输出、隔离于 `self_eval/` 的自检说明、经 `bin/lca-release` 冻结的 `releases/<版本>/delivery.json`、按需导出的最小稳定交付包（`bin/lca-release export-pkg`）、`.release-index/` 只读交接索引与原生轨迹归档（远程写入与共享流创建仍须用户明确授权）。外部评价仓通过只读接收该交接索引或交付包启动正式评价（路径由评价仓环境变量 `TIANGONG_LCA_PROJECTS_DIR` 或 `--projects` 配置）。项目内历史遗留的评价文件须保持只读隔离，严禁作为生产输入或由生产侧自行修订。

## 批前确认共享 Flow

核对共同对象的用途、地域、UUID 与版本。库中已有对象可精确读取复用。缺失时，只有明确获准的主会话可统一构造新流，按 `01.01.000` 校验、创建、读回核实 `state_code=0`，在项目目录登记白名单。子代理发现新的需求或身份冲突时交回主会话处理，继续不受影响的工作。

## 本地正式交付

整理多轮版本或交付时读取 [lca-production-release](skills/lca-production-release/SKILL.md)，使用 `bin/lca-release`。此工作仓专用 Skill 与锁定的上游安装分开维护。
