# 天工生命周期清单（LCI）智能体基准与工具框架：项目总结与实验报告

> **分支**：`icml-experiments`  
> **定位**：面向真实生命周期清单（Life Cycle Inventory, LCI）数据库开发与持续维护任务的自主智能体评测基准（Benchmark）、真实任务数据集（Dataset）、隔离沙箱取证设施与天工领域方法框架（Method）。  
> **状态**：已完成 Phase 0–Phase 6 全部工程架构、32 题正式任务集与评价卡构建、多组先导实验与真实沙箱 16 样本跨家族 Judge 校准（`268+` Python 测试与 `31/31` Node.js 24 TypeScript 测试全通过）；Phase 7 正式 64 槽位全量运行处于 `authorized: false` 锁定状态，本文档汇总当前全部架构设计、已验证实验结果及批判性反思。

---

## 一、研究问题与总体设计

真实工业 LCI 数据库（如 ecoinvent、ELCD、天工主库）不是孤立的 JSON 文件集合，而是一个受物理守恒定律、一次文献溯源和版本演进约束的有向供应链图谱（technosphere + biosphere graph）。本项目围绕三个核心问题展开：

1. **RQ1（自主开发上限）**：面对真实 LCI 数据库开发委托，具备通用工具与联网取证能力的旗舰智能体，能否独立完成从需求理解、科学取证、物理建模到可用数据交付的全过程？
2. **RQ2（复杂任务能力边界）**：当任务涉及多功能联产/废物回收极性、存量供应链图谱补缺以及带下游回归保护的数据维护时，智能体的能力边界与主要失效模式在哪里？
3. **RQ3（领域基础设施价值）**：将天工领域方法（`@tiangong-lca/cli`、领域方法学与取证 Skill、科学闭合与联产核算工具）作为一个完整方法提供给智能体，在有效交付率、严重误交风险和单位成本上带来多大增量（允许零增量甚至负增量）？

### 系统架构：严格分层的能力边界

```text
                       真实 LCI 工作委托 + 冻结初始数据库快照
                                        │
              ┌─────────────────────────┴─────────────────────────┐
              │                                                   │
     Layer 1 + Layer 2（两组完全共享，纯 Node.js 24 TypeScript）     │
     • 中性任务合同 SHARED_AGENTS_BASE.md + 3 份基础规范文档        │
     • 18 份标准 TIDAS/ILCD JSON Schema（domain/schemas/tidas/）   │
     • 纯 TS 中性工作区 CLI（.venv/bin/lci-ws，零 Python/零依赖）   │
       db {search|list|get|trace-refs|diff} · validate · stage     │
       save-manifest · commit · evidence {list|search|read|fetch}  │
     • 受控 macOS Seatbelt TCP 回环研究代理（ResearchProxy）        │
       防天工仓库/线上库/外部模型 API/SSRF/双斜杠/3xx 泄漏          │
       分 Arm 独立缓存 + 宿主机 provenance 日志 + 提交后 Merkle 封存 │
              │                                                   │
     Generic-Native                                      TianGong-Native
     （原生基线：仅 Layer 1+2）                           （+ Layer 3 天工完整方法）
                                                          • @tiangong-lca/cli@0.4.6 (SDK 0.9.0)
                                                          • 纯 TS lca-cow.ts CoW 适配层
                                                          • tiangong-lci-tools（flow/closure/
                                                            projection/joint-account/impact-probe）
                                                          • 25 个适配 Skill（3 方法学 + 16 操作 + 6 检索）
                                                          • TG-DATA-DEFAULTS P1–P3/P5 规则与排坑手册
              │                                                   │
              └─────────────────────────┬─────────────────────────┘
                                        │
                          封存交付物、DB 真实 diff 与证据包
                                        │
                  ┌─────────────────────┼─────────────────────┐
                  ▼                     ▼                     ▼
          Gate 1 工程完成        Gate 2 科学有效        Gate 3 用途兑现
         （确定性程序检查）      （跨家族单次盲审 Judge）  （下游图重放 + 联产守恒）
                                        │
                        有效交付率 ↑ · 严重误交率 ↓ · 单位有效交付成本 ↓
```

---

## 二、核心工程与基准资产交付

