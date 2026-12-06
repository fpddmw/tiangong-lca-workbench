# 场景主审（Task Lead）实操手册

本手册面向负责整包（Package）或成组飞书需求的场景主审（对应 [`roles/task-lead.md`](../../roles/task-lead.md) 与 [`workbench-package-lead`](../../.agents/skills/workbench-package-lead/SKILL.md) Skill）。  
相比学生单卡模式，主审负责把**关联上下游工序组织成边界闭合的交付包**，并按原委派安排作者与只读科学审稿人协同收敛。

---

## 1. 核心原则：面向飞书需求表切片，而不是死守历史数据库分包

- **以飞书需求行定义交付边界**：把同一工艺链或明确耦合的上下游工序编入同一个场景包；混杂了多个不相关场景的大包，应在启动时拆成清晰 Stage 或独立小包（`bin/demand.py expand-package` / `update-plan-doc`），不要硬扛全库大杂烩。
- **保持原目录与原分配**：接续既有包时留在原包目录与看板所绑定的原委派下，不另起炉灶。
- **主审定全局与把关、必要时破例介入、独审保持只读**：默认由作者（[`roles/data.md`](../../roles/data.md)）承担有界单元取证与建模、只读科学审稿人（[`roles/reviewer.md`](../../roles/reviewer.md)）独立核账。主审聚焦五类高维工件——**场景切片与边界、上下游依赖与工期排期、高信息量委派合同、关键回件针对性抽查与跨链对账、以及推进/送审/返修/暂缓/收束决策**。凡影响选供、模型边界或采用结论的深度核查都是主审正当工作；需要破例亲自修正关键阻断点时，可通过 `--override-reason`、`demand.py verify-flow`、`register-flow --force --override-reason` 或在原委派中登记具名决定 留痕写明原因，修完即回到场景主审视野，既不整卡代劳，也不做不顾依赖的机械填席器。
- **共享公用工程签字与耦合总装把关**：对电、水、气、汽运、通用药剂等跨链共用底座，用 `demand.py list-overlay --review-status provisional` 复核背景源后用 `demand.py verify-flow` 签字为 `lead_verified`（严防联产/副产错绑）；高耦合全网总装（如 >10 节点等复杂系统）由强主审亲自核对把关。执行配置按[生产宿主](../tools/production-host.md)与 `.control/pools.json` 核实。

---

## 2. 标准作业闭环

1. **接包与盘点**：
   ```sh
   .venv/bin/python bin/setup_local.py --doctor
   .venv/bin/python bin/demand.py list-packages
   .venv/bin/python bin/demand.py claim-package <package_id>   # 已有包可用 show-package 核原范围
   ```
2. **规划派工、深度处置与长等待**：
   - 根据 `.control/pools.json` 核执行池角色和席位，按上下游依赖顺序委派作者和科学审稿人。一个执行池受限时可优先推进其他独立链条。
   - 用 `demand.py show-package` 和实际回件核对采用、送独审、定点返修与收束交付。对暂缺条件的待办在原计划登记具名依赖。
   - **避免短睡轮询与空档自创一线杂活**：其余只剩在途作者或具名依赖时，在原计划记录复查条件，沿原回件渠道接续。
     ```sh
     .venv/bin/python bin/demand.py show-package <package_id>
     ```
     用此命令重查当前包状态，实际等待沿原回件渠道。
3. **采用回件与处理 Flow-Lock 缺失**：
   - 看板沿 `demand.py show-package` 核成员，原独审意见与作者回件沿原委派采用。
   - 若离线 Flow-Lock CSV（如 `01_final_locked_flow_catalog_v2.csv`）缺少新增或长尾 Flow 条目，**不要因为离线 CSV 缺行就卡死已完成的 Process**：改用在线 TianGong CLI（`tiangong-lca dataset flow get` + `dataset process validate`）核验 Flow UUID 存在性与写后读回结果，并在交付说明中注明。
4. **交付与结案**：
   ```sh
   .venv/bin/python bin/check_package_closure.py <package_dir>
   .venv/bin/python bin/demand.py deliver-package <package_id> --result-ref <ref> --evidence <path> --stage --summary "<stage_summary>"
   ```
   确认最终交付后用 `demand.py accept-package` 核中央回执。关联需求卡关单时可补充耗时和质量参数。

---

## 3. 快速启动

复制 [`prompts.md`](prompts.md) 中的 **提示词 2A（按飞书需求组织场景包）** 或 **提示词 2B（现有包快速收敛收口）** 发给主审 Agent 即可开始。
