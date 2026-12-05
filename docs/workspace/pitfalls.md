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

---

## 天工 CLI（`@tiangong-lca/cli`）契约与远端校验陷阱

### PIT-002｜`@tiangong-lca/cli@0.4.5` 远端引用 `version_outdated` 遮蔽与多联产 `<allocations>` 阻断

- **触发点**：运行 `tiangong-lca dataset process create --dry-run`、`dataset process save` 或 `validate --checks references`。
- **症状**：(1) 公开 `state_code=100` Flow 若在同账号下残留版本号更高的 `state=0/20` 旧草稿（或修订自身 `state=0` 草稿保留 `common:referenceToPrecedingDataSetVersion`），`remote-verify.js` 会按全部可见版本取最大值并误报 `version_outdated`；(2) `dataset process versions` 在长版本链或 `>=6` 并发下易触发 `20s` 超时 / `DATASET_READ_FAILED`；(3) 含多联产 `<allocations>` 的 Process 在 `create --dry-run` / `validate` 时可能命中已知上游缺陷。
- **别试的死路**：不要通过改新 UUID 破坏单 UUID 主线，也不要高并发轮询 `dataset process versions`。
- **直接用这招**：启用未验证参考流前用 `dataset flow get` / `versions` 核实无高版本 `0/20` 草稿遮蔽（或先清理陈旧遮蔽草稿 / 换洁净公共流）；写库走 `bin/persist_card.py` 的串行在线 `references` 预检；修订 `state=0` 草稿若遇 `referenceToPrecedingDataSetVersion` 误拦截，先带前序指针完成离线 `bin/check_package_closure.py` 留档，再按上游临时绕过说明披露后提交；多联产缺陷按 `blocked:upstream-cli-ref-bug` 建档隔离，不造假数据。
- **淘汰条件**：当上游 `@tiangong-lca/cli` 修复 `remote-verify.js` 对 `state_code=100` 过滤、前序自指及 `<allocations>` 校验并升级工具链后，删除本条。

### PIT-003｜`@tiangong-lca/cli@0.4.5` 参数传递与 JSON 输出信封约定

- **触发点**：编写或调用 CLI `0.4.5` 自动化脚本（`dataset ...` / `review submit`）。
- **症状**：(1) `dataset flow validate` 不支持 `--reference-documents`（仅 `process validate` 支持）；(2) 覆盖已有 `--output` 文件必须带 `--force`；(3) `dataset get --output <file>` 仅落盘数据集正文、不包含 `subject.modifiedAt`/`stateCode`（需从 stdout 信封 `data.subject` 读取）；(4) `dataset process validate --checks references` 的 stdout 列表默认截断（需 `--output <abs_path> --force` 读取完整对象，其顶层直接为 `validation`）；(5) `review submit` 仅接收 `--input <request.json>`，且 `"targets"` 必须为单元素数组 `[{"type":...,"id":...,"version":...}]`。
- **别试的死路**：不要对 `flow validate` 传 `--reference-documents`，不要在字符串上用 `"502"`/`"503"`/`"504"` 子串匹配错误（会误中 SHA-256 摘要），也不要向 `bin/launch.py` 手工猜测 `work/` 子目录相对路径（`bin/launch.py` 现已按调用者 CWD 自动转绝对路径，优先直接用 `bin/persist_card.py`）。
- **直接用这招**：统一通过 `bin/persist_card.py` 执行标准化预检、幂等落库、读回与 `--dry-run`；脚本内解析 CLI 输出严格按 JSON 结构字段（`outcome` / `error.code` / `blockers[].code`）判断。
- **淘汰条件**：当 CLI 后续主版本统一输出信封并固化在 `docs/tools/` 后，合并/删除本条。

### PIT-004｜`@tiangong-lca/cli@0.4.5` Process 写前 `PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED` 无细节失败

- **触发点**：`dataset process create`（含 `--dry-run`）与 `validate --checks references` 的写前 Flow 名称核对；CLI 对每个未覆盖的精确 Flow 引用以 20 路并发读取 `flows`，任一请求失败即整体失败、不重试。
- **症状**：回执 `status=failed`、`outcome=service`、`error.code=PROCESS_FLOW_NAME_EVIDENCE_LOOKUP_FAILED`，消息为通用文案，不含失败的 UUID/版本、交换路径或 HTTP 状态；同一卡此前写入的 Source 已成功落 `state=0`，形成“Source 已写、Process 未写”的部分完成状态。
- **别试的死路**：不要把它当作结果未知而禁止续跑（它发生在派发前，属确定失败）；不要改 Flow 引用或描述去“绕过”；不要换新 UUID 重建已写入的 Source。
- **直接用这招**：走 `bin/persist_card.py`，它已把该错误码列为派发前查找失败并自动退避重试（最多 5 次）；仍失败时保留卡片现场，下一次续跑会按 UUID/版本复用已存在且正文一致的 Source 草稿。上游诊断改进跟踪 [CLI #552](https://github.com/tiangong-lca/cli/issues/552)。
- **淘汰条件**：上游发布携带 `lookup_failures` 明细并对瞬时读取失败做重试的 CLI 版本、工作台升级工具链后删除本条。
