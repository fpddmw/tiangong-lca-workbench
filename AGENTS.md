# 仓库总约定（生产与跨 Method 实验底座）

本仓定位为**纯数据生产与 Method 承载仓**。完整结构见 [README.md](README.md)，方法分界与运行命令见 [methods/README.md](methods/README.md)。

常驻主管理 Session 的三方权责、双轨口径（Protocol-B 常态生产 / Protocol-A 跨 Method 公平主实验）、切会话 5 问核对与双出口分发见 [常驻主管理宪章](docs/production-control.md)；工具链升级与 DSH 流式留痕细则见 [GPT / DSH 协作与工具链升级记录](docs/m1-upgrade.md)。单会话也能完成生产与交付。

## 职责与红线

1. **双仓职责分离**：本仓仅负责 LCA 数据生产、工程自检、轨迹留存与本地冻结交接（`lca-handoff/1` + `lca-release/1` 与 `lca-delivery-pkg/1`）；**禁止在本仓启动或委派正式独立科学评价（Layer 2 六大评价方面 × 国际/国家标准）、LLM Judge 或 Layer 3 B³AE 基准裁决**，这些统一由外部只读评测与基准仓 `tiangong-lca-evaluation`（v7.1 / v8，已承接原归档研究仓 `tiangong-lca-research`）负责。
2. **底座与 Method 物理分离**：公共操作说明、默认信息获取工具与归档/导出底座归 `infra/`；每个生产方法完整自包含在 `methods/<id>/`（如 [methods/tiangong-multiproduct/AGENTS.md](methods/tiangong-multiproduct/AGENTS.md)）。不得把某个 Method 的领域规则写进 `infra/`，也不得把 Agent 运行中自建的脚本自动提升为公共能力。
3. **锁定与隔离边界**：禁止篡改 `skills-lock.json` 锁定的 253 个上游 Skill 内容；禁止提交 `projects/`、`workspace/`、`runs/`、`.env`、`.secrets/` 或任何 `*.local.json`；未经明确授权不执行远端平台写入、远端共享流创建、对外发布或 `git push`（本地离线工作区内按规则自建前景与补缺过程及本地候选 Flow 不受远端门禁限制）。
4. **验证纪律**：改动底座或测试后运行 `make check && make test`。
