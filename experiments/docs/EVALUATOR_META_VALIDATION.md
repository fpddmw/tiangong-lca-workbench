# Programmatic Verification Regression & Human-Judge Calibration Specification

> [!IMPORTANT]
> 本文件严格区分两件性质完全不同的验证工作（不再拿开发者自制夹具的全绿替代科学评价器的准确性证明）：
> 1. **确定性核验辅助工具的工程回归测试（已完成，`28/28`）**：利用 `Set A` `28` 套结构化夹具，检验 [`programmatic_checks.py`](../lci_bench/programmatic_checks.py) 的 Schema、引用、不可变版本、$T_{\text{pin}}$ 保护、单位量纲链、基本流方向、算术质量账本、有适用限度声明的无环子图近似投影、局部直接排放 EF 3.1 气候表征估计与 `delta_scanner` 是否准确提取客观事实（**不含任何个案关键词字典或 UUID 白名单**）。
> 2. **方法设盲独立 `LLM Judge` 的人类专家校准与表达不变性验证（待 `Set A` 实跑校准执行，`[ ]`）**：按照 [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md) 对 `Set A` `30–50` 个多范式真实及对照产出做双专家盲标，实测真实评价偏差与一致性后方可锁盘测试 `Set B`。

---

## 一、确定性核验辅助工具回归验证（`Set A` `28` 套工程夹具）

运行命令：`python3 -m unittest discover -s experiments/lci_bench/tests -v`

| 检查对象 | 样本规模 | 验证结论 |
| :--- | :---: | :--- |
| `check_state_closure(require_manifest=False)`（原生 TIDAS 优先、物理红线、`T_pin`） | `28` 套（`4` Set A 包 × `7` 状态） | `28/28` 与预期硬门禁开关（`state_gate_ok`）精确吻合；历史缺陷类夹具 `03_historical_defect` 精准捕获参考流/版本/单位/污染违规 |
| 通用子图边界消元投影与 `delta_scanner` | 全 `28` 套 + 单元测试 | 正确投影串联多工序（含 `07_unforeseen_novel_valid`）而不需任何硬编码个案词典；正确识别额外新增 `Process`/`LifecycleModel` 交由 Judge 四分类 |
| `Q–C–E`、方法设盲、`Stage-A/Stage-B` 防锚定与校准统计单测 | `lci_bench/tests` 全套 | 确认严禁泄漏 `method_name/author_cot/reviewer_pass/cost`；确认 `Stage A` 不包含 `non_exclusive_reference_instance`；确认偏差校正置信区间计算正确 |

---

## 二、待执行的 `LLM-as-a-Judge` 人类专家校准与不变性试验方案（`Set A` 实跑门禁）

在开启 `Set B` 主实验前，必须按 [`FREEZE_CHECKLIST.md`](FREEZE_CHECKLIST.md) `P-02` 完成以下实证校准并更新本报告：

| 验证指标 | 目标含义 | 校验数据来源（禁止开发者自制夹具冒充） | 状态 |
| :--- | :--- | :--- | :---: |
| **`Human–Judge κ` / `Weighted κ` / `Krippendorff α`** | 独立 Judge 与人类 LCA 专家在四项分类质量准则与五态目标裁决上的一致率（含加权 κ 与序数 α） | `Set A` `30–50` 个真实多范式产出盲标 | `[ ]` 待校准 |
| **`Human–Human κ`** | 双人类专家独立盲标基准一致率 | `Set A` 校准子集 + `Set B` 重叠盲审子集 | `[ ]` 待校准 |
| **`Judge–Judge κ`** | 两家异构模型家族 Judge 间稳定性 | `Set A` 全部样本 & `Set B` 全量统计 | `[ ]` 待校准 |
| **`FAR` / `FRR` / `Critical Error Recall`** | Judge 误放行无效资产率、误拒有效资产率及致命错误召回率 | 以人类专家盲标为真值计算 | `[ ]` 待校准 |
| **`Method-Conditioned Bias`** | Judge 是否对特定方法产出风格（如长文本/特定拆解）系统偏高 | 分方法分层随机盲审残差检验 | `[ ]` 待校准 |
| **`Representation Invariance`** | 同科学内容改用等价流 UUID、`1 kg` vs `1000 kg`、1-Process vs 2-Process 时裁决一致性 | `Set A` 成对表达不变性对照集 | `[ ]` 待校准 |
