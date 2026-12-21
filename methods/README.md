# Method 承载与跨方法运行说明

本仓将**公共技术设施与数据前景出口（`infra/`）**与**各生产方法本体（`methods/<id>/`）**物理拆开。隔离由目录结构本身保证，不造通用 Harness，不改评价仓（`tiangong-lca-evaluation`）。

## 1. 四层分工与信息获取配给原则

| 层级 | 物理路径 / 来源 | 说明 |
|---|---|---|
| **公共技术设施** | 宿主 `tiangong-lca`（只读查库 + 本地求解）、`tiangong-ai`、Python/Node + [infra/common-capabilities.md](../infra/common-capabilities.md) | 所有 Method 共用同一本机二进制、本地引擎与只读权限 |
| **任务与数据前景** | 仓外 `_inputs/{task.md, public/}` + `infra/acquisition-skills/` | 同一企业级多产品委托与公开材料逐字节一致；**信息获取 Skill 配给原则**：Method 自带信息获取方案时设为 `use_default_acquisition_skills: false`，否则默认配给 `infra/acquisition-skills/` 5 个纯操作获取工具（跳过 `tests/`） |
| **Method 本体** | `methods/<id>/`（仅含该方法自身规则、领域 Skill、护栏与脚本） | 准备时整目录拷至仓外 `$ROOT/<run>/work/`；运行中自建脚本仅归该运行 |
| **操作者出口** | `infra/bin/{prepare_run.py,project.py,trace.py,lca-release,lca-check,env_run.py}` | 仅操作者执行；统一导出 `lca-delivery-pkg/1`（`--branch experiment`）交评价仓 |

注：`infra/bin/env_run.py` 的 `research` 与 `readonly` 为独立配置，绝不将 `.env`、会话或密钥拷入 `work/`；线上库无全局时间快照，须记录访问时间、UUID 与精确版本。

## 2. 三条实验科学原则

1. **HITL 交互作为研究变量客观观测**：人类交互与推进方式本身是 Method 的研究变量，不提前统一写死；每次运行通过原生 `trace.py` 与 `record/human_log.jsonl`（`goal_setting` / `decision_gate` / `critique_redirect` / `ops_fix` / `fallback_rescue`）如实记录轮次、耗时与是否补充外部新信息。
2. **正式实验前认真适配与调优**：全部 6 个已就绪方法（含所有对比基线）均须在正式企业之外完成适配、消除冤枉工具门槛并通过合成冒烟，在正式任务中给予充分的迭代生产机会。
3. **不预设失败、严守不兜底底线**：不预设外部方法必然失败；统一底线是人类绝不兜底代工（若偶发破例须如实记为 `fallback_rescue`），在各方充分展现能力后比较真实差异。

## 3. 已就绪 Method 矩阵（全部 6 个）

| Method ID | 来源 / 许可 | 真实替换的核心阶段（自带贡献） | 中性 `infra/` 支撑（补缺能力） | 关键轨迹 / CoT 观察焦点 |
|---|---|---|---|---|
| `generic-native` | 本仓原生基线（M0，已就绪） | 零领域方法偏向，仅凭通用推理自主组织 | 5 个默认获取工具 + `common-capabilities.md` + `tiangong-lca` | 无领域脚手架时的自发建模结构、查库深度与缺口处理 |
| `tiangong-multiproduct` | 主线多产品方法（M1，已就绪） | 17 个天工领域 Skill + 3 个本地多产品 Skill、`gate.py`/`persist.py` | 5 个默认获取工具 + 统一 `tiangong-lca` 离线求解 | 企业多产品共享事实、证据权利台账、门控审查与跨轮版本演化 |
| `sdai-lca-skills` | `SDAI-institute/LCA-Skills@f2ee22a9`（MIT） | 28 个原版 `lca-*` 规范 Skill + 9 个只读审查员 + 原生工作流脚本 | 5 个默认获取工具 + `tiangong_bridge.py` 25 轴实算与模板回填 | 多阶段文档契约与 9 角色只读审查对结论稳健性的影响 |
| `parakeet-bom` | `amazon-science/carbon-assessment-with-ml@45b912a9`（Apache-2.0） | 原版 3 段提示词（清洗 / 参考品 / 最优因子）与扁平 BOM 语义链接 | 5 个默认获取工具 + `bom_linker.py` / `bom_to_tidas.py` 25 轴求解 | 扁平 BOM 召回-重排精度、共享上游聚合与建模边界偏差 |
| `ai-agents-for-lca` | `iamZhihanZhang/AI-Agents-for-LCA@c14e3a69`（BSD-3-Clause + 非商用研究 SPDX） | 双代理对抗自博弈（`LCAAgent` 规划/只读评审 vs 隔离 `StakeholderAgent` 填数） | 5 个默认获取工具 + 原生多模态读写 + `inventory_to_tidas.py` 求解 | 跨轮 `schema`/`critique` 收敛曲线、信息隔离与对抗纠错效果 |
| `lciminer` | `Wang-Yulong-XMU/LCIMiner@fa216650`（未附显式 LICENSE，**洁净室重实现**） | 五阶段多模态提取、三轴审计再生循环（数值/逻辑/结构）与归零反思（`"0"`）门控 | 5 个默认获取工具 + `pdf_page_helper.py` 回退 + `lci_to_tidas.py` 求解 | 页面筛选降噪率、三轴反馈重提次数及反思归零门控真实性 |

