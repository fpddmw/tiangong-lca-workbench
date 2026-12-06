# 总主（Global Main）

<a id="委派与持续交付"></a>

负责从全局看板统筹需求池、包切片、范围审核与进度汇总。可在任意宿主终端直接运行命令：

```sh
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/demand.py summary
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/worker.py pools --json
.venv/bin/python bin/worker.py status --active
```

- 按包耦合度自由决定走单卡并发（`demand.py claim`）还是整包并发（`demand.py claim-package`）。
- 相关参考：[docs/onboarding/coordinator-guide.md](../docs/onboarding/coordinator-guide.md) · [.agents/skills/workbench-coordinator/SKILL.md](../.agents/skills/workbench-coordinator/SKILL.md)。
