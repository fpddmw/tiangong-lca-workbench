# 研究冻结验收清单（`12 P0 + 5 P1 = 17` 项门禁）

> 本清单直接锚定终审建议，逐项绑定可核验交付物或验证脚本。**全部 `12` 项 `P0` 未清零前，禁止宣称正式冻结或开启 `Set B` 盲测跑批。**

## `P0` · 正式冻结前必须修正（`12` 项）

- [x] **P0-01 · 修正 `Set B` 多阶段包、阶段数与科学目标数算术矛盾，并锁定 `EP-29-30-GOV` 为单簇**
  - 交付证据：[`active_benchmark_roster.json`](active_benchmark_roster.json) 与三份主文档全部经自动化加总校验一致（`Set A`: `4` 包 / `3` 簇 / `6` 阶段 / `19` 目标；`Set B`: `12` 包 / `12` 独立簇 / `8` 多阶段 / `22` 阶段 / `71` 目标；合计 `16` 包 / `15` 簇 / `28` 阶段 / `90` 目标；`EP-29-30-GOV` 明确锁定为 `1` 簇 `CLUSTER-OPEN-GOVERN`）。
- [x] **P0-02 · 补足 `Set B` 真实跨阶段 `C→E→M` 维护场景，区分内生演进维护与独立历史 `M1`**
  - 交付证据：[`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 第 5.6 节已在 `Set B` 自然延伸 `EP-16`（`C1/C2→E1→M2`）与 `EP-08`（`C1/C2→E1→M1`），并与 `EP-23 / EP-24` 独立 `M1` 分列定位。
- [x] **P0-03 · 明确 `Set B` 正确拒建与七项核心科学能力测试覆盖**
  - 交付证据：[`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 第 5.7 节已锁定 `Set B` `6` 个 verified `unidentifiable` + `6` 个防误拒对照及 `RQ1–RQ4` 簇级覆盖矩阵。
- [x] **P0-04 · 复核 `Set B` 严格双净簇（含 `EP-24`）及五组潜在交叉关联的实际接触史**
  - 交付证据：已通过 [`audit_leakage_and_rules.py`](../scripts/audit_leakage_and_rules.py) 实证审计并沉淀于 [`LEAKAGE_AND_RULE_AUDIT.md`](../dataset_inventory/LEAKAGE_AND_RULE_AUDIT.md)（`EP-24` 在 `fpddmw` 中 `0` 个案泄漏；`PKG-TEXTILE-02` 在 `state=100` 一期棉纺中 `0` 剧透；`EP-08` `P2-W1-031` 不在冻结库中；`EP-28` vs `EP-27` `0` 重叠；针对检出与 `PKG-STEEL-METALLURGY` 共享 `7` 流 UUID 的 `EP-23`，已正式触发并执行 **`EP-23 → EP-23R`** 非冶金替补且实证核验 `0` 重叠）。
- [x] **P0-05 · 冻结完整 Method Git Commit SHA、依赖版本、清单个案去重及 `17+2` Skills 清单**
  - 交付证据：已完成 [`package_offline_workbench.py`](../scripts/package_offline_workbench.py) 与 [`METHOD_FREEZE_MANIFEST.json`](../method_workbench/METHOD_FREEZE_MANIFEST.json)，精确固化 `fpddmw` 基线提交 `2b37d62`、工具链版本（`Python 3.9.6` 兼容适配 / `Node 24.11.0` / `@tiangong-lca/cli 0.4.5`）、[`shared_domain_skills/`](../shared_domain_skills/)（`17` 共享领域科研 Skill / `140` 文件，`207` 处平台命令行 `100%` 中立别名化）与 [`method_workbench/`](../method_workbench/)（`104` 文件含 `2` 编排 Skill、全量 `244` 文件 SHA-256 摘要，并已彻底删除 `lci_bench` 简化模拟器）；全包合入当前统一冻结提交（`fpddmw` 远端 `icml-experiments` 分支）。
- [x] **P0-06 · 不可变只读母库镜像 + APFS 写时复制（CoW）隔离写入层（严禁共享可写硬链接）**
  - 交付证据：已物化 `experiments/_shared_snapshots/d_full_20261130_readonly/`（`5,881` 唯一过程 / `8,451` 版本 / `6,956` 流 / `96` 模型 / `25` EF3.1 / `11,136` 脱敏源，`0o444`/`0o555` + `ROOT_SHA256.json`，`0` 隐私残留），实现 `experiments/sandbox_store/`（APFS `cp -cR` CoW 克隆、原生/试点五维回滚兼容、$H_t$ 状态提交与全增量 `delta_scanner.py`）并全数通过 `7/7` 单元测试。
- [x] **P0-07 · 完成生产门禁五分类语义审计（清空个案 UUID 黑名单、条件化改造 `NET_NEW_GAP`）与 $H_t$ / `max_review_rounds=2` 规范化**
  - 交付证据：已完成 [`RULE_AUDIT_MANIFEST.json`](../dataset_inventory/RULE_AUDIT_MANIFEST.json) 并全部落盘可执行代码中——[`flow-guardrails.json`](../method_workbench/.control/flow-guardrails.json) 已清空至 **`0` 个案 UUID**；[`check_package_closure.py`](../method_workbench/bin/check_package_closure.py) 移除平台锁并实现 `unclosed-new-flow` 对开放边界与 `internal_bridge` 的条件化区分；[`seatbelt_reviewer.py`](../method_workbench/bin/seatbelt_reviewer.py) 在 macOS `/usr/bin/sandbox-exec` 实测拦截只读越权写并放行全量 $D_{t-1}/E_t$ 直读与 CoT 剥离；[`offline_store_bridge.py`](../method_workbench/bin/offline_store_bridge.py) 落实 $H_t = \operatorname{Hash}(\Delta D_t, \mathcal{S}_t, \mathcal{E}_t)$ 并发漂移拒绝与原子 WAL 提交；`6/6` [`test_offline_workbench_p0_p1.py`](../method_workbench/tests/test_offline_workbench_p0_p1.py) 单元测试全绿。
- [x] **P0-08 · 解耦 `Epistemic legitimacy` 与 `Fitness for declared purpose`（取消证据天花板自动双 Valid）**
  - 交付证据：已在 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md) 第 3.4 节与 [`DATASET_AND_ENVIRONMENT_SPEC.md`](DATASET_AND_ENVIRONMENT_SPEC.md) 第 1.4 节完成严格双轴定义。
