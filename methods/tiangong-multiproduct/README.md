# 企业多产品 LCA 科学研制方法（M1 `tiangong-multiproduct`）

本目录承载 M1 生产方法本体，负责企业多产品全生命周期数据的调查取证、工艺重建、本地建模与自建补缺、原生计算、科学反证、轨迹留存与本地冻结交付。正式独立科学评价（Layer 2 **六大评价方面 × 国际/国家标准**）与 Layer 3 **B³AE 跨方法基准/动态 BAE 复盘**统一由外部只读评测与基准仓 `tiangong-lca-evaluation` 接收冻结交接索引或最小稳定交付包开展；自治边界与硬红线见 [AGENTS.md](AGENTS.md)。

## 研究者如何开工

在工作区读完 `task.md` 与获准输入后，直接从委托要回答的科学问题切入：

- **新企业或产品族研究**：打开 [lca-production](.agents/skills/lca-production/SKILL.md) 摸清生产体系、组织边界与关键未知量；涉及分批路线、并发取舍、交回对话或换会话交接时调用 [lca-research-planning](.agents/skills/lca-research-planning/SKILL.md)。
- **单项修订或专题补证**：直接进入对应工艺、模型与未决问题，无需强行重做全企业调研。
- **专业难点按需调阅**：遇到工艺清单反推、背景库缺口自建、总账分配、外部参照差距拆解或结构不确定性，调用 [lca-modeling-decisions](.agents/skills/lca-modeling-decisions/SKILL.md) 及其三份参考资料；遇到高风险假设或结果异常，调用 [lca-production-review](.agents/skills/lca-production-review/SKILL.md)；准备阶段或最终交付时，调用 [lca-production-release](.agents/skills/lca-production-release/SKILL.md)。

单会话可以独立完成从研究规划到冻结交付的全过程；鼓励按现场需要自主充分利用并发、原生子代理、检索与核查脚本推进工作。

| 研究场景 | 入口文档 |
| --- | --- |
| 企业生产体系认识、多产品联合约束与共享推广 | [lca-production](.agents/skills/lca-production/SKILL.md) · [默认契约与权利](.agents/skills/lca-production/references/production-defaults.md) |
| 持续研究规划、分批聚焦、并发整合与换会话交接 | [lca-research-planning](.agents/skills/lca-research-planning/SKILL.md) · [接续与交接示例](.agents/skills/lca-research-planning/references/continuation-examples.md) |
| 工艺重建、证据边界、缺口本地自建、多产品对比与不确定性 | [lca-modeling-decisions](.agents/skills/lca-modeling-decisions/SKILL.md) · [数据规则](.agents/skills/lca-modeling-decisions/references/data-rules.md) · [工艺重建推导](.agents/skills/lca-modeling-decisions/references/process-reconstruction.md) · [对比与可辨识性](.agents/skills/lca-modeling-decisions/references/comparison-and-inference.md) |
| 科学反证、驱动流/差异/背景投影诊断与独立复核委托 | [lca-production-review](.agents/skills/lca-production-review/SKILL.md) · [命令参考](.agents/skills/lca-production-review/references/checks-cli.md) |
| 交付一致性核验、冻结登记与交付包导出 | [lca-production-release](.agents/skills/lca-production-release/SKILL.md) · [轨迹说明](.agents/skills/lca-production-release/references/trajectory.md) |
| 公共只读 CLI、本地求解器与采集工具 | `common-capabilities.md`（隔离运行工作区内） |

## 工作材料与目录用途

```text
projects/<企业>/                       本地工作材料，Git 忽略
  brief.md                            委托原意、用途、覆盖范围与授权边界（不随日常认识改写）
  enterprise/                         企业级综合认识、谱系、未决问题、权利与共享台账
    overview.md                       研究者首次形成综合判断后写入：生产体系认识与动态研究计划
    products.csv                      交付分母与谱系（保留原始 ID，沿用 family,role,depth,shared_with,limitations 等列）
    questions.md                      纯文本活白板：仍会改变结论的真问题与下一步核实（已解决项归 ## 已解决事项）
    db-candidates.md                  研制期随手登记：本地有据自建、过校验且具复用价值的公共库候选过程
    evidence-registry.json            输入证据溯源（E1–E5）与 7 项布尔数据权利登记
    shared-facts.json                 企业共用事实、版本与受影响产品 needs_recheck 传播状态
    sources/                          经核准的企业原始资料
  runs/<工作项>/                       可独立调查、建模、计算或复用的工作项（一项可服务多产品）
    task.json  report.md  handoff.json
    sources/  refs/  work/            自建 TIDAS 原件须存于独立子目录（如 work/processes/ 或 refs/）以随交付入 evidence/
  self_eval/                          隔离存放的生产自检与独立反证记录（绝不混入交付数值或外部评议）
  frozen-flow-catalog.json            经授权核实的远端共享新流目录
  trajectory/<版本>/                   会话索引、脱敏事件、文件哈希快照
  trajectory/_files/                  按内容去重的历史文件
  releases/<版本>/                     bin/lca-work release 冻结的只读交付（delivery.json）
projects/.release-index/<企业>/        供外部评价仓只读接收的冻结交接索引（lca-handoff/1）
```

注：`project init` 会初始化 `brief.md`、`enterprise/{products.csv,questions.md,evidence-registry.json,shared-facts.json}` 与 `frozen-flow-catalog.json`，**不会自动创建 `enterprise/overview.md` 或 `enterprise/db-candidates.md`**，由研究者在形成有内容的综合判断或产出可复用自建过程时自然写入。

## 工程环境与工具链

以 Python 3.12、Node 24 与天工 CLI 0.4.7 验证；项目、自检与归档脚本仅依赖 Python 标准库。核验本机引擎与契约可执行：

```sh
tiangong-lca dataset process contract --json
tiangong-lca setup model-calculation --check --json
```

运行区统一薄入口为 `bin/lca-work`（内部模块隔离于 `bin/_lib/`）；生产仓外部操作者另有 `infra/bin/{prepare_run.py,project.py,trace.py,dsh_trace.py,lca-release,lca-check}`。源码仓与 `skills-lock.json` 原样锁定 253 个上游 Skill 文件，隔离运行区按 `method.json` 精确挂载 20 个可见 Skill（10 个精选天工上游 + 5 个本地核心 + 5 个公共信息获取）。
