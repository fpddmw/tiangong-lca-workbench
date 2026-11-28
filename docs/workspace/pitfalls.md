# 开源避坑索引（活体索引，升级即删）

> [!NOTE]
> **文档状态**：活跃主线（活体避坑索引） ｜ **目标读者**：执行 Agent 与仓库维护者 ｜ **适用范围**：跨机器、跨作者普适的开源共性坑（严禁写入凭据或单机私有路径） ｜ **关联入口**：[摩擦记录与防重踩规则](knowledge.md#friction-pitfalls)、[摩擦记录模板](templates/friction-log.md)、[材料保管](materials.md#placement)

## 收录与淘汰铁律

1. **开源与本机严格隔离**：本页仅收录跨机器共性坑；本机环境、账号或特定宿主兼容坑一律留在 `.gitignore` 下的 `workspace/references/local-pitfalls.md`。
2. **极简四段式，禁写流水账**：每条只写 **触发点 → 症状 → 别试的死路 → 直接用这招 → 淘汰条件**。
3. **L1 根治即删**：一旦问题通过代码修复、受控依赖补齐或确定性门禁在仓库内彻底消除，**立即从本页删除**，防止避坑列表无限膨胀。

---

## 工具与环境校验

### PIT-001｜`check_links.py` 在 `.venv` 下缺 `markdown_it`

- **触发点**：[roles/maintainer/scripts/check_links.py](../../roles/maintainer/scripts/check_links.py)
- **症状**：运行 `.venv/bin/python roles/maintainer/scripts/check_links.py ...` 时因 `.venv` 未安装 `markdown-it-py`（[requirements-dev.txt](../../requirements-dev.txt) 当前仅锁定 `jsonschema`）退出。
- **别试的死路**：不要反复重跑 `.venv/bin/python`，也不要未经依赖评审随意往 `requirements-dev.txt` 塞未锁定的第三方包。
- **直接用这招**：改用已安装 `markdown_it` 的系统 `python3 roles/maintainer/scripts/check_links.py ...`（脚本已补 L2 就地报错提示）；若系统亦缺包，再按报错提示安装 `markdown-it-py`。
- **淘汰条件**：当 `markdown-it-py` 正式纳入受控开发依赖，或 `check_links.py` 改为零外部依赖后，删除本条。
