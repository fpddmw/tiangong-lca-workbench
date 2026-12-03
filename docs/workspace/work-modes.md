# 双轨并行工作模式总览（`atomic_card` vs `scenario_package`）

`tiangong-lca-workbench` 将上游需求清点与两条并行的执行轨道在代码与运行协议层面显式解耦（统一注册于 [`bin/work_modes.py`](../../bin/work_modes.py)），让自动单卡流水线与强主审场景攻关在同一张飞书看板上**低摩擦并行、防撞不抢单**，并且**统一交付至经过完整读回核验的 `state=0` 云端草稿**交由上游老师端统一送审。

## 一、双轨架构总览

| 维度 | `atomic_card`（Track A · 原子单卡流水线） | `scenario_package`（Track B · 系统场景包） |
| --- | --- | --- |
| **适用对象** | 边界清晰、无多节点 SCC 环、非高扇出底座、非系统装配/电力专题的独立单 Process / 废弃物处置卡 | 相对全库成片不闭合场景、多节点 `scc_id`、高扇出公共底座（如 `demand_edges >= 20`）、净新建 Flow、系统总装与专题模型 |
| **Harness 与入口** | `bin/lane_router.py` → `bin/worker_loop.py` / `workflows/demand-batch-loop/antigravity_workflow.py` → `bin/persist_card.py` | `bin/demand.py claim-package` → `bin/harness.py`（`.control/harness.sqlite`）→ `bin/run_worker.py` → `deliver-package` |
| **提示词注入面** | `workflows/demand-batch-loop/prompts/{author_process,author_waste,reviewer_readonly}.md`（自动注入 `{mode_guard}`） | `bin/agent_runtime.py` + `bin/harness_snapshot.py`（自动注入 `[Work Mode: scenario_package]` 与岗位指南） |
| **Agent 注册与工具面** | 轻量两角色：`atomic_author`（仅读写隔离 `workspace/runs/<id>/`，仅离线校验）+ `atomic_reviewer`（只读裁决 `review-verdict.schema.json`，最多 2 轮） | 完整五角色：`global_main` / `task_lead` / `executor` / `scientific_reviewer` / `maintainer` + `.control/profiles/*.json` 宿主路由与受控工具集 |
| **推荐推理深度** | DSH `deepseek-v41-1M`：`low`（声明支持 `off/low/high/max`）；Devin `swe-2-1`：`medium`（声明支持 `low/medium/high/xhigh/max`） | 作者常规 `high`；`partial_revision` / `boundary_dispute` 独审选轻档（DSH `low` / Devin `medium`）；复杂总装按需选 `max`/`xhigh` |
| **交付终点** | `state=0` 草稿 + 完整读回 → `demand.py close --status draft_for_review` | `state=0` 草稿（`saved_draft`）+ 完整读回 → `--acceptance final` + 交上游统一送审 |

## 二、防撞隔离协议（Zero-Collision Board Isolation）

1. **显式字段、7 态模式闸门与波次放行**：飞书需求表支持可选列 `工作模式` / `建议工作模式` 与 `建议执行波次`（`Wave_A` / `Wave_B`）。执行引擎仍保持两套（`atomic_card` vs `scenario_package`），同时识别 5 个看板拦截/治理态（`console_or_deferred`、`govern_repoint_or_unpack`、`deferred_out_of_scope`、`pkg_existing_closeout`、`already_closed`）以及 `source_hints` 前缀 `mode:...`。
2. **Track A 硬跳过非单卡对象**：
   - `FeishuBitableAdapter.list_demands(status="open")` 默认跳过所有已挂中央包、标记为 `scenario_package` 或处于 5 类闸门态的行；
   - `claim_demand` 原子写后读回校验若发现 `scenario_package`、包管辖标记或 5 类闸门态直接拒绝，不会抢单；
   - `bin/lane_router.py` 默认仅放行 `Wave_A`（或未分波次）单卡，`Wave_B` 卡片需显式传 `--include-wave-b` 才释放；同时修复了剥离 `[text](url)` 参考链接后的非 CN 检测（避免欧盟 BREF/JRC 链接误杀并准确拦截美国电网），并将 `Session4 Track-A` 缺陷、显式 `[前置依赖 -> <id>]` 上游 `blocked` 与 `REVIEW_IDENTITY_BEFORE_BUILD` 纳入确定性预检闸门。
3. **只读清点与模式检查**：
   - 查看双轨架构定义：`.venv/bin/python bin/work_modes.py list-modes --json`
   - 对全量快照或看板做确定性模式试算：`.venv/bin/python bin/work_modes.py classify --snapshot <snapshot.json> --json`

## 三、科学审阅与收敛纪律（双轨统一）

- **严格二分 `Blocking` 与 `Advisory`**：影响参考量、守恒、关键接口、声明用途、硬红线，或存在特征因子放大效应（如高 GWP、毒性/生态毒性）的微量流归入 `Blocking`；措辞、次要元数据或已披露且不推翻声明用途的局限归入 `Advisory`。
- **按后果与放大效应控制审计深度**：深查主链、共享底座与高 GWP/毒性敏感流；无放大效应的常规次要叶仅核单位、数量级、Flow 身份与硬错，禁止展开上百节点无关追溯。
- **冻结与止损**：等待独审期间严禁修改已送审文件；只要 **`0 Blocking` 且声明用途成立即直接收敛交付**，严禁为纯 `Advisory` 反复自开新一轮复审。
