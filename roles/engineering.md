# 工程边界说明（Engineering）

工作台只提供与 TianGong CLI、Feishu Bitable 及本机执行宿主交互的薄适配层：
- 所有远端数据结构契约（TIDAS schema、`tiangong-lca` CLI 行为）以上游 [`tidas-sdks`](https://github.com/tiangong-lca/tidas-sdks) 与已安装 CLI 为准；详见 [`docs/tools/engineering-dependencies.md`](../docs/tools/engineering-dependencies.md)。
- 禁止在本仓重新发明复杂的状态机、重型数据库锁或终端身份门禁。
