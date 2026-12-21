# `ai-agents-for-lca` 方法执行约定

本方法承载 `iamZhihanZhang/AI-Agents-for-LCA`（commit `c14e3a698ea17bea17985af5905583b7653e21f4`，*Nature Electronics* 2026，DOI `10.1038/s41928-026-01653-w`）的双代理对抗自博弈 LCI 构建协议，适配本工作区原生宿主与天工 `0.4.6` 离线求解。

## 许可边界

- 上游根 `LICENSE` 为 **BSD-3-Clause**，各 Python 源码含 SPDX **`LicenseRef-AI-Agents-for-LCA-Noncommercial`**（仅限非商业学术研究用途）。第三方组件说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 角色分工与隔离

- **`LCAAgent`（主会话）**：读取 `task.md` 与 `inputs/`，执行 `design_schema()` 生成目标产品 JSON LCI Schema 与独立 `instructions_for_stakeholder`；每轮对清单执行**严格只读** `critique()`，不得直接代改清单文件。
- **`StakeholderAgent`（每轮新建隔离原生子代理）**：仅传入 `product_name`、`instructions_for_stakeholder`、`schema.json`、当前 `inventory.json` 与上一轮 `critique.json`，禁止泄漏主会话内部思考草稿。利用默认 5 个获取技能与原生多模态读写，优先查核拆解/维修指南、监管申报、技术规格书、企业可持续报告与 EPD；每条取值须附来源与页码/章节，`null` 仅用于确证无法获得的字段。

## 强制留痕与编译求解

- 自博弈上限 `max_rounds = 5`，每轮产物固定保存在 `selfplay/<product>/`：
  - `schema.json`
  - `round_<k>_inventory.json`
  - `round_<k>_critique.json`
  - `selfplay_linked.json`
- 若有增量证据更新，按 `delta_lca` 语义记录变更前/后与来源，不静默覆盖旧轮次。
- 背景关联须按 `common-capabilities.md` 核验单位链（`flow → flowProperty → unitGroup`）及 `nonzeroCount > 0`。
- 本地编译与 25 轴 EF3.1 求解统一调用：

```sh
python3 scripts/inventory_to_tidas.py compile \
  --inventory selfplay/<product>/selfplay_linked.json \
  --out-dir cases/<product> \
  --calculate
```

- **诚实底线**：严禁伪造活动数据、排放因子、来源或将未收敛轮次标为 `critique_is_complete: true`；未收敛时仅可显式加 `--allow-incomplete` 编译并保留未完成标记。禁止写入个人家目录路径、密钥或凭据。

## 自治原则

- 本方法不提供额外的“保姆式”中间检查器或人工审批闸门；`LCAAgent` 与 `StakeholderAgent` 按 [SKILL.md](.agents/skills/agentic-lci-selfplay/SKILL.md) 自主迭代、校验并交付标准求解三件套（`prepared.json`、`result.json`、`lcia_25.json`）及审计表 `selfplay_inventory_audit.csv`。
