# `workspace/runs/` 单兵在研任务目录

通过 `python3 bin/demand.py claim <demand_id>` 自动生成 `workspace/runs/<demand_id>/`（含 `demand.json` 与操作清单 `README.md`）。

结单后由 `python3 bin/demand.py close <demand_id>` 自动移入 [../archive/](../archive/README.md)；处于 `blocked` 状态的任务留在原地待解除阻塞后恢复。
