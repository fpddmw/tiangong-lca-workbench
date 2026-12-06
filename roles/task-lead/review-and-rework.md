# 复核与返修

从[任务主审](../task-lead.md)打开原委派、精确候选和完整独审意见。先判断下游如何使用，再决定需要补哪项证据或修哪段正文。

## 常规意见交原作者

机械检查和第一轮独审意见直接交原作者。独审绑定冻结快照，意见分为 `Blocking` 与 `Advisory`；阻断项未清时聚焦复审，只有建议且用途成立时及时收口。不得为措辞建议重复重开全审。

候选与独审僵持、接口或边界变化、返修达到上限时，再由主审调阅原件并交[规划与仲裁](../arbiter-planner.md)。查看材料可用 `work-show --id TASK --scope SCOPE`、`work-show --id REQUEST` 或 `work-check --request REQUEST --for handoff --summary`，交回方式见[交接示例](../../workflows/dataset-review/reply-templates/交接示例.md)。

## 共享底座与科学采用

对精确候选核接口、数量、单位、版本与已含背景，再交消费者复算。跨链共用的电、水、气、汽运和通用药剂须由主审核选供与联产边界并签字确认。现有注册表用 `demand.py list-overlay --review-status provisional` 找待核项，`verify-flow --canonical-id <cid>` 记录 `lead_verified`。公共 Flow 的专道审核仍由 [flow_reviewer](../flow-reviewer.md)独立承担。

发现低级错绑或跨链卡滞时，有权负责人可用 `register-flow --force --override-reason`、`demand.py claim --allow-package-override --override-reason`、`work-revise --override-reason` 或 `work-decision-record --override` 介入并留痕。记录精确对象、实际授权、理由与差异；管理介入不能豁免入库红线、快照独审、单写者或读回要求。数据写入仍使用对应角色账号。

复杂或高耦合系统由主审对组合及采用亲自把关，针对会改变结论的部分查深，避免把整卡取证与制作接成自己的日常工作。确需亲手修阻断点时记录原因和接回作者的条件。

## 原作者接续与换手

同一候选或不可分小链的实质返修沿原作者会话接续；旧单内可独立验收的余项分别派工，并接回迟到结果。换写者前确认旧写者已退出或交清，查清未知写入，保留原权限和回执。复审预算用尽时决定追加、在红线允许范围内带限制采用或换路线，不以用尽预算代替合格结论。接续方法见[原 Session 恢复](../../docs/tools/production-host.md#同一-session-接续)。
