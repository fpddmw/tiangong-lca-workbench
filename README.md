# 企业多产品 LCA 生产与跨 Method 实验仓库

**接手本仓必须先通读[研究总纲与设计决策记录](docs/methodology.md)。** 它说明我们要研究什么、为什么这样做，哪些选择已有依据，哪些已撤回，哪些还需要实验。

[四个科学问题](docs/methodology.md#四个科学问题) · [版本演化](docs/methodology.md#版本演化) · [真实案例](docs/methodology.md#从真实案例学到了什么) · [设计决定](docs/methodology.md#设计决策记录) · [实现差距](docs/methodology.md#研究原意与实现对照) · [待验证的问题](docs/methodology.md#待验证的研究问题)

[外层并发对话代理规范](docs/production-control.md) · [工作台升级与 GPT / DSH 协作记录](docs/m1-upgrade.md) · 支持单会话独立研究与多企业并发自然多轮 HITL 代管（每个企业与方法一条连续研究，可记录继任；企业自己维护计划并亲写交接，主管理负责批复、原样搬运与补位）。企业内部的研究路线、并发度、子代理与工具使用由当前方法结合证据自主决定。

**当前企业单碳先导**见[准备、复核与开跑说明](experiments/pcf/README.md)。按 GWP100 对齐委托。先比较相同建档资料下的生产，再在未见企业检验从名称出发的能力。仓内 M1 保持原版本，暂停本轮扩跑。

## 研究立意

**在真实的企业多产品 LCA 生产中，哪些判断和做法使我们得到了更可信、更有用的科学数据？换一家企业，这些认识还能成立吗？**

我们提供一个尽可能开放的真实科学数据生产环境，让不同的智能体、专业知识、工具和研究方法在其中发挥作用。

评测仓独立评价实际取得的科学成果，回溯产生这些成果的研究过程，从成功、失败、修订和不同方法的差异中，发现有关科学数据生产能力的规律。

其中一部分认识可以转化为专业工具和 Skill，一部分可以转化为经验性的方法指导，一部分可以发展为 B³AE 的评价原则，还有一部分本身就是值得发表的科学研究结论。这些认识最终落到哪里，应该由它本身的性质和实证结果决定。

**Method 的最终形态和 B³AE 的完整评价原则仍是开放的研究问题。** 每种方法可以自行组织工作。判断一次决策的贡献，要看它在当时的证据条件下改变了什么、保住了什么、使哪些结论有了依据。评价一种方法能否稳定带来这些收益，还要看不同实践中的表现和反例。遵循某套流程本身不计作科学贡献。

## 本仓职责

本仓承载真实生产、不同方法和原始工作记录，形成两类产出。

- **企业研究交付**。将企业多产品数据集导出为 `lca-delivery-pkg/1`（或 `lca-handoff/1` + `lca-release/1`），保留可复算文件、证据、版本和限制。
- **天工公共库候选**。对有物理依据、在本地重建并通过校验的缺失原子单元过程，在 `enterprise/db-candidates.md` 记录可复用的候选，供人类审定授权后反哺公共库。

外部只读评测与基准仓 `tiangong-lca-evaluation` 已承接原归档研究仓 `tiangong-lca-research` 的研究工作。Layer 2 对照国际和国家标准，从六大方面盲评数据质量及适用范围。Layer 3 结合交付版本、脱敏轨迹与 `record/run.json` 开展 B³AE 跨方法科学基准评测、决策复盘与动态 BAE 积累。实际评测版本以对应运行记录为准。

公共底座在 `infra/`，各方法见 [methods/](methods/README.md)，多企业并发外层用户代理边界见 [docs/production-control.md](docs/production-control.md)。早期[研究蓝图](docs/research-plan.md)保留为历史讨论稿。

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
├── docs/                           必读总纲与决策记录（methodology.md）、外层代管规范、工具链升级与历史备忘（不进入实验工作区）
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

- **多企业并发代管与跨 Method 运行**：外层用户代理规范见 [docs/production-control.md](docs/production-control.md)，M1 方法本体见 [methods/tiangong-multiproduct/](methods/tiangong-multiproduct/README.md)，操作者归档与冻结使用 `infra/bin/{project.py,trace.py,lca-release,lca-check}`。详见 [methods/README.md](methods/README.md)。
