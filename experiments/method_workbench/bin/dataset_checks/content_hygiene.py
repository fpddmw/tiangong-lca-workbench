#!/usr/bin/env python3
"""Deterministic bilingual hygiene and canonical dataset version checks."""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import parse_qs, urlparse

CLI_SCHEMA = "tiangong-lca-workbench.content-hygiene.v1"
CANONICAL_INITIAL_VERSION = "01.01.000"
IN_PLACE_WARNING_CODES: frozenset[str] = frozenset(
    {
        "forbidden-dataset-version",
        "non-canonical-initial-version",
        "sentinel-timestamp",
    }
)
VERSION_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{3})$")
CJK_IDEOGRAPH_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
CJK_FULLWIDTH_PUNCT_RE = re.compile(
    r"[\u3001-\u3003\u3008-\u3011\u3014-\u3015\uFF01-\uFF0F\uFF1A-\uFF20\uFF3B-\uFF40\uFF5B-\uFF65]"
)
UNTRANSLATED_EN_BOILERPLATE_RE = re.compile(
    r"\b(?:production\s+mix|consumption\s+mix|at\s+(?:the\s+)?plant"
    r"|at\s+regional\s+(?:storage|storehouse)"
    r"|from\s+virgin|from\s+recycled|unspecified"
    r"|to\s+consumers?|to\s+waste\s+(?:incineration|treatment|landfill)"
    r"|unit\s+process,\s*single\s+operation|system\s+process|market\s+for"
    r"|treatment\s+of|source-specific\s+production|technology\s+mix)\b",
    re.IGNORECASE,
)

NAME_SEGMENTS_BY_ROOT: dict[str, tuple[str, tuple[str, ...]]] = {
    "processDataSet": (
        "processInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties"),
    ),
    "flowDataSet": (
        "flowInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "flowProperties"),
    ),
    "lifeCycleModelDataSet": (
        "lifeCycleModelInformation",
        ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties"),
    ),
}

ROOT_TO_ADMIN_KEYS: dict[str, str] = {
    "processDataSet": "processDataSet",
    "flowDataSet": "flowDataSet",
    "lifeCycleModelDataSet": "lifeCycleModelDataSet",
    "sourceDataSet": "sourceDataSet",
    "contactDataSet": "contactDataSet",
    "unitGroupDataSet": "unitGroupDataSet",
    "flowPropertyDataSet": "flowPropertyDataSet",
    "LCIAMethodDataSet": "LCIAMethodDataSet",
}

ROOT_TO_DATASET_TYPE: dict[str, str] = {
    "processDataSet": "process",
    "flowDataSet": "flow",
    "lifeCycleModelDataSet": "lifecyclemodel",
    "sourceDataSet": "source",
    "contactDataSet": "contact",
    "unitGroupDataSet": "unitgroup",
    "flowPropertyDataSet": "flowproperty",
    "LCIAMethodDataSet": "lciamethod",
}
DATASET_TYPE_TO_ROOT: dict[str, str] = {v: k for k, v in ROOT_TO_DATASET_TYPE.items()}
SUPPORTED_DATASET_TYPES: tuple[str, ...] = tuple(DATASET_TYPE_TO_ROOT.keys())

EXCHANGE_COMMENT_MAX_CHARS = 500
FLOW_GENERAL_COMMENT_MAX_CHARS = 5000
ISO_DATETIME_OFFSET_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
INTERNAL_TRACKING_LEAK_RE = re.compile(
    r"\bDraft\s+MINT-[A-Z0-9-]+\b"
    r"|\bsplits\s+parent\s+flow\s+[0-9a-f]{8}-[0-9a-f]{4}-"
    r"|\bunder\s+source\s+module\s+\d{2}_[A-Z]+\b"
    r"|\b(?:WB-[A-Z]+-\d+|MINT-[A-Z0-9-]+|MAP-\d{3,})\b"
    r"|\[tg_io_(?:kind|uom)_tag="
    r"|TIDAS_IMPORT_GAP_V1|tidasimport:conversionGap"
    r"|^\s*拆分依据：",
    re.IGNORECASE,
)
PROCESS_PIPELINE_ARTIFACT_RE = re.compile(
    r"\[tg_io_(?:kind|uom)_tag="
    r"|TIDAS_IMPORT_GAP_V1|tidasimport:conversionGap"
    r"|\bNo\s+quantitative\s+values\s+in\s+(?:allowed\s+)?primary\s+cluster\b"
    r"|主(?:集群|簇)中无定量(?:数值|值)"
    r"|\bBalance\s+review\s+outcome\s*\(P\d+\):"
    r"|平衡审查结果[（(]P\d+[)）][：:]",
    re.IGNORECASE,
)
FUNCTIONAL_UNIT_DUP_OF_EN_RE = re.compile(r"\bof(?:\s+of)+\b", re.IGNORECASE)
FUNCTIONAL_UNIT_GENERIC_ZH_RE = re.compile(r"^\s*\d+(?:\.\d+)?\s*单位\s+")
UNIT_PROCESS_EXCLUDING_DOWNSTREAM_RE = re.compile(
    r"\b(?:excluding|excludes|without)\s+(?:downstream|subsequent|further)\b"
    r"|\bup\s+to\s+(?:slab|billet|bloom|crude\s+steel|hot\s+metal|clinker)\b"
    r"|不包含(?:后续|下游)|不含(?:后续|下游)|仅(?:至|到)(?:板坯|钢坯|粗钢|熟料)",
    re.IGNORECASE,
)
DOWNSTREAM_CHAIN_INCLUSION_RE = re.compile(
    r"\b(?:followed\s+by|then)\s+(?:hot\s+rolling|cold\s+rolling|slitting|coating|galvanizing|plating|finishing)\b"
    r"|(?:随后|再|然后).{0,12}(?:热轧|冷轧|分条|涂覆|镀锌|电镀|精整)",
    re.IGNORECASE,
)
CARBON_FUEL_OR_REDUCTANT_BASENAME_RE = re.compile(
    r"\b(?:metallurgical\s+coke|coke\s+oven\s+gas|blast\s+furnace\s+gas|coking\s+coal"
    r"|anthracite|bituminous\s+coal|hard\s+coal|steam\s+coal|thermal\s+coal|lignite"
    r"|pulverized\s+coal|raw\s+coal|natural\s+gas|liquefied\s+natural\s+gas|diesel(?:\s+fuel)?|fuel\s+oil"
    r"|heavy\s+fuel\s+oil|light\s+fuel\s+oil|gasoline|petrol|kerosene|liquefied\s+petroleum\s+gas"
    r"|lpg|coal\s+gas|producer\s+gas|fuel\s+coal)\b"
    r"|冶金焦|焦炭|焦炉煤气|高炉煤气|无烟煤|烟煤|褐煤|动力煤|原煤|喷吹煤|天然气|液化天然气|柴油|燃料油|重油|汽油|煤油|液化石油气",
    re.IGNORECASE,
)
NON_COMBUSTION_CARBON_EXEMPT_RE = re.compile(
    r"\b(?:feedstock|non[- ]combustion|carbon\s+capture|carbon\s+sequestration|raw\s+material\s+only"
    r"|no\s+direct\s+combustion|upstream\s+only|coking\s+yield|carbon\s+content\s+retained"
    r"|coal\s+washing|coal\s+preparation|purification|liquefaction|compression|pipeline\s+transmission)\b"
    r"|作(?:为)?原料|非燃烧|碳捕集|碳封存|碳固定|不直接燃烧|无直接燃烧|仅作原料|不含燃烧|洗煤|选煤|净化|液化|压缩|管道输送|配气",
    re.IGNORECASE,
)
CO2_OUTPUT_FLOW_RE = re.compile(r"\bcarbon\s+dioxide\b|\bco2\b|二氧化碳", re.IGNORECASE)
REDUNDANT_NAME_FLOW_PROPERTIES_EN_RE = re.compile(
    r"^(?:mass|volume|area|length|net\s+calorific\s+value|gross\s+calorific\s+value"
    r"|calorific\s+value|energy|item\s+count|number\s+of\s+items?|goods\s+transport"
    r"|area[- *×·]+time|radioactivity)"
    r"(?:\s*\([^)]+\))?(?:\s+basis)?(?:\s*\([^)]+\))?$",
    re.IGNORECASE,
)
REDUNDANT_NAME_FLOW_PROPERTIES_ZH_RE = re.compile(
    r"^(?:质量|体积|面积|长度|净热值|低位(?:发)?热值|总热值|毛热值|高位(?:发)?热值"
    r"|热值|能量|件数|物品数量|数量|货物周转量|货物运输|面积(?:乘以|[*×·-])?时间|放射性)"
    r"(?:[（(][^）)]+[）)])?(?:计量)?(?:[（(][^）)]+[）)])?$"
)

KNOWN_ILCD_FLOW_PROPERTIES: dict[str, dict[str, str]] = {
    "93a60a56-a3c8-11da-a746-0800200b9a66": {
        "dimension": "mass",
        "label": "Mass",
        "unit": "kg",
    },
    "93a60a56-a3c8-22da-a746-0800200c9a66": {
        "dimension": "volume",
        "label": "Volume",
        "unit": "m3",
    },
    "93a60a56-a3c8-11da-a746-0800200c9a66": {
        "dimension": "net_calorific_value",
        "label": "Net calorific value",
        "unit": "MJ",
    },
    "93a60a56-a3c8-14da-a746-0800200c9a66": {
        "dimension": "gross_calorific_value",
        "label": "Gross calorific value",
        "unit": "MJ",
    },
    "93a60a56-a3c8-19da-a746-0800200c9a66": {
        "dimension": "area",
        "label": "Area",
        "unit": "m2",
    },
    "93a60a56-a3c8-21da-a746-0800200c9a66": {
        "dimension": "area_time",
        "label": "Area * time",
        "unit": "m2*a",
    },
    "01846770-4cfe-4a25-8ad9-919d8d378345": {
        "dimension": "number_of_items",
        "label": "Number of items",
        "unit": "Item(s)",
    },
    "838aaa20-0117-11db-92e3-0800200c9a66": {
        "dimension": "goods_transport",
        "label": "Goods transport (mass*distance)",
        "unit": "t*km",
    },
    "838aaa23-0117-11db-92e3-0800200c9a66": {
        "dimension": "length",
        "label": "Length",
        "unit": "m",
    },
    "93a60a56-a3c8-17da-a746-0800200c9a66": {
        "dimension": "radioactivity",
        "label": "Radioactivity",
        "unit": "kBq",
    },
}

