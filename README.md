# tiangong-lca-workbench

面向 TianGong LCA 数据生产与校验的轻量化多智能体协同工作台：Harness 只守 5 条不可逆物理/平台红线，其余调度、并发、宿主选择与协作方式完全自由。

> **零门槛快速开跑**：如果你不熟悉 Agent 或命令行，只需在仓库根目录打开任意 Coding Agent（Antigravity / Codex / Claude Code / DSH）并问一句 **「我们该怎么做？」**（详见 [上手提示词库](docs/onboarding/prompts.md)），Agent 会自动体检环境、引导补齐登录/算力池并一键询问你选“单卡”还是“场景包”开干。

## 一、核心原则

1. **宿主平等与零身份枷锁**：`AGENTS.md`、`.control/workbench.sqlite` 与全部 CLI 不绑定终端身份；Antigravity、Codex、Devin、DSH 或终端人工作业拥有完全同等权责。
2. **多算力池与无感自动容错**：支持 `grant_api` > `subscription` > `modelhub_api`（需显式点名）多池并发。`worker.py dispatch` 与 `ReviewService` 在配额耗尽、429 限流或传输失败且未产生远端副作用时**自动无缝切换至下一可用池**。
3. **纯物理门禁在落库端口收拢**：Worker 可在个人工作目录 `workspace/runs/<unit_id>/` 自由建模、多 Source 引用与本地验证；所有红线只在 `persist_card.py`、`launch.py`、`check_package_closure.py`、`local_check.py` 与 `demand.py` 五个物理出口精确拦截。

## 二、快速开始（4 步闭环）

```sh
# 1. 初始化并核验本机环境、TianGong CLI 与 5 个本地算力池
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/worker.py pools --json

# 2. 拉取并认领需求卡或整包（自动生成 workspace/runs/<ID>/）
.venv/bin/python bin/demand.py pull --status open
.venv/bin/python bin/demand.py claim <DEMAND_ID>
# 或认领整包：.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>

# 3. 并发派工 Author（自动挂载独立只读 Reviewer + 自动容错）并阻塞等待完成
.venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach
.venv/bin/python bin/worker.py wait --timeout 1800

# 4. 校验独立 PASS 审阅哈希并唯一落库 state=0（支持多 Source + 单 UUID 熔断）
.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "Completed and reviewed"
```

> 兼容指令：`bin/harness.py`（`work-capacity` / `work-packages` / `work-show --mine --wait-seconds N` / `work-dispatch` / `wait`）直接映射到上述精简引擎。

## 三、多算力池路由优先级（`.control/worker-pools.local.json`）

- 模板参考：[`.control/worker-pools.example.json`](.control/worker-pools.example.json)。
- 默认优先级：`grant_api`（免费赠金直连 Responses API 独立只读审查，默认 `max_steps >= 80`、启用并发工具调用） → `subscription`（Devin Pro / DSH Cluster / Codex 隔离订阅池） → `modelhub_api`（按量兜底，`auto_eligible: false`，`--pool auto` 永不自动触发）。
- 并发控制由 `.control/pool-slots/*.lock` 系统级 `fcntl` 文件锁保障，进程结束或异常退出时由操作系统自动释放，不存在隔夜假锁。

## 四、目录结构

| 目录 | 作用 |
| --- | --- |
| `bin/` | 核心精简脚本（`cli_guard.py`、`ledger.py`、`pools.py`、`review_service.py`、`worker.py`、`persist_card.py`、`check_package_closure.py`、`demand.py`） |
| `.control/` | 跟踪的公共规则（`policy.json`、`flow-guardrails.json`、`profiles/`）与本机 gitignored 状态（`*.local.json`、`workbench.sqlite`、`pool-slots/`、`unknown-writes/`） |
| `roles/` | 精简岗位说明书（见 [roles/README.md](roles/README.md)） |
| `docs/data/` | 数据科学规范、平衡核查清单与参考规则（见 [docs/README.md](docs/README.md)） |
| `tests/` | 单元测试与红线门禁测试（运行 `make check`） |
| `workspace/runs/<id>/` | 每张需求卡/成员单元的独立运行目录、候选 JSON、冻结独审与持久化回执 |
