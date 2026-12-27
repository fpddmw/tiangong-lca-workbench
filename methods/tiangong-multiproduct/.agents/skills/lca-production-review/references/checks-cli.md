# 只读诊断与工作区命令参考（`bin/lca-work`）

## 与宿主原生 `tiangong-lca` 的零重叠边界

- **单过程 / 原生求解一律直接调用 `tiangong-lca`**（参数见 `common-capabilities.md`，此处不重复）：查库（`search`/`get`/`get-result`）、单位解析链、结构 `validate`、三步本地求解（`model prepare` → `model calculate` → `calculation result` / `calculation compare`）。
- **`bin/lca-work` 只处理原生 CLI 不覆盖的多算例与工作区任务**：
  - `project`：企业项目目录、活白板 `enterprise/questions.md` 回显、共享事实 `shared-fact set|ack|list`；
  - `inspect`：多算例一致性校验、规范 EF3.1 方法名与别名核对、背景候选横比、非强制 `--materiality` 驱动流诊断、零泄露 `--hygiene` 扫描；
  - `audit`：只读核对声明算例、清单内产品 ID、截断、结构化 DQI、TIDAS 身份冲突、产品向量、情景变化、声明引用，以及聚合前未解析记录、脚本 `/tmp` 临时依赖与同 UUID 多版本并存。可用 `--facts-out` 导出统计；
  - `compare`：双算例事实 diff（含根过程换号对齐与 1∶1 传递边）、TIDAS 过程纯换引/不确定度 diff、跨产品共享过程/流与未接实物量暴露（`cross`）、四层背景投影与条件敏感性核对（`background`）；
  - `gate`：**面向获批远端入库**的 TIDAS 底线与 `tiangong-lca validate` 门禁封装（仅扫描 `runs/<draft_task>/work/**/*.json`；本地单份自建过程体检一律直接用原生 `tiangong-lca dataset process validate --input <file>`）；
  - `release`：本地不可变冻结、校验与 `lca-delivery-pkg/1` 导出（仓内操作者侧另保留 `infra/bin/lca-release`）；
  - `persist`：仅限获用户明确授权的远端草稿写入。

所有子命令支持 `--help`；在隔离运行区操作 `project` / `release` 时设置 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"`。

### 各诊断命令能证明什么、查不出什么

- `inspect` 能证明：求解产物与矩阵结构自洽、方法 ID 与规范名称无冲突、零轴原因分流（`no_factor` / `no_active_inventory` / `cancellation`）、同版过程身份碰撞与零泄露卫生；**查不出**：真实工艺中本该存在却根本未建入前景的工序、物料/能量不守恒或物理代理错配。
- `audit` 报告同 `UUID@version` 内容冲突、声明引用悬空或误指 `self_eval/`、根过程和疑似自建过程的 DQI 计数与 `Measured`/`Secondary` 矛盾。工艺平衡、功能等价和背景过程投影差异仍须结合实际模型判断。
- `compare runs / processes / cross / background` 能证明：双算例客观差值、伴随变化、根过程换号、1∶1 传递边、跨产品共享过程与根部/全网未接实物量暴露，以及原始单元交换、发布 LCI、实际求解列之间的四层数值差异与固定活动量条件敏感性；**查不出**：差值背后的真实物理因果归属，也不能代替公共库发布来源核实或全网重解。
- `tiangong-lca dataset process validate` 与 `bin/lca-work gate --strict` 能证明：单份或待入库 TIDAS 数据满足字段结构、双语、版本与引用契约；**查不出**：过程是否已实际连入某产品模型并在求解矩阵中具有非零活动量。

### 如何读 `audit` 的结果

- `models_count / models_declared` 对照成功读取和声明的算例。声明算例缺件或绑定错误会列入 `errors`，`--strict` 退出 1。产品未声明数值算例本身不报错。`products_scope` 指向计划或交付清单，统计其中有模型的不同 ID，可能含辅助项。企业产品谱系覆盖率需另按实际映射核对。
- `scenario_pairs_compared` 只计入与唯一显式基线同产品、同阶段、同参考单位和同需求量的 `alternative` 或 `sensitivity`。指标按 ID、版本、单位对齐，总气候采用 EF 3.1 的 `6209b35f-9447-40b5-b68c-a1099e3674a0@01.00.000`。无法配对时在 `scenarios_skipped` 列出原因和算例，不推断趋势。其他有依据的比较可直接用 `compare runs`。
- 跨产品基线向量仅在阶段、单位、需求量及指标集合一致时对照。至少两项非零且零值位置相同才判断同值或成比例，后者使用相对容差 `1e-12`。这些观察不影响退出码。