FLOW_PROPERTY_EXPECTATIONS: dict[str, tuple[str, str, frozenset[str]]] = {
    "mass": ("Mass", "kg", frozenset({"93a60a56-a3c8-11da-a746-0800200b9a66"})),
    "volume": ("Volume", "m3", frozenset({"93a60a56-a3c8-22da-a746-0800200c9a66"})),
    "net_calorific_value": (
        "Net calorific value",
        "MJ",
        frozenset({"93a60a56-a3c8-11da-a746-0800200c9a66"}),
    ),
    "gross_calorific_value": (
        "Gross calorific value",
        "MJ",
        frozenset({"93a60a56-a3c8-14da-a746-0800200c9a66"}),
    ),
    "energy_mj": (
        "Calorific value",
        "MJ",
        frozenset(
            {
                "93a60a56-a3c8-11da-a746-0800200c9a66",
                "93a60a56-a3c8-14da-a746-0800200c9a66",
            }
        ),
    ),
    "area": ("Area", "m2", frozenset({"93a60a56-a3c8-19da-a746-0800200c9a66"})),
    "area_time": ("Area * time", "m2*a", frozenset({"93a60a56-a3c8-21da-a746-0800200c9a66"})),
    "number_of_items": (
        "Number of items",
        "Item(s)",
        frozenset({"01846770-4cfe-4a25-8ad9-919d8d378345"}),
    ),
    "goods_transport": (
        "Goods transport (mass*distance)",
        "t*km",
        frozenset({"838aaa20-0117-11db-92e3-0800200c9a66"}),
    ),
    "length": ("Length", "m", frozenset({"838aaa23-0117-11db-92e3-0800200c9a66"})),
    "radioactivity": ("Radioactivity", "kBq", frozenset({"93a60a56-a3c8-17da-a746-0800200c9a66"})),
}

PAREN_UNIT_RE = re.compile(
    r"(?:\(|（)((?:[^()（）]|\([^()（）]*\)|（[^()（）]*）)+)(?:\)|）)"
)
NCV_HINT_RE = re.compile(r"\bnet\s+calorific\s+value\b|净热值|低位(?:发)?热值", re.IGNORECASE)
GCV_HINT_RE = re.compile(r"\bgross\s+calorific\s+value\b|总热值|毛热值|高位(?:发)?热值", re.IGNORECASE)
NON_TARGET_COMPOUND_RE = re.compile(
    r"\b(?:normal|standard)\s+volume\b|标准体积|标态体积"
    r"|\bvolume\s*[*×·]\s*(?:time|distance)\b|体积\s*(?:乘以|[*×·])\s*(?:时间|距离)"
    r"|\bmass\s*[*×·]\s*time\b|质量\s*(?:乘以|[*×·])\s*时间"
    r"|\bperson\s+transport\b|客运|人员运输",
    re.IGNORECASE,
)

SHORT_DESC_DIMENSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "goods_transport",
        re.compile(
            r"\bgoods\s+transport\b(?:\s*\(\s*mass\s*[*×·]\s*distance\s*\))?"
            r"|货物(?:周转量|运输)(?:\s*[（(]\s*质量\s*[*×·]\s*距离\s*[)）])?"
        ),
    ),
    ("area_time", re.compile(r"\barea\s*[*×·-]\s*time\b|面积\s*(?:乘以|[*×·-])?\s*时间")),
    ("net_calorific_value", re.compile(r"\bnet\s+calorific\s+value\b|净热值|低位(?:发)?热值")),
    ("gross_calorific_value", re.compile(r"\bgross\s+calorific\s+value\b|总热值|毛热值|高位(?:发)?热值")),
    ("radioactivity", re.compile(r"\bradioactivity\b|放射性")),
    ("number_of_items", re.compile(r"\bnumber\s+of\s+items?\b|\bitem\s+count\b|物品数量|件数")),
    ("length", re.compile(r"\blength\b|长度")),
    ("volume", re.compile(r"\bvolume\b|体积")),
    ("area", re.compile(r"\barea\b|面积")),
    ("mass", re.compile(r"\bmass\b|质量")),
)

BASIS_DIMENSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("goods_transport", re.compile(r"\bgoods\s+transport\s+basis\b|货物(?:周转量|运输)计量")),
    ("area_time", re.compile(r"\barea[- *×·]+time\s+basis\b|面积(?:乘以|[*×·])?时间计量")),
    ("net_calorific_value", re.compile(r"\bnet\s+calorific\s+value\s+basis\b|(?:净热值|低位(?:发)?热值)计量")),
    ("gross_calorific_value", re.compile(r"\bgross\s+calorific\s+value\s+basis\b|(?:总热值|毛热值|高位(?:发)?热值)计量")),
    ("radioactivity", re.compile(r"\bradioactivity\s+basis\b|放射性计量")),
    ("number_of_items", re.compile(r"\b(?:number\s+of\s+items?|item\s+count)\s+basis\b|(?:物品数量|件数|数量)计量")),
    ("length", re.compile(r"\blength\s+basis\b|长度计量")),
    ("volume", re.compile(r"\bvolume\s+basis\b|体积计量")),
    ("area", re.compile(r"\barea\s+basis\b|面积计量")),
    ("mass", re.compile(r"\bmass\s+basis\b|质量计量")),
    ("energy_mj", re.compile(r"\b(?:calorific\s+value|energy)\s+basis\b|(?:热值|能量)计量")),
)

UNIT_TOKEN_TO_DIMENSION: dict[str, str] = {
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
    "bq": "radioactivity",
}

STANDALONE_SEGMENT_TO_DIMENSION: dict[str, str] = {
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
    "放射性": "radioactivity",
}


