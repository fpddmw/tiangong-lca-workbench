# TianGong LCA Workbench (`tiangong-lca-workbench`)

这里是面向单兵作者与自动化代理（Agent）的开放天工生命周期评价（TIDAS）数据生产工作台。开源仓仅保留可复用的规则、Skills、门禁与看板接口；所有任务执行现场、原始文献与本机归档全部留在 `.gitignore` 的 `workspace/` 运行区。

<a id="当前最高原则"></a><a id="从原任务开始"></a>
- **单兵 / 自动化闭环（先锁 Flow、再建闭环 Process 包）。** 所有开放作者与自动 Agent 从 [`WORKER_PROTOCOL.md`](WORKER_PROTOCOL.md) 起步，经 `python3 bin/demand.py` 对接外部 Demand 看板：`pull --status open --ready-only` 拉取依赖已就绪卡片 → `claim`（DAG 前置门禁 + 飞书读回 CAS 防撞锁）并在 `workspace/runs/<demand-id>/` 初始化现场与 `skeleton.json` → 在隔离目录 `bin/env_run.py research --cwd workspace/runs/<id>` 取证并遵守 [`docs/data/mass-balance-checklist.md`](docs/data/mass-balance-checklist.md)（溶液浓度折算与干基/水/总重三重守恒） → 运行 `python3 bin/check_package_closure.py`、静态校验、`composeFlowName` 长度检查及科学独审 → 按 **`Source -> Flow -> 读回 -> register-flow -> Process -> 读回 -> 在线校验`** 顺序落库 `state=0` → 若影响现库旧流边则 `export-console-issue` 提交 `needs-console` Issue → `close` 回写并归档至 `.gitignore` 的 `workspace/archive/{draft-saved,completed,abandoned}/`。
- **中央预指派与本机主审（正交协同路径）。** 有中央委派整包时走[三表与领包入口](docs/workspace/central-packages.md)（与开放单兵闭环经 `bin/demand.py` 边界正交并存）。本机主审承接全包、派出作者、采用并交回；中央维护者指定范围、承接者及机器，核收或退回；数据写入沿天工原授权和回执。
- **隐私与本机层隔离。** 本机凭据（`.env` `0600`）、账号绑定（`.control/accounts.local.json`）、工具链路径（`.control/runtime.local.json`）、原始 PDF/DOCX（`workspace/sources/`）、本机参考包与增量流台账（`workspace/references/`、`flow_registry_overlay.jsonl`）与本机任务账本（`.control/harness.sqlite*`）均留在 `.gitignore` 本机层；共享 `.agents/skills/` 已纳入 Git 并由 `bin/check_skill_lock.py` 校验哈希。
- **入库硬边界（先于一般写入授权）。** 数据库仅接纳已声明研究边界内、具备可核对物料与能源实物输入输出的单元过程数据（中国地域须有实际依据，禁止海外数据假闭合 `CN`），并须满足来源限制。缺乏透明实物投入清单、仅报告单指标（如仅 GHG）分阶段/汇总结果的文献（无论是否中国数据），以及欧洲/ELCD 受限聚合背景和可能收费/版权受限库，一律放 [workspace/references/](workspace/references/README.md) 仅限本地对照，禁入天工。改名、换 UUID、改中国地域或单元过程/LCI 标签均不能绕过；写前核 [入库硬边界](docs/data/rules.md#database-admission) 与 `policy.data_admission`。
- **单 UUID 最新活跃版本主线与五项守则。** 研制、修订、缺口统计与 2.0 基线按 UUID 仅跟进唯一最新活跃主线（`policy.data_lifecycle`）；严禁将未过科学复核与门禁的 `state=0` 后继草稿盲推为 `100` 覆盖公开旧版，遵守 [参考数据包保护](docs/data/reference-packages.md)（`policy.reference_data_protection`）与 [`docs/data/mass-balance-checklist.md`](docs/data/mass-balance-checklist.md)（`policy.authoring_guardrails`，`en` 字段禁止中文、`generalComment <= 500` 字）。

<a id="权限和恢复"></a>
- **操作与恢复。** 操作平台前核对账号、对象、动作和授权，写后读回；效果未知时查原尝试，用户叫停后依原授权恢复。遇到超出边界的原则/Console 问题按 `.github/ISSUE_TEMPLATE/` 上报 Leader。详见 [权限与恢复](docs/data/authority.md) 与 [现行开发原则](docs/data/principles.md)。
- **维护与上游边界。** 本工作台基础设施（`bin/`、`tests/`、Hook 与校验脚本）由 [维护者](roles/maintainer.md) 直接复现、修复并回验；**任何修改本仓架构、看板接口、门禁或清理旧代码前，须先核对 [工作台演进蓝图与修改守则](docs/workspace/evolution-roadmap.md)**（四项不可推翻契约、Stage 0→1→2 量化门槛、先保多模型适配器再删旧调度器原则）。历史多角色 `bin/harness.py` / `roles/` 仅作兼容留存。天工上游仓（`tiangong-cli`、`data-foundry`、`tidas` 等）缺陷默认以脱敏英文 GitHub Issue 为先并跟踪官方版本接入，未经用户另行具名委派不发起上游实现或 PR。
