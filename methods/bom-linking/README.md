# Two-Stage Semantic BOM & Activity Linking (`bom-linking`)

本方法是一个面向天工 `0.4.6` 与本地 25 轴 EF3.1 求解引擎的**独立工程适配实现**，参考了两阶段语义实体/BOM 链接范式（如 Castle et al. 2025 *Entity Linking using LLMs for Automated Product Carbon Footprint Estimation* 及工业界公开文献中提及的 `CaML`/`Parakeet` 检索—重排思路）。**说明**：本实现并非对任何闭源商业生产系统的复现，仅将其“稀疏物料语义扩写召回 → 多维语义重排与量纲校验 → 结构化图编译与求解”的核心流程适配为可复现的本地开源工具链。

## 目录结构

```text
methods/bom-linking/
├── method.json                                 # 方法元数据（lca-method/1）
├── AGENTS.md                                   # 四阶段执行指令与红线
├── README.md                                   # 本文档
├── .agents/skills/bom-semantic-linking/
│   └── SKILL.md                                # 两阶段链接操作 Skill
└── scripts/
    ├── bom_linker.py                           # Stage 1：批量召回、单位链解析与 LCI 健康检查
    └── bom_to_tidas.py                         # Stage 2：量纲校验、共享供方聚合、TIDAS 编译与 25 轴求解
```

依赖仅限 Python 3.9+ 标准库与宿主 `tiangong-lca` CLI（可通过 `TIANGONG_LCA_BIN` 覆盖可执行文件路径）。默认配给 `infra/acquisition-skills/` 的 5 个公开信息获取工具。

## 快速用法

### Stage 1：语义召回与候选卡片生成

```sh
python3 scripts/bom_linker.py search \
  --bom bom.json \
  --out candidates.json \
  --limit 8 \
  --top-details 3
```

`bom.json` 输入结构：

```json
{
  "product_name": "Widget A",
  "functional_unit": "1 unit",
  "items": [
    {
      "item_id": "BOM-001",
      "raw_name": "AL6061 housing",
      "raw_amount": 500,
      "raw_unit": "g",
      "expanded_description": "aluminium wrought alloy sheet extrusion/CNC housing",
      "search_queries": ["aluminium alloy extrusion", "aluminium sheet"],
      "target_geography": "CN",
      "provenance": "datasheet p.3"
    }
  ]
}
```

输出 `candidates.json` 包含每条 BOM 的检索词、UTC 访问时间、去重后候选列表（含 `process_uuid`/`version`、名称、地域、年份、参考流 `flow_uuid`/`flow_version`/`flow_type`、单位链解析所得 `reference_unit` 及 `lci_status`/`nonzero_count`）与 CLI 告警/错误记录。

### Stage 2：TIDAS 编译与 25 轴 EF3.1 实算

```sh
python3 scripts/bom_to_tidas.py compile \
  --linked bom_linked.json \
  --out-dir run_widget_a \
  --calculate
```

离线自测或使用本地数据集时可追加 `--local-datasets-dir <dir>`（自动置 `allowRemoteLookup: false`）。

`bom_linked.json` 输入结构：

```json
{
  "product": { "name": "Widget A", "version": "01.00.000", "amount": 1.0, "unit": "unit", "geography": "CN" },
  "methods": "EF3.1-25",
  "direct_emissions": [
    { "flow_uuid": "adcb79f3-89cf-45fb-b0b2-65558cb2af26", "flow_version": "03.01.004", "amount": 0.2, "direction": "Output", "comment": "direct CO2" }
  ],
  "links": [
    {
      "item_id": "BOM-001", "raw_name": "Part A", "raw_amount": 500, "raw_unit": "g",
      "unit_conversion_factor": 0.001, "linked_amount": 0.5, "linked_unit": "kg",
      "process_uuid": "<uuid>", "process_version": "01.00.000",
      "flow_uuid": "<flow-uuid>", "flow_version": "01.00.000",
      "flow_type": "Product flow", "direction": "Input",
      "confidence": "high", "rationale": "matched alloy and region", "provenance": "datasheet p.3"
    }
  ],
  "unlinked_items": []
}
```

产出目录 `<out-dir>/` 包含：`datasets/{model,assembly_process,product_flow,flow_property,unit_group}.json`、`request.json`、`bom_mapping_audit.csv`、`compile_summary.json`，启用 `--calculate` 后额外产出 `prepared_input.json`、`prepared.json`、`result.json` 与 `lcia_25.json`。

## 关键保障与当前验证状态

- **严格闭式量纲校验**：强制核验 `abs(raw_amount * unit_conversion_factor - linked_amount) <= max(1e-9, 1e-6 * max(|expected|, |linked_amount|))`，不一致时直接非零退出。
- **共享上游供方聚合**：多条 BOM 指向同一 `(process_uuid, process_version, flow_uuid, flow_version, direction)` 时，装配过程与模型图仅生成单一连接并求和数量；同一过程的不同流则拆分为独立交换与连接，同时在 `bom_mapping_audit.csv` 保留全部原始行。
- **验证状态**：已通过隔离工作区装配检查、量纲错配拒绝测试、模拟 CLI 输出解析测试及 25 轴 EF3.1 离线双行聚合求解验证（合计 `2.0 kg × 3.0 kg CO₂/kg = 6.0 kg CO₂ eq`）；正式企业任务表现仍须在线上只读检索环境中端到端评估。
