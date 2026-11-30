# 上游工具依赖边界、归属判定与维护回验

> [!NOTE]
> **文档说明与适用范围**
>
> - **文档状态**：活跃主线（本仓库关于上游依赖边界与缺陷归属的唯一权威规范 / SSOT，对应 [`.control/policy.json`](../../.control/policy.json) 的 `engineering_delivery`）。
> - **目标读者**：工作台维护者（[`roles/maintainer.md`](../../roles/maintainer.md)）、修改 `bin/` 门禁或工具链的 Agent、排查 CLI / SDK / Skill / 平台异常的贡献者。
> - **内容定位**：界定本工作台与天工上游通用工具的职责分界、缺陷/需求归属判定原则（本仓优先、通用才上提）、上游版本巡检与官方更新回验流程，以及脱敏英文 Issue 提报与工程授权边界。
> - **关联契约**：[演进蓝图与修改守则](../workspace/evolution-roadmap.md) ｜ [权限与恢复](../../AGENTS.md#权限和恢复) ｜ 更新日期：`2026-11-27`

---

## 一、核心原则：本仓优先、通用才上提（Local-First, Upstream Only When Universal）

`@tiangong-lca/cli`、`@tiangong-lca/tidas-sdk`、`tiangong-lca/agent-skills`、`tiangong-lca/platform` 与 `tiangong-ai` 是服务全天工 LCA 生态的**底层通用工具**；`tiangong-lca-workbench` 则是面向特定数据生产流水线的**场景化工作台**。

因此，遇到数据质量问题、生产卡点或新校验需求时，**默认先在本工作台内解决**；只有可抽象为全生态通用缺陷或高复用基础能力的问题，才向上游仓库提交 Issue。

<a id="归属判定三问"></a>
### 归属判定三问（全“是”才提上游，任一“否”留本仓）

1. **普适性检验**：脱离本工作台后，外部研究者、教学团队或其他行业的 LCA 用户在使用 CLI / SDK / Skill 时，是否同样会遇到该问题或需要该能力？
2. **性质检验**：它是否属于客观的协议 / Schema / 运行时 / 持久化 Bug，或面向全生态的高复用基础能力——而非本团队、本生产线的业务策略、命名/版本口径或经验启发式？
3. **成熟度检验**：该规律或方案是否已在本仓通过离线门禁与单元测试验证低误报、足够稳定，值得抽象进上游公共契约？

### 职责边界与反向红线对照表

| 判定维度 | **留在本仓（`tiangong-lca-workbench`）** | **上提上游（`tiangong-lca/*` Issue）** |
| :--- | :--- | :--- |
| **核心判据** | 特定数据生产口径、项目级质量门禁、启发式清洗、看板与多宿主编排 | 客观运行时 / 协议 / Schema / 存储缺陷，或全生态高复用通用基础能力 |
| **典型事项（示例）** | 净新增初始版本锁定 `01.01.000`、双语四段对齐与中英混杂启发式、`exchange.generalComment <= 500`、溶液浓度与三重质量守恒检查、Demand 看板与宿主适配（`bin/dataset_checks/content_hygiene.py`、`bin/check_package_closure.py`） | CLI 读回静默不落盘、`--dry-run` 误写、Schema 序列化错误、普遍性权限路由 403、SDK/Skill 公共脚本运行缺陷（如历史 `CLI #373` / `#504` / `#548`、`Skills #165`） |
| **处理路径** | 由维护者直接在本仓复现、修改代码/门禁、补齐 `tests/` 单测并跑通 `make check` | 先查重，按第四节提交脱敏英文 Issue，跟踪官方发版并在本仓回验接入 |
| **反向红线（严禁越界）** | ⛔ 严禁把本仓特定业务口径、版本号约定或正则启发式塞进通用 CLI / SDK / Skills 污染上游 | ⛔ 严禁直接篡改已锁定的 `.agents/skills/` 文件，或在本仓写隐蔽旁路掩盖上游真实 Bug 而不留追溯 |

---

## 二、上游工具依赖矩阵与调用边界

| 上游工具 / 仓库 | 定位与职责 | 本仓消费入口 | 本仓边界说明 |
| :--- | :--- | :--- | :--- |
| `@tiangong-lca/cli`（`tiangong-lca/cli`） | 天工数据读写、校验、模型重算、送审与审核查询公共 CLI | `bin/launch.py`、`bin/env_run.py`（见 [`data-cli.md`](data-cli.md)） | 本机版本登记在 `.control/runtime.local.json`，升级只采用官方发行版 |
| `@tiangong-lca/tidas-sdk`（`tiangong-lca/tidas-sdks`） | TIDAS Schema、类型与通用校验/构造库（随 CLI 捆绑或按需引用） | 随 `@tiangong-lca/cli` 间接调用 | 不向上游强推单仓业务级校验规则 |
| `tiangong-lca/agent-skills`（`.agents/skills/` + `skills-lock.json`） | 通用 LCA / TIDAS 原子工作流技能包 | `bin/check_skill_lock.py` 校验哈希，Agent 只读引用 | **严禁原地私改锁定文件**；本仓自研编排 Skills 放在 `.agents/skills/workbench-*`（升级上游时务必保留，不纳入 `skills-lock.json`），单卡/整包详细说明见 [`docs/onboarding/README.md`](../onboarding/README.md) 与 [`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md) |
| `tiangong-lca/platform` 与 `tiangong-lca/database` | 门户 Web UI、审核审批状态机、持久化与 RPC 契约 | 通过官方 CLI 或平台界面交互 | 仅报告可复现的平台/契约缺陷；全库批量治理不在本工作台范围内 |
| `tiangong-ai`（`tiangong-ai-cli`） | 文献/报告检索与非结构化文档解析 | `bin/launch.py --role research ai` / 取证 Skill | 缺凭据时显式降级，不阻塞公开取证与离线建模 |
| 外部 Agent 宿主（Codex / Claude / DSH / Devin） | 本机执行宿主（非天工上游） | `bin/native_hosts/` 与本机配置 | 宿主接入问题先修本仓本地接口，不在天工上游 Issue 授权范围内 |

---

## 三、版本监测、官方更新接入与回验

### 何时检查

- 日常环境巡检（`.venv/bin/python bin/setup_local.py --doctor` / `make doctor`）时自动触发（复用 24 小时缓存）；
- 开工领卡、领包或发包（`demand.py claim` / `claim-package` / `publish-package`，不含 `--abort-staged`）前自动门禁（复用 24 小时缓存）；
- 排查疑似上游工具缺陷、打算提报 Issue 前；
- 计划将本机 `@tiangong-lca/cli` 或 `.agents/skills/` 同步至远端最新发行版前。

### 只读版本检查与 24h 缓存门禁（零静默覆盖）

本仓库通过只读检查脚本对比本机与远端最新版本，**绝不静默覆盖**已绑定的 CLI 或已锁定的 `.agents/skills/` 文件：

```sh
make check-updates
# 使用 24 小时本机缓存（仅当阻断性更新存在时返回退出码 10）：
.venv/bin/python bin/check_upstream_updates.py --cached --blocking-only --fail-on-update
# 或写入本机报告（.harness-local/upstream-updates/latest.{json,md}）：
.venv/bin/python bin/check_upstream_updates.py --write-report .harness-local/upstream-updates/latest.json
# 可选：在 macOS 上安装每日 09:00 只读提醒（LaunchAgent）：
.venv/bin/python bin/check_upstream_updates.py --install-launchd
```

- **24 小时本地缓存与退避**：自动检查复用 `.harness-local/upstream-updates/latest.json`（默认 TTL 24 小时，可通过环境变量 `WORKBENCH_UPSTREAM_CHECK_TTL_SECONDS` 或 `--ttl-seconds` 调整）；网络检查失败时采用 15 分钟重试退避；本机 `skills-lock.json`、CLI 绑定或 `installation/*/package.json` 发生变更时自动使缓存失效。
- **门禁阻断与降噪口径**：
  - `demand.py claim`、`claim-package`、`publish-package`（`--abort-staged` 除外）以及 `setup_local.py --doctor` 仅在存在**可行动更新**（`@tiangong-lca/cli` / `@tiangong-ai/cli` 有新版、本机版本低于 `installation/*/package.json` 锁定下限、`agent-skills` 在锁定路径内有实质改动、或本机 `.agents/skills/` 与 `skills-lock.json` 校验不一致）时阻断；
  - 仅修改仓库 CI/文档等非锁定 Skill 路径的 `agent-skills` 上游提交自动标为 `non_skill_commits_only`，不阻断开工；
  - 随 CLI 打包分发的传递依赖 `@tiangong-lca/tidas-sdk` 仅记入 `advisory_updates` 提示，不单独阻断；
  - 断网或远端检查超时在门禁侧 fail-open 降级为 `check_failed_warning` 放行，但**本机 `skills-lock.json` 文件篡改/缺失**或**本机 CLI 落后于 `installation/*/package.json`**在离线状态下仍会立即阻断。
- **常用参数**：升级 CLI/Skills 后可通过 `--refresh-updates` 强制刷新 24h 缓存；仅在明确知晓风险需带旧工具应急作业时，在 `claim` / `claim-package` / `publish-package` 传入 `--allow-stale-tools` 显式放行；纯离线快速自检可在 `setup_local.py --doctor` 传入 `--no-upstream-check`。

### 升级与回验闭环

1. 核对上游 Release Notes 与已关注 Issue 的修复说明；
2. 按 [`installation/README.md`](../../installation/README.md) 升级本机 CLI（或经官方渠道同步 `.agents/skills/` 与 `skills-lock.json`）；
3. 运行 `make check PYTHON=.venv/bin/python`（含 `bin/repository.py check`、`bin/check_skill_lock.py` 与全部单元测试），并用原失败反例与正常对照复验；
4. 工具升级不重放任何已成功或状态未知的数据写入，既有科学结论仍以原文与原回执为准。

---

## 四、向天工上游提报 Issue 的标准流程（Issue-First）

1. **先过归属判定三问**：未同时满足[归属判定三问](#归属判定三问)时留在本仓解决，不提上游 Issue。
2. **先查重再开单**：搜索目标仓库已有 Open 与 Closed Issue；同因直接补充评论与版本证据，不重复建单。
3. **脱敏英文内容模板**：Issue 正文使用英文并彻底脱敏，必须包含：
   - 最小可复现输入与步骤（严禁包含 `.env`、个人机器路径、未公开业务数据或版权文献）；
   - 精确工具版本号、实际输出 vs 预期行为；
   - 根因证据、可抽象的通用修复方向及可验证的验收标准。
4. **读回留痕与跟进**：提交后读回并记录 Issue URL；待官方合入发版后再按第三节接入回验。未经用户另行具名委派，不向上游仓库发起源码实现或 PR。

---

<a id="原工程授权"></a>
## 五、工程授权边界与历史溯源

查询当前策略树中绑定的工程交付与上游授权正文：

```sh
.venv/bin/python bin/context.py --policy-key engineering_delivery
```

- **本仓基础设施维护**：`bin/`、`tests/`、Hook、宿主适配与门禁脚本由[`roles/maintainer.md`](../../roles/maintainer.md)直接复现、修复、单测并回验（改动前须核对[演进蓝图与修改守则](../workspace/evolution-roadmap.md)）。
- **具名跨仓工程委派**：仅当用户另行明确委派具体上游仓库与范围时，按[`roles/engineering.md`](../../roles/engineering.md)与[`workflows/workspace/engineering-repair/README.md`](../../workflows/workspace/engineering-repair/README.md)执行。
- **历史溯源说明**：本工作台自私有 `data-workspace` 拆分开源后，早期（2026-09～2026-10）的 v1 工程台账（`ENG-*`、旧授权原件及旧工程索引）保留在私有归档仓供溯源，不再作为本仓库的运行依赖。
