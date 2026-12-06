# 整包自领、本机执行与中央核收

> [!NOTE]
> 本页说明整包协作机制。入口命令为 `bin/demand.py list-packages`、`bin/demand.py claim-package` 与 `bin/demand.py bind-package-demands`。
总主/中央维护者在看板配置或调度整包，主审从任意宿主或终端会话自选并领取，通过 `bin/worker.py` 并发驱动取证、建模、只读独立科学审稿和 `bin/persist_card.py` 落库。交付时形成 `partially_delivered`（阶段交付）或 `delivered`（整包交付），由 Reviews 表核收或退回。每个数据对象的保存、送审和发布均沿天工原回执与 `state=0` 读回查证。

## 首次接入

在使用任意宿主协作前，先运行 `bin/setup_local.py --init --assignee <你的标识>` 和 `bin/setup_local.py --doctor` 与 `bin/worker.py pools --json`，确认已配置个人看板标识、可用算力池、本地槽位上限及 TianGong CLI 认证可用，再直接认领整包并并发派工。独立单卡贡献者可继续使用 `bin/demand.py claim`。

1. 用 Python 3.12 在独立克隆中重建 `.venv`，运行 `.venv/bin/python bin/setup_local.py --init`。在 `.control/runtime.local.json` 设置稳定的 `workbench_host_id`（或在 `0600` 权限的 `.env` 设 `WORKBENCH_HOST_ID`）。同一台机器续用同一个值；未设置时自动回退到当前系统主机名。
2. 飞书 Base 配置 `central_board.board_id`、`board_url`、`layout: native`。Packages、Demands 和 Reviews 使用三张表并在 `tables` 指定各自 ID（或共表并省略 `tables`）。多账号机器可通过 `FEISHU_LARK_CLI_PROFILE` 选择已登录身份。
3. 中央保护发布列与批复列。工作账号能读完整领取记录，能新增回执并回写工作列；核对权限后配置 `central_authority: protected-fields`（只读查看可用 `central-copy`）。主审自领无终端身份锁、不绑定单次会话 ID。
4. Packages 的 `领取序号` 设飞书系统「自动编号」，单调递增且只含数字。开放包领取时，工作台写入带有确定性 `client_token` 的领取记录并在 `claim_settle_seconds`（默认 15 秒）后对账确认持有人。
5. 文件模式可用 `central_file` 指向共享中央看板 JSON；同目录 `.claims` 记录保留文件锁与领取序号。

## 看板中的三类记录

| 表 | 中央/总主维护的字段 | 工作端写入的字段 |
| --- | --- | --- |
| [Packages](../../examples/packages.template.csv) | 标题、产业链、建设波次、优先级、分配状态、用途、范围项、验收标准或原委派链接、补充说明链接、工作包分组、允许组内接入、分配版次 | 工作状态、最近活动、计划文档链接、交付链接、阶段交付链接、未决范围、未决依赖 |
| [Demands](../../examples/package-demands.template.csv) | 保留原有 27 列。调度绑包使用中央调度包号、调度人、分配版次、共享对象 UUID、写者包号和写入状态 | 承接包号、成员来源；`--new` 新增细卡同时写入标题、对象类型、工作包分组与范围说明 |
| [Reviews](../../examples/reviews.template.csv) | 批复结论、批复人、批复意见、批复版次 | 关联包号、请求事项、依据链接、计划版次、指派版次；阶段交付同步展示未决范围与未决依赖 |

在飞书配置以下字段类型（名称以 CSV 表头为准）：

