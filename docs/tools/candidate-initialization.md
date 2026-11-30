# 本地候选与身份

> [!NOTE]
> **文档说明与适用范围**
>
> - **文档状态**：活跃主线（新建与修订身份合同）。
> - **适用范围**：作者新建或修订本地 TIDAS 候选数据集时的 UUID / 版本号选取与 `dataset <type> validate` 离线合同检查。
> - **关联规则**：净新增数据集规范初始版本（`01.01.000`）、双语与内容卫生门禁见 [质量守恒与内容门禁清单](../data/mass-balance-checklist.md)。

作者先确认是复用、修订现有对象，还是新科学对象，再按 `dataset <type> contract` 编写规范正文。已有对象保留准确 UUID／版本；新对象选择一次身份并在整个修订过程中复用。CLI `create` 是远端创建动作，不是本地初始化命令。

为每个全新对象用 `python3 -c 'import uuid; print(uuid.uuid4())'` 生成一次 UUID，并把它保存在原包候选中。例如新 Source 的写入请求 `id`、正文 `common:UUID`、永久 URI 和下游引用 `@refObjectId` 都取同一个值。准备请求和下游引用时沿用该候选的 UUID 与准确版本。

在原包保存候选，使用 `dataset <type> validate --input /ABS/CONTENT.json --json` 核当前合同。SDK 工厂可用于明确的本地编程任务；普通作者无需创建初始化收据或构建计划。早期 `dataset candidate init`、build-plan 和本地私有模块适配器已退出当前入口。

新建与修订的真实权限、前像及未知恢复见[保存与读回](../../workflows/dataset-review/保存与读回.md)。原候选及初始化历史记录保留，接续不重新分配身份。