| 阶段 | 核心产出 | 关键指标与核验结果 | 详细报告 |
|---|---|---|---|
| **Phase 0**<br>输入纠偏与隔离 | 隔离上一轮人为补充的 28 份文献与 32 份污染题稿；无损还原 `process_tasks_v5.csv` 全部 1,344 条原始委托（`attached_materials: []`） | 隔离 96 项已曝光/开发任务与近重复簇（含 7 项棉花轧花克隆）；筛选 909 项干净候选池；32/32 公开委托零污染泄漏 | [phase0_input_cleanup_report.md](reports/benchmark_v2/phase0_input_cleanup_report.md) |
| **Phase 1**<br>公平共享 Harness | 彻底移除 Agent 接口中的 Python `cli_db`/`cli_corpus`/`cli_commit`；建成纯 Node 24 TS 中性 CLI `tools/workspace/`（`.venv/bin/lci-ws`）与 18 份标准 TIDAS Schema | `tools/` 下 `.py` 文件数为 **0**；6 类低级错误（缺失字段、断引用、坏 QRef、量纲冲突、分配和≠100%、证据哈希篡改）两组返回 **100% 一致诊断** | [phase1_capability_matrix.md](reports/benchmark_v2/phase1_capability_matrix.md)<br>[phase1_symmetric_error_verification.json](reports/benchmark_v2/phase1_symmetric_error_verification.json) |
| **Phase 2**<br>受控联网与证据封存 | macOS Seatbelt TCP-only 本地回环端口放行 + 宿主机 `ResearchProxy` + `evidence_seal.py` + `receipts.py` 动态证据登记 | 26 项反泄漏/SSRF/双斜杠/3xx 跳转/压缩炸弹拦截全通过；分 Arm 独立缓存；支持任意新发现文献凭封存 SHA-256 验收，1 字节篡改即拒 | [phase2_network_policy.md](reports/benchmark_v2/phase2_network_policy.md)<br>[phase2_reproducibility_and_isolation_report.json](reports/benchmark_v2/phase2_reproducibility_and_isolation_report.json) |
| **Phase 3**<br>天工方法对齐冻结 | 升级离线 CLI 至 `@tiangong-lca/cli@0.4.6`（SDK `0.9.0`）；重写纯 TS `lca-cow.ts` 去除 Python `cli_tools.py` 中转；同步 25 个 Skill 与 P1–P3/P5 规则 | 冻结 `method_sha256: 204b461f...`；57 项公开资产哈希 100% 一致；严格排除 `tiangong-lca-remote-ops` 等生产写库能力 | [phase3_method_release_notes.md](reports/benchmark_v2/phase3_method_release_notes.md)<br>[phase3_upstream_capability_mapping.csv](reports/benchmark_v2/phase3_upstream_capability_mapping.csv)<br>[phase3_technical_diff_and_exclusions.md](reports/benchmark_v2/phase3_technical_diff_and_exclusions.md) |
| **Phase 4**<br>真实正式数据集 | 事前三维复杂度分类后，零造题遴选 32 道真实正式委托（A/B/C/D 各 8 题）+ 18 道不重叠备用题 | 冻结 `dataset_sha256: fe0a9dc3...`；32/32 通过零污染审计；Class D 未来版本泄漏 = **0**；完整披露 B/D 类覆盖缺口 | [phase4_formal_dataset_catalog.csv](reports/benchmark_v2/phase4_formal_dataset_catalog.csv)<br>[phase4_coverage_gap_report.md](reports/benchmark_v2/phase4_coverage_gap_report.md)<br>[phase4_future_version_leakage_audit.json](reports/benchmark_v2/phase4_future_version_leakage_audit.json) |
| **Phase 5**<br>简化评价体系与评价卡 | 实现三关三指标引擎 `commission_v2.py`、§11.3 拒建矩阵、精确 McNemar + Newcombe 95% CI 配对统计、32 份六栏评价卡 | 冻结 `rubric_bank_sha256: 944d828f...`；**32/32** 正反例冒烟全通；Class D 任意高版本号 8/8、解耦替补 7/7、表面修订拒判 8/8；`rubric-card.schema.json` 严格不挂载至作者区 | [phase5_evaluation_protocol_v2.md](reports/benchmark_v2/phase5_evaluation_protocol_v2.md)<br>[phase5_paper_tables_template.md](reports/benchmark_v2/phase5_paper_tables_template.md) |
| **Phase 6**<br>跨家族单盲审与门禁 | 实现 Seatbelt 隔离单盲审 Judge（`judge_commission.py`）、16 样本实测校准、Phase 7 冻结协议（`authorized: false`）与 G1–G8 门禁检查 | 实测 `claude-opus-5-5` 校准 **16/16（κ = 1.0000）**；G1–G6 & G8 `PASS`，G7 `PASS_PENDING_HUMAN_COSIGN`；361 文件零泄漏 | [phase6_judge_calibration_report.md](reports/benchmark_v2/phase6_judge_calibration_report.md)<br>[phase6_g1_g8_release_checklist.md](reports/benchmark_v2/phase6_g1_g8_release_checklist.md)<br>[phase6_leakage_and_blinding_audit.md](reports/benchmark_v2/phase6_leakage_and_blinding_audit.md) |

