# 跨 Method 独立运行说明

本目录用极简清单在现有生产仓内支持不同 Method 独立运行：不新建通用 Harness、不新增第二套 CLI、不改动评价仓（`tiangong-lca-evaluation`）与锁定上游（`.agents/skills/`、`skills-lock.json`）。

## 1. 四层边界与信息获取配给原则

| 层级 | 组成 | 归属与隔离方式 |
|---|---|---|
| **公共技术设施** | 宿主 `tiangong-lca`（只读查库 + 本地求解）、`tiangong-ai`、Python/Node 与 [common-capabilities.md](../docs/common-capabilities.md) | 所有 Method 共用同一本机二进制、引擎缓存与只读权限 |
| **任务与数据前景** | 仓外 `_inputs/{task.md, t0/, t1/, t2/}` | 各 Method 获得逐字节一致的副本；信息通道按轮次对称开放或共同收窄 |
| **Method 层** | 工作区 `AGENTS.md`、领域 Skill、契约规则、护栏数据与方法自带脚本 | 仓外独立 `work/` 物理隔离；运行中自建脚本仅归本次运行，不自动回写为公共能力 |
| **操作者出口** | 本仓现有 `bin/project.py`、`bin/trace.py`、`bin/lca-release`、`bin/lca-check --hygiene` | 仅操作者在生产仓执行；统一导出 `lca-delivery-pkg/1`（`--branch experiment`）交给评价仓 |

**信息获取 Skill 配给原则**：Method 自有信息获取 Skill 或检索体系的，按其自身设计运行；未自带的（如 M0 `generic-native`），默认补配 5 个纯操作型获取工具（不含其 `tests/` 目录）。多智能体内部职责拆分不属本轮范围。`bin/env_run.py` 的 `research` 与 `readonly` 为独立配置，绝不把 `.env`、会话或密钥拷入 `work/`；线上库无全局时间快照，须记录访问时间、UUID 与精确版本。

## 2. 现有 25 个 Skill 逐项归属（核对 `skills-lock.json` 共 253 锁定文件）

| 路径 | 来源 | M0 | M1 | 共用底层能力 | 依赖与归属理由 |
|---|---|---:|---:|---|---|
| `.agents/skills/academic-paper-download` | `tiangong-ai` (`bb83ba5b`) | ✓ | ✓ | OA 论文 PDF 下载 | 纯操作工具（`scripts/paper_fetch/*`，M0 跳过 `tests/`） |
| `.agents/skills/document-granular-decompose` | `tiangong-ai` (`bb83ba5b`) | ✓ | ✓ | MinerU 全文解析 API | 纯操作工具（`scripts/mineru_fulltext_extract.py`，受宿主 `UNSTRUCTURED_*` 与外传权利门控） |
| `.agents/skills/figshare-data-download` | `tiangong-ai` (`bb83ba5b`) | ✓ | ✓ | Figshare 浏览器下载 | 纯操作工具（`scripts/figshare_data_download.py`） |
| `.agents/skills/google-patents-fetch` | `tiangong-ai` (`bb83ba5b`) | ✓ | ✓ | `tiangong-ai` 专利 CLI | 纯操作工具（`references/tiangong-data-requirement.json`） |
| `.agents/skills/web-resource-acquire` | `tiangong-ai` (`bb83ba5b`) | ✓ | ✓ | 网页/EPD/附件采集 | 纯操作工具（Node 24 `scripts/acquire.ts`，M0 跳过 `tests/`） |
| `.agents/skills/lca-sci-search` | `tiangong-lca` (`a0537460`) | — | ✓ | `tiangong-ai` SCI 通道 | 混合（含 LCA 查词与 SI 启发包装 `scripts/run-lca-sci-search.ts`） |
| `.agents/skills/flow-hybrid-search` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset flow search/get` | 混合（含候选筛选提示 `references/prompts.md` 与 Node 包装） |
| `.agents/skills/process-hybrid-search` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset process search/get` | 混合（同上；双方共享 CLI 检索接口，筛选提示仅在 M1） |
| `.agents/skills/lifecyclemodel-hybrid-search` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset model search/get` | 混合（同上） |
| `.agents/skills/tidas-contract-context` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset <type> contract` | 契约 CLI 指针，公共说明已给出直接 CLI 调用 |
| `.agents/skills/process-scope-statistics` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset process statistics` | 混合（含范围统计解释口径 `references/metric-definitions.md`） |
| `.agents/skills/tiangong-lca-remote-ops` | `tiangong-lca` (`a0537460`) | — | ✓ | 只读 `get/list/versions/validate` | 混合（含草稿写路由 `references/process-write-routing.md`） |
| `.agents/skills/tidas-data-import` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset import-lca convert` | 领域导入与证据入模路由方法 |
| `.agents/skills/tidas-bilingual-transcreation` | `tiangong-lca` (`a0537460`) | — | ✓ | `translations extract/apply` | 领域双语转写规则 |
| `.agents/skills/process-automated-builder` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset process contract/validate` | 领域方法（含 `references/ilcd_method_guardrails.md`） |
| `.agents/skills/lifecyclemodel-automated-builder` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset model prepare/calculate` | 领域方法（含 `references/model-contract.md`、`workflow.md`） |
| `.agents/skills/lifecyclemodel-resulting-process-builder` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset model build-resulting-process` | 领域方法（含结果组映射模板与 `assets/`） |
| `.agents/skills/source-evidence-dataset-development` | `tiangong-lca` (`a0537460`) | — | ✓ | `tiangong-lca` CLI | 领域顶层编排（串联建过程与流治理） |
| `.agents/skills/flow-governance-review` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset flow get/validate/diff` | 领域治理规则（含 `assets/tidas-public-rules/`、`decision-schema.md`） |
| `.agents/skills/lifecycleinventory-review` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset <type> validate` | 领域科学审查清单（含 `profiles/process/references/`） |
| `.agents/skills/process-dedup-review` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset process diff` | 领域查重判断规则（`references/review-rules.md`） |
| `.agents/skills/current-account-dataset-review` | `tiangong-lca` (`a0537460`) | — | ✓ | `dataset <type> list/get/validate` | 账户草稿治理流程 |
| `.agents/skills/scripts/`（15 个支撑文件） | `tiangong-lca` (`a0537460`) | — | ✓ | `PATH` 中直接调 `tiangong-lca` | 上游 Skill 公共启动器，保留于 M1 以保持 `skills-lock.json` 完整 |
| `skills/lca-production` | 本仓 | — | ✓ | 公共 CLI 与本地求解 | M1 核心多产品生产方法（依赖 `AGENTS.md`、`docs/production*.md`、`bin/project.py`） |
| `skills/lca-production-review` | 本仓 | — | ✓ | 本地求解与 `calculation result` | M1 科学自检与两轮补救（依赖 `bin/gate.py`、`bin/lca-check`） |
| `skills/lca-production-release` | 本仓 | — | ✓ | **操作者共用** `project/trace/lca-release` | M1 交付工作法；M0 仅看 `common-capabilities.md` 中性输出约定 |

