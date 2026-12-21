# 一家企业怎样开工

主会话贯穿企业项目。第一件事是把最终想回答的问题写清楚，例如哪些产品能做厂门核算，哪些差异可以解释。把任务原话留在 `brief.md`，另列对象、参考期、厂址、单位、系统边界、可用资料、交付上限和未决项。补记实际模型、天工 CLI、工具版本及可用资料。

生产与复查可按问题选用 [默认生产契约](production-defaults.md)、[生产 Skill](../skills/lca-production/SKILL.md)、[复核 Skill](../skills/lca-production-review/SKILL.md) 及[机器检查和数值交付](production-checks.md)。后文的步骤是工作示例。产品选择、工具组合、任务拆分和代码组织依委托与证据确定。

## 1　先查企业再拆工作

主会话在仓库根目录运行。以下代号和任务可以直接替换。

```sh
python3 bin/project.py init firm '核实厂门产品清单和比较条件，先做公开调查。'
python3 bin/project.py add firm survey '按厂址、时期、产线、型号核对工艺和资料。'
```

使用 `lca-sci-search` 和 `web-resource-acquire` 查企业披露、环评、产品声明与规格书。按缺口调用论文、专利、附件 Skill。文本能直接读就定位表页，复杂文档再用 `document-granular-decompose`。在 `enterprise/products.csv` 记产品与来源，企业公共事实另写 `enterprise/overview.md`，每条带适用范围、出处和失效条件。

首轮选品按[研究纲领第六章](research-plan.md)快筛。若要研究跨产品差异，可选有可核实关联的对象，另找不同基地、期间或工艺检验共用假设。若工厂与产线对不上，先把这一点报告清楚。企业层负责共用证据，核算单位仍是产品。

## 2　按产物分工

```sh
python3 bin/project.py add firm a '按已确认口径制作 A 的前景过程和厂门模型。' --delivery candidate
python3 bin/project.py add firm b '核实 B 的工况，检查 A、B 是否共用计量边界。'
python3 bin/project.py status firm
```

主会话直接派原生子代理，给出项目绝对路径和工作项、当前规则、共用引用、可读证据、交付范围。独立任务可以并行。共用过程只维护一份，相关产品按精确版本引用。子代理在自己的工作目录内写入，补查和修正先找原作者，原会话不可用时直接交接。

交付包含 `report.md` 与 `handoff.json`。报告回答完成度、数字依据、排除的解释和使用限制。交接只留下一位作者要用的事实。原生线程标识可由主会话随派发提供，子代理从自身环境获取自己的 ID。没有可靠 ID 时省略，切勿补造。

```json
{
  "status": "partial",
  "summary": "已核对同年总表，但暂不能确定是否含公共设施。",
  "next": "查总表接线图或分表说明，影响 A 和 B。",
  "friction": []
}
```

需要自动关联时另带 `thread_id` 和 `parent_thread_id`，见[轨迹说明](trajectory.md)。每项交付由主会话核实。状态展示来自现有文件，退出码或作者自述不能证明数据合格。

## 3　用天工原有工具做过程与模型

