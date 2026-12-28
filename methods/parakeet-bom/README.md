# Amazon Parakeet Two-Stage Semantic BOM Linking (`parakeet-bom`)

本方法基于开源仓库 [`amazon-science/carbon-assessment-with-ml`](https://github.com/amazon-science/carbon-assessment-with-ml)（Apache-2.0，固定 commit `45b912a90fd79db6cf35a70af17771d827c83592`）中的 **Parakeet** 原版三段提示词模板构建，并将原版依赖替换为天工 CLI 公开库只读检索与本地矩阵求解后端。

## 溯源与适配边界

- **原版逐字文件**：`LICENSE.txt`、`NOTICE.txt`（未修改）；`prompts/parakeet_prompts.py` 从 `parakeet/src/prompts.py` 逐字提取 `text_clean_prompt`、`reference_prods_prompt`、`best_eif_prompt` 三个模板，仅依赖 Python 3.9+ 标准库（零 AWS Bedrock / LangChain 依赖）。
- **元信息记录**：详见 [UPSTREAM.json](UPSTREAM.json)。
- **适配边界**：以 `scripts/bom_linker.py`（天工公开库检索 + 单位链解析 + LCI `nonzeroCount` 健康检查）和 `scripts/bom_to_tidas.py`（量纲校验 + 共享供方聚合 + 按委托指标求解）替代原版 ecoinvent Excel 静态表、Bedrock/LangChain 编排与 `gte-large` 向量查表；通过 `infra/acquisition-skills/` 获取公开资料构建扁平 BOM，**完整保留 Parakeet 的扁平 BOM 建模假设**。

## 目录结构

```text
methods/parakeet-bom/
├── method.json                                 # 方法元数据（lca-method/1）
├── UPSTREAM.json                               # 上游 commit、许可与适配边界记录
├── LICENSE.txt                                 # 原版 Apache-2.0 许可证
├── NOTICE.txt                                  # 原版版权声明
├── AGENTS.md                                   # 三步执行指令与红线
├── README.md                                   # 本文档
├── prompts/
│   └── parakeet_prompts.py                     # 逐字原版三段提示词 + stdlib CLI
├── .agents/skills/parakeet-bom-linking/
│   └── SKILL.md                                # Parakeet 链接操作 Skill
└── scripts/
    ├── bom_linker.py                           # 天工公开库召回、单位链解析与 LCI 健康检查
    └── bom_to_tidas.py                         # 量纲校验、共享供方聚合、TIDAS 编译与本地求解
```

依赖仅限 Python 3.9+ 标准库与宿主 `tiangong-lca` CLI（可通过 `TIANGONG_LCA_BIN` 覆盖）。

## 快速用法

### 1. 读取原版提示词

```sh
python3 prompts/parakeet_prompts.py show text_clean
python3 prompts/parakeet_prompts.py show reference_prods
python3 prompts/parakeet_prompts.py show best_eif
python3 prompts/parakeet_prompts.py show all
```

### 2. 天工公开库候选召回

```sh
python3 scripts/bom_linker.py search \
  --bom bom.json \
  --out candidates.json \
  --limit 8 \
  --top-details 3
```

`bom.json` 包含 `product_name`、`functional_unit` 与扁平物料数组 `items`（每项含 `item_id`、`raw_name`、`raw_amount`、`raw_unit`、`expanded_description`、`search_queries`、`target_geography`、`provenance`）。输出 `candidates.json` 含 UTC 访问时间、去重候选卡片、单位链所得 `reference_unit` 与 `lci_status`/`nonzero_count`。

### 3. TIDAS 编译与求解

在输入 JSON 中用 `methods` 列出委托要求的 `{id, version}`。单碳委托只列气候变化项。历史文件名 `lcia_25.json` 同样用于单项结果，以返回的标识和版本确认口径。

```sh
python3 scripts/bom_to_tidas.py compile \
  --linked bom_linked.json \
  --out-dir run_widget_a \
  --calculate
```

离线自测或本地数据集模式可追加 `--local-datasets-dir <dir>`（自动置 `allowRemoteLookup: false`；未指定时也会自动清理输出目录下残留的 `datasets/local/`）。

产出目录 `<out-dir>/` 包含：`datasets/{model,assembly_process,product_flow,flow_property,unit_group}.json`、`request.json`、`bom_mapping_audit.csv`、`compile_summary.json`，启用 `--calculate` 后额外生成 `prepared_input.json`、`prepared.json`、`result.json` 与 `lcia_25.json`。

## 关键保障

- **严格闭式量纲校验**：强制检查 `abs(raw_amount * unit_conversion_factor - linked_amount) <= max(1e-9, 1e-6 * max(|expected|, |linked_amount|))`，不一致直接非零退出。
- **共享上游供方聚合**：多条 BOM 指向同一 `(process_uuid, process_version, flow_uuid, flow_version, direction, flow_type)` 时自动合并为单条连接并求和数量，同时在 `bom_mapping_audit.csv` 保留全部原始行与 `aggregation_group`。
- **三件套对象校验与清理**：`--calculate` 后严格校验 `prepared.json`、`result.json`、`lcia_25.json` 均为合法 JSON 对象（`dict`）；不传 `--local-datasets-dir` 时清理过期 `datasets/local/` 避免污染。
- **反保姆与可追溯**：完整保留 `justification`、`rationale`、`provenance`、UTC 检索时间、UUID/精确版本与 `unlinked_items`；不得将未链接物料或占位值静默混入模型。
