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
- `.control/runtime.local.json`：选择宿主配置、服务与可选外部资料路径。Node、CLI 和 Foundry 默认读取仓库锁定的安装位置（模板 [`runtime.template.json`](../.control/runtime.template.json)）。

完成后运行脱敏自检：

```sh
.venv/bin/python bin/setup_local.py --doctor
```

## 安装锁定工具链

从仓库根目录执行。按 [toolchain.json](toolchain.json) 的 Node 版本取本机平台的官方 Node 发行包，核对同版 SHASUMS256.txt，将发行包解压到 `.toolchain/node/<版本>/`。下面的命令使用该 Node 自带的 npm、三个已提交的包锁和已采纳的 Foundry 清单。

```sh
set -e
node_bin=$(python3 -c "import json,pathlib; print(pathlib.Path(json.load(open('installation/toolchain.json'))['node']['path']).resolve().parent)")
export PATH="$node_bin:$PATH"
for tool in cli ai_cli foundry_runtime_cli; do
  npm ci --prefix "installation/$tool" --ignore-scripts --no-audit --no-fund
done
python3 - <<'PY'
import hashlib, json, pathlib, urllib.request
pin = json.loads(pathlib.Path("installation/toolchain.json").read_bytes())["foundry_manifest"]
target = pathlib.Path(".toolchain/manifests") / (pin["sha256"] + ".json")
target.parent.mkdir(parents=True, exist_ok=True)
with urllib.request.urlopen(pin["url"], timeout=60) as response:
    data = response.read()
if hashlib.sha256(data).hexdigest() != pin["sha256"]:
    raise SystemExit("Foundry manifest digest mismatch")
target.write_bytes(data)
import subprocess
tools = json.loads(pathlib.Path("installation/toolchain.json").read_bytes())
subprocess.run([tools["node"]["path"], tools["foundry_runtime_cli"]["path"], "runtime", "ensure",
                "--manifest", str(target.resolve()), "--manifest-sha256", pin["sha256"],
                "--cache-dir", str(pathlib.Path(".runtime").resolve())], check=True)
PY
python3 bin/launch.py --role research cli --version
python3 bin/launch.py --role research ai --version
if [ ! -f work/.foundry/workspace.json ]; then
  python3 bin/launch.py --role research foundry workspace init --workspace "$PWD/work" --json
fi
python3 bin/launch.py --role research foundry doctor --workspace "$PWD/work" --json
```

## 3. Skills、Demand 看板与离线门禁

- 项目内 [`.agents/skills`](../.agents/skills) 已随仓版本控制，运行 `.venv/bin/python bin/check_skill_lock.py` 可核对 [`skills-lock.json`](../skills-lock.json) 的全部哈希。
- 运行 `make check PYTHON=.venv/bin/python` 验证仓库忽略/凭据规则、Skills 哈希与可移植单元测试。
- 外部文献 PDF/DOCX、需求列表与任务归档统一放置在 [`workspace/`](../workspace/README.md)的运行与资料子目录，用法见 [`docs/workspace/demand-board.md`](../docs/workspace/demand-board.md)。

矩阵核验所用 EF 3.1 保护索引已随 Git 仓打包至 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](../.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz)；离线检查会自动按 [共享策略](../.control/policy.json) 中的 SHA-256 核对文件内容，无需手动放置本机副本。可选的完整 EF 3.1 源数据包可放在 `workspace/references/ef31-protection/` 或 `.control/runtime.local.json`。安装与接续 DSH、Devin 宿主的入口见[生产宿主](../docs/tools/production-host.md)。