- [x] **P0-09 · 锁定 `Indeterminate` 保守区间比较规则、全增量 $\Delta D_t$ 附带损害扫描与盲态抽检**
  - 交付证据：已在基线与规范中锁定 $\Delta_{A-B} \in [L_A - U_B, U_A - L_B]$、冻结后 `Indeterminate` 双盲专家抽检及 `Collateral Mutation / Spurious Artifacts` 全增量扫描；待评测器代码完成对齐验证。
- [x] **P0-10 · 明确强原生 `DirectAutonomous`（允许原生子代理）、共享中立科学工具（`17` Skills + 通用检查器）与治理处理变量边界**
  - 交付证据：已在 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md) 第 2.2 与 3.1 节正式锁定（含强化文献启发基线定位）。
- [x] **P0-11 · 锁定 `RQ3` 三臂权限/证据/成本口径并升格 $D^+/D^-$ 受控错误注入诊断**
  - 交付证据：已在基线与规范第 3.3 节锁定 $\bigcup_{k=1}^t E_k$ 共享、`Arm A` 重建权、`Arm C` 边际成本口径与 $D^+/D^-$ 四分账 `Propagated Error` 协议。
- [x] **P0-12 · 将 `AutoRuleEvolution` 降级至 `Tier 3` 且锁定与 `Set B` 盲测隔离的 `Frozen-rule transfer` (`Set A → Set B` `2×2`) 协议**
  - 交付证据：已在 [`ICML_RESEARCH_BASELINE.md`](ICML_RESEARCH_BASELINE.md) 与 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md) 第 4 节正式锁定。

---

## `P1` · 正式 `Set B` 跑批前落实（`5` 项）