- **团队内部平行探索**：`Biaoo/b3ae-pcf-harness@0a977bf50d06a2faf6dacc83a856af7fe97ceade` 属于**团队内部平行探索，后续与主线 `tiangong-multiproduct` 融合**（不作为外部竞争对手或稻草人基线；其既有本地模型三件套、权利表等格式可在融合时直接对齐 `lca-delivery-pkg/1`）。

## 4. 全部 25 个核心锁定 Skill 物理位置与归属（`skills-lock.json` 锁定 253 文件）

- **公共默认信息获取层（`infra/acquisition-skills/`，5 个，`tiangong-ai/agent-skills@bb83ba5b`）**：
  `academic-paper-download`（OA 论文下载）、`document-granular-decompose`（MinerU 解析，受 `UNSTRUCTURED_*` 与外传权利门控）、`figshare-data-download`（Figshare 下载）、`google-patents-fetch`（专利获取）、`web-resource-acquire`（网页/EPD/附件采集）。均为纯操作工具，上述 6 个已就绪 Method 均默认共享（`use_default_acquisition_skills: true`）。
- **M1 领域方法层（`methods/tiangong-multiproduct/.agents/skills/`，17 个 + `scripts/` 15 文件，`tiangong-lca/agent-skills@a0537460`）**：
  - 检索与契约混合/规则型：`lca-sci-search`、`flow-hybrid-search`、`process-hybrid-search`、`lifecyclemodel-hybrid-search`、`tidas-contract-context`、`process-scope-statistics`、`tiangong-lca-remote-ops`、`tidas-data-import`、`tidas-bilingual-transcreation`（底层 CLI 对所有 Method 共享，筛选提示与写路由归 M1）。
  - 建模与审查领域方法：`process-automated-builder`、`lifecyclemodel-automated-builder`、`lifecyclemodel-resulting-process-builder`、`source-evidence-dataset-development`、`flow-governance-review`、`lifecycleinventory-review`、`process-dedup-review`、`current-account-dataset-review`。
- **M1 本仓多产品方法（`methods/tiangong-multiproduct/skills/`，3 个）**：
  `lca-production`、`lca-production-review`、`lca-production-release`（配合同目录 `AGENTS.md`、`docs/`、`.control/`、`bin/{gate,persist}.py`）。

注：各外部 Method 自带技能（如 `sdai-lca-skills` 28 个、`parakeet-bom` / `ai-agents-for-lca` / `lciminer` 各自方法技能）均独立存放于对应 `methods/<id>/.agents/skills/`，不计入上述锁定 25 个基础 Skill。

## 5. 原生实操命令（操作者 vs 生产 Agent）

围绕同一企业级多产品委托运行（不按人工切片拆分任务层级）：

```sh
# 【操作者】1. 仓外一次准备工作区（自动初始化 mode 0600 的 record/human_log.jsonl）
python3 infra/bin/prepare_run.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017"
python3 infra/bin/prepare_run.py --method tiangong-multiproduct \
  --run-id R042 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R042"
# 其余 4 个已就绪 Method 同理替换 --method 为：
#   sdai-lca-skills | parakeet-bom | ai-agents-for-lca | lciminer

# 【操作者】2. 初始化独立项目根（M1 用 $ROOT/<run>/work/projects；其余 5 个 Method 用 $ROOT/<run>/record/projects）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/project.py init enterprise "$(head -n 1 "$INPUT/task.md")"
  python3 infra/bin/project.py add enterprise main "企业级多产品交付" --delivery candidate
  python3 infra/bin/project.py add enterprise assets "自建资产历史归档" --delivery report
)
```

- **【生产 Agent】启动委托**：用全新顶层原生会话分别只打开 `$ROOT/<run>/work`，发相同业务委托：`请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。`

```sh
# 【操作者】3. 记录每次人类交互（不进入 work/ 与交付包）、同步自建资产并捕获轨迹
python3 infra/bin/prepare_run.py --log-human "$ROOT/R017" \
  --turn 0 --kind goal_setting --minutes 2.5 --summary "下发企业级多产品初始委托"
python3 infra/bin/prepare_run.py --sync-assets "$ROOT/R017" enterprise
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/trace.py capture enterprise s0 --host agy --thread "$MAIN_ID" --task main --task assets
  python3 infra/bin/trace.py verify enterprise
  python3 infra/bin/trace.py show enterprise s0 runs/assets/work/scripts/split.py
)

# 【操作者】4. 中性冻结与导出（plan 中 assets.role="history"、timeline=[] 并声明 timeline_limitation）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  infra/bin/lca-release inventory enterprise
  infra/bin/lca-release check enterprise "$PLAN"
  RELEASE_SHA=$(infra/bin/lca-release freeze enterprise v1 "$PLAN" --owner "$OWNER" | python3 -c 'import json,sys; print(json.load(sys.stdin))')
  infra/bin/lca-release verify enterprise v1 "$RELEASE_SHA"
  infra/bin/lca-release export-pkg enterprise v1 --out "$ROOT/R017/delivery/v1" --branch experiment
  infra/bin/lca-check --hygiene "$ROOT/R017/delivery/v1" --registry "$RUN_PROJECTS/enterprise/enterprise/evidence-registry.json"
)
```
