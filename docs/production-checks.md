# 生产自检与数值交付

所有路径以生产仓为起点。工具只读取选定的本地材料。已有项目脚本可以直接调用 bin/production_audit.py 的 inspect、background、portfolio 和 table。它们不承担任务调度和正式评价。

## 复用天工原生计算

```sh
tiangong-lca setup model-calculation --check --json
bin/lca-check --methods
tiangong-lca dataset model prepare --help --json
tiangong-lca dataset model calculate --help --json
tiangong-lca calculation result --dir RUN --kind contributions --output contributions.json --json
tiangong-lca calculation result --dir RUN --kind lcia --output RUN/lcia_25.json --json
tiangong-lca calculation compare --dir RUN --scenario OTHER --json
bin/lca-check RUN OTHER
```

替换大写路径。保留 prepare 请求、算例输入和输出。已有导出文件无需覆盖。支持 RUN/{prepared.json,result.json,lcia_25.json} 或 RUN/output/{prepared.json,result.json} 加 RUN/calc_lcia.json。文件名中的 25 不规定实际轴数。缺导出时从对应原生 Run 重新导出。CLI 比较前先确认功能量和方法一致。

用 `bin/lca-check --methods` 读取当前安装包经核对的方法 ID 和版本，按研究需求从 methods 中选择。不要拿缓存文件名代替方法 ID。本机 1.2.4 包有一个已核准的别名，直接用 list.json 文件定位 ID 会触发 study_exact_method_missing。方法清单提供可算轴，不能据此推断有足够清单支撑每个指标。

本机 CLI 0.4.6、引擎 0.1.0 的合成试验可用 `python3 tests/probe_tiangong.py` 重跑。单过程 4097 条交换触发 study_exchange_limit，保持同一输入和产物预算，仅将 prepare 请求 limits.maxExchanges 调到 8192 后，4096 个单位排放得到 4096。先判断实际限制和资源承受能力，勿默认放大预算。另一个连接到废物处理 Input 参考流的双过程模型触发 study_consumed_reference_unsupported。保留正确的废物流方向，核实当前引擎是否支持。分解求解时记录未链接端口、功能量、补算依据和相互依赖，检验没有漏算、重计或切断反馈。这两项试验只说明本机算例的能力边界。

## 范围和结果

```sh
bin/lca-check --background one-lcia.json two-lcia.json --inventory one-lci.json two-lci.json
bin/lca-check --root projects/firm --plan projects/firm/plan.json --table projects/firm/runs/build/work/table.md \
  --materiality --evidence-meta projects/firm/enterprise/evidence-meta.json \
  --self-eval-out projects/firm/self_eval/v1-audit.json
bin/lca-check --hygiene /path/to/export-pkg --registry projects/firm/enterprise/evidence-registry.json
```

