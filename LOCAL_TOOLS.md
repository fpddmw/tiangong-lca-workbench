# 本地工具与命令速查（Local Tools）

所有工具命令均在仓库根目录通过 `.venv/bin/python` 执行，不依赖终端类型。

## 1. 环境体检

```sh
.venv/bin/python bin/setup_local.py --init --assignee <your_handle>
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/worker.py pools --json
```

## 2. Demand 看板与包初始化

```sh
.venv/bin/python bin/demand.py pull --status open
.venv/bin/python bin/demand.py show <DEMAND_ID>
.venv/bin/python bin/demand.py claim <DEMAND_ID>
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>
.venv/bin/python bin/demand.py register-flow --canonical-id <cid> --flow-key <uuid>@01.01.000 --unit kg --demand-id <DEMAND_ID>
```

## 3. 并发 Author、独立 Review 与 Wait

```sh
# 后台并发派工 Author（自动挂接 read-only 独立审查 + 多池自动容错）
.venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach

# 单独触发独立只读审查并等待结果
.venv/bin/python bin/worker.py review --unit <DEMAND_ID> --artifacts workspace/runs/<DEMAND_ID>/process_*.json workspace/runs/<DEMAND_ID>/source_*.json --question "Delivery review" --wait

# 阻塞等待至少一个运行中 worker 结束
.venv/bin/python bin/worker.py wait --timeout 1800
.venv/bin/python bin/worker.py status --active
```

## 4. 离线红线门禁与唯一 state=0 落库

```sh
# 显式指定候选文件执行离线闭合与物理红线校验
.venv/bin/python bin/check_package_closure.py workspace/runs/<DEMAND_ID>/ \
  --candidate workspace/runs/<DEMAND_ID>/process_*.json \
  --candidate workspace/runs/<DEMAND_ID>/source_*.json

# 校验 PASS review candidate_sha256 并持久化 state=0 + 回写飞书
.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "Reviewed state=0 draft"
```
