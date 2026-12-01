# 场景主审（Task Lead）实操手册

本手册面向负责整包（Package）或成组飞书需求的场景主审（对应 [`roles/task-lead.md`](../../roles/task-lead.md) 与 [`workbench-package-lead`](../../.agents/skills/workbench-package-lead/SKILL.md) Skill）。  
相比学生单卡模式，主审负责把**关联上下游工序组织成边界闭合的交付包**，并在需要时通过 `bin/harness.py` 委派作者与只读科学审稿人协同收敛。

---

## 1. 核心原则：面向飞书需求表切片，而不是死守历史数据库分包

- **以飞书需求行定义交付边界**：把同一工艺链或明确耦合的上下游工序编入同一个场景包；混杂了多个不相关场景的大包，应在启动时拆成清晰 Stage 或独立小包（`bin/demand.py expand-package` / `update-plan-doc`），不要硬扛全库大杂烩。
- **保持原目录与原分配**：接续既有包时留在原包目录与 `harness.sqlite` 任务上下文下，不另起炉灶。
- **主审定边界、必要时直接下场、独审保持只读**：默认让作者（[`roles/data.md`](../../roles/data.md)）建模、只读科学审稿人（[`roles/reviewer.md`](../../roles/reviewer.md)）核账；**分工边界要清晰**：凡预计超过 **3 分钟** 或超过 **2 条命令** 的一线工作（长文献/Excel 拆解、完整 Process/Flow 建模、批量脚本/画图、数十次 CLI 排查或整卡返修），**一律外派给作者/独审执行**；主审保留“必要时外科手术式介入”的自由——仅限 **1–2 行错绑纠偏、工作流解锁**（`--override-reason`、`demand.py verify-flow`、`register-flow --force --override-reason`、`harness.py work-decision-record --override`），绝不越位整卡代劳。
- **共享公用工程签字与大图总装把关**：对电、水、气、汽运、通用药剂等跨链共用底座，用 `demand.py list-overlay --review-status provisional` 复核背景源后用 `demand.py verify-flow` 签字为 `lead_verified`（严防联产/副产错绑）；超过 ~10 节点全网总装留在强主审亲自核对。DSH 默认使用 `.control/profiles/dsh.json`（`effort: "high"`）避免空转，极复杂模型按需显式指定 `dsh-max.json`；使用 Devin 个人 Pro 账号时，建议在 `.control/runtime.local.json` 设置 `"devin_max_concurrency": 2` 并配合 `.control/profiles/devin-swe21-dsh.json`（Devin 写 + DSH `high` 审），避免把窄 Pro 额度消耗在独审和并发重撞上。

---

## 2. 标准作业闭环

1. **接包与盘点**：
   ```sh
   .venv/bin/python bin/setup_local.py --doctor
   .venv/bin/python bin/demand.py list-packages
   .venv/bin/python bin/demand.py claim-package <package_id>   # 或用 harness.py work-show --mine 接续已有包
   ```
2. **派工与只读审稿（短决策循环 + 派满即真睡）**：
   - 使用 `bin/harness.py work-capacity`（DSH 与 `--host devin`）查看可用宿主配额（个人 Devin Pro 控制在 `<= 2` 席，溢出任务与只读独审交 DSH）。
   - 通过 `bin/harness.py work-dispatch` 向作者和科学审稿人派发明确边界的任务简报；**每次唤醒只跑短循环：`收件 → 裁决(adopt/revise/hold) → 补派空席 → 回到长睡`**。
   - **派满即真睡，禁 60 秒碎睡，禁空档自创一线杂活**：所有可执行单元都已外派、或等待 Devin Pro 限流（`-32010`）冷却时，只执行一次阻断长等待：
     ```sh
     .venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800
     ```
     （等待冷却时亦可单次睡到明确恢复时间戳），**严禁 60 秒短循环轮询，严禁在等待期间自己下场干一线取证/建模/刷脚本杂活**。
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