## 常用诊断命令（`inspect`）

```sh
# 读取本机已核对的规范 EF3.1 方法 ID 与版本（勿拿 list.json 文件名代替方法 ID）
bin/lca-work inspect --methods

# 核对单算例或多算例（传入具体算例目录路径，勿只传企业代号；支持平铺 prepared/result/lcia_25.json 或 native output/ + calc_lcia.json）
bin/lca-work inspect RUN_A RUN_B

# 比较显式选定的背景过程导出发布 LCIA（可选同次发布 LCI；本地矩阵投影差异需结合具体产品矩阵另行核对）
bin/lca-work inspect --background one-lcia.json two-lcia.json --inventory one-lci.json two-lci.json

# 项目级核对 + 数值表 + 非强制 materiality 诊断（输出隔离至 self_eval/）
bin/lca-work inspect --root projects/firm --plan projects/firm/plan.json \
  --table projects/firm/runs/build/work/table.md \
  --materiality --evidence-meta projects/firm/enterprise/evidence-meta.json \
  --self-eval-out projects/firm/self_eval/v1-audit.json

# 零泄露卫生扫描（拒绝符号链接、本机绝对路径、密钥令牌、禁传原件与未脱敏会话）
bin/lca-work inspect --hygiene /path/to/export-pkg --registry projects/firm/enterprise/evidence-registry.json

# M1 终版前/导出后纯客观批量诊断与声明引用核验（可选原子导出单一事实源）
bin/lca-work audit --root projects/firm --plan projects/firm/plan.json \
  --facts-out projects/firm/self_eval/release-facts.json --markdown
bin/lca-work audit --package /path/to/export-pkg --markdown --strict
```

### 关键输出与选项说明

- `--require-methods <id...>`（可配合算例目录、`--plan` 或 `--background`）：核对请求方法 ID（或 `id@version`）无缺失；缺失时写入 `missing_requested_axes` 并退出 1。
- 规范方法名绑定：从本机 `list.json` 按 `artifact_filename` 匹配规范 `name`（含已核准别名），并在 `name_mismatches` 报告 `reported_name` 与 `canonical_name` 冲突。
- 多算例只读诊断字段：`zero_axes_summary`（按轴汇总 `no_factor` / `no_active_inventory` / `cancellation` 及 `all_zero`）与 `identity_collisions`（同 `process_id@version` 在不同算例出现不同交换签名）。
- `--materiality`（可配 `--evidence-meta <json>`、`--threshold 0.05`、`--top-flows N`，`--top-flows 0` 展全流）为**纯提示诊断**（`advisory: true`，**不影响退出码**）：
  - `material_contributors`：含规范 `axis_name`、前 `N` 条驱动基本流 `driving_flows`（`flow_id@version|direction|unit`、贡献与过程内绝对占比）、`driving_flow_count`、`top1_share`、`top3_coverage`、`residual_share`、`net_to_gross_ratio`、`truncated_flow_count`；
  - 透传 `evidence-meta.json` 的说明与 `coverage_scope`（`unannotated`、`process_level_unscoped`、`scoped_match`、`scoped_partial`、`scoped_other`）；
  - 单独列出未匹配复核元数据的 `unannotated_contributors`，并给出仅供定位导航的 `process_summary`（含 `peak_case`、`peak_axis`、`peak_axis_name`、`peak_share`、`peak_driving_flow`）与 `grouped_summary`（`navigation_only: true`，组内不自动继承证据充分性）。
- `--hygiene <dir>`：扫描绝对路径（`/Users/...`、`/home/...`、`C:\Users\...`）、密钥/令牌、符号链接、登记为 `external_upload_allowed: false` 的受限文件，以及 `history/` 外或未脱敏的原始会话 `.jsonl`；有违规时退出 1。
- `--self-eval-out <path>`：原子写入 `self_eval/` 隔离目录（权限 `0700`）；若路径不含 `self_eval` 目录段，自动在其下创建 `self_eval/`。
- 退出码：`0` = 所请求的机器检查完成且无硬冲突；`1` = 至少一个算例、`--require-methods` 或 `--hygiene` 失败；`2` = 参数或文件无效。`--materiality` 不影响退出码。`--table` 不覆盖已有文件。

