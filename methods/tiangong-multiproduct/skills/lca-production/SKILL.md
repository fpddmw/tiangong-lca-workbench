---
name: lca-production
description: 研制或修订一家企业的多产品生命周期清单、过程、模型和计算结果。围绕科学问题自主组织天工原生工具与项目代码，适用于调查、补建、计算和解释，不开展独立评议。
---

# 围绕科学问题组织生产

开工前读[默认生产契约](../../docs/production-defaults.md)（`task.md` 显式委托高于默认取值）与 [AGENTS.md](../../AGENTS.md)（3 类硬停机点与三仓红线）。模式一（新企业首版）默认自主连续推进；模式二（`vN → vN+1`）只读摄取外部 `remediation_backlog.json` 并按实质影响组织修订。不规定固定任务树或审批步骤。

## 五条研究原则

1. **围绕科学问题组织工作**：明确本次研究要支持什么结论。检索、写脚本、调试或技术修订结束后，回到最初的科学问题核对它到底得到了怎样的回答，避免把「修通报错/填完字段」当成问题已解决。
2. **同时理解真实生产对象和模型结果**：结合工业生产知识、物质关系与计算贡献，双向查缺——既追查高贡献/异常项，也从实物与工艺对象追问「本来应该出现的东西是否进入了清单」（含 `no_factor` 失辨别力轴与完整流定义）。
3. **让结论强度与证据相称**：区分观测、推算、代理、假设和独立验证。允许透明估算推进探索；当主张「已验证、可比较、带来减排或代表真实工厂」时，承担相应举证责任，并明确剩余未知量对用途的限制。
4. **利用企业内部关联获得更多认识**：合理复用已有成果，并利用不同产品、工厂资料、独立产量与共同约束交叉核验（`enterprise/shared-facts.json` + `needs_recheck`、`bin/cross_product.py`）；发现新共享结构时反向修订共享模型与首件。
5. **进行有目的、可解释的迭代**：优先调查可能改变重要判断的未知量。修订时尽量保留仍然成立的成果，用 `bin/diff_models.py` 看清实际发生了哪些交换、来源、基本流与结果变化。

## 按问题调用能力

- **取证与权利**：按需组合 `lca-sci-search`、`web-resource-acquire`、论文/专利检索、`document-granular-decompose`；登记到 `enterprise/evidence-registry.json`（`E1–E5` 溯源元数据、来源域、7 项权利），分开记录 `access_restricted` 与 `not_disclosed`。
- **背景与构建**：用 `flow/process/lifecyclemodel-hybrid-search` 精读候选与完整流定义（核实技术、地域、版本、排除条款与 `process get-result --kind lci`）；用 `process/lifecyclemodel-automated-builder`、TIDAS SDK 与 CLI 构建模型并跑原生求解。
- **跨产品与差异观察**：多产品横排与共享事实对齐用 `bin/cross_product.py`；版本与情景实际变更核对用 `bin/diff_models.py`；算例、背景对比、指标规范名与零值/身份碰撞诊断用 `bin/lca-check`（见[生产检查说明](../../docs/production-checks.md)）。
- **复核与按需参考**：遇到疑难科学判断时读[生产复核](../lca-production-review/SKILL.md)及其 `references/` 专题案例（资源与物料身份、资料与推导、聚合与质量归属、敏感性与比较条件、企业联合约束）。自检产物统一隔离至 `self_eval/`，不代替外部正式评价。
- **交付**：正式冻结、核验、索引登记与最小稳定交付包导出使用[交付 Skill](../lca-production-release/SKILL.md)。
