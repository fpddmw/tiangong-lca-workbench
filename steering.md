# Autopilot steering

负责人在此维护优先产业链、禁用科学口径与存量修订权重。本文件的显式设置高于
[声明式规则](.control/rules/rules.json)；空列表表示明确清空该项设置。
周报提案经负责人审阅后，用 `PYTHONPATH=bin python3 -m workbench_quality apply-rule proposal.json`
更新规则，再通过 Git 同步与回滚。规则合入后运行 `requeue-parked --root . --dry-run` 核对匹配。
CLI 只生成周报、Issue 草稿和推送载荷；实际发送由调用者单独安排。

```json
{
  "PRIORITY_CHAINS": [],
  "FORBIDDEN_METHODOLOGIES": [],
  "BACKLOG_PRIORITY_WEIGHTS": {}
}
```

也可用上述三个键作为 Markdown 标题或 YAML 键；列表每项一行，权重每项采用 `名称: 数值`。
`rules` 列表可按 `rule_id` 覆盖声明式规则（包括 `enabled`）；自然语言说明原样保留在加载结果中。
旁路 LCIA 使用直接排放与同口径基准，只供数量级核查。运行摘要按
[原摘要 schema](schemas/summary.schema.json) 完整校验：`sidecars` 是可选扩展，
`checks`、`status` 与快照绑定保留原约束。
