# 续做和回查

**日常操作只在交接时做一次归档。** 主会话按实际工作派发和追问。原生宿主负责上下文、并发和续接。项目文件负责回答当前成果在哪、谁做过、证据变更后应重看什么。

## Codex 主会话与子代理

子代理在交接里记自己的 `thread_id` 和派发时告知的 `parent_thread_id`。主会话在根目录执行：

```sh
python3 bin/trace.py capture firm t0 --task a --task b --note '按初始边界合并'
python3 bin/project.py status firm
```

默认用当前 `CODEX_THREAD_ID`，从项目创建时间起读取选中线程的本机记录。交接里的父线程与当前线程匹配时，继续核对原生记录中的父子关系。也可显式指定 `--thread "$MAIN_ID" --agent "a=$A_ID" --agent "b=$B_ID"` 代替上面的任务选择。子线程独立的 ID 对应原生记录的 `id`，根会话的 `session_id` 可能被多个子线程共享。

旧会话续做时，先把 t0 归档。新证据放新文件，给原作者明确的修订范围。用新标签保留 t1。下例只让 A 续做，B 只提供原有依据，时间应在追加工作前取得。

```sh
since=$(date -u +%FT%TZ)
# 通过原生宿主请 A 的原作者续做并核实交付，之后执行
python3 bin/trace.py capture firm t1 --agent "a=$A_ID" --task b \
  --since "$since" --related-to t0 --note '新证据改变共用范围'
python3 bin/trace.py verify firm
python3 bin/trace.py show firm t0 runs/a/report.md
python3 bin/trace.py show firm t1 runs/a/report.md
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

python3 bin/trace.py capture firm review-c0 --task a --related-to t0 --role review \
  --stream "$d/c0.jsonl" --prompt "$d/question.txt"
python3 bin/trace.py capture firm review-g0 --task a --related-to t0 --role review \
  --host agy --stream "$d/g0.jsonl" --prompt "$d/question.txt"
```

续问的导出用新标签，换用对应文件和提示词，将 `--related-to` 指向上一轮。核对同一个 ID 以及实际结果。独立会话之间的关联只记录资料关系，不能冒充宿主的父子关系。若无可读导出，只用 `--host agy --link "$GID"` 关联现有交付，覆盖状态为 `handoff-only`。导出和事件存在并不保证运行成功。

## Antigravity 原生会话与子代理

在 Antigravity（`agy`）交互会话中为主生产或子代理归档时，可直接指定 `--host agy --thread "$CONV_ID"`（未传 `--thread` 时读取 `AGY_CONVERSATION_ID`）：

```sh
python3 bin/trace.py capture firm t0 --host agy --thread "$CONV_ID" --task a --task b --note '按初始边界合并'
```

工具从 `<AGY_HOME>/brain/<id>/.system_generated/logs/transcript.jsonl`（默认 `~/.gemini/antigravity`）读取可见对话、调用指针与脱敏摘要，根据父会话的 `invoke_subagent` 记录核验子代理 `conversationId` 的归属关系，记录 `coverage: visible-events`，并排除 `thinking`、隐藏系统输入、完整工具参数与原始 `GENERIC` 输出。

## 归档里有什么

| 位置 | 信息和限制 |
| --- | --- |
| `manifest.json` | 版本、时间、工作项、宿主、角色、父子线程、关联版本、来源文件及 SHA-256 清单 |
| `events.jsonl` | 白名单参数、输入输出摘要、可见问答和进度、工具名称与调用 ID、原始文件行号。CLI 记录按原导出行号回查。没有时间戳时保留原顺序 |
| `trajectory/_files/` | 项目说明、企业资料、流目录、选中工作项、评价及方法与案例文件按内容去重。版本标签不可覆盖。用 `show` 读旧版，不改现有成果 |

原始宿主记录留在原处。只提取选中线程，可跨多个分段。不会归档内部推理、系统指令、工具原始参数和任意终端输出。需要复核的检索表、计算脚本、调用回执、原件与人工说明要实际保存在工作项。自动遮盖少量常见凭据模式不能替代脱敏。仅在授权的本地项目归档资料，避免把密钥或无关对话写进工作区。混合用途的对话应先限定时间范围或用独立导出。

`verify` 用清单检查事件和文件内容，不能证明宿主记录完整、结论正确或清单未被整体替换。无原生文件、格式变化或记录缺失时，保留真实限制。这里没有常驻监听器。

### 工具证据和版本差异

在基线、数据修订和交付时分别 capture。后一次使用 `--related-to 上次标签`，同一工作项在两次采集都列入 `--task`。清单的 changes 保存共同工作项与企业资料变更前后的 SHA-256，新增及删除有一侧为空。predecessor_sha256 固定前序清单。仅有相邻版本不能推出哪个工具引起了变更。

工具事件的 evidence 按可用字段保留参数与返回值的字节数和 SHA-256、行数或结果数、已提供的状态或退出码。可读参数限短检索词、文件名、行号和已知程序名等白名单。不会复制完整命令、调用参数、返回正文和子代理提示。AGY 只有明确对应的调用 ID 才挂接单独的返回记录。旧归档保持原状。敏感项目先限定导出范围，避免在检索框输入隐私内容。实际采用记录与重要回执放入归档工作目录以便核对。
