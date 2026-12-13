# ICML 2027 Application-driven ML：科研立项审计结论与整改清单（Freeze Gate Ledger）

> **审计基准版本**：仓库 `fpddmw/tiangong-lca-workbench` · 分支 `icml-experiments` · Commit [`6651c789d2457f4bad1e1984fc1854e26618d3c4`](https://github.com/fpddmw/tiangong-lca-workbench/commit/6651c789d2457f4bad1e1984fc1854e26618d3c4)  
> **模拟 AC 总结论**：**Conditional Go（有条件立项）** — 方向与核心科学命题（持久化数据库中的领域科学智能体：知识、可验证反馈与非破坏演化）立得住，但冻结 Commit `6651c78` 尚存在 10 项阻塞性问题（`P0-01`..`P0-10`）与 11 项方法/指标严谨性缺陷（`P1-01`..`P1-11`），必须在正式开跑 Set B 实验前全部修复并提交可核验的代码/测试证据。

---

## 一、论文核心定位与实验矩阵（依据 AC 建议锁定）

- **拒绝包装成**：*"We propose a novel multi-agent framework / skill-enhanced agent for automated LCA."*
- **锁定主叙事**：***Scientific Agents in Persistent Databases: Domain Knowledge, Verifiable Feedback, and Non-Destructive Knowledge Evolution***
- **主实验核心矩阵（5+1 能力控制阶梯，配合跨阶段 `Arm A / B / C` 与 `D⁺ / D⁻` 因果演化）**：
  1. `Generic-Native`（通用原生强基线：仅 `corpus/`、`db/`、中性读写提交 CLI 与通用 Python）
  2. `TianGong-Tool-Only`（开放领域工具 + 科学反馈，无 Skills）
  3. `TianGong-Native-Stock`（工具 + 上游继承的 16 个基础 Skills，无新增 3 个工作流 Skills，**主实验必跑**）
  4. `TianGong-Native-NoScientificFeedback`（Tools[含CRUD/flow/db/corpus/官方CLI] + 19 Skills，**剥离 `closure`/`projection`/`impact-probe` 等科学反馈**）
  5. `TianGong-Native`（完整天工领域环境：工具 + 科学反馈 + 19 Skills）
  6. `TianGong-Native-Audit`（`TianGong-Native` + 强制闭包门禁 + 只读独立审阅）
- **明确边界**：工具栈诚实表述为「统一 TypeScript CLI 接口 + 离线领域运行时 + Python 科学计算后端」，不把混合后置 Python 模块表述为纯 TS；统计以独立 Episode / Cluster 为单位做配对比较与 Cluster Bootstrap。

---

## 二、Set B 开跑前强制验收清单（10 项 P0 Freeze Gate）

> 校验脚本：`.venv/bin/python scripts/verify_set_b_freeze_gate.py`

| 编号 | 门禁项 | 核心整改要求 | 当前状态 | 验收证据 / 测试 |
| :--- | :--- | :--- | :---: | :--- |
| **`P0-01`** | 历史个案规则彻底净化 | 清空 `domain/guardrails/flow-guardrails.json` 中 `banned_generic_waste_*`、`forbidden_held_m3_flows`、`poisoned_providers`、`excluded_flows`；移除 `tools/ts/src/guardrails.ts` 与 `lci_bench/checks/flow_registry.py` 硬编码兜底；清除 Skills 参考中的历史个案 UUID | `[x]` PASS | `scripts/audit_leakage_and_rules.py` + `verify_set_b_freeze_gate.py` |
| **`P0-02`** | 真运行时能力隔离 | `tiangong_tools_enabled` / `scientific_feedback_enabled` 改为 fail-closed；`lci_bench/__init__.py` 与 `cli_db`/`cli_commit` 懒加载解耦；Seatbelt 显式拒绝内部科学/评测模块（含 `__pycache__`）、`domain/`、`tests/`、`pool_adapters/` 与 `sandbox_store/delta_scanner.py`；新增 `TianGong-Native-NoScientificFeedback` | `[x]` PASS | Seatbelt 正负向导入、`NoScientificFeedback` CLI/队列与 `test_tiangong_capabilities.py` |
| **`P0-03`** | 公开任务与输入不可变性 | 将 `public_goal.json` 与 `pre_revision_candidates` 加入 Seatbelt `immutable` 不可写列表；控制侧保存 `frozen_public_goal.json` 与全量 `frozen_input_hashes`（含 `corpus/docs/*` 与 `pre_revision_candidates/*`）；运行与评价器均校验哈希 | `[x]` PASS | `test_ac_p0_freeze_gates.py` + `verify_set_b_freeze_gate.py` |
| **`P0-04`** | Set B 真实清单冻结 | 新增 `scripts/sync_frozen_roster.py` 从磁盘实盘任务自动生成并校验 `docs/active_benchmark_roster.json`（9 Episode / 16 Stage / 55 Target），排除 3 个未就绪候选，修正 `EP08-T03` 可识别性统计与 SHA-256 锁定 | `[x]` PASS | `scripts/sync_frozen_roster.py --check` + `verify_set_b_freeze_gate.py` |
| **`P0-05`** | 开放式科学决策与 `identifiable` | 保留固定总分母与预判标签，`scientific_judge.py` 解析并协调 `evidence_adjudicated_identifiability` 与 `identifiability_conflict`，区分 `upstream_blocked` 与误拒建，并列输出 `fixed_reference_label_sensitivity` | `[x]` PASS | `evaluator_core.py` + `scientific_judge.py` + `test_ac_p0_freeze_gates.py` |
| **`P0-06`** | Manifest 保护范围不变性 | 移除 `g1_g4_evaluator.py` 依据 Agent `submission_manifest.json` 动态扩充 `T_pin_protected_consumers` 的逻辑；阶段保护集（含 `diagnostic_checkpoint` 与 `healthy_control_keys`）在 `prepare_stage_run()` 阶段前全量冻结 | `[x]` PASS | `test_ac_p0_freeze_gates.py` + `verify_set_b_freeze_gate.py` |
| **`P0-07`** | LCIA 科学非退化真实性 | 拆分为结构保持 / 数值可比 / 科学非退化三层；单 QRef 按 `1.0` FU 归一化；移除 `total_biosphere_magnitude` 退回；缺失单位/版本回退/歧义/截断记为 `unverified`；基于上游访问谱系判定 shift；修复 `climate_change_kg_co2e` 连线 | `[x]` PASS | `lcia_regression.py` + `experiment_runner.py` + `test_ac_p0_freeze_gates.py` |
| **`P0-08`** | 防泄漏与运行前硬门禁 | `prepare_stage_run()` 与 `execute_stage_run()` 默认均执行真实 `preflight()`（`require_preflight=True`）；运行前后核验输入快照与记录 `network_policy`；Seatbelt 严格阻断 `ef31` 与内部状态 | `[x]` PASS | 8 组 `preflight` 矩阵 + Seatbelt 负向测试 |
| **`P0-09`** | 跨阶段状态继承强制谱系 | `scripts/run_experiment.py` 与 `experiment_runner.py` 写入并 fail-closed 校验 `control_dir/state_lineage.json`（覆盖 Arm B/C：`episode_id`, `paradigm_key`, `replicate_id`, `arm`, `stage_id`, `parent_stage_id`, `base_snapshot_sha256`, `parent_state_sha256`, `arrival_delta_sha256`, `result_state_sha256`） | `[x]` PASS | `test_ac_p0_freeze_gates.py` + `verify_set_b_freeze_gate.py` |
| **`P0-10`** | 多 Judge 独立专家效度校准 | 生成 Set A 32 样本盲审+表达不变性校准包与专家填表手册（`packet_sha256=b81651606f8ad120dac0dbbf947cb8948f6194520431ffa14b58547d67be52a4`），并补齐 `scripts/run_judge_calibration.py run-judges` 双 Judge 批跑与 `score-calibration` 自动核算（禁止 AI 伪造人类标注） | `[~]` READY_FOR_HUMAN_EXPERTS | [`judge_calibration_packet_set_a.json`](../datasets/inventory/judge_calibration_packet_set_a.json) + [`run_judge_calibration.py`](../scripts/run_judge_calibration.py) |

---

## 三、P1 方法与指标严谨性 + P2 披露整改跟踪

- **`P1-01`**：主表锁定 `Generic-Native`, `TianGong-Tool-Only`, `TianGong-Native-Stock`, `TianGong-Native-NoScientificFeedback`, `TianGong-Native`, `TianGong-Native-Audit`；遗留 `DirectAutonomous` / `Autonomous-Review-Gate` 等仅作兼容别名与历史/调度附录，不混入主实验对比。
- **`P1-02`**：新增 [`domain/skills/UPSTREAM_PROVENANCE.json`](../domain/skills/UPSTREAM_PROVENANCE.json) 如实映射 16 个上游天工适配 Skills 与 3 个工作流 Skills，不虚称字节级未改原版。
- **`P1-03`**：统一 6 个核心组 `domain/guidance/methods/*.md` 任务口吻，仅在可用工具列表和提交通道上反映真实配置差异。
- **`P1-04`**：独立拆分并实现 `TianGong-Native-NoScientificFeedback` 消融组。
- **`P1-05`**：在方法设计文档中明确当前为跨调用预算门禁 + 事后遥测审计、固定模型（`Codex / gpt-6.3-astra`，已全仓退役 `gpt-6.2-sol` 与 `gpt-6.2-astra`）/Harness/并发/墙钟/重试并报告全部超支与失败。
- **`P1-06`..`P1-09`**：以 `valid_primary_deliverables` 为主生产力效率指标（剥离 `supporting_decomposition_count` 计数膨胀）；额外资产引入语义等价簇去重；直接排放探针区分含无单位假设与严格单位结果。
- **`P1-10`..`P1-11`**：明确 Stage A 与保护规则派生的只读信息边界；人类专家覆写执行严格 `validate_human_adjudications` Schema 与哈希绑定校验。
- **`P2-01`..`P2-08`**：同步全部 `docs/` 文档与早期基线版本声明、Seatbelt 平台说明、纯 TS + Python 后端如实口径、9 Episode Set B 真实规模及 3 个外部知识/随机性局限披露。
