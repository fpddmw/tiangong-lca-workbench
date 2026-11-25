# `workspace/` 本机执行与归档区（全部 `.gitignore`）

除各级 `README.md` 骨架文件外，本目录下全部工作内容**禁止纳入 Git**：

- [`inbox/`](inbox/README.md)：本地需求看板镜像（`demands.json` / `feishu-board.csv`）。
- [`runs/`](runs/README.md)：当前认领并正在进行的单兵任务目录（`workspace/runs/<demand_id>/`）。
- [`sources/`](sources/README.md)：本机下载的大体积环评 PDF、论文全文、补充材料。
- [`references/`](references/README.md)：本地护栏参考包（如 EF 3.1 家族列表）与禁止入库的 ELCD/单指标仅本地对照材料。
- [`archive/`](archive/README.md)：单兵任务结单后的本机归档（分 `completed/` 与 `abandoned/` 两桶）；移入前需通过 `bin/demand.py close` 将结果或阻塞/废弃原因回写外部看板。
