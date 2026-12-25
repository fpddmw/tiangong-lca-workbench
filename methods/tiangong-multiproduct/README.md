# 企业多产品 LCA 生产仓库

本仓负责企业多产品、全生命周期 LCA 数据的调查取证、建模、原生计算、生产自检、轨迹归档与本地冻结交付。正式独立科学评价（Layer 2 **六大评价方面 × 国际/国家标准**）与 Layer 3 **B³AE 跨方法基准/动态 BAE 复盘**统一由外部只读评测与基准仓（`tiangong-lca-evaluation` v7.1/v8，已承接原归档研究仓 `tiangong-lca-research`）接收本仓冻结交接索引或最小稳定交付包开展；完整分工边界见 [AGENTS.md](AGENTS.md)，默认契约与收束判据见 [默认生产契约](.agents/skills/lca-production/references/production-defaults.md)。

## 输入与来源

在这个工作树里打开 Codex 或 agy，直接说出要解决的问题。比如：

> 先调查这家企业近三年的产品、厂址和公开清单。目标是做厂门碳足迹，判断哪些产品可以比较。给我选品依据，先交本地报告。

主会话负责项目目录、企业底稿、交接、自检和冻结交付。可以自己做完的事直接做，有独立工作时才派原生子代理。跨产品共用同一份企业资料，具体模型用天工 TIDAS。用户无需管理会话 ID 或运行队列。

| 想解决的问题 | 从这里开始 |
| --- | --- |
| 一句话启动默认契约、溯源权利与科研收束判据 | [默认生产契约](.agents/skills/lca-production/references/production-defaults.md) |
| 原则、多产品实战脉络与问题保持 | [lca-production](.agents/skills/lca-production/SKILL.md) · [科学数据规则](.agents/skills/lca-modeling-decisions/references/data-rules.md) |
| 参数取证、背景替换、企业总账、回收与情景决策方案 | [lca-modeling-decisions](.agents/skills/lca-modeling-decisions/SKILL.md) |
| 结果诊断、比较分解、伴随变化核查与数值交付 | [lca-production-review](.agents/skills/lca-production-review/SKILL.md) · [诊断命令参考](.agents/skills/lca-production-review/references/checks-cli.md) |
| 交接、续做、轨迹采集与回查 | [原生会话与轨迹](.agents/skills/lca-production-release/references/trajectory.md) |
| 多轮版本整理、接收方抽验、冻结交付与交付包导出 | [lca-production-release](.agents/skills/lca-production-release/SKILL.md)（`bin/lca-work release`） |
| 公共 CLI、数据库与求解器操作说明 | `common-capabilities.md`（运行工作区内） |
| 常驻主管理宪章、双轨协议与双出口分发 | 生产仓根目录 `docs/production-control.md`（不进入隔离工作区） |

## 文件放在哪里

```text
projects/<企业>/                       本地工作材料，Git 忽略
  brief.md                            目标、范围、使用者与授权
  enterprise/                         企业底稿、共享资料、证据权利与共享事实台账
    questions.md                      纯文本活白板：当前左右结论的未结真问题（人与 AI 共用）
    overview.md  products.csv  sources/  # 常态生产由调研起草 products.csv 并经 questions.md 共议定案
    db-candidates.md                  本地有据物理自建、过 process validate 的可回灌天工公共库候选过程清单
    evidence-registry.json            输入证据溯源（E1–E5）与 7 项布尔数据权利登记
    shared-facts.json                 企业共用事实与受影响产品 needs_recheck 传播状态
  runs/<工作项>/                       可交接的产品、共用过程或专题（自建 TIDAS 原件须存于 work/ 或 refs/ 以随交付入 evidence/）
    task.json  report.md  handoff.json
    sources/  refs/  work/
  self_eval/                          隔离存放的生产自检输出（绝不混入交付数值或外部评议）
  frozen-flow-catalog.json            经核实的共享新流
  trajectory/<版本>/                   会话索引、可见事件、文件哈希
  trajectory/_files/                  按内容去重的历史文件
  releases/<版本>/                     bin/lca-work release（或 infra/bin/lca-release）冻结的只读交付包（delivery.json）
projects/.release-index/<企业>/        供外部评价仓只读接收的冻结交接索引（lca-handoff/1）
```

项目目录直接兼容主仓的候选核验和交付工具。研究材料可以跨工作项引用，产品身份以模型、过程 UUID 和版本为准。正式独立评价与决策链分析不在本仓生成，统一由外部评价仓通过只读交接索引接收。

## 工程自查

用 Python 3.12、Node 24 和天工 CLI 0.4.7 验证。项目、自检和归档工具只用 Python 标准库。工作树已有运行环境时可直接执行：

```sh
tiangong-lca dataset process contract --json
tiangong-lca setup model-calculation --check --json
```

最后一项单独检查本机 Model 计算引擎。没有引擎时可先做调查、候选、局部核算与证据核验，标明未算的网络结果。凭据与会话文件留在工作树之外或受保护的个人配置中。

复用基线为工作台 `5f402c2` 的 22 个锁定 Skill、天工角色入口、候选核验、草稿交付、受保护引用和对应测试。会话由宿主运行。运行区统一薄入口为 `bin/lca-work`（内部模块位于 `bin/_lib/`），实验外部操作者另有 `infra/bin/{trace.py,lca-release,lca-check,prepare_run.py}`。旧实验的运行目录和快照不参与执行。