- 人员列设为单人；`原委派链接`、`补充说明链接`、`计划文档链接`、`交付链接`、`阶段交付链接`、`依据链接` 设为超链接；各版次用数字；`允许组内接入` 用复选框；`范围项` 每行写一个原范围 Demand ID。
- `分配状态` 选项为 `open`、`assigned`、`withdrawn`；`工作状态` 选项为 `claimed`、`partially_delivered`、`delivered`、`handoff_ready`；`成员来源` 选项为 `central_assigned`、`bundle_attachment`、`lead_expanded`。
- `工作包分组` 在 Packages 和 Demands 使用同名选项；`写入状态` 选项为 `assigned`、`reconciling`；`对象类型` 至少含 `flow`、`process`；`状态` 保留单卡既有 7 态选项（含 `draft_for_review`）。
- `批复结论` 选项为 `approved`、`declined`、`accepted`、`returned`。
- `*_json` 由程序按固定 Schema 读写（见[中央看板字段约定](../../schemas/central-package.schema.json)），可从日常视图隐藏。

## 主审领取、绑包、扩包与执行

```sh
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/demand.py claim-package PKG-01
.venv/bin/python bin/demand.py bind-package-demands PKG-01 --demand S-01 --demand S-02
.venv/bin/python bin/demand.py expand-package PKG-01 --new intermediate-flow \
  --title "中间阶段物料流" --target-type flow --scope-summary "原范围 S-01 的中间物料"
.venv/bin/python bin/demand.py heartbeat-package PKG-01
.venv/bin/python bin/demand.py review-request PKG-01 --review-id R-01 \
  --question "请核共享流写者或范围变更" --basis-ref "https://example.invalid/evidence" --plan-revision 1
.venv/bin/python bin/demand.py sync --package PKG-01
```

- `claim-package` 在写入任何自领请求前先校验 `--brief` 哈希，并严格只按 `required_scope` 及已绑定/挂载成员初始化局部 `.control/workbench.sqlite` 任务与 `workspace/runs/<ID>/demand.json`。
- `bind-package-demands` 先对整批成员执行冲突预检，写入原生 `调度人`、`共享对象UUID`、`中央调度包号`、`分配版次` 与 `coordination_json`，并在写入后逐行读回确认。
- 开放包勾选 `允许组内接入`（`allow_bundle_expansion: true`）后，允许运行 `expand-package` 挂载同组未分配空卡或登记 `--new` 子项；`allow_bundle_expansion` 为 `false` 时系统硬拦截未经批准的扩包。

## 计划文档、核收与交付

主审可在飞书维护[活计划与阶段交付](templates/central-package-live-plan.md)，并以 `update-plan-doc` 登记只读快照指针与哈希；总主或中央可通过 `publish-guidance` 写入指导说明，并通过 `review-decide` 给出带批复版次与计划哈希核对的结论：

```sh
.venv/bin/python bin/demand.py update-plan-doc PKG-01 --url "https://example.invalid/live" \
  --snapshot-ref "https://example.invalid/snapshot-v1" --revision 1 \
  --local-mirror workspace/inbox/plan-v1.md --summary "阶段一边界与交付"
.venv/bin/python bin/demand.py review-decide PKG-01 --review-id R-01 \
  --action approved --comment "同意新范围" --plan workspace/inbox/revised.md --scope S-01
.venv/bin/python bin/demand.py deliver-package PKG-01 --stage \
  --result-ref "https://example.invalid/stage" --evidence workspace/inbox/stage.md \
  --pending-dependency "等待 S-02 数据"
.venv/bin/python bin/demand.py deliver-package PKG-01 \
  --result-ref "https://example.invalid/delivery" --evidence workspace/inbox/delivery.md
```

- `deliver-package --stage` 会自动从本地任务账本提取未决成员（或采用 `--remaining-scope` 指定清单）并与 `--pending-dependency` 一同回写到飞书 `Packages` 的「未决范围」「未决依赖」列。
- 若多轮复试，确定性 `receipt_id` 与 `client_token` 会按原事件文件幂等重放；单卡推进至 `draft_for_review` 时，系统强制核验本机 `readbacks/process-readback.json` 与 `stateCode=0` 读回回执（或显式 `--override-reason` 审计覆盖）及实时包成员/版次一致性。平台操作授权详见[数据操作权限](../data/authority.md)。
