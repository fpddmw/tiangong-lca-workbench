# 岗位入口（Roles）

本工作台遵循**宿主无关**原则：无论运行在 Antigravity、Codex、Devin、DSH、Claude Code 还是终端命令行，只要承担相应责任即具备全部相应权限与命令访问权，无终端身份锁定。

| 岗位 | 职责边界 | 入口文档 |
| --- | --- | --- |
| **总主（Global Main）** | 统筹 Demand 看板、整包发布/统筹与多包并行协调 | [global-main.md](global-main.md) |
| **主审（Task Lead）** | 承接整包或场景批次、拆分子单元、并发派工 Author/Reviewer、核准共享流并验收 | [task-lead.md](task-lead.md) |
| **数据作者（Data Author）** | 在 `workspace/runs/<id>/` 取证建模、跑通离线闭环、送独审并持久化 `state=0` | [data.md](data.md) |
| **独立独审（Reviewer）** | 严格只读复核冻结候选的科学真实性与红线遵守，输出 `PASS` / `needs_revision` | [reviewer.md](reviewer.md) |
| **维护者（Maintainer）** | 维护 `bin/` 门禁引擎、`tests/` 与文档链接一致性，守住 5 条硬红线 | [maintainer.md](maintainer.md) |
| **协作延伸** | [工程实现边界](engineering.md) · [科研生产原则](scientific-production.md) · [平台反馈记录](platform-feedback.md) | — |
