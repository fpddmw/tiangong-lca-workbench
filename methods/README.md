# Method 承载与跨方法运行说明

本仓将**公共技术设施与数据前景出口（`infra/`）**与**各生产方法本体（`methods/<id>/`）**物理拆开。隔离由目录结构本身保证，不造通用 Harness，不改评价仓（`tiangong-lca-evaluation`）。

## 1. 四层分工与信息获取配给原则

| 层级 | 物理路径 / 来源 | 说明 |
|---|---|---|
| **公共技术设施** | 宿主 `tiangong-lca`（只读查库 + 本地求解）、`tiangong-ai`、Python/Node + [infra/common-capabilities.md](../infra/common-capabilities.md) | 所有 Method 共用同一本机二进制、本地引擎与只读权限 |
| **任务与数据前景** | 仓外 `_inputs/{task.md, public/}` + `infra/acquisition-skills/` | 同一企业级多产品委托与公开材料逐字节一致；**信息获取 Skill 配给原则**：Method 自带信息获取方案时设为 `use_default_acquisition_skills: false`，否则默认配给 `infra/acquisition-skills/` 5 个纯操作获取工具（跳过 `tests/`） |
| **Method 本体** | `methods/<id>/`（仅含该方法自身规则、领域 Skill、护栏与脚本） | 准备时整目录拷至仓外 `$ROOT/<run>/work/`；运行中自建脚本仅归该运行 |
| **操作者出口** | `infra/bin/{prepare_run.py,project.py,trace.py,lca-release,lca-check,env_run.py}` | 仅操作者执行；统一导出 `lca-delivery-pkg/1`（`--branch experiment`）交评价仓 |

注：`infra/bin/env_run.py` 的 `research` 与 `readonly` 为独立配置，绝不将 `.env`、会话或密钥拷入 `work/`；线上库无全局时间快照，须记录访问时间、UUID 与精确版本。当前仅 M1（`tiangong-multiproduct`）开启 `mount_operator_bin: true`（在 `work/bin/` 下提供唯一薄入口 `lca-work`，内部模块隔离在 `work/bin/_lib/`，不包含外部运维脚本 `trace.py` / `check_skill_lock.py`）；其余 5 个 Method 工作区内仅提供 `common-capabilities.md` 与 `tiangong-lca` CLI，操作者在运行外统一调用 `infra/bin/` 归档与导出。

## 2. 实验协议与外部干预边界

为确保跨 Method 对比的因果归因干净，将两类运行显式分开（沿用既有 `record/run.json["info_boundary"]`、`record/human_log.jsonl`、原生会话轨迹与评测仓 Layer 3 `runs.json` / `bench` 登记，不新增表单字段；常驻主管理细则见 [常驻主管理宪章](../docs/production-control.md)）：

1. **协议 A · 跨 Method 公平主实验（零外部科学引导）**：
   - **Round 1（冷启动）**：全部 6 个 Method 接收逐字节一致的极简 `task.md` 与 `inputs/`；**`products.csv` 仅在跨 Method 公平主实验需要同口径对齐题面时作为中立公开产品目录外给**（不附分层或建模提示）。人类与外部常驻主管理严守 `new_info_provided: false`（不注入外部科学线索、不替被测 Method 拆分任务、不点名代理清单、不代做科学审稿或代改数据），但仍核查运维环境、被测 Method 自身阶段规划/自检与归档交付是否落地。
   - **Round 2（可选，标准化外部盲评反馈）**：将 `tiangong-lca-evaluation` 产出的独立盲评报告与 `remediation_backlog.json` 原样递回给各 Method，仅附中立指令由各 Method 自主决定修订。
   - 凡发生在被测 Method 会话内部的任务拆分、子代理协作与自质疑，其成本、轨迹与成败全部归属该 Method 自身。
2. **协议 B · 常态生产 / 定向联合研制（默认常驻 HITL）**：
   - **不从外部预塞死表 `products.csv`**；先由执行会话调研企业公开资料起草产品谱系、代表件与分层建议，再经 `enterprise/questions.md` 与常驻主管理及人类共议定案。
   - 允许人类与常驻主管理按三段自然节奏实质核查底座、提出具体整改批次、阶段检查与定向引导，用于高质量企业数据集打磨、动态最佳可得证据（BAE）与天工公共库候选建设，以及“外部介入在哪些节点产生认识增量”的专项研究。
   - 实验记录中须与协议 A 显式分列，不混充零外部引导的 Method 自主表现；实际发生的科学层面介入保留原始对话并在 `record/human_log.jsonl` 如实记账。
