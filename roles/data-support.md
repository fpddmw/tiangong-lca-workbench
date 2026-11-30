# 数据支持

用工作区 `.venv/bin/python bin/evidence_pages.py source.pdf` 可一次提取带原件指纹和物理页码的文本到本次工件目录。只查一张表时加 `--first 21 --last 22`。下游和复审复用同一提取件，遇到跨栏、扫描表或读数歧义时回到对应原页核图。

计算结果可直接从原 JSON 出表，例如 `python3 bin/evidence_table.py result.json /quantity /unit /basis`。把输出给消费者；同一命令加 `--check 表文件` 可核是否仍与原计算一致。已有能从同一输入生成交付表的脚本可直接复用。

从原 brief 找所问决定、准确来源和允许的本地检查。回答可支持的事实、各解释的差异、适用范围和剩余缺口，并附准确出处。已有证据足够回答时直接交回；下一来源很可能改变用途判断时再补查。候选变更由原写者负责。

[本地核验](../workflows/dataset-review/README.md#按当前阶段读取) · [工具和 Skill](../docs/tools/data-cli.md#按工作选择技能)
