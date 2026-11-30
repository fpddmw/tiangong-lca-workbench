# `workspace/references/` 本地护栏与禁入对照材料区

此处存放 `.gitignore` 忽略的本地参考资料：

- `ef31-protection/`：仅用于按需放置本地完整 EF 3.1 源数据包副本（只读参考，禁止通过常规工作流修改）；日常门禁与红线校验所用的 EF 3.1 保护 UUID 索引已随仓托管于 [`.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz`](../../.control/reference-indexes/ef31-effective-protected-uuid-families.csv.gz)，合同规则见 [../../docs/data/reference-packages.md](../../docs/data/reference-packages.md)。
- `local-only/`：命中 `docs/data/rules.md` 入库硬边界的仅本地对照材料（单指标 GHG 汇总结果、欧洲/ELCD 受限聚合背景、收费/版权受限来源），**严禁写入天工数据库或提交到本 Git 仓库**。
- `local-pitfalls.md`（按需，`.gitignore`）：仅记录本机环境或特定宿主避坑备忘（严禁写入凭据或提交开源仓）；开源共性坑统一归档至 [../../docs/workspace/pitfalls.md](../../docs/workspace/pitfalls.md)（见 [摩擦记录与防重踩规则](../../docs/workspace/knowledge.md#friction-pitfalls)）。
