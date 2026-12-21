# 企业多产品 LCA 生产与跨 Method 实验仓库

本仓为**纯数据生产与方法承载仓**，物理拆分为**公共底座（`infra/`）**与**独立方法（`methods/`）**两层。正式独立科学评价（六大评价方面 × 国际/国家标准）统一交由外部评价仓 `tiangong-lca-evaluation` 只读接收本仓导出的 `lca-delivery-pkg/1` 开展，跨轮研究与基准沉淀归独立研究仓。

## 目录结构

```text
├── infra/                          公共技术设施、默认信息获取前景与操作者出口（所有 Method 共享）
│   ├── common-capabilities.md      公共只读 CLI、本地求解三步、中性交付约定
│   ├── acquisition-skills/         5 个纯操作信息获取工具（Method 未自带时默认配给）
│   └── bin/                        prepare_run.py / env_run.py / project.py / trace.py / lca-check / lca-release / check_skill_lock.py
├── methods/                        一等自包含 Method 目录（互不混杂）
│   ├── README.md                   能力分界、25 Skill 清单、原生启动/续做/交付命令与 Biao 边界
│   ├── generic-native/             M0：原生基线（无领域 Skill、无 M1 模板）
│   └── tiangong-multiproduct/      M1：现有天工企业多产品生产方法本体（AGENTS.md / docs / skills / .agents / .control / bin）
├── docs/                           仓级历史归档备忘（不进入实验工作区）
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

- **日常 M1 生产**：进入 [methods/tiangong-multiproduct/](methods/tiangong-multiproduct/README.md)，操作者归档与冻结使用 `infra/bin/{project.py,trace.py,lca-release,lca-check}`。详见 [methods/README.md](methods/README.md)。
