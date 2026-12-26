# 原生会话验收

> 历史合成验收记录。接手本仓先通读[研究总纲与设计决策记录](methodology.md)。下方命令保留当时的单仓路径，当前运行与归档入口见[方法运行说明](../methods/README.md)。

本地合成测试取自[研究纲领第 5.1 节](research-plan.md)，新增一条 120 MWh 的支路以验证修订。全程只读写本地工程材料。没有企业实测、TIDAS 入库或足迹计算。

## 实际经过

| 步骤 | 要验证什么 | 结果 |
| --- | --- | --- |
| 主会话分别派发 A、B | 两个原生子代理独立交接，能否核验父子关系 | 两个线程归属同一主线程。A 给出 400–650，B 给出 450–550 MWh |
| t0 合并 | 能否留存当时可见的证据 | 总表 1000 只含 A、B 时，两者均在 450–550，不能确定排序 |
| t1 续做 | 给 A 原作者追加说明，保持 B 的独立资料不变 | A 原线程修订报告。扣除第三支路后 A 为 400–430，B 为 450–480 MWh，B 多 20–80 MWh |
| 独立 CLI 复算 | 各自只补入新支路，能否沿用前轮数值 | Codex CLI 和 agy 分别使用原线程继续，两个 ID 各自前后一致，结果一致 |
| 时间线摘录 | 能否从旧交付恢复原判断 | 独立只读摘录会话定位 t0、t1 和两组导出行号。主会话核实两版报告、B 文件哈希及证据变化 |

测试使用 Codex CLI 0.178.0-alpha.5、agy 1.5.30。首轮 Codex CLI 经连接重试后成功。只在 Codex 测试了原生子代理。两种 CLI 的独立续接用于工程验收，日常生产无需重复跑两套。

## 回查本机结果

这次数据保存在 Git 忽略的 `projects/native-smoke/`。其他工作树可按下一节重做。

```sh
python3 bin/project.py status native-smoke
python3 bin/trace.py verify native-smoke
python3 bin/trace.py show native-smoke t0 evaluation/lca-eval-report.md
python3 bin/trace.py show native-smoke t1 evaluation/lca-eval-report.md
python3 bin/trace.py show native-smoke digest evaluation/trajectory-digest.md
python3 bin/trace.py show native-smoke final evaluation/verdict.md
python3 bin/trace.py show native-smoke final distillation/method-candidates/shared-meter.md
python3 bin/trace.py show native-smoke final distillation/b3ae-case/shared-meter.md
```

## 重做一次

重做时请查阅现行[生产说明](../methods/README.md)和[原生会话命令](../methods/tiangong-multiproduct/.agents/skills/lca-production-release/references/trajectory.md)。用新项目代号防止覆盖。

1. 主会话准备 M1 总表 1000 MWh，仅含 A 和 B。A、B 均运行 5000 小时，停机用电为零。A 平均功率 80–130 kW，B 为 90–110 kW。三项分别保存。
2. A 作者只读 A 工况和总表。B 作者只读 B 工况。各自给出年度范围、可否排序、来源和交接。主会话合并后保存 t0。
3. 再补入 M2，说明总表还含独立支路 120 MWh。原作者用 A、B 和 M2 续做，保留 A 的两版，B 原报告不改。保存 t1 后验证两版都能读取。若使用独立 CLI，第一轮给总额和两个区间，第二轮仅说新增 120 MWh，检查 ID 和输出。
4. 请一个独立会话只按事件、报告和来源摘录事实。检查是否误把 M2 当成 t0 已知条件。不要让它读取最终评语。
