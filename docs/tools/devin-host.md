# Devin 本地会话

> [!NOTE]
> **文档状态**　按需可选 ｜ **目标读者**　主审和本机操作者 ｜ **适用范围**　已有 Devin 会话的接续 ｜ **关联入口**　[生产宿主](production-host.md)、[工作模式](../workspace/work-modes.md)

已有 Devin 会话按原宿主的 Session 入口接回，保留使用过的模型、输入、结果、写者与停止决定。工作台本机执行池按 `.control/pools.json` 配置。将 Devin 会话产生的候选交对应作者，按相同冻结、独立复核和读回要求完成交接。
