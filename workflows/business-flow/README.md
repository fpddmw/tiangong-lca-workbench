# 完整任务的日常入口

主审从开放包列表自领整包，中断恢复时留在原包继续，并在本机完成派工、独审返修、采用与交付回写（入口见 [中央派包与核收](../../docs/workspace/central-packages.md)）。

**各岗职责一览**：总主统筹父目标、投入与跨包依赖；主审组织整包交付、用途采用与已授权提交；作者在原 Session/Goal 内自主取证、制作、自查与返修；独审以只读视角核验冻结候选与用途并将意见交作者；维护者负责修复共享能力。所有人在同一正式工作区读原件，系统统一保存身份、哈希、关联与执行事实，并在动作边界集中校验。

## 从原范围接续

[总主](../../roles/global-main.md#委派与持续交付) 根据原建设计划核查现库覆盖与下一笔投入（队列清空时亦由此接续）；[主审](../../roles/task-lead.md) 则从原委派、完整 brief、合同与当前计划接回交付成果。

- **统一视图与五态划分**：`work-show --id TASK`、`work-scope --task TASK`、`work-packages --task TASK` 与 `context.py --task TASK` 共用已登记范围的完整视图，区分五种状态：**未安排、已承担待交付、已验收、本方已提交、原委托方已处置**（未核对的关系保持 `unknown`，不预填完成；“已承担”不代表仍在运行，局部返回也不代表整包完成；历史未标 `stage/final` 的记录保留原貌并标为验收层级待核）。
- **Hook 上下文与快照读取**：启动、恢复或压缩后，Hook 会提供短职责卡、计数与 `current_plan` / `commitment.frozen_ref` 两处地址（请结合对象、版本、用途与限制共读原件）。常用只读查询：
  - `work-show --history`（分页取历史事件）、`--detail`（展开原记录）、`--wave`（查波末节点）；
  - `work-show / work-packages / work-scope / context --output /ABS/FILE.json` 可导出查询结果。
- **基线修订与可审计覆盖**：建包时冻结原目标。仅当原用途、验收终点、范围、决定性接口或授权投入实质改变时，由负责人基于当前实际读过的 `HASH` 运行：
  `work-revise --task TASK --base-sha256 HASH --note 新基线.md --reason '原决定的理由'`（或 `--reason-file 原决定.md`，可重复加 `--affected-scope` / `--affected-request`）。日常进展直接从原账本读取。若主审需在包内紧急调整 `required_scope`、接管跨会话修订或放行工人的直接修复，可附加 `--override-reason "..."` 或登记 `work-decision-record --override waive_review_before_draft|allow_direct_draft --task TASK --reason "..."`，系统会保留物理红线并对覆盖决定留档审计。

## 登记范围与一份合同

[主审](../../roles/task-lead.md) 明确目标对象、用途与终点后，用 `work-request` 与 `work-dispatch` 派发制作包；调研环节可并行调度主审已授权的原生子智能体协助定计划。

```sh
.venv/bin/python bin/harness.py work-create --brief 原目标.md --owner 主审THREAD_ID --contract 合同.json
.venv/bin/python bin/harness.py work-scope --task TASK --apply 范围与关联.json --dry-run
.venv/bin/python bin/harness.py work-scope --task TASK --apply 范围与关联.json
.venv/bin/python bin/harness.py work-request --task TASK --brief 完整子包.md --contract 子包合同.json --scope SCOPE_ID
.venv/bin/python bin/harness.py work-check --request REQUEST --for dispatch
.venv/bin/python bin/harness.py work-dispatch --request REQUEST --execute
```

- **合同结构与继承**：合同集中描述 `purpose`、`endpoint`、`scope_boundary.in_scope/out_of_scope`、`acceptance.text/refs`、`authority_refs` 与 `interfaces.text/refs`。子委派沿用绑定时的父合同，只写本子包的具体用途、终点与接口差异；父范围排除边界继续生效，完整 brief 承载基准、证据与背景，作者自主决定方法、工具与迭代，原文件引用经工具锁存哈希，执行时核当时账号、对象与动作权限。
- **宿主路由与推理深度选择**：可用 `work-dispatch --config 配置路径 --execute` 为单次请求指定宿主，并按任务复杂度通过 `--effort` / `--review-effort`（`low`/`medium`/`high`/`xhigh`/`max`）显式调节作者与独审的推理深度（DSH 与 Devin SWE-2.1 家族均已开放五档）。DSH 默认路线 `.control/profiles/dsh.json` 采用 `effort: "high"`，常规建模或返修优先按需下调至 `medium`/`high`，复杂难题按需选 `xhigh`/`max`；[Devin/SWE-2配置与接续](../../docs/tools/devin-host.md) 复用同一任务、合同、范围与返回。Devin 与 DSH 各持独立真实 Session，跨宿主接手需在原任务下发新明确委派（先核原在途、停止与未知尝试，不伪装恢复旧 Session），且不改变全局 DSH 绑定。
- **五档终点语义**：`evidence | candidate | saved_draft | submitted | published` 依次对应可验收证据、本地候选、合格草稿保存并完整读回、本方正式提交与实际发布。子包达到子终点后由主审接力完成父目标；研究/本地任务不强制入库，正式提交也不等于已通过终审。
- **四种边界表达与工程示例**：按 [四种边界及原字段](../../roles/COORDINATION.md#用途与四种边界) 明确消费者、用途增益、本版承诺、接口口径与待承接责任；共享供方沿原件建设一次，各消费者通过自身 `scope/source_refs` 与 `interfaces` 引用核准版本，跨 Task 不互相挂接请求，所有子包完成也不自动缩减父 `scope`。
  - *示例*：父包承诺干基粉体供给（拆为“煅烧模块证据”与“成品粉磨/供给”），子合同将 `purpose` 定为窑门煅烧（`endpoint: evidence`），并在 `interfaces` 写明原料含水、燃料口径与外部粉磨接口；主审采用前项后，后项仍算父包待承接余项，子合同改称“有限能耗”不会自动豁免父包已承诺的干燥燃烧排放。
- **增量 `work-scope` 与合同更新**：`work-scope --apply` 接收 `items:[{scope_id,kind,label,source_refs,target_endpoint?}]`（`kind` 仅 `requirement/deliverable`）、`links:[{request_id,scope_ids}]`、`verified_scope_ids:[]` 与 `source_ref`。提交为增量 upsert（缺席项不会被删），`verified` 须逐项核清覆盖后登记，缩减或取消范围须原委托方明确决定，历史非结构化项保留出处不猜成未派或完成。可用 `work-contract --task TASK` / `--request REQUEST` 查看，有权人用 `--set 合同.json --source 原依据` 修订（扩展范围须先改合同；历史旧单技术接续沿原 brief 即可；`work-enroll --role ROLE --authorization 原任命` 仅登记当前任命，不转移主审权或凭据）。

## 派工后的等待

主审依场景上下游依赖与明确工作粒度规划阶段顺序：每个子任务限定在清晰边界与可控节点规模内，把条件齐备的一批工作集中派出，同时保留必要时间完成关键回件抽查、跨链核账以及采用、返修、暂缓或草稿收束决策（把独立单元建模与常规返修交给作者，避免降维代劳，也避免不顾依赖把席位塞满）。

- **日常巡检与派工追踪**：用 `work-show --mine` 查看整包摘要与待办，`work-scope --task TASK` 查看全部范围，`work-show --id TASK --scope SCOPE_ID` / `--id REQUEST` 定位特定范围尝试、覆盖回件与原依赖；核对宿主实时占位与余席用 `work-capacity`（DSH 与 `--host devin`）；取得新派发传输回执用 `work-dispatch --request REQUEST --execute --detach`。
- **所选范围无 `actionable` 待办后再连续等待 30 分钟**：依赖或容量阻塞的事项会自动归入 `waiting`（无需对每项单独登记 `work-wait`；外部具名依赖或到期复核仍用 `work-wait`）。当所选责任范围已无任何 `actionable` 待办、仅剩在途运行或 `waiting` 依赖时，执行 `.venv/bin/python bin/harness.py work-show --id TASK --wait-seconds 1800 --after CURSOR`（多包可重复 `--id` 或直接用 `--mine`）。**注意 `--after` 只按同一身份与任务选择过滤 `new` 增量视角；只要所选范围仍有 `actionable` 待办，`work-show` 就会立即返回，不会阻塞等待。** 只有在所选范围无 `actionable` 且依赖尚未到期变化时，宿主才会在安静期间连续等待，避免短时 `sleep` 轮询或空档自创一线杂活；单一宿主冷却期间，其余独立链条仍可推进。普通超时后沿原依赖续等，有实质变化时再重评受影响工作。
- **外部唤醒桥（可选）**：主审原生会话可执行 `work-wakeup --task TASK --socket PATH`。唤醒桥仅使用当前账号可访问的 Unix 流套接字，校验 `workbench.lead-wakeup.v1` 消息的宿主、身份类型与会话 ID，持久化去重 `id` 后返回 `{"ack":"同一 id"}`；唤醒提示当前待办后仍从原待办入口处置（本机可由恢复服务投递或运行 `python3 bin/lead_wakeup.py --root WORKSPACE`）。
- **暂缓与波次书签**：需暂缓某项时执行 `work-wait --task TASK --item ITEM` 并附 `--for-request REQUEST`、`--for-file 原件` 或 `--until 带时区时刻`（外部已核实依赖加 `--external`），条件变化时只恢复受影响待办。波末用 `work-wave --task TASK --decision 原决定ID` 打书签；每两波提醒总主复核（异常提前），总主可在 `work-dispose` 引用 `--wave 书签ID`。

## 作者与独审

独审意见直接交作者返修，主审采用后交给使用者，涉及改变原授权的取舍交委托方决策（写法参考 [不同证据条件下的交接](../dataset-review/reply-templates/交接示例.md)）。

- **标准自主闭环、审阅类型与防焦虑收敛**：作者取证建模并自查，通过确定性机械检查后冻结待审文件（等待或开展独审期间严禁继续修改待审正文，直到拿到明确审阅结果）并调用 `request_review` 提交冻结候选、科学问题及可选 `effort`（`partial_revision` / `boundary_dispute` 优先用 `medium`，`delivery_ready` 可用 `high`；边界争议或局部返修按需选择 `review_kind`）。宿主保留真实独审身份并在只读沙箱作业；作者让出席位退出后，宿主在确认写入与执行安全的前提下沿原 Session 交回意见。独审严格区分 `Blocking` 与 `Advisory`：只要 `Blocking` 项归零即可直接收束交付，严禁为 `Advisory` 反复自开新一轮送审。
- **交接与储备投放**：同一单元交接通过 `work-request --continues REQUEST` 关联原范围、回件与轮次（先核原尝试、停止与数据效果；多材料旧单可拆单元继续，各自用途另行派发）。合同含 `reserve`（`scope_ids`、`core_scope_ids`、`max_requests`）的任务，在核心达终点或仅剩已核实外部阻塞时可按授权投放储备。
- **复审联动与 3 轮自主预算**：返修通过 `prior_review_id` 关联原审意见与两版冻结差异；撤换未开始旧审可用 `supersedes_review_id`。同对象同用途的明确前审会自动带入（有歧义时由作者和独审从原件自选）。两处审阅入口共用 3 轮自主预算（每次完整独立意见计一轮）；预算用尽后，由主审用 `work-decision-record --review 原请求或审号 --add 1 --reason '...'` 追加（多对象时按入口提示加 `--object`）。
- **非阻塞拉取与兼容入口**：`review_result` 默认立即返回，支持 `wait_seconds`（0–600 秒，可取消）；等待期间作者继续推进其余独立工作，部分意见可读但不把中断冒充完整结论。缺少动态工具的宿主或旧线程走同一公开入口：

```sh
.venv/bin/python bin/harness.py work-request --task TASK --review-of AUTHOR_REQUEST --brief 科学问题与冻结候选.md --contract 审阅合同.json
.venv/bin/python bin/harness.py work-dispatch --request REVIEW_REQUEST --execute
.venv/bin/python bin/run_worker.py --request REVIEW_REQUEST --read-result
.venv/bin/python bin/harness.py work-review-record --return-id REVIEW_RETURN --conclusion supported_with_limits --basis 原意见.md
```

- **意见索引与取代边界**：旧审归档、撤下或失败均如实记录。遇确认修好后再次复发的实质问题需要主审裁决，在 `work-review-record` 加 `--recurs-after EARLIER_RETURN`；当完整新复审明确覆盖并替代前一次意见时，有权限负责人可加 `--supersedes 原REVIEW_RETURN`（可重复），工具校验同作者链与对象一致后保留双份原件并用新意见替换已覆盖正文的阻塞结论——但无明确覆盖关系时不得按时间自动清掉 `material_issue`，索引也不代替主审的用途采用决定。

## 随时返回、采用与完成

DSH 与 Devin 作者在原生 final 写明交付结论、限制与工件路径，独审直接提交完整意见，宿主按原 Session/run 自动登记回件；手工报告或按原 run 补录工件使用 `work-return`：

```sh
.venv/bin/python bin/harness.py work-return --request REQUEST --result 原报告.md
.venv/bin/python bin/harness.py work-return --run RUN
.venv/bin/python bin/harness.py work-return --run RUN --candidate /ABS/候选.json --artifact /ABS/原生回执.json
.venv/bin/python bin/harness.py work-dispose --return-id RETURN --use adopt --decision 用途与限制.md --scope SCOPE_ID
.venv/bin/python bin/harness.py work-dispose --return-id RETURN --use adopt --decision 原用途采用.md --scope SCOPE_ID --apply-review 原REVIEW_RETURN --handling 原作者处理.md
.venv/bin/python bin/harness.py work-check --request REQUEST --for handoff --summary
.venv/bin/python bin/harness.py work-dispose --return-id RETURN --use adopt --acceptance final --scope SCOPE_ID --decision 最终采用.md
.venv/bin/python bin/harness.py work-complete --task TASK --note 完成依据.md
```

- **阶段采用与草稿终点收束**：局部结果、阶段报告、独审意见和失败都可随时接回。`work-dispose --use adopt` 默认为阶段采用；主审与作者的平台交付上限统一为已验证且完整读回的 `state=0` 云端草稿（`saved_draft`，单卡持久化统一优先走 `bin/persist_card.py`；`.control/runtime*.json` 默认开启 `disable_lead_review_submit: true`，已从主审层移除平台 `review submit`）。确认范围、闭合与草稿读回满足终点后，通过 `--acceptance final --scope` 最终采用并在工作账本登记草稿版本号，由上游（如常老师）统一复核并送审；涉及多个历史版本时，可重复 `--candidate` 锁定完整候选集、用 `--artifact` 单独绑定保存回执、用 `--checks` 引用匹配指纹的检查报告。参考 [草稿保存与交接](../dataset-review/送审准备与实际送审.md)。
- **带着独审意见采用**：返修或解释后，主审读取原意见、作者处理与当前正文，通过 `work-dispose --apply-review 原REVIEW_RETURN --handling 处理文件` 一并核验采用；工具校验责任链与冻结绑定，保留 `not_assessed` 原态；定位准确凭证可使用 `work-check --request REQUEST --for handoff --summary` 并按 `check_ref` 复核授权与读回。
- **运行工件与容错语义**：受管 CLI 调用会自动把输入、标准输出/错误与新产物留在 `runs/<run-id>/delivery/operation-*/`（`--artifact` 幂等冻结文件，空覆盖不会抹除历史关系；归档故障只影响索引，沿原 run 重读或补 `record.json` 即可，不重放成功或未知写入）。检查直接消费完整原生报告（显式标注覆盖范围与 `notChecked`），无需套 `lca-gate` 外壳。
- **完结判定与作者收尾准则**：`work-complete` 会先记录说明再核当前全范围（未达标时记录 `completion-pending` 与具体差额并保持开放，并发重试只转换一次；已暂停/取消/未知数据效果不会被普通完成解除；科学完备性由主审负总责）。作者收尾有三类正当依据：**达成合同终点、在获准取证边界内交付可用部分与缺口、剩余均受已核外部条件阻断且本地部分已毕**——后两类保留未完成范围交主审决定投入，不鼓励无边界穷尽来源，也不以超时或单 turn 结束冒充完成。当前计划就地维护有效目标、依赖与下一步投入即可，运行日志自动留在原账本。
- **宿主并发与排队规则**：本工作区 DSH 的 `tiangong-cluster` 由作者与独审共享 **8 席（单类上限 5 席）**；Devin 默认按作者 **6 席**、独审 **6 席**（合计 **12 席**）计数，且可在 `.control/runtime.local.json` 用 `"devin_max_concurrency"`（`1..12`）收紧本机上限——使用个人 Devin Pro 账号时建议设为 `2` 并配 `.control/profiles/devin-swe21-dsh.json`（Devin 写 + DSH `high` 审）防止 `-32010` 免费模型限流。满额时原地等待并保持 Session/租约，`review_result` 阻塞等待会让出 worker 席并在回复前重新取席，排队不计为推进（只读查容量用 `harness.py work-capacity --host dsh` 或 `--host devin`，细节见 [宿主容量说明](../../docs/tools/production-host.md#dsh共享容量) 与 [Devin宿主](../../docs/tools/devin-host.md)）。

## 原Session恢复与停止

```sh
.venv/bin/python bin/harness.py work-dispatch --request REQUEST --execute --continue --run-id ORIGINAL_RUN
```

- **可控恢复**：常规 `dispatch/status/read-result` 仅作只读观察；技术恢复使用 `--continue --run-id` 沿原 brief、有效决定、Goal 激活状态与预算续跑（原单元余项可加 `--instructions 原说明.md`，返修可加 `--basis 原审或决定ID`；新用途或新终点另开请求）。
- **异常退出与占席确认**：DSH 排队阶段退出并在 `--read-result` 返回 `abandoned_before_start` 时，原负责人可用返回的 `--execute --continue --run-id` 命令取回原意图（仍见 `launch_unresolved` 则查原回执，有效 stop 继续生效）。Devin 遇到桌面抢占时，`--read-result` 会保留原 `target_session` 并标 `failed/not_started`；解除占用后对原 run 显式 `--continue` 即可，详见 [Devin宿主](../../docs/tools/devin-host.md)。OS 归属清零、无写锁且原 Session 可读时可判定旧运行已退出，显式 `--continue` 仅恢复对话，**不重放任何历史工具或写入请求**（DSH 额度恢复或 `complete` 后新工作按 [正式Goal步骤](../../roles/data.md) 落实）。
- **停止边界与未知恢复**：显式停止（`work-pause/cancel/reopen/end` 各记其事实）后仅能由原恢复决定配合 `--instructions 原决定.md --resume-stopped` 解封。运输层未知与数据写入未知严格分开：**未知写入只沿原 attempt 查证效果，不重发成功或未知写入**；未受影响的读件、报告与并行工作继续（见 [原生运行](../../docs/tools/production-host.md)）。新产物自动归入 `runs/<run-id>/`、`reviews/<review-id>/` 与 `checks/<fingerprint>/`，旧文件不迁移。

## 维护发现的正常接续

科学输入与本卡口径问题由原作者就地修正；共享工具、Hook 或宿主缺陷沿原 board 提交维护者，写明原报错、版本、受影响动作与恢复点（作者包内调用 `report_finding` 或运行 `work-finding --task TASK --report 原发现.md`，续报带上原 finding ID；宿主保证原文入库不丢失）。

```sh
.venv/bin/python bin/harness.py work-maintenance --limit 20 --offset 0
.venv/bin/python bin/harness.py work-maintenance-note --request FINDING --note 修复记录.md --status fixed
```

- **修复与核验闭环**：维护者分页查看 board、finding 与运行原件，亲自复现修复共享能力，再用 `work-maintenance-note` 登记决定：`fixed` 代表本地已修，待原负责人真实回验后才记 `verified`（`deferred/open/duplicate` 各自留档，新观察不被旧结案覆盖）。跨会话通知遵循用户当次指示，不靠定时外循环或 Hook 自动推进业务。
- **工程返回后的动作边界**：主审依据具体依赖接回余项——旧审核查单、新送审、退回与 Flow 保存各自按当前输入、权限与真实回执判定；单步失败仅阻断受影响动作，干跑不能替代真实执行与完整读回，身份校验仅证明当次认证有效；board 状态更新本身不自动唤醒 `blocked` 任务。

## 历史记录

原任务、Session、Goal、attempt、成果、授权、停止及未知效果永久保留。旧版 Desktop 信箱、旧 handoff 与流程状态机已退出执行入口，历史记录通过 `harness.py history --table TABLE --id ID` 只读查阅，当前任务完整事件使用 `work-show --id TASK --detail`。格式升级或工具演进不撤销既有的科学事实与采用记录。
