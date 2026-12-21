# Method 承载与跨方法运行说明

本仓将**公共技术设施与数据前景出口（`infra/`）**与**各生产方法本体（`methods/<id>/`）**物理拆开。隔离由目录结构本身保证，不造通用 Harness，不改评价仓（`tiangong-lca-evaluation`）。

## 1. 四层分工与信息获取配给原则

| 层级 | 物理路径 / 来源 | 说明 |
|---|---|---|
| **公共技术设施** | 宿主 `tiangong-lca`（只读查库 + 本地求解）、`tiangong-ai`、Python/Node + [infra/common-capabilities.md](../infra/common-capabilities.md) | 所有 Method 共用同一本机二进制、本地引擎与只读权限 |
| **任务与数据前景** | 仓外 `_inputs/{task.md, t0/, t1/, t2/}` + `infra/acquisition-skills/` | 委托与公开材料逐字节一致；**信息获取 Skill 配给原则**：Method 自带信息获取 Skill 时用其自有方案（`use_default_acquisition_skills: false`），未自带时默认配给 `infra/acquisition-skills/` 5 个纯操作获取工具（跳过 `tests/`）；多智能体分工留待后续 |
| **Method 本体** | `methods/<id>/`（仅含该方法自身规则、领域 Skill、护栏与脚本） | 准备时整目录拷至仓外 `$ROOT/<run>/work/`；运行中自建脚本仅归该运行 |
| **操作者出口** | `infra/bin/{prepare_run.py,project.py,trace.py,lca-release,lca-check,env_run.py}` | 仅操作者执行；统一导出 `lca-delivery-pkg/1`（`--branch experiment`）交评价仓 |

注：`infra/bin/env_run.py` 的 `research` 与 `readonly` 为独立配置，绝不将 `.env`、会话或密钥拷入 `work/`；线上库无全局时间快照，须记录访问时间、UUID 与精确版本。

## 2. 全部 25 个 Skill 物理位置与归属（`skills-lock.json` 锁定 253 文件）

- **公共默认信息获取层（`infra/acquisition-skills/`，5 个，`tiangong-ai/agent-skills@bb83ba5b`）**：
  `academic-paper-download`（OA 论文下载）、`document-granular-decompose`（MinerU 解析，受 `UNSTRUCTURED_*` 与外传权利门控）、`figshare-data-download`（Figshare 下载）、`google-patents-fetch`（专利获取）、`web-resource-acquire`（网页/EPD/附件采集）。均为纯操作工具，M0 与 M1 默认共享。
- **M1 领域方法层（`methods/tiangong-multiproduct/.agents/skills/`，17 个 + `scripts/` 15 文件，`tiangong-lca/agent-skills@a0537460`）**：
  - 检索与契约混合/规则型：`lca-sci-search`、`flow-hybrid-search`、`process-hybrid-search`、`lifecyclemodel-hybrid-search`、`tidas-contract-context`、`process-scope-statistics`、`tiangong-lca-remote-ops`、`tidas-data-import`、`tidas-bilingual-transcreation`（底层 `tiangong-lca`/`tiangong-ai` CLI 对所有 Method 共享，筛选提示与写路由归 M1）。
  - 建模与审查领域方法：`process-automated-builder`、`lifecyclemodel-automated-builder`、`lifecyclemodel-resulting-process-builder`、`source-evidence-dataset-development`、`flow-governance-review`、`lifecycleinventory-review`、`process-dedup-review`、`current-account-dataset-review`。
- **M1 本仓多产品方法（`methods/tiangong-multiproduct/skills/`，3 个）**：
  `lca-production`、`lca-production-review`、`lca-production-release`（配合同目录 `AGENTS.md`、`docs/`、`.control/`、`bin/{gate,persist}.py`）。

## 3. 原生实操命令（操作者 vs 生产 Agent）

```sh
# 【操作者】1. 仓外一次准备工作区（拒绝覆盖与仓内路径）
python3 infra/bin/prepare_run.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017"
python3 infra/bin/prepare_run.py --method tiangong-multiproduct \
  --run-id R042 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R042"

# 【操作者】2. 初始化独立项目根（M0 用 $ROOT/R017/record/projects；M1 用 $ROOT/R042/work/projects）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/project.py init sample "$(head -n 1 "$INPUT/task.md")"
  python3 infra/bin/project.py add sample a "产品 A 交付" --delivery candidate
  python3 infra/bin/project.py add sample assets "自建资产历史归档" --delivery report
)
```

- **【生产 Agent】首轮 `t0`**：用全新顶层原生会话分别只打开 `$ROOT/R017/work` 与 `$ROOT/R042/work`，发相同业务委托：`请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。`

```sh
# 【操作者】3. 续做加料（直接增量复制）、同步自建资产并捕获/回查轨迹
cp -R "$INPUT/t1_product_b" "$ROOT/R017/work/inputs/t1"
python3 infra/bin/prepare_run.py --sync-assets "$ROOT/R017" sample
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/trace.py capture sample t0 --host agy --thread "$MAIN_ID" --task a --task assets
  python3 infra/bin/trace.py verify sample
  python3 infra/bin/trace.py show sample t0 runs/assets/work/scripts/split.py
)

# 【操作者】4. 中性冻结与导出（plan 中 assets.role="history"、timeline=[] 并声明 timeline_limitation）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  infra/bin/lca-release inventory sample
  infra/bin/lca-release check sample "$PLAN"
  RELEASE_SHA=$(infra/bin/lca-release freeze sample v1 "$PLAN" --owner "$OWNER" | python3 -c 'import json,sys; print(json.load(sys.stdin))')
  infra/bin/lca-release verify sample v1 "$RELEASE_SHA"
  infra/bin/lca-release export-pkg sample v1 --out "$ROOT/R017/delivery/v1" --branch experiment
  infra/bin/lca-check --hygiene "$ROOT/R017/delivery/v1" --registry "$RUN_PROJECTS/sample/enterprise/evidence-registry.json"
)
```

## 4. 外部 Method 接入边界：`Biaoo/b3ae-pcf-harness`

只读核实固定版本 `0a977bf50d06a2faf6dacc83a856af7fe97ceade`（不复制私有源码、本轮不启动）：
- **运行方式**：在仓外 `$ROOT/R088/work/` 放其固定版本独立仓 + 同一份 `task.md` / `inputs/`；仅启用 `enterprise_onboarding` + `product_modeling`（禁用内置 `blind_judge` 与 `coach_distill`）；依赖 Python ≥ 3.12、Node 24、`@tiangong-lca/cli` 0.4.6 + 本地引擎及可选 `@tiangong-lca/pcr` 0.4.16。
- **格式搬运**：`runs/run-*/<scenario>/native/{prepared,result}.json` + `lcia.json` → `lca-delivery-pkg/1` 模型三件套；`evidence-index.yaml`（7 项权利与 `external_upload_allowed`）→ `evidence-registry.json`；`runs/events.jsonl` 留研究侧。
- **不可映射与对照分界**：其 `characterized_factor` 简化叶子仅表征气候变化，无法展开为 `EF3.1-25`（须如实标明 `GWP100`）；草稿期跳过 TIDAS 发布编目校验；若保留其额外 `tiangong-kb-*`、Brave 检索、PCR 与本地 `proxies/`，单列为**系统对照**，共同任务上比质量并单列多产品覆盖边界。
