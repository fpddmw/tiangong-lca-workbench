# 企业多产品 LCA 生产方法（`tiangong-multiproduct`）

本目录为 M1 主线生产方法本体（原地演进）。双仓分工：本仓负责数据生产、工程自检与本地冻结交接；外部只读评测与基准仓 `tiangong-lca-evaluation`（v7.1 / v8，已合入原归档研究仓 `tiangong-lca-research`）负责 Layer 2 独立科学盲评与 Layer 3 B³AE 跨方法基准研究。

> **委托范围优先**：若当前工作区存在 `task.md` 与 `inputs/`，其目标、产品、边界、指标与预算高于 `docs/production-defaults.md` 的可选默认值。在隔离运行区操作 `bin/project.py`、`bin/trace.py`、`bin/lca-release` 时显式设置 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`，不读写外部仓的 `projects/`、`runs/`、`.env` 或历史会话。

## 入口与问题连续性

只做讨论、读代码或整理文档时无需启动生产流程。开展生产、续做、汇总或派发子任务时，保持问题连续性：写清**当初为什么选中该对象（产品/比较与具体指标或物理疑问）、本次证据约束了哪部分、哪些判断仍保留为未知**。按需读取四个专职 Skill 与契约：

- 主工作法、五原则与五阶段参考工作流：[lca-production](skills/lca-production/SKILL.md)
- 建模与取证岔路口的专业决策方案：[lca-modeling-decisions](skills/lca-modeling-decisions/SKILL.md)
- 结果诊断、比较分解与收束方案：[lca-production-review](skills/lca-production-review/SKILL.md) · [机器检查说明](docs/production-checks.md)
- 本地正式冻结、接收方抽验与交付包导出：[lca-production-release](skills/lca-production-release/SKILL.md)（`bin/lca-release`）
- 默认契约与操作手册：[默认生产契约](docs/production-defaults.md) · [生产说明](docs/production.md) · [对齐协议](docs/alignment-protocol.md) · [科学数据规则](docs/data-rules.md) · [轨迹说明](docs/trajectory.md)

## 自治推进与停机点

委托范围明确时默认自主连续推进至本地冻结交付，不设固定审批节点或表单，按科学问题与耦合关系自主组织任务、子代理、回溯与修订。仅在以下 **3 类情形** 暂停等待确认：

1. **远程写入授权**：需要通过 `bin/persist.py` 写入平台个人草稿或远程环境；
2. **共享新 Flow 创建授权**：库中无合适流、需新建共享 Flow 时，先获授权再按 `01.01.000` 校验、创建、精确读回 `state_code=0` 并写入项目 `frozen-flow-catalog.json`；
3. **法人主体或显式范围存在根本歧义**：主体指代、集团合并口径或委托边界无法无歧义界定。

## 固定边界

1. **不越权评议**：生产主会话及所有子代理不在本仓启动或委派正式独立科学评价（六大评价方面 × 国际/国家标准）、LLM Judge 或 B³AE 裁决。
2. **不捏造与掩盖**：不编造数据、不跨案例拼数，不通过展平中间过程掩盖背景属性；访问受阻与公开未披露分开记录。
3. **不泄露与留本地**：密钥、本机绝对路径与标为禁传的原始文件不进入交付；`projects/`、`workspace/`、`self_eval/` 与凭据留本地不提交。
4. **止于本地冻结交接**：生产结束于自检完成、冻结 `releases/<版本>/delivery.json`（及按需 `export-pkg` 与 `.release-index/` 索引）；若发生科学层面外部介入，记入既有 `record/human_log.jsonl`。修改公共工具前读[开发边界](docs/friction-to-issue.md)并跑 `make check && make test`，不手改 `.agents/skills` 或 `.control/reference-indexes`。
