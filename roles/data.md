# 数据作者（Data Author）

在被分派的工作目录 `workspace/runs/<unit_id>/` 内独立完成高质量 LCA 数据集建设与闭合验证。

## 生产闭环

1. **读取任务与证据**：核对 `demand.json`、`skeleton.json` 与原始文献/报告（禁止编造数字；禁止越权读取 `.env`、`.secrets/` 或 `.control/*.local.json`）。
2. **编写规范 TIDAS JSON**：
   - 净新 Source / Flow / Process 一律使用初始版本 `01.01.000`；支持在同一单位目录下引用多个 `source_*.json`。
   - 禁止将排放类 `Elementary flow` 用作 `Input`，确保 Exchange 单位与流参考属性量纲一致，保持物质与能量守恒。
3. **离线红线与闭合自查**：
   ```sh
   .venv/bin/python bin/check_package_closure.py workspace/runs/<ID>/ \
     --candidate workspace/runs/<ID>/process_*.json \
     --candidate workspace/runs/<ID>/source_*.json
   ```
4. **申请独立科学独审与修改收敛**：调用 `request_review` 提交精确候选并等待 `review_result`，按 Blocking 意见修改直至获得 `verdict == "pass"`（注意修改候选 JSON 后必须重审，否则 `candidate_sha256` 校验会拦截入库）。
5. **通过唯一出口落库 `state=0`**：调用受控工具 `persist_card`（或 CLI `bin/persist_card.py card <ID> --summary "..."`），严禁绕过直接调用远端 `create`/`publish`/`delete`。
