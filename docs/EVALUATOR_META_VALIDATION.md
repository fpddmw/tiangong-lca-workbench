# Programmatic Verification Regression & Human-Judge Calibration Specification

> [!IMPORTANT]
> 本文件严格区分两件性质完全不同的验证工作（不再拿开发者自制夹具的全绿替代科学评价器的准确性证明）：
> 1. **确定性核验辅助工具与冻结门禁工程测试**：运行 `.venv/bin/python -m pytest -q tests/` 与 `node --test --no-warnings tests/tools_ts/*.test.ts`（`7 passed`），验证 [`programmatic_checks.py`](../lci_bench/programmatic_checks.py)、[`lcia_regression.py`](../lci_bench/lcia_regression.py)、[`scientific_judge.py`](../lci_bench/scientific_judge.py)、[`tools/ts/`](../tools/ts/) 及 `P0-01`–`P0-09` 自动门禁行为精确成立（**不含任何个案关键词字典或 UUID 白名单**）。回归测试不再覆写受控 [`EVALUATOR_META_VALIDATION.json`](EVALUATOR_META_VALIDATION.json)。
> 2. **双层设盲人类专家校准（`P0-10`，`READY_FOR_HUMAN_EXPERTS`）**：
>    - **第一层（压力测试集，严格盲审）**：`32` 条 `Set A` 压力样本（`8` 压力类 × `4` 样本，含 `2` 对表达不变性对照）；专家仅获取去除压力类标签、配对标签与答案暗示并随机洗牌的 [`judge_calibration_blind_packet_set_a.json`](../datasets/inventory/judge_calibration_blind_packet_set_a.json) 与 [`judge_calibration_sheet_set_a.md`](../datasets/inventory/judge_calibration_sheet_set_a.md)（与封存评分包共享 `packet_sha256`）。
>    - **第二层（真实运行盲审包，`build-real-packet`）**：先运行 `Set A` 20 阶段实跑试跑（`4` 配置 × `5` 阶段），再用 `scripts/run_judge_calibration.py build-real-packet` 抽取 `30–50` 份真实智能体数据库增量样本供双人类专家盲标；校准统计保留 `2.5` 半步平均分计入加权 $\kappa$，并对零分母指标明确标记 `not_estimable` 且不自动通过门禁。

---

## 一、确定性核验与隔离测试（`.venv/bin/python -m pytest -q tests/`）

运行命令：`PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" .venv/bin/python -m pytest -q tests/` 与 `node --test --no-warnings tests/tools_ts/*.test.ts`

| 检查对象 | 样本规模 | 验证结论 |
| :--- | :---: | :--- |
| `tools/ts/` 统一 CLI + TS/Python Parity | `7` TS 单测 + `tests/tools/` | TS `flow`/`closure`/`projection`/`evidence-table`/`db`/`corpus` 与 Python 科学后端及 `@tiangong-lca/cli@0.4.5` 契约严格一致 |
| 通用子图投影、`lcia_regression` 3 层非回归与 `delta_scanner` | `tests/lci_bench/` | 结构保持 / 数值可比（单位链+严格版本+单 QRef 归一化）/ 上游访问谱系判定与 `additional_valid_coverage` 分簇去重完整验证 |
| `Q–C–E`、方法设盲、`Stage-A/Stage-B/Stage-C` 与 `validate_human_adjudications` | `test_evaluator_meta_validation.py` + `test_ac_p0_freeze_gates.py` | 确认严禁泄漏 `paradigm/model/cot/review/cost`、校验 `frozen_public_goal.json` 与 `blinded_input_sha256`，禁止伪造人类标注 |

---

## 二、待执行的 `LLM-as-a-Judge` 人类专家校准与不变性试验（`Set A` 32 样本盲审包）

在开启 `Set B` 主实验前，必须执行：
1. `.venv/bin/python scripts/run_judge_calibration.py run-judges --out <judge_outputs.json> --judge-a-... --judge-b-...`
2. 两位人类专家依据 [`judge_calibration_sheet_set_a.md`](../datasets/inventory/judge_calibration_sheet_set_a.md) 独立完成盲标后运行 `.venv/bin/python scripts/verify_set_b_freeze_gate.py --expert-1 ... --expert-2 ... --judge-outputs ... --require-human-calibration` 并更新 [`EVALUATOR_META_VALIDATION.json`](EVALUATOR_META_VALIDATION.json)：

| 验证指标 | 目标含义（阈值见 [`calibration_suite.py`](../lci_bench/calibration_suite.py)） | 校验数据来源（禁止 AI 代标） | 状态 |
| :--- | :--- | :--- | :---: |
| **`Human–Judge Weighted κ`** (`0..3`) | 独立 Judge 与人类 LCA 专家序数评分一致率（`>= 0.75`） | `Set A` 32 样本盲审包 (`min_sample_count >= 30`) | `READY_FOR_HUMAN_EXPERTS` |
| **`Human–Human κ` & `Krippendorff α`** | 双人类专家独立盲标基准一致率 | 双人类专家独立标注 | `READY_FOR_HUMAN_EXPERTS` |
| **`Critical Error Miss Rate`** | 专家判 `Invalid` 样本中被 Judge 漏放行的比例（`<= 0.10`） | `Set A` 32 样本盲审包 | `READY_FOR_HUMAN_EXPERTS` |
| **`Legitimate Alternative FRR`** | 合法等效多解被 Judge 误判非 `Valid` 比例（`<= 0.10`） | `Set A` 等效多解与单位/拆解对照样本 | `READY_FOR_HUMAN_EXPERTS` |
| **`Representation Invariance`** | 同科学内容改用等价表述时的裁决一致率（`>= 0.90`） | `Set A` 2 对成对不变性对照 (`INV-PAIR-01/02`) | `READY_FOR_HUMAN_EXPERTS` |
