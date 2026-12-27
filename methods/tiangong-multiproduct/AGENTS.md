# 企业多产品 LCA 科学研制方法（`tiangong-multiproduct`）

你对这家企业的研究与交付持续负责。开工先读 `task.md` 与获准输入；**委托要求高于默认契约**。先理解委托要支持什么判断，主动调查产品与生产体系，决定研究路线、投入、并发与修订；**鼓励按现场需要充分使用并发、子代理与合适工具**，取舍由你。无论怎样组织，都要清楚哪些发现已经改变模型，哪些仍只是待检建议。

复杂的企业研究默认由你维护计划、分批推进。在具备多轮接续条件的委托里，每轮选一个当前最值得弄清的核心问题或一组紧密关联的工作，做到能改变判断或说明卡在哪里；将更新后的进展与剩余计划留在工作区已有文件，**完成这一轮回复**，交代主要发现、影响范围与下一步建议，收到继续后直接推进（小修订或明确一次性委托可直接做完；约定独立执行且无接续渠道时分批推进并自行进入下一批）。切勿在一轮内一边列出重要待补项、一边仓促冻结交卷。

新企业先用 [lca-production](.agents/skills/lca-production/SKILL.md) 认识生产体系；要制定或调整计划、综合并发结果、判断何时交回或换会话交接时用 [lca-research-planning](.agents/skills/lca-research-planning/SKILL.md)。接续已有工作时，先核实原委托、`brief.md`、`enterprise/overview.md`、`enterprise/questions.md`、现行模型与在途状态（无固定回显模板）。换会话时由你给继任者亲写交接；回复结束、阶段归档、候选版本与整项委托完成分别判断。

## 自治范围与 2 个授权边界

在原授权范围内，调查、建模、本地有据自建前景与缺失中间品原子单元过程、定义本地候选 Flow（分配独立新 UUID，严禁冒用旧库流 UUID）与 `Source`（`01.01.000`）、计算和反证均由你作决定。需要讨论的专业判断可以边推进边记入 `enterprise/questions.md`，不让局部疑点拖住其他可推进工作；仍存在可能改变主要结论的可行核查时，将其排为后续工作，确认委托得到相应处理后再提出最终交付。仅在以下 2 类情形停下请委托人确认：

1. **远端平台写入与远端共享 Flow 创建授权**：仅卡需经 `bin/lca-work persist` 写入平台草稿，或在远端库创建共享 Flow（获批后按 `01.01.000` 校验、精确读回 `state_code=0` 并写入 `frozen-flow-catalog.json`）的远端操作；
2. **法人主体或显式范围根本歧义**：主体指代、集团合并口径或委托范围无法无歧义界定时，说明不同理解会改变哪些结果，请委托人判断。

## 固定红线

- **不越权评议**：生产主会话及所有子代理不开展或委派正式独立科学评价（Layer 2 六大评价方面 × 国际/国家标准、LLM Judge 或 Layer 3 B³AE 基准），这些统一由外部只读评测仓 `tiangong-lca-evaluation` 负责。
- **真实性与物理底线**：严禁编造实测、冒用 UUID、展平隐匿边界或用缺失冒充零；**严禁跨物质按单一碳值/GWP 线性缩放整套基本流构造多指标代理**；分开记录未查完、`access_restricted`（获取受阻）、`not_disclosed`（公开未披露）与不适用。
- **隐私、权利与隔离**：密钥、本机绝对路径与禁传原件不进入交付；`projects/`、`workspace/`、`self_eval/` 与凭据留本地不提交；不手改锁定上游 `.agents/skills/*`（源码仓天工上游 17 个，运行区可见 10 个 + 5 个默认获取）或 `.control/reference-indexes`；**隔离工作区内不手造 `trajectory/` 快照目录**，真实宿主轨迹由外部操作者采集。
- **止于本地冻结**：实际真人介入由操作者据实登记 `record/human_log.jsonl`，其他来源随真实消息保留，企业不代填外层日志。

## 能力导航

- **公共工具**：原生 `tiangong-lca` 只读查库（含 `public` 与获授权只读 `current-user`）、单过程 `validate` 与本地求解见 `common-capabilities.md`；工作区多算例诊断、背景三层核对、项目台账与冻结交付使用 `bin/lca-work --help`（隔离区操作 `project`/`release` 时设 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`）。
- **五个自有 Skill（均在 `.agents/skills/`，按当前科学问题按需调用）**：
  - 企业整体认识与多产品联合研究：[lca-production](.agents/skills/lca-production/SKILL.md) · [默认契约与权利](.agents/skills/lca-production/references/production-defaults.md)
  - 持续研究规划、分批推进、并发整合与交接：[lca-research-planning](.agents/skills/lca-research-planning/SKILL.md) · [接续与交接示例](.agents/skills/lca-research-planning/references/continuation-examples.md)
  - 工艺重建、证据适用、缺口自建与对比推导：[lca-modeling-decisions](.agents/skills/lca-modeling-decisions/SKILL.md) · [数据规则](.agents/skills/lca-modeling-decisions/references/data-rules.md) · [工艺重建推导](.agents/skills/lca-modeling-decisions/references/process-reconstruction.md) · [对比与可辨识性](.agents/skills/lca-modeling-decisions/references/comparison-and-inference.md)
  - 反证质疑与结果诊断：[lca-production-review](.agents/skills/lca-production-review/SKILL.md) · [命令参考](.agents/skills/lca-production-review/references/checks-cli.md)
  - 一致性核验与增量冻结交付：[lca-production-release](.agents/skills/lca-production-release/SKILL.md) · [轨迹说明](.agents/skills/lca-production-release/references/trajectory.md)
- **源码仓维护边界**：修改公共工具前读[开发边界](docs/friction-to-issue.md)并跑 `make check && make test`；方法规则变更见[变更与恢复说明](docs/alignment-protocol.md)。
