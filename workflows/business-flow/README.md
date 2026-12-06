# 业务流程（Minimal Redline Workflow）

<a id="登记范围与一份合同"></a>

## 1. 认领与作用域划分

- **单卡模式**：`.venv/bin/python bin/demand.py claim <DEMAND_ID>` 初始化 `workspace/runs/<DEMAND_ID>/`。
- **整包模式**：`.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>` 一次认领并自动脚手架化所有成员单元，同时登记至 `.control/workbench.sqlite`。

## 2. 并发执行、独立只读审查与自动容错

- 通过 `bin/worker.py dispatch --unit <ID> --pool auto --review-pool auto --detach` 在 `grant_api > subscription` 算力池顺位并发启动 Author 与独立只读 Reviewer。
- 并发槽位由 OS `fcntl` 文件锁（`.control/pool-slots/*.lock`）自动管控，进程结束即自动释放；发生 `429`/配额耗尽且未产生远端副作用时自动容错顺延下一可用池。
- 使用 `bin/worker.py wait --timeout 1800` 阻塞等待在途 worker 完成，禁止高频 `sleep` 轮询。

<a id="随时返回采用与完成"></a>

## 3. 物理门禁与唯一 state=0 收口

- 提交 `request_review` 冻结候选后，系统自动运行 `bin/check_package_closure.py` 并将事实交独立 Reviewer。
- Reviewer 返回 `verdict == "pass"`（且 `0` blocking findings）后，调用 `bin/persist_card.py card <ID> --summary "..."` 核对 `candidate_sha256`、`stateCode == 0` 完整读回与在线 `schema,business,references` 校验，触发单 UUID `unknown-writes` 熔断保护，并回写飞书 `draft_for_review`。
- **绝不允许** Agent 绕过 `persist_card.py` 直接 `publish`、`delete` 或正式 `review submit`。见 [工作台 README](../../README.md)。

<a id="维护发现的正常接续"></a>

### 维护发现的正常接续

在批量生产过程中如发现工具链、沙盒或守卫规则缺陷，应在独立维护分支或临时修补完成后直接恢复在途任务，无需停机清空或重开已有单元运行目录。
