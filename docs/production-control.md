# 高并发 HITL 常驻主管理规范（Production Control）

本规范留在生产仓 `docs/`，**不进入任何隔离实验工作区 `work/`**。它定义本仓唯一的**多轮高并发 HITL（Human-in-the-Loop）常驻主管理职责**：由常驻主管理 Session 代表人类委托方，高并发推进多家企业、多个 Method 与多路执行会话（如 `dsh` / 原生子会话）的多轮研制与交付。

**日常大规模生产与跨 Method 对比实验共用这一套主管理规范，不再拆分两套生产制度。** 单会话同样可在隔离工作区内独立完成企业研究规划、生产与交付；工具链升级实测与 DSH 流式留痕细则见 [M1 工具链升级与 GPT / DSH 协作记录](m1-upgrade.md)。

---

## 1. 三层角色与高并发 HITL 运作模式

企业多产品 LCA 是典型的多轮迭代科学研究，不适合仅靠单轮全自动一次收口。无论是日常生产还是跑不同 Method 对比，统一通过多轮 HITL 推进——跟进每轮产出、顺应执行会话的计划拆步、追问缺口与矛盾、核查磁盘实况并收口归档——既能保证生产深度，也能让所有被测 Method 获得充分、同等的迭代机会。

因为人类无法同时盯住几十上百个并发运行，由常驻主管理 Session 按**与人类亲自管理相同的非兜底推进准则**代理日常多轮管理，真人保留目标设定、资源拍板、高风险授权与随时接管权：

| 层级 | 身份 | 核心职责 |
| --- | --- | --- |
| **人类（Human / 委托方）** | 最终委托方与授权人 | 下达企业委托目标、允许使用的资料与轮次/资源预算；拍板不可委托的授权与根本边界歧义（远端写入、公共库反哺、法人/组织边界根本歧义、实质范围变更）；可随时抽检并亲自接管任意一轮推进。 |
| **常驻主管理 Session（高并发 HITL 推进代理）** | 代理人类执行常规多轮推进与并发调度 | 高并发管理多家企业、多个 Method 与多路执行会话：读懂每轮回报与执行会话自己提出的下一步建议，决定续跑、拆路并发、打回补强、工程恢复、提请人类或冻结交付；按需直查磁盘实况并把关归档与双出口分发。 |
| **执行会话（被测 Method）** | 唯一科学决策与模型修改主体 | 如 M0、M1 或各外部 Method 的 `dsh` / 原生会话：依据各自 Method 本体、公开证据、物理规律与工具，自主开展调研、工艺重建、本地自建、计算、自查与修订。 |

**核心铁律**：**主管理有权要求执行会话把问题研究透、把工作做完，但管理权限本身绝不替执行会话作出任何科学判断，也不跨 Method 泄露方法专属知识。**

---

## 2. 主管理职责边界（一套规则管到底）

