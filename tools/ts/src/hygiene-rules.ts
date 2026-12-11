export const CJK_IDEOGRAPH_RE = new RegExp("[\\u3400-\\u4DBF\\u4E00-\\u9FFF\\uF900-\\uFAFF]", "");

export const CJK_FULLWIDTH_PUNCT_RE = new RegExp("[\\u3001-\\u3003\\u3008-\\u3011\\u3014-\\u3015\\uFF01-\\uFF0F\\uFF1A-\\uFF20\\uFF3B-\\uFF40\\uFF5B-\\uFF65]", "");

export const UNTRANSLATED_EN_BOILERPLATE_RE = new RegExp("\\b(?:production\\s+mix|consumption\\s+mix|at\\s+(?:the\\s+)?plant|at\\s+regional\\s+storage|to\\s+consumers?|to\\s+waste\\s+(?:incineration|treatment|landfill)|unit\\s+process,\\s*single\\s+operation|system\\s+process|market\\s+for|treatment\\s+of|source-specific\\s+production|technology\\s+mix)\\b", "i");

export const ISO_DATETIME_OFFSET_RE = new RegExp("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?(?:Z|[+-]\\d{2}:\\d{2})$", "");

export const INTERNAL_TRACKING_LEAK_RE = new RegExp("\\bDraft\\s+MINT-[A-Z0-9-]+\\b|\\bsplits\\s+parent\\s+flow\\s+[0-9a-f]{8}-[0-9a-f]{4}-|\\bunder\\s+source\\s+module\\s+\\d{2}_[A-Z]+\\b|\\b(?:WB-[A-Z]+-\\d+|MINT-[A-Z0-9-]+|MAP-\\d{3,})\\b|\\[tg_io_(?:kind|uom)_tag=|TIDAS_IMPORT_GAP_V1|tidasimport:conversionGap|^\\s*拆分依据：", "i");

export const PROCESS_PIPELINE_ARTIFACT_RE = new RegExp("\\[tg_io_(?:kind|uom)_tag=|TIDAS_IMPORT_GAP_V1|tidasimport:conversionGap|\\bNo\\s+quantitative\\s+values\\s+in\\s+(?:allowed\\s+)?primary\\s+cluster\\b|主(?:集群|簇)中无定量(?:数值|值)|\\bBalance\\s+review\\s+outcome\\s*\\(P\\d+\\):|平衡审查结果[（(]P\\d+[)）][：:]", "i");

export const FUNCTIONAL_UNIT_DUP_OF_EN_RE = new RegExp("\\bof(?:\\s+of)+\\b", "i");

export const FUNCTIONAL_UNIT_GENERIC_ZH_RE = new RegExp("^\\s*\\d+(?:\\.\\d+)?\\s*单位\\s+", "");

export const UNIT_PROCESS_EXCLUDING_DOWNSTREAM_RE = new RegExp("\\b(?:excluding|excludes|without)\\s+(?:downstream|subsequent|further)\\b|\\bup\\s+to\\s+(?:slab|billet|bloom|crude\\s+steel|hot\\s+metal|clinker)\\b|不包含(?:后续|下游)|不含(?:后续|下游)|仅(?:至|到)(?:板坯|钢坯|粗钢|熟料)", "i");

export const DOWNSTREAM_CHAIN_INCLUSION_RE = new RegExp("\\b(?:followed\\s+by|then)\\s+(?:hot\\s+rolling|cold\\s+rolling|slitting|coating|galvanizing|plating|finishing)\\b|(?:随后|再|然后).{0,12}(?:热轧|冷轧|分条|涂覆|镀锌|电镀|精整)", "i");

