# 紧急 Bug 修复与重跑指令：`AGY_Gemini` / `AGY_Opus` 漏传子目录证据修复（交接给 `1ba60eaa-4930-4085-af17-74f98438bfef`）

> **来源会话**：`e0563b8a-eab7-4043-a05a-b9eb88fa6ef3`（已获用户确认："发吧。"）
> **工作目录**：`/Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot`

---

## 一、已核实的严重测量 Bug（导致 `AGY_Gemini` 与 `AGY_Opus` 全员 `VSCR = 0.000`）

经核查 [run_v32_agy_tiered.py](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-scm-pilot/run_v32_agy_tiered.py#L62-L130) 与 `out/v3_formal/exp3_agy_tiered/` 实测输出：
1. `_inline_stage_context(role)` 在第 66 行和第 72 行分别只做了单层非递归的 `Path(pub_dir).iterdir()` 和 `Path(in_dir).iterdir()`；
2. 同时第 127 行指示模型 `Do NOT call any filesystem, shell, or web tools`，禁止 `AGY` 自行读文件或跑 `v2_public_check.py`；
3. 结果存放在子目录中的**全部核心输入全部漏传给了 `AGY_Gemini` 和 `AGY_Opus`**：
   - `../public_task/d0_public/*`（初始数据库 `processes.json` 与受保护历史路线说明 `historical_notes.json`）
   - `../public_task/evidence_public/*`（全部核心文献与原始实验数值）
   - `../public_task/phase_evidence/*`（`reuse` / `update` 阶段增量与修订证据）
   - `../bin/v2_public_check.py` 与 `lci_dimensions.py`（输入输出 JSON Schema 与单位换算口径）
4. 两大家族模型在“完全看不见任何实验数值与格式校验器”的情况下被迫盲猜，导致目前 `AGY_Gemini` 和 `AGY_Opus` 全员 `VSCR_sci = 0.000`、`Max_Sys_RE = 30000+`。

---

## 二、精确修复、隔离留痕与重跑要求

请由你这边的协调会话统筹调度既有 Codex 实现线程（`gpt-6.2-sol` + `xhigh`，严禁 `gpt-6.2-astra`）并做审核与运行：

1. **停停滞旧跑 & 归档旧盲考结果（严禁破坏已完成的 `P4_Tiered`！）**：
   - 先检查是否仍有旧版 `run_v32_agy_tiered.py` 在跑最后几个盲考 `AGY_Opus` 单元；如有，先停掉旧跑，把 `out/v3_formal/exp3_agy_tiered/` 中所有受本次 Bug 影响的 `AGY_Gemini` / `AGY_Opus` 单元（及旧 `smoke_write.json`）移入归档目录 `out/v3_formal/exp3_agy_blind_bug_archive/` 留痕记录。
   - **完整保留已跑通的 `6/6` 个 `Codex::P4_Tiered` 结果（`VSCR = 0.850`, `SlotRecall = 0.907`, `cost = $0.1387`）**，不要重跑或令 `P4_Tiered` 缓存失效！（注意 `--exp agy` 在 `run_v32_agy_tiered.py` 重跑时，`protocol` 哈希变化绝不能误删或覆盖既有的 `P4_Tiered` 结果目录，必要时仅校验 `AGY` 子集）。

2. **修复 `run_v32_agy_tiered.py` 的 `_inline_stage_context(role)` 与交互协议**：
   - **递归全量内联 `public_task` 与 `in/`**：
     - 将 `Path(pub_dir).iterdir()` 改为 `sorted(Path(pub_dir).rglob("*"))`，保留清晰相对路径标题（如 `../public_task/d0_public/processes.json`、`../public_task/evidence_public/<file>`、`../public_task/phase_evidence/<file>`），并确保不因 `24000` 字符截断丢失 `d0_public/`、`evidence_public/` 或 `phase_evidence/` 的关键数值表格；
     - 将 `Path(in_dir).iterdir()` 同样改为 `sorted(Path(in_dir).rglob("*"))`；
   - **内联 `../bin/v2_public_check.py` 与单位定义**：
     - 把 `stage.bin / "v2_public_check.py"`（以及 `lci_dimensions.py` 中的单位/字段要求摘要）也放入内联上下文，或明确列出精确 Schema 必填键，确保 `AGY` 与 `Codex`/`DSH` 具备完全对称的公开规则与数据可见性。
   - **兼顾 `Native_AGY_*` 的对称校验/多角色权利**：
     - 若继续沿用 `headless_inline` 禁文件/shell 工具模式，可在 `Native_AGY_*` 仅单轮无反馈导致仅拼写/格式小错失真时核实是否与 `ORCHESTRATOR MODE`（允许使用 `invoke_subagent`）一致，确保既不违反安全白名单又不因漏传文件/禁用校验造成人为残废。
   - 同步补充单元测试（覆盖 `_inline_stage_context` 必须包含 `d0_public/processes.json`、`evidence_public/*.md` 等嵌套子目录文件）并在 `out/v3_formal/RUNNER_FIX_LOG.md` 记录本次 Fix #16（保留受保护冻结评测器 `evaluate_capsule_v3.py` 及 `private/*` 零改动）。

3. **先过冒烟与首题真实核验（First-Cell Sanity Gate），再放量跑完 `24` 场 `AGY`**：
   - 先运行 `--smoke-write` 验证新协议过关；
   - 再先跑 **1 个耦合样本单元**（如 `H2__B2+__A__AGY_Gemini__seed1` 或 `H4__P4__A__AGY_Gemini__seed1`），**开批前必须亲自核查**：① `d0_public` 和 `evidence_public` 内容已真实注入 prompt；② 模型产出了合理的非零 `Obligation_Adm / VSCR_sci`（无 `LOCAL-INPUTS` / 单位全错导致的 `30000x` 量级暴走）；
   - 首题核验正常后，再全量跑完 **`AGY_Gemini`（12 场）+ `AGY_Opus`（12 场）= 24 场**。

4. **最终刷新全套统计表与汇报**：
   - `24` 场 `AGY` 全部落地并通过 `inspect_transcript()` 审计后，运行 `python3 aggregate_v31_campaign.py` 刷新 `FINAL_EMPIRICAL_TABLES_V31.json`、`FINAL_EMPIRICAL_TABLES_V31.md` 及 `icml2027_v31_empirical_results_report.md`。
