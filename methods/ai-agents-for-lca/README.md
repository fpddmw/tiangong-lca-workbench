# `ai-agents-for-lca`（对抗自博弈 LCI 方法）

本目录将 *Nature Electronics* 2026 论文 *Sustainability assessment using multimodal artificial intelligence agents* 配套开源项目 `iamZhihanZhang/AI-Agents-for-LCA` 适配为本仓可独立运行的 `lca-method/1` 方法。

## 来源与许可

- 上游仓库：`https://github.com/iamZhihanZhang/AI-Agents-for-LCA`
- 固定 commit：`c14e3a698ea17bea17985af5905583b7653e21f4`
- DOI：`10.1038/s41928-026-01653-w`
- 许可：**BSD-3-Clause**（根目录 `LICENSE`）叠加各文件 SPDX **`LicenseRef-AI-Agents-for-LCA-Noncommercial`**（**仅限非商业学术研究用途**）。
- 完整元数据与改编边界见 [UPSTREAM.json](UPSTREAM.json) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 目录结构

- `method.json`：`lca-method/1` 方法清单（启用默认 5 个信息获取技能，不挂载操作台辅助二进制）。
- `AGENTS.md`：原生宿主执行约定与诚实底线。
- `.agents/skills/agentic-lci-selfplay/SKILL.md`：双代理对抗自博弈与天工 CLI 链接求解技能。
- `upstream_ref/`：从固定 commit 原样引入的参考提示词与 Pydantic Schema（`agents/{lca_agent,stakeholder_agent,self_play}.py` 与 `schemas/{__init__,delta_lca,electronics,living_sustainability}.py`），不含图片、notebook、权重、`.env.example` 或闭源 API 适配器。
- `scripts/inventory_to_tidas.py`：纯标准库（Python 3.9+）中性编译器与本地求解封装。

## 相对上游的改编边界

| 上游组件 | 本仓替代方式 |
| --- | --- |
| OpenAI / Gemini API 适配器 | 原生宿主会话：`LCAAgent`（主会话）与 `StakeholderAgent`（每轮隔离原生子代理） |
| Roboflow / SAM / Tesseract 视觉链路 | 原生多模态 PDF/图像阅读 + 默认 `infra/acquisition-skills/` 5 个获取技能 |
| Electricity Maps API | 公开电网/报告检索 + 天工 CLI 公开区域电力过程 |
| 静态电子产品 GWP 字典（`electronics_gwp.py`） | 天工 CLI 公开库只读查库 + `scripts/inventory_to_tidas.py` 离线求解 |

## 轨迹产物

每个目标产品独立保存在 `selfplay/<product>/`：

- `schema.json`：`LCAAgent.design_schema()` 产出的 JSON LCI Schema 与 `instructions_for_stakeholder`
- `round_<k>_inventory.json`：`StakeholderAgent.fill()` 第 `k` 轮填充结果（含来源与页码）
- `round_<k>_critique.json`：`LCAAgent.critique()` 第 `k` 轮只读评审结论（`is_complete`、`feedback`）
- `selfplay_linked.json`：完成背景 UUID、版本、单位换算核验后的链接清单

## CLI 用法（`scripts/inventory_to_tidas.py`）

```sh
python3 scripts/inventory_to_tidas.py compile \
  --inventory selfplay/<product>/selfplay_linked.json \
  --out-dir cases/<product> \
  [--local-datasets-dir <dir>] \
  [--calculate] \
  [--allow-incomplete]
```

主要校验与输出：

- 强制校验 `self_play.rounds`（正整数，拒绝 `bool`）、`self_play.critique_is_complete`（布尔）；未收敛时未传 `--allow-incomplete` 直接拒绝编译，传入后在 `compile_summary.json`、`model.json`、`fg_process.json` 保留诚实未完成标记。
- 严格校验 UUID、`NN.NN.NNN` 版本、有限数值、单位换算等式 `raw_amount * unit_conversion_factor ≈ linked_amount`、流类型与方向约束（`Product flow → Input`、`Waste flow → Output`、`Elementary flow` 禁带 `process_uuid`/`process_version`）。
- 对相同 `(process_uuid, process_version, flow_uuid, flow_version, direction, flow_type)` 自动聚合为单条交换/连接，支持同供应商多流连接，并在 `selfplay_inventory_audit.csv` 完整保留未聚合逐行记录。
- 在输入 JSON 中用 `methods` 列出委托要求的 `{id, version}`。单碳委托只列气候变化项。历史文件名 `lcia_25.json` 同样用于单项结果，以返回的标识和版本确认口径。 超出五轮的追加尝试单列，不能把追加后的收敛归入前五轮。
- 每次编译均清理残留 `datasets/local/`；传入 `--calculate` 时按指定方法求解，省略方法时解析全部 25 项 EF3.1 方法，执行 `prepare → calculate → calculation result --kind lcia`，输出平铺 `{prepared.json, result.json, lcia_25.json}` 并中和 `outputDirectory`，同时在 `compile_summary.json` 记录尽最大努力的 `validate` 问题计数。
