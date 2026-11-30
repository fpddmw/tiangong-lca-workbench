# TianGong LCA Open Worker Protocol (单兵与自动化 Agent 标准作业协议)

本协议面向所有开源贡献者与自动化执行 Agent：只需按本页 8 步闭环从看板接单、研发数据、过门禁、写回并循环领下一单。

> **双轨定位说明**：本协议与 `bin/demand.py` + `bin/check_package_closure.py` + `workspace/runs/<demand_id>/` 是**单卡单兵轨道**的唯一标准作业线（配套自动 Skill：[`.agents/skills/workbench-card-runner/SKILL.md`](.agents/skills/workbench-card-runner/SKILL.md) 与新手指南 [`docs/onboarding/student-quickstart.md`](docs/onboarding/student-quickstart.md)）。需协同多作者与独立科学独审的复杂多工序**场景整包**，走 [`docs/workspace/central-packages.md`](docs/workspace/central-packages.md) + [`roles/`](roles/README.md) + `bin/harness.py` 主审轨道。

---

## 一、8 步自动化接力闭环

```text
setup_local --doctor -> pull --ready-only -> claim (DAG + readback) -> research & author
   -> offline closure + CLI validate + composeFlowName -> independent review
   -> ordered save/readback + register-flow -> export-console-issue (if needed) + close -> next
```

1. **环境自检（每台新机器 / 新会话一次）**
   ```sh
   .venv/bin/python bin/setup_local.py --init --assignee <your_handle>   # 首次初始化写入 .env (0600) 唯一人名标识 DEMAND_ASSIGNEE
   .venv/bin/python bin/setup_local.py --doctor
   .venv/bin/python bin/check_upstream_updates.py   # 可选：跳过 24h 缓存，直接只读核对远端 CLI/SDK/Skills（或 make check-updates）
   ```
   确认 `"ok": true`、`env.demand_assignee.status == "ready"`、`upstream_updates.blocking_updates` 为空且 `research_tools` 四项就绪（`setup_local.py --doctor` 默认复用 `.harness-local/upstream-updates/latest.json` 24h 缓存，升级后可加 `--refresh-updates`，离线跳过可加 `--no-upstream-check`）。

2. **拉取上游依赖已就绪的待办任务（`--ready-only`）**
   ```sh
   .venv/bin/python bin/demand.py pull --status open --ready-only --wave Wave_1_Foundation --limit 10
   ```
   - `--ready-only` 会自动过滤掉仍消耗未创建 `TO_CREATE_IN_DW:*` 上游流的卡片，只返回可立即动工的任务。
   - 如需排查单张卡片的阻塞前驱：`.venv/bin/python bin/demand.py check-deps <demand_id>`。

3. **认领并初始化隔离现场（CLI/Skills 一致性、DAG 检查和飞书读回）**
   ```sh
   .venv/bin/python bin/demand.py claim <demand_id> --lease-hours 24   # 自动绑定 .env 的 DEMAND_ASSIGNEE；如需区分批次可用 --assignee <handle>/<tag>
   ```
   - 认领前会自动核对本机 `skills-lock.json` 与基于 24h 本地缓存的远端 CLI/Skills 一致性（仅锁定 Skill 路径变动或 CLI 版本落后阻断；仅非 Skill 提交或传递依赖 `@tiangong-lca/tidas-sdk` 不阻断）。遇阻断时先升级并加 `--refresh-updates`，应急显式跳过可加 `--allow-stale-tools`。
   - 若上游存在尚未注册的净新流，默认拒绝认领以防重复造流（同一强连通环 `SCC` 显式协同可加 `--allow-unresolved-deps`）。
   - 飞书后端写前复读原行，写后核对持有人并在稳定间隔后再次确认。检测到其他持有人就报告冲突。服务端更新没有原子版本条件，最后一次读回后的覆盖仍有可能。
   - 认领成功后现场自动生成于 `.gitignore` 下的 `workspace/runs/<demand_id>/`（含 `demand.json`、已合并终版锁库与增量回流的 `skeleton.json` 及 `README.md`）。

