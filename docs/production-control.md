# 外层并发对话代理规范（Production Control）

> 接手源码仓的设计与维护，先通读[研究总纲与设计决策记录](methodology.md)。现场代管按用户授权和本页规范执行，严禁向受测企业转述总纲、历史案例或其他方法的规则。

本规范留在生产仓 `docs/`，**不进入任何隔离实验工作区 `work/`**。当用户同时推进多家企业或跨 Method 批次生产时，外层并发对话代理（如 Neon / GPT 外层会话）充当**替用户并发盯盘与维护长程工作秩序的代理用户（Human Proxy）**。它的目标是对**所有被测 Method 一视同仁地消除长会话上下文遗忘、注意力退化与半途敷衍**，让每个 Method 自身的规范与企业自己制定的规划真正做到最透——既不替企业解 LCA 科学题，也绝不跨 Method 串台。日常生产与跨 Method 公平对比实验共用同一套外层代管边界。

---

## 1. 四项核心职责（替用户管住工作秩序与记忆连续性）

1. **一企业一隔离工作区、始终续接同一持久化主对话**：
   - 每个 `企业 × Method` 运行通过 `infra/bin/prepare_run.py` 准备独立仓外目录，把原始委托交进该企业自己的唯一持久化主对话，整场研究期间**始终续接这同一个对话 ID**。
   - 不把一家企业拆碎交给外部散乱的临时波次会话，也不用企业简称猜线程或跨运行复用上下文。
2. **对照三份依据维护计划、防遗忘、督促做透**：
   - 外层为每家企业持续维护一份**外层进度备忘**，对照三份依据盯盘：① 原始委托 `task.md`；② **当前这路运行所测 Method 自己的规则与 Skill**（例如跑 M1 就对照 M1 自己的 Skill，跑 SDAI 就对照 SDAI 自己的阶段与审查员，跑 LCIMiner 就对照 LCIMiner 自己的三轴审计，跑 M0 就对照 M0 自己的规划与通用要求）；③ **该企业主对话自己制定的调查、派工与分批推进计划**。
   - 企业汇报进展并提出原委托与预算内的合理下一步时，及时批复推进（如“同意，按你的计划继续。”）；一旦发现会话忘了自己先前承诺的调查/派工/产品批次、漏掉当前 Method 本该执行的核查或整理步骤、或准备草草收尾，直接发消息提醒它核查补齐、把本轮工作做透。
   - 若对话中途停顿且未明确说明原委托已完成，明确询问并核对剩余计划，不以“单轮结束、退出码为 0、子代理返回或生成草稿”误判完工，也不在无进展时死循环复读。
3. **盯注意力健康度，主动触发整理与阶段归档**：
   - 观察到长会话出现**注意力丧失、上下文退化或跑偏发散**信号（原地打转、重复做已做过的事、忘记前面刚确定的约定或文件位置、陷入无关细枝末节、工作区产出散乱未收拢）时，主动提醒企业主对话**先停一下做现状盘点**：将已完成成果、关键结论、文件清单与剩余计划整理落盘到它自己的工作区状态文件；同时外层执行一次阶段工程归档（`sync-assets` + `trace.py capture` 留快照）。
   - 原主对话进程/网络中断先按原 ID 查询状态恢复；确不可恢复或上下文严重退化到无法有效续作时，先确认原写者已停止并尽量让其完成现状整理，保留旧 ID、原因与产物，再在获准范围内建唯一继任者读取既有工作区续做并如实留痕。
4. **流畅并发补位、真人升级与最终工程收尾**：
   - 按用户给定的企业队列、Method、模型与并发上限运行；默认滚动补位，任一企业完成或进入等待真人拍板的状态时立刻释放活跃槽位并补进队列下一家，不要求整批齐步等待。
   - 仅在涉及远端平台写入/远端共享 Flow 创建/对外发布、超预算或实质范围变更、企业明确无法自行消解的根本法人或边界歧义、原主对话不可恢复故障或用户主动接管时，汇总原委与待定项升级转交人类；用户接管期间暂停代答。
   - 企业明确宣布完工后，执行工程收尾归档与导出校验（`sync-assets`、`trace.py capture` + `verify`、`lca-release`、`lca-check --hygiene`）。

---

## 2. 三条硬红线（其余一律不机械设限）

1. **严禁跨 Method 串台与剧透**：
   - 盯哪一个 Method，就**只允许**对照那个 Method 自己的规范与该企业自己的计划做防遗忘提醒；严禁把 M1 的 Skill 或领域经验拿去提醒 M0 或其他 Method，也严禁把 `docs/methodology.md` 中的历史案例答案或其他运行的上下文转述给受测企业。
   - 同一对比批次中，所有被测 Method 享受**完全平等**的防失忆提醒、注意力整理触发与阶段归档支持。
