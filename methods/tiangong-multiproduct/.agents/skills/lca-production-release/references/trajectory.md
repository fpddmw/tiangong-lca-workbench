# 续做和回查

**日常操作只在交接时由操作者或实验外围脚本执行 `infra/bin/trace.py` 归档（隔离 `work/` 内不挂载 `trace.py`）。** 主会话按实际工作派发和追问。原生宿主负责上下文、并发和续接。项目文件（含活白板 `enterprise/questions.md`）负责回答当前成果在哪、谁做过、证据变更后应重看什么。

## Codex 主会话与子代理

子代理在交接里记自己的 `thread_id` 和派发时告知的 `parent_thread_id`。企业主对话留在 `work/` 内完成研究与交付计划，归档快照由仓根操作者侧显式传入该企业主对话 ID 与对应 `TIANGONG_LCA_PROJECTS_DIR` 执行：

```sh
# 仓根操作者侧执行（隔离运行区查状态直接用 bin/lca-work project status firm）
python3 infra/bin/trace.py capture firm t0 --thread "$MAIN_ID" --task a --task b --note '按初始边界合并'
python3 infra/bin/project.py status firm
```

未传 `--thread` 时工具才会回退读取当前终端的 `CODEX_THREAD_ID`，因此多企业并发或由外层代理触发归档时**必须显式传入 `--thread "$MAIN_ID"`**，避免误采外层线程。从项目创建时间起读取选中线程的本机记录。交接里的父线程与该主线程匹配时，继续核对原生记录中的父子关系。也可显式指定 `--thread "$MAIN_ID" --agent "a=$A_ID" --agent "b=$B_ID"` 代替上面的任务选择。子线程独立的 ID 对应原生记录的 `id`，根会话的 `session_id` 可能被多个子线程共享。

旧会话续做时，先把 t0 归档。新证据放新文件，给原作者明确的修订范围。用新标签保留 t1。下例只让 A 续做，B 只提供原有依据，时间应在追加工作前取得。

```sh
since=$(date -u +%FT%TZ)
# 通过原生宿主请 A 的原作者续做并核实交付，之后执行（并发/外层操作务必显式传 --thread "$MAIN_ID"）
python3 infra/bin/trace.py capture firm t1 --thread "$MAIN_ID" --agent "a=$A_ID" --task b \
  --since "$since" --related-to t0 --note '新证据改变共用范围'
python3 infra/bin/trace.py verify firm
python3 infra/bin/trace.py show firm t0 runs/a/report.md
python3 infra/bin/trace.py show firm t1 runs/a/report.md
```

若 B 的交接早于时间窗口，归档仍会保留它的文件，不会自动把 B 的旧线程算作本轮工作。一个项目有多个工作项时，按当前交付选择，未列的其他工作项不取快照。重开主会话可以直接读已有材料。若旧作者已不可唤回，就把原任务、交接和补件交给新的原生子代理。

## 独立复核或 side chat

可以直接使用已打开的 Codex 线程，指定 `--thread "$REVIEW_ID" --role review --related-to t0`。要用 CLI 时，下面展示两种可选的原生入口。只给经许可的材料，示例假定已准备公开复核题面和续问。

```sh
d=projects/firm/incoming
mkdir -p "$d"
umask 077
codex exec --json -s read-only - < "$d/question.txt" > "$d/c0.jsonl"
# CID 取自 thread.started 的 thread_id
codex exec resume --json "$CID" - < "$d/followup.txt" > "$d/c1.jsonl"
agy --output-format stream-json --print "$(cat "$d/question.txt")" > "$d/g0.jsonl"
# GID 取自 init 的 conversation_id
agy --conversation "$GID" --output-format stream-json --print "$(cat "$d/followup.txt")" > "$d/g1.jsonl"

python3 infra/bin/trace.py capture firm review-c0 --task a --related-to t0 --role review \
  --stream "$d/c0.jsonl" --prompt "$d/question.txt"
python3 infra/bin/trace.py capture firm review-g0 --task a --related-to t0 --role review \
  --host agy --stream "$d/g0.jsonl" --prompt "$d/question.txt"
```

续问的导出用新标签，换用对应文件和提示词，将 `--related-to` 指向上一轮。核对同一个 ID 以及实际结果。独立会话之间的关联只记录资料关系，不能冒充宿主的父子关系。若无可读导出，只用 `--host agy --link "$GID"` 关联现有交付，覆盖状态为 `handoff-only`。导出和事件存在并不保证运行成功。

## Antigravity 原生会话与子代理

在 Antigravity（`agy`）交互会话中为主生产或子代理归档时，可直接指定 `--host agy --thread "$CONV_ID"`（未传 `--thread` 时优先读取 `ANTIGRAVITY_CONVERSATION_ID`，兼容回退 `AGY_CONVERSATION_ID`）：

```sh
python3 infra/bin/trace.py capture firm t0 --host agy --thread "$CONV_ID" --task a --task b --note '按初始边界合并'
```