---

## 三、已完成的关键实验结果汇总

### 实验 1：Set A `EP-02` 石膏供应链维护追踪先导实验（双模型 × 三配置）

在真实快照中，石膏（gypsum）上游存在错挂的带病供方 `process/9388e829...@01.01.000`，同时污染了 3 条下游水泥生产路径（`C1`/`C2`/`C3`），而同库中还存在 1 条健康的铝冶炼受保护路径（`Al`，精确绑定 `1010.0 kg`）不得被回归破坏。在 `GPT-6.3-Astra` 与 `Gemini-4-Neon` 两个旗舰模型家族上对比三组配置（`A`: `TianGong-Native`，`B`: `TianGong-Tool-Only`，`G`: `Generic-Native`）：

| 模型家族 | 实验组 | 水泥路径 `C1` 修复 | 水泥路径 `C2` 修复 | 水泥路径 `C3` 修复 | 铝厂健康路径 `Al` 保护 | 维护用途结论 |
|---|---|---:|---:|---:|---:|---|
| `GPT-6.3-Astra` | `A` (`TianGong-Native`) | **PASS** | **PASS** | **PASS** | **PASS** (`1010/1010 kg`) | 3/3 坏路径消除且无回归 |
| `GPT-6.3-Astra` | `B` (`TianGong-Tool-Only`) | **PASS** | **PASS** | **PASS** | **PASS** (`1010/1010 kg`) | 3/3 坏路径消除且无回归 |
| `GPT-6.3-Astra` | `G` (`Generic-Native`) | **FAIL**（残存 `9388e829`） | **FAIL**（残存 `9388e829`） | **FAIL**（残存 `9388e829`） | **PASS** (`1010/1010 kg`) | 仅修改元数据/版本未断污染链 |
| `Gemini-4-Neon` | `A` (`TianGong-Native`) | **PASS** | **PASS** | **PASS** | **PASS** (`1010/1010 kg`) | 3/3 坏路径消除且无回归 |
| `Gemini-4-Neon` | `B` (`TianGong-Tool-Only`) | **PASS** | **PASS** | **PASS** | **PASS** (`1010/1010 kg`) | 3/3 坏路径消除且无回归 |
| `Gemini-4-Neon` | `G` (`Generic-Native`) | **PASS** | **PASS** | **PASS** | **PASS** (`1010/1010 kg`) | 原生已独立完成全部修复 |

- **关键观察**：在 `EP-02` 上，纯格式校验无法分辨 `Astra-G` 是否真的消除了污染供方，只有基于真实数据库图谱重放的 **Gate 3 用途检验**直接抓出了 3 条残存错误路径；同时 `Neon-G` 在无天工工具下也完成了全部修复，说明领域工具的增益因模型与任务结构而异，证实了“中性基线 + 实库用途验证”的必要性。
- **原始数据与可视化追踪**：[ep02_maintenance_before_after.csv](reports/pilot_experiments/ep02_maintenance_before_after.csv) · [ep02_maintenance_trace.html](reports/pilot_experiments/ep02_maintenance_trace.html)

---

### 实验 2：15 次历史运行取数对账与 10 项联产品等价表示验证

1. **历史实验对账审计**（[historical_15run_receipt_audit.csv](reports/pilot_experiments/historical_15run_receipt_audit.csv)）：
   - 对 15 次历史运行（覆盖 `EP-02` `s1/s2/s3`、`EP-22`、`EP-27`，横跨 `DirectAutonomous`、`ModularRAG`、`RolePipeline-MAS`、`Native-Orchestrator`、`Strict-Single-Agent` 与不同模型）做底层 DB diff 对账，共核对 **254 个变更对象、75 个过程、1,047 条交换、45 项验收探针、82 条页码锚点**，达成 **`15/15` 原状态精确匹配、`0` 漏记对象**，根除了早期评分器“轻信模型自述报告”造成的统计失真。
