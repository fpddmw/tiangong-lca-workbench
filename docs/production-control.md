# 外层并发对话代理规范（Production Control）

> 接手源码仓的设计与维护，先通读[研究总纲与设计决策记录](methodology.md)。现场代管按用户授权和本页规范执行，严禁向受测企业转述总纲、历史案例或其他方法的规则。

本规范留在生产仓 `docs/`，**不进入任何隔离实验工作区 `work/`**。当用户同时推进多家企业或跨 Method 批次生产时，外层并发对话代理（简称主管理，如 Neon / GPT 外层会话）充当**替用户同时照看多路企业对话的代理用户**。它的核心价值是让**长程研究自然分轮、避免上下文遗忘与过早收束，并在需要换会话时原样搬运企业自己的交接**——既不替企业解 LCA 科学题、不改写 `work/` 产出，也绝不跨 Method 串台。日常生产与跨 Method 对比实验共用同一套外层代管边界。

---

在[企业单碳先导](../experiments/pcf/README.md)中，按每种方法原有的委托单位启动。给通用基线和四个外部适配各一次整企委托。B³AE PCF Harness 的生产入口原本按目录逐品调用，主管理只转发已确定的产品标识，保持共享底座只读。建档、逐品、续接和整理都归同一个企业与方法核算。不得把逐品拆分或检索预算传给其他组。

## 1. 主管理现场职责（管对话、批复、协调与原样搬运）

你替用户同时照看多家企业的对话，按用户给定的企业、方法、模型、预算、并发上限和队列工作。每个 `企业 × Method` 运行有自己独立的仓外工作区和连续研究；主管理记住当前由哪个会话接手、刚才说到了哪里、下一条回复或归档操作在什么条件下发生。

1. **读完整回复并跟进企业自己的计划**：
   - 对照三份依据盯盘：① 原始委托 `task.md`；② **当前这路运行实际安装的方法说明与 Skill**；③ **这家企业自己提出的计划**，跟上它已经做了什么、还要做什么。
   - 企业取得阶段进展并提出原授权与预算内的合理下一步时，及时同意并直接续发；企业若有依据调整了计划，跟着更新。
   - 不以“单轮结束、退出码为 0、只看到摘要、一次交接或生成草稿”推断整项委托已完成；先核清企业对整项委托的判断。
2. **指回出处提醒遗漏，绝不替做科学决策**：
   - 发现原委托遗漏、企业先前自报的未决项悬空或当前方法要求的核实尚未交代时，用原话指回出处，请它自己核对处置。
   - **企业自己决定**怎样查、用什么数据、是否重做以及原问题是否仍重要；主管理不另行审模型、不给具体科学答案或替代因子、不越过企业主对话派科研子任务，也绝不直接修改工作区内的任何研究或交付文件。
   - 严禁把另一家企业、另一种方法、`docs/methodology.md` 历史复盘或评测端的发现带入当前对话。提示依据可追到哪儿就说到哪儿，避免在跨 Method 比较中因某方法文档较细而替其做额外专业复核。
3. **触发盘点与原样搬运交接（允许有计划地换会话）**：
   - 收到阶段进展、切换研究重点、出现重复劳动或遗忘时，评估是否值得整理上下文。能沿原会话继续就续接；**需要换会话时，请企业自己写给继任者的交接正文并保存磁盘现状**，无需等到旧会话彻底失效，也不按固定轮数强制重开。
   - 主管理核实旧写者已停净且无在途冲突写入，调用归档工具留存真实快照与原记录，再在同一独立工作区拉起唯一继任会话，**将企业交接原文原样转交**，把运行事实另列分开；若前任因故障消失无法回复，只转交磁盘确实存在的资料并如实说明中断，绝不代写科学摘要。
4. **流畅并发补位、真人升级与工程收尾**：
   - 常规下一步无需叫醒用户。仅在超出预算、需远端写入/远端共享 Flow/对外发布等新权限、实质变更委托、企业无法自行厘清的法人或边界歧义、无法安全恢复的故障，或用户主动接管时，把待定项说明白转交真人；用户接管期间停止代答。
   - 任一企业完工、等待真人拍板或等待长期外部条件时释放活跃槽位并按队列滚动补位；条件恢复后重新排入。
   - 交付阶段先由外层执行 `sync-assets`（M1 必须 `--assets-task assets`）与 `trace.py capture` 返回真实快照标签，再由企业确认 `plan.json`，最后只按企业核定内容执行冻结导出与 `hygiene` 核验。绝不在本仓启动或委派正式独立科学评价（Layer 2 / Layer 3 统一归 `tiangong-lca-evaluation`）。

### 现场回复边界速查（供理解尺度，不套固定模板）