export const CARBON_FUEL_OR_REDUCTANT_BASENAME_RE = new RegExp("\\b(?:metallurgical\\s+coke|coke\\s+oven\\s+gas|blast\\s+furnace\\s+gas|coking\\s+coal|anthracite|bituminous\\s+coal|hard\\s+coal|steam\\s+coal|thermal\\s+coal|lignite|pulverized\\s+coal|raw\\s+coal|natural\\s+gas|liquefied\\s+natural\\s+gas|diesel(?:\\s+fuel)?|fuel\\s+oil|heavy\\s+fuel\\s+oil|light\\s+fuel\\s+oil|gasoline|petrol|kerosene|liquefied\\s+petroleum\\s+gas|lpg|coal\\s+gas|producer\\s+gas|fuel\\s+coal)\\b|冶金焦|焦炭|焦炉煤气|高炉煤气|无烟煤|烟煤|褐煤|动力煤|原煤|喷吹煤|天然气|液化天然气|柴油|燃料油|重油|汽油|煤油|液化石油气", "i");

export const NON_COMBUSTION_CARBON_EXEMPT_RE = new RegExp("\\b(?:feedstock|non[- ]combustion|carbon\\s+capture|carbon\\s+sequestration|raw\\s+material\\s+only|no\\s+direct\\s+combustion|upstream\\s+only|coking\\s+yield|carbon\\s+content\\s+retained|coal\\s+washing|coal\\s+preparation|purification|liquefaction|compression|pipeline\\s+transmission)\\b|作(?:为)?原料|非燃烧|碳捕集|碳封存|碳固定|不直接燃烧|无直接燃烧|仅作原料|不含燃烧|洗煤|选煤|净化|液化|压缩|管道输送|配气", "i");

export const CO2_OUTPUT_FLOW_RE = new RegExp("\\bcarbon\\s+dioxide\\b|\\bco2\\b|二氧化碳", "i");

export const REDUNDANT_NAME_FLOW_PROPERTIES_EN_RE = new RegExp("^(?:mass|volume|area|length|net\\s+calorific\\s+value|gross\\s+calorific\\s+value|calorific\\s+value|energy|item\\s+count|number\\s+of\\s+items?|goods\\s+transport|area[- *×·]+time|radioactivity)(?:\\s*\\([^)]+\\))?(?:\\s+basis)?(?:\\s*\\([^)]+\\))?$", "i");

export const REDUNDANT_NAME_FLOW_PROPERTIES_ZH_RE = new RegExp("^(?:质量|体积|面积|长度|净热值|低位(?:发)?热值|总热值|毛热值|高位(?:发)?热值|热值|能量|件数|物品数量|数量|货物周转量|货物运输|面积(?:乘以|[*×·-])?时间|放射性)(?:[（(][^）)]+[）)])?(?:计量)?(?:[（(][^）)]+[）)])?$", "");

export const KNOWN_ILCD_FLOW_PROPERTIES = {
  "93a60a56-a3c8-11da-a746-0800200b9a66": {
  "dimension": "mass",
  "label": "Mass",
  "unit": "kg"
},
  "93a60a56-a3c8-22da-a746-0800200c9a66": {
  "dimension": "volume",
  "label": "Volume",
  "unit": "m3"
},
  "93a60a56-a3c8-11da-a746-0800200c9a66": {
  "dimension": "net_calorific_value",
  "label": "Net calorific value",
  "unit": "MJ"
},
  "93a60a56-a3c8-14da-a746-0800200c9a66": {
  "dimension": "gross_calorific_value",
  "label": "Gross calorific value",
  "unit": "MJ"
},
  "93a60a56-a3c8-19da-a746-0800200c9a66": {
  "dimension": "area",
  "label": "Area",
  "unit": "m2"
},
  "93a60a56-a3c8-21da-a746-0800200c9a66": {
  "dimension": "area_time",
  "label": "Area * time",
  "unit": "m2*a"
},
  "01846770-4cfe-4a25-8ad9-919d8d378345": {
  "dimension": "number_of_items",
  "label": "Number of items",
  "unit": "Item(s)"
},
  "838aaa20-0117-11db-92e3-0800200c9a66": {
  "dimension": "goods_transport",
  "label": "Goods transport (mass*distance)",
  "unit": "t*km"
},
  "838aaa23-0117-11db-92e3-0800200c9a66": {
  "dimension": "length",
  "label": "Length",
  "unit": "m"
},
  "93a60a56-a3c8-17da-a746-0800200c9a66": {
  "dimension": "radioactivity",
  "label": "Radioactivity",
  "unit": "kBq"
}
};

