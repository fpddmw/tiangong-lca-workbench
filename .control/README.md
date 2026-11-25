# `.control/` 本地配置与治理策略目录

本仓将“公开工作台规则/模板”与“个人凭据/本机运行态”彻底隔离：

## Git 追踪（团队/开源共享）
- `policy.json`：现行治理与入库红线绑定（仅绑定 `docs/data/` 下脱敏合同文档及其 SHA-256）。
- `agent.json` / `roles.json` / `storage.json`：工作台默认路由、角色与目录映射。
- `accounts.template.json` / `runtime.template.json` / `programmatic-worker.template.json`：不含任何密钥的本机配置模板。

## `.gitignore` 本机层（禁止入 Git）
- `.control/accounts.local.json`（或 `.control/accounts.json`）：个人天工平台账号 UUID 与角色绑定。
- `.control/runtime.local.json`（或 `.control/runtime.json`）：本机 Node / CLI / 工具链与本地资料路径。
- `.control/programmatic-worker.local.json`：本机程序化运行配置。
- `.control/harness.sqlite*`：本机任务与尝试账本。

新机器首次初始化运行 `python3 bin/setup_local.py --init` 与 `--doctor`。