3. **适配公平性与不兜底原则**：全部 6 个已就绪方法须在正式企业外跑通适配与合成冒烟，避免冤枉工具门槛；正式运行中不预设失败，也不由外部兜底代工。

## 3. 已就绪 Method 矩阵（全部 6 个）

下表说明各方法提供了什么与可核查问题（不预设优劣，不作为 B³AE 评分项）。参见[研究立意](../README.md#研究立意)。

| Method ID | 来源 / 许可 | 方法定位与自带能力 | 中性 `infra/` 支撑（补缺能力） | 可从产物与工作记录核查的问题 |
|---|---|---|---|---|
| `generic-native` | 本仓原生基线（M0） | 公共基础设施条件下通用 Agent 自主开展研究的能力（已配齐 5 个获取工具与天工操作说明；非脱离公共条件的裸模型上限） | 5 个默认获取工具 + `common-capabilities.md` + `tiangong-lca` | 无额外领域脚手架时的自发建模结构、查库深度与缺口处理 |
| `tiangong-multiproduct` | 主线多产品方法（M1） | 运行区可见 19 个 Skill（10 个精选天工上游 + 4 个本地多产品决策/工作流 + 5 个默认获取）及唯一薄入口 `bin/lca-work` + `_lib/`（源码仓与 `skills-lock.json` 原样保留全部 17 个上游 Skill） | 5 个默认获取工具 + 统一 `tiangong-lca` 离线求解 | 企业多产品工作流、分层交付、干净上下文挑刺、共享事实与跨轮版本演化 |
| `sdai-lca-skills` | `SDAI-institute/LCA-Skills@f2ee22a9`（MIT） | 28 个原版 `lca-*` 规范 Skill + 9 个只读审查员 + 原生工作流脚本 | 5 个默认获取工具 + `tiangong_bridge.py` 25 轴实算与模板回填 | 多阶段文档契约与 9 角色只读审查对结论稳健性的影响 |
| `parakeet-bom` | `amazon-science/carbon-assessment-with-ml@45b912a9`（Apache-2.0） | 原版 3 段提示词（清洗 / 参考品 / 最优因子）与扁平 BOM 语义链接 | 5 个默认获取工具 + `bom_linker.py` / `bom_to_tidas.py` 25 轴求解 | 扁平 BOM 召回-重排精度、共享上游聚合与建模边界偏差 |
| `ai-agents-for-lca` | `iamZhihanZhang/AI-Agents-for-LCA@c14e3a69`（BSD-3-Clause + 非商用研究 SPDX） | 双代理对抗自博弈（`LCAAgent` 规划/只读评审 vs 隔离 `StakeholderAgent` 填数） | 5 个默认获取工具 + 原生多模态读写 + `inventory_to_tidas.py` 求解 | 跨轮 `schema`/`critique` 收敛曲线、信息隔离与对抗纠错效果 |
| `lciminer` | `Wang-Yulong-XMU/LCIMiner@fa216650`（未附显式 LICENSE，**洁净室重实现**） | 五阶段多模态提取、三轴审计再生循环（数值/逻辑/结构）与归零反思（`"0"`）门控 | 5 个默认获取工具 + `pdf_page_helper.py` 回退 + `lci_to_tidas.py` 求解 | 页面筛选降噪率、三轴反馈重提次数及反思归零门控真实性 |

- **团队内部平行探索**：`Biaoo/b3ae-pcf-harness@0a977bf50d06a2faf6dacc83a856af7fe97ceade` 属于**团队内部平行探索，后续与主线 `tiangong-multiproduct` 融合**（不作为外部竞争对手或稻草人基线；其既有本地模型三件套、权利表等格式可在融合时直接对齐 `lca-delivery-pkg/1`）。

### 外部 4 个 Method 验证现状与保留/适配边界

- **工程接入与合成计算已验证**：4 个外部方法均已跑通隔离工作区准备、适配/编译脚本、合成数据 25 轴计算与统一 `lca-delivery-pkg/1` 导出。
- **原方法核心机制尚待真实 Agent 运行验证**：`sdai-lca-skills` 完整 7 阶段与 9 专家审查；`parakeet-bom` 真实公开库检索与三段重排；`ai-agents-for-lca` 真实双角色多轮对抗自博弈；`lciminer` 真实 PDF 多模态抽取、三重审计与反思归零。

| 外部 Method | 保留的上游核心 | 天工 / 企业适配层 |
|---|---|---|
| `sdai-lca-skills` | 28 个原版 `lca-*` 规范 Skill、9 个只读审查员与阶段工作流脚本 | `tiangong_bridge.py` 25 轴实算、模板回填与工作区隔离 |
| `parakeet-bom` | 原版 3 段提示词与扁平 BOM 语义链接流程 | `bom_linker.py` / `bom_to_tidas.py` 桥接天工库与 25 轴求解 |
| `ai-agents-for-lca` | 双代理隔离对抗自博弈（`LCAAgent` vs `StakeholderAgent`） | 原生多模态读写与 `inventory_to_tidas.py` 求解导出 |
| `lciminer` | 五阶段多模态提取、三轴审计循环与 `"0"` 归零反思（洁净室重实现） | `pdf_page_helper.py` 页面渲染回退与 `lci_to_tidas.py` 求解 |

## 4. 全部 22 个锁定上游 Skill 与 4 个本仓 M1 Skill 物理位置（`skills-lock.json` 锁定 253 文件）

- **公共默认信息获取层（`infra/acquisition-skills/`，5 个，`tiangong-ai/agent-skills@50468ea4`）**：
  `academic-paper-download`、`document-granular-decompose`（MinerU，受 `UNSTRUCTURED_*` 与外传权利门控）、`figshare-data-download`、`google-patents-fetch`、`web-resource-acquire`。6 个 Method 均默认共享（`use_default_acquisition_skills: true`）。
- **M1 领域方法与多产品层（`methods/tiangong-multiproduct/.agents/skills/`）**：
  - 17 个锁定上游 Skill + `scripts/` 15 文件（`tiangong-lca/agent-skills@743b4d0d`）：
    - 默认挂载至 `work/.agents/skills/`（10 个本地检索/建模/验证）：`lca-sci-search`、`flow-hybrid-search`、`process-hybrid-search`、`lifecyclemodel-hybrid-search`、`tidas-contract-context`、`process-automated-builder`、`lifecyclemodel-automated-builder`、`lifecyclemodel-resulting-process-builder`、`lifecycleinventory-review`、`tidas-bilingual-transcreation`。
    - 仅留源码仓（通过 `method.json["exclude_upstream_skills"]` 在 `work/` 隐藏 7 个平台审稿/远端入库/Foundry 编排类噪音 Skill，源码仓与 `skills-lock.json` 原封不动）：`current-account-dataset-review`、`flow-governance-review`、`process-dedup-review`、`process-scope-statistics`、`tiangong-lca-remote-ops`、`tidas-data-import`、`source-evidence-dataset-development`。
  - 4 个本仓 M1 核心 Skill（已统一迁入 `.agents/skills/`，宿主原生自动发现，各自 `references/` 自包含）：`lca-production`、`lca-modeling-decisions`、`lca-production-review`、`lca-production-release`；配合同目录 `AGENTS.md`、`.control/` 与统一薄入口 `bin/lca-work`（内部模块位于 `bin/_lib/`）。

注：各外部 Method 自带技能独立存放于对应 `methods/<id>/.agents/skills/`，不计入上述 22 个锁定上游 Skill 与 4 个本仓 M1 Skill。

## 5. 正式实验与常驻主管理操作者说明

按“准备 → 初始化 → 原生会话（按需记 `human_log`）→ 自动归档捕获 → 冻结导出”执行（不手动罗列运行中动态创建的子任务）。常态生产（`--protocol protocol-b`）的常驻主管理三段节奏、切会话 5 问核对与双出口分发详见 [常驻主管理宪章](../docs/production-control.md)；跨 Method 公平主实验（`--protocol protocol-a`）仅在需要同口径对齐产品目录时外给中立 `products.csv`，并严守 `new_info_provided: false`：

```sh
# 1. 准备工作区（自动初始化 mode 0600 的 record/human_log.jsonl 与 record/run.json["info_boundary"]）
python3 infra/bin/prepare_run.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017" \
  --protocol protocol-a --model "<host-model>" --reasoning-effort "<effort>" --network-mode open-web
# 其余方法替换 --method：tiangong-multiproduct | sdai-lca-skills | parakeet-bom | ai-agents-for-lca | lciminer
# 注：--protocol / --model / --reasoning-effort / --network-mode 均仅记入仓外 record/run.json["info_boundary"]，不侵入 work/ 或任何 Method 本体

# 2. 初始化独立项目根
#    - M1 (`work_projects`): RUN_PROJECTS="$ROOT/<run>/work/projects"（M1 会在其中建任务，另加 assets 存档额外脚本）
#    - 其余 5 法 (`operator_record`): RUN_PROJECTS="$ROOT/<run>/record/projects"（只需建 main 任务承接同步产物与模型）
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/project.py init enterprise "$(head -n 1 "$INPUT/task.md")"
  python3 infra/bin/project.py add enterprise main "企业级多产品交付" --delivery candidate
  # 若为 M1 可额外建 assets 任务存档 work/ 中非项目区脚本：
  # python3 infra/bin/project.py add enterprise assets "自建资产历史归档" --delivery report
)
```

- **启动原生会话**：用全新顶层会话只打开 `$ROOT/<run>/work`，发送同一委托：`请按 task.md 和 inputs/ 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。`

```sh
# 3. 记录人类交互（可选，按实际发生）、同步自建资产并捕获全部任务/子会话
python3 infra/bin/prepare_run.py --log-human "$ROOT/R017" \
  --turn 0 --kind goal_setting --minutes 2.5 --summary "下发企业级多产品初始委托"
# 其余 5 法用 --assets-task main 同步 work/ 到 main 任务（在 plan.json["expected_models"] 显式指明模型目录）；
# M1 同步额外仓外脚本到默认 --assets-task assets：
python3 infra/bin/prepare_run.py --sync-assets "$ROOT/R017" enterprise --assets-task main
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 infra/bin/trace.py capture enterprise s0 --host <codex|agy> --thread "$MAIN_ID" --all-tasks --auto-children
  python3 infra/bin/trace.py verify enterprise
)

# 4. 冻结并导出统一交付包（experiment 分支），交评测仓 Layer 2 盲评 + Layer 3 B³AE 基准
(
  set -eu; export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  infra/bin/lca-release inventory enterprise
  infra/bin/lca-release check enterprise "$PLAN"
  RELEASE_SHA=$(infra/bin/lca-release freeze enterprise v1 "$PLAN" --owner "$OWNER" | python3 -c 'import json,sys; print(json.load(sys.stdin))')
  infra/bin/lca-release verify enterprise v1 "$RELEASE_SHA"
  infra/bin/lca-release export-pkg enterprise v1 --out "$ROOT/R017/delivery/v1" --branch experiment
  infra/bin/lca-check --hygiene "$ROOT/R017/delivery/v1" --registry "$RUN_PROJECTS/enterprise/enterprise/evidence-registry.json"
)
# 5. 送评测仓（只读）：
#    - Layer 2 单交付盲评：bin/lca-eval intake --dir "$ROOT/R017/delivery/v1" --study <study_id>
#    - Layer 3 B³AE 跨方法基准：将 $ROOT/R017/delivery/v1 与 record/{run.json,human_log.jsonl} 只读传入 evaluation.benchmark.views 与 bin/lca-eval bench
```

- **`plan.timeline` 与评价仓 `history/events.jsonl`**：
  - 填真实快照标签（如 `"timeline": ["s0"]`）→ `export-pkg` 自动产出脱敏 `history/events.jsonl` 与 `raw_session_sha256`，可直接送 `tiangong-lca-evaluation` 供第 3 册 `decisions.json` 与 `--human` 回溯（评价仓内部已将 `history` 与六大方面初评隔离）；
  - 仅做纯盲数据初评不需要会话时，可填 `"timeline": []`（或在评价仓传 `--no-history`）。

### 当前留存边界说明

- 不捕获宿主内部未公开的 `thinking` / 推理草稿。
- 不保存未截断的完整工具载荷与超长 `stdout`（仅保留脱敏摘要与哈希）。
- 两次检查点（`capture`）之间被覆盖或删除的中间文件版本无法事后恢复。
- 缺少宿主 `parent_thread_id` / 调用链关联的独立旁路会话不会被自动并入。
