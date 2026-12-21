---
name: bom-semantic-linking
description: Two-stage semantic BOM and activity linking workflow for Tiangong LCA 0.4.6 — expand sparse BOM procurement terms, batch-recall candidates with metadata and LCI health via bom_linker.py, re-rank with unit conversion verification, and compile/calculate 25-axis EF3.1 LCIA via bom_to_tidas.py.
---

# Two-Stage Semantic BOM & Activity Linking

使用本 Skill 将产品 BOM（原料、部件、包装、能耗、运输与废弃物）系统性地链接至天工公开库，并编译为可离线复算的 TIDAS 模型与 25 轴 EF3.1 结果。

## Stage 1：语义扩写与候选召回

1. **规范化与扩写查询词**：采购单或拆解表常使用厂内缩写（如 `AL6061`、`ABS-FR`、`SMD 0402`）。为每条物料生成 1–3 条英文检索词 `search_queries`，依次覆盖：
   - **材料/化学名 + 形态**：如 `AL6061 housing` → `"aluminium alloy extrusion"`, `"aluminium wrought alloy sheet"`；
   - **核心工艺路线**：区别 `primary` / `secondary`、`injection moulding` / `machining` / `hot rolled`；
   - **地域与规格补充**：在 `target_geography` 注明 `CN`、`RER`、`GLO` 等，必要时构造带地域和不带地域的两条查询词以防过度收窄。
2. **执行批量召回**：
   ```sh
   python3 scripts/bom_linker.py search --bom bom.json --out candidates.json --limit 8 --top-details 3
   ```
   脚本会对每条物料调用 `tiangong-lca dataset process search --scope public --state 100`，按 `(uuid, version)` 去重后，对前 `--top-details` 个候选拉取 `process get`、解析参考流单位链（`flow get` → `flowproperty get` → `unitgroup get`），并调用 `process get-result --kind lci --output <tmp>` 检查 `nonzeroCount`。
3. **空召回/低健康补救**：若候选为空或均报错 `PROCESS_RESULT_UNAVAILABLE` / `nonzeroCount == 0`，放宽工艺词、去除牌号数字或改用上位材料类别重试一次；仍无有效候选则记入 `unlinked_items`，切勿强行绑定无关过程。

## Stage 2：语义重排核对表

对每个候选用以下 6 项硬条件逐一评分与淘汰：

1. **参考流类型（`flow_type`）**：上游原料/能源/部件必须为 `Product flow`；下游废弃物处置为 `Waste flow`；直接排放必须为 `Elementary flow`（写入 `direct_emissions` 而非上游供方）。
2. **交换方向（`direction`）**：产品/能源/运输投入为 `Input`；产品产出或送往处置的废弃流为 `Output`。
3. **LCI 健康度**：优先选择 `lci_status == "ok"` 且 `nonzero_count > 0` 的已发布过程；若被迫选用无已发布 LCI 的过程，须确认其底层清单完整且在交付说明中标记风险。
4. **工艺与材料匹配度**：区分原生/再生、注塑/挤出/铸造、合金牌号与电压等级；严禁以半成品替代纯材料却不记录差异，或在报告中掩盖代理假设。
5. **地域与参考年份**：优先级 `target_geography` > 邻近/区域代表（如 `RER`/`RAS`）> `GLO`/`RoW`；尽量避免跨度过大的历史年份（如超过 10 年）。
6. **单位一致性与换算**：核对 `reference_unit` 与 `raw_unit`。如 `raw_unit = g` 而 `reference_unit = kg`，则 `unit_conversion_factor = 0.001`。

## 量纲换算与确认门

所有映射条目均须满足闭式换算等式：

```text
linked_amount = raw_amount * unit_conversion_factor
```

- 常见换算：`g → kg` (`0.001`)、`t → kg` (`1000`)、`kWh → MJ` (`3.6`)、`Wh → kWh` (`0.001`)、`tkm` 须按 `质量(t) × 距离(km)` 计算并在 `rationale` 中记录来源。
- 涉及密度、单重或面积克重换算时，须在 `rationale` 与 `provenance` 中明确写出物理参数出处。
- 若存在**高权重不确定性**、**多个同等合理的工艺/地域候选**或**跨品类代理**，向用户发起**一次集中确认**，简明展示“物料名 — 候选 A/B（工艺/地域/年份）— 推荐与理由”；严禁要求用户查找 UUID 或编辑 JSON。

## 编译、求解与审计

```sh
python3 scripts/bom_to_tidas.py compile --linked bom_linked.json --out-dir <case_dir> --calculate
```

- 脚本自动验证 UUID、版本格式、数值有限非负、`direction`、`flow_type` 与换算等式容差；任何异常将直接非零退出。
- 多条 BOM 命中同一 `(process_uuid, process_version, flow_uuid, flow_version, direction)` 时自动合并为单条交换与连接，同时在 `<case_dir>/bom_mapping_audit.csv` 保留全部原始 BOM 行及 `aggregation_group`。
- 若 `methods` 设为 `"EF3.1-25"`、省略或为空，脚本从 `tiangong-lca setup model-calculation --check --json` 指向的 `lciamethods/cache_manifest.json` 读取全部 25 项已安装 EF3.1 方法。
- 运行结束后检查 `<case_dir>/compile_summary.json`（确认 `triplet_ready == true`、核对 `validation` 告警与 `lcia_25.json` 数值量级），并将 `unlinked_items` 与假设透明写入交付报告。
