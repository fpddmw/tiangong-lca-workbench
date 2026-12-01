# 场景主审（Task Lead）实操手册

本手册面向负责整包（Package）或成组飞书需求的场景主审（对应 [`roles/task-lead.md`](../../roles/task-lead.md) 与 [`workbench-package-lead`](../../.agents/skills/workbench-package-lead/SKILL.md) Skill）。  
相比学生单卡模式，主审负责把**关联上下游工序组织成边界闭合的交付包**，并在需要时通过 `bin/harness.py` 委派作者与只读科学审稿人协同收敛。

---

## 1. 核心原则：面向飞书需求表切片，而不是死守历史数据库分包

- **以飞书需求行定义交付边界**：把同一工艺链或明确耦合的上下游工序编入同一个场景包；混杂了多个不相关场景的大包，应在启动时拆成清晰 Stage 或独立小包（`bin/demand.py expand-package` / `update-plan-doc`），不要硬扛全库大杂烩。
- **保持原目录与原分配**：接续既有包时留在原包目录与 `harness.sqlite` 任务上下文下，不另起炉灶。
- **主审定全局与把关、必要时破例介入、独审保持只读**：默认由作者（[`roles/data.md`](../../roles/data.md)）承担有界单元取证与建模、只读科学审稿人（[`roles/reviewer.md`](../../roles/reviewer.md)）独立核账。主审聚焦五类高维工件——**场景切片与边界、上下游依赖与工期排期、高信息量委派合同、关键回件针对性抽查与跨链对账、以及推进/送审/返修/暂缓/收束决策**。凡影响选供、模型边界或采用结论的深度核查都是主审正当工作；需要破例亲自修正关键阻断点时，可通过 `--override-reason`、`demand.py verify-flow`、`register-flow --force --override-reason` 或 `harness.py work-decision-record --override` 留痕写明原因，修完即回到场景主审视野，既不整卡代劳，也不做不顾依赖的机械填席器。
- **共享公用工程签字与耦合总装把关**：对电、水、气、汽运、通用药剂等跨链共用底座，用 `demand.py list-overlay --review-status provisional` 复核背景源后用 `demand.py verify-flow` 签字为 `lead_verified`（严防联产/副产错绑）；高耦合全网总装（如 >10 节点等复杂系统）由强主审亲自核对把关。DSH 默认使用 `.control/profiles/dsh.json`（`effort: "high"`）避免空转，极复杂模型按需显式指定 `dsh-max.json`；宿主调参按 [Devin 宿主配置](../tools/devin-host.md) 执行（个人 Devin Pro 建议在 `.control/runtime.local.json` 配 `"devin_max_concurrency": 2` 并选用 `devin-swe21-dsh.json`）。

---

## 2. 标准作业闭环

1. **接包与盘点**：
   ```sh
   .venv/bin/python bin/setup_local.py --doctor
   .venv/bin/python bin/demand.py list-packages
   .venv/bin/python bin/demand.py claim-package <package_id>   # 或用 harness.py work-show --mine 接续已有包
   ```
2. **规划派工、深度处置与长等待**：
   - 使用 `bin/harness.py work-capacity`（与 `--host devin`）核实各宿主实时可用席位，依上下游依赖顺序通过 `bin/harness.py work-dispatch` 派发作者与科学审稿人（单一宿主冷却时可优先推进其他独立链条）。
   - 用 `work-show --mine`、`work-dispose` 与必要的跨链核账/抽检做推进决策（采用、送独审、定点返修、收束交付）；对暂缺条件的具体待办用 `bin/harness.py work-wait` 登记具名依赖。
   - **避免短睡轮询与空档自创一线杂活**：依赖/容量阻塞项会自动归入 `waiting`（具体外部/定时等待另用 `work-wait`）；当所选责任范围已无任何 `actionable` 待办、确实只剩在途 worker 或具名依赖时，再执行单次阻断等待：
     ```sh
     .venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800
     ```
     （注意 `--after` 只按同一身份与任务选择过滤 `new`，所选范围仍有 `actionable` 待办时会立即返回。）
3. **采用回件与处理 Flow-Lock 缺失**：
   - 用 `bin/harness.py work-show --mine` 与 `work-dispose` 检查并采用作者回件和独审意见。
   - 若离线 Flow-Lock CSV（如 `01_final_locked_flow_catalog_v2.csv`）缺少新增或长尾 Flow 条目，**不要因为离线 CSV 缺行就卡死已完成的 Process**：改用在线 TianGong CLI（`tiangong-lca dataset flow get` + `dataset process validate`）核验 Flow UUID 存在性与写后读回结果，并在交付说明中注明。
4. **交付与结案**：
   ```sh
   .venv/bin/python bin/check_package_closure.py <package_dir>
   .venv/bin/python bin/demand.py deliver-package <package_id> --result-ref <ref> --evidence <path> --stage --summary "<stage_summary>"
   ```
   确认最终交付后标记任务完成（`bin/harness.py work-complete`），若关联需求卡关单则补充可选耗时/质量参数以便统计团队吞吐。

---

## 3. 快速启动

复制 [`prompts.md`](prompts.md) 中的 **提示词 2A（按飞书需求组织场景包）** 或 **提示词 2B（现有包快速收敛收口）** 发给主审 Agent 即可开始。