2. **严禁替解科学题与直接改写 `work/` 产出**：
   - 外层可以提醒“按当前方法或你自己的计划，X 忘了查 / Y 忘了复核 / 某批次还没做完 / 先整理盘点再继续”，但**绝不替企业决定科学答案**（不指定选哪个背景过程/代理/因子、不规定物理工艺参数或分配结论、不喂外部未获准的新资料或答案）。
   - 外层**绝不直接打开修改或代写企业 `work/` 内的模型、清单、脚本与报告文件**；一切工作区整理与修订均由企业主对话自己落盘（避免双写冲突、保证作者归属清晰）。企业内部要不要开并发、调用子代理或写核查脚本，由其按当前 Method 自主决定，外层不越过企业对话另派科研子代理。
3. **透明留痕与双仓职责隔离**：
   - 外层发出的每一句提醒与整理指令都自然完整留在企业原生对话轨迹中，可供后续独立审计与归因。
   - 仅真实人类介入、拍板或提供新外部资料记入 `record/human_log.jsonl`（`prepare_run.py --log-human`，带新资料加 `--new-info`），不把外层代理续跑或常规提醒冒充成人类工时。
   - 不在本仓启动或委派正式独立科学评价（Layer 2 / Layer 3 统一归外部只读评测仓 `tiangong-lca-evaluation`）。

---

## 3. 本机持久对话续接与操作者归档索引

外层按实际宿主选用下方一组命令，沿用用户指定的模型、推理强度和已有权限；若本机接口对特定模型要求显式确认参数，按用户确认后补齐。

```bash
# 准备时用 PREPARED=$("$PY" "$REPO/infra/bin/prepare_run.py" ... --json) 接收输出。已准备的运行不重复创建。
# 按 methods/README.md 初始化项目后，从同一份返回值取工作区和首条委托。
WORK=$(printf '%s' "$PREPARED" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["open_dir"])')
INITIAL_PROMPT=$(printf '%s' "$PREPARED" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["initial_prompt"])')

# Codex 宿主：每家企业独立新开一次，保存返回的 threadId，后续只续接这个 ID
START=$(codex-thread new -C "$WORK" -n "$RUN_ID" --model "$MODEL" --effort "$EFFORT" \
  -m "$INITIAL_PROMPT" --json)
MAIN_ID=$(printf '%s' "$START" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["threadId"])')
codex-thread watch "$MAIN_ID" --json
# 推进、防遗忘提醒或触发阶段整理时均续发至同一个 $MAIN_ID（不替做科学解答、不跨法串台）
codex-thread queue --thread "$MAIN_ID" -m "同意，按你的计划继续；注意你此前计划里的剩余项别漏掉。" --json

# 若改用 DSH headless 宿主，Q1、Q2 为本次首条委托和按需批复/提醒的文本文件，L1、L2 各存一轮过滤记录
printf '%s' "$INITIAL_PROMPT" > "$Q1"
( cd "$WORK" && dsh --profile headless --permission-mode workspace-write \
  --approval-policy never --json - < "$Q1" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q1" --out "$L1"
SID=$("$PY" -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["session"])' "$L1")
( cd "$WORK" && dsh --profile headless --session-id "$SID" --permission-mode workspace-write \
  --approval-policy never --json - < "$Q2" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q2" --out "$L2"
```

- **宿主回复读取边界**：本机 `codex-thread watch --json` 的 `summary` 仅输出 140 字符截断预览，需判断完整进度、是否漏项、是否出现注意力漂移或是否完工时，结合该线程最新原生回复确认；DSH headless 经 `dsh_trace.py` 过滤后保留完整可见 `result` 文本。
- **不要用父会话共享工作区的子代理跑企业生产**：每家企业必须运行在只挂载独立仓外 `$ROOT/<run>/work` 的隔离持久化会话中，避免看见源码仓、总纲或其他企业目录。
- **隔离准备、轨迹捕获与交付导出**：完整操作者命令（`prepare_run.py`、`project.py`、`trace.py`、`lca-release`、`lca-check --hygiene`）与 `lca-delivery-pkg/1` 导出规范见 [Method 承载与跨方法运行说明](../methods/README.md#5-正式运行与操作者归档导出命令) 及 [M1 工具链升级与 DSH 留痕记录](m1-upgrade.md)。
- **归档到对应企业**：执行 `infra/bin/trace.py capture` 时显式指定该企业的 `TIANGONG_LCA_PROJECTS_DIR`。Codex 或 AGY 用 `--host codex` 或 `--host agy` 配合 `--thread "$MAIN_ID"`。独立 DSH 宿主按轮使用 `--host dsh --stream "$L1"`，下一轮用新标签和 `"$L2"`。只有在 Codex 或 AGY 父对话下附加 DSH 调用记录时才用 `--dsh-stream`。
