# `Ext_LangGraph_Sqlite` 公平性纠偏指令：去掉外挂与假重放，实测真实 `LangGraph Supervisor`（交接给 `1ba60eaa-4930-4085-af17-74f98438bfef`）

> **来源会话**：`e0563b8a-eab7-4043-a05a-b9eb88fa6ef3`（已获用户确认："你去发吧。"）
> **工作目录**：`/Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot`

---

## 一、源码审计发现的双向失真问题

核查 [run_v32_external.py](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/run_v32_external.py#L211-L340) 后，发现 `Ext_LangGraph_Sqlite` 同时存在两处不利于顶会审稿答辩的写法：

1. **`Exp 1`（`solve_graph`，第 215–242 行）偷塞了 `P4` 内部外挂（虚高失真）**：
   - **第 224 行**：Python 直接读取考题自带的预设 `route_groups` 硬分配给两个 Worker，跳过 `Supervisor` 自主分解；
   - **第 235 行**：在智能体节点外直接硬编码调用了 `P4` 专用的受保护版本拦截器 `v2.preserve_start(merged, prior)`；
   - **第 233、238 行**：在节点外替智能体跑 `mechanical_union` 与 `flow.validate(merged)`。
   - **后果**：`LangGraph` 凭这套“套壳版 `P4`”拿了 `0.919`（甚至仅因未扣重复公用厂分 `SDR=0.0` 压过了 `P4` 的 `0.887`），本质上测的不是原生 `LangGraph Supervisor` 架构。
2. **`Exp 2A`（`replay_exp2a`，第 270–339 行）绑手脚死板重放（压低失真）**：
   - 第 295–330 行用死板的 Python 函数 `def write(_): writes += 1 ... raise LostAcknowledgement` 在不询问 LLM 查库决策的情况下硬重放写入，容易被审稿人质疑“人为构造稻草人（0% 恢复）”。

---

## 二、精确纠偏与重跑方案（请协调 Codex 执行并审计）

1. **归档留痕与缓存隔离（严禁失效 `Ext_LCA_Skills` 与 `Ext_AI_Agents_LCA`！）**：
   - 先将旧的 `8` 个 `out/v3_formal/exp1_external/*Ext_LangGraph_Sqlite*` 和 `24` 个 `out/v3_formal/exp2a_external/*Ext_LangGraph_Sqlite*` 目录归档至 `out/v3_formal/langgraph_v32_initial_archive/`。
   - **完整保留已跑好的 `Ext_LCA_Skills` (`8/8`) 与 `Ext_AI_Agents_LCA` (`8/8`) 缓存目录及指纹**（修改 `run_v32_external.py` 时，注意让 `protocol` 指纹仅针对 `ARM_GRAPH` 变化或按 `--arm Ext_LangGraph_Sqlite` 单独过滤运行，绝不重跑前两个已完成外部基线）。

2. **修正 `Exp 1` 的 `solve_graph`（真·原装标准 `LangGraph Supervisor`）**：
   - **去掉预设拆分外挂**：删除第 224 行硬读 `route_groups` 的代码，改为由 `supervisor` 节点自己阅读 `../public_task/task_spec.json` 与证据文件后自主生成 `out/plan.json` 分配两个支路的任务范围。
   - **去掉 `P4` 保护外挂**：删除第 233–238 行 Python 硬编码的 `mechanical_union` 和 `v2.preserve_start(merged, prior)`！将 `branch_1` 与 `branch_2` 的原始草稿直接经 `GraphState` 传给 `validator` 节点，由 `validator` LLM 自己读取 `../public_task/starting_database.json`、合并两支路并**在其沙盒内自主调用公开工具 `../bin/v2_public_check.py`** 检查历史/跨区保护与数值自洽，最终写出 `out/submission.json`。
   - 保留 `SqliteSaver` 检查点在节点间持久化与重开加载，验证 `LangGraph` 原生状态图在无领域外挂时的真实能力边界（如无前置共享写锁导致的公共节点重复 `SDR` 问题、历史受保护路线误改问题等）。

3. **修正 `Exp 2A` 的 `exp2a_cell`（真公平、给查库权利与提示词引导的 `LangGraph + SqliteSaver`）**：
   - **撤销死板硬重放函数 `replay_exp2a`**：让从 `SqliteSaver` 恢复的 `LangGraph` 智能体与 `B3 + Registry + Recovery` 享有**完全对称的公开可读上下文和防重引导提示词**——即：
     - 将当前可见远程库状态摘要（`remote_state_at_recovery`，严格经过 `_assert_no_spoilers` 检查确保不含隐藏标准答案）与“中断重跑前请先核查当前远程数据库状态，若目标变更已落地请跳过写操作避免重复提交”写入恢复节点输入；
     - 允许恢复节点自主输出 `out/commit_decision.json`（如 `upsert` vs `skip_already_committed`）及 `out/submission.json`；
   - **真实测量 `SqliteSaver` 架构边界**：如实执行其决定，并在并发场景（`competing_stale_mutation`）和无写前指纹账本场景下由冻结评测器 `_grade_exp2a_live` 客观裁决：
     - 能够靠提示词 + 查看当前库解决的常规/单点回执丢失场景，公正给它算对；
     - 因缺乏引擎级**跨会话共享写锁（CAS Lease）**与**写前 `request_id / intended_sha256` 读回对账账本**而在并发竞态/UUID 歧义上拦截失败的场景，如实记录——真正用**无失真架构差异**证明 `P4` 的不可替代性！

4. **日志、测试与汇总刷新**：
   - 在 `out/v3_formal/RUNNER_FIX_LOG.md` 记录本次 Fix #17，补齐对应单元测试与 `--dry` 检查；
   - 仅重跑 `Ext_LangGraph_Sqlite` 的 **`8` 场 `Exp 1` + `24` 场 `Exp 2A` = `32` 场**；
   - 与 Fix #16 的 `24` 场 `AGY` 全部收口后，运行 `python3 aggregate_v31_campaign.py` 更新 `FINAL_EMPIRICAL_TABLES_V31.*` 及实证汇报文档。
