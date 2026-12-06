# 平台与工具问题反馈（Platform Feedback）

若工具或 TianGong CLI 运行期报错影响多个任务：
1. 在独立报告文件中记录完整错误码、对象 UUID 与复现步骤（脱敏，绝不粘贴 Token）。
2. Worker 可通过受控工具 `report_finding` 追加记录至 `.control/findings.jsonl`，随后继续推进其余不依赖该问题的本地任务。
3. 通用 CLI/SDK 缺陷按 [`docs/tools/engineering-dependencies.md`](../docs/tools/engineering-dependencies.md) 规范向对应上游仓提交脱敏 Issue。
