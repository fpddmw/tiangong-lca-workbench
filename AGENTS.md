# TianGong LCA Workbench (`tiangong-lca-workbench`)

这里是面向单兵作者与自动化代理（Agent）的天工生命周期评价（TIDAS）数据生产工作台。开源仓仅保留可复用的规则、Skills、门禁与看板接口；所有任务执行现场、原始文献与本机归档全部留在 `.gitignore` 的 `workspace/` 运行区。

<a id="当前最高原则"></a><a id="从原任务开始"></a>
- **中央预指派与本机主审。** 有中央委派时走[三表与领包入口](docs/workspace/central-packages.md)。本机主审承接全包、派出作者、采用并交回。中央维护者指定范围、承接者及机器，核收或退回。数据写入沿天工原授权和回执。
- **单兵 / 自动化闭环（先锁 Flow、再建闭环 Process 包）。** 通过 `python3 bin/demand.py` 对接外部 Demand 看板（本地 JSON、飞书多维表格/表单、预留 GitHub Issues / TianGong Console）：`pull --wave ...` 按拓扑波次拉单 → `claim` 写租约并在 `workspace/runs/<demand-id>/` 初始化现场与重映射骨架 `skeleton.json` → 研制 Process（含 `unit_process` + 可选 `Model` + `Resulting Process`）并保证**包内技术流 100% 对接至终版锁定 Flow 或本包自闭环 QRef 供方** → 运行 `python3 bin/check_package_closure.py` 门禁及科学独审后保存送审 → `close` 回写结果并自动归档至 `.gitignore` 的 `workspace/archive/{completed,abandoned}/`。
- **隐私与本机层隔离。** 本机凭据（`.env` `0600`）、账号绑定（`.control/accounts.local.json`）、工具链路径（`.control/runtime.local.json`）、原始 PDF/DOCX（`workspace/sources/`）、本机参考包（`workspace/references/`）与本机任务账本（`.control/harness.sqlite*`）均留在 `.gitignore` 本机层；共享 `.agents/skills/` 已纳入 Git 并由 `bin/check_skill_lock.py` 校验哈希。
- **入库硬边界（先于一般写入授权）。** 数据库仅接纳已声明研究边界内、具备可核对物料与能源实物输入输出的单元过程数据（中国地域须有实际依据），并须满足来源限制。缺乏透明实物投入清单、仅报告单指标（如仅 GHG）分阶段/汇总结果的文献（无论是否中国数据），以及欧洲/ELCD 受限聚合背景和可能收费/版权受限库，一律放 [workspace/references/](workspace/references/README.md) 仅限本地对照，禁入天工。改名、换 UUID、改中国地域或单元过程/LCI 标签均不能绕过；写前核 [入库硬边界](docs/data/rules.md#database-admission) 与 `policy.data_admission`。
- **单 UUID 最新活跃版本主线。** 研制、修订、缺口统计与 2.0 基线按 UUID 仅跟进唯一最新活跃主线（`policy.data_lifecycle`）；严禁将未过科学复核与门禁的 `state=0` 后继草稿盲推为 `100` 覆盖公开旧版，并遵守 [参考数据包保护](docs/data/reference-packages.md)（`policy.reference_data_protection`）。

<a id="权限和恢复"></a>
- **操作与恢复。** 操作平台前核对账号、对象、动作和授权，写后读回；效果未知时查原尝试，用户叫停后依原授权恢复。详见 [权限与恢复](docs/data/authority.md) 与 [现行开发原则](docs/data/principles.md)。
- **维护与上游边界。** 本工作台基础设施（`bin/`、`tests/`、Hook 与校验脚本）由 [维护者](roles/maintainer.md) 直接复现、修复并回验；天工上游仓（`tiangong-cli`、`data-foundry`、`tidas` 等）缺陷默认以脱敏英文 GitHub Issue 为先并跟踪官方版本接入，未经用户另行具名委派不发起上游实现或 PR。
