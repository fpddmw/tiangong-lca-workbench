# 企业产品碳足迹对照实验

本页供实验主持人和维护者使用。先读[研究总纲与决策 D36](../../docs/methodology.md)，再看[代管原则](../../docs/production-control.md)。批次清单、费用记录、过往交付和评测意见都留在受测会话之外。

## 先选研究问题

| 要回答的问题 | 初始信息 | 首次委托 | 解释范围 |
|---|---|---|---|
| `production` 已有企业资料时，能做出什么质量的整企交付 | 共同业务委托、企业档案、目录、共享证据索引 | B³AE PCF Harness 按目录逐品。通用基线及四个适配各一次整企委托 | 从共同资料到交付。既有建档成本另记，无法估计发现能力 |
| `discovery` 从企业名称出发能否找到、界定并覆盖主营制造产品 | 企业名称和同一业务委托，零目录、零企业材料 | B³AE 先原生建档，通用基线自主开展整企研究 | 新企业的端到端研究。两边计入发现、建档、修订及交付，禁止中途共享任一方的产物 |

先在开发企业比较 B³AE 与通用基线。确认两种交付可以定位到原始模型、证据和产品后，再以相同初始版本启动四个适配。若第一对暴露通用故障，保留失败记录，修复后另起批次重跑受影响的比较。不要把一方的结果变成下一组的提示。正式检验用未用于调试的企业，企业内配对，错开或轮换启动顺序。不要把同一企业里的多个产品当成独立企业样本。

### 共同条件

- 委托按[模板](task.md)生成。摇篮到工厂大门，唯一要求的环境指标为 GWP100，使用 `6209b35f-9447-40b5-b68c-a1099e3674a0@01.00.000`。保留产品标识、交付构成、参考量、地点、时间、阶段、证据、不确定性与实际覆盖。不同规格、服务量或系统边界先核实可比性。
- 同批共享相同的委托、公共输入字节、五个获取 Skill、公共技术说明、信息截止日和只读公共库权限。公开检索显式使用 `--scope public --state 100`。保存实际 UUID、版本、访问时间和可用状态。动态检索结果会变化。原始索引不等同于已取得文献。
- 统一 [DSH 宿主配置](dsh.yml) 为 `tiangong-cluster / deepseek-v41-1M / max`。统一可用的网络、基础求解、PCR 快照、多轮续接及故障处理机会。老师原版 DSH 启动脚本另带 `300k / high` 配置，不能直接用于本组对照。
- 资源按企业和方法累计。开跑前确定相同的外层并发上限、资源窗口、故障处理和截点。开发先导建议每组最多同时运行 3 个外层调用，观察 12 小时，到点保留阶段产物。此数值供校准，准备器不执行限额。研究者自行决定内部协作。按实际发生分别记录启动与结束、墙钟、累计执行时长、子调用、重试、费用、可观测模型用量、人工和代管介入。不可见项记未知，不能从调用数推算 token。等时间、等入口不代表等算力。
- 公开资料和模型接入权限按委托执行。工作目录分开可避免把其他方法的指令直接挂入会话，`workspace-write` 只约束本机写入。远端账号权限、文件读取隔离、宿主网络和工具凭据需单独核查。不要将登录文件、生产账号或全量宿主配置复制到工作区。

### 不同入口和保真范围

