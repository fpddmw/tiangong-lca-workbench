# 工作台配置

可复用的公共规则位于 `.control/` 并进入 Git：治理策略在 `policy.json` 与 `flow-guardrails.json`，EF 3.1 保护索引在 `reference-indexes/`，算力池配置模板在 [worker-pools.example.json](worker-pools.example.json)，宿主机路线配置位于 [profiles](profiles/)。

本机初始化执行 `.venv/bin/python bin/setup_local.py --init --assignee <your_handle>`。所有本机私有状态（`*.local.json`、`workbench.sqlite`、`pool-slots/`、`unknown-writes/`、`target-locks/`）均已 `.gitignore`，并被沙箱隔离避免泄露。
