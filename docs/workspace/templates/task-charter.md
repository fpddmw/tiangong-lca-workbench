---
schema: tiangong-lca-workbench.task-charter.v1
task_id: "<demand_id 或 <TOPIC>-YYYYMMDD>"
created_at: "YYYY-MM-DD"
input_source: "<需求 ID / 交付包路径 / 原委派链接>"
scope_lock: "<local_only_no_remote_write | state0_draft_only | read_only>"
autonomy: "<full_except_redlines | standard_worker>"
engines: "<single-agent | multi-engine-local（仅本机记录，不进开源通用协议）>"
distill_status: "pending" # pending | reviewed | promoted | task_only
---

# 任务宪章：<task_id>

> [!NOTE]
> 本文件保存在 `.gitignore` 覆盖的 `workspace/runs/<task_id>/TASK_CHARTER.md`，用于冻结单次任务的专属约束、裁决偏好与本机协作协议；**严禁在单次任务中顺手改写全局规则**。留档与不定期凝练规则见 [任务宪章留档与不定期凝练规则](../knowledge.md#task-charter)。

## 一、本次任务专属边界（不泛化，type: task-only）

- **输入包 / 范围锁**：列出本次交付包路径、涉及表号与条数，以及本单禁止越过的写入边界（如禁写远端生产库、禁新建 Process）。
- **特定对象红线与冻结锁**：列出仅对本批次有效的特定 UUID 红线、在审冻结 ID 或特定单位/命名保护清单。
- **本单产物锚定目录**：明确所有局部输出、验收脚本与交付报告均落在 `workspace/runs/<task_id>/` 下（不污染仓库根目录）。

## 二、裁决偏好与协作协议（凝练候选区）

### 2.1 数据与科学裁决偏好（candidate: data-principle）

- 记录本次自主裁决尺度（如物理换算系数取值边界与备查表要求、同义合并 vs 物性差异独立、泛化流拆解边界、悬空边保留口径等）。

### 2.2 可机检门禁与验收要求（candidate: gate-rule）

- 记录本次需要脚本硬核验的不变量与 `EXIT 0` 验收门禁（如唯一主键覆盖、DAG 无环、红线零违例、映射闭环等）。

### 2.3 个人交互与本机协作协议（candidate: local-workflow，不进开源通用协议）

- 记录本次自治程度（如除硬红线外全程不中断提问）、多引擎/多角色分工及降级回退链（如主机 × 辅机并发分工与失败兜底）、汇报结构偏好。

## 三、任务后复盘附注（Post-Run Notes）

> 结单前补写 3–8 行实盘记录（保留原件事实，不改写前文条款）：
- **最顺手条款**：哪些偏好/边界实际显著减少了来回确认或返工。
- **边缘争议与微调**：执行中遇到哪些歧义样本或局部修正。
- **工具与协作实录**：多引擎/脚本实际执行路径、是否触发降级以及主要瓶颈。
- **凝练建议**：标注哪些条目建议作为候选进入下一次跨任务复盘。
