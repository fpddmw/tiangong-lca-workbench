# 维护者（Maintainer）

维护 `bin/`、`tests/`、门禁脚本、宿主适配与文档链接健康，守住"只管红线不管日常操作"的工作台设计原则。

<a id="计划保管"></a>

## 必过本地质量门禁

```sh
make check
.venv/bin/python bin/repository.py check --workers 4
.venv/bin/python bin/check_skill_lock.py
.venv/bin/python roles/maintainer/scripts/check_links.py
.venv/bin/python bin/setup_local.py --doctor
```

- 禁止在任何跟踪文件（`bin/`、`tests/`、`roles/`、`workflows/`、`docs/`、`.control/`）写入含个人用户名的本机绝对路径或凭据字符串。
- 不直接改动 `skills-lock.json` 锁定的上游 Skill 文件；仅调整工作台自有 `workbench-*` Skills。
