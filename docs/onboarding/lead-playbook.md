# 场景主审（Task Lead）实操手册

本手册面向负责整包（Package）或成组飞书需求的场景主审（对应 [`roles/task-lead.md`](../../roles/task-lead.md) 与 [`workbench-package-lead`](../../.agents/skills/workbench-package-lead/SKILL.md) Skill）。  
主审负责把**关联上下游工序组织成边界闭合的交付包**，通过 `bin/worker.py` 并发委派作者（Author）与只读科学审稿人（Reviewer）协同收敛。

---

## 1. 核心原则：低摩擦、抓全局、只守 5 条红线

- **以飞书需求行定义交付边界**：把同一工艺链或明确耦合的上下游工序编入同一个场景包；混杂多个不相关场景时用 `bin/demand.py expand-package` / `update-plan-doc` / `review-request` 调整并送核收，不要硬扛全库大杂烩。
- **保持原目录与原账本**：接续既有包时留在原包目录与 `.control/workbench.sqlite` 任务上下文下，不另起炉灶。
- **主审定全局与把关，绝不整卡代劳**：
  - **禁止亲自编写单卡 JSON 数据或修改本仓库生产代码（`bin/`、`tests/` 等）**：主审只做场景切片、高信息量派工、关键抽查、公用工程流签字与收束交付；具体取证、写候选 JSON 与修数全部通过 `.venv/bin/python bin/worker.py dispatch` 交给 Author，由只读 Reviewer 独立核账；真遇平台或边界硬阻断须破例手动修补/覆盖时，必须带 `--override-reason` 留痕并交用户知情。
  - **禁止 1 分钟高频轮询 `status`**：Worker 完成取证 + 建模 + 独立审稿通常需要 20–40 分钟。派出后直接执行单次阻塞等待：`.venv/bin/python bin/worker.py wait --timeout 1800`。
- **共享公用工程签字与耦合总装把关**：对电、水、气、汽运、通用药剂等跨链共用底座，用 `demand.py list-overlay --review-status provisional` 复核背景源后用 `demand.py verify-flow` 签字为 `lead_verified`。

---

## 2. 标准作业闭环

1. **自检与接包盘点**：
   ```sh
   .venv/bin/python bin/setup_local.py --doctor
   .venv/bin/python bin/worker.py pools --json
   .venv/bin/python bin/demand.py list-packages
   .venv/bin/python bin/demand.py claim-package <package_id>
   ```
2. **并发派工与单次长等待（禁止短睡轮询）**：
   - 使用 `.venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach` 按需并发派出 Author（`pools.py` 自动按 `grant_api > subscription` 优先级路由并严格用 `flock` 守住并发上限，遇到限流/起不来会在落库写前透明故障切换）。
   - 若仅剩在途 Worker，禁止高频轮询 `worker.py status`：直接执行单次阻塞等待：
     ```sh
     .venv/bin/python bin/worker.py wait --timeout 1800
     ```
     （任一在途 Worker 结束即立刻唤醒返回。）
   - 若需手动发起独立只读科学审稿，使用 `.venv/bin/python bin/worker.py review --unit <DEMAND_ID> --artifacts ... --question "..."`。
3. **落库读回与处理 Flow-Lock 缺失**：
   - Author 拿到独立审稿 `verdict: "pass"` 后，直接通过 `bin/persist_card.py` 完成在线入库、`stateCode=0` 读回核验并关单（`draft_for_review`）。
   - 若离线 Flow-Lock CSV（如 `01_final_locked_flow_catalog_v2.csv`）缺少新增或长尾 Flow 条目，**不要因为离线 CSV 缺行就卡死已完成的 Process**：改用在线 TianGong CLI（`dataset flow get` + `dataset process validate`）核验 Flow UUID 存在性与写后读回结果，并在交付说明中注明。
4. **交付与结案**：
   ```sh
   .venv/bin/python bin/check_package_closure.py workspace/runs/<DEMAND_ID>
   .venv/bin/python bin/demand.py deliver-package <package_id> --result-ref <ref> --evidence <path> --stage --summary "<stage_summary>"
   ```
   确认整包范围全部就绪后，去掉 `--stage` 执行整包终版交付并在关联需求卡上补充可选耗时/质量统计参数。

---

## 3. 快速启动

无论你是第一次接触本工作区还是接手现有整包，把 [`prompts.md`](prompts.md) 中的 **提示词 0（不知道该怎么开始，问一个 Agent 自动引导全流程）**、**提示词 2A（场景包接包并发）** 或 **提示词 2B（快速收敛收口）** 发给主审 Agent 即可开始。
