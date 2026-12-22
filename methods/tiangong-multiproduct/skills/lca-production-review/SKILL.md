---
name: lca-production-review
description: 生产会话对在制 LCA 数据、计算程序和报告开展科学自检，定位异常、隐性缺项、代理假设、跨产品差异、版本变化与泄露风险。适用于复算、修订及交付前核查，严禁替代外部独立评价。
---

# 根据异常与科学问题决定调查方式

命令含义与参数见[本地检查说明](../../docs/production-checks.md)，收束判据与断言强度原则见[默认生产契约](../../docs/production-defaults.md)。机器检查通过仅说明列出的检查完成，不构成外部正式评价（六大评价方面 × 国际/国家标准）结论。

| 线索 | 进一步核实 |
|---|---|
| 指标为零、极端、疑似丢列或错列 | 用 `bin/lca-check --methods` 与 `--require-methods` 核对 `(method_id, version, name, unit)`；看 `zero_axes_summary` 区分 `no_factor`（失辨别力，非真实为零）、`no_active_inventory` 与 `cancellation`。 |
| 贡献排序未报警，但工艺上应存在某资源/物料/废水 | 从研究对象反向核对完整流定义、排除条款与元素去向，不依赖已计算占比。 |
| 版本或情景变化与预期不符 | 运行 `bin/diff_models.py runs <基线> <情景>` 检查交换、连接、基本流矩阵与各轴过程贡献差；对 TIDAS 过程用 `diff_models.py processes` 区分 `source_only_changes`、`amount_and_source_changes` 与 `in_place_same_version_edits`。 |
| 同一过程标识在不同算例结果不一 | 查看 `bin/lca-check` 输出的 `identity_collisions`（同 `process_id@version` 不同交换签名），确认是否误覆写或未升版。 |
| 过程聚合或质量评分差距悬殊 | 核对合并列内隐藏的高贡献上游及其来源代表性，确认评级未错误继承或因默认同质打分失去分辨力。 |
| 同厂或同系列产品差异难以解释 | 运行 `bin/cross_product.py`（可带 `--scale` 与 `--shared-facts`）对照单位功能量/规格的实际投入、供应者差异及未登记的共享过程；结合独立产量核查边界。 |
| 任一轴高贡献项（如 `>= 5%`）为 `E4`/`E5` 或存在未映射截断 | 可选运行 `bin/lca-check --materiality --evidence-meta <meta.json>` 辅助追踪调查记录（`round2_checked` 仅作记录，不代表科学充分性）。 |
| 导出前路径、密钥或受限源泄露风险 | 运行 `bin/lca-check --hygiene <目标目录> --registry enterprise/evidence-registry.json`。 |

## 按需专题参考（正反案例与适用边界）

仅在遇到对应问题时读取，避免将其当作固定检查表：

| 专题 | 参考文件 |
|---|---|
| 原生资源、炉渣浮选与建材身份 | [resources-and-material-identity.md](references/resources-and-material-identity.md) |
| 资料独立性、参数推导与文献核对 | [evidence-and-derivation.md](references/evidence-and-derivation.md) |
| 过程聚合与质量评级传播 | [aggregation-and-dqi.md](references/aggregation-and-dqi.md) |
| 敏感性设计、比较条件与防反转 | [scenarios-and-comparability.md](references/scenarios-and-comparability.md) |
| 企业总账与多产品联合约束 | [enterprise-joint-constraints.md](references/enterprise-joint-constraints.md) |

## 自检隔离

- 生产自检 JSON 用 `bin/lca-check ... --self-eval-out <路径>` 原子写入 `self_eval/`（权限 `0700`）；排查笔记和敏感性草稿同样留在 `self_eval/`，勿混入 `models/`、`evidence/` 或数值声明表。
- 报告数字应可回到同一机器数据源（如 `--table`），对未覆盖项、异常与局限如实陈述。
