# TianGong LCA Workbench

面向研究员与 Agent 的 TIDAS 数据生产和多机协作工作台，支持单卡生产与整包协作。共享规则和工具随 Git 交付，任务现场、原始文献与凭据留在本机。

**未先从 `roles/README.md` 定位角色并读完必读文档前，不执行任何修改或远端写入。**

| 工作 | 入口 |
| --- | --- |
| 选择职责与交接对象 | [统一角色索引](roles/README.md) |
| 初始化本机 | [onboarding](roles/onboarding.md) |
| 制作与返修数据 | [author](roles/data.md) |
| 独立复核与事后审计 | [reviewer](roles/reviewer.md) · [auditor](roles/auditor.md) |
| 规划与分歧裁决 | [arbiter_planner](roles/arbiter-planner.md) |
| Flow 审核与批量送审 | [flow_reviewer](roles/flow-reviewer.md) · [batch_submitter](roles/batch-submitter.md) |
| 人工后台清理 | [console_operator](roles/console-operator.md) |
| 协调整包 | [总主](roles/global-main.md) · [任务主审](roles/task-lead.md) |
| 维护公共设施 | [maintainer](roles/maintainer.md) |

数据工作依据[科学数据规则](docs/data/rules.md)与[权限和恢复](docs/data/authority.md)。术语见 [GLOSSARY.md](GLOSSARY.md)；工程修改先读[演进蓝图](docs/workspace/evolution-roadmap.md)，由[维护者](roles/maintainer.md)复现与回验。
