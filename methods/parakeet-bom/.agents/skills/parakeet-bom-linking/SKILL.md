---
name: parakeet-bom-linking
description: Authentic Amazon Parakeet three-prompt semantic BOM linking workflow adapted to Tiangong LCA — extract a neutral flat BOM, apply verbatim text_clean, reference_prods, and best_eif prompts with bom_linker.py candidate recall, verify unit conversions, and solve the requested indicators via bom_to_tidas.py.
---

# Parakeet Two-Stage Semantic BOM Linking

本 Skill 将 Amazon `carbon-assessment-with-ml`（Apache-2.0，固定 commit `45b912a90fd79db6cf35a70af17771d827c83592`）的 Parakeet 原版三段提示词流程适配至天工公开库与本地求解引擎。整个流程忠实保留 Parakeet 的**扁平 BOM 建模假设（flat BOM）**，不额外注入自定义前景工艺工程分解规则。

## Step 1：中立扁平 BOM 提取

1. 通过 `.agents/skills/` 中已挂载的 5 个公开获取工具读取 `task.md`、`inputs/` 及允许获取的公开资料（年报、产品规格书、技术手册、拆解报告、环境披露等）。
2. 将产品拆解或采购披露整理为中立的扁平物料清单 `bom.json`（原料、外购部件、包装、已知能耗、运输、废弃物与直接排放），逐条保留出处（页码/章节/URL）与未披露缺失项。
3. 严禁虚构缺失数量或用总足迹反推清单；无法获取或未披露的项如实标注为缺失或 `unlinked_items`。

## Step 2：Parakeet 原版三段提示词链接流水线

严格依次读取并应用 `prompts/parakeet_prompts.py` 中的逐字原版提示词（可用 `python3 prompts/parakeet_prompts.py show all` 一次查看，或按步骤单独读取）：

1. **`text_clean`（平实语言改写）**：
   ```sh
   python3 prompts/parakeet_prompts.py show text_clean
   ```
   按原版指令将稀疏采购名、型号缩写或厂内简称改写为保留关键限定词（不得丢失规格/材料细节）的平实英文描述，并据此构造 1–3 条互补的 `search_queries` 写入 `bom.json`。

2. **天工公开库批量召回（替代原版 gte-large 向量查表）**：
   ```sh
   python3 scripts/bom_linker.py search --bom bom.json --out candidates.json --limit 8 --top-details 3
   ```
   脚本调用只读 `tiangong-lca dataset process search --scope public --state 100`，按 `(uuid, version)` 去重后拉取前 `--top-details` 个候选的 `process get`、参考流单位链（`flow` → `flowproperty` → `unitgroup`）与 LCI 可用性。先核对 `ref_exchange_amount` 和单位，只有参考链明确且 `lci_status` 为 `ok` 的候选可直接用作累计背景。若召回为空或全部 `PROCESS_RESULT_UNAVAILABLE` / `nonzeroCount == 0`，放宽检索词重试一次；仍无有效候选则记入 `unlinked_items`。

3. **`reference_prods`（粗粒度参考产品筛选，recall-oriented）**：
   ```sh
   python3 prompts/parakeet_prompts.py show reference_prods
   ```
   对照 `candidates.json` 中的参考流名称（`ref_flow_name` / `name`），严格遵循原版定义与 JSON/列表输出规范，筛出最多 5 个精确匹配或组成匹配且体积/排放占比最高的参考产品，保留 `index`、`reference_product` 与逐条 `justification`。

4. **`best_eif`（精细过程排序与选定）**：
   ```sh
   python3 prompts/parakeet_prompts.py show best_eif
   ```
   在粗筛候选内结合工艺路线、技术描述、地域、参考年份、参考流类型（`Product flow` / `Waste flow` / `Elementary flow`）及 LCI 健康度（`unresolved_reference` 需核实参考流和单位，`incomplete` 需查明缺失，优先 `lci_status == "ok"` 且 `nonzero_count > 0`），遵循原版排序规则与显式理由要求选定最佳背景过程（若出现 `market for` 与 `production` 并存且语义等价，按原版规则优先 `market for`；非有机物料勿选 `organic`；无匹配时显式留空并写入 `unlinked_items`）。

5. **量纲换算与写入 `bom_linked.json`**：
   - 核对 `reference_unit` 与 `raw_unit`，严格满足闭式换算：`linked_amount = raw_amount * unit_conversion_factor`（如 `g → kg` 为 `0.001`、`t → kg` 为 `1000`、`kWh → MJ` 为 `3.6`）。
   - 涉及密度、单重、克重或热值换算时，在 `rationale` 与 `provenance` 中写出物理参数及出处。
   - 若直接排放为 `Elementary flow`，写入 `direct_emissions` 而非上游供方链接。

## Step 3：TIDAS 编译、实算与审计

```sh
python3 scripts/bom_to_tidas.py compile --linked bom_linked.json --out-dir <case_dir> --calculate
```

- **严格校验与去重**：脚本自动检查 UUID、版本格式、数值有限非负、`direction`、`flow_type` 与换算容差；同一 `(process_uuid, process_version, flow_uuid, flow_version, direction, flow_type)` 被多条 BOM 命中时自动聚合成单一连接，并在 `<case_dir>/bom_mapping_audit.csv` 中保留全部原始行与 `aggregation_group`。
- 按委托在 `bom_linked.json` 的 `methods` 列出所需 `id` 与 `version`。离线计算可传 `--local-datasets-dir <dir>`。单轴也沿用 `lcia_25.json` 文件名，按实际返回的标识和版本核对。`methods` 设为 `"EF3.1-25"`、省略或为空时自动解析全部已安装 EF3.1 方法，产出 `prepared.json`、`result.json`、`lcia_25.json`（均严格校验为 JSON 对象）。
- **复核交付**：检查 `<case_dir>/compile_summary.json`（确认 `triplet_ready == true` 与 `validation` 问题计数）及目标指标结果量级，在交付说明中透明披露背景 UUID/精确版本、UTC 检索时间、`justification`、换算依据、`unlinked_items` 与数据缺口。

## 反保姆底线与停顿边界

- **禁止打扰用户**：绝不要求用户代查 UUID、翻阅数据库、编写 JSON 或排查脚本报错；工具失败、空召回重试、单位换算与编译校验一律由 Agent 自主闭环解决。
- **集中确认门**：仅对高权重物料、同等合理的语义/地域歧义或跨品类代理，向用户发起**一次集中确认**（列出物料、备选工艺/地域与推荐理由）；范围外假设与未披露缺口如实报告。
- **只读与安全**：只读访问天工公开库；严禁在产物中写入本机家目录绝对路径、密钥或指向工作区外的符号链接。