- 查库用 `process-hybrid-search`、`flow-hybrid-search`、`lifecyclemodel-hybrid-search`，核实语义、定量参考、地域、技术、UUID 和版本。共享流见[批前约定](../AGENTS.md#批前确认共享-flow)。
- 过程与模型用 `process-automated-builder`、`lifecyclemodel-automated-builder`、SDK 和 CLI。先做有依据的实物清单，再衔接背景过程。禁止从足迹汇总反造清单。年度量、废物、双语和引用按[数据规则](data-rules.md)执行。
- 候选放 `work/`，原件放工作项的 `sources/`。使用企业公共资料时把本次引用的确切版本复制到工作项，保留同一哈希，避免锚点跨目录。交 `work/evidence-anchors.json` 和 `refs/checked-flows.json`。由 `lifecycleinventory-review` 协助查错。
- 先核单位、守恒和引用，再用已配置的计算引擎或天工 utilities 计算可用网络、贡献与敏感性。记录引擎、方法、背景库版本、命令、输入、输出与失败项。数据集通过结构校验不能代替计算或科学评议。

```sh
p=projects/firm
r="$p/runs/a"
python3 bin/gate.py "$r" --strict --flow-catalog "$p/frozen-flow-catalog.json" \
  --reference-documents "$r/refs/checked-flows.json" --json
```

公开资料不足时先追查替代来源、工程关系和有条件的代理，分开报告不可访问、证据冲突和确无公开数据。研究情景与入库候选分开交付。报告和候选留本地。仅在用户明确授权且任务为 `draft` 时，由主会话用 `bin/persist.py` 对项目工作区核对身份、门禁、写入回执和精确读回。已发未确认先查原请求。

## 4　凭据和接手

`bin/env_run.py` 沿用工作台的角色配置。按需使用已有受保护的工作台环境入口，无须复制凭据。下例在同一组 Git 工作树中指向已有主工作树。独立部署时在本仓使用同样的入口和个人配置，格式见 [示例](../.env.example)，要求文件属于当前用户、权限 0600。

```sh
env_runner=bin/env_run.py
# 本机共用已配置的工作台时，可将上面一行换成以下路径
# env_runner=../tiangong-lca-workbench/bin/env_run.py
WORKBENCH_WORKER=1 python3 "$env_runner" research -- tiangong-ai --version
WORKBENCH_WORKER=1 python3 "$env_runner" readonly -- tiangong-lca dataset flow contract --json
```

重新进入项目先运行 `status`，再看原任务、交付、最新共享事实和影响范围。更新证据前保留旧版，新增问题写入 `followup.md`，重要版本在交接时[归档](trajectory.md)。不需要为每次小改动开一个新会话。

## 5　生产职责边界、交付终点与研究侧衔接

1. **生产侧职责与授权上限**：生产主会话及所有子会话仅负责 LCA 工程生产与专业自检（单位、引用、物料与能量平衡、边界、敏感性及原表对照），可向研究侧提交技术判断与方法建议，**无权自行启动或委派正式评测、独立多标准审计（六大评价方面 × 国际/国家标准）、独立时间线摘录、LLM Judge、决策贡献裁决、Method 定稿或 B³AE 案例采纳/修订**。另开子代理、只读运行或更换模型均不改变上述授权范围。
2. **截断报告与两轮补救纪律**：不设「累计截断低于固定阈值即直接达标」的判定要求；任何截断结论必须注明适用规则、分母、覆盖范围与估算依据。对占比 `>= 5%` 的关键过程/交换、物理失衡、`> 3%` 截断或严重代理失配，须按[默认生产契约](production-defaults.md)执行第二轮实质性补救，严禁以 `background_limitation` 搪塞或展平 `stage_lci`。发现冲突或不足如实报告，不得为满足阈值调数；交付须保留适用条件、代理与假设、有据排除、未解问题、原始证据、计算文件、交接及原生会话轨迹。
3. **生产交付终点与研究侧启动条件**：生产交付终点为“通过门禁与生产自检的本地数据/模型、计算输入输出、隔离于 `self_eval/` 的自检与未决清单、冻结交付包/只读交接索引（含可选 `bin/lca-release export-pkg` 最小稳定交付包）及 `trace` 快照”。到达交接点即停，待用户或独立评价仓另行读取冻结快照、最小稳定交付包或只读交接索引启动正式评测，或下达明确的新生产/补查指令再续做。
4. **研究侧产物单列隔离**：已有研究侧复核文件（如 `evaluation/auto-r2-*`）单列归档，不作为生产输入，生产侧严禁直接采纳其数字替换旧成果或自行修订。此前对凭据、远程写入与对外发布的限制不变。
