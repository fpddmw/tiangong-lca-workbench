# 中央派包、本机执行与核收

中央维护者从 Packages 指派整包。本机主审领取后按[业务流程](../../workflows/business-flow/README.md)组织调研、派工、独审和采用。主审交回时形成 `partially_delivered`（阶段交付）或 `delivered`（整包交付）。中央在 Reviews 核收或退回准确的一次交付。每个数据对象的保存、送审和发布沿天工原回执查证。

## 首次接入

1. 用 Python 3.12 在独立克隆中重建 `.venv`，运行 `.venv/bin/python bin/setup_local.py --init`。在 `.control/runtime.local.json` 设稳定的 `workbench_host_id`，或在权限为 `0600` 的 `.env` 设 `WORKBENCH_HOST_ID`。同一台机器续用同一个值。旧配置可回退到当前系统主机名。
2. 在本机 runtime 的 `central_board` 配置 `board_id`、`board_url`、具名 `central_principals`、三张表的 `tables` ID 和 `layout: native`。人员字段使用单人，`central_principals` 使用当前传输返回的飞书人员 ID。主审在原会话运行 `demand.py package-identity`，中央用输出配置本机 `lead_bindings[飞书人员ID] = {"actor": <lead>, "machine": <machine>}`。中央用同一命令取得自己的 `lead`，配置 `central_actors[飞书人员ID]`，供中央 CLI 核对。
3. 对启用高级权限的 Base，实际核对两端身份和字段写权限后选择 `central_authority: protected-fields`。中央独占中央列，指定的工作账号维护其包的工作列和已获准工作组的成员列。保留规则对共享对象的唯一写者约束。只读工作账号使用 `central-copy`，由中央依据 `workspace/central-packages/` 原回执代录，工作端重跑原命令独立读回。
4. 文件看板用 `central_file` 指向独立保管的中央文档，文档带 `board_id` 和 `packages`、`demands`、`reviews` 数组。每行保留业务 ID、`record_id` 和 `central` 对象。工作端回执留在单独的 Demands JSON。没有 `layout: native` 的飞书配置沿既有 JSON 列契约读取。启用原生布局时先建立字段和权限，再由中央把在用委派与批复按原回执接入。

## 三张表

| 表 | 中央维护的业务字段 | 工作端写入的业务字段 |
| --- | --- | --- |
| [Packages](../../examples/packages.template.csv) | 标题、产业链、建设波次、优先级、分配状态、主审、指派人、原委派链接、用途、范围项、工作包分组、允许组内接入。分配版次随委派由程序记录。 | 工作状态、最近活动、交付链接、阶段交付链接、未决范围、未决依赖 |
| [Demands](../../examples/package-demands.template.csv) | 保留原有 27 列。中央调度使用中央调度包号、调度人、分配版次、共享对象 UUID、写者包号和写入状态。 | 承接包号、成员来源。新增细卡同时写入标题、对象类型、工作包分组和范围说明。 |
| [Reviews](../../examples/reviews.template.csv) | 批复结论、批复人、批复意见、批复版次 | 关联包号、请求事项、依据链接、计划版次、指派版次。阶段交付的核收行同时展示未决范围和未决依赖。 |

在飞书配置以下类型。名称以 CSV 表头为准。

- 人员列设为单人，`原委派链接`、`交付链接`、`阶段交付链接`、`依据链接`设为超链接。各版次用数字，`允许组内接入`用复选框。范围项每行写一个原范围 ID。
- `分配状态`选项为 `assigned`、`withdrawn`。撤下或变更当前分配字段后，工作端会重新核对已封存委派。`工作状态`选项为 `claimed`、`partially_delivered`、`delivered`、`handoff_ready`。`成员来源`选项为 `central_assigned`、`bundle_attachment`、`lead_expanded`。
- `工作包分组`在 Packages 和 Demands 使用同名选项。`写入状态`选项为 `assigned`、`reconciling`。`对象类型`至少有 `flow`、`process`，`状态`保留单卡既有 7 态选项（含 `draft_for_review`，与 `schemas/demand.schema.json` 一致）。
- `批复结论`选项为 `approved`、`declined`、`accepted`、`returned`。`产业链`、`建设波次`和`优先级`可设为单选用于视图；其余新增说明字段用文本。
- `*_json` 是由程序读写的文本列，可从日常视图隐藏。按中央与工作端划分实际编辑权限。字段和回执格式见[中央看板字段约定](../../schemas/central-package.schema.json)。

