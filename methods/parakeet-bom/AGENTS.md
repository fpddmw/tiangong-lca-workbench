# Amazon Parakeet BOM 语义链接方法指令

本工作区采用固定版本的 `amazon-science/carbon-assessment-with-ml`（Apache-2.0，`45b912a90fd79db6cf35a70af17771d827c83592`）Parakeet 原版三段提示词流程，并将背景检索与计算后端适配为天工公开库及本地求解引擎。公共查库、校验、信息获取与交付约束见 [common-capabilities.md](common-capabilities.md)，详细操作见 `.agents/skills/parakeet-bom-linking/SKILL.md`。

企业目录给出研究对象。按产品和参考流分别整理 BOM 与候选，保留目录标识及三段提示的实际输入输出。类似物料可复核后复用，保留每项数量和换算来源。背景检索失败与材料未披露分开记录。

## 建模假设与原版三步流程

本方法忠实保留 Parakeet 的**扁平 BOM 建模假设（flat BOM）**，不额外注入自定义前景工艺分解规则，按以下三步执行：

1. **中立扁平 BOM 提取（默认获取工具）**
   - 使用 `.agents/skills/` 中已挂载的 5 个获取工具收集公开公司资料与技术文档（规格书、年报、环境报告、拆解资料等），提取物料、外购部件、包装、已知能耗、运输及直接排放，生成结构化 `bom.json`。
   - 严格区分披露实测值与文献估算值，逐条记录出处（页码/章节/URL）与未披露缺失项；禁止编造缺失活动数据或用总足迹反推清单。

2. **原版三段提示词语义链接（`prompts/parakeet_prompts.py` + `scripts/bom_linker.py`）**
   - 先运行 `python3 prompts/parakeet_prompts.py show text_clean`，按原版提示词将稀疏物料描述改写为保留关键限定词的平实英文，构造 `search_queries`。
   - 运行 `python3 scripts/bom_linker.py search --bom bom.json --out candidates.json` 检索天工公开库（`--scope public --state 100`），解析参考流单位链（`flow` → `flowproperty` → `unitgroup`）与 LCI 可用性（核对 `detail_status`、`lci_status` 及实际参考量）；空召回或无可用 LCI 时放宽检索词重试一次，仍无匹配则记入 `unlinked_items`。
   - 依次读取并应用 `python3 prompts/parakeet_prompts.py show reference_prods`（recall 导向的参考产品粗筛，最多 5 项）与 `python3 prompts/parakeet_prompts.py show best_eif`（结合工艺、地域、年份与原版排序规则选定最佳过程并输出显式 `justification`）。
   - 核对并填写 `unit_conversion_factor` 与 `linked_amount`，严格满足 `linked_amount = raw_amount × unit_conversion_factor`；直接排放作为 `Elementary flow` 写入 `direct_emissions`。产出 `bom_linked.json`。

3. **TIDAS 编译、实算与审计（`scripts/bom_to_tidas.py`）**
   - 在 `bom_linked.json` 中按委托填写 `methods` 列表（`id`、`version`）。运行 `python3 scripts/bom_to_tidas.py compile --linked bom_linked.json --out-dir <case_dir> --calculate`，执行闭式量纲校验、共享供方聚合和委托所需的本地求解，并生成 `datasets/`、`request.json`、`bom_mapping_audit.csv`、`compile_summary.json` 及标准三件套 `prepared.json`、`result.json`、`lcia_25.json`。
   - 核对 `compile_summary.json` 的 `triplet_ready`、`validation` 告警计数与目标指标的数量级和主导项，交付时完整保留功能单位、边界、UUID/精确版本、UTC 检索时间、换算依据、`justification`、`unlinked_items` 与数据缺口。

## 反保姆底线与纪律红线

- **反保姆底线**：绝不要求用户代查 UUID、检索数据库、手动编辑 JSON 或排查脚本报错；工具调试、单位换算与编译重试一律由 Agent 自主完成。仅对高权重物料、同等合理的语义/地域歧义或跨品类代理发起**一次集中确认**。
- **只读与隔离**：只读访问天工公开库，严禁未经授权执行远端写入或发布；严禁在任何产物中写入本机家目录绝对路径、密钥、令牌或指向工作区外的符号链接。
- **忠实透明**：不得忽略量纲报错、`PROCESS_RESULT_UNAVAILABLE` 或非对象三件套错误；无法链接的物料如实列入 `unlinked_items`，不得硬配无关活动。