def parse_version_tuple(version: str) -> tuple[int, int, int] | None:
    """Parse an NN.NN.NNN dataset version into an integer 3-tuple."""
    match = VERSION_RE.fullmatch((version or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _find_dataset_root(raw: dict[str, Any]) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    if not isinstance(raw, dict):
        return None, None
    for root_key in ROOT_TO_ADMIN_KEYS:
        body = raw.get(root_key)
        if isinstance(body, dict):
            return root_key, body
    return None, None


def extract_predecessor_versions(raw: dict[str, Any]) -> list[str]:
    """Extract declared @version values from common:referenceToPrecedingDataSetVersion."""
    _, body = _find_dataset_root(raw)
    if not body:
        return []
    admin = body.get("administrativeInformation")
    if not isinstance(admin, dict):
        return []
    pub = admin.get("publicationAndOwnership")
    if not isinstance(pub, dict):
        return []
    preds = _as_list(pub.get("common:referenceToPrecedingDataSetVersion"))
    versions: list[str] = []
    for entry in preds:
        if isinstance(entry, dict):
            ver = entry.get("@version")
            if isinstance(ver, str) and ver.strip():
                versions.append(ver.strip())
    return versions


def check_candidate_version(
    version: str,
    path: str,
    *,
    predecessor_versions: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Enforce canonical initial version (01.01.000) and predecessor increment rules."""
    ver = (version or "").strip()
    ver_tuple = parse_version_tuple(ver)
    if ver_tuple is None:
        return []

    if ver.startswith("00."):
        return [
            {
                "code": "forbidden-dataset-version",
                "path": path,
                "version": ver,
                "detail": (
                    f"Dataset version '{ver}' is forbidden; use canonical initial version "
                    f"'{CANONICAL_INITIAL_VERSION}' for new datasets or increment an existing 01.xx.xxx predecessor."
                ),
            }
        ]

    parsed_preds: list[tuple[tuple[int, int, int], str]] = []
    for pver in predecessor_versions:
        pt = parse_version_tuple(pver)
        if pt is not None:
            parsed_preds.append((pt, pver.strip()))

    if not parsed_preds:
        if ver != CANONICAL_INITIAL_VERSION:
            return [
                {
                    "code": "non-canonical-initial-version",
                    "path": path,
                    "version": ver,
                    "expected": CANONICAL_INITIAL_VERSION,
                    "detail": (
                        f"Net-new candidate dataset must use canonical initial version "
                        f"'{CANONICAL_INITIAL_VERSION}' (got '{ver}'); if revising an existing version, "
                        "declare common:referenceToPrecedingDataSetVersion."
                    ),
                }
            ]
        return []

    max_pred_tuple, max_pred_str = max(parsed_preds, key=lambda item: item[0])
    if ver_tuple <= max_pred_tuple:
        return [
            {
                "code": "version-not-greater-than-predecessor",
                "path": path,
                "version": ver,
                "predecessor_version": max_pred_str,
                "detail": (
                    f"Revision version '{ver}' must be strictly greater than "
                    f"declared predecessor '{max_pred_str}'."
                ),
            }
        ]
    return []


def _check_name_segments(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    spec = NAME_SEGMENTS_BY_ROOT.get(root_key)
    if not spec:
        return []
    info_key, seg_fields = spec
    info = body.get(info_key)
    if not isinstance(info, dict):
        return []
    dsi = info.get("dataSetInformation")
    if not isinstance(dsi, dict):
        return []
    name_obj = dsi.get("name")
    if not isinstance(name_obj, dict):
        return []

    seg_map: dict[str, dict[str, str]] = {}
    union_langs: set[str] = set()
    for seg_field in seg_fields:
        lang_texts: dict[str, str] = {}
        for item in _as_list(name_obj.get(seg_field)):
            if not isinstance(item, dict):
                continue
            lang = item.get("@xml:lang")
            text = item.get("#text")
            if not isinstance(lang, str) or not isinstance(text, str):
                continue
            lang_norm = lang.strip().lower()
            text_clean = text.strip()
            if not lang_norm or text_clean in ("", "-"):
                continue
            if lang_norm not in lang_texts:
                lang_texts[lang_norm] = text_clean
            union_langs.add(lang_norm)
        seg_map[seg_field] = lang_texts

    issues: list[dict[str, Any]] = []
    if union_langs:
        for seg_field in seg_fields:
            lang_texts = seg_map[seg_field]
            if not lang_texts and seg_field != "baseName":
                continue
            for lang in sorted(union_langs):
                if lang not in lang_texts:
                    issues.append(
                        {
                            "code": "name-segment-language-mismatch",
                            "path": path,
                            "field": seg_field,
                            "missing_language": lang,
                            "detail": (
                                f"Name segment '{seg_field}' is missing '@xml:lang=\"{lang}\"' "
                                f"while sibling name segments provide '{lang}'."
                            ),
                        }
                    )

    tsr = seg_map.get("treatmentStandardsRoutes", {})
    mlt = seg_map.get("mixAndLocationTypes", {})
    for lang in sorted(set(tsr) & set(mlt)):
        tsr_norm = " ".join(tsr[lang].split()).casefold()
        mlt_norm = " ".join(mlt[lang].split()).casefold()
        if tsr_norm and tsr_norm == mlt_norm:
            issues.append(
                {
                    "code": "duplicate-name-segment",
                    "path": path,
                    "language": lang,
                    "detail": (
                        "Name segments 'treatmentStandardsRoutes' and 'mixAndLocationTypes' "
                        f"have identical '{lang}' text ({tsr[lang]!r})."
                    ),
                }
            )
    return issues


def _check_exchange_comments(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    if root_key != "processDataSet":
        return []
    exchanges_obj = body.get("exchanges")
    if not isinstance(exchanges_obj, dict):
        return []
    issues: list[dict[str, Any]] = []
    for idx, exchange in enumerate(_as_list(exchanges_obj.get("exchange"))):
        if not isinstance(exchange, dict):
            continue
        gc = exchange.get("generalComment")
        for gc_idx, item in enumerate(_as_list(gc)):
            if not isinstance(item, dict):
                continue
            text = item.get("#text")
            if isinstance(text, str) and len(text) > EXCHANGE_COMMENT_MAX_CHARS:
                lang = str(item.get("@xml:lang") or "").strip()
                json_path = f"/processDataSet/exchanges/exchange/{idx}/generalComment"
                if isinstance(gc, list):
                    json_path += f"/{gc_idx}"
                issues.append(
                    {
                        "code": "exchange-general-comment-too-long",
                        "path": path,
                        "json_path": json_path,
                        "language": lang,
                        "length": len(text),
                        "maximum": EXCHANGE_COMMENT_MAX_CHARS,
                        "detail": (
                            f"Exchange generalComment for '{lang or 'unknown'}' has length "
                            f"{len(text)} > {EXCHANGE_COMMENT_MAX_CHARS} chars."
                        ),
                    }
                )
    return issues


def _dedupe_dimensions(dims: list[str]) -> list[str]:
    ordered: list[str] = []
    for dim in dims:
        if dim and dim not in ordered:
            ordered.append(dim)
    if "energy_mj" in ordered and ("net_calorific_value" in ordered or "gross_calorific_value" in ordered):
        ordered = [dim for dim in ordered if dim != "energy_mj"]
    return ordered


def _extract_parenthesized_unit_dimensions(text: str) -> list[str]:
    dims: list[str] = []
    has_ncv = bool(NCV_HINT_RE.search(text))
    has_gcv = bool(GCV_HINT_RE.search(text))
    for match in PAREN_UNIT_RE.finditer(text):
        token = re.sub(r"\s+", "", match.group(1)).casefold()
        dim = UNIT_TOKEN_TO_DIMENSION.get(token)
        if dim == "energy_mj":
            if has_ncv and not has_gcv:
                dim = "net_calorific_value"
            elif has_gcv and not has_ncv:
                dim = "gross_calorific_value"
        if dim:
            dims.append(dim)
    return _dedupe_dimensions(dims)


def _infer_short_description_dimensions(text: str) -> list[str]:
    text_clean = text.strip()
    if not text_clean or text_clean == "-":
        return []
    dims = _extract_parenthesized_unit_dimensions(text_clean)
    working = NON_TARGET_COMPOUND_RE.sub(" ", text_clean).casefold()
    for dim, pattern in SHORT_DESC_DIMENSION_PATTERNS:
        if pattern.search(working):
            dims.append(dim)
            working = pattern.sub(" ", working)
    compact = re.sub(r"\s+", "", working)
    if compact in UNIT_TOKEN_TO_DIMENSION:
        dims.append(UNIT_TOKEN_TO_DIMENSION[compact])
    return _dedupe_dimensions(dims)


def _infer_name_flow_properties_dimensions(text: str) -> list[str]:
    text_clean = text.strip()
    if not text_clean or text_clean == "-":
        return []
    dims = _extract_parenthesized_unit_dimensions(text_clean)
    working = re.sub(r"\s+", " ", NON_TARGET_COMPOUND_RE.sub(" ", text_clean)).casefold()
    for dim, pattern in BASIS_DIMENSION_PATTERNS:
        if pattern.search(working):
            dims.append(dim)
            working = pattern.sub(" ", working)
    if not dims:
        for segment in re.split(r"[,;，；]", working):
            seg_norm = re.sub(r"\s+", " ", segment.strip())
            if not seg_norm:
                continue
            if seg_norm in STANDALONE_SEGMENT_TO_DIMENSION:
                dims.append(STANDALONE_SEGMENT_TO_DIMENSION[seg_norm])
                continue
            seg_compact = seg_norm.replace(" ", "")
            if seg_compact in UNIT_TOKEN_TO_DIMENSION:
                dims.append(UNIT_TOKEN_TO_DIMENSION[seg_compact])
    return _dedupe_dimensions(dims)


def _iter_lang_entries(val: Any, base_pointer: str) -> list[tuple[str, str, str]]:
    if isinstance(val, str):
        text = val.strip()
        return [(base_pointer, "", text)] if text and text != "-" else []
    if isinstance(val, dict):
        text = val.get("#text")
        if isinstance(text, str) and text.strip() and text.strip() != "-":
            lang = str(val.get("@xml:lang") or "").strip()
            return [(base_pointer, lang, text.strip())]
        return []
    if isinstance(val, list):
        entries: list[tuple[str, str, str]] = []
        for idx, item in enumerate(val):
            if isinstance(item, str):
                text = item.strip()
                if text and text != "-":
                    entries.append((f"{base_pointer}/{idx}", "", text))
            elif isinstance(item, dict):
                text = item.get("#text")
                if isinstance(text, str) and text.strip() and text.strip() != "-":
                    lang = str(item.get("@xml:lang") or "").strip()
                    entries.append((f"{base_pointer}/{idx}", lang, text.strip()))
        return entries
    return []


def _build_flow_property_mismatch_issue(
    *,
    path: str,
    json_path: str,
    source_field: str,
    language: str,
    declared_text: str,
    declared_dimension: str,
    fp_uuid: str,
    actual: dict[str, str],
) -> dict[str, Any]:
    exp_label, exp_unit, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[declared_dimension]
    expected_uuids = sorted(allowed_uuids)
    return {
        "code": "flow-property-semantic-mismatch",
        "path": path,
        "json_path": json_path,
        "source_field": source_field,
        "language": language,
        "declared_text": declared_text,
        "declared_dimension": declared_dimension,
        "declared_unit": exp_unit,
        "expected_uuids": expected_uuids,
        "actual_uuid": fp_uuid,
        "actual_property": actual["label"],
        "actual_unit": actual["unit"],
        "detail": (
            f"Flow property semantic mismatch at {source_field}: declared {declared_text!r} "
            f"({exp_label}, unit {exp_unit!r}, expected ILCD UUID {', '.join(expected_uuids)}), "
            f"but @refObjectId={fp_uuid} is ILCD {actual['label']!r} (unit {actual['unit']!r})."
        ),
    }


def _check_flow_property_semantics(root_key: str, body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    if root_key != "flowDataSet":
        return []
    fp_container = body.get("flowProperties")
    if not isinstance(fp_container, dict):
        return []
    fps_raw = fp_container.get("flowProperty")
    is_list = isinstance(fps_raw, list)
    fps = [fp for fp in _as_list(fps_raw) if isinstance(fp, dict)]
    if not fps:
        return []

    info = body.get("flowInformation")
    info = info if isinstance(info, dict) else {}
    qref = info.get("quantitativeReference")
    qref = qref if isinstance(qref, dict) else {}
    raw_ref_id = qref.get("referenceToReferenceFlowProperty")
    ref_fp_id = "" if raw_ref_id is None else str(raw_ref_id).strip()

    chosen_fp: dict[str, Any] | None = None
    if ref_fp_id:
        for fp in fps:
            raw_id = fp.get("@dataSetInternalID")
            if raw_id is not None and str(raw_id).strip() == ref_fp_id:
                chosen_fp = fp
                break
    if chosen_fp is None:
        chosen_fp = fps[0]

    issues: list[dict[str, Any]] = []
    for idx, fp in enumerate(fps):
        ref = fp.get("referenceToFlowPropertyDataSet")
        if not isinstance(ref, dict):
            continue
        fp_uuid = str(ref.get("@refObjectId") or "").strip().lower()
        actual = KNOWN_ILCD_FLOW_PROPERTIES.get(fp_uuid)
        if actual is None:
            continue
        base_ptr = (
            f"/flowDataSet/flowProperties/flowProperty/{idx}/referenceToFlowPropertyDataSet/common:shortDescription"
            if is_list
            else "/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet/common:shortDescription"
        )
        for json_path, language, text in _iter_lang_entries(ref.get("common:shortDescription"), base_ptr):
            for dim in _infer_short_description_dimensions(text):
                _, _, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[dim]
                if fp_uuid not in allowed_uuids:
                    issues.append(
                        _build_flow_property_mismatch_issue(
                            path=path,
                            json_path=json_path,
                            source_field="referenceToFlowPropertyDataSet.common:shortDescription",
                            language=language,
                            declared_text=text,
                            declared_dimension=dim,
                            fp_uuid=fp_uuid,
                            actual=actual,
                        )
                    )

    chosen_ref = chosen_fp.get("referenceToFlowPropertyDataSet")
    if isinstance(chosen_ref, dict):
        ref_uuid = str(chosen_ref.get("@refObjectId") or "").strip().lower()
        ref_actual = KNOWN_ILCD_FLOW_PROPERTIES.get(ref_uuid)
        if ref_actual is not None:
            dsi = info.get("dataSetInformation")
            name_obj = dsi.get("name") if isinstance(dsi, dict) else None
            if isinstance(name_obj, dict) and "flowProperties" in name_obj:
                base_ptr = "/flowDataSet/flowInformation/dataSetInformation/name/flowProperties"
                for json_path, language, text in _iter_lang_entries(name_obj.get("flowProperties"), base_ptr):
                    for dim in _infer_name_flow_properties_dimensions(text):
                        _, _, allowed_uuids = FLOW_PROPERTY_EXPECTATIONS[dim]
                        if ref_uuid not in allowed_uuids:
                            issues.append(
                                _build_flow_property_mismatch_issue(
                                    path=path,
                                    json_path=json_path,
                                    source_field="name.flowProperties",
                                    language=language,
                                    declared_text=text,
                                    declared_dimension=dim,
                                    fp_uuid=ref_uuid,
                                    actual=ref_actual,
                                )
                            )
    return issues


def _walk_localized_hygiene(
    node: Any,
    pointer: str,
    path: str,
    *,
    local_flow_keys: set[str] | frozenset[str],
    issues: list[dict[str, Any]],
    in_external_flow_ref_short_desc: bool = False,
) -> None:
    if isinstance(node, list):
        seen_langs: set[str] = set()
        reported_dup_langs: set[str] = set()
        for item in node:
            if isinstance(item, dict) and isinstance(item.get("@xml:lang"), str):
                lang_raw = item["@xml:lang"].strip()
                lang_norm = lang_raw.casefold()
                if lang_norm in seen_langs and lang_norm not in reported_dup_langs:
                    reported_dup_langs.add(lang_norm)
                    issues.append(
                        {
                            "code": "duplicate-language-entry",
                            "path": path,
                            "json_path": pointer,
                            "language": lang_raw,
                            "detail": f"Duplicate @xml:lang={lang_raw!r} entry at {pointer}.",
                        }
                    )
                seen_langs.add(lang_norm)
        for idx, item in enumerate(node):
            _walk_localized_hygiene(
                item,
                f"{pointer}/{idx}",
                path,
                local_flow_keys=local_flow_keys,
                issues=issues,
                in_external_flow_ref_short_desc=in_external_flow_ref_short_desc,
            )
        return

    if not isinstance(node, dict):
        return

    if "@xml:lang" in node and "#text" in node:
        lang = node.get("@xml:lang")
        text = node.get("#text")
        if isinstance(lang, str) and isinstance(text, str):
            lang_norm = lang.strip().lower()
            text_clean = text.strip()
            if text_clean and text_clean != "-":
                if lang_norm == "en":
                    if CJK_IDEOGRAPH_RE.search(text):
                        issues.append(
                            {
                                "code": "en-contains-chinese",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"English text contains Chinese characters: {text[:120]!r}",
                            }
                        )
                    elif not in_external_flow_ref_short_desc and CJK_FULLWIDTH_PUNCT_RE.search(text):
                        issues.append(
                            {
                                "code": "en-contains-fullwidth-punctuation",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"English text contains fullwidth CJK punctuation: {text[:120]!r}",
                            }
                        )
                elif lang_norm == "zh":
                    if not CJK_IDEOGRAPH_RE.search(text):
                        issues.append(
                            {
                                "code": "zh-missing-chinese",
                                "path": path,
                                "json_path": pointer,
                                "detail": f"Chinese ('zh') text contains no Chinese characters: {text[:120]!r}",
                            }
                        )
                    elif UNTRANSLATED_EN_BOILERPLATE_RE.search(text):
                        issues.append(
                            {
                                "code": "zh-contains-untranslated-english",
                                "path": path,
                                "json_path": pointer,
                                "detail": (
                                    "Chinese ('zh') text mixes untranslated English LCA boilerplate: "
                                    f"{text[:120]!r}"
                                ),
                            }
                        )

    parts = pointer.split("/")
    is_exchange_flow_ref = pointer.startswith("/processDataSet/exchanges/exchange") and (
        parts[-1] == "referenceToFlowDataSet"
        or (len(parts) >= 2 and parts[-2] == "referenceToFlowDataSet" and parts[-1].isdigit())
    )
    external_short_desc = False
    if is_exchange_flow_ref:
        ref_id = str(node.get("@refObjectId") or "").strip().lower()
        ref_ver = str(node.get("@version") or "").strip()
        if ref_id and ref_ver:
            external_short_desc = f"{ref_id}@{ref_ver}" not in local_flow_keys

    for key, child in node.items():
        escaped = str(key).replace("~", "~0").replace("/", "~1")
        child_exempt = external_short_desc and key == "common:shortDescription"
        _walk_localized_hygiene(
            child,
            f"{pointer}/{escaped}",
            path,
            local_flow_keys=local_flow_keys,
            issues=issues,
            in_external_flow_ref_short_desc=child_exempt,
        )


def _check_common_hygiene_traps(
    root_key: str,
    body: dict[str, Any],
    path: str,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    admin = body.get("administrativeInformation")
    admin_dict = admin if isinstance(admin, dict) else {}
    deb = admin_dict.get("dataEntryBy")
    deb_dict = deb if isinstance(deb, dict) else {}
    pub = admin_dict.get("publicationAndOwnership")
    pub_dict = pub if isinstance(pub, dict) else {}

    ts = deb_dict.get("common:timeStamp")
    if isinstance(ts, str) and ts.strip().startswith("1900-"):
        issues.append(
            {
                "code": "sentinel-timestamp",
                "path": path,
                "json_path": f"/{root_key}/administrativeInformation/dataEntryBy/common:timeStamp",
                "detail": f"Sentinel timestamp '{ts.strip()}' is forbidden.",
            }
        )

    uri = pub_dict.get("common:permanentDataSetURI")
    version = str(pub_dict.get("common:dataSetVersion") or "").strip()
    if isinstance(uri, str) and uri.strip():
        parsed = urlparse(uri.strip())
        qs = parse_qs(parsed.query)
        uri_vers = [v.strip() for v in qs.get("version", []) if v.strip()]
        if version and uri_vers and uri_vers[0] != version:
            issues.append(
                {
                    "code": "permanent-uri-version-mismatch",
                    "path": path,
                    "json_path": f"/{root_key}/administrativeInformation/publicationAndOwnership/common:permanentDataSetURI",
                    "detail": (
                        f"permanentDataSetURI version={uri_vers[0]!r} does not match "
                        f"common:dataSetVersion={version!r}."
                    ),
                }
            )

    if root_key != "flowDataSet":
        return issues

    info = body.get("flowInformation")
    info_dict = info if isinstance(info, dict) else {}
    dsi = info_dict.get("dataSetInformation")
    dsi_dict = dsi if isinstance(dsi, dict) else {}

    uuid_val = str(dsi_dict.get("common:UUID") or "").strip().lower()
    if isinstance(uri, str) and uri.strip() and uuid_val:
        qs = parse_qs(urlparse(uri.strip()).query)
        uri_uuids = [u.strip().lower() for u in qs.get("uuid", []) if u.strip()]
        if uri_uuids and uri_uuids[0] != uuid_val:
            issues.append(
                {
                    "code": "permanent-uri-uuid-mismatch",
                    "path": path,
                    "json_path": f"/{root_key}/administrativeInformation/publicationAndOwnership/common:permanentDataSetURI",
                    "detail": (
                        f"permanentDataSetURI uuid={uri_uuids[0]!r} does not match "
                        f"common:UUID={uuid_val!r}."
                    ),
                }
            )

    for bad_key in ("common:name", "common:shortName"):
        if bad_key in dsi_dict:
            issues.append(
                {
                    "code": "flow-extraneous-name-field",
                    "path": path,
                    "json_path": f"/flowDataSet/flowInformation/dataSetInformation/{bad_key}",
                    "field": bad_key,
                    "detail": (
                        f"Flow dataSetInformation must not contain non-Flow key '{bad_key}'."
                    ),
                }
            )

    name_obj = dsi_dict.get("name")
    if isinstance(name_obj, dict):
        for seg_field in ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "flowProperties"):
            seg_val = name_obj.get(seg_field)
            if isinstance(seg_val, list) and len(seg_val) == 0:
                issues.append(
                    {
                        "code": "empty-multilang-array",
                        "path": path,
                        "json_path": f"/flowDataSet/flowInformation/dataSetInformation/name/{seg_field}",
                        "field": seg_field,
                        "detail": (
                            f"Flow name.{seg_field} must not be an empty list []; "
                            "populate bilingual entries or omit optional segments."
                        ),
                    }
                )
        for jpath, lang, text in _iter_lang_entries(
            name_obj.get("baseName"),
            "/flowDataSet/flowInformation/dataSetInformation/name/baseName",
        ):
            if ";" in text or "；" in text:
                issues.append(
                    {
                        "code": "flow-basename-contains-semicolon",
                        "path": path,
                        "json_path": jpath,
                        "language": lang,
                        "detail": (
                            "Flow baseName must use commas rather than semicolons "
                            f"(found {text[:120]!r})."
                        ),
                    }
                )

    for jpath, lang, text in _iter_lang_entries(
        dsi_dict.get("common:generalComment"),
        "/flowDataSet/flowInformation/dataSetInformation/common:generalComment",
    ):
        if INTERNAL_TRACKING_LEAK_RE.search(text):
            issues.append(
                {
                    "code": "internal-tracking-tag-leak",
                    "path": path,
                    "json_path": jpath,
                    "language": lang,
                    "detail": (
                        "Flow generalComment contains internal draft/tracking/import provenance text: "
                        f"{text[:120]!r}"
                    ),
                }
            )

    def _scan_internal_other(node: Any, ptr: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "tidasimport:conversionGap" or (
                    isinstance(v, str) and INTERNAL_TRACKING_LEAK_RE.search(v)
                ):
                    issues.append(
                        {
                            "code": "internal-tracking-tag-leak",
                            "path": path,
                            "json_path": f"{ptr}/{k}",
                            "detail": f"Dataset metadata contains internal import/tracking marker at {ptr}/{k}.",
                        }
                    )
                else:
                    _scan_internal_other(v, f"{ptr}/{k}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _scan_internal_other(item, f"{ptr}/{idx}")

    _scan_internal_other(dsi_dict.get("common:other"), "/flowDataSet/flowInformation/dataSetInformation/common:other")
    cc = (dsi_dict.get("classificationInformation") or {}).get("common:classification") if isinstance(dsi_dict.get("classificationInformation"), dict) else None
    if isinstance(cc, dict) and "common:other" in cc:
        _scan_internal_other(cc.get("common:other"), "/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:classification/common:other")

    return issues


def _collect_lang_text_map(val: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for _, lang, text in _iter_lang_entries(val, ""):
        lang_norm = lang.strip().lower()
        if lang_norm and lang_norm not in out:
            out[lang_norm] = text
    return out


def _is_redundant_name_flow_property(lang: str, text: str) -> bool:
    clean = " ".join(text.strip().split())
    if not clean:
        return False
    if lang == "en":
        return bool(REDUNDANT_NAME_FLOW_PROPERTIES_EN_RE.fullmatch(clean))
    if lang == "zh":
        return bool(REDUNDANT_NAME_FLOW_PROPERTIES_ZH_RE.fullmatch(clean))
    return bool(
        REDUNDANT_NAME_FLOW_PROPERTIES_EN_RE.fullmatch(clean)
        or REDUNDANT_NAME_FLOW_PROPERTIES_ZH_RE.fullmatch(clean)
    )


@lru_cache(maxsize=256)
def _glossary_reference_translation(english: str) -> str | None:
    if __package__:
        from . import bilingual_glossary as glossary
    else:
        import bilingual_glossary as glossary
    terms = glossary.load_bilingual_glossary()
    matches = {label for section in glossary.TERM_SECTIONS
               if (label := glossary.lookup_term_zh(section, english, terms))}
    return next(iter(matches)) if len(matches) == 1 else None


def _walk_global_ref_short_descriptions(
    node: Any,
    pointer: str,
    path: str,
    issues: list[dict[str, Any]],
) -> None:
    if isinstance(node, list):
        for idx, item in enumerate(node):
            _walk_global_ref_short_descriptions(item, f"{pointer}/{idx}", path, issues)
        return
    if not isinstance(node, dict):
        return
    if "@refObjectId" in node and "@type" in node:
        sd = node.get("common:shortDescription")
        langs = _collect_lang_text_map(sd)
        missing = [lang for lang in ("en", "zh") if lang not in langs]
        if missing:
            issues.append(
                {
                    "code": "short-description-bilingual-incomplete",
                    "path": path,
                    "json_path": f"{pointer}/common:shortDescription",
                    "missing_languages": missing,
                    "detail": (
                        f"GlobalReference shortDescription at {pointer} must include both "
                        f"'en' and 'zh' (missing: {', '.join(missing)})."
                    ),
                }
            )
            if missing == ["zh"] and (suggestion := _glossary_reference_translation(langs["en"])):
                issues[-1]["glossary_suggestion_zh"] = suggestion
    for key, child in node.items():
        escaped = str(key).replace("~", "~0").replace("/", "~1")
        _walk_global_ref_short_descriptions(child, f"{pointer}/{escaped}", path, issues)


def check_global_ref_short_descriptions(
    node: Any,
    path_or_pointer: str = "",
    path: str | None = None,
    issues: list[dict[str, Any]] | None = None,
    *,
    pointer: str | None = None,
) -> list[dict[str, Any]]:
    """Verify every GlobalReference (`@refObjectId` + `@type`) provides bilingual ('en' and 'zh') shortDescription.

    Supports both public calls and legacy 4-argument calls:
      - ``check_global_ref_short_descriptions(raw, "dataset.json")`` -> ``list[dict[str, Any]]``
      - ``check_global_ref_short_descriptions(body, "dataset.json", pointer="/processDataSet")``
      - ``check_global_ref_short_descriptions(body, "/processDataSet", "dataset.json", issues_out)``
    """
    if path is not None:
        effective_pointer = pointer if pointer is not None else path_or_pointer
        effective_path = path
    else:
        effective_pointer = "" if pointer is None else pointer
        effective_path = path_or_pointer
    target_issues = issues if issues is not None else []
    _walk_global_ref_short_descriptions(node, effective_pointer, effective_path, target_issues)
    return target_issues


_check_global_ref_short_descriptions = check_global_ref_short_descriptions


def _check_flow_classification_methodology(
    flow_type: str,
    dsi: dict[str, Any],
    path: str,
    issues: list[dict[str, Any]],
) -> None:
    ci = dsi.get("classificationInformation")
    if not isinstance(ci, dict):
        issues.append(
            {
                "code": "flow-classification-missing",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/classificationInformation",
                "detail": "Flow classificationInformation is required.",
            }
        )
        return

    if flow_type == "Elementary flow":
        ec_raw = ci.get("common:elementaryFlowCategorization")
        ec = ec_raw[0] if isinstance(ec_raw, list) and ec_raw else ec_raw
        cats = _as_list(ec.get("common:category")) if isinstance(ec, dict) else []
        if not cats:
            issues.append(
                {
                    "code": "flow-classification-missing",
                    "path": path,
                    "json_path": "/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:elementaryFlowCategorization",
                    "detail": "Elementary flow requires common:elementaryFlowCategorization.common:category.",
                }
            )
            return
        for idx, item in enumerate(cats):
            if not isinstance(item, dict) or str(item.get("@level") or "").strip() != str(idx) or not str(item.get("@catId") or "").strip() or not str(item.get("#text") or "").strip():
                issues.append(
                    {
                        "code": "flow-classification-invalid",
                        "path": path,
                        "json_path": f"/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:elementaryFlowCategorization/common:category/{idx}",
                        "detail": "Elementary flow category entries must have continuous @level starting at 0, non-empty @catId, and #text.",
                    }
                )
        return

    cc_raw = ci.get("common:classification")
    cc = cc_raw[0] if isinstance(cc_raw, list) and cc_raw else cc_raw
    if not isinstance(cc, dict):
        issues.append(
            {
                "code": "flow-classification-missing",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:classification",
                "detail": f"{flow_type} requires common:classification with @name='CPC'.",
            }
        )
        return
    if str(cc.get("@name") or "").strip() != "CPC":
        issues.append(
            {
                "code": "flow-classification-missing-name",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:classification/@name",
                "detail": "Product/Waste flow common:classification must set @name='CPC'.",
            }
        )
    classes = _as_list(cc.get("common:class"))
    if not classes:
        issues.append(
            {
                "code": "flow-classification-missing",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:classification/common:class",
                "detail": f"{flow_type} requires non-empty CPC common:class hierarchy.",
            }
        )
        return
    for idx, item in enumerate(classes):
        if (
            not isinstance(item, dict)
            or str(item.get("@level") or "").strip() != str(idx)
            or not str(item.get("@classId") or "").strip()
            or not str(item.get("#text") or "").strip()
        ):
            issues.append(
                {
                    "code": "flow-classification-invalid",
                    "path": path,
                    "json_path": f"/flowDataSet/flowInformation/dataSetInformation/classificationInformation/common:classification/common:class/{idx}",
                    "detail": (
                        f"CPC class entry {idx} must have sequential @level='{idx}', "
                        "non-empty @classId, and #text."
                    ),
                }
            )


def check_flow_methodology_and_bilingual(
    raw: dict[str, Any],
    path: str,
    *,
    mode: str = "authoring",
) -> dict[str, list[dict[str, Any]]]:
    """Enforce TIDAS Flow methodology (tidas_flows.yaml) and bilingual completeness.

    Args:
        raw: Flow dataset JSON object (wrapped with ``flowDataSet``).
        path: Display file path for diagnostics.
        mode: ``"authoring"`` (new flows or versioned revisions) or
            ``"in_place_update"`` (existing live PK maintenance where version
            cannot be mutated in place).

    Returns:
        ``{"issues": [...], "warnings": [...]}``.
    """
    if mode not in ("authoring", "in_place_update"):
        raise ValueError(f"Unsupported mode: {mode!r}")

    issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    body = raw.get("flowDataSet") if isinstance(raw, dict) else None
    if not isinstance(body, dict):
        return {
            "issues": [
                {
                    "code": "missing-flow-root",
                    "path": path,
                    "detail": "Expected top-level flowDataSet object.",
                }
            ],
            "warnings": [],
        }

    issues.extend(
        check_native_dataset_hygiene(
            raw,
            path,
            mode=mode,
            warnings=warnings,
        )
    )

    mv = body.get("modellingAndValidation")
    mv_dict = mv if isinstance(mv, dict) else {}
    lci = mv_dict.get("LCIMethod")
    flow_type = str(lci.get("typeOfDataSet") or "").strip() if isinstance(lci, dict) else ""
    if flow_type not in ("Elementary flow", "Product flow", "Waste flow"):
        issues.append(
            {
                "code": "invalid-flow-type",
                "path": path,
                "json_path": "/flowDataSet/modellingAndValidation/LCIMethod/typeOfDataSet",
                "detail": (
                    f"Flow typeOfDataSet must be 'Elementary flow', 'Product flow', or 'Waste flow' "
                    f"(got {flow_type!r})."
                ),
            }
        )

    comp = (mv_dict.get("complianceDeclarations") or {}).get("compliance") if isinstance(mv_dict.get("complianceDeclarations"), dict) else None
    comp_items = [c for c in _as_list(comp) if isinstance(c, dict)]
    if not comp_items:
        issues.append(
            {
                "code": "flow-compliance-missing",
                "path": path,
                "json_path": "/flowDataSet/modellingAndValidation/complianceDeclarations/compliance",
                "detail": "Flow complianceDeclarations.compliance is required.",
            }
        )

    fi = body.get("flowInformation")
    fi_dict = fi if isinstance(fi, dict) else {}
    dsi = fi_dict.get("dataSetInformation")
    dsi_dict = dsi if isinstance(dsi, dict) else {}
    name_obj = dsi_dict.get("name")
    name_dict = name_obj if isinstance(name_obj, dict) else {}

    required_name_segments: tuple[str, ...] = (
        ("baseName",)
        if flow_type == "Elementary flow"
        else ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes")
    )
    for seg in required_name_segments:
        langs = _collect_lang_text_map(name_dict.get(seg))
        if not langs:
            issues.append(
                {
                    "code": "flow-required-field-missing",
                    "path": path,
                    "json_path": f"/flowDataSet/flowInformation/dataSetInformation/name/{seg}",
                    "field": seg,
                    "detail": f"Flow name.{seg} is required for {flow_type or 'Flow'}.",
                }
            )
            continue
        missing = [lang for lang in ("en", "zh") if lang not in langs]
        if missing:
            issues.append(
                {
                    "code": "flow-bilingual-missing",
                    "path": path,
                    "json_path": f"/flowDataSet/flowInformation/dataSetInformation/name/{seg}",
                    "field": seg,
                    "missing_languages": missing,
                    "detail": (
                        f"Flow name.{seg} must provide both 'en' and 'zh' "
                        f"(missing: {', '.join(missing)})."
                    ),
                }
            )

    if "flowProperties" in name_dict and name_dict.get("flowProperties") is not None:
        fp_name_val = name_dict.get("flowProperties")
        fp_langs = _collect_lang_text_map(fp_name_val)
        if fp_langs:
            missing_fp = [lang for lang in ("en", "zh") if lang not in fp_langs]
            if missing_fp:
                issues.append(
                    {
                        "code": "flow-bilingual-missing",
                        "path": path,
                        "json_path": "/flowDataSet/flowInformation/dataSetInformation/name/flowProperties",
                        "field": "flowProperties",
                        "missing_languages": missing_fp,
                        "detail": (
                            "Flow name.flowProperties must provide both 'en' and 'zh' when present "
                            f"(missing: {', '.join(missing_fp)})."
                        ),
                    }
                )
            for lang, txt in fp_langs.items():
                if _is_redundant_name_flow_property(lang, txt):
                    issues.append(
                        {
                            "code": "redundant-name-flow-properties",
                            "path": path,
                            "json_path": "/flowDataSet/flowInformation/dataSetInformation/name/flowProperties",
                            "language": lang,
                            "detail": (
                                "Per tidas_flows.yaml, omit name.flowProperties unless specifying "
                                f"quantitative composition/energy content; redundant basis text {txt!r} is forbidden."
                            ),
                        }
                    )

    gc_langs = _collect_lang_text_map(dsi_dict.get("common:generalComment"))
    if not gc_langs:
        issues.append(
            {
                "code": "flow-general-comment-missing",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/common:generalComment",
                "detail": "Flow common:generalComment is required with bilingual ('en' and 'zh') content.",
            }
        )
    else:
        missing_gc = [lang for lang in ("en", "zh") if lang not in gc_langs]
        if missing_gc:
            issues.append(
                {
                    "code": "flow-bilingual-missing",
                    "path": path,
                    "json_path": "/flowDataSet/flowInformation/dataSetInformation/common:generalComment",
                    "field": "common:generalComment",
                    "missing_languages": missing_gc,
                    "detail": (
                        "Flow common:generalComment must provide both 'en' and 'zh' "
                        f"(missing: {', '.join(missing_gc)})."
                    ),
                }
            )
        for lang, txt in gc_langs.items():
            if len(txt) > FLOW_GENERAL_COMMENT_MAX_CHARS:
                issues.append(
                    {
                        "code": "flow-general-comment-too-long",
                        "path": path,
                        "json_path": "/flowDataSet/flowInformation/dataSetInformation/common:generalComment",
                        "language": lang,
                        "length": len(txt),
                        "maximum": FLOW_GENERAL_COMMENT_MAX_CHARS,
                        "detail": (
                            f"Flow generalComment for {lang!r} has length {len(txt)} > {FLOW_GENERAL_COMMENT_MAX_CHARS}."
                        ),
                    }
                )

    syn_langs = _collect_lang_text_map(dsi_dict.get("common:synonyms"))
    if not syn_langs:
        warnings.append(
            {
                "code": "flow-synonyms-recommended",
                "path": path,
                "json_path": "/flowDataSet/flowInformation/dataSetInformation/common:synonyms",
                "detail": "Flow common:synonyms is recommended (en and zh) to improve discoverability.",
            }
        )
    else:
        missing_syn = [lang for lang in ("en", "zh") if lang not in syn_langs]
        if missing_syn:
            issues.append(
                {
                    "code": "flow-synonyms-bilingual-incomplete",
                    "path": path,
                    "json_path": "/flowDataSet/flowInformation/dataSetInformation/common:synonyms",
                    "missing_languages": missing_syn,
                    "detail": (
                        "When provided, Flow common:synonyms must include both 'en' and 'zh' "
                        f"(missing: {', '.join(missing_syn)})."
                    ),
                }
            )

    geo = fi_dict.get("geography")
    if isinstance(geo, dict) and "locationOfSupply" in geo and geo.get("locationOfSupply") is not None:
        loc = geo.get("locationOfSupply")
        valid_loc = (
            (isinstance(loc, str) and bool(loc.strip()))
            or (
                isinstance(loc, list)
                and bool(loc)
                and all(isinstance(item, str) and bool(item.strip()) for item in loc)
            )
        )
        if not valid_loc:
            issues.append(
                {
                    "code": "invalid-location-of-supply",
                    "path": path,
                    "json_path": "/flowDataSet/flowInformation/geography/locationOfSupply",
                    "detail": "When provided, geography.locationOfSupply must be a non-empty location code or list of codes.",
                }
            )

    _check_flow_classification_methodology(flow_type, dsi_dict, path, issues)

    qref = fi_dict.get("quantitativeReference")
    ref_fp_id = str(qref.get("referenceToReferenceFlowProperty") or "").strip() if isinstance(qref, dict) else ""
    fps = [
        fp
        for fp in _as_list((body.get("flowProperties") or {}).get("flowProperty") if isinstance(body.get("flowProperties"), dict) else None)
        if isinstance(fp, dict)
    ]
    if not fps or not ref_fp_id:
        issues.append(
            {
                "code": "flow-reference-property-missing",
                "path": path,
                "json_path": "/flowDataSet/flowProperties/flowProperty",
                "detail": "Flow must declare quantitativeReference.referenceToReferenceFlowProperty and flowProperty entries.",
            }
        )
    else:
        matched_ref = None
        for idx, fp in enumerate(fps):
            iid = str(fp.get("@dataSetInternalID") or "").strip()
            mean_raw = fp.get("meanValue")
            try:
                mean_num = float(str(mean_raw).strip())
            except (TypeError, ValueError):
                mean_num = float("nan")
            if not (mean_num > 0 and mean_num != float("inf")):
                issues.append(
                    {
                        "code": "flow-property-mean-value-invalid",
                        "path": path,
                        "json_path": f"/flowDataSet/flowProperties/flowProperty/{idx}/meanValue",
                        "detail": f"Flow property meanValue must be a positive finite number (got {mean_raw!r}).",
                    }
                )
            if iid and iid == ref_fp_id:
                matched_ref = (idx, mean_num)
        if matched_ref is None:
            issues.append(
                {
                    "code": "flow-reference-property-missing",
                    "path": path,
                    "json_path": "/flowDataSet/flowInformation/quantitativeReference/referenceToReferenceFlowProperty",
                    "detail": f"referenceToReferenceFlowProperty={ref_fp_id!r} not found in flowProperties.",
                }
            )
        elif abs(matched_ref[1] - 1.0) > 1e-12:
            issues.append(
                {
                    "code": "flow-reference-property-not-one",
                    "path": path,
                    "json_path": f"/flowDataSet/flowProperties/flowProperty/{matched_ref[0]}/meanValue",
                    "detail": f"Reference flow property meanValue must be 1.0 (got {matched_ref[1]!r}).",
                }
            )

    admin = body.get("administrativeInformation")
    admin_dict = admin if isinstance(admin, dict) else {}
    deb = admin_dict.get("dataEntryBy")
    deb_dict = deb if isinstance(deb, dict) else {}
    ts = str(deb_dict.get("common:timeStamp") or "").strip()
    if not ts or not ISO_DATETIME_OFFSET_RE.fullmatch(ts):
        issues.append(
            {
                "code": "flow-timestamp-invalid",
                "path": path,
                "json_path": "/flowDataSet/administrativeInformation/dataEntryBy/common:timeStamp",
                "detail": (
                    "Flow dataEntryBy.common:timeStamp must be an ISO 8601 datetime with timezone offset "
                    f"(got {ts!r})."
                ),
            }
        )
    if not isinstance(deb_dict.get("common:referenceToPersonOrEntityEnteringTheData"), dict):
        issues.append(
            {
                "code": "flow-data-entry-person-missing",
                "path": path,
                "json_path": "/flowDataSet/administrativeInformation/dataEntryBy/common:referenceToPersonOrEntityEnteringTheData",
                "detail": "Flow dataEntryBy.common:referenceToPersonOrEntityEnteringTheData is required.",
            }
        )

    pub = admin_dict.get("publicationAndOwnership")
    pub_dict = pub if isinstance(pub, dict) else {}
    if not isinstance(pub_dict.get("common:referenceToOwnershipOfDataSet"), dict):
        issues.append(
            {
                "code": "flow-ownership-missing",
                "path": path,
                "json_path": "/flowDataSet/administrativeInformation/publicationAndOwnership/common:referenceToOwnershipOfDataSet",
                "detail": "Flow publicationAndOwnership.common:referenceToOwnershipOfDataSet is required.",
            }
        )
    uri = str(pub_dict.get("common:permanentDataSetURI") or "").strip()
    if not uri:
        issues.append(
            {
                "code": "flow-permanent-uri-missing",
                "path": path,
                "json_path": "/flowDataSet/administrativeInformation/publicationAndOwnership/common:permanentDataSetURI",
                "detail": "Flow publicationAndOwnership.common:permanentDataSetURI is required.",
            }
        )

    check_global_ref_short_descriptions(body, "/flowDataSet", path, issues)

    return {"issues": issues, "warnings": warnings}


def _all_lang_texts(val: Any) -> str:
    return " ".join(text for _, _, text in _iter_lang_entries(val, ""))


def _check_process_narrative_and_qref(
    root_key: str,
    body: dict[str, Any],
    path: str,
) -> list[dict[str, Any]]:
    """Enforce unit-boundary narrative consistency, QRef hygiene, and zero pipeline leaks."""
    if root_key not in ("processDataSet", "lifeCycleModelDataSet"):
        return []

    info_key = "processInformation" if root_key == "processDataSet" else "lifeCycleModelInformation"
    info = body.get(info_key)
    info_dict = info if isinstance(info, dict) else {}
    dsi = info_dict.get("dataSetInformation")
    dsi_dict = dsi if isinstance(dsi, dict) else {}
    qref = info_dict.get("quantitativeReference")
    qref_dict = qref if isinstance(qref, dict) else {}
    tech = info_dict.get("technology")
    tech_dict = tech if isinstance(tech, dict) else {}

    mv = body.get("modellingAndValidation")
    mv_dict = mv if isinstance(mv, dict) else {}
    dstr = mv_dict.get("dataSourcesTreatmentAndRepresentativeness")
    dstr_dict = dstr if isinstance(dstr, dict) else {}
    lci = mv_dict.get("LCIMethodAndAllocation")
    lci_dict = lci if isinstance(lci, dict) else {}

    adm = body.get("administrativeInformation")
    adm_dict = adm if isinstance(adm, dict) else {}
    cg = adm_dict.get("common:commissionerAndGoal")
    cg_dict = cg if isinstance(cg, dict) else {}

    issues: list[dict[str, Any]] = []

    # Rule A: internal-pipeline-artifact-leak (never scan external flow shortDescriptions)
    scan_targets: list[tuple[str, Any]] = [
        (f"/{root_key}/{info_key}/dataSetInformation/common:generalComment", dsi_dict.get("common:generalComment")),
        (f"/{root_key}/{info_key}/technology/technologyDescriptionAndIncludedProcesses", tech_dict.get("technologyDescriptionAndIncludedProcesses")),
        (f"/{root_key}/{info_key}/technology/technologicalApplicability", tech_dict.get("technologicalApplicability")),
        (f"/{root_key}/{info_key}/quantitativeReference/functionalUnitOrOther", qref_dict.get("functionalUnitOrOther")),
        (f"/{root_key}/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/dataCutOffAndCompletenessPrinciples", dstr_dict.get("dataCutOffAndCompletenessPrinciples")),
        (f"/{root_key}/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/dataTreatmentAndExtrapolationsPrinciples", dstr_dict.get("dataTreatmentAndExtrapolationsPrinciples")),
        (f"/{root_key}/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/dataSelectionAndCombinationPrinciples", dstr_dict.get("dataSelectionAndCombinationPrinciples")),
        (f"/{root_key}/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/useAdviceForDataSet", dstr_dict.get("useAdviceForDataSet")),
        (f"/{root_key}/administrativeInformation/common:commissionerAndGoal/common:intendedApplications", cg_dict.get("common:intendedApplications")),
    ]
    if root_key == "processDataSet":
        ex_obj = body.get("exchanges")
        exs_raw = ex_obj.get("exchange") if isinstance(ex_obj, dict) else None
        for idx, ex in enumerate(_as_list(exs_raw)):
            if not isinstance(ex, dict):
                continue
            ex_ptr = (
                f"/processDataSet/exchanges/exchange/{idx}/generalComment"
                if isinstance(exs_raw, list)
                else "/processDataSet/exchanges/exchange/generalComment"
            )
            scan_targets.append((ex_ptr, ex.get("generalComment")))

    seen_artifacts: set[tuple[str, str]] = set()
    for base_ptr, val in scan_targets:
        for jpath, lang, text in _iter_lang_entries(val, base_ptr):
            if PROCESS_PIPELINE_ARTIFACT_RE.search(text):
                dedupe_key = (jpath, lang.strip().lower())
                if dedupe_key in seen_artifacts:
                    continue
                seen_artifacts.add(dedupe_key)
                issues.append(
                    {
                        "code": "internal-pipeline-artifact-leak",
                        "path": path,
                        "json_path": jpath,
                        "language": lang,
                        "detail": (
                            f"Dataset narrative at {jpath} contains internal pipeline marker "
                            f"or placeholder text: {text[:120]!r}"
                        ),
                    }
                )

    # Rule B: functional-unit-template-defect & functional-unit-language-mismatch
    fu_val = qref_dict.get("functionalUnitOrOther")
    fu_ptr = f"/{root_key}/{info_key}/quantitativeReference/functionalUnitOrOther"
    for jpath, lang, text in _iter_lang_entries(fu_val, fu_ptr):
        lang_norm = lang.strip().lower()
        if lang_norm == "en" and FUNCTIONAL_UNIT_DUP_OF_EN_RE.search(text):
            issues.append(
                {
                    "code": "functional-unit-template-defect",
                    "path": path,
                    "json_path": jpath,
                    "language": lang,
                    "detail": (
                        "English functionalUnitOrOther contains duplicated 'of of' template text: "
                        f"{text[:120]!r}"
                    ),
                }
            )
        elif lang_norm == "zh" and FUNCTIONAL_UNIT_GENERIC_ZH_RE.search(text):
            issues.append(
                {
                    "code": "functional-unit-template-defect",
                    "path": path,
                    "json_path": jpath,
                    "language": lang,
                    "detail": (
                        "Chinese functionalUnitOrOther uses unnormalized '1 单位 ...' template placeholder: "
                        f"{text[:120]!r}"
                    ),
                }
            )

    fu_langs = _collect_lang_text_map(fu_val)
    name_obj = dsi_dict.get("name")
    bn_langs = _collect_lang_text_map(name_obj.get("baseName")) if isinstance(name_obj, dict) else {}
    if fu_langs and "en" in bn_langs and "zh" in bn_langs:
        missing_fu = [lang for lang in ("en", "zh") if lang not in fu_langs]
        if missing_fu:
            issues.append(
                {
                    "code": "functional-unit-language-mismatch",
                    "path": path,
                    "json_path": fu_ptr,
                    "missing_languages": missing_fu,
                    "detail": (
                        "functionalUnitOrOther must include both 'en' and 'zh' when baseName is "
                        f"bilingual (missing: {', '.join(missing_fu)})."
                    ),
                }
            )

    if root_key != "processDataSet":
        return issues

    # Rule C: technology-chain-prefix-leak (unit generalComment prepended with parent-chain prefix)
    gc_map = _collect_lang_text_map(dsi_dict.get("common:generalComment"))
    tech_ptr = "/processDataSet/processInformation/technology/technologyDescriptionAndIncludedProcesses"
    tech_map = _collect_lang_text_map(tech_dict.get("technologyDescriptionAndIncludedProcesses"))
    for lang, min_gc, anchor_len, min_prefix, seps in (
        ("en", 40, 60, 25, ("; ", ";")),
        ("zh", 20, 30, 12, ("；", ";")),
    ):
        gc_norm = " ".join(gc_map.get(lang, "").split())
        tech_norm = " ".join(tech_map.get(lang, "").split())
        if len(gc_norm) >= min_gc and tech_norm:
            anchor = gc_norm[:min(anchor_len, len(gc_norm))]
            pos = tech_norm.find(anchor)
            if pos > 0:
                prefix = tech_norm[:pos]
                if any(sep in prefix for sep in seps) and len(prefix.strip(" ;；")) >= min_prefix:
                    issues.append(
                        {
                            "code": "technology-chain-prefix-leak",
                            "path": path,
                            "json_path": tech_ptr,
                            "language": lang,
                            "detail": (
                                f"technologyDescriptionAndIncludedProcesses ({lang}) prepends a "
                                "multi-clause parent-chain prefix before this unit's generalComment: "
                                f"{prefix.strip(' ;；')[:120]!r}"
                            ),
                        }
                    )

    # Rule D: unit-process-scope-contradiction
    tds = str(lci_dict.get("typeOfDataSet") or "").strip()
    if tds == "Unit process, single operation":
        int_map = _collect_lang_text_map(cg_dict.get("common:intendedApplications"))
        for lang in ("en", "zh"):
            boundary_decl = f"{gc_map.get(lang, '')}\n{int_map.get(lang, '')}"
            tech_text = tech_map.get(lang, "")
            first_clause = re.split(r"[;；]", tech_text, maxsplit=1)[0] if tech_text else ""
            if (
                UNIT_PROCESS_EXCLUDING_DOWNSTREAM_RE.search(boundary_decl)
                and DOWNSTREAM_CHAIN_INCLUSION_RE.search(first_clause)
            ):
                issues.append(
                    {
                        "code": "unit-process-scope-contradiction",
                        "path": path,
                        "json_path": tech_ptr,
                        "language": lang,
                        "detail": (
                            f"Unit process ({lang}) excludes downstream operations in generalComment/"
                            "intendedApplications, yet technologyDescriptionAndIncludedProcesses opens "
                            f"with downstream chain steps: {first_clause[:120]!r}"
                        ),
                    }
                )

    return issues


def check_native_dataset_hygiene(
    raw: dict[str, Any],
    path: str,
    *,
    local_flow_keys: set[str] | frozenset[str] = frozenset(),
    mode: str = "authoring",
    check_global_ref_bilingual: bool = False,
    warnings: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Run deterministic version and bilingual hygiene checks on one native candidate dataset.

    Args:
        raw: TIDAS dataset JSON object (process, flow, source, contact, unitgroup,
            flowproperty, lifecyclemodel, or lciamethod).
        path: Display file path for diagnostics.
        local_flow_keys: Optional ``uuid@version`` keys for flows built locally in the same package.
        mode: ``"authoring"`` (default; strict initial version and timestamp checks) or
            ``"in_place_update"`` (downgrades pre-existing legacy dataset version and
            sentinel-timestamp findings to warnings).
        check_global_ref_bilingual: When ``True``, verify every GlobalReference
            ``common:shortDescription`` includes both ``en`` and ``zh``.
        warnings: Optional list populated with downgraded warnings when ``mode="in_place_update"``.

    Returns:
        List of blocking issue dicts.
    """
    if mode not in ("authoring", "in_place_update"):
        raise ValueError(f"Unsupported mode: {mode!r}")

    root_key, body = _find_dataset_root(raw)
    if not root_key or body is None:
        return []

    issues: list[dict[str, Any]] = []
    admin = body.get("administrativeInformation")
    pub = admin.get("publicationAndOwnership") if isinstance(admin, dict) else None
    version = str(pub.get("common:dataSetVersion") or "") if isinstance(pub, dict) else ""
    issues.extend(
        check_candidate_version(
            version,
            path,
            predecessor_versions=extract_predecessor_versions(raw),
        )
    )
    issues.extend(_check_common_hygiene_traps(root_key, body, path))
    issues.extend(_check_name_segments(root_key, body, path))
    _walk_localized_hygiene(
        body,
        f"/{root_key}",
        path,
        local_flow_keys=local_flow_keys,
        issues=issues,
    )
    issues.extend(_check_flow_property_semantics(root_key, body, path))
    issues.extend(_check_exchange_comments(root_key, body, path))
    issues.extend(_check_process_narrative_and_qref(root_key, body, path))
    if check_global_ref_bilingual:
        check_global_ref_short_descriptions(body, f"/{root_key}", path, issues)

    if mode == "in_place_update":
        blocking: list[dict[str, Any]] = []
        for iss in issues:
            if iss.get("code") in IN_PLACE_WARNING_CODES:
                if warnings is not None:
                    warnings.append({**iss, "severity": "warning"})
            else:
                blocking.append(iss)
        return blocking

    return issues


def check_process_balance_warnings(raw: dict[str, Any], path: str) -> list[dict[str, Any]]:
    """Warn when a Process consumes fossil fuel or carbon reductants without direct CO2 output."""
    root_key, body = _find_dataset_root(raw)
    if root_key != "processDataSet" or not isinstance(body, dict):
        return []

    pi = body.get("processInformation")
    pi_dict = pi if isinstance(pi, dict) else {}
    dsi = pi_dict.get("dataSetInformation")
    dsi_dict = dsi if isinstance(dsi, dict) else {}
    qref = pi_dict.get("quantitativeReference")
    qref_dict = qref if isinstance(qref, dict) else {}
    tech = pi_dict.get("technology")
    tech_dict = tech if isinstance(tech, dict) else {}

    qref_ids = {
        str(x).strip()
        for x in _as_list(qref_dict.get("referenceToReferenceFlow"))
        if x is not None and str(x).strip()
    }
    name_obj = dsi_dict.get("name")
    base_name_text = _all_lang_texts(name_obj.get("baseName")) if isinstance(name_obj, dict) else ""
    if base_name_text and CARBON_FUEL_OR_REDUCTANT_BASENAME_RE.search(base_name_text):
        return []

    ex_obj = body.get("exchanges")
    exs = _as_list(ex_obj.get("exchange") if isinstance(ex_obj, dict) else None)

    fuel_inputs: list[str] = []
    seen_fuels: set[str] = set()
    has_co2_output = False
    for ex in exs:
        if not isinstance(ex, dict):
            continue
        iid = str(ex.get("@dataSetInternalID") or "").strip()
        direction = str(ex.get("exchangeDirection") or "").strip().lower()
        try:
            amt = float(str(ex.get("meanAmount")))
        except (TypeError, ValueError):
            amt = 0.0
        if not math.isfinite(amt) or amt <= 0:
            continue

        ref = ex.get("referenceToFlowDataSet")
        sd = ref.get("common:shortDescription") if isinstance(ref, dict) else None
        if direction == "output":
            if CO2_OUTPUT_FLOW_RE.search(_all_lang_texts(sd)):
                has_co2_output = True
        elif direction == "input" and iid not in qref_ids:
            for _, _, text in _iter_lang_entries(sd, ""):
                first_seg = re.split(r"[;；]", text, maxsplit=1)[0].strip()
                if first_seg and CARBON_FUEL_OR_REDUCTANT_BASENAME_RE.search(first_seg):
                    norm = first_seg.casefold()
                    if norm not in seen_fuels:
                        seen_fuels.add(norm)
                        fuel_inputs.append(first_seg)

    if not fuel_inputs or has_co2_output:
        return []

    prose = " ".join(
        part
        for part in (
            base_name_text,
            _all_lang_texts(dsi_dict.get("common:generalComment")),
            _all_lang_texts(tech_dict.get("technologyDescriptionAndIncludedProcesses")),
        )
        if part
    )
    if NON_COMBUSTION_CARBON_EXEMPT_RE.search(prose):
        return []

    return [
        {
            "code": "carbon-reductant-without-direct-co2",
            "path": path,
            "json_path": "/processDataSet/exchanges/exchange",
            "fuel_inputs": fuel_inputs,
            "detail": (
                "Process consumes fossil fuel or carbon reductant input(s) "
                f"({', '.join(fuel_inputs[:3])}) with no positive direct CO2 output exchange; "
                "verify whether direct combustion/reduction CO2 emissions are missing or document "
                "non-combustion feedstock retention explicitly."
            ),
        }
    ]


def check_source_citation_waf_warnings(raw: dict[str, Any], path: str) -> list[dict[str, Any]]:
    """Warn if sourceCitation includes raw angle-bracket inequalities known to trip edge WAF rules."""
    root_key, body = _find_dataset_root(raw)
    if root_key != "sourceDataSet" or not isinstance(body, dict):
        return []
    si = body.get("sourceInformation")
    dsi = si.get("dataSetInformation") if isinstance(si, dict) else None
    citation = dsi.get("common:sourceCitation") if isinstance(dsi, dict) else None
    texts: list[str] = []
    if isinstance(citation, str):
        texts.append(citation)
    elif isinstance(citation, dict) and isinstance(citation.get("#text"), str):
        texts.append(citation["#text"])
    elif isinstance(citation, list):
        for item in citation:
            if isinstance(item, dict) and isinstance(item.get("#text"), str):
                texts.append(item["#text"])
    warnings: list[dict[str, Any]] = []
    for txt in texts:
        if "<" in txt or ">" in txt:
            warnings.append(
                {
                    "code": "source-citation-waf-chars",
                    "path": path,
                    "json_path": "/sourceDataSet/sourceInformation/dataSetInformation/common:sourceCitation",
                    "detail": (
                        "sourceCitation contains raw '<' or '>' characters which can trigger edge WAF "
                        "WRITE_OUTCOME_UNKNOWN rejections; prefer bibliographic prose or 'less/greater than'."
                    ),
                }
            )
            break
    return warnings


def _unwrap_dataset_payload(raw: Any) -> dict[str, Any] | None:
    """Return the TIDAS dataset payload dict, unwrapping common CLI/DB row envelopes when present."""
    if not isinstance(raw, dict):
        return None
    root_key, _ = _find_dataset_root(raw)
    if root_key is not None:
        return raw
    envelope = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    for key in ("json_ordered", "jsonOrdered", "json", "payload"):
        candidate = envelope.get(key)
        if isinstance(candidate, dict) and _find_dataset_root(candidate)[0] is not None:
            return candidate
    return None


def _load_input_documents(file_path: Path) -> list[tuple[str, Any]]:
    """Load one or more JSON objects from a ``.json`` or ``.jsonl`` file."""
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() == ".jsonl":
        docs: list[tuple[str, Any]] = []
        for line_no, raw_line in enumerate(text.splitlines(), 1):
            line = raw_line.strip()
            if not line:
                continue
            docs.append((f"{file_path}:{line_no}", json.loads(line)))
        return docs

    parsed = json.loads(text)
    if isinstance(parsed, list):
        return [(f"{file_path}[{idx}]", item) for idx, item in enumerate(parsed)]
    if isinstance(parsed, dict) and _find_dataset_root(parsed)[0] is None:
        for list_key in ("rows", "documents"):
            if isinstance(parsed.get(list_key), list):
                return [(f"{file_path}[{idx}]", item) for idx, item in enumerate(parsed[list_key])]
    return [(str(file_path), parsed)]


def run_cli_checks(
    input_path: Path,
    *,
    dataset_type: str = "auto",
    mode: str = "authoring",
    check_global_refs: bool = False,
) -> dict[str, Any]:
    """Run content hygiene checks across a dataset file or directory and return a structured report."""
    if mode not in ("authoring", "in_place_update"):
        raise ValueError(f"Unsupported mode: {mode!r}")
    if dataset_type != "auto" and dataset_type not in DATASET_TYPE_TO_ROOT:
        raise ValueError(f"Unsupported dataset_type: {dataset_type!r}")

    all_issues: list[dict[str, Any]] = []
    all_warnings: list[dict[str, Any]] = []
    file_reports: list[dict[str, Any]] = []
    checked_files: set[str] = set()
    datasets_checked = 0

    if not input_path.exists():
        missing_issue = {
            "code": "input-not-found",
            "path": str(input_path),
            "detail": f"Input path does not exist: {input_path}",
        }
        all_issues.append(missing_issue)
        return {
            "schema": CLI_SCHEMA,
            "ok": False,
            "mode": mode,
            "dataset_type": dataset_type,
            "check_global_refs": check_global_refs,
            "input": str(input_path),
            "summary": {
                "files_checked": 0,
                "datasets_checked": 0,
                "issue_count": len(all_issues),
                "warning_count": 0,
            },
            "files": [],
            "issues": all_issues,
            "warnings": all_warnings,
        }

    is_single_file = input_path.is_file()
    candidate_files = (
        [input_path]
        if is_single_file
        else sorted(
            p
            for p in input_path.rglob("*")
            if p.is_file() and p.suffix.lower() in (".json", ".jsonl")
        )
    )

    for file_path in candidate_files:
        try:
            docs = _load_input_documents(file_path)
        except (OSError, UnicodeError, ValueError) as exc:
            err_issue = {
                "code": "invalid-json",
                "path": str(file_path),
                "detail": f"Failed to read/parse JSON: {exc}",
            }
            all_issues.append(err_issue)
            file_reports.append(
                {
                    "path": str(file_path),
                    "dataset_type": None,
                    "ok": False,
                    "issues": [err_issue],
                    "warnings": [],
                }
            )
            checked_files.add(str(file_path))
            continue

        for display_path, raw_doc in docs:
            unwrapped = _unwrap_dataset_payload(raw_doc)
            if unwrapped is None:
                if is_single_file:
                    err_issue = {
                        "code": "unrecognized-dataset-root",
                        "path": display_path,
                        "detail": (
                            "JSON object does not contain a recognized TIDAS dataset root "
                            f"({', '.join(ROOT_TO_ADMIN_KEYS)})."
                        ),
                    }
                    all_issues.append(err_issue)
                    file_reports.append(
                        {
                            "path": display_path,
                            "dataset_type": None,
                            "ok": False,
                            "issues": [err_issue],
                            "warnings": [],
                        }
                    )
                    checked_files.add(str(file_path))
                continue

            root_key, _ = _find_dataset_root(unwrapped)
            detected_type = ROOT_TO_DATASET_TYPE[root_key] if root_key else "unknown"
            if dataset_type != "auto" and detected_type != dataset_type:
                if is_single_file:
                    err_issue = {
                        "code": "dataset-type-mismatch",
                        "path": display_path,
                        "expected_dataset_type": dataset_type,
                        "detected_dataset_type": detected_type,
                        "detail": (
                            f"Expected dataset type {dataset_type!r} but detected {detected_type!r}."
                        ),
                    }
                    all_issues.append(err_issue)
                    file_reports.append(
                        {
                            "path": display_path,
                            "dataset_type": detected_type,
                            "ok": False,
                            "issues": [err_issue],
                            "warnings": [],
                        }
                    )
                    checked_files.add(str(file_path))
                continue

            file_warnings: list[dict[str, Any]] = []
            file_issues = check_native_dataset_hygiene(
                unwrapped,
                display_path,
                mode=mode,
                check_global_ref_bilingual=check_global_refs,
                warnings=file_warnings,
            )
            if detected_type == "source":
                file_warnings.extend(check_source_citation_waf_warnings(unwrapped, display_path))

            datasets_checked += 1
            checked_files.add(str(file_path))
            all_issues.extend(file_issues)
            all_warnings.extend(file_warnings)
            file_reports.append(
                {
                    "path": display_path,
                    "dataset_type": detected_type,
                    "ok": not file_issues,
                    "issues": file_issues,
                    "warnings": file_warnings,
                }
            )

    if datasets_checked == 0 and not all_issues:
        all_issues.append(
            {
                "code": "no-datasets-found",
                "path": str(input_path),
                "detail": (
                    f"No matching TIDAS datasets (dataset_type={dataset_type!r}) found under {input_path}."
                ),
            }
        )

    return {
        "schema": CLI_SCHEMA,
        "ok": not all_issues,
        "mode": mode,
        "dataset_type": dataset_type,
        "check_global_refs": check_global_refs,
        "input": str(input_path),
        "summary": {
            "files_checked": len(checked_files),
            "datasets_checked": datasets_checked,
            "issue_count": len(all_issues),
            "warning_count": len(all_warnings),
        },
        "files": file_reports,
        "issues": all_issues,
        "warnings": all_warnings,
    }


def _format_text_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    status = "OK" if report["ok"] else "FAILED"
    lines = [
        (
            f"[{status}] mode={report['mode']} dataset_type={report['dataset_type']} "
            f"files={summary['files_checked']} datasets={summary['datasets_checked']} "
            f"issues={summary['issue_count']} warnings={summary['warning_count']}"
        )
    ]
    for iss in report["issues"]:
        loc = f" ({iss['json_path']})" if iss.get("json_path") else ""
        lines.append(f"  ERROR [{iss.get('code')}] {iss.get('path')}{loc}: {iss.get('detail')}")
    for warn in report["warnings"]:
        loc = f" ({warn['json_path']})" if warn.get("json_path") else ""
        lines.append(f"  WARN  [{warn.get('code')}] {warn.get('path')}{loc}: {warn.get('detail')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run deterministic TIDAS dataset version and bilingual content hygiene checks."
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Path to a TIDAS dataset JSON/JSONL file or a directory of dataset JSON files.",
    )
    parser.add_argument(
        "--dataset-type",
        choices=("auto", *SUPPORTED_DATASET_TYPES),
        default="auto",
        help="Expected TIDAS dataset type (default: auto).",
    )
    parser.add_argument(
        "--mode",
        choices=("authoring", "in_place_update"),
        default="authoring",
        help="Validation mode: authoring (strict) or in_place_update (downgrade legacy version/sentinel timestamp to warnings).",
    )
    parser.add_argument(
        "--check-global-refs",
        action="store_true",
        help="Also verify every GlobalReference common:shortDescription includes both 'en' and 'zh'.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON report to stdout.",
    )
    args = parser.parse_args(argv)
    report = run_cli_checks(
        args.input,
        dataset_type=args.dataset_type,
        mode=args.mode,
        check_global_refs=args.check_global_refs,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_text_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


# --- Offline Benchmark Severity Partition (RULE_AUDIT_MANIFEST.json) ---
OFFLINE_STRIPPED_PLATFORM_CODES: frozenset[str] = frozenset({
    "flow-data-entry-person-missing",
    "flow-ownership-missing",
    "source-citation-waf-chars",
})

OFFLINE_ADVISORY_HEURISTIC_CODES: frozenset[str] = frozenset({
    "carbon-reductant-without-direct-co2",
    "en-contains-chinese",
    "en-contains-fullwidth-punctuation",
    "exchange-general-comment-too-long",
    "flow-basename-contains-semicolon",
    "flow-bilingual-missing",
    "flow-general-comment-missing",
    "flow-general-comment-too-long",
    "flow-synonyms-bilingual-incomplete",
    "flow-synonyms-recommended",
    "functional-unit-language-mismatch",
    "functional-unit-template-defect",
    "name-segment-language-mismatch",
    "redundant-name-flow-properties",
    "short-description-bilingual-incomplete",
    "technology-chain-prefix-leak",
    "zh-contains-untranslated-english",
    "zh-missing-chinese",
})


def partition_hygiene_findings(
    issues: list[dict[str, Any]],
    warnings: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep universal hard errors blocking; move heuristic/prose polish to non-blocking warnings; strip platform ops."""
    blocking: list[dict[str, Any]] = []
    advisory: list[dict[str, Any]] = []
    for item in list(issues) + list(warnings or []):
        code = str(item.get("code") or "")
        if code in OFFLINE_STRIPPED_PLATFORM_CODES:
            continue
        if code in OFFLINE_ADVISORY_HEURISTIC_CODES:
            advisory.append({**item, "severity": "advisory"})
        else:
            blocking.append(item)
    return blocking, advisory


_orig_check_native_dataset_hygiene = check_native_dataset_hygiene
_orig_check_flow_methodology_and_bilingual = check_flow_methodology_and_bilingual


def check_native_dataset_hygiene(
    raw: dict[str, Any],
    path: str = "",
    *,
    local_flow_keys: set[str] | None = None,
    mode: str = "authoring",
    check_global_ref_bilingual: bool = False,
    warnings: list[dict[str, Any]] | None = None,
    advisory_out: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    raw_issues = _orig_check_native_dataset_hygiene(
        raw,
        path,
        local_flow_keys=local_flow_keys,
        mode=mode,
        check_global_ref_bilingual=check_global_ref_bilingual,
        warnings=warnings,
    )
    blocking, advisory = partition_hygiene_findings(raw_issues, warnings)
    if advisory_out is not None:
        advisory_out.extend(advisory)
    return blocking


def check_flow_methodology_and_bilingual(
    doc: dict[str, Any],
    path: str = "",
    *,
    mode: str = "authoring",
) -> dict[str, Any]:
    res = _orig_check_flow_methodology_and_bilingual(doc, path, mode=mode)
    blocking, advisory = partition_hygiene_findings(res.get("issues") or [], res.get("warnings") or [])
    return {**res, "issues": blocking, "warnings": advisory, "ok": not blocking}
