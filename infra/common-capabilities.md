# 公共操作能力说明

本文件说明本工作区共享的中立技术入口与输出约定，只涉及**如何查库、校验、本地求解、获取公开资料与整理可复算产物**。选流、代理替代、联产分配、截断边界与迭代补救策略完全由执行者按 `task.md` 自主判断。

> **范围优先**：严格遵守 `task.md` 与 `inputs/` 中的目标、功能单位、边界、指标和限制；不得编造缺失的活动数据、排放因子或计算结果。

## 1. 天工只读查库与结构校验

先核对本机 CLI 版本与帮助；禁止未经委托授权向远端写入、保存或发布数据：

```sh
tiangong-lca --version
tiangong-lca dataset <flow|process|model|source|contact|flowproperty|unitgroup|lciamethod> --help --json
```

常用只读与本地校验命令（`--scope` 仅用于 `search`/`list`，不可传给 `get`；所有 `search`/`get`/`get-result` 均仅限只读，严禁未经明确授权执行任何远端写入、保存或创建远端共享流）：

```sh
# 1. 检索已发布公共背景库（--scope public --state 100）
tiangong-lca dataset process search --query "<关键词>" --scope public --state 100 --limit 10 --output search.json --json
# 2. 检索当前获授权账号下可见的加强前景/单元过程（--scope current-user，不加 --state 100，仅限只读检索与读取）
tiangong-lca dataset process search --query "<关键词>" --scope current-user --limit 10 --output search-user.json --json
tiangong-lca dataset process get --id <uuid> --version <ver> --output proc.json --json
tiangong-lca dataset process get-result --id <uuid> --version <ver> --kind lci --output proc-lci.json --json
tiangong-lca dataset flow get --id <flow_uuid> --version <ver> --output flow.json --json
tiangong-lca dataset flowproperty get --id <fp_uuid> --version <ver> --output fp.json --json
tiangong-lca dataset unitgroup get --id <ug_uuid> --version <ver> --output ug.json --json
tiangong-lca dataset process contract --include schema,methodology,ruleset --output contract.json --json
tiangong-lca dataset process validate --input process.json --json
tiangong-lca dataset model validate --input model.json --json
```

- **单位解析链**：`flow get` → `flowProperties`（`referenceToFlowPropertyDataSet`）→ `flowproperty get` → `unitgroup get`（`units.unit[]`），不可仅凭字段名猜测。
- **范围、版本与接入前检查**：记下每条引用记录的检索范围（`public` vs `current-user`）、状态码（`stateCode`）、访问时间、UUID 与精确版本，不跨版本静默替换。直接引用已发布背景累计清单前，先跑 `process get-result --kind lci` 确认 `nonzeroCount > 0` 且无 `PROCESS_RESULT_UNAVAILABLE`；若 `current-user` 草稿/送审态或部分公开过程暂无已发布 LCI，仅表示不能直接当作聚合背景列接入，**不代表该过程缺少原始单元交换依据**，仍可用 `process get` 核读原始单元交换开展本地编译或物理重建。`validate` 校验完整 TIDAS 发布编目 schema，`prepare` 校验本地求解最小字段。
- **完整性记录**：检查 `completeness` 与 `error`（有限条数、认证抖动或报错不等于库内无记录）；按实际授权边界使用账号数据，严禁越权写远端。

## 2. 本地模型准备、求解与结果读取

本地离线求解固定走三步原生入口，**不要使用含云端写操作的 `tiangong-lca study` 命令族**：

```sh
tiangong-lca setup model-calculation --check --json
tiangong-lca dataset model prepare --input request.json --output model-input.json --json
tiangong-lca dataset model calculate --file model-input.json --output-dir run --json
tiangong-lca calculation result --dir run --kind lcia --output run/lcia_25.json --json
# 也可按需读取 --kind lci | activities | contributions，或用 calculation get / compare
```

**可选的本地批算。** `tiangong-lca 0.4.7` 提供以下命令。先确认 calculate 帮助包含 `--batch` 且上方检查返回 `data.capabilities.batch=true`。任一条件不满足时用单算。合并导出可单独用，四类结果文件与影响指标数量无关。

```sh
# 已有两个独立准备好的输入文件，输出目录均须全新。清单路径相对于清单文件。
printf '%s\n' '{"schemaVersion":"lca.model-batch-input.v1","items":[{"id":"a","file":"a.json","outputDir":"run-a"},{"id":"b","file":"b.json","outputDir":"run-b"}]}' > batch.json
tiangong-lca dataset model calculate --batch batch.json --jobs 1 --threads 1 --json
tiangong-lca calculation result --dir run-a --kind all --output-dir export-a --json
```

按返回状态核对实际完成项。失败时检查各项诊断，重跑使用新目录。需要原有扁平交付时使用各自的结果文件名映射（例如 `export-a/lcia.json` 对应 `lcia_25.json`）。`jobs` 限定单批并行数，`threads` 限定本地数值线程，均不决定研究会话数量。不同会话可以独立使用单算或批算。

- **读取全部 25 项已安装 EF3.1 LCIA 方法**：从 `setup model-calculation --check --json` 取 `data.staticCache`，读取 `<data.staticCache>/lciamethods/cache_manifest.json` 即可精确获得 `[{"id": m["method_id"], "version": m["method_version"]} for m in manifest["methods"]]`。
- **指标核对防丢列/错列**：读取 LCIA 或制作同行对照表时，按 `artifact_filename` 将 `cache_manifest.json` 与同目录 `list.json` 对照，始终同时绑定并核对 `(method_id, version, name, unit)`；明确检查请求指标无缺失，并区分零值原因是 `no_factor`（无可用表征因子）、`no_active_inventory`（无活动基本流）还是正负抵消。
- **常见引擎诊断**：`study_exchange_limit`（超默认 4096 交换上限，在 `request.json` 调高 `limits.maxExchanges`）、`study_consumed_reference_unsupported`（下游参考交换方向不兼容）、`PROCESS_RESULT_UNAVAILABLE`（远端无已发布 LCI）、`nonzeroCount == 0`（空 LCI）。
- **最小双过程互联 TIDAS JSON 骨架**（已用 `tiangong-lca 0.4.6` 离线验证，`h = [1.0]`；Model 与 Process UUID 须互不相同）：

