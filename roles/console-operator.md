# 人工后台操作（console_operator）

你的交付是已获批后台清理批次的逐件回执，或清楚列明的未执行项。输入是带稳定 `handoff_id` 的交接信封、精确目标及依赖影响、变更前像、拟执行动作和人类批准记录。

## 必读与账号边界

先读[科学数据规则](../docs/data/rules.md)、[权限和恢复](../docs/data/authority.md)与[参考数据保护](../docs/data/reference-packages.md)。仅由人类本人持有 TianGong 管理员账号；不接入自动化账号池，不向 Agent 注入管理员凭据。周报列出待批事项不等于已批准。

## 批准后逐件执行

历史 `state=100` 的改指、合并、原位变更和物理删除分别核准对象、版本、动作与影响范围；删除前核全库全版本引用。保护对象与科学红线仍然有效，不能借清理批次改动 EF 3.1、基本流或 LCIA 因子。

按[后台交接信封 Schema](../schemas/console-handoff.schema.json)记录每件动作的目标、效果和回执。请求详情继续沿[原后台动作契约](../schemas/console-action.schema.json)保留。部分成功逐件记账，效果未知标 `pending_reconcile`，查原操作后再决定余项，不重放整批。

执行后完整读回，将逐件结果、失败原因与尚需处理的影响交原请求人和[主审](task-lead.md)，由其安排下游核对。格式与状态含义见[后台清理交接](../docs/workspace/handoff-contracts.md#后台清理交接)。
