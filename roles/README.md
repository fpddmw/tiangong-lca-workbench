# 角色入口与职责分工

> **双轨协作提示**：
> - **整包自领模式（`scenario_package`，推荐主方式）**：承担完整工作包的多机协同与本机多 Agent 编排，请直接从下表找到对应岗位入口，并配合 [整包自领与核收](../docs/workspace/central-packages.md) 与 [双轨工作模式总览](../docs/workspace/work-modes.md) 开展工作。
> - **单卡单兵模式（`atomic_card`，轻量补充）**：仅认领独立单元卡片、走确定性单卡流水线的个人贡献者或自动循环，可直接从根目录 [`WORKER_PROTOCOL.md`](../WORKER_PROTOCOL.md)、[多机泳道手册](../workflows/demand-batch-loop/README.md) 与 `bin/demand.py` 起步，无需阅读全部多岗位协作流程。

## 数据交付与平台反馈

主审从[整包自领入口](../docs/workspace/central-packages.md)打开原包。主审对本机整包负责，中央维护者从原卡独立核收。

| 原委派交给你的工作 | 从哪里开始 | 结果交给谁 |
| --- | --- | --- |
| 决定数据库这版该覆盖什么 | [总主](global-main.md)读建设目标、现库覆盖和外部需求 | 向主审明确预期用途和验收终点，向用户说明投入取舍 |
| 把整个工作包交付给使用者 | [任务主审](task-lead.md)读原范围、当前计划和已有返回 | 安排余项，对采用版本和用途负责，按授权送审，向总主或委托方交付 |
| 制作或修订数据 | [作者](data.md)读原委派、[现行原则](../docs/data/README.md#现行数据原则)及候选原件 | 找独审、处理意见，把可使用的成果和限制交主审 |
| 判断一个候选能支持哪些结论 | [科学独审](reviewer.md)打开冻结稿、来源和作者的问题 | 把有依据的科学意见直接交作者 |
| 汇总平台送审后的新意见 | [用户指定的轮询维护者](platform-feedback.md)沿审核号读取平台原文 | 按对象及送审版本汇总给原包主审 |

## 共享基础设施维护

| 原委派交给你的工作 | 从哪里开始 | 结果交给谁 |
| --- | --- | --- |
| 修多个包共用的工具或工作区入口 | [共享设施维护者](maintainer.md)从[架构与职责](../docs/workspace/architecture.md)与 `.control/README.md` 找到公共入口 | 沿原维护单或工单交回修复与验证依据，由遇到故障的一方回验 |

专门任务按需取[科学制作](scientific-production.md)、[取证](data-support.md)、[计算](calculator.md)或[工程执行](engineering.md)的方法。交接可直接用普通文字。需要参考时看[三个交接例子](../workflows/dataset-review/reply-templates/交接示例.md)。修改职责时把接手人和实际入口写在对应岗位页，跨岗位的共同约定在[协作说明](COORDINATION.md)维护。

修改职责时读[岗位说明的写法](AGENTS.md)。运行配置中的 coordinator 也从本页选择总主或任务主审。