export const FLOW_PROPERTY_EXPECTATIONS = {
  "mass": [
  "Mass",
  "kg",
  [
  "93a60a56-a3c8-11da-a746-0800200b9a66"
]
],
  "volume": [
  "Volume",
  "m3",
  [
  "93a60a56-a3c8-22da-a746-0800200c9a66"
]
],
  "net_calorific_value": [
  "Net calorific value",
  "MJ",
  [
  "93a60a56-a3c8-11da-a746-0800200c9a66"
]
],
  "gross_calorific_value": [
  "Gross calorific value",
  "MJ",
  [
  "93a60a56-a3c8-14da-a746-0800200c9a66"
]
],
  "energy_mj": [
  "Calorific value",
  "MJ",
  [
  "93a60a56-a3c8-11da-a746-0800200c9a66",
  "93a60a56-a3c8-14da-a746-0800200c9a66"
]
],
  "area": [
  "Area",
  "m2",
  [
  "93a60a56-a3c8-19da-a746-0800200c9a66"
]
],
  "area_time": [
  "Area * time",
  "m2*a",
  [
  "93a60a56-a3c8-21da-a746-0800200c9a66"
]
],
  "number_of_items": [
  "Number of items",
  "Item(s)",
  [
  "01846770-4cfe-4a25-8ad9-919d8d378345"
]
],
  "goods_transport": [
  "Goods transport (mass*distance)",
  "t*km",
  [
  "838aaa20-0117-11db-92e3-0800200c9a66"
]
],
  "length": [
  "Length",
  "m",
  [
  "838aaa23-0117-11db-92e3-0800200c9a66"
]
],
  "radioactivity": [
  "Radioactivity",
  "kBq",
  [
  "93a60a56-a3c8-17da-a746-0800200c9a66"
]
]
} as const;

export const PAREN_UNIT_RE = new RegExp("(?:\\(|（)((?:[^()（）]|\\([^()（）]*\\)|（[^()（）]*）)+)(?:\\)|）)", "");

export const NCV_HINT_RE = new RegExp("\\bnet\\s+calorific\\s+value\\b|净热值|低位(?:发)?热值", "i");

export const GCV_HINT_RE = new RegExp("\\bgross\\s+calorific\\s+value\\b|总热值|毛热值|高位(?:发)?热值", "i");

export const NON_TARGET_COMPOUND_RE = new RegExp("\\b(?:normal|standard)\\s+volume\\b|标准体积|标态体积|\\bvolume\\s*[*×·]\\s*(?:time|distance)\\b|体积\\s*(?:乘以|[*×·])\\s*(?:时间|距离)|\\bmass\\s*[*×·]\\s*time\\b|质量\\s*(?:乘以|[*×·])\\s*时间|\\bperson\\s+transport\\b|客运|人员运输", "i");

export const SHORT_DESC_DIMENSION_PATTERNS = [
  [
  "goods_transport",
  new RegExp("\\bgoods\\s+transport\\b(?:\\s*\\(\\s*mass\\s*[*×·]\\s*distance\\s*\\))?|货物(?:周转量|运输)(?:\\s*[（(]\\s*质量\\s*[*×·]\\s*距离\\s*[)）])?", "")
],
  [
  "area_time",
  new RegExp("\\barea\\s*[*×·-]\\s*time\\b|面积\\s*(?:乘以|[*×·-])?\\s*时间", "")
],
  [
  "net_calorific_value",
  new RegExp("\\bnet\\s+calorific\\s+value\\b|净热值|低位(?:发)?热值", "")
],
  [
  "gross_calorific_value",
  new RegExp("\\bgross\\s+calorific\\s+value\\b|总热值|毛热值|高位(?:发)?热值", "")
],
  [
  "radioactivity",
  new RegExp("\\bradioactivity\\b|放射性", "")
],
  [
  "number_of_items",
  new RegExp("\\bnumber\\s+of\\s+items?\\b|\\bitem\\s+count\\b|物品数量|件数", "")
],
  [
  "length",
  new RegExp("\\blength\\b|长度", "")
],
  [
  "volume",
  new RegExp("\\bvolume\\b|体积", "")
],
  [
  "area",
  new RegExp("\\barea\\b|面积", "")
],
  [
  "mass",
  new RegExp("\\bmass\\b|质量", "")
]
] as const;

