# 安装、本机配置与离线验证

## 1. 检出仓库并安装 Python 依赖

```sh
git clone https://github.com/changmillet/tiangong-lca-workbench.git && cd tiangong-lca-workbench

python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
```

## 2. 生成本机私有配置

```sh
.venv/bin/python bin/setup_local.py --init
```

上述命令会从模板生成以下**已 `.gitignore`** 的本机文件（不会覆盖已有文件）：
- `.env`（权限 `0600`）：填入各自使用的账号 session 路径、数据库/AI 服务密钥与可选飞书看板配置，模板见 [`.env.example`](../.env.example)。
- `.control/accounts.local.json`：填入 `project_ref` 与对应 `user_id`（模板 [`accounts.template.json`](../.control/accounts.template.json)）。
- `.control/runtime.local.json`：填入本机 Node、CLI、AI CLI 与可选外部大材料路径（模板 [`runtime.template.json`](../.control/runtime.template.json)）。

完成后运行脱敏自检：

```sh
.venv/bin/python bin/setup_local.py --doctor
```

## 3. Skills、Demand 看板与离线门禁

- 项目内 [`.agents/skills`](../.agents/skills) 已随仓版本控制，运行 `.venv/bin/python bin/check_skill_lock.py` 可核对 [`skills-lock.json`](../skills-lock.json) 的全部哈希。
- 运行 `make check PYTHON=.venv/bin/python` 验证仓库忽略/凭据规则、Skills 哈希与可移植单元测试。
- 外部文献 PDF/DOCX、需求列表与任务归档统一放置在 [`workspace/`](../workspace/README.md)（除 `README.md` 外全部 `.gitignore`），用法见 [`docs/workspace/demand-board.md`](../docs/workspace/demand-board.md)。