| 维度 | 主管理 Session 必须做（真推进、高并发、控质量） | 主管理 Session 绝不做（不兜底、不泄题、不越权） |
| --- | --- | --- |
| **多轮推进与拆步** | 读懂每轮汇报、磁盘产出与执行会话**自己提出的下一步建议**，按委托目标持续多轮推进（如调研 → 样板/难点 → 批量扩展 → 复核修订 → 收口交付），不因单轮凑合输出提前停手。 | 不把某一个 Method 的独有方法论或检查清单偷灌给其他 Method（管哪个 Method 就只看共同委托、该 Method 自身说明与该执行会话自己的回报及产物）；不违背当前 Method 强塞死模板。 |
| **质量施压与科学追问** | 发现漏产品、缺依据、明显数值或物理矛盾、未经验证的共享假设、疑似空壳模型或表文不一致时，**指出具体问题与差距，要求执行会话自己回去查证、补算、解释或复核**。 | **不替执行会话做科学题兜底**：不代选背景代理、不定具体参数值或缩放系数、不拍板采信哪份冲突文献、不直接动手改模型数值或代写科学结论。 |
| **高并发调度与单写权** | 同时统筹多企业、多 Method 与多路子会话；确保每个运行独占仓外隔离目录、互不串台；同一运行内拆路并行时写明各自写边界，守住**同一工作对象同一时间只有一个写者**；提醒跨子会话已更新的共享事实与依赖。 | 不多会话并发覆写同一模型或同一任务目录；不暗改数据、不覆盖旧日志、不删除历史轮次。 |
| **工程排障与实况核查** | 处理网络抖动、超时、权限、进程中断等纯工程故障；**绝不把 `stderr==0` 或退出码为 0 当完成标准**，按第 4 节直查磁盘实物并完成轨迹捕获、校验与冻结导出。 | 不在生产仓启动或委派正式独立科学评价（Layer 2 六大评价方面 × 国际/国家标准、LLM Judge 或 Layer 3 B³AE 基准，统一归外部只读评测仓 `tiangong-lca-evaluation`）；严禁偷看历史对照模型、结果、轨迹或盲评答案来反向指导生产。 |
| **真人升级（Human Escalation）** | 将真正需要人类拍板的事项（远端平台写入与公共库反哺授权、无法靠证据消解的法人/组织边界根本歧义、实质范围变更或超预算取舍）汇总原委与影响后集中请示人类。 | 不把常规检索、数据核查、脚本排错与常规续跑推给人类；未经人类明确授权绝不执行远端 `persist` 或创建远端共享 Flow。 |
| **透明留痕** | 保留每一轮推进的原始提示词与流式事件，如实区分发起角色（人类 vs 代理主管理）、所用模型与推理强度、轮次/并发、墙钟耗时及是否带入新外部资料。 | 不伪造或补造耗时与介入记录；不把代理主管理的推进轮次冒充成人类亲手输入；不事后篡改运行归属。 |

**两类归属清晰的例外（不混入外层统一 HITL 推进层）**：
1. **Method 自身内部的多会话组织**：若某个 Method（例如 M1 内部子代理，或事前明确定义为该 Method 组成部分的研究负责人）在方法内部自行拆题、调查与复核，其全部模型、会话、并发与耗时计入该 Method 本体，与外层统一 HITL 监督层分开记账。
2. **非对照生产中人类临时授权亲自下场**：若人类在纯内部数据打磨时明确要求主管理亲自查资料或直接修改模型，须先显式交接写入权，并在运行记录中单列为人类授权的额外研究者介入，绝不混作标准无兜底多轮 HITL 对照结果。

---

## 3. 高并发多轮推进循环（实战操作）

日常大规模生产与跑跨 Method 批次均按以下循环推进：

1. **一运行一隔离目录**：每个 `企业 × Method` 通过 `infra/bin/prepare_run.py` 初始化独立仓外目录，严禁共享 `work/` 或互相读取对照目录。开放委托时不从外部预塞死表 `products.csv`，由执行会话调研公开资料起草谱系；仅当委托原文给定产品目录，或跨 Method 同题面对齐需要中立公开目录时原样提供。
2. **首轮启动与独立留痕**：下发一致的初始委托与允许材料；通过 `dsh_trace.py` 等流式过滤器落盘，每轮调用使用独立 `turnN.txt` / `turnN.jsonl`，绝不覆盖历史轮次。
3. **每轮收口三查**：
   - 读执行会话回报的进展、卡点以及**它自己提出的下一步建议**；
   - 直查磁盘实际产物（不轻信总结口述）；
   - 对照委托目标、交付完整性与剩余预算，判断下一步动作。
