# TianGong LCA Workbench 上手与分工指南

本目录面向首次接入天工 LCA 数据生产的新同学、场景主审与协调负责人，提供**可直接开跑的操作手册、复制即用的 Agent 启动提示词**，以及面向试跑与扩编汇报的 **Implementation Plan 模板**。

> [!NOTE]
> **公开仓库与私有凭据分离说明**
>
> - 本目录及 [`.agents/skills/`](../../.agents/skills) 仅包含公开工作流、脚本入口与启动提示词。
> - 飞书表格令牌、天工账号凭据（`.env` / `TIANGONG_LCA_SESSION_FILE`）与内部试跑看板链接由指导人线下随「私有配置包」单独分发，严禁提交到仓库。

---

## 按角色选择入口

| 角色 | 适用场景 | 推荐阅读 | 配套 Skill |
| :--- | :--- | :--- | :--- |
| **零基础新同学 / 单卡贡献者** | 按天认领单张需求卡或 ecoinvent 缺失项，跑通「领卡 -> 取证建模 -> 校验 -> 闭环关单」 | [`student-quickstart.md`](student-quickstart.md) | [`workbench-card-runner`](../../.agents/skills/workbench-card-runner/SKILL.md) |
| **场景主审 / 包负责人（Task Lead）** | 围绕飞书需求切片组建多工序场景包，调度作者与只读科学审稿人收敛交付 | [`lead-playbook.md`](lead-playbook.md) | [`workbench-package-lead`](../../.agents/skills/workbench-package-lead/SKILL.md) |
| **团队协调人 / 试跑负责人（Coordinator）** | 划分需求池（核心缺口 / 长尾 / ecoinvent 对照）、汇总人效指标、填写人员与任务分派计划 | [`coordinator-guide.md`](coordinator-guide.md) | [`workbench-coordinator`](../../.agents/skills/workbench-coordinator/SKILL.md) |

---

## 常用文档与模板直达

- **6 条复制即用启动提示词**：[`prompts.md`](prompts.md)
- **人员与任务分派计划模板（Implementation Plan）**：[`templates/implementation-plan-template.md`](templates/implementation-plan-template.md)
- **单兵标准作业协议（SSOT）**：[`WORKER_PROTOCOL.md`](../../WORKER_PROTOCOL.md)
- **多岗位 Harness 协作入口**：[`workflows/business-flow/README.md`](../../workflows/business-flow/README.md)
- **环境安装指南**：[`installation/README.md`](../../installation/README.md)
