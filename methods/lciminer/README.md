# `lciminer`（多模态 LCI 提取与审计反思方法）

本目录将 *Environmental Science & Technology* 2026 论文配套项目 `Wang-Yulong-XMU/LCIMiner`（DOI `10.1021/acs.est.6c12624`）所发表的五阶段多模态提取、三轴审计再生循环与归零反思（`"0"`）协议，以**洁净室（clean-room）方式**适配为本仓独立可运行的 `lca-method/1` 方法。

## 来源与许可边界

- 上游仓库：`https://github.com/Wang-Yulong-XMU/LCIMiner`
- 参考 commit：`fa2166504c99d86d5af1738e6a0345ba5553eff3`
- DOI：`10.1021/acs.est.6c12624`
- 上游许可状态：`unspecified_public_academic_repo`（GitHub 公开仓库未附显式 LICENSE 文件）
- **洁净室实现声明**：本目录**未逐字复制任何上游 `.py` 源码**，仅依据公开论文与仓库描述独立重实现五阶段工作流、三轴审计逻辑、归零反思门控及天工桥接脚本。完整边界见 [UPSTREAM.json](UPSTREAM.json)。

## 目录结构

- `method.json`：`lca-method/1` 清单（启用默认 5 个信息获取技能，不挂载操作台辅助二进制）。
- `UPSTREAM.json`：来源、DOI、许可状态与适配边界元数据。
- `AGENTS.md`：原生宿主执行约定与诚实底线。
- `prompts/audit_reflection_templates.json`：通用化（`{enterprise}` / `{product}` / `{boundary}` / `{functional_unit}`）8 阶段提示词模板。
- `.agents/skills/lciminer-extraction/SKILL.md`：五阶段多模态提取与天工 CLI 链接求解技能。
- `scripts/pdf_page_helper.py`：Python 3.9+ PDF 页面扫描与渲染辅助脚本（`fitz` / `pypdf` / `pdftoppm` 均为可选依赖；缺失栅格化工具时优雅回退文本并退出 `0`）。
- `scripts/lci_to_tidas.py`：纯标准库（Python 3.9+）TIDAS 编译器与指定指标的离线求解封装。

## 相对上游的改编边界

| 上游模块 | 本仓替代方式 |
| --- | --- |
| 水产养殖硬编码提示词 | 参数化模板 `{enterprise}` / `{product}` / `{boundary}` / `{functional_unit}` |
| 外部 PDF / 文献收集脚本 | 复用默认 `infra/acquisition-skills/` 5 个纯操作获取工具 |
| 专有 VLM + 图像切页依赖 | 宿主原生 PDF/多模态阅读 + `scripts/pdf_page_helper.py`（无栅格化器时回退 `page_<n>.txt`） |
| 静态表格产出 | 天工 CLI 公开库只读查库 + `scripts/lci_to_tidas.py` 按指定指标离线求解 |

## 轨迹产物与五阶段留痕

按文档与产品保留在 `extraction/` 下：

- `extraction/<doc_id>/filter.json`：Stage 1 文档筛选结论（`is_lci_data_present`）
- `extraction/<doc_id>/scan.json` 与 `pages/`：Stage 2 高密度 LCI 页面打分与渲染/文本清单
- `extraction/<doc_id>/audit_round_<k>.json`：Stage 3 三轴审计（`numeric` / `logic` / `struct`）与再生记录
- `extraction/<doc_id>/lci_round_<k>.json` 与 `reflection_round_<k>.txt`：Stage 4 分阶段 LCI 重建与归零反思输出（上限 3 次，严格以 `"0"` 通过）
- `extraction/<product>/lci_linked.json`：完成 Stage 5 元数据统一与天工 UUID/单位换算核验的输入清单

## CLI 用法

```sh
# 1) 扫描高密度 LCI 页面并渲染（无栅格化器时回退文本并 exit 0）
python3 scripts/pdf_page_helper.py scan --pdf <file.pdf> --out extraction/<doc_id>/scan.json --top 10
python3 scripts/pdf_page_helper.py render --pdf <file.pdf> --pages 1,3 --out-dir extraction/<doc_id>/pages

# 2) 编译审计后的 LCI 并按指定指标离线求解
python3 scripts/lci_to_tidas.py compile \
  --lci extraction/<product>/lci_linked.json \
  --out-dir cases/<product> \
  [--local-datasets-dir <dir>] \
  [--calculate] \
  [--allow-unresolved]
```

关键校验规则：

- 强制校验 `audit_status` 三项严格布尔值（`numeric_passed`、`logic_passed`、`struct_passed`）、非布尔正整数 `reflection_attempts >= 1` 与字符串 `reflection_result`。任一审计为 `false` 或 `reflection_result != "0"` 时默认拒绝编译；显式传 `--allow-unresolved` 会在 `compile_summary.json` 记为 `"unresolved"` 并在 `model.json` / `assembly_process.json` 名称前追加 `[UNRESOLVED AUDIT]`。
- 严格校验 UUID、`NN.NN.NNN` 版本、有限数值、单位换算等式、流方向约束（`Product flow → Input`、`Waste flow → Output`、`Elementary flow` 禁带 `process_uuid`/`process_version`），并在 `lci_extraction_audit.csv` 保留全部未聚合行及 `source_doc`/`source_page`/`source_table`。
- 在输入 JSON 中用 `methods` 列出委托要求的 `{id, version}`。单碳委托只列气候变化项。历史文件名 `lcia_25.json` 同样用于单项结果，以返回的标识和版本确认口径。 清单反思超过三次时单列超限尝试，表格重提另记。
- 每次编译先清理残留 `datasets/local/`；传 `--calculate` 时按指定方法求解，省略方法时解析全部 25 项 EF3.1 方法，执行 `prepare → calculate → calculation result --kind lcia`，输出平铺 `{prepared.json,result.json,lcia_25.json}` 并中和 `outputDirectory`。
