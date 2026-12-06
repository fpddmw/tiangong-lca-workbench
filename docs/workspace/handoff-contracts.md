# 结构化交接契约

> [!NOTE]
> **文档状态**：活跃主线 ｜ **目标读者**：作者、独审、审计、主审与下游执行者 ｜ **适用范围**：模块间交接格式，不授予执行权限 ｜ **关联入口**：[角色索引](../../roles/README.md)、[架构方案 §9.2](architecture-iteration-design.md#92-关键交接产物与结构化模板)

人读摘要写明结论、证据与下一位接手人；结构化文件保留可核验的状态和原件引用。以下 Schema 使用 JSON Schema Draft 2020-12；校验时间戳时启用 `format` 检查。文件只用于交接，平台事实仍须核实际正文与回执。

## 生产执行汇总

`SUMMARY.json` 遵循[摘要 Schema](../../schemas/summary.schema.json)。`schema` 固定为 `tiangong-lca-workbench.summary.v1`；`demand_id` 标识原子需求，`status` 使用生产状态。`attempts` 是非负尝试次数，`updated_at` 为带时区的时间戳。

`checks` 按检查名逐项填 `pass`、`fail` 或 `not_run`。没跑的检查必须保留为 `not_run`，不能计为通过。`snapshot_sha256` 记录冻结候选的 SHA-256；尚无快照时为 `null`，已保存及生产结单状态必须有真实哈希。通过格式校验并不代表全部必要检查已执行或具备独审资格。

同目录 `results.md` 用自然语言列出完成状态、实际通过或未运行的检查、精确版本、关键量账与限制、读回依据和下一步。独审裁决继续使用[既有裁决 Schema](../../schemas/review-verdict.schema.json)，必须填写 `snapshot_sha256` 并区分 `Blocking` 与 `Advisory`。

## 证据缺口与暂缓

`parked_gap` 与 `deferred` 共用[停放报告 Schema](../../schemas/parked-gap-report.schema.json)。必填 `demand_id`、`gap_type`、`checked_sources`、`missing_evidence` 和 `requeue_condition`；可用 `status` 区分证据不足与分歧未决。

`checked_sources` 逐项说明来源、已查范围与结果；未能检索时可为空，但须在缺口中说明原因。`missing_evidence` 写明还缺什么及用途影响，`requeue_condition` 写出可核实的证据、规则或判例变化。停放只影响争议子链，不能靠猜测数量解除缺口。

## 后台清理交接

[后台信封 Schema](../../schemas/console-handoff.schema.json)每件精确目标使用一个稳定 `handoff_id`，重查和补回执沿用原标识。`demand_id` 指向原请求；`action_type` 描述获批动作，`target` 包含 `type`、`id`、`version`。详细影响与拟执行变更继续附[后台动作请求](../../schemas/console-action.schema.json)，批准记录留在原请求中。

执行前 `receipts` 可为空，`status` 从 `pending_approval` 到 `approved`、`running`。每次操作追加含 `attempt_id`、`status`、`receipt_ref` 的回执，不覆盖旧尝试；回执可为 `succeeded`、`failed`、`pending_reconcile`。信封据实际结果标为 `completed`、`partial`、`failed`、`pending_reconcile` 或 `cancelled`；`completed` 至少有一份成功回执。多次操作失败后恢复成功时，保留失败记录并用后续信封状态及原件解释最终效果。

由[人类后台操作员](../../roles/console-operator.md)核实际授权、执行并完整读回。存在未知效果先查原操作，不能按信封重复执行；发起者只准备交接材料。

## 规则提案

共性问题使用[周度规则提案模板](templates/weekly-rule-proposal.md)，附触发样本、影响范围、科学或工程类别、建议 Git 差异及验证与重新入队影响。负责人确认后才能合入规则；工程门禁修复交维护者完成回归验证。