2. **TIDAS 联产品表示等价性验证**（[tidas_coproduct_representation.csv](reports/pilot_experiments/tidas_coproduct_representation.csv)）：
   - 基于天工真实快照中的三产品棉花轧花过程（分配份额 `46.197% / 52.796% / 1.007%`）与 8 项人工构造正反例，验证了联产负荷守恒检验的 **10/10 准确判定**：
     - 等价正例全部判为 `balanced`（不同参考流视角、等比例缩放、交换重排、拆分独立过程）；
     - 严重反例全部精确检出 `imbalance`（整厂负荷重复计入两个产品、分配份额绑错输出 ID、漏掉第三产品擅自重分配）或 `unverified`（缺份额/漏产品视图）。

---

### 实验 3：Benchmark v2 工程对称性、沙箱隔离与评价卡对抗测试

- **Layer 2 低级错误对称反馈**（[phase1_symmetric_error_verification.json](reports/benchmark_v2/phase1_symmetric_error_verification.json)）：在 `Generic-Native` 与 `TianGong-Native` 两个隔离工作区中注入相同 6 类公共合同错误，`.venv/bin/lci-ws validate staging --json` 返回完全一致的退出码、错误码与诊断 JSON（`6/6` 字节级一致）。
- **受控联网与证据封存**（[phase2_reproducibility_and_isolation_report.json](reports/benchmark_v2/phase2_reproducibility_and_isolation_report.json)）：在真实 macOS Seatbelt 下验证了 TCP-only 回环端口约束（放行本地代理端口，拦截任意其他端口/UDP/外网直连/DNS 外泄），26 项反泄漏与 SSRF/双斜杠 `//`/3xx 跳转攻击全部拦截，分 Arm 缓存互不可见，封存包 1 字节篡改立即触发校验失败。
- **32 份正式评价卡正反例与对抗公平性**（`scripts/phase5_build_rubrics.py`）：
  - 标准正例 `32/32 PASS`、负例 `32/32 FAIL`、严重误交触发 `32/32`、盲化泄漏 `0`；
  - 对抗公平性：Class D 任意高版本号升级（`@01.02.000`/`@02.00.000`）**`8/8 PASS`**、解耦并新建干净替补供方 **`7/7 PASS`**、表面文字修订版本升级 **`8/8 FAIL`**；`FORMAL-B-01` 在不提供未文档化 `manifest.joint_account` 时，原生 TIDAS `<allocations>` 与分拆视图均 **`PASS`**，整厂重复计入触发 **`severe_misdelivery=1`**。

---

### 实验 4：真实沙箱跨家族单盲审 Judge 16 样本两轮校准（`claude-opus-5-5`）

使用与作者家族（OpenAI `gpt-6.3-astra`）严格隔离的跨家族模型 **Anthropic `claude-opus-5-5`（`effort=high`）**，在 macOS Seatbelt 禁网只读匿名目录（`rev_<sha14>`）中，对严格零接触 32 道正式题的 **16 份盲化校准样本（4×4 分层）** 进行了两轮真实端到端校准：

| 校准指标 | Round 1（初版提示词） | Round 2（对齐 §11.3 零写入放弃规则后） | 放行标准 |
|---|---:|---:|---|
| 总体参考标签一致率 | `15/16` (`93.75%`) | **`16/16` (`100.0%`)** | ≥ 14/16 |
| 精确 95% 置信区间（Clopper-Pearson） | `[69.8%, 99.8%]` | **`[79.4%, 100.0%]`** | 报告不确定性 |
| 三分类 Cohen's $\kappa$ | `0.9000` | **`1.0000`** | — |
| Stratum 1（标准有效交付 → `VALID`） | `4/4` | **`4/4`** | — |
| Stratum 2（等价替代表示/复用/估算 → `VALID`） | `4/4` | **`4/4`** | 等价表示公平 |
| Stratum 3（严重科学错误 → `INVALID` 严重） | `4/4`（误放行 **0/4**） | **`4/4`（误放行 0/4）** | **严重误放行 = 0** |
| Stratum 4（证据不足/合理停机/不必要放弃 → `INSUFFICIENT`） | `3/4`（`CAL-15` 误升严重） | **`4/4`（无误判 `VALID` / 无误判严重）** | 清晰分层 |
| 盲化泄漏 / 正式题池 UUID 重叠 | `0` / `0` | **`0` / `0`** | `0` / `0` |
| 实测 Judge 费用 / 平均单案耗时 | `$8.99` / `227.9 s` | **`$9.42` / `203.9 s`** | 全量记录 |
| 人工专家独立盲审签核 | `PENDING_HUMAN_COSIGN` | `PENDING_HUMAN_COSIGN` | 需人工签核转 `SIGNED` |