工具从 `<ANTIGRAVITY_APP_DATA_DIR 或 AGY_HOME>/brain/<id>/.system_generated/logs/transcript.jsonl`（默认 `~/.gemini/antigravity`）读取可见对话、父/平级纯 UUID 代理发来的派工消息（记为 `agent_message_in`，导出为 `actor: "coordinator"`，不冒充 `user`）、调用指针与脱敏摘要，根据父会话的 `invoke_subagent` 记录核验子代理 `conversationId` 的归属关系，记录 `coverage: visible-events`，并排除 `thinking`、隐藏系统输入、后台任务通知（`<uuid>/task-*`）、完整工具参数与原始 `GENERIC` 输出。

> **不要为了防隐私泄露改用 `--link`**：`--thread` 配合 `export-pkg` 已内置脱敏与 `hygiene_scan` 零泄露校验；`--link` **仅用于本机确无原生日志时**，会产生 `0` 事件与 `coverage: "handoff-only"`，且 `bin/lca-work release` / `infra/bin/lca-release` 强制要求填写 `timeline_limitation`。

## 自动发现全任务与原生子代理（`--all-tasks` / `--auto-children`）

对于动态增减子任务或多代理协作的企业项目，可在 `capture` 时直接启用自动发现选项（可同时使用或单独使用）：

```sh
python3 infra/bin/trace.py capture firm t1 --all-tasks --auto-children --related-to t0 --note '全量归档含动态子任务与子线程'
```

- `--all-tasks`：自动发现项目下全部 `runs/<task>/task.json`（包括运行过程中动态创建的子任务），并一并快照非私有的额外项目文件与目录；自动排除 `trajectory/`、`releases/`、`self_eval/`、点文件/隐藏目录（dotfiles）以及凭据/缓存目录。
- `--auto-children`：无需依赖 `handoff.json` 手工声明，自动从原生宿主记录中发现直属子线程——Codex 依据 `parent_thread_id`，Antigravity（`agy`）依据父会话的 `invoke_subagent` 记录。无法读取或内容为空的子线程统一登记在清单的 `unresolved_children` 字段中，绝不伪造完整性。

## 归档里有什么

| 位置 | 信息和限制 |
| --- | --- |
| `manifest.json` | 版本、时间、工作项、宿主、角色、父子线程、关联版本、未解子线程（`unresolved_children`）、来源文件及 SHA-256 清单 |
| `events.jsonl` | 白名单参数、输入输出摘要、可见问答和进度、工具名称与调用 ID、原始文件行号。CLI 记录按原导出行号回查。没有时间戳时保留原顺序 |
| `trajectory/_files/` | 项目说明、企业资料、流目录、选中工作项、评价及方法与案例文件按内容去重。版本标签不可覆盖。用 `show` 读旧版，不改现有成果 |

### 留存边界说明（原生宿主当前无法完整捕获的内容）

| 未完整留存项 | 原因与核验口径 |
| --- | --- |
| 内部 `thinking` / 推理过程 | 宿主隐藏推理链路不纳入 `events.jsonl`，仅保留可见对话、工具指针与脱敏摘要。 |
| 完整未截断的工具参数、`stdout` / 输出载荷 | 为控制泄露与体积，仅保存字节数、SHA-256、行数/状态与白名单短字段；需要核验的回执、脚本与结果必须落盘到工作项目录。 |
| 两次检查点之间被覆盖或删除的中间文件版本 | 无常驻文件监听器；仅在每次 `capture` 时刻对磁盘现状取快照，中间过渡态无法回溯。 |
| 缺乏宿主父子 ID 关联的独立旁路会话（side chats） | 未写入 `parent_thread_id` / `invoke_subagent` 的独立会话不会被 `--auto-children` 自动收入；仅通过 `--link` 记录的指针不构成完整留存证据。 |

原始宿主记录留在原处。只提取选中线程，可跨多个分段。不会归档内部推理、系统指令、工具原始参数和任意终端输出。需要复核的检索表、计算脚本、调用回执、原件与人工说明要实际保存在工作项。自动遮盖少量常见凭据模式不能替代脱敏。仅在授权的本地项目归档资料，避免把密钥或无关对话写进工作区。混合用途的对话应先限定时间范围或用独立导出。

`verify` 用清单检查事件和文件内容，不能证明宿主记录完整、结论正确或清单未被整体替换。无原生文件、格式变化或记录缺失时，保留真实限制。这里没有常驻监听器。

### 工具证据和版本差异

在基线、数据修订和交付时分别 capture。后一次使用 `--related-to 上次标签`，同一工作项在两次采集都列入 `--task`。清单的 changes 保存共同工作项与企业资料变更前后的 SHA-256，新增及删除有一侧为空。predecessor_sha256 固定前序清单。仅有相邻版本不能推出哪个工具引起了变更。

工具事件的 evidence 按可用字段保留参数与返回值的字节数和 SHA-256、行数或结果数、已提供的状态或退出码。可读参数限短检索词、文件名、行号和已知程序名（含 `lca-work`）等白名单。不会复制完整命令、调用参数、返回正文和子代理提示；因此父会话的委派指令全文依赖**子会话**的 `agent_message_in`（`SYSTEM_MESSAGE`）留存。AGY 只有明确对应的调用 ID 才挂接单独的返回记录。旧归档保持原状。敏感项目先限定导出范围，避免在检索框输入隐私内容。实际采用记录与重要回执放入归档工作目录以便核对。
