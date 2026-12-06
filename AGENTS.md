# 天工 LCA 协同工作台（Minimal Redline Harness）

**定位**：低摩擦、高自由度、宿主无关的多智能体 LCA 数据生产与校验工作台。任何终端与宿主（Antigravity、Codex、Devin、DSH、Claude Code 或人工 CLI）均可平等编排、认领与交接。

<a id="权限和恢复"></a>

## 唯一 5 条不可逾越物理与平台红线

1. **凭据与隐私隔离**：绝不向外部模型/Worker 暴露 `.env`、`.secrets/`、OAuth 会话与 `.control/*.local.json`（只读放行公共规则 `.control/policy.json`、`.control/flow-guardrails.json` 与 `.control/reference-indexes/`）。
2. **科学物理真实性与离线门禁**：所有候选入库前必须通过 `bin/check_package_closure.py`（EF 3.1 家族保护、净新版本 `01.01.000`、禁止将排放类 `Elementary flow` 用作 `Input`、Exchange 单位与流参考属性量纲一致、禁用投毒/通用废物占位流、严谨物料/碳/能量守恒，禁止臆造数值）。
3. **独立只读科学独审与候选哈希绑定**：任何可构建草稿在落库 `state=0` 前，必须由独立只读 Reviewer 完成审查并通过 `PASS`；`bin/persist_card.py` 强制校验磁盘文件计算的 `candidate_sha256` 与账本 `PASS` 记录一致（Lead 人工越权仅限填写 `--override-reason` 记入审计日志）。
4. **远端写入唯一出口与 `state=0` 封顶**：`bin/launch.py` 禁止 Worker 调用 `dataset publish`、`dataset delete`、非 `--dry-run` `review submit/resubmit` 或未经 `persist_card.py` 的直接 `create`/`save`。所有远端草稿写入均由 `bin/persist_card.py`（带 per-UUID 锁、写后完整 `get` 读回核验与单 UUID `unknown-writes` 熔断）封顶在 `stateCode == 0`。
5. **看板 CAS 与实证回写**：`bin/demand.py` 仅依据已核验的 `state=0` 读回结果推进看板 `draft_for_review` 状态；单卡与整包成员均可流畅认领与关闭。

## 标准入口与四条核心命令

- 岗位职责与分工见 [roles/README.md](roles/README.md)，完整说明见 [README.md](README.md)。
- 本地体检：`.venv/bin/python bin/setup_local.py --doctor`
- 看板认领与关闭：`.venv/bin/python bin/demand.py ...`
- 多池并发派工与等待：`.venv/bin/python bin/worker.py dispatch|review|pools|status|wait`
- 唯一落库收口：`.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "..."`
