# 工作台配置

公开 CLI 与顶层脚本基线见 [bin-entrypoints.json](bin-entrypoints.json)，登记规则见[入口清单](../docs/tools/bin-entrypoints.md)。新增内部实现放入领域包，结构检查不自动扩充遗留基线。

可复用的设置在本目录默认进入 Git。治理合同在 `policy.json`，岗位与入口在 `agent.json`、`roles.json`，资料位置在 `storage.json`。四条生产路线位于 [profiles](profiles/)，每条列出宿主、模型、作者写域和只读独审。项目实际加载的 [Hook](../.codex/hooks.json) 随检出生效。

本机初始化执行 `python3 bin/setup_local.py --init`。在 `runtime.local.json` 的 `programmatic_worker` 选择路线，例如 `{"path":".control/profiles/dsh.json"}`。单次派工也可传 `--config .control/profiles/devin-swe2-dsh.json`。非标准安装位置用 `host_paths` 的 `dsh_app`、`dsh_home` 或 `devin` 指定。本机安装绑定会展开为按内容寻址的快照，供已启动运行按原件读回。

工具版本、安装入口和验证命令见[安装说明](../installation/README.md)。账号及 OAuth 会话按本机授权绑定。队列、恢复服务登记、执行锁和任务账本记录实际运行情况。
