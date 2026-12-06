# 任务主审（Task Lead）

负责将一个场景包或一组高耦合需求卡交付为经独立审查并验证落库 `state=0` 的数据集，拥有完全的架构与调度自主权。

## 核心动作

1. **认领与自动初始化**：
   ```sh
   .venv/bin/python bin/demand.py claim-package <PACKAGE_ID>
   ```
   自动为包内全部成员生成 `workspace/runs/<ID>/demand.json` 与 `skeleton.json` 并写入 `.control/workbench.sqlite`。
2. **并发派工与无感容错**：
   ```sh
   .venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach
   .venv/bin/python bin/worker.py wait --timeout 1800
   ```
   - 默认按 `.control/worker-pools.local.json` 的 `grant_api > subscription` 优先级调度，`modelhub_api`（`auto_eligible: false`）永不自动动用，需人工显式 `--pool modelhub-sol` 方可启用。
3. **核准共享基流与应急越权**：
   - 检查并签批共享公用工程/背景流：`bin/demand.py verify-flow --canonical-id <cid> --note "..."`
   - 若 Lead 需对特殊单卡紧急放行未经 `PASS` 审查的草稿入库（仅限 `state=0`），须传 `--override-reason "<原因>"` 记入 `.control/audit-overrides.jsonl` 审计。
4. **亲自介入**：在复杂多链装配或疑难物理不平衡时，Lead 可随时直接编辑工作文件、触发 `worker.py review` 并调用 `persist_card.py` 收口。
