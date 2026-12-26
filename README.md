# 企业多产品 LCA 生产与跨 Method 实验仓库

[高并发 HITL 常驻主管理规范](docs/production-control.md) · [工作台升级与 GPT / DSH 协作记录](docs/m1-upgrade.md) · 支持单会话独立研究与常驻主管理多轮高并发推进。研究路线、并行度与任务粒度由当前方法结合证据决定。

## 研究立意

**在真实的企业多产品 LCA 生产中，哪些判断和做法使我们得到了更可信、更有用的科学数据？换一家企业，这些认识还能成立吗？**

我们提供一个尽可能开放的真实科学数据生产环境，让不同的智能体、专业知识、工具和研究方法在其中发挥作用。

我们独立评价它们实际取得的科学成果，回溯产生这些成果的研究过程，从成功、失败、修订和不同方法的差异中，发现有关科学数据生产能力的规律。

其中一部分认识可以转化为专业工具和 Skill，一部分可以转化为经验性的方法指导，一部分可以发展为 B³AE 的评价原则，还有一部分本身就是值得发表的科学研究结论。这些认识最终落到哪里，应该由它本身的性质和实证结果决定。

**Method 的最终形态和 B³AE 的完整评价原则仍是开放的研究问题。** 每种方法可以自行组织工作。判断一次决策的贡献，要看它在当时的证据条件下改变了什么、保住了什么、使哪些结论有了依据。评价一种方法能否稳定带来这些收益，还要看不同实践中的表现和反例。遵循某套流程本身不计作科学贡献。

## 本仓职责

本仓承载真实生产、不同方法和原始工作记录，形成**企业研究交付 + 天工公共库候选反哺**双产出：一方面将规范化的企业多产品数据集导出为 `lca-delivery-pkg/1`（或 `lca-handoff/1` + `lca-release/1`），交由外部只读评测与基准仓 `tiangong-lca-evaluation`（v7.1 / v8，已合入原归档研究仓 `tiangong-lca-research`）在 Layer 2 对照国际和国家标准从六大方面盲评数据质量及适用范围，在 Layer 3 结合交付版本、脱敏轨迹与 `record/run.json` 开展 B³AE 跨方法科学基准评测、决策复盘与动态 BAE 沉淀；另一方面将生产中本地有据物理自建、通过校验的缺失原子单元过程沉淀至 `enterprise/db-candidates.md`，供人类审定授权后反哺天工公共库。公共底座在 `infra/`，各方法在 [methods/](methods/README.md)，高并发 HITL 常驻主管理与多轮推进边界见 [docs/production-control.md](docs/production-control.md)。早期[研究蓝图](docs/research-plan.md)保留为历史讨论稿。

## 目录结构

```text
├── infra/                          公共技术设施、默认信息获取前景与操作者出口（所有 Method 共享）
│   ├── common-capabilities.md      公共只读 CLI、本地求解三步、中性交付约定
│   ├── acquisition-skills/         5 个纯操作信息获取工具（Method 未自带时默认配给）
│   └── bin/                        prepare_run.py / env_run.py / project.py / trace.py / lca-check / lca-release / check_skill_lock.py
├── methods/                        一等自包含 Method 目录（互不混杂）
│   ├── README.md                   方法清单、能力分界、原生启动与交付命令
│   ├── generic-native/             M0 原生基线
│   ├── tiangong-multiproduct/      M1 天工企业多产品方法
│   ├── sdai-lca-skills/            SDAI LCA Skills
│   ├── parakeet-bom/               BOM 映射
│   ├── ai-agents-for-lca/          双代理交互
│   └── lciminer/                   LCIMiner 洁净室重实现
├── docs/                           高并发 HITL 常驻主管理规范（production-control.md）、工具链升级与历史备忘（不进入实验工作区）
├── skills-lock.json                全部 253 个锁定上游 Skill 文件的 SHA-256 清单
└── tests/                          全仓回归测试
```

## 快速上手

- **验证本机工具链与锁定完整**：`make check && make test`
- **从同一任务启动不同 Method**（`$ROOT` 为仓库外新目录）：

```sh
python3 infra/bin/prepare_run.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017"
python3 infra/bin/prepare_run.py --method tiangong-multiproduct \
  --run-id R042 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R042"
```

- **高并发多轮 HITL 生产与跨 Method 运行**：统一主管理规范与双出口分发见 [docs/production-control.md](docs/production-control.md)，M1 方法本体见 [methods/tiangong-multiproduct/](methods/tiangong-multiproduct/README.md)，操作者归档与冻结使用 `infra/bin/{project.py,trace.py,lca-release,lca-check}`。详见 [methods/README.md](methods/README.md)。