## 差异与跨产品观察（`compare`）

两个标准库只读工具只报告客观事实与描述性比值，不设硬阈值、不替研究者作科学裁决：

```sh
# 双算例运行差异（观测根过程换号对齐 root_alignment 与 1∶1 传递边 unit_pass_through_edges；单位不同时省略 delta，除非 --force-delta）
bin/lca-work compare runs RUN_BASE RUN_OTHER --markdown

# TIDAS 过程 JSON 差异（支持单文件跨 UUID 派生对比，拆分纯换引、源+不确定度、无量变动的不确定度改写及同版原地编辑）
bin/lca-work compare processes DIR_OLD DIR_NEW --base-anchors OLD_ANCHORS --other-anchors NEW_ANCHORS

# 跨多产品观察共享过程、直接参考交换、供应网络累计交换、根部/全网分列的未接实物量暴露（unlinked_exposure）与供应商分歧
bin/lca-work compare cross --root projects/firm --plan projects/firm/plan.json \
  --shared-facts projects/firm/enterprise/shared-facts.json \
  --evidence-registry projects/firm/enterprise/evidence-registry.json \
  --scale scale.json --markdown

# 四层只读背景投影核对（身份口径 -> 原始单元交换/ref -> 发布 LCI -> 实际求解列 B[:, j] 与条件单项敏感性）
bin/lca-work compare background \
  --process runs/main/work/backgrounds/proc.json \
  --lci runs/main/work/backgrounds/proc_lci.json \
  --run runs/main/work/models/case_a \
  --flow <optional-flow-uuid> --markdown
```

## 项目、门禁与冻结（`project` / `gate` / `release`）

```sh
bin/lca-work project init firm "企业委托简述"
bin/lca-work project add firm sample "代表件建模" --delivery candidate
bin/lca-work project status firm   # 回显待复查共享事实与 enterprise/questions.md 未结问题
bin/lca-work project shared-fact set firm grid_ef --value 0.57 --unit "kg CO2e/kWh" --products P1,P2 --source "esg-2025-p42"
bin/lca-work project shared-fact ack firm grid_ef --product P1 --version 1 --note "核对后确属不同批次，合理保留原值"

bin/lca-work gate projects/firm/runs/sample --strict \
  --flow-catalog projects/firm/frozen-flow-catalog.json \
  --reference-documents projects/firm/runs/sample/refs/checked-flows.json --json

bin/lca-work release inventory firm
bin/lca-work release check firm projects/firm/plan.json
bin/lca-work release freeze firm v1 projects/firm/plan.json --owner main-session-id
bin/lca-work release verify firm v1 <sha256>
bin/lca-work release export-pkg firm v1 --out /path/to/pkg-v1 --branch experiment
```

## 数值对账与 `expected_models` 最少字段

- 恒等式按各行实际绝对项之和与结果幅度取大者计算相对残差；未舍入结果与声明按相对容差 `1e-9` 对账，零值不吞掉极小非零值。
- `plan.json` 的 `expected_models` 每行对应一个算例（`role` 取 `baseline|alternative|sensitivity|revision|proxy|component`）：

```json
{
  "release": {"project":"firm","version":"v2","owner":"main-session-id","table":{"label":"final","path":"runs/build/work/table.md"}},
  "expected_models": [{
    "label":"final","directory":"runs/build/work/base","product":"panel","stage":"plant",
    "scenario":"base","role":"baseline","revision":"v2",
    "values":"runs/build/work/base-values.json",
    "dependencies":[{"label":"final","path":"runs/build/work/calc.py"}],
    "assumptions":{"grid":"regional-2025","renewable_fraction":0.2}
  }]
}
```

- 独立 `values.json` 以原生方法 ID 为键，提供未舍入数值（原生值即交付值时 `terms` 为空；`port` 仅用于原生截断补算，形式为 `实例 ID/交换 ID`）：

```json
{"climate":{"version":"01.00.000","unit":"kg CO2e","amount":12,"terms":[{"id":"treatment","amount":2,"port":"1/2"}]}}
```

- 缺件与主动截断在 `release.limitations` 如实写明；错误绑定、错误版本、声明不符与错表须先修正再冻结。