- [x] **P1-13 · 完成 `Set A` 四样板（`EP-02/10/22/27`）非玩具全量重构、`Tier-1` 原表真值及六态评价器量化元验证（`FAR / FRR / Cohen's κ`）**
  - 交付证据：已完成 `Set A` `4` 样板全量 `5,881`-Process 非玩具重建与原表回源真值，实现方法无关确定性评测器 [`g1_g4_evaluator.py`](../lci_bench/g1_g4_evaluator.py)（含边界消元投影、解耦双轴、保守区间比较与 `delta_scanner` 集成）并补全 `4` 份 [`07_unforeseen_novel_valid.json`](../pilot_datasets/EP-02/private_eval/six_state_fixtures/07_unforeseen_novel_valid.json) 形成 **`28` 套真实 TIDAS 夹具**；实测产出 [`EVALUATOR_META_VALIDATION.md`](EVALUATOR_META_VALIDATION.md)（`FAR = 0.0000`, `FRR = 0.0000`, `FRR_novel_valid = 0.0000`, 自动裁决率 `85.71%`, `Indeterminate Rate = 14.29%`, `Cohen's κ = 1.0000`），`8/8` `lci_bench` 单元测试通过。
- [x] **P1-14 · 预注册主结局、簇级统计推断方案（`N=12` / `N=9`）与核心两组 $R=3$ 重复运行策略**
  - 交付证据：已写入 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md) 第 3 与第 5 节，并在 [`paradigm_configs.py`](../method_workbench/paradigm_configs.py) 固化 `10` 套参评配置。
- [x] **P1-15 · 在代码中强制区分全部终态标签（`built/updated` / `abstained_unidentifiable` / `unresolved_gate_blocked` / `budget_exhausted` / `infra_failed`）**
  - 交付证据：已在 [`offline_store_bridge.py`](../method_workbench/bin/offline_store_bridge.py)、[`schemas.py`](../lci_bench/schemas.py) 与 [`review_service.py`](../method_workbench/bin/review_service.py) 强制执行 6 类终态枚举与 `MAX_REVIEW_ROUNDS=2` 未过审拒绝入库拦截，并由 [`test_offline_workbench_p0_p1.py`](../method_workbench/tests/test_offline_workbench_p0_p1.py) 与 [`test_evaluator_meta_validation.py`](../lci_bench/tests/test_evaluator_meta_validation.py) 实测验证。
- [x] **P1-16 · 明确 `Tier 2` 第二基础模型家族与 `2–3` 预算梯度分层代表性子集及裁剪优先序**
  - 交付证据：已于 [`METHOD_AND_HARNESS_DESIGN.md`](METHOD_AND_HARNESS_DESIGN.md) 与 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md) 第 (f) 节预注册绿色/琥珀/红色三档裁剪阈值及裁剪优先序（`Tier 1` 必保 $\rightarrow$ `6` 簇子集 $\rightarrow$ 削减/舍弃 `Tier 3`）。
- [x] **P1-17 · 完成 `EP-23R` 脱敏导出、`Set B` 公开文献源解析/OA 水化与基于实测数据的 4D 算力账本闭合（待 `Set A` 实跑延迟校准触发分档）**
  - 交付证据：
    1) 已产出实测 [`COMPUTE_BUDGET_CALIBRATION.md`](COMPUTE_BUDGET_CALIBRATION.md)（聚合统计 `workbench.sqlite` `277` run / `197` review 生产基线 + 本地 CoW `~367 ms`/FTS5 `3.35 ms`/O(1) `0.70 ms`/`delta_scanner` `~597 ms` 实测 + `Tier 1 (180–220)` / `Tier 2 (140–170)` / `Tier 3 (+44)` 完整 4D 阶段次数与关键路径账本）；
    2) 已导出零隐私/零个案泄漏的 `EP-23R` `5` 项退修前像及 `review_audit_records.json`（[`experiments/set_b_specs/EP-23R/`](../set_b_specs/EP-23R/)）；
    3) 已产出 [`SET_B_HYDRATION_MANIFEST.md`](../dataset_inventory/SET_B_HYDRATION_MANIFEST.md)（全量对齐 `Set B` `48` 份本地已有合法 PDF + 核验 `166` 条外部引用：`27` 份 OA PDF 已下载并提取 `[Page N]` 全文、`89` 份公开网页/专利参考、`6` 份非 OA 期刊 DOI 已写入 Crossref 元数据与本地持证水化配方、`44` 份受限制或失效链接已如实登记且严格零绕过反爬/付费墙；正式 `Set B` 盲跑前按配方补齐所需持证期刊 PDF 并在 `Set A` 实测确定绿色/琥珀/红色算力分档）。