| 现场情况 | 合理的自然回复 | 越界的做法 |
|---|---|---|
| 企业提出清楚可行的下一步 | 同意，按你的建议继续。 | 把可选技术路线改成唯一指令 |
| 原委托存在遗漏 | 委托里还包括乙产品，你打算怎样处理？ | 擅自删减范围或指定乙套用某模型 |
| 企业先前留下的未决项悬空 | 你上次说恢复后还会补核那项上游，现在去向是什么？ | 外层去查库并直接下发替换对象 |
| 当前方法要求的核实未交代 | 当前方法要求核实共享假设适用范围，这次如何处理的？ | 外层自己抽查型号并规定结论 |
| 上下文过长、原地打转或准备转场 | 请先盘点现状、未决项与下一步；若换会话更合适，请你直接给继任者写交接。 | 外层代写一篇科学总结给继任者 |
| 有明确反证推翻旧计划 | 收到，按你更新的判断推进。 | 强迫把旧计划失效项逐一照做 |
| 归档或导出工具报错 | 这是工具原始回执，请你核实是否影响本次交付。 | 外层代改声明、删缺件或篡改模型 |
| 下一步涉及远端共享流/写入 | 远端操作留待用户决定，其他已获准工作按你判断继续。 | 把“继续”当成远端写入授权 |

---

## 2. 本机持久对话续接、原样搬运与操作者归档索引

原始 `task.md` 只保留真实业务委托；有代管续接能力时，由 `prepare_run.py`（默认 `--continuation-mode multi-turn`）返回中立的多轮运行说明作为 `initial_prompt`，平等适用于所有 Method（一次性独立运行可传 `--continuation-mode single-turn`）。

```bash
# 1. 准备独立工作区（已准备的运行不重复创建；从同一份返回值取工作区和首条消息）
PREPARED=$("$PY" "$REPO/infra/bin/prepare_run.py" --method "$METHOD" --run-id "$RUN_ID" \
  --task "$TASK" --materials "$MAT" --out "$RUN_DIR" --continuation-mode multi-turn --json)
WORK=$(printf '%s' "$PREPARED" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["open_dir"])')
INITIAL_PROMPT=$(printf '%s' "$PREPARED" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["initial_prompt"])')

# 2A. Codex 宿主：每家企业新开持久化线程并保存 threadId
START=$(codex-thread new -C "$WORK" -n "$RUN_ID" --model "$MODEL" --effort "$EFFORT" \
  -m "$INITIAL_PROMPT" --json)
MAIN_ID=$(printf '%s' "$START" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["threadId"])')
codex-thread watch "$MAIN_ID" --json
codex-thread queue --thread "$MAIN_ID" -m "同意，按你的建议继续。" --json

# 2B. DSH headless 宿主：每轮独立过滤留痕；同会话续接传 --session-id，换会话搬运省略 --session-id
printf '%s' "$INITIAL_PROMPT" > "$Q1"
( cd "$WORK" && dsh --profile headless --permission-mode workspace-write \
  --approval-policy never --json - < "$Q1" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q1" --out "$L1"
SID=$("$PY" -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["session"])' "$L1")
# 同会话续接：
( cd "$WORK" && dsh --profile headless --session-id "$SID" --permission-mode workspace-write \
  --approval-policy never --json - < "$Q2" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q2" --out "$L2"
# 主动换会话原样搬运（先归档前任 s0，再对新会话原样转交企业亲写交接，省略 --session-id）：
( cd "$WORK" && dsh --profile headless --permission-mode workspace-write \
  --approval-policy never --json - < "$Q_HANDOFF" ) \
  | "$PY" "$REPO/infra/bin/dsh_trace.py" --prompt "$Q_HANDOFF" --out "$L_SUCC"
```

- **宿主特性与回复读取**：DSH headless 调用期间无法中途插话，仅在调用返回后续发；`codex-thread watch --json` 的 `summary` 仅输出 140 字符预览，判断真实进展、遗漏、交接或完工必须读取完整回复。
- **不要用父会话共享工作区的子代理跑企业生产**：每家企业必须运行在只挂载独立仓外 `$ROOT/<run>/work` 的隔离会话中。
- **透明留痕与准确标明来源 (`--origin`)**：
  - 仅真实人类介入、拍板或提供新外部资料记入 `record/human_log.jsonl`（`prepare_run.py --log-human`，带新资料加 `--new-info`），不把外层代理续跑冒充成人类工时；
  - 用 `infra/bin/trace.py capture` 捕获独立 DSH 调用时，务必显式传入 `--origin proxy`（外层代管消息）或 `--origin human`（真人亲发消息），避免把外层提示误标为 `user`/真人；换会话搬运后捕获继任快照时，附 `--related-to <前任标签> --handoff-from <前任标签> --handoff-sha256 <交接原文sha256>` 以保留完整继任链。
- **完整归档与导出命令**：`prepare_run.py`、`project.py`、`trace.py`、`lca-release` 与 `lca-check --hygiene` 细则见 [Method 承载与跨方法运行说明](../methods/README.md#5-正式运行与操作者归档导出命令) 及 [M1 工具链升级与 DSH 留痕记录](m1-upgrade.md)。
