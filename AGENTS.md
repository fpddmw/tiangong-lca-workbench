# 仓库总约定（生产与跨 Method 实验底座）

## 接手先读

**所有接手本仓研究、设计、开发、实验主持、生产组织、审阅和交接的人与代理，开始工作前必须先通读[研究总纲与设计决策记录](docs/methodology.md)。** 再按任务查阅现行说明、对应版本与实现。涉及研究目标、证据标准、决策权、信息边界、可比性或交付含义的改动，按[维护与交接](docs/methodology.md#维护与交接)同步更新相关决定和依据，保留被替代的理由与尚待验证的部分。

必读要求适用于接手源码仓。保持实验上下文隔离，不把总纲、历史案例或其他方法的规则挂入 `work/` 或转述给受测方法。现场代管按用户授权和[外层并发对话代理规范](docs/production-control.md)执行。

## 仓库定位

本仓定位为**纯数据生产与 Method 承载仓**。完整结构见 [README.md](README.md)，方法分界与运行命令见 [methods/README.md](methods/README.md)。

当前企业单碳先导按[同题生产实验说明](experiments/pcf/README.md)准备。仓内五个对照和独立固定版本的 B³AE PCF Harness 共享委托与公共入口。逐品派发只属于后者。实验说明和批次清单仅供主持人使用。

多企业并发生产的外层并发对话代理边界（每个企业与方法一条连续研究，企业自己制定计划并亲写交接，主管理负责对话跟进、批复、协调、原样搬运与滚动补位，严禁跨法串台、替解科学题或直接改写生产文件）见 [外层并发对话代理规范](docs/production-control.md)；工具链升级与 DSH 流式留痕细则见 [GPT / DSH 协作与工具链升级记录](docs/m1-upgrade.md)。单会话同样可独立完成企业研究规划、生产与交付。

## 职责与红线

1. **双仓职责分离**：本仓仅负责 LCA 数据生产、工程自检、轨迹留存与本地冻结交接（`lca-handoff/1` + `lca-release/1` 与 `lca-delivery-pkg/1`）；**禁止在本仓启动或委派正式独立科学评价（Layer 2 六大评价方面 × 国际/国家标准）、LLM Judge 或 Layer 3 B³AE 基准裁决**，这些统一由外部只读评测与基准仓 `tiangong-lca-evaluation` 负责。该仓已承接原归档研究仓 `tiangong-lca-research` 的研究工作。实际评测版本以对应运行记录为准。
2. **底座与 Method 物理分离**：公共操作说明、默认信息获取工具与归档/导出底座归 `infra/`；每个生产方法完整自包含在 `methods/<id>/`（如 [methods/tiangong-multiproduct/AGENTS.md](methods/tiangong-multiproduct/AGENTS.md)）。不得把某个 Method 的领域规则写进 `infra/`，也不得把 Agent 运行中自建的脚本自动提升为公共能力。
3. **锁定与隔离边界**：禁止篡改 `skills-lock.json` 锁定的 253 个上游文件；禁止提交 `projects/`、`workspace/`、`runs/`、`.env`、`.secrets/` 或任何 `*.local.json`；未经明确授权不执行远端平台写入、远端共享流创建、对外发布或 `git push`（本地离线工作区内按规则自建前景与补缺过程及本地候选 Flow 不受远端门禁限制）。
4. **验证纪律**：改动底座或测试后运行 `make check && make test`。