export const BASIS_DIMENSION_PATTERNS = [
  [
  "goods_transport",
  new RegExp("\\bgoods\\s+transport\\s+basis\\b|货物(?:周转量|运输)计量", "")
],
  [
  "area_time",
  new RegExp("\\barea[- *×·]+time\\s+basis\\b|面积(?:乘以|[*×·])?时间计量", "")
],
  [
  "net_calorific_value",
  new RegExp("\\bnet\\s+calorific\\s+value\\s+basis\\b|(?:净热值|低位(?:发)?热值)计量", "")
],
  [
  "gross_calorific_value",
  new RegExp("\\bgross\\s+calorific\\s+value\\s+basis\\b|(?:总热值|毛热值|高位(?:发)?热值)计量", "")
],
  [
  "radioactivity",
  new RegExp("\\bradioactivity\\s+basis\\b|放射性计量", "")
],
  [
  "number_of_items",
  new RegExp("\\b(?:number\\s+of\\s+items?|item\\s+count)\\s+basis\\b|(?:物品数量|件数|数量)计量", "")
],
  [
  "length",
  new RegExp("\\blength\\s+basis\\b|长度计量", "")
],
  [
  "volume",
  new RegExp("\\bvolume\\s+basis\\b|体积计量", "")
],
  [
  "area",
  new RegExp("\\barea\\s+basis\\b|面积计量", "")
],
  [
  "mass",
  new RegExp("\\bmass\\s+basis\\b|质量计量", "")
],
  [
  "energy_mj",
  new RegExp("\\b(?:calorific\\s+value|energy)\\s+basis\\b|(?:热值|能量)计量", "")
]
] as const;

export const UNIT_TOKEN_TO_DIMENSION = {
  "t*km": "goods_transport",
  "t·km": "goods_transport",
  "t×km": "goods_transport",
  "m2*a": "area_time",
  "m²*a": "area_time",
  "m2·a": "area_time",
  "m²·a": "area_time",
  "m2×a": "area_time",
  "m²×a": "area_time",
  "m3": "volume",
  "m³": "volume",
  "m2": "area",
  "m²": "area",
  "m": "length",
  "kg": "mass",
  "mj": "energy_mj",
  "item(s)": "number_of_items",
  "items": "number_of_items",
  "item": "number_of_items",
  "pcs": "number_of_items",
  "kbq": "radioactivity",
  "bq": "radioactivity"
};

export const STANDALONE_SEGMENT_TO_DIMENSION = {
  "length": "length",
  "长度": "length",
  "mass": "mass",
  "质量": "mass",
  "volume": "volume",
  "体积": "volume",
  "area": "area",
  "面积": "area",
  "area * time": "area_time",
  "area*time": "area_time",
  "area-time": "area_time",
  "面积乘以时间": "area_time",
  "面积时间": "area_time",
  "net calorific value": "net_calorific_value",
  "净热值": "net_calorific_value",
  "低位热值": "net_calorific_value",
  "低位发热量": "net_calorific_value",
  "gross calorific value": "gross_calorific_value",
  "总热值": "gross_calorific_value",
  "毛热值": "gross_calorific_value",
  "高位热值": "gross_calorific_value",
  "高位发热量": "gross_calorific_value",
  "number of items": "number_of_items",
  "物品数量": "number_of_items",
  "件数": "number_of_items",
  "goods transport": "goods_transport",
  "goods transport (mass*distance)": "goods_transport",
  "货物运输": "goods_transport",
  "货物运输（质量×距离）": "goods_transport",
  "货物运输(质量×距离)": "goods_transport",
  "货物周转量": "goods_transport",
  "radioactivity": "radioactivity",
  "放射性": "radioactivity"
};

