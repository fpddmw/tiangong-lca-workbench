# 轨迹快照、续做与盲区说明（企业工作区视角）

**隔离 `work/` 内不挂载 `infra/bin/trace.py`；真实宿主轨迹与文件快照统一由仓根操作者或外层代管会话采集。** 仓侧操作者使用的完整宿主采集命令（Codex / AGY / 独立 DSH `--origin` / `--handoff-from` / `--related-to`）归并维护在生产仓 `methods/README.md` 第 5 节与 `docs/production-control.md`。

## 企业研究者需要做什么、绝不能做什么

1. **严禁手造轨迹**：不要在 `projects/<企业>/trajectory/` 下自行新建目录、伪造 `manifest.json` 或 `events.jsonl`（手造残缺清单会破坏 `project status` 与 `release` 核验）。
2. **何时请操作者采集快照**：在完成一轮实质工作准备交回对话、准备换会话交接、重大修订前后或进入候选冻结前，把工作区文件（`brief.md`、`enterprise/*`、`runs/*`）整理落盘后，说明本轮已完成的内容即可；由操作者执行 `trace.py capture` 并返回真实标签（如 `s0`、`s1`、`s2`）。
3. **如何在 `plan.json` 引用真实标签**：
   - 运行 `bin/lca-work release inventory <企业>` 查看已由操作者归档的真实快照标签与覆盖文件；
   - 在 `plan.json` 的 `tasks.<任务>.label`、`materials` 与 `timeline` 中只填入真实存在的已验证标签；
   - 若本机确无可用宿主日志（`coverage: "handoff-only"` 或 `timeline: []`），在 `plan.json` 的 `timeline_limitation` 中如实写明缺失范围与原因，绝不编造对话事件。
4. **换会话交接时的连续性**：主动换会话前，把给继任者的交接正文直接写在本轮完整回复中（或明确指向工作区内单份交接文件），由操作者归档当前会话并原样转交；操作者捕获继任会话时会用 `--related-to` 与 `--handoff-from` 建立前后会话链，无需企业在工作区内自行拼接日志。

## 归档里有什么与观测盲区

| 位置 | 信息和限制 |
| --- | --- |
| `trajectory/<标签>/manifest.json` | 真实会话引用、采集时间、工作项、宿主、来源 `origin`、前继会话转换（`session_transition`）、关联标签及文件 SHA-256 清单 |
| `trajectory/<标签>/events.jsonl` | 白名单参数、输入输出摘要、脱敏可见对话（导出时按单包匿名会话 `s1`/`s2` 区分前任与继任，非工具长消息保留至多 16,000 字符并在超长时保留头尾与 `full_sha256`）、工具指针与原始行号 |
| `trajectory/_files/` | 项目说明、企业资料、选中工作项与获准证据文件按内容去重；标签不可覆盖 |

### 留存边界（必须在交付说明中诚实区分）

| 未完整留存项 | 原因与核验口径 |
| --- | --- |
| 内部 `thinking` / 隐藏推理 | 宿主隐藏推理不进入 `events.jsonl`，仅保留可见对话、工具指针与脱敏摘要。 |
| 完整未截断的工具 `stdout` / 参数 | 仅保存字节数、SHA-256、行数/状态与白名单短字段；需要核验的检索表、计算脚本、调用回执与推导结果必须落盘到工作项受归档目录。 |
| 两次快照之间被覆盖的中间文件 | 无常驻文件监听器；仅在每次 `capture` 时刻对磁盘取快照，中间版本无法回溯。 |
| 未建立宿主关联的独立旁路会话 | 未通过 `--auto-children`、`--dsh-stream` 或 `--related-to` 显式纳入的旁路会话不在时间线内，不得事后凭记忆补写。 |
