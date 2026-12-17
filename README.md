# 企业多产品 LCA 工作仓库

先把一家企业的产品数据做出来，再从实际结果追查哪些判断改善了数据。首轮挑两个可能共享信息的产品，再挑一个检验适用边界的产品。研究依据见[研究纲领](docs/research-plan.md)。

## 输入与来源

在这个工作树里打开 Codex 或 agy，直接说出要解决的问题。比如：

> 先调查这家企业近三年的产品、厂址和公开清单。目标是做厂门碳足迹，判断哪些产品可以比较。给我选品依据，先交本地报告。

主会话负责项目目录、企业底稿、交接和版本。可以自己做完的事直接做，有独立工作时才派原生子代理。跨产品共用同一份企业资料，具体模型用天工 TIDAS。用户无需管理会话 ID 或运行队列。

| 想解决的问题 | 从这里开始 |
| --- | --- |
| 调查、选品、建模、复算、交付 | [生产说明](docs/production.md) · [科学数据规则](docs/data-rules.md) |
| 交接、续做、找回上次证据和产物 | [原生会话与轨迹](docs/trajectory.md) |
| 从产品比较回溯判断，形成下一轮方法 | [评价与反馈](docs/evaluation.md) |
| 验证这一套确实能用 | [合成验收与复跑](docs/native-smoke.md) |

## 文件放在哪里

```text
projects/<企业>/                       本地工作材料，Git 忽略
  brief.md                            目标、范围、使用者与授权
  enterprise/products.csv  sources/   企业底稿与共享资料
  runs/<工作项>/                       可交接的产品、共用过程或专题
    task.json  report.md  handoff.json
    sources/  refs/  work/
  frozen-flow-catalog.json            经核实的共享新流
  trajectory/<版本>/                   会话索引、可见事件、文件哈希
  trajectory/_files/                  按内容去重的历史文件
  evaluation/                         初评、决策链摘要、最终裁定
  distillation/                       方法候选和可复核的 B³AE 问题
```

研究纲领中的 `products/<id>/work/` 对应这里的 `runs/<工作项>/work/`。项目目录直接兼容主仓的候选核验和交付工具。研究材料可以跨工作项引用，产品身份以模型、过程 UUID 和版本为准。

## 工程自查

用 Python 3.12、Node 24 和天工 CLI 0.4.6 验证。项目和归档工具只用 Python 标准库。工作树已有运行环境时可直接执行：

```sh
make check && make test
tiangong-lca dataset process contract --json
tiangong-lca setup model-calculation --check --json
```

最后一项单独检查本机 Model 计算引擎。没有引擎时可先做调查、候选、局部核算与证据核验，标明未算的网络结果。凭据与会话文件留在工作树之外或受保护的个人配置中。

复用基线为工作台 `5f402c2` 的 22 个锁定 Skill、天工角色入口、候选核验、草稿交付、受保护引用和对应测试。会话由宿主运行。本仓增加项目目录、原生记录读取、成果存档和研究说明。旧实验的运行目录和快照不参与执行。
