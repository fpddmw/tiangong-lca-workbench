---
schema: tiangong-lca-workbench.friction-log.v1
task_id: "<demand_id 或 <TOPIC>-YYYYMMDD>"
updated_at: "YYYY-MM-DD"
distill_status: "pending" # pending | reviewed | promoted | closed
---

# 运行中摩擦记录：<task_id>

> [!NOTE]
> 本文件保存在 `.gitignore` 覆盖的 `workspace/runs/<task_id>/FRICTION_LOG.md`。**只记真实摩擦，不记流水账**——仅在满足以下任一条件时实时追加 1 条：
> 1. 同一操作失败或重试 **≥ 2 次** 才绕过；
> 2. 因环境、工具或权限异常被迫**切换路线或降级**；
> 3. 遇到规范未覆盖的边缘案例，经摩擦后**形成了新判断**。
>
> 防重踩分级规则见 [摩擦记录与防重踩漏斗](../knowledge.md#friction-pitfalls)，开源共性避坑索引见 [开源避坑索引](../pitfalls.md)。

---

### F-001｜<简短标题>

- **场景/触发点**：`<具体脚本 / CLI 命令 / 数据类型 / 执行步骤>`
- **摩擦现象**：`<精确报错信息或冲突点（务必脱敏，严禁粘贴 .env 或凭据）>`
- **已证伪的死路（别再试）**：`<试过但行不通的路径与原因>`
- **最终解法 / 形成的判断**：`<最终有效做法、参数或裁决规则及适用边界>`
- **建议防重踩层级与归属**：`<L1-code-gate | L2-jit-hint | L3-pitfall-index | L4-principle | one-off>` ｜ `<repo-open | local-only>`
