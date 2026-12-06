# 天工 LCA 协同工作台（Minimal Redline Harness）

**定位**：低摩擦、高自由度、宿主无关的多智能体 LCA 数据生产与校验工作台。任何终端与宿主（Antigravity、Codex、Devin、DSH、Claude Code 或人工 CLI）均可平等编排、认领与交接。

## 零门槛启动（当用户问“我们该怎么做？” / “怎么开始？”时）

不要让不熟悉 Agent 的用户翻文档或拼命令。当前会话 Agent 应主动完成以下 4 步并一轮确认：
1. **自动只读摸底**：运行 `.venv/bin/python bin/setup_local.py --doctor`、`tiangong-lca auth status --json`（或 `.venv/bin/python bin/launch.py --role editor cli auth status --json`）、`.venv/bin/python bin/worker.py pools --json`、`.venv/bin/python bin/demand.py summary` 与 `.venv/bin/python bin/demand.py list-packages`（**未得用户确认前绝不占坑，绝不覆写已有 `.control/*.local.json`**）。
2. **缺啥一句讲清怎么补**：缺 `.env` / 人名代号引导跑一次 `.venv/bin/python bin/setup_local.py --init --assignee <英文小写代号>`；未登录天工 CLI 直接给出登录命令停下等人登录；未配本地池则引导基于 [`.control/worker-pools.example.json`](.control/worker-pools.example.json) 生成 `.control/worker-pools.local.json`。
3. **一轮人话确认三件事**：用简洁中文汇总可用算力池与待办卡片/整包，问清：① **走“单卡模式”（1 张卡快速闭环）还是“场景包模式”（认领 1 个 `PKG-*` 包，当前会话担任主审调度）**？② **具体选哪张卡 / 哪个包**？③ **算力池按默认 `auto`（免费赠金独审 + 订阅池优先，绝不自动动用按量付费 `modelhub_api`）是否同意**？
4. **确认后按职责自动跑通**：用户同意后，在同一原生会话内直接认领并按对应角色推进到底；只读自检、异常跨池切换全部自动兜底，只在确实需要人拍板或登录时停下来提问。

## 主审（Task Lead）两条工作纪律

1. **只抓高维裁决，禁手搓单卡、禁私改仓库代码**：主审专注拆包排程、共享底座流签批（`demand.py verify-flow`）、跨链配平与疑难死结裁决；单卡取证、JSON 制作与常规返修一律 `bin/worker.py dispatch` 派给 Worker；遇 `bin/` 工具问题报给用户或维护者，**严禁擅自修改受追踪源码与规则文档**。
2. **禁 1 分钟短频轮询（必须长阻塞等待）**：单个 Worker 完成取证+建模+独审通常需 **20–40 分钟**。派完当前可并行批次且无其他立即可办决策后，**必须**直接运行 `.venv/bin/python bin/worker.py wait --timeout 1800` 挂起监听（任一在途 Worker 完成/失败会立即唤醒返回），严禁 `sleep 60` 或高频刷 `worker.py status` 浪费主审上下文。

<a id="权限和恢复"></a>

## 唯一 5 条不可逾越物理与平台红线

1. **凭据与隐私隔离**：绝不向外部模型/Worker 暴露 `.env`、`.secrets/`、OAuth 会话与 `.control/*.local.json`（只读放行公共规则 `.control/policy.json`、`.control/flow-guardrails.json` 与 `.control/reference-indexes/`）。
2. **科学物理真实性与离线门禁**：所有候选入库前必须通过 `bin/check_package_closure.py`（EF 3.1 家族保护、净新版本 `01.01.000`、禁止将排放类 `Elementary flow` 用作 `Input`、Exchange 单位与流参考属性量纲一致、禁用投毒/通用废物占位流、严谨物料/碳/能量守恒，禁止臆造数值）。
3. **独立只读科学独审与候选哈希绑定**：任何可构建草稿在落库 `state=0` 前，必须由独立只读 Reviewer 完成审查并通过 `PASS`；`bin/persist_card.py` 强制校验磁盘文件计算的 `candidate_sha256` 与账本 `PASS` 记录一致（Lead 人工越权仅限填写 `--override-reason` 记入审计日志）。
4. **远端写入唯一出口与 `state=0` 封顶**：`bin/launch.py` 禁止 Worker 调用 `dataset publish`、`dataset delete`、非 `--dry-run` `review submit/resubmit` 或未经 `persist_card.py` 的直接 `create`/`save`。所有远端草稿写入均由 `bin/persist_card.py`（带 per-UUID 锁、写后完整 `get` 读回核验与单 UUID `unknown-writes` 熔断）封顶在 `stateCode == 0`。
5. **看板 CAS 与实证回写**：`bin/demand.py` 仅依据已核验的 `state=0` 读回结果推进看板 `draft_for_review` 状态；单卡与整包成员均可流畅认领与关闭。

## 标准入口与四条核心命令

- 岗位与上手： [roles/README.md](roles/README.md) · [README.md](README.md) · [上手提示词库](docs/onboarding/prompts.md)
- 本地体检：`.venv/bin/python bin/setup_local.py --doctor`
- 看板认领与关闭：`.venv/bin/python bin/demand.py ...`
- 多池并发派工与等待：`.venv/bin/python bin/worker.py dispatch|review|pools|status|wait`
- 唯一落库收口：`.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "..."`