`model.json`（上游 `"2"` 通过 `connections.outputExchange` 供料给下游参考过程 `"1"`）：

```json
{
  "lifeCycleModelDataSet": {
    "lifeCycleModelInformation": {
      "dataSetInformation": { "common:UUID": "<model-uuid>", "name": { "baseName": { "@xml:lang": "en", "#text": "syn" } } },
      "quantitativeReference": { "referenceToReferenceProcess": 1 },
      "technology": { "processes": { "processInstance": [
        { "@dataSetInternalID": "1", "@multiplicationFactor": "1", "referenceToProcess": { "@refObjectId": "<p1-uuid>", "@version": "01.00.000" } },
        { "@dataSetInternalID": "2", "@multiplicationFactor": "1", "referenceToProcess": { "@refObjectId": "<p2-uuid>", "@version": "01.00.000" },
          "connections": { "outputExchange": [{ "@flowUUID": "<mid-flow-uuid>", "@version": "01.00.000",
            "downstreamProcess": [{ "@id": "1", "@flowUUID": "<mid-flow-uuid>", "@version": "01.00.000" }] }] } }
      ] } }
    },
    "administrativeInformation": { "publicationAndOwnership": { "common:dataSetVersion": "01.00.000" } }
  }
}
```

`process.json`（下游 `p1` 产出 `<out-flow-uuid>` 并消耗 `<mid-flow-uuid>`；上游 `p2` 同构，参考流输出 `<mid-flow-uuid>` 并输出 1 kg 基本流 `adcb79f3-89cf-45fb-b0b2-65558cb2af26` @ `03.01.004`）：

```json
{
  "processDataSet": {
    "processInformation": {
      "dataSetInformation": { "common:UUID": "<p1-uuid>", "name": { "baseName": { "@xml:lang": "en", "#text": "syn" } } },
      "quantitativeReference": { "referenceToReferenceFlow": "1" }
    },
    "administrativeInformation": { "publicationAndOwnership": { "common:dataSetVersion": "01.00.000" } },
    "exchanges": { "exchange": [
      { "@dataSetInternalID": "1", "meanAmount": "1", "resultingAmount": "1", "exchangeDirection": "Output", "quantitativeReference": true, "referenceToFlowDataSet": { "@refObjectId": "<out-flow-uuid>", "@version": "01.00.000" } },
      { "@dataSetInternalID": "2", "meanAmount": "1", "resultingAmount": "1", "exchangeDirection": "Input", "referenceToFlowDataSet": { "@refObjectId": "<mid-flow-uuid>", "@version": "01.00.000" } }
    ] }
  }
}
```

`request.json`（离线准备 `allowRemoteLookup: false`；`datasets` 须含过程、流、`flowProperty` 与 `unitGroup`）：

```json
{
  "model": { "file": "model.json" },
  "datasets": [
    { "file": "p1.json" }, { "file": "p2.json" },
    { "file": "mid-flow.json" }, { "file": "out-flow.json" }, { "file": "elementary-flow.json" },
    { "file": "flow-property.json" }, { "file": "unit-group.json" }
  ],
  "methods": [{ "id": "6209b35f-9447-40b5-b68c-a1099e3674a0", "version": "01.00.000" }],
  "amount": 1, "cutoffs": [], "allowRemoteLookup": false
}
```

配套 `flow`（`flowDataSet`，`typeOfDataSet` 为 `Product flow` 或 `Elementary flow`，`flowProperties.flowProperty[0]` 引 `flow-property`）、`flowProperty`（`flowPropertyDataSet`，引 `unit-group`）与 `unitGroup`（`unitGroupDataSet`，`units.unit[0]` 为 `kg`）经 `prepare` → `calculate` → `calculation result --kind lcia` 即产出 `run/{prepared.json,result.json,lcia_25.json}`。

## 3. 信息获取与解析工具

可使用本机 Python、Node、常规文档读取与自主编写的脚本。若工作区 `.agents/skills/` 已配备纯操作型获取工具，可直接调用：

- `web-resource-acquire`：公开网页、报告、EPD 与附件采集；
- `academic-paper-download`：按 DOI/标题合法获取 OA 学术论文 PDF；
- `figshare-data-download` / `google-patents-fetch`：Figshare 与 Google Patents 获取；
- `document-granular-decompose`：MinerU 文档全文解析（需宿主配置 `UNSTRUCTURED_*` 且原件允许外传）。

若宿主开放 `tiangong-ai` 检索通道，先看 `tiangong-ai --help`。**遵守资料权利**（未获 `external_upload_allowed` 不得外传受限原件），如实区分 `access_restricted`（访问受限）与 `not_disclosed`（公开未披露）。

## 4. 中性交付约定

- 本地求解产物保留标准三件套之一：平铺 `<case>/{prepared.json,result.json,lcia_25.json}`，或子目录 `<case>/output/{prepared.json,result.json}` + `<case>/calc_lcia.json`。
- 明列实际产品、功能单位、参考期、系统边界、指标集、背景 UUID/版本、关键假设与未解缺口；缺数如实报告，不得由足迹总数反造矩阵。
- 严禁在产物中写入本机家目录绝对路径（`/Users/...`、`/home/...`）、密钥、令牌、凭据文件或指向工作区外的符号链接。
