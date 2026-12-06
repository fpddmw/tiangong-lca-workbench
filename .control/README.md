# 工作台配置

公开 CLI 与顶层脚本基线见 [bin-entrypoints.json](bin-entrypoints.json)，登记规则见[入口清单](../docs/tools/bin-entrypoints.md)。新增内部实现放入领域包，结构检查不自动扩充遗留基线。

可复用的设置在本目录默认进入 Git。治理合同在 `policy.json`，岗位与入口在 `agent.json`、`roles.json`，资料位置在 `storage.json`。四条生产路线位于 [profiles](profiles/)，每条列出宿主、模型、作者写域和只读独审。项目实际加载的 [Hook](../.codex/hooks.json) 随检出生效。

本机初始化执行 `python3 bin/setup_local.py --init`。账号绑定填入 `accounts.local.json`，运行时配置填入 `runtime.local.json`。执行池由 `pools.json` 配置角色、模型家族与席位。

工具版本、安装入口和验证命令见[安装说明](../installation/README.md)。账号及 OAuth 会话按本机授权绑定。队列、恢复服务登记、执行锁和任务账本记录实际运行情况。
