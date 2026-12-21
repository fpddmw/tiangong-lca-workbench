# M1 实验范围覆盖说明

1. **委托优先**：`task.md` 与 `inputs/` 中的目标、产品、边界、指标和预算优先级高于 `docs/production-defaults.md` 的可选默认值；严禁将单产品或厂门委托静默扩展为全企业全生命周期。
2. **独立项目根**：操作 `bin/project.py`、`bin/trace.py`、`bin/lca-release` 时通过 `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"` 写入本工作区 `./projects/`，严禁读写外部生产仓的 `projects/`、`runs/` 或 `workspace/`。
3. **安全与排除项**：本隔离工作区刻意不包含 `.env`、`.env.example`、`bin/env_run.py`、`bin/persist.py`、`docs/research-plan.md` 与 `docs/native-smoke.md`；受控查库与授权写入由宿主或操作者介导，遵守相同的资料权利与零泄露约束。
