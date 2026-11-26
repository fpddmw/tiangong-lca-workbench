# 中央派包、本机执行与核收

中央先在 Packages 指定一个真实主审会话和机器，保留原委派文档、用途、边界和验收要求。本机主审领取后按[业务流程](../../workflows/business-flow/README.md)组织调研、派工、独审和采用。中央打开交付说明检查准确版本和使用限制，在 Reviews 核收或退回。整包状态 `delivered` 由任务主审交回时形成，`accepted` 由中央独立决定。每个对象的保存、送审、发布沿天工原回执查证。

## 首次接入

1. 用 Python 3.12 在独立克隆中重建 `.venv`，运行 `.venv/bin/python bin/setup_local.py --init`。通过本机受保护入口配置账号和工作宿主。原执行账本留在原机器。
2. 在本机 `.control/runtime.local.json` 的 `central_board` 设置稳定 `board_id`、`board_url`、具名 `central_principals` 和三张表的 `tables` ID。当前机器名由系统 `hostname` 获取。中央以主审原生的 `host`、`kind` 和 `id` 指派。
3. 对启用高级权限的飞书 Base，中央核对两端身份及表格字段访问，确认工作端无法改中央列后，在本机选择 `central_authority: protected-fields`。如首波由中央代录，使用只读工作端和 `central-copy`。工作端原回执留在本机 `workspace/central-packages/`，中央依据原回执代录对应工作列，工作端重跑原命令补本机登记。线上部署前应实际验证人员和权限。
4. 文件看板用 `central_file` 指向独立保管的中央文档，文档带 `board_id` 和 `packages`、`demands`、`reviews` 数组。中央提供各行的业务 ID、`record_id` 和 `central` 对象。本机的 Demands JSON 保存工作端回执。共享文件须由中央保管及控制写入，单机测试可分别模拟两个角色。

## 三张表

| 表 | 中央直接维护 | 已指派工作端维护 |
| --- | --- | --- |
| [Packages](../../examples/packages.template.csv) | `package_id`、`assignment_json`。填写 `board_id`、`package_id`、`assignment_revision`、`decided_by`、`assigned_at`、`state`、`lead`、`machine`、`purpose`、`brief_ref`、`brief_sha256` 及已声明的 `required_scope`。 | `claim_json`、`delivery_json`、`handoff_json` |
| [Demands](../../examples/package-demands.template.csv) | 原有 27 列及 `coordination_json`。填写 `package_id`、`assignment_revision`、`decided_by`。共享对象记录 `target_uuid` 及唯一 `writer_package_id`，挂起其新写入时用 `write_state: reconciling`。 | `member_json`。保留原需求 ID 和产业链字段。 |
| [Reviews](../../examples/reviews.template.csv) | `decision_json`。填写 `board_id`、`package_id`、`review_id`、`revision`、`assignment_revision`、`plan_revision`、`decided_by`、`original_text` 和 `action`。给协调请求批复时引用 `request_receipt_id`，核收或退回时引用 `delivery_receipt_id`。 | `review_id`、`request_json`，提出绑定原包、问题、依据和计划版次的请求。 |

JSON 字段使用文本列，可用[中央看板字段约定](../../schemas/central-package.schema.json)检查。中央为每个决定保留稳定审核号，按版次记录新决定。精确历史保留在本机任务的决定索引中。需要保有未同步到的历史版本时，中央保留原底稿或相应行审计。工作端同步保留迟到决定，当前版次及正确回执对应的有效决定才参与本机视图。冲突沿原 Reviews 行查证。

## 主审核对与交付

```sh
.venv/bin/python bin/demand.py claim-package PKG-01 --brief workspace/inbox/original.md
.venv/bin/python bin/context.py --package PKG-01
.venv/bin/python bin/demand.py expand-package PKG-01 --demand D-01 --demand D-02
.venv/bin/python bin/demand.py review-request PKG-01 --review-id R-01 \
  --question "请核共享流写者" --basis-ref "https://example.invalid/evidence"
.venv/bin/python bin/demand.py sync --package PKG-01
.venv/bin/python bin/demand.py deliver-package PKG-01 \
  --result-ref "https://example.invalid/delivery" --evidence workspace/inbox/delivery.md \
  --summary "原件及采用条件见交付说明"
```

同一看板和包号返回同一个本机任务。展开部分成功时保留已接入项，按返回余项补齐。交付说明记录各采用对象的准确版本、可访问证据、逐件平台回执、已知限制和复算入口。中央在另一台机器实际打开说明、复算或使用后，在 Reviews 记录 `accepted` 或 `returned`，写明依据。中央批复也可答复 `approved` 或 `declined`。中央同意变更承诺时，可记录 `approved_change.plan_sha256` 和 `approved_change.required_scope`。主审随后使用 `work-revise --central-review <原决定ID>` 接续获准的准确新版。平台新动作仍按[权限与恢复](../data/authority.md)核具名授权。

如交付说明为 JSON，可用 `members` 关联逐件回执。成员写 `kind`（`draft`、`submitted` 或 `evidence`）、本机 `receipt` 的路径与 SHA-256，以及中央可读的 `receipt_ref`。数据项写准确的 `object`（类型/UUID/版本），已送审项再写 `review_id`。程序核本机原回执字节，中央据该说明到原入口逐件验用。

看板超时后沿原命令、原回执重跑，确认结果以独立读回为准。原天工跑次效果未知时沿原运行、请求或审核号查证。中央临时不可用时，可继续原包的本地准备和已知独立分支，无法核实写者时暂缓该对象的新平台写入。

换手前，原现场按原决定暂停任务，核清原运行及写入后，用 `prepare-handoff PKG-01 --evidence <原停工和核清说明>` 交回原回执。中央引用 `previous_handoff_receipt` 并增加 `assignment_revision` 后再指定下一位。已有任务上的新主审读原历史，恢复沿原授权。遇到仍待核的精确对象，中央可把该 UUID 标为 `reconciling`，其他授权对象继续推进。
