# 数据约定

## 现行数据原则

研制和评审数据时读[已批准的 v3 正文](principles.md)（现行策略与范围由 [`.control/policy.json`](../../.control/policy.json) 绑定）。

在工作区执行 `python3 bin/context.py --role data --principles`，可取得当前绑定的正文路径、哈希和授权来源；执行 `--policy-key data_admission`、`--policy-key data_lifecycle` 与 `--policy-key waste_treatment_methodology` 可分别加载当前入库硬边界、单活跃版本主线与废弃物分类处置方法学规则。

## 按工作找方法

- [科学数据规则](rules.md)适用于从原委派研制、修订和审阅候选（含[入库硬边界](rules.md#database-admission)）。
- [废弃物分类与末端处置方法学约束](waste-treatment-methodology.md)规定危废硬隔离、五大物理化学处置族、中国平均 MSW 与限定边界“一般混合工业废物”二级兜底流及六大行业判定原则。
- [远端动作的权限与恢复](authority.md)说明按对象和账号核哪些授权。
- [数据生命周期与 Model 派生](dataset-lifecycle.md)：状态、单 UUID 最新活跃版本主线、固定草稿版本、成组生成/保存。
- [分类选取](classification.md)：分类体系、主活动与写前复核；工具能力仍按实际运行时验证。
- [名称编写](naming.md)：保留已授权本地试行与正式 methodology 的区别；不将试行冒充已发布标准。
- [双语 LCA 与地理术语表](bilingual-glossary.md)：机器可读的 ISO-3166/ecoinvent/电网地理代码、锁定 ILCD/TIDAS 管理性 `shortDescription`、标准流属性与路线/混合中译词典，以及 `content_hygiene.py` CLI 用法。
- [数据质量分级](data-quality-grading-design.md)：三阶段（authoring / review / calculation）、五轴（生命周期 / 主张阶梯 / 质量剖面 / 计算状态 / 用途判定）与 AI+人类双评审展示；**设计提案 0.2，未部署**，不改变现有门禁。
- [质量分级合同](quality-grading/README.md)：`gate-claims` / `review-record` / `calculation-evidence` v1 三份机器合同与一条 state 20 样例；**提案配套，未部署**。
- [完整候选准备](../../workflows/dataset-review/candidate-preparation.md)：字段/引用/单位与方法学命名。
- [Process年度量与说明字段](process-platform-fields.md)：构造年度字段、迁移双语用途限制或回验 Platform 保存时读取；计划只引用原包证据。
- [完整 Process 工作流](../../workflows/dataset-review/README.md)：研制、返修、依赖、保存与送审边界。
