# `lciminer` 方法执行约定

本方法基于论文 *LCIMiner*（DOI `10.1021/acs.est.6c12624`，参考提交 `Wang-Yulong-XMU/LCIMiner@fa2166504c99d86d5af1738e6a0345ba5553eff3`）发表的五阶段工作流、三轴审计再生循环与归零反思（`"0"`）协议，采用**洁净室（clean-room）实现**，零逐字复制上游 `.py` 源码。

多产品研究中可以复用同一文档的原页和抽取记录。记录各表对应的产品、计量基准和适用范围。若缺少可抽取的表，指出未能覆盖的部分，不虚构三轴审计。

## 流程与留痕边界

1. **资料获取**：复用 `.agents/skills/` 中的 5 个默认纯操作技能采集公开企业报告、环评（EIA）、EPD、学术论文与技术规格书，区分 `access_restricted` 与 `not_disclosed`。
2. **Stage 1 (`paper_filter`)**：用 `prompts/audit_reflection_templates.json` 筛选候选文档，逐篇写入 `extraction/<doc_id>/filter.json`。
3. **Stage 2 (`table_extraction`)**：先跑 `python3 scripts/pdf_page_helper.py scan` / `render` 定位高密度 LCI 页面并导出图像或回退文本（无栅格化工具时 `render` 退出 `0` 并写入 `page_<n>.txt` 供宿主原生多模态阅读），提取结构化表格与同页上下文。
4. **Stage 3（三轴审计再生循环）**：对同版表稿与原页分别独立核查，支持新上下文时并行运行 `audit_numeric`、`audit_logic`、`audit_struct`，任一轴未通过即回灌 `AUDITORS FEEDBACK` 重提；每轮留存 `extraction/<doc_id>/audit_round_<k>.json`。
5. **Stage 4（LCI 重建与归零反思 `"0"`）**：按工序重建 LCI 并执行 `lci_reflection`（最多 3 次），仅当无任何未解问题时严格输出 `"0"`；留存 `lci_round_<k>.json` 与 `reflection_round_<k>.txt`。
6. **Stage 5 (`post_process_metadata`)**：统一地理、基准年、边界、功能单位、技术描述与数据缺口元数据。

## 天工链接与本地求解

- 按 `common-capabilities.md` 只读检索天工公开库，核验单位链（`flow → flowProperty → unitGroup`）与 `nonzeroCount > 0`。
- 在 `lci_linked.json` 中按委托填写 `methods` 列表（`id`、`version`）。调用编译器完成校验、聚合、TIDAS 生成与求解：

```sh
python3 scripts/lci_to_tidas.py compile \
  --lci extraction/<product>/lci_linked.json \
  --out-dir cases/<product> \
  --calculate
```

## 诚实与自治底线

- **严格 fail-closed**：三轴审计任一为 `false` 或 `reflection_result` 非 `"0"` 时，编译器拒绝静默通过；确需如实汇报未收敛状态时，仅可显式传 `--allow-unresolved` 并保留 `[UNRESOLVED AUDIT]` 标记。
- 清单反思次数按当前清单记录，与表格重提次数分开。超过 3 次的追加尝试在计算摘要标为 `reflection_limit_exceeded`，保留限额内最后一稿。
- **严禁伪造**：不得编造活动数据、排放因子、来源页码或伪造 `"0"` 反思结论；产物禁止写入个人家目录路径、密钥、凭据或指向工作区外的符号链接。
- **无保姆式代工**：Agent 按 [SKILL.md](.agents/skills/lciminer-extraction/SKILL.md) 自主推进提取、审计、反思、查库与交付 `{prepared.json,result.json,lcia_25.json}`、`lci_extraction_audit.csv` 与 `compile_summary.json`。
