# `workspace/archive/` 本机任务归档区

本目录遵循**双桶原则**（且除本说明文件外全部 `.gitignore`，不污染开源工作台仓库；结论摘要必须先回写外部 Demand 看板）：

- [`completed/`](completed/README.md)：已完成送审（`submitted`）或平台已发布（`published`）的任务备份，内含 `OUTCOME.json`。
- [`abandoned/`](abandoned/README.md)：因触发入库硬边界、发现方案有误或对象重复而终止的任务（`abandoned`），内含自动生成的 `WHY.md` 与 `OUTCOME.json`。