| 方法 | 预先提供 | 观察方法自己能做什么 |
|---|---|---|
| [B³AE PCF Harness](https://github.com/Biaoo/b3ae-pcf-harness/tree/37dff7abd1d2873210b8dfe9f456b1e0402bb202) | 固定原生生产代码。已有建档时只发该方法的逐品指令 | 只读企业底座、逐品调查、定向补查、停止、原生 QA 与导出。开放发现才执行建档 |
| [Generic Native](../../methods/generic-native/method.json) | 仅共同能力，不装领域 AGENTS 或其他方法的研究技能 | 自主组织整企研究、计算、复核与交付 |
| [SDAI](../../methods/sdai-lca-skills/AGENTS.md) | 原版 Skill、专家视角、研究目录及本地求解桥接 | 依自身工作流研究和审查。相同 study 的不同产品、功能单位与情景分开保留。记录实际独立或串行审查 |
| [AI-Agents-for-LCA](../../methods/ai-agents-for-lca/AGENTS.md) | 原协议参考、双角色指令、清单适配与求解 | 新上下文填报、主审只读批评、增量修订和五轮上限。超轮另记。没有隔离角色时标明降级 |
| [LCIMiner](../../methods/lciminer/AGENTS.md) | 洁净室实现、PDF 页面辅助、三类审计与清单编译 | 资料筛选、提取、重提和反思。三次清单反思与审计重提分开。仅能读文本时记录遗漏的表格或图像 |
| [Parakeet](../../methods/parakeet-bom/AGENTS.md) | 三段提示、BOM 检索、单位链与编译 | 自主从企业材料整理 BOM，检索、重排和选择可用背景。保留无法解析的单位、缺失清单和未链接项 |

这四项是仓内适配实现。不能宣称还原原论文的宿主、搜索服务、数据库或效果。原生 B³AE 的 `proxies/`、生产指令和原生校验依赖纳入其方法版本。原生工具依赖自己的量规文件计算指纹，保留该依赖和原有技能清单。未装入外部评测仓、历史判决、旧交付或独立裁决启动脚本。禁止在生产会话运行盲评、蒸馏和跨法反馈。原生资源按各自授权保管，禁止随源码或报告转发受限数据。此对照检验成套生产方法，单独归因到某一机制需要后续实验。

## 在仓外准备

`stage.py` 仅准备并核验起点，无生产启动功能。以下命令从生产仓根执行，变量用绝对路径。`D` 是当前用户专用的仓外目录，`REF` 是经授权的老师仓固定版本干净快照，`SRC` 只指向获准的建档材料。`B` 必须尚不存在。可用既有等效环境。

```sh
umask 077
P="$PWD"
B="$D/batch"
uv venv --python 3.12 "$D/venv"
uv pip install --python "$D/venv/bin/python" 'PyYAML==6.0.5' 'jsonschema==4.26.0' 'pypdf==7.2.0'
export PATH="$D/venv/bin:$D/bin:$D/tools/node_modules/.bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
```

还需要 DSH、Node、天工 CLI、可用的本地求解引擎及 `zstd`（读取压缩会话）。备好 PCR 时全组使用同一个已固定的库和读取器。以下可选命令在新工具目录中执行一次。准备器检测到 `pcf-pcr` 后会核对其内容和快照，版本及摘要写在批次记录中。

```sh
mkdir -p "$D/bin"
npm install --prefix "$D/tools" --ignore-scripts --no-fund --no-audit @tiangong-lca/pcr@0.4.16
tiangong-lca pcr snapshot ensure --task-dir "$D/pcr-task" --cache-dir "$D/pcr-cache" \
  --tool-root "$D/tools/node_modules/@tiangong-lca/pcr" --version 0.4.16 --json
install -m 700 experiments/pcf/pcf-pcr "$D/bin/pcf-pcr"
pcf-pcr --snapshot-status
```

```sh
python -B experiments/pcf/stage.py prepare --design production \
  --company "$COMPANY" --enterprise "$SLUG" --cutoff "$CUTOFF" \
  --reference "$REF" --materials "$SRC" --out "$B"
python -B experiments/pcf/stage.py verify "$B"
# 其他组已启动，只检查尚未使用的这一组
python -B experiments/pcf/stage.py verify "$B" --only generic-native
```

- `CUTOFF` 使用 `YYYY-MM-DD`。`SRC` 只取 `enterprise-context.yaml`、`catalog.csv` 和 `evidence/shared-evidence-index.yaml`。使用建档时原件，先人工排查夹带的结果、路径或答案。脚本拒绝已交付状态、重复标识和链接。缺少 `status` 列时统一补 `pending`。保留原文内已有判断及其出处。`batch.json` 的 `originals` 和 `materials` 区分变换前后摘要。原件另存。
- 开放发现改用 `--design discovery`，省略 `--materials` 并指定另一空路径。准备器仅创建两个入口。老师组完成建档后依据该组自己冻结的目录原生派发，通用基线继续自己的研究，不能改用新建的六组生产批次替代。
- `batch.json` 是主持人索引，列出分组、实际版本、工作区与首问摘要、工具、可见 Skill 数和公共文件指纹。源代码工作树如有未提交修改，以所存工作区内容、有效版本和准备器摘要联合识别。`verify` 是启动前一致性核对，不能用于已修改的生产现场，也不能替代可信原件、账号隔离或质量审查。
- 从批次索引定位 `RUN="$B/<run>"`。开放给受测会话的只有 `$RUN/work`。控制组共用 `work/inputs`，已建档的老师组位于 `work/workspace/<enterprise>`。检查 `record/doctor.txt` 和 `record/validation.txt`。宿主声明有某插件不能证明在线可用。先检查所用身份下的公共检索、元数据及清单读取、可选工具和本地求解，压缩会话另验 `zstd --version`。遇到权限或服务故障保留记录，不把故障解释为没有数据。

## 获准生产后的单次调用示例

确认开始生产后再执行本节。五个仓内方法先按[项目根与交接示例](../../methods/README.md)在 `record/projects` 初始化一次 `enterprise/main`。老师组沿用原生项目结构。每个调用指定全新的日志名。脚本示例以 Bash 为例，不调度下一轮。

```bash
set -euo pipefail
Q="$RUN/record/initial.txt"       # 仓内方法或原生建档
# 已建档的老师组改用 Q="$RUN/record/products/$PRODUCT_ID.txt"
L="$RUN/record/$CALL.jsonl"      # CALL 包含产品或研究标识和调用序号
test -s "$Q" && test ! -e "$L" || exit 1
args=(--profile headless --patch "$B/dsh.yml" --permission-mode workspace-write --approval-policy never --json)
# 仅原对话续接时，改用当次真实批复 Q，再执行 args+=(--session-id "$SESSION")
(
  cd "$RUN/work"
  dsh "${args[@]}" - < "$Q"
) | python -B "$P/infra/bin/dsh_trace.py" --prompt "$Q" --out "$L"
```

本例不向宿主额外开放目录。若公共库登录刷新、缓存锁或本地运行依赖沙箱外写权限，先在同一授权范围内核实所有组的最小必要目录并记录，不给任一方法单独放宽权限。首次实跑确认实际模型、子代理隔离、公共报告入口和原生轨迹可读。头部配置不会证明这些能力。

- 外层按同一原则批准当前方法自己提出的下一步，处理环境、续接、原样搬运与补位。需要科学判断时交还方法，涉及授权或委托范围时交委托人。保留原对话及轮次来源。代理代发用 `--origin proxy`，真人决定和新信息另据实记录。检索轮、自博弈轮、对话轮与求解次数分别计数。保留失败调用和部分轨迹，禁止手造轨迹。
- 仓内五组按 `--sync-assets … enterprise --assets-task main`、`trace.py capture`、`lca-release` 原有入口冻结，`plan.indicators` 填 `["GWP100"]`。模型、产品和情景按原件映射。`lcia_25.json` 是兼容文件名。核对实际 LCIA 的 ID、版本、单位和参考量。
- 老师组在所有写入结束后用原生 `scripts/export_eval_package.py --workspace workspace/<enterprise> --out <新路径> --client dsh --layout intake --boundary cradle-to-gate`。显式给出对应的原生 `--session` 文件，合并多个调用时逐个指定。`dsh_trace.py` 的摘要另存，不能冒充原生会话。只有 Harness 事件时如实标注覆盖范围。保留未完成、排除和追加情景，不把情景重复计作产品。
- 先封存初始交付。方法自检、可导出和接口读取分别记。外部独立评测另行授权，只读接收后先核实模型可复算、产品身份与实际覆盖，再检查差异能否解释、企业总量能否共同成立、关键假设如何传播。区分合理排除、代表覆盖、证据不足、未交付与接口失败。单碳评测口径未验证前不比较分数。

## 原生交付的路径处理

合成导出中，原生 `intake` 包的 `models/<case>/calc_lcia.json` 保留了本地 `outputDirectory`，公共交付检查会报告 `local_path`。保留完整原件。用[交接副本工具](intake_copy.py)从原件生成一个新的本地目录。仓内五个方法的标准导出已经处理该字段，不另行转换。

```sh
python -B experiments/pcf/intake_copy.py "$ORIGINAL_INTAKE" --out "$NEW_COPY"
```

工具核对原生清单、文件字节数和摘要，只改副本中计算结果的 `outputDirectory` 为该算例的相对目录。保持计算数字的原始文本、`manifest.json`、模型、证据、自评与历史。原生 `export-summary.json` 只对原包有效，留在原件。新目录中的 `receipt.json` 单独记录源文件和副本摘要、改动字段及交付检查，`package/` 才是待接收目录。遇到其他泄露或摘要不符时原件保留并报错，不静默删材料。可交接副本不代表已经匿名或通过评测仓接收，初评可见内容和历史隔离由评测侧另行核实。
