# 双语 LCA 与地理术语表（Bilingual LCA & Geography Glossary）

> [!NOTE]
> **文档状态**：活跃主线（机器可读双语词典与离线门禁参考） ｜ **目标读者**：数据作者、批量本地化脚本维护者与独立审阅 Agent ｜ **适用范围**：公共领域标准 LCA / ILCD / TIDAS / ISO-3166 / ecoinvent / 电网术语对齐与 `content_hygiene.py` CLI 校验（不覆盖专项命名试行细则或单任务委派口径） ｜ **关联入口**：[数据文档目录](README.md)、[Process／Model 命名方法学本地试行](naming.md)、[科学数据规则](rules.md)、[质量守恒核对单](mass-balance-checklist.md)

本工作台将标准化的英中生命周期评价（LCA）与地理术语沉淀为机器可读词典 [`bin/dataset_checks/bilingual_glossary.json`](../../bin/dataset_checks/bilingual_glossary.json)，并提供统一加载与校验入口 [`bin/dataset_checks/bilingual_glossary.py`](../../bin/dataset_checks/bilingual_glossary.py)，供数据作者、批量本地化脚本与双语门禁 [`bin/dataset_checks/content_hygiene.py`](../../bin/dataset_checks/content_hygiene.py) 共用。

## 1. Schema 结构（`tiangong-lca-workbench.bilingual-glossary.v1`）

`bin/dataset_checks/bilingual_glossary.json` 的顶层结构如下：

| 顶层字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema` | `string` | 固定为 `"tiangong-lca-workbench.bilingual-glossary.v1"` |
| `version` | `string` | 术语表语义化版本（如 `"1.0.0"`） |
| `description` | `string` | 术语表范围说明 |
| `geographies.iso_3166` | `Record<string, string>` | 经核验的 ISO-3166 国家/地区代码到简体中文标准名映射（如 `CN -> 中国`、`DE -> 德国`、`HK -> 中国香港`） |
| `geographies.lca_regions` | `Record<string, string>` | ecoinvent / ILCD 常见区域代码映射（如 `GLO -> 全球`、`RoW`/`ROW -> 世界其他地区`、`RER -> 欧洲`、`EU-27 -> 欧盟27国`） |
| `geographies.power_grids` | `Record<string, string>` | ENTSO-E / UCTE / NERC 电网分区映射（如 `ENTSO-E`、`UCTE`、`ERCOT`、`WECC`） |
| `administrative_short_descriptions` | `Record<string, string>` | 锁定的公共 ILCD / TIDAS 管理性 `common:shortDescription` 中译（如 `ILCD format -> ILCD 格式`、`ILCD Data Network - Entry-level -> ILCD 数据网络 - 入门级`） |
| `flow_properties` | `Record<string, string>` | 标准 ILCD/LCA 流属性名称映射（如 `Mass -> 质量`、`Net calorific value -> 净热值`、`Goods transport (mass*distance) -> 货物运输（质量×距离）`） |
| `unit_groups` | `Record<string, string>` | 标准单位组名称映射（如 `Units of mass -> 质量单位`、`Units of tkm -> 吨·公里单位`） |
| `treatment_standards_routes` | `Record<string, string>` | 标准工艺路线、原料来源与混合类型短语（如 `production mix -> 生产混合`、`from virgin -> 原生料制`、`from recycled -> 再生料制`、`unspecified -> 未指定`） |
| `mix_and_location_types` | `Record<string, string>` | 标准组合与交付节点短语（如 `at plant -> 出厂`、`at regional storehouse -> 区域仓库交货`、`to consumers -> 至终端用户`） |
| `functional_unit_flow_properties` | `Record<string, string>` | 常见功能单位/计量基准限定词（如 `measured as dry mass -> 按干基质量计`） |
| `intended_applications` | `Record<string, string>` | 通用管理性应用场景短语（如 `Converted from external LCA package`） |

## 2. Python 加载与查询用法

```python
from dataset_checks.bilingual_glossary import (
    get_geography_map,
    load_bilingual_glossary,
    lookup_geography_zh,
    lookup_term_zh,
)

glossary = load_bilingual_glossary()
geo_map = get_geography_map(glossary)

assert lookup_geography_zh("CN", glossary) == "中国"
assert lookup_geography_zh("ENTSO-E", glossary) == "欧洲输电系统运营商联盟电网（ENTSO-E）"
assert lookup_term_zh("administrative_short_descriptions", "ILCD format", glossary) == "ILCD 格式"
assert lookup_term_zh("mix_and_location_types", "at regional storehouse", glossary) == "区域仓库交货"
```

`load_bilingual_glossary()` 默认开启 `validate=True`，会自动校验：
1. `schema`、`version` 与各分组非空；
2. 三个地理分组之间不存在重复代码；
3. 每条中文译文均包含简体中文汉字，且不残留任何未翻译英文 LCA 模板短语（与 `content_hygiene.UNTRANSLATED_EN_BOILERPLATE_RE` 保持一致）。

## 3. 与 `content_hygiene.py` 门禁及 CLI 联动

`bin/dataset_checks/content_hygiene.py` 已对齐 `data-console` 的英文模板词检测规则（包含 `at regional storehouse`、`from virgin`、`from recycled`、`unspecified`），并提供独立 CLI 入口，可直接对单文件或目录执行离线门禁：

```sh
# 净新建/修订模式（默认 authoring：强制 01.01.000 与非 1900 时间戳）
python3 bin/dataset_checks/content_hygiene.py \
  --input path/to/dataset_or_dir \
  --dataset-type auto \
  --mode authoring \
  --check-global-refs \
  --json

# 现网原位本地化维护模式（in_place_update：将历史遗留版本号与 1900 占位时间戳降级为 warning）
python3 bin/dataset_checks/content_hygiene.py \
  --input path/to/dataset_or_dir \
  --dataset-type auto \
  --mode in_place_update \
  --check-global-refs \
  --json
```

退出码约定：零阻断项返回 `0`，存在任何阻断项或输入异常返回 `1`。

引用缺中文描述且英文原词有唯一词表译名时，报告附 `glossary_suggestion_zh` 供人工核对。

## 4. 维护与边界原则

- 仅收录公共领域标准 LCA / ILCD / TIDAS / ISO-3166 / ecoinvent / 电网术语；**严禁**写入私有数据集正文、私有机构凭据或本机绝对路径。
- 修改 `bilingual_glossary.json` 后，须运行 `tests/test_content_hygiene.py` 验证结构完整性、唯一性与中文洁净度。
- Process / Model 四段命名方法学试行细则仍见 [`naming.md`](naming.md)；本术语表提供基础词条对齐，不覆盖具体任务委派书的专项口径。
