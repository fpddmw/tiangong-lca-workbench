# 原生审核与只读意见读取

本页供[轮询维护者](../../roles/platform-feedback.md)与任务主审参考官方 TianGong CLI 的只读审核与预检命令；实际正式提交与返修决策沿[送审入口](../dataset-review/送审准备与实际送审.md)由有权操作者执行。

## 只读审核与预检命令

```sh
# 1. 只读预检正式送审范围（不触发写入）
.venv/bin/python bin/launch.py --role editor cli review submit --input /ABS/REQUEST.json --dry-run --json

# 2. 按本人账号或审核号读取平台状态与意见
.venv/bin/python bin/launch.py --role editor cli review list --role submitter --json
.venv/bin/python bin/launch.py --role editor cli review get --id <REVIEW_ID> --json
```

- 离线独立科学审查由 `bin/review_service.py` / `bin/worker.py review` 承担，并把结果与 `candidate_sha256` 写入 `.control/workbench.sqlite`。
- 禁止未持人工授权调用非 `--dry-run` 的 `review submit` / `review resubmit` 或 `dataset publish` / `delete`。
