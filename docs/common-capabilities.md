# 公共操作能力说明

本文件说明本工作区共享的中立技术入口与输出约定，只涉及**如何查库、校验、本地求解、获取公开资料与整理可复算产物**。选流、代理替代、联产分配、截断边界与迭代补救策略完全由执行者按 `task.md` 自主判断。

> **范围优先**：严格遵守 `task.md` 与 `inputs/` 中的目标、功能单位、边界、指标和限制；不得编造缺失的活动数据、排放因子或计算结果。

## 1. 天工只读查库与结构校验

先核对本机 CLI 版本与帮助；禁止未经委托授权向远端写入、保存或发布数据：

```sh
tiangong-lca --version
tiangong-lca dataset <flow|process|model|source|contact|flowproperty|unitgroup|lciamethod> --help --json
```

常用只读与本地校验命令（`--scope public` 仅用于 `search`，不可传给 `get`）：

```sh
# 检索公开候选并按精确 UUID 与版本读回
tiangong-lca dataset process search --query "<关键词>" --scope public --state 100 --limit 10 --output search.json --json
tiangong-lca dataset process get --id <uuid> --version <ver> --output proc.json --json
tiangong-lca dataset process get-result --id <uuid> --version <ver> --kind lci --output proc-lci.json --json
tiangong-lca dataset flow get --id <flow_uuid> --version <ver> --output flow.json --json
tiangong-lca dataset flowproperty get --id <fp_uuid> --version <ver> --output fp.json --json
tiangong-lca dataset unitgroup get --id <ug_uuid> --version <ver> --output ug.json --json

# 读取本地 TIDAS 契约并校验数据集 JSON（无需登录）
tiangong-lca dataset process contract --include schema,methodology,ruleset --output contract.json --json
tiangong-lca dataset process validate --input process.json --json
```

注意：查单位时须追到 `flow → flowproperty → unitgroup`；检查返回体中的 `completeness` 与 `error`，有限条数或报错均不等于库内无记录；记下所引公开数据集的访问时间、UUID 与精确版本。

## 2. 本地模型准备、求解与结果读取

本地离线求解固定走三步原生入口，**不要使用含云端写操作的 `tiangong-lca study` 命令族**：

```sh
tiangong-lca setup model-calculation --check --json
tiangong-lca dataset model prepare --input request.json --output model-input.json --json
tiangong-lca dataset model calculate --file model-input.json --output-dir run --json
tiangong-lca calculation result --dir run --kind lcia --output run/lcia_25.json --json
# 也可按需读取 --kind lci | activities | contributions，或用 calculation get / compare
```

- **常见引擎诊断**：`study_exchange_limit`（超默认 4096 交换上限，可在 `request.json` 调高 `limits.maxExchanges`）、`study_consumed_reference_unsupported`（下游参考交换方向不兼容）、`PROCESS_RESULT_UNAVAILABLE`（远端无已发布 LCI）、`nonzeroCount == 0`（空 LCI，接入前须核验）。
- **无关行业极小算例骨架**（离线准备 `allowRemoteLookup: false`，Model 与 Process UUID 须不同）：

```json
{
  "model": { "file": "model.json" },
  "datasets": [
    { "file": "process.json" }, { "file": "product-flow.json" },
    { "file": "elementary-flow.json" }, { "file": "flow-property.json" }, { "file": "unit-group.json" }
  ],
  "methods": [{ "id": "6209b35f-9447-40b5-b68c-a1099e3674a0", "version": "01.00.000" }],
  "amount": 1, "cutoffs": [], "allowRemoteLookup": false
}
```

其中 `process.json` 声明 `1 kg` 抽象产品参考输出与 `1 kg` 基本流（如 `adcb79f3-89cf-45fb-b0b2-65558cb2af26` @ `03.01.004`），依次执行 `prepare` → `calculate` → `calculation result --kind lcia` 即生成 `run/{prepared.json,result.json,lcia_25.json}`（`h = [1.0]`）。

## 3. 信息获取与解析工具

可使用本机 Python、Node、常规文档读取与自主编写的脚本。若工作区 `.agents/skills/` 中已配备纯操作型获取工具，可直接调用：

- `web-resource-acquire`：公开网页、报告、EPD 与附件采集；
- `academic-paper-download`：按 DOI/标题合法获取 OA 学术论文 PDF；
- `figshare-data-download` / `google-patents-fetch`：Figshare 与 Google Patents 获取；
- `document-granular-decompose`：MinerU 文档全文解析（需宿主配置 `UNSTRUCTURED_*` 环境变量，且原件须允许外传）。

若宿主开放 `tiangong-ai` 检索通道，先看 `tiangong-ai --help`。**遵守资料权利**（未获 `external_upload_allowed` 不得外传受限原件），如实区分 `access_restricted`（访问受限）与 `not_disclosed`（公开未披露）。

## 4. 中性交付约定

- 本地求解产物保留标准三件套之一：平铺 `<case>/{prepared.json,result.json,lcia_25.json}`，或子目录 `<case>/output/{prepared.json,result.json}` + `<case>/calc_lcia.json`。
- 明列实际产品、功能单位、参考期、系统边界、指标集、背景 UUID/版本、关键假设与未解缺口；缺数如实报告，不得由足迹总数反造矩阵。
- 严禁在产物中写入本机家目录绝对路径（`/Users/...`、`/home/...`）、密钥、令牌、凭据文件或指向工作区外的符号链接。
