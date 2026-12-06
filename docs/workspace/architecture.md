# 工作台架构（Minimal Redline Harness）

`tiangong-lca-workbench` 采用极简分层架构：Harness 只拦截 5 条物理/平台红线，不干涉模型选择、终端宿主与调度秩序。

| 模块 | 职责 |
| --- | --- |
| `bin/workspace_files.py` & `bin/local_check.py` | 凭据与私有状态隔离（放行公共 `.control/policy.json`、`.control/flow-guardrails.json` 与 `.control/reference-indexes/`） |
| `bin/check_package_closure.py` & `bin/flow_registry.py` | 离线矩阵闭合与物理红线校验（EF 3.1、`01.01.000`、排放流禁作 Input、单位量纲一致、禁用投毒/通用废物占位流） |
| `bin/cli_guard.py` & `bin/launch.py` | TianGong CLI 红线门禁（禁用 `publish` / `delete` / 非 `--dry-run` 正式送审，Worker `create`/`save` 必须走 `persist_card.py`） |
| `bin/persist_card.py` | 唯一 `state=0` 落库与读回核验出口（多 Source 支持、`candidate_sha256` 校验 `PASS` 独审记录、单 UUID `unknown-writes` 熔断、看板 CAS 回写） |
| `bin/ledger.py` & `bin/pools.py` | 4 表 SQLite 轻量账本（`tasks`/`units`/`runs`/`reviews`，零终端锁）与多算力池 OS `flock` 槽位路由（`grant_api > subscription > modelhub_api`） |
| `bin/review_service.py` & `bin/worker.py` | 独立只读审查服务（含跨池透明容错）、统一 `Author/Reviewer` 并发执行器、真实进程级 `wait` 与兼容壳 `bin/harness.py` |
| `bin/demand.py` & `bin/central_packages.py` | Feishu Bitable / 文件看板单卡与整包认领、脚手架初始化与 CAS 关闭 |