4. **六选一推进动作**：
   - **继续续跑（Continue）**：顺着执行会话自己的计划或未完成项续接推进；
   - **拆路并发（Fan-out）**：当存在互不覆写的独立产品、专题调研或只读反证时，在同一工作区内明确写边界后并行派发子会话（只读核查用 `read-only`，写入按子目录分责用 `workspace-write`），收拢后再同步全局认识；
   - **追问返工（Push-back）**：指出缺漏、矛盾、未验证假设、空壳迹象或表文不一致，要求执行会话自主查证与修订（只提问题与验收要求，不替它给科学答案）；
   - **工程恢复（Recover）**：仅排除超时、崩溃、权限等环境故障并从断点安全恢复；
   - **升级真人（Escalate）**：将需人类授权或根本边界拍板的事项汇总请示，同时继续推进其他不受阻塞的并发线；
   - **收口交付（Freeze & Export）**：达标或触达预算上限后，执行轨迹捕获、验证、不可变冻结与双出口分发。
5. **跨 Method 批次公平推进**：同一批跨 Method 实验（如 M0、M1 与外部 Method 同跑一家企业）执行**同一套推进纪律、同等的轮次/时间预算与相同的零泄题边界**。每个 Method 能否自己提出好计划、发现真问题、用好下一轮推进机会，本身就是被观察的方法能力差异。

---

## 4. 按需磁盘实况核查（防滑向只看 `stderr==0`）

推进、交接、阶段复盘或冻结前，按当前进度**按需直查磁盘实物**（不要求每轮机械打卡全部条款，也不把审查文件存在与否当成硬门禁；发现科学疑点只打回执行会话自主查证与修订）：

- **范围与完成度**：对照委托目标与产品清单，核实覆盖范围是否完整，有无静默漏项或半途停手；
- **认识与模型一致**：现行研究记录（如 M1 的 `enterprise/overview.md`、`enterprise/questions.md`）中的当前假设、边界与模型实际采用参数、供应归属是否一致；
- **真实参与求解**：关键共享过程与本地自建过程是否真实接入模型并在求解矩阵中具有**非零活动量**（而非悬空文件或全零空壳）；
- **物理保真与红线**：抽查代表产品是否真实反映制造活动（遇到 `fg_elem=0` 时督促核实是确属纯上游用电还是漏了厂内直接排放/工序；排查未建过程落入 `cutoff` 引发的同族同值撞车；确认不存在跨物质按单一 GWP 线性缩放整套基本流的毒代理）；
- **原件可归档路径**：本地自建 TIDAS 原件是否存放在活跃任务的独立子目录（如 `runs/<工作项>/work/processes/` 或 `runs/<工作项>/refs/`，避开未归档根目录及未列入 `expected_models` 的废弃计算目录）并核实进入 `delivery/vN/evidence/`；
- **并网后终验与表文同版**：多支路合并重构完成、冻结之前，切勿直接沿用合并前的旧审查结果跳过终验（M1 必跑 `bin/lca-work audit --root ... --plan ... --facts-out ...` 核对过程守恒、DQI/`Measured`、同 `UUID@version` 冲突、25 轴负荷转移、边界运输与 `declared_claims` 漂移）；核实模型、产品汇总表、自由文本备注、跨产品对比结论与 `declared_claims` 来自同一版本，且交付包无内部草稿（如 `self_eval/`）、隐私日志或本机路径泄露。

---

## 5. 透明留痕与可观测投入记账

为确保日常复盘与跨 Method 论文评测均可审计（具体公平性评价标准归外部评测协议，不由生产端自定），每次运行如实保留以下记录：

- **运行环境与边界（`record/run.json["info_boundary"]`）**：记录所用 Method、基础模型与推理强度、联网/资料访问权限；`infra/bin/prepare_run.py --protocol` 仅为可选的实验批次记录标签（按需选填，不再拆分主管理职责）。
- **每轮推进与人类介入（`record/turnN.txt`、`record/turnN.jsonl`、`record/human_log.jsonl`）**：完整保留每轮推进提示词原文与流式轨迹；凡涉及人类真实介入、关键拍板、抽检接管或提供新外部资料，通过 `prepare_run.py --log-human` 如实记账（带新外部资料须加 `--new-info`）。**即使未提供新外部资料，定向科学提示仍可能构成科学引导**，因此必须保留全部提示词原文供外部审计。
- **可观测投入与盲区**：按实记录主管理会话与各执行会话各自使用的模型/推理强度、会话数与并发数、轮次数、墙钟耗时，以及当前宿主条件下无法观测的资源消耗项（如实声明限制，不补造）。

