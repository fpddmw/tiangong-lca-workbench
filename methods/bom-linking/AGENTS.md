# Two-Stage Semantic BOM & Activity Linking 方法指令

本工作区采用**两阶段语义物料清单与活动链接（Two-Stage Semantic BOM & Activity Linking）**方法，将公开技术资料中的产品物料清单（BOM）映射至天工公开背景库并完成本地 25 轴 EF3.1 LCIA 求解。公共查库、校验、信息获取与交付约束见 [common-capabilities.md](common-capabilities.md)，核心操作流程见 `.agents/skills/bom-semantic-linking/SKILL.md`。

## 四阶段执行流程

1. **BOM 与直接清单提取（资料溯源）**
   - 从 `task.md`、`inputs/` 及允许获取的公开规格书、年报、技术手册、拆解报告中提取产品结构与活动数据：原材料、外购件、包装材料、已知制造能耗、运输与直接排放。
   - 明确区分**实测/披露值**与**文献/行业估算值**，逐条保留出处（页码/章节/URL）与未披露缺失项；禁止编造缺失活动数据或用总足迹反推清单。
   - 产出结构化 `bom.json`（格式见 `README.md`）。

2. **Stage 1：语义扩写与候选召回**
   - 将稀疏采购名、型号缩写或厂内简称扩写为规范英文物料名、典型工艺路线、等级/纯度、目标地域与预期参考单位，形成 1–3 条互补检索词（`search_queries`）。
   - 调用 `python3 scripts/bom_linker.py search --bom bom.json --out candidates.json` 批量检索天工公开库（`--scope public --state 100`），去重后拉取前 `--top-details` 个候选的精确元数据、参考流单位链（`flow` → `flowproperty` → `unitgroup`）与 LCI 健康度（`nonzeroCount`）。
   - 若某条目返回空集或均无可用 LCI，调整工艺/上位类别词再召回一次；仍无匹配时记入 `unlinked_items`，不得硬配无关活动。

3. **Stage 2：语义重排、量纲核对与 HITL 确认**
   - 逐条对照候选卡片重排：工艺路线匹配度、材料牌号/纯度、地域代表性、参考年份、参考流类型（`Product flow` / `Waste flow` / `Elementary flow`）、参考单位与 LCI 健康度（优先 `nonzeroCount > 0` 且无 `PROCESS_RESULT_UNAVAILABLE`）。
   - 显式核算并填写 `unit_conversion_factor` 与 `linked_amount`，严格满足 `linked_amount = raw_amount × unit_conversion_factor`；若涉及质量/体积/能量/件数换算，须在 `rationale` 中写出密度、单重或热值依据。
   - 对**高权重条目**（估计质量/能耗占比高）、**语义歧义条目**或**大跨度地域/工艺代理**，向用户发起**一次集中、简洁的确认**（列出物料、备选工艺/地域与建议项）；绝不要求用户代查 UUID、写 JSON 或手动调参。
   - 产出 `bom_linked.json`，并将未匹配项与边界缺口如实列入 `unlinked_items`。

4. **编译、25 轴实算与交付复核**
   - 调用 `python3 scripts/bom_to_tidas.py compile --linked bom_linked.json --out-dir <case_dir> --calculate` 生成：
     - `datasets/` 下合法 TIDAS JSON（模型、装配过程、产品流、流特性、单位组）；
     - `request.json`、`bom_mapping_audit.csv` 与 `compile_summary.json`；
     - 标准求解三件套：`prepared.json`、`result.json`、`lcia_25.json`（默认解析全部 25 项已安装 EF3.1 方法）。
   - 同一 `(process_uuid, process_version, flow_uuid, flow_version, direction)` 被多条 BOM 引用时，脚本会自动聚合为单一交换以防止矩阵重复连接，并在 `bom_mapping_audit.csv` 中保留全部原始行。
   - 核对 `compile_summary.json` 中的 `validate` 问题计数与 25 轴 LCIA 可解释性（数量级、主导物料贡献、异常负值或零值），按 `common-capabilities.md` 整理交付说明：功能单位、参考期、系统边界、背景 UUID/精确版本、关键假设、换算依据、未匹配项及数据缺口。

## 纪律红线

- 只读使用天工公开库，严禁未经授权执行远端写入、保存或发布操作。
- 严禁在任何产物中写入本机家目录绝对路径、密钥、令牌、会话文件或外部符号链接。
- 禁止忽略 `bom_to_tidas.py` 的量纲校验报错或 `PROCESS_RESULT_UNAVAILABLE` 告警；缺数须如实标注为边界缺口。
- 每次引用公开数据集均须记录访问时间（UTC）、UUID 与精确版本号（如 `01.00.000`）。
