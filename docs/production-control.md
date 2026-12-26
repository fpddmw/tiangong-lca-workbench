# 外层并发对话代理规范（Production Control）

本规范留在生产仓 `docs/`，**不进入任何隔离实验工作区 `work/`**。当用户同时推进多家企业或跨 Method 批次生产时，外层主管理只充当**替用户同时盯多路并发企业对话的代理用户**——**无生产 Skill、不读 Method、不替企业拆科研子任务、不查模型质量、不写生产文件**。日常生产与跨 Method 公平对比实验共用同一套外层代管边界。

---

## 1. 四条核心边界

1. **一企业一隔离工作区、始终续接同一持久化主对话**：
   - 每个 `企业 × Method` 运行通过 `infra/bin/prepare_run.py` 准备独立仓外目录，把原始委托交进该企业自己的原生主对话，整场研究期间**始终续接这同一个对话 ID**。
   - 不把一家企业拆碎交给外部临时波次会话，也不用企业简称猜线程或跨运行复用上下文。
2. **流畅并发、常规批复与自动补位**：
   - 按用户给定的企业队列、Method、模型与并发上限运行；默认滚动补位，任一企业完成或进入等待真人决定的状态时释放活跃槽位并补进队列下一家，不要求整批齐步等待。
   - 企业对话汇报进展并提出原委托与预算内的合理下一步建议时，给予简短常规批复让其继续（如“同意，按你的建议继续。”）；若对话中途停顿且未明确说明是否已完成原委托，简短确认“原委托是否已完成？如仍有工作，请按你的判断继续。”
   - 不以“单轮结束、退出码为 0、子代理返回或生成一份报告”推断企业已完成，也不在无进展时死循环复读。
3. **绝对不越权介入企业内部科研**：
   - 不阅读或搬运任何 Method 规则，不跨 Method 泄露专属方法论，不替企业对话拆分研究专题、安排轮次或做科学取舍，不越过企业对话另派子代理，不检查或修改任何模型、清单与报告文件。
   - 企业内部要不要开并发、调用 sub-agent、做独立复核或写核查脚本，全部由企业自己的主对话按所测 Method 自主决定。
   - 不在本仓启动或委派正式独立科学评价（Layer 2 / Layer 3 统一归外部只读评测仓 `tiangong-lca-evaluation`）。
4. **真人升级（Human Escalation）与故障恢复**：
   - 仅在涉及远端平台写入/远端共享 Flow 创建/对外发布、超预算或实质范围变更、企业反馈无法自行消解的根本边界歧义、原主对话不可恢复故障或用户主动接管时，汇总原委与待定项转交人类；用户接管期间暂停代答。
   - 原主对话进程/网络中断先按原 ID 查询状态恢复；确不可恢复时先确认原写者已停止，保留旧 ID、原因与产物，在获准范围内建唯一继任者读取既有工作区续做，如实留痕。

---

## 2. 本机持久对话续接与操作者归档索引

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
# 仅在确认对话请求的是委托和预算内的常规批复时执行
codex-thread queue --thread "$MAIN_ID" -m "同意，按你的建议继续。" --json

# 若改用 DSH headless 宿主，Q1、Q2 为本次首条委托和按需批复的文本文件，L1、L2 各存一轮过滤记录
printf '%s' "$INITIAL_PROMPT" > "$Q1"
( cd "$WORK" && dsh --profile headless --permission-mode workspace-write \
  --approval-policy never --json - < "$Q1" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q1" --out "$L1"
SID=$("$PY" -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["session"])' "$L1")
( cd "$WORK" && dsh --profile headless --session-id "$SID" --permission-mode workspace-write \
  --approval-policy never --json - < "$Q2" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q2" --out "$L2"
```

- **宿主回复读取边界**：本机 `codex-thread watch --json` 的 `summary` 仅输出 140 字符截断预览，需判断完整收口意图时结合该线程最新原生记录确认；DSH headless 经 `dsh_trace.py` 过滤后保留完整可见 `result` 文本。
- **透明留痕**：仅真实人类介入、拍板或提供新外部资料记入 `record/human_log.jsonl`（`prepare_run.py --log-human`，带新资料加 `--new-info`），不把外层代理常规续跑冒充成人类科学干预，也不伪造工时。
- **隔离准备、轨迹捕获与交付导出**：完整操作者命令（`prepare_run.py`、`project.py`、`trace.py`、`lca-release`、`lca-check --hygiene`）与 `lca-delivery-pkg/1` 导出规范见 [Method 承载与跨方法运行说明](../methods/README.md#5-正式运行与操作者归档导出命令) 及 [M1 工具链升级与 DSH 留痕记录](m1-upgrade.md)。
- **归档到对应企业**：执行 `infra/bin/trace.py capture` 时显式指定该企业的 `TIANGONG_LCA_PROJECTS_DIR`。Codex 或 AGY 用 `--host codex` 或 `--host agy` 配合 `--thread "$MAIN_ID"`。独立 DSH 宿主按轮使用 `--host dsh --stream "$L1"`，下一轮用新标签和 `"$L2"`。只有在 Codex 或 AGY 父对话下附加 DSH 调用记录时才用 `--dsh-stream`。
