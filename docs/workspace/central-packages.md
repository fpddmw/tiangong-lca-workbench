# 整包自领、本机执行与中央核收

> [!NOTE]
> 本页是整包协作的活跃主线，供中央维护者和主审配置看板、领取、交付及核收。领取入口为 `demand.py list-packages` 和 `demand.py claim-package`。
中央维护者在看板发布整包，主审从自己的原生会话自选并领取。本机主审领取后按[业务流程](../../workflows/business-flow/README.md)组织调研、派工、独审和采用。主审交回时形成 `partially_delivered`（阶段交付）或 `delivered`（整包交付）。中央在 Reviews 核收或退回准确的一次交付。每个数据对象的保存、送审和发布沿天工原回执查证。

## 首次接入

使用本机宿主协作时，在领包派出第一位作者前查看 `bin/setup_local.py --doctor` 的 `workers`。它读已选宿主、路由容量和本目录恢复服务的实际状态。新机器按[生产宿主安装与验证](../tools/production-host.md#dsh-运输自动恢复)采用容量策略和启用服务，再从原请求试用。独立单卡贡献者可以继续沿自己的工具入口工作。

1. 用 Python 3.12 在独立克隆中重建 `.venv`，运行 `.venv/bin/python bin/setup_local.py --init`。在 `.control/runtime.local.json` 设稳定的 `workbench_host_id`，或在权限为 `0600` 的 `.env` 设 `WORKBENCH_HOST_ID`。同一台机器续用同一个值。旧配置可回退到当前系统主机名。
2. 飞书 Base 一次配置 `central_board.board_id`、`board_url`、`layout: native`。Packages、Demands 和 Reviews 可以使用三张表，在 `tables` 指定各自 ID；共用一张表时省略 `tables`，每行只填所属类型的业务 ID。原需求卡和工作包分组继续作成员来源。多账号机器可通过 `FEISHU_LARK_CLI_PROFILE` 选择已有的登录身份。
3. 中央保护发布列与批复列。工作账号能读完整领取记录，能新增回执、回写工作列；领取回执的序号、标识和正文由看板权限保护，已经创建的回执保留原件。核对这些权限后设置 `central_authority: protected-fields`。只读接入用 `central-copy` 查看。中央的核收和具名变更沿用 `central_principals`，主审自领直接引用中央保护的包行。
4. Packages 的 `领取序号` 设飞书系统“自动编号”，单调递增，只含数字。各工作台按看板序号确认发布后最早的一次领取。发布与领取之间出现编号缺口时，已有匹配签收的包可继续办理。尚未签收时，等最早可见的领取回执达到 `central_board.claim_settle_seconds`（默认 15 秒）后重跑同一条命令，程序会复用原尝试。使用字段级权限时，将 `claim_json` 设为仅新增，给包行签收配置独立的可编辑文本列，例如 `claim_ack_column: claim_ack_json`。编辑者可新增记录、读取全部记录，删除权限由管理员保管。日常包列表视图可以隐藏领取回执行。
5. 文件模式用 `central_file` 指向共享的中央文件，机器间共用同一支持文件锁的目录。领取事实由程序写入与中央文件相邻的 `.claims` 文件。各工作端使用同一份工作看板共享成员、交付与换手回执。
## 看板中的三类记录

| 表 | 中央维护的业务字段 | 工作端写入的业务字段 |
| --- | --- | --- |
| [Packages](../../examples/packages.template.csv) | 标题、产业链、建设波次、优先级、分配状态、用途、范围项、验收标准或原委派链接、补充说明链接、工作包分组、允许组内接入。分配版次随委派由程序记录。 | 工作状态、最近活动、计划文档链接、交付链接、阶段交付链接、未决范围、未决依赖 |
| [Demands](../../examples/package-demands.template.csv) | 保留原有 27 列。中央调度使用中央调度包号、调度人、分配版次、共享对象 UUID、写者包号和写入状态。 | 承接包号、成员来源。新增细卡同时写入标题、对象类型、工作包分组和范围说明。 |
| [Reviews](../../examples/reviews.template.csv) | 批复结论、批复人、批复意见、批复版次 | 关联包号、请求事项、依据链接、计划版次、指派版次。阶段交付的核收行同时展示未决范围和未决依赖。 |

在飞书配置以下类型。名称以 CSV 表头为准。

- 人员列设为单人，`原委派链接`、`补充说明链接`、`计划文档链接`、`交付链接`、`阶段交付链接`、`依据链接`设为超链接。各版次用数字，`允许组内接入`用复选框。范围项每行写一个原范围 ID。
- `分配状态`选项为 `open`、`assigned`、`withdrawn`。撤下或变更当前分配字段后，工作端会重新核对已封存委派。`工作状态`选项为 `claimed`、`partially_delivered`、`delivered`、`handoff_ready`。`成员来源`选项为 `central_assigned`、`bundle_attachment`、`lead_expanded`。
- `工作包分组`在 Packages 和 Demands 使用同名选项。`写入状态`选项为 `assigned`、`reconciling`。`对象类型`至少有 `flow`、`process`，`状态`保留单卡既有 7 态选项（含 `draft_for_review`，与 `schemas/demand.schema.json` 一致）。
- `批复结论`选项为 `approved`、`declined`、`accepted`、`returned`。`产业链`、`建设波次`和`优先级`可设为单选用于视图；其余新增说明字段用文本。
- `*_json` 是由程序读写的文本列，可从日常视图隐藏。按中央与工作端划分实际编辑权限。字段和回执格式见[中央看板字段约定](../../schemas/central-package.schema.json)。

中央发布时，在 Packages 填包号、用途、范围和验收标准（或完整委派链接），将分配状态置为 `open`，主审栏留空。主审直接从看板领取，领取端自动取得原生身份和机器标识，随原包保存发布时的范围。明确具名的旧委派仍可凭 `--brief` 核原件哈希；跨机移交依据原持有人停工后的 `prepare-handoff` 回执登记下一版。主审发出协调请求或登记交付后，程序创建相应 Reviews 行。中央可在该行点选结论并填写意见和具名人员。首个批复默认第 1 版，改批时提高版次，原决定保留在本机索引。需要批复新承诺时，中央用 `review-decide PKG-01 --review-id R-01 --action approved --comment "同意采用新范围" --plan workspace/inbox/revised.md --scope S-01` 记录获准计划。主审同步后用 `work-revise --central-review <原决定ID>` 接续确切的新版文件。

## 主审领取和执行

```sh
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/demand.py claim-package PKG-01
.venv/bin/python bin/context.py --package PKG-01
.venv/bin/python bin/demand.py expand-package PKG-01
.venv/bin/python bin/demand.py expand-package PKG-01 --new intermediate-flow \
  --title "中间阶段物料流" --target-type flow --scope-summary "原范围 S-01 的中间物料"
.venv/bin/python bin/demand.py heartbeat-package PKG-01
.venv/bin/python bin/demand.py review-request PKG-01 --review-id R-01 \
  --question "请核共享流写者" --basis-ref "https://example.invalid/evidence"
.venv/bin/python bin/demand.py sync --package PKG-01
```

`claim-package` 在认领前会执行本机 `skills-lock.json` 与 24h 本地缓存的 CLI/Skills 一致性门禁（规则见[版本监测与 24h 缓存门禁](../tools/engineering-dependencies.md#三版本监测官方更新接入与回验)）；工具更新后可加 `--refresh-updates` 刷新缓存，应急需跳过可显式传入 `--allow-stale-tools`。

同一看板和包号返回原本机任务。开放包获准组内接入时，直接运行 `expand-package <包号>` 会接入同组空闲卡，已被人领取的卡保留原负责人；也可用 `--demand` 指定成员。预派细卡可以批量接入。中央给包勾选组内拓展后，同一工作组只授权一个包自主接入。该包主审可接入同组未领取且未被调度的现有卡，或在同组登记原授权内的新 Flow / Process 子项。组内已有持有人的单卡沿原卡结单或释放。程序按原卡和承接回执独立读回，批量有余项时保留已确认成员。子项接入沿原范围和验收要求执行。核写责时看将被改写的对象。以已有锁定 Flow 为参考产出的新 Process，其写入目标是新 Process；只读引用原 Flow 保留原写者。原任务允许制作时，符合 P4 的本人活动草稿（含必要的新草稿）由本包保存并同版读回。实际修改组内接入卡上的共享目标 UUID 时，核中央登记的写者和未决写入。任务的特定限制、所有权和发布等授权见[数据操作权限](../data/authority.md)。

飞书写前核验会读取需求表的字段目录、分页记录及原包回执。当前身份读不到共享写者或未决效果列时，诊断会列出缺失列；由看板维护者核对表结构和读取权限后，可对同一原件重新运行只读检查。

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

## 从消费场景发包

总主先查现库与已交成果，再以实际消费场景和明确的需求 ID 定范围。静态分组仍可用来浏览。用[总主委派书](templates/central-package-brief.md)冻结原件，部署时由读取双方用自己的账号验证文档与快照的访问权。下例的成员文件是 JSON 字符串数组，也可用包含 `demand_id` 列的 CSV。

```sh
python3 bin/demand.py publish-package PKG-01 --purpose "按厂门单位重建同一用途" \
  --brief-ref "https://example.invalid/brief" --brief workspace/inbox/brief.md \
  --acceptance "第三方用准确版本复算厂门清单" --demands-file workspace/inbox/members.json --dry-run
```

`publish-package`（`--abort-staged` 除外）同样默认执行 24h 缓存的 CLI/Skills 一致性门禁，支持 `--refresh-updates` 与 `--allow-stale-tools`。

预演检查成员、冲突和前置。真实写入用具名总主的原账号，加 `--apply` 后写入原发布尝试。待就绪的跨包依赖用 `--ack-pending-dep` 登记，并在委派书写出原因和责任。包内循环仍需科学验证。程序最后开放认领，逐卡核对真实持有人。效果未知时以相同输入接回同一个发布尝试。确需释放未开放的尝试时，原总主可执行 `publish-package PKG-01 --abort-staged`。程序只释放该尝试留下的协调字段，保存原发布记录。正式发布前，保护 Demands 的中央协调列，保留工作端已有的单卡入口。主审领取带哈希的新包时，把原委派快照放到工作区并用 `claim-package PKG-01 --brief <原件路径>` 校验。

## 飞书 Docs 与跨机范围决定

主审在飞书维护[活计划与阶段交付](templates/central-package-live-plan.md)。每次需要交接或核收时，导出并共享该版固定原件，从接收者账号核对可打开，再登记指针。

`--url` 指向主审持续更新的活文档。`--snapshot-ref` 指向本次登记版的固定只读快照，供接收方核对 `--local-mirror` 所计算的原件哈希。两个地址须不同。

```sh
python3 bin/demand.py update-plan-doc PKG-01 --url "https://example.invalid/live" \
  --snapshot-ref "https://example.invalid/snapshot-v1" --revision 1 \
  --local-mirror workspace/inbox/plan-v1.md --summary "阶段一的边界与交付"
python3 bin/demand.py sync --package PKG-01
python3 bin/context.py --package PKG-01
```

保护 Packages 的「补充说明链接」，只授予主审角色写「计划文档链接」及 `plan_doc_json`。既有大单元格保留为历史材料。总主可通过 `publish-guidance PKG-01 --guidance-id <稳定新编号> --ref <原说明链接> --note <说明>` 把补充同步到原主审入口。补充沿该版委派提供依据，改变原承诺要使用审批。

跨机范围审批时，原主审用 `review-request` 的 `--proposed-plan` 和 `--proposed-plan-ref` 提交同一份固定快照。总主下载并核查原件，在 `review-decide` 中传入 `--plan-ref`、`--plan-sha256` 和 `--verified-plan`，同批列出完整批准范围。移出的每项原承诺用 `--dispositions` 给出 JSON 数组，每条含 `scope_id`、`action` 与 `reason`。替代或转交还须引用合格替代成果或接收方已承接的原件链接 `replacement_ref`。新增或调整后的范围仍依实际终点验收。主审同步后用 `work-revise --central-review` 采用对应快照，结清才随新版一同生效。