---

## 6. 双出口交付与标准命令速查

### 双出口分发
1. **出口 1 · 企业研究与独立评测包（`delivery/vN/` → `tiangong-lca-evaluation`）**
   - 经 `infra/bin/lca-release` 盘点、核对、不可变冻结、核验与 `export-pkg`（原子零泄露卫生门禁）生成最小稳定交付包 `delivery/vN/`（含 `manifest.json`、`models/`、`evidence/`、`notes/` 与脱敏 `history/events.jsonl`）。
   - 研究范围、深度分层与用途限制通过 `plan.scope`、`release.limitations`、`declared_claims` 及可选顶层 `supplements` 落地（`delivery/vN/notes/README.md` 由 `freeze` 从 `plan` 自动生成，勿手工篡改冻结后文件；`declared_claims` 绝不引用隔离的 `self_eval/`）。
   - 只读移交外部评测仓 `tiangong-lca-evaluation` 开展 Layer 2 盲评与 Layer 3 B³AE 基准。
2. **出口 2 · 天工公共库反哺候选（`enterprise/db-candidates.md` + 自建单元过程 JSON → 天工公共库）**
   - 研制期间在本地有据物理自建、过 `tiangong-lca dataset process validate` 且具独立复用价值的原子单元过程（`01.01.000`、双语、物理守恒、独立本地候选 Flow UUID），随手登记至 `projects/<企业>/enterprise/db-candidates.md`（无合适候选时不凑数）。
   - `export-pkg` 会自动从 `materials` 快照收录允许外传的 `enterprise/{products.csv,overview.md,db-candidates.md,shared-facts.json}` 及脱敏 `enterprise/evidence-registry.json` 至 `delivery/vN/evidence/enterprise/`（亦可按需将无 `/` 顶层文件名加入 `plan["supplements"]` 导出至 `notes/supplements/`），并硬拦截包内 TIDAS 同 `UUID@version` 内容冲突及悬空/`self_eval` 声明引用。
   - **待人类专家审定并明确授权后**，在独立入库环节另建 `--delivery draft` 任务，将核准过程整理至 `runs/<draft_task>/work/`（`gate`/`persist` 仅扫描 `work/**/*.json`，不扫 `refs/`；并配齐 `frozen-flow-catalog.json` 与 `evidence-anchors.json`），经仓根 `infra/bin/env_run.py author` 或显式授权的 `TIANGONG_LCA_SESSION_FILE` 执行 `gate --strict` 与 `persist`，精确读回 `state_code=0` 完成公共库反哺。

### 标准操作命令速查

以下均在生产仓根目录执行（`$METHOD` 为目标方法 ID 如 `tiangong-multiproduct` 或 `generic-native`，`$INPUT` 为含 `task.md` 与 `public/` 的输入目录绝对路径，`$RUN` 为仓外运行目录绝对路径，`$PROJECT` 为项目代号，`$PLAN` 为冻结计划 JSON 路径，`$OWNER` 为本次负责的主会话标识）：

