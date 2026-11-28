# `workspace/runs/` 单兵在研任务目录

通过 `python3 bin/demand.py claim <demand_id>` 自动生成 `workspace/runs/<demand_id>/`（含 `demand.json` 与操作清单 `README.md`）。

结单后由 `python3 bin/demand.py close <demand_id>` 自动移入 [../archive/](../archive/README.md)；处于 `blocked` 状态的任务留在原地待解除阻塞后恢复。

- 专项批处理或非看板任务同样在此建独立目录 `workspace/runs/<task_id>/`（如 `<TOPIC>-YYYYMMDD`），并将本单中间及最终产物锚定于该目录内，避免污染仓库根目录。
- 若任务包含超出默认协议的决策偏好、自治/范围边界或本机多引擎协作协议，开工前按 [任务宪章模板](../../docs/workspace/templates/task-charter.md) 生成 `TASK_CHARTER.md`，结单前补写复盘附注，规则见 [留档与凝练规则](../../docs/workspace/knowledge.md#task-charter)。
- 运行中若遇同类操作重试 ≥ 2 次、被迫降级或形成边缘判断，实时追加至同目录 `FRICTION_LOG.md`（[摩擦模板](../../docs/workspace/templates/friction-log.md)），并在开工前或遇错时先查 [开源避坑索引](../../docs/workspace/pitfalls.md)（规则见 [防重踩漏斗](../../docs/workspace/knowledge.md#friction-pitfalls)）。
