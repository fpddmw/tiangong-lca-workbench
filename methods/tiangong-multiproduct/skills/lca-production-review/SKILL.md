---
name: lca-production-review
description: 生产会话对在制 LCA 数据、计算程序和报告开展科学自检，定位异常、隐性缺项、代理假设、跨产品差异、版本变化与泄露风险。适用于复算、修订及交付前核查，不替代外部独立评价。
---

# 根据异常与科学问题决定调查方式

命令与参数见[本地检查说明](../../docs/production-checks.md)，收束判据与断言强度原则见[默认生产契约](../../docs/production-defaults.md)。机器检查通过说明所列核验已完成，不构成外部正式评价（六大评价方面 × 国际/国家标准）结论。

| 线索 | 进一步核实 |
|---|---|
| 指标为零、极端、疑似丢列或错列 | 用 `bin/lca-check --methods` 与 `--require-methods` 核对 `(method_id, version, name, unit)` 与 `name_mismatches`；看 `zero_axes_summary` 区分 `no_factor`（失辨别力，非真实为零）、`no_active_inventory` 与 `cancellation`。 |
| 贡献排序未报警，但工艺上应存在某资源、物料或排放 | 从研究对象反向核对完整流定义、排除条款与元素去向，不依赖已计算占比。 |
| 过程级复核被跨指标沿用，或高贡献项缺少复核记录 | 运行 `bin/lca-check --materiality --evidence-meta <meta.json>`，查看 `driving_flows`、`top3_coverage`/`residual_share`、`coverage_scope`、`note` 透传与 `unannotated_contributors`；多流分散时加 `--top-flows 0` 展开全流。分组摘要只用于定位，不自动继承证据充分性。 |
| 版本或情景变化与预期不符 | 运行 `bin/diff_models.py runs <基线> <情景>` 检查交换、连接、基本流与各轴过程贡献差；对 TIDAS 过程用 `diff_models.py processes` 区分 `source_only_changes`、`source_and_uncertainty_only_changes`、`amount_and_source_changes` 与 `in_place_same_version_edits`。 |
| 同一过程标识在不同算例结果不一 | 查看 `bin/lca-check` 输出的 `identity_collisions`（同 `process_id@version` 对应不同交换签名），核实是否覆写或未升版。 |
| 过程聚合或质量评分差距悬殊 | 核对合并列内隐藏的高贡献上游及其来源代表性，确认评级未错误继承或因默认同质打分失去分辨力。 |
| 同厂或同系列产品差异难以解释 | 运行 `bin/cross_product.py`（可带 `--scale` 与 `--shared-facts`）分别观察共享过程、直接交换与供应网络累计交换、供应者差异及未登记共享过程；结合独立产量核查边界。 |
| 导出前路径、密钥或受限源泄露风险 | 运行 `bin/lca-check --hygiene <目标目录> --registry enterprise/evidence-registry.json`。 |

## 按需专题参考（正反案例与适用边界）

仅在遇到对应问题时按需查阅，不作为固定检查表：

| 专题 | 参考文件 |
|---|---|
| 原生资源、炉渣浮选与建材/加工身份 | [resources-and-material-identity.md](references/resources-and-material-identity.md) |
| 资料独立性、参数推导与决策边界反算 | [evidence-and-derivation.md](references/evidence-and-derivation.md) |
| 过程聚合与证据/评级归属 | [aggregation-and-dqi.md](references/aggregation-and-dqi.md) |
| 敏感性设计、比较条件与结论保持 | [scenarios-and-comparability.md](references/scenarios-and-comparability.md) |
| 企业总账与多产品联合约束 | [enterprise-joint-constraints.md](references/enterprise-joint-constraints.md) |

## 自检隔离

- 生产自检 JSON 用 `bin/lca-check ... --self-eval-out <路径>` 原子写入 `self_eval/`（权限 `0700`）；排查笔记和敏感性草稿同样留在 `self_eval/`，不混入 `models/`、`evidence/` 或数值声明表。
- 报告数字应可回到同一机器数据源（如 `--table`），对未覆盖项、异常与局限如实陈述。