## 3. 原生实操命令（操作者 vs 生产 Agent）

```sh
# 【操作者】1. 仓外一次准备工作区（拒绝覆盖已有目录与仓内路径）
python3 bin/prepare_method.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017"
python3 bin/prepare_method.py --method tiangong-multiproduct \
  --run-id R042 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R042"

# 【操作者】2. 初始化独立项目根（M0 用 $ROOT/R017/record/projects；M1 用 $ROOT/R042/work/projects）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 bin/project.py init sample "$(head -n 1 "$INPUT/task.md")"
  python3 bin/project.py add sample a "产品 A 交付" --delivery candidate
  python3 bin/project.py add sample assets "自建资产历史归档" --delivery report
)
```

- **【生产 Agent】首轮 `t0`**：用全新顶层 Codex/AGY 会话分别只打开 `$ROOT/R017/work` 与 `$ROOT/R042/work`，发相同业务委托：`请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。`

```sh
# 【操作者】3. 续做加料（t1/t2 直接增量复制，不改旧输入）与资产归档回查
cp -R "$INPUT/t1_product_b" "$ROOT/R017/work/inputs/t1"
python3 bin/prepare_method.py --sync-assets "$ROOT/R017" sample
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 bin/trace.py capture sample t0 --host agy --thread "$MAIN_ID" --task a --task assets
  # 续做后：python3 bin/trace.py capture sample t1 --host agy --thread "$MAIN_ID" --since "$SINCE" --related-to t0 --task a --task b --task assets
  python3 bin/trace.py verify sample
  python3 bin/trace.py show sample t0 runs/assets/work/scripts/split.py
)

# 【操作者】4. 中性冻结与导出（plan 中 assets.role="history"、timeline=[] 并声明 timeline_limitation）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  bin/lca-release inventory sample
  bin/lca-release check sample "$PLAN"
  RELEASE_SHA=$(bin/lca-release freeze sample v1 "$PLAN" --owner "$OWNER" | python3 -c 'import json,sys; print(json.load(sys.stdin))')
  bin/lca-release verify sample v1 "$RELEASE_SHA"
  bin/lca-release export-pkg sample v1 --out "$ROOT/R017/delivery/v1" --branch experiment
  bin/lca-check --hygiene "$ROOT/R017/delivery/v1" --registry "$RUN_PROJECTS/sample/enterprise/evidence-registry.json"
)
```

## 4. 外部 Method 接入边界：`Biaoo/b3ae-pcf-harness`

只读核实固定版本 `0a977bf50d06a2faf6dacc83a856af7fe97ceade`（未修改、未复制私有源码、本轮不启动）：

| 维度 | 实测情况与接入边界 |
|---|---|
| **入口与依赖** | `b3ae-run` 四互斥模式（实验仅启用 `enterprise_onboarding` + `product_modeling`，**禁用**其内置 `blind_judge` 与 `coach_distill`）；确定性脚本 `doctor.py`、`validate_workspace.py`、`build_and_run.py`、`qa_gate.py`、`apply_patch.py`；依赖 Python ≥ 3.12、Node 24、`@tiangong-lca/cli` 0.4.6 + 本地引擎、可选 `@tiangong-lca/pcr` 0.4.16 及 7 个项目 Skill + 16 个外部 Skill（含 `tiangong-kb-*` 与 Brave 检索）及本地 `proxies/`。 |
| **可映射输出** | `runs/run-*/<scenario>/native/{prepared,result}.json` + `lcia.json` → `lca-delivery-pkg/1` 模型三件套；`evidence-index.yaml`（含 7 项权利与 `external_upload_allowed`）→ `enterprise/evidence-registry.json`；`result-card.json`/`params.yaml` → 公共说明；`runs/events.jsonl` 留研究侧。 |
| **不可映射与对照分界** | 其 `characterized_factor` 节点用 CF=1 化石 CO₂ 仅表征气候变化，无法直接展开为 `EF3.1-25` 全多指标（须如实标明实际指标 `GWP100`）；草稿期跳过 TIDAS 发布编目校验；若保留其额外 KB 渠道、Brave 搜索、PCR 快照或本地 `proxies/`，须单列为**系统对照**，在共同任务上与 M0/M1 比较质量并单列多产品覆盖边界。 |