4. **隔离取证与依据守则建模**
   - 文献检索、全文下载与 PDF 解析统一在当前工单目录执行（禁止共用 `work/` 导致并发写穿）：
     ```sh
     .venv/bin/python bin/env_run.py research --without-project-env --cwd workspace/runs/<demand_id> -- <public_tool_cmd>
     ```
   - 公开来源下载和本地处理使用上面的无凭据入口。已配置凭据的研究服务通过宿主提供的研究工具调用。
   - 原始 PDF/DOCX 存入 `workspace/sources/<demand_id>/`。
   - 制作新候选前，按[候选初始化](docs/tools/candidate-initialization.md)固定对象身份。
   - 严格遵守三大科学/门禁底线：
     - [入库硬边界](docs/data/rules.md#database-admission)（缺透明实物投入清单、仅报告单指标 GHG、ELCD/欧陆商业受限来源一律仅放 `workspace/references/local-only/` 并使用 `--status abandoned` 退单）。
     - [EF 3.1 保护合同](docs/data/reference-packages.md)（只读引用，严禁新建版本或修改）。
     - [五项内测硬原则与质量守恒模板](docs/data/mass-balance-checklist.md)（溶液浓度折算、干湿基三重守恒、禁止将 `m³` 旧骨架用量直接照搬到 `kg` 目标流）。

5. **离线矩阵闭环 + Flow SDK/CLI 四重门禁 + TIDAS 静态检查（写前必过）**
   - 若新建或更新了 `Flow`，必须先经统一 SDK + `tidas_flows.yaml` 方法学 + 官方 CLI Gate 工具构造/规范化并过门禁：
     ```sh
     .venv/bin/python bin/flow_tool.py build --spec workspace/runs/<demand_id>/flow-spec.json --output workspace/runs/<demand_id>/flow.json
     # 或更新已有 Flow：
     .venv/bin/python bin/flow_tool.py update --input <existing.json> --patch <patch.json> --output <out.json>
     # 对既有 Flow 文件强制复验四重 Gate（SDK + CLI + 双语方法学 + 红线）：
     .venv/bin/python bin/flow_tool.py validate workspace/runs/<demand_id>/flow.json --json
     ```
     （注意：`geography.locationOfSupply` 非必填；`name.flowProperties` 仅在有定量规格属性时填写、否则省略；`common:synonyms` 推荐填写。）
   - 矩阵闭环门禁（`NET_NEW_GAP == 0`、禁止旧 `HELD_M3` / 泛化废物汇 / 污染供方）：
     ```sh
     .venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id> \
       --reference-documents workspace/sources/<demand_id>/reference-documents.json
     ```
     （开箱即用：默认直接加载随仓受控的 [`.control/flow-guardrails.json`](.control/flow-guardrails.json) 黑名单与 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz) 保护索引，不再强制依赖 `.gitignore` 本机表。`--reference-documents` / `--references` 可复用同一份传给 `dataset process validate --reference-documents` 的只读参考合集或 `ref-flows/` 目录，用于权威核验外引技术流、基本流 `LCIMethod.typeOfDataSet`、三跳 `FlowProperty/UnitGroup` 单位及换算；省略时对官方 EF 3.1 族回退查随仓保护索引。仅在需要严格对照本机矩阵清单时，才需显式传入 `--manifest` 或 `--catalog`；纯证据交付委派可在 `demand.json` 声明 `verification_kind: "evidence"`。）
   - 原生 CLI schema / business 校验 + `composeFlowName` 完整名称长度校验（详见 [workflows/dataset-review/门禁与引用检查.md](workflows/dataset-review/门禁与引用检查.md)）。
   - `check_package_closure.py` 同时离线校验双语名称与版本号硬门禁：四段名称 `en`/`zh` 对称、`treatmentStandardsRoutes` 与 `mixAndLocationTypes` 不重复、`en` 不含中文或全角标点、`zh` 不含未翻译英文模板短语、每条 `exchange.generalComment` ≤ 500 字符、`common:permanentDataSetURI` 非空，且净新建数据集统一使用 `01.01.000`（严禁 `00.*` 版本；修订须声明 `common:referenceToPrecedingDataSetVersion` 并递增）。

6. **独立科学复核**
   - 在与作者隔离的独立上下文（如独立 subagent）按 [workflows/dataset-review/科学独审.md](workflows/dataset-review/科学独审.md) 核查证据、单位基准、干湿基守恒与残差局限；重大局限如实披露，不得隐藏问题。

7. **按严格依赖顺序写草稿（`state=0`）、读回并增量回流新 Flow**
   - 默认授权允许保存作者本人 `state=0` 草稿（见 `.control/policy.json`）；**严禁未经明确授权执行 `review submit`（非 dry-run）或 `publish`（`state=100`）**。
   - 执行顺序：**`Source`（若新建）→ `Flow`（若新建/更新：必须经 `bin/flow_tool.py` 过四重门禁）→ 完整读回 Flow 并复跑 `bin/flow_tool.py validate` → `register-flow` 登记增量台账 → `Process` → 完整读回 Process → 在线校验 `validate --checks schema,business,references` → 只读预演 `review submit --dry-run`**。
   - 若本单新建了 `Flow` 替换 `TO_CREATE_IN_DW:<canonical_flow_id>`，读回验证后立即执行：
     ```sh
     .venv/bin/python bin/demand.py register-flow \
       --canonical-id <canonical_flow_id> \
       --flow-key <uuid@01.01.000> \
       --unit <kg|m3|kWh|...> \
       --demand-id <demand_id> \
       --status state0_saved \
       --replaces <legacy_held_flow_key_if_any> \
       --readback workspace/sources/<demand_id>/readbacks/flow-readback.json \
       --registered-by <your_name>
     ```
     登记后，下游依赖卡片将自动在 `pull --ready-only` 解锁并自动绑定新 `uuid@01.01.000`！