- 背景比较读取天工 dataset process get-result 导出的完整 LCIA 数据文件，可选同次发布、同一结果的 LCI。按单位参考量、方向、方法版本和影响单位分组。不同单位不直接比较。列出非零量级比、缺轴、零值及 LCI 中含 water 或水的候选流。名称筛选不能代替水量平衡。每组候选的功能和技术可比性由研究者判断。
- Run 检查验证 prepared 散列、维度、方程、连接、方法版本、单位和 LCIA 数值。包含所有直接过程贡献、每轴前五项基本流、不可达节点、截断端口、未链接交换、非活跃表征、零值原因线索。按过程及版本列出跨算例复用。聚合背景不会凭空拆成更深的供应链。
- `--materiality`（可配合 `--evidence-meta <json>` 与 `--threshold 0.05`）核查各影响轴贡献占比 `>= threshold` 的过程：若在证据元数据中标为 `E4` 或 `E5` 且 `round2_checked` 不为 `true`，不论前景或背景均报出重要性补救缺口；同时检查存在截断但未映射的端口。发现缺口时退出 1。
- `--hygiene <dir>`（可选 `--registry <evidence-registry.json>`）执行零泄露卫生扫描：拒绝符号链接；扫描文本/配置/数据/代码文件中的本机绝对路径（`/Users/...`、`/home/...`、`C:\Users\...`）与密钥/令牌模式；按相对路径与 SHA-256 拦截标记为 `external_upload_allowed: false` 的受限文件；拦截 `history/` 外或含未脱敏路径/密钥的原始会话 `.jsonl`。存在任何违规项时退出 1。
- `--self-eval-out <path>` 将自检输出原子写入 `self_eval/` 隔离目录（权限 `0700`）；若目标路径不含 `self_eval` 目录段，自动在目标目录下创建 `self_eval/` 子目录存放。
- 退出 0 表示请求的机器检查完成且无硬冲突。仍要查看 review、graph、skipped 与供应过程异常。退出 1 表示至少一个算例、重要性或卫生校验失败，其余仍会检查。参数错误或文件无效可返回 2。未提供 values 的算例只核原生结果。--table 创建 Markdown 数值表，不覆盖已有文件，生成前先确认目录存在。自检输出保存在 `self_eval/` 独立文件，勿混入交付数值或外部评议。
- 计算恒等式按各行实际绝对项之和与结果幅度取大者计算相对残差。未舍入结果和声明按相对容差 1e-9 对账，零值不吞掉极小非零值。这是机器一致性检查约定。展示精度、测量误差、科学不确定性另行说明。

## 交付中可复用的最少信息

在已有计划的 tasks、products、materials、timeline 等字段之外，增加下列字段。路径均从项目根开始，label 指明归档快照。正式清单按委托列出，应交但缺失的目录也列入。示例只展示一例。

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

- role 取 baseline、alternative、sensitivity、revision、proxy 或 component。共享中间计算可作为 component 单独列入，不充当产品基线。计算目录按任务和产品核对，每个目录唯一。可选 assumptions 用稳定的短英文键列可比条件，缺项与差异提示核查。可选 dependencies 指向实际用到的程序或参数文件。历史任务仍在用的版本应列明原标签，使用与当前工作区不同的快照时填 historical_basis。依赖由作者声明，工具核实文件及指纹，不自动推断全部依赖。
- release.table 可选，用于逐字核对 --table 的冻结结果。单独存放，不拼入解释文字。不自动解析手写报告。涉及报告的算例各用一个独立的 values 文件，键是原生方法 ID，每轴都提供未舍入数值。下例中假设原生值为 10，端口 1/2 对应一笔补算。原生值即交付值时 terms 为空。直接给真实交付值，勿用交付值与原生值的差倒造补算项。

```json
{"climate":{"version":"01.00.000","unit":"kg CO2e","amount":12,"terms":[{"id":"treatment","amount":2,"port":"1/2"}]}}
```

- terms 是带正负号的同轴、同单位贡献。id 在本轴唯一。对应原生截断的补算填 port，形式为实例 ID/交换 ID。其他项不填 port，另附工程依据、计算文件和交换映射供研究者查验。数值文件仅限示例字段，文字与评语另存。即使算术吻合仍应核实每一项。额外汇总或无法一一对应的分析结果按独立汇总表提供，研究侧可用 statements。
- 检查发现未归属的算例、缺件或未交声明时，优先补齐。无从补齐可在 release.limitations 具体说明局限并冻结，仍会保留警告。缺件不等于计算错误。错误绑定、错误版本、声明不符和错表必须先纠正。发布负责人声明用于防止操作错位，并非身份认证。使用 [交付 Skill](../skills/lca-production-release/SKILL.md) 完成交接。

## 合成验证

生产仓运行 `make check && make test`。安装本机引擎和方法库时可另跑上述原生试验。相邻评价仓运行 `make demo`（或 `.venv/bin/python examples/cradle_to_grave_demo.py`），会在临时目录创建合成交付包与双版本演示数据，验证最小稳定交付包摄取、结构审校、多标准评议与迭代整改闭环，打印本地报告路径。不访问企业或发起实际评议。