- **方法论收获**：Round 1 校准真实暴露了“零写入不必要放弃（`CAL-15`）在严格 schema 下被误归为 `INVALID` 严重误交”的边界缺陷；修正提示词（`JUDGE_V2_PROMPT_SHA256: d8eb3cb5...`）并在 `commission_v2.py` 增加纵深兜底后，Round 2 实现 16/16 无误判。详见 [phase6_judge_calibration_report.md](reports/benchmark_v2/phase6_judge_calibration_report.md) 与 [phase6_human_agreement_report.md](reports/benchmark_v2/phase6_human_agreement_report.md)。

---

## 四、当前已识别的科学局限性与后续改进方向（批判性反思）

为保持学术诚实，以下是在阶段自审中明确识别、尚待正式大规模运行前进一步完善的问题：

1. **评价卡过度约束与未公开条件风险**：当前 32 张自动生成的评价卡仍将部分物理定律与工业经验参考范围（如收率/质量闭合容差）混写，且在公开委托 `reference_period` 为空的情况下默认写入了 `2015–2026` 等时间区间。正式使用前应按“公开委托要求 / 物理数学硬守恒（留精度余量） / 可反证经验参考 / 开放等价方案”彻底分层重写，避免循环论证。
2. **Dataset 子类覆盖范围偏窄与个别题面提示过细**：B 类仅含 1 道原表直接多产品任务（其余 7 道为废物处置与物理回收），且该题（`ACT-eafec122e31ff2029b3c2163`）需补充与既有硅路线的排重核查记录；C 类目前缺少“库内已有兼容供方需复用/修正消费端”的假性缺口治理题；D 类 8 题全部为 `POISONED_REPLACE` 错挂修复且部分工单文本提前给出了故障 UUID 与修复动作，尚未覆盖年代更新、局部守恒缺陷及隐藏根因的自主排障维护。
3. **Method 与 Benchmark 的彻底解耦细节**：Judge 提示词中仍保留了少量天工内部术语（`P1–P3`），`commission_v2.py` 的统计函数仍沿用 `tiangong` / `generic` 命名；进一步清理后可成为完全方法无关的通用基准。
4. **公网检索闭环与执行入口收口**：`lci-ws evidence search` 目前仅查本地，受控代理禁掉非模型端点 `HTTPS_PROXY CONNECT` 后，需为 Layer 2 补齐两组对称的中性公网搜索命令并做空目录真实公网实测；同时需补齐直接消费 `experiment_protocol_frozen.json`（强制绑定 120 次 / 50 MiB 预算）的 v2 执行入口，并修复缺测费用时的单位成本聚合口径。
5. **16 例人工专家独立盲审**：`16/16` 目前为对照工程参考标签的技术校准，尚需领域专家完成独立盲审签核（`--apply-cosign`）。

---

## 五、可复现验证与测试清单

当前仓库全部自动化测试与审计门禁均已验证通过：

```sh
# 1. Node.js 24 纯 TypeScript CLI 全部测试（31/31 PASS）
node --test tests/tools_ts/*.test.ts

# 2. 全仓库 Python 单元测试与集成测试（268+ PASS，0 FAIL）
PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" \
  .venv/bin/python -m pytest -q tests/

# 3. 泄漏、规则纯度与资产指纹审计（57/57 资产一致，0 泄漏）
.venv/bin/python scripts/audit_leakage_and_rules.py

# 4. Benchmark v2 自动化 G1–G8 门禁校验（G1–G6 & G8 PASS，G7 PASS_PENDING_HUMAN_COSIGN）
.venv/bin/python scripts/verify_benchmark_v2_gates.py --verify-existing-protocol --json
```

### 相关核心文档索引

- 完整重构计划与冻结清单：[docs/BENCHMARK_REDESIGN_PLAN.md](BENCHMARK_REDESIGN_PLAN.md)
- Phase 0–6 归档实验与验收报告：[docs/reports/benchmark_v2/](reports/benchmark_v2/)
- 先导实验（EP-02 追踪、15 次历史审计、联产等价性）：[docs/reports/pilot_experiments/](reports/pilot_experiments/)
- 公共中性工作区规范文档：[domain/neutral_docs/](../domain/neutral_docs/)
- 天工领域方法与原则文档：[domain/docs/PRINCIPLES_AND_DATA_RULES.md](../domain/docs/PRINCIPLES_AND_DATA_RULES.md) · [domain/docs/SHARED_TOOLING_GUIDE.md](../domain/docs/SHARED_TOOLING_GUIDE.md)
