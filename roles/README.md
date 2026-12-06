# 统一角色索引

从原委派确定本次职责、输入和交付终点，再读对应岗位的必读文档。一个人可以承担多项职责；每次会话只使用当前角色对应的 TianGong 账号与权限。角色名和岗位说明本身不授予远端写权限。

## 生产与下游角色

下表全部角色先读[科学数据规则](../docs/data/rules.md)与[权限和恢复](../docs/data/authority.md)，再读岗位页列出的具体方法。数据生产在完整读回的 `state=0` 草稿处结束；Flow 审核、批量送审和人工后台清理独立接手。

| Role ID | 岗位入口与必读方法 | 交付与接手人 |
| --- | --- | --- |
| `onboarding` | [初始化向导](onboarding.md) · [安装说明](../installation/README.md) | 将环境体检、账号身份和缺项交使用者 |
| `author` | [数据作者](data.md) · [单卡协议](../WORKER_PROTOCOL.md) | 将冻结候选交独审，将完整读回的草稿及限制交后续审计 |
| `reviewer` | [科学独审](reviewer.md) · [独审方法](../workflows/dataset-review/科学独审.md) | 将绑定快照的裁决交原作者 |
| `auditor` | [事后审计员](auditor.md) | 将抽检结果和返修依据交调度方及送审角色 |
| `arbiter_planner` | [规划与仲裁](arbiter-planner.md) | 将共享决策或停放结论交作者和主审 |
| `flow_reviewer` | [Flow 专道审核](flow-reviewer.md) | 将复用 UUID 或审核回执交作者与消费者 |
| `batch_submitter` | [批量送审](batch-submitter.md) | 将受理单号与逐件状态交平台反馈角色 |
| `console_operator` | [人工后台操作](console-operator.md) | 将获批批次的逐件回执交原请求人 |
| `maintainer` | [共享设施维护](maintainer.md) · [演进蓝图](../docs/workspace/evolution-roadmap.md) | 将修复与验证依据交报障方回验 |

## 协调与支持角色

| Role ID | 岗位入口 | 职责边界 |
| --- | --- | --- |
| `global_main` | [总主](global-main.md) | 明确建设用途、范围与投入取舍 |
| `task_lead` | [任务主审](task-lead.md) | 规划场景、派工、采用与整包交付 |
| `platform_feedback` | [平台反馈](platform-feedback.md) | 读取平台意见并交原作者或主审接续 |

协调角色必读[权限和恢复](../docs/data/authority.md)及[协作说明](COORDINATION.md)；涉及科学采用还须读[科学数据规则](../docs/data/rules.md)。账号保持只读，实际数据写入分别交具名作者或下游角色。现有整包流程从[整包协调与核收](../docs/workspace/central-packages.md)与[双轨工作模式](../docs/workspace/work-modes.md)接续；单卡与本地包单元共用作者入口。配置键 `worker` 兼容指向 `author`。

专项支持按需读[科学制作](scientific-production.md)、[取证](data-support.md)、[计算](calculator.md)或[工程执行](engineering.md)。交接格式见[结构化交接](../docs/workspace/handoff-contracts.md)，普通文字示例见[交接示例](../workflows/dataset-review/reply-templates/交接示例.md)。修改岗位页先读[岗位说明写法](AGENTS.md)。