8. **按需导出旧流迁改协同单、结单回写并自动进入下一单**
   - 若新建的 Flow 替换了现库带病旧 Flow 或有受影响历史边等待维护者在平台侧批量迁改，编写符合 [`schemas/console-action.schema.json`](schemas/console-action.schema.json) 的 `console_action_needed.json`，运行：
     ```sh
     .venv/bin/python bin/demand.py export-console-issue <demand_id>
     ```
     并在 GitHub 提交 `needs-console` Issue（模板：`.github/ISSUE_TEMPLATE/needs-console.yml`）。
   - 回写飞书 / 本地看板状态并归档（自动绑定 `.env` 的 `DEMAND_ASSIGNEE`，或使用 `<DEMAND_ASSIGNEE>/<tag>`；请勿另起机器/批次名覆盖本人标识；如遇到看板超时重试，保持相同参数重跑或传 `--receipt-id` 补齐缺失侧）：
     - 已保存完整 `state=0` 草稿并过独审，待维护者批量送审授权 / 旧流边迁改：`close <demand_id> --status draft_for_review --reason-code draft_saved:ready-for-submit --result-ref <uuid@ver> --summary "..."`（自动归档至 `workspace/archive/draft-saved/`）
     - 已获准并完成正式送审：`close <demand_id> --status submitted --result-ref <uuid@ver> --review-id <id> --summary "..."`（自动归档至 `workspace/archive/completed/`）
     - 外部真阻塞（付费墙、缺证据、原则待裁决）：`close <demand_id> --status blocked --reason-code blocked:<reason> --summary "..."`（留在 `workspace/runs/<id>/`）
     - 触发入库红线或无合法证据：`close <demand_id> --status abandoned --reason-code rejected:admission-boundary --summary "..."`

---

## 二、问题升级入口（旧流迁改 / 原则裁决 / 门禁修复）

遇到超出单兵边界的问题时，直接通过 GitHub Issue 模板上报，勿在本地私自绕过：

| 场景 | GitHub Issue 模板 | 触发时机 |
| --- | --- | --- |
| 需要维护者在平台侧批量迁改现库旧边或授权发布 | [`.github/ISSUE_TEMPLATE/needs-console.yml`](.github/ISSUE_TEMPLATE/needs-console.yml) | 新建清洁 `Flow` 读回后，配合 `bin/demand.py export-console-issue <id>` 提交 |
| 遇到未明确的方法学/拆分/边界原则裁决 | [`.github/ISSUE_TEMPLATE/needs-principle.yml`](.github/ISSUE_TEMPLATE/needs-principle.yml) | 多产品分配歧义、新型工艺边界等需 Leader 定原则后沉淀进 `.control/policy.json` |
| 发现工具坑、Schema 陷阱或静态门禁漏报 | [`.github/ISSUE_TEMPLATE/pitfall-or-gate-fix.yml`](.github/ISSUE_TEMPLATE/pitfall-or-gate-fix.yml) | 把一次性踩坑固化为 `bin/` 确定性检查与单元测试 |

---

## 三、常见术语速查

- **`skeleton.json`**：为当前工单预编译的工艺输入/输出参考结构，已把可用背景流与已回流净新流映射为精确 `uuid@version`。
- **`TO_CREATE_IN_DW:<cid>`**：尚无合法 UUID 的净新参考流占位符；对应工单须先建清洁 `Flow` 并通过 `register-flow` 注册，下游才会解锁。
- **`HELD_M3`**：历史库中错误以体积 `m³` 作为质量型化工品参考属性的旧流（如 `74839d3b@01.01.000`），严禁新过程引用，必须替换为干净 `kg` 新流并交 `needs-console` 迁移旧边。
- **`SCC`（Strongly Connected Component）**：工业互供耦合环（例如磷酸↔循环水）；如确需并线攻坚，需与相邻环工单确认清晰单位接口后方可加 `--allow-unresolved-deps`。
- **`state=0` vs `state=100`**：`state=0` 为作者活动草稿（单兵默认授权可保存读回）；`state=100` 为全库公开正式版本（须另有明确提交审核与发布授权）。
