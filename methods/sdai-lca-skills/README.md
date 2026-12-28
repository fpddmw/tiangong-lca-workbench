# SDAI LCA-Skills 方法适配器

本目录以**无修改 vendoring** 方式承载开源项目 `SDAI-institute/LCA-Skills` 的完整七阶段 Compound 工作流与 28 个核心 `lca-*` 技能，并新增纯标准库桥接脚本 `scripts/tiangong_bridge.py` 对接本机离线 `tiangong-lca` 25 项 EF3.1 计算引擎。

## 上游溯源与许可

- 上游仓库：`https://github.com/SDAI-institute/LCA-Skills`
- 锁定提交：`f2ee22a9c295ffefc86de8bee7de4eea0a6b51c4`
- 许可证：`MIT`（完整原文见 [LICENSE](LICENSE)，结构化清单见 [UPSTREAM.json](UPSTREAM.json)）

## 收录与排除边界

**原样收录（未修改任何上游文件）**：

- `.agents/skills/`：上游 `skills/` 下全部 28 个规范 `lca-*` 技能；由底座挂载 5 个默认获取技能后，工作区 `.agents/skills/` 共自动发现 33 个技能。
- `agents/`：全部 9 个只读专家审查角色定义。
- `assets/`：`schemas/` 与 `templates/`（含 `impact-results.csv`、`contribution-results.csv` 等模板）。
- `lca_tools/` 与 `bin/lca-skills`：上游 Python 工具包与入口脚本。
- `docs/`：`compound-workflow.md`、`skill-catalog.md`、`source-register.md`。
- `scripts/`：`new_study.py`、`check_balance.py`、`check_claims.py`、`compare_results.py`、`hash_manifest.py`、`validate_study.py`。

**排除（仅属上游仓库维护/打包）**：

- `.github/`、`.claude-plugin/`、`.codex-plugin/`、`.cursor-plugin/`、`.mcp.json`、`hooks/`、`examples/`、`tests/`、`platforms/`、`knowledge/`、`lca/`
- 发布与仓库自检脚本（`build_distributions.py`、`build_source_release.py`、`validate_repo.py`、`validate_distributions.py`、`validate_active_plugin.py`、`sync_skills.ps1`、`repo_checks.py`、`run_reference_lca.py`、`check_markdown_links.py`、`hook_validate.py`、`host_qualification.py`）与 `bin/lca-skills.cmd`。

## 新增文件

- `method.json`：方法清单（`schema: lca-method/1`，`project_root_mode: operator_record`）。
- `scripts/tiangong_bridge.py`：仅依赖 Python 3.9+ 标准库的 `tiangong-lca` 本地离线计算桥接。
- `AGENTS.md`：本方法的七阶段门控执行与工具路由说明。
- `README.md` 与 `UPSTREAM.json`：溯源与操作说明。

## 天工离线桥接命令

```sh
# 1. Stage 2 环境资格核验（CLI、本地求解引擎、25 项 EF3.1 方法与本地模板）
python3 scripts/tiangong_bridge.py doctor --json

# 2. 导出已核验的 25 项 EF3.1 方法清单（含英文名称与单位）
python3 scripts/tiangong_bridge.py methods --out lcia-methods.json

# 3. Stage 4 离线准备、求解、导出结果并写入 SDAI 研究 CSV
python3 scripts/tiangong_bridge.py calculate \
  --request request.json \
  --out-dir run-baseline \
  --study-dir lca/studies/<slug> \
  --scenario baseline
```

- 在输入 JSON 中用 `methods` 列出委托要求的 `{id, version}`。单碳委托只列气候变化项。历史文件名 `lcia_25.json` 同样用于单项结果，以返回的标识和版本确认口径。
- 共用 study 时用 `--product-id`、`--functional-unit`、`--scenario` 区分产品、参考量和情景。各产品和修订版分开保存计算目录。桥接脚本在本地 POSIX 文件系统串行合并两张表，未验证网络盘锁。
- 若 `request.json` 中 `methods` 缺失、为空或设为 `"EF3.1-25"`，桥接脚本自动展开为 `cache_manifest.json`（`release_ready: true`）中的全部 25 项已安装 EF3.1 `{id, version}`。
- 脚本通过临时目录暂存 `prepared_input.json`，规避 `tiangong-lca dataset model calculate` 拒绝覆盖既有输出目录（`CALCULATION_OUTPUT_EXISTS`）的约束，并在导出后将 `lcia_25.json` 与 `contributions.json` 的 `outputDirectory` 规范为相对目录名。
- `contributions` 若返回非零状态，脚本记录 warning 而不会伪造数据。

## 已知上游特性与限制

- 上游 `bin/lca-skills` 调用 `exec python -m lca_tools.cli "$@"`；在仅提供 `python3` 的环境中请直接运行 `python3 -m lca_tools.cli`。
- 上游 `lca_tools/doctor.py` 内部引用了已排除的 `validate_repo` 脚本，不作为本地离线引擎诊断入口；请使用 `scripts/tiangong_bridge.py doctor --json`。
- 已通过临时隔离工作区（`prepare_run.py`）与双过程合成模型完成端到端离线验证（33 个技能、25 项 EF3.1 指标、`impact-results.csv`、`contribution-results.csv` 与 `validate_study.py`），尚未在本仓内执行真实案例的外部科学评价。