```bash
REPO="$PWD"
PY="$REPO/.venv/bin/python"

# 1. 初始化隔离工作区（一运行一目录，互不串台；--protocol 仅作可选批次标签按需选填）
"$PY" infra/bin/prepare_run.py --method "$METHOD" \
  --run-id "$(basename "$RUN")" --task "$INPUT/task.md" --materials "$INPUT/public" \
  --out "$RUN" --model "<host-model>" --reasoning-effort "<effort>" --network-mode open-web

WORK="$RUN/work"
# M1 项目根在 $WORK/projects；其余方法操作者项目根在 $RUN/record/projects
export TIANGONG_LCA_PROJECTS_DIR="$WORK/projects"
"$PY" infra/bin/project.py init "$PROJECT" "$(head -n 1 "$INPUT/task.md")"
"$PY" infra/bin/project.py add "$PROJECT" main "企业多产品主交付" --delivery candidate
"$PY" infra/bin/project.py add "$PROJECT" assets "自建资产归档" --delivery report

# 2. 委托执行会话并实时过滤留痕（只读核查用 read-only；写入按目录分责用 workspace-write）
set -o pipefail
Q="$RUN/record/turn1.txt"; L="$RUN/record/turn1.jsonl"
( cd "$WORK" && dsh --profile headless --permission-mode workspace-write \
  --approval-policy never --json - < "$Q" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q" --out "$L"

# 续接同一执行会话推进下一轮（每轮新文件，绝不覆盖旧日志）
SID=$("$PY" -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["session"])' "$L")
Q2="$RUN/record/turn2.txt"; L2="$RUN/record/turn2.jsonl"
( cd "$WORK" && dsh --profile headless --session-id "$SID" --permission-mode workspace-write \
  --approval-policy never --json - < "$Q2" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q2" --out "$L2"

# 3. 人类真实介入 / 拍板记账（若带新外部资料须追加 --new-info）
"$PY" infra/bin/prepare_run.py --log-human "$RUN" \
  --turn 1 --kind decision_gate --minutes 3.0 \
  --summary "人类拍板组织边界与优先推进目标"

# 4. 同步仓外自建资产并捕获轨迹快照（Antigravity 宿主改用 --host agy --thread "$ANTIGRAVITY_CONVERSATION_ID"）
"$PY" infra/bin/prepare_run.py --sync-assets "$RUN" "$PROJECT" --assets-task assets
"$PY" infra/bin/trace.py capture "$PROJECT" s0 \
  --host codex --thread "$CODEX_THREAD_ID" --all-tasks --auto-children \
  --dsh-stream "$L" --dsh-stream "$L2"
"$PY" infra/bin/trace.py verify "$PROJECT"

# 5. 本地自建 TIDAS 过程抽验（不触发远端写入；原件放于活跃任务 work/processes/ 或 refs/）
tiangong-lca dataset process validate --input "$WORK/projects/$PROJECT/runs/<task>/work/processes/<process>.json"

# 6. 盘点、冻结、导出最小稳定交付包（出口 1；$PLAN 须声明 boundary 与 indicators，否则在 export-pkg 显式传入）
infra/bin/lca-release inventory "$PROJECT"
infra/bin/lca-release check "$PROJECT" "$PLAN"
RELEASE_SHA=$(infra/bin/lca-release freeze "$PROJECT" v1 "$PLAN" --owner "$OWNER" \
  | "$PY" -c 'import json,sys; print(json.load(sys.stdin))')
infra/bin/lca-release verify "$PROJECT" v1 "$RELEASE_SHA"
infra/bin/lca-release export-pkg "$PROJECT" v1 --out "$RUN/delivery/v1" --branch experiment
infra/bin/lca-check --hygiene "$RUN/delivery/v1" \
  --registry "$TIANGONG_LCA_PROJECTS_DIR/$PROJECT/enterprise/evidence-registry.json"

# 7. 反哺天工公共库（出口 2：仅在人类审定 enterprise/db-candidates.md 并明确授权后执行）
# 先另建 --delivery draft 任务并将核准原件整理至 runs/<draft_task>/work/（gate/persist 仅扫描 work/，不扫 refs/），
# 再通过仓根 infra/bin/env_run.py author 或显式授权的 TIANGONG_LCA_SESSION_FILE 运行 gate --strict 与 persist：
# "$PY" infra/bin/env_run.py author -- "$WORK/bin/lca-work" gate --strict ...
# "$PY" infra/bin/env_run.py author -- "$WORK/bin/lca-work" persist ...
```