中央在 Packages 填好指派字段后运行 `assign-package PKG-01 --brief workspace/inbox/original.md`。程序记录原文件哈希、准确主审、机器及版次。中央要移交已分配的包时，先从原现场收到 `prepare-handoff` 回执，再改名并登记新版。主审发出协调请求或登记交付后，程序创建相应 Reviews 行。中央可在该行点选结论并填写意见和具名人员。首个批复默认第 1 版，改批时提高版次，原决定保留在本机索引。需要批复新承诺时，中央用 `review-decide PKG-01 --review-id R-01 --action approved --comment "同意采用新范围" --plan workspace/inbox/revised.md --scope S-01` 记录获准计划。主审同步后用 `work-revise --central-review <原决定ID>` 接续确切的新版文件。

## 主审领取和执行

```sh
.venv/bin/python bin/demand.py claim-package PKG-01 --brief workspace/inbox/original.md
.venv/bin/python bin/context.py --package PKG-01
.venv/bin/python bin/demand.py expand-package PKG-01 --demand D-01 --demand D-02
.venv/bin/python bin/demand.py expand-package PKG-01 --new intermediate-flow \
  --title "中间阶段物料流" --target-type flow --scope-summary "原范围 S-01 的中间物料"
.venv/bin/python bin/demand.py heartbeat-package PKG-01
.venv/bin/python bin/demand.py review-request PKG-01 --review-id R-01 \
  --question "请核共享流写者" --basis-ref "https://example.invalid/evidence"
.venv/bin/python bin/demand.py sync --package PKG-01
```

同一看板和包号返回原本机任务。预派细卡可以批量接入。中央给包勾选组内拓展后，同一工作组只授权一个包自主接入。该包主审可接入同组未领取且未被调度的现有卡，或在同组登记原授权内的新 Flow / Process 子项。组内已有持有人的单卡沿原卡结单或释放。程序按原卡和承接回执独立读回，批量有余项时保留已确认成员。子项接入沿原范围和验收要求执行。共享 UUID 的写入仍按中央登记的唯一写者及天工原授权。

`heartbeat-package` 显示活动时间。分配和持有人变化仍从原委派和交接回执确认。

## 阶段交付、整包核收和接续

```sh
.venv/bin/python bin/demand.py deliver-package PKG-01 --stage \
  --result-ref "https://example.invalid/stage" --evidence workspace/inbox/stage.md \
  --pending-dependency "等待 S-02 的证据访问权"
.venv/bin/python bin/demand.py deliver-package PKG-01 \
  --result-ref "https://example.invalid/delivery" --evidence workspace/inbox/delivery.md
```

阶段交付附原任务账本中的未决范围，可另列待解依赖，其他分支继续。中央可核收这一批成果，包状态仍为 `partially_delivered`。整包交付须完成或按原授权处置全部范围。说明里列出准确的成果版本、访问入口、逐件回执、已知限制和复算条件。中央在另一台机器验用后，在相应核收行记录 `accepted` 或 `returned`，写明依据。

JSON 交付说明可用 `members` 关联逐件回执。成员写 `kind`（`draft`、`submitted` 或 `evidence`）、本机 `receipt` 的路径和 SHA-256，以及中央可读的 `receipt_ref`。数据项写准确的 `object`（类型/UUID/版本），已送审项再写 `review_id`。程序核本机原件字节。

看板超时后重跑原命令以核对准确回执。天工原动作效果未知时，沿原运行、请求或审核号查证。中央可将仍待核的共享 UUID 标为 `reconciling`。中央临时离线时，可以继续本地取证与复算。

同机换 Codex 会话时，原主审先暂停原任务、核清在途运行和送审，再用 `handoff-local-package PKG-01 --successor-thread <新会话ID> --evidence <原交接说明>` 指定接续者。新会话在同一目录运行 `claim-package` 认领原任务，并依据原授权运行 `work-resume`。跨机器或更换中央指派时，原主审用 `prepare-handoff PKG-01 --evidence <原停工和核清说明>` 交回。中央依据读回的交接回执登记下一版委派。平台操作按[权限与恢复](../data/authority.md)核对。
