# 企业多产品 LCA 生产方法（`tiangong-multiproduct`）

M1 只负责数据生产、工程自检与本地冻结交接。正式独立科学评价（Layer 2 六大评价方面 × 国际/国家标准、LLM Judge 或 Layer 3 B³AE 基准）由外部只读评测仓 `tiangong-lca-evaluation` 负责，不在本仓启动或委派。

**委托优先**：工作区有 `task.md` 与 `inputs/` 时，其目标、边界、产品与指标高于默认契约。公共只读 CLI、本地求解与采集工具见 `common-capabilities.md`（此处不重复）。

## 2 个硬停机点与本地自建授权

委托明确时默认自主连续推进至本地冻结交付，**不设固定审批表、轮次或打勾清单**；仅在以下 2 类情形停下确认：

1. **远端平台写入与远端共享 Flow 创建授权**：仅卡需经 `bin/lca-work persist` 写入平台草稿或在远端平台创建共享 Flow（获批后按 `01.01.000` 校验、精确读回 `state_code=0` 并写入 `frozen-flow-catalog.json`）的远端操作；
2. **法人或边界根本歧义**：主体指代、集团合并口径或显式委托范围无法无歧义界定。

**本地离线自建完全放开（无需停机）**：在本地工作区内按 `data-rules.md` 规范自建前景过程、有据自建缺失中间品/上游原子单元过程、定义本地候选 Flow（不冒用旧流 UUID）与 `Source`（`01.01.000`）**完全放开、无需请示**；明确鼓励有据物理自补并登记至 `enterprise/db-candidates.md`，供后续人工审定回灌天工公共库。

## 固定红线

- **不越权评议**：生产主会话及所有子代理不开展或委派正式独立科学评价与 B³AE 裁决。
- **不编造与毒代理**：不拼凑跨案例假数、不展平边界、**严禁跨物质按 GWP 线性缩放全部基本流造毒代理**；分开记录 `access_restricted` 与 `not_disclosed`。
- **不泄露与留本地**：密钥、本机绝对路径与禁传原件不进入交付；`projects/`、`workspace/`、`self_eval/` 与凭据留本地不提交。
- **止于本地冻结**：外部发生的科学层面介入如实记入 `record/human_log.jsonl`。不手改锁定的上游 `.agents/skills/*`（源码仓 17 个，运行区可见 10 个）或 `.control/reference-indexes`。

## 进场与导览

开工、换会话或改范围前，先读 `task.md` 与 `inputs/`；若已有项目，进 `projects/<企业>/` 读 `brief.md`、`enterprise/questions.md`（纯文本活白板）与 `enterprise/overview.md`，核实磁盘现状再动（无强制回显模板）。

- **统一工具入口**：`bin/lca-work --help`（隔离区操作 `project`/`release` 时设 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`）。
- **四个按需 Skill**（均在 `.agents/skills/`）：
  - 主工作法与分层契约：[lca-production](.agents/skills/lca-production/SKILL.md) · [默认契约](.agents/skills/lca-production/references/production-defaults.md)
  - 建模与取证岔路口：[lca-modeling-decisions](.agents/skills/lca-modeling-decisions/SKILL.md) · [数据规则](.agents/skills/lca-modeling-decisions/references/data-rules.md)
  - 结果诊断与干净上下文挑刺：[lca-production-review](.agents/skills/lca-production-review/SKILL.md) · [命令参考](.agents/skills/lca-production-review/references/checks-cli.md)
  - 增量冻结与交付：[lca-production-release](.agents/skills/lca-production-release/SKILL.md) · [轨迹说明](.agents/skills/lca-production-release/references/trajectory.md)
- **在源码仓修改公共工具前**：读[开发边界](docs/friction-to-issue.md)并跑 `make check && make test`；规则变更见[变更与恢复说明](docs/alignment-protocol.md)。
